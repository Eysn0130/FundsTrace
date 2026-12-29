"""Run from the repository root with PYTHONPATH=. and python -B."""

import argparse
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time

import psutil
import uvicorn
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent


def seed(n):
    from app import db

    # A ring of accounts with one extra, initially unchecked payment on the
    # first directed pair. The separate fixture formula is checked after reads.
    db.x(
        """insert into flows(id,case_id,trade_no,trade_time,payer_account,
            payee_account,self_account,amount,currency,summary)
        select i,1,'LAB-'||i,timestamp '2026-01-01' + i * interval 1 second,
        'A'||((i-1)%?), 'A'||(i%?), 'A'||((i-1)%?),
        case when i=? then 0.03 when i=2 then 9999999999999999.99 else 10.01 end,
        case when i=2 then 'EUR' else 'CNY' end, 'synthetic-'||i
        from range(1,?) t(i)""",
        [n, n, n, n + 1, n + 2],
    )
    db.x("insert into tracked_flows(case_id,flow_id,canvas_id) select 1,i,0 from range(1,?) t(i)", [n + 1])


def seed_fan(n, fan):
    if fan:
        # Additional outgoing edges on the *same* accounts. Keep n+1 as
        # the separate unchecked edit on A0 -> A1 in both arms.
        from app import db

        db.x(
            """insert into flows(id,case_id,trade_no,trade_time,payer_account,
            payee_account,self_account,amount,currency,summary)
            select ?+j,1,'FAN-'||j,timestamp '2026-01-05'+j*interval 1 second,
            'A0','A'||j,'A0',0.07,'CNY','Extra directed relationship '||j
            from range(2,?) f(j)""",
            [n, fan + 2],
        )
        db.x(
            "insert into tracked_flows(case_id,flow_id,canvas_id) select 1,?+j,0 from range(2,?) f(j)",
            [n, fan + 2],
        )


def serve(n, wasm, ordered=False, stable_wire=False):
    from app import main, graph_transfer

    app = main.app
    if wasm:
        from fastapi.responses import FileResponse

        @app.get('/lab/delta.wasm')
        def module():
            return FileResponse(wasm, media_type='application/wasm')

    if n:
        seed(n)
    spans = []
    # Single-user temporary server. Trace nested production calls, never edit
    # the checkout or change returned values.
    # For exact visual comparisons only, give the opening graph a repeatable
    # first native G6 item. Later timed queries retain the server's wire order.
    opening = ordered or stable_wire

    def trace(module, key):
        original = getattr(module, key)

        def measured_call(*args, **kwargs):
            nonlocal opening
            start = time.perf_counter()
            value = original(*args, **kwargs)
            if opening and key == "_graph":
                value["nodes"].sort(key=lambda row: row["account"])
                value["edges"].sort(key=lambda row: (row["source"], row["target"]))
                opening = stable_wire
            spans.append(
                dict(path=key, end=1000 * (time.perf_counter() - start), delta=bool(kwargs.get("delta")))
            )
            return value

        setattr(module, key, measured_call)

    trace(main, "_graph")
    trace(graph_transfer, "changes")
    trace(graph_transfer, "encode")

    async def measured(scope, receive, send):
        start = time.perf_counter()
        if scope['type'] != 'http':
            return await app(scope, receive, send)
        record = dict(path=scope['path'], size=0)

        async def relay(message):
            if message['type'] == 'http.response.start':
                record.update(status=message['status'], headers=(time.perf_counter() - start) * 1000)
            if message['type'] == 'http.response.body':
                record['size'] += len(message.get('body', b''))
                if not message.get('more_body'):
                    record['end'] = (time.perf_counter() - start) * 1000
                    spans.append(record)
            await send(message)

        await app(scope, receive, relay)

    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    server = uvicorn.Server(uvicorn.Config(measured, log_level='error', loop='asyncio'))
    thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive()
        time.sleep(0.02)
    return server, thread, 'http://127.0.0.1:%d' % sock.getsockname()[1], spans


def stop_service(server, thread):
    """Only for the single disposable service in this runner process."""
    from app import db

    server.should_exit = True
    thread.join(60)
    if thread.is_alive():
        raise TimeoutError('Temporary canvas server did not shut down')
    # Match the repository synthetic preview. Finish under the writer lock
    # before removing FUND_DATA_DIR or starting interpreter teardown.
    db.close()


class Peak:
    """Sample browser and Python runner RSS separately and in the same sweep."""

    def __init__(self):
        self.peak = 0
        self.runner = self.combined = self.samples = self.max_delay = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.sample, daemon=True)

    def sample(self):
        root = psutil.Process()
        while not self.stop.is_set():
            rss = 0
            for process in root.children(recursive=True):
                try:
                    if 'chrom' in process.name().lower():
                        rss += process.memory_info().rss
                except psutil.Error:
                    pass
            runner = root.memory_info().rss
            self.peak = max(self.peak, rss)
            self.runner = max(self.runner, runner)
            self.combined = max(self.combined, runner + rss)
            self.samples += 1
            self.mark()
            self.stop.wait(0.1)

    def mark(self):
        now = time.monotonic()
        self.max_delay = max(self.max_delay, now - self.last)
        self.last = now

    def results(self):
        assert not self.thread.is_alive() and self.samples and self.peak and self.runner
        assert max(self.peak, self.runner) <= self.combined <= self.peak + self.runner
        return dict(
            peakRss=self.peak,
            runnerRss=self.runner,
            combinedRss=self.combined,
            rssSamples=self.samples,
            rssWorstGapMs=self.max_delay * 1000,
        )

    def __enter__(self):
        self.last = time.monotonic()
        self.thread.start()
        return self

    def __exit__(self, *ignored):
        self.stop.set()
        self.thread.join()
        self.mark()


def run(args):
    if args.served:
        from app.main import app
        from workbench import mount

        mount(app, reuse=args.reuse, settle_hover=args.settle_hover)
    server, thread, url, spans = serve(args.n, args.wasm, args.ordered, args.stable_wire)
    if args.served:
        url += '/lab/'
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser, args=['--enable-precise-memory-info'])
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            page.set_default_timeout(90000)
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.on(
                'console', lambda m: print(m.type, m.text[:300], flush=True) if m.type == 'error' else None
            )
            page.on('response', lambda r: print(r.status, r.url, flush=True) if r.status >= 400 else None)
            if args.full_control:
                page.add_init_script(path=HERE / 'full_control.js')
            page.add_init_script(path=HERE / 'probe.js')
            page.add_init_script(path=HERE / 'check.js')
            page.goto(url)
            page.wait_for_function(
                'state.lastGraph?.nodes.length === '
                + str(args.n)
                + ' && !state.graphLoading && !state.firstScreen && !layoutJob'
            )
            if args.served:
                page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
                assert page.evaluate("!!lab.reference && !!ledgerLab && !!canvasCamera && !!canvasExact")
            if args.grid:
                page.evaluate('''() => {
                  for (const row of state.lastGraph.nodes) {
                    const i=Number(row.account.slice(1)), y=Math.floor(i/100);
                    state.positions[row.account]={x:(y%2?99-i%100:i%100)*230,y:y*145};
                  }
                  state.forceFit=false;
                  renderGraph();
                }''')
            page.evaluate("lab.camera()")
            page.wait_for_timeout(300)
            if args.wasm and not args.served:
                page.evaluate("() => { lab.reference = FundsGraphView.createIndex; }")
                page.add_script_tag(path=HERE / 'adapter.js')
                page.evaluate("installCanvasDelta('/lab/delta.wasm')")
            motion = None
            if args.motion:
                from motion import Motion

                motion = Motion(page)
            print(page.evaluate("lab.install()"), flush=True)
            page.evaluate('auditCanvas(%d,false)' % args.n)
            for i in range(2 * args.rounds):
                included = i % 2 == 0
                page.click('#btnFlowOverview')
                box = page.locator(f'#flowTbody .flow-ck[data-id="{args.n + 1}"]')
                box.wait_for()
                assert box.is_checked() != included
                spans.clear()
                with Peak() as peak:
                    if motion:
                        motion.arm()
                    else:
                        page.evaluate('lab.begin()')
                    box.click()
                    page.click('#btnCloseFlowOverview')
                    if motion:
                        sample = motion.drive(args.n + 1, included)
                    else:
                        page.wait_for_function(
                            '([id,target])=>lab.settled(id,target)', arg=[args.n + 1, included]
                        )
                        sample = page.evaluate('lab.end()')
                sample.update(peak.results())
                if args.wasm:
                    stats = page.evaluate('canvasDelta')
                    assert bool(stats.get('fullControl')) == args.full_control
                    assert (stats['wasmBytes'] == 0) == args.full_control
                    assert stats['dirtyNodes'] == 2 and stats['dirtyEdges'] == 3, stats
                    sample['full' if args.full_control else 'rust'] = stats
                    if args.served:
                        sample['served'] = page.evaluate('canvasExact')
                    if args.reuse and args.n < 8000:
                        assert stats.get('reuse', {}).get('partial'), stats
                    if args.n < 8000:
                        assert stats.get('fullDraws') == i + 1, stats
                    assert stats['patches'] == i + 1 and not stats['fallbacks'], sample
                requests = list(spans)
                if args.capture and i < 2:
                    path = Path(args.capture + str(i) + '.json')
                    assert path.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
                    path.write_text(page.evaluate('sceneDigest(true)'))
                    path.with_suffix(".visual").write_text(
                        json.dumps(page.evaluate((HERE / "pixels.js").read_text()))
                    )
                    page.locator('#graphContainer').screenshot(path=path.with_suffix('.png'))
                sample.update(page.evaluate('sceneDigest()'))
                sample.update(page.evaluate('clarity()'))
                sample['frame'] = page.evaluate('auditVisibleFrame()')
                if motion:
                    sample['motion']['hover'] = page.evaluate(
                        '[state.graphView.hoveredAccount,state.graphView.hoveredEdge]'
                    )
                    sample['neutral'] = motion.neutral()
                    if args.capture and i < 2:
                        path.with_suffix('.neutral').write_text(page.evaluate('sceneDigest(true)'))
                        path.with_suffix('.outside').write_text(
                            json.dumps(page.evaluate((HERE / 'pixels.js').read_text()))
                        )
                    sample['matched'] = motion.matched()
                    if args.capture and i < 2:
                        path.with_suffix('.matched').write_text(page.evaluate('sceneDigest(true)'))
                        path.with_suffix('.visits').write_text(
                            json.dumps(page.evaluate((HERE / 'pixels.js').read_text()))
                        )
                sample.update(page.evaluate('([n,add])=>auditCanvas(n,add)', [args.n, included]))
                if args.capture and i < 2:
                    # Force a clean whole-canvas draw only after measuring the
                    # original live frame. Preserve both even if they disagree.
                    page.evaluate("""()=>{
                      const c=state.graph.get('canvas');
                      c._clearFrame();c._drawAll();
                    }""")
                    if motion:
                        sample['matched']['repaint'] = page.evaluate('async()=>(await sceneDigest()).bitmap')
                    path.with_suffix(".repaint").write_text(
                        json.dumps(page.evaluate((HERE / "pixels.js").read_text()))
                    )
                print(json.dumps(dict(n=args.n, add=included, server=requests, **sample)), flush=True)
            assert not errors, errors
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--n', type=int, default=8000)
    parser.add_argument('--browser', default='/usr/bin/chromium')
    parser.add_argument('--rounds', type=int, default=1)
    parser.add_argument('--grid', action='store_true')
    parser.add_argument(
        '--full-control', action='store_true', help='JS full-index phase with the same scene adapter'
    )
    parser.add_argument('--settle-hover', action='store_true')
    parser.add_argument('--reuse', action='store_true', help='research incremental label and node refresh')
    parser.add_argument('--wasm', type=Path)
    parser.add_argument('--capture')
    parser.add_argument('--motion', action='store_true', help='move a trusted pointer during each edit')
    parser.add_argument('--ordered', action='store_true')
    parser.add_argument(
        '--stable-wire',
        action='store_true',
        help='order every server projection for a separate visual control',
    )
    parser.add_argument('--served', action='store_true', help='exercise the complete loopback candidate')
    args = parser.parse_args()
    if args.full_control and not args.served:
        parser.error('--full-control requires --served')
    if args.settle_hover and not args.served:
        parser.error('--settle-hover requires --served')
    if args.served and not args.wasm:
        parser.error('--served requires --wasm')
    with tempfile.TemporaryDirectory(prefix='canvas-') as folder:
        os.environ['FUND_DATA_DIR'] = folder
        run(args)
