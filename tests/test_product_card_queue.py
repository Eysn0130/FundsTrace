"""Product card → background queue → original-bound fact. No external models."""
from contextlib import contextmanager
from hashlib import sha256
import json
import threading
from types import SimpleNamespace

import pytest

from app import db
from app.services import trace_review
from app.services.decisions import calibration, card_queue, claims, evidence_trace, queue, registry, review as review_round
from app.services.desktop_model_trial import Choice, ProviderError
from test_decisions_import_queue import first_endpoints
from test_trial_pair_decision import create_scope, note
from test_trace_review import review
from test_proven_destinations import A, B, C, D, imported, rows_by, statement, trace
from test_destination_verification import record
from test_official_review_tools import agent_review, calls as tool_call, gate as gateway


TEST_POLICY = "synthetic-amount-column-v1"
# The synthetic amount question's check, naming the unit a test calibrates.
SYN_HELD = claims.Verified("supported", "SYN-AMOUNT", "synthetic_path")


def calibrate(monkeypatch, runtime, domain, claim, path, question, first=.75, reviewed=.90):
    """Add one synthetic entry for this runtime's model configuration. Never a real unit's figures."""
    model = calibration.model_revision(runtime, review_round.REVIEW_VERSION)
    entry = calibration.Entry(domain, claim, path, question, model, first, reviewed, 300, 0, "c" * 64)
    monkeypatch.setattr(calibration, "ENTRIES", (*calibration.ENTRIES, entry))
    return entry


def synthetic_path(monkeypatch, *, policy=None):
    """Name a synthetic path on the supported checks a domain module schedules (only under `policy`, if
    given), for a check that names no path yet (the trace check, until its paths are named). The check
    itself, and what it supports, is unchanged."""
    schedule = card_queue._schedule

    def named(*args, **kwargs):
        args = list(args)
        verify = args[13]

        def with_path(code):
            held = claims.checked(verify(code))
            return held._replace(path="synthetic_path") if held.supported and held.path is None else held

        if policy is None or args[6] == policy:
            args[13] = with_path
        return schedule(*args, **kwargs)

    monkeypatch.setattr(card_queue, "_schedule", named)


class Local:
    def __init__(self):
        self.seen = []
        self.release = threading.Event()
        self.release.set()
        self.response = "C7"
        self.published = []

    def facts(self):
        return {"backend": "synthetic"}

    def status(self):
        return {"state": "ready", "reason": None, "review": {"state": "unavailable"}}

    @contextmanager
    def lease(self, roles):
        yield self

    def single_choice(self, tag, material, question, options):
        self.seen.append((tag, material, options))
        assert self.release.wait(60)
        return Choice(self.response, .98)


@pytest.fixture(autouse=True)
def model_paths(monkeypatch):
    """These tests exercise the machinery a model's own check will use; the shipped same-pair and trace
    questions ask nothing (card_queue.PAIR_MODEL_PATH, pair_group / trace_route MODEL_PATH)."""
    from app.services.decisions import pair_group, trace_route
    monkeypatch.setattr(card_queue, "PAIR_MODEL_PATH", True)
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)
    monkeypatch.setattr(trace_route, "MODEL_PATH", True)


def settlement_unit(monkeypatch, runtime):
    """A synthetic calibration of the explicit settlement card's unit."""
    from app.services import trial_pair_decision

    calibrate(monkeypatch, runtime, "pair", "PAIR-SETTLEMENT", "settlement_statement",
              card_queue.question_version(trial_pair_decision.POLICY))


@pytest.fixture
def local(client, monkeypatch):
    runtime = Local()
    calibrate(monkeypatch, runtime, "trace", "SYN-AMOUNT", "synthetic_path", card_queue.question_version(TEST_POLICY))

    def activate():
        monkeypatch.setattr(client.app.state, "model_runtime", runtime, raising=False)
        return runtime

    yield activate
    runtime.release.set()
    service = getattr(client.app.state, "decision_queue", None)
    if service:
        assert service.wait_idle(60)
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
    assert queue.for_app(client.app).wait_idle(60)
    records = db.q_raw("select outcome,reason,counts_json from model_attempts where case_id=? and domain=?", [cid,domain])
    assert len(records) == 1
    return records[0]


def test_opening_an_original_leaves_identifier_checks_to_rules_and_the_user(client, make_case, local):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    value, token, revision = record(client, cid, anchor, target)
    url = f"/api/context/{anchor}/record/{target}"
    headers = {"X-FundsTrace-Review": token}
    assert "model_check" not in value and not value["verification"]
    [original] = value["originals"]
    assert [(cell["header"], cell["value"]) for cell in original["cells"] if cell["column"] == 4] == [("对方账号", D)]
    for read_only in (True, False):
        read = client.get(url, params={"case_id": cid, "check_only": read_only}, headers=headers).raise_for_status().json()
        assert "model_check" not in read and not read["verification"]
    assert not client.get(f"/api/v1/cases/{cid}/decisions/status").raise_for_status().json()["pending"]

    def verify(kind, column):
        body = {"case_id": cid, "analysis_revision": revision, "candidate": kind,
                "citation": {**original["citation_scope"], "column": column}}
        return client.post(url + "/verify", json=body, headers=headers).raise_for_status().json()

    for kind, column in (("account", 2), ("card", 4)):
        wrong = verify(kind, column)
        assert (wrong["business_status"], wrong["evidence_status"]) == ("pending", "refuted")
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    receipt = verify("account", 4)
    assert receipt["citation"]["column"] == 4 and receipt["evidence_status"] == "supported"
    assert receipt["analysis_revision"] == revision and receipt["business_status"] == "verified"
    refreshed = client.get(url, params={"case_id": cid}, headers=headers).raise_for_status().json()
    assert "model_check" not in refreshed and refreshed["verification"] == receipt
    assert trace(client, cid, anchor)["picked_ids"] == []
    assert queue.for_app(client.app).wait_idle(10) and not runtime.seen
    assert not db.q_raw("select 1 from model_attempts where case_id=?", [cid])
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


def _test_card(client, cid, anchor, target, token=None, *, check_only=False, proof="supported"):
    """Exercise queue lifetimes with a test-only amount question and an in-memory sink."""
    if token is None:
        value, token, _ = record(client, cid, anchor, target)
    else:
        value = client.get(f"/api/context/{anchor}/record/{target}", params={"case_id": cid, "check_only": check_only},
                           headers={"X-FundsTrace-Review": token}).raise_for_status().json()
    assert "model_check" not in value and not value["verification"]
    [original] = value["originals"]
    cells = {f'C{cell["column"]}': [cell["column"], cell["header"], cell["value"]]
             for cell in original["cells"] if cell["column"] in {1, 6, 7, 8}}
    body = SimpleNamespace(anchor_id=int(anchor), canvas_id=0, review_token=token)
    with db._lock:
        owner = trace_review._require(token, cid, 0, anchor_id=int(anchor))
    scope = {"case_id": cid, "analysis_revision": owner.revision, "anchor_id": str(anchor)}

    def verify(code):
        if cells[code] != [7, "交易金额", "100.00"]:
            return "refuted"
        return SYN_HELD if proof == "supported" else proof

    def publish(code, _grant):
        if not claims.checked(verify(code)).supported:
            return False
        client.app.state.model_runtime.published.append((cid, target, token, owner.revision, code))
        return True

    check = card_queue._schedule(
        client.app, "trace", f"sample:{anchor}:{target}", body, owner.revision, original["citation_scope"]["sha256"],
        TEST_POLICY, {"原行": original["source_row"], "列号、表头、原值": list(cells.values())}, "哪一列写明交易金额？",
        {code: f"第 {cell[0]} 列" for code, cell in cells.items()}, evidence_trace.TOOLS,
        {name: evidence_trace.schema(name) for name in evidence_trace.TOOLS}, scope, verify, publish,
        check_only=check_only, review_owner=owner)
    return check, token, owner.revision


def test_revocation_during_proof_cannot_settle_the_next_card(client, make_case, local):
    cid, runtime = make_case(), local()
    live = True

    def expired(_choice):
        nonlocal live
        live = False
        return "insufficient"

    def enqueue(verify):
        return card_queue._schedule(
            client.app, "trace", "sample:7", None, "1", "syn", TEST_POLICY, {"row": 7}, "SYN",
            {"C7": "SYN"}, {}, {}, {"case_id": cid}, verify, lambda code, _grant: runtime.published.append(code) or True,
            check_only=False, review_owner=object(), validate=lambda: live)

    assert enqueue(expired)["state"] == "pending"
    assert _settled(client, cid, "trace")["outcome"] == "stale" and not runtime.published
    live = True
    assert enqueue(lambda _: SYN_HELD)["state"] == "pending"
    assert _settled(client, cid, "trace")["outcome"] == "adopted" and runtime.published == ["C7"]


def test_synthetic_choice_verifies_only_the_original_field(client, make_case, local):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.release.clear()
    check, token, revision = _test_card(client, cid, anchor, target)
    assert check["state"] == "pending"
    status = client.get(f"/api/v1/cases/{cid}/decisions/status").json()
    assert status["pending"] == [{"domain": "trace", "position": check["position"]}]
    runtime.release.set()
    assert _settled(client, cid, "trace")["outcome"] == "adopted"
    assert runtime.published == [(cid, target, token, revision, "C7")]
    assert [x[0] for x in runtime.seen] == ["d1-2b", "d3-nano"]
    assert all("100.00" in x[1] and "交易金额" in x[1] and D not in x[1] for x in runtime.seen)
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])
    assert trace(client, cid, anchor)["picked_ids"] == []


def test_wrong_column_even_when_unanimous_stays_pending(client, make_case, local):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.response = "C1"
    _test_card(client, cid, anchor, target)
    assert _settled(client, cid, "trace")["outcome"] == "undecided"
    assert not runtime.published
    assert not db.q_raw("select 1 from trace_verifications where case_id=? and flow_id=?", [cid,target])


@pytest.mark.parametrize("differs", [False, True])
def test_a_card_opened_before_the_built_in_check_ended_is_asked_under_what_it_found(
        client, make_case, local, monkeypatch, differs):
    cid, anchor, target = _trace(client, make_case)
    runtime, leases = local(), []

    @contextmanager
    def lease(roles):
        leases.append(roles)
        if len(leases) == 1:
            raise ProviderError("model lease ended")
        yield runtime

    monkeypatch.setattr(runtime, "lease", lease)
    monkeypatch.setattr(runtime, "take_preempted", lambda: len(leases) == 1, raising=False)
    monkeypatch.setattr(runtime, "facts", lambda: {
        "backend": "synthetic", **({"answers_differ": ["d1-2b"]} if differs and leases else {})})
    _test_card(client, cid, anchor, target)
    row = _settled(client, cid, "trace")
    assert len(leases) == 2 and len(runtime.seen) == 2
    assert (row["outcome"], len(runtime.published)) == (("undecided", 0) if differs else ("adopted", 1))
    assert row["reason"] == ("first_vote_unmeasured" if differs else None)


def test_closed_card_cannot_write_a_late_answer(client, make_case, local):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    runtime.release.clear()
    _, token, _ = _test_card(client, cid, anchor, target)
    client.delete("/api/context/review",params={"case_id":cid},headers={"X-FundsTrace-Review":token})
    runtime.release.set()
    assert _settled(client, cid, "trace")["outcome"] == "stale"
    assert not runtime.published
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
    settlement_unit(monkeypatch, runtime)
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


def _script_trace_review(runtime, first, blind, final, *, confidence=.96, tools=("window_outflows",)):
    """Script the answers only. The application's bound ledger tools run through the MCP gateway."""
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "reason": None, "review": {"state": "ready"}}
    runtime.single_choice = lambda tag, *_: first[tag]
    calls = []

    def answer(text, *args, **kwargs):
        calls.append(text)
        if not kwargs.get("tools"):
            assert set(kwargs["answer_schema"]["required"]) == {"choice"}
            return {"choice": blind}
        assert set(kwargs["answer_schema"]["required"]) == {"answer", "confidence"}
        replies = [tool_call(name, {"window": "day"}, f"call_{i}") for i, name in enumerate(tools, 1)]
        replies.append(gateway.says({"confidence": confidence, "answer": final}))
        return agent_review(runtime, replies, text, *args, **kwargs)

    runtime.review_counterparty = answer
    return calls


def _assert_trace_reads(runtime, calls, counts, tools):
    assert len(calls) == 2 and "首判候选" not in calls[0] and "首判候选" in calls[1]
    assert counts["review_asked"] == counts["review_terminal_matched"] == 1
    assert counts["review_tool_calls"] == counts["review_tools_executed"] == len(tools)
    assert counts["review_tools_forwarded"] == len(tools) and counts["review_cited"] == int(bool(tools))
    proof = runtime.official_review_receipt
    assert [call["tool"] for call in proof["tool_calls"]] == list(tools)
    assert len(runtime.turns) == len(tools) + 1
    for call, turn in zip(proof["tool_calls"], runtime.turns[1:], strict=True):
        message = turn["messages"][-1]
        assert message["role"] == "tool" and message["content"]
        assert sha256(message["content"].encode()).hexdigest() == call["result_sha256"]
        # The arrival and both competing outflows from _trace, in registered record order.
        assert [p[1] for p in call["summary"]["cited"]] == [1, 2, 3]
        if call["tool"] == "window_outflows":
            assert call["summary"]["numbers"]["outflows"] == 2
            assert all(text in message["content"] for text in ("100.00CNY", C, D))


@pytest.mark.parametrize("blind,read,confidence,reason", [
    ("C7", True, .96, None), ("DEFER", True, .96, None),
    ("C7", True, .89, "confidence_below_gate"), ("C7", False, .96, "review_evidence_missing"),
])
def test_disagreement_always_needs_investigation_before_publication(
        client, make_case, local, blind, read, confidence, reason):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    tools = ("window_outflows", "balance_recount") if read else ()
    first = {"d1-2b": Choice("C7", .98), "d3-nano": Choice("C1", .98)}
    calls = _script_trace_review(runtime, first, blind, "C7", confidence=confidence, tools=tools)
    _, token, revision = _test_card(client, cid, anchor, target)
    row = _settled(client, cid, "trace")
    assert (row["outcome"], row["reason"]) == ("adopted" if reason is None else "undecided", reason)
    assert runtime.published == ([(cid, target, token, revision, "C7")] if reason is None else [])
    counts = json.loads(row["counts_json"])
    assert counts["blind_vote_matched"] == int(blind == "C7")
    _assert_trace_reads(runtime, calls, counts, tools)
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
        assert runtime.release.wait(60)
        return Choice("C7" if tag == "d1-2b" else "C1", .98)

    runtime.single_choice = choose
    runtime.review_counterparty = lambda *_args, **_kwargs: calls.append("review")
    _, token, _ = _test_card(client, cid, anchor, target)
    assert started.wait(60)
    client.delete("/api/context/review", params={"case_id":cid}, headers={"X-FundsTrace-Review":token})
    runtime.release.set()
    assert _settled(client, cid, "trace")["outcome"] == "stale"
    assert calls == ["d1-2b"]
    assert not runtime.published


@pytest.mark.parametrize("final,read,reason", [
    ("C7", True, None), ("C7", False, "review_evidence_missing"),
    ("C8", True, "proof_failed"), ("DEFER", True, "review_abstained"),
])
def test_final_review_may_find_another_column_only_if_proved(client, make_case, local, final, read, reason):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    first = {"d1-2b": Choice("C1", .99), "d3-nano": Choice("C6", .99)}
    tools = ("window_outflows",) if read else ()
    calls = _script_trace_review(runtime, first, "C7", final, tools=tools)
    _, token, revision = _test_card(client, cid, anchor, target)
    outcome = _settled(client, cid, "trace")
    adopted = reason is None
    assert (outcome["outcome"], outcome["reason"]) == ("adopted" if adopted else "undecided", reason)
    _assert_trace_reads(runtime, calls, json.loads(outcome["counts_json"]), tools)
    refreshed = client.get(f"/api/context/{anchor}/record/{target}", params={"case_id": cid},
                           headers={"X-FundsTrace-Review": token}).json()
    assert not refreshed["verification"] and "model_check" not in refreshed
    assert runtime.published == ([(cid, target, token, revision, "C7")] if adopted else [])
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


@pytest.mark.parametrize("failure,reason,timed_out", [
    ("first", "model_timeout", True),
    ("blind", "review_interrupted", False),
    ("investigation_deadline", "investigation_timeout", True),
    ("investigation_interrupted", "investigation_interrupted", False),
])
def test_card_failure_readback_is_passive_and_reopening_can_verify(client, make_case, local, failure, reason, timed_out):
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
        return Choice("C7" if tag == "d1-2b" else "C1", .98)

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
    opened, token, _ = _test_card(client, cid, anchor, target)
    settled = _settled(client, cid, "trace")
    assert (settled["outcome"], settled["reason"]) == ("failed", reason)
    assert calls.count("review") == {"first": 0, "blind": 1, "investigation_deadline": 1, "investigation_interrupted": 2}[failure]
    status = client.get(f"/api/v1/cases/{cid}/decisions/status").raise_for_status().json()
    [ended] = [row for row in status["ended"] if row["position"] == opened["position"]]
    assert ended["reason_class"] == "unfinished"
    runtime.single_choice = first
    if hasattr(runtime, "deadline"):
        del runtime.deadline
    for _ in range(2):
        check, _, _ = _test_card(client, cid, anchor, target, token, check_only=True)
        assert check["state"] == "unavailable" and check["retryable"] is True
        assert check.get("timed_out", False) is timed_out
    assert queue.for_app(client.app).wait_idle(10) and not runtime.seen
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    assert not runtime.published
    again, new_token, revision = _test_card(client, cid, anchor, target)
    assert again["state"] == "pending"
    assert _settled(client, cid, "trace")["outcome"] == "adopted"
    assert [request[0] for request in runtime.seen] == ["d1-2b", "d3-nano"]
    read, _, _ = _test_card(client, cid, anchor, target, new_token, check_only=True)
    assert read["state"] == "verified"
    assert runtime.published == [(cid, target, new_token, revision, "C7")]
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


def test_pair_timeout_retry_never_runs_from_an_old_card_readback(client, make_case, local, monkeypatch):
    from app.services import trial_pair_decision

    cid, body, offer, _, _ = create_scope(client, make_case, monkeypatch, note())
    plan, witness = trial_pair_decision.explicit_claim(cid, body, offer["scope_sha256"])
    runtime = local()
    settlement_unit(monkeypatch, runtime)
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
    runtime.response = "C1"
    _, token, _ = _test_card(client, cid, anchor, target)
    assert _settled(client, cid, "trace")["reason"] == "proof_failed"
    # Model the pre-fix receipt on the actual card's binding. The user has
    # not asked for another attempt yet, so reading leaves the row untouched.
    original = "over_budget" if reason == "input_over_budget" else "undecided"
    db.x("update model_attempts set outcome=?, reason=? where case_id=? and domain='trace'", [original, reason, cid])
    runtime.response = "C7"
    read, _, _ = _test_card(client, cid, anchor, target, token, check_only=True)
    assert read.get("retryable", False) is retryable
    assert _settled(client, cid, "trace")["outcome"] == original
    assert len(runtime.seen) == 2
    _, new_token, revision = _test_card(client, cid, anchor, target)
    assert _settled(client, cid, "trace")["outcome"] == ("adopted" if retryable else original)
    assert len(runtime.seen) == (4 if retryable else 2)
    assert runtime.published == ([(cid, target, new_token, revision, "C7")] if retryable else [])
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])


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
        _test_card(client, *blocker)
        assert started.wait(60)
    old, token, revision = _test_card(client, cid, anchor, target)
    assert started.wait(60)
    try:
        client.delete("/api/context/review", params={"case_id": cid},
                      headers={"X-FundsTrace-Review": token}).raise_for_status()
        fresh, new_token, new_revision = _test_card(client, cid, anchor, target)
        assert token != new_token and new_revision == revision
        assert fresh == old
        url = f"/api/context/{anchor}/record/{target}"
        headers = {"X-FundsTrace-Review": new_token}
        for read_only in (True, False, True):
            read, _, _ = _test_card(client, cid, anchor, target, new_token, check_only=read_only)
            assert read["state"] == "pending"
        assert client.get(url, params={"case_id": cid}, headers={"X-FundsTrace-Review": token}).status_code == 409
        assert client.get(url, params={"case_id": make_case()}, headers=headers).status_code == 409
    finally:
        runtime.release.set()
    assert _settled(client, cid, "trace")["outcome"] == "adopted"
    final, _, final_revision = _test_card(client, cid, anchor, target, new_token, check_only=True)
    assert final["state"] == "verified" and final_revision == revision
    assert [entry for entry in runtime.published if entry[0] == cid] == [(cid, target, new_token, revision, "C7")]
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    assert [entry[0] for entry in runtime.seen] == (["d1-2b", "d3-nano"] if queued else ["d1-2b"]) + ["d1-2b", "d3-nano"]
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


def test_reused_reference_question_uses_physical_cells_and_tool_numbers(client, make_case, monkeypatch, local):
    from test_folder_evidence import accepted
    from test_source_ledger import add_source
    from test_trial_pair_decision import ledger

    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case("SYN reverse import order")
    # The later credits have the smaller flow IDs. The tools number by clock.
    for side, start in (("B", 3), ("A", 0)):
        head, one, two = ledger(side, start).decode("utf-8-sig").splitlines()
        data = "\n".join([head + ", 同列 , 同列 ,,尾列", one + ", 001 ,02,,", two + ", 003 ,04,, "]) + "\n"
        _, result = accepted(client, cid, [(side + ".csv", data.encode())], scope_bank=None)
        assert result["ok"] == 2
    add_source(client, cid, note(ambiguous=True), "statement.txt")
    rows = db.q_raw("select id,trade_no from effective_flows where case_id=? order by id", [cid])
    assert [row["trade_no"] for row in rows] == ["SYN-B1", "SYN-B2", "SYN-A1", "SYN-A2"]
    runtime = local()
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "review": {"state": "ready"}}

    def first(tag, material, question, options):
        runtime.seen.append((tag, material, options))
        return Choice("DEFER", .5)

    def answer(text, *args, **kwargs):
        if not kwargs.get("tools"):
            return {"choice": "DEFER"}
        replies = [tool_call("group_list", {}), tool_call("same_time", {"record": 1}, "call_2"),
                   gateway.says({"confidence": .98, "answer": "DEFER"})]
        return agent_review(runtime, replies, text, *args, **kwargs)

    runtime.single_choice = first
    runtime.review_counterparty = answer
    card = review(client, cid, rows[2]["id"], x=30)
    assert card["review"]["pair"]["reason"] == "reference_reused"
    assert _settled(client, cid, "pair")["reason"] == "review_abstained"
    assert len(runtime.seen) == 2 and runtime.seen[0][1:] == runtime.seen[1][1:]
    packet = json.loads(runtime.seen[0][1])
    assert packet["锚点"] == "R1"
    assert packet["方案"]["O1"]["pairs"] == [["R1", "R3"], ["R2", "R4"]]
    listing = runtime.turns[1]["messages"][-1]["content"]
    for i, serial in enumerate(("SYN-A1", "SYN-A2", "SYN-B1", "SYN-B2"), 1):
        entry = packet["账簿原行"][f"R{i}"]
        assert (entry["表头行"], entry["原行"]) == (1, 2 if i % 2 else 3)
        raw = entry["列号、表头、原值"]
        assert raw[0] == [1, "交易流水号", serial] and serial in listing.split(f"#{i}", 1)[1].split("；")[0]
        assert raw[-4:] == [[17, " 同列 ", " 001 " if i % 2 else " 003 "], [18, " 同列 ", "02" if i % 2 else "04"],
                            [19, "", ""], [20, "尾列", "" if i % 2 else " "]]
    assert "#1（付方账本" in runtime.turns[2]["messages"][-1]["content"]
    assert "SYN-A1" not in repr(runtime.official_review_receipt)


@pytest.mark.parametrize("valid", [True, False])
def test_pair_agent_reads_the_bound_group_but_cannot_replace_the_original_proof(
        client, make_case, monkeypatch, local, valid):
    from app.services import trial_pair_decision

    cid, body, offer, _, _ = create_scope(client, make_case, monkeypatch, note())
    plan, witness = trial_pair_decision.explicit_claim(cid, body, offer["scope_sha256"])
    # Keep the entire original verifier, force only the rule shortcut to defer.
    monkeypatch.setattr(trial_pair_decision, "explicit_claim", lambda *_: None)
    runtime = local()
    settlement_unit(monkeypatch, runtime)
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
    counts = json.loads(row["counts_json"])
    assert counts["review_tool_calls"] == counts["review_tools_executed"] == counts["review_tools_forwarded"] == 2
    assert counts["review_terminal_matched"] == 1
    assert [r["tool"] for r in runtime.official_review_receipt["tool_calls"]] == ["group_list", "compare_numbers"]
    assert "SYN-A1" in runtime.turns[1]["messages"][-1]["content"]
    assert "SYN-A1" not in repr(runtime.official_review_receipt)
    result = client.get(f"/api/context/{body.anchor_id}", params={"case_id": cid, "review": True, "x": 30},
                        headers={"X-FundsTrace-Review": opened["review"]["token"]}).raise_for_status().json()
    assert (result["analysis_revision"] != opened["analysis_revision"]) is valid
    assert bool(result["review"].get("pair_check_receipt")) is valid


def test_pair_timeout_keeps_completed_reads_separate_from_forwarding_and_terminal(
        client, make_case, monkeypatch, local):
    from app.services import trial_pair_decision
    from app.services.official_review_gateway import OfficialReviewProvider

    cid, body, offer, _, _ = create_scope(client, make_case, monkeypatch, note())
    plan, _ = trial_pair_decision.explicit_claim(cid, body, offer["scope_sha256"])
    monkeypatch.setattr(trial_pair_decision, "explicit_claim", lambda *_: None)
    runtime = local()
    runtime.status = lambda: {"state": "ready", "review": {"state": "ready"}}

    class Host(gateway.Host):
        def available(self):
            return None

        def run(self, material, **kwargs):
            self.prompt = material
            return super().run(material, **kwargs)

    def script(session):
        read = session.call_tool

        def read_until_expiry(call):
            status, text = read(call)
            if call[0] == "call_3" and status == 200:
                provider.deadline = 0
            return status, text

        session.call_tool = read_until_expiry
        return session.review(prompt=host.prompt)

    @contextmanager
    def lease(roles):
        yield provider

    host = Host(script, context_window=16384)
    # Three different reads: the same call again is answered by the gate with a pointer to its first result
    # and is no read that finishes.
    replies = [gateway.says({"choice": "DEFER"}), tool_call("group_list", {}),
               tool_call("compare_numbers", {"record": 1, "other": 2}, "call_2"),
               tool_call("compare_numbers", {"record": 2, "other": 1}, "call_3")]
    with gateway._model(replies) as (port, seen), first_endpoints(lambda *_: Choice(plan + "W1", .55)) as endpoints:
        provider = OfficialReviewProvider({**endpoints, gateway.MODEL: ("127.0.0.1", port)}, host, gateway.wire.CHAT)
        runtime.lease = lease
        opened = review(client, cid, body.anchor_id, x=30)
        row = _settled(client, cid, "pair")
        assert len(seen) == 4 and provider.official_review_receipt is None
        assert (row["outcome"], row["reason"]) == ("failed", "investigation_timeout")
        counts = json.loads(row["counts_json"])
        assert counts["review_tools_executed"] == 3 and counts["review_tools_forwarded"] == 2
        assert counts["review_tool_calls"] == counts["review_terminal_matched"] == 0
        result = client.get(f"/api/context/{body.anchor_id}", params={"case_id": cid, "review": True, "x": 30},
                            headers={"X-FundsTrace-Review": opened["review"]["token"]}).raise_for_status().json()
        assert result["analysis_revision"] == opened["analysis_revision"]
        assert result["review"]["model_check"]["timed_out"] is True
        assert not result["review"].get("pair_check_receipt")


@pytest.mark.parametrize("split,read,proof,expected", [
    (False, False, "supported", "first_vote_unmeasured"),
    (False, False, "insufficient", "proof_failed"),
    (True, True, "supported", "review_vote_unmeasured"),
    (True, False, "supported", "review_vote_unmeasured"),
])
def test_unmeasured_votes_cannot_publish_even_with_evidence(client, make_case, local, monkeypatch,
                                                           split, read, proof, expected):
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    monkeypatch.setattr(calibration, "ENTRIES", ())
    first = {"d1-2b": Choice("C7", .99), "d3-nano": Choice("C1" if split else "C7", .99)}
    tools = ("window_outflows",) if read else ()
    calls = _script_trace_review(runtime, first, "C7", "C7", tools=tools)
    _test_card(client, cid, anchor, target, proof=proof)
    row = _settled(client, cid, "trace")
    assert (row["outcome"], row["reason"]) == ("undecided", expected)
    counts = json.loads(row["counts_json"])
    assert counts.get("review_asked", 0) == int(split)
    if split:
        _assert_trace_reads(runtime, calls, counts, tools)
    else:
        assert not calls
    assert not runtime.published
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])


def test_as_shipped_a_settlement_statement_card_asks_no_model(client, make_case, monkeypatch, local):
    monkeypatch.setattr(card_queue, "PAIR_MODEL_PATH", False)
    cid, body, offer, _, _ = create_scope(client, make_case, monkeypatch, note())
    from app.services import trial_pair_decision
    monkeypatch.setattr(trial_pair_decision, "explicit_claim", lambda *_: None)
    runtime = local()
    opened = review(client, cid, body.anchor_id, x=30)
    assert opened["review"]["model_check"]["domain"] == "pair"
    assert opened["review"]["model_check"]["state"] == "unresolved"
    assert runtime.seen == [] and queue.for_app(client.app).state(cid)["pending"] == []
    row = _settled(client, cid, "pair")
    assert row["outcome"] == "undecided" and json.loads(row["counts_json"]) == {"no_model_path": 1}
    assert registry.reason_class(row["reason"]) == "improvable"


@pytest.mark.parametrize("ends", ["compared", "failed"])
def test_a_card_opened_while_the_books_are_compared_says_so_and_is_asked_afterwards(client, make_case, local, monkeypatch, ends):
    from app import account_identity
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    with monkeypatch.context() as patch:
        patch.setattr(account_identity, "_read", lambda case_id: None)
        with db.transaction():
            account_identity.read_again(cid)
        assert account_identity.wait_idle(60) and account_identity.unread(cid) == "pending"
        check, token, _ = _test_card(client, cid, anchor, target)
        assert (check["state"], check["reason"]) == ("pending", "ledgers_pending")
        service = queue.for_app(client.app)
        assert service.wait_idle(60) and not runtime.seen
        # The open card reads on, and finds its question still to come.
        assert service.state(cid)["pending"] == [{"domain": "trace", "position": check["position"]}]
        again, _, _ = _test_card(client, cid, anchor, target, token, check_only=True)
        assert (again["state"], again["reason"]) == ("pending", "ledgers_pending")
    if ends == "compared":
        account_identity.ensure_all()
        assert account_identity.wait_idle(60) and account_identity.unread(cid) is None
        assert _settled(client, cid, "trace")["outcome"] == "adopted"
        final, _, _ = _test_card(client, cid, anchor, target, token, check_only=True)
        assert final["state"] == "verified" and "reason" not in final
        return
    account_identity._failed(cid, RuntimeError("synthetic"))
    assert service.wait_idle(60) and not runtime.seen and not service.state(cid)["pending"]
    for given in (token, None):
        final, _, _ = _test_card(client, cid, anchor, target, given, check_only=given is not None)
        assert (final["state"], final["reason"]) == ("unresolved", "ledgers_uncompared")
    assert not runtime.seen
