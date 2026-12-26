"""An unread column judged to hold the other party's account: one record for its table, read by every step that stands on it.

The amounts of a step are proved by the balances. Where only the party is open and a column of the table may write it, under
a heading no rule knows, whether that column holds the other party's account is judged once for the table
(`trace_column_question`). From then on a step reads the column as if it were headed so, row by row, under the checks every
party read from a text passes (``trace_route._may_be_party``). Nothing is entered again: the ledger, its receipts and every
amount stay.

A record names its place by content: the member's own digest, the sheet, the heading row, the column and its heading. So it
holds for the same file imported again and for no other. The user takes it back at any step that stands on it, for the
whole table; the refusal stays, and neither a question nor a rule reads the column after that.

The question is asked in the background only, and only while the calibration table holds an entry for it."""
from contextvars import ContextVar
from hashlib import sha256
import json
from types import MappingProxyType

from ... import db, ledger_navigation, table_import
from .. import model_runtime
from ..cases import ServiceError
from . import calibration, card_queue, claims, gates, queue, registry, review, shown_text, trace_column_question as asking
from ..desktop_model_trial import first_answers

READ, REFUSED = "read", "refused"
# What the column is read as once it is judged.
HEADING = "对方账号"
POLICY = "trace-party-column-v1"
CLAIM, PATH = "TRACE-PARTY-COLUMN", "whole_column"
NOT_PARTY, CHECK_FAILED, NOT_ONLY = "column_not_party", "column_check_failed", "column_not_only"
registry.register_reasons({NOT_PARTY, CHECK_FAILED, NOT_ONLY}, kind="improvable")
# The import's names of the uses the question reads. Every other settled use keeps its own.
_USES = {"self_account": "own_account", "self_card": "own_card", "counter_name": "party_name"}
_PARTY_FIELDS = frozenset({"counter_account", "counter_card", "payer_account", "payee_account"})
# A longer table is not read for a question.
ROWS = 200_000
# How many open steps of one table are looked at for one whose amounts are proved.
_STEPS = 50
# (case, source, table) without a column to ask about: they stay so, as their content does. And (case, table) an answer
# would not help now, by the state of the case.
_nothing, _no_step = set(), {}


def _digest(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def place(locator, column, heading):
    """The column's place in its original (``column`` counted from one), or None where the file's content is not known."""
    if not locator.get("member_sha256") or not locator.get("header_scope"):
        return None
    return _digest(locator["member_sha256"], locator.get("sheet") or "", int(locator["header_scope"]), int(column),
                   table_import._text(heading))


# The column a question is about, read as if it were judged already: only to see whether an answer would settle a step.
_supposed = ContextVar("supposed party column", default=None)


def states(case_id):
    """{place: READ or REFUSED} of the case's columns; empty where none was ever judged."""
    known = _recorded(case_id)
    return {_supposed.get(): READ, **known} if _supposed.get() else known


def _recorded(case_id):
    return ledger_navigation._once(("party columns", case_id), lambda: {
        row["place"]: row["state"] for row in db.q_raw("select place,state from trace_party_columns where case_id=?", [case_id])})


def of_header(case_id, locator, header):
    """{index: (place, state)} of the judged columns of this table."""
    known = states(case_id)
    if not known:
        return {}
    places = {index: place(locator, index + 1, cell["value"]) for index, cell in enumerate(header) if cell["present"]}
    return {index: (key, known[key]) for index, key in places.items() if key in known}


def standing(case_id, places):
    """Whether every one of these columns is still read as the party's account."""
    return all(states(case_id).get(key) == READ for key in places)


# -- the tables with an open step

_OPEN = """with steps as (select canvas_id,anchor_id,unnest(list_append(json_extract(candidate_ids,'$[*]')::bigint[],anchor_id)) flow_id
        from trace_pending where case_id=? and direction='target' and reason in (select unnest(?::varchar[]))),
    asked as (select s.* from steps s join effective_flows_among(?,(select list(distinct flow_id) from steps)) f on f.id=s.flow_id
        where coalesce(case when s.flow_id=s.anchor_id then f.payer_account else f.payee_account end,'')='')
    select distinct a.canvas_id,a.anchor_id,r.source_id,r.member_path,m.sha256 member_sha256,m.encoding,
        coalesce(json_extract_string(r.details_json,'$.sheet'),'') sheet,
        json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.header_scope') header_scope
    from asked a join flow_sources f on f.case_id=? and f.flow_id=a.flow_id
        join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
            and r.disposition in ('imported','duplicate')
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        join import_sessions s on s.case_id=r.case_id and s.import_id=r.source_id and s.source_state='retained'
    order by r.source_id,r.member_path,a.canvas_id,a.anchor_id"""


def _tables(case_id):
    """{position: [the rows of `_OPEN`]}: the tables with a row of an undecided destination step that names no party."""
    from . import trace_route
    found = {}
    for row in db.q_raw(_OPEN, [case_id, sorted(trace_route._PENDING), case_id, case_id]):
        if row["header_scope"] and row["header_scope"].isdecimal():
            found.setdefault(registry.column_position(_digest(row["member_sha256"], row["sheet"], int(row["header_scope"]))), []).append(row)
    return found


def pending(case_id, canvas_id):
    """The tables a question may be about, those of steps on the canvas last read first."""
    from .. import tracing
    now = tracing._generation(case_id)
    tables = {position: rows for position, rows in _tables(case_id).items()
              if (case_id, rows[0]["source_id"], position) not in _nothing and _no_step.get((case_id, position)) != now}
    return sorted(tables, key=lambda position: (all(row["canvas_id"] != canvas_id for row in tables[position]), position))


def _read_table(case_id, locator):
    """(headings with their settled use, rows of the entered records in the file's order, the heading texts as written)
    of one table, from the verified original; None where it cannot be read whole."""
    from .. import imports, trace_review
    from . import import_queue
    scope = int(locator["header_scope"])
    lines = [row["source_row"] for row in db.q_raw("""select source_row from import_records where case_id=? and source_id=? and member_path=?
        and disposition in ('imported','duplicate')
        and json_extract_string(json_extract_string(details_json,'$.source_ledger_evidence'),'$.header_scope')=?
        order by source_row""", [case_id, locator["source_id"], locator["member_path"], str(scope)])]
    if not lines or lines[-1] > ROWS:
        return None
    session = imports._source_session(case_id, locator["source_id"])
    [source] = db.q_raw("select parser_version from import_sources where case_id=? and source_id=?", [case_id, locator["source_id"]])
    with imports._source(session, snapshot=True) as stream:
        cells = import_queue.member_rows(stream, session, locator["member_path"], locator["encoding"], locator["sheet"], lines[-1],
                                         source["parser_version"])
    if not cells or scope not in cells or any(line not in cells for line in lines):
        return None
    width = max(max(row, default=0) for row in (cells[scope], *(cells[line] for line in lines)))
    _, evidence = trace_review._original_layout(case_id, locator)
    settled = {int(entry["column_index"]): entry["field"] for entry in evidence
               if str(entry.get("header_row")) == str(scope) and str(entry.get("column_index") or "").isdecimal()}
    names = [cells[scope].get(column) or "" for column in range(1, width + 1)]
    headings = []
    for column, name in enumerate(names, 1):
        field = settled.get(column) or _ALIASES.get(table_import._norm(table_import._text(name)))
        headings.append((name, _USES.get(field, field)))
    return headings, [[cells[line].get(column) or "" for column in range(1, width + 1)] for line in lines], settled


_ALIASES = {}
for _field, _labels in table_import._ALIASES.items():
    for _label in _labels:
        _ALIASES.setdefault(table_import._norm(_label), _field)


def questions_of(headings, rows):
    """{index: (why the word rule settles it or None, the check over the whole column)} of a table's candidate columns."""
    return {index: (asking.ruled(headings[index][0], kept=shown_text.kept), asking.facts(headings, rows, index)[2])
            for index in range(len(headings)) if asking.candidate(headings, rows, index)}


def _acceptable(heading):
    """Whether a step would read the column at all (``trace_route._party_digits``)."""
    from . import trace_route
    return trace_route._party_digits(heading) is not None


def _settles(case_id, rows, places):
    """Whether one of these steps has its amounts proved and would know its party if one of these columns wrote it."""
    from ... import analysis_snapshot
    from . import trace_route
    for anchor in list(dict.fromkeys(row["anchor_id"] for row in rows))[:_STEPS]:
        for key in places:
            token = _supposed.set(key)
            try:
                with db._lock, ledger_navigation.one_reading():
                    window = trace_route._read(case_id, int(anchor), analysis_snapshot.revision(case_id))
                    result = window and trace_route.rule_result(case_id, window)
                    if result and result.get("told") and not result.get("open_peer"):
                        return True
            finally:
                _supposed.reset(token)
    return False


def question_version():
    return card_queue.question_version(POLICY, asking.VERSION)


def ask(app, case_id, position):
    """The background question of one table: its candidate columns, asked one after the other."""
    from .. import tracing
    now = tracing._generation(case_id)
    rows = _tables(case_id).get(position)
    if not rows:
        return
    table = _table(case_id, rows[0])
    asked = table and [index for index, (reason, _) in table[2].items() if reason is None and _acceptable(table[0][index][0])]
    if table and not asked:
        if len(_nothing) > 10_000:
            _nothing.clear()
        _nothing.add((case_id, rows[0]["source_id"], position))
    elif table is None or _judged_before(case_id, rows[0], table[0]) or not _settles(
            case_id, rows, [place(rows[0], index + 1, table[0][index][0]) for index in asked]):
        _no_step[case_id, position] = now
    else:
        return queue.for_app(app).submit(_item(app, case_id, position, rows[0], *table))


def _table(case_id, locator):
    """(headings, rows, candidate columns) of a table, or None where it cannot be read. One in which the import found a
    column of the party's account has no candidate."""
    try:
        table = _read_table(case_id, locator)
    except (ServiceError, OSError, ValueError):
        return None
    if table is None:
        return None
    headings, rows, settled = table
    taken = _PARTY_FIELDS & {*settled.values(), *(use for _, use in headings)}
    return headings, rows, {} if taken else questions_of(headings, rows)


def _judged_before(case_id, locator, headings):
    """Whether a column of this table was judged already, or taken back by the user."""
    known = states(case_id)
    return bool(known) and any(place(locator, index + 1, name) in known for index, (name, _) in enumerate(headings))


def _item(app, case_id, position, locator, headings, rows, columns):
    asked = {index: asking.packet(headings, rows, index) for index, (reason, _) in columns.items() if reason is None}
    content = _digest(headings, rows)
    digest = _digest(content, sorted((index, packet) for index, packet in asked.items()))
    version = question_version()
    service = queue.for_app(app)

    def unit():
        return "trace", version, calibration.model_revision(model_runtime.current(app), review.REVIEW_VERSION)

    def evidence():
        # Bound to the table and not to the state of the case: another import does not ask the same column again.
        if position not in _tables(case_id) or _judged_before(case_id, locator, headings):
            return "stale"
        return queue.Evidence(MappingProxyType({
            "source_revision": locator["member_sha256"], "analysis_revision": content, "policy": POLICY,
            "packet_version": version, "question_version": version, "threshold": calibration.binding(*unit())}), digest)

    def answer(provider, snapshot):
        def active():
            return not service._cancelled_now(item) and evidence() == snapshot and not service._cancelled_now(item)

        answers = {(model, order): {} for model in asking.MODELS for order in asking.ORDERS}
        given, confidence = {}, {}
        for index, packet in asked.items():
            question = packet["questions"]["choice"]
            for order in asking.ORDERS:
                options = dict(question["criteria"])
                options = dict(reversed(options.items())) if order else options
                first = first_answers(provider, packet["state"], question["instructions"], options, active)
                item.kept_first.clear()  # One of several questions: an attempt cut off here starts anew, with both models.
                if first is None:
                    return "stale"
                given.setdefault(index, first)
                for model, choice in first.items():
                    answers[model, order][index] = choice.choice
                    confidence.setdefault(index, []).append(gates.normalized_confidence(choice.confidence))
                if any(choice.choice != asking.ADOPT for choice in first.values()):
                    break  # The column is not passed; the other order cannot change that.
        outcome = asking.decide(columns, answers)
        adopted = [index for index, how in outcome.items() if how == "adopted"]
        said = [how for how in outcome.values() if not how.startswith("ruled:")]
        counts = {"options": len(asking.OPTIONS), "columns": len(columns), "asked": len(asked)}

        def decided(gate, index, payload=None):
            return queue.Decision(gate, given[index], counts, digest, payload)

        if not adopted or not _acceptable(headings[adopted[0]][0]):
            index = next((index for index, how in outcome.items() if how in ("not_only", "check_no")), next(iter(asked)))
            reason = NOT_ONLY if "not_only" in said else CHECK_FAILED if "check_no" in said else NOT_PARTY
            return decided(gates.Gate(False, None, reason), index)
        [index] = adopted
        check = claims.Verified("supported", claim=CLAIM, path=PATH, scope_digest=digest)
        entry = calibration.checked_unit("trace", check, *unit()[1:])
        if entry is None:
            return decided(gates.Gate(False, None, "first_vote_unmeasured"), index)
        if None in confidence[index]:
            return decided(gates.Gate(False, None, "confidence_invalid"), index)
        if min(confidence[index]) < entry.first_threshold:
            return decided(gates.Gate(False, None, "confidence_below_gate"), index)
        return decided(gates.Gate(True, asking.ADOPT, None), index, (index, card_queue.Grant(entry, check)))

    def authorize(decision):
        _, grant = decision.payload
        if calibration.lookup("trace", CLAIM, PATH, version, unit()[2]) != grant.entry:
            return "evidence_changed"
        return "assessed_paused" if calibration.paused(grant.entry) else None if grant.entry.action == "write" else queue.SUGGESTION_ONLY

    def publish(decision, _snapshot):
        index, _ = decision.payload
        # The table is read again: the column that is adopted is the column that was asked about.
        fresh = _table(case_id, locator)
        if not fresh or _digest(*fresh[:2]) != content or not fresh[2][index][1]:
            return "evidence_changed"
        return None if adopt(case_id, locator, index + 1, headings[index][0]) else "proof_failed"

    item = queue.Pending(case_id, "trace", position, evidence, answer, publish, authorize=authorize, rebind=lambda: None)
    return item


# -- the record

def adopt(case_id, locator, column, heading):
    """Keep that this column writes the other party's account and decide the waiting steps of its table again, within the
    caller's transaction. False where the user took it back before. Never a step's amount: the balances alone prove it."""
    from .. import tracing
    key = place(locator, column, heading)
    if not key or states(case_id).get(key) == REFUSED:
        return False
    steps = [row for rows in _tables(case_id).values() for row in rows if row["member_sha256"] == locator["member_sha256"]]
    db.x("insert or ignore into trace_party_columns(case_id,place,state) values (?,?,?)", [case_id, key, READ])
    tracing.redecide(case_id, {(row["canvas_id"], row["anchor_id"], "target") for row in steps})
    return True


def refuse(case_id, places):
    for key in places:
        db.x("insert or replace into trace_party_columns(case_id,place,state) values (?,?,?)", [case_id, key, REFUSED])


def packaged(case_id):
    return db.q("select place,state from trace_party_columns where case_id=? order by place", [case_id])


def restore(con, case_id, path):
    for key, state in con.execute("select place,state from read_parquet(?)", [str(path)]).fetchall():
        db.x("insert or ignore into trace_party_columns(case_id,place,state) values (?,?,?)", [case_id, key, state])


queue.register_feed("trace", pending, ask, lambda: (question_version(),))
