"""Commit, run and reveal new synthetic strata. No production evaluation material."""
from collections import Counter
import json
from pathlib import Path
import secrets
import resource
import subprocess
import sys

from capsule import collect, identity
from score import compare,dist,gate,read_run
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
    started=CLOCK()
    p,l=make(seed,blocks)
    audit(p,l)
    prepare_ms=(CLOCK()-started)/1e6
    spec=dict(head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
        code=identity(root),generator=sha(Path(__file__).with_name('sourcebook.py').read_bytes()),
        harness=sha(Path(__file__).read_bytes()),capsule=sha(Path(__file__).with_name('capsule.py').read_bytes()),
        inputs=digest(p),oracle=digest(l),commitment=digest([str(seed),blocks,p,l]),
        scorer=sha(Path(__file__).with_name('score.py').read_bytes()),
        proof=sha(Path(__file__).with_name('readback.py').read_bytes()),
        prepare_ms=prepare_ms,blocks=blocks,packets=len(p),arms=ARMS)
    write(dest/'packets',p)
    write(dest/'private_seed',str(seed))
    write(dest/'spec',spec)
    return spec


def validate(root,dest):
    spec=decode((dest/'spec').read_bytes())
    check(spec['code']==identity(root) and spec['generator']==sha(Path(__file__).with_name('sourcebook.py').read_bytes())
        and spec['harness']==sha(Path(__file__).read_bytes()) and spec['arms']==ARMS
        and spec['scorer']==sha(Path(__file__).with_name('score.py').read_bytes())
        and spec['proof']==sha(Path(__file__).with_name('readback.py').read_bytes())
        and spec['capsule']==sha(Path(__file__).with_name('capsule.py').read_bytes()),'frozen candidate changed')
    check(digest(decode((dest/'packets').read_bytes()))==spec['inputs'],'packet digest')
    return spec


def pressure():
    p=Path('/sys/fs/cgroup/memory.events')
    return {k:int(v) for k,v in (x.split() for x in p.read_text().splitlines())}


def tree(arm):
    stats=decode((arm/'meter').read_bytes())
    check(stats['exit']==stats['survivors']==0 and stats['samples']>0 and
          stats['sampled_tree_kib']>=stats['sampled_servers_kib']>2000000,'worker accounting')
    return stats


def execute(root,dest):
    spec=validate(root,dest)
    link=digest(spec)
    for index,mode in enumerate(ARMS):
        name=f'{index:02d}_{mode}'
        stamp=dest/(name+'.pinned')
        if stamp.exists():
            data=decode(stamp.read_bytes())
            check(data['parent']==link and data['tree']==tree(dest/name) and data['file']==sha((dest/name/'receipts').read_bytes()),'pinned result')
        else:
            validate(root,dest)
            start=CLOCK()
            events=pressure()
            ru=resource.getrusage(resource.RUSAGE_CHILDREN)
            file=collect(root,dest/'packets',dest/name,mode)
            end=resource.getrusage(resource.RUSAGE_CHILDREN)
            deltas={k:v-events[k] for k,v in pressure().items()}
            check(not deltas['oom'] and not deltas['oom_kill'],'memory failure')
            data=dict(parent=link,file=file,tree=tree(dest/name),elapsed_ms=(CLOCK()-start)/1e6,
                cpu_s=round(end.ru_utime+end.ru_stime-ru.ru_utime-ru.ru_stime,6),
                major_faults=end.ru_majflt-ru.ru_majflt,memory_events=deltas)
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
        check(stamp['parent']==link and stamp['tree']==tree(dest/name) and stamp['file']==sha(file.read_bytes()),'broken collection chain')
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
        row,votes=read_run(file,p,l,attested=True)
        if n==0:
            base=votes
        row['mode']=mode
        row['meter']=pin['tree']
        row['receipt_chain_link']=digest(pin)
        row['capsule_ms']=round(pin['elapsed_ms'],2)
        row['cpu_s']=pin['cpu_s']
        row['major_faults']=pin['major_faults']
        row['memory_events']=pin['memory_events']
        row['cpu_s_per_both_correct']=round(pin['cpu_s']/row['both_correct'],4) if row['both_correct'] else None
        row['diff']=compare(base,votes)
        by_kind=Counter()
        correct=Counter()
        proposal=Counter()
        verified=Counter()
        wrong=Counter()
        outcomes=[]
        refusal=Counter()
        offer=[]
        readback=[]
        for i,(label,pair) in enumerate(zip(l,votes)):
            t=CLOCK()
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
            route=gate(a,b)
            must=again['answer']=='unknown'
            if must:
                refusal['required']+=1
                refusal['both_unknown']+=int(a['choice']==b['choice']=='unknown')
                refusal['incorrect_proposal']+=int(route=='proposal')
            offer.append(dict(i=i,kind=kind,source=again['source_sha'],request=label['request'],
                response_hashes=[a['digest'],b['digest']],correct=[a['ok'],b['ok']],
                confidence=[a['confidence'],b['confidence']],required_abstention=must,
                route=route,role_ms=[round(a['ms'],3),round(b['ms'],3)]))
            outcomes.append([label['request'],a['digest'],b['digest']])
            readback.append((CLOCK()-t)/1e6)
        check(len(offer)==len(l) and refusal['required']==totals['unknown_required'],'coverage')
        exact_ms=pin['elapsed_ms']+spec['prepare_ms']+sum(readback)
        row.update(offers=offer,must_abstain=refusal,analysis_ms=round(exact_ms,3),
                   both_correct_per_analysis_min=round(row['both_correct']*60000/exact_ms,5),
                   settled_per_min=0,cpu_seconds_per_settlement=None,
                   strata=dict(offered=by_kind,both_correct=correct,proposals=proposal,
                              verified_proposals=verified,wrong_proposals=wrong),
                   verified_proposals_per_min=round(sum(verified.values())*60000/row['wall_ms'],5),
                   cpu_s_per_verified_proposal=round(pin['cpu_s']/sum(verified.values()),4) if sum(verified.values()) else None,
                   readback_ms=dist(readback),readback_chain=digest(outcomes),settled=0)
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
