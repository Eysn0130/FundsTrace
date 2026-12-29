"""Serial control without the Rust dispatcher."""
from pathlib import Path
import sys
import threading
from worker import CLOCK, FIRST, Server, decode, encode


def run(root,inputs,output,threads=4):
    with Path(output).open('x') as f:
        def log(entry):
            print(encode(entry),file=f,flush=True)
        packets=decode(Path(inputs).read_bytes())
        start=CLOCK()
        servers={}
        done=threading.Event()
        sample=None
        peak=count=0
        def measure():
            nonlocal peak,count
            while not done.is_set():
                total=0
                for s in servers.values():
                    try:
                        lines=Path(f'/proc/{s.proc.pid}/status').read_text().splitlines()
                        total+=int(next(l.split()[1] for l in lines if l.startswith('VmRSS:')))
                    except (StopIteration, OSError):
                        return
                peak=max(peak,total)
                count+=1
                done.wait(.025)
        try:
            for role in FIRST:
                servers[role]=Server(root,role,threads)
                log(dict(ready=servers[role].info))
            sample=threading.Thread(target=measure)
            sample.start()
            for i,packet in enumerate(packets):
                issued=CLOCK() if i else start
                for role,s in servers.items():
                    left=180-(CLOCK()-issued)/1e9
                    if left<=0:
                        raise TimeoutError('shared pair deadline')
                    result=s.ask(packet,left)
                    log(dict(i=i,role=role,host_pair_ms=(CLOCK()-issued)/1e6,
                             **result))
        finally:
            done.set()
            if sample is not None:
                sample.join()
            for s in servers.values():
                s.close()
            log(dict(elapsed_ms=(CLOCK()-start)/1e6,sampled_server_rss_kib=peak,samples=count))


if __name__=='__main__':
    run(*sys.argv[1:4])
