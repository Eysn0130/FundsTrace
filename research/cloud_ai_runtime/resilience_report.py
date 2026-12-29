"""No fault injection is counted as normal-workload throughput."""
from collections import Counter
import json
from pathlib import Path
import sys
from checked import result
from score import dist
from worker import FIRST,check,decode


def report(root,suffix):
    out={}
    code=None
    def read(name):
        nonlocal code
        data,pin=result(root/(name+suffix),name)
        check(pin and pin['meter']['immediate_survivors']==0,'cleanup')
        if not code:
            code=pin['code']['ft-lab']
        check(pin['code']['ft-lab']==code,'candidate drift')
        rows=[decode(l) for l in data.splitlines()]
        out[name]=dict(pin=pin,rows=rows)
        return rows

    startup,load,again=read('lifetime')
    for r,phase in [(startup,'loading'),(load,'inference')]:
        permitted={w[k] for w in r['workers'] for k in ('pid','adapter') if w[k]}
        check(r['phase']==phase and {child for child,_ in r['subreaped']}==permitted,'lost process')
        check(len(permitted)==(2 if phase=='loading' else 4),'process count')
    control=[decode(l) for l in (root/'control').read_bytes().splitlines()][2:4]
    check(again['restart'] and set(again['outputs'])==set(FIRST) and
          all(again['input']==x['request'] and again['outputs'][x['role']]==x['response']
          for x in control),'failed replay parity')

    bad=read('circuit')
    check([v['outcome']['status'] for v in bad[:-1]]==['worker_failed','worker_failed','circuit_open']
          and [v['starts'] for v in bad[:-1]]==[2,4,4] and bad[-1]['footprint']['binary']==code,
          'wrong circuit')
    r=read('faults')
    events=[x for x in r if 'id' in x]
    check(sorted(e['id'] for e in events)==list(range(1,28)) and
        all(x['expected']==x['status'] for x in events),'fault denominator')
    sequence=[x['id'] for x in events if x['id'] in range(18,22)]
    check(sequence==[18,20,19,21],'unfair service')
    check(any(v.get('duplicate',{}).get('reason')=='duplicate' for v in r),'duplicate output')
    pairs=[x for x in events if x['id'] in range(18,22)]
    check(all(x['status']=='ok' for x in pairs),'unexpected rotation failure')
    out['summary']=dict(binary=code,outcomes=Counter(e['status'] for e in events),
        expected=len(events),rotation=sequence,
        rotation_queue_ms=dist(x['queue_ms'] for x in pairs),
        rotation_ms=dist(x['elapsed_ms'] for x in pairs),
        post_grace_wait_ms=events[-1]['queue_ms'],
        foreground_ms=next(x['interactive_wait_ms'] for x in r if 'interactive_wait_ms' in x),
        restart_byte_parity=True)
    return out


if __name__=='__main__':
    print(json.dumps(report(Path(sys.argv[1]),sys.argv[2]),indent=2,allow_nan=False))
