"""F80 (table-structure-reading-v8): a counterparty account written as the row's
own account names no counterparty. Synthetic data only."""
from app import table_structure_reading
from test_automatic_table_import import preview
from test_folder_evidence import complete

HEADING = "交易时间,交易金额,借贷标志,交易余额,本方账号,交易对方账号,交易对方名称\n"
ROWS = ("2026-01-01 10:00:00,100.00,进,1100.00,6222000011110001,6222000011110001,合成理财收益\n"
        "2026-01-01 11:00:00,30.00,出,1070.00,6222000011110001,6222000099990002,合成对手\n"
        "2026-01-01 12:00:00,5.00,进,1075.00,6222000011110001,6222 0000 1111 0001,合成利息\n"
        "2026-01-01 13:00:00,20.00,进,1095.00,6222000011110001,6222000099990003,合成来账\n")


def flows(client, case):
    return sorted(client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"],
                  key=lambda row: row["trade_time"])


def test_the_own_account_as_counterparty_keeps_the_row_an_inflow(client, make_case):
    case = make_case("own counterparty")
    view = preview(client, case, (HEADING + ROWS).encode())
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 4
    assert job["result"]["readings"]["table_structure"] == table_structure_reading.POLICY == "table-structure-reading-v8"
    rows = flows(client, case)
    own = "6222000011110001"
    # Never the account's own payer and payee: the income stays income, with no counterparty.
    assert [(row["payer_account"], row["payee_account"]) for row in rows] == [
        ("", own), (own, "6222000099990002"), ("", own), ("6222000099990003", own)]


def test_a_real_counterparty_is_untouched(client, make_case):
    case = make_case("other counterparty")
    view = preview(client, case, (HEADING + ROWS.splitlines(keepends=True)[1]).encode())
    complete(client, case, view, ready=True)
    [row] = flows(client, case)
    assert (row["payer_account"], row["payee_account"]) == ("6222000011110001", "6222000099990002")


def test_earlier_readings_replay_without_it():
    for version in (6, 7):
        token = table_structure_reading._ACTIVE.set(version)
        try:
            assert not table_structure_reading.own_counterparty()
        finally:
            table_structure_reading._ACTIVE.reset(token)
    token = table_structure_reading._ACTIVE.set(True)
    try:
        assert table_structure_reading.own_counterparty() and table_structure_reading.split_suffixes()
    finally:
        table_structure_reading._ACTIVE.reset(token)


def test_a_quoted_or_formula_wrapped_own_account_is_no_counterparty(client, make_case):
    rows = ("2026-01-01 10:00:00,100.00,进,1100.00,6222000011110001,'6222000011110001,合成收益\n"
            "2026-01-01 11:00:00,5.00,进,1105.00,6222000011110001,\"=\"\"6222000011110001\"\"\",合成利息\n")
    case = make_case("wrapped own counterparty")
    view = preview(client, case, (HEADING + rows).encode())
    complete(client, case, view, ready=True)
    assert [(row["payer_account"], row["payee_account"]) for row in flows(client, case)] == [
        ("", "6222000011110001"), ("", "6222000011110001")]


def test_only_the_rows_own_numbers_match():
    from app import table_import

    same = table_import._same_account
    assert same("6222-0000-1111-0001", ("6222000011110001",))
    assert same("'6222000011110002", ("6222000011110001", "6222000011110002"))  # the row's own card
    # Another number of the owner is a real counterparty, and a cell with no number never matches.
    assert not same("6222000011110003", ("6222000011110001", "6222000011110002"))
    assert not same("现金", ("现金",)) and not same("", ("6222000011110001",))
