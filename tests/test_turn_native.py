"""Opt-in real local coturn protocol, quotas, data and natural allocation cleanup."""
import asyncio
from dataclasses import replace
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import time
import pytest
from turn_service.config import Profile
from turn_service.runtime import LocalTurn

BINARY=os.environ.get('ZAI_TURN_NATIVE_BINARY')
pytestmark=pytest.mark.skipif(not BINARY,reason='explicit task-owned local coturn binary required')


def free_port():
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]


def native_profile(monkeypatch,**kwargs):
    binary=Path(BINARY).resolve()
    secret=secrets.token_hex(32);monkeypatch.setenv('ZAI_TURN_TEST_SECRET',secret)
    profile=Profile(mode='fixture',binary=str(binary),binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
        listen_port=free_port(),tls_port=free_port(),user_quota=1,total_quota=2,
        secret_ref={'env':'ZAI_TURN_TEST_SECRET'},**kwargs)
    return profile,secret


def credentials(secret,*,sid=None,expires=None):
    username=f'{expires if expires is not None else int(time.time())+60}:{sid or secrets.token_hex(16)}'
    return username,base64.b64encode(hmac.new(secret.encode(),username.encode(),hashlib.sha1).digest()).decode()


class Receiver(asyncio.DatagramProtocol):
    def __init__(self):self.received=[];self.closed=asyncio.Event()
    def connection_made(self,transport):self.transport=transport
    def datagram_received(self,data,addr):self.received.append((data,addr))
    def connection_lost(self,exc):self.closed.set()


async def client(p,creds,**kwargs):
    from aioice.turn import create_turn_endpoint
    return await asyncio.wait_for(create_turn_endpoint(Receiver,('127.0.0.1',p.listen_port),*creds,
        lifetime=kwargs.pop('lifetime',600),transport=kwargs.pop('transport','tcp'),**kwargs),3)


async def wait_for(predicate,timeout=3):
    end=time.monotonic()+timeout
    while not predicate():
        if time.monotonic()>end:raise AssertionError('owned TURN observation timed out')
        await asyncio.sleep(.03)


async def close(pair):
    pair[0].close();await asyncio.wait_for(pair[1].closed.wait(),3)


def test_native_auth_quota_private_peer_and_close(monkeypatch):
    p,secret=native_profile(monkeypatch)
    async def exercise(service):
        from aioice import stun
        for creds in [(None,None),credentials(secret,expires=int(time.time())-1),(credentials(secret)[0],'wrong-password')]:
            with pytest.raises(stun.TransactionFailed):await client(p,creds)
        token=credentials(secret);one=await client(p,token);two=None
        try:
            with pytest.raises(stun.TransactionFailed) as denied:
                await client(p,credentials(secret,sid=token[0].split(':')[1],expires=int(time.time())+59))
            assert denied.value.response.error_code==486
            two=await client(p,credentials(secret))
            with pytest.raises(stun.TransactionFailed) as denied:await client(p,credentials(secret))
            assert denied.value.response.error_code in (486,508)
            protocol=one[0]._TurnTransport__inner_protocol
            permission=stun.Message(message_method=stun.Method.CREATE_PERMISSION,message_class=stun.Class.REQUEST)
            permission.attributes['XOR-PEER-ADDRESS']=('10.12.34.56',12345)
            with pytest.raises(stun.TransactionFailed) as denied:await protocol.request_with_retry(permission)
            assert denied.value.response.error_code==403
            await wait_for(lambda:service.ledger.snapshot()['active_allocations']==2)
            assert service.status()['resources']['rss_bytes']>0
        finally:
            await close(one)
            if two:await close(two)
        await wait_for(lambda:service.ledger.snapshot()['active_allocations']==0)
    with LocalTurn(p) as service:asyncio.run(exercise(service))
    assert service.cleanup_verified
    print('TURN_AUTH_RESULT',json.dumps(service.status(),sort_keys=True))


def test_native_bidirectional_accounting_bandwidth_and_disconnect_expiry(monkeypatch):
    p,secret=native_profile(monkeypatch,max_bps=8192,bps_capacity=16384)
    async def exercise(service):
        loop=asyncio.get_running_loop()
        sink_transport,sink=await loop.create_datagram_endpoint(Receiver,local_addr=('127.0.0.1',0))
        peer=sink_transport.get_extra_info('sockname')
        pair=await client(p,credentials(secret));transport,receiver=pair
        protocol=transport._TurnTransport__inner_protocol
        await wait_for(lambda:service.ledger.snapshot()['active_allocations']==1)
        try:
            await protocol.channel_bind(0x4000,peer)
            # send_data will reuse this bound channel rather than race a bind.
            protocol.peer_to_channel[peer]=0x4000;protocol.channel_to_peer[0x4000]=peer
            protocol.channel_refresh_at[0x4000]=time.time()+500
            transport.sendto(b'first-proof',peer)
            await wait_for(lambda:bool(sink.received))
            sink_transport.sendto(b'return-proof',transport.get_extra_info('sockname'))
            await wait_for(lambda:bool(receiver.received))
            assert receiver.received[0][0]==b'return-proof'
            baseline=len(sink.received)
            # Native max-bps is per direction; inject a bounded 256KiB burst.
            for _ in range(256):transport.sendto(b'x'*1024,peer)
            await asyncio.sleep(.4)
            observed=sum(len(data) for data,_ in sink.received[baseline:])
            assert 0<observed<256*1024
            await close(pair)
            await wait_for(lambda:service.ledger.snapshot()['active_allocations']==0)
            await wait_for(lambda:service.ledger.snapshot()['closed_allocations']>=1)
            totals=service.ledger.snapshot()
            assert totals['peer_tx']>0 and totals['peer_rx']>0 and totals['client_tx']>0 and totals['client_rx']>0
            natural=await client(p,credentials(secret))
            await wait_for(lambda:service.ledger.snapshot()['active_allocations']==1)
            inner=natural[0]._TurnTransport__inner_protocol
            inner.refresh_task.cancel()  # control silence, TCP left open; no Refresh(0)
            assert not inner.transport.is_closing()
            started=time.monotonic()
            await wait_for(lambda:service.ledger.snapshot()['active_allocations']==0,timeout=30)
            return {'burst_bytes_sent':256*1024,'burst_bytes_received':observed,
                'loss_to_allocation_released_seconds':round(time.monotonic()-started,3),'totals':totals}
        finally:
            if not receiver.closed.is_set():await close(pair)
            sink_transport.close()
    with LocalTurn(p) as service:result=asyncio.run(exercise(service))
    assert service.cleanup_verified
    print('TURN_DATA_RESULT',json.dumps(result|{'cleanup_verified':True},sort_keys=True))


def test_native_tls_trust(monkeypatch, tmp_path):
    import ssl
    from aioice.turn import create_turn_endpoint
    from zedaihub.tests.video_events.media_joint_fixture import tls_files

    cert, key = tls_files(tmp_path)
    profile, secret = native_profile(monkeypatch, cert_file=str(cert), key_file=str(key))

    async def allocate(context):
        return await asyncio.wait_for(create_turn_endpoint(
            Receiver, ('127.0.0.1', profile.tls_port), *credentials(secret),
            lifetime=600, transport='tcp', ssl=context,
        ), 3)

    async def exercise():
        with pytest.raises(ssl.SSLCertVerificationError):
            await allocate(ssl.create_default_context())
        pair = await allocate(ssl.create_default_context(cafile=str(cert)))
        try:
            relay = pair[0].get_extra_info('sockname')
            assert relay[0] == '127.0.0.1'
            assert profile.relay_min <= relay[1] <= profile.relay_max
        finally:
            await close(pair)

    with LocalTurn(profile) as service:
        asyncio.run(exercise())
    assert service.cleanup_verified

    bad_key = tmp_path / 'bad-key'
    bad_key.write_text('synthetic-invalid-key')
    bad_key.chmod(0o600)
    with pytest.raises(ValueError, match='TURN_TLS_UNCONFIRMED'):
        with LocalTurn(replace(profile, key_file=str(bad_key))):
            pass


def test_native_port_and_capacity_limits(monkeypatch):
    from aioice import stun
    from aioice.turn import create_turn_endpoint
    base,secret=native_profile(monkeypatch)
    async def check(p,code):
        one=await client(p,credentials(secret))
        try:
            with pytest.raises(stun.TransactionFailed) as rejected:await client(p,credentials(secret))
            assert rejected.value.response.error_code==code
            with pytest.raises(ConnectionError):
                await asyncio.wait_for(create_turn_endpoint(Receiver,('127.0.0.1',free_port()),*credentials(secret),transport='tcp'),3)
        finally:await close(one)
    for p,code in [(replace(base,relay_max=base.relay_min),508),
                   (replace(base,user_quota=2,total_quota=4,max_bps=8192,bps_capacity=8192),486)]:
        with LocalTurn(p) as service:asyncio.run(check(p,code))
        assert service.cleanup_verified
    print('TURN_LIMIT_RESULT',json.dumps({'port_exhaustion':508,'bandwidth_admission':486,'unavailable_rejected':True,'cleanup_verified':True}))


def test_native_short_lifetime_respects_server_cap(monkeypatch):
    # The full wire path must be tested; inspecting a single upstream helper
    # can miss a second clamp applied while constructing the response.
    from aioice.turn import TurnClientTcpProtocol
    original=TurnClientTcpProtocol.request_with_retry;observed=[]
    async def capture(self,message):
        response=await original(self,message)
        from aioice import stun
        if message.message_method==stun.Method.ALLOCATE:observed.append(response[0].attributes['LIFETIME'])
        return response
    monkeypatch.setattr(TurnClientTcpProtocol,'request_with_retry',capture)
    p,secret=native_profile(monkeypatch)
    async def exercise():
        pair=await client(p,credentials(secret),lifetime=1)
        await close(pair)
    with LocalTurn(p) as service:asyncio.run(exercise())
    assert observed==[20] and service.cleanup_verified
    print('TURN_LIFETIME_BOUNDARY',json.dumps({'requested':1,'configured_max':20,'granted':observed[0],
        'short_request_clamped':True,'acceptance':'one affected protocol boundary only','cleanup_verified':True}))
