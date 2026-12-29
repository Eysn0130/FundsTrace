"""Post-run scorer. No inference imports this module or receives its oracle."""
from collections import Counter
import json
import math
from pathlib import Path
import sys
from truth import independent
from driver import binding,scope
from worker import FIRST, check, choice, decode, encode, sha, stage

RAW_CUT = .75
CARRIED = RAW_CUT*math.exp(1.35)/(RAW_CUT*math.exp(1.35)+1-RAW_CUT)
SERVER = '522b326d16d96db471d5a9d511c7a4b43efa08ae49204205444e291080fd9720'


def dist(xs):
    s = sorted(xs)
    return {p:round(s[math.ceil(q*len(s))-1],3) for p,q in [('p50',.5),('p95',.95)]} if s else {}


def gate(a,b,t=RAW_CUT):
    check(type(t) in (float,int) and 0<t<=1, 'threshold')
    x,y = a['confidence'],b['confidence']
    if not all(type(v) in (float,int) and 0<=v<=1 for v in [x,y]):
        return 'invalid'
    if a['choice']!=b['choice']:
        return 'disagree'
    if a['choice']=='unknown':
        return 'weak_abstain' if min(x,y)<t else 'abstain'
    return 'weak' if min(x,y)<t else 'proposal'


def freeze_check(root):
    packets=decode((root/'input').read_bytes())
    labels=decode((root/'oracle').read_bytes())
    check(len(packets)==len(labels) and len(packets)%2==0,'denominator')
    ids=set()
    totals=Counter()
    for i,(packet,entry) in enumerate(zip(packets,labels)):
        x=decode(packet)
        src=decode(x['state'])
        correct,subtotal=independent(src)
        check(entry==dict(request=sha(packet.encode()),answer=correct,totals=subtotal), 'oracle')
        opts=list(x['questions']['choice']['criteria'])
        check(set(opts)=={'unknown',*(r['id'] for r in src['rows'])},'missing rival')
        if i%2==0:
            for r in src['rows']:
                check(r['id'] not in ids, 'repeated record')
                ids.add(r['id'])
                totals[r['ccy']]+=int(r['amount'].replace('.',''))
            state,ordered=x['state'],opts
        else:
            check(x['state']==state and opts==ordered[::-1],'reversal')
    return packets,labels,dict(records=len(ids),totals_minor_units=dict(totals),currency_scale=2,
        tasks=len(packets)//2,packets=len(packets),must_abstain=sum(e['answer']=='unknown' for e in labels),
        inputs_sha256=sha((root/'input').read_bytes()),truth_sha256=sha((root/'oracle').read_bytes()))


def judge_profile(threads):
    fixed=('--host 127.0.0.1 --offline --no-webui --no-slots --parallel 1 '
           '--no-cache-prompt --cache-ram 0 --ctx-checkpoints 32 --fit off '
           '--ctx-size 8192 --gpu-layers 0 --device none --log-disable '
           '--batch-size 8192 --ubatch-size 8192')
    return sha(encode(['--threads',str(threads),*fixed.split()]).encode())


def read_run(path,packets,labels,*,reversals=True,attested=False):
    check(len(packets)==len(labels)>0 and (not reversals or len(packets)%2==0),'packet denominator')
    rows=[decode(line) for line in path.read_bytes().splitlines()]
    foot=rows.pop()
    wall=foot['elapsed_ms']
    rust='binary' in foot
    workers={}
    calls=[]
    host=[]
    elapsed=[]
    q=[]
    overlap=[]
    if rust:
        status=rows.pop()['workers']
        check(status['active'] is None and len(status['workers'])==2 and status['starts']==2,'worker count')
        check(len(rows)==len(packets),'missing result')
    else:
        for role in FIRST:
            workers[role]=rows.pop(0)['ready']
        check(len(rows)==len(packets)*2,'missing leg')
    model={i['id']:i['sha256'] for i in stage.manifest()}
    decisions={r:[] for r in FIRST}
    for i,(p,truth) in enumerate(zip(packets,labels)):
        if rust:
            row=rows[i]
            check(row['i']==i and row['id']==row['epoch']==i+1 and row['rust_dispatch'] is True
                  and row['status']=='ok' and row['reuse'] is False and set(row['legs'])==set(FIRST),'dispatch')
            if attested or 'scope_digest' in row or 'input_digest' in row:
                check(row['input_digest']==truth['request'] and
                      row['scope_digest']==binding(scope(1,case=i//2+1,epoch=i+1)), 'issuer binding')
            q.append(row['queue_ms'])
            elapsed.append(row['elapsed_ms'])
        pair=[]
        for j,role in enumerate(FIRST):
            if rust:
                leg=row['legs'][role]
                check(leg['generation']==j+1 and workers.setdefault(role,leg['worker'])==leg['worker'],'worker changed')
                r=leg['result']
            else:
                r=rows[2*i+j]
                check(r['i']==i and r['role']==role,'order')
            w=workers[role]
            check(w['role']==role and w['pid']==r['pid'] and w['birth'].isdigit()
                  and w['weight']==model[role] and w['server']==SERVER and w['archive']==stage.ARCHIVE
                  and w['build']=='b12548-f8caa5ea3' and w['context']==8192
                  and w['params']==judge_profile(w['threads']) and w.get('slots',None if attested else 1)==1,'worker provenance')
            check(r['request']==truth['request'] and r['bytes']==len(p.encode())
                  and sha(r['raw'].encode())==r['response'],'wire provenance')
            check(r['ms']==(r['end_ns']-r['start_ns'])/1e6 and 0<r['ms']<=180000,'clock')
            a=choice(role,p,r['raw'])
            usage=decode(r['raw'])['usage']
            decisions[role].append(dict(**a,ok=a['choice']==truth['answer'],digest=r['response'],
                ms=r['ms'],peak=r['peak_kib'],tokens=usage['input_tokens']))
            pair.append(r)
        check(pair[0]['pid']!=pair[1]['pid'],'same judge process')
        source=rows[i] if rust else rows[2*i+1]
        if attested or 'host_pair_ms' in source:
            host.append(source['host_pair_ms'])
        interval=min(x['end_ns'] for x in pair)-max(x['start_ns'] for x in pair)
        overlap.append(max(0,interval)/1e6)
        calls.append((max(x['end_ns'] for x in pair)-min(x['start_ns'] for x in pair))/1e6)
    paired=foot.get('mode') in ('paired','paired13')
    check(all((v>0)==paired for v in overlap),'overlap mismatch')
    expected={'paired':[2,2],'paired13':[1,3],'serial2':[2,2],'serial1':[1,1]}.get(foot.get('mode'),[4,4])
    check([workers[r]['threads'] for r in FIRST]==expected, 'thread budget')
    votes=list(zip(*(decisions[r] for r in FIRST)))
    both=sum(a['ok'] and b['ok'] for a,b in votes)
    routed=[gate(a,b) for a,b in votes]
    wrong=[i for i,(a,b) in enumerate(votes) if routed[i]=='proposal' and not a['ok']]
    report=dict(file_sha256=sha(path.read_bytes()), wall_ms=round(wall,3),
        native_span_warm_ms=dist(calls[1:]), first_native_span_ms=round(calls[0],3),
        overlap_ms=dist(overlap),overlaps=sum(v>0 for v in overlap),
        both_correct=both,valid_per_min=round(60000*len(votes)/wall,4),
        both_correct_per_min=round(60000*both/wall,4),routing=Counter(routed),
        wrong_proposal_indices=wrong,formal_adoptions=0,unresolved=len(votes),timeouts=0,roles={})
    if host:
        check(len(host)==len(calls) and sum(host)<=wall and
              all(h>=native for h,native in zip(host,calls)),'host timing')
        check(all(0<t<=180000 for t in host),'exceeded pair limit')
        report.update(cold_pair_ms=round(host[0],3),host_pair_ms=dist(host),warm_pair_ms=dist(host[1:]),
                      pair_trace_ms=[round(v,3) for v in host])
    if not rust and 'sampled_server_rss_kib' in foot:
        check(foot['samples']>0 and foot['sampled_server_rss_kib']>2000000,'no control samples')
        report.update(sampled_server_rss_kib=foot['sampled_server_rss_kib'],samples=foot['samples'])
    if rust:
        report.update({k:foot[k] for k in ('binary','mode')})
        if 'sampled_rss_kib' in foot:
            check(foot['samples']>0 and foot['sampled_rss_kib']>2000000,'no server samples')
            report.update(sampled_rss_kib=foot['sampled_rss_kib'],samples=foot['samples'])
        else:
            report['sample_warning']='M7 /proc children unavailable. Use per-server HWM only.'
        report.update(queue_ms=dist(q),queue_trace_ms=q,cold_job_ms=round(elapsed[0],3),warm_job_ms=dist(elapsed[1:]))
    for role in FIRST:
        v=decisions[role]
        w=workers[role]
        report['roles'][role]=dict(correct=sum(x['ok'] for x in v),
            correct_indices=[i for i,x in enumerate(v) if x['ok']],
            reversal_flips=[i//2 for i in range(0,len(v),2) if v[i]['choice']!=v[i+1]['choice']] if reversals else None,
            unknown=sum(x['choice']=='unknown' for x in v),native_ms=dist(x['ms'] for x in v),
            input_tokens=sum(x['tokens'] for x in v),output_tokens=0,peak_kib=max(x['peak'] for x in v),
            worker={k:w[k] for k in ('pid','birth','threads','weight','params','server','build','context')},
            verify_ms=round(w['verify_ms'],3),load_ms=round(w['load_ms'],3),
            responses_sha256=sha(encode([x['digest'] for x in v]).encode()))
    return report,votes


def compare(ref,cur):
    check(len(ref)==len(cur),'dropped task')
    result={}
    for j,role in enumerate(FIRST):
        pairs=[(a[j],b[j]) for a,b in zip(ref,cur)]
        result[role]={key:[i for i,(a,b) in enumerate(pairs) if a[key]!=b[key]]
                      for key in ('tokens','digest','choice','confidence','probabilities','ok')}
        result[role]['max_abs_confidence']=max(abs(a['confidence']-b['confidence']) for a,b in pairs)
        result[role]['max_abs_probability']=max(abs(a['probabilities'][k]-b['probabilities'][k])
            for a,b in pairs for k in a['probabilities'])
    for cut in (RAW_CUT,CARRIED):
        result[str(cut)]=dict(route_changes=[i for i,(a,b) in enumerate(zip(ref,cur))
                                            if gate(*a,cut)!=gate(*b,cut)],
            crossings=[[i,j] for i,(a,b) in enumerate(zip(ref,cur)) for j in range(2)
                       if (a[j]['confidence']>=cut)!=(b[j]['confidence']>=cut)])
    return result


def score(root,names):
    packets,labels,summary=freeze_check(root)
    out=dict(dataset=summary,reference=names[0],runs={})
    for n,name in enumerate(names):
        arm=root/name
        if arm.is_dir():
            meter=decode((arm/'meter').read_bytes())
            check(meter['exit']==meter['survivors']==0 and meter['samples']>0,'unclean control')
            row,votes=read_run(arm/'receipts',packets,labels,attested=True)
            row['meter']=meter
        else:
            row,votes=read_run(arm,packets,labels)
        if n==0:
            ref=votes
        else:
            row['diff']=compare(ref,votes)
        out['runs'][name]=row
    return out


if __name__=='__main__':
    print(json.dumps(score(Path(sys.argv[1]),sys.argv[2:]),indent=2,allow_nan=False))
