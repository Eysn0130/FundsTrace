"""Whether a row counts is answered for that row alone, taken back in one step, and never overruled by a new reading."""
import io
import json
from decimal import Decimal

import pytest

from app import confirmed_totals, source_ledger, table_import, table_status, table_amount_sign as sign
from app.services import import_answers, upgrade_reread
from test_package_round_trip import _package, _restore
from test_questions_survive_a_package import CASES, OWN, PEER, _ledger, _lines, _stands_still
from test_signed_amount_direction import _import as bring
from test_row_direction_answer import finished, settle, source, waited


def _import(client, make_case, content, name="账.csv", case=None):
    case = case or make_case(name)
    return case, bring(client, case, name, content.encode())


def _review(client, database, case):
    page = client.get(f"/api/v1/cases/{case}/imports/{source(database, int(case))}/review",
                      params={"member_path": "table.csv", "page_size": 50})
    assert page.status_code == 200, page.text
    return {item["source_row"]: item for item in page.json()["items"]}


def _say(client, database, case, row, value, field="status"):
    return client.post(f"/api/v1/cases/{case}/imports/{source(database, int(case))}/answers", json={"answers": [
        {"member_path": "table.csv", "source_row": row, "field": field, "value": value}]})


def _told(client, database, case, row, value, field="status"):
    started = _say(client, database, case, row, value, field)
    assert started.status_code == 200, started.text
    return finished(client, database, int(case), started.json()["import_id"])


def _journal(database, case):
    """{original row: (disposition, reason, details without what an answer adds, amount and accounts of its record)}"""
    return {row["source_row"]: (row["disposition"], row["reason_code"], json.loads(row["details_json"]), row["amount"], row["payer_account"])
            for row in database.q_raw("""select r.source_row,r.disposition,r.reason_code,r.details_json,f.amount,f.payer_account
                from import_records r join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
                left join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
                left join effective_flows f on f.case_id=l.case_id and f.id=l.flow_id where r.case_id=?""", [int(case)])}


def _asks(journal):
    return [row for row, item in sorted(journal.items()) if json.loads(item[2].get(sign.QUESTION) or "{}").get("field") == "status"]


CARRIED = _lines(("交易时间", "本方账号", "摘要", "收付标志", "交易金额", "余额"),
                 ("2030-01-01 08:00:00", OWN, "结转", "进", "1000.00", "1000.00"), ("2030-01-02 09:00:00", OWN, "消费", "出", "100.00", "900.00"),
                 ("2030-01-03 09:00:00", OWN, "工资", "进", "300.00", "1200.00"), ("2030-01-04 09:00:00", OWN, "消费", "出", "50.00", "1150.00"))

ROWS = {
    "a state nobody can read": CASES["status"][0],
    "a code": CASES["status, a code"][0],
    "the bank's own type": CASES["status, a type of the bank"][0],
    "the balance stands still": _stands_still(),
    "two columns that disagree": _ledger(("交易状态", "交易结果"), (PEER, "出", "100.00", "成功", "失败"), (PEER, "出", "31.00", "成功", "成功")),
    "a hold in the text": _ledger(("摘要", "余额"), (PEER, "出", "100.00", "资金冻结", ""), (PEER, "出", "31.00", "消费", "")),
    "a balance carried over": CARRIED,
    "a row short of a cell": CASES["status, a row short of a cell"][0],
    "an opening balance beside a word for a deposit": CARRIED.replace("结转", "账户存款余额"),
    "an opening row that may be either": CARRIED.replace("结转", "3月货款余额"),
}


@pytest.mark.parametrize("name", ROWS)
def test_the_answer_settles_its_row_alone_and_is_taken_back(client, database, make_case, name):
    case, _ = _import(client, make_case, ROWS[name])
    before = _journal(database, case)
    asks = _asks(before)
    assert asks, {row: item[:2] for row, item in before.items()}
    row = asks[0]
    choice = _review(client, database, case)[row]["row_status"]
    assert choice.pop("reason") and choice == {"value": None, "candidates": ["counted", "not_counted"]}
    others = {at: item for at, item in before.items() if at != row}
    asked_open = len(source_ledger.open_questions(int(case)))

    _told(client, database, case, row, "not_counted")
    after = _journal(database, case)
    assert after[row][:2] == ("non_transaction", table_status.LEFT_OUT) and after[row][3] is None and sign.QUESTION not in after[row][2]
    moved = {at for at in others if after[at] != others[at]}
    # A code asked about once per table is asked at its next row.
    assert all(after[at][:2] == others[at][:2] and after[at][3:] == others[at][3:] for at in others), moved
    assert len(moved) <= (1 if name == "a code" else 0), {at: (others[at], after[at]) for at in moved}
    assert len(source_ledger.open_questions(int(case))) == asked_open - (0 if moved else 1)
    assert _review(client, database, case)[row]["row_status"] == {"value": "not_counted", "candidates": ["counted", "not_counted"]}

    _told(client, database, case, row, "counted")
    after = _journal(database, case)
    if after[row][0] == "unresolved":
        assert name == "the bank's own type" and json.loads(after[row][2][sign.QUESTION])["field"] == "direction"
    else:
        assert after[row][0] == "imported" and after[row][3] is not None and sign.QUESTION not in after[row][2]
    assert {at: item for at, item in after.items() if at != row} == others
    assert sign.ANSWER_AGAINST not in after[row][2]

    _told(client, database, case, row, None)
    assert _journal(database, case) == before
    assert _say(client, database, case, row, None).status_code == 409


def test_a_row_the_bank_calls_a_hold_counts_once_its_direction_is_told_too(client, database, make_case):
    case, _ = _import(client, make_case, ROWS["the bank's own type"])
    [row] = _asks(_journal(database, case))
    _told(client, database, case, row, "counted")
    settle(client, database, int(case), "out", row=row)
    assert _journal(database, case)[row][0] == "imported" and _journal(database, case)[row][4] == OWN
    _told(client, database, case, row, None)
    assert _journal(database, case)[row][:2] == ("non_transaction", table_status.LIMIT_CHANGE)


def _amounts(client, case):
    """(what holds whatever the answer, what is open) of the case's own sum."""
    shown = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["certainty"]
    return tuple([item["amount"] for item in shown[part]["amount_totals"] if shown[part]["cnt"]] for part in ("confirmed", "open"))


def test_open_amounts_follow_the_answer(client, database, make_case):
    case, _ = _import(client, make_case, ROWS["a state nobody can read"])
    [row] = _asks(_journal(database, case))
    assert _amounts(client, case) == (["31.00"], ["100.00"])
    for value, sums in (("counted", (["131.00"], [])), ("not_counted", (["31.00"], [])), (None, (["31.00"], ["100.00"]))):
        _told(client, database, case, row, value)
        assert _amounts(client, case) == sums


def test_a_new_reading_never_overrules_the_answer_and_shows_what_speaks_against_it(client, database, make_case, monkeypatch):
    case, _ = _import(client, make_case, ROWS["a state nobody can read"])
    [row] = _asks(_journal(database, case))
    _told(client, database, case, row, "counted")
    read = table_import.table_status.status
    monkeypatch.setattr(table_import.table_status, "status", lambda cells, **more: "not_happened" if any(cell[1] == "9" for cell in cells) else read(cells, **more))
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    assert upgrade_reread.run_pending()["reread"] == 1
    assert _journal(database, case)[row][0] == "imported"
    assert "交易未成功" in _review(client, database, case)[row]["row_status"]["against"]
    monkeypatch.setattr(table_import.table_status, "status", lambda cells, **more: "counted" if any(cell[1] == "9" for cell in cells) else read(cells, **more))
    _told(client, database, case, row, "not_counted")
    after = _review(client, database, case)[row]
    assert after["disposition"] == "non_transaction" and "照常计入" in after["row_status"]["against"]


def test_a_refused_answer_changes_nothing(client, database, make_case):
    case, _ = _import(client, make_case, ROWS["a state nobody can read"])
    before = _journal(database, case)
    [row] = _asks(before)
    for at, value in ((row, "neither_counted"), (row, "in"), (row + 1, "counted"), (row, None), (99, "counted")):
        assert _say(client, database, case, at, value).status_code in (409, 422)
    assert _journal(database, case) == before


def _twice(state="9", number="N1"):
    return _lines(("交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易流水号", "交易状态"),
                  *[("2030-03-04 09:10:11", OWN, PEER, "出", "100.00", number, state)] * 2, ("2030-03-05 09:10:11", OWN, PEER, "出", "30.00", "N2", "成功"))


def test_every_print_of_a_payment_leaves_and_returns_with_the_row_it_was_said_at(client, database, make_case):
    case, _ = _import(client, make_case, _twice())
    before = _journal(database, case)
    assert [before[row][0] for row in (2, 3)] == ["imported", "duplicate"] and _asks(before)
    row = _asks(before)[0]
    _told(client, database, case, row, "not_counted")
    after = _journal(database, case)
    assert [after[at][:2] for at in (2, 3)] == [("non_transaction", table_status.LEFT_OUT)] * 2 and after[4] == before[4]
    _told(client, database, case, 5 - row, None)  # Taken back at the other print.
    assert _journal(database, case) == before


def test_a_row_another_file_counts_without_a_doubt_is_not_left_out(client, database, make_case):
    case, _ = _import(client, make_case, _twice().replace("2030-03-04 09:10:11", "2030-03-04 09:10:11", 1))
    bring(client, case, "另一份.csv", _twice("成功").encode())
    [first] = database.q_raw("select source_id from import_sources where case_id=? and filename='账.csv'", [int(case)])
    refused = client.post(f"/api/v1/cases/{case}/imports/{first['source_id']}/answers", json={"answers": [
        {"member_path": "table.csv", "source_row": 2, "field": "status", "value": "not_counted"}]})
    assert refused.status_code == 409 and "另一份.csv" in refused.text, refused.text


def test_two_files_that_both_ask_are_answered_one_after_the_other(client, database, make_case):
    case, _ = _import(client, make_case, _twice())
    bring(client, case, "另一份.csv", _twice().replace("2030-03-05", "2030-03-06").replace("N2", "N3").encode())
    left = []
    for name in ("账.csv", "另一份.csv"):
        [one] = database.q_raw("""select s.source_id from import_sources s join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id
            and o.active where s.case_id=? and s.filename=?""", [int(case), name])
        told = client.post(f"/api/v1/cases/{case}/imports/{one['source_id']}/answers", json={"answers": [
            {"member_path": "table.csv", "source_row": 2, "field": "status", "value": "not_counted"}]})
        assert told.status_code == 200, told.text
        assert waited(database, told.json()["import_id"])["stage"] == "done"
        left.append(sorted(str(row["amount"]) for row in database.q_raw("select amount from effective_flows where case_id=?", [int(case)])))
    assert left == [["100.00", "30.00", "30.00"], ["30.00", "30.00"]]
    assert not source_ledger.open_questions(int(case))


def test_a_short_row_is_listed_with_its_amount_and_counts_with_it(client, database, make_case):
    case, _ = _import(client, make_case, ROWS["a row short of a cell"])
    before = _journal(database, case)
    assert _asks(before) == [4] and before[4][:2] == ("unresolved", "row_width")
    [listed] = source_ledger.open_rows(int(case))
    assert (listed["source_row"], listed["amount"], listed["currency"], listed["field"]) == (4, "12.00", "CNY", "status")
    assert "12.00 元（人民币）" in listed["note"] and "对不上选不计入" in listed["note"]
    for value, total in ((None, "48.00"), ("counted", "60.00"), ("not_counted", "48.00"), (None, "48.00")):
        if value or total == "48.00" and _asks(_journal(database, case)) == []:
            _told(client, database, case, 4, value)
        # In no total while it waits; the rows nobody can book yet are listed beside them.
        assert _amounts(client, case) == ([total], []) and len(source_ledger.open_rows(int(case))) == (value is None)
    assert _journal(database, case) == before


def _short_table(heads, drop, at=4):
    """Seven payments; the record ``at`` has lost its cell under ``drop``."""
    balance, lines = Decimal("5000.00"), [",".join(heads)]
    for day in range(1, 8):
        amount, way = Decimal("101.37") * day + Decimal("0.11"), "进" if day % 3 else "出"
        balance += amount if way == "进" else -amount
        cells = {"本方账号": OWN, "交易日期": f"2030-01-{day:02d}", "交易时间": f"2030-01-{day:02d} 09:{day:02d}:00", "收付标志": way,
                 "交易金额": str(amount), "借方发生额": str(amount) if way == "出" else "", "贷方发生额": str(amount) if way == "进" else "",
                 "余额": str(balance), "对方账号": PEER if day % 2 else "", "对方户名": "合成甲" if day % 2 else "", "备注": "附言" if day == 2 else ""}
        lines.append(",".join(cells.get(head, "") for head in heads if not (day == at and head == drop)))
    return "\n".join(lines) + "\n"


def _short_row_of(text, told=None, row=5):
    with table_import.region_readings(row_counts={(key, row): told for key in ("table.csv", "")} if told else {}):
        parsed = table_import.parse(io.BytesIO(text.encode()), suffix=".csv", _auto_event_profile=True, _retain_physical_csv=True,
                                    _ordinary_source_posting=True, _structure_reading=True, _amount_sign=True)
    return next(item for item in parsed["records"] if int(item["source_row"]) == row)


@pytest.mark.parametrize("heads,drop,at,says", [
    # A receipt whose empty 借方 cell is gone stands as a payment: the question says 支出.
    (["本方账号", "交易日期", "借方发生额", "贷方发生额", "对方账号", "对方户名", "摘要", "备注"], "借方发生额", 4,
     "本行是：2030-01-04，支出 405.59 元（人民币），对方账号 缺，对方户名 缺，摘要 缺。"),
    (["本方账号", "交易时间", "收付标志", "交易金额", "对方账号", "对方户名", "余额"], "余额", 5,
     f"本行是：2030-01-05 09:05:00，收入 506.96 元（人民币），余额 缺，对方账号 {PEER}，对方户名 合成甲。"),
])
def test_the_question_of_a_short_row_names_all_it_would_book(heads, drop, at, says):
    text = _short_table(heads, drop, at)
    row = _short_row_of(text, row=at + 1)
    assert row["disposition"] == "unresolved" and "amount_sign_question" in row["details"] and says in row["details"]["reason"]
    assert _short_row_of(text, "counted", at + 1)["disposition"] != "unresolved"


@pytest.mark.parametrize("heads,drop,cell", [
    # The name has moved under 对方账号.
    (["本方账号", "交易时间", "收付标志", "交易金额", "余额", "摘要", "对方账号", "对方户名", "备注"], "摘要", "「对方账号」下写着「合成甲」"),
])
@pytest.mark.parametrize("told", [None, "counted"])
def test_a_short_row_whose_cell_contradicts_its_column_offers_nothing(heads, drop, cell, told):
    row = _short_row_of(_short_table(heads, drop, 5), told, 6)
    assert row["disposition"] == "unresolved" and row["reason_code"] == "row_width"
    assert "amount_sign_question" not in row["details"] and cell in row["details"]["reason"] and "不能按现有各格计入" in row["details"]["reason"]


@pytest.mark.parametrize("content", [CARRIED, ROWS["a row short of a cell"]], ids=["carried", "short"])
def test_a_case_package_holds_the_answer(client, database, make_case, content):
    case, _ = _import(client, make_case, content)
    [row] = _asks(_journal(database, case))
    for value in ("not_counted", "counted"):
        _told(client, database, case, row, value)
        restored = _restore(client, _package(client, case))
        assert restored.status_code == 200, restored.text
        there, here = _journal(database, restored.json()["case_id"]), _journal(database, case)
        assert {at: item[:2] + item[3:] for at, item in there.items()} == {at: item[:2] + item[3:] for at, item in here.items()}
        assert import_answers.status_choice(there[row][2]) == {"value": value, "candidates": ["counted", "not_counted"], "against": None, "reason": None}


def test_no_other_row_of_a_table_with_its_totals_moves(client, database, make_case):
    lines = CARRIED.replace("余额\n", "余额,交易状态\n", 1).splitlines()
    table = "\n".join([lines[0], *(line + (",9" if at == 2 else ",成功") for at, line in enumerate(lines[1:], 1)), ",,合计,,1450.00,,"]) + "\n"
    case, _ = _import(client, make_case, table)
    before = _journal(database, case)
    for row in _asks(before):
        for value in ("counted", "not_counted"):
            _told(client, database, case, row, value)
            after = _journal(database, case)
            assert {at: item for at, item in after.items() if at != row} == {at: item for at, item in before.items() if at != row}
        _told(client, database, case, row, None)
    assert _journal(database, case) == before and _asks(before)


@pytest.mark.parametrize("value,held", [("not_counted", ("non_transaction", table_status.LEFT_OUT)), ("counted", ("unresolved", "balance_line_pending"))])
def test_a_line_that_states_only_a_balance_is_answered_either_way_and_never_booked(client, database, make_case, value, held):
    case, _ = _import(client, make_case, CASES["status, a line that states only a balance"][0])
    before = _journal(database, case)
    assert _asks(before) == [3] and before[3][0] == "unresolved" and _amounts(client, case) == (["1150.00"], [])
    _told(client, database, case, 3, value)
    after = _journal(database, case)
    assert after[3][:2] == held and after[3][3] is None and _amounts(client, case) == (["1150.00"], [])
    assert {at: item for at, item in after.items() if at != 3} == {at: item for at, item in before.items() if at != 3}
    assert _review(client, database, case)[3]["row_status"]["value"] == value
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    _told(client, database, case, 3, None)
    assert _journal(database, case) == before
