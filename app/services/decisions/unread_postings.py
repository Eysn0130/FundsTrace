"""The rows a case holds but could not enter, as possible postings of one amount.

A ledger that chains by its balances shows that what is missing from it nets to nothing, not that nothing is
missing: a payment and its return, both unread, leave no trace. And a row that was not entered can be the very
counterpart sought. So such a row stays possible, with two exceptions only: the import read its time and that
lies outside the window, or its amount is positively read and is another in every unit. Where it stands and what
it was taken for exclude nothing. Whose account it writes is handed on: the caller knows whose ledgers it asks of.

A line whose cells answer to no column (a note above the headings or below the table, a row never split or split
too often, a file without headings) has no amount that could be said to be read. One that writes a date, a clock
or an account number under no label is a posting, and stays possible unless every date in it is whole and outside
the window; any other is possible when the amount is written anywhere in it. So is a row of a list of another
kind (freezes, holders).

Not asked about: repeated headings and blank rows, a line opening with 合计 or a total the import proved, and
rows the import did read: a payment with its own reversal, a cancellation, a zero amount, a changed limit or a
copy of an entered record.
"""
from bisect import bisect_right
from collections import OrderedDict, defaultdict
from contextlib import closing
import csv
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from itertools import groupby
from threading import Lock
import json
import re
from time import monotonic
from typing import NamedTuple
import unicodedata
import zipfile

from ... import db, identity_complement, import_originals, mirror_pairs, table_import, table_structure_reading, table_time_formats
from .. import imports, trace_review
from ..cases import ServiceError

# Each member is read once while its unread rows stay the same. Beyond these the question stays unfinished.
MAX_MEMBERS = 2048
MAX_BYTES = 1024 * 1024 * 1024
MAX_ROWS = 200_000
# A member that could not be read is tried again after this many seconds.
RETRY = 300
_TIMELESS = {"missing_time", "invalid_time", "conflicting_time", "formula_value", "invalid_cell_type",
             "column_count_mismatch", "unknown_table"}
_KNOWN = ("repeated_header", "header_upper_row", "blank_record")
_DATE = re.compile(r"(?<!\d)(?:19|20)\d{2}[-/.年](?:0?[1-9]|1[0-2])[-/.月](?:3[01]|[12]\d|0?[1-9])日?(?!\d)")
_CLOCK = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?!\d)")
# What marks a note as a line of a ledger, when no label (打印时间：, 账号) says what it is.
_LEDGER_LINE = re.compile(rf"{_DATE.pattern}|{_CLOCK.pattern}|(?<!\d)(?:19|20)\d{{6}}|\d{{12}}")
_LABELLED = re.compile(r"(?:[一-鿿()]{2,}\s*:|(?:账号|账户|卡号|户名|日期|时间|期间|范围|号码|编号|流水号|客户号)\s*;?)[\s;]*"
                       r"[\dA-Za-z年月日:./*T -]+(?:(?:至|到|~|—|–|;)[\s;]*[\d年月日:./T -]+)*")
# 第 2 页, 共 43 笔.
_COUNTED = re.compile(r"(?:第|共|共计)\s*\d+\s*(?:页|笔|条|张|户|行)")
# What may be a date in another order, cut short, in words or a workbook's day number: which day is not known.
_LOOSE_DATE = re.compile(r"\d{1,4}\s*[-/年]\s*\d{1,2}|\d{1,4}\.\d{1,2}\.\d{1,4}|[年月日]|\d\s*-?\s*[A-Za-z]{3}"
                         r"|(?<!\d)(?:19|20)\d{2}\s+\d{1,2}\s+\d|(?<![\d.,])(?:\d{6}|\d{8}|\d{14})(?![\d,]|\.\d)"
                         r"|(?<![\d.,])[3-6]\d{4}(?:\.\d+)?(?![\d,])")
_WHOLE_DATE = re.compile(rf"{_DATE.pattern}|(?<!\d)(?:19|20)\d{{6}}(?:\d{{6}})?(?!\d)")
# A whole date with its time. A time on its own leaves its day unknown.
_STAMPED = re.compile(rf"(?:{_WHOLE_DATE.pattern})(?:[T\s]*{_CLOCK.pattern})?")
# A figure that was not written out.
_HIDDEN = re.compile(r"##|(?:^|;)\s*[*?]+\s*(?:;|$)")
_PIECE = re.compile(r"\d+(?:\.\d+)?(?:[eE][+-]?\d{1,2})?")
_CAPITALS = re.compile("[零壹贰叁肆伍陆柒捌玖拾佰仟][零壹贰叁肆伍陆柒捌玖拾佰仟万亿]*[拾佰仟万亿元圆角分]")
_WORDS = re.compile("[一-鿿]")
# A unit of money, not a word that holds one of its characters (分局, 工作单位).
_UNIT = re.compile(r"[百千万亿][一-鿿]{0,3}元|\d\s*(?:[百千万亿]|分(?![一-鿿]))|单位\s*(?:为|[:(])(?!\s*(?:人民币)?元)"
                   r"|单位\s*[百千万亿角分]|金额单位(?!\s*(?:为|[:(])\s*(?:人民币)?元)|\([百千万亿角分]元?\)|^[百千万亿角分]$"
                   r"|(?:以|按|均|都|皆)为?(?:[百千万亿]+元?|[角分])(?:为单位|计|$|[^一-鿿])")
_OTHER_KIND = re.compile("冻结|查封|扣划|止付|措施|证件|开户|销户|任务流水|请求单|查询结果|反馈结果")
# A heading that may be of money moved, though no column of the import's. An amount frozen has not moved.
_FROZEN = re.compile("(?:冻结|查封|止付)金额")
_MOVED = re.compile("额|借方|贷方|收入|支出|存入|支取|发生|付款|收款|记账")
# What a figure may be multiplied by: 分 and 角 up to 亿.
_SCALES = tuple(Decimal(10) ** power for power in range(-2, 9))
_CENT = Decimal("0.01")
_CASES, _MEMBERS = OrderedDict(), OrderedDict()
_GUARD = Lock()


class Unread(Exception):
    """The rows could not all be read: nothing can be excluded."""


class Reading(NamedTuple):
    """What one row's original says of its own amount and date."""
    # Every number written anywhere in it.
    numbers: frozenset
    # Whether its amount was positively read; False leaves the row possible.
    legible: bool
    # The figures of its amount columns. Their unit may be declared outside the row, so every unit is tried.
    amounts: frozenset = frozenset()
    # Whether a unit is written with the row or its headings, or is unknown.
    scaled: bool = False
    dates: tuple = ()
    # The numbers of the account it is booked to, as its own columns write them, and all it writes.
    own: tuple = ()
    line: str = ""


def _plain(text):
    return unicodedata.normalize("NFKC", str(text if text is not None else "")).strip()


def _numbers(texts):
    """Every amount the texts can be read as writing, each comma, space and cell border both ways."""
    text = _CLOCK.sub(" ; ", _DATE.sub(" ; ", _COUNTED.sub(" ; ", ",".join(texts))))
    found = set()
    for run in re.split(r"[^\d.,\seE+-]", text):
        pieces = [_PIECE.findall(piece) for piece in re.split(r"[,\s]+", run)]
        found.update(number for piece in pieces for number in piece)
        for start, first in enumerate(pieces):
            # 1,043.00 split anywhere, also in groups of four, and 43,00 with a decimal comma.
            joined = first[-1] if first and first[-1].isdigit() and len(first[-1]) <= 4 else None
            for following in pieces[start + 1:]:
                if not joined or not following or not (whole := re.fullmatch(r"(\d{1,4})(\.\d+)?", following[0])):
                    break
                if len(whole[1]) <= 2:
                    found.update(() if whole[2] else (f"{joined}.{whole[1]}",))
                    break
                found.add(joined + following[0])
                joined = None if whole[2] else joined + whole[1]
    numbers = [Decimal(item) for item in found if len(item) <= 40]
    return frozenset(value for number in numbers if number.adjusted() < 24 for value in (number, number.quantize(_CENT)))


@lru_cache(maxsize=512)
def _mapped(names, profile, reading, complement):
    """What a row of headings maps to: worked out once, for every row beneath it. Not to be changed."""
    return table_import._candidates(names, profile)


def _columns(names, profile):
    return _mapped(tuple(names), profile, table_structure_reading.active(), identity_complement.version())


def _another_kind(heading, profile):
    """Whether these headings, all written, are of a list of another kind: no time, amount or balance of a posting."""
    names = [_plain(heading.get(n, ("", ""))[1]) for n in range(1, max(heading, default=0) + 1)]
    columns = _columns(names, profile)
    return (len(names) > 1 and all(names) and any(map(_OTHER_KIND.search, names))
            and not any(_MOVED.search(_FROZEN.sub("", name)) for name in names) and not any(
        columns.get(role) for role in ("trade_time", "amount", "income_amt", "expense_amt", "balance")))


def _line(texts, reading):
    """The reading of a line whose cells answer to no column."""
    rest = _LABELLED.sub(" ; ", _COUNTED.sub(" ; ", " ; ".join(texts)))
    if any(map(table_structure_reading.footer_word, texts)):
        return reading
    if not _LEDGER_LINE.search(rest):
        return reading._replace(legible=not _HIDDEN.search(" ; ".join(texts)))
    stamps = [table_import._time(item) for item in _WHOLE_DATE.findall(rest)]
    left = _STAMPED.sub(" ; ", rest)
    whole = stamps and all(stamps) and not (_LOOSE_DATE.search(left) or _CLOCK.search(left))
    return reading._replace(legible=False, dates=tuple(stamp.date() for stamp in stamps) if whole else ())


def _own(cells, heading, profile, issues):
    """The numbers written under the columns of the row's own account. None of a row whose cells may stand under
    other headings."""
    names = [_plain(heading.get(n, ("", ""))[1]) for n in range(1, max(heading, default=0) + 1)]
    if not all(names) or max(cells, default=0) > len(names) or "column_count_mismatch" in issues:
        return ()
    columns = _columns(names, profile)
    return tuple(text for role in ("self_account", "self_card") for item in columns.get(role, ())
                 if (text := _plain(cells.get(item["index"] + 1, ("", ""))[1])))


def _read(cells, heading, profile, issues, *, note=False, listed=False):
    """The `Reading` of one row. The default is an amount not read.

    note: a line kept as a note. listed: a row of a file the import took for a list of another kind."""
    width, names = max(cells, default=0), [_plain(heading.get(n, ("", ""))[1]) for n in range(1, max(heading, default=0) + 1)]
    texts = [_plain(cells.get(n, ("", ""))[1]) for n in range(1, width + 1)]
    written = [text for text in texts if text]
    numbers = _numbers(texts)
    unread = Reading(numbers, False)
    if any(kind in {"formula", "error"} for kind, _ in cells.values()) or any(map(_CAPITALS.search, written)):
        return unread
    searched = Reading(numbers, True, scaled=any(map(_UNIT.search, (*names, *written))))
    if not written:
        return Reading(frozenset(), True)
    if "auxiliary_table" in issues or listed and _another_kind(heading, profile):
        return searched._replace(legible=not _HIDDEN.search(" ; ".join(written)))
    if note:
        return searched if "feedback_only" in issues else _line(written, searched)
    if len(written) == 1:
        # Words, or a line never split into cells. Anything else alone is a row whose amount is lost.
        return _line(written, searched) if texts[0] and (_WORDS.search(texts[0]) or "," in texts[0]) else unread
    if "column_count_mismatch" in issues:
        return _line(written, searched) if width > len(names) else unread
    columns = _columns(names, profile)
    mapped = [item for role in ("amount", "income_amt", "expense_amt") for item in columns.get(role, ())]
    if not mapped or any(item["index"] >= width for item in mapped):
        return unread
    scaled = (any(issue.endswith("_unit") or "unit_conflict" in issue for issue in issues)
              or any(role.endswith("_unit") for role in columns) or any(item["factor"] != 1 for item in mapped))
    values = []
    for item in mapped:
        if text := texts[item["index"]]:
            value, error = table_import._money(text, {**item, "factor": Decimal(1)})
            if error == "amount_precision" and re.fullmatch(r"\d+\.\d+", text):
                # Finer than a cent is a figure of a larger unit.
                value, error, scaled = Decimal(text), None, True
            if error or value is None:
                return unread
            values.append(value.copy_abs())
    # 0.00 beside an empty amount column leaves the movement unread.
    return Reading(numbers, any(values) or bool(values) and len(values) == len(mapped), frozenset(values), scaled)


def _same(amount, number, cents):
    """Whether the number states the amount in some unit, rounded to its own last place (or the cent)."""
    last = min(cents, number.as_tuple().exponent)
    return bool(number) and any(
        (amount / scale).quantize(Decimal(1).scaleb(last), ROUND_HALF_UP) == number for scale in _SCALES)


def _possible(reading, amount, low, high):
    if reading.dates and not any(low <= day <= high for day in reading.dates):
        return False
    figures, cents = reading.amounts or (reading.numbers if reading.scaled else ()), 0 if reading.scaled else -2
    return not reading.legible or amount in reading.numbers or any(_same(amount, figure, cents) for figure in figures)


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


def _binding(case_id):
    with db.read_lock():
        state = db.q_raw("""select c.created_at,a.revision from cases c left join analysis_state a
                on a.case_id=c.id where c.id=?""", [case_id])
        if not state:
            raise Unread
        return (str(db.DB_PATH), case_id, state[0]["created_at"], state[0]["revision"],
                mirror_pairs._model_revision(case_id))


def _members(case_id, key):
    """{(source, member): ((row, issues, date cells, whether a note), ...)} of every active unread row."""
    with _GUARD:
        if key in _CASES:
            _CASES.move_to_end(key)
            return _CASES[key]
    members = defaultdict(list)
    with db.read_lock():
        with db.raw_rows("""select r.source_id,r.member_path,r.source_row,r.reason_code,r.disposition,
                json_extract_string(r.details_json,'$.validation_issues') issues,
                json_extract_string(r.details_json,'$.source_time_evidence') times,
                json_extract_string(r.details_json,'$.source_time_evidence_limited') limited
            from import_records r left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
            where r.case_id=? and o.active is distinct from false and (r.disposition in ('unresolved','review')
                or r.disposition='non_transaction' and r.reason_code in ('footer_note','feedback_only')
                or r.disposition='auxiliary' and r.reason_code not in (select unnest(?::varchar[])))
            order by r.source_id,r.member_path,r.source_row""", [case_id, list(_KNOWN)]) as records:
            for count, record in enumerate(records, 1):
                if count > MAX_ROWS:
                    raise Unread
                issues = frozenset({record["reason_code"], *filter(None, (record["issues"] or "").split(","))})
                members[record["source_id"], record["member_path"]].append(
                    (int(record["source_row"]), issues, _written(record),
                     record["disposition"] in ("auxiliary", "non_transaction")))
    if len(members) > MAX_MEMBERS:
        raise Unread
    groups = {member: tuple(rows) for member, rows in members.items()}
    with _GUARD:
        _CASES[key] = groups
        _CASES.move_to_end(key)
        while len(_CASES) > 2:
            expired, _ = _CASES.popitem(last=False)
            for entry in [entry for entry in _MEMBERS if entry[0] == expired]:
                del _MEMBERS[entry]
    return groups


def _reread(stream, member, rows, document):
    """The readings, or None when the original cannot be read as registered."""
    headers = sorted({n for n in (document.get("header_row"), *document.get("header_rows", ()))
                      if type(n) is int and n > 0})
    wanted, heads, result = {row: rest for row, *rest in rows}, {}, []
    declared = bool(_UNIT.search(_plain(member["member_path"])))
    if len(wanted) != len(rows) or not wanted.keys().isdisjoint(headers):
        return None
    try:
        stream.seek(0)
        with closing(import_originals.iter_region_rows(
                stream, member["suffix"], member, document, member["parser_version"], 1,
                max(wanted), positions=set(wanted) | set(headers))) as physical:
            for number, cells in physical:
                if number in headers:
                    heads[number] = cells
                elif number in wanted:
                    place, (issues, written, note) = bisect_right(headers, number), wanted[number]
                    heading = heads.get(headers[place - 1], {}) if place else {}
                    reading = _read(cells, heading, member["parser_version"], issues, note=note,
                                    listed=member["role"] == "auxiliary")
                    result.append(reading._replace(
                        dates=_days(cells, written) or reading.dates,
                        own=_own(cells, heading, member["parser_version"], issues),
                        line=" ; ".join(filter(None, (_plain(text) for _, text in cells.values())))))
                    # A unit declared on any line of the file bears on every figure searched in it.
                    declared |= "auxiliary_table" not in issues and reading.scaled
    except ServiceError as error:
        if error.status in (404, 409):
            return None
        raise
    except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error,
            zipfile.BadZipFile, import_originals.ET.ParseError):
        return None
    if len(result) != len(rows):
        return None
    return [reading._replace(scaled=True) for reading in result] if declared else result


def _source_readings(case_id, binding, source, entries, members):
    # A cached declaration can explain only exactly these rows and
    # original cells. Never use its hash as the row comparison itself.
    plans = []
    for member in entries:
        rows = members[source, member["member_path"]]
        key = (binding, source, member["member_path"], member["member_sha256"],
               member["parser_version"], member["suffix"], member["encoding"], member["role"], rows)
        with _GUARD:
            held, failed = _MEMBERS.get(key, (None, float("-inf")))
        if held is None and monotonic() - failed <= RETRY:
            raise Unread
        plans.append((member, rows, key, held))
    try:
        if all(held is not None for _, _, _, held in plans):
            # Even a hit needs a current retained original, byte for byte.
            imports._source(imports._source_session(case_id, source))
            return [item for _, _, _, held in plans for item in held]
        stream, _ = imports.get_source_file(case_id, source)
    except ServiceError as error:
        if error.status in (404, 409):
            raise Unread from None
        raise
    found = []
    with stream:
        layouts = trace_review._source_layouts(case_id, source)
        for member, rows, key, held in plans:
            if held is None:
                document, _ = trace_review._original_layout(case_id, member, layouts=layouts)
                held = _reread(stream, member, rows, document)
                with _GUARD:
                    if binding in _CASES:
                        _MEMBERS[key] = held, monotonic()
                        while len(_MEMBERS) > 2 * MAX_MEMBERS:
                            _MEMBERS.popitem(last=False)
            if held is None:
                raise Unread
            found.extend(held)
    return found


def readings(case_id):
    """All active unread rows under one binding, one verified file at a time."""
    binding = _binding(case_id)
    members = _members(case_id, binding)
    found = []
    if members:
        if len(members) > MAX_MEMBERS or sum(map(len, members.values())) > MAX_ROWS:
            raise Unread
        entries = db.q_raw("""select m.source_id,m.member_path,m.encoding,m.role,m.sha256 member_sha256,
                m.size_bytes,s.parser_version,t.suffix
            from import_members m join import_sources s using(case_id,source_id)
            join (select unnest(?::varchar[]) s,unnest(?::varchar[]) p) w on m.source_id=w.s and m.member_path=w.p
            left join import_sessions t on t.case_id=m.case_id and t.import_id=m.source_id and t.stage='done'
            where m.case_id=? order by m.source_id,m.member_path""",
            [[source for source, _ in members], [path for _, path in members], case_id])
        if (len(entries) != len(members) or any(not item["suffix"] for item in entries)
                or sum(item["size_bytes"] for item in entries) > MAX_BYTES):
            raise Unread
        for source, items in groupby(entries, key=lambda item: item["source_id"]):
            found.extend(_source_readings(case_id, binding, source, items, members))
    if _binding(case_id) != binding:
        raise Unread
    return found


def open_rows(read, amount, low, high):
    """Of these `readings`, those that could be a posting of `amount` dated in [low, high], as (own numbers, all it
    writes)."""
    return [(reading.own, reading.line) for reading in read if _possible(reading, amount, low, high)]


# What a heading says of its figures: days, a balance, money moved, or nothing of money.
_DAYS = re.compile("日期|时间|时点|日$")
_LEFT = re.compile("(?:账户|可用|当前|当日|账面|期末)?余额")
_MONEY = re.compile("额|借方|贷方|收入|支出|费|价|本金|利息")
# A heading ends in what it is: 登录账号, but not 手机充值 or a holder called 合成设备有限公司.
_NO_MONEY = re.compile("(?:号|码|端口|次数|笔数|页数|年龄|电话|手机|联系方式|邮编|状态|标志|类型|版本|结果|地址|住址|姓名|户名|名称"
                       "|网点|柜员|设备|(?<![A-Za-z])IP)$")
# The label beside a count, or a number, in a line that is no row of a table.
_COUNT_LABEL = re.compile("(?:总|查询|共)?(?:笔数|页数|条数|次数|序号|页码)")
# One of a line of labels, each with its value on the right.
_PAIR_LABEL = re.compile("(?:电话|手机号|邮编|邮政编码|联系方式|编号|账号|卡号|号码|客户号|文书号|单号)$")
# What opens a line of a note, and the bank's telephone in one.
_NOTE_NUMBERS = re.compile(r"(?:^|[\n;])\s*\(?\d{1,2}(?:[、)]|\.(?!\d))"
                           r"|(?:电话|致电|热线|客服|拨打)[:为是号码\s]{0,4}\d[\d-]{4,12}(?![\d-]|[.,]\d|\s*[元万])")
# Days a list of accounts writes beside a balance: no payment was made on them.
_ACCOUNT_DAYS = re.compile("开户|销户|开立|最后|末次|最近|有效|到期|启用|出生|登记|变更|查询|反馈|截至|截止")
# Figures that are no money whatever the heading: an address of the network, a count of pages or records, a long number.
_NEVER_MONEY = re.compile(rf"(?<![\d.])(?:\d{{1,3}}\.){{3}}\d{{1,3}}(?![\d.])|{_COUNTED.pattern}|(?<![\d.,])\d{{12,}}(?![\d.,])")
_ANY_DAY = re.compile(rf"{_CLOCK.pattern}|{_LOOSE_DATE.pattern}|\d{{1,2}}[./]\d{{1,2}}[./]\d{{4}}"
                      r"|(?i:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*\d|(?<!\d)1[5-8]\d{11}(?!\d)")
_COMPACT_DAY = re.compile(r"(?:19|20)\d{6}(?:\d{6})?")
_TABLES = OrderedDict()


def may_list_postings(case_id, source_id, member_path):
    """Whether a table the import could not read may list postings: it writes a day or a clock somewhere and
    somewhere a figure that may be money. Only what is known for none is left out, so a note, or a list of
    accounts, people or log-ins, does not. True where its original cannot be read. The first call reads the
    original: make it outside db._lock."""
    found = db.q_raw("""select m.member_path,m.encoding,m.role,m.sha256 member_sha256,m.size_bytes,s.parser_version,t.suffix,
            (select max(source_row) from import_records r where r.case_id=m.case_id and r.source_id=m.source_id and r.member_path=m.member_path) as last_row
        from import_members m join import_sources s on s.case_id=m.case_id and s.source_id=m.source_id
        left join import_sessions t on t.case_id=m.case_id and t.import_id=m.source_id and t.stage='done'
        where m.case_id=? and m.source_id=? and m.member_path=?""", [case_id, source_id, member_path])
    if len(found) != 1 or not found[0]["suffix"] or found[0]["size_bytes"] > MAX_BYTES or not 0 < (found[0]["last_row"] or 0) <= MAX_ROWS:
        return True
    [member] = found
    key = case_id, source_id, member_path, member["member_sha256"]
    if key not in _TABLES:
        answer = _lists_postings(case_id, source_id, member)
        if answer is None:
            return True
        _TABLES[key] = answer
        while len(_TABLES) > MAX_MEMBERS:
            _TABLES.popitem(last=False)
    return _TABLES[key]


def _lists_postings(case_id, source_id, member):
    """``may_list_postings`` of the original, or None when it cannot be read as registered."""
    document, _ = trace_review._original_layout(case_id, {**member, "source_id": source_id})
    headings, dated, money, left, other_days = {}, False, False, False, False
    try:
        stream, _ = imports.get_source_file(case_id, source_id)
        with stream, closing(import_originals.iter_region_rows(
                stream, member["suffix"], member, document, member["parser_version"], 1, member["last_row"])) as physical:
            for _number, cells in physical:
                written = {column: (kind, _plain(text)) for column, (kind, text) in cells.items() if _plain(text)}
                if len(written) > 1 and not any(kind in ("number", "date", "formula", "error") or re.search(r"\d", text) or _CAPITALS.search(text)
                                                for kind, text in written.values()):
                    # A heading of two lines, or a row without a figure: a column is known by all it has been called.
                    for column, (_kind, text) in written.items():
                        headings.setdefault(column, set()).add(text)
                    continue
                label, order = "", sorted(written)
                paired = len(order) % 2 == 0 and not any(re.search(r"\d", written[column][1]) for column in order[::2])
                for column, (kind, text) in sorted(written.items()):
                    called = headings.get(column, set())
                    if _MONEY.search(label) or _COUNT_LABEL.fullmatch(label) or paired and not any(map(_MONEY.search, called)) and (_PAIR_LABEL.search(label) or _DAYS.search(label)):
                        called = {label}
                    label = "" if re.search(r"\d", text) else text.rstrip(":")
                    day, figure = _reads(kind, _NOTE_NUMBERS.sub(" ", text) if len(written) == 1 else text, called)
                    dated |= day
                    other_days |= day and (kind == "date" or bool(re.search(r"\d", text))) and not (called and all(_ACCOUNT_DAYS.search(name) or _NO_MONEY.search(name) for name in called))
                    if figure and called and all(_LEFT.search(name) and not _MONEY.search(_LEFT.sub("", name)) for name in called):
                        left = True
                    else:
                        money |= figure
                if dated and (money or left and other_days):
                    return True
    except ServiceError as error:
        if error.status in (404, 409):
            return None
        raise
    except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error,
            zipfile.BadZipFile, import_originals.ET.ParseError):
        return None
    return False


def _reads(kind, text, called):
    """(whether a cell under these headings may write a day or a clock, whether it may write money)."""
    moves = any(_MONEY.search(name) for name in called)
    if kind == "date":
        return True, False
    if kind in ("formula", "error"):
        return False, True
    if called and all(_DAYS.search(name) for name in called) and not moves and re.fullmatch(r"\d+(?:\.\d+)?", text):
        return True, False
    day = bool(_WHOLE_DATE.search(text) or _ANY_DAY.search(text))
    if called and not moves and all(_NO_MONEY.search(name) for name in called):
        return day, False
    # 20000000 may be a day or an amount.
    rest = text if _COMPACT_DAY.match(text) else _WHOLE_DATE.sub(" ", text)
    rest = re.sub(r"\d{1,4}\s*[-/年月]\s*\d{1,2}(?:\s*[-/月]\s*\d{1,4})?日?|" + _CLOCK.pattern, " ", rest)
    if not moves:
        rest = _NEVER_MONEY.sub(" ", rest)
    return day, bool(re.search(r"\d", rest) or _CAPITALS.search(rest))
