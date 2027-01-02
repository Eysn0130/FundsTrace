"""A statement without a currency column, and one that leaves the currency blank, count in CNY everywhere: each answers
as the same statement that writes 人民币 (the maintainer's rule). One that writes a currency nobody can read stays open."""
import csv
import io

import pytest

from app import db, principal_ledger
from test_proven_destinations import A, B, C, E, graph, imported, main_book, rows_by, statement, trace
from test_trace_rebuilt_balance import _ROWS, _files, as_shipped  # noqa: F401
from test_trace_review import review
from test_trace_route import _own_only_book, _split_book, model_path  # noqa: F401

DAY = "2026-05-19"
BOOKS = {
    "one amount column": lambda: list(_files("9.00", _ROWS)),
    "income and expense": lambda: [_split_book().encode()],
    "income and expense, mixed money": lambda: [_split_book(mixed=True).encode()],
    "no other party": lambda: [_own_only_book()],
    "no other party, mixed money": lambda: [_own_only_book(mixed=True)],
    "both ledgers of a transfer": lambda: [main_book(B, DAY), main_book(C, DAY)],
}


def _written(raw, currency):
    """The statement with ``currency`` in every row; None leaves the column out."""
    rows = list(csv.reader(io.StringIO(raw.decode())))
    at = next(number for number, name in enumerate(rows[0]) if "币种" in name)
    for number, row in enumerate(rows):
        if currency is None:
            del row[at]
        elif number:
            row[at] = currency
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue().encode()


def _case(client, make_case, books, currency):
    cid = make_case(f"SYN currency {currency}")
    for number, raw in enumerate(books):
        imported(client, cid, _written(raw, currency), f"book{number}.csv")
    return cid


def _answers(client, make_case, books, currency):
    """All a user sees of the traced steps, the clues, the pairs and the totals, without ids."""
    cid = _case(client, make_case, books, currency)
    own = B if len(books) == 2 else A
    for account in ({B, C} if len(books) == 2 else {A}):
        client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
    ids = rows_by(client, cid)
    names = {str(value): key for key, value in ids.items()}
    anchor = next(value for key, value in ids.items() if key[1] == own and key[2] in {"100.00", "100.03"})
    reply = trace(client, cid, anchor)
    card = review(client, cid, anchor)
    [step] = [step for step in card["review"]["trace_steps"] if step["direction"] == "target"]
    proof = step.get("proof") or {}
    clues = [(side, [names[key] for key in item["ids"]], item["score"], item["total"], item["currency"],
              {key: item["evidence"][key] for key in ("judgment", "basis", "reasons", "checks", "conditional_group_share")})
             for side in ("sources", "targets") for item in card["suggestions"].get(side) or []]
    shown = graph(client, cid)
    changes = db.q_raw("select currency,count(*) n,sum(amount)::varchar total from effective_flows where case_id=? group by all", [cid])
    folds = db.q_raw("select count(*) n from fact_fold_members where case_id=?", [cid])[0]["n"]
    return {"reply": (reply.get("reason"), [names[str(key)] for key in reply["picked_ids"]]),
            "step": (step["status"], step.get("route_result"), step.get("rule"), [names[str(key)] for key in step.get("row_ids") or []]),
            "proof": [proof.get(key) for key in ("lower", "upper", "currency", "score", "sentence", "basis")],
            "clues": clues, "dots": len(shown["trace_pending"]), "folds": folds, "totals": changes,
            "edges": sorted((edge["total"], edge["cnt"]) for edge in shown["edges"])}


@pytest.mark.parametrize("books", BOOKS.values(), ids=BOOKS)
def test_a_statement_that_writes_no_currency_answers_as_one_in_rmb(client, make_case, books):
    books = books()
    said = _answers(client, make_case, books, "人民币")
    assert said["clues"] and said["folds"] == (2 if len(books) == 2 else 0) and [row["currency"] for row in said["totals"]] == ["CNY"]
    for currency in (None, ""):
        assert _answers(client, make_case, books, currency) == said


@pytest.mark.parametrize("currency", ["XYZ", "外币"])
def test_a_currency_nobody_can_read_stays_open(client, make_case, currency):
    cid = _case(client, make_case, BOOKS["one amount column"](), currency)
    assert not db.q_raw("select 1 from effective_flows where case_id=? and currency='CNY'", [cid])
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    if ids:
        assert trace(client, cid, ids[B, A, "100.03"])["reason"] not in {"range", "proven"}
