"""Fault tests of disposable process ancestry, only within a private PID namespace."""
import ctypes
import os
from pathlib import Path
import signal
import socket
import sys
import time

from driver import Client,scope
from faults import status,reaped
from worker import CLOCK,FIRST,check,decode,encode


def start(root,packet):
    client=Client(root,'paired')
    s=scope(1)
    client.bind(s,'pair')
    return client,client.submit(s,'pair',packet)


def stop_owned(client):
    # The helper has no access to host processes and addresses only its child.
    pid=client.proc.pid
    fd=os.pidfd_open(pid)
    try:
        check(int(Path(f'/proc/{pid}/stat').read_text().split()[3])==os.getpid() and
              Path(f'/proc/{pid}/exe').resolve().name=='ft-lab','not this test child')
        signal.pidfd_send_signal(fd,signal.SIGKILL)
    finally:
        os.close(fd)
    check(client.proc.wait(timeout=5)==-signal.SIGKILL,'unconfirmed stop')
    client.proc.stdin.close()
    client.proc.stdout.close()


def wait_orphans():
    deadline=CLOCK()+5_000_000_000
    reaped=[]
    while CLOCK()<deadline:
        try:
            pid,code=os.waitpid(-1,os.WNOHANG)
        except ChildProcessError:
            return reaped
        if pid:
            reaped.append([pid,os.waitstatus_to_exitcode(code)])
        else:
            time.sleep(.01)
    raise TimeoutError('unreaped child')


def run(root,packets,out):
    check(socket.if_nameindex()==[(1,'lo')] and os.getppid()==2
          and Path('/proc/1/comm').read_text().strip()=='bwrap','private meter required')
    check(ctypes.CDLL(None).prctl(36,1,0,0,0)==0,'subreaper')
    packet=decode(Path(packets).read_bytes())[0]
    with Path(out).open('x') as f:
        def log(**x):
            print(encode(x),file=f,flush=True)
        # Once while imports/startup are in progress, once with both live.
        for phase in ['loading','inference']:
            client,job=start(root,packet)
            try:
                if phase=='loading':
                    state=client.command('status')
                    ws=state['workers']
                    check(len(ws)==2 and state['active']==job,'launch order')
                else:
                    ws=status(client,job,FIRST)
                start_ns=CLOCK()
                stop_owned(client)
                children=wait_orphans()
                check(len(children)>=len(ws),'missing orphan evidence')
                for w in ws:
                    check(not Path('/proc',str(w['adapter'])).exists(),'live adapter')
                    if w['pid']:
                        check(not Path('/proc',str(w['pid'])).exists(),'live server')
                log(phase=phase,workers=ws,subreaped=children,elapsed_ms=(CLOCK()-start_ns)/1e6)
            finally:
                if client.proc.poll() is None:
                    client.__exit__()
        # Independent new host and authority. Never resume a half-complete pair.
        client,job=start(root,packet)
        with client:
            result=client.wait(job)
            check(result['status']=='ok' and not result['reuse'] and len(result['legs'])==2,'restart')
            ws=client.command('status')['workers']
            log(restart=True,input=result['input_digest'],scope=result['scope_digest'],
                workers=ws,outputs={k:v['result']['response'] for k,v in result['legs'].items()},
                footprint=client.footprint())
        reaped(ws)
        check(not wait_orphans(),'unreaped at clean shutdown')


if __name__=='__main__':
    run(*sys.argv[1:])
