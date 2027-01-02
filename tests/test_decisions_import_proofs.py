"""The program proof of a column the first answers chose (import, 2+1)."""
from types import MappingProxyType

import pytest

from app.services.decisions import import_columns, import_proofs
from app.services.decisions.import_proofs import Proof
from test_decisions_import_queue import models  # noqa: F401

_BINDING = {"import_id": "SYN-import", "revision": "SYN-revision", "member_path": "", "header_row": 1, "readings": {}}


@pytest.mark.parametrize("field,reason", [
    ("direction", "proof_not_available"),
    ("self_account", "proof_not_available"),
    ("self_name", "not_provable_field"),
    ("counter_account", "not_provable_field"),
    ("counter_name", "not_provable_field"),
])
def test_incomplete_region_binding_never_proves_a_column(field, reason):
    proof = import_proofs.prove(1, _BINDING, field, 2)

    assert proof == Proof("none", "confirm_required", reason, {}, "import-proofs-v3")


def test_every_field_the_first_answers_are_asked_about_has_an_answer():
    assert {import_proofs.prove(1, _BINDING, field, 1).reason
            for field in import_columns.FIELDS} == import_proofs.REASONS - {"direction_balance_conflict"}


@pytest.mark.parametrize("case_id,binding,field,column", [
    (1, _BINDING, "amount", 2),
    (1, _BINDING, "direction", 0),
    (1, _BINDING, "direction", True),
    (1, {key: value for key, value in _BINDING.items() if key != "revision"}, "direction", 2),
    ("1", _BINDING, "direction", 2),
    (1, MappingProxyType(_BINDING), "direction", 2),
])
def test_a_call_that_names_no_bound_column_is_refused(case_id, binding, field, column):
    with pytest.raises(ValueError):
        import_proofs.prove(case_id, binding, field, column)


# A plain post-balance column can acquire post-book meaning only through
# the complete chain. The separately labelled pre-balance proves the first
# movement, which would otherwise have no previous row.
_HEADER = "交易时间,交易金额,本账借贷标记,余额,对方账号,本方账号,币种,交易前账面余额"
_ROWS = (
    "2026-01-01 10:01:00,100.00,贷,1100.00,SYN-C,00000123,CNY,1000.00",
    "2026-01-01 10:02:00,20.00,借,1080.00,SYN-D,00000123,CNY,1100.00",
    "2026-01-01 10:03:00,3.00,借,1077.00,SYN-E,00000123,CNY,1080.00",
    "2026-01-01 10:04:00,60.00,贷,1137.00,SYN-F,00000123,CNY,1077.00",
)


def _ledger(rows=_ROWS, header=_HEADER):
    return ("\n".join((header, *rows)) + "\n").encode()


def _proof_binding(view):
    import json
    from app.services import imports
    from test_decisions_evidence_import import _binding

    bound = _binding(view)
    case_id = bound.pop("case_id")
    request = json.loads(imports._session(case_id, bound["import_id"])["request_json"])
    bound["revision"] = bound.pop("preview_revision")
    return {**bound, "readings": request.get(imports.READINGS_KEY) or {}}


@pytest.mark.parametrize("reverse", [False, True])
def test_column_sign_proof_covers_every_physical_row_and_still_requires_confirmation(
        client, make_case, models, reverse):
    from app.services.decisions import import_queue
    from test_import_column_decision import ready, repreview, direction_evidence

    case = make_case()
    view, suggestion = ready(client, case, models[1], _ledger(tuple(reversed(_ROWS)) if reverse else _ROWS))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 3, "missing_direction": 1}
    assert suggestion["proof"] == {
        "kind": "balance_sign_agreement", "version": "import-proofs-v3",
        "counts": {"rows": 4, "segments": 1, "credits": 2, "debits": 2, "linked_rows": 3}}
    assert suggestion["admission"] == "confirm_required" and suggestion["agreement"]["admitted"] is False
    # The already complete rows retain their initial automatic eligibility.
    # Merely proving a candidate never commits the import or fills the gap.
    assert view["automatic"] and view["table_summary"]["accepted"] == 3
    assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0
    receipt = {"receipt_id": suggestion["position"]}
    refused = repreview(client, case, view, column_decisions=[receipt])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"
    bound = _proof_binding(view)
    revised = repreview(client, case, view, column_decisions=[{**receipt, "confirmed_by_user": True}])
    current = revised.raise_for_status().json()
    assert import_queue.settle(client.app, 10)
    assert direction_evidence(current) == [(3, "manual_override")]
    assert current["table_summary"]["accepted"] == 4 and not current["automatic"]
    with pytest.raises(import_proofs.Stale):
        import_proofs.prove(int(case), bound, "direction", 3)


@pytest.mark.parametrize("content", [
    _ledger(header=_HEADER.replace("本账", "对方")),
    _ledger(header=_HEADER.replace("本账借贷", "本账收付")),
    _ledger(header=_HEADER.replace("交易前账面余额", "交易前余额")),
    _ledger(header=_HEADER.replace("余额,", "可用余额,")),
    _ledger(rows=[row + "," + row.split(",")[2] for row in _ROWS], header=_HEADER + ",另一方向"),
    _ledger().replace(b"1000.00", b"1200.00"),
    _ledger().replace(b"1077.00\n", b"1077.01\n"),
    _ledger().replace("60.00,贷".encode(), "60.00,借".encode()),
    _ledger().replace("100.00,贷".encode(), "100.00,借".encode()),
    _ledger().replace(b"10:04:00", b"10:03:00"),
    _ledger().replace(b"10:03:00", b"00:00:00"),
    _ledger().replace(b"10:04:00", b"10:01:30"),
    _ledger().replace(b"00000123", b"00000124", 1),
    _ledger().replace(b"CNY", b"USD", 1),
    _ledger().replace(b"1077.00,", b"1077.01,"),
    _ledger().replace(b"60.00,", b"60.001,"),
    _ledger() + _ledger(),
], ids=["other_side", "different_semantics", "ordinary_pre_balance", "available_balance", "competing",
        "opening", "later_pre_balance", "unsampled_marker", "opening_marker", "tie", "midnight",
        "out_of_order", "two_owners", "currencies", "broken_chain", "precision", "repeated_heading"])
def test_a_competitor_break_or_unsupported_role_never_confirms_the_column(client, make_case, content):
    from test_automatic_table_import import preview

    case = make_case()
    bound = _proof_binding(preview(client, case, content))
    proof = import_proofs.prove(int(case), bound, "direction", 3)
    assert proof.kind == "none" and proof.admission == "confirm_required" and not proof.counts


def test_proof_rechecks_case_readings_scope_and_retained_original_even_after_a_cache_hit(client, make_case):
    from app.services import imports
    from test_automatic_table_import import preview

    case = int(make_case())
    bound = _proof_binding(preview(client, case, _ledger()))
    assert import_proofs.prove(case, bound, "direction", 3).kind == "balance_sign_agreement"
    for key, value in (("source_sha256", "0" * 64), ("readings", {"other": "generation"}), ("revision", "old")):
        with pytest.raises(import_proofs.Stale):
            import_proofs.prove(case, {**bound, key: value}, "direction", 3)
    with pytest.raises(import_proofs.Stale):
        import_proofs.prove(int(make_case("SYN other")), bound, "direction", 3)
    for key, value in (("member_path", "other.csv"), ("header_row", 2), ("region_last_row", 4)):
        assert import_proofs.prove(case, {**bound, key: value}, "direction", 3).kind == "none"
    assert import_proofs.prove(case, bound, "direction", 4).kind == "none"
    path = imports._path(bound["import_id"], ".csv")
    path.write_bytes(_ledger().replace(b"1000.00", b"1200.00"))
    with pytest.raises(import_proofs.Stale):
        import_proofs.prove(case, bound, "direction", 3)


def test_completed_rows_remain_while_a_proved_column_is_reopened_for_confirmation(client, make_case, models):
    from test_folder_evidence import complete
    from test_import_column_apply import active_sources
    from test_import_column_decision import ready

    case = make_case()
    view, suggestion = ready(client, case, models[1], _ledger())
    assert view["automatic"] and suggestion["proof"]["kind"] == "balance_sign_agreement"
    old = view["import_id"]
    result = complete(client, case, view, ready=True)["result"]
    assert result["ok"] == 3 and not result.get("model_mapping")
    base = f"/api/v1/cases/{case}"
    url = f"{base}/imports/{old}/column-decisions/apply"
    payload = {"preview_only": True, "ready_revision": view["ready_evidence"]["revision"]}
    denied = client.post(url, json={**payload, "column_decisions": [{"receipt_id": suggestion["position"]}]})
    assert denied.status_code == 422 and denied.json()["error"]["code"] == "column_decision_unproven"
    reopened = client.post(url, json={**payload, "manual_review": True}).raise_for_status().json()
    assert not reopened["committed"] and not reopened["preview"]["automatic"]
    assert old != reopened["import_id"] and active_sources(case) == [old]
    assert client.get(f"{base}/flows").raise_for_status().json()["total"] == 3


def test_a_late_answer_can_still_be_previewed_but_cannot_claim_a_live_proof(client, make_case, models):
    import threading
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import DIRECTION, by_field, staged
    from test_folder_evidence import complete
    from test_import_column_apply import active_sources

    case = make_case()
    started, release = threading.Event(), threading.Event()
    answer = by_field({DIRECTION: ("C3", 0.9)})

    def late(role, text):
        started.set()
        assert release.wait(60)
        return answer(role, text)

    models[1]["answer"] = late
    try:
        view = preview(client, case, _ledger())
        assert started.wait(60) and view["automatic"]
        job = complete(client, case, view, ready=True)
        assert job["stage"] == "done" and job["result"]["ok"] == 3
    finally:
        release.set()
    assert import_queue.settle(client.app, 60)
    [suggestion] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert suggestion["admission"] == "confirm_required" and suggestion["proof"] == {"kind": "none"}
    old = view["import_id"]
    response = client.post(f"/api/v1/cases/{case}/imports/{old}/column-decisions/apply", json={
        "preview_only": True, "ready_revision": view["ready_evidence"]["revision"],
        "column_decisions": [{"receipt_id": suggestion["position"], "confirmed_by_user": True}]})
    reply = response.raise_for_status().json()
    assert not reply["committed"] and reply["preview"]["table_summary"]["accepted"] == 4
    assert active_sources(case) == [old]

@pytest.mark.parametrize("index", [0, 3])
def test_direction_against_the_original_balance_is_not_a_confirmable_suggestion(client, make_case, models, index):
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import DIRECTION, attempts, by_field, staged

    case = make_case()
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    rows = list(_ROWS)
    rows[index] = rows[index].replace(",贷,", ",借,")
    view = preview(client, case, _ledger(rows))
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["c3"] == ("undecided", "direction_balance_conflict")
    assert not [item for item in staged(client, case, view).raise_for_status().json()["decisions"]
                if item["field"] == "direction"]
    assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


def test_one_contradiction_blocks_a_suggestion_even_when_every_balance_increases(client, make_case, models):
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import DIRECTION, attempts, by_field, staged

    cid = make_case("SYN only credits")
    rows = (
        "2026-01-01 10:01:00,100.00,借,1100.00,SYN-C,00000123,CNY,1000.00",
        "2026-01-01 10:02:00,20.00,贷,1120.00,SYN-D,00000123,CNY,1100.00",
        "2026-01-01 10:03:00,3.00,贷,1123.00,SYN-E,00000123,CNY,1120.00",
        "2026-01-01 10:04:00,60.00,贷,1183.00,SYN-F,00000123,CNY,1123.00",
    )
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    view = preview(client, cid, _ledger(rows))
    assert import_queue.settle(client.app, 10)
    assert attempts(cid)["c3"] == ("undecided", "direction_balance_conflict")
    assert not [item for item in staged(client, cid, view).raise_for_status().json()["decisions"]
                if item["field"] == "direction"]


def test_late_direction_conflict_cannot_replace_the_original_batch(client, make_case, models):
    import threading
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import DIRECTION, by_field, staged
    from test_folder_evidence import complete
    from test_import_column_apply import active_sources

    cid = make_case("SYN late sign conflict")
    begin, release = threading.Event(), threading.Event()
    response = by_field({DIRECTION: ("C3", 0.9)})

    def delayed(role, text):
        begin.set()
        assert release.wait(60)
        return response(role, text)

    models[1]["answer"] = delayed
    try:
        view = preview(client, cid, _ledger().replace("100.00,贷".encode(), "100.00,借".encode()))
        assert begin.wait(60) and view["automatic"]
        job = complete(client, cid, view, ready=True)
        assert job["stage"] == "done" and job["result"]["ok"] == 3
    finally:
        release.set()
    assert import_queue.settle(client.app, 60)
    [suggestion] = staged(client, cid, view).raise_for_status().json()["decisions"]
    old = view["import_id"]
    attempted = client.post(f"/api/v1/cases/{cid}/imports/{old}/column-decisions/apply", json={
        "preview_only": True, "ready_revision": view["ready_evidence"]["revision"],
        "column_decisions": [{"receipt_id": suggestion["position"], "confirmed_by_user": True}]})
    assert attempted.status_code == 422
    assert attempted.json()["error"]["code"] == "column_decision_invalid"
    assert active_sources(cid) == [old]
    assert client.get(f"/api/v1/cases/{cid}/flows").raise_for_status().json()["total"] == 3


def test_a_remembered_direction_cannot_override_new_balance_evidence(client, make_case, models):
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_import_column_decision import ready, repreview, staged

    cid = make_case()
    view, decision = ready(client, cid, models[1], _ledger())
    repreview(client, cid, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": True}]).raise_for_status()
    assert import_queue.settle(client.app, 10)
    later = make_case("SYN changed sign")
    changed = _ledger().replace("100.00,贷".encode(), "100.00,借".encode(), 1)
    current = preview(client, later, changed)
    assert import_queue.settle(client.app, 10)
    assert not staged(client, later, current).json()["decisions"]


@pytest.mark.parametrize("remember", [False, True])
def test_unfamiliar_marker_with_no_opening_column_checks_unsampled_balance_steps(client, make_case, models, remember):
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import DIRECTION, attempts, by_field
    from test_import_column_decision import ready, repreview, staged

    header = _HEADER.rsplit(",", 1)[0].replace("本账借贷标记", "标记")
    rows = [row.rsplit(",", 1)[0] for row in _ROWS]
    if remember:
        previous = make_case("SYN previous")
        view, proposal = ready(client, previous, models[1], _ledger(rows, header))
        repreview(client, previous, view, column_decisions=[
            {"receipt_id": proposal["position"], "confirmed_by_user": True}]).raise_for_status()
        assert import_queue.settle(client.app, 10)
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    cid = make_case("SYN mismatched final marker")
    rows[-1] = rows[-1].replace(",贷,", ",借,")
    view = preview(client, cid, _ledger(rows, header))
    assert import_queue.settle(client.app, 10)
    assert not staged(client, cid, view).raise_for_status().json()["decisions"]
    assert attempts(cid)["c3"] == ("undecided", "direction_balance_conflict")


def test_preexisting_suggestion_cannot_bypass_the_timed_balance_veto(client, make_case, models, monkeypatch):
    from app.services.decisions import import_queue
    from test_import_column_decision import ready, repreview

    case = make_case("SYN historical flag")
    header = _HEADER.rsplit(",", 1)[0].replace("本账借贷标记", "标记")
    rows = [row.rsplit(",", 1)[0] for row in _ROWS]
    rows[-1] = rows[-1].replace(",贷,", ",借,")
    # Stage an otherwise valid receipt as the older version did. Restore
    # all checks before the public confirmation request.
    with monkeypatch.context() as previous:
        previous.setattr(import_queue, "_direction_refusal", lambda *a, **kw: None)
        view, proposal = ready(client, case, models[1], _ledger(rows, header))
    reply = repreview(client, case, view, column_decisions=[
        {"receipt_id": proposal["position"], "confirmed_by_user": True}])
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "column_decision_invalid"
    assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


@pytest.mark.parametrize("conflict_in_short_book", [False, True])
def test_balance_veto_uses_order_evidence_per_account_segment(
        client, make_case, models, conflict_in_short_book):
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import DIRECTION, by_field, staged

    case = make_case("SYN mixed balance segments")
    header = _HEADER.rsplit(",", 1)[0].replace("本账借贷标记", "标记")
    rows = [row.rsplit(",", 1)[0] for row in _ROWS]
    # At this identical timestamp both orders close by the same amount.
    # This short segment can neither refute a marker nor clear another segment.
    rows.extend(["2026-01-01 10:06:00,5.00,贷,80.00,SYN-C,00000456,CNY",
                 "2026-01-01 10:06:00,5.00,借,75.00,SYN-D,00000456,CNY"])
    if conflict_in_short_book:
        rows[-1] = rows[-1].replace(",借,", ",贷,")
    else:
        rows[3] = rows[3].replace(",贷,", ",借,")
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    view = preview(client, case, _ledger(rows, header))
    assert import_queue.settle(client.app, 10)
    offers = staged(client, case, view).raise_for_status().json()["decisions"]
    assert bool(offers) is conflict_in_short_book
    assert all(o["admission"] == "confirm_required" for o in offers)

@pytest.mark.parametrize("reverse", [False, True])
def test_two_distinct_times_can_refute_the_later_flag_without_proving_the_first(
        client, make_case, models, reverse):
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import DIRECTION, attempts, by_field, staged

    case = make_case("SYN short book")
    rows = ["2026-01-01 10:01:00,100.00,借,1100.00,SYN-C,00000123,CNY",
            "2026-01-01 10:02:00,20.00,贷,1080.00,SYN-D,00000123,CNY"]
    if reverse:
        rows.reverse()
    header = _HEADER.rsplit(",", 1)[0].replace("本账借贷标记", "标记")
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    view = preview(client, case, _ledger(rows, header))
    assert import_queue.settle(client.app, 10)
    assert not staged(client, case, view).raise_for_status().json()["decisions"]
    assert attempts(case)["c3"] == ("undecided", "direction_balance_conflict")


@pytest.mark.parametrize("credit,debit,self_transfer", [("2-贷", "1-借", False), ("J", "D", False), ("J", "D", True)])
def test_a_shape_match_must_not_drop_already_readable_postings(client, make_case, models, credit, debit, self_transfer):
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import DIRECTION, attempts, by_field, staged
    from test_registered_heading_versions_109 import _replay

    case = make_case("SYN unreadable coded flags")
    rows = [row.rsplit(",", 1)[0].replace("贷", credit).replace("借", debit) for row in _ROWS]
    if self_transfer:
        rows[-1] = rows[-1].replace("SYN-F", "00000123")
    header = _HEADER.rsplit(",", 1)[0].replace("本账借贷标记", "标记")
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    view = preview(client, case, _ledger(rows, header))
    # Under v28 and later the unexplained D/J pair contradicts all three
    # balance movements. A possible liability must stay open as one book.
    summary = view["table_summary"]
    if credit == "J":
        assert (summary["accepted"], summary["unresolved"]) == (0, 4)
    else:
        assert (summary["accepted"], summary["unresolved"]) == (3, 1)
    assert import_queue.settle(client.app, 10)
    assert not staged(client, case, view).raise_for_status().json()["decisions"]
    assert attempts(case)["c3"] == ("undecided", "answer_shape_mismatch")
    old = _replay([line.split(",") for line in [header, *rows]], 27)
    assert [(r[0], str(r[1]), r[2]) for r in old] == [
        (3, "20.00", "CNY"), (4, "3.00", "CNY"), (5, "60.00", "CNY")]
