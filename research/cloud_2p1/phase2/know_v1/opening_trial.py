"""Separately enrolled opening-balance study. One controlled run per stage, no inference."""
from argparse import ArgumentParser
import os
from random import Random
import sys

from .. import composition,fresh
from ..engine import require
from ..fresh import binary,digest,read,save
from . import data,guard,opening_inputs as author,opening_practice as runner

ROOT = data.ROOT/"opening-registered-v1"
PACKETS = ROOT/"questions.json"
REFERENCE = ROOT/"signed.json"
START = ROOT/"enrolled.json"
ARCHIVE = ROOT/"observed.json"
PLAN = data.HERE/"opening_plan.json"
COMMITMENTS = data.HERE/"opening_observations.json"
FILES = runner.FILES+("opening_public.json","opening_trial.py","opening_audit.py","opening_checks.py",
                      "opening_controls.json","OPENING_STUDY.md")
STAGES = runner.STAGES
FLAGS = dict(production=False,activation=False,inference=False,synthetic_only=True)


def fingerprint(text):
    # Detect an equivalent public book independently of signs or physical order.
    return digest(binary(sorted([line.split(",")[k] for k in (0,1,3,4,5,6)]
                                for line in text.splitlines()[1:])))


def public_fingerprints():
    public = [r for seed in (101,233,701) for r,_ in author.draw(seed)]
    public.extend(text for text,_ in runner.public())
    public.extend(author.render(Random(n),tag)[0] for n,tag in
                  ((37,"early_a"),(491173,"descending_b")))
    return set(map(fingerprint,public))


def protocol(revision,questions,labels):
    return dict(schema="ft25-independent-opening/1",source=revision,build=guard.build(FILES),
                positions=20,registered_stock=2,opening_opportunities=4,controls=14,
                source_digest=questions,reference_digest=labels,
                public=digest(binary(sorted(public_fingerprints()))),
                minimum_steps=20,minimum_distinct_amounts=5,stages=list(STAGES),**FLAGS)


def prepare():
    require(not any(p.exists() for p in (ROOT,PLAN,COMMITMENTS)), "prior study")
    revision = guard.public_head()
    confirmed = guard.committed(runner.OUTPUT,revision)
    require(confirmed["pilot"]==runner.registration() and
            binary(confirmed)==binary(runner.check()),"unverified public pilot")
    adverse = guard.committed(data.HERE/"opening_controls.json",revision)
    require(adverse["denied"]==206 and adverse["public_positions"]==6 and adverse["inference"] is False
            and adverse["pilot"]==digest(binary(confirmed)),
            "no public mutation checks")
    stamp = guard.build(FILES)
    ROOT.mkdir(mode=0o700)
    pairs = author.draw(os.urandom(32))
    sources = [s for s,_ in pairs]
    private = [dict(source=digest(s.encode()),truth=truth) for s,truth in pairs]
    q = save(PACKETS,sources)
    r = save(REFERENCE,dict(salt=os.urandom(32).hex(),positions=private))
    fingerprints = set(map(fingerprint,sources))
    require(len(fingerprints)==len(sources)==20 and not fingerprints.intersection(public_fingerprints()),
            "repeated source")
    require(digest(PACKETS.read_bytes())==q and digest(REFERENCE.read_bytes())==r,"incomplete enrollment")
    plan = protocol(revision,q,r)
    require(guard.public_head()==revision and plan["build"]==stamp,"changed study")
    print("RESULT",guard.record(PLAN,plan))


def inputs(plan):
    require(ROOT.is_dir() and ROOT.resolve()==ROOT and ROOT.stat().st_uid==os.getuid() and
            not ROOT.stat().st_mode & 0o077 and not PACKETS.is_symlink(),"untrusted cohort")
    raw = read(PACKETS)
    require(type(raw) is list and all(type(t) is str and t.endswith("\n") for t in raw)
            and len(set(raw))==len(raw)==plan["positions"]==20 and
            digest(binary(raw))==plan["source_digest"], "different input population")
    return [s.encode() for s in raw]


def bound():
    require(START.is_file() and START.resolve()==START,"missing registration")
    saved = read(START)
    enrolled = guard.check_lock(PLAN,saved["revision"],saved["plan"],guard.build(FILES))
    expected = protocol(enrolled["source"],enrolled["source_digest"],enrolled["reference_digest"])
    require(binary(expected)==binary(enrolled),"changed acceptance")
    folder = composition.RUNS/saved["application"]
    composition.check(folder)
    return saved,enrolled,folder,inputs(enrolled)


def run(stage):
    head = guard.public_head()
    if stage=="apply":
        require(not START.exists() and not COMMITMENTS.exists(),"already enrolled")
        plan = guard.committed(PLAN,head)
        require(binary(plan)==binary(protocol(plan["source"],plan["source_digest"],plan["reference_digest"])),
                "unregistered plan")
        inputs(plan)
        folder = composition.create()
        save(START,dict(plan=digest(binary(plan)),revision=head,application=folder.name))
    saved,_,folder,packets = bound()
    require(not COMMITMENTS.exists() and not ARCHIVE.exists() and head==guard.public_head(),"closed cohort")
    for previous in STAGES[:STAGES.index(stage)]:
        runner.earlier(folder,previous,packets,saved["plan"])
    runner.execute(folder,stage,__spec__.name)
    runner.earlier(folder,stage,packets,saved["plan"])
    print("RESULT",stage,"checked",len(packets))


def rebuild():
    from . import opening_audit
    saved,plan,folder,packets = bound()
    rows = {s:runner.earlier(folder,s,packets,saved["plan"]) for s in STAGES}
    commitment = opening_audit.census(packets,rows)
    # Bind starts, completions and exit witnesses as a group. Raw logs stay in private scratch.
    custody = digest(binary([[digest((folder/(stage+ext)).read_bytes())
                              for ext in (".start",".complete",".exit")] for stage in STAGES]))
    receipt = dict(schema=plan["schema"]+"/bindings",plan=saved["plan"],revision=saved["revision"],
                   positions=len(packets),stages={k:digest(binary(v)) for k,v in rows.items()},
                   archive=commitment,history=custody,**FLAGS)
    return receipt,plan,rows


def observe():
    require(not COMMITMENTS.exists(),"already published")
    head = guard.public_head()
    receipt,_,rows = rebuild()
    if not ARCHIVE.exists():
        save(ARCHIVE,rows)
    require(ARCHIVE.read_bytes()==binary(rows) and head==guard.public_head(),"mixed capture")
    print("RESULT",guard.record(COMMITMENTS,receipt))


def eligible():
    head = guard.public_head()
    published = guard.committed(COMMITMENTS,head)
    receipt,plan,rows = rebuild()
    require(binary(receipt)==binary(published) and ARCHIVE.read_bytes()==binary(rows)
            and guard.public_head()==head,"unpublished observations")
    return published,plan,rows


if __name__=="__main__":
    os.umask(0o077)
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare",action="store_true")
    mode.add_argument("--run",choices=STAGES)
    mode.add_argument("--worker",choices=STAGES)
    mode.add_argument("--observe",action="store_true")
    mode.add_argument("--verify",action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare()
    elif args.worker:
        require(not COMMITMENTS.exists() and not ARCHIVE.exists(),"closed study")
        saved,_,folder,packets = bound()
        runner.run_stage(folder,args.worker,packets,saved["plan"])
    elif args.run:
        run(args.run)
    elif args.observe:
        observe()
    else:
        print("RESULT",digest(binary(eligible()[0])))
