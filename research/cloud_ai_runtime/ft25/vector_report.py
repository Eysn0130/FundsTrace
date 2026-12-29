"""Verify complete embedding workloads, item obligations, expiration and source-lineage boundaries."""
from collections import defaultdict
from pathlib import Path
import re
import sys

from vector_box import decode,encode,sha,check,EMBED
from retrieve_v2 import PLAN,DOCS,PINNED,MODEL,authority,payload,binding
from interaction_report import identity
from score import dist


def audit(root,name):
    check(root.is_absolute() and root==root.resolve() and re.fullmatch('vector_[a-z0-9_]{1,24}',name),'store')
    path=root/'ft25'/name
    check(path.resolve()==path,'path')
    stamp=decode((path/'stamp').read_bytes())
    mode=stamp['mode']
    check(stamp['name']==name and mode in ('control','cached') and stamp['exit']==stamp['meter']['exit']==0
          and stamp['meter']['survivors']==stamp['pressure']['oom']==0,'failed trial')
    data=(path/'retrieval').read_bytes()
    check(sha(data)==stamp['sha256'],'modified run')
    rows=list(map(decode,data.splitlines()))
    last=rows.pop()
    check(len(rows)==len(PLAN) and last['version']=='0.2.0' and last['mode']==mode
          and last['coordinator']==stamp['code']['ft25-runtime'] and
          last['host']['binary']==stamp['code']['ft-lab']==PINNED,'trial control')
    # Histories fixed before the run. Regrant and source revision each
    # force two genuine misses, even with identical request content.
    expected={1,2,4,5,7,9,12,14} if mode=='cached' else set()
    entries={}
    identities={}
    workers={}
    citations=[sha(t.encode()) for t in DOCS]
    for i,(r,spec) in enumerate(zip(rows,PLAN,strict=True)):
        check(r['index']==i and tuple(r['spec'])==spec and len(r['legs'])==2 and
              0<r['elapsed_ms']<=480000,'missing work')
        order=[0,1,2] if spec[3]==1 else [2,0,1]
        expected_ranks=[order.index(j) for j in range(3)]
        check(len(r['ranks'])==3 and all(sorted(k)==[0,1,2] for k in r['ranks']),'lost document')
        r['correct']=r['citations']==citations and [k[0] for k in r['ranks']]==expected_ranks
        if spec[-1]:
            entries.clear()
        for j,kind in enumerate(('source','query')):
            b=authority(spec,kind)
            scope=binding(b['scope'])
            key=r['legs'][j]
            target=key['authority']
            body=sha(payload(spec,kind).encode())
            check(key['kind']==kind and key['scope']==scope and key['source']==b['source']
                  and key['request']==body and key['hit']==(i in expected)
                  and 0<key['elapsed_ms']<=240000 and identities.setdefault(target,scope)==scope,
                  'cache boundary')
            if key['hit']:
                check('dispatch' not in key and entries.get((target,body))==key['vector_sha256'],
                      'unbacked vector hit')
            else:
                e=key['dispatch']
                w=e['worker']
                identity(w,EMBED)
                counts=key['input_counts']
                check(w['weight']==MODEL and e['scope_digest']==scope and e['epoch']==b['scope']['epoch']
                      and e['status']=='ok' and e['rust_dispatch'] and e['request']==e['input_digest']==body
                      and len(counts)==3 and all(n>0 for n in counts) and sum(counts)<=2048
                      and sum(counts)==key['usage']['prompt_tokens']==key['usage']['total_tokens']
                      and workers.setdefault(e['generation'],w)==w,'worker drift')
                entries[target,body]=key['vector_sha256']
    return dict(stamp=stamp,runs=rows,close=last)


def compare(root,names):
    arms=[]
    groups=defaultdict(list)
    for name in names:
        record=audit(root,name)
        if arms:
            check(record['stamp']['code']==arms[0]['stamp']['code'],'code changed')
            for a,b in zip(arms[0]['runs'],record['runs'],strict=True):
                check(all(a[k]==b[k] for k in ('index','spec','citations','ranks','correct'))
                      and all(all(x[k]==y[k] for k in ('kind','request','source','scope','vector_sha256'))
                      for x,y in zip(a['legs'],b['legs'],strict=True)),'retrieval difference')
        arms.append(record)
        groups[record['stamp']['mode']].append(record)
    result={}
    for mode,group in groups.items():
        rows=[r for a in group for r in a['runs']]
        meters=[a['stamp']['meter'] for a in group]
        good=sum(r['correct'] for r in rows)
        wall=sum(x['arm_wall_ms'] for x in meters)
        result[mode]=dict(offered=len(rows),correct=good,queries=3*len(rows),
            matrix_hits=sum(key['hit'] for r in rows for key in r['legs']),
            native_calls=sum(not key['hit'] for r in rows for key in r['legs']),
            elapsed_ms=dist(r['elapsed_ms'] for r in rows),
            cold_ms=dist(r['elapsed_ms'] for r in rows if r['index']==0),
            warm_ms=dist(r['elapsed_ms'] for r in rows if r['index']!=0),
            wall_ms=round(wall,3),cpu_s=round(sum(x['cpu_s'] for x in meters),3),
            correct_per_min=round(good*60000/wall,4),peak_tree_kib=max(x['sampled_tree_kib'] for x in meters))
    return dict(summary=result,arms=arms)


if __name__=='__main__':
    print(encode(compare(Path(sys.argv[1]),sys.argv[2:])))
