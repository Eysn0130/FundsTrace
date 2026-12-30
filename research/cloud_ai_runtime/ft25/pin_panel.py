"""Operator-only placement series. Readback requires the complete original chain."""
from pathlib import Path
import os
import secrets
import subprocess
import sys
from time import process_time_ns

import pin_plan as plan
from pin_plan import BASE, check, digest, encode, pin
import lane_panel as old
from lane_panel import HERE, head, original, write, room, pressure
from worker import CLOCK, FIRST, decode, stage, verify_server

REGISTERED='ba283b246f08f07edf4e00a65da0aec3fb5f139e'
SOURCE='f0557f4ccf3d0f6e6c0df5d6c7eec0dd009e1d1a'
RECEIPT='8639464581606d3a91bab5e9013bf38c73cbcbcdce3415932da544fa67f70e3c'
BINARY='1bf2b16b20d875155fd216cbea7f3458e5ba03f661074d845c9bf99ae7d1f8fa'
HOST='c0570cab84e6aa47149753e0da32feb35a90807b'
PROGRAM='bfcbef57fafe9cafb652def337aef0bdbc9b13861529f3a8aad6269eb60349de'
VERSION='ft25-lane-placement-commitment/1'
NEW=('pin_panel.py','pin_live.py','pin_results.py','pin_verify.py','pin_smoke.py')


def code(revision):
    assets=old.code(HOST)
    check(assets==old.code(revision),'original sources')
    files={HERE/k:revision for k in NEW}
    files.update({HERE/'pin_build.py':SOURCE,HERE/'pin_plan.py':REGISTERED})
    for path,ref in files.items():
        data=path.read_bytes()
        check(data==original(ref,path)==original(revision,path) and path.name not in assets,'source')
        assets[path.name]=digest(data)
    check(pin(plan.contract())==PROGRAM and plan.CANDIDATE==old.EXECUTABLE,'registration')
    return assets


def binary(root):
    return root/'ft25/pin-target-1/release/ft25-pin'


def identity(root,full=False):
    import pin_build
    old.verify(root,full)
    public=(BASE/'evidence/ft25_pin_build.json').read_bytes()
    exe=binary(root)
    check(digest(public)==RECEIPT and exe==exe.resolve() and digest(exe.read_bytes())==BINARY
          and BINARY not in (old.BINARY,old.EXECUTABLE),'binary')
    if full:
        proof=pin_build.verify(SOURCE,public,RECEIPT,(root,'first'))
        check(proof['local_bytes_compared'] and proof['identity']['sha256']==BINARY,'clean pair')


def approval(family,revision):
    check(family in plan.SETS,'family')
    if family=='development':
        return None
    import pin_verify as audit
    a,b=(BASE/'evidence'/('ft25_pin_development'+suffix+'.json') for suffix in ('','_frozen'))
    data=a.read_bytes()
    marker=b.read_bytes()
    check(original(revision,a)==data and original(revision,b)==marker,'publication')
    result=audit.validate(data,marker)
    check(result['confirmation_families'],'no lead')
    return digest(data)


def storage(root,family):
    check(family in plan.SETS,'family')
    path=root/'ft25'/('pin_'+family)
    check(path.resolve()==path,'path')
    return path


def file(family):
    check(family in plan.SETS,'family')
    return BASE/'evidence'/('ft25_pin_'+family+'_frozen.json')


def host(root):
    from pin_live import header
    room(root)
    identity(root,True)
    plan.sources()
    check(verify_server(root).name=='llama-server','worker')
    roles={r['id']:r for r in stage.manifest()}
    for role in FIRST:
        row=roles[role]
        stage.verify(root/(role+'.gguf'),row['bytes'],row['sha256'])
    raw=subprocess.check_output([binary(root),'probe'],env={},stdin=subprocess.DEVNULL,timeout=30)
    expected=[header(k) for k in plan.MASKS]+[dict(event='closed',reason=None)]
    check([decode(line) for line in raw.splitlines()]==expected,'mask probe')
    return dict(entries=len(code(head())),controller=BINARY,probe=digest(raw),masks=15,
                restorations=30,failed_creations=15,model_requests=0)


def specification(family,revision,packets,labels,summary,seed,cpu,wall):
    return dict(schema=VERSION,registration=PROGRAM,family=family,approval=approval(family,revision),
                reference=old.BINARY,control=old.EXECUTABLE,candidate=SOURCE,executable=BINARY,
                receipt=RECEIPT,launcher=revision,sources=code(revision),packets=pin(packets),
                oracle=pin(labels),inventory=pin(old.inventory(packets)),source_audit=pin(summary),
                commitment=pin([family,seed,packets,labels,summary]),prep_cpu_ns=cpu,prep_ns=wall,
                positions=plan.positions(),offers=336)


def freeze(root,family):
    folder=storage(root,family)
    check(not folder.exists(),'occupied')
    host(root)
    revision=head()
    approval(family,revision)
    start=CLOCK()
    cpu=process_time_ns()
    seed=str(secrets.randbits(192)) if family=='fresh' else None
    packets,labels,summary=old.population(root,family,seed)
    spec=specification(family,revision,packets,labels,summary,seed,process_time_ns()-cpu,CLOCK()-start)
    folder.mkdir(mode=0o700)
    write(folder/'private',seed)
    write(folder/'packets',packets)
    write(folder/'spec',spec)
    return spec


def validate(spec,family):
    check(len(spec)==20 and spec['schema']==VERSION and spec['family']==family
          and spec['approval']==approval(family,spec['launcher'])
          and spec['registration']==PROGRAM and spec['reference']==old.BINARY
          and spec['control']==old.EXECUTABLE and spec['candidate']==SOURCE
          and spec['executable']==BINARY and spec['receipt']==RECEIPT
          and spec['sources']==code(spec['launcher']) and spec['offers']==336
          and spec['positions']==plan.positions()
          and all(type(spec[k]) is int and spec[k]>0 for k in ('prep_cpu_ns','prep_ns')),'contract')
    for name in ('oracle','packets','commitment','inventory','source_audit'):
        v=spec[name]
        check(type(v) is str and len(v)==64 and all(x in '0123456789abcdef' for x in v),'digest')


def commitment(root,family,published,revision=None):
    raw=published.read_bytes()
    spec=decode(raw)
    check(raw==(storage(root,family)/'spec').read_bytes() and pin(spec)==digest(raw),'commitment')
    validate(spec,family)
    if revision is not None:
        check(published==file(family) and original(revision,published)==raw
              and code(revision)==spec['sources'],'unpublished')
    return spec


def material(family,k,packets):
    check(k in plan.positions(),'position')
    policy=k.split('_')[0]
    mode=plan.name(policy)
    profile=plan.plan()['profiles'][mode]
    chosen=old.BINARY if mode=='serial' else old.EXECUTABLE
    if policy in plan.MASKS:
        profile.update(supervisor='V12')
        chosen=BINARY
    return dict(policy=policy,mode=mode,binary=chosen,profile=profile,packets=packets,
                schedule=plan.contract()['waves'][family])


def isolate(root,input_file,folder,policy):
    check(policy in plan.MODES and input_file.parent==folder.parent,'material')
    command=old.isolated(root,'lane_live.py',input_file,folder)
    extra=[]
    for name in ('lane_plan.py','pin_plan.py','pin_live.py'):
        path=HERE/name
        extra.extend(['--ro-bind',path,path])
    if policy in plan.MASKS:
        extra.extend(['--ro-bind',binary(root),'/lab/ft25-pin'])
        files=[Path('/sys/fs/cgroup/cpuset.mems.effective')]
        for n in plan.CPU:
            folder=Path('/sys/devices/system/cpu','cpu'+str(n),'cache/index2')
            files.extend(folder/key for key in ('level','type','shared_cpu_list'))
        for path in files:
            check(path==path.resolve() and path.is_file(),'cache file')
            extra.extend(['--ro-bind',path,path])
    i=command.index('--bind')
    command[i:i]=extra
    check(command[-2]==HERE/'lane_live.py','script')
    command[-2]=HERE/'pin_live.py'
    return command


def capture(root,d,name,data,revision,signature,parent):
    start=CLOCK()
    room(root)
    check(head()==revision,'changed revision')
    identity(root)
    out=d/name
    packet=d/(name+'.material')
    out.mkdir(mode=0o700)
    write(packet,data)
    args=isolate(root,packet,out,data['policy'])
    stamp=dict(position=name,revision=revision,commitment=signature,material=pin(data),parent=parent)
    before=pressure()
    try:
        with (out/'diagnostic').open('xb') as log:
            stamp['exit']=subprocess.run(args,env={},stdin=subprocess.DEVNULL,stdout=log,
                                         stderr=subprocess.STDOUT,timeout=1500).returncode
        check(stamp['exit']==0 and (out/'measurement').is_file() and not (out/'refusal').exists(),
              'incomplete')
        identity(root)
        check(head()==revision and digest(packet.read_bytes())==stamp['material'],'changed input')
        stamp['finished']=True
    finally:
        stamp['collection_ns']=CLOCK()-start
        stamp['pressure']={k:v-before[k] for k,v in pressure().items()}
        for part in ('meter','measurement','refusal'):
            if (out/part).is_file():
                stamp[part]=digest((out/part).read_bytes())
        write(out/'stamp',stamp)


def chain(root,family,published,revision,collect=False):
    room(root)
    spec=commitment(root,family,published,revision)
    folder=storage(root,family)
    identity(root,True)
    if collect:
        check(head()==revision,'checkout')
    else:
        check({p.name for p in folder.iterdir() if p.is_dir()}==set(plan.positions()),'positions')
    signature=previous=pin(spec)
    packets=decode((folder/'packets').read_bytes())
    check(pin(packets)==spec['packets'] and pin(old.inventory(packets))==spec['inventory'],'requests')
    stamps=[]
    names=plan.positions()
    for i,n in enumerate(names):
        data=material(family,n,packets)
        if collect and not (folder/n/'stamp').is_file():
            check(all(not (folder/k).exists() and not (folder/(k+'.material')).exists() for k in names[i:]),
                  'unsealed')
            check(code(revision)==spec['sources'],'source')
            capture(root,folder,n,data,revision,signature,previous)
        row=old.locked(folder,n,revision,signature,previous)
        check(row['material']==pin(data),'material')
        previous=pin(row)
        stamps.append(row)
        if collect:
            print(i+1,previous,flush=True)
    check(len(set(v['measurement'] for v in stamps))==14 and code(revision)==spec['sources'],'chain')
    identity(root,True)
    return spec,stamps


def boundary(root,family,published,revision):
    from pin_live import SAFE
    spec=commitment(root,family,published,revision)
    folder=storage(root,family)
    names=plan.positions()
    touched=[n for n in names if (folder/n).exists() or (folder/(n+'.material')).exists()]
    check(touched==names[:len(touched)],'order')
    previous=pin(spec)
    closed=0
    partial=None
    for i,n in enumerate(touched):
        directory=folder/n
        stamp=directory/'stamp'
        if stamp.exists() and b'"finished":true' in stamp.read_bytes():
            previous=pin(old.locked(folder,n,revision,pin(spec),previous))
            closed+=1
            continue
        check(i+1==len(touched),'continued after a refusal')
        partial=dict(position=n,reason=None)
        if stamp.is_file():
            row=decode(stamp.read_bytes())
            check(row['position']==n and row['parent']==previous and row['revision']==revision
                  and row['commitment']==pin(spec) and pin(row)==digest(stamp.read_bytes()),'history')
            partial['stamp']=pin(row)
            if 'refusal' in row:
                code=(directory/'refusal').read_bytes()
                item=decode(code)
                check(digest(code)==row['refusal'] and item['reason'] in SAFE,'refusal')
                partial.update(reason=item['reason'],**old.select(item,('observed_deliveries','elapsed_ns')))
    return dict(registered=14,offers=336,closed=closed,last=previous,partial=partial,scores=None)


def reveal(root,family,published,revision):
    spec,stamps=chain(root,family,published,revision)
    seed=decode((storage(root,family)/'private').read_bytes())
    packets,labels,summary=old.population(root,family,seed)
    audit=specification(family,spec['launcher'],packets,labels,summary,seed,
                        spec['prep_cpu_ns'],spec['prep_ns'])
    check(encode(audit)==encode(spec),'population')
    return spec,stamps,packets,labels,summary


if __name__=='__main__':
    os.umask(0o077)
    op,location,family,*args=sys.argv[1:]
    root=Path(location)
    if op=='probe':
        check(family=='development' and not args,'arguments')
        print(encode(host(root)))
    elif op=='freeze':
        check(not args,'arguments')
        print(encode(freeze(root,family)))
    elif op=='check':
        source,=args
        print(pin(commitment(root,family,Path(source))))
    elif op=='boundary':
        source,rev=args
        print(encode(boundary(root,family,Path(source).resolve(),rev)))
    else:
        check(op=='run' and len(args)==2,'action')
        chain(root,family,Path(args[0]).resolve(),args[1],True)
