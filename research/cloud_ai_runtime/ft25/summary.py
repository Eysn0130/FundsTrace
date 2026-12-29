"""Add full investigation status to the immutable v1 observer's per-transport receipts."""
from pathlib import Path
import re
import subprocess
import sys

from box_v2 import PROCEDURE,SKILL
from readback_v1 import (CHECKPOINT,BASE,BUDGET,FILE,PINS,PUBLISHED,SERVER,SOURCES,POST,baseline,
    check,compare,decode,encode,find,hex_digest,lifecycle,load,number_fields,one,pin,safe_label,sha)


def qualify(entry,arm,archive):
    review=entry['two']['review']
    counts=arm.get('counts',{})
    visible={k:v for k,v in counts.items() if k.startswith('review_')}
    check(all(re.fullmatch('[a-z0-9_]{1,64}',k) and type(v) is int and 0<=v<100000
              for k,v in visible.items()),'unexpected counts')
    terminal=review['terminal_match']
    consumed=review['disclosed_after_blind'] and len(review['host'])==2
    current=counts.get('review_terminal_matched')==1
    valid=bool(terminal and current and consumed and
               not counts.get('review_stage_procedure_mismatch') and
               review['blind_delivered'] and review['gate_unchanged'] and review['eligible'] and
               review['attempted_tool_reads']==review['forwarded_tool_reads'])
    eligible=all(leg['archive_bytes_equal'] for f in ('single','two')
                 for leg in entry[f]['native'].values())
    check(not arm.get('program_gate',{}).get('passed') and not arm.get('proof',{}).get('assessed'),
          'formal adoption or assessed proof')
    if counts.get('review_stage_procedure_mismatch'):
        state='procedure_mismatch'
    elif valid:
        state='investigation_terminal_matched'
    elif not consumed and terminal:
        state='blind_only'
    else:
        state='incomplete'
    chats=[x for x in entry['two']['posts'] if x['path']==POST]
    anchor=archive['two']
    matching=0
    for post in entry['two']['posts']:
        if not post['archive_post_equal']:
            break
        matching+=1
    for i,row in enumerate(review['tools']):
        expected=anchor['review']['deliveries']
        for key in ('name','arguments_sha256','result_sha256','call_id_sha256'):
            row['archive_'+key+'_equal']=bool(i<len(expected) and key in row and row[key]==expected[i][key])
    stages=[e['response']['timings'] for e in chats if 'timings' in e['response']]
    fields=('prompt_ms','predicted_ms','prompt_n','cache_n','predicted_n')
    timing_totals={k:round(sum(t[k] for t in stages),6) for k in fields
                   if stages and all(k in t for t in stages)}
    evidence=dict(status=state,all_first_bytes_equal=eligible,
        product_review_counters=visible,gate_passed=False,score=None,
        matched_send_prefix=matching,archive_posts=len(anchor['posts']),
        complete_investigation=valid,tool_exposure_after_blind=consumed,chat_turns=len(chats),
        chats_with_server_timings=len(stages),observed_chat_totals=timing_totals)
    if chats and chats[-1]['schema'] and consumed:
        end=chats[-1]
        evidence['last_constrained']=dict(remaining_s=end['overall_left_s'],
            **number_fields(end['response'],'first_chunk_s first_text_s after_s done'),
            timings=end['response'].get('timings'),usage=end['response'].get('usage'))
    return evidence


def bound_revision(stamp):
    legacy=stamp['mode']=='native'
    expected=CHECKPOINT if legacy else stamp['checkout']
    check(re.fullmatch('[0-9a-f]{40}',expected),'recipe')
    files=('meter.py','worker.py','stage.py','replay_v1.py','clock_v1.py','box_v1.py',
           'transport_v1.py','replay_deps.py')
    adapter=stamp['mode'] in ('reference','pinned')
    names=files+(() if legacy else ('box_v2.py','replay_v2.py','SKILL.md'))
    if adapter:
        names+=('bridge_v2.py','ft25-runtime')
    check(set(stamp['code'])==set(names),'wrong file set')
    for name in names:
        if name=='ft25-runtime':
            check(hex_digest(stamp['code'][name]),'unbound runtime')
            continue
        version=CHECKPOINT if name in files else expected
        path='research/cloud_ai_runtime/'+('ft25/' if name not in files[:3] else '')+name
        origin=PROCEDURE if name=='SKILL.md' else path
        raw=subprocess.check_output(['git','show',version+':'+origin])
        check(sha(raw)==stamp['code'][name],'wrong code '+name)
    return expected


def run(root,name):
    check(root.is_absolute() and root==root.resolve() and re.fullmatch('[a-z][a-z0-9_]{0,36}',name),'store')
    out=root/'ft25'/name
    check(out.resolve()==out,'unsafe root')
    stamp=decode((out/'stamp').read_bytes())
    check(stamp['mode'] in ('native','registered','reference','pinned') and stamp['public']==SOURCES and
          stamp['pins']==PINS and stamp['exit']==0 and sorted(stamp['order'])==sorted(PUBLISHED) and
          all(pin(out/f)==stamp[f] for f in ('meter','finish','timeline')),'invalid run')
    revision=bound_revision(stamp)
    procedure=None
    if stamp['mode']!='native':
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
    result=dict(version='ft25-replay-2',name=name,mode=stamp['mode'],order=stamp['order'],
                checkout=stamp['checkout'],recipe=revision,observer=CHECKPOINT,
                cloud2=BASE,transport=FILE,public=SOURCES,pins=PINS,server=SERVER,
                procedure=procedure,stamp=pin(out/'stamp'),timeline=stamp['timeline'],
                code=stamp['code'],overall_seconds=BUDGET,
                after_server_pin_to_ready_s=one(find(events,'verified'))['t'],pressure=limits,
                meter=meter,workers=lifecycle(events),cases=cases)
    if stamp['mode'] in ('reference','pinned'):
        from proof_v2 import verify
        result['adapter']=verify(out,stamp,result)
    return result


if __name__=='__main__':
    print(encode(run(Path(sys.argv[1]),sys.argv[2])))
