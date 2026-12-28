"""Independent EOF/deadline guard for one pinned coturn child, not a daemon."""
import ctypes
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time


def execute(binary,config,parent):
    if sys.platform.startswith('linux'):
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.prctl(1,signal.SIGKILL,0,0,0)!=0 or os.getppid()!=parent:raise SystemExit(1)
    os.execv(binary,[binary,'-c',config])


def supervise(binary,config,seconds):
    if not 5<=seconds<=180:raise ValueError('TURN_RUNTIME_BUDGET_INVALID')
    child=None;stopped=[False]
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:stopped.__setitem__(0,True))
    try:
        child=subprocess.Popen([sys.executable,__file__,'exec',binary,config,str(os.getpid())],
            stdin=subprocess.DEVNULL,stdout=sys.stdout,stderr=sys.stdout,close_fds=True)
        end=time.monotonic()+seconds
        while child.poll() is None and not stopped[0] and time.monotonic()<end:
            ready,_,_=select.select([sys.stdin],[],[],.1)
            if ready and not os.read(sys.stdin.fileno(),1):break
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            try:child.wait(timeout=2)
            except subprocess.TimeoutExpired:child.kill();child.wait(timeout=1)
        path=Path(config)
        if path.name=='turn.conf' and path.parent.name.startswith('zai-turn-'):
            for name in ('turn.conf','turn.pid'):(path.parent/name).unlink(missing_ok=True)
            try:path.parent.rmdir()
            except OSError:pass
    return 0 if child is not None and child.returncode==0 else 1


if __name__=='__main__':
    try:
        if sys.argv[1]=='exec':execute(sys.argv[2],sys.argv[3],int(sys.argv[4]))
        else:raise SystemExit(supervise(sys.argv[2],sys.argv[3],int(sys.argv[4])))
    except Exception:raise SystemExit(1) from None
