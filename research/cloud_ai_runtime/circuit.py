"""Start with a deliberately absent D3 volume, prove refusal and independent recovery."""
from pathlib import Path
import socket
import sys
from driver import Client,scope
from faults import EMBED_REQ,reaped
from worker import EMBED,FIRST,check,decode,encode,sha


def run(root,packets,out):
    root=Path(root)
    check(socket.if_nameindex()==[(1,'lo')] and not (root/(FIRST[1]+'.gguf')).exists(),
          'this test requires a private namespace missing its D3 mount')
    packet=decode(Path(packets).read_bytes())[0]
    with Path(out).open('x') as f, Client(root,'paired') as c:
        def log(**data):
            print(encode(data),file=f,flush=True)
        a,b=scope(1),scope(2,case=2)
        c.bind(a,'pair')
        c.bind(b,'lookup')
        for expected,starts in [('worker_failed',2),('worker_failed',4),('circuit_open',4)]:
            j=c.submit(a,'pair',packet)
            row=c.wait(j)
            state=c.command('status')
            check(row['status']==expected and row.get('completed_legs',0)==0 and 'legs' not in row
                  and not state['workers'] and state['starts']==starts,'bad startup disposition')
            log(outcome=row,starts=starts)
        # A different role can operate under its own valid authority.
        ans=c.invoke(b,'lookup',EMBED_REQ)
        ev=ans['legs'][EMBED]['result']
        check(ev['request']==sha(EMBED_REQ.encode()) and
              ev['response']==sha(ev['raw'].encode()),'embedding recovery')
        old=c.command('status')['workers']
        c.command('hold',on=True)
        reaped(old)
        log(role=EMBED,worker=ans['legs'][EMBED]['worker'],response=ev['response'],
            footprint=c.footprint())


if __name__=='__main__':
    run(*sys.argv[1:])
