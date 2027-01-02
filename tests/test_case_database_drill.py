"""One synthetic investigation through both grants, with the public import and graph as controls."""
import json

import pytest

from app import analysis_snapshot
from app.services import case_database, case_database_drill as drill, case_database_review as review, official_review_wire as wire
from app.services.decisions import evidence, investigate
from test_cross_source_support import cold_reopen, withdraw
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted
from test_mirror_pair_naming import SCOPE, tracked
from test_official_review_tools import _review, calls, gate


@pytest.fixture
def books(client, make_case):
    def row(own, trade, clock, currency="CNY", *, reverse=False):
        return transaction("SYN-" + own, **SCOPE, **{
            "交易流水号": "SYN-" + trade, "交易时间": "2026-01-01 " + clock,
            "交易金额": "100.01", "交易币种": currency, "跨账簿事件参考号": "REF-1" + trade,
            "付款账号": "SYN-B" if reverse else "SYN-A", "收款账号": "SYN-A" if reverse else "SYN-B"})

    cid = make_case("Synthetic query")
    payer = [row("A", "P1", "09:00:00"), row("A", "P2", "09:30:00")]
    members = [("payer.csv", csv_rows(payer)), ("payee.csv", csv_rows([row("B", "Q1", "10:00:00")])),
               ("other.csv", csv_rows([row("A", "R1", "11:00", reverse=True),
                                       row("A", "D1", "11:10:00", "USD"),
                                       row("A", "D2", "11:20:00", "USD", reverse=True),
                                       row("A", "LATE", "18:00:00", "USD")]))]
    _, first = accepted(client, cid, members, scope_bank=None)
    _, second = accepted(client, cid, [("copy.csv", csv_rows(payer))], scope_bank=None, zipped=True)
    assert (first["ok"], second["rows_dup"]) == (7, 2)
    graph = tracked(client, cid)
    ids = [item["id"] for item in client.get(f"/api/v1/cases/{cid}/flows",
                                             params={"granularity": "observations"}).json()["items"]]
    assert len(ids) == 7 and graph["mirror_pending"]
    yield {"case_id": cid, "analysis_revision": graph["analysis_revision"], "record_ids": ids}, second
    case_database.release(cid)


def _tools(scope, active=lambda: True):
    tools = review.for_question(scope, active)
    lent = investigate.as_review_tools(tools, {n: t.target_schema for n, t in tools.items()}, scope)
    return {t.name: t for t in wire.check_tools(lent)}


FILTER = """select flow_no from ledger_rows where amount=100.01 and "time" >= '2026-01-01 09:00'
            and "time" < '2026-01-01 12:00'"""
SUMMARY = {"sql": FILTER, "by": "currency,way,amount"}


def _ask(tools, name, **args):
    text, receipt = tools["case_db_" + name].run(args)
    print(json.dumps({"tool": name, "arguments": args, "text": text, "receipt": receipt}, ensure_ascii=False))
    assert not receipt["cited"]
    assert "SYN-" not in json.dumps(receipt) and "select " not in json.dumps(receipt)
    assert not receipt["numbers"].get("refused"), text
    return text


RIVALS = """select trade_no,own_account,side from ledger_rows join pending_members using(flow_no)
            where kind='mirror' order by trade_no"""
EXPECTED = [
    "CNY | 入 | 100.01 | 2 | 200.02 | 2 | 200.02 | 2 | 1 | 0",
    "CNY | 出 | 100.01 | 2 | 200.02 | 2 | 200.02 | 4 | 2 | 0",
    "USD | 入 | 100.01 | 1 | 100.01 | 1 | 100.01 | 1 | 0 | 0",
    "USD | 出 | 100.01 | 1 | 100.01 | 1 | 100.01 | 1 | 0 | 0",
]


def _canvas(scope, active=lambda: True, generation=1, canvas_id=0):
    binding = {"case_id": scope["case_id"], "analysis_revision": scope["analysis_revision"],
               "canvas_id": canvas_id, "session_id": "synthetic-question", "generation": generation}
    return {t.name: t for t in review.for_canvas(binding, active)}


def _case_tools(client, cid):
    """The background grant over every record of the case."""
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    tools = _tools({"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid),
                    "record_ids": [item["id"] for item in items]})
    _ask(tools, "schema")
    return tools


def _numbered(tools, trade):
    """One record on the canvas, by the number a free query gives it."""
    return _lines(_ask(tools, "query", sql=f"select flow_no from ledger_rows where trade_no='{trade}'"))[0]


def _lines(text):
    return text.splitlines()[1:-1]


def _group(tools):
    text = _ask(tools, "summary", **SUMMARY)
    assert [line.split(" | ", 1)[1] for line in _lines(text)] == EXPECTED
    return _lines(text)[1].split()[0]


def test_group(books, client):
    scope, _ = books
    tools = _tools(scope)
    schema = _ask(tools, "schema")
    assert all(name in schema for name in ("source_records", "pending_members", "fact_key", "case_db_drill"))
    assert _lines(_ask(tools, "query", sql=RIVALS)) == [
        "SYN-P1 | SYN-A | payer", "SYN-P2 | SYN-A | payer", "SYN-Q1 | SYN-B | payee"]
    group = _group(tools)
    detail = _ask(tools, "drill", handle=group)
    columns = detail.splitlines()[0].split(" | ")
    rows = _lines(detail)
    assert len(rows) == 4
    observed, places = set(), set()
    for line in rows:
        fields = dict(zip(columns, line.split(" | "), strict=True))
        handle, flow = fields["handle"], fields["flow_no"]
        sid, record = fields["source_id"], fields["record_no"]
        member, physical = fields["sheet"], fields["src_row"]
        assert fields["header_row"] == "1"
        observed.add(flow)
        original = json.loads(_ask(tools, "drill", handle=handle))
        assert (original["flow_no"], original["source_id"], original["record_no"]) == (flow, sid, record)
        assert (original["成员"], original["表头行"], original["物理行"]) == (member, 1, int(physical))
        places.add((sid, int(physical)))
        assert fields["trade_no"] == ("SYN-P1" if physical == "2" else "SYN-P2")
        assert [9, "交易金额", "100.01"] in original["列号、原表头、原值"]
        assert [11, "交易币种", "CNY"] in original["列号、原表头、原值"]
        assert "账号" not in str(original) and "SYN-A" not in str(original)
    assert len(observed) == 2
    # Both files were reached, each at both rows. A file's name is text a background review is not shown
    # (the member read as the marker above), so the files are told apart by their source numbers.
    assert len(places) == 4 and len({source for source, _ in places}) == 2 and {row for _, row in places} == {2, 3}
    # Original precision and a reverse transfer on the same ledger, not a third mirror candidate.
    incoming = _ask(tools, "query", sql="""select trade_no,payer_account,payee_account,time_precision
        from ledger_rows join source_records using(flow_no) where trade_no='SYN-R1'""")
    assert _lines(incoming) == ["SYN-R1 | SYN-B | SYN-A | minute"]
    graph = client.get("/api/graph", params={"case_id": scope["case_id"]}).json()
    assert graph["analysis_revision"] == scope["analysis_revision"]
    assert len(graph["mirror_pending"]) == 1 and len(graph["mirror_pending"][0]["member_ids"]) == 3


def test_mcp_synthetic_client_follows_the_returned_handles(books, monkeypatch):
    """Actual MCP gateway, scripted native turns. Drive the next turn from the last tools/call response."""
    scope, _ = books
    tools = tuple(_tools(scope).values())
    detail, original = bytearray(), bytearray()
    original_call = gate.Session.call_tool

    def follow(session, call):
        status, reply = original_call(session, call)
        if status == 200 and call[0] == "groups":
            detail.extend(calls(review.DRILL_TOOL, {"handle": _lines(reply)[1].split()[0]}, "detail"))
        if status == 200 and call[0] == "detail":
            original.extend(calls(review.DRILL_TOOL, {"handle": _lines(reply)[0].split()[0]}, "original"))
        return status, reply

    monkeypatch.setattr(gate.Session, "call_tool", follow)
    replies = [calls(review.SCHEMA_TOOL, {}, "schema"), calls(review.QUERY_TOOL, {"sql": RIVALS}, "rivals"),
               calls(review.SUMMARY_TOOL, SUMMARY, "groups"), detail, original, gate.says(gate.ANSWER)]
    answer, provider, requests = _review(replies, tools, tool_budget=5)
    assert answer == gate.ANSWER and provider.last_review_stage == "terminal_matched"
    receipt = provider.official_review_receipt
    print(json.dumps({"messages": requests[-1]["messages"], "receipt": receipt}, ensure_ascii=False))
    assert (receipt["tools_executed"], receipt["tools_forwarded"]) == (5, 5)
    assert [item["tool"] for item in receipt["tool_calls"]] == [
        review.SCHEMA_TOOL, review.QUERY_TOOL, review.SUMMARY_TOOL, review.DRILL_TOOL, review.DRILL_TOOL]
    assert "SYN-P1" in requests[2]["messages"][-1]["content"]
    assert [9, "交易金额", "100.01"] in json.loads(requests[-1]["messages"][-1]["content"])["列号、原表头、原值"]
    assert not any(item["summary"]["cited"] for item in receipt["tool_calls"])
    assert not any(word in json.dumps(receipt) for word in ("select ", "100.01", "SYN-", ".csv"))


def test_paged_supports_are_not_transactions_and_withdrawal_expires_the_grant(books, client, database):
    scope, copy = books
    cid = scope["case_id"]
    tools = _tools(scope)
    _ask(tools, "schema")
    first = _ask(tools, "summary", sql="select flow_no from ledger_rows", by="currency")
    assert _lines(first)[0].endswith("CNY | 4 | 400.04 | 4 | 400.04 | 6 | 3 | 0")
    assert _lines(first)[1].endswith("USD | 3 | 300.03 | 3 | 300.03 | 3 | 0 | 0")
    group = _lines(first)[0].split()[0]
    page = _ask(tools, "drill", handle=group)
    assert "未查完" in page and len(page) <= review.CHAR_LIMIT
    next_page = page.split("下一页 ")[1].split()[0]
    tail = _ask(tools, "drill", handle=next_page)
    assert "未查完" not in tail
    rows = _lines(page) + _lines(tail)
    assert len(rows) == len({tuple(row.split(" | ")[-4:-2]) for row in rows}) == 6
    assert withdraw(client, cid, copy) == 200
    with pytest.raises(investigate.ReviewToolFailure, match="stale"):
        tools[review.DRILL_TOOL].run({"handle": next_page})
    case_database.release(cid)
    cold_reopen(database)
    fresh = _tools({**scope, "analysis_revision": analysis_snapshot.revision(cid)})
    _ask(fresh, "schema")
    renewed = _ask(fresh, "summary", **SUMMARY)
    assert _lines(renewed)[1].endswith("CNY | 出 | 100.01 | 2 | 200.02 | 2 | 200.02 | 2 | 2 | 0")
    detail = _ask(fresh, "drill", handle=_lines(renewed)[1].split()[0])
    assert len(_lines(detail)) == 2 and "copy.csv" not in detail


def test_derived_amounts_and_joined_rows_remain_leads_and_grants_do_not_mix(books):
    scope, _ = books
    live = True
    canvas = _canvas(scope, lambda: live)
    _ask(canvas, "schema")
    old = _lines(_ask(canvas, "drill", handle=_numbered(canvas, "SYN-P1")))[0].split()[0]
    with pytest.raises(evidence.Unavailable, match="binding_invalid"):
        _tools({**scope, "record_ids": "12"})
    review_only = _tools({**scope, "record_ids": []})
    _ask(review_only, "schema")
    assert review_only[review.DRILL_TOOL].run({"handle": old})[1]["numbers"] == {"refused": 1}
    detail = _ask(review_only, "drill", handle=_group(review_only))
    assert all(line.startswith("仅定位") for line in _lines(detail))
    expression = "select source_id,record_no,amount+1 as amount from ledger_rows"
    assert "只作线索" in _ask(review_only, "query", sql=expression)
    for sql in (expression, "select flow_no from ledger_rows join source_records using(flow_no)",
                "select flow_no from ledger_rows limit 2", "select flow_no from ledger_rows where wrong_name=1"):
        message, report = review_only[review.SUMMARY_TOOL].run({**SUMMARY, "sql": sql})
        assert report["numbers"] == {"refused": 1} and not report["cited"] and message
    live = False
    with pytest.raises(investigate.ReviewToolFailure, match="stale"):
        canvas[review.DRILL_TOOL].run({"handle": old})
    live = True
    with pytest.raises(investigate.ReviewToolFailure, match="stale"):
        canvas[review.SCHEMA_TOOL].run({})
    fresh = _canvas(scope, generation=2)
    _ask(fresh, "schema")
    assert fresh[review.DRILL_TOOL].run({"handle": old})[1]["numbers"] == {"refused": 1}


def test_confirmed_transfer_both_ledgers_and_a_selection_of_one(client, make_case):
    cid = make_case()
    members = [("sender.csv", csv_rows([transaction("SYN-A")])),
               ("receiver.csv", csv_rows([transaction("SYN-B", 记账顺序号="2")]))]
    accepted(client, cid, members, scope_bank=None)
    tools = _case_tools(client, cid)
    text = _ask(tools, "summary", sql="select flow_no from ledger_rows", by="currency")
    assert _lines(text)[0].endswith("CNY | 2 | 200.00 | 1 | 100.00 | 2 | 0 | 0")
    rows = _lines(_ask(tools, "drill", handle=_lines(text)[0].split()[0]))
    assert len(rows) == 2 and len({r.split(" | ")[2] for r in rows}) == 1
    assert all("…" not in r.split(" | ")[2] for r in rows)
    one = _ask(tools, "summary", sql="select flow_no from ledger_rows where way='入'", by="currency")
    assert _lines(one)[0].endswith("CNY | 1 | 100.00 | 1 | 100.00 | 1 | 0 | 0")
    case_database.release(cid)

    # An incompatible third declaration invalidates the event, never its source observations.
    accepted(client, cid, [("contradiction.csv", csv_rows([transaction("SYN-A", 交易金额="101.00")]))],
             scope_bank=None)
    updated = _case_tools(client, cid)
    conflict = _ask(updated, "summary", sql="select flow_no from ledger_rows", by="currency")
    assert _lines(conflict)[0].endswith("CNY | 3 | 301.00 | 0 | ∅ | 3 | 0 | 3")
    assert len(_lines(_ask(updated, "drill", handle=_lines(conflict)[0].split()[0]))) == 3
    canvas = _canvas({"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}, generation=2)
    print(_ask(canvas, "summary"))
    case_database.release(cid)

    # A payment beside them is totalled, and they are counted as they are written: the canvas draws and sums them so.
    accepted(client, cid, [("apart.csv", csv_rows([transaction("SYN-A", 交易流水号="SYN-APART", 交易金额="7.00",
                                                               跨账簿事件参考号="REF-APART1", 交易时间="2026-02-02 08:00:00")]))],
             scope_bank=None)
    partly = _canvas({"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}, generation=3)
    text = _ask(partly, "summary", payer="本方")
    from decimal import Decimal
    from app import db
    from test_canvas_money_reference import effective, track
    track(db, cid, effective(db, cid))
    edges = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    drawn = sum(edge["cnt"] for edge in edges), sum(Decimal(one["amount"]) for edge in edges for one in edge["amount_totals"])
    # Written in the files: twice 100.00, the 101.00 that contradicts them, and the 7.00 beside.
    assert drawn == (4, 2 * Decimal("100.00") + Decimal("101.00") + Decimal("7.00"))
    assert "共 4 笔，合计 CNY 308.00。" in text and "其中 3 条流水的事件判定有冲突，按原流水各自计入，与画布相同，可能重复。" in text
    case_database.release(cid)


def test_original_changed_after_location_is_not_replaced_by_a_different_support(books, database):
    scope, copy = books
    tools = _tools(scope)
    _ask(tools, "schema")
    detail = _ask(tools, "drill", handle=_group(tools))
    # The file's name is not shown to a background review: the copy is found by its source number.
    columns = detail.splitlines()[0].split(" | ")
    handle = next(fields["handle"] for fields in (dict(zip(columns, line.split(" | "), strict=True))
                                                  for line in _lines(detail))
                  if fields["source_id"] == str(copy["source_id"]))
    source = json.loads(_ask(tools, "drill", handle=handle))["source_id"]
    assert source == copy["source_id"]
    # Only a temporary synthetic upload. Keep its size and database revision unchanged.
    path, = (database.DATA_DIR / "uploads").glob(f"{source}.*")
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    with pytest.raises(investigate.ReviewToolFailure, match="source_unavailable"):
        tools[review.DRILL_TOOL].run({"handle": handle})
    # After an original changed, nothing more is read under this question: not another support of the
    # record, and not the case tables either.
    for name, arguments in ((review.DRILL_TOOL, {"handle": handle}), (review.SCHEMA_TOOL, {}),
                            (review.QUERY_TOOL, {"sql": "select count(*) from ledger_rows"})):
        with pytest.raises(investigate.ReviewToolFailure, match="stale"):
            tools[name].run(arguments)


def test_decimal_carry_is_exact_and_same_amount_in_another_case_is_absent(client, make_case):
    from test_case_database import _import

    columns = "交易时间,付款账号,收款账号,交易金额,本方账号\n"
    maximum = "2026-01-01 01:00:00,SYN-A,SYN-B,9999999999999999.99,SYN-A\n"
    cid = _import(client, make_case, columns + maximum + "2026-01-02 02:00:00,SYN-A,SYN-C,0.01,SYN-A\n", "sum")
    _import(client, make_case, columns + maximum.replace("SYN-B", "OTHER"), "other")
    scope = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}
    canvas = _canvas(scope)
    assert "| CNY | 2 | 10,000,000,000,000,000.00 |" in _ask(canvas, "summary", payer="本方")
    tools = _case_tools(client, cid)
    whole = _ask(tools, "summary", sql="select flow_no from ledger_rows", by="currency")
    assert _lines(whole)[0].endswith("CNY | 2 | 10000000000000000.00 | 2 | 10000000000000000.00 | 2 | 0 | 0")
    detail = _ask(tools, "drill", handle=_lines(whole)[0].split()[0])
    assert len(_lines(detail)) == 2 and "OTHER" not in detail and "9999999999999999.99" in detail
    assert _lines(_ask(tools, "query", sql="select count(*) from source_records")) == ["2"]
    case_database.release(cid)


def test_unposted_workbook_rival_stays_searchable_and_confirmed_supports_keep_physical_columns(client, make_case):
    from test_cross_source_support import base_rows, pair

    cid = make_case("Synthetic mixed carriers")
    rows = base_rows()
    # Another branch beside one number, time, amount and balance is that payment again (ruling of 2026-12-24): what stays
    # unposted is a row whose amount cannot be read.
    rows[0]["交易金额"] = "金额不清"
    _, workbook = pair(client, cid, True, rows)
    assert workbook["rows"][2]["disposition"] == "unresolved"
    tools = _case_tools(client, cid)
    unresolved = _ask(tools, "query", sql="""select src_row,disposition,flow_no from source_records
        where disposition='unresolved'""")
    assert _lines(unresolved) == ["2 | unresolved | ∅"]
    text = _ask(tools, "summary", sql="select flow_no from ledger_rows where amount=13.44", by="currency")
    assert _lines(text)[0].endswith("CNY | 1 | 13.44 | 1 | 13.44 | 2 | 0 | 0")
    detail = _lines(_ask(tools, "drill", handle=_lines(text)[0].split()[0]))
    assert len(detail) == 2
    originals = [json.loads(_ask(tools, "drill", handle=row.split()[0])) for row in detail]
    assert {item["物理行"] for item in originals} == {3}
    assert {(column, value) for item in originals for column, title, value in item["列号、原表头、原值"]
            if title == "交易金额"} == {(19, "13.44"), (21, "13.44")}
    case_database.release(cid)


def test_canvas_closed_during_a_page_does_not_return_the_old_result(books, client, monkeypatch):
    from test_canvas_management import create_canvas
    from app.services import case_database_drill

    scope, _ = books
    cid = scope["case_id"]
    canvas_id = create_canvas(client, cid, "Synthetic drill")
    tools = _canvas(scope, canvas_id=canvas_id)
    _ask(tools, "schema")
    number = _numbered(tools, "SYN-P1")
    read = case_database_drill.Drill.read

    def close_after_read(*args):
        result = read(*args)
        assert client.delete(f"/api/canvases/{canvas_id}?case_id={cid}").status_code == 200
        return result

    monkeypatch.setattr(case_database_drill.Drill, "read", close_after_read)
    with pytest.raises(investigate.ReviewToolFailure, match="stale"):
        tools[review.DRILL_TOOL].run({"handle": number})


def _financial_tools(client, cid, name, text):
    from test_cross_source_support import register

    source = register(client, cid, (name, text.encode()))
    ids = [item["flow_id"] for item in source["rows"].values() if item["flow_id"]]
    tools = _tools({"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid), "record_ids": ids})
    _ask(tools, "schema")
    return tools


def _originals(tools, amount):
    summary = _ask(tools, "summary", sql=f"select flow_no from ledger_rows where amount={amount}", by="currency")
    group, = _lines(summary)
    details = _lines(_ask(tools, "drill", handle=group.split()[0]))
    result = {}
    for line in details:
        original = json.loads(_ask(tools, "drill", handle=line.split()[0]))
        result[original["物理行"]] = original["列号、原表头、原值"]
    return result


def test_registered_split_clock(client, make_case):
    from test_proven_destinations import A, B, C

    cid = make_case()
    tools = _financial_tools(client, cid, "clock-only.csv",
        "交易日期(YYYYMMDD),交易时分秒(HHMMSS),本方账号,对方账号,收付标志,交易金额,交易币种\n"
        f",20260102,{A},{B},出,12.00,CNY\n"
        f"20260201,081500,{B},{C},出,3.00,CNY\n")
    result = _ask(tools, "query", sql="""select src_row,disposition,reason_code,source_time,time_precision
        from source_records order by src_row""")
    originals = _originals(tools, "3.00")
    assert _lines(result) == ["2 | unresolved | invalid_time | ∅ | ∅",
                              "3 | imported | transaction_valid | 2026-02-01 08:15:00 | second"]
    assert originals[3][:2] == [[1, "交易日期(YYYYMMDD)", "20260201"], [2, "交易时分秒(HHMMSS)", "081500"]]
    case_database.release(cid)


@pytest.mark.parametrize("columns, entries", [
    ("amount,交易金额单位,income,expense,balance", ["123,分,1.23,0,9.87"]),
    ("income,收入金额单位,expense,支出金额单位,balance,余额单位",
     ["123,分,0,元,0.000987,万元", "0,元,12.3,角,987,分"]),
])
def test_original_units(client, make_case, columns, entries):
    cid = make_case()
    tools = _financial_tools(client, cid, "units.csv", "date,account,counterparty account," + columns + "\n"
        + "".join(f"2026-01-0{i},SYN-A,SYN-B,{values}\n" for i, values in enumerate(entries, 1)))
    ledger = _ask(tools, "query", sql="select amount,balance from ledger_rows order by flow_no")
    assert _lines(ledger) == ["1.23 | 9.87"] * len(entries)
    rows = _originals(tools, "1.23")
    for row, values in enumerate(entries, 2):
        expected = [[i, title, value] for i, (title, value) in
                    enumerate(zip(columns.split(","), values.split(","), strict=True), 4)]
        assert rows[row][1:] == expected
    case_database.release(cid)


def test_clock_precision_follows_each_registered_row(client, make_case):
    cid = make_case()
    tools = _financial_tools(client, cid, "precision.csv",
        "date,交易时刻,time of day,payer_account,payee_account,amount\n"
        "2026-01-01,12:34,,SYN-A,SYN-B,1.01\n"
        "2026-01-02,12:34,12:34:00,SYN-A,SYN-B,1.02\n"
        "2026-01-03,12:34:56.123456,,SYN-A,SYN-B,1.03\n"
        "2026-01-04,00:00:00,,SYN-A,SYN-B,1.04\n"
        "2026-01-05,,,SYN-A,SYN-B,1.05\n"
        "2026-01-06,12:34,12:35,SYN-A,SYN-B,1.06\n")
    clocks = _ask(tools, "query", sql="select source_time,time_precision from source_records order by src_row")
    assert _lines(clocks) == ["2026-01-01 12:34:00 | minute", "2026-01-02 12:34:00 | second",
                              "2026-01-03 12:34:56.123456 | fraction", "2026-01-04 00:00:00 | date_or_midnight",
                              "2026-01-05 00:00:00 | date", "∅ | ∅"]
    case_database.release(cid)


@pytest.mark.parametrize("missing", [False, True])
def test_incomplete_or_oversize_unit_never_reports_a_complete_read(client, make_case, monkeypatch, missing):
    from app.services import trace_review

    cid = make_case()
    unit = "分" if missing else "分" + " " * review.CHAR_LIMIT
    tools = _financial_tools(client, cid, "separate.csv",
        "date,payer_account,payee_account,amount,金额单位\n"
        f"2026-01-01,SYN-A,SYN-B,123,{unit}\n")
    group, = _lines(_ask(tools, "summary", sql="select flow_no from ledger_rows where amount=1.23", by="currency"))
    detail, = _lines(_ask(tools, "drill", handle=group.split()[0]))
    if missing:
        read = trace_review._original_cells

        def without_last_cell(*args, **kwargs):
            rows = read(*args, **kwargs)
            rows[2] = rows[2][:-1]
            return rows

        monkeypatch.setattr(trace_review, "_original_cells", without_last_cell)
    text, receipt = tools[review.DRILL_TOOL].run({"handle": detail.split()[0]})
    assert "未查完" in text and receipt["numbers"] == {"refused": 1} and not receipt["cited"]
    case_database.release(cid)


@pytest.mark.parametrize("path", ["schema", "refused", "select", "summary"])
def test_database_messages_alone_never_authorize_a_mixed_hand_in(books, path):
    from test_official_review_submit import GOOD, SUBMISSION, _mixed_turn, _submit

    scope, _ = books
    tools = _tools(scope)
    steps = [calls("case_db_schema", {}, "schema")] if path != "refused" else []
    if path in ("refused", "select"):
        steps.append(calls("case_db_query", {"sql": "SELECT flow_no FROM ledger_rows"}, "query"))
    if path == "summary":
        steps.append(calls("case_db_summary", {"sql": "SELECT flow_no FROM ledger_rows", "by": "currency"}, "sum"))
    reply, provider, seen = _review([*steps, _mixed_turn(), gate.says(GOOD), gate.says(GOOD)], (*tools.values(), _submit()),
                                    answer_schema=investigate.submission_schema(SUBMISSION))
    assert provider.last_review_tool_progress == (len(steps), len(steps))
    assert reply is None and provider.official_review_receipt is None
    # Given back once with the request to read an original first; without a reading nothing that follows is taken.
    assert seen[len(steps) + 1]["messages"][-1]["content"] == investigate.HANDED_BACK["read_first"]
    assert len(seen) == len(steps) + 3 and provider.last_review_stage == "native_stream_rejected"


@pytest.mark.parametrize("business", ["", "2026-01-01 12:34:00", "2026-01-01 12:34:17"])
def test_transaction_minute_is_independent_of_business_clock(client, make_case, business):
    from test_source_time_roles import payload

    cid = make_case()
    transaction = "2026-01-01 12:34"
    data = payload({"交易时间": transaction, "业务时间": business})
    tools = _financial_tools(client, cid, "time.csv", data.decode())
    result = _ask(tools, "query", sql="select src_row,disposition,reason_code,source_time,time_precision "
                                      "from source_records order by src_row")
    ledger = _ask(tools, "query", sql='select "time",amount from ledger_rows order by flow_no')
    originals = _originals(tools, "10.01")
    assert _lines(ledger) == ["2026-01-01 12:34:00 | 10.01"]
    assert originals[2][:2] == [[1, "交易时间", transaction], [2, "业务时间", business]]
    assert _lines(result) == ["2 | imported | transaction_valid | 2026-01-01 12:34:00 | minute"]
    case_database.release(cid)


@pytest.mark.parametrize("columns,expected", [
    ({"业务时间": "2026-01-01 09:08:07", "交易时间": "2026-01-01 12:34:00"}, "2026-01-01 12:34:00 | second"),
    ({"业务时间": "2026-01-01 12:34:00"}, "2026-01-01 12:34:00 | second"),
    ({"交易时间": "2026-01-01 12:34", "交易日期时间": "2026-01-01 12:34:17"}, "∅ | ∅"),
    ({"交易时间": "2026-01-01 12:34", "交易日期时间": "2026-01-01 12:34:00"}, "2026-01-01 12:34:00 | second"),
    ({"交易时间": "2026-01-01 12:34", "timestamp": "2026-01-01 12:34:00"}, "2026-01-01 12:34:00 | second"),
    ({"交易时间": "2026-01-01 00:00:00", "业务时间": "2026-01-01T00:00:00+08:00"},
     "2026-01-01 00:00:00 | date_or_midnight"),
])
def test_clock_role_controls(client, make_case, columns, expected):
    from test_source_time_roles import payload

    cid = make_case()
    tools = _financial_tools(client, cid, "roles.csv", payload(columns).decode())
    result = _ask(tools, "query", sql="select source_time,time_precision from source_records")
    assert _lines(result) == [expected]
    case_database.release(cid)


def test_counterparty(books):
    """The other side by direction, largest first within a currency and way, through the background grant."""
    tools = _tools(books[0])
    _ask(tools, "schema")
    # LATE is A paying B again: the outflows of A to B are three records in two currencies.
    text = _ask(tools, "summary", sql="select flow_no from ledger_rows where own_account='SYN-A'",
                by="currency,way,peer_account")
    assert [[c for i, c in enumerate(line.split(" | ")[1:]) if i in (0, 1, 2, 3, 6)] for line in _lines(text)] == [
        ["CNY", "入", "SYN-B", "1", "100.01"], ["CNY", "出", "SYN-B", "2", "200.02"],
        ["USD", "入", "SYN-B", "1", "100.01"], ["USD", "出", "SYN-B", "2", "200.02"]]
    text = _ask(tools, "query", sql="select distinct own_account,peer_account from ledger_rows order by 1")
    assert text.splitlines()[1:3] == ["SYN-A | SYN-B", "SYN-B | SYN-A"]


def test_largest_counterparty_first(client, make_case):
    cid = make_case("Synthetic peers")
    rows = [{"交易流水号": f"SYN-{n}", "交易时间": f"2026-01-0{n} 09:00:00", "本方账号": "SYN-A", "付款账号": "SYN-A",
             "收款账号": to, "收款人名称": to + "名", "交易金额": amount, "交易币种": "CNY"}
            for n, (to, amount) in enumerate([("SYN-1", "5.00"), ("SYN-2", "70.10"), ("SYN-1", "6.00"), ("SYN-3", "20.00")], 1)]
    accepted(client, cid, [("a.csv", csv_rows(rows))], scope_bank=None)
    tools = _case_tools(client, cid)
    text = _ask(tools, "summary", sql="select flow_no from ledger_rows where way='出'", by="currency,way,peer_account,peer_name")
    # A background review reads the accounts and the sums; a name is text it is not shown unless the question
    # is about the name (`case_database_review._seen`).
    hidden = "〔有文字，未展示〕"
    assert [line.split(" | ")[3:5] + [line.split(" | ")[8]] for line in _lines(text)] == [
        ["SYN-2", hidden, "70.10"], ["SYN-3", hidden, "20.00"], ["SYN-1", hidden, "11.00"]]
    canvas = _canvas({"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)})
    assert "最多的：SYN-2名，CNY 70.10" in _ask(canvas, "summary", payer="本方", by="对方")
    case_database.release(cid)


def test_canvas_opens_a_record_by_its_number_and_an_empty_answer_names_the_extent(books):
    scope, _ = books
    tools = _canvas(scope)
    assert "本案共 7 条流水，时间 2026-01-01 至 2026-01-01（这天也在内，SQL 的终点写 time < '2026-01-02'），币种 CNY、USD，本方账户 2 个。" in _ask(tools, "schema")
    number = _ask(tools, "query", sql="select flow_no from ledger_rows where trade_no='SYN-P1'").splitlines()[1]
    # Both deliveries of the record, and nothing of another one.
    lines = _lines(_ask(tools, "drill", handle=number))
    assert [line.split(" | ")[1] for line in lines] == [number] * 2
    assert "100.01" in _ask(tools, "drill", handle=lines[0].split()[0])
    assert "不等于没有发生。本案共 7 条流水" in _ask(
        tools, "query", sql="select flow_no from ledger_rows where \"time\"<'2025-01-01'")
    assert "没有查到符合条件的流水" in _ask(tools, "summary", when="2024年")
    lent = _tools(scope)
    _ask(lent, "schema")
    # The background review keeps to handles it was given: its schema has no such form, nor does the reader accept one.
    assert not wire.handle_pattern(lent["case_db_drill"].input_schema["properties"]["handle"]).fullmatch(number)
    with pytest.raises(case_database.QueryError):
        drill.Drill(lambda flow: True, 50, 1500).read(None, {"handle": number})


def test_stored_columns_beside_the_key_select_the_same_records(books):
    tools = _tools(books[0])
    _ask(tools, "schema")
    plain, wider = (_lines(_ask(tools, "summary", sql=f"select {columns} from ledger_rows where way='出'", by="currency,way"))
                    for columns in ("flow_no", "currency, amount, flow_no"))
    assert [line.split(" | ")[1:] for line in plain] == [line.split(" | ")[1:] for line in wider]
    for columns in ("amount", "flow_no, flow_no", "flow_no, amount*2"):
        text, receipt = tools["case_db_summary"].run({"sql": f"select {columns} from ledger_rows", "by": "currency"})
        assert receipt["numbers"]["refused"] == 1, text


def test_a_count_of_nothing_and_an_unknown_number_say_so(books):
    tools = _canvas(books[0])
    _ask(tools, "schema")
    for sql in ("select count(*) from ledger_rows where way='无'",
                "select count(*), sum(amount) from ledger_rows where currency='CNY' and way='无'"):
        assert "不等于没有发生" in _ask(tools, "query", sql=sql)
    assert "没有查到" not in _ask(tools, "query", sql="select count(*) from ledger_rows")
    assert "没有这个流水号" in _ask(tools, "drill", handle="999999")


def test_a_canvas_question_needs_no_schema_and_leaves_counts_only_in_the_log(books, database):
    text = _ask(_canvas(books[0]), "summary", party="SYN-B")
    assert "| CNY |" in text and "| USD |" in text
    lent = _tools(books[0])
    # A background review's task lists the tables (`review.BRIEF`): its first summary is answered too, with no
    # schema call before it.
    first = lent["case_db_summary"].run({"sql": "select flow_no from ledger_rows", "by": "currency"})
    assert "| CNY |" in first[0] and "| USD |" in first[0] and not first[1]["numbers"].get("refused")
    log = database.DATA_DIR / "logs" / "case-query.jsonl"
    assert not log.exists() or all(value not in log.read_text(encoding="utf-8") for value in ("select ", "100.01", "SYN-", ".csv"))


def test_an_unknown_balance_is_not_reported_as_nothing_found(books):
    tools = _canvas(books[0])
    one = "select nullif(way, way) from ledger_rows limit 1"
    assert "没有查到" not in _ask(tools, "query", sql=one)
    assert "没有查到" in _ask(tools, "query", sql="select count(*) from ledger_rows where flow_no=-1")
