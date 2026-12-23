"""F81 (table-structure-reading-v9): the own number stated above a header is read
whole, or not at all. All numbers are synthetic; expected values are written by hand."""
import pytest

from app import table_structure_reading
from app.services import upgrade_reread
from test_table_structure_reading import OWN_HEAD, OWN_ROWS, committed, lines, preview
from test_upgrade_reread import revert_current, status

CARD, OTHER = "6222000000000018", "6222000000000026"
SPACED = "6222 0000 0000 0018"


def stated(*rows, version=True):
    with table_structure_reading.reading(version):
        found = table_structure_reading.own_account(rows, lambda value: str(value).strip())
    if found is None or found["status"] != "one":
        return found and found["status"]
    return found["account"]["value"]


@pytest.mark.parametrize("written,value", [
    (SPACED, SPACED), ("6222\u30000000\u30000000\u30000018", SPACED), ("6222\t0000\t0000\t0018", SPACED),
    ("6222\u00a00000\u00a00000\u00a00018", SPACED), ("6222\n0000\r\n0000\n0018", SPACED),
    ("6222-0000-0000-0018", "6222-0000-0000-0018"), ("6222\u20130000\u20130000\u20130018", "6222-0000-0000-0018"),
    ("0200 0012 0900 1234 567", "0200 0012 0900 1234 567"), ("012-345-678901", "012-345-678901"),
    # A suffix is part of the number, as written.
    (CARD + "-1", CARD + "-1"), (SPACED + "-1", SPACED + "-1"), (SPACED + " - 1", SPACED + "-1"),
    # A currency is not.
    (CARD + "/CNY", CARD), (SPACED + "/CNY", SPACED), (CARD + "(CNY)", CARD), (CARD + "-CNY", CARD),
    (CARD + "CNY", CARD), (CARD + "人民币户", CARD), ("CNY " + CARD, CARD), (CARD + "-1/CNY", CARD + "-1"),
    # Nor is a holder's name, a day, or what another label states.
    (SPACED + " 张三", SPACED), ("张三 " + SPACED, SPACED), ("张三" + CARD, CARD), (CARD + "(张三)", CARD),
    ("ZHANG SAN " + CARD, CARD), (CARD + " 2024-01-01至2024-03-01", CARD), (CARD + " 20240101-20240331", CARD),
    (SPACED + " 证件号码:110101199001010011", SPACED), (CARD + " 对方账号 " + OTHER, CARD),
    (SPACED + "\n户名:张三\n打印时间:2024-01-01 10:00:00", SPACED),
    ("SYN-0001", "SYN-0001"), ("SYN-0001 张三", "SYN-0001"), ("'" + CARD, CARD), (f'="{CARD}"', CARD),
])
def test_the_number_is_read_whole(written, value):
    assert stated(["账号：" + written]) == value
    assert stated(["账号：", written]) == value
    assert stated(["户名：张三", "卡号：" + written]) == value


@pytest.mark.parametrize("written", [
    "6222", "6222 0000", "1234567", "SYN 0001", "尾号0018", "20240101",
    f"{CARD} {OTHER}", f"{CARD}、{OTHER}", f"{CARD}/{OTHER}", f"{CARD}，{OTHER}", f"{CARD}-{OTHER}", f"{CARD} 张三 {OTHER}",
    f"{SPACED} 6222 0000 0000 0026", f"{SPACED}\n6222 0000 0000 0026", "01234 56789\n01234 56780",
    CARD + " 1", CARD + "/1", "6222****0018", "6222 **** **** 0018", "6222XXXXXXXX0018", "6.222E+15",
    "6222.0000.0000.0018", "6222…0018", "OSA6222 0000 0000 0018", "GB29 NWBK 6016 1331 9268 19",
])
def test_a_part_of_a_number_or_one_of_several_is_never_taken(written):
    assert stated(["账号：" + written]) == "pending"
    assert stated(["账号", written]) == "pending"


def test_no_number_states_no_account():
    assert stated(["账号：见附件1"]) is None and stated(["账号：2024-01-01"]) is None
    assert stated(["对方账号：" + SPACED]) is None


def test_an_account_beside_a_card_and_one_number_written_twice():
    with table_structure_reading.reading(True):
        found = table_structure_reading.own_account([[f"卡号：6222 0000 0000 0026 账号：{SPACED}"]], str)
        assert (found["status"], found["account"]["value"], found["card"]["value"]) == ("one", SPACED, "6222 0000 0000 0026")
    assert stated(["账号：" + SPACED], ["账号：" + CARD]) == SPACED
    assert stated(["账号：" + SPACED], ["账号：6222 0000 0000 0026"]) == "pending"


def test_sources_of_earlier_readings_replay_as_they_were_read():
    for version in range(2, 9):
        assert stated(["账号：" + SPACED], version=version) == "6222"
        assert stated(["账号：" + CARD + "/CNY"], version=version) is None


def own_accounts(flows):
    return {row["self_account"] for row in flows}


def test_two_accounts_with_the_same_first_group_stay_two_accounts(client, make_case):
    case = make_case()
    for name, written in (("first.csv", SPACED), ("second.csv", "6222 0000 0000 0026")):
        rows = [[row[0].replace("2024-01", "2024-02" if name == "second.csv" else "2024-01"), *row[1:]] for row in OWN_ROWS]
        view = preview(client, case, lines(["户名：张三", "账号：" + written], OWN_HEAD, *rows), name)
        assert view["table_summary"]["accepted"] == 2
        _job, flows, _stats = committed(client, case, view)
    assert own_accounts(flows) == {SPACED, "6222 0000 0000 0026"}


def test_a_grouped_and_a_plain_writing_are_one_account(client, make_case):
    case = make_case()
    for name, written, month in (("first.csv", SPACED, "2024-01"), ("second.csv", CARD, "2024-02")):
        rows = [[row[0].replace("2024-01", month), *row[1:]] for row in OWN_ROWS]
        view = preview(client, case, lines(["账号：" + written], OWN_HEAD, *rows), name)
        _job, flows, _stats = committed(client, case, view)
    assert len(flows) == 4 and own_accounts(flows) == {CARD}


def test_a_foreign_suffix_never_becomes_a_cny_default(client, make_case):
    at = OWN_HEAD.index("币种")
    head, *rows = [[cell for index, cell in enumerate(row) if index != at] for row in (OWN_HEAD, *OWN_ROWS)]
    plain = [["账号：" + SPACED + "/CNY"], ["账号：" + CARD + "-1", "对方账号：" + OTHER + "/USD"]]
    for above in ([f"账号：{SPACED}/USD"], ["账号", f"{CARD}-USD"], [f"账号：{CARD}港币"], [f"账号：USD {SPACED}"], *plain):
        summary = preview(client, make_case(str(above)), lines(above, head, *rows))["table_summary"]
        assert summary["currency_totals"] == ({"CNY": "120.00"} if above in plain else {}), above
    # A CNY column beside it is a contradiction, as 币种：美元 is.
    summary = preview(client, make_case("column"), lines([f"账号：{SPACED}/USD"], OWN_HEAD, *OWN_ROWS))["table_summary"]
    assert summary["currency_totals"] == {}


def test_an_upgrade_rereads_a_cut_account_and_reverts(client, database, make_case, monkeypatch):
    case = make_case()
    with monkeypatch.context() as former:
        former.setattr(table_structure_reading, "whole_own_number", lambda: False)
        view = preview(client, case, lines(["账号：" + SPACED], OWN_HEAD, *OWN_ROWS))
        _job, flows, _stats = committed(client, case, view)
    assert own_accounts(flows) == {"6222"}
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}

    def current():
        return own_accounts(client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"])
    assert current() == {SPACED} and status(client, case)["revert_available"]
    assert revert_current(client, case).status_code == 200
    assert current() == {"6222"}
