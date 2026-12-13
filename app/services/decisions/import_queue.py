"""Import 2+1 after a ready preview: which original column carries a field the rules left open.

After a preview in the product (a model runtime is present and the user did not
map columns by hand), every ledger region of the preview's ready evidence is
read once from the retained original: its heading row and the first data rows
under it. For each field the rules left open in that region, one item goes to
the shared queue with `import_columns` material, unchanged.

A gated answer is staged as a "column use decision" (v0) bound to the preview
revision. It carries no proof and needs the user's confirmation, given through
the write entry (`import_column_decision`); it is never a mapping by itself and
never counts as settled work. A column the user confirmed under the same whole
heading row is staged again without a model (`import_column_memory`). A commit
of that preview revision keeps its questions answered and readable (a late
answer is offered); a new preview, a manual mapping, a failed import or a
deleted case makes them unreadable here.
"""
from bisect import bisect_right
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
import threading

from ... import analysis_snapshot, db
from ..cases import ServiceError
from . import gates, import_agreement, import_columns, import_proofs, investigate, registry, review
from .queue import Evidence, Pending, for_app, runtime_revision


_log = logging.getLogger(__name__)
DOMAIN = "import"
# A preview of a directory can hold many regions; past this many questions the
# rest stay with the rules and the user (each preview asks the same first ones).
MAX_ITEMS = 40
_SCAN_ROWS = 10
_LEDGER_TIME = "trade_time"
_LEDGER_AMOUNTS = frozenset({"amount", "income_amt", "expense_amt", "income", "expense", "debit", "credit"})
# A field is open in a region when no rule candidate covers it.
_COVERS = {
    "direction": frozenset({"direction", "income", "expense", "debit", "credit", "income_amt", "expense_amt",
                            "payer_account", "payee_account", "payer_name", "payee_name"}),
    "self_account": frozenset({"self_account", "self_card"}),
    "self_name": frozenset({"self_name"}),
    "counter_account": frozenset({"counter_account", "counter_card", "payer_account", "payee_account"}),
    "counter_name": frozenset({"counter_name", "payer_name", "payee_name"}),
}
# Direction and own identity are often given outside the columns (a declaration,
# split amounts, the file name); they are asked only where rows lack them.
_NEEDS = {"direction": frozenset({"missing_direction", "invalid_direction"}),
          "self_account": frozenset({"missing_identity"}),
          "self_name": frozenset({"missing_identity"})}
_BUCKETS = ((0.95, "ge_0_95"), (0.90, "0_90_0_95"), (import_columns.THRESHOLD, "0_75_0_90"))
THRESHOLD_BASIS = "bank_bill_template_split_holdout"
# Review votes are recorded, not adopted, until measured on held-out material.
REVIEW_MEASURED = False

QUESTION_LIMIT = "question_limit"
# Each reason's class (registry.CLASSES). Material that cannot carry a multi-line
# heading or that many columns is a missing tool: improvable. A region with no
# undecided column left has none for the field: the original cannot settle it.
# The question limit is a budget, and a column decided meanwhile was not asked: unfinished.
registry.register_reasons({"heading_not_single_line", "too_many_columns"}, kind="improvable")
registry.register_reasons({"no_open_columns"}, kind="undecidable")
registry.register_reasons({"column_already_decided", QUESTION_LIMIT})
# An account or name answer whose column does not look like the field is not
# offered (import_agreement.field_shape); the cell stays the user's choice. A
# heading alias the rules lack usually takes such a column back.
SHAPE_VETO = "answer_shape_mismatch"
registry.register_reasons({SHAPE_VETO, import_proofs.DIRECTION_CONFLICT}, kind="improvable")
# Fewer than five written rows, or the column could not be read back whole:
# the shape cannot be told (coordinator, 2026-12-11: two codes, two classes).
SHAPE_UNTOLD = "answer_shape_undecidable"
registry.register_reasons({SHAPE_UNTOLD}, kind="undecidable")

# Asks of the latest preview per import, kept so the original mapping cell can
# ask again first. Runtime state only: after a restart a new preview asks again.
_plans: dict[str, tuple[int, str, dict]] = {}
# The cells of the same preview left out past the question limit: (case, revision, {key: position}).
_skipped: dict[str, tuple[int, str, dict]] = {}
_plans_lock = threading.Lock()
_scheduled: list[threading.Thread] = []
_scheduled_lock = threading.Lock()


def _bucket(confidence):
    for floor, code in _BUCKETS:
        if confidence >= floor:
            return code
    return "lt_0_75"


def _unique_fields(summary):
    """(member, header row) -> {column: [fields]} from rule evidence with one candidate only."""
    decided = {}
    for proof in summary.get("mapping_evidence", ()):
        try:
            if int(str(proof["candidate_count"])) != 1:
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
    if whole_file and len(reasons) == 1:
        [key] = reasons
        reasons[key] |= {code for code, n in summary.get("reason_counts", {}).items() if n}
    return reasons


def _open_fields(unique, reasons, present=frozenset()):
    """Fields no rule column covers. `present` holds every field with any rule candidate:
    tied candidates stay with the rules and the user (the write entry refuses them too)."""
    held = {field for fields in unique.values() for field in fields}
    if _LEDGER_TIME not in held or not held & _LEDGER_AMOUNTS:
        return []
    return [field for field in import_columns.FIELDS
            if not (held | present) & _COVERS[field] and (field not in _NEEDS or reasons & _NEEDS[field])]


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


def _columns(cells, header, unique):
    """Every physical column of the heading row with the first non-blank data rows' original values."""
    headings = {cell["column"]: cell["value"] for cell in cells.get(header, ())}
    sample, rows = [], []
    for row in sorted(number for number in cells if number > header):
        # The text the preview reads, as str; None only where the row has no such cell.
        values = {cell["column"]: None if cell["value"] is None else str(cell["value"]) for cell in cells[row]}
        if any(value not in (None, "") for value in values.values()):
            sample.append(row)
            rows.append(values)
        if len(rows) == 3:
            break
    columns = [import_columns.Column(column, "" if heading is None else str(heading),
                                     tuple(row.get(column) for row in rows),
                                     (unique.get(column) or [None])[0])
               for column, heading in sorted(headings.items())]
    return columns, sample


def _header_digest(headings):
    """The whole heading row, every cell in its place, as one digest."""
    row = [[column, "" if heading is None else str(heading)] for column, heading in sorted(headings.items())]
    return sha256(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _heading_digest(heading):
    return sha256(heading.strip().encode()).hexdigest()


def _session_state(case_id, import_id):
    rows = db.q_raw("""select import_id, case_id, stage, source_state, sha256, request_json, expires_at from import_sessions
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


def _bound_revision(session):
    """The revision whose questions stay readable for this session, or None."""
    from .. import import_ready_evidence, imports

    if session is None:
        return None
    request = json.loads(session["request_json"] or "{}")
    if session["stage"] == "ready":
        # As import_ready_evidence.require_revision: a retained, unexpired preview only.
        if (session["source_state"] != "retained" or not session["expires_at"]
                or session["expires_at"] <= imports._now()):
            return None
        return (request.get(import_ready_evidence._KEY) or {}).get("revision")
    if session["stage"] not in _LIVE_STAGES:
        return None
    # An imported source withdrawn or replaced since takes no late answers.
    if session["stage"] == "done" and not db.q_raw(
            """select 1 from import_source_operations where case_id=? and source_id=? and active""",
            [session["case_id"], session["import_id"]]):
        return None
    return request.get(COMMITTED_REVISION)


def _live(case_id, import_id, revision):
    """Whether answers for this preview revision are still taken and shown."""
    return revision is not None and _bound_revision(_session_state(case_id, import_id)) == revision


def _layout(case_id, import_id, preview):
    """The preview's askable regions and their open fields, from the preview and its ready manifest only."""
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
    unique = _unique_fields(summary)
    reasons = _region_reasons(summary, every, len(every) == 1 and manifest.get("all_regions_sampled"))
    present = _present_fields(summary)
    open_cells = [(key, fields) for key in sorted(regions, key=lambda key: (members.index(key[0]), key[1]))
                  if (fields := _open_fields(unique.get(key, {}), reasons[key], present.get(key, set())))]
    return session, manifest, revision, members, regions, unique, open_cells


def plan(case_id, import_id, preview):
    """The asks for one ready preview and the positions left out past the question limit."""
    from .. import import_ready_evidence, imports

    layout = _layout(case_id, import_id, preview)
    if layout is None:
        return [], []
    session, manifest, revision, members, regions, unique, open_cells = layout
    profile = imports._table_profile(session)
    readings = json.loads(session["request_json"] or "{}").get(imports.READINGS_KEY) or {}
    # The member's last original row, where the preview recorded it.
    ends = {}
    for item in manifest.get("layout_members", ()):
        scope = item["scope"]
        headers = scope["header_rows"]
        for header, following in zip(headers, [*headers[1:], scope["source_rows"] + 1]):
            ends[scope["member_path"], header] = following - 1
    asks, skipped = [], []
    for (member, header), fields in open_cells:
        entry = regions[(member, header)]
        if len(asks) + len(fields) > MAX_ITEMS:
            # Past the limit nothing is read; each open field keeps a receipt with its reason.
            skipped += [(f"{revision[:12]}:{members.index(member)}:{header}:{field}", (member, header, field))
                        for field in fields]
            continue
        last = ends.get((member, header))
        if last is None:
            last = min((row - 1 for other, row in regions if other == member and row > header), default=None)
        boundary = last if last is not None else max(entry["scope"]["sample_rows"], default=header)
        rows = set(range(header, min(boundary, header + _SCAN_ROWS) + 1))
        with imports._source(session, snapshot=True) as snapshot:
            cells = import_ready_evidence._cells(snapshot, session, entry, rows, profile)
        columns, sample = _columns(cells, header, unique.get((member, header), {}))
        scope = {"source_sha256": session["sha256"], "member_path": member, "header_row": header,
                 "region_last_row": last, "preview_revision": revision,
                 "sample_rows": sample, "readings": readings}
        headings = {column.column: column.heading for column in columns}
        decided = set(unique.get((member, header), {}))
        for field in fields:
            position = f"{revision[:12]}:{members.index(member)}:{header}:{field}"
            asks.append((position, (member, header, field), columns, {**scope, "decided": decided}, headings))
    return asks, skipped


def _item(case_id, import_id, revision, policy, analysis, position, field, columns, scope, headings, runtime):
    asked = import_columns.material(field, columns)
    values = {column.column: column.values for column in columns}
    binding = {"source_revision": scope["source_sha256"], "analysis_revision": analysis, "policy": policy,
               "packet_version": import_columns.MATERIAL_VERSION,
               "question_version": import_columns.MATERIAL_VERSION,
               "threshold": str(import_columns.THRESHOLD), "preview_revision": revision,
               "review": review.binding(runtime(), measured=REVIEW_MEASURED, agree=import_agreement.switch())}

    if field == "direction":
        binding["proof_version"] = import_proofs.PROOF_VERSION

    def evidence():
        if isinstance(asked, str):
            return asked
        if not _live(case_id, import_id, revision):
            return "stale"
        # The material digest covers the open columns as well.
        return Evidence(binding, asked.sha256)

    # The answer column's shape (account and name fields), judged when the answer
    # is in and before adoption: reading the whole region back can take as long
    # as the preview's parse and must not run under the database lock adoption holds.
    shapes = {}

    def answered(provider, evidence):
        decision = import_columns.answer(provider, asked)
        if evidence.binding["review"] == "none":
            return decision

        def active():
            return _live(case_id, import_id, revision)

        if not active():
            return "stale"
        decision = review.with_review(provider, decision, asked.text, asked.question, asked.options,
                                      threshold=import_columns.THRESHOLD, abstain=(import_columns.ABSTAIN,),
                                      measured=REVIEW_MEASURED, agree=import_agreement.opened(field), active=active)
        if not active():
            return "stale"
        # Even an independent match is only a proposal. If we have no
        # admissible proof, let the host inspect the competing originals.
        if decision.review_gate and decision.review_gate.reason in {
                "review_abstained", "review_disagree", "review_vote_unmeasured"}:
            from . import evidence_import

            # Do not grant a guessed end-of-sheet or expand beyond this table.
            if type(scope.get("region_last_row")) is not int:
                return replace(decision, review_gate=gates.Gate(False, None, "investigation_tool_failed"))
            target = _region_binding(case_id, import_id, scope)
            target["columns"] = sorted(asked.open_columns)
            schemas = {name: evidence_import.schema(name, target["columns"]) for name in evidence_import.TOOLS}
            result = investigate.agent(provider, decision, asked.text, asked.question, asked.options,
                                       evidence_import.TOOLS, schemas, target, active)
            reason = result.reason
            if not reason:
                if result.answer == import_columns.ABSTAIN:
                    reason = "review_abstained"
                elif int(result.answer[1:]) not in asked.open_columns:
                    reason = "column_already_decided"
                elif not REVIEW_MEASURED:
                    # A further look is not a newly grounded first answer.
                    reason = ("review_disagree" if decision.review_gate.reason == "review_disagree"
                              and result.answer == decision.review else "review_vote_unmeasured")
            checked = gates.Gate(False, None, reason) if reason else gates.Gate(True, result.answer, None)
            decision = replace(decision, review=result.answer, review_gate=checked,
                               counts={**decision.counts, "review_tool_calls": result.calls})
        if decision.review_gate is not None and decision.review_gate.passed:
            decision = replace(decision, payload={"field": asked.field, "column": int(decision.review_gate.choice[1:])})
        return decision

    def answer(provider, evidence):
        decision = answered(provider, evidence)
        if isinstance(decision, str):
            return decision
        gate = decision.review_gate or decision.gate
        column = decision.payload.get("column") if isinstance(decision.payload, dict) else None
        if (field == "direction" and gate.passed and column in asked.open_columns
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
                        and session["sha256"] == scope["source_sha256"] and _bound_revision(session) == revision):
                    return decision
                return "stale"
            except import_proofs.Unreadable:
                return "proof_failed"
            if proof.reason == import_proofs.DIRECTION_CONFLICT:
                return proof.reason
            if proof.kind != import_proofs.NONE:
                decision = replace(decision, payload={**decision.payload, "proof": {
                    "kind": proof.kind, "version": proof.version, "counts": proof.counts}})
        if field in import_agreement.SHAPED and gate.passed and type(column) is int:
            texts = _whole_column(case_id, import_id, scope, column)
            shapes[column] = "stale" if texts is None else import_agreement.field_shape(field, texts)
        return decision

    def adopt(decision, _evidence):
        if (refused := import_columns.refusal(asked, decision)) is not None:
            return refused
        if not _live(case_id, import_id, revision):
            return "stale"
        column = decision.payload["column"]
        if field in import_agreement.SHAPED:
            # Judged in `answer`; a column it did not judge is not offered.
            shape = shapes.get(column)
            if shape == "stale":
                return "stale"
            if shape == "misfits":
                return SHAPE_VETO
            if shape != "fits":
                return SHAPE_UNTOLD
        header = _header_digest(headings)
        # Three votes of three on the first answers' own choice only: a
        # two-of-three review vote never makes a column adopted without the user.
        agreement = gates.unanimous(decision.first, decision.gate, decision.review, abstain=(import_columns.ABSTAIN,))
        if decision.review_gate is not None:
            agreement = gates.Gate(False, None, "review_disagree")
        held = import_agreement.refusal(field, (agreement.passed, agreement.reason), headings[column],
                                        values.get(column, ()), header, column)
        staged = {
            "kind": "column_use_decision", "version": 1,
            "scope": {key: scope[key] for key in ("source_sha256", "member_path", "header_row",
                                                  "region_last_row", "preview_revision")},
            "field": field, "column": column,
            # The whole original heading, without surrounding blanks (the models see at most its first 40 characters).
            "heading_sha256": _heading_digest(headings[column]),
            "header_sha256": header,
            "basis": "model_header_choice",
            "proof": decision.payload.get("proof", {"kind": "none"}) if held else {"kind": import_agreement.PROOF_KIND},
            "admission": "confirm_required" if held else "auto",
            "agreement": {"admitted": held is None, "reason": held},
            "first": [{"model": tag, "choice": decision.first[tag].choice,
                       "confidence_bucket": _bucket(decision.first[tag].confidence)}
                      for tag in sorted(decision.first)],
            "review": None if decision.review is None else {"model": review.RECHECK, "choice": decision.review},
            "material_sha256": decision.material_sha256,
            "material_counts": {**decision.counts, "sampled_rows": list(scope["sample_rows"])},
            "runtime_revision": runtime_revision(runtime()),
            "gate": {"threshold": str(import_columns.THRESHOLD), "threshold_basis": THRESHOLD_BASIS},
        }
        _stage(case_id, import_id, revision, position, staged)
        return None

    return Pending(int(case_id), DOMAIN, position, evidence, answer, adopt)


def _region_binding(case_id, import_id, scope):
    return {"case_id": int(case_id), "import_id": import_id,
            **{key: scope[key] for key in ("preview_revision", "source_sha256", "member_path", "header_row",
                                           "region_last_row")}}


def _whole_column(case_id, import_id, scope, column):
    """The answer column's ledger cells over the whole region, read back from the retained original;
    None when the preview moved on meanwhile. Nothing where the region cannot be read whole (its last
    row unknown, past the evidence read's cell limit, or the original gone): the shape cannot be told
    from a sample, so the answer is then not offered."""
    from . import evidence_import

    if type(scope.get("region_last_row")) is not int:
        return ()
    binding = _region_binding(case_id, import_id, scope)
    try:
        region = evidence_import._read(binding)
    except evidence_import.Unavailable as refused:
        return None if refused.args[:1] == ("stale",) else ()
    except ValueError:
        return ()
    return region.cells.get(column, ())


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
    """Stage the column the user confirmed under this same heading row, without a model. False when none fits."""
    header = _header_digest(headings)
    rows = db.q_raw("""select column_number, heading_sha256, confirmed_at from import_column_memory
                       where header_sha256=? and field=?""", [header, field])
    if not rows:
        return False
    column = rows[0]["column_number"]
    # The same heading row, but a column a rule now decides is the rule's.
    if (column not in headings or column in scope["decided"]
            or _heading_digest(headings[column]) != rows[0]["heading_sha256"]):
        return False
    if not _live(case_id, import_id, revision):
        return True
    _stage(case_id, import_id, revision, position, {
        "kind": "column_use_decision", "version": 1,
        "scope": {key: scope[key] for key in ("source_sha256", "member_path", "header_row",
                                              "region_last_row", "preview_revision")},
        "field": field, "column": column, "heading_sha256": rows[0]["heading_sha256"], "header_sha256": header,
        "basis": REMEMBERED, "proof": {"kind": "none"}, "admission": "confirm_required",
        "first": [], "review": None, "material_sha256": header, "material_counts": {},
        "runtime_revision": None, "gate": {}})
    return True


def enqueue(app, case_id, import_id, preview):
    """Ask the open columns of one ready preview. Returns how many items were queued."""
    asks, skipped = plan(case_id, import_id, preview)
    revision = (preview.get("ready_evidence") or {}).get("revision")
    queue = for_app(app)
    runtime = queue._runtime
    policy = (preview.get("table_summary") or {}).get("profile") or ""
    # The analysis state is read and, for a new case, written on the shared connection: under its lock.
    with db.transaction():
        analysis = analysis_snapshot.revision(int(case_id))
    # A column the user confirmed under the same heading row is offered again, asking no model.
    asks = [ask for ask in asks if not _remembered(case_id, import_id, revision, ask[0], ask[1][2], ask[3], ask[4])]
    items = {key: _item(case_id, import_id, revision, policy, analysis, position, key[2], columns, scope,
                        headings, runtime)
             for position, key, columns, scope, headings in asks}
    with _plans_lock:
        # A slower enqueue of an older preview never replaces a newer one.
        current = _current(case_id, import_id, revision) is not None
        if current:
            if items:
                _plans[import_id] = (int(case_id), revision, items)
            else:
                _plans.pop(import_id, None)
            if skipped:
                _skipped[import_id] = (int(case_id), revision, {key: position for position, key in skipped})
            else:
                _skipped.pop(import_id, None)
    _prune(case_id)
    if not current:
        return 0
    for position, _key in skipped:
        registry.record(case_id, DOMAIN, position, outcome="undecided", reason=QUESTION_LIMIT,
                        binding_sha256=sha256(f"{DOMAIN}:{position}:{QUESTION_LIMIT}".encode()).hexdigest())
    return sum(queue.submit(item) for item in items.values())


def schedule(app, case_id, import_id, preview):
    """Run `enqueue` off the request: the preview is answered first and a
    failure here never reaches it. Only the error type is logged."""
    if not preview.get("ready_evidence"):
        return None

    def run():
        try:
            enqueue(app, case_id, import_id, preview)
        except Exception as error:
            _log.error("import 2+1 enqueue failed: %s", type(error).__name__)

    thread = threading.Thread(target=run, daemon=True, name="import-decisions")
    with _scheduled_lock:
        _scheduled[:] = [item for item in _scheduled if item.is_alive()]
        _scheduled.append(thread)
    thread.start()
    return thread


def settle(app, timeout):
    """Tests: wait for scheduled enqueues and the queue."""
    with _scheduled_lock:
        threads = list(_scheduled)
    for thread in threads:
        thread.join(timeout)
    return for_app(app).wait_idle(timeout)


def _require(case_id, import_id, revision):
    from .. import imports

    imports._session(case_id, import_id)  # 404 for another case's or a missing import
    if not _live(case_id, import_id, revision):
        raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")


def ask(app, case_id, import_id, revision, member_path, header_row, field):
    """The original mapping cell asks again, first in the queue. False when it
    is already queued or running, or settled for this question."""
    _require(case_id, import_id, revision)
    with _plans_lock:
        owner, bound, items = _plans.get(import_id, (None, None, {}))
    item = items.get((member_path, header_row, field)) if (owner, bound) == (int(case_id), revision) else None
    if item is None:
        raise ServiceError(404, "column_question_unavailable", "该映射格当前没有待问的原列用途，请重新预览")
    return for_app(app).submit(item, front=True)


# How the original mapping cell shows a planned question: still being decided
# (queued, running or not yet answered), decided (an answer is staged or frozen),
# or undecided (the attempt ended without one, with its reason and class).
DECIDING, DECIDED, UNDECIDED = "deciding", "decided", "undecided"


def cells(app, case_id, import_id, revision):
    """The planned questions of this preview revision and where each stands."""
    with _plans_lock:
        owner, bound, items = _plans.get(import_id, (None, None, {}))
        left = _skipped.get(import_id, (None, None, {}))
    planned = {key: item.position for key, item in items.items()} if (owner, bound) == (int(case_id), revision) else {}
    if left[:2] == (int(case_id), revision):
        planned.update(left[2])
    if not planned:
        return []
    queued = {entry["position"] for entry in for_app(app).state(case_id)["pending"] if entry["domain"] == DOMAIN}
    staged = {row["position"] for row in db.q_raw(
        """select position from import_column_decisions where case_id=? and import_id=? and preview_revision=?""",
        [int(case_id), import_id, revision])}
    found = registry.latest(case_id, DOMAIN, planned.values())
    shown = []
    for (member_path, header_row, field), position in sorted(planned.items(), key=lambda pair: pair[1]):
        cell = {"position": position, "member_path": member_path, "header_row": header_row, "field": field,
                "state": DECIDING, "reason": None, "reason_class": None}
        outcome, reason = found.get(position, (None, None))
        if position in queued:
            pass
        elif position in staged or outcome == "adopted":
            # A staged answer stands even where a later binding ended without one.
            cell["state"] = DECIDED
        elif outcome is not None:
            # Every other ending: a failed or stale question may be asked again at the cell,
            # a settled one (or one past the limit) is the user's own choice there.
            cell.update(state=UNDECIDED, reason=reason, reason_class=registry.reason_class(reason))
        shown.append(cell)
    return shown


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


def questions(app, case_id, import_id, preview):
    """How many cells of this preview go to the background (asked, or offered from memory);
    0 when the models cannot answer now. From the preview alone: no original is read."""
    from .. import decisions

    runtime = getattr(app.state, "model_runtime", None)
    if not decisions.runtime_present(app.state) or not preview.get("ready_evidence"):
        return 0
    try:
        if (runtime.status() or {}).get("state") != "ready":
            return 0
        layout = _layout(case_id, import_id, preview)
    except Exception:
        return 0
    if layout is None:
        return 0
    count = 0
    for _key, fields in layout[-1]:
        if count + len(fields) <= MAX_ITEMS:
            count += len(fields)
    return count


def staged(case_id, import_id, revision):
    """Staged decisions of the current preview revision."""
    _require(case_id, import_id, revision)
    rows = db.q_raw("""select position, decision_json from import_column_decisions
                       where case_id=? and import_id=? and preview_revision=? order by position""",
                    [int(case_id), import_id, revision])
    from .. import import_column_decision, imports

    request = json.loads(imports._session(case_id, import_id)["request_json"] or "{}")
    return ([{"position": row["position"], **import_agreement.current(json.loads(row["decision_json"])),
              "status": "suggested"} for row in rows]
            + import_column_decision.listed(request))


def _prune(case_id):
    """Drop staged decisions and plans whose import no longer reads that preview revision
    (a new preview, a deleted session, a failed import)."""
    with _plans_lock:
        plans = [(import_id, bound) for import_id, (owner, bound, _items) in _plans.items() if owner == int(case_id)]
    for import_id, bound in plans:
        session = _session_state(case_id, import_id)
        # After the import a plan is kept only while its questions are unanswered (late answers).
        # Dropped here, at the case's next enqueue: memory only, bounded by the imports of this process.
        if not _live(case_id, import_id, bound) or (session["stage"] != "ready" and not pending(case_id, import_id, bound)):
            with _plans_lock:
                if _plans.get(import_id, (None, None))[1] == bound:
                    del _plans[import_id]
    with _plans_lock:
        left = [(import_id, bound) for import_id, (owner, bound, _keys) in _skipped.items() if owner == int(case_id)]
    for import_id, bound in left:
        if not _live(case_id, import_id, bound):
            with _plans_lock:
                if _skipped.get(import_id, (None, None))[1] == bound:
                    del _skipped[import_id]
    for row in db.q_raw("select distinct import_id, preview_revision from import_column_decisions where case_id=?",
                        [int(case_id)]):
        if not _live(case_id, row["import_id"], row["preview_revision"]):
            db.x("delete from import_column_decisions where import_id=? and preview_revision=?",
                 [row["import_id"], row["preview_revision"]])