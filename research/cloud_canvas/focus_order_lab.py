"""Cross two real graph orders and two render paths. Untimed observer."""

import argparse
import base64
from collections import Counter
import io
import json
import math
import os
from pathlib import Path
import tempfile
import zlib

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

from interaction_lab import idle
from lab import HERE, serve, stop_service
from ledger_input import install, oracle, prepare
from ledger_perf_lab import action, digest, emit, full
from replay_lab import Permutations

MODEL = 'id x y size type label fundsLabel controlPoints lane curvePolicy style labelStyle'.split()


class OpeningSwap(Permutations):
    """Change just two opening slots per group. Keep both later projections fixed."""

    def __init__(self, original, swap):
        assert swap in ('first', 'later')
        self.source = original
        self.swap = swap
        self.common = Permutations(original, False)
        super().__init__(self.reorder, False)

    def reorder(self, *args, **kwargs):
        if not self.selected or self.selected[1]:
            # The outer control already replays and checks all six sequences.
            return self.source(*args, **kwargs)
        label, phase = self.selected[0].split()
        assert label in ('A', 'B') and phase in ('open', 'remove', 'restore')
        # Verify complete facts against A before exchanging any opening slots.
        self.common.arm(phase, label == 'B')
        value = self.common(*args, **kwargs)
        if phase == 'open':
            for name, key, keys in [
                ('nodes', lambda r: r['account'], ['R0', 'R1', 'R2']),
                ('edges', lambda r: (r['source'], r['target']), [('R0', 'R1'), ('R1', 'R2'), ('R2', 'R3')]),
            ]:
                rows = value[name]
                rank = {k: i for i, k in enumerate(keys)}
                rows.sort(key=lambda r: rank.get(key(r), 3))
                assert [key(r) for r in rows[:3]] == keys
                if label == 'B':
                    i = 0 if self.swap == 'first' else 1
                    rows[i], rows[i + 1] = rows[i + 1], rows[i]
        return value

    def verify(self):
        assert len(self.common.digests) == 3 and not self.common.selected
        for phase in ['open', 'remove', 'restore']:
            for name in ['nodes', 'edges']:
                a, b = [self.order[arm + ' ' + phase, name] for arm in 'AB']
                assert a.keys() == b.keys()
                differences = {(a[k], b[k]) for k in a if a[k] != b[k]}
                i = 0 if self.swap == 'first' else 1
                assert differences == ({(i, i + 1), (i + 1, i)} if phase == 'open' else set())
            if phase != 'open':
                assert self.digests['A ' + phase] == self.digests['B ' + phase]


def capture(page, after, args):
    row = page.evaluate('focusObserver.after()' if after else 'focusObserver.take()')
    assert row['view']['mismatched'] == 0
    assert len(row['incident']) == len(set(row['incident'])) == args.size
    assert len(row['focused']) == len(set(row['focused']))
    assert len(row['muted']) == len(set(row['muted']))
    assert not set(row['focused']).intersection(row['muted'])
    assert row['dense'] == (args.n > 1000)
    if row['dense']:
        assert len(row['muted']) + len(row['focused']) == args.n
    else:
        assert not row['muted']
    assert row['png'].startswith('data:image/png')
    row['png'] = base64.b64decode(row['png'].split(',', 1)[1], validate=True)
    for name in ['model', 'surface']:
        row[name] = zlib.compress(row[name].encode(), level=1)
    return row


def complete_rows(pages, kind, expected, complete):
    # Compare every field and the actual table body in addition to the
    # independent source and membership checks performed by action().
    initial = 'events' if kind == 'edge' else 'observations'
    modes = [initial]
    if complete:
        modes.append('observations' if kind == 'edge' else 'events')
        if kind == 'fan':
            modes.append('relations')
    count = math.ceil(len(expected) / 50)
    if not complete:
        count = min(count, 2)
    order = [(m, i) for m in modes for i in range(1, count + 1)]
    parts = []
    for raw, (mode, i) in zip(pages, order, strict=True):
        value = json.loads(raw)
        got = value['got']
        assert (value['kind'], value['mode'], got['page']) == (kind, mode, i)
        rows = value['rows']
        assert value['table'] and len(rows) == len(got['rows']) == min(50, len(expected) - 50 * (i - 1))
        if mode != 'relations':
            for row, shown in zip(rows, got['rows'], strict=True):
                assert str(row['id']) == shown[0]
                source = expected[shown[0]]['fields']
                for field, name in [
                    ('amount', '交易金额'),
                    ('currency', '交易币种'),
                    ('trade_time', '交易时间'),
                ]:
                    assert row[field] == source[name], (mode, i, field)
        parts.append((mode, i, digest(rows), digest(value['table']), digest(got)))
    return parts


def paint_visits(page, args, account, donors, arm):
    """Separate camera-only run. Never substitute redraws for a live frame."""
    source = (HERE / 'paint_order.js').read_text()
    coords = page.evaluate("()=>pagingProbe.focus('fan')")
    samples = {}
    for selected in [False, True]:
        name = 'fan selected' if selected else 'fan'
        if selected:
            x, y = (coords['client'][key] for key in ['x', 'y'])
            page.mouse.move(x, y)
            idle(page)
            page.mouse.click(x, y)
            idle(page)
            assert page.evaluate(
                "id=>state.graphSelection.ids.size===1 && state.graphSelection.ids.has(id)", account
            )
        sample = samples[name] = capture(page, selected, args)
        assert not sample.pop('pages', [])
        assert (name in donors) == (arm != 'JSA')
        payload = page.evaluate(source, donors.get(name))
        actual = payload['actual']
        reference = donors.setdefault(name, actual)
        moved = []
        for src, dst in zip(actual, reference, strict=True):
            assert set(src) == set(dst) and len(set(src)) == len(src) == len(dst)
            moved.append(sum(x != y for x, y in zip(src, dst, strict=True)))
        assert len(moved) == 2
        frames = {
            k: base64.b64decode(png.split(',', 1)[1], validate=True) for k, png in payload['frames'].items()
        }
        after = capture(page, True, args)
        assert frames['restored'] == after['png'] or pixels(frames['restored'], after['png']) == 0
        for field in ('incident', 'focused', 'current', 'dense', 'local', 'view', 'posture', 'clarity'):
            assert equal(sample[field], after[field]), ('redraw changed state', field)
        assert set(sample['muted']) == set(after['muted'])
        assert not (set(fields(sample['scene'], after['scene'])) - {'bitmap'})
        for field in ('model', 'surface'):
            assert not changed(sample[field], after[field], field, set(), set(), args.n)
        deltas = draw_changes(sample['png'], frames)
        emit(control=arm, visit=name, traversed=list(map(len, actual)), moved=moved, vsNative=deltas)
        assert not deltas['restored'], 'irreversible redraw'
        if not moved[0]:
            assert not deltas['nodes']
        if not moved[1]:
            assert not deltas['edges']
        sample['paint'] = frames
        sample['traversal'] = actual
    return samples


def draw_changes(live, frames):
    expected = {'native', 'edges', 'nodes', 'both', 'reverse', 'restored'}
    assert frames.keys() == expected
    return {k: pixels(frames['native'], v) for k, v in dict(frames, live=live).items() if k != 'native'}


def inspect(page, args, fixture, orders, label, replay, base, url, donors=None, *, after_fan=None):
    accounts, records, peers, number = fixture
    page.set_default_timeout(180000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    orders.arm(label + ' open', replay)
    page.goto(url + ('/lab/ledger-control' if base else '/lab/'))
    page.wait_for_function(
        'n=>state.lastGraph?.nodes.length===n && !state.firstScreen && !layoutJob', arg=args.n
    )
    if not base:
        page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
    assert page.evaluate("!!window.ledgerLab && G6.version==='4.8.19' && !!window.canvasExact")
    assert page.evaluate('!!window.canvasDelta') != base
    idle(page)
    assert orders.selected is None
    for name in ['check.js', 'paging_probe.js', 'focus_observer.js']:
        page.add_script_tag(path=HERE / name)
    page.add_script_tag(
        content='window.describeFocusSurface=(\n' + (HERE / 'surface.js').read_text() + '\n);'
    )
    initial = page.evaluate('focusObserver.items()')
    leaf = page.evaluate('o=>pagingProbe.setup(o)', dict(accounts=accounts, peers=peers, number=number))
    idle(page)
    nodes, edges = oracle(accounts.copy(), records, peers, number, leaf)
    key = next(k for k, r in records.items() if r['tag'] == 'SYN-SINGLE-0000')
    for include in [False, True]:
        orders.arm(label + (' restore' if include else ' remove'), replay)
        result = page.evaluate('([k,on])=>FundsCanvasEditor.membership.set([k],on)', [key, include])
        assert result['ok'] and result['status'] == 'confirmed'
        idle(page)
        assert page.evaluate('k=>state.lastGraph.tracked_ids.map(String).includes(k)', key) == include
        assert orders.selected is None
    opening = full(page, records, nodes, edges, base)
    assert opening['nodes'] == opening['edges'] == args.n
    page.evaluate('account=>focusObserver.install(account)', accounts['fan'])
    reads = {}
    samples = {}
    events = []
    if donors is not None:
        samples = paint_visits(page, args, accounts['fan'], donors, ('JS' if base else 'Rust') + label)
    for walk in range(1, 1 + args.rounds):
        for kind in ['mixed', 'edge', 'fan', 'unknown']:
            selected = {k: r for k, r in records.items() if kind in r['who']}
            assert len(selected) == (2 if kind == 'unknown' else args.size)
            name = f'{walk} {kind}'
            if kind == 'fan' and after_fan is not None:
                prior = page.evaluate("window.canvasHover?.drawn ?? null")
            observed = action(page, events, kind, selected, args.all_pages)
            sample = samples[name] = capture(page, False, args)
            visual = observed.pop('view')
            if visual:
                assert sample['scene'] == visual['scene'] and sample['posture'] == visual['posture']
            observed['allFields'] = complete_rows(sample.pop('pages'), kind, selected, args.all_pages)
            reads[name] = observed
            if kind == 'fan':
                samples[name + ' selected'] = capture(page, True, args)
                if after_fan is not None:
                    after_fan(page, samples[name + ' selected'], prior)
            emit(
                arm='JS' if base else 'Rust',
                order=label,
                replay=replay,
                visit=name,
                actions=len(events),
                pages=len(observed['allFields']),
                dense=sample['dense'],
                focused=len(sample['focused']),
                visible=sample['view']['visible'],
                wrongOwner=sample['view']['wrongOwner'],
            )
    assert not errors, len(errors)
    assert page.evaluate(
        "!ledgerLab.current && ledgerLab.stats.denied===0 && !state.graphLoading && !document.querySelector('#labOriginal')"
    )
    for sample in samples.values():
        sample['initial'] = initial
    closing = full(page, records, nodes, edges, base)
    for field in ['content', 'models', 'nodes', 'edges', 'ids', 'streams', 'frame', 'updates']:
        assert opening[field] == closing[field], field
    return (
        {k: opening[k] for k in ['content', 'models', 'nodes', 'edges', 'ids', 'streams', 'frame']},
        reads,
        samples,
    )


def unpack(raw, section):
    groups = json.loads(zlib.decompress(raw))
    assert len(groups) == 2
    for group in groups:
        if section == 'model':
            group = [dict(zip(MODEL, row, strict=True)) for row in group]
        keyed = {r['id']: r for r in group}
        assert len(keyed) == len(group)
        yield keyed


def equal(a, b):
    # Python would accept False and 0 anywhere inside a nested paint array.
    if type(a) is not type(b) or a != b:
        return False
    if isinstance(a, list):
        return all(equal(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict):
        return all(equal(x, b[key]) for key, x in a.items())
    return True


def fields(a, b, prefix=''):
    for key in a.keys() | b.keys():
        field = prefix + key
        if key not in a or key not in b:
            yield field
        elif isinstance(a[key], dict) and isinstance(b[key], dict):
            yield from fields(a[key], b[key], field + '.')
        elif not equal(a[key], b[key]):
            yield field


def value_kind(item, path):
    # Preserve the difference between a missing style property, explicit
    # false and a real object without including source values in a log.
    for part in path.split('.'):
        if not isinstance(item, dict) or part not in item:
            return 'absent'
        item = item[part]
    if item is None or isinstance(item, bool):
        return json.dumps(item)
    return {int: 'number', float: 'number', str: 'string', list: 'array', dict: 'object'}[type(item)]


def item_sets(a, b, expected):
    indices = {}
    report = {}
    for phase in ['initial', 'current']:
        for name in ['nodes', 'edges']:
            x, y = a[phase][name], b[phase][name]
            left, right = set(x['passive']), set(y['passive'])
            for record, keys in [(x, left), (y, right)]:
                assert len(keys) == len(record['passive']) <= record['total'] == expected
            first = {x['first']} ^ {y['first']}
            diff = left ^ right
            indices[phase, name] = first, diff
            report[phase + '_' + name] = dict(
                passive=[len(left), len(right)], firstChanged=bool(first), different=len(diff)
            )
    return indices, report


def changed(left, right, kind, current, history, expected=None, indices=None):
    result = {}
    for name, a, b in zip(['nodes', 'edges'], unpack(left, kind), unpack(right, kind), strict=True):
        assert a.keys() == b.keys(), 'item identity changed'
        if expected is not None:
            assert len(a) == expected
        counts = Counter()
        value_types = Counter()
        keys = set()
        for key, x in a.items():
            delta = list(fields(x, b[key]))
            if delta:
                keys.add(key)
                counts.update(delta)
                if kind == 'model':
                    for field in delta:
                        value_types[
                            field + ' ' + value_kind(x, field) + ' -> ' + value_kind(b[key], field)
                        ] += 1
        if keys:
            values = dict(items=len(keys), fields=dict(sorted(counts.items())))
            if value_types:
                assert sum(value_types.values()) == sum(counts.values())
                values['types'] = dict(sorted(value_types.items()))
            if name == 'edges':
                values.update(inCurrent=len(keys & current), outsideSeen=len(keys - history))
            if indices is not None:
                for phase in ['initial', 'current']:
                    first, passive = indices[phase, name]
                    assert (first | passive) <= a.keys()
                    values[phase] = dict(first=len(first & keys), passive=len(passive & keys))
            result[name] = values
    return result


def pixels(left, right):
    if left == right:
        return 0
    a, b = [Image.open(io.BytesIO(raw)).convert('RGBA') for raw in [left, right]]
    assert a.size == b.size
    diff = ImageChops.difference(a, b)
    return sum(count for count, rgba in diff.getcolors(a.width * a.height) if any(rgba))


def describe(row):
    active = set(row['focused'])
    local = [k for k in row['incident'] if k in active]
    return dict(
        dense=row['dense'],
        local=row['local'],
        active=len(active),
        fan=len(local),
        prefix=local == row['incident'][: len(local)],
    )


def compare(label, left, right):
    a, ar, aa = left
    b, br, bb = right
    assert a == b and ar == br, 'facts, pages, articles or target labels differ'
    assert aa.keys() == bb.keys()
    history = set()
    failures = []
    for name, x in aa.items():
        y = bb[name]
        current = set(x['focused']) ^ set(y['focused'])
        history.update(current)
        delta = {}
        for group in ['view', 'scene', 'posture', 'clarity']:
            keys = sorted(fields(x[group], y[group]))
            if keys:
                delta[group] = keys
        for attr in ['dense', 'local', 'incident', 'focused']:
            if x[attr] != y[attr]:
                delta[attr] = True
        if set(x['muted']) != set(y['muted']):
            delta['muted'] = len(set(x['muted']) ^ set(y['muted']))
        indices, report = item_sets(x, y, a['nodes'])
        if any(r['firstChanged'] or r['different'] for r in report.values()):
            delta['items'] = report
        for kind in ['model', 'surface']:
            detail = changed(x[kind], y[kind], kind, current, history, a['nodes'], indices)
            if kind == 'model':
                for group, key in [('nodes', 'nodeHash'), ('edges', 'edgeHash')]:
                    assert (group in detail) == (x['scene'][key] != y['scene'][key]), (
                        'unexplained model digest'
                    )
            if detail:
                delta[kind] = detail
        assert ('paint' in x) == ('paint' in y)
        if 'paint' in x:
            if x['traversal'] != y['traversal']:
                delta['traversal'] = True
            diffs = {k: pixels(v, y['paint'][k]) for k, v in x['paint'].items()}
            if any(diffs.values()):
                delta['fullDraws'] = diffs
        count = pixels(x['png'], y['png'])
        assert bool(count) == (x['scene']['bitmap'] != y['scene']['bitmap'])
        if count:
            delta['pixels'] = count
        emit(
            pair=label,
            visit=name,
            first=describe(x),
            second=describe(y),
            focusDifference=len(current),
            seen=len(history),
            changed=delta,
        )
        if delta:
            failures.append(name)
    return failures


def run(args):
    from app import main

    install(main.app)
    server, thread, url, _ = serve(0, args.wasm)
    original = main._graph
    try:
        fixture = prepare(url, args.n, args.size)
        main._graph = orders = (
            OpeningSwap(original, args.swap) if args.swap else Permutations(original, False)
        )
        donors = {} if args.paint_order else None
        emit(
            accounts=args.n,
            size=args.size,
            rounds=args.rounds,
            allPages=args.all_pages,
            paintOrder=args.paint_order,
            swap=args.swap,
        )
        pairs = {}
        with sync_playwright() as pw:
            for base, label, replay in [
                (True, 'A', False),
                (False, 'B', False),
                (True, 'B', True),
                (False, 'A', True),
            ]:
                browser = pw.chromium.launch(executable_path=args.browser)
                try:
                    page = browser.new_page(viewport={'width': 1600, 'height': 1000})
                    pairs[('JS' if base else 'Rust') + label] = inspect(
                        page, args, fixture, orders, label, replay, base, url, donors
                    )
                finally:
                    browser.close()
        assert orders.selected is None and len(orders.digests) == 6
        if args.swap:
            orders.verify()
            for arm, (_, _, samples) in pairs.items():
                initial = samples['fan']['initial']
                for kind, first, alt in [('nodes', 'R0', 'R1'), ('edges', 'R0=>R1', 'R1=>R2')]:
                    assert initial[kind]['first'] == (
                        alt if arm.endswith('B') and args.swap == 'first' else first
                    ), ('unexpected first G6 item', arm, kind)
        results = {}
        for a, b in [
            ('JSA', 'RustB'),
            ('JSA', 'JSB'),
            ('RustA', 'RustB'),
            ('JSA', 'RustA'),
            ('JSB', 'RustB'),
        ]:
            key = a + '-' + b
            results[key] = compare(key, pairs[a], pairs[b])
        if donors is not None:
            assert set(donors) == {'fan', 'fan selected'}
            results['liveVsFull'] = [
                arm + ' ' + name
                for arm, (_, _, samples) in pairs.items()
                for name, entry in samples.items()
                if pixels(entry['png'], entry['paint']['native'])
            ]
        emit(differences=results)
        assert not results['JSA-RustA'] and not results['JSB-RustB'], 'unequal matched-order output'
        if args.strict and any(results.values()):
            raise AssertionError('Preserved order differences')
    finally:
        try:
            stop_service(server, thread)
        finally:
            main._graph = original


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', required=True, type=Path)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--n', type=int, default=1001)
    cli.add_argument('--size', type=int, default=501)
    cli.add_argument('--rounds', type=int)
    cli.add_argument('--strict', action='store_true')
    cli.add_argument('--all-pages', action='store_true')
    cli.add_argument(
        '--paint-order', action='store_true', help='Separate fan camera test without a drawer walk'
    )
    cli.add_argument(
        '--swap', choices=('first', 'later'), help='Exchange two opening slots in the drawing experiment only'
    )
    args = cli.parse_args()
    if args.swap and not args.paint_order:
        cli.error('--swap requires --paint-order')
    if args.paint_order and (args.all_pages or args.rounds is not None):
        cli.error('Use --paint-order separately, without --rounds or --all-pages')
    if not 5 <= args.size <= 1000 or args.n < args.size + 16 or (args.rounds is not None and args.rounds < 1):
        cli.error('Use size 5..1000, at least size+16 accounts and positive rounds')
    args.rounds = 0 if args.paint_order else (args.rounds or 2)
    with tempfile.TemporaryDirectory(prefix='canvas-order-') as root:
        os.environ['FUND_DATA_DIR'] = root
        run(args)
