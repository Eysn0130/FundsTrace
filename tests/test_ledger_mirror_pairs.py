"""One transfer booked in both endpoints' own ledgers counts once (ticket P0-1).

A pair independently identified in one declared reference scope within 120 seconds is a display and statistics
fold, never an event confirmation: both original records stay, the later one
is listed as a light row linked to the earlier, and withdrawing either source
dissolves the fold.
"""
from test_cross_source_support import register, withdraw

import itertools

import pytest

_names = itertools.count()
HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额"


def ledger(name, rows, *, numbered=False):
    # These positive display controls declare an issuer and reference domain.
    # A bare serial on two excerpts has its own negative control below.
    header = HEAD
    if numbered:
        header += ",交易流水号,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号,本方户名,对方户名"
        rows = [f"{row},SYN-TRANSFER-{index:04},SYN-BANK,SYN-CLEAR,SYN-PAY,SYN-ORDER-{index:04},"
                f"SYN-holder-{row.split(',')[1]},SYN-holder-{row.split(',')[2]}" for index, row in enumerate(rows, 1)]
    return name, (header + "\n" + "\n".join(rows) + "\n").encode()


def payer_ledger(*times, amount="100.00", account="SYN-A-0001", counter="SYN-B-0002", numbered=False):
    return ledger("payer.csv", [f"{stamp},{account},{counter},借,{amount},{1000 - 100 * n}.00"
                                for n, stamp in enumerate(times, 1)], numbered=numbered)


def payee_ledger(*times, amount="100.00", account="SYN-B-0002", counter="SYN-A-0001", numbered=False):
    return ledger("payee.csv", [f"{stamp},{account},{counter},贷,{amount},{500 + 100 * n}.00"
                                for n, stamp in enumerate(times, 1)], numbered=numbered)


def stats(client, cid):
    value = client.get(f"/api/v1/cases/{cid}/stats").json()
    return value["funds"]["count"], value["amount_totals"], value["funds"].get("folded_observation_count", 0)


def listing(client, cid):
    return client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()


def pair_case(client, make_case, payer_times, payee_times, *, payee_first=False, **kwargs):
    cid = make_case(f"Synthetic two-ledger mirror {next(_names)}")
    first, second = payer_ledger(*payer_times, **kwargs), payee_ledger(*payee_times, **kwargs)
    order = (second, first) if payee_first else (first, second)
    sources = [register(client, cid, carrier) for carrier in order]
    return cid, (sources[::-1] if payee_first else sources)


def judged_local_pair(client, make_case, payer, payee):
    """The original bare-number inputs cannot prove their own missing rows.
    Verify the initial total first, then exercise the same graph and export
    controls with the user's pair decision on exactly these observations.
    """
    from test_mirror_pending_groups import name_pairs

    cid = make_case("SYN independent local serials")
    for source in (payer_ledger(*payer), payee_ledger(*payee)):
        name, raw = source
        head, *lines = raw.decode().splitlines()
        rows = [head + ",交易流水号"] + [f"{row},SYN-TRANSFER-{i:04}" for i, row in enumerate(lines, 1)]
        register(client, cid, (name, ("\n".join(rows) + "\n").encode()))
    count = len(payer) + len(payee)
    assert counted(client, cid) == (count, [{"currency": "CNY", "amount": f"{count * 100}.00"}], 0)
    items = {row["trade_time"]: row["id"] for row in listing(client, cid)["items"]}
    name_pairs(client, cid, [{"kept": items[a], "folded": items[b]} for a, b in zip(payer, payee, strict=True)])
    assert counted(client, cid) == (len(payer), [{"currency": "CNY", "amount": f"{len(payer) * 100}.00"}], len(payer))
    return cid


def counted(client, cid):
    count, totals, folded = stats(client, cid)
    assert count["lower"] == 0
    return count["upper"], totals, folded


def roles(client, cid):
    page = listing(client, cid)
    items = page["items"]
    assert page["total"] == len(items)
    by_id = {item["id"]: item for item in items}
    for item in items:
        if item["mirror_role"]:
            peer = by_id[item["mirror_peer_id"]]
            assert peer["mirror_peer_id"] == item["id"] and {peer["mirror_role"], item["mirror_role"]} == {"kept", "folded"}
            assert item["observation_ids"] == [item["id"]] and item["granularity"] == "unresolved_observation"
    return sorted((item["trade_time"], item["raw_self_account"], item["mirror_role"]) for item in items)


def test_zero_and_three_second_delay_count_once_and_keep_both_rows(client, make_case):
    """The earlier record is kept; in one second, the one whose original row sorts first by content (here
    the file digest), in either import order (recheck of 99d0198, item 7: never the lower record ID)."""
    import hashlib
    for delay in ("10:00:00", "10:00:03"):
        payer_first = delay != "10:00:00" or (hashlib.sha256(payer_ledger("2026-01-02 10:00:00", numbered=True)[1]).hexdigest()
                                              < hashlib.sha256(payee_ledger(f"2026-01-02 {delay}", numbered=True)[1]).hexdigest())
        for payee_first in (False, True):
            cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00"], [f"2026-01-02 {delay}"], payee_first=payee_first, numbered=True)
            assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.00"}], 1)
            assert roles(client, cid) == [("2026-01-02 10:00:00", "SYN-A-0001", "kept" if payer_first else "folded"),
                                          (f"2026-01-02 {delay}", "SYN-B-0002", "folded" if payer_first else "kept")]


def test_a_burst_of_equal_transfers_pairs_one_to_one_in_time_order(client, make_case):
    payer = ["2026-01-02 10:00:00", "2026-01-02 10:00:10", "2026-01-02 10:00:20"]
    payee = ["2026-01-02 10:00:05", "2026-01-02 10:00:15", "2026-01-02 10:00:25"]
    cid, _ = pair_case(client, make_case, payer, payee, numbered=True)
    assert counted(client, cid) == (3, [{"currency": "CNY", "amount": "300.00"}], 3)
    assert [role for *_, role in roles(client, cid)] == ["kept", "folded"] * 3

    # Without the shared serials each record can meet all three opposite records.
    unnumbered, _ = pair_case(client, make_case, payer, payee)
    assert counted(client, unnumbered) == (6, [{"currency": "CNY", "amount": "600.00"}], 0)
    assert [role for *_, role in roles(client, unnumbered)] == [None] * 6


def test_three_against_two_shows_three(client, make_case):
    payer = ["2026-01-02 10:00:00", "2026-01-02 10:00:10", "2026-01-02 10:00:20"]
    cid, _ = pair_case(client, make_case, payer, payer[:2])
    # Three payments and two receipts in one 120-second window: which payment has no receipt is no rule's to
    # say (P0-M, v19), so all five wait with a dot, each counted as recorded (v18 folded two: 3 笔 300.00).
    assert counted(client, cid) == (5, [{"currency": "CNY", "amount": "500.00"}], 0)


def test_records_within_one_ledger_never_fold(client, make_case):
    cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00", "2026-01-02 10:00:00"], ["2026-01-02 10:00:01"])
    # Two payer postings with different balances are two transfers and never
    # fold with each other. Their balances chain, so the ledger booked them in
    # a known order, yet nothing tells which of the two the one payee posting
    # books: either pair crosses no posting order, so the three records wait
    # for the user, each counted as recorded (review of 143a228, item 3).
    assert counted(client, cid) == (3, [{"currency": "CNY", "amount": "300.00"}], 0)
    assert [role for *_, role in roles(client, cid)] == [None, None, None]


def test_beyond_the_tolerance_the_pair_waits_for_judgment_counting_as_recorded(client, make_case):
    # 121 seconds, and a second receipt 2 minutes later: no 120-second fold, and no three-day fold either,
    # since the payment has two candidates (F35). Registered as a pending group and counted as recorded
    # until judged (P0-3, maintainer decision 2026-12-02). The single pair folds (test_mirror_three_day_window).
    cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:02:01", "2026-01-02 10:04:01"])
    assert counted(client, cid) == (3, [{"currency": "CNY", "amount": "300.00"}], 0)
    assert [role for *_, role in roles(client, cid)] == [None, None, None]


def test_withdrawing_either_side_dissolves_the_fold(client, make_case):
    for index in (0, 1):
        cid, sources = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], numbered=True)
        assert withdraw(client, cid, sources[index]) == 200
        assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.00"}], 0)
        assert [role for *_, role in roles(client, cid)] == [None]


def test_import_order_opposite_to_time_order_keeps_the_earlier_record(client, make_case):
    cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], payee_first=True, numbered=True)
    assert roles(client, cid) == [("2026-01-02 10:00:00", "SYN-A-0001", "kept"),
                                  ("2026-01-02 10:00:03", "SYN-B-0002", "folded")]
    items = {item["raw_self_account"]: item for item in listing(client, cid)["items"]}
    assert int(items["SYN-B-0002"]["id"]) < int(items["SYN-A-0001"]["id"])


def track_all(client, cid):
    ids = [item["id"] for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [int(value) for value in ids]}).status_code == 200
    return ids


def test_graph_edge_nodes_and_time_window_agree(client, make_case):
    cid = judged_local_pair(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:30"])
    track_all(client, cid)
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [edge] = graph["edges"]
    assert (edge["cnt"], edge["total"], len(edge["ids"])) == (1, "100.00", 2)
    assert graph["transaction_count"] == 1
    nodes = {node["account"]: node for node in graph["nodes"]}
    assert (nodes["SYN-A-0001"]["out_cnt"], nodes["SYN-A-0001"]["out_amt"]) == (1, "100.00")
    assert (nodes["SYN-B-0002"]["in_cnt"], nodes["SYN-B-0002"]["in_amt"]) == (1, "100.00")
    canvas = graph.get("canvas_id") or client.get("/api/canvases", params={"case_id": cid}).json()
    view = client.post("/api/graph/view", json={"case_id": cid, "canvas_id": _canvas(client, cid),
                                                "start": "2026-01-02T10:00:10", "end": "2026-01-02T11:00:00"}).json()
    # A window holding only the later record still counts that record once.
    [edge] = view["edges"]
    assert (edge["cnt"], edge["total"]) == (1, "100.00")


def _canvas(client, cid):
    from app import db
    return db.q_raw("select canvas_id from tracked_flows where case_id=? limit 1", [cid])[0]["canvas_id"]


def test_case_package_round_trip_and_delete_leave_consistent_state(client, database, make_case):
    cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], numbered=True)
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    restored = restored.json()["case_id"]
    assert counted(client, restored) == counted(client, cid)
    assert client.delete(f"/api/cases/{cid}").status_code == 200
    for table in ("mirror_pairs", "mirror_state"):
        assert database.q_raw(f"select * from {table} where case_id=?", [cid]) == []


def test_an_existing_database_folds_on_startup_and_changes_the_revision(client, database, make_case):
    from app import analysis_snapshot, mirror_pairs
    cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], numbered=True)
    database.x("delete from mirror_pairs where case_id=?", [cid])
    database.x("delete from mirror_state where case_id=?", [cid])
    assert counted(client, cid)[0] == 2
    before = analysis_snapshot.revision(cid)
    mirror_pairs.ensure()
    assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.00"}], 1)
    assert analysis_snapshot.revision(cid) != before


def test_a_card_projection_upgrade_that_changes_folds_changes_the_revision(client, database, make_case):
    from app import analysis_snapshot, evidence_resolution
    cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], numbered=True)
    database.x("delete from mirror_pairs where case_id=?", [cid])
    assert counted(client, cid)[0] == 2
    before = analysis_snapshot.revision(cid)
    database.x("update resolution_projection_versions set card_version='' where case_id=?", [cid])
    evidence_resolution.ensure_card_projection()
    assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.00"}], 1)
    assert analysis_snapshot.revision(cid) != before


def date_ledger(name, account, counter, flag, rows):
    return ledger(name, [f"{stamp},{account},{counter},{flag},{amount},{balance}" for stamp, amount, balance in rows])


def date_case(client, make_case, payer_day, payee_stamp):
    """Both ledgers span 2026-01-01..2026-01-05; the shared transfer is 100.00."""
    cid = make_case("Synthetic date precision mirror")
    payer = [("2026-01-01", "1.00", "999.00"), (payer_day, "100.00", "899.00"), ("2026-01-05", "2.00", "897.00")]
    payee = [("2026-01-01 08:00:00", "3.00", "503.00"), (payee_stamp, "100.00", "603.00"),
             ("2026-01-05 08:00:00", "4.00", "607.00")]
    payer = [row for row in payer if row[0] != payer_day or True]
    register(client, cid, date_ledger("payer.csv", "SYN-A-0001", "SYN-B-0002", "借", sorted(payer)))
    register(client, cid, date_ledger("payee.csv", "SYN-B-0002", "SYN-A-0001", "贷", sorted(payee)))
    return cid


def hundred(client, cid):
    page = listing(client, cid)["items"]
    return sorted(item["mirror_role"] or "" for item in page if item["amount"] == "100.00")


def test_a_date_only_record_folds_with_its_mirror_on_the_same_middle_day(client, make_case):
    cid = date_case(client, make_case, "2026-01-03", "2026-01-03 15:00:00")
    assert hundred(client, cid) == ["folded", "kept"]
    kept = [item for item in listing(client, cid)["items"] if item["mirror_role"] == "kept"]
    assert kept[0]["trade_time"] == "2026-01-03 15:00:00"


def test_a_date_only_record_on_a_coverage_boundary_day_is_left_unfolded(client, make_case):
    cid = date_case(client, make_case, "2026-01-05", "2026-01-05 15:00:00")
    assert hundred(client, cid) == ["", ""]


def test_two_date_only_records_on_a_middle_day_fold(client, make_case):
    cid = make_case("Synthetic two date-only mirrors")
    payer = [("2026-01-01", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00"), ("2026-01-05", "2.00", "897.00")]
    payee = [("2026-01-01", "3.00", "503.00"), ("2026-01-03", "100.00", "603.00"), ("2026-01-05", "4.00", "607.00")]
    register(client, cid, date_ledger("payer.csv", "SYN-A-0001", "SYN-B-0002", "借", payer))
    register(client, cid, date_ledger("payee.csv", "SYN-B-0002", "SYN-A-0001", "贷", payee))
    assert hundred(client, cid) == ["folded", "kept"]


def test_a_single_day_ledger_never_folds_by_date(client, make_case):
    cid = make_case("Synthetic single-day ledger")
    register(client, cid, date_ledger("payer.csv", "SYN-A-0001", "SYN-B-0002", "借", [("2026-01-03", "100.00", "900.00")]))
    register(client, cid, date_ledger("payee.csv", "SYN-B-0002", "SYN-A-0001", "贷",
                                      [("2026-01-01 08:00:00", "3.00", "503.00"), ("2026-01-03 15:00:00", "100.00", "603.00"),
                                       ("2026-01-05 08:00:00", "4.00", "607.00")]))
    assert hundred(client, cid) == ["", ""]


def test_pages_split_a_pair_and_keep_totals(client, make_case):
    cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], numbered=True)
    seen = []
    for page in (1, 2, 3):
        value = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 1, "page": page}).json()
        assert value["total"] == 2 and value["funds"]["count"] == {"lower": 0, "upper": 1}
        seen += [(item["mirror_role"], item["mirror_peer_id"]) for item in value["items"]]
    assert sorted(role for role, _ in seen) == ["folded", "kept"]


def test_python_projection_folds_across_chunks(client, database, make_case, monkeypatch):
    from app import funds_projection
    cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], numbered=True)
    rows = database.q_raw("select * from effective_flows where case_id=? order by id", [cid])
    monkeypatch.setattr(funds_projection, "CHUNK", 1)
    canonical, funds = funds_projection.from_rows(cid, rows)
    assert len(canonical) == 1 and canonical[0]["observation_count"] == 2
    assert funds["count"] == {"lower": 0, "upper": 1} and funds["folded_observation_count"] == 1
    assert funds_projection.summarize_rows(canonical) == funds


@pytest.mark.parametrize("with_reference", [False, True])
def test_typed_endpoint_imports_still_fold(client, database, make_case, with_reference):
    from test_event_import import csv_rows
    from test_folder_evidence import accepted
    from test_principal_network_api import own
    cid = make_case("Synthetic typed endpoint mirror")
    rows = [own("SYN-A", "SYN-A", "SYN-B", "SYN-E1", 0, "900.00"), own("SYN-B", "SYN-A", "SYN-B", "SYN-E1", 0, "100.00")]
    for row in rows:
        row["交易流水号"] = "SYN-TRANSFER-0001"
        if with_reference:
            continue
        for key in ("参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号"):
            row.pop(key)
    accepted(client, cid, [("synthetic-typed.csv", csv_rows(rows))], scope_bank=None)
    policies = {row["resolution_policy"] for row in database.q_raw(
        "select resolution_policy from effective_flows where case_id=?", [cid])}
    # Full cross-ledger declarations and established identities prove an event.
    assert policies == {"typed-account-evidence-v1"}
    if not with_reference:
        assert counted(client, cid) == (2, [{"currency": "CNY", "amount": "200.00"}], 0)
        return
    assert stats(client, cid) == ({"lower": 1, "upper": 1}, [{"currency": "CNY", "amount": "100.00"}], 0)


def test_exports_analysis_and_report_read_the_fold(client, make_case):
    import io
    import openpyxl
    from test_export_pending_note import models_handed_to_g6, raw_graph_snapshot
    cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], numbered=True)
    track_all(client, cid)
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    revision = graph["analysis_revision"]
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={
        "case_id": cid, "expected_revision": revision}).content))
    assert len(list(book["原始账簿观察"].values)) == 3
    # The main sheet lists the transfer once; both originals stay listed below.
    assert len(list(book["追踪流水"].values)) == 2
    run = client.post("/api/analysis/run", json={"case_id": cid, "expected_revision": revision})
    assert run.status_code == 200, run.text
    report = client.post("/api/analysis/report", json={"case_id": cid, "expected_revision": revision})
    assert report.status_code == 200, report.text
    snapshot = {"case_name": "Synthetic mirror", "nodes": [{"id": "SYN-A-0001", "x": 0, "y": 0}, {"id": "SYN-B-0002", "x": 9, "y": 0}],
                "edges": [{"source": "SYN-A-0001", "target": "SYN-B-0002", "type": "line", "data": {"cnt": 1, "total": "100.00"}}],
                "case_id": cid,
                "view": {"scope": "all", "mode": "overview", "total_nodes": 2, "total_edges": 1, "visible_nodes": 2,
                         "visible_edges": 1, "label_mode": "auto", "analysis_revision": revision,
                         "statistics_policy": "evidence-bounded-funds-v1", "source_funds": graph["funds"],
                         "transaction_count": graph["transaction_count"], "source_funds_scope": "tracked_selection"}}
    assert graph["funds"]["folded_observation_count"] == 1
    # The two banks' original spellings are not the graph's four resolved
    # endpoints. A made-up combined edge must not stand for either relation.
    assert len(graph["nodes"]) == 4 and len(graph["edges"]) == 2
    assert client.post("/api/export/graph.html", json=snapshot).status_code == 409
    live = raw_graph_snapshot(cid, graph)
    live["view"].update({k: snapshot["view"][k] for k in (
        "statistics_policy", "source_funds", "transaction_count", "source_funds_scope")})
    exported = client.post("/api/export/graph.html", json=live).raise_for_status()
    actual = models_handed_to_g6(exported.text)["edges"]
    assert {(r["source"], r["target"]) for r in actual} == {(r["source"], r["target"]) for r in graph["edges"]}
    assert sorted((r["data"]["cnt"], r["data"]["total"]) for r in actual) == [(0, "0.00"), (1, "100.00")]
    assert sorted(r["label"] for r in actual) == sorted(["已计入另一连线", "¥100.00\n1笔"])
    assert {int(i) for r in actual for i in r["data"]["ids"]} == set(graph["tracked_ids"])


def test_a_confirmed_event_takes_the_pair_and_dissolves_the_fold(client, database, make_case):
    """Reference proof (or an adopted pair decision) outranks the fold rule."""
    from app import mirror_pairs
    from test_funds_projection import event
    cid = judged_local_pair(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"])
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert database.q_raw("select count(*) n from mirror_pairs where case_id=?", [cid]) == [{"n": 2}]
    with database.transaction():
        event(database, cid, "SYN-PROVED", ids, payer="SYN-A-0001", payee="SYN-B-0002")
        mirror_pairs.rebuild(cid)
    assert database.q_raw("select count(*) n from mirror_pairs where case_id=?", [cid]) == [{"n": 0}]
    funds = client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]
    assert (funds["count"], funds["confirmed_event_count"], funds.get("folded_observation_count", 0)) == (
        {"lower": 1, "upper": 1}, 1, 0)
    assert [item["mirror_role"] for item in listing(client, cid)["items"]] == [None]


def test_a_source_pair_over_a_folded_record_is_not_deducted_again(client, database, make_case, monkeypatch):
    """canvas_ledger_summary must not fold a record the projection already folded."""
    from decimal import Decimal
    from app import funds_projection
    from app.services import trial_pair_comparison
    cid = judged_local_pair(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"])
    kept, folded = sorted((int(item["id"]) for item in listing(client, cid)["items"]),
                          key=lambda key: listing_role(client, cid, key))
    third = folded + 1000
    monkeypatch.setattr(trial_pair_comparison, "canvas_ledger_pairs", lambda *args, **kwargs: [
        {"flow_ids": [folded, third], "currency": "CNY", "amount": Decimal("100.00")}])
    transactions = {"cnt": 1, "amount_totals": [{"currency": "CNY", "amount": "100.00"}]}
    # The fold is in range (both kept and folded selected): no second deduction.
    assert funds_projection.canvas_ledger_summary(cid, {kept, folded, third}, transactions, 3) is None
    # Only the folded record in range: the projection did not fold it, so the source pair applies.
    summary = funds_projection.canvas_ledger_summary(cid, {folded, third}, {"cnt": 2, "amount_totals": [
        {"currency": "CNY", "amount": "200.00"}]}, 2)
    assert (summary["count"], summary["folded_pairs"]) == (1, 1)


def listing_role(client, cid, key):
    role = next(item["mirror_role"] for item in listing(client, cid)["items"] if int(item["id"]) == key)
    return 0 if role == "kept" else 1


def test_a_burst_with_only_unmatched_sides_selected_counts_each(client, database, make_case):
    """Pairs are fixed case-wide: selecting one side of two different pairs counts two."""
    payer = ["2026-01-02 10:00:00", "2026-01-02 10:00:10"]
    payee = ["2026-01-02 10:00:05", "2026-01-02 10:00:15"]
    cid = judged_local_pair(client, make_case, payer, payee)
    pairs = {int(row["flow_id"]): int(row["peer_id"]) for row in database.q_raw(
        "select flow_id,peer_id from mirror_pairs where case_id=?", [cid])}
    items = listing(client, cid)["items"]
    first = next(int(item["id"]) for item in items if item["raw_self_account"] == "SYN-A-0001")
    other = next(int(item["id"]) for item in items if item["raw_self_account"] == "SYN-B-0002" and int(item["id"]) != pairs[first])
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [first, other]}).status_code == 200
    edge = client.get("/api/graph", params={"case_id": cid}).json()["edges"][0]
    assert (edge["cnt"], edge["total"]) == (2, "200.00")


def test_counterparty_suggestions_keep_the_earliest_time_when_records_were_written_out_of_order(client, database, make_case):
    # Suggestions score canonical facts (the two-ledger fold applies); the
    # projection orders them by ID, but the first time is the earliest record.
    cid = make_case("Synthetic suggestion order")
    insert = lambda stamp, payer, payee, amount: database.q(
        "insert into flows(case_id,trade_time,payer_account,payee_account,amount,currency) values (?,?,?,?,?,'CNY') returning id",
        [cid, stamp, payer, payee, amount])[0]["id"]
    insert("2026-01-02 11:00:00", "SYN-S", "SYN-P", "60.00")
    insert("2026-01-02 10:00:00", "SYN-S", "SYN-P", "40.00")
    anchor = insert("2026-01-02 12:00:00", "SYN-P", "SYN-A", "100.00")
    sources = client.get(f"/api/context/{anchor}", params={"case_id": cid, "side": "payer"}).json()["suggestions"]["sources"]
    assert [(item["account"], str(item["first_time"])) for item in sources] == [("SYN-S", "2026-01-02 10:00:00")]


def test_a_v3_database_with_pending_pairs_counts_them_as_recorded_after_startup(client, database, make_case):
    # v3 stored undecided groups as "pending" pairs that folded them; v4 keeps
    # them as recorded until judged (P0-3) and moves the analysis revision.
    from app import analysis_snapshot, mirror_pairs
    # Five days apart: past the three-day rule (F35), still pending.
    cid, _ = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-07 10:10:00"])
    assert counted(client, cid) == (2, [{"currency": "CNY", "amount": "200.00"}], 0)
    ids = sorted(int(row["id"]) for row in database.q_raw("select id from flows where case_id=?", [cid]))
    database.x("insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values (?,?,?,?,'pending'),(?,?,?,?,'pending')",
               [cid, ids[0], ids[0], ids[1], cid, ids[1], ids[0], ids[0]])
    database.x("update mirror_state set policy='ledger-mirror-pairs-v3' where case_id=?", [cid])
    assert counted(client, cid)[0] == 1
    before = analysis_snapshot.revision(cid)
    mirror_pairs.ensure()
    assert database.q_raw("select * from mirror_pairs where case_id=? and rule='pending'", [cid]) == []
    assert counted(client, cid) == (2, [{"currency": "CNY", "amount": "200.00"}], 0)
    assert analysis_snapshot.revision(cid) != before


def test_startup_recomputation_commits_case_by_case_and_resumes(client, database, make_case, monkeypatch):
    # A startup stopped midway (the host's timer, a crash) keeps the cases
    # already recomputed; the next start does only the rest.
    from app import mirror_pairs
    cases = [pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], numbered=True)[0] for _ in range(3)]
    for cid in cases:
        database.x("delete from mirror_pairs where case_id=?", [cid])
        database.x("delete from mirror_state where case_id=?", [cid])
    real, seen = mirror_pairs.rebuild, []

    def stop_at_second(case_id):
        seen.append(case_id)
        if len(seen) == 2:
            raise RuntimeError("Synthetic startup interruption")
        return real(case_id)

    monkeypatch.setattr(mirror_pairs, "rebuild", stop_at_second)
    with pytest.raises(RuntimeError):
        mirror_pairs.ensure()
    done = {row["case_id"] for row in database.q_raw(
        "select case_id from mirror_state where policy=?", [mirror_pairs.POLICY])}
    assert done & set(cases) == {seen[0]}
    assert counted(client, seen[0])[0] == 1 and counted(client, seen[1])[0] == 2
    monkeypatch.setattr(mirror_pairs, "rebuild", lambda case_id: seen.append(case_id) or real(case_id))
    mirror_pairs.ensure()
    assert set(seen[2:]) == set(cases) - {seen[0]}
    assert all(counted(client, cid)[0] == 1 for cid in cases)


def test_card_projection_startup_commits_case_by_case(client, database, make_case, monkeypatch):
    from app import evidence_resolution
    cases = [pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], numbered=True)[0] for _ in range(2)]
    for cid in cases:
        database.x("update resolution_projection_versions set card_version='stale' where case_id=?", [cid])
    real, seen = evidence_resolution.rebuild, []

    def stop_at_second(case_id, *args, **kwargs):
        seen.append(case_id)
        if len(seen) == 2:
            raise RuntimeError("Synthetic startup interruption")
        return real(case_id, *args, **kwargs)

    monkeypatch.setattr(evidence_resolution, "rebuild", stop_at_second)
    with pytest.raises(RuntimeError):
        evidence_resolution.ensure_card_projection()
    versions = {row["case_id"]: row["card_version"] for row in database.q_raw(
        "select case_id,card_version from resolution_projection_versions where case_id in (select unnest(?::integer[]))", [cases])}
    assert versions[seen[0]] == evidence_resolution.CARD_PROJECTION and versions[seen[1]] == "stale"
    monkeypatch.undo()
    evidence_resolution.ensure_card_projection()
    assert {row["card_version"] for row in database.q_raw(
        "select card_version from resolution_projection_versions where case_id in (select unnest(?::integer[]))", [cases])} == {
        evidence_resolution.CARD_PROJECTION}


def test_sparse_pair_members_read_only_requested_rows_inside_their_id_range(client, make_case, database, monkeypatch):
    from app import mirror_pairs

    cid, _ = pair_case(client, make_case,
                       ["2026-04-01 10:00:00", "2026-04-01 12:00:00"], ["2026-04-01 10:00:01"])
    first, between, last = [r["id"] for r in database.q_raw("select id from flows where case_id=? order by id", [cid])]
    original = database.q_raw
    ranges = []

    def check(sql, params=None):
        if sql == mirror_pairs._ROW_SQL.format(flows=database.case_flows(cid)):
            ranges.append(params)
        return original(sql, params)

    monkeypatch.setattr(database, "q_raw", check)
    group = mirror_pairs._GroupPairs(cid, {last: "payee", first: "payer"})
    assert set(group.rows) == {first, last} and between not in group.rows
    assert ranges == [[cid, [first, last], first, last]]
