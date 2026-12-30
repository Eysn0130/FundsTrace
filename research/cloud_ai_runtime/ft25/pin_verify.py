"""Public V12 identity, delivery, placement, accounting and trigger readback."""
from collections import Counter
from pathlib import Path
import re
import sys

import pin_panel as panel
import pin_plan as p
from pin_plan import check, digest, encode, pin, plan
import lane_controls as controls
from lane_verify import (validate_change, validate_time, validate_quality, validate_inventory,
                         costs, compare_history, fingerprint, tally, ORDER, PRESSURE, METER,
                         MS, FIRST, select)
from worker import decode

VERSION='ft25-placement-results/1'


def revision_proof(spec,revision):
    panel.validate(spec,spec['family'])
    check(panel.code(revision)==spec['sources'] and
          digest(panel.original(revision,panel.file(spec['family'])))==pin(spec),'contract')


def placement(item,events):
    k=item['position'].split('_')[0]
    control=p.name(k)
    active=k in p.MASKS
    slots=2 if control=='serial' else 3
    expected=p.MASKS[k] if active else [p.CPU]*slots
    binary=panel.BINARY if active else p.CANDIDATE if k=='two' else panel.old.BINARY
    check(item['binary']==binary and item['policy']==k
          and item['supervisor']==('V12' if active else 'V9' if k=='two' else 'M22'),'identity')
    proof=item['effective']
    total,peak=(proof[n] for n in ('total_host_ns','worst_host_ns'))
    check(type(total) is type(peak) is int and 0<peak<=total<=peak*24
          and total<=item['collection_ns'],'observer')
    counts=Counter(x['d3_generation']-1 for x in events)
    counts[0]=24
    check(set(counts)==set(range(slots)) and sum(counts.values())==48,'roster')
    for i,(row,cpus) in enumerate(zip(proof['slots'],expected,strict=True)):
        count=counts[i] if active else 0
        wanted=dict(birth=int(active),issue=count,callback=count,delivery=count,host=counts[i])
        a,b=row['least_threads'],row['most_threads']
        check(type(a) is type(b) is int and 0<a<=b and encode(row['mask'])==encode(cpus)
              and encode(row['checks'])==encode(wanted),'mask or coverage')


def common_costs(indexed,timings,spec,k):
    # The original V9 arithmetic indexes by layout. Keep the actual immutable
    # position, process, placement and binary on each record.
    layout=p.name(k)
    def pairs(data):
        return {layout+suffix:data[k+suffix] for suffix in ('_a','_b')}
    return costs(pairs(indexed),pairs(timings),spec,layout)


def recompute(report,spec):
    check(report['version']==VERSION and report['commitment']==pin(spec)
          and report['time_fields']==list(ORDER) and spec['family'] in p.SETS
          and spec['registration']==panel.PROGRAM and spec['control']==p.CANDIDATE
          and spec['executable']==panel.BINARY and spec['candidate']==panel.SOURCE
          and spec['receipt']==panel.RECEIPT and spec['reference']==panel.old.BINARY,'cohort')
    validate_inventory(report['inventory'], spec['inventory'])
    source = report['original']
    check(pin(source) == spec['source_audit'] and source['scale'] == 2 and
          sum(tally(v,200) for v in source['counts'].values()) == source['originals'] and
          all(type(k) is str and re.fullmatch('[A-Z]{3}', k) for k in source['counts']) and
          tally(source['abstention_packets']) % 2 == 0 and
          source['counts'].keys() == source['minor'].keys() and
          all(type(v) is str and re.fullmatch('[0-9]{1,24}',v) for v in source['minor'].values()), 'source')
    arms = report['positions']
    check([a['position'] for a in arms] == spec['positions'] == p.positions()
          and len(arms)*24 == spec['offers'] == 336, 'positions')
    indexed, timings = {}, {}
    for key in ('stamp', 'measurement', 'process'):
        check(len({fingerprint(a[key]) for a in arms}) == len(arms), 'reused receipt')
    width = len(plan()['schedules'][spec['family']][0])
    for a in arms:
        name = a['position']
        mode = p.name(name.split('_')[0])
        conf = plan()['profiles'][mode]
        indexed[name] = a
        check(len(a['workers']) == conf['copies']+1, 'roster')
        for slot, w in enumerate(a['workers']):
            fingerprint(w['process'])
            check(w['profile'] == controls.profile(FIRST[int(slot>0)], conf['d3' if slot else 'd1']),
                  'wrong server')
            select(w, ('load_ms', 'verify_ms', 'peak_kib'))
        m = select(a['meter'], METER)
        events = select(a['pressure'], PRESSURE)
        check(m['exit'] == m['survivors'] == events['oom'] == events['oom_kill'] == 0
              and type(a['collection_ns']) is int and a['collection_ns'] >= m['arm_wall_ms']*MS
              and type(a['readback_cpu_ns']) is int and a['readback_cpu_ns'] > 0
              and m['samples'] > 0 and m['arm_wall_ms'] > 0 and m['cpu_s'] > 0
              and m['sampled_tree_kib'] >= m['sampled_servers_kib'] > 2000000
              and type(a['readback_ns']) is int and a['readback_ns'] > 0
              and type(a['teardown_ns']) is int and a['teardown_ns'] > 0, 'process evidence')
        extra = a['min_reserve_extra_mib']
        check(extra is None if conf['supervisor'] == 'M22' else type(extra) is int and extra >= 0, 'admission')
        timings[name] = validate_time(a['times'],mode,width)
        duration = sum(max(v['verified'] for v in timings[name][i:i+width]) for i in range(0,24,width))
        check(duration+a['teardown_ns'] <= m['arm_wall_ms']*MS, 'unpaid time')
        check(len({w['process'] for w in a['workers']}) == len(a['workers']), 'duplicate process')
        validate_quality(a['quality'],source)
        placement(a,timings[name])
    same = {name:True for name in p.MODES}
    for record,(left,right) in zip(report['comparisons'], p.comparisons(), strict=True):
        check(record['left'] == left and record['right'] == right, 'comparison')
        exact = validate_change(record['diff'], indexed[left], indexed[right])
        for role, key in zip(FIRST, ('d1_tokens','d3_tokens'), strict=True):
            changes = sum(u[key] != v[key] for u,v in zip(timings[left],timings[right], strict=True))
            check(changes == record['diff']['roles'][role]['tokens'], 'token count')
        if 'serial_a' in (left,right):
            other=left if right=='serial_a' else right
            same[other.split('_')[0]] &= exact
    modes={k:common_costs(indexed,timings,spec,k) for k in p.MODES}
    history=compare_history(arms,spec)
    earlier_ok=history is None or all(all(x) for x in history['exact'].values())
    immediate=sum(tally(a['meter']['immediate_survivors'],100) for a in arms)
    pressure=sum(sum(a['pressure'].values()) for a in arms)
    leads=p.qualifies(modes,same) if earlier_ok and not immediate and not pressure else []
    prior=None
    if spec['family']=='fresh':
        previous=decode(panel.file('development').with_name('ft25_pin_development.json').read_bytes())
        check(pin(previous)==spec['approval'],'prior confirmation')
        prior=previous['summary']['confirmation_families']
    return dict(modes=modes,earlier_development=history,both_visits_exact_vs_first_serial=same,
                confirmation_families=leads,previous_leads=prior,
                confirmed_families=None if prior is None else [k for k in prior if k in leads],
                immediate_survivors=immediate,pressure_events=pressure,adoption_authority=False,
                formal_adoptions=0,settlements=0,financial_write_measured=None,business_verification=None)


def validate(raw,marker):
    report,spec=decode(raw),decode(marker)
    check(pin(report)==digest(raw) and pin(spec)==digest(marker),'encoding')
    revision_proof(spec,report['checkout'])
    summary=recompute(report,spec)
    check(encode(summary)==encode(report['summary']),'summary')
    return summary


if __name__=='__main__':
    source,expected,file,bound,revision=sys.argv[1:]
    raw=Path(source).read_bytes()
    marker=Path(file).read_bytes()
    check(decode(raw)['checkout']==revision and digest(raw)==fingerprint(expected)
          and digest(marker)==fingerprint(bound),'pins')
    print(encode(validate(raw,marker)))
