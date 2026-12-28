"""Explicit local stream mapping, no discovery or camera credential copying."""
from dataclasses import dataclass
from pathlib import Path
import hashlib
import re
import subprocess
from urllib.parse import urlsplit
import json
import stat


def private_json(path):
    path = Path(path)
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode) or path.stat().st_mode & 0o077:
        raise ValueError('MEDIA_PRIVATE_FILE_REQUIRED')
    if path.stat().st_size > 65536:
        raise ValueError('MEDIA_CONFIG_TOO_LARGE')
    return json.loads(path.read_text())


@dataclass(frozen=True)
class MediaConfig:
    tenant_id: str
    connector_id: str
    camera_id: str
    epoch: int
    stream: str
    binary: str
    binary_sha256: str
    version: str = '1.9.9'
    rtsp_port: int = 8554
    stun_urls: tuple[str, ...] = ()

    def __post_init__(self):
        for value in (self.tenant_id,self.connector_id,self.camera_id,self.stream):
            if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',value):
                raise ValueError('MEDIA_MAPPING_INVALID')
        if (type(self.epoch) is not int or self.epoch < 1 or self.version != '1.9.9'
                or type(self.rtsp_port) is not int or not 1 <= self.rtsp_port <= 65535
                or not re.fullmatch(r'[0-9a-f]{64}',self.binary_sha256)
                or not Path(self.binary).is_absolute()):
            raise ValueError('MEDIA_WORKER_CONFIG_INVALID')
        if any(not isinstance(u,str) or not re.fullmatch(r'stuns?:[A-Za-z0-9.-]+(?::[0-9]{1,5})?',u) for u in self.stun_urls):
            raise ValueError('MEDIA_STUN_CONFIG_INVALID')

    @classmethod
    def load(cls,path):
        return cls(**private_json(path))

    def verify_binary(self):
        binary=Path(self.binary)
        if (binary.is_symlink() or not binary.is_file() or binary.stat().st_mode & 0o022
                or hashlib.sha256(binary.read_bytes()).hexdigest()!=self.binary_sha256):
            raise ValueError('MEDIA_WORKER_BINARY_MISMATCH')
        version=subprocess.run([self.binary,'-version'],capture_output=True,timeout=2,check=True)
        if not re.search(rb'\bversion[= :]+1\.9\.9\b',version.stdout+version.stderr):
            raise ValueError('MEDIA_WORKER_VERSION_MISMATCH')

    def verify_runtime(self,runtime):
        from datetime import datetime,timezone
        plane=runtime.mqtt
        session=runtime.session
        identity=runtime.identity
        if (not plane or not identity or identity.connector_id!=self.connector_id
                or not session or session.lease_expires_at<=datetime.now(timezone.utc)
                or not session.allows('state_uplink') or plane.capture_paused
                or plane.handoff['tenant_id']!=self.tenant_id
                or plane.handoff['session_id']!=session.session_id):
            raise PermissionError('MEDIA_CONNECTOR_NOT_READY')
        if not any(b.get('device_id')==self.camera_id and b.get('device_binding_epoch')==self.epoch
                   and b.get('value_type')=='event' for b in plane.handoff['bindings'].values()):
            raise PermissionError('MEDIA_CAMERA_NOT_GRANTED')

    @property
    def rtsp_url(self):
        return f'rtsp://127.0.0.1:{self.rtsp_port}/{self.stream}'
