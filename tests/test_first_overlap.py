"""Local synthetic tests for the optional first-model transport comparison."""
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event, Thread, get_ident
from time import monotonic
from types import SimpleNamespace

import pytest

from app.services import desktop_model_trial as trial
from app.services.official_review_gateway import OfficialReviewProvider


OPTIONS = {"A": "本方支出", "B": "本方收入", "HOLD": "缺少证据"}
QUESTION = ("仅有一条合成记录。", "本方是付款方还是收款方？", OPTIONS)
ROLES = tuple(trial._FIRST)


def result(role):
    code = "A" if role == ROLES[0] else "HOLD"
    return {"model": role, "answers": {"choice": {"type": "choice", "choice": code,
            "probabilities": {code: 0.75}, "confidence": 0.75}},
            "usage": {"input_tokens": 11, "output_tokens": 0}}


@contextmanager
def workers(*, wait_both=False, invalid=None, stalled=False):
    seen, reports, arrivals = {}, [], {tag: Event() for tag in ROLES}
    resume = Event()

    class Stub(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            tag = self.server.role
            payload = self.rfile.read(int(self.headers["Content-Length"]))
            seen.setdefault(tag, []).append((self.path, payload))
            arrivals[tag].set()
            if wait_both:
                peer = next(t for t in ROLES if t != tag)
                if not arrivals[peer].wait(4):
                    reports.append("serial")
            if stalled:
                resume.wait(6)
            obj = result(tag)
            if invalid is not None and tag == ROLES[1]:
                invalid(obj)
            data = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:  # cancellation closes both connections
                pass

    servers, threads, endpoints = [], [], {}
    try:
        for role in ROLES:
            s = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
            s.role = role
            servers.append(s)
            endpoints[role] = s.server_address
            th = Thread(target=s.serve_forever, args=(0.01,), daemon=True)
            th.start()
            threads.append(th)
        provider = OfficialReviewProvider(endpoints, None, None)
        provider.begin_decision()
        yield provider, seen, arrivals, reports
    finally:
        resume.set()
        for s in servers:
            s.shutdown()
            s.server_close()
        for t in threads:
            t.join(2)


def test_both_receipts_are_formed_with_the_exact_request_under_one_owner():
    owner = get_ident()
    with workers(wait_both=True) as (p, seen, _, reports):
        checks = []

        def active():
            checks.append(get_ident())
            return True

        body = trial._first_packet(*QUESTION)
        answer = trial.first_answers(p, *QUESTION, active, overlap=True)
        assert not reports and set(checks) == {owner}
        assert seen == {tag: [("/v1/systemone", body)] for tag in ROLES}
        assert tuple(answer) == ROLES
        assert [entry.choice for entry in answer.values()] == ["A", "HOLD"]
        assert answer[ROLES[1]].probabilities == {"HOLD": .75}
        assert p.first_transport == {tag: dict(request_bytes=len(body), request_sha256=sha256(body).hexdigest(),
                                              input_tokens=11, output_tokens=0) for tag in ROLES}
        assert not p._flights and p.official_review_receipt is None
        decision = SimpleNamespace(first=answer)
        current = trial.first_review(p, decision, body, active)
        assert {tag: json.loads(current.pair.responses[tag]) for tag in ROLES} == {t: result(t) for t in ROLES}
        current.blind = decision
        assert trial.first_review(p, decision, body, active, after_blind=True) is current
        with pytest.raises(trial.ProviderError):
            trial.first_review(p, decision, body, active, after_blind=True)


@pytest.mark.parametrize("mutate", [
    lambda obj: obj.update(model=ROLES[0]),
    lambda obj: obj["usage"].update(output_tokens=1),
    lambda obj: obj["usage"].update(output_tokens=None),
    lambda obj: obj["answers"]["choice"].update(choice="Z"),
    lambda obj: obj["answers"]["choice"].update(probabilities={"B": 1.1}),
    lambda obj: obj.pop("usage"),
    lambda obj: obj.pop("answers"),
])
def test_invalid_second_reply_cannot_leave_a_first_receipt_or_a_reusable_half(mutate):
    with workers(invalid=mutate) as (p, _, _, _):
        store = {}
        with trial.keeping_first_answers(store, ("case", 1)), pytest.raises(trial.ProviderError):
            trial.first_answers(p, *QUESTION, lambda: True, overlap=True)
        assert store == {} and p.first_transport == {} and p._first_review is None and not p._flights


@pytest.mark.parametrize("cut", [1, 2, 3, 4, 5])
def test_revocation_clears_both_halves(cut):
    with workers() as (p, seen, _, _):
        calls = []

        def active():
            calls.append(get_ident())
            return len(calls) < cut

        store = {}
        with trial.keeping_first_answers(store, ("case", 1)):
            assert trial.first_answers(p, *QUESTION, active, overlap=True) is None
        assert not store and not p.first_transport and p._first_review is None and not p._flights
        assert len(calls) == cut
        if cut <= 4:
            assert ROLES[1] not in seen
        if cut <= 2:
            assert not seen


def test_preempt_drains_both_requests_without_a_later_write():
    with workers(stalled=True) as (p, _, arrived, _):
        interrupted = []

        def interrupt():
            if all(e.wait(3) for e in arrived.values()):
                interrupted.append(len(p._flights))
                p.preempt()

        thread = Thread(target=interrupt, daemon=True)
        thread.start()
        with pytest.raises(trial.ProviderError):
            trial.first_answers(p, *QUESTION, lambda: True, overlap=True)
        thread.join(3)
        assert interrupted == [2] and not thread.is_alive()
        assert not p.first_transport and not p._flights and p._first_review is None


def test_expiry_never_extends_the_lease():
    with workers(stalled=True) as (p, _, _, _):
        p.deadline = monotonic() + 0.3
        limit = p.deadline
        with pytest.raises(trial.ProviderError):
            trial.first_answers(p, *QUESTION, None, overlap=True)
        assert p.deadline == limit and not p._flights and not p.first_transport


def test_serial_and_overlapping_receipts_do_not_share_a_cache_key():
    with workers() as (p, seen, _, _):
        rev = ("A", 23)
        kept = {}
        with trial.keeping_first_answers(kept, rev):
            original = trial.first_answers(p, *QUESTION, None)
            before = dict(p.first_transport)
            serial = p._first_review.pair
            measured = trial.first_answers(p, *QUESTION, None, overlap=True)
            assert original == measured and p.first_transport == before
            assert p._first_review.pair.responses == serial.responses
            assert all(len(seen[tag]) == 2 for tag in ROLES)
            repeated = trial.first_answers(p, *QUESTION, None, overlap=True)
            assert repeated == measured and repeated is not measured
            assert all(len(seen[tag]) == 2 for tag in ROLES)
        assert p._first_review is None
        with trial.keeping_first_answers(kept, ("A", 24)):
            trial.first_answers(p, *QUESTION, None, overlap=True)
        assert all(len(seen[tag]) == 3 for tag in ROLES)


def test_no_shared_worker_for_two_roles():
    with workers() as (p, _, _, _):
        p.endpoints[ROLES[1]] = p.endpoints[ROLES[0]]
        with pytest.raises(trial.ProviderError, match="distinct local workers"):
            trial.first_answers(p, *QUESTION, None, overlap=True)
        assert not p.first_transport and not p._flights and p._first_review is None



def test_expired_lease_cannot_represent_a_completed_cached_pair_as_live():
    with workers() as (p, seen, _, _):
        store = {}
        with trial.keeping_first_answers(store, ("same", 7)):
            trial.first_answers(p, *QUESTION, None, overlap=True)
            p.preempt()
            with pytest.raises(trial.ProviderError):
                trial.first_answers(p, *QUESTION, lambda: True, overlap=True)
            assert all(len(seen[tag]) == 1 for tag in ROLES)
            assert not p.first_transport and p._first_review is None


@pytest.mark.parametrize("change", [2, 4, 5])
def test_changed_options_cannot_lend_old_answers_to_a_different_question(change):
    with workers() as (p, _, _, _):
        options = dict(OPTIONS)
        calls = []

        def active():
            calls.append(1)
            if len(calls) == change:
                options["A"] = "另一项"
            return True

        store = {}
        with trial.keeping_first_answers(store, ("same", 7)), pytest.raises(trial.ProviderError):
            trial.first_answers(p, QUESTION[0], QUESTION[1], options, active, overlap=True)
        assert not store and not p.first_transport and p._first_review is None and not p._flights
