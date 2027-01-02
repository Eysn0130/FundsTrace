"""A pending destination may ask about exactly one role, never about an already proven amount."""
import json

import pytest

from app import analysis_snapshot, db
from app.services import official_review_wire as wire, tracing
from app.services.decisions import evidence_trace, investigate, procedures, queue, registry, trace_counterparty
from app.services.desktop_model_trial import Choice
from test_decisions_review import runtime  # noqa: F401
from test_official_review_tools import agent_review, calls, gate
from test_product_card_queue import local  # noqa: F401
from test_proven_destinations import A, B, C, graph, imported, statement, trace
from test_trace_counterparty import _book, role_question  # noqa: F401
from test_trace_review import review
from test_trace_route import _reopen

pytestmark = pytest.mark.usefixtures("role_question")


def _attempt(client, cid, anchor):
    assert queue.for_app(client.app).wait_idle(120)
    [row] = db.q_raw("select * from model_attempts where case_id=? and domain='trace' and position=?",
                     [cid, registry.trace_position(0, anchor, "target")])
    return row, json.loads(row["counts_json"])


@pytest.mark.parametrize("opening,attempts", [(-100, 1), (900, 0)])
def test_only_the_verified_share_can_ask_for_a_missing_role(client, make_case, local, opening, attempts):
    cid, anchor, _ = _book(client, make_case, opening=opening)
    runtime = local()
    runtime.response = "YES"
    detail = trace(client, cid, anchor, x=1)
    assert detail["decision"]["status"] == "pending" and detail["picked_ids"] == []
    assert queue.for_app(client.app).wait_idle(120)
    assert len(runtime.seen) == 2 * attempts
    if attempts:
        assert runtime.seen[0][1:] == runtime.seen[1][1:]
        _, material, options = runtime.seen[0]
        found = trace_counterparty.prepare(cid, anchor, analysis_snapshot.revision(cid))
        assert material == found.dossier.text and options == evidence_trace.COUNTERPARTY_OPTIONS
        assert json.loads(material)["标出的号码"] == C
        record, counts = _attempt(client, cid, anchor)
        assert (record["outcome"], record["reason"]) == ("undecided", "first_vote_unmeasured")
        assert counts["claim_excluded"] == counts["claim_rivals"] == 1 and counts["claim_facts"] == 3
        assert C not in str(record)
    _reopen()
    step = review(client, cid, anchor, x=1)["review"]["trace_steps"][0]
    assert (step["proof"]["lower"], step["proof"]["upper"]) == ("50.03" if attempts else "40.03", "50.03")
    assert not tracing.route_receipt(cid, 0, anchor) and graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])


@pytest.mark.parametrize("label,tail", [
    ("付款账号：", ""), ("付款账号：", "，金额：20.01元"),
    ("付款账号：", "，金额=20.01元"), ("付款账号=", "，金额=20.01元"), ("付款账号：", "，金额：20元01分"),
], ids=["complete", "separate", "label-colon", "label-equals", "split-units"])
def test_explicit_long_payer_keeps_its_endpoint_and_the_original_role_question(client, make_case, local, label, tail):
    from test_trace_counterparty import E, _GROUPED_A

    cid, anchor, _ = _book(client, make_case)
    written = label + _GROUPED_A + "20" + tail
    peer = statement(E, ("2026-04-30 13:00:00", written, "进", "20.01"))
    source = imported(client, cid, peer, "peer.csv")["result"]
    revision = analysis_snapshot.revision(cid)
    prepared = trace_counterparty.prepare(cid, anchor, revision)
    found = evidence_trace.number_places(cid, A + "20", aliases={A})
    assert found.numbers["as_end"] == 1
    assert [(p[0], p[2]) for p in found.cited] == [(source["source_id"], "付方账号")]
    assert not prepared.reason and source["source_id"] in {s[0] for s in prepared.sources}
    assert trace_counterparty.verify(cid, anchor, revision, prepared.digest, "YES").supported
    runtime = local()
    runtime.response = "YES"
    assert not trace(client, cid, anchor, x=1)["picked_ids"]
    assert queue.for_app(client.app).wait_idle(120)
    assert sorted(tag for tag, _, _ in runtime.seen) == ["d1-2b", "d3-nano"]
    assert all(body == prepared.dossier.text and json.loads(body)["标出的号码"] == C for _, body, _ in runtime.seen)
    [step] = review(client, cid, anchor, x=1)["review"]["trace_steps"]
    assert step["proof"]["lower"] == step["proof"]["upper"] == "50.03"
    assert not tracing.route_receipt(cid, 0, anchor)
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    client.delete(f"/api/v1/cases/{cid}/sources/{source['source_id']}/operation",
                  params={"expected_batch_id": source["batch_id"]}).raise_for_status()
    assert not evidence_trace.number_places(cid, A + "20", aliases={A}).cited
    revision = analysis_snapshot.revision(cid)
    restored = trace_counterparty.prepare(cid, anchor, revision)
    assert trace_counterparty.verify(cid, anchor, revision, restored.digest, "YES").supported


def test_ambiguous_payer_cannot_be_excluded_by_a_yes_vote(client, make_case, local):
    from test_trace_counterparty import E, _GROUPED_A

    cid, anchor, _ = _book(client, make_case)
    peer = statement(E, ("2026-04-30 13:00:00", _GROUPED_A + "20（元）01分", "进", "20.01"))
    imported(client, cid, peer, "peer.csv")
    runtime = local()
    runtime.response = "YES"
    assert not trace(client, cid, anchor, x=1)["picked_ids"]
    assert queue.for_app(client.app).wait_idle(120)
    assert not runtime.seen
    assert not tracing.route_receipt(cid, 0, anchor)
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])


@pytest.mark.parametrize("path", ["complete", "sql_only", "missing_rival", "bad_reason", "wrong_cell"])
def test_sourced_investigation_is_bound_to_the_role_and_cannot_claim_the_allocation(client, make_case, local, path):
    cid, anchor, _ = _book(client, make_case)
    runtime = _reviewer(local)
    prompts = []

    def review_step(prompt, *a, **kwargs):
        prompts.append(prompt)
        if "tools" not in kwargs:
            return {"choice": "DEFER"}
        read = [calls("case_db_schema", {}, "one"),
                calls("case_db_query", {"sql": "select count(*) from ledger_rows"}, "two")]
        if path != "sql_only":
            read += [calls("original_role_cells", {}, "three"), calls("same_amount_rivals", {"window": "10days"}, "four")]
        excluded = {"rival": "own:self", "why": "currency_differs" if path == "bad_reason" else "account_differs",
                    "refs": ["C4" if path == "wrong_cell" else "C2", "C10"]}
        proposal = {"answer": "YES", "basis": ["C10"], "confidence": .98,
                    "excluded": [] if path == "missing_rival" else [excluded]}
        return agent_review(runtime, [*read, calls(wire.SUBMIT, proposal, "done")], prompt, *a, **kwargs)

    runtime.review_counterparty = review_step
    assert not trace(client, cid, anchor, x=1)["picked_ids"]
    record, counts = _attempt(client, cid, anchor)
    assert len(prompts) == 2 and C in prompts[0] and C in prompts[1]
    skill = procedures.block("trace-counterparty")
    assert "首判候选" not in prompts[0] and skill not in prompts[0]
    assert skill in prompts[1] and "first_disagree" in prompts[1] and "独立盲判" in prompts[1]
    assert record["outcome"] == "undecided" and not record["gate_passed"]
    assert record["reason"] == ("review_vote_unmeasured" if path == "complete" else "review_evidence_missing")
    assert counts["review_terminal_matched"] == 1 and counts["review_sql_queries"] == counts["review_schema_reads"] == 1
    assert counts["review_cited"] == int(path == "complete") and counts["claim_facts"] == 3
    assert counts["review_tools_executed"] == counts["review_tools_forwarded"] == (2 if path == "sql_only" else 4)
    assert counts["review_tool_calls"] == counts["review_tools_executed"] + 1
    assert counts["verdict_rivals_missed"] == int(path == "missing_rival")
    if path != "sql_only":
        assert "转账给 " + C in runtime.turns[3]["messages"][-1]["content"]
    assert C not in str(record)
    assert not tracing.route_receipt(cid, 0, anchor) and graph(client, cid)["tracked_ids"] == [int(anchor)]


def test_a_role_answer_handed_in_after_the_role_read_failed_is_unfinished_not_settled(client, make_case, local, monkeypatch):
    # The read of the role cells cannot be delivered; the model is told so and hands in YES all the same. The answer
    # cannot be adopted without the cells. It must not be settled either, as if the originals had been read and
    # could not tell: it is unfinished, asked again within the limit.
    cid, anchor, _ = _book(client, make_case)
    runtime = _reviewer(local)

    def review_step(prompt, *a, **kwargs):
        if "tools" not in kwargs:
            return {"choice": "DEFER"}
        monkeypatch.setattr(evidence_trace, "LIST", 1)  # No list of cells fits: the read fails with its fixed code.
        return agent_review(runtime, _role_replies(), prompt, *a, **kwargs)

    runtime.review_counterparty = review_step
    assert not trace(client, cid, anchor, x=1)["picked_ids"]
    record, counts = _attempt(client, cid, anchor)
    assert (record["outcome"], record["reason"], record["gate_passed"]) == ("failed", "investigation_tool_failed", False)
    assert counts["review_stage_locating_tool_unread"] == 1 and counts["review_tool_unavailable"] == 1
    assert counts["review_failed_tool_original_role_cells"] == counts["review_tool_failure_input_over_budget"] == 1
    assert counts["review_tools_executed"] == 0 and counts["review_cited"] == 0
    assert "original_role_cells 这一次没有查成" in runtime.turns[1]["messages"][-1]["content"]
    assert not tracing.route_receipt(cid, 0, anchor) and graph(client, cid)["tracked_ids"] == [int(anchor)]


@pytest.mark.parametrize("cut", [True, False])
def test_a_role_answer_handed_in_after_its_reasoning_was_cut_off_is_not_adopted(client, make_case, local, monkeypatch, cut):
    # The hand-in comes on a turn that still offers tools. Its reasoning used the whole allowance: the model server
    # cut it there, so the answer rests on half a thought and is not taken, whatever it says.
    from app.services.decisions import investigate, review

    monkeypatch.setattr(review, "TOOL_TURN_REASONING", 128)
    cid, anchor, _ = _book(client, make_case)
    runtime = _reviewer(local)
    # The stand-in model server counts half a token a character.
    short, long = (gate._stream(gate._chunk({"reasoning_content": "合" * size})) for size in (40, 400))
    read, handed = _role_replies()

    def review_step(prompt, *a, **kwargs):
        if "tools" not in kwargs:
            return {"choice": "DEFER"}
        return agent_review(runtime, [short + read, (long if cut else short) + handed], prompt, *a, **kwargs)

    runtime.review_counterparty = review_step
    assert not trace(client, cid, anchor, x=1)["picked_ids"]
    record, counts = _attempt(client, cid, anchor)
    assert record["outcome"] == "undecided" and not record["gate_passed"]
    assert record["reason"] == (investigate.REASONING_SPENT if cut else "review_vote_unmeasured")
    assert counts["review_reasoning_turns"] == 2 and counts["review_reasoning_spent"] == int(cut)
    assert counts["review_terminal_matched"] == 1 and counts["review_tools_executed"] == 1
    assert not tracing.route_receipt(cid, 0, anchor) and graph(client, cid)["tracked_ids"] == [int(anchor)]


@pytest.mark.parametrize("answer", ["YES", "DEFER"])
def test_a_failed_role_read_outweighs_cut_off_reasoning_on_the_hand_in(client, make_case, local, monkeypatch, answer):
    # The read of the role cells fails and the hand-in turn's reasoning is cut off as well. The answer, whatever
    # it says, is unfinished and asked again within the limit: it is never filed as settled for cut-off reasoning.
    from app.services.decisions import review

    monkeypatch.setattr(review, "TOOL_TURN_REASONING", 128)
    cid, anchor, _ = _book(client, make_case)
    runtime = _reviewer(local)
    long = gate._stream(gate._chunk({"reasoning_content": "合" * 400}))
    read, _ = _role_replies()
    proposal = ({"answer": "YES", "basis": ["C10"], "confidence": .98,
                 "excluded": [{"rival": "own:self", "why": "account_differs", "refs": ["C2", "C10"]}]}
                if answer == "YES" else {"answer": "DEFER", "basis": ["C10"], "confidence": .5, "excluded": []})

    def review_step(prompt, *a, **kwargs):
        if "tools" not in kwargs:
            return {"choice": "DEFER"}
        monkeypatch.setattr(evidence_trace, "LIST", 1)  # No list of cells fits: the read fails with its fixed code.
        return agent_review(runtime, [read, long + calls(wire.SUBMIT, proposal, "done")], prompt, *a, **kwargs)

    runtime.review_counterparty = review_step
    assert not trace(client, cid, anchor, x=1)["picked_ids"]
    record, counts = _attempt(client, cid, anchor)
    assert (record["outcome"], record["reason"], record["gate_passed"]) == ("failed", "investigation_tool_failed", False)
    assert counts["review_stage_locating_tool_unread"] == 1
    if answer == "YES":
        # The counts of the review's own receipt. ("Cannot tell" takes its counts from the gate's provider, which
        # this stand-in runtime does not keep.)
        assert counts["review_tool_unavailable"] == 1 and counts["review_reasoning_spent"] == 1
    assert not tracing.route_receipt(cid, 0, anchor) and graph(client, cid)["tracked_ids"] == [int(anchor)]


def _reviewer(local):
    runtime = local()
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "reason": None, "review": {"state": "ready"}}
    runtime.single_choice = lambda tag, *_: Choice("NO" if tag == "d1-2b" else "DEFER", .97)
    return runtime


def _role_replies():
    proposal = {"answer": "YES", "basis": ["C10"], "confidence": .98,
                "excluded": [{"rival": "own:self", "why": "account_differs", "refs": ["C2", "C10"]}]}
    return [calls("original_role_cells", {}, "read"), calls(wire.SUBMIT, proposal, "done")]


@pytest.mark.parametrize("moment", ["lease", "read", "mirror", "submission", "unchanged"])
def test_retained_role_source_required_until_last_receipt(client, make_case, runtime, moment):
    from contextlib import contextmanager
    from test_decisions_import_queue import first_endpoints
    from test_official_review_transport import _model

    cid, anchor, result = _book(client, make_case)
    if moment == "mirror":
        raw = statement(C, ("2026-04-30 13:00:00", A, "进", "20.01"))
        result = imported(client, cid, raw, "mirror.csv")["result"]
    source = db.DATA_DIR / "uploads" / (result["source_id"] + ".csv")
    original = source.read_bytes()
    changed = original.replace(A.encode(), B.encode()) if moment == "mirror" else original.replace(b"30.02", b"30.01")
    assert original != changed and len(original) == len(changed)
    first, changed_at = [], []

    def choose(tag, *_):
        first.append(tag)
        return Choice("NO" if tag == "d1-2b" else "DEFER", .97)

    def change(at):
        if moment == at:
            changed_at.append((len(first), len(seen), len(seen.tokenized)))
            source.write_bytes(changed)

    @contextmanager
    def lease(roles):
        change("lease")
        yield provider

    def run(session):
        read = session.call_tool

        def observe(call):
            response = read(call)
            if call[1].endswith("original_role_cells"):
                assert response[0] == 200 and C in response[1]
                change("mirror" if moment == "mirror" else "read")
            return response

        session.call_tool = observe
        answer = session.review(prompt=provider.host.prompt)
        if len(seen) == 3:
            change("submission")
        return answer

    replies = [gate.says({"choice": "DEFER"}), *_role_replies()]
    with first_endpoints(choose) as endpoints, _model(replies, endpoints) as (provider, seen):
        provider.host.script = run
        runtime(provider)
        client.app.state.model_runtime.lease = lease
        assert not trace(client, cid, anchor, x=1)["picked_ids"]
        row, counts = _attempt(client, cid, anchor)
        if moment == "unchanged":
            assert row["reason"] == "review_vote_unmeasured" and counts["review_terminal_matched"] == 1
            assert len(first) == 2 and len(seen) == 3 and provider.official_review_receipt
        else:
            assert changed_at == [(len(first), len(seen), len(seen.tokenized))]
            assert row["outcome"] == "stale" and not counts.get("review_terminal_matched")
            assert not provider.official_review_receipt
        assert not tracing.route_receipt(cid, 0, anchor) and graph(client, cid)["tracked_ids"] == [int(anchor)]


def test_missing_role_procedure_retries_only_on_reopen_after_recovery(client, make_case, local, tmp_path, monkeypatch):
    cid, anchor, _ = _book(client, make_case)
    runtime = _reviewer(local)
    prompts = []

    def respond(prompt, *args, **kwargs):
        prompts.append(bool(kwargs.get("tools")))
        if not prompts[-1]:
            return {"choice": "DEFER"}
        return agent_review(runtime, _role_replies(), prompt, *args, **kwargs)

    runtime.review_counterparty = respond
    with monkeypatch.context() as missing:
        missing.setattr(procedures, "path", lambda _name: tmp_path / "absent")
        assert not trace(client, cid, anchor, x=1)["picked_ids"]
        row, counts = _attempt(client, cid, anchor)
        assert row["reason"] == "investigation_tool_failed" and counts["review_stage_procedure_mismatch"] == 1
        assert row["outcome"] == "failed"
        # Simulate the earlier receipt without changing its stage, ticket or attempts.
        db.x("update model_attempts set outcome='undecided' where case_id=? and domain='trace'", [cid])
        card = review(client, cid, anchor)["review"]
        assert queue.for_app(client.app).wait_idle(120)
    response = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 1, "review": True},
                          headers={"X-FundsTrace-Review": card["token"]}).raise_for_status().json()
    assert queue.for_app(client.app).wait_idle(120) and prompts == [False]
    assert _attempt(client, cid, anchor)[0]["outcome"] == "undecided"
    review(client, cid, anchor)
    after, counts = _attempt(client, cid, anchor)
    assert prompts == [False, False, True]
    assert response["review"]["model_check"]["retryable"]
    assert after["binding_sha256"] == row["binding_sha256"]
    assert after["reason"] == "review_vote_unmeasured" and counts["review_terminal_matched"] == 1
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert queue.for_app(client.app).wait_idle(120) and prompts == [False, False, True]
    assert step["proof"]["lower"] == step["proof"]["upper"] == "50.03"


@pytest.mark.parametrize("name", ["same_amount_rivals", "number_places", "original_role_cells"])
def test_only_delivered_role_cells_allow_one_clean_hand_in(client, make_case, local, monkeypatch, name):
    from contextlib import contextmanager

    cid, anchor, _ = _book(client, make_case)
    runtime = _reviewer(local)
    investigation = []
    model = gate._model

    @contextmanager
    def capture(replies, *args, **kw):
        with model(replies, *args, **kw) as (port, calls_seen):
            try:
                yield port, calls_seen
            finally:
                investigation.extend(calls_seen)

    monkeypatch.setattr(gate, "_model", capture)
    proposal = {"answer": "YES", "basis": ["C10"], "confidence": .98,
                "excluded": [{"rival": "own:self", "why": "account_differs", "refs": ["C2", "C10"]}]}

    def review_step(prompt, *args, **kwargs):
        if "tools" not in kwargs:
            return {"choice": "DEFER"}
        params = {"window": "10days"} if name == "same_amount_rivals" else {}
        turn = {"index": 0, "id": "second", "type": "function",
                "function": {"name": "mcp__fundstrace__submit_verdict", "arguments": json.dumps(proposal)}}
        mixed = gate._stream(gate._chunk({"role": "assistant", "content": "SYN early text"}),
                             gate._chunk({"tool_calls": [turn]}), gate._chunk({}, "tool_calls"), gate._USAGE, "[DONE]")
        # Without an original the early hand-in comes back once, so there is one more turn.
        again = [] if name == "original_role_cells" else [gate.says(proposal)]
        return agent_review(runtime, [calls(name, params, "first"), mixed, gate.says(proposal), *again], prompt, *args, **kwargs)

    runtime.review_counterparty = review_step
    assert trace(client, cid, anchor, x=1)["picked_ids"] == []
    record, counts = _attempt(client, cid, anchor)
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    original = name == "original_role_cells"
    assert len(investigation) == (3 if original else 4)
    if original:
        assert record["outcome"] == "undecided"
        assert counts["review_terminal_matched"] == counts["review_cited"] == 1
        assert investigation[1]["messages"] == investigation[2]["messages"]
        assert "tools" not in investigation[2] and "json_schema" in investigation[2]
    else:
        assert investigation[2]["messages"][-1]["content"] == investigate.HANDED_BACK["read_first"]
        assert (record["outcome"], record["reason"]) == ("failed", "investigation_unserved")
        assert not counts.get("review_terminal_matched") and not counts.get("review_cited")
