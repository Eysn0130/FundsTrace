"""Separate a comparable registered posting from evidence of its original row."""
from bisect import bisect_right
from collections import Counter, defaultdict
from decimal import Decimal
from contextlib import nullcontext
from functools import lru_cache, partial
import hashlib
import json
import re
import unicodedata
from pathlib import PurePosixPath
from typing import NamedTuple
from zipfile import BadZipFile

from app import balance_chain, bank_posting_pairs, db, evidence_resolution, import_originals, importer, same_ledger_repeat, table_archive, table_import as table
from app.source_ledger import FIELD as SOURCE_LEDGER_FIELD
from app.table_cancellation_links import ordinary_csv_member
from .cases import ServiceError


HOLD = "_description_overlap_holds"
BASIS = "同案可比原行的来源范围仍待核"
SUPPORT_NOTE = ("同案已有同一账面观察。本行原格与已登记来源逐栏一致，原号在本表区唯一且未被其他原格引用，"
                "作为该观察的另一独立来源，不新增资金。")
# A member byte-identical to a registered source, or to another member of the
# same upload, under another path: the same original uploaded again (Codex
# recheck of 99d0198, item 3). Its rows replay their physical rows and say so.
COPY_NOTE = "本行所在文件与已登记来源或本次上传的另一成员字节相同，是同一原件再上传：按物理行复用那一行的流水，不新增资金。"
# The same physical row of the same bytes registered through an entry that
# reads it otherwise (F62): never a second payment, held until one reading.
SAME_ORIGINAL_NOTE = ("本行与已登记来源的同一物理行字节相同，是同一原件经另一入口再上传；两个入口对它的读法不同（F62），"
                      "不能记为那一行的重复，暂不新增资金，待核。")
_TABLE_SUFFIXES = {".csv", ".tsv", ".txt", ".xls", ".xlsx"}
SUFFIXES = _TABLE_SUFFIXES | import_originals.ARCHIVE_SUFFIXES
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


def historical_additions(row, stored):
    """The only extra facts a v1-v3 physical replay may leave unadopted (F75).

    The original account, reference, instant and its recorded clock spelling
    must agree. A different value of a filled field is never an addition.
    """
    if (row.get("self_account") or "") != (stored.get("self_account") or ""):
        return {}
    extra = {field: "" for field in ("payer_name", "payee_name", "payer_bank", "payee_bank", "summary", "self_name")
             if row.get(field) and not stored.get(field)}
    if row.get("balance") is not None and stored.get("balance") is None:
        extra["balance"] = None
    if "self_name" in extra and not any(
            row.get("self_account") and row["self_account"] == row.get(side + "_account")
            and row["self_name"] == row.get(side + "_name") for side in ("payer", "payee")):
        return {}
    if not extra:
        return {}
    old = {**row, **extra}
    if (importer._row_key(old, default_currency="CNY") != importer._row_key(stored)
            or (old.get("self_name") or "") != (stored.get("self_name") or "")):
        return {}
    return extra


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
    # Only the structure reading decodes otherwise (_decode_table); other
    # recorded readings (posting_identity) leave the decoded sheets alike.
    recorded = table.table_structure_reading.structured(readings)

    def sheets_of(leaf=None, read=None):
        # The cache belongs to one binding of one verified snapshot. A
        # collision check after number capture reuses the same decoded leaf.
        key = (leaf, suffix, profile, recorded)
        if decoded is not None and key in decoded:
            return decoded[key]
        if leaf is None:
            raw, kind = stream.read(), suffix
        else:
            with read(leaf) as payload:
                raw = payload.read()
            kind = table_archive.member_reading(leaf, raw[:4096])
            if kind not in _TABLE_SUFFIXES:
                return []
        sheets = _decode_table(raw, kind, profile, readings)
        if decoded is not None:
            decoded[key] = sheets
        return sheets

    if suffix not in import_originals.ARCHIVE_SUFFIXES:
        try:
            sheets = sheets_of()
        except (ValueError, BadZipFile):
            unreadable.update(wanted)
            return
        for sheet in sheets:
            yield sheet["path"], sheet
        return

    # Physical workbook leaves can contain several registered sheets.
    # Share the bounded reader: a solid 7z decodes the whole stream once.
    leaves = defaultdict(set)
    readable = _TABLE_SUFFIXES | set(table_archive.table_xls.READING_NAMES)
    for path in wanted:
        leaf = table.archive_workbook_path(path) or path
        if table_archive.member_reading(leaf) in readable:
            leaves[leaf].add(path)
    if not leaves:
        return
    try:
        with import_originals.member_reader(stream) as read:
            for leaf, paths in sorted(leaves.items()):
                try:
                    sheets = sheets_of(leaf, read)
                except (ValueError, OSError, EOFError, BadZipFile):
                    unreadable.update(paths)
                    continue
                for sheet in sheets:
                    path = leaf if sheet["path"] == "table.csv" else f"{leaf}/{sheet['path']}"
                    if path in paths:
                        paths.remove(path)
                        yield path, sheet
                unreadable.update(paths)
    except (ValueError, OSError, EOFError, BadZipFile):
        unreadable.update(wanted)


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


_PRIMARY_HEADINGS = frozenset(("交易流水号", "银行交易流水号", "交易单号", "订单号"))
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

    Whole cells are counted exactly. Mapped literals retain their original
    note check. Issued numbers used by the number vector instead require
    complete number boundaries and the very same reading as the comparison.
    Notes also address physical rows by A1/RC coordinates, A1 ranges,
    "第N行", or "本行/本笔" together with a prior-query use.

    _original_rows selects the posting reading explicitly. Direct callers
    (in particular the summary mapping proof) retain their own prior gate.
    """

    def __init__(self, rows, first, stop, identifier_columns, *, legacy_citations=True,
                 number_columns=frozenset()):
        self.legacy_citations = legacy_citations
        self.number_columns = number_columns
        self.cells, self.cited, self.addressed = Counter(), set(), set()
        # Physical rows holding each identifier literal, per identifier column.
        self.positions = {}
        notes = []
        tokens = set()
        numbers = {}
        for pos in range(first, stop + 1):
            cells = rows[pos - 1]
            for column, value in enumerate(cells):
                text = _cell_text(value)
                if not text:
                    continue
                literal = text.strip()
                self.cells[literal] += 1
                if column in identifier_columns:
                    self.positions.setdefault((column, literal), []).append(pos)
                    if len(literal) >= 4:
                        reading = _number_reading(literal) if column in number_columns else ()
                        if reading and reading[0][0] != "x":
                            previous = numbers.setdefault(reading, literal)
                            if previous != literal:
                                self.cited.update((previous, literal))
                        else:
                            tokens.add(literal)
                if _NOTE.search(text):
                    # An identifier made of code groups can itself contain
                    # spaces. Do not collapse those spaces or exempt an embedded
                    # second token. Prose and row addresses are still scanned.
                    grouped = (re.fullmatch(r"[A-Za-z0-9._/+\-]+(?:[ \t]+[A-Za-z0-9._/+\-]+)+", literal)
                               and any(c.isdigit() for c in literal))
                    own = (literal if not legacy_citations and column in identifier_columns
                           and (not _NOTE.search(literal) or grouped) else None)
                    notes.append((pos, text, own))
        if numbers:
            # Include bare references in any other cell, even without prose.
            # Exact whole-cell occurrences are already counted by column
            # below. Distinct spellings cannot establish exclusivity either.
            sizes = {len(reading) for reading in numbers}
            for text in self.cells:
                for reading in _cited_numbers(text, sizes):
                    literal = numbers.get(reading)
                    if literal and text != literal:
                        self.cited.add(literal)
        lengths = {}
        for token in tokens:
            lengths.setdefault(len(token), set()).add(token)
        for pos, text, own in notes:
            # One set lookup per position and distinct identifier length.
            for size, group in lengths.items():
                for i in range(len(text) - size + 1):
                    token = text[i:i + size]
                    if token in group and token != own:
                        self.cited.add(token)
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
        own = Counter(_cell_text(value).strip() for value in values) if self.legacy_citations else None
        repeated = False
        for kind, (column, token) in (("reference", reference),
                                      *(("voucher", item) for item in others if len(item[1]) >= 4)):
            if token in self.cited:
                return kind + "_in_note"
            # Only whole values in this physical column can form a group.
            # Former readings ignored other cells of the same row as well.
            same_column = len(self.positions.get((column, token), ()))
            ignored = own[token] - 1 if own is not None else 0
            if self.cells[token] - ignored > same_column:
                return kind + "_repeated_in_other_cells"
            repeated = repeated or same_column > 1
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
    version = saved.get(structure.RECEIPT_KEY, request.get(structure.SESSION_KEY))
    if type(version) is int and 1 <= version <= len(structure.POLICIES):
        readings[structure.RECEIPT_KEY] = structure.POLICIES[version - 1]
    if saved.get(table.CELL_READING_RECEIPT_KEY, request.get(table.CELL_READING_KEY)) == table.CELL_READING_VERSION:
        readings[table.CELL_READING_RECEIPT_KEY] = table.cell_reading_policy(table.CELL_READING_VERSION)
    return readings


def _original_rows(session, members, docs, wanted, profile, snapshot, *, exclusivity=False, raising=False, decoded=None,
                   readings=None, unreadable=None, joined=None, merged=None, require_complete=False, legacy_citations=False,
                   index_secondary=False, legacy_literal_numbers=False):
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
    -> column) and added to ``joined`` ((path, row)). An incoming archive
    commit requires complete reads of the members it uses for proof.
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
    if reading:
        version = structure.POLICIES.index(readings[structure.RECEIPT_KEY]) + 1
        # v1 and v2 shared a header vocabulary. Later readings added distinct roles.
        reading = structure.session_reading(max(version, 2))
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
                    archived = suffix in import_originals.ARCHIVE_SUFFIXES
                    if (not document or members.get(path) != sheet["sha256"]
                            or archived and document.get("source_rows", len(rows)) != len(rows)):
                        # Even a readable prefix cannot exclude a later competitor.
                        if archived:
                            failed.add(path)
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
                                columns = table._region(head, None, None, strict=True, profile=profile,
                                                        region_rows=(rows, first))[0]
                            except table.TableImportError:
                                continue
                            widths = [sum(item.get("source_text_role") != "remark" for item in columns.get(field, ()))
                                      for field in _TEXT]
                            alternatives = max(widths) > 1
                            # Use only a uniquely named transaction reference for the
                            # independent-row control, never a memo or a voucher alias.
                            references = [item["index"] for item in columns.get("trade_no", ())
                                          if table._norm(item["source_name"]) in _PRIMARY_HEADINGS]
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
                        # A placeholder states no reference number (F77): as a blank cell.
                        reference = ((headings[ref], literals[ref]) if ref is not None and isinstance(literals[ref], str)
                                     and literals[ref] and not is_placeholder(literals[ref]) else None)
                        citation = (None, None)
                        primary_status = None
                        if exclusivity and reference and not invalid:
                            voucher_columns = {i for i, name in enumerate(headings) if table._norm(name) in _VOUCHER_HEADINGS}
                            if first not in citations:
                                stop = headers[index+1]-1 if index+1<len(headers) else len(rows)
                                secondary = {i for i, name in _heading_plan(headings, recognized)[0]
                                             if _issued(name) and number_role(name) == OWN} if index_secondary else set()
                                citations[first] = _RegionCitations(
                                    rows, first + 1, stop, {ref, *voucher_columns, *secondary},
                                    legacy_citations=legacy_citations,
                                    number_columns=() if legacy_literal_numbers else secondary)
                            vouchers = [(i, literals[i]) for i in sorted(voucher_columns) if isinstance(literals[i], str)]
                            # (status, (region index, reference column, reference literal)) for group decisions.
                            region = citations[first]
                            main = [(ref, reference[1])]
                            primary_status = region.status(number, values, ref, main)
                            status = region.status(number, values, ref, main + vouchers) if vouchers else primary_status
                            citation = (status, (region, ref, reference[1].strip()))
                        found[path, number] = first, alternatives, None if invalid else (headings, literals), reference, has_text, card, bool(reference and card and _book_scope(literals,card)
                            and counts[reference[1].strip(),_book_scope(literals,card)]==2
                            and not counts[reference[1].strip(),None]), ref, *citation, recognized, tuple(rows[number - 1]), primary_status
    except (ServiceError, table.TableImportError, ValueError, OSError, BadZipFile):
        if raising:
            raise
        if suffix in import_originals.ARCHIVE_SUFFIXES:
            failed.update(wanted)
        found.clear()
    finally:
        if failed:
            from app import diagnostics
            diagnostics.record("overlap_reread_failed", import_id=session.get("import_id") or "", code=UNREADABLE_REASON)
    if require_complete and failed:
        # Never register a failed read as a member with no numbers. This
        # includes a read first needed when comparing rows at commit.
        from app.import_validation import IntegrityError
        raise IntegrityError("Incomplete archive posting evidence")
    return found


def _distinct(row, original, prior, other, *, legacy_citations=False):
    if original is None or other is None:
        return False
    left, right = original[3], other[3]
    # Two stated numbers only (F77): a placeholder on either side states none,
    # so it never proves two rows apart.
    if not left or not right or left[0] != right[0]:
        return False
    a, b = left[1], right[1]
    if not legacy_citations:
        # Compare the exact spelling the receipt could have taken from each
        # physical cell. Padding is not another number. Keep internal text,
        # case, separators and zeroes intact, and never infer a role.
        a, b = a.strip(" \t"), b.strip(" \t")
        # Only the main serial is being used here. A voucher cannot
        # disqualify it, but a citation of the serial or a row reference
        # still can. Duplicate support checks every role separately.
        if min(len(a), len(b)) < 4 or any(
                len(r) < 13 or r[12] not in ("exclusive", "column_repeat") for r in (original, other)):
            return False
    return (a != b and not is_placeholder(a) and not is_placeholder(b)
            and a == row.get("trade_no") and b == prior.get("trade_no"))


def _alternate(left, right):
    return bool(left and left[1] or right and right[1])


# Sources that decide their duplicates by comparing originals, and trial tables.
_BY_ORIGINALS = table.CSV_DIRECT_ORIGINAL_PROFILES | table.BANK_FEEDBACK39_WORKBOOK_PROFILES | table.TRIAL_TABLE_PROFILES
# The duplicate rule that reads cells outside the mapped fields. It is named
# in every note it writes, so a journal shows which rule separated or held a row.
SOURCE_REFERENCE_POLICY = "unmapped-source-reference-v5"
# The version of the duplicate reading a table preview was made under, kept on
# its ready session like the currency interpretation. Version 1: own ledgers,
# equivalent date/clock separators and unmapped source cells. Version 2
# (ruling 2026-12-03): whole rows' number vectors, canonical runs, R1.
# Version 3 (ruling 2026-12-04, Codex recheck of 99d0198): leading zeros and
# merged runs read possibly; repeated members replay; unknown cells are never
# the same; tables read through their originals meet others by numbers.
# Version 4 (ruling D3, 2026-12-04): two rows of one file are two postings
# unless one issued number or a balance proves them one; files align as
# multisets; R1 yields to that alignment. Version 5 (F47, 2026-12-04): refund,
# fund-flow and business numbers are issued numbers, each read by its role;
# only a number of the row's own proves two rows one posting. Version 6
# (coordinator review of 8fd8bad, 2026-12-04): every route and carrier alike;
# sheets of one workbook are one file (H2); unreadable or unnamed cells are
# two postings inside a file and possibly one across files (H3); rows with a
# name and no account read alike (H4); one own number is one posting whatever
# other cells differ (M1); a merchant order number is a parent number (M2);
# a stored own transaction number decides beside unreadable cells (M5); a
# row a special source cannot prove a copy is pending, not held (item 1).
# Version 7 (F77 ruling, 2026-12-09, H1 of the review of 97af85f): a
# placeholder in the mapped transaction number column (-, —, /, N/A, No., 无,
# 空, null ...) states no number, as a blank cell does (``is_placeholder``):
# no own number in one file, one kind of row across files.
POSTING_IDENTITY_KEY = "_posting_identity_interpretation"
# v8: register F75 support with the old flow's adopted facts. A longer
# export may repeat the new observation after its older support is gone.
# v9: Check optional summary readings and the issuer’s 交易唯一编码.
# v10: a cell that is "nan" alone (any case, outer spaces) is a placeholder.
# v11: register physical number cells for RAR and 7z as for ZIP members.
# v12: a reused number cannot disambiguate incomplete competing registrations.
# v13: the local identifier is not its own note. Check citations in both regions.
# v14: a second number does not by itself override conflicting original evidence.
# v15: one independent number must distinguish the target from every competing posting.
# v16: match citations on full number boundaries, including equivalent spellings.
# v17: verified physical replays can carry the original and its citations after withdrawal.
# v18: an unlinked legacy booking cannot silently disappear from competition.
# v19: a distinct, proven physical replay may keep its own live posting.
POSTING_IDENTITY_VERSION = 19
# The reading a committed table source records (importer.SOURCE_READINGS,
# "posting_identity"): the duplicate reading and the unmapped-cell rule.
POSTING_IDENTITY_READING = f"posting-identity-v{POSTING_IDENTITY_VERSION}+{SOURCE_REFERENCE_POLICY}"
# From this duplicate reading on a commit reads every complete member with
# its unnamed cells (``_capture_numbers``): a source recording it states the
# unnamed text of its complete members, stored or none (review of 1866aa1, B1).
UNNAMED_READ_IDENTITY = 6
_POSTING_IDENTITY_VERSION = re.compile(r"posting-identity-v(\d+)")


def posting_identity_version(readings_json):
    """The duplicate reading version a source's stored readings record, 0 when none."""
    try:
        readings = json.loads(readings_json) if readings_json else {}
    except (TypeError, ValueError):
        return 0
    found = _POSTING_IDENTITY_VERSION.match(readings.get("posting_identity") or "") if isinstance(readings, dict) else None
    return int(found.group(1)) if found else 0


def unnamed_read_sources(case, sources=None):
    """Sources of the case whose readings say their complete members were read with their unnamed cells."""
    found = db.q_raw("select source_id,readings_json from import_sources where case_id=? and readings_json is not null"
                     + ("" if sources is None else " and source_id in (select unnest(?::varchar[]))"),
                     [case] if sources is None else [case, sorted(sources)])
    return {row["source_id"] for row in found if posting_identity_version(row["readings_json"]) >= UNNAMED_READ_IDENTITY}
_REFERENCE_HOLDS = "_source_reference_holds"
# Plan entries a staged preview plan must encode, so their keys are strings
# (``number_key``) and their values lists:
# ``{number_key(source id or None for this upload, member path, physical row):
# [header row, header width, number cells]}``.
NUMBER_CELLS = "_source_number_cells"
# Sorted member paths of this upload whose every row's number cells were read (M5).
NUMBER_MEMBERS = "_source_number_members"
# Why a row of this upload was kept apart from fact-equal rows without proof
# that they are two payments: numbers that may be one (ruling D3 leaves no
# other). Only its note says so; the same-side analysis reads the registered
# cells instead (``app.same_side_pairs``).
PENDING_BASES = ("possible",)


# The rows this binding's reading holds by itself (``imports._bind_table_plan``).
FRESH_HOLD = "_posting_identity_fresh_holds"
# v8 can withhold a former F75 support before held_rows sees the row.
HISTORY_HOLD = "_posting_identity_history_holds"


def needs_new_preview(request, plan):
    """Whether a ready saved under an earlier duplicate reading must be previewed again.

    The generic re-preview gate (coordinator ruling 2026-12-04, item 2): a
    session prepared under an older reading is read under both. Its preview's
    dispositions are the rows that reading held (``request[HOLD]``); this
    reading's are the rows it holds now (``FRESH_HOLD``). Any row accepted by
    one and held by the other, either way, asks for a new preview: a commit
    never writes under the frozen state of the older reading. A preview never
    showed which rows would be duplicates, so a changed duplicate count alone
    asks for nothing.
    """
    if not plan or request.get(POSTING_IDENTITY_KEY) == POSTING_IDENTITY_VERSION:
        return False
    if rejected := plan.get(HISTORY_HOLD):
        from .imports import _HISTORY_ADMISSION
        spans = request.get(_HISTORY_ADMISSION, {}).get("spans", ())
        starts = [first for first, _ in spans]
        # A v7 alternate-column hold could be overridden by its F75 link.
        # Only an actual history disposition, already rechecked by the
        # caller, proves this record was left out of the original preview.
        if any((i := bisect_right(starts, n)) == 0 or n > spans[i - 1][1] for n in rejected):
            return True
    return set(plan.get(FRESH_HOLD, ())) != set(request.get(HOLD, ()))
DISTINCT_REFERENCE = importer.DISTINCT_REFERENCE
# A closed list of headings whose values an issuer assigns once per posting.
# F47 (2026-12-04) adds refund, fund-flow and business numbers (退款单号,
# 退款编号, 退款批次号, 资金流水单号, 流水单号, 业务单号; 交易订单号 and
# 商家订单号 end with 订单号).
_ISSUED_NUMBER = re.compile(r"(?:流水号|流水编号|流水单号|凭证号|凭证编号|订单号|订单编号|交易单号|交易号|交易编号|指令号|指令编号"
                            r"|参考号|日志号|传票号|唯一编号|唯一标识|支付编号|退款单号|退款编号|退款批次号|业务单号)$")
# Only this whole heading names a posting. A branch or request can also have a 唯一编码.
_TRANSACTION_CODE = "交易唯一编码"
# The role of an issued number (F47, coordinator ruling 2026-12-04): the
# record's own number (every heading not named below), a parent number (the
# order a refund returns, 原订单号 ...) or a related number (the record of
# another material this row settles or answers: 业务单号, 业务凭证号, 原交易号
# ...). Only own numbers prove two rows one payment; a related number equal
# to another row's own number links two observations (``app.same_side_pairs``).
OWN, PARENT, RELATED = "own", "parent", "related"
# A merchant order number (商户订单号) is the merchant's order, shared by its
# refunds (M2); a sub-merchant order number (子商户订单号) is the sub-merchant
# system's own number for this one transaction (review of 3beacb1, low).
_PARENT_NUMBER = re.compile(r"(?:(?:原始?|父|上级)[㐀-鿿]{0,4}订单|(?<!子)商户订单)(?:号|编号)$")
_RELATED_NUMBER = re.compile(r"(?:业务单号|业务凭证号|业务凭证编号"
                             r"|原始?(?:交易|支付)?(?:交易号|交易单号|交易编号|流水号|流水编号|流水单号|凭证号|凭证编号))$")
# Generic headings: a cell under one takes the role of the column of its row
# stating the same number, else the record's own (F47 ruling item 2).
_GENERIC_NUMBER = frozenset(("交易单号", "交易号", "交易编号"))
# Joins a generic heading to the role it takes when that role is not its own.
_ROLE_MARK = "#"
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
        name = table._norm(heading)
        if name and name in seen:
            # A later column of a repeated name is unnamed, in every carrier
            # alike, even when a field may read it (two 备注, both candidates
            # of the summary; H-a, review of 3beacb1, and M2/L1 of df74368).
            ambiguous.append(index)
            continue
        if index in skip:
            # A mapped column still names its heading.
            seen.add(name)
            continue
        if not name or name.lower().startswith("unnamed"):
            ambiguous.append(index)
            continue
        seen.add(name)
        named.append((index, name))
    return tuple(named), tuple(ambiguous)


def _cell_literal(literal):
    return literal.strip() if isinstance(literal, str) else "" if literal is None else str(literal)


def _same_historical_cells(original, prior, mapped):
    """Compare the original values after reordering columns or adding ancillary ones.

    Only a reason to withhold a possible repeat. Keep nonblank unnamed and
    repeated-heading cells in their own order. Row ordinals are file-local.
    """
    if not original or original[2] is None:
        return False
    if original[2] == prior[2]:
        return True

    def values(pair, earlier=None):
        headings, cells = pair
        named, ambiguous = _heading_plan(headings, frozenset())
        return ({name: value for i, name in named if i < len(cells) and name not in _ROW_ORDINAL
                 and (value := _cell_literal(cells[i]))
                 and (earlier is None or name in earlier or i in mapped or _issued(name))},
                tuple(value for i in ambiguous if i < len(cells) and (value := _cell_literal(cells[i]))))

    if len(original) > 10:
        mapped = mapped | original[10]
    earlier = {name for _, name in _heading_plan(prior[2][0], frozenset())[0]}
    return values(original[2], earlier) == values(prior[2])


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


def _named_cells(original, mapped):
    """``(named cells, unnamed cells)`` of a readable original row, None when the row cannot be read.

    ``_unmapped_cells`` for rows whose unnamed columns (or later columns of a
    repeated name) hold text: those cells are kept apart as ``(column index,
    literal)`` in column order, so two rows can still be compared (H3).
    """
    if not original or original[2] is None or len(original) < 11:
        return None
    headings, literals = original[2]
    named, ambiguous = _heading_plan(headings, original[10] | mapped)
    return ({name: (index, _cell_literal(literals[index]) if index < len(literals) else "") for index, name in named},
            tuple((index, _cell_literal(literals[index]) if index < len(literals) else "") for index in ambiguous))


def _unnamed_texts(cells):
    """The literals of unnamed cells, blanks left out: what two rows' unnamed cells state."""
    return tuple(text for _, text in cells if text)


@lru_cache(maxsize=512)
def optional_summary_heading(heading):
    """An optional description, never the normal rule's summary heading."""
    name = table._norm(heading)
    return (table.summary_heading(name) and name not in table._ALIASES.get("summary", ())
            and name not in table._CONTRACT_ALIASES.get("summary", ())
            and name not in table._FINANCIAL_ALIASES.get("summary", ())
            and table._READING_FIELDS.get(name) != "summary"
            and name != table.table_structure_reading.SUMMARY_DESCRIPTION)


@lru_cache(maxsize=512)
def _unused_summary_column(headings, mapped):
    """Resolve a renamed description only when one physical column can supply it."""
    columns = [i for i, name in enumerate(headings)
               if i not in mapped and table._MODEL_CONFIRM_HEADINGS["summary"].fullmatch(table._norm(name))]
    return columns[0] if len(columns) == 1 and table.summary_heading(headings[columns[0]]) else None


def _unnamed_differences(left, right):
    """``[("无列名", column)]`` of the unnamed cells of one region that differ."""
    found = dict(left)
    found.update((index, None) for index, _ in right if index not in found)
    other = dict(right)
    return [("无列名", index + 1) for index in sorted(found) if found[index] != other.get(index)]


@lru_cache(maxsize=4096)
def _issued(name):
    if name == _TRANSACTION_CODE:
        return True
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


# Texts a cell writes where it states no number (review of 8d51757 by the
# external recheck, item C): one rule for the import, the startup backfill and
# the same-side analysis, all of which read cells through ``_number_reading``.
_PLACEHOLDERS = frozenset({"n/a", "na", "nan", "null", "none", "no", "nil", "无", "空", "无编号", "暂无"})


def is_placeholder(text):
    """Whether a cell's text states no number: blank, a dash or slash alone, N/A, No., 无, 空, a bare label."""
    norm = unicodedata.normalize("NFKC", "" if text is None else str(text)).strip().casefold()
    if not norm or norm in _PLACEHOLDERS:
        return True
    if not _unlabelled(norm).strip(" .:-_/\\"):
        return True
    return not any(char.isalnum() for char in norm)


@lru_cache(maxsize=8192)
def _number_reading(text):
    """The canonical spelling of an issued number or row ordinal: a tuple of runs.

    A placeholder (``is_placeholder``: "-", "—", "/", "N/A", "No.", "无" ...)
    reads ``()``, no number, as a blank cell does.

    NFKC and case folding; without a leading label (``no.``, ``no:``, ``no``
    and a separator, ``no`` right before a digit, ``编号``). The text is cut
    at ``-_./`` and any space, and each piece into runs of digits and of
    letters; a run is ``(kind, text)``, leading zeros kept (ruling
    2026-12-04: a cell of digits alone included, ``000123`` is not ``123``;
    an Excel numeric cell, which cannot state a leading zero, reads as its
    digits). ``PAY-0001``, ``PAY0001``, ``pay 0001`` and ``ＰＡＹ０００１``
    read ``pay|0001``; ``PAY-1-23``, ``PAY_1_23`` and ``PAY1-23`` read
    ``pay|1|23``; ``PAY123`` reads ``pay|123``. A separator between a letter
    and a digit marks a boundary the piece shows anyway; one between two runs
    of one kind marks a boundary a piece cannot show. A number holding any
    other character (a Chinese word, say) reads ``(("x", its text),)`` and
    compares by its text only.
    """
    if is_placeholder(text):
        return ()
    unlabelled = _unlabelled(text)
    pieces = [piece for piece in _NUMBER_SEPARATORS.split(unlabelled) if piece]
    runs = tuple((_run_kind(run), run) for piece in pieces for run in _NUMBER_RUNS.findall(piece))
    if any(kind == "x" for kind, _ in runs):
        return (("x", " ".join(unlabelled.split())),)
    return runs


_NOTE_NUMBER = re.compile(r"[a-z0-9]+(?:[-_./\s]+[a-z0-9]+)*")


def _cited_numbers(text, sizes):
    """Whole codes in a physical cell, never substrings or zero-stripped approximations."""
    for match in _NOTE_NUMBER.finditer(unicodedata.normalize("NFKC", text).casefold()):
        code = match[0]
        words = code.split()
        if len(words) == 1:
            yield _number_reading(code)
            continue
        # Whitespace can separate words around a grouped number. Only
        # consider whole words spanning a registered count of runs. The
        # count selects windows, never proves equality.
        starts = {}
        runs = 0
        for end, word in enumerate(words, 1):
            # A leading No. consumes one run but is not part of the number.
            starts[runs + int(bool(_NUMBER_PREFIX.match(word)))] = end - 1
            runs += sum(_run_kind(run) != "x" for run in _NUMBER_RUNS.findall(word))
            for size in sizes:
                start = starts.get(runs - size)
                if start is not None:
                    yield _number_reading(" ".join(words[start:end]))


def _merged(reading):
    """A reading with adjacent runs of one kind joined, digits without their leading zeros."""
    merged = []
    for kind, text in reading:
        if merged and merged[-1][0] == kind:
            merged[-1] = (kind, merged[-1][1] + text)
        else:
            merged.append((kind, text))
    return tuple((kind, text.lstrip("0") or "0") if kind == "9" else (kind, text) for kind, text in merged)


def _reading_relation(left, right):
    """``same``, ``possible`` or ``distinct`` for two readings (``_number_reading``).

    ``same``: identical runs. ``possible`` (ruling 2026-12-04): the runs of
    both sides, adjacent runs of one kind joined and digits read without
    their leading zeros, read alike; so do two texts that are no usable
    number. Anything else is ``distinct``.
    """
    if left == right:
        return "same"
    if left[:1] and left[0][0] == "x" or right[:1] and right[0][0] == "x":
        return "possible"
    return "possible" if _merged(left) == _merged(right) else "distinct"


@lru_cache(maxsize=8192)
def number_relation(left, right):
    """``same``, ``possible`` or ``distinct`` for two cells of one number heading.

    ``same``: equal canonical runs (``_number_reading``), an equivalence.
    ``possible``: the runs read alike once adjacent runs of one kind are
    joined and leading zeros dropped on both sides: ``PAY123`` beside
    ``PAY-1-23`` or ``PAY-12-3``, ``PAY-1-23`` beside ``PAY-12-3``,
    ``ABCDEF`` beside ``ABC-DEF``, ``PAY-01-23`` beside ``PAY-1-23``,
    ``PAY0001`` beside ``PAY1``, ``000123`` beside ``123``; also two
    different texts that are no usable number. ``distinct``: two numbers,
    such as ``PAY-1-23`` and ``PAY-1-24``, or ``NOVA1`` and ``VA1``.
    """
    return _reading_relation(_number_reading(left), _number_reading(right))


def _same_number(name, left, right):
    """Whether two cells of one heading agree; numbers are compared by their reading."""
    if _issued(name) or name in _ROW_ORDINAL:
        return _number_reading(left) == _number_reading(right)
    return left == right


@lru_cache(maxsize=4096)
def number_role(name):
    """``own``, ``parent`` or ``related``: the role of an issued-number heading (F47)."""
    if _PARENT_NUMBER.search(name):
        return PARENT
    if _RELATED_NUMBER.search(name):
        return RELATED
    return OWN


def key_role(key):
    """The role of a key of ``issued_readings``."""
    name, _, role = key.partition(_ROLE_MARK)
    return role or number_role(name)


def _inherited(readings, reading):
    """The role a generic number takes: that of the specific columns stating it, else the record's own."""
    roles = {number_role(name) for name, value in readings.items() if name not in _GENERIC_NUMBER and value == reading}
    return roles.pop() if len(roles) == 1 else OWN


def issued_readings(readings):
    """``{key: reading}`` of one row's issued numbers ``{heading: reading}``, keyed by heading and role (F47).

    A specific heading is its own key (its role is read from it). A generic
    heading (交易单号, 交易号, 交易编号) takes the role of the specific column
    of its row stating the same number; when that role is not the record's
    own the key names it (``交易单号#parent``), so two rows whose generic
    numbers play different roles do not compare them: each row lacks the
    other's key, neither "distinct" nor "same" (ruling item 2).
    """
    found = {}
    # A placeholder states no number: the heading is missing on that row.
    readings = {name: reading for name, reading in readings.items() if reading}
    for name, reading in readings.items():
        role = _inherited(readings, reading) if name in _GENERIC_NUMBER else OWN
        found[name if role == OWN else name + _ROLE_MARK + role] = reading
    return found


def own_readings(numbers):
    """The numbers of ``issued_readings`` that are the record's own: what proves two rows one payment (F47)."""
    return {key: reading for key, reading in numbers.items() if key_role(key) == OWN}


def stated_trade_no(row):
    """A row's mapped transaction number, "" when blank or a placeholder (F77: a placeholder states no number)."""
    trade = row.get("trade_no") or ""
    return "" if is_placeholder(trade) else trade


def trade_role(trade_no, numbers, heading=None):
    """The role of a mapped transaction number, None when there is none (F47).

    The role of a specific column of its row stating the same number; else
    the role its own heading names (a specific heading mapped as the
    transaction number); else the record's own.
    """
    if not trade_no or is_placeholder(trade_no):
        return None
    reading = _number_reading(trade_no)
    roles = {key_role(key) for key, value in numbers.items()
             if value == reading and key.partition(_ROLE_MARK)[0] not in _GENERIC_NUMBER}
    if len(roles) == 1:
        return roles.pop()
    if heading and heading not in _GENERIC_NUMBER and _issued(heading):
        return number_role(heading)
    return OWN


def states_own_number(trade_no, numbers, heading=None):
    """Whether a row states a number of its own: an own-role issued number or an own transaction number (F47).

    Only such a number proves two rows of one file one payment (ruling D3);
    a parent or related number shared alone never does.
    """
    return bool(own_readings(numbers)) or trade_role(trade_no, numbers, heading) == OWN


def _issued_numbers(cells):
    return issued_readings({name: _number_reading(text) for name, (_, text) in cells.items() if _issued(name) and text})


def _row_ordinals(cells):
    return {name: _number_reading(text) for name, (_, text) in cells.items() if name in _ROW_ORDINAL and text}


def vector_relation(left, right):
    """``same``, ``possible`` or ``distinct`` for two rows' issued numbers (B1, ruling 2026-12-03).

    ``left`` and ``right`` map each issued-number heading a row states to its
    reading (``_issued_numbers``; a generic heading playing a role other than
    the record's own is keyed with that role, ``issued_readings``, F47). Every
    role counts here: two parent numbers that differ make two postings too.
    Which equal numbers prove one posting is decided elsewhere
    (``states_own_number``). A heading a row lacks, leaves blank or does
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


def number_cells(cells, unnamed=()):
    """``[(column, heading, literal, kind)]`` of the issued numbers and row ordinals among unmapped cells.

    ``unnamed``: the ``(column index, literal)`` cells no heading names (H3),
    stored as kind ``unnamed`` under ``unnamed_heading`` so a later file can
    compare what they state (review of 3beacb1, H-b).
    """
    return sorted([(index + 1, name, text, "issued" if _issued(name) else "ordinal")
                   for name, (index, text) in cells.items() if text and (_issued(name) or name in _ROW_ORDINAL)]
                  + [(index + 1, unnamed_heading(index + 1), text, UNNAMED) for index, text in unnamed if text])


# A stored cell no heading names (H-b): its heading names its column, so two
# such cells of one row stay apart; never a heading of a real column.
UNNAMED = "unnamed"
_UNNAMED_PREFIX = "（无列名）"


def unnamed_heading(column):
    return f"{_UNNAMED_PREFIX}C{column}"


def is_unnamed_heading(name):
    return isinstance(name, str) and name.startswith(_UNNAMED_PREFIX)


def cell_kind(heading):
    """The kind of a stored number cell, read from its heading (never from what was stored)."""
    return UNNAMED if is_unnamed_heading(heading) else "issued" if _issued(heading) else "ordinal"


def stored_unnamed(cells):
    """The literals of stored unnamed cells ``{heading: (column, literal)}`` in column order."""
    return tuple(literal for _, literal in sorted(value for name, value in cells.items() if is_unnamed_heading(name)))


def stored_numbers(cells):
    """``(issued readings, ordinal readings)`` of stored number cells ``{heading: literal}``."""
    return (issued_readings({name: _number_reading(text) for name, text in cells.items() if _issued(name)}),
            {name: _number_reading(text) for name, text in cells.items() if name in _ROW_ORDINAL})


def _reference_token(numbers):
    return hashlib.sha256(json.dumps([sorted(part.items()) for part in numbers], ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def _repeat_cells(original):
    """Original cells before joining, trimming or replacing formulas by cached results.

    Do not prove equality from two missing values or unreadable formula texts.
    The header row is local to one member, so two layouts never share the proof.
    """
    if not original or original[2] is None or len(original) < 12:
        return None
    cells = original[11]
    if any(isinstance(cell, table._XlsxError) or isinstance(cell, table._WorkbookValue)
           and (cell.invalid_type or cell.formula) for cell in cells):
        return None
    return original[0], cells


def _isolated_edge_positions(plan, by_position, incoming, *, latest=None):
    """Positions where the candidate pair alone occupies its source clock interval.

    A third posting could restore the same balance between the two debits,
    even if printed well away from the pair. Clock intervals nest: a day,
    a minute, a second or a precise instant. Count finer and coarser clocks
    in one pass, retaining counters only for candidate prefixes.
    """
    # A wall clock and a UTC instant have no proved order. Group by
    # member, account and currency before asking whether clocks are comparable.
    domains = defaultdict(set)
    latest = latest or same_ledger_repeat.latest

    def path(row, *, candidate=False):
        record = plan["records"][row["_source_row"] - 1]
        ledger = record["member_path"], row["self_account"], row.get("currency")
        if not candidate and ledger not in domains:
            return ()
        when = same_ledger_repeat.moment(row)
        domains[ledger].add(when[0][0] if when else None)
        if not when:
            return ()
        basis, stamp = when[0]
        day = (ledger, stamp.date())
        if when[1]:
            return (day,)
        minute = (day, stamp.hour, stamp.minute)
        end = latest(stamp, record.get("details") or {})
        if end.second != stamp.second:
            return day, minute
        second = (minute, stamp.second)
        return (day, minute, second) if end != stamp else (day, minute, second, (second, stamp.microsecond))

    # Group members can alternate between distant journal pages. Only
    # reads are reordered here, never the ledger or its competing clocks.
    candidates = (row for group in incoming.values() if len(group) > 1
                  for row in group if row.get("self_account") and row.get("balance") not in (None, ""))
    clocks = {row["_source_row"]: path(row, candidate=True)
              for row in sorted(candidates, key=lambda item: item["_source_row"])}
    watched = {key for clock in clocks.values() for key in clock}
    if not watched:
        return set()
    contained, exact = Counter(), Counter()
    for pos, row in by_position.items():
        if not row.get("self_account"):
            continue
        clock = clocks[pos] if pos in clocks else path(row)
        for key in clock:
            if key in watched:
                contained[key] += 1
        if clock and clock[-1] in watched:
            exact[clock[-1]] += 1
    return {pos for pos, clock in clocks.items() if clock and len(domains[clock[0][0]]) == 1 and
            contained[clock[-1]] + sum(exact[key] for key in clock[:-1]) == 2}


def _balance_proves_one_posting(plan, rows, first, second, actual, isolated):
    """D3: leave an own ledger's balance decision to I7, except for a proved opening reprint.

    A ledger's first two identical rows have no prior balance for I7. D3 still
    recognises them when the next movement closes from the first after the
    second is removed (balance_chain API v2). No shortcut across a breakpoint.
    The separate two-endpoint format without an own ledger keeps its D3 rule.
    """
    item = rows[first]
    if item.get("balance") in (None, "") or not Decimal(item["amount"]):
        return False
    if not item.get("self_account"):
        return True
    if second != first + 1 or first not in isolated or second not in isolated:
        return False
    records = plan["records"]
    member = records[first - 1]["member_path"]

    def original(pos):
        record = records[pos - 1]
        return actual.get((record["member_path"], record["source_row"]))

    cells = _repeat_cells(original(first))
    if (cells is None or cells != _repeat_cells(original(second))
            or records[second - 1]["member_path"] != member):
        return False
    opening = records[first - 1]["source_row"] == cells[0] + 1
    following = rows.get(second + 1)
    terminal = (not following or records[second]["member_path"] != member
                or following.get("self_account") != item["self_account"]
                or following.get("currency") != item.get("currency"))
    if not (opening or terminal):
        return False  # I7 must check the complete moment, in either booking order.
    headings = [column.get("column") for column in plan.get("mapping_evidence", ())
                if column.get("member_path") == member and column.get("field") == "balance"]
    if not headings or not all(map(balance_chain.eligible_heading, headings)):
        return False

    def entry(pos):
        if pos not in rows or records[pos - 1]["member_path"] != member:
            return None
        row, details = rows[pos], records[pos - 1].get("details") or {}
        when, change = same_ledger_repeat.moment(row), same_ledger_repeat.movement(row)
        if (row.get("self_account") != item["self_account"] or row.get("currency") != item.get("currency")
                or when is None or when[1] or change is None or balance_chain.reversal_break(details)
                or details.get(balance_chain.BOOK_KIND_FIELD) == balance_chain.LIABILITY_BOOK):
            return None
        return balance_chain.Entry(same_ledger_repeat.decimal(row.get("balance")), (change,), (*when[0], False))

    def strictly_before(pos, left, right):
        details = records[pos - 1].get("details") or {}
        return (left.clock[0] == right.clock[0]
                and same_ledger_repeat.latest(left.clock[1], details) < right.clock[1])

    kept, repeat = entry(first), entry(second)
    if not kept or repeat != kept:
        return False
    if terminal:
        # A single movement into a repeated closing balance, or the ledger
        # ending immediately at another ledger, has no subsequent witness.
        # Hold the second row. An isolated excerpt with no neighbours and
        # a balance moved by both postings still read as separate (D3).
        previous = entry(first - 1)
        if ((previous and strictly_before(first - 1, previous, kept)
             and balance_chain.analyse([previous, kept]).movement[1] is not None)
                or (opening and following and records[second]["member_path"] == member)):
            return None
        return False
    after = entry(second + 1)
    return bool(after and strictly_before(first, kept, after)
                and balance_chain.analyse([kept, after]).movement[1] is not None)


def _trade_heading(item, original, mapped):
    """The heading of the mapped column of a readable row stating its transaction number, None when not one."""
    trade = item.get("trade_no")
    if not trade or is_placeholder(trade) or not original or original[2] is None:
        return None
    headings, literals = original[2]
    reading = _number_reading(trade)
    found = {table._norm(headings[index]) for index in mapped
             if index < len(headings) and index < len(literals) and _cell_literal(literals[index])
             and _number_reading(_cell_literal(literals[index])) == reading}
    return found.pop() if len(found) == 1 else None


def _unmapped_relation(item, original, other, mapped):
    """What the unmapped cells of two fact-equal rows of one table region say about their postings (D3).

    Issued numbers first (``vector_relation``): ``("distinct", numbers,
    columns)`` when one heading names two numbers, ``("possible", numbers,
    columns)`` when the rows may hold one number and nothing proves it. Both
    are two postings in the count; only the second leaves the pair to the
    user. With equal numbers (ruling D3, 2026-12-04) two physical rows of one
    file are two postings and no pair is left to the user (``("apart",
    numbers, columns)``), unless they are proved one: they state a number of
    their own (an unmapped own-role number or the mapped transaction number in
    that role, F47; a parent or related number alone is none), whatever other
    unfamiliar or blank cells differ (``("one", columns)``, the differences
    named in the explanation, M1; None when nothing but a row ordinal
    differs), or a running balance proves a repeated print
    (``("balance", numbers, columns, "apart")``: the caller asks
    ``_balance_proves_one_posting`` and reads ``apart`` when it does not). A
    row that cannot be read, or a cell no heading names that differs, is
    ``apart`` (H3: unknown is never one posting inside a file). ``numbers`` is
    ``(issued numbers, row ordinals)`` of the first row.
    """
    left = _named_cells(original, mapped)
    right = _named_cells(other, mapped)
    if left is None or right is None:
        # A row that cannot be read is unknown: inside one file never one
        # posting with another (H3, coordinator review of 8fd8bad).
        return "apart", ({}, {}), []
    (left, left_unnamed), (right, right_unnamed) = left, right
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
    cited = [(name, (left.get(name) or right[name])[0] + 1) for name in differing]
    # Only a number of the rows' own proves them one (F47): a shared parent
    # or related number alone never does.
    if states_own_number(item.get("trade_no"), numbers[0], _trade_heading(item, original, mapped)):
        # One number of their own and equal facts: one posting, whatever other
        # unfamiliar or blank cells differ (M1); the explanation names them
        # (a differing row ordinal is what two printed rows show anyway).
        # Their own number goes first: a cell no heading names that differs is
        # named in the explanation only (M-b, review of 3beacb1).
        noted = [cell for cell in cited if cell[0] not in _ROW_ORDINAL]
        if left_unnamed != right_unnamed:
            noted += _unnamed_differences(left_unnamed, right_unnamed)
        return ("one", noted) if noted else None
    if left_unnamed != right_unnamed:
        # A cell no heading names differs: what it states is unknown, so the
        # rows are two postings (H3).
        return "apart", numbers, []
    if item.get("balance") not in (None, ""):
        return "balance", numbers, cited, "apart"
    return "apart", numbers, cited


def _regions_relation(item, original, other, mapped, other_mapped):
    """``_unmapped_relation`` for fact-equal rows of one file in two table regions (D3).

    Their other columns need not match, so only issued numbers are compared:
    ``distinct`` or ``possible`` as in one region; equal numbers are one
    posting when the rows state one (or the mapped transaction number);
    rows stating a balance are ``("balance", numbers, [], "apart")`` (a page
    of an export repeating the last row of the page before may be a reprint);
    otherwise ``apart``, as is a row that cannot be read or an unnamed cell
    that differs (H3).
    """
    left = _named_cells(original, mapped)
    right = _named_cells(other, other_mapped)
    if left is None or right is None:
        return "apart", ({}, {}), []
    (left, left_unnamed), (right, right_unnamed) = left, right
    numbers = (_issued_numbers(left), _row_ordinals(left))
    issued = vector_relation(numbers[0], _issued_numbers(right))
    if issued != "same":
        names = sorted(name for name in left.keys() | right.keys() if _issued(name)
                       and not _same_number(name, left.get(name, (None, ""))[1], right.get(name, (None, ""))[1]))
        return issued, numbers, [(name, (left.get(name) or right[name])[0] + 1) for name in names]
    if states_own_number(item.get("trade_no"), numbers[0], _trade_heading(item, original, mapped)):
        return None
    if _unnamed_texts(left_unnamed) != _unnamed_texts(right_unnamed):
        return "apart", numbers, []
    if item.get("balance") not in (None, ""):
        return "balance", numbers, [], "apart"
    return "apart", numbers, []


def _respelled_differences(original, registered_row, mapped):
    """Names of the cells both tables name that differ, beyond remarks and request numbers.

    None when either original cannot be read (a restored package keeps no
    originals): what its other cells say is unknown, never the same (Codex
    recheck of 99d0198, item 6). Cells no heading names are compared by
    their text ("无列名" when it differs; review of df74368, L1), never read
    as cells that cannot be checked.
    """
    left = _named_cells(original, mapped)
    right = _named_cells(registered_row, frozenset())
    if left is None or right is None:
        return None
    (left, left_unnamed), (right, right_unnamed) = left, right
    return sorted([name for name in left.keys() & right.keys()
                   if not _same_number(name, left[name][1], right[name][1]) and not _REMARK_HEADING.search(name)
                   and not (_REQUEST_NUMBER.search(name) and _ISSUED_NUMBER.search(name))]
                  + (["无列名"] if _unnamed_texts(left_unnamed) != _unnamed_texts(right_unnamed) else []))


def _shared_relation(left, right):
    """How two rows' issued numbers compare over the headings both state (item 5): ``same``,
    ``distinct`` or ``possible``; None (cells that cannot be read) and no shared heading are
    ``possible``. A source read through its originals states its own headings; a number only one
    side names says nothing about the other."""
    if left is None or right is None:
        return "possible"
    shared = left.keys() & right.keys()
    if not shared:
        # Neither states a number: the same reading, as two rows missing one heading.
        return "same" if not left and not right else "possible"
    relations = {_reading_relation(left[name], right[name]) for name in shared}
    return "distinct" if "distinct" in relations else "same" if relations == {"same"} else "possible"


def _respelled_note(cells):
    """Why a row whose time is written otherwise than a registered row's is held."""
    if cells is None:
        return (f"本案已登记来源有规范字段相同、仅时间写法不同的原行，其原件无法回读，其他原格是否相同无从核对，"
                f"无法认定为同一行的另存，本行待核（{SOURCE_REFERENCE_POLICY}）。")
    return (f"本案已登记来源有规范字段相同、仅时间写法不同的原行，同名原格{'、'.join(cells[:8])}原值不同，"
            f"无法认定为同一行的另存，本行待核（{SOURCE_REFERENCE_POLICY}）。")


def _card_sets(present, roles, plan, records):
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
        if pos in plan.get("_trial_occurrence_links",{}) or records[pos].verified:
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


# The texts of a row's unnamed cells, beside its named literals (``by_numbers``).
_UNNAMED_CELLS = ("unnamed cells",)


def _named_literals(original, by_numbers=False):
    headings, literals = original[2]
    if by_numbers:
        # As B1 reads the row (H-a, H-b): a later column of a repeated name and
        # a column without a name are unnamed cells, compared by their text.
        named, ambiguous = _heading_plan(headings, frozenset())
        found = {name: literals[index] if index < len(literals) else "" for index, name in named}
        found[_UNNAMED_CELLS] = _unnamed_texts(
            (index, _cell_literal(literals[index]) if index < len(literals) else "") for index in ambiguous)
        return found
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


def citation_status(original):
    """Citation evidence for either side read by _original_rows(exclusivity=True).

    Only exclusive and column_repeat can proceed to the group correspondence
    check. Stored number cells alone say nothing about notes in other rows.
    """
    if not original or original[2] is None:
        return "original_unreadable"
    if not original[3]:
        return "no_unique_reference"
    if len(original) < 10 or not original[8] or original[9] is None:
        return "citation_unavailable"
    return original[8]


def _independent_numbers(original, number, trade_no):
    """Own numbers that can identify this row without borrowing another row's evidence.

    A repeated serial still needs the group proof. A second value in an
    account cell cannot double as an independent identifier, but does not
    invalidate a separately provable primary serial either.
    """
    if citation_status(original) != "exclusive" or original[3][1].strip(" \t") != trade_no:
        return set()
    region = original[9][0]
    cells, _ = _named_cells(original, frozenset())
    eligible = set()
    for name, reading in own_readings(_issued_numbers(cells)).items():
        column, literal = cells[name]
        if (region.positions.get((column, literal)) == [number]
                and region.status(number, original[11], column, [(column, literal)]) == "exclusive"):
            eligible.add((name, reading))
    return eligible


def secondary_numbers(original, number, trade):
    """Independent own numbers, excluding another spelling of the primary serial."""
    serial = _number_reading(trade)
    return {(name, value) for name, value in _independent_numbers(original, number, trade)
            if _reading_relation(serial, value) == "distinct"}


def unique_number_match(candidates, readings):
    """A single field must identify the same target and exclude every competing posting."""
    by_flow = {fid: dict(values) for fid, values in readings.items()}
    matches = defaultdict(set)
    for name, value in candidates:
        relations = {fid: _reading_relation(value, numbers[name]) for fid, numbers in by_flow.items()
                     if name in numbers}
        if len(relations) != len(by_flow) or "possible" in relations.values():
            continue
        same = [fid for fid, relation in relations.items() if relation == "same"]
        if len(same) == 1:
            matches[same[0]].add(name)
    if len(matches) != 1:
        return None, set()
    return matches.popitem()


def _separate_by_own_number(item, original, competitors, old):
    """Find a common, independently usable column that separates one posting from all rivals."""
    trade = stated_trade_no(item)
    if not trade or citation_status(original) != "exclusive":
        return None, set()
    region, column, literal = original[9]
    positions = region.positions.get((column, literal), ())
    if len(positions) != 1:
        return None, set()
    candidates = secondary_numbers(original, positions[0], trade)
    if not candidates:
        return None, set()
    # All physical supports of a posting must agree. A missing or ambiguous
    # reading cannot eliminate a rival, even if the target alone matches.
    readings = {}
    for fid, prior, src, member, _, number, _ in competitors:
        if not _same_facts(item, prior):
            return None, set()
        other = old.get(src, {}).get((member, number))
        eligible = secondary_numbers(other, number, trade)
        if fid in readings:
            readings[fid] &= eligible
        else:
            readings[fid] = eligible
    return unique_number_match(candidates, readings)


def support_decision(item, original, competitors, old, group, witnesses, *, by_numbers=False, legacy_citations=False):
    """Decide whether this row independently supports one existing flow.

    The later carrier must prove the record from its own cells: one readable
    original row, a uniquely named transaction reference not cited by other
    cells in either region, every stored field equal to the single active
    observation and the same literals in all shared columns of every
    registered row. Anything less keeps the row pending without adding money.
    Returns ``(flow_id, None)``, ``(flow_id, "column_repeat")`` when the row
    passes but its identifier repeats in its own column (released only with
    the whole group), or ``(None, reason)``.

    ``by_numbers``: a row B1 would join to that flow (it reads as the flow
    number for number). Its cells are read as B1 reads them: unnamed cells
    and later columns of a repeated name state the same text on both rows
    (H-a, H-b), and a time written with ``T`` on one row and a space on the
    other is one spelling (item 6). Every other proof is the same; where the
    registered original can no longer be read, its stored number cells hold
    neither its headings nor its other literals, so the column proofs lack
    evidence and the row is ``registered_original_unreadable`` (ruling
    2026-12-09, 2), after the proofs this upload decides alone.
    """
    if len(group) != 1 or witnesses:
        return None, "same_key_competition"
    status = citation_status(original)
    if status not in ("exclusive", "column_repeat"):
        return None, status
    fids = {entry[0] for entry in competitors}
    equivalent = set()
    # Even one target needs independent evidence for a respelled column.
    # An identical literal can still be supported by the serial alone.
    if by_numbers and not legacy_citations and (len(fids) > 1 or original[9][0].number_columns):
        target, equivalent = _separate_by_own_number(item, original, competitors, old)
        if target is not None:
            competitors = [entry for entry in competitors if entry[0] == target]
            fids = {target}
    if len(fids) != 1:
        return None, "several_existing_observations"
    incoming = _named_literals(original, by_numbers)
    if isinstance(incoming, str) or not incoming:
        return None, incoming or "no_named_columns"
    fields = (*table.STORED_FLOW_FIELDS, "self_account", "self_name")

    def spelling(field, row):
        value = row.get(field)
        return importer.comparable_time_original(value) if by_numbers and field == "trade_time_original" else value

    def respelled(left, right, prior):
        # The time cells of both rows, one time written with T or a space (item 6).
        return (by_numbers and isinstance(left, str) and isinstance(right, str)
                and (left, right) == (item.get("trade_time_original"), prior.get("trade_time_original"))
                and importer.comparable_time_original(left) == importer.comparable_time_original(right))

    for fid, prior, src, member, _, number, _ in competitors:
        if any(_stored(field, spelling(field, item)) != _stored(field, spelling(field, prior)) for field in fields):
            return None, "stored_field_differs"
        other = old.get(src, {}).get((member, number))
        if not other or other[2] is None:
            return None, "registered_original_unreadable"
        if not legacy_citations:
            prior_status = citation_status(other)
            if prior_status not in ("exclusive", "column_repeat"):
                return None, prior_status
        registered = _named_literals(other, by_numbers)
        if isinstance(registered, str) or not registered:
            return None, registered or "no_named_columns"
        if not (incoming.keys() <= registered.keys() or registered.keys() <= incoming.keys()):
            return None, "column_sets_differ"
        # Only a column that actually proved this unique correspondence
        # can use its registered number spelling instead of literal equality.
        if any(not _same_literal(incoming[name], registered[name])
               and not (name in equivalent and _same_number(name, _cell_literal(incoming[name]),
                                                            _cell_literal(registered[name])))
               and not respelled(incoming[name], registered[name], prior)
               for name in incoming.keys() & registered.keys()):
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


REPLAY_LINKS = "_live_physical_replays"


def _proven_replay(item, fid, member, number, sha, entries, actual, old, journal, created, case, excluded):
    """Resolve this physical row independently of a legacy unlinked booking.

    The ordinary writer can choose the first candidate. It cannot certify
    uniqueness. Count all linked targets of these bytes and this physical
    position, then require a readable original, not a dependent excerpt.
    """
    here = actual.get((member, number))
    if (not here or not here[2] or not here[3] or not stated_trade_no(item)
            or here[3][1].strip(" \t") != item["trade_no"]):
        return False
    same = [e for e in entries if e[4] == sha and e[5] == number]
    if {e[0] for e in same} != {fid}:
        return False
    wrote = created.get((sha, number), ())
    if fid not in wrote:
        from . import duplicate_support
        copies = duplicate_support.direct_copies(case, [fid], excluded=excluded, originals=old)
        if not any((src, path, number, fid) in copies for _, _, src, path, *_ in same):
            return False
    for _, prior, src, path, *_ in same:
        registered = old.get(src, {}).get((path, number))
        if (registered and _same_facts(item, prior)
                and journal.get((src, path, number)) == table.record_key(path, sha, number)
                and (registered[0], registered[2], registered[3], registered[7])
                == (here[0], here[2], here[3], here[7])):
            return True
    return False


def check_replay_links(case, source, plan):
    """The journal and active link must still agree after the writer rechecked the whole group."""
    expected = plan.get(REPLAY_LINKS, {})
    if not expected:
        return
    links = db.q_raw("""select f.source_row,f.flow_id from flow_sources f
        join import_source_operations o using(case_id,source_id)
        join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
        where f.case_id=? and f.source_id=? and o.active and f.disposition='duplicate'
        and r.disposition='duplicate' and f.source_row in (select unnest(?::bigint[]))""",
        [case, source, sorted(expected)])
    if {r["source_row"]: r["flow_id"] for r in links} != expected:
        from ..import_validation import IntegrityError
        raise IntegrityError("Physical replay no longer has the verified active target")


def _registered_replays(present, entries, members, journal, ordinary, rank, container, foldable, archived=frozenset(),
                        created=None, copied=None):
    """Rows that replay a physical row this case already registered.

    The same member bytes at the same physical row, with the stored facts and
    own identity unchanged, are linked to their registered flow again and add
    no money. This mirrors the writer. A standalone table folds every such
    row, whichever carrier registered those bytes. An archive reuses each
    flow once: first for the record of the same member path, in the writer's
    profile order, and then in source order for the ordinary standalone CSV
    or an archive member (``archived`` sources) of those bytes, under any
    member path: a member byte-identical to a registered source is that
    original uploaded again (Codex recheck of 99d0198, item 3). Any further
    comparable row stays under the guard. Returns ``{plan position: flow id}``;
    ``copied`` collects the archive positions replayed under another path.
    A standalone row registered on more than one flow (another carrier once
    kept it apart) replays the flow it wrote (``created``), so a row ruling
    D3 books apart keeps its own payment.
    """
    unchanged = _same_facts
    replays = {}
    if not container:
        for item, member, number, _ in present:
            wrote = (created or {}).get((members.get(member), number), ())
            for fid, prior, _, _, sha, old_number, _ in sorted(entries, key=lambda entry: entry[0] not in wrote):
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
            # The exact physical row of registered bytes replays the flow it
            # is registered on, even one another of its rows replays (a
            # reprint the balance folded onto it; review of df74368, L3):
            # every other row of the archive reuses a flow once.
            if ((sha, old_number) == (members.get(member), number)
                    and (src in ordinary and journal.get((src, old_member, old_number))
                         == table.record_key("table.csv", sha, old_number) or src in archived)
                    and unchanged(item, prior)):
                replays[item["_source_row"]] = fid
                taken.add(fid)
                if copied is not None:
                    copied.add(item["_source_row"])
                break
    return replays


def _declared(scope):
    """An institution scope declared by the source, not one bound per upload."""
    return bool(scope) and not scope.startswith("unscoped:")


def _same_facts(left, right):
    return (importer._row_key(left) == importer._row_key(right)
            and all((left.get(name) or "") == (right.get(name) or "") for name in ("self_account", "self_name")))


# Before summary and remark were read separately (tables 39–41, archives 30–32).
_JOINED_TEXT_PROFILES = table.SOURCE_CONTRACT_PROFILES - table.SOURCE_TEXT_PROFILES


class _CollisionRecord(NamedTuple):
    member: str
    number: int
    verified: bool
    event: bool
    profile: str | None


def _collision_records(plan, positions):
    """Read only the immutable fields needed across comparisons, in journal order.

    Two rows of one key can be many pages apart. Keeping a staged record or
    its details would pin the complete payload, including all audit notes.
    """
    from app import event_resolution

    records, paths = {}, {}
    wanted = defaultdict(set)
    for pos in sorted(positions):
        record = plan["records"][pos - 1]
        path = record["member_path"]
        member = paths.setdefault(path, path)
        number = record["source_row"]
        details = record["details"]
        profile = plan["profile"]
        if profile == table_archive.TRIAL_MEMBER_PROFILE:
            # Only tagged leaves of a mixed archive are trial tables.
            profile = details.get(table.TRIAL_MEMBER_PROFILE_FIELD)
        records[pos] = _CollisionRecord(member, number, table.VERIFIED_REFERENCE_OCCURRENCE in details,
                                        event_resolution.DETAIL_FIELD in details, profile)
        wanted[member].add(number)
    return records, wanted


def _one_posting(item, peer, original, other, same_region, evidence, container, twins, reprint, *, profile):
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
    Frozen source and trial leaves keep their transaction-number proof. Other rows
    ask the ledger through ``reprint()`` (``_balance_proves_one_posting``).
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
    if not stated_trade_no(item) or not original or len(original) < 10 or original[9] is None:
        return False
    # The frozen trial writer keys a posting by its facts within one
    # original leaf. The old joined-text reader also recognised a 31-column
    # print differing only in the branch label (the parser's original-cell
    # key). Both still require the region's exclusive transaction number below.
    if profile in table.TRIAL_TABLE_PROFILES or (
            profile in _JOINED_TEXT_PROFILES and item.get("_source_posting_repeat_key")
            and item["_source_posting_repeat_key"] == peer.get("_source_posting_repeat_key")):
        if not same_region or item.get("balance") in (None, "") or not Decimal(item["amount"]):
            return False
    elif not reprint():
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


# Sources that keep their own rule of meeting registered rows and take part in
# same-side pending pairs as ``special`` (``same_side_kind``).
SPECIAL_PROFILES = frozenset(_BY_ORIGINALS | {table_archive.TRIAL_MEMBER_PROFILE})


def same_side_kind(profile):
    """``table``, ``record``, ``special`` or None: how rows of a source take part in same-side pending pairs.

    ``pending_kind``, and ``special`` for a source that keeps its own rule of
    meeting registered rows: a direct-read CSV, a bank 39-column workbook, a
    trial table and an archive of trial members. Their rows take part too
    (coordinator ruling 2026-12-04, item 1: a row left pending is visible like
    any other, a dot now and 2+1 later); beside a row of another file under
    the same numbers that their originals do not prove a copy of, the pair is
    pending as ``unproved`` (``app.same_side_pairs``).
    """
    kind = pending_kind(profile)
    if kind is None and profile in SPECIAL_PROFILES:
        return "special"
    return kind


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
                      if len(d.get("header_rows") or ()) > 1 or may_hold_unnamed(d.get("columns") or ())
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
                           readings=table.source_readings(plan), merged=plan_merged_columns(plan),
                           require_complete=session["suffix"] in import_originals.ARCHIVE_SUFFIXES)
    roles = defaultdict(set)
    for column in plan.get("mapping_evidence", ()):
        roles[column["member_path"], column["header_row"]].add(column["column_index"] - 1)
    read, counted = {}, Counter()
    for (path, number), original in found.items():
        # Named cells and the cells no heading names (H-b): a row with text
        # under a blank or repeated heading is read too, its member complete.
        named = _named_cells(original, frozenset(roles.get((path, original[0]), ())))
        if named is None:
            continue
        counted[path] += 1
        if numbers := number_cells(*named):
            read[number_key(None, path, number)] = [original[0], len(original[2][0]), [list(cell) for cell in numbers]]
    complete.update(path for path, rows in wanted.items() if counted[path] == len(rows))
    plan[NUMBER_MEMBERS] = sorted(complete)
    plan[NUMBER_CELLS] = read


def _member_has_cells(case, source, member):
    """Whether a registered member kept any number cell (``source_number_cells``)."""
    return bool(db.q_raw("select 1 from source_number_cells where case_id=? and source_id=? and member_path=? limit 1",
                         [case, source, member]))


def _stored_numbers(case, keys):
    """``{(source, member, physical row): (header row, issued readings, ordinal readings, unnamed literals)}`` stored.

    A row of a complete member without stored cells states no number and no
    unnamed text (``(None, {}, {}, ())``); a row of another member is left
    out (unknown). A member completed before unnamed cells were stored had
    none with text (its rows were not counted otherwise).
    """
    keys = sorted(set(keys))
    if not keys:
        return {}
    cells, unnamed, headers = defaultdict(dict), defaultdict(dict), {}
    for row in db.q_raw("""select c.source_id,c.member_path,c.source_row,c.header_row,c.column_index,c.heading,c.literal
            from source_number_cells c join (select unnest(?::varchar[]) s,unnest(?::varchar[]) m,unnest(?::bigint[]) r) k
              on c.source_id=k.s and c.member_path=k.m and c.source_row=k.r
            where c.case_id=?""", [*map(list, zip(*keys)), case]):
        key = (row["source_id"], row["member_path"], row["source_row"])
        if is_unnamed_heading(row["heading"]):
            unnamed[key][row["heading"]] = (row["column_index"], row["literal"])
        else:
            cells[key][row["heading"]] = row["literal"]
        headers[key] = row["header_row"]
    complete = {(row["source_id"], row["member_path"]) for row in db.q_raw(
        """select source_id,member_path from source_number_members where case_id=?
           and source_id in (select unnest(?::varchar[]))""", [case, sorted({key[0] for key in keys})])}
    # A member completed without its unnamed cells read (H1, review of
    # df74368) states unknown unnamed text: None, never "none".
    known = unnamed_read_members(case, {key[0] for key in keys})
    found = {}
    for key in keys:
        if key in headers:
            found[key] = (headers[key], *stored_numbers(cells[key]),
                          stored_unnamed(unnamed[key]) if key[:2] in known else None)
        elif key[:2] in complete:
            found[key] = (None, {}, {}, () if key[:2] in known else None)
    return found


def _replay_owners(replayed, row_bytes, created):
    """``{flow: (posting, position)}``: the posting of this file that keeps a flow several of its postings replay.

    ``replayed``: ``(posting, position, replayed flow or None)`` of one file.
    Under the former reading two rows ruling D3 books apart could be folded
    into one flow; uploaded again, the posting of the row that wrote the
    flow keeps it (else the first), and the others are booked apart again.
    """
    found = defaultdict(list)
    for posting, pos, fid in replayed:
        if fid is not None:
            found[fid].append((posting, pos))
    return {fid: next((entry for entry in entries if fid in created.get(row_bytes(entry[1]), ())), entries[0])
            for fid, entries in found.items()}


class _UnionFind:
    """Rows of one file proved one posting; each class is named by its first position."""

    def __init__(self):
        self.parent = {}

    def find(self, item):
        self.parent.setdefault(item, item)
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left, right):
        left, right = self.find(left), self.find(right)
        if left != right:
            self.parent[max(left, right)] = min(left, right)


FORMER_NOTES = {
    "merged": ("本行与同表第{row}行在旧版判重下记为同一条流水；按现行规则（D3）两行各计一笔，本次重导另行登记。"
               "旧导入里本行的重复关联在同一原件、同一物理行时随之改挂（回执 rows_corrected），旧回执不改（{policy}）。"),
    "split": ("本行与同表第{row}行按现行规则（D3）为一笔，旧版导入时各自成笔。已登记的不改写，本次分别复用了原来的流水："
              "撤回这份原件在本案的各次导入后重新导入，即按一笔计入（{policy}）。"),
}


def _former_note(plan, pos, row, kind):
    """Say on a row uploaded again that the flow it replays was decided under the former reading (D3)."""
    note = FORMER_NOTES[kind].format(row=row, policy=SOURCE_REFERENCE_POLICY)
    details = plan["records"][pos - 1]["details"]
    if note not in details.get("reason", ""):
        details["reason"] = (details.get("reason", "") + " " + note).strip()


# What D3 wrote on rows of one file it kept apart ("按各自原行分别登记"); a row
# written as a repeat, or kept for all its fact-equal rows, no longer says so.
_APART_NOTE = re.compile(r"同表另有规范字段相同的原行[^。]*按各自原行分别登记[^。]*。")


def _drop_apart_notes(details):
    if (reason := details.get("reason")) and _APART_NOTE.search(reason):
        details["reason"] = _APART_NOTE.sub("", reason).strip()


def _forget_same_ledger_repeats(plan):
    """Undo what an earlier binding of this plan marked as same-ledger repeats (I7)."""
    for pos, (_anchor, proof) in (plan.pop(same_ledger_repeat.PLAN_KEY, None) or {}).items():
        details = plan["records"][int(pos) - 1]["details"]
        details.pop(same_ledger_repeat.DETAIL_FIELD, None)
        text = same_ledger_repeat.note(proof)
        if text in (details.get("reason") or ""):
            details["reason"] = details["reason"].replace(text, "").strip()


def _historical_matching(reuses, candidates, order):
    """Maximize explained postings of one file without losing a confirmed reuse.

    Give each D3 posting its original flow first. An augmenting path from
    a possible repeat can move a reuse only to another fully verified D3
    alternative, and never leaves a previously matched posting unmatched.
    """
    from app.mirror_pairs import _kuhn
    graph = {("flow", fid): [fid, *order(other)] for fid, other in reuses.items()}
    confirmed = list(graph)
    reserved = set(reuses)
    for key, possible in candidates.items():
        graph[key] = [*order(possible - reserved), *order(possible & reserved)]
    return _kuhn([*confirmed, *sorted(candidates, key=lambda key: len(graph[key]))], graph)


def _hold_historical_postings(candidates, records, posting, file_of, repeats, held,
                              locked, existing, alternatives, order):
    """A historical flow can explain one posting per physical file (D3).

    Its several sources are not several payments. Conversely every reprint
    of the posting it may explain must follow that posting, including I7.
    """
    groups = defaultdict(dict)
    for pos in sorted(candidates):
        if pos in held or pos in locked or pos in existing:
            continue
        key = posting(repeats[pos][0] if pos in repeats else pos)
        if key[0] == "flow":
            continue  # A confirmed match already accounts for this posting.
        physical = file_of(records[pos].member)
        positions, possible = groups[physical].setdefault(key, ([], set()))
        positions.append(pos)
        possible.update(candidates[pos])
    reserved = defaultdict(lambda: defaultdict(list))
    for pos, fid in {**existing, **locked}.items():
        if pos in records and pos not in held and (physical := file_of(records[pos].member)) in groups:
            reserved[physical][fid].append(pos)
    for physical, pending in groups.items():
        reuses = {}
        for fid, positions in reserved[physical].items():
            # A physical replay, a unique match, or a print without its own
            # proof of interchangeability fixes the whole posting in place.
            if any(pos in locked or pos not in alternatives for pos in positions):
                reuses[fid] = set()
                continue
            other = set(alternatives[positions[0]])
            for pos in positions[1:]:
                other.intersection_update(alternatives[pos])
            reuses[fid] = other - {fid} if fid in other else set()
        possible = {key: targets for key, (_, targets) in pending.items()}
        for key, selected in _historical_matching(reuses, possible, order).items():
            if key[0] != "flow":
                held.update(pending[key][0])
            elif selected != key[1]:
                for pos in reserved[physical][key[1]]:
                    existing[pos] = selected


def _same_ledger_repeats(plan, incoming, by_position, held, copies, actual, records, *, evidence, container,
                         historical, implicit, alternatives, file_of, order):
    """Write rows the balance proves repeats of one posting of their own ledger as its duplicates (I7).

    Runs after ruling D3 has decided this upload's postings (aliases and links
    on the plan) and before the rows of a repeated member follow their first
    copy. A candidate is a row of a fact-equal group of this upload (every
    mapped fact, the balance included), in one member, under one own account,
    readable and identical in every original cell. This includes columns
    without a heading, notes, log and voucher numbers. D3 may already
    have made some of them one posting. ``same_ledger_repeat.repeats`` decides
    over each own ledger stream; a row it leaves out follows its kept row as a
    copy does, so every writer and carrier links it to the kept row's flow.
    """
    keys = plan.get("_card_posting_keys", {})
    existing = plan.get("_card_existing_postings", {})
    linked = plan.get("_trial_occurrence_links", {})

    def posting(pos):
        """The posting a row is written as (``importer.commit_rows`` and its staged writer)."""
        if (fid := linked.get(pos) or existing.get(pos)) is not None:
            return ("flow", fid)
        alias, row = keys.get(pos), by_position[pos]
        if alias and alias[0] == DISTINCT_REFERENCE:
            return ("distinct", alias[1])
        if evidence:
            return ("occurrence", *(alias[1:3] if alias else (row.get("_occurrence_key"), row.get("_occurrence_scope"))))
        if container:
            return ("record", alias[0] if alias else row.get("_source_posting_record_key", row.get("_record_key")))
        return ("ledger", importer._posting_key(row, default_currency="CNY"), row.get("self_account") or "")

    # A value the reading cannot read is a breakpoint where it is read
    # (``same_ledger_repeat.moment``, ``movement``, ``decimal``); anything else
    # raising here is a defect, never a silent "nothing folded" (review of
    # 01cc5d6f, M2).
    found, content, peers = _find_same_ledger_repeats(plan, incoming, by_position, held, copies, actual, records, posting)
    if historical:
        from .imports import READING_HISTORY_LINKS
        locked = {**implicit, **linked, **plan.get(READING_HISTORY_LINKS, {})}
        _hold_historical_postings(historical, records, posting, file_of, found, held,
                                  locked, existing, alternatives, order)
        if found:
            # An unresolved posting breaks the chain. Only remaining
            # postings can serve as witnesses for a booked repeat.
            found, content, peers = _find_same_ledger_repeats(
                plan, incoming, by_position, held, copies, actual, records, posting)
    if not found:
        return
    # A shared slot is only the multiset alignment between exports. A
    # different member using the slot may report two genuine postings. Only
    # rewrite proved rows of this member. Byte-identical copies follow below
    # in held_rows, after the proofs of all members have been applied.
    plan[same_ledger_repeat.PLAN_KEY] = {pos: [anchor, proof] for pos, (anchor, proof) in sorted(found.items())}
    former = plan.get("_former_fold_rows")
    for anchor in {anchor for anchor, _ in found.values()}:
        # The kept row stands for every fact-equal row of its table only when
        # each of them is now its repeat: D3's "kept apart" note no longer
        # holds then. A fact-equal row kept apart (a differing number, another
        # ledger) still makes the note true.
        if peers[anchor] <= {anchor, *found}:
            _drop_apart_notes(plan["records"][anchor - 1]["details"])
    for pos, (anchor, proof) in sorted(found.items()):
        first = by_position[anchor]
        plan.setdefault("_card_posting_keys", {})[pos] = plan.get("_card_posting_keys", {}).get(anchor) or (
            first.get("_source_posting_record_key", first.get("_record_key")), first.get("_occurrence_key"),
            first.get("_occurrence_scope"), anchor)
        if (fid := existing.get(anchor)) is not None:
            plan.setdefault("_card_existing_postings", {})[pos] = fid
        else:
            plan.get("_card_existing_postings", {}).pop(pos, None)
        if former and pos in former:
            plan["_former_fold_rows"] = former = [item for item in former if item != pos]
        details = plan["records"][pos - 1]["details"]
        # The D3 note that kept this row apart no longer holds.
        if (apart := plan.get("_source_reference_notes", {}).pop(pos, None)) and apart in (details.get("reason") or ""):
            details["reason"] = details["reason"].replace(apart, "").strip()
        details[same_ledger_repeat.DETAIL_FIELD] = same_ledger_repeat.detail(proof)
        _drop_apart_notes(details)
        text = same_ledger_repeat.note(proof)
        if text not in (details.get("reason") or ""):
            details["reason"] = ((details.get("reason") or "") + " " + text).strip()


def _find_same_ledger_repeats(plan, incoming, by_position, held, copies, actual, records, posting):
    """``(found, content, peers)`` for ``_same_ledger_repeats``; reads only.

    ``found``: {left-out position: (kept position, proof)}; ``content``:
    {candidate: cluster}; ``peers``: {candidate: the fact-equal rows of its
    member (its table) in this upload, itself included}.


    Bounded by the candidates: their clusters come from this upload's
    fact-equal groups only, only the members and ledgers holding one are
    read, each record once in physical order through a ``same_ledger_repeat.Stream``
    that keeps the groups a candidate needs, not the ledger; a row's posting
    identity is computed only where it can share a flow with another row.
    """
    content, peers, ledgers, collided = {}, {}, set(), set()
    for group in incoming.values():
        if len(group) < 2:
            continue
        clusters, tables = defaultdict(list), defaultdict(set)
        for item in group:
            pos = item["_source_row"]
            collided.add(pos)
            record = records[pos]
            tables[record.member].add(pos)
            if (pos in held or pos in copies or not item.get("self_account")
                    or record.profile in table.TRIAL_TABLE_PROFILES):
                continue
            original = actual.get((record.member, record.number))
            cells = _repeat_cells(original)
            if cells is None:
                continue
            clusters[record.member, item["self_account"], item.get("currency") or "",
                     importer._posting_key(item, default_currency="CNY"), item.get("self_name") or "", cells].append(pos)
        for key, positions in clusters.items():
            if len(positions) > 1:
                for pos in positions:
                    content[pos] = key
                    peers[pos] = frozenset(tables[key[0]])
                ledgers.add(key[:3])
    if not ledgers:
        return {}, content, peers
    # A member whose balance column is not an ordinary balance (an available
    # balance, say) feeds no chain (``balance_chain.eligible_heading``, D4).
    headings = defaultdict(list)
    for column in plan.get("mapping_evidence", ()):
        if column.get("field") == "balance":
            headings[column.get("member_path")].append(column.get("column"))
    by_member = defaultdict(list)
    for ledger in ledgers:
        if headings.get(ledger[0]) and all(balance_chain.eligible_heading(name) for name in headings[ledger[0]]):
            by_member[ledger[0]].append(ledger)
    if not by_member:
        return {}, content, peers
    streams = {ledger: same_ledger_repeat.Stream() for found in by_member.values() for ledger in found}
    linked = {**plan.get("_trial_occurrence_links", {}), **plan.get("_card_existing_postings", {})}
    # The ledgers of each member holding rows since their last breakpoint: a
    # breakpoint is fed only to them (a stream with nothing open has nothing
    # to cut), so a member of many ledgers costs its rows, not rows x ledgers.
    open_ = defaultdict(set)

    def cut(member, keep=None):
        for ledger in open_[member] - {keep}:
            streams[ledger].feed(same_ledger_repeat.BREAK)
        open_[member] &= {keep}

    for record in plan["records"]:
        member = record["member_path"]
        if member not in by_member:
            continue
        pos = record["record_no"]
        row = by_position.get(pos)
        details = record.get("details") or {}
        if row is None or pos in held:
            if (record["disposition"] not in ("non_transaction", "auxiliary")
                    or balance_chain.reversal_break(details)):
                # A data row that did not become a transaction, or a row of a
                # reversal pair written as non-transaction, cuts every ledger
                # of its member, as the balance chain does.
                cut(member)
            continue
        ledger = (member, row.get("self_account"), row.get("currency") or "")
        # Any booked row of another own ledger (or of none), a candidate
        # ledger's included, lies between two groups of every other ledger of
        # the member: what it moved is not read there, so they break (review
        # of 01cc5d6f, H1: two own numbers may share one running balance).
        cut(member, ledger if ledger in streams else None)
        if ledger not in streams:
            continue
        when, change = same_ledger_repeat.moment(row), same_ledger_repeat.movement(row)
        if (when is None or change is None or balance_chain.reversal_break(details)
                or details.get(balance_chain.BOOK_KIND_FIELD) == balance_chain.LIABILITY_BOOK):
            # Unreadable, a reversal-class row or a liability book: breaks in place (D4).
            cut(member)
            continue
        open_[member].add(ledger)
        # Only a row of a fact-equal group or linked to a flow can share a
        # flow with another row: any other row is a posting of its own.
        identity = posting(pos) if pos in collided or pos in linked else ("row", pos)
        streams[ledger].feed(same_ledger_repeat.Row(
            pos, record["source_row"], when[0], when[1], change, same_ledger_repeat.decimal(row.get("balance")),
            content.get(pos, ("posting", identity)), identity, pos in content, same_ledger_repeat.latest(when[0][1], details)))
    found = {}
    for stream in streams.values():
        found.update(stream.finish())
    return found, content, peers


def held_rows(case, plan, rows, session, snapshot, *, commit=False, excluded=(), check_repeat_v2=False,
              legacy_citations=False, legacy_support=False, legacy_number_bypass=False, legacy_competition=False,
              legacy_literal_numbers=False, legacy_origins=False, legacy_unlinked=False, legacy_replay_hold=False):
    """Rows of this upload to hold, and how the others meet registered flows.

    ``commit``: the binding that writes; only it reads every row's number
    cells for the case (a preview compares registered rows by theirs).
    ``excluded``: registered sources this upload is about to replace (an
    upgrade re-read, app/services/upgrade_reread.py); their rows are not met.
    ``legacy_citations``: reproduce the former one-sided citation reading
    only for historical comparison, never selected by a competitor's age.
    ``legacy_support``: retain the v13 multi-description gate for comparison.
    ``legacy_number_bypass``: reproduce the v13 single-row number exemption for comparison.
    ``legacy_competition``: v14 checked narrow tables pairwise and rejected wide ties.
    ``legacy_literal_numbers``: v15 searched notes literally and required literal equality for one target.
    ``legacy_replay_hold``: v18 held even a separately proved complete physical replay.
    ``legacy_unlinked``: v17 only compared postings with a source link.
    ``legacy_origins``: v16 required a live imported link even for a proved full copy.
    """
    check_support = not (legacy_citations or legacy_support)
    index_secondary = check_support and not legacy_number_bypass
    check_competition = index_secondary and not legacy_competition
    legacy_literal_numbers = legacy_literal_numbers or not check_competition
    plan.pop("_card_posting_keys",None)
    plan.pop("_card_existing_postings",None)
    plan.pop("_card_review_notes",None)
    plan.pop("_card_conflict_notes",None)
    plan.pop("_source_reference_notes",None)
    plan.pop(_REFERENCE_HOLDS,None)
    plan.pop(NUMBER_CELLS,None)
    plan.pop(NUMBER_MEMBERS,None)
    plan.pop("_former_fold_rows",None)
    plan.pop(FRESH_HOLD,None)
    plan.pop(REPLAY_LINKS, None)
    _forget_same_ledger_repeats(plan)
    plan.pop(same_ledger_repeat.DEFERRED, None)
    plan.pop(same_ledger_repeat.EDGE_CHANGED, None)
    if not rows or not session or session["suffix"] not in SUFFIXES:
        if commit and session and session["suffix"] in SUFFIXES:
            # No comparable row to read: the commit read every member it has
            # (none), so the source records the duplicate reading as one with
            # rows does (table_import.source_readings, upgrade_reread).
            plan[NUMBER_MEMBERS] = []
        return set()
    archived = session["suffix"] in import_originals.ARCHIVE_SUFFIXES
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
    # A single table whose rows meet within their file by ruling D3 (every
    # route and carrier alike): an ordinary table, and a table read through
    # its originals (direct CSV, bank 39-column workbook), which keeps its own
    # rule only for how its rows meet registered rows.
    within = folding or compare_originals
    # An archive keeps each record of a member, but its members meet one
    # another and registered flows as separate files would: a record that
    # reads as every row of a flow, number for number, joins it (B1), so the
    # archive, its members and a table meet alike in any order and carrier
    # (reviews of e40a2ed item 1 and 6f70b3c items 1 and 2).
    record_b1 = pending_kind(plan["profile"]) == "record"
    # This upload's tables, decoded once for the cells and the competing rows.
    decoded = {}
    if commit and (folding or container or evidence or compare_originals or plan["profile"] in _BY_ORIGINALS):
        # Every table, archive member and evidence table registers the cells
        # a later import or the same-side analysis compares (M5, review
        # item 9): a restored package then reads as the originals did.
        _capture_numbers(plan, session, snapshot, decoded)
    incoming = defaultdict(list)
    for row in rows:
        # The guard only acts on a comparable monetary observation in this
        # case, with its own clock basis and at least one known endpoint: an
        # account, or only a name (H4: ruling D3 never depends on accounts).
        if row.get("currency") and (row.get("payer_account") or row.get("payee_account")
                                    or row.get("payer_name") or row.get("payee_name")):
            incoming[_key(row)].append(row)
    if not incoming:
        return set()
    args = [list(x) for x in zip(*incoming)]
    from . import withdrawn_observations
    unlinked = {} if legacy_origins or legacy_literal_numbers or legacy_unlinked else withdrawn_observations.unlinked(case, args)
    fields = (*table.STORED_FLOW_FIELDS, "self_account", "self_name")
    select = ",".join("v." + name for name in fields)
    # Preserve the active source link: neither an unlinked legacy display
    # row nor another case can nominate a posting.
    # Resolve the narrow matching keys before reading any journal JSON.
    # On a large prior batch, hashing the complete journal can exhaust the
    # buffer budget even for a preview that has no overlapping postings.
    omitted = " and f.source_id not in (select unnest(?::varchar[]))" if excluded else ""
    cursor = db.con().execute(f"""
        with selected as materialized (
        select v.case_id,v.id,{select},f.source_id,f.source_row,f.disposition link_disposition
        from flows v semi join (
          select unnest(?::boolean[]) is_utc,unnest(?::timestamp[]) tm,
            unnest(?::decimal(38,2)[]) amt,unnest(?::varchar[]) cur,
            unnest(?::varchar[]) payer,unnest(?::varchar[]) payee
        ) w on (v.trade_time_utc is not null)=w.is_utc and coalesce(v.trade_time_utc,v.trade_time)=w.tm
          and v.amount=w.amt and v.currency=w.cur
          and coalesce(v.payer_account,'')=w.payer and coalesce(v.payee_account,'')=w.payee
        join flow_sources f on f.case_id=v.case_id and f.flow_id=v.id
        join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
        where v.case_id=? {omitted}
        )
        select v.id,{select},s.source_id,s.parser_version,r.member_path,m.sha256,r.source_row,
               json_exists(r.details_json,'$.source_text_bindings'),
               s.filename,s.sheet,s.row_kind,s.sha256,m.encoding,r.record_key,
               json_extract_string(r.details_json,'$.occurrence_scope'),
               json_exists(r.details_json,'$.{table.VERIFIED_REFERENCE_OCCURRENCE}'),v.link_disposition,
               json_exists(r.details_json,'$.{same_ledger_repeat.DETAIL_FIELD}'),
               coalesce(
                   try(json_extract_string(json_extract_string(r.details_json,'$.table_structure_basis'),
                                           '$.duplicate_support.observed_sha256')),
                   json_extract_string(r.details_json,'$.flow_sha256'))
        from import_records r
        join selected v on r.case_id=v.case_id and r.source_id=v.source_id and r.record_no=v.source_row
        join import_sources s on s.case_id=v.case_id and s.source_id=v.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path and m.role='table'
        where r.case_id=? and r.disposition in ('imported','duplicate')""",
        [*args, case, *([sorted(excluded)] if excluded else []), case])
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
    # Registered flows a row was written onto as a same-ledger repeat (I7): each
    # member's rows on such a flow are prints of its one posting (``print_sets``).
    repeat_flows = set()
    linkable = table_archive.SUPPORTED_PROFILES | table.SUPPORTED_PROFILES
    precedence = {profile: index for index, profile in enumerate(table_archive.PROFILE_PRECEDENCE)}
    while batch := cursor.fetchmany(1024):
        for fid, *values in batch:
            prior = dict(zip(fields, values[:len(fields)]))
            (src, version, member, sha, number, alternate,
             filename, sheet, row_kind, source_sha, encoding, record_key, declared, voucher, link,
             repeated, observed) = values[len(fields):]
            if (key := _key(prior)) not in incoming:
                continue
            if link == "imported":
                created[sha, number].add(fid)
            # P5 can promote the surviving duplicate to imported. The
            # observation still belongs to this physical row, not the role.
            prior["_observed_sha256"] = observed
            if repeated:
                repeat_flows.add(fid)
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
            if same_side_kind(version) and not voucher:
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
    dependent = (set() if legacy_origins or legacy_literal_numbers or legacy_unlinked
                 else withdrawn_observations.dependent_positions(case, plan))
    collisions = {key for key, group in incoming.items()
                  if len(group) > 1 or key in history or key in read_only or key in unlinked or dependent}
    if not collisions:
        return set()
    members = {m["member_path"]:m["sha256"] for m in plan["members"]}
    docs = {d["member_path"]:d for d in plan["documents"]}
    positions = (item["_source_row"] for key in collisions for group in (incoming[key], read_only[key]) for item in group)
    collision_records, wanted = _collision_records(plan, positions)
    unreadable_here, unreadable_old, joined_old, joined_here = set(), defaultdict(set), defaultdict(set), set()
    actual = _original_rows(session, members, docs, wanted, plan["profile"], snapshot, exclusivity=True, decoded=decoded,
                            readings=table.source_readings(plan), unreadable=unreadable_here,
                            joined=joined_here, merged=plan_merged_columns(plan), require_complete=commit and archived,
                            legacy_citations=legacy_citations, index_secondary=index_secondary,
                            legacy_literal_numbers=legacy_literal_numbers)
    structure = table.table_structure_reading
    descriptions = structure.description_regions(plan)
    former_descriptions = set()
    earlier_readings = set()
    old = {}
    other_number_columns = set()
    for src, (prior_members, positions, profile) in previous.items():
        saved = db.q_raw("""select * from import_sessions
            where case_id=? and import_id=? and stage='done'""", [case,src])
        if not saved and profile not in table.READING_PROFILES:
            continue
        readings = _registered_readings(saved[0] if saved else {"import_id": src})
        if profile in table.READING_PROFILES and readings.get(structure.RECEIPT_KEY) in structure.POLICIES[:3]:
            earlier_readings.add(src)
        if descriptions and profile in table.READING_PROFILES and readings.get(structure.RECEIPT_KEY) in (
                None, *structure.POLICIES[:4]):
            former_descriptions.add(src)
        if not saved:
            continue
        receipt = json.loads(saved[0]["result_json"] or "{}")
        documents = {d["member_path"]:d for d in (receipt.get("table_summary") or {}).get("documents", ())}
        if saved[0]["source_state"] == "retained":
            old[src] = _original_rows(saved[0], prior_members, documents, positions, profile, snapshot, exclusivity=True,
                                      readings=readings, unreadable=unreadable_old[src], joined=joined_old[src],
                                      merged=source_merged_columns(case, src), legacy_citations=legacy_citations,
                                      index_secondary=index_secondary, legacy_literal_numbers=legacy_literal_numbers)
        # A missing member's receipt can identify a second number column,
        # never its value. Keep this veto local to the row's header region.
        for path, numbers in positions.items():
            doc = documents.get(path, {})
            headers = doc.get("header_rows") or []
            for number in numbers:
                if (path, number) in old.get(src, {}):
                    continue
                index = bisect_right(headers, number) - 1
                if index < 0:
                    continue
                header = headers[index]
                labels = (doc.get("region_columns") or {}).get(str(header))
                if index == 0 or labels == "same_as_first":
                    labels = doc.get("columns")
                if not labels or any(_issued(table._norm(name)) and name != doc.get("mapping", {}).get("trade_no")
                                     for name in labels):
                    other_number_columns.add((src, path, number))
    # Named holds only reach the plan when there are some: a plan this check
    # leaves unchanged stays a pure preview, eligible for reuse at commit.
    hold_reasons = {}
    member_order = {entry["member_path"]: order for order, entry in enumerate(plan["members"])}
    roles=defaultdict(lambda: defaultdict(set))
    for column in plan.get("mapping_evidence",()):
        roles[column["member_path"],column["header_row"]][column["field"]].add(column["column_index"]-1)
    # A package carries the source mapping, but no session or model receipt.
    # It can identify an alternative reading, never authorize a duplicate.
    previous_summaries, before_code = {}, set()
    if previous:
        for source in db.q_raw("""
                select source_id, mapping_json, readings_json from import_sources
                where case_id=? and source_id in (select unnest(?::varchar[]))""", [case, sorted(previous)]):
            mapping = json.loads(source["mapping_json"] or "{}")
            if (heading := mapping.get("summary")) and optional_summary_heading(heading):
                previous_summaries[source["source_id"]] = table._norm(heading)
            if (posting_identity_version(source["readings_json"]) < 9
                    and _TRANSACTION_CODE not in map(table._norm, mapping.values())):
                before_code.add(source["source_id"])
    chosen_summaries = {(e["member_path"], e["header_row"]): table._norm(e["column"])
                        for e in plan.get("mapping_evidence", ()) if e["field"] == "summary"
                        and e["basis"] in ("model_agreed", "manual_override") and optional_summary_heading(e["column"])}

    def omitted_summary(item, member, original, prior, src, old_member, old_number):
        """Only one mapping adopted the value of the other file's sole description."""
        if bool(item.get("summary")) == bool(prior.get("summary")):
            return False
        if prior.get("summary"):
            heading = previous_summaries.get(src)
            unused, text = original, prior["summary"]
        else:
            heading = original and chosen_summaries.get((member, original[0]))
            unused, text = old.get(src, {}).get((old_member, old_number)), item["summary"]
        # Compare the mapped number separately, as the B1 number vector
        # does. One stated and one missing is possible, never a replay.
        if (not heading or any((item.get(k) or "") != (prior.get(k) or "") for k in ("self_account", "self_name"))
                or (stated_trade_no(item) and stated_trade_no(prior) and item["trade_no"] != prior["trade_no"])
                or importer._posting_key({**item, "summary": prior.get("summary")}, default_currency="CNY")[1:]
                != importer._posting_key(prior)[1:]):
            return False
        if not unused or unused[2] is None:
            # When the earlier unassigned cell cannot be recovered, the
            # newly selected summary cannot prove a second posting.
            return True
        headers, values = unused[2]
        index = _unused_summary_column(headers, unused[10])
        return index is not None and index < len(values) and _cell_literal(values[index]) == text

    # Every issued number and row ordinal read here, of this upload (source
    # ``None``) and of registered rows: the same-side analysis reads them
    # from the case instead of the originals (``app.same_side_pairs``).
    read = dict(plan.get(NUMBER_CELLS) or {})
    for (path, number), original in actual.items():
        cells = _unmapped_cells(original, frozenset().union(*roles.get((path, original[0]), {}).values())) if original else None
        if cells is not None and (found := number_cells(cells)):
            read[number_key(None, path, number)] = [original[0], len(original[2][0]), [list(cell) for cell in found]]
    # Number cells stored for registered rows (M5): an import reads them
    # instead of the originals, so a cleaned original or a package-restored
    # source compares as it did when it was imported.
    stored = _stored_numbers(case, [(entry[2], entry[3], entry[5]) for key in collisions for entry in history.get(key, ())])
    for src, rows_read in old.items():
        for (path, number), original in rows_read.items():
            cells = _unmapped_cells(original, frozenset())
            if src in before_code:
                # A member marked complete before v9 may still state this
                # number in its verified original, even beside unnamed text.
                named = _named_cells(original, frozenset()) if cells is None else (cells, ())
                if named and _TRANSACTION_CODE in named[0]:
                    if cells is None:
                        cells = {_TRANSACTION_CODE: named[0][_TRANSACTION_CODE]}
                    key = src, path, number
                    if key in stored and _TRANSACTION_CODE not in stored[key][1]:
                        stored[key][1].update(_issued_numbers({_TRANSACTION_CODE: cells[_TRANSACTION_CODE]}))
            if cells is not None and (found := number_cells(cells)):
                read[number_key(src, path, number)] = [original[0], len(original[2][0]), [list(cell) for cell in found]]
    plan[NUMBER_CELLS] = read
    # The registered flows of one kind are taken in the stable order of their
    # original rows (source digest and size, member path and digest, physical
    # row), never by flow ID, so the multiset alignment (D3) does not depend
    # on the order of imports, a withdrawal and upload again, or a package.
    from app import same_side_pairs
    stable = same_side_pairs.stable_keys(case, sorted({entry[0] for key in collisions for entry in history.get(key, ())}))

    def in_stable_order(fids):
        return sorted(fids, key=lambda fid: (fid not in stable, stable.get(fid, ()), fid))

    held = set()
    historical = defaultdict(set)
    summary_questions = set()
    # Some exact reuses are left to the writer, without a plan override.
    # They have already consumed a flow of this file's multiset too.
    implicit = {}
    alternatives = {}
    # Rows held for a reason of their own (card sets deferred, a joined-back
    # text met again), never relabelled as unreadable.
    decided = set()
    groups = {}
    member_groups = {}
    # {position: its posting's root}: rows released from an unproved-copy hold (item 1).
    unproved = {}
    linked = plan.get("_trial_occurrence_links", {})
    # Registered archive members and evidence tables whose bytes a member of
    # this upload may repeat (item 3), beside ordinary standalone CSVs.
    archived_sources = {src for src, (_, _, profile) in previous.items() if pending_kind(profile) == "record"}
    # A member of this upload byte-identical to an earlier member of it is
    # that original uploaded again (Codex recheck of 99d0198, item 3): each
    # of its rows follows the same physical row of the first copy, whatever
    # the carrier. {position: the first copy's position}.
    first_copy, all_copies, copied_rows = {}, {}, set()
    if container or evidence:
        for member_row in plan["members"]:
            # Only table members (an evidence plan's ``transaction``) are copies
            # of one another: an unreadable, empty or metadata member (role
            # ``attachment``, no rows) shares a digest with any other empty
            # file and is never a first copy.
            if member_row.get("role", "table") in ("table", "transaction"):
                first_copy.setdefault(member_row["sha256"], member_row["member_path"])

    by_position = {row["_source_row"]: row for row in rows}

    def file_of(member):
        """The physical file a member belongs to (H2): every sheet of one workbook is one file."""
        if not container and not evidence:
            return ""
        return table.archive_workbook_path(member) or member

    terminal_repeats = set()
    isolated = former_isolated = None

    def reprint(first, second):
        """The one call of the balance proof (D3): row ``second`` a reprint of row ``first``."""
        nonlocal isolated, former_isolated
        if isolated is None:
            isolated = _isolated_edge_positions(plan, by_position, incoming)
        proved = _balance_proves_one_posting(plan, by_position, min(first, second), max(first, second), actual, isolated)
        if check_repeat_v2 and proved is not False and by_position[first].get("self_account"):
            # v3 only narrows a clock. An opening fold or closing hold is
            # new exactly when v2 allowed a third row inside the pair's
            # interval, including the witness itself or a distant competitor.
            if former_isolated is None:
                former_isolated = _isolated_edge_positions(
                    plan, by_position, incoming, latest=partial(same_ledger_repeat.latest, compact=False))
            if first not in former_isolated or second not in former_isolated:
                plan[same_ledger_repeat.EDGE_CHANGED] = True
        if proved is None:
            terminal_repeats.add(max(first, second))
        if not proved and by_position[first].get("balance") not in (None, "") and by_position[first].get("self_account"):
            # A pre-I7 preview folded equal balances here even when the ledger
            # actually moved twice. Its confirmation must not silently split them.
            plan[same_ledger_repeat.DEFERRED] = True
        return proved

    def settled(relation, pos, peer_pos):
        """A within-file relation with its balance question answered: None (one posting) or the fallback.

        ``("one", columns)`` (M1) is one posting; the later row's explanation
        names the cells that differ.
        """
        if relation is not None and relation[0] == "one":
            later, earlier = max(pos, peer_pos), min(pos, peer_pos)
            cells = "、".join(f"C{column}「{name}」" for name, column in relation[1][:8])
            note = (f"同表第{collision_records[earlier].number}行与本行本笔编号相同、规范字段相同，"
                    f"未映射的原格{cells}原值不同，按同一编号记为一笔（{SOURCE_REFERENCE_POLICY}）。")
            details = plan["records"][later - 1]["details"]
            if note not in details.get("reason", ""):
                details["reason"] = (details.get("reason", "") + " " + note).strip()
            return None
        if relation is None or relation[0] != "balance":
            return relation
        if reprint(pos, peer_pos):
            return None
        return "apart", relation[1], relation[2]

    def foldable(item, fid):
        # A standalone table folds a row without a number into a flow that
        # holds a verified voucher only when the row is verified the same way.
        return bool(stated_trade_no(item) or fid not in vouchered
                    or collision_records[item["_source_row"]].verified)

    physical_replays = {}
    for key in collisions:
        group = incoming[key]
        contested = {}
        present = []
        for item in group:
            record = collision_records[item["_source_row"]]
            member, number = record.member, record.number
            present.append((item, member, number, actual.get((member,number))))
        authorized = {item["_source_row"] for item in group}
        comparison = list(present)
        for item in read_only[key]:
            record = collision_records[item["_source_row"]]
            member, number = record.member, record.number
            comparison.append((item,member,number,actual.get((member,number))))
        membership, established, deferred = _card_sets(comparison, roles, plan, collision_records)
        held.update(deferred & authorized)
        decided.update(deferred & authorized)
        # A misaligned line joined back on import (F23) carries a text rebuilt
        # from split cells: a row differing from it only in a text column
        # (摘要 货款，首付 beside 货款,首付) is neither the same row nor proof of
        # another payment, whichever side was joined back, a registered row
        # or one of this upload, and two members of one upload alike: the
        # later row stays pending (F74).
        ordered = sorted(present, key=lambda entry: (member_order.get(entry[1], 0), entry[2]))
        # Every scan below of the earlier rows reads only other members' rows,
        # and its answer does not depend on order: kept by member, one
        # member's rows never scan one another (a single table is linear).
        earlier = defaultdict(list)
        for item, member, number, _original in ordered:
            foreign = [entry for path, entries in earlier.items() if path != member for entry in entries]
            earlier[member].append((item, member, number, _original))
            mine = (member, number) in joined_here
            if any(((entry[3], entry[5]) in joined_old.get(entry[2], ()) or mine)
                   and _text_only_difference(item, entry[1]) for entry in history.get(key, ())) or any(
                    peer_member != member and (mine or (peer_member, peer_number) in joined_here)
                    and _text_only_difference(item, peer)
                    for peer, peer_member, peer_number, _ in foreign):
                held.add(item["_source_row"])
                decided.add(item["_source_row"])
                continue
            # A row stating the same real transaction number as an earlier
            # member of this upload or a registered row, apart only in its
            # text (摘要, 说明), may be the same payment: held, never counted
            # again, in every carrier (rulings of 2026-12-09/10 on the T3
            # merge; review of ec995dc, medium 1). Without such a number,
            # two members meet under the guard below, as two uploads do.
            # A row that has a registered row (or an earlier member's row) of
            # the very same facts is that row again: the copy and duplicate
            # rules decide it, never this hold (review of e90e99eb: two rows of
            # one file under one number, 货款 and 退款, uploaded again).
            stated = stated_trade_no(item)
            own_facts = importer._row_key(item, default_currency="CNY")
            same_row = (any(importer._row_key(entry[1], default_currency="CNY") == own_facts
                            for entry in history.get(key, ()))
                        or any(peer_member != member and importer._row_key(peer, default_currency="CNY") == own_facts
                               for peer, peer_member, _, _ in foreign))
            if stated and not same_row and (
                    any(peer_member != member and stated_trade_no(peer) == stated
                        and _text_only_difference(item, peer) for peer, peer_member, _, _ in foreign)
                    or any(stated_trade_no(entry[1]) == stated and _text_only_difference(item, entry[1])
                           and not omitted_summary(item, member, _original, entry[1], entry[2], entry[3], entry[5])
                           for entry in history.get(key, ()))):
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
        places = {(member, number): item["_source_row"] for item, member, number, _ in present}
        copies = {item["_source_row"]: places[first_copy[members[member]], number]
                  for item, member, number, _ in present
                  if first_copy.get(members.get(member), member) != member
                  and (first_copy[members[member]], number) in places}
        all_copies.update(copies)
        # A registered physical row arriving again is written as a duplicate
        # of its flow. It competes with neither the other rows of an archive
        # nor the other sources of that flow; a further row stays guarded.
        replays = _registered_replays([entry for entry in present if entry[0]["_source_row"] not in held
                                       and entry[0]["_source_row"] not in copies],
                                      history.get(key, ()), members, journal, ordinary, rank, container, foldable,
                                      archived_sources, created, copied_rows) if replayable else {}
        if key in unlinked and not legacy_replay_hold:
            # Keep the group map itself: a later check can invalidate a replay.
            physical_replays[key] = replays
        if container:
            # Another member path of the same bytes is no record key the
            # writer reuses: name the flow.
            for pos, fid in replays.items():
                plan.setdefault("_card_existing_postings", {})[pos] = fid
        # The same trial original through its other entry is already bound
        # to its one proved flow and written as that flow's duplicate.
        bound = {item["_source_row"]: linked[item["_source_row"]] for item in group
                 if item["_source_row"] in linked and item["_source_row"] not in held}
        signatures, twin_rows = {}, {}
        # Rows of a standalone table kept apart from a fact-equal row of their
        # own file or of the case, each with the note saying why: {position:
        # its numbers}. ``one``: rows of this file proved one posting (D3),
        # joined into postings below. ``reading``: how a row of a standalone
        # table meets the registered flows of its facts, ``(replayed flow,
        # flows it reads as row for row, all flows of its facts)``.
        separate, one, reading = {}, _UnionFind(), {}
        # Rows held because a source read through its originals states their
        # numbers and its originals do not prove them a copy (item 1).
        unproved_here = set()

        def separated(pos, numbers, cited, where, note=None, basis=None, pending=True):
            """Keep a row apart: a payment of its own unless a registered flow of its kind takes it below.

            ``basis``: ``possible`` (the pair is left to the user, the canvas
            dot, unless ``pending`` is false: a row carrying a verified voucher,
            or beside one), ``apart`` (D3: two rows of one file without a
            number or a balance proving them one) or None (numbers differ).
            """
            separate[pos] = numbers
            cells = "、".join(f"R{number}C{column}「{name}」" for name, column in cited[:8])
            plan.setdefault("_source_reference_notes", {})[pos] = note or (
                f"{where}另有规范字段相同的原行，"
                + (f"未映射的原格{cells}所载编号可能相同、无从证明" if basis == "possible" else
                   "两行均未载出具方编号，余额也不能证明是重复打印" if basis == "apart" else
                   f"未映射的原格{cells}所载编号不同")
                + ("，按各自原行分别登记" if basis != "possible" else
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

        # The rows of this group by their facts, in their order (``present``
        # indices), and the rows whose original is unreadable in an archive
        # or read in alternate columns: only these can meet a row of other
        # facts below, so a row is compared with its fact class and these,
        # never with every row of its key (same pair, time and amount).
        alike_rows, loud_rows = defaultdict(list), []
        for index, (row_here, _, _, original_here) in enumerate(present):
            alike_rows[facts(row_here)].append(index)
            if _alternate(original_here, None) or archived and original_here is None:
                loud_rows.append(index)

        def twins(row, path):
            number = row["_source_row"]
            if number not in twin_rows:
                twin_rows[number] = {present[index][2] for index in alike_rows[facts(row)]
                                     if present[index][1] == path}
            return twin_rows[number]

        def peers_of(item, original):
            """The rows a row may meet in the loop below, in their order.

            A peer of other facts gets no relation; unless sources compare
            their originals, the loop then leaves it at once when neither row
            is unreadable in an archive or read in alternate columns.
            """
            if compare_originals or _alternate(original, None) or archived and original is None:
                return present
            return [present[index] for index in sorted({*alike_rows[facts(item)], *loud_rows})]

        located = {item["_source_row"]: (item, member, original) for item, member, _, original in present}

        def region_mapped(member, original):
            return frozenset().union(*roles.get((member, original[0]), {}).values())

        def registered_numbers(entry):
            """``(header row, issued readings, ordinal readings, unnamed literals)`` of a registered row, None when unknown."""
            _, _, src, old_member, _, old_number, _ = entry
            row = old.get(src, {}).get((old_member, old_number))
            if (src, old_member, old_number) in stored:
                found = stored[src, old_member, old_number]
                if found[3] is None and (named := _named_cells(row, frozenset())) is not None:
                    # Unnamed cells a former build never read: the retained
                    # original states them (H1, review of df74368).
                    found = (*found[:3], _unnamed_texts(named[1]))
                return found
            named = _named_cells(row, frozenset())
            if named is None:
                return None
            cells, unnamed = named
            return row[0], _issued_numbers(cells), _row_ordinals(cells), _unnamed_texts(unnamed)

        def print_sets(entries):
            """A registered flow's rows, each its own set but for the prints of one posting (I7):
            on a flow a row was written onto as a same-ledger repeat, each member's rows print
            its one posting (the repeat, its kept row, and rows of another export aligned with
            either), and the flow is of a row's kind when any one print of each reads as it."""
            sets, single = defaultdict(list), []
            for entry in entries:
                if entry[0] in repeat_flows:
                    sets[entry[2], entry[3]].append(entry)
                else:
                    single.append([entry])
            return single + list(sets.values())

        def unknown_reason(entries):
            """The hold reason beside registered rows whose numbers are unknown (#162): their
            original failed to re-read, else it is gone and their cells were never recorded."""
            return (UNREADABLE_REASON if any(entry[3] in unreadable_old.get(entry[2], ()) for entry in entries)
                    else NUMBER_UNKNOWN_REASON)

        def by_original(entry):
            """Whether a registered row's source decides its duplicates by comparing originals."""
            return previous[entry[2]][2] in table.CSV_DIRECT_ORIGINAL_PROFILES | table.BANK_FEEDBACK39_WORKBOOK_PROFILES

        def serial_decides(item, numbers, heading, candidates):
            """M5 applies only when the stored fields identify a single posting.

            An own serial can be reused. Neither a second posting with these
            facts nor an independent number awaiting comparison is resolved
            by that serial. Multiple supports of one posting are not rivals.
            """
            if len(candidates) != 1 or numbers or trade_role(item.get("trade_no"), numbers, heading) != OWN:
                return False
            [entries] = candidates.values()
            return not any((e[2], e[3], e[5]) in other_number_columns for e in entries)

        def needs_serial(item, original, numbers, counterparts):
            # The ordinary number-vector match can have its own independent
            # issued number. Do not turn that proof, or an unnumbered match,
            # into a claim based on the mapped serial.
            if not check_support or not original or not original[3] or not stated_trade_no(item):
                return False
            serial = _number_reading(item["trade_no"])
            distinct = {(name, value) for name, value in own_readings(numbers).items()
                        if _reading_relation(serial, value) == "distinct"}
            if legacy_number_bypass or not distinct:
                return not distinct
            # B1 already compared the number vectors. Keep that correspondence
            # only if the same own number is independently usable in every
            # physical region. Otherwise require the ordinary serial proof.
            number = collision_records[item["_source_row"]].number
            distinct &= _independent_numbers(original, number, item["trade_no"])
            for other, other_number in counterparts:
                if not distinct:
                    break
                distinct &= _independent_numbers(other, other_number, item["trade_no"])
            return not distinct

        # Replaying the row which originated a posting is conclusive. A
        # duplicate of different bytes, however, can repeat a former bad
        # link made on a reused serial. Check its other supports before the
        # archive record-key and standalone replay shortcuts can use it.
        for pos, fid in replays.items():
            item, member, original = located[pos]
            if (not stated_trade_no(item) or not original
                    or fid in created.get((members[member], collision_records[pos].number), ())):
                continue
            mapped = region_mapped(member, original)
            named = _named_cells(original, mapped)
            if named is None:
                continue
            numbers = _issued_numbers(named[0])
            candidates = defaultdict(list)
            for entry in history[key]:
                if _same_facts(item, entry[1]):
                    candidates[entry[0]].append(entry)
            # A physical copy of a dependent excerpt only replays the
            # excerpt. Its link to a different original must still be proved.
            others = [(old.get(src, {}).get((path, row)), row)
                      for _, _, src, path, sha, row, _ in candidates.get(fid, ()) if sha != members[member]]
            if others and needs_serial(item, original, numbers, others):
                held.add(pos)
                plan.get("_card_existing_postings", {}).pop(pos, None)
                copied_rows.discard(pos)
                contested[pos] = (item, original, key, collision_records[pos].number, True, False, None)
                continue
            for entry in candidates.get(fid, ()):
                if entry[4] == members[member]:
                    continue
                other = registered_numbers(entry)
                if other is None:
                    if serial_decides(item, numbers, _trade_heading(item, original, mapped), candidates):
                        continue
                    hold_reasons[pos] = unknown_reason([entry])
                elif vector_relation(numbers, other[1]) != "distinct":
                    continue
                held.add(pos)
                plan.get("_card_existing_postings", {}).pop(pos, None)
                copied_rows.discard(pos)
                break

        def archive_targets(item, member, number, original, numbers, scope, unnamed=()):
            """The registered flows a record of this upload may join (B1), in their stable order.

            ``("unknown", reason)`` instead when it would join a flow but for a
            registered row whose numbers are unknown (its original cleaned
            before its cells were recorded; F68): the record is held, never
            new (hotfix #162).

            Every row of such a flow reads as the record number for number, no
            row of it is another record of the same member, no institution is
            declared apart and no verified voucher holds it. Which of them the
            record takes is the multiset alignment's choice (D3). ``("held",
            cells)`` instead when a time written otherwise shows another
            differing cell on one of them. A registered copy of the same member
            bytes is that member: its own row is the record's copy, another of
            its rows a sibling record.
            """
            mapped_here = region_mapped(member, original)
            by_flow = defaultdict(list)
            unknown = None
            for entry in history.get(key, ()):
                by_flow[entry[0]].append(entry)
            found_flows = []
            candidates = {}
            for fid, entries in by_flow.items():
                if (fid in vouchered or any(by_original(entry) for entry in entries)
                        or any(facts(item) != (importer._posting_key(entry[1]), entry[1].get("self_account") or "",
                                               entry[1].get("self_name") or "") for entry in entries)
                        or any(entry[4] == members.get(member) and entry[5] != number for entry in entries)
                        or any(_declared(scope) and _declared(scopes.get((entry[2], entry[3], entry[5])))
                               and scopes[entry[2], entry[3], entry[5]] != scope for entry in entries)):
                    continue
                candidates[fid] = entries
            heading = _trade_heading(item, original, mapped_here)
            own_serial = serial_decides(item, numbers, heading, candidates)
            own_numbered = states_own_number(item.get("trade_no"), numbers, heading)
            for fid, entries in sorted(candidates.items()):
                found = [registered_numbers(entry) for entry in entries]
                if (not own_serial and any(numbers_read is None for numbers_read in found)
                        and all(numbers_read is None or vector_relation(numbers, numbers_read[1]) == "same"
                                and (own_numbered or numbers_read[3] == unnamed) for numbers_read in found)):
                    unknown = unknown or unknown_reason(
                        [entry for entry, numbers_read in zip(entries, found) if numbers_read is None])
                    continue
                def reads_as(numbers_read):
                    return (own_serial if numbers_read is None else vector_relation(numbers, numbers_read[1]) == "same"
                            and (own_numbered or numbers_read[3] == unnamed))
                if all(any(reads_as(registered_numbers(entry)) for entry in prints)
                       for prints in print_sets(entries)):
                    # A time written otherwise is one reading only for a copy:
                    # any other cell both name differing, or unreadable, holds
                    # the record as it holds a table's row (item 6).
                    respelled = [_respelled_differences(original, old.get(entry[2], {}).get((entry[3], entry[5])),
                                                        mapped_here)
                                 for entry in entries
                                 if (item.get("trade_time_original") or "") != (entry[1].get("trade_time_original") or "")]
                    if any(cells != [] for cells in respelled):
                        return ("held", next(cells for cells in respelled if cells != []))
                    found_flows.append(fid)
            # A matching flow does not resolve a second indistinguishable
            # candidate whose number evidence is still missing.
            if unknown:
                return ("unknown", unknown)
            return in_stable_order(found_flows)

        # A member of an archive is a file (review of 4720ea7, item 3): inside
        # one table region its rows meet as a standalone table's do (ruling
        # D3). Rows proved one posting, by one issued number or a balance, are
        # one payment (``member_twin``: row -> the first such row); other rows
        # are a payment each; rows under one number whose other cells differ
        # unexplained are held. A member of event-ledger rows keeps each
        # occurrence unless one number or a balance proves them one (below).
        member_twin = {}
        item_of = {item["_source_row"]: item for item, _, _, _ in present}
        place_of = {item["_source_row"]: (item, member, number) for item, member, number, _ in present}
        original_of = {item["_source_row"]: original for item, _, _, original in present}

        def occurrence_row(pos):
            return not container or collision_records[pos].event

        # Pairs of one member's rows the block below decides by ruling D3: the
        # former guard on alternate column readings no longer holds them
        # (H-a, review of 3beacb1), as it never holds a single table's.
        decided_here, aligned_here = set(), set()
        if record_b1 and container:
            regions = defaultdict(list)
            for item, member, number, original in present:
                pos = item["_source_row"]
                if (pos in held or pos in bound or pos in copies or not original or original[2] is None
                        or occurrence_row(pos)):
                    continue
                # Rows of one member in two table regions, and of two sheets of
                # one workbook member, are rows of one file too (H2).
                regions[file_of(member), facts(item)].append((pos, item, member, number, original))
            for rows_here in regions.values():
                rows_here.sort(key=lambda row: row[0])
                relations = {}
                for index, (pos, item, member, number, original) in enumerate(rows_here):
                    for peer_pos, _, peer_member, _, other in rows_here:
                        if peer_pos != pos:
                            decided_here.add((pos, peer_pos))
                            relations[pos, peer_pos] = settled(
                                _unmapped_relation(item, original, other, region_mapped(member, original))
                                if member == peer_member and original[0] == other[0] else
                                _regions_relation(item, original, other, region_mapped(member, original),
                                                  region_mapped(peer_member, other)), pos, peer_pos)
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
                    if told is not None:
                        cited = "、".join(f"R{number}C{column}「{name}」" for name, column in told[2][:8])
                        note = ("同表另有规范字段相同的原行，"
                                + (f"未映射的原格{cited}所载编号可能相同、无从证明，按各自原行分别登记并待核"
                                   if told[0] == "possible" else
                                   "两行均未载出具方编号，余额也不能证明是重复打印，按各自原行分别登记"
                                   if told[0] == "apart" else
                                   f"未映射的原格{cited}所载编号不同，按各自原行分别登记") + f"（{SOURCE_REFERENCE_POLICY}）。")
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
        # as rows of separate files would (ruling D3): each member is a file,
        # its postings of one kind align one to one with the registered flows
        # of that kind in their stable order, and those beyond take new flows,
        # shared with the same posting of the other members (the multiset of
        # the files). ``archive_alias``: record -> the record it is written
        # with; ``archive_join``: record -> flow.
        archive_alias, archive_join = {}, {}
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
                named = _named_cells(original, region_mapped(member, original)) if original else None
                cells, unnamed = named if named is not None else (None, ())
                if cells is not None and pos not in held and pos not in bound and pos not in copies:
                    aligned_here.add(pos)
                if (cells is None or pos in held or pos in bound or pos in member_twin or pos in copies
                        or collision_records[pos].verified):
                    continue
                scope = item.get("_occurrence_scope")
                # A number of the record's own decides before unnamed cells (M-b).
                texts = () if states_own_number(item.get("trade_no"), _issued_numbers(cells), _trade_heading(
                    item, original, region_mapped(member, original))) else _unnamed_texts(unnamed)
                alike[facts(item), tuple(sorted(_issued_numbers(cells).items())), texts,
                      scope if _declared(scope) else None].append(
                    (pos, item, member, number, original, _issued_numbers(cells), scope, _unnamed_texts(unnamed)))
            for records in alike.values():
                records.sort(key=lambda record: record[0])
                # The postings of each member: occurrences of one evidence
                # member under an issued number, or under one balance, are one
                # posting (D3); any other record is a posting of its own (rows
                # one with an earlier row already follow it, ``member_twin``).
                postings = defaultdict(list)
                for record in records:
                    mine = postings[file_of(record[2])]
                    if (mine and occurrence_row(record[0]) and occurrence_row(mine[0][0][0])
                            and (states_own_number(record[1].get("trade_no"), record[5], _trade_heading(
                                record[1], record[4], region_mapped(record[2], record[4])))
                                 or reprint(mine[0][0][0], record[0]))):
                        mine[0].append(record)
                    else:
                        mine.append([record])
                # Slots of this kind: ("flow", registered flow) or ("new", the
                # position of the record a new payment is written with).
                new_slots = []
                for mine in sorted(postings.values(), key=lambda found: found[0][0][0]):
                    used, fixed, again_here, replayed = set(), {}, set(), []
                    # A record uploaded again keeps the flow the writer replays it
                    # onto; with another record of its kind in this upload it is
                    # named here (the writer reuses a flow once per upload).
                    for index, posting in enumerate(mine):
                        for record in posting:
                            found = replays.get(record[0])
                            if found is None and (again := written_again(record[1], record[2], record[3])) is not None:
                                found = again[1]
                                again_here.add(record[0])
                            replayed.append((index, record[0], found))
                    owner = _replay_owners(replayed, lambda pos: (members.get(place_of[pos][1]), place_of[pos][2]), created)
                    for index, pos, found in replayed:
                        if found is None:
                            continue
                        if owner[found][0] != index:
                            # Folded under the former reading with a record this
                            # member now books apart: booked apart again.
                            _former_note(plan, pos, place_of[owner[found][1]][2], "merged")
                            again_here.discard(pos)
                            if replays.pop(pos, None) is not None:
                                plan.get("_card_existing_postings", {}).pop(pos, None)
                            plan.setdefault("_former_fold_rows", []).append(pos)
                            continue
                        if found != replays.get(pos) and len(records) > 1:
                            archive_join[pos] = found
                        if index in fixed and fixed[index] != found:
                            _former_note(plan, pos, place_of[mine[index][0][0]][2], "split")
                        fixed.setdefault(index, found)
                        used.add(("flow", found))
                    for index, posting in enumerate(mine):
                        if index in fixed:
                            # The other records of the posting go where it is replayed.
                            for record in posting:
                                if record[0] in again_here:
                                    implicit[record[0]] = fixed[index]
                                if record[0] not in replays and record[0] not in again_here:
                                    archive_join[record[0]] = fixed[index]
                            continue
                        leader = posting[0]
                        targets = archive_targets(*leader[1:])
                        if targets[:1] == ("unknown",):
                            # A registered row of its facts whose numbers are
                            # unknown: held under its own reason (hotfix #162).
                            for record in posting:
                                held.add(record[0])
                                hold_reasons[record[0]] = targets[1]
                            continue
                        if isinstance(targets, tuple):
                            # Respelled beside a registered row whose other cells differ or
                            # cannot be read: neither a copy nor a payment is proved.
                            for record in posting:
                                plan.setdefault("_card_conflict_notes", {})[record[0]] = _respelled_note(targets[1])
                                plan.setdefault(_REFERENCE_HOLDS, {})[record[0]] = True
                                held.add(record[0])
                            continue
                        slot = next((slot for slot in [("flow", fid) for fid in targets] + new_slots if slot not in used), None)
                        if slot is not None and slot[0] == "new":
                            # Another member's posting of this upload: a time written
                            # otherwise is one reading only for a copy, as beside a
                            # registered row (item 6; M2, review of df74368).
                            first = place_of[slot[1]][0]
                            if ((leader[1].get("trade_time_original") or "") != (first.get("trade_time_original") or "")
                                    and (cells := _respelled_differences(
                                        leader[4], original_of[slot[1]], region_mapped(leader[2], leader[4]))) != []):
                                for record in posting:
                                    plan.setdefault("_card_conflict_notes", {})[record[0]] = _respelled_note(cells)
                                    plan.setdefault(_REFERENCE_HOLDS, {})[record[0]] = True
                                    held.add(record[0])
                                continue
                        if slot is None:
                            slot = ("new", leader[0])
                            new_slots.append(slot)
                        used.add(slot)
                        for record in posting:
                            if slot[0] == "flow":
                                archive_join[record[0]] = slot[1]
                                if len(targets) > 1:
                                    alternatives[record[0]] = targets
                            elif record[0] != slot[1]:
                                archive_alias[record[0]] = item_of[slot[1]]
            # A row one with an earlier row of its member goes where that row
            # goes. A row registered before keeps the flow it is registered on
            # (history is not rewritten): both rows are then named.
            place = {item["_source_row"]: (item, member, number) for item, member, number, _ in present}
            for pos, twin in member_twin.items():
                mine = written_again(*place[pos])
                mine = mine[1] if mine is not None else replays.get(pos)
                theirs = written_again(*place[twin])
                theirs = theirs[1] if theirs is not None else archive_join.get(twin, replays.get(twin))
                if mine is not None:
                    archive_join[pos] = mine
                    if theirs is not None:
                        archive_join[twin] = theirs
                        if theirs != mine:
                            _former_note(plan, pos, place[twin][2], "split")
                    continue
                archive_alias[pos] = archive_alias.get(twin, item_of[twin])
                if theirs is not None:
                    # The first row replays its flow: the row one with it goes there too.
                    archive_join[pos] = theirs
                    if twin in alternatives:
                        alternatives[pos] = alternatives[twin]

        for item, member, number, original in present:
            pos=item["_source_row"]
            if pos in held or pos in copies:
                continue
            anchor=membership.get(pos)
            identity = importer._posting_key(item)
            scope = item.get("_occurrence_scope")
            verified = collision_records[pos].verified
            mapped = frozenset().union(*roles.get((member, original[0]), {}).values()) if original else frozenset()
            # A new posting shared across members has no database ID yet.
            # Keep its proposed leader until both regions have been checked.
            leader = archive_alias.get(pos)
            local_support = False
            if leader is not None and member != place_of[leader["_source_row"]][1]:
                target = leader["_source_row"]
                local_support = needs_serial(item, original, _issued_numbers(_unmapped_cells(original, mapped) or {}),
                                             [(original_of[target], place_of[target][2])])
            for peer, peer_member, _, other in () if pos in bound or container and pos in replays else peers_of(item, original):
                unreadable_member = archived and (original is None or other is None)
                # Fact-equal rows of one standalone table: the cells no field
                # reads say whether they are one posting or two (ruling D3).
                relation = None
                if (within and peer is not item and file_of(member) == file_of(peer_member)
                        and facts(item) == facts(peer)):
                    if not original or not other:
                        # A row that cannot be read is unknown: inside one file
                        # never one posting with another (H3).
                        relation = ("apart", ({}, {}), [])
                    else:
                        # Two regions, or two sheets of one workbook, are one
                        # file read by their numbers (H2).
                        relation = settled(
                            _unmapped_relation(item, original, other, mapped)
                            if member == peer_member and original[0] == other[0] else
                            _regions_relation(item, original, other, mapped, region_mapped(peer_member, other)),
                            pos, peer["_source_row"])
                    if relation is None:
                        one.union(pos, peer["_source_row"])
                if relation is not None and relation[0] == "apart":
                    # Two physical rows of one file, no number and no balance
                    # proving them one: two payments, no dot.
                    separated(pos, relation[1], relation[2], "同表", basis="apart")
                    continue
                if (peer is item or (local_support and peer is leader)
                        or anchor is not None and membership.get(peer["_source_row"]) == anchor
                        or (pos, peer["_source_row"]) in decided_here
                        # Records the archive alignment reads (D3, B1), as a
                        # standalone table's rows are read (M2, review of df74368):
                        # rows of one member only. Two members meet as two
                        # uploads do, under the guard on alternate column
                        # readings (review of ec995dc, medium 1).
                        or container and member == peer_member
                        and pos in aligned_here and peer["_source_row"] in aligned_here
                        or (relation is None and not compare_originals and not unreadable_member
                            and not _alternate(original, other))
                        or _distinct(item, original, peer, other, legacy_citations=legacy_citations)):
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
                        # An archive keeps different physical records by key. It
                        # cannot consume the standalone same-row fold.
                        and (not archived or original[2] != other[2])
                        and (original[2] == other[2]) == (identity == facts(peer)[0])):
                    continue
                # Institutions declared apart keep separate books; verified
                # independent vouchers are kept or folded by their own proof.
                if (evidence and _declared(scope) and _declared(peer.get("_occurrence_scope"))
                        and scope != peer["_occurrence_scope"]
                        or verified and collision_records[peer["_source_row"]].verified):
                    continue
                # A differing issued number or row ordinal outweighs one
                # running balance: the movements between the rows may have
                # restored it.
                if relation is not None and relation[0] in ("distinct", "possible"):
                    separated(pos, relation[1], relation[2], "同表",
                              basis=relation[0] if relation[0] in PENDING_BASES else None,
                              pending=not (verified or collision_records[peer["_source_row"]].verified))
                    continue
                if relation is None and facts(item) == facts(peer) and _one_posting(
                        item, peer, original, other,
                        bool(original and other and member == peer_member and original[0] == other[0]),
                        evidence, container, lambda: twins(item, member),
                        lambda: reprint(pos, peer["_source_row"]), profile=collision_records[pos].profile):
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
            # Named cells, and apart the cells no heading names (H-b): two files'
            # rows whose numbers read alike are one kind only when those state
            # the same text too; otherwise they may hold one number.
            named_here = _named_cells(original, mapped) if folding and original else None
            own_cells, own_unnamed = named_here if named_here is not None else (None, ())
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
                heading = _trade_heading(item, original, mapped)
                own_serial = serial_decides(item, own_numbers, heading, flows)
                own_numbered = states_own_number(item.get("trade_no"), own_numbers, heading)

                def state(entries):
                    """How this row reads against one registered flow; None when only rows of
                    these bytes, decided again by this upload, hold that flow."""
                    found = set()
                    for prints in print_sets(entries):
                        relations = {relation for entry in prints if entry[4] != own_bytes[0]
                                     and (relation := relation_to(entry)) is not None}
                        # One print of a same-ledger repeat that reads as this row is that posting (I7).
                        found |= {"same"} if len(prints) > 1 and "same" in relations else relations
                    if not found:
                        return None
                    if "distinct" in found:
                        return "distinct"
                    if "possible" in found:
                        return "possible"
                    if "unknown" in found:
                        return "unknown"
                    return "same"

                def relation_to(entry):
                    numbers = registered_numbers(entry)
                    # Numbers that can no longer be read are unknown, never
                    # the same and never "no number": nothing can be
                    # compared, so the row is held as an archive record is
                    # (hotfix #162), unless the stored fields decide (M5).
                    relation = (("same" if own_serial else "unknown") if numbers is None
                                else vector_relation(own_numbers, numbers[1]))
                    # A number of the row's own decides before unnamed cells
                    # (M-b); otherwise their text, known or not, must agree.
                    if (relation == "same" and not own_numbered and numbers is not None
                            and _unnamed_texts(own_unnamed) != numbers[3]):
                        relation = "possible"
                    return relation

                replay = replays.get(pos)
                if (replay is not None and replay not in created.get(own_bytes, ())
                        and state(flows.get(replay, ())) not in (None, "same", "unknown")):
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
                                original, old.get(entry[2], {}).get((entry[3], entry[5])), mapped)) != []):
                        plan.setdefault("_card_conflict_notes", {})[pos] = _respelled_note(cells)
                        plan.setdefault(_REFERENCE_HOLDS, {})[pos] = True
                        held.add(pos)
                        break
                if pos in held:
                    continue
                states = {fid: found for fid, entries in flows.items() if fid != replay
                          and (found := state(entries)) is not None}
                numbers = (own_numbers, _row_ordinals(own_cells))
                joinable = in_stable_order(fid for fid, found in states.items() if found == "same")
                if replay is None and "unknown" in states.values():
                    # Beside a registered row of its facts whose numbers are
                    # unknown: held under its own reason, never new (#162).
                    held.add(pos)
                    hold_reasons[pos] = unknown_reason(
                        [entry for fid, found in states.items() if found == "unknown" for entry in flows[fid]
                         if entry[4] != own_bytes[0] and registered_numbers(entry) is None])
                    continue
                # Its replayed flow, else a flow it reads as row for row, is
                # chosen below for the whole file (the multiset alignment).
                reading[pos] = (replay, joinable, len(flows))
                if replay is None and not joinable and states:
                    basis = "possible" if "possible" in states.values() else None
                    # Pending (the dot) only beside a registered row a pending
                    # pair may join, and never for a verified voucher (M4): the
                    # note says what the analysis shows (review item 4).
                    pending = not verified and any(
                        found == "possible" and any((entry[2], entry[3], entry[5]) in pending_rows
                                                    for entry in flows[fid] if entry[4] != own_bytes[0])
                        for fid, found in states.items())
                    cited = [(name, own_cells[name][0] + 1) for name in sorted(own_numbers)] or [
                        (name, own_cells[name][0] + 1) for name in sorted(own_cells) if name in _ROW_ORDINAL]
                    cells = "、".join(f"R{number}C{column}「{name}」" for name, column in cited[:8]) or "（无编号）"
                    separated(pos, numbers, cited, "本案已登记来源", basis=basis, pending=pending, note=None if basis is None else (
                        f"本案已登记来源另有规范字段相同的原行，原格{cells}所载编号与其可能相同、无从证明"
                        + ("，本行按原行另行登记并待核" if pending else
                           "，本行按原行另行登记；本行载有已核凭证，不作同侧待核" if verified else
                           "，本行按原行另行登记；那条记录的来源不参与同侧待核")
                        + f"（{SOURCE_REFERENCE_POLICY}）。"))
            if folding and own_cells is None and pos not in bound and pos not in held:
                # A row whose cells cannot all be read or named (H3): it never
                # joins a registered flow by its numbers, which are unknown,
                # and is pending beside the registered rows of its facts (the
                # analysis links an unread row as "possible"). The same bytes
                # still replay their physical row.
                theirs = {entry[0] for entry in history.get(key, ()) if own == (
                    importer._posting_key(entry[1]), entry[1].get("self_account") or "", entry[1].get("self_name") or "")}
                reading[pos] = (replays.get(pos), [], len(theirs))
                if theirs - {replays.get(pos)} and replays.get(pos) is None:
                    separated(pos, ({}, {}), [], "本案已登记来源", note=(
                        f"本行原格无法读取，编号无从比较：本案已登记来源另有规范字段相同的原行，"
                        f"本行按原行另行登记并待核（{SOURCE_REFERENCE_POLICY}）。"))
            if (within and not folding and pos not in bound and pos not in held and original
                    and original[2] is not None):
                # A table read through its originals: D3 decides its rows within
                # the file; how they meet registered rows stays its own rule, an
                # original equal cell for cell (the same member and region) is a
                # copy of that registered row. Its postings take those copies'
                # flows one to one, as any file's postings take their kind's.
                ours = [entry for entry in history.get(key, ()) if own == (
                    importer._posting_key(entry[1]), entry[1].get("self_account") or "", entry[1].get("self_name") or "")]
                copied = {entry[0] for entry in ours
                          if entry[3] == member and (other := old.get(entry[2], {}).get((entry[3], entry[5])))
                          and other[0] == original[0] and other[2] is not None and other[2] == original[2]}
                reading[pos] = (replays.get(pos), in_stable_order(copied - {replays.get(pos)}),
                                len({entry[0] for entry in ours}))
            if pos in archive_join:
                plan.setdefault("_card_existing_postings", {})[pos] = archive_join[pos]
            if pos in archive_alias:
                plan.setdefault("_card_posting_keys", {})[pos] = (
                    leader["_record_key"], leader.get("_occurrence_key"), leader.get("_occurrence_scope"), leader["_source_row"])
                if local_support:
                    held.add(pos)
                    target = leader["_source_row"]
                    _, path, row = place_of[target]
                    entries = [(target, leader, None, path, members[path], row, False)]
                    # Same row and group proof as for a registered posting.
                    # The leader position is local and must never be written
                    # as a flow ID.
                    peers = [r for r in group if r is not leader and r["_source_row"] not in copies]
                    match, _ = support_decision(item, original, entries, {None: actual}, peers, read_only[key],
                                                by_numbers=True)
                    if match is not None:
                        member_groups.setdefault(original[9], []).append((pos, target, number, entries))
                    continue
            # Item 5 (Codex recheck of 99d0198): a source read through its
            # originals, or a trial table, compares originals only to prove its
            # own rows copies of registered rows. Beside such a row, or as such
            # a row, numbers decide as for any table: a number shared and the
            # same holds the row (unproved copy), a different or possibly
            # different one makes a payment of its own, in either order.
            special_here = plan["profile"] in _BY_ORIGINALS
            own_all = (None if not original else _issued_numbers(
                _unmapped_cells(original, frozenset() if special_here else mapped) or {}))
            historical_numbers = None
            met_apart = False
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
                # A flow B1 joins by its numbers is joined only after the proofs
                # below: where either carrier reads its text otherwise, the row
                # must prove its support cell for cell (``support_decision``),
                # else it stays pending as it did before B1 (ruling 2026-12-09,
                # b). A registered row whose original can no longer be read is
                # not joined by its number cells alone: the proofs run on what
                # is left (its stored number cells, this upload's full text),
                # and the one its stored cells cannot decide holds the row as
                # ``registered_original_unreadable`` (ruling 2026-12-09, 2).
                by_numbers = (folding and pos in reading and previous[src][2] not in _BY_ORIGINALS
                              and fid in reading[pos][1])
                if ((pos in separate or folding and pos in reading and previous[src][2] not in _BY_ORIGINALS
                     and not by_numbers)
                        and own == (importer._posting_key(prior), prior.get("self_account") or "",
                                    prior.get("self_name") or "")):
                    # Decided above, flow by flow (B1, D3): by its numbers, by
                    # the stored own transaction number beside cells that can no
                    # longer be read (M5), or as unknown itself (H3).
                    continue
                # Across uploads an archive record beside a registered row of
                # other stored facts keeps the guard on alternate column
                # readings: two exports of the same rows whose summaries read
                # differently (an extra 交易说明 or 备注 column) are held, never
                # booked twice (hotfix #162, test_overlap_reading_context; the
                # skip 55788b2 added is withdrawn). Within one upload the
                # alignment of its members decides (M2 of df74368).
                # An original that can no longer be read is needed only when the
                # stored fields cannot decide (M5): fields that already differ
                # (a summary, a name, the transaction number) decide as they
                # would beside a readable original, without it.
                stored_apart = own != (importer._posting_key(prior), prior.get("self_account") or "",
                                       prior.get("self_name") or "")
                unavailable = not stored_apart and (
                    (archived and original is None) or (other is None and original and original[4]))
                prior_needs_original = previous[src][2] in table.CSV_DIRECT_ORIGINAL_PROFILES | table.BANK_FEEDBACK39_WORKBOOK_PROFILES
                # A longer export can repeat a row that v4 left without a
                # summary. Treat the newly read text as an alternate reading,
                # never proof of another payment. Exact member replays were
                # checked by _bind_reading_history before this comparison.
                extra_description = (src in former_descriptions and original and (member, original[0]) in descriptions
                                     and item.get("summary") and not prior.get("summary")
                                     and own == (importer._posting_key({**prior, "summary": item["summary"]}),
                                                 prior.get("self_account") or "", prior.get("self_name") or ""))
                # An adopted optional column and its unassigned original
                # compete for the same slot, subject to every issued number
                # and to the file's independent posting count below.
                optional = stored_apart and omitted_summary(item, member, original, prior, src, old_member, old_number)
                # An old blank and the same original's newly read value do
                # not distinguish two postings. A duplicate can outlive the
                # first batch. Its observation may veto a second booking,
                # never authorize a link, even after a package round trip.
                observed = prior["_observed_sha256"]
                additions = (stored_apart and (observed or src in earlier_readings)
                             and historical_additions(item, prior))
                same_observation = (additions and observed == table.flow_digest(item)
                                    and observed != table.flow_digest(prior))
                if optional or extra_description or same_observation or (additions and src in earlier_readings):
                    # Compare every named number first. A different number
                    # overrides a shared one. Only this payment's own number
                    # can flag a repeat despite differences in unnamed cells.
                    numbers = registered_numbers((fid, prior, src, old_member, sha, old_number, alternate))
                    previous_numbers = numbers[1] if numbers else {}
                    if historical_numbers is None:
                        named = _named_cells(original, frozenset() if special_here else mapped)
                        historical_numbers = _issued_numbers(named[0]) if named is not None else {}
                    if _shared_relation(historical_numbers, previous_numbers) == "distinct":
                        continue
                    if optional and (bool(stated_trade_no(item)) != bool(stated_trade_no(prior))
                                     or numbers is not None and vector_relation(
                                         historical_numbers, previous_numbers) == "possible"):
                        # The optional label cannot turn a B1 pending pair
                        # into a hold. Leave the writer's exact reuses alone.
                        if not verified and (src, old_member, old_number) in pending_rows:
                            summary_questions.add(pos)
                        continue
                    if (optional or extra_description or same_observation or other is None or other[2] is None
                            or any(key_role(name) == OWN and previous_numbers.get(name) == value
                                   for name, value in historical_numbers.items())
                            or trade_role(item.get("trade_no"), historical_numbers,
                                          _trade_heading(item, original, mapped)) == OWN
                            or _same_historical_cells(original, other, mapped)):
                        historical[pos].add(fid)
                        continue
                if (not compare_originals and not prior_needs_original and not alternate and not unavailable
                        and not _alternate(original, other)):
                    # Text layout controls text comparison, not the authority
                    # of a mapped number. Check actual proposed joins only;
                    # preserve B1 separations and physical origin replays.
                    if not (by_numbers or archive_join.get(pos) == fid):
                        continue
                    # A pairwise match cannot by itself exclude another
                    # posting of these facts, even on a single-description table.
                    competing = (check_competition and by_numbers and reading[pos][2] > 1
                                 and stated_trade_no(item) and original and original[3] is not None)
                    if not competing and not needs_serial(item, original, own_all, [(other, old_number)]):
                        continue
                    if other is None and src not in old and not original[4]:
                        # M5: no retained original and no description columns.
                        # A retained original which failed verification is not M5.
                        continue
                if _distinct(item, original, prior, other, legacy_citations=legacy_citations):
                    continue
                # An equal row in a different export cannot stand in for
                # its whole region when proving a numbered support. A true
                # physical replay remains independent of this proof.
                if identity == importer._posting_key(prior) and (
                        (member, members.get(member), number) == (old_member,sha,old_number)
                        or not archived and original and other and member == old_member and original[0] == other[0]
                           and original[2] is not None and original[2] == other[2]
                           and (legacy_citations or not (original[3] or other[3]))):
                    continue
                special_pair = special_here or previous[src][2] in _BY_ORIGINALS
                if special_pair and (pos in replays or pos in reading and (
                        reading[pos][0] is not None or reading[pos][1])):
                    # A row that replays its registered physical row, or that
                    # its file proves a copy of a registered row of its kind,
                    # is that row again: a duplicate there, never a payment
                    # pending beside another flow (review of 3beacb1, B1).
                    continue
                if special_pair and (sha, old_number) == (members.get(member), number):
                    # The same physical row of the same bytes, registered
                    # through an entry that reads it otherwise (a directory
                    # resolves its accounts, F62): a copy, never a new payment.
                    # Held until one reading serves both entries.
                    plan.setdefault("_card_conflict_notes", {})[pos] = SAME_ORIGINAL_NOTE
                    held.add(item["_source_row"])
                    break
                if special_pair and _shared_relation(
                        own_all, (registered_numbers((fid, prior, src, old_member, sha, old_number, alternate))
                                  or (None, None))[1]) != "same":
                    met_apart = True
                    continue
                held.add(item["_source_row"])
                contested[item["_source_row"]]=(item,original,key,number,by_numbers,
                                                by_numbers and (other is None or other[2] is None),
                                                (src, old_member))
                if special_pair:
                    unproved_here.add(item["_source_row"])
                elif other is None and registered_numbers((fid, prior, src, old_member, sha, old_number, alternate)) is None:
                    # The registered row's original cannot be read and its
                    # numbers were never recorded: the hold names it (#162).
                    hold_reasons[item["_source_row"]] = (UNREADABLE_REASON if old_member in unreadable_old.get(src, ())
                                                        else NUMBER_UNKNOWN_REASON)
                break
            if met_apart and pos not in held:
                note = (f"本案已登记来源（或本行来源）按原件判重，规范字段相同的原行所载编号不同或可能不同、无从证明是同一行，"
                        f"本行按原行另行登记（{SOURCE_REFERENCE_POLICY}）。")
                if within:
                    if pos not in separate:
                        separated(pos, (own_all or {}, {}), [], "本案已登记来源", note=note, pending=False)
                else:
                    plan.setdefault("_card_posting_keys", {})[pos] = (
                        DISTINCT_REFERENCE, _reference_token([own_all or {}, {}]), None, pos)
                    plan.setdefault("_former_fold_rows", []).append(pos)
                    details = plan["records"][pos - 1]["details"]
                    if note not in details.get("reason", ""):
                        details["reason"] = (details.get("reason", "") + " " + note).strip()
        # The postings of a standalone table (ruling D3): rows proved one
        # posting share one, any other row is a posting of its own. The file's
        # postings of one kind (equal facts and numbers) align one to one with
        # the registered flows of that kind, taken in their stable order (the
        # multiset of the files): a row uploaded again first keeps the flow its
        # physical row is registered on, each other posting takes the first
        # flow of its kind the file has not taken, and those beyond add
        # payments. Rows of a member in another table region share its file.
        if within:
            classes = defaultdict(list)
            for pos in reading:
                if pos not in held:
                    classes[one.find(pos)].append(pos)
            postings = {min(found): sorted(found) for found in classes.values()}
            by_facts = defaultdict(list)
            for leader in sorted(postings):
                by_facts[facts(located[leader][0])].append(leader)
            for leaders in by_facts.values():
                # Slots: ("flow", registered flow) or ("new", the leader of a
                # posting whose new payment a posting of another member shares).
                new_slots, assigned, notes, refolded = [], {}, {}, set()
                # One physical file at a time (H2): every sheet of a workbook
                # is one file, so its postings never share a flow.
                for physical in sorted({file_of(located[leader][1]) for leader in leaders}):
                    mine = [leader for leader in leaders if file_of(located[leader][1]) == physical]
                    used = set()
                    owner = _replay_owners([(leader, pos, reading[pos][0]) for leader in mine for pos in postings[leader]],
                                           lambda pos: (members.get(located[pos][1]), collision_records[pos].number),
                                           created)
                    for leader in mine:
                        for pos in postings[leader]:
                            replay = reading[pos][0]
                            if replay is None:
                                continue
                            if owner[replay][0] != leader:
                                # Folded under the former reading with a row this
                                # file now books apart: booked apart again, and the
                                # former link follows it (``correct_former_folds``).
                                _former_note(plan, pos, collision_records[owner[replay][1]].number, "merged")
                                refolded.add(pos)
                                continue
                            if leader in assigned and assigned[leader] != ("flow", replay):
                                _former_note(plan, pos, collision_records[leader].number, "split")
                            assigned.setdefault(leader, ("flow", replay))
                            used.add(("flow", replay))
                    for leader in mine:
                        if leader in assigned:
                            continue
                        joinable = reading[leader][1]
                        slot = next((slot for slot in [("flow", fid) for fid in joinable] + new_slots if slot not in used), None)
                        if slot is None:
                            slot = ("new", leader)
                            new_slots.append(slot)
                            if joinable:
                                notes[leader] = len(joinable)
                        assigned[leader] = slot
                        used.add(slot)
                # A lone posting the writer's own fold places as chosen keeps
                # the plan of a preview the pure parse it was (import_preview_cache).
                lone = leaders[0]
                if (len(leaders) == 1 and not any(pos in separate for pos in postings[lone])
                        and (assigned[lone][0] == "new" and not reading[lone][2]
                             or assigned[lone][0] == "flow" and reading[lone][2] == 1)):
                    if (historical or summary_questions) and assigned[lone][0] == "flow":
                        for pos in postings[lone]:
                            implicit[pos] = assigned[lone][1]
                    continue
                for leader in leaders:
                    if leader in notes:
                        separated(leader, None, [], "本案已登记来源", note=(
                            f"本案已登记来源有规范字段与编号都相同的流水 {notes[leader]} 条，已由本表同类的其他各行逐一对应；"
                            f"两份流水按多重集对齐（每种相同的行取两份中出现次数的较大值），本行另行登记（{SOURCE_REFERENCE_POLICY}）。"))
                    slot = assigned[leader]
                    token = hashlib.sha256(json.dumps(["d3-posting", slot[1] if slot[0] == "new" else leader]).encode()).hexdigest()
                    for pos in postings[leader]:
                        if pos in refolded:
                            plan.setdefault("_former_fold_rows", []).append(pos)
                        fid = (reading[pos][0] if reading[pos][0] is not None and pos not in refolded else
                               slot[1] if slot[0] == "flow" else None)
                        if fid is not None:
                            plan.setdefault("_card_existing_postings", {})[pos] = fid
                            if reading[pos][0] is None and len(reading[pos][1]) > 1:
                                alternatives[pos] = reading[pos][1]
                        # The writer keeps one flow per posting of these facts.
                        plan.setdefault("_card_posting_keys", {})[pos] = (DISTINCT_REFERENCE, token, None, pos)
        for pos in sorted(separate):
            if pos in held:
                continue
            # A row kept apart may still be linked, from an earlier import of
            # the same original, to the flow a former rule folded it into.
            plan.setdefault("_former_fold_rows", []).append(pos)
            if within and pos not in reading:
                # A row this binding keeps apart outside the postings above
                # (its cells unread): a flow of its own, or its replayed one.
                if replays.get(pos) is not None:
                    plan.setdefault("_card_existing_postings", {})[pos] = replays[pos]
                plan.setdefault("_card_posting_keys", {})[pos] = (
                    DISTINCT_REFERENCE, _reference_token([separate[pos][0] if separate[pos] else {}, {"#": str(pos)}]), None, pos)
            details = plan["records"][pos - 1]["details"]
            note = plan.get("_source_reference_notes", {}).get(pos)
            if note and note not in details.get("reason", ""):
                details["reason"] = (details.get("reason", "") + " " + note).strip()
        # A posting may outlive the upload that booked it. Only check
        # competing postings without a live origin. Do not promote an
        # excerpt, change the original disposition or seed replay ownership.
        direct = set()
        if contested and not (legacy_literal_numbers or legacy_origins):
            missing = set()
            for _, _, key, _, by_numbers, _, _ in contested.values():
                if not by_numbers:
                    continue
                entries = history.get(key, ())
                ids = {entry[0] for entry in entries}
                if len(ids) > 1:
                    ids.difference_update(f for f, _, _, _, sha, n, _ in entries if f in created.get((sha, n), ()))
                    missing.update(ids)
            if missing:
                from . import duplicate_support
                direct = duplicate_support.direct_copies(case, missing, excluded=excluded, originals=old)
        for pos,(item,original,key,number,by_numbers,unread,registered_member) in contested.items():
            entries = history.get(key, ())
            competing = by_numbers and len({entry[0] for entry in entries}) > 1
            if competing:
                # A match needs a unique proposal from the complete number
                # vectors and an actual origin for every posting. Dependent
                # excerpts cannot supply one another's missing evidence.
                origins = {f for f, _, src, path, sha, n, _ in entries
                           if f in created.get((sha, n), ()) or (src, path, n, f) in direct}
                by_numbers = (check_competition and pos in reading and len(reading[pos][1]) == 1
                              and all(entry[0] in origins for entry in entries))
            fid, reason = support_decision(item, original, entries, old, incoming[key], read_only[key],
                                           by_numbers=by_numbers, legacy_citations=legacy_citations)
            if fid is not None:
                if competing:
                    if fid != reading[pos][1][0]:
                        continue
                    entries = [entry for entry in entries if entry[0] == fid]
                # Unique or repeated, an identifier is released only when its
                # rows correspond one to one across both originals.
                _, region, column, literal = original[8], *original[9]
                groups.setdefault((id(region), column, literal), (region, column, literal, []))[3].append(
                    (pos, fid, number, entries))
            elif reason == "short_reference":
                plan.setdefault("_card_conflict_notes",{})[pos]=SHORT_REFERENCE_NOTE
            if fid is None and unread and pos not in hold_reasons and not _member_has_cells(case, *registered_member):
                # The registered member was read whole but kept no number
                # cell at all (a family table whose number columns are all
                # mapped, F74): nothing tells, the numbers are unknown
                # (coordinator ruling 2026-12-09 on the T3 merge, item 2).
                hold_reasons[pos] = NUMBER_UNKNOWN_REASON
            if fid is None and unread and pos not in hold_reasons:
                # A row held beside a registered row whose numbers were never
                # recorded keeps overlap_number_unknown (#162, F74) above.
                # A row B1 would join beside a registered row whose original
                # can no longer be read: its stored number cells hold neither
                # the registered headings nor its other literals, so the
                # column proofs (and the same-original proof above) lack
                # evidence. Held under that name (ruling 2026-12-09, 2).
                hold_reasons[pos] = UNREADABLE_REASON
        # The rows of this file proved one posting share one release below.
        unproved.update((pos, one.find(pos)) for pos in unproved_here)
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
    for (region, column, literal), claims in member_groups.items():
        if (not any(target in held for _, target, _, _ in claims)
                and _group_bijection(region, column, literal, claims, {None: actual})):
            for pos, _, _, _ in claims:
                held.discard(pos)
    # Item 1 (coordinator ruling 2026-12-04): a row the originals did not prove
    # a copy of under the same numbers is not held in silence. It is a payment
    # of its own, pending beside that row (the same-side dot, ``unproved``).
    for pos, root in sorted(unproved.items()):
        if pos not in held:
            continue
        held.discard(pos)
        if not container and not evidence:
            plan.setdefault("_card_posting_keys", {})[pos] = (
                DISTINCT_REFERENCE, hashlib.sha256(json.dumps(["d3-unproved", root]).encode()).hexdigest(), None, pos)
        note = (f"本案已登记来源（或本行来源）按原件判重，规范字段相同的原行所载编号相同，原件比对未能证明本行是那一行的副本："
                f"本行按原行另行登记，与那一行同侧待核（{SOURCE_REFERENCE_POLICY}）。")
        details = plan["records"][pos - 1]["details"]
        if note not in details.get("reason", ""):
            details["reason"] = (details.get("reason", "") + " " + note).strip()
    for pos in terminal_repeats - held:
        held.add(pos)
        plan.setdefault("_card_conflict_notes", {})[pos] = (
            "本行与前行逐格相同，账簿在此中断，缺少后续余额来核实是否为重复打印，本行待核。")
    # Rows of one own ledger at one moment the balance proves repeats of one
    # posting follow their kept row (I7), before copies follow theirs.
    _same_ledger_repeats(plan, incoming, by_position, held, all_copies, actual, collision_records,
                         evidence=evidence, container=container, historical=historical, implicit=implicit,
                         alternatives=alternatives, file_of=file_of, order=in_stable_order)
    # The rows of a repeated member go where the first copy's rows went.
    for pos, leader in sorted(all_copies.items()):
        if leader in held:
            held.add(pos)
            continue
        copied_rows.add(pos)
        if leader in plan.get("_former_fold_rows", ()):
            plan["_former_fold_rows"].append(pos)
        if (existing := plan.get("_card_existing_postings", {}).get(leader)) is not None:
            plan["_card_existing_postings"][pos] = existing
        first = by_position[leader]
        plan.setdefault("_card_posting_keys", {})[pos] = plan.get("_card_posting_keys", {}).get(leader) or (
            first.get("_source_posting_record_key", first["_record_key"]), first.get("_occurrence_key"),
            first.get("_occurrence_scope"), leader)
    for pos in sorted(summary_questions - held - copied_rows):
        if pos in implicit or pos in linked or pos in plan.get("_card_existing_postings", {}):
            continue
        note = "两份原行的摘要采用范围不同，编号不足以确认同笔，本行按原行另行登记并待核。"
        details = plan["records"][pos - 1]["details"]
        if note not in details.get("reason", ""):
            details["reason"] = (details.get("reason", "") + " " + note).strip()
    for pos in sorted(copied_rows - held):
        details = plan["records"][pos - 1]["details"]
        if COPY_NOTE not in details.get("reason", ""):
            details["reason"] = (details.get("reason", "") + " " + COPY_NOTE).strip()
    # A row held because the original it met no longer decodes (a registered
    # source's row, or this upload's own member) says so (F74); a row held for
    # any other reason keeps its own code.
    for key, items in incoming.items():
        against = any(entry[3] in unreadable_old.get(entry[2], ())
                      and old.get(entry[2], {}).get((entry[3], entry[5])) is None for entry in history.get(key, ()))
        for item in items:
            pos = item["_source_row"]
            if pos not in held or pos in hold_reasons or pos in decided:
                continue
            record = collision_records[pos]
            own = record.member in unreadable_here and actual.get((record.member, record.number)) is None
            if against or own:
                hold_reasons[pos] = UNREADABLE_REASON
    if dependent:
        for pos, record in collision_records.items():
            if ((members[record.member], record.number) in dependent
                    and pos not in plan.get("_card_existing_postings", {}) and pos not in implicit):
                held.add(pos)
                hold_reasons.setdefault(pos, NUMBER_UNKNOWN_REASON)
    # A legacy observation may still count while its source is uncertain.
    # Its absence from the journal is never proof of a second payment.
    for key, booked in unlinked.items():
        for item in incoming.get(key, ()):
            pos = item["_source_row"]
            if any(importer._posting_key(item) == importer._posting_key(prior)
                   and (not item.get("self_account") or not prior.get("self_account")
                        or item["self_account"] == prior["self_account"]) for prior in booked):
                if pos not in held and (fid := physical_replays.get(key, {}).get(pos)) is not None:
                    record = collision_records[pos]
                    member, number = record.member, record.number
                    previous_link = plan.get("_card_existing_postings", {}).get(pos, fid)
                    if (previous_link == fid and implicit.get(pos, fid) == fid
                            and _proven_replay(item, fid, member, number, members[member], history[key],
                                              actual, old, journal, created, case, excluded)):
                        plan.setdefault("_card_existing_postings", {})[pos] = fid
                        plan.setdefault(REPLAY_LINKS, {})[pos] = fid
                        continue
                held.add(pos)
                hold_reasons.setdefault(pos, NUMBER_UNKNOWN_REASON)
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
        # Read with their unnamed cells (``_named_cells``), or named whole.
        db.x("""insert or ignore into source_number_unnamed(case_id,source_id,member_path)
                select ?,?,unnest(?::varchar[])""", [case, source_id, complete])
    return len(values)


def unnamed_read_members(case, sources):
    """``{(source, member)}`` whose unnamed cells are known.

    Marked when read, holding a stored one, or a complete member of a source
    whose readings record a duplicate reading that reads them (B1 of the
    review of 1866aa1: a restored package needs no layer for them).
    """
    if not sources:
        return set()
    readers = unnamed_read_sources(case, sources)
    found = {(row["source_id"], row["member_path"]) for row in db.q_raw(
        """select source_id,member_path from source_number_unnamed where case_id=? and source_id in (select unnest(?::varchar[]))
           union select distinct source_id,member_path from source_number_cells
           where case_id=? and source_id in (select unnest(?::varchar[])) and kind=?""",
        [case, sorted(sources), case, sorted(sources), UNNAMED])}
    if readers:
        found |= {(row["source_id"], row["member_path"]) for row in db.q_raw(
            "select source_id,member_path from source_number_members where case_id=? and source_id in (select unnest(?::varchar[]))",
            [case, sorted(readers)])}
    return found


_READER_REPEATED = re.compile(r" \[列\d+\]$")


def may_hold_unnamed(columns):
    """Whether a member's document labels may stand for a blank or repeated heading of its original.

    The reader labels a blank heading 未命名列N and each column of a repeated
    heading "name [列N]" (``table_import._columns``), so the labels decide
    only which members to read: what is unnamed is read from the original
    header itself, by ``_named_cells`` (``_heading_plan``), at capture as at
    import (H1 of the review of 1866aa1). A member whose labels show no such
    mark has none.
    """
    names = [table._norm(name) for name in columns]
    return (any(not name or name.lower().startswith("unnamed") or re.fullmatch(r"未命名列\d+", name)
                or _READER_REPEATED.search(str(raw)) for raw, name in zip(columns, names))
            or len(set(names)) < len(names))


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
        ), chosen as materialized (
          select l.*,f.case_id,f.self_account,f.self_name,f.payer_account,f.payer_name,f.payee_account,f.payee_name
          from flows f join (select l.* from links l join shared using(flow_id)) l on f.id=l.flow_id
          where f.case_id=? and coalesce(f.self_account,'')<>''
        )
        select l.flow_id,l.source_id,l.withdrawn,l.disposition,r.member_path,r.source_row,m.sha256,r.details_json,
               s.mapping_json,s.parser_version,s.sha256 source_sha256,s.size_bytes,
               l.self_account,l.self_name,l.payer_account,l.payer_name,l.payee_account,l.payee_name
        from import_records r right join chosen l
          on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.record_no
        join import_sources s on s.case_id=l.case_id and s.source_id=l.source_id
        left join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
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
