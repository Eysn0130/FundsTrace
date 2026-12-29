"""Extract only the pinned CPU releases in private external storage."""
from pathlib import Path
import sys
import tarfile
import stage
from worker import check

RELEASES={
    'b12548':('llama.tar.gz',23009747,stage.ARCHIVE,'f8caa5ea30b5775512906ae3b7ee53b21a7a6e1d'),
    'b13368':('b13368.tar.gz',24501903,'20bc773e5520fd593df1cd7f51d9845f4b7e565296fbda940db739727358ba83',
              '7b923e60af99239b876f33c192b736623ab573cf')
}


def extract(root,build):
    root=Path(root).resolve()
    check(not root.is_relative_to(Path.cwd()),'external storage required')
    file,size,digest,_=RELEASES[build]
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
