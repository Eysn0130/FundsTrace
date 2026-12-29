"""Join v3's two independently pinned process trees, with no plaintext or release authority."""
from pathlib import Path
import json
import re
import subprocess
import sys

from box_v2 import PROCEDURE,SKILL
from lease_wave import accept
from readback_v1 import (CHECKPOINT,BASE,BUDGET,FILE,PINS,PUBLISHED,SERVER,SOURCES,baseline,
    check,compare,decode,encode,find,lifecycle,load,number_fields,one,pin,sha)
from summary import qualify
from transport_v1 import M22
from live_report import verify
from isolate import COMMON,PROGRAMS

EXE='4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3'
LAB='research/cloud_ai_runtime/'


def bound_revision(stamp):
    revision=stamp['checkout']
    check(re.fullmatch('[0-9a-f]{40}',revision),'revision')
    lab=('meter.py','worker.py','stage.py','isolate.py')
    v1=('box_v1.py','replay_v1.py','clock_v1.py','transport_v1.py','replay_deps.py')
    v3=('box_v2.py','box_v3.py','replay_v3.py','foreground_v3.py','lease_wave.py')
    check(set(stamp['code'])==set(lab+v1+v3+('SKILL.md',)),'unrecognized setup')
    for name,digest in stamp['code'].items():
        path=PROCEDURE if name=='SKILL.md' else LAB+('' if name in lab else 'ft25/')+name
        expected=M22 if name in lab else CHECKPOINT if name in v1 else revision
        check(sha(subprocess.check_output(['git','show',expected+':'+path]))==digest,
              'version drift '+name)
    return revision


def check_front(code):
    names=COMMON+PROGRAMS['live']+('isolate.py',)
    check(set(code)==set(names+('ft-lab',)) and code['ft-lab']==EXE,'front release')
    for name in names:
        data=subprocess.check_output(['git','show',M22+':'+LAB+name])
        check(sha(data)==code[name],'M22 revision '+name)


def offsets(event,stamp,wait,resume,first):
    t0,r,t1,t2=map(wait.get,('arrived','release','reenter','returned'))
    start,end=stamp['scheduled_at'],stamp['foreground_complete']
    check(all(type(t) is int for t in (t0,r,start,end,t1,t2)) and
          0<t0<r<=start<end<=t1<t2 and
          event==dict(arrived=t0,released=r,case=first,request=PUBLISHED[first][1]),
          'queue or ticket')
    accept(resume,sha(json.dumps(event,sort_keys=True,separators=(',',':')).encode()),t0,r,t1,True,True)
    check(decode(resume)['finished']==end,'different foreground completion')
    return dict(arrival_to_capacity_s=(r-t0)/1e9,foreground_queue_s=(start-t0)/1e9,
                foreground_with_verification_s=(end-start)/1e9,
                arrival_to_foreground_settled_s=(end-t0)/1e9,
                paired_wait_s=(t1-r)/1e9,paired_after_wait_s=(t2-t1)/1e9,
                arrival_to_paired_return_s=(t2-t0)/1e9)


def reconcile_wave(out,stamp,events,workers):
    name=out.name
    first=stamp['order'][0]
    wave=stamp['wave']
    front=out.with_name(name+'_front')
    check(front==front.resolve() and wave['front']==front.name and
          wave['pin']==pin(front/'pin') and wave['receipt']==pin(front/'receipts')
          and all(pin(out/f)==stamp[f] for f in ('released','resume','wait')),'receipt')
    timing=offsets(decode((out/'released').read_bytes()),wave,decode((out/'wait').read_bytes()),
                   (out/'resume').read_bytes(),first)
    arrived,ready,end=[one(find(events,k)) for k in
        ('foreground_arrival','foreground_ready','foreground_released')]
    before,after=find([e for e in events if e['case']==first],'arm')
    check(arrived['case']==ready['case']==end['case']==first and
          arrived['t']<=before['t']<ready['t']<end['t']<=after['t'] and
          (before['arm'],after['arm'])==('single','two') and
          not any(ready['t']<e['t']<end['t'] and e['event'] in ('start','send','arm','lease')
                  for e in events),'unexpected scheduling')
    early=[w for w in workers if w['started_s']<end['t']]
    check(len(early)==1 and early[0]['role']=='d1-2b' and early[0]['stopped_s']<=ready['t']
          and workers[1]['role']=='d1-2b' and workers[1]['arm']=='two','concurrent original worker')
    check(0<wave['charged_bytes']<4*1024**3,'foreground RAM')
    report=verify(front)
    check(report['complete'] and report['pin']['args']==[stamp['mode'],'grounded','0']
          and report['turns']==2,'wrong foreground')
    check_front(report['pin']['code'])
    return dict(timing=timing,charged_bytes=wave['charged_bytes'],front=report,pin=wave['pin'],receipt=wave['receipt'],
                release=stamp['released'],resume=stamp['resume'],wait=stamp['wait'])


def run(root,name):
    check(root.is_absolute() and root==root.resolve() and re.fullmatch('mix_[a-z0-9_]{1,30}',name),'store')
    out=root/'ft25'/name
    check(out.resolve()==out,'unsafe root')
    stamp=decode((out/'stamp').read_bytes())
    check(stamp['mode'] in ('serial','resident') and stamp['public']==SOURCES and
          stamp['pins']==PINS and stamp['exit']==0 and sorted(stamp['order'])==sorted(PUBLISHED) and
          all(pin(out/f)==stamp[f] for f in ('meter','finish','timeline')),'invalid run')
    revision=bound_revision(stamp)
    check(stamp['procedure_file']==stamp['code']['SKILL.md']==SKILL
          and stamp['procedure']==pin(out/'procedure'),'Skill mount')
    proof=decode((out/'procedure').read_bytes())
    check(proof['delivery']=='host-inline-v1' and proof['source']==SKILL and
          hex_digest(proof['block_sha256']) and type(proof['bytes']) is int and proof['bytes']>0,'Skill delivery')
    procedure={k:proof[k] for k in ('source','delivery','block_sha256','bytes')}
    check(procedure['block_sha256']=='0eba55db567fc57fe179c439eaaa1b300b156d0800e9519e143b7ab6f23bb945'
          and procedure['bytes']==1797,'different procedure block')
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
    result=dict(version='ft25-mixed-3',name=name,mode=stamp['mode'],order=stamp['order'],
                checkout=stamp['checkout'],recipe=revision,observer=CHECKPOINT,
                cloud2=BASE,transport=FILE,public=SOURCES,pins=PINS,server=SERVER,
                procedure=procedure,stamp=pin(out/'stamp'),timeline=stamp['timeline'],
                code=stamp['code'],overall_seconds=BUDGET,
                after_server_pin_to_ready_s=one(find(events,'verified'))['t'],pressure=limits,
                meter=meter,workers=lifecycle(events),cases=cases)
    result['wave']=reconcile_wave(out,stamp,events,result['workers'])
    front=result['wave']['front']['pin']['meter']
    result['resources']=dict(launch_to_exit_s=stamp['wall_s'],
        sum_sampled_tree_maxima_kib=front['sampled_tree_kib']+meter['sampled_tree_kib'],
        namespace_cpu_seconds=round(front['cpu_s']+meter['cpu_s'],6))
    return result


if __name__=='__main__':
    print(encode(run(Path(sys.argv[1]),sys.argv[2])))
