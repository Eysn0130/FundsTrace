"""Replay the published M22 CLI and mixed-queue measurements. No inference or new authority."""
from decimal import Decimal
import json
from pathlib import Path
import re
import subprocess
import sys

import cpu_replay as public

P = public.P
sys.path.insert(0, str(P))
import cli_report
from cli_play import PHRASES, turns
from driver import binding, scope
import multi_queue as queue
from worker import EMBED, FIRST, QWEN, check, decode, encode, sha


SOURCES = {
    'mixed20': ('682a86ce51f8982dc5dd0c9b1a3b29c247d87af0', queue.OLD),
    'cli_series': ('66257edaeae83fffc0e8ab6d9b737fc394682700',
                   'b48675e2963453ccfb9a595ed25dcae7f2f8717f2166c65671429e3023d0c5d2'),
    'ft25_mixed_queue': ('4612c700cd75d342b6cdcf5cf463f8beebc100ea',
                         '328796f6d70a34f09e3b84ea32fa7a8804be7e89cf33ce0c1766576f8eade33a'),
}
CLI = ('a1', 'b1', 'c1', 'c2', 'b2', 'a2')
MODES = dict(a='buffered', b='uncached', c='scoped')
METHODS = ['server/discover', 'initialize', 'notifications/initialized', 'tools/list']


def historical(revision, name):
    path = (P/name).relative_to(public.ROOT).as_posix()
    return public.invoke(['git', 'show', revision+':'+path], 'missing_history')


def archive(name):
    revision, expected = SOURCES[name]
    path = 'evidence/'+name+'.json'
    raw = historical(revision, path)
    check(sha(raw) == expected == public.current(P/path, raw), 'archive')
    data = decode(raw)
    # Preserve every published decimal digit used below.
    check(json.loads(raw, parse_float=Decimal)
          == json.loads(public.encode(data), parse_float=Decimal), 'numeric_precision')
    return data


def sources(code, count):
    check(len(code) == count and code['ft-lab'] == queue.SUPERVISOR, 'supervisor')
    for name, expected in code.items():
        if name != 'ft-lab':
            check(re.fullmatch(r'[a-z_]+\.(py|mjs)', name), 'source_name')
            raw = historical(queue.M22, name)
            check(public.current(P/name, raw) == expected, 'source')


def same(a, b):
    check(public.encode(a) == public.encode(b), 'different_record')


def fingerprint(text):
    return sha(text.encode('utf-8'))


def meter(info, pressure):
    check(info['samples'] > 0 and info['sampled_tree_kib'] >= info['sampled_servers_kib'] > 0
          and min(info['cpu_s'], info['arm_wall_ms']) > 0 and pressure['max'] >= 0, 'meter')
    same([info[k] for k in ('exit', 'survivors', 'immediate_survivors')]
         + [pressure['oom'], pressure['oom_kill']], [0]*5)


def request(messages, reuse):
    # The pinned provider serializes user text parts and plain assistant text.
    # The M22 adapter removes messages, normalizes them and appends them again.
    parts = [dict(role='user', content=[dict(type='text', text=m['content'])])
             if m['role'] == 'user' else m for m in messages]
    native = dict(model=QWEN, messages=parts, stream=True, stream_options=dict(include_usage=True),
                  store=False, max_tokens=256)
    original = fingerprint(encode(native))
    del native['messages']
    native.update(messages=messages, temperature=0, seed=20261122, cache_prompt=False,
                  chat_template_kwargs=dict(enable_thinking=False))
    submitted = fingerprint(encode(native))
    native['cache_prompt'] = reuse
    return original, submitted, fingerprint(encode(native))


def clocks(row, mode):
    event = row['event']
    observed = row['cli_first_ms']
    done = event['validated_ms']
    sent = event['client_request_ms']
    start = event['upstream_first_ms']
    check(0 < sent <= start <= observed <= row['cli_last_ms'] <= row['turn_ms'] <= 240000
          and start <= done <= row['turn_ms'] and row['cli_pieces'] > 0
          and 0 <= event['queue_ms'] <= event['elapsed_ms']
          and sent+event['elapsed_ms'] <= done, 'client_clock')
    flush = event['relay_first_ms']
    if mode == 'buffered':
        check(flush is None and event['fragment_count'] == 0 and done <= observed
              and event['prefix_sha256'] == fingerprint(''), 'buffered')
        return None
    check(start <= flush <= done and event['fragment_count'] > 0
          and event['prefix_sha256'] != fingerprint(''), 'forward')
    # The host stamps after flush. A client observation may precede that stamp.
    return Decimal(str(observed))-Decimal(str(flush))


def chat_row(row, index, task, mode, previous, history, cursor, reference):
    owner, prompt, _ = task
    reply = PHRASES[owner]
    chain = history[owner]
    switched = owner != previous
    permit = mode == 'scoped' and not switched
    e = row['event']
    same([row['case'], row['turn'], row['transition'], row['correct'], row['start']],
         [owner, index, switched, True, cursor[owner]])
    check(type(row['seq']) is int and row['seq'] > row['start'], 'sequence')
    cursor[owner] = row['seq']
    same([row['previous'], row['prompt'], row['answer']],
         [fingerprint(encode(chain)), fingerprint(prompt), fingerprint(reply)])
    chain.append(dict(role='user', content=prompt))
    grant = scope(owner, case=owner, edition=owner, canvas=owner)
    same([e[k] for k in ('scope','revision','job','generation','rust_dispatch','reuse','messages')],
         [binding(grant), 1, index, 1, True, permit, len(chain)])
    same([e['native'], e['request'], e['effective']], request(chain, permit))
    chain.append(dict(role='assistant', content=reply))
    check(row['history'] == fingerprint(encode(chain)), 'history')
    budget, timing, used = e['budget'], e['timings'], e['usage']
    same(budget, reference['event']['budget'])
    same([budget['window'], budget['reserved']], [32768, 256])
    n, cached, out = (timing[k] for k in ('prompt_n','cache_n','predicted_n'))
    check(all(type(v) is int for v in (n, cached, out)) and n > 0 and 0 < out <= 256
          and cached >= 0 and (cached > 0) == permit and n+cached+256 <= 32768, 'coverage')
    same([used['prompt_tokens'], used['completion_tokens'], used['total_tokens'],
          used['prompt_tokens_details']['cached_tokens'], budget['rendered']],
         [n+cached, out, n+cached+out, cached, n+cached])
    same(out, reference['event']['usage']['completion_tokens'])
    check(min(timing['prompt_ms'], timing['predicted_ms']) > 0, 'native_clock')
    return clocks(row, mode)


def ranks(values):
    ordered = sorted(values)
    n = len(ordered)
    check(n > 0, 'no_samples')
    return dict(n=n, p50=round(ordered[(n-1)//2], 3), maximum=round(ordered[-1], 3),
                p95=round(ordered[(19*n-1)//20], 3) if n >= 20 else None)


def group(arms, timing, key, summary, field):
    rows = [row for arm in arms for row in arm[key]]
    count = sum(row['correct'] for row in rows)
    wall = sum(Decimal(str(t['arm_wall_ms'])) for t in timing)
    cpu = sum(Decimal(str(t['cpu_s'])) for t in timing)
    check(count == summary['correct'] and len(rows) == summary[field]
          and Decimal(str(summary['wall_ms'])) == round(wall, 3)
          and Decimal(str(summary['correct_per_min'])) == round(60000*count/wall, 4)
          and Decimal(str(summary['cpu_s_per_correct'])) == round(cpu/count, 4), 'cost')
    return rows


def micros(ms):
    check(type(ms) in (int, float), 'clock_type')
    amount = Decimal(str(ms))*1000
    check(amount.is_finite() and 0 < amount < 2**53 and amount == int(amount), 'clock_precision')
    return int(amount)


def pooled(arms):
    # Only these two fields are raw floating sums in the original report.
    # Sum each clock at its original precision instead of relying on the
    # interpreter version's accumulation order. Preserve every other check.
    stats = cli_report.pooled(arms)
    for total, key in (('prefill_ms','prompt_ms'), ('decode_ms','predicted_ms')):
        us = sum(micros(r['event']['timings'][key]) for a in arms for r in a['rows'])
        stats[total] = us/1000
        check(micros(stats[total]) == us, 'clock_round_trip')
    return stats


def chat(record, profile):
    runs = record['runs']
    same([a['name'] for a in runs], ['cli20_'+i for i in CLI])
    code = runs[0]['pin']['code']
    sources(code, 16)
    groups = {v:[] for v in MODES.values()}
    offsets = []
    for tag, arm in zip(CLI, runs, strict=True):
        mode = MODES[tag[0]]
        pin, end, worker = arm['pin'], arm['run'], arm['worker']
        status, foot = end['status'], end['footprint']
        same([arm['mode'], pin['args'], pin['code'], pin['program'], pin['returncode']],
             [mode, [mode,'8'], code, 'cli_play', 0])
        same([end['ok'], end['plan'], end['methods'], status['workers'], status['starts'],
              status['active'], status['reserve_mib'], foot['binary'], foot['mode']],
             [True, 13, METHODS, [], 1, None, 0, queue.SUPERVISOR, 'serial'])
        same({k:worker[k] for k in queue.STATIC}, profile)
        check(min(worker[k] for k in ('verify_ms', 'load_ms', 'peak_kib')) > 0,
              'worker_lifecycle')
        check(0 < end['life_ms'] <= pin['meter']['arm_wall_ms'], 'lifetime')
        meter(pin['meter'], pin['memory_events'])
        if tag != CLI[0]:
            same(arm['answer_diff'], [])
        cursor, history, previous = {1:0, 2:0}, {1:[], 2:[]}, None
        rows = zip(arm['rows'], turns(8), runs[0]['rows'], strict=True)
        for pos, (row, task, ref) in enumerate(rows, 1):
            delta = chat_row(row, pos, task, mode, previous, history, cursor, ref)
            if delta is not None:
                offsets.append(delta)
            previous = task[0]
        groups[mode].append(arm)
    summary = {mode:pooled(arms) for mode, arms in groups.items()}
    same(summary, record['summary'])
    stats = {}
    for name, arms in groups.items():
        meters = [v['pin']['meter'] for v in arms]
        s = summary[name]
        rows = group(arms, meters, 'rows', s, 'attempts')
        first = ranks(r['cli_first_ms'] for r in rows)
        final = ranks(r['turn_ms'] for r in rows)
        for t, target in ((first,'cli_first_ms'), (final,'final_ms')):
            same({k:t[k] for k in ('p50','p95')}, s['all'][target])
        stats[name] = dict(first_ms=first, final_ms=final,
            correct=s['correct'], correct_per_min=s['correct_per_min'],
            cpu_s_per_correct=s['cpu_s_per_correct'], peak_tree_kib=s['tree_peak_kib'],
            prompt=s['prompt_tokens'], generated=s['generated'], cached=s['cached'],
            hits=sum(r['event']['timings']['cache_n'] > 0 for r in rows),
            cold_ms=ranks(a['rows'][0]['cli_first_ms'] for a in arms),
            switch_ms=ranks(r['cli_first_ms'] for r in rows if r['transition'] and r['turn'] > 1),
            queue_ms=ranks(r['event']['queue_ms'] for r in rows))
    check(len(offsets) == 52 and len({a['pin']['receipts'] for a in runs}) == 6, 'coverage')
    check((min(offsets)*1_000_000) % 1 == 0, 'clock_precision')
    return dict(modes=stats, streamed=len(offsets), client_before_post_flush=sum(t<0 for t in offsets),
                earliest_client_minus_post_flush_ns=int(min(offsets)*1_000_000))


def mixed(doc, prior, fixed):
    same([doc['version'], doc['candidate'], doc['supervisor'], doc['first_order'],
          doc['recorded_adoptions'], doc['measured_financial_write']],
         ['ft25-mixed-queue/1', queue.M22, queue.SUPERVISOR, queue.OLD, 0, None])
    sources(doc['active_files'], 11)
    same(doc['active_files'], prior[0]['pin']['code'])
    same(doc['workers'], fixed)
    arms = doc['attempts']
    same([a['name'] for a in arms], queue.ARMS)
    same(arms[:2], [queue.observe(a, prior[0], fixed) for a in prior])
    check(len({a['receipts'] for a in arms}) == 4, 'repetition')
    order = [[r['job'], r['lane'], r['correct']] for r in arms[0]['rows']]
    same([r[0] for r in order if not r[2]], [11])
    roles = dict(pair=set(FIRST), index={EMBED}, lookup={EMBED}, chat={QWEN})
    for arm in arms:
        items = arm['rows']
        meter(arm['meter'], arm['pressure'])
        same([arm['timeouts'], arm['eligible_skips'], arm['index_share']], [0, 1, 1.0])
        same([[x['job'], x['lane'], x['correct']] for x in items], order)
        workers = arm['workers']
        baseline = arms[0 if arm['name'].endswith('_serial') else 1]
        same([w['role'] for w in workers], [w['role'] for w in baseline['workers']])
        check(all(min(w['load_ms'], w['verify_ms'], w['peak_kib']) > 0 for w in workers),
              'worker_lifecycle')
        same([w['generation'] for w in workers], list(range(1,len(workers)+1)))
        seen = set()
        last = 0
        for row, initial in zip(items, baseline['rows'], strict=True):
            queue.verify_time(row)
            check(row['queue_ms'] >= 0, 'queue_clock')
            check(last < row['released_ms'] <= arm['meter']['arm_wall_ms']
                  and set(row['legs']) == roles[row['lane']], 'service')
            last = row['released_ms']
            for role, leg in row['legs'].items():
                generation = leg['worker']
                check(type(generation) is int and 0 < generation <= len(workers)
                      and workers[generation-1]['role'] == role and leg['ms'] > 0, 'worker')
                same(generation, initial['legs'][role]['worker'])
                seen.add(generation)
                if role == QWEN:
                    check(0 < row['first_ms'] <= row['host_ms']
                          and leg['timings']['cache_n'] == 0, 'unauthorized_reuse')
        check(len(seen) == len(workers), 'worker_coverage')
        occupied = sum(w['load_ms']+w['verify_ms'] for w in workers)
        occupied += sum(v['ms'] for row in items for v in row['legs'].values())
        check(occupied <= arm['meter']['arm_wall_ms'], 'worker_clock')
    differences = {a['name']:queue.compare(arms[0], a) for a in arms[1:]}
    same(differences, doc['comparisons_to_first_serial'])
    for changes in differences.values():
        same([changes[QWEN+'_response_changes'], sum(changes.values())], [4,4])
    result = {}
    for name, cohort in (('serial', [arms[0], arms[3]]), ('resident', [arms[1], arms[2]])):
        summary = queue.summary(cohort)
        same(summary, doc['strategies'][name])
        rows = group(cohort, [a['meter'] for a in cohort], 'rows', summary, 'offers')
        same(ranks(v['host_ms'] for v in rows), summary['pooled_terminal_ms'])
        same(ranks(v['queue_ms'] for v in rows), summary['all_queue_ms'])
        result[name] = {k:summary[k] for k in (
            'offers','correct','correct_per_min','cpu_s_per_correct','timeouts','all_queue_ms',
            'pooled_terminal_ms','peak_tree_kib','max_events','launches','verify_ms','load_ms')}
        result[name].update(chat_first_ms=summary['lanes']['chat']['first_ms'],
                            chat_queue_ms=summary['lanes']['chat']['queue_ms'],
                            lookup_terminal_ms=summary['lanes']['lookup']['terminal_ms'])
    same(sorted(result), sorted(doc['strategies']))
    return result


def audit():
    check(public.ROOT == Path.cwd(), 'invocation')
    stamp = public.snapshot()
    prior = archive('mixed20')
    fixed = queue.profiles(prior)
    output = dict(supervisor=queue.SUPERVISOR, revision=queue.M22,
                  archives={k:s for k, (_,s) in SOURCES.items()},
                  chat=chat(archive('cli_series'), fixed[QWEN]),
                  mixed=mixed(archive('ft25_mixed_queue'), prior, fixed),
                  business_verified=None, measured_financial_write=None, adoption_authority=False)
    check(stamp == public.snapshot(), 'changed_checkout')
    return output


if __name__ == '__main__':
    try:
        check(len(sys.argv) == 1, 'arguments')
        sys.stdout.buffer.write(public.encode(audit()))
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError,
            OSError, subprocess.SubprocessError):
        raise SystemExit('unverified foreground record') from None
