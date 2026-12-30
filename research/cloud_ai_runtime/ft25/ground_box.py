"""Operator-only grounded series. No scoring or evidence archive is mounted."""
from pathlib import Path
import os
import subprocess
import sys

import ground_plan as plan
from ground_plan import P, check, digest, encode, pin, review
import qcpu_box as q
from lane_panel import HERE, ROOT, head, original, pressure, room, write, locked
from harness import PROFILE, inventory
from worker import CLOCK, EMBED, QWEN, decode, stage, verify_server

REGISTRATION='c010e717a29b9c23b9976978ed24cbe0d37eb57b'
RELEASE='786145afd3ca60c922df7f85e515acc7521ee564'
APPROVAL='90a83ec48a57a2efbd7f83e0acf58c6d1cedbe82081019cedb33b6f8808fae55'
BINARY='46adc9373b18f37f5556b3f7e7a480f24bd22cb45f085adba6718159d2039451'
EARLIER='f5cc7433db6a459cc5363a33a93f2ab07dee8092c8d160a33457e238307162b1'
PRIOR_CHECKOUT='f8c2d600e32835c6e606b35cf65ba2e1816845cf'
REGISTRY='d6d777fbbce91184dcc6eb1be3628feac348063b18e871b51c6ba5a2dd3194cd'
EXTRA=('live.py','live_box.py','live_plugin.mjs','sessions.py','citation.py','skill_probe.mjs')
# Public host-side dependency closure, including the legacy readers.
# Commit file identities only. These extra files are never guest mounts.
AUDIT='77126b8dfea9daee4d9038e5132be3864630f922'
READERS=(
    'ablation_report.py', 'capsule.py', 'checked.py',
    'ft25/box_v1.py', 'ft25/box_v2.py', 'ft25/bridge_v2.py',
    'ft25/clock_v1.py', 'ft25/intake_spec.py', 'ft25/lookup_box.py',
    'ft25/lookup_readback.py', 'ft25/lookup_v6.py', 'ft25/metrics.py',
    'ft25/panel_public.py', 'ft25/publish_replay.py', 'ft25/qcpu_probe.py',
    'ft25/query_plan.py', 'ft25/qwen_profiles.py', 'ft25/readback_v1.py',
    'ft25/recovery_public.py', 'ft25/replay_deps.py', 'ft25/retrieve_v2.py',
    'ft25/session_public.py', 'ft25/summary.py', 'ft25/test_intake_spec.py',
    'ft25/transport_v1.py', 'ft25/vector_box.py', 'ft25/vector_public.py',
    'ft25/vector_report.py', 'holdout.py', 'interaction_report.py',
    'isolate.py', 'live_report.py', 'paired_summary.py',
    'resilience_report.py', 'session_report.py', 'sourcebook.py',
)
GUEST=('ground_plan.py','ground_live.py')
ENTRY=('ground_box.py','ground_observe.py','ground_verify.py')


def selection():
    import qcpu_ms_verify
    raw=(P/'evidence/ft25_qcpu_ms.json').read_bytes()
    report=decode(raw)
    check(pin(report)==digest(raw)==EARLIER,'comparison')
    qcpu_ms_verify.verify(report,PRIOR_CHECKOUT)
    plan.previous()
    design=plan.selection(report)
    check(pin(design)==REGISTRY,'registration')
    return design


def code(revision):
    import qcpu_ms_box
    assets=qcpu_ms_box.code(PRIOR_CHECKOUT)
    check(assets==qcpu_ms_box.code(revision),'earlier source')
    files={P/k:review.M22 for k in EXTRA}
    files.update({P/k:AUDIT for k in READERS})
    files.update({HERE/'ground_plan.py':REGISTRATION,HERE/'ground_build.py':RELEASE})
    files.update({HERE/k:revision for k in ('ground_live.py',*ENTRY)})
    for path,ref in files.items():
        raw=path.read_bytes()
        check(original(ref,path)==raw==original(revision,path) and path.name not in assets,'source')
        assets[path.name]=digest(raw)
    return assets


def binary(root):
    return root/'ft25/ground-target-1/release/ft25-ground'


def identity(root,full=False):
    import ground_build
    raw=(P/'evidence/ft25_ground_build.json').read_bytes()
    check(digest(raw)==APPROVAL,'approval')
    if full:
        proof=ground_build.verify(RELEASE,raw,APPROVAL,(root,'first'))
        check(proof['identity']['sha256']==BINARY and proof['local_bytes_compared'],'staged')
    for path,key in ((q.panel.bins(root)[0],review.SUPERVISOR),(binary(root),BINARY)):
        check(path.resolve()==path and digest(path.read_bytes())==key,'binary')


def inspect(root):
    from ground_live import PROGRAM
    room(root)
    design=selection()
    assets=code(head())
    identity(root,True)
    check(PROGRAM==design['program'],'script')
    inventory(root)
    for k in ('b12548','b13368'):
        if k=='b12548' or 'release' in design['profiles']:
            check(digest(verify_server(root,k).read_bytes())==review.SERVERS[k][1],'archive')
    if 'ik' in design['profiles']:
        foreign=root/'upstream/ik-build'
        check(digest((foreign/'server.json').read_bytes())==review.IK_RECEIPT
              and digest((foreign/'bin/llama-server').read_bytes())==review.SERVERS['ik'][1],'foreign')
    files={w['id']:w for w in stage.manifest()}
    for role in (EMBED,QWEN):
        stage.verify(root/(role+'.gguf'),files[role]['bytes'],files[role]['sha256'])
    return dict(design=REGISTRY,program=PROGRAM,inputs=pin(assets),files=len(assets),offers=10*len(design['positions']))


def isolate(root,profile,material,out):
    check(profile in ('resident',*review.PARAMS) and out.is_dir() and out==out.resolve()
          and out.is_relative_to(root/'ft25') and material.parent==out.parent,'namespace')
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--clearenv','--new-session',
          '--setenv','PATH','/usr/bin','--setenv','PYTHONPATH',str(P),
          '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
          '--proc','/proc','--dev','/dev','--tmpfs','/tmp']

    def mount(path,target=None):
        check(path.is_absolute() and path==path.resolve() and path.exists(),'mount')
        args.extend(['--ro-bind',path,target or path])

    for k in q.panel.LIMITS:
        mount(Path('/sys/fs/cgroup')/k)
    node,dsh=inventory(root)
    for path in (*(P/k for k in (*q.PROGRAM,*EXTRA)),*(HERE/k for k in (*q.GUEST,*GUEST)),
                 q.panel.MANIFEST,q.panel.bins(root)[0],root/'llama.tar.gz',root/'b12548',
                 node,dsh,root/'dsh.path',PROFILE.absolute(),root/(EMBED+'.gguf'),root/(QWEN+'.gguf')):
        mount(path)
    if profile=='ik':
        mount(root/'upstream/ik-build/bin/llama-server')
        mount(root/'upstream/ik-build/server.json')
    if profile=='release':
        mount(root/'b13368.tar.gz')
        mount(root/'b13368')
    if profile!='resident':
        mount(binary(root),'/lab/ft25-ground')
    mount(material,'/lab/material')
    return args+['--bind',out,'/results','--chdir',ROOT,'/usr/bin/python3','-B',
                 P/'meter.py',HERE/'ground_live.py',root]


def specification(revision):
    design=selection()
    return dict(design=design,registration=REGISTRATION,inputs=code(revision),revision=revision,
                source=RELEASE,build=APPROVAL,executable=BINARY)


def capture(root,d,name,inputs,spec,parent):
    position=d/name
    path=d/(name+'.material')
    start=CLOCK()
    position.mkdir(mode=0o700)
    write(path,inputs)
    args=isolate(root,inputs['profile'],path,position)
    stamp=dict(position=name,revision=spec['revision'],commitment=pin(spec),material=pin(inputs),parent=parent)
    before=pressure()
    try:
        with (position/'diagnostic').open('xb') as f:
            stamp['exit']=subprocess.run(args,env={},stdin=subprocess.DEVNULL,stdout=f,
                stderr=subprocess.STDOUT,timeout=2700).returncode
        check(stamp['exit']==0 and (position/'measurement').is_file(),'guardian')
        identity(root)
        check(head()==spec['revision'] and digest(path.read_bytes())==stamp['material'],'changed')
        stamp['finished']=True
    finally:
        stamp['collection_ns']=CLOCK()-start
        stamp['pressure']={k:v-before[k] for k,v in pressure().items()}
        for key in ('measurement','meter'):
            if (position/key).is_file():
                stamp[key]=digest((position/key).read_bytes())
        write(position/'stamp',stamp)


def folder(root):
    d=root/'ft25/ground_cohort'
    check(d.resolve()==d,'storage')
    return d


def series(root,revision,collect=False):
    room(root)
    d=folder(root)
    spec=specification(revision)
    names=spec['design']['positions']
    signature=parent=pin(spec)
    if collect:
        check(head()==revision,'revision')
        inspect(root)
        if not d.exists():
            d.mkdir(mode=0o700)
            write(d/'spec',spec)
    else:
        identity(root,True)
        check({p.name for p in d.iterdir() if p.is_dir()}==set(names),'positions')
    check((d/'spec').read_bytes()==(encode(spec)+'\n').encode(),'spec')
    stamps=[]
    for i,name in enumerate(names):
        inputs=dict(profile=name[:-2],binary=BINARY,program=spec['design']['program'])
        if collect and not (d/name/'stamp').exists():
            check(all(not (d/k).exists() and not (d/(k+'.material')).exists() for k in names[i:]),
                  'partial position')
            room(root)
            identity(root)
            check(head()==revision and code(revision)==spec['inputs'],'revision')
            capture(root,d,name,inputs,spec,parent)
        stamp=locked(d,name,revision,signature,parent)
        check(stamp['material']==pin(inputs),'material')
        parent=pin(stamp)
        stamps.append(stamp)
    check(len({r['measurement'] for r in stamps})==len(names),'incomplete series')
    return spec,stamps


def boundary(root,revision):
    d=folder(root)
    spec=specification(revision)
    names=spec['design']['positions']
    check((d/'spec').read_bytes()==(encode(spec)+'\n').encode(),'spec')
    parent=pin(spec)
    n=0
    for name in names:
        if not (d/name/'stamp').exists():
            break
        parent=pin(locked(d,name,revision,pin(spec),parent))
        n+=1
    return dict(closed=n,partial=[k for k in names[n:] if (d/k).exists() or (d/(k+'.material')).exists()],
                chain=parent)


if __name__=='__main__':
    os.umask(0o077)
    op,location,*args=sys.argv[1:]
    root=Path(location)
    if op=='check':
        check(not args,'args')
        result=inspect(root)
    else:
        rev,=args
        if op=='run':
            spec,stamps=series(root,rev,True)
            result=dict(closed=len(stamps),chain=pin(stamps[-1]))
        else:
            check(op=='boundary','operation')
            result=boundary(root,rev)
    print(encode(result))
