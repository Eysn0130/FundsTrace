"""Is a number the case has no book for another number of one of its books? One question for same transaction and tracing.

A payment to such a number waits in both: as a pair that may be one transfer, and as a step of a route whose next layer
nobody can open. It is asked once, by case, revision, number and book, and answered for both: ``number_proof`` says which
records are then one transfer, ``mirror_pairs.decide`` writes each of them, and the steps that rest on them are decided again.

Asked is only what the rule could not close for want of figures (``_FEW``), and only where an original of the book writes
the number in a place the proof would take as a witness. What the place's heading names is all the models are asked
(``heading_meaning``). Where the two first models do not settle a heading, the review looks for itself, with the search of
the book's originals as its only tool. No model ever names a number or an amount, a heading that a first model reads as
something else cannot be overruled, and nothing is written that the proof, called again inside the writing transaction,
does not hold.
"""
from collections import OrderedDict
from dataclasses import replace
from hashlib import sha256
import json
import threading
from typing import NamedTuple

from ... import analysis_snapshot, db, mirror_pairs, number_proof
from .. import model_runtime, trace_review
from ..desktop_model_trial import Choice
from . import calibration, claims, evidence_import, evidence_number, gates, heading_meaning, investigate, procedures, queue, registry, review, review_trace
from .card_queue import _delivered, question_version
from .evidence import Unavailable

DOMAIN, KIND = "pair", heading_meaning.OWN_NUMBER
VERSION = "number-question-v1"
CLAIM, WITNESSED = "NUMBER-SAME", "stated_link"
OPEN = "OPEN"
# What more payments would settle, and a place that states the link settles too. Any other refusal of the proof stands.
_FEW = frozenset({"few_books", "few_days", "few_amounts"})
# The most different headings one question asks about.
HEADINGS = 4
NO_PLACE, NO_PAIR, OTHER, DENIED = (
    "number_unwitnessed", "number_pair_not_offered", "number_heading_other", "number_heading_disputed")
PROCEDURE = "number-link"
QUESTION = "号码 N 是不是所列候选账本之一的另一个号码（同一个账户的卡号或账号）？只按原件写明的选；定不了选 OPEN。"
BOOK = "B1"
OPTIONS = {BOOK: "N 是候选账本 B1 的另一个号码，它自己的原件写明了", OPEN: "现有事实定不了，待核"}
registry.register_reasons({NO_PLACE, NO_PAIR, OTHER, DENIED, heading_meaning.NOT_ASKED}, kind="improvable")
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
    found = candidates(case_id, analysis_snapshot.revision(case_id))
    awaited = _awaited(case_id, {flow_id for item in found for flow_id in item.writers})
    return [item.position for item in sorted(
        found, key=lambda item: (min((awaited.get(flow_id, 2) for flow_id in item.writers), default=2), item.position))]


def questions():
    return (question_version(VERSION, heading_meaning.VERSION, KIND.name, evidence_number.VERSION, investigate.VERSION,
                             procedures.DELIVERY, procedures.digest(PROCEDURE)),)


def _witness(place):
    return place.source_id, place.member_path, place.header_row, place.column


def _own_numbers(case_id, book):
    """The spellings under which the case registers the book, by which its originals are found."""
    return sorted({value for row in db.q_raw("select distinct self_account,raw_self_account from ledger_key_flows where case_id=? and self_account=?",
                                             [case_id, book]) for value in row.values() if value})


def _fact(case_id, place):
    """What the column holds, read on every ledger row of its table (``heading_meaning.OWN_NUMBER``): a code, or None
    where neither sentence would be true. The rows are those the search counts."""
    document, _ = trace_review._original_layout(case_id, {"source_id": place.source_id, "member_path": place.member_path,
                                                          "parser_version": None})
    later = [row for row in (document.get("header_row"), *document.get("header_rows", ())) if type(row) is int and row > place.header_row]
    [table] = db.q_raw("""select count(distinct source_row) n from import_records where case_id=? and source_id=? and member_path=?
            and disposition<>'removed' and not coalesce(reason_code,'')=any(?) and source_row>? and (? is null or source_row<?)""",
                       [case_id, place.source_id, place.member_path, list(evidence_import._NOT_LEDGER), place.header_row,
                        *[min(later, default=None)] * 2])
    if place.alone != place.rows or place.rows > table["n"]:
        return None
    return "every_row" if place.rows == table["n"] else "some_rows"


def _places(case_id, item, check):
    """What the search found, {(heading, fact): [place, ...]} of the places the proof takes as a witness and a model can be
    asked about, and how many of the proof's places are left out because their heading is not asked about."""
    found = evidence_number.search(case_id, item.number, _own_numbers(case_id, item.book), check=check)
    headings, unasked = OrderedDict(), 0
    for place in found.places:
        if place.role == "outside" or not number_proof.prove(case_id, item.number, item.book, witness=_witness(place)).proved:
            continue
        asked = " ".join(place.heading.split()), _fact(case_id, place)
        if asked[1] is not None and heading_meaning.asks(KIND, *asked):
            headings.setdefault(asked, []).append(place)
        else:
            unasked += 1
    return found, headings, unasked


def _facts(case_id, item, found):
    """What the review is told: who writes the number, and where the book's own originals write it. Counts, places and
    headings, no number and no name."""
    end = "regexp_replace(coalesce({},''),'[\\s-]','','g')=?"
    [count] = db.q_raw(f"""select count(distinct self_account) books,count(*) n,count(distinct cast(trade_time as date)) day_count,
            count(distinct amount) amounts from ledger_key_flows where case_id=? and self_account<>?
            and ({end.format('raw_payer_account')} or {end.format('raw_payee_account')})""", [case_id, item.book, item.number, item.number])
    return "\n".join((
        "号码 N：本案没有以它为本方的账本。",
        f"写这个号码为对方的账本：{count['books']} 本，共 {count['n']} 行，{count['day_count']} 天，{count['amounts']} 种金额。",
        f"候选账本 {BOOK}：其中 {item.matched} 行在它那里有同金额、两分钟内的反向记录。",
        evidence_number.finding(found, name="号码 N", book=f"候选账本 {BOOK} ", options=tuple(OPTIONS)).text,
        "说明：某一笔在候选账本里没有对应记录，不算反对的证据；有对应记录也不能单独认定。"))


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


def _reviewed(provider, decision, case_id, item, text, active):
    """(the decision after the review, whether it read the originals itself): blind first, then with the search."""
    decision = review.with_review(provider, decision, text, QUESTION, OPTIONS, threshold=heading_meaning.GATE, abstain=(OPEN,), active=active)
    vote = decision.review_gate
    if vote is None or vote.reason in review.UNSERVED or vote.reason == "review_invalid":
        return decision, None, False

    def check():
        if not active():
            raise Unavailable("stale")
    tool = evidence_number.tool(case_id, item.number, {BOOK: _own_numbers(case_id, item.book)}, check=check, name="号码 N")
    reads = []

    def run(binding, target):
        finding = tool.run(binding, target)
        reads.append((evidence_number.TOOL, sha256(finding.text.encode()).hexdigest(), finding.cited))
        return finding
    result = investigate.agent(provider, decision, text, QUESTION, OPTIONS, {evidence_number.TOOL: tool._replace(run=run)},
                               {evidence_number.TOOL: tool.target_schema}, {"case_id": case_id}, active, require_confidence=True,
                               supplement=procedures.block(PROCEDURE), abstain=(OPEN,), trace=review_trace.sink("number", active))
    delivered = _delivered(provider.official_review_receipt["tool_calls"], reads) if reads and result.terminal_matched else None
    cited = bool(delivered) and result.partial == (len(delivered), len(delivered)) and any(places for _, _, places in delivered)
    if result.unread and not result.reason and result.answer != BOOK:
        result = investigate.left_unread(result)
    return decision, result, cited


def _groups(case_id, payments):
    """{(payment, receipt): the group the case asks about them in} of those it asks about at all, in exactly one."""
    rows = db.q_raw("""select a.flow_id one,b.flow_id other,min(a.group_key) group_key from mirror_group_members a
            join mirror_group_members b on b.case_id=a.case_id and b.group_key=a.group_key
            join (select unnest(?::bigint[]) one,unnest(?::bigint[]) other) p on p.one=a.flow_id and p.other=b.flow_id
        where a.case_id=? group by a.flow_id,b.flow_id having count(*)=1""", [*map(list, zip(*payments)), case_id]) if payments else []
    return {(int(row["one"]), int(row["other"])): row["group_key"] for row in rows}


def _write(case_id, item, grant, revision):
    """Write every payment the proof holds now as one transfer with its receipt. All of them, or nothing."""
    with db._lock, db.case_transaction(case_id):
        if analysis_snapshot.revision(case_id) != revision:
            return False
        check, answer = _verified(case_id, item, grant.places)
        if not claims.same_ground(grant.check, check):
            return False
        for payment, receipt in sorted(answer.payments):
            # Each answer builds the groups again.
            group = _groups(case_id, [(payment, receipt)]).get((payment, receipt))
            if group is None:
                raise _Unwritten
            source = mirror_pairs._model_revision(case_id)
            proof = {"policy": VERSION, "revision": source, "group_key": group, "records": 2,
                     "basis": check.path, "level": "proved", "claim": check.claim, "path": check.path,
                     "scope_digest": check.scope_digest, "unit": calibration.unit_code(grant.entry),
                     "witnesses": sorted(map(list, check.facts[0].places)), "first_requests": list(grant.requests)}
            mirror_pairs.decide(case_id, group, (payment, receipt), "same", analysis_snapshot.revision(case_id),
                                scope="pair", actor="model", model_proof=proof)
        standing, _ = mirror_pairs._standing_facts(case_id)
        if any(standing.get(frozenset(pair), ("",))[0] != "same" for pair in answer.payments):
            raise _Unwritten
        return True


class _Unwritten(Exception):
    """One of the payments could not be written: none is."""


class _Given(NamedTuple):
    """`card_queue.Grant`, with the places that carry it and the digests of the requests the first models answered."""
    entry: calibration.Entry
    check: claims.Verified
    places: tuple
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
    headings, material, unit, binding = [], [], None, None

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
            found, held, unasked = _places(case_id, item, check)
            headings[:] = held.items()
            material[:] = [_facts(case_id, item, found)]
        except Unavailable as gone:
            return gone.args[0] if gone.args and gone.args[0] in registry.reasons() else "stale"
        if not headings:
            return heading_meaning.NOT_ASKED if unasked else NO_PLACE
        # What could not be written is not asked.
        _, answer = _verified(case_id, item, [place for _, places in headings for place in places])
        return None if answer and _groups(case_id, answer.payments).keys() == set(answer.payments) else NO_PAIR

    def answer(provider, snapshot):
        def active():
            return not service._cancelled_now(pending_item) and evidence() == snapshot and not service._cancelled_now(pending_item)

        def formed(readings):
            """The first answers to this question, as the program reads them from what a heading was said to name."""
            return heading_meaning.Formed({tag: Choice(BOOK if one.meaning == KIND.yes else OPEN, one.confidence)
                                           for tag, one in readings.items()})

        def ended(reason, first, **counts):
            return queue.Decision(gates.Gate(False, None, reason), first, {"headings": len(headings), "first_formed": 1, **counts}, digest)

        if len(headings) > HEADINGS:
            return queue.OVER_BUDGET
        asked = heading_meaning.ask(provider, KIND, [heading for heading, _ in headings], active)
        if asked is None or not active():
            return "stale"
        # The gates of this computer. An entry's first threshold comes carried to it already (calibration.lookup).
        check, _ = _verified(case_id, item, [place for _, places in headings for place in places])
        entry = calibration.checked_unit(DOMAIN, claims.checked(check), version, unit[2]) if check.supported else None
        gate = heading_meaning.product()
        if entry is not None:
            gate["threshold"] = max(gate["threshold"], entry.first_threshold)
        read = [(heading_meaning.outcome(KIND, readings, **gate), readings, places) for readings, (_, places) in zip(asked, headings)]
        agreed = [one for one in read if one[0].state == "agreed" and one[0].meaning == KIND.yes]
        first = formed((agreed or read)[0][1])
        # One place that says something else speaks against every other, and no review overrules it.
        if any(outcome.vetoed for outcome, _, _ in read):
            return ended(DENIED if any(one.meaning == KIND.yes for _, readings, _ in read for one in readings.values()) else OTHER, first)

        def granted(entries, *, reviewed):
            """(the grant of these places, why there is none)."""
            places = tuple(place for _, _, held in entries for place in held)
            check, _ = _verified(case_id, item, places)
            check = claims.checked(check)
            requests = tuple(digest for _, readings, _ in entries for digest in readings.digests)
            if not all(heading_meaning.may_write(KIND, outcome, review_yes=reviewed, proved=check.supported)[0]
                       for outcome, _, _ in entries):
                return None, "proof_failed"
            entry = calibration.checked_unit(DOMAIN, check, version, unit[2])
            return (None, None) if entry is None else (_Given(entry, check, places, requests), None)

        if agreed:
            grant, refused = granted(agreed, reviewed=False)
            if grant is None:
                return ended(refused or "first_vote_unmeasured", first)
            return replace(ended(None, first, **claims.counts(grant.check)), gate=gates.Gate(True, BOOK, None), payload=grant)
        unsure = all(one.meaning == KIND.yes for _, readings, _ in read for one in readings.values())
        decision, result, cited = _reviewed(
            provider, ended("confidence_below_gate" if unsure else "first_disagree", first), case_id, item, material[0], active)
        if not active():
            return "stale"
        if result is None:
            return decision
        said, grant = None if result.reason else Choice(result.answer, result.confidence), None
        if result.reason or result.answer != BOOK:
            gate = gates.Gate(False, None, result.reason or "review_abstained")
        else:
            grant, refused = granted(read, reviewed=True)
            if grant is None or grant.entry.review_threshold is None:
                gate = gates.Gate(False, None, refused or "review_vote_unmeasured")
            else:
                gate = gates.investigation_gate(said, threshold=max(heading_meaning.GATE, grant.entry.review_threshold), cited=cited)
        return replace(decision, investigation=said, review_gate=gate, payload=grant if gate.passed else None,
                       counts={**decision.counts, **result.counts, "review_cited": int(cited),
                               **(claims.counts(grant.check) if grant else {})})

    def authorize(decision):
        grant = decision.payload
        if (not isinstance(grant, _Given) or (decision.review_gate or decision.gate).choice != BOOK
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
