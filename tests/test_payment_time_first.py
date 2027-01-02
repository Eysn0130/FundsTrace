"""The time of a payment is read beside its posting day whatever its heading, and a line that says nothing is no payment. Synthetic files only."""
import io

import pytest

from app import table_import



def times(heading, cells, others=("记账日期", "2024-01-15")):
    raw = f"账号,{heading},交易金额,借贷标志,对方账号,{others[0]}\n" + "".join(
        f"6200990000000000001,{cell},{n}0.50,借,6000990000000000011,{others[1]}\n" for n, cell in enumerate(cells, 1))
    plan = table_import.parse(io.BytesIO(raw.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    return [str(row["trade_time"]) for row in plan["rows"]]


@pytest.mark.parametrize("heading", ("交易时间戳", "本次交易时间", "交易时间/APSTRTM"))
def test_the_time_of_the_payment_goes_before_its_posting_day(heading):
    assert times(heading, ["2024-01-14 09:30:05", "", "2024-01-13"]) == ["2024-01-14 09:30:05", "2024-01-13 00:00:00"]  # A blank time waits (P1).


def test_a_second_time_of_the_payment_and_a_vague_day_choose_nothing_new():
    assert times("转出日期", ["2024-01-14"]) == ["2024-01-15 00:00:00"]
    assert times("交易时间戳", ["2024-01-14 09:30:05"], ("交易时间", "2024-01-13 08:00:00")) == ["2024-01-13 08:00:00"]


@pytest.mark.parametrize("heading", ("交易时间戳", "本次交易时间"))
@pytest.mark.parametrize("day", ("记账日期", "交易日期"))
@pytest.mark.parametrize("number", ("1705196405", "1705196405000"))
def test_seconds_since_1970_beside_a_written_day_leave_the_day(heading, day, number):
    assert times(heading, [number, number], (day, "2024-01-15")) == ["2024-01-15 00:00:00"] * 2


@pytest.mark.parametrize("heading", ("交易时间戳", "本次交易时间", "交易时间"))
def test_the_time_is_kept_beside_the_day_of_the_transaction(heading):
    assert times(heading, ["2024-01-14 09:30:05", "2024-01-14 10:31:06"], ("交易日期", "2024-01-14")) == ["2024-01-14 09:30:05", "2024-01-14 10:31:06"]


@pytest.mark.parametrize("written,utc", (
    ("2025-03-01 10:00:20 +08:00", "02:00:20"), ("2025-03-01 10:00:20 +0800", "02:00:20"), ("2025-03-01 10:00:20+08", "02:00:20"),
    ("2025/3/1 9:00:20 +08:00", "01:00:20"), ("2025/03/01 09:00:20+08:00", "01:00:20"), ("2025-03-01T10:00:20 Z", "10:00:20"), ("2025-03-01 10:00 +08", "02:00:00")))
def test_a_time_with_its_offset_is_read_however_it_is_spelled(written, utc):
    raw = f"账号,交易时间,交易金额,借贷标志,对方账号\n6200990000000000001,{written},10.50,借,6000990000000000011\n"
    [row] = table_import.parse(io.BytesIO(raw.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)["rows"]
    assert str(row["trade_time_utc"]) == "2025-03-01 " + utc and row["trade_time_original"] == written


@pytest.mark.parametrize("title,asks", (("Account No: USD1234567", True), ("子账户：USD001", True), ("账号 USD1234567", True), ("客户号：KHR20001", False)))
def test_letters_behind_the_label_of_an_account_stay(title, asks):
    raw = title + ",,,,,\n账号,交易时间,交易金额,借贷标志,对方账号,币种\n" + "".join(
        f"6200990000000000001,2024-01-0{n} 10:00:0{n},{n}0.50,借,6000990000000000011,\n" for n in (1, 2, 3))
    plan = table_import.parse(io.BytesIO(raw.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    assert ("invalid_currency" in plan["stats"]["reason_counts"]) is asks


LEDGER = "账号,交易时间,交易金额,借贷标志,对方账号,备注\n6200990000000000001,2024-01-01 01:30:05,10.50,借,6000990000000000011,\n"


def held(line, ledger=LEDGER):
    counts = table_import.parse(io.BytesIO((ledger + line + "\n").encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)["stats"]["reason_counts"]
    return sum(n for reason, n in counts.items() if reason not in ("transaction_valid", "footer_note"))


@pytest.mark.parametrize("line", ("-,-,-,-,-,-", "------,------,------,------,------,------", "=====,=====,=====,=====,=====,=====", "无,无,无,无,无,无",
                                  "/,/,/,/,/,/", "没有查询到数据,,,,,", "查询无结果,,,,,", "6200990000000000001,,,,,无交易记录", "No data found,,,,,"))
def test_a_line_that_says_nothing_is_no_payment(line):
    assert held(line) == held(line, LEDGER.split("\n")[0] + "\n") == 0


@pytest.mark.parametrize("line", ("6200990000000000001,-,-,-,-,-", "***,***,***,***,***,***", "-,-,10.50,-,-,-", "-,2024-01-02,-,-,-,-",
                                  "-,-,-,借,-,-", "6200990000000000001,2024-01-02,,,,无交易记录", "-,-,-,-,-,转账"))
def test_a_line_that_says_anything_still_waits(line):
    assert held(line) == 1
