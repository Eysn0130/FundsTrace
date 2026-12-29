"""One local CPU workload with read-only assets, private network, PID and CLI namespaces."""
from pathlib import Path
import subprocess
import sys
from harness import inventory,PROFILE
from worker import check,decode,encode,sha,FIRST,QWEN,EMBED

BASE=Path(__file__).resolve().parent
COMMON=('worker.py','stage.py','harness.py','driver.py','meter.py')
PROGRAMS={
 'sessions':('sessions.py','workloads.py','citation.py','skill_probe.mjs','cli_box.py'),
 'dialogue':('dialogue.py',),
 'mixed':('mixed.py','faults.py','workloads.py','dialogue.py'),
 'workloads':('workloads.py','cli_box.py'),
 'interaction':('interaction.py','faults.py','workloads.py','cli_box.py'),
 'flow':('flow.py','workloads.py','cli_box.py','score.py','readback.py','truth.py'),
 'duel':('duel.py','workloads.py','cli_box.py'),
 'ablate':('ablate.py','workloads.py','cli_box.py'),
 'products':('products.py','workloads.py','cli_box.py'),
 'limits':('limits.py','dialogue.py','workloads.py','faults.py'),
 'faults':('faults.py',),
 'lifetime':('lifetime.py','faults.py'),
 'circuit':('circuit.py','faults.py'),
 'cli_play':('cli_play.py','live.py','live_box.py','live_plugin.mjs','sessions.py',
             'workloads.py','citation.py','skill_probe.mjs','cli_box.py'),
 'live':('live.py','live_box.py','live_plugin.mjs','sessions.py','workloads.py',
         'citation.py','skill_probe.mjs','cli_box.py'),
 'probe':('sessions.py','workloads.py','citation.py','skill_probe.mjs','cli_box.py','check_box.py'),
}


def run(root,out,program,*params):
    check(root.is_absolute() and root.is_dir() and root==root.resolve() and
          not root.is_relative_to(Path.cwd()),'external assets')
    check(out.resolve().is_relative_to(root) and out.parent.is_dir() and not out.exists(),
          'new output directory')
    extra=PROGRAMS[program]
    dsh='cli_box.py' in extra
    files=COMMON+extra
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--clearenv','--new-session',
          '--setenv','PATH','/usr/bin','--ro-bind','/usr','/usr','--symlink','usr/lib','/lib',
          '--symlink','usr/lib64','/lib64','--proc','/proc','--dev','/dev','--tmpfs','/tmp']
    def expose(src,dest=None):
        check(src.is_absolute() and src.resolve()==src and src.exists(),'invalid volume')
        args.extend(['--ro-bind',src,dest or src])
    for name in ('memory.max','memory.stat','cpu.max'):
        expose(Path('/sys/fs/cgroup')/name)
    for f in files:
        expose(BASE/f)
    exe=root/'target/release/ft-lab'
    expose(exe)
    expose(root/'llama.tar.gz')
    expose(root/'b12548')
    if program=='duel' and params==('ik',):
        expose(root/'upstream/ik-build/bin/llama-server')
        expose(root/'upstream/ik-build/server.json')
    if program=='ablate' and 'v1.2.0' in params:
        expose(root/'b13368.tar.gz')
        expose(root/'b13368')
    expose(Path.cwd()/'desktop/model-manifest.json')
    if dsh:
        node,stage=inventory(root)
        expose(root/'dsh.path')
        expose(node)
        expose(stage)
        expose(PROFILE.absolute())
    roles={'workloads':[QWEN,EMBED],'cli_play':[QWEN],'interaction':[QWEN],'flow':[*FIRST,QWEN],'duel':[QWEN],'probe':[],'sessions':[QWEN,EMBED],'dialogue':[QWEN],
           'circuit':[FIRST[0],EMBED],'lifetime':list(FIRST),'live':[QWEN,EMBED],'faults':[*FIRST,EMBED],'products':[QWEN,EMBED]}.get(program,[*FIRST,QWEN,EMBED])
    for role in roles:
        expose(root/(role+'.gguf'))
    entry='check_box.py' if program=='probe' else program+'.py'
    argv=[root]
    if program in ('mixed','workloads','interaction','flow','ablate','faults','products','lifetime','circuit','duel'):
        expose(root/'dev/input','/packets')
        argv.append('/packets')
    argv+=['/results/receipts',*params]
    out.mkdir(mode=0o700)
    args+=['--bind',out,'/results','--chdir',Path.cwd(),'/usr/bin/python3','-B',
           BASE/'meter.py',BASE/entry,*argv]
    def pressure():
        return {k:int(v) for k,v in (line.split() for line in
            Path('/sys/fs/cgroup/memory.events').read_text().splitlines())}
    before=pressure()
    def identity():
        return {p.name:sha(p.read_bytes()) for p in [exe,Path(__file__),*(BASE/f for f in files)]}
    start=identity()
    stamp=dict(program=program,args=params,code=start)
    try:
        with (out.parent/(out.name+'.diagnostic')).open('xb') as log:
            result=subprocess.run(args,stdout=log,stderr=subprocess.STDOUT,env={},timeout=7200)
        stamp['returncode']=result.returncode
        stamp['memory_events']={k:v-before[k] for k,v in pressure().items()}
        if (out/'meter').exists():
            stamp['meter']=decode((out/'meter').read_bytes())
        if (out/'receipts').exists():
            stamp['receipts']=sha((out/'receipts').read_bytes())
        check(result.returncode==0,'isolated workload failed')
        check(identity()==start and 'receipts' in stamp,'candidate or result changed')
        measure=stamp['meter']
        check(measure['exit']==measure['survivors']==0 and not stamp['memory_events']['oom']
              and not stamp['memory_events']['oom_kill'],'isolation or memory')
    except BaseException as exc:
        stamp['failure']=type(exc).__name__
        with (out/'failed').open('x') as f:
            print(encode(stamp),file=f)
        raise
    with (out/'pin').open('x') as f:
        print(encode(stamp),file=f)
    print(encode(measure),flush=True)


if __name__=='__main__':
    run(Path(sys.argv[1]),Path(sys.argv[2]),*sys.argv[3:])
