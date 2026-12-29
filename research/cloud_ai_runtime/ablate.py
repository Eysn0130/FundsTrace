"""Direct, fixed CPU ablations. These processes are outside the Rust candidate."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import resource
import sys

from harness import inventory
from worker import CLOCK, FIRST, EMBED, QWEN, Server, check, decode, encode
from workloads import blind, foreground, retrieve, DOCS

# Each change creates a different experimental identity. No threshold transfer.
PROFILES={
    'stock':[], 'v1.2.0':[], 'threads1':[], 'threads2':[], 'threads3':[],
    'mmap':['--load-mode','mmap'], 'read':['--load-mode','none'],
    'flash':['--flash-attn','on'], 'noflash':['--flash-attn','off'],
    'q8':['--cache-type-k','q8_0','--cache-type-v','q8_0','--flash-attn','on'],
    'q4':['--cache-type-k','q4_0','--cache-type-v','q4_0','--flash-attn','on'],
    'ub128':['--ubatch-size','128'], 'ub1024':['--ubatch-size','1024'],
    'ngram':['--spec-type','ngram-simple'],
    'slots':['--cont-batching'], 'no_cb':['--no-cont-batching'],
}


class Experiment:
    def __init__(self,label):
        self.label=label
        self.threads=int(label[-1]) if label.startswith('threads') else 4
        self.slots=2 if label in ('slots','no_cb') else 1

    def launch(self,role):
        if role!=QWEN:
            check(self.label not in ('ub128','ub1024','ngram','q4','q8'),'irrelevant optimization')
        if self.slots==2 and role==QWEN:
            # Validate two full-context slots only if both fit without relying
            # on reclaimed active working sets. Never halve the context.
            check(int(Path('/sys/fs/cgroup/memory.max').read_text())>=24<<30,'two 32K slots not admitted')
        return ('b13368' if self.label=='v1.2.0' else 'b12548',self.slots,PROFILES[self.label])


def trial(label,role,root,packets,save):
    spec=Experiment(label)
    start=CLOCK()
    before=resource.getrusage(resource.RUSAGE_CHILDREN)
    with closing(Server(root,role,spec.threads,experiment=spec)) as server:
        save(event='ready',worker=server.info)
        if role==EMBED:
            for b in (1,6):
                save(event='kb',batch=b,**retrieve(server.ask,b))
        elif role in FIRST:
            # Two fixed complementary pairs with an ambiguous and a unique case.
            # Reverse the *same* evidence. Every input remains unmodified.
            for pair in [(0,4),(1,5)]:
                with ThreadPoolExecutor(spec.slots) as pool:
                    pending=[pool.submit(server.ask,packets[i]) for i in pair]
                    for i,r in zip(pair,pending):
                        save(event='first',index=i,**r.result())
        else:
            for kind,g in [('blind',blind(packets[0])),('front',foreground(DOCS[0]))]:
                t=360 if kind=='blind' else 240
                anchor=CLOCK()
                def ask(body):
                    remaining=t-(CLOCK()-anchor)/1e9
                    check(remaining>0,'turn deadline')
                    return server.ask(body,remaining,kind=='blind')
                save(event=kind,**g.run(root,ask,t))
    after=resource.getrusage(resource.RUSAGE_CHILDREN)
    save(event='end',wall_ms=(CLOCK()-start)/1e6,major_faults=after.ru_majflt-before.ru_majflt,
         cpu_s=after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime)


def run(root,inputs,output,group,labels):
    roles={'first':FIRST,'qwen':[QWEN],'all':[*FIRST,EMBED,QWEN],'kb':[EMBED]}[group]
    if QWEN in roles:
        inventory(root)
    packets=decode(Path(inputs).read_bytes())
    with Path(output).open('x') as f:
        for label in labels:
            check(label in PROFILES,'unknown experiment')
            for role in roles:
                def save(**item):
                    print(encode(dict(profile=label,role=role,**item)),file=f,flush=True)
                start=CLOCK()
                try:
                    trial(label,role,root,packets,save)
                except (ValueError,RuntimeError,OSError,KeyError) as e:
                    save(event='failed',error=str(e)[:160],elapsed_ms=(CLOCK()-start)/1e6)


if __name__=='__main__':
    run(Path(sys.argv[1]),*sys.argv[2:5],sys.argv[5:])
