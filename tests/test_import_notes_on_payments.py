"""What the reading of a row left out of its payment is said on the transaction card; a number written with a decimal is one account."""
from test_cross_source_support import register

OWN, OTHER = "6200990000000000001", "6000990000000000011"


def imported(client, make_case, *books):
    cid = make_case("Synthetic notes")
    for name, text in books:
        register(client, cid, (name, text.encode()))
    return cid


def flows(client, cid):
    return sorted(client.get(f"/api/v1/cases/{cid}/flows").json()["items"], key=lambda row: row["trade_time"])


def notes(client, cid, row):
    return client.get(f"/api/v1/cases/{cid}/flows/{row['id']}/sources").json()["account_readings"]


def test_a_clock_that_is_not_the_payment_s_is_named_and_the_row_keeps_its_day(client, make_case):
    cid = imported(client, make_case, ("a.csv", "账号,记账日期,交易时间,交易金额,借贷标志,对方账号\n"
                                       f"{OWN},2024-03-01,23:59:58,100.25,贷,{OTHER}\n{OWN},2024-03-02,09:30:05,40.00,借,{OTHER}\n"))
    first, second = flows(client, cid)
    assert (first["trade_time"][:10], second["trade_time"][:10]) == ("2024-03-01", "2024-03-02")
    assert {row["trade_time"][11:19] for row in (first, second)} == {"00:00:00"} and first["trade_time_utc"] is None
    assert notes(client, cid, first) == ["原第 2 行：原表的时刻「23:59:58」没有写日期，与入账类日期不一定同日，本行按日期计入，时刻不明。"]


def test_another_own_number_of_the_row_is_named(client, make_case):
    cid = imported(client, make_case, ("a.csv", "账号,主账号,交易时间,交易金额,借贷标志,对方账号\n"
                                       f"{OWN},1100990000000000077,2024-03-01 09:30:05,100.25,贷,{OTHER}\n"
                                       f"{OWN},{OWN},2024-03-02 09:30:05,40.00,借,{OTHER}\n"))
    first, second = flows(client, cid)
    assert (first["payee_account"], second["payer_account"]) == (OWN, OWN)
    [note] = notes(client, cid, first)
    assert note.startswith("原第 2 行：「主账号」写有另一个号码，本方账号取自") and notes(client, cid, second) == []


def test_an_own_number_from_a_column_that_differs_elsewhere_is_named(client, make_case):
    cid = imported(client, make_case, ("a.csv", "账号,主账号,交易时间,交易金额,借贷标志,对方账号\n"
                                       f"{OWN},1100990000000000077,2024-03-01 09:30:05,100.25,贷,{OTHER}\n"
                                       f",1100990000000000077,2024-03-02 09:30:05,40.00,借,{OTHER}\n"))
    second = flows(client, cid)[1]
    assert notes(client, cid, second) == ["原第 3 行：本行本方账号一列空着，本方账号取自「主账号」，本表其他行两者不同，请核对。"]


def ledger(number, days=(1, 2, 3)):
    return "账号,交易时间,交易金额,借贷标志,账户余额,对方账号,交易流水号\n" + "".join(
        f"{number},2024-03-0{day} 09:30:05,{day}00.25,贷,{sum(range(1, day + 1)) * 100 + day * .25:.2f},{OTHER},SYN-{day}\n" for day in days)


def test_the_same_statement_with_a_decimal_account_adds_nothing(client, make_case):
    cid = imported(client, make_case, ("a.csv", ledger(OWN)), ("b.csv", ledger(OWN + ".0")))
    assert [row["amount"] for row in flows(client, cid)] == ["100.25", "200.25", "300.25"]
    assert {row["payee_account"] for row in flows(client, cid)} == {OWN}


def test_another_figure_behind_the_point_is_no_spelling_of_the_account(client, make_case):
    cid = imported(client, make_case, ("a.csv", ledger(OWN)), ("b.csv", ledger(OWN + ".5")))
    assert {row["payee_account"] for row in flows(client, cid)} == {OWN, OWN + ".5"}
