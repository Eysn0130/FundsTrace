"""V8 public CPU deadline experiment. Only descriptors and one registered input enter a cell."""
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from driver import CAP, binding, scope
from worker import FIRST, check, decode, encode, sha

SCHEMA = 'ft25-deadline/1'
ORDER = ('observe_a', 'signal_a', 'signal_b', 'observe_b')
REQUEST = '859eb777eca6372a3c13747e49e051592b0d08ea55c4d8bb01bb02e5d6feee92'
M79 = '59cbbb501f5fcf8db1bb3f979e24c150a9d7f2a83f7ec921ade7063335482eca'
SOURCE = '59324af067764f5fd64e5eb484e634ef5f57ecb7a9fa79fc7d8b026c594d681c'


def packet(dev):
    first = decode((dev/'input').read_bytes())[0]
    check(len(first.encode()) == 743 and sha(first.encode()) == REQUEST
          and sha(decode(first)['state'].encode()) == SOURCE, 'wrong development input')
    return first


def owner():
    return scope(1, epoch=3, grant=2)


def plan():
    check(CAP['pair'] == 180000 and tuple(FIRST) == ('d1-2b', 'd3-nano'), 'contract drift')
    roles = {r: dict(threads=2, context=8192, slots=1, output_tokens=0) for r in FIRST}
    return dict(schema=SCHEMA, positions=list(ORDER), cycles=10, mode='paired', roles=roles,
                offers=['cold', 'warm', 'short'], budgets_ms=[180000, 180000, 50], retries=0,
                request=REQUEST, source=SOURCE, request_bytes=743, scope=binding(owner()),
                clock='CLOCK_MONOTONIC', prior=M79, cache=False, tool_calls=0)


def reference(dev):
    """Operator side only. No label, prior reply or source check is exposed to the worker."""
    from decimal import Decimal
    from readback import reconcile
    from score import freeze_check
    packets, labels, _ = freeze_check(dev)
    first = packet(dev)
    body = decode(first)
    proof = reconcile(body['state'])
    counts = {'CNY': 2, 'EUR': 1}
    totals = {'CNY': 3, 'EUR': 1}
    check(packets[0] == first and proof['source_sha'] == SOURCE and
          proof['exact'] == labels[0]['answer'] and proof['counts'] == counts and
          proof['minor'] == totals == {k: Decimal(v)*100 for k, v in labels[0]['totals'].items()}
          and sorted(body['questions']['choice']['criteria']) == sorted([*proof['rivals'], 'unknown']),
          'independent source mismatch')
    old = (BASE/'evidence/ft25_recovery.json').read_bytes()
    check(sha(old) == M79, 'previous receipt')
    prior = decode(old)['suites']['lifetime']
    check(prior['prior_bytes_equal'] is True and prior['request'] == REQUEST
          and set(prior['responses']) == set(FIRST), 'different previous pair')
    return dict(responses=prior['responses'], counts=counts, scale=2, rivals=len(proof['rivals']),
                minor={k: str(v) for k, v in totals.items()})


if __name__ == '__main__':
    dev = Path(sys.argv[1])
    print(sha((encode(plan())+'\n').encode()), sha((encode(reference(dev))+'\n').encode()))
