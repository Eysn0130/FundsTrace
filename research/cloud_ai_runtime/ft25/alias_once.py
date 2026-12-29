"""Additional input boundary for the published comparison. No change to either producer."""
from dataclasses import replace
from pathlib import Path
from threading import Lock
import sys

import alias_readback as original

PEER = '13d84805bd285594c657edebc9c60ba452b55e75'
VECTOR = '2d9d2ae9158dd390da1f581baaaa542b6c51c05d53447055c234e1096d58f7e5'
BLOB = '20cb151d38fb288861f909aa38c174f6a45390f4'
RECEIPT = '5c68895fa797bc659a4736a881c5fe27b2963646e99015ba681c9fbadf926b83'


class Once:
    """The host holds its existing read lock through publication. A refusal spends the read."""
    def __init__(self, expected, current):
        self._reader = original.Comparison(expected, current)
        self._spent = False
        self._gate = Lock()

    def read(self, load):
        with self._gate:
            original.check(not self._spent, 'unsupported_scope')
            self._spent = True
        # Load only after the original live grant check. Retain both the immutable input
        # to the old join and its caller-owned source through the last live read.
        raw, record = None, None

        def detached():
            nonlocal raw, record
            record = load()
            raw = original.encode(record).encode()
            return original.decode(raw)

        observed = self._reader.read(detached)
        try:
            current = original.encode(record).encode()
        except (TypeError, ValueError, OverflowError):
            raise ValueError('stale') from None
        original.check(raw == current, 'stale')
        return observed


def vectors(path):
    raw = path.read_bytes()
    original.check(len(raw) == 492 and original.sha(raw) == VECTOR, 'stale')
    v = original.decode(raw)
    original.check(v['schema'] == original.PROFILE and v['synthetic_only'] is True
                   and v['production'] is v['activation'] is False, 'unsupported_scope')
    return v


def reject(call, code):
    try:
        call()
    except ValueError as exc:
        original.check(str(exc) == code, 'changed refusal')
        return
    raise ValueError('unexpected publication')


def positions(packet):
    business = [c for key in original.ORDERS for c in packet[0]['observations'][key]['cases']]
    runtime = packet[1]['observations']
    original.check(len(runtime) == len(business) == 4, 'missing_constraint')
    return business+runtime


def exercise(directory, transport, path):
    definitions = vectors(path)
    rules = definitions['correlation_id']
    source = original.read_inputs(directory, transport)
    anchor = original.encode(source).encode()
    expected = (original.BASE/'ft25_interop_alias.json').read_bytes()
    original.check(original.sha(expected) == RECEIPT, 'other receipt')
    bound = original.synthetic()
    valid = original.View(bound, 10, 1)
    test = Once(bound, lambda: valid)
    published = test.read(lambda: source)
    original.check((original.encode(published)+'\n').encode() == expected
                   and len(published['observations']) == 4, 'changed history')
    reject(lambda: test.read(lambda: source), definitions['repeat'])
    repeats = 1
    bad = missing = containers = 0
    for i in range(len(positions(source))):
        for index in range(len(rules['invalid'])+1):
            state = original.decode(anchor)
            target = positions(state)[i]
            if index == len(rules['invalid']):
                target.pop('correlation_id')
                code = rules['absent']
                missing += 1
            else:
                value = rules['invalid'][index]
                target['correlation_id'] = value
                code = rules['present']
                containers += int(type(value) in (list, dict))
                bad += 1
            subject = Once(bound, lambda: valid)
            reject(lambda: subject.read(lambda: state), code)
            reject(lambda: subject.read(lambda: source), definitions['repeat'])
            repeats += 1

    # No new loader call following either an unsuccessful read or a successful one.
    for event in ('before_read', 'late_change', 'late_withdrawal'):
        state = original.decode(anchor)
        count = loads = 0
        if event == 'before_read':
            positions(state)[-1]['correlation_id'] = []

        def current():
            nonlocal count
            count += 1
            if event == 'before_read' or (event == 'late_withdrawal' and count == 3):
                return replace(valid, revoked=True)
            if event == 'late_change' and count == 2:
                positions(state)[-1]['correlation_id'] = {}
            return valid

        def load():
            nonlocal loads
            loads += 1
            return state

        subject = Once(bound, current)
        reject(lambda: subject.read(load), definitions[event])
        reject(lambda: subject.read(load), definitions['repeat'])
        original.check((loads, count) == ((0, 1) if event == 'before_read' else (1, 3)),
                       'live boundary drift')
        repeats += 1
    original.check((bad, missing, containers, repeats) == (80, 8, 16, 92)
                   and original.encode(source).encode() == anchor, 'coverage or history changed')
    return dict(schema=original.PROFILE, public_vectors=VECTOR, revision=PEER,
                input_receipt=RECEIPT, identical_histories=4, invalid_present=bad, absent=missing,
                included_containers=containers, runtime_invalid=rules['present'],
                historical_peer_container=rules['historical_container'], authority_refusals=3,
                spent_refusals=repeats, measured_financial_write=None)


if __name__ == '__main__':
    print(original.encode(exercise(*map(Path, sys.argv[1:]))))
