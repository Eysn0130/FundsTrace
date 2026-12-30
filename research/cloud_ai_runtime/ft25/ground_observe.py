"""Verify an entire sealed two-session series before reporting any timing."""
from pathlib import Path
import sys

import ground_box as box
import ground_plan as plan
import ground_live as guest
import qcpu_observe as short
from qcpu_plan import check, digest, encode, pin
from lane_live import NS, hashed, seal
from lane_panel import METER, select
from live import own, reference, plan as tasks
from driver import binding
from harness import TOOL, WIRE_TOOL, terminal
from lookup_readback import PROFILE
from recovery_public import match, observe_worker
from session_public import address, citation, retrieval
from worker import EMBED, QWEN, decode
from workloads import QUERIES, retrieve

ms=short.delta


def normalized(body):
    # Use after exact matching to the verified live case history.
    x=decode(body)
    aliases={}
    for msg in x['messages']:
        for item in msg.get('tool_calls',[]):
            key=item['id']
            check(key not in aliases and len(aliases)==0,'tool order')
            item['id']=aliases[key]='turn-1'
        if msg['role']=='tool':
            check(msg['tool_call_id'] in aliases,'unknown id')
            msg['tool_call_id']=aliases[msg['tool_call_id']]
    return seal(x)


def request(messages):
    return dict(model=QWEN,stream=True,store=False,max_tokens=256,messages=messages,
                stream_options=dict(include_usage=True),tools=[WIRE_TOOL],temperature=0,seed=20261122,
                cache_prompt=False,parallel_tool_calls=False,chat_template_kwargs=dict(enable_thinking=False))


def source(case,record,result):
    def known(body):
        match(body,encode(plan.lookup(case)))
        return result.copy()
    pages=plan.BOOKS[case]
    k=retrieve(known,6,pages,['What is the basalt shipment reference code?',*QUERIES[1:]])
    match(record,k)
    return retrieval(case,'shipment reference',k,live=True)


class Guard:
    def __init__(self,t):
        self.t=t
        self.items=iter(t['dispatch'])
        self.clock=t['origin']
        self.samples=[]
        self.ipc=[]
        self.key=None
        h=t['hello']
        match(h,dict(profile=t['profile'],binary=box.BINARY,version=plan.KIND,boot=short.digest(h['boot']),
              plan=guest.PROGRAM,reference=plan.review.SUPERVISOR,event='ready'))
        init,admission,a,b=self.next('admit')
        e=t['calls'][0]
        embedding=e['reply']['legs'][EMBED]['worker']
        origin=e['origin']
        match([init['script'],init['origin'],init['embedding'],init['adapter']],
              [encode(plan.script()),origin,embedding,e['observed']['adapter']])
        check(e['released']<=a and b<=t['load_start']<t['attached']<admission['until']
              <=min(b+120*NS,origin+240*NS),'startup')
        self.key=seal([plan.KIND,guest.PROGRAM,h['boot'],box.BINARY,h['profile'],plan.review.SUPERVISOR,
                       origin,embedding['server'],embedding['weight']])
        match(admission['key'],self.key)
        claim,attached,_,right=self.next('attached')
        match([claim['worker'],claim['key'],attached['pid']],[t['worker'],self.key,t['worker']['pid']])
        check(type(claim['port']) is int and 0<claim['port']<65536 and right<=t['attached'],'socket')
        self.grant=None

    def next(self,name,op=None):
        item=next(self.items)
        r=item['reply']
        a,b=item['sent_ns'],item['received_ns']
        check(self.clock<=a<b and r['event']==name,'sequence')
        self.clock=b
        self.ipc.append(ms(a,b))
        m=r['memory']
        total,used,q,e=(m[k] for k in ('total_mib','charged_mib','owned_anon_mib','lookup_anon_mib'))
        check(all(type(x) is int and x>=0 for x in (total,used,q,e)) and total==16384 and
              q+e<=used<=14336 and used-min(q,11520)-min(e,1792)<=1024,'resources')
        if m.get('lookup_absent_after_idle'):
            last=self.t['calls'][3]['reply']['legs'][EMBED]['result']
            check(e==0 and b>=last['end_ns']+300*NS,'premature release')
        self.samples.append(m)
        request=item['request']
        if op:
            match(request,dict(command=request['command'],key=self.key,
                               who=guest.granted(self.case,*plan.roles(self.case))))
            check(a<=r['checked_ns']<=b<self.end and request['command']['op']==op,'inactive')
            request=request['command']
        return request,r,a,b

    def begin(self,ordinal,case,t0,k):
        self.case=case
        self.end=t0+240*NS
        lookup=None
        identifier=None
        if k:
            event,=k['events']
            lookup=dict(request=event['request'],response=event['response'],vector=k['vector_sha'],
                        start_ns=event['start_ns'],end_ns=event['end_ns'])
            identifier=seal(list(lookup.values()))
        cmd,reply,left,_=self.next('opened','begin')
        match(cmd,dict(op='begin',ordinal=ordinal,origin=t0,lookup=lookup))
        check(self.grant is None and t0<=left,'overlap')
        who=plan.signature(case)
        self.grant=seal([self.key,self.t['worker']['pid'],ordinal,who['chat'],who['kb'],who['page'],
                         who['edition'],plan.script()['turns'][ordinal-1]['prompt'],t0,self.end,identifier])
        match([reply['until'],reply['ordinal'],reply['grant']],[self.end,ordinal,self.grant])

    def call(self,row,delivery):
        cmd,issued,a,b=self.next('issued','issue')
        r=row['native']
        match(cmd,dict(op='issue',grant=self.grant,body=row['body'],delivery=delivery))
        ticket=seal([self.grant,hashed(row['body']),issued['at'],self.end])
        match([issued['body'],issued['request'],issued['ticket'],issued['until'],row['ticket']],
              [row['body'],r['request'],ticket,self.end,ticket])
        check(row['submitted']<=a<=issued['at']<=issued['checked_ns']<=b<=row['issued']<=r['start_ns'],
              'issue clock')
        receipt,ack,x,y=self.next('observed','observe')
        match(receipt,dict(op='observe',grant=self.grant,
              result=dict(ticket=ticket,**{k:r[k] for k in guest.review.CALLBACK})))
        text,call,usage=terminal(r['raw'])
        match([usage,ack['tool'],ack['response'],ack['ticket'],ack['until'],ack['payload']],
              [r['usage'],bool(call),r['response'],ticket,self.end,seal(call) if call else hashed(text)])
        check(row['received']<=x<=y<=row['released'],'return clock')
        return dict(dispatch_ms=ms(a,b),observe_ms=ms(x,y),queue_ms=None,ticket_commitment=hashed(ticket))

    def returned(self,item):
        record=item['record']
        proof=record['proof']
        cmd,r,a,b=self.next('retained','return')
        match(cmd,dict(op='return',grant=self.grant,answer=record['answer'],history=encode(item['history']),
                       citation=proof['page_sha'] if proof else None))
        match([r['digest'],r['ordinal'],r['authority']],[record['history'],record['turn'],False])
        check(item['entered']<=a<=b<=item['returned'],'readback')
        self.grant=None

    def close(self):
        check(next(self.items,None) is None and self.grant is None and len(self.samples)==46,'coverage')
        return dict(resource_checks=len(self.samples),min_envelope_margin_mib=min(
            1024-m['charged_mib']+min(m['owned_anon_mib'],11520)+min(m['lookup_anon_mib'],1792)
            for m in self.samples),
            idle_absences=sum(bool(m.get('lookup_absent_after_idle')) for m in self.samples),
            total_pipe_ms=sum(self.ipc),boot_commitment=hashed(self.t['hello']['boot']),
            load_ms=ms(self.t['load_start'],self.t['attached']))


class Read:
    def __init__(self,t):
        self.t=t
        self.calls=iter(t['calls'])
        self.ids=set()
        self.history={1:[],2:[]}
        self.seq={}
        self.workers={}
        self.trace={}
        self.ordinal=0
        self.native=0
        self.end=t['origin']
        self.guard=None if t['profile']=='resident' else Guard(t)

    def request(self,role,expected,receipt,delivery=None):
        one=next(self.calls)
        self.native+=1
        scope=plan.roles(self.case)[role==EMBED]
        body=one['body']
        match(decode(body),expected)
        match([one['turn'],one['role'],one['origin'],one['scope']],
              [self.n,role,self.start,binding(scope)])
        m22=role==EMBED or self.guard is None
        match(one['path_kind'],'m22' if m22 else 'ground')
        if m22:
            self.ordinal+=1
            claim=one['reply']
            match([claim['id'],claim['scope_digest'],claim['input_digest'],claim['status'],
                   claim['epoch'],claim['rust_dispatch'],claim['reuse'],list(claim['legs'])],
                  [self.ordinal,binding(scope),hashed(body),'ok',1,True,False,[role]])
            leg=claim['legs'][role]
            w=leg['worker']
            r=leg['result']
            match(leg['generation'],1 if role==EMBED else 2)
            match(self.trace.setdefault(role,one['observed']),one['observed'])
            cost=select(claim,('queue_ms','elapsed_ms'))
            check(cost['queue_ms']+r['preflight_ms']+r['ms']<=cost['elapsed_ms']+.002
                  and 0<one['sent_ms']<=one['ms_limit'],'job')
        else:
            w=self.t['worker']
            r=one['native']
            cost=self.guard.call(one,delivery)
        match(self.workers.setdefault(role,w),w)
        match([r['pid'],r['request'],r['bytes'],r['response']],
              [w['pid'],hashed(body),len(body.encode()),hashed(r['raw'])])
        match(receipt,dict(program=one['path_kind'],sequence=self.native,request=r['request'],response=r['response']))
        check(self.end<=one['submitted']<=r['start_ns']<r['end_ns']<=one['received']<=one['released']
              <min(self.start+240*NS,one['submitted']+one['ms_limit']*1000000)
              and ms(r['start_ns'],r['end_ns'])==r['ms'] and r['preflight_ms']<=ms(one['submitted'],r['start_ns']),
              'native clock')
        self.end=one['released']
        out=dict(role=role,path_kind=one['path_kind'],request=r['request'],response=r['response'],
                 **select(r,('ms','preflight_ms','bytes','peak_kib')),**cost,
                 arrived_ms=ms(self.start,r['start_ns']),release_ms=ms(r['end_ns'],self.end),
                 remaining_ms=ms(self.end,self.start+240*NS))
        return r,out

    def opening(self,knowledge,receipt):
        r,out=self.request(EMBED,plan.lookup(self.case),receipt)
        k=source(self.case,knowledge,r)
        counts=r['input_counts']
        check(len(counts)==6 and all(type(n) is int and n>0 for n in counts) and sum(counts)<=2048,'batch')
        usage=decode(r['raw'])['usage']
        match([usage['prompt_tokens'],usage['total_tokens']],[sum(counts)]*2)
        out['input_counts']=counts
        return out,k

    def turn(self,item,task,n):
        case,prompt,field=task
        self.case,self.n,self.start=case,n,item['origin']
        prior=self.history[case]
        record=item['record']
        check(self.end<=self.start<item['entered']<=item['returned']<self.start+240*NS,'turn time')
        match([record['case'],record['turn'],record['issuer'],record['prompt'],record['previous'],record['field']],
              [case,n,plan.signature(case)['chat'],hashed(prompt),seal(prior),field])
        check(0<=record['start']<record['seq'] and self.seq.get(case,record['start'])==record['start'],'sequence')
        self.seq[case]=record['seq']
        messages=prior+[dict(role='user',content=prompt)]
        receipts=iter(record['receipts'])
        calls=[]
        tool=proof=knowledge=delivery=None
        if field:
            e,knowledge=self.opening(record['knowledge'],next(receipts))
            calls.append(e)
        else:
            match([record['knowledge'],record['proof'],item['tools']],[None,None,[]])
        if self.guard:
            self.guard.begin(n,case,self.start,record['knowledge'])
        original=plan.BOOKS[case][0]
        actions=[]
        for index,wire in enumerate(record['wires']):
            r,out=self.request(QWEN,request(messages),next(receipts),delivery)
            body=self.t['calls'][self.native-1]['body']
            text,call,tokens=terminal(r['raw'])
            match([r['answer'],r['usage']],[text,tokens])
            match(wire,dict(native=short.digest(wire['native']),turn_messages=len(messages),
                 content_sha=hashed(text),action=bool(call),**{k:v for k,v in r.items()
                 if k not in ('raw','answer','start_ns','end_ns')}))
            check(own(case,encode(messages)),'cross-case')
            actions.append(bool(call))
            out.update(native=wire['native'],comparison=normalized(body),action=bool(call),
                       messages=len(messages),**short.usage(r,32768))
            calls.append(out)
            if call:
                check(index==0 and field and call['id'] not in self.ids,'tool')
                self.ids.add(call['id'])
                t,=item['tools']
                delivery=dict(call_sha256=seal(call),facts_sha256=hashed(original))
                match(t,dict(name=TOOL,**delivery,tool_ms=t['tool_ms']))
                tool=dict(call=seal(call),facts=hashed(original),**select(t,('tool_ms',)))
                messages.extend([dict(role='assistant',content=None,tool_calls=[call]),
                                 dict(role='tool',content=original,tool_call_id=call['id'])])
        match(actions,[True,False] if field else [False])
        check(next(receipts,None) is None and self.end<=item['entered'] and own(case,text),'delivery')
        messages.append(dict(role='assistant',content=text))
        match(item['history'],messages)
        match([record['answer'],record['history']],[hashed(text),seal(item['history'])])
        self.history[case]=messages
        if field:
            proof=citation(address(case,field),record['proof'])
            match(proof['answer'],record['answer'])
            match(proof['source'],tool['facts'])
            correct=proof['citation_matched']
        else:
            check(prior[2]['content']==original,'missing source')
            correct=text==reference(case)
        match(record['correct'],correct)
        if self.guard:
            self.guard.returned(item)
        self.end=item['returned']
        native=[x for x in calls if x['role']==QWEN]
        first=native[0]['arrived_ms']+min(native[0]['first_ms'].values())
        final=native[-1]
        answer_first=final['arrived_ms']+final['first_ms']['content']
        charged=ms(self.start,self.end)
        clocks=select(record,('first_upstream_ms','ms','readback_ms'))
        check(abs(first-clocks['first_upstream_ms'])<.001 and first<=answer_first<=clocks['ms']<=charged,'first')
        return dict(ordinal=n,owner=case,source_turn=bool(field),history=record['history'],answer=record['answer'],
                    proof=proof,knowledge=knowledge,tool=tool,calls=calls,correct=correct,**clocks,
                    returned_ms=charged,answer_first_ms=answer_first,remaining_ms=240000-charged)

    def close(self,rows):
        t=self.t
        check(next(self.calls,None) is None and len(self.ids)==2 and self.native==14 and
              len(self.trace)==(1 if self.guard else 2),'coverage')
        match([t['attempted'],t['status']['starts'],t['status']['workers'],t['status']['active'],t['binary']],
              [10,1 if self.guard else 2,[],None,plan.review.SUPERVISOR])
        match(t['retired'],[binding(w) for n in (1,2) for w in plan.roles(n)])
        check(t['methods'].count('tools/call')==2 and self.end<=t['complete']<=t['cleanup']<=t['end'],'teardown')
        workers={}
        for role,w in self.workers.items():
            wanted=PROFILE if role==EMBED else plan.review.identity(t['profile'] if self.guard else 'stock')
            workers[role]=observe_worker(w,wanted)
        check(len({(w['pid'],w['birth']) for w in self.workers.values()})==2,'process')
        guard=None if not self.guard else self.guard.close()
        if guard:
            check(self.end<=t['unloaded']<=t['complete'],'still loaded')
        return dict(turns=rows,workers=workers,guard=guard,methods=seal(t['methods']),
                    dialogue_ms=ms(t['origin'],t['complete']),cleanup_ms=ms(t['complete'],t['end']),
                    offers=10,completed=True,retired=4)


def read(root,name,stamp):
    d=box.folder(root)/name
    meter=select(decode((d/'meter').read_bytes()),METER)
    raw=(d/'measurement').read_bytes()
    match(digest(raw),stamp['measurement'])
    t=decode(raw)
    check(t.get('profile',name[:-2])==name[:-2] and ms(t['begin'],t['end'])<=meter['arm_wall_ms']+.001,'wall')
    data=dict(position=name,profile=name[:-2],archive=pin(stamp),material=stamp['material'],
              measurement=stamp['measurement'],meter=meter,collection_ms=stamp['collection_ns']/1e6,
              pressure=select(stamp['pressure'],('max','oom','oom_kill')))
    if 'reason' in t:
        check(t['reason'] in {*guest.ALLOWED,*guest.review.SAFE,'lost','system','unclassified'},'reason')
        return dict(**data,completed=False,offers=10,reason=t['reason'],attempted=t.get('attempted',0),
                    earlier_returns=len(t.get('turns',[])),calls_started=len(t.get('calls',[])),
                    callbacks_released=sum('released' in c for c in t.get('calls',[])),
                    tool_calls=t.get('methods',[]).count('tools/call'))
    a=Read(t)
    rows=[a.turn(item,task,i) for i,(item,task) in enumerate(
          zip(t['turns'],tasks(plan.ROUNDS,'grounded'),strict=True),1)]
    return dict(**data,**a.close(rows))


def publish(root,revision):
    import ground_verify as audit
    spec,records=box.series(root,revision)
    arms=[read(root,k,r) for k,r in zip(spec['design']['positions'],records,strict=True)]
    report=dict(spec=spec,positions=arms,chain=pin(records[-1]))
    report.update(audit.recompute(report,revision))
    audit.verify(report,revision)
    return report


if __name__=='__main__':
    location,rev=sys.argv[1:]
    print(encode(publish(Path(location),rev)))
