"""Versioned diagnostic. Only public development requests enter the isolated first workers."""
import json
from pathlib import Path
import re
import sys

LAB=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LAB))
from capsule import collect,identity
from driver import binding,scope
from score import SERVER,judge_profile
from worker import FIRST,check,choice,decode,encode,sha,stage

BASE='684989fb989ea63aede81f09e6a9888ba464d489'
HANDOFF='7e70bb56d8c77d9329e5509cff3c0906157506dd'
FILE='7caef457718bab24ea328515fe232b5437d65e6db34ff1cae9cc39b0ffd7efb6'
M22='45d5ddae4a68d3425ce01b1b5a3a8c856db098af'
PUBLISHED={
    'window':(1297,'ca24d790f473b9e95fc165d7312c664386d44502763e97de2d8732ad64795911',6,4,1801.70),
    'issuer':(1968,'3c4ba5dbf19a379365449ea0c69ceb6e746f87ca401983b5fabfdcd10a412fad',4,2,1802.88),
}
BUDGET=1800


def hex_digest(s):
    return type(s) is str and re.fullmatch('[a-f0-9]{64}',s) is not None


def load(path):
    data=path.read_bytes()
    check(sha(data)==FILE,'unrecognized development evidence')
    doc=decode(data)
    check(doc['score'] is None and set(doc['cases'])==set(PUBLISHED),'not the diagnostic')
    return doc['cases']


def baseline(doc):
    cases={}
    for key,(size,h,n,k,t) in PUBLISHED.items():
        x=doc[key]
        req=x['request_json']
        check(len(req.encode())==x['request_bytes']==size and sha(req.encode())==h==x['request_sha256'],
              'request identity')
        q=decode(req)['questions']['choice']
        check(q['type']=='choice' and list(q['criteria'])==x['options'] and x['abstain']=='DEFER'
              and x['threshold']==.75 and x['sources']['kind']==key,'contract')
        for arm in ('single','two'):
            v=x[arm]
            check(v['request_sha256']==h and v['request_bytes']==size,'arm changed')
            for role,r in v['first'].items():
                a=choice(role,req,r['response_json'])
                check(sha(r['response_json'].encode())==r['response_sha256'] and
                    r['request_sha256']==h and r['request_bytes']==size and r['output_tokens']==0
                    and a['choice']==r['choice'] and a['confidence']==r['confidence'],'native receipt')
        y=x['two']
        rv=y['review']
        posts=y['posts']
        check(set(y['first'])==set(FIRST) and y['elapsed_s']==t and y['review_eligible'] and
              rv['stage']=='native_http_timeout' and rv['blind_delivered']
              and rv['disclosed_after_blind'] and not rv['terminal_match'] and
              rv['turns']==n and rv['host_invocations']==len(rv['host'])==2
              and rv['host'][0]['exit']==0 and rv['host'][1]['timeout']
              and y['counts']['review_final_constrained']==1
              and rv['forwarded_tool_reads']==len(rv['deliveries'])==k,'unexpected diagnostic')
        check([p['path'] for p in posts]==2*['/v1/systemone']+n*['/tokenize','/v1/chat/completions']
              and all(p['sha256']==h and p['bytes']==size for p in posts[:2])
              and all(hex_digest(p['sha256']) for p in posts),'timeline')
        timeline=[]
        for i,p in enumerate(posts):
            end=posts[i+1]['sent_s'] if i+1<len(posts) else t
            check(0<p['sent_s']<=end and p['bytes']>0,'clock')
            timeline.append(dict(**p,remaining_at_send_s=round(BUDGET-p['sent_s'],3),
                until_next_send_or_end_s=round(end-p['sent_s'],3)))
        check([d['turn'] for d in rv['deliveries']]==list(range(3,n+1)) and
              all(d['name'] in rv['offered'] and all(hex_digest(d[f]) for f in
                  ('arguments_sha256','call_id_sha256','result_sha256')) for d in rv['deliveries']),
              'tool receipt')
        cases[key]=dict(bytes=size,request_sha256=h,presentation=x['presentation'],source=x['sources'],
            native={role:{a:v for a,v in obs.items() if a in ('response_sha256','input_tokens','output_tokens')}
                    for role,obs in y['first'].items()},lease_setup_s=y['lease_setup_s'],
            elapsed_s=t,turns=n,deliveries=rv['deliveries'],stage=rv['stage'],host=rv['host'],
            timeline=timeline,terminal_match=False,first_reason=y['first_gate']['reason'],
            review_reason=y['review_gate']['reason'],score=None)
    return dict(version='ft25-v1',cloud2_base=BASE,cloud2_handoff=HANDOFF,
        cloud5_frozen=M22,transport_sha256=FILE,overall_seconds=BUDGET,cases=cases)


def prepare(root):
    src=root/'transport.json'
    doc=load(src)
    report=baseline(doc)
    for key in PUBLISHED:
        # No previous answers, source files, scores or tool results on the capsule mount.
        packet=root/(key+'.input')
        with packet.open('x') as f:
            print(encode([doc[key]['request_json']]),file=f)
        check(decode(packet.read_bytes())==[doc[key]['request_json']],'input encoding')
    return report


def first(root,key,mode,name):
    doc=load(root/'transport.json')
    baseline(doc)
    packet=root/(key+'.input')
    check(key in PUBLISHED and decode(packet.read_bytes())==[doc[key]['request_json']]
          and mode in ('control','serial','paired13','paired')
          and re.fullmatch('[a-z0-9_-]+',name),'dedicated arm')
    assets=root.parents[1]
    arm=root/name
    code=identity(assets)
    digest=collect(assets,packet,arm,mode)
    check(identity(assets)==code,'code drift')
    with (arm/'origin').open('x') as f:
        print(encode(dict(role=key,mode=mode,file=digest,code=code,transport=FILE)),file=f)
    return scan(root,arm)


def scan(root,arm):
    origin=decode((arm/'origin').read_bytes())
    key,mode=origin['role'],origin['mode']
    x=load(root/'transport.json')[key]
    data=(arm/'receipts').read_bytes()
    meter=decode((arm/'meter').read_bytes())
    check(sha(data)==origin['file'] and origin['transport']==FILE and meter['exit']==meter['survivors']==0
          and meter['sampled_servers_kib']>2000000,'arm')
    rows=list(map(decode,data.splitlines()))
    log=rows.pop()
    if mode=='control':
        check(len(rows)==4 and 'binary' not in log,'direct reference')
        workers=[v['ready'] for v in rows[:2]]
        native=rows[2:]
        pair_ms=native[-1]['host_pair_ms']
        queue=None
    else:
        v,state=rows
        check(v['rust_dispatch'] and v['id']==1 and v['epoch']==1 and not v['reuse']
              and v['scope_digest']==binding(scope(1)) and v['input_digest']==x['request_sha256']
              and state['workers']['starts']==2 and log['binary']==origin['code']['ft-lab']
              and log['mode']==mode,'issuer')
        workers=[v['legs'][role]['worker'] for role in FIRST]
        native=[v['legs'][role]['result'] for role in FIRST]
        pair_ms,queue=v['host_pair_ms'],v['queue_ms']
    check(0<pair_ms<=180000 and workers[0]['pid']!=workers[1]['pid'],'deadline')
    outputs={}
    weights={m['id']:m['sha256'] for m in stage.manifest()}
    for role,w,r,threads in zip(FIRST,workers,native,{'paired':(2,2),'paired13':(1,3)}.get(mode,(4,4))):
        check(w['server']==SERVER and w['build']=='b12548-f8caa5ea3' and w['role']==role
              and w['params']==judge_profile(threads) and w['weight']==weights[role] and
              w['threads']==threads and w['pid']==r['pid'] and w['context']==8192 and w['slots']==1,
              'worker provenance')
        check(r['request']==x['request_sha256'] and r['bytes']==x['request_bytes'] and
              r['response']==sha(r['raw'].encode()),'transport')
        prev=x['two']['first'][role]
        a=choice(role,x['request_json'],r['raw'])
        b=choice(role,x['request_json'],prev['response_json'])
        outputs[role]=dict(worker=w,native_ms=r['ms'],usage=decode(r['raw'])['usage'],
            request_sha256=r['request'],response_sha256=r['response'],
            identical=r['response']==prev['response_sha256'],same_choice=a['choice']==b['choice'],
            confidence_delta=a['confidence']-b['confidence'],
            max_abs_probability_delta=max(abs(y-b['probabilities'][j]) for j,y in a['probabilities'].items()),
            same_side=(a['confidence']>=x['threshold'])==(b['confidence']>=x['threshold']))
    duration=(min(r['end_ns'] for r in native)-max(r['start_ns'] for r in native))/1e6
    check((duration>0)==mode.startswith('paired'),'unexpected overlap')
    return dict(pin=origin,case=key,mode=mode,queue_ms=queue,host_pair_ms=pair_ms,meter=meter,
        overlap_ms=max(0,duration),legs=outputs,review_run=False,settled=False)


if __name__=='__main__':
    action=sys.argv[1]
    root=Path(sys.argv[2])
    check(root.is_absolute() and root.resolve()==root and not root.is_relative_to(Path.cwd()) and
          root.parts[-2:]==('ft25','v1'),'scratch')
    if action=='prepare':
        out=prepare(root)
    elif action=='first':
        out=first(root,*sys.argv[3:])
    elif action=='scan':
        out=[scan(root,root/name) for name in sys.argv[3:]]
    elif action=='audit':
        out=baseline(load(root/'transport.json'))
    else:
        raise ValueError('command')
    print(json.dumps(out,indent=2,allow_nan=False))
