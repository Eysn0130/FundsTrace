"""Interleave authenticated synthetic graph reads with writes and binding changes."""

import argparse
import os
from pathlib import Path
import tempfile

from playwright.sync_api import sync_playwright

from lab import HERE, serve
from workbench import mount


def run(args):
    from app import main, db

    mount(main.app)
    n = args.n
    server, thread, url, _ = serve(n, args.wasm, True)
    try:
        db.x("insert into cases(name) values ('Synthetic second case')")
        db.x(
            """insert into flows(id,case_id,trade_no,trade_time,payer_account,payee_account,
              self_account,amount,currency,summary) values (?,2,'SECOND',timestamp '2026-03-31',
              'A0','A1','A0',123.45,'EUR','Other synthetic binding')""",
            [n + 2],
        )
        db.x("insert into tracked_flows(case_id,flow_id,canvas_id) values (2,?,0)", [n + 2])
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            page.set_default_timeout(120000)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            for file in ['probe.js', 'check.js', 'binding.js']:
                page.add_init_script(path=HERE / file)

            def open_page():
                page.goto(url + '/lab/')
                page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
                page.evaluate('n=>{window.checks=bindingChecks(n);}', n)

            open_page()
            if args.stream:
                print('stream', page.evaluate('checks.stream()'), flush=True)
            else:
                print('canvas', page.evaluate('checks.setup()'), flush=True)
                for mode in ['reorder', 'canvas', 'case']:
                    print(mode, page.evaluate('m=>checks.retire(m)', mode), flush=True)
                for operation in ['burst', 'conflict', 'switchWrite', 'loseReceipt']:
                    print(operation, page.evaluate('checks.' + operation + '()'), flush=True)
                open_page()
                page.evaluate('checks.confirm(true)')
                print('reopened committed graph', n + 1, flush=True)
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--n', type=int, default=72)
    cli.add_argument('--stream', action='store_true')
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    args = cli.parse_args()
    if args.stream and args.n < 8000:
        cli.error('A streamed full frame requires at least 8000 nodes.')
    with tempfile.TemporaryDirectory(prefix='canvas-binding-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(args)
