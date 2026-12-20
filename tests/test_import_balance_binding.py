"""End-to-end balance proofs requiring a physical column hint and an executable unit binding."""
from decimal import Decimal

import pytest

from test_decisions_import_queue import models  # noqa: F401
from test_import_balance_preview import check_card_book, postings, statement
from test_import_balance_rule import OPEN_BALANCE, complete, frozen, ledger, preview


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("heading,scale", [("本笔余额", 1), ("本次余额(元)", 1), ("本次余额(分)", 100)])
def test_single_card_book_with_an_explicit_posting_heading(client, make_case, database, reverse, heading, scale):
    check_card_book(client, make_case(), database, reverse, 1, heading, scale)


@pytest.mark.parametrize("heading,unit", [("本次余额(分]", ""), ("本次余额(-分)", ""), ("本次余额(分)", "元")])
def test_invalid_or_conflicting_scale_cannot_certify_an_open_column(client, make_case, heading, unit):
    header, *raw = ledger(OPEN_BALANCE).decode().splitlines()
    lines = []
    for line in raw:
        rest, balance = line.rsplit(",", 1)
        lines.append(f"{rest},{int(Decimal(balance) * 100)}" + ("," + unit if unit else ""))
    header = header.replace("本次余额", heading) + (",余额单位" if unit else "")
    view = preview(client, make_case(), statement(header, lines, False))
    assert not frozen(view)


def _declared_book(*, change=None):
    """Only C8 closes, unless C6 is made an equal rival. Header on physical row 2."""
    header = "交易时间,交易金额,收付标志,本方账号,对方账号,本笔余额（分）,余额单位,本笔余额（分）"
    lines, balance = ["本表交易金额单位为元", header], Decimal("1000")
    for i, raw in enumerate(ledger(OPEN_BALANCE).decode().splitlines()[1:]):
        stamp, amount, side, owner, peer, _ = raw.split(",")
        balance += Decimal(amount) if side == "收" else -Decimal(amount)
        cents = int(balance * 100)
        unit = "元" if change == "conflict" and i == 23 else "分"
        rival = cents if change == "tie" else cents + i + 1
        lines.append(f"{stamp},{amount},{side},{owner},{peer},{rival},{unit},{cents}")
    return ("\n".join(lines) + "\n").encode()


def test_scaled_book_is_bound_to_the_proven_physical_cell_and_receipt(client, make_case, database, monkeypatch):
    from app import import_balance_proof
    from test_cross_source_support import cold_reopen
    from test_signed_amount_direction import _observations

    case = make_case()
    base = f"/api/v1/cases/{case}"
    with monkeypatch.context() as prior:
        prior.setattr(import_balance_proof, "POLICY", "import-balance-proof-v2")
        old = preview(client, case, ledger(OPEN_BALANCE, account="SYN-OLD"))
        old_receipt = complete(client, case, old, ready=True)["result"]
    assert old_receipt["model_mapping"][0]["basis"] == "rule_verified"
    before = _observations(client, case)

    raw = _declared_book()
    view = preview(client, case, raw)
    assert frozen(view) == [("balance", 8, "rule_verified", "rule")]
    assert view["automatic"]
    [column] = [e for e in view["table_summary"]["mapping_evidence"] if e["field"] == "balance"]
    assert (column["member_path"], column["header_row"], column["column_index"], column["column"],
            column["unit"], column["unit_factor"]) == ("table.csv", "2", "8", "本笔余额（分） [列8]", "分", "0.01")
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 24
    cold_reopen(database)
    task = base + "/imports/" + view["import_id"]
    receipt = client.get(task).raise_for_status().json()["result"]
    assert [e for e in receipt["table_summary"]["mapping_evidence"] if e["field"] == "balance"] == [column]
    assert receipt["model_mapping"] == [{
        "field": "balance", "member_path": "table.csv", "header_row": 2, "column": 8,
        "basis": "rule_verified", "decided_by": "rule", "model_suggested": False, "proof_kind": "balance_chain_rule"}]
    review = client.get(task + "/review", params={"member_path": "table.csv", "view": "all"})
    records = review.raise_for_status().json()["items"]
    cells = next(r["original"] for r in records if r["source_row"] == 3)
    assert (cells[5]["value"], cells[5]["fields"]) == ("110026", [])
    assert (cells[7]["column"], cells[7]["value"], cells[7]["fields"]) == (8, "110025", ["balance"])
    rows = [row for row in _observations(client, case) if "SYN-A" in (row["payer_account"], row["payee_account"])]
    assert len(rows) == 24
    expected = [line.split(",") for line in ledger(OPEN_BALANCE).decode().splitlines()[1:]]
    assert sorted((r["trade_time"], r["amount"], r["balance"]) for r in rows) == [
        (stamp, amount, balance) for stamp, amount, _, _, _, balance in expected]
    client.delete(f"/api/batches/{receipt['batch_id']}", params={"case_id": case}).raise_for_status()
    cold_reopen(database)
    # The import and withdrawal invalidate the previous analysis snapshot.
    after = _observations(client, case)
    assert len(after) == len(before) == 24
    for prior, current in zip(before, after, strict=True):
        assert prior["analysis_revision"] != current["analysis_revision"]
        assert current == {**prior, "analysis_revision": current["analysis_revision"]}
    assert client.get(base + "/imports/" + old["import_id"]).raise_for_status().json()["result"] == old_receipt
    original = client.get(base + "/sources/" + old["import_id"] + "/file").raise_for_status()
    assert original.content == ledger(OPEN_BALANCE, account="SYN-OLD")


@pytest.mark.parametrize("change", ["conflict", "tie"])
def test_a_late_row_unit_conflict_or_equivalent_physical_column_defeats_the_proof(client, make_case, change):
    view = preview(client, make_case(), _declared_book(change=change))
    assert not frozen(view) and "balance" not in view["mapping"]


@pytest.mark.parametrize("malformed", ["本笔余额(-分)", "本笔余额(分]"])
def test_a_valid_hint_cannot_qualify_a_different_malformed_heading(client, make_case, malformed):
    # C6 opens the balance question. Only C8 closes numerically.
    raw = _declared_book().decode().replace("余额单位,本笔余额（分）", "余额单位," + malformed)
    view = preview(client, make_case(), raw.encode())
    assert not frozen(view) and "balance" not in view["mapping"]


@pytest.mark.parametrize("rival", ["本笔余额(分)", "核对值(分)"])
def test_equal_books_in_yuan_and_fen_keep_both_physical_choices_open(client, make_case, rival):
    raw = ledger(OPEN_BALANCE + "," + rival, extra=lambda i, a, side, b: [str(int(b * 100))])
    raw = raw.replace("本次余额".encode(), "本次余额(元)".encode())
    view = preview(client, make_case(), raw)
    assert not frozen(view) and "balance" not in view["mapping"]


def test_a_balance_unit_never_scales_the_transaction(client, make_case):
    from test_signed_amount_direction import _observations

    lines, balance = [], 1000
    for i, change in enumerate(postings()):
        balance += change
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(change)},{'收' if change > 0 else '付'},SYN-A,SYN-X,{balance}")
    # The movements are in yuan. These cells would close only by scaling both columns in fen.
    case = make_case()
    raw = statement(OPEN_BALANCE + "(分)", lines, False)
    view = preview(client, case, raw)
    assert not frozen(view) and "balance" not in view["mapping"]
    assert complete(client, case, view, ready=True)["result"]["ok"] == len(lines)
    assert sorted((r["trade_time"], r["amount"], r["balance"]) for r in _observations(client, case)) == [
        (f"2026-01-01 10:{i:02}:00", f"{abs(change)}.00", None) for i, change in enumerate(postings())]


def test_balance_currency_must_match_the_book(client, make_case):
    raw = ledger(OPEN_BALANCE + "(人民币元),币种", extra=lambda *_: ["USD"])
    view = preview(client, make_case(), raw)
    assert not frozen(view) and "balance" not in view["mapping"]


@pytest.mark.parametrize("field", ["amount", "income_amt", "expense_amt"])
def test_the_balance_unit_exception_does_not_admit_a_movement_field(field):
    from app import table_import

    header = ["本笔余额（分）"]
    with pytest.raises(table_import.ModelColumnError):
        table_import._inject_model_columns({}, header, header, {field: (1, table_import.RULE_COLUMN_BASIS)},
                                           table_import.VOUCHER_REFERENCE_PROFILE, False)


def test_unproved_balance_with_two_matching_suggestions_still_requires_confirmation(client, make_case, models):
    from test_import_column_decision import repreview
    from test_import_open_fields import _decisions, _ledger, _replies

    seen, rule = models
    _replies(rule, {"C7": "balance"})
    case = make_case()
    view = preview(client, case, _ledger("本笔余额（分）", ["21035", "11010"]))
    [choice] = _decisions(client, case, view)
    assert len(seen) == 2 and not frozen(view)
    assert (choice["field"], choice["column"], choice["admission"]) == ("balance", 7, "confirm_required")
    rejected = repreview(client, case, view, column_decisions=[{"receipt_id": choice["position"]}])
    assert rejected.status_code == 422 and rejected.json()["error"]["code"] == "column_decision_unproven"
    assert not frozen(view)
