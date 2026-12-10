"""Whole-column statistics of one table region of a ready preview (I1, for the 2+1 import line).

An in-process interface: no HTTP route, no contract. For every physical column
of one region it reports how many cells are written, how many are digits
only, the stored cell kinds, the length distribution, a bounded enumeration
where the column is a small vocabulary, row-by-row agreement with chosen
columns, and the share of rows the running balance closes when the rows are
grouped by a chosen column. It reads the whole region from the retained
original in one streaming pass (import_originals.iter_region_rows): it is
not bounded by the 256-row or file-size limits of the layout review, only by
the parse limits.

Identity values never leave it (advisor review H4): a column whose values
look like account or card numbers reports only how many distinct values it
holds and how many rows each has, by order of first appearance; a
comparison reports only counts and the first differing row number. Raw
values are enumerated only for a column of short vocabulary words.

Balance facts (amount, direction, balance, clock) are those the session's
own readings give (imports._reading_options), parsed once more; the shared
balance chain (balance_chain.analyse, read only) decides which rows close, in
its own posting order.
"""
from __future__ import annotations

from collections import Counter, OrderedDict
import csv
from decimal import Decimal
import hashlib
import json
import re
import unicodedata
import zipfile

from app import balance_chain, import_originals, table_import
from . import import_ready_evidence
from .cases import ServiceError

COLUMN_PROFILE_VERSION = "import-column-profile-v1"
MAX_GROUP_COLUMNS = 8
MAX_ENUM_LIMIT = 64
MAX_BALANCE_ROWS = 1_000_000
_DIGITS = re.compile(r"[0-9]+")
_IDENTITY_SHAPE = re.compile(r"[0-9]{4,}")
_EMPTY = frozenset({"", "null", "none"})


def _clean(text):
    return unicodedata.normalize("NFKC", text if isinstance(text, str) else str(text)).strip()


def _identity_shaped(value):
    """A value that may be an account, card, document or amount number: never enumerated."""
    return bool(_IDENTITY_SHAPE.search(value)) or len(value) > 32


def _rate(proved, total):
    return str((Decimal(proved) / Decimal(total)).quantize(Decimal("0.0001"))) if total else None


def profile_rows(headings, rows, *, columns=None, compare_with=(), enum_limit=32):
    """Column statistics of ``rows`` (``(row number, {column: (kind, text)})`` in source order); pure.

    ``headings`` maps a physical column (1-based) to its header text.
    """
    enum_limit = max(1, min(int(enum_limit), MAX_ENUM_LIMIT))
    wanted = sorted(columns) if columns else sorted(headings)
    compared = sorted(set(compare_with))
    stats = {column: {"nonempty": 0, "blank": 0, "missing": 0, "digits_only": 0, "leading_zero": 0,
                      "kinds": Counter(), "lengths": Counter(), "values": OrderedDict(), "overflow": False,
                      "shaped": False, "same_as": {other: {"both_present": 0, "equal_text": 0, "equal_key": 0,
                                                            "different": 0, "first_difference": None,
                                                            "only_this": 0, "only_other": 0}
                                                    for other in compared if other != column}}
             for column in wanted}
    first = last = None
    scanned = 0
    for number, cells in rows:
        scanned += 1
        first = number if first is None else first
        last = number
        texts = {column: _clean(cells[column][1]) if column in cells else None for column in {*wanted, *compared}}
        for column in wanted:
            item = stats[column]
            text = texts[column]
            if column not in cells:
                item["missing"] += 1
                item["kinds"]["missing"] += 1
            else:
                item["kinds"][cells[column][0]] += 1
            if not text or text.lower() in _EMPTY:
                if column in cells:
                    item["blank"] += 1
            else:
                item["nonempty"] += 1
                item["lengths"][len(text)] += 1
                if _DIGITS.fullmatch(text.replace(" ", "")):
                    item["digits_only"] += 1
                    if len(text) > 1 and text.startswith("0"):
                        item["leading_zero"] += 1
                item["shaped"] = item["shaped"] or _identity_shaped(text)
                if not item["overflow"]:
                    seen = item["values"].get(text)
                    if seen is None:
                        if len(item["values"]) >= enum_limit:
                            item["overflow"] = True
                            item["values"].clear()
                        else:
                            item["values"][text] = [1, number]
                    else:
                        seen[0] += 1
            for other, comparison in item["same_as"].items():
                left, right = text or "", texts.get(other) or ""
                if left and right:
                    comparison["both_present"] += 1
                    left_key = table_import._spelling_key(left)
                    right_key = table_import._spelling_key(right)
                    if left == right:
                        comparison["equal_text"] += 1
                    if (left_key == right_key) if left_key is not None and right_key is not None else left == right:
                        comparison["equal_key"] += 1
                    else:
                        comparison["different"] += 1
                        if comparison["first_difference"] is None:
                            comparison["first_difference"] = number
                elif left:
                    comparison["only_this"] += 1
                elif right:
                    comparison["only_other"] += 1
    result = []
    for column in wanted:
        item = stats[column]
        heading = headings.get(column, "")
        values = item["values"]
        if item["overflow"]:
            enum = {"bounded": False}
        elif item["shaped"]:
            # H4: identity-shaped values are counted by order, never shown.
            enum = {"bounded": True, "distinct": len(values),
                    "ordinal_counts": [count for count, _first in values.values()]}
        else:
            enum = {"bounded": True, "distinct": len(values),
                    "values": [{"value": value, "count": count, "first_row": first_row}
                               for value, (count, first_row) in values.items()]}
        result.append({
            "column": column, "heading": heading,
            "heading_sha256": hashlib.sha256(heading.encode("utf-8")).hexdigest(),
            "nonempty": item["nonempty"], "blank": item["blank"], "missing": item["missing"],
            "digits_only": item["digits_only"], "leading_zero": item["leading_zero"],
            "kinds": dict(sorted(item["kinds"].items())),
            "length_counts": {str(length): count for length, count in sorted(item["lengths"].items())},
            "enum": enum,
            "same_as": [{"column": other, **comparison} for other, comparison in item["same_as"].items()],
        })
    return result, {"first_row": first, "last_row": last, "scanned_rows": scanned}


def group_balance_rates(facts, groups):
    """Share of balance rows the chain proves, read whole and grouped by each column; pure.

    ``facts``: ``[(row number, currency, Entry)]`` in physical order, one per
    data row (a row without money is ``Entry(None, ())``). ``groups``:
    ``{column: {row number: text}}``. Returns ``({"eligible_rows", "whole_proved_rows",
    "whole_rate"}, {column: {"groups", "eligible_rows", "proved_rows", "rate"}})``.
    """
    eligible = {number for number, _currency, entry in facts if entry.balance is not None and entry.movements}

    def proved(keyed):
        count = 0
        for stream in balance_chain.streams(keyed).values():
            chain = balance_chain.analyse(entry for _number, entry in stream)
            count += sum(1 for position, (number, _entry) in enumerate(stream)
                         if number in eligible and chain.proved(position))
        return count
    whole_proved = proved([(currency, number, entry) for number, currency, entry in facts])
    whole = {"eligible_rows": len(eligible), "whole_proved_rows": whole_proved,
             "whole_rate": _rate(whole_proved, len(eligible))}
    grouped = {}
    for column, cells in groups.items():
        keyed, names = [], set()
        for number, currency, entry in facts:
            text = _clean(cells.get(number) or "")
            key = (balance_chain.account_key(text), currency) if text else None
            if key and number in eligible:
                names.add(key[0])
            keyed.append((key, number, entry))
        count = proved(keyed)
        grouped[column] = {"groups": len(names), "eligible_rows": len(eligible), "proved_rows": count,
                           "rate": _rate(count, len(eligible))}
    return whole, grouped


def _plan(session, request, profile):
    from . import imports
    overrides = bool(request.get("_table_overrides"))
    with imports._source(session, snapshot=True) as source:
        parsed = imports._parse(source, mode=session["mode"] if overrides else None,
                                mapping=json.loads(session["mapping_json"]) if overrides else None,
                                suffix=session["suffix"], table_profile=profile,
                                **imports._reading_options(session, request),
                                intake_policy=request.get(imports._INTAKE_KEY),
                                transaction_status_policy=request.get(imports._TRANSACTION_STATUS_POLICY),
                                narrative_decisions=request.get(imports._NARRATIVE_DECISIONS) is True)
    return parsed


def _balance_facts(plan, member_path, first, last):
    by_record = {row["_source_row"]: row for row in plan["rows"]}
    facts = []
    for record in plan["records"]:
        if record["member_path"] != member_path or not first <= record["source_row"] <= last:
            continue
        result = by_record.get(record["record_no"]) if record["disposition"] == "accepted" else None
        if result is None:
            facts.append((record["source_row"], None, balance_chain.Entry(None, ())))
            continue
        sign = table_import._ledger_sign(result)
        stamp = result.get("trade_time_utc") or result["trade_time"]
        facts.append((record["source_row"], result["currency"], balance_chain.Entry(
            result.get("balance"), (sign * result["amount"],) if sign else (),
            balance_chain.clock(stamp, result.get("trade_time_utc") is not None))))
    return facts


def column_profile(case_id, import_id, *, revision, member_path, header_row, columns=None, compare_with=(),
                   balance_group_columns=(), enum_limit=32):
    """Statistics of every (or each chosen) physical column of one region of a ready preview.

    ``revision`` is the ready preview's revision (import_ready_evidence); it
    is checked before and after the read, and a changed preview is refused
    (409 ready_evidence_stale) rather than answered by half.
    """
    from . import imports
    if len(set(balance_group_columns)) > MAX_GROUP_COLUMNS:
        raise ServiceError(422, "too_many_group_columns", f"按列分组的余额核对一次最多 {MAX_GROUP_COLUMNS} 列")
    session = imports._session(case_id, import_id)
    manifest = import_ready_evidence.require_revision(session, revision)
    profile = imports._table_profile(session)
    request = json.loads(session["request_json"] or "{}")
    parsed = _plan(session, request, profile)
    try:
        plan = parsed[0].attrs.get("table_plan")
        if plan is None:
            raise ServiceError(422, "outside_layout_review", "本次预览没有可逐列核对的表区")
        document = next((item for item in plan["documents"] if item["member_path"] == member_path
                         and header_row in (item.get("header_rows") or ())), None)
        member = next((item for item in plan["members"] if item["member_path"] == member_path), None)
        if document is None or member is None:
            raise ServiceError(422, "outside_layout_review", "表区不属于本次预览")
        last = min((row - 1 for row in document["header_rows"] if row > header_row), default=document["source_rows"])
        decided = {}
        for entry in plan.get("mapping_evidence", ()):
            if entry.get("member_path") == member_path and entry.get("header_row") == header_row:
                decided.setdefault(entry.get("column_index"), entry.get("field"))
        facts = _balance_facts(plan, member_path, header_row + 1, last) if balance_group_columns else []
        if len(facts) > MAX_BALANCE_ROWS:
            facts = None
        readings = table_import.source_readings(plan)
    finally:
        imports._close_staging(parsed)
    headings, groups = {}, {column: {} for column in balance_group_columns}

    def body(source):
        for number, cells in import_originals.iter_region_rows(
                source, session["suffix"], member, document, profile, header_row, last):
            if number == header_row:
                headings.update({column: _clean(text) for column, (_kind, text) in cells.items()})
                continue
            for column, cells_of in groups.items():
                if column in cells:
                    cells_of[number] = cells[column][1]
            yield number, cells

    coverage = {"first_row": header_row + 1, "last_row": last, "scanned_rows": 0, "complete": False, "reason": None}
    try:
        with imports._source(session, snapshot=True) as source:
            stream = body(source)
            # The header row is read first: pulling the first data row fills
            # the headings the statistics are keyed by, without holding rows.
            head = next(stream, None)
            if head is None:
                result, seen = [], {"scanned_rows": 0}
            else:
                def chained():
                    yield head
                    yield from stream
                result, seen = profile_rows(headings, chained(), columns=columns, compare_with=compare_with,
                                            enum_limit=enum_limit)
    except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error, zipfile.BadZipFile,
            import_originals.ET.ParseError):
        return {"version": COLUMN_PROFILE_VERSION, "binding": _binding(session, manifest, profile, member_path,
                                                                      header_row, last, readings),
                "coverage": {**coverage, "reason": "source_unreadable"}, "balance": None, "columns": []}
    for item in result:
        item["decided"] = decided.get(item["column"])
    balance = None
    if balance_group_columns:
        if facts is None:
            balance = {"reason": "outside_limits"}
        else:
            whole, grouped = group_balance_rates(facts, groups)
            balance = {**whole, "basis": balance_chain.BASIS}
            for item in result:
                item["balance_grouped"] = grouped.get(item["column"])
    # The preview may not have changed meanwhile.
    import_ready_evidence.require_revision(imports._session(case_id, import_id), revision)
    return {"version": COLUMN_PROFILE_VERSION,
            "binding": _binding(session, manifest, profile, member_path, header_row, last, readings),
            "coverage": {**coverage, "scanned_rows": seen["scanned_rows"], "complete": True},
            "balance": balance, "columns": result}


def _binding(session, manifest, profile, member_path, header_row, last, readings):
    return {"source_sha256": session["sha256"], "member_path": member_path, "header_row": header_row,
            "region_last_row": last, "preview_revision": manifest["revision"], "profile": profile,
            "readings": readings}
