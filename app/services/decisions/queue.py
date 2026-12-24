"""The background 2+1 queue: one item at a time, bound to what it was asked about.

Each item is one pending decision of one domain at one original position. Its
domain supplies three callbacks: read the current evidence (binding and
packet digest), answer on a leased provider, adopt through the domain's own
revision-checked write. The queue owns ordering, the model lease, the
invalidation keys and the attempt receipt; it never writes case facts itself.

The queue is runtime state: it is empty after a restart and is never packaged.
An item whose binding already has a settled receipt is not sent again; a
failed one is sent again only when the user asks (`front=True`). An item the
runtime could not serve costs no model call and is asked on its next trigger.
"""
from collections import OrderedDict
import contextlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import logging
import threading
import time
from types import MappingProxyType
import weakref
from typing import Any, NamedTuple

from ... import db
from ..desktop_model_trial import _RECHECK, Choice, ProviderError, keeping_first_answers
from . import registry
from .gates import FIRST, Gate
from .knowledge_review import ReviewLibrary


_log = logging.getLogger(__name__)
# The busy flag is set by bulk imports; the queue yields to them between items.
_YIELD_SECONDS = 0.2
# The most model time background work of one case may take in one run of the application. An item
# asked by the user is never held back by it. What is left when it is spent ends as
# "run_budget_exhausted" (unfinished, kept in the denominator) and is asked again on the user's click.
# Only time inside a model lease counts (the time the item holds the models, waits for the database within
# its lease included), never time spent waiting for the conversation or a write before it. It accumulates
# over the whole run: switching away from a case and back does not renew it. Work it left over is asked
# again, on a later run's budget, when its own trigger comes again in that run (an import's questions when
# that import preview is opened again); nothing scans for it at start-up.
RUN_BUDGET_SECONDS = 4 * 3600
OVER_BUDGET = "input_over_budget"
SUGGESTION_ONLY = "suggestion_only"
# The check completed. Its calibration permits a suggestion, pending a qualified write rule.
registry.register_reasons({SUGGESTION_ONLY}, kind="improvable")
registry.register_reasons({"review_evidence_missing"})
# Runtime reasons that mean "models cannot answer on this machine now"; the
# item costs no model call and is asked again on its next trigger.
_NOT_ENABLED = frozenset({"runtime_absent", "models_missing", "insufficient_memory"})
# What an item that gave the model to the foreground conversation ends with. None of it is an answer:
# such an item keeps no receipt and is asked again once the conversation is quiet.
_YIELDED = frozenset({"model_error", "model_timeout", "model_interrupted", "review_timeout", "review_interrupted",
                      "review_isolation_unavailable", "review_invalid", "investigation_timeout",
                      "investigation_interrupted", "investigation_unserved", "investigation_tool_failed"})


# Every binding names these; an import also its preview revision.
REQUIRED_BINDING = frozenset({"source_revision", "analysis_revision", "policy", "packet_version",
                              "question_version", "threshold"})


class Evidence(NamedTuple):
    """What an item is asked about now. `binding` names the source, analysis and
    (for imports) preview revisions, the rule policy, the packet builder and
    question versions and the gate threshold; `digest` is the evidence
    packet's SHA-256. Anything that would change the answer belongs in it."""
    binding: Mapping[str, str]
    digest: str


@dataclass(frozen=True)
class Decision:
    """A domain's answer. `payload` is the domain's own, passed back to `adopt`."""
    gate: Gate
    first: Mapping[str, Choice]
    counts: Mapping[str, int]
    material_sha256: str
    payload: Any = None
    wiki: ReviewLibrary = field(default_factory=ReviewLibrary, repr=False, compare=False, kw_only=True)
    # On cards, keep the blind option separate from the investigated conclusion.
    # Import suggestions use review for the option shown for confirmation.
    review: str | None = None
    review_gate: Gate | None = None
    investigation: Choice | None = None


@dataclass(eq=False)
class Pending:
    case_id: int
    domain: str
    position: str
    evidence: Callable[[], "Evidence | str"]
    answer: Callable[[Any, Evidence], "Decision | str"]
    adopt: Callable[[Decision, Evidence], "str | None"]
    roles: tuple[str, ...] = ("d1-2b", "d3-nano")
    # Opaque live card identity. Never part of the evidence or the durable binding.
    review_owner: object | None = field(default=None, repr=False)
    # Only imports have a staging callback for suggestions. A card can only publish or stay open.
    suggestion_only: bool = False
    # Checked in the final transaction before calling adopt. A reason withholds permission.
    authorize: Callable[[Decision], "str | None"] | None = None
    # Names the question again under the models as they are now, when it is submitted and once the built-in check
    # of the first answers ended: that settles only when they are loaded, after questions were queued. Any other
    # change of the models makes a waiting question stale.
    rebind: Callable[[], None] | None = None
    # Set by the queue.
    snapshot: Evidence | None = field(default=None, init=False)
    binding_sha256: str | None = field(default=None, init=False)
    runtime_revision: str | None = field(default=None, init=False)
    unchecked_revision: str | None = field(default=None, init=False)
    # Both first answers of this ticket's question, kept in memory only so that an attempt cut off
    # after them (by the conversation, a large write or a source change) is asked again from the
    # review on. Never part of a receipt; gone with the ticket.
    kept_first: dict = field(default_factory=dict, init=False, repr=False)
    # Set by the queue when the user asked for this item: the run budget does not hold it back.
    asked_by_user: bool = field(default=False, init=False)

    @property
    def key(self):
        return (int(self.case_id), self.domain, self.position)


def _checked_evidence(item, value):
    """The evidence as given, frozen, or None for a reason code. A binding
    without the agreed keys is a caller error, never a silent new question."""
    if type(value) is str:
        return None
    if not (isinstance(value, Evidence) and isinstance(value.binding, Mapping)
            and all(type(k) is str and type(v) is str for k, v in value.binding.items())
            and type(value.digest) is str and len(value.digest) == 64):
        raise ValueError("decision evidence must be Evidence or a reason code")
    required = REQUIRED_BINDING | ({"preview_revision"} if item.domain == "import" else set())
    if not required <= value.binding.keys():
        raise ValueError("decision binding lacks " + ", ".join(sorted(required - value.binding.keys())))
    return Evidence(MappingProxyType(dict(value.binding)), value.digest)


def _revision(prefix, stable):
    return prefix + sha256(json.dumps(stable, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:24]


def facts_revision(facts):
    """A stable code for the models and parameters behind an answer: weights, llama.cpp release, start
    parameters and backend. Worker counts are no part of it: the review model writes with the same number on
    every computer (`model_runtime.ANSWER_THREADS`, one of the parameters) and reading does not depend on it.
    A computer on which the first answers were found to come out differently has a revision of its own."""
    stable = {key: facts[key] for key in ("parameters_sha256", "weights", "backend", "build", "answers_differ")
              if key in facts}
    return _revision("rt-", stable) if stable else None


def first_revision(facts):
    """The part behind the two first answers alone, or None where the runtime does not tell it apart. The
    review model, and a display adapter only it uses, are no part of it."""
    try:
        stable = {"parameters_sha256": facts["first_parameters_sha256"], "build": facts["build"],
                  "weights": {role: facts["weights"][role] for role in FIRST}}
        if "answers_differ" in facts:
            stable["answers_differ"] = facts["answers_differ"]
    except (KeyError, TypeError):
        return None
    return _revision("fa-", stable)


def runtime_revisions(runtime):
    """(`facts_revision` of this runtime, the same before the built-in check of the first answers found
    anything) of one reading, or None twice."""
    try:
        facts = runtime.facts()
        before = facts.get("unchecked") or {key: value for key, value in facts.items() if key != "answers_differ"}
        return facts_revision(facts), facts_revision(before)
    except Exception:
        return None, None


def runtime_revision(runtime):
    """`facts_revision` of this runtime, or None."""
    return runtime_revisions(runtime)[0]


def binding_sha256(item, evidence, revision):
    return sha256(json.dumps({"domain": item.domain, "position": item.position, "binding": dict(evidence.binding),
                              "digest": evidence.digest, "runtime": revision},
                             sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


_OUTCOMES = {"confidence_invalid": "failed", "model_error": "failed", "decision_error": "failed",
             "runtime_failed": "failed", "review_isolation_unavailable": "failed",
             "model_timeout": "failed", "model_interrupted": "failed",
             "review_timeout": "failed", "review_interrupted": "failed",
             "investigation_timeout": "failed", "investigation_interrupted": "failed",
             "investigation_unserved": "failed",
             "stale": "stale", "evidence_changed": "stale", "case_changed": "stale",
             "model_not_enabled": "not_enabled", OVER_BUDGET: "over_budget", "review_invalid": "failed",
             "run_budget_exhausted": "failed"}


def _outcome(reason):
    """One rule for every pending reason, whether a gate, a domain callback or the runtime gave it."""
    return _OUTCOMES.get(reason, "undecided"), reason


class _Refused(Exception):
    def __init__(self, reason):
        self.reason = reason


_creation = threading.Lock()
# Every live queue of this process, for writers that have no application at hand (`source_changed`).
_queues = weakref.WeakSet()
_queues_lock = threading.Lock()


class DecisionQueue:
    def __init__(self, runtime: Callable[[], Any]):
        with _queues_lock:
            _queues.add(self)
        self._runtime = runtime
        self._items: "OrderedDict[tuple, Pending]" = OrderedDict()
        self._current: Pending | None = None
        # What a cut of the running item ends: the runtime while it readies the models, then the provider.
        self._leased = None
        # Keys whose running attempt no longer counts, with the reason it ends with.
        self._cancelled: dict[tuple, str] = {}
        # One successor for a newer binding or a newly opened review card.
        self._follow: dict[tuple, tuple[Pending, bool]] = {}
        # Items that gave way to the conversation, asked again when their turn ends.
        self._again: dict[tuple, Pending] = {}
        # Model time each case's background work has taken in this run of the application.
        self._spent: dict[int, float] = {}
        self._cond = threading.Condition()
        self._thread = None
        self._closed = False

    # -- callers

    def submit(self, item: Pending, *, front: bool = False) -> bool:
        """Queue one pending decision. False when it is already queued or
        running for the same binding and authority, settled for this binding,
        or cannot be asked. A reopened card can outlive the original ticket."""
        if item.domain not in registry.DOMAINS:
            raise ValueError("unregistered decision domain")
        with self._cond:
            if self._closed or item is self._current:
                return False
            if item.key in self._items and item.review_owner is None:
                if front:
                    self._items.move_to_end(item.key, last=False)
                return False
        runtime = self._runtime()
        revision, unchecked = runtime_revisions(runtime)
        if item.rebind is not None and item.runtime_revision != revision:
            item.rebind()
        raw = item.evidence()
        evidence = _checked_evidence(item, raw)
        if evidence is None:
            # Nothing can be asked: record it against the bare position.
            outcome, reason = _outcome(raw)
            registry.record(item.case_id, item.domain, item.position,
                            binding_sha256=sha256(f"{item.domain}:{item.position}:{reason}".encode()).hexdigest(),
                            outcome=outcome, reason=reason, runtime_revision=revision)
            return False
        binding = binding_sha256(item, evidence, revision)
        settled = registry.terminal(item.case_id, item.domain, item.position, binding)
        # Work left over when a run's budget was spent is taken again by its own trigger in a later run (each
        # run has its own budget); any other failure waits for the user.
        resumed = (settled is not None and settled["reason"] == "run_budget_exhausted"
                   and self.spent(item.case_id) < RUN_BUDGET_SECONDS)
        if settled is not None and (settled["outcome"] in registry.SETTLED
                                    or settled["outcome"] == "failed" and not front and not resumed):
            return False
        with self._cond:
            provider = None
            active = self._items.get(item.key)
            if active is not None and item.review_owner is None:
                return False
            if self._current is not None and self._current.key == item.key:
                active = self._current
            waiting = self._follow.get(item.key, (None,))[0]
            # Never rebind an in-flight answer. Keep the latest new ticket's
            # own evidence, answer and write callbacks if its predecessor expires.
            if self._closed or item is active or item is waiting:
                return False
            if active is not None:
                if any(other is not None and binding == other.binding_sha256
                       and item.review_owner is other.review_owner for other in (active, waiting)):
                    return False
                item.snapshot, item.binding_sha256 = evidence, binding
                item.runtime_revision, item.unchecked_revision = revision, unchecked
                self._follow[item.key] = (item, front)
                if active is self._current and binding != active.binding_sha256:
                    # A newer question for this position: the running answer would be stale. Cut it now.
                    provider = self._cut(active, "evidence_changed")
            else:
                item.snapshot, item.binding_sha256 = evidence, binding
                item.runtime_revision, item.unchecked_revision = revision, unchecked
                self._enqueue(item, front)
        self._end(provider)
        return True

    def _cut(self, item, reason):
        """Under self._cond: end `item`'s running attempt with `reason`. Returns what to preempt (outside
        the lock), or None when the attempt has not asked for its models yet; it then ends at its next check."""
        self._cancelled.setdefault(item.key, reason)
        if self._leased is not None and self._leased[0] is item:
            return self._leased[1]
        return None

    @staticmethod
    def _end(provider):
        # Cuts the connections in flight and ends the review host's run. Never waits.
        if provider is not None:
            preempt = getattr(provider, "preempt", None)
            if preempt is not None:
                preempt()

    def _enqueue(self, item, front, *, again=False):
        self._cancelled.pop(item.key, None)
        # An item asked again after giving way keeps who asked for it; it goes first either way.
        item.asked_by_user = item.asked_by_user or (front and not again)
        self._items[item.key] = item
        if front:
            self._items.move_to_end(item.key, last=False)
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._work, daemon=True, name="decision-queue")
            self._thread.start()
        self._cond.notify_all()

    def drop_case(self, case_id):
        """Discard a case's queued items and refuse the result of its running one
        (case switched or deleted)."""
        case_id = int(case_id)
        provider = None
        with self._cond:
            for key in [key for key in self._items if key[0] == case_id]:
                del self._items[key]
            for key in [key for key in self._follow if key[0] == case_id]:
                del self._follow[key]
            for key in [key for key in self._again if key[0] == case_id]:
                del self._again[key]
            if self._current is not None and self._current.key[0] == case_id:
                provider = self._cut(self._current, "case_changed")
        self._end(provider)

    def spent(self, case_id):
        """Model time (seconds) this case's background work has taken in this run of the application."""
        with self._cond:
            return self._spent.get(int(case_id), 0.0)

    def source_changed(self, case_id):
        """A write changed this case's sources (an import committed, withdrawn or read again). The running
        attempt of this case is cut now and asked again: if its question is unchanged its first answers
        are reused, otherwise its evidence check ends it as stale. Never waits and reads nothing."""
        case_id = int(case_id)
        provider = None
        with self._cond:
            current = self._current
            if current is not None and current.key[0] == case_id and current.key not in self._cancelled:
                provider = self._cut(current, "source_changed")
                self._again[current.key] = current
        self._end(provider)

    def state(self, case_id):
        """Runtime state for the status route: whether this case has work queued
        or running, at which positions, and what it waits for ("conversation": the
        foreground conversation has the review model; "write": a large write holds the
        models' memory; None: it is being worked on, or nothing is pending)."""
        case_id = int(case_id)
        with self._cond:
            items = [item for item in self._items.values() if item.key[0] == case_id]
            if self._current is not None and self._current.key[0] == case_id:
                items.insert(0, self._current)
        waiting = None
        if items:
            wait = getattr(self._runtime(), "background_wait", None)
            waiting = wait() if wait is not None else None
            waiting = waiting if waiting in ("conversation", "write") else None
        return {"busy": bool(items), "waiting": waiting,
                "pending": [{"domain": item.domain, "position": item.position} for item in items]}

    def wait_idle(self, timeout):
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._items or self._current is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(remaining)
        return True

    def close(self):
        with self._cond:
            self._closed = True
            self._items.clear()
            self._follow.clear()
            self._again.clear()
            provider = None
            if self._current is not None:
                provider = self._cut(self._current, "case_changed")
            self._cond.notify_all()
        self._end(provider)

    # -- worker

    def _next(self):
        with self._cond:
            while not self._items and not self._closed:
                self._cond.wait()
            if self._closed:
                return None
            _, item = self._items.popitem(last=False)
            self._current = item
            return item

    def _work(self):
        while (item := self._next()) is not None:
            try:
                self._run(item)
            except Exception as error:
                # A domain callback failed. Keep the queue alive; the item stays
                # pending at its original control and is asked again on demand.
                # Only the type is logged: a message can carry original values.
                _log.error("2+1 decision failed: %s", type(error).__name__)
                try:
                    self._record(item, "failed", "decision_error")
                except Exception as failure:
                    _log.error("2+1 receipt failed: %s", type(failure).__name__)
            finally:
                with self._cond:
                    # A source change cuts an attempt to ask it again (in _again); any other cut ends it.
                    cancelled = self._cancelled.pop(item.key, None) not in (None, "source_changed")
                    self._current = None
                    self._leased = None
                    again = self._again.pop(item.key, None)
                    if (follow := self._follow.pop(item.key, None)) is not None and not self._closed:
                        self._enqueue(*follow)
                    elif again is not None and not self._closed and not cancelled:
                        # A newer question for the same position (above) replaces the interrupted one.
                        self._enqueue(again, True, again=True)
                    self._cond.notify_all()

    def _cancelled_now(self, item):
        with self._cond:
            return self._closed or item.key in self._cancelled

    def _cut_reason(self, item):
        """Why the running attempt was cut, or None."""
        with self._cond:
            return "case_changed" if self._closed else self._cancelled.get(item.key)

    def _ended_by(self, item, cut, revision=None):
        """A cut attempt: a source change asks it again (no receipt); a closed case or a newer question
        ends it as stale, never as a failure."""
        if cut == "source_changed":
            return None
        return self._record(item, *_outcome(cut), revision=revision)

    def _record(self, item, outcome, reason, decision=None, revision=None):
        # An attempt with a receipt is over: only one that was cut and is asked again reuses its first answers.
        item.kept_first.clear()
        registry.record(item.case_id, item.domain, item.position, binding_sha256=item.binding_sha256,
                        outcome=outcome, reason=reason,
                        gate_passed=None if decision is None else (decision.review_gate or decision.gate).passed,
                        counts=None if decision is None else decision.counts,
                        material_sha256=None if decision is None else decision.material_sha256,
                        runtime_revision=revision)

    def _blocked(self):
        """The foreground conversation is using the review model or has only just ended, or a large
        write holds the models' memory."""
        blocked = getattr(self._runtime(), "background_blocked", None)
        return blocked is not None and blocked()

    def _gave_way(self, runtime, item, reason):
        """Whether this attempt ended only because the conversation took the model, or the built-in check of
        the first answers came first. Asked once per attempt."""
        taken = getattr(runtime, "take_preempted", None)
        if taken is None or not taken() or reason not in _YIELDED:
            return False
        with self._cond:
            self._again[item.key] = item
        return True

    def _rebound(self, item, revision):
        """Whether `item`, bound before the built-in check ended, is still to be asked under what it found."""
        item.rebind()
        raw = item.evidence()
        evidence = _checked_evidence(item, raw)
        if evidence is None:
            self._record(item, *_outcome(raw), revision=revision)
            return False
        item.snapshot, item.runtime_revision = evidence, revision
        item.binding_sha256 = binding_sha256(item, evidence, revision)
        settled = registry.terminal(item.case_id, item.domain, item.position, item.binding_sha256)
        return settled is None or settled["outcome"] not in registry.SETTLED

    def _run(self, item):
        if item.review_owner is not None:
            # The earlier card may have finished before revocation reached
            # the server. Its settled outcome also settles this same question.
            prior = registry.terminal(item.case_id, item.domain, item.position, item.binding_sha256)
            if prior and prior["outcome"] in registry.SETTLED:
                return
        while (db._busy or self._blocked()) and not self._cancelled_now(item):
            time.sleep(_YIELD_SECONDS)
        if (cut := self._cut_reason(item)) is not None:
            return self._ended_by(item, cut)
        runtime = self._runtime()
        revision, unchecked = runtime_revisions(runtime)
        status = runtime.status()
        if status.get("state") != "ready":
            return self._record(item, "not_enabled", "model_not_enabled", revision=revision)
        if (revision != item.runtime_revision and item.rebind is not None
                and unchecked == item.unchecked_revision and not self._rebound(item, revision)):
            return
        # A question that changed while queued does not take the models.
        if binding_sha256(item, item.snapshot, revision) != item.binding_sha256 or item.evidence() != item.snapshot:
            return self._record(item, "stale", "evidence_changed", revision=revision)
        if not item.asked_by_user and self.spent(item.case_id) >= RUN_BUDGET_SECONDS:
            return self._record(item, "failed", "run_budget_exhausted", revision=revision)
        # One lease per item: the provider's time limit starts when its models are ready.
        provider = None
        try:
            # Asked again after both first answers: from the review on, so only the review model loads.
            roles = (_RECHECK,) if item.kept_first else item.roles
            with self._cond:
                self._leased = (item, runtime)
            with runtime.lease(roles) as provider:
                from ..official_review_gateway import OfficialReviewProvider
                if isinstance(provider, OfficialReviewProvider):
                    provider.begin_decision()
                with self._cond:
                    self._leased = (item, provider)
                    cut = item.key in self._cancelled or self._closed
                if cut:
                    # Cut before the lease was published: end it the same way.
                    self._end(provider)
                began = time.monotonic()
                try:
                    with keeping_first_answers(item.kept_first, revision):
                        decision = item.answer(provider, item.snapshot)
                finally:
                    with self._cond:
                        self._leased = None
                        if not item.asked_by_user:
                            key = int(item.case_id)
                            self._spent[key] = self._spent.get(key, 0.0) + time.monotonic() - began
        except (ProviderError, TimeoutError, InterruptedError) as error:
            if (cut := self._cut_reason(item)) is not None:
                return self._ended_by(item, cut, revision)
            reason = getattr(error, "reason", None)
            # The native loopback provider signals its deadline with this fixed
            # exception, not a structured stage. Never store the exception text.
            deadline = getattr(provider, "deadline", None)
            if (isinstance(error, TimeoutError) or error.args == ("model deadline reached",)
                    or error.args == ("model transport or response failed",) and deadline is not None
                    and time.monotonic() >= deadline):
                reason = "model_timeout"
            elif isinstance(error, InterruptedError) or error.args == ("model lease ended",):
                reason = "model_interrupted"
            elif error.args == ("model input too large",):
                reason = OVER_BUDGET
            if reason in _NOT_ENABLED:
                return self._record(item, "not_enabled", "model_not_enabled", revision=revision)
            reason = reason if reason in _OUTCOMES else "model_error"
            if self._gave_way(runtime, item, reason):
                return
            return self._record(item, *_outcome(reason), revision=revision)
        if (cut := self._cut_reason(item)) is not None:
            # Whatever it ended with, it ended because it was cut: no answer and no failure.
            return self._ended_by(item, cut, revision)
        # Startup may have fallen back to CPU during a lazy review load.
        # No answer crosses that boundary under the old calibration.
        actual = runtime_revision(runtime)
        if actual != revision:
            return self._record(item, "stale", "evidence_changed", revision=actual)
        if isinstance(decision, str):
            outcome, reason = _outcome(decision)
            return self._record(item, outcome, reason, revision=revision)
        if not isinstance(decision, Decision) or set(decision.first) != set(FIRST):
            raise ValueError("decision answer must be a Decision with both first answers")
        gate = decision.review_gate or decision.gate
        # A historical blind tally is never a publication grant. Import staging
        # has its own confirmation-only path and cannot publish card decisions.
        if (decision.review_gate is not None and gate.passed and not item.suggestion_only
                and (not isinstance(gate, Gate) or decision.investigation is None
                     or decision.investigation.choice != gate.choice or item.authorize is None)):
            gate = Gate(False, None, "review_evidence_missing")
            decision = replace(decision, review_gate=gate)
        if not gate.passed:
            if self._gave_way(runtime, item, gate.reason):
                return
            outcome, reason = _outcome(gate.reason)
            return self._record(item, outcome, reason, decision, revision)
        # Adoption and its receipt commit together, or neither does. A refusal
        # rolls back whatever the domain wrote before refusing. An adoption may rebuild the whole case: it
        # borrows write headroom first, outside the transaction, and a large case asks the models to make
        # way, which never waits for anything (this item's lease has already ended).
        from .. import tracing
        try:
            with (decision.wiki.lock(), db.case_headroom("decision_adopt", item.case_id),
                  tracing.following(item.case_id) if item.domain == "pair" else contextlib.nullcontext(),
                  db.case_transaction(item.case_id)):
                if (cut := self._cut_reason(item)) is not None:
                    raise _Refused(cut)
                if not decision.wiki.valid_for(item.case_id):
                    raise _Refused("stale")
                if item.evidence() != item.snapshot:
                    raise _Refused("evidence_changed")
                refused = item.authorize(decision) if item.authorize is not None else None
                if refused is not None and refused != SUGGESTION_ONLY:
                    raise _Refused(refused)
                if refused == SUGGESTION_ONLY or (item.suggestion_only and item.domain != "import"):
                    return self._record(item, "undecided", SUGGESTION_ONLY, decision, revision)
                refused = item.adopt(decision, item.snapshot)
                if refused is not None:
                    raise _Refused(refused)
                self._record(item, "suggested" if item.suggestion_only else "adopted", None, decision, revision)
        except _Refused as refusal:
            if refusal.reason == "source_changed":
                return None  # asked again
            outcome, reason = _outcome(refusal.reason)
            self._record(item, outcome, reason, decision, revision)

def for_app(app):
    """The application's queue, reading its model runtime on each item."""
    with _creation:
        queue = getattr(app.state, "decision_queue", None)
        if queue is None:
            queue = app.state.decision_queue = DecisionQueue(
                lambda: getattr(app.state, "model_runtime", None) or _ABSENT)
        return queue


def source_changed(case_id):
    """For a writer, after its transaction has committed: this case's sources changed (an import written,
    withdrawn or read again). The running decision of the case is cut and asked again (`DecisionQueue.
    source_changed`). Never waits, reads nothing and may be called from any thread.

    Inside a transaction nothing is committed yet, and it may still roll back: then this does nothing, and
    the owner of that transaction says so once it has committed."""
    if getattr(db._transaction_state, "depth", 0):
        return
    with _queues_lock:
        queues = list(_queues)
    for queue in queues:
        queue.source_changed(case_id)


class _Absent:
    def status(self):
        return {"state": "unavailable", "reason": "runtime_absent"}

    def facts(self):
        return {}

    def lease(self, roles):
        raise ProviderError("runtime_absent")


_ABSENT = _Absent()
