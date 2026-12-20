"""A missing card or an overlapping source clock cannot supply the twentieth step."""
from decimal import Decimal

import pytest

from app import table_amount_sign
from test_flag_inverted_facts import HEADER, WAIT, _check, _payment
from test_signed_amount_direction import _csv


@pytest.fixture(autouse=True)
def _v8_order(monkeypatch):
    # Exercise the v8 decision path while the shared reading registry is staged separately.
    if table_amount_sign.VERSION == 7:
        monkeypatch.setattr(table_amount_sign, "VERSION", 8)


def _book(count=21):
    """Each written flag is opposite to the signed change, starting at 1000.00."""
    balance = Decimal("1000.00")
    rows = []
    for n in range(count):
        delta = Decimal(100 + n).scaleb(-2) * (-1 if n % 3 == 2 else 1)
        balance += delta
        rows.append([f"2026-03-01 10:{n:02}:00", str(abs(delta)), "出" if delta > 0 else "进",
                     str(balance), "SYN-A", f"SYN-P{n}", "CNY", "SYN-CARD-1"])
    return rows


def _verify(client, case, rows, expected, *, reverse=False, database=None):
    if reverse:
        rows, expected = rows[::-1], expected[::-1]
    data = _csv(HEADER + ["交易币种", "交易卡号"], rows)
    _, records = _check(client, case, data, expected, database=database)
    for i, (row, outcome) in enumerate(zip(rows, expected), 2):
        if outcome != WAIT:
            basis = "explicit_direction" if outcome == _payment(row, currency=row[6]) else "source_running_balance"
            assert records[i]["details"]["direction_basis"] == basis


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("card", ["", "****", "6210****01", "SYN-CARD-1", "SYN-CARD-2"])
def test_possible_card_posting_cannot_be_stepped_over(client, make_case, card, reverse):
    rows = _book()
    # 1004.15 -> 1005.15 -> 1005.25. Only the 1.00 step agrees with its flag.
    other = ["2026-03-01 10:09:30", "1.00", "进", "1005.15", "SYN-A", "SYN-Q", "CNY", card]
    independent = card == "SYN-CARD-2"
    expected = [WAIT if independent and not i else _payment(row, inverse=independent) for i, row in enumerate(rows)]
    rows.insert(10, other)
    expected.insert(10, _payment(other))
    _verify(client, make_case(), rows, expected, reverse=reverse)


@pytest.mark.parametrize("zoned", [False, True])
@pytest.mark.parametrize("second", ["00.500", "01.500"])
def test_seconds_bound_the_whole_second_on_the_posting_clock(client, make_case, database, zoned, second):
    rows = _book()
    if zoned:
        for row in rows:
            row[0] += "+08:00"
    rows[11][0] = f"2026-03-01 11:10:{second}+09:00" if zoned else f"2026-03-01 10:10:{second}"
    # 10:10:00 covers .000000 through .999999. The next second is strictly later.
    ordered = second == "01.500"
    expected = [WAIT if ordered and not i else _payment(row, inverse=ordered) for i, row in enumerate(rows)]
    _verify(client, make_case(), rows, expected, reverse=zoned, database=database)


def test_overlapping_cluster_neither_proves_nor_anchors_a_step(client, make_case):
    rows = _book(26)
    rows[11][0] = "2026-03-01 10:10:00.100"
    rows[12][0] = "2026-03-01 10:10:00.999999"
    # Both fractions fall in row 10's second. The 21 remaining steps suffice.
    expected = [WAIT if i in {0, 10, 11, 12, 13} else _payment(row, inverse=True)
                for i, row in enumerate(rows)]
    _verify(client, make_case(), rows, expected, reverse=True)


def test_fractional_instants_in_one_second_can_be_strictly_ordered(client, make_case):
    rows = _book()
    rows[10][0] += ".100"
    rows[11][0] = "2026-03-01 10:10:00.500"
    _verify(client, make_case(), rows, [WAIT, *(_payment(row, inverse=True) for row in rows[1:])])


def test_card_gap_is_local_in_time_account_and_currency(client, make_case, database):
    rows = _book(22)
    # The gap is printed last, but falls between rows 9 and 10. The other
    # 20 steps remain usable. A separate account and a USD posting cannot
    # consume further steps on this CNY card.
    extra = [["2026-03-01 10:07:30", "1.00", "进", "80.00", "SYN-B", "SYN-Q", "CNY", ""],
             ["2026-03-01 10:08:30", "1.00", "进", "90.00", "SYN-A", "SYN-R", "USD", ""],
             ["2026-03-01 10:09:30", "1.00", "进", "95.00", "SYN-A", "SYN-S", "CNY", ""]]
    expected = [WAIT if i in {0, 10} else _payment(row, inverse=True) for i, row in enumerate(rows)]
    _verify(client, make_case(), rows + extra, expected + [_payment(row, currency=row[6]) for row in extra],
            database=database)


@pytest.mark.parametrize("gap", ["", "****", "SYN-CARD-2"])
@pytest.mark.parametrize("reverse", [False, True])
def test_physical_chain_respects_account_card_gaps(gap, reverse):
    from app import balance_chain

    def entry(balance, *changes):
        return balance_chain.Entry(Decimal(balance), tuple(map(Decimal, changes)))

    card = ("SYN-A", "HKD", "SYN-CARD-1")
    rows = [(card, 1, entry(100, 18)), (("SYN-A", "HKD", gap), 2, entry(80, 10)),
            (card, 3, entry(92, 8, -8)), (card, 4, entry(96, 4, -4))]
    streams = table_amount_sign.posting_streams(rows[::-1] if reverse else rows)
    proven = {}
    for stream in streams.values():
        chain = balance_chain.analyse(entry for _, entry in stream)
        proven.update((key, move) for (key, _), move in zip(stream, chain.movement) if move)
    # 100 - 8 = 92 only across a *known* independent card. The next
    # 92 + 4 = 96 belongs to the same card regardless of the gap.
    assert proven == ({3: -8, 4: 4} if gap == "SYN-CARD-2" else {4: 4})


@pytest.mark.parametrize("kind", ["card", "clock"])
def test_old_readings_keep_their_original_twenty_steps(kind):
    from app import amount_sign_history
    from test_flag_inverted_segment import _stream

    facts = _stream(21)
    if kind == "card":
        for fact in facts:
            fact["card"] = "SYN-CARD-1"
        facts.insert(10, dict(facts[0], card="", row=30, time="2026-01-01 10:09:30", balance="0.00"))
    else:
        facts[11]["time"] = "2026-01-01 10:10:00.500"
    assert not table_amount_sign.flag_inverted_segments(facts)
    for version in range(3, 8):
        assert amount_sign_history.saved(version, 8) == version
        overrides = amount_sign_history.inverted(version, facts, set(), unlocated=False)
        if version == 3 or version == 4 and kind == "card":
            assert not overrides
        else:
            assert overrides == {("sheet", n + 2): (None if n == 0 else "out" if n % 3 == 2 else "in")
                                 for n in range(21)}


@pytest.mark.parametrize("marker", ["overlap", "missing", "masked"])
def test_same_entry_refutation_survives_an_uncertain_link(marker):
    from test_flag_inverted_segment import _stream

    facts = _stream(26)
    for fact in facts:
        fact["card"] = "SYN-CARD-1"
    if marker == "overlap":
        facts[11]["time"] = "2026-01-01 10:10:00.500"
    else:
        facts[11]["card"] = "" if marker == "missing" else "62****01"
    # More than twenty uncontested steps remain. This row cannot add a
    # step, but a same-entry refutation still applies to a possible book.
    assert table_amount_sign.flag_inverted_segments(facts)
    facts[11]["witness"] = facts[11]["flag"]
    assert not table_amount_sign.flag_inverted_segments(facts)


def test_unassigned_card_can_disprove_but_not_extend_the_inversion(client, make_case, database):
    rows = _book(26)
    # Row 11 says 进. Its own named before/after balances establish that
    # receipt even though its card cannot be distinguished from this book.
    for row in rows:
        row.append("")
    rows[11][7] = "62****01"
    rows[11][8] = str(Decimal(rows[11][3]) - Decimal(rows[11][1]))
    header = [*HEADER, "交易币种", "交易卡号", "交易前账面余额"]
    header[3] = "交易后账面余额"
    _, records = _check(client, make_case(), _csv(header, rows), [_payment(row) for row in rows], database=database)
    assert records[13]["details"]["balance_basis"] == "same_entry_exact"
    assert all(row["details"]["direction_basis"] == "explicit_direction" for row in records.values())
