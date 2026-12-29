"""Audit the matched four-run Qwen CLI comparison without qualifying a challenger."""
import json
from pathlib import Path
import sys
from checked import result
from duel import SOURCE
from score import dist,freeze_check,SERVER
from worker import QWEN,check,decode,sha,stage
from workloads import DOCS


def compare(dev):
    _,truth,source=freeze_check(dev)
    weight=next(m['sha256'] for m in stage.manifest() if m['id']==QWEN)
    foreign=decode((dev.parent/'upstream/ik-build/server.json').read_bytes())
    check(foreign['source']==SOURCE,'IK pin')
    engines={'b12548':SERVER,'ik':foreign['sha256']}
    arms=[]
    for name in ('a1','b1','b2','a2'):
        mode='b12548' if name[0]=='a' else 'ik'
        data,pin=result(dev/('duel_'+name),'duel')
        initial,blind,front,done=map(decode,data.splitlines())
        w=initial['worker']
        check(pin['args']==[mode] and initial['mode']==mode and done['complete']
              and [w[k] for k in ('role','weight','server','threads','slots','context')]
              ==[QWEN,weight,engines[mode],4,1,32768],'wrong launch')
        if arms:
            check(pin['code']==arms[0]['pin']['code'],'runner changed')
        check(blind['phase']=='blind' and front['phase']=='front','wrong order')
        b,f=blind['data'],front['data']
        check(len(b['events'])==1 and not b['tools'] and not b['delivered'] and
              'tools/call' not in b['methods'] and len(f['events'])==2 and f['delivered'] and
              f['methods'].count('tools/call')==len(f['tools'])==1 and
              f['tools'][0]['facts_sha256']==sha(DOCS[0].encode()),'tool boundary')
        wire=[]
        for i,e in enumerate(b['events']+f['events']):
            u=e['usage']
            check(e['pid']==w['pid'] and e['budget']['window']==(16384 if i==0 else 32768)
                  and e['budget']['rendered']==u['prompt_tokens']
                  and u['prompt_tokens_details']['cached_tokens']==0 and
                  (i==2 or e['comparison']==e['request']),'execution drift')
            wire.append({k:v for k,v in e.items() if k not in ('start_ns','end_ns')})
        keys=[(e['comparison'],e['budget']['prompt_sha256'],e['usage']) for e in wire]
        if arms:
            check(keys==arms[0]['comparison'],'prompt or token difference')
        check(set(decode(b['answer']))=={'choice'},'choice')
        hits=[decode(b['answer'])['choice']==truth[0]['answer'],f['answer'] in ('V-240[R1]','V-240 [R1]')]
        arms.append(dict(name=name,pin=pin,worker=w,engine=mode,wire=wire,comparison=keys,
            blind_answer=sha(b['answer'].encode()),front_answer=sha(f['answer'].encode()),
            hits=hits,blind_ms=b['ms'],front_ms=f['ms'],tool=f['tools'][0],
            front_first_ms=f['first_upstream_ms'],wall_ms=done['wall_ms']))
    results={}
    for mode in engines:
        runs=[a for a in arms if a['engine']==mode]
        hits=sum(sum(a['hits']) for a in runs)
        meters=[a['pin']['meter'] for a in runs]
        results[mode]=dict(attempts=2*len(runs),correct=hits,
            correct_per_min=round(hits*60000/sum(m['arm_wall_ms'] for m in meters),4),
            cpu_s=sum(m['cpu_s'] for m in meters),peak_kib=max(m['sampled_tree_kib'] for m in meters),
            measured_ms=dist(m['arm_wall_ms'] for m in meters),
            **{k:dist(a[k] for a in runs) for k in ('blind_ms','front_ms','front_first_ms','wall_ms')})
    return dict(input_sha=source['inputs_sha256'],case=0,prompt_match=True,
                same_answers=len({(a['blind_answer'],a['front_answer']) for a in arms})==1,
                results=results,runs=arms,qualified=False)


if __name__=='__main__':
    print(json.dumps(compare(Path(sys.argv[1])),indent=2,allow_nan=False))
