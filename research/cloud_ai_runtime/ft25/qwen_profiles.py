"""Read closed M22 Qwen profile trials. Raw text and process identities never leave scratch."""
from collections import Counter
from pathlib import Path
import sys

from panel_public import M22, P, SUPERVISOR
from lookup_readback import artifact, same
from vector_public import ARCHIVE, METER, PIN, SERVER, digest, select
import ablate
import ablation_report
from checked import result
from harness import TOOL
from isolate import COMMON, PROGRAMS
from score import freeze_check
from worker import QWEN, check, decode, encode, sha, stage
from workloads import DOCS

REGISTERED = {
    'qwen_profiles': ('stock', 'threads2', 'threads3', 'mmap', 'read', 'flash', 'noflash',
                      'q8', 'q4', 'ub128', 'ub1024', 'ngram', 'slots'),
    'qwen_single': ('threads1', 'no_cb', 'stock'),
}
ORIGINAL = '2d8f7c85876e3c0c9837afac37a6b0227b8d69975022afd64ea407b67749cafb'
HARNESS = 'ec7a6f6499262e10e5b0358bb5e3d44a60c9ba446a55ef6e723e06967271bd17'
NODE = 'a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01'
METHODS = ['server/discover', 'initialize', 'notifications/initialized', 'tools/list']
TIMINGS = ('prompt_ms', 'predicted_ms', 'prompt_n', 'predicted_n', 'cache_n')
CALL = '/v1/chat/completions'
DENIAL = 'two 32K slots not admitted'


def code(program):
    out = {'ft-lab': SUPERVISOR}
    for f in ('isolate.py', *COMMON, *PROGRAMS[program]):
        out[f] = artifact(M22, f)
        check(sha((P/f).read_bytes()) == out[f], 'unfrozen source')
    return out


def closed(dev, name, program, args):
    data, stamp = result(dev/name, program)
    check(stamp and data.endswith(b'\n') and same(stamp['args'], list(args))
          and same(stamp['code'], code(program)) and same(stamp['returncode'], 0),
          'command or candidate changed')
    meter = select(stamp['meter'], (*METER, 'immediate_survivors'))
    memory = select(stamp['memory_events'], ('max', 'oom', 'oom_kill'))
    check(same(meter['immediate_survivors'], 0) and same(meter['survivors'], 0)
          and same(meter['exit'], 0) and same(memory['oom'], 0)
          and same(memory['oom_kill'], 0), 'isolation')
    return list(map(decode, data.splitlines())), dict(archive=sha(data), code=stamp['code'],
                                                     meter=meter, pressure=memory)


def launch_args(profile):
    spec = ablate.Experiment(profile)
    check(spec.slots == 1, 'two full contexts refused')
    n = str(spec.threads)
    args = ('--threads-batch '+n+' --threads 4 --host 127.0.0.1 --offline --no-webui '
            '--no-slots --parallel 1 --no-cache-prompt --cache-ram 0 --ctx-checkpoints 32 '
            '--fit off --ctx-size 32768 --gpu-layers 0 --device none --log-disable').split()
    return args + list(ablate.PROFILES[profile])


def identity(profile, w, seen):
    params = sha(encode(launch_args(profile)).encode())
    expected = dict(role=QWEN, weight=next(i['sha256'] for i in stage.manifest() if i['id'] == QWEN),
                    server=SERVER, archive=ARCHIVE, build=PIN, slots=1, context=32768,
                    threads=ablate.Experiment(profile).threads, params=params)
    check(same({k: w[k] for k in expected}, expected), 'profile mismatch')
    key = w['pid'], w['birth']
    check(type(key[0]) is int and key[0] > 1 and type(key[1]) is str
          and key[1].isascii() and key[1].isdigit() and int(key[1]) > 0 and key not in seen,
          'worker identity')
    seen.add(key)
    return dict(**expected, decode_threads=4, ordinal=len(seen),
                **select(w, ('load_ms', 'verify_ms', 'peak_kib')))


def correct(lane, answer, gold):
    # Same syntax and oracle as products.py. Preserve malformed terminals as failures.
    if lane == 'front':
        return answer.replace(' ', '') == 'V-240[R1]'
    try:
        return same(decode(answer), {'choice': gold})
    except ValueError:
        return False


def reference(dev):
    raw = (dev/'product1').read_bytes()
    fixed = decode((P/'evidence/dsh-dev.json').read_bytes())['product1']
    check(sha(raw) == fixed['sha256'] == ORIGINAL, 'earlier trial')
    records = list(map(decode, raw.splitlines()))
    check(len(records) == 5 and records[1]['kb']['ranks'][0][0] == 0, 'source')
    packets, labels, _ = freeze_check(dev)
    gold = labels[0]['answer']
    for row, src, label in zip(records[3:], ('review', 'chat'), ('blind', 'front'), strict=True):
        actual, old = row['result'], fixed[src]
        check(row['mode'] == label and sha(actual['answer'].encode()) == old['answer_sha256']
              and correct(label, actual['answer'], gold) is old['correct'], 'original answer')
        for event, retained in zip(actual['events'], old['native'], strict=True):
            check(same({k: event[k] for k in retained}, retained), 'original request')
    return fixed, gold, sha(packets[0].encode())


def call(event, old, worker, limit, tool):
    check(same(event['pid'], worker['pid']) and event['withdrawn'] is False, 'different worker')
    start, end = event['start_ns'], event['end_ns']
    values = select(event, ('bytes', 'ms', 'preflight_ms', 'peak_kib'))
    check(type(start) is type(end) is int and 0 < start < end and (end-start)/1e6 == values['ms']
          and min(values.values()) > 0, 'native interval')
    budget = event['budget']
    check(same(budget['window'], limit) and same(budget['reserved'], 256), 'changed reservation')
    sizes = select(budget, ('window', 'reserved', 'material', 'estimate', 'rendered'))
    check(all(type(v) is int and v > 0 for v in sizes.values())
          and sizes['estimate']+256+4096 <= limit and sizes['material']+256+512 <= limit
          and sizes['rendered']+256 <= limit, 'prompt budget')
    usage = event['usage']
    n = usage['completion_tokens']
    check(type(n) is int and 0 < n <= 256 and same(usage['prompt_tokens'], sizes['rendered'])
          and same(usage['total_tokens'], n+sizes['rendered'])
          and same(usage['prompt_tokens_details']['cached_tokens'], 0), 'token mismatch')
    stats = event['timings']
    measured = select(stats, TIMINGS)
    check(same(measured['cache_n'], 0) and same(measured['prompt_n'], sizes['rendered'])
          and same(measured['predicted_n'], n), 'server totals')
    optional = ('draft_n', 'draft_n_accepted', 'draft_ms')
    speculative = select(stats, tuple(k for k in optional if k in stats))
    kind = 'tool_calls' if tool else 'content'
    first = select(event['first_ms'], (kind,))[kind]
    check(0 < first <= values['ms'], 'native first event')
    hashes = {k: digest(event[k]) for k in ('request', 'response', 'comparison', 'native')}
    return dict(**values, **hashes, **measured, speculation=speculative or None,
                prompt=digest(budget['prompt_sha256']), budget=sizes,
                first_kind=kind, first_ms=first,
                original_wire={k: hashes[k] == old[k] for k in ('request', 'response', 'native')})


def turn(data, ref, gold, worker, lane):
    front = lane == 'front'
    methods = METHODS+(['tools/call'] if front else [])
    check(data['methods'] == methods and data['delivered'] is front and len(data['tools']) == int(front)
          and len(data['events']) == 1+int(front), 'method coverage')
    tools = []
    for t in data['tools']:
        check(t['name'] == TOOL and t['facts_sha256'] == sha(DOCS[0].encode()), 'tool source')
        tools.append(dict(call=digest(t['call_sha256']), facts=t['facts_sha256'],
                          **select(t, ('tool_ms',))))
    sequence = ['/mcp']*4+[CALL]+(['/mcp', CALL] if front else [])
    check([v['path'] for v in data['exchange']] == sequence, 'path order')
    exchanges = [select(v, ('elapsed_ms',))['elapsed_ms'] for v in data['exchange']]
    values = select(data, ('ms', 'first_upstream_ms'))
    total = values['ms']
    check(0 < total <= (240000 if front else 360000) and sum(exchanges) <= total, 'turn clock')
    events = data['events']
    calls = [call(e, old, worker, 32768 if front else 16384, front and i == 0)
             for i, (e, old) in enumerate(zip(events, ref['native'], strict=True))]
    check(all(a['end_ns'] <= b['start_ns'] for a, b in zip(events, events[1:])), 'overlap')
    first_start = values['first_upstream_ms']-min(events[0]['first_ms'].values())
    last_start = first_start+(events[-1]['start_ns']-events[0]['start_ns'])/1e6
    remaining = total-last_start-calls[-1]['ms']
    check(0 < first_start <= last_start and remaining >= 0, 'native outside CLI')
    response = sha(data['answer'].encode())
    return dict(**values, upstream_first_tool_ms=round(first_start+calls[0]['first_ms'], 6) if front else None,
                upstream_first_text_ms=round(last_start+calls[-1]['first_ms'], 6),
                after_native_ms=round(remaining, 6), exchanges_ms=exchanges, calls=calls, tools=tools,
                answer=response, same_answer=response == ref['answer_sha256'],
                correct=correct(lane, data['answer'], gold))


def profile(rows, ref, gold, seen):
    label = rows[0]['profile']
    phases = [r['event'] for r in rows]
    check(all(r['profile'] == label and r['role'] == QWEN for r in rows), 'changed role')
    check(phases[-1] in ('end', 'failed') and
          phases[:-1] == ['ready', 'blind', 'front'][:len(rows)-1], 'incomplete profile')
    end = rows[-1]
    data = dict(profile=label, complete=phases[-1] == 'end', worker=None, blind=None, front=None)
    if data['complete']:
        check(phases == ['ready', 'blind', 'front', 'end'], 'missing turn')
        data.update(**select(end, ('wall_ms', 'cpu_s', 'major_faults')))
    else:
        error = end['error']
        reason = {DENIAL: 'memory_guard', 'worker exited': 'worker_exit',
                  'CLI EOF': 'cli_eof', 'CLI failed': 'cli_failed', 'CLI timeout': 'cli_timeout',
                  'rendered prompt usage': 'rendered_tokens', 'turn deadline': 'turn_deadline',
                  'completion usage': 'completion_tokens', 'terminal mismatch': 'terminal_mismatch',
                  'missing source': 'missing_source', 'unauthorized tool': 'tool_denied',
                  'unauthorized prefix': 'unexpected_cache'}.get(error, 'other')
        data.update(failure=reason, failure_digest=sha(error.encode()),
                    wall_ms=select(end, ('elapsed_ms',))['elapsed_ms'], cpu_s=None, major_faults=None)
        check((reason == 'memory_guard') == (label in ('slots', 'no_cb')), 'unexpected guard')
    if len(rows) > 1:
        w = rows[0]['worker']
        data['worker'] = identity(label, w, seen)
        for e, k in zip(rows[1:-1], ('review', 'chat')):
            lane = e['event']
            data[lane] = turn(e, ref[k], gold, w, lane)
        measured = w['load_ms']+w['verify_ms']+sum(x['ms'] for x in rows[1:-1])
        check(data['wall_ms'] >= measured, 'profile clock')
        data['outside_ms'] = round(data['wall_ms']-measured, 6)
    data['evaluated'] = sum(data[k] is not None for k in ('blind', 'front'))
    data['correct'] = sum(data[k]['correct'] for k in ('blind', 'front') if data[k])
    return data


def compare(first, row):
    out = {}
    for lane in ('blind', 'front'):
        actual = row[lane]
        base = first[lane]
        if actual is None or base is None:
            out[lane] = None
            continue
        both = list(zip(base['calls'], actual['calls'], strict=True))
        fields = ('native', 'request', 'comparison', 'prompt', 'response', 'prompt_n', 'predicted_n')
        out[lane] = {key: [a[key] == b[key] for a, b in both] for key in fields}
        out[lane].update(same_answer=base['answer'] == actual['answer'],
                         same_delivery=[v['facts'] for v in base['tools']] ==
                                       [v['facts'] for v in actual['tools']])
    return out


def series(dev, name, ref, gold):
    order = REGISTERED[name]
    rows, stamp = closed(dev, name, 'ablate', ('qwen', *order))
    old = ablation_report.summarize(dev, name)
    check(old['sha256'] == stamp['archive'] and len(old['trials']) == len(order), 'legacy coverage')
    attempts = []
    seen = set()
    pos = 0
    for label, original in zip(order, old['trials'], strict=True):
        start = pos
        while pos < len(rows) and rows[pos]['profile'] == label:
            pos += 1
        check(pos > start and original['profile'] == label and original['role'] == QWEN, 'missing arm')
        entry = profile(rows[start:pos], ref, gold, seen)
        check(entry['complete'] == ('failure' not in original), 'different trial status')
        for lane in ('blind', 'front'):
            if entry[lane]:
                prev = original[lane]
                check(entry[lane]['same_answer'] is prev['same_answer'] and
                      entry[lane]['answer'] == prev['answer_sha'] and
                      prev['ms'] == round(entry[lane]['ms'], 2), 'different outcome')
        attempts.append(entry)
    check(pos == len(rows) and sum(t['wall_ms'] for t in attempts) <= stamp['meter']['arm_wall_ms']+.001,
          'extra position or elapsed overlap')
    return dict(name=name, **stamp, launches=len(seen), trials=attempts,
                completed=sum(row['complete'] for row in attempts),
                failures=dict(Counter(row['failure'] for row in attempts if not row['complete'])))


def publish(dev, names):
    check(names in (list(REGISTERED), ['qwen_profiles']), 'unregistered order')
    ref, gold, packet = reference(dev)
    sweeps = [series(dev, name, ref, gold) for name in names]
    first = sweeps[0]['trials'][0]
    for run in sweeps:
        for trial in run['trials']:
            trial['vs_first_stock'] = compare(first, trial)
    return dict(schema='ft25-qwen-profiles/1', revision=M22, original=ORIGINAL, packet=packet,
                source=sha(DOCS[0].encode()), harness=HARNESS, node=NODE, manifest=stage.PIN,
                sweeps=sweeps, rust_dispatch=False, measured_financial_write=None,
                business_verification=None, recorded_adoptions=0)


if __name__ == '__main__':
    print(encode(publish(Path(sys.argv[1]), sys.argv[2:])))
