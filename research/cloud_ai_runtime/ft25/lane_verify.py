"""Read the public V9 projection. Model outputs and semantic labels never required."""
from collections import Counter
import math
from pathlib import Path
import re
import sys

import lane_panel as panel
from lane_plan import check, digest, encode, plan, PROFILES
import lane_controls as controls
from lane_results import CUTS, FIELDS, MS, ORDER, PRESSURE
from lane_panel import METER, select
from worker import FIRST, decode

VERSION = 'ft25-first-queue-results/1'


def pairs():
    out = []
    for right in plan()['positions']:
        mode, visit = right.split('_')
        i = PROFILES.index(mode)
        for left in ('serial_a', 'serial_'+visit, mode+'_a', PROFILES[max(0,i-1)]+'_'+visit):
            if left != right and (left,right) not in out:
                out.append((left,right))
    return out


def fingerprint(v):
    check(isinstance(v, str) and re.fullmatch('[a-f0-9]{64}', v) and v != '0'*64, 'hash')
    return v


def tally(v, bound=24):
    check(type(v) is int and 0 <= v <= bound, 'count')
    return v


def distribution(values):
    values = sorted(values)
    if not values:
        return None
    n = len(values)
    return dict(n=n, p50=round(values[(n-1)//2]/MS, 3),
        p95=round(values[math.ceil(n*.95)-1]/MS, 3) if n>=20 else None,
        maximum=round(values[-1]/MS, 3))


def validate_time(rows, mode, width):
    conf = plan()['profiles'][mode]
    fields = tuple(ORDER)
    control = conf['supervisor'] == 'M22'
    check(len(rows) == 24 and width in (3, 6), 'denominator')
    pool = []
    for start in range(0, len(rows), width):
        last = {}
        previous = [0,0]
        terminal = 0
        wave = []
        for v in rows[start:start+width]:
            event = dict(zip(fields, v, strict=True))
            check(all(type(value) is int and value >= 0 for k,value in event.items() if k != 'queue'),
                  'clock or token type')
            got, verified, rank, a, b, c, d, gen, x, y, queue, com1, com3 = v
            check(1 <= rank <= width and 1 <= x <= 8192 and 1 <= y <= 8192 and
                  2 <= gen <= conf['copies']+1 and max(b,d) <= got <= verified < 180_000*MS
                  and previous[0] <= com1 <= a < b and previous[1] <= com3 <= c < d
                  and a >= last.get(1,0) and c >= last.get(gen,0), 'time order')
            if control:
                check(type(queue) is int and 0 <= queue <= min(a,c) and com1 == com3, 'control queue')
            else:
                check(queue is None and com1 >= last.get(1,0) and com3 >= last.get(gen,0),
                      'role FIFO')
            if conf['wait_pair']:
                check(min(a,c) >= terminal, 'missing barrier')
            if mode == 'serial':
                check(b <= c, 'serial overlap')
            previous = [com1, com3]
            last[1], last[gen], terminal = b,d,max(b,d)
            wave.append(event)
        ordered = sorted(wave,key=lambda r:r['rank'])
        check([e['rank'] for e in ordered] == list(range(1,width+1)) and
              all(i['verified'] <= j['received'] for i,j in zip(ordered,ordered[1:])), 'delivery order')
        for i,event in enumerate(wave,1):
            pool.append(dict(event, cold=start == 0, owner=i))
    return pool


def validate_quality(q, original):
    both = tally(q['both'])
    native = [tally(v) for v in q['correct']]
    check(len(native) == 2 and sum(native)-24 <= both <= min(native) and
          tally(q['no_unique']) == original['abstention_packets'] and
          tally(q['both_unknown']) <= min(both, q['no_unique']) and
          both-q['both_unknown'] <= 24-q['no_unique'], 'correctness counts')
    check(len([tally(v,12) for v in q['reversal_flips']]) == 2 and
          len([fingerprint(v) for v in q['role_response_order']]) == 2 and
          set(q['thresholds']) == set(map(str,CUTS)), 'quality profile')
    for g in q['thresholds'].values():
        c = g['counts']
        check(set(c) <= {'disagree','weak_abstain','abstain','weak','proposal'}
              and sum(map(tally,c.values())) == 24 and tally(g['verified_proposals']) <= both
              and tally(g['incorrect_proposals']) <= 24-both and
              tally(g['mandatory_errors']) <= min(g['incorrect_proposals'], q['no_unique']) and
              g['verified_proposals']+g['incorrect_proposals'] == c.get('proposal',0), 'route')


def validate_change(record, reference, other):
    a,b = reference['quality'],other['quality']
    check(tally(record['lost']) <= a['both'] and tally(record['gained']) <= b['both']
          and b['both']-a['both'] == record['gained']-record['lost'], 'loss')
    exact = not record['lost'] and not record['gained']
    for i, name in enumerate(FIRST):
        detail = record['roles'][name]
        check((tally(detail['digest']) == 0) ==
              (a['role_response_order'][i] == b['role_response_order'][i]), 'ordered response')
        for key in FIELDS:
            check(tally(detail[key]) <= detail['digest'], 'changed bytes')
            exact = exact and not detail[key]
        for key in ('max_abs_confidence','max_abs_probability'):
            check(type(detail[key]) in (int,float) and 0 <= detail[key] <= 1, 'metric')
    for cut in map(str,CUTS):
        stats = record['thresholds'][cut]
        routes = tally(stats['route_changes'])
        crossings = tally(stats['crossings'],48)
        if routes == 0:
            check(a['thresholds'][cut]['counts'] == b['thresholds'][cut]['counts'], 'changed routing')
        check(crossings <= sum(r['confidence'] for r in record['roles'].values()) and
              routes <= crossings+sum(r['choice'] for r in record['roles'].values()), 'inconsistent route')
        exact = exact and routes == crossings == 0
    if exact:
        check(encode(a) == encode(b), 'changed quality')
    return exact


def concurrency(pool, width):
    same = overlap = active_ns = 0
    maximum = 0
    for start in range(0,len(pool),width):
        edge = []
        for i,r in enumerate(pool[start:start+width]):
            x,y,z,w = [r[k] for k in ('d1_begin','d1_end','d3_begin','d3_end')]
            same += int(min(y,w)>max(x,z))
            for a,b in ((x,y),(z,w)):
                edge.extend([(a,1,i),(b,-1,i)])
        active = Counter()
        prev = 0
        for t, amount, index in sorted(edge):
            owners = sum(n>0 for n in active.values())
            if owners > 1:
                overlap += t-prev
            if owners:
                active_ns += t-prev
            active[index] += amount
            maximum = max(maximum, sum(active.values()))
            prev = t
        check(all(v == 0 for v in active.values()), 'unfinished')
    return dict(same_pair_overlaps=same, distinct_owners_ms=round(overlap/MS,3),
                native_busy_ms=round(active_ns/MS,3), simultaneous_calls=maximum)


def costs(positions, timings, spec, mode):
    schedule = plan()['schedules'][spec['family']]
    width = len(schedule[0])
    names = [mode+s for s in ('_a','_b')]
    arms = [positions[k] for k in names]
    data = [v for name in names for v in timings[name]]
    check(len(data) == 48, 'pairs')
    child = sum(a['meter']['cpu_s'] for a in arms)
    count = sum(a['quality']['both'] for a in arms)
    wall = sum(a['meter']['arm_wall_ms'] for a in arms)
    read = sum(a['readback_ns'] for a in arms)
    prepare = spec['prep_ns']*2
    collection = sum(a['collection_ns'] for a in arms)
    charged = (collection+prepare+read)/MS
    observer_cpu = (sum(a['readback_cpu_ns'] for a in arms)+2*spec['prep_cpu_ns'])/(1000*MS)
    def stream(key):
        return [r[key] for r in data]
    def dist(key):
        return distribution(stream(key))
    def rate(a):
        duration = (a['collection_ns']+a['readback_ns']+spec['prep_ns'])/MS
        return round(a['quality']['both']*60000/duration,6)
    roles = {}
    for i, role in enumerate(FIRST):
        key = 'd1' if i == 0 else 'd3'
        workers = [w for arm in arms for w in arm['workers'] if w['profile']['role'] == role]
        roles[role] = dict(correct=sum(a['quality']['correct'][i] for a in arms),
            tokens=sum(stream(key+'_tokens')), output_tokens=0, starts=len(workers),
            verify_ms=round(sum(w['verify_ms'] for w in workers),3),
            load_ms=round(sum(w['load_ms'] for w in workers),3),
            reversal_flips=sum(a['quality']['reversal_flips'][i] for a in arms),
            arrival_to_issue_ms=dist(key+'_issue'), arrival_to_native_ms=dist(key+'_begin'),
            native_ms=distribution(r[key+'_end']-r[key+'_begin'] for r in data))
    gates = {}
    for cut in map(str,CUTS):
        values = [v['quality']['thresholds'][cut] for v in arms]
        combined = sum((Counter(x['counts']) for x in values), Counter())
        gates[cut] = dict(routes=dict(combined), **{key:sum(x[key] for x in values)
            for key in ('verified_proposals', 'incorrect_proposals','mandatory_errors')})
    owners = []
    for owner in range(1,width+1):
        rows = [r for r in data if r['owner'] == owner]
        check(len(rows) == len(data)//width, 'owner losses')
        owners.append(dict(offers=len(rows), delivery_ms=distribution(r['verified'] for r in rows),
            overtaken=max(max(0,r['rank']-owner) for r in rows)))
    load = concurrency(data,width)
    check(load['simultaneous_calls'] <= 1+plan()['profiles'][mode]['copies']
          and (not plan()['profiles'][mode]['wait_pair'] or load['distinct_owners_ms'] == 0), 'parallelism')
    return dict(offered=len(data), completed=len(data), denied=0, timeouts=0,
        both_correct=count, expected_abstentions=sum(a['quality']['no_unique'] for a in arms),
        both_unknown=sum(a['quality']['both_unknown'] for a in arms), thresholds=gates,
        namespace_wall_ms=round(wall,3), collection_ms=round(collection/MS,3),
        readback_ms=round(read/MS,3), prep_ms=round(prepare/MS,3),
        cleanup_ms=round(sum(a['teardown_ns'] for a in arms)/MS,3),
        charged_ms=round(charged,3), both_correct_per_min=round(count*60000/charged,6),
        rates_per_visit=[rate(a) for a in arms], child_cpu_s=round(child,6),
        prep_and_read_cpu_s=round(observer_cpu,6), cpu_s=round(child+observer_cpu,6),
        cpu_s_per_both_correct=round((child+observer_cpu)/count,6) if count else None,
        peak_tree_kib=max(a['meter']['sampled_tree_kib'] for a in arms),
        peak_anon_kib=max(a['meter']['sampled_anon_kib'] for a in arms),
        pressure_events=sum(a['pressure']['max'] for a in arms),
        min_reserve_extra_mib=min((a['min_reserve_extra_mib'] for a in arms
                                  if a['min_reserve_extra_mib'] is not None), default=None),
        owners=owners, concurrency=load, roles=roles,
        first_judge_ms=distribution(min(r['d1_end'],r['d3_end']) for r in data),
        host_verified_ms=dist('verified'), arrival_to_first_native_ms=distribution(
            min(r['d1_begin'],r['d3_begin']) for r in data),
        verification_ms=distribution(r['verified']-r['received'] for r in data),
        control_queue_ms=distribution(r['queue'] for r in data if r['queue'] is not None),
        cold_wave_ms=distribution(r['verified'] for r in data if r['cold']),
        warm_wave_ms=distribution(r['verified'] for r in data if not r['cold']))


def validate_inventory(entries, expected):
    check(panel.pin(entries) == expected and len(entries) == 24, 'input manifest')
    requests, sources = set(), set()
    for i, item in enumerate(entries):
        request, source, choices = [fingerprint(item[k]) for k in ('request','source','ordered_choices')]
        check(request not in requests and 0 < tally(item['size'],131072) and
              2 <= tally(item['alternatives'],131072), 'size or duplicate')
        requests.add(request)
        if i % 2:
            a = entries[i-1]
            check(source == a['source'] and choices != a['ordered_choices'] and
                  item['alternatives'] == a['alternatives'] and item['size'] == a['size'], 'reverse')
        else:
            check(source not in sources, 'duplicate source')
            sources.add(source)


DEVELOPMENT = '62aad1b8fc894bcfa059d4f52c834c9b504e6d6e600f07e0d2e0649589c1aa29'


def historical():
    """Only the pre-optimization development population has earlier answers."""
    raw = (panel.BASE/'evidence/judges-dev.json').read_bytes()
    check(digest(raw) == DEVELOPMENT, 'frozen baseline')
    record = decode(raw)
    dataset = record['dataset']
    check(dataset['inputs_sha256'] == panel.DEV_INPUT and dataset['truth_sha256'] == panel.DEV_ORACLE
          and record['reference'] == 'control' and dataset['packets'] == 24, 'prior population')
    runs = record['runs']
    refs = []
    for name in ('control', 'serial2', 'paired', 'rust_serial'):
        run = runs[name]
        refs.append(dict(both=run['both_correct'],
                         correct=[run['roles'][k]['correct'] for k in FIRST],
                         roles=[fingerprint(run['roles'][k]['responses_sha256']) for k in FIRST]))
    check(all(ref == refs[0] for ref in refs), 'unstable historical reference')
    return refs[0]


def compare_history(arms, spec):
    if spec['family'] == 'fresh':
        return None
    reference = historical()
    matches = {}
    for arm in arms:
        q = arm['quality']
        roles = [x == y for x,y in zip(reference['roles'],q['role_response_order'], strict=True)]
        if all(roles):
            check(q['both'] == reference['both'] and q['correct'] == reference['correct'], 'wrong labels')
        matches[arm['position']] = roles
    return dict(archive=DEVELOPMENT, ordered_roles=list(FIRST), exact=matches)


def revision_proof(spec, revision):
    check(type(revision) is str and re.fullmatch('[a-f0-9]{40}',revision) and
          spec['family'] in panel.plan.SETS and spec['sources'] == panel.code(spec['launcher']),
          'checkout')
    path = panel.BASE/'evidence'/('ft25_lanes_'+spec['family']+'_frozen.json')
    check(digest(panel.original(revision,path)) == panel.pin(spec), 'frozen revision')


def recompute(report, spec):
    check(report['version'] == VERSION and report['commitment'] == panel.pin(spec)
          and report['time_fields'] == list(ORDER) and spec['registration'] == panel.CONTROL
          and spec['reference'] == panel.BINARY and spec['candidate'] == panel.RELEASE
          and spec['executable'] == panel.EXECUTABLE and spec['receipt'] == panel.APPROVAL
          and spec['family'] in panel.plan.SETS and spec['schema'] == panel.SCHEME
          and type(spec['prep_ns']) is int and spec['prep_ns'] > 0
          and type(spec['prep_cpu_ns']) is int and spec['prep_cpu_ns'] > 0, 'profile')
    for field in ('packets','oracle','source_audit','inventory','commitment'):
        fingerprint(spec[field])
    validate_inventory(report['inventory'], spec['inventory'])
    source = report['original']
    check(panel.pin(source) == spec['source_audit'] and source['scale'] == 2 and
          sum(tally(v,200) for v in source['counts'].values()) == source['originals'] and
          all(type(k) is str and re.fullmatch('[A-Z]{3}', k) for k in source['counts']) and
          tally(source['abstention_packets']) % 2 == 0 and
          source['counts'].keys() == source['minor'].keys() and
          all(type(v) is str and re.fullmatch('[0-9]{1,24}',v) for v in source['minor'].values()), 'source')
    arms = report['positions']
    check([a['position'] for a in arms] == spec['positions'] == plan()['positions']
          and len(arms)*24 == spec['offers'] == 336, 'positions')
    indexed, timings = {}, {}
    for key in ('stamp', 'measurement', 'process'):
        check(len({fingerprint(a[key]) for a in arms}) == len(arms), 'reused receipt')
    width = len(plan()['schedules'][spec['family']][0])
    for a in arms:
        name = a['position']
        mode = name.split('_')[0]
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
    same = {name:True for name in PROFILES}
    for record,(left,right) in zip(report['comparisons'], pairs(), strict=True):
        check(record['left'] == left and record['right'] == right, 'comparison')
        exact = validate_change(record['diff'], indexed[left], indexed[right])
        for role, key in zip(FIRST, ('d1_tokens','d3_tokens'), strict=True):
            changes = sum(u[key] != v[key] for u,v in zip(timings[left],timings[right], strict=True))
            check(changes == record['diff']['roles'][role]['tokens'], 'token count')
        if left == 'serial_a':
            same[right.split('_')[0]] &= exact
    return dict(modes={name: costs(indexed,timings,spec,name) for name in PROFILES},
                both_visits_exact_vs_first_serial=same, earlier_development=compare_history(arms,spec),
                financial_write_measured=None,
                business_verification=None, adoption_authority=False, formal_adoptions=0,
                settlements=0, cpu_s_per_settlement=None)


if __name__ == '__main__':
    path, expected, file, commitment, revision = sys.argv[1:]
    raw, frozen = Path(path).read_bytes(), Path(file).read_bytes()
    check(digest(raw) == fingerprint(expected) and digest(frozen) == fingerprint(commitment), 'pin')
    report, spec = decode(raw), decode(frozen)
    check(report['checkout'] == revision and (encode(report)+'\n').encode() == raw and
          (encode(spec)+'\n').encode() == frozen, 'archive')
    revision_proof(spec,revision)
    result = recompute(report,spec)
    check(encode(result) == encode(report['summary']), 'statistics')
    print(encode(result))
