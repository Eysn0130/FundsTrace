"""Measure only the exact common beginning of the public development traffic.

An archived send-to-send interval is not server compute time. No extrapolation.
"""
import json
from pathlib import Path
import sys
from metrics import BUDGET,FILE,PUBLISHED,trial,decode,check,pin

ARCHIVE='be55cdac36ceb8cfef90579cda4fa54f3cde2ba342676b961e8355da7216fe59'
PATHS=['/v1/systemone','/v1/systemone','/tokenize','/v1/chat/completions','/tokenize',
       '/v1/chat/completions','/tokenize']
INTERVALS=['first_to_second','second_to_blind_tokenizer','blind_tokenizer_to_chat',
           'blind_chat_to_investigation_tokenizer','investigation_tokenizer_to_chat',
           'investigation_chat_to_tool_tokenizer']


def aligned(rows,archive):
    n=0
    for r,s in zip(rows,archive):
        if any(r[k]!=s[k] for k in ('path','bytes','sha256')):
            break
        n+=1
    return n


def phase(rows):
    prefix=rows[:7]
    check([p['path'] for p in prefix]==PATHS,'path')
    t=[p['sent_s'] for p in prefix]
    check(0<=t[0] and all(a<b for a,b in zip(t,t[1:])) and t[-1]<BUDGET,'send times')
    return dict(first_send=t[0],seventh_send=t[-1],budget_at_seventh=round(BUDGET-t[-1],3),
                intervals={k:round(y-x,3) for k,x,y in zip(INTERVALS,t[:-1],t[1:],strict=True)})


def run(paths):
    source=Path(__file__).parent.parent/'evidence/ft25_baseline.json'
    check(pin(source)==ARCHIVE,'archive')
    raw=decode(source.read_bytes())
    check(raw['transport_sha256']==FILE and raw['overall_seconds']==BUDGET,'transport')
    table={}
    for key in PUBLISHED:
        posts=raw['cases'][key]['timeline']
        info=phase(posts)
        info['final_sent']=posts[-1]['sent_s']
        info['finishing_budget_at_send']=posts[-1]['remaining_at_send_s']
        table[key]=dict(archive=info,matched=[],shorter_prefix=[])
    seen=set()
    for path in paths:
        doc=decode(path.read_bytes())
        name=doc['name']
        check(name not in seen,'repeated trial')
        seen.add(name)
        measurements=trial(doc)
        for key in PUBLISHED:
            item=doc['cases'][key]
            timing=measurements['cases'][key]
            pair=item['two']['posts']
            record=dict(name=name,receipt=pin(path),status=timing['stage'],completed=timing['complete'],
                        first_bytes=timing['archive_first_bytes'],elapsed_s=timing['paired_s'])
            count=aligned(pair,raw['cases'][key]['timeline'])
            check(count==timing['archive_prefix'],'wrong anchor')
            record['same_request_count']=count
            if count<7:
                table[key]['shorter_prefix'].append(record)
                continue
            check(timing['early'] is not None,'lost early chats')
            steps=[]
            for p,q in zip(pair[:6],pair[1:7],strict=True):
                duration=p['response']['after_s']
                dt=q['sent_s']-p['sent_s']
                check(dt-duration>=-.002,'overlap')
                steps.append(dict(path=p['path'],request=p['sha256'],http_s=duration,
                                  outside_http_s=round(dt-duration,6)))
            record.update(phase(pair),stages=steps,early_chat=timing['early'])
            table[key]['matched'].append(record)
    check(len(seen)>0,'missing attempts')
    return dict(version=1,baseline=ARCHIVE,attempts=len(seen),unit='seconds',cases=table)


if __name__=='__main__':
    print(json.dumps(run(map(Path,sys.argv[1:])),indent=2,allow_nan=False))
