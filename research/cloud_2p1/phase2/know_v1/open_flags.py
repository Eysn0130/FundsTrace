"""Eight public synthetic preview controls. No financial write or model run."""
from argparse import ArgumentParser
from datetime import datetime, timedelta
import json
import os
import subprocess
import sys

from ... import examples
from .. import composition, intake
from ..adversaries import money
from ..engine import require
from ..fresh import digest

# (source variation, actual native direction column, actual accepted count).
# These freeze a diagnostic, including the unsafe preview. They are not truth.
PREVIEWS = {
    "left": ({}, 3, 26),
    "right": ({"flipped": (3,)}, 8, 26),
    "tied": ({"flipped": ()}, None, 24),
    "both": ({"flipped": (8, 3)}, None, 24),
    "reversed": ({"reverse": True}, None, 24),
    "short": ({"n": 10}, None, 18),
    "first": ({"wrong_start": True}, 3, 26),
    "days": ({"same_clock": True}, 3, 26),
}


def cells(n=13, flipped=(8,), *, reverse=False, wrong_start=False, same_clock=False):
    header = list(examples.HEADER)
    header[2] = "记号甲"
    header.append("记号乙")
    rows = []
    for currency, opening, sign in (("CNY", 2**54 + 1431, 1), ("USD", 1265781, -1)):
        balance = opening
        for i in range(n):
            stamp = datetime(2025, 4, 3, 7, 50) + timedelta(minutes=i*7, seconds=sign)
            step = (201 + (i+1)**2*3)*sign*(-1 if i % 2 else 1)
            before, balance = balance, balance + step
            flag = "贷" if step > 0 else "借"
            row = [str(stamp.date()) if same_clock else str(stamp), money(abs(step)), flag, money(balance),
                   str(73*589).zfill(10), currency, money(before), flag]
            if wrong_start and i == 0:
                row[2] = "贷" if flag == "借" else "借"
            rows.append(row)
    rows.sort(key=lambda r: r[0], reverse=reverse)
    for k in flipped:
        rows[-1][k-1] = "贷" if rows[-1][k-1] == "借" else "借"
    return [header] + rows


def body(options):
    return ("\n".join(",".join(r) for r in cells(**options)) + "\n").encode()


def opening_check():
    """Contradictions with printed before and after balances, by physical row."""
    from decimal import Decimal
    header, *rows = cells(wrong_start=True)
    broken = {3: [], 8: []}
    for n, row in enumerate(rows, 2):
        delta = Decimal(row[3]) - Decimal(row[6])
        require(abs(delta) == Decimal(row[1]) > 0, "bad input movement")
        for c in broken:
            if row[c-1] != ("贷" if delta > 0 else "借"):
                broken[c].append(n)
    require(len(header) == 8 and broken == {3: [2, 3], 8: [27]}, "different contradiction")
    return broken


def preview(folder):
    with composition.application(folder, policy="observe") as client:
        from ..columns_audit import untouched
        for options, column, accepted in PREVIEWS.values():
            case = intake.new_case(client)
            view = intake.preview(client, case, body(options), "deposit.csv")
            heading = cells(**options)[0][column-1] if column else None
            require(view["automatic"] is True and view["mapping"].get("direction") == heading
                    and view["table_summary"]["accepted"] == accepted, "preview changed")
            untouched(case)


def cold(folder):
    with composition.application(folder, policy="observe"):
        from app import db, import_balance_proof
        from app.services import imports, import_column_decision as decisions
        from ..columns_audit import untouched
        sessions = db.q_raw("select * from import_sessions")
        sources = {s["sha256"]: s for s in sessions}
        require(len({s["case_id"] for s in sessions}) == len(sources) == len(sessions) == len(PREVIEWS),
                "different preview population")
        for options, column, _ in PREVIEWS.values():
            raw = body(options)
            sha = digest(raw)
            session = sources.pop(sha)
            with imports._source(session, snapshot=True) as stream:
                require(stream.read() == raw and session["mode"] == "B" and session["stage"] == "ready",
                        "different source or disposition")
            entries = decisions.frozen(json.loads(session["request_json"] or "{}"))
            require(len(entries) == int(column is not None), "missing or extra decisions")
            for entry in entries:
                step = entry["decision"]
                proof = step["proof"]
                require(entry["decided_by"] == "rule" and entry["basis"] == decisions.RULE
                        and not entry["model_suggested"] and step["admission"] == "auto"
                        and step["first"] == [] and step["review"] is None
                        and entry["column"] == proof["columns"]["direction"] == column
                        and entry["field"] == "direction" and step["scope"]["source_sha256"] == sha
                        and proof["version"] == import_balance_proof.POLICY and proof["steps"] == 24
                        and proof["rows"] == 26 and proof["order"] == "forward" and proof["rivals"] == 1,
                        "different stored proof")
            untouched(session["case_id"])
        require(not sources, "extra source")


def main():
    os.umask(0o077)
    parser = ArgumentParser()
    workers = parser.add_mutually_exclusive_group()
    workers.add_argument("--cold")
    workers.add_argument("--preview")
    args = parser.parse_args()
    opening_check()
    if args.cold:
        cold(composition.RUNS / args.cold)
    elif args.preview:
        folder = composition.RUNS / args.preview
        composition.check(folder)
        require(not (folder / "data").exists(), "preview requires a new store")
        preview(folder)
    else:
        folder = composition.create()
        for mode in ("--preview", "--cold"):
            subprocess.run([sys.executable, "-B", "-m", __spec__.name, mode, folder.name], check=True)
        print("verified eight isolated previews with cold read and zero registrations")


if __name__ == "__main__":
    main()
