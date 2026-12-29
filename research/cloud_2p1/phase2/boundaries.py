"""Recheck public extra development controls separately from all scored cases."""
import argparse
import json

from . import clearance_spec as clearance, composition, fresh, last_reopen, rival_spec, settlement
from .engine import require
from .freeze import HERE

PUBLIC = HERE/"boundaries.json"


def verify(content):
    windows = content["single_debits"]
    require(set(windows)==set(clearance.TRUTH)==set(clearance.CASES), "lost boundary")
    for key, (kind, gross, low, high) in clearance.TRUTH.items():
        sample = clearance.carrier(*clearance.CASES[key])
        entry = windows[key]
        settlement.check(sample,entry)
        actual = entry["answer"]
        target, = actual["targets"]
        require(entry["receipt"]["sources"] == sample.identity()["digests"]
                and actual["kind"]==kind and target["id"]==sample.ids[-1]
                and actual["joint"]==target["bounds"]==[low,high]
                and target["amount"]==gross, "mismatched principal")
    n = len(windows)
    require(content["last_reopen"]==dict(module="routes",positions=n,cases=n,withdrawn=n,
            inactive_grants=True,empty_graphs=n,empty_tables=list(last_reopen.CLEARED)), "withdrawal closure")
    _, books, _, _ = rival_spec.inputs()
    require(content["books"]==[o.digest for o in books.originals()], "different development books")
    expected = ["verified 5 observations 0 folds", "verified 6 observations 0 folds",
                "verified 5 observations 1 folds", "verified 6 observations 0 folds",
                "verified 6 observations 0 folds", "verified 5 observations 1 folds",
                "cold empty", "empty empty"]
    require(content["growth"] == expected, "changed ledger outcome")


def collect(name, logname):
    folder = composition.RUNS / name
    composition.check(folder)
    require(clearance.verify(folder)==fresh.read(folder / "verified.json"), "different cold read")
    windows = {}
    for label in clearance.CASES:
        stored = fresh.read(folder / f"revoked-{label}.json")
        receipt = stored["audit"]
        windows[label] = dict(answer=stored["answer"],receipt=receipt,checks=[*receipt["checks"],settlement.LAST])
    log = fresh.PRIVATE/"logs"/logname
    require(log.resolve()==log and log.parent==fresh.PRIVATE/"logs" and log.suffix==".log", "local log")
    lines = log.read_text().splitlines()
    require(lines[-1]=="empty empty" and not any("Traceback" in l for l in lines), "incomplete growth check")
    growth = [line for line in lines if line.startswith(("verified ","cold ","empty "))]
    _,books,_,_ = rival_spec.inputs()
    return dict(single_debits=windows,last_reopen=last_reopen.saved(folder),
                books=[o.digest for o in books.originals()],growth=growth)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--collect",nargs=2,metavar=("SINGLE_DEBITS","GROWTH_LOG"))
    args = parser.parse_args()
    if args.collect:
        result = collect(*args.collect)
        verify(result)
        if not PUBLIC.exists():
            with PUBLIC.open("xb") as target:
                target.write(fresh.binary(result))
        require(PUBLIC.read_bytes()==fresh.binary(result),"different published boundary")
    raw = PUBLIC.read_bytes()
    data = json.loads(raw)
    require(fresh.binary(data)==raw,"changed encoding")
    verify(data)
    print("four single-debit lifecycles and conflicting credit verified",fresh.digest(raw))


if __name__ == "__main__":
    main()
