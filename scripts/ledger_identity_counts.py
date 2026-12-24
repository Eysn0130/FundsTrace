"""Count what the ledger identities (app/account_identity.py) make of a case, without a number, name, amount or file.

For the check of a real case in an isolated copy of its runtime: numbers stand as positions, files as whether
two numbers share a table. For each class of numbers read as one ledger, the postings that count once are
counted again here from the records alone (as many per time, direction, amount and balance as the number that
states it most often), and the money of both is compared, not shown.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys


def _rows(db, case_id):
    """``{number: [(id, currency, slot, amount, other end)]}`` of the records with an own number."""
    found = {}
    for row in db.q_raw("""select id,self_account k,coalesce(trade_time_utc,trade_time) stamp,amount,balance,currency,
                case when payee_account=self_account and payer_account<>self_account then 1
                     when payer_account=self_account and payee_account<>self_account then -1 else 0 end dir,
                case when payee_account=self_account then payer_account else payee_account end other
            from ledger_key_flows where case_id=? and coalesce(self_account,'')<>''""", [case_id]):
        found.setdefault(row["k"], []).append(
            (row["id"], row["currency"], (row["stamp"], row["dir"], row["amount"], row["balance"]), row["amount"], row["other"]))
    return found


def _tables(db, case_id):
    found = {}
    for row in db.q_raw("""select distinct f.self_account k,fs.source_id,r.member_path from ledger_key_flows f
            join flow_sources fs on fs.case_id=f.case_id and fs.flow_id=f.id
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where f.case_id=? and coalesce(f.self_account,'')<>''""", [case_id]):
        found.setdefault(row["k"], set()).add((row["source_id"], row["member_path"]))
    return found


def _class(members, rows, folds):
    """One class: what each number states, what counts, and what should by the records alone."""
    stated = {member: Counter((currency, slot) for _, currency, slot, _, _ in rows.get(member, ())) for member in members}
    slots = Counter()
    for counts in stated.values():
        slots |= counts
    kept = [(currency, amount) for member in members for flow, currency, _, amount, _ in rows.get(member, ())
            if folds.get(flow, flow) == flow]
    alone = []
    for member in members:
        others = Counter()
        for other in members:
            if other != member:
                others |= stated[other]
        alone.append((stated[member] - others).total())
    money = Counter(), Counter()
    for (currency, (_, _, amount, _)), count in slots.items():
        money[0][currency] += amount * count
    for currency, amount in kept:
        money[1][currency] += amount
    return {"members": len(members), "rows": [counts.total() for counts in stated.values()], "alone": alone,
            "records": sum(counts.total() for counts in stated.values()), "expected": slots.total(), "counted": len(kept),
            "money_agrees": money[0] == money[1]}


def report(case_id):
    """The counts of one case, once its ledgers are read."""
    from app import account_identity, db
    account_identity.ensure_all()
    if not account_identity.wait_idle(3600):
        raise SystemExit("The case is still being read")
    if reason := account_identity.unread(case_id):
        return {"unread": reason}
    rows, tables = _rows(db, case_id), _tables(db, case_id)
    folds = {row["flow_id"]: row["leg"] for row in db.q_raw(
        "select flow_id,leg from standing_ledger_leg_folds where case_id=? and held is null", [case_id])}
    ledgers = {}
    for row in db.q_raw("select member,ledger from standing_ledger_identities where case_id=?", [case_id]):
        ledgers.setdefault(row["ledger"], {row["ledger"]}).add(row["member"])
    classes = [sorted(members) for _, members in sorted(ledgers.items())]
    place = {member: number for number, members in enumerate(classes, 1) for member in members}
    pairs = []
    for row in db.q_raw("""select left_key,right_key,verdict,shared,detail from standing_ledger_identity_pairs
            where case_id=? order by verdict,shared desc,left_key,right_key""", [case_id]):
        both = row["left_key"], row["right_key"]
        between = sum(other == both[1 - side] for side, key in enumerate(both) for *_, other in rows.get(key, ()))
        pairs.append({"class": place.get(both[0]) if row["verdict"] == "same" else None, "verdict": row["verdict"],
                      "alike": row["shared"], "rows": [len(rows.get(key, ())) for key in both], "transfers": between,
                      "one_table": bool(tables.get(both[0], set()) & tables.get(both[1], set())), "detail": row["detail"]})
    held = db.q_raw("""select held,count(distinct leg) legs,count(*) records from standing_ledger_leg_folds
        where case_id=? and held is not null group by held order by held""", [case_id])
    [total] = db.q_raw("""select count(*) records,count(*) filter (where s.kept_id is not null and s.kept_id<>f.id) folded
        from flows f left join same_side_folds s on s.case_id=f.case_id and s.flow_id=f.id where f.case_id=?""", [case_id])
    once = sum(leg != flow for flow, leg in folds.items())
    return {"policy": account_identity.POLICY, "records": total["records"], "counted": total["records"] - total["folded"],
            "counted_without_identities": total["records"] - total["folded"] + once,
            "numbers": len(rows), "numbers_joined": sum(len(members) - 1 for members in classes),
            "pairs_by_verdict": dict(sorted(Counter(pair["verdict"] for pair in pairs).items())),
            "pairs_by_bar": dict(sorted(Counter(
                pair["detail"].rpartition(" bar=")[2] if " bar=" in pair["detail"] else "chain"
                for pair in pairs if pair["verdict"] == "same").items())),
            "classes": [_class(members, rows, folds) for members in classes], "pairs": pairs, "held": held}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True, help="An isolated copy of a runtime containing fund.duckdb")
    parser.add_argument("--case-id", type=int, required=True)
    parser.add_argument("--output", type=Path, help="A new JSON file; the report is printed otherwise")
    args = parser.parse_args()
    directory = args.data_dir.expanduser().resolve()
    if not (directory / "fund.duckdb").is_file():
        parser.error("Select an isolated copy of a runtime containing fund.duckdb")
    if args.output and args.output.exists():
        parser.error("The output file exists")
    os.environ["FUND_DATA_DIR"] = str(directory)
    os.environ["MPLCONFIGDIR"] = str(directory / "mpl-cache")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app import db

    db._start_ckpt = lambda: None
    try:
        text = json.dumps(report(args.case_id), ensure_ascii=False, indent=1)
    finally:
        db.close()
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
