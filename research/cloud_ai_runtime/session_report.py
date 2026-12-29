"""Recompute live DSH + retrieval evidence and compare complete turns."""
from collections import Counter
import json
from pathlib import Path
import sys
from checked import result

from citation import Page,digest
from driver import binding,scope
from score import dist,SERVER
from sessions import BOOKS,INSTRUCTION,transcript
from worker import EMBED,QWEN,check,decode,encode,sha,stage

TASKS=[(1,'shipment reference'),(2,'shipment reference'),(1,'packing slip')]


def audit(file):
    data,pin=result(file,'sessions')
    rows=[decode(x) for x in data.splitlines()]
    foot=rows.pop()
    check(len(rows)==len(TASKS),'lost turn')
    footprint=foot['footprint']
    generations={}
    turns=[]
    seen=[]
    histories={i:transcript(i) for i in BOOKS}
    manifest={i['id']:i['sha256'] for i in stage.manifest()}
    for index,((case,field),row) in enumerate(zip(TASKS,rows)):
        chat=scope(case,case=case,canvas=case,edition=case)
        kb=scope(100+case,case=case,canvas=case,edition=case)
        check((index,case,field)==(row['i'],row['case'],row['field']),'changed task')
        check(row['history_sha']==digest(encode(histories[case])),'history drift')
        base=Page.read(chat,kb,BOOKS[case],field)
        ranks=row['ranks']
        check(len(ranks)==3 and all(sorted(v)==[0,1,2] for v in ranks),'lost page')
        correct=sum(order[0]==i for i,order in enumerate(ranks))
        accepted=row.get('result')
        events=accepted['events'] if accepted else row['events']
        legs=row['receipts']
        for i,leg in enumerate(legs):
            role,identity=(EMBED,kb) if i==0 else (QWEN,chat)
            w=leg['worker']
            check(leg['id'] not in seen and leg['epoch']==1 and leg['rust_dispatch'] and
                  leg['status']=='ok' and not leg['reuse'] and leg['scope_digest']==binding(identity)
                  and leg['input_digest']==leg['request'],'wrong scope')
            seen.append(leg['id'])
            check(w['role']==role and w['server']==SERVER and w['weight']==manifest[role] and
                  w['threads']==4 and w['context']==(32768 if i else 8192) and w['slots']==1,
                  'unqualified worker')
            check(generations.setdefault(leg['generation'],w)==w,'generation changed')
        for native,leg in zip([row['embedding'],*events],legs):
            check(native['pid']==leg['worker']['pid'] and all(native[k]==leg[k]
                  for k in ('request','response','ms')),'mismatched native leg')
        proof=None
        if accepted:
            check(len(legs)==3 and len(events)==2 and accepted['delivered'] and
                len(accepted['tools'])==accepted['methods'].count('tools/call')==1,'CLI evidence')
            check(row['instruction_sha']==digest(INSTRUCTION),'different skill')
            proof=base.verify(chat,kb,BOOKS[case],accepted['tools'][0],accepted['answer'])
            check(proof==row['proof'] and proof['verified']==row['correct'],'bad source readback')
            if proof['verified']:
                histories[case].append(dict(user=f'What is the basalt {field} code in this archive?',
                                            assistant=accepted['answer']))
        else:
            check(row['correct'] is False,'unresolved accepted')
        turns.append(dict(i=index,case=case,field=field,history=row['history_sha'],
            rank_hits=correct,vector=row['vector_sha'],proof=proof,correct=row['correct'],
            failure=row.get('error'),wall_ms=round(row['ms'],3),
            first_upstream_ms=round(row['before_cli_ms']+accepted['first_upstream_ms'],3)
                if accepted and accepted['first_upstream_ms'] is not None else None,
            cli_ms=accepted['ms'] if accepted else None,queue_ms=[l['queue_ms'] for l in legs],
            starts=[l['generation'] for l in legs],readback_ms=row.get('readback_ms'),
            tool_deliveries=(accepted or row)['methods'].count('tools/call'),
            tool_ms=accepted['tools'][0]['tool_ms'] if accepted else None,
            embedding={k:row['embedding'][k] for k in ('request','response','usage','input_counts','ms','peak_kib','preflight_ms')},
            events=[{k:e[k] for k in ('request','native','comparison','response','usage','first_ms',
                  'timings','ms','peak_kib','budget','preflight_ms') if k in e} for e in events]))
    wall=sum(r['wall_ms'] for r in turns)
    correct=sum(r['correct'] for r in turns)
    check(footprint['samples']>0,'unmeasured')
    return dict(file=sha(data),pin=pin,**footprint,starts=foot['status']['starts'],
                loads=Counter(v['role'] for v in generations.values()),correct=correct,offered=len(turns),
                correct_per_min=round(correct*60000/wall,4),total_ms=round(wall,3),
                wall_ms=dist(r['wall_ms'] for r in turns),rank_hits=sum(t['rank_hits'] for t in turns),
                first_upstream_ms=dist(r['first_upstream_ms'] for r in turns if r['first_upstream_ms'] is not None),
                queue_ms=dist(x for r in turns for x in r['queue_ms']),workers=generations,turns=turns)


def compare(root,names):
    runs={}
    for i,n in enumerate(names):
        run=audit(root/n)
        if i==0:
            base=run
        def chain(k):
            return [[e[k] for e in r['events']] for r in run['turns']]
        def ref(k):
            return [[e[k] for e in r['events']] for r in base['turns']]
        run['comparison']=dict(same_effective=chain('request')==ref('request'),
            same_normalized=chain('comparison')==ref('comparison'),
            same_usage=chain('usage')==ref('usage'),
            **{'same_'+k:all(a[k]==b[k] for a,b in zip(run['turns'],base['turns']))
                for k in ('proof','vector','history','rank_hits','tool_deliveries','correct')})
        runs[n]=run
    return runs


if __name__=='__main__':
    print(json.dumps(compare(Path(sys.argv[1]),sys.argv[2:]),indent=2,allow_nan=False))
