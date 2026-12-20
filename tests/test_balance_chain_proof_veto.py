"""A saved numeric balance and a closing order are separate pieces of evidence."""
from datetime import datetime
from decimal import Decimal

import pytest

from app import balance_chain
from app.services import tracing
from test_cross_source_support import register
from test_feedback_import_api import complete
from test_mirror_closed_side import GAP_BEFORE, _cell, _render
from test_mirror_closed_side_rule import _reopen, _rows
from test_mirror_second_review import flows, state
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, trace
from test_trace_direction_contradicted import _book
from test_trace_retained_until import _ROWS
from test_trace_route_split_block import _FORCED, _LATER, _start, _step


def _map_balance(client, cid, name, blob, heading):
    path = f"/api/v1/cases/{cid}/imports"
    view = client.post(path + "/preview", files={"file": (name, blob)}).raise_for_status().json()
    view = client.post(f"{path}/{view['import_id']}/preview", json={
        "mode": "B", "mapping": {**view["mapping"], "balance": heading}}).raise_for_status().json()
    assert view["mapping"]["balance"] == heading
    job = complete(client, cid, view)
    assert job["stage"] == "done"
    return job["result"]


@pytest.mark.parametrize("heading,duplicate,book", [
    ("余额【可用】", None, False), ("交易余额【对方】", None, False),
    ("账户余额《授信》", None, False), ("余额<日终>", None, False),
    ("余额【元】", None, True), ("余额【可用】（元）", None, False),
    ("交易余额（元）", None, True), ("余额[分]", None, True),
    ("余额【可用】", "manual", False), ("余额（分）", "same", True), ("余额（分）", "conflict", False),
])
def test_selected_balance_keeps_its_value_and_physical_role(client, make_case, database, heading, duplicate, book):
    cid = make_case()
    cell = _cell(382, [(0, 3), (45, 48)], extra=GAP_BEFORE)
    for name, blob in _render([cell]).items():
        if not name.startswith("A"):
            register(client, cid, (name, blob))
            continue
        # Select the last physical column when there are two same-named ones.
        lines = [line.split(",") for line in blob.decode().splitlines()]
        index = lines[0].index("余额")
        lines[0][index] = heading
        for line in lines[1:]:
            if "分" in heading:
                line[index] = str(int(Decimal(line[index]) * 100))
        if duplicate:
            for line in lines:
                line.append(line[index])
            if duplicate != "same":
                for line in lines[1:]:
                    line[index] = "777"
        label = f"{heading} [列{len(lines[0])}]" if duplicate else heading
        changed = "".join(",".join(line) + "\n" for line in lines).encode()
        result = _map_balance(client, cid, name, changed, label)
        [selected] = [item for item in result["table_summary"]["mapping_evidence"]
                      if item["field"] == "balance" and item["column"] == label]
        assert int(selected["column_index"]) == (len(lines[0]) if duplicate else index + 1)
        assert selected["unit_factor"] == ("0.01" if "分" in heading else "1")
    _reopen(database)
    assert {r["trade_no"]: r["balance"] for r in _rows(client, cid, cell)} == {
        r.serial: None if duplicate == "conflict" and r.side == "payer" else f"{r.balance:.2f}"
        for r in cell.rows if r.side in ("payer", "payee")}
    # Eight one-yuan bookends. Only a proven pair can remove a 300-yuan observation.
    assert state(client, cid) == ((10, "608.00", 0) if book else (12, "1208.00", 1))


@pytest.mark.parametrize("kind,heading", [
    ("retention", "余额【可用】"), ("equal", "余额【可用】"), ("split", "余额【可用】"),
    # 99 to 199 cents is only a one-yuan increase, not the 100-yuan receipt.
    ("retention", "余额【分】"),
])
def test_stored_figure_alone_cannot_certify_a_trace(client, make_case, database, kind, heading):
    cid = make_case()
    rows = {"retention": _ROWS,
            "equal": [*_FORCED[:2], *_LATER, ("10:00:00", C, "出", "100.03", "0.00")],
            "split": [*_FORCED[:3], *_LATER, _FORCED[-1]]}[kind]
    _map_balance(client, cid, "own.csv", _book(*rows).replace("余额".encode(), heading.encode(), 1), heading)
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    if heading == "余额【可用】":
        assert sorted(item["balance"] for item in flows(client, cid)) == sorted(row[-1] for row in rows)
    ids = rows_by(client, cid)
    anchor = ids[B, A, rows[1][3]]
    result = trace(client, cid, anchor)
    _reopen(database)
    step = _step(client, cid, anchor)
    if kind == "equal":
        assert result["picked_ids"] == [ids[A, C, "100.03"]]
        proof = step["proof"]
        assert (proof["grade"], proof["score"], proof["certain"]) == ("amount_match", 95, None)
    else:
        assert not result["picked_ids"] and step["status"] == "pending" and "proof" not in step
    assert tracing.route_receipt(cid, 0, anchor) is None


def _two_orders(client, make_case, reverse, competing, *, minute=False, copied=False):
    # Chronological balances 0,100,80,90,1 (or 2). On paper the debit
    # comes first. Only a tail of 1 can precede the 1-yuan debit ending at 0.
    rows = [("10:00:00", C, "出", "20.00", "80.00"),
            ("11:00:00", D, "进", "10.00", "90.00"),
            ("12:00:00", E, "出", "89.00", "1.00") if competing else ("12:00:00", E, "出", "88.00", "2.00"),
            ("08:00:00", E, "出", "1.00", "0.00"),
            ("09:00:00", B, "进", "100.00", "100.00")]
    if minute:
        rows = [(clock[:5], *rest) for clock, *rest in rows]
    printed = rows[::-1] if reverse else rows
    cid, ids = _start(client, make_case, printed)
    if copied:
        imported(client, cid, _book(*printed).replace(b"\n", b"\r\n"), "copy.csv")
    return cid, ids[B, A, "100.00"], ids[A, C, "20.00"]


@pytest.mark.parametrize("reverse,minute,copied", [
    (False, False, False), (True, False, False), (True, True, False), (True, False, True),
])
@pytest.mark.parametrize("competing", [True, False])
def test_a_second_closing_order_vetoes_both_block_proofs(
        client, make_case, database, reverse, minute, copied, competing):
    cid, anchor, debit = _two_orders(client, make_case, reverse, competing, minute=minute, copied=copied)
    if copied:
        assert database.q_raw("select count(*) n from flow_sources where case_id=? and flow_id=?",
                              [cid, anchor]) == [{"n": 2}]
    if competing and not minute and not copied:
        assert balance_chain.closed_rows_read(
            cid, A, "CNY", datetime(2026, 5, 19, 9), datetime(2026, 5, 19, 10)) == (None, "readings_disagree")
    result = trace(client, cid, anchor)
    _reopen(database)
    step = _step(client, cid, anchor)
    if competing:
        assert result["picked_ids"] == [] and step["status"] == "pending"
        assert "proof" not in step and "conditional_range" not in step
        assert graph(client, cid)["tracked_ids"] == [int(anchor)]
        assert tracing.route_receipt(cid, 0, anchor) is None
    else:
        assert result["picked_ids"] == [debit] and step["rule"] == "verified_balance_route"
        assert step["proof"]["certain"] == "20.00"
        assert tracing.route_receipt(cid, 0, anchor, reread=True)["row_ids"] == [debit]


def test_refresh_rejects_a_previously_drawn_ambiguous_route(client, make_case, database, monkeypatch):
    cid, anchor, debit = _two_orders(client, make_case, True, True)
    # Recreate the prior projection with a genuine request and receipt bound
    # to these same originals. Restore the veto before any revalidation.
    with monkeypatch.context() as old:
        # Both the principal window and the full route now test the printed
        # run. Recreate the legacy state before either veto was applied.
        old.setattr(balance_chain, "printed_sequence", lambda stream, sequence, *, posted_only=False: False)
        assert trace(client, cid, anchor)["picked_ids"] == [debit]
        assert tracing.route_receipt(cid, 0, anchor)["proof"]["certain"] == "20.00"
    database.x("update trace_status set stale=true where case_id=?", [cid])
    _reopen(database)
    assert graph(client, cid)["trace_stale"]
    assert tracing.route_receipt(cid, 0, anchor, reread=True) is None
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    _reopen(database)
    view = graph(client, cid)
    assert not view["trace_stale"] and view["tracked_ids"] == [int(anchor)]
    assert [item["anchor_id"] for item in view["trace_pending"]] == [anchor]
    assert tracing.route_receipt(cid, 0, anchor) is None
    assert "proof" not in _step(client, cid, anchor)
