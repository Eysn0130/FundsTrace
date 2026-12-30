"""A heading that names the payer for money in and the payee for money out is the other party's by its own words (2026-12-29)."""
import csv
import io

import pytest

from app import party_sides, table_import

OWN, SAID = "6200990000000000001", "收入时付款人账号/支出时收款人账号"


def read(heading, cells, flags=("收", "付", "收"), own=OWN):
    out = io.StringIO()
    csv.writer(out).writerows([["交易时间", "交易金额", "收付标志", "账号", heading], *(
        [f"2024-03-0{n + 1} 09:30:05", f"{n + 1}0.25", flag, own, cell] for n, (flag, cell) in enumerate(zip(flags, cells)))])
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")


CELLS = ["6000990000000000011", "6000990000000000012", "6000990000000000013"]


@pytest.mark.parametrize("heading", [
    SAID, "付款人账号(收入)/收款人账号(支出)", "進賬付款方卡號，出賬收款方卡號", "支出为收款方账号，收入为付款方账号", "来源账号(收)/去向账号(付)",
    "Payer account (incoming) / payee account (outgoing)", "收入付款人/支出收款人账号"])
def test_the_other_party_is_read_on_both_kinds_of_rows(heading):
    rows = read(heading, CELLS)["rows"]
    assert [(row["payer_account"], row["payee_account"]) for row in rows] == [(CELLS[0], OWN), (OWN, CELLS[1]), (CELLS[2], OWN)]


@pytest.mark.parametrize("heading", [
    "收入时收款人账号/支出时付款人账号",  # the holder's own account
    "收款人/付款人账号", "收入付款人账号", "收入付款人电话/支出收款人账号", "收入付款人名称/支出收款人名称", "收入担保人账号/支出收款人账号",
    "收入付款人账号/收入收款人账号", "payer account (incoming) / guarantor account (outgoing)", "", "收入/支出"])
def test_what_does_not_say_so_word_for_word_is_left_alone(heading):
    assert not party_sides.names_payer_and_payee(heading)


def test_a_column_that_writes_the_own_account_is_left_to_the_user():
    plan = read(SAID, [CELLS[0], OWN, CELLS[2]])
    assert "counter_account" not in plan["documents"][0]["mapping"]


def test_a_row_without_a_proved_direction_waits():
    plan = read(SAID, CELLS, flags=("收", "", "付"))
    assert [row["amount"] for row in plan["rows"]] == [table_import.Decimal("10.25"), table_import.Decimal("30.25")]
    assert [record["disposition"] for record in plan["records"]] == ["accepted", "unresolved", "accepted"]


@pytest.mark.parametrize("own", [
    "6200****0001", "6200-9900-0000-0000-001", "账号:6200990000000000001", "6200990000000000001-00001", "6200990000000000001 虚构本方",
    "62009900 00000000 001", "尾号0001", "6200…0001", "620099XXXXXXXXX0001", "****0001", "本方(6200990000000000001)", "620099000000000000100001"])
def test_the_own_account_in_any_writing_leaves_the_column_to_the_user_and_says_so(own):
    plan = read(SAID, [CELLS[0], own, CELLS[2]])
    assert "counter_account" not in plan["documents"][0]["mapping"]
    [column] = plan["documents"][0]["party_columns"]
    assert (column["column"], column["heading"]) == (5, SAID)
    assert len(plan["rows"]) == 3 and not any(row["payer_account"] and row["payee_account"] for row in plan["rows"])


@pytest.mark.parametrize("cell", ["6000****0011", "6000-9900-0000-0000-012", "账号:6000990000000000013", "尾号0012", "6200990000000000019", "620099****0002"])
def test_another_account_in_any_writing_is_the_other_party(cell):
    plan = read(SAID, [CELLS[0], cell, CELLS[2]])
    assert "counter_account" in plan["documents"][0]["mapping"] and "party_columns" not in plan["documents"][0]


@pytest.mark.parametrize("heads, cells", [
    ([SAID, "付款人账号(收入)/收款人账号(支出)"], [CELLS[0], CELLS[1]]), ([SAID, "对方账号"], [CELLS[0], CELLS[1]])], ids=["two such headings", "another party column"])
def test_beside_another_column_of_the_other_party_the_user_is_told(heads, cells):
    lines = [["交易时间", "交易金额", "收付标志", "账号", *heads], *([f"2024-03-0{n} 09:30:05", f"{n}0.25", "收", OWN, *cells] for n in (1, 2))]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert len(plan["rows"]) == 2 and plan["documents"][0]["party_columns"][0]["heading"] == SAID


def test_the_same_number_in_both_columns_tells_nothing_new():
    lines = [["交易时间", "交易金额", "收付标志", "账号", SAID, "对方账号"], *([f"2024-03-0{n} 09:30:05", f"{n}0.25", "收", OWN, CELLS[n], CELLS[n]] for n in (1, 2))]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert [row["payer_account"] for row in plan["rows"]] == CELLS[1:3] and "party_columns" not in plan["documents"][0]


@pytest.mark.parametrize("above", [f"账号：{OWN}", f"户名：虚构甲 账号：{OWN}"])
def test_an_own_account_above_the_table_is_told_from_the_other_party(above):
    lines = [[above], ["交易时间", "交易金额", "收付标志", SAID], *([f"2024-03-0{n} 09:30:05", f"{n}0.25", "收", CELLS[n]] for n in (1, 2))]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert [row["payer_account"] for row in plan["rows"]] == CELLS[1:3]
    lines[-1][-1] = OWN
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert len(plan["rows"]) == 2 and plan["documents"][0]["party_columns"] and "counter_account" not in plan["documents"][0]["mapping"]


@pytest.mark.parametrize("heading", ["收入时付款人账号/支出时收款人账号的交易行", "收入付款人账号/支出收款人账号交易", "收付款人账号", "付收款人账号",
                                     "收入时付款人账号的开户行/支出时收款人账号", "incoming payer account / outgoing payee account transactions"])
def test_the_account_is_the_last_word_of_such_a_heading(heading):
    assert not party_sides.names_payer_and_payee(heading)


READ = ["对方记账账号", "交易对方账卡号（对手方账号）", "交易对手本次完整账号", "该笔对方账号", "往来单位卡号", "彼端卡号", "对面账户号码", "对家账号", "交易对象账号", "转给或转自的账号", "账号(对方)", "對方完整賬號號碼",
        "对方开户账号", "counterpart_account", "Counterparty Bank Account No", "counterpartyAccountNo", "OTHER_PARTY_ACCT", "opposite card no.",
        "对方账号（完整）", "对方账号/卡号",
        "Counterparty A/C No.", "cpty_acct_no", "Other Party's Account Number", "Counterparty IBAN", "Counterparty (account number)",
        "Account of the other party", "Full account number of the counterparty"]
# Words no real table and no template of the administrator's writes there are left open, however likely they sound.
LEFT = ["对方账(卡)号", "交易对手支付账号", "对方结算账号", "對方戶口號碼", "被查询账户的对方账号", "客户交易对手账号", "流水中对方账号", "对方储蓄卡卡号", "Opposing account number",
        "对方收款卡号", "对方付款账号", "对方号码", "对端号码", "往来单位代码", "对方标识", "对方账户号码段", "往来账号",
        "实际对方账号", "对方实际账号", "对方资金账号", "对方客户账号", "付款对方账号", "收款对方账号", "对方账户交易号", "对方账号交易号码", "对方账户和交易号码", "客户账号/对方账号", "账号或对方账号", "客户及对方账号", "客户对方账号", "付款账号或对方账号", "非对方账号", "对方行号/账号",
        "对方账号开户行", "对方客户号/账号", "对方账号后四位", "对方银行及账号", "本方对方账号", "对应账号", "相关账号", "对方证券账号", "对方担保人账号", "收款人账号", "付款方账号", "对方编号",
        "Account and counterparty account", "counterparty account transaction no", "Counterparty bank no / account", "counterparty id account", "non counterparty account",
        "contra_account", "partner_account", "往来客户账号", "往来户账号", "账户对方", "交易账户对手", "账户的交易对手", "账号对方", "卡号 对手", "Account Counterparty", "account other party",
        "对方实际控制人账号", "对方代理人账号", "对方开户行账号", "对方(姓名)账号类型", "对方账号(我方)", "对方账号（本方账号）", "对方账号的备注", "account to counterparty", "", "对方", "对方对方", "账号账号"]


@pytest.mark.parametrize("heading", READ)
def test_a_heading_that_says_the_other_party_and_an_account_is_read(heading):
    assert party_sides.names_the_other_party(heading)
    plan = read(heading, CELLS)
    assert [(row["payer_account"], row["payee_account"]) for row in plan["rows"]] == [(CELLS[0], OWN), (OWN, CELLS[1]), (CELLS[2], OWN)]


@pytest.mark.parametrize("heading", LEFT)
def test_a_heading_with_a_word_nobody_can_place_is_left_to_the_user(heading):
    assert not party_sides.names_the_other_party(heading)


@pytest.mark.parametrize("own", ["6200****0001", "账号:6200990000000000001", "6200990000000000001"])
def test_the_own_account_in_such_a_column_leaves_it_to_the_user(own):
    plan = read("往来单位卡号", [CELLS[0], own, CELLS[2]])
    assert "counter_account" not in plan["documents"][0]["mapping"] and plan["documents"][0]["party_columns"][0]["column"] == 5
    assert len(plan["rows"]) == 3 and not any(row["payer_account"] and row["payee_account"] for row in plan["rows"])


def test_a_cell_that_is_no_number_stays_as_it_is_written_beside_the_numbers():
    """The heading fixes the column; what a cell writes is not made into an account."""
    plan = read("往来单位卡号", [CELLS[0], "备付金专户", ""])
    assert plan["rows"][0]["payer_account"] == CELLS[0] and "6000" not in str(plan["rows"][1]["payee_account"]) and plan["rows"][2]["payer_account"] == ""
    assert "counter_account" not in read("往来单位卡号", ["甲", "乙", "丙"])["documents"][0]["mapping"]
    mixed = read("往来单位卡号", [CELLS[0], CELLS[1] + " 虚构丙", CELLS[2]])["documents"][0]
    assert "counter_account" not in mixed["mapping"] and mixed["party_columns"][0]["heading"] == "往来单位卡号"


def test_two_such_columns_are_both_left_to_the_user():
    lines = [["交易时间", "交易金额", "收付标志", "账号", "往来单位卡号", "彼端账号"], *([f"2024-03-0{n} 09:30:05", f"{n}0.25", "收", OWN, CELLS[n], CELLS[0]] for n in (1, 2))]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert len(plan["rows"]) == 2 and [column["column"] for column in plan["documents"][0]["party_columns"]] == [5, 6]


def table(heads, rows, heading="交易对手卡号"):
    lines = [["交易时间", "交易金额", "收付标志", "账号", "户名", heading, *heads], *(
        [f"2024-03-0{n} 09:30:05", f"{n}0.25", "收" if n % 2 else "付", OWN, "虚构甲", *cells] for n, cells in enumerate(rows, 1))]
    return table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")


CARD = "6200880000000000777"


@pytest.mark.parametrize("heads, rows", [
    (["对方户名"], [[CARD, "虚构甲"], [CARD, "虚构甲"], [CARD, "虚构甲"]]),
    (["对方户名"], [[CARD, "虚构乙"], [CARD, "虚构丙"], [CARD, "虚构乙"]]),
    (["客户卡片"], [[CARD, CARD], [CARD, CARD], [CARD, CARD]]),
    (["附言"], [["虚构乙", "货款"], ["虚构丙", "货款"], [CARD, "货款"]]),
], ids=["the holder's name beside it", "several people beside one number", "another column repeats it", "names, not numbers"])
def test_a_column_that_may_hold_the_holders_own_card_is_left_to_the_user_whatever_its_heading(heads, rows):
    plan = table(heads, rows)
    assert len(plan["rows"]) == 3 and "counter_account" not in plan["documents"][0]["mapping"]
    assert plan["documents"][0]["party_columns"][0]["heading"] == "交易对手卡号"
    assert not any(CARD in (row["payer_account"], row["payee_account"]) for row in plan["rows"])


def test_one_transfer_to_oneself_among_others_does_not_hold_the_column_back():
    plan = table(["对方户名"], [[CELLS[0], "虚构乙"], [CARD, "虚构甲"], [CELLS[2], "虚构丙"]])
    assert [(row["payer_account"], row["payee_account"]) for row in plan["rows"]] == [(CELLS[0], OWN), (OWN, CARD), (CELLS[2], OWN)]


@pytest.mark.parametrize("heading", ["收付方账号", "收/付方账号", "收(付)款人账号", "收款人/付款人账号", "付款方账号/收款方账号", "来源/去向账号", "Payer/Payee Account No."])
def test_a_heading_that_names_payer_or_payee_is_suggested_and_never_read(heading):
    def column(plan):
        assert "counter_account" not in plan["documents"][0]["mapping"]
        assert not any(row["payer_account"] and row["payee_account"] for row in plan["rows"])
        found, = plan["documents"][0]["party_columns"]
        assert found["heading"] == heading and found["waiting"]
        return found.get("suggested")
    plan = read(heading, CELLS)
    assert column(plan) == {"use": "account", "numbers": 3} and len(plan["rows"]) == 3
    # The own account in the column, or one number alone, speaks against it or says nothing.
    assert column(read(heading, [CELLS[0], OWN, CELLS[2]])) is None and column(read(heading, [CELLS[0]] * 3)) is None


@pytest.mark.parametrize("heading", ["收付款账号", "收款人/收款方账号", "收款人账号", "收付方", "收付方名称", "收付方开户行账号", "收付方式"])
def test_one_side_or_none_is_no_such_heading(heading):
    assert not party_sides.names_either_side(heading)


@pytest.mark.parametrize("heading", [*READ, SAID, "对方单位账号", "对方账号", "对方卡号", "收付方账号", "往来信息", "对方资金账号"])
def test_a_table_reads_the_same_in_a_csv_and_in_a_workbook(heading):
    """An uploaded CSV may take the profile that tells accounts and cards apart; it must not drop what the heading says."""
    import openpyxl
    rows = [["交易时间", "交易金额", "收付标志", "账号", heading], *([f"2024-03-0{n} 09:30:05", f"{n}0.25", "收" if n % 2 else "付", OWN, cell]
                                                              for n, cell in enumerate(CELLS, 1))]
    text, book, held = io.StringIO(), openpyxl.Workbook(), io.BytesIO()
    csv.writer(text).writerows(rows)
    for row in rows:
        book.active.append(row)
    book.save(held)

    def parties(raw, suffix, **options):
        plan = table_import.parse(io.BytesIO(raw), suffix=suffix, _structure_reading=True, _amount_sign=True, _source_name="a" + suffix, **options)
        return [(row["payer_account"], row["payee_account"]) for row in plan["rows"]]
    assert parties(text.getvalue().encode(), ".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE, _auto_event_profile=True) == parties(held.getvalue(), ".xlsx")
