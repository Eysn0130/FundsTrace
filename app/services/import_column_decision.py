"""Freeze a staged 2+1 column use into one import session (the import write-back entry).

The import queue stages model column choices beside a ready preview
(`decisions/import_queue.py`, table `import_column_decisions`). A choice enters
the session only through a repreview of that same preview revision:

- a choice proved against the whole column by a kind named in
  `import_proofs.WHOLE_COLUMN_KINDS` (`admission` "auto") enters as
  `model_verified`;
- a choice whose whole-column assessment holds under a calibrated unit
  (`decisions/import_assessed.py`) enters as `model_verified` too and can be
  withdrawn like an agreed one;
- a column that same check decides by itself (`decisions/import_verified.py`)
  enters as `rule_verified`, a rule's decision that can be withdrawn too;
- a historical three-vote choice (`decisions/import_agreement.py`) stands as
  `model_agreed` only where the session already read it. A staged one is only
  a suggestion now. The user can withdraw either before the import
  (`rejected_by_user`), and the same column under the same heading row is
  then only suggested again;
- an unproved choice enters only when the user confirms it in its mapping cell
  (`confirmed_by_user`), as the user's own choice (`manual_override`, marked
  `model_suggested`).

The frozen choice is replayed by every later parse of the session (repreview,
the reading gate, the import task and a same-version redo), with no model
call. It fills only a field the rules left without a candidate, in the one
region it was decided for, and passes every guard a mapped column passes
(`table_import._inject_model_columns`). A program update never replays it: the
redo of a proved or agreed choice waits for the user (`imports._fresh_upload_reproduces`);
a choice the user confirmed follows the rules of a manual mapping.
"""
from contextlib import ExitStack
from datetime import datetime, timezone
import json

from app import db, table_currency_answer, table_import, table_party_answer

from .cases import ServiceError
from .decisions import import_agreement

KEY = "_column_decision_v1"
VERSION = 1
# What the user said the values of a direction column mean (`RepreviewRequest.direction_values`).
FLAGS = "_direction_values_v1"
# What the user said the open columns of the other party hold (`RepreviewRequest.party_columns`).
PARTIES = "_party_columns_v1"
# The columns the user chose for single files of an archive, whole mappings of their own.
MEMBERS = "_member_mappings_v1"
# What the user said at single rows (`import_answers`): [{member_path, source_row, direction}], and for every other
# question [{member_path, source_row, field, value, at}].
ROWS = "_row_directions_v1"
# In an import that only gives rows a direction, or takes it back: [[member_path, source_row, direction or None]].
ORIENTATION = "orientation"   # the field of an answer in ROWS that says which way the rows with a minus under named payers and payees moved
UNIT = "unit"        # the field of an answer in ROWS that says what the amounts of a table count in
STATUS = "status"    # the field of an answer in ROWS that says whether a row counts
ACCOUNT = "account"  # the field of an answer in ROWS that says whose account stands above a table
ANSWERING = "_row_directions_given_v1"
# With it: the registration the first of these answers replaced.
FIRST_READING = "_row_directions_first_v1"
DECIDED_BY = "two_plus_one"
# Offered again from the user's own earlier confirmation under the same heading row.
REMEMBERED = "remembered_confirmation"
REMEMBERED_BY = "user_memory"
VERIFIED = table_import.MODEL_COLUMN_BASIS
# The import's balance-chain rule (decisions/import_queue.balance_rule): a rule's decision, not a model's.
RULE = table_import.RULE_COLUMN_BASIS
RULED = "rule_balance_chain"
RULE_PROOF = "balance_chain_rule"
RULE_BY = "rule"
# The whole-column check on a path it may take by itself (decisions/import_verified.py): a rule's decision too.
RULE_COLUMN = "rule_column_proof"
ASSESSED = "assessed_column"
CONFIRMED = "manual_override"
AGREED = import_agreement.AGREED


def frozen(request):
    """The session's frozen column uses."""
    return list((request.get(KEY) or {}).get("decisions", ()))


def frozen_readings(request):
    """The session's frozen units and day orders (`decisions/import_readings.py`)."""
    return list((request.get(KEY) or {}).get("readings", ()))


def region_readings(request):
    """The parse input of the frozen readings (`table_import.region_readings`), or None."""
    from .decisions import import_readings

    found = import_readings.parse_input(frozen_readings(request)) or {}
    if stated := request.get(FLAGS):
        found["flag_values"] = {_flag_place(item): item["values"] for item in stated}
    if stated := request.get(PARTIES):
        found["party_uses"] = {_flag_place(item): item["use"] for item in stated}
    if answers := request.get(ROWS):
        found["row_directions"] = {(item["member_path"], item["source_row"]): item["direction"] for item in answers if "direction" in item}
        # Older receipts identify a heading alone. New answers distinguish
        # separate declarations under it and keep the physical answering row.
        found["table_accounts"] = {
            (item["member_path"], item["table"], item["scope"], item["source_row"]) if "scope" in item else
            (item["member_path"], item["table"]): item["value"]
            for item in answers if item.get("field") == ACCOUNT}
        found["table_orders"] = {(item["member_path"], item["table"]): item["value"] for item in answers if item.get("field") == ORIENTATION}
        found["table_currencies"] = {(item["member_path"], *item["key"], *([item["table"]] if item["key"] == ["original"] else [])): item["value"]
                                     for item in answers if item.get("field") in table_currency_answer.FIELDS}
        parties = [item for item in answers if item.get("field") in table_party_answer.FIELDS]
        found["party_uses"] = {**found.get("party_uses", {}), **{
            (item["member_path"], item["table"], item["key"][1]): item["value"] for item in parties if item["key"][0] == "column"}}
        found["table_parties"] = {(item["member_path"], item["table"], *item["key"]): item["value"] for item in parties if item["key"][0] != "column"}
        found["table_units"] = {(item["member_path"], item["table"]): (item["value"], item["except"]) for item in answers if item.get("field") == UNIT}
        found["row_counts"] = {(item["member_path"], item["source_row"]): item["value"] for item in answers if item.get("field") == STATUS}
    return found or None


def _flag_place(item):
    return item["member_path"], item["header_row"], item["column"]


def state_flags(request, stated):
    """Keep what the user says the values of direction columns mean, in place of what was said before."""
    if len({_flag_place(item) for item in stated}) != len(stated):
        raise ServiceError(422, "direction_values_invalid", "同一方向列只能提交一组收支含义")
    request.pop(FLAGS, None)
    if stated:
        request[FLAGS] = stated


def settle_flags(request, plan, given):
    """After the parse: every value the user gave a direction was read by it (``given``: in this very preview).
    One kept from an earlier preview whose column is no longer the direction, or which a rule now reads, is dropped."""
    read = {(document["member_path"], item["header_row"], item["column"]):
            {value["value"]: value["direction"] for value in item["values"] if value["direction"]}
            for document in (plan or {}).get("documents", ()) for item in document.get(table_import.OPEN_FLAGS, ())}
    kept = []
    for item in request.get(FLAGS, ()):
        met = read.get(_flag_place(item), {})
        if given and met != item["values"]:
            raise ServiceError(422, "direction_values_invalid", "所选收支含义与本次原件的方向列不符，请重新预览")
        if met:
            kept.append({**item, "values": met})
    state_flags(request, kept)


def state_parties(request, stated):
    """Keep what the user says the open columns of the other party hold, in place of what was said before."""
    if len({_flag_place(item) for item in stated}) != len(stated):
        raise ServiceError(422, "party_columns_invalid", "同一列只能指定一种含义")
    request.pop(PARTIES, None)
    if stated:
        request[PARTIES] = stated


def settle_parties(request, plan, given):
    """After the parse: every column the user answered for is one the preview leaves open. One kept from an earlier
    preview that a rule or the mapping reads by now is dropped."""
    read = {(document["member_path"], item["header_row"], item["column"]): item["use"]
            for document in (plan or {}).get("documents", ()) for item in document.get(table_import.OPEN_PARTIES, ())}
    kept = [item for item in request.get(PARTIES, ()) if read.get(_flag_place(item)) == item["use"]]
    if given and len(kept) != len(request.get(PARTIES, ())):
        raise ServiceError(422, "party_columns_invalid", "所选列与本次原件待指定的列不符，请重新预览")
    state_parties(request, kept)


def said(request):
    """Whether the user explained words or columns of this import, which no plain upload of its original repeats."""
    return bool(request.get(FLAGS) or request.get(PARTIES) or request.get(MEMBERS))


def state_members(request, stated):
    """Keep the columns the user chose for single files of an archive. Each entry replaces that file's own earlier
    choice, and one without a mapping returns the file to the automatic reading; the other files keep theirs."""
    paths = [item["member_path"] for item in stated]
    if len(set(paths)) != len(paths):
        raise ServiceError(422, "invalid_mapping", "同一文件只能提交一组字段")
    supersede_members(request, set(paths))
    kept = [item for item in request.get(MEMBERS, ()) if item["member_path"] not in paths]
    request.pop(MEMBERS, None)
    if kept := kept + [item for item in stated if item["mapping"] is not None]:
        request[MEMBERS] = kept


def check_members(request, plan):
    """After the parse: every file the user chose columns for was met and read by them."""
    from .. import table_archive

    read = [document["member_path"] for document in (plan or {}).get("documents", ()) if document.get(table_archive.MEMBER_MAPPING)]
    if any(not any(path == item["member_path"] or item["member_path"].startswith(path + "/") for path in read)
           for item in request.get(MEMBERS, ())):
        raise ServiceError(422, "invalid_mapping", "压缩包内没有所选的流水文件，请重新预览")


def member_mappings(request):
    """The parse input of those choices: {member_path: (mode, mapping)}, or None."""
    return {item["member_path"]: (item["mode"], item["mapping"]) for item in request.get(MEMBERS, ())} or None


def kept_rows(import_id):
    """The rows an import was given a direction for, as a new reading of its original keeps them."""
    rows = db.q_raw("select request_json from import_sessions where import_id=?", [import_id]) if import_id else ()
    return json.loads(rows[0]["request_json"] or "{}").get(ROWS) if rows else None


def check_rows(request, plan):
    """An import that only gives rows a direction writes nothing where one of them does not read as given."""
    given = {(path, row): way for path, row, way in request.get(ANSWERING, ()) if way != ""}   # "": of another field
    if not given:
        return
    read = {}
    for record in (plan or {}).get("records", ()):
        if (place := (record["member_path"], int(record["source_row"]))) in given:
            read[place] = table_import.table_amount_sign.answered(record["details"].get(table_import.table_amount_sign.ANSWER))
    if read != given:
        raise ServiceError(409, "row_direction_unread", "按所选方向仍不能入账，原记录未改动")


def needs_proof(request):
    """Whether a frozen choice stands on a model proof, which a program update must not replay.
    A choice the user confirmed is the user's own, as a manual mapping is."""
    return bool(frozen_readings(request)) or any(entry["basis"] in (VERIFIED, AGREED, RULE) for entry in frozen(request))


def regions(request):
    """The parse input: {(member_path, header_row): {field: (column, basis)}}, or None."""
    chosen = {}
    for entry in frozen(request):
        basis = entry["basis"]
        if _assessed(entry):
            # Frozen only after its check held on the original; the unit or path is asked for again at the write.
            basis = table_import.ADMITTED_COLUMN if basis == VERIFIED else table_import.ADMITTED_RULE_COLUMN
        if told_by_second_book(entry):
            basis = table_import.ADMITTED_PARTY if _assessed(entry) else table_import.CONFIRMED_PARTY
        chosen.setdefault((entry["member_path"], entry["header_row"]), {})[entry["field"]] = (
            entry["column"], basis)
    return chosen or None


def told_by_second_book(entry):
    """Whether the column answers the question that rests on second books of the case (import_party_proof)."""
    return bool(((entry.get("decision") or {}).get("agreement") or {}).get("second_book"))


def _assessed(entry):
    """A column adopted without the user on the whole-column check, under two agreeing models or by itself."""
    return entry["basis"] in (VERIFIED, RULE) and entry["proof_kind"] == ASSESSED


def _withdrawable(entry):
    """A column adopted without the user, which the user may take back."""
    return entry["basis"] == AGREED or _assessed(entry)


def _resting_on(decisions, gone):
    """The adopted columns that do not stand without those in `gone`: read beside them in one region by the rule,
    or adopted later, over rows they had made readable."""
    left, base = [], lambda entry: (entry["decision"].get("proof") or {}).get("base")
    for entry in gone:
        if not _assessed(entry):
            continue
        after = decisions[decisions.index(entry) + 1:]
        left += [other for other in decisions if other not in gone and other not in left and _assessed(other) and (
            other in after and base(other) != base(entry)
            or entry["basis"] == other["basis"] == RULE and base(other) == base(entry)
            and (other["member_path"], other["header_row"]) == (entry["member_path"], entry["header_row"]))]
    return left


def _store(request, decisions, superseded, rejected, readings=None):
    """Keep the session's choices; `readings` None leaves the frozen readings as they are."""
    readings = frozen_readings(request) if readings is None else readings
    if decisions or superseded or rejected or readings:
        request[KEY] = {"version": VERSION, "decisions": decisions, "superseded": superseded, "rejected": rejected,
                        **({"readings": readings} if readings else {})}
    else:
        request.pop(KEY, None)


def supersede(request, kept=()):
    """The user changed the mapping, the layout or a column's use: frozen choices stop applying.

    `kept` names the fields the new mapping still reads from the same column: a rule's column among them was
    not taken back."""
    current = request.get(KEY) or {}
    decisions = list(current.get("decisions", ()))
    if frozen_readings(request):
        # Units and day orders were proved with the columns the user now changes. Which row is the
        # heading was not, and without it there is no column for the user to choose.
        from .decisions import import_readings

        kept = [item for item in frozen_readings(request) if item["reading"] == import_readings.HEADER]
        _store(request, decisions, list(current.get("superseded", ())), list(current.get("rejected", ())), kept)
    if decisions:
        _store(request, [], [*current.get("superseded", ()), *decisions][-64:], list(current.get("rejected", ())))
        _take_back(decisions, kept)


def _take_back(decisions, kept=()):
    """A confirmation the user went back on is not offered again, and a column the models agreed on is from now
    on only suggested (the user remapping is how a wrong adoption is corrected)."""
    for entry in decisions:
        if _withdrawable(entry) and not (entry["basis"] == RULE and entry["field"] in kept):
            import_agreement.withdraw(entry["decision"].get("header_sha256"), entry["field"], entry["column"])
        if header := entry["decision"].get("header_sha256"):
            db.x("delete from import_column_memory where header_sha256=? and field=? and column_number=?",
                 [header, entry["field"], entry["column"]])


def supersede_members(request, paths):
    """The same for the files whose columns the user now chooses; frozen choices of the other files stay."""
    from .decisions import import_readings

    current = request.get(KEY) or {}
    decisions, readings = list(current.get("decisions", ())), frozen_readings(request)
    gone = [entry for entry in decisions if entry["member_path"] in paths]
    left = [item for item in readings if item["member_path"] not in paths or item["reading"] == import_readings.HEADER]
    if gone or len(left) != len(readings):
        _store(request, [entry for entry in decisions if entry not in gone],
               [*current.get("superseded", ()), *gone][-64:], list(current.get("rejected", ())), left)
        _take_back(gone)


def unqualified(entry):
    """Whether an assessed column may no longer be taken without the user: the calibration it was adopted under
    no longer stands, or the user has withdrawn this column under the same headings, in whichever import."""
    from .decisions import import_assessed

    return _assessed(entry) and (import_assessed.unit_entry(entry["decision"]) is None or import_agreement.withdrawn(
        entry["decision"].get("header_sha256"), entry["field"], entry["column"]))


def release_unqualified(request):
    """A changed qualification is not a user rejection. Preserve the earlier decision."""
    current = request.get(KEY) or {}
    decisions = frozen(request)
    expired = [entry for entry in decisions if unqualified(entry)]
    if expired:
        expired += _resting_on(decisions, expired)
        _store(request, [item for item in decisions if item not in expired],
               [*current.get("superseded", ()), *expired], list(current.get("rejected", ())))
    return bool(expired)


def admit(case_id, import_id, session, request, choices, revision, *, replay_frozen=False):
    """Freeze the staged choices of preview `revision` into `request`, and drop
    the agreed ones the user withdrew, all or none."""
    with ExitStack() as held:
        return _admit(case_id, import_id, session, request, choices, revision, _original(session, held), replay_frozen)


def _original(session, held):
    """The retained original, verified and copied once for one batch, and only if a choice reads it."""
    from . import imports

    copies = []

    def opened():
        if not copies:
            copies.append(held.enter_context(imports._source(session, snapshot=True)))
        return copies[0]
    return opened


def _admit(case_id, import_id, session, request, choices, revision, original, replay_frozen):
    if revision is None:
        raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
    current = request.get(KEY) or {}
    rejected = list(current.get("rejected", ()))
    entries, withdrawn, readings = [], [], []
    applied = {item["receipt_id"]: item for item in current.get("decisions", ())}
    for choice in choices:
        if choice.rejected_by_user:
            # Only a choice actually frozen into this revision may write a rejection.
            entry = applied.get(choice.receipt_id)
            if choice.confirmed_by_user or not entry or not _withdrawable(entry):
                raise ServiceError(422, "column_decision_invalid", "只能撤回本次预览已采用的映射")
            withdrawn.append((choice.receipt_id, entry["decision"]))
            continue
        if reading := _reading(case_id, import_id, session, request, choice, revision, original):
            if any(item["receipt_id"] == reading["receipt_id"] for item in readings):
                raise ServiceError(422, "column_decision_invalid", "同一映射格只能确认一项建议")
            readings.append(reading)
            continue
        staged = _staged(case_id, import_id, session, choice, revision, replay_frozen)
        entries.append(_entry(choice, staged, {item["receipt_id"] for item in rejected}))
    places = {(entry["member_path"], entry["header_row"], entry["field"]) for entry in entries}
    gone = {receipt for receipt, _staged_ in withdrawn}
    if len(places) != len(entries) or len(gone) != len(withdrawn) or gone & {entry["receipt_id"] for entry in entries}:
        raise ServiceError(422, "column_decision_invalid", "同一映射格只能确认一项建议")
    standing = list(current.get("decisions", ()))
    loose = _resting_on(standing, [item for item in standing if item["receipt_id"] in gone])
    decisions = [item for item in standing
                 if (item["member_path"], item["header_row"], item["field"]) not in places
                 and item["receipt_id"] not in gone and item not in loose] + entries
    columns = [(item["member_path"], item["header_row"], item["column"]) for item in decisions]
    if len(set(columns)) != len(columns):
        raise ServiceError(422, "column_decision_invalid", "同一原列不能确认为两种用途")
    # A suggestion the user withdrew and then confirmed is the user's own choice.
    rejected = [item for item in rejected if item["receipt_id"] not in {entry["receipt_id"] for entry in entries}]
    rejected += [{"receipt_id": receipt, "decision": staged} for receipt, staged in withdrawn
                 if receipt not in {item["receipt_id"] for item in rejected}]
    from . import imports
    imports.require_replacement(session, request)
    _store(request, decisions, [*current.get("superseded", ()), *loose][-64:], rejected[-64:],
           [*frozen_readings(request), *readings])
    for entry in entries:
        # Reconstructing the committed reading is not a new user choice.
        # Never restore a deleted memory or overwrite a later confirmation.
        # What second books of this case told says nothing about another file under the same headings.
        if (not replay_frozen and entry["basis"] == CONFIRMED and entry["field"] in table_import.MODEL_COLUMN_FIELDS
                and not told_by_second_book(entry) and entry["decision"].get("header_sha256")):
            _remember(entry)
    for _receipt, staged in withdrawn:
        import_agreement.withdraw(staged.get("header_sha256"), staged["field"], staged["column"])


def _remember(entry):
    """The user's confirmation, for a later preview with the same heading row (in the repreview's transaction)."""
    db.x("""insert into import_column_memory(header_sha256, field, column_number, heading_sha256, confirmed_at)
            values (?,?,?,?,?) on conflict (header_sha256, field) do update set column_number=excluded.column_number,
            heading_sha256=excluded.heading_sha256, confirmed_at=excluded.confirmed_at""",
         [entry["decision"]["header_sha256"], entry["field"], entry["column"], entry["heading_sha256"],
          datetime.now(timezone.utc).replace(tzinfo=None)])


def memory():
    """What this machine remembers, newest first: digests, fields and column numbers only."""
    return [{"header_sha256": row["header_sha256"], "field": row["field"], "column": row["column_number"],
             "heading_sha256": row["heading_sha256"], "confirmed_at": row["confirmed_at"].isoformat() + "Z"}
            for row in db.q_raw("""select * from import_column_memory order by confirmed_at desc, header_sha256, field""")]


def forget(header_sha256, field):
    """Forget one remembered confirmation. False when there was none."""
    with db.transaction() as con:
        found = con.execute("select count(*) from import_column_memory where header_sha256=? and field=?",
                            [header_sha256, field]).fetchone()[0]
        con.execute("delete from import_column_memory where header_sha256=? and field=?", [header_sha256, field])
    return bool(found)


def previous_question(staged):
    from .decisions import import_columns

    return (staged["field"] in table_import._MODEL_CONFIRM_HEADINGS
            and staged.get("gate", {}).get("material_version") in
            import_columns.PRIOR_COLUMN_VERSIONS)


def _confirmation_valid(session, revision, position, staged, *, explain_source=False):
    """A previous column question can nominate a manual choice, never a new proof."""
    from . import imports
    from .decisions import import_columns, import_queue

    if (staged["basis"] != "model_header_choice" or staged["admission"] != "confirm_required"
            or staged["proof"]["kind"] != "none"):
        return False
    # Previous envelopes predate the current identity exclusions.
    # Its version alone establishes neither a column grant nor a proof.
    if not previous_question(staged) and staged.get("gate", {}).get("material_version") != import_columns.COLUMN_VERSION:
        return False
    scope, column = staged["scope"], staged["column"]
    if (scope["preview_revision"] != revision or scope["source_sha256"] != session["sha256"]
            or type(column) is not int or not position.endswith(f":{scope['header_row']}:c{column}")
            or not staged.get("origin") and not position.startswith(revision[:12] + ":")):
        return False
    if session["stage"] == "done":
        summary = json.loads(session["result_json"] or "{}").get("table_summary") or {}
        members = [member["member_path"] for member in summary.get("members", ())]
        if scope["member_path"] not in members or position != (
                f"{revision[:12]}:{members.index(scope['member_path'])}:{scope['header_row']}:c{column}"):
            return False
    region = import_queue._whole_region(session["case_id"], session["import_id"], scope, explain_source=explain_source)
    return bool(region and column in region.headings
                and not import_queue._private_identity(region.headings[column])
                and staged.get("header_sha256") == import_queue._header_digest(region.headings)
                and staged["heading_sha256"] == import_queue._heading_digest(region.headings[column])
                and import_queue._field_shape(staged["field"], column, region, imports._table_profile(session)) == "fits")


def _confirmed_on_source(session, revision, position, staged):
    """Replay only the exact physical choice frozen by the user on this active source.

    The receipt belongs to the preview on which it was offered. Its
    confirmation created a second revision, and rechecking the committed
    batch creates a third. A late, unfrozen proposal is not that decision.
    """
    from . import imports
    from .decisions import import_queue

    origin = staged.get("origin")
    if not origin or origin.get("position") != position or session["stage"] != "ready":
        return False
    request = json.loads(session["request_json"] or "{}")
    if not origin.get("import_id") or request.get(imports.REREAD_REPLACES_KEY) != origin["import_id"]:
        return False
    old = import_queue._session_state(session["case_id"], origin["import_id"])
    if not old or old["stage"] != "done" or not import_queue._bound_revision(old):
        return False
    matches = [entry for entry in frozen(json.loads(old["request_json"]))
               if entry["basis"] == CONFIRMED and entry["receipt_id"] == position]
    if len(matches) != 1:
        return False
    [entry] = matches
    prior = entry["decision"]
    scope = prior["scope"]
    if not prior.get("origin") and not position.startswith(scope["preview_revision"][:12] + ":"):
        return False
    return (old["sha256"] == session["sha256"] == scope["source_sha256"]
            and entry["field"] == prior["field"] and entry["column"] == prior["column"]
            and entry["heading_sha256"] == prior["heading_sha256"]
            and entry["member_path"] == scope["member_path"] and entry["header_row"] == scope["header_row"]
            and staged == {**prior, "scope": {**scope, "preview_revision": revision}, "origin": origin})


def investigated(session, revision, position, staged):
    """A low or split first vote needs a matching investigation, even on a saved preview.

    Only pending proposals pass here. Frozen user decisions, memory and
    independent first agreements do not acquire or need a new review.
    """
    if staged.get("basis") != "model_header_choice" or staged.get("admission") != "confirm_required":
        return True
    first = staged.get("first") or ()
    if (len(first) == 2 and len({answer.get("model") for answer in first}) == 2
            and all(answer.get("choice") == staged["field"] and answer.get("confidence_bucket") in
                    ("ge_0_95", "0_90_0_95", "0_75_0_90") for answer in first)):
        return True
    if not first and not staged.get("review"):
        return False
    scope = staged["scope"]
    if scope["preview_revision"] != revision or session["sha256"] != scope["source_sha256"]:
        return False
    counts = staged["material_counts"]
    if (not staged.get("review") or staged["review"].get("choice") != staged["field"]
            or counts.get("review_terminal_matched") != 1 or counts.get("review_asked") != 1
            or not counts.get("review_tools_forwarded")
            or counts["review_tools_forwarded"] != counts.get("review_tools_executed")):
        return False
    # Late confirmations move to a replacement preview. Only its original
    # active registration may carry the investigation of the old position.
    if origin := staged.get("origin"):
        if origin.get("position") != position:
            return False
        from .decisions import import_queue
        original = import_queue._session_state(session["case_id"], origin["import_id"])
        if not original or original["sha256"] != session["sha256"]:
            return False
        revision = import_queue._bound_revision(original)
    if not revision or not position.startswith(revision[:12] + ":"):
        return False
    expected = {k: v for k, v in counts.items() if k != "sampled_rows"}
    attempts = db.q_raw("""select binding_sha256,counts_json from model_attempts
        where case_id=? and domain='import' and position=? and material_sha256=? and runtime_revision=?
          and outcome='suggested' and gate_passed=true""",
        [session["case_id"], position, staged["material_sha256"], staged["runtime_revision"]])
    binding = staged["gate"].get("investigation_binding")
    # Old low-confidence tickets did not distinguish Wiki lookups from
    # deliveries of the target column. Never infer that fact on reopen.
    if staged["field"] == "direction" and (not binding or counts.get("review_column_delivered") != staged["column"]):
        return False
    return any((binding == r["binding_sha256"] if binding else len(attempts) == 1)
               and json.loads(r["counts_json"]) == expected for r in attempts)


TWICE = "use_chosen_twice"


def _chosen_twice(session, revision, position, staged):
    """Whether another column of the same table is staged for a use that cannot stand beside this one.

    A table has one transaction time, and an amount or its split, never both. The two answers contradict each
    other, so neither enters unaided; the user may still take either."""
    scope, covers = staged["scope"], table_import._MODEL_COVERS
    for row in db.q_raw("""select decision_json from import_column_decisions
                           where case_id=? and import_id=? and preview_revision=? and position<>?""",
                        [session["case_id"], session["import_id"], revision, position]):
        other = json.loads(row["decision_json"])
        if (other.get("column") not in (None, staged["column"]) and other.get("field") in covers
                and all(other["scope"].get(key) == scope[key] for key in ("member_path", "header_row"))
                and (staged["field"] in covers[other["field"]] or other["field"] in covers[staged["field"]])):
            return True
    return False


def suggestion(session, revision, position, staged):
    """Use the same eligibility for the visible action and the late batch."""
    if not investigated(session, revision, position, staged):
        return None
    if staged["basis"] == RULE_COLUMN:
        # Entered with its preview or not at all: never an open suggestion.
        return None
    if staged["field"] == "direction" and staged["basis"] != RULED:
        from .decisions import import_queue

        region = import_queue._whole_region(session["case_id"], session["import_id"], staged["scope"], explain_source=True)
        if import_queue._direction_refusal(region, staged["column"], require_pair=False):
            return None
    if (staged["field"] in table_import._MODEL_CONFIRM_HEADINGS and staged["basis"] != RULED
            and (previous_question(staged) or staged["admission"] == "confirm_required")
            and not _confirmation_valid(session, revision, position, staged, explain_source=True)):
        return None
    now = import_agreement.current(staged)
    if (now["admission"] == "auto" and now["proof"]["kind"] == "assessed_column"
            and _chosen_twice(session, revision, position, staged)):
        return import_agreement.suggested(staged, TWICE)
    return now


def _verify_assessed(case_id, import_id, session, position, staged):
    """The same unit, receipt and whole-column check hold on the retained original now.

    The region is the one the evidence reader holds for this preview revision;
    the repreview's own parse then shows that no accepted row changed
    (`check_applied`)."""
    from . import imports
    from .decisions import import_assessed, import_queue, registry

    proof, scope = staged["proof"], staged["scope"]
    if (staged.get("admission") != "auto" or import_assessed.unit_entry(staged) is None
            or import_agreement.withdrawn(staged.get("header_sha256"), staged["field"], staged["column"])
            or not position.endswith(f":{scope['header_row']}:c{staged['column']}")):
        return False
    # A late answer keeps the position it was asked at, and so its receipt.
    attempt = registry.terminal(case_id, "import", position, proof["binding_sha256"])
    if (not attempt or attempt["outcome"] != "suggested" or attempt["gate_passed"] is not True
            or attempt["counts"].get("claim_supported") != 1
            or attempt["material_sha256"] != staged["material_sha256"]
            or attempt["runtime_revision"] != staged["runtime_revision"]):
        return False
    region = import_queue._whole_region(case_id, import_id, scope)
    if not region or staged["header_sha256"] != import_queue._header_digest(region.headings):
        return False
    check = import_assessed.check(case_id, region, staged["field"], staged["column"], imports._table_profile(session))
    if told_by_second_book({"decision": staged}):
        return _still_told(check, proof)
    return check.supported and (check.claim, check.path, check.scope_digest) == (
        proof["claim"], proof["path"], proof["scope_digest"])


def _still_told(check, proof):
    """Second books prove the column now as well. Books that came since may add proof, so the facts need not be the
    same ones: a book gone or one that contradicts leaves the check without support."""
    return check.supported and (check.claim, check.path) == (proof["claim"], proof["path"])


def _verify_column_rule(case_id, import_id, session, staged):
    """The open path still decides the same column, beside the same others, on the retained original now."""
    from . import imports
    from .decisions import import_assessed, import_queue, import_verified

    if (staged.get("admission") != "auto" or import_assessed.unit_entry(staged) is None
            or import_agreement.withdrawn(staged["header_sha256"], staged["field"], staged["column"])):
        return False
    region = import_queue._whole_region(case_id, import_id, staged["scope"])
    return bool(region) and staged["header_sha256"] == import_queue._header_digest(region.headings) and (
        import_verified.holds(region, staged, imports._table_profile(session)))


def _reading(case_id, import_id, session, request, choice, revision, original):
    """One staged unit or day order, settled again over the retained original now; None for a column choice.
    `original` opens the one verified copy a batch of choices reads its members from."""
    from . import imports
    from .decisions import import_queue, import_readings

    rows = db.q_raw("""select preview_revision, decision_json from import_column_decisions
                       where case_id=? and import_id=? and position=?""",
                    [int(case_id), import_id, choice.receipt_id])
    staged = json.loads(rows[0]["decision_json"]) if rows else {}
    if staged.get("kind") != import_readings.KIND:
        return None
    scope = staged["scope"]
    if rows[0]["preview_revision"] != revision or scope["preview_revision"] != revision:
        raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
    profile = imports._table_profile(session)
    # Another original or another parser version is another table: nothing carries over.
    bound = (scope["source_sha256"] == session["sha256"] and staged["proof"].get("parser") == profile
             and not choice.confirmed_by_user)
    entry = {"member_path": scope["member_path"], "header_row": scope["header_row"], "reading": staged["reading"],
             "column": staged["column"], "value": staged["value"], "receipt_id": choice.receipt_id, "decision": staged}
    if staged["reading"] == import_readings.HEADER:
        rows = import_queue.member_rows(original(), session, scope["member_path"], staged["encoding"], staged["sheet"],
                                        scope["region_last_row"], profile) if bound else None
        find = {import_readings.HEADER_VERSION: import_readings.header_row,
                import_readings.OPEN_HEADER_VERSION: import_readings.open_header}.get(staged["proof"].get("version"))
        if (not rows or find is None or find(rows, profile) != scope["header_row"]
                or staged["header_sha256"] != import_queue._header_digest(rows[scope["header_row"]])):
            raise ServiceError(422, "column_decision_unproven", "原件不足以核定这张表的表头行，请重新预览")
        return entry
    region = import_queue._whole_region(case_id, import_id, scope) if bound else None
    if (not region or staged["header_sha256"] != import_queue._header_digest(region.headings)
            or (staged["reading"], staged["column"], staged["value"]) not in import_readings.settle(
                region, profile, frozen_readings(request),
                (lambda factors: import_readings.booked_days(case_id, region, factors))
                if staged["reading"] == import_readings.DAY else None)):
        raise ServiceError(422, "column_decision_unproven", "原件不足以核定这一列的单位或日期顺序，请重新预览")
    return entry


def _staged(case_id, import_id, session, choice, revision, replay_frozen=False):
    from . import imports
    from .decisions import import_assessed

    rows = db.q_raw("""select preview_revision, decision_json from import_column_decisions
                       where case_id=? and import_id=? and position=?""",
                    [int(case_id), import_id, choice.receipt_id])
    if not rows:
        raise ServiceError(422, "column_decision_invalid", "没有这项映射建议，请重新预览")
    staged = json.loads(rows[0]["decision_json"])
    scope = staged["scope"]
    if rows[0]["preview_revision"] != revision or scope["preview_revision"] != revision:
        raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
    if scope["source_sha256"] != session["sha256"] or staged["field"] not in table_import._MODEL_COVERS:
        raise ServiceError(422, "column_decision_invalid", "映射建议与本次原件不符")
    if not (investigated(session, revision, choice.receipt_id, staged)
            or choice.confirmed_by_user and _confirmed_on_source(session, revision, choice.receipt_id, staged)):
        raise ServiceError(422, "column_decision_unproven", "这项建议缺少完整复核，请重新预览核对")
    if staged.get("basis") == RULE_COLUMN:
        if choice.confirmed_by_user or not _verify_column_rule(case_id, import_id, session, staged):
            imports._source(session)
            raise ServiceError(422, "column_decision_unproven", "这项映射的核证已失效，请重新预览")
        return staged
    if (staged.get("proof") or {}).get("kind") == import_assessed.KIND and choice.confirmed_by_user:
        # The user's own confirmation needs no unit; it is checked as any other suggestion is.
        staged = import_agreement.suggested(staged, None)
    proof = staged.get("proof") or {}
    if staged.get("basis") == RULED:
        # The balance-chain rule: proved again over the retained original now.
        if not choice.confirmed_by_user and not _verify_rule(
                case_id, import_id, session, staged):
            raise ServiceError(422, "column_decision_unproven", "余额链认定已失效，请重新预览")
    elif proof.get("kind") == import_assessed.KIND and not choice.confirmed_by_user:
        if (_chosen_twice(session, revision, choice.receipt_id, staged)
                or not _verify_assessed(case_id, import_id, session, choice.receipt_id, staged)):
            # The evidence reader withholds a stale region just like a failed
            # proof. Preserve the source conflict at the confirmation API.
            imports._source(session)
            raise ServiceError(422, "column_decision_unproven", "这项映射的核证已失效，请重新预览")
    elif staged["field"] in table_import._MODEL_CONFIRM_HEADINGS:
        if not choice.confirmed_by_user:
            raise ServiceError(422, "column_decision_unproven", "请在映射格确认这项建议后使用")
        if not _confirmation_valid(session, revision, choice.receipt_id, staged):
            imports._source(session)
            raise ServiceError(422, "column_decision_invalid", "映射建议与本次原件不符")
    if choice.confirmed_by_user and not replay_frozen and told_by_second_book({"decision": staged}):
        # The offer rests on other books of the case, which may be gone since. Once confirmed it is the user's.
        from .decisions import import_party_proof, import_queue
        region = import_queue._whole_region(case_id, import_id, scope)
        if not region or not import_party_proof.verify(case_id, region, staged["column"]).supported:
            raise ServiceError(422, "column_decision_unproven", "佐证这一列的另一本账已有变化，请重新预览核对")
    if staged["field"] == "direction":
        # Late and historical suggestions may predate the sign check. Recheck
        # their original region before a single or batch confirmation.
        from .decisions import import_proofs, import_queue
        readings = json.loads(session["request_json"] or "{}").get(imports.READINGS_KEY) or {}
        try:
            proof = import_proofs.prove(int(case_id), {**scope, "import_id": import_id, "revision": revision,
                                                        "readings": readings}, "direction", staged["column"])
        except (import_proofs.Stale, import_proofs.Unreadable):
            raise ServiceError(409, "ready_evidence_stale", "原件已变化，请重新预览后核对方向") from None
        region = import_queue._whole_region(case_id, import_id, scope)
        if region is None:
            raise ServiceError(409, "ready_evidence_stale", "原件已变化，请重新预览后核对方向")
        refusal = import_queue._direction_refusal(region, staged["column"], require_pair=False)
        if import_proofs.DIRECTION_CONFLICT in (proof.reason, refusal):
            raise ServiceError(422, "column_decision_invalid", "该列的收支方向与本行账面余额增减相反，请改选方向列")
        if refusal:
            raise ServiceError(422, "column_decision_invalid", "无法核对整列收支标记，请重新选择方向列")
    return staged


def _verify_rule(case_id, import_id, session, staged):
    """The balance-chain rule proves the same column, with the same proof, on the retained original now."""
    from . import imports
    from .decisions import import_queue

    region = import_queue._whole_region(case_id, import_id, staged["scope"])
    if not region:
        return False
    chosen, proof = import_queue.balance_rule(region, staged["proof"].get("fields", ()), imports._table_profile(session))
    return bool(proof) and chosen.get(staged["field"]) == staged["column"] and proof == staged["proof"]


def _entry(choice, staged, rejected):
    scope = staged["scope"]
    remembered = staged["basis"] == REMEMBERED
    if choice.confirmed_by_user is True:
        basis = CONFIRMED
    else:
        # Rechecked now: the field's switch and the user's withdrawals may have changed since staging.
        from .decisions import import_assessed, import_proofs

        now = import_agreement.current(staged)
        kind = now["proof"]["kind"]
        if (now["admission"] != "auto" or choice.receipt_id in rejected
                or kind not in (RULE_PROOF, import_assessed.KIND, *import_proofs.WHOLE_COLUMN_KINDS)
                or (kind == RULE_PROOF) != (staged["basis"] == RULED)):
            raise ServiceError(422, "column_decision_unproven", "这项映射尚未核证，请在映射格确认后使用")
        basis = RULE if staged["basis"] in (RULED, RULE_COLUMN) else VERIFIED
    return {"member_path": scope["member_path"], "header_row": scope["header_row"],
            "field": staged["field"], "column": staged["column"], "heading_sha256": staged["heading_sha256"],
            "basis": basis, "model_suggested": basis == CONFIRMED and not remembered,
            "decided_by": REMEMBERED_BY if remembered else RULE_BY if basis == RULE else DECIDED_BY,
            "receipt_id": choice.receipt_id,
            "proof_kind": staged["proof"]["kind"] if basis != CONFIRMED else "none", "decision": staged}


def check_applied(session, request, plan):
    """Every frozen choice must be read as decided in its own region; otherwise nothing is frozen."""
    from .decisions import import_assessed

    check_qualified(request)
    evidence = {(item.get("member_path"), item.get("header_row"), item.get("field"), item.get("column_index"),
                 item.get("basis"))
                for item in (plan or {}).get("mapping_evidence", ())}
    # Columns taken together share one reading: rows one of them opens in its region are not another's change.
    opened, party = import_assessed.opened(frozen(request)), import_assessed.names_party(frozen(request))
    for entry in frozen(request):
        if (entry["member_path"], entry["header_row"], entry["field"], entry["column"], entry["basis"]) not in evidence:
            raise ServiceError(422, "column_decision_not_applied", "映射未能用于所指表区，请重新预览")
    # A column may add its own facts; whatever the preview accepted before still stands.
    if import_assessed.unkept(session, request, plan, [entry["decision"]["proof"]["base"] for entry in frozen(request)
                                                       if _assessed(entry)], opened, party):
        raise ServiceError(422, "column_decision_not_applied", "采用映射会改变原行或其他已核字段，请重新预览")


def check_qualified(request):
    """While the original is read and again inside the write transaction: a calibration or a column withdrawn since
    the freeze refuses the write; the user reviews the preview again."""
    if any(unqualified(entry) for entry in frozen(request)):
        raise ServiceError(409, "preview_history_changed", "自动映射的依据已变化，请重新预览后核对")


def party_regions(session, request):
    """[(entry, its region)] of the columns a second book of the case told, read before the write takes the lock."""
    from .decisions import evidence_import

    found = []
    for entry in frozen(request):
        if not (_assessed(entry) and told_by_second_book(entry)):
            continue
        try:
            region = evidence_import._load(session, entry["member_path"], entry["header_row"],
                                           entry["decision"]["scope"]["region_last_row"])
        except evidence_import.Unavailable:
            region = None
        # Read as it was judged: the column itself still open.
        found.append((entry, region and region._replace(
            decided={n: use for n, use in region.decided.items() if n != entry["column"]})))
    return found


def check_party(case_id, read):
    """Inside the write transaction: the other books still prove each of these columns as they did at the freeze. A
    file proves its own columns; these stand on the rest of the case, which may have changed since."""
    from .decisions import import_party_proof

    for entry, region in read:
        proof, check = entry["decision"]["proof"], import_party_proof.verify(case_id, region, entry["column"])
        if not _still_told(check, proof):
            raise ServiceError(409, "preview_history_changed", "自动映射的依据已变化，请重新预览后核对")


def mapping_without_frozen(request, mapping):
    """The request mapping with the frozen fields' own echo removed, so they keep their basis.

    Defensive: a changed mapping supersedes the frozen choices first, and a
    session mapped by hand asks no questions; an echo of the same mapping is
    not passed to the parser at all."""
    chosen = {entry["field"] for entry in frozen(request)}
    return {field: column for field, column in mapping.items() if field not in chosen}


def receipt(request):
    """Codes only, for the source's receipt and the staged view."""
    return [{"field": entry["field"], "member_path": entry["member_path"], "header_row": entry["header_row"],
             "column": entry["column"], "basis": entry["basis"], "model_suggested": entry["model_suggested"],
             "decided_by": entry["decided_by"], "proof_kind": entry["proof_kind"]}
            for entry in frozen(request)]


def readings_receipt(request):
    """Codes only, for the source's receipt: the units and day orders this import read its original by."""
    from .decisions import import_readings

    return [{"reading": entry["reading"], "member_path": entry["member_path"], "header_row": entry["header_row"],
             "column": entry["column"], "value": entry["value"], "decided_by": "rule",
             "proof_kind": entry["decision"]["proof"]["kind"], "proof_version": entry["decision"]["proof"]["version"],
             "receipt_id": entry["receipt_id"],
             **({"basis": "凭余额先后推定"} if entry["reading"] == import_readings.DAY else {})}
            for entry in frozen_readings(request)]


def listed(request):
    """Frozen and superseded choices in the staged view's shape."""
    from . import import_ready_evidence

    current = request.get(KEY) or {}
    result = []
    for status, items in (("frozen", current.get("decisions", ())),
                          ("superseded", current.get("superseded", ())),
                          ("rejected", current.get("rejected", ()))):
        for entry in items:
            row = {**entry["decision"], "position": entry["receipt_id"], "status": status}
            # A manual confirmation can retain the same original proof.
            # Derive the action from the frozen basis, never the old gate.
            if status == "frozen" and request.get(import_ready_evidence._KEY) and _withdrawable(entry):
                row["agreement"] = {**(row.get("agreement") or {}), "withdrawable": True}
            result.append(row)
    return result
