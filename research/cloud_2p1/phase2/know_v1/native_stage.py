"""Digest receipts only for the separate continuation, with no access to scoring material."""
from argparse import ArgumentParser
import sys

from .. import fresh
from ..engine import require
from ..fresh import binary, digest, read
from . import data, guard, native_recovery as recovery, native_stop as stop

REVISION = "6308429c3ed22d7fdeb391f3c2d7f780043c4769"
PLAN = "268d93358c1c9e2c8179c4ad04f599f7df2dbeabd77afbe42f31ae6e27fbb229"


def receipt(slot):
    enrollment,targets,questions = recovery.locked()
    require(slot in recovery.SLOTS and enrollment["revision"] == REVISION and enrollment["plan"] == PLAN,
            "unrecognized recovery")
    history = []
    for name in recovery.SLOTS[:recovery.SLOTS.index(slot)+1]:
        folder = targets[name]
        stages = recovery.completed(folder,name,questions[name])
        entries = [read(stop.ROOT/(name+"-"+stage+".exit")) for stage in recovery.stages(name)]
        require(len(entries) == len(stages) and all(e["after"] == n["before"]
                for e,n in zip(entries,entries[1:])), "broken lifecycle")
        history.append(dict(slot=name, receipts=stages, first=entries[0]["before"],
                            last=entries[-1]["after"], stages=len(stages)))
    summary = recovery.restored(targets["restore"],questions["restore"])
    require(summary["restored"] == summary["publications"] == summary["empty"] == 3,
            "incomplete copy audit")
    require(history[0]["first"] == stop.snapshot()["inventory_sha256"], "wrong initial store")
    return dict(schema="ft25-native-stage/1", revision=REVISION, recovery_plan=PLAN,
                incident=recovery.prefix.PIN, positions=6, original_complete=False,
                original_measure_exit=1, interrupted_pairs=1, restored=summary,
                residual_completed=len(history)-1, chain=history, key_access=False,
                activation=False, production=False, synthetic_only=True, model_write_credit=0)


def path(slot):
    require(slot in recovery.SLOTS, "unknown checkpoint")
    return data.HERE/("native_stage_"+slot+".json")


def verify(value):
    for i,row in enumerate(value["chain"]):
        prior = guard.committed(path(row["slot"]))
        require(binary(prior) == binary(dict(value,chain=value["chain"][:i+1],residual_completed=i)),
                "published lifecycle changed")


if __name__ == "__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    parser.add_argument("through", choices=recovery.SLOTS)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    head = guard.public_head()
    record = receipt(args.through)
    if args.record:
        partial = record["chain"][:-1]
        if partial:
            verify(dict(record,chain=partial,residual_completed=len(partial)-1))
        require(guard.public_head() == head, "publication changed")
        guard.record(path(args.through),record)
    else:
        verify(record)
    require(binary(record) == path(args.through).read_bytes(), "different checkpoint")
    print("RESULT",args.through,digest(binary(record)))
