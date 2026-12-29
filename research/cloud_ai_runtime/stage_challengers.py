"""Verify public CPU challenger source and tools before isolated compatibility tests."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile

import stage
from worker import check

IK='a542e96c6b4cad8965abea59b962f86bd39a7645'
ARCH='93489516e29433117d1be36401f44218f91c42b828ba4b20636bb7d291c037eb'
MRS='9b542da90b6541abd599ff275e3246fa6e144885bdcd67d1f0aefdba1729f7b5'
TOOLS=[('cmake','3.31.6',27800904,'1c8b05df0602365da91ee6a3336fe57525b137706c4ab5675498f662ae1dbcec'),
       ('ninja','1.11.1.3',422884,'a27e78ca71316c8654965ee94b286a98c83877bfebe2607db96897bbfe458af0')]


def fetch(folder,name,url):
    p=folder/name
    if not p.exists():
        subprocess.run(['curl','-q','-fsSL','--proto','=https','--max-time','180',url,'-o',p],check=True)
    check(not p.is_symlink(),'link')
    return p


def unpack(root):
    check(not root.is_relative_to(Path.cwd()),'external scratch')
    folder=root/'upstream'
    folder.mkdir(mode=0o700,exist_ok=True)
    ik=fetch(folder,'ik.tar.gz','https://codeload.github.com/ikawrakow/ik_llama.cpp/tar.gz/'+IK)
    stage.verify(ik,35663647,ARCH)
    src=json.loads(fetch(folder,'ik-tree.json',
        'https://api.github.com/repos/ikawrakow/ik_llama.cpp/git/trees/'+IK+'?recursive=1').read_bytes())
    check(src['sha']==IK and not src['truncated'],'upstream tree')
    tree={e['path']:e['sha'] for e in src['tree'] if e['type']=='blob'}
    with tarfile.open(ik) as tf:
        for m in tf:
            check(m.name.split('/')[0]=='ik_llama.cpp-'+IK,'folder')
            if m.isdir():
                continue
            rel=m.name.split('/',1)[1]
            buf=m.linkname.encode() if m.issym() else tf.extractfile(m).read()
            oid=hashlib.sha1(b'blob '+str(len(buf)).encode()+b'\0'+buf).hexdigest()
            check(oid==tree.pop(rel),'file receipt '+rel)
        check(not tree,'incomplete tree')
        srcdir=folder/('ik_llama.cpp-'+IK)
        if not srcdir.exists():
            tf.extractall(folder,filter='data')
    print('verified ik_llama source',IK)
    mrs=fetch(folder,'mistral.tar.gz','https://github.com/EricLBuehler/mistral.rs/releases/download/'
              'v0.9.5/mistralrs-cpu-x86_64-unknown-linux-gnu.tar.gz')
    stage.verify(mrs,36346799,MRS)
    with tarfile.open(mrs) as tf:
        check(tf.getnames()==['mistralrs'],'release layout')
        if not (folder/'mistralrs').exists():
            tf.extractall(folder,filter='data')
        check((folder/'mistralrs').read_bytes()==tf.extractfile('mistralrs').read(),'mistral executable')
    print('verified mistral.rs 0.9.5 CPU')
    for name,version,length,digest in TOOLS:
        spec=json.loads(fetch(folder,name+'.json',f'https://pypi.org/pypi/{name}/{version}/json').read_bytes())
        entry=next(f for f in spec['urls'] if f['digests']['sha256']==digest)
        check(entry['url'].startswith('https://files.pythonhosted.org/'),'wheel source')
        wheel=fetch(folder,entry['filename'],entry['url'])
        stage.verify(wheel,length,digest)
        with zipfile.ZipFile(wheel) as z:
            for member in z.namelist():
                prefix=name+'/data/'
                if member.startswith(prefix) or member==f'ninja-{version}.data/scripts/ninja':
                    if member.endswith('/'):
                        continue
                    rel='bin/ninja' if name=='ninja' else member[len(prefix):]
                    path=folder/'tools'/rel
                    check(path.resolve().is_relative_to(folder/'tools'),'destination')
                    path.parent.mkdir(parents=True,exist_ok=True)
                    data=z.read(member)
                    if not path.exists():
                        path.write_bytes(data)
                    check(not path.is_symlink() and path.read_bytes()==data,'tool mismatch')
                    if rel.startswith('bin/'):
                        path.chmod(0o700)
        print('verified',name,version)


if __name__=='__main__':
    unpack(Path(sys.argv[1]).resolve())
