from types import SimpleNamespace
import pytest
from media_sessions.diagnostics import observation,error_code
from media_sessions.source import MediaSource


def peer(**changes):
    return {'consumers':[dict(format_name='webrtc',protocol='ws+udp',remote_addr='192.0.2.1:5000 host',bytes_send=100,**changes)]}


def test_actual_remote_type_without_claiming_full_direct_path_or_leaking_metadata():
    value=peer();value['consumers'][0].update(sdp='secret-sdp',url='rtsp://user:secret@local',user_agent='private')
    result=observation(value)
    assert result['remote_candidate_type']=='host' and result['local_candidate_type'] is None
    assert result['media_path']=='unverified' and result['rtp_bytes_attempted']==100
    assert not any(x in str(result) for x in ('secret','192.0.2.1','rtsp://'))
    value['consumers'][0]['protocol']='ws'
    assert observation(value)['remote_candidate_type'] is None
    value['consumers'][0]['protocol']='ws+udp'
    value['consumers'][0]['remote_addr']='192.0.2.1:5000 relay 10.0.0.1 1234'
    assert observation(value)['media_path']=='relay'


@pytest.mark.parametrize('key,value',[('bytes_send',True),('bytes_send',-1),('bytes_send',2**54),('format_name','rtsp')])
def test_ambiguous_or_invalid_counts_fail_closed(key,value):
    data=peer();data['consumers'][0][key]=value
    with pytest.raises(ValueError):observation(data)
    with pytest.raises(ValueError):observation({'consumers':data['consumers']*2})


def test_cached_status_stales_without_network_and_finish_clears_session_counts():
    now=[0.]
    source=MediaSource(SimpleNamespace(),None,clock=lambda:now[0])
    source.grant=SimpleNamespace(session='a'*32)
    counts=[100]
    def sample():
        data=peer();data['consumers'][0]['bytes_send']=counts[0];return observation(data)
    source.worker=SimpleNamespace(observation=sample)
    source.probe();source.publish()
    assert source.status()['state']=='connecting'
    now[0]=1;counts[0]=200;source.probe();source.publish()
    status=source.status()
    assert status['state']=='sending' and status['rtp_bytes_attempted']==200
    assert not status['viewer_frames_verified'] and status['media_path']=='unverified'
    now[0]=2.9;source.publish()  # Republishing must not refresh an old HTTP sample.
    now[0]=4
    assert source.status()['state']=='unconfirmed' and source.status()['rtp_bytes_attempted'] is None
    source.probe();source.publish()
    assert source.status()['state']=='stalled'
    source.manager=SimpleNamespace(close=lambda *_:None)
    source.finish()
    assert source.status()['rtp_bytes_attempted'] is None and source.status()['session_id'] is None


def test_errors_are_fixed_codes_not_raw_messages():
    assert error_code(PermissionError('MEDIA_RELAY_FORBIDDEN'))=='media_relay_not_supported'
    assert error_code(ValueError('https://user:private@host secret-sdp'))=='media_unavailable_or_blocked'
