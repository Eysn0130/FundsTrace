"""Audit published timing arithmetic in integer units. No release or scoring decision."""
from decimal import Decimal
import json
import sys

from cpu_replay import artifact, check, digest, encode, snapshot

STUDIES = ('lanes_development', 'lanes_fresh', 'pin_development')
MINUTE_NS = 60_000_000_000


def natural(value):
    check(type(value) is int and 0 <= value < 2**53, 'counter')
    return value


def nearest(n, d):
    """Round a nonnegative rational to the nearest integer, ties to even."""
    check(type(n) is int and type(d) is int and n >= 0 and d > 0, 'ratio')
    q, r = divmod(n, d)
    return q + int(2*r > d or (2*r == d and q % 2 == 1))


def charge_ns(row, prep):
    a, b = natural(row['collection_ns']), natural(row['readback_ns'])
    check(min(a, b, natural(prep)) > 0, 'missing_charge')
    return a+b+prep


def compare(value, numerator, denominator, scale):
    check(type(value) in (int, Decimal) and Decimal(value).is_finite(), 'decimal')
    n, d = value.as_integer_ratio()
    check(n*scale == nearest(numerator*scale, denominator)*d, 'different_total')


def inspect(result, spec):
    modes = result['summary']['modes']
    rows = {r['position']:r for r in result['positions']}
    check(len(rows) == len(result['positions']) == 14 and len(modes) == 7, 'coverage')
    check(list(rows) == spec['positions'] and set(rows) == {
          k+s for k in modes for s in ('_a','_b')}, 'schedule')
    charges = {}
    for k, summary in modes.items():
        visits = [rows[k+s] for s in ('_a','_b')]
        read = sum(natural(v['readback_ns']) for v in visits)
        costs = [charge_ns(v, spec['prep_ns']) for v in visits]
        correct = [natural(v['quality']['both']) for v in visits]
        check(len(summary['rates_per_visit']) == 2 and
              natural(summary['completed']) == natural(summary['offered']) == 48 and
              all(v <= 24 for v in correct) and
              natural(summary['both_correct']) == sum(correct), 'pairs')
        for duration, n, rate in zip(costs, correct, summary['rates_per_visit'], strict=True):
            compare(rate, n*MINUTE_NS, duration, 1_000_000)
        compare(summary['readback_ms'], read, 1_000_000, 1_000)
        compare(summary['charged_ms'], sum(costs), 1_000_000, 1_000)
        compare(summary['both_correct_per_min'], sum(correct)*MINUTE_NS, sum(costs), 1_000_000)
        charges[k] = dict(charged_ns=sum(costs), readback_ns=read,
                          both_correct=sum(correct), visits=len(costs))
    return charges


def audit():
    info, records = snapshot()

    def load(name):
        path = artifact(name)
        raw = path.read_bytes()
        sha = digest(raw)
        check(sha == records[path.stem], 'not_archived')
        return json.loads(raw, parse_float=Decimal), sha

    results = {}
    for name in STUDIES:
        doc, _ = load(name)
        spec, marker = load(name+'_frozen')
        check(doc['commitment'] == marker, 'commitment')
        results[name] = inspect(doc, spec)
    return dict(catalog=info['catalog'], observations=results, admission=False)


if __name__ == '__main__':
    try:
        sys.stdout.buffer.write(encode(audit()))
    except (ArithmeticError, ValueError, KeyError, TypeError, OSError):
        raise SystemExit('unverified timing receipt') from None
