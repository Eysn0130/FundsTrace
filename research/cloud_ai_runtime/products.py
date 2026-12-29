"""Compare authentic local DSH flights and embedding calls via the Rust pipe."""
import collections
from pathlib import Path
import sys
from driver import Client, scope
from harness import inventory
from worker import CLOCK, EMBED, QWEN, check, decode, encode, sha
from workloads import DOCS, blind, foreground, retrieve


def run(root,inputs,out,mode='serial',cache=False):
    packets=decode(Path(inputs).read_bytes())
    inventory(root)
    with Path(out).open('x') as f:
        def log(**x):
            print(encode(x),file=f,flush=True)
        start=CLOCK()
        with Client(root,mode,cache) as c:
            s=scope(1)
            c.bind(s,'lookup')
            for rep in range(3):
                for batch in ([1,2,3,6] if rep%2==0 else [6,3,2,1]):
                    receipts=[]
                    before=CLOCK()
                    kb=retrieve(c.ask(s,'lookup',EMBED,receipts),batch)
                    log(kb=kb,rep=rep,batch=batch,receipts=receipts,ms=(CLOCK()-before)/1e6)
                    check([row[0] for row in kb['ranks']]==[0,1,2],'wrong knowledge result')
            for i,(lane,g) in enumerate([('review',blind(packets[0])),
                                ('chat',foreground(DOCS[kb['ranks'][0][0]]))],2):
                s=scope(i)
                c.bind(s,lane)
                receipts=[]
                ask=c.ask(s,lane,QWEN,receipts)
                # Each CLI starts with a new home, no authority from previous runs.
                try:
                    before=CLOCK()
                    seconds=360 if lane=='review' else 240
                    def send(body):
                        ms=seconds*1000-int((CLOCK()-before)/1e6)
                        check(ms>0,'turn deadline')
                        return ask(body,ms)
                    result=g.run(root,send,seconds)
                    check((lane=='review' and not result['delivered'] and len(result['events'])==1) or
                          (lane=='chat' and result['delivered'] and len(result['events'])==2),'delivery chain')
                    log(mode=lane,receipts=receipts,result=result)
                except Exception as exc:
                    log(mode=lane,receipts=receipts,error=str(exc),events=g.events,methods=g.methods)
                    raise
                finally:
                    check(c.command('revoke',scope=s)['ok'],'revocation')
            log(workers=c.command('status'))
        log(elapsed_ms=(CLOCK()-start)/1e6, **c.footprint())


def summarize(root,control,names):
    from score import dist
    from checked import result as checked_result
    def rows(n):
        body,_=checked_result(root/n,'workloads' if n==control else 'products')
        return [decode(l) for l in body.splitlines()]
    base=rows(control)
    k0=base[1]['kb']
    baseline={k:x['result'] for k,x in zip(('review','chat'),base[3:])}
    def report(lane,x):
        a=x['answer']
        es=x['events']
        return dict(answer_sha256=sha(a.encode()),matched_control=a==baseline[lane]['answer'],
                    prompt_bytes_matched=[e['request'] for e in es]==[e['request'] for e in baseline[lane]['events']],
                    correct=(decode(a)=={'choice':decode((root/'oracle').read_bytes())[0]['answer']}
                             if lane=='review' else a.replace(' ','')=='V-240[R1]'),
                    tool_deliveries=x['methods'].count('tools/call'),
                    total_ms=round(x['ms'],3),other_including_queue_load_ms=round(x['ms']-sum(e['ms'] for e in es),3),
                    native=[{k:e[k] for k in ('usage','peak_kib','first_ms','ms','request','response','native','timings','budget','preflight_ms') if k in e}
                            for e in es])
    out={control:dict(sha256=sha((root/control).read_bytes()),rank=k0['ranks'],
        vector_sha256=k0['vector_sha'],kb_native_ms=sum(e['ms'] for e in k0['events']),
        workers=[x['ready'] for x in base if 'ready' in x],
        **{k:report(k,v) for k,v in baseline.items()})}
    for name in names:
        data=rows(name)
        batches=collections.defaultdict(list)
        entry=dict(sha256=sha((root/name).read_bytes()),**data[-1])
        seen={}
        for x in data[:-1]:
            if 'workers' in x:
                continue
            for leg in x['receipts']:
                check(leg['rust_dispatch'] and leg['status']=='ok','dispatcher')
                w=leg['worker']
                check(seen.setdefault(w['role'],w)==w,'unexpected worker reload')
            if 'kb' in x:
                batches[x['batch']].append(x)
            elif 'mode' in x:
                item=report(x['mode'],x['result'])
                item['queue_ms']=[leg['queue_ms'] for leg in x['receipts']]
                item['elapsed_ms']=[leg['elapsed_ms'] for leg in x['receipts']]
                entry[x['mode']]=item
        entry['workers']=seen
        entry['batches']={}
        for b,xs in batches.items():
            timed=[x for x in xs if x['batch']!=1 or x['rep']!=0]
            entry['batches'][b]=dict(runs=len(xs),warm_total_ms=dist(x['ms'] for x in timed),
                per_run_ms=[round(x['ms'],3) for x in xs],rank_parity=sum(x['kb']['ranks']==k0['ranks'] for x in xs),
                vector_parity=sum(x['kb']['vector_sha']==k0['vector_sha'] for x in xs),
                correct=sum(r[0]==i for x in xs for i,r in enumerate(x['kb']['ranks'])))
        out[name]=entry
    return out


if __name__=='__main__':
    if sys.argv[1]=='score':
        import json
        print(json.dumps(summarize(Path(sys.argv[2]),sys.argv[3],sys.argv[4:]),indent=2))
    else:
        run(Path(sys.argv[1]),*sys.argv[2:])
