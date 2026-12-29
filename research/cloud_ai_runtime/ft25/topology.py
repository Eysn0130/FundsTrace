"""Freeze the two equal-width masks. Check the real child, controller and trace together."""
from pathlib import Path
import json
import re
import subprocess
import sys

from framing_v4 import CLASSES,WIRE,GATE
from readback_v1 import (CHECKPOINT,BASE,BUDGET,FILE,PINS,PUBLISHED,POST,SERVER,SOURCES,baseline,
    check,compare,decode,encode,find,hex_digest,lifecycle,load,number_fields,one,pin,sha)
from summary import PROCEDURE,SKILL,qualify
from proof_v4 import verify

CONTROLLER='2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81'
M27='1ca23a13bce20336ff3c7f56d62d7bd08aabb55b'
LAB='research/cloud_ai_runtime/'
HERE=Path(__file__).resolve().parent
MASKS={'packed':[0,1,2,3],'spread':[0,1,2,4]}
SEQUENCE=['topo_packed_ab','topo_spread_ab','topo_spread_ba','topo_packed_ba']


def layout(policy):
    return dict(policy=policy,allowed=[0,1,2,3,4],domains=[[0,1],[2,3],[4]],mask=MASKS[policy])


def inputs():
    names=('box_v4.py','replay_v4.py','framing_v4.py','proof_v4.py','topology.py',
           'placement/Cargo.toml','placement/Cargo.lock','placement/src/main.rs','placement/src/lib.rs')
    return {key:pin(HERE/key) for key in names}


def probe(root):
    binary=root/'ft25/placement-target/release/ft25-placement'
    check(binary==binary.resolve() and pin(root/'ft25/target/release/ft25-runtime')==CONTROLLER,
          'previous release')
    digest=pin(binary)
    probes={}
    for policy,mask in MASKS.items():
        report=decode(subprocess.check_output([binary,policy,'probe'],timeout=8))
        check(report==dict(binary=digest,layout=layout(policy),probe=True,child=mask),'different topology')
        probes[policy]=report
    return dict(probes=probes,controller=CONTROLLER,code=inputs(),order=SEQUENCE,wire=WIRE,gateway=GATE)


def validate_layout(name,data,commitment):
    check(name in SEQUENCE and commitment['order']==SEQUENCE and inputs()==commitment['code'],
          'unregistered profile')
    policy=name.split('_')[1]
    selected=commitment['probes'][policy]
    # Python bools compare equal to 0 and 1. Reject that substitution in the
    # two CPU lists, the measured exit code and the probed mask as well.
    def exact(x):
        return json.dumps(x,sort_keys=True,allow_nan=False)
    check(hex_digest(selected['binary']) and exact(commitment['probes'])==exact({
        k:dict(binary=selected['binary'],layout=layout(k),child=v,probe=True)
        for k,v in MASKS.items()}),'different child')
    check(all(type(data[k]) is int for k in ('exit','period','quota','start_mib','end_mib'))
          and type(data['wall_s']) in (float,int),'layout types')
    check(data['name']==name and data['version']=='0.4.0' and
          data['controller']==commitment['controller']==CONTROLLER and
          data['stable'] is True and data['exit']==0 and data['issuer']==commitment['code']['box_v4.py']
          and exact(data['layout'])==exact(selected['layout'])==exact(layout(policy)) and
          data['quota']==4*data['period']>0 and data['binary']==selected['binary']
          and 0<data['start_mib']<4096 and data['end_mib']>0 and
          0<data['wall_s']<5400,'changed resource envelope')
    check(set(data['cpu_cgroup'])=={'usage_usec','user_usec','system_usec','nr_periods',
                  'nr_throttled','throttled_usec'} and all(type(v) is int and v>=0
                  for v in data['cpu_cgroup'].values()),'invalid quota observation')
    return MASKS[policy]


def frames(events):
    reports=[]
    generated=0
    for case in PUBLISHED:
        arm=[e for e in events if e['case']==case and e['arm']=='two']
        chats=[e for e in find(arm,'send') if e['path']==POST]
        calls=find(arm,'framing')
        expected=[one([r for r in find(arm,'response') if r['seq']==x['seq']]) for x in chats]
        native=[v for v in expected if v.get('error') is None]
        local=find(arm,'closing_generated')
        if local:
            close=one(local)
            check(len(chats)>=2 and len(native)==len(chats) and len(calls)==len(native)+1 and
                  type(close['elapsed_ns']) is int and close['elapsed_ns']>=0
                  and calls[-2]['result']=='returned' and calls[-2]['t']<=close['t']<=calls[-1]['t']
                  and close['body'] not in {r['sha256'] for r in native},'unbound closing')
            generated+=1
        for i,(r,e) in enumerate(zip(native+local,calls,strict=True)):
            model=i<len(native)
            body=r['sha256'] if model else r['body']
            check(body==e['body'] and hex_digest(body) and
                  e['result'] in CLASSES and r['t']<=e['t'] and type(e['elapsed_ns']) is int
                  and e['elapsed_ns']>=0 and (e['line'] is None or type(e['line']) is int and
                                            1<=e['line']<=798),'unbound parser')
            check(e['result']!='returned' or e['line'] is None,'return with exception site')
            if model and i+1<len(native):
                check(e['t']<=chats[i+1]['t'],'late parse')
            reports.append(dict(case=case,seq=r['seq'] if model else None,
                origin='native' if model else 'gateway',response_sha256=body,
                parser_result=e['result'],wire_line=e['line'],elapsed_ns=e['elapsed_ns'],
                closing_ns=None if model else r['elapsed_ns']))
    check(len(reports)==len(find(events,'framing')) and
          generated==len(find(events,'closing_generated')),'unattributed read')
    return reports


def terminal_writer(row,readings):
    # The blind turn is in the post log. The terminal receipt covers the
    # investigation only. The gateway may serialize one extra local answer.
    review=row['review']
    chats=[p for p in row['posts'] if p['path']==POST]
    native=[e for e in readings if e['origin']=='native']
    local=[e for e in readings if e['origin']=='gateway']
    if not review['terminal_match'] or len(chats)<2:
        return
    terminal=review['terminal']
    check(len(native)==len(chats) and len(local)<=1 and
          terminal['gateway_close'] is bool(local) and
          terminal['model_request_sha256']==[p['sha256'] for p in chats[1:]] and
          terminal['final_model_response_sha256']==native[-1]['response_sha256']
          ==chats[-1]['response']['sha256'],'terminal writer')


def bound_revision(stamp):
    current=stamp['checkout']
    check(re.fullmatch('[0-9a-f]{40}',current),'revision')
    lab=('meter.py','worker.py','stage.py')
    base=('replay_v1.py','clock_v1.py','box_v1.py','transport_v1.py','replay_deps.py',
          'box_v2.py','replay_v2.py','bridge_v2.py')
    extra=('box_v4.py','replay_v4.py','framing_v4.py')
    check(set(stamp['code'])==set(lab+base+extra+('ft25-runtime','SKILL.md')),'files changed')
    for name,expected in stamp['code'].items():
        if name=='ft25-runtime':
            check(expected==CONTROLLER,'unverified controller')
            continue
        ref=current if name in extra else M27
        path=PROCEDURE if name=='SKILL.md' else LAB+('' if name in lab else 'ft25/')+name
        check(sha(subprocess.check_output(['git','show',ref+':'+path]))==expected,'wrong file '+name)
    return current


def run(root,name,commitment):
    check(root.is_absolute() and root==root.resolve() and re.fullmatch('[a-z][a-z0-9_]{0,36}',name),'store')
    out=root/'ft25'/name
    check(out.resolve()==out,'unsafe root')
    stamp=decode((out/'stamp').read_bytes())
    check(stamp['mode']=='reference' and stamp['public']==SOURCES and
          stamp['pins']==PINS and stamp['exit']==0 and sorted(stamp['order'])==sorted(PUBLISHED) and
          all(pin(out/f)==stamp[f] for f in ('meter','finish','timeline')),'invalid run')
    revision=bound_revision(stamp)
    check(stamp['procedure_file']==stamp['code']['SKILL.md']==SKILL
          and stamp['procedure']==pin(out/'procedure'),'Skill mount')
    proof=decode((out/'procedure').read_bytes())
    check(proof['delivery']=='host-inline-v1' and proof['source']==SKILL and
          hex_digest(proof['block_sha256']) and type(proof['bytes']) is int and proof['bytes']>0,'Skill delivery')
    procedure={k:proof[k] for k in ('source','delivery','block_sha256','bytes')}
    events=[decode(line) for line in (out/'timeline').read_bytes().splitlines()]
    check([r['case'] for r in find(events,'prepare')]==stamp['order']
          and all(a['t']<=b['t'] for a,b in zip(events,events[1:]))
          and events[-1]['event']=='closed','clock')
    folder=decode((out/'finish').read_bytes())['application']
    check(re.fullmatch('isolated-[a-z0-9_]{8}',folder),'fund store')
    app=out/'runs'/folder
    check(app.resolve()==app and list((out/'runs').iterdir())==[app],'store changed')
    archived=load(root/'ft25/v1/transport.json')
    baseline(archived)
    cases={}
    for key in stamp['order']:
        raw=decode((app/('native-'+key+'.json')).read_bytes())
        single=decode((app/('single-'+key+'.json')).read_bytes())
        check(single['single']==raw['single'] and all(raw[k]==v for k,v in single['packet'].items()),
              'arm drift')
        record=compare([r for r in events if r['case']==key],raw,archived[key])
        record['outcome']=qualify(record,raw['two'],archived[key])
        cases[key]=record
    limits=number_fields(stamp['memory_events'],'low high max oom oom_kill oom_group_kill')
    meter=number_fields(decode((out/'meter').read_bytes()),
        'arm_wall_ms exit samples sampled_tree_kib sampled_anon_kib sampled_servers_kib child_max_kib '
        'cpu_s major_faults immediate_survivors survivors')
    check(meter['survivors']==meter['exit']==limits['oom']==limits['oom_kill']==0,'cleanup')
    check(re.fullmatch('[0-9a-f]{40}',stamp['checkout']),'checkout')
    result=dict(version='ft25-topology-4',name=name,mode=stamp['mode'],order=stamp['order'],
                checkout=stamp['checkout'],recipe=revision,observer=CHECKPOINT,
                cloud2=BASE,transport=FILE,public=SOURCES,pins=PINS,server=SERVER,
                procedure=procedure,stamp=pin(out/'stamp'),timeline=stamp['timeline'],
                code=stamp['code'],overall_seconds=BUDGET,
                after_server_pin_to_ready_s=one(find(events,'verified'))['t'],pressure=limits,
                meter=meter,workers=lifecycle(events),cases=cases)
    logs=out.with_suffix('.placement').read_bytes().splitlines()
    check(len(logs)==2 and logs[0].startswith((name+' reference 0 ').encode()),'launcher record')
    charge=decode(logs[1])
    mask=validate_layout(name,charge,commitment)
    check(one(find(events,'verified'))['cpus']==mask and charge['wall_s']>=stamp['wall_s']-.001
          and stamp['order']==(['window','issuer'] if name.endswith('_ab') else ['issuer','window'])
          and procedure['block_sha256']=='0eba55db567fc57fe179c439eaaa1b300b156d0800e9519e143b7ab6f23bb945'
          and procedure['bytes']==1797 and commitment['wire']==WIRE and commitment['gateway']==GATE,
          'different experiment')
    result['adapter']=verify(out,stamp,result,mask)
    result['placement']=charge
    result['wire']=WIRE
    result['parser']=frames(events)
    for kind,row in cases.items():
        terminal_writer(row['two'],[v for v in result['parser'] if v['case']==kind])
    return result


if __name__=='__main__':
    root=Path(sys.argv[1])
    name=sys.argv[2]
    if name=='probe':
        print(encode(probe(root)))
    else:
        commitment=decode((HERE.parent/'evidence/ft25_placement.json').read_bytes())
        print(encode(run(root,name,commitment)))
