"""V4 only. M27 receipt checks with the fixed whole-tree mask from Rust and the host."""
from readback_v1 import check,decode,hex_digest,one,find,pin,ONE,POST
from score import dist


def audit(events,result,mask):
    mode=result['mode']
    check(mode in ('reference','pinned') and len(events)>1,'missing adapter events')
    head=events[0]
    check(head['op']=='hello' and head['result']['release']=='0.2.0' and head['result']['plan']==mode
          and head['executable']==result['code']['ft25-runtime']
          and all(e['seq']==i and 0<=e['elapsed_ns']<2_000_000_000 for i,e in enumerate(events,1)),
          'adapter provenance')
    digest=head['executable']
    check(hex_digest(digest) and head['result']['parent']==result['workers'][0]['parent'] and
          head['result']['pid']!=head['result']['parent'],'separate child')
    active=None
    scopes=set()
    by={}
    for e in events[1:]:
        op=e['op']
        key=(e['case'],e['arm'])
        reply=e['result']
        if op=='bind':
            check(active is None and key not in by and hex_digest(reply['authority'])
                  and reply['authority'] not in scopes,'rebound')
            scopes.add(reply['authority'])
            active=key,reply['authority']
            by[key]=[]
        check(active is not None and active==(key,reply.get('authority',reply.get('revoked'))),
              'scope changed')
        by[key].append(e)
        if op=='revoke':
            active=None
    check(active is None and list(by)==[(case,arm) for case in result['order'] for arm in ('single','two')],
          'orphan or missing arm')
    trace=[]
    for (case,arm),events_for_arm in by.items():
        exchanges=[p for p in result['cases'][case][arm]['posts'] if p['path'] in (ONE,POST)]
        calls=[] if arm=='single' else result['cases'][case][arm]['review']['tools']
        expected_worker=None
        current=None
        completed=tools=0
        time_limit=None
        names=[]
        for e in events_for_arm:
            op=e['op']
            reply=e['result']
            if op=='open':
                check(not time_limit and completed==0 and current is None,'rebased')
                time_limit=reply['end']
            elif op=='place':
                p=reply['placement']
                w=one(w for w in result['workers'] if (w['case'],w['arm'],w['role'])==(case,arm,p['role']))
                check(mode=='reference' and mask in ([0,1,2,3],[0,1,2,4]),'v4 CPU set')
                check(w['settings']['--threads']=='4' and p['mask']==mask and p['threads']==4,
                      'changed placement')
                names.append(dict(role=p['role'],mask=mask,charged_mib=p['charged_mib'],pid=w['pid']))
            elif op=='send':
                check(current is None and time_limit and e['at_ns']<reply['limit']<=time_limit,'dispatch clock')
                p=exchanges[completed]
                expected_worker=dict(role=p['role'],pid=p['pid'],port=p['port'],birth=p['born_ticks'])
                check(reply['worker']==expected_worker and p['sha256']==reply['sha256']
                      and hex_digest(reply['params']),'different native transport')
                if p['path']==ONE:
                    check(e['turn']=='first' and reply['limit']<=time_limit-1620*10**9,'first')
                elif completed==2:
                    check(e['turn']=='blind' and reply['limit']-e['at_ns']<=360*10**9,'blind')
                else:
                    check(e['turn'] in (('evidence',) if p['has_tools'] else ('final','early')),'tool boundary')
                current=reply
            elif op=='finish':
                check(current and reply['worker']==expected_worker and current['sha256']==reply['sha256']
                      and reply['params']==current['params'] and e['at_ns']<current['limit']
                      and reply['response_sha256']==exchanges[completed]['response']['sha256']
                      and reply['response_bytes']==exchanges[completed]['response']['size'],'native return')
                completed+=1
                current=None
            elif op=='tool':
                r=e['receipt']
                check(current is None and all(r[k]==calls[tools][k] for k in
                      ('name','call_id_sha256','result_sha256')),'delivery mismatch')
                tools+=1
            elif op=='revoke':
                check(current is None and completed==reply['responses']==len(exchanges)
                      and tools==len(calls) and reply['delivered']==sum('turn' in v for v in calls),'lost action')
            else:
                check(op=='bind','unexpected action')
        trace.append(dict(case=case,arm=arm,responses=completed,calls=tools,placements=names))
    check(sum(len(v['placements']) for v in trace)==len(result['workers']),'unmanaged workers')
    return dict(pid=head['result']['pid'],parent=head['result']['parent'],mode=mode,executable=digest,
        actions=len(events),bindings=len(scopes),arms=trace,
        control_elapsed_ms=round(sum(e['elapsed_ns'] for e in events)/1e6,3),
        per_action_ms=dist(e['elapsed_ns']/1e6 for e in events))


def verify(out,stamp,result,mask):
    file=out/'rust_trace'
    check(file.is_file() and pin(file)==stamp['rust_trace'],'wrong control trace')
    events=[decode(raw) for raw in file.read_bytes().splitlines()]
    return dict(trace_sha256=stamp['rust_trace'],**audit(events,result,mask))
