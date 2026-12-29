"""Extract only the pinned CPU releases in private external storage."""
from pathlib import Path
import sys
import tarfile
import stage
from worker import check

def extract(root,build):
    root=Path(root).resolve()
    check(not root.is_relative_to(Path.cwd()),'external storage required')
    file,size,digest,_=stage.RELEASES[build]
    url=f'https://github.com/ggml-org/llama.cpp/releases/download/{build}/llama-{build}-bin-ubuntu-x64.tar.gz'
    stage.fetch(root,file,size,digest,url)
    dest=root/build
    if dest.exists():
        check(dest.is_dir() and not dest.is_symlink(),'unsafe path')
        return
    tmp=root/(build+'.unpack')
    tmp.mkdir(mode=0o700)
    with tarfile.open(root/file) as tf:
        members=tf.getmembers()
        for item in members:
            p=Path(item.name)
            check(len(p.parts) in (1,2) and not p.is_absolute() and '..' not in p.parts,'artifact layout')
            check(item.isdir() or item.isfile() or
                  (item.issym() and Path(item.linkname).name==item.linkname),'unexpected file type')
        tf.extractall(tmp,filter='data')
    folders=[p for p in tmp.iterdir() if p.is_dir() and (p/'llama-server').is_file()]
    check(len(folders)==1,'missing server')
    folders[0].rename(dest)


if __name__=='__main__':
    extract(*sys.argv[1:])
