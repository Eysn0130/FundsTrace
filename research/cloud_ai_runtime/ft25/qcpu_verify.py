"""Independent public V10 arithmetic and identity checks. No raw wire or oracle access."""
from fractions import Fraction
from pathlib import Path
import sys

import qcpu_plan as plan
import qcpu_box as box
from qcpu_plan import check, pin, digest, encode
from lane_panel import select, METER
from recovery_public import match
from vector_public import digest as fingerprint
from worker import FIRST, decode

FIRST_KEYS=('request','response','probabilities','choice','confidence','input_tokens','output_tokens')
CALL_KEYS=('comparison','prompt','prompt_n','predicted_n','catalog_withdrawn')
STAGES=('blind','investigation')
TURNS=('blind','evidence','final')


def native(row):
    return [leg for name in STAGES for leg in row[name]['native']]


def same(a,b):
    if a.get('completed') is False or b.get('completed') is False:
        return None
    x,y=a['first'],b['first']
    judged={role:all(x['role_events'][role][k]==y['role_events'][role][k]
                    for k in FIRST_KEYS) for role in FIRST}
    pairs=list(zip(native(a),native(b),strict=True))
    fields={k:[s[k]==t[k] for s,t in pairs] for k in (*CALL_KEYS,'native','request','response')}
    return dict(judges=judged,route=x['disposition']==y['disposition'],**fields,
                answers=[a[name]['answer']==b[name]['answer'] for name in STAGES],
                facts=[u['facts'] for u in a['investigation']['tools']]==
                      [u['facts'] for u in b['investigation']['tools']],
                outcomes=all(a[k]==b[k] for k in ('blind_consistent','final_consistent','decision_status')))


def compatible(result):
    return bool(result and all(result['judges'].values()) and result['route']
                and all(result['answers']) and result['facts'] and result['outcomes']
                and all(all(result[k]) for k in CALL_KEYS))


def consistent(row):
    return row['completed'] and row['blind_consistent'] and row['final_consistent']


def numbers(row,names):
    check(all(v>0 for v in select(row,names).values()),'missing cost')


def measure(row):
    meter=row['meter']
    select(meter,METER)
    match([meter['exit'],meter['survivors'],row['pressure']['oom'],row['pressure']['oom_kill']],[0]*4)
    numbers(meter,('samples','sampled_tree_kib','sampled_anon_kib','arm_wall_ms','cpu_s'))
    check(row['collection_ms']>=meter['arm_wall_ms'] and meter['arm_wall_ms']+.001>=row['host_ms']>0,
          'wall time')
    if not row['completed']:
        match(row['decision_status'],None)
        check(row['reason'] and len(row['partial'])<=3
              and [p['turn'] for p in row['partial']]==list(TURNS[:len(row['partial'])]),'partial')
        return
    match(row['decision_status'],'unresolved')
    match(row['resource_checks'],13)
    check(type(row['blind_consistent']) is type(row['final_consistent']) is bool
          and type(row['confidence']) in (int,float) and 0<=row['confidence']<=1
          and 0<row['elapsed_ms']<=row['host_ms']<1800000 and row['serial_ms']<180000
          and row['loading_ms']<120000 and row['remaining_ms']==round(1800000-row['elapsed_ms'],6)
          and row['peak_charged_mib']<=14336 and row['min_envelope_margin_mib']>=0,'timing')
    expected=plan.identity(row['profile'])
    match({k:row['worker'][k] for k in expected},expected)
    check(('archive' in row['worker']) != ('source' in row['worker']),'identity')
    numbers(row['worker'],('load_ms','verify_ms','peak_kib'))
    check(row['worker']['load_ms']+row['worker']['verify_ms']<=row['loading_ms']+.001,'launch')
    a=row['first']
    match([a['controllers_released'],a['disposition'],a['carried']],[True,'disagree','disagree'])
    check(a['overlap_ms']==0 and a['supervisor']['queue_ms']<=a['supervisor']['elapsed_ms']<=row['serial_ms'],
          'serial')
    prior=plan.old('ft25_development_chain')['arms'][1]['first']
    for role in FIRST:
        leg=a['role_events'][role]
        worker=leg['worker']
        match({k:v for k,v in worker.items() if k not in ('load_ms','verify_ms','peak_kib')},
              {k:v for k,v in prior['role_events'][role]['worker'].items()
               if k not in ('load_ms','verify_ms','peak_kib')})
        match([leg['request'],leg['output_tokens']],[plan.PACKET,0])
        check(type(leg['confidence']) in (float,int) and 0<=leg['confidence']<=1 and
              type(leg['input_tokens']) is int and 0<leg['input_tokens']<=8192, 'judge')
        for k in ('response','probabilities','choice'):
            fingerprint(leg[k])
    for i,name in enumerate(STAGES):
        stage=row[name]
        match([len(stage['tools']),len(stage['native'])],[i,i+1])
        check(0<stage['first_upstream_ms']<=stage['ms']<=stage['total_ms']<360000
              and abs(stage['total_ms']+stage['remaining_ms']-360000)<.001,'review')
        check(stage['answer']==stage['native'][-1]['terminal'],'return')
        cost=stage['setup_exchanges_ms']+sum(e['http_exchange_ms'] for e in stage['native'])
        cost+=sum(e['exchange_ms'] for e in stage['tools'])
        check(abs(cost+stage['cli_outside_exchanges_ms']-stage['ms'])<.001,'exchanges')
    tool=row['investigation']['tools'][0]
    fingerprint(tool['facts'])
    check(0<=tool['tool_ms']<=tool['exchange_ms'] and
          tool['call']==row['investigation']['native'][0]['terminal'],'tool')
    spent=row['preparation_ms']+row['serial_ms']+row['controller_ms']+row['loading_ms']
    spent+=sum(row[s]['total_ms'] for s in STAGES)+row['readback_ms']
    check(0<spent<=row['elapsed_ms']+.001 and row['elapsed_ms']+row['cleanup_ms']<=row['host_ms']+.001,
          'episode')
    for turn,event in zip(TURNS,native(row),strict=True):
        match([event['turn'],event['catalog_withdrawn'],event['cached_tokens']],[turn,turn=='final',0])
        for key in ('request','response','comparison','prompt','native','terminal','ticket_commitment'):
            fingerprint(event[key])
        b=event['budget']
        match([b['window'],b['reserved'],b['rendered']],[16384,256,event['prompt_n']])
        if row['profile']!='ik' or event['cache_n'] is not None:
            match(event['cache_n'],0)
        numbers(event,('prompt_ms','predicted_ms','prompt_n','predicted_n','bytes','ms','stream_bytes'))
        check(event['prompt_n']+256<=16384 and event['predicted_n']<=256
              and 0<event['remaining_ms']<event['limit_ms']<=(180000 if turn=='final' else 240000)
              and event['decode_per_s']==round(event['predicted_n']*1000/event['predicted_ms'],5)
              and event['preflight_ms']+event['ms']<=event['http_exchange_ms']
              and event['preflight_ms']+event['ms']+event['release_ms']<=
                  event['limit_ms']-event['remaining_ms']+.001,'phase time')
        match(event['first_content_ms'],event['first_ms'].get('content'))


def costs(rows):
    check(len(rows)==2,'orders')
    done=[x for x in rows if x['completed']]
    n=sum(consistent(r) for r in rows)
    wall=sum(x['meter']['arm_wall_ms'] for x in rows)
    total=sum(x['collection_ms'] for x in rows)
    cpu=sum(x['meter']['cpu_s'] for x in rows)
    return dict(offered=2,complete=len(done),failures=2-len(done),unresolved=len(done),
                source_consistent=n,wall_ms=round(wall,6),collection_ms=round(total,6),
                consistent_per_min=round(n*60000/wall,6),
                cpu_s=round(cpu,6),cpu_s_per_consistent=round(cpu/n,6) if n else None,
                peak_tree_kib=max(x['meter']['sampled_tree_kib'] for x in rows),
                peak_anon_kib=max(x['meter']['sampled_anon_kib'] for x in rows),
                max_events=sum(x['pressure']['max'] for x in rows),
                observed_adoptions=0,measured_financial_write=None,seconds_per_settlement=None)


def comparison(rows,original):
    matched=[same(x,y) for x,y in zip(rows,original,strict=True)]
    trials=all(x['completed'] for x in rows+original)
    exact=all(compatible(c) for c in matched) and all(consistent(x) for x in rows+original)
    def difference(x,y,key):
        return round(x['meter'][key]-y['meter'][key],6)
    changes={key:[difference(x,y,key) for x,y in zip(rows,original,strict=True)]
             for key in ('arm_wall_ms','cpu_s','sampled_tree_kib','sampled_anon_kib')}
    qualified=trials and exact and all(r['meter']['immediate_survivors']==0 for r in rows+original)
    return dict(orders=matched,delta=changes,matched=qualified,
                faster=qualified and max(changes['arm_wall_ms'])<0,
                lower_peak=qualified and max(changes['sampled_tree_kib'])<0)


def select_leads(groups, changes):
    chosen={}
    for metric,name in (('arm_wall_ms','latency_lead'),('sampled_tree_kib','memory_lead')):
        choices=[]
        for rank,k in enumerate(plan.PARAMS):
            if k=='stock' or not changes[k][name]:
                continue
            arms,original=groups[k],groups['stock']
            check(len(arms)==len(original)==2,'visits')
            direct=comparison(arms,original)
            if not direct['matched']:
                continue
            ratios=[Fraction(str(x['meter'][metric]))/Fraction(str(y['meter'][metric]))
                    for x,y in zip(arms,original,strict=True)]
            if max(ratios)<1:
                choices.append((max(ratios),rank,k))
        chosen[metric]=min(choices)[2] if choices else None
    return dict(metrics=chosen,profiles=list(dict.fromkeys(v for v in chosen.values() if v)))


def recompute(report,revision):
    plan.prior()
    match(report['spec'],box.specification(revision))
    match([report['node'],report['harness'],report['original']],[plan.NODE,plan.HARNESS,plan.CLOSED])
    fingerprint(report['chain'])
    history=plan.old('ft25_development_chain')
    match(report['material'],history['material'])
    arms=report['positions']
    match([a['position'] for a in arms],plan.ORDER)
    for field in ('measurement','archive'):
        check(len({fingerprint(r[field]) for r in arms})==16,'duplicate')
    finished=[r for r in arms if r['completed'] is True]
    for field in ('boot_commitment','grant_commitment'):
        check(len({fingerprint(r[field]) for r in finished})==len(finished),'cross-episode')
    check(len({fingerprint(e['ticket_commitment']) for r in finished for e in native(r)})==3*len(finished),
          'ticket reuse')
    groups={k:[] for k in plan.PARAMS}
    historical=[]
    for r in arms:
        check(type(r['completed']) is bool and r['profile']==r['position'][:-2],'position')
        measure(r)
        groups[r['profile']].append(r)
        controls=[same(r,item) for item in history['arms']]
        historical.append(dict(position=r['position'],matches=sum(compatible(c) for c in controls),
                               vs_first=controls[0]))
    summary={k:costs(v) for k,v in groups.items()}
    changes={}
    for k,v in groups.items():
        match([v[0]['material'],v[0]['position'],v[1]['position']],[v[1]['material'],k+'_a',k+'_b'])
        if k=='stock':
            continue
        ref=plan.BASE[k]
        result=comparison(v,groups[ref])
        result['reference']=ref
        keys={k,ref,'stock'}
        exact=all(row['matches']==6 for row in historical if row['position'][:-2] in keys)
        result['historical']=exact
        result['latency_lead']=result['faster'] and exact
        result['memory_lead']=result['lower_peak'] and exact
        changes[k]=result
    return dict(history=historical,summary=summary,comparisons=changes,
                follow_up=select_leads(groups,changes),
                business_verified=None,adoption_authority=False,qualified_for_deployment=False)


def check_report(report,revision):
    required={'spec','material','positions','chain','node','harness','original'}
    result=recompute(report,revision)
    check(set(report)==required|result.keys(),'fields')
    match({k:report[k] for k in result},result)
    return dict(positions=16,completed=sum(v['complete'] for v in result['summary'].values()),
                source_consistent=sum(v['source_consistent'] for v in result['summary'].values()),
                unresolved=sum(v['unresolved'] for v in result['summary'].values()),adoption_authority=False)


if __name__=='__main__':
    location,rev,expected=sys.argv[1:]
    raw=Path(location).read_bytes()
    report=decode(raw)
    check(pin(report)==expected==digest(raw),'receipt')
    print(encode(check_report(report,rev)))
