"""Check clipped and covered titles by panning the unmodified camera controls."""

import argparse
from collections import Counter, defaultdict
import math
import os
from pathlib import Path
import tempfile
import time

from playwright.sync_api import sync_playwright

from interaction_lab import idle
from lab import HERE, Peak, serve, stop_service
from ledger_access_lab import INSPECT, expected_rows, wait_page
from ledger_input import install, oracle, prepare
from ledger_perf_lab import digest, emit, full, measures, verify


def drag(page, points):
    page.locator('#graphContainer').focus()
    page.mouse.move(*points[0])
    idle(page)
    page.evaluate('panCheck.arm()')
    page.keyboard.down('Space')
    try:
        page.mouse.down()
        try:
            page.mouse.move(*points[1], steps=8)
        finally:
            page.mouse.up()
    finally:
        page.keyboard.up('Space')
    sample = page.evaluate('p=>panCheck.finish(p)', points)
    park(page)
    return sample


def park(page):
    page.mouse.move(100, 18)
    idle(page)


def observe(page, target=None):
    record = page.evaluate('t=>panCheck.observe(t)', target)
    assert record['evidence']['mismatched'] == 0
    return record


def read(page, target, point, expected):
    # No canvas API substitutes for this trusted mouse pick.
    page.mouse.click(*point)
    idle(page)
    selected = page.evaluate(
        """t=>t.edge?state.graphView.selectedEdge===t.key:
      state.graphSelection.ids.size===1 && state.graphSelection.ids.has(t.key)""",
        target,
    )
    if not selected:
        return None
    page.locator('#graphContainer').focus()
    page.keyboard.press('Enter')
    wait_page(page, 'events' if target['edge'] else 'observations', 1)
    assert page.evaluate("""t=>(t.edge?edgeWorkspace?.key:nodeWorkspace?.account)===t.key""", target)
    if target['edge']:
        page.locator('#labLedger [data-kind=observations]').click()
    rows = []
    seen = set()
    for step in range(1, 1 + math.ceil(len(expected) / 50)):
        if step > 1:
            page.locator('#labLedger [data-next]').click()
        wait_page(page, 'observations', step)
        ids, chunk = verify(page, 'edge' if target['edge'] else 'node', 'observations', step, expected)
        assert not seen.intersection(ids)
        seen.update(ids)
        rows.extend(chunk)
    assert seen == expected.keys()
    page.click('#btnCloseDrawer')
    idle(page)
    assert page.evaluate('!ledgerLab.current')
    return digest(rows)


def difference(left, right):
    assert left.keys() == right.keys()
    return [k for k in left if left[k] != right[k]]


def exercise(page, fixture, edges, opened):
    accounts, records, _, _ = fixture
    faces = {}
    stats = defaultdict(list)
    counts = Counter()
    for kind in ('mixed', 'edge', 'fan', 'unknown'):
        park(page)
        page.evaluate('kind=>pagingProbe.focus(kind)', kind)
        prior = page.evaluate(INSPECT)
        assert not prior['unmatched'] and not prior['mismatch']
        targets = sorted(prior.pop('impacted'), key=lambda row: (row['edge'], row['key']))
        ref = page.evaluate('captionAudit.inspect(true)')
        assert ref['total'] == prior['total'] and ref['clipped'] == prior['clipped']
        emit(visit=kind, openings=opened, targets=len(targets), **prior)
        faces[kind, 'start'] = {**observe(page)['evidence'], 'targetsDigest': digest(targets)}
        for index, target in enumerate(targets):
            points = page.evaluate('t=>panCheck.plan(t)', target)
            before = observe(page)['evidence']
            outbound = drag(page, points)
            check = observe(page, target)
            pose = check['evidence']
            result = check['result']
            counts['targets'] += 1
            counts['clipped'] += target['clipped']
            counts['controls'] += target['affected']
            counts.update('failed-' + k for k, v in result.items() if not v)
            hit = None
            if opened and all(result[k] for k in ['whole', 'owner', 'exposed', 'free']):
                expected = expected_rows(target, accounts, records, edges)
                hit = read(page, target, check['at'], expected)
                if hit:
                    counts['opened'] += 1
                    counts['entries'] += len(expected)
                else:
                    counts['failed-click'] += 1
            faces[kind, index, 'inward'] = {
                **pose,
                **result,
                'clicked': hit,
                'points': points,
                'px': check['px'],
            }
            back = drag(page, points[::-1])
            end = observe(page)['evidence']
            changes = difference(before, end)
            emit(
                camera=kind,
                index=index,
                openings=opened,
                checks=result,
                previousDifferent=changes,
                clippedInNewView=pose['clipped'],
                overlaps=pose['collisions'],
                blocked=len(pose['blocked']),
                hit=bool(hit),
                outbound=outbound,
                back=back,
            )
            assert page.evaluate('captionAudit.stable()')
            faces[kind, index, 'return'] = end
            if not opened:
                counts.update('return-' + k for k in changes)
            for way, item in [('out', outbound), ('back', back)]:
                for label, value in item.items():
                    stats[way + label].append(value)
    assert counts['targets'] > 0
    emit(phase='read' if opened else 'pan', counts=counts, times={k: measures(v) for k, v in stats.items()})
    return faces, counts


def profile(pw, url, args, fixture, base):
    role = 'full' if base else 'rust'
    accounts, records, peers, number = fixture
    errors = []
    peak = Peak(timeline=True)
    with peak:
        browser = pw.chromium.launch(executable_path=args.browser)
        try:
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            page.set_default_timeout(180000)
            page.on('pageerror', lambda exc: errors.append(str(exc)))
            page.goto(url + ('/lab/ledger-control' if base else '/lab/'))
            page.wait_for_function(
                'n=>state.lastGraph?.nodes.length===n && !state.firstScreen && !layoutJob', arg=args.n
            )
            if not base:
                page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            idle(page)
            assert page.evaluate("G6.version==='4.8.19' && !!window.canvasExact && !!window.ledgerLab")
            for name in ('check.js', 'paging_probe.js', 'caption_check.js', 'pan_check.js'):
                page.add_script_tag(path=HERE / name)
            leaf = page.evaluate(
                'a=>pagingProbe.setup(a)', dict(accounts=accounts, peers=peers, number=number)
            )
            idle(page)
            nodes, edges = oracle(accounts, records, peers, number, leaf)
            key = next(k for k, r in records.items() if r['tag'] == 'SYN-SINGLE-0000')
            for include in (False, True):
                receipt = page.evaluate("([k,b])=>FundsCanvasEditor.membership.set([k],b)", [key, include])
                assert receipt['ok'] and receipt['status'] == 'confirmed'
                idle(page)
                assert page.evaluate('k=>state.lastGraph.tracked_ids.map(String).includes(k)', key) == include
            original = full(page, records, nodes, edges, base)
            emit(started=role, n=args.n, entries=original['ids'], stable=args.stable_wire)
            start = time.monotonic()
            snapshots = {}
            failures = 0
            for opened in [False, True] if args.read else [False]:
                views, counts = exercise(page, fixture, edges, opened)
                snapshots[opened] = views
                failures += sum(v for k, v in counts.items() if k.startswith(('return-', 'failed-')))
                if opened and counts['targets'] != counts['opened']:
                    failures += 1
            finish = time.monotonic()
            assert original == full(page, records, nodes, edges, base)
            assert not errors, errors
        finally:
            browser.close()
    emit(completed=role, issues=failures, memory=peak.results(), active=peak.window(start, finish))
    return (
        snapshots,
        {k: original[k] for k in ('content', 'models', 'ids', 'nodes', 'edges', 'frame')},
        failures,
    )


def run(args):
    from app import main

    install(main.app)
    server, thread, url, _ = serve(0, args.wasm, stable_wire=args.stable_wire)
    try:
        fixture = prepare(url, args.n, args.size)
        with sync_playwright() as pw:
            first = profile(pw, url, args, fixture, not args.reverse)
            second = profile(pw, url, args, fixture, args.reverse)
        assert first[1] == second[1] and first[0].keys() == second[0].keys()
        issues = first[2] + second[2]
        for opened, left in first[0].items():
            right = second[0][opened]
            assert left.keys() == right.keys()
            diffs = Counter()
            for view, a in left.items():
                changes = difference(a, right[view])
                if changes:
                    emit(passWithReads=opened, view=view, differences=changes)
                    diffs.update(changes)
            issues += sum(diffs.values())
            emit(comparison='read' if opened else 'pan', frames=len(left), fields=diffs)
        emit(finished=args.n, strictDifferences=issues)
        if args.strict and issues:
            raise AssertionError('Preserved pan, hit or rendering differences')
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--wasm', type=Path, required=True)
    parser.add_argument('--n', type=int, default=600)
    parser.add_argument('--size', type=int, default=501)
    parser.add_argument('--browser', default='/usr/bin/chromium')
    parser.add_argument('--stable-wire', action='store_true')
    parser.add_argument('--reverse', action='store_true')
    parser.add_argument(
        '--read', action='store_true', help='repeat with a direct click and every source page'
    )
    parser.add_argument('--strict', action='store_true')
    opts = parser.parse_args()
    if not 5 <= opts.size <= 1000 or opts.n < opts.size + 16:
        parser.error('Use size 5 to 1000 and at least size + 16 accounts.')
    with tempfile.TemporaryDirectory(prefix='canvas-pan-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(opts)
