"""Synthetic originals through the product queue, preview and import. No model weights."""
import json
from decimal import Decimal

import pytest

from app import db
from app.services import import_column_decision, imports
from app.services.decisions import import_agreement, import_proofs, import_queue, queue
from test_automatic_table_import import preview
from test_decisions_import_queue import models, staged  # noqa: F401
from test_folder_evidence import complete
from test_import_column_apply import active_sources
from test_import_column_decision import repreview


def _ledger(heading="业务附言", texts=("货款", "代发工资", "  水电费  ", "交通费")):
    header = f"交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,交易币种,余额,{heading}\n"
    rows, balance = [], Decimal("100.00")
    for n, text in enumerate(texts, 1):
        balance -= Decimal(f"{n}.25")
        rows.append(f"2026-01-01 10:0{n}:00,SYN-A,SYN-B,合成乙,出,{n}.25,USD,{balance},{text}\n")
    return (header + "".join(rows)).encode()


@pytest.fixture
def measured(monkeypatch, client, models):
    measurement = {"set": "synthetic", "questions": 1, "wrong": 0, "material": "import-column-use-v12",
                   "threshold": "0.75", "proof_version": "summary-column-v3",
                   "runtime_revision": queue.runtime_revision(client.app.state.model_runtime)}
    monkeypatch.setattr(import_agreement, "SUMMARY_MEASUREMENT", measurement)
    models[1]["answer"] = lambda _role, _text: ("summary", 0.75)
    return measurement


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
    assert decision["proof"]["kind"] == "summary_column_agreement"
    assert decision["proof"]["version"] == "summary-column-v3"
    assert decision["gate"]["material_version"] == "import-column-use-v12" and decision["review"] is None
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
        "field": "summary", "column": 9, "basis": "model_agreed", "model_suggested": False,
        "member_path": "table.csv", "header_row": 1, "decided_by": "two_plus_one", "proof_kind": "summary_column_agreement"}]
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


@pytest.mark.parametrize("texts", [
    ("合某金", "乙某金", "丙某金", "丁某金"),
    ("未支付", "支付被拒", "支付处理中", "不予支付"),
    ("第一期货款", "第二期货款", "第三期货款", "第四期货款"),
    ("代发工资", "手续费", "采购款", "支付超时"),
])
def test_names_status_and_coded_orders_are_not_proved_purposes(client, make_case, measured, texts):
    case = make_case()
    view = preview(client, case, _ledger(texts=texts))
    [offer] = _offers(client, case, view)
    assert offer["admission"] == "confirm_required"
    assert not active_sources(case)


def test_unique_summary_can_have_independent_metadata_but_no_other_text_or_field(client, make_case, models, measured):
    seen, _rule = models
    case = make_case()
    for tail, values, expected in (
            ("交易摘要信息,网点编号", ("采购设备尾款,0011", "花卉养护费,0102"), True),
            ("交易摘要信息,电子交易码", ("跨行转单位账,1001", "柜面转个人账,1010"), True),
            ("交易摘要信息,电子交易码", ("跨行转单位账,1001", "柜面转个人账,100"), False),
            ("交易摘要信息,电子交易码", ("跨行转单位账,1001", "柜面转个人账,用途"), False),
            ("交易摘要信息,摘要交易码", ("货款,1001", "工资,1010"), False),
            ("交易摘要信息,电子交易码", ("跨行转单位账,1001", "原交易转单位账,1010"), False),
            ("上一笔交易摘要", ("货款", "水电费"), False),
            ("开户用途", ("货款", "水电费"), False),
            ("业务附言,交易用途说明", ("货款,工资", "餐费,差旅费"), False),
            ("业务附言,附加文字", ("货款,工资", "餐费,差旅费"), False),
            ("业务附言,网点编号", ("货款,工资", "餐费,差旅费"), False),
            ("业务附言,交易唯一编码", ("交通费,100101", "货款,200201"), False),
            ("业务附言,交易流水标识", ("货款,00011", "餐费,00012"), False),
            ("业务附言,备注", ("货款,工资", "餐费,差旅费"), False)):
        view = preview(client, case, _ledger(tail, values))
        offers = _offers(client, case, view)
        assert bool([d for d in offers if d["admission"] == "auto"]) is expected, (tail, offers)
        if expected:
            [decision] = offers
            ready = _submit(client, case, view, decision).raise_for_status().json()
            assert ready["mapping"] == {**view["mapping"], "summary": "交易摘要信息"}
    assert seen and not active_sources(case)


def test_narrowed_choices_cannot_reuse_the_summary_measurement(client, make_case, models, measured, monkeypatch):
    calls = []
    monkeypatch.setattr(import_proofs, "summary", lambda *args: calls.append(True))
    models[1]["answer"] = lambda _role, text: ("summary" if "第9列" in text else "NONE", 0.98)
    case = make_case()
    view = preview(client, case, _ledger("业务附言,办理渠道", ("货款,网银", "交通费,柜面")))
    [offer] = _offers(client, case, view)
    assert not calls and offer["admission"] == "confirm_required" and offer["proof"] == {"kind": "none"}
    assert offer["gate"]["question_version"] == "import-column-roles-v10"
    assert offer["gate"]["threshold_basis"] == "suggestion_only_unmeasured"
    [(position, _, columns, scope, _)] = [
        item for item in import_queue.plan(case, view["import_id"], view)[0] if item[1][2] == "C9"]
    assert position == offer["position"] and scope["fields"] == ("summary",)
    original = import_queue._question(9, columns, ("summary",), 1, scope["sample_rows"])
    assert original.sha256 != offer["material_sha256"]
    assert _submit(client, case, view, offer).status_code == 422


def test_every_original_cell_is_checked_including_the_unsampled_tail(client, make_case, measured):
    case = make_case()
    for bad in ("001234", "001-A", "￥３００.００", "贰佰元整", "借", "转入", "周某", "某某有限责任公司",
                "本方账号", "上笔转账", "开户用途", "冻结手续费", "=SUM(A1:A4)", "＋货款", "退汇货款"):
        assert not import_proofs._purpose(bad), bad
    for last in ("借", "6222000043210000", "上笔转账", "合成乙", "50.00", "=SUM(A1:A4)", "冲正货款"):
        view = preview(client, case, _ledger(texts=("购货款", "工资", "物业费", last)))
        offers = _offers(client, case, view)
        assert all(d["admission"] == "confirm_required" for d in offers), last
        for d in offers:
            assert _submit(client, case, view, d).status_code == 422
    ledger = _ledger()
    for data in (_ledger(texts=("", "", "", "")), ledger + ledger, ledger + b"\n",
                 ledger.rsplit(b",", 1)[0] + b"\n", ledger + ledger.splitlines()[1] + b"\n"):
        view = preview(client, case, data)
        assert all(d["admission"] == "confirm_required" for d in _offers(client, case, view))
    assert not active_sources(case)


def test_summary_needs_the_current_measurement_and_two_confident_first_answers(
        client, make_case, models, measured, monkeypatch):
    revision = measured["runtime_revision"]
    for changes in ({"set": ""}, {"wrong": 1}, {"questions": 0}, {"questions": True}, {"wrong": False},
                    {"threshold": "0.5"}, {"material": "import-columns-v1"}, {"material": "import-column-use-v3"},
                    {"material": "import-column-use-v4"}, {"proof_version": "summary-column-v1"},
                    {"runtime_revision": "rt-" + "1" * 24}):
        monkeypatch.setattr(import_agreement, "SUMMARY_MEASUREMENT", {**measured, **changes})
        assert import_agreement.summary_gate(revision) is None
    monkeypatch.setattr(import_agreement, "SUMMARY_MEASUREMENT", None)
    case = make_case()
    view = preview(client, case, _ledger())
    [offer] = _offers(client, case, view)
    assert offer["admission"] == "confirm_required"
    assert _submit(client, case, view, offer).status_code == 422
    monkeypatch.setattr(import_agreement, "SUMMARY_MEASUREMENT", measured)
    assert _submit(client, case, view, offer).status_code == 422
    measured_view = preview(client, case, _ledger())
    [decision] = _offers(client, case, measured_view)
    assert decision["admission"] == "auto"
    monkeypatch.setattr(import_agreement, "SUMMARY_MEASUREMENT", None)
    assert _offers(client, case, measured_view)[0]["admission"] == "confirm_required"
    assert _submit(client, case, measured_view, decision).status_code == 422
    manual = _submit(client, case, measured_view, decision, confirmed_by_user=True).raise_for_status().json()
    assert [(e["field"], e["basis"]) for e in manual["table_summary"]["mapping_evidence"]
            if e["field"] == "summary"] == [("summary", "manual_override")]
    monkeypatch.setattr(import_agreement, "SUMMARY_MEASUREMENT", measured)
    for second in (("summary", 0.749), ("NEW", 1.0), ("NONE", 1.0)):
        models[1]["answer"] = lambda role, text: second if role else ("summary", 1.0)
        assert not _offers(client, case, preview(client, case, _ledger()))
    assert not active_sources(case)


def test_automatic_admission_requires_one_explicit_boolean_choice_and_preserves_withdrawal(
        client, make_case, measured):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    choice = {"receipt_id": d["position"], "confirmed_by_user": False}
    for payload in ([{"receipt_id": d["position"]}], [choice, choice], [dict(choice, rejected_by_user=1)],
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
                  {"heading_sha256": "0" * 64}, {"header_sha256": "1" * 64}, {"material_sha256": "2" * 64},
                  {"material_counts": {**d["material_counts"], "sampled_rows": [2, 3, 5]}},
                  {"basis": "remembered_confirmation"}, {"review": {"model": "qwen35-4b", "choice": "summary"}},
                  {"first": [d["first"][0]] * 2}, {"first": [d["first"][0], dict(d["first"][1], choice="NEW")]},
                  {"first": [d["first"][0], dict(d["first"][1], confidence_bucket="lt_0_75")]},
                  {"field": "counter_name"}, {"field": "balance"}, {"agreement": {"admitted": False}},
                  {"gate": {**d["gate"], "threshold": "0.74"}}, {"runtime_revision": "rt-" + "5"*24},
                  {"scope": {**d["scope"], "region_last_row": 4}}, {"scope": {**d["scope"], "header_row": True}},
                  {"proof": {**d["proof"], "version": "old"}}, {"proof": {**d["proof"], "facts_sha256": "3"*64}}):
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
            parsed[0].attrs["table_plan"]["mapping_evidence"][0]["column_index"] += 1
        return parsed

    with monkeypatch.context() as patch:
        patch.setattr(imports, "_parse", changed_parse)
        response = _submit(client, case, view, d)
        assert response.status_code == 422 and response.json()["error"]["code"] == "column_decision_not_applied"
    path = imports._path(view["import_id"], ".csv")
    path.write_bytes(_ledger().replace(b"4.25", b"5.25"))
    assert _submit(client, case, view, d).status_code == 409
    assert not active_sources(case)


def test_a_competing_posting_after_the_preview_prevents_the_write(client, make_case, measured):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    second = _submit(client, case, view, d).raise_for_status().json()
    prior = preview(client, case, _ledger("摘要", ("原摘要",)))
    assert complete(client, case, prior, ready=True)["stage"] == "done"
    job = complete(client, case, second, ready=True)
    assert job["stage"] == "error" and job["error_code"] == "preview_history_changed"
    assert active_sources(case) == [prior["import_id"]]
    assert db.q_raw("select summary from flows where case_id=?", [case]) == [{"summary": "原摘要"}]
    another = preview(client, case, _ledger())
    assert all(item["admission"] == "confirm_required" for item in _offers(client, case, another))


def test_an_unapplied_offer_is_only_a_suggestion_after_commit(client, make_case, measured):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    assert d["admission"] == "auto"
    assert complete(client, case, view, ready=True)["stage"] == "done"
    [late] = _offers(client, case, view)
    assert late["admission"] == "confirm_required" and late["proof"] == {"kind": "none"}
    assert _submit(client, case, view, d).status_code == 409
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply"
    reply = client.post(url, json={"column_decisions": [{"receipt_id": d["position"], "confirmed_by_user": False}],
                                   "ready_revision": view["ready_evidence"]["revision"]})
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "column_decision_unproven"
    assert active_sources(case) == [view["import_id"]]
    assert {row["summary"] for row in db.q_raw("select summary from flows where case_id=?", [case])} == {""}
    reviewed = client.post(url, json={"column_decisions": [{"receipt_id": d["position"], "confirmed_by_user": True}],
                                      "preview_only": True, "ready_revision": view["ready_evidence"]["revision"]})
    result = reviewed.raise_for_status().json()
    assert not result["committed"] and not result["preview"]["automatic"]
    assert [(i["field"], i["basis"]) for i in result["preview"]["table_summary"]["mapping_evidence"]
            if i["field"] == "summary"] == [("summary", "manual_override")]
    assert active_sources(case) == [view["import_id"]]


def test_manual_review_of_an_imported_summary_uses_rules_without_replaying_the_old_admission(
        client, make_case, measured):
    case = make_case()
    view = preview(client, case, _ledger())
    [d] = _offers(client, case, view)
    ready = _submit(client, case, view, d).raise_for_status().json()
    assert complete(client, case, ready, ready=True)["stage"] == "done"
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply"
    reviewed = client.post(url, json={"manual_review": True, "preview_only": True,
                                      "ready_revision": ready["ready_evidence"]["revision"]})
    result = reviewed.raise_for_status().json()
    assert not result["committed"] and not result["preview"]["automatic"]
    assert result["preview"]["mapping"] == view["mapping"] and result["import_id"] != view["import_id"]
    assert all(item["admission"] == "confirm_required" for item in _offers(client, case, result["preview"]))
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
        control.setattr(import_agreement, "SUMMARY_MEASUREMENT", None)
        original = preview(client, before, raw)
        assert all(item["admission"] == "confirm_required" for item in _offers(client, before, original))
        control_job = complete(client, before, original, ready=True)
        assert control_job["result"]["ok"] == 2 and not control_job["result"].get("model_mapping")

    view = preview(client, case, raw)
    [d] = _offers(client, case, view)
    assert d["admission"] == "auto" and d["proof"]["version"] == "summary-column-v3"
    assert d["proof"]["counts"] == {"rows": 4, "written": 4, "amount_precision": 2, "accepted": 2}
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
    assert (used["column"], used["field"], used["basis"]) == (9, "summary", "model_agreed")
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


def test_other_pending_causes_and_competing_metadata_do_not_inherit_precision_admission(
        client, make_case, measured):
    case = make_case()
    raw = _partial_ledger()
    for other in (raw.replace(b"1.257", b"invalid"), raw.replace(b"1.257", b""),
                  raw.replace(b"10:01:00", b"99:01:00"),
                  raw.replace("出,1.257".encode(), "不明,1.257".encode()),
                  raw.replace(b"0103", b"01Z3"), raw.replace(b"0103", b""),
                  raw.replace("经办机构号".encode(), "另一用途编号".encode()),
                  raw.replace("跨行转账".encode(), b"").replace("扣划".encode(), b""),
                  raw.replace("水电费".encode(), "转出".encode()),
                  raw.replace("水电费".encode(), "张某".encode())):
        view = preview(client, case, other)
        assert not [d for d in _offers(client, case, view) if d["admission"] == "auto"], other
    assert not active_sources(case)


def test_a_repreview_that_changes_any_pending_evidence_is_atomic(client, make_case, measured, monkeypatch):
    case = make_case()
    view = preview(client, case, _partial_ledger())
    [d] = _offers(client, case, view)
    assert d["admission"] == "auto"
    original_parse = imports._parse

    def changed(*args, **kwargs):
        parsed = original_parse(*args, **kwargs)
        if kwargs.get("model_columns"):
            row = parsed[0].attrs["table_plan"]["records"][2]
            row["details"]["reason"] = "原行金额已核对"
        return parsed

    monkeypatch.setattr(imports, "_parse", changed)
    response = _submit(client, case, view, d)
    assert response.status_code == 422 and response.json()["error"]["code"] == "column_decision_not_applied"
    assert import_column_decision.KEY not in json.loads(imports._session(case, view["import_id"])["request_json"])
    assert not active_sources(case) and not import_column_decision.memory()


@pytest.mark.parametrize("withdraw", [True, False])
def test_expired_summary_qualification_keeps_an_explicit_history_choice(client, make_case, measured, monkeypatch, withdraw):
    case = make_case()
    view = preview(client, case, _ledger())
    [offer] = _offers(client, case, view)
    frozen = _submit(client, case, view, offer).raise_for_status().json()
    monkeypatch.setattr(import_agreement, "SUMMARY_MEASUREMENT", None)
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
