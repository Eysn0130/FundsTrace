"""A pending destination may ask about exactly one role, never about an already proven amount."""
import json

import pytest

from app import analysis_snapshot, db
from app.services import official_review_wire as wire, tracing
from app.services.decisions import evidence_trace, procedures, queue, registry, trace_counterparty
from app.services.desktop_model_trial import Choice
from test_official_review_tools import agent_review, calls, gate
from test_product_card_queue import local  # noqa: F401
from test_proven_destinations import C, graph, trace
from test_trace_counterparty import _book
from test_trace_review import review
from test_trace_route import _reopen


def _attempt(client, cid, anchor):
    assert queue.for_app(client.app).wait_idle(40)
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
    assert queue.for_app(client.app).wait_idle(30)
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


@pytest.mark.parametrize("path", ["complete", "sql_only", "missing_rival", "bad_reason", "wrong_cell"])
def test_sourced_investigation_is_bound_to_the_role_and_cannot_claim_the_allocation(client, make_case, local, path):
    cid, anchor, _ = _book(client, make_case)
    runtime = local()
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "reason": None, "review": {"state": "ready"}}
    runtime.single_choice = lambda tag, *_: Choice("NO" if tag == "d1-2b" else "DEFER", .97)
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
