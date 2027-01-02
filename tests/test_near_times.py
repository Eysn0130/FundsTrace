"""One payment that two files print at different times counts once where the bank's number and the balance prove it, and is
asked about otherwise; payments that are two stay two, and are not asked about without a reason. Each case is an account
of its own in the same two archives, and what counts is compared with what the case says was paid. Synthetic files only."""
from datetime import datetime, timedelta
import random

import pytest

from app import account_identity, db, near_times, same_side_pairs
from test_unread_files import bring_in, zipped

DAY = datetime(2025, 3, 3, 9, 17, 8)
PEER, OTHER = "6000990000000000012", "6000990000000000029"


def after(**given):
    return lambda at: str(at + timedelta(**given))


CLOCKS = {"the same": after(), "thousandths": lambda at: f"{at}.347", "the minute as :00": lambda at: f"{at:%Y-%m-%d %H:%M}:00",
          "1 s": after(seconds=1), "41 s": after(seconds=41), "150 s": after(seconds=150), "90 min": after(minutes=90),
          "past midnight": after(hours=17), "a day": after(days=1)}
SAYS = {"both": ("number", "balance"), "number": ("number",), "balance": ("balance",), "neither": ()}


def payment(at, amount, balance, number="", peer=PEER, side="借"):
    return {"at": at, "amount": amount, "balance": balance, "number": number, "peer": peer, "side": side}


def book(seed, times, *, equal=False, numbers="issued"):
    """Payments one after another with the balance each leaves; numbers as a bank issues them, or a counter's, or a batch's."""
    rnd, held, rows = random.Random(seed), 900_000 + 10_007 * seed, []
    for turn, at in enumerate(times):
        amount = 1100 + seed + (0 if equal else 137 * turn)
        held -= amount
        number = {"issued": str(rnd.randrange(10**17, 10**18)), "counter": f"{40000001 + 100 * seed + turn}", "batch": f"{7730518840261955 + seed}"}[numbers]
        rows.append(payment(at, amount, held, number))
    return rows


def table(own, rows, clock="the same", says=("number", "balance")):
    lines = ["交易时间,本方账号,对方账号,借贷标志,交易金额" + (",交易流水号" if "number" in says else "") + (",余额" if "balance" in says else "")]
    lines += [",".join([CLOCKS[clock](row["at"]), own, row["peer"], row["side"], f"{row['amount']}.00",
                        *([row["number"]] if "number" in says else ()), *([f"{row['balance']}.00"] if "balance" in says else ())]) for row in rows]
    return "\n".join(lines) + "\n"


def account(index):
    return f"6200990{index * 7919 + 13:012}"


def brought(client, case, *files):
    """Import the files, each {account: text}, one archive after the other, and wait for what is compared behind them."""
    for turn, texts in enumerate(files):
        bring_in(client, case, f"{turn}.zip", zipped(**{f"{own}-{turn}.csv": text for own, text in texts.items()}))
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(case) is None


def counted(case):
    """{account: (payments, questions)}."""
    paid = {row["own"]: row["n"] for row in db.q_raw("""select f.self_account own,count(distinct coalesce(m.kept_id,f.id)) n from flows f
        left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id where f.case_id=? group by 1""", [case])}
    asked = {row["own"]: row["n"] for row in db.q_raw("""select f.self_account own,count(*) n from same_side_group_pairs p
        join flows f on f.case_id=p.case_id and f.id=p.left_id where p.case_id=? and p.judged is null group by 1""", [case])}
    return {own: (n, asked.get(own, 0)) for own, n in paid.items()}


TIMES = [DAY, DAY + timedelta(minutes=21, seconds=4), DAY + timedelta(days=1, minutes=3), DAY + timedelta(days=3, seconds=9)]


def expected(clock, says):
    if clock == "the same" or says == "both" and clock != "a day":
        return 4, 0
    if clock == "a day":
        # Ruling of 2027-01-02: what one clock a day apart leaves unproved is asked. Number and balance prove one payment
        # only where both files cover both days, which is so for the second of the four alone; there even the clock alone asks.
        return {"both": (7, 3), "neither": (8, 1)}.get(says, (8, 4))
    if clock == "thousandths":
        return 4, 0
    return (8, 4) if says != "neither" or clock not in ("90 min", "past midnight") else (8, 0)


@pytest.mark.parametrize("finer_first", [False, True])
def test_every_clock_with_every_proof(client, make_case, finer_first):
    case, files, truth = make_case("SYN clocks"), ({}, {}), {}
    for index, (clock, says) in enumerate((clock, says) for clock in CLOCKS for says in SAYS):
        own, rows = account(index), book(index, TIMES)
        files[0][own], files[1][own] = table(own, rows, says=SAYS[says]), table(own, rows, clock, SAYS[says])
        truth[own] = clock, says, expected(clock, says)
    brought(client, case, *(files[::-1] if finer_first else files))
    found = counted(case)
    assert [(*said[:2], found[own]) for own, said in truth.items()] == list(truth.values())


def test_what_is_two_payments_stays_two_and_nobody_is_asked_without_a_reason(client, make_case):
    minute = [DAY, DAY + timedelta(seconds=20), DAY + timedelta(hours=5)]
    twenty = [DAY + timedelta(hours=7 * turn) for turn in range(24)]
    case, files, truth = make_case("SYN two payments"), ({}, {}), {}

    def add(name, first, second, want):
        own = account(500 + len(truth))
        files[0][own], files[1][own] = (table(own, *given) if isinstance(given, tuple) else table(own, given) for given in (first, second))
        truth[own] = name, want

    both, number, neither = SAYS["both"], SAYS["number"], ()
    one, two, three, four, five = (book(10 + turn, minute, equal=True) for turn in range(5))
    # Two equal payments of one minute, printed in both files.
    add("one minute, one clock", (one, "the same", neither), (one, "the same", neither), (3, 0))
    add("one minute, late, both", (two, "the same", both), (two, "41 s", both), (3, 0))
    add("one minute, late, neither", (three, "the same", neither), (three, "41 s", neither), (6, 3))
    add("one minute, :00, both", (four, "the same", both), (four, "the minute as :00", both), (3, 0))
    # Written to the minute, the two rows of the one file are alike in all, which is asked about without the other file too.
    add("one minute, :00, neither", (five, "the same", neither), (five, "the minute as :00", neither), (6, 4))
    # The clock is late by just the distance of the two: each moment of the one file meets the other payment.
    for seed, says, want in ((60, both, (3, 0)), (61, number, (6, 3)), (62, SAYS["balance"], (6, 3)), (63, neither, (5, 2))):
        rows = book(seed, [DAY, DAY + timedelta(seconds=41), DAY + timedelta(hours=5)], equal=True)
        add(f"late by their distance {seed}", (rows, "the same", says), (rows, "41 s", says), want)
    rows = book(64, TIMES)
    add("one row alone in the other file", (rows, "the same", both), (rows[1:2], "41 s", both), (4, 0))
    # One sum to several payees: a late row meets another payee's row at its moment.
    payees = [f"60009{turn:03}0000000{turn:04}" for turn in range(12)]
    for seed, apart, says, want in ((70, 1, neither, (12, 12)), (71, 41, neither, (24, 12)), (72, 41, both, (12, 0)), (73, 0, neither, (24, 12))):
        rows = [{**row, "peer": peer} for row, peer in zip(book(seed, [DAY + timedelta(seconds=apart * turn) for turn in range(12)], equal=True), payees)]
        add(f"to twelve payees {seed}", (rows, "the same", says), (rows, "1 s" if apart == 1 else "41 s", says), (24, 12) if apart == 1 else want)
    # Two payments of one second in the one file, of which the other writes one late.
    rows = book(74, [DAY, DAY, DAY + timedelta(hours=5)], equal=True)
    add("one of two of a second", (rows, "the same", neither), ([rows[0], {**rows[1], "at": DAY + timedelta(seconds=41)}, rows[2]], "the same", neither), (4, 2))
    # A clock that is late lands on midnight, which else says that no time is known.
    for seed, says, want in ((75, both, (3, 0)), (76, number, (6, 3)), (77, neither, (6, 3))):
        rows = book(seed, [datetime(2025, 3, 3 + turn, 23, 59, 59) for turn in range(3)])
        add(f"late on midnight {seed}", (rows, "the same", says), (rows, "1 s", says), want)
    # One file lists two of them, the other one.
    six = book(16, minute, equal=True)
    add("one of two", (six, "the same", neither), (six[1:], "41 s", neither), (5, 2))
    # One amount paid twice a day, each time with its own number and balance.
    salaries = book(2, [DAY + timedelta(hours=6 * turn, seconds=turn) for turn in range(8)], equal=True)
    add("paid twice a day", salaries[::2], salaries[1::2], (8, 0))
    near, numbered, balanced = (book(30 + turn, [DAY + timedelta(minutes=4 * turn) for turn in range(8)], equal=True) for turn in range(3))
    add("paid every few minutes", near[::2], near[1::2], (8, 0))
    add("its own numbers alone", (numbered[::2], "the same", number), (numbered[1::2], "the same", number), (8, 0))
    add("its own balances alone", (balanced[::2], "the same", SAYS["balance"]), (balanced[1::2], "the same", SAYS["balance"]), (8, 0))
    # A counter's numbers and a batch's are no proof, not even beside one balance.
    for seed, kind in ((40, "counter"), (50, "batch")):
        rows = book(seed, TIMES, numbers=kind)
        add(kind, (rows, "the same", both), (rows, "41 s", both), (8, 4))
        rows = book(seed + 1, TIMES, numbers=kind)
        add(kind + ", an hour apart, other balances", rows, [{**row, "at": row["at"] + timedelta(hours=1), "balance": row["balance"] - 5} for row in rows], (8, 0))
    # That the clocks of the two files agree in all else keeps a pair that each lists alone not quiet.
    shared = book(5, twenty)
    lone = [payment(DAY + timedelta(days=8, minutes=5 * turn), 77, 500_000 - 77 * turn, f"90417{turn}8823305517") for turn in range(2)]
    add("clocks agree", ([*shared, lone[0]], "the same", neither), ([*shared, lone[1]], "the same", neither), (26, 1))
    # A book of its own: two accounts that list one book are asked about all of it (``_copied_rows``).
    shared = book(9, twenty)
    add("far apart", ([*shared, lone[0]], "the same", neither), ([*shared, {**lone[1], "at": lone[1]["at"] + timedelta(minutes=30)}], "the same", neither), (26, 0))
    shared, late = book(8, twenty), {**lone[0], "at": lone[1]["at"]}
    add("clocks agree, one number", ([*shared, lone[0]], "the same", number), ([*shared, late], "the same", number), (26, 1))
    # Another counterparty, without a number; the next export of the account.
    rows = book(6, TIMES)
    add("another party", (rows, "the same", neither), ([{**row, "peer": OTHER} for row in rows], "41 s", neither), (8, 0))
    add("the next export", ([payment(DAY, 50, 0)], "the same", neither), ([payment(DAY + timedelta(minutes=16), 50, 0)], "the same", neither), (2, 0))
    # Paid, given back, and paid again: one balance, but the money moved twice.
    again = [payment(DAY, 300, 700, "5510093318420077"), payment(DAY + timedelta(minutes=2), 300, 1000, "6620093318420078", side="贷"),
             payment(DAY + timedelta(minutes=5), 300, 700, "5510093318420077")]
    add("given back between", (again[:2], "the same", both), (again[2:], "the same", both), (3, 1))
    brought(client, case, *files)
    found = counted(case)
    assert [(said[0], found[own]) for own, said in truth.items()] == list(truth.values())


def test_hundreds_of_equal_payments_of_one_second_are_all_asked(client, make_case):
    case, files, truth = make_case("SYN bulk"), ({}, {}), {}
    for index, (count, apart) in enumerate(((260, 0), (600, 0), (300, 1))):
        own, rows = account(980 + index), book(80 + index, [DAY + timedelta(seconds=apart * turn) for turn in range(count)], equal=True)
        files[0][own], files[1][own] = table(own, rows, says=()), table(own, rows, "41 s", ())
        # Of payments a second apart those of the late file meet later ones at their moment; the rest are asked.
        truth[own] = count * 2 if not apart else count + 41
    brought(client, case, *files)
    found = counted(case)
    # A group of more than 64 rows is one question.
    asked = {row["own"]: row["n"] for row in db.q_raw("""select f.self_account own,count(*) n from same_side_group_members m
        join flows f on f.case_id=m.case_id and f.id=m.flow_id where m.case_id=? group by 1""", [case])}
    assert {own: paid for own, (paid, _) in found.items()} == truth
    assert [asked[own] for own in truth] == [520, 1200, 82]


def test_three_files_and_three_clocks_make_one_payment(client, make_case):
    case, files, truth = make_case("SYN three clocks"), ({}, {}, {}), {}
    for index, (says, want) in enumerate({"both": (4, 0), "neither": (12, 8)}.items()):
        own, rows = account(900 + index), book(index, TIMES)
        for texts, clock in zip(files, ("the same", "41 s", "150 s")):
            texts[own] = table(own, rows, clock, SAYS[says])
        truth[own] = want
    brought(client, case, *files)
    assert counted(case) == truth


def test_an_existing_case_is_compared_again_without_reading_its_files_and_a_withdrawal_takes_the_rule_back(client, make_case, monkeypatch):
    case, files, truth = make_case("SYN existing"), ({}, {}), {}
    for index, (says, want) in enumerate({"both": (4, 0), "number": (8, 4), "neither": (8, 4)}.items()):
        own, rows = account(950 + index), book(index, TIMES)
        files[0][own], files[1][own] = table(own, rows, says=SAYS[says]), table(own, rows, "41 s", SAYS[says])
        truth[own] = want
    with monkeypatch.context() as old:
        old.setattr(same_side_pairs, "POLICY", "same-side-pending-v24")
        old.setattr(near_times, "compared", lambda *_: (set(), set(), {}))
        brought(client, case, *files)
        assert set(counted(case).values()) == {(8, 0)}
    assert int(case) in same_side_pairs.stale()
    same_side_pairs.ensure()
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    assert counted(case) == truth
    first = client.get("/api/batches", params={"case_id": case}).json()[-1]["id"]
    assert client.delete(f"/api/batches/{first}", params={"case_id": case}).status_code == 200
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    assert set(counted(case).values()) == {(4, 0)}
