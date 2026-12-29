"""Rows that only a column of unknown meaning, or an order's or a voucher's number, may tell apart (rulings of 2026-12-29). Synthetic."""
from datetime import datetime, timedelta
import io
import time
import zipfile

import pytest

from app import account_identity
from test_one_book_two_files import ACCOUNT
from test_posting_prints import asked, counted


def file(name, rows, heading, stands=False):
    """``rows``: (minute, 进 or 出, the cell under the heading); 20.00 each."""
    held, lines = 1000, [["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", heading, *(["余额"] * stands)]]
    for minute, way, cell in rows:
        held += 20 if way == "进" else -20
        lines.append([f"{datetime(2026, 5, 1, 9, 0, 5) + timedelta(minutes=minute):%Y-%m-%d %H:%M:%S}", ACCOUNT, "6200880000000000011", way, "20.00", cell,
                      *([f"{held}.00"] * stands)])
    return name, ("\n".join(map(",".join, lines)) + "\n").encode()


def upload(client, case, file):
    base = f"/api/v1/cases/{case}/imports"
    view = client.post(base + "/preview", files={"file": file}).raise_for_status().json()
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    client.post(f"{base}/{view['import_id']}/commit", json=body).raise_for_status()
    limit = time.monotonic() + 180
    while (job := client.get(f"{base}/{view['import_id']}").json())["stage"] not in {"done", "error"} and time.monotonic() < limit:
        time.sleep(.01)
    assert job["stage"] == "done", job


def found(client, case, *files):
    for one in files:
        upload(client, case, one)
    assert account_identity.wait_idle(60)
    return counted(client, case)[0], asked(client, case)


@pytest.mark.parametrize("heading", ["订单号", "凭证号", "凭证编号", "交易流水号"])
@pytest.mark.parametrize("stands", [False, True])
def test_two_rows_under_one_number_of_an_order_or_a_voucher(client, make_case, heading, stands):
    """An order is paid in equal parts, a batch bears one voucher: only the bank's own number proves one payment, or the balance."""
    rows = [(0, "进", "SYN88810001"), (10, "出", "SYN88810002"), (10, "出", "SYN88810002"), (30, "进", "SYN88810004")]
    expected = (4, 0) if stands else (3, 0) if heading == "交易流水号" else (4, 1)
    assert found(client, make_case("SYN shared number"), file("one.csv", rows, heading, stands)) == expected


def test_a_row_printed_twice_under_one_voucher_counts_once_where_the_balance_says_so(client, make_case):
    name, raw = file("one.csv", [(0, "进", "SYN1"), (10, "出", "SYN2"), (20, "进", "SYN3")], "凭证号", True)
    lines = raw.decode().splitlines()
    assert found(client, make_case("SYN printed twice"), (name, "\n".join([*lines[:3], lines[2], lines[3]]).encode()))[0] == 3


FIRST = [(0, "进", "A1"), (10, "出", "A2"), (20, "进", "A3"), (30, "出", "A4")]


@pytest.mark.parametrize("second, expected", [
    # The same for the common rows, another for the last one: two payments as far as anyone can tell.
    ([(0, "进", "A1"), (10, "出", "A2"), (20, "进", "A3"), (30, "出", "B4"), (40, "进", "A5")], (6, 1)),
    # Every common row differs: a counter of the export.
    ([(0, "进", "B1"), (10, "出", "B2"), (20, "进", "B3"), (30, "出", "B4"), (40, "进", "B5")], (5, 0)),
    ([(0, "进", "A1"), (10, "出", "A2"), (20, "进", "A3"), (30, "出", "A4"), (40, "进", "A5")], (5, 0)),
    ([(30, "出", "B4"), (40, "进", "B5")], (5, 0)),  # No other common row tells what the column does.
    ([(0, "进", "A1"), (10, "出", "A2"), (20, "进", "A3"), (30, "出", ""), (40, "进", "A5")], (5, 0)),
    ([(20, "进", "A3"), (30, "出", "B4"), (40, "进", "A5")], (6, 1)),  # One other common row, and it agrees.
    ([(0, "进", "A1"), (10, "出", "A2"), (20, "进", "B3"), (30, "出", "B4"), (40, "进", "A5")], (7, 2)),
    # Most common rows differ and one agrees: nothing is proved either way, all three count and ask.
    ([(0, "进", "A1"), (10, "出", "B2"), (20, "进", "B3"), (30, "出", "B4"), (40, "进", "A5")], (8, 3))],
    ids=["one differs", "all differ", "all alike", "one common row", "a blank", "one other row agrees", "two differ", "most differ"])
@pytest.mark.parametrize("together", [False, True], ids=["two uploads", "one archive"])
@pytest.mark.parametrize("turned", [False, True], ids=["as listed", "the other way round"])
def test_an_unknown_column_that_differs_between_two_files(client, make_case, second, expected, turned, together):
    files = [file("one.csv", FIRST, "工单"), file("two.csv", second, "工单")][::-1 if turned else 1]
    if together:
        held = io.BytesIO()
        with zipfile.ZipFile(held, "w") as archive:
            for name, raw in files:
                archive.writestr(name, raw)
        files = [("both.zip", held.getvalue())]
    assert found(client, make_case("SYN unknown column"), *files) == expected


def test_two_balances_decide_before_an_unknown_column(client, make_case):
    second = [(0, "进", "A1"), (10, "出", "A2"), (20, "进", "A3"), (30, "出", "B4")]
    assert found(client, make_case("SYN balances"), file("one.csv", FIRST, "工单", True), file("two.csv", second, "工单", True)) == (4, 0)


@pytest.mark.parametrize("rows, gap, expected", [
    # The balance of the last row falls by 40 or by 20: another payment may stand beside it either way.
    (4, True, (5, 1)), (4, False, (5, 1)),
    # A row before and one after: the balances leave out a payment, or none.
    (5, True, (6, 1)), (5, False, (5, 0))], ids=["last, a gap", "last", "between, a gap", "between, closed"])
@pytest.mark.parametrize("together", [False, True], ids=["two uploads", "one archive"])
@pytest.mark.parametrize("turned", [False, True], ids=["as listed", "the other way round"])
def test_a_balance_in_one_file_alone_settles_it_only_where_it_closes_on_both_sides(client, make_case, rows, gap, expected, turned, together):
    first = [*FIRST, (40, "进", "A5")][:rows]
    name, raw = file("two.csv", [(minute, way, "B4" if minute == 30 else cell) for minute, way, cell in first], "工单", True)
    if gap:
        lines = raw.decode().splitlines()
        lines[4:] = [f"{line.rpartition(',')[0]},{float(line.rpartition(',')[2]) - 20:.2f}" for line in lines[4:]]
        raw = ("\n".join(lines) + "\n").encode()
    files = [file("one.csv", first, "工单"), (name, raw)][::-1 if turned else 1]
    if together:
        held = io.BytesIO()
        with zipfile.ZipFile(held, "w") as archive:
            for title, content in files:
                archive.writestr(title, content)
        files = [("both.zip", held.getvalue())]
    assert found(client, make_case("SYN one balance"), *files) == expected


def test_the_banks_number_decides_before_an_unknown_column(client, make_case):
    files = []
    for name, cells in (("one.csv", "A1 A2 A3"), ("two.csv", "A1 A2 B3")):
        title, raw = file(name, [(n * 10, "进", cell) for n, cell in enumerate(cells.split())], "工单")
        lines = raw.decode().splitlines()
        files.append((title, "\n".join([lines[0] + ",交易流水号", *(f"{line},SYN8881000{n}" for n, line in enumerate(lines[1:]))]).encode()))
    assert found(client, make_case("SYN bank's number"), *files) == (3, 0)


def listed(name, minutes, numbers, total=False):
    """Payments of 20.00 at these minutes, each with the number the export or the bank gave it."""
    title, raw = file(name, [(minute, "进", str(number)) for minute, number in zip(minutes, numbers)], "工单")
    return title, raw + ("合计,,,,100.00,\n".encode() if total else b"")


@pytest.mark.parametrize("numbers, more, expected", [
    # One line more in the middle: the numbers of the lines below it move by one. They count the lines, nothing else.
    ([1, 2, 3, 4, 5], [1, 2, 3, 4, 5, 6], (6, 0)),
    ([101, 102, 103, 104, 105], [101, 102, 103, 104, 105, 106], (6, 0)),
    # A gap, a repeat or a letter somewhere: the column may number the payments.
    ([1, 2, 3, 4, 6], [1, 2, 3, 4, 5, 6], (8, 2)),
    ([1, 2, 3, 4, 4], [1, 2, 3, 4, 5, 6], (9, 3)),
    ([1, 1, 1, 1, 1], [1, 1, 1, 1, 2, 1], (7, 1))],
    ids=["counter", "counter from 101", "jumps", "stands still", "ones"])
def test_a_column_that_numbers_the_lines_says_nothing(client, make_case, numbers, more, expected):
    # The second file prints one payment more, between the second and the third of the first.
    first, second = listed("one.csv", [0, 10, 20, 30, 40], numbers, True), listed("two.csv", [0, 10, 15, 20, 30, 40], more, True)
    assert found(client, make_case("SYN counter"), first, second) == expected


def test_numbers_that_rise_by_one_and_fit_together_may_be_the_banks_own(client, make_case):
    """One second holds both files' rows: 1001 and 1003 are two payments if the column is the bank's number."""
    first, second = listed("one.csv", [10, 20], [1001, 1002]), listed("two.csv", [20, 10], [1002, 1003])
    assert found(client, make_case("SYN fits together"), first, second) == (3, 1)
