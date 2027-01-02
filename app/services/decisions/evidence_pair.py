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
from datetime import datetime, time
import json
import re
import unicodedata
from typing import Mapping, NamedTuple

from . import evidence, shown_text
from .evidence import Finding, Tool, Unavailable, render

# v3: rows of one ledger at one instant numbered in the order their sources state (or marked of unknown order).
# v4: each listed record carries its handle (@source.record) so the review may name it.
# v5: original cells of two records side by side, the other end's cells and ledger, and same-amount rows outside
# the group; a list the dossier already carries is no longer lent to the review (`REVIEW_TOOLS`).
# v6: a remark, a name or a file's name is shown only to a question that is about it, and then as quoted data
# (`shown_text`); an account or a serial is shown where it is one written number.
# v7: such a text that is one whole business word is written as that word (`shown_text.business`).
VERSION = "evidence-pair-v7"
LIST = 1_500
SHORT = 300
MAX_ITEMS = 12
_VALUE_CHARS = 32
# A number worth comparing: letters and digits, joined by - _ . only, with a
# digit, at least six long (shorter ones are per-row counters).
_TOKEN = re.compile(r"[0-9A-Z]+(?:[-_.][0-9A-Z]+)*")
_MIN_TOKEN = 6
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
    minute_only: bool = False
    # Where rows of the record's own ledger and currency share its instant among the rows read with it: "stated"
    # when their sources state the order they are listed in, "open" when not; "" when it shares none.
    tie: str = ""
    # How the review names the record: "@<source number>.<record number>" (`evidence.handle`).
    handle: str = ""
    member: str = None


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


def _number(value):
    """An account, a card or a serial as a model is shown it: one written number, never words and never one
    of the question's own options (`shown_text.about`)."""
    return _show(value) if shown_text.token(value, shown_text.options()) else shown_text.MARK


def _words(value, use):
    """A registered text (a remark, a name) as a model is shown it: quoted as data where the question being
    answered is about that use (`shown_text.about`), else only where it cannot carry words or is one whole business word."""
    if use in shown_text.evidence():
        return shown_text.as_data(value, options=shown_text.options(), limit=_VALUE_CHARS).text
    options = shown_text.options()
    seen = shown_text.business(value, shown_text.loose(value, options), options)
    return seen if seen == shown_text.MARK else _show(seen)


def _heading(value):
    """A heading cell as it is quoted: the statement's own text, never a sentence about the review."""
    return _show(shown_text.kept(value, shown_text.options())[0])


def _place(value):
    """A file's or a sheet's name: shown only where it cannot carry words."""
    return _show(value) if shown_text.loose(value, shown_text.options()) == str(value) else shown_text.MARK


def _span(record):
    """The time range the original actually writes, on the record's comparison clock."""
    stamp = record.time
    if record.day_only:
        return datetime.combine(stamp.date(), time.min), datetime.combine(stamp.date(), time.max)
    if record.minute_only:
        return stamp, stamp.replace(second=59, microsecond=999_999)
    return stamp, stamp if stamp.microsecond else stamp.replace(microsecond=999_999)


def _clock_text(stamp, minute_only):
    if minute_only:
        return stamp.isoformat(sep=" ", timespec="minutes") + "（仅分钟）"
    return stamp.isoformat(sep=" ")


def _when(record):
    if record.day_only:
        return f"{record.time.date().isoformat()}（仅日期）"
    return _clock_text(record.time, record.minute_only) + ("（UTC）" if record.utc else "")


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
    """One record in a list: its handle, when, which way, amount, balance, serial and summary as written."""
    return (f"{record.handle + ' ' if record.handle else ''}{_when(record)} {_WAY[record.way]}{record.amount}{record.currency}"
            + (f" 余额{record.balance}" if record.balance is not None else "")
            + (f" 流水号{_number(record.trade_no)}" if record.trade_no else "")
            + (f" 摘要{_words(record.summary, 'summary')}" if record.summary else ""))


_TIED = {"stated": "（同刻，原件写明先后）", "open": "（同刻，先后不定）", "": ""}


def _tied(record):
    """Whether the listed order of a row sharing its ledger's instant is the one its sources state."""
    return _TIED[record.tie]


def _instant(record):
    return record.utc, _span(record)


def _tie(records, index):
    """Where records of one ledger share an instant (a day, for dates only), say whether their sources state the
    order they are numbered in (`ordered`), naming the nearest earlier one."""
    own = records[index]
    for earlier in range(index - 1, -1, -1):
        other = records[earlier]
        if _instant(other) != _instant(own) or other.day_only != own.day_only:
            if other.time < own.time:
                break
            continue
        if other.account == own.account:
            precision = "日" if own.day_only else "一分钟" if own.minute_only else "刻"
            order = "原件写明在其后" if own.tie == "stated" and other.tie == "stated" else "先后不定"
            return f"（与#{earlier + 1}同{precision}，{order}）"
    return ""


def group_list(group):
    """The group's records in time order, numbered, each with its own ledger's reading."""
    records = group.records
    sides = Counter(record.side for record in records)
    accounts = {}
    for record in records:
        accounts.setdefault(record.side, {}).setdefault(record.account, None)
    head = (f"待判组{len(records)}笔：" + "，".join(
        f"{_SIDE[side]}{'、'.join(_number(account) for account in accounts[side])}{sides[side]}笔"
        for side in ("payer", "payee", None) if sides[side])
        + ("（时间有带时区与不带时区两种，编号不代表两种之间的先后）" if len({item.utc for item in records}) > 1 else "")
        + "。")
    several = {side for side, found in accounts.items() if len(found) > 1}
    parts = [f"{'；' if index else ''}#{index + 1}{_SIDE[record.side]}"
             + (_number(record.account) if record.side in several else "")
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
    return f"（原件写{_clock_text(record.wall, record.minute_only)}）"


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
    span = ("同一天" if own.day_only else "时间范围重叠（先后不定）" if own.minute_only or any(
        item.minute_only for item in around) else "同一时刻（含只写日期的同日行）")
    head = (f"#{record}（{_SIDE[own.side]}，{_when(own)}{_written(own) if apart else ''}）本账本{span}另有{len(around)}笔"
            + (f"：组内{'、'.join(f'#{number}' for number in inside)}" if inside else "")
            + (f"；同日另有{len(apart)}笔时间基准不同（{'不带' if own.utc else '带'}时区），先后不可比" if apart else ""))
    listed = ([("组外同额同向", item) for item in alike] + [("组外其它", item) for item in others]
              + [("基准不同" + ("、组内#" + str(members[item.id]) if item.id in members else ""), item)
                 for item in apart])
    parts = [f"；{kind} {_line(item)}" + (_written(item) if kind.startswith("基准不同") else _tied(item))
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
    from ..import_posting_overlap import is_placeholder
    return not is_placeholder(serial) and len(set(serial)) > 1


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

    def listed(token):
        # A number cut from a remark has a digit; a run of letters alone is a word and is not shown.
        return _number(token) if any(char.isdigit() for char in token) else shown_text.MARK

    parts = ([f"共同号码{len(shared)}个：" + "、".join(f"{listed(token)}（{ours[token]}／{theirs[token]}）"
                                                    for token in shared)] if shared else ["没有共同号码"])
    if dated:
        parts.append(f"；形似日期的相同数字串{len(dated)}个（可能是日期，也可能是以日期开头的号码）："
                     + "、".join(f"{listed(token)}（{kinds[token]}）" for token in dated))
    parts += [f"；同前缀同长不同值：{listed(a)}（#{record}{ours[a]}）／{listed(b)}（#{other}{theirs[b]}）"
              for a, b in differ]
    parts += [f"；仅#{record}有{listed(token)}（{ours[token]}）" for token in only_left]
    parts += [f"；仅#{other}有{listed(token)}（{theirs[token]}）" for token in only_right]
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

_SOURCE_SQL = """select fs.flow_id,fs.source_id,fs.source_row,r.member_path
    from flow_sources fs
    join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
    join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
    join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
    left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
    left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
    where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))
      and fs.disposition in ('imported','duplicate') and op.active is distinct from false
      and (r.disposition in ('imported','duplicate') {checked})
    qualify row_number() over (partition by fs.flow_id order by
        (session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no)=1"""

_ENDS = ("payer_account", "payee_account", "self_account", "raw_payer_account", "raw_payee_account",
         "raw_self_account", "payer_card", "payee_card", "self_card")


_PLACE_SQL = "select flow_id from flow_sources where case_id=? and source_id=? and source_row=?"


def at_place(case_id, place):
    """The stored record whose registered place is `place` (source_id, record_no), as `_SOURCE_SQL` resolves it."""
    from ... import db

    ids = [int(row["flow_id"]) for row in db.q_raw(_PLACE_SQL, [case_id, place[0], int(place[1])])]
    sources = _sources(case_id, ids)
    found = [flow for flow in ids if sources.get(flow, ())[:2] == tuple(place)]
    if len(found) != 1:
        raise Unavailable("stale")
    rows = db.q_raw(_ROW_SQL, [case_id, found])
    if len(rows) != 1:
        raise Unavailable("stale")
    return _records(case_id, rows, _ENDS)[0]


def named(case_id, binding, text, codes):
    """The record a handle names: one of the question's own by its code (`codes`: {code: record}), or one the
    review has seen ("@n.r", `binding["seen"]`). Anything else is sent back, never looked up."""
    if text in codes:
        return codes[text]
    place = evidence.place_of(case_id, text)
    if place is None:
        raise ArgumentError("所点名的记录不是本题记录代号或已见记录句柄。")
    if place not in binding.get("seen", frozenset()):
        raise ArgumentError("所点名的记录不在本次已见记录里：只能点名本题记录，或工具结果列出过的记录。")
    return at_place(case_id, place)


def _money(value):
    return None if value is None else format(value, "f")


def _sources(case_id, ids):
    from ... import db
    from .. import case_database
    if not ids:
        return {}
    with db.read_lock():
        try:
            links = case_database.reopened_links(case_id, ids)
        except case_database.SnapshotError as error:
            raise Unavailable("stale") from error
        checked = """or (fs.flow_id,r.source_id,r.record_no,r.member_path,r.source_row) in (
            select unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::bigint[]))""" if links else ""
        return {int(row["flow_id"]): (str(row["source_id"]), int(row["source_row"]), row["member_path"])
                for row in db.q_raw(_SOURCE_SQL.format(checked=checked), [case_id, ids, *zip(*links)])}


def _records(case_id, rows, ends_of):
    from ... import time_precision

    sources = _sources(case_id, [int(row["id"]) for row in rows])
    numbers = evidence.source_numbers(case_id) if rows else {}
    minutes = time_precision.whole_minutes(case_id, {row["id"]: row["trade_time"] for row in rows})
    dated = time_precision.day_only(case_id, {str(row["id"]): row["trade_time"] for row in rows
                                              if row["trade_time_utc"] is None and row["trade_time"] is not None})
    found = []
    for row in rows:
        own = row["self_account"]
        side = "payer" if own == row["payer_account"] else "payee" if own == row["payee_account"] else None
        utc = row["trade_time_utc"] is not None
        source = sources.get(int(row["id"]))
        found.append(Record(
            id=str(row["id"]), side=side,
            way="out" if side == "payer" else "in" if side == "payee" else None,
            account=own or "", counterpart=(row["payee_account"] if side == "payer" else row["payer_account"]) or "",
            time=row["trade_time_utc"] if utc else row["trade_time"], day_only=str(row["id"]) in dated, utc=utc,
            amount=_money(row["amount"]), currency=row["currency"] or "", balance=_money(row["balance"]),
            trade_no=row["trade_no"] or None, summary=row["summary"] or "",
            source=source[:2] if source else None, member=source[2] if source else None,
            ends=tuple(row.get(column) or "" for column in ends_of),
            wall=row["trade_time"] or row["trade_time_utc"], minute_only=row["id"] in minutes,
            handle=evidence.handle(numbers, source) if source else ""))
    return found


def _order(record):
    return record.time, record.source or ("", 0), record.id


def ordered(case_id, records):
    """The records in time order, each group of one ledger's rows at one instant in the order their sources
    state (``principal_ledger.source_order``, as ledger navigation orders them: never the import order of a file
    exported newest first), marked "stated"; a group no source orders keeps the original's positions, marked
    "open" (its order is unknown)."""
    from ... import event_resolution, principal_ledger

    found = sorted(records, key=_order)
    groups = {}
    for index, item in enumerate(found):
        groups.setdefault((item.account, item.currency, item.utc, item.time), []).append(index)
    tied = [indexes for indexes in groups.values() if len(indexes) > 1]
    if not tied:
        return tuple(found)
    metadata = event_resolution.ledger_metadata(case_id, sorted({int(found[i].id) for g in tied for i in g}))
    for indexes in tied:
        group = [found[index] for index in indexes]
        stated = principal_ledger.source_order([{"id": item.id} for item in group], metadata)
        if stated is None:
            placed = [item._replace(tie="open") for item in group]
        else:
            by_id = {item.id: item for item in group}
            placed = [by_id[row["id"]]._replace(tie="stated") for row in stated]
        for index, item in zip(indexes, placed):
            found[index] = item
    return tuple(found)


def load(case_id, member_ids, *, neighbours=True):
    """The group of these stored records, with each record's same-instant rows in its own ledger."""
    from ... import db

    rows = db.q_raw(_ROW_SQL, [case_id, sorted(int(item) for item in member_ids)])
    if len(rows) != len(set(member_ids)) or any(row["trade_time"] is None and row["trade_time_utc"] is None
                                               for row in rows):
        raise Unavailable("stale")
    records = ordered(case_id, _records(case_id, rows, _ENDS))
    if not neighbours:
        return Group(tuple(records))
    around, apart, read = {}, {}, {}
    for index, own in enumerate(records):
        key = (own.account, own.time.date(), own.wall.date())
        if key not in read:
            read[key] = ordered(case_id, _records(case_id, db.q_raw(_AROUND_SQL, [case_id, *key]), _ENDS))
        ledger = [item for item in read[key] if item.id != own.id]
        low, high = _span(own)
        around[index] = tuple(item for item in ledger if item.utc == own.utc
                              and _span(item)[0] <= high and low <= _span(item)[1])
        # The other basis: an offset beside a plain wall clock on the same written day.
        apart[index] = tuple(item for item in ledger if item.utc != own.utc
                             and item.wall.date() == own.wall.date())
    return Group(tuple(records), around, apart)


def originals(case_id, records, *, allow_document_header=False):
    """Reopen the selected journal rows, one verified read per source member.

    A tool's citation uses the journal ordinal. Only its registered physical
    row locates cells. For two-ended settlement records without an own-ledger
    scope, use the member's registered header for that row.
    """
    from .. import imports, trace_review
    from ..cases import ServiceError

    def value(row, index):
        # null is a physically missing cell, "" an explicitly empty one.
        return row[index]["value"] if index < len(row) and row[index]["present"] else None

    requested = {int(record.id): record.source for record in records}
    members, result = {}, {}
    for entry in trace_review._locators(case_id, requested, include_ledger=True):
        if (not entry["suffix"] or (not allow_document_header and not trace_review._citation_scope(entry))
                or requested[entry["flow_id"]] != (entry["source_id"], entry["record_no"])):
            return None
        members.setdefault((entry["source_id"], entry["member_path"]), []).append(entry)
    for (source_id, _), entries in members.items():
        first = entries[0]
        document, evidence = trace_review._original_layout(case_id, first)
        if allow_document_header:
            for item in entries:
                header = trace_review._physical_header(item, document)
                if not header:
                    return None
                item["header_scope"] = header
        positions = {n for item in entries for n in (int(item["header_scope"]), item["source_row"])}
        try:
            stream, _ = imports.get_source_file(case_id, source_id)
        except ServiceError as error:
            if error.status in (404, 409):
                return None
            raise
        rows = trace_review._original_cells(stream, first, document, evidence, positions, physical_presence=True)
        for item in entries:
            head = rows.get(int(item["header_scope"]))
            cells = rows.get(item["source_row"])
            if not head or not cells:
                return None
            raw = [[i + 1, value(head, i), value(cells, i)] for i in range(max(len(head), len(cells)))]
            result[item["flow_id"]] = (item, cells, raw)
    return result if result.keys() == requested.keys() else None


def _valid_id(value):
    return (isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value) is not None
            and int(value) < 2 ** 63)


def _read(binding, *, neighbours=True):
    if not isinstance(binding, Mapping):
        raise Unavailable("binding_invalid")
    for name, kind in _BOUND.items():
        if not isinstance(binding.get(name), kind) or kind is int and isinstance(binding.get(name), bool):
            raise Unavailable("binding_invalid")
    members = binding["member_ids"]
    if (not members or not all(_valid_id(item) for item in members) or len(set(members)) != len(members)
            or not 0 < binding["case_id"] < 2 ** 63):
        raise Unavailable("binding_invalid")
    from ... import mirror_pairs

    if mirror_pairs.group_key(members) != binding["group_key"]:
        raise Unavailable("binding_invalid")
    _current(binding)
    group = load(binding["case_id"], members, neighbours=neighbours)
    _current(binding)
    return group


def _current(binding):
    """The case's analysis and the pairing policy are still the ones the question was asked under."""
    from ... import mirror_pairs

    if (binding["policy"] != mirror_pairs.POLICY
            or _revision(binding["case_id"]) != binding["analysis_revision"]):
        raise Unavailable("stale")


def interval_closure(case_id, group, record, other):
    """Check W5 on both ledgers. Closure alone says nothing about whether these are the same payment."""
    from ... import balance_chain, mirror_pairs, mirror_relations

    left, right = (group.records[_record(group, number)] for number in (record, other))
    invalid = "请选择相互对应、同币种同金额的付方和收方账本记录。"
    if (not left.account or not right.account or left.account == right.account
            or {left.side, right.side} != {"payer", "payee"} or not left.currency or left.currency != right.currency
            or not left.amount or left.amount != right.amount):
        raise ArgumentError(invalid)
    account_claims = None
    if left.counterpart != right.account or right.counterpart != left.account:
        # A directory can give the very same raw endpoints separate source-local
        # IDs. Only the product's verified reciprocal relation permits this check.
        payer, payee = (left, right) if left.side == "payer" else (right, left)
        def written(item):
            fields = dict(zip(_ENDS, item.ends))
            return fields.get("raw_payer_account"), fields.get("raw_payee_account")
        books, account_claims = mirror_relations.ledger_claims(case_id)
        if written(payer) != written(payee) or books.get(written(payer)) != (payer.account, payee.account):
            raise ArgumentError(invalid)
    if not left.source or not right.source:
        raise Unavailable("source_unavailable")
    if left.utc != right.utc:
        return Finding(f"#{record}与#{other}时间基准不同，不能确定共同核对区间。", {},
                       (left.source, right.source), False)
    low, high = mirror_pairs.proof_window((_span(item), item.day_only) for item in (left, right))
    spans, ids, details = [], set(), []
    for number, item in ((record, left), (other, right)):
        offset = item.wall - item.time
        span = item.account, item.currency, mirror_pairs._clamped(low, offset), mirror_pairs._clamped(high, offset)
        spans.append(span)
        rows = balance_chain._span_rows(case_id, *span, whole=False)
        ids.update(rows)
        clocks = [row["trade_time"] for row in rows.values()]
        missing = sum(row["balance"] is None for row in rows.values())
        detail = f"#{number}账本窗内{sum(span[2] <= stamp <= span[3] for stamp in clocks)}笔"
        if not clocks or min(clocks) >= span[2] or max(clocks) <= span[3]:
            detail += "，缺窗前或窗后记录"
        if missing:
            detail += f"，含相邻记录有{missing}笔余额缺失"
        details.append(detail)
    sources = _sources(case_id, sorted(ids))
    if ids != sources.keys():
        raise Unavailable("source_unavailable")
    # Only a separately named three-day pair can explain a counterpart beyond
    # the normal clock tolerance. No stored fold or model choice is evidence.
    pair = (int(left.id), int(right.id))
    named = (abs(left.time - right.time) > mirror_pairs.TOLERANCE
             and abs(left.wall.date() - right.wall.date()) <= mirror_pairs.RULE_DAYS
             and mirror_pairs.named_three_day_pair(case_id, pair))
    closed = balance_chain.closed_by_time(case_id, spans, account_claims=account_claims,
                                          named_pairs=[pair] if named else None)
    summary = ("两侧余额链均闭合" if all(closed) else "两侧余额链均未证闭合" if not any(closed) else
               f"仅#{record if closed[0] else other}所在账本闭合，另一侧未证闭合")
    text = (f"#{record}与#{other}的核对区间内，{summary}。核对{left.currency}余额，"
            f"{low.isoformat(sep=' ')}至{high.isoformat(sep=' ')}{'（UTC）' if left.utc else ''}。"
            + "。".join(details) + "。")
    cited = tuple(dict.fromkeys((left.source, right.source, *(sources[key][:2] for key in sorted(ids)))))
    if len(cited) > MAX_ITEMS:
        text += f"另有{len(cited) - MAX_ITEMS}处引文未列。"
    text, cut = render(text, SHORT)
    return Finding(text, {"closed_ledgers": sum(closed)}, cited[:MAX_ITEMS], cut or len(cited) > MAX_ITEMS)


# --- the two exits: the product's stepwise scheduler and the MCP tool list ---

_TARGETS = {"group_list": (), "same_time": ("record",), "compare_numbers": ("record", "other"),
            "interval_closure": ("record", "other"), "compare_cells": ("record", "other"),
            "counterpart_cells": ("record",), "same_amount_rivals": ("record", "window")}
_WINDOWS = ("day", "3days", "7days", "10days")
# The tools a review reads the group dossier with: every one but the group's own list.
REVIEW_TOOLS = tuple(name for name in _TARGETS if name != "group_list")
DESCRIPTIONS = {
    "interval_closure": "选组内一付一收两条记录，核对该区间两侧同币种账本的余额链是否闭合。",
    "compare_cells": "回读两条记录的原件，按用途逐格比对：原样相同、同值异写、不同、不能比、仅一方有。",
    "counterpart_cells": "回读一条记录写对方的各格原值，并查对方在本案自己的账本里前后3天内同金额反向的记录。",
    "same_amount_rivals": "列出一条记录所在日期前后所选时间窗（同一天、前后2天、6天、9天）内本案各账本同币种同金额的记录，"
                          "标出本组已列的；列表可能不全，以计数为准。",
    "group_list": "列出待判组各笔记录（按时间编号 #1…）：哪个账本、时间、出入、金额、余额、流水号、摘要。",
    "same_time": "某条记录所在账本在同一时刻（只有日期的取同一天）另记的各笔：组内的、组外同额同向的、其它的。",
    "compare_numbers": "比对两条记录写的流水号和摘要里的号码（日期、金额、账号不算）：共同号码、同前缀同长不同值、只有一方有。",
}


_WINDOW = {"type": "string", "enum": list(_WINDOWS)}


def schema(name, records):
    """The MCP input schema of a tool for a group of `records` records: record numbers closed to 1..records."""
    numbers = list(range(1, records + 1))
    if name not in _TARGETS or len(numbers) < sum(field != "window" for field in _TARGETS[name]):
        return None
    return {"type": "object", "additionalProperties": False, "required": list(_TARGETS[name]),
            "properties": {field: dict(_WINDOW) if field == "window" else {"type": "integer", "enum": numbers}
                           for field in _TARGETS[name]}}


def check(name, target, records):
    """The target as the tool reads it, or ArgumentError with one line saying what to send."""
    if name not in _TARGETS:
        raise ArgumentError(f"没有这个工具，可用：{'、'.join(_TARGETS)}。")
    fields = _TARGETS[name]
    if not isinstance(target, Mapping) or set(target) != set(fields):
        shown = "、".join(fields) or "（不带参数）"
        raise ArgumentError(f"{name} 的参数须正好是：{shown}。")
    found = {}
    for field in fields:
        value = target[field]
        if field == "window":
            if value not in _WINDOWS:
                raise ArgumentError(f"window 须是 {'、'.join(_WINDOWS)} 之一。")
            found[field] = value
            continue
        if isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}", value):
            value = int(value)
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= records:
            raise ArgumentError(f"{field} 须是 1 到 {records} 之间的记录号（见组内清单的 #号）。")
        found[field] = value
    return found


def _name(index):
    """The record's code in the dossier and the final answer. The earlier tools' "#n" is Rn (`dossier` says so)."""
    return f"R{index + 1}"


def compare_cells(case_id, group, record, other):
    """Two records' original cells side by side, by registered use."""
    from . import evidence_dossier

    return evidence_dossier.compare_records(case_id, group.records, (_record(group, record), _record(group, other)),
                                            _name)


def counterpart_cells(case_id, group, record):
    """What one record's original writes about its other end, and the rows that end's own ledger books for it."""
    from . import evidence_trace

    index = _record(group, record)
    return evidence_trace.counterpart(case_id, group.records[index], _name(index))


def same_amount_rivals(case_id, group, record, window):
    """The case's rows of the record's currency and amount around its day; the group's own are marked."""
    from . import evidence_trace

    index = _record(group, record)
    shown = {item.id: f"本组{_name(number)}" for number, item in enumerate(group.records)}
    return evidence_trace.same_amount(case_id, group.records[index], _name(index), shown, window)


_RUN = {"group_list": group_list, "same_time": same_time, "compare_numbers": compare_numbers}
_ON_ORIGINALS = {"compare_cells": compare_cells, "counterpart_cells": counterpart_cells,
                 "same_amount_rivals": same_amount_rivals}


# The binding key that names the registered uses whose text the question is about (the memo form: summary,
# remark and the names). A question that names none is shown no text.
EVIDENCE_KEY = "evidence_text"


def evidence_uses(binding):
    """The uses a binding names under `EVIDENCE_KEY`, checked as a dossier checks them
    (`evidence_dossier.text_uses`): registered text uses only."""
    from .evidence_dossier import text_uses

    uses = binding.get(EVIDENCE_KEY, ()) if isinstance(binding, Mapping) else ()
    try:
        return text_uses(uses) if isinstance(uses, (list, tuple)) else text_uses(None)
    except ValueError:
        raise Unavailable("binding_invalid") from None


def option_codes(binding):
    """The codes a question's answer may name, as far as its binding tells them: one per record (R1…), which
    no shown cell may spell. The abstention is an answer word already (`shown_text`)."""
    members = binding.get("member_ids", ()) if isinstance(binding, Mapping) else ()
    return tuple(_name(index) for index in range(len(members) if isinstance(members, (list, tuple)) else 0))


def _run(name):
    def run(binding, target):
        with shown_text.about(evidence_uses(binding), option_codes(binding)):
            return read(binding, target)

    def read(binding, target):
        if name == "interval_closure":
            from ... import db
            with db.read_lock():
                group = _read(binding, neighbours=False)
                result = interval_closure(binding["case_id"], group, **check(name, target, len(group.records)))
                _current(binding)
                return result
        if name in _ON_ORIGINALS:
            group = _read(binding, neighbours=False)
            result = _ON_ORIGINALS[name](binding["case_id"], group, **check(name, target, len(group.records)))
            _current(binding)
            return result
        group = _read(binding)
        return _RUN[name](group, **check(name, target, len(group.records)))
    return run


def _target_schema(name):
    """The target's JSON schema before a group's size is known; `schema` closes the record numbers per group."""
    return {"type": "object", "additionalProperties": False, "required": list(_TARGETS[name]),
            "properties": {field: dict(_WINDOW) if field == "window" else {"type": "integer", "minimum": 1}
                           for field in _TARGETS[name]}}


TOOLS = {name: Tool(SHORT if name in ("compare_numbers", "interval_closure") else LIST, _run(name), DESCRIPTIONS[name],
                    _target_schema(name)) for name in _TARGETS}


# --- the question's dossier and what its final answer may name ---

DOSSIER = "pair-dossier-v2"
PROCEDURE = "pair-correspondence"


def competition(group, anchor):
    """The same-pair question's competing explanations, by rival code, with their fixed sentences: every other
    record of the group, two separate payments, and a same-amount row outside the group. The dossier lists
    exactly these and the program's check must enumerate exactly these: both call this function. `anchor` is
    the anchor's index in `group.records`."""
    side = group.records[anchor].side
    rivals = {f"row:{_name(index)}": (f"{_name(index)}与{_name(anchor)}同侧，它才与所选记录是同一笔"
                                      if item.side == side else f"{_name(index)}才与{_name(anchor)}是同一笔")
              for index, item in enumerate(group.records) if index != anchor}
    rivals["two:separate"] = "所选记录与锚点是两笔不同的收付"
    rivals["outside:rows"] = "本组之外另有同额记录才是对方"
    return rivals


def dossier(case_id, group, anchor, options, evidence=()):
    """(the dossier, its `evidence_dossier.Row`s) of a group read now. Codes R1… are the tools' record numbers.
    `evidence` names the registered uses whose text the question is about (none: no remark or name is shown);
    the anchor's names are compared with those of every record on the other side by the program."""
    from . import evidence_dossier

    records = group.records
    found = evidence_dossier.rows(case_id, records, [_name(index) for index in range(len(records))],
                                  [_SIDE[item.side] for item in records])
    side = records[anchor].side
    names = [(_name(anchor), _name(index)) for index, item in enumerate(records) if item.side != side]
    return (evidence_dossier.build(DOSSIER, {"锚点": _name(anchor), "编号": "工具返回中的#n即Rn"}, found,
                                   competition(group, anchor), options, evidence=evidence, names=names),
            found)


def inquiry(found, anchor, options, abstain):
    """The question's structured final answer: naming a record stands on it and the anchor, against every rival
    but that record itself. `anchor` is the anchor's code, `abstain` the option that leaves the group open."""
    from . import evidence_dossier
    from .investigate import VerdictSpec

    named = [code for code in options if code != abstain]
    # An over-budget question has no text and is never asked: only its codes are checked.
    sides = ({code: row["侧别"] for code, row in json.loads(found.text)["记录"].items()} if found.text
             else dict.fromkeys(found.refs))
    if anchor not in sides or any(code not in sides or code == anchor
                                  or found.text and sides[code] == sides[anchor] for code in named):
        raise ValueError("every option names a record of the dossier on the other side of the anchor")
    against = {code: tuple(rival for rival in found.rivals if rival != f"row:{code}") for code in named}
    spec = VerdictSpec(tuple(found.refs), found.rivals, {code: (anchor, code) for code in named}, abstain=(anchor,),
                       against={**against, abstain: ()}, procedure=PROCEDURE)
    return evidence_dossier.Inquiry(found, spec, ("compare_cells",))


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
