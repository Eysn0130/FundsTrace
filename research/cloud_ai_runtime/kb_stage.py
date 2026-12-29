"""Stage public WeKnora Lite sources. No app, desktop installer, Git checkout or model job."""
from collections import defaultdict
from pathlib import Path,PurePosixPath
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

from worker import check,decode,encode

LOCK=Path('scripts/knowledge')
PIN='b3bfe9fae9fb980e434a248e0a5103fd891a0f31784d0bab3eebcf28c731ff45'
COMMIT='71c32af9273482e0dad013d0e3bea2f4d719516c'
TREE='8734dcc11e13e4dc963f621cabe3543ce24c46cb'
GO='go1.26.12'
GO_SUM='625e6b3f7170876645a980a9c5813c1bba8b3182ba2d06f002b8dcbb599b9f1f'
RELEASES='https://go.dev/dl/?mode=json&include=all'
ARCHIVE=f'https://codeload.github.com/Tencent/WeKnora/tar.gz/{COMMIT}'
REPOSITORY='https://api.github.com/repos/Tencent/WeKnora/git/'


def digest(path):
    check(path.is_file() and not path.is_symlink(),'regular file')
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def lock():
    path=LOCK/'upstream.json'
    check(digest(path)==PIN,'knowledge lock')
    data=decode(path.read_bytes())
    w=data['weknora']
    check(w['commit']==COMMIT and w['edition']=='lite' and w['tags']=='sqlite_fts5' and
          data['toolchain']['go']['version']==GO,'pin drift')
    return data


def folder(path):
    path=Path(path)
    check(path.is_absolute() and path.resolve()==path and not path.is_relative_to(Path.cwd())
          and path.name=='kb','isolated scratch')
    path.mkdir(mode=0o700,exist_ok=True)
    return path


def public(root,filename,url,limit):
    known={'weknora.meta':REPOSITORY+'commits/'+COMMIT,
           'tree.json':REPOSITORY+'trees/'+TREE+'?recursive=1',
           'go-releases.json':RELEASES,'weknora.tar.gz':ARCHIVE,
           GO+'.linux-amd64.tar.gz':'https://dl.google.com/go/'+GO+'.linux-amd64.tar.gz'}
    check(filename in known and known[filename]==url,'unregistered input')
    dest=root/filename
    check(dest.resolve()==dest,'destination')
    if not dest.exists():
        check(shutil.disk_usage(root).free>=limit+3*(1<<30),'disk budget')
        fd,name=tempfile.mkstemp(prefix=filename+'.part-',dir=root)
        os.close(fd)
        subprocess.run(['curl','-q','-fsSL','--proto','=https','--proto-redir','=https',
            '--max-time','480','--max-filesize',str(limit),'-o',name,url],check=True)
        # Atomic no-overwrite publish. Preserve interrupted transfers for diagnosis.
        Path(dest).hardlink_to(name)
        Path(name).unlink()
    check(dest.is_file() and not dest.is_symlink() and 0<dest.stat().st_size<=limit,'public archive')
    return dest


def git_id(kind,content):
    # Recompute the published Git object IDs for the archive and tree manifest.
    header=f'{kind} {len(content)}\0'.encode()
    return hashlib.sha1(header+content,usedforsecurity=False).hexdigest()


def clean_name(name):
    p=PurePosixPath(name)
    check(p.parts and not p.is_absolute() and '..' not in p.parts and p.as_posix()==name
          and '\\' not in name,'archive path')
    return p


def manifest(root):
    commit=decode(public(root,'weknora.meta',REPOSITORY+'commits/'+COMMIT,500000).read_bytes())
    check(commit['sha']==COMMIT and commit['tree']['sha']==TREE,'commit tree')
    api=decode(public(root,'tree.json',REPOSITORY+'trees/'+TREE+'?recursive=1',12000000).read_bytes())
    check(not api['truncated'] and api['sha']==TREE,'incomplete tree')
    dirs=defaultdict(list)
    refs={'.':TREE}
    files={}
    seen=set()
    for entry in api['tree']:
        path=clean_name(entry['path'])
        check(path not in seen and entry['mode'] in ('040000','100644','100755'),'tree entry')
        seen.add(path)
        directory=entry['mode']=='040000'
        check(entry['type']==('tree' if directory else 'blob'),'file type')
        key=path.name.encode()+ (b'/' if directory else b'')
        payload=entry['mode'].lstrip('0').encode()+b' '+path.name.encode()+b'\0'+bytes.fromhex(entry['sha'])
        dirs[str(path.parent)].append((key,payload))
        if directory:
            refs[str(path)]=entry['sha']
        else:
            files[str(path)]=entry
    check(set(dirs)==set(refs),'missing subtree')
    for name,items in dirs.items():
        check(git_id('tree',b''.join(raw for _,raw in sorted(items)))==refs[name],'unverified tree')
    check(len(files)==6441 and sum(x['size'] for x in files.values())==178506871,'archive size')
    return files


def go_release(root):
    releases=decode(public(root,'go-releases.json',RELEASES,16000000).read_bytes())
    name=GO+'.linux-amd64.tar.gz'
    matches=[x for row in releases if row['version']==GO for x in row['files'] if x['filename']==name]
    check(len(matches)==1 and matches[0]['sha256']==GO_SUM and matches[0]['size']==67114759,
          'wrong Linux toolchain')
    return matches[0]


def check_source(path,entry):
    check(path.is_file() and not path.is_symlink() and path.stat().st_size==entry['size']
          and bool(path.stat().st_mode & 0o111)==(entry['mode']=='100755')
          and git_id('blob',path.read_bytes())==entry['sha'],'source mismatch '+entry['path'])


def extract(archive,destination,prefix,budget,entries=None):
    check(destination.resolve()==destination and not destination.is_symlink(),'extraction root')
    if destination.exists():
        check(destination.is_dir(),'extraction directory')
        return
    check(shutil.disk_usage(destination.parent).free>=budget+3*(1<<30),'expansion budget')
    candidate=Path(tempfile.mkdtemp(prefix=destination.name+'.new-',dir=destination.parent))
    seen=set()
    with tarfile.open(archive,'r|gz') as tar:
        for member in tar:
            p=clean_name(member.name.rstrip('/'))
            check(p.parts[0]==prefix and (member.isdir() or member.isreg()),'archive root or file type')
            if member.isdir():
                continue
            name=p.relative_to(prefix).as_posix()
            check(name not in seen and name!='.' and 0<=member.size<=budget,'archive bounds')
            seen.add(name)
            if entries is not None:
                check(name in entries and member.size==entries[name]['size'],'unregistered member')
            budget-=member.size
            dest=candidate/name
            dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            with tar.extractfile(member) as source,dest.open('xb') as target:
                shutil.copyfileobj(source,target)
            dest.chmod(0o700 if member.mode & 0o111 else 0o600)
            if entries is not None:
                check_source(dest,entries[name])
    check(entries is None or seen==set(entries),'missing archive files')
    candidate.rename(destination)


def sources(root):
    spec=lock()
    files=manifest(root)
    release=go_release(root)
    tar=public(root,release['filename'],'https://dl.google.com/go/'+release['filename'],release['size'])
    check(digest(tar)==GO_SUM and tar.stat().st_size==release['size'],'toolchain archive')
    src=public(root,'weknora.tar.gz',ARCHIVE,240<<20)
    s=root/'source'
    extract(src,s,'WeKnora-'+COMMIT,256<<20,files)
    check({p.relative_to(s).as_posix() for p in s.rglob('*') if p.is_file() or p.is_symlink()}==set(files),
          'changed source tree')
    for name,entry in files.items():
        check_source(s/name,entry)
    for name,key in [('LICENSE','licenseSha256'),('THIRD_PARTY_NOTICES.md','noticesSha256')]:
        check(digest(s/name)==spec['weknora'][key],'notice')
    replacements={}
    for item in spec['overlay']:
        original=s/item['path']
        reviewed=(LOCK/item['replacement']).resolve()
        check(reviewed.is_relative_to(LOCK.resolve()) and digest(original)==item['upstreamSha256'] and digest(reviewed)==item['replacementSha256'],
              'unverified overlay')
        # Immutable upstream dependency substitution from the desktop build lock.
        # No execution or change of the repository build/installation code.
        replacements[str(original)]=str(reviewed)
    overlay=root/'overlay.json'
    payload=encode(dict(Replace=replacements))
    check(overlay.resolve()==overlay and not overlay.is_symlink(),'overlay location')
    if not overlay.exists():
        with overlay.open('x') as f:
            f.write(payload)
    check(overlay.read_text()==payload,'unexpected overlay')
    extract(tar,root/'go','go',512<<20)
    check((root/'go/VERSION').read_text().splitlines()[0]==GO,'Go version')
    # Revalidate extracted toolchain bytes before any Go execution.
    go_files=set()
    with tarfile.open(tar,'r|gz') as handle:
        for item in handle:
            if not item.isreg():
                continue
            rel=clean_name(item.name).relative_to('go')
            path=root/'go'/rel
            with handle.extractfile(item) as f:
                expected=hashlib.file_digest(f,'sha256').hexdigest()
            check(digest(path)==expected and
                  bool(path.stat().st_mode & 0o111)==bool(item.mode & 0o111),'Go tree mismatch')
            go_files.add(str(rel))
    check(go_files=={p.relative_to(root/'go').as_posix() for p in (root/'go').rglob('*')
                      if p.is_file() or p.is_symlink()},'extra toolchain file')
    return dict(lock=PIN,commit=COMMIT,source_tree=TREE,files=len(files),source_bytes=src.stat().st_size,
        source_sha256=digest(src),go=release,go_mod=digest(s/'go.mod'),go_sum=digest(s/'go.sum'),
        license=digest(s/'LICENSE'),notices=digest(s/'THIRD_PARTY_NOTICES.md'),
        overlay=[v['replacementSha256'] for v in spec['overlay']])


if __name__=='__main__':
    base=folder(sys.argv[1])
    if sys.argv[2]=='metadata':
        lock()
        print(encode(dict(verified_tree=TREE,files=len(manifest(base)),go=go_release(base))))
    elif sys.argv[2]=='sources':
        print(json.dumps(sources(base),indent=2))
    else:
        raise ValueError('stage')
