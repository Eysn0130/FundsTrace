"""The other party's account under a heading of no known meaning, told by heading and values together (F85), as readings before
the 25th did. Later ones leave such a heading open: 对方号码 is a telephone in some exports. Synthetic."""
import csv
import io

import pytest

from app import table_import, table_structure_reading

HEAD = ["交易时间", "本方账号", "本方户名", "往来单位代码", "往来单位简称", "收付标志", "交易金额", "账户余额", "摘要", "交易流水号"]


def account(i):
    return f"62220000{i % 6:08d}"


def read(head=HEAD, value=account, name=lambda i: f"合成乙{i % 6}", rows=24, more=lambda i: (), version=24):
    out, balance = [head], 100000
    for i in range(rows):
        amount, side = 100 + i, "收" if i % 3 == 0 else "付"
        balance += amount if side == "收" else -amount
        out.append([f"2026-03-{i + 1:02d} 10:00:00", "6222000099990001", "合成甲", value(i), name(i), side, f"{amount}.00",
                    f"{balance}.00", "合成往来", f"SYN{i:05d}", *more(i)])
    text = io.StringIO()
    csv.writer(text).writerows(out)
    return table_import.parse(io.BytesIO(text.getvalue().encode()), _structure_reading=version, _source_name="syn.csv", suffix=".csv")


def counter(plan):
    return plan["mapping"].get("counter_account")


@pytest.mark.parametrize("heading", ["往来单位代码", "对方代码", "交易对手编码", "收付款方代码"])
def test_a_column_named_for_the_other_party_and_holding_accounts_is_its_account(heading):
    plan = read([*HEAD[:3], heading, *HEAD[4:]])
    assert counter(plan) == heading and len(plan["rows"]) == 24
    for i, row in enumerate(plan["rows"]):
        other, own = ("payer_account", "payee_account") if i % 3 == 0 else ("payee_account", "payer_account")
        assert (row[other], row[own]) == (account(i), "6222000099990001")
    [evidence] = [item for item in plan["mapping_evidence"] if item["field"] == "counter_account"]
    assert evidence["basis"] == table_structure_reading.PARTY_BASIS


@pytest.mark.parametrize("heading", ["往来单位代码", "对方代码", "交易对手编码", "收付款方代码", "对方号码", "对端号码", "对方编号", "对方标识"])
def test_a_heading_that_names_no_account_now_stays_open_whatever_its_values(heading):
    plan = read([*HEAD[:3], heading, *HEAD[4:]], version=True)
    assert not counter(plan) and len(plan["rows"]) == 24
    assert {row["payer_account"] or row["payee_account"] for row in plan["rows"]} == {"6222000099990001"}


@pytest.mark.parametrize("head, value, name", [
    # The two columns values alone took wrongly: identity numbers of the other party and of the opener.
    ([*HEAD[:3], "交易方证件号码", "交易方户名", *HEAD[5:]], lambda i: f"11010119900101{i % 6:03d}X", None),
    ([*HEAD[:3], "开户人证件号码", *HEAD[4:]], lambda i: f"11010119900101{i % 6:03d}X", None),
    # The heading speaks of the other party, the values are not accounts.
    (HEAD, lambda i: f"C{i % 6:03d}", None),
    (HEAD, lambda i: f"11010119900101{i % 6:03d}X", None),
    (HEAD, lambda i: f"1381234{i % 6:04d}", None),
    # The row's own account, one value only, or another name each time.
    (HEAD, lambda i: "6222000099990001", None),
    (HEAD, lambda i: account(0), None),
    (HEAD, lambda i: account(i % 3), lambda i: f"合成{'甲乙丙丁戊己庚辛'[i % 8]}{i}"),
    # The values are accounts, the heading does not say whose.
    ([*HEAD[:3], "单位代码", *HEAD[4:]], account, None), ([*HEAD[:3], "代码", *HEAD[4:]], account, None),
    ([*HEAD[:3], "列七", *HEAD[4:]], account, None), ([*HEAD[:3], "标识", *HEAD[4:]], account, None),
    ([*HEAD[:3], "对方流水号", *HEAD[4:]], account, None)])
def test_one_kind_of_evidence_alone_names_no_account(head, value, name):
    plan = read(head, value, name or (lambda i: f"合成乙{i % 6}"))
    assert counter(plan) != head[3]


def test_two_such_columns_choose_neither():
    plan = read([*HEAD, "对方编码"], more=lambda i: (account(i + 1),))
    assert not counter(plan)


def test_a_known_account_heading_stands():
    plan = read([*HEAD, "对方账号"], more=lambda i: (account(i + 1),))
    assert counter(plan) == "对方账号"


def test_an_original_read_by_the_earlier_version_reads_as_it_did():
    assert not counter(read(version=10))


def credit_code(i):
    """A unified social credit code whose check character holds."""
    chars = table_import._CREDIT_CODE
    body = f"9111000000000{i % 6:04d}"
    return (body + chars[-sum(chars.index(c) * pow(3, n, 31) for n, c in enumerate(body)) % 31]).upper()


@pytest.mark.parametrize("value", [
    credit_code, lambda i: f"1234567{i % 6}-X", lambda i: f"2000000{i % 6}", lambda i: f"6222****{i % 6:04d}"[:9]],
    ids=["credit code", "organisation code", "eight digits", "short mask"])
def test_company_numbers_and_supplier_codes_are_no_accounts(value):
    assert not counter(read(value=value))


@pytest.mark.parametrize("heading", ["对方商户号", "往来单位税号", "对方行号", "交易对手订单编号", "往来合同编号", "对方发票号码", "对方证件号码",
                                     "对方开户机构代码", "对方客户号"])
def test_a_heading_naming_another_number_of_the_party_is_not_its_account(heading):
    assert not counter(read([*HEAD[:3], heading, *HEAD[4:]]))


@pytest.mark.parametrize("extra", ["代码", "列十一", "备用编号"])
def test_another_open_column_of_accounts_leaves_the_choice_open(extra):
    assert not counter(read([*HEAD, extra], more=lambda i: (account(i + 1),)))
    # The same column with words in it is no contender.
    assert counter(read([*HEAD, extra], more=lambda i: ("合成",))) == "往来单位代码"


def test_a_number_new_with_every_row_is_an_order_number():
    assert not counter(read(value=lambda i: f"62220000{i:08d}"))


@pytest.mark.parametrize("write", [
    lambda text: text, lambda text: f"{text[:4]} {text[4:8]} {text[8:12]} {text[12:]}", lambda text: f"{text}-01",
    lambda text: f"{text[:6]}******{text[12:]}"], ids=["plain", "spaced", "sub-account", "masked"])
def test_a_number_shared_with_the_query_account_column_is_not_told(write):
    plan = read([*HEAD, "查询账号"], more=lambda i: (write(account(0)),))
    assert not counter(plan)


def test_the_query_account_of_the_own_side_leaves_the_party_told():
    plan = read([*HEAD, "查询账号"], more=lambda i: ("6222000099990001",))
    assert counter(plan) == "往来单位代码" and len(plan["rows"]) == 24
