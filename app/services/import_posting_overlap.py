"""Separate a comparable registered posting from evidence of its original row."""
from bisect import bisect_right
from collections import Counter, defaultdict
from decimal import Decimal
from contextlib import nullcontext
from functools import lru_cache
import hashlib
import json
import re
import unicodedata
from pathlib import PurePosixPath
from zipfile import BadZipFile

from app import bank_posting_pairs, db, evidence_resolution, import_originals, importer, table_archive, table_import as table
from app.source_ledger import FIELD as SOURCE_LEDGER_FIELD
from app.table_cancellation_links import ordinary_csv_member
from .cases import ServiceError


HOLD = "_description_overlap_holds"
BASIS = "同案可比原行的来源范围仍待核"
SUPPORT_NOTE = ("同案已有同一账面观察。本行原格与已登记来源逐栏一致，原号在本表区唯一且未被其他原格引用，"
                "作为该观察的另一独立来源，不新增资金。")
_TABLE_SUFFIXES = {".csv", ".tsv", ".txt", ".xls", ".xlsx"}
_ZIP = ".zip"
SUFFIXES = _TABLE_SUFFIXES | {_ZIP}
_TEXT = {"summary", "channel"}
# A registered row whose numbers are unknown (its original cleaned before its
# number cells were recorded) decides no join: the record is held, not new.
NUMBERS_UNKNOWN = object()
# Holds that name their own reason instead of conflicting_field (``HOLD_REASONS``
# on the plan: row -> code). Neither adds money nor joins a flow.
NUMBER_UNKNOWN_REASON = "overlap_number_unknown"
UNREADABLE_REASON = "registered_original_unreadable"
HOLD_REASONS = "_overlap_hold_reasons"
HOLD_TEXTS = {
    NUMBER_UNKNOWN_REASON: "已登记的同一行缺少编号证据，无法判断是否同一笔。本行待核，不新增资金。",
    UNREADABLE_REASON: "已登记原件按其读法回读失败，无法与本行比对。本行待核，不新增资金。",
}


def _key(row):
    utc = row.get("trade_time_utc")
    return (utc is not None, importer._tkey(utc or row["trade_time"]), Decimal(row["amount"]),
            row["currency"], row.get("payer_account") or "", row.get("payee_account") or "")


def _joined_back(values, head, sheet, number, merged_column):
    """The cells of a misaligned middle line joined back as its import joined them, else None (F23, F74).

    ``merged_column`` is the column (1-based) the import recorded in the
    row's ``table_structure_basis.misaligned_row``; without it the line was
    not joined back and is not guessed.
    """
    if (merged_column is None or number not in (sheet.get("misaligned_rows") or {})
            or len(values) <= len(head) or not 1 <= merged_column <= len(head)):
        return None
    column, extra = merged_column - 1, len(values) - len(head)
    return [*values[:column], sheet.get("delimiter", ",").join(values[column:column + extra + 1]),
            *values[column + extra + 1:]]


def _text_only_difference(row, prior):
    """Whether two rows differ, but only in their summary or channel text."""
    texts = {"summary": "", "channel": ""}
    return (importer._row_key(row, default_currency="CNY") != importer._row_key(prior, default_currency="CNY")
            and importer._row_key({**row, **texts}, default_currency="CNY")
            == importer._row_key({**prior, **texts}, default_currency="CNY"))


def merged_columns(records):
    """{(member path, source row): the column its import joined a misaligned line back into}."""
    found = {}
    for path, row, details in records:
        try:
            notes = json.loads((details or {}).get(table.table_structure_reading.DETAIL_FIELD) or "{}")
        except (TypeError, ValueError):
            continue
        column = (notes.get("misaligned_row") or {}).get("merged_column") if isinstance(notes, dict) else None
        if isinstance(column, int):
            found[path, int(row)] = column
    return found


class _Lazy:
    """A (path, row) -> column map read on its first lookup: most originals have no misaligned line."""

    def __init__(self, read):
        self._read, self._found = read, None

    def get(self, key, default=None):
        if self._found is None:
            self._found = self._read()
        return self._found.get(key, default)


def plan_merged_columns(plan):
    """The joined-back columns of an upload's own misaligned lines (from its plan's records)."""
    return _Lazy(lambda: merged_columns(
        (record["member_path"], record["source_row"], record["details"]) for record in plan["records"]
        if "misaligned_row" in ((record["details"] or {}).get(table.table_structure_reading.DETAIL_FIELD) or "")))


def source_merged_columns(case, source):
    """The joined-back columns a registered source's journal recorded."""
    def read():
        rows = db.q_raw("select member_path,source_row,details_json from import_records where case_id=? and source_id=? "
                        "and details_json like '%misaligned_row%'", [case, source])
        return merged_columns((row["member_path"], row["source_row"], json.loads(row["details_json"] or "{}"))
                              for row in rows)
    return _Lazy(read)


def _decode_table(raw, suffix, profile, readings):
    """The sheets of one original, decoded by the readings its import recorded (``readings``: name -> version)."""
    decode, decoded_as = table.table_structure_reading.decoded_by(readings)
    # A table selected into a dedicated family is decoded as its import decoded it (F74).
    profile = decoded_as or profile
    if decode and profile not in (*table.READING_PROFILES, *table.ARCHIVE_STRUCTURE_PROFILES,
                                  *table.CSV_DIRECT_ORIGINAL_PROFILES):
        # Recorded before table_decoding existed: such a table was decoded
        # under the ordinary profile it was uploaded with.
        profile = table.VOUCHER_REFERENCE_PROFILE
    with table.table_structure_reading.reading(decode):
        if suffix in {".csv", ".tsv", ".txt"}:
            if profile in table.CSV_DIRECT_ORIGINAL_PROFILES:
                sheet = table._physical_csv_sheet(raw, declared_codes=True)
                return [sheet] if sheet else []
            return table._csv(raw, suffix, profile)
        return table._excel(raw, suffix, mark_errors=True)


def _registered_sheets(stream, suffix, profile, wanted, decoded=None, *, readings, unreadable):
    """Decoded sheets of the wanted members; ``decoded`` keeps them for another read of one binding.

    Each original is decoded by the readings its import recorded, and a
    container member by the reader its name and leading bytes choose, as the
    import chose it (table_archive.member_reading). A
    wanted member (it holds accepted rows) that no longer decodes is named in
    ``unreadable`` (its member paths) so its rows are held under their own
    reason, never read as an unreadable member and folded or booked anew.
    """
    recorded = tuple(sorted((readings or {}).items()))

    def sheets_of(leaf, read, kind):
        if decoded is None:
            return _decode_table(read(), kind, profile, readings)
        if (leaf, kind, profile, recorded) not in decoded:
            decoded[leaf, kind, profile, recorded] = _decode_table(read(), kind, profile, readings)
        return decoded[leaf, kind, profile, recorded]

    if suffix != _ZIP:
        try:
            sheets = sheets_of(None, stream.read, suffix)
        except (table.TableImportError, ValueError, BadZipFile):
            unreadable.update(wanted)
            return
        for sheet in sheets:
            yield sheet["path"], sheet
        return

    # Only the already registered leaves of competing rows are touched.
    # An inner worksheet has its own member path and logical digest.
    leaves = {table.archive_workbook_path(path) or path for path in wanted}
    for leaf in sorted(leaves):
        if table_archive.member_reading(leaf) not in _TABLE_SUFFIXES | set(table_archive.table_xls.READING_NAMES):
            continue
        try:
            stream.seek(0)
            with import_originals._member(stream, leaf) as payload:
                raw = payload.read()
            # The reader the import chose for this member: by its leading bytes for a workbook name.
            kind = table_archive.member_reading(leaf, raw[:4096])
            if kind not in _TABLE_SUFFIXES:
                continue
            sheets = sheets_of(leaf, lambda: raw, kind)
        except (table.TableImportError, ValueError, OSError, BadZipFile):
            unreadable.update(path for path in wanted if (table.archive_workbook_path(path) or path) == leaf)
            continue
        for sheet in sheets:
            path = leaf if sheet["path"] == "table.csv" else f"{leaf}/{sheet['path']}"
            if path in wanted:
                yield path, sheet


def _own_card_columns(columns, headings):
    """A separately reported own card cannot be the selected own account."""
    indices = []
    for role in ("self_card","self_account","direction","currency"):
        items = columns.get(role, ())
        if len(items)!=1:
            return None
        i = items[0]["index"]
        if any(k!=role and any(item["index"]==i for item in vals) for k,vals in columns.items()):
            return None
        indices.append(i)
    card, account, _, _ = indices
    account_name = table._norm(headings[account])
    if not (table.identity_field(account_name)=="self_account"
            or account_name in {"交易账号","交易帐号","客户账号","客户帐号"}):
        return None
    if table._norm(headings[card]) not in table._ALIASES["self_card"]:
        return None
    return tuple(indices)


def _reported_number(value):
    return isinstance(value,str) and value.strip().isascii() and value.strip().isdigit() and bool(value.strip().strip("0"))


@lru_cache(maxsize=65536)
def _usable_text(value):
    token = bank_posting_pairs._identifier(value)
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9./_-]{0,127}", token)
                and any(ch in "123456789" for ch in token))


def _usable_reference(value):
    return isinstance(value, str) and _usable_text(value)


def _book_scope(values, columns):
    account = values[columns[1]]
    raw_coin = table._text(values[columns[3]])
    currency = table._CURRENCY.get(raw_coin, raw_coin.upper())
    if _reported_number(account) and currency in table._ISO_CURRENCIES:
        return account.strip(), currency
    return None


_VOUCHER_HEADINGS = frozenset(("凭证号", "凭证编号"))
_A1 = re.compile(r"(?<![A-Za-z])([A-Za-z]{1,3})\s*(\d{1,7})(?!\d)")
_RC = re.compile(r"R\s*(\d{1,7})\s*C\s*(\d{1,5})", re.IGNORECASE)
_CJK = re.compile(r"[㐀-鿿]")


def _cell_text(value):
    raw = table._literal_tier_cell(value)
    return raw if isinstance(raw, str) else "" if raw is None else str(raw)


_NOTE = re.compile(r"[\u3400-\u9fff\s:：,，;；()（）]")
_A1_RANGE = re.compile(r"(?<![A-Za-z])[A-Za-z]{1,3}\s*(\d{1,7})\s*[:：~～至到-]\s*[A-Za-z]{1,3}\s*(\d{1,7})(?!\d)")
_ORDINAL_ROW = re.compile(r"第\s*(\d{1,7})\s*行")
# "本行" also means "this bank", so it needs an explicit prior-posting use.
_SELF_BANK_OR_ROW = re.compile(r"本行")
_SELF_ROW = re.compile(r"本笔|此行|该行")
_PRIOR_USE = re.compile(r"前笔|上笔|上一笔|前一笔|另笔|他笔|不是本笔|非本笔")
_QUERY_USE = re.compile(r"查询|前笔|上笔|上一笔|前一笔|另笔|他笔|不是本笔|非本笔")


class _RegionCitations:
    """One linear pass over a table region, indexed for identifier citations.

    Whole cells are counted exactly. Every transaction or voucher literal of
    the region is searched as a substring of each written note (a cell with
    CJK text, spaces or punctuation) by set lookups grouped by literal length.
    Notes also address physical rows by A1/RC coordinates, A1 ranges,
    "第N行", or "本行/本笔" together with a prior-query use.
    """

    def __init__(self, rows, first, stop, identifier_columns):
        self.cells, self.cited, self.addressed = Counter(), set(), set()
        # Physical rows holding each identifier literal, per identifier column.
        self.positions = {}
        notes = []
        tokens = set()
        for pos in range(first, stop + 1):
            cells = rows[pos - 1]
            for column, value in enumerate(cells):
                text = _cell_text(value)
                if not text:
                    continue
                self.cells[text.strip()] += 1
                if column in identifier_columns:
                    self.positions.setdefault((column, text.strip()), []).append(pos)
                    if len(text.strip()) >= 4:
                        tokens.add(text.strip())
                if _NOTE.search(text):
                    notes.append((pos, text))
        lengths = {}
        for token in tokens:
            lengths.setdefault(len(token), set()).add(token)
        for pos, text in notes:
            # One set lookup per position and distinct identifier length.
            for size, group in lengths.items():
                for i in range(len(text) - size + 1):
                    if text[i:i + size] in group:
                        self.cited.add(text[i:i + size])
            if not _CJK.search(text):
                continue
            self.addressed.update(int(row) for _, row in _A1.findall(text))
            self.addressed.update(int(row) for row, _ in _RC.findall(text))
            self.addressed.update(int(row) for row in _ORDINAL_ROW.findall(text))
            for low, high in _A1_RANGE.findall(text):
                low, high = sorted((int(low), int(high)))
                # Only rows of this region can be addressed; clip, never drop.
                self.addressed.update(range(max(low, first), min(high, stop) + 1))
            if (_SELF_ROW.search(text) and _QUERY_USE.search(text)
                    or _SELF_BANK_OR_ROW.search(text) and _PRIOR_USE.search(text)):
                self.addressed.add(pos)

    def status(self, number, values, reference_column, identifiers):
        """How far this row's own identifiers prove only this row.

        ``exclusive``: cited nowhere else. ``column_repeat``: the only other
        occurrences are whole cells of the same identifier column on other
        rows (a group decided later as a whole). Anything else holds the row:
        a short reference, a note mentioning an identifier or addressing this
        physical row, or a repeat in any other column.
        """
        reference, *others = [(column, value.strip() if isinstance(value, str) else "")
                              for column, value in identifiers]
        # A short literal cannot be traced as an identifier in free text.
        if len(reference[1]) < 4:
            return "short_reference"
        if number in self.addressed:
            return "row_addressed"
        own = Counter(_cell_text(value).strip() for value in values)
        repeated = False
        for kind, (column, token) in (("reference", reference),
                                      *(("voucher", item) for item in others if len(item[1]) >= 4)):
            if token in self.cited:
                return kind + "_in_note"
            elsewhere = self.cells[token] - own[token]
            same_column = len(self.positions.get((column, token), ())) - 1
            if elsewhere > same_column:
                return kind + "_repeated_in_other_cells"
            repeated = repeated or same_column > 0
        return "column_repeat" if repeated else "exclusive"


def _registered_readings(session):
    """The readings a registered source's original was read by (name -> version).

    A committed source records them with its provenance (readings_json); one
    registered before the readings records none and is re-read by the former
    readings. A session not yet committed answers by its readings dictionary
    (or the key saved before it).
    """
    source = session.get("import_id")
    stored = db.q_raw("select readings_json from import_sources where source_id=?", [source]) if source else []
    if stored:
        try:
            readings = json.loads(stored[0]["readings_json"] or "{}")
        except (TypeError, ValueError):
            readings = {}
        return readings if isinstance(readings, dict) else {}
    try:
        request = json.loads(session.get("request_json") or "{}")
    except (TypeError, ValueError):
        request = {}
    structure = table.table_structure_reading
    saved = request.get("_readings") if isinstance(request.get("_readings"), dict) else {}
    readings = {}
    if saved.get(structure.RECEIPT_KEY, request.get(structure.SESSION_KEY)) == structure.VERSION:
        readings[structure.RECEIPT_KEY] = structure.POLICY
    if saved.get(table.CELL_READING_RECEIPT_KEY, request.get(table.CELL_READING_KEY)) == table.CELL_READING_VERSION:
        readings[table.CELL_READING_RECEIPT_KEY] = table.cell_reading_policy(table.CELL_READING_VERSION)
    return readings


def _original_rows(session, members, docs, wanted, profile, snapshot, *, exclusivity=False, raising=False, decoded=None,
                   readings=None, unreadable=None, joined=None, merged=None):
    """Only decode originals of rows that already have posting competitors.

    A read failure yields no rows, or is raised to a caller that must tell it
    from a row it could not place. The headers are read as the original was
    read when it was imported: by the ``readings`` it recorded (name ->
    version; for this upload its plan's, table_import.source_readings)
    or, for a registered source, those its provenance or session records; a
    container member of a dedicated family keeps its
    own reading, as in the parse. A member holding accepted rows that no
    longer decodes is added to ``unreadable`` (member paths) and recorded in
    the diagnostics by its source and reason code only. A misaligned line is
    joined back into the column its import recorded (``merged``: (path, row)
    -> column) and added to ``joined`` ((path, row)).
    """
    suffix = session["suffix"]
    failed = set() if unreadable is None else unreadable
    if suffix not in SUFFIXES:
        return {}
    found = {}
    if readings is None:
        readings = _registered_readings(session)
    structure = table.table_structure_reading
    reading = structure.structured(readings)
    try:
        # Cells read by the cell reading the original was imported under.
        with snapshot({**session, "source_state": session.get("source_state", "retained")}, snapshot=True) as stream, \
                structure.reading(reading, session.get("filename") or ""), \
                table.historical_cell_reading(not table.cell_read(readings)):
            for path, sheet in _registered_sheets(stream, suffix, profile, wanted, decoded, readings=readings,
                                                  unreadable=failed):
                with (structure.reading(False) if reading and profile in table.ARCHIVE_STRUCTURE_PROFILES
                    and table._dedicated_member_family([sheet], profile) else nullcontext()):
                    rows = sheet["rows"]
                    document = docs.get(path)
                    if not document or members.get(path) != sheet["sha256"]:
                        continue
                    headers = document.get("header_rows", ())
                    layouts, citations = {}, {}
                    for number in wanted.get(path, ()):
                        index = bisect_right(headers, number) - 1
                        if index < 0 or not headers[index] < number <= len(rows):
                            continue
                        first = headers[index]
                        head, values = rows[first - 1], rows[number - 1]
                        if len(values) > len(head) and not any(table._cell_present(cell) for cell in values[len(head):]):
                            # Blank cells past the header (trailing commas)
                            # are ignored, as the import ignored them.
                            values = values[:len(head)]
                        if len(values) != len(head):
                            # A misaligned middle line the import joined back
                            # (F23) is joined back alike: into the column its
                            # import recorded, as the delimiter split it (F74).
                            values = _joined_back(values, head, sheet, number, (merged or {}).get((path, number)))
                            if values is None:
                                continue
                            if joined is not None:
                                joined.add((path, number))
                        if first not in layouts:
                            try:
                                columns = table._region(head, None, None, strict=True, profile=profile)[0]
                            except table.TableImportError:
                                continue
                            widths = [sum(item.get("source_text_role") != "remark" for item in columns.get(field, ()))
                                      for field in _TEXT]
                            alternatives = max(widths) > 1
                            # Use only a uniquely named transaction reference for the
                            # independent-row control, never a memo or a voucher alias.
                            references = [item["index"] for item in columns.get("trade_no", ())
                                          if table._norm(item["source_name"]) in {"交易流水号", "银行交易流水号", "交易单号", "订单号"}]
                            headings = tuple(table._text(cell) for cell in head)
                            ref = references[0] if len(references)==1 else None
                            card = (_own_card_columns(columns,headings) if sheet.get("encoding") in
                                    {"utf-8-sig","gb18030","utf-16"} else None)
                            counts = Counter()
                            if card and ref is not None:
                                stop = headers[index+1]-1 if index+1<len(headers) else len(rows)
                                for pos in range(first,stop):
                                    source_row = rows[pos]
                                    if len(source_row)!=len(head):
                                        counts.clear()
                                        break
                                    value = source_row[ref]
                                    if _usable_reference(value):
                                        counts[value.strip(),_book_scope(source_row,card)]+=1
                            recognized = frozenset(item["index"] for items in columns.values() for item in items
                                                   if isinstance(item.get("index"), int))
                            layouts[first] = headings, alternatives, ref, any(widths), card, counts, recognized, columns
                        headings, alternatives, ref, has_text, card, counts, recognized, columns = layouts[first]
                        # A formula the row adopts reads by the result the workbook
                        # stored, as the import read it (_adopted_cells); only one
                        # without a usable stored result cannot be compared
                        # (review of dcd789e).
                        adopted = {item["index"] for field, items in columns.items() if field != "feedback_reason"
                                   for item in items if isinstance(item.get("index"), int)}
                        # A summary or channel cell reads as on import
                        # (_text_field_cell): a formula without a usable result or
                        # an error adds no text and the row stays comparable
                        # (review of 0f2fd7e). Only a transaction field's formula
                        # without a result, held as formula_value on import,
                        # leaves the row incomparable.
                        texts = {item["index"] for field in _TEXT for item in columns.get(field, ())
                                 if isinstance(item.get("index"), int)}
                        texts -= {item["index"] for field, items in columns.items()
                                  if field not in _TEXT and field != "feedback_reason"
                                  for item in items if isinstance(item.get("index"), int)}
                        values = [(table._text_field_cell(v) or "") if i in texts and isinstance(v, (table._XlsxError, table._WorkbookValue))
                                  and (isinstance(v, table._XlsxError) or v.formula or v.invalid_type) else v
                                  for i, v in enumerate(values)]
                        unread = any(isinstance(v, table._WorkbookValue) and v.formula and v.stored is None
                                     for i, v in enumerate(values) if i in adopted)
                        values = table._adopted_cells(values, columns)
                        literals = tuple(table._literal_tier_cell(v) for v in values)
                        invalid = unread or any(isinstance(v, table._XlsxError) or isinstance(v, table._WorkbookValue)
                                                and (v.formula or v.invalid_type) for v in values)
                        reference = (headings[ref], literals[ref]) if ref is not None and isinstance(literals[ref], str) and literals[ref] else None
                        citation = (None, None)
                        if exclusivity and reference and not invalid:
                            voucher_columns = {i for i, name in enumerate(headings) if table._norm(name) in _VOUCHER_HEADINGS}
                            if first not in citations:
                                stop = headers[index+1]-1 if index+1<len(headers) else len(rows)
                                citations[first] = _RegionCitations(rows, first + 1, stop, {ref, *voucher_columns})
                            vouchers = [(i, literals[i]) for i in sorted(voucher_columns) if isinstance(literals[i], str)]
                            # (status, (region index, reference column, reference literal)) for group decisions.
                            citation = (citations[first].status(number, values, ref, [(ref, reference[1]), *vouchers]),
                                        (citations[first], ref, reference[1].strip()))
                        found[path, number] = first, alternatives, None if invalid else (headings, literals), reference, has_text, card, bool(reference and card and _book_scope(literals,card)
                            and counts[reference[1].strip(),_book_scope(literals,card)]==2
                            and not counts[reference[1].strip(),None]), ref, *citation, recognized
    except (ServiceError, table.TableImportError, ValueError, OSError, BadZipFile):
        if raising:
            raise
        return {}
    finally:
        if failed:
            from app import diagnostics
            diagnostics.record("overlap_reread_failed", import_id=session.get("import_id") or "", code=UNREADABLE_REASON)
    return found


def _distinct(row, original, prior, other):
    if original is None or other is None:
        return False
    left, right = original[3], other[3]
    return bool(left and right and left[0] == right[0] and left[1] != right[1]
                and left[1] == row.get("trade_no") and right[1] == prior.get("trade_no"))


def _alternate(left, right):
    return bool(left and left[1] or right and right[1])


# The duplicate rule that reads cells outside the mapped fields. It is named
# in every note it writes, so a journal shows which rule separated or held a row.
SOURCE_REFERENCE_POLICY = "unmapped-source-reference-v1"
# The version of the duplicate reading a table preview was made under, kept on
# its ready session like the currency interpretation. Version 1: own ledgers,
# equivalent date/clock separators and unmapped source cells. Version 2
# (ruling 2026-12-03): whole rows' number vectors, canonical runs, R1.
POSTING_IDENTITY_KEY = "_posting_identity_interpretation"
POSTING_IDENTITY_VERSION = 2
_REFERENCE_HOLDS = "_source_reference_holds"
# Plan entries a staged preview plan must encode, so their keys are strings
# (``number_key``) and their values lists:
# ``{number_key(source id or None for this upload, member path, physical row):
# [header row, header width, number cells]}``.
NUMBER_CELLS = "_source_number_cells"
# Sorted member paths of this upload whose every row's number cells were read (M5).
NUMBER_MEMBERS = "_source_number_members"
# Why a row of this upload was kept apart from fact-equal rows without proof
# that they are two payments; only its note says so. The same-side analysis
# reads the registered cells instead (``app.same_side_pairs``).
PENDING_BASES = ("ordinal", "r1", "possible")


def needs_new_preview(request, plan):
    """Whether a ready saved under an earlier duplicate reading must be previewed again.

    Its preview accepted rows that this reading now keeps pending for their
    unmapped cells. A row that preview already held (``request[HOLD]``) was
    never accepted and asks for nothing. A preview never showed which rows
    would be duplicates, so a changed duplicate count alone asks for nothing.
    """
    if not plan or request.get(POSTING_IDENTITY_KEY) == POSTING_IDENTITY_VERSION:
        return False
    return bool(set(plan.get(_REFERENCE_HOLDS, ())) - set(request.get(HOLD, ())))
DISTINCT_REFERENCE = importer.DISTINCT_REFERENCE
# A closed list of headings whose values an issuer assigns once per posting.
_ISSUED_NUMBER = re.compile(r"(?:流水号|流水编号|凭证号|凭证编号|订单号|订单编号|交易单号|交易号|交易编号|指令号|指令编号"
                            r"|参考号|日志号|传票号|唯一编号|唯一标识|支付编号)$")
# Per-row numbering of one table: it tells the rows of that table apart and
# says nothing about a row of another table.
_ROW_ORDINAL = frozenset(("序号", "行号", "顺序号", "笔号", "记录号", "流水序号"))
# Numbers of a query task or request, shared by every row it returned.
_REQUEST_NUMBER = re.compile(r"任务|查询|请求|申请|反馈")
_REMARK_HEADING = re.compile(r"备注|附言|说明|用途|摘要|留言|注释|remark|memo|note|comment", re.IGNORECASE)


@lru_cache(maxsize=512)
def _heading_plan(headings, skip):
    """``(named, ambiguous)`` columns of one header row outside ``skip``.

    ``named``: ``(index, normalized heading)`` of each first column of its
    name; ``ambiguous``: unnamed columns and later columns of a repeated name.
    Read once per region, not once per row (review item 7).
    """
    named, ambiguous, seen = [], [], set()
    for index, heading in enumerate(headings):
        if index in skip:
            continue
        name = table._norm(heading)
        if not name or name.lower().startswith("unnamed") or name in seen:
            ambiguous.append(index)
            continue
        seen.add(name)
        named.append((index, name))
    return tuple(named), tuple(ambiguous)


def _cell_literal(literal):
    return literal.strip() if isinstance(literal, str) else "" if literal is None else str(literal)


def _unmapped_cells(original, mapped):
    """Named cells of a readable original row that no mapped field reads.

    None when an unnamed column, or a later column of a repeated name, holds
    text: what such a cell states cannot be named.
    """
    if not original or original[2] is None or len(original) < 11:
        return None
    headings, literals = original[2]
    named, ambiguous = _heading_plan(headings, original[10] | mapped)
    if any(_cell_literal(literals[index]) for index in ambiguous if index < len(literals)):
        return None
    return {name: (index, _cell_literal(literals[index]) if index < len(literals) else "") for index, name in named}


@lru_cache(maxsize=4096)
def _issued(name):
    return name not in _ROW_ORDINAL and bool(_ISSUED_NUMBER.search(name)) and not _REQUEST_NUMBER.search(name)


_NUMBER_SEPARATORS = re.compile(r"[-_./\s]+")
# A leading label written before the number itself, read after NFKC and case
# folding (so a full-width colon or dot counts): "no" followed by "." or ":",
# by a separator, or by a digit; or "编号". "NOVA1" keeps its letters.
_NUMBER_PREFIX = re.compile(r"^(?:no(?:[.:\-_/\s]+|(?=[0-9]))|编号)")
# Runs inside one piece of a number: ASCII digits, ASCII letters, anything else.
_NUMBER_RUNS = re.compile(r"[0-9]+|[a-z]+|[^0-9a-z]+")


def _unlabelled(text):
    return _NUMBER_PREFIX.sub("", unicodedata.normalize("NFKC", text).strip().casefold(), count=1)


def _run_kind(run):
    return "9" if "0" <= run[0] <= "9" else "a" if "a" <= run[0] <= "z" else "x"


@lru_cache(maxsize=8192)
def _number_reading(text):
    """The canonical spelling of an issued number or row ordinal: a tuple of runs.

    NFKC and case folding; without a leading label (``no.``, ``no:``, ``no``
    and a separator, ``no`` right before a digit, ``编号``). The text is cut
    at ``-_./`` and any space, and each piece into runs of digits and of
    letters; a run is ``(kind, text)``. Digits only, written in one piece,
    drop their leading zeros: a CSV ``000123`` and the Excel cell 123 read
    alike. ``PAY-0001``, ``PAY0001``, ``pay 0001`` and ``ＰＡＹ０００１`` read
    ``pay|0001``; ``PAY-1-23``, ``PAY_1_23`` and ``PAY1-23`` read
    ``pay|1|23``; ``PAY123`` reads ``pay|123``. A separator between a letter
    and a digit marks a boundary the piece shows anyway; one between two runs
    of one kind marks a boundary a piece cannot show. A number holding any
    other character (a Chinese word, say) reads ``(("x", its text),)`` and
    compares by its text only.
    """
    unlabelled = _unlabelled(text)
    pieces = [piece for piece in _NUMBER_SEPARATORS.split(unlabelled) if piece]
    if len(pieces) == 1 and pieces[0].isascii() and pieces[0].isdigit():
        return (("9", pieces[0].lstrip("0") or "0"),)
    runs = tuple((_run_kind(run), run) for piece in pieces for run in _NUMBER_RUNS.findall(piece))
    if any(kind == "x" for kind, _ in runs):
        return (("x", " ".join(unlabelled.split())),)
    return runs


def _same_run(kind, left, right):
    return (left.lstrip("0") or "0") == (right.lstrip("0") or "0") if kind == "9" else left == right


def _joins(fine, coarse):
    """Whether runs of ``fine``, joined where runs of one kind meet, read as ``coarse``.

    Digit runs compare without their leading zeros.
    """
    def match(i, j):
        if j == len(coarse):
            return i == len(fine)
        kind, text = coarse[j]
        joined = ""
        for k in range(i, len(fine)):
            if fine[k][0] != kind:
                break
            joined += fine[k][1]
            if _same_run(kind, joined, text) and match(k + 1, j + 1):
                return True
        return False
    return match(0, 0)


def _reading_relation(left, right):
    """``same``, ``possible`` or ``distinct`` for two readings (``_number_reading``)."""
    if left == right:
        return "same"
    if left[:1] and left[0][0] == "x" or right[:1] and right[0][0] == "x":
        return "possible"
    fine, coarse = (left, right) if len(left) >= len(right) else (right, left)
    return "possible" if _joins(fine, coarse) else "distinct"


@lru_cache(maxsize=8192)
def number_relation(left, right):
    """``same``, ``possible`` or ``distinct`` for two cells of one number heading.

    ``same``: equal canonical runs (``_number_reading``), an equivalence.
    ``possible``: one spelling writes a boundary the other cannot show, or a
    digit run differs only by leading zeros: ``PAY123`` beside ``PAY-1-23``
    or ``PAY-12-3``, ``ABCDEF`` beside ``ABC-DEF``, ``PAY-01-23`` beside
    ``PAY-1-23``, ``PAY0001`` beside ``PAY1``, ``0012-3456`` beside
    ``00123456``; also two different texts that are no usable number.
    ``distinct``: two numbers, such as ``PAY-1-23`` and ``PAY-12-3``.
    """
    return _reading_relation(_number_reading(left), _number_reading(right))


def _same_number(name, left, right):
    """Whether two cells of one heading agree; numbers are compared by their reading."""
    if _issued(name) or name in _ROW_ORDINAL:
        return _number_reading(left) == _number_reading(right)
    return left == right


def _issued_numbers(cells):
    return {name: _number_reading(text) for name, (_, text) in cells.items() if _issued(name) and text}


def _row_ordinals(cells):
    return {name: _number_reading(text) for name, (_, text) in cells.items() if name in _ROW_ORDINAL and text}


def vector_relation(left, right):
    """``same``, ``possible`` or ``distinct`` for two rows' issued numbers (B1, ruling 2026-12-03).

    ``left`` and ``right`` map each issued-number heading a row states to its
    reading (``_issued_numbers``). A heading a row lacks, leaves blank or does
    not have at all is one value, "missing": two rows missing it agree on it;
    a row missing it beside a row stating it may be the same posting. Over
    the headings either row states: any ``distinct`` heading makes the rows
    two postings; all ``same`` make them one; anything else is ``possible``.
    """
    found = "same"
    for name in left.keys() | right.keys():
        if name not in left or name not in right:
            found = "possible"
            continue
        relation = _reading_relation(left[name], right[name])
        if relation == "distinct":
            return "distinct"
        if relation == "possible":
            found = "possible"
    return found


def number_cells(cells):
    """``[(column, heading, literal, kind)]`` of the issued numbers and row ordinals among unmapped cells."""
    return sorted((index + 1, name, text, "issued" if _issued(name) else "ordinal")
                  for name, (index, text) in cells.items() if text and (_issued(name) or name in _ROW_ORDINAL))


def stored_numbers(cells):
    """``(issued readings, ordinal readings)`` of stored number cells ``{heading: literal}``."""
    return ({name: _number_reading(text) for name, text in cells.items() if _issued(name)},
            {name: _number_reading(text) for name, text in cells.items() if name in _ROW_ORDINAL})


def _reference_token(numbers):
    return hashlib.sha256(json.dumps([sorted(part.items()) for part in numbers], ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def _unmapped_relation(item, original, other, mapped):
    """What the unmapped cells of two fact-equal rows of one table region say about their postings.

    Issued numbers first (``vector_relation``): ``("distinct", numbers,
    columns)`` when one heading names two numbers, ``("possible", numbers,
    columns)`` when the rows may hold one number and nothing proves it. Both
    are two postings in the count; only the second leaves the pair to the
    user. With equal numbers, a differing row ordinal (序号, 行号 ...) alone
    is ``("ordinal", numbers, columns)`` when the rows carry no mapped
    transaction number and no running balance (two rows of the list, each
    counted, the pair left to the user); under a mapped transaction number or
    one balance it leaves both rows pending (``("unknown", columns)``).
    ``None``: nothing differs, only an ordinary remark, or the rows report
    one running balance after a movement and only cells of no established
    role differ (a second posting would have changed the balance).
    ``("unknown", columns)``: any other difference, whose role is not
    established; the row stays pending. ``numbers`` is ``(issued numbers,
    row ordinals)`` of the first row.
    """
    left = _unmapped_cells(original, mapped)
    right = _unmapped_cells(other, mapped)
    if left is None or right is None:
        return None
    numbers = (_issued_numbers(left), _row_ordinals(left))
    issued = vector_relation(numbers[0], _issued_numbers(right))
    if issued != "same":
        names = sorted(name for name in left.keys() | right.keys() if _issued(name)
                       and not _same_number(name, left.get(name, (None, ""))[1], right.get(name, (None, ""))[1]))
        return issued, numbers, [(name, (left.get(name) or right[name])[0] + 1) for name in names]
    differing = sorted(name for name in left.keys() | right.keys()
                       if not _issued(name)
                       and not _same_number(name, left.get(name, (None, ""))[1], right.get(name, (None, ""))[1])
                       and not _REMARK_HEADING.search(name)
                       # A task or query number is not assigned per posting.
                       and not (_REQUEST_NUMBER.search(name) and _ISSUED_NUMBER.search(name)))
    if not differing:
        return None
    cited = [(name, (left.get(name) or right[name])[0] + 1) for name in differing]
    balanced = item.get("balance") not in (None, "") and bool(Decimal(item["amount"]))
    ordinals = [name for name in differing if name in _ROW_ORDINAL]
    if ordinals and len(ordinals) == len(differing) and all(
            name in left and name in right and _usable_reference(left[name][1]) and _usable_reference(right[name][1])
            for name in ordinals):
        # Pages of one export merged with an overlapping row look like this
        # under one running balance: neither two postings nor proved one.
        return ("unknown", cited) if item.get("trade_no") or balanced else ("ordinal", numbers, cited)
    if balanced:
        return None
    return "unknown", cited


def _respelled_differences(original, registered_row, mapped):
    """Names of the cells both tables name that differ, beyond remarks and request numbers."""
    left = _unmapped_cells(original, mapped)
    right = _unmapped_cells(registered_row, frozenset())
    if left is None or right is None:
        return []
    return sorted(name for name in left.keys() & right.keys()
                  if not _same_number(name, left[name][1], right[name][1]) and not _REMARK_HEADING.search(name)
                  and not (_REQUEST_NUMBER.search(name) and _ISSUED_NUMBER.search(name)))


def _card_sets(present, roles, plan):
    """Rows comparable even before the optional card was supplied.

    Only complete native records of the same member/region are considered.
    Missing and reported card values remain separate journal evidence.
    """
    groups=defaultdict(list)
    for item,member,n,original in present:
        if not original or not original[2] or not original[5]:
            continue
        active = roles.get((member,original[0]),{})
        if any(active.get(k)!= {index} for k,index in zip(
                ("self_card","self_account","direction","currency"),original[5])):
            continue
        pos = item["_source_row"]
        if pos in plan.get("_trial_occurrence_links",{}) or table.VERIFIED_REFERENCE_OCCURRENCE in plan["records"][pos-1]["details"]:
            continue
        headings, literals=original[2]
        c,account,direction,_=original[5]
        own=literals[account]
        if _book_scope(literals,original[5])!=(item.get("self_account"),item.get("currency")):
            continue
        side=table._enum(literals[direction])
        leg="payer_account" if side in table._OUT else "payee_account" if side in table._IN else None
        if leg is None or item.get(leg)!=own.strip():
            continue
        value=literals[c]
        if not isinstance(value,str):
            continue
        key=(member,original[0],headings,c,original[5],literals[:c],literals[c+1:],
             importer._row_key(item),item.get("self_account"),item.get("self_name"),item.get("_occurrence_scope") or "")
        groups[key].append((item,n,value.strip(),original))
    membership={}
    established={}
    deferred=set()
    for group_key,rows in groups.items():
        blank=[entry for entry in rows if not entry[2]]
        filled=[entry for entry in rows if entry[2]]
        if not blank:
            # Two different reported instruments do not establish either
            # co-support or independent money. Keep both original claims.
            if len({entry[2] for entry in filled})>1:
                for item,n,_,original in filled:
                    pos=item["_source_row"]
                    deferred.add(pos)
                    plan.setdefault("_card_conflict_notes",{})[pos]=(
                        f"R{n}C{original[5][0]+1}的独立卡栏与同表可比原行有不同原报；"
                        "没有空卡基础行或独立交易依据，保留原格，本行资金待核。")
            continue
        if not filled:
            continue
        anchor=blank[0][0]["_source_row"]
        for item,_,_,_ in rows:
            membership[item["_source_row"]]=anchor
        original=blank[0][3]
        ref=original[3]
        if (len(rows)==2 and _reported_number(filled[0][2])
                and filled[0][2]!=blank[0][0].get("self_account")
                and original[6] and ref and _usable_reference(ref[1])
                and original[7] in roles[group_key[0],original[0]].get("trade_no",())
                and ref[1].strip()==blank[0][0].get("trade_no")):
            established[anchor]=rows
        else:
            # The blank row already supports its own account and movement.
            # The other observation still lacks exclusive linkage.
            deferred.update(item["_source_row"] for item,_,_,_ in rows if item["_source_row"]!=anchor)
    return membership, established, deferred


_DECIMAL_TEXT = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?")


def _same_literal(left, right):
    """Exact for text; a typed workbook number only equals canonical decimal text."""
    if left is None or right is None or left == "" or right == "":
        return left in (None, "") and right in (None, "")
    if isinstance(left, str) and isinstance(right, str):
        return left == right
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, str) or isinstance(right, str):
        text, number = (left, right) if isinstance(left, str) else (right, left)
        if not isinstance(number, (int, float, Decimal)) or not _DECIMAL_TEXT.fullmatch(text):
            return False
        return Decimal(text) == Decimal(str(number))
    if isinstance(left, (int, float, Decimal)) and isinstance(right, (int, float, Decimal)):
        return Decimal(str(left)) == Decimal(str(right))
    return left == right


def _named_literals(original):
    headings, literals = original[2]
    named = {}
    for heading, literal in zip(headings, literals):
        name = table._norm(heading)
        if not name or name.lower().startswith("unnamed"):
            # An unnamed physical column can only be left out while empty.
            if literal not in (None, ""):
                return "unnamed_column_has_value"
            continue
        if name in named:
            return "ambiguous_headings"
        named[name] = literal
    return named


def _stored(field, value):
    if value is None or value == "":
        return ""
    if field in {"amount", "balance"}:
        try:
            return Decimal(str(value)).quantize(Decimal("0.01"))
        except ArithmeticError:
            return ("invalid", str(value))
    return importer._tkey(value) if hasattr(value, "isoformat") else str(value)


def support_decision(item, original, competitors, old, group, witnesses):
    """Decide whether this row independently supports one existing flow.

    The later carrier must prove the record from its own cells: one readable
    original row, a uniquely named transaction reference cited nowhere else in
    its region, every stored field equal to the single active observation and
    every shared original column carrying the same literal as each registered
    carrier row. Anything less keeps the row pending; it never creates money.
    Returns ``(flow_id, None)``, ``(flow_id, "column_repeat")`` when the row
    passes but its identifier repeats in its own column (released only with
    the whole group), or ``(None, reason)``.
    """
    if len(group) != 1 or witnesses:
        return None, "same_key_competition"
    if not original or original[2] is None:
        return None, "original_unreadable"
    if not original[3]:
        return None, "no_unique_reference"
    status = original[8] if len(original) > 8 else None
    if status not in ("exclusive", "column_repeat"):
        return None, status or "reference_cited_elsewhere"
    fids = {entry[0] for entry in competitors}
    if len(fids) != 1:
        return None, "several_existing_observations"
    incoming = _named_literals(original)
    if isinstance(incoming, str) or not incoming:
        return None, incoming or "no_named_columns"
    fields = (*table.STORED_FLOW_FIELDS, "self_account", "self_name")
    for fid, prior, src, member, _, number, _ in competitors:
        if any(_stored(field, item.get(field)) != _stored(field, prior.get(field)) for field in fields):
            return None, "stored_field_differs"
        other = old.get(src, {}).get((member, number))
        if not other or other[2] is None:
            return None, "registered_original_unreadable"
        registered = _named_literals(other)
        if isinstance(registered, str) or not registered:
            return None, registered or "no_named_columns"
        if not (incoming.keys() <= registered.keys() or registered.keys() <= incoming.keys()):
            return None, "column_sets_differ"
        if any(not _same_literal(incoming[name], registered[name]) for name in incoming.keys() & registered.keys()):
            return None, "shared_literal_differs"
    # A literal repeated in its own column is decided for the whole group.
    return fids.pop(), None if status == "exclusive" else "column_repeat"


SHORT_REFERENCE_NOTE = "本行原号不足四位，无法排除被其他原格引用，来源待核。"


def _support(plan, held, pos, fid):
    held.discard(pos)
    plan.setdefault("_card_existing_postings",{})[pos]=fid
    details=plan["records"][pos-1]["details"]
    if SUPPORT_NOTE not in details.get("reason",""):
        details["reason"]=(details.get("reason","")+" "+SUPPORT_NOTE).strip()


def _group_bijection(region, column, literal, members, old):
    """Release a repeated identifier only as a whole, one-to-one group.

    Every row of this region carrying the literal in its identifier column
    must have passed the row-level proof, each must support a different
    existing observation, and the registered carrier must hold the literal
    on exactly as many rows of its own identifier column, each of them one
    of those observations. Otherwise every row of the group stays pending.
    """
    rows = sorted(region.positions.get((column, literal), ()))
    if sorted(number for _, _, number, _ in members) != rows:
        return False
    if len({fid for _, fid, _, _ in members}) != len(members):
        return False
    registered, carriers = {}, None
    for _, fid, _, competitors in members:
        rows_by_carrier = {}
        for entry_fid, _, src, member, _, number, _ in competitors:
            if entry_fid != fid:
                return False
            rows_by_carrier.setdefault((src, member), set()).add(number)
        # Each member corresponds to exactly one row of every registered carrier.
        if carriers is None:
            carriers = set(rows_by_carrier)
        if set(rows_by_carrier) != carriers or any(len(numbers) != 1 for numbers in rows_by_carrier.values()):
            return False
        for carrier, numbers in rows_by_carrier.items():
            registered.setdefault(carrier, set()).update(numbers)
    # Each registered carrier must hold the literal on exactly the rows that
    # correspond to this group, one row per member.
    for (src, member), numbers in registered.items():
        if len(numbers) != len(members):
            return False
        prior = old.get(src, {}).get((member, min(numbers)))
        if not prior or len(prior) < 10 or prior[9] is None:
            return False
        prior_region, prior_column, _ = prior[9]
        if sorted(prior_region.positions.get((prior_column, literal), ())) != sorted(numbers):
            return False
    return bool(registered)


def _registered_replays(present, entries, members, journal, ordinary, rank, container, foldable):
    """Rows that replay a physical row this case already registered.

    The same member bytes at the same physical row, with the stored facts and
    own identity unchanged, are linked to their registered flow again and add
    no money. This mirrors the writer. A standalone table folds every such
    row, whichever carrier registered those bytes. An archive reuses each
    flow once: first for the record of the same member path, in the writer's
    profile order, and then in source order for the ordinary standalone CSV
    of those bytes. Any further comparable row stays under the guard.
    Returns ``{plan position: flow id}``.
    """
    unchanged = _same_facts
    replays = {}
    if not container:
        for item, member, number, _ in present:
            for fid, prior, _, _, sha, old_number, _ in entries:
                if (sha, old_number) == (members.get(member), number) and unchanged(item, prior) and foldable(item, fid):
                    replays[item["_source_row"]] = fid
                    break
        return replays
    taken = set()
    requested = {item["_record_key"]: item for item, _, _, _ in present if item.get("_record_key")}
    for fid, prior, src, old_member, _, old_number, _ in sorted(entries, key=lambda entry: (rank[entry[2]], entry[0])):
        item = requested.get(journal.get((src, old_member, old_number)))
        if item is not None and item["_source_row"] not in replays and fid not in taken and unchanged(item, prior):
            replays[item["_source_row"]] = fid
            taken.add(fid)
    entries = sorted(entries, key=lambda entry: entry[0])
    for item, member, number, _ in present:
        if item["_source_row"] in replays:
            continue
        for fid, prior, src, old_member, sha, old_number, _ in entries:
            if (fid not in taken and src in ordinary and (sha, old_number) == (members.get(member), number)
                    and journal.get((src, old_member, old_number)) == table.record_key("table.csv", sha, old_number)
                    and unchanged(item, prior)):
                replays[item["_source_row"]] = fid
                taken.add(fid)
                break
    return replays


def _declared(scope):
    """An institution scope declared by the source, not one bound per upload."""
    return bool(scope) and not scope.startswith("unscoped:")


def _same_facts(left, right):
    return (importer._row_key(left) == importer._row_key(right)
            and all((left.get(name) or "") == (right.get(name) or "") for name in ("self_account", "self_name")))


def _one_posting(item, peer, original, other, same_region, evidence, container, twins):
    """Two rows of this upload with equal facts that are recorded as one posting.

    The writer folds them: one occurrence identity, one source-posting key of
    an archive member, or one standalone table region. And the originals show
    a single posting: every cell is equal, or the rows report the same
    running balance after a movement under a transaction number that this
    table region gives to no other row (``twins()`` are the physical rows
    with these facts). A second posting would have moved the balance; a
    number shared with a reversal or another leg proves nothing. A standalone
    table asks this only when its unmapped cells do not tell the rows apart:
    a differing issued number or row ordinal outweighs one running balance.
    """
    if evidence:
        folded = (item.get("_occurrence_key") and item["_occurrence_key"] == peer.get("_occurrence_key")
                  and (item.get("_occurrence_scope") or "") == (peer.get("_occurrence_scope") or ""))
    elif container:
        folded = (item.get("_source_posting_record_key")
                  and item["_source_posting_record_key"] == peer.get("_source_posting_record_key"))
    else:
        folded = same_region
    if not folded:
        return False
    if original and other and original[2] is not None and original[2] == other[2]:
        return True
    if (not item.get("trade_no") or item.get("balance") in (None, "") or not Decimal(item["amount"])
            or not original or len(original) < 10 or original[9] is None):
        return False
    region, column, literal = original[9]
    return literal == item["trade_no"] and set(region.positions.get((column, literal), ())) <= twins()


def number_key(source_id, member_path, source_row):
    """A plan key for one physical row's number data: a string, as staged plans need."""
    return json.dumps([source_id, member_path, int(source_row)], ensure_ascii=False)


def folding_profile(profile):
    """Whether an ordinary single table of this profile folds fact-equal rows (``held_rows``)."""
    return (profile not in table_archive.SUPPORTED_PROFILES and profile not in evidence_resolution.OCCURRENCE_PROFILES
            and profile not in table.TRIAL_TABLE_PROFILES and profile not in table.CSV_DIRECT_ORIGINAL_PROFILES
            and profile not in table.BANK_FEEDBACK39_WORKBOOK_PROFILES
            and profile in table.SUPPORTED_PROFILES)


def pending_kind(profile):
    """``table``, ``record`` or None: how rows of a source meet same-side pending pairs (M4).

    ``table``: an ordinary single table, which folds rows of one region that
    read alike. ``record``: a source that keeps each record of a member,
    every archive (an evidence folder's included) and every evidence table
    (review of 6f70b3c, item 1); its records meet other members and files
    as a table's rows do. None: tables read through their originals (direct
    CSV, bank 39-column workbooks) and trial tables, an archive of trial
    members included, which keep their rows by their own rules: an import
    never calls their rows pending beside another's, and the analysis never
    links them (``app.same_side_pairs``).
    """
    if folding_profile(profile):
        return "table"
    if profile == table_archive.TRIAL_MEMBER_PROFILE:
        return None
    if (profile in table_archive.SUPPORTED_PROFILES
            or profile in evidence_resolution.OCCURRENCE_PROFILES and profile in table.SUPPORTED_PROFILES):
        return "record"
    return None


def _capture_numbers(plan, session, snapshot, decoded=None):
    """Read the number cells of every row of a folding table once (M5).

    Only members whose headings name an issued number or a row ordinal are
    read. A member every row of which was read is complete: a row of it
    without cells states no number. Cells go with the import's journal
    (``record_number_cells``) and its package.
    """
    docs = {d["member_path"]: d for d in plan["documents"]}
    wanted_members = {path for path, d in docs.items()
                      if len(d.get("header_rows") or ()) > 1
                      or any(_issued(name) or name in _ROW_ORDINAL for name in map(table._norm, d.get("columns") or ()))}
    # A one-region table with no such heading states no number on any row.
    complete = {path for path, d in docs.items() if path not in wanted_members and len(d.get("header_rows") or ()) == 1}
    if not wanted_members:
        plan[NUMBER_MEMBERS] = sorted(complete)
        return
    members = {m["member_path"]: m["sha256"] for m in plan["members"] if m["member_path"] in wanted_members}
    wanted = defaultdict(set)
    for record in plan["records"]:
        # Only rows that are transactions state numbers a later copy is
        # compared by: a footer or total line is never read for them.
        if (record["member_path"] in members and record.get("source_row")
                and record["disposition"] == "accepted"):
            wanted[record["member_path"]].add(int(record["source_row"]))
    found = _original_rows(session, members, docs, wanted, plan["profile"], snapshot, decoded=decoded,
                           readings=table.source_readings(plan), merged=plan_merged_columns(plan))
    roles = defaultdict(set)
    for column in plan.get("mapping_evidence", ()):
        roles[column["member_path"], column["header_row"]].add(column["column_index"] - 1)
    read, counted = {}, Counter()
    for (path, number), original in found.items():
        cells = _unmapped_cells(original, frozenset(roles.get((path, original[0]), ())))
        if cells is None:
            continue
        counted[path] += 1
        if numbers := number_cells(cells):
            read[number_key(None, path, number)] = [original[0], len(original[2][0]), [list(cell) for cell in numbers]]
    complete.update(path for path, rows in wanted.items() if counted[path] == len(rows))
    plan[NUMBER_MEMBERS] = sorted(complete)
    plan[NUMBER_CELLS] = read


def _stored_numbers(case, keys):
    """``{(source, member, physical row): (header row, issued readings, ordinal readings)}`` stored for these rows.

    A row of a complete member without stored cells states no number
    (``(None, {}, {})``); a row of another member is left out (unknown).
    """
    keys = sorted(set(keys))
    if not keys:
        return {}
    cells, headers = defaultdict(dict), {}
    for row in db.q_raw("""select c.source_id,c.member_path,c.source_row,c.header_row,c.heading,c.literal
            from source_number_cells c join (select unnest(?::varchar[]) s,unnest(?::varchar[]) m,unnest(?::bigint[]) r) k
              on c.source_id=k.s and c.member_path=k.m and c.source_row=k.r
            where c.case_id=?""", [*map(list, zip(*keys)), case]):
        key = (row["source_id"], row["member_path"], row["source_row"])
        cells[key][row["heading"]] = row["literal"]
        headers[key] = row["header_row"]
    complete = {(row["source_id"], row["member_path"]) for row in db.q_raw(
        """select source_id,member_path from source_number_members where case_id=?
           and source_id in (select unnest(?::varchar[]))""", [case, sorted({key[0] for key in keys})])}
    found = {}
    for key in keys:
        if key in cells:
            found[key] = (headers[key], *stored_numbers(cells[key]))
        elif key[:2] in complete:
            found[key] = (None, {}, {})
    return found


def held_rows(case, plan, rows, session, snapshot, *, commit=False):
    """Rows of this upload to hold, and how the others meet registered flows.

    ``commit``: the binding that writes; only it reads every row's number
    cells for the case (a preview compares registered rows by theirs).
    """
    plan.pop("_card_posting_keys",None)
    plan.pop("_card_existing_postings",None)
    plan.pop("_card_review_notes",None)
    plan.pop("_card_conflict_notes",None)
    plan.pop("_source_reference_notes",None)
    plan.pop(_REFERENCE_HOLDS,None)
    plan.pop(NUMBER_CELLS,None)
    plan.pop(NUMBER_MEMBERS,None)
    if not rows or not session or session["surface"] != "v1" or session["suffix"] not in SUFFIXES:
        return set()
    archived = session["suffix"] == _ZIP
    # Occurrence and trial sources keep their own registered identities. The
    # archive writer keeps one flow per member record and standalone CSV
    # bytes; a standalone table folds equal rows.
    replayable = (plan["profile"] not in evidence_resolution.OCCURRENCE_PROFILES
                  and plan["profile"] not in table.TRIAL_TABLE_PROFILES)
    container = plan["profile"] in table_archive.SUPPORTED_PROFILES
    evidence = plan["profile"] in evidence_resolution.OCCURRENCE_PROFILES
    bank_workbook = plan["profile"] in table.BANK_FEEDBACK39_WORKBOOK_PROFILES
    compare_originals = bank_workbook or plan["profile"] in table.CSV_DIRECT_ORIGINAL_PROFILES
    # A standalone table whose writer folds fact-equal rows without reading
    # their originals.
    folding = not container and not evidence and not compare_originals and replayable
    # An archive keeps each record of a member, but its members meet one
    # another and registered flows as separate files would: a record that
    # reads as every row of a flow, number for number, joins it (B1), so the
    # archive, its members and a table meet alike in any order and carrier
    # (reviews of e40a2ed item 1 and 6f70b3c items 1 and 2).
    record_b1 = pending_kind(plan["profile"]) == "record"
    # This upload's tables, decoded once for the cells and the competing rows.
    decoded = {}
    if commit and (folding or container or evidence or compare_originals):
        # Every table, archive member and evidence table registers the cells
        # a later import or the same-side analysis compares (M5, review
        # item 9): a restored package then reads as the originals did.
        _capture_numbers(plan, session, snapshot, decoded)
    incoming = defaultdict(list)
    for row in rows:
        # The guard only acts on a comparable monetary observation in this
        # case, with its own clock basis and at least one known endpoint.
        if row.get("currency") and (row.get("payer_account") or row.get("payee_account")):
            incoming[_key(row)].append(row)
    if not incoming:
        return set()
    args = [list(x) for x in zip(*incoming)]
    fields = (*table.STORED_FLOW_FIELDS, "self_account", "self_name")
    select = ",".join("v." + name for name in fields)
    # Preserve the active source link: neither an unlinked legacy display
    # row nor another case can nominate a posting.
    cursor = db.con().execute(f"""
        select v.id,{select},s.source_id,s.parser_version,r.member_path,m.sha256,r.source_row,
               json_exists(r.details_json,'$.source_text_bindings'),
               s.filename,s.sheet,s.row_kind,s.sha256,m.encoding,r.record_key,
               json_extract_string(r.details_json,'$.occurrence_scope'),
               json_exists(r.details_json,'$.{table.VERIFIED_REFERENCE_OCCURRENCE}'),f.disposition
        from flows v semi join (
          select unnest(?::boolean[]) is_utc,unnest(?::timestamp[]) tm,
            unnest(?::decimal(38,2)[]) amt,unnest(?::varchar[]) cur,
            unnest(?::varchar[]) payer,unnest(?::varchar[]) payee
        ) w on (v.trade_time_utc is not null)=w.is_utc and coalesce(v.trade_time_utc,v.trade_time)=w.tm
          and v.amount=w.amt and v.currency=w.cur
          and coalesce(v.payer_account,'')=w.payer and coalesce(v.payee_account,'')=w.payee
        join flow_sources f on f.case_id=v.case_id and f.flow_id=v.id
        join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
        join import_sources s on s.case_id=f.case_id and s.source_id=f.source_id
        join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path and m.role='table'
        where v.case_id=? and r.disposition in ('imported','duplicate')
        """, [*args, case])
    history = defaultdict(list)
    previous = {}
    # Registered record keys of table sources, and the sources registered as
    # an ordinary standalone text CSV: the only other carrier whose bytes an
    # archive member replays (never an Excel alias).
    journal, ordinary, rank, scopes, vouchered = {}, set(), {}, {}, set()
    # The registered rows a same-side pending pair may join (``pending_kind``,
    # no verified voucher), and each registered row's occurrence scope.
    pending_rows, raw_scopes = set(), {}
    # {(member digest, physical row): the flows that row's records wrote}. The
    # same bytes may have written more than one, e.g. as the payer's and as
    # the payee's book.
    created = defaultdict(set)
    linkable = table_archive.SUPPORTED_PROFILES | table.SUPPORTED_PROFILES
    precedence = {profile: index for index, profile in enumerate(table_archive.PROFILE_PRECEDENCE)}
    while batch := cursor.fetchmany(1024):
        for fid, *values in batch:
            prior = dict(zip(fields, values[:len(fields)]))
            (src, version, member, sha, number, alternate,
             filename, sheet, row_kind, source_sha, encoding, record_key, declared, voucher, link) = values[len(fields):]
            if (key := _key(prior)) not in incoming:
                continue
            if link == "imported":
                created[sha, number].add(fid)
            members, positions, profile = previous.setdefault(src, ({}, defaultdict(set), version))
            members[member] = sha
            positions[member].add(number)
            history[key].append((fid, prior, src, member, sha, number, alternate))
            rank[src] = precedence.get(version, len(precedence))
            raw_scopes[src, member, number] = declared or ""
            if _declared(declared):
                scopes[src, member, number] = declared
            if voucher:
                vouchered.add(fid)
            if pending_kind(version) and not voucher:
                pending_rows.add((src, member, number))
            if replayable and version in linkable:
                journal[src, member, number] = record_key
                if ordinary_csv_member(version, {"filename": filename, "sheet": sheet, "row_kind": row_kind, "sha256": source_sha},
                                       {"member_path": member, "role": "table", "encoding": encoding, "sha256": sha}):
                    ordinary.add(src)
    read_only=defaultdict(list)
    for item in plan.get("_unselected_card_witnesses",()):
        key=_key(item)
        if key in incoming:
            read_only[key].append(item)
    collisions = {key for key, group in incoming.items() if len(group) > 1 or key in history or key in read_only}
    if not collisions:
        return set()
    members = {m["member_path"]:m["sha256"] for m in plan["members"]}
    docs = {d["member_path"]:d for d in plan["documents"]}
    wanted = defaultdict(set)
    for key in collisions:
        for item in (*incoming[key],*read_only[key]):
            record = plan["records"][item["_source_row"] - 1]
            wanted[record["member_path"]].add(record["source_row"])
    unreadable_here, unreadable_old, joined_old, joined_here = set(), defaultdict(set), defaultdict(set), set()
    actual = _original_rows(session, members, docs, wanted, plan["profile"], snapshot, exclusivity=True, decoded=decoded,
                            readings=table.source_readings(plan), unreadable=unreadable_here,
                            joined=joined_here, merged=plan_merged_columns(plan))
    old = {}
    for src, (prior_members, positions, profile) in previous.items():
        saved = db.q_raw("""select * from import_sessions
            where case_id=? and import_id=? and stage='done' and source_state='retained'""", [case,src])
        if not saved:
            continue
        receipt = json.loads(saved[0]["result_json"] or "{}")
        documents = {d["member_path"]:d for d in (receipt.get("table_summary") or {}).get("documents", ())}
        old[src] = _original_rows(saved[0], prior_members, documents, positions, profile, snapshot, exclusivity=True,
                                  unreadable=unreadable_old[src], joined=joined_old[src],
                                  merged=source_merged_columns(case, src))
    # Named holds only reach the plan when there are some: a plan this check
    # leaves unchanged stays a pure preview, eligible for reuse at commit.
    hold_reasons = {}
    member_order = {entry["member_path"]: order for order, entry in enumerate(plan["members"])}
    roles=defaultdict(lambda: defaultdict(set))
    for column in plan.get("mapping_evidence",()):
        roles[column["member_path"],column["header_row"]][column["field"]].add(column["column_index"]-1)
    # Every issued number and row ordinal read here, of this upload (source
    # ``None``) and of registered rows: the same-side analysis reads them
    # from the case instead of the originals (``app.same_side_pairs``).
    read = dict(plan.get(NUMBER_CELLS) or {})
    for (path, number), original in actual.items():
        cells = _unmapped_cells(original, frozenset().union(*roles.get((path, original[0]), {}).values())) if original else None
        if cells is not None and (found := number_cells(cells)):
            read[number_key(None, path, number)] = [original[0], len(original[2][0]), [list(cell) for cell in found]]
    for src, rows_read in old.items():
        for (path, number), original in rows_read.items():
            if (cells := _unmapped_cells(original, frozenset())) is not None and (found := number_cells(cells)):
                read[number_key(src, path, number)] = [original[0], len(original[2][0]), [list(cell) for cell in found]]
    plan[NUMBER_CELLS] = read
    # Number cells stored for registered rows (M5): an import reads them
    # instead of the originals, so a cleaned original or a package-restored
    # source compares as it did when it was imported.
    stored = _stored_numbers(case, [(entry[2], entry[3], entry[5]) for key in collisions for entry in history.get(key, ())])
    held = set()
    # Rows held for a reason of their own (card sets deferred, a joined-back
    # text met again), never relabelled as unreadable.
    decided = set()
    groups = {}
    linked = plan.get("_trial_occurrence_links", {})

    def foldable(item, fid):
        # A standalone table folds a row without a number into a flow that
        # holds a verified voucher only when the row is verified the same way.
        return bool(item.get("trade_no") or fid not in vouchered
                    or table.VERIFIED_REFERENCE_OCCURRENCE in plan["records"][item["_source_row"] - 1]["details"])

    for key in collisions:
        group = incoming[key]
        contested = {}
        present = []
        for item in group:
            record = plan["records"][item["_source_row"] - 1]
            member, number = record["member_path"], record["source_row"]
            present.append((item, member, number, actual.get((member,number))))
        authorized = {item["_source_row"] for item in group}
        comparison = list(present)
        for item in read_only[key]:
            record=plan["records"][item["_source_row"]-1]
            member,number=record["member_path"],record["source_row"]
            comparison.append((item,member,number,actual.get((member,number))))
        membership, established, deferred = _card_sets(comparison, roles, plan)
        held.update(deferred & authorized)
        decided.update(deferred & authorized)
        # A misaligned line joined back on import (F23) carries a text rebuilt
        # from split cells: a row differing from it only in a text column
        # (摘要 货款，首付 beside 货款,首付) is neither the same row nor proof of
        # another payment, whichever side was joined back, a registered row
        # or one of this upload, and two members of one upload alike: the
        # later row stays pending (F74).
        ordered = sorted(present, key=lambda entry: (member_order.get(entry[1], 0), entry[2]))
        for place, (item, member, number, _original) in enumerate(ordered):
            mine = (member, number) in joined_here
            if any(((entry[3], entry[5]) in joined_old.get(entry[2], ()) or mine)
                   and _text_only_difference(item, entry[1]) for entry in history.get(key, ())) or any(
                    peer_member != member and (mine or (peer_member, peer_number) in joined_here)
                    and _text_only_difference(item, peer)
                    for peer, peer_member, peer_number, _ in ordered[:place]):
                held.add(item["_source_row"])
                decided.add(item["_source_row"])
        source_notes = {}
        for item,member,n,original in present:
            pos=item["_source_row"]
            if pos not in membership:
                continue
            anchor=membership[pos]
            cn,an,_,_=original[5]
            source_notes.setdefault(anchor,[]).append((pos,n,cn+1,an+1))
        for anchor, entries in source_notes.items():
            _,_,card_column,account_column=entries[0]
            cites="、".join(f"R{n}C{card_column}" for _,n,_,_ in entries[:8])
            if anchor in established:
                msg=(f"本方账号原栏C{account_column}及账面事实相同，交易原号在本表区的同账同币范围唯一对应这两行。"
                     f"独立卡栏{cites}一处未给、一处已报，账面只计一次；两行分别保留各自原格。")
            else:
                msg=(f"本方账号原栏C{account_column}可核。独立卡栏{cites}有不同留存，"
                     "原号或卡栏竞争未能排他核同；空卡原行可独立计量，其余仅留来源待核。")
            for pos,_,_,_ in entries:
                if len(entries)==1 and read_only[key]:
                    msg=("本次只办理所选原行。本方账号与独立卡栏分别保留；成员内另有可比来源。"
                         + ("已核同一原报流水号及其适用范围。" if anchor in established else
                            "原号或多卡竞争仍不具排他依据；未将补报卡号当作新增资金依据。"))
                plan.setdefault("_card_review_notes",{})[pos]=(msg,anchor,
                    tuple(i for i,_,_,_ in entries) if anchor in established else ())
        registered={}
        for anchor, entries in established.items():
            path=next(member for item,member,_,_ in comparison if item["_source_row"]==anchor)
            positions={entry[1] for entry in entries}
            representative=entries[0][0]
            fids={fid for fid,prior,src,m,digest,pos,_ in history.get(key,())
                  if (m,digest)==(path,members[path]) and pos in positions
                  and old.get(src,{}).get((m,pos)) and old[src][m,pos][2] is not None
                  and importer._row_key(representative)==importer._row_key(prior)
                  and all((representative.get(k) or "")==(prior.get(k) or "") for k in ("self_account","self_name"))}
            if len(fids)>1:
                held.update(item["_source_row"] for item,_,_,_ in entries if item["_source_row"] in authorized)
            elif fids:
                registered[anchor]=(path,members[path],positions,fids.pop())
        # A registered physical row arriving again is written as a duplicate
        # of its flow. It competes with neither the other rows of an archive
        # nor the other sources of that flow; a further row stays guarded.
        replays = _registered_replays([entry for entry in present if entry[0]["_source_row"] not in held],
                                      history.get(key, ()), members, journal, ordinary, rank, container, foldable) if replayable else {}
        # The same trial original through its other entry is already bound
        # to its one proved flow and written as that flow's duplicate.
        bound = {item["_source_row"]: linked[item["_source_row"]] for item in group
                 if item["_source_row"] in linked and item["_source_row"] not in held}
        signatures, twin_rows = {}, {}
        # Rows of a standalone table that an issued number separates from a
        # fact-equal row: {position: its issued numbers}, and the registered
        # flow each set of numbers already holds. ``listed``: rows a row
        # ordinal alone separates from a row of this table with the same
        # issued numbers (or with none).
        separate, claimed, links, numbered_flows, listed = {}, {}, {}, {}, set()

        def separated(pos, numbers, cited, where, note=None, basis=None, pending=True):
            """Keep a row apart: its own flow unless a flow of the same numbers takes it below.

            ``pending``: the pair is left to the user (the canvas dot); a row
            carrying a verified voucher, or beside one, is kept apart without.
            """
            separate[pos] = numbers
            if basis == "ordinal":
                listed.add(pos)
            cells = "、".join(f"R{number}C{column}「{name}」" for name, column in cited[:8])
            plan.setdefault("_source_reference_notes", {})[pos] = note or (
                f"{where}另有规范字段相同的原行，未映射的原格{cells}所载"
                + ("编号可能相同、无从证明" if basis == "possible" else
                   "编号相同、只差逐行编号" if basis == "ordinal" else "编号不同")
                + ("，按各自原行分别登记" if basis is None else
                   "，按各自原行分别登记并待核" if pending else
                   "，一方载有已核凭证，按各自原行分别登记，不作同侧待核")
                + f"（{SOURCE_REFERENCE_POLICY}）。")

        def facts(row):
            number = row["_source_row"]
            if number not in signatures:
                # The writer folds by this reading: a time written with T or a
                # space is one fact here as there.
                signatures[number] = (importer._posting_key(row), row.get("self_account") or "", row.get("self_name") or "")
            return signatures[number]

        def twins(row, path):
            number = row["_source_row"]
            if number not in twin_rows:
                twin_rows[number] = {n for other_row, other_path, n, _ in present
                                     if other_path == path and facts(other_row) == facts(row)}
            return twin_rows[number]

        located = {item["_source_row"]: (item, member, original) for item, member, _, original in present}

        def region_mapped(member, original):
            return frozenset().union(*roles.get((member, original[0]), {}).values())

        listed_registered = {}

        def registered_numbers(entry):
            """``(header row, issued readings, ordinal readings)`` of a registered row, None when unknown."""
            _, _, src, old_member, _, old_number, _ = entry
            if (src, old_member, old_number) in stored:
                return stored[src, old_member, old_number]
            row = old.get(src, {}).get((old_member, old_number))
            cells = _unmapped_cells(row, frozenset())
            return None if cells is None else (row[0], _issued_numbers(cells), _row_ordinals(cells))

        def registered_listed(entry):
            """Whether a registered row's own table region lists its number on another flow.

            Two rows of one region with equal facts and equal issued numbers
            (or none) were told apart by their row ordinal alone: the number
            names no single payment of that list, so no row of another file
            takes either flow, and such a row takes no flow of another file
            (ruling 2026-12-03, R1). Two rows equal cell for cell are one flow
            and list nothing. They stay pending for the user.
            """
            fid, prior, src, old_member, _, old_number, _ = entry
            if (src, old_member, old_number) not in listed_registered:
                own, found = registered_numbers(entry), False
                if own is not None and pending_kind(previous[src][2]) == "record":
                    # A record source holds two flows of one member under one
                    # number (or none) only for rows its member lists apart
                    # (by their ordinal, or occurrences of an evidence table):
                    # the number names no single payment there. Other members
                    # are other files.
                    for other in history.get(key, ()):
                        if (other[0] == fid or (other[2], other[3]) != (src, old_member)
                                or not _same_facts(prior, other[1])):
                            continue
                        theirs = registered_numbers(other)
                        if theirs is not None and theirs[1] == own[1]:
                            found = True
                            break
                elif own is not None and own[2]:
                    for other in history.get(key, ()):
                        if (other[0] == fid or (other[2], other[3]) != (src, old_member) or other[5] == old_number
                                or not _same_facts(prior, other[1])):
                            continue
                        theirs = registered_numbers(other)
                        if theirs is not None and theirs[0] == own[0] and theirs[1] == own[1]:
                            found = True
                            break
                listed_registered[src, old_member, old_number] = found
            return listed_registered[src, old_member, old_number]

        def by_original(entry):
            """Whether a registered row's source decides its duplicates by comparing originals."""
            return previous[entry[2]][2] in table.CSV_DIRECT_ORIGINAL_PROFILES | table.BANK_FEEDBACK39_WORKBOOK_PROFILES

        def archive_target(item, member, number, original, numbers, scope):
            """The first registered flow a record of this upload joins (B1), NUMBERS_UNKNOWN, or None.

            NUMBERS_UNKNOWN: a flow it would join but for a registered row
            whose numbers are unknown; the record is then held, never new.

            Every row of the flow reads as the record number for number, no row
            of it is listed (R1) or is another record of the same member, no
            institution is declared apart, no verified voucher holds it, and a
            time written otherwise shows no other differing cell. A registered
            copy of the same member bytes is that member: its own row is the
            record's copy, another of its rows a sibling record.
            """
            mapped_here = region_mapped(member, original)
            by_flow = defaultdict(list)
            unknown = False
            for entry in history.get(key, ()):
                by_flow[entry[0]].append(entry)
            for fid, entries in sorted(by_flow.items()):
                if (fid in vouchered or any(by_original(entry) for entry in entries)
                        or any(facts(item) != (importer._posting_key(entry[1]), entry[1].get("self_account") or "",
                                               entry[1].get("self_name") or "") for entry in entries)
                        or any(entry[4] == members.get(member) and entry[5] != number for entry in entries)
                        or any(_declared(scope) and _declared(scopes.get((entry[2], entry[3], entry[5])))
                               and scopes[entry[2], entry[3], entry[5]] != scope for entry in entries)):
                    continue
                found = [registered_numbers(entry) for entry in entries]
                if (all(numbers_read is None or vector_relation(numbers, numbers_read[1]) == "same"
                        for numbers_read in found)
                        and not any(registered_listed(entry) for entry in entries)
                        and not any((item.get("trade_time_original") or "") != (entry[1].get("trade_time_original") or "")
                                    and _respelled_differences(original, old.get(entry[2], {}).get((entry[3], entry[5])),
                                                               mapped_here)
                                    for entry in entries)):
                    if all(numbers_read is not None for numbers_read in found):
                        return fid
                    unknown = True
            return NUMBERS_UNKNOWN if unknown else None

        # A member of an archive is a file (review of 4720ea7, item 3): inside
        # one table region its rows meet as a standalone table's do. Rows that
        # read alike cell for cell are one payment (``member_twin``: row ->
        # the first such row); rows told apart by their ordinal alone are
        # listed (R1); rows whose other cells differ unexplained are held.
        # A member of event-ledger rows keeps each occurrence, as its
        # standalone evidence table does.
        member_twin, member_listed = {}, set()
        item_of = {item["_source_row"]: item for item, _, _, _ in present}

        from app import event_resolution

        def occurrence_row(pos):
            return not container or event_resolution.DETAIL_FIELD in plan["records"][pos - 1]["details"]

        if record_b1 and container:
            regions = defaultdict(list)
            for item, member, number, original in present:
                pos = item["_source_row"]
                if pos in held or pos in bound or not original or original[2] is None or occurrence_row(pos):
                    continue
                regions[member, original[0], facts(item)].append((pos, item, member, number, original))
            for rows_here in regions.values():
                rows_here.sort(key=lambda row: row[0])
                relations = {}
                for index, (pos, item, member, number, original) in enumerate(rows_here):
                    for peer_pos, _, _, _, other in rows_here:
                        if peer_pos != pos:
                            relations[pos, peer_pos] = _unmapped_relation(item, original, other, region_mapped(member, original))
                for pos, item, member, number, original in rows_here:
                    found = [(peer_pos, relations[pos, peer_pos]) for peer_pos, *_ in rows_here if peer_pos != pos]
                    unknown = next((relation for _, relation in found if relation is not None and relation[0] == "unknown"), None)
                    if unknown is not None:
                        cells = "、".join(f"R{number}C{column}「{name}」" for name, column in unknown[1][:8])
                        plan.setdefault("_card_conflict_notes", {})[pos] = (
                            f"同表另有规范字段相同的原行，未映射的原格{cells}原值不同，"
                            f"其区分作用未明，本行待核（{SOURCE_REFERENCE_POLICY}）。")
                        plan.setdefault(_REFERENCE_HOLDS, {})[pos] = True
                        held.add(pos)
                        continue
                    told = next((relation for _, relation in found if relation is not None), None)
                    if any(relation is not None and relation[0] == "ordinal" for _, relation in found):
                        member_listed.add(pos)
                    if told is not None:
                        cited = "、".join(f"R{number}C{column}「{name}」" for name, column in told[2][:8])
                        note = (f"同表另有规范字段相同的原行，未映射的原格{cited}所载"
                                + ("编号可能相同、无从证明，按各自原行分别登记并待核" if told[0] == "possible" else
                                   "编号相同、只差逐行编号，按各自原行分别登记并待核" if told[0] == "ordinal" else
                                   "编号不同，按各自原行分别登记") + f"（{SOURCE_REFERENCE_POLICY}）。")
                        details = plan["records"][pos - 1]["details"]
                        if note not in details.get("reason", ""):
                            details["reason"] = (details.get("reason", "") + " " + note).strip()
                for pos, item, member, number, original in rows_here:
                    if pos in held:
                        continue
                    twin = next((peer_pos for peer_pos, *_ in rows_here
                                 if peer_pos < pos and peer_pos not in held and relations[pos, peer_pos] is None), None)
                    if twin is not None:
                        member_twin[pos] = member_twin.get(twin, twin)

        # Records of this upload under equal facts and numbers (or none) meet
        # as rows of separate files would: one payment, joining a registered
        # flow they read as, unless listed (R1: rows of one region apart by
        # their ordinal, or occurrences of one evidence member). ``archive_alias``:
        # record -> the record it is written with; ``archive_join``: record -> flow.
        archive_listed, archive_alias, archive_join = set(), {}, {}
        if record_b1:
            alike = defaultdict(list)
            by_key, by_row = {}, {}
            for entry in history.get(key, ()):
                if (record_key := journal.get((entry[2], entry[3], entry[5]))) is not None:
                    # The writer's choice: the archive profile of precedence first.
                    ranked = (rank.get(entry[2], len(precedence)), entry[0])
                    by_key[record_key] = min(by_key.get(record_key, ranked), ranked)
                by_row.setdefault((entry[4], entry[5], raw_scopes.get((entry[2], entry[3], entry[5]), "")), (0, entry[0]))

            def written_again(item, member, number):
                """``(rank, flow)`` a record of these bytes is registered on, or None:
                an archive's by its record key, an evidence source's by its
                occurrence (the same member and row under the same scope)."""
                return (by_row.get((members.get(member), number, item.get("_occurrence_scope") or "")) if evidence
                        else by_key.get(item.get("_record_key")))

            for item, member, number, original in present:
                pos = item["_source_row"]
                cells = _unmapped_cells(original, region_mapped(member, original)) if original else None
                if (cells is None or pos in held or pos in bound or pos in member_twin
                        or table.VERIFIED_REFERENCE_OCCURRENCE in plan["records"][pos - 1]["details"]):
                    continue
                scope = item.get("_occurrence_scope")
                alike[facts(item), tuple(sorted(_issued_numbers(cells).items())), scope if _declared(scope) else None].append(
                    (pos, item, member, number, original, _issued_numbers(cells), scope))
            for records in alike.values():
                per_member = Counter(record[2] for record in records if occurrence_row(record[0]))
                archive_listed.update(record[0] for record in records
                                      if record[0] in member_listed or occurrence_row(record[0]) and per_member[record[2]] > 1)
                # A record uploaded again keeps the flow the writer replays it
                # onto. With another record of its class in this upload it is
                # named here: the writer reuses a flow once per upload, and two
                # records of one class may share it. New records of the class
                # join that flow.
                again = {record[0]: found for record in records
                         if record[0] not in archive_listed
                         and (found := written_again(record[1], record[2], record[3])) is not None}
                free = sorted((record for record in records
                               if record[0] not in archive_listed and record[0] not in replays and record[0] not in again),
                              key=lambda record: record[0])
                if len(again) + len(free) > 1:
                    archive_join.update((pos, found[1]) for pos, found in again.items())
                if not free:
                    continue
                leader = free[0]
                for record in free[1:]:
                    archive_alias[record[0]] = leader[1]
                target = min(again.values())[1] if again else archive_target(*leader[1:])
                if target is NUMBERS_UNKNOWN:
                    # A registered copy whose original no longer decodes is
                    # named as such; one cleaned without number cells is
                    # missing its number evidence.
                    unread = any(entry[3] in unreadable_old.get(entry[2], ()) for entry in history.get(key, ()))
                    for record in free:
                        held.add(record[0])
                        hold_reasons[record[0]] = UNREADABLE_REASON if unread else NUMBER_UNKNOWN_REASON
                elif target is not None:
                    archive_join.update((record[0], target) for record in free)
            # A row one with an earlier row of its member goes where that row
            # goes. A row registered before keeps the flow it is registered on
            # (history is not rewritten): both rows are then named.
            place = {item["_source_row"]: (item, member, number) for item, member, number, _ in present}
            for pos, twin in member_twin.items():
                mine = written_again(*place[pos])
                if mine is not None:
                    archive_join[pos] = mine[1]
                    if (theirs := written_again(*place[twin])) is not None:
                        archive_join[twin] = theirs[1]
                    continue
                archive_alias[pos] = archive_alias.get(twin, item_of[twin])
                if twin in archive_join:
                    archive_join[pos] = archive_join[twin]

        for item, member, number, original in present:
            pos=item["_source_row"]
            if pos in held:
                continue
            anchor=membership.get(pos)
            identity = importer._posting_key(item)
            scope = item.get("_occurrence_scope")
            verified = table.VERIFIED_REFERENCE_OCCURRENCE in plan["records"][pos - 1]["details"]
            mapped = frozenset().union(*roles.get((member, original[0]), {}).values()) if original else frozenset()
            for peer, peer_member, _, other in () if pos in bound or container and pos in replays else present:
                unreadable_member = archived and (original is None or other is None)
                # A standalone table folds fact-equal rows of one region. The
                # cells no field reads may still tell the two rows apart.
                relation = (_unmapped_relation(item, original, other, mapped)
                            if folding and peer is not item and original and other and member == peer_member
                            and original[0] == other[0] and facts(item) == facts(peer) else None)
                if (peer is item or anchor is not None and membership.get(peer["_source_row"])==anchor
                        or (relation is None and not compare_originals and not unreadable_member
                            and not _alternate(original, other))
                        or _distinct(item, original, peer, other)):
                    continue
                # Two complete rows in one actual table may have separate
                # description values. Reusing the normalized summary may not
                # fold them if that presentation made their keys identical.
                if (original and other and member == peer_member and original[0] == other[0]
                        and original[2] is not None and other[2] is not None
                        # An explicitly different source book is a distinct
                        # ledger observation, even when one transfer is possible.
                        and (not bank_workbook or original[2] == other[2]
                             or item["self_account"] != peer["self_account"])
                        # ZIP keeps different physical records by key. It
                        # cannot consume the standalone same-row fold.
                        and (not archived or original[2] != other[2])
                        and (original[2] == other[2]) == (identity == facts(peer)[0])):
                    continue
                # Institutions declared apart keep separate books; verified
                # independent vouchers are kept or folded by their own proof.
                if (evidence and _declared(scope) and _declared(peer.get("_occurrence_scope"))
                        and scope != peer["_occurrence_scope"]
                        or verified and table.VERIFIED_REFERENCE_OCCURRENCE in plan["records"][peer["_source_row"] - 1]["details"]):
                    continue
                # A differing issued number or row ordinal outweighs one
                # running balance: the movements between the rows may have
                # restored it.
                if relation is not None and relation[0] in ("distinct", "possible", "ordinal"):
                    separated(pos, relation[1], relation[2], "同表",
                              basis=relation[0] if relation[0] in PENDING_BASES else None,
                              pending=not (verified or table.VERIFIED_REFERENCE_OCCURRENCE
                                           in plan["records"][peer["_source_row"] - 1]["details"]))
                    continue
                if relation is None and facts(item) == facts(peer) and _one_posting(
                        item, peer, original, other,
                        bool(original and other and member == peer_member and original[0] == other[0]),
                        evidence, container, lambda: twins(item, member)):
                    continue
                if relation is not None:
                    cells = "、".join(f"R{number}C{column}「{name}」" for name, column in relation[1][:8])
                    plan.setdefault("_card_conflict_notes", {})[pos] = (
                        f"同表另有规范字段相同的原行，未映射的原格{cells}原值不同，"
                        f"其区分作用未明，本行待核（{SOURCE_REFERENCE_POLICY}）。")
                if relation is not None:
                    plan.setdefault(_REFERENCE_HOLDS, {})[pos] = True
                if member != peer_member and member_order.get(member, 0) < member_order.get(peer_member, 0):
                    # Two members of one upload meet as two uploads would: the
                    # earlier member stands, the later one is judged (F74).
                    continue
                if unreadable_member and (member in unreadable_here or peer_member in unreadable_here):
                    hold_reasons[pos] = UNREADABLE_REASON
                held.add(item["_source_row"])
                separate.pop(pos, None)
                break
            if item["_source_row"] in held:
                continue
            own = (identity, item.get("self_account") or "", item.get("self_name") or "")
            own_cells = _unmapped_cells(original, mapped) if folding and original else None
            if own_cells is not None and pos not in bound:
                # B1 (ruling 2026-12-03): the row joins a registered flow of its
                # facts only when it reads as every row of that flow, number for
                # number, a heading one row lacks or leaves blank included;
                # otherwise it is a flow of its own. Same bytes replay their row.
                own_numbers = _issued_numbers(own_cells)
                flows = defaultdict(list)
                for entry in history.get(key, ()):
                    if own == (importer._posting_key(entry[1]), entry[1].get("self_account") or "",
                               entry[1].get("self_name") or ""):
                        flows[entry[0]].append(entry)
                # A flow a source read through its originals holds is decided
                # by comparing originals below, as that source decides it when
                # it comes second (review of 4720ea7, item 2).
                for fid in [fid for fid, entries in flows.items() if any(by_original(entry) for entry in entries)]:
                    del flows[fid]
                own_bytes = (members.get(member), number)

                def state(entries):
                    """How this row reads against one registered flow; None when only rows of
                    these bytes, decided again by this upload, hold that flow."""
                    found = set()
                    for entry in entries:
                        if entry[4] == own_bytes[0]:
                            continue
                        numbers = registered_numbers(entry)
                        found.add("unknown" if numbers is None else vector_relation(own_numbers, numbers[1]))
                    if not found:
                        return None
                    if "distinct" in found:
                        return "distinct"
                    if "unknown" in found:
                        return "unknown"
                    if "possible" in found:
                        return "possible"
                    if pos in listed or any(registered_listed(entry) for entry in entries
                                            if (entry[4], entry[5]) != own_bytes):
                        return "r1"
                    return "same"

                replay = replays.get(pos)
                if (replay is not None and replay not in created.get(own_bytes, ())
                        and state(flows.get(replay, ())) not in (None, "same")):
                    # The row was folded into a flow another row wrote, under a
                    # former rule: it keeps that flow only while it reads as
                    # every other row of it (``correct_former_folds``).
                    del replays[pos]
                    replay = None
                # A time written with T on one row and a space on the other
                # is one reading only for a copy: when the numbers read alike
                # but any other cell both tables name differs (a row ordinal
                # included), neither reuse nor a new posting is proved.
                for entry in (entry for entries in flows.values() for entry in entries):
                    if (entry[4], entry[5]) == own_bytes or entry[0] == replay:
                        continue
                    numbers = registered_numbers(entry)
                    if numbers is not None and vector_relation(own_numbers, numbers[1]) != "same":
                        continue
                    if ((item.get("trade_time_original") or "") != (entry[1].get("trade_time_original") or "")
                            and (cells := _respelled_differences(
                                original, old.get(entry[2], {}).get((entry[3], entry[5])), mapped))):
                        plan.setdefault("_card_conflict_notes", {})[pos] = (
                            f"本案已登记来源有规范字段相同、仅时间写法不同的原行，同名原格{'、'.join(cells[:8])}原值不同，"
                            f"无法认定为同一行的另存，本行待核（{SOURCE_REFERENCE_POLICY}）。")
                        plan.setdefault(_REFERENCE_HOLDS, {})[pos] = True
                        held.add(pos)
                        break
                if pos in held:
                    continue
                states = {fid: found for fid, entries in flows.items() if fid != replay
                          and (found := state(entries)) is not None}
                numbers = (own_numbers, _row_ordinals(own_cells))
                joinable = sorted(fid for fid, found in states.items() if found == "same")
                if replay is not None or joinable:
                    # Its replayed flow, else the first flow it reads as row
                    # for row. A row this upload keeps apart from another
                    # takes it under its numbers' token, below. With one
                    # registered flow of these facts the writer's own fold
                    # reaches it, so a preview of bytes uploaded again stays
                    # the pure parse it was (import_preview_cache).
                    if pos not in separate and len(flows) > 1:
                        plan.setdefault("_card_existing_postings", {})[pos] = replay if replay is not None else joinable[0]
                    elif replay is None:
                        numbered_flows[pos] = joinable
                elif "unknown" in states.values():
                    if pos in separate or own_numbers:
                        # A registered row of these facts whose numbers can no
                        # longer be read: neither a copy nor a payment is proved.
                        plan.setdefault("_card_conflict_notes", {})[pos] = (
                            f"本案已登记的可比原行无法回读编号，无法核对是否同一笔，本行待核（{SOURCE_REFERENCE_POLICY}）。")
                        plan.setdefault(_REFERENCE_HOLDS, {})[pos] = True
                        held.add(pos)
                        separate.pop(pos, None)
                        continue
                elif states:
                    basis = ("possible" if "possible" in states.values() else
                             "r1" if "r1" in states.values() else None)
                    # Pending (the dot) only beside a registered row a pending
                    # pair may join, and never for a verified voucher (M4): the
                    # note says what the analysis shows (review item 4).
                    pending = not verified and any(
                        found in ("possible", "r1") and any((entry[2], entry[3], entry[5]) in pending_rows
                                                            for entry in flows[fid] if entry[4] != own_bytes[0])
                        for fid, found in states.items())
                    cited = [(name, own_cells[name][0] + 1) for name in sorted(own_numbers)] or [
                        (name, own_cells[name][0] + 1) for name in sorted(own_cells) if name in _ROW_ORDINAL]
                    cells = "、".join(f"R{number}C{column}「{name}」" for name, column in cited[:8]) or "（无编号）"
                    separated(pos, numbers, cited, "本案已登记来源", basis=basis, pending=pending, note=None if basis is None else (
                        f"本案已登记来源另有规范字段相同的原行，原格{cells}"
                        + ("所载编号与其可能相同、无从证明" if basis == "possible" else
                           "所载编号在那份清单或压缩包里重列于几行、不指向唯一一笔")
                        + ("，本行按原行另行登记并待核" if pending else
                           "，本行按原行另行登记；本行载有已核凭证，不作同侧待核" if verified else
                           "，本行按原行另行登记；那条记录的来源不参与同侧待核")
                        + f"（{SOURCE_REFERENCE_POLICY}）。"))
            if pos in archive_join:
                plan.setdefault("_card_existing_postings", {})[pos] = archive_join[pos]
            if pos in archive_alias:
                leader = archive_alias[pos]
                plan.setdefault("_card_posting_keys", {})[pos] = (
                    leader["_record_key"], leader.get("_occurrence_key"), leader.get("_occurrence_scope"), leader["_source_row"])
            for fid, prior, src, old_member, sha, old_number, alternate in history.get(key, ()):
                # Only exact already-linked physical positions can establish a
                # prior flow for the proved pair. Compare all other competitors.
                known=registered.get(anchor)
                if known and (old_member,sha)==known[:2] and old_number in known[2] and fid==known[3]:
                    continue
                # The same bytes registered through any carrier, and for an
                # archive the other sources of the flow it replays.
                if (pos in replays and (sha == members.get(member) or container and fid == replays[pos])
                        or pos in bound and (sha == members.get(member) or fid == bound[pos])):
                    continue
                # The same rows under another declared institution are that
                # institution's own book, neither a copy nor a support.
                if evidence and _declared(scope) and scopes.get((src, old_member, old_number), scope) != scope:
                    continue
                other = old.get(src,{}).get((old_member,old_number))
                if (other is None and not archived and original is not None and original[4]
                        and pos not in separate and identity == importer._posting_key(prior)):
                    # The registered original is gone (cleaned, or a case
                    # restored from a package): its stored number cells stand
                    # in for it. A row stating the same issued numbers is the
                    # same row; with none stored, nothing tells (F74).
                    if (src, old_member, old_number) not in stored:
                        held.add(item["_source_row"])
                        hold_reasons[item["_source_row"]] = NUMBER_UNKNOWN_REASON
                        decided.add(item["_source_row"])
                        break
                    own_cells = _unmapped_cells(original, mapped)
                    if own_cells is not None and _issued_numbers(own_cells) == stored[src, old_member, old_number][1]:
                        continue
                if pos in separate and own == (
                        importer._posting_key(prior), prior.get("self_account") or "", prior.get("self_name") or ""):
                    # Decided above, flow by flow (B1, R1).
                    continue
                unavailable = (archived and original is None) or (other is None and original and original[4])
                prior_needs_original = previous[src][2] in table.CSV_DIRECT_ORIGINAL_PROFILES | table.BANK_FEEDBACK39_WORKBOOK_PROFILES
                if (not compare_originals and not prior_needs_original and not alternate and not unavailable
                        and not _alternate(original, other)):
                    continue
                if _distinct(item,original,prior,other):
                    continue
                if identity == importer._posting_key(prior) and (
                        (member, members.get(member), number) == (old_member,sha,old_number)
                        or not archived and original and other and member == old_member and original[0] == other[0]
                           and original[2] is not None and original[2] == other[2]):
                    continue
                held.add(item["_source_row"])
                contested[item["_source_row"]]=(item,original,key,number)
                break
        # A flow folded before this rule may carry several issued numbers; it
        # stays with one of them. First with the row that wrote it, replayed
        # from the same bytes: another file stating a sibling row's number
        # must not take it, or the former link of that row could not follow
        # the row to its restored flow (``correct_former_folds``). Then by the
        # numbers registered rows of other bytes state, then by replay.
        # Rows of one canonical spelling of their numbers and ordinals are one
        # posting and share one token.
        tokens = {}
        for pos in separate:
            item, member, original = located[pos]
            cells = _unmapped_cells(original, region_mapped(member, original)) or {}
            # Row ordinals tell rows apart only within their own list.
            tokens[pos] = _reference_token([_issued_numbers(cells), _row_ordinals(cells) if pos in listed else {}])
        for pos in sorted(separate):
            record = plan["records"][pos - 1]
            if (pos not in held and replays.get(pos) is not None
                    and replays[pos] in created.get((members.get(record["member_path"]), record["source_row"]), ())):
                claimed.setdefault(replays[pos], tokens[pos])
        # A listed row uploaded again from the same bytes keeps the flow its
        # physical row is registered on before a row of another file under
        # the same ordinal can lead a sibling row to it.
        for pos in sorted(separate):
            if (pos in listed and pos not in held and pos in replays
                    and claimed.setdefault(replays[pos], tokens[pos]) == tokens[pos]):
                links[pos] = replays[pos]
        for pos in sorted(separate):
            token = tokens[pos]
            if pos in held or pos in listed and pos in links:
                continue
            for fid in sorted(set(numbered_flows.get(pos, ()))):
                if claimed.setdefault(fid, token) == token:
                    links.setdefault(pos, fid)
                    # A listed row takes one flow; the others of its number
                    # remain for the other rows of that number.
                    if pos in listed:
                        break
        # A listed row takes no flow of another file (R1); one whose own
        # replayed flow another row of this upload took takes the flow of its
        # token, else it adds a payment.
        owners = {}
        for fid, token in claimed.items():
            owners.setdefault(token, fid)
        for pos in sorted(separate):
            # A row whose own replayed flow another row took looks for a free one.
            if (pos not in listed or pos in held or pos in links
                    or pos in replays and claimed.get(replays[pos], tokens[pos]) == tokens[pos]):
                continue
            token = tokens[pos]
            fid = owners.get(token)
            if fid is not None:
                claimed.setdefault(fid, token)
                owners.setdefault(token, fid)
                links[pos] = fid
        for pos in sorted(separate):
            if pos in held:
                continue
            token = tokens[pos]
            fid = links.get(pos, replays.get(pos))
            if fid is not None and claimed.setdefault(fid, token) == token:
                plan.setdefault("_card_existing_postings", {})[pos] = fid
            # The writer keeps one flow per issued number of these facts.
            plan.setdefault("_card_posting_keys", {})[pos] = (DISTINCT_REFERENCE, token, None, pos)
            details = plan["records"][pos - 1]["details"]
            note = plan.get("_source_reference_notes", {}).get(pos)
            if note and note not in details.get("reason", ""):
                details["reason"] = (details.get("reason", "") + " " + note).strip()
        for pos,(item,original,key,number) in contested.items():
            fid,reason=support_decision(item,original,history.get(key,()),old,incoming[key],read_only[key])
            if fid is not None:
                # Unique or repeated, an identifier is released only when its
                # rows correspond one to one across both originals.
                _, region, column, literal = original[8], *original[9]
                groups.setdefault((id(region), column, literal), (region, column, literal, []))[3].append(
                    (pos, fid, number, history.get(key,())))
            elif reason == "short_reference":
                plan.setdefault("_card_conflict_notes",{})[pos]=SHORT_REFERENCE_NOTE
        for anchor,entries in established.items():
            eligible=[item for item,_,_,_ in entries if item["_source_row"] in authorized and item["_source_row"] not in held]
            if not eligible:
                continue
            leader=min(eligible,key=lambda item:item["_source_row"])
            for item in eligible:
                if anchor in registered:
                    plan.setdefault("_card_existing_postings",{})[item["_source_row"]]=registered[anchor][3]
                if archived and len(eligible)>1:
                    plan.setdefault("_card_posting_keys",{})[item["_source_row"]]=(
                        leader["_record_key"],leader.get("_occurrence_key"),leader.get("_occurrence_scope"),leader["_source_row"])
    for region, column, literal, members in groups.values():
        if _group_bijection(region, column, literal, members, old):
            for pos, fid, _, _ in members:
                _support(plan, held, pos, fid)
    # A row held because the original it met no longer decodes (a registered
    # source's row, or this upload's own member) says so (F74); a row held for
    # any other reason keeps its own code.
    for key, items in incoming.items():
        against = any(entry[3] in unreadable_old.get(entry[2], ())
                      and old.get(entry[2], {}).get((entry[3], entry[5])) is None for entry in history.get(key, ()))
        for item in items:
            pos = item["_source_row"]
            record = plan["records"][pos - 1]
            own = (record["member_path"] in unreadable_here
                   and actual.get((record["member_path"], record["source_row"])) is None)
            if pos in held and pos not in hold_reasons and pos not in decided and (against or own):
                hold_reasons[pos] = UNREADABLE_REASON
    if hold_reasons:
        plan[HOLD_REASONS] = hold_reasons
    return held


def record_number_cells(case, source_id, plan):
    """Store, inside the import transaction, what ``held_rows`` read and decided.

    The number cells of this upload go under ``source_id``, those of
    registered rows under their own source; a row already stored keeps its
    cells (copies of one original). Members read whole are marked complete.
    """
    found = plan.get(NUMBER_CELLS) or {}
    values = [(src or source_id, path, number, header, width, column, heading, literal, kind)
              for (src, path, number), (header, width, cells) in sorted(
                  ((tuple(json.loads(key)), value) for key, value in found.items()),
                  key=lambda item: (item[0][0] or "", *item[0][1:]))
              for column, heading, literal, kind in cells]
    if values:
        db.x("""insert or ignore into source_number_cells(case_id,source_id,member_path,source_row,header_row,header_width,
                    column_index,heading,literal,kind)
                select ?,unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::bigint[]),
                    unnest(?::integer[]),unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::varchar[])""",
             [case, *map(list, zip(*values))])
    complete = sorted(plan.get(NUMBER_MEMBERS) or ())
    if complete:
        db.x("""insert or ignore into source_number_members(case_id,source_id,member_path)
                select ?,?,unnest(?::varchar[])""", [case, source_id, complete])
    return len(values)


def correct_former_folds(case, source_id, positions):
    """Let a former fold's link of a separated row follow that row to its own flow.

    Before the unmapped-cell rule, rows of one table told apart only by an
    issued number or a row ordinal were folded into one flow: the later rows
    were linked to the first row's flow as duplicates. Importing those
    original bytes again separates them (``positions`` of ``source_id``,
    written under ``importer.DISTINCT_REFERENCE``), so a separated row gets
    its own flow while its former link still supports the first one;
    withdrawing the new import would then drop that row's payment again.

    A former link moves to the row's current flow only when it is the
    duplicate link of an active source with the same original (digest and
    size), the same member path and member digest, the same physical row and
    the same recorded facts (``flow_sha256``), the two flows name the same own
    account, each side names that physical row once, and the former flow
    keeps another active link. Runs inside the import transaction; the
    former receipt and record are not changed. Returns the moved links.
    """
    if not positions:
        return []
    found = db.q_raw("""
        with incoming as (
          select n.flow_id,n.source_row record_no,r.member_path,r.source_row,m.sha256 member_sha,s.sha256,s.size_bytes,
                 json_extract_string(r.details_json,'$.flow_sha256') facts
          from flow_sources n
          join import_records r on r.case_id=n.case_id and r.source_id=n.source_id and r.record_no=n.source_row
          join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
          join import_sources s on s.case_id=n.case_id and s.source_id=n.source_id
          where n.case_id=? and n.source_id=? and n.source_row in (select unnest(?::bigint[]))
        )
        select o.source_id,o.source_row record_no,o.flow_id from_flow,i.record_no incoming,i.flow_id to_flow,
               i.member_path,i.source_row
        from incoming i
        join import_sources s on s.case_id=? and s.source_id<>? and s.sha256=i.sha256 and s.size_bytes=i.size_bytes
        join import_source_operations op on op.case_id=s.case_id and op.source_id=s.source_id and op.active
        join import_members m on m.case_id=s.case_id and m.source_id=s.source_id and m.member_path=i.member_path
          and m.sha256=i.member_sha
        join import_records r on r.case_id=m.case_id and r.source_id=m.source_id and r.member_path=m.member_path
          and r.source_row=i.source_row
        join flow_sources o on o.case_id=r.case_id and o.source_id=r.source_id and o.source_row=r.record_no
        join flows former on former.case_id=o.case_id and former.id=o.flow_id
        join flows current on current.case_id=o.case_id and current.id=i.flow_id
        where r.disposition='duplicate' and o.disposition='duplicate' and o.flow_id<>i.flow_id
          and i.facts is not null and json_extract_string(r.details_json,'$.flow_sha256')=i.facts
          and coalesce(former.self_account,'')=coalesce(current.self_account,'')
          and coalesce(former.self_name,'')=coalesce(current.self_name,'')
        order by o.source_id,o.source_row""", [case, source_id, sorted(positions), case, source_id])
    incoming, former = defaultdict(set), Counter()
    for item in found:
        incoming[item["member_path"], item["source_row"]].add(item["incoming"])
        former[item["source_id"], item["member_path"], item["source_row"]] += 1
    moves = [item for item in found if len(incoming[item["member_path"], item["source_row"]]) == 1
             and former[item["source_id"], item["member_path"], item["source_row"]] == 1]
    if not moves:
        return []
    moving = {(item["source_id"], item["record_no"]) for item in moves}
    support = defaultdict(set)
    for link in db.q_raw("""select f.flow_id,f.source_id,f.source_row from flow_sources f
            join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
            where f.case_id=? and f.flow_id in (select unnest(?::bigint[]))""",
                         [case, sorted({item["from_flow"] for item in moves})]):
        support[link["flow_id"]].add((link["source_id"], link["source_row"]))
    moves = [item for item in moves if support[item["from_flow"]] - moving]
    for item in moves:
        db.x("update flow_sources set flow_id=? where case_id=? and source_id=? and source_row=?",
             [item["to_flow"], case, item["source_id"], item["record_no"]])
    return [{"source_id": item["source_id"], "record_no": item["record_no"], "member_path": item["member_path"],
             "source_row": item["source_row"], "from_flow_id": str(item["from_flow"]), "to_flow_id": str(item["to_flow"])}
            for item in moves]


# A record whose own account came from the mapped own-account column.
_MAPPED_OWNER = "mapped_self_account"


def _cell(original, heading):
    """The text under the one column of a readable original row named ``heading``, or None."""
    if not original or original[2] is None or not isinstance(heading, str) or not heading:
        return None
    headings, literals = original[2]
    columns = [index for index, name in enumerate(headings) if name == heading]
    if len(columns) != 1:
        return None
    literal = literals[columns[0]]
    return literal.strip() if isinstance(literal, str) else ""


def _stated_owner(original, mapping, column=None):
    """The ``(account, name)`` a registered original row states as its own, ``""`` for none, None when unknown.

    ``column`` is the heading the row's record names as the source of its
    own account (a card column when the account cell was blank); otherwise
    the mapped own-account heading is read. Only a unique column of that name
    counts. A row whose mapping names no own column, or whose own cell is
    blank, states no own account.
    """
    if not isinstance(mapping, dict):
        return None
    heading = mapping.get("self_account") if column in (None, "", _MAPPED_OWNER) else column
    if not heading:
        return ""
    account = _cell(original, heading)
    if not account:
        return account
    return account, _cell(original, mapping.get("self_name")) or ""


def _recorded_owner(details):
    """The own account a record's source ledger evidence keeps, or None without one.

    This is the field a case package compares with the flow it names.
    """
    encoded = details.get(SOURCE_LEDGER_FIELD) if isinstance(details, dict) else None
    if not isinstance(encoded, str):
        return None
    row = json.loads(encoded)["row"]
    if not isinstance(row.get("self_account"), str) or not row["self_account"]:
        raise ValueError("source ledger evidence names no own account")
    return row["self_account"], row.get("self_name") if isinstance(row.get("self_name"), str) else ""


def reattribute_withdrawn_ledgers(case, batch, snapshot):
    """Recheck the own account of flows that outlive the source row that wrote it.

    The withdrawal (``imports._withdraw_batch``) calls this inside its
    transaction, before the batch's links are removed. It reads every flow a
    withdrawn row created that another active source still supports: the
    same ledger exported twice, a two-ended table, or (stored before each
    ledger kept its own observation) the other ledger of the same transfer.

    Each remaining record first speaks for itself: the own account in its
    source ledger evidence (the field a case package checks), else the cell
    its record names as the source of its own account (the mapped own
    column, or the card column the importer fell back to), read again from
    the retained original. A record that maps no own account, or whose own
    cell is blank, states none.

    - ``kept``: the same member bytes and physical row remain, any remaining
      record states the flow's own account, or nothing can be read. An
      original that is not retained, a record without evidence, or a read
      error never clears an own account; a read error is recorded as a
      value-free diagnostic.
    - ``reattributed``: every remaining record is known and those that state
      an own account all state the flow's other endpoint.
    - ``pending``: no remaining record states the flow's own account, and the
      records state different own accounts or one that is not an endpoint of
      the flow. The own account and name are cleared; the amount, endpoints
      and remaining sources stay.

    ``flows.self_account`` and ``self_name`` are overwritten and the former
    values are not kept; the withdrawal cannot be undone, and importing the
    withdrawn source again books its row as its own ledger's observation
    instead of restoring this flow's own account.
    Returns ``{flow id: "kept" | "reattributed" | "pending"}``.
    """
    cursor = db.con().execute("""
        with gone as (
          select source_id from import_source_operations where case_id=? and batch_id=?
        ), links as (
          select fs.flow_id,fs.source_id,fs.source_row record_no,fs.disposition,
                 fs.source_id in (select source_id from gone) withdrawn
          from flow_sources fs
          join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
          where fs.case_id=? and fs.flow_id in (select flow_id from flow_sources
            where case_id=? and disposition='imported' and source_id in (select source_id from gone))
        ), shared as (
          select flow_id from links group by flow_id
          having bool_or(withdrawn and disposition='imported') and bool_or(not withdrawn)
             and not bool_or(not withdrawn and disposition='imported')
        )
        select l.flow_id,l.source_id,l.withdrawn,l.disposition,r.member_path,r.source_row,m.sha256,r.details_json,
               s.mapping_json,s.parser_version,s.sha256 source_sha256,s.size_bytes,
               f.self_account,f.self_name,f.payer_account,f.payer_name,f.payee_account,f.payee_name
        from links l join shared using(flow_id)
        join flows f on f.case_id=? and f.id=l.flow_id
        join import_sources s on s.case_id=f.case_id and s.source_id=l.source_id
        left join import_records r on r.case_id=f.case_id and r.source_id=l.source_id and r.record_no=l.record_no
        left join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        where coalesce(f.self_account,'')<>''
        order by l.flow_id,l.source_id,l.record_no""", [case, batch, case, case, case])
    flows, sources, stated = {}, {}, {}
    for (fid, src, withdrawn, disposition, member, number, sha, details, mapping, profile, source_sha, size,
         own, own_name, payer, payer_name, payee, payee_name) in cursor.fetchall():
        entry = flows.setdefault(fid, {"own": own, "sides": {payer or "": payer_name or "", payee or "": payee_name or ""},
                                       "created": set(), "remaining": []})
        if withdrawn:
            if disposition == "imported" and sha:
                entry["created"].add((sha, number))
            continue
        entry["remaining"].append((src, member, number, sha))
        try:
            details = json.loads(details) if details else {}
            recorded = _recorded_owner(details)
        except (ValueError, KeyError, TypeError) as error:
            _recheck_failed(src, error)
            continue
        if recorded is not None:
            stated[src, member, number] = recorded
            continue
        members, positions, columns, _ = sources.setdefault(src, ({}, defaultdict(set), {}, (profile, mapping, source_sha, size)))
        if member is not None:
            members[member] = sha
            positions[member].add(number)
            columns[member, number] = details.get("source_account_column")
    checked = {fid: entry for fid, entry in flows.items()
               if not any((sha, number) in entry["created"] for _, _, number, sha in entry["remaining"])}
    decisions = {fid: "kept" for fid in flows.keys() - checked.keys()}
    for src in sorted({src for entry in checked.values() for src, _, _, _ in entry["remaining"]} & sources.keys()):
        members, positions, columns, (profile, mapping, source_sha, size) = sources[src]
        # A retained original of this registered source, whatever its session stage.
        saved = db.q_raw("""select * from import_sessions where case_id=? and import_id=? and sha256=? and size_bytes=?
            and source_state='retained' and result_json is not null""", [case, src, source_sha, size])
        if not saved:
            continue
        receipt = json.loads(saved[0]["result_json"] or "{}")
        documents = {d["member_path"]: d for d in (receipt.get("table_summary") or {}).get("documents", ())}
        try:
            fallback = json.loads(mapping or "{}")
        except ValueError:
            fallback = {}
        try:
            rows = _original_rows(saved[0], members, documents, positions, profile, snapshot, raising=True,
                                  merged=source_merged_columns(case, src))
        except Exception as error:
            _recheck_failed(src, error)
            continue
        for (member, number), original in rows.items():
            owner = _stated_owner(original, (documents.get(member) or {}).get("mapping") or fallback,
                                  columns.get((member, number)))
            if owner is not None:
                stated[src, member, number] = owner
    for fid, entry in sorted(checked.items()):
        known = [stated.get((src, member, number)) for src, member, number, _ in entry["remaining"]]
        owners = {owner[0] for owner in known if owner}
        if entry["own"] in owners:
            # One remaining record states the flow's own account: clearing it
            # cannot be undone, so the flow keeps it.
            decisions[fid] = "kept"
        elif len(owners) > 1 or owners and next(iter(owners)) not in entry["sides"]:
            db.x("update flows set self_account='',self_name='' where case_id=? and id=?", [case, fid])
            decisions[fid] = "pending"
        elif owners and None not in known:
            account = next(iter(owners))
            names = {owner[1] for owner in known if owner and owner[1]}
            name = names.pop() if len(names) == 1 else entry["sides"][account]
            db.x("update flows set self_account=?,self_name=? where case_id=? and id=?", [account, name, case, fid])
            decisions[fid] = "reattributed"
        else:
            decisions[fid] = "kept"
    return decisions


def _recheck_failed(source_id, error):
    from app import diagnostics
    diagnostics.record("withdraw_ledger_recheck_failed", error=error, import_id=source_id)
