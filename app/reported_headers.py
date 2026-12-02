"""Identify a physical source header without adopting a financial layout."""
from collections import defaultdict
import csv
from datetime import datetime
from hashlib import sha256
import io
from itertools import islice
import json
import re

from . import feedback_import, table_financial, table_import as parser
from .table_mapping import ACCOUNT_CARD_FIELDS, reported_instrument_field

# Only brief, literal source roles may describe the raw columns. Other aliases
# can carry stronger claims than a column heading (for example, opening bank).
_REPORTABLE = ACCOUNT_CARD_FIELDS | {
    "self_name", "counter_name", "payer_name", "payee_name", "amount", "currency", "direction", "summary",
}
_SELF_LABELS = {"本人账号": "self_account", "本人帐号": "self_account", "本人姓名": "self_name"}


def _source_roles(header, names, *, typed_instruments):
    candidates = parser._candidates(header, parser.VOUCHER_REFERENCE_PROFILE)
    reportable = _REPORTABLE - ACCOUNT_CARD_FIELDS if typed_instruments else _REPORTABLE
    roles = {field: {item["index"] for item in columns} for field, columns in candidates.items() if field in reportable}
    by_column = defaultdict(list)
    for i, name in enumerate(names):
        if field := _SELF_LABELS.get(name):
            if typed_instruments and field in ACCOUNT_CARD_FIELDS:
                by_column[i].append(field)
            else:
                roles.setdefault(field, set()).add(i)
        elif typed_instruments and (field := reported_instrument_field(name)):
            # The financial parser may use an account slot to hold a card or
            # mixed identifier. It does not confer that role on the original.
            by_column[i].append(field)
        if name in parser._DEPOSIT_AMOUNT_HEADINGS:
            roles.setdefault("amount", set()).add(i)
    for field, columns in roles.items():
        if len(columns) == 1:
            [index] = columns
            by_column[index].append(field)
    physical = {index: fields[0] for index, fields in by_column.items() if len(fields) == 1}
    clocks = {item["index"] for role in ("trade_time", "time_part") for item in candidates.get(role, ())
              if item.get("time_role") == "transaction"}
    return physical, clocks


def _witnesses(row, clocks, working, identifiers):
    valid = {i: "trade_time" for i in clocks if parser._time(row[i]) and not parser._date_only(row[i])}
    valid.update((i, "time_part") for i in clocks if table_financial.clock(row[i].strip()) is not None
                 and parser._time(row[i]) is None)
    if working is not None:
        day, clock = working
        if parser._date_only(row[day]) and parser._time(row[day]) is not None and table_financial.clock(row[clock].strip()) is not None:
            valid[clock] = "work_clock"
    numeric_ids = {i for i in identifiers if (value := row[i].strip()).isascii() and value.isdecimal()
                   and len(value) >= 6 and parser._endpoint_state(value) == "原报实值"}
    return set(valid.items()), numeric_ids


def _first_physical_header(rows):
    # Only single-cell titles or blank rows can precede the table without
    # hiding a competing physical data record.
    start = next((i for i, row in enumerate(rows) if sum(bool(cell.strip()) for cell in row) > 1), None)
    if start is None or any(any(parser._time(cell) or cell.strip().isdecimal() for cell in row)
                            for row in rows[:start]):
        return None
    return start if not any(parser._time(cell) or cell.strip().isdecimal() for cell in rows[start]) else None


def _scope(rows, *, typed_instruments):
    start = _first_physical_header(rows)
    if start is None:
        return None
    head = rows[start]
    names = [parser._norm(cell) for cell in head]
    physical, clocks = _source_roles(head, names, typed_instruments=typed_instruments)
    amounts = [i for i, role in physical.items() if role == "amount"]
    instruments = ACCOUNT_CARD_FIELDS | {"card", "account", "reported_account_or_card"}
    identifiers = {i for i, role in physical.items() if role in instruments}
    fields = set(physical.values())
    working = ((names.index("工作日期"), names.index("工作时间"))
               if names.count("工作日期") == names.count("工作时间") == 1 else None)
    if (len(amounts) != 1 or not identifiers or not (clocks or working)
            or not ({"direction", "currency", "counter_account", "counter_card", "reported_account_or_card"} & fields
                    or {"payer_account", "payee_account"} <= fields)):
        return None
    [amount] = amounts
    last = start
    prior_clocks, prior_ids = None, None
    for i in range(start + 1, len(rows)):
        row = rows[i]
        if len(row) != len(head) or parser._money(row[amount], {"factor": 1})[0] is None:
            break
        next_clocks, next_ids = _witnesses(row, clocks, working, identifiers)
        if prior_clocks is not None:
            next_clocks &= prior_clocks
            next_ids &= prior_ids
        if not next_clocks or not next_ids:
            break
        prior_clocks, prior_ids = next_clocks, next_ids
        last = i
    if last - start < 2:
        return None
    # Clock shape corroborates the table but a work/receipt clock and its date
    # remain raw source cells. Do not turn a conflicting note into a clock.
    clock_fields = [(i, role) for i, role in prior_clocks if role != "work_clock"]
    if len(clock_fields) == 1:
        [(index, field)] = clock_fields
        records = rows[start + 1:last + 1]
        dated = field == "trade_time" or any(i != index and all(
            parser._date_only(row[i]) and parser._time(row[i]) is not None for row in records) for i in clocks)
        clock = {"trade_time": [item for item in parser._candidates(head, parser.VOUCHER_REFERENCE_PROFILE).get("trade_time", ())
                                if item["index"] == index]}
        if dated and not any(parser._row_time_declaration(row, clock).get("time_role_declaration") for row in records):
            physical[index] = field
    return start + 1, last + 1, physical


_SOURCE_DAY_HEADS = {"工作日期", "转出日期", "交易时间戳"}
_DOTTED_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{2}\.[0-9]{2}\.[0-9]{2}\.[0-9]{6}")
_DAY_RANGE = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})\s*[~～]\s*([0-9]{4}-[0-9]{2}-[0-9]{2})")


def _date_cell_witness(value, heading):
    if parser._time(value) is not None:
        return True
    value = value.strip()
    if heading == "交易时间戳" and _DOTTED_STAMP.fullmatch(value):
        try:
            datetime.strptime(value, "%Y-%m-%d-%H.%M.%S.%f")
        except ValueError:
            return False
        return True
    return False


_PAIRED_MARKER_FIELDS = {"借贷标志": "原报借贷标志", "收付标志": "原报收付标志"}
PAIRED_MARKER_ROLES = frozenset(_PAIRED_MARKER_FIELDS.values())


def _marker_scope(rows, *, paired=False):
    """Use independent row anchors to bind the source caption, not its meaning."""
    from . import retained_directions

    start = _first_physical_header(rows)
    if start is None:
        return None
    head = rows[start]
    names = [parser._norm(x) for x in head]
    definitions = parser._candidates(head, parser.VOUCHER_REFERENCE_PROFILE)
    if paired:
        markers = {i: _PAIRED_MARKER_FIELDS[name.removeprefix("原报")] for i, name in enumerate(names)
                   if name.removeprefix("原报") in _PAIRED_MARKER_FIELDS}
        candidates = retained_directions._typed_roles(definitions, "direction")
        if (len(markers) != 2 or set(markers.values()) != PAIRED_MARKER_ROLES or candidates != set(markers)
                or any(retained_directions._legend(value) or parser.table_direction_recheck.is_heading(value)
                       for value in head)):
            return None
    else:
        direction = retained_directions.DirectionRegion(head, definitions).column
        if direction is None or not (retained_directions._marker_name(head[direction])
                                      or retained_directions._legend(head[direction])):
            return None
        markers = {direction: "direction"}
    fields, times = _source_roles(head, names, typed_instruments=True)
    instruments = ACCOUNT_CARD_FIELDS | {"card", "account", "reported_account_or_card"}
    identifiers = {i for i, role in fields.items() if role in instruments}
    identifiers.update(item["index"] for role in ("payer_account", "payee_account")
                       for item in definitions.get(role, ()))
    times.update(i for i, label in enumerate(names) if label in _SOURCE_DAY_HEADS)
    values = {i for i, role in fields.items() if role == "amount"}
    values.update(item["index"] for item in definitions.get("balance", ()))
    if not (identifiers and times and values) or markers.keys() & (identifiers | times | values):
        return None
    last = start
    marked = 0
    numeric_witness = False
    for index, row in enumerate(rows[start + 1:], start + 1):
        if len(row) != len(head) or not _witnesses(row, (), None, identifiers)[1]:
            break
        marker = any(row[i].strip() for i in markers)
        if any(_date_cell_witness(row[i], names[i]) for i in times):
            # Quantity shape corroborates the table once. A bad or missing
            # quantity on an independently anchored row cannot move its marker.
            numeric_witness |= any(parser._money(row[i], {"factor": 1})[0] is not None for i in values)
            marked += bool(marker)
        elif marked or marker or any(row[i].strip() for i in values) or not any(
                (span := _DAY_RANGE.fullmatch(row[i].strip()))
                and (first := parser._time(span[1])) is not None
                and (end := parser._time(span[2])) is not None and first <= end for i in times):
            break
        # A date-range row without a stated marker or amounts can precede
        # the reported rows. Keep those original cells without an adopted value.
        last = index
    return (start + 1, last + 1, markers) if marked >= 2 and numeric_witness else None


_PURPOSE_CUE = re.compile(r"用途|表示|记录|记载|代表|反映|只能|仅|只|作为|用作|用于|填列|不作|不属于|适用|为准|[:=：]")
_FIELD_ADDRESS = re.compile(r"(?:第([1-9][0-9]{0,3})列|[Cc]([1-9][0-9]{0,3}))")
_LOCAL_TABLE = re.compile(r"^本表(?:区)?的?\s*")
_SCOPE_REFERENCE = re.compile(r"(?:上述|前述|该)(?:说明|声明|定义|用途).{0,32}(?:本表|本页|当前)")
_OUTSIDE_TABLE = re.compile(r"^(?:仅|只)适用于?另表[^。；;，,：:]{0,24}[：:]\s*")
_FIELD_USE = re.compile(r"(.{1,64}?)(?:栏|字段|列)\s*((?:仅|只).+)")
_ONLY_USE = re.compile(r"(?:仅|只)(?:记录|记载|表示|反映|用于|用作)([^，,；;。]{1,48})"
                       r"(?:[，,]\s*不(?:表示|记录|记载|反映|代表)([^，,；;。]{1,48}))?")


def marker_preamble_holds(sheet, marker, *, notes=None, paired=False):
    """Keep a pre-header use claim unless its scope is independently disjoint."""
    from . import retained_directions as directions, table_source_roles

    first = sheet["proved_header"][0]
    headings = [parser._norm(text) for text in sheet["rows"][first - 1]]
    if notes is None:
        notes = [(row, col, value) for row, cells in enumerate(sheet["rows"][:first - 1], 1)
                 for col, value in enumerate(cells, 1)]
    hits = []
    for row, col, value in notes:
        for _, _, text in directions._clauses(value):
            text = parser._enum(text)
            addresses = {int(m[1] or m[2]) for m in _FIELD_ADDRESS.finditer(text)}
            if not _PURPOSE_CUE.search(text) or not (
                    directions._SCOPE_WORDS.search(text) or headings[marker] in parser._norm(text)
                    or marker + 1 in addresses or _SCOPE_REFERENCE.search(text)
                    or "用途" in text and table_source_roles.inline_field_caption(text)):
                continue
            if directions._EXAMPLE.fullmatch(text) or directions._OTHER_QUOTATION.fullmatch(text):
                continue
            outside = _OUTSIDE_TABLE.match(text)
            statement = text[outside.end():] if outside else text
            binding = _FIELD_USE.fullmatch(_LOCAL_TABLE.sub("", statement, count=1))
            if binding and (purpose := _ONLY_USE.fullmatch(binding[2])):
                label = binding[1].strip()
                if label and label[-1] == directions._OPEN.get(label[0]):
                    label = label[1:-1]
                address = _FIELD_ADDRESS.fullmatch(label)
                positions = ({int(address[1] or address[2]) - 1} if address
                             else {i for i, heading in enumerate(headings)
                                   if heading == parser._norm(label)})
                use = parser._norm(purpose[1])
                denied = parser._norm(purpose[2]) if purpose[2] else ""
                aliases = {"借贷方向": "借贷标志", "收付方向": "收付标志"} if paired else {"借贷方向": "借贷标志"}
                actual_direction = directions._marker_name(use) or use in aliases
                closed_use = (use in headings or use in parser._ALIASES["status"] or actual_direction)
                closed_denial = not denied or directions._marker_name(denied) or denied in aliases
                if closed_use and closed_denial:
                    if outside and not _LOCAL_TABLE.match(statement) and not re.search(r"本表|当前表", binding[2]):
                        continue
                    if len(positions) == 1 and positions <= set(range(len(headings))):
                        [subject] = positions
                        same_marker_family = (paired and aliases.get(use, use) in _PAIRED_MARKER_FIELDS
                                              and aliases.get(use, use) == headings[subject].removeprefix("原报"))
                        if ((subject != marker and (not actual_direction or same_marker_family))
                                or (subject == marker and actual_direction and not denied
                                    and (not paired or same_marker_family))):
                            continue
            # A closed book-view claim concerns a separate axis of proof.
            view = directions._scope_statement(text)
            if view and (view in directions._OWN_TERMS | directions._PEER_TERMS or directions._book_value(view)):
                continue
            hits.append((row, col))
            break
    return hits


def paired_marker_holds(sheet, fields):
    """Use only the current physical section and independently addressed notes."""
    from . import retained_directions as directions, source_column_use

    first, last, _ = sheet["proved_header"]
    rows = sheet["rows"]
    headings = rows[first - 1]
    notes_columns = {i for i, label in enumerate(headings) if (
        parser._norm(label) in directions._NOTE_HEADINGS or directions._scope_heading(label))}
    names = {parser._norm(headings[i]) for i in fields}
    common = []
    local = defaultdict(list)
    for row, cells in enumerate(rows, 1):
        if row == first:
            continue
        in_data = first < row <= last
        if row > last and (
                source_column_use._other_table_heading(cells)
                or row < len(rows) and source_column_use._confirmed_next_layout(cells, rows[row])):
            break
        for i, raw in enumerate(cells):
            if in_data and i not in notes_columns and not (
                    _PURPOSE_CUE.search(raw) and (any(name in parser._norm(raw) for name in names)
                                                 or _FIELD_ADDRESS.search(raw) or _SCOPE_REFERENCE.search(raw))):
                continue
            for _, _, text in directions._clauses(raw):
                local_row, tail = None, ""
                addr = directions._ROW_ADDRESS.match(text)
                if addr:
                    local_row = directions._address(addr, row)
                    tail = text[addr.end():].removeprefix("的").lstrip()
                elif in_data and (prefix := re.match(r"^(?:本行|本笔)(?:的)?\s*", text)):
                    local_row, tail = row, text[prefix.end():]
                if (local_row is not None and first < local_row <= last
                        and not directions._SECTION.search(tail) and not directions._ROW_ADDRESS.search(tail)
                        and (claim := _FIELD_USE.fullmatch(tail)) and _ONLY_USE.fullmatch(claim[2])):
                    local[local_row].append((row, i + 1, tail))
                else:
                    common.append((row, i + 1, text))
    table_holds = {i: refs for i in fields if (refs := marker_preamble_holds(sheet, i, notes=common, paired=True))}
    return {n: {i: refs for i in fields if (refs := table_holds.get(i)
              or marker_preamble_holds(sheet, i, notes=local[n], paired=True))}
            for n in range(first + 1, last + 1)}


def paired_marker_evidence(encoded):
    """Read two source-only claims frozen to their original physical columns."""
    try:
        fields = json.loads(encoded)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(fields, list) or len(fields) > 2:
        return None
    result = {}
    roles = set()
    for entry in fields:
        if not isinstance(entry, dict) or set(entry) != {"role", "column", "column_index", "raw"}:
            return None
        role, label, index, raw = (entry[key] for key in ("role", "column", "column_index", "raw"))
        if (not isinstance(role, str) or role not in PAIRED_MARKER_ROLES or role in roles
                or not isinstance(label, str) or _PAIRED_MARKER_FIELDS.get(parser._norm(label).removeprefix("原报")) != role
                or type(index) is not int or not 1 <= index <= parser.MAX_COLUMNS or index in result
                or not isinstance(raw, str) or not raw.strip() or len(raw.encode("utf-8")) > 512):
            return None
        roles.add(role)
        result[index] = entry
    return result


def read(raw, *, typed_instruments, marker_only=False, paired=False):
    """Corroborate a single bounded delimited region against its original rows."""
    if len(raw) > parser.MAX_CSV_TAIL_SOURCE_BYTES:
        return None
    text, encoding = parser._csv_text(raw)
    selected = None
    for delimiter in (",", "\t", ";", "|"):
        if delimiter not in text:
            continue
        try:
            feedback_import._validate_csv_quotes(text, delimiter)
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
            rows = parser._collect_rows(islice(reader, parser.MAX_CSV_TAIL_SOURCE_ROWS + 1))
        except (csv.Error, feedback_import.FeedbackImportError):
            continue
        if len(rows) > parser.MAX_CSV_TAIL_SOURCE_ROWS:
            continue
        scope = _marker_scope(rows, paired=paired) if marker_only else _scope(rows, typed_instruments=typed_instruments)
        if scope is None:
            continue
        if selected is not None:
            return None
        selected = {"path": "table.csv", "rows": rows, "encoding": encoding, "delimiter": delimiter,
                    "sha256": sha256(raw).hexdigest(), "size": len(raw), "proved_header": scope}
    return selected
