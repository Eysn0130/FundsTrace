"""Use the pinned Electron binary with a fresh headless renderer and profile."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from lab import HERE, serve


def run(cli):
    with tempfile.TemporaryDirectory(prefix='canvas-runtime-') as tmp:
        os.environ['FUND_DATA_DIR']=tmp+'/synthetic'
        server,thread,url,_=serve(cli.n,cli.wasm,True)
        try:
            env=dict(HOME=tmp,PATH=os.environ['PATH'],LANG='C.UTF-8',XDG_RUNTIME_DIR=tmp,
                     XDG_CONFIG_HOME=tmp+'/config',XDG_CACHE_HOME=tmp+'/cache',
                     CANVAS_LAB_URL=url,CANVAS_LAB_COUNT=str(cli.n))
            subprocess.run(['xvfb-run','-a','-s','-screen 0 1920x1200x24 -nolisten tcp',
                            str(cli.electron.resolve()),'--disable-gpu',
                            '--user-data-dir='+tmp+'/profile','--disable-dev-shm-usage',
                            str(HERE/'electron_lab.cjs')],env=env,cwd=tmp,check=True,timeout=180)
        finally:
            server.should_exit=True
            thread.join(15)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--electron',type=Path,required=True)
    parser.add_argument('--wasm',type=Path,required=True)
    parser.add_argument('--n',type=int,default=8000)
    run(parser.parse_args())
