from dataclasses import replace
import pytest
from media_sessions.session import Grant, Sessions


def fixture():
    now = [0.0]
    peers = []
    allowed = [True]
    class Peer:
        closed = False
        def close(self):
            self.closed = True
    def create(camera, policy):
        peer = Peer()
        peers.append(peer)
        return peer
    manager = Sessions(tenant='t', generation='g', authorize=lambda g: allowed[0],
                       create_peer=create, clock=lambda: now[0])
    return manager, Grant('t', 'camera', 's', 'g', 'direct_only', 15), now, peers, allowed


def test_no_viewer_and_duplicate_open():
    m, g, now, peers, _ = fixture()
    m.tick()
    assert peers == []
    assert m.open(g, codec='h264') is m.open(g, codec='h264')
    assert len(peers) == 1
    with pytest.raises(RuntimeError):
        m.open(replace(g, session='second'), codec='h264')
    m.close()
    assert peers[0].closed


@pytest.mark.parametrize('field,value', [('tenant','other'), ('generation','old'), ('deadline',0), ('policy','anything')])
def test_invalid_authority_never_opens(field, value):
    m,g,_,peers,_ = fixture()
    with pytest.raises(PermissionError):
        m.open(replace(g, **{field:value}), codec='h264')
    assert not peers


def test_expiry_and_revocation_stop_peer():
    m,g,now,peers,allowed = fixture()
    m.open(g, codec='h264')
    now[0] = 15
    m.tick()
    assert peers[0].closed and m.peer is None
    now[0] = 0
    m.open(g, codec='h264')
    allowed[0] = False
    m.tick()
    assert peers[1].closed


def test_renew_binding_and_old_signal_rejected():
    m,g,now,peers,_ = fixture()
    m.open(g, codec='h264')
    with pytest.raises(PermissionError):
        m.renew(replace(g, camera='other'))
    m.renew(replace(g, deadline=25))
    now[0] = 16
    m.tick()
    assert not peers[0].closed
    with pytest.raises(PermissionError):
        m.selected_pair('old','g','host','host')


def test_direct_policy_and_actual_pair():
    m,g,_,peers,_ = fixture()
    m.open(g, codec='h264')
    assert m.selected_pair('s','g','host','srflx') == 'direct'
    with pytest.raises(PermissionError):
        m.selected_pair('s','g','host','relay')
    assert peers[0].closed
    m.open(replace(g, policy='direct_preferred'), codec='h264')
    assert m.selected_pair('s','g','relay','host') == 'relay'


def test_no_transcoding_and_no_restart_restore():
    m,g,_,peers,_ = fixture()
    with pytest.raises(ValueError):
        m.open(g,codec='hevc')
    assert not peers and m.grant is None
