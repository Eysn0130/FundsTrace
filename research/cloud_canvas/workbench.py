"""Loopback-only interactive synthetic candidate or headless smoke test."""

import argparse
import os
from pathlib import Path
import tempfile

from lab import HERE, serve, stop_service


def mount(
    app,
    *,
    probes=False,
    base=False,
    reuse=False,
    reader=False,
    settle_hover=False,
    curves=False,
    captions=False,
    all_tools=False,
    header_controls=False,
):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse, HTMLResponse

    if all_tools:
        if base:
            raise ValueError('Use --all-tools only on the candidate')
        reuse = reader = settle_hover = curves = captions = True
    if not base:
        from unoriented import mount_original

        mount_original(app)
    scripts = (
        'exact.js',
        'camera.js',
        'adapter.js',
        'unoriented.js',
        'drill.js',
        'placement_repaint.js',
        'legend.js',
        'geometry.js',
        'start.js',
    )

    # Opt in separately so matched comparisons keep their original UI.
    if header_controls:
        if base:
            raise ValueError('Header controls require the workbench renderer')
        scripts += ('header_controls.js',)
    if captions:
        scripts += ('captions.js',)
    if curves:
        scripts += ('snapshot.js', 'curve_plan.js', 'curves.js')
    if settle_hover:
        scripts += ('hover.js',)
    if reader:
        scripts += ('print_reader.js', 'atlas.js', 'reader.js')
    if reuse:
        scripts = ('reuse.js',) + scripts
    scripts = () if base else scripts
    observers = ('probe.js', 'check.js') if probes else ()

    @app.get('/lab/assets/{name}')
    def asset(name: str):
        if name not in scripts + observers:
            raise HTTPException(404)
        return FileResponse(HERE / name, media_type='text/javascript')

    @app.get('/lab/')
    def page():
        html = (HERE.parents[1] / 'static/index.html').read_text()
        tags = ''.join(f'<script src="/lab/assets/{file}"></script>' for file in scripts)
        if observers:
            head = ''.join(f'<script src="/lab/assets/{file}"></script>' for file in observers)
            assert html.count('<head>') == 1
            html = html.replace('<head>', '<head>' + head)
        assert html.count('</body>') == 1
        return HTMLResponse(html.replace('</body>', tags + '</body>'), headers={'Cache-Control': 'no-store'})


def smoke(url, args):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.browser)
        page = browser.new_page(viewport={'width': 1600, 'height': 1000})
        page.set_default_timeout(90000)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        if args.all_tools:
            page.add_init_script(path=HERE / 'probe.js')
        page.goto(url)
        page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
        assert page.evaluate("G6.version==='4.8.19' && canvasDelta.updates===1")
        if args.all_tools:
            assert page.evaluate('auditWorkbenchTools()')
        for add in (True, False):
            result = page.evaluate(
                '([id,add])=>FundsCanvasEditor.membership.set([id],add)', [args.n + 1, add]
            )
            assert result['ok'], result
        assert page.evaluate('canvasDelta.patches===2 && !canvasDelta.fallbacks')
        page.evaluate("""async ()=>{
          const item=state.graphView.edgeItems.get('A0=>A1');
          await showEdgeDrawer(item.getModel(),item);
        }""")
        assert page.locator('#edgeTbody tr[data-flow-id]').count() == 1
        page.click('#labLedger [data-kind=observations]')
        page.locator('#labLedger [data-flow="1"]').wait_for()
        assert not errors, errors
        print(page.evaluate('canvasDelta'), flush=True)
        browser.close()


def main(args):
    with tempfile.TemporaryDirectory(prefix='canvas-workbench-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        from app.main import app

        mount(
            app,
            reuse=args.reuse,
            reader=args.reader,
            settle_hover=args.settle_hover,
            curves=args.curves,
            captions=args.captions,
            all_tools=args.all_tools,
            header_controls=args.header_controls,
        )
        server, thread, url, _ = serve(args.n, args.wasm)
        try:
            url += '/lab/'
            if args.smoke:
                smoke(url, args)
            else:
                print(
                    f'Synthetic data only. Open {url} in this workspace. Ctrl+C stops the service.',
                    flush=True,
                )
                thread.join()
        except KeyboardInterrupt:
            pass
        finally:
            stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument(
        '--captions', action='store_true', help='Read or choose any current G6 caption, including overlaps'
    )
    cli.add_argument('--all-tools', action='store_true', help='Enable the combined measured candidate')
    cli.add_argument(
        '--header-controls', action='store_true', help='Offer temporary controls in the browser header'
    )
    cli.add_argument('--settle-hover', action='store_true', help='redraw once after leaving a graph target')
    cli.add_argument(
        '--curves', action='store_true', help='Check automatic curves in a worker after explicit placement'
    )
    cli.add_argument('--reader', action='store_true', help='offer offline HTML lookup in the export dialog')
    cli.add_argument('--reuse', action='store_true', help='research incremental label and node refresh')
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--n', type=int, default=8000)
    cli.add_argument('--smoke', action='store_true')
    cli.add_argument('--browser', default='/usr/bin/chromium')
    args = cli.parse_args()
    if not 5 <= args.n <= 100000 or not args.wasm.is_file():
        cli.error('Provide a built Wasm file and 5 to 100000 synthetic accounts.')
    main(args)
