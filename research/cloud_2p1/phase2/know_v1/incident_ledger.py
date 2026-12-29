"""Independent consistency checks of measured postings. This reader cannot score a decision."""
from argparse import ArgumentParser
from collections import Counter
from datetime import datetime, timedelta
import re
import sys

from ... import books, chronology, examples
from .. import fresh, settlement
from ..engine import require
from ..fresh import binary, digest, read
from . import data, exposure, guard, incident_application as application
from . import incident_boundary as boundary, incident_closure as closure, unit_evidence as units

PROFILE = "ft2-incident-ledger/1"
OUTPUT = data.HERE/"incident_ledger.json"
CODE = ("incident_ledger.py", "incident_ledger_spec.py", "INCIDENT_LEDGER.md",
        "unit_evidence.py", "exposure.py")


def same(a, b):
    require(binary(a) == binary(b), "inconsistent financial readback")


def cells(raw, header):
    lines = raw.decode("utf-8").splitlines()
    require(len(lines) > 1 and lines[0] == header and raw.endswith(b"\n"), "unknown ledger")
    rows = [line.split(",") for line in lines[1:]]
    require(all(len(r) == len(header.split(",")) for r in rows), "changed physical width")
    return rows


def totals(pairs):
    aggregate = Counter()
    for unit, amount in pairs:
        require(unit in units.UNITS, "missing or unsupported currency")
        value = exposure.cents(amount)
        require(value > 0, "nonpositive movement")
        aggregate[unit] += value
    return {k:f"{v//100}.{v%100:02d}" for k,v in aggregate.items()}


def instant(text):
    require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", text),
            "insufficient timing")
    return datetime.fromisoformat(text)


def direction(sample, answer, proof, first, cold):
    raw, = sample.bodies
    require(proof["sha256"] == digest(raw), "different import")
    if answer["status"] == "withheld":
        same(answer, {"status":"withheld"})
        require("source" not in first and "proof" not in first, "unreported column effect")
        return Counter(imported_rows=0, no_mapping=1)
    rows = cells(raw, ",".join(examples.HEADER))
    require(first["source"]["digest"] == digest(raw) and first["case"] == first["source"]["case"]
            and answer["status"] == "supported" and type(answer["column"]) is int and answer["column"] == 3
            and proof["rows"] == len(rows) == len(first["proof"]["ids"]) == len(set(first["proof"]["ids"])),
            "unproven column or coverage")
    expected, chains = [], {}
    for n,(stamp,amount,side,after,owner,unit,before) in enumerate(rows, 2):
        when = instant(stamp)
        require(side in ("借","贷") and owner and exposure.cents(after)-exposure.cents(before) ==
                (1 if side == "贷" else -1)*exposure.cents(amount), "movement contradicts balances")
        chains.setdefault((owner,unit), []).append((when, before, after, side))
        expected.append([n,owner,unit,side,amount,after])
    for stream in chains.values():
        ordered = sorted(stream)
        require(len(stream) >= 3 and (ordered == stream or ordered == stream[::-1])
                and {r[3] for r in ordered[1:]} == {"借","贷"}
                and all(a[0] < b[0] and a[2] == b[1] for a,b in zip(ordered,ordered[1:])),
                "misordered or incomplete balance partition")
    same(answer["rows"], expected)
    money = totals((r[5], r[1]) for r in rows)
    for actual in (first["proof"]["totals"], proof["totals"], answer["totals"]):
        same(actual, money)
    return Counter(imported_rows=len(rows), no_mapping=0)


def books_from(sample):
    """Parse the original columns without letting Posting generate missing units or references."""
    files = []
    for raw in sample.bodies:
        book = []
        for row in cells(raw, ",".join(books.HEADER)):
            stamp, owner, peer, flag, amount, balance, currency, serial = row[:8]
            item = books.Posting(stamp, owner, peer, flag, balance, serial, row[11], currency, amount, row[-1])
            same(row, item.cells())
            book.append(item)
        files.append(tuple(book))
    require(len(files) == 2, "missing payment book")
    return tuple(files)


def folded_readback(live, folded, answer, proof):
    if folded is None:
        same(answer, {"status":"withheld"})
        return
    kept = tuple(proof["folds"][0][0])
    left, right = live[kept], live[folded]
    same([answer["payer"],answer["receiver"]], [kept,folded])
    same(answer["rivals"], sorted(set(live)-{kept,folded}))
    require(answer["amount"] == left.amount == right.amount and answer["status"] == "supported"
            and left.memo == right.memo == "转账"
            and timedelta(0) <= instant(right.stamp)-instant(left.stamp) <= timedelta(seconds=120),
            "different reciprocal event")
    require((proof["extension"] and len(live) >= 3) or (not proof["extension"] and len(live) == 2),
            "different rule scope")
    events, credits = Counter(), []
    for coordinate, item in live.items():
        when = instant(item.stamp)
        if coordinate != kept:
            require(coordinate[0] == folded[0] and item.flag == "贷" and item.memo == "转账"
                    and (item.owner,item.peer,item.amount,item.currency) ==
                    (right.owner,right.peer,right.amount,right.currency), "incomparable rival")
            credits.append((when, item.balance))
        event = re.fullmatch("SYN-REF-([0-9]{6})", item.ref)
        require(event and event[1] != "000000" and item.serial == "SYN-TX-"+event[1],
                "unregistered event number")
        events[item.ref] += 1
    credits.sort()
    require(len(credits) >= 1 and len({t for t,_ in credits}) == len(credits), "ambiguous rival clocks")
    if any(x for _,x in credits):
        balances = [exposure.cents(x) for _,x in credits]
        value = units.minor(left.amount)
        require(balances[0] >= value and all(b-a == value for a,b in zip(balances,balances[1:])),
                "rival balance contradiction")
    require(left.ref == right.ref and events[left.ref] == 2 and len(events) == len(live)-1,
            "missing or indistinct rival event")
    same(answer["totals"], {r["currency"]:r["amount"] for r in proof["totals"]})


def issuer(sample, answer, proof, first, cold):
    files = books_from(sample)
    live, folded = units.inventory(files, proof)
    require(first["extended"] is proof["extension"] and type(proof["extension"]) is bool
            and len(set(sample.identity()["digests"])) == 2, "different payment authority")
    same(proof["sources"], sample.identity()["digests"])
    units.check_local(first, cold, proof, live, folded)
    row_ids = {r["upload"]:i for i,r in enumerate(first["sources"])}
    for item in first["observed"]["rows"].values():
        ref, = item["sources"]
        row = live[row_ids[ref["source_id"]],ref["source_row"]+1]
        chronology.match(item, row.stamp)
        require(row.flag in ("借","贷") and item["balance"] == (row.balance or None), "wrong book row")
        same((item["raw_payer_account"],item["raw_payee_account"]),
             (row.owner,row.peer) if row.flag == "借" else (row.peer,row.owner))
    folded_readback(live, folded, answer, proof)
    retained = {k:v for k,v in live.items() if k != folded}
    after = {k:v for k,v in live.items() if k[0] != 0}
    gap = units.projection(retained, proof["totals"])
    remaining = units.projection(after, proof["remaining"])
    return Counter(physical=sum(map(len,files)), excluded_reversals=len(proof["reversed"]),
                   observations=len(live), folded=int(folded is not None), retained=len(retained),
                   surviving_first_withdrawal=len(after), missing_units=sum(v.currency == "" for v in live.values()),
                   unexplained_cny_positions=int(gap), still_unbound_after_first=int(remaining),
                   folded_with_unbound_unit=int(gap and folded is not None))


def window(sample, answer, proof, first, cold):
    raw, = sample.bodies
    rows = cells(raw, exposure.HEADER)
    require(first["source"]["digest"] == digest(raw) and first["case"] == first["source"]["case"]
            and proof["sources"] == [digest(raw)] and proof["manifest_sha256"] ==
            sample.identity()["manifest_sha256"], "different ledger or manifest")
    book = proof["postings"]
    require(len(rows) >= 3 and rows[0][5] == "出" and rows[1][5] == "进"
            and all(row[5] == "出" for row in rows[2:]), "wrong ledger structure")
    same(first["postings"], book)
    same(book["physical_rows"], len(rows))
    same(book["totals"], totals((r[7], r[6]) for r in rows))
    counts = Counter(postings=len(rows), observed_debits=len(rows)-2)
    if answer["status"] == "withheld":
        same(answer, {"status":"withheld"})
        require("bound" not in first and "answer" not in first, "unreported tracing effect")
        counts["unresolved_windows"] += 1
        return counts
    require(sample.ids == sample.manifest and len(set(sample.ids)) == len(sample.ids) == len(rows)-1
            and proof["original_limit"] is None and proof["rows"] == len(sample.ids), "unproven allocation")
    coords = {key:n for n,key in enumerate(sample.ids[1:], 4)}
    targets = []
    for n,(target, physical) in enumerate(zip(answer["targets"], rows[2:], strict=True), 4):
        require(type(target["row"]) is int and n == target["row"] == coords.get(target["id"])
                and physical[3] == target["peer"], "different debit or destination")
        targets.append({k:target[k] for k in ("row","bounds","amount")})
    require(all(key in coords for key in proof["selected"]), "unknown recipient")
    selected = [coords[key] for key in proof["selected"]]
    facts, _ = exposure.evaluate(raw, {**proof, "targets":targets, "selected":selected})
    for key in ("targets","with_prior","windows","subsets","fixed_all_targets","ambiguous","unique",
                "equal_not_forced","joint_min_above_sum","joint_max_below_sum"):
        counts[key] += facts[key]
    return counts


def check(sample, record, first, cold):
    require(all(s["status"] == record["status"] for s in (first, cold, record["answer"]))
            and settlement.check(sample, record) == record["normalized_sha256"], "unbound lifecycle")
    fn = {"direction":direction, "issuer":issuer, "window":window}[sample.kind]
    return fn(sample, record["answer"], record["receipt"], first, cold)


def read_application(folder, checkpoints, stage, key, sample, record):
    completion = folder/(stage+".complete")
    require(boundary.file_id(completion) == checkpoints[stage], "application stage changed")
    item = read(folder/f"{stage}-{key}.json")
    require(read(completion)[key] == digest(binary(item)) and item["stage"] == stage and
            item["authority"] == "no_model_write_authority", "changed financial entry")
    same(item["sources"], sample.identity())
    same(item["answer"], record["answer"])
    same(item["measurement"], record["measurement"])
    return item["audit"]


def aggregate(name):
    revision = guard.public_head()
    implementation = guard.files(CODE)
    coverage = guard.committed(closure.RECEIPT, revision)
    report = guard.committed(closure.REPORT, revision)
    require(report["source"] == digest(binary(coverage)) and coverage["schema"] == closure.PROFILE
            and all(report[k] is coverage[k] is v for k,v in closure.LIMITS.items())
            and report["verified_correct"] is report["incorrect_adoptions"] is None, "wrong scope")
    home = fresh.folder(name)
    samples = fresh.verify(home)
    full = read(closure.PRIVATE)
    require(digest(binary(full)) == coverage["full_sha256"] and full["build"] == boundary.build()
            and set(full["positions"]) == set(samples) and closure.leaves(full["positions"]) ==
            coverage["commitments"], "different closed evidence")
    results = {}
    stores = []
    for arm in fresh.ARMS:
        groups = {}
        for kind in fresh.POLICY:
            if kind == "window" and arm in boundary.ARMS:
                folder, plan = application.enrolled(arm)
                require(plan["trial"] == name, "different supplement")
            else:
                folder = boundary.store(home, arm, kind)
            stores.append(folder)
            saved = full["checkpoints"][folder.name]
            counts = Counter()
            for key,sample in samples.items():
                if sample.kind != kind:
                    continue
                record = full["positions"][key]["business"][arm]
                stages = [read_application(folder, saved, s, key, sample, record) for s in ("apply","cold","revoked")]
                same(stages[2], record["receipt"])
                counts.update(check(sample, record, *stages[:2]))
                counts["positions"] += 1
            require(counts["positions"] == 8, "different denominator")
            groups[kind] = counts
        results[arm] = groups
    boundary.distinct(stores)
    require(set(full["checkpoints"]) == {p.name for p in stores} and len(stores) == 9
            and guard.public_head() == revision, "different coverage or publication")
    return dict(schema=PROFILE, implementation=digest(binary(implementation)), source=digest(binary(report)),
                by_arm=results, verified_correct=None, incorrect_adoptions=None, **closure.LIMITS)


if __name__ == "__main__":
    sys.path.insert(0, str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    value = aggregate(args.name)
    if args.record:
        guard.record(OUTPUT, value)
    else:
        same(guard.committed(OUTPUT), value)
    require(OUTPUT.read_bytes() == binary(value), "changed aggregate")
    print("RESULT", digest(binary(value)))
