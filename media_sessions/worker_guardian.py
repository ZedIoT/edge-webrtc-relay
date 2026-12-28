"""Task-owned media subprocess: lease timeout and owner-pipe EOF both stop it.

Invoked only by worker.py. Control is a private anonymous pipe, not a socket/API.
No credentials or media are written to stdout/stderr.
"""
import ctypes
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time


def exec_worker(binary, config, parent):
    if sys.platform.startswith('linux'):
        # Set in this fresh single-threaded interpreter, never preexec_fn in the
        # multithreaded Connector. Survives exec and kills go2rtc on guardian loss.
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.prctl(1,signal.SIGKILL,0,0,0)!=0 or os.getppid()!=parent:
            raise SystemExit('worker parent unavailable')
    os.execv(binary,[binary,'-config',config])


def supervise(binary, config):
    process=None
    try:
        readable,_,_=select.select([sys.stdin],[],[],5)
        if not readable:return
        first=sys.stdin.readline(128)
        deadline=float(first)
        started=time.monotonic()
        if not started<deadline<=started+16:return
        process=subprocess.Popen([sys.executable,__file__,'exec',binary,config,str(os.getpid())],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)
        while process.poll() is None and time.monotonic()<deadline:
            ready,_,_=select.select([sys.stdin],[],[],min(.1,max(0,deadline-time.monotonic())))
            if ready:
                line=sys.stdin.readline(128)
                if not line:break
                proposed=float(line)
                now=time.monotonic()
                if not now<proposed<=min(now+16,started+300):break
                deadline=proposed
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:process.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                process.kill();process.wait(timeout=1)
        # Only the directory explicitly made for this worker; root is mode0700.
        path=Path(config)
        if path.name=='go2rtc.json' and path.parent.name.startswith('zai-media-'):
            try:path.unlink();path.parent.rmdir()
            except OSError:pass


if __name__=='__main__':
    try:
        if sys.argv[1]=='exec':exec_worker(sys.argv[2],sys.argv[3],int(sys.argv[4]))
        else:supervise(sys.argv[2],sys.argv[3])
    except Exception:
        raise SystemExit(1) from None
