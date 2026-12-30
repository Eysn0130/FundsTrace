"""A separate, untimed 2 × 2 test after a trusted fan drawer close.

Replay one production projection on both renderers, with and without the
existing workbench hover script. Capture the actual selected frame first.
Discard the browser after comparing full draws. Never alter the main tests.
"""

import argparse
import base64
import os
from pathlib import Path
import tempfile

from playwright.sync_api import sync_playwright

from focus_order_lab import capture, changed, compare, equal, fields, inspect, pixels
from replay_lab import Permutations
from lab import serve, stop_service
from ledger_input import install, prepare
from ledger_perf_lab import emit

SCRIPT = '<script src="/lab/assets/hover.js"></script>'


def toggle(html, base, settle):
    assert html.count('</body>') == 1 and html.count(SCRIPT) == int(not base)
    if base and settle:
        return html.replace('</body>', SCRIPT + '</body>')
    if not base and not settle:
        return html.replace(SCRIPT, '')
    return html


def compare_draws(page, args, selected, prior, settle):
    # No input or renderer edit is made until the live image is secured.
    evidence = page.evaluate("""()=>{
      const g=state.graph,v=state.graphView,c=g.get('canvas'),el=c.get('el');
      if (c.get('drawFrame') || v.drawingSlice || v.exportDepth || ledgerLab.current ||
          state.graphLoading || G6.version!=='4.8.19') throw Error('unsettled fan');
      const result={live:el.toDataURL(), count:window.canvasHover?.drawn??null};
      const paint=()=>{c._drawAll();return el.toDataURL();};
      const readable=()=>FundsGraphViewport.withVisibleItems(g,v,paint);
      result.raw=paint();
      result.viewport=readable();
      if (result.raw!==paint() || result.viewport!==readable())
        throw Error('unstable reference paint');
      return result;
    }""")
    assert set(evidence) == {'count', 'raw', 'viewport', 'live'}
    count = evidence['count']
    assert (prior is not None) == (count is not None) == settle
    assert not settle or count >= prior
    images = {}
    for key in ('live', 'raw', 'viewport'):
        prefix, data = evidence[key].split(',', 1)
        assert prefix.split(';') == ['data:image/png', 'base64']
        images[key] = base64.b64decode(data, validate=True)
    assert not pixels(images['live'], selected['png'])
    final = capture(page, True, args)
    assert not pixels(images['viewport'], final['png'])
    for key in ['view', 'posture', 'clarity', 'current', 'dense', 'local', 'focused', 'incident', 'muted']:
        assert equal(final[key], selected[key]), key
    assert not (set(fields(selected['scene'], final['scene'])) - {'bitmap'})
    for attr in ('model', 'surface'):
        assert not changed(selected[attr], final[attr], attr, set(), set(), args.n)
    return images, count - prior if settle else None


def run(args):
    from app import main

    install(main.app)
    server, thread, url, _ = serve(0, args.wasm)
    original = main._graph
    try:
        fixture = prepare(url, args.n, args.size)
        main._graph = orders = Permutations(original, False)
        results = {}
        frames = {}
        emit(accounts=args.n, size=args.size, allPages=args.all_pages)
        with sync_playwright() as pw:
            for base, settle in [(True, False), (False, True), (True, True), (False, False)]:
                arm = ('JS' if base else 'Rust') + ('On' if settle else 'Off')
                browser = pw.chromium.launch(executable_path=args.browser)
                try:
                    page = browser.new_page(viewport={'width': 1600, 'height': 1000})
                    documents = []

                    def document(route):
                        response = route.fetch()
                        assert response.ok and response.status == 200
                        body = toggle(response.text(), base, settle)
                        documents.append(body.count(SCRIPT))
                        route.fulfill(
                            status=200,
                            headers={'Cache-Control': 'no-store'},
                            content_type='text/html; charset=utf-8',
                            body=body,
                        )

                    def record(tab, selected, prior):
                        assert arm not in frames and documents == [int(settle)]
                        image, drawn = compare_draws(tab, args, selected, prior, settle)
                        frames[arm] = image
                        emit(
                            config=arm,
                            hoverDraws=drawn,
                            liveRaw=pixels(image['live'], image['raw']),
                            liveViewport=pixels(image['live'], image['viewport']),
                            rawViewport=pixels(image['raw'], image['viewport']),
                        )

                    page.route(url + ('/lab/ledger-control' if base else '/lab/'), document)
                    results[arm] = inspect(
                        page, args, fixture, orders, 'A', bool(results), base, url, after_fan=record
                    )
                    assert documents == [int(settle)] and arm in frames
                finally:
                    browser.close()
        assert orders.selected is None and len(orders.digests) == 3
        deltas = {}
        for a, b in [
            ('JSOff', 'RustOn'),
            ('JSOff', 'JSOn'),
            ('RustOff', 'RustOn'),
            ('JSOff', 'RustOff'),
            ('JSOn', 'RustOn'),
        ]:
            key = a + '-' + b
            changed_visits = compare(key, results[a], results[b])
            report = {k: pixels(img, frames[b][k]) for k, img in frames[a].items()}
            selected = '1 fan selected'
            assert bool(report['live']) == (
                results[a][2][selected]['scene']['bitmap'] != results[b][2][selected]['scene']['bitmap']
            )
            if report['live']:
                assert selected in changed_visits
            deltas[key] = dict(changed=changed_visits, **report)
        emit(deltas=deltas)
        for name in ['JSOff-RustOff', 'JSOn-RustOn']:
            assert not deltas[name]['changed'], 'equal policy mismatch'
        assert all(not e['raw'] and not e['viewport'] for e in deltas.values()), 'full draw mismatch'
        if args.strict and any(e['changed'] for e in deltas.values()):
            raise AssertionError('Preserved hover differences')
    finally:
        try:
            stop_service(server, thread)
        finally:
            main._graph = original


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', required=True, type=Path)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--n', type=int, default=1000)
    cli.add_argument('--size', type=int, default=501)
    cli.add_argument('--all-pages', action='store_true')
    cli.add_argument('--strict', action='store_true')
    args = cli.parse_args()
    args.rounds = 1
    if not 5 <= args.size <= 1000 or args.n < args.size + 16:
        cli.error('Use size 5..1000 and at least size+16 accounts')
    with tempfile.TemporaryDirectory(prefix='canvas-close-') as root:
        os.environ['FUND_DATA_DIR'] = root
        run(args)
