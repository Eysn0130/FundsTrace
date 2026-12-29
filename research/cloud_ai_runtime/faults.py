"""Destructive tests touch only descendants launched by this isolated client."""
import os
from pathlib import Path
import signal
import sys
import time

from driver import Client, scope
from worker import CLOCK, EMBED, FIRST, check, decode, encode

EMBED_REQ=encode(dict(model=EMBED,input=['Synthetic index recovery.']))


def status(c,j,roles,timeout=60):
    end=CLOCK()+timeout*10**9
    while CLOCK()<end:
        state=c.command('status')
        check(state['active']==j,'job no longer active')
        if set(x['role'] for x in state['workers'] if x['pid'])==set(roles):
            return state['workers']
        time.sleep(.025)
    raise TimeoutError('startup')


def reaped(ws):
    for w in ws:
        for f in ('adapter','pid'):
            check(not Path('/proc',str(w[f])).exists(),'child still present')


def crash(c,w):
    # Resolve via pidfd and confirm both parent relationships and binary before signaling.
    pid=w['pid']
    fd=os.pidfd_open(pid)
    try:
        for child,parent in [(pid,w['adapter']),(w['adapter'],c.proc.pid)]:
            path=Path('/proc',str(child))
            check(int((path/'stat').read_text().split()[3])==parent,'unowned process')
            check(os.getpgid(child)==w['adapter'],'unowned group')
        check(Path('/proc',str(pid),'exe').resolve().name=='llama-server','foreign server')
        signal.pidfd_send_signal(fd,signal.SIGKILL)
    finally:
        os.close(fd)


def run(root,inputs,out):
    packets=decode(Path(inputs).read_bytes())
    with Path(out).open('x') as f, Client(root,'paired') as c:
        def log(**data):
            print(encode(data),file=f,flush=True)
        def expect(jid,reason):
            r=c.wait(jid)
            log(id=jid,status=r['status'],expected=reason,elapsed_ms=r.get('elapsed_ms'),
                queue_ms=r.get('queue_ms'),completed_legs=r.get('completed_legs'),
                generations=[leg['generation'] for leg in r.get('legs',{}).values()])
            check(r['status']==reason,'unexpected status')
            check(('legs' in r)==(reason=='ok'),'partial leak')
            return r
        a=scope(1)
        b=scope(2,case=2)
        ui=scope(3)
        index=scope(4)
        for s,lane in [(a,'pair'),(b,'pair'),(ui,'lookup'),(index,'index')]:
            c.bind(s,lane)
        def pair(s=a,ms=180000):
            return c.submit(s,'pair',packets[0],ms)
        def lookup():
            return c.submit(ui,'lookup',EMBED_REQ)
        # Pre-dispatch admission and forbidden role.
        expect(c.submit(a,'chat','{}'),'stale')
        expect(pair(ms=180001),'invalid_request')
        c.command('reserve',mib=10000)
        expect(pair(),'insufficient_memory')
        check(c.command('status')['starts']==0,'loaded under pressure')
        c.command('reserve',mib=0)
        # A waiting job must expire while the active request is loading.
        first=pair()
        queued=pair(b,ms=20)
        other=pair(b)
        c.command('cancel',id=other)
        expect(other,'cancelled')
        expect(queued,'timeout')
        ws=status(c,first,FIRST)
        duplicate=c.command('submit',id=first,scope=ui,lane='lookup',body=EMBED_REQ,ms=5000)
        check(duplicate=={'ack':'submit','ok':False,'reason':'duplicate'},'ambiguous job ID')
        log(duplicate=duplicate)
        expect(c.submit(ui,'lookup','{}'),'invalid_request')
        expect(c.submit(ui,'lookup',EMBED_REQ.replace('{','{"input":[], ')),'invalid_request')
        check(c.command('status')['active']==first,'invalid preemption')
        c.command('cancel',id=first)
        expect(first,'cancelled')
        reaped(ws)
        # Revocation during inference, session switch, rollback to same case.
        j=pair()
        ws=status(c,j,FIRST)
        check(c.command('revoke',scope=a)['ok'],'withdraw')
        expect(j,'stale')
        reaped(ws)
        expect(pair(),'stale')
        switch=scope(1,case=2,epoch=2,revision=2)
        c.bind(switch,'pair')
        old=pair(switch)
        a2=scope(1,epoch=3,grant=2)
        c.bind(a2,'pair')
        expect(old,'stale')
        expect(pair(a),'stale')
        check(not c.command('revoke',scope=a)['ok'],'revoked future')
        # Reserve just enough to threaten the worker envelope without reaching
        # the 1 GiB emergency threshold. Never apply real external pressure.
        j=pair(a2)
        ws=status(c,j,FIRST)
        c.command('reserve',mib=9000)
        expect(j,'pressure')
        reaped(ws)
        c.command('reserve',mib=0)
        # Active pressure, then a separate authorized retry after confirmed teardown.
        j=pair(a2)
        ws=status(c,j,FIRST)
        c.command('reserve',mib=16384)
        expect(j,'pressure')
        reaped(ws)
        c.command('reserve',mib=0)
        j=pair(a2)
        ws=status(c,j,FIRST)
        crash(c,next(x for x in ws if x['role']==FIRST[1]))
        expect(j,'worker_failed')
        reaped(ws)
        j=pair(a2)
        success=expect(j,'ok')
        check(all(z['generation']>max(y['generation'] for y in ws) for z in success['legs'].values()),'generation')
        # Timeout in flight on two warm processes.
        ws=c.command('status')['workers']
        expect(pair(a2,50),'timeout')
        reaped(ws)
        # Disjoint FIFOs within a priority, plus a lower tier preempted by lookup.
        j1=pair(a2)
        j2=pair(a2)
        j3=pair(b)
        j4=pair(b)
        for j in (j1,j3,j2,j4):
            expect(j,'ok')
        check(c.order[-4:]==[j1,j3,j2,j4],'unfair rotation')
        log(rotation=c.order[-4:])
        j=pair(a2)
        ws=status(c,j,FIRST)
        bg=c.submit(index,'index',EMBED_REQ)
        t=CLOCK()
        fore=lookup()
        expect(j,'preempted')
        reaped(ws)
        expect(fore,'ok')
        log(interactive_wait_ms=(CLOCK()-t)/1e6)
        check(c.command('status')['active'] is None and bg not in c.ready,'foreground grace')
        # Import hold releases even the warm knowledge server and discards queued work.
        ws=c.command('status')['workers']
        c.command('hold',on=True)
        expect(bg,'held')
        reaped(ws)
        expect(lookup(),'held')
        check(not c.command('status')['workers'],'resident during hold')
        c.command('hold',on=False)
        expect(lookup(),'ok')
        # Queue background work through the real 20 second quiet period.
        one=c.submit(index,'index',EMBED_REQ)
        after=expect(one,'ok')
        check(after['queue_ms']>=19000,'grace bypassed')
        ws=c.command('status')['workers']
        log(status=c.command('status'),footprint=c.footprint())
    reaped(ws)


if __name__=='__main__':
    run(*sys.argv[1:])
