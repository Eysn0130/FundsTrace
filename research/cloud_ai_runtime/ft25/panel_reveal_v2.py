"""Post-collection reader v2. Retain the original M22 file and scorer byte for byte."""
import inspect
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
import holdout
from holdout import (CLOCK, Counter, audit, check, compare, decode, digest, dist, encode, gate,
                     name_for, panel, prove, read_run, validate)
from worker import sha
import panel_public

ORIGINAL = 'd3feff6db31c6d9b70abc5f2ca0af2bc6a0097290744b9d44d9109230c7bab56'


def same_reader(old, new):
    call = 'file,stamp=verified(dest,index,arm,link)'
    resolved = 'file,stamp=holdout.verified(dest,index,arm,link)'
    check(old.count(call) == 1 and old.replace(call, resolved) == new, 'changed reader')


def verify_source():
    check(Path(holdout.__file__).resolve() == BASE/'holdout.py'
          and sha((BASE/'holdout.py').read_bytes()) == ORIGINAL, 'original file')
    same_reader(inspect.getsource(holdout.reveal), inspect.getsource(reveal))
    for key in reveal.__code__.co_names:
        if key in globals() and key != 'holdout':
            check(globals()[key] is getattr(holdout, key), 'different function')


# Only the name lookup on the stamp check is qualified below. In M22
# the earlier read of "verified" refers to the later local Counter.
def reveal(root,dest):
    spec=validate(root,dest)
    link=digest(spec)
    arms=[]
    for index,arm in enumerate(spec['arms']):
        check(not (dest/(name_for(index,arm)+'.failed')).exists(),'failed arm')
        file,stamp=holdout.verified(dest,index,arm,link)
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


def closed(root, dest, published):
    verify_source()
    check(dest.is_relative_to(root) and dest != root and dest.resolve() == dest, 'store')
    spec, _ = panel_public.commitment(root, published)
    check((dest/'spec').read_bytes() == published.read_bytes(), 'other commitment')
    names = {name_for(i, a)+'.pinned' for i, a in enumerate(spec['arms'])}
    check(len(names) == len(spec['arms']) and names == {f.name for f in dest.glob('*.pinned')}
          and not any(dest.glob('*.failed')), 'incomplete')
    stamps = panel_public.stamp_chain(dest, spec)
    record = reveal(root, dest)
    check(record['chain'] == stamps[-1][1] and len(record['runs']) == len(stamps), 'chain')
    return record


if __name__ == '__main__':
    root, dest, published = (Path(x).resolve() for x in sys.argv[1:])
    print(encode(closed(root, dest, published)))
