"""The rows a case holds but could not enter, as possible postings of one amount.

A ledger that chains by its balances shows that what is missing from it nets to nothing, not that nothing is
missing: a payment and its return, both unread, leave no trace. And a row that was not entered can be the very
counterpart sought. So such a row is set aside only by what its own original writes: every date outside the
window, or an amount that is legible and different. Whose account it belongs to excludes nothing, because the
account is often what could not be read.
"""
from bisect import bisect_right
from collections import OrderedDict, defaultdict
from contextlib import closing
import csv
from decimal import Decimal
import json
import re
import unicodedata
import zipfile

from ... import db, import_originals, mirror_pairs, table_import, table_time_formats
from .. import imports, trace_review
from ..cases import ServiceError

# Each member is read once while its unread rows stay the same. Beyond these the question stays unfinished.
MAX_MEMBERS = 512
MAX_BYTES = 1024 * 1024 * 1024
MAX_ROWS = 200_000
_TIMELESS = {"missing_time", "invalid_time", "conflicting_time", "formula_value", "invalid_cell_type",
             "column_count_mismatch", "unknown_table"}
_NUMERAL = re.compile(r"[+-]?[¥$]?[+-]?\(?(\d[\d,]*(?:\.\d*)?|\.\d+)\)?(?:元|圆|CNY|RMB)?", re.I)
_TOKEN = re.compile(r"\d[\d,]*(?:\.\d+)?")
_CAPITALS = re.compile("[零壹贰叁肆伍陆柒捌玖拾佰仟万亿元圆角分整正]{2,}")
_CASES, _MEMBERS = OrderedDict(), OrderedDict()


class Unread(Exception):
    """The rows could not all be read: nothing can be excluded."""


def _numeral(text):
    found = _NUMERAL.fullmatch("".join(unicodedata.normalize("NFKC", text or "").split()))
    return Decimal(found[1].replace(",", "")) if found and len(found[1]) <= 40 else None


def _digits(value):
    return "".join(map(str, value.normalize().as_tuple().digits))


def _amounts(cells, heading, profile, issues):
    """(every number the row writes, whether its own amount is legible, the dates of a row whose columns
    cannot be told)."""
    width = max(cells, default=0)
    texts = [cells.get(n, ("text", ""))[1] for n in range(1, width + 1)]
    texts = ["" if value is None else str(value) for value in texts]
    if any(kind in {"formula", "error"} for kind, _ in cells.values()):
        return frozenset(), False, ()
    written = [text for text in texts if text.strip()]
    if len(written) <= 1:
        # A note, or a line never split into cells: every number in its text.
        return frozenset(Decimal(token.replace(",", "")) for text in written
                         for token in _TOKEN.findall(unicodedata.normalize("NFKC", text))), True, ()
    numbers = {number for text in texts if (number := _numeral(text)) is not None}
    names = [heading.get(n, ("text", ""))[1] or "" for n in range(1, max(heading, default=0) + 1)]
    if "column_count_mismatch" in issues:
        # No column can be trusted, but a cell the row lacks writes nothing: what counts is every number
        # anywhere in its text. An unquoted 1,043.00 lies in two cells.
        numbers |= {Decimal(token.replace(",", "")) for text in written
                    for token in _TOKEN.findall(unicodedata.normalize("NFKC", text))}
        for size in (2, 3):
            numbers |= {number for n in range(width - size + 1)
                        if (number := _numeral("".join(texts[n:n + size]))) is not None}
        dates = tuple(stamp.date() for text in texts if _numeral(text) is None and (stamp := table_import._time(text)))
        return frozenset(numbers), bool(numbers), dates
    mapped = [item for role in ("amount", "income_amt", "expense_amt")
              for item in table_import._candidates(names, profile).get(role, ())]
    if not mapped:
        capitals = any(_CAPITALS.fullmatch("".join(text.split())) for text in written)
        return frozenset(numbers), bool(numbers) and not capitals, ()
    own = [(texts[item["index"]], item) for item in mapped if item["index"] < width and texts[item["index"]].strip()]
    for text, item in own:
        if item.get("factor"):
            value, error = table_import._money(text, item)
            if not error and value is not None:
                numbers.add(value.copy_abs())
    # 0.00 is an amount. A money cell that writes something else may be the one that matters.
    return frozenset(numbers), bool(own) and all(_numeral(text) is not None for text, _ in own), ()


def _written(record):
    """The (column, text) cells the import read the row's dates from, or None when it could not."""
    issues = {record["reason_code"], *filter(None, (record["issues"] or "").split(","))}
    if issues & _TIMELESS or record["limited"] or not table_time_formats.validate_source_time_evidence(record["times"]):
        return None
    return tuple((item["column_index"], item["raw"]) for item in json.loads(record["times"])["values"]) or None


def _days(cells, written):
    """The dates of those cells, only while the original still writes them there."""
    stamps = [table_import._time(raw) if str(cells.get(column, ("text", ""))[1] or "").strip() == raw.strip() else None
              for column, raw in written or ()]
    return tuple(stamp.date() for stamp in stamps) if stamps and all(stamps) else ()


def _members(case_id):
    """{(source, member): ((row, issues, date cells), ...)} of every active unread row."""
    key = case_id, mirror_pairs._model_revision(case_id)
    if key not in _CASES:
        members = defaultdict(list)
        with db.raw_rows("""select r.source_id,r.member_path,r.source_row,r.reason_code,
                json_extract_string(r.details_json,'$.validation_issues') issues,
                json_extract_string(r.details_json,'$.source_time_evidence') times,
                json_extract_string(r.details_json,'$.source_time_evidence_limited') limited
            from import_records r left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
            where r.case_id=? and r.disposition in ('unresolved','review') and o.active is distinct from false
            order by r.source_id,r.member_path,r.source_row""", [case_id]) as records:
            for record in records:
                issues = frozenset({record["reason_code"], *filter(None, (record["issues"] or "").split(","))})
                members[record["source_id"], record["member_path"]].append(
                    (int(record["source_row"]), issues, _written(record)))
        _CASES[key] = {member: tuple(rows) for member, rows in members.items()}
    _CASES.move_to_end(key)
    while len(_CASES) > 2:
        _CASES.popitem(last=False)
    return _CASES[key]


def _member(case_id, source_id, member_path, rows):
    """[(numbers, legible, dates)] of the rows, from the original."""
    key = case_id, source_id, member_path, hash(rows)
    if key in _MEMBERS:
        _MEMBERS.move_to_end(key)
        return _MEMBERS[key]
    found = db.q_raw("""select m.member_path,m.encoding,m.role,m.sha256 member_sha256,m.size_bytes,s.parser_version,t.suffix
        from import_members m join import_sources s on s.case_id=m.case_id and s.source_id=m.source_id
        left join import_sessions t on t.case_id=m.case_id and t.import_id=m.source_id and t.stage='done'
        where m.case_id=? and m.source_id=? and m.member_path=?""", [case_id, source_id, member_path])
    if len(found) != 1 or not found[0]["suffix"]:
        raise Unread
    [member] = found
    document, _ = trace_review._original_layout(case_id, {**member, "source_id": source_id})
    headers = sorted({n for n in (document.get("header_row"), *document.get("header_rows", ()))
                      if type(n) is int and n > 0})
    wanted, heads, result = {row: (issues, written) for row, issues, written in rows}, {}, []
    if len(wanted) != len(rows) or not wanted.keys().isdisjoint(headers):
        raise Unread
    try:
        stream, _ = imports.get_source_file(case_id, source_id)
        with stream, closing(import_originals.iter_region_rows(
                stream, member["suffix"], member, document, member["parser_version"], 1, max(wanted))) as physical:
            for number, cells in physical:
                if number in headers:
                    heads[number] = cells
                if number in wanted:
                    place, (issues, written) = bisect_right(headers, number), wanted[number]
                    heading = heads.get(headers[place - 1], {}) if place else {}
                    numbers, legible, dates = _amounts(cells, heading, member["parser_version"], issues)
                    result.append((numbers, legible, _days(cells, written) or dates))
    except ServiceError as error:
        if error.status in (404, 409):
            raise Unread from None
        raise
    except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error,
            zipfile.BadZipFile, import_originals.ET.ParseError):
        raise Unread from None
    if len(result) != len(rows):
        raise Unread
    _MEMBERS[key] = result
    while len(_MEMBERS) > 2 * MAX_MEMBERS:
        _MEMBERS.popitem(last=False)
    return result


def open_rows(case_id, amount, low, high):
    """How many unread rows could be a posting of `amount` dated in [low, high]. Raises Unread.

    A first call for a case reads the originals: make it outside db._lock."""
    members = _members(case_id)
    if not members:
        return 0
    [size] = db.q_raw("""select coalesce(sum(m.size_bytes),0) n from import_members m
        join (select unnest(?::varchar[]) s,unnest(?::varchar[]) p) w on m.source_id=w.s and m.member_path=w.p
        where m.case_id=?""", [[source for source, _ in members], [path for _, path in members], case_id])
    if len(members) > MAX_MEMBERS or size["n"] > MAX_BYTES or sum(map(len, members.values())) > MAX_ROWS:
        raise Unread
    count = 0
    for member, rows in members.items():
        for (_, issues, _), (numbers, legible, dates) in zip(rows, _member(case_id, *member, rows)):
            if dates and not any(low <= day <= high for day in dates):
                continue
            same = (_digits(amount) in map(_digits, numbers) if "unknown_unit" in issues else amount in numbers)
            count += not legible or same
    return count
