"""Product card → background queue → original-bound fact. No external models."""
from contextlib import contextmanager
import threading

import pytest

from app import db
from app.services.decisions import queue
from app.services.desktop_model_trial import Choice
from test_trial_pair_decision import create_scope, note
from test_trace_review import review
from test_proven_destinations import A, B, C, D, imported, rows_by, statement, trace
from test_destination_verification import record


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
        if len(calls) == 2:
            return {"tool": "window_outflows", "target": {"window": "day"}}
        return {"answer": "account4"}

    runtime.review_counterparty = answer
    record(client, cid, anchor, target)
    assert _settled(client, cid, "trace")["outcome"] == "adopted"
    if blind == "account4":
        assert len(calls) == 1
    else:
        assert len(calls) == 3 and "第1步查证 window_outflows" in calls[-1]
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
        return {"choice": "account4"} if len(calls) == 1 else {"answer": final}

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
