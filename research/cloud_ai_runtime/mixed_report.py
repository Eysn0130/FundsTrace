"""Post-run multi-lane audit. Keep failed and expired submissions in all denominators."""
from collections import Counter,defaultdict
from pathlib import Path
import json
import sys
from checked import result
from driver import binding
from mixed import grant,LANE,message
from score import SERVER,dist,freeze_check
from worker import EMBED,FIRST,QWEN,check,choice,decode,sha,stage


def report(dev,name):
    data,pin=result(dev/name,'mixed')
    mode,=pin['args']
    rows=list(map(decode,data.splitlines()))
    end=rows.pop()
    check(pin['code']['ft-lab']==end['footprint']['binary'] and end['state']['held'] and
          not end['state']['workers'] and end['order']==[r['job'] for r in rows] and
          sorted(end['order'])==list(range(1,13)),'terminal receipts')
    packets,oracle,_=freeze_check(dev)
    raw=dev/'control'
    if raw.is_dir():
        raw=raw/'receipts'
    direct={(x['i'],x['role']):x for x in map(decode,raw.read_bytes().splitlines()) if 'role' in x}
    kb=dev/'product1'
    if kb.is_dir():
        kb=kb/'receipts'
    reference=decode(kb.read_bytes().splitlines()[1])['kb']['vector_sha']
    weights={m['id']:m['sha256'] for m in stage.manifest()}
    counts=Counter()
    workers={}
    lanes=defaultdict(list)
    correct=0
    for row in rows:
        i=row['session']
        counts[i]+=1
        lane=LANE[i]
        body=message(i,counts[i],packets)
        check(row['turn']==counts[i] and row['issuer']==binding(grant(i)) and
              lane==row['lane'] and row['input']==sha(body.encode()),'request or session mismatch')
        lanes[lane].append(row)
        row['correct']=False
        if row['status']!='ok':
            check('legs' not in row,'partial')
            continue
        check(row['rust_dispatch'] and row['queue_ms']>=0 and row['elapsed_ms']>=row['queue_ms'],'queue')
        legs=row['legs']
        check(set(legs)==(set(FIRST) if lane=='pair' else {QWEN if lane=='chat' else EMBED}),
              'missing leg')
        for role,r in legs.items():
            w=r.pop('worker')
            threads=(1 if role==FIRST[0] else 3) if role in FIRST and mode=='paired13' else 4
            check(w['role']==role and w['weight']==weights[role] and w['server']==SERVER
                  and w['threads']==threads and w['slots']==1 and workers.setdefault(r['generation'],w)==w
                  and r['request']==row['input'],'worker changed')
        if lane=='chat':
            u=legs[QWEN]['usage']
            check(0<row['first_ms']<=row['host_ms'] and u['prompt_tokens_details']['cached_tokens']==0
                  and u['prompt_tokens']==legs[QWEN]['budget']['rendered'],'chat')
            row['correct']=row['answer']==sha(('V-240' if i==1 else 'S-645').encode())
        elif lane=='pair':
            index=0 if i==6 else 5
            valid=[]
            for role in FIRST:
                raw=legs[role].pop('native')
                v=choice(role,body,raw)
                check(sha(raw.encode())==legs[role]['response']==direct[index,role]['response'],'changed judge')
                valid.append(v['choice']==oracle[index]['answer'])
            row['correct']=all(valid)
        else:
            row['correct']=row['vector_sha']==reference and [r[0] for r in row['ranks']]==[0,1,2]
        correct+=int(row['correct'])
    check(counts==Counter({i:(1 if i in (6,7) else 2) for i in LANE}),'coverage')
    ok=[r for r in rows if r['status']=='ok']
    order=[r['session'] for r in ok]
    if len(ok)==len(rows):
        check(order==[1,3,2,3,1,2,6,7,4,5,4,5] and
              ok[6]['released_ms']-ok[5]['released_ms']>=19900 and
              end['starts']==len(workers),'arbitration')
    meter=pin['meter']
    waits={}
    for i in LANE:
        values=[r['queue_ms'] for r in rows if r['session']==i and r['queue_ms'] is not None]
        waits[i]={**dist(values),'max':round(max(values),3) if values else None}
    # Both indexing issuers have two offers before either is eligible.
    # No service-share inference for classes with different arrival times.
    shares=[sum(r['session']==s for r in ok) for s in (4,5)]
    index=[r['session'] for r in ok if r['lane']=='index']
    skips={4:0,5:0}
    remaining={4:2,5:2}
    maximum=0
    for winner in index:
        remaining[winner]-=1
        for issuer in skips:
            skips[issuer]=skips[issuer]+1 if issuer!=winner and remaining[issuer] else 0
            maximum=max(maximum,skips[issuer])
    fairness=dict(equal_backlog_scope_ids=[4,5],successful_index_jobs=shares,
        jain=sum(shares)**2/(2*sum(x*x for x in shares)) if sum(shares) else None,
        skipped_eligible_max=maximum if len(index)==4 else None)
    reloads={r:sum(w['role']==r for w in workers.values())-1 for r in sorted({w['role'] for w in workers.values()})}
    last_foreground=max((r['released_ms'] for r in rows if r['lane'] in ('lookup','chat')),default=0)
    drain=end['wall_ms']-last_foreground
    return dict(name=name,pin=pin,mode=mode,workers=workers,starts=end['starts'],
        order=order,session_queue_ms=waits,fairness=fairness,reloads=reloads,
        drain_ms=round(drain,3),pending_at_close=0,wrong_or_missing=[r['job'] for r in rows if not r['correct']],
        wall_ms=meter['arm_wall_ms'],cpu_s=meter['cpu_s'],
        correct=correct,offered=len(rows),success=len(ok),
        correct_per_min=round(correct*60000/meter['arm_wall_ms'],4),timeouts=sum(r['status']=='timeout' for r in rows),
        foreground_first_ms=dist(r['first_ms'] for r in lanes['chat'] if 'first_ms' in r),
        lanes={k:dict(queue_ms=dist(r['queue_ms'] for r in rs if r['queue_ms'] is not None),
                  terminal_ms=dist(r['host_ms'] for r in rs),correct=sum(r['correct'] for r in rs),
                  offered=len(rs),status=Counter(r['status'] for r in rs)) for k,rs in lanes.items()},
        receipts=rows)


if __name__=='__main__':
    print(json.dumps([report(Path(sys.argv[1]),n) for n in sys.argv[2:]],indent=2,allow_nan=False))
