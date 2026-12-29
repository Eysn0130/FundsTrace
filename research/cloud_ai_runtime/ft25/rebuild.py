"""Reproduce M27 from Cloud 2's public inventory, fresh Cargo state and no network.

Paths below are virtual mount points, never host destinations. No preexisting
build directory or executable is mounted. All writes use a new scratch volume.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tomllib

PEER='ad0f24517340172dd4f3e3fc3231b7e9fe116fb2'
RECEIPT='7e37ef3c1ac70261ed3735910aaabcb01f018fbbae5405e23163237b3cdd9c6e'
M27='1ca23a13bce20336ff3c7f56d62d7bd08aabb55b'
M29='c03aec8838c32b4bc706a906ea11d2dff41778a3'
EXPECTED='2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81'
CRATES='index.crates.io-1949cf8c6b5b557f'
BASE='research/cloud_ai_runtime/'
TOOLS='1.91.1-x86_64-unknown-linux-gnu'
SYS='/workspace/ft5/rustup/toolchains/'+TOOLS
VERSIONS={'cargo':'cargo 1.91.1 (ea2d97820 2025-10-10)','rustc':'rustc 1.91.1 (ed61e7d7e 2025-11-07)'}
ARGS=['build','--manifest-path',BASE+'ft25/engine/Cargo.toml','--release','--locked','--offline']


def check(condition,error):
    if not condition:
        raise ValueError(error)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file(path):
    check(path.is_file() and path.resolve()==path,'regular input')
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def descriptor(raw):
    header=f'blob {len(raw)}\0'.encode()
    return dict(bytes=len(raw),blob=hashlib.sha1(header+raw,usedforsecurity=False).hexdigest(),sha256=sha(raw))


def inventory(receipt,src,adapter):
    raw=receipt.read_bytes()
    check(sha(raw)==RECEIPT,'unreviewed peer inventory')
    info=json.loads(raw)
    check(info['executable']['published_hash']==EXPECTED,'different product')
    one,two=info['packages']
    check(one['ref']==M27 and one['base']==BASE and len(one['files'])==17
          and two['ref']==M29 and two['base']==BASE+'ft25/' and
          set(two['files'])=={'clock_v1.py','bridge_v2.py'},'package extent')
    for p,root in ((one,src),(two,adapter)):
        for name,pin in p['files'].items():
            path=root/name
            check(path.resolve()==path and path.is_relative_to(root)
                  and descriptor(path.read_bytes())==pin,'source '+name)
    return info


def shard(name):
    check(re.fullmatch('[a-z0-9_-]+',name),'crate name')
    length=len(name)
    if length<=2:
        return str(length)
    if length==3:
        return '3/'+name[0]
    return name[:2]+'/'+name[2:4]


def archives(src,cargo):
    reg=cargo/'registry'
    index=reg/'index'/CRATES
    config=index/'config.json'
    check(json.loads(config.read_bytes())==dict(dl='https://static.crates.io/crates',
                                                 api='https://crates.io'),'registry')
    paths=[config]
    identities={}
    packages=tomllib.loads((src/'ft25/engine/Cargo.lock').read_text())['package']
    for p in packages:
        if 'source' not in p:
            check(p['name'] in ('ft-lab','ft25-runtime'),'local crate')
            continue
        check(p['source']=='registry+https://github.com/rust-lang/crates.io-index','source')
        name=p['name']
        meta=index/'.cache'/shard(name)/name
        archive=reg/'cache'/CRATES/(name+'-'+p['version']+'.crate')
        check(meta.resolve()==meta and meta.is_file() and file(archive)==p['checksum'],'crate '+name)
        paths.extend([meta,archive])
        identities[archive.name]=p['checksum']
    check(len(packages)==26 and len(identities)==24,'locked closure')
    return identities,paths


def facts(system):
    prefix=system/'bin'
    identities={}
    for key,version in VERSIONS.items():
        exe=prefix/key
        recorded=subprocess.check_output([exe,'--version'],text=True,env={'PATH':'/usr/bin'}).strip()
        check(recorded==version,'different '+key)
        identities[key]=dict(version=recorded,sha256=file(exe))
    compiler=subprocess.check_output([prefix/'rustc','-Vv'],text=True,env={'PATH':'/usr/bin'})
    check('host: x86_64-unknown-linux-gnu' in compiler and 'LLVM version: 21.1.2' in compiler,'platform')
    identities['rust_lld']=file(system/'lib/rustlib/x86_64-unknown-linux-gnu/bin/rust-lld')
    identities['cc']=file(Path('/usr/bin/cc').resolve())
    identities['crt']={p:file(Path('/usr/lib/x86_64-linux-gnu',p).resolve())
                       for p in ('Scrt1.o','crti.o','crtn.o','libc.so')}
    return identities


def placements(mode):
    check(mode in ('canonical','move-source','move-registry'),'profile')
    repo='/workspace/FundsTrace' if mode!='move-source' else '/relocated/FundsTrace'
    home='/workspace/ft5/cargo' if mode!='move-registry' else '/relocated/cargo'
    env=dict(PATH=SYS+'/bin:/usr/bin:/bin',HOME='/tmp',LANG='C.UTF-8',
             CARGO_HOME=home,CARGO_BUILD_JOBS='1',RUSTUP_HOME='/workspace/ft5/rustup',
             CARGO_TARGET_DIR='/workspace/ft5/ft25/target',TMPDIR='/workspace/ft5/ft25')
    return repo,env


def materialize(out,src,cargo,info,paths):
    for name,pin in info['packages'][0]['files'].items():
        dest=out/'source'/name
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as f:
            f.write((src/name).read_bytes())
        check(descriptor(dest.read_bytes())==pin,'source transfer')
    for file_name in paths:
        dest=out/'cargo'/file_name.relative_to(cargo)
        dest.parent.mkdir(parents=True,exist_ok=True)
        with file_name.open('rb') as source,dest.open('xb') as sink:
            shutil.copyfileobj(source,sink)
    check(len(list((out/'cargo/registry/cache'/CRATES).iterdir()))==24,'copied archives')
    (out/'build').mkdir(mode=0o700)


def stage(opts):
    src=opts.source.resolve()
    adapter=opts.adapter.resolve()
    cache=opts.cargo_home.resolve()
    system=opts.toolchain.resolve()
    info=inventory(opts.receipt,src,adapter)
    packages,paths=archives(src,cache)
    repo,env=placements(opts.mode)
    result=dict(program='ft25-runtime',version='0.2.0',frozen=M27,reference=EXPECTED,
        public_inventory=dict(commit=PEER,sha256=RECEIPT,controller_files=17,adapters=2,
                              other_build=info['executable']['sha256'],other_tools=info['tools']),
        toolchain=facts(system),packages=packages,mode=opts.mode,
        operation=['cargo',*ARGS],virtual_workdir=repo,build_environment=env)
    if not opts.output:
        return result
    out=opts.output
    check(out.is_absolute() and out.resolve()==out and
          not any(out.is_relative_to(base) for base in (src,adapter,system,cache,Path.cwd())),
          'use a fresh isolated destination')
    check(shutil.disk_usage(out.parent).free>3*2**30,'disk reserve')
    out.mkdir(mode=0o700)
    materialize(out,src,cache,info,paths)
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--new-session','--clearenv',
          '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
          '--symlink','usr/bin','/bin','--dev','/dev','--proc','/proc','--tmpfs','/tmp',
          '--ro-bind',system,SYS,'--ro-bind',out/'source',repo+'/'+BASE.rstrip('/'),
          '--bind',out/'cargo',env['CARGO_HOME'],'--bind',out/'build',env['TMPDIR'],'--chdir',repo]
    for key,value in env.items():
        args+=['--setenv',key,value]
    with (out/'build.log').open('xb') as log:
        cp=subprocess.run([*args,SYS+'/bin/cargo',*ARGS],stdin=subprocess.DEVNULL,
                           stdout=log,stderr=subprocess.STDOUT,env={},timeout=900)
    check(cp.returncode==0,'offline build failed')
    binary=out/'build/target/release/ft25-runtime'
    observed=file(binary)
    content=binary.read_bytes()
    result.update(sha256=observed,bytes=len(content),same_bytes=observed==EXPECTED,
                  source_path_present=(repo+'/'+BASE+'src/').encode() in content,
                  registry_path_present=(env['CARGO_HOME']+'/registry/src/'+CRATES).encode() in content)
    with (out/'receipt.json').open('x') as f:
        print(json.dumps(result,indent=2,sort_keys=True),file=f)
    return result


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    for arg in ('source','adapter','receipt','toolchain','cargo-home'):
        parser.add_argument('--'+arg,type=Path,required=True)
    parser.add_argument('--mode',default='canonical',choices=('canonical','move-source','move-registry'))
    parser.add_argument('--output',type=Path)
    print(json.dumps(stage(parser.parse_args()),indent=2,sort_keys=True))
