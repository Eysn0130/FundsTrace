"""The other party's account under a heading of no known meaning, told by heading and values together (F85). Synthetic."""
import csv
import io

import pytest

from app import table_import, table_structure_reading

HEAD = ["交易时间", "本方账号", "本方户名", "往来单位代码", "往来单位简称", "收付标志", "交易金额", "账户余额", "摘要", "交易流水号"]


def account(i):
    return f"62220000{i % 6:08d}"


def read(head=HEAD, value=account, name=lambda i: f"合成乙{i % 6}", rows=24, more=lambda i: (), version=True):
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
