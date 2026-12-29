"""Reconcile the interruption experiment and original synthetic 2+1 flow."""
import json
from pathlib import Path
import sys

from checked import result
from driver import binding,scope
from flow import parse,stamp
from readback import reconcile
from score import SERVER,freeze_check,gate
from worker import FIRST,QWEN,check,choice,decode,sha,stage
from workloads import DOCS


def identity(w,role):
    weight=next(r['sha256'] for r in stage.manifest() if r['id']==role)
    check(w['role']==role and w['weight']==weight and w['server']==SERVER
          and w['build']=='b12548-f8caa5ea3' and w['slots']==1 and w['threads']==4
          and w['context']==(32768 if role==QWEN else 8192),'unexpected worker')


def turn(row,s,review,workers):
    data=row.get('result',row)
    wire=data['events']
    receipts=row['receipts']
    check(len(wire)==len(receipts)>0,'missing dispatch')
    for r,e in zip(receipts,wire):
        w=r['worker']
        identity(w,QWEN)
        check(workers.setdefault(r['generation'],w)==w and e['pid']==w['pid']
              and r['rust_dispatch'] and r['epoch']==s['epoch'] and not r['reuse']
              and r['scope_digest']==binding(s) and r['input_digest']==r['request']==e['request']
              and r['response']==e['response'] and e['budget']['window']==(16384 if review else 32768)
              and e['budget']['rendered']==e['usage']['prompt_tokens']
              and e['usage']['prompt_tokens_details']['cached_tokens']==0,'unattested result')
    return dict(issuer=binding(s),dispatched=[{k:v for k,v in r.items() if k!='worker'} for r in receipts],
        native=[{k:v for k,v in e.items() if k not in ('start_ns','end_ns')} for e in wire],
        methods=data['methods'],tools=data['tools'],elapsed_ms=data.get('ms'),
        answer=sha(data['answer'].encode()) if data.get('answer') else None,
        first_upstream_ms=data.get('first_upstream_ms'))


def interaction(root,name):
    _,truth,_=freeze_check(root)
    data,pin=result(root/name,'interaction')
    front,review,cut,withheld,retry,end=rows=list(map(decode,data.splitlines()))
    check([r['kind'] for r in rows]==['chat','preempted','interrupted','withheld','review','end']
          and end['footprint']['binary']==pin['code']['ft-lab'] and end['total_ms']<360000
          and not end['status']['workers'] and end['status']['held']
          and sorted(end['order'])==list(range(1,8)),'job coverage')
    workers={}
    a=turn(front,scope(2,case=2),False,workers)
    b=turn(cut,scope(2,case=3,epoch=2),False,workers)
    c=turn(retry,scope(1,epoch=2),True,workers)
    stopped=review['review']
    check(review['invalid_refused'] and stopped['status']=='preempted' and stopped['completed_legs']==0
          and len(review['stopped'])==1 and review['stopped'][0]['generation'] not in workers and
          review['issuer']==binding(scope(1)) and review['request']==c['native'][0]['request']
          and 'legs' not in stopped and 'tools/call' not in c['methods'] and not c['tools']
          and len(c['native'])==1 and end['status']['starts']==len(workers)+1,'retry')
    check(front['result']['answer'] in ('V-240[R1]','V-240 [R1]') and len(a['native'])==2
          and front['result']['delivered'] and cut['error']=='revoked before delivery'
          and len(b['native'])==1 and not b['answer'] and withheld['history_erased']
          and withheld['stale']['status']=='stale','failed withdrawal')
    for r in (a,b):
        check(r['methods'].count('tools/call')==len(r['tools'])==1
              and r['tools'][0]['facts_sha256']==sha(DOCS[0].encode()),'incorrect page')
    correct=decode(retry['result']['answer'])['choice']==truth[0]['answer']
    return dict(pin=pin,workers=workers,preemption=review,foreground=a,interrupted=b,
        withdrawal=withheld,retry=c,retry_correct=correct,summary=end,adopted=False)


def chain(root,name):
    packets,truth,_=freeze_check(root)
    packet=packets[2]
    original=decode(packet)
    data,pin=result(root/name,'flow')
    check(pin['args']==['serial','2','budget'],'test variant')
    pair,model,blind,inv,receipt,end=map(decode,data.splitlines())
    pair=pair['pair']
    check(pair['scope_digest']==binding(scope(81,case=2)) and pair['input_digest']==sha(packet.encode())
          and pair['rust_dispatch'] and not pair['reuse'] and end['footprint']['binary']==pin['code']['ft-lab']
          and model['reason']=='disagree' and blind['stage']=='blind' and inv['stage']=='investigation',
          'evidence chain')
    control_raw,control_pin=result(root/'budget_direct','flow')
    if control_pin:
        check(control_pin['args']==['direct','2','budget'],'control variant')
    baseline=list(map(decode,control_raw.splitlines()))
    old=next(r['legs'] for r in baseline if 'legs' in r)
    workers={}
    judges={}
    for role in FIRST:
        leg=model['legs'][role]
        w=leg['worker']
        identity(w,role)
        check(leg['generation'] not in workers,'generation')
        workers[leg['generation']]=w
        r=leg['result']
        check(r['pid']==w['pid'] and r['request']==pair['input_digest'] and
              r['response']==sha(r['raw'].encode())==old[role]['result']['response'],'judge identity')
        v=choice(role,packet,r['raw'])
        judges[role]=dict(generation=leg['generation'],confidence=v['confidence'],
            choice=v['choice'],ms=r['ms'],response=r['response'])
    check(gate(*judges.values())==model['reason'],'changed gate')
    parts=[]
    for stage_row in (blind,inv):
        t=turn(stage_row,scope(82,case=2),True,workers)
        control=next(r['result'] for r in baseline if r.get('stage')==stage_row['stage'])
        check([e['comparison'] for e in t['native']]==[e['comparison'] for e in control['events']]
              and stage_row['result']['answer']==control['answer'],'changed request or outcome')
        parts.append(t)
    check(not parts[0]['tools'] and len(parts[0]['native'])==1 and 'tools/call' not in parts[0]['methods']
          and len(parts[1]['tools'])==parts[1]['methods'].count('tools/call')==1
          and [e['withdrawn'] for e in parts[1]['native']]==[False,True],'tool boundary')
    proof=reconcile(original['state'])
    actual=receipt['receipt']
    answer=parse(inv['result']['answer'],original['questions']['choice']['criteria'],stamp(original['state']))
    check(proof==actual['proof'] and proof['exact']==truth[2]['answer']
          and actual['status']=='unresolved' and actual['inserted'] and
          actual['consistent']==(answer['choice']==proof['exact']) and receipt['answer']==answer
          and receipt['blind_consistent']==(decode(blind['result']['answer'])['choice']==proof['exact']),
          'verified readback')
    return dict(pin=pin,pair=pair,workers=workers,judges=judges,reason=model['reason'],blind=parts[0],
        investigation=parts[1],direct_result=sha(control_raw),
        readback=dict(source=proof['source_sha'],counts=proof['counts'],minor=proof['minor'],
            rivals=len(proof['rivals']),status=actual['status'],readback_ms=actual['readback_ms'],
            consistent=actual['consistent'],elapsed_ms=receipt['elapsed_ms'],
            blind_consistent=receipt['blind_consistent']),adopted=False)


if __name__=='__main__':
    for name in sys.argv[2:]:
        root=Path(sys.argv[1])
        kind=decode((root/name/'pin').read_bytes())['program']
        report={'interaction':interaction,'flow':chain}[kind](root,name)
        print(json.dumps(report,indent=2,allow_nan=False))
