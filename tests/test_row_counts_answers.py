"""Whether a row counts is answered for that row alone, taken back in one step, and never overruled by a new reading."""
import io
import json
from decimal import Decimal

import pytest

from app import confirmed_totals, source_ledger, table_import, table_status, table_amount_sign as sign
from app.services import import_answers, upgrade_reread
from test_package_round_trip import _package, _restore
from test_questions_survive_a_package import CASES, OWN, PEER, _ledger, _lines, _stands_still
import test_second_table_under_an_unknown_heading as second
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
}


@pytest.mark.parametrize("name", ROWS)
def test_the_answer_settles_its_row_alone_and_is_taken_back(client, database, make_case, name):
    case, _ = _import(client, make_case, ROWS[name])
    before = _journal(database, case)
    asks = _asks(before)
    assert asks, {row: item[:2] for row, item in before.items()}
    row = asks[0]
    choice = _review(client, database, case)[row]["row_status"]
    assert choice.pop("reason") == json.loads(before[row][2][sign.QUESTION])["reason"]
    assert choice == {"field": "status", "value": None, "candidates": ["counted", "not_counted"]}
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
    assert _review(client, database, case)[row]["row_status"] == {"field": "status", "value": "not_counted", "candidates": ["counted", "not_counted"]}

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


def test_a_question_that_names_a_pair_is_answered_for_both(client, database, make_case, monkeypatch):
    put = sign.question
    monkeypatch.setattr(sign, "question", lambda candidates, cells, reason, field="direction", **more: put(
        sign.PAIR_ANSWERS if field == "status" else candidates, cells, reason, field, **({**more, "other": 3} if field == "status" else more)))
    case, _ = _import(client, make_case, ROWS["a state nobody can read"])
    before = _journal(database, case)
    assert _asks(before) == [2]
    assert _say(client, database, case, 2, "not_counted").status_code == 422
    kinds = {}
    for value in sorted(sign.PAIR_ANSWERS):
        _told(client, database, case, 2, value)
        now = _journal(database, case)
        kinds[value] = now[2][0], now[3][0]
        assert _review(client, database, case)[2]["row_status"]["candidates"] == sorted(sign.PAIR_ANSWERS)
    assert kinds == {"both_counted": ("imported", "imported"), "neither_counted": ("non_transaction", "non_transaction"),
                     "other_not_counted": ("imported", "non_transaction")}
    assert "原第 2 行" in now[3][2]["reason"]
    _told(client, database, case, 2, None)
    assert _journal(database, case) == before


def test_a_case_package_holds_the_answer(client, database, make_case):
    case, _ = _import(client, make_case, CARRIED)
    [row] = _asks(_journal(database, case))
    for value in ("not_counted", "counted"):
        _told(client, database, case, row, value)
        restored = _restore(client, _package(client, case))
        assert restored.status_code == 200, restored.text
        there, here = _journal(database, restored.json()["case_id"]), _journal(database, case)
        assert {at: item[:2] + item[3:] for at, item in there.items()} == {at: item[:2] + item[3:] for at, item in here.items()}
        assert import_answers.status_choice(there[row][2]) == {"field": "status", "value": value, "candidates": ["counted", "not_counted"], "against": None, "reason": None}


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


def _parts(head, below):
    return "\n".join(map(",".join, [second.HEAD, *second.ledger(second.OWN), *([second.UNKNOWN["words"]] if head else []), *below])) + "\n"


PARTS = {  # {name: (the table, what may be said of its second part)}
    "a line of words": (_parts(True, second.ledger(second.LATER, 7000)), ["counted", "not_counted"]),
    "no balance": (_parts(True, second.ledger(second.LATER, balance=False)), ["counted", "not_counted"]),
    "balance and amount exchanged": (_parts(True, second.ledger(second.LATER, 7000, swap="money")), ["all_left_out"]),
    "the two accounts exchanged": (_parts(True, second.ledger(second.LATER, 7000, swap="accounts")), ["all_left_out"]),
    "no line": (_parts(False, second.ledger(second.LATER, 7000, swap="money")), ["all_left_out"]),
    "beside the table": ("\n".join(map(",".join, [second.HEAD + [""] * 7, *(
        (own if at < 5 else [""] * 7) + other for at, (own, other) in enumerate(zip(second.ledger(second.OWN), second.ledger(second.LATER, 7000))))])) + "\n",
        ["all_left_out"])}


def _part(client, database, make_case, name):
    content, answers = PARTS[name]
    case, _ = _import(client, make_case, content)
    before = _journal(database, case)
    [(row, choice)] = [(row, item["row_status"]) for row, item in _review(client, database, case).items() if item.get("row_status")]
    assert (choice["field"], choice["value"], choice["candidates"]) == ("rows", None, answers) and "另一张表" in choice["reason"]
    waits = {at for at, item in before.items() if item[0] == "unresolved"}
    assert row in waits and len(waits) >= (3 if name == "beside the table" else len(second.MOVES) - 1)
    return case, before, row, waits


@pytest.mark.parametrize("name", PARTS)
def test_one_answer_settles_all_rows_that_may_be_another_tables(client, database, make_case, name):
    case, before, row, waits = _part(client, database, make_case, name)
    out = PARTS[name][1][-1]
    others = {at: item for at, item in before.items() if at not in waits}

    _told(client, database, case, row, out, "rows")
    after = _journal(database, case)
    assert {after[at][:2] for at in waits} == {("non_transaction", table_status.LEFT_OUT)} and not any(after[at][3] for at in waits)
    assert after[row][2]["reason"] == table_status.LEFT_OUT_REASON
    assert {after[at][2]["reason"] for at in waits - {row}} == {table_status.LEFT_OUT_THERE.format(row)}
    assert {at: item for at, item in after.items() if at not in waits} == others
    said = _review(client, database, case)[row]["row_status"]
    assert (said["value"], said["candidates"]) == (out, PARTS[name][1])
    assert source_ledger.open_questions(int(case)) == []

    if out == "all_left_out":
        assert _say(client, database, case, row, "counted", "rows").status_code == 422
    else:
        _told(client, database, case, row, "counted", "rows")
        after = _journal(database, case)
        counted = {at: item for at, item in after.items() if at in waits and item[3]}
        if name == "a line of words":
            assert sorted(item[3] for item in counted.values()) == sorted(Decimal(amount) for amount, _ in second.MOVES)
        assert counted and {at: item[:2] + item[3:] for at, item in after.items() if at not in waits} == {
            at: item[:2] + item[3:] for at, item in others.items()}
        assert _review(client, database, case)[row]["row_status"]["value"] == "counted"

    _told(client, database, case, row, None, "rows")
    assert _journal(database, case) == before
    assert _say(client, database, case, row, None, "rows").status_code == 409


def test_a_question_that_offers_no_count_refuses_one(client, database, make_case):
    case, before, row, _ = _part(client, database, make_case, "balance and amount exchanged")
    assert _say(client, database, case, row, "counted", "rows").status_code == 422
    assert _journal(database, case) == before


def test_the_answer_for_a_part_survives_a_package(client, database, make_case):
    case, _, row, _ = _part(client, database, make_case, "a line of words")
    for value in ("not_counted", "counted"):
        _told(client, database, case, row, value, "rows")
        here = _journal(database, case)
        restored = _restore(client, _package(client, case))
        assert restored.status_code == 200, restored.text
        there = _journal(database, restored.json()["case_id"])
        assert {at: item[:2] + item[3:] for at, item in there.items()} == {at: item[:2] + item[3:] for at, item in here.items()}
        assert import_answers.status_choice(there[row][2])["value"] == value


@pytest.mark.parametrize("value", ["not_counted", "counted"])
def test_a_reading_that_sees_the_part_otherwise_keeps_the_answer_and_says_so(monkeypatch, value):
    content = _parts(True, second.ledger(second.LATER, 7000)).encode()
    lines, first = range(len(second.MOVES) + 2, 2 * len(second.MOVES) + 3), len(second.MOVES) + 3
    if value == "counted":
        monkeypatch.setattr(table_import.table_second_part, "contradicted", lambda rows: True)
    else:
        monkeypatch.setattr(table_import.table_second_part, "apart", lambda entries: {})
    with table_import.region_readings(part_counts={("table.csv", at): (value, first) for at in lines}):
        plan = table_import.parse(io.BytesIO(content), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    found = {record["source_row"]: record for record in plan["records"]}
    assert {found[at]["disposition"] for at in lines if at >= first} == {"accepted" if value == "counted" else "non_transaction"}
    assert found[first]["details"][sign.ANSWER_AGAINST] == (
        table_status.AGAINST_PART_COUNTED.format(1) if value == "counted" else table_status.AGAINST_PART_LEFT_OUT)


NINE = ("交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易流水号", "摘要", "余额", "交易状态")
REVERSED = _lines(NINE, ("2030-03-01 10:00:00", OWN, PEER, "进", "1000.00", "N0", "转账", "1000.00", "成功"),
                  ("2030-03-04 09:10:11", OWN, PEER, "出", "100.00", "N1", "消费", "900.00", "成功"),
                  ("2030-03-04 09:12:11", OWN, PEER, "出", "-100.00", "N1", "冲正", "1000.00", "成功"),
                  ("2030-03-09 10:00:00", OWN, PEER, "出", "30.00", "N9", "消费", "970.00", "成功"))
SUMMED = _lines(NINE, ("2030-03-01 10:00:00", OWN, "", "出", "60.00", "", "消费", "", "成功"),
                ("2030-03-02 10:00:00", OWN, "", "出", "40.00", "", "消费", "", "成功"),
                ("2030-03-03 00:00:00", OWN, "", "出", "100.00", "", "合计", "", "成功"))


def _earlier(database, case, row, value):
    """The answer as an earlier version left it, before the original was read as it is now; then a new reading."""
    [held] = database.q_raw("""select s.import_id,s.request_json from import_sessions s join import_source_operations o
        on o.case_id=s.case_id and o.source_id=s.import_id and o.active where s.case_id=?""", [int(case)])
    request = {**json.loads(held["request_json"]), "_row_directions_v1": [
        {"member_path": "table.csv", "source_row": row, "field": "status", "value": value, "at": "2030-01-01T00:00:00"}]}
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), held["import_id"]])
    upgrade_reread.run_pending()


@pytest.mark.parametrize("row,other", [(3, 4), (4, 3)])
def test_a_counted_row_later_read_as_half_of_a_reversal_counts_with_the_other_half_and_asks(client, database, make_case, monkeypatch, row, other):
    case, _ = _import(client, make_case, REVERSED)
    before = _journal(database, case)
    assert {before[at][1] for at in (row, other)} == {sign.PAIRED}
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    _earlier(database, case, row, "counted")
    after = _journal(database, case)
    assert [after[at][:2] + (after[at][3],) for at in (3, 4)] == [("imported", "transaction_valid", Decimal(100))] * 2
    assert (after[3][4], after[4][4]) == (OWN, PEER)   # What the bank took back came in again.
    assert {at: item for at, item in after.items() if at not in (3, 4)} == {at: item for at, item in before.items() if at not in (3, 4)}
    choice = _review(client, database, case)[row]["row_status"]
    assert (choice["value"], choice["candidates"]) == (None, sorted(sign.PAIR_ANSWERS)) and f"第 {other} 行" in choice["reason"] and "冲正" in choice["against"]
    assert [item["state"] for item in source_ledger.open_questions(int(case))] == ["counted"]
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    assert {at: item[:4] for at, item in _journal(database, restored.json()["case_id"]).items()} == {at: item[:4] for at, item in after.items()}

    _told(client, database, case, row, "both_counted")
    settled, shown = _journal(database, case), _review(client, database, case)
    assert [settled[at][0] for at in (3, 4)] == ["imported"] * 2 and source_ledger.open_questions(int(case)) == []
    assert shown[row]["row_status"]["value"] == "both_counted" and shown[other]["row_status"]["value"] == "counted"
    _told(client, database, case, row, "neither_counted")
    assert {_journal(database, case)[at][:2] for at in (3, 4)} <= {("non_transaction", sign.PAIRED), ("non_transaction", table_status.LEFT_OUT)}


def test_a_counted_row_later_read_as_a_total_counts_and_asks_until_said_again(client, database, make_case, monkeypatch):
    case, _ = _import(client, make_case, SUMMED)
    before = _journal(database, case)
    assert before[4][1] == "total_line"
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    _earlier(database, case, 4, "counted")
    choice = _review(client, database, case)[4]["row_status"]
    assert _journal(database, case)[4][3] == 100 and choice["value"] is None and "合计行" in choice["reason"]
    _told(client, database, case, 4, "counted")
    choice = _review(client, database, case)[4]["row_status"]
    assert _journal(database, case)[4][3] == 100 and choice["value"] == "counted" and "合计行" in choice["against"]
    assert source_ledger.open_questions(int(case)) == []
    _told(client, database, case, 4, "not_counted")
    after = _journal(database, case)
    assert after[4][0] == "non_transaction" and after[4][3] is None and {at: after[at] for at in (2, 3)} == {at: before[at] for at in (2, 3)}


def test_a_total_that_fits_nothing_asks_and_takes_both_answers(client, database, make_case):
    case, _ = _import(client, make_case, SUMMED.replace("40.00,,消费,,成功", "40.00,,消费,,失败").replace("100.00,,合计", "90.00,,合计"))
    before = _journal(database, case)
    assert before[4][1] == "total_line_pending" and _asks(before) == [4]
    for value, state in (("not_counted", "non_transaction"), ("counted", "imported")):
        _told(client, database, case, 4, value)
        after = _journal(database, case)
        assert after[4][0] == state and {at: item for at, item in after.items() if at != 4} == {at: item for at, item in before.items() if at != 4}
        assert _review(client, database, case)[4]["row_status"]["value"] == value and source_ledger.open_questions(int(case)) == []
    _told(client, database, case, 4, None)
    assert _journal(database, case) == before


def test_a_waiting_row_is_listed_with_its_amount_until_it_is_answered(client, database, make_case):
    case, _ = _import(client, make_case, CARRIED)
    [row] = _asks(_journal(database, case))
    assert client.get(f"/api/v1/cases/{case}/stats").json()["undecided_rows"] == [{"currency": "CNY", "count": 1, "amount": "1000.00"}]
    page = client.get(f"/api/v1/cases/{case}/row-directions").json()
    [item] = page["items"]
    assert (item["source_row"], item["amount"], item["direction"]) == (row, "1000.00", None)
    assert item["row_status"]["candidates"] == ["counted", "not_counted"] and item["row_status"]["value"] is None
    assert "是否计入未定的原行金额 1000.00 CNY（1 条）" in source_ledger.question_export_note(int(case))
    _told(client, database, case, row, "counted")
    assert "undecided_rows" not in client.get(f"/api/v1/cases/{case}/stats").json()


def _names_row_three(monkeypatch, amount):
    put = sign.question
    monkeypatch.setattr(sign, "question", lambda candidates, cells, reason, field="direction", **more: put(
        *((sign.PAIR_ANSWERS, cells, reason, field) if (named := field == "status" and any(cell.get("raw") == amount for cell in cells))
          else (candidates, cells, reason, field)), **({**more, "other": 3} if named else more)))


def test_an_answer_for_two_rows_replaces_what_was_said_of_the_second(client, database, make_case, monkeypatch):
    _names_row_three(monkeypatch, "100.00")
    case, _ = _import(client, make_case, _ledger(("交易状态", "交易结果"), (PEER, "出", "100.00", "成功", "失败"), (PEER, "出", "70.00", "成功", "失败"),
                                                 (PEER, "出", "5.00", "成功", "成功")))
    before = _journal(database, case)
    said = lambda: {at: item["row_status"]["value"] for at, item in _review(client, database, case).items() if item.get("row_status")}
    _told(client, database, case, 3, "not_counted")
    _told(client, database, case, 2, "both_counted")
    assert said() == {2: "both_counted", 3: "counted"} and [_journal(database, case)[at][0] for at in (2, 3)] == ["imported"] * 2
    # Said at the second row, it changes the one answer for both.
    _told(client, database, case, 3, "not_counted")
    assert said() == {2: "other_not_counted", 3: "not_counted"} and [_journal(database, case)[at][0] for at in (2, 3)] == ["imported", "non_transaction"]
    _told(client, database, case, 2, None)
    assert _journal(database, case) == before


def test_both_are_not_said_to_count_where_the_second_cannot(client, database, make_case, monkeypatch):
    _names_row_three(monkeypatch, "100.00")
    head = ("交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "交易状态")
    case, _ = _import(client, make_case, _lines(head, ("2030-03-04 09:10:11", OWN, PEER, "出", "100.00", "CNY", "9"),
                                                ("2030-13-45 09:10:11", OWN, PEER, "出", "70.00", "CNY", "成功")))
    before = _journal(database, case)
    said = _say(client, database, case, 2, "both_counted")
    assert said.status_code == 200 and waited(database, said.json()["import_id"])["error_code"] == "answer_pair_unread"
    assert "另一行另有内容读不出" in client.get(f"/api/v1/cases/{case}/imports/{said.json()['import_id']}").json()["error"]
    assert _journal(database, case) == before


def test_a_counted_row_that_only_looks_like_a_balance_takes_both_answers(client, database, make_case):
    case, _ = _import(client, make_case, CASES["status, a row like a balance"][0])
    before = _journal(database, case)
    [row] = _asks(before)
    assert before[row][0] == "imported" and _review(client, database, case)[row]["row_status"]["value"] is None
    for value in ("counted", "not_counted"):
        _told(client, database, case, row, value)
        after = _journal(database, case)
        assert after[row][0] == ("imported" if value == "counted" else "non_transaction") and sign.QUESTION not in after[row][2]
        assert sign.ANSWER_AGAINST not in after[row][2] and source_ledger.open_questions(int(case)) == []
        assert {at: item for at, item in after.items() if at != row} == {at: item for at, item in before.items() if at != row}
    _told(client, database, case, row, None)
    assert _journal(database, case) == before
