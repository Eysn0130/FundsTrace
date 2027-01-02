"""Is a number the case has no book for another number of one of its books? One question for same transaction and tracing.

A payment to such a number waits in both: as a pair that may be one transfer, and as a step of a route whose next layer
nobody can open. It is asked once, by case, revision, number and book, and answered for both: ``number_proof`` says which
records are then one transfer, ``mirror_pairs.decide_pairs`` writes them, and the steps that rest on them are decided again.

Asked is only what the rule could not close for want of figures (``number_proof.FEW``), and only where an original of the book writes
the number in a place the proof would take as a witness. A column the import has settled as the book's own account or card, or whose heading's
words say so, goes to the proof without a model (``heading_meaning.route``). Of any other, what its heading names is all the models are
asked (``heading_meaning``): the two first models, and the review. No model ever names a number or an
amount, a heading to which a first model gives the book's own too little is not put to the review, and nothing is written that the proof,
called again inside the writing transaction, does not hold.
"""
from collections import OrderedDict
from dataclasses import replace
from functools import partial
from hashlib import sha256
import json
import threading
from typing import NamedTuple

from ... import analysis_snapshot, db, foreground, mirror_pairs, number_proof
from .. import model_runtime
from ..cases import ServiceError
from ..desktop_model_trial import Choice
from . import calibration, claims, evidence_number, gates, heading_meaning, investigate, queue, registry, review, review_trace
from .card_queue import _delivered, question_version
from .knowledge_review import ReviewLibrary
from .evidence import Unavailable

DOMAIN, KIND = "pair", heading_meaning.OWN_NUMBER
VERSION = "number-question-v2"
CLAIM, WITNESSED = mirror_pairs.NUMBER_CLAIM, number_proof.STATED
OPEN = "OPEN"
# The most different headings one question asks about. The same heading in another table is another one: a review sees the table.
HEADINGS = 4
# The most payments one answer writes: as many as one call takes, for all its answers together.
PAYMENTS = queue.TOGETHER
NO_PLACE, NO_PAIR, OTHER, DENIED, UNREAD = (
    "number_unwitnessed", "number_pair_not_offered", "number_heading_other", "number_heading_disputed", "number_search_unread")
BOOK = "B1"
# What the review's look is told about its tool.
CONTEXT = f"\n这一列里反复写着的号码记作 N，这个账户的账本记作 {BOOK}。工具 {evidence_number.TOOL} 查 N 写在 {BOOK} 自己原件的哪些地方、在什么表头下。\n"
registry.register_reasons({NO_PLACE, NO_PAIR, OTHER, DENIED, heading_meaning.NOT_ASKED}, kind="improvable")
registry.register_reasons({UNREAD}, kind="unfinished")
# The user took an answer back about one of the pairs the answer would rest on: they are the user's to decide.
REOPENED = "pair_reopened"
registry.register_reasons({REOPENED}, kind="undecidable")
claims.register_kinds({"number_place"})


class Candidate(NamedTuple):
    position: str
    number: str
    book: str
    # The records that write the number and may be one transfer with a record of the book.
    writers: tuple
    # How many of them have a record of the book as their possible other side.
    matched: int


_kept: "OrderedDict[tuple, tuple]" = OrderedDict()
_marks: "dict[tuple, tuple]" = {}
_lock = threading.Lock()


def _digest(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _same(case_id):
    """The pairs of records that stand as one transfer by an answer, a user's or a model's."""
    return {pair for pair, fact in mirror_pairs._standing_facts(case_id)[0].items() if fact[0] == "same"}


def _joined(case_id):
    """The pairs of records that stand as one transfer, by an answer or by a rule: of these nothing is left to ask."""
    return _same(case_id) | {frozenset((int(row["flow_id"]), int(row["peer_id"]))) for row in db.q_raw(
        "select flow_id,peer_id from mirror_pairs where case_id=? and flow_id<>kept_id and peer_id is not null", [case_id])}


def candidates(case_id, revision):
    """Every open question of the case at this revision. Reads the stored records only, never an original."""
    key = str(db.DB_PATH), int(case_id), revision
    with _lock:
        if key in _kept:
            return _kept[key]
    case = number_proof.Case(case_id)
    found, same = [], _joined(case_id)
    for number, met in case.pairs.items():
        books = {pair.book for pair, _ in met}
        for book in sorted(books):
            # A number whose payments all stand as one transfer already has its answer.
            if (case.answer(number, book).reason in number_proof.FEW
                    and any(frozenset((pair.writer, pair.other)) not in same for pair, _ in met if pair.book == book and pair.free)):
                found.append(Candidate("number:" + _digest(int(case_id), number, book)[:32], number, book,
                                       tuple(sorted({pair.writer for pair, _ in met if pair.book == book})),
                                       len({pair.writer for pair, _ in met if pair.book == book})))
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
        from asked a join ledger_key_flows w on w.case_id=? and w.id=a.id
        where drawn or exists(select 1 from trace_pending p join effective_flows_among(?,
                (select coalesce(list(anchor_id),[]) from trace_pending where case_id=?)) f on f.id=p.anchor_id
            where p.case_id=? and w.self_account in (f.payer_account,f.payee_account))""",
                    [ids, case_id, case_id, case_id, case_id, case_id]) if ids else []
    return {int(row["id"]): 0 if row["drawn"] else 1 for row in rows}


def pending(case_id, _canvas_id=None):
    """The positions to ask, those a route waits on first."""
    revision = analysis_snapshot.revision(case_id)
    found = candidates(case_id, revision)
    groups = _writers_groups(case_id, {flow_id for item in found for flow_id in item.writers})
    with _lock:
        for key in [key for key in _marks if key[:2] == (str(db.DB_PATH), int(case_id))]:
            del _marks[key]
        _marks.update({(str(db.DB_PATH), int(case_id), item.position): tuple(dict.fromkeys(
            registry.pair_position(key) for flow_id in item.writers for key in groups.get(flow_id, ()))) for item in found})
    awaited = _awaited(case_id, {flow_id for item in found for flow_id in item.writers})
    return [item.position for item in sorted(
        found, key=lambda item: (min((awaited.get(flow_id, 2) for flow_id in item.writers), default=2), item.position))]


def _writers_groups(case_id, writers):
    """{record: the keys of the open pairs it stands in}."""
    groups = {}
    for row in db.q_raw("""select m.flow_id,g.group_key from mirror_group_members m join mirror_groups g
            on g.case_id=m.case_id and g.group_key=m.group_key where m.case_id=? and g.verdict is null
            and m.flow_id in (select unnest(?::bigint[])) order by 1,2""", [case_id, sorted(writers)]) if writers else []:
        groups.setdefault(int(row["flow_id"]), []).append(row["group_key"])
    return groups


def shown(case_id, position):
    """The open pairs a canvas marks while this number is asked about."""
    with _lock:
        return _marks.get((str(db.DB_PATH), int(case_id), position), ())


def questions():
    """The proof's words decide which headings are asked at all, and a held-out run counts only those: they are part of the question."""
    return (question_version(VERSION, *filter(None, heading_meaning.version(KIND).split("|")), evidence_number.VERSION, number_proof.WORDS),)


def _witness(place):
    return place.source_id, place.member_path, place.header_row, place.column


def _own_numbers(case_id, book):
    """The spellings under which the case registers the book, by which its originals are found."""
    return sorted({value for row in db.q_raw("select distinct self_account,raw_self_account from ledger_key_flows where case_id=? and self_account=?",
                                             [case_id, book]) for value in row.values() if value})


def _stated(case_id, item, place, found=None):
    """The proof with this place, only where it is the place that makes it: what the rule proves alone is the rule's."""
    answer = number_proof.prove(case_id, item.number, item.book, witness=_witness(place), found=found)
    return answer if answer.reason == number_proof.STATED else answer._replace(proved=False)


def _places(case_id, item, check):
    """What the search found; the places the program decides itself, by the import's reading or the heading's words; {((heading, fact),
    its table): [place, ...]} of those a model is asked about; and why there is no answer to look for, or None. Every column of the book
    that writes the number alone in a cell must pass: one the proof refuses, or that nobody can be asked about, leaves the others
    without an answer too."""
    found = evidence_number.search(case_id, item.number, _own_numbers(case_id, item.book), check=check)
    if not found.complete:
        return found, [], {}, UNREAD
    decided, headings, unasked, against = [], OrderedDict(), False, False
    for place in found.places:
        if place.role == "outside":
            continue
        answer = _stated(case_id, item, place, found)
        # The sentence told to the models is checked on every ledger row of the table.
        asked = " ".join(place.heading.split()), "every_row"
        whole = answer.proved and place.alone == place.rows == place.of
        way = heading_meaning.route(KIND, asked[0], settled=evidence_number.SETTLED_OWN.get(place.role, False))
        if whole and way.meaning == KIND.yes:
            decided.append(place)
        elif whole and way.ask and heading_meaning.review_packet(KIND, *asked) is not None:
            headings.setdefault((asked, (place.headings, place.column)), []).append(place)
        elif answer.proved or place.alone:
            # "Contradicted": this place would do, but for another column.
            against |= answer.reason == "witness_heading"
            unasked |= answer.reason != "witness_heading"
    if against:
        return found, [], {}, DENIED if decided or headings or unasked else OTHER
    if unasked:
        return found, [], {}, heading_meaning.NOT_ASKED
    return found, decided, headings, None if decided or headings else NO_PLACE


def _verified(case_id, item, places, found=None):
    """The proof as the domain's check, by the first place that still holds. ``found``: the search of this revision; without
    it the originals are read again."""
    for place in places:
        answer = _stated(case_id, item, place, found)
        if answer.proved:
            where = evidence_number.place_id(place)
            fact = claims.Fact("number_place", (where,), {"payments": len(answer.payments), "rows": place.rows},
                               _digest(where, sorted(answer.payments)))
            return claims.Verified("supported", claim=CLAIM, path=WITNESSED, facts=(fact,),
                                   scope_digest=_digest(item.number, item.book, sorted(answer.payments))), answer
    return claims.Verified("insufficient", claim=CLAIM, reason="proof_failed"), None


def _looked(provider, case_id, item, heading, table, decision, places, active):
    """(what the review named after it looked for the number in the book's originals, whether the search it was given showed
    it one of these places)."""
    def check():
        if not active():
            raise Unavailable("stale")
    tool = evidence_number.tool(case_id, item.number, {BOOK: _own_numbers(case_id, item.book)}, check=check, name="号码 N")
    reads = []

    def run(binding, target):
        finding = tool.run(binding, target)
        reads.append((evidence_number.TOOL, sha256(finding.text.encode()).hexdigest(), finding.cited))
        return finding
    # No verdict is handed in here. One given to this look must bring the bar on corrected answers (evidence_lines.adoptable).
    looked = heading_meaning.look(
        provider, KIND, *heading, decision, {evidence_number.TOOL: tool._replace(run=run)}, {evidence_number.TOOL: tool.target_schema},
        {"case_id": case_id}, active, context=CONTEXT, table=table, trace=review_trace.sink("number", active))
    result = looked.result
    delivered = _delivered(provider.official_review_receipt["tool_calls"], reads) if reads and result.terminal_matched else None
    wanted = {evidence_number.place_id(place) for place in places}
    return looked, (bool(delivered) and result.partial == (len(delivered), len(delivered))
                    and any(wanted.intersection(shown) for _, _, shown in delivered))


def _left(case_id, payments):
    """Those of the payments that neither an answer nor a rule has made one transfer yet."""
    same = _joined(case_id)
    return tuple(pair for pair in payments if frozenset(pair) not in same)


def _broken_off(reason):
    """Whether a review that ended for this reason did not come to its end, so that the question is asked again. One over its
    budget did: on the same input it would be again."""
    return queue._OUTCOMES.get(reason) in ("failed", "stale") or reason == investigate.UNREAD[0]


def _groups(case_id, payments):
    """{(payment, receipt): the group the case asks about them in} of those it asks about at all, in exactly one."""
    rows = db.q_raw("""select a.flow_id one,b.flow_id other,min(a.group_key) group_key from mirror_group_members a
            join mirror_group_members b on b.case_id=a.case_id and b.group_key=a.group_key
            join (select unnest(?::bigint[]) one,unnest(?::bigint[]) other) p on p.one=a.flow_id and p.other=b.flow_id
        where a.case_id=? group by a.flow_id,b.flow_id having count(*)=1""", [*map(list, zip(*payments)), case_id]) if payments else []
    return {(int(row["one"]), int(row["other"])): row["group_key"] for row in rows}


def _checked_again(case_id, item, grant):
    """What this answer writes, looked at inside the transaction that writes it (`mirror_pairs.decide_pairs`): (the payments that
    stand against their surroundings too, each with its receipt; their proof), or the reason why nothing is written."""
    # The originals are read again here, once for a place that holds.
    witness, sure = next(((place, sure) for place in grant.places if (sure := number_proof.confirm(
        case_id, item.number, item.book, witness=_witness(place))).proved and sure.reason == number_proof.STATED), (None, None))
    if sure is None or not set(sure.payments) <= set(grant.payments):
        return "proof_failed"
    if mirror_pairs.reopened(case_id, (*sure.ground, *sure.payments)):
        return REOPENED
    check, payments = grant.check, _left(case_id, sure.payments)
    if not payments:
        return "proof_failed"
    return sorted(payments), {
        "policy": VERSION, "revision": mirror_pairs._model_revision(case_id), "records": 2, "basis": check.path, "level": "proved",
        "claim": check.claim, "path": check.path, "scope_digest": check.scope_digest, **({"unit": calibration.unit_code(grant.entry)} if grant.entry else {}),
        "witnesses": [list(evidence_number.place_id(witness))], "first_requests": list(grant.requests),
        # Every open pair of the number and the book: the user's word against one takes all of the answer away.
        "ground": [list(pair) for pair in sure.ground]}


def _write(case_id, checks, receipts, *, to_the_end=False):
    """Write the answers of a case with one calculation (`queue.Together`)."""
    held = [None] * len(checks)

    def looked(at):
        held[at] = checks[at]()
        return held[at]

    def standing(result):
        same = _same(case_id)
        if any(frozenset(pair) not in same for found, written in zip(held, result["written"], strict=True) if written is not None
               for pair in found[0]):
            raise RuntimeError("an answer was written and does not stand")
        receipts(result)
    try:
        mirror_pairs.decide_pairs(case_id, [partial(looked, at) for at in range(len(checks))], analysis_snapshot.revision(case_id), standing,
                                  to_the_end=to_the_end)
    except ServiceError as gone:
        if gone.code != "analysis_revision_stale":
            raise
        raise foreground.GaveWay from None  # The user wrote just before: each answer is looked at anew.


class _Given(NamedTuple):
    """`card_queue.Grant`, with the places that carry it, the payments it was asked for and the digests of the requests the first models answered."""
    entry: calibration.Entry | None  # None where the program decided every place itself: no model's answer is in it
    check: claims.Verified
    places: tuple
    payments: tuple
    requests: tuple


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
    headings, decided, searched, unit, binding = [], [], [], None, None

    def rebind():
        nonlocal unit, binding
        now = model_runtime.current(app)
        unit = DOMAIN, version, calibration.model_revision(now, review.REVIEW_VERSION)
        binding = {"source_revision": source, "analysis_revision": revision, "policy": VERSION, "packet_version": version,
                   "question_version": version, "threshold": calibration.binding(*unit),
                   "review": review.binding(now, measured=any(map(calibration.review_in_both_orders, calibration.unit_entries(*unit))))}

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
            found, sure, held, reason = _places(case_id, item, check)
            headings[:], decided[:], searched[:] = held.items(), sure, [found]
        except Unavailable as gone:
            return gone.args[0] if gone.args and gone.args[0] in registry.reasons() else "stale"
        if reason is not None:
            return reason
        if len(headings) > HEADINGS:
            return queue.OVER_BUDGET
        # What could not be written is not asked.
        check, answer = _verified(case_id, item, _all(), found)
        if answer is None:
            return "proof_failed"
        if mirror_pairs.reopened(case_id, (*answer.ground, *answer.payments)):
            return REOPENED
        left = _left(case_id, answer.payments)
        if len(left) > PAYMENTS:
            return queue.OVER_BUDGET
        if not left or _groups(case_id, left).keys() != set(left):
            return NO_PAIR
        if headings:
            return None
        check = claims.checked(check)
        return queue.Decision(gates.Gate(True, BOOK, None), {}, {"headings": 0, "decided": len(decided), **claims.counts(check)}, digest,
                              payload=_Given(None, check, tuple(decided), answer.payments, ()))

    def _all():
        return [*decided, *(place for _, places in headings for place in places)]

    def answer(provider, snapshot):
        def active():
            return not service._cancelled_now(pending_item) and evidence() == snapshot and not service._cancelled_now(pending_item)

        def formed(readings):
            """The first answers to this question, as the program reads them from what a heading was said to name."""
            return heading_meaning.Formed({tag: Choice(BOOK if one.meaning == KIND.yes else OPEN, one.confidence)
                                           for tag, one in readings.items()})

        def ended(reason, first, **counts):
            return queue.Decision(gates.Gate(False, None, reason), first, {"headings": len(headings), "decided": len(decided), "first_formed": 1, **counts}, digest)

        asked = heading_meaning.ask(provider, KIND, [heading for (heading, _), _ in headings], active)
        if asked is None or not active():
            return "stale"
        # The gates of this computer. An entry's first threshold comes carried to it already (calibration.lookup).
        check, _ = _verified(case_id, item, _all(), *searched)
        entry = calibration.checked_unit(DOMAIN, claims.checked(check), version, unit[2]) if check.supported else None
        # What each heading's answers lead to, in the product and in a held-out run alike (`heading_meaning.plan`).
        read = [(heading_meaning.plan(KIND, readings, entry.first_threshold if entry else None), readings, places)
                for readings, (_, places) in zip(asked, headings)]
        agreed = [one for one in read if one[0].first_yes]
        first = formed((agreed or read)[0][1])
        # One place that says something else speaks against every other, and no review overrules it.
        if any(not (plan.first_yes or plan.ask_review) for plan, _, _ in read):
            return ended(DENIED if decided or any(one.meaning == KIND.yes for _, readings, _ in read for one in readings.values()) else OTHER, first)

        def granted(entries, *, reviewed):
            """(the grant of these places, why there is none)."""
            places = (*decided, *(place for _, _, held in entries for place in held))
            check, answer = _verified(case_id, item, places, *searched)
            check = claims.checked(check)
            requests = tuple(digest for _, readings, _ in entries for digest in readings.digests)
            if not all(heading_meaning.may_write(KIND, plan.outcome, review_yes=reviewed, proved=check.supported)[0]
                       for plan, _, _ in entries):
                return None, "proof_failed"
            entry = calibration.checked_unit(DOMAIN, check, version, unit[2])
            return (None, None) if entry is None else (_Given(entry, check, places, answer.payments, requests), None)

        unsure = all(one.meaning == KIND.yes for _, readings, _ in read for one in readings.values())
        decision = ended("confidence_below_gate" if unsure else "first_disagree", first)
        # Every heading must name the book's own number: the first one that does not ends the question. In a held-out run
        # the review is asked beside an agreement too, and what its path alone gives is recorded only: `review_path_accepts`,
        # 1 or 0, and beside a 0 `review_path_<reason>` for each way it ended. A review that broke off leaves neither.
        counts, reviews, gate, ends, unread = dict(decision.counts), 0, None, set(), None
        for place, ((heading, table), _) in zip(read, headings):
            if not place[0].ask_review:
                continue
            # Every look is an attempt of its own on the case's library; the decision keeps the first one's to the write.
            attempt = replace(decision, first=heading_meaning.formed(KIND, place[1]),
                              wiki=ReviewLibrary() if reviews else decision.wiki)
            looked, cited = _looked(provider, case_id, item, heading, table, attempt, place[2], active)
            if not active() or attempt.wiki.case is not None and attempt.wiki.grant != decision.wiki.grant:
                return "stale"
            reviews, result = reviews + 1, looked.result
            reviewed = heading_meaning.ask_review(provider, KIND, *heading, active, looked=looked, table=table)
            if reviewed is None or not active():
                return "stale"
            for order in heading_meaning.ORDERS:
                counts[f"review_{order}_yes"] = counts.get(f"review_{order}_yes", 0) + int(getattr(reviewed, order) == KIND.yes)
            # Whether this path was measured is asked once, for all headings together, below.
            said = heading_meaning.review_gate(KIND, reviewed, measured=True, cited=cited)
            if said.reason == "review_invalid" and (reviewed.failure is None or review.refused_answer(provider)):
                # The model itself answered badly, as in an investigation: on the same input it would again.
                said = said._replace(reason="investigation_reply_invalid")
            if result.unread and reviewed.failure is None:
                # A call could not be answered: whatever is not adopted now is no answer (`investigate.left_unread`).
                unread = investigate.left_unread(result)
                if not said.passed:
                    result, said = unread, said._replace(reason=unread.reason)
            for name, value in result.counts.items():
                counts[name] = counts.get(name, 0) + value
            if not said.passed:
                ends.add(said.reason)
            if not said.passed and (not place[0].first_yes or _broken_off(said.reason)):
                # A review that was asked and did not end is no refusal: the whole question is unfinished.
                gate = said
                break
        if reviews:
            counts["review_headings"] = reviews
        grant = None
        if gate is None:
            grant, refused = granted(read, reviewed=len(agreed) < len(read))
            if refused:
                ends.add(unread.reason if unread else refused)
                if unread and len(agreed) < len(read):
                    refused, counts = unread.reason, {**counts, "review_stage_" + unread.stage: 1}
            elif grant and len(agreed) < len(read) and not heading_meaning.review_measured(entry):
                grant = None
        if reviews and heading_meaning.HELD_OUT and not any(map(_broken_off, ends)):
            counts.update({"review_path_accepts": int(not ends), **{f"review_path_{reason}": 1 for reason in ends}})
        if gate is None:
            if len(agreed) == len(read):
                if grant is None:
                    return replace(decision, gate=gates.Gate(False, None, refused or "first_vote_unmeasured"), counts=counts)
                return replace(decision, gate=gates.Gate(True, BOOK, None), payload=grant, counts={**counts, **claims.counts(grant.check)})
            gate = gates.Gate(True, BOOK, None) if grant else gates.Gate(False, None, refused or "review_vote_unmeasured")
        return replace(decision, review=BOOK if gate.passed else OPEN, investigation=Choice(BOOK if grant else OPEN, None), review_gate=gate,
                       payload=grant, counts={**counts, **(claims.counts(grant.check) if grant else {})})

    def authorize(decision):
        grant = decision.payload
        if isinstance(grant, _Given) and grant.entry is None and not decision.first and decision.review_gate is None:
            return None  # No model was asked: what holds is the proof, looked at once more before the write.
        if (not isinstance(grant, _Given) or (decision.review_gate or decision.gate).choice != BOOK
                or calibration.lookup(DOMAIN, grant.entry.claim, grant.entry.path, version, unit[2]) != grant.entry):
            return "evidence_changed"
        if calibration.paused(grant.entry):
            return "assessed_paused"
        return None if grant.entry.action == "write" else queue.SUGGESTION_ONLY

    def checked(decision):
        return _checked_again(case_id, item, decision.payload)

    pending_item = queue.Pending(case_id, DOMAIN, position, evidence, answer, None, authorize=authorize, before=before, rebind=rebind,
                                 together=queue.Together(checked, _write, lambda decision: len(_left(case_id, decision.payload.payments))))
    service = queue.for_app(app)
    service.submit(pending_item)
    return {"domain": DOMAIN, "position": position, "state": "pending"}


# The one background question of its domain: a pair is asked about through the number its payment names.
queue.register_feed(DOMAIN, pending, ask, questions, shown)
