"""Sanitized fixed-go2rtc observations; counters are not WAN delivery proof."""
import httpx

KINDS={'host','srflx','prflx','relay'}
ERRORS={
    'MEDIA_LEASE_EXPIRED':'media_lease_expired',
    'MEDIA_AUTHORITY_LOST':'media_authority_lost',
    'MEDIA_CONNECTOR_UNAVAILABLE':'media_authority_lost',
    'MEDIA_CONNECTOR_NOT_READY':'media_authority_lost',
    'MEDIA_CAMERA_NOT_GRANTED':'media_camera_not_granted',
    'MEDIA_TOKEN_CHANGED':'media_identity_changed',
    'MEDIA_CORE_HTTPS_REQUIRED':'media_tls_required',
    'MEDIA_CORE_READY_INVALID':'media_signal_invalid',
    'MEDIA_CORE_READY_MISMATCH':'media_binding_mismatch',
    'MEDIA_CORE_SIGNAL_INVALID':'media_signal_invalid',
    'MEDIA_STALE_GENERATION':'media_binding_mismatch',
    'MEDIA_NATIVE_H264_REQUIRED':'media_native_h264_required',
    'MEDIA_VIDEO_ONLY_REQUIRED':'media_native_h264_required',
    'MEDIA_DIRECTION_INVALID':'media_offer_direction_invalid',
    'MEDIA_RELAY_FORBIDDEN':'media_relay_not_supported',
    'MEDIA_WORKER_UNAVAILABLE':'media_worker_unavailable',
    'MEDIA_WORKER_ENDED':'media_worker_ended',
    'MEDIA_WORKER_BINARY_MISMATCH':'media_worker_binary_mismatch',
    'MEDIA_WORKER_VERSION_MISMATCH':'media_worker_version_mismatch',
    'MEDIA_SDP_INVALID':'media_signal_invalid','MEDIA_ICE_INVALID':'media_signal_invalid',
    'MEDIA_WORKER_RESPONSE_INVALID':'media_worker_response_invalid','MEDIA_SIGNAL_CLOSED':'media_signal_closed',
}


def error_code(error):
    # Never expose arbitrary remote exception strings, SDP, URLs or credentials.
    import ssl
    import websocket
    if isinstance(error,ssl.SSLError):return 'media_tls_verification_failed'
    if isinstance(error,websocket.WebSocketConnectionClosedException):return 'media_signal_closed'
    if isinstance(error,websocket.WebSocketBadStatusException):
        return 'media_core_authority_rejected' if error.status_code in (401,403) else 'media_core_unavailable'
    if isinstance(error,websocket.WebSocketTimeoutException):return 'media_signal_timeout'
    if isinstance(error,httpx.HTTPStatusError):
        return 'media_core_authority_rejected' if error.response.status_code in (401,403) else 'media_core_unavailable'
    return ERRORS.get(str(error),'media_unavailable_or_blocked')


def observation(value):
    if not isinstance(value,dict):raise ValueError('MEDIA_STATS_INVALID')
    peers=value.get('consumers') or []
    if not isinstance(peers,list) or len(peers)>1:raise ValueError('MEDIA_STATS_PEER_AMBIGUOUS')
    if not peers:
        return dict(peer_observed=False,remote_candidate_type=None,local_candidate_type=None,
            media_path='unverified',path_reason='selected_pair_unavailable',rtp_bytes_attempted=0)
    peer=peers[0]
    if not isinstance(peer,dict) or peer.get('format_name')!='webrtc':raise ValueError('MEDIA_STATS_INVALID')
    sent=peer.get('bytes_send',0)
    if type(sent) is not int or not 0<=sent<=2**53-1:raise ValueError('MEDIA_STATS_INVALID')
    # 1.9.9 writes remote_addr only on an actual selected-pair callback:
    # "ip:port type [related-address related-port]". Keep only the type.
    address=peer.get('remote_addr','')
    parts=address.split() if isinstance(address,str) else []
    remote=parts[1] if len(parts)>=2 and parts[1] in KINDS else None
    if peer.get('protocol') not in ('ws+udp','ws+tcp'):remote=None
    return dict(peer_observed=True,remote_candidate_type=remote,local_candidate_type=None,
        media_path='relay' if remote=='relay' else 'unverified',
        path_reason='remote_relay_selected' if remote=='relay' else 'local_candidate_type_unavailable',
        rtp_bytes_attempted=sent)


class WorkerProbe:
    def __init__(self,origin,authorization):
        self.url=origin+'/api/streams?src=remote'
        self.headers={'Authorization':authorization}
        self.client=httpx.Client(timeout=.25,trust_env=False,follow_redirects=False)

    def read(self):
        with self.client.stream('GET',self.url,headers=self.headers) as response:
            response.raise_for_status()
            body=bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body)>262144:raise ValueError('MEDIA_STATS_TOO_LARGE')
        import json
        return observation(json.loads(body))

    def close(self):self.client.close()
