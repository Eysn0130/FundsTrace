"""A balance and the answer about it belong to one book, even under a shared header."""
from decimal import Decimal
import json

import pytest

from app import account_identity, owed_tables, source_ledger, table_amount_sign as sign, table_import
from test_confirmed_totals import shown
from test_cross_source_support import cold_reopen, register, withdraw
from test_owed_tables import CARD, OWN, PLAIN
from test_row_direction_answer import finished, settle, source
from test_table_question_answers import _debt, _say
from test_table_structure_reading import lines


HEAD = ["账号", "交易时间", "摘要", "金额", "余额", "收支标志", "币种"]
OTHER = "6222000000000034"
WAGES = [("工资", "8000.10"), ("转账", "-120.40"), ("工资", "8000.35"), ("转账", "-45.00"), ("工资", "8000.70")]
HELD = owed_tables.COUNTED[owed_tables.WAITS["held"]]


def _book(account, month, *, currency="CNY", moves=PLAIN, debt=True, signed=True, flags=False):
    # The money in moves is positive for a receipt, including when a loan balance falls.
    rows = _debt(account, month, "9000", owed=debt, moves=moves)
    return [[*row[:3], row[3] if signed else row[3].lstrip("-"), row[4],
             ("收入" if Decimal(money) > 0 else "支出") if flags else "", currency]
            for row, (_, money) in zip(rows, moves, strict=True)]


def _weave(a, b):
    return [row for pair in zip(a, b) for row in pair] + a[len(b):] + b[len(a):]


def _read(rows, *, head=HEAD, above=(), vote=None):
    with table_import.region_readings(row_directions={("table.csv", n): way for n, way in (vote or {}).items()}):
        plan = table_import.parse(lines(*above, head, *rows), suffix=".csv", _source_name="books.csv",
                                  _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    records = {r["record_no"]: r for r in plan["records"]}
    postings = {records[f["_source_row"]]["source_row"]: f for f in plan["rows"]}
    assert len(postings) == len(plan["rows"]) and len(records) == len(plan["records"])
    return {r["source_row"]: r for r in records.values() if r["source_row"] > len(above) + 1}, postings


def _question(record):
    return json.loads(record["details"].get(sign.QUESTION, "{}"))


def _check_posting(posting, row, money):
    who = row[0]
    assert posting["self_account"] == who
    assert (posting["payer_account"], posting["payee_account"]) == (("", who) if money > 0 else (who, ""))
    assert posting["amount"] == abs(money) == abs(Decimal(row[3]))
    assert posting["balance"] == Decimal(row[4])
    assert posting["currency"] == row[6]


def _check_books(rows, *, signed, answered=False):
    # The first eligible physical row asks. Its day identifies the independent movement.
    anchor, first = next((n, int(row[1][8:10])) for n, row in enumerate(rows, 2)
                         if row[1].startswith("2026-04") and (signed or row[1][8:10] != "01"))
    answer = "in" if Decimal(PLAIN[first - 1][1]) > 0 else "out"
    records, postings = _read(rows, vote={anchor: answer} if answered else None)
    assert set(records) == set(range(2, len(rows) + 2))
    assert len(postings) == (len(rows) if signed else len(rows) - 1)
    for n, row in enumerate(rows, 2):
        loan = row[1].startswith("2026-04")
        day = int(row[1][8:10])
        record = records[n]
        question = _question(record)
        follows = record["details"].get(sign.DIRECTION_ASKED_BY)
        if loan and not signed and day == 1:
            assert n not in postings and record["reason_code"] == "missing_direction"
            assert question["field"] == "direction" and question["reason"] != HELD and follows is None
            continue
        assert record["reason_code"] == "transaction_valid"
        money = Decimal((PLAIN if loan else WAGES)[day - 1][1])
        _check_posting(postings[n], row, -money if loan and not answered else money)
        if loan and not answered and n == anchor:
            assert (question["field"], question["reason"], question["table"]) == ("direction", HELD, 1)
            assert follows is None
        else:
            assert not question
            assert follows == (str(anchor) if loan and not answered else None)


@pytest.mark.parametrize("signed", [True, False])
@pytest.mark.parametrize("same_number", [False, True])
def test_written_directions_and_wages_belong_to_their_book(signed, same_number):
    a = _book(OWN, 3, moves=WAGES, debt=False, signed=signed, flags=True)
    b = _book(OWN if same_number else OTHER, 4, currency="USD" if same_number else "CNY", signed=signed)
    _check_books(b, signed=signed)
    records, posted = _read(a)
    assert len(posted) == len(a) and not any(_question(r) for r in records.values())
    for n, (_, amount) in enumerate(WAGES, 2):
        _check_posting(posted[n], a[n - 2], Decimal(amount))
    for rows in (a + b, b + a, _weave(a, b), _weave(b, a)[::-1]):
        for answered in (False, True):
            _check_books(rows, signed=signed, answered=answered)


@pytest.mark.parametrize("signed", [True, False])
def test_unflagged_wages_cannot_lend_their_signs_or_their_currency(signed):
    a = _book(OWN, 3, moves=WAGES, debt=False, signed=True)
    b = _book(OWN, 4, currency="USD", signed=signed)
    _check_books(_weave(a, b), signed=signed)
    _check_books(_weave(a, b), signed=signed, answered=True)


@pytest.mark.parametrize("title", ["", "贷款账户明细"])
def test_same_number_in_two_currencies_has_two_independent_answers(title):
    a = _book(OWN, 3, debt=False)
    b = _book(OWN, 4, currency="USD")
    above = [[title]] if title else []
    rows = _weave(a, b)
    first = 2 + len(above)
    for vote in ({}, {first + 1: "in"}):
        records, postings = _read(rows, above=above, vote=vote)
        assert len(postings) == len(rows)
        for n, row in enumerate(rows, first):
            foreign = row[6] == "USD"
            anchor = first + 1 if foreign else first
            money = Decimal(PLAIN[int(row[1][8:10]) - 1][1])
            _check_posting(postings[n], row, -money if foreign and not vote else money)
            question = _question(records[n])
            if n == anchor and n not in vote:
                assert question["reason"] == (sign.DEBT_REASON if title else HELD)
            else:
                assert not question
            expected = None if n == anchor or anchor in vote else str(anchor)
            assert records[n]["details"].get(sign.DIRECTION_ASKED_BY) == expected


def test_a_card_waiting_for_its_own_answer_leaves_the_other_book_open():
    card = _book(OWN, 3, moves=CARD)
    b = _book(OTHER, 4)
    alone, no_money = _read(card)
    assert len(alone) == len(CARD) and not no_money
    rows = _weave(card, b)
    for vote in ({}, {3: "in"}):
        records, postings = _read(rows, vote=vote)
        assert len(postings) == len(PLAIN)
        for day, (_, money) in enumerate(PLAIN):
            n = 2 + 2 * day
            assert n not in postings and records[n]["disposition"] == "unresolved"
            assert _question(records[n])["reason"] == _question(alone[day + 2])["reason"] == owed_tables.REASONS[owed_tables.WAITS[owed_tables.CARD]]
            _check_posting(postings[n + 1], b[day], Decimal(money) * (1 if vote else -1))
            assert _question(records[n + 1]).get("reason") == (HELD if not day and not vote else None)
            assert records[n + 1]["details"].get(sign.DIRECTION_ASKED_BY) == ("3" if day and not vote else None)


def test_vote_and_undo_leave_the_other_books_and_the_unplaced_payment_intact(client, database, make_case):
    case = int(make_case("Synthetic separate balance books"))
    root = f"/api/v1/cases/{case}"
    wages = _book(OWN, 3, moves=WAGES, debt=False, signed=False, flags=True)
    rows = _weave(wages, _book(OTHER, 4, signed=False)) + _book(OWN, 5, currency="USD")
    raw = lines(HEAD, *rows)
    view = client.post(root + "/imports/preview", files={"file": ("books.csv", raw)}).raise_for_status().json()
    assert view["stats"]["reason_counts"] == {"transaction_valid": 24, "missing_direction": 1}
    assert view["stats"]["currency_direction_totals"] == {
        "CNY": {"in": "24513.20", "out": "1186.95"}, "USD": {"in": "512.05", "out": "1521.65"}}
    assert not database.q_raw("select id from flows where case_id=?", [case])
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
            "ready_revision": view["ready_evidence"]["revision"]}
    client.post(root + f"/imports/{view['import_id']}/commit", json=body).raise_for_status()
    finished(client, database, case, view["import_id"])

    def profile(who):
        return client.get("/api/account-registry/profile", params={"case_id": case, "account": who}).raise_for_status().json()

    def verify(answered):
        assert account_identity.wait_idle(60)
        cold_reopen(database)
        current = source(database, case)
        assert client.get(root + f"/sources/{current}/file").raise_for_status().content == raw
        job = client.get(root + f"/imports/{current}").raise_for_status().json()["result"]
        assert job["source_id"] == current and job["readings"]["amount_sign"] == sign.READING
        booked = database.q_raw("""select r.source_row, f.self_account, f.payee_account, f.payer_account,
                    f.amount, f.currency, f.balance, r.details_json
                from import_records r join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
                join effective_flows f on f.case_id=s.case_id and f.id=s.flow_id
                where r.case_id=? and r.source_id=? order by r.source_row""", [case, current])
        assert [row["source_row"] for row in booked] == [2, *range(4, 27)]
        for posting in booked:
            n = posting["source_row"]
            row = rows[n - 2]
            wages_row, usd = row[1].startswith("2026-03"), row[6] == "USD"
            money = Decimal((WAGES if wages_row else PLAIN)[int(row[1][8:10]) - 1][1])
            _check_posting(posting, row, money if wages_row or answered and not usd else -money)
            details = json.loads(posting["details_json"])
            if row[3].startswith("-"):
                assert details["source_signed_amount"] == row[3]
            anchor = 17 if usd else None if wages_row or answered else 5
            assert details.get(sign.DIRECTION_ASKED_BY) == (str(anchor) if anchor and n != anchor else None)
            assert (sign.QUESTION in details) == (n == anchor)
            assert (sign.ANSWER in details) == (n == 5 and answered)
        questions = sorted((q["record_no"], q["field"], q["state"], q["currency"]) for q in source_ledger.open_questions(case))
        assert questions == [(2, "direction", "pending", "CNY"),
                             *([] if answered else [(4, "direction", "counted", "CNY")]), (16, "direction", "counted", "USD")]
        # Direction changes the account's certainty, never the case's gross amount (money contract).
        stats = client.get(root + "/stats").raise_for_status().json()
        assert stats["flows"] == 24 and stats["amount_totals"] == [
            {"currency": "CNY", "amount": "25700.15"}, {"currency": "USD", "amount": "2033.70"}]
        assert stats["certainty"]["confirmed"]["cnt"] == 24 and stats["certainty"]["open"]["cnt"] == 0
        assert stats["undecided_groups"] == [{"currency": "CNY", "count": 1 if answered else 2}, {"currency": "USD", "count": 1}]
        own, other = profile(OWN)["certainty"], profile(OTHER)
        assert own["state"] == "settled"
        assert own["confirmed"] == {"cnt": 5, "amount_totals": [
            {"currency": "CNY", "amount": "24166.55"}, {"currency": "USD", "amount": "0.00"}]}
        assert own["open"] == {"cnt": 10, "amount_totals": [{"currency": "USD", "amount": "2033.70", "count": 10}]}
        assert shown(other["certainty"]) == ((9, "1533.60", 0, "0.00") if answered else (0, "0.00", 9, "1533.60"))
        assert shown(other["in_certainty"]) == ((3, "1021.55", 0, "0.00") if answered else (0, "0.00", 6, "512.05"))
        assert shown(other["out_certainty"]) == ((6, "512.05", 0, "0.00") if answered else (0, "0.00", 3, "1021.55"))
        return job

    verify(False)
    settle(client, database, case, "out", row=5)
    verify(True)
    settle(client, database, case, None, row=5)
    restored = verify(False)
    assert withdraw(client, case, restored) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    final = client.get(root + "/stats").raise_for_status().json()
    assert final["flows"] == 0 and final["amount_totals"] == [] and not source_ledger.open_questions(case)
    assert not database.q_raw("select source_id from import_source_operations where case_id=? and active", [case])


def test_an_independent_sign_and_the_book_do_not_answer_each_other():
    rows = _book(OTHER, 4)[:4]
    for vote in ({}, {2: "in"}, {3: "out"}, {2: "in", 3: "out"}):
        records, posted = _read(rows, vote=vote)
        assert len(posted) == 4
        assert _question(records[2]).get("reason") == (None if 2 in vote else sign.UNSEEN_REASON)
        assert _question(records[3]).get("reason") == (None if 3 in vote else HELD)
        for n, row in enumerate(rows, 2):
            assert records[n]["details"].get(sign.DIRECTION_ASKED_BY) == ("3" if n > 3 and 3 not in vote else None)
            money = Decimal(PLAIN[n - 2][1])
            anchor = 2 if n == 2 else 3
            _check_posting(posted[n], row, money if anchor in vote else -money)


def test_same_entry_balances_and_an_explicit_deposit_need_no_answer():
    held = _book(OWN, 3, debt=False)
    for paired in (True, False):
        head = [*HEAD[:4], "交易后账面余额", *HEAD[5:], "交易前账面余额"] if paired else HEAD
        rows = [[*r, str(Decimal(r[4]) - Decimal(r[3]))] for r in held] if paired else held
        above = [] if paired else [["活期存款账户明细"]]
        records, posted = _read(rows, head=head, above=above)
        first = 2 + len(above)
        assert set(posted) == set(records) == set(range(first, first + len(PLAIN)))
        for n, (_, amount) in enumerate(PLAIN, first):
            assert not _question(records[n]) and sign.DIRECTION_ASKED_BY not in records[n]["details"]
            _check_posting(posted[n], rows[n - first], Decimal(amount))


@pytest.mark.parametrize("field", ["status", "currency", "unit", "sign"])
def test_a_balance_vote_leaves_the_other_question_and_its_dependants_alone(field):
    a = _book(OWN, 3, moves=WAGES, debt=False, flags=True)
    b = _book(OTHER, 4)
    head, above = HEAD, []
    if field == "currency":
        a = [[*r[:6], "SYN-UNREAD"] for r in a]
    if field == "sign":
        a = [[*r[:4], "", "", r[6]] for r in a]
    if field == "unit":
        above = [["单位：元 各数另行放大"]]
    rows = a + b
    if field == "status":
        head = [*HEAD, "交易状态"]
        rows = [[*r, "S07" if i == 0 else "成功"] for i, r in enumerate(rows)]
    other, loan = 2 + len(above), 2 + len(above) + len(a)
    before, initial = _read(rows, head=head, above=above)
    after, posted = _read(rows, head=head, above=above, vote={loan: "in"})
    assert len(initial) == len(posted) == len(rows)
    assert _question(before[loan])["reason"] == HELD
    assert _question(before[other])["field"] == ("direction" if field == "sign" else field)
    if field == "sign":
        assert _question(before[other])["reason"] == sign.UNPROVED_REASON
    for n in range(other, loan):
        assert _question(before[n]) == _question(after[n])
        assert after[n]["details"].get(sign.DIRECTION_ASKED_BY) == (str(other) if field == "sign" and n != other else None)
        assert initial[n] == posted[n]
    for n, (_, money) in enumerate(PLAIN, loan):
        _check_posting(posted[n], b[n - loan], Decimal(money))
        if b[n - loan][3].startswith("-"):
            assert after[n]["details"]["source_signed_amount"] == b[n - loan][3]
        assert not _question(after[n]) and sign.DIRECTION_ASKED_BY not in after[n]["details"]


def test_the_account_printed_above_can_still_belong_to_the_other_party():
    above = [["明细账"], [f"开户银行：中国银行  账号：{OTHER}"]]
    original = _book(OTHER, 4)
    rows = [r[1:] for r in original]
    before, _ = _read(rows, above=above, head=HEAD[1:])
    assert _question(before[4])["reason"] == HELD and _question(before[5])["field"] == "account"
    after, posted = _read(rows, above=above, head=HEAD[1:], vote={4: "in"})
    assert len(posted) == len(PLAIN)
    assert {n: q["field"] for n, r in after.items() if (q := _question(r))} == {4: "account"}
    for n, (_, amount) in enumerate(PLAIN, 4):
        _check_posting(posted[n], original[n - 4], Decimal(amount))
        assert after[n]["details"].get(sign.DIRECTION_ASKED_BY) == ("4" if n != 4 else None)


def test_an_open_owner_keeps_the_whole_account_open_after_a_direction_vote(client, database, make_case):
    case = int(make_case("Synthetic owner and direction"))
    raw = lines(["明细账"], [f"开户银行：中国银行  账号：{OTHER}"], HEAD[1:], *[r[1:] for r in _book(OTHER, 4)])
    register(client, case, ("ledger.csv", raw))

    def check(fields, expected):
        assert account_identity.wait_idle(60)
        cold_reopen(database)
        assert sorted(q["field"] for q in source_ledger.open_questions(case)) == fields
        profile = client.get("/api/account-registry/profile", params={"case_id": case, "account": OTHER}).raise_for_status().json()
        assert shown(profile["certainty"]) == expected
        assert client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["flows"] == 10

    waiting = (0, "0.00", 10, "2033.70")
    check(["account", "direction"], waiting)
    settle(client, database, case, "in", row=4)
    check(["account"], waiting)
    said = _say(client, database, case, 4, "account", "statement").raise_for_status().json()
    finished(client, database, case, said["import_id"])
    check([], (10, "2033.70", 0, "0.00"))


def test_the_unsigned_first_payment_only_answers_for_itself():
    rows = _book(OTHER, 4, signed=False)
    for vote in ({2: "in"}, {2: "in", 3: "out"}):
        records, posted = _read(rows, vote=vote)
        assert len(posted) == len(rows)
        assert sign.ANSWER in records[2]["details"] and not _question(records[2])
        assert _question(records[3]).get("reason") == (None if 3 in vote else HELD)
        for n, (_, amount) in enumerate(PLAIN, 2):
            _check_posting(posted[n], rows[n - 2], Decimal(amount) * (1 if n == 2 or 3 in vote else -1))
            assert records[n]["details"].get(sign.DIRECTION_ASKED_BY) == ("3" if n > 3 and 3 not in vote else None)


def test_a_named_credit_card_and_a_closed_wage_account_keep_their_directions():
    paid = [("工资", "830.03"), ("转账", "-77.01"), ("工资", "250.00"), ("转账", "-400.02"),
            ("工资", "630.00"), ("转账", "-1233.00")]
    assert sum(Decimal(amount) for _, amount in paid) == 0
    for moves, title, debt in [(CARD, "信用卡账单", True), (paid, "", False)]:
        rows = _book(OWN, 3, moves=moves, debt=debt)
        records, posted = _read(rows, above=[[title]] if title else [])
        assert len(records) == len(posted) == len(moves)
        first = 3 if title else 2
        for n, (_, amount) in enumerate(moves, first):
            assert not _question(records[n]) and sign.DIRECTION_ASKED_BY not in records[n]["details"]
            _check_posting(posted[n], rows[n - first], Decimal(amount))
            if debt:
                assert records[n]["details"][sign.BOOK_KIND_FIELD] == sign.LIABILITY_BOOK


def test_a_signed_neighbor_never_supplies_a_missing_first_payment():
    wages = _book(OWN, 3, moves=WAGES, debt=False, signed=False)
    loan = _book(OTHER, 4)
    for rows in (wages, _weave(wages, loan), _weave(loan, wages)[::-1]):
        records, posted = _read(rows)
        first = rows.index(wages[0]) + 2
        assert len(posted) == len(rows) - 1 and first not in posted
        assert records[first]["reason_code"] == "missing_direction"
        assert _question(records[first])["field"] == "direction"
        for row, (_, amount) in zip(wages[1:], WAGES[1:], strict=True):
            n = rows.index(row) + 2
            _check_posting(posted[n], row, Decimal(amount))
            assert not _question(records[n]) and sign.DIRECTION_ASKED_BY not in records[n]["details"]


def test_accepting_the_provisional_direction_keeps_another_currency_open():
    rows = _weave(_book(OWN, 3, debt=False), _book(OWN, 4, currency="USD"))
    before, initial = _read(rows)
    after, posted = _read(rows, vote={2: "in"})
    assert len(posted) == len(rows) and initial == posted
    assert _question(before[2])["reason"] == _question(before[3])["reason"] == HELD
    assert sign.ANSWER in after[2]["details"]
    for n, row in enumerate(rows, 2):
        if row[6] == "USD":
            assert after[n] == before[n]
        else:
            assert not _question(after[n]) and sign.DIRECTION_ASKED_BY not in after[n]["details"]


def test_a_proved_opening_payment_is_neither_a_voter_nor_a_dependant():
    # The first line has its own pair of balances, 7999.80 + 500.10 = 8499.90.
    rows = [[*r, "7999.80" if day == 1 else ""] for day, r in enumerate(_book(OTHER, 4, signed=False), 1)]
    head = [*HEAD[:4], "交易后账面余额", *HEAD[5:], "交易前账面余额"]
    for vote in ({}, {3: "out"}):
        records, posted = _read(rows, head=head, vote=vote)
        assert len(posted) == len(rows)
        assert records[2]["details"]["direction_basis"] == sign.WITNESS_BASIS
        assert not _question(records[2]) and sign.DIRECTION_ASKED_BY not in records[2]["details"]
        assert _question(records[3]).get("reason") == (None if vote else HELD)
        for n, (_, money) in enumerate(PLAIN, 2):
            _check_posting(posted[n], rows[n - 2], Decimal(money) * (1 if n == 2 or vote else -1))
            assert records[n]["details"].get(sign.DIRECTION_ASKED_BY) == ("3" if n > 3 and not vote else None)
