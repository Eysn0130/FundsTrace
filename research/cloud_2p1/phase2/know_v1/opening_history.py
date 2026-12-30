"""Unscored custody and independent literal checks after the v1 publisher stopped.

Never reads a reference, writes to the application or installs code in a registered module.
"""
from argparse import ArgumentParser
from collections import Counter
import os
import sys

from .. import fresh,intake
from ..engine import require
from ..fresh import binary,digest
from . import data,guard,opening_audit as checker,opening_practice as runner,opening_trial as trial

PLAN_REVISION = "df0516b9877dcee17f0e53aeae8db27c18caaa48"
FAILURE_REVISION = "d7b2fb673b54d5aa9fc01a1d96f081abdbdd7d06"
ORIGINAL_HISTORY = "81a761e370422cd1446558e9ecaa9aec3d6cf2ed86533cd969ff937793c7dc60"
BINDING = data.HERE/"opening_ungraded.json"
REPORT = data.HERE/"opening_literal.json"
FLAGS = dict(synthetic_only=True,activation=False,production=False,inference=False,
             reference_opened=False,score=None,verified_correct=None,incorrect_adoptions=None,
             original_complete=False,model_write_credit=0)


def inventory(packets,records,size):
    """Validate a whole stage matrix without labels or external expectations about answers."""
    require(type(size) is int and type(packets) is list and len(set(packets))==len(packets)==size>0
            and set(records)==set(runner.STAGES)
            and all(type(v) is list and len(v)==size for v in records.values()),"incomplete matrix")
    cases,uploads = set(),set()
    for raw,event in zip(packets,records["apply"],strict=True):
        require(type(raw) is bytes and event["route"] in ("opening","stock","hold"),"wrong population")
        first = event.get("original",event)
        case = intake.case_id(first["case"])
        require(case not in cases and first["adopted"] is (event["route"]!="hold"),"repeated case or vote")
        cases.add(case)
        if first["adopted"]:
            source = intake.Source(**first["source"])
            require(source.case==case and source.digest==digest(raw) and source.upload not in uploads,
                    "repeated or unbound source")
            uploads.add(source.upload)
    for n,raw in enumerate(packets):
        case,upload = checker.check(raw,*(records[s][n] for s in runner.STAGES))
        require(case in cases and (upload is None or upload in uploads),"unlinked application")
    return digest(binary(records))


def history(folder,packets,stamp):
    """Authenticate worker logs, starts, exits, ordinal receipt digests and exact packet bytes."""
    rows = {s:runner.earlier(folder,s,packets,stamp) for s in runner.STAGES}
    extras = [[digest((folder/(s+ext)).read_bytes()) for ext in (".start",".complete",".exit")]
              for s in runner.STAGES]
    return dict(stages={s:digest(binary(items)) for s,items in rows.items()},
                history=digest(binary(extras)),archive=digest(binary(rows))),rows


def binding():
    state,plan,folder,packets = trial.bound()
    require(state["revision"]==PLAN_REVISION and
            fresh.git("merge-base",FAILURE_REVISION,"HEAD")==FAILURE_REVISION,"different enrollment")
    require("census" in trial.rebuild.__code__.co_names and not hasattr(checker,"census")
            and not any(p.exists() for p in (trial.ARCHIVE,trial.COMMITMENTS,checker.SCORE)),
            "lost original interruption")
    receipt,rows = history(folder,packets,state["plan"])
    require(receipt["archive"]==ORIGINAL_HISTORY and len(packets)==plan["positions"]==20,
            "different retained attempt")
    for event in rows["empty"]:
        checker.same(event,dict(stage="empty",empty=True))
    return dict(schema="ft25-opening-ungraded/1",original_observation="missing_census",
                plan=state["plan"],revision=state["revision"],interruption=FAILURE_REVISION,
                positions=20,receipts=sum(map(len,rows.values())),**receipt,**FLAGS),packets,rows


def literal(revision,meta,packets,rows):
    checker.same(meta,guard.committed(BINDING,revision))
    require(inventory(packets,rows,meta["positions"])==meta["archive"],"different matrix")
    groups,units = Counter(),Counter()
    for event in rows["apply"]:
        groups[event["route"]] += 1
        first = event.get("original",event)
        if not first["adopted"]:
            continue
        for _,unit,amount,_,inbound in first["result"]["physical"]:
            units[unit] += int(amount.replace(".",""))
            groups["movements"] += 1
            groups["credit_rows" if inbound else "debit_rows"] += 1
        groups["withdrawals"] += 1
    money = {k:str(v//100)+"."+str(v%100).zfill(2) for k,v in units.items()}
    return dict(schema="ft25-opening-literal/1",binding=digest(binary(meta)),counts=groups,
                positions=len(packets),gross_by_currency=money,empty=len(rows["empty"]),**FLAGS)


def main():
    os.umask(0o077)
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--bind",action="store_true")
    modes.add_argument("--report",action="store_true")
    args = parser.parse_args()
    head = guard.public_head()
    meta,packets,rows = binding()
    if args.bind:
        require(head==guard.public_head(),"unpublished boundary")
        print("RESULT",guard.record(BINDING,meta))
        return
    report = literal(head,meta,packets,rows)
    require(head==guard.public_head(),"changed branch")
    if args.report:
        guard.record(REPORT,report)
    else:
        checker.same(report,guard.committed(REPORT,head))
    print("RESULT",digest(binary(report)))


if __name__=="__main__":
    main()
