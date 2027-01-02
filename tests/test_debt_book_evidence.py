"""An answer needs a movement in this ledger. A transfer to a card is no card bill."""
from decimal import Decimal
import json

import pytest

from app import source_ledger, table_amount_sign as sign
from app.services import imports
from test_credit_statement_basis_225 import OTHER, OWN
from test_cross_source_support import register, withdraw
from test_debt_direction_243 import case_copy, direction_request, examine, ledger, reopen, statement
from test_row_direction_answer import settle, source
from test_table_structure_reading import lines


FUNDING = "信用卡还款转出账户明细"
BILL = "合成银行信用卡对账单（自动还款账户）"
# Physical positions in ascending time order. The first 79,900.00 has no predecessor.
AMOUNTS = {3: 100, 4: 107, 5: 114, 6: 121, 7: 128, 8: 135, 9: 142}
RISES, FALLS = {4, 5, 7, 8}, {6, 9}


def payments(minuses=(4,), newest=False):
    rows = statement(title="交易流水")[:9]
    for n in minuses:
        rows[n - 1][1] = "-" + rows[n - 1][1]
    if newest:
        rows[2:] = reversed(rows[2:])
    return rows


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("minuses", [(), (4,), (3,), (6,), (3, 6), (4, 6, 9)])
def test_a_missing_step_is_independent_of_unproved_or_contradicted_signs(newest, minuses):
    page = payments(minuses, newest)
    opener, first = (9, 3) if newest else (3, 4)
    steps = AMOUNTS.keys() - {opener}
    records, posted = examine(page)
    assert not posted
    for n in AMOUNTS:
        d = records[n][1]
        assert "again" not in json.loads(d[sign.OPEN_ROW])
        assert d.get(sign.DIRECTION_ASKED_BY) == (str(first) if n in steps - {first} else None)
    for way in ("in", "out"):
        records, posted = examine(page, {opener: way})
        assert set(posted) == {opener} and posted[opener]["amount"] == Decimal("100.00")
        assert (posted[opener]["payee_account"] == OWN) == (way == "in")
        assert all(sign.OPEN_ROW in records[n][1] for n in steps)
        assert sign.BOOK_KIND_FIELD not in records[opener][1]
    records, posted = examine(page, {first: "in" if newest else "out"})
    assert set(posted) == steps and sign.OPEN_ROW in records[opener][1]
    assert {n for n, row in posted.items() if row["payee_account"] == OWN} == ({3, 6} if newest else FALLS)
    assert sum(row["amount"] for row in posted.values()) == Decimal("747.00")


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("minuses", [(3, 6, 9), (4, 5, 7, 8)])
def test_consistent_signs_can_stand_for_a_step_in_either_print_order(newest, minuses):
    # The first print uses minus for a fall. The other uses it for a rise.
    page = payments(minuses, newest)
    records, posted = examine(page)
    assert not posted
    assert all(records[n][1].get(sign.DIRECTION_ASKED_BY) == "3" for n in range(4, 10))
    records, posted = examine(page, {3: "in"})
    assert posted.keys() == AMOUNTS.keys()
    assert {n for n, row in posted.items() if row["payee_account"] == OWN} == {3, 6, 9}
    for n, row in posted.items():
        assert row["amount"] == Decimal(AMOUNTS[12 - n if newest else n])
        assert sign.user_told(records[n][1]) and (sign.ANSWER in records[n][1]) == (n == 3)


@pytest.mark.parametrize("other_currency", [True, False])
def test_a_second_book_cannot_supply_the_missing_minus(other_currency):
    # Each book shows only one negative step. Pooling the two would reach the threshold.
    page = payments((6,))[:6]
    assert set(examine(page, {3: "in"})[1]) == {3}
    page[1].append("币种")
    for row in page[2:]:
        row.append("CNY")
    other = [row.copy() for row in page[2:]]
    for row in other:
        if other_currency:
            row[-1] = "USD"
        else:
            row[3] = "6200000000000003"
    page.extend(other)
    for opener in (3, 7):
        records, posted = examine(page, {opener: "in"})
        assert set(posted) == {opener}
        assert posted[opener]["currency"] == ("USD" if other_currency and opener == 7 else "CNY")
        assert all(sign.OPEN_ROW in records[n][1] for n in set(range(3, 11)) - {opener})


def test_historical_reader_preserves_both_original_interpretations():
    records, posted = examine(payments(), reading=31)
    assert not posted
    assert [json.loads(records[n][1][sign.OPEN_ROW]).get("again") for n in AMOUNTS] == [None] + [3] * 6
    assert examine(payments(), {3: "in"}, reading=31)[1].keys() == AMOUNTS.keys()
    records, posted = examine(statement("可用余额", FUNDING)[:6], reading=31)
    assert set(posted) == {3, 4, 5, 6} and all(records[n][1][sign.BOOK_KIND_FIELD] == "liability" for n in posted)


@pytest.mark.parametrize("title", [
    FUNDING, "贷记卡还款资金划出明细", "信用卡自动还款转出流水", "转出至信用卡还款",
    "信用卡还款转出", "信用卡还款（转出账户）", "对方银行信用卡账单", "贷款还款明细",
    "还款转出至合成银行信用卡账单", "转出至合成银行贷记卡明细",
])
def test_repayment_and_outgoing_titles_never_speak_for_a_credit_book(title):
    for heading in ("可用余额", "余额"):
        rows = statement(heading, title)[:6]
        records, posted = examine(rows)
        assert not posted
        for n in range(3, 7):
            d = records[n][1]
            assert sign.OPEN_ROW in d and not {sign.BOOK_KIND_FIELD, sign.BOOK_NAMED_FIELD} & d.keys()


def test_a_funding_book_keeps_its_own_written_directions():
    page = statement("可用余额", FUNDING)[:6]
    page[1].append("收支方向")
    for row, flag in zip(page[2:], ("支出", "收入", "支出", "支出"), strict=True):
        row.append(flag)
    records, posted = examine(page)
    assert set(posted) == {3, 4, 5, 6}
    assert {n for n, row in posted.items() if row["payee_account"] == OWN} == {4}
    for n in posted:
        d = records[n][1]
        assert d["direction_basis"] == "explicit_direction" and sign.BOOK_KIND_FIELD not in d


def repeated(title):
    page = []
    for month, section in enumerate((BILL, title, BILL), 1):
        rows = statement("可用余额", section)[:6]
        for row in rows[2:]:
            row[0] = row[0].replace("2024-03-", f"2024-{month:02d}-")
        page.extend(rows)
    return page


def test_a_funding_section_between_identical_statements_has_its_own_role():
    for votes in ({}, {3: "out"}, {15: "out"}):
        records, posted = examine(repeated(FUNDING), votes)
        assert set(posted) == {3, 4, 5, 6, 15, 16, 17, 18}
        for n in range(9, 13):
            d = records[n][1]
            assert sign.OPEN_ROW in d and sign.BOOK_KIND_FIELD not in d
        for n, row in posted.items():
            d = records[n][1]
            assert row["balance"] is None and d[sign.BOOK_NAMED_FIELD] == "title"
            assert (row["payee_account"] == OWN) == (n in {3, 6, 15, 18} - votes.keys())
            assert (sign.ANSWER in d) == (n in votes)
            if n not in votes:
                assert d["direction_basis"] == sign.CARD_BASIS


def test_opener_and_proved_steps_change_and_undo_separately(client, database, make_case):
    case = int(make_case("Synthetic sign disagreement"))
    root = f"/api/v1/cases/{case}"
    raw = lines(*payments())
    initial = register(client, case, ("generic.csv", raw))

    def check(opener=None, step=None):
        reopen(database)
        active = source(database, case)
        receipt = imports.progress(case, active)["result"]
        assert receipt["batch_id"] == initial["batch_id"] and receipt["readings"]["amount_sign"] == sign.READING
        assert client.get(root + f"/sources/{active}/file").raise_for_status().content == raw
        journal = ledger(database, case)
        rows = {r["source_row"]: r for r in journal if r["source_row"] >= 3}
        assert rows.keys() == AMOUNTS.keys() and len(journal) == 8
        booked = ({3} if opener else set()) | (RISES | FALLS if step else set())
        waiting = AMOUNTS.keys() - booked
        amount = Decimal(100 if opener else 0) + Decimal(747 if step else 0)
        assert {n for n, r in rows.items() if r["amount"] is not None} == booked
        stats = client.get(root + "/stats").raise_for_status().json()
        assert stats["flows"] == len(booked)
        assert stats["amount_totals"] == ([{"currency": "CNY", "amount": f"{amount:.2f}"}] if booked else [])
        pending = source_ledger.open_rows(case)
        assert [(r["source_row"], Decimal(r["amount"])) for r in pending] == [(n, AMOUNTS[n]) for n in sorted(waiting)]
        assert source_ledger.open_row_totals(pending) == (
            [{"currency": "CNY", "count": len(waiting), "amount": f"{847 - amount:.2f}"}] if waiting else [])
        assert source_ledger.question_counts(source_ledger.open_questions(case)) == (
            {"CNY": int(not opener) + int(not step)} if waiting else {})
        for n, r in rows.items():
            d = json.loads(r["details_json"])
            assert d.get(sign.DIRECTION_ASKED_BY) == ("4" if n > 4 and not step else None)
            if n == 4:
                assert d["source_signed_amount"] == "-107.00"
            if n in waiting:
                assert sign.OPEN_ROW in d and sign.ANSWER not in d
                continue
            received = opener == "in" if n == 3 else (n in RISES) == (step == "in")
            assert (r["payer_account"], r["payee_account"]) == ((OTHER, OWN) if received else (OWN, OTHER))
            assert r["currency"] == "CNY" and r["amount"] == AMOUNTS[n]
            assert sign.user_told(d) and sign.answered(d.get(sign.ANSWER)) == {3: opener, 4: step}.get(n)
            if n == 3:
                assert sign.BOOK_KIND_FIELD not in d
            elif n > 4:
                assert d["sign_convention"] == sign.FOLLOWED_TABLE.format(4)
        return journal

    before = check()
    settle(client, database, case, "in", row=3)
    changed = check("in")
    assert direction_request(client, case, initial["source_id"], 3, "out").status_code == 404
    copy = case_copy(client, database, case)
    settle(client, database, case, "out", row=3)
    check("out")
    settle(client, database, case, "out", row=4)
    check("out", "out")
    settle(client, database, case, None, row=3)
    check(step="out")
    settle(client, database, case, "in", row=4)
    check(step="in")
    settle(client, database, case, None, row=4)
    assert check() == before
    assert withdraw(client, case, initial) == 200
    reopen(database)
    assert not ledger(database, case) and not source_ledger.open_questions(case)
    assert ledger(database, copy) == changed


def test_funding_transfer_waits_after_commit_and_restore(client, database, make_case):
    case = int(make_case("Synthetic funding transfer"))
    raw = lines(*statement("可用余额", FUNDING)[:6])
    initial = register(client, case, ("transfer.csv", raw))
    reopen(database)
    root = f"/api/v1/cases/{case}"
    assert client.get(root + f"/sources/{initial['source_id']}/file").raise_for_status().content == raw
    assert client.get(root + "/stats").raise_for_status().json()["amount_totals"] == []
    snapshot = ledger(database, case)
    assert len(snapshot) == 5 and all(r["amount"] is None for r in snapshot)
    assert all(sign.BOOK_KIND_FIELD not in json.loads(r["details_json"]) for r in snapshot)
    copy = case_copy(client, database, case)
    for cid in (case, copy):
        assert source_ledger.open_row_totals(source_ledger.open_rows(cid)) == [
            {"currency": "CNY", "count": 4, "amount": "442.00"}]
    assert withdraw(client, case, initial) == 200
    reopen(database)
    assert not ledger(database, case) and ledger(database, copy) == snapshot


@pytest.mark.parametrize("title", [
    "合成银行贷记卡交易明细", "信用卡账单明细 账单日：每月5日", "账单日：每月5日", "账户类型：信用卡",
])
def test_issuer_and_bill_declarations_keep_provisional_actions(title):
    records, posted = examine(statement("可用余额", title)[:6])
    assert set(posted) == {3, 4, 5, 6}
    assert {n for n, row in posted.items() if row["payee_account"] == OWN} == {3, 6}
    for n, row in posted.items():
        d = records[n][1]
        assert row["balance"] is None and d["direction_basis"] == sign.CARD_BASIS
        assert d[sign.BOOK_KIND_FIELD] == "liability" and (sign.QUESTION in d) == (n == 3)
        assert d.get(sign.DIRECTION_ASKED_BY) == (None if n == 3 else "3")


def test_old_funding_receipt_is_kept_for_review_when_a_reread_would_drop_payments(
        client, database, make_case, monkeypatch):
    from app.services import upgrade_reread
    from test_debt_history_243 import previous_reading
    from test_upgrade_reread import status

    case = int(make_case("Synthetic saved funding account"))
    raw = lines(*statement("可用余额", FUNDING)[:6])
    with monkeypatch.context() as old:
        previous_reading(old)
        initial = register(client, case, ("funding.csv", raw))
        reopen(database)
    sid = initial["source_id"]
    frozen = imports.progress(case, sid)["result"]
    assert frozen["readings"]["amount_sign"] == "amount-sign-reading-v31"
    journal = ledger(database, case)
    assert [(r["source_row"], r["amount"]) for r in journal if r["amount"] is not None] == [
        (3, 100), (4, 107), (5, 114), (6, 121)]
    assert upgrade_reread.run_pending()["reread"] == 1
    reopen(database)
    [review] = status(client, case)["needs_review"]
    assert (review["source_id"], review["reason"]) == (sid, "reread_loses_payments")
    assert source(database, case) == sid and ledger(database, case) == journal
    assert imports.progress(case, sid)["result"] == frozen
    assert client.get(f"/api/v1/cases/{case}/sources/{sid}/file").raise_for_status().content == raw
    assert withdraw(client, case, initial) == 200
    reopen(database)
    assert not ledger(database, case)
