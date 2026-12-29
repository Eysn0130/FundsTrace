"""M28 mixed trials. Public projection of the M22 foreground only."""
from pathlib import Path
import sys

from summary_v3 import EXE, M22, check_front
from vector_public import ARCHIVE, METER, PIN, digest, select
from readback_v1 import SERVER, check, decode, encode, pin
from live_report import verify
from interaction_report import identity
from live import plan
from citation import Page, digest as text_hash
from driver import scope
from sessions import BOOKS
from worker import EMBED, QWEN

MEMORY = ('low', 'high', 'max', 'oom', 'oom_kill', 'oom_group_kill')
TIMING = ('prompt_n', 'prompt_ms', 'cache_n', 'predicted_n', 'predicted_ms')
DELAY = ('arrival_to_capacity_s', 'foreground_queue_s', 'foreground_with_verification_s',
         'arrival_to_foreground_settled_s', 'paired_wait_s', 'paired_after_wait_s',
         'arrival_to_paired_return_s')


def numeric(items):
    return list(select(dict(enumerate(items)), range(len(items))).values())


def source(case, field):
    chat = scope(case, case=case, edition=case, canvas=case)
    kb = scope(100+case, case=case, edition=case, canvas=case)
    return Page.read(chat, kb, BOOKS[case], field)


def worker(w, ordinal):
    role = w['role']
    check(role in (QWEN, EMBED), 'foreground role')
    identity(w, role)
    check(w['archive'] == ARCHIVE and w['build'] == PIN and w['server'] == SERVER,
          'foreground build')
    return dict(ordinal=ordinal, role=role, model=digest(w['weight']), server=SERVER,
                archive=ARCHIVE, build=PIN, params=digest(w['params']),
                **select(w, ('threads', 'slots', 'context', 'verify_ms', 'load_ms', 'peak_kib')))


def event(raw, receipt, ordinal):
    check(receipt['status'] == 'ok' and receipt['rust_dispatch'] is True and receipt['reuse'] is False
          and raw['ms'] == receipt['ms'] and raw['request'] == receipt['input_digest'] == receipt['request']
          and raw['response'] == receipt['response'] and raw['pid'] == receipt['worker']['pid'],
          'unbound foreground')
    common = dict(worker=ordinal, request=digest(raw['request']), response=digest(raw['response']),
                  **select(receipt, ('queue_ms', 'elapsed_ms')),
                  **select(raw, ('ms', 'preflight_ms', 'bytes', 'peak_kib')))
    if receipt['worker']['role'] == EMBED:
        return dict(**common, counts=numeric(raw['input_counts']),
                    usage=select(raw['usage'], ('prompt_tokens', 'total_tokens')))
    check(receipt['worker']['role'] == QWEN and
          set(raw['first_ms']) <= {'reasoning_content', 'reasoning', 'tool_calls', 'content'},
          'upstream frame')
    budget = raw['budget']
    return dict(**common, cli_request=digest(raw['native']), action=raw['action'],
                content=digest(raw['content_sha']), messages=raw['turn_messages'],
                first_ms=select(raw['first_ms'], tuple(raw['first_ms'])),
                budget=dict(prompt_sha256=digest(budget['prompt_sha256']),
                            **select(budget, ('window', 'rendered', 'reserved', 'material', 'estimate'))),
                usage=select(raw['usage'], ('prompt_tokens', 'completion_tokens', 'total_tokens')),
                cached=raw['usage']['prompt_tokens_details']['cached_tokens'],
                timings=select(raw['timings'], TIMING))


def project(path, mode, verified):
    live = verify(path)
    check(live == verified and live['complete'] and live['turns'] == 2 and
          live['pin']['args'] == [mode, 'grounded', '0'], 'wrong workload')
    check_front(live['pin']['code'])
    local = live['workers']
    check(len({(v['pid'], v['birth']) for v in local.values()}) == len(local),
          'worker generation collision')
    rows = list(map(decode, (path/'receipts').read_bytes().splitlines()))
    last = rows.pop()
    check(last['state']['starts'] == len(local) and not last['state']['workers']
          and live['pin']['code']['ft-lab'] == EXE, 'restart count')
    workers = []
    aliases = {}
    turns = []
    for row in rows:
        k = row['knowledge']
        check(len(k['events']) == 1 and len(row['wires']) == 2, 'missing native leg')
        sequence = []
        for raw, receipt in zip(k['events']+row['wires'], row['receipts'], strict=True):
            g = receipt['generation']
            if g not in aliases:
                aliases[g] = len(workers)+1
                workers.append(worker(local[g], aliases[g]))
            check(local[g] == receipt['worker'], 'wrong generation')
            sequence.append(event(raw, receipt, aliases[g]))
        p = row['proof']
        turns.append(dict(ordinal=row['turn'], prompt=digest(row['prompt']), history=digest(row['history']),
                          answer=digest(row['answer']), citation_verified=p['verified'],
                          archive=digest(p['archive_sha']), page=digest(p['page_sha']),
                          source_range=numeric(p['source_range']), vectors=digest(k['vector_sha']),
                          ranks=[numeric(x) for x in k['ranks']], legs=sequence,
                          **select(row, ('first_upstream_ms', 'ms', 'readback_ms'))))
    check(set(aliases) == set(local), 'unreferenced worker')
    report = dict(program='grounded', mode=mode, checkout=M22, code=live['pin']['code'],
                  pin=pin(path/'pin'), receipt=pin(path/'receipts'), turns=turns, workers=workers,
                  meter=select(live['pin']['meter'], METER),
                  pressure=select(live['pin']['memory_events'], MEMORY),
                  **select(live, ('correct', 'tool_calls', 'grounded', 'rank_hits', 'life_ms')))
    validate(report)
    return report


def validate(doc):
    check(doc['program'] == 'grounded' and doc['checkout'] == M22 and
          doc['mode'] in ('serial', 'resident'), 'foreground revision')
    check_front(doc['code'])
    digest(doc['pin'])
    digest(doc['receipt'])
    m = select(doc['meter'], METER)
    pressure = select(doc['pressure'], MEMORY)
    check(m['exit'] == m['survivors'] == pressure['oom'] == pressure['oom_kill'] == 0
          and m['samples'] > 0 and m['sampled_tree_kib'] >= m['sampled_servers_kib'] > 0,
          'foreground settlement')
    workers = {}
    for i, w in enumerate(doc['workers'], 1):
        check(w == worker(dict(w, weight=w['model']), i), 'changed worker')
        workers[i] = w
    used = set()
    correct = ranks = 0
    tasks = plan(0, 'grounded')
    for j, (turn, (case, prompt, field)) in enumerate(zip(doc['turns'], tasks, strict=True), 1):
        page = source(case, field)
        check(turn['ordinal'] == j and turn['prompt'] == text_hash(prompt)
              and turn['page'] == page.source and turn['archive'] == page.archive
              and turn['source_range'] == [page.start, page.end], 'source binding')
        ok = turn['answer'] in {text_hash(page.value+s) for s in (' [R1]', '[R1]')}
        check(turn['citation_verified'] is ok, 'citation check')
        correct += int(ok)
        for k in ('vectors', 'history', 'answer'):
            digest(turn[k])
        check(len(turn['ranks']) == 3 and turn['ranks'][0][0] == 0 and
              all(all(type(v) is int for v in row) and sorted(row) == [0, 1, 2]
                  for row in turn['ranks']), 'source competition')
        ranks += sum(row[0] == i for i, row in enumerate(turn['ranks']))
        embed, tool, answer = turn['legs']
        for leg, role in zip(turn['legs'], (EMBED, QWEN, QWEN), strict=True):
            n = leg['worker']
            check(type(n) is int and workers[n]['role'] == role, 'wrong role')
            used.add(n)
            digest(leg['request'])
            digest(leg['response'])
            select(leg, ('queue_ms', 'ms', 'elapsed_ms', 'preflight_ms', 'bytes', 'peak_kib'))
            check(leg['queue_ms']+leg['preflight_ms']+leg['ms'] <= leg['elapsed_ms']+.01
                  and leg['elapsed_ms'] <= turn['ms'] and leg['bytes'] > 0, 'dispatch timing')
        check(len(embed['counts']) == 6 and all(type(v) is int and v > 0 for v in embed['counts'])
              and sum(embed['counts']) == embed['usage']['prompt_tokens']
              == embed['usage']['total_tokens'], 'lookup tokens')
        for q, count in ((tool, 1), (answer, 3)):
            u, b, t = q['usage'], q['budget'], select(q['timings'], TIMING)
            digest(q['cli_request'])
            digest(q['content'])
            digest(b['prompt_sha256'])
            check(q['action'] is (count == 1) and q['messages'] == count and
                  q['cached'] == t['cache_n'] == 0 and b['window'] == 32768 and
                  b['rendered'] == u['prompt_tokens'] == t['prompt_n'] and
                  0 < t['predicted_n'] == u['completion_tokens'] <= b['reserved'] and
                  t['prompt_n']+t['predicted_n'] == u['total_tokens'] <= b['window'],
                  'prompt, cache or generation')
            check(q['first_ms'] and all(0 < x <= q['ms'] for x in numeric(q['first_ms'].values())),
                  'first upstream timing')
        check(tool['worker'] == answer['worker'] and answer['content'] == turn['answer'] and
              0 < turn['first_upstream_ms'] <= turn['ms'] <= 240000 and
              0 <= turn['readback_ms'] <= turn['ms'], 'turn binding')
    check(used == workers.keys() and correct == doc['correct'] == doc['grounded']
          and doc['tool_calls'] == len(tasks) == 2 and ranks == doc['rank_hits'],
          'turn accounting')
    return correct


def wave(root, name, original):
    front = project(root/'ft25'/(name+'_front'), name.split('_')[1], original['front'])
    check(front['pin'] == original['pin'] and front['receipt'] == original['receipt'], 'wave identity')
    return dict(front=front, timing=select(original['timing'], DELAY),
                **select(original, ('charged_bytes',)),
                **{k: digest(original[k]) for k in ('release', 'resume', 'wait')})


if __name__ == '__main__':
    folder = Path(sys.argv[1])
    print(encode(project(folder, sys.argv[2], verify(folder))))
