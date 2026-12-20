"""A playback caption covers the whole frame, including records without a drawn edge."""
from copy import deepcopy
import io

from PIL import Image
import pytest

from test_export_integrity import records, workbook
from test_export_pending_note import graph, models_handed_to_g6, raw_graph_snapshot, view_scope
from test_graph_image_export import image_url, read_pdf_info, synthetic_image
from test_graph_view_export import export_data
from test_time_playback_date_only import CURRENCIES, cny, scene, source_postings, tracked
from test_time_playback_window import played_in_controller
from test_time_playback_window_edge_days import WINDOW


def snapshot(client, cid, full, window, **scope):
    bounds = {k: window[k] for k in ("start", "end", "until", "include_undated") if k in window}
    selected = client.post("/api/graph/view", json={"case_id": cid, **bounds, **scope}).raise_for_status().json()
    body = raw_graph_snapshot(cid, selected)
    body["view"].update(scope="visible", mode="filtered", time_window=window,
                        total_nodes=len(full["nodes"]), total_edges=len(full["edges"]))
    return body


def publish(client, body, ext="html"):
    return client.post("/api/export/graph." + ext, json=body)


def test_removing_an_undrawn_payment_invalidates_the_frame_but_not_ordinary_exports(client, make_case, tmp_path):
    cid, ids = scene(client, make_case)

    def capture():
        full = graph(client, cid)
        shown, answers = played_in_controller(client, cid, tmp_path, **WINDOW)
        assert not shown["errors"] and all(r["status"] == 200 for r in answers.values())
        html = snapshot(client, cid, full, shown["window"])
        [edge] = html["edges"]
        assert list(map(str, edge["ids"])) == [ids["SYN-DAY-3"]]
        image = {"case_id": cid, "canvas_id": 0, "image": image_url(synthetic_image()),
                 "flow_ids": edge["ids"], "expected_revision": full["analysis_revision"],
                 "description": shown["description"]}
        return full["membership_digest"], {"html": html, "png": image, "pdf": image}

    def read_current(digest, requests, expected):
        files = {ext: publish(client, dict(body, membership_digest=digest), ext).raise_for_status()
                 for ext, body in requests.items()}
        [edge] = models_handed_to_g6(files["html"].text)["edges"]
        assert edge["label"] == "¥30.00\n1笔"
        with Image.open(io.BytesIO(files["png"].content)) as png:
            for text in (view_scope(files["html"].text), png.info["Description"], read_pdf_info(files["pdf"].content)["Subject"]):
                assert "确定 1 笔 · ¥30.00；另有时刻未知 " + expected + "（2026-03-04），未计入" in text

    before, old = capture()
    read_current(before, old, "2 笔 · ¥30.00")
    client.request("DELETE", "/api/track", json={"case_id": cid, "canvas_id": 0,
                                                 "flow_ids": [ids["SYN-DAY-2"]]}).raise_for_status()
    after, current = capture()
    assert before != after and old["png"]["expected_revision"] == current["png"]["expected_revision"]
    read_current(after, current, "1 笔 · ¥10.00")
    for extra in ({"membership_digest": before}, {}):
        assert {ext: publish(client, {**body, **extra}, ext).status_code for ext, body in old.items()} == {
            "html": 409, "png": 409, "pdf": 409}
    # Current HTML can be checked without a digest. Pixel data and visible IDs alone cannot.
    assert "2 / 3 个账户" in view_scope(publish(client, current["html"]).raise_for_status().text)
    for ext in ("png", "pdf"):
        assert publish(client, current[ext], ext).status_code == 409
        ordinary = dict(current[ext], description="FundsTrace · 当前邻域视图 2/3 个账户 · 1/2 条关系")
        assert publish(client, ordinary, ext).status_code == 200
    book = workbook(client, cid)
    try:
        assert sorted((r["交易流水号"], r["交易金额"], r["币种"]) for r in records(book["追踪流水"])) == [
            ("SYN-DAY-1", "10.00", "CNY"), ("SYN-DAY-3", "30.00", "CNY")]
    finally:
        book.close()


def test_hidden_frame_totals_are_checked_per_currency_before_filtering(client, make_case):
    # Only A→D is visible. A→E also has a proved cent and two date-only rows remain unproved.
    cid, _ = tracked(client, make_case, CURRENCIES + [
        ["2026-03-04 08:00:00", "SYN-CENT", "SYN-A", "SYN-E", "0.01", "USD"]])
    full = graph(client, cid)
    window = {**WINDOW, "until": "2026-03-04 09:00:00", "preview": True, "include_undated": False,
              "narrower_view": True,
              "settled_transactions": {"cnt": 2, "amount_totals": cny("30.00") + [{"currency": "USD", "amount": "0.01"}]},
              "time_of_day_unknown": {"date": "2026-03-04", "dates": ["2026-03-04"], "cnt": 2,
                                      "amount_totals": cny("10.00") + [{"currency": "USD", "amount": "5.50"}]}}
    body = snapshot(client, cid, full, window, scope="visible", visible_accounts=["SYN-A", "SYN-D"],
                    visible_edges=[{"source": "SYN-A", "target": "SYN-D"}])
    body["view"]["relation_filter"] = {"currency": "CNY", "min": "20.00"}
    html = publish(client, body).raise_for_status().text
    assert "全画布本帧：确定 2 笔 · ¥30.00 / USD 0.01；另有时刻未知 2 笔 · ¥10.00 / USD 5.50" in view_scope(html)
    assert export_data(html)["edges"][0]["data"]["amount_totals"] == cny("30.00")
    # A current digest is necessary for some requests, never proof of a supplied figure.
    body["membership_digest"] = full["membership_digest"]
    for field in ("settled_transactions", "time_of_day_unknown"):
        changed = deepcopy(body)
        changed["view"]["time_window"][field]["amount_totals"][1]["amount"] = "0.02"
        assert publish(client, changed).status_code == 409
    for change in ({"cnt": 1}, {"dates": ["2026-03-03"]}, {"possible_same_count": 1}):
        changed = deepcopy(body)
        changed["view"]["time_window"]["time_of_day_unknown"].update(change)
        assert publish(client, changed).status_code == 409


@pytest.mark.usefixtures("former_amount_sign_reading")
def test_empty_neighborhood_still_checks_omitted_source_postings(client, make_case):
    cid = source_postings(client, make_case)
    full = graph(client, cid)
    window = {"until": "2037-02-03 09:00:00", "include_undated": False, "preview": True, "narrower_view": True,
              "settled_transactions": {"cnt": 1, "amount_totals": cny("10.00")},
              "time_of_day_unknown": {"date": "2037-02-03", "cnt": 0, "source_ledger_count": 1}}
    body = snapshot(client, cid, full, window, scope="visible", visible_accounts=[], visible_edges=[])
    body["view"]["mode"] = "neighborhood"
    assert not body["edges"] and not body["nodes"]
    assert "另有时刻未知的来源记账 1 条" in view_scope(publish(client, body).raise_for_status().text)
    window["time_of_day_unknown"]["source_ledger_count"] = 2
    assert publish(client, body).status_code == 409


@pytest.mark.parametrize("saved", [False, True])
def test_compat_hidden_totals_follow_removed_canvas_member(client, make_case, saved):
    cid, ids = tracked(client, make_case, [
        ["2026-03-04 08:10:00", "SYN-100", "SYN-A", "SYN-B", "100.00", "CNY"],
        ["2026-03-04 08:20:00", "SYN-020", "SYN-A", "SYN-C", "20.00", "CNY"]])

    def capture():
        full = graph(client, cid)
        bounds = {"start": "2026-03-04 06:00:00", "end": "2026-03-04 12:00:00"} if saved else {}
        body = snapshot(client, cid, full, bounds, scope="visible", visible_accounts=["SYN-A", "SYN-B"],
                        visible_edges=[{"source": "SYN-A", "target": "SYN-B"}])
        if not saved:
            del body["view"]["time_window"]
        body["view"].update(transaction_count=full["transaction_count"], source_funds=full["funds"],
                            source_funds_scope="time_window_selection" if saved else "tracked_selection",
                            relation_filter={"currency": "CNY", "min": "50.00"})
        return body

    old = capture()
    assert publish(client, old).status_code == 200
    client.request("DELETE", "/api/track", json={"case_id": cid, "canvas_id": 0,
                                                 "flow_ids": [ids["SYN-020"]]}).raise_for_status()
    current = capture()
    assert current["view"]["analysis_revision"] == old["view"]["analysis_revision"]
    assert publish(client, current).status_code == 200
    assert publish(client, old).status_code == 409
    for key in ("total_nodes", "total_edges", "transaction_count", "source_funds"):
        changed = deepcopy(current)
        changed["view"][key] = old["view"][key]
        assert publish(client, changed).status_code == 409
