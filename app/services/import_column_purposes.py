"""What each column that takes no part in the ledger holds (dates, IP, MAC, device and teller numbers ...).

Read-only description of a registered original. A heading nominates a purpose
and every written cell of the column has to have its shape, otherwise the
column is reported as unrecognised with the first original row that disagrees.
A user's choice is held to the same shape check. Nothing here is read by the
parser, the posting rules or any amount or count, and no cell is rewritten.
Columns the import mapped are not described here: their use is changed by a
new preview (`ImportColumnMappings`), never by this module.

Choices are kept by the original's digest and the column's position, so they
survive withdrawing and importing the same file again in the same case.
"""
from __future__ import annotations

from collections import OrderedDict
import csv
import datetime as dt
import ipaddress
import json
import re
import threading
import unicodedata
import zipfile
import zlib

from app import db, import_originals, table_import, table_mapping
from .cases import ServiceError

_BLANK = frozenset({"", "null", "none", "nan", "n/a", "\\n", "-", "--", "—", "/", "无"})
_LIST = re.compile(r"[,;，；、|\s]+")
_READ_ERRORS = (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error, zipfile.BadZipFile,
                zlib.error, EOFError, RuntimeError, import_originals.ET.ParseError)


# --- shapes: (stored cell kind, stripped text) -> bool ---

def _each(check):
    return lambda _kind, text: all(check(part) for part in _LIST.split(text) if part) and bool(_LIST.sub("", text))


def _pattern(expression):
    compiled = re.compile(expression)
    return lambda _kind, text: compiled.fullmatch(text) is not None


def _ip(text):
    # An address may carry its port; nothing else may follow it.
    match = re.fullmatch(r"([0-9.]+):([0-9]{1,5})|\[([0-9A-Fa-f:.]+)\]:([0-9]{1,5})", text)
    if match:
        if int(match[2] or match[4]) > 65535:
            return False
        text = match[1] or match[3]
    if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}", text):
        # Fixed-width exports pad each part (010.001.002.003).
        return all(int(part) < 256 for part in text.split("."))
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


_MAC = re.compile(r"[0-9A-Fa-f]{12}|[0-9A-Fa-f]{2}(?:([-:])[0-9A-Fa-f]{2})(?:\1[0-9A-Fa-f]{2}){4}"
                  r"|[0-9A-Fa-f]{4}(?:([-.])[0-9A-Fa-f]{4})(?:\2[0-9A-Fa-f]{4})")
_macs = _each(lambda text: _MAC.fullmatch(text) is not None)
_DAY = re.compile(r"([0-9]{4})(?:([-/.])([0-9]{1,2})\2([0-9]{1,2})|年([0-9]{1,2})月([0-9]{1,2})日|([0-9]{2})([0-9]{2}))")
# Day and month order stays open: either valid reading makes it a date.
_LATE_YEAR = re.compile(r"([0-9]{1,2})([-/.])([0-9]{1,2})\2([0-9]{4})")
_CLOCK = re.compile(r"([0-9]{1,2}):([0-9]{1,2})(?::([0-9]{1,2})(?:\.[0-9]{1,9})?)?"
                    r"|([0-9]{1,2})时([0-9]{1,2})分(?:([0-9]{1,2})秒)?|([0-9]{2})([0-9]{2})([0-9]{2})")
_ZONE = re.compile(r"\s*(?:Z|[+-][0-9]{2}:?[0-9]{2})$")


def _calendar(year, month, day):
    try:
        return 1900 <= dt.date(int(year), int(month), int(day)).year <= 2100
    except ValueError:
        return False


def _is_day(text):
    if match := _DAY.fullmatch(text):
        return _calendar(match[1], match[3] or match[5] or match[7], match[4] or match[6] or match[8])
    if match := _LATE_YEAR.fullmatch(text):
        return _calendar(match[4], match[1], match[3]) or _calendar(match[4], match[3], match[1])
    return False


def _is_clock(text):
    match = _CLOCK.fullmatch(text)
    if not match:
        return False
    hour, minute, second = (match[1] or match[4] or match[7], match[2] or match[5] or match[8],
                            match[3] or match[6] or match[9] or 0)
    return int(hour) < 24 and int(minute) < 60 and int(second) < 60


def _is_moment(text):
    if match := re.fullmatch(r"([0-9]{8})([0-9]{6})(?:[0-9]{3}|[0-9]{6})?", text):
        return _is_day(match[1]) and _is_clock(match[2])
    if match := re.fullmatch(r"([0-9]{8})([0-9]{2})([0-9]{2})", text):
        return _is_day(match[1]) and _is_clock(f"{match[2]}:{match[3]}")
    if match := re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2})-([0-9]{2})\.([0-9]{2})\.([0-9]{2}(?:\.[0-9]{1,9})?)", text):
        return _is_day(match[1]) and _is_clock(f"{match[2]}:{match[3]}:{match[4]}")
    day, _, clock = re.sub(r"(?<=[0-9日])[T\s]+(?=[0-9])", " ", text, count=1).partition(" ")
    return bool(clock) and _is_day(day) and _is_clock(_ZONE.sub("", clock))


# Days counted by Excel from 1899-12-30, 1990-01-01 up to 2050-12-31.
_SERIAL = range((dt.date(1990, 1, 1) - dt.date(1899, 12, 30)).days, (dt.date(2051, 1, 1) - dt.date(1899, 12, 30)).days)


def _is_serial(kind, text):
    match = re.fullmatch(r"([0-9]{5})(?:\.[0-9]+)?", text)
    return kind in {"number", "text"} and match is not None and int(match[1]) in _SERIAL


def _word(_kind, text):
    """Text that names something, not a bare number."""
    return any(unicodedata.category(char).startswith("L") for char in text)


def _any(_kind, _text):
    return True


_phones = _each(lambda text: re.fullmatch(r"\+?[0-9*][0-9*()-]{4,19}", text) is not None)
_CODE = _pattern(r"[0-9A-Za-z][0-9A-Za-z._/:-]{0,63}")

SHAPES = {
    "date": lambda _kind, text: _is_day(text),
    "datetime": lambda _kind, text: _is_moment(text),
    # A workbook keeps a clock without a day as a fraction of one.
    "time": lambda kind, text: _is_clock(text) or kind == "number" and re.fullmatch(r"0?\.[0-9]+|0|[1-9](?:\.[0-9]+)?[Ee]-0?[1-9][0-9]?", text) is not None,
    "excel_date": _is_serial,
    "ip": _each(_ip),
    "mac": lambda kind, text: _macs(kind, re.sub(r"(?<![^\s])([0-9A-Fa-f]{2}(?: [0-9A-Fa-f]{2}){5})(?![^\s])",
                                                lambda match: match[1].replace(" ", ""), text)),
    "device": _CODE,
    "terminal": _CODE,
    "teller": _CODE,
    "branch_code": _CODE,
    "branch_name": _word,
    "merchant_code": _CODE,
    "merchant_name": _word,
    "place": _word,
    "address": _word,
    "phone": lambda kind, text: _phones(kind, re.sub(r"\s+", "", text)),
    "email": _each(lambda text: re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", text) is not None),
    "document_number": _pattern(r"[0-9A-Za-z*][0-9A-Za-z*()-]{4,31}"),
    "document_type": _word,
    "customer_number": _CODE,
    "log_number": _CODE,
    "slip_number": _CODE,
    "voucher_number": _CODE,
    "voucher_type": _any,
    "order_number": _CODE,
    "reference_number": _CODE,
    "sequence": _pattern(r"[0-9]{1,18}"),
    "cash_flag": _pattern(r".{1,8}"),
    "counter_balance": _pattern(r"[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"),
    "note": _any,
}
PURPOSES = tuple(SHAPES)
# Purposes sharing one shape are checked once per cell.
_CHECKS = {fits: tuple(name for name in SHAPES if SHAPES[name] is fits) for fits in SHAPES.values()}

# --- headings: a complete normalized heading -> purposes in the order they are tried ---

# A Latin owner is a whole word: VIP is no IP, update no date.
_OWNER = (r"(?:(?:pos|atm|app|wifi)?[㐀-鿿]{0,10}|client|login|source|src|user|host|remote|local|device|terminal|trade|transaction|txn"
          r"|request|pos|atm|app|wifi|create|created|update|updated|start|end|open|print|query|book|posting|value)")
_NO = r"(?:编号|号码|号|代码|代号|编码|id|标识)"
_HEADINGS = tuple((re.compile(expression), purposes) for expression, purposes in (
    (rf"{_OWNER}ip(?:v[46])?(?:地址|address|addr)?", ("ip",)),
    (rf"{_OWNER}mac(?:地址|码|address|addr)?", ("mac",)),
    (rf"{_OWNER}(?:邮箱|电子邮件|email|e-mail)(?:地址)?", ("email",)),
    (rf"{_OWNER}(?:设备|机器)(?:识别号|识别码|序列号|唯一标识|{_NO})|imei|imsi|meid|idfa|oaid|device(?:id|number|no)|{_OWNER}设备",
     ("device",)),
    (rf"{_OWNER}(?:终端|pos机?|atm机?){_NO}|terminal(?:id|number|no)|{_OWNER}终端", ("terminal",)),
    (rf"{_OWNER}(?:柜员|操作员|经办人|经办员|复核员)(?:工号|{_NO})|{_OWNER}柜员|teller(?:id|number|no)", ("teller",)),
    (rf"{_OWNER}(?:网点|机构|支行|分行|营业所){_NO}|branch(?:id|code|number|no)", ("branch_code",)),
    (rf"{_OWNER}(?:网点|机构|支行|分行|营业所|开户行|交易行)(?:名称|名)|{_OWNER}行名|branchname", ("branch_name",)),
    (rf"{_OWNER}(?:网点|机构|营业所)", ("branch_code", "branch_name")),
    (rf"{_OWNER}商户{_NO}|merchant(?:id|code|number|no)", ("merchant_code",)),
    (rf"{_OWNER}商户(?:名称|名)|merchantname", ("merchant_name",)),
    (rf"(?:ip)?{_OWNER}(?:发生地|地点|归属地|所在地|地区|城市)", ("place",)),
    (rf"{_OWNER}(?:住址|(?:通讯|联系|家庭|单位|注册|网点|交易|商户|经营|办公)地址)|地址", ("address",)),
    (rf"{_OWNER}(?:手机|电话|联系方式)(?:号码|号)?|phone(?:number)?|mobile(?:number)?", ("phone",)),
    (rf"{_OWNER}(?:证件|证照)(?:类型|种类)", ("document_type",)),
    (rf"{_OWNER}客户(?:编号|号码|号|代码)|customer(?:id|number|no)", ("customer_number",)),
    (rf"{_OWNER}日志(?:编号|号码|号)", ("log_number",)),
    (rf"{_OWNER}传票(?:编号|号码|号)", ("slip_number",)),
    (rf"{_OWNER}凭证(?:种类|类型)", ("voucher_type",)),
    (rf"{_OWNER}凭证(?:编号|号码|号|代码)", ("voucher_number",)),
    (rf"{_OWNER}(?:订单|定单)(?:编号|号码|号)|order(?:id|number|no)", ("order_number",)),
    (rf"{_OWNER}(?:流水号|参考号|交易单号)", ("reference_number",)),
    (r"序号|顺序号|行序号|no\.?", ("sequence",)),
    (r"(?:现金|钞汇|现转|现钞|钞)(?:标志|标识)", ("cash_flag",)),
    (r"(?:交易)?(?:对方|对手|对手方)(?:账户|账号)?(?:交易)?余额", ("counter_balance",)),
    (rf"{_OWNER}(?:日期|date)|{_OWNER}(?:记账|入账|起息|开户|销户|到期|开卡|冻结|打印|查询)日", ("date", "datetime", "excel_date")),
    (rf"{_OWNER}(?:时间|时刻|时点|time|datetime)", ("datetime", "time", "date", "excel_date")),
    (rf"{_OWNER}(?:附言|用途|说明|备注|摘要|描述)|remarks?|memo", ("note",)),
))


def _heading_key(heading):
    text = unicodedata.normalize("NFKC", heading if isinstance(heading, str) else "").strip()
    # The reader numbers a repeated or blank heading by its physical column.
    text = re.sub(r"\s*\[列[1-9][0-9]*\]$", "", text)
    return re.sub(r"[\s_]+", "", text).casefold()


def nominated(heading):
    """Purposes a complete heading may name, in the order they are tried; empty when it names none."""
    key = _heading_key(heading)
    if table_mapping.document_number_header(key):
        return ("document_number",)
    # An annotation after the name (IP地址（登录）) is tried without it.
    for name in dict.fromkeys((key, re.sub(r"(?<=.)\([^()]*\)$", "", key))):
        if found := next((purposes for expression, purposes in _HEADINGS if expression.fullmatch(name)), ()):
            return found
    return ()


class _Column:
    """First original row that contradicts each purpose, over every written cell of one column."""
    __slots__ = ("open", "failed", "seen")

    def __init__(self):
        self.open, self.failed, self.seen = dict(_CHECKS), {}, set()

    def add(self, row, kind, raw):
        text = unicodedata.normalize("NFKC", raw).strip()
        if kind not in {"formula", "error"} and text.lower() in _BLANK or (kind, text) in self.seen:
            return
        if len(self.seen) < 4096:
            self.seen.add((kind, text))
        # A formula or an error states no value.
        for fits in [fits for fits in self.open if kind in {"formula", "error"} or not fits(kind, text)]:
            self.failed.update(dict.fromkeys(self.open.pop(fits), row))


def describe(heading, failed, chosen=None):
    """One column's purpose from its heading, its cells and the user's choice; pure."""
    base = {"options": [name for name in PURPOSES if name not in failed], "conflict_row": None}
    if chosen in SHAPES and chosen not in failed:
        return {**base, "purpose": chosen, "basis": "user"}
    names = nominated(heading)
    for name in names:
        if name not in failed:
            return {**base, "purpose": name, "basis": "heading"}
    # Named by its heading, contradicted by its cells: the furthest any reading got.
    return {**base, "purpose": None, "basis": None,
            "conflict_row": max((failed[name] for name in names), default=None)}


# --- registered originals ---

_CACHE_SIZE = 64
_cache: OrderedDict = OrderedDict()
_cache_lock = threading.Lock()
_scan_lock = threading.Lock()


def _spans(document):
    """``[(header row, last row, labels or None)]``; None where the receipt did not record that row's labels."""
    if not isinstance(document.get("columns"), list) or not isinstance(document.get("source_rows"), int):
        return []
    headers = sorted({row for row in document.get("header_rows") or () if isinstance(row, int) and row > 0})
    if not headers and isinstance(document.get("header_row"), int):
        headers = [document["header_row"]]
    regions, own = document.get("region_columns") or {}, document["columns"]
    spans = []
    for index, row in enumerate(headers):
        labels = own if row == document.get("header_row") else regions.get(str(row))
        spans.append((row, headers[index + 1] - 1 if index + 1 < len(headers) else document["source_rows"],
                      own if labels == "same_as_first" else labels if isinstance(labels, list) else None))
    return spans


def _physical_labels(cells, own, profile):
    """Labels read from a header row whose receipt recorded none, as the reader labels a row."""
    texts = [cells[index][1] if index in cells else "" for index in range(1, max(cells, default=0) + 1)]
    while len(texts) > len(own) and not texts[-1].strip():
        texts.pop()
    texts += [""] * (len(own) - len(texts))
    labels = table_import._columns(texts, profile)
    if labels == own:
        return own
    while texts and not texts[-1].strip():
        texts.pop()
    return table_import._columns(texts, profile)


def _joined_back(cells, width, merged):
    """A line the import read with its unquoted commas joined back into column ``merged``."""
    extra = max(cells, default=0) - width
    if extra <= 0:
        return cells
    text = ",".join(cells[index][1] for index in range(merged, merged + extra + 1) if index in cells)
    return {**{index: cell for index, cell in cells.items() if index < merged}, merged: ("text", text),
            **{index - extra: cell for index, cell in cells.items() if index > merged + extra}}


def _scan(source, session, member, document, profile, spans, mapped, skipped, merged):
    """``{first header row: [(column, label, failed)]}``; regions repeating one heading row are one table.

    ``mapped`` holds the ledger columns by header row (None: of every region).
    """
    groups, used = {}, {}
    position, group = 0, None
    for number, cells in import_originals.iter_region_rows(source, session["suffix"], member, document, profile,
                                                           spans[0][0], spans[-1][1]):
        while number > spans[position][1]:
            position, group = position + 1, None
        header, _last, labels = spans[position]
        if group is None:
            if labels is None:
                if number != header:
                    continue
                labels = _physical_labels(cells, document["columns"], profile)
            first, columns = groups.setdefault(tuple(labels), (header, {
                index: _Column() for index in range(1, len(labels) + 1)}))
            used.setdefault(first, set()).update(mapped.get(header, ()), mapped.get(None, ()))
            group = (len(labels), {index: column for index, column in columns.items() if index not in used[first]})
        if number == header or number in skipped:
            continue
        width, columns = group
        if number in merged:
            cells = _joined_back(cells, width, merged[number])
        for index, column in columns.items():
            if index in cells:
                kind, text = cells[index]
                column.add(number, kind, text)
    return {first: [(index, labels[index - 1], column.failed) for index, column in columns.items()
                    if index not in used[first]] for labels, (first, columns) in groups.items()}


def _read(case_id, source_id, member_path):
    """(case id, source row, {header row: [(column, label, failed)]}) or None for the last where no cell can be read."""
    from . import import_posting_overlap, imports
    with db._lock:
        cid, source = imports._journal_source(case_id, source_id)
        members = db.q_raw("select * from import_members where case_id=? and source_id=? and member_path=?",
                           [cid, source_id, member_path])
        if not members:
            raise imports._missing()
        sessions = db.q_raw("select * from import_sessions where case_id=? and import_id=?", [cid, source_id])
        summary = (json.loads(sessions[0]["result_json"] or "{}").get("table_summary") or {}) if sessions else {}
        document = next((item for item in summary.get("documents", ()) if item["member_path"] == member_path), None)
        spans = _spans(document) if document else []
        if not spans or members[0]["encoding"] not in {"xlsx", "xls", *import_originals.CSV_ENCODINGS}:
            return cid, source, None
        # A closed original is checked against its registered digest on every read.
        try:
            stream, _filename = imports.get_source_file(cid, source_id)
        except ServiceError as error:
            if error.status not in (404, 409):
                raise
            return cid, source, None
        key = (cid, source_id, member_path)
        with _cache_lock:
            if key in _cache:
                _cache.move_to_end(key)
                stream.close()
                return cid, source, _cache[key]
        mapped = {}
        for entry in summary.get("mapping_evidence", ()):
            if entry.get("member_path") == member_path and str(entry.get("column_index") or "").isdigit():
                at = int(entry["header_row"]) if str(entry.get("header_row") or "").isdigit() else None
                mapped.setdefault(at, set()).add(int(entry["column_index"]))
        # Totals, footers, page notes, repeated headings and continuation lines are no data
        # rows of a column, and cells of a line of another width have no
        # certain column unless the import joined it back.
        skipped = {row["source_row"] for row in db.q_raw(
            """select source_row from import_records where case_id=? and source_id=? and member_path=?
               and (disposition='non_transaction' or reason_code in ('preamble','row_width','row_group_part','ambiguous_region_header'))""",
            [cid, source_id, member_path])}
        merged = {row: column for (_path, row), column in import_posting_overlap.merged_columns(
            (member_path, row["source_row"], json.loads(row["details_json"] or "{}")) for row in db.q_raw(
                """select source_row, details_json from import_records where case_id=? and source_id=? and member_path=?
                   and details_json like '%misaligned_row%'""", [cid, source_id, member_path])).items()}
    # One reader at a time: a second request for the same table takes the first one's result.
    with stream, _scan_lock:
        with _cache_lock:
            if key in _cache:
                return cid, source, _cache[key]
        try:
            found = _scan(stream, sessions[0], members[0], document, source["parser_version"], spans, mapped, skipped, merged)
        except _READ_ERRORS:
            return cid, source, None
        with _cache_lock:
            _cache[key] = found
            while len(_cache) > _CACHE_SIZE:
                _cache.popitem(last=False)
    return cid, source, found


def _choices(cid, sha256, member_path):
    return {(row["header_row"], row["column_index"]): row["purpose"] for row in db.q_raw(
        """select header_row, column_index, purpose from import_column_purposes
           where case_id=? and source_sha256=? and member_path=?""", [cid, sha256, member_path])}


def _answer(cid, source_id, member_path, source, found):
    chosen = _choices(cid, source["sha256"], member_path)
    return {"case_id": str(cid), "source_id": source_id, "member_path": member_path, "available": found is not None,
            "columns": [{"header_row": header, "column": column, "heading": heading,
                         **describe(heading, failed, chosen.get((header, column)))}
                        for header, columns in (found or {}).items() for column, heading, failed in columns]}


def read(case_id, source_id, member_path):
    cid, source, found = _read(case_id, source_id, member_path)
    return _answer(cid, source_id, member_path, source, found)


def choose(case_id, source_id, member_path, header_row, column, purpose):
    """Keep (or with ``None`` drop) the user's purpose of one column; amounts, counts and cells stay as they are."""
    cid, source, found = _read(case_id, source_id, member_path)
    if found is None:
        raise ServiceError(409, "column_purpose_unavailable", "原件暂不可读取，不能更改这一列的用途")
    failed = next((failed for index, _heading, failed in found.get(header_row, ()) if index == column), None)
    if failed is None:
        raise ServiceError(422, "column_purpose_scope", "这一列已用于记账，或不属于当前表格")
    if purpose is not None and purpose in failed:
        raise ServiceError(422, "column_purpose_shape", f"原第 {failed[purpose]} 行的内容与所选用途不符")
    with db.transaction() as con:
        if not con.execute("select 1 from import_source_operations where case_id=? and source_id=? and active",
                           [cid, source_id]).fetchone():
            raise ServiceError(409, "source_withdrawn", "该文件的导入操作已撤回，请重新选择文件")
        con.execute("""delete from import_column_purposes where case_id=? and source_sha256=? and member_path=?
                       and header_row=? and column_index=?""", [cid, source["sha256"], member_path, header_row, column])
        if purpose is not None:
            con.execute("""insert into import_column_purposes(case_id, source_sha256, member_path, header_row,
                           column_index, purpose, chosen_at) values (?,?,?,?,?,?,current_timestamp at time zone 'UTC')""",
                        [cid, source["sha256"], member_path, header_row, column, purpose])
    return _answer(cid, source_id, member_path, source, found)
