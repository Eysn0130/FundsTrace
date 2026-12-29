"""Evidence-preserving, answer-free comparison of the FT25 development replays.

Only app-owned registration can produce these results. Validate the original readback first.
Equality is diagnostic. None means the comparison has no observed value on at least one side.
"""
from pathlib import Path
import re
import sys

from readback_v1 import ONE,POST,PUBLISHED,check,decode,encode,find,one,pin
from summary import run


def rounded(x):
    return round(x,6)


def spans(events,start,finish):
    for left,right in zip(find(events,start),find(events,finish),strict=True):
        check(left['t']<=right['t'] and left.get('role')==right.get('role') and
              left.get('name')==right.get('name'),'unmatched span')
        yield left['t'],right['t']


def account(events):
    ordered=[(a,b,kind) for kind,start,stop in (
        ('load','start','ready'),('tool','tool_start','tool_end'),
        ('serialization','serialize','serialize_end')) for a,b in spans(events,start,stop)]
    for x in find(events,'lease_wait'):
        check(x['acquired'] and x['wait_ns']>=0,'lease')
        ordered.append((x['t']-x['wait_ns']/1e9,x['t'],'lease_lock'))
    done=find(events,'response')
    for x in find(events,'send'):
        y=one([r for r in done if r['seq']==x['seq']])
        kind={POST:'chat',ONE:'first','/tokenize':'tokenize'}[x['path']]
        ordered.append((x['t'],y['t'],kind))
    # Token checks inside tool execution must not inflate elapsed time.
    split=[]
    for a,b,kind in ordered:
        if kind!='tool':
            split.append((a,b,kind))
            continue
        left=a
        for x,y,path in sorted(ordered):
            if path=='tokenize' and x>=a and y<=b:
                check(x>=left,'nested duplicate tokenizer')
                split.append((left,x,'tool_excl_tokenize'))
                left=y
        split.append((left,b,'tool_excl_tokenize'))
    times={k:0 for k in ('load','tool_excl_tokenize','serialization','lease_lock','chat','first','tokenize')}
    start=one(find(events,'arm'))['t']
    end=one(find(events,'arm_end'))['t']
    last=start
    for a,b,kind in sorted(split):
        check(last<=a+.000002 and a<=b<=end,'overlapping accounting')
        last=b
        times[kind]+=b-a
    gap=end-start-sum(times.values())
    check(gap>=-.000002,'extra time')
    return dict(full=rounded(end-start),unassigned=rounded(gap),**{k:rounded(v) for k,v in times.items()})


def timing(events,row):
    arms={k:account([e for e in events if e['arm']==k]) for k in ('single','two')}
    paired=[e for e in events if e['arm']=='two']
    init=one(find(paired,'decision'))['offset']
    last=one(find(paired,'arm_end'))['t']
    measure=row['two']['elapsed_s']
    arrivals=find(paired,'send')
    check(init+measure<=last+.006 and all(0<e['overall_left_s']<=1800 and abs(
        e['overall_left_s']+e['t']-init-1800)<1 for e in arrivals),'budget origin')
    closes=find(paired,'serialize_end')
    chat=[e for e in arrivals if e['path']==POST]
    steps=[]
    for x in chat:
        seq=x['seq']
        r=one([v for v in find(paired,'response') if v['seq']==seq])
        pulses=[e for e in find(paired,'progress') if e['seq']==seq]
        semantic=[r[k] for k in ('first_reasoning_s','first_tool_s','first_text_s') if k in r]
        steps.append(dict(sent_s=rounded(x['t']-init),request=x['sha256'],response=r.get('sha256'),
            remaining_start_s=x['overall_left_s'],remaining_return_s=r.get('overall_left_s'),
            observed_progress=len(pulses),
            last_empty_progress_s=max((rounded(e['t']-x['t']) for e in pulses
                                      if not any(e['deltas'].values())),default=None),
            first_semantic_frame_s=min(semantic,default=None),
            first_text_s=r.get('first_text_s'),observed_s=rounded(r['t']-x['t']),
            server_counters_present='timings' in r,complete=r.get('done',False)))
    return dict(measured_arm_s=arms,case_total_s=row['total_s'],paired_logged_s=measure,
                paired_to_arm_exit_s=rounded(last-init),
                paired_tail_after_last_body_s=rounded(last-find(paired,'response')[-1]['t']),
                after_last_serialization_remaining_s=closes[-1].get('overall_left_s') if closes else None,
                shutdowns=len(find(paired,'shutdown')),chats=steps)


def equal(a,b,key):
    if key not in a or key not in b or a[key] is None or b[key] is None:
        return None
    return type(a[key]) is type(b[key]) and a[key]==b[key]


def ordered(a,b,fields):
    return [tuple(x[k] for k in fields) for x in a]==[tuple(x[k] for k in fields) for x in b]


def compare(left,right):
    check(all(left[k]==right[k] for k in ('request_json','request_sha256','request_bytes',
          'options','sources','targets','abstain','threshold','presentation')),'different workload')
    first={k:{role:equal(leg,right[k]['first'][role],'response_json')
              for role,leg in left[k]['first'].items()} for k in ('single','two')}
    a,b=left['two'],right['two']
    ar,br=a['review'],b['review']
    fields=('first_gate','review_eligible','review_result','review_gate','investigation','proof','program_gate')
    formal={k:equal(a,b,k) for k in fields}
    formal['blind']=equal(ar,br,'blind')
    terminal=bool(ar.get('terminal_match') and br.get('terminal_match') and
                  all(v.get('counts',{}).get('review_terminal_matched')==1 for v in (a,b)))
    events,other=ar['deliveries'],br['deliveries']
    fields=('turn','name','arguments_sha256','result_sha256')
    deltas=[dict(position=i+1,**{k:equal(x,y,k) for k in (*fields,'call_id_sha256')})
            for i,(x,y) in enumerate(zip(events,other))]
    sends=[(x['path'],x['sha256'])==(y['path'],y['sha256']) for x,y in zip(a['posts'],b['posts'])]
    matched=len(sends) if False not in sends else sends.index(False)
    exact=all(sends) and len(a['posts'])==len(b['posts'])
    return dict(first_bytes=first,fields=formal,both_product_terminals=terminal,
        same_proposals_and_gates=terminal and all(v is True for v in formal.values()),
        same_grants=all(equal(ar,br,k) is True for k in ('offered','lent')),
        same_complete_requests=exact,paired_request_counts=[len(a['posts']),len(b['posts'])],
        leading_identical_requests=matched,request_equality=sends,delivery_equality=deltas,
        delivery_counts=[len(events),len(other)],same_all_deliveries=events==other,
        same_ordered_delivery_content=ordered(events,other,fields),
        identical_terminal_wire=equal(ar.get('terminal') or {},br.get('terminal') or {},
                                      'final_model_response_sha256'))


def open_run(root,name):
    check(re.fullmatch('[a-z][a-z0-9_]{0,36}',name),'name')
    out=root/'ft25'/name
    if name.startswith('mix_'):
        from summary_v3 import run as audit
    else:
        audit=run
    report=audit(root,name)
    legacy={'baseline_ab':'failure_ab','baseline_ba':'failure_ba'}
    receipt=out.with_name(legacy.get(name,name)+'.json')
    check(report==decode(receipt.read_bytes()),'different earlier readback')
    folder=out/'runs'/decode((out/'finish').read_bytes())['application']
    raw={}
    events=[decode(s) for s in (out/'timeline').read_bytes().splitlines()]
    metrics={}
    for key in PUBLISHED:
        file=folder/('native-'+key+'.json')
        raw[key]=decode(file.read_bytes())
        item=report['cases'][key]
        metrics[key]=dict(native_receipt=pin(file),single_receipt=pin(folder/('single-'+key+'.json')),
            complete=item['outcome']['complete_investigation'],
            phases=timing([e for e in events if e['case']==key],item))
    return raw,dict(file=pin(receipt),stamp=report['stamp'],mode=report['mode'],
                    order=report['order'],cases=metrics)


def main(root,names):
    check(names and len(names)==len(set(names)),'missing or repeated run')
    series={}
    comparisons={}
    first={}
    for name in names:
        current,index=open_run(root,name)
        series[name]=index
        if not first:
            first=current
        else:
            comparisons[name]={k:compare(first[k],current[k]) for k in PUBLISHED}
    return dict(baseline=names[0],series=series,comparisons_to_first=comparisons,
                formal_verification=None,adoptions=0)


if __name__=='__main__':
    print(encode(main(Path(sys.argv[1]),sys.argv[2:])))
