"""Reconcile the actual Relay, Rust dispatch, embedding model and citation readback."""
from pathlib import Path
import json
import re
import subprocess
import sys

from relay_box import LAB,ADD,RELAY,MODELS,check,decode,sha,EMBED
from relay_v5 import STEPS,authority,binding,corpus,payload,PINNED
from interaction_report import identity
from workloads import DOCS

LAB_PATH='research/cloud_ai_runtime/'


def verify(row,spec,kind,workers):
    leg=row[kind]
    receipt=leg['receipt']
    worker=receipt['worker']
    identity(worker,EMBED)
    grant=authority(spec,kind)
    expected=sha(payload(spec,kind).encode())
    stale=kind=='query' and spec[-1]
    summary=leg['summary']
    check(leg['kind']==kind and leg['scope']==receipt['scope_digest']==binding(grant['scope']) and
          leg['source']==grant['source'] and receipt['epoch']==spec[1] and
          workers.setdefault(receipt['generation'],worker)==worker and
          receipt['status']=='ok' and not receipt['reuse'] and receipt['rust_dispatch'] and
          receipt['request']==leg['body']==receipt['input_digest']==expected,'wrong model authority')
    check(leg['status']==(502 if stale else 200)
          and leg['delivered']==(None if stale else receipt['response'])
          and leg['negative']==[401,404,403,403,502,502]
          and summary==dict(count=5,failed=4+int(stale),inflight=0,embedding=3,wiki=1,dsh=1)
          and len(leg['inputs'])==3 and min(leg['inputs'])>0 and sum(leg['inputs'])<=2048
          and 0<leg['elapsed_ms']<240000,'missing or unearned return')
    return dict(kind=kind,scope=leg['scope'],source=leg['source'],withdrawn=stale,
                count=leg['inputs'],status=leg['status'],negative=leg['negative'],summary=summary,
                elapsed_ms=leg['elapsed_ms'],delivered=leg['delivered'],
                rust={k:receipt[k] for k in ('request','response','epoch','elapsed_ms','queue_ms','generation')})


def code(stamp):
    rev=stamp['checkout']
    check(re.fullmatch('[a-f0-9]{40}',rev),'version')
    names=LAB+ADD+('relay_v5.py','relay_box.py','relay.py','models.py','ft-lab')
    pins=stamp['code']
    check(set(pins)==set(names) and pins['relay.py']==RELAY and pins['models.py']==MODELS
          and pins['ft-lab']==PINNED,'candidate set')
    for f in LAB+ADD+('relay_v5.py','relay_box.py'):
        path=LAB_PATH+('' if f in LAB else 'ft25/')+f
        check(sha(subprocess.check_output(['git','show',rev+':'+path]))==pins[f],'changed '+f)


def run(root,name):
    check(root.resolve()==root and root.is_absolute() and re.fullmatch('relay_[a-z0-9_]{1,24}',name),
          'replay path')
    out=root/'ft25'/name
    check(out.resolve()==out,'changed path')
    stamp=decode((out/'stamp').read_bytes())
    data=(out/'relay').read_bytes()
    check(stamp['name']==name and stamp['mode']=='relay' and stamp['sha256']==sha(data)
          and stamp['meter']==decode((out/'meter').read_bytes()) and
          stamp['exit']==stamp['meter']['exit']==stamp['meter']['survivors']==stamp['pressure']['oom']
          ==stamp['pressure']['oom_kill']==0,'failed trial')
    code(stamp)
    rows=list(map(decode,data.splitlines()))
    status=rows.pop()
    outputs=[]
    workers={}
    correct=issued=0
    for spec,row in zip(STEPS,rows,strict=True):
        check(spec==tuple(row['spec']),'wrong step')
        legs=[verify(row,spec,k,workers) for k in ('source','query')]
        ranked=row['ranks']
        book=corpus(spec[3])
        check(len(ranked)==len(row['citations'])==(0 if spec[-1] else 3),'missing or stale')
        for i,ranks in enumerate(ranked):
            check(sorted(ranks)==list(range(3)) and row['citations'][i]==sha(book[ranks[0]].encode()),
                  'citation mismatch')
            issued+=1
            correct+=int(book[ranks[0]]==DOCS[i])
        outputs.append(dict(spec=spec,legs=legs,ranks=ranked,citations=row['citations']))
    check(status['footprint']['binary']==PINNED and status['footprint']['mode']=='serial'
          and len(workers)==status['state']['starts'] and issued==12,'incomplete run')
    return dict(version=5,stamp=stamp,workers=workers,authorized_released=issued,correct=correct,
                real_embedding_batches=2*len(STEPS),negative_http=12*len(STEPS),
                rejected_after_inference=1,steps=outputs)


if __name__=='__main__':
    print(json.dumps(run(Path(sys.argv[1]),sys.argv[2]),indent=2,allow_nan=False))
