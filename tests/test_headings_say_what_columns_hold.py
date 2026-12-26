"""F84 (table-structure-reading-v12, amount-sign-reading-v9): a heading says what its column holds.

User ruling of 2026-12-24: no cell may change that, and a blank cell only says
that nothing was recorded. A second writing of a name, a bank or a number, a
mark for no entry (无, NULL, -), a side of a payment left blank and balances
that speak against a written flag therefore never take a payment out of the
statistics. Every table is synthetic.
"""
import csv
from decimal import Decimal
import io
import json
import zipfile

import pytest

from app import table_amount_sign, table_import
from test_table_structure_reading import lines

OWN = "6222000000000018"
HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "账户余额", "交易状态", "币种"]
TWO_ENDED = ["交易时间", "付款方账号", "付款方户名", "收款方账号", "收款方户名", "交易金额", "交易状态", "币种"]
SPLIT = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "账户余额"]


def ledger(moves=(("收", "100.00"), ("付", "20.00"), ("付", "30.00"), ("收", "40.00"), ("付", "5.00")), against=False):
    rows, balance = [], Decimal("9000")
    for number, (flag, amount) in enumerate(moves):
        balance += Decimal(amount) if (flag == "收") != against else -Decimal(amount)
        rows.append([f"2024-01-0{number + 1} 09:0{number}:07", OWN, f"621700000000010{number}", flag, amount, str(balance), "成功", "CNY"])
    return rows


def two_ended():
    return [[f"2024-01-0{n + 1} 09:0{n}:07", OWN, "合成甲", f"621700000000010{n}", f"合成乙{n}", f"{n + 1}0.00", "成功", "CNY"]
            for n in range(3)]


def split():
    return [[*row[:3], row[4] if row[3] == "收" else "", "" if row[3] == "收" else row[4], row[5]] for row in ledger()]


def read(*rows, version=True):
    text = io.StringIO()
    csv.writer(text).writerows(rows)
    return table_import.parse(io.BytesIO(text.getvalue().encode()), suffix=".csv", _structure_reading=version, _amount_sign=True)


def moved(plan):
    """What each counted row says: its line, both accounts, amount and currency."""
    return [(row["_source_row"], row["payer_account"], row["payee_account"], str(row["amount"]), row["currency"]) for row in plan["rows"]]


def reasons(plan):
    return [record["reason_code"] for record in plan["records"]]


def questions(plan):
    return {record["source_row"]: json.loads(record["details"][table_amount_sign.QUESTION])["field"]
            for record in plan["records"] if table_amount_sign.QUESTION in record["details"]}


# (first heading and its cells, second heading and its cells, the field read, whether the second is the closer heading)
PAIRS = [("对方户名", "合成乙", "对手户名", "合成乙公司", "counter_name", False),
         ("交易对手名称", "合成乙", "对方户名", "合成乙公司", "counter_name", True),
         ("对方开户行", "合成银行", "对手开户银行", "合成银行某支行", "counter_bank", False),
         ("本方户名", "合成甲", "客户名称", "合**", "self_name", False)]


@pytest.mark.parametrize("first,one,second,other,field,closer", PAIRS)
@pytest.mark.parametrize("head,rows", [(HEAD, ledger()), (SPLIT, split())], ids=["flag", "split"])
def test_two_writings_of_a_name_or_bank_never_withhold_the_row(head, rows, first, one, second, other, field, closer):
    plain = read(head, *rows)
    table = [[*head, first, second], *([*row, one, other] for row in rows)]
    plan = read(*table)
    assert len(plain["rows"]) == len(rows) and moved(plan) == moved(plain)
    side = field.removeprefix("counter_").removeprefix("self_")
    for row in plan["rows"]:
        own = "payer" if row["payer_account"] == OWN else "payee"
        party = own if field.startswith("self") else {"payer": "payee", "payee": "payer"}[own]
        assert row[f"{party}_{side}"] == (other if closer else one)
    # A source read by an earlier version is replayed as it was read.
    assert set(reasons(read(*table, version=10))) == {"conflicting_field"}
    assert moved(read(*table, version=12)) == moved(plan)


def test_a_name_left_empty_or_marked_so_yields_to_the_other_column():
    rows = ledger()
    cells = [("", "合成乙"), ("无", "合成乙"), ("-", "合成乙"), ("合成丙", ""), ("合成丙", "NULL")]
    plan = read([*HEAD, "对方户名", "对手户名"], *([*row, *pair] for row, pair in zip(rows, cells)))
    assert [row["payer_name"] or row["payee_name"] for row in plan["rows"]] == ["合成乙", "合成乙", "合成乙", "合成丙", "合成丙"]


def test_two_posting_numbers_never_withhold_the_row_and_the_transactions_own_is_read():
    rows = two_ended()
    table = [[*TWO_ENDED, "流水号", "交易流水号"], *([*row, f"JN{n}", f"TN{n}"] for n, row in enumerate(rows))]
    plan = read(*table)
    assert moved(plan) == moved(read(TWO_ENDED, *rows)) and [row["trade_no"] for row in plan["rows"]] == ["TN0", "TN1", "TN2"]
    assert set(reasons(read(*table, version=10))) == {"conflicting_field"}


@pytest.mark.parametrize("second", ["本方账号", "交易账号", "查询账号", "账号"])
def test_two_own_accounts_that_differ_count_by_the_first_and_keep_both_cells(second):
    rows = ledger()
    plan = read([*HEAD, second], *([*row, "6222000000000026"] for row in rows))
    assert moved(plan) == moved(read(HEAD, *rows))
    kept = [json.loads(record["details"]["identity_cells"])["self"] for record in plan["records"]]
    assert {(cells["account"]["value"], cells["others"][0]["value"]) for cells in kept} == {(OWN, "6222000000000026")}


@pytest.mark.parametrize("mark", ["", "无", "暂无", "-", "--", "—", "/", "NULL", "null", "N/A", "None"])
@pytest.mark.parametrize("column", ["交易状态", "币种", "收付标志"])
def test_a_mark_for_no_entry_is_a_blank_cell(mark, column):
    """The flag's row is still read, by its balances."""
    rows = ledger()
    rows[2][HEAD.index(column)] = mark
    plan = read(HEAD, *rows)
    assert moved(plan) == moved(read(HEAD, *ledger())) and not questions(plan)


@pytest.mark.parametrize("mark", ["", "无", "NULL"])
@pytest.mark.parametrize("column", ["交易状态", "币种"])
@pytest.mark.parametrize("head,rows", [(HEAD, ledger()), (TWO_ENDED, two_ended())], ids=["ledger", "two-ended"])
def test_a_column_of_nothing_but_such_marks_changes_nothing(mark, column, head, rows):
    plan = read(head, *([mark if name == column else cell for name, cell in zip(head, row)] for row in rows))
    assert moved(plan) == moved(read(head, *rows)) and len(plan["rows"]) == len(rows) and not questions(plan)


@pytest.mark.parametrize("mark", ["无", "暂无", "-", "/", "N/A"])
def test_a_mark_in_the_other_amount_column_is_no_amount(mark):
    rows = split()
    plan = read(SPLIT, *([mark if cell == "" else cell for cell in row] for row in rows))
    assert moved(plan) == moved(read(SPLIT, *rows)) and len(plan["rows"]) == len(rows)


def test_a_dash_is_a_flag_only_where_the_column_writes_a_plus():
    signs = [[*row[:3], "+" if row[3] == "收" else "-", *row[4:]] for row in ledger()]
    assert moved(read(HEAD, *signs)) == moved(read(HEAD, *ledger()))
    # Beside 收 and 付 it is an empty cell: with no balance to show the direction the row waits.
    rows = [[*row[:5], "", *row[6:]] for row in ledger()]
    rows[0][3] = "-"
    assert reasons(read(HEAD, *rows)) == ["missing_direction"] + ["transaction_valid"] * 4


@pytest.mark.parametrize("side", ["付款方", "收款方"])
def test_a_side_left_blank_counts_and_is_never_filled_in(side):
    rows = two_ended()
    first = TWO_ENDED.index(side + "账号")
    rows[1][first] = rows[1][first + 1] = ""
    plan = read(TWO_ENDED, *rows)
    kept = plan["rows"][1]
    blank, other = ("payer", "payee") if side == "付款方" else ("payee", "payer")
    assert len(plan["rows"]) == 3 and str(kept["amount"]) == "20.00"
    assert (kept[blank + "_account"], kept[blank + "_name"]) == ("", "") and kept[other + "_account"]
    assert reasons(read(TWO_ENDED, *rows, version=10))[1] == "missing_identity"


def test_a_payment_that_names_no_account_at_all_still_waits():
    rows = two_ended()
    rows[1][1:5] = [""] * 4
    assert reasons(read(TWO_ENDED, *rows)) == ["transaction_valid", "missing_identity", "transaction_valid"]


def test_flags_the_balances_contradict_count_as_written_with_a_question():
    plan = read(HEAD, *ledger(against=True))
    assert moved(plan) == moved(read(HEAD, *ledger()))
    assert list(questions(plan).values()) == ["direction"]  # one question on the whole ledger


@pytest.mark.parametrize("head,cells,parties,marked", [
    (["本方账号", "对方账号", "对手账号", "收付标志"], ["SYN-A", "SYN-B", "SYN-C", "出"], ("SYN-A", "SYN-B"), "对手账号"),
    (["本方账号", "对方账号", "对方卡号", "收付标志"], ["SYN-A", "SYN-B", "SYN-C", "出"], ("SYN-A", "SYN-B"), None),
    (["付款账号", "收款账号", "收款人账号"], ["SYN-A", "SYN-B", "SYN-C"], ("SYN-A", "SYN-B"), "收款人账号"),
    (["付款账号", "收款账号", "收款人账号"], ["SYN-A", "SYN-B", "SYN-B"], ("SYN-A", "SYN-B"), None),
    (["付款账号", "收款账号", "收款人账号"], ["SYN-A", "SYN-B", ""], ("SYN-A", "SYN-B"), None),
])
def test_two_numbers_for_the_other_side_count_under_one_and_mark_the_row(head, cells, parties, marked):
    plan = table_import.parse(lines(["交易时间", *head, "交易金额"], ["2024-01-01 10:00:00", *cells, "5.00"]), suffix=".csv",
                              _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    [flow], [record] = plan["rows"], plan["records"]
    assert (flow["payer_account"], flow["payee_account"], str(flow["amount"])) == (*parties, "5.00")
    conflicts = json.loads(record["details"].get("identity_conflict", "[]"))
    assert [(item["heading"], item["kind"]) for item in conflicts] == ([(marked, "differs")] if marked else [])


@pytest.mark.parametrize("heads,numbers,taken,asked", [
    (("对方账号", "对手账号", "交易对手账号"), ("SYN-X", "SYN-B", "SYN-B"), "SYN-B", True),
    (("对方账号", "对手账号", "交易对手账号"), ("SYN-B", "SYN-X", "SYN-B"), "SYN-B", True),
    (("对方账号", "对手账号", "交易对手账号"), ("SYN-X", "SYN-B", "SYN-C"), "SYN-X", True),  # as many each: the first printed
    (("对方账号", "对手账号", "交易对手账号"), ("SYN-B", "", "SYN-B"), "SYN-B", False),
])
def test_the_number_most_columns_write_is_the_other_partys(heads, numbers, taken, asked):
    """Headings equally close cannot tell whose number each is (ruling of 2026-12-24)."""
    plan = table_import.parse(lines(["交易时间", "本方账号", *heads, "收付标志", "交易金额"],
                                    ["2024-01-01 10:00:00", "SYN-A", *numbers, "出", "5.00"]), suffix=".csv",
                              _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    [flow], [record] = plan["rows"], plan["records"]
    assert (flow["payer_account"], flow["payee_account"], str(flow["amount"])) == ("SYN-A", taken, "5.00")
    cells = json.loads(record["details"]["identity_cells"])["counter"]
    assert (cells["key_from"], cells["account"]["value"]) == ("account", taken)
    question = record["details"].get("party_account_question")
    assert (question is not None) == asked
    if asked:
        question = json.loads(question)
        assert [cell["raw"] for cell in question["cells"]] == [number for number in numbers if number]
        assert question["field"] == "party" and question["candidates"] == ["column_3", "column_4", "column_5"]


def test_a_payment_whose_party_columns_disagree_carries_the_dot_and_survives_a_package(client, make_case):
    from app import source_ledger
    from test_transaction_status_rules import _csv, _import
    case_id = make_case("party columns disagree")
    head = ["交易时间", "本方账号", "对方账号", "对手账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-01 10:00:00", OWN, "SYN-P", "SYN-Q", "付", "5.00", "CNY"],
            ["2024-01-02 10:00:00", OWN, "SYN-P", "SYN-P", "付", "6.00", "CNY"]]
    _import(client, case_id, "a.csv", _csv(head, rows))
    flows = client.get(f"/api/v1/cases/{case_id}/flows?granularity=observations").json()["items"]
    assert sorted((flow["payee_account"], flow["amount"]) for flow in flows) == [("SYN-P", "5.00"), ("SYN-P", "6.00")]
    ids = {flow["amount"]: int(flow["id"]) for flow in flows}
    assert client.post("/api/track", json={"case_id": case_id, "flow_ids": list(ids.values())}).status_code == 200
    edges = client.get("/api/graph", params={"case_id": case_id}).json()["edges"]
    assert [edge["possible_reversal"]["ids"] for edge in edges if edge.get("possible_reversal")] == [[str(ids["5.00"])]]
    note = source_ledger.direction_question_note(int(case_id), ids["5.00"])
    assert "SYN-P" in note and "SYN-Q" in note and "照常计入" in note
    assert source_ledger.direction_question_note(int(case_id), ids["6.00"]) is None
    package = client.get(f"/api/cases/{case_id}/export")
    assert package.status_code == 200
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", package.content, "application/octet-stream")})
    assert restored.status_code == 200, restored.text


# Two columns of one matter that write different things, by a table's form. None names an amount, a direction, a
# currency or the own account, so none may take a row out or change what it adds up to (2026-12-24).
MATTERS = [("交易流水号", "凭证号"), ("交易流水号", "日志号"), ("交易流水号", "传票号"), ("交易流水号", "业务编号"), ("交易流水号", "流水号"),
           ("交易流水号", "订单号"), ("交易流水号", "核心流水号"), ("交易流水号", "交易编号"), ("对方户名", "对手户名"), ("本方户名", "户名"),
           ("对方开户行", "对手开户银行"), ("本方开户行", "开户行"), ("对方账号", "对手账号"), ("对方账号", "对方卡号"), ("本方卡号", "交易卡号"),
           ("对方卡号", "对手卡号"), ("摘要", "备注"), ("摘要", "交易摘要"), ("交易类型", "业务类型"), ("交易渠道", "渠道"),
           ("交易网点", "网点名称"), ("交易时间", "记账日期"), ("交易时间", "入账时间"), ("余额", "可用余额"), ("交易状态", "状态")]
WRITTEN = {"交易时间": ("2024-01-0{n} 09:00:0{n}", "2024-02-0{n}"), "余额": ("", "7{n}.00"), "交易状态": ("成功", "正常"),
           "对方账号": ("621700000000010{n}", "621700000000020{n}"), "本方卡号": ("622200000000010{n}", "622200000000020{n}"),
           "对方卡号": ("622200000000030{n}", "622200000000040{n}")}
FORMS = {"flag": ([("交易时间", None), ("本方账号", OWN), ("收付标志", ("收", "付", "付")), ("交易金额", ("100.00", "20.00", "7.50"))]),
         "split": ([("交易时间", None), ("本方账号", OWN), ("收入金额", ("100.00", "", "")), ("支出金额", ("", "20.00", "7.50"))]),
         "two-ended": ([("交易时间", None), ("付款方账号", ("SYN-P", OWN, OWN)), ("收款方账号", (OWN, "SYN-P", "SYN-Q")),
                        ("交易金额", ("100.00", "20.00", "7.50"))])}


def two_columns(form, matter):
    """The table of one form with both columns of the matter, each row writing the two differently."""
    first, second = matter
    head = [name for name, _ in FORMS[form] if name != first] + [first, second]
    rows = []
    for n in range(1, 4):
        cells = {name: (WRITTEN["交易时间"][0].format(n=n) if held is None else held if isinstance(held, str) else held[n - 1])
                 for name, held in FORMS[form]}
        cells.update(zip(matter, (text.format(n=n) for text in WRITTEN.get(first, ("甲{n}", "乙{n}1")))))
        rows.append([cells[name] for name in head])
    return head, rows


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("matter", MATTERS, ids="-".join)
def test_two_columns_of_one_matter_that_differ_change_no_total(form, matter):
    head, rows = two_columns(form, matter)
    plan = table_import.parse(lines(head, *rows), suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    assert [record["disposition"] for record in plan["records"]] == ["accepted"] * 3
    assert [str(flow["amount"]) for flow in plan["rows"]] == ["100.00", "20.00", "7.50"]
    assert [OWN in {flow["payee_account"]} for flow in plan["rows"]] == [True, False, False]


@pytest.mark.parametrize("carrier", ["csv", "xlsx"])
def test_two_columns_of_one_matter_change_no_total_of_an_archive(client, make_case, carrier):
    """Every form and matter as a member of one archive: 75 tables of 127.50 each, committed and counted."""
    from test_signed_amount_direction import _import, _xlsx
    packed = io.BytesIO()
    archive = zipfile.ZipFile(packed, "w")
    for form in FORMS:
        for place, matter in enumerate(MATTERS):
            head, rows = two_columns(form, matter)
            # Another day for each table: no row repeats one of another's.
            rows = [[cell.replace("2024-", f"20{30 + place}-") for cell in row] for row in rows]
            own = {"flag": "1", "split": "2", "two-ended": "3"}[form]
            rows = [[cell.replace(OWN, OWN[:-1] + own) for cell in row] for row in rows]
            archive.writestr(f"{form}-{place}.{carrier}", _xlsx(head, rows, text=True) if carrier == "xlsx" else lines(head, *rows))
    archive.close()
    case_id = make_case(f"Two columns {carrier}")
    _, job = _import(client, case_id, "tables.zip", packed.getvalue())
    assert job["stage"] == "done"
    stats = client.get(f"/api/v1/cases/{case_id}/stats").json()
    assert (stats["flows"], stats["amount_totals"]) == (225, [{"currency": "CNY", "amount": "9562.50"}])
