"""Post-closure V10 readback. Join original wires only after checking live delivery."""
import sys
from pathlib import Path

import qcpu_box as box
import qcpu_plan as plan
from qcpu_plan import check, encode, pin
import qcpu_live as live
import development_chain as prior
from driver import binding
from harness import TOOL, WIRE_TOOL, terminal
from lane_live import NS, hashed, seal
from lane_panel import METER, select
from readback import reconcile
from recovery_public import match, observe_worker
from score import gate, CARRIED
from session_public import SIZES
from vector_public import digest
from worker import FIRST, QWEN, decode
from workloads import blind


def delta(a,b):
    check(type(a) is type(b) is int and 0<a<=b,'timestamps')
    return (b-a)/1e6


def verified_first(t,packet):
    first=t['first']
    model=first['model']
    votes,out=prior.judges(model,packet,'serial',first['pair'])
    for role in FIRST:
        leg=model['legs'][role]
        ident=model['provenance'][role]
        match(ident['worker'],leg['worker'])
        check(type(ident['adapter']) is int and ident['adapter']>1 and ident['issued'].isdigit()
              and t['prepared'] <= leg['result']['start_ns'] < leg['result']['end_ns'] < t['first_ns'],
              'first process')
    other=gate(*(votes[r] for r in FIRST),t=CARRIED)
    match([out['disposition'],model['carried'],other],['disagree']*3)
    out.update(carried=other,controllers_released=True)
    return votes,out


def usage(event,window=16384):
    check(type(window) is int and window in (16384,32768),'window')
    b=event['budget']
    sizes=select(b,SIZES)
    check(all(type(v) is int and v>0 for v in sizes.values()) and
          b['window']==window and b['reserved']==256 and b['estimate']<=window-4352
          and b['material']<=window-768 and b['rendered']<=window-256, 'context')
    t=event['timings']
    ms=select(t,('prompt_ms','predicted_ms','prompt_n','predicted_n'))
    n=ms['predicted_n']
    check(type(n) is int and 0<n<=256 and type(ms['prompt_n']) is int and ms['prompt_n']==b['rendered']
          and ms['prompt_ms']>0 and ms['predicted_ms']>0,'token count')
    # Some workers omit the redundant timing field. Never invent its value.
    if 'cache_n' in t:
        match(t['cache_n'],0)
    u=event['usage']
    match([u['prompt_tokens'],u['completion_tokens'],u['total_tokens'],u['prompt_tokens_details']['cached_tokens']],
          [b['rendered'],n,n+b['rendered'],0])
    first=event['first_ms']
    check(first and set(first)<={'tool_calls','content'}
          and all(0<v<=event['ms'] for v in select(first,tuple(first)).values()),'first')
    return dict(**ms,cache_n=t.get('cache_n'),cached_tokens=u['prompt_tokens_details']['cached_tokens'],
                first_ms=first,first_content_ms=first.get('content'),budget=sizes,
                prompt=digest(b['prompt_sha256']),decode_per_s=round(n*1000/ms['predicted_ms'],5))


def required(g,turn,call):
    opening=dict(role='user',content=g.prompt)
    x=dict(model=QWEN,stream=True,store=False,max_tokens=256,messages=[opening],
           stream_options=dict(include_usage=True),temperature=0,seed=20261122,cache_prompt=False,
           chat_template_kwargs=dict(enable_thinking=False))
    delivery=None
    if turn=='blind':
        x['json_schema']=dict(type='object',properties=dict(choice=dict(type='string',enum=g.options)),
                              required=['choice'],additionalProperties=False)
    elif turn=='evidence':
        x.update(tools=[WIRE_TOOL],parallel_tool_calls=False)
    else:
        check(turn=='final' and call is not None,'turn')
        x['messages'].extend([dict(role='assistant',content=None,tool_calls=[call]),
                              dict(role='tool',content=g.source,tool_call_id=call['id'])])
        x['json_schema']=g.final_schema
        delivery=dict(call_sha256=seal(call),facts_sha256=hashed(g.source))
    return x,delivery


def compare_wire(body,g,turn,call,delivered):
    want,tool=required(g,turn,call)
    x=decode(body)
    match(x,want)
    match(delivered,tool)
    if turn=='final':
        # Only the server-assigned ID is mutable. Verify both sides above
        # and compare the exact bytes of the page independently.
        match(x['messages'][2]['content'].encode(),g.source.encode())
        x['messages'][1]['tool_calls'][0]['id']='turn-1'
        x['messages'][2]['tool_call_id']='turn-1'
    return seal(x)


class Archive:
    def __init__(self,t,packet):
        self.t=t
        self.worker=t['worker']
        self.native=iter(t['native'])
        self.trace=iter(t['dispatch'])
        self.clock=t['origin']
        self.end=t['origin']+1800*NS
        self.mem=[]
        self.ipc=[]
        self.responses=[]
        self.payloads=[]
        self.tool=None
        self.key=None
        hello=t['hello']
        match(hello,dict(event='ready',profile=t['profile'],version=live.VERSION,plan=box.REGISTERED,
                         boot=digest(hello['boot']),binary=box.BINARY,reference=plan.SUPERVISOR))
        grant,ack,_,_=self.next('admit')
        match(grant,live.prepare(hello,packet,t['first'],t['origin'],t['first_ns'],grant['issued_ns']))
        self.key=grant['binding']['permission']
        match(ack['key'],self.key)
        check(t['controller']<=grant['issued_ns']<=self.clock<=t['loading']<t['attached']<ack['until']
              <=self.clock+120*NS,'load cutoff')
        attach,ready,_,_=self.next('attached')
        match(attach,dict(key=self.key,worker=self.worker,port=attach['port']))
        check(type(attach['port']) is int and 0<attach['port']<65536,'endpoint')
        match(ready['pid'],self.worker['pid'])
        check(self.clock<=t['attached'],'load')

    def next(self,event,op=None):
        v=next(self.trace)
        result=v['reply']
        a,b=v['sent_ns'],v['received_ns']
        check(self.clock<=a<b<self.end and result['event']==event,'sequence')
        request=v['request']
        if op:
            match(request,dict(key=self.key,command=request['command']))
            request=request['command']
            check(request['op']==op and a<=result['checked_ns']<=b,'operation')
        m=result['memory']
        total,used,owned=(m[k] for k in ('total_mib','charged_mib','owned_anon_mib'))
        check(all(type(i) is int for i in (total,used,owned)) and total==16384 and
              (not self.mem or event!='admit') and (event!='admit' or owned==0) and
              0<=owned<=used<=total-2048 and used-min(owned,11520)+13568<=total,'capacity')
        self.mem.append(m)
        self.ipc.append(delta(a,b))
        self.clock=b
        return request,result,a,b

    def chat(self,g,turn,e,expiry):
        cmd,permit,a,b=self.next('dispatch','issue')
        body=cmd['body']
        match(permit['body'],body)
        request=hashed(body)
        match([permit['turn'],permit['request']],[turn,request])
        normal=compare_wire(body,g,turn,self.tool,cmd['delivery'])
        start=permit['issued_ns']
        cutoff=min(expiry,start+(180 if turn=='final' else 240)*NS)
        ticket=seal([self.key,self.worker['pid'],turn,request,start,cutoff])
        match([permit['until'],permit['ticket']],[cutoff,ticket])
        check(a<=start<=permit['checked_ns']<=b,'dispatch time')
        raw=next(self.native)
        result=raw['event']
        text,call,tokens=terminal(result['raw'])
        match([raw['ticket'],raw['turn'],result['usage'],result['request'],result['response'],
               result['pid'],result['bytes'],result['answer']],
              [ticket,turn,tokens,request,hashed(result['raw']),self.worker['pid'],len(body.encode()),text])
        match(e,dict(native=digest(e['native']),withdrawn=turn=='final',comparison=normal,
                     **{k:v for k,v in result.items() if k not in ('raw','answer')}))
        self.responses.append(result['response'])
        check(bool(call)==(turn=='evidence'),'tool expected')
        if call:
            check(self.tool is None and turn=='evidence','replayed')
            self.tool=call
        value=seal(call) if call else hashed(text.strip())
        self.payloads.append(value)
        req,done,x,y=self.next('observed','observe')
        match(req['result'],dict(ticket=ticket,**{k:result[k] for k in live.CALLBACK}))
        match([done['payload'],done['response'],done['ticket'],done['until']],
              [value,result['response'],ticket,cutoff])
        check(b<=raw['before']<=e['start_ns']<e['end_ns']<=raw['after']<=x<=done['observed_ns']
              <=done['checked_ns']<=y<=raw['released']<cutoff,'callback order')
        costs=select(e,('preflight_ms','ms','peak_kib','bytes'))
        check(delta(e['start_ns'],e['end_ns'])==e['ms'] and costs['preflight_ms']<=delta(raw['before'],e['start_ns']),
              'call cost')
        return dict(turn=turn,request=request,response=e['response'],comparison=normal,native=e['native'],
                    stream_bytes=len(result['raw'].encode()),catalog_withdrawn=e['withdrawn'],
                    ticket_commitment=hashed(ticket),terminal=value,**usage(e),**costs,release_ms=delta(e['end_ns'],raw['released']),
                    limit_ms=delta(start,cutoff),remaining_ms=delta(raw['released'],cutoff),
                    dispatch_ms=delta(a,b),observe_ms=delta(x,y))

    def stage(self,row,g):
        start=row['origin']
        check(self.clock<=start,'order')
        cmd,control,a,_=self.next('ready_stage','stage')
        expiry=min(start+360*NS,self.end)
        match(cmd,dict(op='stage',prompt=g.prompt,start_ns=start))
        check(start<=a and control['until']==expiry,'review deadline')
        hearing=g.source is not None
        match(row['stage'],'investigation' if hearing else 'blind')
        r=row['result']
        turns=['evidence','final'] if hearing else ['blind']
        match([r['methods'],r['delivered'],len(r['tools'])],
              [prior.METHODS+(['tools/call'] if hearing else []),hearing,int(hearing)])
        calls=[self.chat(g,n,event,expiry) for n,event in zip(turns,r['events'],strict=True)]
        tools=[]
        previous=None
        if hearing:
            t=r['tools'][0]
            previous=seal(self.tool)
            match([t['name'],t['call_sha256'],t['facts_sha256']],[TOOL,previous,hashed(g.source)])
            tools.append(dict(call=previous,facts=hashed(g.source),**select(t,('tool_ms',))))
        payload=hashed(r['answer'])
        cmd,reply,left,right=self.next('serialized','returned')
        match([cmd,reply['answer'],self.payloads[-1]],[dict(op='returned',answer=payload),payload,payload])
        check(start<row['serialized']<=left<right<=row['received']<expiry,'return')
        ms=select(r,('ms','first_upstream_ms'))
        check(0<ms['first_upstream_ms']<=ms['ms']<=delta(start,row['serialized']) and
              sum(j['ms']+j['preflight_ms'] for j in calls)<=ms['ms'],'stage')
        paths=[e['path'] for e in r['exchange']]
        chats='/v1/chat/completions'
        match(paths,['/mcp']*len(prior.METHODS)+[chats]+(['/mcp',chats] if hearing else []))
        exchange=[select(v,('elapsed_ms',))['elapsed_ms'] for v in r['exchange']]
        if hearing:
            check(previous==calls[0]['terminal'] and 0<=t['tool_ms']<=exchange[-2], 'tool linkage')
            tools[0]['exchange_ms']=exchange[-2]
        for call,at in zip(calls,[i for i,v in enumerate(paths) if v==chats],strict=True):
            check(call['ms']<=exchange[at],'handoff')
            call['http_exchange_ms']=exchange[at]
        residual=ms['ms']-sum(exchange)
        check(residual>=0,'exchange')
        return dict(answer=payload,native=calls,tools=tools,**ms,
                    total_ms=delta(start,row['received']),cli_outside_exchanges_ms=round(residual,6),
                    setup_exchanges_ms=sum(exchange[:len(prior.METHODS)]),
                    verified_return_ms=delta(row['serialized'],row['received']),
                    remaining_ms=delta(row['received'],expiry))

    def close(self,packet,answer,proof):
        output=self.t['output']
        match(output['answer'],answer)
        receipt=output['receipt']
        match(receipt,dict(identity=seal([live.FIRST_SCOPE,plan.PACKET]),consistent=proof['exact']==answer['choice'],
                           inserted=True,readback_ms=receipt['readback_ms'],proof=proof,status='unresolved'))
        cmd,done,_,_=self.next('recorded','readback')
        match([cmd,done['record'],done['authority']],
              [dict(op='readback',record=seal(receipt),responses=self.responses),seal(receipt),False])
        check(len(self.responses)==len(set(self.responses))==3
              and next(self.native,None) is None and next(self.trace,None) is None
              and self.clock<=self.t['unloaded'] and hashed(packet)==plan.PACKET,'completion')
        elapsed=select(output,('elapsed_ms',))['elapsed_ms']
        check(delta(self.t['origin'],self.clock)<=elapsed<=delta(self.t['origin'],self.t['unloaded']),'receipt')
        return dict(readback_ms=select(receipt,('readback_ms',))['readback_ms'],elapsed_ms=elapsed,
                    decision_status='unresolved',final_consistent=receipt['consistent'],
                    confidence=answer['confidence'],remaining_ms=round(1800000-elapsed,6),
                    supervisor_ipc_ms=sum(self.ipc),resource_checks=len(self.mem),
                    peak_charged_mib=max(r['charged_mib'] for r in self.mem),
                    min_envelope_margin_mib=min(2816-r['charged_mib']+min(r['owned_anon_mib'],11520) for r in self.mem))


def complete(t,packet,proof):
    match(t['at'],'complete')
    check('reason' not in t,'failed')
    first,second=t['stages']
    times=[t[k] for k in ('begin','origin','prepared','first_ns','controller','loading','attached')]
    times+=[v for stage in (first,second) for v in (stage['origin'],stage['serialized'],stage['received'])]
    times.extend(t[k] for k in ('unloaded','revoked','end'))
    check(sorted(times)==times and times[-1]-t['origin']<1800*NS,'clock')
    worker=observe_worker(t['worker'],plan.identity(t['profile']))
    votes,judged=verified_first(t,packet)
    observer=Archive(t,packet)
    options=decode(packet)['questions']['choice']['criteria']
    source=decode(packet)['state']
    g=blind(packet)
    blind_stage=observer.stage(first,g)
    a=decode(first['result']['answer'])
    check(list(a)==['choice'] and a['choice'] in options,'blind return')
    consistent=a['choice']==proof['exact']
    match(t['output']['blind_consistent'],consistent)
    g=prior.investigation(packet,votes,a['choice'],'budget')
    investigation=observer.stage(second,g)
    match(decode(g.source),dict(original=decode(source),receipt=prior.stamp(source)))
    answer=prior.parse(second['result']['answer'],options,prior.stamp(source))
    status=observer.close(packet,answer,proof)
    return dict(worker=worker,first=judged,blind=blind_stage,investigation=investigation,**status,
                blind_consistent=consistent,preparation_ms=delta(t['origin'],t['prepared']),
                serial_ms=delta(t['prepared'],t['first_ns']),controller_ms=delta(t['first_ns'],t['loading']),
                loading_ms=delta(t['loading'],t['attached']),withdrawal_ms=delta(t['unloaded'],t['revoked']),
                cleanup_ms=round(delta(t['origin'],t['end'])-status['elapsed_ms'],6),
                grant_commitment=hashed(observer.key),boot_commitment=hashed(t['hello']['boot']))


def refused(t,packet):
    # Retain the first failure without claiming that a prefix parsed.
    check(t.get('at') in ('prepare','first','admit','load','blind','investigation','readback','cleanup')
          and t['reason'] in {*live.SAFE,'lost','system','unclassified'}, 'unknown status')
    row=dict(at=t['at'],reason=t['reason'],completed=False,decision_status=None,partial=[])
    if 'worker' in t:
        row['worker']=observe_worker(t['worker'],plan.identity(t['profile']))
    if 'first_ns' in t:
        _,row['first']=verified_first(t,packet)
    for a in t.get('native',[]):
        r=dict(turn=a['turn'],ticket_commitment=hashed(digest(a['ticket'])),
               released='released' in a,worker_return='event' in a)
        check(r['turn']==('blind','evidence','final')[len(row['partial'])],'turn')
        if r['worker_return']:
            e=a['event']
            match([e['pid'],e['response']],[t['worker']['pid'],hashed(e['raw'])])
            r.update(request=digest(e['request']),response=e['response'],
                     **select(e,('ms','preflight_ms','bytes')))
        row['partial'].append(r)
    row['delivered_tools']=sum(len(s.get('result',s.get('partial',{})).get('tools',[]))
                               for s in t.get('stages',[]))
    row['serialized_stages']=sum('serialized' in s for s in t.get('stages',[]))
    return row


def read(root,name,stamp,packet,proof):
    d=box.folder(root)/name
    meter=select(decode((d/'meter').read_bytes()),METER)
    raw=(d/'measurement').read_bytes()
    match(plan.digest(raw),stamp['measurement'])
    t=decode(raw)
    match(t['profile'],name[:-2])
    clock=delta(t['begin'],t['end'])
    check(clock<=meter['arm_wall_ms']+.001,'wall')
    base=dict(position=name,profile=t['profile'],archive=pin(stamp),material=stamp['material'],
              measurement=stamp['measurement'],meter=meter,collection_ms=stamp['collection_ns']/1e6,
              host_ms=clock,pressure=select(stamp['pressure'],('max','oom','oom_kill')))
    if 'reason' in t:
        return dict(**base,**refused(t,packet))
    return dict(**base,completed=True,**complete(t,packet,proof))


def publish(root,revision):
    import qcpu_verify as audit
    spec,records=box.series(root,revision)
    packets,labels,_=prior.freeze_check(root/'dev')
    material,proof=prior.original(packets[2],labels[2])
    match(material,plan.old('ft25_development_chain')['material'])
    match(reconcile(decode(packets[2])['state']),proof)
    positions=[read(root,name,r,packets[2],proof) for name,r in zip(plan.ORDER,records,strict=True)]
    report=dict(spec=spec,material=material,positions=positions,chain=pin(records[-1]),
                node=plan.NODE,harness=plan.HARNESS,original=plan.CLOSED)
    report.update(audit.recompute(report,revision))
    audit.check_report(report,revision)
    return report


if __name__=='__main__':
    location,rev=sys.argv[1:]
    print(encode(publish(Path(location),rev)))
