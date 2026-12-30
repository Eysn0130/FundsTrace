"""Account for every immutable ledger refusal without turning one into a pass.

No model, scorer, key, application startup or writable case. A literal view
can establish consistency of observed cash movements, never a disposition.
"""
from argparse import ArgumentParser
from collections import Counter
import sys
from typing import NamedTuple

from ... import books, chronology
from .. import composition, fresh, last_reopen, settlement
from ..engine import require
from ..fresh import binary, digest, read
from . import data, guard, incident_application as application, incident_boundary as boundary
from . import incident_closure as closure, incident_ledger as ledger, unit_evidence as units

PROFILE = "ft2-posting-diagnosis/1"
TOTALS = "93d024f6412772a5496e47ca3e879336b050c0ff57f8f22eecf588751d1cb39a"
INCIDENT = "3610359dfe135c34cdb4910962575b7ca6e237ca"
OUT = data.HERE/"posting_diagnosis.json"
ADDED = ("posting_diagnosis.py", "posting_diagnosis_spec.py", "POSTING_DIAGNOSIS.md")


class Literal(NamedTuple):
    stamp: str
    owner: str
    peer: str
    flag: str
    amount: str
    balance: str
    currency: str
    serial: str
    issuer: str
    channel: str
    domain: str
    ref: str
    owner_text: str
    peer_text: str
    memo: str


def physical(sample):
    """Retain all original columns, including empty and contradictory declarations."""
    require(sample.kind == "issuer" and len(sample.bodies) == len(set(sample.bodies)) == 2,
            "different source population")
    result = []
    for body in sample.bodies:
        require(b"\r" not in body and b'"' not in body and b"\x00" not in body, "unsupported carrier")
        lines = ledger.cells(body, ",".join(books.HEADER))
        rows = tuple(Literal(*r) for r in lines)
        restored = "\n".join(",".join(row) for row in (books.HEADER, *rows)) + "\n"
        require(restored.encode() == body, "not the same physical book")
        result.append(rows)
    return tuple(result)


def differences(files):
    """Diagnose projection loss. No value from the reconstructed template enters accounting."""
    counts = Counter()
    for book in files:
        for row in book:
            generated = books.Posting(row.stamp, row.owner, row.peer, row.flag, row.balance, row.serial,
                                      row.ref, row.currency, row.amount, row.memo).cells()
            changed = {n for n,(a,b) in enumerate(zip(row, generated, strict=True), 1) if a != b}
            require(changed <= {9,10,11,13,14}, "unexpected projection change")
            counts["literal_rows"] += 1
            counts["template_mismatch_rows"] += int(bool(changed))
            counts["declaration_mismatch_rows"] += int(bool(changed & {9,10,11}))
            counts["holder_mismatch_rows"] += int(bool(changed & {13,14}))
    return counts


def movement(sample, item, first, cold):
    """Independently inspect literal money and provenance, including partial withdrawals."""
    proof, answer = item["receipt"], item["answer"]
    files = physical(sample)
    counts = differences(files)
    ledger.same(first["extended"], proof["extension"])
    ledger.same(proof["sources"], sample.identity()["digests"])
    require(type(proof["extension"]) is bool and len(first["sources"]) == 2 and
            first["status"] == cold["status"] == answer["status"] == proof["status"] == item["status"],
            "changed observation state")
    if counts["template_mismatch_rows"]:
        require(proof["status"] == "withheld" and not proof["extension"] and not proof["folds"] and
                item["actor"] is None and answer == {"status":"withheld"}, "decision on ambiguous source")
    live, folded = units.inventory(files, proof)
    units.check_local(first, cold, proof, live, folded)
    ledger.folded_readback(live, folded, answer, proof)
    if folded is not None:
        require(all((r.issuer,r.channel,r.domain) == ("SYN-BANK","SYN-CLEAR","SYN-PAY")
                    and r.owner and r.peer and r.owner != r.peer and r.owner_text == "Holder-"+r.owner
                    and r.peer_text == "Holder-"+r.peer for r in live.values()), "unbound original declaration")
    sources = {r["upload"]:m for m,r in enumerate(first["sources"])}
    booked, surviving = [], []
    for observed in first["observed"]["rows"].values():
        ref, = observed["sources"]
        member = sources[ref["source_id"]]
        coordinate = member,ref["source_row"]+1
        physical_row = live[coordinate]
        chronology.match(observed, physical_row.stamp)
        require(physical_row.flag in ("借","贷") and observed["balance"] == (physical_row.balance or None)
                and observed["trade_no"] == physical_row.serial, "changed original financial field")
        ends = physical_row.owner,physical_row.peer
        ledger.same((observed["raw_payer_account"],observed["raw_payee_account"]),
                    ends if physical_row.flag == "借" else ends[::-1])
        if coordinate != folded:
            booked.append((observed["currency"],observed["amount"]))
        if member:
            surviving.append((observed["currency"],observed["amount"]))
    # Compare the actual stored projection and the physical source separately.
    # CNY in the product never repairs a missing original unit.
    for rows, reported in ((booked,proof["totals"]), (surviving,proof["remaining"])):
        require(len(reported) == len({v["currency"] for v in reported}), "duplicate currency")
        ledger.same(ledger.totals(rows), {v["currency"]:v["amount"] for v in reported})
    kept = {k:v for k,v in live.items() if k != folded}
    residual = {k:v for k,v in live.items() if k[0]}
    gap = units.projection(kept, proof["totals"])
    remaining = units.projection(residual, proof["remaining"])
    counts.update(observations=len(live), folded=int(folded is not None), retained=len(kept),
                  surviving_first_withdrawal=len(residual), missing_units=sum(not v.currency for v in live.values()),
                  unexplained_cny_positions=int(gap), still_unbound_after_first=int(remaining))
    return counts


def inspect(sample, item, stages):
    first, cold, last = stages
    ledger.same(last, item["receipt"])
    require(settlement.check(sample, item) == item["normalized_sha256"], "changed settlement")
    counts = Counter(positions=1, v1_passed=0, v1_refused=0, v1_template_failure=0,
                     unresolved_check=0, additional_actions=0)
    try:
        original = ledger.check(sample, item, first, cold)
    except ValueError as error:
        counts["v1_refused"] = 1
        traceback = error.__traceback__
        while traceback is not None and traceback.tb_frame.f_code != ledger.books_from.__code__:
            traceback = traceback.tb_next
        if sample.kind != "issuer" or traceback is None or error.args != ("inconsistent financial readback",):
            counts["unresolved_check"] = 1
            if sample.kind != "issuer":
                return counts
        else:
            counts["v1_template_failure"] = 1
        # A strict reader exception must not hide a separate posting error.
        original = None
    else:
        counts["v1_passed"] = 1
    if sample.kind == "issuer":
        observed = movement(sample, item, first, cold)
        require(bool(observed["template_mismatch_rows"]) == bool(counts["v1_template_failure"]),
                "unexplained failed check")
        if original is not None:
            require(all(original[k] == observed[k] for k in observed if k in original),
                    "conflicting cash projection")
        counts.update(observed)
    else:
        counts.update(original)
    return counts


def evaluate(name):
    head = guard.public_head()
    build = guard.files((*ledger.CODE,*ADDED))
    require(not ledger.OUTPUT.exists() and fresh.git("merge-base",INCIDENT,head) == INCIDENT
            and not fresh.git("diff","--name-only",INCIDENT,head,"--",
                              *(guard.name(data.HERE/n) for n in ledger.CODE)), "changed original ledger")
    summary = guard.committed(closure.REPORT, head)
    coverage = guard.committed(closure.RECEIPT, head)
    require(digest(binary(summary)) == TOTALS and summary["source"] == digest(binary(coverage))
            and all(summary[k] is coverage[k] is expected for k,expected in closure.LIMITS.items()),
            "wrong observation revision")
    archive = read(closure.PRIVATE)
    home = fresh.folder(name)
    samples = fresh.verify(home)
    require(digest(binary(archive)) == coverage["full_sha256"] and archive["build"] == boundary.build()
            and set(archive["positions"]) == set(samples)
            and closure.leaves(archive["positions"]) == coverage["commitments"], "different measurements")
    stores, by_arm = [], {}
    for arm in fresh.ARMS:
        groups = {}
        for kind in fresh.POLICY:
            if arm in boundary.ARMS and kind == "window":
                folder, plan = application.enrolled(arm)
                require(plan["trial"] == name, "wrong experiment")
            else:
                folder = boundary.store(home, arm, kind)
            composition.check(folder)
            stores.append(folder)
            marks = archive["checkpoints"][folder.name]
            require(boundary.file_id(folder/"withdrawn.complete") == marks["withdrawn"]
                    and last_reopen.saved(folder)["empty_graphs"] == 8, "missing final state")
            counts = Counter()
            for key,sample in samples.items():
                if sample.kind == kind:
                    entry = archive["positions"][key]["business"][arm]
                    stages = [ledger.read_application(folder, marks, s, key, sample, entry)
                              for s in boundary.compare.STAGES]
                    counts.update(inspect(sample, entry, stages))
            require(counts["positions"] == counts["v1_passed"] + counts["v1_refused"] == 8
                    and counts["additional_actions"] == 0, "changed denominator or authority")
            groups[kind] = counts
        by_arm[arm] = groups
    boundary.distinct(stores)
    boundary.distinct([p/"data"/"fund.duckdb" for p in stores])
    require(len(stores) == 9 and set(archive["checkpoints"]) == {p.name for p in stores} and
            by_arm["rules"]["issuer"]["v1_template_failure"] > 0 and head == guard.public_head(),
            "missing failure or changed scope")
    return dict(schema=PROFILE, source=TOTALS, implementation=digest(binary(build)), by_arm=by_arm,
                original_ledger_complete=False, original_failure_retained=True, additional_actions=0,
                verified_correct=None, incorrect_adoptions=None, **closure.LIMITS)


if __name__ == "__main__":
    sys.path.insert(0, str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    result = evaluate(args.name)
    if args.record:
        guard.record(OUT, result)
    else:
        ledger.same(guard.committed(OUT), result)
    require(OUT.read_bytes() == binary(result), "different diagnostics")
    print("RESULT", digest(binary(result)))
