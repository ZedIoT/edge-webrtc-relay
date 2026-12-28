"""Ephemeral Core-issued TURN credentials, never persisted in worker config."""
from dataclasses import dataclass, field
import math
from urllib.parse import urlsplit


@dataclass(frozen=True, repr=False)
class RelayCredentials:
    server: dict = field(repr=False)
    deadline: float

    @classmethod
    def from_response(cls, value, *, now):
        if not isinstance(value, dict) or type(value.get('negotiation')) is not int or value.get('negotiation') != 1:
            raise ValueError('MEDIA_RELAY_RESPONSE_INVALID')
        urls = value.get('urls')
        if not isinstance(urls, list) or not 1 <= len(urls) <= 4:
            raise ValueError('MEDIA_RELAY_RESPONSE_INVALID')
        for url in urls:
            if not isinstance(url, str) or len(url) > 512:
                raise ValueError('MEDIA_RELAY_RESPONSE_INVALID')
            parts = urlsplit(url)
            if (parts.scheme not in ('turn', 'turns') or parts.netloc or not parts.path
                    or '@' in parts.path or parts.fragment
                    or parts.query not in ('', 'transport=tcp', 'transport=udp')):
                raise ValueError('MEDIA_RELAY_RESPONSE_INVALID')
        for key in ('username', 'credential'):
            if not isinstance(value.get(key), str) or not 1 <= len(value[key]) <= 512:
                raise ValueError('MEDIA_RELAY_RESPONSE_INVALID')
        times = [value.get(k) for k in ('expires_at', 'server_time')]
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in times):
            raise ValueError('MEDIA_RELAY_RESPONSE_INVALID')
        remaining = times[0] - times[1] - 3  # bounded socket receive + safety margin
        if not 0 < remaining <= 60:
            raise ValueError('MEDIA_RELAY_EXPIRED')
        return cls({k: value[k] for k in ('urls', 'username', 'credential')}, now + remaining)
