"""Adversarial public read-side checks. No edits to either producer or the five receipts."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys

from alias_readback import Comparison, View, aliases, check, encode, read_inputs, readback, synthetic


def run(folder, transport):
    source = read_inputs(folder, transport)
    snapshot = encode(aliases(*source))
    refused = 0

    def negative(action):
        nonlocal refused
        try:
            action()
        except ValueError:
            refused += 1
            return
        raise AssertionError('unexpected acceptance')

    # A live scope is a host precondition. It cannot be reconstructed from the IDs.
    scope = synthetic()
    valid = View(scope, 10, 1)
    for at in range(3):
        probes = [valid, valid, valid]
        probes[at] = replace(valid, snapshot=replace(scope, grant=object()))
        negative(lambda: readback(folder, transport, scope, iter(probes).__next__))
    negative(lambda: readback(folder, transport, None, lambda: None))
    check(encode(readback(folder, transport, scope, lambda: valid)) == snapshot, 'drift')
    for i in range(25):
        owner, runtime, receipts, rejected, old, *remaining = deepcopy(source)
        pair = owner['observations']['ab']
        rows = pair['cases']
        obs = runtime['observations']
        record = receipts['ab']
        tools = record['cases']['window']['two']['review']['tools']
        end = rejected['cases']['window']['two']['posts'][-1]['response']
        if i == 0:
            owner['peer'] = '0'*40
        elif i == 1:
            rows[0]['verified'] = None
        elif i == 2:
            rows[0]['correlation_id'] = rows[1]['correlation_id']
        elif i == 3:
            rows[0]['correlation_id'] = obs[0]['correlation_id']
        elif i == 4:
            rows.append(deepcopy(rows[0]))
        elif i == 5:
            obs.pop()
        elif i == 6:
            obs[0]['verified'] = False
        elif i == 7:
            obs[0]['tool_chain_sha256'] = obs[1]['tool_chain_sha256']
        elif i == 8:
            pair['archive'] = owner['observations']['ba']['archive']
        elif i == 9:
            record['order'].reverse()
        elif i == 10:
            record['adapter']['arms'][0]['arm'] = 'two'
        elif i == 11:
            tools[0]['result_sha256'] = tools[1]['result_sha256']
        elif i == 12:
            tools[0], tools[1] = tools[1], tools[0]
        elif i == 13:
            tools[0]['arguments_sha256'] = 'b'*64
        elif i == 14:
            record['cases']['window']['two']['posts'][-1]['sha256'] = '1'*64
        elif i == 15:
            end['done'] = True
        elif i == 16:
            end['prefix_sha256'] = 'f'*64
        elif i == 17:
            obs[0]['revision'] = 'f'*40
        elif i == 18:
            obs[0]['correlation_id'] = obs[-1]['correlation_id']
        elif i == 19:
            runtime['evidence_revision'] = 'unknown'
        elif i == 20:
            rows[0]['request_sha256'] = rows[1]['request_sha256']
        elif i == 21:
            owner['observations']['ba']['cases'].pop()
        elif i == 22:
            obs[0]['adopted'] = True
        elif i == 23:
            record['cases']['window']['two']['posts'][-1]['stage_left_s'] = 0
        elif i == 24:
            rejected['eligible_for_speedup'] = True
        negative(lambda: aliases(owner, runtime, receipts, rejected, old, *remaining))
    # A reader cannot depend on the owner's list order for the association.
    owner, runtime, *others = deepcopy(source)
    owner['observations']['ab']['cases'].reverse()
    runtime['observations'].reverse()
    check(encode(aliases(owner, runtime, *others)) == snapshot and refused == 29, 'alias drift')
    return dict(additional_denials=refused, join=golden_cases(source), live=in_flight(source))


def in_flight(source):
    count = 0
    for action in ('edition', 'issuance', 'revision', 'clock', 'evidence', 'duplicate'):
        data = deepcopy(source)
        s = synthetic()
        current = View(s, 11, 2)
        calls = 0

        def live():
            nonlocal calls
            calls += 1
            if calls == 3:
                if action == 'edition':
                    return replace(current, snapshot=replace(s, edition=s.edition+1))
                if action == 'issuance':
                    return replace(current, snapshot=replace(s, issued=s.issued-1))
                if action == 'revision':
                    return replace(current, snapshot=replace(s, revision='0'*40))
                if action == 'clock':
                    return replace(current, monotonic_ns=1)
                if action == 'evidence':
                    data[1]['observations'][0]['verified'] = True
                if action == 'duplicate':
                    reader.read(lambda: data)
            return current

        reader = Comparison(s, live)
        try:
            reader.read(lambda: data)
        except ValueError as error:
            check(str(error) == ('unsupported_scope' if action == 'duplicate' else 'stale'),
                  'unexpected in-flight result')
            count += 1
    check(count == 6, 'changed publication escaped')
    return count


def exercise(source, event):
    data = deepcopy(source)
    owner, side, archives, _, _, golden, _ = data
    row = side['observations'][0]
    pair = owner['observations']['ab']
    record = archives['ab']
    k = row['kind']
    tools = record['cases'][k]['two']['review']['tools']
    scope = synthetic()
    live = View(scope, 10, 1)
    change = live
    if event == 'same_input_crossed_orders':
        row['archive'] = owner['observations']['ba']['archive']
    elif event == 'wrong_archive':
        pair['archive'] = 'c'*64
    elif event == 'moved_revision':
        row['revision'] = 'a'*40
    elif event == 'changed_input':
        row['request_sha256'] = 'f'*64
    elif event == 'changed_source':
        record['cases'][k]['source'] = {}
    elif event == 'missing_case':
        pair['cases'].pop()
    elif event == 'missing_tool':
        tools.pop()
    elif event == 'wrong_arm':
        record['adapter']['arms'][1]['arm'] = 'single'
    elif event == 'ambiguous_alias':
        row['correlation_id'] = side['observations'][1]['correlation_id']
    elif event == 'duplicate_attempt':
        side['observations'].append(deepcopy(row))
    elif event == 'duplicate_result':
        tools[1]['result_sha256'] = tools[0]['result_sha256']
    elif event == 'reordered_results':
        tools[0], tools[1] = tools[1], tools[0]
    elif event == 'unknown_as_failed':
        row['verified'] = False
    elif event == 'delivery_as_verified':
        row['verified'] = row['delivered']
    elif event == 'verified_as_write':
        row['adopted'] = True
    elif event == 'stale_grant':
        change = replace(live, snapshot=replace(scope, grant=object()))
    elif event == 'withdrawn_during_use':
        change = replace(live, revoked=True)
    elif event == 'expired_during_use':
        change = replace(live, epoch_s=scope.until)
    elif event == 'deadline_during_use':
        change = replace(live, monotonic_ns=scope.deadline_ns)
    elif event == 'cancelled_during_use':
        change = replace(live, cancelled=True)
    elif event == 'unknown_join':
        golden['schema'] = 'unknown'
    elif event not in ('replay', 'same_input_distinct_orders', 'distinct_producer_aliases'):
        raise AssertionError('unexpected control')
    views = iter((live, live, change))
    session = Comparison(scope, views.__next__)
    try:
        result = session.read(lambda: data)
        if event == 'replay':
            session.read(lambda: data)
        items = result['observations']
        check(len({r[p]['correlation_id'] for r in items for p in ('business', 'runtime')}) == 8,
              'alias loss')
        check(len({r['attempt_sha256'] for r in items}) == 4 and
              len({r['request_sha256'] for r in items}) == 2, 'order collision')
        return 'matched'
    except ValueError as exc:
        # First refusal remains sticky. Do not consult a newer grant to revive it.
        try:
            session.read(lambda: data)
        except ValueError as retry:
            check(str(exc) == str(retry), 'different refusal')
            return str(exc)
        raise AssertionError('revived comparison')


def golden_cases(source):
    expected = source[-2]['join']
    outcomes = {event: exercise(source, event) for event in expected}
    errors = [event for event in expected if expected[event] != outcomes[event]]
    if errors:
        raise AssertionError('code mismatch ' + ','.join(errors))
    return len(outcomes)


if __name__ == '__main__':
    print(run(Path(sys.argv[1]), Path(sys.argv[2])))
