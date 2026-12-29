"""Opt-in posting proof over the actual unmodified CSV in a dedicated disposable application.

A second application experiment uses the complete original, no judge or answer input. The
older Rust dialect, baseline policy and scoring modules are never rebound in this process.
"""
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json

from app import analysis_snapshot, db
from app.services import imports, import_column_decision as decisions
from app.services.decisions import import_agreement, import_queue as queue

from ... import mapping
from .. import columns, composition, fresh
from ..engine import require
from ..inventory import Incomplete, ensure
from . import challenge

POLICY = "raw_movement_conservation_v1"
PENDING = ContextVar("native_posting_permit",default=None)


def digest(doc):
    return sha256(columns._canonical(doc).encode()).hexdigest()


def source(case, upload):
    session = imports._session(case,upload)
    ensure(session["mode"]=="B" and session["suffix"]==".csv" and session["size_bytes"]<=65536,
           "unsupported input")
    with imports._source(session,snapshot=True) as stream:
        body = stream.read()
    ensure(len(body)==session["size_bytes"] and fresh.digest(body)==session["sha256"],"source changed")
    return fresh.Sample("direction",(body,))


def movements(case, upload):
    sample = source(case,upload)
    report = challenge.inspect(sample)
    ensure(report["conclusion"]["claim"]=="direction","unresolved column")
    rows = challenge.book(sample.bodies[0],challenge.IMPORT)
    ledgers = defaultdict(list)
    for n,row in enumerate(rows,2):
        ledgers[row[4],row[5]].append(n)
    partitions = []
    for (owner,code),positions in ledgers.items():
        # The application's independent linked-row proof must agree in every book.
        proof = mapping.proof([tuple(rows[i-2]) for i in positions])
        ensure(isinstance(proof,dict) and proof["rows"]==len(positions) and
               proof["credits"]>0 and proof["debits"]>0, "book not proved")
        partitions.append(dict(physical=positions,currency=code,book=fresh.digest(owner.encode()),
                               linked=proof["linked_rows"]))
    return rows, dict(source=sample.identity()["digests"][0], totals=report["evidence"]["totals"],
                      evidence_sha256=fresh.digest(fresh.binary(report)),partitions=partitions)


def prove(case, upload, scope, region):
    ensure(region and not region.outside and dict(region.decided)==mapping.ROLES and
           set(region.headings)==set(region.cells)==set(range(1,8)), "mixed table")
    session = imports._session(case,upload)
    request = json.loads(session["request_json"] or "{}")
    ensure(not decisions.frozen(request) and not request.get("_table_overrides")
           and not decisions.frozen_readings(request), "prior decision")
    ensure(not queue._direction_refusal(region,3,require_pair=True) and
           not import_agreement.withdrawn(queue._header_digest(region.headings),"direction",3),
           "shape or withdrawn prior")
    rows, proof = movements(case,upload)
    physical = [list(r) for r in zip(*(region.cells[i] for i in range(1,8)),strict=True)]
    ensure(region.rows==tuple(range(2,len(rows)+2)) and region.rows[-1]==scope["region_last_row"]
           and challenge.IMPORT.split(",")==[region.headings[n] for n in range(1,8)]
           and rows==physical and scope["source_sha256"]==proof["source"],"lost physical row")
    return dict(kind=queue.BALANCE_PROOF,version=POLICY,source_sha256=proof["source"],rows=len(rows),
                steps=len(rows)-len(proof["partitions"]),breaks=0,amounts=len(set(region.cells[2])),
                order="per_ledger",rivals=0,columns=dict(amount=2,direction=3,balance=4,balance_before=7),
                fields=sorted(set(scope["region_fields"]) & set(queue.RULE_FIELDS)),evidence=proof)


def offer(case, view):
    composition.controlled()
    upload = view["import_id"]
    with db._lock:
        try:
            revision = analysis_snapshot.revision(case)
            ensure(int(view["case_id"])==case and view.get("ready_evidence") and
                   not view["mapping"].get("direction") and view.get("automatic") is True, "not open")
            layout = queue._layout(case,upload,view)
            ensure(layout and len(layout[3])==len(layout[4])==len(layout[6])==1, "incomplete layout")
            session,manifest,version,members,_,_,cells = layout
            (member,header),fields,*_ = cells[0]
            last = queue._region_ends(manifest,view["table_summary"]).get((member,header))
            ensure(member==members[0] and header==1 and "direction" in fields and last, "no direction question")
            candidate = columns.Offer(case,upload,revision,version,session["sha256"],digest(view),member,last,
                                      tuple(sorted(fields)),"")
            params = candidate.scope()
            region = queue._whole_region(case,upload,params)
            ensure(region and not queue.balance_rule(region,fields,imports._table_profile(session))[0],
                   "original already settled")
            proof = prove(case,upload,params,region)
            ensure(analysis_snapshot.revision(case)==revision and queue._live(case,upload,version)
                   and queue._whole_region(case,upload,params)==region, "stale read")
            from dataclasses import replace
            return replace(candidate,proof=columns._canonical(proof))
        except Incomplete:
            return None


@contextmanager
def install():
    composition.controlled()
    standard = queue.balance_rule

    def eligible(region, fields, profile):
        answer = standard(region,fields,profile)
        permit = PENDING.get()
        if answer[0] or permit is None or "direction" not in fields:
            return answer
        proof = prove(permit.case,permit.upload,permit.scope(),region)
        ensure(columns._canonical(proof)==permit.proof,"stale column")
        return {"direction":3},proof

    queue.balance_rule = eligible
    try:
        yield
    finally:
        queue.balance_rule = standard


def read(case,upload):
    composition.controlled()
    session = imports._session(case,upload)
    request = json.loads(session["request_json"])
    entry, = decisions.frozen(request)
    decision = entry["decision"]
    proof = decision["proof"]
    rows,evidence = movements(case,upload)
    ensure(entry["decided_by"]=="rule" and entry["basis"]==decisions.RULE and not entry["model_suggested"]
           and entry["column"]==3 and entry["field"]=="direction" and decision["admission"]=="auto"
           and decision["first"]==[] and decision["review"] is None and proof["version"]==POLICY
           and proof["rows"]==len(rows) and proof["evidence"]==evidence and
           session["sha256"]==decision["scope"]["source_sha256"]==proof["source_sha256"],
           "changed physical decision")
    return proof


def adopt(case,view,permit):
    composition.controlled()
    with db.transaction():
        ensure(isinstance(permit,columns.Offer) and permit.case==case and permit.view==digest(view)
               and permit.upload==view["import_id"] and permit.analysis==analysis_snapshot.revision(case)
               and permit==offer(case,view), "stale posting")
        token = PENDING.set(permit)
        try:
            prefix = f"{permit.revision[:12]}:0:1"
            params = permit.scope()
            region = queue._whole_region(case,permit.upload,params)
            session = imports._session(case,permit.upload)
            taken = queue._balance_ruled(case,permit.upload,permit.revision,prefix,params,region.headings,
                                          imports._table_profile(session),region=region)
            require(taken=={"direction":3},"nonauthoritative selection")
            ready = queue._admit_rules(case,permit.upload,view,permit.revision,[prefix+":direction"])
        finally:
            PENDING.reset(token)
        proof = read(case,permit.upload)
        require(columns._canonical(proof)==permit.proof and ready["table_summary"]["accepted"]==proof["rows"],
                "incomplete application")
        request = json.loads(imports._session(case,permit.upload)["request_json"])
        ready["automatic"] = view.get("automatic") is True and not queue._waits(view,ready,request)
        require(ready["automatic"] and ready["mapping"]["direction"]==challenge.IMPORT.split(",")[2],
                "manual decision")
        return ready
