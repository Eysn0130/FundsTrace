"""Separate a card's actions, posted steps, unresolved openings and loan questions.

Every amount and side below is taken from the synthetic cells or the printed
actions. No direction, expected grouping or book type comes from the reader.
"""
from decimal import Decimal
import io
import json

import pytest

from app import account_identity, case_packages, source_ledger, table_amount_sign as sign, table_contracts
from app.services import imports
from test_confirmed_totals import shown
from test_credit_statement_basis_225 import GAPS, JOINED, OTHER, OWN, PAIR
from test_cross_source_support import cold_reopen, register, withdraw
from test_row_direction_answer import ask, settle, source
from test_table_structure_reading import lines


TITLE = "信用卡对账单"
HEAD = ["交易时间", "交易金额", "摘要", "账号", "对方账号"]
ACTIONS = ["还款", "消费", "消费"] * 4
BALANCES = [79900, 80007, 80121, 80000, 80128, 80263, 80121, 80270, 80426, 80263, 80433, 80610]
IN = {3, 6, 9, 12}
STEPS = set(range(4, 15))


def statement(heading="余额", title=TITLE):
    return [[title], [*HEAD, heading], *[
        [f"2024-03-{day:02} 09:30:05", f"{93 + 7 * day}.00", action, OWN, OTHER, f"{balance}.00"]
        for day, (action, balance) in enumerate(zip(ACTIONS, BALANCES, strict=True), 1)]]


def pairs(entries, title="银行卡", *, headings=PAIR, start=3):
    return [[title], [*HEAD, *headings], *[
        [f"2025-02-{day:02} 09:00:00", amount, memo, OWN, OTHER, before, after]
        for day, (memo, amount, before, after) in enumerate(entries, start)]]


def examine(cells, votes=None, *, reading=True):
    parsed = imports._parse(io.BytesIO(lines(*cells)), suffix=".csv", source_name="synthetic.csv",
                            table_profile=imports.TABLE_PROFILE, amount_sign=reading,
                            region_readings={"row_directions": {("table.csv", n): way for n, way in (votes or {}).items()}})
    try:
        plan = parsed[0].attrs["table_plan"]
        rows = {r["record_no"]: r["source_row"] for r in plan["records"]}
        posted = {rows[r["_source_row"]]: dict(r) for r in parsed[4]}
        records = {r["source_row"]: (r["reason_code"], dict(r["details"])) for r in plan["records"]}
        assert len(posted) == len(parsed[4])
        return records, posted
    finally:
        imports._close_staging(parsed)


@pytest.mark.parametrize("pos,before", [(3, "107.04"), (4, "100.01"), (5, "110.16"), (6, "120.31")])
def test_one_cent_conflict_cannot_be_voted_away_or_repaired_by_a_neighbor(pos, before):
    book = pairs(JOINED[:4])
    book[pos - 1][5] = before
    records, posted = examine(book)
    assert not posted
    reason, bad = records[pos]
    assert reason == "balance_amount_conflict" and bad["balance_basis"] == "same_entry_conflict"
    assert not {sign.OPEN_ROW, sign.QUESTION, sign.DIRECTION_ASKED_BY} & bad.keys()
    assert all(sign.BOOK_KIND_FIELD not in d for _, d in records.values())
    assert all(d.get(sign.DIRECTION_ASKED_BY) != str(pos) for _, d in records.values())


def test_a_written_direction_survives_a_cent_conflict_but_an_unwritten_one_waits():
    # Card-matrix B23/B24. The separate loan ticket uses an unrelated ledger.
    for written in (False, True):
        head = [*HEAD, *reversed(PAIR)]
        row = ["2025-02-03 09:00:00", "10.15", "其他", OWN, OTHER, "89.84", "100.00"]
        if written:
            head.append("收支方向")
            row.append("支出")
        records, posted = examine([["借记卡交易明细"], head, row])
        reason, d = records[3]
        if written:
            assert reason == "transaction_valid" and d["balance_basis"] == table_contracts.BREAKPOINT_BASIS
            assert d["direction_basis"] == "explicit_direction" and posted[3]["payer_account"] == OWN
            assert posted[3]["amount"] == Decimal("10.15")
        else:
            assert reason == "balance_amount_conflict" and not posted
            assert sign.QUESTION not in d and sign.OPEN_ROW not in d
            observed = json.loads(d["balance_chain_row"])
            assert (observed["amount"], observed["currency"], observed["balance"]) == ("10.15", "CNY", "89.84")


@pytest.mark.parametrize("title", [
    "银行卡还款账户", "借记卡自动还款账户", "信用卡扣款账户", "对方信用卡账号",
    "信用卡关联账户", "贷款还款账户", "借记卡还信用卡", "借记卡账户（信用卡还款）",
])
def test_a_funding_or_other_party_title_is_not_a_statement(title):
    records, posted = examine(statement(title=title))
    assert not posted
    assert all(sign.BOOK_KIND_FIELD not in d and sign.BOOK_NAMED_FIELD not in d for _, d in records.values())


@pytest.mark.parametrize("index,opposite", [(0, "92.95"), (2, "130.45")])
def test_bare_before_balance_can_oppose_but_cannot_prove_a_card(index, opposite):
    book = pairs(JOINED, headings=("交易前余额", "交易后余额"))
    assert set(examine(book)[1]) == set(range(4, 9))
    book[index + 2][5] = opposite
    assert not examine(book)[1]


def test_equal_cent_steps_need_both_kinds_of_action_and_no_contradiction():
    cells = [["银行卡"], [*HEAD, "余额"]]
    for day, (action, left) in enumerate(zip(
            ["其他", "消费", "消费", "还款", "消费", "还款", "消费", "还款"],
            ["00", "01", "02", "01", "02", "01", "02", "01"], strict=True), 1):
        cells.append([f"2025-02-{day:02} 09:00:00", "0.01", action, OWN, OTHER, f"100.{left}"])
    records, posted = examine(cells)
    assert set(posted) == set(range(4, 11))
    assert {n for n, row in posted.items() if row["payee_account"] == OWN} == {6, 8, 10}
    assert all(not {sign.QUESTION, sign.DIRECTION_ASKED_BY} & records[n][1].keys() for n in posted)
    for row in cells[2:]:
        row[2] = "其他"
    records, posted = examine(cells)
    assert any(sign.QUESTION in records[n][1] for n in posted)


def test_an_unsigned_opener_is_independent_from_a_balance_orientation():
    book = statement(title="交易流水")
    records, posted = examine(book)
    assert not posted
    for n in {3, *STEPS}:
        d = records[n][1]
        assert d.get(sign.DIRECTION_ASKED_BY) == ("4" if n > 4 else None)
        assert "again" not in json.loads(d[sign.OPEN_ROW])
    assert set(examine(book, {3: "out"})[1]) == {3}
    for answer, incoming in [("out", IN - {3}), ("in", STEPS - IN)]:
        _, posted = examine(book, {4: answer})
        assert posted.keys() == STEPS
        assert {n for n, row in posted.items() if row["payee_account"] == OWN} == incoming


def test_f53_does_not_adopt_a_step_or_an_answer_from_another_book():
    for currency in (False, True):
        book = statement("可用余额")
        if currency:
            book[1].append("币种")
        for n, cells in enumerate(book[2:], 3):
            if currency:
                cells.append("CNY" if n % 2 else "USD")
            elif n % 2 == 0:
                cells[3] = "6200000000000003"
        for answers in ({}, {3: "out"}, {3: "out", 4: "in"}):
            records, posted = examine(book, answers)
            assert len(posted) == 12
            seen = {}
            for n in range(3, 15):
                d, row = records[n][1], posted[n]
                assert (row["payee_account"] == row["self_account"]) == (answers.get(n, "in" if n in IN else "out") == "in")
                if n in answers:
                    assert sign.ANSWER in d and sign.DIRECTION_ASKED_BY not in d
                else:
                    first = seen.setdefault(n % 2, n)
                    assert (sign.QUESTION in d) == (first == n)
                    assert d.get(sign.DIRECTION_ASKED_BY) == (None if n == first else str(first))


def reopen(database):
    assert account_identity.wait_idle(60)
    cold_reopen(database)


def ledger(database, case):
    return database.q_raw("""select r.source_row, r.record_no, r.member_path, r.disposition, r.reason_code,
           r.details_json, f.payer_account, f.payee_account, f.amount, f.balance, f.currency
        from import_records r join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        left join case_effective_flows(?) f on f.id=s.flow_id
        where r.case_id=? order by r.record_no""", [case, case])


def case_copy(client, database, case):
    original = source(database, case)
    snapshot = ledger(database, case)
    content, _ = case_packages.export_package(case)
    result = case_packages.import_package(content)
    assert result["ok"]
    copy = int(result["case_id"])
    reopen(database)
    assert copy != case and original != source(database, copy)
    assert ledger(database, case) == ledger(database, copy) == snapshot
    assert ask(client, database, copy, "out").status_code == 404
    assert ledger(database, copy) == snapshot
    return copy


def test_disconnected_book_pairs_reopen_and_can_be_withdrawn_independently(client, database, make_case):
    case = int(make_case("Synthetic separated extracts"))
    registered = register(client, case, ("separate.csv", b"\xef\xbb\xbf" + lines(*pairs(GAPS))))
    reopen(database)
    rows = ledger(database, case)
    assert [(r["source_row"], r["payer_account"], str(r["amount"]), str(r["balance"])) for r in rows[1:]] == [
        (3, OWN, "10.15", "110.15"), (4, OWN, "10.15", "210.15"),
        (5, OTHER, "7.05", "292.95"), (6, OTHER, "7.05", "392.95")]
    for r in rows[1:]:
        d = json.loads(r["details_json"])
        assert d["balance_basis"] == "same_entry_exact" and d["direction_basis"] == sign.WITNESS_BASIS
        assert table_contracts.validate_details(d, r["disposition"], r["reason_code"])
        assert not {sign.BREAKPOINT, sign.QUESTION, sign.DIRECTION_ASKED_BY, sign.BOOK_NAMED_FIELD} & d.keys()
    assert not source_ledger.open_questions(case)
    assert ask(client, database, case, "in").status_code == 409
    copy = case_copy(client, database, case)
    assert withdraw(client, case, registered) == 200
    reopen(database)
    assert not ledger(database, case) and ledger(database, copy) == rows
    assert not database.q_raw("select id from case_effective_flows(?)", [case])


def direction_request(client, case, key, position, way):
    return client.post(f"/api/v1/cases/{case}/imports/{key}/row-directions",
                       json={"rows": [{"member_path": "table.csv", "source_row": position, "direction": way}]})


def profile(client, case, account=OWN):
    return client.get("/api/account-registry/profile", params={"case_id": case, "account": account}).raise_for_status().json()


def check_statement(client, database, case, *, heading, generic, answer=None):
    rows = ledger(database, case)
    assert len(rows) == 13
    cash = {r["source_row"]: r for r in rows[1:] if r["amount"] is not None}
    held = generic and answer is None
    assert set(cash) == (STEPS if held else {3, *STEPS})
    incoming = IN - ({3} if held or answer == "out" else set())
    total_in = "426.00" if len(incoming) == 3 else "526.00"
    total_out = "1236.00" if answer == "out" else "1136.00"
    movements = {r["source_row"]: (r["payer_account"], r["payee_account"]) for r in cash.values()}
    assert movements == {n: ((OTHER, OWN) if n in incoming else (OWN, OTHER)) for n in cash}
    unposted = heading != "余额"
    if unposted:
        assert source_ledger.selected_rows(case) == []
        assert not database.q_raw("select flow_id from case_reversals where case_id=? and paired", [case])
    uncertain = (set(cash) if unposted else {3} & cash.keys()) - ({3} if answer else set())
    first = min(uncertain, default=None)
    for n, row in cash.items():
        assert row["amount"] == Decimal(79 + 7 * n) and row["currency"] == "CNY"
        assert row["balance"] == (None if unposted else Decimal(BALANCES[n - 3]))
        d = json.loads(row["details_json"])
        assert d[sign.BOOK_KIND_FIELD] == "liability"
        assert d.get(sign.BOOK_NAMED_FIELD) == (None if generic else "title")
        assert not {sign.SUSPECT_FIELD, sign.ROLE_FIELD, "reversal_pair_row", "balance_chain_basis"} & d.keys()
        assert (sign.ANSWER in d) == bool(n == 3 and answer)
        assert (sign.QUESTION in d) == (n == first)
        assert d.get(sign.DIRECTION_ASKED_BY) == (str(first) if n in uncertain and n != first else None)
        if not unposted and n in STEPS:
            assert d["direction_basis"] == sign.RUNNING_BASIS
        if unposted:
            assert source_ledger.FIELD not in d
        if n in uncertain:
            assert d["direction_basis"] == sign.CARD_BASIS and d["sign_convention"] == sign.CARD_ACTION_CONVENTION
    gross = "1562.00" if held else "1662.00"
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert stats["flows"] == len(cash) and stats["amount_totals"] == [{"currency": "CNY", "amount": gross}]
    assert stats["certainty"]["confirmed"]["cnt"] == len(cash)
    assert stats["certainty"]["open"]["cnt"] == 0
    assert [(row["source_row"], row["amount"]) for row in source_ledger.open_rows(case)] == ([(3, "100.00")] if held else [])
    assert [(q["record_no"], q["state"]) for q in source_ledger.open_questions(case)] == (
        [(2, "pending")] if held else [(first - 1, "counted")] if first else [])
    def amount(group):
        return f"{sum((cash[n]['amount'] for n in group), Decimal(0)):.2f}"

    for account, ways in ((OWN, (incoming, set(cash) - incoming)), (OTHER, (set(cash) - incoming, incoming))):
        account_totals = profile(client, case, account)
        for field, numbers in zip(("certainty", "in_certainty", "out_certainty"), (set(cash), *ways), strict=True):
            fixed, pending = numbers - uncertain, numbers & uncertain
            assert shown(account_totals[field]) == (len(fixed), amount(fixed), len(pending), amount(pending))
        if account == OWN:
            assert (amount(ways[0]), amount(ways[1])) == (total_in, total_out)
    return rows


@pytest.mark.parametrize("heading,generic", [
    ("余额", False), ("余额", True), ("可用余额", False), ("交易后金额", False)
], ids=["named-step", "generic-step", "named-available", "named-after-amount"])
def test_row_answer_only_changes_its_payment(client, database, make_case, heading, generic):
    case = int(make_case("Synthetic card history"))
    raw = b"\xef\xbb\xbf" + lines(*statement(heading, "银行卡" if generic else TITLE))
    initial = register(client, case, ("statement.csv", raw))
    original = initial["source_id"]
    assert direction_request(client, int(make_case("Other synthetic book")), original, 3, "out").status_code == 404

    def verify(answer=None):
        reopen(database)
        current = source(database, case)
        receipt = imports.progress(case, current)["result"]
        assert receipt["batch_id"] == initial["batch_id"] and receipt["source_id"] == current
        assert receipt["readings"]["amount_sign"] == sign.READING
        assert receipt["table_summary"]["currency_direction_totals"] == {"CNY": {
            "in": "426.00" if answer == "out" or (generic and not answer) else "526.00",
            "out": "1236.00" if answer == "out" else "1136.00"}}
        journal = imports.list_records(case, current, include_preview=True)["items"]
        assert [row["source_row"] for row in journal[1:]] == list(range(3, 15))
        assert [row["source_row"] for row in journal[1:] if row.get("preview")] == list(
            range(4 if generic and answer is None else 3, 15))
        stream, _ = imports.get_source_file(case, current)
        with stream:
            assert stream.read() == raw
        return check_statement(client, database, case, heading=heading, generic=generic, answer=answer)

    before = verify()
    assert ask(client, database, case, "in", row=4).status_code == 409
    assert ledger(database, case) == before
    settle(client, database, case, "out")
    changed = verify("out")
    assert direction_request(client, case, original, 3, "in").status_code == 404
    if heading != "余额":
        copy = case_copy(client, database, case)
        check_statement(client, database, copy, heading=heading, generic=generic, answer="out")
    settle(client, database, case, "in")
    verify("in")
    settle(client, database, case, None)
    assert verify() == before
    latest = source(database, case)
    assert withdraw(client, case, initial) == 200
    reopen(database)
    assert not ledger(database, case) and not source_ledger.open_questions(case)
    assert not database.q_raw("select id from case_effective_flows(?)", [case])
    assert direction_request(client, case, latest, 3, "in").status_code == 404
    if heading != "余额":
        assert ledger(database, copy) == changed


def test_each_physical_position_across_the_seventy_statement_variants():
    # Ten titles x seven headings x twelve entries. Keep the untitled row
    # numbers, isolated experiments and the two non-book headings distinct.
    headings = ["余额", "可用余额", "账面余额", "本次余额", "交易后金额", "结存余额", "交易余额"]
    titles = ["交易流水", TITLE, "往来账", "明细账", "企业账户交易", "借款明细", "银行存款", "总账", "银行卡", ""]
    supported, provisional, held = [], [], []
    for heading in headings:
        ordinary = heading not in {"可用余额", "交易后金额"}
        for title in titles:
            book = statement(heading, title)
            if not title:
                book.pop(0)
            records, posted = examine(book)
            first = 3 if title else 2
            for n in range(first, first + 12):
                reason, d = records[n]
                amount = Decimal(100 + (n - first) * 7)
                step = ordinary and n > first
                if title != TITLE and not (title == "银行卡" and step):
                    assert n not in posted and reason == "missing_direction"
                    facts = json.loads(d[sign.OPEN_ROW])
                    assert "again" not in facts and Decimal(facts["amount"]) == amount
                    assert d.get(sign.DIRECTION_ASKED_BY) == (str(first + 1) if step and n > first + 1 else None)
                    held.append(amount)
                    continue
                row = posted[n]
                assert row["amount"] == amount and row["currency"] == "CNY"
                assert row["balance"] == (Decimal(BALANCES[n - first]) if ordinary else None)
                assert (row["payee_account"] == OWN) == (n in IN)
                assert d[sign.BOOK_KIND_FIELD] == "liability"
                assert (sign.BOOK_NAMED_FIELD in d) == (title == TITLE)
                if step:
                    assert d["direction_basis"] == sign.RUNNING_BASIS
                    assert not {sign.QUESTION, sign.DIRECTION_ASKED_BY} & d.keys()
                    supported.append(amount)
                else:
                    assert d["direction_basis"] == sign.CARD_BASIS
                    assert (sign.QUESTION in d) == (n == first)
                    assert d.get(sign.DIRECTION_ASKED_BY) == (None if n == first else str(first))
                    provisional.append(amount)
    assert (len(supported), len(provisional), len(held)) == (110, 29, 701)
    assert (sum(supported), sum(provisional), sum(held)) == (15620, 3824, 96896)


def test_a_statement_opening_is_neither_a_row_pair_nor_a_cross_currency_witness():
    for heading in ("余额", "可用余额", "交易后金额"):
        page = statement(heading, "银行卡")
        book = [page[0], ["期初余额：80000.00"], *page[1:]]
        for mixed in (False, True):
            if mixed:
                book[2].append("币种")
                for n, row in enumerate(book[3:]):
                    row.append("USD" if n == 0 else "CNY")
            records, posted = examine(book)
            reason, d = records[4]
            assert table_contracts.validate_details(d, "accepted" if 4 in posted else "unresolved", reason)
            if mixed or heading != "余额":
                assert 4 not in posted
            else:
                assert posted[4]["payee_account"] == OWN
                assert d["balance_basis"] == "no_same_entry_pair"
                assert d["direction_basis"] == sign.RUNNING_BASIS
                assert d["sign_convention"] == sign.OPENED_CONVENTION


def test_pending_orientation_keeps_every_payment_and_an_independent_opener(client, database, make_case):
    case = int(make_case("Synthetic held account and independent wage"))
    pages = statement(title="交易流水")
    pages[1].append("收支方向")
    for line in pages[2:]:
        line.append("")
    pages.append(["2024-03-13 09:30:05", "23.45", "工资", "6200000000000003", "6200000000000004", "2000.00", "收入"])
    registered = register(client, case, ("held.csv", lines(*pages)))

    def check(held, groups):
        reopen(database)
        current = source(database, case)
        assert imports.progress(case, current)["result"]["batch_id"] == registered["batch_id"]
        waiting = source_ledger.open_rows(case)
        assert sorted(r["source_row"] for r in waiting) == sorted(held)
        assert source_ledger.open_row_totals(waiting) == (
            [{"currency": "CNY", "count": len(held), "amount": f"{sum(79 + 7 * n for n in held)}.00"}] if held else [])
        assert source_ledger.question_counts(source_ledger.open_questions(case)) == ({"CNY": groups} if groups else {})
        cash = {r["source_row"]: r for r in ledger(database, case) if r["amount"] is not None}
        assert set(cash) == set(range(3, 16)) - held
        assert cash[15]["payee_account"] == "6200000000000003" and cash[15]["amount"] == Decimal("23.45")
        return cash

    check({3, *STEPS}, 2)
    settle(client, database, case, "out", row=3)
    assert check(STEPS, 1)[3]["payer_account"] == OWN
    settle(client, database, case, "out", row=4)
    posted = check(set(), 0)
    assert {n for n in STEPS if posted[n]["payee_account"] == OWN} == IN - {3}
    settle(client, database, case, None, row=3)
    assert check({3}, 1)[4]["payer_account"] == OWN
    settle(client, database, case, None, row=4)
    check({3, *STEPS}, 2)
    assert withdraw(client, case, registered) == 200
    reopen(database)
    assert not source_ledger.open_rows(case) and not source_ledger.open_questions(case)


def test_signed_cells_remain_visible_without_becoming_a_sign_convention():
    book = statement("可用余额", "信用卡对账单（自动还款账户）")
    book[2][1], book[3][1] = "+100.00", "-107.00"
    records, posted = examine(book)
    assert len(posted) == 12
    for n, raw in ((3, "+100.00"), (4, "-107.00")):
        d = records[n][1]
        assert d["source_signed_amount"] == raw
        assert d["sign_convention"] == sign.CARD_ACTION_CONVENTION
        assert d[sign.BOOK_NAMED_FIELD] == "title" and posted[n]["balance"] is None
        assert (posted[n]["payee_account"] == OWN) == (n == 3)
    assert sign.QUESTION in records[3][1] and records[4][1][sign.DIRECTION_ASKED_BY] == "3"


@pytest.mark.parametrize("title", ["银行卡", TITLE])
def test_a_larger_book_keeps_the_independent_pairs_and_only_the_conflict_waits(title):
    page = pairs(JOINED, title)
    page[4][5] = "110.16"  # The neighboring 110.15 would conceal the missing cent.
    records, posted = examine(page)
    assert set(posted) == {3, 4, 6, 7, 8}
    assert records[5][0] == "balance_amount_conflict"
    assert not {sign.QUESTION, sign.DIRECTION_ASKED_BY, sign.OPEN_ROW} & records[5][1].keys()
    for n in posted:
        d = records[n][1]
        assert d["balance_basis"] == "same_entry_exact" and d["direction_basis"] == sign.WITNESS_BASIS
        assert (posted[n]["payee_account"] == OWN) == (n in {3, 6, 8})


def test_same_named_bill_resuming_after_a_generic_book_does_not_share_answers():
    page = []
    for month, section in enumerate([statement("可用余额"), statement(title="银行卡"), statement("可用余额")], 3):
        for pos, row in enumerate(section):
            if pos >= 2:
                row[0] = row[0].replace("2024-03-", f"2024-{month:02}-")
            page.append(row)
    for votes in ({}, {3: "out"}, {31: "out"}, {3: "out", 31: "out"}):
        records, posted = examine(page, votes)
        assert set(posted) == {*range(3, 15), *range(18, 29), *range(31, 43)}
        for start in (3, 31):
            first = start + (start in votes)
            for n in range(start, start + 12):
                d = records[n][1]
                assert (sign.QUESTION in d) == (n == first)
                assert d.get(sign.DIRECTION_ASKED_BY) == (str(first) if n > first else None)
                assert posted[n]["balance"] is None
                assert (posted[n]["payee_account"] == OWN) == ((n - start) % 3 == 0 and n not in votes)
        assert all(records[n][1]["direction_basis"] == sign.RUNNING_BASIS for n in range(18, 29))
    for row, column, change in [(29, -1, "未经核实数值"), (28, 0, "银行卡"), (29, 3, "待定编号")]:
        other = [line.copy() for line in page]
        other[row][column] = change
        assert all(n < 31 for n in examine(other)[1])
