"""Serialize independent production and Wasm browser processes; output goes to temp."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def run(folder, module, rounds, sizes, browser, served):
    for i, n in enumerate(sizes):
        arms = ['base','rust'] if i%2==0 else ['rust','base']
        for arm in arms:
            print(n,arm,flush=True)
            command=[sys.executable,'-B',str(Path(__file__).with_name('lab.py')),
                     '--n',str(n),'--grid','--ordered','--rounds',str(rounds),'--browser',browser]
            if arm=='rust':
                command.extend(['--wasm',str(module)])
                if served:
                    command.append('--served')
            with (folder/f'{arm}-{n}.log').open('x') as out:
                subprocess.run(command,check=True,stdout=out,stderr=subprocess.STDOUT)


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('--wasm',type=Path,required=True)
    cli.add_argument('--rounds',type=int,default=5)
    cli.add_argument('--sizes',nargs='+',type=int,default=[7999,8000,8001,8002])
    cli.add_argument('--browser',default='/usr/bin/chromium')
    cli.add_argument('--served',action='store_true')
    args=cli.parse_args()
    folder=Path(tempfile.mkdtemp(prefix='ft-matched-'))
    print(folder,flush=True)
    run(folder,args.wasm,args.rounds,args.sizes,args.browser,args.served)
