"""Explicit local-only coturn owner, bounded logs/time and exact-child cleanup."""
from dataclasses import replace
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import struct
import sys
import subprocess
import tempfile
import threading
import time

from .ledger import Ledger


def challenge(port,realm,*,tls=None,tcp=False):
    body=struct.pack('!HHI',0x19,4,0x11000000)
    tx=secrets.token_bytes(12)
    request=struct.pack('!HHI',3,len(body),0x2112a442)+tx+body
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM) as raw:
        raw.settimeout(.2);raw.connect(('127.0.0.1',port))
        connection=tls.wrap_socket(raw,server_hostname='127.0.0.1') if tls else raw
        try:
            connection.sendall(request)
            data=b''
            while len(data)<20 or (tcp and len(data)<20+struct.unpack('!H',data[2:4])[0]):
                part=connection.recv(4096)
                if not part or len(data)+len(part)>4096:raise ValueError('TURN_READY_HEADER_INVALID')
                data+=part
                if not tcp:break
            if len(data)<20 or data[8:20]!=tx or struct.unpack('!H',data[:2])[0]!=0x113:raise ValueError('TURN_READY_HEADER_INVALID')
            attrs={};position=20
            while position+4<=len(data):
                kind,length=struct.unpack('!HH',data[position:position+4]);position+=4
                attrs[kind]=data[position:position+length];position+=(length+3)&~3
            if attrs.get(0x14)!=realm.encode() or attrs.get(9,b'')[:4]!=b'\x00\x00\x04\x01':
                raise ValueError('TURN_READY_AUTH_INVALID')
        finally:
            if connection is not raw:connection.close()


class LocalTurn:
    def __init__(self,profile,*,max_seconds=60):
        if profile.mode!='fixture':raise ValueError('TURN_LOCAL_RUNTIME_ONLY')
        if type(max_seconds) is not int or not 5<=max_seconds<=180:raise ValueError('TURN_RUNTIME_BUDGET_INVALID')
        self.profile=replace(profile,realm=profile.realm[:60]+'.'+secrets.token_hex(6))
        self.max_seconds=max_seconds;self.ledger=Ledger();self.process=None;self.reader=None
        self.root=None;self.error=None;self.cleanup_verified=False;self.last_resources=None;self._closed=False;self._deadline=None

    def __enter__(self):
        if self.process is not None:raise ValueError('TURN_RUNTIME_ALREADY_USED')
        self.profile.verify_binary()
        version=subprocess.run([self.profile.binary,'--version'],capture_output=True,timeout=2,check=True)
        if version.stdout.strip()!=b'4.6.3':raise ValueError('TURN_VERSION_MISMATCH')
        tls=None
        if self.profile.cert_file:
            from .config import private_text
            private_text(self.profile.key_file)
            try:
                context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(self.profile.cert_file,self.profile.key_file)
                tls=ssl.create_default_context(cafile=self.profile.cert_file)
            except Exception:raise ValueError('TURN_TLS_UNCONFIRMED') from None
        self._temporary=tempfile.TemporaryDirectory(prefix='zai-turn-',dir='/tmp')
        self.root=Path(self._temporary.name)
        try:
            path=self.root/'turn.conf'
            with path.open('x') as stream:
                path.chmod(0o600);stream.write(self.profile.render(directory=self.root,secret=self.profile.secret()))
            self._deadline=time.monotonic()+self.max_seconds
            guardian=Path(__file__).with_name('guardian.py')
            self.process=subprocess.Popen([sys.executable,str(guardian),'supervise',self.profile.binary,str(path),str(self.max_seconds)],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                env={'PATH':os.defpath,'LANG':'C'},cwd=self.root,close_fds=True)
            self.reader=threading.Thread(target=self._drain,daemon=True);self.reader.start()
            # coturn 4.6.3 Darwin's no-pthread-barrier shim sleeps five
            # seconds after binding sockets. A bound port is not readiness.
            end=time.monotonic()+(8 if sys.platform=='darwin' else 4)
            while True:
                if self.process.poll() is not None:raise RuntimeError('TURN_START_FAILED')
                try:
                    if self.profile.client_transport=='udp_tcp':challenge(self.profile.listen_port,self.profile.realm)
                    challenge(self.profile.listen_port,self.profile.realm,tcp=True)
                    if tls:challenge(self.profile.tls_port,self.profile.realm,tcp=True,tls=tls)
                    break
                except (OSError,ValueError) as error:
                    self._ready_failure=type(error).__name__+(':'+str(error) if isinstance(error,ValueError) else '')
                    if time.monotonic()>end:raise RuntimeError('TURN_LISTENER_UNCONFIRMED:'+self._ready_failure) from None
                    time.sleep(.05)
            return self
        except BaseException:
            self.close();raise

    def _drain(self):
        size=0
        try:
            while True:
                line=self.process.stdout.readline(4097)
                if not line:break
                size+=len(line)
                if len(line)>4096 or size>4*1024*1024:raise ValueError('TURN_LOG_LIMIT')
                self.ledger.consume(line.decode(errors='replace'))
        except Exception:
            self.error='TURN_ACCOUNTING_UNCONFIRMED'
            if self.process.poll() is None:self.process.terminate()

    def resources(self):
        if self.process is None or self.process.poll() is not None:return self.last_resources
        try:
            native=int((self.root/'turn.pid').read_text().strip())
            value=subprocess.run(['ps','-p',str(native),'-o','ppid=','-o','cputime=','-o','rss='],
                capture_output=True,text=True,timeout=1,check=True).stdout.split()
            if int(value[0])!=self.process.pid:raise ValueError('TURN_PROCESS_OWNER_UNCONFIRMED')
            cpu=value[1].replace('-',':').split(':');seconds=0.0
            for item in cpu:seconds=seconds*60+float(item)
            self.last_resources={'cpu_seconds':seconds,'rss_bytes':int(value[2])*1024,'sampled_at':time.time()}
        except Exception:self.last_resources=None
        return self.last_resources

    def status(self):
        if self.process and self.process.poll() is not None and not self._closed and self.error is None:
            self.error='TURN_RUNTIME_EXPIRED' if time.monotonic()>=self._deadline else 'TURN_PROCESS_ENDED'
        return self.ledger.snapshot()|{'running':bool(self.process and self.process.poll() is None),
            'error':self.error,'resources':self.resources(),'cleanup_verified':self.cleanup_verified}

    def close(self):
        self._closed=True
        if self.process:
            if self.process.stdin and not self.process.stdin.closed:self.process.stdin.close()
            if self.process.poll() is None:
                try:self.process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    self.process.terminate();self.process.wait(timeout=4)
            if self.reader:self.reader.join(timeout=2)
            if self.reader and self.reader.is_alive():raise RuntimeError('TURN_READER_NOT_STOPPED')
            self.process.stdout.close()
        if self.root:self._temporary.cleanup()
        self.cleanup_verified=bool(self.root and not self.root.exists() and (not self.process or self.process.poll() is not None))

    def __exit__(self,*args):self.close()
