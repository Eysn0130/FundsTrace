"""Compare indexing costs in Chromium with a fixed pair of genuine graph reads."""

import argparse
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import sync_playwright

from lab import HERE, serve
from workbench import mount


def run(args):
    from app import main

    mount(main.app)
    server, thread, url, _ = serve(args.n, args.wasm, True)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.add_init_script(path=HERE / 'probe.js')
            page.add_init_script(path=HERE / 'check.js')
            page.goto(url + '/lab/')
            page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'", timeout=120000)
            script = 'row_cost.js' if args.compare_rows else 'index_cost.js'
            result = page.evaluate((HERE / script).read_text(), dict(n=args.n, iterations=args.iterations))
            assert result['frameHints'] == (args.n >= 8000), result
            assert not errors, errors
            print(json.dumps(result), flush=True)
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--n', type=int, default=8000)
    cli.add_argument('--iterations', type=int, default=24)
    cli.add_argument('--compare-rows', action='store_true')
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    args = cli.parse_args()
    if args.n < 5 or args.iterations < 1:
        cli.error('Select at least five accounts and one iteration.')
    with tempfile.TemporaryDirectory(prefix='canvas-index-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(args)
