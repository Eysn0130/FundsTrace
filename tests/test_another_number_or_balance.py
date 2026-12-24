"""Two rows that write another transaction number, or another balance, are two payments.

User ruling of 2026-12-24: a table's money must be complete, and a blank cell
is no record. A row repeats a registered one only where own account, time,
amount, direction, balance, counterparty and transaction number all agree.
Tables with two description columns read their text in more than one way, and
the row used to be held beside the registered one whatever else it wrote.

The amounts are counted by hand: two payments of 100.00 and 20.00 in each file.
"""
import io
import zipfile

import pytest

from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_table_structure_reading import workbook_bytes

HEAD = ["交易流水号", "交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易后余额", "币种", "摘要", "交易说明"]
ROWS = [["SYN-T1", "2025-01-03 10:00:00", "SYN-OWN", "SYN-PEER-1", "收", "100.00", "1100.00", "CNY", "货款", "合成说明甲"],
        ["SYN-T2", "2025-01-03 11:00:00", "SYN-OWN", "SYN-PEER-2", "付", "20.00", "1080.00", "CNY", "货款", "合成说明乙"]]


def changed(**cells):
    """Both rows with the named columns written otherwise; each value has {n} for the row number."""
    rows = []
    for n, row in enumerate(ROWS, 1):
        rows.append([cells[name].format(n=n) if name in cells else value for name, value in zip(HEAD, row)])
    return rows


def pack(carrier, rows):
    if carrier == "xlsx":
        return "synthetic.xlsx", workbook_bytes([("Synthetic", [HEAD, *rows])])
    text = ("\n".join(",".join(row) for row in (HEAD, *rows)) + "\n").encode()
    if carrier == "csv":
        return "synthetic.csv", text
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("synthetic.csv", text)
    return "synthetic.zip", packed.getvalue()


def counted(client, make_case, carrier, first, second):
    case = make_case()
    for rows in (first, second):
        name, data = pack(carrier, rows)
        job = complete(client, case, preview(client, case, data, name))
        assert job["stage"] == "done", job
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    return stats["flows"], [(total["currency"], total["amount"]) for total in stats["amount_totals"]]


BOTH = (4, [("CNY", "240.00")])
ONCE = (2, [("CNY", "120.00")])


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
@pytest.mark.parametrize("cells", [
    {"交易后余额": "700{n}.05"},
    {"交易流水号": "", "交易后余额": "700{n}.05"},
    {"交易流水号": "-", "交易后余额": "700{n}.05"},
    {"交易流水号": "SYN-U{n}"},
    {"交易流水号": "SYN-U{n}", "交易后余额": ""},
    {"交易流水号": "SYN-U{n}", "交易后余额": "700{n}.05", "交易说明": "换了一句"},
], ids=["balance", "blank number and balance", "dash and balance", "number", "number and blank balance", "all"])
@pytest.mark.parametrize("later", [False, True])
def test_another_number_or_balance_is_another_payment(client, make_case, carrier, cells, later):
    files = (ROWS, changed(**cells))
    assert counted(client, make_case, carrier, *(files[::-1] if later else files)) == BOTH


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
@pytest.mark.parametrize("cells", [{}, {"交易说明": "换了一句"}, {"交易后余额": ""}],
                         ids=["the same", "another text", "a blank balance"])
def test_the_same_payment_is_still_counted_once(client, make_case, carrier, cells):
    assert counted(client, make_case, carrier, ROWS, changed(**cells)) == ONCE


def test_one_balance_written_two_ways_is_one_value(client, make_case):
    shorter = [[*row[:6], row[6].removesuffix(".00"), *row[7:]] for row in ROWS]
    assert counted(client, make_case, "csv", ROWS, shorter) == ONCE
