"""Real over-budget and authority tests. Performance credit is intentionally excluded."""
from pathlib import Path
import sys
from driver import Client,scope
from dialogue import opening,payload
from faults import reaped
from worker import check,decode,encode,EMBED,QWEN
from workloads import retrieve


def test(root,out,lane):
    with Path(out).open('x') as f, Client(root,'serial2',stream=True,cache=True) as c:
        def log(**data):
            print(encode(data),file=f,flush=True)
        s=scope(3)
        c.bind(s,lane)
        if lane=='lookup':
            receipts=[]
            for batch in [1,2,6]:
                knowledge=retrieve(c.ask(s,lane,EMBED,receipts),batch)
                check([r[0] for r in knowledge['ranks']]==[0,1,2],'rank')
                log(batch=batch,ranks=knowledge['ranks'],sha=knowledge['vector_sha'],
                    tokens=[r['input_counts'] for r in knowledge['events']])
            for items in [['ok',' test'*2600],[' test'*1100,' test'*1100]]:
                ws=c.command('status')['workers']
                job=c.submit(s,lane,encode(dict(model=EMBED,input=items)))
                row=c.wait(job)
                log(**row)
                check(row['status']=='over_budget' and 'legs' not in row,'silent truncation')
                reaped(ws)
            c.command('hold',on=True)
            check(not c.command('status')['workers'],'residual process')
        else:
            check(lane in ('chat','review'),'role')
            # Within the byte and character envelope but beyond tokenizer budget.
            text='0 '*18000 if lane=='chat' else '0 '*9200
            req=payload([dict(role='user',content=text+' END')])
            j=c.submit(s,lane,req)
            row=c.wait(j)
            log(**row)
            check(row['status']=='over_budget' and 'legs' not in row and not c.deltas.get(j),'overrun')
            check(not c.command('status')['workers'],'residual after refusal')
            if lane=='chat':
                messages,_=opening(1,1)
                messages[-1]['content']='Count from one to twenty using a separate word for each number.'
                job=c.submit(s,lane,payload(messages))
                first=c.read()
                check(first.get('event')=='delta' and first['job']==job,'no provisional data')
                check(c.command('revoke',scope=s)['ok'],'revoke failed')
                result=c.wait(job)
                log(interrupted=result,provisional=len(c.deltas[job]))
                check(result['status']=='stale' and 'legs' not in result,'stale final')
                check(not c.command('status')['workers'],'revoked worker')
                check(not c.command('accept',id=job,scope=s,response='stale')['ok'],'stale acceptance')
        log(footprint=c.footprint())


if __name__=='__main__':
    test(*sys.argv[1:])
