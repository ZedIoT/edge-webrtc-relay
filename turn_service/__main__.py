"""Print a secret-free TURN config preview, or explicitly run a loopback fixture."""
import argparse
import json
import time
from .config import Profile
from .runtime import LocalTurn


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile',required=True)
    parser.add_argument('--run-local',action='store_true')
    parser.add_argument('--seconds',type=int,default=30)
    args=parser.parse_args()
    try:
        profile=Profile.load(args.profile)
        if not args.run_local:
            print(profile.render(directory='/tmp/zedaihub-turn-review'))
            return 0
        if not 1<=args.seconds<=120:raise ValueError('TURN_RUNTIME_BUDGET_INVALID')
        with LocalTurn(profile,max_seconds=args.seconds+12) as service:
            deadline=time.monotonic()+args.seconds
            while time.monotonic()<deadline and service.process.poll() is None:time.sleep(.2)
            status=service.status()
        print(json.dumps(status|{'cleanup_verified':service.cleanup_verified},sort_keys=True))
        return 0 if status['error'] is None else 1
    except Exception:
        print(json.dumps({'status':'unconfirmed','reason':'turn_configuration_or_runtime_unconfirmed'}));return 1


if __name__=='__main__':raise SystemExit(main())
