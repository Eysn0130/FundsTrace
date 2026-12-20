"""Compare all physical column uses of a retained import and its fresh P5/P6 probe.

The public mapping only describes the first header. Neither the sampled ready
manifest nor the list of decisions enumerates all columns used by the parser.
"""
import hashlib
import json

from app import db, same_ledger_repeat, source_column_use, table_amount_sign, table_import
from . import import_column_decision, import_column_values, import_ready_evidence
from .cases import ServiceError


KEY = "_region_mapping_v1"
# Only a distinct assignment or holder scope changes the meaning of a
# binding. Ordinary alias explanations and reader version labels can change.
_ASSIGNMENTS = frozenset({
    import_column_decision.RULE, import_column_decision.VERIFIED, import_column_decision.AGREED,
    import_column_decision.CONFIRMED, "reported_holder_name", "matched_query_account_name",
})


def posting_bindings(plan):
    return sorted((item["member_path"], str(item["header_row"]), str(item["column_index"]),
                   item["field"], item["column"], str(item["candidate_count"]), item["unit"], item["unit_factor"],
                   item.get("posting_declarations", ""))
                  for item in plan.get("mapping_evidence", ()) if item["basis"] == table_import.POSTING_BINDING)


def freeze(session, plan, *, legacy=False):
    """Record a bounded signature at preview/repreview, reproducible from the table receipt.

    The parser uses integer coordinates and the receipt stringifies them.
    Keep every candidate, including ties, independent of enumeration order.
    Exclude sample rows, display messages and the parser's own contract hash.
    """
    members = sorted((item["member_path"], item["role"], item["sha256"], item["size_bytes"], item["encoding"])
                     for item in plan["members"])
    documents = [{key: doc[key] for key in (
        "member_path", "sheet", "role", "source_role", "mode", "mapping", "amount_model",
        "header_row", "header_rows", "tier_parent_rows", "source_rows"
    ) if key in doc} for doc in plan["documents"]]
    documents.sort(key=lambda doc: doc["member_path"])
    columns = sorted((
        item["member_path"], str(item["header_row"]), str(item["column_index"]), item["field"],
        item["column"], item["basis"] if item["basis"] in _ASSIGNMENTS else "", str(item["candidate_count"]),
        *(str(item.get(key, "")) for key in ("unit", "unit_factor", "source_role", "parent_row",
                                             "query_account_column", "own_account_column", "time_format"))
    ) for item in plan["mapping_evidence"] if item["basis"] != table_import.POSTING_BINDING)
    # The optional editor repeats the parser's assignments. A receipt can
    # omit it while still reading every column. Keep only additional uses,
    # exclusions and primary choices, even when the public map is unchanged.
    uses = []
    if regions := plan.get("column_regions"):
        assigned = {column[:4] for column in columns}
        # Reported-only headers allow keeping a physical column as-is,
        # never choosing it as primary. The internal plan and old receipts
        # omit the API's default False for these columns.
        retain_only = plan["profile"] in table_import.CSV_REPORTED_HEADER_PROFILES
        for region in regions:
            for col in region["columns"]:
                position = region["member_path"], str(region["header_row"]), str(col["index"])
                fields = col["fields"]
                primary = col.get("primary", False) if retain_only else col["primary"]
                if (primary or (col["options"] and not fields)
                        or any((*position, field) not in assigned for field in fields)):
                    uses.append((*position, sorted(fields), primary))
        uses.sort()
    payload = [session["sha256"], session["size_bytes"], members, documents, columns, uses]
    if not legacy and (posting := posting_bindings(plan)):
        payload.append(posting)
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def finish_probe(old, preview):
    """Use the same deterministic rules as a plain upload, keeping the probe private.

    Call inside the redo preview slot, with the probe id already saved for cleanup.
    A P5 probe needs review_of as well as replacing so a rule repreview still
    excludes only the source being replaced.
    """
    from . import imports

    if old["surface"] != "v1":
        return preview
    imports._redo_rules.binding = preview["import_id"], old["import_id"]
    try:
        return imports.apply_preview_rules(preview)
    finally:
        del imports._redo_rules.binding


class _OrderChanged(ValueError):
    pass


def _order_facts(plan):
    """Only effective sequence evidence, never a new note or policy label."""
    from app import event_resolution

    facts = []
    for record in plan.get("records", ()):
        value = (record.get("details") or {}).get(event_resolution.LEDGER_FIELD)
        if not value:
            continue
        note = json.loads(value)
        cells = tuple((column, number) for column, number in note.get("posting_cells", ()) if number)
        if note["posting_order"] or cells:
            facts.append((record["member_path"], record["source_row"], note["posting_scope"],
                          note["posting_order"], cells))
    return sorted(facts)


def _previous(old, frozen, *, posting, new, ready):
    """Recompute from this registration's receipt or a verified replay of its frozen request."""
    from . import imports

    readings = frozen.get(imports.READINGS_KEY)
    if not isinstance(readings, dict):
        return None
    # Generation 38 introduced posting order alongside amount v12 and
    # endpoints v7. Missing is historical only under the earlier readers.
    absent = table_import.ORDER_KEY not in readings
    if absent:
        amount = readings.get(table_amount_sign.RECEIPT_KEY)
        endpoints = readings.get(table_import.BANK_ENDPOINT_KEY, 1)
        if not (type(amount) is int and 1 <= amount <= 11
                and type(endpoints) is int and 1 <= endpoints <= 6):
            return None
    else:
        order = readings[table_import.ORDER_KEY]
        if type(order) is not int or order not in table_import.ORDER_READINGS:
            return None
    summary = None
    if old["stage"] == "done":
        receipt = json.loads(old["result_json"])
        if (receipt["source_id"] != old["import_id"]
                or receipt["table_summary"]["profile"] != frozen["_table_profile"]):
            return None
        summary = receipt["table_summary"]
        if readings.get(table_import.ORDER_KEY) == table_import.ORDER_VERSION and (not posting or posting_bindings(summary)):
            previous = freeze(old, summary)
            return previous if frozen.get(KEY, previous) == previous else None
    elif old["stage"] not in ("parsing", "importing") or old["result_json"] is not None:
        return None

    # Interrupted commits and older receipts without the physical posting
    # need the historical parser. Use the column reader's verified
    # snapshot and frozen parser options, never a fresh upload as old evidence.
    # It cannot replay retired cell or balance readings. The endpoint gate
    # was absent before bank-endpoints-v1. Repeats apply only at binding.
    for name, (version, _) in imports._READING_GATES.items():
        if (name == same_ledger_repeat.RECEIPT_KEY
                or name == table_import.ORDER_KEY and absent
                or name == table_import.BANK_ENDPOINT_KEY and name not in readings):
            continue
        saved = readings.get(name)
        if type(saved) is not int or not 1 <= saved <= version:
            return None
        if saved != version and name in (table_import.CELL_READING_RECEIPT_KEY, table_import.BALANCE_READING_RECEIPT_KEY):
            return None
    parsed = import_column_values._plan(old, frozen, imports._table_profile(old))
    try:
        if (parsed[2] != frozen["mode"] or parsed[3] != frozen["mapping"]
                or list(parsed[0].columns) != json.loads(old["columns_json"])):
            return None
        plan = parsed[0].attrs["table_plan"]
        previous = freeze(old, plan)
        # A pre-v12 seal only covers the former subset. Check that subset
        # against the actual frozen request before using the replayed roles.
        if (summary is not None and freeze(old, summary) != previous) or frozen.get(KEY, previous) != previous:
            version = readings.get(table_amount_sign.RECEIPT_KEY)
            if type(version) is not int or version >= 12:
                return None
            legacy = freeze(old, plan, legacy=True)
            if (frozen.get(KEY, legacy) != legacy or summary is not None and freeze(old, summary) != legacy):
                return None
        if readings.get(table_import.ORDER_KEY) != table_import.ORDER_VERSION:
            # Reparse each side under its own verified reading. Order is
            # record evidence, not a column in the public preview mapping.
            current = import_column_values._plan(new, ready, imports._table_profile(new))
            try:
                if _order_facts(plan) != _order_facts(current[0].attrs["table_plan"]):
                    raise _OrderChanged()
            finally:
                imports._close_staging(current)
        return previous
    finally:
        imports._close_staging(parsed)


def matches(old, preview, *, reread=False):
    """Check the final automatic probe before adopting it. Run outside the write lock."""
    from . import imports

    try:
        frozen = json.loads(old["request_json"])
        if (not isinstance(frozen, dict) or preview.get("automatic") is not True
                or preview["mode"] != frozen["mode"] or old["mode"] != frozen["mode"]
                or json.loads(old["mapping_json"]) != frozen["mapping"]
                or preview["mapping"] != frozen["mapping"] or frozen.get(source_column_use.CHOICES)
                or not imports._fresh_upload_reproduces(old, frozen)):
            return False
        rows = db.q_raw("select * from import_sessions where import_id=?", [preview["import_id"]])
        if not rows:
            return False
        new = rows[0]
        ready = json.loads(new["request_json"] or "{}")
        evidence = preview.get("ready_evidence") or preview.get("layout_review") or {}
        if (not isinstance(ready, dict) or new["stage"] != "ready"
                or ready.get(imports._REDO_PROBE_OF) != old["import_id"]
                or new["source_state"] != "retained" or old["source_state"] != "retained"
                or any(new[k] != old[k] for k in ("case_id", "surface", "sha256", "size_bytes", "filename", "suffix"))
                or (new["surface"] == "v1" and preview["case_id"] != str(new["case_id"]))
                or new["mode"] != preview["mode"] or json.loads(new["mapping_json"]) != preview["mapping"]):
            return False
        if evidence or import_ready_evidence._KEY in ready:
            import_ready_evidence.require_revision(new, evidence["revision"])
        if "_table_profile" not in frozen:
            # These readers only have a single mapping, no table regions.
            return ("_table_profile" not in ready and "table_summary" not in preview
                    and json.loads(new["columns_json"]) == json.loads(old["columns_json"]))
        if (preview["table_summary"]["profile"] != ready["_table_profile"]
                or import_column_decision.regions(frozen) != import_column_decision.regions(ready)):
            return False
        current = freeze(new, preview["table_summary"])
        # Only the historical request can predate sealing. Check both
        # digests against the actual bindings, not just against each other.
        if ready.get(KEY) != current:
            return False
        previous = _previous(old, frozen, posting=bool(posting_bindings(preview["table_summary"])),
                             new=new, ready=ready)
        return previous == current
    except _OrderChanged:
        if reread:
            raise ServiceError(409, "posting_order_repreview", "记账顺序的原件依据变化，请重新预览后确认") from None
        return False
    except (KeyError, TypeError, ValueError, ServiceError):
        return False
