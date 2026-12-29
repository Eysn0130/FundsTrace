"""Mixed workload v3. A distinct network, store and PID namespace per client."""
from pathlib import Path
import os
import re
import subprocess
import sys
import time

from box_v1 import ROOT,HERE,REVIEW,TESTS,ROLES,pressure
from box_v2 import PROCEDURE,SKILL,approved_skill
from foreground_v3 import harness
from summary_v3 import check_front,COMMON,PROGRAMS
from replay_deps import check,decode,encode,prepare,sha
from transport_v1 import baseline,load


def run(root,name,mode,*order):
    proc_file=approved_skill()
    front_files=[HERE.parent/f for f in (*COMMON,*PROGRAMS['live'],'isolate.py')]
    front_files.append(root/'target/release/ft-lab')
    check_front({f.name:sha(f.read_bytes()) for f in front_files})
    d=root/'ft25/v1'
    check(root==root.resolve() and root.is_absolute() and not root.is_relative_to(ROOT),'root')
    check(re.fullmatch('mix_[a-z0-9_]{1,30}',name) and mode in ('serial','resident')
        and tuple(order) in (('window','issuer'),('issuer','window')),'only two public workloads')
    out=root/'ft25'/name
    lock=prepare(d)
    check(lock['review']==REVIEW,'unrecognized harness dependency')
    cases=load(d/'transport.json')
    baseline(cases)
    # No prior replies, scores, prompts, trials or private keys are mounted.
    inputs={k:{f:v[f] for f in ('sources','request_bytes','request_sha256','presentation')}
            for k,v in cases.items()}
    pins=decode((d/'public/phase2/linux_pins.json').read_bytes())
    venv=root/'ft25/venv'
    proc=root/'python'
    check((venv/'bin/python').resolve().is_relative_to(proc),'private Python')
    tree=Path((root/'dsh.path').read_text().strip())
    check(tree.parent==root and tree.name.startswith('fundstrace-harness-stage-'),'tree')
    out.mkdir(mode=0o700)
    scopes=out/'runs'
    scopes.mkdir(mode=0o700)
    with (out/'sources').open('x') as fp:
        print(encode(inputs),file=fp)
    lab=Path('/lab')
    ext=lab/'research/cloud_2p1'
    private=ext/'.local/phase2'
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--clearenv','--new-session',
          '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
          '--symlink','usr/bin','/bin','--proc','/proc','--dev','/dev','--tmpfs','/tmp']
    for k,v in dict(PATH='/usr/bin:/bin',HOME='/tmp',LANG='C.UTF-8',OMP_NUM_THREADS='1',
                    OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',PYTHONDONTWRITEBYTECODE='1').items():
        args+=['--setenv',k,v]
    def expose(source,dest=None):
        check(source.is_absolute() and source==source.resolve() and source.exists(),'unsafe volume')
        args.extend(['--ro-bind',source,dest or source])
    for f in ('memory.max','memory.stat','cpu.max','memory.events'):
        expose(Path('/sys/fs/cgroup')/f)
    expose(venv)
    expose(proc)
    for f in lock['files']:
        expose(d/'public'/f,ext/f)
    for f in ('app','desktop/model-manifest.json','desktop/harness/runtime','desktop/review-runtime/profile'):
        if (ROOT/f).is_dir():
            check(not subprocess.check_output(['git','ls-files','--others','-i','--exclude-standard','--',f]),
                  'ignored data in mount')
        expose(ROOT/f,lab/f)
    expose(proc_file,lab/PROCEDURE)
    for f in TESTS:
        expose(ROOT/'tests'/(f+'.py'),lab/'tests'/(f+'.py'))
    args+=['--dir',lab/'static','--dir',private/'models','--dir',private/'tmp','--bind',scopes,private/'runs']
    expose(root/'node-v24.22.3-linux-x64/bin/node',private/'pins/node')
    expose(tree,private/'review-tree')
    cgroup=Path('/sys/fs/cgroup')
    used={k:int(v) for k,v in (line.split() for line in (cgroup/'memory.stat').read_text().splitlines())}
    quota,period=(cgroup/'cpu.max').read_text().split()
    check(int(quota)==4*int(period) and len(os.sched_getaffinity(0))>=4 and
          int((cgroup/'memory.max').read_text())>=16*1024**3 and
          used['anon']+used['kernel']<4*1024**3,'isolated CPU and memory admission')
    expose(root/'llama.tar.gz',private/'pins'/pins['server']['archive'])
    expose(root/'b12548',private/'llama')
    for role in ROLES:
        expose(root/(role+'.gguf'),private/'models'/pins['models'][role]['name'])
    files=[HERE.parent/f for f in ('meter.py','worker.py','stage.py')]
    files+=[HERE/'replay_v1.py',HERE/'replay_v3.py']
    files+=[HERE/'clock_v1.py',HERE/'lease_wave.py']
    for file in files:
        expose(file,lab/file.name)
    args+=['--bind',out,'/results','--chdir',lab,'/usr/bin/python3','-B',lab/'meter.py',
           '-c','import os,sys; os.execv(sys.argv[1],sys.argv[1:])',venv/'bin/python',
           '-B','-u',lab/'replay_v3.py',mode,*order]
    def seals():
        return {f.name:sha(f.read_bytes()) for f in [*files,Path(__file__),HERE/'box_v1.py',proc_file,HERE/'replay_deps.py',
                                                    HERE/'transport_v1.py',HERE/'box_v2.py',HERE/'foreground_v3.py',
                                                    HERE.parent/'isolate.py']}
    stamp=dict(mode=mode,order=order,procedure_file=SKILL,code=seals(),public=REVIEW,pins=lock['pins'],
               checkout=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip())
    before=pressure()
    start=time.monotonic()
    try:
        with (out/'diagnostic').open('xb') as dest:
            stamp['wave']=harness(root,out,mode,order[0],args,dest)
        stamp['exit']=0
        check((out/'meter').is_file() and (out/'finish').is_file() and seals()==stamp['code'],'incomplete')
    finally:
        stamp['wall_s']=round(time.monotonic()-start,3)
        stamp['memory_events']={k:n-before[k] for k,n in pressure().items()}
        for key in ('meter','finish','timeline','procedure','released','resume','wait'):
            if (out/key).exists():
                stamp[key]=sha((out/key).read_bytes())
        with (out/'stamp').open('x') as fp:
            print(encode(stamp),file=fp)
    check(not stamp['memory_events']['oom'],'memory pressure')
    print(name,mode,stamp['exit'],stamp['wall_s'])


if __name__=='__main__':
    os.umask(0o077)
    run(Path(sys.argv[1]),*sys.argv[2:])
