"""A row whose original writes 0 or nothing for its amount while the balances run on past it: one answer takes the amount they
prove, or the user writes it, and the case is then as if the file had stated it from the start."""
import csv
import io
import json

import openpyxl
import pytest

from app import event_resolution, evidence_resolution, row_amounts, source_ledger, table_import
from test_confirmed_totals import read
from test_cross_source_support import withdraw
from test_mirror_pending_groups import export_import
from test_ownership_scope_207 import cold, receipt, respond
from test_row_direction_answer import waited
from test_signed_amount_direction import _import

HEAD = "交易卡号,交易账号,交易时间,交易金额,交易余额,收付标志,交易对手账卡号,对手户名,摘要说明,交易币种,交易是否成功,交易流水号".split(",")
OWN, OTHER = "100000000022", "6222000000000000789"


def _booked(database, case):
    """Everything a payment is counted with."""
    return sorted((str(row["trade_time"]), str(row["amount"]), str(row["balance"]), row["currency"], row["payer_account"] or "", row["payee_account"] or "")
                  for row in database.q_raw("select * from effective_flows where case_id=?", [int(case)]))


def _source(database, case):
    [row] = database.q_raw("select source_id from import_source_operations where case_id=? and active", [int(case)])
    return row["source_id"]


def _flagged(amount="0", balance="35700.50"):
    """Row 3 came in by what the balances say, and 0 is printed; row 5 is a row of nothing."""
    return [HEAD,
            ["", OWN, "2024-03-05 09:00:00", "700.00", "10700.00", "进", OTHER, "李测试", "收款", "人民币", "成功", "41120001"],
            ["", OWN, "2024-03-06 10:00:00", amount, balance, "进", "100000000011", "测试甲公司", "转账", "人民币", "成功", "41120002"],
            ["", OWN, "2024-03-07 09:00:00", "200.00", "35500.50", "出", OTHER, "李测试", "货款", "人民币", "成功", "41120003"],
            ["", OWN, "2024-03-08 09:00:00", "0", "35500.50", "出", OTHER, "李测试", "查询", "人民币", "成功", "41120004"],
            ["", OWN, "2024-03-09 10:00:00", "100.50", "35400.00", "出", OTHER, "李测试", "手续费", "人民币", "成功", "41120005"]]


def _split(income="", expense="", newest_first=False):
    rows = [["2024-03-05 09:00:00", OWN, "700.00", "", "10700.00", OTHER, "李测试", "收款"],
            ["2024-03-06 10:00:00", OWN, income, expense, "8200.00", OTHER, "李测试", "转账"],
            ["2024-03-07 09:00:00", OWN, "", "200.00", "8000.00", OTHER, "李测试", "货款"]]
    return [["交易时间", "本方账号", "收入金额", "支出金额", "余额", "对方账号", "对方户名", "摘要"], *(rows[::-1] if newest_first else rows)]


def _signed(amount="0.00"):
    return [["交易时间", "本方账号", "交易金额", "余额", "对方账号", "对方户名", "摘要"],
            ["2024-03-05 09:00:00", OWN, "700.00", "10700.00", OTHER, "李测试", "收款"],
            ["2024-03-06 10:00:00", OWN, amount, "8200.00", OTHER, "李测试", "转账"],
            ["2024-03-07 09:00:00", OWN, "-200.00", "8000.00", OTHER, "李测试", "货款"]]


def _bytes(rows):
    text = io.StringIO()
    csv.writer(text, lineterminator="\n").writerows(rows)
    return text.getvalue().encode("utf-8-sig")


def _case(client, database, make_case, name, rows):
    case = int(make_case(name))
    _import(client, case, "amounts.csv", _bytes(rows))
    cold(database, case)
    return case


def _listed(client, case):
    return [item for item in read(client, f"/api/v1/cases/{case}/row-directions")["items"] if "row_amount" in item]


def _answer(client, database, case, asked, value):
    """Answer a row of one of several files: ``respond`` knows a case of one file alone."""
    started = client.post(f"/api/v1/cases/{case}/imports/{asked['source_id']}/answers", json={"answers": [
        {"member_path": asked["member_path"], "source_row": asked["source_row"], "field": "amount", "value": value}]}).raise_for_status().json()
    assert waited(database, started["import_id"]) == {"stage": "done", "error_code": None}
    cold(database, case)
    return started["import_id"]


KINDS = {"flag": (_flagged(), _flagged("25000.50"), "25000.50", "收入 25,000.50"),
         "columns": (_split(), _split(expense="2500.00"), "out:2500.00", "支出 2,500.00"),
         "newest first": (_split(newest_first=True), _split(expense="2500.00", newest_first=True), "out:2500.00", "支出 2,500.00"),
         "sign": (_signed(), _signed("-2500.00"), "out:2500.00", "支出 2,500.00")}


@pytest.mark.parametrize("kind", KINDS)
def test_one_answer_counts_what_the_balances_prove_as_if_the_file_stated_it(client, database, make_case, kind):
    rows, stating, proved, said = KINDS[kind]
    truth = _booked(database, _case(client, database, make_case, "SYN stated", stating))
    case = _case(client, database, make_case, "SYN asked", rows)
    before = _booked(database, case)
    assert len(before) == len(truth) - 1 and set(before) < set(truth)   # Nothing counts before the answer.
    [asked] = _listed(client, case)
    assert asked["source_row"] == 3 and asked["amount"] is None and asked["row_amount"]["proved"] == proved and said in asked["note"]
    assert read(client, f"/api/v1/cases/{case}/stats")["undecided_rows"] == [{"currency": "CNY", "count": 1, "amount": None}]
    place = asked["member_path"], asked["source_row"]
    source = respond(client, database, case, asked["source_id"], *place, proved, field="amount")
    assert _booked(database, case) == truth and not source_ledger.open_questions(case)
    receipt(client, case, source, _bytes(rows))
    [told] = _listed(client, case)
    assert told["row_amount"]["value"] == proved and "恰好相差此数" in told["note"]
    assert respond(client, database, case, source, *place, proved, field="amount", status=409) == "answer_unchanged"
    respond(client, database, case, source, *place, None, field="amount")
    assert _booked(database, case) == before
    [again] = _listed(client, case)
    assert {**again, "source_id": asked["source_id"]} == asked


def test_the_basis_stands_at_the_payment_in_every_place(client, database, make_case):
    case = _case(client, database, make_case, "SYN shown", KINDS["flag"][0])
    [asked] = _listed(client, case)
    answered = respond(client, database, case, asked["source_id"], asked["member_path"], 3, "25000.50", field="amount")
    basis = "原第 3 行：原格写「0」，按用户认定的金额 25,000.50 计入，本行余额与上一笔恰好相差此数"
    [flow] = [item for item in read(client, f"/api/v1/cases/{case}/flows")["items"] if item["amount"] == "25000.50"]
    assert flow["amount_basis"] == basis
    database.x("insert into tracked_flows(case_id,canvas_id,flow_id) select case_id,0,id from flows where case_id=? on conflict do nothing", [case])
    card = client.get(f"/api/context/{flow['id']}", params={"case_id": case, "review": True}).json()
    record = client.get(f"/api/context/{flow['id']}/record/{flow['id']}", params={"case_id": case},
                        headers={"X-FundsTrace-Review": card["review"]["token"]}).json()
    assert basis in record["message"]
    assert record["question"]["field"] == "amount" and record["question"]["value"] == "25000.50"
    assert basis + "。" in read(client, f"/api/v1/cases/{case}/flows/{flow['id']}/sources")["account_readings"]
    # The original is shown as it is written, and nothing in it is called changed.
    graph = client.get("/api/graph", params={"case_id": case, "canvas_id": 0}).json()
    opened = client.get(f"/api/flows/{flow['id']}/original", params={"case_id": case, "canvas_id": 0, "tracked": True, "analysis_revision": graph["analysis_revision"],
                                                                    "membership_digest": graph["membership_digest"]}).raise_for_status().json()["original"]
    assert opened["source_row"] == 3 and opened["cells"][3]["value"] == "0"
    review = read(client, f"/api/v1/cases/{case}/imports/{answered}/review", member_path=asked["member_path"])
    assert review["original_error"] is None
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case}).raise_for_status().content))
    headings, *lines = book["追踪流水"].values
    written = [dict(zip(headings, line)) for line in lines]
    assert [(str(line["交易金额"]), line["金额依据"]) for line in written if line["金额依据"]] == [("25000.50", basis)]
    assert sum(str(line["交易金额"]) == "25000.50" for line in written) == 1


def test_an_amount_the_balances_do_not_prove_is_written_by_the_user(client, database, make_case):
    """A break in the balances names no amount, and a way the row prints itself cannot be answered away."""
    rows = _flagged()
    rows[3][4], rows[4][4], rows[5][4] = "36000.00", "36000.00", "35899.50"
    case = _case(client, database, make_case, "SYN typed", rows)
    [asked] = _listed(client, case)
    assert asked["row_amount"] == {"value": None, "ways": ["stated"], "proved": None}
    place = asked["source_id"], asked["member_path"], 3
    for wrong in ("0", "0.00", "-5", "1.234", "out:25000.50", "很多"):
        assert respond(client, database, case, *place, wrong, field="amount", status=422) == "answer_invalid"
    assert respond(client, database, case, asked["source_id"], asked["member_path"], 6, "5", field="amount", status=409) == "answer_settled"
    respond(client, database, case, *place, "24000", field="amount")
    assert ("2024-03-06 10:00:00", "24000.00") in {row[:2] for row in _booked(database, case)}
    [told] = _listed(client, case)
    assert "由用户填写" in told["note"]


def test_the_answer_survives_a_package_and_goes_with_its_file(client, database, make_case):
    case = _case(client, database, make_case, "SYN package", KINDS["columns"][0])
    [asked] = _listed(client, case)
    respond(client, database, case, asked["source_id"], asked["member_path"], 3, "out:2500.00", field="amount")
    counted = _booked(database, case)
    _, restored = export_import(client, case)
    cold(database, restored)
    assert _booked(database, restored) == counted and not source_ledger.open_questions(int(restored))
    assert [item["row_amount"]["value"] for item in _listed(client, restored)] == ["out:2500.00"]
    with database._lock:
        evidence_resolution.rebuild(case)
        event_resolution.rebuild(case, force_full=True)
    assert _booked(database, case) == counted
    job = read(client, f"/api/v1/cases/{case}/imports/{_source(database, case)}")["result"]
    assert withdraw(client, case, job) == 200 and _listed(client, case) == []
    _import(client, case, "amounts.csv", _bytes(KINDS["columns"][0]))
    assert [item["row_amount"]["value"] for item in _listed(client, case)] == [None]


def test_the_answer_stands_beside_a_second_file_that_states_the_amount(client, database, make_case):
    """Both files print one payment: it counts once before the answer and after it."""
    case = _case(client, database, make_case, "SYN two files", KINDS["flag"][0])
    _import(client, case, "second.csv", _bytes(_flagged("25000.50")[:4]))
    counted = _booked(database, case)
    assert [row[1] for row in counted].count("25000.50") == 1
    [asked] = _listed(client, case)
    answered = _answer(client, database, case, asked, "25000.50")
    assert [item["row_amount"]["value"] for item in _listed(client, case)] == ["25000.50"] and _booked(database, case) == counted
    # Without the file that states it the payment rests on the answer alone, and goes with it.
    [second] = database.q_raw("select source_id from import_source_operations where case_id=? and active and source_id<>?", [case, answered])
    assert withdraw(client, case, read(client, f"/api/v1/cases/{case}/imports/{second['source_id']}")["result"]) == 200
    cold(database, case)
    assert [row[1] for row in _booked(database, case)].count("25000.50") == 1
    [told] = _listed(client, case)
    respond(client, database, case, told["source_id"], told["member_path"], 3, None, field="amount")
    assert "25000.50" not in [row[1] for row in _booked(database, case)]


def test_a_question_a_package_carries_is_answered_there(client, database, make_case):
    truth = _booked(database, _case(client, database, make_case, "SYN stated", KINDS["flag"][1]))
    _, restored = export_import(client, _case(client, database, make_case, "SYN open", KINDS["flag"][0]))
    cold(database, restored)
    [asked] = _listed(client, restored)
    assert asked["row_amount"]["proved"] == "25000.50" and len(_booked(database, restored)) == len(truth) - 1
    # The package holds no original: the answer waits until the file is there again.
    place = asked["source_id"], asked["member_path"], 3, "25000.50"
    assert respond(client, database, restored, *place, field="amount", status=404) == "row_direction_source_missing"
    _import(client, restored, "amounts.csv", _bytes(KINDS["flag"][0]))
    cold(database, restored)
    assert len(_booked(database, restored)) == len(truth) - 1
    [asked] = [item for item in _listed(client, restored) if item["source_id"] != place[0]]
    _answer(client, database, restored, asked, "25000.50")
    assert _booked(database, restored) == truth   # The row of the package waits on beside it and counts nowhere.
    assert [(item["source_id"], item["row_amount"]["value"]) for item in _listed(client, restored) if item["row_amount"]["value"] is None] == [(place[0], None)]


def test_two_files_that_print_0_count_the_payment_once(client, database, make_case):
    """Each file is answered for itself; both answers together are one payment."""
    truth = _booked(database, _case(client, database, make_case, "SYN stated", KINDS["flag"][1]))
    case = _case(client, database, make_case, "SYN both 0", KINDS["flag"][0])
    _import(client, case, "second.csv", _bytes(_flagged()[:4]))
    cold(database, case)
    for _ in range(2):
        asked = next(item for item in _listed(client, case) if item["row_amount"]["value"] is None)
        _answer(client, database, case, asked, "25000.50")
        assert _booked(database, case) == truth
    assert not source_ledger.open_questions(case)


def _questions(rows):
    with table_import.table_structure_reading.reading(True):
        found = table_import.parse(io.BytesIO(_bytes(rows)), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    return {record["source_row"]: row_amounts.choice(record["details"]) for record in found["records"] if row_amounts.ASKED in record["details"]}


def test_a_step_nothing_confirms_names_no_amount():
    rows = _flagged()
    assert _questions(rows)[3]["proved"] == "25000.50"
    # The flag says the other way.
    turned = [[*row] for row in rows]
    turned[2][5] = "出"
    assert _questions(turned)[3]["proved"] is None
    # Only the row and the one before it: nothing says that none is missing between them.
    assert _questions(rows[:3])[3]["proved"] is None
    # The last row, and the first: on one side nothing tells whether the balances go on.
    edge = [rows[0], rows[1], [*rows[3][:4], "10500.00", *rows[3][5:]], [*rows[2][:2], "2024-03-08 10:00:00", "0", "35500.50", *rows[2][5:]]]
    assert _questions(edge)[4]["proved"] is None
    # Newest first, -100 above +100: the first row is not the last of a table read the other way.
    signed = _signed()
    first = [signed[0], [*signed[2][:3], "4900.00", *signed[2][4:]], [*signed[1][:2], "-100.00", "4800.00", *signed[1][4:]],
             [*signed[1][:2], "100.00", "4900.00", *signed[1][4:]], [*signed[1][:2], "200.00", "5100.00", *signed[1][4:]]]
    assert {row: item["proved"] for row, item in _questions(first).items()} in ({}, {2: None})
    # Another account's row between two of this one breaks no run of balances.
    other = ["", "100000000099", "2024-03-06 11:00:00", "5.00", "99.00", "出", OTHER, "李测试", "货款", "人民币", "成功", "41120009"]
    assert _questions([*rows[:3], other, *rows[3:]])[3]["proved"] == "25000.50"
    # Two rows of 0 in turn move by their own steps.
    twice = [*rows[:3], [*rows[2][:2], "2024-03-06 11:00:00", "0", "35800.50", *rows[2][5:11], "41120008"],
             [*rows[3][:4], "35600.50", *rows[3][5:]]]
    assert {row: item["proved"] for row, item in _questions(twice).items()} == {3: "25000.50", 4: "100.00"}


@pytest.mark.parametrize("field,value", [(row_amounts.ASKED, "{}"), (row_amounts.ASKED, json.dumps({"cells": {"in": [0, ""]}, "factor": "1", "raw": "", "proved": None})),
                                         (row_amounts.ASKED, "[]"), (row_amounts.TOLD, "")])
def test_a_package_brings_no_broken_question(field, value):
    assert not row_amounts.valid({field: value}) and row_amounts.valid({})
