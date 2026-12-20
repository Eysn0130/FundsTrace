"""HTML must draw the amounts of the selected relations and unlinked postings."""
from copy import deepcopy

from test_counterparty_terminals import flows, graph, imported, statement, track_all
from test_export_pending_note import canvas_snapshot, models_handed_to_g6, pending_case, raw_graph_snapshot
from test_graph_view_export import export_data
from test_mirror_pending_groups import decide
from test_proven_destinations import A, B, C


def publish(client, body):
    return client.post("/api/export/graph.html", json=body)


def drawn(client, body):
    response = publish(client, body)
    assert response.status_code == 200, response.text[:200]
    return models_handed_to_g6(response.text)


def test_visible_nodes_use_only_drawn_relations_inside_the_window(client, make_case):
    cid = make_case()
    imported(client, cid, statement(
        ("2026-05-19 09:00:00", A, "甲", B, "乙", "出", "100.00", "CNY", "转账"),
        ("2026-05-19 10:00:00", A, "甲", C, "丙", "出", "20.00", "CNY", "转账")))
    track_all(client, cid)
    full = graph(client, cid)
    all_nodes = {n["account"]: n for n in full["nodes"]}
    assert all_nodes[A]["out_amt"] == "120.00"
    assert sorted(e["label"] for e in drawn(client, raw_graph_snapshot(cid, full))["edges"]) == [
        "¥100.00\n1笔", "¥20.00\n1笔"]

    for mode, end in (("overview", "09:30:00"), ("neighborhood", None), ("filtered", None), ("filtered", "10:15:00")):
        window = {"end": "2026-05-19T" + end, "include_undated": False} if end else {}
        request = {"case_id": cid, "canvas_id": 0, **window}
        if mode != "overview":
            # Retaining C as an isolated node must not restore the hidden A→C payment.
            request.update(scope="visible", visible_accounts=[A, B, C] if end else [A, B],
                           visible_edges=[{"source": A, "target": B}])
        shown = client.post("/api/graph/view", json=request).raise_for_status().json()
        body = raw_graph_snapshot(cid, shown)
        body["view"].update(scope="visible", mode=mode, total_nodes=3, total_edges=2, time_window=window or None)
        if mode == "filtered":
            body["view"]["relation_filter"] = {"currency": "CNY", "min": "50.00"}
        if mode != "neighborhood":
            body["membership_digest"] = full["membership_digest"]
        response = publish(client, body)
        assert response.status_code == 200, (mode, end, response.text[:200])
        nodes = {n["id"]: n["data"] for n in export_data(response.text)["nodes"]}
        assert (nodes[A]["out_amt"], nodes[B]["in_amt"]) == ("100.00", "100.00")
        if C in nodes:
            assert nodes[C]["in_amt"] == "0.00"
        [edge] = models_handed_to_g6(response.text)["edges"]
        assert (edge["source"], edge["target"], edge["label"]) == (A, B, "¥100.00\n1笔")
        body["nodes"] = [all_nodes[A] if n["account"] == A else n for n in shown["nodes"]]
        assert publish(client, body).status_code == 409


def test_decision_reprices_the_final_label_even_with_current_members(client, make_case):
    cid = pending_case(client, make_case, "SYN export same")
    before = graph(client, cid)
    assert decide(client, cid, before["mirror_pending"][0], "same").status_code == 200
    current = graph(client, cid)
    assert before["membership_digest"] == current["membership_digest"]
    body = canvas_snapshot(cid, current)
    body.update(membership_digest=current["membership_digest"], display={"edgeLabels": ["money"]})
    [relation] = body["edges"]
    relation["label"] = "¥100.00\n1笔"
    [edge] = drawn(client, body)["edges"]
    assert (edge["label"], edge["data"]["total"], edge["data"]["cnt"]) == ("¥100.00\n1笔", "100.00", 1)
    relation["label"] = "1笔·¥100.00"
    assert drawn(client, body)["edges"][0]["label"] == relation["label"]
    relation["label"] = "¥200.00\n2笔"
    assert publish(client, body).status_code == 409
    del body["membership_digest"], body["display"], relation["data"]["ids"]
    for old in ("2笔·¥200.00", "¥200.00\n1笔", "¥100.00\n2笔", "USD 100.00\n1笔"):
        relation["label"] = old
        assert publish(client, body).status_code == 409
    relation["label"] = "1笔·¥100.00"
    assert drawn(client, body)["edges"][0]["label"] == "1笔·¥100.00"
    relation["data"].update(counted_elsewhere=1, counted_on_text="旧提示")
    [refreshed] = drawn(client, body)["edges"]
    assert "counted_elsewhere" not in refreshed["data"] and "counted_on_text" not in refreshed["data"]
    relation["label"] = "已计入另一连线"
    assert publish(client, body).status_code == 409


def test_label_choices_keep_exact_currency_lines_or_hide_money_and_count(client, make_case):
    cid = make_case()
    imported(client, cid, statement(
        ("2026-05-19 09:00:00", A, "甲", B, "乙", "出", "1234.56", "CNY", "转账"),
        ("2026-05-19 10:00:00", A, "甲", B, "乙", "出", "0.01", "USD", "转账")))
    track_all(client, cid)
    body = canvas_snapshot(cid, graph(client, cid))
    [relation] = body["edges"]
    span = "2026-05-19 09:00:00 ~ 2026-05-19 10:00:00"
    for fields, label in [
        (["money"], "¥1,234.56\nUSD 0.01\n2笔"),
        (["money", "currency", "summary", "time"], "CNY 1,234.56\nUSD 0.01\n2笔\n转账\n" + span),
        (["currency", "time"], "CNY / USD\n" + span),
        (["summary"], "转账"),
        ([], ""),
    ]:
        body["display"] = {"edgeLabels": fields}
        relation.update(label=label, labelVisible=bool(label))
        [edge] = drawn(client, body)["edges"]
        assert edge["label"] == label
        assert edge["data"]["amount_totals"] == [
            {"currency": "CNY", "amount": "1234.56"}, {"currency": "USD", "amount": "0.01"}]
    del body["display"]
    relation.update(label="¥1,234.56\nUSD 0.02\n2笔", labelVisible=True)
    assert publish(client, body).status_code == 409


def test_terminal_currency_continuations_are_bound_to_their_own_category(client, make_case):
    cid = make_case()
    entries = [("75.00", "CNY", "ATM取现"), ("10.00", "CNY", "手续费"),
               ("17.00", "USD", "ATM取现"), ("23.00", "USD", "手续费"),
               ("23.00", "USD", "ATM取现"), ("17.00", "USD", "手续费")]
    imported(client, cid, statement(
        ("2026-05-19 09:00:00", A, "甲", B, "乙", "进", "100.00", "CNY", "转账"),
        *((f"2026-05-19 09:0{i}:00", A, "甲", "", "", "出", *entry) for i, entry in enumerate(entries, 1))))
    ids = [int(row["id"]) for row in sorted(flows(client, cid), key=lambda row: row["trade_time"])]

    def select(pair):
        client.put("/api/track/state", json={"case_id": cid, "canvas_id": 0,
                   "expected_ids": graph(client, cid)["tracked_ids"], "desired_ids": ids[:3] + pair}).raise_for_status()
        return graph(client, cid)

    def label(model):
        return next(n["label"] for n in model["nodes"] if n["id"] == A)

    old = select(ids[3:5])
    old_body = raw_graph_snapshot(cid, old)
    previous = drawn(client, old_body)
    assert label(previous).endswith("取现 2笔·¥75.00\nUSD 17.00\n费用 2笔·¥10.00\nUSD 23.00")
    # Workbench snapshots keep the terminal rows in the label only.
    legacy = deepcopy(old_body)
    legacy["nodes"] = previous["nodes"]
    assert label(drawn(client, legacy)) == label(previous)
    now = select(ids[5:])
    assert now["analysis_revision"] == old["analysis_revision"]
    assert now["membership_digest"] != old["membership_digest"]
    current = raw_graph_snapshot(cid, now)
    fresh = drawn(client, current)
    assert label(fresh).endswith("取现 2笔·¥75.00\nUSD 23.00\n费用 2笔·¥10.00\nUSD 17.00")
    assert publish(client, old_body).status_code == 409
    assert publish(client, legacy).status_code == 409
    mixed = deepcopy(current)
    next(n for n in mixed["nodes"] if n["account"] == A)["label"] = label(previous)
    assert publish(client, mixed).status_code == 409
    # A time window ends after the new withdrawal and before the new fee.
    # Hiding B removes the transfer, never the unlinked entries on A.
    window = {"end": "2026-05-19T09:05:00", "include_undated": False}
    only = client.post("/api/graph/view", json={"case_id": cid, "scope": "visible",
                       "visible_accounts": [A], "visible_edges": [], **window}).raise_for_status().json()
    subset = raw_graph_snapshot(cid, only)
    subset["view"].update(scope="visible", mode="neighborhood", total_nodes=2, total_edges=1, time_window=window)
    one = drawn(client, subset)
    assert not one["edges"] and label(one).endswith("取现 2笔·¥75.00\nUSD 23.00\n费用 1笔·¥10.00")
    restored = select(ids[3:5])
    assert label(drawn(client, legacy)) == label(drawn(client, raw_graph_snapshot(cid, restored)))
