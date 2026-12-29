"""Build the isolated CPU challenger from a verified source tree. No checkout."""
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import tarfile
import hashlib

from stage_challengers import IK,ARCH
import stage
from worker import check,encode,sha


def private():
    return ['/usr/bin/bwrap','--unshare-all','--die-with-parent','--clearenv','--new-session',
        '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
        '--symlink','usr/bin','/bin','--proc','/proc','--dev','/dev','--tmpfs','/tmp',
        '--setenv','HOME','/tmp','--setenv','PATH','/tools/bin:/usr/bin']


def config(root,run):
    upstream=root/'upstream'
    src=upstream/('ik_llama.cpp-'+IK)
    archive=upstream/'ik.tar.gz'
    stage.verify(archive,35663647,ARCH)
    names=set()
    with tarfile.open(archive) as tf:
        for m in tf:
            f=upstream/m.name
            if m.isdir():
                continue
            names.add(f)
            if m.issym():
                check(f.is_symlink() and os.readlink(f)==m.linkname and f.resolve().is_relative_to(src),'link')
            else:
                check(m.isfile() and not f.is_symlink() and f.read_bytes()==tf.extractfile(m).read(),'source')
    check(names=={f for f in src.rglob('*') if not f.is_dir() or f.is_symlink()},'extra source')
    out=upstream/'ik-build'
    out.mkdir(mode=0o700,exist_ok=True)
    args=private()+['--ro-bind',src,'/src','--ro-bind',upstream/'tools','/tools',
        '--bind',out,'/build','--chdir','/build','/tools/bin/cmake']
    opts=['-G','Ninja','-S','/src','-B','/build','-DCMAKE_BUILD_TYPE=Release',
        '-DLLAMA_BUILD_TESTS=OFF','-DLLAMA_BUILD_SERVER=ON','-DLLAMA_BUILD_EXAMPLES=ON',
        '-DLLAMA_CURL=OFF','-DGGML_NATIVE=ON','-DGGML_CUDA=OFF','-DBUILD_SHARED_LIBS=OFF']
    resource.setrlimit(resource.RLIMIT_AS,(5<<30,5<<30))
    check(shutil.disk_usage(root).free>=6<<30,'disk reserve')
    subprocess.run(args+opts,check=True,env={})
    if run:
        subprocess.run(args+['--build','/build','--target','llama-server','--parallel','2'],
                       check=True,env={})
        server=out/'bin/llama-server'
        with server.open('rb') as f:
            digest=hashlib.file_digest(f,'sha256').hexdigest()
        receipt=encode(dict(sha256=digest,bytes=server.stat().st_size,source=IK,
                             license_sha=sha((src/'LICENSE').read_bytes()),options=opts))
        (out/'server.json').write_text(receipt)
        print(receipt)


if __name__=='__main__':
    config(Path(sys.argv[1]).resolve(),sys.argv[2:]!=['configure'])
