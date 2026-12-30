"""Compatibility boundary for the diverging table and re-read histories above generation 48.

A generation orders revisions in one family only. The 62d3 transfer (49)
wrote table v14 with amount-sign v12. Other builds used both numbers with
different meanings. Never infer compatibility from those numbers alone.
"""
import json

FAMILY = "fundstrace-62d3-v1"
KEY = "_reading_family"
FIRST = 50
TRANSFER = "table-structure-reading-v14"
FIRST_QUALIFIED = "table-structure-62d3-v15"
CURRENT = "table-structure-62d3-v16"
INCOMPATIBLE = "本数据库的流水读法属于另一版本或无法核实。请用生成该库的版本打开，原有记录未改动。"


class IncompatibleDatabase(RuntimeError):
    """This build cannot safely interpret the retained registration history."""


def compatible_receipt(readings):
    """After normal name/version checks, disambiguate the old unqualified v14."""
    if readings.get("table_structure") != TRANSFER:
        return True
    return (readings.get("amount_sign") == "amount-sign-reading-v12"
            and readings.get("unit_statement") == "unit-statement-reading-v3"
            and readings.get("cell_reading") == "cell-reading-v7"
            and readings.get("posting_identity") == "posting-identity-v12+unmapped-source-reference-v5")


def decode_object(text):
    """Do not let different readers choose different copies of a version.

    The exception has no label, path or content from the request.
    """
    def single(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Repeated field")
        return result

    value = json.loads(text, object_pairs_hook=single)
    if not isinstance(value, dict):
        raise ValueError("Expected an object")
    return value


def _versions(request, saved):
    """Validate both historical and named labels, even when one would win."""
    from .services import imports

    current = imports._current_readings()
    if not isinstance(saved, dict) or not saved.keys() <= current.keys():
        return False
    for name, value in saved.items():
        if type(value) is not int or not 0 <= value <= current[name]:
            return False
    for name, legacy in imports._LEGACY_READING_KEYS.items():
        if legacy in request:
            value = request[legacy]
            if (name not in current or type(value) is not int or not 0 <= value <= current[name]
                    or name in saved and saved[name] != value):
                return False
    if imports.SOURCE_CURRENCY_INTERPRETATION_KEY in request:
        currency = request[imports.SOURCE_CURRENCY_INTERPRETATION_KEY]
        if type(currency) is not int or not 0 <= currency <= imports.SOURCE_CURRENCY_INTERPRETATION_VERSION:
            return False
    return True


def compatible_request(request, generation):
    """A full ready/commit envelope, before comparing a frozen request or using its readers."""
    if not isinstance(request, dict):
        return False
    saved = request.get("_readings", {})
    if not _versions(request, saved):
        return False
    family = request.get(KEY)
    if family is not None and family != FAMILY:
        return False
    written = request.get("_interpretation_generation", 0)
    if type(written) is not int or not 0 <= written <= generation or written >= FIRST and family != FAMILY:
        return False
    version = saved.get("table_structure", request.get("_table_structure_reading"))
    direction = saved.get("amount_sign", request.get("_amount_sign_interpretation"))
    cell = saved.get("cell_reading", request.get("_cell_reading_interpretation"))
    if cell is not None and (type(cell) is not int or cell > 8 or cell == 8 and family != FAMILY):
        return False
    posting = request.get("_posting_identity_interpretation")
    if posting is not None and (type(posting) is not int or not 0 <= posting <= 13 or posting == 13 and family != FAMILY):
        return False
    if direction is not None and (type(direction) is not int or direction > 12):
        return False
    if version is None:
        return True
    if type(version) is not int or version > 16:
        return False
    if version in (15, 16):
        return family == FAMILY
    if version == 14:
        return direction == 12 and saved.get("cell_reading") == 7 and saved.get("unit_statement") == 3
    return True


def check_database(con):
    """Run inside the opening transaction, before any schema or derived-state changes.

    Read only compact version labels, including a request that has no source
    yet. A database predating the columns keeps the usual migration path.
    """
    from . import importer
    from .services import upgrade_reread

    columns = dict(con.execute("""select table_name, list(column_name) from information_schema.columns
        where table_schema='main' and table_name in ('case_rereads','import_sources','import_sessions',
            'case_reversals','same_side_own_prints','mirror_fold_groups') group by table_name""").fetchall())
    if columns.keys() & {"case_reversals", "same_side_own_prints", "mirror_fold_groups"}:
        raise IncompatibleDatabase(INCOMPATIBLE)
    generation = upgrade_reread.REREAD_GENERATION
    recovering = set()
    if "case_rereads" in columns:
        lineage = "reading_family" if "reading_family" in columns["case_rereads"] else "null"
        if con.execute(f"""select 1 from case_rereads where greatest(generation,declined_generation)>?
                or ({lineage} is distinct from ? and (greatest(generation,declined_generation)>=?
                    or {lineage} is not null)) limit 1""", [generation, FAMILY, FIRST]).fetchone():
            raise IncompatibleDatabase(INCOMPATIBLE)
        # A generation-49 restoration without a family name needs a
        # corroborating receipt in this very case, never in a neighbouring one.
        recovery = [f"{column} is not null" for column in ("snapshot_dir", "staging_dir")
                    if column in columns["case_rereads"]]
        if "restore_due" in columns["case_rereads"]:
            recovery.append("restore_due")
        if recovery:
            recovering = {case for case, in con.execute(f"""select case_id from case_rereads
                where generation=49 and {lineage} is null and ({" or ".join(recovery)})""").fetchall()}
    if "readings_json" in columns.get("import_sources", ()):
        for case, raw in con.execute("""select distinct case_id, readings_json from import_sources
                                       where readings_json is not null""").fetchall():
            try:
                recorded = decode_object(raw)
            except (ValueError, TypeError, RecursionError):
                raise IncompatibleDatabase(INCOMPATIBLE) from None
            if not importer.valid_readings(recorded):
                raise IncompatibleDatabase(INCOMPATIBLE)
            if recorded.get("table_structure") == TRANSFER:
                recovering.discard(case)
    if recovering:
        raise IncompatibleDatabase(INCOMPATIBLE)
    if "request_json" in columns.get("import_sessions", ()):
        from .services import imports

        keys = ("_interpretation_generation", KEY, "_readings", "_posting_identity_interpretation",
                imports.SOURCE_CURRENCY_INTERPRETATION_KEY, *imports._LEGACY_READING_KEYS.values())
        # Only the labels leave the engine. Check unique top-level keys too:
        # json_extract can select a different occurrence from json.loads.
        # TRY prevents a malformed document appearing in the open error.
        rows = con.execute("""select distinct try(case when json_type(request_json)='OBJECT'
                and len(json_keys(request_json))=list_unique(json_keys(request_json))
                then json_extract(request_json, ?::varchar[]) end)
            from import_sessions where request_json is not null""", [["$." + key for key in keys]])
        while batch := rows.fetchmany(256):
            for values, in batch:
                if values is None:
                    raise IncompatibleDatabase(INCOMPATIBLE)
                try:
                    request = {key: decode_object(value) if key == "_readings" else json.loads(value)
                               for key, value in zip(keys, values) if value is not None}
                except (TypeError, ValueError, RecursionError):
                    raise IncompatibleDatabase(INCOMPATIBLE) from None
                if not compatible_request(request, generation):
                    raise IncompatibleDatabase(INCOMPATIBLE)
