"""Bounded coturn 4.6.3 delta accounting, no raw log/username retention."""
import hashlib
import re
import threading

PREFIX=re.compile(r'session (\d{1,20}): (.*)')
USAGE=re.compile(r'(peer )?usage: realm=<[^>]*>, username=<([^>]*)>, rp=(\d+), rb=(\d+), sp=(\d+), sb=(\d+)$')
ALLOCATION=re.compile(r'(new|refreshed), realm=<[^>]*>, username=<([^>]*)>, lifetime=(\d+)')


class Ledger:
    def __init__(self):
        self.lock=threading.Lock();self.rows={};self.errors={};self.lines=0

    def consume(self,line):
        with self.lock:
            self.lines+=1
            match=PREFIX.search(line.strip())
            if not match:return
            sid,body=match.groups()
            usage=USAGE.match(body);allocation=ALLOCATION.match(body)
            error=re.search(r'processed, error (401|403|438|486|508):',body)
            if error:
                code=error[1];self.errors[code]=self.errors.get(code,0)+1
            if sid not in self.rows:
                if not (usage or allocation):return
                if len(self.rows)>=512:raise ValueError('TURN_LEDGER_LIMIT')
                self.rows[sid]={'active':False,'allocated':False,'closed':False,'binding_hash':None,'client_rx':0,'client_tx':0,'peer_rx':0,'peer_tx':0}
            row=self.rows[sid]
            if usage:
                peer,username,rp,rb,sp,sb=usage.groups()
                if username:row['binding_hash']=hashlib.sha256(username.encode()).hexdigest()[:24]
                # Native records are deltas and reset after each report; sum,
                # do not take max or deduplicate identical adjacent values.
                row[('peer' if peer else 'client')+'_rx']+=int(rb)
                row[('peer' if peer else 'client')+'_tx']+=int(sb)
            if allocation:
                kind,username,lifetime=allocation.groups()
                if int(lifetime)>0:row.update(active=True,allocated=True)
                row['binding_hash']=hashlib.sha256(username.encode()).hexdigest()[:24]
            if body.startswith('delete:'):row['active']=False
            if body.startswith('closed (2nd stage)'):row.update(active=False,closed=True)

    def snapshot(self):
        with self.lock:
            return {'accounting':'coturn_4.6.3_delta_io','active_allocations':sum(r['active'] for r in self.rows.values()),
                **{key:sum(r[key] for r in self.rows.values()) for key in ('client_rx','client_tx','peer_rx','peer_tx')},
                'allocations_created':sum(r['allocated'] for r in self.rows.values()),
                'closed_allocations':sum(r['allocated'] and r['closed'] for r in self.rows.values()),
                'observed_sessions':len(self.rows),'errors':dict(self.errors),
                'finality':'closed_sessions_final_active_sessions_may_be_unreported'}
