"""Only the changed fallback path; synthetic credentials and in-memory peers."""
import json
from types import SimpleNamespace
import pytest
from media_sessions.relay import RelayCredentials
from media_sessions.source import MediaSource
from media_sessions.worker import Go2RTCWorker
from media_sessions.session import Grant
from test_media_adapter import cfg,Socket,OFFER


def credentials(**changes):
    return dict(urls=['turn:127.0.0.1:3478?transport=udp'],username='synthetic',
        credential='synthetic-password',expires_at=160,server_time=100,negotiation=1)|changes


def test_ephemeral_credentials_bounds_and_secret_repr():
    relay=RelayCredentials.from_response(credentials(),now=10)
    assert relay.deadline==67 and 'synthetic' not in repr(relay)
    for changes in ({'negotiation':0},{'expires_at':float('nan')},{'expires_at':102},
                    {'urls':['https://wrong.invalid']},{'urls':['turn:user@host']}, {'credential':''}):
        with pytest.raises(ValueError):RelayCredentials.from_response(credentials(**changes),now=10)


def test_relay_worker_uses_memory_credentials_and_marks_wire():
    worker=Go2RTCWorker.__new__(Go2RTCWorker)
    worker.config=cfg();worker.grant=Grant('tenant','camera','a'*32,'b'*32,'direct_preferred',50)
    worker.socket=Socket();worker.offered=False;worker.clock=lambda:10
    worker.relay=RelayCredentials.from_response(credentials(),now=10);worker.policy='direct_preferred'
    worker.send(dict(type='offer',value=OFFER,generation='b'*32,negotiation=1))
    assert worker.socket.sent[0]['value']['ice_servers']==[worker.relay.server]
    worker.send(dict(type='ice',value='candidate:1 1 udp 1 127.0.0.1 5000 typ relay',generation='b'*32,negotiation=1))
    worker.process=SimpleNamespace(poll=lambda:None)
    worker.socket.recv=lambda:json.dumps({'type':'webrtc/candidate','value':'candidate:1 1 udp 1 127.0.0.1 5000 typ relay'})
    assert worker.receive()['negotiation']==1
    worker.clock=lambda:68
    with pytest.raises(PermissionError):worker.send(dict(type='ice',value='unused',generation='b'*32))


def test_restart_stops_old_worker_before_request_and_is_idempotent():
    source=MediaSource(SimpleNamespace(),cfg(),clock=lambda:10)
    source.grant=Grant('tenant','camera','a'*32,'b'*32,'direct_preferred',50)
    events=[]
    source.worker=object();source.manager=SimpleNamespace(close=lambda reason:events.append('stop'))
    source.socket=SimpleNamespace(send=lambda value:events.append(json.loads(value)['type']))
    source.restart_relay();source.restart_relay()
    assert events==['stop','relay'] and source.worker is None and source.negotiation==1
    source=MediaSource(SimpleNamespace(),cfg(),clock=lambda:10)
    source.grant=Grant('tenant','camera','a'*32,'b'*32,'direct_only',50)
    with pytest.raises(PermissionError):source.restart_relay()


def test_offer_before_credential_reply_waits_without_starting_worker():
    source=MediaSource(SimpleNamespace(),cfg(),clock=lambda:10)
    source.grant=Grant('tenant','camera','a'*32,'b'*32,'direct_preferred',50)
    source.negotiation=1;source.relay_requested=True;source.next_poll=100
    messages=iter([json.dumps(dict(type='offer',value=OFFER,generation='b'*32,negotiation=1)),
        json.dumps(dict(type='relay',ice_server=credentials()))])
    source.socket=SimpleNamespace(recv=lambda:next(messages))
    sent=[]
    peer=SimpleNamespace(send=sent.append,receive=lambda:None,observation=lambda:{'rtp_bytes_attempted':0})
    opened=[]
    def open_peer(*args,**kwargs):opened.append(True);return peer
    source.manager=SimpleNamespace(tick=lambda:None,open=open_peer)
    source.step()
    assert not opened and len(source.deferred)==1
    source.step()
    assert source.relay and not opened
    source.step()
    assert opened==[True] and len(sent)==1 and source.deferred_bytes==0
    assert source.signal_received>0


def test_credential_expiry_stops_even_with_a_live_core_lease():
    source=MediaSource(SimpleNamespace(),cfg(),clock=lambda:68)
    source.grant=Grant('tenant','camera','a'*32,'b'*32,'direct_preferred',100)
    source.relay=RelayCredentials.from_response(credentials(),now=10)
    closed=[]
    source.worker=object();source.manager=SimpleNamespace(close=lambda reason:closed.append(reason))
    source.socket=SimpleNamespace(close=lambda **kwargs:closed.append('socket'))
    with pytest.raises(PermissionError,match='MEDIA_RELAY_EXPIRED'):source.step()
    assert closed==['session_ended','socket'] and source.worker is None and source.relay is None
