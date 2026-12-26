"""Is a number the case has no book for another number of one of its books? One question for same transaction and tracing.

A payment to such a number waits in both: as a pair that may be one transfer, and as a step of a route whose next layer
nobody can open. It is asked once, by case, revision, number and book, and answered for both: ``number_proof`` says which
records are then one transfer, ``mirror_pairs.decide`` writes each of them, and the steps that rest on them are decided again.

Asked is only what the rule could not close for want of figures (``_FEW``), and only where an original of the book writes
the number in a place the proof would take as a witness. What the place's heading names is all the models are asked
(``heading_meaning``). They never name a book, a number or an amount, and nothing is written that the proof, called again
inside the writing transaction, does not hold.
"""
from collections import OrderedDict
from dataclasses import replace
from hashlib import sha256
import json
import threading
from typing import NamedTuple

from ... import analysis_snapshot, db, mirror_pairs, number_proof
from .. import model_runtime
from ..desktop_model_trial import first_answers
from . import calibration, claims, evidence_number, gates, heading_meaning, queue, registry, review
from .card_queue import question_version
from .evidence import Unavailable

DOMAIN, KIND = "pair", heading_meaning.OWN_NUMBER
VERSION = "number-question-v1"
CLAIM, WITNESSED = "NUMBER-SAME", "stated_link"
LINK, OPEN = "LINK", "OPEN"
# What more payments would settle, and a place that states the link settles too. Any other refusal of the proof stands.
_FEW = frozenset({"few_books", "few_days", "few_amounts"})
# The most different headings one question asks about.
HEADINGS = 4
NO_PLACE, UNREADABLE, OTHER, DENIED, REVIEW = (
    "number_unwitnessed", "number_heading_unreadable", "number_heading_other", "number_heading_disputed", "number_review_unserved")
registry.register_reasons({NO_PLACE, OTHER, DENIED}, kind="improvable")
# The review of a heading the first answers do not settle is not served yet: the question is unfinished.
registry.register_reasons({UNREADABLE, REVIEW})
claims.register_kinds({"number_place"})


class Candidate(NamedTuple):
    position: str
    number: str
    book: str
    # The records that write the number and may be one transfer with a record of the book.
    writers: tuple


_kept: "OrderedDict[tuple, tuple]" = OrderedDict()
_lock = threading.Lock()


def _digest(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def candidates(case_id, revision):
    """Every open question of the case at this revision. Reads the stored records only, never an original."""
    key = int(case_id), revision
    with _lock:
        if key in _kept:
            return _kept[key]
    case = number_proof.Case(case_id)
    found = []
    for number, met in case.pairs.items():
        books = {pair.book for pair, _ in met}
        for book in sorted(books):
            if case.answer(number, book).reason in _FEW:
                found.append(Candidate("number:" + _digest(int(case_id), number, book)[:32], number, book,
                                       tuple(sorted({pair.writer for pair, _ in met if pair.book == book}))))
    with _lock:
        _kept.clear()
        _kept[key] = tuple(found)
        return _kept[key]


def _awaited(case_id, writers):
    """{record: 0 where it is drawn on a canvas and leads to a number without a book, 1 where a step into its own book
    is open} of these records."""
    ids = sorted(writers)
    rows = db.q_raw("""with asked as (select unnest(?::bigint[]) id)
        select a.id, exists(select 1 from tracked_flows t where t.case_id=? and t.flow_id=a.id) drawn
        from asked a join flows w on w.case_id=? and w.id=a.id
        where drawn or exists(select 1 from trace_pending p join effective_flows_among(?,
                (select coalesce(list(anchor_id),[]) from trace_pending where case_id=?)) f on f.id=p.anchor_id
            where p.case_id=? and w.self_account in (f.payer_account,f.payee_account))""",
                    [ids, case_id, case_id, case_id, case_id, case_id]) if ids else []
    return {int(row["id"]): 0 if row["drawn"] else 1 for row in rows}


def pending(case_id, _canvas_id=None):
    """The positions to ask, those a route waits on first."""
    found = candidates(case_id, analysis_snapshot.revision(case_id))
    awaited = _awaited(case_id, {flow_id for item in found for flow_id in item.writers})
    return [item.position for item in sorted(
        found, key=lambda item: (min((awaited.get(flow_id, 2) for flow_id in item.writers), default=2), item.position))]


def questions():
    return (question_version(VERSION, heading_meaning.VERSION, KIND.name, evidence_number.VERSION),)


def _witness(place):
    return place.source_id, place.member_path, place.header_row, place.column


def _own_numbers(case_id, book):
    """The spellings under which the case registers the book, by which its originals are found."""
    return sorted({value for row in db.q_raw("select distinct self_account,raw_self_account from flows where case_id=? and self_account=?",
                                             [case_id, book]) for value in row.values() if value})


def _places(case_id, item, check):
    """[(heading, [place, ...])] of the places the proof takes as a witness, one entry a heading."""
    found = evidence_number.search(case_id, item.number, _own_numbers(case_id, item.book), check=check)
    headings = OrderedDict()
    for place in found.places:
        if place.role != "outside" and number_proof.prove(case_id, item.number, item.book, witness=_witness(place)).proved:
            headings.setdefault(" ".join(place.heading.split()), []).append(place)
    return list(headings.items())


def _verified(case_id, item, places):
    """The proof as the domain's check, by the first place that still holds."""
    for place in places:
        answer = number_proof.prove(case_id, item.number, item.book, witness=_witness(place))
        if answer.proved:
            where = evidence_number.place_id(place)
            fact = claims.Fact("number_place", (where,), {"payments": len(answer.payments), "rows": place.rows},
                               _digest(where, sorted(answer.payments)))
            return claims.Verified("supported", claim=CLAIM, path=WITNESSED, facts=(fact,),
                                   scope_digest=_digest(item.number, item.book, sorted(answer.payments))), answer
    return claims.Verified("insufficient", claim=CLAIM, reason="proof_failed"), None


def _read_heading(provider, heading, active):
    """(outcome, {model: reading}, the first answers of the last order) of one heading, or "stale"."""
    answers = []
    for order in heading_meaning.ORDERS:
        first = first_answers(provider, *heading_meaning.packet(KIND, heading, order), active)
        if first is None:
            return "stale"
        answers.append(first)
    readings = {tag: heading_meaning.reading(KIND, *(first[tag] for first in answers)) for tag in gates.FIRST}
    return heading_meaning.outcome(KIND, readings), readings, answers[-1]


def _write(case_id, item, grant, revision):
    """Write every payment the proof holds now as one transfer with its receipt. All of them, or nothing."""
    with db._lock, db.case_transaction(case_id):
        if analysis_snapshot.revision(case_id) != revision:
            return False
        check, answer = _verified(case_id, item, grant.places)
        if not claims.same_ground(grant.check, check):
            return False
        for payment, receipt in sorted(answer.payments):
            groups = db.q_raw("""select a.group_key from mirror_group_members a join mirror_group_members b
                    on b.case_id=a.case_id and b.group_key=a.group_key and b.flow_id=?
                where a.case_id=? and a.flow_id=?""", [receipt, case_id, payment])
            if len(groups) != 1:
                raise _Unwritten
            source = mirror_pairs._model_revision(case_id)
            proof = {"policy": VERSION, "revision": source, "group_key": groups[0]["group_key"], "records": 2,
                     "basis": check.path, "level": "proved", "claim": check.claim, "path": check.path,
                     "scope_digest": check.scope_digest, "unit": calibration.unit_code(grant.entry),
                     "witnesses": sorted(map(list, check.facts[0].places))}
            mirror_pairs.decide(case_id, groups[0]["group_key"], (payment, receipt), "same", analysis_snapshot.revision(case_id),
                                scope="pair", actor="model", model_proof=proof)
        standing, _ = mirror_pairs._standing_facts(case_id)
        if any(standing.get(frozenset(pair), ("",))[0] != "same" for pair in answer.payments):
            raise _Unwritten
        return True


class _Unwritten(Exception):
    """One of the payments could not be written: none is."""


class _Given(NamedTuple):
    """`card_queue.Grant`, with the places that carry it."""
    entry: calibration.Entry
    check: claims.Verified
    places: tuple


def ask(app, case_id, position):
    """Build the question of one position and hand it to the queue; None when it is gone."""
    with db._lock:
        revision = analysis_snapshot.revision(case_id)
        source = mirror_pairs._model_revision(case_id)
    item = next((one for one in candidates(case_id, revision) if one.position == position), None)
    if item is None:
        return None
    [version] = questions()
    digest = _digest(VERSION, version, item.number, item.book, source)
    headings, unit, binding = [], None, None

    def rebind():
        nonlocal unit, binding
        now = model_runtime.current(app)
        unit = DOMAIN, version, calibration.model_revision(now, review.REVIEW_VERSION)
        binding = {"source_revision": source, "analysis_revision": revision, "policy": VERSION, "packet_version": version,
                   "question_version": version, "threshold": calibration.binding(*unit),
                   "review": review.binding(now, measured=calibration.reviews_measured(*unit))}

    rebind()

    def evidence():
        with db._lock:
            if analysis_snapshot.revision(case_id) != revision or mirror_pairs._model_revision(case_id) != source:
                return "stale"
        if (calibration.model_revision(model_runtime.current(app), review.REVIEW_VERSION) != unit[2]
                or calibration.binding(*unit) != binding["threshold"]):
            return "stale"
        return queue.Evidence(binding, digest)

    def before(stop):
        def check():
            if stop() or evidence() == "stale":
                raise Unavailable("stale")
        try:
            headings[:] = _places(case_id, item, check)
        except Unavailable as gone:
            return gone.args[0] if gone.args and gone.args[0] in registry.reasons() else "stale"
        if any(heading_meaning.packet(KIND, heading) is None for heading, _ in headings):
            return UNREADABLE
        return None if headings else NO_PLACE

    def answer(provider, snapshot):
        def active():
            return not service._cancelled_now(pending_item) and evidence() == snapshot and not service._cancelled_now(pending_item)

        def ended(reason, first=None, **counts):
            return queue.Decision(gates.Gate(False, None, reason), first or {}, {"headings": len(headings), **counts}, digest)

        if len(headings) > HEADINGS:
            return queue.OVER_BUDGET
        read = []
        for heading, places in headings:
            got = _read_heading(provider, heading, active)
            if got == "stale" or not active():
                return "stale"
            read.append((*got, places))
        # One place that says something else speaks against every other.
        agreed = [entry for entry in read if entry[0].state == "agreed" and entry[0].meaning == KIND.yes]
        first = (agreed or read)[0][2]
        if any(entry[0].vetoed for entry in read):
            return ended(DENIED if agreed else OTHER, first)
        if not agreed:
            return ended(REVIEW, first)
        check, _ = _verified(case_id, item, [place for entry in agreed for place in entry[3]])
        check = claims.checked(check)
        if not check.supported:
            return ended("proof_failed", first)
        entry = calibration.checked_unit(DOMAIN, check, version, unit[2])
        if entry is None:
            return ended("first_vote_unmeasured", first)
        sure = [one for one in agreed if min(reading.confidence for reading in one[1].values()) >= max(heading_meaning.GATE, entry.first_threshold)]
        if not sure:
            return ended("confidence_below_gate", first)
        check, _ = _verified(case_id, item, places := tuple(place for one in sure for place in one[3]))
        if not heading_meaning.may_write(KIND, sure[0][0], proved=check.supported)[0]:
            return ended("proof_failed", first)
        return replace(ended(None, sure[0][2], **claims.counts(check)), gate=gates.Gate(True, LINK, None),
                       payload=_Given(entry, check, places))

    def authorize(decision):
        grant = decision.payload
        if (not isinstance(grant, _Given) or decision.gate.choice != LINK
                or calibration.lookup(DOMAIN, grant.entry.claim, grant.entry.path, version, unit[2]) != grant.entry):
            return "evidence_changed"
        if calibration.paused(grant.entry):
            return "assessed_paused"
        return None if grant.entry.action == "write" else queue.SUGGESTION_ONLY

    def adopt(decision, _snapshot):
        try:
            return None if _write(case_id, item, decision.payload, revision) else "evidence_changed"
        except _Unwritten:
            return "proof_failed"

    pending_item = queue.Pending(case_id, DOMAIN, position, evidence, answer, adopt, authorize=authorize, before=before, rebind=rebind)
    service = queue.for_app(app)
    service.submit(pending_item)
    return {"domain": DOMAIN, "position": position, "state": "pending"}
