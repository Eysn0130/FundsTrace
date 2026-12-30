"""Recompute public foreground tradeoffs, independently of the timing collector."""
from pathlib import Path
import math
import sys

import ground_box as box
import ground_plan as plan
from qcpu_plan import check, digest, encode, pin
from lane_panel import select, METER
from recovery_public import match
from lookup_readback import PROFILE
from vector_public import digest as fingerprint
from worker import EMBED, QWEN, decode


def distribution(data):
    values=sorted(data)
    n=len(values)
    check(all(type(v) in (int,float) and math.isfinite(v) and 0<v<2**53 for v in values),'clock')
    def rank(p):
        return round(values[math.ceil(n*p/100)-1],3)
    return dict(n=n,p50=rank(50) if n else None,p95=rank(95) if n>=20 else None,
                maximum=rank(100) if n else None)


def matched(attempt,baseline):
    if not attempt['completed'] or not baseline.get('completed',True):
        return None
    reference='records' in baseline
    old=baseline['records'] if reference else baseline['turns']
    checks=[]
    for a,b in zip(attempt['turns'],old,strict=True):
        left=a['calls']
        right=b['dispatches'] if reference else b['calls']
        match(a['ordinal'],b['ordinal'])
        same={k:a[k]==b[k] for k in ('answer','history','proof','correct','knowledge')}
        if a['source_turn']:
            x,y=left[0],right[0]
            same['embedding']=all(x[f]==y[f] for f in ('request','response','input_counts'))
            left,right=left[1:],right[1:]
        pairs=list(zip(left,right,strict=True))
        for field in ('request','response','prompt','prompt_n','predicted_n','native','budget'):
            same[field]=[x[field]==y[field] for x,y in pairs]
        if not reference:
            same['comparison']=[x['comparison']==y['comparison'] for x,y in pairs]
            same['facts']=not a['source_turn'] or a['tool']['facts']==b['tool']['facts']
        checks.append(same)
    return checks


def exact(comparison):
    if not comparison or len(comparison)!=10:
        return False
    return all(all(checks[k] is True for k in ('answer','proof','correct','knowledge'))
               and checks.get('embedding',True) is True and checks.get('facts',True) is True
               and all(all(bits) for k,bits in checks.items()
                       if k in ('comparison','prompt','prompt_n','predicted_n','budget'))
               for checks in comparison)


def measured(row):
    meter=row['meter']
    select(meter,METER)
    match([row['offers'],meter['exit'],meter['survivors'],row['pressure']['oom'],row['pressure']['oom_kill']],
          [10,0,0,0,0])
    check(row['collection_ms']>=meter['arm_wall_ms']>0 and meter['cpu_s']>0
          and meter['samples']>0 and meter['sampled_tree_kib']>0,'meter')
    check(type(row['completed']) is bool,'complete')
    if not row['completed']:
        check(0<=row['earlier_returns']<=row['attempted']<=10 and
              0<=row['callbacks_released']<=row['calls_started']<=14 and row['reason'],'partial')
        return
    match(row['retired'],4)
    check(0<row['dialogue_ms']+row['cleanup_ms']<=meter['arm_wall_ms']+.001,'episode')
    mode=row['profile']
    sibling=mode!='resident'
    for role,expected in ((EMBED,PROFILE),(QWEN,plan.review.identity(mode if sibling else 'stock'))):
        w=row['workers'][role]
        match({k:w[k] for k in expected},expected)
        check('source' not in w if 'archive' in expected else 'archive' not in w,'backend')
        check(all(v>0 for v in select(w,('verify_ms','load_ms','peak_kib')).values()),'load')
    if sibling:
        g=row['guard']
        match(g['resource_checks'],46)
        check(g['min_envelope_margin_mib']>=0 and g['total_pipe_ms']>0 and 0<g['load_ms']<120000,'admission')
        fingerprint(g['boot_commitment'])
    else:
        match(row['guard'],None)
    tools=[]
    tickets=[]
    for n,t in enumerate(row['turns'],1):
        owner=1+(n-1)%2
        match([t['ordinal'],t['owner'],t['source_turn']],[n,owner,n<=2])
        check(type(t['correct']) is bool and 0<t['first_upstream_ms']<=t['answer_first_ms']
              <=t['ms']<=t['returned_ms']<240000 and t['remaining_ms']==240000-t['returned_ms'],'clock')
        for f in ('history','answer'):
            fingerprint(t[f])
        calls=t['calls']
        if n<=2:
            e,*q=calls
            known=plan.signature(owner)
            k=t['knowledge']
            p=t['proof']
            match([e['role'],e['path_kind'],e['request'],k['request'],t['tool']['facts'],p['source'],
                   p['archive'],p['answer'],p['citation_matched']],
                  [EMBED,'m22',known['lookup'],known['lookup'],known['page'],known['page'],
                   known['edition'],t['answer'],t['correct']])
            check(len(e['input_counts'])==6 and sum(e['input_counts'])<=2048 and
                  all(type(v) is int and v>0 for v in e['input_counts']),'input')
            tools.append(fingerprint(t['tool']['call']))
            match([i['action'] for i in q],[True,False])
        else:
            q=calls
            match([t['knowledge'],t['proof'],t['tool'],len(q),q[0]['action']],[None,None,None,1,False])
        for c in q:
            match([c['role'],c['path_kind'],c['cached_tokens']], [QWEN,'ground' if sibling else 'm22',0])
            if mode!='ik' or c['cache_n'] is not None:
                match(c['cache_n'],0)
            if sibling:
                match(c['queue_ms'],None)
                tickets.append(fingerprint(c['ticket_commitment']))
            for f in ('native','prompt','comparison','response'):
                fingerprint(c[f])
            match([c['budget']['window'],c['budget']['reserved'],c['budget']['rendered']],
                  [32768,256,c['prompt_n']])
            check(0<c['prompt_n']<=32512 and 0<c['predicted_n']<=256 and
                  c['decode_per_s']==round(1000*c['predicted_n']/c['predicted_ms'],5),'usage')
        for c in calls:
            fingerprint(c['request'])
            fingerprint(c['response'])
            check(c['preflight_ms']>0 and c['ms']>0 and
                  abs(c['arrived_ms']+c['ms']+c['release_ms']+c['remaining_ms']-240000)<.002,'charge')
        check(abs(t['answer_first_ms']-q[-1]['arrived_ms']-q[-1]['first_ms']['content'])<.002
              and abs(t['first_upstream_ms']-q[0]['arrived_ms']-min(q[0]['first_ms'].values()))<.002,
              'first')
    check(len(row['turns'])==10 and len(set(tools))==2 and len(set(tickets))==(12 if sibling else 0)
          and sum(t['returned_ms'] for t in row['turns'])<=row['dialogue_ms'],'coverage')


def summary(arms):
    check(len(arms)==2,'visits')
    done=[a for a in arms if a['completed']]
    turns=[x for a in done for x in a['turns']]
    correct=sum(t['correct'] for t in turns)
    calls=[c for t in turns for c in t['calls']]
    chats=[c for c in calls if c['role']==QWEN]
    wall=sum(a['meter']['arm_wall_ms'] for a in arms)
    cpu=sum(a['meter']['cpu_s'] for a in arms)
    totals={k:round(sum(r[k] for r in chats),6)
            for k in ('prompt_ms','predicted_ms','prompt_n','predicted_n','cached_tokens','preflight_ms')}
    return dict(offered=20,complete_sessions=len(done)*2,failed_positions=2-len(done),
                verified_turns=len(turns),correct=correct,citations=sum(t['source_turn'] and t['correct'] for t in turns),
                rank_hits=sum(t['knowledge']['rank_hits'] for t in turns if t['knowledge']),
                calls=len(calls),chats=len(chats),totals=totals,
                first_upstream_ms=distribution(t['first_upstream_ms'] for t in turns),
                first_answer_ms=distribution(t['answer_first_ms'] for t in turns),
                verified_ms=distribution(t['returned_ms'] for t in turns),
                cold_ms=distribution(t['returned_ms'] for t in turns if t['ordinal']==1),
                source_ms=distribution(t['returned_ms'] for t in turns if t['source_turn']),
                recall_ms=distribution(t['returned_ms'] for t in turns if not t['source_turn']),
                correct_per_min=round(60000*correct/wall,6),wall_ms=round(wall,6),cpu_s=round(cpu,6),
                cpu_s_per_correct=round(cpu/correct,6) if correct else None,
                peak_tree_kib=max(r['meter']['sampled_tree_kib'] for r in arms),
                peak_anon_kib=max(r['meter']['sampled_anon_kib'] for r in arms),
                max_events=sum(r['pressure']['max'] for r in arms),financial_writes=None)


def differences(arms,refs,history):
    pairs=list(zip(arms,refs,strict=True))
    comparisons=[matched(a,b) for a,b in pairs]
    parity=all(exact(c) for c in comparisons)
    parity=parity and all(history[a['position']] and a['meter']['immediate_survivors']==0 for a in arms+refs)
    changes={k:[round(a['meter'][k]-b['meter'][k],6) for a,b in pairs]
             for k in ('arm_wall_ms','cpu_s','sampled_tree_kib','sampled_anon_kib')}
    first=summary(arms)['first_answer_ms']
    previous=summary(refs)['first_answer_ms']
    return dict(comparison=comparisons,compatible=parity,delta=changes,
                faster_both=parity and max(changes['arm_wall_ms'])<0,
                lower_peak_both=parity and max(changes['sampled_tree_kib'])<0,
                lower_first_p95=parity and first['p95']<previous['p95'])


def recompute(report,revision):
    match(report['spec'],box.specification(revision))
    design=report['spec']['design']
    fingerprint(report['chain'])
    profiles=design['profiles']
    groups={k:[] for k in profiles}
    arms=report['positions']
    match([r['position'] for r in arms],design['positions'])
    for key in ('archive','measurement'):
        check(len({fingerprint(x[key]) for x in arms})==len(arms),'distinct')
    old=plan.previous()
    prior={}
    for row in arms:
        match(row['profile'],row['position'][:-2])
        measured(row)
        groups[row['profile']].append(row)
        prior[row['position']]=exact(matched(row,old))
    baseline=groups['resident']
    bridge=groups['stock']
    controls={}
    for profile,v in groups.items():
        match(v[0]['material'],v[1]['material'])
        if profile!='resident':
            controls[profile]=dict(original=differences(v,baseline,prior))
        if profile not in ('stock','resident'):
            controls[profile]['bridge']=differences(v,bridge,prior)
    return dict(history=prior,summary={k:summary(v) for k,v in groups.items()},controls=controls,
                business_verified=None,adoption_authority=False,qualified_for_deployment=False)


def verify(report,revision):
    result=recompute(report,revision)
    check(set(report)=={'spec','chain','positions'}|result.keys(),'fields')
    match({k:report[k] for k in result},result)
    return dict(profiles=len(result['summary']),correct=sum(v['correct'] for v in result['summary'].values()),
                offered=10*len(report['positions']),matching=sum(result['history'].values()),
                adoption_authority=False)


if __name__=='__main__':
    location,rev,expected=sys.argv[1:]
    raw=Path(location).read_bytes()
    report=decode(raw)
    check(pin(report)==digest(raw)==expected,'receipt')
    print(encode(verify(report,rev)))
