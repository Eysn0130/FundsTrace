"""The same first packet does not make a new investigation equivalent to a failed old one."""
import pytest

from app import db
from app.services.decisions import evidence_import, import_queue, investigate, registry
from test_automatic_table_import import preview
from test_decisions_review import Answers, NO_DIRECTION, runtime  # noqa: F401


@pytest.mark.parametrize("protocol", [investigate, evidence_import], ids=["investigation", "column-tools"])
def test_unchanged_first_packet_retries_a_new_investigation_and_keeps_history(
        client, make_case, runtime, monkeypatch, protocol):
    provider = Answers({"d1-2b": ("direction", .9), "d3-nano": ("NEW", .6)}, {"choice": "NONE"})
    runtime(provider)
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 20)

    def history():
        return db.q_raw("""select position,binding_sha256,material_sha256 from model_attempts
                           where case_id=? and domain='import' and ends_with(position, ':c3')
                           order by recorded_at""", [case])

    [original] = history()
    assert import_queue.enqueue(client.app, case, view["import_id"], view) == 0
    assert len(provider.prompts) == 2
    monkeypatch.setattr(protocol, "VERSION", protocol.VERSION + "-changed")
    assert import_queue.enqueue(client.app, case, view["import_id"], view) >= 1
    assert import_queue.settle(client.app, 20)
    assert len(provider.prompts) == 4
    first, second = history()
    assert first == original
    assert first["binding_sha256"] != second["binding_sha256"]
    assert first["material_sha256"] == second["material_sha256"]
    for record in (first, second):
        receipt = registry.terminal(case, "import", record["position"], record["binding_sha256"])
        assert receipt["reason"] == "review_abstained" and receipt["outcome"] == "undecided"
    assert import_queue.enqueue(client.app, case, view["import_id"], view) == 0
    assert not db.q_raw("select 1 from flows where case_id=?", [case])


@pytest.mark.parametrize("missing", ["weights", "host"])
@pytest.mark.parametrize("changed", [False, True])
def test_original_cell_can_resume_only_after_review_recovers(client, make_case, runtime, missing, changed):
    provider = Answers({"d1-2b": ("direction", .9), "d3-nano": ("NEW", .9)}, {"choice": "direction"})
    votes = []
    single = provider.single_choice

    def counted(tag, material, question, options):
        votes.append(tag)
        return single(tag, material, question, options)

    provider.single_choice = counted
    runtime(provider, review_state="unavailable")
    engine = client.app.state.model_runtime
    status = engine.status
    if missing == "weights":
        engine.status = lambda: {**status(), "state": "unavailable", "reason": "models_missing"}
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 20)
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    ask = {"revision": view["ready_evidence"]["revision"], "member_path": "table.csv",
           "header_row": 1, "field": "C3"}

    def history():
        return db.q_raw("""select binding_sha256, material_sha256, outcome, reason, counts_json
                           from model_attempts where case_id=? and position like '%:c3' order by recorded_at""", [case])

    [old] = history()
    assert old["reason"] == ("model_not_enabled" if missing == "weights" else "first_disagree")
    assert not provider.prompts
    assert client.post(url, json=ask).raise_for_status().json() == {"queued": False}
    votes.clear()
    engine.status, engine.review_state = status, "ready"
    for _ in range(2):
        assert not client.get(url, params={"revision": ask["revision"]}).raise_for_status().json()["decisions"]
    assert import_queue.settle(client.app, 20) and history() == [old]
    if changed:
        source = db.DATA_DIR / "uploads" / (view["import_id"] + ".csv")
        altered = NO_DIRECTION.replace(b"4.00,D", b"4.00,J")
        assert altered != NO_DIRECTION and len(altered) == len(NO_DIRECTION)
        source.write_bytes(altered)
        conflict = client.post(url, json=ask)
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "source_changed", conflict.text
        assert import_queue.settle(client.app, 20) and history() == [old] and not provider.prompts
        assert not db.q_raw("select 1 from flows where case_id=?", [case])
        # This is a first preview. No registered original or replacement
        # was involved. Restoring its bytes cannot by itself trigger a retry.
        source.write_bytes(NO_DIRECTION)
        assert not client.get(url, params={"revision": ask["revision"]}).raise_for_status().json()["decisions"]
        assert import_queue.settle(client.app, 20) and history() == [old] and not provider.prompts

    assert not votes
    queued = client.post(url, json=ask).raise_for_status().json()["queued"]
    assert import_queue.settle(client.app, 20)
    assert (queued, len(provider.prompts)) == (True, 2)
    before, after = history()
    assert before == old and before["binding_sha256"] != after["binding_sha256"]
    assert after["reason"] == "review_vote_unmeasured" and provider.official_review_receipt
    assert "首判候选" not in provider.prompts[0][0] and "首判候选" in provider.prompts[1][0]
    assert provider.prompts[1][4]["columns"] == [3]
    assert [call["tool"] for call in provider.official_review_receipt["tool_calls"]] == [
        "column_profile", "direction_balance", "submit_verdict"]
    assert client.post(url, json=ask).raise_for_status().json() == {"queued": False}
    engine.review_state = "unavailable"
    assert client.post(url, json=ask).raise_for_status().json() == {"queued": False}
    assert import_queue.settle(client.app, 20) and history() == [old, after]
    assert sorted(votes) == ["d1-2b", "d3-nano"] and len(provider.prompts) == 2
    assert not db.q_raw("select 1 from flows where case_id=?", [case])
