"""Read only the public synthetic development harness dependencies at a fixed commit."""
import hashlib
from pathlib import Path
import subprocess
import sys
from transport_v1 import BASE,FILE,check,decode,encode,sha

ROOT=('books challenges examples holdout registered_routes synthetic windows mapping oracle '
      'balance_conflict chronology conditional lifecycle verify score posting_orders').split()
PHASE=('observe composition engine fresh fixtures linux_pins linux_review linux_runtime acquire '
       'freeze intake inventory material measure matrix compact review_audit scopes issuer columns').split()
EXTRA=('linux_pins.json','loopback.cjs','review_budget.cjs','budget_spec.py')
FILES=tuple([k+'.py' for k in ROOT]+['phase2/'+k+'.py' for k in PHASE]+['phase2/'+k for k in EXTRA])
COMMON={'app':'c975f69fbd8bf2821275b078cbed1adb98dbbde5',
        'desktop':'fe35767584aa00d31bb86089d55166c1849f1e47',
        'tests':'5cc63b5f5e1da5caafd6fd2b1846654e07aba1fe',
        'requirements-dev.lock':'40bde7e09784dc9c7afb6af90892385555cbf3fa'}
REPO='repos/Eysn0130/FundsTrace/'
PINS='8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51'


def checked_output(args):
    return subprocess.check_output(args,timeout=70)


def get(path):
    return checked_output(['gh','api','-H','Accept: application/vnd.github.raw+json',REPO+path])


def git_file(data):
    return hashlib.sha1(f'blob {len(data)}\0'.encode()+data,usedforsecurity=False).hexdigest()


def check_trees():
    for file,digest in COMMON.items():
        check(checked_output(['git','rev-parse','HEAD:'+file]).decode().strip()==digest,'local tree')
        check(not checked_output(['git','status','--porcelain','--untracked-files=all','--',file]),
              'modified references')


def prepare(root):
    check(root.is_absolute() and root.resolve()==root and not root.is_relative_to(Path.cwd())
          and root.parts[-2:]==('ft25','v1'),'scratch')
    check_trees()
    sources=root/'public'
    sources.mkdir(mode=0o700,exist_ok=True)
    lock=root/'files.json'
    if not lock.exists():
        entries={e['path']:e['sha'] for e in decode(get('git/trees/'+BASE))['tree']}
        check(all(entries[k]==v for k,v in COMMON.items()),'different production interfaces')
        listing={}
        def trees(digest):
            return {e['path']:e for e in decode(get('git/trees/'+digest))['tree']}
        base=trees(trees(entries['research'])['cloud_2p1']['sha'])
        for sub,items in (('',base),('phase2/',trees(base['phase2']['sha']))):
            for name,item in items.items():
                path=sub+name
                if path in FILES:
                    check(item['type']=='blob' and item['mode']=='100644' and item['size']<256000,'source admission')
                    listing[path]=item['sha']
        check(set(listing)==set(FILES),'missing diagnostic code '+str(set(FILES)-set(listing)))
        with lock.open('x') as f:
            print(encode(listing),file=f)
    hashes=decode(lock.read_bytes())
    check(set(hashes)==set(FILES),'unexpected file set')
    pinned={}
    for name in sorted(FILES):
        dst=sources/name
        if not dst.exists():
            body=get('contents/research/cloud_2p1/'+name+'?ref='+BASE)
            check(git_file(body)==hashes[name],'source bytes')
            dst.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            with dst.open('xb') as f:
                f.write(body)
        check(not dst.is_symlink() and git_file(dst.read_bytes())==hashes[name],'cached file')
        pinned[name]=sha(dst.read_bytes())
    check(pinned['phase2/linux_pins.json']==PINS and sha((root/'transport.json').read_bytes())==FILE,
          'wrong replay assets')
    return dict(base=BASE,transport=FILE,pins=PINS,common=COMMON,review=sha(encode(pinned).encode()),files=pinned)


if __name__=='__main__':
    print(encode(prepare(Path(sys.argv[1]))))
