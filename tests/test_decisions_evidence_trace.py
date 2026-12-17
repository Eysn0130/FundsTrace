"""Read-only evidence tools of the trace review steps on synthetic records (2+1)."""
from datetime import datetime

import pytest

from app import analysis_snapshot, db
from app.services.decisions import evidence, evidence_pair, evidence_trace
from app.services.decisions.evidence_pair import ArgumentError, Record
from app.services.decisions.evidence_trace import Ledger, window_outflows
from test_ledger_mirror_pairs import ledger
from test_cross_source_support import register


def _row(id, way, stamp, amount, *, day_only=False, counterpart="SYN-C", balance=None):
    return Record(id=id, side="payee" if way == "in" else "payer", way=way, account="SYN-B", counterpart=counterpart,
                  time=stamp, day_only=day_only, utc=False, amount=amount, currency="CNY", balance=balance,
                  source=("S", int(id)), wall=stamp)


_IN = _row("1", "in", datetime(2026, 1, 1, 10), "100.00", counterpart="SYN-A")
_LEDGER = Ledger(_IN, (
    _row("0", "out", datetime(2026, 1, 1, 9), "7.00"),
    _IN,
    _row("2", "out", datetime(2026, 1, 1, 10), "30.00"),
    _row("3", "out", datetime(2026, 1, 1), "100.00", day_only=True),
    _row("4", "in", datetime(2026, 1, 2, 8), "50.00"),
    _row("5", "out", datetime(2026, 1, 3, 9), "100.00", counterpart="SYN-D", balance="20.00"),
    _row("6", "out", datetime(2026, 1, 6, 9), "1.00"),
))


def test_window_outflows_list_the_outflows_in_order_and_count_the_arrivals_between():
    day = window_outflows(_LEDGER, "day")
    three = window_outflows(_LEDGER, "3days")

    assert day.text == ('"SYN-B"于2026-01-01 10:00:00收100.00CNY（来自"SYN-A"），当天本账本同币种流出2笔（其中与收入同额1笔），'
                        '其间另有收入0笔：2026-01-01 10:00:00 出30.00CNY（同一时刻，先后不定） 去向"SYN-C"；'
                        '2026-01-01（仅日期） 出100.00CNY（仅日期，先后不定） 去向"SYN-C"。')
    assert three.numbers == {"outflows": 3, "equal_amount": 2, "other_arrivals": 1,
                             "arrivals_order_unknown": 0, "order_unknown": 1,
                             "other_basis": 0, "same_instant": 1, "stated_after": 0, "listed": 3}
    assert three.cited == (("S", 1), ("S", 2), ("S", 3), ("S", 5))
    assert window_outflows(_LEDGER, "7days").numbers["outflows"] == 4


def test_a_wrong_window_gets_one_actionable_line():
    for target in ({}, {"window": "week"}, {"window": []}):
        with pytest.raises(ArgumentError) as raised:
            evidence_trace.check("window_outflows", target)
        assert str(raised.value) in ("window_outflows 的参数须正好是：window。", "window 须是 day、3days、7days 之一。")
    assert evidence_trace.schema("window_outflows")["properties"]["window"]["enum"] == ["day", "3days", "7days"]


def test_a_bound_arrival_reads_its_ledger_from_the_case(client, make_case):
    cid = make_case("Synthetic trace window")
    register(client, cid, ledger("b.csv", [
        "2026-01-01 10:00:00,SYN-B-0002,SYN-A-0001,贷,100.00,600.00",
        "2026-01-01 11:00:00,SYN-B-0002,SYN-C-0003,借,100.00,500.00",
        "2026-01-05 11:00:00,SYN-B-0002,SYN-C-0003,借,1.00,499.00"]))
    rows = db.q_raw("select id,payee_account,self_account from effective_flows where case_id=? order by trade_time",
                    [cid])
    revision = analysis_snapshot.revision(cid)
    binding = {"case_id": cid, "anchor_id": str(rows[0]["id"]), "analysis_revision": revision}

    found = evidence_trace.TOOLS["window_outflows"].run(binding, {"window": "3days"})

    assert found.numbers["outflows"] == 1 and found.numbers["equal_amount"] == 1, found.text
    assert found == evidence_trace.TOOLS["window_outflows"].run(binding, {"window": "3days"})
    with pytest.raises(evidence.Unavailable) as raised:
        evidence_trace.TOOLS["window_outflows"].run({**binding, "anchor_id": str(rows[1]["id"])}, {"window": "day"})
    assert raised.value.args == ("not_an_arrival",)
    with pytest.raises(evidence.Unavailable) as raised:
        evidence_trace.TOOLS["window_outflows"].run({**binding, "analysis_revision": "0" * 32}, {"window": "day"})
    assert raised.value.args == ("stale",)


def test_an_arrival_with_only_a_date_says_it_is_the_arrival_whose_time_is_missing():
    arrival = _IN._replace(time=datetime(2026, 1, 1), day_only=True, wall=datetime(2026, 1, 1))
    found = window_outflows(Ledger(arrival, (arrival, _row("2", "out", datetime(2026, 1, 1, 10), "30.00"))), "day")

    assert "（到账仅日期，先后不定）" in found.text and found.numbers["order_unknown"] == 1


def test_rows_under_the_other_time_basis_are_listed_and_never_ordered_against_the_arrival(client, make_case):
    cid = make_case("Synthetic trace mixed basis")
    register(client, cid, ledger("b1.csv", ["2026-01-01 10:00:00,SYN-B-0002,SYN-A-0001,贷,100.00,600.00",
                                            "2026-01-01 09:00:00,SYN-B-0002,SYN-C-0003,借,5.00,500.00"]))
    register(client, cid, ledger("b2.csv", ["2026-01-01T12:00:00+08:00,SYN-B-0002,SYN-C-0003,借,100.00,500.00",
                                            "2026-01-01T09:30:00+08:00,SYN-B-0002,SYN-A-0001,贷,100.00,600.00"]))
    rows = {(row["amount"], row["utc"]): str(row["id"]) for row in db.q_raw(
        "select id,cast(amount as varchar) amount,trade_time_utc is not null utc from effective_flows where case_id=?",
        [cid])}
    revision = analysis_snapshot.revision(cid)

    plain = evidence_trace.TOOLS["window_outflows"].run(
        {"case_id": cid, "anchor_id": rows["100.00", False], "analysis_revision": revision}, {"window": "day"})
    offset = evidence_trace.TOOLS["window_outflows"].run(
        {"case_id": cid, "anchor_id": rows["100.00", True], "analysis_revision": revision}, {"window": "day"})

    assert (plain.numbers["outflows"], plain.numbers["other_basis"], plain.numbers["equal_amount"]) == (1, 2, 1), \
        plain.text
    assert "（时间基准不同，先后不可比）" in plain.text
    assert (offset.numbers["outflows"], offset.numbers["other_basis"]) == (2, 2), offset.text


def test_arrivals_of_unknown_order_are_counted_apart():
    found = window_outflows(Ledger(_IN, (_IN, _row("7", "in", datetime(2026, 1, 1), "9.00", day_only=True),
                                         _row("8", "in", datetime(2026, 1, 1, 11), "8.00"))), "day")

    assert "其间另有收入2笔（其中1笔与到账先后不定或不可比）" in found.text, found.text
    assert (found.numbers["other_arrivals"], found.numbers["arrivals_order_unknown"]) == (2, 1)


def _zoned(id, way, utc, wall, amount):
    return _row(id, way, utc, amount)._replace(utc=True, wall=wall)


def test_one_offset_ledger_counts_the_day_its_original_writes():
    # +08:00: 07:00 is 23:00 UTC the day before; 09:00 the same morning is 01:00 UTC.
    arrival = _zoned("1", "in", datetime(2026, 1, 1, 23), datetime(2026, 1, 2, 7), "100.00")
    later = _zoned("2", "out", datetime(2026, 1, 2, 1), datetime(2026, 1, 2, 9), "100.00")

    found = window_outflows(Ledger(arrival, (arrival, later)), "day")

    assert found.numbers["outflows"] == 1 and "当天（按到账原件所写日期计）" in found.text, found.text


def test_rows_of_another_offset_are_moved_to_the_arrival_offset():
    # Arrival at -01:00 writes 01-01 23:30 (UTC 01-02 00:30): seven days run to 01-07. +01:00 rows writing
    # 01-08 00:30 and 01-08 01:59 are 01-07 22:30 and 23:59 at the arrival's offset, inside; one writing
    # 01-08 02:30 is 01-08 00:30 there, outside.
    arrival = _zoned("1", "in", datetime(2026, 1, 2, 0, 30), datetime(2026, 1, 1, 23, 30), "100.00")
    late = _zoned("2", "out", datetime(2026, 1, 7, 23, 30), datetime(2026, 1, 8, 0, 30), "100.00")
    edge = _zoned("4", "out", datetime(2026, 1, 8, 0, 59), datetime(2026, 1, 8, 1, 59), "2.00")
    past = _zoned("3", "out", datetime(2026, 1, 8, 1, 30), datetime(2026, 1, 8, 2, 30), "1.00")

    found = window_outflows(Ledger(arrival, (arrival, late, edge, past)), "7days")

    assert (found.numbers["outflows"], found.numbers["equal_amount"]) == (2, 1), found.text
    assert "（原件写2026-01-01 23:30:00）" in found.text


def test_the_read_reaches_rows_another_offset_writes_a_day_past_the_window(client, make_case):
    cid = make_case("Synthetic trace two offsets")
    register(client, cid, ledger("b.csv", ["2026-01-01T23:30:00-01:00,SYN-B-0002,SYN-A-0001,贷,100.00,600.00",
                                           "2026-01-08T00:30:00+01:00,SYN-B-0002,SYN-C-0003,借,100.00,500.00"]))
    anchor = next(str(row["id"]) for row in db.q_raw(
        "select id from effective_flows where case_id=? and balance=600", [cid]))

    found = evidence_trace.TOOLS["window_outflows"].run(
        {"case_id": cid, "anchor_id": anchor, "analysis_revision": analysis_snapshot.revision(cid)},
        {"window": "7days"})

    assert found.numbers["outflows"] == 1, found.text


def _question_case(client, make_case):
    cid = make_case("Synthetic trace question records")
    register(client, cid, ledger("b.csv", [
        "2026-01-01 10:00:00,SYN-B-0002,SYN-A-0001,贷,100.00,600.00",
        "2026-01-01 11:00:00,SYN-B-0002,SYN-C-0003,借,100.00,500.00",
        "2026-01-02 09:00:00,SYN-B-0002,SYN-D-0004,借,100.00,400.00"]))
    register(client, cid, ledger("c.csv", [
        "2026-01-01 11:00:00,SYN-C-0003,SYN-B-0002,贷,100.00,100.00",
        "2026-01-09 11:00:00,SYN-C-0003,SYN-E-0005,借,100.00,0.00"]))
    rows = {(row["self_account"], str(row["trade_time"])): str(row["id"]) for row in db.q_raw(
        "select id,self_account,trade_time from effective_flows where case_id=?", [cid])}
    binding = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid),
               "anchor_id": rows["SYN-B-0002", "2026-01-01 10:00:00"],
               "record_ids": [rows["SYN-B-0002", "2026-01-01 11:00:00"], rows["SYN-B-0002", "2026-01-02 09:00:00"]]}
    return cid, rows, binding


def test_counterpart_cells_reread_the_other_end_and_its_own_ledger(client, make_case):
    _cid, rows, binding = _question_case(client, make_case)
    tool = evidence_trace.RECORD_TOOLS["counterpart_cells"]

    found = tool.run(binding, {"record": 1})

    assert found == tool.run(binding, {"record": 1})
    assert found.numbers == {"counter_columns": 1, "blank_cells": 0, "mirror_rows": 1, "counter_ledger_rows": 2}, \
        found.text
    assert '列3"对方账号"="SYN-C-0003"' in found.text and "原第3行" in found.text, found.text
    assert found.cited[0][2] == 3 and len(found.cited) == 2
    none = tool.run(binding, {"record": 2})
    assert "counter_ledger_rows" in none.numbers and none.numbers["counter_ledger_rows"] == 0, none.text
    assert "本案没有对方" in none.text
    # Numbers and citations never carry an original value.
    assert all(type(value) is int for value in found.numbers.values())
    assert all(type(part) in (str, int) and "SYN-" not in str(part) for place in found.cited for part in place)


def test_same_amount_rivals_sort_rows_by_ledger_and_mark_the_question(client, make_case):
    _cid, rows, binding = _question_case(client, make_case)
    tool = evidence_trace.RECORD_TOOLS["same_amount_rivals"]

    day = tool.run(binding, {"record": 1, "window": "day"})
    wide = tool.run(binding, {"record": 1, "window": "10days"})

    assert day.numbers == {"rows": 2, "own_ledger": 1, "counter_ledger": 1, "other_ledgers": 0,
                           "in_question": 1, "listed": 2}, day.text
    assert "本账本（本题到账）" in day.text, day.text
    assert (wide.numbers["rows"], wide.numbers["own_ledger"], wide.numbers["counter_ledger"],
            wide.numbers["in_question"]) == (4, 2, 2, 2), wide.text
    assert wide == tool.run(binding, {"record": 1, "window": "10days"})


def test_record_tools_refuse_a_record_or_binding_outside_the_question(client, make_case):
    _cid, rows, binding = _question_case(client, make_case)
    tool = evidence_trace.RECORD_TOOLS["counterpart_cells"]
    with pytest.raises(ArgumentError):
        tool.run(binding, {"record": 3})
    with pytest.raises(ArgumentError):
        evidence_trace.RECORD_TOOLS["same_amount_rivals"].run(binding, {"record": 0, "window": "week"})
    with pytest.raises(evidence.Unavailable) as raised:
        tool.run({key: value for key, value in binding.items() if key != "record_ids"}, {"record": 0})
    assert raised.value.args == ("binding_invalid",)
    # A candidate of another ledger is not this question's.
    other = rows["SYN-C-0003", "2026-01-09 11:00:00"]
    with pytest.raises(evidence.Unavailable):
        tool.run({**binding, "record_ids": [other]}, {"record": 1})
    assert evidence_trace.schema("same_amount_rivals", 3)["properties"]["record"]["enum"] == [0, 1, 2]
    assert set(evidence_trace.TOOLS) == {"window_outflows", "balance_recount"}


def test_record_tools_show_numbers_as_written_never_internal_ledger_keys(client, make_case):
    from test_event_import import csv_rows
    from test_folder_evidence import accepted
    from test_principal_network_api import own

    cid = make_case("Synthetic trace typed entities")
    accepted(client, cid, [("synthetic-network.csv", csv_rows([
        own("SYN-B", "SYN-A", "SYN-B", "SYN-E1", 0, "100.00"),
        own("SYN-B", "SYN-B", "SYN-C", "SYN-E2", 1, "0.00"),
        own("SYN-C", "SYN-B", "SYN-C", "SYN-E2", 1, "100.00")]))], scope_bank=None)
    rows = db.q_raw("""select id,raw_self_account,raw_payer_account,raw_payee_account,self_account
        from effective_flows where case_id=? order by trade_time,id""", [cid])
    arrival = next(row for row in rows if row["raw_self_account"] == "SYN-B" and row["raw_payer_account"] == "SYN-A")
    outflow = next(row for row in rows if row["raw_self_account"] == "SYN-B" and row["raw_payee_account"] == "SYN-C")
    assert arrival["self_account"].startswith("fte_")  # the ledger key is an internal identity key
    binding = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid),
               "anchor_id": str(arrival["id"]), "record_ids": [str(outflow["id"])]}

    found = [evidence_trace.RECORD_TOOLS["counterpart_cells"].run(binding, {"record": 1}),
             evidence_trace.RECORD_TOOLS["same_amount_rivals"].run(binding, {"record": 1, "window": "day"}),
             evidence_trace.TOOLS["window_outflows"].run(binding, {"window": "day"})]

    assert found[0].numbers["counter_columns"] >= 1 and found[0].numbers["mirror_rows"] == 1, found[0].text
    assert "\"收款账号\"=\"SYN-C\"" in found[0].text, found[0].text
    assert '对方"SYN-C"自己的账本' in found[0].text
    assert found[1].numbers["counter_ledger"] == 1 and '对方"SYN-' in found[1].text, found[1].text
    assert '"SYN-B"于' in found[2].text and '去向"SYN-C"' in found[2].text, found[2].text
    assert not any("fte_" in item.text for item in found)


def test_counterpart_cells_search_the_other_ledger_as_far_as_the_check_does(client, make_case):
    # One horizon for the tool and the check of a written counterparty: a mirror 3 days off is shown, 4 is not.
    cid = make_case("Synthetic trace counter horizon")
    register(client, cid, ledger("b.csv", [
        "2026-01-01 10:00:00,SYN-B-0002,SYN-A-0001,贷,100.00,600.00",
        "2026-01-05 11:00:00,SYN-B-0002,SYN-C-0003,借,100.00,500.00"]))
    register(client, cid, ledger("c.csv", [
        "2026-01-08 11:00:00,SYN-C-0003,SYN-B-0002,贷,100.00,100.00",
        "2026-01-09 11:00:00,SYN-C-0003,SYN-B-0002,贷,100.00,200.00",
        "2026-01-20 11:00:00,SYN-C-0003,SYN-E-0005,借,100.00,100.00"]))
    rows = {(row["self_account"], str(row["trade_time"])): str(row["id"]) for row in db.q_raw(
        "select id,self_account,trade_time from effective_flows where case_id=?", [cid])}
    binding = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid),
               "anchor_id": rows["SYN-B-0002", "2026-01-01 10:00:00"],
               "record_ids": [rows["SYN-B-0002", "2026-01-05 11:00:00"]]}

    found = evidence_trace.RECORD_TOOLS["counterpart_cells"].run(binding, {"record": 1})

    assert evidence_trace.COUNTER_HORIZON == 3
    assert found.numbers["mirror_rows"] == 1 and "前后3天内" in found.text, found.text


def test_number_places_gives_positions_and_counts_by_role_never_a_value(client, make_case):
    cid, _rows, _binding = _question_case(client, make_case)

    found = evidence_trace.number_places(cid, " SYN-C-0003 ")

    # The whole number, keyed as the identity vocabulary keys it: blanks and hyphens dropped.
    assert found == evidence_trace.number_places(cid, "SYNC0003")
    # c.csv is its own ledger (two rows); b.csv writes it as the other end of an outflow.
    assert {key: found.numbers[key] for key in ("as_own", "as_end", "as_text", "as_cells")} == {
        "as_own": 2, "as_end": 1, "as_text": 0, "as_cells": 0}, found.text
    assert found.numbers["records"] == 3 and len(found.cited) == 3
    assert found.text.index("作为本案某本账的本方：") < found.text.index("在对方账号或卡号列：")
    assert all(type(part) in (str, int) and "SYN-" not in str(part) for place in found.cited for part in place)
    assert "SYN-" not in found.text and found.text.endswith(evidence_trace.NOT_SEARCHED + "。")
    # A registered text field that writes it among other words counts; a longer number that contains it does not.
    db.x("update flows set summary='转 SYN-C-0003 货款' where case_id=? and payee_account='SYN-D-0004'", [cid])
    db.x("update flows set summary='SYN-C-00031' where case_id=? and payee_account='SYN-E-0005'", [cid])
    texted = evidence_trace.number_places(cid, "SYN-C-0003")
    assert texted.numbers["as_text"] == 1 and "摘要" in texted.text, texted.text
    # Full-width spellings are the same number, as NFKC reads them (the SQL sieve narrows them first).
    db.x("update flows set summary='转ＳＹＮ－Ｃ－０００３' where case_id=? and payee_account='SYN-E-0005'", [cid])
    assert evidence_trace.number_places(cid, "SYN-C-0003").numbers["as_text"] == 2
    # A stored issued-number cell that writes it.
    [record] = db.q_raw("select source_id,member_path,source_row from import_records where case_id=? order by source_id,record_no limit 1",
                        [cid])
    db.x("""insert into source_number_cells(case_id,source_id,member_path,source_row,header_row,header_width,column_index,
            heading,literal,kind) values (?,?,?,?,1,6,7,'凭证号','付SYN-C-0003','issued')""",
         [cid, record["source_id"], record["member_path"], record["source_row"]])
    celled = evidence_trace.number_places(cid, "SYN-C-0003")
    assert celled.numbers["as_cells"] == 1 and "凭证号" in celled.text, celled.text
    nowhere = evidence_trace.number_places(cid, "SYN-Z-9999")
    assert nowhere.numbers["places"] == 0 and nowhere.cited == () and evidence_trace.NOT_SEARCHED in nowhere.text


_OWN, _THEIRS, _ELSE = "6222000000000001", "6222000000000003", "6222000000000009"


def _counterparty_case(client, make_case, *, mirrors=True):
    cid = make_case("Synthetic counterparty question")
    register(client, cid, ledger("b.csv", [
        "2026-01-01 10:00:00,6222000000000001,6222000000000007,贷,100.00,600.00",
        f"2026-01-05 11:00:00,{_OWN},{_THEIRS},借,100.00,500.00"]))
    if mirrors:
        register(client, cid, ledger("c.csv", [
            f"2026-01-06 11:00:00,{_THEIRS},{_OWN},贷,100.00,100.00",
            f"2026-01-07 11:00:00,{_THEIRS},{_ELSE},贷,100.00,200.00",
            f"2026-01-20 11:00:00,{_THEIRS},{_OWN},贷,100.00,300.00"]))
    [row] = db.q_raw("select id from effective_flows where case_id=? and trade_time='2026-01-05 11:00:00'", [cid])
    own = evidence_pair.load(cid, [str(row["id"])], neighbours=False).records[0]
    from app.services.decisions import counterparty_numbers
    [number] = counterparty_numbers.external_numbers(cid, own)
    binding = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid), "record_id": str(row["id"]),
               "candidate": [number.column, number.start, number.end]}
    return cid, binding


def test_counterpart_cells_looks_up_the_number_asked_about_as_a_ledger(client, make_case):
    _cid, binding = _counterparty_case(client, make_case)
    tool = evidence_trace.COUNTERPARTY_TOOLS["counterpart_cells"]

    found = tool.run(binding, {})

    assert found == tool.run(binding, {})
    # Two rows within three days the other way; one writes us, one another party; the third is outside.
    assert {key: found.numbers[key] for key in ("counter_ledger_absent", "counter_ledger_rows", "mirror_rows",
                                                "mirror_names_us", "mirror_names_other", "mirror_names_blank")} == {
        "counter_ledger_absent": 0, "counter_ledger_rows": 3, "mirror_rows": 2, "mirror_names_us": 1,
        "mirror_names_other": 1, "mirror_names_blank": 0}, found.text
    assert "写的对方是别人" in found.text and "前后3天内" in found.text
    assert all(type(value) is int for value in found.numbers.values())
    assert "6222" not in found.text and all("6222" not in str(part) for place in found.cited for part in place)


def test_counterpart_cells_says_when_the_number_has_no_ledger_and_refuses_a_stale_place(client, make_case):
    _cid, binding = _counterparty_case(client, make_case, mirrors=False)
    tool = evidence_trace.COUNTERPARTY_TOOLS["counterpart_cells"]

    found = tool.run(binding, {})

    assert found.numbers["counter_ledger_absent"] == 1 and found.numbers["mirror_rows"] == 0
    assert "本案没有这个号码自己的账本" in found.text
    stale = {**binding, "candidate": [binding["candidate"][0], 0, 3]}
    for name in ("counterpart_cells", "number_places"):
        with pytest.raises(evidence.Unavailable):
            evidence_trace.COUNTERPARTY_TOOLS[name].run(stale, {})
    places = evidence_trace.COUNTERPARTY_TOOLS["number_places"].run(binding, {})
    assert places.numbers["as_end"] == 1 and evidence_trace.NOT_SEARCHED in places.text


def _tied_case(client, make_case, rows, arrival="amount=1000"):
    cid = make_case("Synthetic same-instant rows")
    register(client, cid, ledger("b.csv", rows))
    [arrival] = db.q_raw(f"select id from effective_flows where case_id=? and {arrival}", [cid])
    return cid, evidence_trace.load(cid, str(arrival["id"]))


def test_rows_of_one_instant_are_listed_in_the_order_a_newest_first_export_states(client, make_case):
    # Exported newest first: the two 10:00 outflows are written 50 then 100, but the balances post 100 first.
    cid, found = _tied_case(client, make_case, [
        "2026-01-01 10:00:00,SYN-B-0002,SYN-D-0004,借,50.00,850.00",
        "2026-01-01 10:00:00,SYN-B-0002,SYN-C-0003,借,100.00,900.00",
        "2026-01-01 09:00:00,SYN-B-0002,SYN-A-0001,贷,1000.00,1000.00"])

    assert [(row.amount, row.tie) for row in found.rows] == [("1000.00", ""), ("100.00", "stated"), ("50.00", "stated")]
    listed = window_outflows(found, "day")
    assert listed.text.index("出100.00CNY") < listed.text.index("出50.00CNY") and "原件写明先后" in listed.text
    recount = evidence_trace.balance_recount(cid, found, "day")
    assert (recount.numbers["matches"], recount.numbers["unknown"]) == (2, 0), recount.text


def test_rows_of_one_instant_no_source_orders_are_said_to_be_of_unknown_order(client, make_case):
    # No balances: nothing states which 10:00 outflow came first.
    cid, found = _tied_case(client, make_case, [
        "2026-01-01 09:00:00,SYN-B-0002,SYN-A-0001,贷,1000.00,",
        "2026-01-01 10:00:00,SYN-B-0002,SYN-C-0003,借,100.00,",
        "2026-01-01 10:00:00,SYN-B-0002,SYN-D-0004,借,50.00,"])

    assert [row.tie for row in found.rows] == ["", "open", "open"]
    assert window_outflows(found, "day").text.count("先后不定") == 2
    assert evidence_trace.balance_recount(cid, found, "day").numbers["matches"] == 0


def test_a_row_its_sources_put_before_the_arrival_at_its_instant_is_not_after_it(client, make_case):
    # One 10:00 instant, exported newest first; the balances put the outflow before the arrival.
    cid, found = _tied_case(client, make_case, [
        "2026-01-01 10:00:00,SYN-B-0002,SYN-A-0001,贷,1000.00,1900.00",
        "2026-01-01 10:00:00,SYN-B-0002,SYN-C-0003,借,100.00,900.00",
        "2026-01-01 09:00:00,SYN-B-0002,SYN-E-0005,贷,1000.00,1000.00"], arrival="balance=1900")

    assert found.arrival.tie == "stated"
    assert window_outflows(found, "day").numbers["outflows"] == 0


def test_a_row_its_sources_put_after_the_arrival_at_its_instant_is_counted_and_marked(client, make_case):
    # One 10:00 instant, exported newest first; the balances put the outflow after the arrival.
    cid, found = _tied_case(client, make_case, [
        "2026-01-01 10:00:00,SYN-B-0002,SYN-C-0003,借,100.00,1900.00",
        "2026-01-01 10:00:00,SYN-B-0002,SYN-A-0001,贷,1000.00,2000.00",
        "2026-01-01 09:00:00,SYN-B-0002,SYN-E-0005,贷,1000.00,1000.00"], arrival="balance=2000")

    listed = window_outflows(found, "day")
    assert (listed.numbers["outflows"], listed.numbers["stated_after"], listed.numbers["same_instant"]) == (1, 1, 0)
    assert "（同一时刻，原件写明在到账之后）" in listed.text, listed.text
    recount = evidence_trace.balance_recount(cid, found, "day")
    assert (recount.numbers["matches"], recount.numbers["unknown"]) == (1, 0), recount.text
