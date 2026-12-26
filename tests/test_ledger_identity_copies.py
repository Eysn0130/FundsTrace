"""One batch of postings under several own numbers counts once, and accounts moved alike stay apart.

Ruling of 2026-12-24 on a real case whose tables state one ledger under two to seven own numbers, in one
sheet or in several files. Synthetic rows only, through preview, commit, the totals and the canvas. What
each bar asks is in test_account_identity.
"""
from datetime import timedelta
from decimal import Decimal

import pytest

from app import account_identity, db
from app.same_side_pairs import undecided_count
from test_account_identity import _borrower, _collects, _employee, _personal, _shared_out, _swept, _swept_hourly
from test_cross_source_support import register
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, CARD, COUNTERS, THIRD, _book, _busy, _total
from test_ledger_identity_readers import _canvas

OTHER_CARD = "6222000011110019"


def _sheet(name, books, *, serial=True, holders={}):
    """One table that lists each ``(own number, rows)`` below the other. ``holders``: names other than the common one."""
    parts = [_book(name, "本方账号", own, rows, serial=serial, holder=holders.get(own, "李四"))[1] for own, rows in books]
    return name, parts[0] + b"".join(part.split(b"\n", 1)[1] for part in parts[1:])


def _verdicts(cid):
    return {(row["left_key"], row["right_key"]): row["verdict"] for row in db.q_raw(
        "select left_key,right_key,verdict from standing_ledger_identity_pairs where case_id=?", [cid])}


@pytest.mark.parametrize("numbers", [2, 3])
@pytest.mark.parametrize("files,serial", [("one", True), ("one", False), ("several", False)])
def test_one_batch_under_several_own_numbers_reads_as_one_import_of_it(client, make_case, numbers, files, serial):
    """The same rows under each number, in one sheet or a file each: the nodes, the postings and the money
    are those of the rows imported once."""
    cid, once = make_case("copies several"), make_case("copies once")
    rows = _busy()
    register(client, once, _book("once.csv", "本方账号", ACCOUNT, rows, serial=serial))
    alone = _check(client, once, 60, 60, _total(rows))
    books = [(own, rows) for own in (ACCOUNT, THIRD, OTHER_CARD)[:numbers]]
    for sheet in ([books] if files == "one" else [[book] for book in books]):
        register(client, cid, _sheet(f"{sheet[0][0]}.csv", sheet, serial=serial))
    canvas = _check(client, cid, 60, 60 * numbers, _total(rows))
    [kept] = set(canvas["nodes"]) & {own for own, _ in books}
    assert len(canvas["nodes"]) == len(alone["nodes"])
    renamed = sorted(tuple(kept if part == ACCOUNT else part for part in edge) for edge in alone["edges"])
    assert sorted(canvas["edges"]) == renamed
    assert set(_verdicts(cid).values()) == {"same"}


def test_rows_only_one_of_the_numbers_states_are_counted(client, make_case):
    """Each number also holds a posting the other lacks, and one export leaves some cells blank: the rows
    alike count once and the two others once each. A row whose counterparty or transaction number is blank in one
    of them is not certain to be the other's: both count, and it is asked about (rulings of 2026-12-26)."""
    cid = make_case("copies stray")
    rows = _busy(120)
    mine, theirs = rows[:40] + rows[41:], rows[:80] + rows[81:]
    # Rows 20 and 21 are numbered in one and name their counterparty in the other alone.
    mine = [(stamp, "" if number in (20, 21) else counter, side, amount, balance, serial)
            for number, (stamp, counter, side, amount, balance, serial) in enumerate(mine)]
    theirs = [(stamp, "" if number in (5, 6) else counter, side, amount, balance, "" if number in (7, 8, 20, 21) else serial)
              for number, (stamp, counter, side, amount, balance, serial) in enumerate(theirs)]
    register(client, cid, _sheet("both.csv", [(ACCOUNT, mine), (THIRD, theirs)]))
    unsure = [rows[at] for at in (5, 6, 7, 8, 20, 21)]
    canvas = _check(client, cid, 126, 238, _total([*rows, *unsure]))
    assert undecided_count(cid) == 6
    # Each holds a posting of its own within the days both cover: two accounts that share rows, not one.
    assert {ACCOUNT, THIRD} <= set(canvas["nodes"])
    # Only the rows written without a counterparty stand without one.
    unnamed = [edge for edge in canvas["edges"] if not set(edge[:2]) <= {ACCOUNT, THIRD, *COUNTERS}]
    assert unnamed and all(any(end.startswith("ftn_") for end in edge[:2]) for edge in unnamed)


def _without(book, column):
    """One export without one of its columns."""
    name, data = book
    lines = [line.split(",") for line in data.decode().splitlines()]
    at = lines[0].index(column)
    return name, "\n".join(",".join(line[:at] + line[at + 1:]) for line in lines).encode()


# What fills a column of transaction numbers and is none: counters, one with a gap, a batch, the date of the row.
FORMS = ("N{:07d}", "{:010d}", "{1}", "BATCH2026", "{2:%Y%m%d}", "{2:%Y%m%d}{0:03d}",
         "{2.year}/{2.month}/{2.day}", "{3}", "{3} beside a word")


@pytest.mark.parametrize("legs,serials", [
    (_employee(3), "batch"), (_employee(3), "own"), (_employee(3), "none"), (_employee(3), "row {}"), (_employee(3), "N{}"), *((_employee(3), form) for form in FORMS), (_swept(100, 4), "batch"), (_swept(100, 4), "own"),
    (_borrower(3), "batch"), (_borrower(3), "own"), (_collects(20, 8), "batch")],
    ids=["wages", "wages_own", "wages_none", "wages_counted", "wages_counted_by_letter", *(f"wages {form}" for form in FORMS), "swept", "swept_own", "borrower", "borrower_own", "collects"])
def test_accounts_one_batch_pays_and_debits_stay_two(client, make_case, legs, serials):
    """Two accounts that only batches move (wages, deductions and interest, a daily sweep, receipts), alike for
    years to the second and to the cent, whether the sums return or differ every time: every posting counts, and
    the pair is shown as a possible repeat. Under the numbers of the batch, in one table, only the holders tell
    them from one book listed twice (ruling of 2026-12-24, 08:24): of two holders they stay two."""
    cid = make_case("copies batches")
    books = []
    for own in (ACCOUNT, THIRD):
        rows = [(leg.clock[1], leg.counter, "贷" if leg.direction > 0 else "借", leg.amount, leg.balance,
                 leg.serial if serials == "batch" else "工资" if number == 7 and "word" in serials
                 else serials.split(" ")[0].format(number + 1, 10000001 + number, leg.clock[1], 10000001 + number + (number > 40)) if "{" in serials or serials in FORMS else f"SYN-{own[-3:]}-{number:04d}")
                for number, leg in enumerate(legs)]
        books.append((own, rows))
    register(client, cid, _sheet("batches.csv", books, serial=serials != "none",
                                 holders={THIRD: "王五"} if serials == "batch" else {}))
    count = len(rows)
    canvas = _check(client, cid, 2 * count, 2 * count, _total(rows, 2))
    assert {ACCOUNT, THIRD} <= set(canvas["nodes"]) and {ACCOUNT, THIRD} <= canvas["marks"].keys()
    assert "same" not in _verdicts(cid).values()


def _moved(rows, moves):
    """``rows`` and after them ``(time, movement, counterparty)`` on the same running balance."""
    rows, balance = list(rows), rows[-1][4]
    for number, (stamp, amount, counter) in enumerate(moves):
        balance += amount
        rows.append((stamp, counter, "贷" if amount > 0 else "借", Decimal(abs(amount)), balance, f"SYN-T-{amount}-{number}"))
    return rows


@pytest.mark.parametrize("numbered", ["alike", "otherwise"])
def test_two_books_that_part_after_two_hundred_rows_stay_two(client, make_case, numbered):
    """Two accounts alike for two hundred rows and then each on its own way, on balances that never meet
    again: three rows of each are few, and no one book holds them."""
    cid = make_case(f"copies parted {numbered}")
    base = _busy(200)
    end = base[-1][0]
    mine = _moved(base, [(end + timedelta(hours=7), 50000, COUNTERS[0]), (end + timedelta(days=2), 30000, COUNTERS[1]),
                         (end + timedelta(days=3), 11, COUNTERS[2])])
    theirs = _moved(base, [(end + timedelta(hours=9), -900, COUNTERS[3]), (end + timedelta(days=1), -800, COUNTERS[4]),
                           (end + timedelta(days=3, seconds=9), -12, COUNTERS[5])])
    if numbered == "otherwise":
        theirs = [(*row[:5], f"SYN-Q-{number:04d}") for number, row in enumerate(theirs)]
    register(client, cid, _sheet("both.csv", [(ACCOUNT, mine), (THIRD, theirs)]))
    canvas = _check(client, cid, 406, 406, _total(mine + theirs))
    assert {ACCOUNT, THIRD} <= set(canvas["nodes"]) and {ACCOUNT, THIRD} <= canvas["marks"].keys()


@pytest.mark.parametrize("own,numbered,third", [(3, "alike", False), (3, "otherwise", False), (60, "alike", True)])
def test_two_books_that_part_one_after_the_other_stay_two(client, make_case, own, numbered, third):
    """Two accounts alike for two hundred rows, then one goes its own way while the other rests, and the other
    after that: over the days both cover one alone holds rows of its own. The next row of the other does not
    start from where the first ended. A third export of the rows alike says nothing of the two."""
    cid = make_case(f"copies parted later {own} {numbered}")
    base = _busy(200)
    end = base[-1][0]
    mine = _moved(base, [(end + timedelta(days=1 + number), 1000 + 7 * number, COUNTERS[number % 6]) for number in range(own)])
    theirs = _moved(base, [(end + timedelta(days=own + 5 + number), -90 - number, COUNTERS[number % 6]) for number in range(own)])
    if numbered == "otherwise":
        theirs = [(*row[:5], f"SYN-Q-{number:04d}") for number, row in enumerate(theirs)]
    books = [(ACCOUNT, mine), (THIRD, theirs), *([(OTHER_CARD, base)] if third else [])]
    register(client, cid, _sheet("both.csv", books))
    rows = [row for _, book in books for row in book]
    canvas = _check(client, cid, len(rows), len(rows), _total(rows))
    assert {number for number, _ in books} <= canvas["marks"].keys()


def _rows(legs):
    return [(leg.clock[1], leg.counter, "贷" if leg.direction > 0 else "借", leg.amount, leg.balance, leg.serial) for leg in legs]


def test_two_shops_whose_receipts_are_sent_on_at_once_stay_two(client, make_case):
    """Three platforms split every order between two shops and each receipt goes on at once to one account.
    Each shop has a hundred receipts of its own beside: every row counts and both nodes say what is alike."""
    cid = make_case("copies shops")
    mine, theirs = _rows(_shared_out(60, 100)), _rows(_shared_out(60, 100, "Y"))
    for own, rows in ((ACCOUNT, mine), (THIRD, theirs)):
        register(client, cid, _book(own + ".csv", "本方账号", own, rows, serial=False))
    canvas = _check(client, cid, len(mine + theirs), len(mine + theirs), _total(mine + theirs))
    assert {ACCOUNT, THIRD} <= canvas["marks"].keys()


@pytest.mark.parametrize("third", [False, True])
def test_two_shops_swept_with_the_hour_that_have_guests_of_their_own_stay_two(client, make_case, third):
    """The takings of an hour go on together at its end, and each shop has four guests of its own at night. A
    third number that states the common rows alone brings the two no nearer."""
    cid = make_case(f"copies hourly {third}")
    books = [(ACCOUNT, _rows(_swept_hourly(20, 4, 4))), (THIRD, _rows(_swept_hourly(20, 4, 4, "Y")))]
    if third:
        books.append((OTHER_CARD, _rows(_swept_hourly(20, 4, 0))))
    for own, rows in books:
        register(client, cid, _book(own + ".csv", "本方账号", own, rows))
    rows = [row for _, book in books for row in book]
    canvas = _check(client, cid, len(rows), len(rows), _total(rows))
    assert {own for own, _ in books} <= canvas["marks"].keys()


@pytest.mark.parametrize("numbers", [2, 3])
def test_exports_without_balances_that_start_and_end_apart_count_once(client, make_case, numbers):
    """The statements of one account drawn in stretches that overlap, none with a balance column."""
    cid = make_case(f"copies stretches {numbers}")
    rows = [(stamp, f"62170000000009{number % 9:02d}", *rest) for number, (stamp, _, *rest) in enumerate(_busy(400))]
    parts = [rows[:330], rows[70:], rows[40:360]][:numbers]
    for own, part in zip((ACCOUNT, THIRD, OTHER_CARD), parts):
        register(client, cid, _without(_book(own + ".csv", "本方账号", own, part, serial=False), "余额"))
    canvas = _check(client, cid, 400, sum(map(len, parts)), _total(rows))
    assert len({ACCOUNT, THIRD, OTHER_CARD} & set(canvas["nodes"])) == 1


def test_a_personal_account_that_pays_through_two_wallets_counts_once(client, make_case):
    """Most rows of a personal account name one of two payment companies and few others: read as one ledger."""
    cid = make_case("copies personal")
    rows = [(leg.clock[1], dict(zip(("SYN-WALLET-A", "SYN-WALLET-B"), COUNTERS)).get(leg.counter, COUNTERS[2 + int(leg.counter[-1]) % 3]
                                                                                 if "PERSON" in leg.counter else ""),
             "贷" if leg.direction > 0 else "借", leg.amount, leg.balance, leg.serial) for leg in _personal(300)]
    register(client, cid, _sheet("both.csv", [(ACCOUNT, rows), (THIRD, rows)]))
    canvas = _check(client, cid, 300, 600, _total(rows))
    assert len({ACCOUNT, THIRD} & set(canvas["nodes"])) == 1


def test_money_that_takes_days_from_one_number_to_the_other_keeps_them_two(client, make_case):
    """Two accounts alike in every other row, and two transfers between them that arrive two days later. Each
    names the other at both ends: they are two accounts, and every row but the arrivals counts."""
    cid = make_case("copies slow transfer")
    base = _busy(200)
    end = base[-1][0]
    later = [(end + timedelta(days=12 + number), (-1) ** number * (77 + number), COUNTERS[number % 6]) for number in range(20)]
    mine = _moved(base, [(end + timedelta(days=1), -7000, THIRD), (end + timedelta(days=8), 7000, THIRD), *later])
    theirs = _moved(base, [(end + timedelta(days=3), 7000, ACCOUNT), (end + timedelta(days=6), -7000, ACCOUNT), *later])
    for own, rows in ((ACCOUNT, mine), (THIRD, theirs)):
        register(client, cid, _book(own + ".csv", "本方账号", own, rows, serial=False))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    assert _verdicts(cid) == {tuple(sorted((ACCOUNT, THIRD))): "members_transact"}
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] >= 442


def test_a_short_export_does_not_join_two_books_that_part_later(client, make_case):
    """Two numbers alike for a month and different in the next, and a third that states the first month
    alone: it lies in both and says nothing of them. All three stay as written."""
    cid = make_case("copies bridge")
    first = _busy(120)
    month = first[:60]
    opening = month[-1][4]
    parted, balance = list(month), opening
    for stamp, counter, side, amount, _, serial in first[60:]:
        amount += Decimal("0.37")
        balance += amount if side == "贷" else -amount
        parted.append((stamp + timedelta(seconds=11), counter, side, amount, balance, "P" + serial))
    for own, rows in ((ACCOUNT, first), (THIRD, parted), (OTHER_CARD, month)):
        register(client, cid, _book(own + ".csv", "本方账号", own, rows))
    canvas = _check(client, cid, 300, 300, f"{sum(row[3] for row in (*first, *parted, *month)):.2f}")
    assert {ACCOUNT, THIRD, OTHER_CARD} <= set(canvas["nodes"])


def test_two_cards_of_one_account_that_follow_each_other_are_one_ledger(client, make_case):
    """A replaced card: each card's export lies whole in the account's, and their days do not meet."""
    cid = make_case("copies replaced card")
    rows = _busy(140)
    register(client, cid, _book("account.csv", "本方账号", ACCOUNT, rows))
    register(client, cid, _book("old.csv", "本方卡号", CARD, rows[:70]))
    register(client, cid, _book("new.csv", "本方卡号", OTHER_CARD, rows[70:]))
    canvas = _check(client, cid, 140, 280, _total(rows))
    assert set(canvas["nodes"]) & {ACCOUNT, CARD, OTHER_CARD} == {ACCOUNT}


@pytest.mark.parametrize("count,joined", [(60, True), (24, False)])
def test_two_numberings_of_one_book(client, make_case, count, joined):
    """Two exports whose bank numbers differ on every row. A long and varied book counts once; a shorter one
    counts as written, and the canvas lists its rows as a possible repeat instead of staying silent."""
    cid = make_case(f"copies numberings {count}")
    rows = _busy(count)
    register(client, cid, _book("one.csv", "本方账号", ACCOUNT, rows))
    register(client, cid, _book("two.csv", "本方账号", THIRD, [
        (*row[:5], f"SYN-Q-{number:03d}") for number, row in enumerate(rows)]))
    canvas = _check(client, cid, count if joined else 2 * count, 2 * count, _total(rows, 1 if joined else 2))
    if joined:
        assert len({ACCOUNT, THIRD} & set(canvas["nodes"])) == 1
        return
    assert {ACCOUNT, THIRD} <= canvas["marks"].keys()
    review = client.get("/api/graph/possible-repeats", params={
        "case_id": cid, "account": ACCOUNT, "other": THIRD}).raise_for_status().json()
    assert review["total"] == count


@pytest.mark.parametrize("without", [1, 2])
def test_a_copy_without_balances_is_not_counted_in_silence(client, make_case, without):
    """One export has no balance column, or neither has. Sixty rows alike are too few to join without it:
    both count as written, both nodes say so and the rows are listed."""
    cid = make_case(f"copies unbalanced {without}")
    rows = _busy()
    for own, bare in ((ACCOUNT, without == 2), (THIRD, True)):
        book = _book(own + ".csv", "本方账号", own, rows)
        register(client, cid, _without(book, "余额") if bare else book)
    canvas = _check(client, cid, 120, 120, _total(rows, 2))
    assert {ACCOUNT, THIRD} <= canvas["marks"].keys()
    review = client.get("/api/graph/possible-repeats", params={
        "case_id": cid, "account": ACCOUNT, "other": THIRD}).raise_for_status().json()
    assert review["total"] == 60


def test_two_exports_without_balances_that_each_lack_rows_are_shown(client, make_case):
    """Neither export writes a balance and each lacks seven rows of the other's three hundred: too much to join
    them without a balance, and far too much alike, both ways and with six others, to count twice in silence."""
    cid = make_case("copies unbalanced holes")
    rows = _busy(300)
    mine, theirs = rows[:10] + rows[17:], rows[:25] + rows[32:]
    for own, part in ((ACCOUNT, mine), (THIRD, theirs)):
        register(client, cid, _without(_book(own + ".csv", "本方账号", own, part), "余额"))
    canvas = _check(client, cid, 586, 586, _total(mine + theirs))
    assert {ACCOUNT, THIRD} <= canvas["marks"].keys()


def test_what_one_batch_pays_two_accounts_without_balances_is_no_possible_repeat(client, make_case):
    """Ten wages alike among forty rows of each account's own, no balance on either side: two accounts."""
    cid = make_case("copies unbalanced wages")
    for own, step in ((ACCOUNT, 0), (THIRD, 3)):
        rows = [(stamp if number % 5 == 0 else stamp + timedelta(minutes=step), COUNTERS[0] if number % 5 == 0 else counter,
                 "贷" if number % 5 == 0 else side, amount if number % 5 == 0 else amount + step, balance, serial)
                for number, (stamp, counter, side, amount, balance, serial) in enumerate(_busy(50))]
        register(client, cid, _without(_book(own + ".csv", "本方账号", own, rows, serial=False), "余额"))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    assert _verdicts(cid) == {} and _canvas(client, cid)["marks"] == {}


def test_two_numberings_in_two_currencies_are_one_book(client, make_case):
    """Sixty rows in each of two currencies, numbered otherwise in the second export: counted once."""
    cid = make_case("copies two currencies")
    rows = _busy()
    for own, prefix in ((ACCOUNT, "SYN-L"), (THIRD, "SYN-Q")):
        name, data = _book(own + ".csv", "本方账号", own, [(*row[:5], f"{prefix}-{n:03d}") for n, row in enumerate(rows)])
        head, *lines = data.decode().splitlines()
        register(client, cid, (name, "\n".join([head + ",交易币种", *(line + ",CNY" for line in lines), *(
            line.replace(prefix, prefix + "U") + ",USD" for line in lines)]).encode()))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["flows"] == 120
    assert sorted((total["currency"], total["amount"]) for total in stats["amount_totals"]) == [
        ("CNY", _total(rows)), ("USD", _total(rows))]


def test_two_holders_numbered_otherwise_are_no_possible_repeat(client, make_case):
    """The same rows under other numbers and another holder's name: two accounts, and nothing to ask."""
    cid = make_case("copies holders")
    rows = _busy(24)
    register(client, cid, _book("one.csv", "本方账号", ACCOUNT, rows))
    register(client, cid, _book("two.csv", "本方账号", THIRD, [
        (*row[:5], f"SYN-Q-{number:03d}") for number, row in enumerate(rows)], holder="王五"))
    canvas = _check(client, cid, 48, 48, _total(rows, 2))
    assert canvas["marks"] == {} and _verdicts(cid) == {}


def test_one_account_repeated_in_other_files_counts_once_beside_its_copies(client, make_case):
    """The account's own export registered again, whole and in part, is what the import already reads as
    duplicates. A copy under another number changes nothing of it."""
    cid = make_case("copies repeated")
    rows = _busy()
    for name, part in (("a.csv", rows), ("b.csv", rows), ("c.csv", rows[10:40])):
        register(client, cid, _book(name, "本方账号", ACCOUNT, part))
    before = _canvas(client, cid)
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 60
    register(client, cid, _book("d.csv", "本方账号", THIRD, rows))
    register(client, cid, _book("e.csv", "本方账号", THIRD, rows[5:50]))
    assert account_identity.wait_idle(60)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["flows"] == 60 and stats["amount_totals"] == [{"currency": "CNY", "amount": _total(rows)}]
    after = _canvas(client, cid)
    [kept] = {ACCOUNT, THIRD} & set(after["nodes"])
    assert sorted(after["edges"]) == sorted(tuple(kept if part == ACCOUNT else part for part in edge)
                                            for edge in before["edges"])


def test_the_counts_for_a_real_case_name_no_number_and_agree_with_the_records(client, make_case):
    """What a check of a real case may carry out of it: counts alone, the postings counted once compared
    with a second count from the records."""
    import json
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from ledger_identity_counts import report
    cid = make_case("copies report")
    rows = _busy(120)
    register(client, cid, _sheet("both.csv", [(ACCOUNT, rows), (THIRD, rows)]))
    register(client, cid, _book("short.csv", "本方账号", OTHER_CARD, rows[:12]))
    found = report(cid)
    assert (found["records"], found["counted"], found["counted_without_identities"]) == (252, 132, 252)
    [ledger] = found["classes"]
    assert ledger == {"members": 2, "rows": [120, 120], "alone": [0, 0], "records": 240, "expected": 120, "counted": 120,
                      "money_agrees": True}
    assert found["pairs_by_verdict"] == {"copy_short_rows": 2, "same": 1}
    assert [pair["one_table"] for pair in found["pairs"] if pair["verdict"] == "same"] == [True]
    text = json.dumps(found, ensure_ascii=False)
    assert not any(secret in text for secret in (ACCOUNT, THIRD, OTHER_CARD, *COUNTERS, "both.csv", "张三", "李四", "SYN"))
