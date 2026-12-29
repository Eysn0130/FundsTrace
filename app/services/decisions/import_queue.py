"""After a ready ledger preview, ask one question per unresolved physical column.

Only unresolved fields outside manual review are options. Extended fields
must also fit the target heading. Narrowing a choice cannot qualify it for
a single-field measurement. A proposal stays bound to the original region,
physical column and preview revision. First answers alone never change a mapping.
An earlier user confirmation under the same heading row is offered without
calling either model. Late replies survive a commit of the same revision,
but never a new preview, a manual mapping, a failed import or a deleted case.
"""
from bisect import bisect_right
import csv
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import time
import logging
import re
from collections import Counter
from decimal import Decimal
import threading
import zipfile
import zlib

from ... import analysis_snapshot, db, import_originals, table_amount_sign, table_financial, table_import
from ..cases import ServiceError
from ..desktop_model_trial import Choice
from . import calibration, claims, column_evidence, evidence_lines, gates, heading_meaning, import_agreement, import_assessed, import_columns, import_identity, import_options, import_party_proof, import_proofs, investigate, registry, review
from . import procedures, review_trace, shown_text
from .queue import Evidence, Pending, _outcome, for_app, runtime_revision


_log = logging.getLogger(__name__)
DOMAIN = "import"
COLUMN_PROCEDURE = "import-column"
# A preview of a directory can hold many regions; past this many questions the
# rest stay with the rules and the user (each preview asks the same first ones).
MAX_ITEMS = 256
# Columns whose cells are read to see which uses they can have; many are then not asked.
SURVEYED_COLUMNS = 4 * MAX_ITEMS
# Side attribution failed on original headings, too. Keep these roles in
# the deterministic mapper and offer unresolved positions to the user.
# One exception: the other party's account may be asked of a column whose heading
# speaks of the other party and whose use the rule (F85) could not settle. The
# program checks the whole column against the row's own account, and the answer
# is only offered. Under any other heading it is asked where payments of the
# column stand in a second book of the case (import_party_proof): a scope that
# carries `second_book` is such a question.
PARTY_FIELD = import_party_proof.FIELD
RULE_ONLY_FIELDS = import_agreement.SHAPED


def _rule_only(headings):
    """The fields no question asks among these open columns."""
    return RULE_ONLY_FIELDS - ({PARTY_FIELD} if any(map(table_import.party_account_heading, headings)) else set())


def _not_asked(scope, headings):
    """The fields this question never asks."""
    return _rule_only(headings) - ({PARTY_FIELD} if scope.get("second_book") else set())


def _party_shape(region, column):
    """Whether a whole column holds the other parties' accounts: "fits", "misfits" or "too_few"."""
    if not region or column in region.decided or not table_import.party_account_heading(region.headings.get(column, "")):
        return "misfits"
    if table_import._MODEL_COVERS[PARTY_FIELD].intersection(region.decided.values()):
        return "misfits"
    own = [region.cells[n] for n, role in region.decided.items() if role in ("self_account", "self_card")]
    found = table_import.party_account_values([
        ((text or "").strip(), {(cells[i] or "").strip() for cells in own}) for i, text in enumerate(region.cells.get(column, ()))])
    return "too_few" if found is None else "fits" if found else "misfits"


def _private_identity(heading, roles=()):
    return bool(RULE_ONLY_FIELDS.intersection(import_agreement.SHAPED) and import_identity.private(heading, roles))


RULE_ONLY = "field_rule_only"
NEW_COLUMN_SUGGESTED = "new_column_suggested"
COLUMN_ROLE_CONFLICT = "column_role_conflict"
STATUS_UNRESOLVED = "status_unresolved"
registry.register_reasons({RULE_ONLY, NEW_COLUMN_SUGGESTED, COLUMN_ROLE_CONFLICT, STATUS_UNRESOLVED},
                          kind="improvable")
_SCAN_ROWS = 10
_LEDGER_TIME = "trade_time"
# Direction and own identity are often given outside the columns (a declaration,
# split amounts, the file name); they are asked only where rows lack them.
_NEEDS = {"direction": frozenset({"missing_direction", "invalid_direction"}),
          "self_account": frozenset({"missing_identity"}),
          "self_name": frozenset({"missing_identity"})}
_BUCKETS = ((0.95, "ge_0_95"), (0.90, "0_90_0_95"), (import_columns.THRESHOLD, "0_75_0_90"))
THRESHOLD_BASIS = "suggestion_only_unmeasured"
# Review votes are recorded, not adopted, until measured on held-out material.
REVIEW_MEASURED = False
# Only a proposal, never authority to interpret a flag or count a row.
# This review can suggest a value only. A 4B result cannot qualify a 9B answer.
DIRECTION_HINT_VERSION = "direction-confirm-v13-investigated-qwen35-9b"

QUESTION_LIMIT = "question_limit"
# Each reason's class (registry.CLASSES). Material that cannot carry a multi-line
# heading or that many columns is a missing tool: improvable. A region with no
# undecided column left has none for the field: the original cannot settle it.
# The question limit is a budget, and a column decided meanwhile was not asked: unfinished.
registry.register_reasons({"heading_not_single_line", "too_many_columns"}, kind="improvable")
registry.register_reasons({"no_open_columns"}, kind="undecidable")
registry.register_reasons({"column_already_decided", QUESTION_LIMIT, "first_support_low", "first_names_other_meaning",
                           "first_agree_other_meaning", "review_not_yes"})
# An answer whose whole column does not fit is never offered.
SHAPE_VETO = "answer_shape_mismatch"
registry.register_reasons({SHAPE_VETO, import_proofs.DIRECTION_CONFLICT}, kind="improvable")
# Too few values for this role, or the column could not be read back whole:
# the shape cannot be told (coordinator, 2026-12-11: two codes, two classes).
SHAPE_UNTOLD = "answer_shape_undecidable"
registry.register_reasons({SHAPE_UNTOLD}, kind="undecidable")

# Asks of the latest preview per import, kept so the original mapping cell can
# ask again first. Runtime state only: after a restart a new preview asks again.
_plans: dict[str, tuple[int, str, dict]] = {}
# Manual fields and columns past the question limit: (case, revision, {key: position}).
_skipped: dict[str, tuple[int, str, dict]] = {}
# A reopened commit can arrive before the background thread has published
# even an empty plan. This marker grants no authority to submit questions.
_planning: set[tuple[int, str, str]] = set()
_plans_lock = threading.Lock()
_scheduled: list[threading.Thread] = []
_scheduled_lock = threading.Lock()


def _bucket(confidence):
    for floor, code in _BUCKETS:
        if confidence >= floor:
            return code
    return "lt_0_75"


def _unique_fields(summary, *, include_ties=False):
    """Rule assignments by physical column, optionally including all tied candidates."""
    decided = {}
    for proof in summary.get("mapping_evidence", ()):
        try:
            if not include_ties and int(str(proof["candidate_count"])) != 1:
                continue
            key = (proof["member_path"], int(str(proof["header_row"])))
            column = int(str(proof["column_index"]))
        except (KeyError, TypeError, ValueError):
            continue
        decided.setdefault(key, {}).setdefault(column, []).append(proof["field"])
    return decided


def _region_reasons(summary, regions, whole_file):
    """Row reasons per region. Whole-file counts stand for a region only when
    it is the file's only region (`whole_file`); otherwise only the examples,
    which are bounded, place a reason, and an unplaced one asks nothing."""
    reasons = {key: set() for key in regions}
    headers = {}
    for member, header in regions:
        headers.setdefault(member, []).append(header)
    for member in headers:
        headers[member].sort()
    for example in summary.get("unresolved_examples", ()):
        rows = headers.get(example.get("member_path"))
        row = example.get("source_row")
        if not rows or not isinstance(row, int) or (index := bisect_right(rows, row)) == 0:
            continue
        if rows[index - 1] < row:
            reasons[(example["member_path"], rows[index - 1])].add(example.get("reason_code"))
    # The examples end after the first few rows held. What each table's held
    # rows leave open is recorded with the table, whatever its place.
    for document in summary.get("documents", ()):
        for question in document.get(table_import.COLUMN_QUESTIONS, ()):
            if (key := (document["member_path"], question["header_row"])) in reasons:
                reasons[key].add(question["reason_code"])
    if whole_file and len(reasons) == 1:
        [key] = reasons
        reasons[key] |= {code for code, n in summary.get("reason_counts", {}).items() if n}
    return reasons


def _open_fields(unique, reasons, present=frozenset(), *, hints=frozenset()):
    """Fields no rule column covers. `present` holds every field with any rule candidate:
    tied candidates stay with the rules and the user (the write entry refuses them too).
    Two date columns still make a ledger, so a tied time never closes the other fields.
    A tied amount does: which money the row posts is not established."""
    held = {field for fields in unique.values() for field in fields}
    timed = _LEDGER_TIME in held | present
    amounts = table_import._MODEL_COVERS["amount"]
    if timed and held & amounts:
        possible = set(import_columns.FIELDS) | hints
    elif held & amounts and "missing_time" in reasons:
        possible = {"trade_time"}
    elif _LEDGER_TIME in held and "missing_amount" in reasons:
        possible = {"amount"}
    else:
        return []
    return [field for field in import_columns.COLUMN_TARGETS
            if field in possible and not (held | present) & table_import._MODEL_COVERS[field]
            and (field not in _NEEDS or reasons & _NEEDS[field])]


def _missing(fields):
    """The one item a table cannot be booked without, where that is what it lacks, else None."""
    return fields[0] if len(fields) == 1 and fields[0] in ("trade_time", "amount") else None


def _lacks(region, field):
    """Whether this is the one item without which the region books nothing: its column is told by what it
    writes, and only the user, or a proof over the whole table, may place it under an unfamiliar heading."""
    money = {"amount", "income_amt", "expense_amt"}
    given = set(region.decided.values())
    return (field == "trade_time" and "trade_time" not in given and bool(money & given)
            or field == "amount" and "trade_time" in given and not money & given)


def _present_fields(summary):
    """(member, header row) -> every field with a rule candidate, tied or not."""
    present = {}
    for proof in summary.get("mapping_evidence", ()):
        try:
            key = (proof["member_path"], int(str(proof["header_row"])))
        except (KeyError, TypeError, ValueError):
            continue
        present.setdefault(key, set()).add(proof["field"])
    return present


def _columns(cells, header, reserved, *, fixed=None, rows=None):
    """Every physical column of the heading row with the original values of the first three data rows that are not
    blank, or of the given `rows`, blank ones left out."""
    wanted = rows
    headings = {cell["column"]: None if cell.get("present") is False else cell["value"]
                for cell in cells.get(header, ())}
    sample, rows = [], []
    for row in sorted(number for number in cells if number > header and (wanted is None or number in wanted)):
        # The text the preview reads, as str; None only where the row has no such cell.
        values = {cell["column"]: None if cell["value"] is None or cell.get("present") is False
                  else str(cell["value"]) for cell in cells[row]}
        if any(value not in (None, "") for value in values.values()):
            sample.append(row)
            rows.append(values)
        if wanted is None and len(rows) == 3:
            break
    columns = []
    for column, heading in sorted(headings.items()):
        roles = reserved.get(column, ())
        decided = next((role for role in roles if role in import_identity.ROLES), roles[0] if roles else None)
        # Reserved includes ties. Keep them out of the choices without
        # presenting one of their roles as a fact. Never disguise identity.
        if (roles and fixed is not None and decided not in import_identity.ROLES
                and (len(set(roles)) != 1 or decided not in fixed.get(column, ()))):
            decided = import_columns.TIED
        columns.append(import_columns.Column(column, None if heading is None else str(heading),
                                             tuple(row.get(column) for row in rows), decided))
    return columns, sample


def _header_digest(headings):
    """The whole heading row, every cell in its place, as one digest."""
    row = [[column, "" if heading is None else str(heading)] for column, heading in sorted(headings.items())]
    return sha256(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _heading_digest(heading):
    return sha256(heading.strip().encode()).hexdigest()


def _session_state(case_id, import_id):
    rows = db.q_raw("""select import_id, case_id, stage, source_state, sha256, size_bytes, suffix, request_json, expires_at, revoked_revision
                       from import_sessions
                       where import_id=?""", [import_id])
    return rows[0] if rows and rows[0]["case_id"] == int(case_id) else None


def _current(case_id, import_id, revision):
    """The ready manifest for this exact preview revision, or None."""
    from .. import import_ready_evidence, imports

    try:
        session = imports._session(case_id, import_id)
        return session, import_ready_evidence.require_revision(session, revision)
    except ServiceError:
        return None


# Set by a commit on the request it freezes: the preview revision it imported.
# The questions of that preview keep being answered and read after the import
# (a late answer is offered, not applied).
COMMITTED_REVISION = "_column_preview_revision_v1"
_LIVE_STAGES = frozenset({"ready", "parsing", "importing", "done"})


def _stored_revision(session):
    """Retention follows the saved revision, not file availability or expiry."""
    from .. import import_ready_evidence

    if session is None or session["stage"] not in _LIVE_STAGES:
        return None
    request = json.loads(session["request_json"] or "{}")
    return ((request.get(import_ready_evidence._KEY) or {}).get("revision")
            if session["stage"] == "ready" else request.get(COMMITTED_REVISION))


def _bound_revision(session, *, explain=False):
    """A retained question may be displayed only on the same live source."""
    from .. import imports

    revision = _stored_revision(session)
    if not revision:
        return None
    if session["stage"] == "done":
        # A withdrawn or replaced import takes no late answers.
        if not db.q_raw("""select 1 from import_source_operations where case_id=? and source_id=? and active""",
                        [session["case_id"], session["import_id"]]):
            return None
    else:
        try:
            imports.require_replacement(session, json.loads(session["request_json"] or "{}"))
        except ServiceError:
            if explain:
                raise
            return None
        if session["stage"] == "ready":
            if session["source_state"] != "retained" or not session["expires_at"]:
                return None
            if session["expires_at"] <= imports._now():
                if explain:
                    raise ServiceError(409, "ready_evidence_expired", "预览已到期，请按原映射重新预览")
                return None
    return revision


def _live(case_id, import_id, revision, source_sha256=None):
    """Delivery also requires the registered bytes, not just a live preview."""
    from .. import imports

    session = _session_state(case_id, import_id)
    if revision is None or _bound_revision(session) != revision or session["revoked_revision"] == revision:
        return False
    if source_sha256 is None:
        return True
    if session["sha256"] != source_sha256:
        return False
    try:
        imports._source(session)
    except ServiceError:
        return False
    # The read may have waited through a replacement or a withdrawal.
    current = _session_state(case_id, import_id)
    return _bound_revision(current) == revision and current["revoked_revision"] != revision


def _layout(case_id, import_id, preview):
    """The preview's askable regions and their open fields, from the preview and its ready manifest only."""
    from .. import import_ready_evidence

    summary = preview.get("table_summary") or {}
    ready = preview.get("ready_evidence") or {}
    revision = ready.get("revision")
    if not revision or not summary:
        return None
    current = _current(case_id, import_id, revision)
    if current is None:
        return None
    session, manifest = current
    request = json.loads(session["request_json"] or "{}")
    if request.get("_table_overrides"):
        return None
    members = [member["member_path"] for member in summary.get("members", ())]
    regions = {(entry["scope"]["member_path"], entry["scope"]["header_row"]): entry
               for entry in manifest["regions"]
               # Tiered headings are not in the measured material yet.
               if entry["scope"]["header_rows"] == [entry["scope"]["header_row"]]
               and not entry["document"].get("tier_parent_rows")
               and entry["scope"]["member_path"] in members}
    # The first preview samples need not reach the next physical table.
    # Use the bound layout, never a header inferred from another member.
    every = {(entry["scope"]["member_path"], entry["scope"]["header_row"]) for entry in manifest["regions"]}
    for entry in manifest.get("layout_members", ()):
        scope = entry["scope"]
        member = scope["member_path"]
        for header in scope["header_rows"]:
            every.add((member, header))
            if member in members and not entry["document"].get("tier_parent_rows") and header < scope["source_rows"]:
                regions.setdefault((member, header), entry)
    for entry in manifest.get(import_ready_evidence.FURTHER, ()):
        key = entry["scope"]["member_path"], entry["scope"]["header_row"]
        every.add(key)
        if key[0] in members:
            regions.setdefault(key, entry)
    unique = _unique_fields(summary)
    reasons = _region_reasons(summary, every, len(every) == 1 and manifest.get("all_regions_sampled"))
    present = _present_fields(summary)
    # Tied rule candidates are not safe targets for an unrelated field
    # either. Use the preview's exact region width for the progress count.
    reserved = _unique_fields(summary, include_ties=True)
    documents = {doc["member_path"]: doc for doc in summary.get("documents", ())}
    open_cells = []
    for key in sorted(regions, key=lambda key: (members.index(key[0]), key[1])):
        member, header = key
        document = documents[member]
        labels = document.get("region_columns", {}).get(str(header))
        if not isinstance(labels, list):
            labels = document["columns"]
        # Withhold the same physical columns from targets and context even
        # when the reader's composite label differs from the raw header cell.
        private = {n for n, label in enumerate(labels, 1)
                   if _private_identity(label, reserved.get(key, {}).get(n, ()))}
        targets = [n for n in range(1, len(labels) + 1) if n not in reserved.get(key, {})]
        if not targets:
            continue
        targets = [n for n in targets if n not in private]
        # Complete ledgers often have dozens of unrelated metadata columns.
        # A missing optional field opens only the physical columns with a
        # relevant heading. Never read the source on this request path.
        # A note about another subject (网点备注) stays among the open columns: only its answer is ruled out (_column_roles).
        headings = {n: labels[n - 1].removesuffix(f" [列{n}]") for n in targets}
        hints = {n: _open_uses(heading, summary["profile"])
                 or tuple(filter(None, [table_import.unfamiliar_use(heading, present.get(key, ()), summary["profile"])]))
                 for n, heading in headings.items()}
        fields = _open_fields(unique.get(key, {}), reasons[key], present.get(key, set()),
                              hints={field for names in hints.values() for field in names})
        if not fields:
            continue
        held_back = _rule_only(labels[n - 1].removesuffix(f" [列{n}]") for n in targets)
        askable = set(fields) - held_back
        if not askable.intersection(import_columns.FIELDS):
            # The item a table cannot be booked without is asked of any open column written as one (plan).
            targets = [n for n in targets if askable.intersection(hints[n]) or askable == {_missing(fields)}]
        elif not askable.intersection(set(import_columns.FIELDS) - {PARTY_FIELD}):
            # Only the other party's account is open beside optional fields: other columns are asked for theirs alone.
            targets = [n for n in targets if askable.intersection(hints[n])
                       or table_import.party_account_heading(labels[n - 1].removesuffix(f" [列{n}]"))]
        open_cells.append((key, fields, targets, private, held_back))
    return session, manifest, revision, members, regions, reserved, open_cells


# A note or channel can describe an earlier posting or opening an account.
# Match the whole subject so a customer note or a current transaction survives.
_OTHER_NOTE = re.compile(
    r"(?:(?:[上下前后另]一?[笔次](?:交易|业务|转账|支付|汇款)?|原(?:交易|业务|转账|支付|汇款)"
    r"|(?:[账帐]户)?(?:开户|开卡|办卡))的?"
    r"(?:摘要|附言|附注|附记|用途|事由|备注|(?:交易)?(?:描述|内容|说明)|渠道|通道|办理方式|支付方式|结算方式|交易类别|业务类别)"
    r"|(?:银行|个人|单位|本方|对方)?[账帐]户的?(?:用途|事由|备注|附注|附记)"
    r"|(?:交易|营业|开户|经办|受理|办理)?网点的?(?:摘要|附言|附注|附记|用途|事由|备注|交易描述|交易内容|交易说明)"
    r"|(?:交易|业务|记账|支付|汇款|转账)?(?:时间|日期|类型|渠道|金额|余额|手续费)的?(?:摘要|备注|附注|附记))"
    r"(?:信息|内容|说明|栏|名称|类型)?")


def _column_roles(heading, profile, decided=()):
    """The uses a heading allows; an unfamiliar one, the item its region (the `decided` fields) lacks altogether."""
    roles = _open_uses(heading, profile)
    if not roles and decided and (field := table_import.unfamiliar_use(heading, decided, profile)):
        return (field,)
    if ("summary" in roles or "channel" in roles) and _OTHER_NOTE.fullmatch(table_import._norm(heading)):
        return tuple(role for role in roles if role not in {"summary", "channel"})
    return roles


def plan(case_id, import_id, preview, *, layout=None):
    """The physical questions and manual positions of one ready preview."""
    from .. import import_ready_evidence, imports

    if layout is None:
        layout = _layout(case_id, import_id, preview)
    if layout is None:
        return [], []
    session, manifest, revision, members, regions, reserved, open_cells = layout
    if not _live(case_id, import_id, revision):
        return [], []
    profile = imports._table_profile(session)
    readings = json.loads(session["request_json"] or "{}").get(imports.READINGS_KEY) or {}
    ends = _region_ends(manifest, preview.get("table_summary") or {})
    asks, skipped, opened, wanted, columns_seen = [], [], [], {}, 0
    fixed = _unique_fields(preview.get("table_summary") or {})
    unread_currency = (preview.get("table_summary") or {}).get("reason_counts", {}).get("invalid_currency")
    for (member, header), fields, targets, private, held_back in open_cells:
        entry = regions[(member, header)]
        prefix = f"{revision[:12]}:{members.index(member)}:{header}:"
        skipped.extend((prefix + field, (member, header, field), RULE_ONLY)
                       for field in fields if field in held_back)
        # What 币种名称 writes is read on every row, bound or not (table_import._unbound_currency_reading): there is nothing
        # to ask, unless some row of the file kept a currency that could not be read.
        fields = tuple(field for field in fields if field not in held_back and (field != "currency" or unread_currency))
        if not fields or not targets:
            continue
        if columns_seen >= SURVEYED_COLUMNS:
            skipped.extend((prefix + f"c{n}", (member, header, f"C{n}"), QUESTION_LIMIT) for n in targets)
            continue
        last = ends.get((member, header))
        if last is None:
            last = min((row - 1 for other, row in regions if other == member and row > header), default=None)
        boundary = last if last is not None else max(entry["scope"]["sample_rows"], default=header)
        rows = set(range(header, min(boundary, header + _SCAN_ROWS) + 1))
        with imports._source(session, snapshot=True) as snapshot:
            cells = import_ready_evidence._cells(snapshot, session, entry, rows, profile, physical_presence=True)
        columns, sample = _columns(cells, header, reserved.get((member, header), {}),
                                   fixed=fixed.get((member, header), {}))
        scope = {"source_sha256": session["sha256"], "member_path": member, "header_row": header,
                 "region_last_row": last, "preview_revision": revision,
                 "sample_rows": sample, "first": len(sample), "readings": readings}
        headings = {column.column: column.heading or "" for column in columns}
        columns = [item for item in columns if item.column not in private]
        summary = preview["table_summary"]
        # Neither a memo nor a channel can clear an opaque posting status. Use the
        # complete count, never the sampled reasons: a single posted row can
        # still gain a memo. A balance can help even an unposted observation.
        size = summary.get("record_total")
        all_status_held = (type(size) is int and size > 0 and summary.get("accepted") == 0
                           and summary.get("unresolved") == size
                           and summary.get("reason_counts") == {"unknown_status": size})
        scope.update(decided=set(reserved.get((member, header), {})), region_fields=fields)
        given = {field for uses in reserved.get((member, header), {}).values() for field in uses}
        possible = {}
        for n in targets:
            position = prefix + f"c{n}"
            key = (member, header, f"C{n}")
            if n not in headings:
                skipped.append((position, key, "no_open_columns"))
                continue
            if _private_identity(headings[n], reserved.get((member, header), {}).get(n, ())):
                skipped.append((position, key, RULE_ONLY))
                continue
            # Only extended roles require a compatible heading. In particular
            # a column under an unfamiliar heading can still hold the directions.
            roles = _column_roles(headings[n], profile, given)
            named = tuple(field for field in fields if field == PARTY_FIELD and table_import.party_account_heading(headings[n])
                          or field != PARTY_FIELD and field in import_columns.FIELDS or field in roles)
            # A heading that names another day or sum (起息日) is not asked for this one.
            named = tuple(field for field in named if not import_assessed.names_other(field, headings[n], profile))
            # The one item the table lacks may stand under any other heading: there the cells must speak for it.
            lacking = _missing(fields)
            if lacking and import_assessed.names_other(lacking, headings[n], profile):
                lacking = None
            if named or lacking:
                possible[n] = named, tuple(field for field in fields if field in named or field == lacking)
            else:
                skipped.append((position, key, COLUMN_ROLE_CONFLICT))
        if possible:
            columns_seen += len(possible)
            seen = {n: import_options.Column(uses) for n, (_named, uses) in possible.items()}
            for row in sorted(cells.keys() - {header}):
                for cell in cells[row]:
                    if cell["column"] in seen:
                        seen[cell["column"]].add(row, cell["value"])
            if last is not None and last > header:
                wanted[member, header] = last, {n: uses for n, (_named, uses) in possible.items()}
            opened.append((member, header, prefix, columns, scope, headings, possible, seen, all_status_held))
    whole = import_options.survey(session, wanted, lambda: _live(case_id, import_id, revision))
    if not _live(case_id, import_id, revision):
        return [], []
    for member, header, prefix, columns, scope, headings, possible, seen, all_status_held in opened:
        # A region that cannot be read whole leaves only its first rows to go by.
        read = whole.get((member, header))
        spread = _spread(session, regions[(member, header)], profile, columns, scope, read, possible,
                         (reserved.get((member, header), {}), fixed.get((member, header), {}))) if read else {}
        for n, (named, uses) in possible.items():
            position, key, column = prefix + f"c{n}", (member, header, f"C{n}"), (read or seen)[n]
            choices = tuple(field for field in uses if column.allows(field, whole=read is not None)
                            and (field in named or column.speaks_for(field)))
            if "direction" in choices and column.only_words and set(_open_uses(headings[n], profile)) - {"direction"}:
                choices = tuple(field for field in choices if field != "direction")
            if read is not None and column.blank:
                # An empty column tells nothing of its use.
                skipped.append((position, key, SHAPE_UNTOLD))
            elif not choices and uses == ("trade_no",) and read is not None and column.counts_rows:
                continue  # a row counter, kept as its own column: nothing is left open there
            elif not choices:
                skipped.append((position, key, SHAPE_VETO if named else COLUMN_ROLE_CONFLICT))
            elif all_status_held and set(choices) <= {"summary", "channel"}:
                skipped.append((position, key, STATUS_UNRESOLVED))
            elif choices == ("trade_no",):
                # Nothing the program checks tells a serial number (import_assessed.FIELDS), so no answer could be taken.
                # The column stays with the original row and the user may choose it.
                skipped.append((position, key, RULE_ONLY))
            elif len(asks) >= MAX_ITEMS:
                skipped.append((position, key, QUESTION_LIMIT))
            else:
                unread = {field: stated for field in choices if read is not None and (stated := column.stated(field))}
                shown, sample = spread.get(n) if "direction" in choices and n in spread else (columns, scope["sample_rows"])
                asks.append((position, key, shown, {**scope, "sample_rows": sample, "fields": choices, "unread": unread}, headings))
    asked = {key for _, key, *_ in asks}
    for ask in _party_asks(case_id, import_id, preview, session, manifest, revision, members, regions, reserved, ends, readings, profile):
        if ask[1] not in asked and len(asks) < MAX_ITEMS:
            asks.append(ask)
            skipped = [item for item in skipped if item[1] != ask[1]]
    return asks, skipped


def _party_asks(case_id, import_id, preview, session, manifest, revision, members, regions, reserved, ends, readings, profile):
    """The questions for the other party's account: one column of a table that names none, whose cells are the accounts
    of the books that write the same payments (import_party_proof). The count is taken before anything is asked."""
    from .. import import_ready_evidence, imports

    asks, started = [], time.monotonic()
    wanted = {"trade_no", "trade_time", "counter_name"}
    documents = {document["member_path"]: document for document in preview["table_summary"].get("documents", ())}

    def speaks(key):
        """Whether an open column of the region has a heading the question may be asked under."""
        document, uses = documents.get(key[0]) or {}, reserved.get(key, {})
        labels = (document.get("region_columns") or {}).get(str(key[1]))
        labels = labels if isinstance(labels, list) else document.get("columns") or ()
        return any(n not in uses and import_party_proof.heading_speaks(label.removesuffix(f" [列{n}]"))
                   for n, label in enumerate(labels, 1))

    likely = [key for key in sorted(regions, key=lambda key: (members.index(key[0]), key[1]))
              if ends.get(key, 0) - key[1] >= import_party_proof.LEAST_ROWS
              and wanted <= (held := {field for uses in reserved.get(key, {}).values() for field in uses})
              and not held & table_import._MODEL_COVERS[PARTY_FIELD] and speaks(key)]
    if not likely or not db.q_raw("select 1 from flows where case_id=? and coalesce(trade_no,'')<>'' limit 1", [int(case_id)]):
        return []
    for member, header in _affordable(preview, likely):
        if time.monotonic() - started > RULE_SECONDS:
            break
        scope = {"source_sha256": session["sha256"], "member_path": member, "header_row": header,
                 "region_last_row": ends[member, header], "preview_revision": revision}
        if not (region := _whole_region(case_id, import_id, scope)):
            continue
        told = import_party_proof.proved(case_id, region)
        if len(told) != 1:
            continue
        [(column, check)] = told
        if not heading_meaning.asks(heading_meaning.PARTY_ACCOUNT, region.headings[column], "several"):
            continue  # The column stays open for the user.
        entry, decided = regions[member, header], reserved.get((member, header), {})
        with imports._source(session, snapshot=True) as snapshot:
            cells = import_ready_evidence._cells(snapshot, session, entry, set(range(header, min(ends[member, header], header + _SCAN_ROWS) + 1)),
                                                 profile, physical_presence=True)
        columns, sample = _columns(cells, header, decided, fixed=_unique_fields(preview["table_summary"]).get((member, header), {}))
        asks.append((f"{revision[:12]}:{members.index(member)}:{header}:c{column}", (member, header, f"C{column}"), columns, {
            **scope, "sample_rows": sample, "first": len(sample), "readings": readings, "decided": set(decided), "unread": {},
            "region_fields": (PARTY_FIELD,), "fields": (PARTY_FIELD,),
            "second_book": {name: check.facts[0].numbers[name] for name in ("rows", "parties", "silent")}}, {item.column: item.heading or "" for item in columns}))
    return asks


def _spread(session, entry, profile, columns, scope, read, possible, given):
    """{column: (columns, rows)} for the questions about a flag whose first rows do not show what it says: the
    rows of each of its values, read back from the retained original in one pass."""
    from .. import import_ready_evidence, imports

    header, first = scope["header_row"], scope["sample_rows"]
    wanted = {n: rows for n, (named, uses) in possible.items() if "direction" in uses and read[n].allows("direction") and (
        "direction" in named or read[n].speaks_for("direction")) and (
        rows := import_columns.flag_rows(first, read[n].places)) != list(first)}
    if not wanted:
        return {}
    kept, (reserved, fixed) = {column.column for column in columns}, given
    try:
        with imports._source(session, snapshot=True) as snapshot:
            cells = import_ready_evidence._cells(snapshot, session, entry, {header}.union(*wanted.values()), profile,
                                                 physical_presence=True)
    except (*_READ_ERRORS, ServiceError):
        return {}
    found = {}
    for n, rows in wanted.items():
        shown, sample = _columns(cells, header, reserved, fixed=fixed, rows=frozenset(rows))
        # The question keeps its first rows in their place: the other columns show only these.
        if sample[:len(first)] == list(first):
            found[n] = [item for item in shown if item.column in kept], sample
    return found


def _first_only(columns, scope):
    """The packet of a question that asks for no flag any more: its first rows alone, as it always was."""
    first = scope["first"]
    return ([item._replace(values=item.values[:first]) for item in columns],
            {**scope, "sample_rows": scope["sample_rows"][:first]})


def _question(target_column, columns, fields, header, sample, *, region_fields=None, unread=None, first=3, second_book=None):
    # Preserve original numbering and compare other relevant columns without
    # lending the models a rule-only identity as a target or context.
    # Asked whose account a column holds, they are shown that one column.
    columns = [item for item in columns if second_book and item.column == target_column
               or not _private_identity(item.heading, (item.decided,))]
    if not any(item.column == target_column for item in columns):
        return RULE_ONLY
    return import_columns.column_material(target_column, columns, fields, header_row=header, sample_rows=sample,
                                          version=import_columns.COLUMN_VERSION, region_fields=region_fields, first=first,
                                          unread={field: unread[field] for field in fields if field in (unread or {})},
                                          second_book=second_book)


# What the review is shown for an identity heading that is no known label.
_IDENTITY_HEADING = "〔身份列，表头未展示〕"


def _table_headings(headings, target_column):
    """(the headings of the table in column order, the asked column) for a review that asks what one of them names
    (`heading_meaning`, `table`). An identity column's heading is shown only where it is a known label: any other
    may hold the name or number itself. The asked heading stands whole: the question quotes it."""
    shown = []
    for column in range(1, max(headings) + 1):
        heading = headings.get(column)
        # A long run of digits is a value under any heading.
        value = _private_identity(heading) and not import_identity.plain_label(heading) or re.search(
            r"\d{8}", re.sub(r"[\W_]", "", str(heading or "")))
        shown.append(_IDENTITY_HEADING if value and column != target_column else heading)
    return shown, target_column


_NO_SAMPLES = "本题没有附样值，可用工具查看各列的原格。身份列只列出表头，不在补查范围内。\n"


def _column_tool(target, allowed, check, entry, sample_rows, *, omitted=False, asked=None):
    """Return omitted first-packet samples or one selected ledger cell of an open column. `asked` is the column
    the question is about: only its cells are text the question needs (`import_columns.column_line`)."""
    from .. import import_ready_evidence, imports
    from . import evidence, evidence_import

    schema = evidence_import.schema("column_profile", allowed)
    header, last = target["header_row"], target["region_last_row"]
    samples = tuple(sample_rows)
    if not omitted:
        first = max(samples, default=header) + 1
        schema["properties"]["row"] = {"type": "integer", "minimum": first, "maximum": last}
        schema["required"].append("row")
        description = f"按首包前三行样值之后的物理行号（{first} 至 {last}）和列号查一笔流水的原格与表头，可核对样值外的反例。"
    else:
        description = "按列号补查首包因篇幅省略的参照列原表头和同一组样格。"

    def read(binding, arguments):
        if not investigate._fits(arguments, schema):
            raise evidence_import.ArgumentError("仅限本题给出的行列范围。")
        column = arguments["column"]
        check(binding)
        member = target["member_path"]
        if column not in allowed or entry is None or entry["scope"]["member_path"] != member:
            raise evidence.Unavailable("stale")
        rows = samples
        if not omitted:
            row = arguments["row"]
            # The parsed region establishes row eligibility only. In a
            # workbook its values can be formula results, not source text.
            if row not in evidence_import._read(binding, allow_committed=True).rows:
                raise evidence_import.ArgumentError("该位置不是本表区的流水行。")
            rows = (row,)
        try:
            session = imports._session(target["case_id"], target["import_id"])
            check(binding)
            with imports._source(session, snapshot=True) as snapshot:
                cells = import_ready_evidence._cells(snapshot, session, entry, {header, *rows},
                                                    imports._table_profile(session), physical_presence=True)
        except ServiceError:
            raise evidence.Unavailable("source_unreadable") from None
        columns, physical_rows = _columns(cells, header, {})
        item = next((v for v in columns if v.column == column), None)
        if not item or _private_identity(item.heading) and item.column != asked or tuple(physical_rows) != rows:
            raise evidence.Unavailable("stale")
        check(binding)
        text = import_columns.column_line(item, "参照", header, rows, asked=asked)
        if len(text) > import_columns.MAX_MATERIAL_CHARS:
            raise evidence.Unavailable("outside_limits")
        places = tuple((member, row, column) for row in (header, *rows))
        # A cell with words the question does not need is named, not shown, and so is one left out for a
        # sentence about the review: neither is original content read.
        kept_back = 0 if asked is None else import_columns.withheld(item, asked)
        heading_held = asked is not None and item.heading is not None and shown_text.kept(item.heading)[1] > 0
        written = sum(value is not None and bool(str(value).strip()) for value in item.values)
        kind = (evidence.OriginalCells if len(item.values) == len(rows) and written > kept_back - heading_held
                else evidence.Finding)
        # Cite every requested location, including an absent header, but
        # never count an absent cell as delivered original content.
        present = sum(v is not None for v in (item.heading, *item.values)) - kept_back
        return kind(text, {"sample_rows": len(rows), "present_cells": present}, places, False)

    return evidence.Tool(import_columns.MAX_MATERIAL_CHARS, read, description, schema)


def _item(case_id, import_id, revision, policy, analysis, position, target_column, columns, scope, headings, service, entry):
    runtime = service._runtime
    narrowed = scope["fields"] != scope["region_fields"]
    review_measured = REVIEW_MEASURED and not narrowed
    asked = _question(target_column, columns, scope["fields"], scope["header_row"], scope["sample_rows"],
                      region_fields=scope["region_fields"] if narrowed else None, unread=scope.get("unread"),
                      first=scope["first"], second_book=scope.get("second_book"))
    binding = {"source_revision": scope["source_sha256"], "analysis_revision": analysis, "policy": policy,
               "packet_version": import_columns.COLUMN_VERSION, "column_context": "roles-and-memory-v9",
               "question_version": import_columns.COLUMN_VERSION, "fields": ",".join(scope["fields"]),
               "threshold": str(import_columns.THRESHOLD), "preview_revision": revision}
    if narrowed:
        binding["question_version"] = import_columns.SCOPED_QUESTION_VERSION
        binding["region_fields"] = ",".join(scope["region_fields"])
    if scope.get("second_book"):
        binding["question_version"] = import_columns.SECOND_BOOK_QUESTION
        binding["heading_meaning"] = heading_meaning.version(heading_meaning.PARTY_ACCOUNT)
    if "direction" in scope["fields"]:
        binding["proof_version"] = import_proofs.PROOF_VERSION
        if DIRECTION_HINT_VERSION and not narrowed:
            binding["direction_hint"] = DIRECTION_HINT_VERSION

    def rebind():
        nonlocal unit, calibrated, reviews_calibrated
        # The unit an assessed conclusion must be calibrated under before it may enter without the user.
        unit = (DOMAIN, import_assessed.question(narrowed, bool(scope.get("second_book"))),
                calibration.model_revision(runtime(), review.REVIEW_VERSION))
        calibrated = calibration.binding(*unit)
        reviews_calibrated = calibration.reviews_measured(*unit)

    # The whole-column check of each answer that reached it, and the calibrated entry it passed.
    checks, granted = {}, {}
    unit = calibrated = reviews_calibrated = None
    rebind()

    def evidence():
        if isinstance(asked, str):
            return asked
        if not _live(case_id, import_id, revision):
            return "stale"
        if (calibration.model_revision(runtime(), review.REVIEW_VERSION) != unit[2]
                or calibration.binding(*unit) != calibrated):
            return "stale"
        if _not_asked(scope, [headings[target_column]]).intersection(scope["fields"]):
            return RULE_ONLY
        # Availability can change without a change to runtime.facts(). Bind
        # each submission independently; the queue compares the frozen copy
        # again before the lease and at adoption.
        current = {**binding, "review": review.binding(runtime(), measured=review_measured)}
        if calibrated != "unmeasured":
            current["calibration"] = calibrated
        if current["review"] != "none":
            from . import evidence_import
            current.update(investigation=investigate.VERSION, column_tools=evidence_import.VERSION,
                           column_evidence=column_evidence.VERSION,
                           procedure=procedures.digest(heading_meaning.PARTY_ACCOUNT.procedure if scope.get("second_book")
                                                       else COLUMN_PROCEDURE), delivery=procedures.DELIVERY)
        # What a model is shown of a cell decides its answer: the rule's version is part of what was asked.
        current["shown_text"] = shown_text.VERSION
        return Evidence(current, asked.sha256)

    # The answer column's shape, judged when the answer
    # is in and before adoption: reading the whole region back can take as long
    # as the preview's parse and must not run under the database lock adoption holds.
    shapes = {}

    def assess(field):
        """`claims.Verified` over the whole region, or "stale"."""
        region = _whole_region(case_id, import_id, scope)
        if region is None or not active():
            return "stale"
        return import_assessed.check(case_id, region, field, target_column, policy)

    def reviewed(result):
        """Whether the reviewer's answer may stand: its unit's own review threshold, the target column
        read in the investigation and the program's whole-column check. Otherwise the answer keeps the
        treatment of an unmeasured one."""
        if (not reviews_calibrated or result.answer not in scope["fields"] or result.confidence is None
                or not result.terminal_matched or not result.witness_delivered):
            return False
        checks[result.answer] = check = assess(result.answer)
        if isinstance(check, str):
            return check
        found = calibration.checked_unit(DOMAIN, check, *unit[1:])
        if found is None or found.review_threshold is None or result.confidence < found.review_threshold:
            return False
        granted[result.answer] = found
        return True

    def material(decision):
        column = decision.payload["column"]
        return {"header_sha256": _header_digest(headings), "heading_sha256": _heading_digest(headings[column]),
                "material_sha256": decision.material_sha256,
                "material_counts": {**decision.counts, "sampled_rows": list(scope["sample_rows"])}}

    def active():
        # The gateway calls this before sending a turn and signing off the
        # receipt. A change after an evidence read also revokes delivery.
        return (not service._cancelled_now(item)
                and _live(case_id, import_id, revision, scope["source_sha256"])
                and not service._cancelled_now(item))

    readings_receipt = {}
    # The two first models' readings of the heading and what they allow (`heading_meaning`), of the running attempt.
    named_as = {}

    def party_lines():
        """The program's lines about the column as the other party's account, read anew: none where the original cannot
        be read whole, None when the preview moved on."""
        region = _whole_region(case_id, import_id, scope)
        if region is None or not active():
            return None
        return column_evidence.party_lines(case_id, region, target_column) if region else ()

    def named(provider, evidence):
        """(the first answers of a second-book question, whether no review is asked). The two models
        are asked what the heading names, not which use the column has (heading_meaning); the program forms this
        question's answers from their readings."""
        kind = heading_meaning.PARTY_ACCOUNT
        # `possible` counted three different whole numbers in the column.
        found = heading_meaning.ask(provider, kind, [(headings[target_column], "several")], active)
        if found is None:
            return "stale", True
        [readings] = found
        readings_receipt.update(readings.receipt())
        measured = unit[2] and calibration.lookup(DOMAIN, import_assessed.CLAIM, import_party_proof.PATH, *unit[1:])
        plan = heading_meaning.plan(kind, readings, measured.first_threshold if measured else None)
        outcome = plan.outcome
        # Where the judges' lines stop the question, the case's books may still carry it without them: the review is
        # then asked all the same, and its yes is an offer for the user, never written (`looked_at`). Where both judges
        # surely name another meaning not even that: what the review found stays with the attempt. A held-out run
        # asks about those cases in a pass of its own, after its counted part.
        named_as.update(readings=readings, outcome=outcome, recovered=False)
        if not plan.first_yes and not plan.ask_review and not heading_meaning.HELD_OUT and evidence.binding["review"] != "none":
            if (lines := party_lines()) is None:
                return "stale", True
            named_as["recovered"] = column_evidence.bears_alone(lines)
        first = heading_meaning.Formed({
            tag: Choice(PARTY_FIELD if reading.meaning == kind.yes else import_columns.ABSTAIN,
                        0. if reading.meaning is None else reading.confidence) for tag, reading in readings.items()})
        if plan.first_yes:
            gate = gates.Gate(True, PARTY_FIELD, None)
        elif not plan.ask_review and not named_as["recovered"]:
            # No review could change it: both name something else, or one gives the other party too little support or
            # names something else too surely (`may_write` says which).
            gate = gates.Gate(False, None, "first_abstained" if outcome.state == "agreed" and
                              outcome.meaning != kind.yes else
                              heading_meaning.may_write(kind, outcome, review_yes=True, proved=True)[1])
        else:
            gate = gates.first_agreement(first, threshold=(heading_meaning.held_out() if heading_meaning.HELD_OUT else
                                                           heading_meaning.product(measured.first_threshold if measured else None))
                                         ["threshold"], abstain=(import_columns.ABSTAIN,))
            if gate.passed:  # The two agree, but the form lets no agreement write without the review.
                gate = gates.Gate(False, None, "review_not_yes")
        # Marked in its counts: a table can ask about other columns as well, and a report has to tell them apart.
        return (import_columns.Decision(gate, first, {**asked.counts, "party_question": 1}, asked.sha256,
                                        {"field": PARTY_FIELD, "column": asked.column} if gate.passed else None),
                not plan.ask_review and not named_as["recovered"])

    def path_ended(decision, reason, counts, accepts=False, **said):
        """The attempt after its review: `reason` why the review path gives no yes, None for a yes.

        In a held-out run a review that came to its end leaves `review_path_accepts`, 1 or 0: what this path alone
        gives; `review_path_<reason>` beside a 0 says why. One that did not end leaves none. Only there is the review
        also asked where the first models agree (`heading_meaning.plan`). Their agreement then stays the answer. A
        review that did not come to its end is asked again there too: finished without it, the attempt would hide that
        this case was never measured."""
        # `review_invalid` is here the model's own bad answer (`looked_at`): asked again it is the same.
        ended = not reason or reason == "review_invalid" or _outcome(reason)[0] in registry.SETTLED and (
            reason != "investigation_tool_failed")
        if heading_meaning.HELD_OUT and ended:
            counts = {**counts, "review_path_accepts": int(accepts), **({f"review_path_{reason}": 1} if reason else {})}
            if decision.gate.passed:
                return replace(decision, counts=counts)
        return replace(decision, counts=counts, **said,
                       review_gate=gates.Gate(False, None, reason) if reason else gates.Gate(True, PARTY_FIELD, None))

    def refused_by_program(decision, reason, counts, looked=None):
        """The review of a second-book question that the program's own comparisons end, through the form's gate like every
        other, so that a held-out run sees how it ended. Counted by its reason: a right column can be refused as well."""
        gate = heading_meaning.review_gate(heading_meaning.PARTY_ACCOUNT, heading_meaning.Reviewed(
            None, None, look=looked and looked.answer, looked=looked is not None, refused=reason), measured=True, cited=True)
        return path_ended(decision, gate.reason, {**counts, **({f"review_look_{looked.answer.lower()}": 1} if looked else {})})

    def looked_at(provider, decision, tools, schemas, target, context, witness):
        """A second-book question after the first models left it open. The review looks at the table with its tools,
        then answers what the heading names in both option orders; a yes needs all three (`heading_meaning`), and
        the program's own proof."""
        kind, heading, table = heading_meaning.PARTY_ACCOUNT, headings[target_column], _table_headings(headings, target_column)
        first = heading_meaning.formed(kind, named_as["readings"])
        # The program's comparisons, before the model looks: one against the column ends the question here, and no
        # answer can bring it back (`evidence_lines`). The same lines stand in front of the look and of both answers.
        if (lines := party_lines()) is None:
            return "stale"
        if not lines:
            return path_ended(decision, "investigation_tool_failed", decision.counts)
        if any(line.stands == evidence_lines.AGAINST for line in lines):
            return refused_by_program(decision, evidence_lines.CONTRADICTED, decision.counts)
        card = evidence_lines.cards({kind.yes: lines}, kind.meanings)
        looked = heading_meaning.look(provider, kind, heading, "several", replace(decision, first=first), tools, schemas,
                                      target, active, context=context, witness=witness, table=table, card=card,
                                      verdict=evidence_lines.spec({kind.yes: lines}, column_evidence.needs),
                                      trace=review_trace.sink(DOMAIN, active))
        if looked is None or not active():
            return "stale"
        result = looked.result
        counts = {**decision.counts, **result.counts, **evidence_lines.cited_counts(result.verdict.basis if result.verdict else ()),
                  "rows_unchecked": column_evidence.rows_unchecked(lines),
                  **({"review_column_delivered": target_column} if result.witness_delivered else {})}
        if looked.reason:
            return path_ended(decision, looked.reason, counts)
        if looked.answer == kind.yes and (refused := evidence_lines.refusal(
                lines, result.verdict.basis if result.verdict else (), column_evidence.needs(lines))):
            return refused_by_program(decision, refused, counts, looked=looked)
        found = heading_meaning.ask_review(provider, kind, heading, "several", active, looked=looked, table=table, card=card)
        if found is None or not active():
            return "stale"
        if found.failure == "review_invalid" and not review.refused_answer(provider):
            # The host or its protocol failed, not the model's answer: as for the look, nothing was served.
            found = found._replace(failure="investigation_unserved")
        # What each of the three named, as counts: the receipt of an attempt holds no text.
        counts.update({f"review_{part}_{named.lower()}": 1 for part, named in (
            ("look", found.look), ("forward", found.forward), ("backward", found.backward)) if named})
        checks[PARTY_FIELD] = check = assess(PARTY_FIELD)
        if isinstance(check, str):
            return check
        entry_ = calibration.checked_unit(DOMAIN, check, *unit[1:])
        measured = heading_meaning.review_measured(entry_)
        cited = result.terminal_matched and result.witness_delivered
        gate = heading_meaning.review_gate(kind, found, measured=measured, cited=cited)
        # Without a measured unit nothing is written: the same yes is an offer, which the user confirms.
        offer = gate if measured else heading_meaning.review_gate(kind, found, measured=True, cited=cited)
        allowed, refusal = heading_meaning.may_write(kind, named_as["outcome"], review_yes=offer.passed, proved=check.supported)
        if named_as["recovered"] and not (named_as["outcome"].state == "agreed" and named_as["outcome"].meaning != kind.yes):
            # The judges are not for it: the review's yes stands on the books and is only offered. Two judges who agree
            # on another meaning stop that too (`may_write`); the column stays open with what each of the three said.
            allowed, refusal = offer.passed and check.supported, None if offer.passed else refusal
        # The proof is read again: a second book can be gone since the question was put.
        reason = offer.reason or (None if allowed else check.reason or refusal)
        if reason and result.unread and found.failure is None:
            result = investigate.left_unread(result)
            reason, counts = result.reason, {**counts, **result.counts}
        if not reason and gate.passed and not decision.gate.passed and not named_as["recovered"]:
            granted[PARTY_FIELD] = entry_
        accepts = heading_meaning.HELD_OUT and heading_meaning.review_accepts(kind, found, cited=cited, proved=check.supported)
        return path_ended(decision, reason, counts, accepts, review=PARTY_FIELD if found.look == kind.yes and found.both_orders(kind)
                          else import_columns.ABSTAIN)

    def answered(provider, evidence):
        decision, settled = (named(provider, evidence) if scope.get("second_book")
                             else (import_columns.answer(provider, asked, active=active), False))
        if settled or isinstance(decision, str):
            return decision
        if evidence.binding["review"] == "none":
            if scope.get("second_book"):
                if heading_meaning.HELD_OUT:  # A held-out run without a review model measures nothing.
                    return replace(decision, review_gate=gates.Gate(False, None, review.UNAVAILABLE))
                return replace(decision, counts={**decision.counts, "review_pending": 1})
            if gates.reviewable(decision.first, decision.gate, threshold=import_columns.THRESHOLD,
                                abstain=(import_columns.ABSTAIN,)):
                return replace(decision, counts={**decision.counts, "review_pending": 1})
            return decision
        second_book = bool(scope.get("second_book"))
        if second_book:
            if not review.ready(provider):
                return replace(decision, review_gate=gates.Gate(False, None, review.UNAVAILABLE))
            decision = replace(decision, counts={**decision.counts, "review_asked": 1,
                                                 **({"review_recovered": 1} if named_as["recovered"] else {})})
        else:
            decision = review.with_review(provider, decision, asked.text, asked.question, asked.options,
                                          threshold=import_columns.THRESHOLD, abstain=(import_columns.ABSTAIN,),
                                          measured=review_measured, active=active)
        if not active():
            return "stale"
        # Even an independent match is only a proposal. If we have no
        # admissible proof, let the host inspect the competing originals.
        if second_book or decision.review_gate and decision.review_gate.reason in {
                "review_abstained", "review_disagree", "review_vote_unmeasured"}:
            from .. import official_review_wire as wire
            from . import evidence_import

            def unavailable(stage):
                result = investigate.AgentResult(None, "investigation_tool_failed", stage=stage)
                return replace(decision, review_gate=gates.Gate(False, None, result.reason),
                               counts={**decision.counts, "first_answers": len(decision.first), **result.counts})

            # Do not grant a guessed end-of-sheet or expand beyond this table.
            if type(scope.get("region_last_row")) is not int:
                return unavailable("region_end_unknown")
            target = _region_binding(case_id, import_id, scope)
            target["columns"] = sorted(asked.review_columns)
            # Cross-table identity declarations are not part of a column-use question.
            # Only this outstanding investigation may finish its reads
            # after a rule commit. Neither a saved ticket nor the generic
            # evidence tools acquire a post-commit grant.
            expected = {**target, "columns": list(target["columns"])}
            investigating = True

            def check_grant(binding):
                grant = {k: v for k, v in binding.items() if k != "seen"}
                if grant != expected or not investigating or not active():
                    raise evidence_import.Unavailable("stale")

            def read_region(binding):
                check_grant(binding)
                region = evidence_import._read(expected, allow_committed=True)
                check_grant(binding)
                return region

            tools = {name: tool._replace(run=evidence_import._run(name, read_region=read_region, asked=target_column))
                     for name, tool in evidence_import.TOOLS.items() if name != "declarations"}
            schemas = {name: evidence_import.schema(name, target["columns"]) for name in tools}
            # The tools go by the first rows: every later one can be read, shown in the question or not.
            first_rows = scope["sample_rows"][:scope["first"]]
            if target["region_last_row"] > max(first_rows, default=target["header_row"]):
                tools["column_cell"] = _column_tool(target, asked.review_columns, check_grant, entry, first_rows,
                                                    asked=target_column)
                schemas["column_cell"] = tools["column_cell"].target_schema
            # The question about a heading shows no cells at all.
            if omitted := asked.review_columns - (frozenset() if second_book else asked.shown_columns):
                tools["column_samples"] = _column_tool(target, omitted, check_grant, entry, first_rows,
                                                       omitted=True, asked=target_column)
                schemas["column_samples"] = tools["column_samples"].target_schema
            # The same columns the tools above may read, as one read-only table: the review can count and filter
            # the region's rows itself. Under the same grant, and gone with the investigation.
            rows = evidence_import.RegionRows(asked.review_columns, withheld=_private_identity, asked=target_column)
            tools[evidence_import.QUERY_TOOL] = rows.tool(read_region)
            schemas[evidence_import.QUERY_TOOL] = tools[evidence_import.QUERY_TOOL].target_schema
            witness = lambda finding: evidence_import.shows_column(finding, target, target_column)
            try:
                if second_book:
                    reviewed_as = looked_at(provider, decision, tools, schemas, target, _NO_SAMPLES + rows.brief(), witness)
                    if isinstance(reviewed_as, str) or not (reviewed_as.review_gate and reviewed_as.review_gate.passed):
                        return reviewed_as
                    return replace(reviewed_as, payload={"field": PARTY_FIELD, "column": asked.column})
                procedure = procedures.block(COLUMN_PROCEDURE)
                omitted = sorted(asked.review_columns - asked.shown_columns)
                # What the whole column says for and against each use offered, made by the program before the model
                # looks: a line against one ends it, whatever the model answers (`evidence_lines.refusal`).
                region = _whole_region(case_id, import_id, scope)
                if region is None or not active():
                    return "stale"
                if not region:
                    return unavailable("source_unreadable")
                lines = {use: column_evidence.use_lines(case_id, region, use, target_column, policy) for use in scope["fields"]}
                spec = evidence_lines.spec(lines, column_evidence.needs)
                context = (evidence_lines.cards(lines, asked.options)
                           + f"首包最多展示 {asked.counts['sample_rows']} 行样值，不能代替整列核证。"
                           f"因篇幅省略、可补查的参照列号为 {omitted}。未授权的身份列不在补查范围内。\n"
                           + rows.brief())
                result = investigate.agent(provider, decision, asked.text, asked.question,
                                           asked.options, tools, schemas, target, active,
                                           require_confidence=reviews_calibrated, supplement=context + procedure,
                                           witness=witness, verdict=spec,
                                           abstain=(import_columns.ABSTAIN,),
                                           trace=review_trace.sink(DOMAIN, active))
            except procedures.ProcedureMismatch:
                return unavailable("procedure_mismatch")
            except wire.InvalidTools:
                return unavailable("tool_schema_invalid")
            finally:
                investigating = False
                rows.close()
            if not active():
                return "stale"
            reason = result.reason
            if not reason:
                if result.answer == import_columns.ABSTAIN:
                    reason = "review_abstained"
                elif result.answer in lines and (refused := evidence_lines.refusal(
                        lines[result.answer], result.verdict.basis if result.verdict else (), column_evidence.needs(lines[result.answer]))):
                    # The program's own comparison speaks against the use, or the answer rests on none that speaks for it.
                    reason = refused
                elif result.answer == "direction" and not (result.terminal_matched and result.witness_delivered):
                    reason = "review_vote_unmeasured"
                elif (stands := reviewed(result)) == "stale":
                    return "stale"
                elif stands:
                    # Checked whole, under a unit whose review votes were measured.
                    pass
                elif (DIRECTION_HINT_VERSION and not narrowed
                      and decision.review_gate.reason == "review_vote_unmeasured"
                      and decision.gate.reason == "confidence_below_gate"
                      and decision.review == result.answer == "direction"
                      and set(scope["fields"]) == {"direction"}
                      and all(first.choice == "direction" for first in decision.first.values())):
                    # A blind match is never a hand-in. Only the investigator's
                    # own return after evidence can support a confirmation hint.
                    region = _whole_region(case_id, import_id, scope)
                    if region is None or not active():
                        return "stale"
                    reason = _direction_refusal(region, target_column, require_pair=True)
                # Keep every unmeasured answer outside automatic admission.
                elif not review_measured:
                    # A further look is not a newly grounded first answer.
                    reason = ("review_disagree" if decision.review_gate.reason == "review_disagree"
                              and result.answer == decision.review else "review_vote_unmeasured")
            if reason and not result.reason and result.unread:
                # Not adopted, and a call could not be answered while the answer was given: unfinished, asked
                # again, never settled as if the column had been read and could not tell.
                result = investigate.left_unread(result)
                reason = result.reason
            checked = gates.Gate(False, None, reason) if reason else gates.Gate(True, result.answer, None)
            decision = replace(decision, review=result.answer, review_gate=checked,
                               counts={**decision.counts, **result.counts,
                                       **evidence_lines.cited_counts(result.verdict.basis if result.verdict else ()),
                                       **({"review_column_delivered": target_column}
                                          if result.witness_delivered else {})})
        if decision.review_gate is not None and decision.review_gate.passed:
            decision = replace(decision, payload={"field": decision.review_gate.choice, "column": asked.column})
        return decision

    def answer(provider, evidence):
        # A question cut after its answers is asked again: what an earlier attempt passed is not this one's.
        checks.clear()
        granted.clear()
        decision = answered(provider, evidence)
        if isinstance(decision, str):
            return decision
        gate = decision.review_gate or decision.gate
        if not gate.passed:
            return decision
        column, field = decision.payload["column"], decision.payload["field"]
        if field == import_columns.NEW_COLUMN:
            return decision
        if field not in scope["fields"] or column != target_column:
            return "column_already_decided"
        if field == "direction" and decision.gate.passed:
            # Weak matches have already passed the stricter paired-marker
            # check. A strong agreement can also describe a one-sided file.
            region = _whole_region(case_id, import_id, scope)
            if region is None or not active():
                return "stale"
            if refusal := _direction_refusal(region, column, require_pair=False):
                return refusal
        if (field == "direction" and column in asked.open_columns
                and import_proofs.direction_heading(headings[column])):
            try:
                proof = import_proofs.prove(int(case_id), {**scope, "import_id": import_id, "revision": revision},
                                            field, column)
            except import_proofs.Stale:
                # Complete rows can be committed while the models run. The
                # matching receipt still permits a late suggestion, never a
                # new proof from an expired preview.
                session = _session_state(case_id, import_id)
                if (session and session["stage"] != "ready" and session["source_state"] == "retained"
                        and session["sha256"] == scope["source_sha256"] and _bound_revision(session) == revision
                        and session["revoked_revision"] != revision):
                    return decision
                return "stale"
            except import_proofs.Unreadable:
                return "proof_failed"
            if proof.reason == import_proofs.DIRECTION_CONFLICT:
                return proof.reason
            if proof.kind != import_proofs.NONE:
                decision = replace(decision, payload={**decision.payload, "proof": {
                    "kind": proof.kind, "version": proof.version, "counts": proof.counts}})
        if field in table_import._MODEL_CONFIRM_HEADINGS:
            region = _whole_region(case_id, import_id, scope)
            shapes[column] = ("stale" if region is None else "too_few" if not region
                              else _field_shape(field, column, region, policy))
        elif field == PARTY_FIELD:
            region = _whole_region(case_id, import_id, scope)
            shapes[column] = "stale" if region is None else _party_shape(region, column) if region else "too_few"
            if scope.get("second_book"):
                checks[field] = check = checks.get(field) or assess(field)
                shapes[column] = "stale" if check == "stale" else "fits" if check.supported else "misfits"
        elif field in import_agreement.SHAPED:
            texts = _whole_column(case_id, import_id, scope, column)
            shapes[column] = "stale" if texts is None else import_agreement.field_shape(field, texts)
        if field not in import_assessed.FIELDS and not scope.get("second_book"):
            return decision
        check = checks.get(field) or assess(field)
        if isinstance(check, str):
            return check
        decision = replace(decision, counts={**decision.counts, **claims.counts(check),
                                             "claim_supported": int(check.supported)})
        payload = {**decision.payload, "assessed_reason": check.reason or (
            "first_vote_unmeasured" if decision.gate.passed or not scope.get("second_book") else "review_vote_unmeasured")}
        entry_ = granted.get(field)
        if entry_ is None and decision.gate.passed and decision.gate.choice == field:
            entry_ = calibration.checked_unit(DOMAIN, check, *unit[1:])
            if entry_ is not None and any(first.confidence < entry_.first_threshold
                                          for first in decision.first.values()):
                entry_, payload["assessed_reason"] = None, "confidence_below_gate"
        if entry_ is not None and entry_.action == "write":
            before = import_assessed.trial(case_id, import_id, revision, scope, field, column)
            if before is None or not active():
                return "stale"
            if isinstance(before, str):
                payload["assessed_reason"] = before
            else:
                payload["assessed_proof"] = import_assessed.proof(check, before, entry_)
        return replace(decision, payload=payload)

    def adopt(decision, _evidence):
        if (refused := import_columns.refusal(asked, decision)) is not None:
            return refused
        if not _live(case_id, import_id, revision):
            return "stale"
        column, field = decision.payload["column"], decision.payload["field"]
        # Keep the actual confidence gate in the attempt receipt. A proposal
        # to retain an extra source column never resolves a standard field.
        if field == import_columns.NEW_COLUMN:
            return NEW_COLUMN_SUGGESTED
        if field in _not_asked(scope, [headings[column]]):
            return RULE_ONLY
        if field in import_agreement.SHAPED or field in table_import._MODEL_CONFIRM_HEADINGS:
            # Judged in `answer`; a column it did not judge is not offered.
            shape = shapes.get(column)
            if shape == "stale":
                return "stale"
            if shape == "misfits":
                return SHAPE_VETO
            if shape != "fits":
                return SHAPE_UNTOLD
        # A review vote never proves a column. Only an assessed use of a
        # calibrated unit may enter the preview unaided.
        staged = {
            "kind": "column_use_decision", "version": 1,
            "scope": {key: scope[key] for key in ("source_sha256", "member_path", "header_row",
                                                  "region_last_row", "preview_revision")},
            "field": field, "column": column,
            **material(decision),
            "basis": "model_header_choice",
            "proof": decision.payload.get("proof", {"kind": "none"}),
            "admission": "confirm_required",
            "agreement": {"admitted": False, "reason": decision.payload.get("assessed_reason", "field_not_measured")},
            "first": [{"model": tag, "choice": decision.first[tag].choice,
                       "confidence_bucket": _bucket(decision.first[tag].confidence)}
                      for tag in sorted(decision.first)],
            "review": None if decision.review is None else {"model": review.RECHECK, "choice": decision.review},
            "runtime_revision": runtime_revision(runtime()),
            "gate": {"threshold": str(import_columns.THRESHOLD), "threshold_basis": THRESHOLD_BASIS,
                     "material_version": import_columns.COLUMN_VERSION},
        }
        if scope.get("second_book"):
            staged["agreement"].update(second_book=True, first_readings=dict(readings_receipt))
        if decision.review is not None and not decision.gate.passed:
            staged["gate"]["investigation_binding"] = item.binding_sha256
        if narrowed:
            staged["gate"]["question_version"] = import_columns.SCOPED_QUESTION_VERSION
        if proof := decision.payload.get("assessed_proof"):
            staged["gate"].update(threshold_basis="calibrated_unit", unit_question=unit[1], unit_model=unit[2])
            candidate = {**staged, "proof": {**proof, "binding_sha256": item.binding_sha256}}
            if (import_assessed.unit_entry(candidate) and _current(case_id, import_id, revision)
                    and not import_agreement.withdrawn(staged["header_sha256"], field, column)):
                staged = {**candidate, "admission": "auto", "agreement": {**staged["agreement"], "admitted": True, "reason": None}}
        _stage(case_id, import_id, revision, position, staged)
        return None

    item = Pending(int(case_id), DOMAIN, position, evidence, answer, adopt, suggestion_only=True, rebind=rebind)
    return item


def _region_binding(case_id, import_id, scope):
    return {"case_id": int(case_id), "import_id": import_id,
            **{key: scope[key] for key in ("preview_revision", "source_sha256", "member_path", "header_row",
                                           "region_last_row")}}


def _whole_region(case_id, import_id, scope, *, explain_source=False):
    """The ledger cells over the whole region, read back from the retained original;
    None when the preview moved on meanwhile. Nothing where the region cannot be read whole (its last
    row unknown, past the evidence read's cell limit, or the original gone): the shape cannot be told
    from a sample, so the answer is then not offered."""
    from . import evidence_import

    if type(scope.get("region_last_row")) is not int:
        return ()
    binding = _region_binding(case_id, import_id, scope)
    try:
        region = evidence_import._read(binding, allow_committed=True, explain_source=explain_source)
    except evidence_import.Unavailable as refused:
        return None if refused.args[:1] == ("stale",) else ()
    except ValueError:
        return ()
    return region


def _whole_column(case_id, import_id, scope, column):
    region = _whole_region(case_id, import_id, scope)
    return region.cells.get(column, ()) if region else region


_DIRECTION_MARKERS = (
    {"入", "出"}, {"进", "出"}, {"收", "支"}, {"收入", "支出"}, {"收", "付"},
    {"入账", "出账"}, {"转入", "转出"}, {"收款", "付款"}, {"收方", "付方"},
    {"存入", "支取"}, {"存现", "取现"}, {"存款", "取款"}, {"进账", "出账"},
    {"借", "贷"}, {"借方", "贷方"}, {"借记", "贷记"}, {"c", "d"}, {"j", "d"},
    {"cr", "dr"}, {"crdt", "dbit"}, {"credit", "debit"}, {"in", "out"}, {"income", "expense"},
)


def _flag_shape(cells, *, require_pair=True):
    """Check one marker vocabulary without assigning a polarity to its codes."""
    if not cells or any(not isinstance(value, str) or not value.strip() for value in cells):
        return False
    symbols = {table_import._enum(value) for value in cells}
    if require_pair and len(symbols) != 2:
        return False
    if any(symbols <= pair for pair in _DIRECTION_MARKERS):
        return True
    # Some original cells carry both a code and the printed direction.
    # Never treat an arbitrary binary column or a reused code as a flag.
    if len(symbols) != 2:
        return False
    coded = [re.fullmatch(r"([a-z0-9]{1,3})([-:])([一-鿿]{1,2})", value) for value in symbols]
    left, right = coded
    return bool(left and right and left[1] != right[1] and left[2] == right[2]
                and {left[3], right[3]} in _DIRECTION_MARKERS)


def _direction_refusal(region, column, *, require_pair):
    cells = region.cells.get(column) if region else None
    if not cells:
        return SHAPE_UNTOLD
    if _private_identity(region.headings.get(column)) or not _flag_shape(cells, require_pair=require_pair):
        return SHAPE_VETO
    # A clock-ordered balance change can contradict even an unfamiliar
    # heading without an opening-balance column. It cannot prove that
    # heading, establish the first movement or assign a polarity to J/D.
    # The same source row may also have a direction already resolved
    # by the parser, e.g. the second row of a two-posting book.
    unreadable = False
    for row, value in zip(region.rows, cells):
        step = region.steps[row] if row in region.timed_rows else region.written.get(row)
        if step not in ("up", "down") and row not in region.accepted_rows:
            continue
        # Shape can establish that codes carry printed directions. It does
        # not mean the ordinary mapping can parse the combined text. A
        # proposed column must not turn an accepted posting into a reject.
        marker = table_import._enum(value)
        sign = table_amount_sign.flag_word(marker)
        if sign is None:
            unreadable |= row in region.accepted_rows
            sign = table_amount_sign.flag_word(re.split("[-:]", marker)[-1])
        if (step == "up" and sign == "out") or (step == "down" and sign == "in"):
            return import_proofs.DIRECTION_CONFLICT
    return SHAPE_VETO if unreadable else None


def _field_shape(field, column, region, profile):
    """Veto an incompatible suggestion before it can reach a mapping cell.

    The model never supplies a unit, a value, a direction or a replacement
    for another role. The ordinary parser checks the complete mapping again
    on the user's repreview, including documentary units and row conflicts.
    """
    heading = region.headings.get(column, "")
    if (column in region.decided
            or field not in _column_roles(heading, profile, region.decided.values()) and not _lacks(region, field)
            or table_import._MODEL_COVERS[field].intersection(region.decided.values())):
        return "misfits"
    cells = region.cells.get(column, ())
    if not any(text and text.strip() for text in cells):
        return "too_few"
    if field in {"summary", "channel", "trade_no"}:
        # Empty optional cells are allowed, but never a missing physical
        # cell or the text of a formula in place of its stored result.
        return "fits" if all(text is not None and not text.lstrip().startswith("=") for text in cells) else "misfits"
    if field == "currency":
        # A second, still unassigned currency statement is evidence too.
        # Never silence a conflict by binding just the model's preference.
        currencies = [n for n, label in region.headings.items() if n != column
                      and "currency" in _open_uses(label, profile)]
    if field in table_financial.MONEY_FIELDS:
        _, factor, unit = table_import._header_parts(heading, profile)
        money = {"index": 0, "factor": factor, "unit": unit,
                 "unit_currency": "CNY" if unit in {"人民币元", "cny"} else ""}
        units = [n for n, role in region.decided.items() if role == field + "_unit"]
        candidates = {field: [money], field + "_unit": [{"index": n + 1} for n in range(len(units))]}
    dates = [n for n, role in region.decided.items() if role == "trade_time"]
    opposite = {"income_amt": "expense_amt", "expense_amt": "income_amt"}.get(field)
    other = [n for n, role in region.decided.items() if role == opposite]
    flags = [n for n, role in region.decided.items() if role == "direction"]
    if (field == "time_part" and len(dates) != 1) or (opposite and len(other) != 1):
        return "misfits"
    for i, cell in enumerate(cells):
        if cell is None:
            return "misfits"
        text = cell.strip()
        if field == "currency":
            currency = table_import._source_currency(text) if text else "CNY"
            if currency not in table_import._ISO_CURRENCIES or any(
                    table_import._source_currency(peer.strip()) != currency
                    for n in currencies if (peer := region.cells[n][i]) and peer.strip()):
                return "misfits"
        elif not text:
            continue
        elif field == "trade_time":
            if table_import._time(text) is None:
                return "misfits"
        elif field == "time_part":
            date = region.cells[dates[0]][i]
            if not (table_import._date_only(date) and table_import._time(date) and table_financial.clock(text)):
                return "misfits"
        elif field in table_financial.MONEY_FIELDS:
            current = money
            if units:
                resolved, issues = table_import._financial_candidates(
                    [text, *(region.cells[n][i] for n in units)], candidates)
                if issues:
                    return "misfits"
                current = resolved[field][0]
            amount, error = table_import._money(text, current)
            if error or amount is None or re.fullmatch(r"\d{8,}", table_import._enum(text)):
                return "misfits"
            if opposite and amount:
                # Never infer a sign convention or replace a written direction.
                peer, error = table_import._money(region.cells[other[0]][i], {"factor": 1})
                expected = table_import._IN if field == "income_amt" else table_import._OUT
                if (amount < 0 or error or peer or any(table_import._enum(region.cells[n][i]) not in expected
                                                      for n in flags if region.cells[n][i])):
                    return "misfits"
    return "fits"


def _stage(case_id, import_id, revision, position, staged):
    with db.transaction() as con:
        con.execute("delete from import_column_decisions where import_id=? and preview_revision<>?",
                    [import_id, revision])
        con.execute("""insert into import_column_decisions(case_id, import_id, preview_revision, position,
                decision_json, recorded_at) values (?,?,?,?,?,?)
            on conflict (import_id, position) do update set preview_revision=excluded.preview_revision,
                decision_json=excluded.decision_json, recorded_at=excluded.recorded_at""",
                    [int(case_id), import_id, revision, position,
                     json.dumps(staged, sort_keys=True, separators=(",", ":")),
                     datetime.now(timezone.utc).replace(tzinfo=None)])


REMEMBERED = "remembered_confirmation"


def _remembered(case_id, import_id, revision, position, field, scope, headings):
    """Offer a previous confirmation under this heading row and return its column, or None."""
    header = _header_digest(headings)
    rows = db.q_raw("""select column_number, heading_sha256, confirmed_at from import_column_memory
                       where header_sha256=? and field=?""", [header, field])
    if not rows:
        return None
    column = rows[0]["column_number"]
    # The same heading row, but a column a rule now decides is the rule's.
    if (column not in headings or column in scope["decided"]
            or _heading_digest(headings[column]) != rows[0]["heading_sha256"]):
        return None
    if field == "direction":
        if _direction_refusal(_whole_region(case_id, import_id, scope), column, require_pair=False):
            return None
        if import_proofs.direction_heading(headings[column]):
            try:
                proof = import_proofs.prove(int(case_id), {**scope, "import_id": import_id, "revision": revision},
                                            field, column)
            except (import_proofs.Stale, import_proofs.Unreadable):
                return None
            if proof.reason == import_proofs.DIRECTION_CONFLICT:
                return None
    if not _live(case_id, import_id, revision):
        return column
    _stage(case_id, import_id, revision, position, {
        "kind": "column_use_decision", "version": 1,
        "scope": {key: scope[key] for key in ("source_sha256", "member_path", "header_row",
                                              "region_last_row", "preview_revision")},
        "field": field, "column": column, "heading_sha256": rows[0]["heading_sha256"], "header_sha256": header,
        "basis": REMEMBERED, "proof": {"kind": "none"}, "admission": "confirm_required",
        "first": [], "review": None, "material_sha256": header, "material_counts": {},
        "runtime_revision": None, "gate": {}})
    return column


BALANCE_RULE = "rule_balance_chain"
BALANCE_PROOF = "balance_chain_rule"
_CHAIN_FIELDS = ("amount", "income_amt", "expense_amt", "balance")
# The fields the rule can decide: the chain's money columns and the direction that reads them.
RULE_FIELDS = (*_CHAIN_FIELDS, "direction")
# A balance heading that names a balance other than the book's never feeds the chain.
# A balance before the posting is the same equation as the book balance after
# it read in reverse with the movements negated: never a candidate either.
_NOT_BOOK_BALANCE = re.compile(r"可用|可支取|可使用|可提现|冻结|透支|avl|available|usable"
                               r"|交易前|记账前|发生前|上次|上笔|上一|前次|期初|原余额|before|opening|previous",
                               re.IGNORECASE)


def _open_uses(heading, profile):
    """The uses a heading leaves open to a question, in an archive member as in the same table alone."""
    return table_import._model_confirm_headings(heading, profile, table_import.READING_PROFILES)


def _chain_money(text):
    if text is None or not str(text).strip():
        return None
    amount, error = table_import._money(str(text), {"factor": Decimal(1)})
    return None if error else amount


def _chain_flag(text):
    marker = table_import._enum(text)
    return "in" if marker in table_import._IN else "out" if marker in table_import._OUT else None


_CONVERTED = re.compile(r"折|本币|本位币|人民币|RMB|CNY", re.I)
_NO_SUM = re.compile(r"(?<!外币)(?<!原币)余额$|balance|手续费|工本费|费用|利息|fee|(?:号|码|次数|笔次|笔数|序|页|页数|柜员|机构|网点|状态|标志|积分|流水|日期|日|时间|电话|手机)$"
                     r"|^(?:id|no\.?)$", re.I)


# A figure, whatever its unit, size or currency word (USD703, 703美元, 12345678); a longer number is an account's.
_FIGURE = re.compile(r"([^\d\s.,+-]{0,4})\s*[+-]?(?=[\d,]{1,13}(?![\d,]))\d+(?:,\d{3})*(?:\.\d+)?\s*([^\d\s.,+-]{0,4})")


def _figure(text):
    match = _FIGURE.fullmatch(text)
    return bool(match) and len(re.sub(r"\..*|\D", "", text)) <= 10 and all(
        not word or word in "¥￥$元" or table_import._source_currency(word) in table_import._ISO_CURRENCIES
        for word in match.groups())


def _may_be_of_another_sum(region, moved, currency, others):
    """Whether the currency column may name another sum than the `moved` one the chain chose by its figures:
    beside another sum by its heading, or, where it writes a foreign currency, another column of figures,
    a heading that says the sum is converted, or the account's own currency written differently."""
    if not import_assessed.one_sum(region, moved, standing=True):
        return True
    said = [table_import._source_currency(str(text or "").strip()) for text in region.cells.get(currency, ())]
    if not set(said) - {"", "CNY"}:
        return False
    names = {column: table_import._norm(heading) for column, heading in region.headings.items()}
    if any(_CONVERTED.search(names.get(column, "")) for column in moved):
        return True
    if any(column not in moved and not _NO_SUM.search(names.get(column, "")) and (
            written := [str(text).strip() for text in region.cells[column] if str(text or "").strip()])
           and all(map(_figure, written)) for column in others):
        return True
    if all(names.get(column) in table_import.BOOKED_AMOUNT_HEADINGS for column in moved):
        return False  # Read in the account's currency by its own rule (_booked_amount).
    return any(name in table_import.ACCOUNT_CURRENCY_HEADINGS and column != currency and any(
        own and code and table_import._source_currency(own) != code
        for own, code in zip((str(text or "").strip() for text in region.cells.get(column, ())), said))
        for column, name in names.items())


# A table that speaks of these keeps another book than an account's: the principal of a loan, a product, a part of an account.
_OTHER_BOOK = re.compile(
    r"贷款|借款|借据|还款|放款|本金|利息|罚息|剩余|欠款|理财|基金|份额|持仓|子[账帐]|分户|loan|principal|interest|repay", re.I)
# A total beside the sum that moves the balance may be what was paid, of which that sum is a part.
_TOTAL = re.compile(r"[合总共小][计额]|total", re.I)


def _names_own_sum(region, chosen, by_field, profile):
    """Whether the money columns the chain would newly decide are told to be the postings' own, which their steps never
    show: the principal of a loan's payment, the totals of a day and the difference between two sub-accounts close every
    step too. So each heading says the use in words the rules know, no other open column may hold the sum that was paid,
    the table speaks of no other book, and an amount or a pair of them is not one total a day."""
    money = {field: column for field, column in chosen.items() if field in _CHAIN_FIELDS}
    if not money:
        return True
    for field, column in money.items():
        heading = region.headings.get(column, "")
        if field not in _open_uses(heading, profile):
            return False
    if not set(money) - {"balance"}:
        return True
    taken = {*region.decided, *chosen.values()}
    if any(_OTHER_BOOK.search(heading or "") for heading in region.headings.values()) or any(
            import_assessed._may_be_a_sum(region, n, profile) and (_TOTAL.search(region.headings.get(n, ""))
            or not import_assessed.names_other("amount", region.headings.get(n, ""), profile))
            for n in region.cells if n not in taken):
        return False
    return not _one_total_a_day(region, {**by_field, **chosen})


def _one_total_a_day(region, by_field):
    """Whether fewer than a quarter of the rows share account, day and side with another: the rows may then be the totals
    of days (the measure import_assessed._its_own asks of a model's proof). So may rows that all bear one or two hours of
    the day, as noon and midnight do; a column of days alone says nothing of hours."""
    clock = by_field.get("trade_time")
    if clock is None:
        return True
    keys = [region.cells[by_field[field]] for field in ("self_account", "self_card", "currency") if field in by_field]
    flags = region.cells.get(by_field.get("direction"))
    sums = region.cells.get(by_field.get("amount")) or region.cells.get(by_field.get("income_amt")) or ()
    days, hours = Counter(), set()
    for index, text in enumerate(region.cells[clock]):
        if (when := table_import._time(text) if text else None) is None:
            continue
        hours.add(when.time())
        side = _chain_flag(flags[index]) if flags and flags[index] else None
        if not flags and sums:
            side = bool(read := _chain_money(sums[index])) and read > 0
        days[(*(key[index] for key in keys), when.date(), side)] += 1
    if len(hours) <= 2 and hours != {datetime.min.time()}:
        return True
    return sum(rows for rows in days.values() if rows > 1) * import_assessed._SHARED_ROWS < sum(days.values())


def balance_rule(region, fields, profile):
    """{field: column} the import's balance-chain rule proves in one region, the proof, or ({}, None).

    Runs before any question: the open money fields of a region whose rules
    left them unmapped are tried with every money-shaped, undecided column
    under a plain unit, beside the decided or a flag-shaped direction column
    (import_balance_proof). Only exactly one closing combination decides.
    """
    from app import import_balance_proof

    open_fields = set(fields) & set(RULE_FIELDS)
    if not region or not open_fields:
        return {}, None
    decided = dict(region.decided)
    by_field = {field: column for column, field in decided.items()}

    def plain(column):
        return table_import._header_parts(region.headings.get(column, ""), profile)[2] == "元/默认基础单位"

    def shaped(column):
        written = [text for text in region.cells.get(column, ()) if text is not None and str(text).strip()]
        return bool(written) and all(_chain_money(text) is not None and not re.fullmatch(
            r"\d{8,}", table_import._enum(text)) for text in written)

    money = [column for column in sorted(region.cells) if column not in decided and plain(column) and shaped(column)]
    def choices(field):
        if field in by_field:
            return [by_field[field]]
        if field not in open_fields:
            return []
        if field == "balance":
            return [c for c in money if not _NOT_BOOK_BALANCE.search(region.headings.get(c, ""))]
        return money
    flags = ([by_field["direction"]] if "direction" in by_field else
             [c for c in sorted(region.cells) if c not in decided and (written := [
                 t for t in region.cells[c] if t is not None and str(t).strip()]) and all(_chain_flag(t) for t in written)])
    combinations = []
    for balance in choices("balance"):
        for amount in choices("amount"):
            if amount != balance:
                for flag in flags or [None]:
                    combinations.append(import_balance_proof.Combination(amount, None, None, balance, flag))
        for income in choices("income_amt"):
            for expense in choices("expense_amt"):
                if len({income, expense, balance}) == 3:
                    combinations.append(import_balance_proof.Combination(None, income, expense, balance, None))
    if not combinations:
        return {}, None
    rows = [{column: texts[index] for column, texts in region.cells.items()} for index in range(len(region.rows))]
    keys = [column for column in (by_field.get("self_account"), by_field.get("currency")) if column is not None]
    clock = by_field.get("trade_time")
    proof = import_balance_proof.prove(
        rows, combinations, money=_chain_money, direction=_chain_flag,
        segment=(lambda row: tuple(row.get(column) for column in keys)) if keys else None,
        when=(lambda row: table_import._time(row[clock]) if row.get(clock) else None) if clock is not None else None,
        # Income and expense both from the chain: only the clock tells them from their swap. An open balance may be the one
        # before the posting, or owed, or both: read backwards it closes as well, and again only the clock tells.
        timed=lambda combination: "balance" in open_fields or combination.income is not None and {
            "income_amt", "expense_amt"} <= set(open_fields),
        balance_open="balance" in open_fields,
        lone_flag=open_fields == {"direction"} and {"amount", "balance"} <= by_field.keys())
    if proof is None:
        return {}, None
    moved = {column for column in proof.combination[:3] if column is not None}
    if "currency" in by_field and moved - decided.keys() and _may_be_of_another_sum(
            region, moved, by_field["currency"], [c for c in region.cells if c not in decided and c != proof.combination.balance]):
        # The chain is in the account's money; the currency column may name the other sum's.
        return {}, None
    if "direction" in open_fields and (flag := proof.combination.direction) is not None:
        for other in region.cells:
            if other == flag or other in decided:
                continue
            ways = [(_chain_flag(one), _chain_flag(two)) for one, two in zip(region.cells[flag], region.cells[other])]
            both = [one != two for one, two in ways if None not in (one, two)]
            if all(both) and len(both) * 2 > len(ways):
                # Another column says the opposite wherever it says a side: of a balance owed, the wrong one of the two closes.
                return {}, None
    # A direction column is decided with them where it is the one flag
    # column whose reading closes the chain (advisor ruling 6).
    chosen = {field: column for field, column in (("amount", proof.combination.amount),
                                                  ("income_amt", proof.combination.income),
                                                  ("expense_amt", proof.combination.expense),
                                                  ("balance", proof.combination.balance),
                                                  ("direction", proof.combination.direction))
              if column is not None and field in open_fields}
    if not _names_own_sum(region, chosen, by_field, profile):
        return {}, None
    record = {"kind": BALANCE_PROOF, "version": import_balance_proof.POLICY, "steps": proof.steps,
              "rows": proof.rows, "breaks": 0, "amounts": proof.amounts, "order": proof.order,
              "columns": {field: column for field, column in proof.combination._asdict().items() if column},
              "rivals": len(combinations) - 1, "fields": sorted(open_fields)}
    return chosen, record


def _balance_ruled(case_id, import_id, revision, prefix, scope, headings, profile, *, region=None):
    """Stage the balance-chain rule's columns of one region; returns {field: column}."""
    if not set(scope["region_fields"]) & set(RULE_FIELDS):
        return {}
    if region is None:
        region = _whole_region(case_id, import_id, scope)
    chosen, proof = balance_rule(region, scope["region_fields"], profile)
    if not chosen or not _live(case_id, import_id, revision):
        return {}
    header = _header_digest(headings)
    for field, column in chosen.items():
        _stage(case_id, import_id, revision, f"{prefix}:{field}", {
            "kind": "column_use_decision", "version": 1,
            "scope": {key: scope[key] for key in ("source_sha256", "member_path", "header_row",
                                                  "region_last_row", "preview_revision")},
            "field": field, "column": column, "heading_sha256": _heading_digest(headings[column]),
            "header_sha256": header, "basis": BALANCE_RULE, "proof": proof, "admission": "auto",
            "agreement": {"admitted": True, "reason": None},
            "first": [], "review": None, "material_sha256": header, "material_counts": {},
            "runtime_revision": None, "gate": {}})
    return chosen


def _region_ends(manifest, summary):
    """{(member, header): the region's last original row}, where the preview recorded it.

    The layout review lists only single text and xlsx sources. The members of an
    archive or a directory, and the other formats, state their rows in the
    preview's own documents."""
    ends = {}
    listed = [item["scope"] for item in manifest.get("layout_members", ())]
    members = {scope["member_path"] for scope in listed}
    documents = [document for document in summary.get("documents", ())
                 if document["member_path"] not in members and type(document.get("source_rows")) is int]
    for scope in (*listed, *documents):
        headers = scope["header_rows"]
        for header, following in zip(headers, [*headers[1:], scope["source_rows"] + 1]):
            ends[scope["member_path"], header] = following - 1
    return ends


# Each region is read back with a parse of its whole source, inside the upload's own request.
# A large package leaves its further regions to the background questions.
RULE_ROWS = 200_000
# And how often the upload is read again for them: a few refused tables never hold it for long.
RULE_ATTEMPTS = 8
# One repreview takes at most this many staged results (RepreviewRequest.column_decisions).
RULE_BATCH = 64
# Nor may many small tables: past this many seconds the regions not yet read are left to the questions.
RULE_SECONDS = 20


def _affordable(preview, regions):
    """The regions, in order, whose readings stay within RULE_ROWS; one is always read."""
    size = (preview.get("table_summary") or {}).get("record_total") or 0
    return regions[:max(1, RULE_ROWS // max(1, int(size)))]


def _admit_rules(case_id, import_id, preview, revision, receipts):
    """The preview read again with the rules' staged results, through the ordinary repreview entry."""
    from app.api.models import ColumnDecisionChoice, RepreviewRequest
    from .. import imports

    try:
        return imports.repreview(case_id, import_id, RepreviewRequest(
            mode=preview["mode"], mapping=preview["mapping"], ready_revision=revision,
            column_decisions=[ColumnDecisionChoice(receipt_id=receipt) for receipt in receipts]))
    except Exception:
        # Not admitted (the preview moved on): no rule result is left behind as a suggestion.
        with db.transaction() as con:
            con.execute(f"""delete from import_column_decisions where import_id=? and preview_revision=?
                            and position in ({",".join("?" * len(receipts))})""", [import_id, revision, *receipts])
        raise


_READ_ERRORS = (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error, zlib.error,
                zipfile.BadZipFile, import_originals.ET.ParseError)
# What a settled reading can release: the reasons its rows are held under, and as its columns are asked about.
_READING_REASONS = frozenset({"unknown_unit", "invalid_time"})
_READING_QUESTIONS = frozenset({"unknown_unit", "day_month_undecided"})


def _waits(before, after, request):
    """Whether the rows a rule has made readable show something the user must settle first."""
    from .. import imports

    def conflicts(preview):
        return int(((preview.get("table_summary") or {}).get("reason_counts") or {}).get("conflicting_field") or 0)

    # A repreview does not say which reference conflict it met; any new one holds where that choice is offered.
    return imports._preview_needs_confirmation(
        after, request, reference_choice_conflict=conflicts(after) > conflicts(before))


def _side_read(before, after):
    """Whether an upload that waited for one side of its money alone has that side now, and nothing else holds it."""
    from .. import imports

    return bool(before.get("automatic") is False and imports._one_side_waits(before.get("table_summary") or {})
                and not imports._words_wait(after))


def automatic_after_readings(case_id, before, after):
    """Whether a preview the rules have just given its unit may go in by itself.

    An unread unit alone holds an upload back. Once it is settled the ordinary
    conditions decide; any other reason the upload waited for still holds it,
    and so does one that only the rows now read can show."""
    from .. import imports

    request = json.loads(imports._session(case_id, after["import_id"])["request_json"] or "{}")
    if _waits(before, after, request):
        return False
    if before.get("automatic") is True:
        return True
    summary = before.get("table_summary") or {}
    held = (set(summary.get("reason_counts", ())) & _READING_REASONS and summary.get("unresolved")
            and not summary.get("accepted"))
    # So does a side of the money that nothing had read, once it is read.
    held = held or _side_read(before, after)
    return bool(held and before.get("automatic") is False and "reference_policy_basis" not in request
                and not after.get("reference_policy_available"))


def member_rows(source, session, member_path, encoding, sheet, last, profile):
    """{row: {column: text}} of one whole member of the opened original, or None where it cannot be read."""
    try:
        source.seek(0)
        return {number: {column: text for column, (_kind, text) in cells.items()}
                for number, cells in import_originals.iter_region_rows(
                    source, session["suffix"], {"member_path": member_path, "encoding": encoding},
                    {"sheet": sheet}, profile, 1, last)}
    except (*_READ_ERRORS, ServiceError):
        return None


def settle_headers(case_id, import_id, preview):
    """Rules first: the heading row of a member no heading was found in, where the whole table bears it out."""
    from .. import import_ready_evidence, imports
    from . import import_readings, table_layout

    summary = preview.get("table_summary") or {}
    members = {member["member_path"]: member for member in summary.get("members", ()) if member.get("role") == "table"}
    found = [document for document in summary.get("documents", ()) if document["member_path"] in members
             and not document.get("header_rows") and any(question["reason_code"] == "unknown_table"
                                                         for question in document.get(table_import.COLUMN_QUESTIONS, ()))]
    if not found:
        return preview
    session = imports._session(case_id, import_id)
    request = json.loads(session["request_json"] or "{}")
    revision = (request.get(import_ready_evidence._KEY) or {}).get("revision")
    if session["stage"] != "ready" or not revision or request.get("_table_overrides"):
        return preview
    profile, ordinals = imports._table_profile(session), list(members)
    chosen, cells, started = [], 0, time.monotonic()
    try:
        with imports._source(session, snapshot=True) as source:
            for document in found:
                path, last = document["member_path"], document.get("source_rows")
                if type(last) is not int or last < 2:
                    continue
                if time.monotonic() - started > RULE_SECONDS:
                    break
                if cells + last > RULE_ROWS:
                    continue  # too long for this pass; the shorter ones after it still are not
                cells += last
                encoding, sheet = members[path]["encoding"], document.get("sheet", "")
                rows = member_rows(source, session, path, encoding, sheet, last, profile)
                if not rows:
                    continue
                for version, find in ((import_readings.HEADER_VERSION, import_readings.header_row),
                                      (import_readings.OPEN_HEADER_VERSION, import_readings.open_header),
                                      (import_readings.SHAPE_HEADER_VERSION, table_layout.header)):
                    if (header := find(rows, profile)) is not None:
                        chosen.append((path, header, last, encoding, sheet, rows[header], version))
                        break
    except (OSError, ServiceError):
        chosen = []
    before = preview
    try:
        for start in range(0, min(len(chosen), RULE_BATCH * RULE_ATTEMPTS), RULE_BATCH):
            receipts = []
            for path, header, last, encoding, sheet, headings, version in chosen[start:start + RULE_BATCH]:
                scope = {"source_sha256": session["sha256"], "member_path": path, "header_row": header,
                         "region_last_row": last, "preview_revision": revision}
                position = f"{revision[:12]}:{ordinals.index(path)}:{header}:{import_readings.HEADER}"
                _stage(case_id, import_id, revision, position, {
                    **import_readings.staged(scope, headings, import_readings.HEADER, None, None, profile, version=version),
                    "encoding": encoding, "sheet": sheet})
                receipts.append(position)
            try:
                preview = _admit_rules(case_id, import_id, preview, revision, receipts)
            except ServiceError:
                if preview is before:
                    raise
                # The headings already taken stay; these members stay as they were read.
                break
            revision = (json.loads(imports._session(case_id, import_id)["request_json"] or "{}").get(
                import_ready_evidence._KEY) or {}).get("revision")
            if not revision:
                break
    finally:
        if preview is before:
            import_ready_evidence.forget_unrecognized(import_id)
    if preview is before:
        return preview
    request = json.loads(imports._session(case_id, import_id)["request_json"] or "{}")
    preview["automatic"] = before.get("automatic") is True and not _waits(before, preview, request)
    return preview


def settle_readings(case_id, import_id, preview):
    """Rules first: the unit or day order a region's balance chain singles out (`import_readings`).

    A day order also needs a second witness or many places (`import_readings._day_order`). A table whose reading the parser refuses is left out by itself:
    the others are read as if each had come alone. Regions of one member under
    the same headings are one table, on one scale, and go in together."""
    from .. import imports
    from .. import import_column_decision
    from . import import_readings

    left, size, found, started = None, None, {}, time.monotonic()
    for _attempt in range(RULE_ATTEMPTS):
        layout = _layout(case_id, import_id, preview)
        summary = preview.get("table_summary") or {}
        documents = {document["member_path"]: document for document in summary.get("documents", ())}
        asked = {(member, question["header_row"]) for member, document in documents.items()
                 for question in document.get(table_import.COLUMN_QUESTIONS, ())
                 if question["reason_code"] in _READING_QUESTIONS}
        if layout is None or not asked:
            return preview
        session, manifest, revision, members, regions, *_rest = layout
        ends, profile = _region_ends(manifest, summary), imports._table_profile(session)
        held = import_column_decision.frozen_readings(json.loads(session["request_json"] or "{}"))

        def scope(key):
            return {"source_sha256": session["sha256"], "member_path": key[0], "header_row": key[1],
                    "region_last_row": ends[key], "preview_revision": revision}

        if left is None:
            left = _affordable(preview, sorted(asked & regions.keys() & ends.keys()))
        for key in left:
            # A region is read once for its answer, and again only after one of its own was taken.
            if key not in found:
                region = (_whole_region(case_id, import_id, scope(key)) if key in asked and key in ends
                          and ends[key] - key[1] > import_readings.DAY_STEPS
                          and (not found or time.monotonic() - started <= RULE_SECONDS) else None)
                found[key] = (region.headings, import_readings.settle(
                    region, profile, held, lambda factors, region=region: import_readings.booked_days(case_id, region, factors)),
                    import_readings.leaning(region, profile, held)) if region else ({}, [], None)

        def leaning(key):
            region = (_whole_region(case_id, import_id, scope(key)) if key in regions and key in ends
                      and time.monotonic() - started <= RULE_SECONDS else None)
            return import_readings.leaning(region, profile, held) if region else None

        _one_day_order(found, documents, leaning)
        tables = _same_tables(left, found, documents)
        left = [key for table in tables for key in table]
        batch, count = [], 0
        for table in tables[:size]:
            more = sum(len(found[key][1]) for key in table)
            if count + more <= RULE_BATCH:
                batch.append(table)
                count += more
        if not batch:
            return preview
        taken, positions = [key for table in batch for key in table], []
        for key in taken:
            headings, readings, _leaning = found[key]
            for reading, column, value in readings:
                position = f"{revision[:12]}:{members.index(key[0])}:{key[1]}:{reading}{column}"
                _stage(case_id, import_id, revision, position,
                       import_readings.staged(scope(key), headings, reading, column, value, profile))
                positions.append(position)
        try:
            before, preview = preview, _admit_rules(case_id, import_id, preview, revision, positions)
        except ServiceError as refused:
            if not _live(case_id, import_id, revision):
                raise
            _log.info("region reading not applied: %s", refused.code)
            if len(batch) == 1:
                left = [key for key in left if key not in taken]
            size = max(1, len(batch) // 2)
            continue
        size = size and size * 2
        for key in taken:
            del found[key]
        # An upload that waits for the user's word on its direction values goes on waiting.
        preview["automatic"] = automatic_after_readings(case_id, before, preview) and (
            before.get("automatic") is True or not imports._words_wait(preview))
    return preview


def _labels(documents, member, header):
    columns = documents[member].get("region_columns", {}).get(str(header))
    return tuple(columns if isinstance(columns, list) else documents[member]["columns"])


def _one_day_order(found, documents, leaning):
    """Drop each day order in `found` that another table of the source under the same headings
    speaks against, or may: one export writes its dates one way, whichever sheet or member it fills.
    Every such table the source has is asked, on the list of regions or not; one that cannot be read may."""
    from . import import_readings

    given = {}
    for (member, header), (_headings, readings, _leaning) in found.items():
        for reading, column, value in readings:
            if reading == import_readings.DAY:
                given.setdefault((_labels(documents, member, header), column), set()).add(value)
    for (labels, column), values in given.items():
        tables = [(member, header) for member, document in documents.items() for header in document.get("header_rows") or ()
                  if _labels(documents, member, header) == labels]
        unread = [key for key in tables if key not in found or found[key][2] is None]
        told = [found[key][2] for key in tables if key in found and found[key][2] is not None]
        for each in told:
            values |= each
        if len(values) == 1 and len(unread) <= RULE_ATTEMPTS:
            for key in unread:
                spoken = leaning(key)
                if spoken is None:
                    values |= {"dmy", "mdy"}
                    break
                if key in found:
                    found[key] = (*found[key][:2], spoken)
                values |= spoken
        elif unread:
            values |= {"dmy", "mdy"}
        if len(values) > 1:
            for key, (headings, readings, spoken) in found.items():
                if _labels(documents, *key) == labels:
                    found[key] = headings, [item for item in readings if item[:2] != (import_readings.DAY, column)], spoken


def _same_tables(left, found, documents):
    """`left` in tables: regions of one member under the same headings are on one scale, so a unit
    counts only where every one of them, asked or not, was given the same. Regions with nothing found go."""
    def labels(member, header):
        return member, _labels(documents, member, header)

    tables = {}
    for key in left:
        if found[key][1]:
            tables.setdefault(labels(*key), []).append(key)
    for table in list(tables):
        member = table[0]
        units = {frozenset(item for item in found.get((member, header), ({}, [], None))[1] if item[0] == "unit")
                 for header in documents[member]["header_rows"] if labels(member, header) == table}
        if len(units) != 1:
            del tables[table]
    return list(tables.values())


def apply_rules(case_id, import_id, preview):
    """Rules first, before any question and with no model: units and day orders, the columns the balance
    chain proves, then those the whole-column check decides by itself (`import_verified`).

    A rule's decision asks nothing of the user: the import stays as automatic as it was, unless the rows
    now read show a reason to wait."""
    from .. import imports
    from . import import_verified

    preview = settle_readings(case_id, import_id, settle_headers(case_id, import_id, preview))
    for rule in (_balance_columns, import_verified.apply):
        result = rule(case_id, import_id, preview)
        if result is not preview:
            result["automatic"] = preview.get("automatic") if preview.get("automatic") is not True and not _side_read(preview, result) else (
                not _waits(preview, result,
                           json.loads(imports._session(case_id, import_id)["request_json"] or "{}")))
            preview = result
    if suggest_layouts(case_id, import_id, preview) and preview.get("automatic") is True:
        preview["automatic"] = False  # nothing of it counts yet, and one confirmation completes it
    return preview


def _shaped(session):
    """The regions whose heading row the table's cells alone gave (table_layout.header)."""
    from .. import import_column_decision
    from . import import_readings

    return {(item["member_path"], item["header_row"])
            for item in import_column_decision.frozen_readings(json.loads(session["request_json"] or "{}"))
            if item["reading"] == import_readings.HEADER
            and item["decision"]["proof"]["version"] == import_readings.SHAPE_HEADER_VERSION}


def _unread(case_id, import_id, preview, layout):
    """The tables of a file of which nothing counts, one heading each, read whole: (member, heading row, last row, rows,
    encoding, sheet), as far as an import's own request may read."""
    from .. import imports

    session, _manifest, revision, members, regions, _reserved, _open_cells = layout
    summary = preview.get("table_summary") or {}
    if summary.get("accepted"):
        return  # some table of this file counts already: which one cannot be told from here
    known, single = {member["member_path"]: member for member in summary.get("members", ())}, {}
    for document in summary.get("documents", ()):
        if len(document.get("header_rows") or ()) == 1 and type(document.get("source_rows")) is int:
            single[document["member_path"], document["header_rows"][0]] = document
    asked = sorted(regions.keys() & single.keys(), key=lambda key: (members.index(key[0]), key[1]))
    cells, started, profile = 0, time.monotonic(), imports._table_profile(session)
    if not asked:
        return
    try:
        with imports._source(session, snapshot=True) as source:
            for member, header in asked[:RULE_BATCH]:
                document, last = single[member, header], single[member, header]["source_rows"]
                if time.monotonic() - started > RULE_SECONDS or cells + last > RULE_ROWS:
                    break
                cells += last
                encoding, sheet = known[member]["encoding"], document.get("sheet", "")
                rows = member_rows(source, session, member, encoding, sheet, last, profile)
                if not _live(case_id, import_id, revision):
                    return
                if rows and header in rows:
                    yield member, header, last, rows, encoding, sheet
    except (OSError, ServiceError) as error:
        _log.info("unread tables not read: %s", type(error).__name__)


def suggest_layouts(case_id, import_id, preview):
    """Fill in the columns of a table of which nothing counts for want of its money (table_layout), for the user to
    confirm. No model is asked, and the preview stays as it is."""
    from .. import imports
    from . import table_layout

    if (layout := _layout(case_id, import_id, preview)) is None:
        return 0
    session, revision, members, reserved, count = layout[0], layout[2], layout[3], layout[5], 0
    for member, header, last, rows, encoding, sheet in _unread(case_id, import_id, preview, layout):
        chosen = table_layout.columns(rows, imports._table_profile(session), header)
        left = _still_open(json.loads(session["request_json"] or "{}"), member, header, chosen, reserved.get((member, header), {}))
        scope = {"source_sha256": session["sha256"], "member_path": member, "header_row": header,
                 "region_last_row": last, "preview_revision": revision}
        prefix = f"{revision[:12]}:{members.index(member)}:{header}:layout"
        for field, column in left.items():
            _stage(case_id, import_id, revision, f"{prefix}:{field}", table_layout.staged(
                scope, rows[header], field, column, chosen, encoding, sheet))
        count += len(left)
    return count


def _still_open(request, member, header, chosen, taken):
    """``chosen`` {field: column} without what this import has settled already, by a decision or by the headings the
    parser reads (``taken``: {column: its fields}); {} where either says otherwise."""
    from .. import import_column_decision as decisions

    settled = {item["field"]: item["column"] for item in decisions.frozen(request)
               if (item["member_path"], item["header_row"]) == (member, header)}
    if any(settled.get(field, column) != column or column in settled.values() and field not in settled
           or taken.get(column) and field not in taken[column] for field, column in chosen.items()):
        return {}
    return {field: column for field, column in chosen.items() if field not in settled and not taken.get(column)}


def _table_questions(case_id, import_id, preview, layout, policy, analysis, queue):
    """({key: item}, [(position, key, reason)]) for the tables the rules left unread and the program offers no layout
    for: one item asks all of a table (`table_ask`); a table no answer could settle is asked nothing, and says why."""
    from .. import imports
    from . import table_ask, table_item, table_layout

    session, revision, members, reserved = layout[0], layout[2], layout[3], layout[5]
    profile, items, left = imports._table_profile(session), {}, []
    for member, header, last, rows, encoding, sheet in _unread(case_id, import_id, preview, layout):
        money = {field for fields in reserved.get((member, header), {}).values() for field in fields}
        if money & table_import._MODEL_COVERS["amount"] or table_layout.columns(rows, profile, header):
            continue  # the rules know the money, or the program lays the table out: something else keeps it
        position, key = f"{revision[:12]}:{members.index(member)}:{header}:amount", (member, header, "amount")
        asked = table_ask.question(rows, profile, header, taken := reserved.get((member, header), {}))
        if isinstance(asked, str):
            left.append((position, key, asked))
            continue
        scope = {"source_sha256": session["sha256"], "member_path": member, "header_row": header,
                 "region_last_row": last, "preview_revision": revision}
        items[key] = table_item.make(case_id, import_id, revision, profile, analysis, position, scope, rows[header],
                                     asked, encoding, sheet, queue, taken)
    return items, left


def read_with(case_id, import_id, revision, scope, columns, taken, use):
    """What ``use`` makes of the original read through the ordinary parser with these columns as the user would confirm
    them, or "stale". Never under the database lock: it can take as long as the preview's own read."""
    from .. import import_column_decision as decisions, imports
    from . import table_layout

    current = _current(case_id, import_id, revision)
    if current is None or current[0]["sha256"] != scope["source_sha256"]:
        return "stale"
    session = current[0]
    request = json.loads(session["request_json"] or "{}")
    chosen = [{"member_path": scope["member_path"], "header_row": scope["header_row"], "field": field, "column": column,
               "basis": decisions.CONFIRMED, "proof_kind": "none", "decision": {"basis": table_layout.BASIS, "agreement": {}}}
              for field, column in _still_open(request, scope["member_path"], scope["header_row"], columns, taken).items()]
    if not chosen:
        return None
    try:
        found = import_assessed._reader(session, request, imports._table_profile(session))(
            [*decisions.frozen(request), *chosen], use)
    except (ServiceError, table_import.TableImportError):
        found = None
    return "stale" if _current(case_id, import_id, revision) is None else found


def _balance_columns(case_id, import_id, preview):
    """The balance-chain rule decides the open money, balance and direction columns of a ready preview.

    Returns the preview read again with the decided columns, or the preview
    itself where the rule decides nothing. Each decision is staged on the
    preview revision and admitted through the ordinary repreview entry, which
    proves it again over the retained original (import_column_decision).
    """
    from app import import_balance_proof
    from .. import imports

    layout = _layout(case_id, import_id, preview)
    if layout is None:
        return preview
    session, manifest, revision, members, _regions, _reserved, open_cells = layout
    if not _live(case_id, import_id, revision):
        return preview
    profile = imports._table_profile(session)
    ends = _region_ends(manifest, preview.get("table_summary") or {})
    receipts, looked, started = [], False, time.monotonic()
    apart = _shaped(session)  # there the balance alone would choose the amount
    # Too few rows for the chain's minimum: the original is not read again.
    eligible = [(key, fields) for key, fields, _targets, _private, _held in open_cells
                if set(fields) & set(RULE_FIELDS) and key not in apart and key in ends and ends[key] - key[1] > (
                    import_balance_proof.FLAG_STEPS if "direction" in fields else import_balance_proof.MIN_STEPS)]
    for (member, header), fields in _affordable(preview, eligible):
        # What one repreview cannot take, or takes too long to read, is left to the questions.
        if len(receipts) + len(set(fields) & set(RULE_FIELDS)) > RULE_BATCH or (
                looked and time.monotonic() - started > RULE_SECONDS):
            break
        looked = True
        last = ends[member, header]
        scope = {"source_sha256": session["sha256"], "member_path": member, "header_row": header,
                 "region_last_row": last, "preview_revision": revision,
                 "region_fields": tuple(fields)}
        region = _whole_region(case_id, import_id, scope)
        if not region:
            continue
        prefix = f"{revision[:12]}:{members.index(member)}:{header}"
        chosen = _balance_ruled(case_id, import_id, revision, prefix, scope, region.headings, profile, region=region)
        receipts += [f"{prefix}:{field}" for field in chosen]
    if not receipts:
        return preview
    try:
        return _admit_rules(case_id, import_id, preview, revision, receipts)
    except ServiceError as refused:
        if not _live(case_id, import_id, revision):
            raise
        # The columns stay open; the readings settled above are the session's and stay shown.
        _log.info("balance rule not applied: %s", refused.code)
        return preview


def enqueue(app, case_id, import_id, preview, *, layout=None):
    """Ask the open columns of one ready preview. Returns how many items were queued."""
    if layout is None:
        layout = _layout(case_id, import_id, preview)
    asks, skipped = plan(case_id, import_id, preview, layout=layout) if layout else ([], [])
    # Keep the physical locator with this job only. A commit replaces
    # the ready manifest; rebuilding it from a new preview would rebind
    # an outstanding question to a different grant.
    if asks:
        _, manifest, _, _, regions, _, _ = layout
        ends = _region_ends(manifest, preview.get("table_summary") or {})
    revision = (preview.get("ready_evidence") or {}).get("revision")
    queue = for_app(app)
    policy = (preview.get("table_summary") or {}).get("profile") or ""
    # The analysis state is read and, for a new case, written on the shared connection: under its lock.
    with db.transaction():
        analysis = analysis_snapshot.revision(int(case_id))
    # A column the user confirmed under the same heading row is offered again, asking no model.
    items, remembered, texts, offered = {}, {}, {}, {}
    for position, key, columns, scope, headings in asks:
        member, header, code = key
        region = (member, header)
        texts[region] = headings
        if region not in remembered:
            prefix = position.rsplit(":", 1)[0]
            remembered[region] = {
                # Every use of the region: the column asked first may offer fewer.
                field: n for field in scope["region_fields"] if field in table_import.MODEL_COLUMN_FIELDS
                if (n := _remembered(case_id, import_id, revision, f"{prefix}:{field}", field, scope, headings))
            }
        known = remembered[region]
        column = int(code[1:])
        fields = tuple(field for field in scope["fields"] if field not in known)
        if column in known.values():
            continue
        if not fields:
            # A remembered marker can take the last compatible choice.
            # Preserve a separate note ruled out for the remaining field.
            hints = _open_uses(headings[column], policy)
            if set(scope["region_fields"]).intersection(hints):
                skipped.append((position, key, COLUMN_ROLE_CONFLICT))
            continue
        if known:
            columns = [c._replace(decided="remembered") if c.column in known.values() else c for c in columns]
        if "direction" not in fields:
            columns, scope = _first_only(columns, scope)
        entry = regions.get(region) if ends.get(region) == scope["region_last_row"] else None
        offered[key] = set(fields)
        items[key] = _item(case_id, import_id, revision, policy, analysis, position, column, columns,
                           {**scope, "fields": fields}, headings, queue, entry)
    tables, unasked = _table_questions(case_id, import_id, preview, layout, policy, analysis, queue) if layout else ({}, [])
    # A table asked as a whole is not asked again column by column for its money.
    whole = {key[:2] for key in tables}
    items = {key: item for key, item in items.items() if key[:2] not in whole or not offered[key] & (
        import_assessed.CHAINED | {"trade_time"})}
    items.update(tables)
    # A column left out only because it is no marker has nothing open once the marker is remembered.
    skipped = [(position, key, reason) for position, key, reason in skipped
               if not (reason == SHAPE_VETO and "direction" in remembered.get(key[:2], ())
                       and not (table_import.party_account_heading(heading := texts[key[:2]].get(int(key[2][1:]), ""))
                                or _open_uses(heading, policy)))]
    # Never hold the plan mutex while waiting for a case writer. Polls
    # can already own read admission when they copy the published plan.
    with db._lock, _plans_lock:
        # A slower enqueue of an older preview never replaces a newer one.
        current = _live(case_id, import_id, revision)
        if current:
            # An empty plan is meaningful: remembered confirmations can
            # cover all remaining questions before the first poll.
            _plans[import_id] = (int(case_id), revision, items)
            if skipped:
                _skipped[import_id] = (int(case_id), revision, {key: position for position, key, _reason in skipped})
            else:
                _skipped.pop(import_id, None)
    _prune(case_id)
    if not current:
        return 0
    for position, _key, reason in unasked:
        registry.record(case_id, DOMAIN, position, outcome="undecided", reason=reason,
                        binding_sha256=sha256(f"{DOMAIN}:{position}:{reason}".encode()).hexdigest(),
                        counts={"models_asked": 0, "stopped_by_arithmetic": 1})
    for position, _key, reason in skipped:
        registry.record(case_id, DOMAIN, position, outcome="undecided", reason=reason,
                        binding_sha256=sha256(f"{DOMAIN}:{position}:{reason}".encode()).hexdigest())
    return sum(queue.submit(item) for item in items.values())


def schedule(app, case_id, import_id, preview):
    """Freeze the layout now, read the cells and run the queue off the request.

    A commit replaces the ready manifest. The captured layout is used only
    with the same live, retained preview. Position count is independent of
    whether the runtime is ready to run either model.
    """
    try:
        layout = _layout(case_id, import_id, preview)
        if layout is None:
            _prune(case_id)
            return 0, False
        ready = (app.state.model_runtime.status() or {}).get("state") == "ready"
    except Exception as error:
        _log.error("import 2+1 layout failed: %s", type(error).__name__)
        return 0, False

    key = (int(case_id), import_id, layout[2])

    def run():
        try:
            enqueue(app, case_id, import_id, preview, layout=layout)
        except Exception as error:
            _log.error("import 2+1 enqueue failed: %s", type(error).__name__)
        finally:
            with _plans_lock:
                _planning.discard(key)

    thread = threading.Thread(target=run, daemon=True, name="import-decisions")
    with _scheduled_lock:
        _scheduled[:] = [item for item in _scheduled if item.is_alive()]
        _scheduled.append(thread)
    with _plans_lock:
        _planning.add(key)
    try:
        thread.start()
    except RuntimeError:
        with _plans_lock:
            _planning.discard(key)
        raise
    return _positions(layout), ready


def settle(app, timeout):
    """Tests: wait for scheduled enqueues and the queue."""
    with _scheduled_lock:
        threads = list(_scheduled)
    for thread in threads:
        thread.join(timeout)
    return for_app(app).wait_idle(timeout)


def _require(case_id, import_id, revision, *, history=False):
    from .. import imports

    session = imports._session(case_id, import_id)
    if not revision or _stored_revision(session) != revision or _bound_revision(session, explain=True) != revision:
        raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
    if not history:
        if session["revoked_revision"] == revision:
            raise ServiceError(409, "ready_evidence_unavailable", "原件曾变化或缺失，请重新预览")
        imports._source(session)
    return session


def _retry(service, import_id, item):
    """Only the original cell can resume an unserved review. A change in
    host availability cannot reopen a completed refusal or an adopted answer."""
    previous = item.binding_sha256 and registry.terminal(item.case_id, DOMAIN, item.position, item.binding_sha256)
    if not previous:
        return service.submit(item, front=True)
    pending = previous["counts"].get("review_pending")
    if previous["outcome"] in registry.SETTLED and not pending:
        return False
    old = item.snapshot.binding
    state = service._runtime().status()
    if state.get("state") != "ready":
        return False
    if pending or old["review"] != "none" or previous["outcome"] == "not_enabled":
        if (state.get("review") or {}).get("state") != "ready":
            return False
        try:
            procedures.block(heading_meaning.PARTY_ACCOUNT.procedure if "heading_meaning" in old else COLUMN_PROCEDURE)
        except procedures.ProcedureMismatch:
            return False
    if not _live(item.case_id, import_id, old["preview_revision"], old["source_revision"]):
        return False
    return service.submit(item, front=True)


def ask(app, case_id, import_id, revision, member_path, header_row, field):
    """The original mapping cell asks again, first in the queue. False when it
    is already queued or running, or settled for this question."""
    _require(case_id, import_id, revision)
    with _plans_lock:
        owner, bound, items = _plans.get(import_id, (None, None, {}))
    matches = []
    if (owner, bound) == (int(case_id), revision):
        for (member, header, code), item in items.items():
            if (member, header) != (member_path, header_row):
                continue
            # Old clients ask by field. Retry only questions offering that
            # field in this same region. New clients specify the column.
            if (code == field or (item.snapshot is not None and field in item.snapshot.binding["fields"].split(","))):
                matches.append(item)
    if not matches:
        raise ServiceError(404, "column_question_unavailable", "该映射格当前没有待问的原列用途，请重新预览")
    service = for_app(app)
    return bool(sum(_retry(service, import_id, item) for item in matches))


# How the original mapping cell shows a planned question: still being decided
# (queued, running or not yet answered), decided (an answer is staged or frozen),
# or undecided (the attempt ended without one, with its reason and class).
DECIDING, DECIDED, UNDECIDED = "deciding", "decided", "undecided"


def _poll_inputs(app, case_id, import_id, revision):
    """Publish readiness, the remaining count and the cells from one plan.

    Before this plan is published a memory suggestion can already be visible.
    After publication it can have fewer model items than the preview estimate.
    """
    with _plans_lock:
        owner, bound, items = _plans.get(import_id, (None, None, {}))
        left = _skipped.get(import_id, (None, None, {}))
        planning = (int(case_id), import_id, revision) in _planning
    ready = (owner, bound) == (int(case_id), revision)
    planned = {key: item.position for key, item in items.items()} if ready else {}
    if left[:2] == (int(case_id), revision):
        planned.update(left[2])
    queued = {entry["position"] for entry in for_app(app).state(case_id)["pending"] if entry["domain"] == DOMAIN}
    return ready, planned, queued, planning


def _terminal_positions(case_id, import_id, revision):
    """Recover only terminal locations, never a plan, question payload or retry.

    The full revision and active source are checked before reading positions.
    Historical position codes use a short revision prefix. Do not attribute
    them if another session in this case shares that prefix.
    """
    from .. import import_ready_evidence, imports

    records = db.q_raw("""select case_id, import_id, stage, request_json, result_json, source_state,
                                suffix, created_at, expires_at, sha256, size_bytes, revoked_revision
                         from import_sessions where case_id=? and import_id=? and stage in ('ready','done')""",
                       [int(case_id), import_id])
    if not records or not revision or _bound_revision(records[0], explain=True) != revision:
        return None
    session = records[0]
    prefix = revision[:12]
    rows = db.q_raw("""select distinct position from model_attempts where case_id=? and domain=?
                       and starts_with(position, ?) and recorded_at>=?""",
                    [int(case_id), DOMAIN, prefix + ":", session["created_at"]])
    if not rows:
        return None if session["stage"] == "ready" else {}
    if db.q_raw("""select 1 from import_sessions where case_id=? and import_id<>? and
            (starts_with(json_extract_string(request_json, ?), ?)
             or starts_with(json_extract_string(request_json, ?), ?)) limit 1""",
            [int(case_id), import_id, "$." + COMMITTED_REVISION, prefix,
             "$." + import_ready_evidence._KEY + ".revision", prefix]):
        return {}
    documents, legacy = {}, {}
    if session["stage"] == "ready":
        manifest = json.loads(session["request_json"])[import_ready_evidence._KEY]
        # Earlier single text-file previews have exactly one member.
        fallback = 0 if session["suffix"] in {".csv", ".txt", ".tsv"} else None
        for entry in (*manifest["regions"], *manifest.get("layout_members", ()),
                      *manifest.get(import_ready_evidence.FURTHER, ())):
            index = entry.get("member_index", fallback)
            if type(index) is int:
                doc = entry["document"]
                for header in doc.get("header_rows", ()):
                    documents[index, header] = entry["scope"]["member_path"], doc
                    if header != doc.get("header_row") and str(header) not in doc.get("physical_widths", {}):
                        legacy[index, header] = entry
    else:
        summary = json.loads(session["result_json"] or "{}").get("table_summary") or {}
        indices = {entry["member_path"]: n for n, entry in enumerate(summary.get("members", ()))}
        for doc in summary.get("documents", ()):
            for header in doc.get("header_rows", ()):
                documents[indices.get(doc["member_path"]), header] = doc["member_path"], doc
    locations = {}
    for row in rows:
        position = row["position"]
        match = re.fullmatch(r"[a-f0-9]{12}:(\d+):([1-9]\d*):(c[1-9]\d*|[a-z_]+)", position)
        if not match:
            continue
        index, header, code = int(match[1]), int(match[2]), match[3]
        if (index, header) not in documents:
            continue
        member, doc = documents[index, header]
        if code[1:].isdigit():
            labels = doc.get("region_columns", {}).get(str(header))
            width = doc.get("physical_widths", {}).get(str(header))
            if (index, header) in legacy:
                # Older manifests stored only the first width, or even
                # the string length of a repeated-header marker. Verify
                # the header on this member, not the user's visible page.
                entry = legacy.pop((index, header))
                with imports._source(session, snapshot=True) as snapshot:
                    cells = import_ready_evidence._cells(snapshot, session, entry, {header},
                                                        imports._table_profile(session), physical_presence=True)
                width = max((cell["column"] for cell in cells.get(header, ()) if cell.get("present", True)), default=0)
                if not width or _bound_revision(_session_state(case_id, import_id), explain=True) != revision:
                    raise ServiceError(409, "ready_evidence_unreadable", "无法核对原表区，请检查原件并重新预览")
                doc.setdefault("physical_widths", {})[str(header)] = width
            if width is None:
                width = len(labels if isinstance(labels, list) else doc.get("columns", ()))
            if int(code[1:]) > width:
                continue
            code = code.upper()
        elif code not in table_import.MODEL_COLUMN_FIELDS:
            continue
        locations[member, header, code] = position
    return locations


def _progress(case_id, import_id, revision, ready, planned, queued, planning, decisions=None):
    if not ready and not planning:
        completed = _terminal_positions(case_id, import_id, revision)
        if completed is not None:
            ready, planned, queued = True, completed, set()
    if not planned:
        return {"planned": ready, "questions": [], "pending": 0}
    if decisions is None:
        decisions, issue = _staged_for_display(case_id, import_id, revision)
        if issue:
            return {"planned": ready, "questions": [], "pending": 0}
    suggestions = {row["position"] for row in decisions if row["status"] == "suggested"}
    missing = {row["position"] for row in decisions if row["status"] == "superseded"
               and (row.get("agreement") or {}).get("reason") == "investigation_unserved"}
    found = registry.latest(case_id, DOMAIN, planned.values())
    shown = []
    for (member_path, header_row, field), position in sorted(planned.items(), key=lambda pair: pair[1]):
        cell = {"position": position, "member_path": member_path, "header_row": header_row, "field": field,
                "state": DECIDING, "reason": None, "reason_class": None}
        if field.startswith("C"):
            cell["column"] = int(field[1:])
        outcome, reason = found.get(position, (None, None))
        if position in queued:
            pass
        elif position in suggestions:
            # A staged answer stands even where a later binding ended without one.
            cell["state"] = DECIDED
        elif position in missing and outcome in ("adopted", "suggested"):
            cell.update(state=UNDECIDED, reason="investigation_unserved", reason_class="unfinished")
        elif outcome in ("adopted", "suggested"):
            # Older versions called a staged suggestion adopted. The material
            # must still be present on this preview before showing a decision.
            cell.update(state=UNDECIDED, reason="stale", reason_class=registry.reason_class("stale"))
        elif outcome is not None:
            # Every other ending: a failed or stale question may be asked again at the cell,
            # a settled one (or one past the limit) is the user's own choice there.
            cell.update(state=UNDECIDED, reason=reason, reason_class=registry.reason_class(reason))
        shown.append(cell)
    return {"planned": ready, "questions": shown, "pending": sum(item["state"] == DECIDING for item in shown)}


def poll(app, case_id, import_id, revision):
    # A plan is published after any remembered suggestions are stored.
    # Capture it before opening the snapshot, so even an empty final plan
    # cannot be paired with an older database view missing its suggestions.
    inputs = _poll_inputs(app, case_id, import_id, revision)
    with db.read_snapshot():
        session = _require(case_id, import_id, revision, history=True)
        decisions, issue = _staged_for_display(case_id, import_id, revision, session)
        read_only = session["revoked_revision"] == revision
        if read_only:
            # A restored original can locate historical answers but never
            # restart a plan or qualify a pending choice for write-back.
            inputs = False, {}, set(), False
        progress = (_progress(case_id, import_id, revision, *inputs, decisions)
                    if issue is None else {"source_issue": issue, "planned": True, "questions": [], "pending": 0})
        if read_only:
            progress.update(read_only=True, planned=True)
        return {"revision": revision, "decisions": decisions, **progress}


def cells(app, case_id, import_id, revision):
    inputs = _poll_inputs(app, case_id, import_id, revision)
    return _progress(case_id, import_id, revision, *inputs)["questions"]


def pending(case_id, import_id, revision):
    """Planned questions of this preview with no receipt yet."""
    with _plans_lock:
        owner, bound, items = _plans.get(import_id, (None, None, {}))
    if (owner, bound) != (int(case_id), revision) or not items:
        return 0
    positions = [item.position for item in items.values()]
    answered = {row["position"] for row in db.q_raw(
        f"""select distinct position from model_attempts where case_id=? and domain=?
            and position in ({",".join("?" * len(positions))})""", [int(case_id), DOMAIN, *positions])}
    return sum(position not in answered for position in positions)


def _positions(layout):
    """Positions to watch, including manual-only fields."""
    count = 0
    for _key, fields, targets, _private, held_back in layout[-1]:
        count += len(held_back.intersection(fields))
        if set(fields) - held_back:
            count += len(targets)
    return count


def _staged_for_display(case_id, import_id, revision, session=None):
    """Check the retained original for both locations and active suggestions."""
    session = session or _require(case_id, import_id, revision, history=True)
    rows = db.q_raw("""select position, decision_json from import_column_decisions
                       where case_id=? and import_id=? and preview_revision=? order by position""",
                    [int(case_id), import_id, revision])
    from .. import imports
    from . import import_readings

    # A rule's unit is no column use and nothing to confirm.
    rows = [row for row in rows if json.loads(row["decision_json"]).get("kind") != import_readings.KIND]
    try:
        imports._source(session)
        return _display_decisions(session, revision, rows), None
    except ServiceError as error:
        if not rows or error.code not in ("source_missing", "source_changed"):
            raise
        # Preserve the receipt for inspection without offering the old
        # position, any confirmation or authority to replace the batch.
        return [{**json.loads(row["decision_json"]), "position": row["position"], "status": "superseded"}
                for row in rows], error.code


def _display_decisions(session, revision, rows):
    from .. import import_column_decision

    case_id, import_id = session["case_id"], session["import_id"]
    if _bound_revision(_session_state(case_id, import_id), explain=True) != revision:
        raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
    request = json.loads(session["request_json"] or "{}")
    decisions = []
    for row in rows:
        original = json.loads(row["decision_json"])
        if session["revoked_revision"] == revision:
            # A historical suggestion needs no new evidence request. Do not
            # grant use of the old cells to the proof or question readers.
            current = original if import_column_decision.investigated(session, revision, row["position"], original) else None
        else:
            current = import_column_decision.suggestion(session, revision, row["position"], original)
        if current is None and not import_column_decision.investigated(session, revision, row["position"], original):
            original["agreement"] = {"admitted": False, "reason": "investigation_unserved"}
        decisions.append({"position": row["position"], **(current or original),
                          "status": "suggested" if current else "superseded"})
    return decisions + import_column_decision.listed(request)


def _prune(case_id):
    """Drop staged decisions and plans whose import no longer reads that preview revision
    (a new preview, a deleted session, a failed import)."""
    with _plans_lock:
        plans = [(import_id, bound) for import_id, (owner, bound, _items) in _plans.items() if owner == int(case_id)]
    for import_id, bound in plans:
        session = _session_state(case_id, import_id)
        # After the import a plan is kept only while its questions are unanswered (late answers).
        # Dropped here, at the case's next enqueue: memory only, bounded by the imports of this process.
        if _stored_revision(session) != bound or (session["stage"] != "ready" and not pending(case_id, import_id, bound)):
            with _plans_lock:
                if _plans.get(import_id, (None, None))[1] == bound:
                    del _plans[import_id]
    with _plans_lock:
        left = [(import_id, bound) for import_id, (owner, bound, _keys) in _skipped.items() if owner == int(case_id)]
    for import_id, bound in left:
        if _stored_revision(_session_state(case_id, import_id)) != bound:
            with _plans_lock:
                if _skipped.get(import_id, (None, None))[1] == bound:
                    del _skipped[import_id]
    for row in db.q_raw("select distinct import_id, preview_revision from import_column_decisions where case_id=?",
                        [int(case_id)]):
        if _stored_revision(_session_state(case_id, row["import_id"])) != row["preview_revision"]:
            db.x("delete from import_column_decisions where import_id=? and preview_revision=?",
                 [row["import_id"], row["preview_revision"]])
