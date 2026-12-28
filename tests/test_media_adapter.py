from dataclasses import replace
from datetime import datetime,timezone,timedelta
from pathlib import Path
from types import SimpleNamespace
import json
import pytest
import websocket
from media_sessions.config import MediaConfig
from media_sessions.protocol import grant_from_response,native_h264_sdp,candidate
from media_sessions.source import MediaSource

OFFER='v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 102\r\na=rtpmap:102 H264/90000\r\na=recvonly\r\n'
ANSWER=OFFER.replace('recvonly','sendonly')


def cfg():return MediaConfig('tenant','box','camera',1,'camera_sub','/private/go2rtc','0'*64)


def response(**changes):
    return dict(session_id='a'*32,generation='b'*32,device_id='camera',epoch=1,
        policy='direct_only',server_time=100,created_at=100,expires_at=115,deadline_at=400,closed=False,**changes)


def test_clock_margin_and_response_binding():
    config=cfg()
    assert grant_from_response(response(),config,elapsed=1,now=50).deadline==62
    for key,value in [('device_id','wrong'),('epoch',True),('closed',True),('server_time',float('nan')),
                      ('generation','bad'),('expires_at',200),('policy','unknown')]:
        data=response();data[key]=value
        with pytest.raises(ValueError):grant_from_response(data,config,elapsed=1,now=50)


def test_sdp_native_copy_and_no_relays():
    assert native_h264_sdp(OFFER,'direct_only',offer=True)==OFFER
    assert native_h264_sdp(ANSWER,'direct_only',offer=False)==ANSWER
    for bad in (OFFER.replace('H264','VP8'),OFFER.replace('H264','H265'),OFFER.replace('recvonly','sendrecv'),
                OFFER+'m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n'):
        with pytest.raises(ValueError):native_h264_sdp(bad,'direct_only',offer=True)
    relay='candidate:1 1 udp 1 192.0.2.1 5000 typ relay'
    with pytest.raises(PermissionError):candidate(relay,'direct_only')
    with pytest.raises(PermissionError):native_h264_sdp(OFFER+'a='+relay+'\r\n','direct_only',offer=True)


class Socket:
    def __init__(self,messages=()):self.messages=list(messages);self.sent=[];self.closed=False
    def send(self,value):self.sent.append(json.loads(value))
    def recv(self):
        if self.messages:return json.dumps(self.messages.pop(0))
        raise websocket.WebSocketTimeoutException()
    def settimeout(self,_):pass
    def close(self,**kw):self.closed=True


def test_runtime_idle_offer_signal_and_lease_close():
    now=[50.]
    data=[None]
    core_socket=Socket()
    config=cfg()
    runtime=SimpleNamespace(stop_event=SimpleNamespace(is_set=lambda:False),
        core=SimpleNamespace(base_url='https://core.invalid',pending_media_session=lambda token:{'session':data[0]}),
        config=SimpleNamespace(core_ca_file=None),
        identity=SimpleNamespace(connector_id='box'),
        session=SimpleNamespace(lease_expires_at=datetime.now(timezone.utc)+timedelta(minutes=1),
            allows=lambda _:True,session_id='hub'),
        mqtt=SimpleNamespace(token='synthetic',ensure_connected=lambda:True,capture_paused=False,
            handoff={'tenant_id':'tenant','session_id':'hub','bindings':{'event':{
                'device_id':'camera','device_binding_epoch':1,'value_type':'event'}}}))
    workers=[]
    class Worker:
        closed=False
        def __init__(self,*args):self.sent=[];workers.append(self)
        def send(self,m):self.sent.append(m)
        def receive(self):return {'type':'answer','value':ANSWER,'generation':'b'*32}
        def renew(self,g):pass
        def close(self):self.closed=True
    source=MediaSource(runtime,config,worker_factory=Worker,connect=lambda *a,**k:core_socket,clock=lambda:now[0])
    source.step()
    assert not workers and not core_socket.sent
    data[0]=response();core_socket.messages=[{'type':'ready','session':data[0]}]
    now[0]+=1
    source.step()
    assert not workers  # permission and signaling alone never open a camera
    core_socket.messages=[{'type':'offer','value':OFFER,'generation':'b'*32}]
    source.step()
    assert len(workers)==1 and core_socket.sent[-1]['type']=='answer'
    now[0]=source.grant.deadline
    with pytest.raises(PermissionError):source.step()
    assert workers[0].closed and core_socket.closed


def test_private_config_refuses_dynamic_sources_and_turn():
    with pytest.raises(ValueError):replace(cfg(),stream='ffmpeg:evil')
    with pytest.raises(ValueError):replace(cfg(),stun_urls=('turn:relay.invalid',))
    assert cfg().rtsp_url=='rtsp://127.0.0.1:8554/camera_sub'


def test_guardian_pipe_eof_stops_owned_child_after_owner_hard_exit(tmp_path):
    import os,subprocess,sys,time
    binary=tmp_path/'fake-worker'
    pid=tmp_path/'child.pid'
    binary.write_text('#!'+sys.executable+'\nimport json,os,sys,time\nfrom pathlib import Path\nc=json.load(open(sys.argv[2]))\nPath(c["pid_file"]).write_text(str(os.getpid()))\nwhile True:time.sleep(.1)\n')
    binary.chmod(0o700)
    config=tmp_path/'worker.json';config.write_text(json.dumps({'pid_file':str(pid)}))
    guardian=Path('zedaihub/media_sessions/worker_guardian.py').resolve()
    # Own one isolated process tree. Owner deliberately exits without cleanup.
    script='''import os,subprocess,sys,time
from pathlib import Path
p=subprocess.Popen([sys.executable,sys.argv[1],'supervise',sys.argv[2],sys.argv[3]],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,text=True)
p.stdin.write(str(time.monotonic()+10)+'\\n');p.stdin.flush()
end=time.monotonic()+3
while not Path(sys.argv[4]).exists() and time.monotonic()<end:time.sleep(.02)
os._exit(0 if Path(sys.argv[4]).exists() else 2)
'''
    subprocess.run([sys.executable,'-c',script,str(guardian),str(binary),str(config),str(pid)],check=True,timeout=5)
    child=int(pid.read_text())
    end=time.monotonic()+3
    while time.monotonic()<end:
        try:os.kill(child,0)
        except ProcessLookupError:break
        time.sleep(.02)
    else:pytest.fail('owned worker survived owner control-pipe EOF')


def test_fixed_go2rtc_native_start_and_owned_stop_when_explicitly_supplied():
    import hashlib,os,time
    from media_sessions.session import Grant
    from media_sessions.worker import Go2RTCWorker
    path=os.getenv('ZAI_MEDIA_NATIVE_BINARY')
    if not path:pytest.skip('opt-in fixed local go2rtc binary required')
    binary=Path(path).resolve()
    config=replace(cfg(),binary=str(binary),binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
    grant=Grant('tenant','camera','a'*32,'b'*32,'direct_only',time.monotonic()+12)
    worker=Go2RTCWorker(config,grant)
    root=worker.root
    process=worker.process
    try:
        assert process.poll() is None and worker.socket.connected
        assert not worker.offered
        spec=json.loads((root/'go2rtc.json').read_text())
        assert spec['streams']=={'remote':config.rtsp_url}
        assert spec['webrtc']['ice_servers']==[] and spec['webrtc']['listen']==''
    finally:worker.close()
    assert process.poll() is not None and not root.exists()


def test_worker_v2_wire_has_no_turn_and_rejects_relay_even_in_preferred():
    import time
    from media_sessions.session import Grant
    from media_sessions.worker import Go2RTCWorker
    worker=Go2RTCWorker.__new__(Go2RTCWorker)
    worker.config=cfg();worker.grant=Grant('tenant','camera','a'*32,'b'*32,'direct_preferred',time.monotonic()+10)
    worker.socket=Socket();worker.offered=False;worker.relay=None;worker.policy="direct_only"
    worker.send({'type':'offer','value':OFFER,'generation':'b'*32})
    assert worker.socket.sent==[{'type':'webrtc','value':{'type':'offer','sdp':OFFER,'ice_servers':[]}}]
    with pytest.raises(ValueError):worker.send({'type':'offer','value':OFFER,'generation':'b'*32})
    with pytest.raises(PermissionError):worker.send({'type':'ice','value':'candidate:1 1 udp 1 192.0.2.1 5000 typ relay','generation':'b'*32})
