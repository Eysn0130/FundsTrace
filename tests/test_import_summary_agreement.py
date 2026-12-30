"""A summary column adopted under a calibration of its unit, through the product queue, preview and import.

Synthetic originals, no model weights."""
from contextlib import contextmanager
import json
from decimal import Decimal

import pytest

from app import db
from app.services import import_column_decision, imports
from app.services.decisions import calibration, import_agreement, import_assessed, import_queue, registry, review
from app.services.desktop_model_trial import ProviderError
from test_automatic_table_import import preview
from test_decisions_import_queue import models, staged  # noqa: F401
from test_folder_evidence import complete
from test_import_column_apply import active_sources
from test_import_column_decision import repreview

pytestmark = pytest.mark.usefixtures("remark_headings_left_open")


def _ledger(heading="业务附言", texts=("货款", "代发工资", "  水电费  ", "交通费")):
    header = f"交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,交易币种,余额,{heading}\n"
    rows, balance = [], Decimal("100.00")
    for n, text in enumerate(texts, 1):
        balance -= Decimal(f"{n}.25")
        rows.append(f"2026-01-01 10:0{n}:00,SYN-A,SYN-B,合成乙,出,{n}.25,USD,{balance},{text}\n")
    return (header + "".join(rows)).encode()


@pytest.fixture
def measured(monkeypatch, client, models):
    """Both first models name the summary column; its unit carries a synthetic entry, which exists only in the test."""
    model = calibration.model_revision(client.app.state.model_runtime, review.REVIEW_VERSION)
    entries = tuple(calibration.Entry("import", import_assessed.CLAIM, "summary__whole_column",
                                      import_assessed.question(narrowed), model, 0.75, None, 300, 0, "0" * 64)
                    for narrowed in (False, True))
    monkeypatch.setattr(calibration, "ENTRIES", entries)
    models[1]["answer"] = lambda _role, _text: ("summary", 0.95)
    return entries


def _offers(client, case, view):
    assert import_queue.settle(client.app, 10)
    return staged(client, case, view).raise_for_status().json()["decisions"]


def _submit(client, case, view, decision, **options):
    return repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": False, **options}])


def test_only_the_proved_mapping_changes_and_the_import_waits_for_confirmation(
        client, database, make_case, models, measured):
    case = make_case()
    data = _ledger()
    view = preview(client, case, data)
    assert "summary" not in view["mapping"]
    [decision] = _offers(client, case, view)
    assert (decision["field"], decision["column"], decision["basis"], decision["status"]) == (
        "summary", 9, "model_header_choice", "suggested")
    assert decision["admission"] == "auto" and decision["agreement"]["admitted"] is True
    assert decision["proof"]["kind"] == "assessed_column"
    assert decision["proof"]["path"] == "summary__whole_column"
    assert decision["gate"]["material_version"] == "import-column-use-v16" and decision["review"] is None
    assert len(models[0]) == 2 and len({port for port, _ in models[0]}) == 2
    assert all(set(json.loads(body)["questions"]["choice"]["criteria"]) == {"summary", "NEW", "NONE"}
               for _, body in models[0])
    assert "货款" not in json.dumps(decision, ensure_ascii=False)
    second = _submit(client, case, view, decision).raise_for_status().json()
    assert second["automatic"] is False and second["mapping"] == {**view["mapping"], "summary": "业务附言"}
    assert not active_sources(case) and not db.q_raw("select 1 from flows") and not import_column_decision.memory()
    assert [(item["status"], item["position"]) for item in _offers(client, case, second)] == [
        ("frozen", decision["position"])]
    assert _submit(client, case, view, decision).status_code == 409
    third = repreview(client, case, second).raise_for_status().json()
    assert third["automatic"] is False and third["mapping"] == second["mapping"]
    job = complete(client, case, third, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 4
    assert job["result"]["model_mapping"] == [{
        "field": "summary", "column": 9, "basis": "model_verified", "model_suggested": False,
        "member_path": "table.csv", "header_row": 1, "decided_by": "two_plus_one", "proof_kind": "assessed_column"}]
    assert import_queue.settle(client.app, 10) and len(models[0]) == 2
    with database._lock:
        database._con.close()
        database._con = None
    base = f"/api/v1/cases/{case}"
    rows = client.get(base + "/flows?granularity=observations").raise_for_status().json()["items"]
    assert sorted((r["trade_time"], r["amount"], r["balance"], r["currency"], r["payer_account"],
                   r["payee_account"], r["summary"]) for r in rows) == [
        (f"2026-01-01 10:0{n}:00", f"{n}.25", balance, "USD", "SYN-A", "SYN-B", text)
        for n, (balance, text) in enumerate((("98.75", "货款"), ("96.50", "代发工资"),
                                            ("93.25", "水电费"), ("89.00", "交通费")), 1)]
    read = client.get(base + f"/imports/{view['import_id']}/review",
                      params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
    assert [[c["value"] for c in r["original"]] for r in read] == [
        line.split(",") for line in data.decode().splitlines()[1:]]
    assert all(r["original"][-1]["fields"] == ["summary"] for r in read)
    client.delete(base + f"/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not active_sources(case) and client.get(base + "/flows").json()["total"] == 0


def test_automatic_admission_requires_one_explicit_boolean_choice_and_preserves_withdrawal(
        client, make_case, measured):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    choice = {"receipt_id": d["position"], "confirmed_by_user": False}
    for payload in ([choice, choice], [dict(choice, rejected_by_user=1)],
                    [dict(choice, confirmed_by_user=True, rejected_by_user=True)],
                    *([dict(choice, confirmed_by_user=value)] for value in (None, 0, "false", "true"))):
        assert repreview(client, case, view, column_decisions=payload).status_code == 422
    assert repreview(client, case, view, column_decisions=[choice],
                     reference_policy="transaction-reference-v1").status_code == 422
    assert not active_sources(case) and not import_column_decision.memory()
    second = _submit(client, case, view, d).raise_for_status().json()
    third = _submit(client, case, second, d, rejected_by_user=True).raise_for_status().json()
    assert "summary" not in third["mapping"]
    assert any(item["status"] == "rejected" for item in _offers(client, case, third))
    again = preview(client, case, _ledger())
    [suggestion] = _offers(client, case, again)
    assert suggestion["admission"] == "confirm_required"
    assert _submit(client, case, again, suggestion).status_code == 422
    ready = _submit(client, case, again, suggestion, confirmed_by_user=True).raise_for_status().json()
    assert [(e["field"], e["basis"]) for e in ready["table_summary"]["mapping_evidence"]
            if e["field"] == "summary"] == [("summary", "manual_override")]
    assert not active_sources(case)


def test_a_staged_proof_cannot_be_relabelled_or_detached_from_its_actual_attempt(client, make_case, measured):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    uid = view["import_id"]
    [row] = db.q_raw("select decision_json from import_column_decisions where import_id=?", [uid])
    original = json.loads(row["decision_json"])
    for patch in ({"admission": "confirm_required"}, {"proof": {"kind": "none"}}, {"column": 8},
                  {"header_sha256": "1" * 64}, {"material_sha256": "2" * 64},
                  {"field": "counter_name"}, {"field": "balance"}, {"runtime_revision": "rt-" + "5"*24},
                  {"gate": {**d["gate"], "unit_model": "fa-old:rt-old"}},
                  {"scope": {**d["scope"], "region_last_row": 4}}, {"scope": {**d["scope"], "header_row": True}},
                  {"proof": {**d["proof"], "version": "old"}}, {"proof": {**d["proof"], "scope_digest": "3"*64}}):
        db.x("update import_column_decisions set decision_json=? where import_id=?",
             [json.dumps({**original, **patch}), uid])
        assert _submit(client, case, view, d).status_code == 422, patch
    db.x("update import_column_decisions set decision_json=? where import_id=?", [row["decision_json"], uid])
    db.x("update model_attempts set gate_passed=false where case_id=? and position=?", [case, d["position"]])
    assert _submit(client, case, view, d).status_code == 422
    assert import_column_decision.KEY not in json.loads(imports._session(case, uid)["request_json"])
    assert not active_sources(case)


def test_the_retained_bytes_and_the_write_plan_are_rechecked(client, make_case, measured, monkeypatch):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    original_parse = imports._parse

    def changed_parse(*args, **kwargs):
        parsed = original_parse(*args, **kwargs)
        if kwargs.get("model_columns"):
            [item] = [e for e in parsed[0].attrs["table_plan"]["mapping_evidence"] if e["field"] == "summary"]
            item["column_index"] += 1
        return parsed

    with monkeypatch.context() as patch:
        patch.setattr(imports, "_parse", changed_parse)
        response = _submit(client, case, view, d)
        assert response.status_code == 422 and response.json()["error"]["code"] == "column_decision_not_applied"
    path = imports._path(view["import_id"], ".csv")
    path.write_bytes(_ledger().replace(b"4.25", b"5.25"))
    assert _submit(client, case, view, d).status_code == 409
    assert not active_sources(case)


@pytest.mark.parametrize("stands", [True, False])
def test_manual_review_replays_an_adopted_summary_only_while_its_calibration_stands(
        client, make_case, measured, monkeypatch, stands):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    ready = _submit(client, case, view, d).raise_for_status().json()
    assert complete(client, case, ready, ready=True)["stage"] == "done"
    if not stands:
        monkeypatch.setattr(calibration, "ENTRIES", ())
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply"
    reviewed = client.post(url, json={"manual_review": True, "preview_only": True,
                                      "ready_revision": ready["ready_evidence"]["revision"]})
    result = reviewed.raise_for_status().json()
    assert not result["committed"] and not result["preview"]["automatic"]
    assert result["preview"]["mapping"] == (ready if stands else view)["mapping"]
    assert result["import_id"] != view["import_id"]
    [offer] = _offers(client, case, result["preview"])
    assert (offer["status"], offer["admission"]) == (("frozen", "auto") if stands else ("suggested", "confirm_required"))
    assert active_sources(case) == [view["import_id"]]
    assert {row["summary"] for row in db.q_raw("select summary from flows where case_id=?", [case])} == {
        "货款", "代发工资", "水电费", "交通费"}


def test_an_explicitly_confirmed_summary_remains_manual_when_reopened(client, make_case, measured):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    assert d["admission"] == "auto"
    ready = _submit(client, case, view, d, confirmed_by_user=True).raise_for_status().json()
    [entry] = complete(client, case, ready, ready=True)["result"]["model_mapping"]
    assert entry["basis"] == "manual_override" and entry["proof_kind"] == "none"
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply"
    reply = client.post(url, json={"manual_review": True, "preview_only": True,
                                  "ready_revision": ready["ready_evidence"]["revision"]}).raise_for_status().json()
    assert not reply["committed"] and not reply["preview"]["automatic"]
    assert [(e["field"], e["basis"]) for e in reply["preview"]["table_summary"]["mapping_evidence"]
            if e["field"] == "summary"] == [("summary", "manual_override")]
    assert active_sources(case) == [view["import_id"]]


def _partial_ledger():
    data = _ledger("交易摘要信息,经办机构号,柜员号,交易代码",
                   ("代扣,0021,0101,101", "跨行转账,0021,0102,202", "  水电费  ,0022,0103,303", "扣划,0022,0104,404"))
    # Two amounts cannot be expressed as cents. The previous balance cannot
    # settle the first one or prove either neighbouring cent for the third.
    return data.replace(b",1.25,", b",1.257,").replace(b",3.25,", b",3.571,")


def test_only_the_summary_is_used_and_interleaved_precision_errors_stay_unresolved(
        client, database, make_case, measured, monkeypatch):
    raw = _partial_ledger()
    before, case = make_case("SYN rules"), make_case("SYN measured")
    with monkeypatch.context() as control:
        control.setattr(calibration, "ENTRIES", ())
        original = preview(client, before, raw)
        assert all(item["admission"] == "confirm_required" for item in _offers(client, before, original))
        control_job = complete(client, before, original, ready=True)
        assert control_job["result"]["ok"] == 2 and not control_job["result"].get("model_mapping")

    view = preview(client, case, raw)
    [d] = _offers(client, case, view)
    assert d["admission"] == "auto"
    second = _submit(client, case, view, d).raise_for_status().json()
    assert not second["automatic"] and not active_sources(case)
    assert second["mapping"] == {**original["mapping"], "summary": "交易摘要信息"}
    for item in (original, view, second):
        summary = item["table_summary"]
        assert summary["reason_counts"] == {"transaction_valid": 2, "amount_precision": 2}
        assert summary["currency_totals"] == {"USD": "6.50"}
        assert summary["unresolved_examples"] == original["table_summary"]["unresolved_examples"]
    job = complete(client, case, second, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    [used] = job["result"]["model_mapping"]
    assert (used["column"], used["field"], used["basis"]) == (9, "summary", "model_verified")
    with database._lock:
        database._con.close()
        database._con = None

    def journal(case_id, upload):
        base = f"/api/v1/cases/{case_id}/imports/{upload['import_id']}"
        return client.get(base + "/review", params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]

    old, current = journal(before, original), journal(case, second)
    assert len(old) == len(current) == 4
    assert [[cell["value"] for cell in item["original"]] for item in current] == [
        line.split(",") for line in raw.decode().splitlines()[1:]]
    for i in (0, 2):
        prior, actual = old[i], current[i]
        assert actual["source_row"] == i + 2 and actual["flow_id"] is None
        assert actual["reason_code"] == "amount_precision" and actual["disposition"] == "unresolved"
        assert actual["original"][8]["fields"] == ["summary"]
        # The only two changes are the region's new contract digest and
        # the newly labelled column. Every held record remains intact.
        assert actual["details"].pop("contract_sha256") != prior["details"].pop("contract_sha256")
        assert not prior["original"][8]["fields"]
        actual["original"][8]["fields"] = []
        assert actual == prior
    base = f"/api/v1/cases/{case}"
    rows = client.get(base + "/flows?granularity=observations").raise_for_status().json()["items"]
    assert sorted((r["amount"], r["currency"], r["payer_account"], r["payee_account"], r["summary"])
                  for r in rows) == [("2.25", "USD", "SYN-A", "SYN-B", "跨行转账"),
                                     ("4.25", "USD", "SYN-A", "SYN-B", "扣划")]
    client.delete(base + f"/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not active_sources(case) and client.get(base + "/flows").json()["total"] == 0


@pytest.mark.parametrize("withdraw", [True, False])
def test_expired_summary_qualification_keeps_an_explicit_history_choice(client, make_case, measured, monkeypatch, withdraw):
    case = make_case()
    view = preview(client, case, _ledger())
    [offer] = _offers(client, case, view)
    frozen = _submit(client, case, view, offer).raise_for_status().json()
    monkeypatch.setattr(calibration, "ENTRIES", ())
    [old] = _offers(client, case, frozen)
    assert old["status"] == "frozen"
    assert not import_agreement.withdrawn(old["header_sha256"], "summary", 9)
    assert old["agreement"].get("withdrawable") is True
    if not withdraw:
        renewed = repreview(client, case, frozen).raise_for_status().json()
        assert renewed["mapping"] == view["mapping"] and not renewed["automatic"]
        assert not import_agreement.withdrawn(old["header_sha256"], "summary", 9)
        assert _submit(client, case, frozen, old, rejected_by_user=True).status_code == 409
        assert not active_sources(case)
        return
    reset = _submit(client, case, frozen, old, rejected_by_user=True).raise_for_status().json()
    assert reset["mapping"] == view["mapping"]
    assert import_agreement.withdrawn(old["header_sha256"], "summary", 9)
    assert _submit(client, case, frozen, old, rejected_by_user=True).status_code == 409
    assert not active_sources(case)


def test_unfrozen_summary_is_not_a_frozen_withdrawal(client, make_case, measured):
    case = make_case()
    view = preview(client, case, _ledger())
    [offer] = _offers(client, case, view)
    assert _submit(client, case, view, offer, rejected_by_user=True).status_code == 422
    assert not import_agreement.withdrawn(offer["header_sha256"], "summary", 9)
    manual = _submit(client, case, view, offer, confirmed_by_user=True).raise_for_status().json()
    [row] = _offers(client, case, manual)
    assert row["status"] == "frozen" and not row["agreement"].get("withdrawable")
    assert _submit(client, case, manual, offer, rejected_by_user=True).status_code == 422


def test_restored_replacement_keeps_the_original_summary_for_inspection_only(
        client, make_case, measured, models, database, monkeypatch):
    from test_cross_source_support import cold_reopen
    from test_decisions_import_queue import COMPLETE

    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    old = _submit(client, case, view, d).raise_for_status().json()
    assert complete(client, case, old, ready=True)["stage"] == "done"
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply"
    body = {"manual_review": True, "preview_only": True, "ready_revision": old["ready_evidence"]["revision"]}
    new = client.post(url, json=body).raise_for_status().json()["preview"]
    [offer] = _offers(client, case, new)
    assert (offer["field"], offer["column"]) == ("summary", 9)
    calls = len(models[0])
    path = imports._path(old["import_id"], ".csv")
    copy = path.with_suffix(".new")
    copy.write_bytes(_ledger().replace("货款".encode(), "贷款".encode()))
    copy.replace(path)
    assert imports._path(new["import_id"], ".csv").read_bytes() == _ledger()
    # Observe the conflict through O alone. All N relying on O lose authority.
    assert staged(client, case, old).status_code == 409
    preview(client, case, COMPLETE, "independent.csv")
    assert import_queue.settle(client.app, 10)
    path.write_bytes(_ledger())
    monkeypatch.setattr(import_queue, "_plans", {})
    cold_reopen(database)
    restored = staged(client, case, new).raise_for_status().json()
    assert restored["read_only"] and restored["decisions"] == [offer]
    assert restored["pending"] == 0 and len(models[0]) == calls
    assert _submit(client, case, new, offer, confirmed_by_user=True).status_code == 409
    assert active_sources(case) == [old["import_id"]]
    assert db.q_raw("select currency,count(*) n,sum(amount) total from flows where case_id=? group by currency",
                    [case]) == [{"currency": "USD", "n": 4, "total": Decimal("11.00")}]


def _withdraw_elsewhere(client, case, preview_view):
    [offer] = _offers(client, case, preview_view)
    ready = _submit(client, case, preview_view, offer)
    _submit(client, case, ready.raise_for_status().json(), offer, rejected_by_user=True).raise_for_status()


def test_a_column_withdrawn_in_another_import_leaves_a_frozen_one_by_the_rules(client, make_case, measured):
    case, other = make_case(), make_case("other")
    view = preview(client, case, _ledger())
    [offer] = _offers(client, case, view)
    ready = _submit(client, case, view, offer).raise_for_status().json()
    _withdraw_elsewhere(client, other, preview(client, other, _ledger(texts=("餐费", "车费", "房租", "材料款"))))
    refused = complete(client, case, ready, ready=True)
    assert (refused["stage"], refused["error_code"]) == ("error", "preview_history_changed")
    assert not active_sources(case)
    again = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                        json={"mode": ready["mode"], "mapping": ready["mapping"]}).raise_for_status().json()
    assert again["mapping"] == view["mapping"] and not again["automatic"]
    assert [item["status"] for item in _offers(client, case, again) if item["position"] == offer["position"]] == [
        "superseded"]
    job = complete(client, case, again, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 4 and not job["result"].get("model_mapping")


def test_a_column_withdrawn_in_an_abandoned_review_does_not_close_the_next_one(client, make_case, measured):
    case = make_case()
    view = preview(client, case, _ledger())
    [offer] = _offers(client, case, view)
    ready = _submit(client, case, view, offer).raise_for_status().json()
    assert complete(client, case, ready, ready=True)["stage"] == "done"
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply"
    body = {"manual_review": True, "preview_only": True, "ready_revision": ready["ready_evidence"]["revision"]}
    abandoned = client.post(url, json=body).raise_for_status().json()["preview"]
    [frozen] = [item for item in _offers(client, case, abandoned) if item["status"] == "frozen"]
    _submit(client, case, abandoned, frozen, rejected_by_user=True).raise_for_status()
    review_again = client.post(url, json=body).raise_for_status().json()["preview"]
    assert review_again["mapping"] == view["mapping"]
    assert active_sources(case) == [view["import_id"]]
    job = complete(client, case, review_again, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 4
    assert active_sources(case) == [review_again["import_id"]]


@pytest.mark.parametrize("ended", [1, 2])
def test_questions_queued_before_the_built_in_check_failed_are_still_suggested(
        client, make_case, models, measured, monkeypatch, ended):
    """The check ends one lease (another answer) or two (too slow twice), then the runtime has another revision."""
    runtime, leases = client.app.state.model_runtime, []
    lease, facts = runtime.lease, runtime.facts

    @contextmanager
    def checked(roles):
        leases.append(roles)
        if len(leases) <= ended:
            raise ProviderError("model lease ended")
        with lease(roles) as provider:
            yield provider

    monkeypatch.setattr(runtime, "lease", checked)
    monkeypatch.setattr(runtime, "take_preempted", lambda: len(leases) <= ended, raising=False)
    monkeypatch.setattr(runtime, "facts", lambda: {
        **facts(), **({"answers_differ": ["d1-2b"]} if len(leases) >= ended else {})})
    held = [True]
    monkeypatch.setattr(runtime, "background_blocked", lambda: held[0], raising=False)
    case = make_case()
    views = [preview(client, case, _ledger(texts=texts), f"{n}.csv") for n, texts in enumerate((
        ("货款", "代发工资", "水电费", "交通费"), ("餐费", "车费", "房租", "材料款"), ("定金", "尾款", "运费", "货款")))]
    for thread in list(import_queue._scheduled):
        thread.join(10)
    held[0] = False      # every question was bound before the first lease
    for view in views:
        [offer] = _offers(client, case, view)
        assert (offer["field"], offer["status"], offer["admission"]) == ("summary", "suggested", "confirm_required")
        assert _submit(client, case, view, offer).status_code == 422
        assert _submit(client, case, view, offer, confirmed_by_user=True).status_code == 200
    assert len(leases) == ended + len(views)


def test_a_question_waiting_when_the_models_changed_is_asked_when_the_user_opens_it_again(
        client, make_case, models, measured, monkeypatch):
    runtime, held = client.app.state.model_runtime, [True]
    facts = runtime.facts
    monkeypatch.setattr(runtime, "background_blocked", lambda: held[0], raising=False)
    case = make_case()
    view = preview(client, case, _ledger())
    for thread in list(import_queue._scheduled):
        thread.join(10)
    monkeypatch.setattr(runtime, "facts", lambda: {**facts(), "backend": "synthetic-2"})
    held[0] = False
    assert import_queue.settle(client.app, 10)
    _, revision, items = import_queue._plans[view["import_id"]]
    [(cell, item)] = [(cell, item) for cell, item in items.items() if item.snapshot is not None]

    def outcome():
        return registry.terminal(case, "import", item.position, item.binding_sha256)["outcome"]

    assert outcome() == "stale"
    assert import_queue.ask(client.app, case, view["import_id"], revision, *cell[:3])
    assert import_queue.settle(client.app, 10) and outcome() == "suggested"
