"""Verify and summarize fixed one-variable probes, including failures."""
from collections import defaultdict
import json
from pathlib import Path
import sys
from checked import result

from score import dist,freeze_check
from worker import FIRST,QWEN,EMBED,check,choice,decode,sha,stage


def summarize(root,name):
    packets,labels,_=freeze_check(root)
    control=root/'control'
    if control.is_dir():
        stat=decode((control/'meter').read_bytes())
        check(stat['exit']==stat['survivors']==0 and stat['samples']>0,'control did not finish')
        control=control/'receipts'
    baseline={(r['role'],r['i']):r for r in map(decode,control.read_bytes().splitlines()) if 'i' in r}
    native=[decode(x) for x in result(root/'product1','workloads')[0].splitlines()]
    kb=native[1]['kb']
    items=defaultdict(list)
    raw,pin=result(root/name,'ablate')
    for line in raw.splitlines():
        x=decode(line)
        items[x['profile'],x['role']].append(x)
    pins={w['id']:w['sha256'] for w in stage.manifest()}
    report=dict(sha256=sha(raw),pin=pin,trials=[])
    for (profile,role),xs in items.items():
        row=dict(profile=profile,role=role)
        report['trials'].append(row)
        end=xs[-1]
        check(end['event'] in ('failed','end'),'unfinished')
        if end['event']=='failed':
            row.update(failure=end['error'],elapsed_ms=round(end['elapsed_ms'],2))
        else:
            row.update(wall_ms=round(end['wall_ms'],2),cpu_s=round(end['cpu_s'],3),
                       major_faults=end['major_faults'])
        if xs[0]['event']!='ready':
            check('failure' in row,'worker missing')
            continue
        w=xs[0]['worker']
        build='b13368' if profile=='v1.2.0' else 'b12548'
        check(w['role']==role and w['weight']==pins[role] and w['build']==build+'-'+stage.RELEASES[build][3][:9]
              and w['archive']==stage.RELEASES[build][2],'release')
        row.update(worker=w)
        if role in FIRST:
            data=xs[1:-1]
            row.update(events=[])
            for e in data:
                i=e['index']
                ref=baseline[role,i]
                a=choice(role,packets[i],e['raw'])
                check(e['pid']==w['pid'] and e['request']==ref['request']
                      and e['response']==sha(e['raw'].encode()),'provenance')
                prior=choice(role,packets[i],ref['raw'])
                row['events'].append(dict(index=i,response=e['response'],byte_match=ref['response']==e['response'],
                    choice_match=a['choice']==prior['choice'],confidence_change=a['confidence']-prior['confidence'],
                    max_probability_change=max(abs(a['probabilities'][k]-prior['probabilities'][k]) for k in a['probabilities']),
                    correct=a['choice']==labels[i]['answer'],ms=round(e['ms'],3),peak_kib=e['peak_kib'],
                    tokens=decode(e['raw'])['usage']))
            row['native_ms']=dist(e['ms'] for e in data)
            row['overlap_ms']=[round(max(0,min(a['end_ns'],b['end_ns'])-max(a['start_ns'],b['start_ns']))/1e6,2)
                               for a,b in zip(data[::2],data[1::2])]
        elif role==EMBED:
            row['kb']=[dict(batch=x['batch'],native_ms=sum(e['ms'] for e in x['events']),
                         rank_match=x['ranks']==kb['ranks'],vector_match=x['vector_sha']==kb['vector_sha'],
                         vector_digest=x['vector_sha']) for x in xs[1:-1]]
        else:
            check(role==QWEN,'role')
            for e,b in zip(xs[1:-1],native[3:]):
                check(e['event']==b['mode'] and e['delivered']==b['result']['delivered'],'stage')
                row[e['event']]=dict(ms=round(e['ms'],2),same_answer=e['answer']==b['result']['answer'],
                    answer_sha=sha(e['answer'].encode()),methods=e['methods'],
                    events=[{k:v for k,v in o.items() if k in ('budget','timings','first_ms','ms','usage',
                            'peak_kib','comparison','request','response')} for o in e['events']])
    return report


if __name__=='__main__':
    print(json.dumps(summarize(Path(sys.argv[1]),sys.argv[2]),indent=2,allow_nan=False))
