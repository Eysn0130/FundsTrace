"""Public lengths, timing and identity joins for M27. No vectors, bindings or local IDs."""
import math
from pathlib import Path
import re
import subprocess
import sys

from vector_report import compare
from vector_box import ADD, LAB, EMBED
from retrieve_v2 import PLAN, DOCS, MODEL, PINNED, VERSION, authority, payload, proof
from interaction_report import identity
from publish_replay import RUNTIME
from transport_v1 import SERVER, check, decode, encode, hex_digest, sha
from score import dist

ORDER = ('vector_a1', 'vector_b1', 'vector_b2', 'vector_a2')
MODES = ('control', 'cached', 'cached', 'control')
ARCHIVE = 'e98e27262d2406be5f0cd7681c7918ba143d1851feefc314dbbd9369aaf2dce4'
PREFIX = 'research/cloud_ai_runtime/'
M27 = '1ca23a13bce20336ff3c7f56d62d7bd08aabb55b'
PIN = 'b12548-f8caa5ea3'
METER = ('arm_wall_ms', 'cpu_s', 'samples', 'sampled_tree_kib', 'sampled_anon_kib',
         'sampled_servers_kib', 'major_faults', 'exit', 'survivors')
SCALARS = ('offered', 'correct', 'queries', 'matrix_hits', 'native_calls', 'wall_ms',
           'cpu_s', 'correct_per_min', 'peak_tree_kib')


def select(record, fields):
    result = {k: record[k] for k in fields}
    check(all(type(v) in (float, int) and math.isfinite(v) and 0 <= v < 2**53
              for v in result.values()), 'invalid measurements')
    return result


def digest(value):
    check(hex_digest(value) and value != '0'*64, 'missing digest')
    return value


def code_at(revision):
    check(re.fullmatch('[0-9a-f]{40}', revision), 'revision')
    files = list(LAB) + ['ft25/' + f for f in (*ADD, 'vector_box.py')]
    return {Path(name).name: sha(subprocess.check_output(
        ['git', 'show', revision + ':' + PREFIX + name])) for name in files}


def leg(entry, book, spec, index, kind, residents):
    # Retain only exact request and vector identities, never a query or credential.
    auth = authority(spec, kind)
    body = sha(payload(spec, kind).encode())
    key = (proof(auth), body)
    check(entry['kind'] == kind and entry['request'] == body and
          entry['source'] == auth['source'], 'changed source or body')
    vector = digest(entry['vector_sha256'])
    result = dict(kind=kind, request=body, source=auth['source'], vector_sha256=vector,
                  elapsed_ms=select(entry, ['elapsed_ms'])['elapsed_ms'])
    if entry['hit']:
        check('dispatch' not in entry and key in book and book[key][1] == vector, 'orphan hit')
        return dict(**result, hit=True, from_index=book[key][0])
    dispatch = entry['dispatch']
    w = dispatch['worker']
    identity(w, EMBED)
    check(dispatch['input_digest'] == dispatch['request'] == body and not dispatch['reuse']
          and dispatch['rust_dispatch'] is True and dispatch['status'] == 'ok' and
          w['weight'] == MODEL and w['server'] == SERVER and w['archive'] == ARCHIVE
          and w['build'] == PIN, 'non-native or profile change')
    generation = dispatch['generation']
    if generation not in residents:
        check(all(r['pid'] != w['pid'] for r in residents.values()), 'ambiguous resident')
        residents[generation] = w
    check(residents[generation] == w, 'worker changed')
    counts = entry['input_counts']
    check(len(counts) == 3 and all(type(n) is int and 0 < n <= 2048 for n in counts)
          and sum(counts) == entry['usage']['total_tokens'] <= 2048, 'usage')
    book[key] = (index, vector)
    return dict(**result, hit=False, worker=list(residents).index(generation)+1,
                input_counts=counts, response=digest(dispatch['response']),
                dispatch=select(dispatch, ('queue_ms', 'elapsed_ms', 'ms')))


def arm(raw, name, mode):
    stamp = raw['stamp']
    check(stamp['name'] == name and stamp['mode'] == mode and
          stamp['code'] == dict(code_at(stamp['checkout']),
              **{'ft-lab': PINNED, 'ft25-runtime': RUNTIME}) and
          code_at(stamp['checkout']) == code_at(M27), 'different code')
    rows, residents, book = [], {}, {}
    for i, (r, spec) in enumerate(zip(raw['runs'], PLAN, strict=True)):
        if spec[-1]:
            book.clear()
        legs = [leg(v, book, spec, i, k, residents)
                for v, k in zip(r['legs'], ('source', 'query'), strict=True)]
        check(all(sorted(rank) == [0, 1, 2] for rank in r['ranks']), 'rivals')
        rows.append(dict(index=i, legs=legs, citations=[digest(x) for x in r['citations']],
                         ranks=r['ranks'], correct=r['correct'],
                         elapsed_ms=select(r, ['elapsed_ms'])['elapsed_ms']))
    workers = [dict(worker=i, params=digest(w['params']),
                    **select(w, ('verify_ms', 'load_ms', 'threads', 'slots', 'context')))
               for i, w in enumerate(residents.values(), 1)]
    return dict(name=name, mode=mode, checkout=stamp['checkout'], observations=digest(stamp['sha256']),
                rows=rows, workers=workers, meter=select(stamp['meter'], METER),
                pressure=select(stamp['pressure'], ('low', 'high', 'max', 'oom', 'oom_kill')))


def summary(arms, mode):
    selected = [a for a in arms if a['mode'] == mode]
    samples = [r for a in selected for r in a['rows']]
    legs = [e for r in samples for e in r['legs']]
    native = [v for v in legs if not v['hit']]
    cpu = sum(a['meter']['cpu_s'] for a in selected)
    wall = sum(a['meter']['arm_wall_ms'] for a in selected)
    good = sum(v['correct'] for v in samples)
    cited = [sha(d.encode()) for d in DOCS]
    exact = sum(actual == expected for v in samples
                for actual, expected in zip(v['citations'], cited, strict=True))
    return dict(offered=len(samples), correct=good, queries=len(samples)*3,
                matrix_hits=len(legs)-len(native), native_calls=len(native),
                elapsed_ms=dist(r['elapsed_ms'] for r in samples),
                cold_ms=dist(r['elapsed_ms'] for r in samples if r['index'] == 0),
                warm_ms=dist(r['elapsed_ms'] for r in samples if r['index'] != 0),
                wall_ms=round(wall, 3), cpu_s=round(cpu, 3),
                correct_per_min=round(60000*good/wall, 4),
                peak_tree_kib=max(a['meter']['sampled_tree_kib'] for a in selected),
                correct_citations=exact, citations_per_min=round(60000*exact/wall, 4),
                cpu_s_per_correct_batch=round(cpu/good, 6) if good else None,
                queue_ms=dist(v['dispatch']['queue_ms'] for v in native),
                http_ms=dist(v['dispatch']['ms'] for v in native),
                input_tokens=sum(sum(v['input_counts']) for v in native),
                launches=sum(len(a['workers']) for a in selected))


def verify(result):
    """Independent public rejoin to the frozen synthetic sequence and budgets."""
    check(result['version'] == 'ft25-vector-observation-1' and result['coordinator'] == RUNTIME
          and result['host'] == PINNED and result['model'] == MODEL and result['build'] == PIN
          and result['runtime'] == VERSION and result['role'] == EMBED and result['server'] == SERVER
          and result['archive'] == ARCHIVE and result['adoptions'] == 0 and result['score'] is None
          and result['code'] == code_at(M27), 'runtime drift')
    arms = result['arms']
    citations = [sha(d.encode()) for d in DOCS]
    common, params = {}, set()
    for a, name, mode in zip(arms, ORDER, MODES, strict=True):
        check((a['name'], a['mode']) == (name, mode) and code_at(a['checkout']) == result['code']
              and a['meter']['survivors'] == a['meter']['exit'] == a['pressure']['oom'] ==
              a['pressure']['oom_kill'] == 0 and a['meter']['arm_wall_ms'] > 0, 'arm or cleanup')
        digest(a['observations'])
        starts, active, by_session, book = set(), set(), {}, {}
        for i, w in enumerate(a['workers'], 1):
            check(w['worker'] == i and w['threads'] == 4 and w['slots'] == 1 and
                  w['context'] == 8192 and w['load_ms'] > 0 and w['verify_ms'] > 0, 'placement')
            starts.add(i)
            params.add(digest(w['params']))
        for i, (r, spec) in enumerate(zip(a['rows'], PLAN, strict=True)):
            if spec[-1]:
                book.clear()
            check(i == r['index'] and 0 < r['elapsed_ms'] <= 480000 and len(r['ranks']) == 3
                  and len(r['citations']) == 3 and all(sorted(v) == [0, 1, 2] for v in r['ranks']),
                  'lost request or rival')
            check(all(digest(x) for x in r['citations']), 'citation digest')
            ranks = [0, 1, 2] if spec[3] == 1 else [1, 2, 0]
            ok = r['citations'] == citations and [v[0] for v in r['ranks']] == ranks
            check(r['correct'] is ok and common.setdefault(i, (r['ranks'], r['citations'])) ==
                  (r['ranks'], r['citations']), 'reordered citations')
            for v, k in zip(r['legs'], ('source', 'query'), strict=True):
                current = authority(spec, k)
                session = current['scope']['session']
                identity_key = proof(current)
                if by_session.get(session) != identity_key:
                    book.pop(session, None)
                    by_session[session] = identity_key
                request = sha(payload(spec, k).encode())
                matrix = digest(v['vector_sha256'])
                expected = (request, matrix, current['source'])
                check(common.setdefault((i, k), expected) == expected and v['kind'] == k
                      and v['request'] == request and v['source'] == current['source']
                      and 0 < v['elapsed_ms'] <= 240000, 'changed matrix or registration')
                if mode == 'cached' and session in book:
                    start, stored = book[session]
                    check(v['hit'] is True and v['from_index'] == start and expected == stored
                          and 'dispatch' not in v and 'worker' not in v, 'unauthorized hit')
                else:
                    check(v['hit'] is False and 'from_index' not in v and v['worker'] in starts
                          and len(v['input_counts']) == 3 and sum(v['input_counts']) <= 2048
                          and all(type(x) is int and x > 0 for x in v['input_counts']), 'missing work')
                    d = v['dispatch']
                    check(0 <= d['queue_ms'] <= d['elapsed_ms'] <= 240000 and
                          0 < d['ms'] <= 240000 and digest(v['response']), 'dispatch timing')
                    check(common.setdefault(('tokens', request), v['input_counts']) ==
                          v['input_counts'], 'token mismatch')
                    active.add(v['worker'])
                    book[session] = (i, expected)
        check(active == starts and len(params) == 1, 'unobserved worker or settings')
    for mode in set(MODES):
        check(result['summary'][mode] == summary(arms, mode), 'incorrect denominators')
    return result['summary']


def project(root):
    raw = compare(root, ORDER)
    frozen = (root / 'ft25/vectors.json').read_bytes()
    check((encode(raw) + '\n').encode() == frozen, 'changed original observer')
    arms = [arm(r, n, m) for r, n, m in zip(raw['arms'], ORDER, MODES, strict=True)]
    report = {m: summary(arms, m) for m in ('control', 'cached')}
    for m, s in report.items():
        check({k: s[k] for k in (*SCALARS, 'elapsed_ms', 'cold_ms', 'warm_ms')} ==
              raw['summary'][m], 'different frozen metrics')
    result = dict(version='ft25-vector-observation-1', coordinator=RUNTIME, host=PINNED,
                  model=MODEL, build=PIN, runtime=VERSION, role=EMBED, server=SERVER,
                  archive=ARCHIVE, code=code_at(M27), unprojected_sha256=sha(frozen),
                  arms=arms, summary=report, adoptions=0, score=None)
    verify(result)
    return result


if __name__ == '__main__':
    if sys.argv[1] == 'verify':
        print(encode(verify(decode(Path(sys.argv[2]).read_bytes()))))
    else:
        print(encode(project(Path(sys.argv[1]))))
