"""M22 reverse mixed series. Publish scoped costs and aliases, never process metadata."""
from collections import Counter
import json
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
import mixed_report
from interaction_report import identity
from paired_trials import sample
from panel_public import M22, SUPERVISOR
from vector_public import ARCHIVE, METER, digest, select
from worker import EMBED, FIRST, QWEN, check, decode, encode, sha

OLD = 'f299ae50a145b07cfe014844da09f2ba819a5ccb426726522d500fee8a6923f9'
ARMS = ('mix20_serial', 'mix20_resident', 'mix21_resident', 'mix21_serial')
LANES = ('chat', 'lookup', 'pair', 'index')
CLOCKS = ('host_ms', 'queue_ms', 'elapsed_ms', 'prepare_ms', 'arrived_ms', 'released_ms')
PER_JOB = ('session', 'job', 'turn', 'lane', 'input', 'issuer')
STATIC = ('role', 'weight', 'server', 'archive', 'build', 'params', 'slots', 'context', 'threads')
TIMING = ('cache_n', 'prompt_n', 'prompt_ms', 'predicted_n', 'predicted_ms')


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False)


def equal(actual, expected, reason):
    check(canonical(actual) == canonical(expected), reason)


def reference():
    raw = (BASE/'evidence/mixed20.json').read_bytes()
    check(sha(raw) == OLD, 'different initial arms')
    return decode(raw)


def profiles(old):
    fixed = {}
    for v in old:
        for w in v['workers'].values():
            role = w['role']
            identity(w, role)
            row = {k: w[k] for k in STATIC}
            check(row['archive'] == ARCHIVE and fixed.setdefault(role, row) == row,
                  'ambiguous profile')
    check(set(fixed) == {QWEN, EMBED, *FIRST}, 'model coverage')
    return fixed


def stable(row):
    return {k: row[k] for k in PER_JOB}


def verify_time(row):
    record = select(row, CLOCKS)
    check(abs(record['released_ms']-record['arrived_ms']+record['prepare_ms']-record['host_ms']) < 1e-5
          and record['host_ms'] >= record['elapsed_ms'] >= record['queue_ms'], 'host interval')
    return record


def response(role, leg, w, item):
    check(type(leg['generation']) is int and leg['request'] == item['input']
          and w['role'] == role and type(leg['start_ns']) is type(leg['end_ns']) is int
          and 0 < leg['start_ns'] < leg['end_ns']
          and abs((leg['end_ns']-leg['start_ns'])/1e6-leg['ms']) < 1e-5, 'native interval or binding')
    out = dict(worker=leg['generation'], response=digest(leg['response']), **select(leg, ('ms',)))
    if role == QWEN:
        timing = select(leg['timings'], TIMING)
        u, b = leg['usage'], leg['budget']
        check(timing['cache_n'] == u['prompt_tokens_details']['cached_tokens'] == 0
              and timing['prompt_n'] == u['prompt_tokens'] == b['rendered']
              and timing['predicted_n'] == u['completion_tokens']
              and u['total_tokens'] == timing['prompt_n']+timing['predicted_n']
              and b['rendered']+b['reserved'] <= b['window'] == 32768, 'chat usage')
        out.update(timings=timing, rendered=digest(b['prompt_sha256']),
                   **select(leg, ('preflight_ms',)))
    if role == EMBED:
        counts = leg['input_counts']
        check(len(counts) == 6 and all(type(n) is int and 0 < n <= 8192 for n in counts),
              'embedding coverage')
        out.update(input_counts=counts, **select(leg, ('preflight_ms',)))
    return out


def observe(arm, baseline, fixed):
    pin = arm['pin']
    equal(pin['code'], baseline['pin']['code'], 'different code')
    check(arm['name'] in ARMS and arm['mode'] == arm['name'].split('_')[1]
          and pin['args'] == [arm['mode']] and pin['code']['ft-lab'] == SUPERVISOR
          and pin['returncode'] == pin['meter']['exit'] == pin['meter']['survivors']
          == pin['memory_events']['oom'] == pin['memory_events']['oom_kill'] == 0,
          'failed attempt')
    births, workers = set(), []
    for generation, w in sorted(arm['workers'].items(), key=lambda item: int(item[0])):
        identity(w, w['role'])
        equal({k: w[k] for k in STATIC}, fixed[w['role']], 'changed worker')
        check(generation == str(len(workers)+1) and type(w['pid']) is int and w['pid'] > 0
              and type(w['birth']) is str and w['birth'].isdecimal() and int(w['birth']) > 0,
              'generation')
        births.add((w['pid'], w['birth']))
        workers.append(dict(role=w['role'], generation=int(generation),
                            **select(w, ('verify_ms', 'load_ms', 'peak_kib'))))
    check(len(births) == len(workers) == arm['starts'], 'reused worker identity')
    rows, seen, intervals = [], set(), []
    control = {v['job']: v for v in baseline['receipts']}
    for item in arm['receipts']:
        ref = control[item['job']]
        equal(stable(item), stable(ref), 'changed request, authority or position')
        check(item['job'] not in seen and type(item['correct']) is bool
              and item['status'] == 'ok' and item['rust_dispatch'] is True,
              'incomplete mixed arm, preserve first failure before any follow-up')
        seen.add(item['job'])
        legs = item['legs']
        check(set(legs) == set(ref['legs']), 'different worker roles')
        calls = {}
        for role, leg in legs.items():
            n = leg['generation']
            check(type(n) is int and 1 <= n <= len(workers), 'unknown generation')
            calls[role] = response(role, leg, workers[n-1], item)
            intervals.append((leg['start_ns'], leg['end_ns']))
        obs = dict(job=item['job'], lane=item['lane'], request=digest(item['input']), legs=calls,
                   correct=item['correct'], **verify_time(item))
        if item['lane'] == 'chat':
            check(0 < item['first_ms'] <= item['host_ms'], 'provisional interval')
            obs.update(answer=digest(item['answer']), **select(item, ('first_ms',)))
        if item['lane'] in ('lookup', 'index'):
            obs.update(vectors=digest(item['vector_sha']), rank_digest=sha(encode(item['ranks']).encode()))
        rows.append(obs)
    ordered = sorted(intervals)
    check(all(end <= start for (_, end), (start, _) in zip(ordered, ordered[1:])), 'unexpected overlap')
    equal([v['job'] for v in rows], [v['job'] for v in baseline['receipts']], 'service order')
    check(len(seen) == arm['offered'] == arm['success'] == 12 and len(ordered) == 14
          and not arm['timeouts'] and arm['pending_at_close'] == 0
          and sum(v['correct'] for v in rows) == arm['correct'], 'denominator')
    equal(arm['fairness'], baseline['fairness'], 'different service share')
    check([v['job'] for v in rows if not v['correct']] == arm['wrong_or_missing'], 'lost failure')
    meter = select(pin['meter'], (*METER, 'immediate_survivors'))
    pressure = select(pin['memory_events'], ('max', 'oom', 'oom_kill'))
    check(meter['arm_wall_ms'] >= rows[-1]['released_ms']
          and meter['cpu_s'] == arm['cpu_s'] and meter['arm_wall_ms'] == arm['wall_ms'], 'meter mismatch')
    return dict(name=arm['name'], receipts=digest(pin['receipts']), workers=workers, meter=meter,
                pressure=pressure, rows=rows, timeouts=arm['timeouts'], index_share=arm['fairness']['jain'],
                eligible_skips=arm['fairness']['skipped_eligible_max'], drain_ms=arm['drain_ms'])


def summary(group):
    entries = [x for arm in group for x in arm['rows']]
    workers = [w for arm in group for w in arm['workers']]
    served = sum(x['correct'] for x in entries)
    wall = sum(arm['meter']['arm_wall_ms'] for arm in group)
    cpu = sum(arm['meter']['cpu_s'] for arm in group)
    def timing(key, data):
        return sample(round(x[key], 3) for x in data)
    lanes = {}
    for k in LANES:
        rows = [x for x in entries if x['lane'] == k]
        lanes[k] = dict(offers=len(rows), correct=sum(x['correct'] for x in rows),
                        queue_ms=timing('queue_ms', rows), terminal_ms=timing('host_ms', rows))
        if k == 'chat':
            lanes[k].update(first_ms=timing('first_ms', rows),
                            totals={f: round(sum(x['legs'][QWEN]['timings'][f] for x in rows), 6)
                                    for f in TIMING})
    return dict(offers=len(entries), correct=served, wall_ms=round(wall, 3), cpu_s=round(cpu, 6),
                correct_per_min=round(served*60000/wall, 4),
                cpu_s_per_correct=round(cpu/served, 4) if served else None,
                timeouts=sum(arm['timeouts'] for arm in group),
                all_queue_ms=timing('queue_ms', entries), pooled_terminal_ms=timing('host_ms', entries),
                launches=dict(Counter(w['role'] for w in workers)),
                verify_ms=round(sum(w['verify_ms'] for w in workers), 3),
                load_ms=round(sum(w['load_ms'] for w in workers), 3),
                max_events=sum(arm['pressure']['max'] for arm in group),
                peak_tree_kib=max(arm['meter']['sampled_tree_kib'] for arm in group), lanes=lanes)


def compare(control, trial):
    result = Counter()
    for left, right in zip(control['rows'], trial['rows'], strict=True):
        key = left['lane']
        check((left['request'], key, left['job']) == (right['request'], right['lane'], right['job']),
              'different offer')
        result['correctness_changes'] += left['correct'] != right['correct']
        result['answer_changes'] += left.get('answer') != right.get('answer')
        result['vector_changes'] += left.get('vectors') != right.get('vectors')
        result['ranking_changes'] += left.get('rank_digest') != right.get('rank_digest')
        for role, first in left['legs'].items():
            next_call = right['legs'][role]
            result[role+'_response_changes'] += first['response'] != next_call['response']
            result['rendered_changes'] += first.get('rendered') != next_call.get('rendered')
            result['embedding_token_changes'] += first.get('input_counts') != next_call.get('input_counts')
            old, new = first.get('timings', {}), next_call.get('timings', {})
            result['chat_token_changes'] += any(old.get(k) != new.get(k) for k in
                                                ('prompt_n', 'cache_n', 'predicted_n'))
    return dict(result)


def verify_closed(dev, initial_only=False):
    baseline = reference()
    names = ARMS[:2] if initial_only else ARMS
    rows = [mixed_report.report(dev, n) for n in names]
    # Worker generation numbers were dictionary keys before the original JSON export.
    rows = decode(json.dumps(rows, allow_nan=False).encode())
    equal(rows[:2], baseline, 'prior receipts changed')
    fixed = profiles(baseline)
    arms = [observe(a, baseline[0], fixed) for a in rows]
    check(len({r['receipts'] for r in arms}) == len(arms), 'repeated receipt')
    checks = {r['name']: compare(arms[0], r) for r in arms[1:]}
    if initial_only:
        return dict(control=OLD, initial_only=True, matched=len(arms), changes=checks)
    return dict(version='ft25-mixed-queue/1', candidate=M22, supervisor=SUPERVISOR,
                first_order=OLD, active_files=baseline[0]['pin']['code'], workers=fixed,
                comparisons_to_first_serial=checks, attempts=arms,
                strategies=dict(serial=summary([arms[0], arms[3]]),
                                resident=summary([arms[1], arms[2]])),
                measured_financial_write=None, recorded_adoptions=0)


if __name__ == '__main__':
    mode, dev = sys.argv[1:]
    check(mode in ('prior', 'all'), 'operation')
    print(json.dumps(verify_closed(Path(dev), mode == 'prior'), sort_keys=True, indent=2))
