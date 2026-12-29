"""Deterministic synthetic requests, independently scored after collection."""
import math
from pathlib import Path
import sys

from harness import Gate, inventory
from worker import CLOCK, EMBED, QWEN, Server, check, decode, encode, sha

DOCS = ['R1: The violet archive contains the basalt shipment. Reference V-240.',
        'R2: Silver library record for an optical lens. Reference S-645.',
        'R3: The green cabinet stores the cedar samples. Reference G-711.']
QUERIES = ['Which record mentions a basalt shipment?', 'Find the optical lens document.',
           'Where are cedar samples stored?']
QUERY_PREFIX = 'Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery: '


def retrieve(ask,batch=1,docs=DOCS,queries=QUERIES):
    check(len(docs)==len(DOCS) and len(queries)==len(QUERIES),'knowledge scope')
    inputs=list(docs)+[QUERY_PREFIX+q for q in queries]
    rows=[]
    events=[]
    for i in range(0,len(inputs),batch):
        items=inputs[i:i+batch]
        resp=ask(encode(dict(model=EMBED,input=items)))
        vec=decode(resp.pop('raw'))
        check(vec['model']==EMBED and len(vec['data'])==len(items),'embedding shape')
        for index,obj in enumerate(vec['data']):
            v=obj['embedding']
            check(obj['index']==index and len(v)==1024 and all(math.isfinite(z) for z in v),'vector')
            norm=math.sqrt(sum(z*z for z in v))
            check(norm>0,'zero vector')
            rows.append([z/norm for z in v])
        events.append(dict(**resp,usage=vec['usage']))
    ranks=[]
    for query in rows[len(DOCS):]:
        scores=[sum(a*b for a,b in zip(query,d)) for d in rows[:len(DOCS)]]
        ranks.append(sorted(range(len(scores)),key=lambda k:-scores[k]))
    return dict(ranks=ranks,events=events,vector_sha=sha(encode(rows).encode()))


def blind(packet):
    x=decode(packet)
    q=x['questions']['choice']
    prompt=(x['state']+'\n\n'+q['instructions']+'\n选项：\n'+
            '\n'.join(f'{k}：{v}' for k,v in q['criteria'].items())+
            '\n只回答一个 JSON 对象，choice 的值为选项代号。')
    return Gate(prompt,options=list(q['criteria']))


def foreground(source):
    return Gate('Use read_source_witness once for page R1. What is the reference code for the basalt shipment? '
                'Reply only with the code followed by [R1].',source=source,front=True)


def native(root,inputs,out):
    packets=decode(Path(inputs).read_bytes())
    inventory(root)
    with Path(out).open('x') as f:
        def log(**data):
            print(encode(data),file=f,flush=True)
        emb=Server(root,EMBED)
        try:
            log(ready=emb.info)
            kb=retrieve(emb.ask)
            log(kb=kb)
        finally:
            emb.close()
        server=Server(root,QWEN)
        try:
            log(ready=server.info)
            for mode,gate in [('blind',blind(packets[0])),('front',foreground(DOCS[kb['ranks'][0][0]]))]:
                try:
                    log(mode=mode,result=gate.run(root,lambda body:server.ask(body,360,mode=="blind")))
                except Exception as exc:
                    log(mode=mode,error=str(exc),methods=gate.methods,events=gate.events)
                    raise
        finally:
            server.close()


if __name__=='__main__':
    native(Path(sys.argv[1]),*sys.argv[2:])
