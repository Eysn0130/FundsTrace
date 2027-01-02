"""Moves inside one account: a term deposit or a wealth product bought from the current part of the same
account, written under the account's own number or its card's. Each such record is one posting of that
account and counts once, the way the account booked it. Synthetic data only.

The expected sums are the originals' own columns, added by hand beside each table."""
from decimal import Decimal
import io
import time

import pandas as pd
import pytest

import playback_frames
from package_formats import without_cells
from test_canvas_playback import counted_in_memory  # noqa: F401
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
    rows = [["2026-01-04 10:00:00", SHOP, A, "5.00", "5.00", "CNY", "转账"],
            ["2026-01-05 10:00:00", SHOP, A, "995.00", "1000.00", "CNY", "转账"],
            ["2026-01-06 10:00:00", A, A, "300.00", "700.00", "CNY", "活期转定期"],
            ["2026-01-06 11:00:00", A, A, "300.00", "400.00", "CNY", "活期转定期"],
            ["2026-01-08 10:00:00", A, A, "50.00", "450.00", "CNY", "定期转活期"]]
    _import(client, case_id, "two.csv", _csv(TWO_ENDED, rows[::-1] if newest_first else rows))
    assert _sums(client, case_id) == (5, "1050.00", "600.00", {SHOP: ("1000.00", "0.00")})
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
    # The dot opens the account's records around it, and the record says why.
    opened = _get(client, f"/api/context/{flow['id']}", case_id=case_id, review=True)
    assert (opened["account"], opened["total"], len(opened["rows"])) == (A, 2, 2)
    record = client.get(f"/api/context/{flow['id']}/record/{flow['id']}", params={"case_id": case_id},
                        headers={"X-FundsTrace-Review": opened["review"]["token"]})
    assert record.status_code == 200 and "付款方与收款方是同一账户" in record.json()["message"], record.text
    assert "1 条本人账户内划转" in source_ledger.question_export_note(case_id)
    found = _get(client, f"/api/v1/cases/{case_id}/flows", granularity="observations", account=A)["items"]
    assert len(found) == 2


def test_two_numbers_later_read_as_one_account(client, database, make_case):
    """A two-ended record between two numbers; a later table states they are an account and its card."""
    case_id = make_case("SYN inside, merged later")
    _import(client, case_id, "two.csv", _csv(TWO_ENDED, [
        ["2026-01-05 10:00:00", SHOP, A, "1000.00", "1000.00", "CNY", "转账"],
        ["2026-01-06 10:00:00", A, SHOP, "20.00", "980.00", "CNY", "消费"],
        ["2026-01-07 10:00:00", A, CARD, "300.00", "680.00", "CNY", "活期转定期"]]))
    assert _sums(client, case_id)[:3] == (3, "1000.00", "320.00")
    _card_stated(client, case_id)
    assert _sums(client, case_id) == (4, "1000.01", "320.00", {SHOP: ("1000.01", "20.00")})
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


SPELLED = ["交易时间", "本方账号", "本方卡号", "对方账号", "对方卡号", "收付标志", "交易金额", "余额", "币种"]


@pytest.mark.parametrize("nothing", ["", "-", "无", "****", "6217****9999"], ids=["blank", "dash", "word", "stars", "masked"])
@pytest.mark.parametrize("own_card,account,card", [
    (None, None, "6222000055550005"), (CARD, None, "6222000055550005"), (None, "6222000055550005", None), (None, None, None), (CARD, None, None)],
    ids=["other card alone", "own card stated", "other account alone", "nobody", "nobody, own card stated"])
def test_two_cells_that_name_nothing_are_not_one_number(client, database, make_case, nothing, own_card, account, card):
    """The payment keeps the party its row names, by either number, whichever cells beside it name nothing."""
    from test_mirror_pending_groups import export_import
    case_id, own = make_case("SYN blank beside blank"), "6222000033330003"
    cells = [own, *(nothing if value is None else value for value in (own_card, account, card))]
    _import(client, case_id, "book.csv", _csv(SPELLED, [
        ["2026-01-05 10:00:00", *cells, "出", "300.00", "700.00", "CNY"],
        ["2026-01-06 10:00:00", own, CARD, "6222000044440004", "", "进", "20.00", "720.00", "CNY"]]))
    assert _found(database, case_id) == []
    count, income, expense, parties = sums = _sums(client, case_id, own)
    # A number masked in part names a party of its own (F85: 单独成点) where no card beside it is written whole.
    party = account or card or (next(number for number in parties if number.startswith(nothing + "·")) if nothing.endswith("9999") else None)
    paid = {party: ("0.00", "300.00")} if party else {}
    assert (count, income, expense) == (2, "20.00", "300.00")
    assert {number: money for number, money in parties.items() if number} == {**paid, "6222000044440004": ("20.00", "0.00")}
    _, restored = export_import(client, case_id)
    assert (_found(database, restored), _sums(client, restored, own)) == ([], sums)


@pytest.mark.parametrize("nothing", ["", "-"], ids=["blank", "dash"])
def test_a_row_of_a_card_alone_keeps_the_party_it_names_by_a_card_alone(client, database, make_case, nothing):
    from test_mirror_pending_groups import export_import
    case_id, other = make_case("SYN two cards, no account"), "6222000055550005"
    _import(client, case_id, "book.csv", _csv(SPELLED, [
        ["2026-01-05 10:00:00", nothing, CARD, nothing, other, "出", "300.00", "700.00", "CNY"],
        ["2026-01-06 10:00:00", nothing, CARD, nothing, CARD, "进", "50.00", "750.00", "CNY"]]))
    for read in (case_id, export_import(client, case_id)[1]):
        assert _found(database, read) == [("in", True)]
        assert _sums(client, read, CARD) == (2, "50.00", "300.00", {other: ("0.00", "300.00")})


@pytest.mark.parametrize("card", [CARD + "_1", CARD + "/001"])
@pytest.mark.parametrize("fixed", [False, True], ids=["csv", "bank table"])
def test_an_own_card_with_a_suffix_that_two_accounts_share_is_no_counterparty(client, database, make_case, card, fixed):
    from test_mirror_pending_groups import export_import
    case_id = make_case("SYN shared card with a suffix")
    rows = [("2026-01-05 10:00:00", A, SHOP, "进", "1000.00", "1000.00"), ("2026-01-06 10:00:00", A, card, "出", "300.00", "700.00"),
            ("2026-01-07 10:00:00", B, SHOP, "进", "5.00", "5.00")]
    if fixed:
        content = archive([("syn/transactions.csv", table("transaction", [transaction(**{
            "交易账号": own, "交易卡号": card, "交易时间": at, "收付标志": way, "交易金额": amount, "交易余额": balance,
            "交易对手账卡号": counter, "交易流水号": f"SYN-{number}", "交易类型": "活期转定期" if counter == card else "转账"})
            for number, (at, own, counter, way, amount, balance) in enumerate(rows)]))]).getvalue()
    else:
        content = _csv(SPELLED, [[at, own, card, counter, "", way, amount, balance, "CNY"] for at, own, counter, way, amount, balance in rows])
    _import(client, case_id, "book.zip" if fixed else "book.csv", content)
    for read in (case_id, export_import(client, case_id)[1]):
        assert [way for way, _ in _found(database, read)] == ["out"]
        assert _sums(client, read) == (2, "1000.00", "300.00", {SHOP: ("1000.00", "0.00")})


def test_an_own_number_spelled_otherwise_is_no_counterparty_before_and_after_a_restore(client, database, make_case):
    """The import leaves the number out however it is spelled; each record stays one posting of the account."""
    from test_mirror_pending_groups import export_import
    case_id, own = make_case("SYN own number spelled otherwise"), "6222000033330003"
    _import(client, case_id, "book.csv", _csv(SPELLED, [
        ["2026-01-05 10:00:00", own, CARD, "6222 0000 3333 0003", "", "出", "300.00", "700.00", "CNY"],
        ["2026-01-06 10:00:00", own, CARD, "'" + own, "", "进", "50.00", "750.00", "CNY"],
        ["2026-01-07 10:00:00", own, CARD, "6222000044440004", "", "出", "20.00", "730.00", "CNY"]]))
    found = _found(database, case_id)
    assert found == [("out", True), ("in", True)]
    assert _sums(client, case_id, own) == (3, "50.00", "320.00", {"6222000044440004": ("0.00", "20.00")})
    _, restored = export_import(client, case_id)
    assert (_found(database, restored), _sums(client, restored, own)) == (found, _sums(client, case_id, own))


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
    with database._lock:
        own_transfers._find(database.con())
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


R300, R400 = "300.00", "400.00"


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("rows", [
    # One second, two equal moves: read upwards the first would be income.
    [["2026-01-06 10:00:00", A, A, R300, "700.00"], ["2026-01-06 10:00:00", A, A, R300, R400]],
    # Dates alone, then a payment.
    [["2026-01-06", A, A, R300, "700.00"], ["2026-01-06", A, SHOP, R300, R400]],
    # The row before is another account's.
    [["2026-01-05 10:00:00", SHOP, B, "9.00", "9.00"], ["2026-01-06 10:00:00", A, A, R300, "700.00"],
     ["2026-01-06 10:00:00", A, A, R300, R400]],
    # A balance of the payer's, 0.00, that 300.00 would seem to raise.
    [["2026-01-05 10:00:00", B, A, "600.00", "0.00"], ["2026-01-06 10:00:00", A, A, R300, "300.00"]],
    # Newest day first, each day oldest first: three equal moves out read as three in.
    [["2026-01-06", A, A, R300, "100.00"], ["2026-01-06", A, A, R300, R400], ["2026-01-06", A, A, R300, "700.00"],
     ["2026-01-07", A, SHOP, "20.00", "80.00"]],
    # One day written against the order of the table.
    [["2026-01-05", SHOP, A, "700.00", "700.00"], ["2026-01-06", A, A, R300, R400], ["2026-01-06", A, A, R300, "700.00"],
     ["2026-01-06", SHOP, A, R300, "1000.00"], ["2026-01-07", A, SHOP, "20.00", "380.00"]],
    # Two rows of one day after a proven run: 600.00 came first, so 300.00 left, though it reads as if it came.
    [["2026-01-04", SHOP, A, "400.00", "400.00"], ["2026-01-05", SHOP, A, "600.00", "1000.00"],
     ["2026-01-06", A, A, R300, "1300.00"], ["2026-01-06", SHOP, A, "600.00", "1600.00"]],
    # The payer's balances: the fitting payment comes after, never before.
    [["2026-01-05", B, A, "600.00", "0.00"], ["2026-01-06", A, A, R300, "300.00"], ["2026-01-07", A, SHOP, "100.00", "200.00"]],
    # A debt: the known payments raise the balance.
    [["2026-01-01", A, SHOP, "50.00", "50.00"], ["2026-01-02", A, SHOP, "100.00", "150.00"], ["2026-01-03", A, A, R300, "450.00"],
     ["2026-01-04", A, A, R300, "750.00"], ["2026-01-05", A, SHOP, "100.00", "850.00"]],
])
def test_a_balance_that_proves_nothing_decides_nothing(client, database, make_case, rows, newest_first):
    case_id = make_case("SYN inside, unproved balance")
    rows = [[*row, "CNY", "活期转定期"] for row in rows]
    _import(client, case_id, "two.csv", _csv(TWO_ENDED, rows[::-1] if newest_first else rows))
    ways = {row["direction"] for row in database.q("select direction from own_transfers where case_id=?", [case_id])}
    assert ways and "in" not in ways


def test_an_unsettled_move_alone_on_the_canvas_keeps_its_account(client, make_case):
    case_id = make_case("SYN inside, alone")
    _import(client, case_id, "two.csv", _csv([name for name in TWO_ENDED if name != "余额"], [
        ["2026-01-05 10:00:00", SHOP, A, "1000.00", "CNY", "转账"],
        ["2026-01-06 10:00:00", A, A, "300.00", "CNY", "活期转定期"]]))
    flows = {row["amount"]: int(row["id"]) for row in _get(client, f"/api/v1/cases/{case_id}/flows", granularity="observations")["items"]}
    label = "本人账户内划转·收付未定"
    line = lambda graph: [(node["account"], [item["label"] for item in node.get("terminal_subtotals", ())]) for node in graph["nodes"]]
    assert client.post("/api/track", json={"case_id": case_id, "canvas_id": 0, "flow_ids": [flows["300.00"]]}).status_code == 200
    assert line(_get(client, "/api/graph", case_id=case_id, canvas_id=0)) == [(A, [label])]
    assert client.post("/api/track", json={"case_id": case_id, "canvas_id": 0, "flow_ids": [flows["1000.00"]]}).status_code == 200
    seen = client.post("/api/graph/view", json={"case_id": case_id, "scope": "visible", "visible_accounts": [A, SHOP],
                                                "visible_edges": [{"source": SHOP, "target": A}]})
    assert seen.status_code == 200, seen.text
    assert sorted(line(seen.json())) == [(A, [label]), (SHOP, [])]


def test_an_unsettled_move_that_changes_is_followed_a_day_around(client, database, make_case):
    """Its way unknown, it bears on the steps near it as another ledger's record does, also when an answer changed it."""
    from datetime import timedelta
    from app.services import tracing
    case_id = make_case("SYN inside, followed")
    _import(client, case_id, "two.csv", _csv([name for name in TWO_ENDED if name != "余额"], [
        ["2026-01-05 10:00:00", SHOP, A, "1000.00", "CNY", "转账"], ["2026-01-06 10:00:00", A, A, "300.00", "CNY", "活期转定期"]]))
    assert client.post("/api/main-accounts", json={"case_id": case_id, "account": A, "name": "甲"}).status_code == 200
    with database.transaction():
        watched = tracing.watch(case_id)
        database.x("update flow_sources set disposition='duplicate' where case_id=?", [case_id])
        changed, _ = tracing._differ(case_id, watched)
        tracing.unwatch()
    assert {(frozenset(item["accounts"]), item.get("slack")) for item in changed} == {
        (frozenset({SHOP, A}), None), (frozenset({A}), timedelta(days=1))}


def test_another_partys_name_beside_the_own_number_stays(client, make_case):
    """Banks also write the own number for purchases, cash and interest: those keep the reading they had."""
    from app.services import case_database
    case_id = make_case("SYN inside, a name beside")
    _import(client, case_id, "book.csv", _csv(
        ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "交易类型"], [
            ["2026-01-05 10:00:00", A, "张三", SHOP, "某公司", "进", "1000.00", "1000.00", "CNY", "转账"],
            ["2026-01-06 10:00:00", A, "张三", A, "李四商贸", "出", "300.00", "700.00", "CNY", "消费"],
            ["2026-01-07 10:00:00", A, "张三", A, "", "出", "100.00", "600.00", "CNY", "ATM取现"],
            ["2026-01-08 10:00:00", A, "张三", A, "张三", "出", "50.00", "550.00", "CNY", "活期转定期"]]))
    assert _sums(client, case_id) == (4, "1000.00", "450.00", {SHOP: ("1000.00", "0.00")})
    edges, lines, _ = _drawn(client, case_id)
    assert sorted(edges.values()) == ["1000.00", "300.00"]
    assert lines == {"取现": (1, "100.00", None), "本人账户内划转·转出": (1, "50.00", None)}
    snap = case_database.snapshot(case_id)
    try:
        rows = case_database.query(snap, "select amount,peer_name from ledger_rows where way='出' order by amount").rows
    finally:
        case_database.release(case_id)
    assert [(str(amount), name) for amount, name in rows] == [("50.00", "本人账户内划转"), ("100.00", ""), ("300.00", "李四商贸")]


def test_an_answer_that_makes_a_card_the_accounts_is_read_at_once(client, database, make_case):
    import test_card_account_alias as alias
    case_id = make_case("SYN inside, alias by answer")
    alias.register(client, case_id, alias.PAYER)
    alias.register(client, case_id, alias._payee(card=False))
    alias.track_all(client, case_id)
    [group] = _get(client, "/api/graph", case_id=case_id)["mirror_pending"]
    _import(client, case_id, "two.csv", _csv(TWO_ENDED, [
        ["2027-01-05 10:00:00", SHOP, alias.LI, "900.00", "900.00", "CNY", "转账"],
        ["2027-01-06 10:00:00", alias.LI, SHOP, "20.00", "880.00", "CNY", "消费"],
        ["2027-01-07 10:00:00", alias.LI, alias.CARD, "300.00", "580.00", "CNY", "活期转定期"]]))
    ways = lambda: database.q("select direction from own_transfers where case_id=?", [case_id])
    assert ways() == []
    response = alias._answer(client, case_id, "same", group)
    assert response.status_code == 200, response.text
    assert ways() == [{"direction": "out"}]


def test_the_report_of_a_file_names_no_blank_account(client, database, make_case):
    from test_counterparty_terminals import complete, preview
    case_id = make_case("SYN inside, file report")
    view = preview(client, case_id, _csv(TWO_ENDED, [
        ["2026-01-05 10:00:00", SHOP, A, "1000.00", "1000.00", "CNY", "转账"],
        ["2026-01-06 10:00:00", A, SHOP, "20.00", "980.00", "CNY", "消费"],
        ["2026-01-07 10:00:00", A, A, "300.00", "680.00", "CNY", "活期转定期"]]), "two.csv")
    assert complete(client, case_id, view)["stage"] == "done"
    response = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/report", params={
        "member_path": database.q("select member_path from import_members where case_id=?", [case_id])[0]["member_path"]})
    assert response.status_code == 200, response.text
    accounts = {row["account"]: (row["in_amount"], row["out_amount"]) for row in response.json()["accounts"]["items"]}
    assert accounts == {A: ("1000.00", "320.00"), SHOP: ("20.00", "1000.00")}


def test_a_card_two_accounts_share_is_still_no_counterparty_of_its_own_row(client, database, make_case, monkeypatch):
    """The row itself writes CARD as A's card and as the counterparty; another row binds it to B, so no alias stands."""
    from app import table_structure_reading
    case_id = make_case("SYN inside, shared card")
    _import(client, case_id, "b.csv", _csv(
        ["交易时间", "本方账号", "本方卡号", "对方账号", "收付标志", "交易金额", "余额", "币种"],
        [["2025-12-01 10:00:00", B, CARD, SHOP, "进", "1.00", "1.00", "CNY"]]))
    monkeypatch.setattr(table_structure_reading, "own_counterparty", lambda: False)
    _import(client, case_id, "book.zip", _fixed(CARD))
    assert database.q("select count(*) n from flows where case_id=? and payee_account=?", [case_id, CARD])[0]["n"] == 1
    assert _sums(client, case_id) == (4, "1050.00", "320.00", {SHOP: ("1000.00", "20.00")})


@pytest.mark.parametrize("newest_first", [False, True])
def test_a_row_that_is_not_counted_breaks_the_balance_run(client, database, make_case, newest_first):
    """600.00 left on the unread row and 300.00 came back: read across it, 300.00 would seem to leave."""
    case_id = make_case("SYN inside, unread row")
    rows = [["2026-01-01 10:00:00", SHOP, A, "500.00", "500.00", "CNY", "转账"],
            ["2026-01-02 10:00:00", SHOP, A, "500.00", "1000.00", "CNY", "转账"],
            ["2026-01-03 10:00:00", A, SHOP, "六百", "400.00", "CNY", "转账"],
            ["2026-01-04 10:00:00", A, A, "300.00", "700.00", "CNY", "定期转活期"],
            ["2026-01-05 10:00:00", A, SHOP, "20.00", "680.00", "CNY", "消费"]]
    _import(client, case_id, "two.csv", _csv(TWO_ENDED, rows[::-1] if newest_first else rows))
    assert database.q("select direction from own_transfers where case_id=?", [case_id]) == [{"direction": "unknown"}]


@pytest.mark.parametrize("stated_twice", [False, True])
def test_a_withdrawal_that_moves_the_card_moves_the_reading(client, database, make_case, stated_twice):
    """The card's owner follows from the sources that stand: b2 binds CARD to B too, or alone binds it to A."""
    case_id = make_case("SYN inside, withdrawn binding")
    head = ["交易时间", "本方账号", "本方卡号", "对方账号", "收付标志", "交易金额", "余额", "币种", "交易流水号"]
    owner = A if stated_twice else B
    row = ["2026-02-01 10:00:00", owner, CARD, SHOP, "进", "77.00", "77.00", "CNY", "SYN-77"]
    _import(client, case_id, "a.csv", _csv(FLAGGED, BOOK))
    if not stated_twice:
        _card_stated(client, case_id)
    without = [index for index, name in enumerate(head) if name != "本方卡号"]
    _import(client, case_id, "b1.csv", _csv([head[index] for index in without], [[row[index] for index in without]]))
    _import(client, case_id, "b2.csv", _csv(head, [row]))
    batch = str(database.q("""select o.batch_id from import_source_operations o join import_sources s using(case_id,source_id)
        where case_id=? and s.filename='b2.csv'""", [case_id])[0]["batch_id"])
    response = client.delete(f"/api/batches/{batch}", params={"case_id": case_id})
    assert response.status_code == 200, response.text
    kept = _sums(client, case_id)
    assert (CARD in kept[3], A in kept[3]) == (stated_twice, False)
    if not stated_twice:
        assert kept == (5, "1050.01", "320.00", {SHOP: ("1000.01", "20.00")})
    from app import own_transfers
    with database._lock:
        assert own_transfers._find(database.con(), case_id) is False


def test_cells_an_upgrade_writes_in_place_are_read_at_once(client, database, make_case, monkeypatch, tmp_path):
    from app import table_structure_reading
    from app.services import upgrade_reread
    case_id = make_case("SYN inside, cells later")
    monkeypatch.setattr(table_structure_reading, "own_counterparty", lambda: False)
    _import(client, case_id, "book.zip", _fixed(CARD))
    cells = tmp_path / "cells.parquet"
    columns = ",".join(upgrade_reread._IDENTITY_COLUMNS)
    database.con().execute(f"copy (select source_id,{columns} from import_identity_cells where case_id={int(case_id)}) to '{cells}' (format parquet)")
    database.x("delete from import_identity_cells where case_id=?", [case_id])
    database.x("delete from flow_source_cards where case_id=?", [case_id])
    database.x("delete from card_accounts where case_id=?", [case_id])
    # A library written before the reading noted the way of such a row on its record.
    database.x("""update import_records set details_json=json_merge_patch(details_json,'{"own_account_direction":null}')
        where case_id=? and contains(details_json,'"own_account_direction"')""", [case_id])
    from app import own_transfers
    with database._lock:
        own_transfers.refresh(database.con(), case_id)
    assert CARD in _sums(client, case_id)[3]
    with database.transaction():
        upgrade_reread._mark_read(int(case_id), [], (), cells)
    assert _sums(client, case_id) == (4, "1050.00", "320.00", {SHOP: ("1000.00", "20.00")})


def test_the_canvas_its_window_and_the_relation_sums_state_what_the_account_page_states(client, make_case, counted_in_memory):
    """The own holder's name beside the own number makes no leaf anywhere; a move with no way stands on the account."""
    from app import canvas_totals
    case_id = make_case("SYN inside, every canvas figure")
    head = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "交易类型"]
    _import(client, case_id, "book.csv", _csv(head, [[row[0], A, "合成赵一", row[2], "合成赵一" if row[2] == CARD else "合成店铺", *row[3:]]
                                                    for row in BOOK]))
    _card_stated(client, case_id)
    _import(client, case_id, "two.csv", _csv([name for name in TWO_ENDED if name != "余额"], [
        ["2026-01-09 10:00:00", A, A, "7.00", "CNY", "活期转定期"]]))
    assert _sums(client, case_id) == (6, "1050.01", "320.00", {SHOP: ("1000.01", "20.00")})
    _, lines, drawn = _drawn(client, case_id)
    assert {label: line[:2] for label, line in lines.items()} == {
        "本人账户内划转·转出": (1, "300.00"), "本人账户内划转·转入": (1, "50.00"), "本人账户内划转·收付未定": (1, "7.00")}
    # Relation by relation: 1,000.01 and 50.00 in, 20.00 and 300.00 out, 7.00 on neither side.
    for canvas_id in (None, 0):
        sums = {(row["payer"], row["payee"]): row["total"] for row in canvas_totals.all_relation_totals(int(case_id), canvas_id=canvas_id)}
        assert sums == {(SHOP, A): "1000.01", (A, SHOP): "20.00", (A, None): "300.00", (None, A): "50.00", (None, None): "7.00"}
    window = {"case_id": int(case_id), "canvas_id": 0}
    for scope in ({}, {"scope": "visible", "visible_accounts": [A, SHOP],
                       "visible_edges": [{"source": SHOP, "target": A}, {"source": A, "target": SHOP}]}):
        response = client.post("/api/canvas/investigation/time", json={**window, **scope})
        assert response.status_code == 200, response.text
        shown = response.json()
        assert {node["account"] for node in shown["nodes"]} == {A, SHOP}
        node = next(node for node in shown["nodes"] if node["account"] == A)
        assert [node[key] for key in ("in_totals", "out_totals", "terminal_subtotals")] == [
            drawn[key] for key in ("in_totals", "out_totals", "terminal_subtotals")]
        assert (shown["summary"]["selected_count"], shown["summary"]["excluded_non_graphable_count"]) == (6, 0)
        # Played back, every moment states what it states read on its own.
        for point in shown["timeline"]:
            read = playback_frames.view if scope else playback_frames.read
            assert read(client, {**window, **scope, "until": point["time"]}).status_code == 200
            assert counted_in_memory[-1] is not None
    last = client.post("/api/canvas/investigation/frame", json={**window, "until": shown["timeline"][-1]["time"]}).json()
    assert next(item for item in last["nodes"] if item["account"] == A)["terminal_subtotals"] == drawn["terminal_subtotals"]


def _alike(rows, head=FLAGGED):
    """A bank table of A whose counterparty cell bears A itself, as kept before F80: both ends are A."""
    return _csv(head, [[row[0], A, SHOP if row[1] == SHOP else A, *row[2:]] for row in rows])


OTHER_CARD = "6222000011110002"
OPENED = ["2026-01-05 10:00:00", SHOP, "进", "1000.00", "1000.00", "CNY", "转账"]
SIGNED = ["交易时间", "本方账号", "对方账号", "带符号交易金额", "币种"]
# (table, whole income, whole expense) worked out by hand from the balances or the declared signs.
STORED_ALIKE = {
    # 733 = 1,000 + 50 + 10 - 300 - 20 - 7; two rows share a second.
    "out-minus": (_alike([OPENED, ["2026-01-06 10:00:00", A, "出", "300.00", "700.00", "CNY", "转账"],
                          ["2026-01-07 10:00:00", SHOP, "出", "20.00", "680.00", "CNY", "消费"],
                          ["2026-01-08 10:00:00", A, "出", "-50.00", "730.00", "CNY", "转账"],
                          ["2026-01-08 10:00:00", SHOP, "出", "7.00", "723.00", "CNY", "消费"],
                          ["2026-01-09 10:00:00", SHOP, "进", "10.00", "733.00", "CNY", "转账"]]), "1060.00", "327.00"),
    # 1,233 = 1,000 + 300 + 10 - 20 - 7 - 50: beside 进 the minus is money out.
    "in-minus": (_alike([OPENED, ["2026-01-06 10:00:00", SHOP, "进", "300.00", "1300.00", "CNY", "转账"],
                         ["2026-01-07 10:00:00", SHOP, "出", "20.00", "1280.00", "CNY", "消费"],
                         ["2026-01-08 10:00:00", SHOP, "出", "7.00", "1223.00", "CNY", "消费"],
                         ["2026-01-08 10:00:00", A, "进", "-50.00", "1230.00", "CNY", "转账"],
                         ["2026-01-09 10:00:00", SHOP, "进", "10.00", "1233.00", "CNY", "转账"]]), "1310.00", "77.00"),
    "signs": (_alike([["2026-01-05 10:00:00", SHOP, "1000.00", "CNY"], ["2026-01-06 10:00:00", A, "-300.00", "CNY"],
                      ["2026-01-07 10:00:00", SHOP, "-20.00", "CNY"], ["2026-01-08 10:00:00", A, "50.00", "CNY"]], SIGNED),
              "1050.00", "320.00"),
    "trailing-minus": (_alike([["2026-01-05 10:00:00", SHOP, "1000.00", "CNY"], ["2026-01-06 10:00:00", A, "300.00-", "CNY"],
                               ["2026-01-07 10:00:00", SHOP, "-20.00", "CNY"]], SIGNED), "1000.00", "320.00"),
    "declared-reverse": (_csv(["交易时间", "本方账号", "对方账号", "交易金额", "币种", "金额说明"],
                              [["2026-01-05 10:00:00", A, SHOP, "-1000.00", "CNY", "本表交易金额正数表示本方支出，绝对值为元；负数表示本方收入。"],
                               ["2026-01-06 10:00:00", A, A, "300.00", "CNY", ""], ["2026-01-07 10:00:00", A, A, "-40.00", "CNY", ""],
                               ["2026-01-08 10:00:00", A, SHOP, "20.00", "CNY", ""]]), "1040.00", "320.00"),
    # Two cards of one account, each with its own balance: 900 - 50 = 850, though the words say 退款.
    "two-cards": (_csv(["交易时间", "本方账号", "本方卡号", "对方账号", "交易金额", "余额", "币种", "摘要"],
                       [["2026-01-05 10:00:00", A, CARD, SHOP, "-100.00", "900.00", "CNY", "消费"],
                        ["2026-01-05 11:00:00", A, OTHER_CARD, SHOP, "-100.00", "4900.00", "CNY", "消费"],
                        ["2026-01-06 10:00:00", A, CARD, A, "-50.00", "850.00", "CNY", "退款"],
                        ["2026-01-06 11:00:00", A, OTHER_CARD, SHOP, "-30.00", "4870.00", "CNY", "消费"],
                        ["2026-01-07 10:00:00", A, CARD, SHOP, "-10.00", "840.00", "CNY", "消费"]]), None, "290.00")}


@pytest.mark.parametrize("name", STORED_ALIKE)
def test_a_row_stored_alike_counts_the_way_the_import_read_it(client, database, make_case, monkeypatch, name):
    """A member read by its own rules keeps the own number in the counterparty cell; it adds up like any other table."""
    from app import table_structure_reading
    raw, income, expense = STORED_ALIKE[name]
    plain, alike = make_case("SYN inside, plain"), make_case("SYN inside, alike")
    _import(client, plain, "book.csv", raw)
    monkeypatch.setattr(table_structure_reading, "own_counterparty", lambda: False)
    _import(client, alike, "book.csv", raw)
    assert database.q("select count(*) n from flows where case_id=? and payer_account=payee_account", [alike])[0]["n"]
    assert _sums(client, alike) == _sums(client, plain) and _sums(client, alike)[2] == expense
    assert income is None or _sums(client, alike)[1] == income


def test_a_restored_row_stored_alike_keeps_the_way_it_was_read(client, database, make_case, monkeypatch):
    from app import table_structure_reading
    from test_mirror_pending_groups import export_import
    case_id = make_case("SYN inside, alike restored")
    monkeypatch.setattr(table_structure_reading, "own_counterparty", lambda: False)
    _import(client, case_id, "book.csv", STORED_ALIKE["in-minus"][0])
    _, restored = export_import(client, case_id)
    assert _sums(client, restored) == _sums(client, case_id) and _sums(client, restored)[1:3] == ("1310.00", "77.00")


NAMED = ["交易时间", "本方账号", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种"]
JIA = [["2026-01-05 10:00:00", A, SHOP, "乙", "进", "1000.00", "1000.00", "CNY"],
       ["2026-01-06 10:00:00", A, A, "甲", "出", "300.00", "700.00", "CNY"],
       ["2026-01-08 10:00:00", A, A, "甲", "进", "50.00", "750.00", "CNY"]]


def _found(database, case_id):
    return [(row["direction"], row["own"]) for row in database.q(
        "select direction,own from own_transfers where case_id=? order by flow_id", [case_id])]


@pytest.mark.parametrize("raw", [_csv(FLAGGED, BOOK), _csv(FLAGGED, [[*row[:2], A if row[2] == CARD else row[2], *row[3:]] for row in BOOK]),
                                 _fixed(CARD)], ids=["card", "account", "fixed"])
def test_a_restored_case_states_the_same_moves(client, database, make_case, raw):
    from test_mirror_pending_groups import export_import
    case_id = make_case("SYN inside, restored")
    _import(client, case_id, "book.zip" if raw[:2] == b"PK" else "book.csv", raw)
    if raw[:2] != b"PK":
        _card_stated(client, case_id)
    found, sums, drawn = _found(database, case_id), _sums(client, case_id), _drawn(client, case_id)[:2]
    assert found == [("out", True), ("in", True)]
    content, restored = export_import(client, case_id)
    former = client.post("/api/cases/import", files={"file": ("former.fundcase", without_cells(content))}).json()["case_id"]
    kept = [database.q("select count(*) n from import_identity_cells where case_id=?", [case])[0]["n"] for case in (case_id, restored, former)]
    assert kept[0] == kept[1] > 0 == kept[2]
    for case in (restored, former):
        assert (_found(database, case), _sums(client, case), _drawn(client, case)[:2]) == (found, sums, drawn)


def test_a_main_account_that_names_the_holder_is_read_at_once(client, database, make_case):
    """甲 is another party's name until the main account says A is 甲's."""
    case_id = make_case("SYN inside, main account")
    _import(client, case_id, "book.csv", _csv(NAMED, JIA))
    revision = lambda: database.q("select revision from analysis_state where case_id=?", [case_id])[0]["revision"]
    assert _found(database, case_id) == [("out", False), ("in", False)]
    before = revision()
    body = {"case_id": case_id, "account": A, "name": "甲"}
    assert client.post("/api/main-accounts", json=body).status_code == 200
    assert _found(database, case_id) == [("out", True), ("in", True)] and revision() != before
    before = revision()
    assert client.request("DELETE", "/api/main-accounts", json={"case_id": case_id, "account": A}).status_code == 200
    assert _found(database, case_id) == [("out", False), ("in", False)] and revision() != before


def test_a_card_marked_before_a_table_says_whose_it_is_names_the_holder(client, database, make_case):
    case_id = make_case("SYN inside, card marked first")
    _import(client, case_id, "book.csv", _csv(NAMED, [*JIA, ["2026-01-09 10:00:00", A, CARD, "甲", "出", "5.00", "745.00", "CNY"]]))
    body = {"case_id": case_id, "account": CARD, "name": "甲"}
    assert client.post("/api/main-accounts", json=body).status_code == 200
    assert _found(database, case_id) == [("out", False), ("in", False)]
    _card_stated(client, case_id)
    assert _found(database, case_id) == [("out", True), ("in", True), ("out", True)]


def _holders(*entries):
    """账户资料表 of the number A: (bank, card, holder) each."""
    from test_folder_evidence import account
    return "syn/账户.csv", table("account", [account(A, card, bank=bank, **{"账户开户名称": holder}) for bank, card, holder in entries])


BANK = "Synthetic bank"


@pytest.mark.parametrize("entries,own", [
    ([(BANK, CARD, "甲")], True), ([(BANK, CARD, "丙")], False),
    # The number at the account's own bank is 丙's; the entry without a bank never says otherwise.
    ([(BANK, CARD, "丙"), ("", OTHER_CARD, "甲")], False)])
@pytest.mark.parametrize("apart", [False, True])
def test_the_account_table_names_the_holder(client, database, make_case, entries, own, apart):
    """The fixed bank table has no column for the own name; 账户资料表, in the same folder or sent later, has."""
    from test_folder_evidence import accepted
    case_id = make_case("SYN inside, account table")
    book = "syn/流水.csv", table("transaction", [transaction(**{
        "交易账号": A, "交易卡号": CARD, "交易时间": row[0], "收付标志": row[4], "交易金额": row[5], "交易余额": row[6],
        "交易对手账卡号": row[2], "对手户名": row[3], "交易流水号": f"SYN-{number}"}) for number, row in enumerate(JIA)])
    for files in ([book], [_holders(*entries)]) if apart else ([book, _holders(*entries)],):
        accepted(client, case_id, files)
    assert _found(database, case_id) == [("out", own), ("in", own)]
    # Each record counts once in A's ledger, whatever it names.
    entry = next(item for item in _get(client, "/api/account-registry", case_id=case_id, with_activity=True)["items"] if item["cnt"] == 3)
    assert (entry["in_totals"][0]["amount"], entry["out_totals"][0]["amount"]) == ("1050.00", "300.00")


@pytest.mark.parametrize("fixed", [True, False], ids=["fixed", "plain"])
@pytest.mark.parametrize("owner,ledger,inside", [(A, False, True), (B, False, False), (A, True, False)],
                         ids=["own", "anothers", "with-its-own-ledger"])
def test_another_registered_card_of_the_account_is_no_counterparty(client, database, make_case, fixed, owner, ledger, inside):
    """账户资料表, sent later, gives A two cards; the book names the second one with its holder. A card that is B's
    stays a party of its own. One of A's is A, also where a ledger is kept under it (a number is judged once for the
    case, 2026-12-25): the 300 leaves A's book and enters the card's, 1,350 - 300 = 1,050 = 750 + 300, what the two hold."""
    from test_folder_evidence import accepted, account
    case_id = make_case("SYN inside, second card")
    rows = [[*row[:2], OTHER_CARD if row[2] == A else row[2], *row[3:]] for row in JIA]
    if fixed:
        accepted(client, case_id, [("syn/流水.csv", table("transaction", [transaction(**{
            "交易账号": A, "交易卡号": CARD, "交易时间": row[0], "收付标志": row[4], "交易金额": row[5], "交易余额": row[6],
            "交易对手账卡号": row[2], "对手户名": row[3], "交易流水号": f"SYN-{number}"}) for number, row in enumerate(rows)]))], scope_bank=None)
    else:
        _import(client, case_id, "book.csv", _csv(NAMED, rows))
    if ledger:
        _import(client, case_id, "card.csv", _csv(NAMED, [["2026-01-06 10:00:00", OTHER_CARD, A, "甲", "进", "300.00", "300.00", "CNY"]]))
    people = [(A, CARD), (owner, OTHER_CARD)]
    accepted(client, case_id, [("syn/账户.csv", table("account", [
        account(number, card, bank=BANK, **{"账户开户名称": "甲"}) for number, card in people]))], scope_bank=None)
    assert _found(database, case_id) == [("out", True), ("in", True), ("in", True)][:3 if ledger else 2 if inside else 0]
    if ledger:
        entry = next(item for item in _get(client, "/api/account-registry", case_id=case_id, with_activity=True)["items"] if item["cnt"] == 4)
        assert (entry["in_totals"][0]["amount"], entry["out_totals"][0]["amount"]) == ("1350.00", "300.00")
    _reads_the_accounts_once(database, case_id)


def _bank_book(rows, own, card):
    """The fixed bank table of one card: (time, flag, amount, balance, counterparty, its name, its bank) a row."""
    return "syn/流水.csv", table("transaction", [transaction(**{
        "交易账号": own, "交易卡号": card, "交易时间": row[0], "收付标志": row[1], "交易金额": row[2], "交易余额": row[3],
        "交易对手账卡号": row[4], "对手户名": row[5], "对手开户银行": row[6], "交易流水号": f"{card[-4:]}-{number}"})
        for number, row in enumerate(rows)])


def _state(client, database, case_id):
    stats = _get(client, "/api/stats", case_id=case_id)
    return _folds(database, case_id), stats["flows"], stats["amount_totals"], _found(database, case_id)


@pytest.mark.parametrize("books", ["both", "payer", "plain"])
def test_one_number_at_two_banks_is_one_account(client, database, make_case, books):
    """A, registered at two banks with a card each, pays 300 to the second card. A number written whole is one account,
    whatever banks stand beside it (maintainer, 2026-12-03): the move stays inside A, once in each of its books. A book
    of no typed columns is not read as one party with the card, and a number of two banks registers none here."""
    from test_folder_evidence import accepted
    case_id, other = make_case("SYN inside, two banks"), "Other bank"
    paid = [("2026-01-05 10:00:00", "进", "1000.00", "1000.00", SHOP, "丁", ""),
            ("2026-01-06 10:00:00", "出", "300.00", "700.00", OTHER_CARD, "甲", BANK if books == "both" else ""),
            ("2026-01-07 10:00:00", "进", "5.00", "705.00", SHOP, "丁", "")]
    if books == "plain":
        _import(client, case_id, "book.csv", _csv(NAMED, [[row[0], A, row[4], row[5], *row[1:4], "CNY"] for row in paid]))
    else:
        accepted(client, case_id, [_bank_book(paid, A, CARD)], scope_bank=other)
    if books == "both":
        accepted(client, case_id, [_bank_book([
            ("2026-01-05 11:00:00", "进", "50.00", "50.00", SHOP, "丁", ""), ("2026-01-06 10:00:02", "进", "300.00", "350.00", CARD, "甲", other),
            ("2026-01-07 11:00:00", "进", "5.00", "355.00", SHOP, "丁", "")], A, OTHER_CARD)], scope_bank=BANK)
    accepted(client, case_id, [_holders((other, CARD, "甲"), (BANK, OTHER_CARD, "甲"))], scope_bank=None)
    folds, flows, _, inside = _state(client, database, case_id)
    assert (len(folds), flows, inside) == {"both": (0, 6, [("out", True), ("in", True)]), "payer": (0, 3, [("out", True)]),
                                           "plain": (0, 3, [("out", True)])}[books]


def test_what_speaks_against_the_register_counts_whenever_it_comes_and_no_longer_once_withdrawn(client, database, make_case):
    """OTHER_CARD is registered to A; 丁's book pays it under 乙's name. Before or after the register it keeps the card
    apart, CARD stays A's, and without that book or without the register each number is read as if it never came."""
    from test_cross_source_support import register, withdraw
    from test_folder_evidence import accepted
    paid = [["2026-01-05 10:00:00", A, SHOP, "丁", "进", "1000.00", "1000.00", "CNY"], ["2026-01-06 10:00:00", A, OTHER_CARD, "甲", "出", "300.00", "700.00", "CNY"],
            ["2026-01-07 10:00:00", A, CARD, "甲", "出", "9.00", "691.00", "CNY"]]
    against = [["2026-01-05 10:00:00", SHOP, OTHER_CARD, "乙", "出", "7.00", "93.00", "CNY"]]
    for late in (False, True):
        case_id = make_case(f"SYN inside, against the register {late}")
        _import(client, case_id, "book.csv", _csv(NAMED, paid))
        said = None if late else register(client, case_id, ("shop.csv", _csv(NAMED, against)))
        table_ = accepted(client, case_id, [_holders((BANK, CARD, "甲"), (BANK, OTHER_CARD, "甲"))], scope_bank=None)[1]
        if late:
            assert _found(database, case_id) == [("out", True), ("out", True)]
            said = register(client, case_id, ("shop.csv", _csv(NAMED, against)))
        assert _found(database, case_id) == [("out", True)]
        withdraw(client, case_id, said)
        assert _found(database, case_id) == [("out", True), ("out", True)]
        withdraw(client, case_id, table_)
        assert _found(database, case_id) == []


@pytest.mark.parametrize("says,inside", [("name", True), ("account", False), ("own name", False)])
def test_the_accounts_own_rows_with_the_card_outweigh_a_name_another_party_writes(client, database, make_case, says, inside):
    """The register and A's own rows both write OTHER_CARD beside A. The name 丁's book gives it says nothing then;
    another account written beside it does, and so does another holder on the own rows (2026-12-25)."""
    from test_folder_evidence import accepted
    case_id = make_case(f"SYN inside, card on own rows {says}")
    head = ["交易时间", "本方账号", "本方卡号", "本方户名", "对方账号", "对方卡号", "对方户名", "收付标志", "交易金额", "余额", "币种"]
    own = "乙" if says == "own name" else "甲"
    _import(client, case_id, "book.csv", _csv(head, [
        ["2026-01-05 10:00:00", A, CARD, own, SHOP, "", "丁", "进", "1000.00", "1000.00", "CNY"],
        ["2026-01-06 10:00:00", A, CARD, own, "", OTHER_CARD, "甲", "出", "300.00", "700.00", "CNY"],
        ["2026-01-07 10:00:00", A, OTHER_CARD, own, SHOP, "", "丁", "进", "2.00", "702.00", "CNY"]]))
    _import(client, case_id, "shop.csv", _csv(head, [
        ["2026-01-08 10:00:00", SHOP, "", "丁", B if says == "account" else "", OTHER_CARD, "乙", "出", "7.00", "93.00", "CNY"]]))
    accepted(client, case_id, [_holders((BANK, CARD, "甲"), (BANK, OTHER_CARD, "甲"))], scope_bank=None)
    assert _found(database, case_id) == ([("out", True)] if inside else [])


@pytest.mark.parametrize("beside", ["622200XXXX7001", "7654321"])
def test_a_number_not_written_whole_beside_the_card_says_nothing_of_whose_it_is(client, database, make_case, beside):
    """The card's own rows write it beside a masked or short number, not beside A: 丁's word that it is 乙's stands."""
    from test_folder_evidence import accepted
    case_id = make_case(f"SYN inside, card beside {beside}")
    _import(client, case_id, "book.csv", _csv(NAMED, [["2026-01-05 10:00:00", A, SHOP, "丁", "进", "1000.00", "1000.00", "CNY"],
                                                      ["2026-01-06 10:00:00", A, OTHER_CARD, "", "出", "300.00", "700.00", "CNY"]]))
    _import(client, case_id, "shop.csv", _csv(NAMED, [["2026-01-08 10:00:00", SHOP, OTHER_CARD, "乙", "出", "7.00", "93.00", "CNY"]]))
    _import(client, case_id, "card.csv", _csv([NAMED[0], NAMED[1], "本方卡号", *NAMED[2:]], [
        ["2026-01-07 09:00:00", beside, OTHER_CARD, SHOP, "丁", "进", "1.00", "1.00", "CNY"]]))
    before = _state(client, database, case_id)
    accepted(client, case_id, [_holders((BANK, CARD, "甲"), (BANK, OTHER_CARD, "甲"))], scope_bank=None)
    assert _state(client, database, case_id) == before and before[3] == []


def test_an_account_table_never_undoes_the_users_answer(client, database, make_case):
    """The user answered that the payment to CARD is 李's receipt; the table then gives CARD to the payer."""
    import test_card_account_alias as answers
    from test_folder_evidence import accepted, account
    case_id = make_case("SYN inside, answered")
    answers.register(client, case_id, answers.PAYER)
    answers.register(client, case_id, answers._payee(card=False))
    answers.track_all(client, case_id)
    [group] = _get(client, "/api/graph", case_id=case_id)["mirror_pending"]
    assert answers._answer(client, case_id, "same", group).status_code == 200
    before = _state(client, database, case_id)
    accepted(client, case_id, [("syn/账户.csv", table("account", [account(answers.ZHANG, card, bank=BANK, **{"账户开户名称": "张三"})
                                                               for card in ("6222000011110009", answers.CARD)]))], scope_bank=None)
    assert _state(client, database, case_id) == before and (len(before[0]), before[1], before[3]) == (1, 1, [])


def test_a_book_kept_under_the_card_moves_inside_the_registered_account(client, database, make_case):
    """The book gives its card as the own account: out and in are both the account's, whose node it is."""
    from test_folder_evidence import accepted
    case_id = make_case("SYN inside, card book")
    _import(client, case_id, "book.csv", _csv(NAMED, [[row[0], CARD, OTHER_CARD if row[2] == A else row[2], *row[3:]] for row in JIA]))
    accepted(client, case_id, [_holders((BANK, CARD, "甲"), (BANK, OTHER_CARD, "甲"))], scope_bank=None)
    assert _found(database, case_id) == [("out", True), ("in", True)]
    assert _sums(client, case_id, A)[:3] == (3, "1050.00", "300.00")


@pytest.mark.parametrize("own", ["6222 0000 1111 0002", "6222-0000-1111-0002", "6222.0000.1111.0002"])
def test_a_registered_card_with_its_own_ledger_is_the_account_however_it_is_written(client, database, make_case, own):
    from test_folder_evidence import accepted
    case_id = make_case("SYN inside, spelled card")
    _import(client, case_id, "book.csv", _csv(NAMED, [[*row[:2], OTHER_CARD if row[2] == A else row[2], *row[3:]] for row in JIA]))
    _import(client, case_id, "card.csv", _csv(NAMED, [
        ["2026-01-05 09:00:00", own, SHOP, "丁", "进", "1.00", "1.00", "CNY"], ["2026-01-06 10:00:02", own, A, "甲", "进", "300.00", "301.00", "CNY"],
        ["2026-01-07 10:00:00", own, SHOP, "丁", "进", "1.00", "302.00", "CNY"]]))
    before = _state(client, database, case_id)
    accepted(client, case_id, [_holders((BANK, CARD, "甲"), (BANK, OTHER_CARD, "甲"))], scope_bank=None)
    after = _state(client, database, case_id)
    # Two parties before the table; then one account, whose two books each book the move: out of one, into the other.
    assert before[3] == []
    assert after == ([], 6, [{"currency": "CNY", "amount": "1652.00"}], [("out", True), ("in", True), ("in", True)])


@pytest.mark.parametrize("says", ["ledger", "account table", "own bank", "other bank", "its own account", "spelled",
                                  "a payment to it", "spelled table", "table without an account", "the row", "no name", "own name", "payer named", "another row",
                                  "a spaced row", "a dotted row", "a row paying it", "a row it pays", "its own card",
                                  "a wide row", "a dealing row", "its book under a masked account", "its book under a short account", "its book of two holders"])
def test_whatever_says_the_card_is_someone_elses_keeps_the_payment(client, database, make_case, says):
    """A pays 300 to OTHER_CARD. The table gives A that card; where another source, of whatever form, says it is
    someone else's, or the holder of A is itself in doubt, the payment stays one to another party."""
    from test_folder_evidence import accepted, account
    case_id, more = make_case("SYN inside, disputed card"), []
    paid = [["2026-01-05 10:00:00", A, SHOP, "", A, "甲", "", "1000.00", "1000.00", "CNY"],
            ["2026-01-06 10:00:00", A, A, "Other bank" if says == "own bank" else "", OTHER_CARD, {"the row": "乙", "no name": ""}.get(says, "甲"),
             "Other bank" if says == "other bank" else "", "300.00", "700.00", "CNY"]]
    paid = [[*row, "乙" if says == "own name" else "", "乙" if says == "payer named" and row[2] == A else ""] for row in paid]
    _import(client, case_id, "book.csv", _csv(["交易时间", "本方账号", "付款账号", "付款开户行", "收款账号", "收款户名", "收款开户行",
                                               "交易金额", "余额", "币种", "本方户名", "付款户名"], paid))
    if says == "ledger":
        accepted(client, case_id, [_bank_book([
            ("2026-01-05 11:00:00", "进", "50.00", "50.00", SHOP, "丁", ""), ("2026-01-06 10:00:02", "进", "300.00", "350.00", A, "甲", ""),
            ("2026-01-07 11:00:00", "进", "5.00", "355.00", SHOP, "丁", "")], B, OTHER_CARD)], scope_bank=None)
    elif "table" in says:
        number, card = {"account table": (B, OTHER_CARD), "spelled table": (B, "6222 0000 1111 0002")}.get(says, ("", OTHER_CARD))
        accepted(client, case_id, [("syn/账户.csv", table("account", [account(number, card, bank="", **{"账户开户名称": "乙"})]))], scope_bank=None)
    elif says == "a payment to it":
        _import(client, case_id, "shop.csv", _csv(["交易时间", "本方账号", "对方账号", "对方卡号", "对方户名", "收付标志", "交易金额", "余额", "币种"],
                                                  [["2026-01-05 10:00:00", SHOP, B, OTHER_CARD, "乙", "出", "7.00", "93.00", "CNY"]]))
    elif says in ("a row paying it", "a row it pays"):  # no own number: the table is nobody's ledger
        ends = [SHOP, "丁", OTHER_CARD, "乙"] if says == "a row paying it" else [OTHER_CARD, "乙", SHOP, "丁"]
        _import(client, case_id, "shop.csv", _csv(["交易时间", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额", "币种"],
                                                  [["2026-01-05 10:00:00", *ends, "7.00", "CNY"]]))
    elif says.endswith(" row") and says != "the row":
        card = {"a spaced row": "6222 0000 1111 0002", "a dotted row": "6222.0000.1111.0002",
                "a wide row": "６２２２００００１１１１０００２"}.get(says, OTHER_CARD)
        _import(client, case_id, "shop.csv", _csv(NAMED, [["2026-01-05 10:00:00", SHOP, card, "跨行转账" if says == "a dealing row" else "乙", "出",
                                                           "7.00", "93.00", "CNY"]]))
    elif says.startswith("its book"):
        number = {"its book under a masked account": "622200XXXX7001", "its book under a short account": "7654321"}.get(says, "")
        _import(client, case_id, "card.csv", _csv(["交易时间", "本方账号", "本方卡号", "本方户名", *NAMED[2:]], [
            [f"2026-01-0{day} 09:00:00", number, OTHER_CARD, name, SHOP, "丁", "进", "1.00", f"{at + 1}.00", "CNY"]
            for at, (day, name) in enumerate([(5, "甲"), (7, "甲" if number else "乙")])]))
    elif says == "spelled":
        _import(client, case_id, "card.csv", _csv(NAMED, [["2026-01-05 09:00:00", "6222\u00a00000\u00a01111\u00a00002", SHOP, "丁", "进", "1.00", "1.00", "CNY"]]))
    elif says == "its own account":
        more = [("Other bank", "", "乙", OTHER_CARD)]
    before = _state(client, database, case_id)
    accepted(client, case_id, [("syn/账户.csv", table("account", [account(number, card, bank=bank, **{"账户开户名称": name}) for bank, card, name, number in
             [(BANK, CARD, "乙" if says == "its own card" else "甲", A), (BANK, OTHER_CARD, "甲", A), *more]]))], scope_bank=None)
    # Another bank beside a whole number, no name, the kind of transaction in its place, a number not written whole or
    # the card's own ledger does not say that it is another's.
    inside = [("out", True)] if says in ("own bank", "other bank", "no name", "spelled", "a dealing row",
                                             "its book under a masked account", "its book under a short account") else []
    after = _state(client, database, case_id)
    if says == "ledger":
        # The card its own book prints made the two rows one transfer (mirror_cards); a table that gives the card to
        # the payer contradicts that book, so they wait and are counted as written (money contract, v50).
        assert (len(before[0]), before[1], after[0], after[1]) == (1, 4, [], 5)
        assert len(database.q("select 1 from mirror_groups where case_id=? and verdict is null", [case_id])) == 1
    else:
        assert after[:3] == before[:3]
    assert after[3] == inside and before[3] == []
    # The payment is drawn unless it is a move inside; it has a dot only where the holder of A or of the card's own book is in doubt.
    ids = [row["id"] for row in database.q("select id from flows where case_id=?", [case_id])]
    client.post("/api/track", json={"case_id": case_id, "canvas_id": 0, "flow_ids": ids}).raise_for_status()
    edges = _get(client, "/api/graph", case_id=case_id, canvas_id=0)["edges"]
    [payment] = [row["id"] for row in database.q("select id from flows where case_id=? and amount=300 order by id limit 1", [case_id])]
    assert [edge for edge in edges if str(payment) in map(str, edge["ids"])] or inside or says == "ledger"
    dotted = [flow_id for edge in edges for flow_id in edge.get("possible_reversal", {"ids": []})["ids"]]
    assert dotted == ([str(payment)] if says in ("own name", "payer named", "its own card", "its book of two holders") else [])
    if dotted:
        from app import source_ledger
        assert "本方户名不是同一人（乙、甲）" in source_ledger.direction_question_note(case_id, payment)


@pytest.mark.parametrize("card", ["622200XXXXXX0002", "622200xxxx0002", "6222000X0002", "622200YYYY0002", "6222****0002", "0002"])
def test_a_masked_card_or_a_tail_is_no_card_of_the_account(client, database, make_case, card):
    """A pays 300 to a card its table writes masked, or by its tail: it may be B's, whose own ledger writes it whole."""
    from test_folder_evidence import accepted, account
    case_id = make_case("SYN inside, masked card")
    _import(client, case_id, "book.csv", _csv(NAMED, [["2026-01-05 10:00:00", A, SHOP, "丁", "进", "1000.00", "1000.00", "CNY"],
                                                      ["2026-01-06 10:00:00", A, card, "甲", "出", "300.00", "700.00", "CNY"]]))
    _import(client, case_id, "other.csv", _csv(NAMED, [["2026-01-06 10:00:02", OTHER_CARD, A, "甲", "进", "300.00", "300.00", "CNY"]]))
    before = _state(client, database, case_id)
    accepted(client, case_id, [("syn/账户.csv", table("account", [account(A, number, bank=BANK, **{"账户开户名称": "甲"})
                                                                  for number in (CARD, card)]))], scope_bank=None)
    assert _state(client, database, case_id) == before and before[3] == []


def test_a_named_own_number_counts_once_in_a_workbook_inside_an_archive(client, make_case):
    """There the identity evidence fills both ends with A again: 丁 paid nothing twice."""
    import openpyxl
    from test_folder_evidence import archive as packed
    case_id = make_case("SYN inside, workbook in an archive")
    book, stream = openpyxl.Workbook(), io.BytesIO()
    for row in [NAMED, *([*row[:3], "丁" if row[3] == "甲" else row[3], *row[4:]] for row in JIA)]:
        book.active.append(row)
    book.save(stream)
    _import(client, case_id, "book.zip", packed([("syn/流水.xlsx", stream.getvalue())]))
    entry = next(item for item in _get(client, "/api/account-registry", case_id=case_id, with_activity=True)["items"] if item["cnt"] == 3)
    assert (entry["in_totals"][0]["amount"], entry["out_totals"][0]["amount"]) == ("1050.00", "300.00")


HEAD_31 = ("交易卡号 交易账号 交易方户名 交易方证件号码 交易时间 交易金额 交易余额 收付标志 交易对手账卡号 现金标志 对手户名 对手身份证号 对手开户银行 "
           "摘要说明 交易币种 交易网点名称 交易发生地 交易是否成功 传票号 IP地址 MAC地址 对手交易余额 交易流水号 日志号 凭证种类 凭证号 交易柜员号 "
           "备注 商户名称 交易类型 查询反馈结果原因").split()
HEAD_37 = [*("姓名(查询条件) 证件号码(查询条件) 查询账号 查询卡号 交易类型 借贷标志 币种 交易金额 交易余额 交易时间 交易流水号 交易对方名称 交易对方账号 "
             "交易对方卡号 交易对方证件号码 交易对手余额 交易对方账号开户行 交易摘要 交易网点名称 交易网点代码 日志号 传票号 凭证种类 凭证号 终端号 "
             "交易是否成功 交易发生地 商户名称 商户号 IP地址 MAC地址 交易柜员号 备注 本方账号 本方卡号").split(), "Unnamed: 35", "Unnamed: 36"]


def _feedback(columns, rows, own=A, card=CARD, holder="甲"):
    """A bank feedback table of ``own``: (time, counterparty, its name, flag, amount, balance, serial) a row."""
    names = ({"交易卡号": card, "交易账号": own, "交易方户名": holder} if columns == 31 else
             {"查询账号": own, "查询卡号": card, "本方账号": own, "本方卡号": card, "姓名(查询条件)": holder})
    cells = (("交易时间", "交易对手账卡号", "对手户名", "收付标志", "交易金额", "交易余额", "交易流水号") if columns == 31 else
             ("交易时间", "交易对方账号", "交易对方名称", "借贷标志", "交易金额", "交易余额", "交易流水号"))
    more = {"交易币种": "CNY", "币种": "CNY", "交易是否成功": "成功", "对手开户银行": BANK, "交易对方账号开户行": BANK}
    head = HEAD_31 if columns == 31 else HEAD_37
    return _csv(head, [[{**more, **names, **dict(zip(cells, row))}.get(name, "") for name in head] for row in rows])


@pytest.mark.parametrize("columns", [31, 37])
def test_a_bank_table_that_keeps_its_own_number_counts_each_move_once(client, database, make_case, columns):
    """990 = 1,000 + 20 + 50 + 10 - 90. The table is read by its own rules and keeps its number at both ends."""
    from test_folder_evidence import accepted
    from test_mirror_pending_groups import export_import
    case_id = make_case("SYN inside, bank feedback")
    rows = [("2026-01-05 10:00:00", SHOP, "丁", "进", "1000.00", "1000.00", "S1"),
            ("2026-01-06 10:00:00", A, "甲", "出", "90.00", "910.00", "S2"),
            ("2026-01-07 10:00:00", CARD, "甲", "进", "20.00", "930.00", "S3"),
            ("2026-01-08 10:00:00", A, "甲", "进", "50.00", "980.00", "S4"),
            ("2026-01-09 10:00:00", SHOP, "丁", "进", "10.00", "990.00", "S5")]
    accepted(client, case_id, [("syn/流水.csv", _feedback(columns, rows)), _holders((BANK, CARD, "甲"))])
    assert _found(database, case_id) == [("out", True), ("in", True), ("in", True)]

    def books(case):
        items = _get(client, "/api/account-registry", case_id=case, with_activity=True)["items"]
        return sorted((item["cnt"], [total["amount"] for total in item["in_totals"]], [total["amount"] for total in item["out_totals"]])
                      for item in items if item["cnt"])
    assert books(case_id) == [(2, [], ["1010.00"]), (5, ["1080.00"], ["90.00"])]
    ids = [row["id"] for row in database.q("select id from flows where case_id=?", [case_id])]
    assert client.post("/api/track", json={"case_id": case_id, "canvas_id": 0, "flow_ids": ids}).status_code == 200
    graph = _get(client, "/api/graph", case_id=case_id, canvas_id=0)
    assert (len(graph["nodes"]), [(edge["cnt"], edge["total"]) for edge in graph["edges"]]) == (2, [(2, "1010.00")])
    _, restored = export_import(client, case_id)
    assert (_found(database, restored), books(restored)) == (_found(database, case_id), books(case_id))


def _folds(database, case_id):
    """Which records are one payment, by the serial of each."""
    kept = {}
    for row in database.q("""select m.kept_id,f.trade_no from fact_fold_members m join flows f on f.case_id=m.case_id and f.id=m.flow_id
            where m.case_id=?""", [case_id]):
        kept.setdefault(row["kept_id"], set()).add(row["trade_no"])
    return sorted(sorted(members) for members in kept.values())


REFERENCED = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "借贷标志", "交易金额", "交易币种", "摘要", "交易流水号",
              "参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号"]


@pytest.mark.parametrize("inside", [[], [A], [CARD], [A, CARD]], ids=["none", "account", "card", "both"])
def test_a_move_inside_an_account_leaves_a_referenced_transfer_counted_once(client, database, make_case, inside):
    """Both ledgers state one transfer; the payer's also holds a move inside itself (found by the canvas checks)."""
    from test_cross_source_support import register
    case_id = make_case("SYN inside, reference pair")
    proof, first, second = ["SYN-BANK", "CLR", "PAY", "R1"], (A, "甲"), ("6222000022220002", "乙")
    paid = [["2026-01-05 10:00:00", *first, *second, "借", "100.00", "CNY", "货款", "S1", *proof]]
    paid += [[f"2026-01-0{8 + n} 10:00:00", *first, number, "甲", "借", "30.00", "CNY", "活期转定期", f"I{n}", "", "", "", ""]
             for n, number in enumerate(inside)]
    register(client, case_id, ("a.csv", _csv(REFERENCED, paid)))
    register(client, case_id, ("b.csv", _csv(REFERENCED, [
        ["2026-01-05 10:00:05", *second, *first, "贷", "100.00", "CNY", "收款", "S3", *proof]])))
    assert _folds(database, case_id) == [["S1", "S3"]]
    assert _get(client, "/api/stats", case_id=case_id)["flows"] == 1 + len(inside)


LOOSE = [(A, "甲"), (A, "定期一本通"), (A, ""), (B, ""), (B, "不详"), (B, "理财产品"), (B, "*"), (SHOP, "")]


def _two_ledgers(seed, layout, inside):
    """The tables of A and B over the same payments, with or without the moves inside A, balances added up by hand.

    ``inside`` "loose": some lines beside them name nobody, or a product, at the other end, which may be B."""
    import random
    pick, aside, books = random.Random(seed), random.Random(-seed), {A: [], B: []}
    held, clock = {A: Decimal(5000), B: Decimal(5000)}, pd.Timestamp("2026-01-05 09:00:00")
    number = 0

    def book(own, other, name, way, amount, at, inner=False, reference="", serial="SYN"):
        nonlocal number
        number += serial == "SYN"
        if inner and not inside:
            return
        held[own] += amount if way == "进" else -amount
        books[own].append((str(at), other, name, way, f"{amount:.2f}", f"{held[own]:.2f}", f"{serial}{number:04d}", reference))

    # Both books open and close with a payment of another party, so every record between has its neighbours either way.
    def bookends():
        nonlocal clock
        clock += pd.Timedelta(hours=9)
        for own in (A, B):
            book(own, SHOP, "丁", "进", Decimal(7), clock)

    bookends()
    for _ in range(14):
        clock += pd.Timedelta(minutes=pick.choice([1, 7, 45, 600]))
        amount, kind = Decimal(pick.choice([100, 100, 250, 30])), pick.random()
        if kind < .45:
            payer, payee = pick.choice([(A, B), (B, A)])
            names = {A: "甲", B: "乙"}
            book(payer, payee, names[payee], "出", amount, clock, reference=f"R{number}")
            book(payee, payer, names[payer], "进", amount, clock + pd.Timedelta(seconds=pick.choice([0, 2, 40])), reference=f"R{number - 1}")
        elif kind < .8:
            way, at = pick.choice("进出"), clock + pd.Timedelta(seconds=pick.choice([0, 1]))
            other, name = aside.choice(LOOSE) if inside == "loose" else (A, "甲")
            book(A, other, name, way, amount + 1 if other == B else amount, at, inner=True)
            if other == B:
                book(B, A, "甲", {"进": "出", "出": "进"}[way], amount + 1, at, inner=True, serial="SYNB")
        else:
            book(pick.choice([A, B]), SHOP, "丁", pick.choice("进出"), amount, clock)
    bookends()
    if layout == "referenced":
        return [(f"{name}.csv", _csv([*REFERENCED, "余额"], [
            [row[0], own, name, *row[1:3], {"出": "借", "进": "贷"}[row[3]], row[4], "CNY", "转账", row[6],
             *(["SYN-BANK", "CLR", "PAY", row[7]] if row[7] else [""] * 4), row[5]] for row in books[own]])) for own, name in ((A, "甲"), (B, "乙"))]
    if layout == "fixed":
        return [(f"syn/{own}.csv", table("transaction", [transaction(**{
            "交易账号": own, "交易卡号": card, "交易时间": row[0], "交易对手账卡号": row[1], "对手户名": row[2], "收付标志": row[3],
            "交易金额": row[4], "交易余额": row[5], "交易流水号": row[6]}) for row in books[own]])) for own, card in ((A, CARD), (B, OTHER_CARD))]
    head = ["本方账号", "本方户名", "交易时间", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "交易流水号", "币种"]
    return [(f"{name}.csv", _csv(head, [[own, name, *row[:7], "CNY"] for row in books[own]])) for own, name in ((A, "甲"), (B, "乙"))]


def _other_folds(client, database, make_case, seed, layout, inside):
    from test_cross_source_support import register
    from test_folder_evidence import accepted
    case_id = make_case(f"SYN inside, two ledgers, {inside}")
    files = _two_ledgers(seed, layout, inside)
    for name, raw in files:
        if layout == "referenced":
            register(client, case_id, (name, raw))
        elif layout == "fixed":
            accepted(client, case_id, [(name, raw)])
        else:
            _import(client, case_id, name, raw)
    rows = {row["trade_no"] for row in database.q("select trade_no from flows where case_id=?", [case_id])}
    return _folds(database, case_id), _get(client, "/api/stats", case_id=case_id)["flows"], rows


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("layout", ["plain", "referenced", "fixed"])
def test_moves_inside_an_account_change_no_other_fold(client, database, make_case, seed, layout):
    bare, counted, kept = _other_folds(client, database, make_case, seed, layout, False)
    folds, flows, rows = _other_folds(client, database, make_case, seed, layout, True)
    assert folds == bare != [] and flows - counted == len(rows - kept) > 0


@pytest.mark.parametrize("seed", [4, 5])
@pytest.mark.parametrize("layout", ["plain", "referenced", "fixed"])
def test_a_line_that_names_nobody_changes_no_other_fold(client, database, make_case, seed, layout):
    bare, _, kept = _other_folds(client, database, make_case, seed, layout, False)
    folds, _, rows = _other_folds(client, database, make_case, seed, layout, "loose")
    assert [fold for fold in folds if set(fold) <= kept] == bare != [] and rows > kept
    assert all(set(fold) <= rows - kept for fold in folds if not set(fold) <= kept)


def _played(client, case_id):
    """Every moment of the canvas played back states what it states read on its own; the last one's lines of A."""
    window = {"case_id": case_id, "include_undated": False}
    points = playback_frames.read(client, window).json()["timeline"]
    for point in points:
        assert playback_frames.read(client, {**window, "until": point["time"]}).status_code == 200
    frame = client.post("/api/canvas/investigation/frame", json={**window, "until": points[-1]["time"]}).json()
    node = next(node for node in frame["nodes"] if node["account"] == A)
    return {line["label"]: line["cnt"] for line in node.get("terminal_subtotals", ())}


def _judge(client, case_id, verdict="same"):
    graph = _get(client, "/api/graph", case_id=case_id)
    [group] = graph["same_side_pending"]
    response = client.post(f"/api/v1/cases/{case_id}/same-side-decisions", json={
        "group_key": group["group_key"], "verdict": verdict, "analysis_revision": graph["analysis_revision"], "member_ids": group["member_ids"]})
    assert response.status_code == 200, response.text
    return group


def _inside(number, opened, balance):
    """One table of A: what opens its ledger, and 300.00 moved inside A on 2026-01-06."""
    return _csv(["交易时间", "支付唯一编号", "付款账号", "收款账号", "交易金额", "余额", "币种", "交易类型"], [
        *opened, ["2026-01-06 10:00:00", number, A, A, "300.00", balance, "CNY", "活期转定期"]])


def _opened(*amounts):
    held, rows = Decimal(0), []
    for day, amount in enumerate(amounts, 4):
        held += Decimal(amount)
        rows.append([f"2026-01-{day:02d} 10:00:00", f"SYN-90{day}{amount[0]}", SHOP, A, amount, f"{held:.2f}", "CNY", "转账"])
    return rows


# Which of the two represents the payment follows from their contents: these numbers give both.
@pytest.mark.parametrize("proved,bare", [("SYN-1-23", "SYN123"), ("SYN-12-3", "SYN123"), ("SYN123", "SYN-1-23"), ("SYN-2-34", "SYN234"),
                                         ("SYN234", "SYN-23-4")])
def test_records_judged_one_move_count_the_way_one_of_them_proves(client, database, make_case, proved, bare):
    """1,000 in and 300 inside, out by the balances of one file: the same whichever record represents the payment."""
    case_id = make_case("SYN inside, judged one")
    _import(client, case_id, "proved.csv", _inside(proved, _opened("5.00", "995.00"), "700.00"))
    _import(client, case_id, "bare.csv", _inside(bare, [], "700.00"))
    ids = [int(row["id"]) for row in client.get(f"/api/v1/cases/{case_id}/flows", params={"granularity": "observations"}).json()["items"]]
    client.post("/api/track", json={"case_id": case_id, "canvas_id": 0, "flow_ids": ids}).raise_for_status()
    # Not judged yet: two records, the one with no way beside the other.
    assert _sums(client, case_id)[:3] == (4, "1000.00", "300.00")
    assert {label: line[0] for label, line in _drawn(client, case_id)[1].items()} == {"本人账户内划转·转出": 1, "本人账户内划转·收付未定": 1}
    assert _played(client, case_id) == {"本人账户内划转·转出": 1, "本人账户内划转·收付未定": 1}
    group = _judge(client, case_id)
    assert _sums(client, case_id)[:3] == (3, "1000.00", "300.00")
    assert {label: line[:2] for label, line in _drawn(client, case_id)[1].items()} == {"本人账户内划转·转出": (1, "300.00")}
    assert _played(client, case_id) == {"本人账户内划转·转出": 1}
    # Withdrawn with the file that proves the way, the record left has none again.
    source = database.q("select batch_id from flows where case_id=? group by batch_id having count(*)=3", [case_id])[0]["batch_id"]
    client.delete(f"/api/batches/{source}", params={"case_id": case_id}).raise_for_status()
    assert _sums(client, case_id)[:3] == (1, "0.00", "0.00") and len(group["member_ids"]) == 2


def test_records_judged_one_move_of_two_ways_count_neither(client, make_case):
    """One file's balances prove 300 out, the other's 300 in: judged one payment, its way is nobody's to choose."""
    case_id = make_case("SYN inside, judged one, two ways")
    _import(client, case_id, "out.csv", _inside("SYN-1-23", _opened("5.00", "995.00"), "700.00"))
    _import(client, case_id, "in.csv", _inside("SYN123", _opened("6.00", "394.00"), "700.00"))
    ids = [int(row["id"]) for row in client.get(f"/api/v1/cases/{case_id}/flows", params={"granularity": "observations"}).json()["items"]]
    client.post("/api/track", json={"case_id": case_id, "canvas_id": 0, "flow_ids": ids}).raise_for_status()
    assert _sums(client, case_id)[:3] == (6, "1700.00", "300.00")
    _judge(client, case_id)
    assert _sums(client, case_id)[:3] == (5, "1400.00", "0.00")
    assert {label: line[:2] for label, line in _drawn(client, case_id)[1].items()} == {"本人账户内划转·收付未定": (1, "300.00")}
    assert _played(client, case_id) == {"本人账户内划转·收付未定": 1}


def test_a_leg_whose_other_print_names_the_other_party_keeps_that_party(client, make_case):
    """Two exports of one ledger state one payment: one writes the own number as the counterparty, the other the party.
    The posting is a payment to that party, no move inside the account."""
    from datetime import timedelta
    from decimal import Decimal
    from app import db
    from test_cross_source_support import register
    from test_ledger_identity import ACCOUNT, CARD, _book, _busy
    case_id = make_case("one leg, two counterparties")
    rows = _busy()
    party, (stamp, _, _, _, balance, _) = rows[0][1], rows[-1]
    for name, heading, own, counter, serial in (("acc.csv", "本方账号", ACCOUNT, ACCOUNT, "SYN-L-OWN"), ("card.csv", "本方卡号", CARD, party, "")):
        register(client, case_id, _book(name, heading, own, [*rows, (
            stamp + timedelta(hours=1), counter, "借", Decimal("12.34"), balance - Decimal("12.34"), serial)]))
    ends = db.q_raw("select distinct payer_account payer,payee_account payee,own_transfer from effective_flows where case_id=? and amount=12.34", [case_id])
    assert ends == [{"payer": ACCOUNT, "payee": party, "own_transfer": None}]


def test_a_move_counted_on_neither_side_never_says_it_is_counted(client, database, make_case):
    """Its state asks as well: neither the note of its dot nor the export says the row is in the sums."""
    from app import source_ledger

    case_id = make_case("SYN neither side")
    _import(client, case_id, "two.csv", _csv(
        ["交易时间", "付款账号", "收款账号", "交易金额", "币种", "交易类型", "交易是否成功（1成功 2处理中）"], [
            ["2026-01-05 10:00:00", SHOP, A, "1000.00", "CNY", "转账", "1"],
            ["2026-01-05 11:00:00", SHOP, A, "7.00", "CNY", "转账", "2"],
            ["2026-01-06 10:00:00", A, A, "300.00", "CNY", "活期转定期", "2"]]))
    assert _sums(client, case_id)[:3] == (3, "1007.00", "0.00")
    ids = {str(row["amount"]): row["id"] for row in database.q_raw("select id,amount from effective_flows where case_id=?", [case_id])}
    counted, neither = (source_ledger.direction_question_note(case_id, ids[amount]) for amount in ("7.00", "300.00"))
    assert "本行已照常计入资金统计" in counted
    assert "已照常计入" not in neither and "未计入收支" in neither and neither.count("原第 4 行") == 1 and "原第 3 行" not in neither
    note = source_ledger.question_export_note(case_id)
    assert "1 条记录是否动账待判定，已照常计入" in note and "本案 1 条本人账户内划转" in note


@pytest.mark.parametrize("holder,name", [("张三", "张三"), (None, "整存整取户")])
def test_a_move_inside_one_account_opens_no_path_to_its_written_name(client, make_case, holder, name):
    case_id = make_case("SYN own move path")
    header = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "交易类型"]
    _import(client, case_id, "book.csv", _csv(header, [
        ["2026-01-05 10:00:00", A, holder or "", SHOP, "某公司", "进", "1000.00", "1000.00", "CNY", "转账"],
        ["2026-01-08 10:00:00", A, holder or "", A, name, "出", "50.00", "950.00", "CNY", "活期转定期"]]))
    from app import db
    assert [row["own_transfer"] for row in db.q_raw(
        "select own_transfer from effective_flows where case_id=? order by id", [case_id])] == [None, "out"]
    found = client.post("/api/analysis/paths", json={"case_id": case_id, "src": A if holder else SHOP, "dst": name}).json()
    assert found["count"] == 0 and found["paths"] == []


def _large_library(connection, accounts, rows, journal):
    """Stand-ins of the tables refresh reads: one table of ``accounts`` accounts, ``rows`` records, journals of
    ``journal`` times 32 characters. Every fourth record is a move inside its account whose journal states no way."""
    from app import counterparty_copies
    connection.execute("""create table own_transfers(case_id integer,flow_id bigint,direction varchar,own boolean);
        create table import_identity_cells(case_id integer,source_id varchar,record_no bigint,side varchar,
            account_value varchar,card_value varchar,joined_value varchar);
        create table evidence_sources(case_id integer,source_id varchar,active boolean);
        create table flow_source_cards(case_id integer,flow_id bigint,own_account varchar,own_card varchar);
        create table effective_main_accounts(case_id integer,account varchar,name varchar);
        create table resolution_entities(case_id integer,entity_id varchar,kind varchar,account_number varchar,bank varchar,details_json varchar);
        create table same_side_folds(case_id integer,flow_id bigint,kept_id bigint);
        create table import_sources as select 1 case_id,'s' source_id""")
    connection.execute(counterparty_copies.SCHEMA)
    connection.execute("create table flow_sources as select 1 case_id,'s' source_id,i source_row,i flow_id from range(?) t(i)", [rows])
    connection.execute("""create table import_records as select 1 case_id,'s' source_id,i record_no,'' member_path,'flow' disposition,
        '{"journal":"'||(select string_agg(md5((i*200+k)::varchar),'') from range(?) p(k))||'"}' details_json from range(?) t(i)""", [journal, rows])
    # Each account's own balance: +10, -10, and a move of 5 out of it that its next record's balance shows too.
    connection.execute("""create table flows as with r as (select i,i%? a,i//? turn from range(?) t(i)),
        w as (select *,'SYN'||a acct,turn%4=3 inside,case turn%4 when 0 then 10 when 1 then -10 when 2 then 10 else -5 end step from r)
        select 1 case_id,i id,acct self_account,case when inside or step<0 then acct else 'P'||i end payer_account,
            case when inside or step>0 then acct else 'P'||i end payee_account,self_account raw_self_account,payer_account raw_payer_account,
            payee_account raw_payee_account,'合成市某某贸易有限公司'||i payer_name,'合成市某某贸易有限公司'||i payee_name,'' self_name,'' summary,'' channel,
            timestamp '2026-01-01 00:00:01'+to_seconds(i) trade_time,abs(step)::decimal(18,2) amount,
            (1000+sum(step) over(partition by a order by i))::decimal(18,2) balance,'CNY' currency from w""", [accounts, accounts, rows])
    connection.execute("create view ledger_key_flows as select * from flows")


@pytest.mark.parametrize("accounts,rows,journal,known", [(400, 64_000, 120, False), (1, 64_000, 120, True), (400, 256_000, 1, False)],
                         ids=["many-accounts", "one-account", "many-names"])
@pytest.mark.parametrize("importing", [False, True], ids=["opening", "importing"])
def test_a_large_table_is_judged_within_a_small_budget(tmp_path, accounts, rows, journal, known, importing):
    """A table of hundreds of accounts once read all its rows for each, an import held every journal,
    and the names of every record were laid out three times."""
    from app import duckdb_engine, own_transfers
    with duckdb_engine.connect(str(tmp_path / "large.duckdb"), config={"temp_directory": "", "threads": 2}) as connection:
        _large_library(connection, accounts, rows, journal)
        connection.execute("checkpoint")
        if importing:  # joins as written (db.import_transaction)
            connection.execute("set disabled_optimizers=?", [duckdb_engine.policy(
                connection.execute("select current_setting('disabled_optimizers')").fetchone()[0], "join_order", "build_side_probe_side")])
        connection.execute("set memory_limit='190MB'")
        assert own_transfers._find(connection, 1 if importing else None) is True
        found = dict(connection.execute("select direction,count(*) from own_transfers group by all").fetchall())
    # Only the balances of a table that is one account's prove a way (_BY_BALANCE).
    assert found == ({"out": rows // 4} if known else {"unknown": rows // 4})


def _watched(database, monkeypatch):
    """(the cases found again since the last question, open the library again)."""
    from app import own_transfers
    found, find = [], own_transfers._find
    monkeypatch.setattr(own_transfers, "_find", lambda connection, case_id=None: (found.append(case_id), find(connection, case_id))[1])

    def asked():
        cases = list(found)
        found.clear()
        return cases

    def opened():
        asked()
        with database._lock:
            database._con.close()
            database._con = None
        database.con()
        return asked()
    return asked, opened


def test_an_opening_finds_again_only_what_changed(client, database, make_case, monkeypatch):
    """The library is opened with nothing to find again, unless a case's stored rows or the program changed."""
    from app import own_transfers
    first, second = make_case("SYN inside, opened"), make_case("SYN inside, changed")
    for case_id in (first, second):
        _import(client, case_id, "a.csv", _csv(FLAGGED, BOOK))
        _card_stated(client, case_id)
    asked, opened = _watched(database, monkeypatch)
    assert opened() == [] == opened()
    assert _sums(client, first)[:3] == _sums(client, second)[:3] == (5, "1050.01", "320.00")
    # Rows written behind the program's back: what was found, and what it is found from.
    database.x("update own_transfers set direction='unknown' where case_id=?", [int(second)])
    assert opened() == [int(second)] and opened() == []
    assert _sums(client, second)[:3] == (5, "1050.01", "320.00")
    database.x("insert into main_accounts(case_id,account,name) values (?,?,'合成王五')", [int(first), A])
    assert opened() == [int(first)] and opened() == []
    monkeypatch.setattr(own_transfers, "_program", lambda: "another")
    assert None in opened() and opened() == []
    monkeypatch.setattr(own_transfers, "_program", lambda: None)
    assert None in opened() and None in opened()


def _reads_the_accounts_once(database, case_id):
    from app import own_transfers
    statements = []

    class Recorded:
        def execute(self, sql, *parameters):
            statements.append(sql)
            return database.con().execute(sql, *parameters)
    with database._lock:
        assert not own_transfers._find(Recorded(), int(case_id))
    assert max(sql.count("ledger_key_flows") for sql in statements) == 1


def test_no_statement_reads_the_accounts_of_the_case_twice(client, database, make_case):
    """Each reading of the view holds the case's endpoints: three at once did not fit the budget of an opening."""
    case_id = make_case("SYN inside, one reading")
    _import(client, case_id, "book.zip", _fixed(A))
    assert _found(database, case_id)
    _reads_the_accounts_once(database, case_id)


@pytest.mark.parametrize("change", [
    "update flow_source_cards set own_card='6222000099990000'", "update import_identity_cells set card_value='6222000099990000' where side='counter'",
    "update flows set payee_name='合成王五',payer_name='合成王五'", "update flows set balance=balance+1", "update flows set trade_time=trade_time+interval 1 day",
    "update evidence_sources set active=false", "insert into main_accounts(case_id,account,name) select case_id,min(self_account),'合成王五' from flows group by case_id",
    "insert into same_side_folds(case_id,flow_id,kept_id) select case_id,max(id),min(id) from flows group by case_id",
    "update import_records set disposition='auxiliary'", "delete from flow_sources",
    "insert into resolution_entities select min(case_id),'SYN-E','account','SYN-E','SYN-E','','{}' from flows", "update import_sources set parser_version='SYN-other1'"])
def test_a_change_of_anything_the_finding_reads_is_seen(client, database, make_case, change):
    """Whatever ``_find`` reads is among ``_INPUTS``: the refresh leaves nothing for a finding from nothing."""
    from app import own_transfers
    case_id = make_case("SYN inside, read")
    _import(client, case_id, "a.csv", _csv(FLAGGED, BOOK))
    _card_stated(client, case_id)
    marks = "select inputs from own_transfer_marks"
    # The worker of the ledger identities uses this connection too: only its lock keeps the two apart.
    with database._lock:
        own_transfers.refresh(database.con())
        before = database.q(marks)
        database.x(change)
        own_transfers.refresh(database.con(), int(case_id))
        assert database.q(marks) != before
        assert not own_transfers._find(database.con(), int(case_id))


def test_every_change_of_a_case_finds_its_own_moves_again_at_once(client, database, make_case, monkeypatch):
    """An import, 账户资料表, a withdrawal, another mapping and a restored package: each is read when it is made,
    as a finding from nothing reads it, and the next opening has nothing left to find."""
    from app import own_transfers
    from test_folder_evidence import accepted
    from test_mirror_pending_groups import export_import
    case_id = make_case("SYN inside, every change")
    asked, opened = _watched(database, monkeypatch)

    def changed(case_id, expected):
        assert asked() and _found(database, case_id) == expected
        with database._lock:
            assert not own_transfers._find(database.con(), int(case_id)) and _found(database, case_id) == expected
        assert opened() == []

    def withdraw(which):
        batches = database.q("select batch_id from import_source_operations where case_id=? and active order by batch_id", [case_id])
        client.delete(f"/api/batches/{batches[which]['batch_id']}", params={"case_id": case_id}).raise_for_status()

    named, unnamed = [("out", True), ("in", True)], [("out", False), ("in", False)]
    book = _csv([*NAMED, "另一账号"], [[*row, SHOP] for row in JIA])
    _import(client, case_id, "book.csv", book)
    changed(case_id, unnamed)  # nothing says that 甲 is the holder
    accepted(client, case_id, [_holders((BANK, CARD, "甲"))], scope_bank=None)
    changed(case_id, named)
    changed(export_import(client, case_id)[1], named)
    accepted(client, case_id, [_holders((BANK, OTHER_CARD, "丙"))], scope_bank=None)
    changed(case_id, unnamed)
    withdraw(-1)
    changed(case_id, named)
    withdraw(0)
    changed(case_id, [])
    # The same book again, its counterparty mapped to the other column.
    preview = client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": ("again.csv", book, "text/csv")}).json()
    mapping = {key: column for key, column in preview["mapping"].items() if key != "counter_card"}
    chosen = {"mode": preview["mode"], "mapping": {**mapping, "counter_account": "另一账号"}}
    client.post(f"/api/v1/cases/{case_id}/imports/{preview['import_id']}/preview", json=chosen).raise_for_status()
    response = client.post(f"/api/v1/cases/{case_id}/imports/{preview['import_id']}/commit", json={**chosen, "mark_accounts": []})
    assert response.status_code < 300, response.text
    while (stage := client.get(f"/api/v1/cases/{case_id}/imports/{preview['import_id']}").json()["stage"]) not in ("done", "failed"):
        time.sleep(0.05)
    assert stage == "done"
    changed(case_id, [])
    assert database.q("select count(*) n from flows where case_id=?", [case_id])[0]["n"] == len(JIA)


def test_a_main_accounts_name_tells_its_own_moves_at_once(client, database, make_case):
    """The book names nobody: only the mark says that the name beside the own number is the account's holder."""
    case_id = make_case("SYN inside, named by the mark")
    head = ["交易时间", "本方账号", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "交易类型"]
    _import(client, case_id, "a.csv", _csv(head, [["2026-01-05 10:00:00", A, A, "合成王五", "出", "300.00", "CNY", "转账"]]))

    def marks():
        return database.q("select own_transfer from effective_flows where case_id=?", [case_id])[0]["own_transfer"]

    def opened():
        with database._lock:
            database._con.close()
            database._con = None
        return marks()
    assert marks() is None and opened() is None
    client.post("/api/main-accounts", json={"case_id": int(case_id), "account": A, "name": "合成王五"}).raise_for_status()
    assert marks() == "out" and opened() == "out"
    client.request("DELETE", "/api/main-accounts", json={"case_id": int(case_id), "account": A}).raise_for_status()
    assert marks() is None and opened() is None


@pytest.mark.parametrize("side,account,card,party", [
    ("own", "6217****9999", "6222000055550005", "6222000055550005"), ("other", "6217****9999", "6222000055550005", "6222000055550005"),
    ("other", "6217****9999", "6222****0005", "6217****9999·")], ids=["own", "other", "both masked"])
def test_a_card_written_whole_names_the_party_of_a_masked_account(client, database, make_case, side, account, card, party):
    """Own or other: the endpoint is the number written whole, the money and its way stay, the masked cell stays readable."""
    from test_mirror_pending_groups import export_import
    from test_trace_review import review
    whole, case_id = "6222000033330003", make_case(f"SYN masked {side}")
    cells = [account, card, whole, ""] if side == "own" else [whole, "", account, card]
    _import(client, case_id, "book.csv", _csv(SPELLED, [
        ["2026-01-05 10:00:00", *cells, "出", "300.00", "700.00", "CNY"],
        ["2026-01-06 10:00:00", *cells, "进", "20.00", "720.00", "CNY"]]))

    def ends(case):
        return database.q_raw("select payer_account,payee_account,amount from effective_flows where case_id=? order by trade_time", [case])
    first, second = found = ends(case_id)
    masked, other = ("payer_account", "payee_account") if side == "own" else ("payee_account", "payer_account")
    assert (first[masked] == party or first[masked].startswith("6217****9999·") and party.endswith("·")) and first[other] == whole
    assert (second[other], second[masked]) == (first[masked], whole)
    assert [format(row["amount"], ".2f") for row in found] == ["300.00", "20.00"]
    [kept] = database.q_raw("select min(id) id from flows where case_id=?", [case_id])
    original = client.get(f"/api/context/{kept['id']}/record/{kept['id']}", params={"case_id": case_id},
                          headers={"X-FundsTrace-Review": review(client, case_id, kept["id"])["review"]["token"]})
    assert original.status_code == 200 and account in original.text, original.text
    _, restored = export_import(client, case_id)
    assert [row["amount"] for row in ends(restored)] == [row["amount"] for row in found]
    if not party.endswith("·"):
        assert ends(restored) == found
