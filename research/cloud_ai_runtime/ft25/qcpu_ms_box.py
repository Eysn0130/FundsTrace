"""New launch cohort. The old collector, measurements and scoring stay immutable."""
from inspect import getsource
from pathlib import Path
import os
import socket
import subprocess
import sys
from textwrap import dedent

import qcpu_box as base
import qcpu_clock as clock
from qcpu_box import (BINARY, CLOCK, HERE, ORDER, check, decode, digest, encode, head,
                      identity, original, packet, panel, pin, pressure, room, write)

PARENT='7f23112d0ec2244d400a75e4a63bcdd14ab36f7e'
PLAN_REV='1da29ff8ae6dd4b1dfc559345a8155da4cc5043e'
DESIGN='2db428b83733a1b69144e28b4aa3b8dfb1d409b6460eb29927344422006a9181'
HOST=('qcpu_ms_live.py','qcpu_ms_box.py','qcpu_ms_observe.py','qcpu_ms_verify.py')
CLOSED=('qcpu_clock.py','qcpu_startup.py','qcpu_first_failure.py')


def change(data,target,replacement):
    check(data.count(target)==1,'unmatched edit')
    return data.replace(target,replacement)


def equal(old,new):
    check(getsource(old)==getsource(new),'unexpected source change')


def audit_sources():
    from harness import Gate
    import qcpu_live as old
    import qcpu_ms_live as new
    import qcpu_verify as scorer
    import qcpu_ms_verify as current
    source=change(dedent(getsource(Gate.run)),'def run(self,root,ask,seconds=360):',
                  'def run_cli(self,root,ask,seconds,ms):')
    check(getsource(new.run_cli)==change(source,'ms=seconds*1000','ms=ms'),'different CLI reader')
    before='answer = gate.run(self.root,lambda body:self.ask(gate,end,body),limits(end))'
    after="at=CLOCK()\n                ms=whole(end-at)\n                record.update(launch_ns=at,launch_ms=ms)\n                answer=run_cli(gate,self.root,lambda body:self.ask(gate,end,body),(end-at)/NS,ms)"
    check(getsource(new.Review.stage)==change(getsource(old.Review.stage),before,after)
          and new.Review.__bases__==(old.Review,),'different stage')
    for left,right in ((new.main,old.main),(new.run,old.run),(base.capture,capture),
                       (base.series,series),(base.boundary,boundary),
                       (scorer.recompute,current.recompute),(scorer.check_report,current.check_report)):
        equal(left,right)
    for name in ('same','measure','comparison','select_leads','costs','compatible'):
        check(getattr(scorer,name) is getattr(current,name),'scorer')


def code(revision):
    audit_sources()
    data=base.code(PARENT)
    check(data==base.code(revision) and pin(clock.registration())==DESIGN,'original')
    for name in HOST+CLOSED:
        ref=revision if name in HOST else PLAN_REV
        path=HERE/name
        raw=path.read_bytes()
        check(original(revision,path)==raw==original(ref,path) and name not in data,'source')
        data[name]=digest(raw)
    return data


def specification(revision):
    return dict(base.specification(revision),schema=clock.STUDY,inputs=code(revision),
                change=clock.registration(),change_revision=PLAN_REV,change_sha256=DESIGN)


def inspect(root):
    summary=base.inspect(root)
    controls=clock.check_startup(clock.read())
    check(controls['registration']==DESIGN,'setup')
    return dict(original=summary,positions=len(ORDER),controls=controls,inputs=pin(code(head())))


def isolate(root,profile,material,out):
    args=base.isolate(root,profile,material,out)
    check(args[-2:]==[HERE/'qcpu_live.py',root],'host')
    where=args.index('--bind')
    for name in ('qcpu_clock.py','qcpu_ms_live.py'):
        path=HERE/name
        check(path.resolve()==path and path.is_file(),'mount')
        args[where:where]=['--ro-bind',path,path]
    args[-2]=HERE/'qcpu_ms_live.py'
    return args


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
    d=root/'ft25'/'qcpu_ms_cohort'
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


# No request from this control reaches a worker. The CLI sees an
# unscored startup message and the unchanged original profile.
CONTROL=r"""
import os,socket,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import qcpu_ms_live as live
from harness import Gate
from worker import CLOCK,check,encode
check(os.getpid()==3 and os.getppid()==2 and socket.if_nameindex()==[(1,'lo')],'namespace')
check(not Path(sys.argv[1]).parent.joinpath('evidence').exists(),'evidence')
class Deny(Exception):
    pass
def denied(_):
    raise Deny
g=Gate('Synthetic startup boundary',options=['A','B'])
end=CLOCK()+360*live.NS
with live.until(end):
    remaining=end-CLOCK()
    ms=live.whole(remaining)
    try:
        live.run_cli(g,Path(sys.argv[2]),denied,remaining/live.NS,ms)
    except Deny:
        check(g.methods==['server/discover','initialize','notifications/initialized','tools/list']
              and not g.tools and not g.events,'setup')
    else:
        raise ValueError('no boundary')
with Path('/results/proof').open('x') as f:
    print(encode(dict(remaining=remaining,ms=ms)),file=f)
"""


def proof(root):
    room(root)
    identity(root,True)
    code(head())
    d=root/'ft25'/'qcpu_ms_startup'
    check(d.resolve()==d,'folder')
    d.mkdir(mode=0o700)
    item,out=d/'input',d/'control'
    write(item,dict(control=True))
    out.mkdir(mode=0o700)
    args=isolate(root,'stock',item,out)
    args[-2:]=['-c',CONTROL,HERE,root]
    with (out/'diagnostic').open('xb') as f:
        result=subprocess.run(args,env={},stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,timeout=65)
    meter=decode((out/'meter').read_bytes())
    row=decode((out/'proof').read_bytes())
    check(result.returncode==meter['exit']==meter['survivors']==meter['sampled_servers_kib']==0 and
          clock.whole(row['remaining'])==row['ms'],'probe')
    return dict(reached='blocked_first_chat',input_ms=row['ms'],remainder_ns=row['remaining']%clock.MS,
                model_calls=0,tool_calls=0)


if __name__=='__main__':
    os.umask(0o077)
    op,location,*args=sys.argv[1:]
    root=Path(location)
    if op=='proof':
        check(not args,'args')
        value=proof(root)
    elif op=='check':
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
