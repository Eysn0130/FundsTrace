"""Same-source serials, held rows and resumed summary choices."""
import pytest

from app import db
from app.services import import_column_decision
from app.services.decisions import calibration
from test_automatic_table_import import preview
from test_cross_source_support import register
from test_decisions_import_queue import models  # noqa: F401
from test_folder_evidence import complete
from test_import_column_apply import active_sources, finished
from test_import_column_decision import repreview
from test_import_summary_agreement import _ledger, _offers, _submit, measured  # noqa: F401
from test_mirror_free_text_orders import A, B, book, listing, plain_bookends


def _same_clock():
    return ("交易时间,本方账号,对方账号,借贷标志,交易金额,币种,业务附言,交易流水号,经办机构号\n"
            "2026-01-02 09:00:00,SYN-A,SYN-B,借,5.239,USD,服务费,FT-810003,0011\n"
            "2026-01-02 10:00:00,SYN-A,SYN-B,借,7.25,USD,货款,FT-810001,0011\n"
            "2026-01-02 10:00:00,SYN-A,SYN-B,借,7.25,USD,货款,FT-810002,0011\n"
            "2026-01-02 11:00:00,SYN-A,SYN-B,借,4.251,USD,交通费,FT-810004,0011\n").encode()


def _graph(client, case, amount):
    ids = [int(r["id"]) for r in listing(client, case)["items"] if r["amount"] == amount]
    client.post("/api/track", json={"case_id": case, "flow_ids": ids}).raise_for_status()
    graph = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()
    [edge] = graph["edges"]
    return edge["cnt"], edge["total"], graph["mirror_pending"], graph["same_side_pending"]


@pytest.mark.usefixtures("remark_headings_left_open")
def test_independent_serials_preserve_both_postings_and_the_held_physical_rows(
        client, database, make_case, measured, monkeypatch):
    raw = _same_clock()
    before, case = make_case("SYN control"), make_case("SYN auto")
    with monkeypatch.context() as control:
        control.setattr(calibration, "ENTRIES", ())
        baseline = preview(client, before, raw)
        _offers(client, before, baseline)
        assert complete(client, before, baseline, ready=True)["result"]["ok"] == 2
    view = preview(client, case, raw)
    [decision] = _offers(client, case, view)
    assert decision["admission"] == "auto"
    ready = _submit(client, case, view, decision).raise_for_status().json()
    assert not ready["automatic"] and not active_sources(case)
    assert ready["table_summary"]["unresolved_examples"] == baseline["table_summary"]["unresolved_examples"]
    job = complete(client, case, ready, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    assert job["result"]["model_mapping"][0]["basis"] == "model_verified"
    with database._lock:
        database._con.close()
        database._con = None
    for case_id, source, summary in ((before, baseline, ""), (case, view, "货款")):
        rows = listing(client, case_id)["items"]
        assert sorted((r["trade_no"], r["summary"], r["amount"], r["currency"]) for r in rows) == [
            ("FT-810001", summary, "7.25", "USD"), ("FT-810002", summary, "7.25", "USD")]
        read = client.get(f"/api/v1/cases/{case_id}/imports/{source['import_id']}/review",
                          params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
        assert [(r["source_row"], r["reason_code"]) for r in read if r["flow_id"] is None] == [
            (2, "amount_precision"), (5, "amount_precision")]
        assert [[c["value"] for c in r["original"]] for r in read] == [
            line.split(",") for line in raw.decode().splitlines()[1:]]
        assert _graph(client, case_id, "7.25") == (2, "14.50", [], [])
    client.delete(f"/api/v1/cases/{case}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not active_sources(case) and not listing(client, case)["items"]


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("payer_first", [False, True])
def test_an_adopted_summary_never_splits_one_transfer_by_the_words_typed_in_it(
        client, make_case, measured, payer_first, late):
    case = make_case()
    payer = book("payer.csv", A, B, "借", [("2026-01-02 10:00:00", "100.00", "900.00", "第一期货款", "SYN-W2-001")])
    payee = book("payee.csv", B, A, "贷", [("2026-01-02 10:00:30", "100.00", "600.00", "第二期货款", "SYN-W2-001")])
    (first, second) = (payer, payee) if payer_first else (payee, payer)
    register(client, case, first)
    plain_bookends(client, case, (1000, 500), (899, 601))
    view = preview(client, case, second[1].replace("摘要".encode(), "业务附言".encode()), second[0])
    [offer] = _offers(client, case, view)
    if late:
        assert complete(client, case, view, ready=True)["stage"] == "done"
        assert _graph(client, case, "100.00") == (1, "100.00", [], [])
        applied = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply", json={
            "column_decisions": [{"receipt_id": offer["position"], "confirmed_by_user": False}],
            "ready_revision": view["ready_evidence"]["revision"]}).raise_for_status().json()
        assert applied["committed"]
        assert finished(client, case, applied["import_id"])["stage"] == "done"
    else:
        ready = _submit(client, case, view, offer).raise_for_status().json()
        assert complete(client, case, ready, ready=True)["stage"] == "done"
    assert _graph(client, case, "100.00") == (1, "100.00", [], [])


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("replaced", [False, True])
def test_resume_after_requalification_or_closure_keeps_the_receipt_without_applying_it(
        client, make_case, measured, monkeypatch, replaced):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    ready = _submit(client, case, view, d).raise_for_status().json()
    assert "summary" in ready["mapping"]
    with monkeypatch.context() as closed:
        closed.setattr(calibration, "ENTRIES", tuple(
            entry._replace(set_sha256="1" * 64) for entry in measured) if replaced else ())
        result = repreview(client, case, ready).raise_for_status().json()
        assert not result["automatic"] and result["mapping"] == view["mapping"]
        offers = _offers(client, case, result)
        assert any(i["position"] == d["position"] and i["status"] == "superseded" for i in offers)
        assert not any(i["status"] == "frozen" for i in offers)
    again = repreview(client, case, result).raise_for_status().json()
    assert again["mapping"] == view["mapping"] and not again["automatic"]
    assert not active_sources(case) and not import_column_decision.memory()
    assert not db.q_raw("select 1 from import_column_rejections")
    assert not db.q_raw("select 1 from flows")


@pytest.mark.usefixtures("remark_headings_left_open")
def test_an_explicit_confirmation_is_not_released_when_the_gate_closes(client, make_case, measured, monkeypatch):
    case = make_case()
    view = preview(client, case, _ledger())
    [offer] = _offers(client, case, view)
    ready = _submit(client, case, view, offer, confirmed_by_user=True).raise_for_status().json()
    monkeypatch.setattr(calibration, "ENTRIES", ())
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/preview"
    body = {"mode": ready["mode"], "mapping": ready["mapping"]}
    stale = client.post(url, json=body)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "ready_evidence_stale"
    resumed = repreview(client, case, ready).raise_for_status().json()
    assert resumed["mapping"] == ready["mapping"] and not resumed["automatic"]
    assert [i["basis"] for i in resumed["table_summary"]["mapping_evidence"]
            if i["field"] == "summary"] == ["manual_override"]
    assert [d["status"] for d in _offers(client, case, resumed)] == ["frozen"]
    assert not active_sources(case)


def _signed_ledger():
    # There is no direction column. Only amounts expressed in whole cents
    # can establish the direction. Neither an endpoint nor a digit is guessed.
    return (_same_clock().decode().replace(",借贷标志,", ",")
            .replace(",SYN-B,借,", ",,-").encode())


@pytest.mark.usefixtures("remark_headings_left_open")
def test_unprinted_endpoint_and_direction_remain_absent_when_only_summary_is_mapped(
        client, database, make_case, measured):
    case = make_case()
    view = preview(client, case, _signed_ledger())
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2, "amount_precision": 2}
    [offer] = _offers(client, case, view)
    assert offer["admission"] == "auto"
    second = _submit(client, case, view, offer).raise_for_status().json()
    assert second["mapping"] == {**view["mapping"], "summary": "业务附言"}
    assert not second["automatic"] and not active_sources(case)
    assert second["table_summary"]["unresolved_examples"] == view["table_summary"]["unresolved_examples"]
    job = complete(client, case, second, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    with database._lock:
        database._con.close()
        database._con = None
    rows = db.q_raw("select payer_account,payee_account,trade_no,amount,summary from flows where case_id=?", [case])
    assert sorted((r["payer_account"], r["payee_account"] or "", r["trade_no"], str(r["amount"]), r["summary"])
                  for r in rows) == [("SYN-A", "", "FT-810001", "7.25", "货款"),
                                     ("SYN-A", "", "FT-810002", "7.25", "货款")]
    journal = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/review",
                         params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
    assert [(r["source_row"], r["reason_code"], r["details"]["validation_issues"]) for r in journal
            if r["flow_id"] is None] == [(i, "amount_precision", "amount_precision,missing_amount,missing_direction")
                                         for i in (2, 5)]
    client.delete(f"/api/v1/cases/{case}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not active_sources(case) and not listing(client, case)["items"]


def test_current_remark_rule_needs_no_offer_and_keeps_both_independent_serials(
        client, make_case, measured, models):
    # Structure reading v28 recognizes 业务附言. The earlier proposal tests
    # leave that heading open explicitly so the full adoption path still runs.
    case = make_case()
    view = preview(client, case, _same_clock())
    assert view["mapping"]["summary"] == "业务附言"
    assert _offers(client, case, view) == [] and not models[0]
    assert not active_sources(case)
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    assert not job["result"].get("model_mapping")
    assert sorted((r["trade_no"], r["summary"], r["amount"], r["currency"])
                  for r in listing(client, case)["items"]) == [
        ("FT-810001", "货款", "7.25", "USD"), ("FT-810002", "货款", "7.25", "USD")]
    assert _graph(client, case, "7.25") == (2, "14.50", [], [])


def test_current_primary_summary_overrides_the_ordinary_join_only_after_repreview(client, make_case):
    case = make_case()
    raw = _ledger("业务附言,备注", ["货款,第一期", "服务费,第二期"])
    view = preview(client, case, raw)
    assert sorted(r["summary"] for r in view["preview"]) == ["服务费；第二期", "货款；第一期"]
    choice = {"member_path": "table.csv", "header_row": 1, "column": 10,
              "fields": ["summary"], "primary": "summary"}
    ready = repreview(client, case, view, column_edits=[choice]).raise_for_status().json()
    assert sorted(r["summary"] for r in ready["preview"]) == ["第一期", "第二期"]
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    stale = client.post(url + "/commit", json={"mode": view["mode"], "mapping": view["mapping"],
                                               "ready_revision": view["ready_evidence"]["revision"]})
    assert stale.status_code == 409 and not active_sources(case)
    job = complete(client, case, ready, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    assert sorted((r["summary"], r["amount"], r["currency"]) for r in listing(client, case)["items"]) == [
        ("第一期", "1.25", "USD"), ("第二期", "2.25", "USD")]
    review = client.get(url + "/review", params={"member_path": "table.csv", "view": "all"})
    assert [[c["value"] for c in row["original"]][-2:] for row in review.raise_for_status().json()["items"]] == [
        ["货款", "第一期"], ["服务费", "第二期"]]
