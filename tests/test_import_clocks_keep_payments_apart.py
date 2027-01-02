"""Two rows of one day that write two clocks are two payments, whether or not the time uses the clock (2026-12-29).

Read by hand, synthetic rows only, through preview, commit, totals and the questions of the case."""
from decimal import Decimal

import pytest

from app import account_identity, db
from app.same_side_pairs import undecided_count
from test_cross_source_support import register

OWN = "6200990000000000001"
PARTIES = [f"600099000000000000{n}" for n in range(1, 8)]


def booked(client, make_case, *files):
    """(payments, their sum, open questions) after importing the files one after another."""
    case = make_case()
    for name, lines in files:
        register(client, case, (name, ("\n".join(lines) + "\n").encode()))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    rows = db.q("select amount,trade_time from flows where case_id=?", [case])
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == len(rows)
    return len(rows), str(sum(Decimal(str(row["amount"])) for row in rows)), undecided_count(case), sorted(str(row["trade_time"]) for row in rows)


def batch(clocks, *, one_cell=False, day="2024-03-05"):
    heads = "账号,交易时间,交易金额,借贷标志,对方账号,摘要" if one_cell else "账号,交易日期,交易时间,交易金额,借贷标志,对方账号,摘要"
    return [heads, *(f"{OWN},{day}{' ' if one_cell else ','}{clock},{n}000.00,借,{party},工资" for n, (clock, party) in enumerate(zip(clocks, PARTIES), 1))]


@pytest.mark.parametrize("one_cell", [False, True])
@pytest.mark.parametrize("first, second", [(["093005"] * 5, ["143005"] * 5), (["093005", "093006", "093007"], ["143005", "143006", "143007"])])
def test_two_batches_of_one_day_keep_their_clocks(client, make_case, one_cell, first, second):
    count, total, _asked, times = booked(client, make_case, ("a.csv", batch(first, one_cell=one_cell)), ("b.csv", batch(second, one_cell=one_cell)))
    clocks = sorted(f"2024-03-05 {c[:2]}:{c[2:4]}:{c[4:]}" for c in first + second)
    assert (count, total, times) == (2 * len(first), f"{len(first) * (len(first) + 1) * 1000}.00", clocks)


def test_one_damaged_clock_leaves_the_others_theirs(client, make_case):
    good = ["093005", "101112", "112233", "134455", "150102"]
    later = ["163005", "171112", "182233", "194455", "200102"]
    count, *_rest, times = booked(client, make_case, ("a.csv", batch([*good, "093060"])), ("b.csv", batch([*later, "093061"])))
    assert count == 12 and sum(time.endswith("00:00:00") for time in times) == 2


def test_an_overlapping_statement_meets_itself(client, make_case):
    rows = batch(["093005"] * 5)
    longer = [*rows, f"{OWN},2024-03-07,101500,11.00,借,{PARTIES[5]},其他", f"{OWN},2024-03-08,111501,12.00,借,{PARTIES[6]},其他"]
    assert booked(client, make_case, ("a.csv", rows), ("b.csv", longer))[:3] == (7, "15023.00", 0)


def beside(clocks, heads="账号,记账日期,交易时间,交易金额,借贷标志,对方账号"):
    return [heads, *(f"{OWN},2024-03-05,{clock},{amount},借,{party}" for clock, amount, party in zip(clocks, ("1000.00", "20.00"), PARTIES))]


@pytest.mark.parametrize("heads", ["账号,记账日期,交易时间,交易金额,借贷标志,对方账号", "账号,入账日期,交易时间,交易金额,借贷标志,对方账号"])
def test_a_clock_beside_a_posting_day_keeps_payments_apart(client, make_case, heads):
    morning, noon = beside(("09:30:05", "09:30:09"), heads), beside(("14:30:05", "14:30:09"), heads)
    assert booked(client, make_case, ("a.csv", morning), ("b.csv", noon))[:2] == (4, "2040.00")
    # The same rows in a longer file stay one payment each.
    longer = [*morning, f"{OWN},2024-03-06,10:00:01,7.00,借,{PARTIES[2]}"]
    assert booked(client, lambda: make_case("Synthetic overlap"), ("a.csv", morning), ("b.csv", longer))[:3] == (3, "1027.00", 0)
    # A table that writes no clock says nothing of it.
    bare = [heads.replace("交易时间,", ""), *(",".join(part for n, part in enumerate(line.split(",")) if n != 2) for line in morning[1:]), f"{OWN},2024-03-06,7.00,借,{PARTIES[2]}"]
    assert booked(client, lambda: make_case("Synthetic bare"), ("a.csv", morning), ("b.csv", bare))[0] == 3


def test_figures_that_are_no_clock_still_keep_payments_apart(client, make_case):
    def file(first):
        return ["账号,交易日期,交易时间,交易金额,借贷标志,对方账号", *(f"{OWN},2024-03-{day:02d},{first + n},{day}00.00,借,{PARTIES[n]}" for n, day in enumerate((5, 6, 7, 8)))]
    count, _total, asked, times = booked(client, make_case, ("a.csv", file(100001)), ("b.csv", file(100051)))
    assert count == 8 and asked == 4 and all(time.endswith("00:00:00") for time in times)
    assert booked(client, lambda: make_case("Synthetic same"), ("a.csv", file(100001)), ("b.csv", [*file(100001), f"{OWN},2024-03-09,100005,900.00,借,{PARTIES[5]}"]))[0] == 5


SALARY = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额"


@pytest.mark.parametrize("morning, evening", [
    (["09:15:07"] * 5, ["15:40:12"] * 5), (["091507"] * 5, ["154012"] * 5), (["09:15:07", "09:15:08", "09:15:09"], ["15:40:12", "15:40:13", "15:40:14"]),
    (["091507", "091514", "091526"], ["154012", "154019", "154031"])])
@pytest.mark.parametrize("swap", [False, True])
def test_one_salary_list_paid_twice_on_a_posting_day_counts_twice(client, make_case, morning, evening, swap):
    def file(clocks):
        return [SALARY + ",记账日期", *(f"{clock},{OWN},虚构甲,{party},虚构职员{n},借,3500.00,2026-03-02" for n, (clock, party) in enumerate(zip(clocks, PARTIES)))]
    files = [("a.csv", file(morning)), ("b.csv", file(evening))]
    count, total, _asked, _times = booked(client, make_case, *(reversed(files) if swap else files))
    assert (count, total) == (2 * len(morning), f"{2 * len(morning) * 3500}.00")


def test_two_impossible_clocks_written_differently_count_both_and_are_asked(client, make_case):
    def file(hour, odd):
        return [SALARY, *(f"2026-03-02 {clock},{OWN},虚构甲,{party},虚构职员{n},贷,3500.00" for n, (clock, party) in enumerate(
            zip((f"{hour}:15:07", f"{hour}:15:14", odd, f"{hour}:15:40"), PARTIES)))]
    count, total, asked, _times = booked(client, make_case, ("a.csv", file("09", "25:61:00")), ("b.csv", file("15", "26:61:00")))
    assert (count, total) == (8, "28000.00") and asked >= 1


def zipped(lines):
    import io
    import zipfile

    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as bundle:
        bundle.writestr("a.csv", "\n".join(lines) + "\n")
    return raw.getvalue()


@pytest.mark.parametrize("rows, want", [((1, 2), 2), ((2, 1), 2), ((6, 12), 12), ((6, 18), 18)])
def test_a_registered_payment_is_taken_once_per_file_of_an_archive(client, make_case, rows, want):
    """The first file writes the day alone; the second writes the same payment two or three times, at other clocks."""
    from test_cross_source_support import register as add

    kinds = min(rows)
    day = ["账号,记账日期,交易金额,借贷标志,对方账号", *(f"{OWN},2024-03-05,{10 + n % kinds}.00,借,{PARTIES[0]}" for n in range(rows[0]))]
    clocks = ["账号,记账日期,交易时间,交易金额,借贷标志,对方账号",
              *(f"{OWN},2024-03-05,{9 + n // kinds:02d}:3{n % kinds}:05,{10 + n % kinds}.00,借,{PARTIES[0]}" for n in range(rows[1]))]
    case = make_case()
    add(client, case, ("1.zip", zipped(day)))
    add(client, case, ("2.zip", zipped(clocks)))
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == want


@pytest.mark.parametrize("again", ["93005", "093005", "9:30:05", "09:30:05.123"])
def test_a_clock_is_compared_as_it_reads(client, make_case, again):
    assert booked(client, make_case, ("a.csv", beside(("09:30:05",))), ("b.csv", beside((again,))))[:3] == (1, "1000.00", 0)


@pytest.mark.parametrize("order", [1, -1])
def test_midnight_beside_another_clock_counts_both_and_asks(client, make_case, order):
    files = [("a.csv", beside(("00:00:00",))), ("b.csv", beside(("14:30:05",)))][::order]
    count, total, asked, _times = booked(client, make_case, *files)
    assert (count, total) == (2, "2000.00") and asked
    assert booked(client, lambda: make_case("Synthetic midnight"), ("a.csv", beside(("00:00:00",))), ("b.csv", [*beside(("00:00:00",)), f"{OWN},2024-03-06,10:00:01,7.00,借,{PARTIES[2]}"]))[0] == 2


@pytest.mark.parametrize("heads, first, second", [
    ("账号,记账日期,记账时间,交易金额,借贷标志,对方账号", "45356.395891", "45356.604225"),  # A workbook's day numbers, 09:30:05 and 14:30:05.
    ("账号,交易日期,记账时间,交易金额,借贷标志,对方账号", "09:30:05", "14:30:05")])
def test_two_posting_clocks_count_both_and_ask_however_they_are_written(client, make_case, heads, first, second):
    line = lambda clock, amount, party: f"{OWN},2024-03-05,{clock},{amount},借,{party}"
    files = [(name, [heads, line(clock, "1000.00", PARTIES[0]), line(clock, amount, PARTIES[at])])
             for name, clock, amount, at in (("a.csv", first, "7.00", 1), ("b.csv", second, "8.00", 2))]
    count, total, asked, _times = booked(client, make_case, *files)
    assert (count, total) == (4, "2015.00") and asked == 1


@pytest.mark.parametrize("extra", range(4))
def test_a_payment_printed_again_after_a_withdrawal_takes_the_one_with_its_own_clock(client, make_case, extra):
    """Two rows without a clock, then one file per clock, the first of them withdrawn, then both clocks in one file: two
    payments, whatever else the files write (the order among registered payments follows it)."""
    heads = "账号,记账日期,交易时间,交易金额,借贷标志,对方账号"
    line = lambda clock: f"{OWN},2024-03-05,{clock},1000.00,借,{PARTIES[0]}"
    case, sources = make_case(), []
    for name, clocks in (("day.csv", ("", "")), ("a.csv", ("09:30:05",)), ("b.csv", ("14:30:05",)), ("both.csv", ("14:30:05", "09:30:05"))):
        if name == "both.csv":
            batch_id = db.q("select batch_id from import_source_operations where case_id=? and source_id=? and active", [case, sources[1]])[0]["batch_id"]
            client.delete(f"/api/v1/cases/{case}/sources/{sources[1]}/operation", params={"expected_batch_id": batch_id}).raise_for_status()
        lines = [heads, *map(line, clocks), f"{OWN},2024-03-06,10:00:0{extra},{extra + 1}.00,借,{PARTIES[len(sources) + 1]}"]
        register(client, case, (name, ("\n".join(lines) + "\n").encode()))
        sources.append(db.q("select source_id from import_sources where case_id=? and filename=?", [case, name])[0]["source_id"])
    assert db.q("select count(*) n from flows where case_id=? and amount=1000", [case])[0]["n"] == 2


def test_posting_serials_keep_the_ambiguous_fraction_without_inventing_transaction_time():
    from app import table_import
    from app.services import import_posting_overlap

    for written in ("45356.395891", "45356.604225"):
        raw = ("账号,记账日期,记账时间,交易金额,借贷标志,对方账号\n"
               f"{OWN},2024-03-05,{written},1000.00,借,{PARTIES[0]}\n").encode()
        for version, expected in ((37, "04:53:56"), (True, "时刻 " + written)):
            parsed = table_import.parse(raw, suffix=".csv", _structure_reading=version, _amount_sign=True)
            [row] = parsed["rows"]
            assert row["amount"] == Decimal("1000.00") and str(row["trade_time"]) == "2024-03-05 00:00:00"
            assert import_posting_overlap._written_clock(parsed["records"][0]["details"]) == expected
