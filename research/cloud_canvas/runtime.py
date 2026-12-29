"""Use the pinned Electron binary with a private Xvfb renderer and profile."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from lab import HERE, serve, stop_service


def run(cli):
    with tempfile.TemporaryDirectory(prefix='canvas-runtime-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp + '/synthetic'
        from app import main
        from workbench import mount

        mount(main.app, probes=True, base=cli.base, reuse=cli.reuse, all_tools=cli.all_tools)
        server, thread, url, _ = serve(cli.n, cli.wasm, True)
        try:
            env = dict(
                HOME=tmp,
                PATH=os.environ['PATH'],
                LANG='C.UTF-8',
                XDG_RUNTIME_DIR=tmp,
                XDG_CONFIG_HOME=tmp + '/config',
                XDG_CACHE_HOME=tmp + '/cache',
                CANVAS_LAB_URL=url,
                CANVAS_LAB_COUNT=str(cli.n),
                CANVAS_LAB_TOOLS=str(int(cli.all_tools)),
                CANVAS_LAB_ROUNDS=str(cli.rounds),
                CANVAS_LAB_ARM='base' if cli.base else 'rust',
            )
            subprocess.run(
                [
                    'xvfb-run',
                    '-a',
                    '-s',
                    '-screen 0 1920x1200x24 -nolisten tcp',
                    str(cli.electron.resolve()),
                    '--disable-gpu',
                    '--user-data-dir=' + tmp + '/profile',
                    '--disable-dev-shm-usage',
                    str(HERE / 'electron_lab.cjs'),
                ],
                env=env,
                cwd=tmp,
                check=True,
                timeout=180 + 90 * cli.rounds,
            )
        finally:
            stop_service(server, thread)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--electron', type=Path, required=True)
    parser.add_argument('--wasm', type=Path, required=True)
    parser.add_argument('--n', type=int, default=8000)
    parser.add_argument('--base', action='store_true')
    parser.add_argument('--reuse', action='store_true')
    parser.add_argument('--rounds', type=int, default=1)
    parser.add_argument(
        '--all-tools', action='store_true', help='enable reuse, settled hover, curves and offline reader'
    )
    run(parser.parse_args())
