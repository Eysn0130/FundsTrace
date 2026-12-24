"""The import receipt's money in, out and undirected, per currency. Synthetic rows."""
import io
import zipfile
from decimal import Decimal

import pytest

from app import feedback_import, table_import
from app.direction_totals import DirectionTotals
from test_automatic_table_import import preview
from test_folder_evidence import complete

HEAD = "交易时间,本方账号,对方账号,收支标志,交易金额,币种,摘要"


def _totals(client, case, text, name="合成.csv"):
    view = preview(client, case, text if isinstance(text, bytes) else text.encode(), filename=name)
    summary = complete(client, case, view, ready=True)["result"]["table_summary"]
    # What the preview says of the file, its receipt says too.
    assert summary.get("currency_direction_totals") == view["table_summary"].get("currency_direction_totals")
    for currency, sides in (summary.get("currency_direction_totals") or {}).items():
        assert sum(Decimal(value) for value in sides.values() if value is not None) == Decimal(summary["currency_totals"][currency])
    return summary


def _row(day, side, amount, currency="CNY", other="SYN-B2"):
    return f"2026-01-{day:02d} 09:00:00,SYN-A1,{other},{side},{amount},{currency},合成"


def test_each_currency_states_what_came_in_and_what_went_out(client, make_case):
    rows = [_row(1, "收入", "100.10"), _row(2, "支出", "30.05"), _row(3, "收入", "0.01"), _row(4, "支出", "7.00", "USD"),
            # Not counted, so in no sum: no movement, and a direction nobody can read.
            _row(5, "收入", "0.00"), _row(6, "待定", "5.00")]
    summary = _totals(client, make_case("合成分向"), "\n".join([HEAD, *rows]))
    assert summary["accepted"] == 4
    assert summary["currency_direction_totals"] == {"CNY": {"in": "100.11", "out": "30.05"}, "USD": {"in": "0.00", "out": "7.00"}}


def test_rows_already_in_the_case_stay_in_the_sums_of_the_file(client, make_case):
    case = make_case("合成重复")
    text = "\n".join([HEAD, _row(1, "收入", "100.10"), _row(2, "支出", "30.05")])
    first = _totals(client, case, text)
    again = _totals(client, case, text + "\n", name="再导一次.csv")
    assert again["accepted"] == 2 and again["currency_direction_totals"] == first["currency_direction_totals"]


def test_an_own_account_written_at_both_ends_keeps_the_side_the_row_states(client, make_case):
    own = "syn@example.com"
    rows = [f"2026-01-0{day} 09:00:00,{own},{own},{side},{amount},CNY,合成" for day, side, amount in
            ((1, "收入", "10.00"), (2, "支出", "3.00"), (3, "收入", "0.50"))]
    text = "\n".join([HEAD, *rows])
    expected = {"CNY": {"in": "10.50", "out": "3.00"}}
    assert _totals(client, make_case("合成本方自对手"), text)["currency_direction_totals"] == expected
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("前.csv", "\n".join([HEAD, _row(1, "支出", "1.00")]))
        bundle.writestr("后.csv", text)
    assert _totals(client, make_case("合成自对手压缩包"), buffer.getvalue(), name="合成.zip")["currency_direction_totals"] == {
        "CNY": {"in": "10.50", "out": "4.00"}}


@pytest.mark.parametrize("reading", [False, 7])
def test_an_earlier_reading_keeps_the_side_too(reading):
    rows = ["2026-01-01 09:00:00,6222000000000001,6222000000000001,收入,10.00,CNY,合成",
            "2026-01-02 09:00:00,6222000000000001,6222000000000002,支出,3.00,CNY,合成"]
    plan = table_import.parse("\n".join([HEAD, *rows]).encode(), suffix=".csv", _structure_reading=reading)
    assert plan["stats"]["currency_direction_totals"] == {"CNY": {"in": "10.00", "out": "3.00"}}


def test_a_table_of_payers_and_payees_has_no_side(client, make_case):
    text = ("交易时间,付款方账号,收款方账号,交易金额,币种\n2026-01-01 09:00:00,SYN-A1,SYN-B2,10.00,CNY\n"
            "2026-01-02 09:00:00,SYN-B2,SYN-A1,2.50,CNY\n")
    summary = _totals(client, make_case("合成两端"), text)
    assert summary["accepted"] == 2
    assert summary["currency_direction_totals"] == {"CNY": {"in": None, "out": None, "undirected": "12.50"}}


def test_an_archive_adds_up_its_members(client, make_case):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("甲.csv", "\n".join([HEAD, _row(1, "收入", "1.10"), _row(2, "支出", "2.00")]))
        bundle.writestr("乙.csv", "\n".join([HEAD, _row(3, "收入", "3.00", other="SYN-C3")]))
        bundle.writestr("丙.csv", "交易时间,付款方账号,收款方账号,交易金额,币种\n2026-01-01 09:00:00,SYN-A1,SYN-B2,10.00,CNY\n")
    summary = _totals(client, make_case("合成压缩包"), buffer.getvalue(), name="合成.zip")
    assert summary["currency_direction_totals"] == {"CNY": {"in": "4.10", "out": "2.00", "undirected": "10.00"}}


def test_a_file_with_nothing_counted_states_no_sums(client, make_case):
    assert "currency_direction_totals" not in _totals(client, make_case("合成无计入"), "\n".join([HEAD, _row(1, "收入", "0.00")]))


def test_the_sums_are_exact_beyond_the_default_precision():
    totals = DirectionTotals()
    for amount in ("99999999999999999999999999999.99", "0.01"):
        totals.add({"currency": "CNY", "amount": Decimal(amount), "self_account": "A", "payer_account": "B", "payee_account": "A"}, [])
    # An account at both ends, of a row that keeps no side.
    totals.add({"currency": "CNY", "amount": Decimal("1.00"), "self_account": "A", "payer_account": "A", "payee_account": "A",
                "_source_row": 4}, [{"record_no": 4, "details": {}}])
    assert totals.result() == {"CNY": {"in": "100000000000000000000000000000.00", "out": "0.00", "undirected": "1.00"}}


def test_the_bank_feedback_reader_books_a_negative_without_a_mark_as_paid_out():
    assert feedback_import.flow_direction({"source_direction": "", "resolved_direction": "out"}) == "out"
    assert [feedback_import.flow_direction({"source_direction": mark}) for mark in "进入出"] == ["in", "in", "out"]
