"""Run a single embedding retention strategy with a private loopback, PID tree and new log."""
from pathlib import Path
import os
import re
import subprocess
import sys
from box_v1 import HERE,ROOT,pressure
from transport_v1 import check,decode,encode,sha
from worker import EMBED

P=HERE.parent
LAB=('stage.py','driver.py','meter.py','worker.py','workloads.py','harness.py')
ADD=('clock_v1.py','bridge_v2.py','retrieve_v2.py')


def run(root,name,mode):
    check(root==root.resolve() and root.is_absolute() and not root.is_relative_to(ROOT)
          and re.fullmatch('vector_[a-z0-9_]{1,24}',name) and mode in ('control','cached'),'store')
    files=[P/x for x in LAB]+[HERE/x for x in ADD]
    primary=root/'target/release/ft-lab'
    secondary=root/'ft25/target/release/ft25-runtime'
    task=root/'ft25'/name
    task.mkdir(mode=0o700)
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--clearenv','--new-session',
          '--setenv','PATH','/usr/bin','--setenv','PYTHONPATH',str(P),
          '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
          '--proc','/proc','--dev','/dev','--tmpfs','/tmp']
    def bind(path,dest=None):
        check(path.is_absolute() and path.resolve()==path and path.exists(),'volume')
        args.extend(['--ro-bind',path,dest or path])
    for f in ('memory.max','memory.stat','cpu.max'):
        bind(Path('/sys/fs/cgroup')/f)
    for f in files:
        bind(f)
    bind(primary)
    bind(secondary,'/lab/ft25-runtime')
    bind(root/'b12548')
    bind(root/'llama.tar.gz')
    bind(root/(EMBED+'.gguf'))
    bind(ROOT/'desktop/model-manifest.json')
    args+=['--bind',task,'/results','--chdir',ROOT,'/usr/bin/python3','-B',P/'meter.py',
           HERE/'retrieve_v2.py',root,mode]

    def versions():
        return {f.name:sha(f.read_bytes()) for f in [*files,primary,secondary,Path(__file__)]}

    report=dict(name=name,mode=mode,code=versions(),
           checkout=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip())
    before=pressure()
    try:
        with (task/'diagnostic').open('xb') as fp:
            result=subprocess.run(args,stdout=fp,stderr=subprocess.STDOUT,env={},timeout=1200)
        report['exit']=result.returncode
        result.check_returncode()
        check(versions()==report['code'] and (task/'retrieval').exists(),'changed')
    finally:
        report['pressure']={k:v-before[k] for k,v in pressure().items()}
        if (task/'meter').exists():
            report['meter']=decode((task/'meter').read_bytes())
        if (task/'retrieval').exists():
            report['sha256']=sha((task/'retrieval').read_bytes())
        with (task/'stamp').open('x') as fp:
            print(encode(report),file=fp)
    check(report['meter']['survivors']==report['pressure']['oom']==0,'cleanup')
    print(name,mode,report['meter']['arm_wall_ms'])


if __name__=='__main__':
    os.umask(0o077)
    run(Path(sys.argv[1]),*sys.argv[2:])
