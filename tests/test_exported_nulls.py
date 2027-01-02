"""The literal \\N a database export writes for an empty field states nothing, in any column: the row reads and counts
as with a blank cell, and no account, name, number or currency is called \\N. Every row is synthetic."""
from decimal import Decimal

import pytest

from app import counterparty, db, duckdb_engine, event_resolution, table_structure_reading
from test_feedback31_reference import payload
from test_trial_pair_comparison import complete, preview

OWN, OTHER, THIRD = "622200000001", "622200000002", "622200000003"
HEAD = ("交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "交易余额", "交易流水号", "币种", "摘要", "交易状态")
ROW = dict(zip(HEAD, ("2037-02-01 11:00:12", OWN, "甲某", OTHER, "乙某", "出", "10.00", "90.00", "SYN-1", "CNY", "货款", "成功")))
NEXT = {**ROW, "交易时间": "2037-02-01 12:00:12", "交易金额": "5.00", "交易余额": "85.00", "交易流水号": "SYN-2"}
FACTS = """select trade_time,payer_account,payee_account,payer_name,payee_name,amount,balance,trade_no,currency
    from effective_flows where case_id=? order by all"""


def _load(client, case, name, *rows):
    view = preview(client, case, payload(list(rows), HEAD, "csv"), name)
    assert complete(client, case, view)["stage"] == "done"


def _seen(client, case):
    """What is counted, held, asked and drawn; a name or number cell that says nothing reads as blank."""
    flows = [{key: "" if key in ("payer_name", "payee_name", "trade_no") and not counterparty.given(value, name=True) else value
              for key, value in row.items()} for row in db.q_raw(FACTS, [case])]
    flows = sorted(({**row, **{key: row[key] or "" for key in ("payer_name", "payee_name", "trade_no")}} for row in flows), key=str)
    records = db.q_raw("select record_no,disposition from import_records where case_id=? order by all", [case])
    ids = [row["id"] for row in db.q_raw("select id from flows where case_id=? order by id", [case])]
    client.post("/api/track", json={"case_id": case, "flow_ids": ids}).raise_for_status()
    graph = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert not any(counterparty.EXPORT_NULL == str(node.get(key)) for node in graph["nodes"] for key in ("account", "display_account"))
    return (flows, records, sorted(node["account"] for node in graph["nodes"] if not node["account"].startswith(counterparty.LEAF_PREFIX)),
            len(graph["nodes"]), stats["flows"], stats["amount_totals"], len(graph["same_side_pending"]), len(graph["mirror_pending"]))


@pytest.mark.parametrize("column", HEAD)
def test_a_cell_of_an_exported_null_reads_as_a_blank_one(client, make_case, column):
    seen = []
    for cell in ("", counterparty.EXPORT_NULL):
        case = make_case(f"SYN null {column} {cell}")
        _load(client, case, "book.csv", {**ROW, column: cell}, NEXT)
        seen.append(_seen(client, case))
    assert seen[0] == seen[1]
    if column in ("对方账号", "对方户名", "交易流水号", "交易余额", "摘要", "币种", "交易状态"):
        assert seen[1][4:6] == (2, [{"currency": "CNY", "amount": "15.00"}])


# Two files of one book: the second writes the payment again with these cells.
@pytest.mark.parametrize("first,second", [
    ({"对方账号": "?", "对方户名": "?"}, {}), ({}, {"对方账号": "?", "对方户名": "?"}),
    ({"对方账号": "?", "对方户名": "?"}, {"对方账号": "?", "对方户名": "?"}),
    ({"交易流水号": "?"}, {}), ({"交易余额": "?"}, {}), ({"交易流水号": "?", "交易余额": "?"}, {"交易流水号": "?", "交易余额": "?"}),
    ({"交易流水号": "?", "交易余额": "?", "对方账号": "?"}, {"交易流水号": "?", "交易余额": "?", "对方账号": "?", "对方户名": "丙某"}),
], ids=["party left out first", "party left out later", "no party in either", "number", "balance", "neither", "two names"])
def test_a_repeated_row_meets_an_exported_null_as_a_blank(client, make_case, first, second):
    seen = []
    for cell in ("", counterparty.EXPORT_NULL):
        case = make_case("SYN null twice " + cell)
        for name, changes in (("one.csv", first), ("two.csv", second)):
            _load(client, case, name, {**ROW, **dict.fromkeys(changes, cell), **{key: value for key, value in changes.items() if value != "?"}})
        seen.append(_seen(client, case))
    assert seen[0] == seen[1]


@pytest.mark.parametrize("later", [False, True], ids=["named first", "named later"])
@pytest.mark.parametrize("cell", ["", counterparty.EXPORT_NULL, "NULL", "无", "-"], ids=["blank", "exported null", "NULL", "none", "dash"])
def test_a_party_cell_that_stands_for_none_repeats_a_payment_without_a_balance(client, make_case, cell, later):
    """One file names the other party, the second writes a sign for nobody: one payment, as beside a blank cell."""
    case = make_case("SYN nobody")
    bare = {**ROW, "交易流水号": "", "交易余额": ""}
    files = [bare, {**bare, "对方账号": cell, "对方户名": cell}]
    for name, row in zip(("one.csv", "two.csv"), files[::-1] if later else files):
        _load(client, case, name, row)
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    assert (stats["flows"], stats["amount_totals"]) == (1, [{"currency": "CNY", "amount": f"{Decimal(ROW['交易金额']):.2f}"}])


# The payment in the payer's book and in the payee's, with these cells in the payee's.
@pytest.mark.parametrize("cells", [("对方账号", "对方户名"), ("对方账号",), ("对方户名",), ("交易流水号",), ("本方户名",)], ids="+".join)
def test_the_two_books_of_a_transfer_meet_an_exported_null_as_a_blank(client, make_case, cells):
    seen = []
    for cell in ("", counterparty.EXPORT_NULL):
        case = make_case("SYN null books " + cell)
        got = {**ROW, "本方账号": OTHER, "本方户名": "乙某", "对方账号": OWN, "对方户名": "甲某", "收付标志": "进", "交易余额": "30.00"}
        before = {**got, "交易时间": "2037-02-01 09:00:00", "对方账号": THIRD, "对方户名": "丙某", "交易金额": "20.00", "交易余额": "20.00", "交易流水号": "SYN-0"}
        _load(client, case, "payer.csv", {**ROW, "交易时间": "2037-02-01 09:00:00", "收付标志": "进", "对方账号": THIRD, "对方户名": "丙某",
                                          "交易金额": "100.00", "交易余额": "100.00", "交易流水号": "SYN-9"}, ROW, NEXT)
        _load(client, case, "payee.csv", before, {**got, **dict.fromkeys(cells, cell)})
        seen.append(_seen(client, case))
    assert seen[0] == seen[1]


@pytest.mark.parametrize("column", ["对手开户银行", "交易流水号", "日志号", "传票号", "凭证号"])
def test_the_paired_posting_contract_takes_an_exported_null_as_a_blank(client, make_case, column):
    """The 31 columns of a bank's feedback keep a contract for pairing: it says the same, and the case restores."""
    from test_cases import import_package
    from test_package_number_sources import BANK31, _rows
    seen = []
    for cell in ("", counterparty.EXPORT_NULL):
        case = make_case(f"SYN null contract {column} {cell}")
        view = preview(client, case, payload([{**next(_rows()), column: cell}], BANK31, "csv"), "book.csv")
        assert complete(client, case, view)["stage"] == "done"
        seen.append(db.q_raw("select json_extract_string(details_json,'$.bank_posting_pair_evidence') pair from import_records where case_id=?", [case]))
        restored = import_package(client, client.get(f"/api/cases/{case}/export").content)
        assert restored.status_code == 200, restored.text
    assert seen[0] == seen[1] and seen[0][0]["pair"]


def test_one_definition_decides_in_python_and_sql():
    for text in ("\\N", " \\N ", "\u3000\\N", "N", "\\n", "\\\\N", "a\\N", "\\NA", "NULL", "-", "0", "甲", "", " "):
        for name in (False, True):
            [(said,)] = duckdb_engine.connect().execute(f"select {counterparty.sql_is_placeholder('x', name=name)} from (select ?::varchar x)",
                                                 [text]).fetchall()
            assert said == counterparty.is_placeholder(text, name=name), (text, name)
        assert counterparty.export_null(text) == (text.strip() == "\\N")
    assert not event_resolution._text("\\N") and event_resolution._text("N")


def test_an_earlier_reading_keeps_the_cell():
    from app import table_import
    for version, blank in ((True, True), (20, False), (12, False), (False, False)):
        with table_structure_reading.reading(version):
            assert (table_import._no_entry("\\N"), table_import._identity_placeholder("\\N")) == (blank, blank), version
