"""One-use public application pilot and exact receipt framework for the separate study."""
from argparse import ArgumentParser
import os
from random import Random
import subprocess
import sys

from .. import composition,fresh
from ..engine import require
from ..fresh import binary,digest,read,save
from . import data,guard,opening_inputs,opening_walk as walk

STAGES = walk.STAGES
REGISTRY = data.ROOT/"opening-public-v1.json"
OUTPUT = data.HERE/"opening_public.json"
PILOT = ("descending_b","early_a","later_b","unsafe","short","descending_a")
SEED = 548267
FILES = ("opening_inputs.py","opening_pair.py","opening_spec.py","opening_admit.py","opening_walk.py",
         "opening_practice.py","flag_guard.py","flag_admission.py","flag_walk.py","currency_intake.py",
         "hint_inputs.py","guard.py","data.py","EXPLICIT_OPENING.md")


def public():
    rng = Random(SEED)
    return [opening_inputs.render(rng,name) for name in PILOT]


def earlier(folder,stage,packets,stamp):
    token = dict(stage=stage,stamp=stamp,sources=digest(binary([digest(r) for r in packets])))
    require(binary(read(folder/(stage+".start")))==binary(token),"changed application or scope")
    exit_event = read(folder/(stage+".exit"))
    require(binary(exit_event)==binary(dict(status=0,log=digest((folder/(stage+".log")).read_bytes()))),
            "failed or altered application")
    receipts = [folder/(stage+"-"+str(n)+".json") for n in range(len(packets))]
    require(set(folder.glob(stage+"-*.json"))==set(receipts) and
            read(folder/(stage+".complete"))==[digest(p.read_bytes()) for p in receipts],
            "partial lifecycle")
    result = []
    for n,path in enumerate(receipts):
        item = read(path)
        require(binary(item)==binary(dict(index=n,source=digest(packets[n]),**token,result=item["result"])),
                "different position")
        result.append(item["result"])
    return result


def run_stage(folder,stage,packets,stamp,*,cancellations=()):
    require(stage in STAGES and len(set(map(digest,packets)))==len(packets),"wrong or repeated input")
    composition.check(folder)
    previous = {s:earlier(folder,s,packets,stamp) for s in STAGES[:STAGES.index(stage)]}
    token = dict(stage=stage,stamp=stamp,sources=digest(binary([digest(r) for r in packets])))
    save(folder/(stage+".start"),token)
    entries = []
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    with composition.application(folder,policy="observe") as client:
        from app import db
        from .. import last_reopen
        for n,raw in enumerate(packets):
            print("start",stage,n,flush=True)
            if stage=="apply":
                receipt = walk.apply(client,raw,cancel=n in cancellations)
            else:
                receipt = walk.reopen(client,raw,previous["apply"][n],stage)
            entries.append(save(folder/(stage+"-"+str(n)+".json"),
                                dict(**token,index=n,source=digest(raw),result=receipt)))
        if stage=="empty":
            for table in last_reopen.CLEARED:
                require(not db.q_raw(f"select 1 from {table} limit 1"),"residual financial evidence")
            for table in ("evidence_sources","import_source_operations"):
                require(not db.q_raw(f"select 1 from {table} where active limit 1"),"live grant")
            history = db.q_raw("select case_id,source_id,batch_id from import_source_operations")
            observed = [(r["case_id"],r["source_id"],str(r["batch_id"])) for r in history]
            commits = []
            for receipt in previous["apply"]:
                actual = receipt.get("original",receipt)
                if actual.get("source"):
                    r = actual["source"]
                    commits.append((r["case"],r["upload"],str(r["batch"])))
            require(sorted(commits)==sorted(observed),"lost operation or extra source")
    save(folder/(stage+".complete"),entries)


def execute(folder,stage,command):
    require(not any((folder/(stage+suffix)).exists() for suffix in (".start",".exit",".log",".complete")),
            "previous attempt")
    with (folder/(stage+".log")).open("xb") as output:
        job = subprocess.run([sys.executable,"-B","-u","-m",command,"--worker",stage],
                             stdout=output,stderr=subprocess.STDOUT)
    save(folder/(stage+".exit"),dict(status=job.returncode,log=digest((folder/(stage+".log")).read_bytes())))
    require(job.returncode==0,"preserve first failure")


def registration():
    return digest(binary(dict(code={n:digest((data.HERE/n).read_bytes()) for n in FILES},
                              source=[digest(text.encode()) for text,_ in public()])))


def bound():
    enrolled = read(REGISTRY)
    require(enrolled["stamp"]==registration(),"different pilot")
    folder = composition.RUNS/enrolled["application"]
    composition.check(folder)
    return folder,[s.encode() for s,_ in public()],enrolled["stamp"]


def check():
    folder,packets,stamp = bound()
    history = {k:earlier(folder,k,packets,stamp) for k in STAGES}
    posted = 0
    count = 0
    for n,(_,truth) in enumerate(public()):
        trial = history["apply"][n]
        expected = ("cancel" if n==len(PILOT)-1 else "stock" if truth["baseline"]
                    else "opening" if truth["asserted"] else "hold")
        actual = trial.get("original",trial)
        require(expected==trial["route"] and actual["adopted"] is (expected in ("stock","opening")),
                "unexpected public disposition")
        if actual["adopted"]:
            result = actual["result"]
            require(all(binary(truth[k])==binary(result[k]) for k in ("column","totals","physical"))
                    and history["cold"][n]==dict(stage="cold",readback=digest(binary(result)))
                    and history["retire"][n]==dict(stage="retire",withdrawn=True),"bad ledger or withdrawal")
            count += 1
            posted += len(result["physical"])
        else:
            require(all(history[k][n]==dict(stage=k,empty=True) for k in ("cold","retire")),
                    "unintended write")
        require(history["empty"][n]==dict(stage="empty",empty=True),"failed cold withdrawal")
    require(count==3 and len(packets)==6,"wrong public population")
    return dict(schema="ft25-opening-public/1",pilot=stamp,positions=len(packets),stock=1,additional=2,
                rows=posted,withdrawn=count,empty=len(packets),cancelled=1,holds=2,activation=False,
                synthetic_only=True,production=False,inference=False)


if __name__=="__main__":
    os.umask(0o077)
    parser = ArgumentParser()
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--worker",choices=STAGES)
    action.add_argument("--run",action="store_true")
    args = parser.parse_args()
    if args.worker:
        folder,packets,stamp = bound()
        require(not OUTPUT.exists(),"closed pilot")
        run_stage(folder,args.worker,packets,stamp,cancellations=(len(PILOT)-1,))
    else:
        if args.run:
            require(not REGISTRY.exists() and not OUTPUT.exists(),"duplicate public run")
            folder = composition.create()
            save(REGISTRY,dict(application=folder.name,stamp=registration()))
            for stage in STAGES:
                execute(folder,stage,__spec__.name)
            guard.record(OUTPUT,check())
        result = check()
        require(binary(result)==OUTPUT.read_bytes(),"changed pilot")
        print("RESULT",digest(binary(result)))
