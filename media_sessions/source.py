"""Optional Connector source: current Core authority -> one owned media worker."""
import json
import ssl
import threading
import time
from urllib.parse import urlsplit
from .protocol import grant_from_response
from .worker import Go2RTCWorker
from .session import Sessions
from .diagnostics import error_code


class MediaSource:
    def __init__(self,runtime,config,*,worker_factory=Go2RTCWorker,connect=None,clock=time.monotonic):
        self.runtime,self.config=runtime,config
        self.worker_factory,self.clock=worker_factory,clock
        self.connect=connect
        self.stopping=threading.Event()
        self.worker=None;self.socket=None;self.grant=None;self.manager=None
        self.token=None;self.last_error=None
        self.negotiation=0;self.relay=None;self.relay_requested=False;self.deferred=[];self.deferred_bytes=0
        self.next_poll=0;self.blocked_sid=None
        self.next_probe=0;self.metrics=None;self.metrics_clock=None;self.progress_clock=None;self.last_counter=None
        self.signal_sent=0;self.signal_received=0
        self._snapshot={}
        self.publish()

    def status(self):
        value=dict(self._snapshot)
        sampled=value.pop('_clock',self.clock())
        metrics_clock=value.pop('_metrics_clock',None)
        age=max(0,self.clock()-sampled)
        if metrics_clock is not None:age=max(age,self.clock()-metrics_clock)
        value['sample_age_seconds']=round(age,3)
        if age>2.5:
            value.update(state='unconfirmed',observation_fresh=False,media_path='unverified',
                rtp_bytes_attempted=None,remote_candidate_type=None,last_error='media_status_stale',
                core_signal_application_bytes_sent=None,core_signal_application_bytes_received=None,
                path_reason='selected_pair_unavailable')
        return value

    def publish(self):
        now=self.clock()
        fresh=self.metrics is not None and self.metrics_clock is not None and now-self.metrics_clock<=2.5
        data=self.metrics if fresh else {}
        state='signaling' if self.grant else ('blocked' if self.last_error else 'idle')
        if self.worker:
            state='connecting'
            if fresh and self.progress_clock is not None and data.get('remote_candidate_type') and data.get('rtp_bytes_attempted',0)>0:
                state='sending' if self.progress_clock is not None and now-self.progress_clock<=2.5 else 'stalled'
        self._snapshot={
            'state':state,'session_id':self.grant.session if self.grant else None,
            'remote_worker':self.worker is not None,'last_error':self.last_error,
            'media_path':data.get('media_path','unverified'),
            'path_reason':data.get('path_reason','selected_pair_unavailable'),
            'remote_candidate_type':data.get('remote_candidate_type'),
            'local_candidate_type':None,'rtp_bytes_attempted':data.get('rtp_bytes_attempted'),
            'core_signal_application_bytes_sent':self.signal_sent,
            'core_signal_application_bytes_received':self.signal_received,
            'observation_fresh':fresh,'viewer_frames_verified':False,
            'observed_at':time.time()-(now-self.metrics_clock if self.metrics_clock is not None else 0),
            '_clock':now,'_metrics_clock':self.metrics_clock}

    def probe(self):
        if self.worker is None or self.clock()<self.next_probe:return
        self.next_probe=self.clock()+1
        try:
            self.metrics=self.worker.observation()
            self.metrics_clock=self.clock()
            count=self.metrics.get('rtp_bytes_attempted',0)
            if self.last_counter is not None:
                if count<self.last_counter:raise ValueError('MEDIA_STATS_COUNTER_RESET')
                if count>self.last_counter:self.progress_clock=self.clock()
            self.last_counter=count
            if self.metrics.get('remote_candidate_type')=='relay' and self.relay is None:
                raise PermissionError('MEDIA_RELAY_FORBIDDEN')
        except PermissionError:raise
        except Exception:
            self.metrics=None;self.metrics_clock=None
            self.last_error='media_stats_unavailable'
        else:
            if self.last_error=='media_stats_unavailable':self.last_error=None

    def open_socket(self,grant):
        import websocket
        import certifi
        target=urlsplit(self.runtime.core.base_url)
        if (target.scheme!='https' or not target.hostname or target.username or target.password
                or target.path not in ('','/') or target.query or target.fragment):
            raise ValueError('MEDIA_CORE_HTTPS_REQUIRED')
        # Same explicitly supplied CA as Connector; never adopt a CA from handoff.
        context=ssl.create_default_context(cafile=certifi.where())
        ca=getattr(self.runtime.config,'core_ca_file',None)
        if ca:context.load_verify_locations(cafile=str(ca))
        url='wss://'+target.netloc+'/api/media/v1/sessions/'+grant.session+'/signal'
        connect=self.connect or websocket.create_connection
        socket=connect(url,timeout=.2,sslopt={'context':context},http_no_proxy=['*'],redirect_limit=0)
        self.socket=socket
        self.signal_sent=self.signal_received=0
        auth=json.dumps({'role':'box','tenant_id':self.config.tenant_id,'token':self.token})
        socket.send(auth)
        self.signal_sent+=len(auth.encode())
        # Authentication may use a DB checkout; retain bounded startup timeout.
        socket.settimeout(3)
        raw=socket.recv()
        if not isinstance(raw,str) or len(raw.encode())>65536:raise ValueError('MEDIA_CORE_READY_INVALID')
        self.signal_received+=len(raw.encode())
        ready=json.loads(raw)
        if ready.get('type')!='ready':raise ValueError('MEDIA_CORE_READY_INVALID')
        actual=grant_from_response(ready['session'],self.config,elapsed=3,now=self.clock())
        if any(getattr(actual,k)!=getattr(grant,k) for k in ('session','generation','camera','policy')):
            raise PermissionError('MEDIA_CORE_READY_MISMATCH')
        self.grant=actual
        if ready['session'].get('negotiation',0)==1:self.restart_relay()
        self.manager=Sessions(tenant=self.config.tenant_id,generation=actual.generation,
            authorize=self.authorized,
            create_peer=lambda camera,policy:self.worker_factory(self.config,self.grant,**({'relay':self.relay} if self.relay else {})),clock=self.clock)
        socket.settimeout(.2)

    def restart_relay(self):
        if self.relay_requested:return
        if self.grant.policy!='direct_preferred':raise PermissionError('MEDIA_RELAY_FORBIDDEN')
        if self.worker is not None:
            self.manager.close('relay_restart');self.worker=None
        self.negotiation=1;self.relay_requested=True
        self.metrics=None;self.metrics_clock=None;self.progress_clock=None;self.last_counter=None
        encoded=json.dumps({'type':'relay'})
        self.socket.send(encoded);self.signal_sent+=len(encoded.encode())

    def authorized(self,grant):
        self.config.verify_runtime(self.runtime)
        return self.grant is not None and all(getattr(grant,k)==getattr(self.grant,k)
            for k in ('tenant','camera','session','generation','policy'))

    def poll(self):
        plane=self.runtime.mqtt
        if not plane or not plane.ensure_connected():raise PermissionError('MEDIA_CONNECTOR_UNAVAILABLE')
        self.config.verify_runtime(self.runtime)
        if self.grant and self.token!=plane.token:raise PermissionError('MEDIA_TOKEN_CHANGED')
        self.token=plane.token
        start=self.clock()
        response=self.runtime.core.pending_media_session(self.token)
        now=self.clock()
        self.next_poll=now+1
        data=response.get('session')
        if data is None:
            self.finish()
            self.blocked_sid=None
            return
        grant=grant_from_response(data,self.config,elapsed=now-start,now=now)
        if grant.session==self.blocked_sid:return
        if self.grant:
            if any(getattr(grant,k)!=getattr(self.grant,k) for k in ('session','generation','camera','policy')):
                self.finish()
                # Let the next poll attach a fresh session, never old SDP.
                return
            self.grant=grant
            if self.worker:
                self.manager.renew(grant)
                self.worker.renew(grant)
        else:
            self.open_socket(grant)
            self.last_error=None

    def step(self):
        import websocket
        now=self.clock()
        if self.relay and now>=self.relay.deadline:
            self.finish()
            raise PermissionError('MEDIA_RELAY_EXPIRED')
        if self.grant and now>=self.grant.deadline:
            self.finish()
            raise PermissionError('MEDIA_LEASE_EXPIRED')
        if self.manager:
            self.manager.tick()
            if self.worker is not None and self.manager.peer is None:
                self.worker=None
                self.finish()
                raise PermissionError('MEDIA_AUTHORITY_LOST')
        if now>=self.next_poll:self.poll()
        if not self.grant:
            self.publish();return
        buffered=bool(self.relay and self.deferred)
        if buffered:
            raw=self.deferred.pop(0);self.deferred_bytes-=len(raw.encode())
        else:
            try:raw=self.socket.recv()
            except websocket.WebSocketTimeoutException:raw=None
        if raw is not None:
            if raw=='':raise ConnectionError('MEDIA_SIGNAL_CLOSED')
            if not isinstance(raw,str) or not 0<len(raw.encode())<=65536:raise ValueError('MEDIA_CORE_SIGNAL_INVALID')
            if not buffered:self.signal_received+=len(raw.encode())
            message=json.loads(raw)
            if isinstance(message,dict) and message.get('type')=='relay':
                from .relay import RelayCredentials
                if not self.relay_requested or self.relay is not None:raise ValueError('MEDIA_RELAY_UNEXPECTED')
                self.relay=RelayCredentials.from_response(message.get('ice_server'),now=self.clock())
                self.publish();return
            if (not isinstance(message,dict) or set(message) not in ({'type','value','generation'}, {'type','value','generation','negotiation'})
                    or message['generation']!=self.grant.generation):
                raise ValueError('MEDIA_CORE_SIGNAL_INVALID')
            if message['type']=='restart' and message.get('negotiation')==1 and message['value']=='relay':
                self.restart_relay();self.publish();return
            phase=message.get('negotiation',0)
            if type(phase) is not int or phase not in (0,1) or phase>self.negotiation:raise ValueError('MEDIA_STALE_NEGOTIATION')
            if phase!=self.negotiation:return
            if self.negotiation==1 and self.relay is None:
                # Core may already have drained the offer behind restart before
                # processing our credential request. Never start an uncredentialed peer.
                if len(self.deferred)>=128 or self.deferred_bytes+len(raw.encode())>262144:
                    raise ValueError('MEDIA_SIGNAL_LIMIT')
                self.deferred.append(raw);self.deferred_bytes+=len(raw.encode())
                self.publish();return
            if self.worker is None:
                if message['type']!='offer':raise ValueError('MEDIA_OFFER_REQUIRED')
                # Validate before even starting a worker/upstream RTSP reader.
                from .protocol import native_h264_sdp
                native_h264_sdp(message['value'],'direct_preferred' if self.relay else 'direct_only',offer=True)
                self.worker=self.manager.open(self.grant,codec='h264')
            self.worker.send(message)
        if self.worker:
            message=self.worker.receive()
            if message:
                encoded=json.dumps(message)
                self.socket.send(encoded)
                self.signal_sent+=len(encoded.encode())
            self.probe()
        self.publish()

    def finish(self):
        old=self.grant
        # Stop media first; a stuck cloud socket must not delay peer termination.
        if self.worker is not None:
            self.manager.close('session_ended');self.worker=None
        if self.socket is not None:
            self.socket.close(timeout=.2);self.socket=None
        if old:self.blocked_sid=old.session
        self.grant=None;self.manager=None
        self.negotiation=0;self.relay=None;self.relay_requested=False;self.deferred=[];self.deferred_bytes=0
        self.metrics=None;self.metrics_clock=None;self.progress_clock=None;self.last_counter=None;self.next_probe=0
        self.signal_sent=self.signal_received=0
        self.publish()

    def run(self):
        try:
            while not self.stopping.is_set() and not self.runtime.stop_event.is_set():
                try:self.step()
                except Exception as error:
                    self.last_error=error_code(error)
                    self.finish()
                    self.stopping.wait(2)
                self.stopping.wait(.05)
        finally:self.finish()

    def stop(self):
        # Serialized owner performs cleanup; watchdog still enforces the lease.
        self.stopping.set()


def configured_media_source(runtime,path):
    from .config import MediaConfig
    return MediaSource(runtime,MediaConfig.load(path))
