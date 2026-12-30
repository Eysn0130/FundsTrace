"""Placement observer for three distinct controllers. No answers or scoring inputs."""
from pathlib import Path
import os
import socket
import subprocess
import sys

import pin_plan as plan
import lane_live as live
from lane_live import CLOCK, FIRST, M22, check, decode, encode, sha, stat
from driver import Client

PIN = Path('/lab/ft25-pin')
CONTRACT = 'bfcbef57fafe9cafb652def337aef0bdbc9b13861529f3a8aad6269eb60349de'
EXTRA = ('slot','placement','task_change','thread','tasks','tid','get_affinity','cpu',
         'task_owner','affinity','set_affinity','parent_mask','topology','numa','receipt',
         'wrong_callback','wrong_worker','generation','adapter','mask','worker')
SAFE = (*live.DENIALS,*EXTRA,'host_error')


def header(policy):
    check(policy in plan.MASKS,'placement')
    return dict(schema=plan.PROTOCOL,policy=policy,registration=CONTRACT,prior=plan.CANDIDATE,
                allowed=plan.CPU,domains=plan.GROUPS,masks=plan.MASKS[policy])


class Placed(live.Pipe):
    def __init__(self,root,data):
        self.policy=data['policy']
        self.mode='two'
        self.binary=data['binary']
        self.boot=None
        check(self.policy in plan.MASKS and data['mode']==self.mode
              and self.binary==sha(PIN.read_bytes()) and self.binary not in (M22,plan.CANDIDATE),
              'controller')
        self.proc=subprocess.Popen([PIN,root,plan.BASE,self.mode,self.policy],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,env={'PATH':'/usr/bin'})

    def hello(self):
        result=super().hello()
        check(result['placement']==header(self.policy) and result['reference']==M22,'placement')
        return result


def keys(pid):
    return sorted(int(p.name) for p in Path('/proc',str(pid),'task').iterdir())


def live_mask(pid,allowed):
    before=keys(pid)
    check(pid in before and all(t>1 and sorted(os.sched_getaffinity(t))==allowed for t in before),
          'affinity')
    check(keys(pid)==before,'task_change')
    return len(before)


def member(parent,policy,role,slot,info):
    mask=plan.MASKS[policy][slot] if policy in plan.MASKS else plan.CPU
    pid=info['pid']
    adapter,group,birth=stat(pid)
    check(group==adapter and info['role']==role and info['birth']==birth
          and stat(adapter)[:2]==(parent,adapter),'adapter')
    counts=dict(mask=mask,adapter_threads=live_mask(adapter,mask),native_threads=live_mask(pid,mask))
    check(stat(pid)==(adapter,adapter,birth) and stat(adapter)[:2]==(parent,adapter),'worker')
    return dict(slot=slot,adapter=adapter,pid=pid,birth=birth,proof=counts)


class Arrival:
    """The same independent pre-return kernel check applies to every arm."""
    def __init__(self,service,data,trace):
        self.service,self.policy=service,data['policy']
        self.receipts=trace['arrivals']

    def __getattr__(self,k):
        return getattr(self.service,k)

    def read(self):
        r=self.service.read()
        if r.get('status')=='ok' and 'legs' in r:
            stamp=CLOCK()
            parent=self.service.proc.pid
            check(sorted(os.sched_getaffinity(parent))==plan.CPU,'parent_mask')
            group=[]
            for i,key in enumerate(FIRST):
                leg=r['legs'][key]
                slot=leg['generation']-1
                check(type(slot) is int and (slot==0 if i==0 else slot in (1,2)),'slot')
                group.append(member(parent,self.policy,key,slot,leg['worker']))
            self.receipts.append(dict(id=r['id'],before=stamp,after=CLOCK(),group=group))
        return r


def open_one(root,data):
    if data['policy']=='serial':
        check(data['mode']=='serial' and data['binary']==M22,'serial')
        return Client(root,'serial')
    if data['policy']=='two':
        check(data['mode']=='two' and data['binary']==plan.CANDIDATE,'prior')
        return live.Pipe(root,'two',plan.CANDIDATE)
    return Placed(root,data)


def run(root):
    check(os.getpid()==3 and os.getppid()==2 and socket.if_nameindex()==[(1,'lo')],'isolation')
    data=decode(Path('/lab/material').read_bytes())
    k=data['policy']
    check(plan.pin(plan.contract())==CONTRACT and plan.name(k)==data['mode'] and
          data['schedule'] in (plan.waves(6),plan.waves(3)) and len(data['packets'])==24,'plan')
    trace=dict(version=live.VERSION,mode=data['mode'],policy=k,roster={},waves=[],arrivals=[],
               profile=data['profile'],denial=None,complete=False,begin_ns=CLOCK())
    try:
        check(sorted(os.sched_getaffinity(0))==plan.CPU,'parent_mask')
        with open_one(root,data) as parent:
            live.serve(Arrival(parent,data,trace),trace,root,data)
        check(len(trace['arrivals'])==24 and sorted(os.sched_getaffinity(0))==plan.CPU,'scope')
        trace['complete']=True
    except Exception as exc:
        trace['denial']=str(exc) if str(exc) in SAFE else 'host_error'
        raise
    finally:
        trace['closed_ns']=CLOCK()
        if not trace['complete']:
            with Path('/results/refusal').open('x') as f:
                print(encode(live.refusal(trace)),file=f)
        with Path('/results/measurement').open('x') as f:
            print(encode(trace),file=f)


if __name__=='__main__':
    run(Path(sys.argv[1]))
