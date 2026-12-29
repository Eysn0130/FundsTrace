"""Only safe measurements and equality checks from the two public development reproductions."""
from pathlib import Path
import re
import subprocess
import sys

from transport_v1 import BASE,BUDGET,FILE,FIRST,PUBLISHED,SERVER,baseline,check,choice,decode,encode,hex_digest,load,sha
from replay_deps import PINS

Q='qwen35-9b'
POST='/v1/chat/completions'
ONE='/v1/systemone'
CHECKPOINT='781abcdfc90e3e31bb61e00fec85da95fe5459b1'
SOURCES='4d3da38189d148adbd3116b06d157ec95fa8130eba650b89a0796828b7074c51'
SAFE=re.compile(r'^[A-Za-z0-9_.-]{1,80}$')


def pin(file):
    return sha(file.read_bytes())


def one(seq):
    row,=seq
    return row


def find(events,key):
    return [r for r in events if r['event']==key]


def span(a,b):
    return round(b['t']-a['t'],6)


def safe_label(x):
    check(x is None or type(x) is str and SAFE.fullmatch(x),'unsafe label')
    return x


def take(row,keys):
    return {k:row[k] for k in keys.split() if k in row}


def number_fields(row,keys):
    data=take(row,keys)
    check(all(type(v) in (int,float,bool) for v in data.values()),'non-numeric measurement')
    return data


def seals(stamp,revision):
    names=('meter.py','worker.py','stage.py','replay_v1.py','clock_v1.py','box_v1.py',
           'transport_v1.py','replay_deps.py')
    check(set(stamp['code'])==set(names),'native harness set')
    for name in names:
        path='research/cloud_ai_runtime/'+('ft25/' if name not in names[:3] else '')+name
        data=subprocess.check_output(['git','show',revision+':'+path])
        check(sha(data)==stamp['code'][name],'changed baseline code '+name)


def worker(r):
    return number_fields(r,'pid parent born_ticks port')


def lifecycle(events):
    launches=[]
    active={}
    for row in events:
        event=row['event']
        if event=='start':
            check(row['role'] not in active,'duplicate resident')
            active[row['role']]=row
        if event=='ready':
            role=row['role']
            check(role in (*FIRST,Q) and row['build'].startswith('b12548-') and
                  row['build'].startswith('b12548-f8caa5ea3'),'build')
            conf=row['settings']
            check(conf['--parallel']=='1' and conf['--gpu-layers']=='0'
                  and conf['--threads']=='4' and conf['--ctx-checkpoints']=='32'
                  and int(conf['--ctx-size'])==(32768 if role==Q else 8192)
                  and (role!=Q or conf['--threads-batch']=='4'),'runtime settings')
            started=active[role]
            check(started['event']=='start','duplicate readiness')
            receipt=dict(role=role,case=safe_label(row['case']),arm=safe_label(row['arm']),
                started_s=started['t'],ready_s=row['t'],load_s=span(started,row),
                build=safe_label(row['build']),settings=conf,**worker(row))
            launches.append(receipt)
            active[role]=receipt
        if event=='stop':
            old=active.pop(row['role'])
            check(row['pid']==old['pid'] and type(row['exit']) is int,'left process')
            old.update(stopped_s=row['t'],exit=row['exit'])
        if event=='send':
            check(worker(row)==worker(active[row['role']]),'different worker')
    check(not active and len({(l['pid'],l['born_ticks']) for l in launches})==len(launches),
          'lifecycle')
    return launches


def stage(row):
    out=number_fields(row,'after_s size buffered chunk_bytes first_chunk_s last_chunk_s '
                           'first_reasoning_s first_text_s first_tool_s last_delta_s done returned_tokens')
    out.update({f:row[f] for f in ('sha256','chunk_digest') if row.get(f) and hex_digest(row[f])})
    out['error']=safe_label(row['error'])
    out['finish']=safe_label(row.get('finish'))
    out['delta_events']=number_fields(row['deltas'],'reasoning text tool')
    if 'usage' in row:
        out['usage']=number_fields(row['usage'],'input_tokens output_tokens prompt_tokens completion_tokens total_tokens cached_tokens')
    if 'timings' in row:
        out['timings']=number_fields(row['timings'],'cache_n prompt_n prompt_ms prompt_per_second predicted_n predicted_ms predicted_per_second predicted_per_token_ms')
    return out


def traffic(events,item,prior):
    sends=find(events,'send')
    received=find(events,'response')
    headers=find(events,'headers')
    wire=item['posts']
    start=one(find(events,'decision'))['offset']
    check(len(sends)==len(wire)==len(received),'incomplete traffic')
    result=[]
    for no,(evt,w) in enumerate(zip(sends,wire,strict=True)):
        i=evt['seq']
        path=w['path']
        check(path in (ONE,POST,'/tokenize') and path==evt['path'] and
              evt['size']==w['bytes'] and evt['sha256']==w['sha256'] and hex_digest(w['sha256'])
              and abs((evt['t']-start)-w['sent_s'])<1,'wire mismatch')
        old=prior['posts'][no] if no<len(prior['posts']) else {}
        r=one([e for e in received if e['seq']==i])
        h=[e for e in headers if e['seq']==i]
        check(len(h)==1 or not h and r['error'],'missing header')
        record=dict(path=path,role=evt['role'],**worker(evt),**number_fields(w,'sent_s bytes'),
            sha256=w['sha256'],archive_post_equal=old.get('sha256')==w['sha256'],
            **number_fields(evt,'seq overall_left_s stage_left_s cache_prompt has_tools schema messages stream max_tokens reasoning_budget_tokens'),
            headers=number_fields(h[0],'status chunked after_s') if h else None,response=stage(r))
        check(0<record['overall_left_s']<=BUDGET and record['stage_left_s']<=record['overall_left_s'],
              'invalid send deadline')
        if path==POST:
            record['cli']=number_fields(evt['cli'],'pid parent born_ticks')
            check(record['role']==Q and evt['stream'] and (evt['has_tools'] or not evt['cache_prompt']),
                  'withdrawn tool or blind prefix')
            data=record['response']
            if not r['error']:
                check(data.get('done') and data['chunk_digest']==data['sha256'] and
                      data['size']==data['chunk_bytes'],'incomplete stream')
            usage=data.get('usage',{})
            times=data.get('timings',{})
            if all(k in times for k in ('prompt_n','cache_n','predicted_n')) and 'prompt_tokens' in usage:
                check(usage['prompt_tokens']==times['prompt_n']+times['cache_n'] and
                      usage.get('completion_tokens')==times['predicted_n'],'token accounting')
            if not evt['cache_prompt']:
                check(usage.get('cached_tokens',0)==times.get('cache_n',0)==0,'out-of-scope cache')
        elif path==ONE:
            check(evt['role'] in FIRST and w['sha256']==item['request_sha256'],'different first input')
        else:
            check(evt['role']==Q,'tokenizer')
        result.append(record)
    return result


def native(data,arm,posts,prior):
    roles=FIRST if arm=='two' else FIRST[:1]
    one_posts=[r for r in posts if r['path']==ONE]
    check(set(roles)==set(data[arm]['first']) and len(roles)==len(one_posts)
          and len({v['port'] for v in one_posts})==len(roles),'pair independence')
    values={}
    for role in roles:
        r=data[arm]['first'][role]
        w=one(post for post in one_posts if post['role']==role)
        response=w['response']
        got=choice(role,data['request_json'],r['response_json'])
        check(response['sha256']==r['response_sha256']==sha(r['response_json'].encode()) and
              r['request_sha256']==data['request_sha256'] and r['request_bytes']==data['request_bytes']
              and r['choice']==got['choice'] and r['confidence']==got['confidence']
              and r['input_tokens']==response['usage']['input_tokens']
              and r['output_tokens']==response['usage']['output_tokens']==0,'native fields')
        values[role]=dict(input_tokens=r['input_tokens'],output_tokens=0,sha256=response['sha256'],
            archive_bytes_equal=r['response_json']==prior['first'][role]['response_json'],
            archive_choice_and_confidence_equal=all(r[k]==prior['first'][role][k] for k in ('choice','confidence')))
    return values


def reconcile(record,events,prior,posts):
    raw=record['review']
    archived=prior['review']
    stage_name=safe_label(raw['stage'])
    chats=[p for p in posts if p['path']==POST]
    calls=find(events,'tool_start')
    outcomes=find(events,'tool_end')
    check(len(calls)==len(outcomes),'unfinished tool call')
    delivered=raw.get('deliveries',[])
    tools=[]
    for i,(a,b) in enumerate(zip(calls,outcomes,strict=True)):
        name=safe_label(a['name'])
        check(b['name']==name and name in raw['offered'],'unauthorized tool')
        rec=dict(name=name,start_s=a['t'],end_s=b['t'],wall_s=span(a,b),
                 **number_fields(b,'seconds result_chars sequence'))
        if i<len(delivered):
            d=delivered[i]
            check(set(d)=={'name','turn','arguments_sha256','result_sha256','call_id_sha256'}
                  and all(hex_digest(d[f]) for f in d if f.endswith('_sha256'))
                  and d['name']==name and b.get('result_sha256')==d['result_sha256']
                  and b.get('call_id_sha256')==d['call_id_sha256'] and 2<d['turn']<=len(chats),
                  'missing tool delivery')
            send=chats[d['turn']-1]
            at=one(s for s in find(events,'send') if s['seq']==send['seq'])
            check(at['t']>b['t'],'delivery order')
            original=archived['deliveries'][i] if i<len(archived['deliveries']) else {}
            rec.update(d,delivery_sent_s=send['sent_s'],result_to_send_s=span(b,at),
                archive_name_result_args_equal=all(d[k]==original.get(k) for k in
                    ('name','result_sha256','arguments_sha256')),
                archive_call_id_equal=d['call_id_sha256']==original.get('call_id_sha256'))
        tools.append(rec)
    check(len(tools)>=len(delivered) and len(chats)==raw['turns'],'missing calls')
    runs=find(events,'cli_start')
    ends=find(events,'cli_end')
    check(len(runs)==len(ends)==raw['host_invocations']==len(raw['host'])<=2,'host calls')
    host=[]
    for i,(start,end,e) in enumerate(zip(runs,ends,raw['host'],strict=True)):
        check(e['payload']==start['payload'] and hex_digest(e['payload'])
              and 0<e['sdk_and_http_ms']<=1000*(BUDGET if i else 360),'host budget')
        line=dict(payload=e['payload'],start_s=start['t'],end_s=end['t'],wall_s=span(start,end),
            archive_payload_equal=e['payload']==archived['host'][i]['payload'],
            **number_fields(e,'bytes sdk_and_http_ms timeout exit'))
        if 'stdout' in e:
            check(hex_digest(e['stdout']),'host receipt')
            line['stdout']=e['stdout']
        host.append(line)
    if chats:
        check(raw['blind_delivered'] and not chats[0]['has_tools'] and chats[0]['schema'],'unblinded first')
    if len(chats)>1:
        check(raw['disclosed_after_blind'] and host[0].get('exit')==0 and len(host)==2,'early disclosure')
    serialize=[dict(t=e['t'],event=safe_label(e['event']),error=safe_label(e.get('error')))
               for e in events if e['event'] in ('serialize','serialize_end','shutdown')]
    terminal=raw['terminal_match']
    check(terminal==(stage_name=='terminal_matched') and not (record.get('review_gate') or {}).get('passed'),
          'unauthorized terminal or model adoption')
    result=dict(stage=stage_name,host=host,events=serialize,tools=tools,terminal_match=terminal,
        gate_unchanged=record['first_gate']==prior['first_gate'],first_reason=safe_label(record['first_gate']['reason']),
        review_reason=safe_label((record.get('review_gate') or {}).get('reason')),
        eligible=record['review_eligible'],blind_proposal_equal=raw.get('blind')==archived.get('blind'),
        archive_delivery_history_equal=delivered==archived['deliveries'],
        **number_fields(raw,'blind_delivered disclosed_after_blind attempted_tool_reads forwarded_tool_reads turns'))
    if terminal:
        done=raw['terminal']
        check(hex_digest(done['final_model_response_sha256']) and
              (done.get('verdict_sha256') is None or hex_digest(done['verdict_sha256']))
              and all(hex_digest(x) for x in done['model_request_sha256']),'terminal binding')
        result['terminal']=take(done,'gateway_close model_request_sha256 final_model_response_sha256 verdict_sha256')
    return result


def compare(events,record,archived):
    for field in ('sources','request_bytes','request_sha256','request_json','threshold','options',
                  'presentation','abstain','targets'):
        check(record[field]==archived[field],'material mismatch '+field)
    ending=one(find(events,'readback_end'))
    both=dict(source=record['sources'],presentation=record['presentation'],
              request_bytes=record['request_bytes'],request_sha256=record['request_sha256'],
              total_s=span(one(find(events,'prepare')),ending),
              prep_s=span(one(find(events,'prepare')),find(events,'arm')[0]),
              post_lease_readback_s=span(find(events,'arm_end')[-1],ending),adoptions=0,score=None)
    for arm in ('single','two'):
        item=record[arm]
        previous=archived[arm]
        ev=[e for e in events if e['arm']==arm]
        posts=traffic(ev,item,previous)
        data=dict(lease_setup_s=item['lease_setup_s'],elapsed_s=item['elapsed_s'],
             full_s=span(one(find(ev,'arm')),one(find(ev,'arm_end'))),
             lease_wait_ns=sum(row['wait_ns'] for row in find(ev,'lease_wait')),
             native=native(record,arm,posts,previous),posts=posts,
             archive_posts_equal=[(v['path'],v['sha256']) for v in previous['posts']]==[
                                  (v['path'],v['sha256']) for v in posts])
        if arm=='two':
            data['review']=reconcile(item,ev,previous,posts)
        both[arm]=data
    return both


def report(root,name):
    check(root==root.resolve() and root.is_absolute() and re.fullmatch('[a-z][a-z0-9_]{0,36}',name),'path')
    out=root/'ft25'/name
    check(out==out.resolve() and (out/'stamp').is_file(),'unfinished capture')
    stamp=decode((out/'stamp').read_bytes())
    seals(stamp,CHECKPOINT)
    check(stamp['mode']=='native' and stamp['public']==SOURCES and stamp['pins']==PINS
          and stamp['exit']==0 and sorted(stamp['order'])==sorted(PUBLISHED)
          and all(pin(out/f)==stamp[f] for f in ('meter','finish','timeline')),'invalid capture')
    events=[decode(line) for line in (out/'timeline').read_bytes().splitlines()]
    check(all(a['t']<=b['t'] for a,b in zip(events,events[1:])) and events[-1]['event']=='closed',
          'nonmonotonic or missing exit')
    folder=decode((out/'finish').read_bytes())['application']
    check(re.fullmatch('isolated-[a-z0-9_]{8}',folder),'application ID')
    app=out/'runs'/folder
    check(app==app.resolve() and list((out/'runs').iterdir())==[app],'store boundary')
    archived=load(root/'ft25/v1/transport.json')
    baseline(archived)
    results={}
    for key in stamp['order']:
        record=decode((app/('native-'+key+'.json')).read_bytes())
        receipt=decode((app/('single-'+key+'.json')).read_bytes())
        check(receipt['single']==record['single'] and
              all(record[k]==v for k,v in receipt['packet'].items()),'mismatched fresh arm')
        results[key]=compare([e for e in events if e['case']==key],record,archived[key])
    limits=number_fields(stamp['memory_events'],'low high max oom oom_kill oom_group_kill')
    meter=number_fields(decode((out/'meter').read_bytes()),
        'arm_wall_ms exit samples sampled_tree_kib sampled_anon_kib sampled_servers_kib child_max_kib '
        'cpu_s major_faults immediate_survivors survivors')
    check(meter['survivors']==meter['exit']==limits['oom']==limits['oom_kill']==0,
          'interruption or cleanup')
    check(re.fullmatch('[0-9a-f]{40}',stamp['checkout']),'checkout')
    return dict(version='ft25-native-v1',name=name,order=stamp['order'],checkout=stamp['checkout'],
        baseline=CHECKPOINT,cloud2=BASE,transport=FILE,public=SOURCES,pins=PINS,server=SERVER,
        stamp=pin(out/'stamp'),timeline=stamp['timeline'],code=stamp['code'],overall_seconds=BUDGET,
        verification_s=one(find(events,'verified'))['t'],pressure=limits,meter=meter,workers=lifecycle(events),
        cases=results)


if __name__=='__main__':
    print(encode(report(Path(sys.argv[1]),sys.argv[2])))
