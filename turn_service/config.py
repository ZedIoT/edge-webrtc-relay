"""No live server changes; credentials resolve only for an explicit local run."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
from dataclasses import dataclass,field

# Allow overrides are deliberately absent in candidate mode.
DENIED=('0.0.0.0-0.255.255.255','10.0.0.0-10.255.255.255','100.64.0.0-100.127.255.255',
 '127.0.0.0-127.255.255.255','169.254.0.0-169.254.255.255','172.16.0.0-172.31.255.255',
 '192.168.0.0-192.168.255.255','198.18.0.0-198.19.255.255','224.0.0.0-255.255.255.255',
 '::-::1','fc00::-fdff:ffff:ffff:ffff:ffff:ffff:ffff:ffff','fe80::-febf:ffff:ffff:ffff:ffff:ffff:ffff:ffff',
 'ff00::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff')


def private_text(path):
    path=Path(path)
    info=path.lstat()
    if (not path.is_absolute() or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
            or info.st_uid!=os.geteuid() or info.st_mode&0o077 or info.st_size>65536):
        raise ValueError('TURN_PRIVATE_FILE_REQUIRED')
    return path.read_text()


def safe_path(value):
    if not isinstance(value,str) or not re.fullmatch(r'/[A-Za-z0-9_./-]+',value) or '..' in Path(value).parts:
        raise ValueError('TURN_SAFE_PATH_REQUIRED')
    return value


@dataclass(frozen=True)
class Profile:
    mode:str
    binary:str
    binary_sha256:str
    client_transport:str='tcp'
    listen_ip:str='127.0.0.1'
    relay_ip:str='127.0.0.1'
    listen_port:int=3478
    tls_port:int=5349
    relay_min:int=55000
    relay_max:int=55031
    realm:str='zedaihub.local'
    user_quota:int=2
    total_quota:int=8
    max_bps:int=262144
    bps_capacity:int=2097152
    allocation_lifetime:int=20
    secret_ref:dict=field(default_factory=dict,repr=False)
    cert_file:str|None=None
    key_file:str|None=field(default=None,repr=False)
    external_ip:str|None=None

    def __post_init__(self):
        if self.mode not in ('fixture','candidate'):raise ValueError('TURN_MODE_INVALID')
        if self.client_transport not in ('tcp','udp_tcp'):raise ValueError('TURN_TRANSPORT_INVALID')
        safe_path(self.binary)
        if not re.fullmatch(r'[a-f0-9]{64}',self.binary_sha256):raise ValueError('TURN_BINARY_PIN_REQUIRED')
        for value in (self.listen_ip,self.relay_ip):
            addr=ipaddress.ip_address(value)
            if addr.version!=4 or addr.is_unspecified or addr.is_multicast:raise ValueError('TURN_BIND_INVALID')
            if self.mode=='fixture' and str(addr)!='127.0.0.1':raise ValueError('TURN_LOCAL_ONLY')
        for value in (self.listen_port,self.tls_port,self.relay_min,self.relay_max):
            if type(value) is not int or not 1024<=value<=65535:
                # Only an explicitly planned dedicated TLS443 endpoint is allowed.
                if not (value==self.tls_port==443 and self.mode=='candidate'):raise ValueError('TURN_PORT_INVALID')
        if (self.listen_port==self.tls_port or self.relay_min>self.relay_max or self.relay_max-self.relay_min>255
                or any(self.relay_min<=p<=self.relay_max for p in (self.listen_port,self.tls_port))):
            raise ValueError('TURN_PORT_RANGE_INVALID')
        for key,low,high in [('user_quota',1,8),('total_quota',1,64),('max_bps',8192,8388608),
                             ('bps_capacity',8192,67108864),('allocation_lifetime',10,20)]:
            value=getattr(self,key)
            if type(value) is not int or not low<=value<=high:raise ValueError('TURN_LIMIT_INVALID')
        if self.total_quota<self.user_quota or self.bps_capacity<self.max_bps:raise ValueError('TURN_LIMIT_INVALID')
        if not re.fullmatch(r'[A-Za-z0-9.-]{1,80}',self.realm):raise ValueError('TURN_REALM_INVALID')
        if (not isinstance(self.secret_ref,dict) or set(self.secret_ref) not in ({'file'},{'env'})
                or not isinstance(next(iter(self.secret_ref.values())),str)):
            raise ValueError('TURN_SECRET_REFERENCE_REQUIRED')
        if 'file' in self.secret_ref:safe_path(self.secret_ref['file'])
        elif not re.fullmatch(r'[A-Z][A-Z0-9_]{2,80}',self.secret_ref['env']):raise ValueError('TURN_SECRET_REFERENCE_INVALID')
        if (self.cert_file is None)!=(self.key_file is None):raise ValueError('TURN_TLS_PAIR_REQUIRED')
        if self.mode=='candidate' and not self.cert_file:raise ValueError('TURN_TLS_REQUIRED')
        for value in (self.cert_file,self.key_file):
            if value is not None:safe_path(value)
        if self.external_ip:
            if self.mode=='fixture' or ipaddress.ip_address(self.external_ip).version!=4:raise ValueError('TURN_EXTERNAL_IP_INVALID')

    @classmethod
    def load(cls,path):return cls(**json.loads(private_text(path)))

    def secret(self):
        value=private_text(self.secret_ref['file']).strip() if 'file' in self.secret_ref else os.environ.get(self.secret_ref['env'],'')
        if not re.fullmatch(r'[A-Za-z0-9_+/=-]{32,256}',value):raise ValueError('TURN_SECRET_UNCONFIRMED')
        return value

    def render(self,*,directory,secret=None):
        if secret is not None and not re.fullmatch(r'[A-Za-z0-9_+/=-]{32,256}',secret):raise ValueError('TURN_SECRET_INVALID')
        directory=safe_path(str(directory))
        lines=[f'listening-ip={self.listen_ip}',f'relay-ip={self.relay_ip}',f'listening-port={self.listen_port}',
            f'tls-listening-port={self.tls_port}',f'min-port={self.relay_min}',f'max-port={self.relay_max}',
            f'realm={self.realm}','fingerprint','use-auth-secret',
            ('static-auth-secret='+secret) if secret is not None else '# PREVIEW ONLY: shared secret omitted; not an installable config',
            'no-cli','no-tcp-relay','no-multicast-peers','no-dtls','no-tlsv1','no-tlsv1_1','no-software-attribute',
            'relay-threads=1',f'user-quota={self.user_quota}',f'total-quota={self.total_quota}',
            f'max-bps={self.max_bps}',f'bps-capacity={self.bps_capacity}',
            f'max-allocate-lifetime={self.allocation_lifetime}','max-allocate-timeout=3',
            'stale-nonce=60','verbose','simple-log','log-file=stdout',f'pidfile={directory}/turn.pid']
        if self.client_transport=='tcp':lines+=['no-udp']
        lines += ['denied-peer-ip='+value for value in DENIED]
        if self.mode=='fixture':lines+=['allow-loopback-peers','allowed-peer-ip=127.0.0.1']
        if self.cert_file:lines += ['cert='+self.cert_file,'pkey='+self.key_file]
        else:lines+=['no-tls']
        if self.external_ip:lines+=['external-ip='+self.external_ip+'/'+self.relay_ip]
        return '\n'.join(lines)+'\n'

    def verify_binary(self):
        path=Path(self.binary);info=path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_mode&0o022 or hashlib.sha256(path.read_bytes()).hexdigest()!=self.binary_sha256:
            raise ValueError('TURN_BINARY_MISMATCH')
