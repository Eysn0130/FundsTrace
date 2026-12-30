"""Scope-limited native continuation. No prior question is ever sent again."""
import json
import os
import sys

from .. import compare, composition, fresh, intake
from ..engine import require
from ..fresh import binary, digest
from . import project_run as project, projection, readiness

# This digest is a public commitment, never a source of question material.
ORIGINAL = "9264d50cf5bdcbd7b341d51fbd0d565c98a6bc7e0603be6604df397c8e3da32f"


def retire_restored(folder, client, cohort, empty):
    """Perform product cleanup on the separately restored snapshot, including the interrupted case."""
    from app import analysis_snapshot, db
    from .. import last_reopen, ordinary
    from ..inventory import inventory, check_flows
    require(digest(binary(cohort)) == ORIGINAL and not (projection.OUTPUT/"complete.json").exists(),
            "not the enrolled interruption")
    samples = readiness.samples(cohort["questions"])
    compare.authorization()
    seen, retired = set(), {}
    for n,key in enumerate(cohort["order"][:3]):
        sample = samples[key]
        item = project.load(key+"-bound.json")
        case = item["case"]
        require(item["sources"] == sample.identity() and item["admission"] == "open" and case not in seen,
                "invalid case binding")
        seen.add(case)
        if n < 2:
            require(binary(project.load(key+"-case.json")) == binary(item), "different complete record")
        else:
            require(not (projection.OUTPUT/(key+"-case.json")).exists() and
                    not (projection.OUTPUT/(key+"-two.json")).exists(), "changed failure")
        sources = tuple(intake.Source(**entry) for entry in item["registered"])
        require(len(sources) == (0 if sample.kind == "direction" else len(sample.bodies))
                and all(s.case == case for s in sources), "incomplete source inventory")
        if sample.kind == "direction":
            project.preview(case,item,sample)
        if not empty:
            require(analysis_snapshot.revision(case) == item["revision"] and ordinary.active_sources(case) == sources,
                    "changed cold application")
            if sources:
                before = inventory(case,sources)
                require(before.originals == sample.originals(), "changed originals on restart")
                check_flows(case,before,sample.kind)
            require(all(not db.q_raw(f"select 1 from {table} where case_id=?",[case])
                        for table in ("mirror_decisions","mirror_pairs","trace_requests","tracked_flows",
                                      "trace_pending","trace_judgments")), "unexpected registered effect")
        publication = project.library_end(folder,item,sample.kind,empty=empty)
        require(publication is True, "lost knowledge retirement")
        if not empty:
            for source in sources:
                require(source.withdraw(client,batch=str(int(source.batch)+1)).status_code == 409,
                        "stale withdrawal accepted")
                intake.checked(source.withdraw(client))
                require(source.withdraw(client).status_code == 409,"duplicate accepted")
        require(not ordinary.active_sources(case),"still active")
        require(all(not db.q_raw(f"select 1 from {table} where case_id=?",[case])
                    for table in last_reopen.CLEARED), "unrequested effect")
        rows = db.q_raw("select source_id,batch_id from import_source_operations where case_id=?",[case])
        require(sorted((r["source_id"],str(r["batch_id"])) for r in rows) ==
                sorted((s.upload,s.batch) for s in sources), "wrong source history")
        graph = intake.checked(client.get("/api/graph",params=dict(case_id=case)))
        require(not graph["tracked_ids"] and not graph["trace_pending"], "visible trace after withdrawal")
        retired[key] = dict(empty=True, retired=len(sources), reopened=empty, publication=publication,
                            preview=sample.kind == "direction")
    require(len(retired) == 3 and all(not db.q_raw(f"select 1 from {t} limit 1") for t in last_reopen.CLEARED)
            and all(not db.q_raw(f"select 1 from {t} where active limit 1")
                    for t in ("import_source_operations","evidence_sources")), "unaccounted active case")
    compare.authorization()
    project.record("restored-empty.json" if empty else "restored-withdraw.json", retired)


def fresh_measurement(client, folder, cohort, samples):
    """Use the enrolled native call chain and the same pre-host tokenizer observer."""
    from clock_v1 import replace
    from . import delivery, subject_tap
    process = delivery.process

    def observe(runtime, provider, port, route):
        if route == subject_tap.TOKEN and provider.host.running is None:
            return subject_tap.preliminary(delivery,runtime,delivery.models.RECHECK,port)
        return process(runtime,provider,port,route)

    with replace(delivery, "process", observe):
        project.measure_batch(folder,client,"registered",cohort,samples)


def run(stage, scope, expected):
    projection.boundary()
    require(scope in ("restore","remaining") and stage in ("measure","withdraw","empty")
            and (stage != "measure" or scope == "remaining"), "measurement in a stopped store")
    raw = (projection.ROOT/"questions.json").read_bytes()
    cohort = json.loads(raw)
    require(digest(raw) == expected and binary(cohort) == raw and cohort["kind"] == "controls" and cohort["mode"] == "registered",
            "unregistered study")
    if scope == "restore":
        require(digest(raw) == ORIGINAL, "different restoration")
    else:
        require(len(cohort["order"]) == len(cohort["questions"]) == 1
                and cohort["order"] == list(cohort["questions"]) and digest(raw) != ORIGINAL,
                "not an isolated remaining question")
    samples = readiness.samples(cohort["questions"])
    if stage == "measure":
        require(not list(projection.OUTPUT.iterdir()) and not list(composition.RUNS.iterdir()),
                "nonempty measurement target")
        folder = composition.create()
        project.record("application.json",dict(application=folder.name,source=digest(raw),mode="registered"))
    else:
        info = project.load("application.json")
        require(info["mode"] == "registered" and info["source"] == digest(raw), "different registration")
        folder = composition.RUNS/info["application"]
        composition.check(folder)
    with composition.application(folder,policy="observe") as client:
        if scope == "restore":
            retire_restored(folder,client,cohort,empty=stage == "empty")
        elif stage == "measure":
            fresh_measurement(client,folder,cohort,samples)
        else:
            project.retire(folder,client,samples,empty=stage == "empty")


if __name__ == "__main__":
    os.umask(0o077)
    run(*sys.argv[1:])
