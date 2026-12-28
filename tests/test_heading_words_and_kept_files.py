"""帐 is 账 in every heading, 存取 is a flag, and one row the source ledger cannot vouch for keeps no other out (F91)."""
import json
import re

import pytest

from app import source_ledger, table_amount_sign, table_mapping
from app import importer, table_import
from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows
from test_exported_codes import REPORT, _read

FLAGS = [("贷", "借", "贷"), ("存", "取", "存")]


def _flows(plan):
    return [(row["payer_account"], row["payee_account"], str(row["amount"])) for row in plan["rows"]], [
        (record["disposition"], record["reason_code"]) for record in plan["records"]]


def _account_headings():
    """Every heading this program knows that names an account."""
    lists = [*importer.FIELD_SYNONYMS.values(), *importer.READING_SYNONYMS.values(), *importer.ENDPOINT_ACCOUNT_SYNONYMS.values(), *table_mapping.ORDINARY_ROLES.values(), *importer.OWN_IDENTITY_SYNONYMS.values()]
    return sorted({name for names in lists for name in names if re.fullmatch(r"[\u4e00-\u9fff/（）()]*账[\u4e00-\u9fff/（）()]*", name)}
                  | {"付款账户账号", "收款账户账号", "对方账户", "对方交易账号", "交易对方账卡号", "查询账号"})


@pytest.mark.parametrize("name", _account_headings())
def test_an_account_heading_reads_alike_in_either_writing(name):
    days = [f"2030-05-0{day} 09:00:00" for day in (1, 2, 3)]
    for numbers in ([B, C, B], [A, A, A]):
        rows = [[day, own, number, amount, flag] for day, own, number, amount, flag in zip(
            days, (A if numbers[0] != A else B,) * 3, numbers, ("10.00", "3.00", "4.00"), FLAGS[0])]
        head = ["交易时间", "本方账号", name, "交易金额", "收付标志"]
        assert _flows(_read([cell.replace("账", "帐") for cell in head], *rows)) == _flows(_read(head, *rows))


def test_the_two_ends_and_the_counterparty_written_with_the_other_word():
    plan = _read(["交易时间", "付款账户帐号", "收款账户帐号", "交易金额"], ["2030-05-01 09:00:00", A, B, "10.00"])
    assert _flows(plan)[0] == [(A, B, "10.00")]
    plan = _read(["币种", "卡号", "交易时间", "借贷标志", "发生额", "余额", "对方帐户", "对方户名"],
                 ["人民币", A, "2030-05-01 09:00:00", "贷", "10.00", "10.00", "123456789", "甲"],
                 ["人民币", A, "2030-05-02 09:00:00", "借", "3.00", "7.00", C, "乙"])
    assert _flows(plan)[0] == [("123456789", A, "10.00"), (A, C, "3.00")]


@pytest.mark.parametrize("version", [10, 12])
def test_an_earlier_reading_keeps_its_own_headings(version):
    rows = ["2030-05-01 09:00:00", A, B, "10.00"], ["2030-05-02 09:00:00", A, B, "3.00"]
    assert _flows(_read(["交易时间", "付款账户帐号", "收款账户帐号", "交易金额"], *rows, version=version))[0] == []


@pytest.mark.parametrize("name", table_mapping.DEPOSIT_WITHDRAWAL)
def test_a_column_of_deposits_and_withdrawals_states_the_direction(name):
    head = ["本人账号", "本人姓名", "对方账号", "对方户名", name, "发生额", "本次余额", "交易日期"]
    rows = [[A, "甲", B, "乙", flag, amount, "", f"2030050{day}"] for day, flag, amount in ((1, "存", "10.00"), (2, "取", "3.00"))]
    assert _flows(_read(head, *rows))[0] == [(B, A, "10.00"), (A, B, "3.00")]


def _report_rows():
    return [["20300501", A, "甲", flag, amount, amount, "1.00", "人民币", party, "121010"]
            for flag, amount, party in (("01", "10.00", B), ("02", "3.00", C))]


@pytest.mark.parametrize("head,rows,flows", [
    (REPORT, _report_rows(), [(A, C, "3.00"), (B, A, "10.00")]),
    (["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"],
     [["2030-05-01 09:00:00", A, B, "I", "10.00"], ["2030-05-02 09:00:00", A, C, "O", "3.00"]], [(A, C, "3.00"), (B, A, "10.00")]),
    (["本人账号", "对方帐号", "存取", "发生额", "交易日期"],
     [[A, B, "存", "10.00", "20300501"], [A, C, "取", "3.00", "20300502"]], [(A, C, "3.00"), (B, A, "10.00")])])
def test_a_file_whose_flags_are_codes_is_booked_whole(client, make_case, head, rows, flows):
    cid = make_case("代码标志")
    _, job = _import(client, cid, "codes.csv", _csv(head, rows))
    assert job["result"]["ok"] == 2 and _money_flows(client, cid) == flows


def test_the_table_and_the_ledger_read_a_flag_by_one_test():
    for text, way in (("01", "in"), ("02", "out"), ("I", "in"), (" o ", "out"), ("存", "in"), ("0-借", "out")):
        other = "in" if way == "out" else "out"
        assert source_ledger.states_direction(text, way) and not source_ledger.states_direction(text, other)
    assert not source_ledger.states_direction("03", "in") and not source_ledger.states_direction("03", "out")


def test_a_row_whose_flag_vouches_for_nothing_counts_without_evidence(client, make_case, monkeypatch):
    """As when the reading learns a writing the ledger does not know: no other row of the file is kept out."""
    known = source_ledger.states_direction
    monkeypatch.setattr(source_ledger, "states_direction", lambda text, way: text != "02" and known(text, way))
    plan = _read(REPORT, *_report_rows())
    evidence = [json.loads(record["details"][source_ledger.FIELD])["source_direction"] for record in plan["records"]
                if source_ledger.FIELD in record["details"]]
    assert evidence in (["01"], []) and len(plan["rows"]) == 2
    cid = make_case("只扣一行")
    _, job = _import(client, cid, "codes.csv", _csv(REPORT, _report_rows()))
    assert job["result"]["ok"] == 2


@pytest.mark.parametrize("head", [
    "交易日期,帐号,对方帐号,交易金额,余额,币种,摘要", "交易日期,帐号,对方帐号,交易金额,币种,摘要", "交易日期,帐号,借贷标志,交易金额,余额,币种",
    "交易日期,帐号,借贷标志,交易金额,币种", "交易日期,付款帐号,付款户名,收款帐号,收款户名,交易金额,币种", "交易日期,付款户名,收款户名,交易金额,币种",
    "交易日期,客户帐号,对方帐号,交易金额,余额,币种", "交易日期,对方帐号,对方户名,交易金额,余额,币种", "交易日期,卡号,交易金额,余额,币种"])
@pytest.mark.parametrize("balances", [("100.00", "90.00", "80.00"), ("100.00", "100.00", "100.00"), ("", "", "")])
def test_a_row_that_counts_says_which_way_the_money_went_or_asks(head, balances):
    names = head.split(",")
    values = {"帐号": "20010000000000000018", "客户帐号": "20010000000000000018", "卡号": "20010000000000000018",
              "对方帐号": "20010000000000000026", "对方户名": "乙", "付款户名": "甲", "收款户名": "乙", "交易金额": "10.00", "币种": "001"}
    rows = [[{**values, "交易日期": f"2024-01-0{day}", "余额": balance}.get(name, "") for name in names]
            for day, balance in enumerate(balances, 3)]
    plan = table_import.parse("\n".join(map(",".join, [names, *rows])).encode(), suffix=".csv", _auto_event_profile=True,
                              _structure_reading=True, _amount_sign=True)
    details = {record["record_no"]: record["details"] for record in plan["records"]}
    for row in plan["rows"]:
        assert (row["self_account"] and row["self_account"] in (row["payer_account"], row["payee_account"])
                # The columns of the payer and the payee say it themselves; the currency is asked about once in a table.
                or all(row[f"{end}_account"] or row[f"{end}_name"] for end in ("payer", "payee"))
                or table_amount_sign.QUESTION in details[row["_source_row"]])


TRANSFER_HEAD = ("交易流水号,网银客户ID,服务ID,交易状态,交易货币,交易金额,换算RMB金额,付款账户类型,付款账户序号,付款账户帐号,付款账户名称,"
                 "付款账户省行联行号,付款网银机构号,付款网银机构名称,收款账户类型,收款账户序号,收款账户帐号,收款账户名称,收款账户联行号,收款账户机构号,"
                 "收款账户银行名称,收款客户名称,收款行CNAPS号,交易日期,提交日期,手续费,汇划费_邮电费,客户附言,时间戳,钞汇标志,类型,转入币种,"
                 "转入转出标志,收款人电话,本币,转出货币,信息,付费币种,RECNO").split(",")


@pytest.mark.parametrize("word", ["帐", "账"])
@pytest.mark.parametrize("end", ["\n", ""])
def test_a_bank_transfer_list_names_both_ends_of_every_row(word, end):
    rows = []
    for number, (state, payer, payee, name) in enumerate((("I", 1, 1, "乙某某"), ("A", 2, 2, "丙某"), ("A", 1, 2, "丙某"), ("I", 2, 3, "丁某某")), 1):
        day = f"2024010{number + 2} 10:00:00"
        values = {"交易流水号": f"100000001{number}", "网银客户ID": "10000001", "服务ID": "PB01", "交易状态": state, "交易货币": "001",
                  "交易金额": f"{number}00", "换算RMB金额": f"{number}00", "付款账户序号": f"2000000{payer}",
                  "付款账户帐号": f"620000000000000000{payer}", "付款账户名称": "甲某某", "付款网银机构号": "40001", "收款账户序号": "-1",
                  "收款账户帐号": f"621000000000000000{payee}", "收款账户名称": name, "收款客户名称": name, "交易日期": day, "提交日期": day,
                  "时间戳": day, "钞汇标志": "00", "RECNO": str(number), **(
                      {"收款账户银行名称": "某银行", "收款行CNAPS号": "102000000001", "手续费": "1.00", "汇划费_邮电费": "0.50"} if state == "I"
                      else {"收款账户类型": "119", "收款账户联行号": "40002", "收款人电话": "13000000000", "信息": "ok"})}
        rows.append([values.get(head, "") for head in TRANSFER_HEAD])
    head = [name.replace("帐", word) for name in TRANSFER_HEAD]
    plan = table_import.parse(("\n".join(map("\t".join, [head, *rows])) + end).encode(), suffix=".tsv", _auto_event_profile=True,
                              _structure_reading=True, _amount_sign=True)
    assert [(row["payer_account"][-1], row["payer_name"], row["payee_account"][-1], row["payee_name"], str(row["amount"]), row["currency"])
            for row in plan["rows"]] == [("1", "甲某某", "1", "乙某某", "100.00", "CNY"), ("2", "甲某某", "2", "丙某", "200.00", "CNY"),
                                         ("1", "甲某某", "2", "丙某", "300.00", "CNY"), ("2", "甲某某", "3", "丁某某", "400.00", "CNY")]
    # I and A are explained nowhere: one question for the file.
    asked = [json.loads(record["details"][table_amount_sign.QUESTION]) for record in plan["records"] if table_amount_sign.QUESTION in record["details"]]
    assert [question["field"] for question in asked] == ["status"]
