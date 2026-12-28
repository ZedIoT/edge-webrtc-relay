"""One short-lived go2rtc process for remote viewing, never the Frigate process."""
import base64
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode
from .protocol import native_h264_sdp,candidate
from .diagnostics import WorkerProbe


class Go2RTCWorker:
    def __init__(self,config,grant,*,connect=None,clock=time.monotonic,relay=None):
        if relay is not None and (grant.policy != 'direct_preferred' or clock() >= relay.deadline):
            raise PermissionError('MEDIA_RELAY_FORBIDDEN')
        self.relay=relay
        self.policy='direct_preferred' if relay else 'direct_only'
        config.verify_binary()
        import websocket
        self.connect=connect or websocket.create_connection
        self.clock=clock
        self.config,self.grant=config,grant
        self.socket=None;self.process=None;self.offered=False;self.probe=None
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        self.root=Path(tempfile.mkdtemp(prefix='zai-media-'))
        password=secrets.token_hex(24)
        self.authorization='Basic '+base64.b64encode(('media:'+password).encode()).decode()
        self.url=f'ws://127.0.0.1:{port}/api/ws?'+urlencode({'src':'remote'})
        # No static TURN, no ffmpeg source, no publish, no upstream modifications.
        spec={'api':{'listen':f'127.0.0.1:{port}','username':'media','password':password},
            'rtsp':{'listen':''},'webrtc':{'listen':'','ice_servers':[]},
            'streams':{'remote':config.rtsp_url},'log':{'level':'error'}}
        path=self.root/'go2rtc.json'
        with path.open('x') as stream:
            path.chmod(0o600);json.dump(spec,stream)
        try:
            guardian=Path(__file__).with_name('worker_guardian.py')
            self.process=subprocess.Popen([sys.executable,str(guardian),'supervise',config.binary,str(path)],
                stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                close_fds=True,text=True,env={'PATH':os.defpath,'LANG':'C.UTF-8'})
            self.renew(grant)
            end=min(self.clock()+3,grant.deadline)
            while self.clock()<end and self.process.poll() is None:
                try:
                    self.socket=self.connect(self.url,timeout=.2,header={'Authorization':self.authorization},
                        http_no_proxy=['*'],redirect_limit=0)
                    break
                except OSError:time.sleep(.05)
            if self.socket is None:raise RuntimeError('MEDIA_WORKER_UNAVAILABLE')
            self.probe=WorkerProbe(f'http://127.0.0.1:{port}',self.authorization)
        except BaseException:
            self.close();raise

    def renew(self,grant):
        if any(getattr(grant,k)!=getattr(self.grant,k) for k in ('tenant','camera','session','generation','policy')):
            raise PermissionError('MEDIA_WORKER_BINDING_CHANGED')
        self.grant=grant
        self.process.stdin.write(str(min(grant.deadline,self.relay.deadline) if self.relay else grant.deadline)+'\n');self.process.stdin.flush()

    def send(self, message):
        if self.relay and self.clock() >= self.relay.deadline:raise PermissionError('MEDIA_RELAY_EXPIRED')
        phase=message.get('negotiation',0)
        if type(phase) is not int or phase != (1 if self.relay else 0):raise PermissionError('MEDIA_STALE_NEGOTIATION')
        if message['generation']!=self.grant.generation:raise PermissionError('MEDIA_STALE_GENERATION')
        if message['type']=='offer':
            if self.offered:raise ValueError('MEDIA_RENEGOTIATION_BLOCKED')
            value=native_h264_sdp(message['value'],self.policy,offer=True)
            # Explicit empty ice_servers overrides go2rtc global settings.
            value={'type':'offer','sdp':value,'ice_servers':[{'urls':list(self.config.stun_urls)}] if self.config.stun_urls else []}
            if self.relay:value['ice_servers']=[self.relay.server]
            outgoing={'type':'webrtc','value':value}
            self.offered=True
        elif message['type']=='ice':
            outgoing={'type':'webrtc/candidate','value':candidate(message['value'],self.policy)}
        else:raise ValueError('MEDIA_SIGNAL_INVALID')
        self.socket.send(json.dumps(outgoing))

    def receive(self):
        if self.process.poll() is not None:raise RuntimeError('MEDIA_WORKER_ENDED')
        import websocket
        try:raw=self.socket.recv()
        except websocket.WebSocketTimeoutException:return None
        if not isinstance(raw,str) or len(raw.encode())>65536:raise ValueError('MEDIA_WORKER_RESPONSE_INVALID')
        message=json.loads(raw)
        kind=message.get('type')
        if kind=='webrtc':
            value=message['value']
            if value.get('type')!='answer':raise ValueError('MEDIA_WORKER_RESPONSE_INVALID')
            result={'type':'answer','value':native_h264_sdp(value['sdp'],self.policy,offer=False)}
        elif kind=='webrtc/candidate':
            result={'type':'ice','value':candidate(message['value'],self.policy)}
        else:raise ValueError('MEDIA_WORKER_RESPONSE_INVALID')
        return result|{'generation':self.grant.generation}|({'negotiation':1} if self.relay else {})

    def observation(self):
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError('MEDIA_WORKER_ENDED')
        return self.probe.read()

    def close(self):
        if self.probe is not None:
            self.probe.close();self.probe=None
        # Pipe EOF causes the independent guardian to stop only its go2rtc child.
        try:
            if self.socket is not None:
                self.socket.close(timeout=.2)
        finally:
            self.socket=None
            if self.process is not None and self.process.stdin and not self.process.stdin.closed:
                self.process.stdin.close()
        if self.process is not None:
            if self.process.stdin and not self.process.stdin.closed:self.process.stdin.close()
            self.process.wait(timeout=3)
            self.process=None
        if self.root.exists():
            path=self.root/'go2rtc.json'
            path.unlink(missing_ok=True);self.root.rmdir()
