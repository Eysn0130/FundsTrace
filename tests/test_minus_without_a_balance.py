"""A minus beside 收付标志 that no balance reads and that no word calls a reversal (2026-12-24): a card's repayments
printed 进 with a minus came in; a row like an earlier one, with a minus, took it back and is dotted."""

import pytest

from app import source_ledger
from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows, _question, _records
from test_review_direction_fixes import _raw_flows, _strict_carriers
from test_table_cancellations import transaction

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]


def _row(day, party, amount, flag, balance="", number="", text="转账"):
    return [f"2030-06-{day:02d} 09:00:00" if isinstance(day, int) else day, A, party, amount, flag, balance, "CNY",
            number, text]


def _read(rows):
    """{which row: (reason, "in" or "out" or None, details)}"""
    from app import table_import
    plan = table_import.parse(_csv(HEADERS, rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: "in" if row["payee_account"] == A else "out" for row in plan["rows"]}
    return {record["source_row"] - 1: (record["reason_code"], flows.get(record["record_no"]), record["details"])
            for record in plan["records"]}


def _ways(rows):
    return [_read(rows)[n][1] for n in range(1, len(rows) + 1)]


SPENT = [_row(day, C, f"{day}.00", "出", text="消费") for day in (1, 2, 3)]
REPAID = [_row(day, "", f"-{day}.00", "进", text="还款") for day in (4, 8, 12)]


def test_a_card_that_prints_its_repayments_with_a_minus_was_repaid():
    rows = [*SPENT, *REPAID, _row(20, "", "20.00", "进", text="还款"), _row(21, C, "4.00", "出", text="消费")]
    read = _read(rows)
    assert [read[n][1] for n in range(1, 9)] == ["out"] * 3 + ["in"] * 4 + ["out"]
    assert not any("possible_reversal_pair" in details for *_, details in read.values())


def test_a_repayment_printed_both_ways_when_the_notation_turns_counts_once():
    twins = [_row(20, "", "20.00", "进", number="SYN-7", text="还款"), _row(20, "", "-20.00", "进", number="SYN-7", text="还款")]
    read = _read([*SPENT, *REPAID, *twins])
    assert [read[n][1] for n in (7, 8)] == ["in", None] and "amount_sign_question" in read[8][2]


@pytest.mark.parametrize("why,rows", [
    ("two rows show no notation", [*SPENT, *REPAID[:2]]),
    ("money came in without one before", [_row(1, "", "50.00", "进"), *SPENT, *REPAID]),
    ("出 bears a minus too", [*SPENT, _row(3, C, "-7.00", "出"), *REPAID]),
    ("nothing was paid out", REPAID),
    ("the ledger writes a balance", [*SPENT[:2], _row(3, C, "3.00", "出", balance="90.00"), *REPAID]),
])
def test_a_minus_beside_money_in_waits_where_it_is_no_notation(why, rows):
    read = _read(rows)
    minus = [n for n, row in enumerate(rows, 1) if row[4] == "进" and row[3].startswith("-")]
    assert [read[n][1] for n in minus] == [None] * len(minus), why
    assert all("amount_sign_question" in read[n][2] for n in minus), why


PAID = [_row(1, B, "20.00", "出"), _row(2, C, "7.00", "出")]


@pytest.mark.parametrize("balance", ["", "500.00"])
def test_a_minus_takes_back_the_like_payment_before_it(balance):
    rows = [*PAID, _row(3, C, "3.00", "出", balance=balance), _row(4, B, "-20.00", "出")]
    read = _read(rows)
    assert [read[n][1] for n in range(1, 5)] == ["out", "out", "out", "in"]
    assert read[4][2]["possible_reversal_pair"] == "2" and "reversal_role" not in read[4][2]
    assert read[4][2]["possible_reversal_reason"] == "负数没有余额可核，按退回第 2 行计入"
    assert "possible_reversal_pair" not in read[1][2]


def test_a_minus_takes_back_the_like_receipt_before_it():
    assert _ways([_row(1, B, "20.00", "进"), _row(2, C, "7.00", "进"), _row(3, B, "-20.00", "进")]) == ["in", "in", "out"]


def test_one_payment_is_taken_back_once():
    read = _read([*PAID, _row(3, C, "8.00", "出"), _row(4, B, "-20.00", "出"), _row(5, B, "-20.00", "出")])
    assert read[4][1] == "in" and read[5][1] == "out"


@pytest.mark.parametrize("why,rows", [
    ("another party", [*PAID, _row(3, C, "-20.00", "出")]),
    ("another amount", [*PAID, _row(3, B, "-19.00", "出")]),
    ("paid only afterwards", [PAID[1], _row(2, C, "8.00", "出"), _row(3, B, "-20.00", "出"), _row(4, B, "20.00", "出")]),
    ("a table that writes payments with a minus", [PAID[0], _row(2, C, "-7.00", "出"), _row(3, B, "-20.00", "出")]),
])
def test_a_minus_beside_money_out_is_paid_where_nothing_like_it_stands_before(why, rows):
    read = _read(rows)
    n = next(n for n, row in enumerate(rows, 1) if row[2:4] in (["%s" % row[2], "-20.00"], ["%s" % row[2], "-19.00"]))
    assert read[n][1] == "out" and "possible_reversal_pair" not in read[n][2], why


@pytest.mark.parametrize("after,way", [("60.00", "out"), ("100.00", "in")])
def test_the_balances_around_a_row_without_one_say_how_it_moved(after, way):
    rows = [_row(1, C, "1.00", "出", "100.00"), _row(2, B, "20.00", "出", "80.00"), _row(3, B, "-20.00", "出"),
            _row(4, C, "1.00", "出", f"{float(after) - 1:.2f}"), _row(5, C, "2.00", "进", f"{float(after) + 1:.2f}"),
            _row(6, C, "3.00", "出", f"{float(after) - 2:.2f}")]
    read = _read(rows)
    assert read[3][1] == way and "possible_reversal_pair" not in read[3][2]


def test_a_row_taken_back_is_dotted_and_counted_in_exports_and_survives_a_case_package(client, make_case):
    from test_export_pending_note import descriptions
    from test_mirror_pending_groups import export_import
    case_id = make_case("Taken back")
    _import(client, case_id, "back.csv", _csv(HEADERS, [*PAID, _row(3, B, "-20.00", "出")]))
    flows = [(A, B, "20.00"), (A, C, "7.00"), (B, A, "20.00")]
    assert _money_flows(client, case_id) == flows
    ids = [int(row["id"]) for row in client.get(f"/api/v1/cases/{case_id}/flows",
                                                params={"granularity": "observations"}).json()["items"]]
    assert client.post("/api/track", json={"case_id": case_id, "flow_ids": ids}).status_code == 200
    edges = client.get("/api/graph", params={"case_id": case_id}).json()["edges"]
    marked = [edge["possible_reversal"] for edge in edges if edge.get("possible_reversal")]
    assert [mark["count"] for mark in marked] == [1]
    assert source_ledger.reversal_suspect_note(int(case_id), marked[0]["ids"][0]) == (
        "原第 4 行：负数没有余额可核，按退回第 2 行计入。原表没有写冲正，请核对。")
    png, _ = descriptions(client, case_id, [str(value) for value in ids])
    assert "本案 1 条负数记录没有余额可核，已按退回计入" in png and "冲正" not in png
    _, restored = export_import(client, case_id)
    assert _money_flows(client, restored) == flows
    assert source_ledger.question_counts(int(restored))["taken_back"] == 1


@pytest.mark.parametrize("balance", ["", "100.00"])
def test_a_bank_feedback_row_that_names_no_reversal_is_not_refused_as_one(client, make_case, balance):
    rows = [transaction(**{"交易余额": balance}),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "", "交易流水号": "SYN-P1"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "交易余额": "", "交易流水号": "SYN-P2"}),
            transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "-5.00", "收付标志": "进", "交易余额": "",
                           "交易流水号": "SYN-P3"})]
    for carrier, case_id, view in _strict_carriers(client, make_case, f"No word {balance}", rows):
        records = _records(client, case_id, view)
        assert _raw_flows(client, case_id) == [("SYN-COUNTER", "SYN-OWN", "10.00"), ("SYN-OWN", "SYN-COUNTER", "1.00"),
                                               ("SYN-OWN", "SYN-COUNTER", "10.00")], carrier
        assert "possible_reversal_pair" in records[4]["details"], carrier
        assert records[5]["reason_code"] == "negative_amount", carrier
        assert _question(records[5])["reason"] == "金额符号与收付标志矛盾", carrier
        assert not any("cancellation" in record["details"].get("validation_issues", "") for record in records.values()), carrier
