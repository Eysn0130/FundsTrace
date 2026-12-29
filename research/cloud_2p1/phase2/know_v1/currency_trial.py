"""Pin a separate synthetic intake check and close all observations before its independent score."""
from argparse import ArgumentParser
import os
import subprocess
import sys

from .. import composition,fresh
from ..engine import require
from ..fresh import binary,digest
from . import currency_business as business, currency_inputs as inputs, data, guard

PLAN = data.HERE/"currency_plan.json"
RECEIPT = data.HERE/"currency_observations.json"
ENROLLED = inputs.LOCAL/"start.json"
ARCHIVE = inputs.LOCAL/"complete.json"
FILES = ("currency_intake.py","currency_controls.py","currency_controls.json","currency_cancel.json",
         "currency_inputs.py","currency_business.py","currency_practice.py","currency_trial.py","currency_spec.py",
         "currency_review.py","CURRENCY_TRIAL.md","unit_evidence.py","unit_exposure.json","guard.py","data.py")


def build():
    return guard.build(FILES)


def prepare():
    origin = guard.public_head()
    require(not PLAN.exists() and not inputs.LOCAL.exists(),"already prepared")
    candidate = build()
    reviewed = guard.committed(data.HERE/"currency_cancel.json",origin)
    require(reviewed==dict(schema="ft2-currency-cancel/1",cases=2,refused=10,cold_empty=2,
            acknowledged=1,retired=1,financial_credit=0,synthetic_only=True,production=False,activation=False),
            "missing application control")
    question = inputs.create()
    require(origin==guard.public_head(),"source moved")
    print("registration",guard.record(PLAN,dict(source=origin,build=candidate,commitment=question,
                stages=list(business.STAGES),production=False,activation=False,synthetic_only=True,
                inference=False,positions=6)))


def enrollment():
    entered = fresh.read(ENROLLED)
    locked = guard.check_lock(PLAN,entered["published"],entered["plan"],build())
    require(locked["stages"]==list(business.STAGES) and locked["positions"]==6
            and locked["production"] is locked["activation"] is locked["inference"] is False
            and locked["synthetic_only"] is True,"unregistered use")
    folder = composition.RUNS/entered["local"]
    composition.check(folder)
    packets = inputs.packets(locked["commitment"])
    return entered,locked,folder,packets


def worker(stage):
    entered,_,folder,packets = enrollment()
    require(not RECEIPT.exists() and not ARCHIVE.exists() and stage in business.STAGES,"stage closed")
    start = folder/(stage+".started")
    require(not start.exists() and all((folder/(s+".ok")).is_file()
            for s in business.STAGES[:business.STAGES.index(stage)]),"invalid predecessor or duplicate run")
    fresh.save(start,dict(stage=stage,plan=entered["plan"]))
    business.worker(folder,packets,stage)


def run(begin):
    require(not RECEIPT.exists() and not ARCHIVE.exists(),"closed study")
    if begin=="apply":
        root = guard.public_head()
        doc = guard.committed(PLAN,root)
        require(not ENROLLED.exists() and doc["build"]==build(),"changed candidate or duplicate study")
        folder = composition.create()
        fresh.save(ENROLLED,dict(published=root,plan=digest(binary(doc)),local=folder.name))
    _,_,folder,_ = enrollment()
    available = [s for s in business.STAGES if not (folder/(s+".ok")).exists()]
    require(available and available[0]==begin,"not the first pending stage")
    for s in available:
        require(not (folder/(s+".started")).exists(),"prior attempt pending or failed")
        print("stage",s,flush=True)
        result = subprocess.run([sys.executable,"-B","-u","-m",__spec__.name,"--worker",s])
        fresh.save(folder/(s+".exit"),dict(status=result.returncode))
        require(result.returncode==0,"retain first failure")
        fresh.save(folder/(s+".ok"),dict(manifest=digest((folder/(s+".complete")).read_bytes())))


def reconstruct():
    entered,doc,folder,packets = enrollment()
    complete = {}
    for stage in business.STAGES:
        require(fresh.read(folder/(stage+".exit"))=={"status":0}
                and fresh.read(folder/(stage+".started"))==dict(stage=stage,plan=entered["plan"])
                and fresh.read(folder/(stage+".ok"))==dict(manifest=digest((folder/(stage+".complete")).read_bytes())),
                "missing stage or changed result")
        complete[stage] = business.from_receipts(folder,packets,stage)
    require(len({item["case"] for item in complete["apply"]})==6,"non-independent cases")
    entries = sorted(digest(binary([inputs.VERSION,entered["plan"],n,list(map(digest,bodies)),
                 [complete[k][n] for k in business.STAGES]])) for n,bodies in enumerate(packets))
    require(len(entries)==len(set(entries))==6,"missing observations")
    public = dict(schema=inputs.VERSION+"/receipt",plan=entered["plan"],published=entered["published"],
                  positions=6,stages={k:digest(binary(v)) for k,v in complete.items()},observations=entries,
                  archive_sha256=digest(binary(complete)),synthetic_only=True,activation=False,
                  production=False,inference=False)
    return public,complete,doc,packets


def observe():
    from_file,protected,_,_ = reconstruct()
    if not ARCHIVE.exists():
        fresh.save(ARCHIVE,protected)
    require(binary(protected)==ARCHIVE.read_bytes(),"changed archive")
    print("commitments",guard.record(RECEIPT,from_file))


def eligible():
    head = guard.public_head()
    published = guard.committed(RECEIPT,head)
    record,protected,doc,packets = reconstruct()
    require(binary(record)==binary(published) and binary(protected)==ARCHIVE.read_bytes()
            and head==guard.public_head(),"unverified closure")
    return published,protected,doc,packets


if __name__=="__main__":
    os.umask(0o077)
    parser = ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--prepare",action="store_true")
    group.add_argument("--run",choices=business.STAGES)
    group.add_argument("--worker",choices=business.STAGES)
    group.add_argument("--observe",action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare()
    elif args.worker:
        worker(args.worker)
    elif args.run:
        run(args.run)
    else:
        observe()
