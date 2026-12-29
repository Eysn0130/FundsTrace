"""Private v2 AB driver for the existing synthetic citation corpus and shipping embedding model."""
from contextlib import ExitStack
import math
from pathlib import Path
import sys
from time import monotonic_ns

from bridge_v2 import Pipe
from driver import Client,scope,binding
from worker import EMBED,check,encode,decode,sha
from workloads import DOCS,QUERIES,QUERY_PREFIX

VERSION='8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51'
MODEL='06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439'
# Logical session, owner generation, case, registered edition, grant, pressure flush.
# Earlier live A may return after a different live session B. A revoked grant cannot.
PLAN=((1,1,1,1,1,False),(1,1,1,1,1,False),(1,1,1,1,1,False),
      (2,1,2,1,8,False),(2,1,2,1,8,False),(1,1,1,1,1,False),
      (1,2,1,1,2,False),(1,2,1,1,2,False),
      (1,3,1,2,2,False),(1,3,1,2,2,False),
      (1,4,2,1,3,False),(1,5,1,1,4,False),(1,5,1,1,4,False),
      (1,5,1,1,4,True),(1,5,1,1,4,False))
PINNED='4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3'


def corpus(edition):
    check(edition in (1,2),'unknown edition')
    ids=[0,1,2] if edition==1 else [2,0,1]
    return [DOCS[i] for i in ids]


def proof(obj):
    return sha(encode(obj).encode('utf8'))


def normalize(rows):
    answer=[]
    for row in rows:
        check(len(row)==1024 and all(type(x) in (int,float) and math.isfinite(x) for x in row),'coordinates')
        norm=math.sqrt(sum(x*x for x in row))
        check(norm>0 and math.isfinite(norm),'norm')
        answer.append([x/norm for x in row])
    return answer


def authority(spec,kind):
    session,epoch,case,edition,grant,_=spec
    check(kind in ('source','query'),'input')
    s=scope(session*2+int(kind=='query'),case,epoch,edition=edition,grant=grant,revision=edition)
    return dict(scope=s,purpose='knowledge',source=proof(corpus(edition)),
        permission=proof([kind,case,grant]),runtime=VERSION)


def payload(spec,kind):
    data=corpus(spec[3]) if kind=='source' else [QUERY_PREFIX+q for q in QUERIES]
    return encode(dict(model=EMBED,input=data))


class Retrieval:
    def __init__(self,client,pipe,enabled):
        self.client,self.pipe,self.enabled=client,pipe,enabled
        self.slots={}

    def revoke(self,slot):
        old,identity=self.slots.pop(slot)
        check(self.pipe.call('revoke',binding=old)['revoked']==identity,'revocation')
        check(self.client.command('revoke',scope=old['scope'])['ok'],'model revocation')

    def register(self,b,lane):
        slot=b['scope']['session']
        if slot in self.slots and b!=self.slots[slot][0]:
            self.revoke(slot)
        if slot not in self.slots:
            self.client.bind(b['scope'],lane)
            identity=self.pipe.call('bind',binding=b)['authority']
            self.slots[slot]=(b,identity)
        return self.slots[slot][1]

    def retrieve(self,spec,kind):
        at=monotonic_ns()
        until=at+240*10**9
        lane='index' if kind=='source' else 'lookup'
        b=authority(spec,kind)
        identity=self.register(b,lane)
        body=payload(spec,kind)
        probe=self.pipe.call('lookup',binding=b,kind=kind,request=body,model=MODEL,deadline=until)
        check(probe['authority']==identity,'read authority')
        event=dict(authority=identity,kind=kind,request=sha(body.encode()),source=b['source'],
                   hit=probe['hit'],scope=binding(b['scope']))
        if probe['hit']:
            check(self.enabled,'unexpected hit')
            raw=probe['vectors']
            check(sha(raw.encode())==probe['proof'],'corrupt hit')
        else:
            jobs=[]
            left=(until-monotonic_ns())//10**6
            check(left>0,'elapsed')
            response=self.client.ask(b['scope'],lane,EMBED,jobs)(body,left)
            native=decode(response['raw'])
            check(len(jobs)==1 and jobs[0]['rust_dispatch'] and jobs[0]['scope_digest']==event['scope']
                  and jobs[0]['request']==event['request'] and jobs[0]['worker']['weight']==MODEL
                  and native['model']==EMBED,'model binding')
            counts=response['input_counts']
            check(len(native['data'])==len(counts)==3 and sum(counts)==native['usage']['prompt_tokens']
                  ==native['usage']['total_tokens'] and [v['index'] for v in native['data']]==[0,1,2],
                  'embedding budget')
            raw=encode([v['embedding'] for v in native['data']])
            event.update(dispatch=jobs[0],input_counts=counts,usage=native['usage'])
            # Only the embedding matrix is eligible, after native content and usage checks.
            if self.enabled:
                put=self.pipe.call('store',binding=b,ticket=probe['ticket'],
                    request_sha256=event['request'],vector_sha256=sha(raw.encode()),
                    vectors=raw,input_counts=counts,usage=sum(counts))
                check(put['authority']==identity and put['proof']==sha(raw.encode()),'commit')
            else:
                check(self.pipe.call('pressure')['retained']==0,'control retention')
        check(self.slots[b['scope']['session']]==(b,identity) and proof(corpus(spec[3]))==b['source'],
              'stale citation authority')
        rows=normalize(decode(raw))
        check(len(rows)==3 and monotonic_ns()<until,'late or missing')
        event.update(vector_sha256=sha(raw.encode()),elapsed_ms=(monotonic_ns()-at)/1e6)
        return rows,event

    def run(self,index,spec):
        start=monotonic_ns()
        if spec[-1]:
            check(self.pipe.call('pressure')['retained']==0,'pressure')
        material,a=self.retrieve(spec,'source')
        queries,b=self.retrieve(spec,'query')
        # The cache contains no ranking. Recompute every rival and reread the
        # current original before providing a citation to this synthetic host.
        ranks=[]
        for query in queries:
            sims=[sum(x*y for x,y in zip(query,target,strict=True)) for target in material]
            ranks.append(sorted(range(3),key=lambda i:-sims[i]))
        book=corpus(spec[3])
        citations=[sha(book[rank[0]].encode()) for rank in ranks]
        check(a['source']==b['source']==proof(book),'source changed')
        return dict(index=index,spec=spec,legs=[a,b],ranks=ranks,citations=citations,
               elapsed_ms=(monotonic_ns()-start)/1e6)


def run(root,mode):
    check(mode in ('control','cached'),'mode')
    with ExitStack() as close:
        fp=close.enter_context(Path('/results/retrieval').open('x'))
        pipe=Pipe('reference')
        close.callback(pipe.close)
        meta=pipe.call('hello')
        client=close.enter_context(Client(root,'serial'))
        check(client.binary==PINNED,'M22 dispatch binary')
        test=Retrieval(client,pipe,mode=='cached')
        for i,spec in enumerate(PLAN):
            print(encode(test.run(i,spec)),file=fp,flush=True)
        for slot in list(test.slots):
            test.revoke(slot)
        state=client.command('status')
        check(not client.inputs and not client.ready,'incomplete reads')
        print(encode(dict(mode=mode,coordinator=pipe.sha,version=meta['release'],workers=state,
                          host=client.footprint(),actions=pipe.seq)),file=fp,flush=True)


if __name__=='__main__':
    run(Path(sys.argv[1]),sys.argv[2])
