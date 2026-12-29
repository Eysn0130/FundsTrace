"""Observe the served Wasm high-water mark as a dense hub changes identity."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import sync_playwright

from lab import HERE, Peak, serve, stop_service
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
            for file in ['probe.js', 'check.js']:
                page.add_init_script(path=HERE / file)
            page.goto(url + '/lab/')
            page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'", timeout=150000)
            assert page.evaluate('G6.version') == '4.8.19'
            config = dict(n=args.n, steps=args.steps, steady=args.steady)
            with Peak() as peak:
                row = page.evaluate((HERE / 'churn.js').read_text(), config)
            first = 5 + args.n + 3 * (args.n - 1)
            later = first + (-1 if args.steady else 1) * (args.n - 1)
            assert row['checked'] == 2 * first + (args.steps - 1) * later
            assert row['checkpoints'][-1][0] == args.steps
            assert not errors, errors
            print(
                json.dumps(dict(**row, **peak.results(), wasm=sha256(args.wasm.read_bytes()).hexdigest())),
                flush=True,
            )
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--n', type=int, default=8000)
    cli.add_argument('--steps', type=int)
    cli.add_argument('--steady', action='store_true', help='Keep the same directed star for every update')
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    args = cli.parse_args()
    if args.steps is None:
        args.steps = args.n
    if not 32 <= args.n <= 10000 or not 2 <= args.steps <= 20000:
        cli.error('This stress fixture uses 32–10000 accounts and 2–20000 updates.')
    with tempfile.TemporaryDirectory(prefix='canvas-capacity-') as temp:
        os.environ['FUND_DATA_DIR'] = temp
        run(args)
