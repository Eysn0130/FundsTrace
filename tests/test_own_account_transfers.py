"""Moves inside one account: a term deposit or a wealth product bought from the current part of the same
account, written under the account's own number or its card's. Each such record is one posting of that
account and counts once, the way the account booked it. Synthetic data only.

The expected sums are the originals' own columns, added by hand beside each table."""
from decimal import Decimal
import io

import pandas as pd
import pytest

from test_card_ledger_direction import _csv, _import
from test_feedback_parser import archive, table, transaction

A, B, CARD, SHOP = "0000SYNA7001", "0000SYNB7002", "6222000011110001", "0000SYNSHOP1"
FLAGGED = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额", "币种", "交易类型"]
TWO_ENDED = ["交易时间", "付款账号", "收款账号", "交易金额", "余额", "币种", "交易类型"]
# Income 1,000 + 50 = 1,050 and expense 20 + 300 = 320, of which 50 and 300 inside the account.
BOOK = [["2026-01-05 10:00:00", A, SHOP, "进", "1000.00", "1000.00", "CNY", "转账"],
        ["2026-01-06 10:00:00", A, CARD, "出", "300.00", "700.00", "CNY", "活期转定期"],
        ["2026-01-07 10:00:00", A, SHOP, "出", "20.00", "680.00", "CNY", "消费"],
        ["2026-01-08 10:00:00", A, CARD, "进", "50.00", "730.00", "CNY", "定期转活期"]]


def _get(client, path, **params):
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _card_stated(client, case_id):
    """Another table names the account's card, so CARD is read on A (F34)."""
    return _import(client, case_id, "card.csv", _csv(
        ["交易时间", "本方账号", "本方卡号", "对方账号", "收付标志", "交易金额", "余额", "币种"],
        [["2025-12-01 10:00:00", A, CARD, SHOP, "进", "0.01", "0.01", "CNY"]]))


def _sums(client, case_id, account=A):
    """(count, income, expense, counterparties) of the account's page, checked against the registry."""
    page = _get(client, f"/api/accounts/{account}/profile", case_id=case_id)
    entry = next(item for item in _get(client, "/api/account-registry", case_id=case_id, with_activity=True)["items"]
                 if item["account"] == account)
    assert [page[key] for key in ("cnt", "in_totals", "out_totals")] == [entry[key] for key in ("cnt", "in_totals", "out_totals")]
    money = lambda totals: totals[0]["amount"] if totals else "0.00"
    return (page["cnt"], money(page["in_totals"]), money(page["out_totals"]),
            {item["acct"]: (item["in_amt"], item["out_amt"]) for item in page["top_counterparties"]})


def _drawn(client, case_id, mains=(A,)):
    """The canvas with every record on it: (edges' money, subtotal lines of A)."""
    ids = [int(row["id"]) for row in _get(client, f"/api/v1/cases/{case_id}/flows", granularity="observations", limit=100)["items"]]
    response = client.post("/api/track", json={"case_id": case_id, "canvas_id": 0, "flow_ids": ids})
    assert response.status_code == 200, response.text
    assert "undrawable" not in response.json()
    graph = _get(client, "/api/graph", case_id=case_id, canvas_id=0)
    node = next(node for node in graph["nodes"] if node["account"] == A)
    return ({(edge["source"], edge["target"]): edge["amount_totals"][0]["amount"] for edge in graph["edges"]},
            {line["label"]: (line["cnt"], line["amount_totals"][0]["amount"], line.get("trace_anchors"))
             for line in node.get("terminal_subtotals", ())}, node)


def test_a_move_inside_one_account_counts_once_as_its_ledger_booked_it(client, make_case):
    case_id = make_case("SYN inside one account")
    _import(client, case_id, "book.csv", _csv(FLAGGED, BOOK))
    before = _sums(client, case_id)
    _card_stated(client, case_id)
    # The card's own table adds 0.01 of income; the card is no counterparty of its account.
    assert before[:3] == (4, "1050.00", "320.00") and CARD in before[3]
    assert _sums(client, case_id) == (5, "1050.01", "320.00", {SHOP: ("1000.01", "20.00")})
    edges, lines, node = _drawn(client, case_id)
    assert edges == {(SHOP, A): "1000.01", (A, SHOP): "20.00"}
    assert lines == {"本人账户内划转·转出": (1, "300.00", None), "本人账户内划转·转入": (1, "50.00", None)}
    assert (node["in_totals"][0]["amount"], node["out_totals"][0]["amount"]) == ("1050.01", "320.00")


def test_a_withdrawn_card_statement_takes_the_reading_back(client, database, make_case):
    case_id = make_case("SYN inside, withdrawn")
    _import(client, case_id, "book.csv", _csv(FLAGGED, BOOK))
    before = _sums(client, case_id)
    source, _ = _card_stated(client, case_id)
    assert _sums(client, case_id)[3] == {SHOP: ("1000.01", "20.00")}
    batch = database.q("select batch_id from import_source_operations where case_id=? and source_id=?", [case_id, source["import_id"] if isinstance(source, dict) else source])[0]["batch_id"]
    response = client.delete(f"/api/batches/{batch}", params={"case_id": case_id})
    assert response.status_code == 200, response.text
    assert _sums(client, case_id) == before


@pytest.mark.parametrize("newest_first", [False, True])
def test_a_two_ended_record_takes_its_way_from_the_balance(client, make_case, newest_first):
    """No flag and no own account: the balance beside it says 300 left and 50 came back."""
    case_id = make_case("SYN inside, two-ended")
    rows = [["2026-01-05 10:00:00", SHOP, A, "1000.00", "1000.00", "CNY", "转账"],
            ["2026-01-06 10:00:00", A, A, "300.00", "700.00", "CNY", "活期转定期"],
            ["2026-01-06 11:00:00", A, A, "300.00", "400.00", "CNY", "活期转定期"],
            ["2026-01-08 10:00:00", A, A, "50.00", "450.00", "CNY", "定期转活期"]]
    _import(client, case_id, "two.csv", _csv(TWO_ENDED, rows[::-1] if newest_first else rows))
    assert _sums(client, case_id) == (4, "1050.00", "600.00", {SHOP: ("1000.00", "0.00")})
    assert _get(client, f"/api/v1/cases/{case_id}/stats")["amount_totals"] == [{"currency": "CNY", "amount": "1650.00"}]


def test_a_two_ended_record_with_no_way_stated_is_neither_income_nor_expense(client, database, make_case):
    case_id = make_case("SYN inside, no way")
    _import(client, case_id, "two.csv", _csv([name for name in TWO_ENDED if name != "余额"], [
        ["2026-01-05 10:00:00", SHOP, A, "1000.00", "CNY", "转账"],
        ["2026-01-06 10:00:00", A, A, "300.00", "CNY", "活期转定期"]]))
    assert _sums(client, case_id) == (2, "1000.00", "0.00", {SHOP: ("1000.00", "0.00")})
    flow = next(row for row in _get(client, f"/api/v1/cases/{case_id}/flows", granularity="observations")["items"] if row["amount"] == "300.00")
    edges, lines, node = _drawn(client, case_id)
    assert edges == {(SHOP, A): "1000.00"}
    # Shown on a line of its own whose dot opens the record and says why.
    assert lines == {"本人账户内划转·收付未定": (1, "300.00", [str(flow["id"])])}
    assert (node["in_totals"][0]["amount"], node["out_totals"]) == ("1000.00", [])
    from app import source_ledger
    assert "同一账户" in source_ledger.direction_question_note(case_id, int(flow["id"]))
    assert "1 条本人账户内划转" in source_ledger.direction_question_export_note(0, source_ledger.question_counts(case_id))
    found = _get(client, f"/api/v1/cases/{case_id}/flows", granularity="observations", account=A)["items"]
    assert len(found) == 2


def test_two_numbers_later_read_as_one_account(client, database, make_case):
    """A two-ended record between two numbers; a later table states they are an account and its card."""
    case_id = make_case("SYN inside, merged later")
    _import(client, case_id, "two.csv", _csv(TWO_ENDED, [
        ["2026-01-05 10:00:00", SHOP, A, "1000.00", "1000.00", "CNY", "转账"],
        ["2026-01-06 10:00:00", A, CARD, "300.00", "700.00", "CNY", "活期转定期"]]))
    assert _sums(client, case_id)[:3] == (2, "1000.00", "300.00")
    _card_stated(client, case_id)
    assert _sums(client, case_id) == (3, "1000.01", "300.00", {SHOP: ("1000.01", "0.00")})
    assert database.q("select direction from own_transfers where case_id=?", [case_id]) == [{"direction": "out"}]


def test_an_own_number_left_out_at_import_reads_the_same_way(client, make_case):
    """F80 left the counterparty blank at import; the money was right, the canvas now names what it is."""
    case_id = make_case("SYN inside, own number")
    rows = [[*row[:2], A if row[2] == CARD else row[2], *row[3:]] for row in BOOK]
    _import(client, case_id, "book.csv", _csv([*FLAGGED, "对方户名"], [[*row, "张三"] for row in rows]))
    assert _sums(client, case_id) == (4, "1050.00", "320.00", {SHOP: ("1000.00", "20.00")})
    edges, lines, _ = _drawn(client, case_id)
    assert edges == {(SHOP, A): "1000.00", (A, SHOP): "20.00"}
    assert lines == {"本人账户内划转·转出": (1, "300.00", None), "本人账户内划转·转入": (1, "50.00", None)}


def _fixed(counter, card=CARD):
    """The closed 28-column bank table (原件收 1,050、付 320) in its archive."""
    return archive([("syn/transactions.csv", table("transaction", [transaction(**{
        "交易账号": A, "交易卡号": card, "交易时间": row[0], "收付标志": row[3], "交易金额": row[4], "交易余额": row[5],
        "交易对手账卡号": SHOP if row[2] == SHOP else counter, "交易流水号": f"SYN-{number}", "交易类型": row[7]})
        for number, row in enumerate(BOOK)]))]).getvalue()


@pytest.mark.parametrize("counter,card", [(A, CARD), (CARD, CARD), (A, "")])
def test_the_fixed_bank_table_reads_the_own_number_as_no_counterparty(client, make_case, counter, card):
    case_id = make_case("SYN inside, fixed table")
    _import(client, case_id, "book.zip", _fixed(counter, card))
    assert _sums(client, case_id) == (4, "1050.00", "320.00", {SHOP: ("1000.00", "20.00")})


def test_a_book_an_earlier_version_registered_with_both_ends_alike_needs_no_new_reading(client, database, make_case, monkeypatch):
    """Before F80 the row was stored as its own payer and payee: the page then said 收 1,350、付 370."""
    from app import own_transfers, table_structure_reading
    monkeypatch.setattr(table_structure_reading, "own_counterparty", lambda: False)
    case_id = make_case("SYN inside, stored alike")
    _import(client, case_id, "book.zip", _fixed(A))
    assert database.q("select count(*) n from flows where case_id=? and payer_account=payee_account", [case_id])[0]["n"] == 2
    assert _sums(client, case_id) == (4, "1050.00", "320.00", {SHOP: ("1000.00", "20.00")})
    # Opening the library states the same ways again.
    kept = "select * from own_transfers order by flow_id"
    before = database.q(kept)
    own_transfers.refresh(database.con())
    assert database.q(kept) == before and [row["direction"] for row in before] == ["out", "in"]
    # The original's own words stay as they were written.
    assert {row["raw_payee_account"] for row in database.q("select raw_payee_account from effective_flows where case_id=? and own_transfer is not null", [case_id])} == {A}


def test_the_page_the_export_and_the_agent_state_the_same_sums(client, make_case):
    from app.services import case_database
    case_id = make_case("SYN inside, every reader")
    _import(client, case_id, "book.csv", _csv(FLAGGED, BOOK))
    _card_stated(client, case_id)
    page = _get(client, "/api/account-registry/profile", case_id=case_id, account=A)
    assert (page["cnt"], page["in_totals"][0]["amount"], page["out_totals"][0]["amount"]) == (5, "1050.01", "320.00")
    assert [item["acct"] for item in page["top_counterparties"]] == [SHOP]
    _drawn(client, case_id)
    response = client.get("/api/export/tracked.xlsx", params={"case_id": case_id, "canvas_id": 0})
    assert response.status_code == 200, response.text
    sheet = pd.read_excel(io.BytesIO(response.content), sheet_name="追踪流水", dtype=str).fillna("")
    sums = lambda column: sum(map(Decimal, sheet.loc[sheet[column] == A, "交易金额"]))
    assert (sums("收款账号"), sums("付款账号")) == (Decimal("1050.01"), Decimal("320.00"))
    assert sorted(sheet["本人账户内划转"]) == ["", "", "", "转入", "转出"]
    snap = case_database.snapshot(case_id)
    try:
        text = case_database.query(snap, "select way,sum(cast(amount as decimal(18,2))) total from ledger_rows group by way order by way")
        peers = case_database.query(snap, "select distinct peer_name,peer_account from ledger_rows where peer_name='本人账户内划转'")
    finally:
        case_database.release(case_id)
    assert "1050.01" in str(text) and "320.00" in str(text), text
    assert "本人账户内划转" in str(peers) and CARD not in str(peers) and A not in str(peers)
