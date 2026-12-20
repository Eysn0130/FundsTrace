"""Audit scope, same-source serials, mirror safety and resumed summary choices."""
import json

import pytest

from app import db
from app.services import import_column_decision, imports
from app.services.decisions import import_agreement
from test_automatic_table_import import preview
from test_cross_source_support import register
from test_decisions_import_queue import models  # noqa: F401
from test_folder_evidence import complete
from test_import_column_apply import active_sources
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


def test_independent_serials_preserve_both_postings_and_the_held_physical_rows(
        client, database, make_case, measured, monkeypatch):
    raw = _same_clock()
    before, case = make_case("SYN control"), make_case("SYN auto")
    with monkeypatch.context() as control:
        control.setattr(import_agreement, "SUMMARY_MEASUREMENT", None)
        baseline = preview(client, before, raw)
        _offers(client, before, baseline)
        assert complete(client, before, baseline, ready=True)["result"]["ok"] == 2
    view = preview(client, case, raw)
    [decision] = _offers(client, case, view)
    assert decision["admission"] == "auto"
    assert len(decision["proof"]["separation_sha256"]) == 64
    ready = _submit(client, case, view, decision).raise_for_status().json()
    assert not ready["automatic"] and not active_sources(case)
    assert ready["table_summary"]["unresolved_examples"] == baseline["table_summary"]["unresolved_examples"]
    job = complete(client, case, ready, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    assert job["result"]["model_mapping"][0]["basis"] == "model_agreed"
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


def _sides(payer_text, payee_text, *, stamp="2026-01-02 10:00:30"):
    payer = book("payer.csv", A, B, "借", [("2026-01-02 10:00:00", "100.00", "900.00", payer_text, "SYN-W2-001")])
    payee = book("payee.csv", B, A, "贷", [(stamp, "100.00", "600.00", payee_text, "SYN-W2-001")])
    return payer, payee


def _unmapped(carrier):
    return carrier[1].replace("摘要".encode(), "业务附言".encode())


@pytest.mark.parametrize("reverse", [False, True])
def test_a_chinese_instalment_must_not_turn_one_transfer_into_two(client, make_case, measured, reverse):
    case = make_case()
    sides = _sides("第一期货款", "第二期货款")
    first, second = sides if reverse else sides[::-1]
    register(client, case, first)
    plain_bookends(client, case, (1000, 500), (899, 601))
    view = preview(client, case, _unmapped(second), second[0])
    assert all(item["admission"] == "confirm_required" for item in _offers(client, case, view))
    assert complete(client, case, view, ready=True)["stage"] == "done"
    assert _graph(client, case, "100.00") == (1, "100.00", [], [])


@pytest.mark.parametrize("replaced", [False, True])
def test_resume_after_requalification_or_closure_keeps_the_receipt_without_applying_it(
        client, make_case, measured, monkeypatch, replaced):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    ready = _submit(client, case, view, d).raise_for_status().json()
    assert "summary" in ready["mapping"]
    with monkeypatch.context() as closed:
        closed.setattr(import_agreement, "SUMMARY_MEASUREMENT", {**measured, "set": "other"} if replaced else None)
        result = repreview(client, case, ready).raise_for_status().json()
        assert not result["automatic"] and result["mapping"] == view["mapping"]
        offers = _offers(client, case, result)
        assert any(i["position"] == d["position"] and i["status"] == "superseded" for i in offers)
        assert not any(i["status"] == "frozen" for i in offers)
    again = repreview(client, case, result).raise_for_status().json()
    assert again["mapping"] == view["mapping"] and not again["automatic"]
    assert all(d["admission"] != "auto" for d in _offers(client, case, again) if d["status"] == "suggested")
    assert not active_sources(case) and not import_column_decision.memory()
    assert not db.q_raw("select 1 from import_column_rejections")
    assert not db.q_raw("select 1 from flows")


def test_unusable_shared_cited_or_ambiguous_numbers_and_changed_text_cannot_resolve_a_tie(
        client, make_case, measured):
    raw = _same_clock()
    case = make_case()
    for data in (
            raw.replace(b"FT-810002", b""), raw.replace(b"FT-810002", b"N/A"),
            raw.replace(b"FT-810002", b"000000"), raw.replace(b"FT-810002", b"111111"),
            raw.replace(b"FT-810002", b"FT-810001"), raw.replace(b"FT-810002", b"ft0810001"),
            raw.replace(b"FT-810002", b"FT-81-0001"),
            raw.replace(b"FT-810003", b"FT-810002"),  # held precision row also cites it
            raw.replace(b"FT-810002", b"001100").replace(b"0011\n", b"001100\n", 1),
            raw.replace(b"FT-810002", b"001100").replace(b"FT-810001,0011", b"FT-810001,01100"),
            raw.replace("交易流水号".encode(), "凭证号".encode()),
            raw.replace("交易流水号".encode(), "商户订单号".encode()),
            raw.replace("交易流水号".encode(), "原交易流水号".encode()),
            raw.replace("交易流水号".encode(), "序号".encode()),
            raw.replace("经办机构号".encode(), "交易唯一编码".encode()),
            raw.replace("货款".encode(), "购货款".encode(), 1),
            raw.replace("货款".encode(), " 货款 ".encode(), 1),
            raw + raw.splitlines()[2].replace(b"FT-810001", b"FT-810005") + b"\n",
            raw.replace("SYN-A,SYN-B,借,7.25".encode(), "SYN-B,SYN-A,贷,7.25".encode(), 1)):
        view = preview(client, case, data)
        assert all(item["admission"] != "auto" for item in _offers(client, case, view)), data
    assert not active_sources(case)


def test_separation_is_bound_to_the_recorded_pair_and_current_file_at_repreview_and_write(
        client, make_case, measured):
    case = make_case()
    view = preview(client, case, _same_clock())
    [offer] = _offers(client, case, view)
    uid = view["import_id"]
    [original] = db.q_raw("select decision_json from import_column_decisions where import_id=?", [uid])
    staged = json.loads(original["decision_json"])
    staged["proof"]["separation_sha256"] = "f" * 64
    db.x("update import_column_decisions set decision_json=? where import_id=?", [json.dumps(staged), uid])
    assert _submit(client, case, view, offer).status_code == 422
    db.x("update import_column_decisions set decision_json=? where import_id=?", [original["decision_json"], uid])
    path = imports._path(uid, ".csv")
    path.write_bytes(_same_clock().replace(b"FT-810002", b"FT-820002"))
    assert _submit(client, case, view, offer).status_code == 409
    path.write_bytes(_same_clock())
    ready = _submit(client, case, view, offer).raise_for_status().json()
    request = json.loads(imports._session(case, uid)["request_json"])
    [entry] = import_column_decision.frozen(request)
    entry["decision"]["proof"].pop("separation_sha256")
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), uid])
    job = complete(client, case, ready, ready=True)
    assert job["stage"] == "error" and job["error_code"] == "preview_history_changed"
    assert not active_sources(case) and not listing(client, case)["items"]


def test_uncoded_summary_retains_mirror_competition_at_proposal_and_write(client, make_case, measured):
    for i, stamp in enumerate(("2026-01-02 10:00:30", "2026-01-05 11:00:00", "2026-01-12 14:00:00")):
        case = make_case(f"SYN uncoded mirror {i}")
        payer, payee = _sides("货款", "服务费", stamp=stamp)
        view = preview(client, case, _unmapped(payer), payer[0])
        [offer] = _offers(client, case, view)
        assert offer["admission"] == "auto"
        ready = _submit(client, case, view, offer).raise_for_status().json()
        prior = register(client, case, payee)
        job = complete(client, case, ready, ready=True)
        assert job["stage"] == "error" and job["error_code"] == "preview_history_changed"
        assert active_sources(case) == [prior["source_id"]]
        second = preview(client, case, _unmapped(payer), payer[0])
        assert all(item["admission"] != "auto" for item in _offers(client, case, second))
        assert active_sources(case) == [prior["source_id"]]


def test_coded_text_is_not_automatically_applied_even_before_the_opposite_ledger_arrives(
        client, make_case, measured):
    case = make_case()
    for text in ("第一期货款", "第贰笔转账", "第三批服务费", "付款指令货款", "订单货款"):
        view = preview(client, case, _ledger(texts=("货款", "代发工资", "交通费", text)))
        assert not [item for item in _offers(client, case, view) if item["admission"] == "auto"], text
    assert not active_sources(case)


def test_an_explicit_confirmation_is_not_released_when_the_gate_closes(client, make_case, measured, monkeypatch):
    case = make_case()
    view = preview(client, case, _ledger())
    [offer] = _offers(client, case, view)
    ready = _submit(client, case, view, offer, confirmed_by_user=True).raise_for_status().json()
    monkeypatch.setattr(import_agreement, "SUMMARY_MEASUREMENT", None)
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


def test_signed_ledger_still_needs_unambiguous_own_account_and_independent_serials(
        client, make_case, measured):
    case = make_case()
    raw = _signed_ledger()
    for data in (raw.replace(b"FT-810002", b"FT-810001"), raw.replace(b"FT-810002", b""),
                 raw.replace(b"SYN-A", b""), raw.replace(b"-5.239", b"invalid"),
                 raw.replace(b"SYN-A,,", b"SYN-A,SYN-A,")):
        view = preview(client, case, data)
        assert not [d for d in _offers(client, case, view) if d["admission"] == "auto"]
    assert not active_sources(case)
