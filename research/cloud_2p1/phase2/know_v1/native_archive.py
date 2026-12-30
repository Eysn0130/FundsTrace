"""Bind the actual interrupted and residual evidence before any aggregate diagnosis.

No labels. Never reconstruct an interrupted verdict or a registered completion.
"""
from argparse import ArgumentParser
from collections import Counter
import re
import sys

from .. import fresh
from ..engine import require
from ..fresh import binary, digest, read
from . import data, guard, native_facts as facts, native_lock as lock, native_observation as original
from . import native_prefix as prefix, native_recovery as recovery, native_stage as stage

OUTPUT = data.HERE/"native_incident_bindings.json"
CHOICE = "9939f4dacc7a614fc563ca6d41a0fc7e2f17d1ae39a5bfe59cda381204395594"
SCOPE = ("native_archive.py", "native_stage.py", "native_transport.py", "native_transport_spec.py",
         "NATIVE_TRANSPORT.md") + recovery.REVIEWED


def original_denied():
    """Exercise the original observation check without its write or disclosure functions."""
    require(not lock.OBSERVED.exists() and digest(binary(lock.decision())) == CHOICE,
            "different selection or original already closed")
    try:
        original.rebuild()
    except ValueError as problem:
        trace = problem.__traceback__
        frames = []
        while trace:
            frames.append(trace.tb_frame.f_code)
            trace = trace.tb_next
        require(problem.args == ("failed or altered stage",) and facts.stages.__code__ in frames,
                "different original blocker")
        return "failed_or_altered_stage"
    raise ValueError("original denial lost")


def coverage(enrolled, seen, attempts):
    require(len(enrolled) == len(seen) == len(set(enrolled)) == 6 and list(enrolled) == list(seen),
            "missing, duplicated or reordered positions")
    require(set(attempts) == set(seen), "missing or extra case")
    for index,key in enumerate(enrolled):
        admission,arms,complete = attempts[key]
        require(admission in ("open","rule_present","unavailable"), "unknown gate")
        expected = (("single",) if index==2 else facts.ARMS) if admission=="open" else ()
        require(tuple(arms)==expected and type(complete) is bool and complete == (index!=2)
                and (index>=3 or admission=="open"), "lost, added or synthetic arm")


def remaining(root,cohort,sample):
    """Same evidence boundaries as the registered collector. The process history has its own verifier."""
    home = root/"result"
    key, = cohort["order"]
    banner = read(home/"application.json")
    require(set(banner) == {"application","source","mode"} and banner["mode"] == "registered"
            and banner["source"] == digest(binary(cohort))
            and re.fullmatch("isolated-[a-z0-9_]{8}",banner["application"])
            and {p.name for p in (root/"cases").iterdir()} == {banner["application"]}, "different application")
    item = read(home/(key+"-case.json"))
    claim = facts.binding(sample,item)
    summary = read(home/"complete.json")
    facts.same(summary,dict(mode="registered",cohort="controls",completed={key:digest(binary(item))}),
               "unbound measurement")
    results = [read(home/(phase+".json")) for phase in ("withdraw","empty")]
    require(all(set(r)=={key} for r in results), "lost retirement")
    facts.retirement(sample,item,results[0][key],results[1][key])
    expected = {"application.json","complete.json","timeline","withdraw.json","empty.json",key+"-case.json"}
    arms = {}
    if item["admission"] == "open":
        expected.add(key+"-bound.json")
        facts.same(read(home/(key+"-bound.json")),item,"changed grant")
        for name in facts.ARMS:
            expected.add(key+"-"+name+".json")
            arms[name] = read(home/(key+"-"+name+".json"))
    require({p.name for p in home.iterdir()} == expected and all(p.is_file() and p.resolve()==p
            for p in home.iterdir()), "incomplete record set")
    return dict(item=item,arms=arms,challenge=claim["proof"])


def bind():
    blocked = original_denied()
    original_root,cohort = prefix.frozen()
    samples = lock.samples()
    business = original.application()
    witness = stage.receipt("sixth")
    stage.verify(witness)
    _,trees,groups = recovery.locked()
    rows,_,partial = prefix.probe(original_root,cohort)
    order = cohort["order"]
    require(list(rows) == order[:3] and set(order)==set(samples)==set(business["positions"]),
            "wrong study prefix")
    units = [(original_root,cohort)]
    locations = {key:original_root for key in rows}
    for slot in recovery.SLOTS[1:]:
        root = trees[slot]
        one = groups[slot]
        key, = one["order"]
        require(key not in rows, "duplicate observation")
        rows[key] = remaining(root,one,samples[key])
        units.append((root,one))
        locations[key] = root
    require(len({root for root,_ in units}) == 4 and trees["restore"] not in {r for r,c in units},
            "duplicate store")
    attempts = {}
    references = set()
    domain = Counter()
    for k,r in rows.items():
        registration = r["item"]
        facts.same(business["positions"][k]["source"],registration["sources"],"application source changed")
        facts.same(business["positions"][k]["challenge"],r["challenge"],"application evidence changed")
        grant = facts.binding(samples[k],registration)
        require(not references.intersection(grant["uploads"]), "reused physical grant")
        references.update(grant["uploads"])
        domain[samples[k].kind] += 1
        attempts[k] = (grant["admission"],list(r["arms"]),(locations[k]/"result"/(k+"-case.json")).is_file())
    coverage(order,list(rows),attempts)
    require(domain == dict.fromkeys(fresh.POLICY,2), "lost domain")
    streams = [{p.name:digest(p.read_bytes()) for p in (root/"result").iterdir()} for root,_ in units]
    return dict(schema="ft25-native-interruption/1", build=digest(binary(guard.files(SCOPE))),
                registered=recovery.stopped.PLAN, stop=prefix.PIN, original_denial=blocked,
                choice=CHOICE, domains=dict(domain), positions=6, original_case_records=2,
                original_interrupted=1, residual_case_records=3, supplemental=digest(binary(witness)),
                business=digest(binary(business)), registration=digest(binary(cohort)),
                observations=digest(binary(rows)), archive=digest(binary(streams)),
                partial_validation=digest(binary(partial)), key_access=False, score=None,
                **prefix.LIMITS),units,rows


def checked():
    head = guard.public_head()
    marker,units,rows = bind()
    facts.same(guard.committed(OUTPUT,head),marker,"different interruption evidence")
    require(head == guard.public_head(), "publication changed")
    return marker,units,rows


if __name__ == "__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    if args.record:
        require(not OUTPUT.exists(), "already bound")
        base = guard.public_head()
        marker,_,_ = bind()
        require(base == guard.public_head(), "unpublished evidence")
        guard.record(OUTPUT,marker)
    else:
        marker,_,_ = checked()
    print("RESULT", digest(binary(marker)))
