"""V9 registration. Only public scheduling factors. No request or answer producer."""
import hashlib
import json
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
ORIGINAL = 'c6b9dbcb2d6d77fb365396399d23bf2cb36f1c14df211cd1881fd37a3a42e2b0'
M22 = '45d5ddae4a68d3425ce01b1b5a3a8c856db098af'
BINARY = '4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3'
PROFILES = ('serial', 'paired13', 'barrier', 'ahead', 'unit', 'two', 'three')
SETS = ('development', 'fresh')
LAYOUT = ((4, 4, 1), (1, 3, 1), (1, 3, 1), (1, 3, 1), (1, 1, 1), (1, 1, 2), (1, 1, 3))


def encode(v):
    return json.dumps(v, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def digest(b):
    return hashlib.sha256(b).hexdigest()


def check(test, reason):
    if not test:
        raise ValueError(reason)


def waves(width):
    check(type(width) is int and width in (3, 6), 'width')
    # Complete original sources in one wave. Reversal follows with new bindings.
    return [[2*(first+i)+offset for i in range(width)]
            for first in range(0, 12, width) for offset in (0, 1)]


def plan():
    profiles = {}
    for name, (d1, d3, count) in zip(PROFILES, LAYOUT, strict=True):
        profiles[name] = dict(supervisor='M22' if name in PROFILES[:2] else 'V9',
                              d1=d1, d3=d3, copies=count, wait_pair=name in PROFILES[:3],
                              concurrent_threads=4 if name == 'serial' else d1+d3*count,
                              reserve_mib=2048+2560+3584*count)
    order = [p+'_a' for p in PROFILES]+[p+'_b' for p in reversed(PROFILES)]
    return dict(schema='ft25-first-queue/1', baseline=M22, supervisor=BINARY, previous=ORIGINAL,
                profiles=profiles, positions=order, schedules={k: waves(w) for k, w in zip(SETS, (6, 3))},
                packets=24, originals=12, offers_per_set=len(order)*24, retries=0, threads=4,
                window=8192, slots_per_process=1, cache=False, output_tokens=0, deadline_ms=180000,
                startup_ms=120000, measured_financial_write=None, adoption_authority=False)


def prior():
    raw = (BASE/'evidence/judge_profiles.json').read_bytes()
    check(digest(raw) == ORIGINAL, 'missing development probe')
    rows = {}
    for record in json.loads(raw)['trials']:
        key = (record['profile'], record['role'])
        if key[0] not in ('threads1', 'threads3'):
            continue
        events = record['events']
        check([x['index'] for x in events] == [0, 4, 1, 5] and key not in rows and
              all(x['byte_match'] is True and x['tokens']['output_tokens'] == 0
                  and x['ms'] > 0 for x in events), 'changed reference')
        rows[key] = [x['ms'] for x in events]
    d1 = rows['threads1', 'd1-2b']
    d3 = rows['threads3', 'd3-nano']
    single = rows['threads1', 'd3-nano']
    check(len(rows) == 4 and all(b > a for a, b in zip(d1, d3, strict=True)), 'relative cost')
    return dict(observations=len(d1), one_d1_ms=round(sum(d1)/4, 3), three_thread_d3_ms=round(sum(d3)/4, 3),
                one_thread_d3_ms=round(sum(single)/4, 3))


if __name__ == '__main__':
    check(len(sys.argv) == 1, 'no options')
    print(digest((encode(plan())+'\n').encode()), encode(prior()))
