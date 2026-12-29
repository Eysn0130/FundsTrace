"""Trusted single gestures with an observed G6 pick after surface retirement."""

import argparse
from collections import defaultdict
import json
import math
import os
from pathlib import Path
from statistics import median
import tempfile

from playwright.sync_api import sync_playwright

from interaction_lab import coords, idle, open_page, report
from lab import HERE, Peak, serve, stop_service
from summarize import p95, table
from workbench import mount


ACTIONS = ['select', 'drag', 'pan', 'in', 'out']
TARGET = 'A102'


def check_motion(row, direction):
    kind = row['kind']
    assert row['inputs'] and row['gaps']
    assert abs(sum(row['gaps']) - row['ready']) < 0.001
    assert row['ready'] >= row['tail'] >= 0
    assert row['ready'] >= row['first'] >= 0
    assert all(second >= queue >= 0 for _, queue, second, _ in row['inputs'])
    assert row['after']['selected'] == [TARGET]
    before, after = row['before'], row['after']
    a, b = before['matrix'], after['matrix']
    if kind in ['drag', 'select']:
        assert a == b, row
    if kind == 'drag':
        expected = [x + d * direction / a[0] for x, d in zip(before['node'], (12, 8), strict=True)]
        assert math.dist(after['node'], expected) <= 1.5 / a[0], row
    else:
        assert after['node'] == before['node'], row
    if kind == 'pan':
        assert a[:6] == b[:6] and a[8] == b[8]
        expected = [a[6] + direction * 18, a[7] - direction * 12]
        assert math.dist(b[6:8], expected) <= 1.5, row
    if kind in ['in', 'out']:
        assert row['delta'] == (-100 if kind == 'in' else 100), row
        assert row['anchor'] <= 1.5, row


def gesture(page, kind, sign):
    if kind == 'select':
        page.mouse.click(*page.evaluate('operatorProbe.background()'))
        idle(page)
        assert not page.evaluate('state.graphSelection.ids.size')
    point = page.evaluate('operatorProbe.background()') if kind == 'pan' else coords(page, TARGET)
    x, y = map(round, point)
    page.mouse.move(x, y)
    idle(page)
    # Space intentionally suppresses getShape. Check the pre-gesture
    # target before pressing it and the final one after releasing it.
    page.evaluate('k=>operatorProbe.begin(k)', kind)
    if kind == 'pan':
        page.keyboard.down('Space')
    if kind == 'select':
        page.mouse.click(x, y)
    elif kind in ['drag', 'pan']:
        dx, dy = (12, 8) if kind == 'drag' else (18, -12)
        page.mouse.down()
        page.mouse.move(x + sign * dx, y + sign * dy, steps=3)
        page.mouse.up()
        if kind == 'pan':
            page.keyboard.up('Space')
    else:
        page.mouse.wheel(0, -100 if kind == 'in' else 100)
    row = page.evaluate('operatorProbe.finish()')
    check_motion(row, sign)
    return row


def static_check(page, n):
    return page.evaluate(
        """async n=>{
      const rows=state.graph.getNodes().map(item=>item.getModel());
      const seen=new Set();
      for (const m of rows) {
        if (seen.has(m.id)) throw Error('duplicate account');
        seen.add(m.id);
        const i=Number(m.id.slice(1)), row=Math.floor(i/100);
        if (m.id==='A102') continue;
        const x=((row%2?99-i%100:i%100)-2)*230,y=(row-1)*145;
        if(m.x!==x||m.y!==y) throw Error('unintended movement '+m.id);
      }
      const k='A4=>A5',bend=state.edgeBendPos[k];
      if(seen.size!==n || state.edgeTypes[k]!=='quadratic' || state.edgeLabelPos[k]!==.37 ||
        state.edgeLabelPos['A2=>A3']!==.5 || bend.length!==1 || bend[0].x!==575 || bend[0].y!==-240)
          throw Error('manual geometry changed');
      if (!gestures.pickNode('A102')) throw Error('lost target');
      return {...await sceneDigest(),clarity:clarity(),frame:await auditVisibleFrame()};
    }""",
        n,
    )


def drive(page, args, errors):
    page.add_script_tag(path=HERE / 'journey.js')
    if args.n < 1000:
        page.evaluate('gestures.layout(false)')
        idle(page)
    assert page.evaluate('G6.version') == '4.8.19'
    assert page.evaluate('gestures.pickNode("A102")')
    arm = 'base' if args.base else 'rust'
    # Both arms use identical ordered projections. The separate checkbox
    # matrix measures ordinary GET timing with original post-opening order.
    for added in (True, False):
        before = page.evaluate('gestures.inspect()')
        result = page.evaluate(
            '([id, add])=>FundsCanvasEditor.membership.set([id], add)', [args.n + 1, added]
        )
        assert result['ok'], result
        idle(page)
        after = page.evaluate('gestures.inspect()')
        for k in ['matrix', 'labels', 'bends', 'nodes', 'edges']:
            assert before[k] == after[k], (k, before[k], after[k])
        page.evaluate('([n,a])=>auditCanvas(n,a)', [args.n, added])
        if not args.base:
            stats = page.evaluate('canvasDelta')
            assert not stats['fallbacks'] and stats['patches'] == (1 if added else 2), stats
        report(phase='after edit', n=args.n, arm=arm, added=added, **static_check(page, args.n))
        if not added:
            break
        with Peak() as peak:
            for i in range(args.cycles):
                rows = [gesture(page, kind, 1 if i % 2 == 0 else -1) for kind in ACTIONS]
                assert not errors, errors
                report(phase='cycle', cycle=i, actions=rows, **static_check(page, args.n))
        report(phase='memory', **peak.results())
        page.evaluate('n=>auditCanvas(n,true)', args.n)
    assert not errors, errors


def run(args):
    if args.base and args.all_tools:
        raise ValueError('Use --all-tools only on the candidate')
    if not args.base:
        from app import main

        mount(main.app, reuse=True, all_tools=args.all_tools)
    server, thread, url, _ = serve(args.n, args.wasm, True, True)
    try:
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser, args=['--enable-precise-memory-info'])
            page = open_page(browser, url if args.base else url + '/lab/', args, errors)
            drive(page, args, errors)
            browser.close()
    finally:
        stop_service(server, thread)


def summary(paths, cycles):
    timing, compared = [], []
    samples = {}
    for arm, path in zip(('base', 'rust'), paths, strict=True):
        results = [json.loads(s) for s in path.read_text().splitlines() if s.startswith('{"phase"')]
        assert results[0]['arm'] == results[-1]['arm'] == arm
        assert results[0]['added'] and not results[-1]['added'] and results[-2]['phase'] == 'memory'
        n = results[0]['n']
        assert n == results[-1]['n']
        by_kind = defaultdict(list)
        trial = [r for r in results if r['phase'] == 'cycle']
        assert len(trial) == cycles and len(results) == cycles + 3
        for i, r in enumerate(trial):
            assert r['cycle'] == i and [v['kind'] for v in r['actions']] == ACTIONS
            for v in r['actions']:
                check_motion(v, 1 if i % 2 == 0 else -1)
                by_kind[v['kind']].append(v)
        samples[arm] = [results[0], *trial, results[-1]]
        for kind, rows in by_kind.items():
            events = [e for r in rows for e in r['inputs']]
            gaps = [g for r in rows for g in r['gaps']]
            timing.append(
                [
                    n,
                    arm,
                    kind,
                    len(rows),
                    len(events),
                    p95([e[1] for e in events]),
                    p95([e[2] for e in events]),
                    median(r['ready'] for r in rows),
                    p95([r['ready'] for r in rows]),
                    max(r['ready'] for r in rows),
                    p95([r['tail'] for r in rows]),
                    p95(gaps),
                    max(gaps),
                    max(r['anchor'] or 0 for r in rows),
                ]
            )
    pairs = list(zip(samples['base'], samples['rust'], strict=True))
    assert pairs[0][0]['n'] == pairs[0][1]['n']
    for a, b in pairs:
        for k in ('phase', 'cycle', 'added'):
            assert a.get(k) == b.get(k)
    poses = [
        (x, y) for a, b in pairs for x, y in zip(a.get('actions', []), b.get('actions', []), strict=True)
    ]
    compared.append(
        [
            n,
            len(poses),
            sum(x['after'] == y['after'] for x, y in poses),
            len(pairs),
            sum(a['nodeHash'] == b['nodeHash'] and a['edgeHash'] == b['edgeHash'] for a, b in pairs),
            *[sum(a[k] == b[k] for a, b in pairs) for k in ['camera', 'clarity', 'bitmap']],
            *[sum(a['frame'][k] == b['frame'][k] for a, b in pairs) for k in ['labels', 'positions', 'hits']],
        ]
    )
    table(
        'N Arm Action Count Events Dispatch95 TwoFrames95 Ready50 Ready95 Worst Release95 Gap95 MaxGap AnchorPx'.split(),
        timing,
    )
    table('N Steps Pose Views Models Camera Clarity Bitmap Text Positions Owners'.split(), compared)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--n', type=int, default=8000)
    cli.add_argument('--cycles', type=int, default=20)
    cli.add_argument(
        '--all-tools', action='store_true', help='Enable reuse, settled hover, curves and the export reader'
    )
    cli.add_argument('--base', action='store_true')
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--wasm', type=Path)
    cli.add_argument('--compare', type=Path, nargs=2, metavar=('BASE', 'RUST'))
    args = cli.parse_args()
    if args.compare:
        summary(args.compare, args.cycles)
    elif not args.wasm or args.n < 144 or args.cycles < 1:
        cli.error('Supply the Wasm module, at least 144 accounts and a positive cycle count')
    else:
        with tempfile.TemporaryDirectory(prefix='canvas-journey-') as directory:
            os.environ['FUND_DATA_DIR'] = directory
            run(args)
