"""Public V7 offer order only. The answer-free generator is separate from readback."""
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from driver import CAP, binding, scope
from worker import EMBED, check, encode, sha
from workloads import DOCS, QUERIES, QUERY_PREFIX

ORDERS = ('eager_ab', 'window_ab', 'window_ba', 'eager_ba')
REQUEST = 'b263ef96a54795c1b5622ad41b199d9c48c2a6ecc2aa0a3971609ddc5649c58b'
THREADS = 4


def request():
    payload = encode(dict(model=EMBED, input=list(DOCS)+[QUERY_PREFIX+q for q in QUERIES]))
    check(sha(payload.encode()) == REQUEST, 'changed request')
    return payload


def owner(label):
    check(type(label) is int and 1 <= label <= 13, 'unknown owner')
    return scope(label, case=label, edition=label, grant=label)


def schedule(order):
    check(order in ('ab', 'ba') and CAP['lookup'] == 240000 and CAP['index'] == 600000, 'scope')
    bg, fg = list(range(1, 9)), list(range(9, 13))
    if order == 'ba':
        bg.reverse()
        fg.reverse()
    # Physical submission IDs are assigned separately by the existing Client.
    return [dict(ticket=i, owner=k, lane='index' if k <= 8 else 'lookup',
                 budget_ms=CAP['index' if k <= 8 else 'lookup'],
                 binding=binding(owner(k)), request=REQUEST)
            for i, k in enumerate([13]+bg*16+fg)]


def digest(v):
    return sha(encode(v).encode())


def commitment():
    schedules = {k: schedule(k) for k in ('ab', 'ba')}
    material = request().encode()
    return dict(schema='ft25-intake/1', order=ORDERS, schedule={k: digest(v) for k, v in schedules.items()},
                threads=THREADS, model=EMBED, request=REQUEST, request_bytes=len(material),
                queued_payload_ceiling=132*len(material), cold_lookup=1, foreground=4, index=128,
                index_sessions=8, tickets_per_index_session=16, grace_s=20, supervisor='serial',
                overtaking_within_scope=False, retries=0, queue_limit=128,
                intake=dict(eager=128, window=8), index_ms=CAP['index'], lookup_ms=CAP['lookup'])


if __name__ == '__main__':
    print(encode(commitment()))
