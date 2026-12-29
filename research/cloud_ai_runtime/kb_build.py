"""Linux-only knowledge engine feasibility check with the locked Lite sources.

Only explicit dependency discovery may reach the Go module proxy. Compilers
and the research executable run in separate offline namespaces. No packaging.
"""
from pathlib import Path
from urllib.parse import urlsplit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time

from kb_stage import LOCK,GO,COMMIT,folder,sources,digest,lock
from worker import check,encode,sha

BUILDER='afbee896758110260071749809960e24a4a599e84fb47943902494e34558215b'
MODULES='{{with .Module}}{{.Path}}\t{{.Version}}\t{{.Dir}}{{end}}'
GIB=2**30


def tools():
    # Reuse the original linked-module and license validators unchanged.
    path=(LOCK/'build_engine.py').resolve()
    check(digest(path)==BUILDER,'build reference')
    spec=importlib.util.spec_from_file_location('verified_knowledge_build',path)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    check(mod.LOCK==lock() and not mod.WINDOWS,'kernel')
    return mod


def capacity(root,initial=False):
    cg=Path('/sys/fs/cgroup')
    values={k:int(v) for k,v in map(str.split,(cg/'memory.stat').read_text().splitlines())}
    nonfile=values['anon']+values['kernel']
    cpu,period=map(int,(cg/'cpu.max').read_text().split())
    check(0<period and cpu>=2*period,'CPU headroom')
    check(int((cg/'memory.max').read_text())>=16*GIB and nonfile<(4 if initial else 11)*GIB,
          'memory headroom')
    free=shutil.disk_usage(root).free
    check(free>(7 if initial else 4)*GIB,'disk headroom')
    return nonfile,free


def environment(root,fetch):
    home=root/'work'
    env=dict(PATH=str(root/'go/bin')+':/usr/bin:/bin',HOME=str(home),LANG='C.UTF-8',
        GOROOT=str(root/'go'),GOPATH=str(home/'modules'),GOCACHE=str(home/'cache'),
        TMPDIR=str(home/'tmp'),GOTELEMETRY='off',GOENV='off',GOWORK='off',GOTOOLCHAIN='local',GOAUTH='off',
        GOPROXY='https://proxy.golang.org' if fetch else 'off',
        GOVCS='*:off',GOFLAGS='-mod=readonly -buildvcs=false -p=2',GOOS='linux',
        GOARCH='amd64',CC='/usr/bin/gcc',CXX='/usr/bin/g++',CGO_ENABLED='1',
        CGO_CPPFLAGS='-I/headers',CGO_CFLAGS='-Wno-deprecated-declarations',
        GOMAXPROCS='2',GOMEMLIMIT='1800MiB')
    if fetch:
        gateway=os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy')
        if gateway:
            route=urlsplit(gateway)
            check(route.scheme in ('http','https') and route.hostname and
                  route.path in ('','/') and not route.query and not route.fragment
                  and route.username is None and route.password is None,'proxy shape')
            env['HTTPS_PROXY']=gateway
    return env


def invoke(root,logdir,tag,cmd,*,fetch=False):
    check(not fetch or cmd==['list','-deps','-overlay',root/'overlay.json','-tags',
          lock()['weknora']['tags'],'-f',MODULES,lock()['weknora']['package']],'network scope')
    mounts=[root/'go',root/'source',root/'overlay.json',LOCK.resolve()]
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--new-session',
          '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib',
          '--symlink','usr/lib64','/lib64','--symlink','usr/bin','/bin',
          '--proc','/proc','--dev','/dev','--tmpfs','/tmp']
    if fetch:
        args+=['--share-net']
        mounts+=[Path('/etc')/p for p in ('ssl/certs','resolv.conf','hosts','nsswitch.conf')]
    for path in mounts:
        check(path.resolve()==path and path.exists(),'build mount')
        args+=['--ro-bind',path,path]
    home=root/'work'
    args+=['--bind',home,home,'--ro-bind',home/'include','/headers','--chdir',root/'source',root/'go/bin/go',*cmd]
    log=logdir/(tag+'.stderr')
    out=logdir/(tag+'.stdout')
    start=time.monotonic()
    peak=0
    lowest=shutil.disk_usage(root).free
    with out.open('xb') as dst,log.open('xb') as err:
        with subprocess.Popen(args,env=environment(root,fetch),stdin=subprocess.DEVNULL,
                              stdout=dst,stderr=err) as proc:
            try:
                while proc.poll() is None:
                    try:
                        proc.wait(timeout=.5)
                    except subprocess.TimeoutExpired:
                        use,free=capacity(root)
                        peak=max(peak,use)
                        lowest=min(lowest,free)
                        check(time.monotonic()-start<2400,'build timeout')
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=20)
    receipt=dict(tag=tag,exit=proc.returncode,seconds=round(time.monotonic()-start,3),
                 cgroup_peak_nonfile=peak,min_free=lowest,output=digest(out),diagnostic=digest(log))
    with (logdir/'actions').open('a') as f:
        print(encode(receipt),file=f)
    check(proc.returncode==0,'failed '+tag)
    return out.read_text()


def directories(text,root):
    by={}
    for row in text.splitlines():
        if not row.strip():
            continue
        name,ver,path=row.split('\t')
        base=Path(path)
        check(base==base.resolve() and (base.is_relative_to(root/'work/modules/pkg/mod')
              or base.is_relative_to(root/'source')),'untrusted module path')
        entry=(ver,path)
        check(by.setdefault(name,entry)==entry,'same module, different location')
    check('github.com/Tencent/WeKnora' in by and 'github.com/mattn/go-sqlite3' in by
          and all(i['removes'] not in by for i in lock()['overlay']),'package graph')
    return by


def header(root,dirs):
    # The reviewed builder uses this exact sqlite header when absent on Windows.
    # The Linux VM also lacks a system sqlite3.h. The module is already locked.
    ver,path=dirs['github.com/mattn/go-sqlite3']
    check(ver=='v1.14.24','sqlite version')
    include=root/'work/include/sqlite3.h'
    src=Path(path)/'sqlite3-binding.h'
    if not include.exists():
        with src.open('rb') as reader,include.open('xb') as dst:
            shutil.copyfileobj(reader,dst)
    check(digest(src)==digest(include),'header mismatch')
    return digest(src)


def check_sums(src,linked):
    lines=set((src/'go.sum').read_text().splitlines())
    for name,attr in linked.items():
        package=attr.get('replacedBy',name)
        check(attr['sum'].startswith('h1:') and
              ' '.join([package,attr['version'],attr['sum']]) in lines,'module integrity')


def graph_identity(dirs):
    # Paths vary by isolated build directory. The source and go.sum are pinned separately.
    return sha(encode(sorted((k,v[0]) for k,v in dirs.items())).encode())


def runtime_identity(dest):
    check(dest.is_dir() and dest.resolve()==dest,'runtime directory')
    files={}
    for f in sorted(dest.rglob('*')):
        check(not f.is_symlink() and (f.is_file() or f.is_dir()),'runtime type')
        if f.is_file():
            files[f.relative_to(dest).as_posix()]=[f.stat().st_size,digest(f)]
    check(set(p.name for p in dest.iterdir())=={'config','migrations','dict','fundstrace-kb'}
          and all(any(k.startswith(p+'/') for k in files) for p in ('config','migrations','dict'))
          and 'fundstrace-kb' in files and os.access(dest/'fundstrace-kb',os.X_OK),'runtime components')
    return dict(files=len(files),bytes=sum(i[0] for i in files.values()),
                sha256=sha(encode(files).encode()),binary=files['fundstrace-kb'][1])


def stage_runtime(root,attempt,target,dirs):
    # Private Linux tree for a read-only mount. No packaging or installer.
    dest=root/('runtime-'+attempt)
    dest.mkdir(mode=0o700)
    exe=dest/'fundstrace-kb'
    shutil.copyfile(target,exe)
    exe.chmod(0o500)
    check(digest(exe)==digest(target),'changed executable')
    for folder in ('config','migrations'):
        shutil.copytree(root/'source'/folder,dest/folder,symlinks=True)
    _,jieba=dirs['github.com/yanyiwu/gojieba']
    shutil.copytree(Path(jieba)/'deps/cppjieba/dict',dest/'dict',symlinks=True)
    return runtime_identity(dest)


def stage(root,mode,attempt):
    check(mode in ('fetch','build') and attempt.isascii() and attempt.isalnum() and len(attempt)<=24,
          'mode')
    capacity(root,initial=True)
    verified=sources(root)
    helper=tools()
    logdir=root/('audit-'+attempt)
    logdir.mkdir(mode=0o700)
    work=root/'work'
    for sub in ('tmp','cache','modules','include'):
        path=work/sub
        path.mkdir(mode=0o700,parents=True,exist_ok=True)
        check(path.resolve()==path,'work path')
    check(invoke(root,logdir,'go',['version']).strip()=='go version '+GO+' linux/amd64','Go binary')
    src=root/'source'
    w=lock()['weknora']
    args=['-overlay',root/'overlay.json','-tags',w['tags']]
    flags=['list','-deps',*args,'-f',MODULES,w['package']]
    if mode=='fetch':
        invoke(root,logdir,'fetch',flags,fetch=True)
    graph=invoke(root,logdir,'offline',flags)
    dirs=directories(graph,root)
    check(invoke(root,logdir,'verify',['mod','verify']).strip()=='all modules verified','Go modules')
    result=dict(source=verified,header=header(root,dirs),graph_size=len(dirs),
                graph=graph_identity(dirs),audit_reference=BUILDER,platform='linux-amd64',
                compiler={name:digest(Path('/usr/bin',name).resolve()) for name in ('gcc','g++','ld')})
    if mode=='build':
        target=work/('kb-'+attempt)
        check(not target.exists(),'unused target')
        ld=['-s','-w','-X','github.com/Tencent/WeKnora/internal/handler.Edition=lite',
            '-X','github.com/Tencent/WeKnora/internal/handler.Version='+w['tag'],
            '-X','github.com/Tencent/WeKnora/internal/handler.CommitID='+COMMIT,
            '-X','google.golang.org/protobuf/reflect/protoregistry.conflictPolicy=warn']
        invoke(root,logdir,'compile',['build','-trimpath',*args,'-ldflags',' '.join(ld),'-o',target,w['package']])
        binary=digest(target)
        linked=helper.linked_modules(target,environment(root,False),src)
        check(linked and set(linked)<=set(dirs),'unmapped link')
        check_sums(src,linked)
        helper.assert_removed(target,linked)
        notices=helper.licenses(linked,dirs,logdir)
        check(len(notices)==len(linked) and binary==digest(target),'license scope')
        layout=stage_runtime(root,attempt,target,dirs)
        result.update(binary=binary,bytes=target.stat().st_size,linked=len(linked),runtime=layout,
                      modules=sha(encode(linked).encode()),licenses=sha(encode(notices).encode()))
        with (logdir/'linked').open('x') as f:
            print(encode(dict(linked=linked,licenses=notices)),file=f)
    check(digest(src/'go.sum')==verified['go_sum'] and digest(src/'go.mod')==verified['go_mod'],
          'module file change')
    with (logdir/'verified').open('x') as f:
        print(encode(result),file=f)
    return result


if __name__=='__main__':
    os.umask(0o077)
    print(json.dumps(stage(folder(sys.argv[1]),*sys.argv[2:]),indent=2))
