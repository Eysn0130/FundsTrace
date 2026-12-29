"""Reconcile the M22 native dialogue repeats without publishing process or user identifiers."""
from pathlib import Path
import sys

from qwen_profiles import (M22, P, QWEN, SUPERVISOR, TIMINGS, check, closed, decode, digest, encode,
                           identity, same, select, sha)
from intake_compare import distribution
import dialog_report

PRIOR = '108682e452fb8d85387e69a6e0ce2df21c057e0121e19423178edeea5472bbbc'
ORDER = ('a1', 'b1', 'b2', 'a2')
NAMES = tuple('dialogue_m22_'+key for key in ORDER)
FIELDS = ('job', 'session', 'case', 'epoch', 'turns')
CLOCKS = ('queue_ms', 'host_ms', 'host_first_ms', 'prepare_ms', 'ms', 'peak_kib', 'preflight_ms')
SIZE = ('window', 'reserved', 'material', 'estimate', 'rendered')


def previous():
    raw = (P/'evidence/repeats.json').read_bytes()
    check(sha(raw) == PRIOR, 'prior changed')
    data = decode(raw)
    check(list(data) == ['repeat_'+i for i in ORDER], 'order')
    return [v['events'] for v in data.values()]


def observe(row, original, index, enabled, accepted):
    j = index+1 if index < 11 else 13
    mode = 'cold' if j == 1 else 'continued' if j < 10 else 'transition'
    who = [6, 2, 1] if j == 10 else [5, 1, 2 if j == 13 else 1]
    expected = [j, *who, 15+index*2 if j < 10 else {10: 7, 11: 33, 13: 35}[j]]
    for e in (row, original):
        check(same([e[k] for k in FIELDS], expected) and e['status'] == 'ok', 'turn identity')
    permit = bool(mode == 'continued' and enabled and accepted)
    check(row['reuse'] is permit and type(row['correct']) is bool, 'wrong authorization')
    number = select(row, CLOCKS)
    first = select(row['first_ms'], ('content',))['content']
    timing = select(row['timings'], TIMINGS)
    prompt = select(row['budget'], SIZE)
    n, used, generated = (timing[k] for k in ('prompt_n', 'cache_n', 'predicted_n'))
    check(all(type(t) is int for t in (*prompt.values(), n, used, generated))
          and 0 < generated <= prompt['reserved'] == 32 and prompt['window'] == 32768
          and 0 < n <= n+used == prompt['rendered'] <= 32768-32 and
          (not used or permit), 'usage or reuse')
    match_usage = dict(prompt_tokens=n+used, completion_tokens=generated, total_tokens=n+used+generated,
                       prompt_tokens_details=dict(cached_tokens=used))
    check(same(row['usage'], match_usage), 'server tokens')
    check(0 < first <= number['ms'] and first <= number['host_first_ms'] <= number['host_ms'] <= 240000
          and sum(number[k] for k in ('prepare_ms', 'queue_ms', 'preflight_ms', 'ms'))
          <= number['host_ms']+.001, 'clock')
    trace = {k: digest(row[k]) for k in ('user_body', 'request', 'response', 'answer_sha')}
    rendered = digest(row['budget']['prompt_sha256'])
    if not permit:
        check(trace['request'] == trace['user_body'], 'uncached request changed')
    return dict(job=j, phase=mode, permitted=permit, correct=row['correct'], **trace, **timing,
                **number, native_first_ms=first, budget=prompt, prompt=rendered,
                prior_request_equal=trace['request'] == original['request'],
                prior_input_equal=trace['user_body'] == original['user_body'],
                prior_prompt_equal=rendered == original['budget']['prompt_sha256'],
                prior_answer_equal=trace['answer_sha'] == original['answer_sha'])


def arm(dev, name, base):
    enabled = name[-2] == 'b'
    strategy = 'scoped' if enabled else 'uncached'
    data, stamp = closed(dev, name, 'dialogue', [strategy, '6', '8'])
    check(len(data) == 13 and len(base) == 12, 'incomplete turn set')
    event, end = data[:-1], data[-1]
    runtime, proc = end['runtime'], end['footprint']
    check(runtime['binary'] == SUPERVISOR and runtime['mode'] == 'serial' and runtime['samples'] > 0
          and same(proc['starts'], 1) and proc['active'] is None and proc['held'] is False,
          'lifecycle')
    w = event[0]['worker']
    worker = identity('stock', w, set())
    final, = proc['workers']
    check(final['role'] == QWEN and same(final['pid'], w['pid']) and same(final['generation'], 1),
          'wrong final worker')
    events = []
    for i, row in enumerate(event):
        check(same(row['worker'], w), 'unexpected restart')
        events.append(observe(row, base[i], i, enabled, i > 0 and event[i-1]['correct']))
    check(sum(x['host_ms'] for x in events) <= stamp['meter']['arm_wall_ms']+.001,
          'overlapping turns')
    return dict(name=name, strategy=strategy, worker=worker, turns=events,
                rejected_before_dispatch=1, **stamp)


def costs(group):
    events = [e for a in group for e in a['turns']]
    wall = sum(a['meter']['arm_wall_ms'] for a in group)
    cpu = sum(a['meter']['cpu_s'] for a in group)
    correct = sum(e['correct'] for e in events)

    def latency(rows):
        return dict(first_ms=distribution(x['host_first_ms'] for x in rows),
                    final_ms=distribution(x['host_ms'] for x in rows),
                    cache_tokens=sum(x['cache_n'] for x in rows))

    by_phase = {phase: latency([x for x in events if x['phase'] == phase])
                for phase in ('cold', 'continued', 'transition')}
    totals = {k: round(sum(x[k] for x in events), 6) for k in
              (*TIMINGS, 'prepare_ms', 'queue_ms', 'ms', 'preflight_ms')}
    return dict(attempted=len(events)+len(group), terminal=len(events), correct=correct, stale=len(group),
                timeouts=0, launches=len(group), reloads=0, **latency(events), phase=by_phase, totals=totals,
                wall_ms=round(wall, 3), cpu_s=round(cpu, 6), correct_per_min=round(60000*correct/wall, 5),
                cpu_s_per_correct=round(cpu/correct, 6) if correct else None,
                max_events=sum(a['pressure']['max'] for a in group),
                peak_tree_kib=max(a['meter']['sampled_tree_kib'] for a in group),
                approved=sum(x['permitted'] for x in events),
                actual_hits=sum(x['cache_n'] > 0 for x in events),
                rendered=totals['prompt_n']+totals['cache_n'],
                verify_ms=round(sum(a['worker']['verify_ms'] for a in group), 6),
                load_ms=round(sum(a['worker']['load_ms'] for a in group), 6),
                differences={field: sum(not x['prior_'+field+'_equal'] for x in events)
                             for field in ('request', 'input', 'prompt', 'answer')})


def publish(dev):
    old = previous()
    arms = [arm(dev, key, base) for key, base in zip(NAMES, old, strict=True)]
    check(len(set(t['archive'] for t in arms)) == len(arms), 'duplicate receipt')
    original = dialog_report.report(dev, NAMES)
    for t in arms:
        before = original[t['name']]
        check(before['sha256'] == t['archive'] and before['turns'] == len(t['turns'])
              and before['correct'] == sum(e['correct'] for e in t['turns'])
              and before['cached_tokens'] == sum(e['cache_n'] for e in t['turns']), 'reader mismatch')
        t['vs_first'] = {k: [e['job'] for b, e in zip(arms[0]['turns'], t['turns'], strict=True)
                             if not same(b[k], e[k])] for k in
                         ('user_body', 'request', 'prompt', 'response', 'answer_sha', 'correct')}
    table = {k: costs([arms[i], arms[3-i]]) for i, k in enumerate(('uncached', 'scoped'))}
    return dict(schema='ft25-dialogue/1', revision=M22, prior=PRIOR, arms=arms, modes=table,
                measured_financial_write=None, recorded_adoptions=0)


if __name__ == '__main__':
    print(encode(publish(Path(sys.argv[1]))))
