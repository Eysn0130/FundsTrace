"""Review tools read the bound synthetic ledgers, never a model-supplied case, amount or clock."""
import json

import pytest

from app import analysis_snapshot, db
from app.services.decisions import evidence, evidence_pair, evidence_trace, investigate
from test_cross_source_support import register, withdraw
from test_decisions_evidence_pair import _bind
from test_ledger_mirror_pairs import ledger
from test_mirror_second_review import A, B, DAY, Z, book, row


def _pair(client, make_case, *, first="10:00:10", last="10:10:30"):
    cid = make_case("SYN closure review")
    for own, peer, sign, before, after in ((A, B, "借", 1000, 900), (B, A, "贷", 100, 200)):
        register(client, cid, book(f"{own}.csv", [
            row("09:40:30", own, Z, "贷", 1, before),
            row(first if own == A else "10:00:11", own, peer, sign, 100, after),
            row(last, own, Z, "贷", 1, after + 1)]))
    ids = [str(item["id"]) for item in db.q_raw(
        "select id from effective_flows where case_id=? and amount=100 order by trade_time", [cid])]
    return _bind(cid, ids)


def _arrival(client, make_case, records):
    cid = make_case("SYN balance recount")
    source = register(client, cid, ledger("arrival.csv", [f"{DAY} {clock},{B},{peer},{way},{amount},{balance}"
                                                            for clock, peer, way, amount, balance in records]))
    anchor = db.q_raw("select id from effective_flows where case_id=? and payer_account=?", [cid, A])[0]
    return {"case_id": cid, "anchor_id": str(anchor["id"]), "analysis_revision": analysis_snapshot.revision(cid)}, source


def test_interval_is_bound_to_both_original_ledgers_and_exposes_no_decision(client, make_case):
    binding = _pair(client, make_case)
    target = {"record": 1, "other": 2}
    tool = evidence_pair.TOOLS["interval_closure"]
    found = tool.run(binding, target)
    assert found.numbers["closed_ledgers"] == 2 and "两侧" in found.text and "闭合" in found.text
    assert "同一笔" not in found.text and len(found.text) <= 300 and not found.truncated
    assert len(set(found.cited)) == 6 and found == tool.run(binding, target)
    for bad in ({"record": 1, "other": 1}, {"record": 2, "other": 3}, {**target, "case_id": 0}):
        with pytest.raises(evidence_pair.ArgumentError):
            tool.run(binding, bad)
    with pytest.raises(evidence.Unavailable, match="stale"):
        tool.run({**binding, "analysis_revision": "0" * 32}, target)
    assert evidence_pair.schema("interval_closure", 1) is None


def test_minute_cell_widens_the_required_interval(client, make_case):
    # 10:02:30 does not bracket a minute that can extend to 10:00:59 plus two minutes.
    binding = _pair(client, make_case, first=f"{DAY} 10:00", last="10:02:30")
    found = evidence_pair.TOOLS["interval_closure"].run(binding, {"record": 1, "other": 2})
    assert found.numbers["closed_ledgers"] == 0 and "未证" in found.text and "缺窗前或窗后记录" in found.text
    assert "仅分钟" in evidence_pair.TOOLS["group_list"].run(binding, {}).text


def test_recount_preserves_cents_marks_breaks_and_retains_only_positions_in_the_receipt(client, make_case):
    binding, source = _arrival(client, make_case, [
        ("10:00:10", A, "贷", "100.00", "90071992547409.93"),
        ("10:00:20", Z, "借", "0.01", "90071992547409.92"),
        ("10:00:30", Z, "贷", "3.01", "90071992547412.94"),
        ("10:00:40", Z, "借", "2.00", "")])
    tool = evidence_trace.TOOLS["balance_recount"]
    found = tool.run(binding, {"window": "day"})
    assert [found.numbers[k] for k in ("matches", "mismatches", "unknown")] == [1, 1, 1]
    assert "90071992547409.92" in found.text and "90071992547412.93" in found.text and "余额缺失" in found.text
    assert len(found.text) <= 1500 and not found.truncated
    assert len(found.cited) == 4 and {place[0] for place in found.cited} == {source["source_id"]}
    schemas = {name: evidence_trace.schema(name) for name in evidence_trace.TOOLS}
    bound = {t.name: t for t in investigate.as_review_tools(evidence_trace.TOOLS, schemas, binding)}
    text, receipt = bound["balance_recount"].run({"window": "day"})
    assert text == found.text and "900719925" not in json.dumps(receipt)
    assert withdraw(client, binding["case_id"], source) == 200
    with pytest.raises(evidence.Unavailable, match="stale"):
        tool.run(binding, {"window": "day"})


def test_minute_overlap_and_missing_balance_never_prove_a_step(client, make_case):
    binding, _ = _arrival(client, make_case, [
        ("10:00:10", A, "贷", "100.00", "100.00"),
        ("10:00", Z, "借", "100.00", "0.00")])
    for name in ("balance_recount", "window_outflows"):
        found = evidence_trace.TOOLS[name].run(binding, {"window": "day"})
        assert "仅分钟" in found.text and "先后不定" in found.text
    assert found.numbers["outflows"] == 1
    counted = evidence_trace.TOOLS["balance_recount"].run(binding, {"window": "day"})
    assert counted.numbers["matches"] == 0 and counted.numbers["unknown"] == 1
    for bad in ({"window": "month"}, {"window": "day", "anchor_id": "2"}, {"window": 1}):
        with pytest.raises(evidence_pair.ArgumentError):
            evidence_trace.TOOLS["balance_recount"].run(binding, bad)


def test_read_only_tool_rejects_a_missing_original_member_and_a_foreign_anchor(client, make_case):
    pair = _pair(client, make_case)
    trace, source = _arrival(client, make_case, [("10:00:10", A, "贷", "100.00", "100.00")])
    closure = evidence_pair.TOOLS["interval_closure"]
    recount = evidence_trace.TOOLS["balance_recount"]
    target = {"record": 1, "other": 2}
    with db.read_snapshot():
        assert closure.run(pair, target).numbers["closed_ledgers"] == 2
        assert recount.run(trace, {"window": "day"}).numbers["steps"] == 0
    with pytest.raises(evidence.Unavailable, match="stale"):
        recount.run({**trace, "anchor_id": pair["member_ids"][0]}, {"window": "day"})
    for bad in ("9" * 40, "0", True):
        with pytest.raises(evidence.Unavailable, match="binding_invalid"):
            recount.run({**trace, "anchor_id": bad}, {"window": "day"})
    # Simulate lost registration while the synthetic flows and revision are still present.
    db.x("delete from import_members where case_id=? and source_id=?", [trace["case_id"], source["source_id"]])
    with pytest.raises(evidence.Unavailable, match="source_unavailable"):
        recount.run(trace, {"window": "day"})
    db.x("delete from import_members where case_id=?", [pair["case_id"]])
    with pytest.raises(evidence.Unavailable, match="source_unavailable"):
        closure.run(pair, target)


def test_recount_caps_details_and_uses_the_complete_count(client, make_case):
    trace, _ = _arrival(client, make_case, [
        ("10:00:10", A, "贷", "100.00", "100.00"),
        *[(f"10:00:{10 + i}", Z, "借", "1.00", f"{100 - i}.00") for i in range(1, 15)]])
    found = evidence_trace.TOOLS["balance_recount"].run(trace, {"window": "day"})
    assert found.numbers["steps"] == found.numbers["matches"] == found.numbers["chain_links"] == 14
    assert found.truncated and found.numbers["listed"] == 12 and "另2步未列" in found.text
    assert len(found.cited) == 13 and len(found.text) <= 1500


def test_mixed_clocks_refuse_closure_and_balance_order(client, make_case):
    cid = make_case("SYN clocks")
    register(client, cid, ledger("first.csv", [
        f"{DAY}T10:00:00+08:00,{A},{B},借,100.00,900.00",
        f"{DAY}T10:01:00+08:00,{B},{Z},借,10.00,90.00"]))
    register(client, cid, ledger("second.csv", [f"{DAY} 10:00:00,{B},{A},贷,100.00,100.00"]))
    ids = [str(item["id"]) for item in db.q_raw(
        "select id from effective_flows where case_id=? and amount=100 order by trade_time_utc nulls last", [cid])]
    pair = _bind(cid, ids)
    closure = evidence_pair.TOOLS["interval_closure"].run(pair, {"record": 1, "other": 2})
    assert "时间基准不同" in closure.text and "closed_ledgers" not in closure.numbers
    trace = {"case_id": cid, "anchor_id": ids[-1], "analysis_revision": pair["analysis_revision"]}
    found = evidence_trace.TOOLS["balance_recount"].run(trace, {"window": "day"})
    assert found.numbers["unknown"] == 1 and "先后不定" in found.text


def test_minute_ties_preserve_precision_and_interval_citations_are_bounded(client, make_case):
    cid = make_case("SYN broad window")
    register(client, cid, book("a.csv", [row("09:40:30", A, Z, "贷", 1, 1000),
                                         row("10:00:10", A, B, "借", 100, 900),
                                         *[row(f"10:00:{i + 10}", A, Z, "贷", 1, 900 + i) for i in range(1, 10)],
                                         row("10:10:30", A, Z, "贷", 1, 910)]))
    register(client, cid, book("b.csv", [row("09:40:30", B, Z, "贷", 1, 100),
                                         row("10:00:11", B, A, "贷", 100, 200),
                                         row(f"{DAY} 10:01", B, Z, "贷", 1, 201),
                                         row(f"{DAY} 10:01", B, Z, "贷", 1, 202),
                                         row("10:10:30", B, Z, "贷", 1, 203)]))
    ids = [str(item["id"]) for item in db.q_raw(
        "select id from effective_flows where case_id=? and amount=100 order by trade_time", [cid])]
    found = evidence_pair.TOOLS["interval_closure"].run(_bind(cid, ids), {"record": 1, "other": 2})
    assert found.numbers["closed_ledgers"] == 2 and "引文未列" in found.text and len(found.text) <= 300
    assert found.truncated and len(found.cited) == evidence_pair.MAX_ITEMS
    minute = [str(item["id"]) for item in db.q_raw(
        "select id from effective_flows where case_id=? and balance in (201,202)", [cid])]
    listed = evidence_pair.TOOLS["group_list"].run(_bind(cid, minute), {})
    # The balances post 201 before 202: the source states the order within the minute.
    assert "同一分钟，原件写明在其后" in listed.text and "10:01:00" not in listed.text


@pytest.mark.parametrize("carrier", ["plain", "directory"])
def test_bound_interval_and_the_mirror_rule_share_external_evidence(client, make_case, carrier):
    from test_ledger_mirror_pairs import counted
    from test_w5_external_proof import directory_contrast

    cid = make_case("SYN W5 tool and product " + carrier)
    directory_contrast(client, cid, carrier, paid="10:00", first="10:02:50", last="10:02:51")
    assert counted(client, cid) == (9, [{"currency": "CNY", "amount": "454.00"}], 1)
    tool = evidence_pair.TOOLS["interval_closure"]
    for amount, closed in ((100, 0), (50, 2)):
        ids = [str(item["id"]) for item in db.q_raw("""select id from effective_flows
            where case_id=? and raw_payer_account='SYN-A-0001' and raw_payee_account='SYN-B-0002' and amount=?
            order by trade_time""", [cid, amount])]
        assert len(ids) == 2
        result = tool.run(_bind(cid, ids), {"record": 1, "other": 2})
        assert result.numbers["closed_ledgers"] == closed
        if amount == 100:
            assert "09:58:00" in result.text and "10:02:59.999999" in result.text


def test_directory_closure_rejects_a_name_conflict_even_with_matching_numbers(client, make_case):
    from test_mirror_directory_carrier import PAY, RECEIVE, _book, _folder

    cid = make_case("SYN unverified directory link")
    _folder(client, cid, _book("payer.csv", PAY + ",,"), _book("payee.csv", RECEIVE.replace("甲", "丙") + ",,"))
    ids = [str(item["id"]) for item in db.q_raw("select id from effective_flows where case_id=?", [cid])]
    assert len(ids) == 2
    with pytest.raises(evidence_pair.ArgumentError, match="相互对应"):
        evidence_pair.TOOLS["interval_closure"].run(_bind(cid, ids), {"record": 1, "other": 2})


def test_w5_translates_the_same_window_back_to_each_ledgers_own_offset(client, make_case):
    from test_ledger_mirror_pairs import counted

    cid = make_case("SYN W5 on two zoned clocks")
    # Both books begin hours before the pair and end hours after it: beside the ends of the two books it would wait
    # for an answer (mirror_doubts.beside_ends).
    for own, peer, sign, before, after, clock, offset in (
            (A, B, "借", 1000, 900, 10, "+08:00"), (B, A, "贷", 100, 200, 2, "+00:00")):
        register(client, cid, book(f"{own}.csv", [
            row(f"{DAY}T{clock - 2:02d}:09:05{offset}", own, Z, "贷", 1, before),
            row(f"{DAY}T{clock:02d}:15:10{offset}", own, peer, sign, 100, after),
            row(f"{DAY}T{clock + 2:02d}:22:10{offset}", own, Z, "贷", 1, after + 1)]))
    assert counted(client, cid) == (5, [{"currency": "CNY", "amount": "104.00"}], 1)
    ids = [str(item["id"]) for item in db.q_raw("select id from effective_flows where case_id=? and amount=100", [cid])]
    result = evidence_pair.TOOLS["interval_closure"].run(_bind(cid, ids), {"record": 2, "other": 1})
    assert result.numbers["closed_ledgers"] == 2
    assert "02:13:10" in result.text and "02:17:10.999999" in result.text and "UTC" in result.text


@pytest.mark.parametrize("other,expected", [(False, 2), (True, 1)])
def test_closure_reserves_only_the_identified_cross_day_counterpart(client, make_case, other, expected):
    from test_ledger_mirror_pairs import counted
    from test_mirror_second_review import gap_books

    cid = make_case("SYN named three-day witness")
    for member in gap_books("", "", "SYN-SHARED-1", "SYN-SHARED-1"):
        register(client, cid, member)
    ids = [str(item["id"]) for item in db.q_raw("select id from effective_flows where case_id=? and amount=100", [cid])]
    if other:
        register(client, cid, book("third.csv", [row("2041-01-03 12:00:00", "SYN-C-0003", A, "借", 7, 500)]))
    # The shared serial accounts for the 100.00 booking on the next day only.
    assert counted(client, cid) == ((7, [{"currency": "CNY", "amount": "211.00"}], 0) if other
                                    else (5, [{"currency": "CNY", "amount": "104.00"}], 1))
    result = evidence_pair.TOOLS["interval_closure"].run(_bind(cid, ids), {"record": 1, "other": 2})
    assert result.numbers["closed_ledgers"] == expected
