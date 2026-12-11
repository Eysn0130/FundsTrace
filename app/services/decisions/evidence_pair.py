"""Read-only evidence tools for the same-pair review steps (2+1, 同笔).

A same-pair question asks which records of two ledgers are one transfer: A's
ledger pays B and B's ledger receives from A. The review Agent proposes, the
program proves; these tools only restate what the stored records and their
own ledgers hold, so they do not depend on how the rules fold.

Each tool reads a `Group`: the group's records in time order, numbered from 1
(the numbers the model passes back), and for each record the other rows its
own ledger books at the same instant. Values are shown whole (JSON quoted)
up to `_VALUE_CHARS`; `numbers` and `cited` hold no original value, only
counts and record positions `(source_id, record_no)` that open the original.
"""
from collections import Counter
from datetime import datetime
import json
import re
import unicodedata
from typing import Mapping, NamedTuple

from .evidence import Finding, Tool, Unavailable, render

VERSION = "evidence-pair-v1"
LIST = 1_500
SHORT = 300
MAX_ITEMS = 12
_VALUE_CHARS = 32
# A number worth comparing: letters and digits, joined by - _ . only, with a
# digit, at least six long (shorter ones are per-row counters).
_TOKEN = re.compile(r"[0-9A-Z]+(?:[-_.][0-9A-Z]+)*")
_MIN_TOKEN = 6
_PLACEHOLDERS = frozenset({"无", "空", "NA", "N/A", "NULL", "NONE", "-", "/", "--"})
_SIDE = {"payer": "付方账本", "payee": "收方账本", None: "其它账本"}
_WAY = {"out": "出", "in": "入", None: "方向不明"}


class Record(NamedTuple):
    """One stored record as its own ledger books it.

    `time` is a datetime (the UTC instant where the source gives an offset,
    else the wall clock); `day_only` when the source writes no time of day.
    `side` says whose ledger it is: the payer's, the payee's or neither.
    `ends` are the endpoint account and card texts the record writes, only
    used to keep them out of the number comparison.
    """
    id: str
    side: str
    way: str
    account: str
    counterpart: str
    time: datetime
    day_only: bool
    utc: bool
    amount: str
    currency: str
    balance: str = None
    trade_no: str = None
    summary: str = ""
    source: tuple = None
    ends: tuple = ()
    wall: datetime = None


class Group(NamedTuple):
    """A pending same-pair group: `records` in time order and, per record
    index, the other rows its own ledger books at the same instant (`around`)
    and, on its day, under the other time basis (`apart`: an offset beside a
    plain wall clock, whose order against it cannot be told)."""
    records: tuple
    around: Mapping[int, tuple] = {}
    apart: Mapping[int, tuple] = {}


def _show(value):
    text = str(value)
    if len(text) > _VALUE_CHARS:
        return json.dumps(text[:_VALUE_CHARS], ensure_ascii=False) + f"…共{len(text)}字"
    return json.dumps(text, ensure_ascii=False)


def _when(record):
    if record.day_only:
        return f"{record.time.date().isoformat()}（仅日期）"
    return record.time.strftime("%Y-%m-%d %H:%M:%S") + ("（UTC）" if record.utc else "")


def _fit(head, parts, tail, limit):
    """head + whole parts + tail(dropped) within limit; parts past MAX_ITEMS are dropped whole."""
    shown = min(len(parts), MAX_ITEMS)
    while True:
        text = head + "".join(parts[:shown]) + tail(len(parts) - shown)
        if len(text) <= limit or shown == 0:
            break
        shown -= 1
    text, cut = render(text, limit)
    return text, cut or shown < len(parts), shown


def _line(record):
    """One record in a list: when, which way, amount, balance, serial and summary as written."""
    return (f"{_when(record)} {_WAY[record.way]}{record.amount}{record.currency}"
            + (f" 余额{record.balance}" if record.balance is not None else "")
            + (f" 流水号{_show(record.trade_no)}" if record.trade_no else "")
            + (f" 摘要{_show(record.summary)}" if record.summary else ""))


def _instant(record):
    return (record.utc, record.time.date()) if record.day_only else (record.utc, record.time.replace(microsecond=0))


def _tie(records, index):
    """Where records of one ledger share an instant (a day, for dates only), their numbers follow the original's
    positions; say so, naming the nearest earlier one."""
    own = records[index]
    for earlier in range(index - 1, -1, -1):
        other = records[earlier]
        if _instant(other) != _instant(own) or other.day_only != own.day_only:
            if other.time < own.time:
                break
            continue
        if other.account == own.account:
            return f"（与#{earlier + 1}同{'日' if own.day_only else '刻'}，按原件位置排在后）"
    return ""


def group_list(group):
    """The group's records in time order, numbered, each with its own ledger's reading."""
    records = group.records
    sides = Counter(record.side for record in records)
    accounts = {}
    for record in records:
        accounts.setdefault(record.side, {}).setdefault(record.account, None)
    head = (f"待判组{len(records)}笔：" + "，".join(
        f"{_SIDE[side]}{'、'.join(_show(account) for account in accounts[side])}{sides[side]}笔"
        for side in ("payer", "payee", None) if sides[side])
        + ("（时间有带时区与不带时区两种，编号不代表两种之间的先后）" if len({item.utc for item in records}) > 1 else "")
        + "。")
    several = {side for side, found in accounts.items() if len(found) > 1}
    parts = [f"{'；' if index else ''}#{index + 1}{_SIDE[record.side]}"
             + (_show(record.account) if record.side in several else "")
             + f" {_line(record)}{_tie(records, index)}"
             for index, record in enumerate(records)]
    text, cut, shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}笔未列）" if dropped else ""), LIST)
    numbers = {"records": len(records), "payer_records": sides["payer"], "payee_records": sides["payee"],
               "other_records": sides[None], "day_only": sum(record.day_only for record in records),
               "listed": shown}
    return Finding(text, numbers, tuple(record.source for record in records[:shown] if record.source), cut)


def _written(record):
    """The time an offset row writes before it is read as UTC, so it can be set beside a plain wall clock."""
    if record.wall is None or not record.utc or record.day_only:
        return ""
    return f"（原件写{record.wall.strftime('%Y-%m-%d %H:%M:%S')}）"


def _record(group, number):
    if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= len(group.records):
        raise ArgumentError(f"记录号须是 1 到 {len(group.records)} 之间的整数（见组内清单的 #号）。")
    return number - 1


def same_time(group, record):
    """Every other row the record's own ledger books at its instant (its day, when it has only a date), and the
    rows of its day under the other time basis, whose order against it cannot be told."""
    index = _record(group, record)
    own = group.records[index]
    members = {item.id: number for number, item in enumerate(group.records, 1)}
    around, apart = group.around.get(index, ()), group.apart.get(index, ())
    inside = [members[item.id] for item in around if item.id in members]
    outside = [item for item in around if item.id not in members]
    alike = [item for item in outside if item.amount == own.amount and item.currency == own.currency
             and item.way == own.way]
    others = [item for item in outside if item not in alike]
    span = "同一天" if own.day_only else "同一时刻（含只写日期的同日行）"
    head = (f"#{record}（{_SIDE[own.side]}，{_when(own)}{_written(own) if apart else ''}）本账本{span}另有{len(around)}笔"
            + (f"：组内{'、'.join(f'#{number}' for number in inside)}" if inside else "")
            + (f"；同日另有{len(apart)}笔时间基准不同（{'不带' if own.utc else '带'}时区），先后不可比" if apart else ""))
    listed = ([("组外同额同向", item) for item in alike] + [("组外其它", item) for item in others]
              + [("基准不同" + ("、组内#" + str(members[item.id]) if item.id in members else ""), item)
                 for item in apart])
    parts = [f"；{kind} {_line(item)}" + (_written(item) if kind.startswith("基准不同") else "")
             for kind, item in listed]
    text, cut, shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}笔未列）" if dropped else ""), LIST)
    numbers = {"same_instant": len(around), "in_group": len(inside), "outside_same_amount": len(alike),
               "outside_other": len(others), "other_basis": len(apart), "day_only": int(own.day_only)}
    cited = tuple(item.source for item in (own, *(item for _kind, item in listed[:shown])) if item.source)
    return Finding(text, numbers, cited, cut)


def _fold(value):
    return unicodedata.normalize("NFKC", value or "").strip().upper()


_DATED = re.compile(r"((?:19|20)[0-9]{2})[-./]?([0-9]{1,2})[-./]?([0-9]{1,2})"
                    r"(?:[-.T]?([0-9]{2})(?:[-.]?([0-9]{2}))?(?:[-.]?([0-9]{2}))?)?")
_MONTHLY = re.compile(r"((?:19|20)[0-9]{2})[-./]?([0-9]{1,2})")
_DAY_FIRST = re.compile(r"([0-9]{1,2})[-./]([0-9]{1,2})[-./]((?:19|20)[0-9]{2})")
_MONEY = re.compile(r"[0-9]+\.[0-9]{1,2}")
_JOINS = str.maketrans("", "", "-_. /")


def _is_date(token):
    """A calendar date, written 20260101, 2026-01-01, 2026.1.1, 2026/01/01, 31-12-2026 or 12-31-2026, maybe
    followed (directly, after a T, - or .) by hh, mm and ss; or a year and month, 202601 or 2026-01."""
    marked = any(mark in token for mark in "-./")
    readings = []
    if (found := _DATED.fullmatch(token)) is not None:
        year, month, day, *clock = found.groups()
        readings.append(([int(year), int(month), int(day), *(int(part) for part in clock if part is not None)],
                         len(month) == 2 and len(day) == 2))
    if (found := _MONTHLY.fullmatch(token)) is not None:
        year, month = found.groups()
        readings.append(([int(year), int(month), 1], len(month) == 2))
    if marked and (found := _DAY_FIRST.fullmatch(token)) is not None:
        first, second, year = found.groups()
        readings += [([int(year), int(second), int(first)], True), ([int(year), int(first), int(second)], True)]
    for parts, bare in readings:
        if marked or bare:
            try:
                datetime(*parts)
            except ValueError:
                continue
            return True
    return False


_COMPACT = re.compile(r"[0-9]{8}(?:[-.][0-9]+)+")


def _bare(token):
    """A date-like number that may as well be a serial: digits only (a T may join a date and its time), or a
    compact eight-digit date followed by - or . and digits (an order number of the date and a count)."""
    return token.replace("T", "").isdigit() or bool(_COMPACT.fullmatch(token))


def _usable(serial):
    """A serial worth comparing: not blank, a placeholder or one repeated character."""
    return bool(serial) and serial not in _PLACEHOLDERS and len(set(serial)) > 1


def _tokens(record, ends, amounts):
    """The numbers a record writes: its serial when it is usable and long enough, and each long usable token of its
    summary that is no date or time, no amount and no endpoint account (compared without separators). Dates
    written as bare digits in the summary are returned apart: such a string may be a serial starting with a date.
    Every other date-like summary token is returned too, marked not listable, to meet the other side's serial."""
    found, dated = {}, {}
    serial = _fold(record.trade_no)
    if _usable(serial) and len(serial) >= _MIN_TOKEN:
        found[serial] = "流水号"
    for token in _TOKEN.findall(_fold(record.summary)):
        if (len(token) >= _MIN_TOKEN and any(char.isdigit() for char in token) and _usable(token)
                and not _MONEY.fullmatch(token) and token not in amounts and token.translate(_JOINS) not in ends):
            if not _is_date(token):
                found.setdefault(token, "摘要")
            else:
                dated[token] = dated.get(token, False) or _bare(token)
    return found, dated


def _shape(token):
    """A lettered number's shape: its letter prefix and length. Bare digits have none: two banks' serials of one
    length are no pair."""
    digit = next((index for index, char in enumerate(token) if char.isdigit()), len(token))
    return (token[:digit], len(token)) if any(char.isalpha() for char in token[:digit]) else None


def compare_numbers(group, record, other):
    """The serials and summary numbers two records write: shared, same shape but different, one side only."""
    first, second = _record(group, record), _record(group, other)
    if first == second:
        raise ArgumentError("record 与 other 须是两条不同的记录。")
    left, right = group.records[first], group.records[second]
    ends = {_fold(value).translate(_JOINS) for item in (left, right) for value in item.ends if value}
    amounts = {text for item in (left, right) if item.amount
               for text in (item.amount, item.amount.rstrip("0").rstrip("."), item.amount.split(".")[0])}
    (ours, our_dates), (theirs, their_dates) = _tokens(left, ends, amounts), _tokens(right, ends, amounts)
    shared = sorted(set(ours) & set(theirs))
    # A date-like string both write, read as a date on at least one side (a serial may start with a date).
    # Listed when either side reads it as a serial or a dated number; two plain dates alike are no news.
    dated = sorted(token for token in ((set(ours) | set(our_dates)) & (set(theirs) | set(their_dates))) - set(shared)
                   if token in ours or token in theirs or our_dates.get(token) or their_dates.get(token))
    kinds = {token: f"{ours.get(token, '摘要')}／{theirs.get(token, '摘要')}" for token in dated}
    ours = {token: kind for token, kind in ours.items() if token not in dated}
    theirs = {token: kind for token, kind in theirs.items() if token not in dated}
    waiting = {}
    for token in sorted(theirs):
        if token not in ours and _shape(token) is not None:
            waiting.setdefault(_shape(token), []).append(token)
    differ = []
    for token in sorted(ours):
        if token not in theirs and waiting.get(_shape(token)):
            differ.append((token, waiting[_shape(token)].pop(0)))
    paired = {token for pair in differ for token in pair}
    only_left = sorted(token for token in ours if token not in theirs and token not in paired)
    only_right = sorted(token for token in theirs if token not in ours and token not in paired)
    serials = [_fold(item.trade_no) for item in (left, right)]
    usable = [_usable(serial) for serial in serials]
    short = "（短号，不计为共同号码）" if all(usable) and min(map(len, serials)) < _MIN_TOKEN else ""
    serial = ("两条都没有可比的流水号" if not any(usable) else
              f"仅#{record if usable[0] else other}有可比的流水号" if not all(usable) else
              "流水号相同" + short if serials[0] == serials[1] else "流水号不同")
    head = f"#{record}与#{other}号码比对：{serial}；"
    parts = ([f"共同号码{len(shared)}个：" + "、".join(f"{_show(token)}（{ours[token]}／{theirs[token]}）"
                                                    for token in shared)] if shared else ["没有共同号码"])
    if dated:
        parts.append(f"；形似日期的相同数字串{len(dated)}个（可能是日期，也可能是以日期开头的号码）："
                     + "、".join(f"{_show(token)}（{kinds[token]}）" for token in dated))
    parts += [f"；同前缀同长不同值：{_show(a)}（#{record}{ours[a]}）／{_show(b)}（#{other}{theirs[b]}）"
              for a, b in differ]
    parts += [f"；仅#{record}有{_show(token)}（{ours[token]}）" for token in only_left]
    parts += [f"；仅#{other}有{_show(token)}（{theirs[token]}）" for token in only_right]
    text, cut, _shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}项未列）" if dropped else ""), SHORT)
    numbers = {"shared": len(shared), "same_shape_differ": len(differ), "only_record": len(only_left),
               "only_other": len(only_right), "shared_datelike": len(dated),
               "serial": serial}
    return Finding(text, numbers, tuple(item.source for item in (left, right) if item.source), cut)


class ArgumentError(ValueError):
    """A tool call whose target cannot be read; the message says what to send instead, in one line."""


# --- reading a bound group from the case -----------------------------------

_BOUND = {"case_id": int, "group_key": str, "member_ids": list, "analysis_revision": str, "policy": str}

_ROW_SQL = """select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,f.balance,
        f.trade_time,f.trade_time_utc,f.summary,f.trade_no,
        f.raw_payer_account,f.raw_payee_account,f.raw_self_account,f.payer_card,f.payee_card,f.self_card
    from effective_flows f where f.case_id=? and f.id in (select unnest(?::bigint[]))"""

_AROUND_SQL = """select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,f.balance,
        f.trade_time,f.trade_time_utc,f.summary,f.trade_no,
        f.raw_payer_account,f.raw_payee_account,f.raw_self_account,f.payer_card,f.payee_card,f.self_card
    from effective_flows f where f.case_id=? and f.self_account=?
      and (cast(coalesce(f.trade_time_utc,f.trade_time) as date) = ? or cast(f.trade_time as date) = ?)"""

_SOURCE_SQL = """select fs.flow_id,fs.source_id,fs.source_row
    from flow_sources fs
    join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
    join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
    left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
    where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition<>'removed'
    qualify row_number() over (partition by fs.flow_id order by
        (session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no)=1"""

_ENDS = ("payer_account", "payee_account", "self_account", "raw_payer_account", "raw_payee_account",
         "raw_self_account", "payer_card", "payee_card", "self_card")


def _money(value):
    return None if value is None else format(value, "f")


def _records(case_id, rows, ends_of):
    from ... import db, time_precision

    ids = [int(row["id"]) for row in rows]
    sources = {int(row["flow_id"]): (str(row["source_id"]), int(row["source_row"]))
               for row in db.q_raw(_SOURCE_SQL, [case_id, ids])} if ids else {}
    dated = time_precision.day_only(case_id, {str(row["id"]): row["trade_time"] for row in rows
                                              if row["trade_time_utc"] is None and row["trade_time"] is not None})
    found = []
    for row in rows:
        own = row["self_account"]
        side = "payer" if own == row["payer_account"] else "payee" if own == row["payee_account"] else None
        utc = row["trade_time_utc"] is not None
        found.append(Record(
            id=str(row["id"]), side=side,
            way="out" if side == "payer" else "in" if side == "payee" else None,
            account=own or "", counterpart=(row["payee_account"] if side == "payer" else row["payer_account"]) or "",
            time=row["trade_time_utc"] if utc else row["trade_time"], day_only=str(row["id"]) in dated, utc=utc,
            amount=_money(row["amount"]), currency=row["currency"] or "", balance=_money(row["balance"]),
            trade_no=row["trade_no"] or None, summary=row["summary"] or "",
            source=sources.get(int(row["id"])), ends=tuple(row.get(column) or "" for column in ends_of),
            wall=row["trade_time"] or row["trade_time_utc"]))
    return found


def _order(record):
    return record.time, record.source or ("", 0), record.id


def load(case_id, member_ids):
    """The group of these stored records, with each record's same-instant rows in its own ledger."""
    from ... import db

    rows = db.q_raw(_ROW_SQL, [case_id, sorted(int(item) for item in member_ids)])
    if len(rows) != len(set(member_ids)) or any(row["trade_time"] is None and row["trade_time_utc"] is None
                                               for row in rows):
        raise Unavailable("stale")
    records = sorted(_records(case_id, rows, _ENDS), key=_order)
    around, apart, read = {}, {}, {}
    for index, own in enumerate(records):
        key = (own.account, own.time.date(), own.wall.date())
        if key not in read:
            read[key] = _records(case_id, db.q_raw(_AROUND_SQL, [case_id, *key]), _ENDS)
        ledger = [item for item in read[key] if item.id != own.id]
        around[index] = tuple(sorted(
            (item for item in ledger if item.utc == own.utc and (
                own.day_only or item.day_only or item.time.replace(microsecond=0) == own.time.replace(microsecond=0))
             and (not (own.day_only or item.day_only) or item.time.date() == own.time.date())),
            key=_order))
        # The other basis: an offset beside a plain wall clock on the same written day.
        apart[index] = tuple(sorted((item for item in ledger if item.utc != own.utc
                                     and item.wall.date() == own.wall.date()), key=_order))
    return Group(tuple(records), around, apart)


def _read(binding):
    for name, kind in _BOUND.items():
        if not isinstance(binding.get(name), kind) or kind is int and isinstance(binding.get(name), bool):
            raise Unavailable("binding_invalid")
    members = binding["member_ids"]
    if not members or not all(isinstance(item, str) and item.isascii() and item.isdigit() for item in members):
        raise Unavailable("binding_invalid")
    from ... import mirror_pairs

    if mirror_pairs.group_key(members) != binding["group_key"]:
        raise Unavailable("binding_invalid")
    _current(binding)
    group = load(binding["case_id"], members)
    _current(binding)
    return group


def _current(binding):
    """The case's analysis and the pairing policy are still the ones the question was asked under."""
    from ... import mirror_pairs

    if (binding["policy"] != mirror_pairs.POLICY
            or _revision(binding["case_id"]) != binding["analysis_revision"]):
        raise Unavailable("stale")


# --- the two exits: the product's stepwise scheduler and the MCP tool list ---

_TARGETS = {"group_list": (), "same_time": ("record",), "compare_numbers": ("record", "other")}
DESCRIPTIONS = {
    "group_list": "列出待判组各笔记录（按时间编号 #1…）：哪个账本、时间、出入、金额、余额、流水号、摘要。",
    "same_time": "某条记录所在账本在同一时刻（只有日期的取同一天）另记的各笔：组内的、组外同额同向的、其它的。",
    "compare_numbers": "比对两条记录写的流水号和摘要里的号码（日期、金额、账号不算）：共同号码、同前缀同长不同值、只有一方有。",
}


def schema(name, records):
    """The MCP input schema of a tool for a group of `records` records: record numbers closed to 1..records."""
    numbers = list(range(1, records + 1))
    if name not in _TARGETS or len(numbers) < len(_TARGETS[name]):
        return None
    return {"type": "object", "additionalProperties": False, "required": list(_TARGETS[name]),
            "properties": {field: {"type": "integer", "enum": numbers} for field in _TARGETS[name]}}


def check(name, target, records):
    """The target as the tool reads it, or ArgumentError with one line saying what to send."""
    if name not in _TARGETS:
        raise ArgumentError(f"没有工具 {name}，可用：{'、'.join(_TARGETS)}。")
    fields = _TARGETS[name]
    if not isinstance(target, Mapping) or set(target) != set(fields):
        shown = "、".join(fields) or "（不带参数）"
        raise ArgumentError(f"{name} 的参数须正好是：{shown}。")
    found = {}
    for field in fields:
        value = target[field]
        if isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}", value):
            value = int(value)
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= records:
            raise ArgumentError(f"{field} 须是 1 到 {records} 之间的记录号（见组内清单的 #号）。")
        found[field] = value
    return found


_RUN = {"group_list": group_list, "same_time": same_time, "compare_numbers": compare_numbers}


def _run(name):
    def run(binding, target):
        group = _read(binding)
        return _RUN[name](group, **check(name, target, len(group.records)))
    return run


def _target_schema(name):
    """The target's JSON schema before a group's size is known; `schema` closes the record numbers per group."""
    return {"type": "object", "additionalProperties": False, "required": list(_TARGETS[name]),
            "properties": {field: {"type": "integer", "minimum": 1} for field in _TARGETS[name]}}


TOOLS = {name: Tool(SHORT if name == "compare_numbers" else LIST, _run(name), DESCRIPTIONS[name],
                    _target_schema(name)) for name in _TARGETS}


def _revision(case_id):
    """The case's current analysis revision, read only; a case gone or never analysed is a stale question."""
    from fastapi import HTTPException

    from ... import analysis_snapshot, db

    if not db.q_raw("select 1 from analysis_state where case_id=?", [case_id]):
        raise Unavailable("stale")
    try:
        return analysis_snapshot.revision(case_id)
    except HTTPException:
        raise Unavailable("stale") from None
