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


class Group(NamedTuple):
    """A pending same-pair group: `records` in time order and, per record
    index, the other rows its own ledger books at the same instant."""
    records: tuple
    around: Mapping[int, tuple] = {}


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
    """Where records share an instant (a day, for dates only), their numbers follow the original's positions; say so."""
    if index and _instant(records[index - 1]) == _instant(records[index]) and \
            records[index - 1].day_only == records[index].day_only:
        return f"（与#{index}同{'日' if records[index].day_only else '刻'}，按原件位置排在后）"
    return ""


def group_list(group):
    """The group's records in time order, numbered, each with its own ledger's reading."""
    records = group.records
    sides = Counter(record.side for record in records)
    accounts = {record.side: record.account for record in records}
    head = (f"待判组{len(records)}笔：" + "，".join(
        f"{_SIDE[side]}{_show(accounts[side])}{sides[side]}笔" for side in ("payer", "payee", None) if sides[side])
            + "。")
    parts = [f"{'；' if index else ''}#{index + 1}{_SIDE[record.side]} {_line(record)}{_tie(records, index)}"
             for index, record in enumerate(records)]
    text, cut, shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}笔未列）" if dropped else ""), LIST)
    numbers = {"records": len(records), "payer_records": sides["payer"], "payee_records": sides["payee"],
               "other_records": sides[None], "day_only": sum(record.day_only for record in records),
               "listed": shown}
    return Finding(text, numbers, tuple(record.source for record in records[:shown] if record.source), cut)


def _record(group, number):
    if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= len(group.records):
        raise ArgumentError(f"记录号须是 1 到 {len(group.records)} 之间的整数（见组内清单的 #号）。")
    return number - 1


def same_time(group, record):
    """Every other row the record's own ledger books at its instant (its day, when it has only a date)."""
    index = _record(group, record)
    own = group.records[index]
    members = {item.id: number for number, item in enumerate(group.records, 1)}
    around = group.around.get(index, ())
    inside = [members[item.id] for item in around if item.id in members]
    outside = [item for item in around if item.id not in members]
    alike = [item for item in outside if item.amount == own.amount and item.currency == own.currency
             and item.way == own.way]
    others = [item for item in outside if item not in alike]
    span = "同一天" if own.day_only else "同一时刻（含只写日期的同日行）"
    head = (f"#{record}（{_SIDE[own.side]}，{_when(own)}）本账本{span}另有{len(around)}笔"
            + (f"：组内{'、'.join(f'#{number}' for number in inside)}" if inside else "")
            + ("" if around else "。"))
    listed = [("同额同向", item) for item in alike] + [("其它", item) for item in others]
    parts = [f"；组外{kind} {_line(item)}" for kind, item in listed]
    if not inside and parts:
        parts[0] = "：" + parts[0][1:]
    text, cut, shown = _fit(head, parts, lambda dropped: ("。" if around else "")
                            + (f"（另{dropped}笔未列）" if dropped else ""), LIST)
    numbers = {"same_instant": len(around), "in_group": len(inside), "outside_same_amount": len(alike),
               "outside_other": len(others), "day_only": int(own.day_only)}
    cited = tuple(item.source for item in (own, *(item for _kind, item in listed[:shown])) if item.source)
    return Finding(text, numbers, cited, cut)


def _fold(value):
    return unicodedata.normalize("NFKC", value or "").strip().upper()


def _is_date(token):
    if len(token) != 8 or not token.isdigit() or token[:2] not in {"19", "20"}:
        return False
    try:
        datetime.strptime(token, "%Y%m%d")
    except ValueError:
        return False
    return True


def _tokens(record, ends):
    """The numbers a record writes: its serial, and each long token of its summary that is no date or end account."""
    found = {}
    serial = _fold(record.trade_no)
    if serial and serial not in _PLACEHOLDERS and len(set(serial)) > 1:
        found[serial] = "流水号"
    for token in _TOKEN.findall(_fold(record.summary)):
        if (len(token) >= _MIN_TOKEN and any(char.isdigit() for char in token) and not _is_date(token)
                and token not in ends):
            found.setdefault(token, "摘要")
    return found


def _shape(token):
    digit = next((index for index, char in enumerate(token) if char.isdigit()), len(token))
    return token[:digit], len(token)


def compare_numbers(group, record, other):
    """The serials and summary numbers two records write: shared, same shape but different, one side only."""
    first, second = _record(group, record), _record(group, other)
    if first == second:
        raise ArgumentError("record 与 other 须是两条不同的记录。")
    left, right = group.records[first], group.records[second]
    ends = {_fold(value) for item in (left, right) for value in item.ends if value}
    ours, theirs = _tokens(left, ends), _tokens(right, ends)
    shared = sorted(set(ours) & set(theirs))
    shapes = {}
    for token in theirs:
        shapes.setdefault(_shape(token), []).append(token)
    differ = sorted((token, match) for token in ours if token not in theirs
                    for match in sorted(shapes.get(_shape(token), ())) if match not in ours)
    paired = {token for pair in differ for token in pair}
    only_left = sorted(token for token in ours if token not in theirs and token not in paired)
    only_right = sorted(token for token in theirs if token not in ours and token not in paired)
    serials = (_fold(left.trade_no), _fold(right.trade_no))
    serial = ("两条都没有流水号" if not any(serials) else
              f"仅#{record if serials[0] else other}有流水号" if not all(serials) else
              "流水号相同" if serials[0] == serials[1] else "流水号不同")
    head = f"#{record}与#{other}号码比对：{serial}；"
    parts = ([f"共同号码{len(shared)}个：" + "、".join(f"{_show(token)}（{ours[token]}／{theirs[token]}）"
                                                    for token in shared)] if shared else ["没有共同号码"])
    parts += [f"；同形不同值：{_show(a)}（#{record}{ours[a]}）／{_show(b)}（#{other}{theirs[b]}）" for a, b in differ]
    parts += [f"；仅#{record}有{_show(token)}（{ours[token]}）" for token in only_left]
    parts += [f"；仅#{other}有{_show(token)}（{theirs[token]}）" for token in only_right]
    text, cut, _shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}项未列）" if dropped else ""), LIST)
    numbers = {"shared": len(shared), "same_shape_differ": len(differ), "only_record": len(only_left),
               "only_other": len(only_right), "serial": serial}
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
      and cast(coalesce(f.trade_time_utc,f.trade_time) as date) = ?"""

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
            source=sources.get(int(row["id"])), ends=tuple(row.get(column) or "" for column in ends_of)))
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
    around = {}
    days = {}
    for index, record in enumerate(records):
        days.setdefault((record.account, record.time.date()), []).append(index)
    for (account, day), indexes in sorted(days.items(), key=lambda item: (item[0][0], item[0][1])):
        ledger = _records(case_id, db.q_raw(_AROUND_SQL, [case_id, account, day]), _ENDS)
        for index in indexes:
            own = records[index]
            around[index] = tuple(sorted(
                (item for item in ledger if item.id != own.id and (
                    own.day_only or item.day_only or item.time.replace(microsecond=0) == own.time.replace(microsecond=0))
                 and item.utc == own.utc),
                key=_order))
    return Group(tuple(records), around)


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
    "compare_numbers": "比对两条记录写的流水号和摘要里的号码：共同号码、同形不同值、只有一方有。",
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


TOOLS = {name: Tool(LIST, _run(name), DESCRIPTIONS[name], _target_schema(name)) for name in _TARGETS}


def _revision(case_id):
    """The case's current analysis revision; a case gone is a stale question."""
    from fastapi import HTTPException

    from ... import analysis_snapshot

    try:
        return analysis_snapshot.revision(case_id)
    except HTTPException:
        raise Unavailable("stale") from None
