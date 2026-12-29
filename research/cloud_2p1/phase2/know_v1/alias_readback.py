"""Read the independent public FT25 alias receipt against both immutable producers."""
from argparse import ArgumentParser
from copy import deepcopy
import json
from pathlib import Path

from ..engine import require
from ..fresh import binary,digest
from . import attempt_crosswalk as join, attempt_spec, data, guard, pinned_cut as cut, semantic as v1

PEER = "593ed2b1009d2ccc1ba02519c80175523cc5c8f3"
BLOB = "3d2b1ee112819daf3bd0ebd3fc0de69b3589d37b"
RAW = "5c68895fa797bc659a4736a881c5fe27b2963646e99015ba681c9fbadf926b83"
RULES = "3fb191d582963db176d321632a72c52b96eb6954"
ORIGINAL = "5e340615b0d8a7862d142f1cab2000f64ae70d12"
OUTPUT = data.HERE / "alias_readback.json"


def partial(raw,ab):
    # Revalidate the original cutoff, Linux receipt and exact measurement history.
    require(binary(cut.reconcile(raw,ab)) == cut.OUTPUT.read_bytes(), "different pinned stream")
    pin = json.loads(raw)
    event = pin["cases"]["window"]
    bound = event["cutoff"]
    arm = event["two"]
    review = arm["review"]
    posts = [x for x in arm["posts"] if x["path"] == cut.delivery.CHAT]
    require(event["adoptions"] == 0 and event["score"] is None and "terminal" not in review,
            "different outcome")
    return dict(archive=digest(raw), revision=cut.PUBLIC, order="ab", kind="window", arm="two",
                request_sha256=event["request_sha256"], tool_chain_sha256=digest(binary(join.chain(arm))),
                forwarded=review["forwarded_tool_reads"], last_request_sha256=posts[-1]["sha256"],
                prefix_sha256=bound["prefix_sha256"], limit_bytes=bound["limit_bytes"],
                observed_bytes=bound["observed_bytes"], terminator_observed=bool(posts[-1]["response"].get("done")),
                terminal_match=review["terminal_match"], remaining_s=bound["remaining_s"],
                stage=review["stage"], reason=review["review_reason"], frozen_observer=pin["frozen_observer"],
                eligible_for_speedup=pin["eligible_for_speedup"], business=None, verified=None,
                recorded_adoptions=event["adoptions"], measured_financial_write=None, score=event["score"])


def expected(archives,pin):
    controls = attempt_spec.run(archives)
    require(binary(controls) == attempt_spec.OUTPUT.read_bytes(), "different independent controls")
    unmatched = partial(pin,archives[1])
    rows = controls["observations"]
    require(all(x["archive"] != unmatched["archive"] for x in rows)
            and [x["name"] for x in rows if x["request_sha256"] == unmatched["request_sha256"]]
            == ["reference_ab","reference_ba"], "lost same-input comparison")
    fields = ("schema","business_revision","business_source","runtime_revisions","runtime_source",
              "golden","observations",*v1.FLAGS)
    return dict(**join.project(controls, fields),semantic_schema=v1.SCHEMA, operator=v1.ix.OPERATOR,
                evidence_revision=v1.EVIDENCE, contract=digest((data.HERE/"SEMANTICS.md").read_bytes()),
                reference_revision=join.OBSERVED, transport=cut.timing.PIN, clarification=RULES,
                rules=digest((data.HERE/"COMPATIBILITY.md").read_bytes()),independent_revision=ORIGINAL,
                independent_sha256=digest(binary(controls)),executable=cut.peer_reference.peer_package.ADVERTISED,
                unmatched=unmatched)


def check(candidate,reference):
    require(binary(candidate) == binary(reference), "changed public observation")


def refusals(reference):
    total = 0

    def reject(mutate):
        nonlocal total
        changed = deepcopy(reference)
        mutate(changed)
        try:
            check(changed,reference)
        except ValueError:
            total += 1
            return
        raise AssertionError("missed producer drift")

    for key in reference:
        reject(lambda x:x.pop(key))
    for i,row in enumerate(reference["observations"]):
        for key in row:
            reject(lambda x:x["observations"][i].pop(key))
        for side in ("runtime","business"):
            for key in row[side]:
                reject(lambda x:x["observations"][i][side].pop(key))
            reject(lambda x:x["observations"][i][side].update(verified=side=="business"))
    for key in reference["unmatched"]:
        reject(lambda x:x["unmatched"].pop(key))
    reject(lambda x:x["observations"].reverse())
    reject(lambda x:x["observations"].__setitem__(2,x["observations"][0]))
    reject(lambda x:x["observations"].append(x["unmatched"]))
    reject(lambda x:x["unmatched"].update(archive=x["observations"][0]["archive"]))
    reject(lambda x:x["unmatched"].update(verified=False))
    reject(lambda x:x["unmatched"].update(measured_financial_write=False))
    return total


def compare(raw,*sources):
    cut.peer_registered.digest_ok(raw,BLOB,RAW)
    reference = expected(sources[:-1],sources[-1])
    check(json.loads(raw),reference)
    rows = reference["observations"]
    return dict(schema=join.PROFILE+"/readback",peer=PEER,sha256=digest(raw),
                business=ORIGINAL,independent=reference["independent_sha256"],
                compared=digest(binary(reference)),joins=len(rows),ordered_tools=sum(x["tools"] for x in rows),
                aliases=len({x[side]["correlation_id"] for x in rows for side in join.PARTIES}),
                runtime_unknown=sum(x["runtime"]["verified"] is None for x in rows),
                business_unverified=sum(x["business"]["verified"] is False for x in rows),
                proof_failed=sum(x["proof"] is False for x in rows),
                measured_financial_writes=sum(x["measured_financial_write"] is not None for x in rows),
                unmatched=1,partial_terminal=False,adoption_credit=0,denials=refusals(reference),
                build_equivalence_is_invocation=False,model_calls=0,**v1.FLAGS)


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("files",nargs=7,type=Path)
    cli.add_argument("--record",action="store_true")
    args = cli.parse_args()
    result = compare(*(p.read_bytes() for p in args.files))
    if args.record:
        guard.record(OUTPUT,result)
    if OUTPUT.exists():
        require(binary(result) == OUTPUT.read_bytes(), "different readback")
    print("verified",digest(binary(result)),result["denials"])
