"""A playback caption covers the whole frame, including records without a drawn edge."""
from copy import deepcopy
import io

from PIL import Image
import pytest

from test_export_integrity import records, workbook
from test_export_pending_note import graph, models_handed_to_g6, raw_graph_snapshot, view_scope
from test_graph_image_export import image_url, read_pdf_info, synthetic_image
from test_graph_view_export import export_data
from test_time_playback_date_only import CURRENCIES, cny, projection, scene, source_postings, tracked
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


def filtered_scene(client, make_case):
    return tracked(client, make_case, [
        ["2026-03-04 08:10:00", "SYN-100", "SYN-A", "SYN-B", "100.00", "CNY"],
        ["2026-03-04 08:20:00", "SYN-020", "SYN-A", "SYN-C", "20.00", "CNY"],
        ["2026-03-04 10:30:00", "SYN-025", "SYN-A", "SYN-D", "25.00", "CNY"]])


def test_window_count_precedes_amount_filter_but_follows_time_selection(client, make_case):
    cid, _ = filtered_scene(client, make_case)
    full = graph(client, cid)
    window = dict(start="2026-03-04 08:00:00", end="2026-03-04 09:00:00", include_undated=False)
    frame = projection(client, cid, **window)
    assert full["transaction_count"] == 3
    assert frame["summary"]["transactions"] == dict(cnt=2, total="120.00", amount_totals=cny("120.00"))
    body = snapshot(client, cid, full, window, scope="visible", visible_accounts=["SYN-A", "SYN-B"],
                    visible_edges=[{"source": "SYN-A", "target": "SYN-B"}])
    body["view"].update(statistics_policy="selected-transactions-v1", source_funds_scope="time_window_selection",
                        transaction_count=2, source_funds=frame["funds"], relation_filter={"currency": "CNY", "min": "50.00"})
    for extra in ({}, {"membership_digest": full["membership_digest"]}):
        html = publish(client, {**body, **extra}).raise_for_status().text
        assert "时间窗内追踪选择 2 笔，所选原观察 2 条" in view_scope(html)
        assert "2 / 4 个账户 · 1 / 3 条关系" in view_scope(html)
        [edge] = models_handed_to_g6(html)["edges"]
        assert (edge["data"]["cnt"], edge["data"]["total"]) == (1, "100.00")
        for wrong in (1, 3):
            stale = dict(body, **extra, view=dict(body["view"], transaction_count=wrong))
            assert publish(client, stale).status_code == 409
    # Older filtered snapshots repeated their local counts in both fields.
    local = dict(body, view=dict(body["view"], total_nodes=2, total_edges=1))
    assert publish(client, local).status_code == 409
    local["membership_digest"] = full["membership_digest"]
    rebuilt = publish(client, local).raise_for_status().text
    assert "2 / 4 个账户 · 1 / 3 条关系" in view_scope(rebuilt)


def test_window_uses_the_timeline_even_with_an_unlinked_withdrawal(client, make_case):
    from test_counterparty_terminals import imported, statement, track_all
    from test_proven_destinations import A, B

    cid = make_case()
    imported(client, cid, statement(
        ("2026-05-19 09:00:00", A, "甲", B, "乙", "出", "100.00", "CNY", "转账"),
        ("2026-05-19 09:15:00", A, "甲", "", "", "出", "10.00", "CNY", "ATM取现")))
    track_all(client, cid)
    full = graph(client, cid)
    window = dict(end="2026-05-19T09:30:00", include_undated=False)
    frame = projection(client, cid, **window)
    assert full["transaction_count"] == 2 and frame["summary"]["transactions"]["total"] == "100.00"
    body = raw_graph_snapshot(cid, frame)
    body["view"].update(scope="visible", mode="filtered", time_window=window, transaction_count=1,
                        statistics_policy="selected-transactions-v1", source_funds_scope="time_window_selection",
                        source_funds=frame["funds"])
    assert "时间窗内追踪选择 1 笔" in view_scope(publish(client, body).raise_for_status().text)
    body["view"].update(transaction_count=2, source_funds=full["funds"])
    assert publish(client, body).status_code == 409


def test_image_denominators_follow_the_canvas_even_when_the_visible_ids_do_not_change(client, make_case):
    cid, ids = filtered_scene(client, make_case)
    outside = dict(case_id=cid, canvas_id=0, flow_ids=[ids["SYN-025"]])
    client.request("DELETE", "/api/track", json=outside).raise_for_status()
    old = graph(client, cid)
    client.post("/api/track", json=outside).raise_for_status()
    full = graph(client, cid)
    assert full["analysis_revision"] == old["analysis_revision"] and full["membership_digest"] != old["membership_digest"]
    caption = ("FundsTrace · 当前筛选视图 2/4 个账户 · 1/3 条关系 · 导出全部标签\n"
               "关系筛选：CNY · 50.00 — 不限上界；金额范围相交的关系保留待核；追踪数据未删除\n"
               "金额→线宽：CNY — — — · sqrt · 全追踪图统一比例 1.5–7；未确定金额不映射线宽")
    image = dict(case_id=cid, canvas_id=0, flow_ids=[ids["SYN-100"]], image=image_url(synthetic_image()),
                 description=caption, expected_revision=full["analysis_revision"])
    for ext in ("png", "pdf"):
        result = publish(client, image, ext).raise_for_status()
        if ext == "png":
            with Image.open(io.BytesIO(result.content)) as png:
                assert png.info["Description"] == caption
        else:
            assert read_pdf_info(result.content)["Subject"] == caption
        for wrong in (caption.replace("2/4", "2/3"), caption.replace("1/3", "1/2"),
                      caption.replace("— — —", "20.00 — 100.00")):
            assert publish(client, dict(image, description=wrong), ext).status_code == 409
        assert publish(client, dict(image, description="SYN 普通图"), ext).status_code == 200
    client.request("DELETE", "/api/track", json=outside).raise_for_status()
    for ext in ("png", "pdf"):
        assert publish(client, image, ext).status_code == 409
        assert publish(client, dict(image, description=caption.splitlines()[0]), ext).status_code == 409


@pytest.mark.usefixtures("former_amount_sign_reading")
def test_filtered_window_keeps_the_source_posting_on_the_visible_payment(client, make_case):
    from test_export_integrity import imported
    from test_source_ledger import imported as ledger
    from test_time_playback_date_only import HEADERS

    cid, _, _ = ledger(client, make_case)
    imported(client, cid, HEADERS, [["2037-02-03 09:10:00", "SYN-MORE", "SYN-E", "SYN-F", "1.00", "CNY"]])
    rows = client.get("/api/flows", params={"case_id": cid}).raise_for_status().json()["rows"]
    ids = {r["amount"]: int(r["id"]) for r in rows}
    selected = [ids["10.00"], ids["-5.00"]]
    client.post("/api/track", json=dict(case_id=cid, flow_ids=selected + [ids["1.00"]])).raise_for_status()
    full = graph(client, cid)
    window = dict(end="2037-02-04", include_undated=False)
    frame = projection(client, cid, **window)
    [payment] = [e for e in frame["edges"] if e["total"] == "10.00"]
    assert list(map(int, payment["ids"])) == [ids["10.00"]]
    pair = {key: payment[key] for key in ("source", "target")}
    body = snapshot(client, cid, full, window, scope="visible", visible_accounts=list(pair.values()), visible_edges=[pair])
    assert set(body["edges"][0]["ids"]) == set(selected)
    caption = ("FundsTrace · 当前筛选视图 2/4 个账户 · 1/2 条关系 · 导出全部标签\n"
               "关系筛选：CNY · 5.00 — 不限上界；金额范围相交的关系保留待核；追踪数据未删除")
    image = dict(case_id=cid, canvas_id=0, flow_ids=selected, image=image_url(synthetic_image()),
                 time_window=window, description=caption, expected_revision=full["analysis_revision"],
                 membership_digest=full["membership_digest"])
    for ext in ("png", "pdf"):
        assert publish(client, image, ext).status_code == 200
        assert publish(client, dict(image, flow_ids=payment["ids"]), ext).status_code == 409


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
    # The official renderer sends the structured frame and the caption together.
    # A current digest cannot vouch for a different count in the file itself.
    for ext in ("png", "pdf"):
        image = dict(old[ext], membership_digest=before, time_window=old["html"]["view"]["time_window"])
        assert publish(client, image, ext).status_code == 200
        image["description"] = image["description"].replace("确定 1 笔", "确定 3 笔")
        assert publish(client, image, ext).status_code == 409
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


def test_compat_exports_cannot_lose_a_new_match_at_constant_count_and_amount(client, make_case):
    cid, ids = tracked(client, make_case, [
        [f"2026-03-04 08:1{i}:00", f"SYN-{amt}", "SYN-A", f"SYN-{peer}", f"{amt}.00", "CNY"]
        for i, (amt, peer) in enumerate([(100, "B"), (45, "C"), (40, "D"), (65, "C"), (20, "D")])])

    def select(method, values):
        client.request(method, "/api/track", json={"case_id": cid, "canvas_id": 0,
                       "flow_ids": [ids[f"SYN-{v}"] for v in values]}).raise_for_status()

    select("DELETE", (65, 20))
    full = graph(client, cid)
    selected = client.post("/api/graph/view", json={"case_id": cid, "canvas_id": 0, "scope": "visible",
        "visible_accounts": ["SYN-A", "SYN-B"], "visible_edges": [{"source": "SYN-A", "target": "SYN-B"}]}).json()
    html = raw_graph_snapshot(cid, selected)
    html["view"].update(scope="visible", mode="filtered", relation_filter={"currency": "CNY", "min": "50.00"},
                        total_nodes=4, total_edges=3, transaction_count=3, source_funds=full["funds"])
    img = dict(case_id=cid, canvas_id=0, image=image_url(synthetic_image()), flow_ids=[ids["SYN-100"]],
               expected_revision=full["analysis_revision"],
               description="关系筛选：CNY · 50.00 — 不限上界；金额范围相交的关系保留待核；追踪数据未删除")
    for ext, body in (("html", html), ("png", img), ("pdf", img)):
        assert publish(client, body, ext).status_code == 200
    select("DELETE", (45, 40))
    select("POST", (65, 20))
    current = graph(client, cid)
    assert full["funds"] == current["funds"] and current["analysis_revision"] == full["analysis_revision"]
    for ext, body in (("html", html), ("png", img), ("pdf", img)):
        assert publish(client, body, ext).status_code == 409
    # A current binding still permits hiding a matching account in the live view.
    assert publish(client, dict(html, membership_digest=current["membership_digest"])).status_code == 200
    for ext in ("png", "pdf"):
        assert publish(client, dict(img, membership_digest=current["membership_digest"]), ext).status_code == 200
    assert publish(client, raw_graph_snapshot(cid, current)).status_code == 200
    select("POST", (40,))
    assert publish(client, raw_graph_snapshot(cid, current)).status_code == 409


def test_width_legend_depends_on_undrawn_confirmed_members(client, make_case, database):
    from test_event_import import accepted, csv_rows, transaction
    from decimal import Decimal

    cid = make_case()
    entries = []
    for side in ("payer", "payee"):
        balances = {"SYN-A": 500, "SYN-B": 0, "SYN-C": 0, "SYN-D": 0}
        rows = []
        for n, (dest, amount) in enumerate([("B", 100), ("C", 25), ("D", 40), ("C", 20), ("D", 45)], 1):
            payee = "SYN-" + dest
            own = "SYN-A" if side == "payer" else payee
            balances[own] += -amount if side == "payer" else amount
            rows.append(transaction(own, 收款账号=payee, 交易时间=f"2026-01-01 10:0{n}:00",
                                    交易金额=f"{amount}.00", 交易流水号=f"SYN-{side}-{n}",
                                    跨账簿事件参考号=f"SYN-E{n}", 记账顺序号=str(n),
                                    本笔交易后账面余额=f"{balances[own]}.00"))
        entries.append((side + ".csv", csv_rows(rows)))
    _, result = accepted(client, cid, entries, scope_bank=None)
    assert result["ok"] == 10

    def select(method, amounts):
        ids = [item["id"] for item in database.q_raw("select id,amount from flows where case_id=?", [cid])
               if Decimal(str(item["amount"])) in amounts]
        client.request(method, "/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": ids}).raise_for_status()

    def capture(low):
        full = graph(client, cid)
        # The projection uses resolved entity IDs, not the two raw book spellings.
        [edge] = [e for e in full["edges"] if e["funds"]["totals"][0].get("amount") == "100.00"]
        pair = {key: edge[key] for key in ("source", "target")}
        view = client.post("/api/graph/view", json={"case_id": cid, "canvas_id": 0, "scope": "visible",
            "visible_accounts": list(pair.values()), "visible_edges": [pair]}).raise_for_status().json()
        html = raw_graph_snapshot(cid, view)
        html["view"].update(scope="visible", mode="filtered", total_nodes=4, total_edges=3,
            relation_filter={"currency": "CNY", "min": "50.00"},
            amount_width={"currency": "CNY", "min_amount": low, "max_amount": "100.00",
                          "min_width": 1.5, "max_width": 7, "scale": "full-graph", "transform": "sqrt",
                          "missing_edges": 0, "invalid_edges": 0})
        img = dict(case_id=cid, canvas_id=0, image=image_url(synthetic_image()), flow_ids=view["edges"][0]["ids"],
                   expected_revision=full["analysis_revision"],
                   description=f"金额→线宽：CNY {low} — 100.00 · sqrt · 全追踪图统一比例 1.5–7；未确定金额不映射线宽")
        return {"html": html, "png": img, "pdf": img}

    select("POST", {100, 25, 40})
    old = capture("25.00")
    for ext, body in old.items():
        publish(client, body, ext).raise_for_status()
    # Only the 100.00 payment (two originals) is in this window. Neither
    # the count of originals nor the 25.00 full-canvas minimum applies.
    window = dict(end="2026-01-01 10:01:30", include_undated=False)
    frame = projection(client, cid, **window)
    assert frame["transaction_count"] == 1 and frame["funds"]["observation_count"] == 2
    timed = raw_graph_snapshot(cid, frame)
    timed["view"].update(scope="visible", mode="filtered", total_nodes=4, total_edges=3, time_window=window,
                         source_funds_scope="time_window_selection", transaction_count=1,
                         amount_width=dict(old["html"]["view"]["amount_width"], min_amount="100.00"))
    assert "当前时间窗口内全图统一比例" in publish(client, timed).raise_for_status().text
    timed["view"]["amount_width"]["min_amount"] = "25.00"
    assert publish(client, timed).status_code == 409
    for ext in ("png", "pdf"):
        stale = old[ext]["description"].replace("全追踪图", "当前时间窗口内全追踪图")
        image = dict(old[ext], time_window=window, description=stale.replace("25.00", "100.00"))
        assert publish(client, image, ext).status_code == 200
        assert publish(client, dict(image, description=stale), ext).status_code == 409
    select("DELETE", {25, 40})
    select("POST", {20, 45})
    for ext, body in capture("20.00").items():
        assert publish(client, old[ext], ext).status_code == 409
        publish(client, body, ext).raise_for_status()
