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

A case's undecided positions reach the queue without the user opening them
(`feed`): each domain lists its own (`register_feed`), and the worker builds
the question of the next one only when nothing else is waiting, so a large case
neither fills memory nor holds up a question the user asks. A domain whose write calculates the whole
case has its answers kept until no question of the case is left or they fill one call (`TOGETHER`), and written with one calculation
(`Together`); a question the user asks meanwhile waits for it, a write of the user's ends it. A background item that
already holds the models is not cut for the user's; one still at its originals makes way.
"""
from collections import OrderedDict, deque
import contextlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
import functools
import itertools
from hashlib import sha256
import json
import logging
import threading
import time
from types import MappingProxyType
import weakref
from typing import Any, NamedTuple

from ... import account_identity, case_derivation, db, foreground
from ..desktop_model_trial import _RECHECK, Choice, ProviderError, keeping_first_answers
from . import registry
from .gates import FIRST, Gate
from .knowledge_review import ReviewLibrary


_log = logging.getLogger(__name__)
# The busy flag is set by bulk imports; the queue yields to them between items.
_YIELD_SECONDS = 0.2
# The model time after which one case's background work goes behind every other case's, in one run of the
# application. Nothing is left unasked for it: with no other case waiting, the work simply goes on. An item
# asked by the user neither waits for it nor counts. Only time inside a model lease counts.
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


# How often a feed looks again whether the models have become available.
_HELD_SECONDS = 30
# How often one item is left for later because the models did not start, in one run of the application.
_STARTS = 3


class Feed(NamedTuple):
    """How one domain's undecided positions reach the queue without a card. `pending(case_id, canvas_id)` lists
    them in the order to ask, those on the canvas last read first (None: none was read); it reads the stored
    state only, never an original. It need not look at receipts and must not drop a position for one: a
    receipt holds for the question it was given for, and only `submit` can tell whether that is still the question,
    and that an attempt the models never answered is asked again. `ask(app, case_id, position)` builds one
    question and submits it before it returns, or records why it cannot be asked. `questions()` names the
    question versions it asks under now, as its bindings and the calibration table do."""
    pending: Callable[[int, "int | None"], "list[str]"]
    ask: Callable[[Any, int, str], Any]
    questions: Callable[[], "tuple[str, ...]"]
    # `shown(case_id, position)`: the positions a canvas marks while this one is asked, where the question stands for
    # others. Called under the queue's lock: it reads no database and answers from what `pending` has listed.
    shown: "Callable[[int, str], tuple[str, ...]] | None" = None


@dataclass(eq=False)
class _Listing:
    """One request to feed a case. A newer request, or the end of the case, puts another in its place: what was
    listed or built for this one then no longer counts."""
    domains: "list[str] | None" = None  # Those whose answers can be written back here; None until looked up.
    positions: "deque | None" = None    # None until listed.


_feeds: dict[str, Feed] = {}


def _writes(entry):
    """Whether an answer under this entry changes anything: a card or a trace step takes no suggestion."""
    return entry.action == "write" or entry.domain == "import"


def _calibrated(domain):
    """Whether the table holds anything for the domain at all. Reads neither the models nor the database."""
    from . import calibration
    return any(entry.domain == domain and _writes(entry) for entry in calibration.ENTRIES)


def _measured(domain, runtime):
    """Whether an answer of the domain can be written back under the models and the questions in use. Where none
    can, its positions stay as they are shown, and no model is started for them unasked. None while the runtime
    cannot say what it runs."""
    from . import calibration
    from .review import REVIEW_VERSION
    if not _calibrated(domain):
        return False
    model = calibration.model_revision(runtime, REVIEW_VERSION)
    if model is None:
        return None
    return any(_writes(entry) and not calibration.paused(entry) for question in _feeds[domain].questions()
               for entry in calibration.unit_entries(domain, question, model))


def held_back(case_id, domain):
    """Why nothing of this domain is asked or written about the case now, else None: it waits to be derived, or its books
    are not compared, and copies of one book stand there as payments of their own ("pending"), or that broke off
    ("memory", "failed"). The end of either feeds the case again (`feed`). What a column of a new file means does not
    depend on the books: such a question goes on, as the import that waits for it does."""
    return case_derivation.reason(case_id) or (account_identity.unread(case_id) if domain != "import" else None)


def _waits(case_id, domain):
    return held_back(case_id, domain) is not None


def _opened_card(item, front):
    """Whether the user has this question's card open: it is asked once the books are compared (`_later`)."""
    return front and item.review_owner is not None and item.domain != "import"


def register_feed(domain, pending, ask, questions, shown=None):
    """A domain's own feed, registered when its module loads. Domains are listed in `registry.DOMAINS` order."""
    if domain not in registry.DOMAINS:
        raise ValueError("unregistered decision domain")
    _feeds[domain] = Feed(pending, ask, questions, shown)


def shown(case_id, domain, position):
    """Where a question at work is displayed: at its own position, or where its domain says. A hint only: it never
    breaks the read that asks for it."""
    feed = _feeds.get(domain)
    try:
        places = feed.shown(case_id, position) if feed is not None and feed.shown is not None else ()
    except Exception as error:
        _log.error("2+1 display failed: %s", type(error).__name__)
        places = ()
    return places or (position,)


def _load_domains():
    """The domains register their feeds when loaded. Not loaded while no answer of theirs could be written back:
    loading them takes a moment, and it is a canvas that is being read."""
    if _calibrated("pair") or _calibrated("trace"):
        from . import number_question, trace_route  # noqa: F401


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
    # What the domain settles from the originals before any model is taken: None goes on to the models, a reason
    # code ends the item, and a `Decision` is the program's own answer, without first answers, written as any other
    # (`together` only). Runs without a lease or a database lock, outside the run budget, possibly for minutes.
    # It is handed `stop`, to be looked at often: once true, whatever it returns is discarded. It should keep what
    # it has read, since an item that only made way for one the user asked is run again from here.
    before: Callable[[Callable[[], bool]], "Decision | str | None"] | None = None
    # Names the question again under the models as they are now, when it is submitted and once the built-in check
    # of the first answers ended: that settles only when they are loaded, after questions were queued. Any other
    # change of the models makes a waiting question stale.
    rebind: Callable[[], None] | None = None
    # For a domain whose write calculates the whole case: such answers are kept until no question of the case is left or they fill one call, and
    # are written with one calculation (`DecisionQueue._write_together`). `adopt` is not called then.
    together: "Together | None" = None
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


class Together(NamedTuple):
    """How a domain writes several answers of one case at once."""
    # What this answer writes, read again inside the transaction: anything but a reason code, which withholds it.
    check: Callable[[Decision], Any]
    # (case, a function per answer that gives what its check gave, or None; receipts) -> writes them in a transaction of
    # its own. `receipts({"written": [a value, or None where it was not written], ...})` is called before the commit.
    # Raises `foreground.GaveWay` where the user waited for it: nothing is written then. With `to_the_end` it does not
    # give way.
    write: Callable[..., Any]
    # How many records or payments this answer writes, counted towards the most of one call (`TOGETHER`).
    size: Callable[[Decision], int] = lambda decision: 1


# The most one call of `Together.write` takes, unless its first answer alone is larger. Measured on the large case
# (2026-12-27): 50 payments in one call took 28 minutes, one took 17. More was not measured, and all of it is done
# again each time the call gives way to the user.
TOGETHER = 50


class _Release:
    """A lock already taken, given back by `contextlib.closing`."""
    def __init__(self, lock):
        self.close = lock.release


class _Tries:
    """How the write of one case's kept answers went so far."""
    def __init__(self):
        self.gave, self.since = 0, 0.0  # how often it gave way to the user, and when last
        self.alone = False  # it failed and no answer could be named for it: they are written one at a time

    def waits(self):
        from ..upgrade_reread import RETRY_AFTER, RETRY_LIMIT

        return bool(self.gave) and (foreground.idle_for() < RETRY_AFTER[min(self.gave, len(RETRY_AFTER)) - 1]
                                    and time.monotonic() - self.since < RETRY_LIMIT)

    def to_the_end(self):
        from ..upgrade_reread import RETRY_AFTER

        return self.gave >= len(RETRY_AFTER)


class _Ready(NamedTuple):
    item: Pending
    decision: Decision
    revision: str
    size: int  # `Together.size`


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


def reviewed_under(runtime, revision):
    """Whether every start the review model served the latest lease on is the one `revision` stands for. A split
    that changed and changed back inside one review leaves the same revision before and after it."""
    facts = getattr(runtime, "review_facts", None)
    return facts is None or all(facts_revision(one) == revision for one in facts())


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


def _settled_for(item, receipt, *, explicit):
    """A failed extra column review can be resumed from the same cell only.

    Both first answers declined to select a field. No offer was issued.
    Never reopen a completed refusal, an existing suggestion or a booking.
    """
    if explicit and item.suggestion_only and registry.unfinished_column_review(
            item.domain, receipt["outcome"], receipt["reason"], receipt["counts"].get("review_pending")):
        return False
    return receipt["outcome"] in registry.SETTLED


class _Refused(Exception):
    def __init__(self, reason):
        self.reason = reason


# What the worker is handed when only a case's listed positions are left to ask.
_FEED = object()
_creation = threading.Lock()
# Every live queue of this process, for writers that have no application at hand (`source_changed`).
_queues = weakref.WeakSet()
_queues_lock = threading.Lock()


class DecisionQueue:
    def __init__(self, runtime: Callable[[], Any], app=None):
        with _queues_lock:
            _queues.add(self)
        self._runtime = runtime
        self._app = app
        # Per case, the positions still to be asked, the case fed last first.
        self._feeding: "OrderedDict[int, _Listing]" = OrderedDict()
        # The position whose question is being built and the request it belongs to, and the cases waiting for the
        # models to be available.
        self._asking: tuple[int, str, str] | None = None
        self._asking_for: _Listing | None = None
        self._held: set[int] = set()
        # The domains last found to have nothing to write back.
        self._idle: set[str] = set()
        # How often the models could not be started for a background item.
        self._unstarted: dict[tuple, int] = {}
        # What each case was last opened with (`opened`).
        self._opened: dict[int, tuple] = {}
        self._items: "OrderedDict[tuple, Pending]" = OrderedDict()
        # Questions of cards opened while the books of their case are compared: asked once that has ended.
        self._later: dict[tuple, Pending] = {}
        self._current: Pending | None = None
        # What a cut of the running item ends: the runtime while it readies the models, then the provider.
        self._leased = None
        # Keys whose running attempt no longer counts, with the reason it ends with.
        self._cancelled: dict[tuple, str] = {}
        # One successor for a newer binding or a newly opened review card.
        self._follow: dict[tuple, tuple[Pending, bool]] = {}
        # Items that gave way to the conversation, asked again when their turn ends.
        self._again: dict[tuple, Pending] = {}
        # Per case, the answers waiting to be written together, and how that went so far.
        self._ready: "OrderedDict[int, list[_Ready]]" = OrderedDict()
        self._tries: dict[int, _Tries] = {}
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
        # What a domain's own feed builds is never the user's, whichever way it submits it.
        feeding = self._asking_for if threading.current_thread() is self._thread else None
        front = front and feeding is None
        if (held := held_back(item.case_id, item.domain)) is not None and not (held == "pending" and _opened_card(item, front)):
            return False
        with self._cond:
            if self._closed or item is self._current:
                return False
            if (queued := self._items.get(item.key)) is not None and item.review_owner is None:
                if front:
                    queued.asked_by_user = True
                    self._items.move_to_end(item.key, last=False)
                    self._wake()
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
        if settled is not None and (_settled_for(item, settled, explicit=front) or settled["outcome"] == "failed"
                                    and not front and not self._left_over(item, settled["reason"])):
            return False
        with self._cond:
            provider = None
            if feeding is not None and self._feeding.get(int(item.case_id)) is not feeding:
                return False  # The case changed or ended while the question was being built.
            active = self._items.get(item.key)
            if active is not None and front and item.review_owner is not None and active.review_owner is None:
                # The user opened what the background had only queued: the card takes its place.
                del self._items[item.key]
                self._follow.pop(item.key, None)
                active = None
            if active is not None and item.review_owner is None:
                return False
            if self._current is not None and self._current.key == item.key:
                active = self._current
            waiting = self._follow.get(item.key, (None,))[0]
            # Never rebind an in-flight answer. Keep the latest new ticket's
            # own evidence, answer and write callbacks if its predecessor expires.
            if self._closed or item is active or item is waiting:
                return False
            if (kept := next((one for one in self._ready.get(item.key[0], ()) if one.item.key == item.key), None)) is not None:
                if kept.item.binding_sha256 == binding and item.review_owner is None:
                    return False  # Answered, and about to be written.
                self._forget_ready(item.key[0], kept)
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

    def _forget_ready(self, case_id, kept=None):
        """Under self._cond: drop one kept answer of the case, or all of them."""
        left = [one for one in self._ready.get(case_id, ()) if kept is not None and one is not kept]
        if left:
            self._ready[case_id] = left
        else:
            self._ready.pop(case_id, None)
            self._tries.pop(case_id, None)

    def _left_over(self, item, reason):
        """Whether a failed receipt says nothing about the question itself, so that the background asks it again."""
        with self._cond:
            return reason == "run_budget_exhausted" or (
                reason == "runtime_failed" and self._unstarted.get(item.key, 0) <= _STARTS)

    def opened(self, case_id, canvas_id, state):
        """This canvas of the case was read. `state` is its analysis revision and which records are on it: tracing
        puts more there without a new revision. The first read of a state feeds the case, also while an earlier
        one is still being listed; a repeated one only puts what is left of it first."""
        case_id, seen = int(case_id), (int(canvas_id), state)
        with self._cond:
            if self._opened.get(case_id) == seen:
                if case_id in self._feeding:
                    self._feeding.move_to_end(case_id, last=False)
                return
            self._opened[case_id] = seen
        self.feed(case_id)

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
        self._wake()

    def _wake(self):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._work, daemon=True, name="decision-queue")
            self._thread.start()
        self._cond.notify_all()

    def feed(self, case_id):
        """Have this case's undecided positions asked in the background, before those of a case fed earlier.
        Listed anew each time, so a repeated call only refreshes the order. Never waits and reads nothing."""
        case_id = int(case_id)
        self._release(case_id)
        if case_derivation.waits(case_id):
            return  # fed once it is derived
        if not any(map(_calibrated, tuple(_feeds))) or self._runtime() is _ABSENT:
            return
        with self._cond:
            if self._closed:
                return
            self._held.discard(case_id)
            self._feeding[case_id] = _Listing()
            self._feeding.move_to_end(case_id, last=False)
            self._wake()

    def _release(self, case_id):
        """Ask the questions of open cards that waited for the case's books; `_run` puts back what still waits."""
        with self._cond:
            if not self._closed:
                for key in [key for key in self._later if key[0] == case_id]:
                    item = self._later.pop(key)
                    if key not in self._items:
                        self._enqueue(item, True)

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
            for key in [key for key in self._later if key[0] == case_id]:
                del self._later[key]
            for key in [key for key in self._again if key[0] == case_id]:
                del self._again[key]
            self._forget_ready(case_id)
            self._feeding.pop(case_id, None)
            self._held.discard(case_id)
            self._opened.pop(case_id, None)
            for key in [key for key in self._unstarted if key[0] == case_id]:
                del self._unstarted[key]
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
            self._forget_ready(case_id)
            current = self._current
            if current is not None and current.key[0] == case_id and current.key not in self._cancelled:
                provider = self._cut(current, "source_changed")
                self._again[current.key] = current
        self._end(provider)
        self.feed(case_id)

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
            items += [item for key, item in self._later.items() if key[0] == case_id]
            pending = [(item.domain, item.position) for item in [*items, *(one.item for one in self._ready.get(case_id, ()))]]
            fed = self._feeding.get(case_id)
            # Built for a list since put aside, it counts for nothing, and the new list has it again if it is still open.
            if self._asking is not None and fed is not None and self._asking_for is fed:
                pending.append(self._asking[1:])
            pending = list(dict.fromkeys([*pending, *(fed.positions if fed is not None and fed.positions else ())]))
            pending = list(dict.fromkeys((domain, place) for domain, position in pending for place in shown(case_id, domain, position)))
            listing = fed is not None and fed.positions is None and bool({"pair", "trace"} & {*_feeds} - self._idle)
        waiting = None
        if pending:
            wait = getattr(self._runtime(), "background_wait", None)
            waiting = wait() if wait is not None else None
            waiting = waiting if waiting in ("conversation", "write") else None
        # Set before the read that fed the case returns, so a client that has just read the canvas looks again
        # for the positions.
        listing = listing and self._runtime().status().get("state") == "ready"
        return {"busy": bool(pending) or listing, "listing": listing, "waiting": waiting,
                "pending": [{"domain": domain, "position": position} for domain, position in pending]}

    def wait_idle(self, timeout):
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._items or self._current is not None or self._feeding or self._asking is not None or self._ready:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(remaining)
        return True

    def close(self):
        with self._cond:
            self._closed = True
            self._items.clear()
            self._ready.clear()
            self._follow.clear()
            self._later.clear()
            self._again.clear()
            self._feeding.clear()
            self._held.clear()
            provider = None
            if self._current is not None:
                provider = self._cut(self._current, "case_changed")
            self._cond.notify_all()
        self._end(provider)

    # -- worker

    def _over_budget(self, case_id):
        return self._spent.get(case_id, 0.0) >= RUN_BUDGET_SECONDS

    def _next(self):
        """The next item; None once closed; `_FEED` when only positions still to be asked are left; the number of a case
        whose answers are to be written now."""
        with self._cond:
            waited = time.monotonic()
            while not self._closed and (due := self._due()) is None and not self._items and not self._feeding:
                self._cond.wait(_YIELD_SECONDS if self._ready else _HELD_SECONDS if self._held else None)
                if self._held and time.monotonic() - waited >= _HELD_SECONDS:
                    # The models may have been installed since: list the waiting cases again.
                    self._feeding.update((case_id, _Listing()) for case_id in self._held)
                    self._held.clear()
            if self._closed:
                return None
            if due is not None:
                return due
            if not self._items:
                return _FEED
            item = next((item for item in self._items.values()
                         if item.asked_by_user or not self._over_budget(item.key[0])), None)
            if item is None:
                # Only cases past their share are queued: a fed case within its own goes first.
                if any(not self._over_budget(case_id) for case_id in self._feeding):
                    return _FEED
                item = next(iter(self._items.values()))
            del self._items[item.key]
            self._current = item
            return item

    def _due(self):
        """Under self._cond: the case whose kept answers are written now. None of its questions is left or they fill one
        call, the user asks nothing else, and nobody waits for the write lock it would hold for minutes. A full call does not
        wait for the other questions: its write changes the case, and every answer kept beyond it would be asked again."""
        if not self._ready or any(item.asked_by_user for item in self._items.values()):
            return None
        asked = {*self._feeding, *(key[0] for key in self._items)}
        case_id = next((case_id for case_id, kept in self._ready.items() if (case_id not in asked or sum(one.size for one in kept) >= TOGETHER)
                        and not self._tries[case_id].waits()), None)
        return None if case_id is None or db._busy or foreground.busy() else case_id

    def _write_together(self, case_id):
        """Write the case's kept answers with one calculation, each with its own receipt, and all of it in one transaction."""
        with self._cond:
            ready, tries = list(self._ready.get(case_id, ())), self._tries.get(case_id)
        if not ready:
            return
        if tries.alone:
            ready = ready[:1]
        else:
            ready = ready[:max(1, sum(size <= TOGETHER for size in itertools.accumulate(one.size for one in ready)))]
        refused, looking, wrote = {}, [], False

        def checked(at, one):
            item, decision = one.item, one.decision
            with self._cond:
                if not any(kept.item is item for kept in self._ready.get(case_id, ())):
                    refused[at] = None  # Dropped meanwhile, with its case or for a newer question: no receipt.
                    return None
            looking[:] = [ready[at]]
            # The library's lock is not waited for under the writer (`ReviewLibrary.lock`), nor kept for the calculation.
            library = contextlib.nullcontext() if (grant := decision.wiki.grant) is None else grant.publication_lock
            if grant is not None:
                if not library.acquire(blocking=False):
                    raise foreground.GaveWay  # A page is using it.
                library = contextlib.closing(_Release(library))
            with library:
                found = self._withheld(item, decision) or item.together.check(decision)
            looking.clear()
            if type(found) is str:
                refused[at] = found
                return None
            return found

        stored = []

        def receipts(result):
            stored[:] = result["written"]
            # An answer that held and was not written: another one took its record, and it is asked again as the case is
            # then. Where none was written the case stays as it is, and so would the refusal.
            unwritten = "evidence_changed" if any(result["written"]) else "proof_failed"
            for at, (one, written) in enumerate(zip(ready, result["written"], strict=True)):
                if written is not None:
                    self._record(one.item, "adopted", None, one.decision, one.revision)
                elif (reason := refused.get(at, unwritten)) is not None:
                    self._record(one.item, *_outcome(reason), one.decision, one.revision)
        done = ready
        try:
            for one in ready:
                one.decision.wiki.wait()  # before the memory loan, which imports need too
            ready[0].item.together.write(case_id, [functools.partial(checked, at, one) for at, one in enumerate(ready)], receipts,
                                         to_the_end=tries.to_the_end())
            wrote = any(value is not None for value in stored)
        except foreground.GaveWay:
            done = []
            tries.gave, tries.since = tries.gave + 1, time.monotonic()
        except Exception as error:
            # Nothing is written. The answer that was being looked at fails alone, the others are tried again.
            _log.error("2+1 write failed: %s", type(error).__name__)
            done = looking or (ready if len(ready) == 1 else [])
            # Once the one that breaks the write is found, the rest are written together again.
            tries.alone = not done
            for one in done:
                self._record(one.item, "failed", "decision_error", one.decision, one.revision)
        finally:
            with self._cond:
                for one in done:
                    self._forget_ready(case_id, one)
                # The write changed the case. What is left of it, kept or not yet asked, belongs to the case as it was:
                # its questions are listed anew.
                again = wrote and (case_id in self._ready or case_id in self._feeding or any(key[0] == case_id for key in self._items))
                if again:
                    self._forget_ready(case_id)
                    self._feeding[case_id] = _Listing()
                self._cond.notify_all()

    def _feed_next(self):
        """List the first case's positions, or build the question of its next one. One step, so an item the
        user asked for in the meantime goes first."""
        ready = self._runtime().status().get("state") == "ready"
        with self._cond:
            if self._closed or not self._feeding:
                return
            if not ready:
                # What is left shows its yellow dot until the models are available.
                self._held.update(self._feeding)
                self._feeding.clear()
                return self._cond.notify_all()
            case_id = min(self._feeding, key=self._over_budget)
            fed, canvas_id = self._feeding[case_id], self._opened.get(case_id, (None,))[0]
        if fed.domains is None:
            # Looked up whatever the conversation or a write is doing: a case with nothing to ask does not read as busy.
            return self._look_up(case_id, fed)
        if db._busy or self._blocked():
            return time.sleep(_YIELD_SECONDS)
        if fed.positions is None:
            listed = deque()
            for domain in fed.domains:
                if _waits(case_id, domain):
                    continue  # fed again once its books are compared
                try:
                    listed.extend((domain, position) for position in _feeds[domain].pending(case_id, canvas_id))
                except Exception as error:
                    _log.error("2+1 feed failed: %s", type(error).__name__)
            with self._cond:
                fed.positions = listed  # Of no effect where the case was fed again meanwhile: that request lists anew.
            return
        with self._cond:
            if self._feeding.get(case_id) is not fed:
                return
            if not fed.positions:
                del self._feeding[case_id]
                return self._cond.notify_all()
            _, domain, position = self._asking = (case_id, *fed.positions.popleft())
            self._asking_for = fed
        try:
            _feeds[domain].ask(self._app, case_id, position)
        except Exception as error:
            _log.error("2+1 question failed: %s", type(error).__name__)
            try:
                registry.record(case_id, domain, position, outcome="failed", reason="decision_error",
                                binding_sha256=sha256(f"{domain}:{position}:decision_error".encode()).hexdigest())
            except Exception as failure:
                _log.error("2+1 receipt failed: %s", type(failure).__name__)
        finally:
            with self._cond:
                self._asking = self._asking_for = None
                self._cond.notify_all()

    def _look_up(self, case_id, fed):
        """Which domains' answers can be written back here, before anything of the case is listed."""
        found, idle, unknown = [], set(), False
        for domain in registry.DOMAINS:
            if domain in _feeds:
                measured = False
                try:
                    measured = _measured(domain, self._runtime())
                except Exception as error:
                    _log.error("2+1 feed failed: %s", type(error).__name__)
                unknown = unknown or measured is None
                if measured:
                    found.append(domain)
                elif measured is not None:
                    idle.add(domain)
        with self._cond:
            self._idle = idle
            if self._feeding.get(case_id) is fed:
                fed.domains = found
                if not found:
                    del self._feeding[case_id]
                    if unknown:
                        self._held.add(case_id)  # Looked at again later.
                self._cond.notify_all()

    def _not_started(self, item):
        """Whether an item the models could not be started for is left for later without a word. The user's own is
        told of, and asked again later all the same; one that fails time after time is ended."""
        with self._cond:
            self._unstarted[item.key] = self._unstarted.get(item.key, 0) + 1
            if self._unstarted[item.key] > _STARTS:
                return False
            if any(map(_calibrated, tuple(_feeds))):
                self._held.add(int(item.case_id))
            return not item.asked_by_user

    def _work(self):
        while (item := self._next()) is not None:
            if item is _FEED:
                try:
                    self._feed_next()
                except Exception as error:
                    _log.error("2+1 feed failed: %s", type(error).__name__)
                    time.sleep(_YIELD_SECONDS)
                continue
            if type(item) is int:
                try:
                    self._write_together(item)
                except Exception as error:
                    _log.error("2+1 receipt failed: %s", type(error).__name__)
                continue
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

    def _withheld(self, item, decision):
        """Why this answer may not be written, looked at in the transaction that would write it, or None."""
        if (cut := self._cut_reason(item)) is not None:
            return cut
        if _waits(item.case_id, item.domain):
            return "stale"
        if not decision.wiki.valid_for(item.case_id):
            return "stale"
        if item.evidence() != item.snapshot:
            return "evidence_changed"
        return item.authorize(decision) if item.authorize is not None else None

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

    def _made_way(self, item):
        """Whether the user has asked something else while a background item is still at its originals."""
        with self._cond:
            return not item.asked_by_user and (any(other.asked_by_user for other in self._items.values())
                                               or any(front for _, front in self._follow.values()))

    def _wait_for_models(self, item):
        while (db._busy or self._blocked()) and not self._cancelled_now(item):
            time.sleep(_YIELD_SECONDS)
        return self._cut_reason(item)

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
        return settled is None or not _settled_for(item, settled, explicit=item.asked_by_user)

    def _as_asked(self, item, runtime):
        """Whether `item` is still the question it was submitted as, under the models as they are now, and their
        revision. A background item of a domain that lists its own is listed anew under other models, which may
        leave nothing worth asking."""
        revision, unchecked = runtime_revisions(runtime)
        if revision != item.runtime_revision:
            if not item.asked_by_user and item.domain in _feeds:
                self.feed(item.case_id)
                return False, revision
            if item.rebind is not None and unchecked == item.unchecked_revision and not self._rebound(item, revision):
                return False, revision
        if binding_sha256(item, item.snapshot, revision) != item.binding_sha256 or item.evidence() != item.snapshot:
            self._record(item, "stale", "evidence_changed", revision=revision)
            return False, revision
        return True, revision

    def _keep(self, item, decision, revision):
        """Keep an answer that passed until no question of its case is left, or one call is full (`_write_together`)."""
        size = item.together.size(decision)
        with self._cond:
            if (cut := self._cut_reason(item)) is None:
                self._tries.setdefault(int(item.case_id), _Tries())
                self._ready.setdefault(int(item.case_id), []).append(_Ready(item, decision, revision, size))
                return self._cond.notify_all()
        return self._ended_by(item, cut, revision)

    def _run(self, item):
        if item.asked_by_user and _opened_card(item, True) and held_back(item.case_id, item.domain) == "pending":
            with self._cond:
                self._later[item.key] = item
            if held_back(item.case_id, item.domain) != "pending":
                self._release(item.case_id)  # It ended meanwhile, before this question stood there to be released.
            return None
        if item.review_owner is not None:
            # The earlier card may have finished before revocation reached
            # the server. Its settled outcome also settles this same question.
            prior = registry.terminal(item.case_id, item.domain, item.position, item.binding_sha256)
            if prior and prior["outcome"] in registry.SETTLED:
                return
        if (cut := self._wait_for_models(item)) is not None:
            return self._ended_by(item, cut)
        runtime = self._runtime()
        status = runtime.status()
        if status.get("state") != "ready":
            return self._record(item, "not_enabled", "model_not_enabled", revision=runtime_revision(runtime))
        if _waits(item.case_id, item.domain):
            return self._record(item, *_outcome("stale"))
        # A question that changed while queued does not take the models.
        same, revision = self._as_asked(item, runtime)
        if not same:
            return
        if item.before is not None:
            settled = item.before(lambda: self._cancelled_now(item) or self._made_way(item))
            with self._cond:
                if not self._cancelled_now(item) and self._made_way(item):
                    self._items[item.key] = item  # Behind the user's, and ahead of nothing else.
                    return None
            if (cut := self._cut_reason(item)) is not None:
                return self._ended_by(item, cut, revision)
            if isinstance(settled, Decision):
                if item.together is None or settled.first or not settled.gate.passed:
                    raise ValueError("an answer without models is written together with the others")
                return self._keep(item, settled, revision)
            if settled is not None:
                return self._record(item, *_outcome(settled), revision=revision)
            # Minutes may have passed: the conversation, a large write, the models and the question itself are looked
            # at anew.
            if (cut := self._wait_for_models(item)) is not None:
                return self._ended_by(item, cut, revision)
            same, revision = self._as_asked(item, runtime)
            if not same:
                return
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
            if reason in _NOT_ENABLED or reason == "runtime_failed" and self._not_started(item):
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
        if actual != revision or not reviewed_under(runtime, revision):
            # The questions still waiting were bound to the old revision too: list the case again under the new one.
            self.feed(item.case_id)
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
        if item.together is not None:
            return self._keep(item, decision, revision)
        # Adoption and its receipt commit together, or neither does. A refusal
        # rolls back whatever the domain wrote before refusing. An adoption may rebuild the whole case: it
        # borrows write headroom first, outside the transaction, and a large case asks the models to make
        # way, which never waits for anything (this item's lease has already ended).
        from .. import tracing
        try:
            decision.wiki.wait()  # before the memory loan, which imports need too
            with (db.case_headroom("decision_adopt", item.case_id), decision.wiki.lock(),
                  tracing.following(item.case_id) if item.domain == "pair" else contextlib.nullcontext(),
                  db.case_transaction(item.case_id)):
                refused = self._withheld(item, decision)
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


def state_for_app(app, case_id):
    """A status read must not allocate a queue, register a listener or start a worker."""
    with _creation:
        queue = getattr(app.state, "decision_queue", None)
    if queue is None:
        return {"busy": False, "listing": False, "waiting": None, "pending": []}
    # Release the creation lock before calling the existing service or runtime.
    return queue.state(case_id)


def for_app(app):
    """The application's queue, reading its model runtime on each item."""
    with _creation:
        queue = getattr(app.state, "decision_queue", None)
        if queue is None:
            queue = app.state.decision_queue = DecisionQueue(
                lambda: getattr(app.state, "model_runtime", None) or _ABSENT, app)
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


def opened(app, case_id, canvas_id, state):
    """A canvas was read. Only lists the case for the worker; whatever goes wrong here, the canvas is shown."""
    try:
        _load_domains()
        for_app(app).opened(case_id, canvas_id, state)
    except Exception as error:
        _log.error("2+1 feed failed: %s", type(error).__name__)


def traced(app, case_id):
    """Tracing was confirmed. As `opened`."""
    try:
        _load_domains()
        for_app(app).feed(case_id)
    except Exception as error:
        _log.error("2+1 feed failed: %s", type(error).__name__)


def feed(case_id):
    """For a caller without the application at hand, after its transaction has committed: this case was opened,
    traced or had a decision withdrawn. Its undecided positions are asked in the background
    (`DecisionQueue.feed`). Inside a transaction this does nothing, as `source_changed`."""
    if getattr(db._transaction_state, "depth", 0):
        return
    with _queues_lock:
        queues = list(_queues)
    for queue in queues:
        queue.feed(case_id)


class _Absent:
    def status(self):
        return {"state": "unavailable", "reason": "runtime_absent"}

    def facts(self):
        return {}

    def lease(self, roles):
        raise ProviderError("runtime_absent")


_ABSENT = _Absent()
