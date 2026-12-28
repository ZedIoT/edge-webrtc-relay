"""Pure configuration and bounded accounting tests; no server by default."""
from dataclasses import replace
from pathlib import Path
import hashlib
import pytest
from turn_service.config import Profile
from turn_service.ledger import Ledger
from turn_service.runtime import LocalTurn


def profile(binary='/tmp/turnserver',**changes):
    return Profile(mode='fixture',binary=binary,binary_sha256='0'*64,secret_ref={'env':'ZAI_TURN_TEST_SECRET'},**changes)


def test_candidate_denies_internal_destinations_and_has_no_loopback_override():
    p=replace(profile(),mode='candidate',listen_ip='192.0.2.10',relay_ip='192.0.2.10',cert_file='/run/tls/server.crt',key_file='/run/tls/server.key')
    text=p.render(directory='/tmp/turn-review')
    assert 'use-auth-secret' in text and 'no-auth' not in text and 'no-cli' in text
    assert '10.0.0.0-10.255.255.255' in text and '169.254.0.0-169.254.255.255' in text
    assert 'allowed-peer-ip=' not in text and 'allow-loopback-peers' not in text
    assert 'user-quota=2' in text and 'total-quota=8' in text and 'max-bps=262144' in text
    assert 'no-tcp-relay' in text and 'no-multicast-peers' in text
    with pytest.raises(ValueError):LocalTurn(p)


@pytest.mark.parametrize('change',[{'user_quota':0},{'total_quota':0},{'max_bps':0},{'bps_capacity':0},
    {'listen_ip':'0.0.0.0'},{'listen_ip':'192.0.2.10'},{'relay_min':55001,'relay_max':55000},
    {'secret_ref':{'literal':'not-allowed'}},{'realm':'wrong\nno-auth'},{'allocation_lifetime':60}])
def test_unbounded_or_unsafe_config_is_rejected(change):
    with pytest.raises(ValueError):replace(profile(),**change)


def test_secret_never_in_preview_repr_and_private_reference_is_checked(tmp_path,monkeypatch):
    secret='syntheticOnlySecret-'+'x'*32
    monkeypatch.setenv('ZAI_TURN_TEST_SECRET',secret)
    p=profile()
    assert p.secret()==secret and secret not in p.render(directory='/tmp/review') and secret not in repr(p)
    path=tmp_path/'secret';path.write_text(secret);path.chmod(0o644)
    with pytest.raises(ValueError):replace(p,secret_ref={'file':str(path)}).secret()
    path.chmod(0o600)
    assert replace(p,secret_ref={'file':str(path)}).secret()==secret


def test_native_usage_is_delta_accounting_and_does_not_expose_user_or_raw_logs():
    value=Ledger()
    value.consume('0: INFO: session 001: new, realm=<local>, username=<synthetic-user>, lifetime=20')
    line='session 001: peer usage: realm=<local>, username=<synthetic-user>, rp=2, rb=100, sp=3, sb=150'
    value.consume(line);value.consume(line)
    value.consume('session 001: usage: realm=<local>, username=<synthetic-user>, rp=2, rb=200, sp=3, sb=250')
    assert value.snapshot()['active_allocations']==1
    assert value.snapshot()['peer_rx']==200 and value.snapshot()['peer_tx']==300
    assert value.snapshot()['client_rx']==200 and value.snapshot()['client_tx']==250
    value.consume('session 001: delete: realm=<local>, username=<synthetic-user>')
    assert value.snapshot()['active_allocations']==0 and 'synthetic-user' not in str(value.snapshot())
    value.consume('untrusted detail synthetic-private-value')
    assert 'synthetic-private' not in str(value.snapshot())


def test_independent_guard_eof_stops_only_its_child(tmp_path):
    import os,subprocess,sys,time
    from turn_service import guardian
    root=tmp_path/'zai-turn-owned';root.mkdir()
    native=root/'fake-native'
    native.write_text('#!'+sys.executable+'\nimport os,sys,time\nfrom pathlib import Path\n'
        'Path(sys.argv[2]).with_name("native.pid").write_text(str(os.getpid()))\ntime.sleep(60)\n')
    native.chmod(0o700);config=root/'turn.conf';config.write_text('synthetic')
    process=subprocess.Popen([sys.executable,guardian.__file__,'supervise',str(native),str(config),'10'],
        stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    pid_file=root/'native.pid'
    try:
        end=time.monotonic()+3
        while not pid_file.exists():
            if time.monotonic()>end:raise AssertionError('owned fake child did not start')
            time.sleep(.02)
        child=int(pid_file.read_text());process.stdin.close();process.wait(timeout=4)
        with pytest.raises(ProcessLookupError):os.kill(child,0)
        assert not config.exists()
    finally:
        if process.poll() is None:process.terminate();process.wait(timeout=4)


def test_refresh_zero_is_not_a_final_resource_or_traffic_receipt():
    value=Ledger()
    value.consume('session 1: new, realm=<local>, username=<synthetic>, lifetime=20')
    value.consume('session 1: refreshed, realm=<local>, username=<synthetic>, lifetime=0')
    assert value.snapshot()['active_allocations']==1 and value.snapshot()['closed_allocations']==0
    value.consume('session 1: peer usage: realm=<local>, username=<synthetic>, rp=1, rb=10, sp=1, sb=12')
    value.consume('session 1: delete: realm=<local>, username=<synthetic>')
    value.consume('session 1: closed (2nd stage), user <synthetic>')
    assert value.snapshot()['active_allocations']==0 and value.snapshot()['closed_allocations']==1
    assert value.snapshot()['peer_tx']==12
