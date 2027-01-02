"""F91 (table-structure-reading-v15): what a bank's own system exports without explaining it.

原币金额 as the only amount, a timestamp written 2020-01-02-03.04.05.123456, the
domestic currency code 001 and the transaction status I or A. All data is
synthetic; the expected money is written by hand from the rows.
"""
import csv
import io
import json

import openpyxl
import pytest

from app import table_amount_sign, table_import, table_status, table_structure_reading
from test_cut_tails_and_twin_headings import booked
from test_automatic_table_import import preview
from test_feedback_import_api import complete

OWN, OTHER = "10010000000000000018", "20010000000000000026"
HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "币种", "交易金额"]


def _csv(*rows):
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue().encode()


def _read(*rows, version=None):
    with table_structure_reading.reading(version if version is not None else True):
        return table_import.parse(_csv(*rows), suffix=".csv", _auto_event_profile=True, _retain_physical_csv=True,
                                  _ordinary_source_posting=True, _structure_reading=version if version is not None else True,
                                  _amount_sign=True, _reported_bank_name_roles=True)


def _money(plan):
    """What counts in a known currency; the rows whose currency stays open are _open's."""
    return [(row["currency"], format(row["amount"], ".2f"), "out" if row["payer_account"] == OWN else "in") for row in plan["rows"]
            if row["currency"] in table_import._ISO_CURRENCIES]


def _open(plan):
    """The rows that count with the code as written for their currency."""
    rows = [record["source_row"] for record in plan["records"]
            if (record["details"].get("currency_basis") or "").startswith(table_import.OPEN_CURRENCY_BASIS)]
    assert len(rows) == len(plan["rows"]) - len(_money(plan)) and (not rows or _asked(plan))
    return rows


def _held(plan):
    return [(record["source_row"], record["reason_code"]) for record in plan["records"] if record["disposition"] == "unresolved"]


PARTIES = {
    "sub-account placeholder": (["交易对手账号", "交易对手子账号", "交易对手名称"], [OTHER, "-", "甲"], (OTHER, "甲")),
    "sub-account written": (["交易对手账号", "交易对手子账号", "交易对手名称"], [OTHER, "00001", "甲"], (OTHER, "甲")),
    "kind of number": (["交易对方账卡号", "交易对方帐卡号类型", "交易对方名称"], [OTHER, "1", "甲"], (OTHER, "甲")),
    "card beside papers": (["交易对方卡号", "客户证件号码", "交易对方证件号码", "交易对方余额"],
                           [OTHER, "SYN-ID-1", "SYN-ID-2", "5.00"], (OTHER, "")),
    "named twice": (["交易对方账卡号（对手方账号）", "交易对方名称（对手方户名）"], [OTHER, "甲"], (OTHER, "甲")),
    "named twice alike": (["对方账号（对手账号）", "对方户名"], [OTHER, "甲"], (OTHER, "甲")),
    "named twice, blank": (["交易对方账卡号（对手方账号）", "交易对方名称（对手方户名）"], ["", "甲"], ("", "甲")),
    "a query condition is no counterparty": (["对方账号（查询账号）", "对方户名"], [OTHER, "甲"], ("", "甲")),
    "booked account, name beside the traded one": (["对方交易账号", "对方交易账号名", "对方记账账号", "对方记账账号名"],
                                                   ["", "甲", OTHER, ""], (OTHER, "甲")),
    "booked account and name": (["对方交易账号", "对方交易账号名", "对方记账账号", "对方记账账号名"], ["", "甲", OTHER, "乙"], (OTHER, "乙")),
    "traded account without a name": (["对方交易账号", "对方交易账号名", "对方记账账号", "对方记账账号名"], [OTHER, "", "20010000000000000034", "乙"],
                                      (OTHER, "")),
}


@pytest.mark.parametrize("head,cells,party", PARTIES.values(), ids=PARTIES)
def test_a_written_counterparty_is_kept_beside_what_is_no_number(head, cells, party):
    [row] = _read(["交易时间", "本方账号", "收付标志", "交易金额", "币种", *head], ["2024-01-03 10:00:00", OWN, "出", "10.00", "人民币", *cells])["rows"]
    assert (row["payer_account"], row["payee_account"], row["payee_name"]) == (OWN, *party)


@pytest.mark.parametrize("flag,side,cells,expected", [
    ("借", "收款人", [OTHER, "甲"], (OWN, "本人", OTHER, "甲")), ("贷", "收款人", [OWN, "本人"], ("", "", OWN, "本人")),
    # Who paid is not said, whoever the payee column names.
    ("贷", "收款人", [OTHER, "甲"], ("", "", OWN, "本人")),
    ("借", "收款人", ["-", "甲"], (OWN, "本人", "", "甲")), ("借", "收款人", ["", ""], (OWN, "本人", "", "")),
    ("贷", "付款人", [OTHER, "甲"], (OTHER, "甲", OWN, "本人")), ("借", "付款人", [OTHER, "甲"], (OWN, "本人", "", "")),
])
def test_an_own_ledger_names_the_other_party_by_its_side(flag, side, cells, expected):
    head = ["电子银行客户号", "账号", "账户名称", "流水号", "交易时间", "借贷标志", "交易名称", "交易金额", f"{side}账号", f"{side}名称", "IP", "MAC"]
    [row] = _read(head, ["E1", OWN, "本人", "S1", "2024-01-03 10:00:00", flag, "转账", "10.00", *cells, "192.0.2.2", ""])["rows"]
    assert tuple(row[field] for field in ("payer_account", "payer_name", "payee_account", "payee_name")) == expected


def test_a_payment_out_whose_payee_is_the_owner_is_still_held():
    head = ["账号", "账户名称", "交易时间", "借贷标志", "交易金额", "收款人账号", "收款人名称"]
    assert _held(_read(head, [OWN, "本人", "2024-01-03 10:00:00", "借", "10.00", OWN, "本人"])) == [(2, "conflicting_direction")]


ORIGINAL = ["账号", "交易日期", "借贷标志", "币种", "原币金额", "余额", "对方账号", "摘要"]


@pytest.mark.parametrize("currency,code", [("人民币", "CNY"), ("美元", "USD")])
def test_the_original_amount_is_the_only_amount(client, make_case, currency, code):
    rows = [ORIGINAL, [OWN, "20240103", "出", currency, "100.00", "900.00", OTHER, "转"],
            [OWN, "20240104", "进", currency, "50.00", "950.00", OTHER, "转"]]
    assert _money(_read(*rows)) == [(code, "100.00", "out"), (code, "50.00", "in")]
    case = make_case(f"Synthetic original amount {code}")
    view = preview(client, case, _csv(*rows), "原币.csv")
    assert sorted(booked(client, case, view)) == [("in", "50.00"), ("out", "100.00")]


@pytest.mark.parametrize("heading", ["原币类型", "原币种类"])
@pytest.mark.parametrize("cell, code", [("美元", "USD"), ("CNY", "CNY"), ("", "CNY")])
def test_the_original_currency_type_names_the_currency_of_the_only_amount(heading, cell, code):
    head = [heading if name == "币种" else name for name in ORIGINAL]
    row = [OWN, "20240103", "出", cell, "100.00", "900.00", OTHER, "转"]
    assert _money(_read(head, row)) == [(code, "100.00", "out")]
    # Beside another sum it is not known to be that one's.
    assert _money(_read([*head, "折人民币金额"], [*row, "720.00"])) == []


@pytest.mark.parametrize("beside", ["入账金额", "人民币金额", "手续费金额", "折算金额"])
def test_beside_another_amount_or_without_a_currency_the_original_amount_is_left_alone(beside):
    both = _read([*ORIGINAL, beside], [OWN, "20240103", "出", "美元", "100.00", "900.00", OTHER, "转", "720.00"])
    assert ("USD", "100.00", "out") not in _money(both) and ("CNY", "100.00", "out") not in _money(both)
    head = [name for name in ORIGINAL if name != "币种"]
    assert _money(_read(head, [OWN, "20240103", "出", "100.00", "900.00", OTHER, "转"])) == []


@pytest.mark.parametrize("stamp,read", [
    ("2020-01-02-03.04.05.123456", "2020-01-02 03:04:05.123456"), ("2020-01-02-03.04.05", "2020-01-02 03:04:05"),
    ("2020-01-02-23:04:05.1", "2020-01-02 23:04:05.100000"), ("2020-01-02 03.04.05.123456", "2020-01-02 03:04:05.123456"),
    ("2020-01-02-03.04.05.123456789", "2020-01-02 03:04:05.123456")])
def test_a_dashed_stamp_is_the_time_it_writes(stamp, read):
    plan = _read(HEAD, [stamp, OWN, OTHER, "出", "人民币", "10.00"])
    assert [str(row["trade_time"]) for row in plan["rows"]] == [read]


@pytest.mark.parametrize("stamp", ["2020-01-02-24.04.05", "2020-13-02-03.04.05", "2020-01-02-03.60.05", "2020-01-02-030405"])
def test_an_impossible_stamp_stays_held(stamp):
    assert _held(_read(HEAD, [stamp, OWN, OTHER, "出", "人民币", "10.00"])) == [(2, "invalid_time")]


def _codes(*cells, beside="换算RMB金额"):
    return _read([*HEAD, beside], *[[f"2024-01-{day:02d} 10:00:00", OWN, OTHER, "出", code, amount, yuan]
                                    for day, (code, amount, yuan) in enumerate(cells, 3)])


def test_an_equal_yuan_amount_proves_the_domestic_code():
    plan = _codes(("001", "10.00", "10.00"), ("156", "20.00", "20.00"), ("001", "1,030.00", "1030"))
    assert _money(plan) == [("CNY", "10.00", "out"), ("CNY", "20.00", "out"), ("CNY", "1030.00", "out")]
    basis = [record["details"].get("currency_basis") for record in plan["records"] if record["disposition"] == "accepted"]
    assert basis[0] == basis[2] == table_import.YUAN_AMOUNT_CNY_BASIS


def test_a_different_yuan_amount_denies_the_code_and_asks():
    plan = _codes(("001", "10.00", "71.00"), ("001", "20.00", "20.00"))
    # The row counts, not as yuan, and is asked about.
    assert _money(plan) == [("CNY", "20.00", "out")] and _open(plan) == _asked(plan) == [2] and not _held(plan)
    assert [(row["currency"], str(row["amount"])) for row in plan["rows"]][0] == ("001", "10.00")
    [question] = [json.loads(record["details"]["amount_sign_question"]) for record in plan["records"] if record["source_row"] == 2]
    assert question["field"] == "currency"


@pytest.mark.parametrize("heading", ["折算金额(美元)", "美元等值金额", "非人民币金额"])
def test_a_foreign_amount_proves_no_yuan(heading):
    assert _money(_codes(("001", "10.00", "10.00"), ("156", "20.00", "20.00"), beside=heading)) == [("CNY", "20.00", "out")]


@pytest.mark.parametrize("heading", ["美元折人民币金额", "外币折人民币金额", "折算人民币(USD)", "折合金额(美元)",
                                     "人民币入账金额", "入账金额(人民币)", "账户人民币金额", "人民币卡内金额", "人民币扣账金额", "人民币金额(入账日)", "交易日人民币金额",
                                     "人民币金额(不含手续费)", "按日终汇率折人民币", "账户折合人民币", "折算人民币单位元"])
def test_a_yuan_amount_naming_another_currency_still_denies_the_code(heading):
    assert _money(_codes(("001", "10.00", "72.00"), beside=heading)) == []


@pytest.mark.parametrize("beside", ["到账日期", "到账行", "扣款账号"])
def test_the_original_amount_is_read_beside_what_is_no_money(beside):
    assert _money(_read([*ORIGINAL, beside], [OWN, "20240103", "出", "人民币", "100.00", "", OTHER, "转", ""])) == [("CNY", "100.00", "out")]


@pytest.mark.parametrize("other", ["156", "CNY", "人民币"])
def test_the_code_beside_another_spelling_of_the_yuan_is_asked_about(other):
    plan = _codes(("001", "10.00", ""), (other, "20.00", ""), beside="备注")
    assert _money(plan) == [("CNY", "20.00", "out")] and _open(plan) == [2]


@pytest.mark.parametrize("code", ["01", "001"])
def test_the_code_alone_counts_with_its_currency_open(code):
    plan = _codes((code, "10.00", ""), (code, "11.00", ""), beside="备注")
    assert [row["currency"] for row in plan["rows"]] == [code] * 2 and len(_asked(plan)) == 1 and not _held(plan)
    plan = _codes((code, "10.00", ""), ("美元", "20.00", ""), ("014", "30.00", ""), beside="备注")
    assert _money(plan) == [("USD", "20.00", "out")] and _open(plan) == [2, 4]


def test_the_code_proved_on_one_row_is_the_yuan_throughout():
    assert _money(_codes(("001", "10.00", "10.00"), ("001", "20.00", ""))) == [("CNY", "10.00", "out"), ("CNY", "20.00", "out")]


def test_the_name_of_the_currency_proves_the_code_beside_other_numbers():
    plan = _codes(("01", "10.00", "人民币"), ("14", "20.00", "美元"), ("01", "30.00", "人民币"), beside="币种名称")
    assert [(row["currency"], str(row["amount"])) for row in plan["rows"] if row["amount"] != 20] == [("CNY", "10.00"), ("CNY", "30.00")]
    plan = _codes(("01", "10.00", "人民币"), ("14", "20.00", "美元"), ("01", "30.00", "美元"), beside="币种名称")
    # Each row that names its currency is in it; the code itself stands for none.
    assert [(row["currency"], str(row["amount"])) for row in plan["rows"]] == [("CNY", "10.00"), ("USD", "20.00"), ("USD", "30.00")]


@pytest.mark.parametrize("ends", [("付方帐户编号", "收方帐户编号"), ("付款账号", "收款账号")])
def test_a_payment_on_nobody_s_account_is_not_counted(ends):
    """Two names say who paid whom; without an account a missing name leaves an end to nobody."""
    head = ["交易时间", *ends, "付款人名称", "收款人名称", "交易金额", "币种"]
    row = ["2024-01-03 10:00:00", OWN, OTHER, "甲", "乙", "10.00", "人民币"]
    named, *wanting = [[row[0], "", "-", *names, *row[5:]] for names in (("甲", "乙"), ("甲", ""), ("甲", "-"), ("无", "乙"))]
    plan = _read(head, row, named, *wanting)
    assert len(plan["rows"]) == 2 and _held(plan) == [(line, "missing_identity") for line in (4, 5, 6)]


@pytest.mark.parametrize("more, cells", [(["入账金额", "入账币种"], ["72.00", "XX"]), (["入账金额"], ["USD72"]), (["入账金额", "记账金额"], ["72.00", "72.00"])])
@pytest.mark.parametrize("above", ["", "币种：美元"])
def test_a_booked_amount_nobody_can_read_leaves_the_currency_open(more, cells, above):
    head = [*HEAD, *more]
    row = ["2024-01-03 10:00:00", OWN, OTHER, "出", "01", "10.00", *cells]
    plan = _read(*([[above, *[""] * (len(head) - 1)]] if above else []), head, row)
    # What was booked counts in the currency its cell writes, else the row as its own two cells write it: neither is known.
    [counted] = plan["rows"]
    assert (str(counted["amount"]), counted["currency"]) == (("72.00", "XX") if cells == ["72.00", "XX"] else ("10.00", "01"))
    assert table_amount_sign.QUESTION in plan["records"][-1]["details"]


@pytest.mark.parametrize("above", ["币种：美元", "美元账户交易明细"])
def test_a_row_with_a_booked_amount_beside_never_counts_the_amount_of_the_code_nobody_can_read(above):
    row = ["2024-01-03 10:00:00", OWN, OTHER, "出", "01", "10.00", "72.00"]
    for plan in (_read([above, *[""] * 6], [*HEAD, "入账金额"], row), _read([above, *[""] * 7], [*HEAD, "入账金额", "入账币种"], [*row, "人民币"])):
        assert {str(row["amount"]) for row in plan["rows"]} <= {"72.00"}


@pytest.mark.parametrize("above", [["账号：" + OWN, "币种：美元"], ["美元账户交易明细", ""], ["币种：美元", ""]])
@pytest.mark.parametrize("code", ["001", "XYZ"])
def test_a_foreign_heading_still_keeps_the_code_from_the_yuan(above, code):
    """The row counts with its code as written."""
    rows = [[*above, *[""] * 4], HEAD, ["2024-01-03 10:00:00", OWN, OTHER, "出", code, "10.00"]]
    plan = _read(*rows)
    assert _money(plan) == [] and not _held(plan) and [row["currency"] for row in plan["rows"]] == [code]
    assert any({"currency_question", "amount_sign_question"} & set(record["details"]) for record in plan["records"])


def _asked(plan):
    return [record["source_row"] for record in plan["records"] if "amount_sign_question" in record["details"]]


def _statuses(*values, notes=()):
    return _read([*HEAD, "交易状态"], *[[f"2024-01-{day:02d} 10:00:00", OWN, OTHER, "出", "人民币", "10.00", value]
                                    for day, value in enumerate(values, 3)], *notes)


def test_an_unexplained_status_code_counts_as_a_blank_one():
    assert _money(_statuses("I", "A", "")) == [("CNY", "10.00", "out")] * 3
    plan = _statuses("I", "失败", "F", "X")
    # Without a balance to look at, the codes explained nowhere ask once for the table.
    assert _asked(plan) == [2, 4, 5] and len(plan["rows"]) == 3
    assert _asked(_statuses("I", "A", "A")) == [2]


@pytest.mark.parametrize("more,currency,fields", [((), "001", ["currency", "status"]), (("入账金额", "入账币种"), "人民币", ["status"]),
                                                   (("入账金额", "入账币种"), "001", ["status"])])
def test_the_question_of_the_codes_is_not_lost_beside_another(more, currency, fields):
    rows = [[f"2024-01-0{day} 10:00:00", OWN, OTHER, "出", currency, "10.00", "I", *(("10.00", "人民币") if more else ())] for day in (3, 4, 5)]
    plan = _read([*HEAD, "交易状态", *more], *rows)
    asked = [json.loads(record["details"][table_amount_sign.QUESTION])["field"] for record in plan["records"]
             if table_amount_sign.QUESTION in record["details"]]
    assert len(plan["rows"]) == 3 and asked == fields


@pytest.mark.parametrize("note,asked", [
    ("I：失败，A：成功", []), ("A 表示交易成功 I 表示交易失败", []), ("说明：I-已撤销", [3]), ("I为未入账", [3]), ("“I”表示失败", [3]), ("Ｉ：失败", [3]), ("I: failed", [3])])
def test_a_code_the_source_says_has_failed_moves_nothing(note, asked):
    """Since v25 a legend line is taken at its word: I books nothing, A asks where the line leaves it out."""
    plan = _statuses("I", "A", notes=[[note, *[""] * 6]])
    assert [record["reason_code"] for record in plan["records"] if record["source_row"] == 2] == ["failed_transaction"]
    assert len(plan["rows"]) == 1 and _asked(plan) == asked


@pytest.mark.parametrize("note", ["I：退回", "I、A分别表示失败、成功", "A=Active I=Inactive", "失败(I)", "I 待处理；A 完成", "I Inactive A Active"])
def test_a_status_code_the_source_explains_is_not_read_as_blank(note):
    assert _asked(_statuses("I", "A", notes=[[note, *[""] * 6]])) == [2, 3]


@pytest.mark.parametrize("notes", [[["交易状态", "I", "失败", "x"]], [["状态说明", "I", "失败", "A", "成功"]], [["失败", "I"]], [["I", "A"], ["失败", "成功"]]])
def test_a_list_of_codes_explains_them(notes):
    assert _asked(_statuses("I", "A", notes=[[*note, *[""] * (7 - len(note))] for note in notes])) == [2, 3]


def test_a_remark_that_only_contains_the_letter_explains_nothing():
    assert not table_status.explains_codes(["中国A股", "A公司", "VISA 成功", "A座", "计划A已处理", "", None])


@pytest.mark.parametrize("names,booked", [
    (("001", "美元"), []), (("001", "美金户"), []), (("001", "人民币"), [("CNY", "10.00", "out")]),
    # What the table shows the code to be holds for its rows without a name too, whatever other codes it writes.
    (("001", "美元", "002", "人民币", "001", ""), None), (("01", "美元", "001", "人民币", "01", ""), None),
    (("001", "美金户", "001", ""), [])])
def test_a_currency_named_beside_the_code_is_what_it_means(names, booked):
    rows = [[f"2024-01-{day:02d} 10:00:00", OWN, OTHER, "出", code, "10.00", "10.00", name]
            for day, (code, name) in enumerate(zip(names[::2], names[1::2]), 3)]
    plan = _read([*HEAD, "人民币金额", "币种名称"], *rows)
    if booked is None:
        def yuan(plan):
            return {row["trade_time"].day for row in plan["rows"] if row["currency"] == "CNY"}
        assert yuan(plan) <= {4}
        assert yuan(_read([*HEAD, "币种名称"], *[[*row[:6], row[7]] for row in rows])) <= {4}
    else:
        assert _money(plan) == booked


def test_a_row_whose_balance_did_not_move_is_held_whatever_its_status_code():
    rows = [["2024-01-03 10:00:00", OWN, OTHER, "进", "人民币", "100.00", "100.00", "A"],
            ["2024-01-04 10:00:00", OWN, OTHER, "出", "人民币", "20.00", "100.00", "I"],
            ["2024-01-05 10:00:00", OWN, OTHER, "出", "人民币", "10.00", "90.00", "A"]]
    plan = _read([*HEAD, "余额", "交易状态"], *rows)
    assert _held(plan) == [(3, "unknown_status")] and _asked(plan) == [3]
    assert _money(plan) == [("CNY", "100.00", "in"), ("CNY", "10.00", "out")]


@pytest.mark.parametrize("heading, value", [("人民币余额", "72.00"), ("人民币手续费", "0.50"), ("手续费(人民币)", "0.50"), ("人民币汇率", "7.20"),
                                            ("人民币账号", "72"), ("人民币户", "72"), ("人民币入账日期", "20240105")])
def test_what_is_no_yuan_amount_denies_nothing(heading, value):
    """Nor does it prove anything: the row counts, its code as written."""
    plan = _codes(("001", "10.00", value), beside=heading)
    assert [(row["currency"], str(row["amount"])) for row in plan["rows"]] == [("001", "10.00")] and _open(plan) == [2]


@pytest.mark.parametrize("heading", ["账户人民币", "账户本位币", "入账日人民币", "本行人民币", "按汇率人民币", "人民币金额含手续费", "人民币金额不含费",
                                     "折算人民币-入账日", "人民币入账户", "人民币金额/汇率", "人民币金额(含渠道费)", "渠道人民币金额"])
def test_an_amount_under_a_label_still_denies_the_code(heading):
    assert _money(_codes(("001", "10.00", "72.00"), beside=heading)) == []


@pytest.mark.parametrize("heading", ["人民币余额", "折人民币余额", "余额折人民币", "余额(折人民币)", "账户余额折算人民币",
                                     "外币折人民币余额", "美元折人民币余额", "人民币余额(美元折算)", "外币余额(折人民币)", "余额(美元折人民币)"])
def test_a_yuan_balance_denies_the_code_only_where_it_differs(heading):
    def read(*yuan):
        return _money(_read([*HEAD, "余额", heading], *[
            [f"2024-01-{day:02d} 10:00:00", OWN, OTHER, "出", "001", amount, balance, beside]
            for day, amount, balance, beside in zip((3, 4), ("10.00", "20.00"), ("90.00", "70.00"), yuan)]))
    assert read("90.00", "70.00") == [("CNY", "10.00", "out"), ("CNY", "20.00", "out")]
    assert read("648.00", "504.00") == read("648.00", "") == read("648.00元", "504.00CR") == []
    assert read("￥648.00", "￥504.00") == read("RMB648.00", "人民币504.00") == []


def test_a_remark_says_nothing_of_the_code():
    plan = _read([*HEAD, "余额", "人民币余额", "人民币备注"],
                 ["2024-01-03 10:00:00", OWN, OTHER, "出", "001", "10.00", "90.00", "648.00", ""],
                 ["2024-01-04 10:00:00", OWN, OTHER, "出", "001", "20.00", "70.00", "", "付20.00"])
    assert _money(plan) == []
    assert _open(_codes(("001", "10.00", "第1期"), beside="人民币备注")) == [2]


@pytest.mark.parametrize("heading", ["外币折人民币余额", "外币余额(折人民币)"])
def test_two_yuan_balances_do_not_vouch_for_each_other(heading):
    plan = _read([*HEAD, "余额", heading, "人民币余额"], ["2024-01-03 10:00:00", OWN, OTHER, "出", "001", "10.00", "90.00", "648.00", "648.00"])
    assert _money(plan) == [] and _open(plan) == [2]


@pytest.mark.parametrize("heading", ["账面余额", "当前余额", "折算余额(美元)"])
def test_another_balance_beside_equal_ones_denies_nothing(heading):
    plan = _read([*HEAD, "余额", heading, "人民币余额"], ["2024-01-03 10:00:00", OWN, OTHER, "出", "001", "10.00", "90.00", "85.00", "90.00"])
    assert _money(plan) == [("CNY", "10.00", "out")]


@pytest.mark.parametrize("heading", ["余额", "原币余额", "外币余额", "当前余额", "账户结余", "账户结存"])
def test_an_account_emptied_reads_as_its_other_rows(heading):
    def read(*yuan):
        return _money(_read([*HEAD, heading, "可用余额", "人民币余额"], *[
            [f"2024-01-{day:02d} 10:00:00", OWN, OTHER, flag, "001", amount, balance, "1.00", beside]
            for day, flag, amount, balance, beside in zip((3, 4, 5), "进出进", ("100.00", "100.00", "50.00"), ("100.00", "0.00", "50.00"), yuan)]))
    assert read("720.00", "0.00", "360.00") == []
    assert [amount for _currency, amount, _way in read("100.00", "0.00", "50.00")] == ["100.00", "100.00", "50.00"]


@pytest.mark.parametrize("statuses", ["AAAAAA", "IIIIII", "AIAIIA"])
def test_a_balance_printed_as_nought_throughout_holds_no_row(statuses):
    rows = [[f"2024-01-{day:02d} 10:00:00", OWN, OTHER, "进" if day % 2 else "出", "人民币", f"{day}0.00", "0.00", status]
            for day, status in enumerate(statuses, 3)]
    assert len(_read([*HEAD, "余额", "交易状态"], *rows)["rows"]) == 6


def _returned(status):
    """An unbroken ledger in which money comes back under the payment's own flag now and then."""
    import datetime
    rows, balance, clock = [], 500000, datetime.datetime(2024, 1, 3, 9)

    def row(flag, amount, way):
        nonlocal balance, clock
        balance += amount * way
        clock += datetime.timedelta(seconds=40)
        rows.append([str(clock), OWN, OTHER, flag, "人民币", f"{amount / 100:.2f}", f"{balance / 100:.2f}", status])
    for number in range(40):
        row("进" if number % 3 == 0 else "出", 1000 + number * 137, 1 if number % 3 == 0 else -1)
        if number % 9 == 4:
            row("出", 1000 + number * 137, 1)
    return [(row["payer_account"], row["amount"]) for row in _read([*HEAD, "余额", "交易状态"], *rows)["rows"]]


def test_an_unexplained_code_reads_returned_money_as_a_success_does():
    read = _returned("成功")
    assert len(read) == 44 and sum(payer == OTHER for payer, _amount in read) == 18
    assert _returned("A") == _returned("I") == read


def test_the_version_before_reads_as_it_did():
    two = _read([*HEAD, "对方账号"], ["2024-01-03 10:00:00", OWN, OTHER, "出", "人民币", "10.00", "20010000000000000034"], version=12)
    assert _money(two) == [("CNY", "10.00", "out")]
    code = _read([*HEAD, "币种名称"], ["2024-01-03 10:00:00", OWN, OTHER, "出", "001", "10.00", "人民币"], version=12)
    assert _money(code) == [("CNY", "10.00", "out")]
    letters = [["2024-01-03 10:00:00", OWN, OTHER, "I", "人民币", "100.00", "100.00"], ["2024-01-04 10:00:00", OWN, OTHER, "O", "人民币", "30.00", "70.00"]]
    assert _money(_read([*HEAD, "余额"], *letters, version=12)) == [("CNY", "30.00", "out")]


def test_an_opening_bank_beside_the_payee_is_kept():
    head = ["账号", "交易时间", "借贷标志", "交易金额", "收款人账号", "收款人名称", "对方开户行"]
    [row] = _read(head, [OWN, "2024-01-03 10:00:00", "借", "10.00", OTHER, "甲", "合成行"])["rows"]
    assert (row["payee_account"], row["payee_bank"]) == (OTHER, "合成行")


def test_an_earlier_version_reads_none_of_these():
    assert _held(_read(HEAD, ["2020-01-02-03.04.05.123456", OWN, OTHER, "出", "人民币", "10.00"], version=12)) == [(2, "invalid_time")]


def _flags(*cells, head=None):
    return _read([*HEAD, "余额"], *[[f"2024-01-{day:02d} 10:00:00", OWN, OTHER, flag, "人民币", amount, balance]
                                  for day, (flag, amount, balance) in enumerate(cells, 3)])


def _sides(plan):
    return [(amount, side) for _currency, amount, side in _money(plan)]


def test_a_pair_of_i_and_o_says_in_and_out():
    assert _sides(_flags(("I", "100.00", ""), ("O", "30.00", ""), ("i", "5.00", ""))) == [("100.00", "in"), ("30.00", "out"), ("5.00", "in")]


def test_the_balances_overrule_an_i_or_o_and_mark_the_row():
    plan = _flags(("I", "80.00", "80.00"), ("I", "20.00", "100.00"), ("O", "30.00", "130.00"), ("I", "5.00", "135.00"), ("O", "35.00", "100.00"))
    assert _sides(plan) == [("80.00", "in"), ("20.00", "in"), ("30.00", "in"), ("5.00", "in"), ("35.00", "out")]
    assert [record["source_row"] for record in plan["records"] if "balance_chain_breakpoint" in record["details"]] == [4]


@pytest.mark.parametrize("others", [(), (("借", "20.00", ""), ("贷", "5.00", ""))])
def test_one_letter_alone_or_beside_other_words_waits_for_the_balances(others):
    plan = _flags(("O", "30.00", ""), *others)
    assert _held(plan) == [(2, "missing_direction")]
    assert all("amount_sign_question" in record["details"] for record in plan["records"] if record["disposition"] == "unresolved")
    assert _sides(_flags(("O", "30.00", "70.00"), ("O", "20.00", "50.00"), ("O", "5.00", "45.00"))) == [
        ("30.00", "out"), ("20.00", "out"), ("5.00", "out")]
    assert _sides(_flags(("O", "30.00", "70.00"), ("O", "20.00", "90.00"), ("O", "5.00", "95.00")))[1:] == [("20.00", "in"), ("5.00", "in")]


DEBT = [("O", "100.00", "100.00"), ("O", "30.00", "130.00"), ("I", "120.00", "10.00"), ("O", "5.00", "15.00"), ("O", "6.00", "21.00")]


def test_a_ledger_kept_by_what_is_owed_reads_the_letters_as_it_reads_the_words():
    words = [({"I": "进", "O": "出"}[flag], *rest) for flag, *rest in DEBT]
    assert _sides(_flags(*DEBT)) == _sides(_flags(*words)) and _held(_flags(*DEBT)) == _held(_flags(*words))
    assert ("30.00", "in") not in _sides(_flags(*DEBT))


def test_each_own_ledger_answers_for_its_own_letters():
    def row(day, own, flag, amount, balance):
        return [f"2024-01-{day:02d} 10:00:00", own, OTHER, flag, "人民币", amount, balance]
    debt = "30010000000000000042"
    plan = _read([*HEAD, "余额"], row(3, OWN, "I", "100.00", "100.00"), row(4, OWN, "O", "30.00", "70.00"), row(5, OWN, "I", "50.00", "120.00"),
                 row(6, OWN, "O", "7.00", "113.00"), row(7, debt, "O", "200.00", "200.00"), row(8, debt, "O", "33.00", "233.00"))
    assert [("out" if item["payer_account"] == debt else "in") for item in plan["rows"] if format(item["amount"], ".2f") == "33.00"] in ([], ["out"])
    # Paid beyond nothing, a balance written without its sign says no direction.
    plan = _flags(("I", "100.00", "100.00"), ("O", "30.00", "70.00"), ("I", "50.00", "120.00"), ("O", "20.00", "100.00"),
                  ("O", "300.00", "200.00"), ("O", "40.00", "240.00"))
    assert ("40.00", "in") not in _sides(plan)
    plan = _flags(("I", "100.00", "100.00"), ("O", "30.00", "70.00"), ("O", "70.00", "0.00"), ("O", "40.00", "40.00"),
                  ("I", "40.00", "0.00"), ("I", "10.00", "10.00"), ("O", "5.00", "5.00"))
    assert ("40.00", "in") not in _sides(plan)[:4] and ("40.00", "out") not in _sides(plan)[4:]


def test_a_letter_against_another_flag_column_is_held():
    head = [*HEAD, "借贷标志"]
    rows = [["2024-01-03 10:00:00", OWN, OTHER, flag, "人民币", amount, other]
            for flag, amount, other in (("I", "10.00", "贷"), ("O", "30.00", "贷"), ("O", "7.00", "借"))]
    assert _held(_read(head, *rows)) == [(3, "conflicting_direction")]
    assert _held(_read(head, *rows[1:])) == [(2, "conflicting_direction")]


def test_letters_the_source_turns_round_or_a_total_beside_them():
    assert _sides(_flags(("I", "10.00", ""), ("O", "30.00", ""))) == [("10.00", "in"), ("30.00", "out")]
    rows = [[*HEAD, "余额"], ["2024-01-03 10:00:00", OWN, OTHER, "I", "人民币", "10.00", ""],
            ["2024-01-04 10:00:00", OWN, OTHER, "O", "人民币", "30.00", ""]]
    assert _money(_read(*rows, ["I：借 O：贷", *[""] * 6])) == []
    for note in ("支出：I 收入：O", "支出(I)/收入(O)", "I：转出 O：转入", "I=D O=C", "入账标志：I-支出，O-收入", "收款 I支 O收",
                 "数据由系统录入，I：支出，O：收入", "in this statement I = debit, O = credit", "I、O分别表示支出、收入", "I：减少 O：增加"):
        assert _money(_read(*rows, [note, *[""] * 6])) == [], note
    for cells in (["收付标志", "I", "支出", "借方"], ["说明", "I：", "支出"], ["I=", "支出", "O=", "收入"]):
        assert _money(_read(*rows, [*cells, *[""] * (7 - len(cells))])) == [], cells
    for note in ("收入：I 支出：O", "I-收入 O-支出", "I：贷 O：借", "I/O", "收付标志：I-收入，O-支出", "收付标志 I收 O付",
                 "I、O分别表示收入、支出", "I类户转出", "收O型圈货款"):
        assert len(_money(_read(*rows, [note, *[""] * 6]))) == 2, note
    assert len(_money(_read(*rows, ["", "", "", "合计", "", "40.00", ""]))) == 2


@pytest.mark.parametrize("heading,other", [("原币币种", "美元"), ("入账额", "720.00"), ("清算额", "720.00"), ("等值", "720.00"), ("本币", "720.00"), ("折人民币", "720.00")])
def test_the_original_amount_beside_another_currency_or_amount_is_left_alone(heading, other):
    assert _money(_read([*ORIGINAL, heading], [OWN, "20240103", "出", "人民币", "100.00", "", OTHER, "转", other])) == []


@pytest.mark.parametrize("heading", ["折人民币", "折合人民币", "人民币", "RMB", "交易人民币金额", "本位币金额", "折算金额", "人民币金额"])
def test_every_yuan_amount_heading_proves_or_denies_the_code(heading):
    assert _money(_codes(("001", "10.00", "10.00"), ("156", "20.00", "20.00"), beside=heading)) == [
        ("CNY", "10.00", "out"), ("CNY", "20.00", "out")]
    plan = _codes(("001", "100.00", "710.00"), ("001", "20.00", "20.00"), beside=heading)
    assert _money(plan) == [("CNY", "20.00", "out")]
    # 人民币金额 is a heading of the amount itself: two amounts that differ leave the row out, and asked about.
    assert _held(plan) == [(2, "invalid_currency")] and any(
        "currency_question" in record["details"] for record in plan["records"] if record["source_row"] == 2) if heading == "人民币金额" else _open(plan) == [2]


def test_a_pair_of_letters_is_booked(client, make_case):
    rows = [[*HEAD, "余额"], ["2024-01-03 10:00:00", OWN, OTHER, "I", "人民币", "100.00", "100.00"],
            ["2024-01-04 10:00:00", OWN, OTHER, "O", "人民币", "30.00", "70.00"]]
    case = make_case("Synthetic letters")
    assert sorted(booked(client, case, preview(client, case, _csv(*rows), "标志.csv"))) == [("in", "100.00"), ("out", "30.00")]


def _stamps(heads, *cells):
    plan = _read([*heads, "本方账号", "对方账号", "收付标志", "交易金额"], [*cells, OWN, OTHER, "出", "10.00"])
    return [str(row["trade_time"]) for row in plan["rows"]] or [record["reason_code"] for record in plan["records"] if record["disposition"] == "unresolved"]


@pytest.mark.parametrize("day", ["20240105.", "20240105.0", "2024-01-05.", "20240105"])
@pytest.mark.parametrize("heading", ["交易日期", "交易时间"])
def test_a_dot_after_the_day_is_no_part_of_it(heading, day):
    assert _stamps([heading], day) == ["2024-01-05 00:00:00"]


@pytest.mark.parametrize("clock", ["5", "0", "24", "9:3", "25:61", "不详", "—", "无", "20240105"])
def test_a_clock_nobody_reads_leaves_the_day(clock):
    """The day counts, the clock is not guessed."""
    assert _stamps(["交易日期", "交易时间"], "2024-01-05", clock) == ["2024-01-05 00:00:00"]


@pytest.mark.parametrize("word", ["合计", "小计", "承前页", "期初", "作废", "失败", "已冲正", "次日", "30.00"])
def test_a_word_that_tells_what_the_row_is_leaves_it_held(word):
    assert _stamps(["交易日期", "交易时间"], "2024-01-05", word) == ["invalid_time"]


def _clocks(*pairs):
    plan = _read(["交易日期", "交易时间", "本方账号", "对方账号", "收付标志", "交易金额"],
                 *([day, clock, OWN, OTHER, "出", "10.00"] for day, clock in pairs))
    return [str(row["trade_time"])[:10] for row in plan["rows"]], [record["reason_code"] for record in plan["records"]
                                                                  if record["disposition"] == "unresolved"]


@pytest.mark.parametrize("cells, clocks", [
    (("093005000", "140240123", "000001999"), ("09:30:05", "14:02:40", "00:00:01")),
    (("09300500", "14024012", "20121015"), ("09:30:05", "14:02:40", "20:12:10")),
    (("0.3958912037", "0.34375", "0"), ("09:30:05", "08:15:00", "00:00:00"))])
def test_a_column_that_writes_every_clock_in_one_packed_form_is_read(cells, clocks):
    """To the thousandth, to the hundredth, or as a workbook's fraction of a day; what is below a second is not kept."""
    plan = _read(["交易日期", "交易时间", "本方账号", "对方账号", "收付标志", "交易金额"],
                 *(["2024-01-05", cell, OWN, OTHER, "出", f"{n}0.00"] for n, cell in enumerate(cells, 1)))
    assert [str(row["trade_time"]) for row in plan["rows"]] == [f"2024-01-05 {clock}" for clock in clocks]


@pytest.mark.parametrize("cells", [("093005000", "250000000"), ("093005000", "5"), ("0.3958912037", "0.12345"),
                                   ("0.3958912037", "7"), ("0.25", "0.50"), ("093005000", "09300500")])
def test_a_column_one_of_whose_cells_is_no_such_clock_keeps_its_days_and_invents_none(cells):
    plan = _read(["交易日期", "交易时间", "本方账号", "对方账号", "收付标志", "交易金额"],
                 *(["2024-01-05", cell, OWN, OTHER, "出", f"{n}0.00"] for n, cell in enumerate(cells, 1)))
    assert {str(row["trade_time"]) for row in plan["rows"]} <= {"2024-01-05 00:00:00"}


def _noted(*stamps):
    """The stamps a column of day and clock in one cell gives, and what each row says of its clock."""
    plan = _read(["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"],
                 *([stamp, OWN, OTHER, "出", f"{n}0.00"] for n, stamp in enumerate(stamps, 1)))
    notes = [json.loads(record["details"].get("table_structure_basis") or "{}").get("clock", "") for record in plan["records"]]
    return [str(row["trade_time"]) for row in plan["rows"]], notes


@pytest.mark.parametrize("cells", [("2024-01-05 093005000", "2024-01-06 140240123"), ("2024-01-05 09300500", "2024-01-06 14024012"),
                                   ("20240105 093005000", "20240106 140240000"), ("2024-01-05 0.3958912037", "2024-01-06 0.5851851852")])
def test_a_day_and_a_packed_clock_in_one_cell_are_read(cells):
    assert _noted(*cells) == (["2024-01-05 09:30:05", "2024-01-06 14:02:40"], ["", ""])


@pytest.mark.parametrize("cells, unread", [(("2024-01-05 093005000", "2024-01-06 993005000"), ("093005000", "993005000")),
                                           (("2024-01-05 093005000", "2024-01-06 14024012"), ("093005000", "14024012"))])
def test_a_clock_its_column_does_not_prove_leaves_the_day_and_says_so(cells, unread):
    stamps, notes = _noted(*cells)
    assert stamps == ["2024-01-05 00:00:00", "2024-01-06 00:00:00"]
    assert all(f"「{clock}」认不出" in note and "时刻不明" in note for clock, note in zip(unread, notes))


@pytest.mark.parametrize("cell", ["2024-01-05 09：30：05", "2024-01-05  09:30:05", "2024-01-05 093005", "2024-01-05 93005", "20240105093005.0",
                                  "2024-01-05\u300009:30:05", "2024-01-05 09:30: 05", "20240105 93005.000"])
def test_a_clock_in_another_spelling_behind_its_day_is_read(cell):
    assert _noted(cell) == (["2024-01-05 09:30:05"], [""])


@pytest.mark.parametrize("cell", ["09：30：05", "93005.0", "093005.000", "09: 30: 05", "０９:３０:０５"])
def test_a_clock_in_another_spelling_beside_its_day_is_read(cell):
    assert _stamps(["交易日期", "交易时间"], "2024-01-05", cell) == ["2024-01-05 09:30:05"]


@pytest.mark.parametrize("cell", ["12345.67", "996005.0", "2024-01-06 993005", "30.00"])
def test_a_figure_that_is_no_clock_is_never_made_one(cell):
    assert _stamps(["交易日期", "交易时间"], "2024-01-05", cell)[0] in ("2024-01-05 00:00:00", "invalid_time", "conflicting_time")


@pytest.mark.parametrize("heads, cells", [(["入账日期"], ["2024-01-05 09:30:05"]), (["入账日期", "入账时间"], ["2024-01-05", "09:30:05"]),
                                          (["记账时间"], ["2024-01-05 09:30:05"])])
def test_a_posting_clock_is_not_the_time_of_the_payment_and_the_row_says_so(heads, cells):
    """Maintainer ruling P1 of 2026-12-04: the day of a posting column is the day of the transaction, its clock is not."""
    plan = _read([*heads, "本方账号", "对方账号", "收付标志", "交易金额"], [*cells, OWN, OTHER, "出", "10.00"])
    [row], [record] = plan["rows"], plan["records"]
    assert str(row["trade_time"]) == "2024-01-05 00:00:00"
    assert "09:30:05" in json.loads(record["details"]["table_structure_basis"])["clock"]


def test_two_days_in_one_cell_name_no_day_and_a_written_midnight_says_nothing():
    assert _noted("2024-01-05 20240106", "2024-01-06 20240107") == ([], ["", ""])
    assert _noted("2024-01-05 00:00:00", "2024-01-06") == (["2024-01-05 00:00:00", "2024-01-06 00:00:00"], ["", ""])


def test_eight_figures_are_a_clock_to_the_hundredth_only_as_the_column_shows():
    assert _clocks(("20240105", "10203045"), ("20240106", "20121015")) == (["2024-01-05", "2024-01-06"], [])
    # Another day, however far off, or no day at all is not passed over.
    assert _clocks(("20240107", "20220107")) == ([], ["conflicting_time"])
    assert _clocks(("20240229", "20240230"))[0] == []
    # A column that also writes its rows' days holds days.
    assert _clocks(("20240105", "20240105"), ("20240106", "10203045")) == (["2024-01-05"], ["invalid_time"])


@pytest.mark.parametrize("stamp", ["2024-01-05 5", "2024-01-05 25:61", "20240105 7"])
def test_a_day_with_a_clock_nobody_reads_leaves_the_day(stamp):
    assert _stamps(["交易时间"], stamp) == ["2024-01-05 00:00:00"]


@pytest.mark.parametrize("cells, reason", [(("2024-01-05", "20240106"), "conflicting_time"), (("2024-13-05", "10:20:30"), "invalid_time"),
                                           (("20241305", "5"), "invalid_time"), (("2024-01-05", "2024-01-06 10:20"), "conflicting_time")])
def test_another_day_or_no_day_is_not_passed_over(cells, reason):
    assert _stamps(["交易日期", "交易时间"], *cells) == [reason]


@pytest.mark.parametrize("clock, read", [("93015", "09:30:15"), ("093015", "09:30:15"), ("9:30", "09:30:00")])
def test_a_clock_that_reads_is_kept(clock, read):
    assert _stamps(["交易日期", "交易时间"], "20240105", clock) == [f"2024-01-05 {read}"]


@pytest.mark.parametrize("heads", [("交易时间", "交易日期时间"), ("交易日期", "交易时间")])
def test_a_time_to_the_second_goes_before_the_same_to_the_minute(heads):
    fine, coarse = "2024-01-05 10:20:30", "2024-01-05 10:20"
    assert _stamps(heads, fine, coarse) == _stamps(heads, coarse, fine) == [fine]
    assert _stamps(heads, fine, "2024-01-05 10:21") == _stamps(heads, fine, "2024-01-06 10:20") == ["conflicting_time"]


def test_a_minute_beside_its_seconds_and_the_day():
    assert _stamps(["交易日期", "交易时间", "交易时分秒"], "2024-01-05", "10:20", "10:20:30") == ["2024-01-05 10:20:30"]
    assert _stamps(["交易日期", "交易时间", "交易时分秒"], "2024-01-05", "10:21", "10:20:30") == ["conflicting_time"]


@pytest.mark.parametrize("payer, payee", [("付款账户账号", "收款账户账号"), ("付款账户卡号", "收款账户卡号"), ("付款方账户账号", "收款方账户账号")])
def test_the_accounts_of_payer_and_payee_are_read(payer, payee):
    [row] = _read(["交易时间", payer, "付款账户户名", payee, "收款账户户名", "交易金额"],
                  ["2024-01-05 10:00:00", OWN, "甲", OTHER, "乙", "10.00"])["rows"]
    assert (row["payer_account"], row["payer_name"], row["payee_account"], row["payee_name"]) == (OWN, "甲", OTHER, "乙")


def test_the_original_amount_beside_the_name_of_its_currency():
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "原币金额", "货币名称"]
    [row] = _read(head, ["2024-01-05 10:00:00", OWN, OTHER, "出", "10.00", "人民币元"])["rows"]
    assert (str(row["amount"]), row["currency"]) == ("10.00", "CNY")
    [row] = _read(head, ["2024-01-05 10:00:00", OWN, OTHER, "出", "10.00", "美元"])["rows"]
    assert row["currency"] == "USD"


REPORT = ["交易日期", "账号", "户名", "资金收付标志", "交易金额", "交易金额折人民币", "交易金额折美元", "币种", "交易对手账号", "涉外收支交易分类与代码"]


def _report(*codes, head=REPORT, note=None, undated=None, above=()):
    rows = [["20240105", OWN, "甲", code, f"{place}0.00", f"{place}0.00", "1.40", "CNY", OTHER, "", ""][:len(head)]
            for place, code in enumerate(codes, 1)]
    if undated:
        rows.append(["", OWN, "甲", undated, "1.00", "1.00", "0.10", "CNY", OTHER, ""])
    plan = _read(*([[*above, *[""] * (len(head) - len(above))]] if above else []), head, *rows, *([[note, *[""] * (len(head) - 1)]] if note else []))
    return [("in" if row["payee_account"] == OWN else "out", str(row["amount"])) for row in plan["rows"]]


def test_a_transaction_report_writes_01_received_and_02_paid():
    """《银行业金融机构反洗钱现场检查数据接口规范（试行）》, table 15, field TSDR."""
    assert _report("02", "01", "01") == [("out", "10.00"), ("in", "20.00"), ("in", "30.00")]
    assert _report("01") == [("in", "10.00")]
    assert _report("02", "01", note="资金收付标志：01-收，02-付") == [("out", "10.00"), ("in", "20.00")]
    assert _report("02", "01", note="01、02分别表示收、付") == _report("02", "01", note="01-资金收入，02-资金付出") == [("out", "10.00"), ("in", "20.00")]
    assert _report("02", "01", undated="03") == [("out", "10.00"), ("in", "20.00")]


@pytest.mark.parametrize("note", ["01付 02收", "资金收付标志：01-资金付出，02-资金收入", "1-付 2-收", "01=转出，02=转入", "01-汇出 02-汇入",
                                  "01、02分别表示付、收", "付-01 收-02", "01-取款，02-存款", "01：往账 02：来账", "01表示扣款，02表示增加",
                                  "01-减少 02-增加", "01=OUT 02=IN", "01-Debit，02-Credit", "01-提现，02-充值", "01:消费 02:退款",
                                  "01 withdrawal 02 deposit", "01:paid 02:received", "01：负 02：正", "付01收02", "付款用01，收款用02", "01.付 02.收", "1=负，2=正",
                                  "（01）付 （02）收", "01→付 02→收", "01/付 02/收", "付、收分别为01、02", "01/02 付/收", "01、02依次为付、收", "付款方：01 收款方：02",
                                  "付款时填01，收款时填02", "支出类01 收入类02", "01:客户付款", "1付出 2收到", "付款标志为01，收款标志为02", "提现:01 充值:02", "页码：1/2 付01收02",
                                  "01 行内付款 02 行内收款", "01个人付款 02个人收款", "01号付款 02号收款", "编号01付款 编号02收款", "客服电话95588123 01-提现 02-充值",
                                  "说明：1.01表示付款 2.02表示收款", "01:02=付:收", "01-收费 02-付息"])
def test_a_source_that_says_otherwise_of_the_codes_is_not_read_so(note):
    assert _report("02", "01", note=note) == []


@pytest.mark.parametrize("note", ["第 1 页 存款明细", "共 1 页 存单", "说明：2、本表仅含存款账户", "打印柜员 01 存款中心", "附件01：流水明细", "共2笔，收入1笔",
                                  "01 收 02 付", "01.收 02.付", "（01）收（02）付",
                                  "打印时间：2024-01-05 14:30:02", "打印时间：14:30:02", "打印日期：2024-01-05 打印时间：14:30:02", "打印时间：14时30分02秒",
                                  "打印时间：2024-01-05T10:01:02", "打印时间：20240105 09:02", "打印日期：20240105 打印时间：09:01",
                                  "报告编号：2024-0001", "操作员：01", "报告日期：2024-01-02 收入合计", "01月至02月 支出合计"])
def test_a_number_that_is_no_code_leaves_the_codes_as_the_report_means_them(note):
    assert _report("02", "01", note=note) == [("out", "10.00"), ("in", "20.00")]


@pytest.mark.parametrize("cells", [["导出日期", "20240105", "01-消费 02-退款"], ["报告编号", "20240105001", "说明", "01-消费 02-退款"],
                                   ["代码", "01", "含义", "行内付款"]])
def test_a_note_in_cells_beside_a_date_or_a_number_is_a_note(cells):
    assert _report("02", "01", above=cells) == [] and _report("02", "01", above=[*cells[:-1], "合成"] if cells[0] != "代码" else ["合成"]) != []


@pytest.mark.parametrize("heading", ["资 金 收 付 标 志", "资金收\n付标志", "资金收 付标志"])
def test_a_heading_written_apart_is_read_with_its_note(heading):
    head = [heading if name == "资金收付标志" else name for name in REPORT]
    assert _report("02", "01", head=head) == [("out", "10.00"), ("in", "20.00")]
    assert _report("02", "01", head=head, note="说明：01付款，02收款") == []


def test_codes_listed_one_to_a_row_are_read_together():
    def turns(rows):
        return table_amount_sign.turns_report_codes([row.split("|") for row in rows])
    assert turns(["01 提现", "02 充值"]) and turns(["01 付", "02 收"])
    assert turns(["代码 01 含义 付款", "代码 02 含义 收款"]) and turns(["01 02", "付 收"]) and turns([OWN + " 01付 02收"])
    assert not turns(["01 收", "02 付"]) and not turns(["合计|01|人民币|3.00", "合计|02|人民币|4.00"]) and not turns(["1 甲 个人存款账户"])


@pytest.mark.parametrize("codes, options", [
    (("02", "01"), {"head": REPORT[:-1]}), (("02", "01"), {"head": [name.replace("资金收付", "收付") for name in REPORT]}),
    (("02", "03"), {}), (("1", "2"), {}), (("02", "01"), {"note": "01付 02收"}), (("02", "01"), {"head": [*REPORT, "余额"]})])
def test_the_codes_of_any_other_table_are_not_read_so(codes, options):
    assert _report(*codes, **options) == []


def _flagged(heading, flags, balances=None):
    head = ["交易时间", "本方账号", "对方账号", heading, "交易金额", *(["余额"] if balances else [])]
    return head, *([f"2024-01-0{day} 10:00:00", OWN, OTHER, flag, amount, *([balances[day - 1]] if balances else [])]
                   for day, (flag, amount) in enumerate(zip(flags, ("10.00", "20.00", "30.00", "5.00")), 1))


@pytest.mark.parametrize("balances", (None, ("110.00", "90.00", "120.00", "115.00")))
@pytest.mark.parametrize("flags", (("C-收入", "D-支出", "C-收入", "D-支出"), ("C:收", "D:支", "C:收", "D:支"), ("收入", "支出", "收入", "支出")))
@pytest.mark.parametrize("heading", ("收入/支出", "支出/收入", "收/支", "收付标志", "借贷标志"))
def test_a_flag_that_writes_a_letter_and_its_word_says_the_side(heading, flags, balances):
    plan = _read(*_flagged(heading, flags, balances))
    assert _money(plan) == [("CNY", "10.00", "in"), ("CNY", "20.00", "out"), ("CNY", "30.00", "in"), ("CNY", "5.00", "out")]
    assert _held(plan) == [] and _asked(plan) == []


@pytest.mark.parametrize("heading", ("收入/支出", "收付标志"))
def test_a_flag_whose_letter_and_word_disagree_goes_by_the_balance_or_counts_and_asks(heading):
    flags = ("C-收入", "D-支出", "D-收入", "C-支出")
    # The balances say in, then out: the word was right and nothing is open.
    plan = _read(*_flagged(heading, flags, ("110.00", "90.00", "120.00", "115.00")))
    assert _money(plan) == [("CNY", "10.00", "in"), ("CNY", "20.00", "out"), ("CNY", "30.00", "in"), ("CNY", "5.00", "out")]
    assert _held(plan) == [] and _asked(plan) == []
    # They say the other way round: the letter was.
    plan = _read(*_flagged(heading, flags, ("110.00", "90.00", "60.00", "65.00")))
    assert _money(plan)[2:] == [("CNY", "30.00", "out"), ("CNY", "5.00", "in")] and _held(plan) == []
    # No balance: counted by the word, and each such row asks which way.
    plan = _read(*_flagged(heading, flags))
    assert _money(plan)[2:] == [("CNY", "30.00", "in"), ("CNY", "5.00", "out")] and _held(plan) == []
    questions = [json.loads(record["details"][table_amount_sign.QUESTION]) for record in plan["records"]
                 if table_amount_sign.QUESTION in record["details"]]
    assert [(item["field"], item["candidates"], item["reason"]) for item in questions] == [
        ("direction", ["in", "out"], table_amount_sign.OPPOSED_FLAG_REASON)] * 2


@pytest.mark.parametrize("flag,moved,before,after", (("D-收入", "out", "100.00", "90.00"), ("C-支出", "in", "500.00", "510.00"),
                                                     ("D-收入", "in", "100.00", "110.00")))
@pytest.mark.parametrize("names", (("交易前余额", "交易后余额"), ("交易前余额", "余额"), ("交易前余额", "交易余额")))
def test_the_balances_a_row_writes_on_both_sides_decide_a_flag_that_disagrees_with_itself(names, flag, moved, before, after):
    plan = _read(["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", *names],
                 ["2024-01-01 10:00:00", OWN, OTHER, flag, "10.00", before, after])
    assert _money(plan) == [("CNY", "10.00", moved)]
    [question] = [json.loads(record["details"][table_amount_sign.QUESTION]) for record in plan["records"]
                  if table_amount_sign.QUESTION in record["details"]]
    assert question["reason"] == table_amount_sign.OPPOSED_BALANCE_REASON


@pytest.mark.parametrize("title", ("信用卡账单", "贷记卡账户明细", "贷款账户明细", None))
def test_the_balances_of_what_is_owed_never_turn_a_flag_unasked(title):
    for flag, before, after in (("D-收入", "100.00", "110.00"), ("C-支出", "110.00", "100.00")):
        plan = _read(*([[title]] if title else []), ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易前余额", "交易后余额"],
                     ["2024-01-01 10:00:00", OWN, OTHER, flag, "10.00", before, after])
        [record] = [record for record in plan["records"] if record["disposition"] == "accepted"]
        assert table_amount_sign.QUESTION in record["details"]
        if title == "信用卡账单":
            assert _money(plan) == [("CNY", "10.00", "out" if flag == "D-收入" else "in")]


def test_an_either_way_heading_over_money_is_no_flag_and_one_bad_cell_holds_its_own_row():
    plan = _read(*_flagged("收入/支出", ("10.00", "-20.00", "30.00", "-5.00")))
    assert plan["rows"] == [] and len(_held(plan)) == 4
    # An unknown word or a figure leaves its own row alone.
    for flag in ("不计收支", "3", "30.00"):
        plan = _read(*_flagged("收入/支出", ("C-收入", "D-支出", flag, "D-支出")))
        assert [money[1:] for money in _money(plan)] == [("10.00", "in"), ("20.00", "out"), ("5.00", "out")] and len(_held(plan)) == 1
    plan = _read(*_flagged("收入/支出", ("30.00", "5.00", "30.00", "D-支出")))
    assert [money[1:] for money in _money(plan)] == [("5.00", "out")] and len(_held(plan)) == 3
    plan = _read(*_flagged("收入/支出", ("1-收入", "2-支出", "1-收入", "2-支出")))
    assert [money[2] for money in _money(plan)] == ["in", "out", "in", "out"] and _held(plan) == []
    # As before F91 where an earlier version is replayed.
    assert _read(*_flagged("收入/支出", ("C-收入", "D-支出", "C-收入", "D-支出")), version=13)["rows"] == []


@pytest.mark.parametrize("suffix", ("csv", "xlsx"))
def test_an_either_way_heading_counts_through_the_api_and_again_after_a_new_preview(client, make_case, suffix):
    cid, rows = make_case("SYN either way"), _flagged("收入/支出", ("C-收入", "D-支出", "D-收入", "D-支出"))
    raw = _csv(*rows)
    if suffix == "xlsx":
        book, out = openpyxl.Workbook(), io.BytesIO()
        for row in rows:
            book.active.append(row)
        book.save(out)
        raw = out.getvalue()
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (f"synthetic.{suffix}", raw)}).raise_for_status().json()
    assert view["table_summary"]["accepted"] == 4
    path = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    again = client.post(path + "/preview", json={"mode": view["mode"], "mapping": view["mapping"]}).raise_for_status().json()
    assert again["table_summary"]["accepted"] == 4 and again["mapping"] == view["mapping"]
    assert complete(client, cid, again)["result"]["ok"] == 4
    flows = client.get(f"/api/v1/cases/{cid}/flows").raise_for_status().json()["items"]
    assert sorted((flow["amount"], flow["payer_account"] == OWN) for flow in flows) == [
        ("10.00", False), ("20.00", True), ("30.00", False), ("5.00", True)]
