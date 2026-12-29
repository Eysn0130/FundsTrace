"""Private production relay with a single Rust-controlled model and no external interfaces."""
import os
from pathlib import Path
import re
import subprocess
import sys

from box_v1 import pressure
from replay_deps import check_trees
from vector_box import P,HERE,ROOT,LAB,ADD,EMBED,check,sha,encode,decode

RELAY='9f582e67a83b5c57cb4a4673670c8d0470715644e78f090c636f07b8f9421aee'
MODELS='f610590aae01c1b71bfe9add2d6ca3ae9d5f727241a6ff304ee96f8d1ab3173a'

def run(root,name):
    check(root==root.resolve() and root.is_absolute() and not root.is_relative_to(ROOT)
          and re.fullmatch('relay_[a-z0-9_]{1,24}',name),'store')
    check_trees()
    kg=ROOT/'app/services/knowledge'
    check(sha((kg/'relay.py').read_bytes())==RELAY and sha((kg/'models.py').read_bytes())==MODELS
          and not subprocess.check_output(['git','ls-files','--others','-i','--exclude-standard','--','app']),
          'production source')
    venv=root/'ft25/venv'
    proc=root/'python'
    check((venv/'bin/python').resolve().is_relative_to(proc),'private Python')
    mode='relay'
    files=[P/x for x in LAB]+[HERE/x for x in ADD]+[HERE/'relay_v5.py']
    primary=root/'target/release/ft-lab'
    cg=Path('/sys/fs/cgroup')
    values={k:int(v) for k,v in map(str.split,(cg/'memory.stat').read_text().splitlines())}
    check(int((cg/'memory.max').read_text())>=16*1024**3 and
          values['anon']+values['kernel']<4*1024**3,'RAM')
    check(sha(primary.read_bytes())=='4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3',
          'M22 release')
    task=root/'ft25'/name
    task.mkdir(mode=0o700)
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--clearenv','--new-session',
          '--setenv','PATH','/usr/bin','--setenv','PYTHONPATH',str(P)+':'+str(ROOT),
          '--setenv','LANG','C.UTF-8','--setenv','PYTHONDONTWRITEBYTECODE','1',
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
    bind(venv)
    bind(proc)
    bind(ROOT/'app')
    bind(root/'b12548')
    bind(root/'llama.tar.gz')
    bind(root/(EMBED+'.gguf'))
    bind(ROOT/'desktop/model-manifest.json')
    args+=['--bind',task,'/results','--chdir',ROOT,'/usr/bin/python3','-B',P/'meter.py',
           '-c','import os,sys; os.execv(sys.argv[1],sys.argv[1:])',venv/'bin/python','-B',
           HERE/'relay_v5.py',root]

    def versions():
        return {f.name:sha(f.read_bytes()) for f in [*files,primary,Path(__file__),kg/'relay.py',kg/'models.py']}

    report=dict(name=name,mode=mode,code=versions(),
           checkout=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip())
    before=pressure()
    try:
        with (task/'diagnostic').open('xb') as fp:
            result=subprocess.run(args,stdout=fp,stderr=subprocess.STDOUT,env={},timeout=1200)
        report['exit']=result.returncode
        result.check_returncode()
        check(versions()==report['code'] and (task/'relay').exists(),'changed')
    finally:
        report['pressure']={k:v-before[k] for k,v in pressure().items()}
        if (task/'meter').exists():
            report['meter']=decode((task/'meter').read_bytes())
        if (task/'relay').exists():
            report['sha256']=sha((task/'relay').read_bytes())
        with (task/'stamp').open('x') as fp:
            print(encode(report),file=fp)
    check(report['meter']['survivors']==report['pressure']['oom']==0,'cleanup')
    print(name,mode,report['meter']['arm_wall_ms'])


if __name__=='__main__':
    os.umask(0o077)
    run(Path(sys.argv[1]),*sys.argv[2:])
