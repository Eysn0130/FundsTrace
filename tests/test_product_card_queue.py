"""Product card → background queue → original-bound fact. No external models."""
from contextlib import contextmanager
import json
import threading

import pytest

from app import db
from app.services.decisions import card_queue, queue
from app.services.desktop_model_trial import Choice
from test_trial_pair_decision import create_scope, note
from test_trace_review import review
from test_proven_destinations import A, B, C, D, imported, rows_by, statement, trace
from test_destination_verification import record
from test_official_review_tools import agent_review, calls as tool_call, gate as gateway


class Local:
    def __init__(self):
        self.seen = []
        self.release = threading.Event()
        self.release.set()
        self.response = "account4"

    def facts(self):
        return {"backend": "synthetic"}

    def status(self):
        return {"state": "ready", "reason": None, "review": {"state": "unavailable"}}

    @contextmanager
    def lease(self, roles):
        yield self

    def single_choice(self, tag, material, question, options):
        self.seen.append((tag, material, options))
        assert self.release.wait(15)
        return Choice(self.response, .98)


@pytest.fixture
def local(client, monkeypatch):
    from app.services import trace_review, trial_pair_decision

    for policy in (trace_review.VERIFIER, trial_pair_decision.POLICY):
        monkeypatch.setitem(card_queue._CALIBRATION, policy, (.75, .90))
    runtime = Local()

    def activate():
        monkeypatch.setattr(client.app.state, "model_runtime", runtime, raising=False)
        return runtime

    yield activate
    runtime.release.set()
    service = getattr(client.app.state, "decision_queue", None)
    if service:
        assert service.wait_idle(15)
        service.close()
        del client.app.state.decision_queue


def _trace(client, make_case):
    cid = make_case("SYN disputed transfer")
    imported(client, cid, statement(A, ("2026-05-07 09:00:00", B, "进", "100.00"),
                                    ("2026-05-07 10:00:00", C, "出", "100.00"),
                                    ("2026-05-07 11:00:00", D, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor, target = ids[(B, A, "100.00")], ids[(A, D, "100.00")]
    assert trace(client, cid, anchor)["picked_ids"] == []
    return cid, anchor, target


def _settled(client, cid, domain):
    assert queue.for_app(client.app).wait_idle(20)
    records = db.q_raw("select outcome,reason,counts_json from model_attempts where case_id=? and domain=?", [cid,domain])
    assert len(records) == 1
    return records[0]


def test_trace_choice_verifies_only_the_original_field(client, make_case, local):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.release.clear()
    value, token, revision = record(client, cid, anchor, target)
    assert value["model_check"]["state"] == "pending"
    status = client.get(f"/api/v1/cases/{cid}/decisions/status").json()
    assert status["pending"] == [{"domain":"trace","position":value["model_check"]["position"]}]
    runtime.release.set()
    assert _settled(client, cid, "trace")["outcome"] == "adopted"
    refreshed = client.get(f"/api/context/{anchor}/record/{target}", params={"case_id":cid},
                           headers={"X-FundsTrace-Review": token}).json()
    receipt = refreshed["verification"]
    assert receipt["citation"]["column"] == 4 and receipt["evidence_status"] == "supported"
    assert receipt["analysis_revision"] == revision and receipt["business_status"] == "verified"
    assert [x[0] for x in runtime.seen] == ["d1-2b", "d3-nano"]
    assert all(D in x[1] for x in runtime.seen)
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])
    assert trace(client, cid, anchor)["picked_ids"] == []


def test_wrong_column_even_when_unanimous_stays_pending(client, make_case, local):
    cid, anchor, target = _trace(client, make_case)
    local().response = "account2"
    record(client, cid, anchor, target)
    assert _settled(client, cid, "trace")["outcome"] == "undecided"
    assert not db.q_raw("select 1 from trace_verifications where case_id=? and flow_id=?", [cid,target])


def test_closed_card_cannot_write_a_late_answer(client, make_case, local):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.release.clear()
    _, token, _ = record(client, cid, anchor, target)
    client.delete("/api/context/review",params={"case_id":cid},headers={"X-FundsTrace-Review":token})
    runtime.release.set()
    assert _settled(client, cid, "trace")["outcome"] == "stale"
    assert not db.q_raw("select 1 from trace_verifications where case_id=? and flow_id=?", [cid,target])


def test_explicit_settlement_precedes_models(client, make_case, monkeypatch, local):
    cid, body, _, _, _ = create_scope(client, make_case, monkeypatch, note())
    runtime = local()
    runtime.response = "DEFER"
    opened = review(client, cid, body.anchor_id, x=30)
    assert opened["review"]["pair"]["status"] == "confirmed"
    assert "model_check" not in opened["review"]
    assert not runtime.seen
    assert not db.q_raw("select 1 from model_attempts where case_id=? and domain='pair'", [cid])


@pytest.mark.parametrize("valid", [True, False])
def test_pair_citation_requires_independent_scope(client, make_case, monkeypatch, local, valid):
    cid, body, offer, _, _ = create_scope(client, make_case, monkeypatch, note())
    from app.services import trial_pair_decision
    claim = trial_pair_decision.explicit_claim(cid, body, offer["scope_sha256"])
    assert claim
    # Exercise only the proposal path, keeping the actual verifier in place.
    monkeypatch.setattr(trial_pair_decision, "explicit_claim", lambda *_: None)
    runtime = local()
    runtime.response = claim[0] + (claim[1] if valid else "W1")
    opened = review(client, cid, body.anchor_id, x=30)
    assert opened["review"]["model_check"]["domain"] == "pair"
    row = _settled(client, cid, "pair")
    assert row["outcome"] == ("adopted" if valid else "undecided")
    assert len(runtime.seen)==2 and all("SYN-A1" in x[1] for x in runtime.seen)
    assert all("原行" in entry[1] and "列号、表头、原值" in entry[1] for entry in runtime.seen)
    current = client.get(f"/api/context/{body.anchor_id}", params={"case_id":cid,"review":True,"x":30},
                         headers={"X-FundsTrace-Review":opened["review"]["token"]}).json()
    receipt = current["review"].get("pair_check_receipt")
    assert bool(receipt) is valid
    if valid:
        assert receipt["prior_revision"] == opened["analysis_revision"]
        assert receipt["analysis_revision"] == current["analysis_revision"]
        assert receipt["position"] == opened["review"]["model_check"]["position"]
        assert receipt["anchor_id"] == str(body.anchor_id)
        assert len(receipt["member_ids"]) == 2 and receipt["anchor_id"] in receipt["member_ids"]
        assert "pair_check_receipt" not in review(client, cid, body.anchor_id, x=30)["review"]
    assert (current["analysis_revision"] != opened["analysis_revision"]) is valid
    assert (current["review"]["pair"]["status"] == "confirmed") is valid


@pytest.mark.parametrize("blind", ["account4", "DEFER"])
def test_disagreement_uses_blind_vote_then_only_missing_proof(client, make_case, local, blind):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "reason": None, "review": {"state": "ready"}}
    runtime.single_choice = lambda tag, *_: Choice("account4" if tag == "d1-2b" else "account2", .98)
    calls = []

    def answer(text, *args, **kwargs):
        calls.append(text)
        if len(calls) == 1:
            assert "首判候选" not in text
            return {"choice": blind}
        replies = [tool_call("window_outflows", {"window": "day"}),
                   tool_call("balance_recount", {"window": "day"}, "call_2"), gateway.says({"confidence": .96, "answer": "account4"})]
        return agent_review(runtime, replies, text, *args, **kwargs)

    runtime.review_counterparty = answer
    record(client, cid, anchor, target)
    assert _settled(client, cid, "trace")["outcome"] == "adopted"
    if blind == "account4":
        assert len(calls) == 1
    else:
        assert len(calls) == 2 and "首判候选" in calls[-1]
        assert len(runtime.turns) == 3
        proof = runtime.official_review_receipt
        assert [call["tool"] for call in proof["tool_calls"]] == ["window_outflows", "balance_recount"]
        assert json.loads(_settled(client, cid, "trace")["counts_json"])["review_tool_calls"] == 2
        for turn in runtime.turns[1:]:
            assert turn["messages"][-1]["role"] == "tool" and turn["messages"][-1]["content"]
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


def test_revocation_before_split_prevents_all_further_calls(client, make_case, local):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.release.clear()
    started = threading.Event()
    calls = []

    def choose(tag, *_):
        calls.append(tag)
        started.set()
        assert runtime.release.wait(10)
        return Choice("account4" if tag == "d1-2b" else "account2", .98)

    runtime.single_choice = choose
    runtime.review_counterparty = lambda *_args, **_kwargs: calls.append("review")
    _, token, _ = record(client, cid, anchor, target)
    assert started.wait(5)
    client.delete("/api/context/review", params={"case_id":cid}, headers={"X-FundsTrace-Review":token})
    runtime.release.set()
    assert _settled(client, cid, "trace")["outcome"] == "stale"
    assert calls == ["d1-2b"]


@pytest.mark.parametrize("final,adopted", [("account4", True), ("card4", False), ("DEFER", False)])
def test_final_review_may_find_another_column_only_if_proved(client, make_case, local, final, adopted):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "reason": None, "review": {"state": "ready"}}
    runtime.single_choice = lambda tag, *_: Choice("account2" if tag == "d1-2b" else "card2", .99)
    calls = []

    def judge(text, *_, **kwargs):
        calls.append(text)
        if len(calls) == 1:
            return {"choice": "account4"}
        return agent_review(runtime, [gateway.says({"confidence": .96, "answer": final})], text, *_, **kwargs)

    runtime.review_counterparty = judge
    _, token, _ = record(client, cid, anchor, target)
    outcome = _settled(client, cid, "trace")
    assert outcome["outcome"] == ("adopted" if adopted else "undecided")
    assert len(calls) == 2 and "首判候选" not in calls[0] and "首判候选" in calls[1]
    refreshed = client.get(f"/api/context/{anchor}/record/{target}", params={"case_id": cid},
                           headers={"X-FundsTrace-Review": token}).json()
    receipt = refreshed.get("verification")
    if adopted:
        assert receipt["citation"]["column"] == 4 and receipt["business_status"] == "verified"
    else:
        assert not receipt
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


@pytest.mark.parametrize("failure,reason,timed_out", [
    ("first", "model_timeout", True),
    ("blind", "review_interrupted", False),
    ("investigation_deadline", "investigation_timeout", True),
    ("investigation_interrupted", "investigation_interrupted", False),
])
def test_card_failure_readback_is_passive_and_reopening_can_verify(client, make_case, local, failure, reason, timed_out):
    from app.services.desktop_model_trial import ProviderError
    from app.services.official_review_host import ReviewEnded

    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "reason": None, "review": {"state": "ready"}}
    first = runtime.single_choice
    calls = []

    def choose(tag, *_):
        calls.append(tag)
        if failure == "first":
            raise ProviderError("model deadline reached")
        return Choice("account4" if tag == "d1-2b" else "account2", .98)

    def judge(*_, **kwargs):
        calls.append("review")
        if failure == "blind" or failure == "investigation_interrupted" and calls.count("review") > 1:
            runtime.last_review_stage = "review_interrupted"
            raise ReviewEnded("review_interrupted")
        return {"choice": "DEFER"}

    runtime.single_choice = choose
    runtime.review_counterparty = judge
    if failure == "investigation_deadline":
        runtime.deadline = 0
    opened, token, _ = record(client, cid, anchor, target)
    settled = _settled(client, cid, "trace")
    assert (settled["outcome"], settled["reason"]) == ("failed", reason)
    assert calls.count("review") == {"first": 0, "blind": 1, "investigation_deadline": 1, "investigation_interrupted": 2}[failure]
    status = client.get(f"/api/v1/cases/{cid}/decisions/status").raise_for_status().json()
    [ended] = [row for row in status["ended"] if row["position"] == opened["model_check"]["position"]]
    assert ended["reason_class"] == "unfinished"
    runtime.single_choice = first
    if hasattr(runtime, "deadline"):
        del runtime.deadline
    for _ in range(2):
        check = client.get(f"/api/context/{anchor}/record/{target}", params={"case_id": cid, "check_only": True},
                           headers={"X-FundsTrace-Review": token}).raise_for_status().json()["model_check"]
        assert check["state"] == "unavailable" and check["retryable"] is True
        assert check.get("timed_out", False) is timed_out
    assert queue.for_app(client.app).wait_idle(10) and not runtime.seen
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    again, new_token, _ = record(client, cid, anchor, target)
    assert again["model_check"]["state"] == "pending"
    assert _settled(client, cid, "trace")["outcome"] == "adopted"
    assert [request[0] for request in runtime.seen] == ["d1-2b", "d3-nano"]
    read = client.get(f"/api/context/{anchor}/record/{target}", params={"case_id": cid, "check_only": True},
                      headers={"X-FundsTrace-Review": new_token}).raise_for_status().json()
    assert read["verification"]["business_status"] == "verified"
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


def test_pair_timeout_retry_never_runs_from_an_old_card_readback(client, make_case, local, monkeypatch):
    from app.services import trial_pair_decision

    cid, body, offer, _, _ = create_scope(client, make_case, monkeypatch, note())
    plan, witness = trial_pair_decision.explicit_claim(cid, body, offer["scope_sha256"])
    runtime = local()
    choose = runtime.single_choice

    def timeout(*_):
        raise TimeoutError

    runtime.single_choice = timeout
    with monkeypatch.context() as patch:
        patch.setattr(trial_pair_decision, "explicit_claim", lambda *_: None)
        opened = review(client, cid, body.anchor_id, x=30)
    assert _settled(client, cid, "pair")["outcome"] == "failed"
    runtime.single_choice = choose
    runtime.response = plan + witness
    # The ordinary rule could now prove the pair. Neither that rule nor the
    # model may run while polling or after the original ticket is revoked.
    url = f"/api/context/{body.anchor_id}"
    params = {"case_id": cid, "review": True, "x": 30}
    headers = {"X-FundsTrace-Review": opened["review"]["token"]}
    refreshed = client.get(url, params=params, headers=headers).raise_for_status().json()
    assert refreshed["analysis_revision"] == opened["analysis_revision"]
    assert refreshed["review"]["model_check"]["timed_out"] is True
    client.delete("/api/context/review", params={"case_id": cid}, headers=headers).raise_for_status()
    assert client.get(url, params=params, headers=headers).status_code == 409
    assert queue.for_app(client.app).wait_idle(10) and not runtime.seen
    monkeypatch.setattr(trial_pair_decision, "explicit_claim", lambda *_: None)
    current = review(client, cid, body.anchor_id, x=30)
    assert current["review"]["model_check"]["state"] == "pending"
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert len(runtime.seen) == 2
    confirmed = client.get(url, params=params, headers={"X-FundsTrace-Review": current["review"]["token"]}).json()
    assert confirmed["review"]["pair_check_receipt"]["prior_revision"] == current["analysis_revision"]


@pytest.mark.parametrize("reason,retryable", [
    ("investigation_timeout", True),
    ("investigation_unserved", True),
    ("proof_failed", False),
    ("investigation_reply_invalid", False),
    ("input_over_budget", False),
])
def test_older_incomplete_attempts_can_resume_but_reopening_never_overrides_a_refusal(
        client, make_case, local, reason, retryable):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.response = "account2"
    _, token, _ = record(client, cid, anchor, target)
    assert _settled(client, cid, "trace")["reason"] == "proof_failed"
    # Model the pre-fix receipt on the actual card's binding. The user has
    # not asked for another attempt yet, so reading leaves the row untouched.
    original = "over_budget" if reason == "input_over_budget" else "undecided"
    db.x("update model_attempts set outcome=?, reason=? where case_id=? and domain='trace'", [original, reason, cid])
    runtime.response = "account4"
    read = client.get(f"/api/context/{anchor}/record/{target}", params={"case_id": cid, "check_only": True},
                      headers={"X-FundsTrace-Review": token}).raise_for_status().json()
    assert read["model_check"].get("retryable", False) is retryable
    assert _settled(client, cid, "trace")["outcome"] == original
    assert len(runtime.seen) == 2
    record(client, cid, anchor, target)
    assert _settled(client, cid, "trace")["outcome"] == ("adopted" if retryable else original)
    assert len(runtime.seen) == (4 if retryable else 2)
    assert bool(db.q_raw("select 1 from trace_verifications where case_id=?", [cid])) is retryable


@pytest.mark.parametrize("queued", [False, True])
def test_reopened_origin_can_finish_after_its_predecessor_is_revoked(client, make_case, local, queued):
    cid, anchor, target = _trace(client, make_case)
    # Hold the one worker in another case to leave the original in the waiting queue.
    blocker = _trace(client, lambda _: make_case("SYN worker occupied")) if queued else None
    runtime = local()
    started = threading.Event()
    runtime.release.clear()
    choose = runtime.single_choice

    def first(tag, *args):
        started.set()
        return choose(tag, *args)

    runtime.single_choice = first
    if blocker:
        record(client, *blocker)
        assert started.wait(5)
    old, token, revision = record(client, cid, anchor, target)
    assert started.wait(5)
    try:
        client.delete("/api/context/review", params={"case_id": cid},
                      headers={"X-FundsTrace-Review": token}).raise_for_status()
        fresh, new_token, new_revision = record(client, cid, anchor, target)
        assert token != new_token and new_revision == revision
        assert fresh["model_check"] == old["model_check"]
        url = f"/api/context/{anchor}/record/{target}"
        headers = {"X-FundsTrace-Review": new_token}
        for read_only in (True, False, True):
            read = client.get(url, params={"case_id": cid, "check_only": read_only}, headers=headers)
            assert read.raise_for_status().json()["model_check"]["state"] == "pending"
        assert client.get(url, params={"case_id": cid}, headers={"X-FundsTrace-Review": token}).status_code == 409
        assert client.get(url, params={"case_id": make_case()}, headers=headers).status_code == 409
    finally:
        runtime.release.set()
    assert _settled(client, cid, "trace")["outcome"] == "adopted"
    final = client.get(url, params={"case_id": cid, "check_only": True}, headers=headers).raise_for_status().json()
    assert final["verification"]["business_status"] == "verified"
    assert final["verification"]["analysis_revision"] == revision
    assert [entry[0] for entry in runtime.seen] == (["d1-2b", "d3-nano"] if queued else ["d1-2b"]) + ["d1-2b", "d3-nano"]
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


@pytest.mark.parametrize("valid", [True, False])
def test_pair_agent_reads_the_bound_group_but_cannot_replace_the_original_proof(
        client, make_case, monkeypatch, local, valid):
    from app.services import trial_pair_decision

    cid, body, offer, _, _ = create_scope(client, make_case, monkeypatch, note())
    plan, witness = trial_pair_decision.explicit_claim(cid, body, offer["scope_sha256"])
    # Keep the entire original verifier, force only the rule shortcut to defer.
    monkeypatch.setattr(trial_pair_decision, "explicit_claim", lambda *_: None)
    runtime = local()
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "review": {"state": "ready"}}
    # The two original answers agree below the gate and lack the right citation.
    runtime.single_choice = lambda *_: Choice(plan + "W1", .55)

    def answer(text, *args, **kwargs):
        if "首判候选" not in text:
            return {"choice": "DEFER"}
        replies = [tool_call("group_list", {}), tool_call("compare_numbers", {"record": 1, "other": 2}, "call_2"),
                   gateway.says({"confidence": .96, "answer": plan + (witness if valid else "W1")})]
        return agent_review(runtime, replies, text, *args, **kwargs)

    runtime.review_counterparty = answer
    opened = review(client, cid, body.anchor_id, x=30)
    row = _settled(client, cid, "pair")
    assert row["outcome"] == ("adopted" if valid else "undecided")
    assert json.loads(row["counts_json"])["review_tool_calls"] == 2
    assert [r["tool"] for r in runtime.official_review_receipt["tool_calls"]] == ["group_list", "compare_numbers"]
    assert "SYN-A1" in runtime.turns[1]["messages"][-1]["content"]
    assert "SYN-A1" not in repr(runtime.official_review_receipt)
    result = client.get(f"/api/context/{body.anchor_id}", params={"case_id": cid, "review": True, "x": 30},
                        headers={"X-FundsTrace-Review": opened["review"]["token"]}).raise_for_status().json()
    assert (result["analysis_revision"] != opened["analysis_revision"]) is valid
    assert bool(result["review"].get("pair_check_receipt")) is valid


@pytest.mark.parametrize("split,proof,expected", [
    (False, "supported", "first_vote_unmeasured"),
    (False, "insufficient", "proof_failed"),
    (True, "supported", "review_vote_unmeasured"),
])
def test_unmeasured_votes_cannot_publish_even_with_evidence(client, make_case, local, monkeypatch,
                                                           split, proof, expected):
    from app.services import trace_review

    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    monkeypatch.delitem(card_queue._CALIBRATION, trace_review.VERIFIER)
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "review": {"state": "ready"}}
    calls = []

    def review_answer(*args, **kwargs):
        calls.append("review")
        return {"choice": "account4"}

    runtime.review_counterparty = review_answer
    runtime.single_choice = lambda tag, *_: Choice("account2" if split and tag == "d3-nano" else "account4", .99)
    if proof == "insufficient":
        monkeypatch.setattr(trace_review, "verify_counterparty_column", lambda *a, **kw: {"evidence_status": proof})
    record(client, cid, anchor, target)
    row = _settled(client, cid, "trace")
    assert (row["outcome"], row["reason"]) == ("undecided", expected)
    assert len(calls) == json.loads(row["counts_json"]).get("review_asked", 0) == int(split)
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
