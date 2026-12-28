"""Product-local filtering of the Core and fixed go2rtc wire formats."""
import math
import re
from .session import Grant


def grant_from_response(value, config, *, elapsed, now):
    for key in ('server_time','expires_at','deadline_at','created_at'):
        if type(value.get(key)) not in (int,float) or not math.isfinite(value[key]):
            raise ValueError('MEDIA_TIME_INVALID')
    if (value.get('device_id')!=config.camera_id or type(value.get('epoch')) is not int
            or value['epoch']!=config.epoch or value.get('closed') is not False
            or value.get('policy') not in ('direct_only','direct_preferred')
            or any(not isinstance(value.get(k),str) or not re.fullmatch(r'[0-9a-f]{32}',value[k])
                   for k in ('session_id','generation'))
            or not 0 <= elapsed <= 5
            or not value['created_at']<=value['server_time']<value['deadline_at']
            or value['expires_at']>value['deadline_at']
            or value['expires_at']-value['server_time']>15.1
            or value['deadline_at']-value['created_at']>300.1):
        raise ValueError('MEDIA_SESSION_INVALID')
    remaining=min(value['expires_at'],value['deadline_at'])-value['server_time']-elapsed-2
    if remaining<=0:raise ValueError('MEDIA_LEASE_EXPIRED')
    return Grant(config.tenant_id,config.camera_id,value['session_id'],value['generation'],
                 value['policy'],now+remaining)


def candidate(value, policy):
    if not isinstance(value,str) or len(value.encode())>8192 or '\n' in value or '\r' in value:
        raise ValueError('MEDIA_ICE_INVALID')
    fields=value.removeprefix('a=').split()
    if len(fields)<8 or not fields[0].startswith('candidate:') or fields[6]!='typ':
        raise ValueError('MEDIA_ICE_INVALID')
    kind=fields[7]
    if kind not in ('host','srflx','prflx','relay'):
        raise ValueError('MEDIA_ICE_INVALID')
    if kind=='relay' and policy=='direct_only':raise PermissionError('MEDIA_RELAY_FORBIDDEN')
    return value


def native_h264_sdp(value, policy, *, offer):
    if not isinstance(value,str) or not 0<len(value.encode())<60000:
        raise ValueError('MEDIA_SDP_INVALID')
    lines=value.replace('\r\n','\n').splitlines()
    media=[line.split() for line in lines if line.startswith('m=')]
    if len(media)!=1 or media[0][0]!='m=video' or media[0][1]=='0':
        raise ValueError('MEDIA_VIDEO_ONLY_REQUIRED')
    allowed=set()
    has_h264=False
    for line in lines:
        match=re.fullmatch(r'a=rtpmap:(\d+) ([^/]+)/\d+(?:/\d+)?',line,re.I)
        if match:
            if match[2].lower() not in ('h264','rtx'):
                raise ValueError('MEDIA_NATIVE_H264_REQUIRED')
            allowed.add(match[1]);has_h264 |= match[2].lower()=='h264'
        if line.startswith('a=candidate:'):candidate(line[2:],policy)
    if not has_h264 or not set(media[0][3:]).issubset(allowed):
        raise ValueError('MEDIA_NATIVE_H264_REQUIRED')
    directions=[x for x in lines if x in ('a=sendonly','a=recvonly','a=sendrecv','a=inactive')]
    if directions!=['a=recvonly' if offer else 'a=sendonly']:
        raise ValueError('MEDIA_DIRECTION_INVALID')
    return value
