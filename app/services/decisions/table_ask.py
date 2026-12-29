"""One table the rules could not read, put to the two judges and the review (`table_question`), and what came of it.

`Question` says which table is asked about and what of it; `judged` asks the two first models, `reviewed` the review
model, and `settled` holds both against the arithmetic of the whole table. The review never learns what the judges said:
it is asked the same questions with the same words, and nothing of the outcome so far is an argument of `reviewed`. So
a runner can put a table to it that the judges stopped (`REVIEW_STOPPED`), which the product never does.

A result fills in columns for the user to confirm. The rows' sums stay the arithmetic's: `agrees` reads the original
once more through the ordinary parser with those columns, and every row that then counts must carry its sum.

Every place that was asked leaves its answers in the receipt as counts (`_said`), and `stopped_by_…` names what ended
the table: the arithmetic, the judges, the review or the check. No heading, cell or reply is kept.
"""
from hashlib import sha256
from itertools import product
import json
from typing import NamedTuple

from . import gates, heading_meaning, import_columns, registry, review, table_layout, table_question, table_shape
from ..desktop_model_trial import Choice, normalized_confidence

VERSION = "table-ask-v1|" + table_question.VERSION
DOCUMENT = table_question.DOCUMENT
OPEN = heading_meaning.OPEN
THRESHOLD = import_columns.THRESHOLD
# A measuring run also asks the review about a table the judges stopped. The product never does.
REVIEW_STOPPED = False
STAGES = ("arithmetic", "judges", "review", "check")
# What the use the rules know a heading for says of it.
_KNOWN = {"amount": "SUM", "income_amt": "IN", "expense_amt": "OUT", "balance": "HELD"}
JUDGES_OPEN, ROWS_DIFFER, REVIEW_OPEN = "table_judges_open", "table_rows_differ", "table_review_open"
_UNDECIDABLE = {"no_balance_closes", "no_heading", "day_and_month_untold", "whose_balance_untold", "one_way_only",
                "ledger_side_alone", "debt_not_adopted", "not_an_accounts_book", "side_against_the_balance"}
_IMPROVABLE = {"dates_out_of_line", "balance_needs_the_review", "another_sum_beside", "words_against_the_balance",
               "heading_unsettled", "document_unsettled", "unit_named", "columns_not_told"}
reason = "table_{}".format
registry.register_reasons(map(reason, _UNDECIDABLE), kind="undecidable")
registry.register_reasons({*map(reason, _IMPROVABLE), JUDGES_OPEN, ROWS_DIFFER, REVIEW_OPEN}, kind="improvable")


class Question(NamedTuple):
    shape: table_shape.Shape
    rows: dict
    known: dict  # {column: what the rules say its heading means}
    places: tuple  # DOCUMENT, then every money column whose heading the rules don't know

    def packets(self):
        """{place: its question in both option orders}."""
        found = {}
        for order in heading_meaning.ORDERS:
            asked = {DOCUMENT: table_question.ask_document(self.shape, self.rows, order),
                     **{ask.column: ask for ask in table_question.asks(self.shape, self.rows, order)}}
            for place in (*self.places, *({self.shape.reading.balance} - set(self.places))):
                if place in asked:
                    found.setdefault(place, []).append((asked[place].material, asked[place].question, asked[place].options))
        return found

    @property
    def digest(self):
        return sha256(json.dumps([[str(place), *map(list, asked)] for place, asked in self.packets().items()],
                                 ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def question(rows, profile, header, taken=None):
    """The `Question` about the table under heading row ``header``, or the reason why none is worth asking: no answer
    could settle it. The rules have read the table first; what they know (``taken``: {column: its fields}) is not asked."""
    shape = table_shape.read(rows)
    if shape is None or not shape.reading:
        return reason("no_balance_closes")
    if shape.header != header or not table_layout.alone(shape, rows, profile):
        return reason("no_heading")
    uses = table_layout.uses(shape, profile)
    uses.update((column, fields[0]) for column, fields in (taken or {}).items() if len(fields) == 1)
    known = {column: _KNOWN[use] for column, use in uses.items() if use in _KNOWN}
    asked = {ask.column for ask in table_question.asks(shape, rows)}
    if shape.reading.balance not in asked:
        return reason("heading_unsettled")  # the review has to be asked about it
    found = Question(shape, rows, known, (DOCUMENT, *sorted(asked - known.keys())))
    best, said = _best(found)
    if best.state != "supported":
        return reason(best.reason)
    # Where the rules know the money columns, something else keeps the table, and no answer here would fill in a thing.
    return found if table_layout.told(rows, profile, header, said) else reason("columns_not_told")


def _best(asked):
    """(what the check says, the answers) if every answer is the one the arithmetic hopes for."""
    shape, fits = asked.shape, table_question.expected(asked.shape)
    said = {column: sorted(fits.get(column, {"OTHER"}))[0] for column in asked.places if column != DOCUMENT}
    results = [(table_question.check(shape, asked.rows, wanted, reviewed=wanted), wanted)
               for wanted in ({**asked.known, **said, DOCUMENT: book} for book in ("BANK", "CASH"))]
    return next((found for found in results if found[0].state == "supported"), results[0])


def _code(place):
    return "doc" if place == DOCUMENT else f"c{place}"


def _steady(answers, threshold):
    """The meaning a model gives in both option orders, sure enough each time, or None."""
    choices = {answer.choice for answer in answers}
    sure = [normalized_confidence(answer.confidence) for answer in answers]
    return choices.pop() if len(choices) == 1 and None not in sure and min(sure) >= threshold else None


def judged(provider, asked, active, *, threshold=THRESHOLD):
    """({place: {model: its steady meaning or None}}, the answers as counts), or None when the grant is gone. A money
    heading the rules know is not asked."""
    packets = {place: items for place, items in asked.packets().items() if place in asked.places}
    answered = heading_meaning.ask_packets(provider, packets, active)
    if answered is None:
        return None
    found, counts = {}, {"models_asked": 1, "places_asked": len(packets)}
    for place, (answers, _digests, _receipts) in answered.items():
        found[place] = {tag: _steady([answer[tag] for answer in answers], threshold) for tag in gates.FIRST}
        for tag in gates.FIRST:
            for order, answer in zip(heading_meaning.ORDERS, answers):
                name = f"{_code(place)}_{tag.split('-')[0]}_{order}"
                counts[f"{name}_{answer[tag].choice.lower()}"] = 1
                if (sure := normalized_confidence(answer[tag].confidence)) is not None:
                    counts[f"{name}_sure"] = int(sure * 1000)
    return found, counts


def candidates(asked, judges):
    """The readings the judges leave open to the review: {place: meaning} each, all of them such that the table could
    be accepted. What both say stands; where they part, or one is unsure, what one of them says may be borne out."""
    options = [({one, other} - {None}) for one, other in (judges[place].values() for place in asked.places)]
    found = []
    for choice in product(*options):
        said = {**asked.known, **dict(zip(asked.places, choice))}
        if table_question.check(asked.shape, asked.rows, said, reviewed=said).state == "supported":
            found.append(said)
    return found


def review_places(asked, judges=None):
    """What the review is asked: always whose book it is and the balance; besides, every heading the judges part on.
    Without ``judges`` everything (a measuring run)."""
    always = (DOCUMENT, asked.shape.reading.balance)
    parted = [place for place in asked.places
              if judges is None or len(set(judges[place].values())) != 1 or None in judges[place].values()]
    return tuple(dict.fromkeys((*always, *parted)))


def reviewed(provider, asked, places, active, *, look=None):
    """({place: the meaning the review gives in both option orders, or None}, counts, why it was not served or None),
    or None when the grant is gone. ``look`` is what the review answered about the document after reading the original
    with its tools; it has to say the same. Nothing the judges said is an argument here."""
    found, counts = {}, {"review_asked": 1}
    if look:
        counts[f"doc_review_look_{look.lower()}"] = 1
    packets = asked.packets()
    for place in places:
        answers = []
        for order, packet in zip(heading_meaning.ORDERS, packets[place]):
            if not active():
                return None
            try:
                answers.append(review.choice(provider, *packet, active=active))
            except review._Unserved as failure:
                return found, counts, failure.args[0]
            counts[f"{_code(place)}_review_{order}_{(answers[-1] or 'none').lower()}"] = 1
        found[place] = answers[0] if len(set(answers)) == 1 else None
    if look is not None and found.get(DOCUMENT) != look:
        found[DOCUMENT] = None
    return found, counts, None


def settled(asked, judges, review_said):
    """(the check's result, {place: meaning}) for the judges' answers and the review's."""
    said = {**asked.known}
    for place in asked.places:
        one, other = judges[place].values()
        # Whose book it is and what the balance is, all three have to say. Another heading the judges part on is
        # what one of them and the review say.
        said[place] = one if one == other else (
            review_said.get(place) if place not in (DOCUMENT, asked.shape.reading.balance)
            and review_said.get(place) in {one, other} - {None} else None)
    return table_question.check(asked.shape, asked.rows, said, reviewed=review_said), said


def formed(judges):
    """The judges' answers as the queue records first answers: whether each would settle the table."""
    return heading_meaning.Formed({tag: Choice(OPEN if any(judges[place][tag] is None for place in judges) else "TABLE", 0.)
                                   for tag in gates.FIRST})


# What the review's own look is handed as first answers: that there are none to see.
UNTOLD = heading_meaning.Formed({tag: Choice(OPEN, 0.) for tag in gates.FIRST})


def agrees(plan, member, header, last, moved):
    """How many rows of the table count under ``plan``, or None where one of them carries another sum than the
    arithmetic gave it. A row it left open may be read by the rules."""
    from decimal import Decimal

    places = {record["record_no"]: record["source_row"] for record in plan["records"]
              if record["member_path"] == member and record["disposition"] == "accepted" and header < record["source_row"] <= last}
    count = 0
    for row in plan["rows"]:
        if (at := places.get(row["_source_row"])) is None:
            continue
        own, sum_ = str(row.get("self_account") or ""), Decimal(str(row["amount"]))
        way = -1 if own and own == str(row.get("payer_account") or "") else 1
        if at not in moved or moved[at] is not None and moved[at] != way * sum_:
            return None
        count += 1
    return count
