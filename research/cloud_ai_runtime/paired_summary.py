"""Pool repeated, predeclared runs. Descriptive statistics, no statistical promotion."""
import json
from pathlib import Path
import sys

from score import dist
from worker import check,decode

DIALOG=['repeat_a1','repeat_b1','repeat_b2','repeat_a2']


def ratio(n,d):
    return round(n/d,4) if d else None


def dialogue(trials):
    check(list(trials)==DIALOG,'wrong order')
    runs=list(trials.values())
    out={}
    for policy,group in [('uncached',[runs[0],runs[3]]),('scoped',runs[1:3])]:
        events=[]
        eligible=[]
        meters=[]
        for row in group:
            r=row['events']
            pin=row['pin']
            check(pin['args']==[policy,'6','8'] and pin['program']=='dialogue','arm')
            check(pin['code']==runs[0]['pin']['code'] and len(r)==12,'identity')
            check([v['job'] for v in r]==[1,2,3,4,5,6,7,8,9,10,11,13],'intentional stale gap')
            for index,v in enumerate(r):
                check(v['reuse']==(policy=='scoped' and 0<index<9 and r[index-1]['correct']),
                      'unacknowledged prefix')
                check(0<v['host_first_ms']<=v['host_ms'] and v['ms']<=v['host_ms'],'clock')
                check(v['usage']['total_tokens']==v['usage']['prompt_tokens']+v['usage']['completion_tokens'],
                      'usage')
            events.extend(r)
            eligible.extend(r[1:9])
            meters.append(pin['meter'])
        served=sum(r['host_ms'] for r in events)
        wall=sum(m['arm_wall_ms'] for m in meters)
        prefill=sum(x['timings']['prompt_ms'] for x in events)
        decode_ms=sum(x['timings']['predicted_ms'] for x in events)
        # b12548 charges the first sampled output to prompt evaluation.
        decode_n=sum(x['timings']['predicted_n']-1 for x in events)
        cached=sum(x['timings']['cache_n'] for x in events)
        prompt=sum(x['usage']['prompt_tokens'] for x in events)
        correct=sum(x['correct'] for x in events)
        cpu=sum(m['cpu_s'] for m in meters)
        out[policy]=dict(runs=2,offered=len(events),correct=correct,
            wall_s=round(wall/1000,3),service_s=round(served/1000,3),cpu_s=round(cpu,3),
            correct_per_arm_min=ratio(60000*correct,wall),cpu_s_per_correct=ratio(cpu,correct),
            first_ms=dist(x['host_first_ms'] for x in events),turn_ms=dist(x['host_ms'] for x in events),
            eligible=len(eligible),eligible_first_ms=dist(x['host_first_ms'] for x in eligible),
            eligible_turn_ms=dist(x['host_ms'] for x in eligible),
            cold_ms=[x['events'][0]['host_ms'] for x in group],
            queue_ms=dist(x['queue_ms'] for x in events),prepare_ms=dist(x['prepare_ms'] for x in events),
            preflight_ms=dist(x['preflight_ms'] for x in events),
            max_tree_kib=max(m['sampled_tree_kib'] for m in meters),
            loads=len(meters),reloads_inside_session=0,
            authority_switches=sum(len(x['events'][-3:]) for x in group),
            switch_cache_hits=sum(r['timings']['cache_n'] for x in group for r in x['events'][-3:]),
            stale_denied=len(meters),cached=cached,prompt=prompt,
            evaluated=prompt-cached,prefill_ms=round(prefill,3),decode_ms=round(decode_ms,3),
            output=sum(x['usage']['completion_tokens'] for x in events),
            prefill_tokens_per_s=ratio(1000*(prompt-cached),prefill),
            decode_tokens_per_s=ratio(1000*decode_n,decode_ms),
            answer_diffs=[x['answer_diff'] for x in group])
    return out


def intervals(reference,other,draws=4000):
    """Cluster both visits, both choice orders and all tasks in one cold-load cohort."""
    from collections import defaultdict
    import math
    import random
    def group(rows):
        out=defaultdict(list)
        for row in rows:
            out[row['arm']['group']].append(row)
        check(all(len(xs)==2 and {x['arm']['visit'] for x in xs}=={0,1} for xs in out.values()),'visits')
        return out
    a,b=group(reference),group(other)
    check(a.keys()==b.keys() and set(a)==set(range(len(a))),'unmatched cohorts')
    if len(a)<3:
        return {}
    def features(data,ix):
        runs=[x for i in ix for x in data[i]]
        vals=sorted(t for x in runs for t in x['pair_trace_ms'])
        warm=sorted(t for x in runs for t in x['pair_trace_ms'][1:])
        cold=sorted(x['pair_trace_ms'][0] for x in runs)
        def q(v,p):
            return v[math.ceil(p*len(v))-1]
        correct=sum(x['both_correct'] for x in runs)
        return dict(host_p50_ms=q(vals,.50),host_p95_ms=q(vals,.95),cold_p50_ms=q(cold,.50),
            warm_p95_ms=q(warm,.95),cpu_s=sum(x['cpu_s'] for x in runs),
            capsule_ms=sum(x['capsule_ms'] for x in runs),
            correct_per_min=correct*60000/sum(x['analysis_ms'] for x in runs))
    def delta(ix):
        before=features(a,ix)
        after=features(b,ix)
        return {k:after[k]-v for k,v in before.items()}
    observed=delta(range(len(a)))
    rng=random.Random(0xF7ABA)
    boot=[delta([rng.randrange(len(a)) for _ in a]) for _ in range(draws)]
    out={}
    for k,v in observed.items():
        values=sorted(x[k] for x in boot)
        out[k]=dict(delta=round(v,4),lo95=round(values[math.ceil(.025*draws)-1],4),
                   hi95=round(values[math.ceil(.975*draws)-1],4))
    return out


def holdout(report):
    from collections import Counter
    from holdout import STRATEGIES,schedule
    frozen=report['frozen']
    rows=report['runs']
    check([x['arm'] for x in rows]==frozen['arms']==schedule(frozen['groups'])
          and all(x['arm']['mode']==x['mode'] for x in rows),'arm order')
    check(sum(frozen['groups'])==frozen['packets'],'panel size')
    by_group={x['arm']['group']:x for x in rows if x['mode']=='control' and x['arm']['visit']==0}
    check(len(by_group)==len(frozen['groups']),'unmatched controls')
    reference=[x for x in rows if x['mode']=='control']
    out={}
    for mode in STRATEGIES:
        group=[x for x in rows if x['mode']==mode]
        offered=2*frozen['packets']
        pairs=[]
        warm=[]
        routes=Counter()
        strata=Counter()
        drift=[]
        for x in group:
            a=x['arm']
            records=a['length']
            expect=by_group[a['group']]
            check(len(x['offers'])==len(x['pair_trace_ms'])==x['unresolved']==records,'denominator')
            check(x['formal_adoptions']==x['settled']==0,'unauthorized settlement')
            check(all(e['request']==v['request'] and e['source']==v['source'] and
                      v['i']==a['start']+i and v['reversed']==bool(i%2) and
                      e['required_abstention']==v['required_abstention'] for i,(e,v)
                      in enumerate(zip(expect['offers'],x['offers']))),'offered inputs')
            check(x['meter']['exit']==x['meter']['survivors']==x['memory_events']['oom_kill']==0,
                  'process failure')
            if mode!='control':
                check(x['binary']==frozen['code']['ft-lab'],'wrong binary')
            for e,v in zip(expect['offers'],x['offers']):
                if any(v[k]!=e[k] for k in ('choice_index','probability_sha','confidence','route',
                         'correct','input_tokens','response_hashes')):
                    drift.append(dict(visit=a['visit'],i=v['i']))
                routes[v['route']]+=1
                if all(v['correct']):
                    strata[v['kind']]+=1
            pairs.extend(x['pair_trace_ms'])
            warm.extend(x['pair_trace_ms'][1:])
        check(len(pairs)==offered and len(warm)==offered-len(group),'missing packet')
        capsule_ms=sum(x['capsule_ms'] for x in group)
        cpu=sum(x['cpu_s'] for x in group)
        both=sum(x['both_correct'] for x in group)
        verified=sum(sum(x['strata']['verified_proposals'].values()) for x in group)
        denied=sum(sum(x['strata']['wrong_proposals'].values()) for x in group)
        keys=[k for k in rows[0]['roles']]
        roles={k:dict(correct=sum(v['roles'][k]['correct'] for v in group),
                      tokens=sum(v['roles'][k]['input_tokens'] for v in group),
                      output_tokens=0,
                      latency_ms=dist(a['role_ms'][i] for v in group for a in v['offers']),
                      changed_bytes=sum(len(x['diff'][k]['digest']) for x in group),
                      changed_choice=sum(len(x['diff'][k]['choice']) for x in group),
                      changed_confidence=sum(len(x['diff'][k]['confidence']) for x in group),
                      changed_probabilities=sum(len(x['diff'][k]['probabilities']) for x in group))
               for i,k in enumerate(keys)}
        analysis=sum(x['analysis_ms'] for x in group)
        out[mode]=dict(runs=len(group),packets=offered,paired_drift=drift,routes=routes,
            cold_n=len(group),warm_n=len(warm),cold_ms=dist(x['cold_pair_ms'] for x in group),
            answer_order_flips={k:sum(len(x['roles'][k]['reversal_flips']) for x in group) for k in keys},
            cohort_vs_control=intervals(reference,group) if mode!='control' else {},
            queue_ms=dist(q for x in group for q in x.get('queue_trace_ms',[])),
            analysis_ms=round(analysis,3),both_correct_per_analysis_min=ratio(60000*both,analysis),
            by_kind_correct=strata,incorrect_abstention_proposals=sum(
                x['must_abstain'].get('incorrect_proposal',0) for x in group),
            changed_routes=sum(len(m['route_changes']) for x in group for k,m in x['diff'].items() if k not in keys),
            reclaim_events=sum(x['memory_events']['max'] for x in group),
            cold_pair_ms=[x['cold_pair_ms'] for x in group],host_ms=dist(pairs),warm_ms=dist(warm),
            run_wall_s=[round(x['capsule_ms']/1000,3) for x in group],
            total_wall_s=round(capsule_ms/1000,3),cpu_s=round(cpu,3),
            max_tree_kib=max(x['meter']['sampled_tree_kib'] for x in group),
            both_correct=both,verified_proposals=verified,wrong_proposals=denied,
            offered_per_min=ratio(60000*offered,capsule_ms),both_correct_per_min=ratio(60000*both,capsule_ms),
            verified_proposals_per_min=ratio(60000*verified,capsule_ms),
            cpu_s_per_both_correct=ratio(cpu,both),cpu_s_per_verified=ratio(cpu,verified),
            overlaps=sum(x['overlaps'] for x in group),roles=roles,
            abstentions_required=sum(x['must_abstain']['required'] for x in group),
            correct_abstentions=sum(x['must_abstain'].get('both_unknown',0) for x in group),
            crossings=sum(len(m['crossings']) for x in group for k,m in x['diff'].items() if k not in keys),
            timeouts=sum(x['timeouts'] for x in group),
            adoptions=0,settled_per_min=0,seconds_per_settlement=None)
    return out


if __name__=='__main__':
    f={'dialogue':dialogue,'holdout':holdout}[sys.argv[1]]
    print(json.dumps(f(decode(Path(sys.argv[2]).read_bytes())),indent=2,allow_nan=False))
