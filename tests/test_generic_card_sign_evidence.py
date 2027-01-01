"""A generic card needs its own independently checked sign convention.

All seven cells are retained, including the opener with no earlier balance.
The six posted changes have three spends and three repayments in either order.
"""
import json
from decimal import Decimal

import pytest

from app import source_ledger, table_amount_sign as sign
from app.services import upgrade_reread
from test_credit_statement_basis_225 import JOINED
from test_cross_source_support import register, withdraw
from test_debt_direction_243 import case_copy, direction_request, examine, ledger, pairs, reopen
from test_debt_history_243 import previous_reading
from test_explicit_direction_headings_132 import CARD_AMOUNTS, CARD_BALANCES, OTHER, OWN, card, check_stored_card
from test_printed_clock_118 import _before_hour_reading
from test_row_direction_answer import ask, settle, source
from test_table_currency_region_lifecycle import receipt
from test_table_structure_reading import lines
from test_upgrade_reread import facts, status


GENERIC, BILL = "银行卡", "信用卡对账单"
SPENT, REPAID = {3, 5, 6, 8}, {4, 7, 9}


def page(minuses, *, title=GENERIC, memo="消费", newest=False, plus=True):
    rows = card(title)
    rows[2][2] = memo
    for n, row in enumerate(rows[2:], 3):
        row[1] = ("-" if n in minuses else "+" if plus else "") + row[1]
    if newest:
        rows[2:] = reversed(rows[2:])
    return rows


def positions(records, posted, rows, newest, opening):
    first = 9 if newest else 3
    assert set(records) == {1, *range(3, 10)}
    assert set(posted) == set(range(3, 10)) - ({first} if not opening else set())
    assert sum(r["amount"] for r in posted.values()) == Decimal("326.28" if opening else "291.27")
    for n in range(3, 10):
        source_line = 12 - n if newest else n
        d = records[n][1]
        assert sign.DIRECTION_ASKED_BY not in d
        assert d[sign.BOOK_KIND_FIELD] == "liability"
        assert d.get(sign.BOOK_NAMED_FIELD) == ("title" if rows[0][0] == BILL else None)
        if rows[n - 1][1].startswith(("+", "-")):
            assert d["source_signed_amount"] == rows[n - 1][1]
        if n == first and not opening:
            assert records[n][0] == ("negative_amount" if rows[n - 1][1].startswith("-") else "missing_direction")
            assert d["direction_basis"] == "undetermined" and "sign_convention" not in d
            pending = json.loads(d[sign.OPEN_ROW])
            assert "again" not in pending
            assert (pending["currency"], pending["amount"], pending["balance"]) == ("CNY", "35.01", "1035.01")
            question = json.loads(d[sign.QUESTION])
            assert question["candidates"] == ["in", "out"] and question["field"] == "direction"
            cells = {c["column"]: c["raw"] for c in question["cells"]}
            assert (cells[2], cells[6]) == (rows[n - 1][1], "1035.01")
            continue
        r = posted[n]
        assert r["amount"] == abs(CARD_AMOUNTS[source_line - 3]) and r["currency"] == "CNY"
        assert r["balance"] == CARD_BALANCES[source_line - 3]
        incoming = opening == "in" if n == first else source_line in REPAID
        assert (r["payer_account"], r["payee_account"]) == ((OTHER, OWN) if incoming else (OWN, OTHER))
        assert str(r["trade_time"]) == rows[n - 1][0]
        if n != first:
            assert d["direction_basis"] == "source_running_balance"
            assert not {sign.OPEN_ROW, sign.QUESTION, sign.ANSWER} & d.keys()


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("title", [GENERIC, BILL])
@pytest.mark.parametrize("negative_is_spend", [False, True])
def test_either_proved_sign_precedes_a_memo(title, newest, negative_is_spend):
    first = 9 if newest else 3
    marks = SPENT if negative_is_spend else REPAID
    for memo, incoming in (("消费", False), ("", False), ("还款", False), ("消费", True), ("还款", True)):
        rows = page(marks ^ {3} if incoming else marks, title=title, memo=memo, newest=newest)
        records, posted = examine(rows)
        positions(records, posted, rows, newest, "in" if incoming else "out")
        d = records[first][1]
        assert d["direction_basis"] == "source_amount_sign"
        convention = d["sign_convention"]
        assert ("正为本方收入、负为本方付出" if negative_is_spend else "正为本方付出、负为本方收入") in convention
        opposed = memo == ("消费" if incoming else "还款")
        assert (sign.QUESTION in d) == opposed
        assert ("摘要与此相反" in convention) == opposed and "一致" not in convention
        if opposed:
            q = json.loads(d[sign.QUESTION])
            assert q["field"] == "direction" and "相反" in q["reason"]
            assert {cell["column"]: cell["raw"] for cell in q["cells"]} == {
                2: rows[first - 1][1], 3: memo, 6: "1035.01"}


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("title", [GENERIC, "VISA交易明细", "白金卡交易明细"])
def test_one_mark_or_a_contrary_step_cannot_settle_a_generic_opening(title, newest):
    for marks, plus, memo in (({3}, False, "消费"), ({3}, False, "还款"), ({3}, False, ""),
                              (set(), True, "消费"), (REPAID | {5}, True, "消费"), (SPENT | {7}, True, "还款")):
        rows = page(marks, title=title, plus=plus, memo=memo, newest=newest)
        records, posted = examine(rows)
        positions(records, posted, rows, newest, None)


def test_one_opposing_step_in_eleven_still_defeats_the_convention():
    from test_debt_direction_243 import statement

    rows = statement(title=GENERIC)
    for n, row in enumerate(rows[2:], 3):
        # One anomalous minus on a purchase. Ten agreements cannot erase it.
        row[1] = ("-" if n in {3, 4, 6, 9, 12} else "+") + row[1]
    records, posted = examine(rows)
    assert set(posted) == set(range(4, 15))
    assert sign.OPEN_ROW in records[3][1] and records[3][1]["source_signed_amount"] == "-100.00"
    assert {n for n, r in posted.items() if r["payee_account"] == rows[2][3]} == {6, 9, 12}
    assert all(records[n][1]["direction_basis"] == sign.RUNNING_BASIS for n in posted)


def test_a_mark_on_an_explicit_bill_still_allows_a_provisional_action():
    for memo, way in (("消费", "out"), ("还款", "in")):
        rows = page({3}, title=BILL, memo=memo, plus=False)
        records, posted = examine(rows)
        positions(records, posted, rows, False, way)
        d = records[3][1]
        assert d["direction_basis"] == sign.CARD_BASIS and d["sign_convention"] == sign.CARD_ACTION_CONVENTION
        assert sign.QUESTION in d and d["source_signed_amount"] == "-35.01"


@pytest.mark.parametrize("minuses,flagged", [(SPENT, {5, 6}), (SPENT, {5}), (REPAID, {4, 7}), (REPAID, {4})])
def test_a_written_side_cannot_supply_the_second_minus(minuses, flagged):
    rows = page(minuses)
    rows[1].append("收支方向")
    for n, row in enumerate(rows[2:], 3):
        row.append(("支出" if n in SPENT else "收入") if n in flagged else "")
    records, posted = examine(rows)
    assert set(posted) == set(range(3 if len(flagged) == 1 else 4, 10))
    for n in range(4, 10):
        assert (posted[n]["payer_account"] == OWN) == (n in SPENT)
        assert records[n][1]["direction_basis"] == ("explicit_direction" if n in flagged else sign.RUNNING_BASIS)
        assert records[n][1]["source_signed_amount"] == rows[n - 1][1]
        assert sign.QUESTION not in records[n][1]
    assert (sign.OPEN_ROW in records[3][1]) == (len(flagged) == 2)


@pytest.mark.parametrize("split", ["account", "currency", "header"])
def test_a_convention_stops_at_a_different_book_or_header(split):
    left = page(SPENT)
    right = page({3}, plus=False)
    if split == "currency":
        for table, currency in ((left, "CNY"), (right, "USD")):
            table[1].append("币种")
            for row in table[2:]:
                row.append(currency)
    for row in right[2:]:
        if split == "account":
            row[3] = "6200900000000003"
        row[0] = row[0].replace("04-", "05-")
    rows = left + (right if split == "header" else right[2:])
    first = 12 if split == "header" else 10
    records, posted = examine(rows)
    assert set(posted) == set(range(3, 10)) | set(range(first + 1, first + 7))
    assert records[3][1]["direction_basis"] == sign.SIGN_BASIS and posted[3]["payer_account"] == OWN
    waiting = records[first][1]
    assert waiting["source_signed_amount"] == "-35.01" and sign.DIRECTION_ASKED_BY not in waiting
    assert json.loads(waiting[sign.OPEN_ROW])["currency"] == ("USD" if split == "currency" else "CNY")
    for n in range(first + 1, first + 7):
        row = posted[n]
        assert row["currency"] == ("USD" if split == "currency" else "CNY")
        assert row["self_account"] == right[2][3]
        assert row["amount"] == abs(CARD_AMOUNTS[n - first])
        assert (row["payee_account"] == right[2][3]) == (n - first + 3 in REPAID)


@pytest.mark.parametrize("first_proved", [False, True])
def test_identical_opening_cells_cannot_borrow_a_convention_from_another_header(first_proved):
    supported, isolated = page(SPENT), page({3})
    assert supported[2:4] == isolated[2:4] and supported[4] != isolated[4]
    for title in (GENERIC, BILL):
        supported[0][0] = title
        rows = supported + isolated if first_proved else isolated + supported
        records, posted = examine(rows)
        good, held = (3, 12) if first_proved else (12, 3)
        assert set(posted) == (set(range(3, 10)) | set(range(12, 19))) - {held}
        assert posted[good]["payer_account"] == OWN and records[good][1]["direction_basis"] == sign.SIGN_BASIS
        d = records[held][1]
        assert d["source_signed_amount"] == "-35.01" and d["direction_basis"] == "undetermined"
        assert "again" not in json.loads(d[sign.OPEN_ROW]) and sign.DIRECTION_ASKED_BY not in d


@pytest.mark.parametrize("marks", [set(), {3}, SPENT])
def test_exact_printed_pairs_override_neighbors_and_an_opposed_pair_vetoes_the_book(marks):
    for before in ("1000.00", "1070.02", "1000.01"):
        rows = page(marks, plus=marks == SPENT)
        rows[1][5:] = ["交易前账面余额", "交易后账面余额"]
        for row, prior in zip(rows[2:], [before, *map(str, CARD_BALANCES[:-1])], strict=True):
            row.insert(5, prior)
        records, posted = examine(rows)
        if before == "1070.02":
            assert not posted
            assert all(sign.OPEN_ROW in records[n][1] for n in range(3, 10))
            continue
        assert set(posted) == set(range(3 if before == "1000.00" else 4, 10))
        for n, r in posted.items():
            assert r["amount"] == abs(CARD_AMOUNTS[n - 3]) and r["balance"] == CARD_BALANCES[n - 3]
            assert (r["payee_account"] == OWN) == (n in REPAID)
            assert records[n][1]["direction_basis"] == sign.WITNESS_BASIS
        if before == "1000.01":
            code, d = records[3]
            assert code == "balance_amount_conflict" and d["balance_basis"] == "same_entry_conflict"
            assert not {sign.OPEN_ROW, sign.QUESTION, sign.DIRECTION_ASKED_BY} & d.keys()


@pytest.mark.parametrize("marks", [SPENT, REPAID])
def test_an_opposed_memo_cannot_reverse_a_checked_step_on_a_sparse_bill(marks):
    rows = page(marks, title=BILL)
    for row in rows[2:]:
        row[2] = ""
    rows[4][2] = "还款"  # Debt rises by 25.03, even though this is the only summary.
    records, posted = examine(rows)
    assert set(posted) == set(range(3, 10))
    assert {n for n, r in posted.items() if r["payer_account"] == OWN} == SPENT
    assert {n for n, (_, d) in records.items() if sign.QUESTION in d} == {5}
    assert records[5][1]["direction_basis"] == sign.RUNNING_BASIS
    assert json.loads(records[5][1][sign.QUESTION])["reason"] == sign.CARD_STEP_REASON


def test_an_explicit_class_outranks_the_proved_sign_and_retains_the_conflict():
    rows = page(SPENT, memo="")
    rows[1].append("交易类型")
    for n, row in enumerate(rows[2:], 3):
        row.append("收入" if n == 3 else "")
    records, posted = examine(rows)
    positions(records, posted, rows, False, "in")
    d = records[3][1]
    assert d["direction_basis"] == sign.KIND_BASIS
    assert "交易类型" in d["sign_convention"] and "相反" in json.loads(d[sign.QUESTION])["reason"]


def test_a_previous_answer_cannot_replace_a_now_proved_direction():
    rows = page(SPENT)
    records, posted = examine(rows, {3: "in"})
    positions(records, posted, rows, False, "out")
    d = records[3][1]
    assert d["direction_basis"] == sign.SIGN_BASIS
    assert not {sign.QUESTION, sign.ANSWER} & d.keys()


@pytest.mark.parametrize("minus", [None, "消费", "还款"])
def test_reprinting_a_purchase_and_the_only_repayment_does_not_identify_a_debt(minus):
    original = pairs(JOINED[1:4])
    for row in original[2:]:
        if minus:
            row[1] = ("-" if row[2] == minus else "+") + row[1]
    for page_rows in (original, original + original[-2:]):
        records, posted = examine(page_rows)
        assert not posted
        assert set(records) == {1, *range(3, len(page_rows) + 1)}
        for n in range(3, len(page_rows) + 1):
            d = records[n][1]
            assert sign.BOOK_KIND_FIELD not in d and sign.OPEN_ROW in d
            assert Decimal(json.loads(d[sign.OPEN_ROW])["amount"]) == abs(Decimal(page_rows[n - 1][1]))


def test_one_checked_negative_printed_twice_is_one_witness():
    rows = page(SPENT)
    rows[1].append("收支方向")
    for n, row in enumerate(rows[2:], 3):
        row.append("支出" if n in {5, 6} else "")
    rows.insert(8, rows[7].copy())
    records, posted = examine(rows)
    assert set(records) == {1, *range(3, 11)}
    assert 3 not in posted and sign.OPEN_ROW in records[3][1]
    assert records[8][1]["source_signed_amount"] == records[9][1]["source_signed_amount"] == "-37.06"


@pytest.mark.parametrize("raw", ["－35.01", "−35.01", "(35.01)", "35.01-"])
def test_the_original_negative_notation_survives_the_hold(raw):
    rows = page(set(), plus=False)
    rows[2][1] = raw
    records, posted = examine(rows)
    assert set(posted) == set(range(4, 10))
    code, d = records[3]
    assert code == "negative_amount" and d["source_signed_amount"] == raw
    assert json.loads(d[sign.OPEN_ROW])["amount"] == "35.01"
    assert next(c["raw"] for c in json.loads(d[sign.QUESTION])["cells"] if c["role"] == "amount") == raw


def test_old_card_with_seven_entries_cannot_lose_its_opener_silently(client, database, make_case, monkeypatch):
    cid = int(make_case("Synthetic historical card with seven postings"))
    raw = lines(*card(GENERIC))
    with monkeypatch.context() as old:
        previous_reading(old)
        _before_hour_reading(old, 35, 124)
        initial = register(client, cid, ("old-card.csv", raw))
        reopen(database)
    original = initial["source_id"]
    saved = receipt(client, cid, original)
    assert saved["readings"]["table_structure"] == "table-structure-reading-v35"
    assert saved["readings"]["amount_sign"] == "amount-sign-reading-v31"
    assert saved["table_summary"]["currency_direction_totals"] == {"CNY": {"in": "214.14", "out": "112.14"}}
    before = facts(database, cid), ledger(database, cid)
    check_stored_card(database, cid, original, historical=True)
    assert upgrade_reread.run_pending()["reread"] == 1
    reopen(database)
    [pending] = status(client, cid)["needs_review"]
    assert (pending["source_id"], pending["reason"]) == (original, "reread_loses_payments")
    assert source(database, cid) == original and (facts(database, cid), ledger(database, cid)) == before
    assert receipt(client, cid, original) == saved
    assert client.get(f"/api/v1/cases/{cid}/sources/{original}/file").raise_for_status().content == raw
    assert withdraw(client, cid, initial) == 200
    reopen(database)
    assert not ledger(database, cid)


@pytest.mark.parametrize("isolated", [True, False], ids=["unsupported-minus", "opposed-memo"])
def test_the_opening_alone_can_be_answered_restored_and_withdrawn(client, database, make_case, isolated):
    cid = int(make_case("Synthetic card sign with separate opening"))
    root = f"/api/v1/cases/{cid}"
    rows = page({3} if isolated else SPENT, plus=not isolated, memo="消费" if isolated else "还款")
    raw = lines(*rows)
    initial = register(client, cid, ("marked.csv", raw))

    def verify(answer=None):
        reopen(database)
        active = source(database, cid)
        result = receipt(client, cid, active)
        assert (result["source_id"], result["batch_id"]) == (active, initial["batch_id"])
        assert result["readings"]["amount_sign"] == "amount-sign-reading-v33"
        assert client.get(root + f"/sources/{active}/file").raise_for_status().content == raw
        held = isolated and answer is None
        stats = client.get(root + "/stats").raise_for_status().json()
        assert stats["flows"] == (6 if held else 7)
        assert stats["amount_totals"] == [{"currency": "CNY", "amount": "291.27" if held else "326.28"}]
        assert result["table_summary"]["currency_direction_totals"] == {"CNY": {
            "in": "249.15" if answer == "in" else "214.14",
            "out": "77.13" if held or answer == "in" else "112.14"}}
        assert [(r["source_row"], r["amount"]) for r in source_ledger.open_rows(cid)] == ([(3, "35.01")] if held else [])
        assert [(q["record_no"], q["state"]) for q in source_ledger.open_questions(cid)] == (
            [] if answer else [(2, "pending" if held else "counted")])
        journal = ledger(database, cid)
        assert [(r["source_row"], r["record_no"]) for r in journal[1:]] == [(n, n - 1) for n in range(3, 10)]
        for n, r in enumerate(journal[1:], 3):
            d = json.loads(r["details_json"])
            assert sign.DIRECTION_ASKED_BY not in d and d[sign.BOOK_KIND_FIELD] == "liability"
            assert (sign.QUESTION in d) == (n == 3 and answer is None)
            assert sign.answered(d.get(sign.ANSWER)) == (answer if n == 3 else None)
            if n == 3:
                assert d["source_signed_amount"] == "-35.01"
                assert d["direction_basis"] == ("undetermined" if isolated or answer else sign.SIGN_BASIS)
                if held:
                    assert r["amount"] is None and r["disposition"] == "unresolved"
                    continue
            else:
                assert d["direction_basis"] == sign.RUNNING_BASIS and not sign.user_told(d)
            assert r["amount"] == abs(CARD_AMOUNTS[n - 3]) and r["currency"] == "CNY"
            assert r["balance"] == CARD_BALANCES[n - 3]
            incoming = answer == "in" if n == 3 else n in REPAID
            assert (r["payer_account"], r["payee_account"]) == ((OTHER, OWN) if incoming else (OWN, OTHER))
        return journal

    before = verify()
    assert ask(client, database, cid, "out", row=4).status_code == 409
    settle(client, database, cid, "in")
    changed = verify("in")
    assert direction_request(client, cid, initial["source_id"], 3, "out").status_code == 404
    restored = case_copy(client, database, cid)
    settle(client, database, cid, "out")
    verify("out")
    settle(client, database, cid, None)
    assert verify() == before
    assert withdraw(client, cid, initial) == 200
    reopen(database)
    assert not ledger(database, cid) and not source_ledger.open_questions(cid)
    assert not database.q_raw("select id from case_effective_flows(?)", [cid])
    assert ledger(database, restored) == changed
