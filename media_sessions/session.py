"""Fail-closed, single-viewer lifecycle without inventing a Core wire contract.

The authority adapter owns authenticating and refreshing grants. This module
accepts only its validated internal value, never browser tokens or decoded JWTs.
The peer adapter must close only the remote peer, preserving local analysis.
"""
from dataclasses import dataclass
from typing import Callable, Protocol
import time


@dataclass(frozen=True)
class Grant:
    tenant: str
    camera: str
    session: str
    generation: str
    policy: str
    deadline: float  # monotonic deadline produced by the authority adapter


class Peer(Protocol):
    def close(self) -> None: ...


class Sessions:
    """Serialized event-loop owner; tick must run even when signaling is idle.

    No session is restored on process start. authorize must recheck current
    authority, not merely a token signature or a cached browser assertion.
    """
    def __init__(self, *, tenant: str, generation: str,
                 authorize: Callable[[Grant], bool],
                 create_peer: Callable[[str, str], Peer], clock=time.monotonic):
        self.tenant = tenant
        self.generation = generation
        self.authorize = authorize
        self.create_peer = create_peer
        self.clock = clock
        self.grant = None
        self.peer = None
        self.path = None
        self.error = None

    def _valid(self, grant):
        return (isinstance(grant, Grant)
                and grant.tenant == self.tenant
                and grant.generation == self.generation
                and all(isinstance(v, str) and v.strip() for v in
                        (grant.camera, grant.session, grant.tenant, grant.generation))
                and grant.policy in ('direct_only', 'direct_preferred')
                and self.clock() < grant.deadline)

    def _authorized(self, grant):
        try:
            return self._valid(grant) and self.authorize(grant) is True
        except Exception:
            return False

    def open(self, grant: Grant, *, codec: str):
        self.tick()
        if not self._authorized(grant):
            raise PermissionError('media_authority_unavailable')
        if codec != 'h264':
            raise ValueError('native_h264_required')
        if self.grant is not None:
            if self.grant == grant:
                return self.peer
            raise RuntimeError('viewer_busy')
        # Authority failure never reaches the local media adapter. Native copy
        # only: the adapter must not transcode or add TURN behind this policy.
        peer = self.create_peer(grant.camera, grant.policy)
        self.peer, self.grant = peer, grant
        self.error = None
        return peer

    def renew(self, grant: Grant):
        self.tick()
        current = self.grant
        if current is None or any(getattr(current, k) != getattr(grant, k)
                                  for k in ('tenant', 'camera', 'session', 'generation', 'policy')):
            raise PermissionError('session_binding_mismatch')
        if not self._authorized(grant):
            self.close('authority_lost')
            raise PermissionError('media_authority_unavailable')
        self.grant = grant

    def tick(self):
        if self.grant is not None and not self._authorized(self.grant):
            self.close('authority_lost')

    def selected_pair(self, session: str, generation: str, local: str, remote: str):
        self.tick()
        if self.grant is None or (session, generation) != (self.grant.session, self.grant.generation):
            raise PermissionError('stale_peer')
        if local not in ('host', 'srflx', 'prflx', 'relay') or remote not in ('host', 'srflx', 'prflx', 'relay'):
            self.close('unknown_ice_candidate')
            raise ValueError('unknown_ice_candidate')
        relay = 'relay' in (local, remote)
        if relay and self.grant.policy == 'direct_only':
            self.close('relay_forbidden')
            raise PermissionError('relay_forbidden')
        self.path = 'relay' if relay else 'direct'
        return self.path

    def close(self, reason=None):
        peer = self.peer
        # Retain a failed peer so a later tick cannot open a second peer.
        if peer is not None:
            try:
                peer.close()
            except Exception:
                self.error = 'peer_close_failed'
                raise
        self.peer = self.grant = self.path = None
        self.error = reason
