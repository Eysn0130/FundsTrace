"""V10.1 uses the original arithmetic and comparisons with a distinct source identity."""
from pathlib import Path
import sys

import qcpu_plan as plan
import qcpu_ms_box as box
from qcpu_clock import MS, whole
from qcpu_verify import (check, comparison, compatible, costs, decode, digest, encode, fingerprint,
                         match, measure, native, pin, same, select_leads)
from worker import FIRST


def launches(row):
    times=row['launches']
    check(type(times) is list and len(times)<=2,'stages')
    if row['completed']:
        check(len(times)==2,'launcher')
    for name,launch in zip(('blind','investigation'),times):
        remaining=launch['remaining_ns']
        match(launch,dict(stage=name,remaining_ns=remaining,ms=whole(remaining)))
        if row['completed']:
            phase=row[name]
            check(0 < phase['ms'] <= launch['ms'] and
                  360000*MS-remaining<=phase['total_ms']*MS,'budget')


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


def verify(report,revision):
    result=check_report(report,revision)
    for row in report['positions']:
        launches(row)
    return dict(result,whole_launches=sum(len(v['launches']) for v in report['positions']))


if __name__=='__main__':
    location,rev,expected=sys.argv[1:]
    raw=Path(location).read_bytes()
    report=decode(raw)
    check(pin(report)==expected==digest(raw),'receipt')
    print(encode(verify(report,rev)))
