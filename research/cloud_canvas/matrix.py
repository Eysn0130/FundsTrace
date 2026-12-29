"""Serialize independent production and Wasm browser processes; output goes to temp."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def run(
    folder,
    module,
    rounds,
    sizes,
    browser,
    served,
    motion,
    capture,
    stable_wire,
    reuse,
    settle_hover,
    block=0,
    scene_control=False,
    all_tools=False,
):
    reference = 'full' if scene_control else 'base'
    for i, n in enumerate(sizes):
        arms = [reference, 'rust'] if (block + i) % 2 == 0 else ['rust', reference]
        for arm in arms:
            print(n, arm, flush=True)
            command = [
                sys.executable,
                '-B',
                str(Path(__file__).with_name('lab.py')),
                '--n',
                str(n),
                '--grid',
                '--ordered',
                '--rounds',
                str(rounds),
                '--browser',
                browser,
            ]
            if motion:
                command.append('--motion')
            if capture:
                command.extend(['--capture', str(folder / f'{arm}-{n}-capture-')])
            if stable_wire:
                command.append('--stable-wire')
            if arm == 'full':
                command.append('--full-control')
            if arm in ('rust', 'full'):
                command.extend(['--wasm', str(module)])
                if served:
                    command.append('--served')
                    if all_tools:
                        command.append('--all-tools')
                    if settle_hover:
                        command.append('--settle-hover')
                    if reuse:
                        command.append('--reuse')
            with (folder / f'{arm}-{n}.log').open('x') as out:
                subprocess.run(command, check=True, stdout=out, stderr=subprocess.STDOUT)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--rounds', type=int, default=5)
    cli.add_argument(
        '--blocks', type=int, default=1, help='fresh process pairs, reversing which arm runs first each block'
    )
    cli.add_argument('--sizes', nargs='+', type=int, default=[7999, 8000, 8001, 8002])
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--served', action='store_true')
    cli.add_argument('--motion', action='store_true')
    cli.add_argument(
        '--scene-control', action='store_true', help='compare against the same renderer with full JS indexing'
    )
    cli.add_argument(
        '--capture', action='store_true', help='add first-pair diagnostics outside performance runs'
    )
    cli.add_argument(
        '--stable-wire', action='store_true', help='sort every projection for a separate visual control'
    )
    cli.add_argument('--settle-hover', action='store_true')
    cli.add_argument('--reuse', action='store_true')
    cli.add_argument(
        '--all-tools', action='store_true', help='enable reuse, settled hover, curves and offline reader'
    )
    args = cli.parse_args()
    if args.all_tools:
        args.settle_hover = args.reuse = True
    if args.scene_control and not args.served:
        cli.error('--scene-control requires --served')
    if args.settle_hover and not args.served:
        cli.error('--settle-hover requires --served')
    if args.reuse and not args.served:
        cli.error('--reuse requires --served')
    if args.blocks < 1 or args.rounds < 1 or len(set(args.sizes)) != len(args.sizes):
        cli.error('Use positive counts and distinct sizes.')
    folder = Path(tempfile.mkdtemp(prefix='ft-matched-'))
    print(folder, flush=True)
    metadata = {k: v for k, v in vars(args).items() if k != 'wasm'}
    metadata.update(wasmSha256=sha256(args.wasm.read_bytes()).hexdigest(), completed=0)
    manifest = folder / 'workload.json'
    manifest.write_text(json.dumps(metadata))
    for block in range(args.blocks):
        target = folder
        if args.blocks > 1:
            target = folder / f'block-{block + 1}'
            target.mkdir()
            print('block', block + 1, flush=True)
        run(
            target,
            args.wasm,
            args.rounds,
            args.sizes,
            args.browser,
            args.served,
            args.motion,
            args.capture,
            args.stable_wire,
            args.reuse,
            args.settle_hover,
            block,
            args.scene_control,
            args.all_tools,
        )
        metadata['completed'] = block + 1
        manifest.write_text(json.dumps(metadata))
