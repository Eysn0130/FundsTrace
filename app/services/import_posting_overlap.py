"""Separate a comparable registered posting from evidence of its original row."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from decimal import Decimal
from contextlib import nullcontext
from functools import lru_cache, partial
from itertools import chain, combinations
import base64
import datetime as dt
import hashlib
import json
import re
import unicodedata
from pathlib import PurePosixPath
from typing import NamedTuple
from zipfile import BadZipFile

from app import account_keys, balance_chain, bank_posting_pairs, counterparty, db, evidence_resolution, import_originals, import_staging, importer, pdf_tables, rar_archive, same_ledger_repeat, table_archive, table_import as table, time_precision
from app.source_ledger import FIELD as SOURCE_LEDGER_FIELD
from app.table_cancellation_links import ordinary_csv_member
from .cases import ServiceError


HOLD = "_description_overlap_holds"
BASIS = "同案可比原行的来源范围仍待核"
SUPPORT_NOTE = ("同案已有同一账面观察。本行原格与已登记来源逐栏一致，原号在本表区唯一且未被其他原格引用，"
                "作为该观察的另一独立来源，不新增资金。")
BALANCE_COPY_NOTE = "与已登记来源同账户、同一秒、同金额、同方向且交易后余额相同，是同一笔的另一份导出，不新增资金。"
# A member byte-identical to a registered source, or to another member of the
# same upload, under another path: the same original uploaded again (Codex
# recheck of 99d0198, item 3). Its rows replay their physical rows and say so.
COPY_NOTE = "本行所在文件与已登记来源或本次上传的另一成员字节相同，是同一原件再上传：按物理行复用那一行的流水，不新增资金。"
# The same physical row of the same bytes registered through an entry that
# reads it otherwise (F62): never a second payment, held until one reading.
SAME_ORIGINAL_NOTE = ("本行与已登记来源的同一物理行字节相同，是同一原件经另一入口再上传；两个入口对它的读法不同（F62），"
                      "不能记为那一行的重复，暂不新增资金，待核。")
_TABLE_SUFFIXES = {".csv", ".tsv", ".txt", ".xls", ".xlsx"}
# Every format whose rows the repeat check compares. A format that is imported
# and missing here is held (UNCHECKED_REASON), never counted unchecked.
SUFFIXES = _TABLE_SUFFIXES | rar_archive.ARCHIVE_SUFFIXES
_MEMBER_KINDS = object()  # Key of ``decoded``: archive member -> the reader its bytes chose.
_TEXT = {"summary", "channel"}
# A registered row whose numbers are unknown (its original cleaned before its
# number cells were recorded) decides no join: the record is held, not new.
NUMBERS_UNKNOWN = object()
# Holds that name their own reason instead of conflicting_field (``HOLD_REASONS``
# on the plan: row -> code). Neither adds money nor joins a flow.
NUMBER_UNKNOWN_REASON = "overlap_number_unknown"
UNREADABLE_REASON = "registered_original_unreadable"
ANSWERED_REASON = "direction_answered_elsewhere"
UNCHECKED_REASON = "repeat_check_unavailable"
BALANCED_REASON = "direction_balanced_elsewhere"
HOLD_REASONS = "_overlap_hold_reasons"
BALANCED_HERE = "_direction_by_balance_here"  # on the plan: it holds a row that goes by its own balances against another
HOLD_TEXTS = {
    NUMBER_UNKNOWN_REASON: "已登记的同一行缺少编号证据，无法判断是否同一笔。本行待核，不新增资金。",
    UNCHECKED_REASON: "本格式的原件尚不能核对是否重复计入。原件已保留，本行待核，不新增资金。",
    UNREADABLE_REASON: "已登记原件按其读法回读失败，无法与本行比对。本行待核，不新增资金。",
    ANSWERED_REASON: "同一笔的另一行已由用户指定相反的收付方向。本行待核，不新增资金；那一行改回或撤回后，请重新导入本文件。",
    BALANCED_REASON: "另一份文件里也有这一笔，两份的收付方向相反，其中一份是按余额变动计入的。本行待核，不新增资金；撤回其中一份后，请重新导入另一份。",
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
    """Whether two rows of one side differ, but only in their summary or channel text. The payer's own record and
    the payee's are two records of the transfer, whatever each writes for its text: neither waits for the other."""
    sides = _own_side(row), _own_side(prior)
    if None not in sides and sides[0] != sides[1]:
        return False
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
        return table._excel(raw, suffix, mark_errors=True, pdf=True)


class _DecodedSheets(dict):
    """Decoded sheets one binding reads again, up to ``KEPT_BYTES`` of originals; the oldest go first."""
    KEPT_BYTES = 16 * 1024 * 1024

    def __init__(self):
        super().__init__()
        self._sizes = {}

    def keep(self, key, sheets, size):
        self[key], self._sizes[key] = sheets, size
        while len(self._sizes) > 1 and sum(self._sizes.values()) > self.KEPT_BYTES:
            oldest = next(iter(self._sizes))
            del self[oldest], self._sizes[oldest]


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

    def sheets_of(leaf, read, kind):
        if decoded is None:
            return _decode_table(read(), kind, profile, readings)
        key = leaf, kind, profile, recorded
        if key not in decoded:
            raw = read()
            decoded.keep(key, sheets := _decode_table(raw, kind, profile, readings), len(raw))
            return sheets
        return decoded[key]

    if suffix not in rar_archive.ARCHIVE_SUFFIXES:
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
    kinds = {} if decoded is None else decoded.setdefault(_MEMBER_KINDS, {})
    stream.seek(0)
    with import_originals.ArchiveMembers(stream) as archive:
        for leaf in sorted(leaves):
            if table_archive.member_reading(leaf) not in _TABLE_SUFFIXES | {".pdf"} | set(table_archive.table_xls.READING_NAMES):
                continue
            try:
                if leaf in kinds and (leaf, kinds[leaf], profile, recorded) in decoded:
                    sheets = decoded[leaf, kinds[leaf], profile, recorded]
                else:
                    with archive.open(leaf) as payload:
                        raw = payload.read()
                    # The reader the import chose for this member: by its leading bytes for a workbook name.
                    kind = ".xls" if pdf_tables.is_pdf(raw) else table_archive.member_reading(leaf, raw[:4096])
                    if kind not in _TABLE_SUFFIXES:
                        continue
                    sheets = sheets_of(leaf, lambda: raw, kind)
                    kinds[leaf] = kind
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

    def settled(self):
        """Every row of the region has its status: only the places of its identifiers are asked for later."""
        self.cells = self.cited = self.addressed = None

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
    version = saved.get(structure.RECEIPT_KEY, request.get(structure.SESSION_KEY))
    if type(version) is int and 1 <= version <= len(structure.POLICIES):
        readings[structure.RECEIPT_KEY] = structure.POLICIES[version - 1]
    if saved.get(table.CELL_READING_RECEIPT_KEY, request.get(table.CELL_READING_KEY)) == table.CELL_READING_VERSION:
        readings[table.CELL_READING_RECEIPT_KEY] = table.cell_reading_policy(table.CELL_READING_VERSION)
    return readings


def _region_header(document, rows, first):
    """A region's header as the import read it: under a row naming the parties, both rows together (F82)."""
    structure, head = table.table_structure_reading, rows[first - 1]
    text = lambda row: [table._text(cell) for cell in row or ()]
    upper = rows[first - 2] if first > 1 else None
    if not structure.stated_totals_and_parties() or not structure.party_upper_row(upper, head, table._text):
        return head
    own = document.get("upper_header_row")
    if own and own < len(rows) and (text(rows[own - 1]), text(rows[own])) == (text(upper), text(head)):
        labels = [str(label).removesuffix(f" [列{place}]") for place, label in enumerate(document.get("columns") or (), 1)]
        if len(labels) >= len(head):
            return labels
    elif own == first:
        return head
    return structure.party_header(upper, head, 0, (), table._text) or head


def _row_numbers_named(headings, rows, first, times=(), postings=None):
    """The headings of a region, each number column that only counts its rows under the name of a row number."""
    if not table.table_structure_reading.counted_rows():
        return headings
    names = [table._norm(heading) for heading in headings]
    free = [name for name in _ROW_ORDINAL_NAMES if name not in names]
    named = list(headings)
    for index, name in enumerate(names):
        if free and name not in names[:index] and _issued(name) and table.counts_rows(rows, first, index, times, postings):
            named[index] = free.pop(0)
    return tuple(named)


def _formula_columns(columns):
    """Fields adopting stored formula values and those used for text alone in this region."""
    adopted, texts, other = set(), set(), set()
    for field, items in columns.items():
        if field == "feedback_reason":
            continue
        indices = {item["index"] for item in items if isinstance(item.get("index"), int)}
        adopted.update(indices)
        (texts if field in _TEXT else other).update(indices)
    return frozenset(adopted), frozenset(texts - other)


def _original_rows(session, members, docs, wanted, profile, snapshot, *, exclusivity=False, raising=False, decoded=None,
                   readings=None, unreadable=None, joined=None, merged=None, each=None):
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
    -> column) and added to ``joined`` ((path, row)). For number capture
    ``each`` takes one page of one member at a time. A later read failure
    returns None and voids every page already taken.
    """
    suffix = session["suffix"]
    failed = set() if unreadable is None else unreadable
    if suffix not in SUFFIXES:
        failed.update(wanted)  # Read by no reader here: unknown, never no evidence.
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
                structure.reading(reading, session.get("filename") or "", days=(days := table.table_amount_sign.reads_days(readings))), \
                table.historical_cell_reading(not table.cell_read(readings)):
            for path, sheet in _registered_sheets(stream, suffix, profile, wanted, decoded, readings=readings,
                                                  unreadable=failed):
                with (structure.reading(False, days=days) if reading and profile in table.ARCHIVE_STRUCTURE_PROFILES
                    and table._dedicated_member_family([sheet], profile) else nullcontext()):
                    rows = sheet["rows"]
                    document = docs.get(path)
                    if not document or members.get(path) != sheet["sha256"]:
                        continue
                    headers = document.get("header_rows", ())
                    # These belong to this verified sheet under this reading only.
                    heads, layouts, citations, product_accounts = {}, {}, {}, {}
                    for number in wanted.get(path, ()):
                        index = bisect_right(headers, number) - 1
                        if index < 0 or not headers[index] < number <= len(rows):
                            continue
                        first = headers[index]
                        if first not in heads:
                            heads[first] = _region_header(document, rows, first)
                        head = heads[first]
                        raw_cells = values = tuple(rows[number - 1])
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
                                                        region_rows=(rows, first, sheet.get("name") or "", product_accounts))[0]
                            except table.TableImportError:
                                continue
                            widths = [sum(item.get("source_text_role") != "remark" for item in columns.get(field, ()))
                                      for field in _TEXT]
                            alternatives = max(widths) > 1
                            # Use only a uniquely named transaction reference for the
                            # independent-row control, never a memo or a voucher alias.
                            references = [item["index"] for item in columns.get("trade_no", ())
                                          if table._norm(item["source_name"]) in {"交易流水号", "银行交易流水号", "交易单号"}]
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
                            times = [item["index"] for item in columns.get("trade_time", ())]
                            headings = _row_numbers_named(headings, rows, first, times)
                            counters = {index: ends for index, heading in enumerate(headings) if exclusivity and index not in recognized
                                        and not _issued(table._norm(heading)) and (ends := table.line_counter(rows, first, index, times))}
                            voucher_columns = ()
                            if exclusivity and ref is not None:
                                voucher_columns = tuple(i for i, name in enumerate(headings) if table._norm(name) in _VOUCHER_HEADINGS)
                            layouts[first] = (headings, alternatives, ref, any(widths), card, counts, recognized, columns, counters,
                                              voucher_columns, *_formula_columns(columns))
                        (headings, alternatives, ref, has_text, card, counts, recognized, columns, counters,
                         voucher_columns, adopted, texts) = layouts[first]
                        # A formula the row adopts reads by the result the workbook
                        # stored, as the import read it (_adopted_cells); only one
                        # without a usable stored result cannot be compared
                        # (review of dcd789e).
                        # A summary or channel cell reads as on import
                        # (_text_field_cell): a formula without a usable result or
                        # an error adds no text and the row stays comparable
                        # (review of 0f2fd7e). Only a transaction field's formula
                        # without a result, held as formula_value on import,
                        # leaves the row incomparable.
                        if all(type(v) is str for v in values):
                            # Exact strings are already literal. _XlsxError is a str subclass.
                            literals, invalid = tuple(values), False
                        else:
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
                        if exclusivity and reference and not invalid:
                            if first not in citations:
                                stop = headers[index+1]-1 if index+1<len(headers) else len(rows)
                                citations[first] = _RegionCitations(rows, first + 1, stop, {ref, *voucher_columns})
                            vouchers = [(i, literals[i]) for i in voucher_columns if isinstance(literals[i], str)]
                            # (status, (region index, reference column, reference literal)) for group decisions.
                            citation = (citations[first].status(number, values, ref, [(ref, reference[1]), *vouchers]),
                                        (citations[first], ref, reference[1].strip()))
                        twice = bool(reference and card and (scope := _book_scope(literals, card))
                                     and counts[reference[1].strip(), scope] == 2 and not counts[reference[1].strip(), None])
                        found[path, number] = (first, alternatives, None if invalid else (headings, literals), reference, has_text,
                                               card, twice, ref, *citation, recognized, raw_cells, counters)
                        if each is not None and not exclusivity and len(found) >= import_staging.PLAN_CHUNK:
                            each(found)
                            found = {}
                    for region in citations.values():
                        region.settled()
                    if each is not None and found:
                        each(found)
                        found = {}
    except (ServiceError, table.TableImportError, ValueError, OSError, BadZipFile):
        if raising:
            raise
        return {} if each is None else None
    finally:
        if failed:
            from app import diagnostics
            diagnostics.record("overlap_reread_failed", import_id=session.get("import_id") or "", code=UNREADABLE_REASON)
    return found


def _distinct(row, original, prior, other):
    if original is None or other is None:
        return False
    left, right = original[3], other[3]
    # Two stated numbers only (F77): a placeholder on either side states none,
    # so it never proves two rows apart.
    return bool(left and right and left[0] == right[0] and left[1] != right[1]
                and not is_placeholder(left[1]) and not is_placeholder(right[1])
                and left[1] == row.get("trade_no") and right[1] == prior.get("trade_no"))


def _states_another(row, prior, *, numbers=True):
    """Whether two rows of one key state two postings: both write a transaction number, or a balance after
    the posting, and they differ (v12). A blank or a placeholder on either side is no record and tells nothing.
    One physical row read under two mappings is one posting, whatever column each took its number from.
    Without ``numbers`` only the balances tell (_UntellingNumbers)."""
    here, there = stated_trade_no(row), stated_trade_no(prior)
    if numbers and here and there and here != there:
        return True
    balances = row.get("balance"), prior.get("balance")
    return None not in balances and Decimal(balances[0]) != Decimal(balances[1])


# A counted row whose number does not tell it from a registered one (_UntellingNumbers), neither balance saying
# more: the two are a pending pair of the same side (``same_side_pairs``), for the user to say. The detail names
# the registered rows it may repeat, each "member digest:physical row:digest of its number".
NUMBER_QUESTION_LIMIT = 11
NUMBER_QUESTION = "shared_number_question"
# On rows of one table alike in every cell that no balance proves one posting: the first such row. Both count, and the
# pair is asked (ruling of 2026-12-25).
ALIKE_ROWS = "alike_rows"
# The most rows of one account and second whose every way of having been paid is compared (``all_paid``).
SMALL_MOMENT = 12
SHARED_NUMBER_NOTE = "与已登记来源同账户、同一时间、同金额、同方向，交易后余额相同，只有流水号不同，而这个流水号在原件里还写在别的交易上，不能说明是另一笔；按同一笔的另一份导出，不新增资金。"
# In place of a number's digest: the named row stands in the same file under another card of the account.
SAME_FILE = "card"
# So does this one, with the row of the repeated header: the rows of one page are asked together (``import_reprints.page_heads``).
SAME_PAGE = "page"
CARD_QUESTION_REASON = "同一账户的两行卡号写得不同（或只有一行写了卡号），时间、金额和对方都相同，但没有都写明流水号和交易后余额（整张表都写 0 的按没写看），不能证明是一笔印了两遍还是两笔；本行照计"
SHEET_QUESTION_REASON = "同一工作簿的另一张表有一行时间、金额、方向都相同，两行都没有写流水号和交易后余额，不能证明是同一笔还是两笔；本行照计"
COLUMN_QUESTION_REASON = ("另一份材料有同一时间、同金额、同方向的一笔，两行某个含义未明的列写得不同，而两份材料另有共同行在该列写得一样："
                          "两行都计入，是否同一笔留待核对。")
ROW_QUESTION_REASON = "同表另有一行时间、金额、方向和交易后余额都相同，没有编号能证明是同一笔还是两笔；本行照计"
PAGE_QUESTION_REASON = "重复表头下面开头的行与表头上面末尾的行逐格相同，几行合计为 0、可能只重印了其中几行，或余额没写、接不上，不能证明是换页重印还是又发生了一次；本行照计"
# Counted among the answers to confirm (``upgrade_reread``).
PAGE_ANSWER_REASON = "已认定与重复表头上面的那一行是两笔，照此各计；但交易后余额显示账户只变动过一次，像是换页重印，请再确认这项认定"
NUMBER_QUESTION_REASON = "交易流水号在原件里还写在别的交易上，或由凭证号顶替，两行又没有都写明交易后余额（整张表都写 0 的按没写看），不能证明与已登记的一笔是不是同一笔；本行照计"


# The transaction number a registered row writes where its flow was booked under another one.
_OWN_NUMBER = "_own_number"


def as_written(prior):
    """A registered row's facts with the transaction number it writes itself (``import_reprints.OWN_NUMBER``)."""
    return {**prior, "trade_no": prior[_OWN_NUMBER]} if prior.get(_OWN_NUMBER) else prior


def _own_side(row):
    own = row.get("self_account")
    ends = row.get("payer_account"), row.get("payee_account")
    return ends.index(own) if own and own in ends and ends[0] != ends[1] else None


def _party(text):
    """A counterparty's number or name as a row writes it, "" where it names nobody: blank, a placeholder, zeros or masked."""
    text = (text or "").strip()
    return "" if "*" in text or is_placeholder(text) or not text.strip("0") else text


class _RegisteredFacts:
    """What the registered rows of each key state, read once: many rows of one second and amount ask each of them."""

    def __init__(self, history):
        self._history, self._facts, self._groups = history, {}, {}

    def facts(self, prior):
        """The writer's facts of a registered row of ``history`` and its own side."""
        if (known := self._facts.get(id(prior))) is None:
            known = self._facts[id(prior)] = (
                importer._posting_key(prior), prior.get("self_account") or "", prior.get("self_name") or "")
        return known

    def _by(self, kind, key, read):
        if (kind, key) not in self._groups:
            groups = self._groups[kind, key] = defaultdict(list)
            for entry in self._history.get(key, ()):
                groups[read(entry[1])].append(entry)
        return self._groups[kind, key]

    def of_facts(self, key, facts):
        """The registered rows of a key that state these facts, in their order."""
        return self._by("facts", key, self.facts).get(facts, ())

    def of_row_key(self, key, row_key):
        return self._by("row", key, lambda prior: importer._row_key(prior, default_currency="CNY")).get(row_key, ())

    def of_number(self, key, number):
        return self._by("number", key, stated_trade_no).get(number, ())

    def of_same_facts(self, key, row):
        from . import import_reprints
        return self._by("same", key, import_reprints._facts).get(import_reprints._facts(row), ())

    def flows(self, key):
        """``({flow: its rows}, {facts: [flows every row of which states them]})``, the flows in their order."""
        if ("flows", key) not in self._groups:
            rows, alike = defaultdict(list), defaultdict(list)
            for entry in self._history.get(key, ()):
                rows[entry[0]].append(entry)
            for flow in sorted(rows):
                if len(stated := {self.facts(entry[1]) for entry in rows[flow]}) == 1:
                    alike[stated.pop()].append(flow)
            self._groups["flows", key] = rows, alike
        return self._groups["flows", key]


class _Joinable:
    """The registered flows a row may join, in their stable order: one list for all the rows that read alike."""

    __slots__ = ("flows", "known", "without")

    def __init__(self, flows, known, without=None):
        self.flows, self.known, self.without = flows, known, without if without in known else None

    def __contains__(self, flow):
        return flow in self.known and flow != self.without

    def __iter__(self):
        return (flow for flow in self.flows if flow != self.without)

    def __len__(self):
        return len(self.flows) - (self.without is not None)


class _Alike:
    """The rows of one key that state the same facts, by what else tells them apart.

    Beside most of the others a row is a payment of its own by its unmapped cells (``apart``), and only the note of
    the last such row it meets stays. Hundreds of equal payments therefore meet the rows that may change more, the
    last one before each of these, and the last one of all: what comes of a row is what meeting each of them gives."""

    def __init__(self, places, rows, look, apart, numbers, table_of):
        """``places``: the indices in ``rows`` of those that state the facts, in their order."""
        self._places, self._rows, self._look, self._apart, self._numbers = places, rows, look, apart, numbers
        self._table_of = table_of
        self._looks, self._first, self._headings, self._kept = defaultdict(list), {}, {}, {}
        for at, place in enumerate(places):
            entry = rows[place]
            self._looks[look(entry[0])].append(at)
            self._first.setdefault(look(entry[0]), entry)

    def _near(self, entry):
        """The kinds of rows that do not write another number than this one under its first number's heading, and
        those of the same cells."""
        numbers = self._numbers(entry)
        heading = next((name for name in sorted(numbers) if not _unusable(numbers[name])), None) if numbers else None
        if heading is None:
            return self._looks
        where = self._table_of(entry)
        if (where, heading) not in self._headings:
            index = self._headings[where, heading] = defaultdict(list)
            for look, first in self._first.items():
                stated = self._numbers(first) if self._table_of(first) == where else None
                reading = stated.get(heading) if stated else None
                index[None if reading is None or _unusable(reading) else _merged(reading)].append(look)
                if stated:
                    index["cells", _raw_cells(first[3])].append(look)
        index = self._headings[where, heading]
        return {*index.get(None, ()), *index.get(_merged(numbers[heading]), ()), *index.get(("cells", _raw_cells(entry[3])), ())}

    def meeting(self, own, others):
        """The places of the rows the one at ``own`` meets, in their order; ``others``: those of rows of other facts."""
        entry, places = self._rows[own], self._places
        look, own_at = self._look(entry[0]), bisect_left(places, own)
        if look not in self._kept:
            kept = sorted(at for peer in self._near(entry) if not self._apart(entry, self._first[peer]) for at in self._looks[peer])
            before, last = {}, -1    # The last row before each of them that is only told apart.
            for at in kept:
                before[at] = last = before[at - 1] if at - 1 in before else at - 1
            self._kept[look] = kept, before
        kept, before = self._kept[look]

        def told(end):
            """The last row before ``end`` that is only told apart and not the row itself."""
            at = before.get(end - 1, end - 1)
            return told(own_at) if at == own_at else at
        chosen = {*kept, *map(told, kept), *(told(bisect_left(places, place)) for place in others), told(len(places))} - {-1}
        return sorted({*(places[at] for at in chosen), *others})


def _raw_cells(original):
    """The cells of a readable original row, equal where Python calls ``original[2]`` of two rows of one table equal."""
    return tuple(original[2][1])


class _OtherFacts:
    """The rows of one key a row of other facts may meet with any effect.

    Of one readable table (not a 39-column bank workbook) two rows whose facts and cells both differ are two
    postings, and nothing is noted. So a row meets those of other tables, those that cannot be read, those whose
    facts differ by their own side alone, and those of its very cells."""

    def __init__(self, places, rows, facts, table_of, every):
        self._places, self._rows, self._facts, self._table_of, self._every = places, rows, facts, table_of, every
        self._tables, self._alike, self._elsewhere = {}, defaultdict(lambda: defaultdict(list)), {}
        for place in places:
            entry = rows[place]
            where = self._tables[place] = table_of(entry)
            if where is not None:
                stated = facts(entry[0])
                self._alike[where, "facts", stated[0]][stated].append(place)
                self._alike[where, "cells", _raw_cells(entry[3])][stated].append(place)

    def beside(self, entry):
        where, own = self._table_of(entry), self._facts(entry[0])
        if self._every or where is None:
            return [place for place in self._places if self._facts(self._rows[place][0]) != own]
        if where not in self._elsewhere:
            self._elsewhere[where] = [place for place in self._places if self._tables[place] != where]
        found = {place for place in self._elsewhere[where] if self._facts(self._rows[place][0]) != own}
        for kind in ((where, "facts", own[0]), (where, "cells", _raw_cells(entry[3]))):
            for stated, places in self._alike[kind].items() if kind in self._alike else ():
                if stated != own:
                    found.update(places)
        return sorted(found)


class _Standing:
    """The registered flows of one kind (key and facts) and what each states, read once for all rows of that kind.

    Flows of one row each that state the same numbers and instruction evidence form one class.
    A flow of several rows is a class of its own."""

    def __init__(self, entries, by_original, numbers_of, repeat_flows, evidence):
        flows = defaultdict(list)
        for entry in entries:
            flows[entry[0]].append(entry)
        # A flow a source read through its originals holds is decided by
        # comparing originals, as that source decides it when it comes second
        # (review of 4720ea7, item 2).
        self.flows = {fid: found for fid, found in flows.items() if not any(by_original(entry) for entry in found)}
        self.order = {fid: index for index, fid in enumerate(self.flows)}
        self.classes, self.class_of, self.read = [], {}, {}
        # Of each class the bytes and numbers of its rows, None for a class every row has to be compared with.
        self._stated, self._sources, self._headings, self._joined, places = [], Counter(), {}, {}, {}
        for fid, found in self.flows.items():
            alone = len(found) == 1 and fid not in repeat_flows
            numbers = numbers_of(found[0]) if alone else None
            sign = (found[0][4], numbers and (frozenset(numbers[1].items()), numbers[3]), evidence(found[0])) if alone else fid
            if (alone, sign) not in places:
                places[alone, sign] = len(self.classes)
                self.classes.append([])
                self._stated.append((found[0][4], numbers[1]) if numbers is not None else None)
            place = self.class_of[fid] = places[alone, sign]
            self.classes[place].append(fid)
            if self._stated[place] is not None:
                self._sources[found[0][4]] += 1

    def in_order(self, places):
        """The flows of these classes in the order of the registered rows."""
        return sorted((fid for place in places for fid in self.classes[place]), key=self.order.__getitem__)

    def meeting(self, numbers):
        """The classes a row of these numbers has to be compared with, in their order; any other states another number."""
        heading = next((name for name in sorted(numbers) if not _unusable(numbers[name])), None)
        if heading is None:
            return range(len(self.classes))
        if heading not in self._headings:
            index = self._headings[heading] = defaultdict(list)
            for place, stated in enumerate(self._stated):
                reading = stated[1].get(heading) if stated is not None else None
                index[None if reading is None or _unusable(reading) else _merged(reading)].append(place)
        index = self._headings[heading]
        return sorted((*index.get(None, ()), *index.get(_merged(numbers[heading]), ())))

    def beyond(self, places, sha, replay):
        """Whether a flow of a class not among ``places`` has a row that is not of the bytes ``sha``."""
        rest = self._sources.total() - self._sources[sha]
        apart = [place for place in places if self._stated[place] is not None and self._stated[place][0] != sha]
        rest -= sum(len(self.classes[place]) for place in apart)
        if replay in self.class_of and (place := self.class_of[replay]) not in places and self._stated[place][0] != sha:
            rest -= 1
        return rest > 0

    def joinable(self, places, replay, in_order):
        """The flows of these classes but the row's own replay."""
        if (places := tuple(places)) not in self._joined:
            flows = in_order(fid for place in places for fid in self.classes[place])
            self._joined[places] = flows, frozenset(flows)
        return _Joinable(*self._joined[places], replay)


def _unusable(reading):
    """Whether a reading of an issued number may be any other (``_reading_relation``)."""
    return bool(reading[:1]) and reading[0][0] == "x"


class _UntellingNumbers:
    """The transaction numbers that do not tell two postings apart.

    A voucher read where a row writes no transaction number is no other transaction number. And a number a
    file writes beside different postings does not tell its row from a registered one that writes another
    number: the same posting would count again under the wrong number. Where a row of the same facts writes
    the number on the other side, too, it still names that row (a payment and its fee under one number), and
    the books of the two ends number their rows apart."""

    def __init__(self, case, rows, incoming, history, records):
        self._case, self._rows, self._groups, self._history, self._records = case, rows, incoming, history, records
        self._incoming, self._registered, self._vouchers, self._numbers, self._zero = None, {}, {}, {}, {}

    def states_balance(self, row):
        """Whether a row of this upload states the balance after it: a table that writes 0 in every row states none."""
        if row.get("balance") is None:
            return False
        if Decimal(row["balance"]):
            return True
        if None not in self._zero:
            # Table by table: an archive or a workbook may hold another table that gives real balances.
            self._zero[None] = {self._member(entry) for entry in self._rows
                                if entry.get("balance") is not None and Decimal(entry["balance"])}
        return self._member(row) in self._zero[None]

    def no_balance(self, row, prior, place):
        """Whether either row states no balance. A table that writes 0 in every row states none (its bank gives none)."""
        if None in (row.get("balance"), prior.get("balance")):
            return True
        if Decimal(row["balance"]) or Decimal(prior["balance"]):
            return False
        if not self.states_balance(row):
            return True
        if place not in self._zero:
            self._zero[place] = not db.con().execute("""
                select count(*) from (select 1 from flow_sources f join flows v on v.case_id=f.case_id and v.id=f.flow_id
                join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
                where f.case_id=? and f.source_id=? and r.member_path=? and v.balance<>0 limit 1)""",
                [self._case, *place]).fetchone()[0]
        return self._zero[place]

    def _member(self, row):
        return self._records[row["_source_row"] - 1]["member_path"]

    def repeats(self, number):
        """Whether this upload writes the number beside different postings."""
        if self._incoming is None:
            first, self._incoming = {}, set()
            for row in self._rows:
                if (trade := stated_trade_no(row)) and first.setdefault(trade, key := hash(_key(row))) != key:
                    self._incoming.add(trade)
        return number in self._incoming

    def repeated(self, source, number):
        """Whether a registered source does. What its records say is taken from their details before anything is joined:
        a lateral look at them keeps every record's details in memory, 1.8 GB for 600,000 rows."""
        from . import import_reprints
        if source not in self._registered:
            self._registered[source] = {row[0] for row in db.con().execute("""
                select coalesce(json_extract_string(said.support,?),json_extract_string(said.support,?),v.trade_no) number
                from flows v join (
                    select f.case_id,f.flow_id,r.support from (
                        select case_id,source_id,record_no,case when contains(details_json,'duplicate_support') then json_extract(
                            json_extract_string(details_json,'$.table_structure_basis'),'$.duplicate_support') end support
                        from import_records where case_id=? and source_id=?) r
                    join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no) said
                on said.case_id=v.case_id and said.flow_id=v.id group by number
                having number<>'' and count(distinct hash(coalesce(v.trade_time_utc,v.trade_time),v.amount,v.currency,
                    coalesce(v.payer_account,''),coalesce(v.payee_account,'')))>1""",
                [f"$.{import_reprints.OWN_NUMBER}", f"$.{import_reprints.ALSO_STATES}.trade_no", self._case, source]).fetchall()}
        return number in self._registered[source]

    def _voucher(self, place, row, original):
        """Whether the number of a row stands under a voucher heading and no transaction number's; None if unreadable."""
        if place not in self._vouchers:
            found = None
            if original and original[2] is not None:
                headings, literals = original[2]
                reading = _number_reading(stated_trade_no(row))
                stated = {table._norm(name) for name, literal in zip(headings, literals)
                          if _cell_literal(literal) and _number_reading(_cell_literal(literal)) == reading}
                found = bool(stated & _VOUCHER_HEADINGS) and not any("流水" in name or name in _GENERIC_NUMBER for name in stated)
            self._vouchers[place] = found
        return self._vouchers[place]

    def _stated(self, key, extra):
        if key not in self._numbers:
            self._numbers[key] = ({stated_trade_no(row) for row in (*self._groups[key], *extra)},
                                  {stated_trade_no(as_written(entry[1])) for entry in self._history.get(key, ())})
        return self._numbers[key]

    def other_kind(self, row, original, prior, other, place):
        """Whether one of the two numbers is a voucher's and the other a transaction's."""
        vouchers = self._voucher(row["_source_row"], row, original), self._voucher(place, prior, other)
        return None not in vouchers and vouchers[0] != vouchers[1]

    def tell_nothing(self, key, extra, row, original, prior, other, place):
        """Whether the differing numbers of ``row`` and the registered ``prior`` prove no second posting."""
        here, there = stated_trade_no(row), stated_trade_no(prior)
        if not here or not there or here == there or None not in (sides := (_own_side(row), _own_side(prior))) and sides[0] != sides[1]:
            return False
        mine, registered = self._stated(key, extra)
        if there in mine or here in registered:
            # The other file writes both: two rows of one file are two postings.
            return False
        return (self.other_kind(row, original, prior, other, place)
                or self.repeats(here) or self.repeated(place[0], there))


# What only one of two rows may write: ``historical_additions`` and ``omitted_summary`` read no other blank.
_FILLED = ("payer_name", "payee_name", "payer_bank", "payee_bank", "summary", "self_name")


def _filled(row):
    return frozenset((*(field for field in _FILLED if row.get(field)), *(("balance",) if row.get("balance") is not None else ())))


class _Competitors:
    """The registered rows of one key that a row of the upload has to be compared with.

    Hundreds of payments may share an account, a second and an amount. Most of the registered rows never change what
    becomes of a row, and are left out class by class, not one by one: those of other facts that write every field the
    row writes and that a number or a balance tells apart (where neither original reads in alternate columns, all but
    those whose number tells nothing), and those of the same facts whose original is the same row of the same table or
    whose flow the row does not join."""

    def __init__(self, key, entries, facts, untelling, extra, original_of, needs_original, read_earlier, summary_read, by_originals):
        self._entries, self._untelling = entries, untelling
        # {class: {balance: {number: {facts: [index]}}}}.
        self._classes = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(list))))
        # Of the rows of the same facts: every one, those that may still hold a row, and those whose original is gone.
        self._same, self._loud, self._lost = defaultdict(_Kin), defaultdict(_Kin), defaultdict(list)
        # By the digest of what the original of a posting wrote otherwise (``same_observation``).
        self._observed = defaultdict(lambda: defaultdict(list))
        self._physical = defaultdict(list)
        self.special = any(by_originals(entry[2]) for entry in entries)
        self._mine, self._registered = untelling._stated(key, extra)
        asked = any((number := stated_trade_no(row)) and number not in self._registered for row in (*untelling._groups[key], *extra))
        for index, entry in enumerate(entries):
            fid, prior, src, member, sha, number, alternate = entry
            seen, other, stated = as_written(prior), original_of(entry), facts(prior)
            alone = bool(alternate or needs_original(src) or _alternate(None, other))
            cells = None if other is None or prior.get(_OWN_NUMBER) else _row_cells(member, other)
            self._same[stated].add(index, fid, cells, by_originals(src))
            if alone or prior.get(_OWN_NUMBER):
                self._loud[stated].add(index, fid, cells, by_originals(src))
            elif other is None:
                self._lost[stated].append(index)
            there, told = stated_trade_no(seen), None
            if asked and there and there not in self._mine:
                told = untelling._voucher((src, member, number), seen, other), untelling.repeated(src, there)
            if (observed := prior["_observed_sha256"]) and observed != table.flow_digest(prior):
                self._observed[observed][stated].append(index)
            self._physical[sha, number].append((index, stated))
            self._classes[alone, read_earlier(src), summary_read(src, prior, other), _filled(prior), _own_side(prior), told][
                None if prior.get("balance") is None else Decimal(prior["balance"])][there][stated].append(index)

    def of(self, row, own, original, unreadable, member, physical, joinable):
        """Those a row of these facts meets, in their order. ``unreadable``: its own original should be read and
        cannot; ``member``: its table, None in an archive (which keeps a row met again); ``physical``: its bytes and
        number; ``joinable``: the flows of its facts it may join, None for any."""
        filled, side, here, untelling = _filled(row), _own_side(row), stated_trade_no(row), self._untelling
        balance = None if row.get("balance") is None else Decimal(row["balance"])
        loud = unreadable or _alternate(original, None)
        kin = (self._same if loud else self._loud).get(own)
        chosen = kin.meeting(_row_cells(member, original) if original and member is not None else None, joinable) if kin else set()
        if not loud and original and original[4]:
            chosen.update(self._lost.get(own, ()))
        for stated, indices in self._observed.get(table.flow_digest(row), {}).items() if self._observed else ():
            if stated != own:
                chosen.update(indices)
        for (alone, additions, summaries, theirs, other_side, told), balances in self._classes.items():
            if (additions and filled - theirs or summaries and ("summary" in theirs) != ("summary" in filled)
                    or told is not None and here and here not in self._registered
                    and not (None not in (side, other_side) and side != other_side)
                    and (None not in (mine := untelling._voucher(row["_source_row"], row, original), told[0]) and mine != told[0]
                         or untelling.repeats(here) or told[1])):
                for numbers in balances.values():
                    for kinds in numbers.values():
                        chosen.update(chain.from_iterable(kinds.values()))
            elif alone or loud:
                # A number or a balance both write tells two postings (``_states_another``).
                for numbers in (balances.values() if balance is None else [balances[each] for each in (balance, None) if each in balances]):
                    for kinds in (numbers.values() if not here else [numbers[each] for each in (here, "") if each in numbers]):
                        chosen.update(chain.from_iterable(indices for stated, indices in kinds.items() if stated != own))
                chosen.update(index for index, stated in self._physical.get(physical, ()) if stated != own)
        return [self._entries[index] for index in sorted(chosen)]


class _Kin:
    """Registered rows of the same facts, by their original cells and by their flow."""

    def __init__(self):
        self._cells, self._flows, self._always, self._count = defaultdict(list), defaultdict(list), [], 0

    def add(self, index, flow, cells, always):
        if always:
            self._always.append(index)
            return
        self._count += 1
        self._cells[cells].append((index, flow))
        self._flows[flow].append((index, cells))

    def meeting(self, cells, joinable):
        """Those that may hold a row of these cells: of the flows it may join, those that are not its very cells."""
        if joinable is not None and not joinable and not self._always:
            return set()
        same = self._cells.get(cells, ()) if cells is not None else ()
        chosen = set(self._always)
        if len(same) == self._count:
            return chosen
        if joinable is None:
            chosen.update(index for other, found in self._cells.items() if cells is None or other != cells for index, _ in found)
        elif len(joinable) < self._count:
            chosen.update(index for flow in joinable for index, other in self._flows.get(flow, ()) if cells is None or other != cells)
        else:
            chosen.update(index for other, found in self._cells.items() if cells is None or other != cells
                          for index, flow in found if flow in joinable)
        return chosen


def _row_cells(member, original):
    """What makes two originals one row of one table for a row met again; None where it cannot be read."""
    return None if original[2] is None else (member, original[0], tuple(original[2][0]), _raw_cells(original))


def repeated_numbers(case, numbers):
    """``{(source, reading)}`` of the transaction numbers, among ``numbers``, that a source writes beside different postings."""
    from . import import_reprints
    if not numbers:
        return set()
    readings = {_number_reading(number) for number in numbers}
    beside = defaultdict(set)
    for row in db.q_raw(f"""
            with asked as (select unnest(?::varchar[]) number), held as materialized (
              select v.id from flows v where v.case_id=? and trim(v.trade_no) in (select number from asked)
              union select f.flow_id from import_records r join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id
                and f.source_row=r.record_no where r.case_id=? and r.disposition='duplicate' and contains(r.details_json,'not_adopted'))
            select f.source_id,v.trade_no,v.amount,v.currency,coalesce(v.trade_time_utc,v.trade_time) moment,
                   coalesce(v.payer_account,'') payer,coalesce(v.payee_account,'') payee,
                   case when r.disposition='duplicate' and contains(r.details_json,'not_adopted') then json_extract_string(
                     json_extract_string(r.details_json,'$.{table.table_structure_reading.DETAIL_FIELD}'),'$.duplicate_support') end support
            from import_records r join (select f.* from flow_sources f join held h on h.id=f.flow_id) f
              on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
            join (select v.* from flows v join held h on h.id=v.id) v on v.case_id=f.case_id and v.id=f.flow_id
            join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
            where f.case_id=?""", [sorted(numbers), case, case, case]):
        support = json.loads(row["support"] or "{}")
        number = row["trade_no"] if "trade_no" not in support.get("not_adopted", ()) else (
            support.get(import_reprints.OWN_NUMBER) or support.get(import_reprints.ALSO_STATES, {}).get("trade_no"))
        if (reading := _number_reading(number or "")) in readings:
            beside[row["source_id"], reading].add((row["amount"], row["currency"], row["moment"], row["payer"], row["payee"]))
    return {place for place, postings in beside.items() if len(postings) > 1}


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
# v11: number cells nobody can compare leave the balance after the posting to tell (import_reprints.printed_again).
# v12 (user ruling of 2026-12-24): two rows that both write a transaction number, or a balance after the
# posting, and write them differently are two postings, whatever text of theirs reads otherwise (_states_another).
# v14 (rulings of 2026-12-24; v13 stood beside it: two cards of one account): the original cells are compared
# first (app.posting_prints). One account listed for each of its cards or holder names, rows listed again anywhere
# in the file and a copy read with one more column are one posting, a blank or unread cell tells nothing apart, and
# of rows that are one posting exactly one counts. What nothing proves counts and is asked.
# v15 (rulings of 2026-12-25): rows of one account on two cards of one file print one posting where they state its number
# and the balance after it, unless each card keeps a running balance of its own; the rest count and are asked.
# v16 (rulings of 2026-12-26): every archive format is compared as a ZIP is. Beside one account, second, amount and side the
# balance after two rows of one file proves one payment where they write one other party or another number of their own.
# v18 (ruling of 2026-12-27): an account whose table lists every row equally often counts once where its rows taken once
# run in one chain of balances and could not run twice (posting_prints.listed_whole), whatever its clock says.
# v20 (2026-12-28; v19 was a candidate that did not join): two rows of one number, moment, amount and balance are two
# postings where the balance the next moment goes on from needs both, as after a payment, its return and the payment again
# (import_reprints._times).
# v22 (2026-12-29; v21 stands on another branch): rows printed again under a repeated header are the rows right before it where
# the running balance proves it; else both count, one question for the page (import_reprints.page_heads).
# v24 checks the full repeated moment against both boundaries. v23 belongs to a separate trial.
# v21 (rulings of 2026-12-29): the number of an order or a voucher proves no two rows one, and a column nobody has read
# that two files write alike elsewhere tells two of their rows apart; both count and are asked.
# v25 preserves page boundaries and checks the other original columns before an order identifies two rows.
# v26 binds customer, issuing bank and sub-account to their registered physical roles on each page.
# v27 retains the separate cell evidence of a two-ended instruction when a customer note joins its summary.
# v28 compares the complete instruction across all carriers, including a stated own account.
# v29: a balance that never moves reads like a blank cell beside another file's (import_reprints.still_flows).
POSTING_IDENTITY_VERSION = 29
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
    recorded = request.get(POSTING_IDENTITY_KEY)
    if not plan or type(recorded) is int and recorded == POSTING_IDENTITY_VERSION:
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
# The clock a row writes that its time does not use, stored beside its numbers: two rows of one day that write two
# clocks are never one payment without a question.
WRITTEN_CLOCK = "未用作交易时间的原表时刻"
# The 主账号 a row writes beside the account it is booked under, stored likewise: one account number under two main
# accounts may be two customers', so that only a number or a balance of its own makes two such rows one payment.
WRITTEN_MAIN = "本行账号所属的原表主账号"
# The bank such a row writes for its own account. It is never compared as a number; two banks beside two main accounts are two accounts.
WRITTEN_BANK = "本行账号的原表开户行"
_OWN_BANK_HEADINGS = frozenset(("开户行", "开户银行", "本方开户行", "本方开户银行", "本方银行", "账户开户行", "账户开户银行"))
_BESIDE_NUMBERS = frozenset((WRITTEN_CLOCK, WRITTEN_MAIN, WRITTEN_BANK))
# The role of an issued number (F47, coordinator ruling 2026-12-04): the
# record's own number (every heading not named below), a parent number (the
# order a refund returns, 原订单号 ...) or a related number (the record of
# another material this row settles or answers: 业务单号, 业务凭证号, 原交易号
# ...). Only own numbers prove two rows one payment; a related number equal
# to another row's own number links two observations (``app.same_side_pairs``).
OWN, PARENT, RELATED, CLOCK = "own", "parent", "related", "clock"
# A merchant order number (商户订单号) is the merchant's order, shared by its
# refunds (M2); a sub-merchant order number (子商户订单号) is the sub-merchant
# system's own number for this one transaction (review of 3beacb1, low).
_PARENT_NUMBER = re.compile(r"(?:(?:原始?|父|上级)[㐀-鿿]{0,4}订单|(?<!子)商户订单)(?:号|编号)$")
_RELATED_NUMBER = re.compile(r"(?:业务单号|业务凭证号|业务凭证编号"
                             r"|原始?(?:交易|支付)?(?:交易号|交易单号|交易编号|流水号|流水编号|流水单号|凭证号|凭证编号))$")
# An order can be paid in parts, and a batch may bear one voucher: such a number shared by two rows of a table proves nothing.
_SHARED_NUMBER = re.compile(r"(?:交易|支付|记账|会计|银行)?(?:订单|凭证)(?:号码?|编号)")
# Generic headings: a cell under one takes the role of the column of its row
# stating the same number, else the record's own (F47 ruling item 2).
_GENERIC_NUMBER = frozenset(("交易单号", "交易号", "交易编号"))
# Joins a generic heading to the role it takes when that role is not its own.
_ROLE_MARK = "#"
# Per-row numbering of one table: it tells the rows of that table apart and
# says nothing about a row of another table.
_ROW_ORDINAL_NAMES = "序号", "行号", "顺序号", "笔号", "记录号", "流水序号"
_ROW_ORDINAL = frozenset(_ROW_ORDINAL_NAMES)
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
            and name != table.table_structure_reading.SUMMARY_DESCRIPTION
            and name not in table.table_structure_reading.SUMMARY_NAMES)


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
    if name == _TRANSACTION_CODE or name in _BESIDE_NUMBERS:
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
def is_placeholder(text):
    """Whether a cell's text states no number: blank, zeros alone, or no digit at all, whatever word fills the column
    (a dash, N/A, 无, a bare label or any other; ruling of 2026-12-25)."""
    return _states_no_number("" if text is None else str(text))


@lru_cache(maxsize=65536)
def _states_no_number(text):
    norm = unicodedata.normalize("NFKC", text)
    return not any(char.isdigit() for char in norm) or not norm.strip("0-_./\\: \t\r\n")


@lru_cache(maxsize=8192)
def _number_reading(text):
    """The canonical spelling of an issued number or row ordinal: a tuple of runs.

    A placeholder (``is_placeholder``: "-", "/", "N/A", "无", any word without a digit, zeros alone)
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
    """``own``, ``parent`` or ``related``: the role of an issued-number heading (F47); ``clock`` for the clock and
    the main account."""
    if name in _BESIDE_NUMBERS:
        return CLOCK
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
    roles = {number_role(name) for name, value in readings.items()
             if name not in _GENERIC_NUMBER and name not in _BESIDE_NUMBERS and value == reading}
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
             if value == reading and key.partition(_ROLE_MARK)[0] not in _GENERIC_NUMBER and key not in _BESIDE_NUMBERS}
    if len(roles) == 1:
        return roles.pop()
    if heading and heading not in _GENERIC_NUMBER and _issued(heading):
        return number_role(heading)
    return OWN


def states_own_number(trade_no, numbers, heading=None):
    """Whether a row states a number of its own: an own-role issued number or an own transaction number (F47).

    Only such a number proves two rows of one file one payment (ruling D3);
    a parent or related number shared alone never does. Nor does the number of
    an order, which can be paid in equal parts, or of a voucher, which a whole
    batch may bear (ruling of 2026-12-29): the balance tells, or both rows
    count and are asked.
    """
    own = own_readings(numbers)
    if any(not _SHARED_NUMBER.fullmatch(name) for name in own):
        return True
    reading = _number_reading(trade_no) if trade_no and not is_placeholder(trade_no) else ""
    if not reading or reading in own.values() or heading and _SHARED_NUMBER.fullmatch(heading):
        return False
    return trade_role(trade_no, numbers, heading) == OWN


def _issued_numbers(cells):
    return issued_readings({name: _number_reading(text) for name, (_, text) in cells.items() if _issued(name) and text})


def _row_ordinals(cells):
    return {name: _number_reading(text) for name, (_, text) in cells.items() if name in _ROW_ORDINAL and text}


def _compared(left, right):
    """The headings of either row; the clock and the main account only where both write one, as a table
    without them says nothing of it."""
    return (left.keys() | right.keys()) - {name for name in _BESIDE_NUMBERS if name == WRITTEN_BANK or not (name in left and name in right)}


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
    for name in _compared(left, right):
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


def _instruction_layouts(columns):
    """Physical roles of two-ended lists, including alternate accounts absent from the booked facts."""
    structure = table.table_structure_reading
    regions = defaultdict(dict)
    ambiguous = set()
    for column in columns:
        if not column.get("header_row") or not column.get("column_index"):
            continue
        region = column["member_path"], int(column["header_row"])
        index = int(column["column_index"]) - 1
        name = table._norm(column["column"])
        field = column["field"]
        if field == "summary" and column.get("basis") == structure.SYNONYM_BASIS and structure.newly_read_remark(name):
            field = "remark"
        if index in regions[region] and regions[region][index] != (name, field):
            ambiguous.add(region)
        regions[region][index] = name, field
    return {region: layout for region, layout in regions.items() if region not in ambiguous
            and {"payer_account", "payee_account"} <= {f for _, f in layout.values()}}


# One digest per role, including the bindings when a row reports several outcomes.
# 17 full SHA-256 digests with their names fit in one 1024-byte journal detail.
_INSTRUCTION_ROLES = frozenset((
    "payer_account", "payee_account", "payer_card", "payee_card", "payer_name", "payee_name",
    "payer_bank", "payee_bank", "self_account", "self_card", "self_name", "self_bank", "issuer",
    "direction", "activity", "status", "status_roles",
))


def _instruction_columns(headings, layout):
    """Supplementary account, status or activity evidence can veto a match, never prove it."""
    from app import table_amount_sign as sign, table_status

    used = []
    for i, heading in enumerate(headings):
        name = table._norm(heading)
        field = layout.get(i, (None, None))[1] or table.identity_field(name)
        if name in sign.KIND_HEADINGS or name in {"业务活动", "交易活动"}:
            field = "activity"
        elif table_status.outcome_heading(name):
            # Two outcomes under different headings cannot swap places.
            field = ("status", name)
        elif name in _OWN_BANK_HEADINGS:
            field = "self_bank"
        elif name in {"发卡行", "发卡银行"}:
            field = "issuer"
        if field in ("payer_account", "payee_account", "self_account") and table._card_heading(name):
            field = field.replace("account", "card")
        if field in _INSTRUCTION_ROLES or isinstance(field, tuple):
            used.append((i, field))
    return used


def _instruction_values(columns, cells):
    """Keep affirmative declarations by role. A missing cell cannot contradict a written one."""
    values = defaultdict(list)
    statuses = []
    for i, field in columns:
        if i >= len(cells) or not (value := _cell_literal(cells[i])):
            continue
        if isinstance(field, tuple):
            field, heading = field
            if value.casefold() in table._NO_ENTRY:
                continue
            statuses.append((heading, value))
        if field.endswith(("_name", "_account", "_card", "_bank")) or field == "issuer":
            if counterparty.is_placeholder(value, name=field.endswith("_name")):
                continue
        values[field].append(value)
    if len(statuses) > 1:
        values["status_roles"] = statuses
    # Without a separate own instrument the flow already states a sole
    # account. Otherwise one end may have been supplied by the own column,
    # displacing even an explicitly written payer or payee.
    own = "self_account" in values or "self_card" in values
    return tuple(sorted((field, hashlib.sha256(json.dumps(sorted(items)).encode()).hexdigest())
                        for field, items in values.items()
                        if own or field not in ("payer_account", "payee_account") or len(set(items)) > 1))


def _turned_by_user(details):
    """Whether the user said of this row that the one printed as payee paid (``table_amount_sign.TOLD_ORDERS``)."""
    from app import table_amount_sign
    return details.get("sign_convention") == table_amount_sign.TOLD_ORDERS["reversed"]


def _as_told(values):
    """``_instruction_values`` of such a row, as a file would give them that prints the one who paid as payer."""
    swap = {"payer": "payee", "payee": "payer"}
    return tuple(sorted((f"{swap[side]}_{rest}" if (side := field.partition("_")[0]) in swap and (rest := field.partition("_")[2]) else field, digest)
                        for field, digest in values))


_OWN_ROLES = frozenset(("self_account", "self_card", "self_name", "self_bank"))


def _keep_instruction_evidence(details, values):
    """Keep every role, leaving a full clock or other structure note intact."""
    structure = table.table_structure_reading
    basis = json.loads(details.get(structure.DETAIL_FIELD) or "{}")
    fields = {key: base64.b64encode(bytes.fromhex(digest)).decode("ascii") for key, digest in values}
    text = structure.detail({**basis, "instruction_fields": fields})
    if len(text.encode("utf-8")) <= 1024:
        details[structure.DETAIL_FIELD] = text
    else:
        details["instruction_fields"] = json.dumps(fields, sort_keys=True, separators=(",", ":"))


# v27 omitted all roles on overflow, even when neither an own identifier
# nor a direction column was supplied. For a two-ended row an absent group
# is unknown until the registered original has actually been read.
MISSING_INSTRUCTION_SQL = """(contains(s.readings_json,'posting-identity-v27+')
    and not contains(r.details_json,'instruction_fields')
    and (s.mode='A' or json_extract_string(r.details_json,'$.balance_basis')='not_account_ledger_layout'))"""

# Both readers compare the very same physical record. The compact field stands
# on its own when a time or duplicate receipt needs the space in the structure note.
INSTRUCTION_SQL = """case when contains(r.details_json,'instruction_fields') then coalesce(
    json_extract_string(r.details_json,'$.instruction_fields'),
    try(json_extract_string(json_extract_string(r.details_json,'$.table_structure_basis'),'$.instruction_fields'))) end"""


def instruction_fields(raw):
    """Return the original full digests. v27 wrote them in hexadecimal."""
    if not raw:
        return ()
    try:
        fields = json.loads(raw)
        if not isinstance(fields, dict) or not fields or not fields.keys() <= _INSTRUCTION_ROLES:
            return None
        if all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in fields.values()):
            # v27 used a single bank role for opening and issuing banks.
            # Keep the digest for old-to-old comparisons without assigning it
            # to either new role. It also lacked the per-heading status proof.
            if "issuer" in fields:
                fields["legacy_bank"] = fields.pop("issuer")
            if "status" in fields:
                fields["legacy_status"] = fields["status"]
            return tuple(sorted(fields.items()))
        decoded = []
        for key, value in fields.items():
            digest = base64.b64decode(value, validate=True)
            if len(digest) != 32 or base64.b64encode(digest).decode("ascii") != value:
                return None
            decoded.append((key, digest.hex()))
        return tuple(sorted(decoded))
    except (ValueError, TypeError):
        return None


def instruction_conflict(left, right):
    """Only different values of a shared role can refute a registered match.

    Where both rows write the payer and the payee alike, whose statement printed the row says nothing about the
    payment: the two parties' own statements hold one payment, not two that are counted in silence (2027-01-02).
    """
    ends = all(any(a == b == end and x == y for a, x in left for b, y in right) for end in ("payer_account", "payee_account"))
    return any(a == b and x != y and not (ends and a in _OWN_ROLES) for a, x in left for b, y in right)


def instruction_unknown(left, right):
    """An old aggregate cannot attest agreement with a newly separated role."""
    if left is None or right is None:
        return True
    if not left or not right:
        return False
    for earlier, other in ((left, right), (right, left)):
        for role, _ in earlier:
            if role == "legacy_bank" and any(field in ("issuer", "self_bank") for field, _ in other):
                return True
            if role == "legacy_status" and any(field == "status_roles" for field, _ in other):
                return True
    return False


def _instruction_key(row, original, numbers, layout, *, flagged=False, written_clock=None):
    """D3 after structure v28 joined supplementary remarks into the summary.

    Compare the actual cells under their registered roles. Only automatic
    remarks, row counters and spelling of the complete issued-number vector
    may vary. A mapped serial stays in the booked facts.
    """
    from app import table_amount_sign as sign, table_status

    ends = row.get("payer_account"), row.get("payee_account")
    if (not layout or not {"trade_time", "amount", "currency"} <= {f for _, f in layout.values()}
            or numbers is None or row.get("self_account") or ends[0] == ends[1]
            or not all(end and counterparty.given(end) and not account_keys.masked(end) for end in ends)
            or not (read := _repeat_cells(original))):
        return None
    headings, literals = original[2]
    names = tuple(map(table._norm, headings))
    # _with_clocks escapes all physical headings which would collide
    # with WRITTEN_CLOCK before adding this exact heading and value.
    # A bounded local hour can therefore account for one synthetic cell.
    # Keep it in the comparison, never in the physical column mapping.
    width = len(names)
    if written_clock and headings and headings[-1] == WRITTEN_CLOCK:
        if not literals or literals[-1] != written_clock:
            return None
        width -= 1
    if (len(read[1]) != width or len(literals) != len(names)
            or len(set(names)) != len(names) or "" in names
            or any(not 0 <= i < width or names[i] != name for i, (name, _) in layout.items())):
        return None
    if flagged:
        # Both ordered endpoints are mapped. A single literal flag may
        # confirm them, but never remove a difference in the non-note cells.
        from app import source_ledger
        flags = [i for i, (_, field) in layout.items() if field == "direction"]
        if len(flags) != 1 or flags[0] >= len(literals):
            return None
        text = _cell_literal(literals[flags[0]])
        if not text or source_ledger.states_direction(text, "in") == source_ledger.states_direction(text, "out"):
            return None
    mapped = frozenset(layout)
    if not states_own_number(row.get("trade_no"), numbers, _trade_heading(row, original, mapped)):
        return None
    notes = {i for i, (_, field) in layout.items() if field == "remark"}
    if any(sign.reversal(text, later=True) or sign.offset(text, later=True) or sign.refund(text) or sign.action(text)
           or table_status.action(text) or table_status.told_failure(headings[i], text) or sign.original_number(text)
           for i in notes if (text := _cell_literal(literals[i]))):
        return None
    named, _ = _heading_plan(headings, mapped | original[10])
    aside = notes | {i for i, name in named if name in _ROW_ORDINAL or _issued(name)}
    stated = tuple((names[i], layout.get(i), _cell_literal(cell)) for i, cell in enumerate(literals) if i not in aside)
    return importer._row_key({**row, "summary": ""}), frozenset(numbers.items()), stated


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


def _unread_columns(cells):
    """``{heading: literal}`` of the written cells under headings nobody has read, but for numbers, counters and remarks."""
    return {name: text for name, (_, text) in cells.items()
            if text and not _issued(name) and name not in _ROW_ORDINAL and not _REMARK_HEADING.search(name)
            and not (_REQUEST_NUMBER.search(name) and _ISSUED_NUMBER.search(name))}


class _OtherColumns:
    """Whether a column nobody has read tells two rows of the same facts in two files apart.

    It may where the two files write the same under it for any other row they share (rulings of 2026-12-29). It settles
    nothing: both rows count and are asked, and a balance on both or the bank's own number decides without it. A column
    that differs on every shared row is a counter of the export and says nothing; so is one that numbers the lines of both
    tables (``table_import.line_counter``) and gives one number to two different payments. A file is ``(source, member)``, the
    source None for one of this upload."""

    def __init__(self, incoming, history, here, registered):
        self._incoming, self._history, self._here, self._registered = incoming, history, here, registered
        self._files, self._read = {}, {}

    def _rows(self, file):
        """``{facts: cells}`` of the rows a file writes once."""
        if file not in self._files:
            found = {}
            for key, group in self._incoming.items():
                rows = ([original for row in group for member, original in (self._here(row),) if member == file[1]] if file[0] is None else
                        [self._registered(entry) for entry in self._history.get(key, ()) if (entry[2], entry[3]) == file])
                if len(rows) == 1 and (named := _named_cells(rows[0], frozenset())) is not None:
                    found[key] = _unread_columns(named[0])
            self._files[file] = found
        return self._files[file]

    def tell(self, file, original, other_file, other):
        named = _named_cells(original, frozenset()), _named_cells(other, frozenset())
        if None in named:
            return False
        left, right = (_unread_columns(cells) for cells, _ in named)
        lines = [{name: row[12][index] for name, (index, _) in cells.items() if index in row[12]} if len(row) > 12 else {}
                 for row, (cells, _) in zip((original, other), named)]

        def counts_lines(name):
            """Two rows of the same facts bear two numbers; where either stands in the other table too, on another
            payment, it numbers the lines. Numbers that fit together may be the bank's own."""
            if any(name not in ends for ends in lines):
                return False
            numbers = [table._bare_number(cells[name]) for cells in (left, right)]
            return any(number is not None and number.isdigit() and ends[name][0] <= int(number) <= ends[name][1]
                       for number, ends in zip(numbers, reversed(lines)))

        return any(not _same_number(name, left[name], right[name]) and self._agrees_elsewhere(file, other_file, name, (left[name], right[name]))
                   for name in left.keys() & right.keys() if not counts_lines(name))

    def _agrees_elsewhere(self, file, other_file, name, pair):
        """Whether any other row the two files share agrees under it; the pair judged is no witness."""
        if (file, other_file, name) not in self._read:
            here, there = self._rows(file), self._rows(other_file)
            self._read[file, other_file, name] = [
                (here[key][name], there[key][name]) for key in here.keys() & there.keys() if name in here[key] and name in there[key]]
        return any(_same_number(name, *both) for both in self._read[file, other_file, name] if both != pair)


def _shared_relation(left, right):
    """How two rows' issued numbers compare over the headings both state (item 5): ``same``,
    ``distinct`` or ``possible``; None (cells that cannot be read) and no shared heading are
    ``possible``. A source read through its originals states its own headings; a number only one
    side names says nothing about the other."""
    if left is None or right is None:
        return "possible"
    names = _compared(left, right)
    shared = left.keys() & right.keys() & names
    if not shared:
        # Neither states a number: the same reading, as two rows missing one heading.
        return "same" if not names else "possible"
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
    for group_key,rows in groups.items():
        blank=[entry for entry in rows if not entry[2]]
        filled=[entry for entry in rows if entry[2]]
        if not blank or not filled:
            continue
        anchor=blank[0][0]["_source_row"]
        original=blank[0][3]
        ref=original[3]
        if (len(rows)==2 and _reported_number(filled[0][2])
                and filled[0][2]!=blank[0][0].get("self_account")
                and original[6] and ref and _usable_reference(ref[1])
                and original[7] in roles[group_key[0],original[0]].get("trade_no",())
                and ref[1].strip()==blank[0][0].get("trade_no")):
            established[anchor]=rows
            membership.update((item["_source_row"], anchor) for item,_,_,_ in rows)
        # Other rows count each, unless ``settled`` proves them one posting (ruling of 2026-12-25).
    return membership, established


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


def support_decision(item, original, competitors, old, group, witnesses, *, by_numbers=False):
    """Decide whether this row independently supports one existing flow.

    The later carrier must prove the record from its own cells: one readable
    original row, a uniquely named transaction reference cited nowhere else in
    its region, every stored field equal to the single active observation and
    every shared original column carrying the same literal as each registered
    carrier row. Anything less keeps the row pending; it never creates money.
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
        registered = _named_literals(other, by_numbers)
        if isinstance(registered, str) or not registered:
            return None, registered or "no_named_columns"
        if not (incoming.keys() <= registered.keys() or registered.keys() <= incoming.keys()):
            return None, "column_sets_differ"
        if any(not _same_literal(incoming[name], registered[name])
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
        placed = defaultdict(list)
        for entry in entries:
            placed[entry[4], entry[5]].append(entry)
        for item, member, number, _ in present:
            wrote = (created or {}).get((members.get(member), number), ())
            for fid, prior, *_ in sorted(placed.get((members.get(member), number), ()), key=lambda entry: entry[0] not in wrote):
                if unchanged(item, prior) and foldable(item, fid):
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
    clock: object
    turned: bool = False   # its payer and payee stand the other way round (``_turned_by_user``)


def _collision_records(plan, positions, by_position):
    """Read only the immutable fields needed across comparisons, in journal order.

    Two rows of one key can be many pages apart. Keeping a staged record or
    its details would pin the complete payload, including all audit notes.
    """
    from app import event_resolution
    from . import import_reprints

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
                                        event_resolution.DETAIL_FIELD in details, profile,
                                        import_reprints.second(by_position[pos], details), _turned_by_user(details))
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


_CLOCK_NOTE = re.compile(r"原表的(?:时刻)?「(.+?)」")


def _written_clock(details):
    """The clock a row writes that its time does not use (``structure_notes["clock"]``), as it reads and not as it is
    written: 93005, 093005 and 09:30:05.123 are 09:30:05. One to the minute, one nobody can read, and midnight, which a
    bank may write for a clock it does not know, say so (时刻 …); "" for none."""
    notes = details.get(table.table_structure_reading.DETAIL_FIELD)
    notes = json.loads(notes) if isinstance(notes, str) else notes
    if not (match := _CLOCK_NOTE.match((notes or {}).get("clock") or "")):
        return ""
    if re.fullmatch(r"\d{5}\.\d*[1-9]\d*|\d{6}\.\d{4,}", match[1].strip()):
        return f"时刻 {match[1].strip()}"  # A workbook's day number, or a clock no rule can tell from one.
    text = table._plain_stamp(match[1])
    figures = re.sub(r"\.0+$|[:：]|\.\d+$", "", text) if re.fullmatch(r"\d{5,6}(?:\.0+)?|\d{1,2}[:：]\d\d[:：]\d\d(?:\.\d+)?", text) else ""
    clock = None
    if figures and (figures := figures.zfill(6)) < "240000" and figures[2:4] < "60" and figures[4:] < "60":
        clock = f"{figures[:2]}:{figures[2:4]}:{figures[4:]}"
    elif "认不出" not in notes["clock"] and (found := stamp.time() if (stamp := table._time(text)) else table.table_financial.clock(text)):
        clock = f"{found:%H:%M:%S}" if found.second or text.count(":") > 1 else None
        text = f"{found:%H:%M}"
    if clock and clock != "00:00:00":
        return clock
    return f"时刻 {clock or text}"


def _companion_heading(name):
    # Capture runs inside the parser's reading context, comparison may run after it has closed.
    return table._norm(name).replace("帐", "账")


def _main_members(plan):
    """Registered own account columns by member and region. A column mapped elsewhere cannot name the bank."""
    regions = defaultdict(list)
    for column in plan.get("mapping_evidence", ()):
        name = _companion_heading(column.get("column")) if column["field"] == "self_account" else None
        regions[column["member_path"], column["header_row"]].append((column["column_index"] - 1, name))
    members = defaultdict(dict)
    for (path, header), columns in regions.items():
        own = tuple((i, name) for i, name in columns if name)
        if len(own) > 1 and any(name == "主账号" for _, name in own):
            members[path][header] = own, frozenset(i for i, name in columns if not name)
    return members


def _written_clocks(plan, mains, *, positions=None, wanted=None):
    """Clocks and the booked account beside a main account, on the same pass as the accepted positions."""
    clocks, accounts = {}, {}
    for record in plan["records"]:
        if positions is not None and type(record.get("member_path")) is not str:
            positions.clear()  # Let the ordinary member lookup handle an unexpected record.
            positions = None
        if record["disposition"] != "accepted" or not (number := record.get("source_row")):
            continue
        path, details = record["member_path"], record.get("details") or {}
        if wanted is not None and (path, int(number)) not in wanted:
            continue
        if clock := _written_clock(details):
            clocks[path, int(number)] = clock
        if path in mains and (ledger := details.get(SOURCE_LEDGER_FIELD)):
            observed = json.loads(ledger)
            header = observed.get("header_scope")
            if header in mains[path] and (own := (observed.get("row") or {}).get("self_account")):
                accounts[path, int(number)] = header, mains[path][header], own
        if positions is not None and path in positions:
            if type(number) is int:
                positions[path].add(number)
            else:
                positions.clear()
                positions = None
    return clocks, accounts


@lru_cache(maxsize=512)
def _companion_columns(headings, registered, other):
    """Recheck each registered role against its own physical column in the original region."""
    names = tuple(map(_companion_heading, headings))
    if any(i in other or not 0 <= i < len(names) or names[i] != name or names.count(name) != 1
           for i, name in registered):
        return None
    main = names.index("主账号")
    return (main, tuple(i for i, _ in registered if i != main),
            tuple(i for i, name in enumerate(names) if name in _OWN_BANK_HEADINGS and i not in other))


def _companions(original, binding):
    """The sub-account must actually be the one this row was booked under. A card or an unrelated
    column, a repeated heading or competing own numbers do not identify a companion."""
    header, columns, own = binding
    headings, literals = original[2]
    if header != original[0] or not (layout := _companion_columns(headings, *columns)):
        return {}
    main, accounts, banks = layout
    if main >= len(literals):
        return {}
    number = account_keys.spelling_key(_cell_literal(literals[main]))
    if not evidence_resolution._whole_number(number) or len(number) < 12:
        return {}
    stated = {account_keys.spelling_key(value) for i in accounts if i < len(literals) and (value := _cell_literal(literals[i]))}
    if not table._whole_account(own) or stated != {account_keys.spelling_key(own)}:
        return {}
    more = {WRITTEN_MAIN: f"主账号 {number}"}
    named = {text for i in banks if i < len(literals) and (text := _cell_literal(literals[i]))}
    if len(named) == 1:
        bank = named.pop()
        parts = re.split(r"银行|信用(?:合作)?社|信用联社", unicodedata.normalize("NFKC", bank))
        if len(parts) == 2 and counterparty.given(parts[0]) and not account_keys.masked(parts[0]):
            more[WRITTEN_BANK] = f"{bank} 1"  # A cell without any digit is not kept.
    return more


@lru_cache(maxsize=512)
def _physical_headings(headings):
    """A literal heading identical to an internal label is still an ordinary original column."""
    return tuple(f"{name} [列{i}]" if _companion_heading(name) in _BESIDE_NUMBERS else name
                 for i, name in enumerate(headings, 1))


def _with_clocks(clocks, found, accounts):
    """Original rows of this upload with ``WRITTEN_CLOCK`` as one more cell where the row writes such a clock, and
    ``WRITTEN_MAIN`` where a row writes a whole 主账号 beside its registered account."""
    for place, original in found.items():
        if not original or original[2] is None:
            continue
        headings, literals = original[2]
        more = {WRITTEN_CLOCK: clocks[place]} if place in clocks else {}
        if place in accounts:
            more.update(_companions(original, accounts[place]))
        physical = _physical_headings(headings)
        if more or physical != headings:
            blank = (None,) * (len(headings) - len(literals))
            found[place] = (*original[:2], ((*physical, *more), (*literals, *blank, *more.values())), *original[3:])
    return found


def _capture_numbers(plan, session, snapshot, decoded=None):
    """Read the number cells of every row of a folding table once (M5).

    Also read the physical roles of each two-ended list, including those
    without a number. A member every row of which was read is complete: a row of it
    without cells states no number. Cells go with the import's journal
    (``record_number_cells``) and its package.
    """
    docs = {d["member_path"]: d for d in plan["documents"]}
    layouts = _instruction_layouts(plan.get("mapping_evidence", ()))
    instruction_members = {path for path, _ in layouts}
    mains = _main_members(plan)
    wanted_members = {path for path, d in docs.items()
                      if len(d.get("header_rows") or ()) > 1 or may_hold_unnamed(d.get("columns") or ())
                      or path in mains or path in instruction_members
                      or any(_issued(name) or name in _ROW_ORDINAL for name in map(table._norm, d.get("columns") or ()))}
    positions = {path: set() for path in wanted_members}
    clocks, accounts = _written_clocks(plan, mains, positions=positions)
    wanted_members.update(path for path, _ in clocks if path in docs)
    # A one-region table with no such heading states no number on any row.
    complete = {path for path, d in docs.items() if path not in wanted_members and len(d.get("header_rows") or ()) == 1}
    if not wanted_members:
        plan[NUMBER_MEMBERS] = sorted(complete)
        return
    members = {m["member_path"]: m["sha256"] for m in plan["members"] if m["member_path"] in wanted_members}
    if positions and members.keys() <= positions.keys():
        wanted = {path: positions[path] for path in members if positions[path]}
    else:
        # A clock can make a member with no number heading relevant on its last
        # line. Read the complete member, including all preceding transactions.
        positions.clear()
        wanted = defaultdict(set)
        for record in plan["records"]:
            if (record["member_path"] in members and record.get("source_row")
                    and record["disposition"] == "accepted"):
                wanted[record["member_path"]].add(int(record["source_row"]))
    roles = defaultdict(set)
    for column in plan.get("mapping_evidence", ()):
        roles[column["member_path"], column["header_row"]].add(column["column_index"] - 1)
    mapped = {region: frozenset(indices) for region, indices in roles.items()}
    no_columns = frozenset()
    read, counted = {}, Counter()
    extra, checks = {}, None

    def take(found):
        nonlocal checks
        for (path, number), original in _with_clocks(clocks, found, accounts).items():
            # Named cells and the cells no heading names (H-b): a row with text
            # under a blank or repeated heading is read too, its member complete.
            named = _named_cells(original, mapped.get((path, original[0]), no_columns))
            if named is None:
                continue
            counted[path] += 1
            region = path, original[0]
            if region in layouts:
                headings, cells = original[2]
                if region not in extra:
                    extra[region] = _instruction_columns(headings, layouts[region])
                if extra[region] and (values := _instruction_values(extra[region], cells)):
                    if checks is None:
                        store = plan.get("_plan_store")
                        checks = store.mapping() if store is not None else {}
                    checks[path, number] = values
            if numbers := number_cells(*named):
                read[number_key(None, path, number)] = [original[0], len(original[2][0]), [list(cell) for cell in numbers]]

    if _original_rows(session, members, docs, wanted, plan["profile"], snapshot, decoded=decoded,
                      readings=table.source_readings(plan), merged=plan_merged_columns(plan), each=take) is None:
        read, counted = {}, Counter()
    complete.update(path for path, rows in wanted.items() if counted[path] == len(rows))
    # A late read error invalidates earlier pages too. Publish evidence only
    # for a completely read member, by its physical row rather than record_no.
    if checks is not None:
        for record in plan["records"]:
            if (record["disposition"] == "accepted" and record["member_path"] in complete
                    and (values := checks.get((record["member_path"], record["source_row"])))):
                _keep_instruction_evidence(record["details"], _as_told(values) if _turned_by_user(record["details"]) else values)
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

    def __init__(self, evidence):
        self.parent = {}
        self.evidence = evidence
        self.combined = {}

    def fields(self, item):
        root = self.find(item)
        return self.combined[root] if root in self.combined else self.evidence(root)

    def contrary(self, left, right):
        return instruction_conflict(self.fields(left), self.fields(right))

    def find(self, item):
        self.parent.setdefault(item, item)
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left, right):
        left, right = self.find(left), self.find(right)
        if left != right:
            # A blank role is compatible with a given one. It must never
            # connect two competing cards through a third, blank row.
            first, other = sorted((left, right))
            if more := self.fields(other):
                self.combined[first] = tuple(sorted(set(self.fields(first)).union(more)))
            self.combined.pop(other, None)
            self.parent[other] = first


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
    if not found.keys().isdisjoint(former := plan.get("_former_fold_rows") or ()):
        plan["_former_fold_rows"] = [item for item in former if item not in found]
    others = {place: alike - found.keys() for place, alike in {id(alike): alike for alike in peers.values()}.items()}
    for anchor in {anchor for anchor, _ in found.values()}:
        # The kept row stands for every fact-equal row of its table only when
        # each of them is now its repeat: D3's "kept apart" note no longer
        # holds then. A fact-equal row kept apart (a differing number, another
        # ledger) still makes the note true.
        if others[id(peers[anchor])] <= {anchor}:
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
        # One set for all the rows of a table: thousands of equal rows would each keep a copy of it.
        alike = {member: frozenset(positions) for member, positions in tables.items()}
        for key, positions in clusters.items():
            if len(positions) > 1:
                for pos in positions:
                    content[pos] = key
                    peers[pos] = alike[key[0]]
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


def _count_one_of_each(incoming, history, held, copies, plan, untold, reread):
    """Of rows that may be one posting, one counts (ruling of 2026-12-24): where every row of one time, amount
    and pair of ends is held and no registered flow they could repeat is counted, the first is booked. ``untold``:
    rows a registered flow holds that only a number standing for nothing tells apart (_UntellingNumbers); ``reread``: rows registered already."""
    for key, group in incoming.items():
        positions = sorted(row["_source_row"] for row in group if row["_source_row"] not in copies)
        if not positions or not held.issuperset(positions) or not untold.keys().isdisjoint(positions) or not reread.isdisjoint(positions):
            continue
        first = next(row for row in group if row["_source_row"] == positions[0])
        if any(not _states_another(first, entry[1]) for entry in history.get(key, ())):
            continue
        held.discard(positions[0])
        plan.get(_REFERENCE_HOLDS, {}).pop(positions[0], None)


def _way(row):
    own = row.get("self_account")
    if not own or row["trade_time"] is None:
        return None
    return "in" if row.get("payee_account") == own else "out" if row.get("payer_account") == own else None


def _posting(row, way):
    # Use the overlap key's clock basis, instant, amount and currency. The answer may swap the endpoints.
    return (*_key(row)[:4], row["self_account"], way)


def _told_apart(one, other):
    """Whether two rows of the same facts write two numbers, or two accounts on the other side."""
    def party(row):
        return next((row[side] for side in ("payer_account", "payee_account") if row.get(side) and row[side] != row["self_account"]), "")
    return any(left and right and left != right for left, right in ((one.get("trade_no"), other.get("trade_no")), (party(one), party(other))))


def _ruled(told):
    """Whether a row's direction is one the user may overrule: a column answer's or a repayment's."""
    from app import table_amount_sign as sign
    return told == sign.STATED_CONVENTION or (told or "").startswith(sign.REPAID_CONVENTION)


def _same_print(row, other, *, unwritten=False):
    """Whether two rows of one posting's facts, but for the way they go, are prints of it: of one second of the clock,
    or one day where no clock is written, with one balance after it. ``unwritten``: of one second, a print without a
    balance will do."""
    if _told_apart(row, other):
        return False
    left = [other.get("balance"), row.get("balance")]
    if None in left:
        # Midnight with an explicit offset is an instant, even when the other print writes another date.
        return unwritten and (row.get("trade_time_utc") is not None or not importer._tkey(row["trade_time"]).endswith("00:00:00"))
    return Decimal(left[0]) == Decimal(left[1])


def _booked(case, excluded, *, detail=None, value=None, numbers=(), beside=None, own=None):
    """The flows of the case's other active imports whose row's journal holds ``detail`` (with ``value``, where one is
    named), with what it holds (``told``), that carry one of ``numbers``, or that stand on an own account at a moment of
    one of the rows ``beside``. ``own``: only those of these own accounts."""
    from app.table_cancellation_links import active_support_sql
    told = f"json_extract_string(r.details_json,'$.{detail}')" if detail else "null"
    if beside is not None:
        # Retrieve comparable prints in the same clock used by _posting, including another UTC offset.
        found = """list_contains(?::varchar[],f.self_account) and (list_contains(?::timestamp[],f.trade_time_utc)
                   or f.trade_time_utc is null and list_contains(?::timestamp[],f.trade_time))"""
        instants, local = set(), set()
        for row in beside:
            zoned, stamp = _key(row)[:2]
            (instants if zoned else local).add(stamp)
        values = [sorted({row["self_account"] for row in beside}), sorted(instants), sorted(local)]
    elif detail:
        found, values = "contains(r.details_json,?)", [f'"{detail}"']
        if value is not None:
            found, values = f"{found} and contains(r.details_json,?) and {told}=?", [*values, f'"{value}"', value]
    else:
        found, values = "list_contains(?::varchar[],f.trade_no)", [sorted(numbers)]
    if own is not None:
        found, values = f"{found} and list_contains(?::varchar[],f.self_account)", [*values, sorted(own)]
    return db.q_raw(f"""select f.*,p.filename,r.source_id,r.member_path,{told} told
            from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
            join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            join flows f on f.case_id=l.case_id and f.id=l.flow_id
            where r.case_id=? and {found}
              and r.disposition in ('imported','duplicate')
              and {active_support_sql('p')} and not list_contains(?::varchar[],r.source_id) order by p.filename,r.record_no""",
                    [case, *values, list(excluded)])


class _Directions:
    """The rows that go by their balances, those the user answered, and those an answer turned (``balanced_otherwise``)."""
    def __init__(self):
        self.mine, self.answered, self.said = set(), set(), set()

    def __call__(self, number, notes):
        from app import table_amount_sign as sign
        if notes.get("direction_basis") == sign.RUNNING_BASIS:
            self.mine.add(number)
        if (given := notes.get(sign.ANSWER)) and sign.answered(given):
            self.answered.add(number)
        if notes.get("sign_convention") == sign.TURNED_ANSWER_CONVENTION:
            self.said.add(number)


class NothingMet(frozenset):
    """No row of the upload to hold, for none meets another or a registered flow: ``held_rows`` changed nothing.

    ``rows`` and ``directions`` are what it read of them, true of the plan while its count of edits is ``edits``.
    ``booked``: whether the case holds anything of another import."""
    rows, directions, edits, booked = (), None, None, True


def anything_booked(case):
    """Whether the case holds a payment or any import, active or withdrawn."""
    return db.q_raw("""select exists(select 1 from flows where case_id=?) or exists(select 1 from import_sources where case_id=?)
                         or exists(select 1 from import_source_operations where case_id=?) booked""", [case] * 3)[0]["booked"]


def _posting_notes(plan, rows):
    """Read an occurrence's live direction evidence together.

    The staged store can release a page as soon as we leave it. Keep
    identifiers only, never reuse notes across preview, commit or a rebind.
    """
    for row in rows:
        yield row, plan["records"][row["_source_row"] - 1]["details"]


def _one_number(one, other):
    return bool(one.get("trade_no")) and one["trade_no"] == other.get("trade_no")


def _by_posting(rows):
    found = defaultdict(list)
    for row in rows:
        if way := _way(row):
            found[_posting(row, way)].append(row)
    return found


def _opposite(row):
    return _posting(row, "in" if _way(row) == "out" else "out")


def _place(plan, row):
    record = plan["records"][row["_source_row"] - 1]
    return record["member_path"], int(record["source_row"])


def _opposed(row, own, others, numbered, *, printed=None):
    """Whether one of ``others``, rows printed elsewhere that go the other way, is this very posting. ``own``: the rows
    of its own table that go that way too. As many of them as another table prints account for that table's rows, and
    this one is a payment of its own. ``numbered``: known by one number, not by the facts alone. ``printed``: whether
    two rows are prints of one posting, asked of both sides: a payment and its return in one second are two."""
    def fits(other):
        return not _told_apart(row, other) and (not numbered or _one_number(row, other)) and (printed is None or printed(row, other))
    prints = Counter((other.get("source_id"), other["member_path"]) for other in others if fits(other))
    return max(prints.values(), default=0) > sum(map(fits, own))


def answered_otherwise(case, plan, rows, excluded=()):
    """The rows whose posting the user gave the other direction in another import. Counted as well, they would be money
    in and out. A row a rule or a column answer directs is known by its facts; one whose original states its direction by
    the balance after it (``_same_print``), or by its number (``_opposed``), and not where the case counts that direction
    under the number already."""
    from app import table_amount_sign as sign
    given = _by_posting([*(row for row in _booked(case, excluded, detail=sign.ANSWER) if sign.answered(row["told"])),
                         # An answer that speaks for its table moves these as well.
                         *(row for row in _booked(case, excluded, detail="sign_convention") if row["told"] == sign.FOLLOWED_CONVENTION)])
    if not given:
        return set()
    counted, found, stated = _by_posting(rows), set(), []
    for key, answers in given.items():
        for row in counted.get(_opposite(answers[0]), ()):
            details = plan["records"][row["_source_row"] - 1]["details"]
            if details.get(sign.ANSWER) or details.get("sign_convention") == sign.FOLLOWED_CONVENTION:
                continue
            if _ruled(details.get("sign_convention")):
                if any(not _told_apart(row, other) for other in answers):
                    found.add(row["_source_row"])
            elif _opposed(row, beside := _beside(plan, row, counted), answers, False, printed=_or_unwritten):
                found.add(row["_source_row"])
            elif _opposed(row, beside, answers, True):
                stated.append(row)
    if stated:
        there = _by_posting(_booked(case, excluded, numbers={row["trade_no"] for row in stated}))
        found.update(row["_source_row"] for row in stated if not any(
            _one_number(row, other) and not _told_apart(row, other) for other in there.get(_posting(row, _way(row)), ())))
    return found


def _or_unwritten(row, other):
    """As ``_same_print``; where one of the two writes no balance, one second of the clock or one number will do."""
    return _same_print(row, other, unwritten=True) or (
        None in (row.get("balance"), other.get("balance")) and _one_number(row, other) and not _told_apart(row, other))


def balanced_otherwise(case, plan, rows, excluded=(), held=(), met=None):
    """{row: reason} of the rows another import, or another table of this one, prints as well, with the same balance after
    them or without one, and counts the other way, where either of the two goes by its balances and not by its flag: a shorter export of
    the same ledger may not bear that out. Counted as well, the one payment would be money in and out. Of two tables of
    one import the row that goes by its balances counts, or by the user's answer that it does. ``held``: rows that wait
    already, and count nothing. ``met``: what ``held_rows`` found; the rows are read again unless nothing changed since."""
    from app import table_amount_sign as sign
    # Read again after any adoption or user answer. In the common unheld
    # case keep compact facts instead of pinning every live staged row.
    known = (not held and isinstance(met, NothingMet) and met.directions is not None
             and isinstance(rows, import_staging.StagedSequence) and met.edits == rows.store.edits)
    if known:
        rows = met.rows
    elif not held and isinstance(rows, import_staging.StagedSequence):
        rows = import_staging.row_facts(rows)
    else:
        rows = [row for row in rows if row["_source_row"] not in held]
    found = set()
    if known:
        directions = met.directions
    else:
        directions = _Directions()
        for row, notes in _posting_notes(plan, rows):
            directions(row["_source_row"], notes)
    mine, answered, said = directions.mine, directions.answered, directions.said
    if known and not met.booked and not mine and not said:
        return {}  # No posting elsewhere, and none here whose direction another row could speak against.
    counted = _by_posting(rows)
    theirs = _by_posting(_booked(case, excluded, detail="direction_basis", value=sign.RUNNING_BASIS,
                                 own={row["self_account"] for row in rows}))
    turned = [row for row in rows if row["_source_row"] in mine and _way(row)]
    there = _by_posting(_booked(case, excluded, beside=turned)) if turned else {}
    for elsewhere, among in ((theirs, None), (there, mine)):
        for key, others in elsewhere.items():
            for row in counted.get(_opposite(others[0]), ()):
                if (among is None or row["_source_row"] in among) and _opposed(
                        row, _beside(plan, row, counted), others, False, printed=_or_unwritten):
                    found.add(row["_source_row"])
    if found:
        # A table that prints the row's own payment too, besides the one that goes the other way, says nothing against it.
        doubted = [row for row in rows if row["_source_row"] in found]
        alike = _by_posting(_booked(case, excluded, beside=doubted))
        for row in doubted:
            def prints(others):
                return Counter((other.get("source_id"), other["member_path"]) for other in others if _or_unwritten(row, other))
            same, against = (prints(alike.get(key, ())) for key in (_posting(row, _way(row)), _opposite(row)))
            own = sum(_or_unwritten(row, other) for other in counted[_posting(row, _way(row))]
                      if _place(plan, other)[0] == _place(plan, row)[0])
            if against and all(same[table] >= own for table in against):
                found.discard(row["_source_row"])
        # Balances that prove the direction of one of the two decide it, whichever file came first (ruling of 2026-12-26):
        # both are booked, and are one payment where the row of its number proves nothing, else asked (``same_side_pairs._marked_otherwise``).
        # So the payment still counts when either file is withdrawn.
        answers = {row["id"] for row in _booked(case, excluded, beside=doubted, detail=sign.ANSWER) if sign.answered(row["told"])}
        proved = {row["id"] for group in theirs.values() for row in group}

        def settles(row, other):
            """Two balances that differ, or two proofs, leave it to the question; a print that agrees with the row says no more."""
            mark = other["id"] in proved, row["_source_row"] in mine
            return other["id"] not in answers and (mark[0] != mark[1] if _way(other) != _way(row) else mark != (True, False))
        for row in doubted:
            if row["_source_row"] not in found or not (stated_trade_no(row) or "").strip("0") or sign.answered(
                    plan["records"][row["_source_row"] - 1]["details"].get(sign.ANSWER)):
                continue
            named = [other for key in (_posting(row, _way(row)), _opposite(row)) for other in alike.get(key, ()) if _one_number(row, other)]
            if any(_way(other) != _way(row) for other in named) and all(settles(row, other) for other in named) and not any(
                    _one_number(row, other) for other in _beside(plan, row, counted)):
                found.discard(row["_source_row"])
    if found & mine:
        plan[BALANCED_HERE] = True
    found = dict.fromkeys(found, BALANCED_REASON)
    for leads, reason in ((said, ANSWERED_REASON), (mine, BALANCED_REASON)):
        for row in rows if leads else ():
            if row["_source_row"] not in leads or row["_source_row"] in found or not _way(row):
                continue
            member = _place(plan, row)[0]
            for other in counted.get(_opposite(row), ()):
                number = other["_source_row"]
                if (_place(plan, other)[0] != member and number not in found and number not in answered
                        and (number not in leads or number > row["_source_row"])
                        and _opposed(other, _beside(plan, other, counted), [
                            {**one, "member_path": member} for one in counted[_posting(row, _way(row))]
                            if _place(plan, one)[0] == member and one["_source_row"] in leads and one["_source_row"] not in found],
                            False, printed=_or_unwritten)):
                    found[number] = reason
    return found


def _beside(plan, row, counted):
    """The rows of the row's own table that print its facts and go the other way."""
    return [other for other in counted.get(_opposite(row), ()) if _place(plan, other)[0] == _place(plan, row)[0]]


def counted_otherwise(case, plan, rows, excluded=(), given=()):
    """(error code, file name or None) where a posting of this plan counts the other way against the user's answer about
    it, or None. ``given``: the places ((member, source row)) answered now. Asked inside the write: another import may
    have come since the answer was given.

    Against a row a rule or a column answer directs, their facts are enough. Against a direction the original states or
    the user gave, one balance (``_same_print``) or number has to name both, printed in two tables or files; or this row
    waited for that answer."""
    from app import table_amount_sign as sign
    direct, followed = [], []
    for row, notes in _posting_notes(plan, rows):
        if (answer := notes.get(sign.ANSWER)) and sign.answered(answer):
            direct.append(row)
        if notes.get("sign_convention") == sign.FOLLOWED_CONVENTION:
            followed.append(row)
    answered = _by_posting([*direct, *followed])
    if not answered:
        return None
    for row in _booked(case, excluded, detail="sign_convention"):
        if _ruled(row["told"]) and _way(row) and any(not _told_apart(row, other) for other in answered.get(_opposite(row), ())):
            return "row_direction_shared", row["filename"]
    counted = _by_posting(rows)
    asked = [row for found in answered.values() for row in found if _place(plan, row) in given]
    if asked:    # The answer may be the one that moved the rest of its table.
        tables, there = {_place(plan, row)[0] for row in asked}, {row["_source_row"] for row in asked}
        asked += [row for row in followed if _place(plan, row)[0] in tables and row["_source_row"] not in there]
    for row in asked:
        member = _place(plan, row)[0]
        beside, others = _beside(plan, row, counted), [{**other, "member_path": path} for other in counted.get(_opposite(row), ())
                                                       if (path := _place(plan, other)[0]) != member]
        if _opposed(row, beside, others, True) or _opposed(row, beside, others, False, printed=_or_unwritten):
            return "row_direction_opposed", None
    waited = {(row["member_path"], int(row["source_row"])) for row in db.q_raw(
        "select member_path,source_row from import_records where case_id=? and reason_code=? and list_contains(?::varchar[],source_id)",
        [case, ANSWERED_REASON, list(excluded)])}
    printed = _by_posting(_booked(case, excluded, beside=asked)) if asked else {}
    for row in asked:
        others = [other for other in printed.get(_opposite(row), ()) if _or_unwritten(row, other)]
        if _opposed(row, _beside(plan, row, counted), others, False, printed=_or_unwritten):
            return "row_direction_shared", others[0]["filename"]
    numbers = {row["trade_no"] for row in asked if row.get("trade_no")}
    named = _by_posting(_booked(case, excluded, numbers=numbers)) if numbers else {}
    told = _by_posting(_booked(case, excluded, detail=sign.ANSWER)) if waited else {}
    for row in asked:
        for elsewhere, numbered in ((named, True), (told if _place(plan, row) in waited else {}, False)):
            if _opposed(row, _beside(plan, row, counted), others := elsewhere.get(_opposite(row), ()), numbered):
                return "row_direction_shared", others[0]["filename"]
    return None


def held_rows(case, plan, rows, session, snapshot, *, commit=False, excluded=(), check_repeat_v2=False, met_nothing=False):
    """Rows of this upload to hold, and how the others meet registered flows.

    ``commit``: the binding that writes; only it reads every row's number
    cells for the case (a preview compares registered rows by theirs).
    ``excluded``: registered sources this upload is about to replace (an
    upgrade re-read, app/services/upgrade_reread.py); their rows are not met.
    ``met_nothing``: the preview found ``NothingMet`` for this very plan in a case as empty as it is now.
    """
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
    _forget_same_ledger_repeats(plan)
    from . import import_reprints
    import_reprints.forget(plan)
    plan.pop(same_ledger_repeat.DEFERRED, None)
    plan.pop(same_ledger_repeat.EDGE_CHANGED, None)
    if rows and session and session["suffix"] not in SUFFIXES:
        # An imported format this check cannot read is never counted unchecked:
        # its rows wait, under their own reason.
        plan[HOLD_REASONS] = {row["_source_row"]: UNCHECKED_REASON for row in rows}
        return set(plan[HOLD_REASONS])
    if not rows or not session:
        if commit and session:
            # No comparable row to read: the commit read every member it has
            # (none), so the source records the duplicate reading as one with
            # rows does (table_import.source_readings, upgrade_reread).
            plan[NUMBER_MEMBERS] = []
        return set()
    archived = session["suffix"] in rar_archive.ARCHIVE_SUFFIXES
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
    decoded = _DecodedSheets()
    if commit and (folding or container or evidence or compare_originals or plan["profile"] in _BY_ORIGINALS):
        # Every table, archive member and evidence table registers the cells
        # a later import or the same-side analysis compares (M5, review
        # item 9): a restored package then reads as the originals did.
        _capture_numbers(plan, session, snapshot, decoded)
    if met_nothing:
        return NothingMet()
    edits = rows.store.edits if isinstance(rows, import_staging.StagedSequence) else None
    rows = import_staging.row_facts(rows)
    incoming = defaultdict(list)
    for row in rows:
        # The guard only acts on a comparable monetary observation in this
        # case, with its own clock basis and at least one known endpoint: an
        # account, or only a name (H4: ruling D3 never depends on accounts).
        if row.get("currency") and (row.get("payer_account") or row.get("payee_account")
                                    or row.get("payer_name") or row.get("payee_name")):
            incoming[_key(row)].append(row)
    def read_as():
        structure = table.table_structure_reading
        return structure.reading(structure.structured(readings) and structure.session_reading(
            max(structure.POLICIES.index(readings[structure.RECEIPT_KEY]) + 1, 2)), session.get("filename") or "",
            days=table.table_amount_sign.reads_days(readings))

    # A table the upload holds twice is one table: its second copy follows the first, which is compared alone.
    def sheets_of(members):
        try:
            with snapshot({**session, "source_state": session.get("source_state", "retained")}, snapshot=True) as stream, \
                    read_as(), table.historical_cell_reading(not table.cell_read(readings)):
                return [(path, sheet["rows"]) for path, sheet in _registered_sheets(
                    stream, session["suffix"], plan["profile"], members, decoded, readings=readings, unreadable=set()) if path in members]
        except (ServiceError, table.TableImportError, ValueError, OSError, BadZipFile):
            return []

    readings = table.source_readings(plan)
    bound = plan.get("_trial_occurrence_links", {}).keys()
    directions = None if bound else _Directions()
    with read_as():
        unbound = {row["_source_row"]: row for row in rows if row["_source_row"] not in bound}
        twice, reprinted, page_questions = import_reprints.table_prints(plan, unbound, sheets_of, directions)
        del unbound  # Release this temporary index before building the registered-flow query.
        # An answer of the user's is not taken back: both count as answered, and the row says what speaks against it.
        # A row that three pages print is told of the second's; the answer may name the first's.
        printed_before = set()
        for pos in reprinted:
            kept = pos
            while kept in reprinted:
                kept = reprinted[kept][0]
                printed_before.add((pos, kept))
        for pos in {pos for pos, _ in import_reprints.told_two(case, plan, printed_before)}:
            del reprinted[pos]
            details = plan["records"][pos - 1]["details"]
            if PAGE_ANSWER_REASON not in details.get("reason", ""):
                details["reason"] = (details.get("reason", "") + " " + PAGE_ANSWER_REASON).strip()
        twice |= reprinted
    if twice:
        for key, group in incoming.items():
            incoming[key] = [row for row in group if row["_source_row"] not in twice]
    if not incoming:
        return set()
    others_here = anything_booked(case)
    args = [list(x) for x in zip(*incoming)] if others_here else None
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
                   json_extract_string(r.details_json,'$.flow_sha256')),
               case when contains(r.details_json,'{import_reprints.OWN_NUMBER}') then json_extract_string(json_extract_string(
                   r.details_json,'$.table_structure_basis'),'$.duplicate_support.{import_reprints.OWN_NUMBER}') end,
               {INSTRUCTION_SQL}, {MISSING_INSTRUCTION_SQL}
        from import_records r
        join selected v on r.case_id=v.case_id and r.source_id=v.source_id and r.record_no=v.source_row
        join import_sources s on s.case_id=v.case_id and s.source_id=v.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path and m.role='table'
        where r.case_id=? and r.disposition in ('imported','duplicate')""",
        [*args, case, *([sorted(excluded)] if excluded else []), case]) if others_here else None
    del args  # The six column lists are used only to bind this query.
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
    while cursor is not None and (batch := cursor.fetchmany(1024)):
        for fid, *values in batch:
            prior = dict(zip(fields, values[:len(fields)]))
            (src, version, member, sha, number, alternate,
             filename, sheet, row_kind, source_sha, encoding, record_key, declared, voucher, link,
             repeated, observed, own_number, instruction, missing_instruction) = values[len(fields):]
            if (key := _key(prior)) not in incoming:
                continue
            if link == "imported":
                created[sha, number].add(fid)
            # P5 can promote the surviving duplicate to imported. The
            # observation still belongs to this physical row, not the role.
            prior["_observed_sha256"] = observed
            prior[_OWN_NUMBER] = own_number
            if instruction or missing_instruction:
                prior["_instruction_fields"] = instruction_fields(instruction) if instruction else None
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
    collisions = {key for key, group in incoming.items() if len(group) > 1 or key in history or key in read_only}
    replays_here = set()
    by_position, similar = import_reprints.by_position(rows), {}
    if others_here:
        import_reprints.read_books(case, plan, by_position, excluded)
        similar = import_reprints.candidates(case, incoming, history, replays_here, by_position.still, excluded)

    def file_of(member):
        """The physical file a member belongs to (H2): every sheet of one workbook is one file."""
        if not container and not evidence:
            return ""
        return table.archive_workbook_path(member) or member

    # Rows of two files may print one posting under other facts, and so may one table read twice.
    shared = import_reprints.shared(plan, incoming, by_position, file_of) if container or evidence else []
    moved = set()
    restated = import_reprints.restated(plan, incoming, by_position, moved)
    sheets = import_reprints.sheets(plan, incoming, file_of)
    moment_groups = import_reprints.at_one_moment(plan, incoming)
    if not twice and not page_questions and not collisions and not similar and not shared and not restated and not moment_groups and not sheets and not import_reprints.read_otherwise(case, plan, excluded):
        met = NothingMet()
        met.rows, met.directions, met.edits, met.booked = rows, directions, edits, others_here
        return met
    if not others_here:
        import_reprints.read_books(case, plan, by_position, excluded)
    # As this upload writes them: a row may take the facts of the posting it prints below.
    written_here = {pos: stated_trade_no(row) for pos, row in by_position.items()}
    members = {m["member_path"]:m["sha256"] for m in plan["members"]}
    docs = {d["member_path"]:d for d in plan["documents"]}
    positions = {item["_source_row"] for key in collisions for group in (incoming[key], read_only[key]) for item in group}
    positions |= similar.keys() | {pos for files in (*shared, *sheets) for found in files.values() for pos in found}
    positions |= {pos for found in (*restated, *moment_groups) for pos in found}
    collision_records, wanted = _collision_records(plan, positions, by_position)
    unreadable_here, unreadable_old, joined_old, joined_here = set(), defaultdict(set), defaultdict(set), set()
    actual = _original_rows(session, members, docs, wanted, plan["profile"], snapshot, exclusivity=True, decoded=decoded,
                            readings=table.source_readings(plan), unreadable=unreadable_here,
                            joined=joined_here, merged=plan_merged_columns(plan))
    main_members = _main_members(plan)
    clocks, accounts = _written_clocks(plan, main_members, wanted=actual)
    _with_clocks(clocks, actual, accounts)
    del clocks, accounts
    structure = table.table_structure_reading
    descriptions = structure.description_regions(plan)
    former_descriptions = {}
    instructions = _instruction_layouts(plan.get("mapping_evidence", ())) if folding or record_b1 else {}
    old_instructions, legacy_instructions = {}, set()
    earlier_readings = set()
    old = {}
    for src, (prior_members, positions, profile) in previous.items():
        saved = db.q_raw("""select * from import_sessions
            where case_id=? and import_id=? and stage='done' and source_state='retained'""", [case,src])
        if not saved and profile not in table.READING_PROFILES:
            continue
        readings = _registered_readings(saved[0] if saved else {"import_id": src})
        if profile in table.READING_PROFILES and readings.get(structure.RECEIPT_KEY) in structure.POLICIES[:3]:
            earlier_readings.add(src)
        if descriptions and profile in table.READING_PROFILES:
            former_descriptions[src] = readings.get(structure.RECEIPT_KEY)
        if not saved:
            continue
        receipt = json.loads(saved[0]["result_json"] or "{}")
        summary = receipt.get("table_summary") or {}
        if (instructions and (folding_profile(profile) or pending_kind(profile) == "record")
                and readings.get(structure.RECEIPT_KEY) in structure.POLICIES[structure.EXPANDED_HEADINGS - 1:]):
            old_instructions[src] = _instruction_layouts(summary.get("mapping_evidence") or ())
            if readings.get("posting_identity") == "posting-identity-v27+unmapped-source-reference-v5":
                legacy_instructions.add(src)
        documents = {d["member_path"]:d for d in summary.get("documents", ())}
        old[src] = _original_rows(saved[0], prior_members, documents, positions, profile, snapshot, exclusivity=True,
                                  readings=readings, unreadable=unreadable_old[src], joined=joined_old[src],
                                  merged=source_merged_columns(case, src))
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
                        and e["basis"] in ("model_verified", "manual_override") and optional_summary_heading(e["column"])}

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

    def summary_read(src, prior, other):
        """Whether a summary only one of a row and this registered one writes may mean anything (``omitted_summary``,
        the longer export of ``structure.left_unread``)."""
        if prior.get("summary"):
            return bool(previous_summaries.get(src))
        return src in former_descriptions or bool(chosen_summaries) and (
            not other or other[2] is None or _unused_summary_column(other[2][0], other[10]) is not None)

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

    states_clock = {}

    def own_clock_first(fids, key, numbers):
        """The flows that carry the row's own clock before those that carry none."""
        if not (clock := (numbers or {}).get(WRITTEN_CLOCK)):
            return list(fids)
        by_flow, _ = registered_facts.flows(key)
        same = {fid for fid in fids if any((found := registered_numbers(entry)) is not None
                and (found[1] or {}).get(WRITTEN_CLOCK) == clock for entry in by_flow.get(fid, ()))}
        return sorted(fids, key=lambda fid: fid not in same)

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

    def place_and_cells(row):
        record = collision_records.get(row["_source_row"])
        return (None, None) if record is None else (record.member, actual.get((record.member, record.number)))

    def registered_cells(entry):
        return old.get(entry[2], {}).get((entry[3], entry[5]))

    other_columns, column_questions = _OtherColumns(incoming, history, place_and_cells, registered_cells), defaultdict(dict)

    def told_by_a_column(item, member, original, entry):
        """Whether a column nobody has read tells this row from a registered row. A balance on both decides instead, and
        so does one on either where the balances before and after the row close: its file then leaves no payment out."""
        if None not in (item.get("balance"), entry[1].get("balance")) or not other_columns.tell(
                (None, member), original, (entry[2], entry[3]), registered_cells(entry)):
            return False
        return not (closes_here(item) if item.get("balance") is not None else closes_there(entry))

    def told_here(pos, peer):
        """The same of two rows of this upload in two files."""
        rows = by_position[pos], by_position[peer]
        if None not in (rows[0].get("balance"), rows[1].get("balance")):
            return False
        (member, original), (peer_member, other) = map(place_and_cells, rows)
        return other_columns.tell((None, member), original, (None, peer_member), other) and not any(
            row.get("balance") is not None and closes_here(row) for row in rows)

    def closed(earlier, row, later):
        """Whether one row before and one after, each with its balance, leave no room for a payment beside this one."""
        if len(earlier) != 1 or len(later) != 1 or None in (balances := [entry.get("balance") for entry in (*earlier, row, *later)]):
            return False
        before, after, last = (Decimal(str(balance)) for balance in balances)
        return before + moves(row) == after and after + moves(later[0]) == last

    def closes_here(row):
        if not row.get("self_account") or not row.get("trade_time") or _own_side(row) is None or unread(row["_source_row"]):
            return False
        times, moments, _ = page_of(row["_source_row"])
        at = bisect_left(times, when := same_ledger_repeat.moment(row))
        return 0 < at < len(times) - 1 and len(moments[when]) == 1 and closed(moments[times[at - 1]], row, moments[times[at + 1]])

    def closes_there(entry):
        """The same of a registered row, in the file that states it."""
        row, source = entry[1], entry[2]
        if row.get("balance") is None or not row.get("self_account") or not row.get("trade_time") or _own_side(row) is None:
            return False
        beside = db.q_raw("""
            with page as (select coalesce(v.trade_time_utc,v.trade_time) tm,v.trade_time_utc is not null utc,v.amount,v.balance,
                          v.self_account,v.payer_account,v.payee_account from flow_sources f join flows v on v.case_id=f.case_id and v.id=f.flow_id
                          where f.case_id=? and f.source_id=? and v.self_account=? and v.currency=?)
            select * from page where tm in (?, (select max(tm) from page where tm<?), (select min(tm) from page where tm>?)) order by tm""",
            [case, source, row["self_account"], row["currency"], *[row.get("trade_time_utc") or row["trade_time"]] * 3])
        at = row.get("trade_time_utc") or row["trade_time"]
        return len(beside) == 3 and len({entry["utc"] for entry in beside}) == 1 and str(beside[1]["tm"]) == str(at) and closed(beside[:1], row, beside[2:])

    def ask_by_a_column(pos, sha256, number, trade_no):
        column_questions[pos][f"{sha256}:{number}:{hashlib.sha256((trade_no or '').encode()).hexdigest()[:12]}"] = None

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
    # {position: its posting's root}: rows released from an unproved-copy hold (item 1).
    unproved = {}
    untelling, number_questions = _UntellingNumbers(case, rows, incoming, history, plan["records"]), defaultdict(dict)
    card_questions, card_notes, card_asked, printed_twice = defaultdict(dict), {}, set(), set()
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

    # The rows that print a posting another row or a registered flow states already (v14) leave the
    # comparison below: they follow that posting, whatever becomes of it.
    from .imports import READING_HISTORY_LINKS
    barred = linked.keys() | plan.get(READING_HISTORY_LINKS, {}).keys() | {
        pos for pos, record in collision_records.items() if record.verified}

    def without(taken):
        for key, group in list(incoming.items()):
            if any(row["_source_row"] in taken for row in group):
                incoming[key] = [row for row in group if row["_source_row"] not in taken]

    def numbers_of(pos):
        # A row the comparison does not take up has no original read: its numbers are not known.
        record = collision_records.get(pos)
        original = actual.get((record.member, record.number)) if record is not None else None
        named = _named_cells(original, frozenset().union(*roles.get(
            (collision_records[pos].member, original[0]), {}).values())) if original else None
        # A cell no heading names may hold a number of its own wherever it holds a digit.
        return _issued_numbers(named[0]) if named is not None and not any(
            character.isdigit() for text in _unnamed_texts(named[1]) for character in str(text)) else None

    carded = {}

    def own_card(pos):
        """The own card a row writes (empty where its cell is blank) and its column (from 1), or None. A row that names
        no card is on the card of the row told to be the same posting."""
        if pos in carded:
            return carded[pos]
        record = collision_records.get(pos)
        original = actual.get((record.member, record.number)) if record is not None else None
        columns = roles[record.member, original[0]].get("self_card", ()) if original and original[2] else ()
        if len(columns) != 1:
            return None
        [index] = columns
        text = _cell_literal(original[2][1][index]) if index < len(original[2][1]) else None
        return None if text is None else (text.strip(), index + 1)

    pages, card_lines, separate_books = {}, {}, {}

    def reads_on(lines):
        """Whether the balance of every line follows from a line of its own moment or of the moment before it."""
        moments = defaultdict(list)
        for moment, moved, balance in lines:
            moments[moment].append((moved, balance))
        before = None
        for moment in sorted(moments):
            here = {balance for _, balance in moments[moment]}
            if before is not None and any(balance - moved not in before | here for moved, balance in moments[moment]):
                return False
            before = here
        return True

    def own_books(pos, peer_pos, cards):
        """Whether the two cards of one account keep a running balance each: either card's rows read on by
        themselves, and all rows of the account put together by their time do not (one ledger would)."""
        if not pages:
            for entry in by_position.values():
                record = plan["records"][entry["_source_row"] - 1]
                noted = record["details"].get("source_ledger_evidence")
                card = (json.loads(noted).get("own_card") or "").strip() if noted else ""
                pages.setdefault((file_of(record["member_path"]), entry.get("self_account") or "",
                                  entry.get("currency") or ""), {}).setdefault(card, []).append(entry)
        row = by_position[pos]
        account = file_of(collision_records[pos].member), row.get("self_account") or "", row.get("currency") or ""
        pair = account, frozenset(cards)
        if pair not in separate_books:
            if account not in card_lines:
                card_lines[account] = lines = defaultdict(set)
                for card, entries in pages.get(account, {}).items():
                    for entry in entries:
                        side = _own_side(entry)
                        amount = Decimal(entry["amount"])
                        lines[card].add((importer._tkey(entry.get("trade_time_utc") or entry["trade_time"]),
                                         None if side is None else amount if side else -amount,
                                         None if entry.get("balance") is None else Decimal(entry["balance"])))
                whole = set().union(*lines.values())
                # A row of the file that is not booked may be the one the balances miss.
                lines[None] = not any(None in line for line in whole) and not reads_on(whole) and not any(
                    record["disposition"] == "unresolved" and file_of(record["member_path"]) == account[0] for record in plan["records"])
            one, other = (card_lines[account].get(card, set()) for card in cards)
            # Two books that leave two balances alike at the same moments are one, whatever a page lacks.
            separate_books[pair] = bool(card_lines[account][None] and one and other
                                        and len({balance for _, _, balance in one & other}) < 2
                                        and reads_on(one) and reads_on(other) and not reads_on(one | other))
        return separate_books[pair]

    def told_whole(row):
        """Whether a row states a transaction number, zeros alone being none, and the balance after it."""
        return bool((stated_trade_no(row) or "").strip("0")) and untelling.states_balance(row)

    pages_of, slots_of, unread_in, read_so = {}, {}, {}, {}

    left_out = None

    def aside():
        nonlocal left_out
        if left_out is None:
            left_out = import_reprints.left_out(plan, by_position)
        return left_out

    def page_of(pos):
        """The rows of the own account and currency in the file of a row, those that count nothing with them
        (``import_reprints.left_out``), by their time: ``(times in order, {time: [row]},
        their positions in order)``."""
        row = by_position[pos]
        if not pages_of:
            for entry in (*by_position.values(), *aside().values()):
                if entry.get("self_account") and entry.get("trade_time") and _own_side(entry) is not None:
                    pages_of.setdefault((file_of(plan["records"][entry["_source_row"] - 1]["member_path"]), entry["self_account"],
                                         entry.get("currency") or ""), defaultdict(list))[same_ledger_repeat.moment(entry)].append(entry)
            for key, moments in pages_of.items():
                pages_of[key] = sorted(moments), moments, sorted(entry["_source_row"] for entries in moments.values() for entry in entries)
        return pages_of[file_of(plan["records"][pos - 1]["member_path"]), row["self_account"], row.get("currency") or ""]

    def moves(row):
        amount = Decimal(str(row["amount"] or 0))
        return amount if _own_side(row) else -amount

    def unread(pos):
        """The rows of the file of a row that the import could not book, and that may be of its account and currency:
        ``[(position, written time or None)]``."""
        if not unread_in:
            unread_in[None] = ()
            for record in plan["records"]:
                if record["disposition"] in ("unresolved", "review") and record["source_row"] is not None:
                    details = record["details"]
                    own = (json.loads(details.get("identity_cells") or "{}").get("self") or {}).get("account") or {}
                    own = own.get("value") or (json.loads(details.get("source_ledger_evidence") or "{}").get("row") or {}).get("self_account") or ""
                    clocks = [value.get("wall_clock") if value.get("utc") is None else None for value in
                              json.loads(details.get("source_time_evidence") or "{}").get("values") or () if value.get("role") == "transaction"]
                    try:
                        clock = dt.datetime.fromisoformat(clocks[0]) if len(clocks) == 1 and clocks[0] else None
                    except ValueError:
                        clock = None
                    unread_in.setdefault(file_of(record["member_path"]), []).append((re.sub(r"\s", "", own), record["record_no"], clock))
        own = re.sub(r"\s", "", by_position[pos]["self_account"])
        return [(at, clock) for account, at, clock in unread_in.get(file_of(plan["records"][pos - 1]["member_path"]), ()) if account in ("", own)]

    def stands_between(rows, places, here, when, since):
        """Whether one of ``unread`` rows may stand between the time ``since`` and ``when``: by its written time, and by its
        place in the file where it writes none."""
        until = when[0][1]
        if until.time() == dt.time.min:
            until = until.replace(hour=23, minute=59, second=59, microsecond=999999)    # The day alone: any time of it.
        elif not until.second and not until.microsecond:
            until = until.replace(second=59, microsecond=999999)

        def may_stand(at, clock):
            if clock is None or when[0][0] != "wall":
                return first <= at <= last
            if clock.time() == dt.time.min:
                return since.date() <= clock.date() <= when[0][1].date()
            return since.replace(second=0, microsecond=0) <= clock <= until
        if not rows:
            return False
        # Up to the next booked rows of the account on either side.
        before, after = bisect_left(places, min(here)), bisect_right(places, max(here))
        first, last = places[before - 1] if before else 0, places[after] if after < len(places) else len(plan["records"])
        return any(may_stand(*row) for row in rows)

    def by_the_balances(pos):
        return balances_around(pos)[0]

    def leads(starts, end, rows):
        """Whether the balances that the rows of one second print fit: ``(movement, balance)`` of each leads from one of
        ``starts`` through every row to ``end`` (None: wherever it leads), or each prints the balance after all of them.
        A row that is read the wrong way round breaks it."""
        if len({balance for _, balance in rows}) == 1 and end in (None, rows[0][1]) and rows[0][1] - sum(moved for moved, _ in rows) in starts:
            return True
        # Each row leads from the balance before it to the one it states: a walk over all of them needs one start, one
        # end and no part of its own. Rows that move back and forth alone (100, -10, +10) belong to it by a balance.
        steps = [(balance - moved, balance) for moved, balance in rows]
        surplus = Counter(before for before, _ in steps)
        surplus.subtract(after for _, after in steps)
        ends = Counter({balance: -more for balance, more in surplus.items() if more})
        for start in starts:
            walked = Counter([end if end is not None else start + sum(moved for moved, _ in rows)])
            walked.subtract([start])
            reached, met = {start}, set()
            while met != reached:
                met = set(reached)
                reached |= {after for before, after in steps if before in met}
            if ends == Counter({balance: more for balance, more in walked.items() if more}) and all(before in reached for before, _ in steps):
                return True
        return False

    def all_paid(pos):
        """Whether the balances before and after the second of a row count every row of its account that the file lists
        in it, and would not if any of those alike were listed again: then each is a payment, and nothing is asked. Both
        neighbours in time have to state one balance, and every time between them the second. The balances printed in that
        second have to agree: they lead from the one through every row to the other, or each row states the last one."""
        row = by_position[pos]
        if not row.get("self_account") or not row.get("trade_time") or _own_side(row) is None:
            return False
        (times, moments, _), when = page_of(pos), same_ledger_repeat.moment(row)
        at = bisect_left(times, when)
        if not 0 < at < len(times) - 1 or unread(pos) or row["self_account"] in still_here():
            return False
        earlier, here, later = moments[times[at - 1]], moments[when], moments[times[at + 1]]
        if len(here) > SMALL_MOMENT or any(
                same_ledger_repeat.decimal(entry.get("balance")) is None
                or import_reprints.second(entry, plan["records"][entry["_source_row"] - 1]["details"]) is None
                for entry in (*earlier, *here, *later)) or (
                (when[0][0], when[0][1].replace(hour=0, minute=0, second=0, microsecond=0)), True) in moments:
            return False
        entry_balances = {same_ledger_repeat.decimal(entry["balance"]) for entry in earlier}
        exit_balances = {same_ledger_repeat.decimal(entry["balance"]) - moves(entry) for entry in later}
        if len(entry_balances) != 1 or len(exit_balances) != 1:
            return False
        entry_balance = entry_balances.pop()
        change = exit_balances.pop() - entry_balance
        # What the second may have moved: each kind of row once, or as often again as it is listed.
        kinds = Counter((moves(entry), same_ledger_repeat.decimal(entry["balance"])) for entry in here)
        sums = Counter({Decimal(0): 1})
        for (moved, _), often in kinds.items():
            sums, former = Counter(), sums
            for total, ways in former.items():
                for times_paid in range(1, often + 1):
                    sums[total + moved * times_paid] += ways
        if sums[change] != 1 or change != sum(map(moves, here)):
            return False
        return leads({entry_balance}, entry_balance + change, [(moves(entry), same_ledger_repeat.decimal(entry["balance"])) for entry in here])

    def balances_around(pos):
        """``read_balances`` of a row, once for all that write its second, amount, side and balance."""
        row = by_position[pos]
        if not row.get("self_account") or not row.get("trade_time") or _own_side(row) is None or row.get("balance") is None:
            return None, False
        key = file_of(plan["records"][pos - 1]["member_path"]), *slot_of(row)
        if key not in read_so:
            read_so[key] = read_balances(pos)
        return read_so[key]

    def read_balances(pos):
        """``(how often, whether a row the import could not book may stand among them)``: how often the balances around it
        say that the rows which write the second, amount, side and balance of this one were paid: "once", "each" (each
        row a payment), or None. A bank may print the closing balance of a second beside each of its rows, so all of
        them are read together. "once" needs the balance right before in the same file, and no movement without a
        balance, nor a row the import could not book, that may have come in between. As much moved the other way within
        the second, or at a time of the day that is not written, leaves both possible."""
        row, (times, moments, places) = by_position[pos], page_of(pos)
        when, left, change = same_ledger_repeat.moment(row), same_ledger_repeat.decimal(row.get("balance")), moves(row)
        here = [(moves(entry), same_ledger_repeat.decimal(entry.get("balance")), entry.get("payer_account") or "", entry.get("payee_account") or "")
                for entry in moments[when]]
        # A row without its balance is one movement each; of those that write one alike, one.
        single = [entry[0] for entry in here if entry[1] is None] + [entry[0] for entry in {entry for entry in here if entry[1] is not None}
                                                                     if entry[:2] != (change, left)]
        (basis, clock), _ = when

        def without_clock(basis, clock):
            """The rows that write the day or the minute of a time alone."""
            day, minute = clock.replace(hour=0, minute=0, second=0, microsecond=0), clock.replace(second=0, microsecond=0)
            return [entry for at in {((basis, day), True), ((basis, day), False), ((basis, minute), False)} - {when} for entry in moments.get(at, ())
                    if at[0][1] == day or import_reprints.second(entry, plan["records"][entry["_source_row"] - 1]["details"]) is None]
        unwritten, day = without_clock(basis, clock), clock.replace(hour=0, minute=0, second=0, microsecond=0)
        returned = sum(abs(moved) for moved in (*single, *map(moves, unwritten)) if (moved > 0) != (change > 0))
        place, since, passed = bisect_left(times, when), None, []
        while place:
            place -= 1
            passed += moments[times[place]]
            (basis, since), _ = times[place]
            # A row that writes the day alone stands anywhere in it: beside a time of that day the time before tells as well.
            if (not times[place][1] or since < day) and any(
                    same_ledger_repeat.decimal(entry.get("balance")) is not None for entry in moments[times[place]]):
                # Rows of that day or minute that write no clock may stand after it as well.
                passed += without_clock(basis, since)
                break
        before = {same_ledger_repeat.decimal(entry.get("balance")) for entry in passed} - {None}
        unbooked = since is not None and stands_between(unread(pos), places, [entry["_source_row"] for entry in (*passed, *moments[when])], when, since)
        beside = {entry[1] for entry in here if entry[:2] != (change, left) and entry[1] is not None}
        each = left - sum(entry[0] for entry in here) in before
        once = left - change in before | beside or left - change - sum(single) in before
        if each:
            return None if once else "each", unbooked
        # Paid once, the rows of the second have to close with what they print (ruling of 2026-12-26).
        printed = [(change, left), *(entry[:2] for entry in {entry for entry in here if entry[1] is not None} if entry[:2] != (change, left))]
        sure = not unbooked and returned < abs(change) and not any(
            same_ledger_repeat.decimal(entry.get("balance")) is None and moves(entry) for entry in passed) and (
            all(entry[1] is not None for entry in here) and leads(before or {balance - moved for moved, balance in printed}, None, printed))
        return "once" if once and sure else None, unbooked

    def readings_at(pos):
        """The numbers a row writes under any heading, whatever column the import reads as a number; None if unread."""
        record = collision_records.get(pos)
        original = actual.get((record.member, record.number)) if record is not None else None
        if original is None or len(original) < 11:
            return None
        named = _named_cells((*original[:10], frozenset(), *original[11:]), frozenset())
        return None if named is None else _issued_numbers(named[0])

    def numbers_beside(pos):
        """``(headings, readings)`` of the rows that write the second, amount, side and balance of this one: the headings
        under which they write two different numbers, and what every other row compared writes."""
        row = by_position[pos]
        if not slots_of:
            slots_of[None] = []
            for at in collision_records:
                entry = by_position[at]
                if entry.get("self_account") and entry.get("trade_time") and (found := readings_at(at)):
                    slots_of.setdefault(slot_of(entry), []).append(found)
                    for reading in found.items():
                        written_in.setdefault(reading, set()).add(slot_of(entry)[:-1])
        if (known := split_headings.get(slot_of(row))) is None:
            told = defaultdict(set)
            for found in slots_of.get(slot_of(row), ()):
                for name, reading in found.items():
                    told[name].add(reading)
            known = split_headings[slot_of(row)] = {name for name, found in told.items() if len(found) > 8 or any(
                _reading_relation(left, right) == "distinct" for left, right in combinations(sorted(found, key=repr), 2))}
        return known

    written_in, split_headings = {}, {}

    def slot_of(row):
        return (row["self_account"], row.get("currency") or "", same_ledger_repeat.moment(row), Decimal(str(row["amount"] or 0)), _own_side(row),
                same_ledger_repeat.decimal(row.get("balance")))

    def parties(row, peer):
        """The counterparty's numbers and names two rows of one side write: ``([number, number], [name, name])``."""
        end = "payee" if _own_side(row) == 0 else "payer"
        return tuple([_party(entry.get(f"{end}_{field}")) for entry in (row, peer)] for field in ("account", "name"))

    def two_parties(accounts, names):
        return bool(accounts[0] != accounts[1] if all(accounts) else all(names) and names[0] != names[1])

    def by_balance(pos, peer_pos):
        """Whether the balance after two rows of one own account, second, amount and side proves them one payment
        (rulings of 2026-12-26): both write the second and one balance that is not zero and follows the account, no
        number of theirs differs, they name no two counterparties, the balances around them allow it
        (``by_the_balances``), and both name one counterparty or write another number of their own alike (the bank's log
        or voucher number)."""
        row, peer = by_position[pos], by_position[peer_pos]
        balance = same_ledger_repeat.decimal(row.get("balance"))
        if (not balance or _own_side(row) is None or not row.get("self_account") or "*" in row["self_account"] or slot_of(row) != slot_of(peer)):
            return False
        times = [import_reprints.second(entry, plan["records"][at - 1]["details"]) for entry, at in ((row, pos), (peer, peer_pos))]
        if None in times or times[0] != times[1] or row["self_account"] in still_here():
            return False
        accounts, names = parties(row, peer)
        if two_parties(accounts, names):
            return False
        mine, theirs = readings_at(pos), readings_at(peer_pos)
        if mine is None or theirs is None or _shared_relation(mine, theirs) == "distinct":
            return False
        split = numbers_beside(pos)
        if any(name not in mine or mine[name] != theirs.get(name) for name in split):
            return False    # Rows of this balance write two numbers: a row that writes neither may be either.
        party = accounts if all(accounts) else names
        logged = any(mine[name] == theirs[name] and len(written_in.get((name, mine[name]), ())) < 2
                     for name in own_readings(mine).keys() & own_readings(theirs).keys())
        return bool(all(party) and party[0] == party[1] or logged) and by_the_balances(pos) == "once"

    still_known = None

    def still_here():
        """The own accounts whose balance never follows them."""
        nonlocal still_known
        if still_known is None:
            still_known = import_reprints.still_accounts(by_position, {entry.get("self_account") for entry in by_position.values()} - {None, ""}, case, excluded)
        return still_known

    printed_on = defaultdict(set)

    instruction_columns = {}

    def instruction_evidence(original, member, source=None):
        if not original or not original[2]:
            return None
        region = member, original[0]
        layouts = instructions if source is None else old_instructions.get(source, {})
        if region not in layouts:
            return None
        headings, cells = original[2]
        if (source, region) not in instruction_columns:
            instruction_columns[source, region] = _instruction_columns(headings, layouts[region])
        return _instruction_values(instruction_columns[source, region], cells)

    @lru_cache(maxsize=512)
    def incoming_evidence(pos):
        record = collision_records.get(pos)
        if not instructions or not record:
            return ()
        values = instruction_evidence(actual.get((record.member, record.number)), record.member) or ()
        return _as_told(values) if record.turned else values

    def registered_evidence(entry):
        # v27 combined bank headings. For a new comparison use the verified
        # physical cells under the registered layout, never rewrite its receipt.
        if entry[2] in legacy_instructions or "_instruction_fields" not in entry[1]:
            actual_fields = instruction_evidence(registered_cells(entry), entry[3], entry[2])
            if actual_fields is not None:
                return actual_fields
        return entry[1].get("_instruction_fields", ())

    def contrary(pos, peer):
        return instruction_conflict(incoming_evidence(pos), incoming_evidence(peer))

    def contrary_flow(pos, flow):
        if not instructions:
            return False
        here = incoming_evidence(pos)
        return any(instruction_unknown(here, there) or instruction_conflict(here, there)
                   for entry in history.get(_key(by_position[pos]), ()) if entry[0] == flow
                   for there in (registered_evidence(entry),))

    def ownership(pos):
        """The holders of a row and its prints, and the row's independently bound main account.

        A digit under a repeated or blank heading makes numbers_of unknown. It cannot erase
        a known customer conflict, nor can these companions prove any posting number.
        """
        owner = {"own": {import_reprints.own_of(by_position[pos])} | printed_on.get(pos, set()),
                 "instruction": incoming_evidence(pos)}
        record = collision_records.get(pos)
        if record and record.member in main_members:
            original = actual.get((record.member, record.number))
            if original and original[2] and WRITTEN_MAIN in original[2][0]:
                owner["companion"] = {name: _number_reading(value) for name, value in zip(*original[2])
                                      if name in (WRITTEN_MAIN, WRITTEN_BANK)}
        return owner

    def keep_holders(found):
        """Remember what holder each row of ``found`` (``prints``) writes beside the row it prints."""
        for at, (kept, _) in found.items():
            passed = {at}
            while kept in found and kept not in passed:
                passed.add(kept)
                kept = found[kept][0]
            printed_on[kept].add(import_reprints.own_of(by_position[at]))

    def booked_apart(pos, peer_pos):
        """Why two rows of one file on two cards of one account (or on one card and none) are not one posting on their
        own: ``partial`` (no number or no balance to prove it; a whole listing may), ``books``, ``holder``. Else None.
        One complete own account number is one ledger whatever holder each row writes, but under two holders only one
        transaction number and one balance prove one payment (ruling of 2026-12-26)."""
        if file_of(collision_records[pos].member) != file_of(collision_records[peer_pos].member):
            return None
        if contrary(pos, peer_pos):
            return "holder"
        mine, theirs = ownership(pos), ownership(peer_pos)
        # Separate regions of one sheet meet here before the across-file customer check.
        member = collision_records[pos].member
        if import_reprints.meet_two_holders(mine["own"], theirs["own"]) or (
                member == collision_records[peer_pos].member and import_reprints.two_customers(mine, [theirs])):
            return "holder"
        row, peer = by_position[pos], by_position[peer_pos]
        cards = own_card(pos), own_card(peer_pos)
        if None in cards or cards[0][0] == cards[1][0]:
            return None
        if None not in (row.get("balance"), peer.get("balance")) and own_books(pos, peer_pos, (cards[0][0], cards[1][0])):
            return "books"
        if import_reprints.two_names(row.get("self_name") or "", peer.get("self_name") or ""):
            return None if (stated_trade_no(row) == stated_trade_no(peer)
                            and slot_of(row) == slot_of(peer) and one_number(pos, peer_pos)) else "holder"
        return None if one_number(pos, peer_pos) or by_balance(pos, peer_pos) else "partial"

    def main_cell(pos):
        record = collision_records[pos]
        original = actual.get((record.member, record.number))
        if original and original[2] and WRITTEN_MAIN in original[2][0]:
            own, _ = main_members[record.member][original[0]]
            main = next(i for i, name in own if name == "主账号")
            return f"R{record.number}C{main + 1}"

    def number_basis(pos, number, cited, basis, *, registered=False):
        """Companion slots are internal. Cite the actual main-account column, never the appended slot."""
        if basis == "conflict":
            return "本笔编号相同，但原表的账户、收付或业务信息不一致"
        if basis == "apart":
            return "两行均未载出具方编号，余额也不能证明是重复打印"
        physical = [(name, column) for name, column in cited if name not in (WRITTEN_MAIN, WRITTEN_BANK)]
        if cited and not physical:
            return (f"本行主账号见原表{cell}，" if (cell := main_cell(pos)) else "") + "现有信息不足以认定两行是同一笔"
        cells = "、".join(f"R{number}C{column}「{name}」" for name, column in physical[:8])
        if registered:
            return f"原格{cells or '（无编号）'}所载编号与其可能相同、无从证明"
        return f"未映射的原格{cells}所载编号" + ("可能相同、无从证明" if basis == "possible" else "不同")

    def one_number(pos, peer_pos):
        """Whether two rows of one posting's facts state its number and balance, and the balances around them do not count
        each of them."""
        return told_whole(by_position[pos]) and told_whole(by_position[peer_pos]) and by_the_balances(pos) != "each"

    compared = {key: [row for row in group if row["_source_row"] not in barred] for key, group in incoming.items()}
    parted, unproved_rows, unproved_sheets = {}, {}, {}
    if circled := import_reprints.circled(plan, compared, by_position, numbers_of):
        compared = {key: [row for row in group if row["_source_row"] not in circled] for key, group in compared.items()}
        moved.clear()
        restated = import_reprints.restated(plan, compared, by_position, moved)
    prints = import_reprints.within(case, plan, compared, by_position, actual, collision_records, roles, file_of, booked_apart, excluded)
    prints.update(circled)
    prints.update(twice)
    keep_holders(prints)
    prints.update(import_reprints.told_twice(
        case, plan, restated, by_position, collision_records, numbers_of, prints.keys() | barred, moved, booked_apart, by_balance, unproved_rows, excluded))
    keep_holders(prints)
    for pos, peers in import_reprints.unproved_beside(moment_groups, by_position, numbers_of, still_here() if moment_groups else (),
                                                     prints.keys() | barred, booked_apart).items():
        unproved_rows.setdefault(pos, peers)
    prints.update(import_reprints.between_sheets(
        case, plan, sheets, by_position, numbers_of, prints.keys() | barred, moved, booked_apart, parted, excluded, unproved_sheets, ownership))
    keep_holders(prints)
    for pos, (kept, _) in prints.items():
        if (card := own_card(kept)) is not None and not card[0] and (named := own_card(pos)) is not None and named[0]:
            carded[kept] = named
    compared = {key: [row for row in group if row["_source_row"] not in prints] for key, group in compared.items()}
    relisted = import_reprints.relisted(plan, compared, by_position, actual, collision_records, roles, prints, moved, numbers_of, aside() if compared else None)
    # A row the import could not book may be what the ledger misses: only equal cells tell a repeat then.
    relisted = {pos: kept for pos, kept in relisted.items() if not unread(pos) or not balances_around(pos)[1] or len({import_reprints.original_cells(
        actual[collision_records[at].member, collision_records[at].number]) for at in (pos, kept)}) == 1}
    compared = {key: [row for row in group if row["_source_row"] not in relisted] for key, group in compared.items()}
    by_column = defaultdict(list)

    def columned(pos, flow, peer):
        row = by_position[pos]
        if peer is None:
            found = [(entry[4], entry[5], entry[1].get("trade_no")) for entry in history.get(_key(row), ()) if entry[0] == flow
                     and told_by_a_column(row, *place_and_cells(row), entry)]
        else:
            member, at = place_and_cells(by_position[peer])[0], collision_records.get(peer)
            found = [(members.get(member), at.number, by_position[peer].get("trade_no"))] if at is not None and told_here(pos, peer) else []
        by_column[pos] += found
        return bool(found)

    booked, others = import_reprints.across(
        case, plan, compared, by_position, similar, shared, numbers_of,
        lambda pos: actual.get((collision_records[pos].member, collision_records[pos].number)) if pos in collision_records else None, file_of, session, snapshot, excluded, moved, booked_apart, parted, replays_here, ownership, columned)
    prints.update(others)

    def instruction_prints():
        """Keep physical repeats with their writer. Never choose among competing registered instructions."""
        from app import table_amount_sign as sign

        for key, group in compared.items():
            earlier = history.get(key, ())
            if not group or (len(group) < 2 and not earlier):
                continue
            first, wanted = {}, defaultdict(list)
            for row in group:
                pos = row["_source_row"]
                if pos in prints or pos in booked or pos not in collision_records or row.get("self_account"):
                    continue
                record = collision_records[pos]
                original = actual.get((record.member, record.number))
                if not original or record.event:
                    continue
                region = record.member, original[0]
                layout = instructions.get(region)
                if not layout:
                    continue
                details = plan["records"][pos - 1]["details"]
                # In one physical region the same issued instruction may
                # repeat with a literal, bounded hour. Compare that hour AND
                # every non-note cell. Never promote a stored day to an hour.
                hour = None
                if record.clock is None:
                    hour = time_precision.bounded_hour(row["trade_time"], {
                        "time_evidence": details.get("source_time_evidence"),
                        "time_evidence_limited": details.get("source_time_evidence_limited")})
                    if hour is None:
                        continue
                basis = details.get("direction_basis")
                if (basis not in ("explicit_parties", "explicit_direction") or any(field in details for field in (
                        sign.ROLE_FIELD, sign.SUSPECT_FIELD, sign.QUESTION, sign.POSTING_FIELD, "identity_conflict"))):
                    continue
                proof = _instruction_key(row, original, numbers_of(pos), layout,
                                         flagged=basis == "explicit_direction",
                                         written_clock=_written_clock(details) if hour is not None else None)
                if proof is None:
                    continue
                peer, text = first.setdefault((region, hour, proof), (pos, row.get("summary")))
                if pos not in replays_here and row.get("summary") != text:
                    prints[pos] = peer, (f"与同表第{collision_records[peer].number}行收付双方、时刻、金额、币种和本笔编号相同，"
                                         "备注分别保留，按同一笔计入。")
                elif hour is None and earlier and folding and not original[1] and "source_text_bindings" not in details:
                    wanted[proof].append(pos)
            if not wanted:
                continue
            # Only a complete, one-to-one match of retained originals can
            # bridge the extra remark. A stored number alone cannot do it.
            candidates, seen, refused = defaultdict(dict), {}, set()
            for entry in earlier:
                fid, prior, src, member, _, _, alternate = entry
                other = registered_cells(entry)
                if (fid in vouchered or alternate or not other or other[1] or not (
                        layout := old_instructions.get(src, {}).get((member, other[0])))):
                    refused.add(fid)
                    continue
                registered = registered_numbers(entry)
                proof = _instruction_key(prior, other, registered[1] if registered else None, layout)
                if proof not in wanted or seen.setdefault(fid, proof) != proof:
                    refused.add(fid)
                else:
                    candidates[proof][fid] = prior
            for proof, matches in candidates.items():
                if len(matches) != 1 or len(wanted[proof]) != 1:
                    continue
                (fid, prior), = matches.items()
                pos, = wanted[proof]
                if fid not in refused and pos not in replays_here and by_position[pos].get("summary") != prior.get("summary"):
                    booked[pos] = fid, prior, "与已登记原件的收付双方、时刻、金额、币种和本笔编号一致，备注分别保留，不新增资金。"

    if instructions and any(field == "remark" for layouts in (instructions, *old_instructions.values())
                            for layout in layouts.values() for _, field in layout.values()):
        instruction_prints()
    for pos, kept in list(relisted.items()):
        if pos in moved or kept in prints or kept in booked or not import_reprints.same_facts(by_position[pos], by_position[kept]):
            prints[pos] = kept, import_reprints.relisted_note(collision_records, kept)
            del relisted[pos]
    for pos, (flow, facts, note) in booked.items():
        if import_reprints.adopt(plan, by_position, pos, facts, note):
            plan.setdefault("_card_existing_postings", {})[pos] = flow
        else:
            held.add(pos)
    # Told to be no print of a row that states a posting another file states too, a row of two cards counts on its own,
    # unless a registered flow of its very facts is left for it.
    singled, met = {}, set(plan.get("_card_existing_postings", {}).values())
    registered_facts = _RegisteredFacts(history)
    for pos, peer in parted.items():
        if pos not in prints and pos not in booked and not any(
                entry[0] not in met for entry in registered_facts.of_same_facts(_key(by_position[pos]), by_position[pos])):
            singled[pos] = peer
    without(prints.keys() | booked.keys() | singled.keys())
    for pos in by_column.keys() - prints.keys() - booked.keys():
        for found in by_column[pos]:
            ask_by_a_column(pos, *found)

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

    def two_cards(relation, pos, peer_pos, cards):
        """Two rows equal but for the card each writes (ruling of 2026-12-25): the ledger of one account printed for
        both cards is one posting when the rows state its number and the balance after it, unless the cards keep a
        running balance each. Where that is not proved both count, and the user is asked."""
        numbered = relation is None or relation[0] == "one"
        if not numbered and (relation[0] not in ("balance", "apart") or relation[2]):
            # Their numbers, or other cells of theirs, tell them apart.
            return ("apart", *relation[1:3]) if relation[0] == "balance" else relation
        later = max(pos, peer_pos)
        cells = "、".join(f"R{collision_records[number].number}C{card[1]}" for number, card in
                         sorted(((pos, cards[0]), (peer_pos, cards[1]))))
        whole = numbered and one_number(pos, peer_pos)
        if whole or by_balance(pos, peer_pos):
            if own_books(pos, peer_pos, (cards[0][0], cards[1][0])):
                card_notes[pos] = f"独立卡栏{cells}不同，两张卡各自的余额都连续，合在一起不连续，是两笔，分别计入。"
                return "distinct", ({}, {}), []
            differ = "、".join(f"C{column}「{name}」" for name, column in (relation[1] if relation and relation[0] == "one" else ())[:8])
            shared = "流水号和交易后余额都" if whole else "交易后余额"
            card_notes[later] = (f"独立卡栏{cells}不同，{shared}相同" + (f"（{differ}写法不同）" if differ else "")
                                 + "，是同一账户流水在两张卡上各印一遍，只计一笔。")
            printed_twice.add((pos, peer_pos))
            return None
        ask_of_cards(pos, peer_pos)
        return "distinct", ({}, {}), []

    def partly_written(present):
        """Ask of two rows of one account that differ by their card and by a number or balance only one of them states:
        both count, and nothing tells whether they are one posting."""
        alike = defaultdict(dict)
        for item, member, number, original in sorted(present, key=lambda entry: entry[0]["_source_row"]):
            pos = item["_source_row"]
            card = own_card(pos)
            if card is None or pos in linked or collision_records[pos].verified:
                continue
            stated = importer._posting_key(item)
            here = alike[file_of(member), item.get("self_account") or "", item.get("self_name") or "", stated[1:9], stated[10:]]
            mine = stated[0], stated[9]
            for (theirs, peer_card), (peer_pos, peer_member, other) in (
                    (stating, peer) for stating, peers in here.items() for peer in peers):
                if peer_card == card[0] or theirs == mine or any(
                        left != right and left not in ("", None) and right not in ("", None) for left, right in zip(theirs, mine)):
                    continue
                mapped = frozenset().union(*roles[member, original[0]].values())
                relation = (_unmapped_relation(item, original, other, mapped)
                            if member == peer_member and original[0] == other[0] else
                            _regions_relation(item, original, other, mapped,
                                              frozenset().union(*roles[peer_member, other[0]].values())))
                if relation is None or relation[0] == "one" or relation[0] in ("balance", "apart") and not relation[2]:
                    ask_of_cards(pos, peer_pos)
            here.setdefault((mine, card[0]), []).append((pos, member, original))

    def ask_of_cards(pos, peer_pos):
        first = collision_records[min(pos, peer_pos)]
        card_questions[max(pos, peer_pos)][f"{members[first.member]}:{first.number}:{SAME_FILE}"] = None
        card_asked.update((pos, peer_pos))

    def of_its_own(pos, why, root):
        """Write a row that counts under a key of its own. An archive writes every row so but those of a trial table,
        whose rows of the same facts are one (``evidence_resolution.trial_leaf_occurrence_key``): the first import of
        them writes each, and a later one finds them registered."""
        key = by_position[pos].get("_occurrence_key") or ""
        if not container and not evidence or (evidence and key.startswith(evidence_resolution.TRIAL_LEAF_OCCURRENCE_PREFIX)
                                              and not history.get(_key(by_position[pos]))):
            plan.setdefault("_card_posting_keys", {})[pos] = (
                DISTINCT_REFERENCE, hashlib.sha256(json.dumps([why, root]).encode()).hexdigest(),
                by_position[pos].get("_occurrence_scope") if evidence else None, pos)

    def stand_alone(pos, peer_pos):
        """Count a row on its own beside a row of another card (``booked_apart``), and ask where nothing tells them apart."""
        why = booked_apart(pos, peer_pos) if peer_pos is not None else None
        if why == "books":
            card_notes[pos] = "同一账户的两张卡各自的余额都连续，合在一起不连续，是两笔，分别计入。"
        elif why in ("partial", "holder"):
            ask_of_cards(pos, peer_pos)
        held.discard(pos)
        of_its_own(pos, "v15-card", by_position[pos]["_record_key"])

    def settled(relation, pos, peer_pos):
        """A within-file relation with its balance question answered: None (one posting) or the fallback.

        ``("one", columns)`` (M1) is one posting; the later row's explanation
        names the cells that differ. Rows of one number that the balances around
        them prove two payments, or that the amount also came back under their number (``moved``), are two, and
        the user is asked.
        """
        cards = own_card(pos), own_card(peer_pos)
        two = (None not in cards and cards[0][0] != cards[1][0]
               and (pos not in membership or membership[pos] != membership.get(peer_pos))
               and file_of(collision_records[pos].member) == file_of(collision_records[peer_pos].member))
        if ((relation is None or relation[0] in ("one", "balance")) and pos in moved and peer_pos in moved
                and booked_apart(pos, peer_pos) != "books"):
            if two:
                ask_of_cards(pos, peer_pos)
            return "possible", ({}, {}), []
        if (relation is None or relation[0] == "one") and one.contrary(pos, peer_pos):
            return "conflict", ({}, {}), []
        if two:
            return two_cards(relation, pos, peer_pos, cards)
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

    # Rows held beside another of the same facts, registered or of this upload, for no reason of their own.
    undecided, untold, reread = set(), {}, set()
    for key in collisions:
        group = incoming[key]
        if not group:
            continue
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
        membership, established = _card_sets(comparison, roles, plan, collision_records)
        for anchor in [anchor for anchor in established if by_the_balances(anchor) == "each"]:
            # The balances around them count each of the two: they are read, and asked, as rows of two cards.
            for item, _, _, _ in established.pop(anchor):
                membership.pop(item["_source_row"], None)
        if len(present) > 1:
            partly_written(present)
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
        # Of them a row reads those joined back, those of its number and whether one states its facts.
        earlier, earlier_joined, earlier_numbers, earlier_facts = [], [], defaultdict(list), defaultdict(set)
        joined_before = [entry for entry in history.get(key, ()) if (entry[3], entry[5]) in joined_old.get(entry[2], ())]
        for item, member, number, _original in ordered:
            mine = (member, number) in joined_here
            stated = stated_trade_no(item)
            own_facts = importer._row_key(item, default_currency="CNY")
            waits = any(_text_only_difference(item, entry[1]) for entry in (history.get(key, ()) if mine else joined_before)) or any(
                peer_member != member and _text_only_difference(item, peer)
                for peer, peer_member in (earlier if mine else earlier_joined))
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
            if (not waits and stated and not registered_facts.of_row_key(key, own_facts)
                    and not any(path != member for path in earlier_facts[own_facts])):
                waits = any(peer_member != member and _text_only_difference(item, peer)
                            for peer, peer_member in earlier_numbers[stated]) or any(
                    _text_only_difference(item, entry[1])
                    and not omitted_summary(item, member, _original, entry[1], entry[2], entry[3], entry[5])
                    for entry in registered_facts.of_number(key, stated))
            if waits:
                held.add(item["_source_row"])
                decided.add(item["_source_row"])
            earlier.append((item, member))
            if mine:
                earlier_joined.append((item, member))
            earlier_numbers[stated].append((item, member))
            earlier_facts[own_facts].add(member)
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
        separate, one, reading = {}, _UnionFind(incoming_evidence), {}
        # Rows held because a source read through its originals states their
        # numbers and its originals do not prove them a copy (item 1).
        unproved_here = set()

        def separated(pos, numbers, cited, where, note=None, basis=None, pending=True):
            """Keep a row apart: a payment of its own unless a registered flow of its kind takes it below.

            ``basis``: ``possible`` (the pair is left to the user, the canvas
            dot, unless ``pending`` is false: a row carrying a verified voucher,
            or beside one), ``apart`` (D3: two rows of one file without a
            number or a balance proving them one), ``conflict`` (contradictory
            instruction evidence) or None (numbers differ).
            """
            separate[pos] = numbers
            plan.setdefault("_source_reference_notes", {})[pos] = note or (
                f"{where}另有规范字段相同的原行，"
                + number_basis(pos, number, cited, basis)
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

        met_by, others, place_at = {}, {}, {id(entry[0]): place for place, entry in enumerate(present)}

        def peers_of(item, original):
            """The rows a row may meet in the loop below, in their order.

            Unless sources compare their originals, a row that is neither
            unreadable in an archive nor read in alternate columns is met by
            none of the kind but those of its facts in its own file; nor does
            it meet others of other facts than such as are.
            """
            loud, own, place = compare_originals or _alternate(original, None) or archived and original is None, facts(item), place_at[id(item)]
            if loud not in others:
                others[loud] = _OtherFacts(range(len(present)) if loud else loud_rows, present, facts, table_of, bank_workbook)
            beside = others[loud].beside(present[place])
            if (loud, own) not in met_by:
                alike = alike_rows[own] if loud or within else [index for index in loud_rows if facts(present[index][0]) == own]
                met_by[loud, own] = (_Alike(alike, present, look, told_only_apart, own_numbers_of, table_of)
                                     if within and len(alike) > 2 else alike)
            alike = met_by[loud, own]
            return [present[index] for index in (
                alike.meeting(place, beside) if isinstance(alike, _Alike) else sorted({*alike, *beside}) if beside else alike)]

        def table_of(entry):
            """The table a row stands in, None where it cannot be read."""
            return (entry[1], entry[3][0]) if entry[3] and entry[3][2] is not None else None

        def own_numbers_of(entry):
            """The issued numbers in the unmapped cells of a row that may be told apart by them alone."""
            item, member, _, original = entry
            pos = item["_source_row"]
            named = None if pos in membership or collision_records[pos].verified or not original else _named_cells(
                original, region_mapped(member, original))
            return named and _issued_numbers(named[0])

        def told_only_apart(entry, other):
            """Whether the row only counts as a payment of its own beside one that looks like ``other``: the loop below
            then notes it and goes on."""
            (item, member, _, original), (peer, _, _, peer_original) = entry, other
            pos, peer_pos = item["_source_row"], peer["_source_row"]
            if table_of(entry) is None or table_of(entry) != table_of(other):
                return False
            relation = unmapped(item, original, peer, peer_original, region_mapped(member, original))
            if relation is None or relation[0] != "apart":
                # Cells that Python calls equal, as 1001 and 1001.0, are passed over without a note.
                return relation is not None and relation[0] in ("distinct", "possible") and pos not in membership and not (
                    collision_records[pos].verified) and _raw_cells(original) != _raw_cells(peer_original)
            cards = own_card(pos), own_card(peer_pos)
            return None in cards or cards[0][0] == cards[1][0]

        located = {item["_source_row"]: (item, member, original) for item, member, _, original in present}
        looks, look_of, compared_looks, standings = {}, {}, {}, {}

        def look(row):
            """One number for the rows of this group with the same facts whose originals and cards are the same, too."""
            pos = row["_source_row"]
            if pos not in look_of:
                _, member, original = located[pos]
                # As their texts: 1001 and 1001.0, or 1 and TRUE, are equal numbers in Python and two numbers in a workbook.
                cells = original and original[2] and (original[2][0], tuple(map(_cell_literal, original[2][1])))
                look_of[pos] = looks.setdefault((
                    facts(row), member, original and (original[0], cells, original[2] and _raw_cells(original), original[10]), membership.get(pos), pos in moved,
                    own_card(pos), collision_records[pos].verified), len(looks))
            return look_of[pos]

        def unmapped(item, original, peer, other, mapped):
            """``_unmapped_relation`` of two rows of one region, read once for rows that look alike."""
            pair = look(item), look(peer), mapped
            if pair not in compared_looks:
                compared_looks[pair] = _unmapped_relation(item, original, other, mapped)
            return compared_looks[pair]

        def region_mapped(member, original):
            return frozenset().union(*roles.get((member, original[0]), {}).values())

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
            unknown = None
            by_flow, alike_flows = registered_facts.flows(key)
            found_flows = []
            for fid in alike_flows.get(facts(item), ()):
                entries = by_flow[fid]
                if (fid in vouchered or any(by_original(entry) for entry in entries)
                        or any(entry[4] == members.get(member) and entry[5] != number for entry in entries)
                        or any(_declared(scope) and _declared(scopes.get((entry[2], entry[3], entry[5])))
                               and scopes[entry[2], entry[3], entry[5]] != scope for entry in entries)):
                    continue
                here = one.fields(item["_source_row"])
                if instructions:
                    prior_fields = [registered_evidence(entry) for entry in entries]
                    if any(instruction_conflict(here, there or ()) for there in prior_fields):
                        continue
                    if any(instruction_unknown(here, there) for there in prior_fields):
                        unknown = UNREADABLE_REASON
                        continue
                found = [registered_numbers(entry) for entry in entries]
                # Unknown registered cells decide nothing, unless the stored
                # transaction number is the record's own (M5).
                own_serial = trade_role(item.get("trade_no"), numbers, None) == OWN
                # Cells no heading names state the same text on both, unless
                # the record's own number decides (H-b, M-b).
                own_numbered = states_own_number(item.get("trade_no"), numbers, _trade_heading(item, original, mapped_here))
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
            if not found_flows and unknown:
                return ("unknown", unknown)
            return own_clock_first(in_stable_order(found_flows), key, numbers)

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
                # A row bound to its flow is still a row of its file: another
                # row's repeat of it is judged against it.
                if pos in held or pos in copies or not original or original[2] is None or occurrence_row(pos):
                    continue
                # Rows of one member in two table regions, and of two sheets of
                # one workbook member, are rows of one file too (H2).
                regions[file_of(member), facts(item)].append((pos, item, member, number, original))
            for rows_here in regions.values():
                rows_here.sort(key=lambda row: row[0])
                relations = {}
                for index, (pos, item, member, number, original) in enumerate(rows_here):
                    for peer_pos, peer, peer_member, _, other in rows_here:
                        if peer_pos != pos:
                            decided_here.add((pos, peer_pos))
                            relations[pos, peer_pos] = settled(
                                unmapped(item, original, peer, other, region_mapped(member, original))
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
                    if told is not None and pos not in card_asked and pos not in card_notes:
                        note = ("同表另有规范字段相同的原行，" + number_basis(pos, number, told[2], told[0])
                                + "，按各自原行分别登记" + ("并待核" if told[0] == "possible" else "")
                                + f"（{SOURCE_REFERENCE_POLICY}）。")
                        details = plan["records"][pos - 1]["details"]
                        if note not in details.get("reason", ""):
                            details["reason"] = (details.get("reason", "") + " " + note).strip()
                for pos, item, member, number, original in rows_here:
                    if pos in held:
                        continue
                    twin = next((peer_pos for peer_pos, *_ in rows_here
                                 if peer_pos < pos and peer_pos not in held and relations[pos, peer_pos] is None
                                 and not one.contrary(pos, peer_pos)), None)
                    if twin is not None:
                        one.union(pos, twin)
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
            # A registered payment is taken once per file, whatever number or clock its rows write beside: {file: {flow:
            # the group that takes it}}, first those a record is registered on already.
            taken = defaultdict(dict)
            slot_fields = defaultdict(set)
            for kind, records in alike.items():
                for pos, item, member, number, *_ in records:
                    if (at := replays.get(pos) or (written_again(item, member, number) or (0, None))[1]) is not None:
                        taken[file_of(member)].setdefault(at, kind)
            for kind, records in alike.items():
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
                            if found is not None:
                                slot_fields["flow", found].update(one.fields(record[0]))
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
                        mine_taken = taken[file_of(leader[2])]
                        numbered = states_own_number(leader[1].get("trade_no"), leader[5], _trade_heading(
                            leader[1], leader[4], region_mapped(leader[2], leader[4])))

                        fields = {field for record in posting for field in one.fields(record[0])}

                        def apart(slot):
                            """Compare the whole slot, including earlier members that supplied missing roles."""
                            if instruction_conflict(fields, slot_fields[slot]):
                                return True
                            if numbered:
                                return False
                            if slot[0] == "flow":
                                told = [(entry[4], entry[5], entry[1].get("trade_no")) for entry in registered_facts.flows(key)[0][slot[1]]
                                        if told_by_a_column(leader[1], leader[2], leader[4], entry)]
                            else:
                                peer, peer_member, peer_number = place_of[slot[1]]
                                told = [(members.get(peer_member), peer_number, peer.get("trade_no"))] if told_here(leader[0], slot[1]) else []
                            for found in told:
                                ask_by_a_column(leader[0], *found)
                            return bool(told)

                        slot = next((slot for slot in [("flow", fid) for fid in targets if mine_taken.get(fid, kind) == kind] + new_slots
                                     if slot not in used and not apart(slot)), None)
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
                        slot_fields[slot].update(fields)
                        used.add(slot)
                        if slot[0] == "flow":
                            mine_taken[slot[1]] = kind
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

        competitors = None if compare_originals else _Competitors(
            key, history.get(key, ()), registered_facts.facts, untelling, read_only[key],
            lambda entry: old.get(entry[2], {}).get((entry[3], entry[5])),
            lambda src: previous[src][2] in table.CSV_DIRECT_ORIGINAL_PROFILES | table.BANK_FEEDBACK39_WORKBOOK_PROFILES,
            earlier_readings.__contains__, summary_read, lambda src: previous[src][2] in _BY_ORIGINALS)
        for item, member, number, original in present:
            pos=item["_source_row"]
            if pos in held or pos in copies:
                continue
            anchor=membership.get(pos)
            identity = importer._posting_key(item)
            scope = item.get("_occurrence_scope")
            verified = collision_records[pos].verified
            mapped = frozenset().union(*roles.get((member, original[0]), {}).values()) if original else frozenset()
            for peer, peer_member, _, other in () if pos in bound or container and pos in replays else peers_of(item, original):
                unreadable_member = archived and (original is None or other is None)
                # Fact-equal rows of one standalone table: the cells no field
                # reads say whether they are one posting or two (ruling D3).
                relation, by_cells = None, None
                if (within and peer is not item and file_of(member) == file_of(peer_member)
                        and facts(item) == facts(peer)):
                    if not original or not other:
                        # A row that cannot be read is unknown: inside one file
                        # never one posting with another (H3).
                        relation = ("apart", ({}, {}), [])
                    else:
                        # Two regions, or two sheets of one workbook, are one
                        # file read by their numbers (H2).
                        by_cells = (unmapped(item, original, peer, other, mapped)
                                    if member == peer_member and original[0] == other[0] else
                                    _regions_relation(item, original, other, mapped, region_mapped(peer_member, other)))
                        relation = settled(by_cells, pos, peer["_source_row"])
                    if relation is None:
                        one.union(pos, peer["_source_row"])
                        if (pos, peer["_source_row"]) in printed_twice:
                            continue
                        # One number of their own makes them one, however many columns hold their notes.
                        if not compare_originals and original and other and states_own_number(
                                item.get("trade_no"), numbers_of(pos) or {}, _trade_heading(item, original, mapped)):
                            continue
                if relation is not None and relation[0] in ("apart", "conflict"):
                    # Two physical rows without proof of a repeat, or with conflicting evidence.
                    separated(pos, relation[1], relation[2], "同表", basis=relation[0])
                    continue
                if (peer is item or anchor is not None and membership.get(peer["_source_row"])==anchor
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
                undecided.add(pos)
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
                if own not in standings:
                    standings[own] = _Standing(registered_facts.of_facts(key, own), by_original, registered_numbers,
                                               repeat_flows, registered_evidence)
                standing = standings[own]
                flows = standing.flows
                own_bytes = (members.get(member), number)
                # The stored transaction number, when it is this row's own (F47).
                own_serial = trade_role(item.get("trade_no"), own_numbers, _trade_heading(item, original, mapped)) == OWN
                own_numbered = states_own_number(item.get("trade_no"), own_numbers, _trade_heading(item, original, mapped))

                evidence_here = one.fields(pos)

                def state(entries):
                    """How this row reads against one registered flow; None when only rows of
                    these bytes, decided again by this upload, hold that flow."""
                    found = set()
                    for prints in print_sets(entries):
                        relations = {relation for entry in prints if entry[4] != own_bytes[0]
                                     and (relation := relation_to(entry)) is not None}
                        if "conflict" in relations:
                            return "conflict"
                        # One print of a same-ledger repeat that reads as this row is that posting (I7).
                        found |= {"same"} if len(prints) > 1 and "same" in relations else relations
                    if not found:
                        return None
                    if "distinct" in found:
                        return "distinct"
                    if "unreadable" in found:
                        return "unreadable"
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
                    # (hotfix #162; coordinator ruling on 5781676). Unless
                    # the stored fields decide (M5): the facts both rows
                    # share include the transaction number, and as this
                    # row's own number it names one posting, which no
                    # original is needed to read.
                    relation = (("same" if own_serial else "unknown") if numbers is None
                                else vector_relation(own_numbers, numbers[1]))
                    if relation == "same":
                        there = registered_evidence(entry)
                        if instruction_conflict(evidence_here, there or ()):
                            return "conflict"
                        if instruction_unknown(evidence_here, there):
                            return "unreadable"
                    # A number of the row's own decides before unnamed cells
                    # (M-b); otherwise their text, known or not, must agree.
                    if (relation == "same" and not own_numbered and numbers is not None
                            and _unnamed_texts(own_unnamed) != numbers[3]):
                        relation = "possible"
                    if (relation == "same" and not own_numbered and numbers is not None
                            and told_by_a_column(item, member, original, entry)):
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
                asked = (frozenset(own_numbers.items()), _unnamed_texts(own_unnamed), own_serial, own_numbered, own_bytes[0], evidence_here,
                         None if own_numbered else frozenset(_unread_columns(own_cells).items()))
                if asked not in standing.read:
                    places = standing.meeting(own_numbers)
                    spelled = defaultdict(list)
                    for fid in standing.in_order(places):
                        for entry in flows[fid]:
                            if (numbers := registered_numbers(entry)) is None or vector_relation(own_numbers, numbers[1]) == "same":
                                spelled[entry[1].get("trade_time_original") or ""].append(entry)
                    standing.read[asked] = places, {
                        place: found for place in places
                        if (found := state(flows[standing.classes[place][0]])) is not None}, spelled
                places, read_as, spelled = standing.read[asked]
                written = [entries for time, entries in spelled.items() if time != (item.get("trade_time_original") or "")]
                for entry in written[0] if len(written) == 1 else sorted(
                        (entry for entries in written for entry in entries), key=lambda entry: standing.order[entry[0]]):
                    if (entry[4], entry[5]) == own_bytes or entry[0] == replay:
                        continue
                    if (cells := _respelled_differences(
                            original, old.get(entry[2], {}).get((entry[3], entry[5])), mapped)) != []:
                        plan.setdefault("_card_conflict_notes", {})[pos] = _respelled_note(cells)
                        plan.setdefault(_REFERENCE_HOLDS, {})[pos] = True
                        held.add(pos)
                        break
                if pos in held:
                    continue
                own_place = standing.class_of.get(replay)
                # Every state but that of the row's own replay, which stands in its class beside others or alone.
                states = {place: found for place, found in read_as.items() if place != own_place or len(standing.classes[place]) > 1}
                numbers = (own_numbers, _row_ordinals(own_cells))
                joinable = standing.joinable((place for place, found in states.items() if found == "same"), replay, in_stable_order)
                if replay is None and not joinable and "unreadable" in states.values():
                    held.add(pos)
                    hold_reasons[pos] = UNREADABLE_REASON
                    continue
                if replay is None and not joinable and "unknown" in states.values():
                    # Beside a registered row of its facts whose numbers are
                    # unknown: held under its own reason, never new (#162).
                    held.add(pos)
                    hold_reasons[pos] = unknown_reason(
                        [entry for place, found in states.items() if found == "unknown" for fid in standing.classes[place]
                         for entry in flows[fid] if entry[4] != own_bytes[0] and registered_numbers(entry) is None])
                    continue
                # Its replayed flow, else a flow it reads as row for row, is
                # chosen below for the whole file (the multiset alignment).
                reading[pos] = (replay, joinable, len(flows))
                states_clock[pos] = own_numbers
                for entry in () if own_numbered or "possible" not in states.values() else (
                        entry for place, found in states.items() if found == "possible" for fid in standing.classes[place] for entry in flows[fid]):
                    if entry[4] != own_bytes[0] and told_by_a_column(item, member, original, entry):
                        ask_by_a_column(pos, entry[4], entry[5], entry[1].get("trade_no"))
                if replay is None and not joinable and (states or standing.beyond(places, own_bytes[0], replay)):
                    basis = "possible" if "possible" in states.values() else None
                    # Pending (the dot) only beside a registered row a pending
                    # pair may join, and never for a verified voucher (M4): the
                    # note says what the analysis shows (review item 4).
                    pending = not verified and basis is not None and any(
                        (entry[2], entry[3], entry[5]) in pending_rows
                        for place, found in states.items() if found == "possible"
                        for fid in standing.classes[place] for entry in flows[fid] if entry[4] != own_bytes[0])
                    cited = [(name, own_cells[name][0] + 1) for name in sorted(own_numbers)] or [
                        (name, own_cells[name][0] + 1) for name in sorted(own_cells) if name in _ROW_ORDINAL]
                    if basis is None and "conflict" in states.values():
                        basis = "conflict"
                    separated(pos, numbers, cited, "本案已登记来源", basis=basis, pending=pending, note=None if basis != "possible" else (
                        "本案已登记来源另有规范字段相同的原行，" + number_basis(pos, number, cited, basis, registered=True)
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
                theirs = {entry[0] for entry in registered_facts.of_facts(key, own)}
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
                ours = registered_facts.of_facts(key, own)
                copied = {entry[0] for entry in ours
                          if entry[3] == member and (other := old.get(entry[2], {}).get((entry[3], entry[5])))
                          and other[0] == original[0] and other[2] is not None and other[2] == original[2]}
                reading[pos] = (replays.get(pos), in_stable_order(copied - {replays.get(pos)}),
                                len({entry[0] for entry in ours}))
            if pos in archive_join:
                plan.setdefault("_card_existing_postings", {})[pos] = archive_join[pos]
            if pos in archive_alias:
                leader = archive_alias[pos]
                plan.setdefault("_card_posting_keys", {})[pos] = (
                    leader["_record_key"], leader.get("_occurrence_key"), leader.get("_occurrence_scope"), leader["_source_row"])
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
            # Read by originals on either side, this very physical row decides
            # before another one stating the same money (a line printed again).
            candidates = history.get(key, ()) if compare_originals else competitors.of(
                item, own, original, archived and original is None, None if archived else member, (members.get(member), number),
                # Which flows of its facts it may be was decided above (the first ``continue`` on its facts below).
                () if pos in separate else reading[pos][1] if folding and pos in reading else None)
            if special_here or compare_originals or competitors.special:
                candidates = sorted(candidates, key=lambda entry: not (
                    (entry[4], entry[5]) == (members.get(member), number)
                    and (special_here or previous[entry[2]][2] in _BY_ORIGINALS)))
            for fid, prior, src, old_member, sha, old_number, alternate in candidates:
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
                if instructions and instruction_conflict(one.fields(pos), registered_evidence(
                        (fid, prior, src, old_member, sha, old_number, alternate)) or ()):
                    continue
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
                        and own == registered_facts.facts(prior)):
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
                stored_apart = own != registered_facts.facts(prior)
                unavailable = not stored_apart and (
                    (archived and original is None) or (other is None and original and original[4]))
                prior_needs_original = previous[src][2] in table.CSV_DIRECT_ORIGINAL_PROFILES | table.BANK_FEEDBACK39_WORKBOOK_PROFILES
                # A longer export can repeat a row that v4 left without a
                # summary. Treat the newly read text as an alternate reading,
                # never proof of another payment. Exact member replays were
                # checked by _bind_reading_history before this comparison.
                extra_description = (src in former_descriptions and original and (member, original[0]) in descriptions
                                     and structure.left_unread(former_descriptions[src], descriptions[member, original[0]])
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
                        and not _alternate(original, other)
                        and not untelling.tell_nothing(key, read_only[key], item, original, as_written(prior), other,
                                                       (src, old_member, old_number))):
                    continue
                seen = as_written(prior)
                told = not untelling.tell_nothing(key, read_only[key], item, original, seen, other, (src, old_member, old_number))
                if not told and untelling.no_balance(item, seen, (src, old_member)):
                    # Nothing proves the two one posting: the row counts, and the user is asked (ruling of 2026-12-24).
                    told = True
                    number_questions[pos][
                        f"{sha}:{old_number}:{hashlib.sha256((prior.get('trade_no') or '').encode()).hexdigest()[:12]}"] = None
                if told and _distinct(item,original,seen,other) or (
                        (sha, old_number) != (members.get(member), number)
                        and _states_another(item, seen, numbers=told)):
                    continue
                if identity == registered_facts.facts(prior)[0] and (
                        (member, members.get(member), number) == (old_member,sha,old_number)
                        or not archived and original and other and member == old_member and original[0] == other[0]
                           and original[2] is not None and original[2] == other[2]):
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
                if not told:
                    untold[item["_source_row"]] = fid, prior, untelling.other_kind(
                        item, original, seen, other, (src, old_member, old_number)), f"{sha}:{old_number}:{hashlib.sha256((prior.get('trade_no') or '').encode()).hexdigest()[:12]}"
                elif (sha, old_number) == (members.get(member), number):
                    # The same physical row of the same bytes read otherwise is no payment beside itself.
                    reread.add(item["_source_row"])
                elif not special_pair:
                    undecided.add(item["_source_row"])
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
            # The writer's _ledger_key can reuse a named book for a row
            # without one. These are different classes above, yet have the
            # same posting key. Preserve the explicit assignment whenever
            # that narrower key would discard contrary physical evidence.
            explicit = set()
            if instructions:
                stated = defaultdict(set)
                for identity, instruction_cells in chain(
                        ((facts(located[pos][0])[0], one.fields(pos)) for pos in postings),
                        ((registered_facts.facts(entry[1])[0], registered_evidence(entry)) for entry in history.get(key, ()))):
                    if identity in explicit or instruction_cells == ():
                        continue
                    if instruction_unknown(instruction_cells, stated[identity]) or instruction_conflict(instruction_cells, stated[identity]):
                        explicit.add(identity)
                    else:
                        stated[identity].update(instruction_cells)
            for leaders in by_facts.values():
                # Slots: ("flow", registered flow) or ("new", the leader of a
                # posting whose new payment a posting of another member shares).
                new_slots, assigned, notes, refolded = [], {}, {}, set()
                # One physical file at a time (H2): every sheet of a workbook
                # is one file, so its postings never share a flow.
                for physical in sorted({file_of(located[leader][1]) for leader in leaders}):
                    mine = [leader for leader in leaders if file_of(located[leader][1]) == physical]
                    used, looked_at, new_from = set(), Counter(), 0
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
                        # What the file has taken stays taken: the search goes on where the last one of these flows ended.
                        flows_here = joinable.flows if isinstance(joinable, _Joinable) else joinable
                        exact = next((fid for fid in own_clock_first(flows_here, key, states_clock.get(leader))
                                      if ("flow", fid) not in used), None)
                        while (at := looked_at[id(flows_here)]) < len(flows_here) and ("flow", flows_here[at]) in used:
                            looked_at[id(flows_here)] += 1
                        while new_from < len(new_slots) and new_slots[new_from] in used:
                            new_from += 1
                        slot = (("flow", exact) if exact is not None else
                                new_slots[new_from] if new_from < len(new_slots) else None)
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
                if (len(leaders) == 1 and facts(located[lone][0])[0] not in explicit
                        and not any(pos in separate for pos in postings[lone])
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
            note = None if pos in card_notes or pos in card_asked else plan.get("_source_reference_notes", {}).get(pos)
            if note and note not in details.get("reason", ""):
                details["reason"] = (details.get("reason", "") + " " + note).strip()
        for pos,(item,original,key,number,by_numbers,cells_unread,registered_member) in contested.items():
            fid,reason=support_decision(item,original,history.get(key,()),old,incoming[key],read_only[key],
                                        by_numbers=by_numbers)
            if fid is not None:
                # Unique or repeated, an identifier is released only when its
                # rows correspond one to one across both originals.
                _, region, column, literal = original[8], *original[9]
                groups.setdefault((id(region), column, literal), (region, column, literal, []))[3].append(
                    (pos, fid, number, history.get(key,())))
            elif reason == "short_reference":
                plan.setdefault("_card_conflict_notes",{})[pos]=SHORT_REFERENCE_NOTE
            if fid is None and cells_unread and pos not in hold_reasons and not _member_has_cells(case, *registered_member):
                # The registered member was read whole but kept no number
                # cell at all (a family table whose number columns are all
                # mapped, F74): nothing tells, the numbers are unknown
                # (coordinator ruling 2026-12-09 on the T3 merge, item 2).
                hold_reasons[pos] = NUMBER_UNKNOWN_REASON
            if fid is None and cells_unread and pos not in hold_reasons:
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
    for region, column, literal, rows_of_group in groups.values():
        if _group_bijection(region, column, literal, rows_of_group, old):
            for pos, fid, _, _ in rows_of_group:
                _support(plan, held, pos, fid)
    # Item 1 (coordinator ruling 2026-12-04): a row the originals did not prove
    # a copy of under the same numbers is not held in silence. It is a payment
    # of its own, pending beside that row (the same-side dot, ``unproved``).
    for pos, root in sorted(unproved.items()):
        if pos not in held:
            continue
        held.discard(pos)
        of_its_own(pos, "d3-unproved", root)
        note = (f"本案已登记来源（或本行来源）按原件判重，规范字段相同的原行所载编号相同，原件比对未能证明本行是那一行的副本："
                f"本行按原行另行登记，与那一行同侧待核（{SOURCE_REFERENCE_POLICY}）。")
        details = plan["records"][pos - 1]["details"]
        if note not in details.get("reason", ""):
            details["reason"] = (details.get("reason", "") + " " + note).strip()
    # What the originals leave open the number and the balance of the posting tell: the row is that posting again.
    for pos, peer in singled.items():
        stand_alone(pos, peer)
    waiting = {pos for pos in held if history.get(_key(by_position[pos]))}
    for pos, (fid, reason) in import_reprints.registered(
            case, waiting, by_position, incoming, history, numbers_of, registered_numbers, plan, in_stable_order, excluded).items():
        if contrary_flow(pos, fid):
            continue
        peer = next((peer for peer, flow in plan.get("_card_existing_postings", {}).items()
                     if flow == fid and peer in collision_records and booked_apart(pos, peer)), None)
        if peer is not None:
            hold_reasons.pop(pos, None)
            plan.get("_card_conflict_notes", {}).pop(pos, None)
            plan.get(_REFERENCE_HOLDS, {}).pop(pos, None)
            stand_alone(pos, peer)
            continue
        # The flow keeps the facts it was booked under.
        facts = next(entry[1] for entry in history[_key(by_position[pos])] if entry[0] == fid)
        if (facts.get(_OWN_NUMBER) or not import_reprints.same_facts(by_position[pos], facts)) and not import_reprints.adopt(plan, by_position, pos, facts, reason):
            continue
        hold_reasons.pop(pos, None)
        plan.get("_card_conflict_notes", {}).pop(pos, None)
        plan.get(_REFERENCE_HOLDS, {}).pop(pos, None)
        held.discard(pos)
        plan.setdefault("_card_existing_postings", {})[pos] = fid
        details = plan["records"][pos - 1]["details"]
        details["reason"] = (details.get("reason", "") + " " + reason).strip()
    # A row that only a number of another kind tells from a registered one, their balances alike, is that posting: booked
    # as its other print it stays when either file is withdrawn. Where both write a transaction number, the amount came
    # back at that time, the balance never moves, or the file states that flow under another number already, nothing
    # proves it: it counts and is asked.
    booked_here = {(file_of(plan["records"][pos - 1]["member_path"]), fid): pos
                   for pos, fid in plan.get("_card_existing_postings", {}).items()}
    # A number too short to prove anything by itself leaves the balance to tell.
    settled_here = [pos for pos in sorted(held & untold.keys()) if pos not in hold_reasons
                    and plan.get("_card_conflict_notes", {}).get(pos, SHORT_REFERENCE_NOTE) == SHORT_REFERENCE_NOTE and pos not in plan.get(_REFERENCE_HOLDS, {})]
    open_here = import_reprints.balance_tells_nothing(case, by_position, settled_here, excluded) if settled_here else set()
    for pos in settled_here:
        fid, prior, other_kind, named = untold[pos]
        spot = file_of(plan["records"][pos - 1]["member_path"]), fid
        first = booked_here.get(spot)
        if not other_kind or pos in open_here or first is not None and written_here[first] != written_here[pos]:
            held.discard(pos)
            plan.get("_card_conflict_notes", {}).pop(pos, None)
            number_questions[pos][named] = None
        elif import_reprints.adopt(plan, by_position, pos, prior, SHARED_NUMBER_NOTE):
            booked_here.setdefault(spot, pos)
            held.discard(pos)
            plan.get("_card_conflict_notes", {}).pop(pos, None)
            plan.setdefault("_card_existing_postings", {})[pos] = fid
    # What nothing tells to be a registered posting, nor to be another, counts and is asked beside it. A row of the
    # same original read another way is that row and stays out, and so do one whose registered row cannot be read and
    # one that only a number standing for nothing tells apart (_UntellingNumbers): the posting is counted beside it.
    answered, still_open = set(), []
    # Alternative text readings can send a member here after archive alignment.
    # Check the whole posting again, including previous members that matched a blank.
    open_prints = _UnionFind(incoming_evidence)
    open_flows = defaultdict(set)
    if instructions and held & undecided:
        for at, (leader, _) in prints.items():
            open_prints.union(at, leader)
        for at, key in plan.get("_card_posting_keys", {}).items():
            if at not in held and key[3] in by_position:
                open_prints.union(at, key[3])
        for at, flow in plan.get("_card_existing_postings", {}).items():
            if at not in held:
                open_flows[flow].update(open_prints.fields(at))
    for pos in sorted(held & undecided):
        if (pos in hold_reasons
                or pos in plan.get("_card_conflict_notes", {}) or pos in plan.get(_REFERENCE_HOLDS, {})):
            continue
        held.discard(pos)
        # Alike in every field, and no number of either says otherwise: each such row of a file is one such flow.
        row, own, linked = by_position[pos], numbers_of(pos), plan.setdefault("_card_existing_postings", {})
        path = file_of(collision_records[pos].member)
        taken = {linked.get(other["_source_row"]) for other in incoming.get(_key(row), ())
                 if file_of(collision_records[other["_source_row"]].member) == path}
        facts = importer._row_key(row, default_currency="CNY"), row.get("self_account") or ""
        same = {entry[0] for entry in history.get(_key(row), ()) if entry[0] not in taken
                and (importer._row_key(entry[1], default_currency="CNY"), entry[1].get("self_account") or "") == facts
                and "distinct" != (_shared_relation(own, stated_there) if own is not None and (
                    stated_there := (registered_numbers(entry) or (None, None))[1]) is not None else None)}
        same = {flow for flow in same if not contrary_flow(pos, flow)
                and not instruction_conflict(open_prints.fields(pos), open_flows[flow])}
        if same:
            linked[pos] = next(iter(in_stable_order(same)))
            open_flows[linked[pos]].update(open_prints.fields(pos))
            details = plan["records"][pos - 1]["details"]
            details["reason"] = (details.get("reason", "") + " " + (
                "本案已登记来源有一笔各栏全部相同的流水，是同一笔的另一份导出，不新增资金。")).strip()
            continue
        # So is a row of another file of this upload: each stands for one row of a file.
        peer = next((other["_source_row"] for other in incoming.get(_key(row), ())
                     if (at := other["_source_row"]) not in held and at not in prints
                     and file_of(collision_records[at].member) != path and (path, at) not in answered
                     and not open_prints.contrary(pos, at) and import_reprints.same_facts(other, row)
                     and (own is None or (theirs := numbers_of(at)) is None or _shared_relation(own, theirs) == "same")), None)
        if peer is not None:
            open_prints.union(pos, peer)
            answered.add((path, peer))
            prints[pos] = peer, "同一次导入的另一份文件有一行各栏全部相同，是同一笔的另一份导出，不新增资金。"
            continue
        of_its_own(pos, "v14-open", by_position[pos]["_record_key"])
        still_open.append(pos)
    # Rows of one own ledger at one moment the balance proves repeats of one
    # posting follow their kept row (I7), before copies follow theirs.
    _same_ledger_repeats(plan, incoming, by_position, held, all_copies, actual, collision_records,
                         evidence=evidence, container=container, historical=historical, implicit=implicit,
                         alternatives=alternatives, file_of=file_of, order=in_stable_order)
    _count_one_of_each(incoming, history, held, all_copies, plan, untold, reread)
    # A row its original lists again, wherever it lists it, is the row it repeats (v14).
    import_reprints.settle(plan, {pos: kept for pos, kept in relisted.items() if pos not in all_copies},
                           by_position, collision_records, held, hold_reasons)
    for pos in sorted(terminal_repeats - held - relisted.keys()):
        # Nothing after the row tells whether it moved the balance: it counts, and the pair is asked.
        details = plan["records"][pos - 1]["details"]
        details["reason"] = (details.get("reason", "") + " " + (
            "本行与前行逐格相同，账簿在此中断，缺少后续余额来核实是否为重复打印，按各自原行计入并待核。")).strip()
    # The rows of a repeated member go where the first copy's rows went.
    former_folds = set(plan.get("_former_fold_rows", ()))
    for pos, leader in sorted(all_copies.items()):
        if leader in held:
            held.add(pos)
            continue
        copied_rows.add(pos)
        if leader in former_folds:
            plan["_former_fold_rows"].append(pos)
            former_folds.add(pos)
        if (existing := plan.get("_card_existing_postings", {}).get(leader)) is not None:
            plan["_card_existing_postings"][pos] = existing
        first = by_position[leader]
        plan.setdefault("_card_posting_keys", {})[pos] = plan.get("_card_posting_keys", {}).get(leader) or (
            first.get("_source_posting_record_key", first["_record_key"]), first.get("_occurrence_key"),
            first.get("_occurrence_scope"), leader)
    # So does a row that prints a posting another row states, once that row is settled.
    for pos in sorted(prints):
        leader, note = pos, None
        while leader in prints:
            leader, reason = prints[leader]
            note = note or reason
        if leader in held or not import_reprints.adopt(plan, by_position, pos, by_position[leader], note):
            held.add(pos)
            continue
        if leader in former_folds:
            plan["_former_fold_rows"].append(pos)
            former_folds.add(pos)
        if (existing := plan.get("_card_existing_postings", {}).get(leader)) is not None:
            plan["_card_existing_postings"][pos] = existing
        first = by_position[leader]
        plan.setdefault("_card_posting_keys", {})[pos] = plan.get("_card_posting_keys", {}).get(leader) or (
            first.get("_source_posting_record_key", first.get("_record_key")), first.get("_occurrence_key"),
            first.get("_occurrence_scope"), leader)
    for pos in sorted(summary_questions - held - copied_rows):
        if pos in implicit or pos in linked or pos in plan.get("_card_existing_postings", {}):
            continue
        note = "两份原行的摘要采用范围不同，编号不足以确认同笔，本行按原行另行登记并待核。"
        details = plan["records"][pos - 1]["details"]
        if note not in details.get("reason", ""):
            details["reason"] = (details.get("reason", "") + " " + note).strip()
    alike = defaultdict(list)
    for pos in sorted(collision_records.keys() - held - prints.keys()):
        row, record = by_position[pos], collision_records[pos]
        original = actual.get((record.member, record.number))
        if Decimal(row["amount"] or 0) and same_ledger_repeat.moment(row) and original and original[2]:
            alike[record.member, original[0], tuple(original[2][1])].append(pos)
    for found in alike.values():
        for pos in found if len(found) > 1 and not all_paid(found[0]) else ():
            plan["records"][pos - 1]["details"][ALIKE_ROWS] = str(collision_records[found[0]].number)
    # Two sheets of one workbook that nothing proves to print one posting: rows of the same facts are asked by them.
    def asked_beside(unproved):
        return {pos: asked for pos, peers in unproved.items() if pos not in prints and (asked := [
            f"{members[collision_records[peer].member]}:{collision_records[peer].number}:{SAME_FILE}" for peer in peers
            if peer not in held and peer not in prints and not import_reprints.same_facts(by_position[pos], by_position[peer])])}

    sheet_questions, row_questions = asked_beside(unproved_sheets), asked_beside(unproved_rows)
    page_questions = {pos: [":".join(map(str, (members[(first := plan["records"][kept - 1])["member_path"]], first["source_row"], f"{SAME_PAGE}{header}")))]
                      for pos, (kept, header) in page_questions.items() if not {pos, kept} & (prints.keys() | held)}
    for pos in sorted((number_questions.keys() | card_questions.keys() | sheet_questions.keys() | row_questions.keys() | column_questions.keys() | page_questions.keys()) - held - copied_rows):
        # A row met again asks as well: the source that asked first may be withdrawn.
        if not any(pos in asked for asked in (card_questions, sheet_questions, row_questions, column_questions, page_questions)) and (pos in implicit or pos in linked or pos in plan.get("_card_existing_postings", {})):
            continue
        details = plan["records"][pos - 1]["details"]
        details[NUMBER_QUESTION] = " ".join([
            *page_questions.get(pos, ()), *card_questions.get(pos, ()), *sheet_questions.get(pos, ()), *row_questions.get(pos, ()), *column_questions.get(pos, ()), *number_questions.get(pos, ())][:NUMBER_QUESTION_LIMIT])
        for text in [PAGE_QUESTION_REASON] * (pos in page_questions) + [CARD_QUESTION_REASON] * (pos in card_questions and pos not in moved) + [
                SHEET_QUESTION_REASON] * (pos in sheet_questions) + [ROW_QUESTION_REASON] * (pos in row_questions) + [
                    COLUMN_QUESTION_REASON] * (pos in column_questions) + [NUMBER_QUESTION_REASON] * (pos in number_questions):
            if text not in details.get("reason", ""):
                details["reason"] = (details.get("reason", "") + " " + text).strip()
    for pos in still_open:
        # A row that follows a registered flow after all asks nothing.
        details = plan["records"][pos - 1]["details"]
        details["reason"] = (details.get("reason", "") + " " + (
            "本案已登记来源有一笔同一时间、同金额、同方向的流水，本行记作那一笔的另一份导出，不新增资金。"
            if pos in plan.get("_card_existing_postings", {}) else
            "本案另有同一时间、同金额、同方向的一笔，两行所写不足以证明是同一笔，也不足以证明是两笔："
            "本行照常计入，是否同一笔留待核对。")).strip()
    for pos in sorted(card_notes.keys() - held):
        details = plan["records"][pos - 1]["details"]
        if card_notes[pos] not in details.get("reason", ""):
            details["reason"] = (details.get("reason", "") + " " + card_notes[pos]).strip()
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
        , i as (
          select incoming.*,m.case_id,m.source_id former_source from incoming
          join import_sources s on s.case_id=? and s.source_id<>? and s.sha256=incoming.sha256 and s.size_bytes=incoming.size_bytes
          join import_source_operations op on op.case_id=s.case_id and op.source_id=s.source_id and op.active
          join import_members m on m.case_id=s.case_id and m.source_id=s.source_id and m.member_path=incoming.member_path
            and m.sha256=incoming.member_sha
        )
        select o.source_id,o.source_row record_no,o.flow_id from_flow,i.record_no incoming,i.flow_id to_flow,
               i.member_path,i.source_row
        from import_records r join i on i.case_id=r.case_id and i.former_source=r.source_id and i.member_path=r.member_path
          and i.source_row=r.source_row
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
        select l.flow_id,l.source_id,l.record_no,l.withdrawn,l.disposition,r.member_path,r.source_row,m.sha256,
               l.self_account,l.self_name,l.payer_account,l.payer_name,l.payee_account,l.payee_name
        from import_records r right join chosen l
          on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.record_no
        join import_sources s on s.case_id=l.case_id and s.source_id=l.source_id
        left join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        order by l.flow_id,l.source_id,l.record_no""", [case, batch, case, case, case])
    flows, sources, stated, remaining = {}, {}, {}, defaultdict(dict)
    for (fid, src, record, withdrawn, disposition, member, number, sha,
         own, own_name, payer, payer_name, payee, payee_name) in cursor.fetchall():
        entry = flows.setdefault(fid, {"own": own, "sides": {payer or "": payer_name or "", payee or "": payee_name or ""},
                                       "created": set(), "remaining": []})
        if withdrawn:
            if disposition == "imported" and sha:
                entry["created"].add((sha, number))
            continue
        entry["remaining"].append((src, member, number, sha))
        remaining[src][record] = member, number, sha
    # A file printed twice in a large case leaves hundreds of thousands of these records: their details are read a page
    # at a time, each looked at once.
    for src, places in remaining.items():
        original = db.con().execute("""select parser_version,mapping_json,sha256,size_bytes from import_sources
            where case_id=? and source_id=?""", [case, src]).fetchone()
        numbers = sorted(places)
        for start in range(0, len(numbers), 4096):
            page = numbers[start:start + 4096]
            said = dict(db.con().execute("""select record_no,details_json from import_records where case_id=? and source_id=?
                and record_no between ?::bigint and ?::bigint and record_no in (select unnest(?::bigint[]))""",
                [case, src, page[0], page[-1], page]).fetchall())
            for record in page:
                member, number, sha = places[record]
                try:
                    details = json.loads(said[record]) if said.get(record) else {}
                    recorded = _recorded_owner(details)
                except (ValueError, KeyError, TypeError) as error:
                    _recheck_failed(src, error)
                    continue
                if recorded is not None:
                    stated[src, member, number] = recorded
                    continue
                members, positions, columns, _ = sources.setdefault(src, ({}, defaultdict(set), {}, original))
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
