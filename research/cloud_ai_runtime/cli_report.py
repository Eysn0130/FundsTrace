"""Audit CLI-observed streaming and full same-scope continuations after each arm."""
from collections import defaultdict
from pathlib import Path
import json
import sys

from checked import result
from citation import digest
from cli_play import PHRASES,turns
from driver import binding,scope
from interaction_report import identity
from score import dist
from worker import QWEN,check,decode,encode


def audit(path):
    data,pin=result(path,'cli_play')
    mode,depth=pin['args']
    tasks=turns(int(depth))
    rows=list(map(decode,data.splitlines()))
    last=rows.pop()
    check(last['ok'] and len(tasks)==len(rows)==last['plan'] and 'tools/call' not in last['methods']
          and last['status']['starts']==1 and not last['status']['workers']
          and pin['code']['ft-lab']==last['footprint']['binary'],'arm lifecycle')
    seq={1:0,2:0}
    history={i:digest(encode([])) for i in seq}
    count={1:0,2:0}
    w=rows[0]['event']['worker']
    identity(w,QWEN)
    previous=None
    for i,((case,prompt,_),r) in enumerate(zip(tasks,rows),1):
        e=r['event']
        u,t=e['usage'],e['timings']
        check(r['case']==case and r['turn']==e['job']==i and e['generation']==1
              and e.pop('worker')==w and e['rust_dispatch'] and digest(prompt)==r['prompt']
              and e['scope']==binding(scope(case,case=case,edition=case,canvas=case)) and
              e['messages']==2*count[case]+1 and r['previous']==history[case] and
              r['start']==seq[case]<r['seq'],'history identity')
        seq[case]=r['seq']
        count[case]+=1
        history[case]=r['history']
        check((digest(PHRASES[case])==r['answer'])==r['correct'],'incorrect score')
        r['transition']=previous!=case
        check(e['reuse']==(mode=='scoped' and not r['transition']) and
              (e['request']==e['effective'])!=e['reuse'] and (e['reuse'] or t['cache_n']==0)
              and u['prompt_tokens']==e['budget']['rendered']==t['cache_n']+t['prompt_n']
              and u['prompt_tokens_details']['cached_tokens']==t['cache_n']
              and u['completion_tokens']==t['predicted_n'],'lost tokens or foreign prefix')
        previous=case if r['correct'] else None
        check(0<e['client_request_ms']<=e['upstream_first_ms']<=r['cli_first_ms']
              <=r['cli_last_ms']<=r['turn_ms']<=240000 and r['cli_pieces']>0
              and e['validated_ms']<=r['turn_ms'],'clock')
        if mode=='buffered':
            check(e['relay_first_ms'] is None and e['fragment_count']==0
                  and r['cli_first_ms']>=e['validated_ms'],'unexpected forwarding')
        else:
            check(e['upstream_first_ms']<=e['relay_first_ms']<=e['validated_ms']
                  and e['fragment_count']>0,'missing forwarding')
    return dict(name=path.name,mode=mode,pin=pin,worker=w,run=last,rows=rows)


def pooled(group):
    rows=[r for a in group for r in a['rows']]
    eligible=[r for r in rows if not r['transition']]
    events=[r['event'] for r in rows]
    meters=[a['pin']['meter'] for a in group]
    wall=sum(m['arm_wall_ms'] for m in meters)
    cpu=sum(m['cpu_s'] for m in meters)
    hits=sum(r['correct'] for r in rows)
    def latency(rs):
        return dict(n=len(rs),cli_first_ms=dist(r['cli_first_ms'] for r in rs),
                upstream_first_ms=dist(r['event']['upstream_first_ms'] for r in rs),
                final_ms=dist(r['turn_ms'] for r in rs),
                first_before_validation=sum(r['cli_first_ms']<r['event']['validated_ms'] for r in rs))
    return dict(attempts=len(rows),correct=hits,timeout=0,model_starts=len(group),
            wall_ms=round(wall,3),cpu_s=round(cpu,5),correct_per_min=round(hits*60000/wall,4),
            cpu_s_per_correct=round(cpu/hits,4) if hits else None,
            tree_peak_kib=max(m['sampled_tree_kib'] for m in meters),
            all=latency(rows),cold=latency([a['rows'][0] for a in group]),same_session=latency(eligible),
            switch=latency([r for r in rows if r['transition'] and r['turn']>1]),
            queue_ms=dist(e['queue_ms'] for e in events),
            prompt_tokens=sum(e['usage']['prompt_tokens'] for e in events),
            generated=sum(e['usage']['completion_tokens'] for e in events),
            cached=sum(e['timings']['cache_n'] for e in events),
            prefill_ms=sum(e['timings']['prompt_ms'] for e in events),
            decode_ms=sum(e['timings']['predicted_ms'] for e in events))


def compare(root,names):
    runs=[]
    grouped=defaultdict(list)
    for name in names:
        arm=audit(root/name)
        if runs:
            base=runs[0]
            check(arm['pin']['code']==base['pin']['code'] and arm['worker']['params']==base['worker']['params']
                  and len(arm['rows'])==len(base['rows']),'profile changed')
            arm['answer_diff']=[]
            for a,b in zip(arm['rows'],base['rows']):
                check(all(a['event'][k]==b['event'][k] for k in ('native','request','scope','budget')),
                      'prompt changed')
                if a['answer']!=b['answer']:
                    arm['answer_diff'].append(a['turn'])
        runs.append(arm)
        grouped[arm['mode']].append(arm)
    return dict(summary={k:pooled(g) for k,g in grouped.items()},runs=runs)


if __name__=='__main__':
    print(json.dumps(compare(Path(sys.argv[1]),sys.argv[2:]),allow_nan=False,indent=2))
