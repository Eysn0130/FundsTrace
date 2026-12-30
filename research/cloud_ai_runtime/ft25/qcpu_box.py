"""Operator-only immutable sequence. The model namespace cannot read prior evidence."""
from pathlib import Path
import os
import subprocess
import sys

import qcpu_plan as plan
from qcpu_plan import M22, P, ORDER, SUPERVISOR, check, digest, encode, pin
import lane_panel as panel
from lane_panel import HERE, ROOT, head, original, pressure, room, write
from harness import PROFILE, inventory
from worker import CLOCK, FIRST, QWEN, decode, stage, verify_server

REGISTRATION = '6089528b49fbece749d031738150c9accdc32991'
RELEASE = 'fb432cdca4b878842e623d3c2d5ec50d2e370e25'
APPROVAL = '0dc8b27849154642327781969eb08b374610e379dd40ccc6ea58adcecf6f6a3f'
BINARY = 'fcd6255e0d05991d6e1514d4d7a6d35bd54269c3d7690b3204bf6afdb4167871'
HOST = 'c0570cab84e6aa47149753e0da32feb35a90807b'
REGISTERED = '68a00f7cf1dc9076f8cf01e4dbc7b0e8d193a314ffd2f312b71caac52c310d43'
PROGRAM = (*panel.PROGRAM, 'harness.py', 'ablate.py', 'duel.py', 'flow.py', 'workloads.py',
           'cli_box.py', 'score.py', 'truth.py', 'readback.py')
GUEST = ('qcpu_plan.py', 'qcpu_live.py', 'lane_live.py')
ENTRY = ('qcpu_box.py', 'qcpu_observe.py', 'qcpu_verify.py')
PRIOR = ('lane_panel.py','lane_live.py','lane_plan.py')
BUILD = ('qcpu_build.py', *panel.BUILD[1:])


def binary(root):
    return root/'ft25/qcpu-target-1/release/ft25-qcpu'


def identity(root, full=False):
    import qcpu_build
    receipt = (P/'evidence/ft25_qcpu_build.json').read_bytes()
    check(digest(receipt) == APPROVAL, 'receipt')
    if full:
        proof = qcpu_build.verify(RELEASE,receipt,APPROVAL,(root,'first'))
        check(proof['identity']['sha256'] == BINARY and proof['local_bytes_compared'], 'staged')
    for path,expected in ((panel.bins(root)[0], SUPERVISOR),(binary(root),BINARY)):
        check(path == path.resolve() and digest(path.read_bytes()) == expected, 'executable')


def code(revision):
    files = {P/k:M22 for k in PROGRAM}
    files.update({panel.MANIFEST:M22,HERE/'qcpu_plan.py':REGISTRATION,
                  HERE/'development_chain.py':'dea1474df647e86042bbe4dfdaa750f0fcb3c684'})
    files.update({HERE/k:HOST for k in PRIOR})
    files.update({HERE/k:RELEASE for k in BUILD})
    files.update({HERE/k:revision for k in ('qcpu_live.py',*ENTRY)})
    assets = {}
    for path,ref in files.items():
        raw = path.read_bytes()
        check(original(ref,path)==raw==original(revision,path), 'different checkout')
        assets[path.name] = digest(raw)
    check(len(assets)==len(files) and pin(plan.register())==REGISTERED, 'entry')
    return assets


def packet(root):
    raw = (root/'dev/input').read_bytes()
    check(digest(raw)==panel.DEV_INPUT, 'input set')
    body = decode(raw)[2]
    check(len(body.encode())==752 and digest(body.encode())==plan.PACKET
          and digest(decode(body)['state'].encode())==plan.SOURCE,'input')
    return body


def inspect(root):
    """Verify staged binaries and weights without starting any model."""
    from score import freeze_check
    import development_chain as old
    from qcpu_live import PLAN
    room(root)
    identity(root,True)
    check(PLAN==REGISTERED, 'version')
    assets=code(head())
    prior=plan.prior()
    body=packet(root)
    packets,labels,summary=freeze_check(root/'dev')
    check(body==packets[2] and summary['inputs_sha256']==panel.DEV_INPUT
          and summary['truth_sha256']==panel.DEV_ORACLE,'oracle')
    original_rows,_=old.original(body,labels[2])
    check(original_rows==plan.old('ft25_development_chain')['material'],'source verification')
    inventory(root)
    for tag in ('b12548','b13368'):
        check(digest(verify_server(root,tag).read_bytes())==plan.SERVERS[tag][1],'native')
    foreign=root/'upstream/ik-build'
    check(digest((foreign/'server.json').read_bytes())==plan.IK_RECEIPT
          and digest((foreign/'bin/llama-server').read_bytes())==plan.SERVERS['ik'][1],'foreign')
    models={r['id']:r for r in stage.manifest()}
    for role in (*FIRST,QWEN):
        row=models[role]
        stage.verify(root/(role+'.gguf'),row['bytes'],row['sha256'])
    check(models[QWEN]['sha256']==plan.WEIGHT,'weight')
    return dict(inputs=pin(assets),files=len(assets),prior=prior,registered=PLAN,positions=len(ORDER))


def isolate(root, profile, material, out):
    check(profile in plan.PARAMS and out==out.resolve() and out.is_dir()
          and out.is_relative_to(root/'ft25') and material.is_file()
          and material.parent==out.parent,'namespace')
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--clearenv','--new-session',
          '--setenv','PATH','/usr/bin','--setenv','PYTHONPATH',str(P),
          '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
          '--proc','/proc','--dev','/dev','--tmpfs','/tmp']

    def mount(path,target=None):
        check(path.is_absolute() and path==path.resolve() and path.exists(),'mount')
        args.extend(['--ro-bind',path,target or path])

    for k in panel.LIMITS:
        mount(Path('/sys/fs/cgroup')/k)
    node,dsh=inventory(root)
    for path in (*(P/k for k in PROGRAM), *(HERE/k for k in GUEST),panel.MANIFEST, panel.bins(root)[0],
                 root/'llama.tar.gz',root/'b12548',node,dsh,root/'dsh.path',PROFILE.absolute(),
                 *(root/(role+'.gguf') for role in (*FIRST,QWEN))):
        mount(path)
    if profile=='ik':
        mount(root/'upstream/ik-build/bin/llama-server')
        mount(root/'upstream/ik-build/server.json')
    if profile=='release':
        mount(root/'b13368.tar.gz')
        mount(root/'b13368')
    mount(binary(root),'/lab/ft25-qcpu')
    mount(material,'/lab/material')
    return args+['--bind',out,'/results','--chdir',ROOT,'/usr/bin/python3','-B',
                 P/'meter.py',HERE/'qcpu_live.py',root]


def specification(revision):
    return dict(schema='ft25-qwen-cpu-cohort/1',registration=REGISTRATION,plan=REGISTERED,
                revision=revision,source=RELEASE,build=APPROVAL,executable=BINARY,
                reference=SUPERVISOR,inputs=code(revision),positions=ORDER,offers=16,retries=0)


def capture(root,d,name,inputs,spec,parent):
    start=CLOCK()
    path=d/name
    path.mkdir(mode=0o700)
    item=d/(name+'.material')
    write(item,inputs)
    args=isolate(root,inputs['profile'],item,path)
    stamp=dict(position=name,revision=spec['revision'],commitment=pin(spec),material=pin(inputs),parent=parent)
    previous=pressure()
    try:
        with (path/'diagnostic').open('xb') as log:
            # Outer guardian includes process startup and teardown. The host
            # and controller enforce the original inference deadlines inside.
            stamp['exit']=subprocess.run(args,env={},stdin=subprocess.DEVNULL,stdout=log,
                                         stderr=subprocess.STDOUT,timeout=1860).returncode
        check(stamp['exit']==0 and (path/'measurement').is_file(),'guardian')
        identity(root)
        check(head()==spec['revision'] and digest(item.read_bytes())==stamp['material'],'changed input')
        stamp['finished']=True
    finally:
        stamp['collection_ns']=CLOCK()-start
        stamp['pressure']={k:v-previous[k] for k,v in pressure().items()}
        for key in ('measurement','meter'):
            if (path/key).is_file():
                stamp[key]=digest((path/key).read_bytes())
        write(path/'stamp',stamp)


def folder(root):
    d=root/'ft25'/'qcpu_cohort'
    check(d.resolve()==d,'folder')
    return d


def series(root,revision,collect=False):
    room(root)
    d=folder(root)
    spec=specification(revision)
    signature=parent=pin(spec)
    if collect:
        check(head()==revision,'revision')
        inspect(root)
        if not d.exists():
            d.mkdir(mode=0o700)
            write(d/'spec',spec)
    else:
        identity(root,True)
        check({p.name for p in d.iterdir() if p.is_dir()}==set(ORDER),'positions')
    check((d/'spec').read_bytes()==(encode(spec)+'\n').encode(),'chain')
    body=packet(root)
    stamps=[]
    for i,name in enumerate(ORDER):
        inputs=dict(packet=body,profile=name[:-2],binary=BINARY)
        if collect and not (d/name/'stamp').exists():
            check(all(not (d/k).exists() and not (d/(k+'.material')).exists() for k in ORDER[i:]),
                  'partial position')
            room(root)
            identity(root)
            check(head()==revision and code(revision)==spec['inputs'],'revision')
            capture(root,d,name,inputs,spec,parent)
        r=panel.locked(d,name,revision,signature,parent)
        check(r['material']==pin(inputs),'different material')
        stamps.append(r)
        parent=pin(r)
    check(len(stamps)==16 and len({r['measurement'] for r in stamps})==16,'incomplete series')
    return spec,stamps


def boundary(root,revision):
    # Only stamps, file identities and count. No role responses.
    d=folder(root)
    spec=specification(revision)
    check((d/'spec').read_bytes()==(encode(spec)+'\n').encode(),'spec')
    parent=pin(spec)
    n=0
    for name in ORDER:
        if not (d/name/'stamp').exists():
            break
        parent=pin(panel.locked(d,name,revision,pin(spec),parent))
        n+=1
    partial=[k for k in ORDER[n:] if (d/k).exists() or (d/(k+'.material')).exists()]
    return dict(closed=n,partial=partial,chain=parent)


if __name__=='__main__':
    os.umask(0o077)
    op,location,*args=sys.argv[1:]
    root=Path(location)
    if op=='check':
        check(not args,'args')
        value=inspect(root)
    else:
        rev,=args
        if op=='run':
            spec,stamps=series(root,rev,True)
            value=dict(closed=len(stamps),chain=pin(stamps[-1]))
        else:
            check(op=='boundary','command')
            value=boundary(root,rev)
    print(encode(value))
