"""The holder of an account and the subject of a bank's query: 主户名 is the one, 姓名(查询条件) only the other (v27)."""

import pytest

from app import db, queried_names
from test_cross_source_support import register
from test_import_balance_rule import preview

OWN, OTHER = "6200990000000000001", "6000990000000000011"
HEAD = "交易卡号,交易账号,交易时间,借贷标志,交易金额,交易余额,交易对方账号,交易对方名称"


def table(rows, names="姓名(查询条件)"):
    return (f"{names},{HEAD}\n" + "".join(f"{row}\n" for row in rows)).encode()


def row(names, day, flag, amount, balance, own=OWN, other=OTHER, party="合成乙"):
    return f"{names},{own},{own},2024-03-{day:02d} 09:30:05,{flag},{amount},{balance},{other},{party}"


ROWS = [("贷", "100.00", "1100.00"), ("借", "40.00", "1060.00"), ("贷", "15.50", "1075.50"), ("借", "7.25", "1068.25")]


def imported(client, case, raw, name="synthetic.csv"):
    register(client, case, (name, raw))
    return client.get(f"/api/v1/cases/{case}/flows").json()["items"]


def ends(items):
    return {(item["payer_name"], item["payee_name"], item["payer_queried_name"], item["payee_queried_name"]) for item in items}


def test_main_holder_is_the_holder_of_the_own_account(client, make_case):
    items = imported(client, make_case(), table([row("合成甲", n + 1, *item) for n, item in enumerate(ROWS)], "主户名"))
    assert ends(items) == {("合成乙", "合成甲", "", ""), ("合成甲", "合成乙", "", "")}


@pytest.mark.parametrize("names", ("主户名,账户名称", "主户名,姓名(查询条件)"))
def test_main_holder_against_another_own_name_names_nobody(client, make_case, names):
    view = preview(client, make_case(), table([row("合成甲,合成丁", n + 1, *item) for n, item in enumerate(ROWS)], names))
    assert view["table_summary"]["accepted"] == 4
    assert all("合成甲" not in (item["self_name"], item["payer_name"], item["payee_name"]) for item in view["preview"])


@pytest.mark.parametrize("heading", ("姓名(查询条件)", "企业名称(查询条件)"))
def test_the_subject_of_a_query_is_shown_and_is_no_holder(client, make_case, heading):
    case = make_case()
    items = imported(client, case, table([row("合成甲", n + 1, *item) for n, item in enumerate(ROWS)], heading))
    assert ends(items) == {("合成乙", "", "", "合成甲"), ("", "合成乙", "合成甲", "")}
    assert {item["self_name"] for item in items} == {""}
    assert db.q_raw("select count(*) n from flows where case_id=? and '合成甲' in (self_name,payer_name,payee_name)", [int(case)])[0]["n"] == 0
    legacy = client.get("/api/flows", params={"case_id": case, "name": "合成甲"}).json()
    assert legacy["total"] == 4 and {r.get("payer_queried_name") or r.get("payee_queried_name") for r in legacy["rows"]} == {"合成甲"}
    assert client.get("/api/flows", params={"case_id": case, "entity": "合成甲"}).json()["total"] == 4
    found = client.get("/api/account-registry", params={"case_id": case, "q": "合成甲"}).json()["items"]
    assert [(item["account"], item["name"], item["queried_name"]) for item in found] == [(OWN, "", "合成甲")]


def test_an_account_asked_for_under_two_names_or_named_elsewhere_shows_none(client, make_case):
    two = make_case("two")
    items = imported(client, two, table([row(name, n + 1, *item) for n, (name, item) in enumerate(zip(("合成甲", "合成丁") * 2, ROWS))]))
    assert {(item["payer_queried_name"], item["payee_queried_name"]) for item in items} == {("", "")}
    named = make_case("named")
    imported(client, named, table([row("合成甲", n + 1, *item) for n, item in enumerate(ROWS)]))
    assert queried_names.of_case(int(named)) == {OWN: {"name": "合成甲", "heading": "姓名(查询条件)"}}
    imported(client, named, table([row("合成戊", 9, "贷", "3.00", "3.00", own=OTHER, other=OWN, party="真名")], "主户名"), "b.csv")
    assert queried_names.of_case(int(named)) == {}


@pytest.mark.parametrize("asked", ("合成甲", "合成丁"))
def test_the_subject_of_a_query_neither_folds_nor_parts_a_payment(client, make_case, asked):
    """The payer's book names 合成甲 as who received; the receiver's own book only repeats whom the bank was asked for.
    Whatever that name is, the case reads as it does without the column."""
    def read(names, value):
        case = make_case(names)
        imported(client, case, table([row("合成乙", 1, "借", "88.80", "911.20", own=OTHER, other=OWN, party="合成甲")], "主户名"))
        raw = table([row(value, 1, "贷", "88.80", "188.80", party="")], names)
        items = imported(client, case, raw, "b.csv")
        return (len(items), sorted((str(item["amount"]), str(item["mirror_role"]), str(item["same_side_role"]), item["event_state"]) for item in items),
                client.get(f"/api/v1/cases/{case}/stats").json().get("funds"))
    assert read("姓名(查询条件)", asked) == read("某栏", "")


@pytest.mark.parametrize("cell", ("-", "不详", "", "/"))
def test_an_unreadable_main_holder_names_nobody_and_loses_no_row(client, make_case, cell):
    items = imported(client, make_case(), table([row(cell, n + 1, *item) for n, item in enumerate(ROWS)], "主户名"))
    assert ends(items) == {("合成乙", "", "", ""), ("", "合成乙", "", "")} and len(items) == 4


def test_the_subject_of_a_query_finds_its_account_in_the_suggestions(client, make_case):
    from app.services import account_suggestions

    case = make_case()
    imported(client, case, table([row("合成甲", n + 1, *item) for n, item in enumerate(ROWS)]))
    found = account_suggestions.suggest_accounts(int(case), "合成甲", "all")
    assert [item["account"] for item in found["items"]] == [OWN]
