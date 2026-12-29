"""V8 public readback. Recheck the signed-off file digest, identities, order and arithmetic."""
from collections import Counter
from pathlib import Path
import sys

import deadline_observe as audit
import deadline_build
from deadline_observe import MS, PRESSURE, box, digest, match, read, spec, worker
from intake_compare import distribution
from vector_public import METER, select
from worker import FIRST, check, decode, encode, sha


def namespace(revision, binary, release):
    receipt = read(spec.BASE/'evidence/ft25_deadline_build.json')
    proven = deadline_build.verify(box.M85, receipt, release)
    check(proven['identity']['sha256'] == binary, 'release')
    code = box.code(revision, binary)
    match(code, box.code(audit.M86, binary))
    return dict(schema='ft25-deadline-results/1', revision=revision, plan=box.CONTROL,
                source=box.M85, host=audit.M86, supervisor_source=box.M22, code=code,
                release=release, profiles={r: worker(r) for r in FIRST},
                measured_financial_write=None, recorded_adoptions=0)


def sample(values):
    return distribution(v/MS for v in values)


def results(group, mode):
    check(mode in ('observe', 'signal') and len(group) == 2, 'two positions')
    cycles = [r for a in group for r in a['cycles']]
    check(len(cycles) == 20, 'coverage')
    deadlines = [r['short'] for r in cycles]
    healthy = [r[k] for r in cycles for k in ('cold', 'warm')]
    for item in deadlines:
        raw = item['native_ns']
        first = min(raw, item['notice_ns']) if mode == 'signal' else raw
        check(item['reported'] == 'timeout' and 0 < raw <= item['gone_ns'] <= item['checked_ns']
              <= item['exit_ns'] and 0 < item['observer_check_ns'] <= item['notice_ns'] <= item['checked_ns']
              and item['written_ns'] < 50*MS and item['completed_legs'] in (0, 1), 'terminal order')
        match([item[k] for k in ('denial_ns', 'early', 'before_native', 'over_ns', 'outcome')],
              [first, first < 50*MS, first < raw, max(0, first-50*MS),
               'expired' if item['observer_check_ns'] >= 50*MS else 'native_timeout'])
        check(mode == 'signal' or item['callback'] is True and item['broken'] is False, 'control altered')
    for row in healthy:
        legs = row['replies']
        match([r['role'] for r in legs], list(FIRST))
        match(row['both_correct'], all(r['correct'] for r in legs))
        check(row['through_check_ns'] < 180000*MS and 0 < row['submitted_to_return_ns'] <= row['through_check_ns']
              and row['route'] in {'proposal', 'disagree', 'weak_abstain', 'abstain', 'weak'}, 'healthy')
        lo = max(r['start_ns'] for r in legs)
        hi = min(r['start_ns']+r['duration_ns'] for r in legs)
        match(row['overlap_ns'], max(0, hi-lo))
        for r in legs:
            check(r['duration_ns'] > 0 and r['start_ns']+r['duration_ns'] <= row['submitted_to_return_ns']
                  and type(r['correct']) is type(r['equal']) is bool and 0 <= r['confidence'] <= 1
                  and all(digest(r[k]) for k in ('response', 'probabilities', 'choice'))
                  and 0 < r['input_tokens'] <= 8192 and type(r['output_tokens']) is int
                  and r['output_tokens'] == 0, 'judge profile')
    wall = sum(a['meter']['arm_wall_ms'] for a in group)
    cpu = sum(a['meter']['cpu_s'] for a in group)
    correct = sum(r['both_correct'] for r in healthy)
    responses = [v for r in healthy for v in r['replies']]
    service = {k: dict(return_ms=sample(r[k]['submitted_to_return_ns'] for r in cycles),
                       checked_ms=sample(r[k]['through_check_ns'] for r in cycles),
                       queue_ms=distribution(r[k]['queue_ms'] for r in cycles),
                       overlap_ms=sample(r[k]['overlap_ns'] for r in cycles))
               for k in ('cold', 'warm')}
    return dict(offered=60, supervisors=20, worker_starts=40, healthy=len(healthy), both_correct=correct,
                timeouts=len(deadlines), routes=dict(Counter(r['route'] for r in healthy)),
                denied_before_native=sum(r['before_native'] for r in deadlines),
                earlier_than_budget=sum(r['early'] for r in deadlines), broken_pipes=sum(r['broken'] for r in deadlines),
                past_cutoff_ms=sample(r['over_ns'] for r in deadlines),
                denial_ms=sample(r['denial_ns'] for r in deadlines),
                native_ms=sample(r['native_ns'] for r in deadlines),
                reaped_ms=sample(r['gone_ns'] for r in deadlines),
                short_total_ms=sample(r['setup_ns']+r['exit_ns'] for r in deadlines),
                monitor_setup_ms=sample(r[k]['setup_ns'] for r in cycles for k in ('warm', 'short')),
                release_ms=sample(r['exit_ns'] for r in deadlines),
                wall_ms=round(wall, 3), cpu_s=round(cpu, 6), correct_per_min=round(correct*60000/wall, 6),
                cpu_s_per_correct=round(cpu/correct, 6) if correct else None,
                peak_tree_kib=max(a['meter']['sampled_tree_kib'] for a in group),
                max_events=sum(a['pressure']['max'] for a in group), service=service,
                verify_ms=round(sum(x['verify_ms'] for r in cycles for x in r['workers']), 6),
                load_ms=round(sum(x['load_ms'] for r in cycles for x in r['workers']), 6),
                drift=sum(not r['equal'] for r in responses),
                input_tokens=sum(r['input_tokens'] for r in responses), output_tokens=0)


def summary(arms, baseline):
    match([a['position'] for a in arms], list(spec.ORDER))
    check(len({digest(a['archive']) for a in arms}) == len({digest(a['stamp']) for a in arms}) == 4,
          'repeated arm')
    for a in arms:
        match(a['meter'], select(a['meter'], METER))
        match(a['pressure'], select(a['pressure'], PRESSURE))
        check(a['meter']['survivors'] == a['meter']['exit'] ==
              a['pressure']['oom_kill'] == a['pressure']['oom'] == 0, 'cleanup')
        match([r['ordinal'] for r in a['cycles']], list(range(1, 11)))
        for r in a['cycles']:
            match([w['generation'] for w in r['workers']], [1, 2])
            for k in ('cold', 'warm'):
                for leg in r[k]['replies']:
                    match(leg['equal'], leg['response'] == baseline[leg['role']])
    return {mode: results([arms[i], arms[3-i]], mode) for i, mode in enumerate(('observe', 'signal'))}


def reference():
    prior = read(spec.BASE/'evidence/ft25_recovery.json')
    check(sha(prior) == spec.M79 and sha((encode(spec.plan())+'\n').encode()) == box.CONTROL, 'original')
    old = decode(prior)['suites']['lifetime']
    match(old['request'], spec.REQUEST)
    return dict(responses=old['responses'], counts={'CNY': 2, 'EUR': 1}, scale=2, rivals=3,
                minor={'CNY': '3', 'EUR': '1'})


def publish(root, revision, binary, release):
    root = root.resolve()
    header = namespace(revision, binary, release)
    prior = spec.reference(root/'dev')
    match(prior, reference())
    packet = spec.packet(root/'dev')
    parents, boots = [], set()
    arms = [audit.position(root, name, revision, binary, release, packet, prior, parents, boots)
            for name in spec.ORDER]
    check(len(boots) == 80 and len(set(parents)) == 4, 'identity reuse')
    return dict(**header, original=prior, arms=arms, modes=summary(arms, prior['responses']))


def verify(path, revision, binary, release, expected):
    raw = read(path.resolve())
    check(sha(raw) == digest(expected), 'receipt')
    data = decode(raw)
    original = reference()
    report = summary(data['arms'], original['responses'])
    match(data, dict(**namespace(revision, binary, release), original=original, arms=data['arms'], modes=report))
    check(raw == (encode(data)+'\n').encode(), 'noncanonical encoding')
    return report


if __name__ == '__main__':
    command, path, head, approved, receipt, *rest = sys.argv[1:]
    if command == 'publish':
        check(not rest, 'arguments')
        print(encode(publish(Path(path), head, approved, receipt)))
    else:
        check(command == 'verify' and len(rest) == 1, 'arguments')
        print(encode(verify(Path(path), head, approved, receipt, rest[0])))
