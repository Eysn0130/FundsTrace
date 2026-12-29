"""Watch retired publications across real add, history and remove operations."""

import argparse
from statistics import median
import math
import os
from pathlib import Path
import tempfile
import time

from playwright.sync_api import sync_playwright

from interaction_lab import idle, open_page, report
from lab import Peak, serve, stop_service
from workbench import mount


WATCH = """()=>{
    const old=[];
    function capture() {
      const data=state.lastGraph, idx=state.graphView.fullIndex, frame=graphFrames.get(data);
      old.push({graph:new WeakRef(data),index:new WeakRef(idx),frame:frame && new WeakRef(frame)});
    }
    function check() {
      const history=FundsCanvasEditor.history.status();
      const live={};
      for (const field of ['graph','index','frame']) {
        live[field]=old.flatMap((sample,i)=>sample[field]?.deref()?[i]:[]);
      }
      return {live,edits:old.length,history:history.count,bytes:history.bytes,
        wasm:window.canvasDelta?.wasmBytes || 0, patches:window.canvasDelta?.patches || 0,
        fallbacks:window.canvasDelta?.fallbacks || 0};
    }
    window.publications={capture,check};
}"""


def observe(page, args):
    session = page.context.new_cdp_session(page)
    session.send('Performance.enable')
    page.evaluate(WATCH)
    initial = page.evaluate('gestures.inspect()')
    account = 'A102' if args.n >= 1000 else 'A0'
    samples = []
    elapsed = []

    def measure():
        idle(page)
        # A second task boundary releases kept-alive targets from the prior
        # observation. These collections are outside the edit timing.
        page.evaluate('()=>new Promise(ok=>requestAnimationFrame(()=>ok(true)))')
        for _ in range(2):
            session.send('HeapProfiler.collectGarbage')
        data = {v['name']: v['value'] for v in session.send('Performance.getMetrics')['metrics']}
        row = page.evaluate('publications.check()')
        row.update(heap=data['JSHeapUsedSize'], dom=data['Nodes'], listeners=data['JSEventListeners'])
        report(**row)
        assert row['history'] <= 40 and row['bytes'] <= 8 * 1024**2
        assert row['fallbacks'] == 0
        samples.append(row)

    commands = [
        'membership.set([' + str(args.n + 1) + '],true)',
        'history.undo()',
        'history.redo()',
        'membership.set([' + str(args.n + 1) + '],false)',
    ]
    page.evaluate('n=>auditCanvas(n,false)', args.n)
    measure()
    with Peak() as peak:
        for i in range(args.cycles * 4):
            page.evaluate('publications.capture()')
            command = commands[i % 4]
            start = time.monotonic()
            result = page.evaluate('FundsCanvasEditor.' + command)
            assert result is True or (isinstance(result, dict) and result.get('ok')), (i, result)
            idle(page)
            elapsed.append(1000 * (time.monotonic() - start))
            active = i % 2 == 0
            now = page.evaluate('gestures.inspect()')
            assert now['tracked'] == args.n + int(active)
            assert math.dist(initial['matrix'], now['matrix']) < 0.01, (i, now['matrix'])
            for field in ['labels', 'bends', 'nodes', 'edges']:
                assert initial[field] == now[field], (i, field)
            page.evaluate('([n,add])=>auditCanvas(n,add)', [args.n, active])
            assert page.evaluate('id=>gestures.pickNode(id)', account), (i, account)
            if (i + 1) % (args.interval * 4) == 0 or i + 1 == args.cycles * 4:
                measure()
    final = samples[-1]
    report(
        arm='base' if args.base else 'rust',
        n=args.n,
        edits=len(elapsed),
        **peak.results(),
        medianMs=median(elapsed),
        p95Ms=sorted(elapsed)[math.ceil(0.95 * len(elapsed)) - 1],
        worstMs=max(elapsed),
        retiredAlive={k: len(v) for k, v in final['live'].items()},
        change={k: final[k] - samples[0][k] for k in ('heap', 'dom', 'listeners', 'wasm')},
    )
    assert final['edits'] == args.cycles * 4
    if not args.base:
        assert final['patches'] > 0
    if args.strict:
        assert not any(final['live'].values()), final


def run(args):
    if args.base and args.all_tools:
        raise ValueError('Use --all-tools only on the candidate')
    if not args.base:
        from app import main

        mount(main.app, reuse=args.reuse, all_tools=args.all_tools)
    server, thread, url, _ = serve(args.n, args.wasm, True)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser, args=['--enable-precise-memory-info'])
            errors = []
            page = open_page(browser, url + ('/' if args.base else '/lab/'), args, errors)
            observe(page, args)
            assert not errors, errors
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--n', type=int, default=8000)
    cli.add_argument('--cycles', type=int, default=5)
    cli.add_argument('--interval', type=int, default=1)
    cli.add_argument(
        '--all-tools', action='store_true', help='Enable reuse, settled hover, curves and the export reader'
    )
    cli.add_argument('--base', action='store_true')
    cli.add_argument('--reuse', action='store_true')
    cli.add_argument('--strict', action='store_true')
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    args = cli.parse_args()
    if min(args.cycles, args.interval) < 1 or args.n < 32:
        cli.error('Use at least 32 accounts, positive cycle and sampling counts.')
    with tempfile.TemporaryDirectory(prefix='canvas-lifetime-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(args)
