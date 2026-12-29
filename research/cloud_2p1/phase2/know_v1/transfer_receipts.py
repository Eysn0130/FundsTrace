"""Profile for complete, identifier-free observations of a prospective synthetic run."""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
import json
import re

from .. import fresh
from ..engine import require
from ..fresh import binary, digest
from . import acceptance, data, guard, proposal, validation_summary

PROFILE = "ft2-transfer-digests/1"
ARCHIVE = data.ROOT / "transfer-digests-v1.json"
CHECKS = data.HERE / "transfer_checks.json"
EXTRA = ("transfer_receipts.py", "transfer_score.py", "TRANSFER.md", CHECKS.name,
         "validation_summary.py", "validation_summary.json", "REVIEW.md")
STAGES = ("apply", "cold", "revoked", "empty")


def binding(original, reviewed, summary):
    require(digest(original) == reviewed == summary["record_sha256"]
            and summary["schema"] == "ft2-public-validation/1"
            and summary["synthetic_only"] is True and summary["activation"] is False
            and summary["production"] is False and summary["positions"] == 24,
            "different source validation")
    return reviewed


def build(names):
    private = validation_summary.PRIVATE_NAME
    require(names.count(private) == 1, "wrong scope")
    analysis = guard.build(tuple(name for name in names if name != private) + EXTRA)
    approved = guard.committed(data.HERE / "proposal.json")["receipts"]["operator"]
    require(guard.name(validation_summary.PROOF).endswith("/" + private), "wrong validation path")
    analysis["implementation"][private] = binding(
        validation_summary.PROOF.read_bytes(), approved[private], guard.committed(validation_summary.OUTPUT))
    require(approved.items() <= analysis["implementation"].items(), "changed implementation")
    return dict(**analysis, publication=PROFILE)


def sha(value, length=64):
    return type(value) is str and re.fullmatch("[0-9a-f]{" + str(length) + "}", value) is not None


def stages(folder):
    return {s:digest(binary(fresh.read(folder/(s+".complete")))) for s in STAGES}


def commitments(record, *, rehearsal=False):
    """The control path is restricted to public validation and has a different schema."""
    split = "validation" if rehearsal else "unseen"
    require(set(record) == {"published","plan","policy","epoch","observations","stages"}
            and sha(record["published"],40) and all(sha(record[k]) for k in ("policy","plan","epoch"))
            and set(record["stages"]) == set(STAGES) and all(map(sha,record["stages"].values())),
            "wrong grant or stage scope")
    observed = record["observations"]
    index = data.index()["digests"][split]
    require(set(observed) == {"split","inputs","positions"} and observed["split"] == split
            and observed["inputs"] == index["packets"], "different split")
    packets = data.packets(split)
    rows = observed["positions"]
    require(len(rows) == index["count"] == 24 and rows.keys() == packets.keys()
            and Counter(x["kind"] for x in rows.values()) == {k:8 for k in proposal.RULES},
            "incomplete coverage")
    require(len({r["source"] for r in rows.values()}) == 24, "duplicate original")
    if rehearsal:
        require(all(r["authority"] == "development-only/validation" for r in rows.values()),
                "invalid rehearsal")
    else:
        grants = {r["authority"] for r in rows.values()}
        require(len(grants) == 24 and all(map(sha, grants)), "overlapping grants")
    for key, packet in packets.items():
        acceptance.reconcile(rows[key], packet)
    leaves = sorted(digest(binary([PROFILE,record["plan"],key,row])) for key,row in rows.items())
    require(len(set(leaves)) == 24, "duplicate observation")
    return dict(schema=PROFILE+("/open-control" if rehearsal else ""), published=record["published"],
                plan=record["plan"], policy=record["policy"], stages=record["stages"],
                split=split, inputs=index["packets"], positions=24, observations=leaves,
                application_sha256=digest(binary(observed)), archive_sha256=digest(binary(record)),
                synthetic_only=True, production=False, activation=False, inference=False)


def match(public, record, *, rehearsal=False):
    require(binary(public) == binary(commitments(record, rehearsal=rehearsal)),
            "publication differs from complete local evidence")


def record_private(archive):
    if not ARCHIVE.exists():
        fresh.save(ARCHIVE, archive)
    require(binary(fresh.read(ARCHIVE)) == binary(archive), "attempt already preserved")
    return commitments(archive)


def controls():
    """No new enrollment. Test a public validation cohort and its unchanged local ledger."""
    original = validation_summary.PROOF.read_bytes()
    signed = validation_summary.verify()
    public = guard.committed(validation_summary.OUTPUT)
    require(binding(original, signed, public) == signed, "validation mismatch")
    control = dict(published="0"*40, plan=digest(b"open"), epoch=digest(b"control"),
                   policy=proposal.proposed(), observations=json.loads(original)["observations"],
                   stages={s:digest(binary(["control",s])) for s in STAGES})
    document = commitments(control, rehearsal=True)
    match(document,control,rehearsal=True)
    denied = []

    def reject(name, attempt):
        try:
            attempt()
        except ValueError:
            denied.append(name)
            return
        raise AssertionError(name)

    reject("changed operator receipt", lambda: binding(original+b" ",signed,public))
    reject("wrong pin", lambda: binding(original,digest(b"different"),public))
    reject("activation", lambda: binding(original,signed,dict(public,activation=True)))
    reject("profile confusion", lambda: commitments(control))
    for field in ("observations","archive_sha256","positions","split","schema","application_sha256",
                  "plan","policy","published","inputs","synthetic_only","production","activation","inference"):
        changed = deepcopy(document)
        changed[field] = None
        reject("alter "+field, lambda: match(changed, control, rehearsal=True))
    for kind in ("reorder","duplicate","omit"):
        changed = deepcopy(document)
        values = changed["observations"]
        if kind == "reorder":
            values.reverse()
        elif kind == "duplicate":
            values[-1] = values[0]
        else:
            values.pop()
        reject(kind, lambda: match(changed, control, rehearsal=True))
    for field in ("published","plan","policy","epoch",*STAGES):
        changed = deepcopy(control)
        if field in STAGES:
            changed["stages"][field] = digest(b"other attempt")
        else:
            changed[field] = "1"*len(changed[field])
        reject("stale "+field, lambda: match(document,changed,rehearsal=True))
    for action in ("missing","duplicate","source","grant","withdrawal","checks","status","annotations"):
        changed = deepcopy(control)
        rows = changed["observations"]["positions"]
        first, second = list(rows)[:2]
        row = rows[first]
        if action == "missing":
            del rows[first]
        elif action == "duplicate":
            rows[first] = rows[second]
        elif action == "source":
            row["source"] = digest(b"other")
        elif action == "grant":
            row["authority"] = "other"
        elif action == "withdrawal":
            row["final"]["empty"] = False
        elif action == "checks":
            row["checks"].pop()
        elif action == "status":
            row["answer"]["status"] = "unknown"
        else:
            row["extra"] = 1
        reject("record "+action, lambda: match(document,changed,rehearsal=True))
    require(len(set(denied)) == len(denied) == 37, "missing adverse test")
    return dict(schema=PROFILE+"/checks",split="validation",positions=24,
                source=signed,control=digest(binary(document)),denied=denied,production=False,
                activation=False,synthetic_only=True,unseen=False)


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("--record", action="store_true")
    report = controls()
    if cli.parse_args().record:
        guard.record(CHECKS, report)
    require(CHECKS.read_bytes() == binary(report), "different public controls")
    print("checked", len(report["denied"]), digest(binary(report)))
