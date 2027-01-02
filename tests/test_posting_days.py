"""Fault 31: one account printed under its card number and its account number, a late payment posted on the next day in one of the
two. Which day is shown follows from the balances, in either order of import. Synthetic rows only."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import account_identity, db, posting_days, same_side_pairs, source_ledger
from test_ordinary_role_headers import _commit, preview
from test_package_round_trip import _package, _restore

HEAD = "交易卡号,交易账号,交易户名,交易时间,交易金额,交易余额,收付标志,交易对手账卡号,对手户名,交易币种,交易类型,摘要说明,交易流水号,交易是否成功"
CARD, ACCOUNT = "6222000000000000011,", ",1100000000000000011"
DAY = timedelta(days=1)


def _rows(extra):
    """Forty daytime payments of twenty days, and the ``extra`` ones in between, with the balance each leaves."""
    rows = [(datetime(2024, 3, 1, 9 + 6 * (n % 2), 7 * n % 60, 11) + timedelta(days=n // 2), Decimal(f"{100 + 7 * n}.37"), "进" if n % 3 == 0 else "出")
            for n in range(40)] + extra
    held, found = Decimal("50000.00"), []
    for place, (at, amount, way) in enumerate(sorted(rows)):
        held += amount if way == "进" else -amount
        found.append((at, amount, held, way, f"2024S{place:09d}"))
    return found


def _book(own, rows):
    return ("\n".join([HEAD, *(f"{own},虚构甲,{at},{amount},{held},{way},{f'6222000000001{int(amount) % 900:03d},虚构乙' if number != '0' else ','},CNY,转账,货款,{number},成功"
                               for at, amount, held, way, number in rows)]) + "\n").encode()


def _count(client, case):
    return client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["funds"]["count"]["upper"]


def _at(day, clock):
    return datetime.fromisoformat(f"2024-03-{day:02d} {clock}")


@pytest.mark.parametrize("bare", [False, True], ids=["numbered", "no number and no party"])
@pytest.mark.parametrize("order", [1, -1], ids=["as made", "turned"])
def test_the_balances_choose_the_day_of_a_payment_two_prints_write_a_day_apart(client, make_case, order, bare):
    late = [(_at(3, "23:27:08"), Decimal("107.68"), "出"), (_at(3, "23:41:30"), Decimal("55.10"), "出"),  # Two of one evening keep their order.
            (_at(7, "22:10:00"), Decimal("81.25"), "进"),
            (_at(9, "12:00:05"), Decimal("19.90"), "出"),  # Around noon only its own day closes.
            (_at(12, "23:59:59"), Decimal("33.30"), "出"),  # Payments of the 13th show the day all the same.
            (_at(22, "23:59:59"), Decimal("44.40"), "出"),  # No clock and no payment until the 25th: both days close, and nobody says which.
            (_at(26, "22:10:00"), Decimal("66.60"), "出")]  # Both close, and the clock is of the evening.
    rows = _rows([*late, (_at(25, "10:00:00"), Decimal("12.00"), "出"), (_at(29, "10:00:00"), Decimal("13.00"), "出")])
    moments = {at for at, *_ in late}
    if bare:  # As most such rows are in real tables: 0 for a number, and nobody named. The books prove the payment.
        rows = [(at, amount, held, way, "0" if at in moments else number) for at, amount, held, way, number in rows]
    shifted = [(at + DAY if at in moments else at, *rest) for at, *rest in rows]
    case = make_case("late")
    for raw in (_book(CARD, rows), _book(ACCOUNT, shifted))[::order]:
        _commit(client, case, preview(client, case, raw))
    assert account_identity.wait_idle(60)
    assert _count(client, case) == len(rows)
    shown = {row["id"]: row["trade_time"] for row in db.q_raw("""select f.id,f.trade_time from flows f join same_side_folds s
        on s.case_id=f.case_id and s.kept_id=f.id and s.flow_id=f.id where f.case_id=?""", [case])}
    assert sorted(shown.values()) == [at for at, *_ in rows]
    [asked] = posting_days.questions(case)
    assert shown[asked["flow_id"]] == _at(22, "23:59:59")
    assert [item["field"] for item in source_ledger.open_questions(case)] == ["date"]
    told = {row["flow_id"]: row["why"] for row in db.q_raw("select flow_id,why from posting_days where case_id=?", [case])}
    assert {shown[flow]: why for flow, why in told.items()} == {at: {22: "open", 26: "evening"}.get(at.day, "chain") for at in moments}
    for flow in told:  # Both printed days stay in sight.
        note = source_ledger.direction_question_note(case, flow)
        assert f"{shown[flow]:%Y-%m-%d}" in note and f"{shown[flow] + DAY:%Y-%m-%d}" in note


def _settled(monkeypatch, stamps, agreed):
    """``(the record kept, why)`` of one payment of 10.00 that leaves 90.00, printed at two ``stamps``, beside rows two prints write alike."""
    rows, folds = [], []
    for index, (stamp, before, after) in enumerate(agreed):
        for copy in (0, 1):
            rows.append({"id": 10 * index + 10 + copy, "own": "AB"[copy], "stamp": stamp, "amount": abs(after - before), "balance": after, "currency": "CNY", "paid": after < before})
            folds.append((10 * index + 10 + copy, 10 * index + 10))
    for copy, stamp in enumerate(stamps):
        rows.append({"id": 1 + copy, "own": "AB"[copy], "stamp": stamp, "amount": 10, "balance": 90, "currency": "CNY", "paid": True})
        folds.append((1 + copy, 2))
    answers = iter(([{"kept": 2}], [{"own": "A"}, {"own": "B"}], rows, []))
    monkeypatch.setattr(posting_days.db, "q_raw", lambda *_: next(answers))
    kept, [(shown, other, why)] = posting_days.settle(1, folds, lambda ids: {flow: 0 for flow in ids})
    assert dict(kept)[1] == dict(kept)[2] == shown and {shown, other} == {1, 2} and len(kept) == len(folds)
    return shown, why


@pytest.mark.parametrize("clock,agreed,expected", [
    ("23:10:00", [(5, 120, 100), (8, 90, 70)], (1, "evening")),
    ("15:10:00", [(5, 120, 100), (8, 90, 70)], (1, "open")),
    ("23:59:59", [(5, 120, 100), (8, 90, 70)], (1, "open")),
    ("15:10:00", [(5, 120, 130), (6, 130, 100), (8, 90, 70)], (2, "chain")),  # A payment of the day between closes with the later day alone.
    ("23:59:59", [(5, 120, 130), (6, 130, 100), (8, 90, 70)], (2, "chain")),
    ("23:10:00", [(5, 120, 130), (6, 130, 100), (8, 90, 70)], (2, "open")),  # A bank does not post a late payment a day before.
    ("23:10:00", [(5, 120, 100), (6, 90, 70), (8, 70, 60)], (1, "chain")),
    ("23:10:00", [(5, 120, 130), (8, 95, 70)], (1, "open"))])
def test_the_rule_for_the_day(monkeypatch, clock, agreed, expected):
    first = _at(5, clock)
    agreed = [(datetime(2024, 3, 1) + timedelta(days=day - 1, hours=8), before, after) for day, before, after in agreed]
    assert _settled(monkeypatch, (first, first + DAY), agreed) == expected


def test_one_book_that_lists_a_payment_on_two_days_has_two(client, make_case):
    """A standing order of every evening: the same clock, amount, way and balance on following days, in one book and in both."""
    rows = []
    for at, amount, held, way, number in _rows([]):
        rows.append((at, amount, held, way, number))
    at, held = _at(21, "08:00:00"), rows[-1][2]
    for day in range(3):  # Put in by day, taken out at night: the balance is the same every evening.
        rows += [(at + day * DAY, Decimal("500.00"), held + 500, "进", f"2024T{day}0000001"),
                 (_at(21, "23:10:00") + day * DAY, Decimal("500.00"), held, "出", f"2024T{day}0000002")]
    case = make_case("nightly")
    for own in (CARD, ACCOUNT):
        _commit(client, case, preview(client, case, _book(own, rows)))
    assert account_identity.wait_idle(60)
    assert _count(client, case) == len(rows)
    assert posting_days.questions(case) == [] and not db.q_raw("select 1 from posting_days where case_id=?", [case])


LATE = [(_at(3, "23:27:08"), Decimal("107.68"), "出"), (_at(3, "23:41:30"), Decimal("55.10"), "出"), (_at(7, "22:10:00"), Decimal("81.25"), "进")]


def _shift(rows, moments, days=1):
    return [(at + days * DAY if at in moments else at, *rest) for at, *rest in rows]


def _state(client, case):
    """(the payments shown, how many rows wait for an answer)."""
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    shown = db.q_raw("""select trade_time at_,amount from effective_flows f where case_id=? and id not in
        (select flow_id from same_side_folds where case_id=f.case_id and flow_id<>kept_id) order by all""", [case])
    assert _count(client, case) == len(shown)
    waiting = same_side_pairs.undecided_groups(case)
    assert waiting or source_ledger.open_questions(case) == []  # Nor is the day of any open.
    return [(row["at_"], row["amount"]) for row in shown], sum(len(group["member_ids"]) for group in waiting)


@pytest.mark.parametrize("files", ["two", "turned", "three"])
def test_two_files_of_one_number_that_date_a_payment_a_day_apart_count_it_once(client, make_case, files):
    """Fault 38: exactly 24 hours apart, one number, balance and counterparty, and each file covers both days."""
    rows = _rows(LATE)
    moments = {at for at, *_ in LATE}
    both = [_book(CARD, rows), _book(CARD, _shift(rows, moments))]
    case, true = make_case("one number"), [(at, amount) for at, amount, *_ in rows]
    for raw in {"two": both, "turned": both[::-1], "three": [*both[::-1], _book(CARD, _shift(rows, moments) + [(_at(30, "09:00:00"), Decimal("1.00"), rows[-1][2] - 1, "出", "2024S900000001")])]}[files]:
        _commit(client, case, preview(client, case, raw))
    expected = true + [(_at(30, "09:00:00"), Decimal("1.00"))] * (files == "three")
    assert _state(client, case) == (sorted(expected), 0)
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200 and _state(client, int(restored.json()["case_id"])) == (sorted(expected), 0)
    if files == "two":
        # Without the second file the first stands as it was.
        [_, last] = db.q_raw("""select o.source_id,o.batch_id from import_source_operations o join import_sessions s on s.case_id=o.case_id
            and s.import_id=o.source_id where o.case_id=? order by s.created_at""", [case])
        client.delete(f"/api/v1/cases/{case}/sources/{last['source_id']}/operation", params={"expected_batch_id": last["batch_id"]}).raise_for_status()
        assert _state(client, case) == (true, 0)


@pytest.mark.parametrize("what", ["no number", "a file that begins later", "no balance", "neither"])
def test_what_does_not_prove_one_payment_a_day_apart_counts_twice_and_asks(client, make_case, what):
    rows, moments = _rows(LATE[:1]), {LATE[0][0]}
    if what in ("no number", "neither"):
        rows = [(*row[:4], "0") if row[0] in moments else row for row in rows]
    shifted = _shift(rows, moments)
    if what == "neither":
        rows, shifted = ([(at, amount, "" if number == "0" else held, way, number) for at, amount, held, way, number in listed] for listed in (rows, shifted))
    if what == "a file that begins later":
        shifted = [row for row in shifted if row[0].day > 3]
    if what == "no balance":
        shifted = [(at, amount, "", way, number) if at == LATE[0][0] + DAY else (at, amount, held, way, number) for at, amount, held, way, number in shifted]
        shifted.sort(key=lambda row: row[4])
    for order in (1, -1):
        case = make_case(f"open {order}")
        for raw in (_book(CARD, rows), _book(CARD, shifted))[::order]:
            _commit(client, case, preview(client, case, raw))
        shown, waiting = _state(client, case)
        assert len(shown) == len(rows) + 1 and waiting == 2, what


def test_the_later_day_is_shown_where_the_balances_close_with_it_alone(client, make_case):
    """Payments stand between the two days: the one file writes the payment of noon a day too early."""
    rows, at = _rows([(_at(9, "12:00:05"), Decimal("19.90"), "出")]), _at(9, "12:00:05")
    early = [(one - DAY if one == at else one, *rest) for one, *rest in rows]
    for order in (1, -1):
        case = make_case(f"later {order}")
        for raw in (_book(CARD, rows), _book(CARD, early))[::order]:
            _commit(client, case, preview(client, case, raw))
        assert _state(client, case) == ([(at, amount) for at, amount, *_ in rows], 0)
        assert [row["why"] for row in db.q_raw("select why from posting_days where case_id=?", [case])] == ["chain"]


def test_three_nights_of_their_own_numbers_written_a_day_later_are_asked_about(client, make_case):
    """No balance: the second night of the one file stands at the clock of the first night of the other, with another long number."""
    rows, nights = _rows([]), [(_at(21, "23:10:00") + day * DAY, Decimal("500.00"), "", "出", f"2024T{day + 1}0000002") for day in range(3)]
    late = [(_at(28, "10:00:00"), Decimal("1.00"), rows[-1][2] - 1501, "出", "2024T90000001")]
    case = make_case("three nights")
    for listed in (nights, _shift(nights, {at for at, *_ in nights})):
        _commit(client, case, preview(client, case, _book(CARD, rows + listed + late)))
    shown, waiting = _state(client, case)
    assert (len(shown), waiting) == (len(rows) + 4 + 3, 6)  # Without a balance nothing proves them one; each night is asked.


def test_a_payment_of_every_night_stays_as_often_as_a_file_lists_it(client, make_case):
    """One own number: both files list all nights, or the one ends where the other begins. No question either way."""
    rows = _rows([])
    at, held, nights = _at(21, "08:00:00"), rows[-1][2], []
    for day in range(4):
        nights += [(at + day * DAY, Decimal("500.00"), held + 500, "进", f"2024T{day + 1}0000001"),
                   (_at(21, "23:10:00") + day * DAY, Decimal("500.00"), held, "出", f"2024T{day + 1}0000002")]
    for name, files in (("all", (rows + nights, rows + nights)), ("next", (rows + nights[:4], nights[4:])), ("part", (rows + nights, nights[2:]))):
        case = make_case(name)
        for listed in files:
            _commit(client, case, preview(client, case, _book(CARD, listed)))
        shown, waiting = _state(client, case)
        assert (len(shown), waiting) == (len(rows) + len(nights), 0), name


def _three(own, numbered=True):
    """One payment of the 22nd that three files of one book date on three days that follow each other, and what all three print alike."""
    at = _at(22, "12:00:00")
    rows = _rows([(at, Decimal("44.40"), "出"), (_at(25, "10:00:00"), Decimal("12.00"), "出"), (_at(29, "10:00:00"), Decimal("13.00"), "出")])
    rows = rows if numbered else [(*row[:4], "0") if row[0] == at else row for row in rows]
    return at, rows, [_book(number, [(one + place * DAY if one == at else one, *rest) for one, *rest in rows]) for place, number in enumerate(own)]


ONE, BETWEEN, LAST = (CARD, CARD, CARD), (CARD, ACCOUNT, CARD), (CARD, CARD, ACCOUNT)


@pytest.mark.parametrize("own,order", [
    (ONE, (0, 1, 2)), (ONE, (2, 0, 1)), (BETWEEN, (0, 1, 2)), (BETWEEN, (0, 2, 1)), (BETWEEN, (2, 1, 0)), (LAST, (1, 2, 0))],
    ids=["one number", "one number, last first", "two numbers", "two numbers, the other last", "two numbers, backwards", "the other dated last"])
def test_three_files_that_date_a_payment_on_three_days_count_it_once_in_every_order(client, make_case, own, order):
    """Fault 39: the third print was a second payment, and nothing was asked."""
    at, rows, files = _three(own)
    case = make_case("three")
    for place in order:
        _commit(client, case, preview(client, case, files[place]))
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and _count(client, case) == len(rows)
    [asked] = posting_days.questions(case)
    [shown] = db.q_raw("select trade_time at_,amount from flows where id=?", [asked["flow_id"]])
    assert shown == {"at_": at, "amount": Decimal("44.40")} and same_side_pairs.undecided_groups(case) == []
    assert [item["field"] for item in source_ledger.open_questions(case)] == ["date"]
    for row in db.q_raw("select id from flows where case_id=? and amount=44.40", [case]):
        assert all(f"2024-03-{day}" in posting_days.note(case, row["id"]) for day in (22, 23, 24))


@pytest.mark.parametrize("own,order,days", [(ONE, (2, 0, 1), (22, 23, 24)), (BETWEEN, (0, 1, 2), (22, 24)), (BETWEEN, (2, 1, 0), (22, 24)), (LAST, (0, 1, 2), (22, 23))],
                         ids=["one number", "two numbers", "two numbers, backwards", "the other dated last"])
def test_three_days_without_a_number_count_and_are_asked_about(client, make_case, own, order, days):
    """Two prints of two own numbers are one where the balances close (``account_identity``); what nothing proves is asked."""
    at, rows, files = _three(own, numbered=False)
    case = make_case("bare")
    for place in order:
        _commit(client, case, preview(client, case, files[place]))
    shown, waiting = _state(client, case)
    assert waiting == 3 and shown == sorted([(one, amount) for one, amount, *_ in rows if one != at] + [(_at(day, f"{at:%H:%M:%S}"), Decimal("44.40")) for day in days])


@pytest.mark.parametrize("order", [(0, 1, 2, 3), (2, 0, 3, 1)], ids=["in turn", "mixed"])
def test_four_files_that_date_a_payment_on_four_days_count_it_once_in_every_order(client, make_case, order):
    at, rows, _ = _three(ONE)
    case = make_case("four")
    for place in order:
        _commit(client, case, preview(client, case, _book((CARD, ACCOUNT)[place % 2], [(one + place * DAY if one == at else one, *rest) for one, *rest in rows])))
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and _count(client, case) == len(rows) and same_side_pairs.undecided_groups(case) == []


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 2, 0)], ids=["in turn", "mixed"])
def test_two_payments_of_one_file_stay_two_where_another_dates_the_second_between_them(client, make_case, order):
    """One number used twice and one balance reached twice: the print between them is one of the two, never what joins them."""
    at = _at(22, "12:00:00")
    rows = _rows([(at, Decimal("44.40"), "出"), (_at(22, "18:00:00"), Decimal("20.00"), "进"), (_at(23, "16:00:00"), Decimal("24.40"), "进"),
                  (at + 2 * DAY, Decimal("44.40"), "出"), (_at(25, "10:00:00"), Decimal("12.00"), "出"), (_at(29, "10:00:00"), Decimal("13.00"), "出")])
    second = next(row for row in rows if row[0] == at + 2 * DAY)
    files = [_book(CARD, [(*row[:4], second[4]) if row[0] == at else row for row in rows]),
             _book(ACCOUNT, _shift([row for row in rows if row[0] != at], {at + 2 * DAY}, -1)),
             _book(CARD, [row for row in rows if row[0] > at + timedelta(hours=1)])]
    case = make_case("two of one file")
    for place in order:
        _commit(client, case, preview(client, case, files[place]))
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and _count(client, case) == len(rows)


def test_a_day_is_proved_only_where_no_other_combination_of_days_closes():
    """P, 12:00, is dated on three days and Q, 18:00, on two. The balances run Q, then P: on the 22nd and 23rd, or on the 22nd and 24th."""
    day = lambda number, clock: _at(number, clock)  # noqa: E731
    agreed = [(day(20, "09:00:00"), 90, 100, "before"), (day(28, "09:00:00"), 50, 40, "after")]
    q, p = ([day(22, "18:00:00"), day(23, "18:00:00")], 100, 80), ([day(number, "12:00:00") for number in (22, 23, 24)], 80, 50)
    assert posting_days._sides(agreed, {"p": p, "q": q}) == ({"p": [1, 2], "q": [0, 1]}, set())
    # A payment of the 23rd after P leaves one combination.
    agreed[1:] = [(day(23, "15:00:00"), 50, 45, "between"), (day(28, "09:00:00"), 45, 40, "after")]
    assert posting_days._sides(agreed, {"p": p, "q": q}) == ({"p": [1], "q": [0]}, set())
    # Two days each: both take the one or the other.
    agreed = [(day(20, "09:00:00"), 90, 100, "before"), (day(28, "09:00:00"), 50, 40, "after")]
    assert posting_days._sides(agreed, {"p": (p[0][:2], *p[1:]), "q": q}) == ({}, set())


@pytest.mark.parametrize("own", [CARD, ACCOUNT], ids=["one number", "two numbers"])
def test_two_payments_one_file_lists_two_days_apart_stay_two_beside_one_dated_between(client, make_case, own):
    at = _at(22, "12:00:00")
    rows = _rows([(at, Decimal("44.40"), "出"), (at + 2 * DAY - timedelta(hours=4), Decimal("44.40"), "进"), (at + 2 * DAY, Decimal("44.40"), "出")])
    files = _book(CARD, rows), _book(own, _shift(rows, {at})), _book(own, rows)
    case = make_case("two of them")
    for raw in files:
        _commit(client, case, preview(client, case, raw))
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and _count(client, case) == len(rows) and same_side_pairs.undecided_groups(case) == []
    # No payment stands between the two days, so the balances close with either: the day of this one is asked, no other.
    [asked], [shown] = posting_days.questions(case), db.q_raw("select f.trade_time at_ from posting_days a join flows f on f.id=a.flow_id where a.case_id=?", [case])
    assert shown == {"at_": at} and [item["fact"] for item in source_ledger.open_questions(case)] == [str(asked["flow_id"])]


def _week(day, number="2024S000000777", back=False, clock="12:00:00"):
    """Fourteen payments of March and one of 44.40 dated on ``day``; its true day is the 22nd. ``back``: 44.40 came in on the 24th."""
    ordinary = [(_at(1 + 2 * n, f"09:{7 * n % 60:02d}:11"), Decimal(f"{100 + 7 * n}.37"), "进" if n % 3 == 0 else "出") for n in range(14) if 1 + 2 * n not in (23, 25)]
    asked, held, rows = (_at(22, "12:00:00"), Decimal("44.40"), "出"), Decimal("50000.00"), []
    returned = [(_at(24, "12:00:00"), Decimal("44.40"), "进")] if back else []
    for place, (at, amount, way) in enumerate(sorted([*ordinary, asked, *returned])):
        held += amount if way == "进" else -amount
        rows.append((_at(day, clock) if (at, amount, way) == asked else at, amount, held, way, number if (at, amount, way) == asked else f"2024S{place:09d}"))
    return rows


@pytest.mark.parametrize("first,second,asked", [
    ((CARD, 22, "2024S000000777"), (CARD, 25, "2024S000000777"), 2), ((CARD, 25, "2024S000000777"), (CARD, 22, "2024S000000777"), 2),
    ((CARD, 22, "0"), (CARD, 25, "0"), 2), ((CARD, 22, "2024S000000777"), (CARD, 25, "0"), 2),
    ((CARD, 22, "2024S000000777"), (CARD, 25, "2024S000000888"), 0)],
    ids=["one number", "one number, the later first", "the balance alone", "one of them without a number", "two numbers"])
def test_two_files_that_date_a_payment_days_apart_count_both_and_are_asked(client, make_case, first, second, asked):
    """More than a day apart nothing proves one payment, and counting it twice is no more silent (ruling of 2027-01-02)."""
    case = make_case("days apart")
    for own, day, number in (first, second):
        _commit(client, case, preview(client, case, _book(own, _week(day, number))))
    shown, waiting = _state(client, case)
    assert waiting == asked and [(at, amount) for at, amount in shown if amount == Decimal("44.40")] == [(_at(day, "12:00:00"), Decimal("44.40")) for day in (22, 25)]
    assert len(shown) == len(_week(22)) + 1


@pytest.mark.parametrize("number", ["753018", "0"], ids=["six digits", "the balance alone"])
def test_days_apart_at_another_clock_is_asked_too(client, make_case, number):
    case = make_case("days apart, other clock")
    for day, clock in ((22, "12:00:00"), (25, "09:30:00")):
        _commit(client, case, preview(client, case, _book(CARD, _week(day, number, clock=clock))))
    shown, waiting = _state(client, case)
    assert waiting == 2 and len(shown) == len(_week(22)) + 1


def _two_of_a_balance(first, second):
    """Payments every other day, and 44.40 paid at ``first`` and ``second`` that leave one balance, without a number."""
    day = lambda number: datetime(2024, 1, 1, 9, 7 * number % 60, 11) + 2 * number * DAY  # noqa: E731
    given = [(day(number), Decimal(f"{100 + 7 * number}.37"), "进" if number % 3 == 0 else "出") for number in range(30)]
    spent = sum((amount if way == "进" else -amount for at, amount, way in given if first < at < second), Decimal(0)) - Decimal("44.40")
    given += [(first, Decimal("44.40"), "出"), (second, Decimal("44.40"), "出"), (first + 3 * DAY, abs(spent), "出" if spent > 0 else "进")]
    held, rows = Decimal("50000.00"), []
    for place, (at, amount, way) in enumerate(sorted(given)):
        held += amount if way == "进" else -amount
        rows.append((at, amount, held, way, "0" if at in (first, second) else f"2024S{place:09d}"))
    assert len({row[2] for row in rows if row[1] == Decimal("44.40")}) == 1
    return rows


@pytest.mark.parametrize("order", [1, -1], ids=["as made", "turned"])
@pytest.mark.parametrize("first,second,late,both,asked", [
    ((1, 6), (2, 6), 3, False, [(2, 6), (2, 9)]), ((2, 6), (2, 20), 1, True, [(2, 20), (2, 21)])], ids=["the nearest of two", "the next day first"])
def test_days_apart_the_nearest_row_is_asked(client, make_case, first, second, late, both, asked, order):
    """One file lists the second payment ``late`` days later. ``both``: that file has the first payment too, the other lacks it."""
    first, second = (datetime(2024, *day, 12) for day in (first, second))
    rows = _two_of_a_balance(first, second)
    moved = [(at + late * DAY if at == second else at, *rest) for at, *rest in rows]
    files = ([row for row in rows if row[0] != first], moved) if both else (rows, [row for row in moved if row[0] != first])
    case = make_case("the nearest")
    for raw in [_book(CARD, listed) for listed in files][::order]:
        _commit(client, case, preview(client, case, raw))
    assert _count(client, case) == len(rows) + 1
    found = db.q_raw("""select distinct f.trade_time at_ from same_side_group_members m join flows f on f.case_id=m.case_id and f.id=m.flow_id
        where m.case_id=? order by 1""", [case])
    assert [(row["at_"].month, row["at_"].day) for row in found] == asked


def _nights(days, clock="22:10:00", last=None):
    """44.40 in by day and out at ``clock`` on these days of March without a number, so that each night leaves one balance."""
    held, rows, hour = Decimal("900.00"), [], int(clock[:2])
    given = [(_at(1, "09:00:00"), Decimal("5.00"), "出"), (_at(2, "09:00:00"), Decimal("7.00"), "出")]
    for day in days:
        given += [(_at(day, clock) - timedelta(hours=9), Decimal("44.40"), "进"), (_at(day, clock), Decimal("44.40"), "出")]
    given += [(_at(last, "09:00:00"), Decimal("6.00"), "出")] if last else []
    for place, (at, amount, way) in enumerate(given):
        held += amount if way == "进" else -amount
        rows.append((at, amount, held, way, "0" if at.hour == hour and way == "出" else f"2024S{place:09d}"))
    return rows


def _later(rows):
    return [(row[0] + DAY, *row[1:]) if row[4] == "0" else row for row in rows]


def _pairs_asked(case):
    """The days of the two rows of each question."""
    moments = {row["id"]: row["trade_time"] for row in db.q_raw("select id,trade_time from flows where case_id=?", [case])}
    return sorted(sorted(moments[int(flow)].day for flow in group["member_ids"]) for group in same_side_pairs.undecided_groups(case))


WORKDAYS = [day for day in range(4, 23) if day % 7 not in (2, 3)]  # The 1st of March 2024 is a Friday.


@pytest.mark.parametrize("order", [1, -1], ids=["as made", "turned"])
@pytest.mark.parametrize("days,clock,last,asked", [
    (range(10, 12), "22:10:00", 15, [[10, 12]]), (range(10, 19), "22:10:00", 25, [[10, 19]]), (range(10, 19), "22:10:00", None, [[10, 19]]),
    (range(10, 19), "00:00:00", None, [[10, 19]]), (WORKDAYS, "22:10:00", None, [[4, 9], [11, 16], [18, 23]])],
    ids=["two nights", "inside both files", "up to the end of one file", "without a clock", "working days"])
def test_equal_nights_that_one_file_dates_a_day_later_are_asked_in_one_question(client, make_case, days, clock, last, asked, order):
    """Of every night but the first and the last both files have a row of one second, so these two stand alone."""
    rows = _nights(days, clock, last)
    case = make_case("equal nights")
    for raw in [_book(CARD, listed) for listed in (rows, _later(rows))][::order]:
        _commit(client, case, preview(client, case, raw))
    assert _count(client, case) == len(rows) + len(asked) and _pairs_asked(case) == asked


def test_equal_nights_of_two_statements_that_overlap_raise_no_question(client, make_case):
    rows = _nights(range(3, 26))
    case = make_case("overlapping statements")
    for listed in ([row for row in rows if row[0] < _at(20, "23:00:00")], [row for row in rows if row[0] > _at(12, "00:00:00")]):
        _commit(client, case, preview(client, case, _book(CARD, listed)))
    assert _count(client, case) == len(rows) and _pairs_asked(case) == []


def test_a_shorter_copy_of_one_file_silences_no_question(client, make_case):
    first = _week(22, "0")
    case = make_case("a cut copy")
    for listed in (first, _week(25, "0"), [row for row in first if row[0] < _at(24, "00:00:00")]):
        _commit(client, case, preview(client, case, _book(CARD, listed)))
    assert _count(client, case) == len(first) + 1 and _pairs_asked(case) == [[22, 25]]


def test_two_own_numbers_that_date_a_payment_days_apart_are_no_proved_book_and_stay_asked(client, make_case):
    """Each lists a payment the other lacks, so the two tables are not joined: every row counts and the tables are asked about."""
    at, rows, _ = _three(ONE)
    case = make_case("days apart, two own numbers")
    for own, late in ((CARD, 0), (ACCOUNT, 3)):
        _commit(client, case, preview(client, case, _book(own, [(one + late * DAY if one == at else one, *rest) for one, *rest in rows])))
    shown, waiting = _state(client, case)
    assert len(shown) == 2 * len(rows) and waiting == 2 * (len(rows) - 1)


def test_payments_days_apart_that_both_files_list_are_two_and_nothing_is_asked(client, make_case):
    """A payment, its return and the payment made again under one number reach one balance twice."""
    rows = _week(22, back=True)
    again = [*rows, (_at(25, "12:00:00"), Decimal("44.40"), next(row[2] for row in rows if row[0] == _at(22, "12:00:00")), "出", "2024S000000777")]
    rows = [row for row in again if row[0] <= _at(25, "12:00:00")]   # Balances end with the last payment of the two.
    case = make_case("both list two")
    for raw in (_book(CARD, rows), _book(CARD, rows) + b"\n"):
        _commit(client, case, preview(client, case, raw))
    shown, waiting = _state(client, case)
    assert waiting == 0 and len(shown) == len(rows)


@pytest.mark.parametrize("clock", ["12:00:00", "22:10:00"])
def test_one_payment_of_three_days_opens_no_question_about_the_nights_after_it(clock):
    """Thirty nights of two days each, the first of three. A payment of both files stands between them, so each has one day."""
    night, held, agreed, shifted = _at(2, clock), 1000, [(_at(1, "09:00:00"), 1010, 1000, "before")], {}
    for number in range(30):
        days = [night + (number + shift) * DAY for shift in range(2 if number else 3)]
        shifted[f"night {number:02d}"] = days, held, held - 7
        agreed.append((days[0] + timedelta(hours=6), held - 7, held - 10, f"day {number:02d}"))
        held -= 10
    assert posting_days._sides(agreed, shifted) == (dict.fromkeys(shifted, [0]), set())
    # Without the payments between them there are too many combinations to try: nothing is called proved.
    assert posting_days._sides(agreed[:1], shifted)[1] == shifted.keys()


def test_a_record_without_a_row_of_a_table_does_not_stop_the_comparison(client, make_case):
    """As records of an older import are kept: the ledger comparison joined it, and no table row states it."""
    at, rows, files = _three(BETWEEN)
    case = make_case("without a row")
    for raw in files:
        _commit(client, case, preview(client, case, raw))
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    [first] = db.q_raw("select id from flows where case_id=? and trade_time=?", [case, at])
    with db.transaction():
        db.x("delete from flow_sources where case_id=? and flow_id=?", [case, first["id"]])
        same_side_pairs.rebuild(case)
    assert _count(client, case) == len(rows)
