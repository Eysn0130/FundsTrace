"""Commit, run and reveal new synthetic strata. No production evaluation material."""
from collections import Counter
import json
from pathlib import Path
import secrets
import subprocess
import sys

from capsule import collect, identity
from score import compare,gate,read_run
from sourcebook import audit, make, prove
from worker import CLOCK, check, decode, encode, sha

ARMS=['control','serial','paired13','paired','paired','paired13','serial','control']


def digest(x):
    return sha(encode(x).encode())


def write(path,value):
    with path.open('x') as f:
        print(encode(value),file=f)


def freeze(root,dest,blocks=1):
    check(dest.is_relative_to(root) and not dest.exists(),'new isolated output required')
    dest.mkdir(mode=0o700)
    seed=secrets.randbits(192)
    p,l=make(seed,blocks)
    audit(p,l)
    spec=dict(head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
        code=identity(root),generator=sha(Path(__file__).with_name('sourcebook.py').read_bytes()),
        harness=sha(Path(__file__).read_bytes()),capsule=sha(Path(__file__).with_name('capsule.py').read_bytes()),
        inputs=digest(p),oracle=digest(l),commitment=digest([str(seed),blocks,p,l]),
        blocks=blocks,packets=len(p),arms=ARMS)
    write(dest/'packets',p)
    write(dest/'private_seed',str(seed))
    write(dest/'spec',spec)
    return spec


def validate(root,dest):
    spec=decode((dest/'spec').read_bytes())
    check(spec['code']==identity(root) and spec['generator']==sha(Path(__file__).with_name('sourcebook.py').read_bytes())
        and spec['harness']==sha(Path(__file__).read_bytes()) and spec['arms']==ARMS
        and spec['capsule']==sha(Path(__file__).with_name('capsule.py').read_bytes()),'frozen candidate changed')
    check(digest(decode((dest/'packets').read_bytes()))==spec['inputs'],'packet digest')
    return spec


def execute(root,dest):
    spec=validate(root,dest)
    link=digest(spec)
    for index,mode in enumerate(ARMS):
        name=f'{index:02d}_{mode}'
        stamp=dest/(name+'.pinned')
        if stamp.exists():
            data=decode(stamp.read_bytes())
            check(data['parent']==link and data['file']==sha((dest/name/'receipts').read_bytes()),'pinned result')
        else:
            validate(root,dest)
            start=CLOCK()
            file=collect(root,dest/'packets',dest/name,mode)
            data=dict(parent=link,file=file,elapsed_ms=(CLOCK()-start)/1e6)
            write(stamp,data)
        link=digest(data)
        print(name,link,flush=True)
    return link


def reveal(root,dest):
    spec=validate(root,dest)
    link=digest(spec)
    arms=[]
    for i,mode in enumerate(ARMS):
        name=f'{i:02d}_{mode}'
        stamp=decode((dest/(name+'.pinned')).read_bytes())
        file=dest/name/'receipts'
        check(stamp['parent']==link and stamp['file']==sha(file.read_bytes()),'broken collection chain')
        link=digest(stamp)
        arms.append((mode,file,stamp))
    # Only now reconstruct the hidden labels. Each collector saw one input
    # array and an empty, per-attempt output volume inside its own namespace.
    seed=decode((dest/'private_seed').read_bytes())
    p,l=make(int(seed),spec['blocks'])
    check(digest([seed,spec['blocks'],p,l])==spec['commitment'] and digest(l)==spec['oracle']
          and digest(p)==spec['inputs'],'bad reveal')
    totals=audit(p,l)
    totals['minor_units']={k:str(v) for k,v in totals['minor_units'].items()}
    out=dict(frozen=spec,seed=seed,chain=link,original=totals,runs=[])
    for n,(mode,file,pin) in enumerate(arms):
        row,votes=read_run(file,p,l)
        if n==0:
            base=votes
        row['mode']=mode
        row['capsule_ms']=round(pin['elapsed_ms'],2)
        row['diff']=compare(base,votes)
        by_kind=Counter()
        correct=Counter()
        proposal=Counter()
        verified=Counter()
        wrong=Counter()
        outcomes=[]
        for i,(label,pair) in enumerate(zip(l,votes)):
            original=decode(p[i])
            again=prove(decode(original['state']))
            check(again=={k:v for k,v in label.items() if k!='request'},'readback drift')
            kind=label['kind']
            by_kind[kind]+=1
            a,b=pair
            correct[kind]+=int(a['ok'] and b['ok'])
            if gate(a,b)=='proposal':
                proposal[kind]+=1
                if a['choice']==again['answer']:
                    verified[kind]+=1
                else:
                    wrong[kind]+=1
            outcomes.append([label['request'],a['digest'],b['digest']])
        row.update(strata=dict(offered=by_kind,both_correct=correct,proposals=proposal,
                              verified_proposals=verified,wrong_proposals=wrong),
                   verified_proposals_per_min=round(sum(verified.values())*60000/row['wall_ms'],5),
                   readback_chain=digest(outcomes),settled=0)
        out['runs'].append(row)
    return out


if __name__=='__main__':
    cmd=sys.argv[1]
    root=Path(sys.argv[2]).resolve()
    dest=Path(sys.argv[3]).resolve()
    if cmd=='freeze':
        print(encode(freeze(root,dest)))
    elif cmd=='run':
        execute(root,dest)
    elif cmd=='reveal':
        print(json.dumps(reveal(root,dest),indent=2,allow_nan=False))
    else:
        raise ValueError('mode')
