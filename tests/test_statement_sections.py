"""Synthetic owner keys and discontinuities in a registered statement."""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO
import json

import pytest

from app import db, table_import
from test_cross_source_support import cold_reopen, register, withdraw
from test_folder_evidence import archive, complete


def value(n):
    return f"{n // 100}.{n % 100:02}"


def source(rows):
    return ("\n".join(",".join(row) for row in rows) + "\n").encode()


def interpret(rows, version=True):
    return table_import.parse(BytesIO(source(rows)), suffix=".csv", _structure_reading=version,
                              _amount_sign=True, _source_name="SYN-bank.csv")


def printed(i):
    return f"9946345200{i:06d}", f"991796530010{i:07d}", f"9917523600{i+15:06d}"


OWNERS = [
    ("交易账号 交易卡号", "a", "c", "a"),
    ("交易卡号 交易账号", "c", "a", "a"),
    ("交易账号 交易卡号", "absent", "c", "c"),
    ("交易账号 交易卡号", "mark", "c", "c"),
    ("本方账号 本方卡号", "letter", "card", "letter"),
    ("交易账号 交易卡号", "letter", "card", "letter"),
    ("本方账号 本方卡号", "company", "c", "c"),
    ("账户 卡号", "company", "c", "c"),
    ("账户 卡号", "a", "c", "a"),
    ("卡号 账户", "c", "a", "a"),
]


def owner_example(i):
    title, code, other, expected = OWNERS[i]
    own, card, peer = printed(i)
    labels = {"a": own, "c": card, "letter": "SYN-A", "card": "SYN-C1",
              "company": "模拟户名甲", "mark": "-", "absent": ""}
    start = datetime(2036, 9, 8, 12, 30)
    rows = [[*title.split(), "交易时间", "收付标志", "交易金额", "对方账号", "币种"]]
    for j in range(3):
        delta = (j+1)*(100000+i*101)+25
        rows.append([labels[code], labels[other], str(start+timedelta(minutes=i*4+j)), "收" if j != 1 else "支",
                     value(delta), peer, "CNY"])
    return rows, labels[expected], peer


@pytest.mark.parametrize("i", range(len(OWNERS)))
def test_card_and_own_number(i):
    table, owner, peer = owner_example(i)
    plan = interpret(table)
    assert len(plan["rows"]) == 3
    for row in plan["rows"]:
        assert row["self_account"] == owner
        assert {row["payer_account"], row["payee_account"]} == {owner, peer}


LINES = ["交易账号", "交易时间", "交易金额", "收付标志", "对方账号", "对方户名", "余额"]
CHANGES = (46974, -17350, 33001, -12937, -4184, 25700)
INTRO = {"unknown": list("甲乙丙丁戊己庚"), "damaged": ["X"]*7, "index": list("1234567"),
         "unit": ["新甲", "新乙", "合计(万元)", "丁", "戊", "己", "庚"],
         "short": ["", "", "(千元)", "", "", "", ""], "none": None, "repeat": LINES}


def block(index, swap="plain", *, balances=True):
    result = []
    balance = 500000
    for j, amount in enumerate(CHANGES):
        own, peer = printed(700+index)[0], printed(820+j)[2]
        balance += amount
        row = [own, f"203{index}-11-{j+2:02d} 11:52:01", value(abs(amount)), "收" if amount > 0 else "支",
               peer, "模拟对手丁", value(balance) if balances else ""]
        if swap in ("sums", "both"):
            row[2], row[6] = row[6], row[2]
        if swap in ("ends", "both"):
            row[0], row[4] = row[4], row[0]
        result.append(row)
    return result


@pytest.mark.parametrize("title,swap", [(title, swap) for title in INTRO for swap in ("plain", "sums", "ends", "both")
                                        if title != "repeat" or swap == "plain"])
def test_changed_header(title, swap):
    kept, right, head = block(3), block(4, swap), INTRO[title]
    plan = interpret([LINES, *kept, *([head] if head else []), *right])
    continues = swap == "plain" and title in ("repeat", "none", "index")
    expected = kept + (right if continues else [])
    actual = [(r["self_account"], Decimal(r["amount"]), r["currency"]) for r in plan["rows"]]
    assert actual == [(x[0], Decimal(x[2]), "CNY") for x in expected]
    if not continues:
        waiting = [r["source_row"] for r in plan["records"] if r["disposition"] == "unresolved"
                   and r["reason_code"] == "ambiguous_region_header"]
        assert waiting == list(range(8, 14 + bool(head)))


def test_v15_remains_a_distinct_reader():
    original, _, _ = owner_example(6)
    assert {r["self_account"] for r in interpret(original, 15)["rows"]} == {"模拟户名甲"}
    first, second = block(3), block(4, "sums")
    table = [LINES, *first, INTRO["unknown"], *second]
    assert len(interpret(table, 15)["rows"]) == 12
    assert len(interpret(table)["rows"]) == 6


@pytest.mark.parametrize("example", [(4,), (6,), (7, 8)])
@pytest.mark.parametrize("packed", (False, True))
def test_raw_preview_ledger_reopen_and_withdraw(client, database, make_case, example, packed):
    tables = [owner_example(i)[0] for i in example]
    body = source([tables[0][0], *(row for table in tables for row in table[1:])])
    file = ("SYN-bank.csv", body)
    if packed:
        file = ("SYN-packed.zip", archive([file]))
    owners = {owner_example(i)[1] for i in example}
    expected = Counter()
    for i in example:
        table, owner, peer = owner_example(i)
        for line in table[1:]:
            sender, payee = (owner, peer) if line[3] == "支" else (peer, owner)
            expected[owner, sender, payee, Decimal(line[4]), "CNY"] += 1
    case = int(make_case("SYN holder and card"))
    view = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": file}).raise_for_status().json()
    assert {r["self_account"] for r in view["preview"]} == owners
    assert {r["account"] for r in view["self_accounts_in_file"]} == owners
    task = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert task["stage"] == "done"
    result = task["result"]
    assert result["ok"] == sum(expected.values())
    cold_reopen(database)
    rows = db.q_raw("""
        select self_account, payer_account, payee_account, amount, currency from flows where case_id=?""", [case])
    assert Counter(tuple(r.values()) for r in rows) == expected
    cells = db.q_raw("""select account_column,account_value,card_column,card_value,key_from
        from import_identity_cells where case_id=? and source_id=? and side='self'
        order by record_no""", [case, result["source_id"]])
    assert [tuple(cell.values()) for cell in cells] == [
        (1, line[0], 2, line[1], "card" if i in (6, 7) else "account")
        for i in example for line in owner_example(i)[0][1:]]
    assert withdraw(client, case, result) == 200
    cold_reopen(database)
    assert not db.q_raw("select 1 from flows where case_id=?", [case])


@pytest.mark.parametrize("packed", (False, True))
def test_held_section_has_physical_rows_and_next_heading_reopens(client, database, make_case, packed):
    first, uncertain, last = block(3), block(4, "both"), block(5)
    body = source([LINES, *first, INTRO["unknown"], *uncertain, LINES, *last])
    file = ("SYN-statements.csv", body)
    if packed:
        file = ("SYN-packed.zip", archive([file]))
    case = int(make_case("SYN sections"))
    saved = register(client, case, file)
    cold_reopen(database)
    actual = db.q_raw("select self_account,payer_account,payee_account,amount,balance,currency from flows where case_id=?", [case])
    expected = Counter()
    for line in (*first, *last):
        owner, _, amount, direction, peer, _, balance = line
        sender, payee = (owner, peer) if direction == "支" else (peer, owner)
        expected[owner, sender, payee, Decimal(amount), Decimal(balance), "CNY"] += 1
    assert Counter(tuple(r.values()) for r in actual) == expected
    held = db.q_raw("""
        select source_row, disposition, reason_code from import_records
        where case_id=? and source_id=? and source_row between 8 and 14 order by 1""", [case, saved["source_id"]])
    assert [tuple(r.values()) for r in held] == [(i, "unresolved", "ambiguous_region_header") for i in range(8, 15)]
    assert withdraw(client, case, saved) == 200
    assert not db.q_raw("select 1 from flows where case_id=?", [case])


@pytest.mark.parametrize("version", (14, 15))
def test_open_prior_header_rules(version):
    table = [LINES, *block(1), INTRO["damaged"], *block(2, "sums")]
    plan = interpret(table, version)
    assert [Decimal(row["amount"]) for row in plan["rows"]] == [
        Decimal(row[2]) for row in (*block(1), *block(2, "sums"))]


@pytest.mark.parametrize("separator", [
    [INTRO["unknown"], INTRO["index"]],
    [INTRO["unknown"], [""]*7, INTRO["index"]],
    [["账号X", "日期", "丙", "丁", "戊", "己", "庚"]],
    [["A1", "B2", "C3", "D4", "E5", "F6", "G7"]],
    [["", "", "收入(美元)", "", "", "", ""]],
    [[""]*7, [""]*7, INTRO["damaged"]],
    [INTRO["damaged"], [""]*7, [""]*7, [""]*7],
])
def test_unproved_words_do_not_borrow_a_heading_from_column_numbers(separator):
    rows = [LINES, *block(1), *separator, *block(2)]
    plan = interpret(rows)
    assert len(plan["rows"]) == len(CHANGES)
    last_rows = [r for r in plan["records"] if int(r["source_row"]) > len(rows)-len(CHANGES)]
    assert [r["reason_code"] for r in last_rows] == ["ambiguous_region_header"]*len(CHANGES)


@pytest.mark.parametrize("title", ["unknown", "index", "none"])
def test_missing_balances_cannot_prove_a_layout(title):
    last = block(2, balances=False)
    rows = [LINES, *block(1), *([INTRO[title]] if INTRO[title] else []), *last]
    assert len(interpret(rows)["rows"]) == (12 if title == "none" else 6)


@pytest.mark.parametrize("note", [
    ["第 2 页", "", "", "", "", "", ""],
    ["备注", "", "所列限期", "", "模拟乙", "", ""],
    ["", "", "", "", "", "", ""],
    ["打印时间", "2036-06-09", "", "", "", "", ""],
])
def test_pagination_is_not_a_new_table(note):
    first, rest = block(1)[:3], block(1)[3:]
    plan = interpret([LINES, *first, note, *rest])
    assert [Decimal(r["amount"]) for r in plan["rows"]] == [Decimal(r[2]) for r in first + rest]


@pytest.mark.parametrize("order", [(0, 1, 6, 3, 4, 5, 2), (4, 1, 6, 3, 0, 5, 2)])
def test_a_readable_new_header_binds_its_own_columns(order):
    table = [[line[i] for i in order] for line in [LINES, *block(2)]]
    plan = interpret([LINES, *block(1), *table])
    assert [(r["self_account"], Decimal(r["amount"])) for r in plan["rows"]] == [
        (r[0], Decimal(r[2])) for r in block(1)+block(2)]


@pytest.mark.parametrize("title", ["合计(万元)", "支出(美元)", "余额[欧元]"])
def test_new_column_unit_is_local_to_the_subsequent_unproved_header(title):
    lines = [LINES, *block(1), ["", "", title, "", "", "", ""], *block(2)]
    plan = interpret(lines)
    assert [(r["self_account"], Decimal(r["amount"]), r["currency"]) for r in plan["rows"]] == [
        (r[0], Decimal(r[2]), "CNY") for r in block(1)]
    assert [record["reason_code"] for record in plan["records"] if int(record["source_row"]) > 8] == [
        "ambiguous_region_header"]*6


def test_sheet_currency_note_and_a_base_unit_are_not_a_new_denomination():
    rows = [LINES, *block(1)]
    base = interpret([*rows, ["", "", "(元)", "", "", "", ""], *block(2)])
    assert len(base["rows"]) == 12
    for text in ("币种：美元", "币别：USD"):
        plan = interpret([*rows, [text, "", "", "", "", "", ""], *block(2)])
        assert all(r["currency"] != "CNY" for r in plan["rows"])


def _pair_data(year, mode="plain", debt=False):
    sums = 2_914_557
    for i, movement in enumerate(CHANGES):
        sums += -movement if debt else movement
        row = [printed(year)[0], f"205{year}-11-{8+i:02d} 21:01:00", value(abs(movement)), "",
               printed(year*100+i)[2], "模拟单位四", value(sums)]
        if (movement < 0) != (mode == "turned"):
            row[2], row[3] = row[3], row[2]
        yield row


@pytest.mark.parametrize("debt,reverse", [(False, False), (True, False), (False, True), (True, True)])
@pytest.mark.parametrize("switched", [False, True])
def test_check_movement_columns_against_the_written_convention(debt, reverse, switched):
    headers = [*LINES[:2], "收入金额", "支出金额", *LINES[4:]]
    step = -1 if reverse else 1
    above = list(_pair_data(2, debt=debt))[::step]
    below = list(_pair_data(5, "turned" if switched else "plain", debt=debt))[::step]
    plan = interpret([headers, *above, *below])
    rows = [(r["self_account"], r["amount"], r["balance"]) for r in plan["rows"]]
    assert rows == [(r[0], Decimal(r[2] or r[3]), Decimal(r[6])) for r in above + ([] if switched else below)]


@pytest.mark.parametrize("marker", [["第 5 页", "承前页", "", "", "", "", ""],
                                    ["制表：甲", "复核：乙", "柜员：丙", "", "", "", ""],
                                    ["无"]*7, ["(续)"]*7, ["N/A"]*7,
                                    ["", *LINES[1:]], [*LINES[:5], "", ""]])
def test_incomplete_reprint_or_foot_retains_all_columns(marker):
    rows = block(1)
    pairs = interpret([LINES, *rows[:3], marker, *rows[3:]])["rows"]
    assert [(r["self_account"], Decimal(r["amount"]), r["currency"]) for r in pairs] == [
        (r[0], Decimal(r[2]), "CNY") for r in rows]
    assert all("模拟对手丁" in {r["payer_name"], r["payee_name"]} for r in pairs)


@pytest.mark.parametrize("switch", ["peer", "balance", "fee"])
def test_misplaced_details_never_substitute_for_a_payment(switch):
    upper, below = block(1), block(2)
    columns = LINES[:]
    if switch == "fee":
        columns += ["备用"]
        upper = [r + [""] for r in upper]
    for r in below:
        if switch == "fee":
            r.append(r[2])
            r[2] = "1.00"
        else:
            other = 4 if switch == "peer" else 6
            r[5], r[other] = r[other], r[5]
    accepted = interpret([columns, *upper, *below])["rows"]
    assert [(r["self_account"], Decimal(r["amount"])) for r in accepted] == [
        (r[0], Decimal(r[2])) for r in upper]


def test_changing_payers_on_a_continuing_balance_are_not_a_new_sheet():
    lines = block(1)
    for i, row in enumerate(lines[2:]):
        row[0], row[4] = printed(903+i)[0], printed(991)[2]
    parsed = interpret([LINES, *lines])
    assert [r["self_account"] for r in parsed["rows"]] == [r[0] for r in lines]


@pytest.mark.parametrize("packed", (False, True))
def test_adjacent_payments_bind_to_the_exact_question_row_after_reopen(client, database, make_case, packed):
    from app import source_ledger

    left, right = block(3), block(4, "sums")
    header = LINES + ["", "甲", "乙", "丙", "丁", "戊", "己", "庚"]
    lines = [line + [""] + (right[i] if i == 4 else [""]*7) for i, line in enumerate(left)]
    file = ("SYN-grid.csv", source([header, *lines]))
    if packed:
        file = ("SYN-grid.zip", archive([file]))
    case = int(make_case("SYN proof per cell"))
    root = f"/api/v1/cases/{case}/imports"
    view = client.post(root + "/preview", files={"file": file}).raise_for_status().json()
    assert view["table_summary"]["question_counts"]["party_account_question"] == 1
    task = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert task["stage"] == "done"
    cold_reopen(database)
    flows = db.q_raw("select id,amount from flows where case_id=? order by trade_time", [case])
    assert [r["amount"] for r in flows] == [Decimal(r[2]) for r in left]
    marked = source_ledger.reversal_suspects(case, [r["id"] for r in flows])
    assert marked == {str(flows[4]["id"])}
    note = source_ledger.reversal_suspect_note(case, flows[4]["id"])
    assert "原第 6 行" in note and "并排的另一张表" in note and "冲正" not in note
    assert not source_ledger.question_counts(case)["possible_reversal"]
    proof = db.q_raw("""select source_row,details_json from import_records
        where case_id=? and contains(details_json, '"party_account_question"')""", [case])
    assert len(proof) == 1 and proof[0]["source_row"] == 6
    question = json.loads(json.loads(proof[0]["details_json"])["party_account_question"])
    assert question == {"kind": "adjacent", "cells": [{"role": "beside", "column": i} for i in range(9, 16)]}
    assert withdraw(client, case, task["result"]) == 200
    cold_reopen(database)
    assert not source_ledger.reversal_suspects(case, [r["id"] for r in flows])


def test_only_an_actual_sum_or_a_second_time_and_sum_mark_an_unused_column():
    labels = [*LINES, "", "甲", "乙"]
    sides = [["", "", "120.30"], ["", "2030-03-03", "102.50"], ["", "", "另收19.00"],
             ["", "0100", "20260102Z"], ["", "", "备注"], ["", "", "20251101"]]
    table = [labels, *[row + suffix for row, suffix in zip(block(2), sides)]]
    assert [r["source_row"] for r in interpret(table)["records"] if "party_account_question" in r["details"]] == [3, 4]
    assert not any("party_account_question" in r["details"] for r in interpret(table, 15)["records"])


@pytest.mark.parametrize("variant", ["unit", "cancelled", "zero", "changed", "different member"])
def test_equal_counts_can_hide_a_lost_original(client, database, make_case, monkeypatch,
                                               former_amount_sign_reading, variant):
    from app.services import upgrade_reread
    from test_upgrade_reread import facts, load, status

    case = int(make_case("SYN re-read physical row"))
    header = ["交易时间", "本方账号", "对方账号", "借贷标志", "交易金额", "摘要"]
    payments = [[f"2047-05-01 13:05:0{i}", printed(777)[0], printed(70+i)[2], "借", amount, "转账"]
                for i, amount in enumerate(("1.12", "7.52", "8.91", "15.60", "15.60"))]
    replacement = payments.pop()
    last = payments.pop()
    if variant == "zero":
        last[4] = "0.00"
    if variant == "changed":
        last[4] = "16.60"
    extra = {"unit": [["(万元)", "", "", "", "", ""]],
             "cancelled": [["已冲正", "作废", "作废", "模拟户", "作废", "作废"]],
             "different member": [["(千元)", "", "", "", "", ""]]}.get(variant, [])
    data = source([header, *payments, *([] if variant in ("changed", "different member") else [replacement]),
                   *extra, last])
    name = "SYN-table.csv"
    if variant == "different member":
        data = archive([(name, data), ("SYN-second.csv", source([header, payments[0], replacement]))])
        name = "SYN-table.zip"
    ordinary = table_import._amount_field

    def old_amount(row, candidates, name, issues):
        n = ordinary(row, candidates, name, issues)
        if name == "amount" and row == replacement:
            issues.append("invalid_amount")
            return None
        if name == "amount" and row == last:
            return Decimal("15.60")
        return n

    with monkeypatch.context() as former:
        former.setattr(table_import.table_structure_reading, "statement_sections", lambda: False)
        former.setattr(table_import, "_amount_field", old_amount)
        load(client, case, data, name)
    original = facts(database, case)
    assert len(original["flows"]) == 4
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread.run_pending()
    cold_reopen(database)
    current = facts(database, case)
    review = status(client, case)["needs_review"]
    if variant == "changed":
        assert not review and current["flows"] != original["flows"]
        assert db.q_raw("select count(*) n from flows where case_id=? and amount=16.60", [case]) == [{"n": 1}]
    else:
        assert [item["reason"] for item in review] == ["reread_loses_payments"]
        assert current["flows"] == original["flows"]
        assert current["flow_sources"] == original["flow_sources"]


@pytest.mark.parametrize("gap", [[], [[""]*7]])
@pytest.mark.parametrize("swapped", (False, True))
def test_balances_that_reach_zero_are_not_payments_or_voids(gap, swapped):
    above = block(1)
    emptied = block(2)[:4]
    for i, (row, cents) in enumerate(zip(emptied, [1802, 1802, 551, 551])):
        row[3] = "收" if i % 2 == 0 else "支"
        row[2], row[6] = value(cents), value(cents if i % 2 == 0 else 0)
        if swapped:
            row[2], row[6] = row[6], row[2]
    plan = interpret([LINES, *above, *gap, *emptied])
    assert [(r["self_account"], Decimal(r["amount"]), Decimal(r["balance"])) for r in plan["rows"]] == [
        (r[0], Decimal(r[2]), Decimal(r[6])) for r in above + ([] if swapped else emptied)]
    waiting = [r["source_row"] for r in plan["records"] if r["reason_code"] == "ambiguous_region_header"]
    assert waiting == (list(range(8 + len(gap), 12 + len(gap))) if swapped else [])


@pytest.mark.parametrize("changed", ("identity", "adjacent", "same"))
def test_v15_preview_checks_identity_and_unbound_evidence_before_commit(client, database, make_case, changed):
    from test_amount_spellings import _commit
    from test_reading_gate import _saved_readings

    case = int(make_case("SYN retained preview"))
    if changed == "identity":
        rows = owner_example(6)[0]
    else:
        lines = block(1)
        extras = [[str(i)] for i in range(len(lines))]
        if changed == "adjacent":
            extras[3] = ["另收 130.58"]
        rows = [[*LINES, ""], *[r + other for r, other in zip(lines, extras)]]
    preview = client.post(f"/api/v1/cases/{case}/imports/preview",
                          files={"file": ("SYN-readings.csv", source(rows))}).raise_for_status().json()
    [request] = db.q_raw("select request_json from import_sessions where import_id=?", [preview["import_id"]])
    _saved_readings(preview, {**json.loads(request["request_json"])["_readings"], "table_structure": 15})
    cold_reopen(database)
    job = _commit(client, case, preview)
    if changed == "same":
        assert job["stage"] == "done"
        assert job["result"]["ok"] == len(CHANGES)
    else:
        assert (job["stage"], job["error_code"]) == ("error", "table_structure_repreview")
        for table in ("flows", "flow_sources", "import_sources"):
            assert not db.q_raw(f"select 1 from {table} where case_id=?", [case])


def test_question_keeps_physical_location_in_a_restored_case(client, database, make_case):
    from app import source_ledger
    from test_cases import exported, import_package

    case = int(make_case("SYN restore beside"))
    grid = [[*LINES, "", "甲", "乙"]]
    for index, row in enumerate(block(3)):
        grid.append([*row, "", *(["2054-02-03", "91.00"] if index == 1 else ["", ""])])
    register(client, case, ("SYN-amount.csv", source(grid)))
    restored = int(import_package(client, exported(client, case)).raise_for_status().json()["case_id"])
    cold_reopen(database)
    for cid in (case, restored):
        rows = db.q_raw("select id,amount from flows where case_id=? order by trade_time", [cid])
        assert [r["amount"] for r in rows] == [Decimal(r[2]) for r in grid[1:]]
        assert source_ledger.reversal_suspects(cid, [r["id"] for r in rows]) == {str(rows[1]["id"])}
        assert "原第 3 行" in source_ledger.reversal_suspect_note(cid, rows[1]["id"])
