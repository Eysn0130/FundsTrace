"""One file writes its times with an offset and the other without: a bare time gains no zone. The bank's number or the
balance proves one payment; without either both count and are asked (ruling of 2027-01-02). Synthetic files only."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import account_identity, db
from test_mirror_pending_groups import export_import
from test_near_times import account, brought, counted

PLAIN = "%Y-%m-%d %H:%M:%S"
DAY = datetime(2025, 3, 1, 1, 30, 5)
ROWS = 6
# How the second file writes the times of the first, and by how many hours its clock is another. The last two put an offset on local time.
FORMS = {"+08:00": (PLAIN + "+08:00", 0), "+0800": ("%Y-%m-%dT%H:%M:%S+0800", 0), "Z": ("%Y-%m-%dT%H:%M:%SZ", -8),
         "-05:00": (PLAIN + "-05:00", -13), "Z on local time": ("%Y-%m-%dT%H:%M:%SZ", 0), "-05:00 on local time": (PLAIN + "-05:00", 0)}
SAYS = {"both": (True, True), "number": (True, False), "balance": (False, True), "neither": (False, False)}


def _line(own, at, moved, held, number, peer, says):
    numbers, balances = says
    return ",".join([own, "虚构甲", at, "" if moved > 0 else f"{-moved}", f"{moved}" if moved > 0 else "",
                     *([number] if numbers else ()), *([str(held)] if balances else ()), f"虚构乙{peer}", f"600099000000000{peer:02d}", "转账"])


def _head(says):
    numbers, balances = says
    return "本方账号,本方户名,交易时间,支出金额,收入金额" + ",交易流水号" * numbers + ",账户余额" * balances + ",对方户名,对方账号,摘要"


def _text(own, index, form, shift, says, later=0):
    held, lines = Decimal(50000) + 100 * index, [_head(says)]
    for place in range(ROWS):
        moved = Decimal(f"{100 + 7 * place + 100 * index}.{13 + place}") * (1 if place % 3 == 2 else -1)
        held += moved
        at = DAY + timedelta(days=place, hours=4 * place + shift, seconds=later)
        lines.append(_line(own, at.strftime(form), moved, held, f"7349055120{index:02d}{place}{(place * 7919 + index * 31) % 10000:04d}", place, says))
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("order", [1, -1], ids=["offsets later", "offsets first"])
def test_a_payment_counts_once_beside_its_time_with_an_offset_only_where_proved(client, database, make_case, order):
    case, plain, zoned, expected = make_case("offsets"), {}, {}, {}
    for index, (form, says) in enumerate((form, says) for form in FORMS for says in SAYS):
        own = account(index)
        plain[own], zoned[own] = _text(own, index, PLAIN, 0, SAYS[says]), _text(own, index, *FORMS[form], SAYS[says])
        expected[own] = (ROWS, 0) if says != "neither" else (2 * ROWS, ROWS)
    brought(client, case, *(plain, zoned)[::order])
    assert counted(case) == expected
    # No time of either file has become another.
    assert db.q_raw("select count(*) n from flows where case_id=? and trade_time_utc is null and trade_time_offset is null", [case]) == [{"n": ROWS * len(plain)}]
    assert db.q_raw("select count(*) n from flows where case_id=? and trade_time_utc is not null", [case]) == [{"n": ROWS * len(zoned)}]

    _, reopened = export_import(client, case)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and counted(reopened) == expected
    with db._lock:
        db._con.close()
        db._con = None
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and counted(case) == expected


def test_what_is_two_payments_stays_two_beside_an_offset(client, make_case):
    """Another balance or another number of the bank; and a time some seconds away is asked as it is without an offset."""
    case, one, two, three = make_case("two"), account(1), account(2), account(3)
    both, balance, neither = SAYS["both"], SAYS["balance"], SAYS["neither"]
    sums = {one: Decimal("-50.00"), two: Decimal("-61.00"), three: Decimal("-72.00")}
    line = lambda own, at, held, number, says: _head(says) + "\n" + _line(own, at, sums[own], held, number, 1, says) + "\n"
    brought(client, case, {one: line(one, "2025-03-01 10:00:00", "950.00", "734905512066010001", both), two: line(two, "2025-03-01 10:00:00", "950.00", "", balance),
                           three: line(three, "2025-03-01 10:00:00", "", "", neither)},
            {one: line(one, "2025-03-01 10:00:00+08:00", "900.00", "734905512066027912", both), two: line(two, "2025-03-01 10:00:00+08:00", "900.00", "", balance),
             three: line(three, "2025-03-01 10:00:03+08:00", "", "", neither)})
    assert counted(case) == {one: (2, 0), two: (2, 0), three: (2, 1)}


def test_the_very_moment_comes_before_the_written_clock(client, make_case):
    """Two equal payments eight hours apart: 10:00Z is the later one. Without a balance both files' rows count, and one is asked."""
    case, one, two = make_case("moments"), account(1), account(2)
    balance, neither = SAYS["balance"], SAYS["neither"]
    line = lambda own, at, held, says: _line(own, at, Decimal("-50.00" if own == one else "-61.00"), held, "", 1, says) + "\n"
    brought(client, case, {own: _head(says) + "\n" + line(own, "2025-03-01 10:00:00", "950.00", says) + line(own, "2025-03-01 18:00:00", "900.00", says)
                           for own, says in ((one, balance), (two, neither))},
            {own: _head(says) + "\n" + line(own, "2025-03-01T10:00:00Z", "900.00", says) for own, says in ((one, balance), (two, neither))})
    assert counted(case) == {one: (2, 0), two: (3, 1)}


def test_a_day_alone_is_asked_beside_a_time_with_an_offset(client, make_case):
    case, own, says = make_case("days"), account(1), SAYS["neither"]
    line = lambda at: _head(says) + "\n" + _line(own, at, Decimal("-50.00"), "", "", 1, says) + "\n"
    brought(client, case, {own: line("2025-03-01")}, {own: line("2025-03-01T20:00:00Z")}, {own: line("2025-03-01T02:00:00Z")})
    assert counted(case) == {own: (3, 1)}
