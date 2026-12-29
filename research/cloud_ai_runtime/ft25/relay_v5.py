"""Exercise the pinned knowledge Relay with actual M22 Rust embedding calls.

Only synthetic, previously published host retrieval material is exposed here.
The relay does not overlap the registered DSH diagnostic or share a scope with it.
"""
from contextlib import closing
from http.client import HTTPConnection
import math
from pathlib import Path
import secrets
import socket
import sys
from time import monotonic_ns

from app.services.knowledge.relay import Relay
from retrieve_v2 import MODEL,PINNED,QUERIES,authority,binding,corpus,normalize,payload,proof
from driver import Client
from worker import EMBED,QWEN,check,decode,encode,sha

PATH='/v1/embeddings'
CHAT='/v1/chat/completions'
# Distinct full sessions, same bytes, return to the first case with a new
# authority, then change the ordered source edition. Last real read is revoked.
STEPS=((1,1,1,1,1,False),(2,1,2,1,2,False),(1,2,1,1,3,False),
       (1,3,1,2,4,False),(1,4,1,2,5,True))


def request(relay,key,body,path=PATH):
    with closing(HTTPConnection('127.0.0.1',relay.port,timeout=240)) as conn:
        conn.request('POST',path,body.encode('utf8'),{'Content-Type':'application/json',
                                                      'Authorization':'Bearer '+key})
        with closing(conn.getresponse()) as response:
            return response.status,response.read()


class Upstream:
    """One real Rust response, consumable once while the same grant is active."""
    status=200
    def __init__(self,raw,guard):
        self.raw=raw
        self.guard=guard

    @staticmethod
    def getheader(field,default):
        check(field=='Content-Type','header')
        return 'application/json'

    def read(self):
        if self.raw is None or not self.guard():
            self.close()
            raise OSError('expired knowledge lease')
        raw=self.raw
        self.close()
        return raw

    def close(self):
        self.raw=None


def parse(raw,counts):
    item=decode(raw)
    check(item['model']==EMBED and len(counts)==len(item['data'])==3 and
          sum(counts)==item['usage']['prompt_tokens']==item['usage']['total_tokens'] and
          [node['index'] for node in item['data']]==list(range(3)),'worker response')
    return normalize([v['embedding'] for v in item['data']])


class Binding:
    def __init__(self,client,spec,kind):
        self.job=authority(spec,kind)
        self.client=client
        self.spec=spec
        self.expected=payload(spec,kind)
        self.generation=binding(self.job['scope'])
        self.event=None
        self.active=False
        self.until=0
        self.lane='lookup' if kind=='query' else 'index'
        self.cut=spec[-1] and kind=='query'

    def activate(self):
        self.client.bind(self.job['scope'],self.lane)
        self.until=monotonic_ns()+240*10**9
        self.active=True

    def revoke(self):
        check(self.active,'already revoked')
        self.active=False
        check(self.client.command('revoke',scope=self.job['scope'])['ok'],'revoke')

    def granted(self):
        return (self.active and monotonic_ns()<self.until and self.generation==binding(self.job['scope'])
                and self.job['source']==proof(corpus(self.spec[3])))

    def __call__(self,role,path,params):
        if not self.granted() or self.event is not None or role!='embedding' or path!=PATH:
            raise OSError('wrong scope')
        body=encode(params)
        if body!=self.expected:
            raise OSError('input changed')
        leg=[]
        left=(self.until-monotonic_ns())//10**6
        if left<1:
            raise OSError('deadline')
        reply=self.client.ask(self.job['scope'],self.lane,EMBED,leg)(body,left)
        event,=leg
        self.event=event
        raw=reply['raw'].encode()
        self.counts=reply['input_counts']
        parse(raw,self.counts)
        check(event['rust_dispatch'] and event['worker']['weight']==MODEL and
              event['scope_digest']==self.generation and event['request']==sha(body.encode()) and
              event['response']==sha(raw) and not event['reuse'],'identity')
        if self.cut:
            # Simulate an operator withdrawing the edition after a real response
            # is received but before the relay has any bytes to send.
            self.revoke()
        return Upstream(raw,self.granted)


def leg(client,spec,kind):
    job=Binding(client,spec,kind)
    key=secrets.token_hex(24)
    priority='batch' if kind=='source' else 'foreground'
    with Relay(job,key,model=QWEN,embedding=EMBED,generation=False,priority=priority) as relay:
        current=relay.dsh_key
        relay.start_question([])
        job.activate()
        negative=[]
        def denied(token,path,status,body=job.expected):
            before=job.event
            code,_=request(relay,token,body,path)
            check(code==status and before is job.event,'unauthorized dispatch')
            negative.append(code)
        denied(current,PATH,401)
        denied(relay.dsh_key,PATH,404)
        denied(key,CHAT,403,'{}')
        denied(relay.dsh_key,CHAT,403,'{}')
        denied(key,PATH,502,encode(dict(model=EMBED,input=['unregistered'])))
        since=monotonic_ns()
        code,data=request(relay,key,job.expected)
        end=monotonic_ns()
        check(job.event is not None and end<job.until,'absent or late dispatch')
        if job.cut:
            check(code==502 and not job.active and job.event['response']!=sha(data)
                  and b'embedding' not in data,'revoked bytes')
            result=None
        else:
            check(code==200 and job.granted() and sha(data)==job.event['response'],'changed or stale')
            result=parse(data,job.counts)
            job.revoke()
        denied(key,PATH,502)
    summary=relay.summarize()
    check(not summary['inflight'] and summary['count']==5 and summary['embedding']==3
          and summary['failed']==4+int(job.cut),'unsettled relay')
    return result,dict(receipt=job.event,inputs=job.counts,status=code,negative=negative,summary=summary,
        body=sha(job.expected.encode()),delivered=sha(data) if result is not None else None,
        kind=kind,scope=job.generation,source=job.job['source'],elapsed_ms=(end-since)/1e6)


def trial(client,spec):
    docs,source=leg(client,spec,'source')
    queries,query=leg(client,spec,'query')
    check(source['source']==query['source']==proof(corpus(spec[3])),'edition')
    scores=[]
    citations=[]
    if queries is not None:
        for q in queries:
            sims=[math.fsum(a*b for a,b in zip(q,d,strict=True)) for d in docs]
            order=sorted(range(3),key=lambda i:-sims[i])
            scores.append(order)
            citations.append(sha(corpus(spec[3])[order[0]].encode()))
    check((not scores)==spec[-1] and (not scores or len(scores)==len(QUERIES)),'partial retrieval')
    return dict(spec=spec,source=source,query=query,ranks=scores,citations=citations)


def run(root):
    check(socket.if_nameindex()==[(1,'lo')],'isolation')
    with Path('/results/relay').open('x') as f,Client(root,'serial') as client:
        check(client.binary==PINNED,'release')
        for spec in STEPS:
            print(encode(trial(client,spec)),file=f,flush=True)
        check(not client.inputs and not client.ready,'pending results')
        print(encode(dict(footprint=client.footprint(),state=client.command('status'))),file=f)


if __name__=='__main__':
    run(Path(sys.argv[1]))
