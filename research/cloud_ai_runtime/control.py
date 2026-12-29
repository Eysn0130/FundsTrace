"""Serial control without the Rust dispatcher."""
from pathlib import Path
import sys
from worker import CLOCK, FIRST, Server, decode, encode


def run(root,inputs,output,threads=4):
    with Path(output).open('x') as f:
        def log(entry):
            print(encode(entry),file=f,flush=True)
        packets=decode(Path(inputs).read_bytes())
        start=CLOCK()
        servers={}
        try:
            for role in FIRST:
                servers[role]=Server(root,role,threads)
                log(dict(ready=servers[role].info))
            for i,packet in enumerate(packets):
                for role,s in servers.items():
                    log(dict(i=i,role=role,**s.ask(packet)))
        finally:
            for s in servers.values():
                s.close()
            log(dict(elapsed_ms=(CLOCK()-start)/1e6))


if __name__=='__main__':
    run(*sys.argv[1:4])
