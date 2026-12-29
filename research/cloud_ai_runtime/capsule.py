"""Isolated first-pair collection. No oracle, seed, other runs or outside network."""
from pathlib import Path
import subprocess
import sys

from worker import FIRST,check,sha

BASE=Path(__file__).resolve().parent
BINARY='target/release/ft-lab'
FILES=('driver.py','worker.py','stage.py','control.py','inside.py','meter.py')


def identity(root):
    return {f.name:sha(f.read_bytes()) for f in [root/BINARY,*(BASE/k for k in FILES)]}


def command(root,inputs,output,mode):
    root,inputs,output=(Path(x).resolve() for x in (root,inputs,output))
    check(mode in ('control','serial','paired','paired13','serial1','serial2','probe'),'arm')
    check(not root.is_relative_to(Path.cwd()) and inputs.is_file() and output.is_relative_to(root),
          'scratch scope')
    output.mkdir(mode=0o700)
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--clearenv','--new-session',
          '--setenv','PATH','/usr/bin','--ro-bind','/usr','/usr','--symlink','usr/lib','/lib',
          '--symlink','usr/lib64','/lib64','--proc','/proc','--dev','/dev','--tmpfs','/tmp']
    def expose(src,dest=None):
        check(not src.is_symlink(),'unexpected symlink')
        args.extend(['--ro-bind',src,dest or src])
    for name in ('memory.max','memory.stat','cpu.max'):
        expose(Path('/sys/fs/cgroup')/name)
    for name in FILES:
        expose(BASE/name)
    for name in ('llama.tar.gz','b12548',BINARY,*(r+'.gguf' for r in FIRST)):
        expose(root/name)
    expose(Path('desktop/model-manifest.json').resolve())
    expose(inputs,'/packets')
    return args+['--bind',output,'/results','--chdir',Path.cwd(),
                 '/usr/bin/python3','-B',BASE/'meter.py',BASE/'inside.py',root,mode]


def collect(root,inputs,arm,mode):
    start=identity(root)
    args=command(root,inputs,arm,mode)
    with (arm.parent/(arm.name+'.diagnostic')).open('xb') as out:
        result=subprocess.run(args,stdout=out,stderr=subprocess.STDOUT,env={},timeout=7200)
    check(result.returncode==0,'isolated '+mode+' failed')
    check(start==identity(root),'artifact changed during collection')
    return sha((arm/'receipts').read_bytes())


if __name__=='__main__':
    print(collect(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4]))
