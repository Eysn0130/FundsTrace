"""Read public-only FT25 receipts. No case data or answer access is needed."""
import json
from pathlib import Path
import sys

from readback_v1 import BUDGET,CHECKPOINT,FILE,ONE,PINS,POST,PUBLISHED,SERVER,SOURCES,check,decode,one,pin
from box_v2 import SKILL


def burst(chats):
    records=[x['response'].get('timings') for x in chats]
    out=dict(calls=len(chats),timed=sum(bool(x) for x in records))
    keys=('prompt_n','prompt_ms','cache_n','predicted_n','predicted_ms')
    if not all(t and all(k in t for k in keys) for t in records):
        return out
    ms=sum(t['prompt_ms'] for t in records)
    tokens=sum(t['prompt_n'] for t in records)
    elapsed=sum(t['predicted_ms'] for t in records)
    count=sum(t['predicted_n'] for t in records)
    return dict(**out,prompt_n=tokens,prefill_s=round(ms/1000,6),
        reused=sum(t['cache_n'] for t in records),generated=count,decode_s=round(elapsed/1000,6),
        prefill_rate=round(tokens*1000/ms,3) if ms else None,
        decode_rate=round(count*1000/elapsed,3) if elapsed else None)


def case(item,key):
    review=item['two']['review']
    outcome=item['outcome']
    check((item['request_bytes'],item['request_sha256'])==PUBLISHED[key][:2] and
          item['score'] is None and item['adoptions']==0 and outcome['gate_passed'] is False,
          'different task or authorization')
    posts=item['two']['posts']
    chats=[x for x in posts if x['path']==POST]
    first=[x for x in posts if x['path']==ONE]
    check(len(first)==2 and outcome['chat_turns']==len(chats) and
          all(x['response']['usage']['output_tokens']==0 for x in first),'judge counters')
    prefix=outcome['matched_send_prefix']
    same=[x for x in posts[:prefix] if x['path']==POST]
    fixed=burst(same[:2]) if len(same)>=2 else None
    check(all(x['archive_post_equal'] for x in posts[:prefix]) and
          (prefix==len(posts) or not posts[prefix]['archive_post_equal']),'prefix drift')
    if fixed is not None:
        fixed.update(requests=[x['sha256'] for x in same[:2]])
    def first_ms(x):
        return round(x['response']['after_s']*1000,3)
    done=outcome['complete_investigation']
    if done:
        check(review['terminal_match'] and outcome['product_review_counters']['review_terminal_matched']==1
              and item['two']['elapsed_s']<=BUDGET and review['gate_unchanged']
              and all(h['exit']==0 for h in review['host']),'unsettled')
    return dict(complete=done,stage=review['stage'],gate=review['review_reason'],
        archive_first_bytes=outcome['all_first_bytes_equal'],
        gate_unchanged=review['gate_unchanged'],blind_unchanged=review['blind_proposal_equal'],
        ordered_deliveries=review['archive_delivery_history_equal'],
        paired_s=item['two']['elapsed_s'],case_s=item['total_s'],
        single_http_ms=first_ms(one([x for x in item['single']['posts'] if x['path']==ONE])),
        judges_ms={p['role']:first_ms(p) for p in first},
        early=fixed,all_chats=burst(chats),archive_prefix=prefix,
        dispatched_first_calls=len(first),tool_attempts=review['attempted_tool_reads'],
        tool_deliveries=review['forwarded_tool_reads'],
        tool_inclusive_s=round(sum(v['wall_s'] for v in review['tools']),6),
        first_chunk_s=chats[-1]['response'].get('first_chunk_s') if chats else None,
        final_observed=burst(chats[-1:]) if chats else None,
        first_text_s=chats[-1]['response'].get('first_text_s') if chats else None,
        final_sent_remaining_s=chats[-1]['overall_left_s'] if chats else None,
        final_schema=chats[-1]['schema'] if chats else None,
        native_http_timeout=review['stage']=='native_http_timeout')


def trial(doc):
    check(doc['overall_seconds']==BUDGET and doc['transport']==FILE and doc['observer']==CHECKPOINT and
          doc['procedure']['source']==SKILL and doc['pins']==PINS and doc['public']==SOURCES and
          doc['server']==SERVER and not doc['pressure']['oom'] and not doc['pressure']['oom_kill'] and
          doc['meter']['exit']==doc['meter']['survivors']==0 and
          sorted(doc['order'])==sorted(doc['cases'])==sorted(PUBLISHED),'unmatched setup')
    cases={k:case(doc['cases'][k],k) for k in doc['order']}
    counts={role:sum(w['role']==role for w in doc['workers'])
            for role in sorted({w['role'] for w in doc['workers']})}
    for k in doc['order']:
        cold=one([w for w in doc['workers'] if w['case']==k and w['arm']=='single' and w['role']=='d1-2b'])
        cold_http=one([x for x in doc['cases'][k]['single']['posts'] if x['path']==ONE])
        warm=one([x for x in doc['cases'][k]['two']['posts'] if x['path']==ONE and x['role']=='d1-2b'])
        check(all(cold[f]==cold_http[f] for f in ('pid','port','born_ticks')),'missing cold start')
        cases[k]['single_load_s']=cold['load_s']
        cases[k]['paired_d1_same_worker']=all(cold[f]==warm[f] for f in ('pid','port','born_ticks'))
    m=doc['meter']
    outer=doc.get('resources',{})
    return dict(cases=cases,attempts=len(cases),complete=sum(x['complete'] for x in cases.values()),
        first_drifts=sum(not x['archive_first_bytes'] for x in cases.values()),
        native_http_timeouts=sum(x['native_http_timeout'] for x in cases.values()),
        wall_s=round(m['arm_wall_ms']/1000,6),review_cpu_s=m['cpu_s'],
        whole_namespace_cpu_s=outer.get('namespace_cpu_seconds',m['cpu_s']),
        review_sampled_rss_kib=m['sampled_tree_kib'],pressure=doc['pressure']['max'],
        launches=counts,review_load_s=round(sum(x['load_s'] for x in doc['workers']),6),
        control_ms=doc.get('adapter',{}).get('control_elapsed_ms'),adoptions=0)


def summarize(paths):
    records={}
    anchors={}
    for path in paths:
        doc=decode(path.read_bytes())
        name=doc['name']
        check(name not in records,'duplicate receipt')
        stats=trial(doc)
        for k,v in stats['cases'].items():
            if v['early']:
                entry=v['early']
                check(anchors.setdefault(k,entry['requests'])==entry['requests'],'mismatched prefix')
        records[name]=dict(sha256=pin(path),**stats)
    return records


if __name__=='__main__':
    print(json.dumps(summarize(map(Path,sys.argv[1:])),indent=2,allow_nan=False))
