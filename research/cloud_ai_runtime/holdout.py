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

STRATEGIES=('control','serial','paired13','paired')
COHORT_SIZES=(6,8,8,6,8,8,6,8,8,6)
BASE=Path(__file__).resolve().parent


def schedule(sizes=COHORT_SIZES):
    """Each block has the same CPU strategies. Counterbalance order by reversing the whole visit."""
    check(len(sizes)>0 and all(type(n) is int and n>=2 and n%2==0 for n in sizes),'whole pairs')
    first=[]
    begin=0
    for g,n in enumerate(sizes):
        for mode in STRATEGIES:
            first.append(dict(group=g,mode=mode,start=begin,length=n))
        begin+=n
    return [dict(v,visit=j) for j,order in enumerate((first,reversed(first))) for v in order]


def digest(x):
    return sha(encode(x).encode())


def write(path,value):
    with path.open('x') as f:
        print(encode(value),file=f)


def artifacts(root):
    files=['sourcebook.py','holdout.py','capsule.py','score.py','readback.py','paired_summary.py',
           'Cargo.toml','Cargo.lock',*sorted(p.relative_to(BASE).as_posix() for p in (BASE/'src').rglob('*.rs'))]
    return {**identity(root),**{f:sha((BASE/f).read_bytes()) for f in files}}


def panel(seed,blocks):
    if blocks==0:
        check(seed==44,'development only')
        packets,labels=make(44)
        # Preserve the three pre-existing development probes plus their reversals.
        positions=(6,7,4,5,0,1)
        return [packets[i] for i in positions],[labels[i] for i in positions]
    return make(seed,blocks)


def cohorts(blocks):
    check(blocks in (0,1,3),'workload')
    return {0:[6],1:[24],3:list(COHORT_SIZES)}[blocks]


def freeze(root,dest,blocks=3,*,seed=None):
    check(root.is_absolute() and dest.is_relative_to(root) and not dest.exists()
          and not root.is_relative_to(Path.cwd()),'new isolated output required')
    sizes=cohorts(blocks)
    dest.mkdir(mode=0o700)
    seed=secrets.randbits(192) if seed is None else seed
    started=CLOCK()
    p,l=panel(seed,blocks)
    audit(p,l)
    check(sum(sizes)==len(p),'panel shape')
    prepare_ms=(CLOCK()-started)/1e6
    inputs=[]
    for g,n in enumerate(sizes):
        start=sum(sizes[:g])
        group=p[start:start+n]
        write(dest/f'input-{g:02d}',group)
        inputs.append(digest(group))
    spec=dict(version=2,development=blocks==0,head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
        code=artifacts(root),inputs=digest(p),oracle=digest(l),
        commitment=digest([str(seed),blocks,p,l]),prepare_ms=prepare_ms,blocks=blocks,
        packets=len(p),groups=sizes,slices=inputs,arms=schedule(sizes))
    write(dest/'private_seed',str(seed))
    write(dest/'spec',spec)
    return spec


def validate(root,dest):
    spec=decode((dest/'spec').read_bytes())
    sizes=spec['groups']
    check(spec['version']==2 and spec['code']==artifacts(root) and spec['arms']==schedule(sizes)
          and sizes==cohorts(spec['blocks']) and spec['development']==(spec['blocks']==0)
          and len(sizes)==len(spec['slices']) and sum(sizes)==spec['packets'],
          'frozen candidate changed')
    all_inputs=[]
    for g,(n,pin) in enumerate(zip(sizes,spec['slices'])):
        group=decode((dest/f'input-{g:02d}').read_bytes())
        check(len(group)==n and digest(group)==pin,'changed cohort')
        all_inputs.extend(group)
    check(digest(all_inputs)==spec['inputs'],'changed panel')
    return spec


def name_for(index,arm):
    return f'{index:02d}_{arm["mode"]}'


def verified(dest,index,arm,parent):
    name=name_for(index,arm)
    stamp=decode((dest/(name+'.pinned')).read_bytes())
    file=dest/name/'receipts'
    check(stamp['parent']==parent and stamp['arm']==arm and stamp['tree']==tree(dest/name)
          and stamp['file']==sha(file.read_bytes()) and not stamp['memory_events']['oom']
          and not stamp['memory_events']['oom_kill'],'broken collection chain')
    return file,stamp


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
    for index,arm in enumerate(spec['arms']):
        name=name_for(index,arm)
        stamp=dest/(name+'.pinned')
        if not stamp.exists():
            check(not (dest/name).exists(),'preserve incomplete arm and requalify')
            check(validate(root,dest)==spec,'changed spec')
            start=CLOCK()
            events=pressure()
            ru=resource.getrusage(resource.RUSAGE_CHILDREN)
            try:
                file=collect(root,dest/f'input-{arm["group"]:02d}',dest/name,arm['mode'])
                end=resource.getrusage(resource.RUSAGE_CHILDREN)
                deltas={k:v-events[k] for k,v in pressure().items()}
                check(not deltas['oom'] and not deltas['oom_kill'],'memory failure')
                data=dict(parent=link,arm=arm,file=file,tree=tree(dest/name),elapsed_ms=(CLOCK()-start)/1e6,
                    cpu_s=round(end.ru_utime+end.ru_stime-ru.ru_utime-ru.ru_stime,6),
                    major_faults=end.ru_majflt-ru.ru_majflt,memory_events=deltas)
                check(validate(root,dest)==spec,'changed collector')
                write(stamp,data)
            except BaseException as exc:
                attempted=dest/name/'receipts'
                write(dest/(name+'.failed'),dict(parent=link,arm=arm,error=type(exc).__name__,
                    file=sha(attempted.read_bytes()) if attempted.exists() else None,
                    elapsed_ms=(CLOCK()-start)/1e6,memory_events={k:v-events[k] for k,v in pressure().items()}))
                raise
        _,data=verified(dest,index,arm,link)
        link=digest(data)
        print(name,link,flush=True)
    return link


def reveal(root,dest):
    spec=validate(root,dest)
    link=digest(spec)
    arms=[]
    for index,arm in enumerate(spec['arms']):
        check(not (dest/(name_for(index,arm)+'.failed')).exists(),'failed arm')
        file,stamp=verified(dest,index,arm,link)
        link=digest(stamp)
        arms.append((arm,file,stamp))
    # This is the first seed access after freezing. No scoring at intermediate stops.
    seed=decode((dest/'private_seed').read_bytes())
    all_packets,labels=panel(int(seed),spec['blocks'])
    check(digest([seed,spec['blocks'],all_packets,labels])==spec['commitment']
          and digest(labels)==spec['oracle'] and digest(all_packets)==spec['inputs'],'bad reveal')
    totals=audit(all_packets,labels)
    totals['minor_units']={k:str(v) for k,v in totals['minor_units'].items()}
    out=dict(frozen=spec,seed=seed,chain=link,original=totals,runs=[])
    reference={}
    for arm,file,pin in arms:
        mode=arm['mode']
        g,start,n=arm['group'],arm['start'],arm['length']
        p,l=all_packets[start:start+n],labels[start:start+n]
        check(digest(p)==spec['slices'][g],'wrong input order')
        row,votes=read_run(file,p,l,attested=True)
        check(row.get('mode','control')==mode and (mode=='control' or row['binary']==spec['code']['ft-lab']),
              'wrong arm identity')
        if g not in reference:
            check(mode=='control' and arm['visit']==0,'control first')
            reference[g]=votes
        base=reference[g]
        row.update(arm=arm,mode=mode)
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
            offer.append(dict(i=start+i,kind=kind,reversed=bool(i%2),source=again['source_sha'],request=label['request'],
                response_hashes=[a['digest'],b['digest']],correct=[a['ok'],b['ok']],
                confidence=[a['confidence'],b['confidence']],required_abstention=must,
                choice_index=[list(original['questions']['choice']['criteria']).index(v['choice']) for v in pair],
                probability_sha=[digest(v['probabilities']) for v in pair],
                input_tokens=[v['tokens'] for v in pair],
                route=route,role_ms=[round(a['ms'],3),round(b['ms'],3)]))
            outcomes.append([label['request'],a['digest'],b['digest']])
            readback.append((CLOCK()-t)/1e6)
        check(len(offer)==len(l) and refusal['required']==sum(y['answer']=='unknown' for y in l),'coverage')
        preparation=spec['prepare_ms']*n/spec['packets']
        exact_ms=pin['elapsed_ms']+preparation+sum(readback)
        row.update(offers=offer,preparation_share_ms=preparation,readback_total_ms=sum(readback),must_abstain=refusal,analysis_ms=round(exact_ms,3),
                   both_correct_per_analysis_min=round(row['both_correct']*60000/exact_ms,5),
                   settled_per_min=0,cpu_seconds_per_settlement=None,
                   strata=dict(offered=by_kind,both_correct=correct,proposals=proposal,
                              verified_proposals=verified,wrong_proposals=wrong),
                   verified_proposals_per_min=round(sum(verified.values())*60000/exact_ms,5),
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
    elif cmd=='pilot':
        print(encode(freeze(root,dest,0,seed=44)))
    elif cmd=='replay':
        record=decode(Path(sys.argv[4]).read_bytes())
        prior=record['frozen']
        new=freeze(root,dest,prior['blocks'],seed=int(record['seed']))
        check(all(prior[k]==new[k] for k in ('groups','slices','arms','commitment','inputs','oracle')),
              'reproduction mismatch')
        print(encode(new))
    elif cmd=='run':
        if len(sys.argv)>4:
            check(decode(Path(sys.argv[4]).read_bytes())==validate(root,dest),'published spec changed')
        execute(root,dest)
    elif cmd=='reveal':
        if len(sys.argv)>4:
            check(decode(Path(sys.argv[4]).read_bytes())==validate(root,dest),'published spec changed')
        print(encode(reveal(root,dest)))
    else:
        raise ValueError('mode')
