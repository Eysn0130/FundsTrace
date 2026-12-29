"""Recover the genuine open issuer import failure, on a new application copy only."""
from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path
import os
import shutil
import subprocess
import sys

from .. import composition, fresh, intake, interruption
from ..engine import require
from . import data, readiness

STORE = "isolated-wjpe_cis"
DB = "e172a9191e8f60ac1f41b25a7971abdaf269a1681760818cef195c7c0c5f6145"
WAL = "d51ab1ec8d1a3240740d49ff3461fe0f6836ce531409e9ee5666b9d96e835c54"
LOG = "7ae6157838f384876e174757ee405d7d113bcf1a352f8201938688a6f2fe6dd1"
STAGES = ("reopen","remaining","withdraw","empty")
HERE = Path(__file__).resolve().parent


def original():
    source = composition.RUNS/STORE
    composition.check(source)
    inventory = interruption.inventory(source/"data")
    require((inventory["fund.duckdb"],inventory.get("fund.duckdb.wal"))==(DB,WAL)
            and fresh.digest((data.ROOT/"logs/triad-pilot1.log").read_bytes())==LOG, "changed first failure")
    return source,inventory


def copy():
    import duckdb
    source,inventory = original()
    folder = composition.create()
    print("application",folder.name,flush=True)
    questions = readiness.public()
    keys = tuple(questions)
    tag = keys[3]
    sample = questions[tag]
    require(sample.kind=="issuer", "wrong question")
    with duckdb.connect(str(source/"data/fund.duckdb"),read_only=True,config={"threads":1}) as con:
        ids = con.execute("""select i.case_id,i.import_id,cast(o.batch_id as varchar),i.sha256,
                   i.attempt,i.result_json,i.stage
                   from import_sessions i join import_source_operations o
                   on i.case_id=o.case_id and i.import_id=o.source_id and o.active
                   where i.case_id in (select case_id from import_sessions where stage='importing')
                   order by i.created_at""").fetchall()
        require(len(ids)==2 and len({i[0] for i in ids})==1 and [i[-1] for i in ids]==["done","importing"]
                and [i[3] for i in ids]==sample.identity()["digests"] and all(i[4]==1 and i[5] for i in ids),
                "unexpected original state")
        sources = [asdict(intake.Source(*v[:4])) for v in ids]
        facts = interruption.lodged(con,ids[0][0])
        require([facts[k]["rows"] for k in ("flows","flow_sources","import_records",
                "import_source_operations","evidence_sources")]==[3,3,3,2,2],"incomplete recovery basis")
        receipts = [fresh.digest(i[5].encode()) for i in ids]
    shutil.copytree(source/"data",folder/"data")
    require(interruption.inventory(folder/"data")==original()[1]==inventory,"not an exact copy")
    for k in keys[:3]:
        probe = fresh.read(source/f"probe-{k}.json")
        require(probe["sources"]==questions[k].identity(), "different probe")
        fresh.save(folder/f"probe-{k}.json",probe)
    fresh.save(folder/"recovery.json",dict(key=tag,registered=sources,facts=facts,receipts=receipts,
                                          basis=fresh.digest(fresh.binary(inventory))))
    return folder


def restore(client,folder):
    from app import analysis_snapshot,db
    from app.services import imports
    from . import local_library
    record = fresh.read(folder/"recovery.json")
    tag = record["key"]
    sample = readiness.public()[tag]
    sources = tuple(intake.Source(**item) for item in record["registered"])
    case = sources[0].case
    for source,mark in zip(sources,record["receipts"],strict=True):
        job = intake.checked(client.get(source.url))
        session = imports._source_session(case,source.upload)
        require(job["stage"]==session["stage"]=="done" and job["result"]["source_id"]==source.upload and
                str(job["result"]["batch_id"])==source.batch and session["attempt"]==1
                and fresh.digest(session["result_json"].encode())==mark,"import changed on reopen")
    with db.transaction() as con:
        require(interruption.lodged(con,case)==record["facts"],"monetary data changed on reopen")
    print("verified both original receipts and all three postings",flush=True)
    revision = analysis_snapshot.revision(case)
    result = dict(case=case,sources=sample.identity(),registered=record["registered"],ready=[],revision=revision)
    result["rules"] = dict(frozen=readiness.evaluate(sample.kind,sample.originals()))
    q = readiness.issue_ledger(case,sample,sources,revision,result["rules"])
    if q:
        with local_library.session(folder) as select:
            require(select(case).sequence==0, "unexpected previous grant")
            edition = local_library.publish(case,sample.kind)
            result.update(edition=local_library.verify(case,sample.kind,edition),
                          admission="open",packet=readiness.packet(q,sample))
            require(q.active(), "recovered question stale")
    else:
        result["admission"]="rule_present"
    fresh.save(folder/f"probe-{tag}.json",result)
    print("verified issuer",result["admission"],flush=True)


def remaining(client,folder):
    from ..inventory import Incomplete
    from app.services.decisions.evidence import Unavailable
    for key,sample in list(readiness.public().items())[4:]:
        require(sample.kind in ("issuer","window"),"cannot ask for a runtime")
        result = {}
        print("start","remaining",sample.kind,flush=True)
        try:
            with readiness.registered(folder,client,None,sample,result):
                pass
        except (Incomplete,Unavailable) as error:
            require("admission" not in result,"failed after admission")
            result.update(admission="unavailable",reason=str(error))
        fresh.save(folder/f"probe-{key}.json",result)
        print("done","remaining",sample.kind,result["admission"],flush=True)


def retire(client, folder, final):
    from app import db
    from .. import last_reopen
    from ..inventory import inventory,check_flows
    for key,sample in readiness.public().items():
        record = fresh.read(folder/f"probe-{key}.json")
        require(record["sources"]==sample.identity(),"changed sources")
        case = record["case"]
        if not final:
            sources = [intake.Source(**item) for item in record["registered"]]
            if sources:
                actual = inventory(case,sources)
                require(actual.originals==sample.originals(), "different books")
                check_flows(case,actual,sample.kind)
            for source in sources:
                require(source.withdraw(client,batch=str(int(source.batch)+1)).status_code==409,"stale batch")
                intake.checked(source.withdraw(client))
                require(source.withdraw(client).status_code==409,"second deletion")
        for table in last_reopen.CLEARED:
            require(not db.q_raw(f"select 1 from {table} where case_id=?",[case]),"financial effect")
        require(not db.q_raw("select 1 from import_source_operations where case_id=? and active",[case]),
                "active operation")
    require(len(db.q_raw("select 1 from import_source_operations"))==6,"missing source operation")


def run(folder,stage):
    composition.check(folder)
    require(folder.name!=STORE and stage in STAGES, "copy only")
    source = fresh.read(folder/"recovery.json")
    require(source["basis"]==fresh.digest(fresh.binary(original()[1])),"source inventory")
    if stage!="reopen":
        require(fresh.read(folder/(STAGES[STAGES.index(stage)-1]+".ok")) is True, "previous stage")
    with composition.application(folder,policy="observe") as client:
        if stage=="reopen":
            restore(client,folder)
        elif stage=="remaining":
            remaining(client,folder)
        else:
            retire(client,folder,stage=="empty")
    original()
    fresh.save(folder/(stage+".ok"),True)
    print("done",stage,"copy",flush=True)


def report(folder):
    composition.check(folder)
    original()
    require(all(fresh.read(folder/(s+".ok")) is True for s in STAGES),"missing checks")
    probes = []
    for key,sample in readiness.public().items():
        r = fresh.read(folder/f"probe-{key}.json")
        packet = r.get("packet",{})
        probes.append(dict(sources=sample.identity(),admission=r["admission"],reason=r.get("reason"),
                           rules=r["rules"],size=packet.get("request_bytes"),digest=packet.get("request_sha256"),
                           approach=packet.get("presentation"),library=r.get("edition")))
    payload = dict(seed="public-development-probe",private_db=DB,private_wal=WAL,log=LOG,
                   initial=dict(failure="import_commit_timeout",deadline_s=240,attempts=[1,1],
                                statuses=["done","importing"],flows=3,receipts=2),
                   copied=True,verified=["same_attempt","same_receipt","same_monetary_rows","same_sources",
                                        "stale_withdrawal","withdrawal","repeat_withdrawal","cold_empty"],
                   positions=probes,registered_sources=6,inference=False,credits=0)
    raw = fresh.binary(payload)
    with (HERE/"registration.json").open("xb") as output:
        output.write(raw)
    print("open diagnostic",fresh.digest(raw),flush=True)


def main():
    os.umask(0o077)
    p = ArgumentParser()
    arg = p.add_mutually_exclusive_group(required=True)
    arg.add_argument("--copy",action="store_true")
    arg.add_argument("--worker",nargs=2)
    arg.add_argument("--continue-copy",nargs=2)
    args = p.parse_args()
    if args.worker:
        return run(composition.RUNS/args.worker[0],args.worker[1])
    if args.copy:
        folder,start = copy(),0
    else:
        folder = composition.RUNS/args.continue_copy[0]
        start = STAGES.index(args.continue_copy[1])
        composition.check(folder)
    for stage in STAGES[start:]:
        require(not (folder/(stage+".ok")).exists(),"preserve completed stage")
        subprocess.run([sys.executable,"-B","-u","-m",__spec__.name,"--worker",folder.name,stage],check=True)
    report(folder)


if __name__=="__main__":
    main()
