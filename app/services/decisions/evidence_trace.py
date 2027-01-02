"""Read-only evidence tools for the trace review steps (2+1, 资金追踪).

A trace question asks where money that arrived in an account went next. These
tools restate what the account's own ledger books after the arrival. A
balance recount compares recorded movements with changes in the displayed
balance; it never assigns any share of the arrival to a particular payment.

`window_outflows` lists the account's outflows from the arrival to the end of
a closed window, in the ledger's own time order, and counts the other
arrivals in between (they mix with the traced money). A row with only a date
on the arrival's day cannot be placed before or after it and is marked so.

Three tools look at records of the question: `record` is 0 for the arrival
and n for the n-th candidate outflow, the order of the question's options
(R1…Rk, `binding["record_ids"]`). `counterpart_cells` rereads the original
cells the record writes about its other end and counts the rows the other
end's own ledger books for it; `same_amount_rivals` lists the case's rows of
the same currency and amount around the record's day, whichever ledger books
them, and says which of them the question already shows; `compare_cells`
puts the original cells of two records side by side.
"""
from collections import Counter
from datetime import timedelta
from typing import Mapping, NamedTuple

from . import evidence, shown_text
from .evidence import Finding, Tool, Unavailable, render
from .evidence_pair import (MAX_ITEMS, ArgumentError, _ENDS, _fit, _heading, _line, _number, _place, _records,
                            _revision, _show, _span, _tied, _valid_id, _when, _written, evidence_uses, ordered)

# v5: rows of one ledger at one instant listed in the order their sources state (or marked of unknown order).
# v13: two records' original cells side by side; the other end's and same-amount lookups name the range they searched.
# v14: a remark, a name or a file's name is shown only to a question that is about it, and then as quoted data
# (`shown_text`); an account or a serial is shown where it is one written number.
# v15: such a text that is one whole business word is written as that word (`shown_text.business`), never cited.
VERSION = "evidence-trace-v15"
# How far from a record's written day the other end's own ledger is searched for its mirror row (calendar days
# either way). The tool shows, and the program's check of a written counterparty must use, this one horizon, so the
# model never reads "none found" where the check would find one (v4: was one day).
COUNTER_HORIZON = 3
LIST = 1_500
WINDOWS = {"day": ("当天", timedelta(days=0)), "3days": ("3天内", timedelta(days=2)),
           "7days": ("7天内", timedelta(days=6))}


_RAW = dict(zip(_ENDS, range(len(_ENDS))))


def _own_number(record):
    """The record's own account number as its original writes it. The ledger key (`account`) can be an internal
    identity key or, once accounts are joined, another number of the same holder: it selects rows, never shows."""
    return _raw(record, "raw_self_account") or record.account


def _other_number(record):
    """The other end's number as the record's original writes it (see `_own_number`)."""
    field = {"out": "raw_payee_account", "in": "raw_payer_account"}.get(record.way)
    return (_raw(record, field) if field else None) or record.counterpart


def _raw(record, field):
    index = _RAW[field]
    return record.ends[index] if len(record.ends) > index and record.ends[index] else None


class Ledger(NamedTuple):
    """The arrival and the rows of its own ledger in the widest window, in time order."""
    arrival: object
    rows: tuple


def _after(arrival, row):
    """Where a row on or after the arrival's written day stands against it: 'after', 'same' (same instant),
    'undated_arrival' or 'undated' (one of the two has only a date that day), 'other_basis' (an offset beside a
    plain wall clock: no order between them), or None (before it)."""
    if row.utc != arrival.utc:
        return "other_basis"
    if row.time.date() > arrival.time.date():
        return "after"
    if row.time.date() < arrival.time.date():
        return None
    if arrival.day_only:
        return "undated_arrival"
    if row.day_only:
        return "undated"
    low, high = _span(arrival)
    first, last = _span(row)
    if first <= high and low <= last:
        return "overlap" if arrival.minute_only or row.minute_only else "same"
    return "after" if first > high else None


def _day(row, arrival):
    """The day a row counts in the arrival's window: the calendar day the arrival's original writes. A row with an
    offset, beside an arrival with one, is moved to the arrival's offset first (two offsets write different days
    for one instant); any other row counts on the day it writes."""
    if row.utc and arrival.utc:
        from ...mirror_pairs import _clamped
        return _clamped(row.time, arrival.wall - arrival.time).date()
    return row.wall.date()


_MARK = {"after": "", "same": "（同一时刻，先后不定）", "stated_after": "（同一时刻，原件写明在到账之后）", "overlap": "（时间范围重叠，先后不定）", "undated_arrival": "（到账仅日期，先后不定）",
         "undated": "（仅日期，先后不定）", "other_basis": "（时间基准不同，先后不可比）"}


def _window(ledger, window):
    if not isinstance(window, str) or window not in WINDOWS:
        raise ArgumentError(f"window 须是 {'、'.join(WINDOWS)} 之一。")
    label, span = WINDOWS[window]
    arrival = ledger.arrival
    at = next((index for index, row in enumerate(ledger.rows) if row.id == arrival.id), None)
    placed = []
    for index, row in enumerate(ledger.rows):
        if row.id == arrival.id or not 0 <= (_day(row, arrival) - arrival.wall.date()).days <= span.days:
            continue
        where = _after(arrival, row)
        if where == "same" and row.tie == arrival.tie == "stated" and at is not None:
            # One instant whose sources state the order: the row stands where they put it.
            where = "stated_after" if index > at else None
        placed.append((row, where))
    return label, [(row, where) for row, where in placed if where is not None]


def window_outflows(ledger, window):
    """The ledger's outflows from the arrival to the window's end, and how many other arrivals fall between."""
    arrival = ledger.arrival
    label, placed = _window(ledger, window)
    out = [(row, where) for row, where in placed if row.way == "out"]
    arrivals = [(row, where) for row, where in placed if row.way == "in"]
    unordered = sum(1 for _row, where in arrivals if where not in ("after", "stated_after"))
    equal = sum(1 for row, _where in out if row.amount == arrival.amount and row.currency == arrival.currency)
    head = (f"{_number(_own_number(arrival))}于{_when(arrival)}{_written(arrival)}收{arrival.amount}{arrival.currency}"
            + (f"（来自{_number(_other_number(arrival))}）" if arrival.counterpart else "")
            + f"，{label}{'（按到账原件所写日期计）' if arrival.utc else ''}本账本同币种流出{len(out)}笔（其中与收入同额{equal}笔），其间另有收入{len(arrivals)}笔"
            + (f"（其中{unordered}笔与到账先后不定或不可比）" if unordered else ""))
    parts = [f"{'：' if index == 0 else '；'}{_line(row)}{_MARK[where] or _tied(row)}"
             + (f" 去向{_number(_other_number(row))}" if row.counterpart else "")
             for index, (row, where) in enumerate(out)]
    text, cut, shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}笔未列）" if dropped else ""), LIST)
    numbers = {"outflows": len(out), "equal_amount": equal, "other_arrivals": len(arrivals),
               "arrivals_order_unknown": unordered,
               "order_unknown": sum(1 for _row, where in placed if where in ("undated", "undated_arrival", "overlap")),
               "other_basis": sum(1 for _row, where in placed if where == "other_basis"),
               "same_instant": sum(1 for _row, where in placed if where == "same"),
               "stated_after": sum(1 for _row, where in placed if where == "stated_after"), "listed": shown}
    cited = tuple(row.source for row in (arrival, *(row for row, _where in out[:shown])) if row.source)
    return Finding(text, numbers, cited, cut)


def balance_recount(case_id, ledger, window):
    """Arithmetic on consecutive observations only. A source chain link is checked separately."""
    from ... import balance_chain
    from ...money import money_decimal, money_string

    label, placed = _window(ledger, window)
    arrival = ledger.arrival
    rows = [arrival, *(item for item, _ in placed)]  # in the ledger's order: its sources' where they state one
    if not arrival.account or not arrival.currency or not all(row.source for row in rows):
        raise Unavailable("source_unavailable")
    # A broad timestamp may overlap several more precise ones. Neither a tie nor
    # the physical order chosen for display establishes adjacency in time.
    mixed = any(row.utc != arrival.utc for row in rows)
    unordered, latest = set(), None
    for row in rows:
        low, high = _span(row)
        # Rows of one instant whose sources state their order are in that order: adjacent, not unordered.
        if latest and low <= latest[0] and not (row.tie == latest[2].tie == "stated" and row.time == latest[2].time):
            unordered.update((latest[1], row.id))
        if not latest or high > latest[0]:
            latest = high, row.id, row

    evidence = balance_chain.ledger_evidence(case_id, [row.id for row in rows])
    numbers = {"steps": len(placed), "matches": 0, "mismatches": 0, "unknown": 0, "chain_links": 0}
    parts = []
    for before, row in zip(rows, rows[1:]):
        if mixed or row.id in unordered or before.id in unordered:
            result = "时间基准不同，先后不定" if mixed else "时间范围重叠，先后不定"
        elif row.balance is None or before.balance is None:
            result = "余额缺失，无法复算"
        elif row.amount is None or row.way not in ("in", "out"):
            result = "金额或方向不明，无法复算"
        else:
            opening, change = money_decimal(before.balance), money_decimal(row.amount)
            expected = opening + change if row.way == "in" else opening - change
            match = expected == money_decimal(row.balance)
            numbers["matches" if match else "mismatches"] += 1
            first, last = (evidence.get(item.id, {}) for item in (before, row))
            # A second source can also support a flow. Only report a proven link when
            # the two positions we actually cite are in the same supporting member.
            linked = (match and before.member == row.member and before.source[0] == row.source[0]
                      and first.get("source_ids") == last.get("source_ids") == [row.source[0]]
                      and set(first.get("order_scopes", ())).intersection(last.get("order_scopes", ()))
                      and int(last["posting_order"]) == int(first["posting_order"]) + 1)
            if linked:
                numbers["chain_links"] += 1
            result = (f"{before.balance}{'+' if row.way == 'in' else '−'}{row.amount}={money_string(expected)}，"
                      + ("与记录相符" if match else f"与记录余额{row.balance}不符")
                      + ("，来源余额链相接" if linked else ""))
            parts.append(f"；{_when(row)} {result}")
            continue
        numbers["unknown"] += 1
        parts.append(f"；{_when(row)} {result}")
    head = (f"{label}本账{arrival.currency}相邻记录复算，{numbers['matches']}步相符，"
            f"{numbers['mismatches']}步不符，{numbers['unknown']}步无法确定。仅核账面变化。"
            f"到账{_when(arrival)}" + (f"后余额{arrival.balance}" if arrival.balance is not None else "余额缺失"))
    text, cut, shown = _fit(head, parts, lambda n: f"（另{n}步未列）" if n else "。", LIST)
    numbers["listed"] = shown
    return Finding(text, numbers, tuple(row.source for row in rows[:shown + 1]), cut)


# --- one record of the question: its other end and its same-amount rivals ---

# Fields a row's original writes about its other end. A two-ended table writes both ends on every row: the end
# opposite the record's own ledger is the other one.
_COUNTER_FIELDS = frozenset({"counter_account", "counter_card", "counter_name", "counter_bank", "counter_bank_name"})
_END_FIELDS = {"out": frozenset({"payee_account", "payee_name", "payee_card"}),
               "in": frozenset({"payer_account", "payer_name", "payer_card"})}
_LEDGER = {"own": "本账本", "counter": "对方账本", "other": "其它账本"}


class Question(NamedTuple):
    """The records a trace question shows, by tool number: 0 the arrival, n the n-th candidate outflow."""
    case_id: int
    records: tuple


def _cells(case_id, record):
    """The record's other-end cells as its original writes them: ((column, heading, value, uses), ...) with the
    uses each column was registered with, or None."""
    from .. import trace_review
    from .evidence_pair import originals

    found = originals(case_id, [record], allow_document_header=True)
    if not found:
        return None
    entry, _cells_read, raw = found[int(record.id)]
    _document, evidence = trace_review._original_layout(case_id, entry)
    wanted = _COUNTER_FIELDS | _END_FIELDS.get(record.way, frozenset())
    uses = {}
    for item in evidence:
        if item.get("header_row") == entry["header_scope"] and item.get("field") in wanted:
            uses.setdefault(int(item["column_index"]), []).append(item["field"])
    return entry, tuple((*raw[column - 1], tuple(uses[column])) for column in sorted(uses) if column <= len(raw))


def _cell(value, uses=()):
    """One original cell as the question may see it: a number of an account or card column as written, a
    name only where the question is about names (`shown_text.about`), one whole business word as that word, any other
    text as its marker."""
    if value is None or value == "":
        return "缺格" if value is None else "空"
    shown = shown_text.by_use(value, uses, evidence=shown_text.evidence(), options=shown_text.options())[0]
    word = shown_text.business(value, shown, shown_text.options())
    return _show(value) if shown == value else _show(word) if word != shown else shown


def _told(value, uses):
    """Whether the cell's own text is read. A business word `_cell` writes is a lead and does not count."""
    return value not in (None, "") and shown_text.by_use(
        value, uses, evidence=shown_text.evidence(), options=shown_text.options())[0] == value


def mirrors(case_id, record, days=COUNTER_HORIZON):
    """(rows the other end's own ledger has, or None when the other end is unknown; its rows of the record's
    currency and amount, the other way, within `days` of the record's written day). The program's check
    of a written counterparty must call this, with the default horizon: no window of its own."""
    from ... import db

    if not record.counterpart or not record.currency or record.amount is None:
        return None, ()
    found = db.q_raw(_ROW_SQL + """and f.self_account=? and f.currency=? and f.amount=cast(? as decimal(18,2))
        and abs(datediff('day', cast(coalesce(f.trade_time,f.trade_time_utc) as date), cast(? as date))) <= ?
        order by coalesce(f.trade_time,f.trade_time_utc),f.id limit ?""",
                     [case_id, record.counterpart, record.currency, record.amount, record.wall.date(), days,
                      _MOST_ROWS + 1])
    if len(found) > _MOST_ROWS:
        raise Unavailable("outside_limits")
    [count] = db.q_raw("select count(*) n from effective_flows where case_id=? and self_account=?",
                       [case_id, record.counterpart])
    opposite = {"out": "in", "in": "out"}.get(record.way)
    rows = [row for row in ordered(case_id, _records(case_id, found, _ENDS)) if row.way == opposite]
    return int(count["n"]), tuple(rows)


def _searched(own, days):
    """The range a lookup really read: finding nothing there says nothing about rows outside it."""
    from ...mirror_pairs import _clamped

    span = ""
    if days is not None:
        first, last = (_clamped(own.wall, timedelta(days=sign * days)).date() for sign in (-1, 1))
        span = f"，{first}至{last}"
    return (f"查询范围：本案已入账记录{span}。未入账、待核或未导入的记录不在内，"
            "未查到不等于没有")


def compare_cells(question, record, other):
    """Two records' original cells side by side, by registered use."""
    from . import evidence_dossier

    for number in (record, other):
        _pick(question, number)
    return evidence_dossier.compare_records(question.case_id, question.records, (record, other),
                                            lambda number: f"R{number}")


def counterpart_cells(question, record):
    """What the record's original writes about its other end, and the rows that end's own ledger books for it."""
    return counterpart(question.case_id, _pick(question, record), "到账" if record == 0 else f"R{record}")


def counterpart(case_id, own, name):
    """`counterpart_cells` of one stored record, named `name` in the text."""
    read = _cells(case_id, own)
    if read is None:
        raise Unavailable("source_unavailable")
    entry, cells = read
    ledger, mirrors_found = mirrors(case_id, own)
    head = (f"{name}（成员{_place(entry['member_path'])}原第{entry['source_row']}行，{_when(own)}{_WAY_TEXT[own.way]}{own.amount}{own.currency}）对端原格{len(cells)}列"
            + ("" if cells else "（原件没有对端列）"))
    parts = [f"{'：' if index == 0 else '；'}列{column}{_heading(heading) if heading is not None else '（无表头）'}={_cell(value, uses)}"
             for index, (column, heading, value, uses) in enumerate(cells)]
    if ledger is None:
        tail = "。对端账号未知，不能查对方账本"
    elif not ledger:
        tail = f"。本案没有对方{_number(_other_number(own))}自己的账本"
    else:
        tail = (f"。对方{_number(_other_number(own))}自己的账本有{ledger}笔记录，前后{COUNTER_HORIZON}天内同币种同金额反向{len(mirrors_found)}笔"
                + "".join(f"；{_line(item)}{_tied(item)}" for item in mirrors_found[:MAX_ITEMS]))
    # Without a known other end nothing was searched, so no range is named.
    note = "。" + (_searched(own, COUNTER_HORIZON if ledger else None) if ledger is not None else "未查询对方账本") + "。"
    text, cut = render(head + "".join(parts) + tail, LIST - len(note))
    text += note
    numbers = {"counter_columns": len(cells), "blank_cells": sum(value in (None, "") for _c, _h, value, _u in cells),
               "mirror_rows": len(mirrors_found)}
    if ledger is not None:
        numbers["counter_ledger_rows"] = ledger
    # The cells read are cited by column, a mirror row by its record. A cell shown as its marker was not
    # read: with none shown, the record itself is cited, which no check takes for a reread of its cells.
    cited = (tuple((*own.source, column) for column, _head, value, uses in cells if _told(value, uses))
             or (own.source,)) + tuple(item.source for item in mirrors_found[:MAX_ITEMS] if item.source)
    return Finding(text, numbers, cited, cut)


_SPANS = {"day": ("同一天", 0), "3days": ("前后2天内", 2), "7days": ("前后6天内", 6), "10days": ("前后9天内", 9)}


def same_amount_rivals(question, record, window):
    """The case's rows of the record's currency and amount within the window around its day, by ledger."""
    shown = {item.id: "本题到账" if number == 0 else f"本题R{number}" for number, item in enumerate(question.records)}
    return same_amount(question.case_id, _pick(question, record), "到账" if record == 0 else f"R{record}", shown,
                       window)


def same_amount(case_id, own, name, shown, window):
    """`same_amount_rivals` of one stored record; `shown` labels the rows the question already shows, by id."""
    from ... import db

    if not isinstance(window, str) or window not in _SPANS:
        raise ArgumentError(f"window 须是 {'、'.join(_SPANS)} 之一。")
    label, days = _SPANS[window]
    if not own.currency or own.amount is None:
        raise Unavailable("source_unavailable")
    found = db.q_raw(_ROW_SQL + """and f.currency=? and f.amount=cast(? as decimal(18,2)) and f.id<>?
        and abs(datediff('day', cast(coalesce(f.trade_time,f.trade_time_utc) as date), cast(? as date))) <= ?
        order by coalesce(f.trade_time,f.trade_time_utc),f.id limit ?""",
                     [case_id, own.currency, own.amount, int(own.id), own.wall.date(), days, _MOST_ROWS + 1])
    if len(found) > _MOST_ROWS:
        raise Unavailable("outside_limits")
    rows = ordered(case_id, _records(case_id, found, _ENDS))
    kind = lambda item: ("own" if item.account == own.account else "counter" if item.account == own.counterpart
                         else "other")
    counts = Counter(kind(item) for item in rows)
    inside = sum(item.id in shown for item in rows)
    head = (f"{name}（{_when(own)}{_WAY_TEXT[own.way]}{own.amount}{own.currency}）{label}本案另有同币种同金额{len(rows)}笔："
            + "，".join(f"{_LEDGER[key]}{counts[key]}笔" for key in _LEDGER)
            + f"；其中本题已列{inside}笔")
    parts = [f"；{_LEDGER[kind(item)]}"
             + (_number(_own_number(item)) if kind(item) == "other" else "")
             + (f"（{shown[item.id]}）" if item.id in shown else "")
             + f" {_line(item)}{_tied(item)}"
             + (f" 对方{_number(_other_number(item))}" if item.counterpart else "")
             for item in rows]
    note = _searched(own, days) + "。"
    text, cut, listed = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}笔未列）" if dropped else ""),
                             LIST - len(note))
    text += note
    numbers = {"rows": len(rows), "own_ledger": counts["own"], "counter_ledger": counts["counter"],
               "other_ledgers": counts["other"], "in_question": inside, "listed": listed}
    cited = tuple(item.source for item in (own, *rows[:listed]) if item.source)
    return Finding(text, numbers, cited, cut)


_WAY_TEXT = {"out": "出", "in": "收", None: "方向不明"}


def _pick(question, record):
    if type(record) is not int or not 0 <= record < len(question.records):
        raise ArgumentError(f"record 须是 0（到账）到 {len(question.records) - 1} 之间的整数（选项 R 后的数字）。")
    return question.records[record]


# --- the opening dossier ------------------------------------------------------

# v3 (after v1; v2 is the destination dossier below): a cell is listed as `_listed` shows it.
DOSSIER = "trace-dossier-v3"
_SHOWN_NOTE = f"与本题无关的文字格（摘要、备注、户名、文件名等）不展示，记作{shown_text.MARK}。"


def _listed(cells, options=(), asked=None):
    """A row's cells [column, heading, value] as a dossier lists them where each column's use is not known to
    the renderer: a heading as the statement writes it, less a sentence about the review; a value where it is
    one written number or cannot carry words, else the marker. The cell the question asks about (`asked`,
    its column) is the evidence itself and is listed as written, less such a sentence."""
    def seen(column, value):
        if not isinstance(value, str):
            return value
        return shown_text.kept(value, options)[0] if column == asked else shown_text.loose(value, options)

    return [[column, heading if heading is None else shown_text.kept(heading, options)[0], seen(column, value)]
            for column, heading, value in cells]


def competition(window):
    """The trace question's competing explanations, by rival code, with their fixed sentences: each candidate
    outflow other than the one answered, and a balance held before the arrival. The question window ends before
    the next arrival of the currency, so no other arrival mixes in. The dossier lists exactly these and the
    program's check enumerates exactly these: both call this function."""
    return _destination_rivals(len(window.material["全部候选出账"]))


def dossier(window, options):
    """The trace question's dossier from its verified window (`trace_route._read`): R0 the arrival, Rn the n-th
    candidate outflow (the options' numbers), each with its physical row and the cells as the original writes
    them; and the competition the program checks: each other candidate, and a balance held before the arrival."""
    material = window.material
    rows = [material["本笔入账"], *material["全部候选出账"]]
    if len(window.cited) != len(rows):
        raise ValueError("every row of the window cites its registered place")
    codes = (*options, *options.values())
    records = {f"R{index}": {"原行": row["原行"], "place": place, "cells": _listed(row["列号、表头、原值"], codes)}
               for index, (row, place) in enumerate(zip(rows, window.cited))}
    rivals = competition(window)
    head = {"原文展示": _SHOWN_NOTE, "成员": shown_text.loose(material["成员"], codes), "表头行": material["表头行"],
            "本笔入账": "R0", "全部候选出账": [f"R{index}" for index in range(1, len(rows))]}
    return evidence.dossier(DOSSIER, head, records, rivals, options)



DESTINATION_DOSSIER = "trace-dossier-v4"
DESTINATION_PROCEDURE = "trace-destination"


def _destination_rivals(count):
    rivals = {f"row:R{index}": f"R{index}的出账才是本笔的去向" for index in range(1, count + 1)}
    rivals["opening:balance"] = "出账由入账前已有的余额支付，不来自本笔"
    return rivals


def destination_dossier(question, options, evidence=()):
    """(the dossier, its rows) of a destination question: R0 the arrival, Rn the n-th candidate outflow, with
    each column's registered use. The competition is `competition`'s. `evidence` names the registered uses
    whose text the question is about (`evidence_dossier.build`): none by default."""
    from . import evidence_dossier

    codes = [f"R{number}" for number in range(len(question.records))]
    found = evidence_dossier.rows(question.case_id, question.records, codes, ["到账", *["候选出账"] * (len(codes) - 1)])
    return (evidence_dossier.build(DESTINATION_DOSSIER, {"本笔入账": "R0", "全部候选出账": codes[1:]}, found,
                                   _destination_rivals(len(codes) - 1), options, evidence=evidence), found)


def destination_inquiry(found, options, abstain):
    """The destination question's structured final answer. "Rn" stands on the arrival and that outflow, against
    every rival but itself; "ALL" on every row, against the earlier balance only (the outflows are the answer);
    an interval and an abstention exclude nothing."""
    from . import evidence_dossier
    from .investigate import VerdictSpec

    outflows = tuple(rival.removeprefix("row:") for rival in found.rivals if rival.startswith("row:"))
    requires, against = {}, {}
    for code in options:
        if code in outflows:
            requires[code] = ("R0", code)
            against[code] = tuple(rival for rival in found.rivals if rival != f"row:{code}")
        elif code == "ALL":
            requires[code], against[code] = ("R0", *outflows), ("opening:balance",)
        elif code == "RANGE":
            # The interval speaks for every candidate.
            requires[code], against[code] = ("R0", *outflows), ()
        elif code == abstain:
            against[code] = ()
        else:
            raise ValueError("a destination option names an outflow, all of them, an interval or the abstention")
    spec = VerdictSpec(tuple(found.refs), found.rivals, requires, abstain=("R0",), against=against,
                       procedure=DESTINATION_PROCEDURE)
    # `route_bounds` rereads every original of the window; one that could not compute the interval cites them too,
    # and then the program's own check of the answer, the same proof, holds nothing either. The other two show
    # the cells of the rows they name.
    return evidence_dossier.Inquiry(found, spec, ("route_bounds", "compare_cells", "counterpart_cells"))


# --- the counterparty question (path ①: is the one external number written on this row its other end?) -------

COUNTERPARTY_DOSSIER = "trace-counterparty-dossier-v2"
COUNTERPARTY_PROCEDURE = "trace-counterparty"
COUNTERPARTY_OPTIONS = {"YES": "标出的号码是这笔钱的对方", "NO": "标出的号码不是这笔钱的对方（属第三方，或与本笔无关）",
                        "DEFER": "证据不足，保留待核"}
_WAYS = {"in": "收入", "out": "支出"}


class CounterpartyRow(NamedTuple):
    """One row of a trace step held only by its unproven other end, as the counterparty question asks it. The
    program enumerated the external complete numbers its cells write; the question names one of them."""
    member: str
    header_row: int
    # The row as the original writes it: its physical line, registered place (source_id, record_no) and every
    # cell [column, heading, value], values untouched.
    line: int
    place: tuple
    cells: list
    # The place of the number asked about, as the program enumerated it (``counterparty_numbers.external_numbers``)
    # and as the question's binding names it: its column and its span [start, end) in that cell as written. The
    # dossier cuts the number from the cell itself; a cell such as a summary may write other digits too.
    candidate: int
    start: int
    end: int
    # The own account as the original writes it; the row's way ("in"/"out"), amount, currency and booking time
    # as written.
    own_number: object
    way: str
    amount: str
    currency: str
    time: str
    # Columns of the row's other external complete numbers. Always empty in 0.2.1, which asks only rows with
    # exactly one.
    others: tuple = ()


def counterparty_competition(row):
    """The counterparty question's competing explanations, by rival code, with their fixed sentences: the number
    is the own account or an alias of it, and (when a row writes more than one) another external number of the
    row is the other end. "A third party" is no rival: answering YES asserts it is not one, a judgment the
    calibration vouches for. The dossier lists exactly these and the program's check enumerates exactly these:
    both call this function."""
    rivals = {"own:self": "标出的号码其实是本方号码或本方别名"}
    rivals.update({f"number:N{index}": f"同一行列{column}的另一个外部号码才是对方"
                   for index, column in enumerate(row.others, 1)})
    return rivals


def _cell_code(column):
    return f"C{column}"


def _asked_text(row):
    """The number asked about, cut from its cell as the original writes it."""
    [value] = [value for column, _heading, value in row.cells if column == row.candidate] or [None]
    if not isinstance(value, str) or not 0 <= row.start < row.end <= len(value):
        raise ValueError("the number asked about is a span of its cell of the row")
    return value[row.start:row.end]


def counterparty_dossier(row, options=COUNTERPARTY_OPTIONS):
    """The counterparty question's dossier: the row's member, header row, physical line and every cell as written;
    the cell of the number asked about and the number cut from it; the own account as written; the row's way, amount, currency and time.
    Citations name cells ("C" and the column), each resolving to (source_id, record_no, column)."""
    asked = _asked_text(row)
    codes = (*options, *options.values())
    head = {"原文展示": (f"标出号码所在格（{_cell_code(row.candidate)}）的原文是本题的证据，照原样引用。" + shown_text.PREFACE
                     + f"其余文字格不展示，记作{shown_text.MARK}。"),
            "成员": shown_text.loose(row.member, codes), "表头行": row.header_row,
            "标出号码所在格": _cell_code(row.candidate), "标出的号码": asked,
            "本方账号原写法": shown_text.loose(row.own_number, codes) if isinstance(row.own_number, str)
            else row.own_number, "方向": _WAYS[row.way], "金额": row.amount, "币种": row.currency,
            "记账时刻": row.time, "引文写法": "C加列号，指本行该列的格"}
    found = evidence.dossier(COUNTERPARTY_DOSSIER, head, {"R0": {
        "原行": row.line, "place": row.place, "cells": _listed(row.cells, codes, asked=row.candidate)}},
                             counterparty_competition(row), options)
    return found._replace(refs={_cell_code(column): (*tuple(row.place), column)
                                for column, _heading, _value in row.cells})


def counterparty_spec(row, found):
    """What the final answer of a counterparty question may name (`investigate.VerdictSpec`): cells of the row;
    YES stands on the number's own cell and against every rival; NO and DEFER exclude nothing."""
    from .investigate import VerdictSpec

    cell = _cell_code(row.candidate)
    return VerdictSpec(tuple(found.refs), found.rivals, {"YES": (cell,)}, comment=True, abstain=(cell,),
                       against={"YES": found.rivals, "NO": (), "DEFER": ()}, procedure=COUNTERPARTY_PROCEDURE)


# --- where a number appears in the case (the counterparty question's named query) ---------------------------

# Searched: registered account and card fields (the whole number, as the identity vocabulary keys it), registered
# text fields containing it, and the issued-number cells the import stored (``source_number_cells``). Text columns
# no import mapped are not searched, and every result says so in these fixed words (frozen with the tool set).
NOT_SEARCHED = "未查：导入时未映射的文字列（如附言、用途、备注）。这个查询没找到，不算反证"
_PLACES_ACCOUNTS = (("raw_self_account", "本方账号", "own"), ("self_card", "本方卡号", "own"),
                    ("raw_payer_account", "付方账号", "end"), ("raw_payee_account", "收方账号", "end"),
                    ("payer_card", "付方卡号", "end"), ("payee_card", "收方卡号", "end"))
_PLACES_TEXT = (("summary", "摘要"), ("trade_no", "交易号"), ("channel", "渠道"))
# The groups by the role the number appears in, in the order the text gives them.
_PLACE_GROUPS = {"own": "作为本案某本账的本方", "end": "在对方账号或卡号列", "text": "在摘要、交易号、渠道等文字字段",
                 "cells": "在流水号、凭证号等编号类原格"}
# The SQL first sieve, as ``counterparty_numbers`` sieves holders: full-width letters and digits made narrow (as
# NFKC does), then letters and digits only; Python then decides on the NFKC spelling. Account and card columns
# pass any value with a character beyond ASCII (NFKC reads ① or Ⅱ as digits and letters; full-width ones are
# among them), so they need no narrowing in SQL. Text columns, where nearly every value has one, do not: they are
# narrowed, and only a value that writes a full-width letter or digit is (translating every row costs a large
# case seconds), so a spelling such as ① inside a summary is not found.
_NARROW = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_WIDE = "".join(chr(ord(character) + 0xFEE0) for character in _NARROW)
_NARROWED = (f"case when regexp_matches({{0}},'[{_WIDE[0]}-{_WIDE[9]}{_WIDE[10]}-{_WIDE[35]}{_WIDE[36]}-{_WIDE[61]}]')"
             f" then translate({{0}},'{_WIDE}','{_NARROW}') else coalesce({{0}},'') end")
_STRIP = f"regexp_replace({_NARROWED},'[^0-9A-Za-z]','','g')"
_SIEVE_TEXT = f"strpos({_STRIP},?)>0"
_SIEVE_ACCOUNT = ("(strpos(regexp_replace(coalesce({0},''),'[^0-9A-Za-z]','','g'),?)>0"
                  " or regexp_matches(coalesce({0},''),'[^\\x00-\\x7f]'))")
_PLACES_SQL = """with hit as (select f.id,{columns} from effective_flows f where f.case_id=? and ({where})),
    placed as (select hit.*,fs.source_id,fs.source_row record_no from hit
        join flow_sources fs on fs.case_id=? and fs.flow_id=hit.id
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
        left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
        where r.disposition in ('imported','duplicate') and op.active is distinct from false
        qualify row_number() over (partition by hit.id order by
            (session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no)=1)
    select * from placed order by source_id,record_no"""
_CELLS_SQL = """select c.source_id,r.record_no,c.heading,c.literal from source_number_cells c
    join import_records r on r.case_id=c.case_id and r.source_id=c.source_id and r.member_path=c.member_path
        and r.source_row=c.source_row
    left join import_source_operations op on op.case_id=c.case_id and op.source_id=c.source_id
    where c.case_id=? and strpos({literal},?)>0 and op.active is distinct from false
        and r.disposition in ('imported','duplicate')
    order by c.source_id,r.record_no,c.column_index"""


def _contains(text, key, *, aliases=()):
    """Whether `text` writes the whole number `key` (separators the identity vocabulary drops ignored), not as
    a part of a longer run of letters and digits."""
    from ... import account_keys
    from . import counterparty_numbers

    if not isinstance(text, str):
        return False
    # For numeric accounts the original spans decide both matches and
    # misses. Folding spaces again could attach an amount to a number.
    if key.isdigit() and len(key) >= account_keys.ACCOUNT_DIGITS:
        return any(found == key and not counterparty_numbers.multiple_accounts(text[start:end])
                   for start, end, _, found in counterparty_numbers.runs(text, identity_cards=False, own=aliases))
    plain = account_keys._DECORATION.sub("", account_keys._unwrapped(text))
    start = plain.find(key)
    while start >= 0:
        end = start + len(key)
        if not (start and plain[start - 1].isascii() and plain[start - 1].isalnum()) and not (
                end < len(plain) and plain[end].isascii() and plain[end].isalnum()):
            return True
        start = plain.find(key, start + 1)
    return False


def number_occurrences(case_id, number, *, aliases=(), bind_sources=False):
    """All registered places and their roles, before the tool's display limit.

    Bind sources conservatively without discarding possible occurrences.
    The bound lookup withholds spans disputed by the original row's aliases.
    """
    from ... import account_keys, db
    from . import counterparty_numbers

    key = account_keys.spelling_key(number)
    if key is None:
        raise Unavailable("binding_invalid")

    def account_cell(value):
        if account_keys.spelling_key(value) == key:
            return not (key.isdigit() and counterparty_numbers.multiple_accounts(value))
        # A complete span in a composite cell is a lookup location only.
        return key.isdigit() and len(key) >= account_keys.ACCOUNT_DIGITS and _contains(value, key, aliases=aliases)

    columns = [column for column, _label, _group in _PLACES_ACCOUNTS] + [column for column, _label in _PLACES_TEXT]
    where = " or ".join([_SIEVE_ACCOUNT.format("f." + column) for column, _label, _group in _PLACES_ACCOUNTS]
                        + [_SIEVE_TEXT.format("f." + column) for column, _label in _PLACES_TEXT])
    rows = db.q_raw(_PLACES_SQL.format(columns=", ".join(f"f.{column}" for column in columns), where=where),
                    [case_id, *[key] * len(columns), case_id])
    places = []
    check_extensions = bind_sources and key.isdigit() and counterparty_numbers._alias_prefix(key.lstrip("0"), aliases)
    for row in rows:
        here = (row["source_id"], int(row["record_no"]))
        if check_extensions and any(counterparty_numbers.disputed_spelling(row[column], key, aliases)
                                    for column in columns):
            places.append((here, "possible"))
        own = account_cell(row["raw_self_account"])
        for column, label, group in _PLACES_ACCOUNTS:
            if group == "end" and own:
                # A payer or payee side that is the own account is counted once, as the own side.
                continue
            if account_cell(row[column]):
                places.append(((*here, label), group))
        places += [((*here, label), "text") for column, label in _PLACES_TEXT
                   if _contains(row[column], key, aliases=aliases)]
    places += [((row["source_id"], int(row["record_no"]), row["heading"]), "cells")
               for row in db.q_raw(_CELLS_SQL.format(literal=_STRIP.format("c.literal")), [case_id, key])
               if _contains(row["literal"], key, aliases=aliases)
               or check_extensions and counterparty_numbers.disputed_spelling(row["literal"], key, aliases)]
    return places


def number_places(case_id, number, name="标出的号码", *, aliases=()):
    """Where `number` (as the original writes it, read by the program, never by the model) appears in the case,
    grouped by the role it appears in: as the own side of a ledger of the case, in an other-end account or card
    column (the whole number, keyed as the identity vocabulary keys it), in a registered text field and in a
    stored issued-number cell (containing it). Places are (source_id, record_no, column name); never a value."""
    places = number_occurrences(case_id, number, aliases=aliases)
    counts = Counter(group for _place, group in places)
    head = (f"{name}在本案出现{len(places)}处（{len({place[:2] for place, _group in places})}条记录）："
            + "，".join(f"{label}{counts[group]}处" for group, label in _PLACE_GROUPS.items()))
    ordered = [item for group in _PLACE_GROUPS for item in places if item[1] == group]
    lines = [f"；{_PLACE_GROUPS[group]}：来源{_number(source)}第{record}条{_heading(column)}"
             for (source, record, column), group in ordered]
    tail = "。" + NOT_SEARCHED + "。"
    text, cut, shown = _fit(head, lines, lambda n: f"；另{n}处未列" if n else "", LIST - len(tail))
    numbers = {"places": len(places), "records": len({place[:2] for place, _group in places}),
               **{f"as_{group}": counts[group] for group in _PLACE_GROUPS}, "listed": shown}
    return Finding(text + tail, numbers, tuple(place for place, _group in ordered[:shown]), cut)


# --- the counterparty question's tools (bound to one row and the place of the number asked about) -----------

_NAMES = {"us": "写的对方正是本方", "other": "写的对方是别人", "blank": "对方格为空或无法核定"}


def _asked_number(case_id, own, place):
    """(source entry, text) of the number asked about, reread from the row's original cell. The question is
    asked of a row writing exactly this one external number; a row that no longer does is stale."""
    from . import counterparty_numbers as numbers
    from .evidence_pair import originals

    listed = numbers.external_numbers(case_id, own)
    if listed is None:
        raise Unavailable("source_unavailable")
    if [(item.column, item.start, item.end) for item in listed] != [tuple(place)]:
        raise Unavailable("stale")
    column, start, end = place
    found = originals(case_id, [own], allow_document_header=True)
    if not found:
        raise Unavailable("source_unavailable")
    entry, _cells_read, raw = found[int(own.id)]
    return entry, raw[column - 1][2][start:end]


def counterparty_cells(case_id, own, place):
    """`counterpart_cells` for the counterparty question: the number asked about (its place `place` =
    (column, start, end) in the row's original cell, reread here, never bound by value) looked up as a ledger of
    the case; its rows of the record's currency and amount the other way within COUNTER_HORIZON, each read for
    what it writes as its own other end (``counterparty_numbers.names_us``: the check refuses on "other")."""
    from . import counterparty_numbers as numbers

    column = place[0]
    entry, text = _asked_number(case_id, own, place)
    where = f"本行（成员{_place(entry['member_path'])}原第{entry['source_row']}行）列{column}标出的号码"
    numbers_out = {"counter_ledger_absent": 0, "ledger_ambiguous": 0}
    try:
        ledger = numbers.ledger_key(case_id, text)
    except ValueError:
        ledger, numbers_out["ledger_ambiguous"] = None, 1
        body, rows = "：本案有不止一本账记在这个号码下，查不了对方账本", ()
    else:
        if ledger is None:
            numbers_out["counter_ledger_absent"] = 1
            body, rows = "：本案没有这个号码自己的账本（不查对应记录）", ()
    if ledger is not None:
        count, rows = mirrors(case_id, own._replace(counterpart=ledger))
        names = Counter(numbers.names_us(case_id, own, item) for item in rows)
        numbers_out.update({"counter_ledger_rows": count, "mirror_names_us": names["us"],
                            "mirror_names_other": names["other"], "mirror_names_blank": names["blank"]})
        body = (f"：本案有它自己的账本，共{count}笔记录；前后{COUNTER_HORIZON}天内同币种同金额反向{len(rows)}笔"
                + "".join(f"，其中{_NAMES[key]}{names[key]}笔" for key in _NAMES if rows))
        lines = [f"；{_line(item)}{_tied(item)}（{_NAMES[numbers.names_us(case_id, own, item)]}）" for item in rows]
    else:
        lines = []
    numbers_out["mirror_rows"] = len(rows)
    text_out, cut, shown = _fit(where + body, lines, lambda n: f"；另{n}笔未列" if n else "", LIST - 1)
    cited = ((*own.source, column),) + tuple(item.source for item in rows[:shown] if item.source)
    return Finding(text_out + "。", {**numbers_out, "listed": shown}, cited, cut)


_COUNTERPARTY_TARGETS = {"counterpart_cells": (), "same_amount_rivals": ("window",), "number_places": ()}
COUNTERPARTY_DESCRIPTIONS = {
    "counterpart_cells": f"查标出的号码在本案有没有自己的账本；有则列出前后{COUNTER_HORIZON}天内同币种同金额反向的记录，"
                         "并说明各笔写的对方是本方、别人还是无法核定。",
    "same_amount_rivals": "列出本行所在日期前后所选时间窗（同一天、前后2天、6天、9天）内，本案各账本同币种同金额的记录，"
                          "分本账本、对方账本、其它账本；列表至多12笔可能不全，以计数为准。",
    "number_places": "查标出的号码在本案登记字段和已登记编号格里以什么身份出现、在哪些位置；只给位置和计数。",
}


def _counterparty_question(binding):
    """The bound row and the place of its number, read under the bound revision."""
    from .evidence_pair import load

    if not isinstance(binding, Mapping):
        raise Unavailable("binding_invalid")
    case_id, revision, place = binding.get("case_id"), binding.get("analysis_revision"), binding.get("candidate")
    if (type(case_id) is not int or not 0 < case_id < 2 ** 63 or not isinstance(revision, str)
            or not _valid_id(binding.get("record_id")) or not isinstance(place, list) or len(place) != 3
            or not all(type(part) is int and part >= 0 for part in place) or place[0] < 1 or place[1] >= place[2]):
        raise Unavailable("binding_invalid")
    if _revision(case_id) != revision:
        raise Unavailable("stale")
    [own] = load(case_id, [binding["record_id"]], neighbours=False).records
    return own, tuple(place)


def _option_codes(binding):
    """The codes a trace question's answer may name, as far as its binding tells them: R0 for the arrival, one
    per candidate, and the two words for all of them and for a range. No shown cell may spell one."""
    ids = binding.get("record_ids", ()) if isinstance(binding, Mapping) else ()
    return ("ALL", "RANGE", *(f"R{number}" for number in range(len(ids) + 1 if isinstance(ids, list) else 1)))


def _counterparty_run(name):
    def run(binding, target):
        with shown_text.about(evidence_uses(binding), tuple(COUNTERPARTY_OPTIONS)):
            return read(binding, target)

    def read(binding, target):
        fields = _COUNTERPARTY_TARGETS[name]
        if not isinstance(target, Mapping) or set(target) != set(fields):
            raise ArgumentError(f"{name} 的参数须正好是：{'、'.join(fields) or '（不带参数）'}。")
        own, place = _counterparty_question(binding)
        case_id = binding["case_id"]
        if name == "counterpart_cells":
            result = counterparty_cells(case_id, own, place)
        elif name == "same_amount_rivals":
            # This lookup is lent for the same original number, even though its query only needs the amount.
            _asked_number(case_id, own, place)
            result = same_amount(case_id, own, "本行", {own.id: "本行"}, target["window"])
        else:
            from . import counterparty_numbers

            result = number_places(case_id, _asked_number(case_id, own, place)[1],
                                   aliases=counterparty_numbers.own_numbers(case_id, own))
        if _revision(case_id) != binding["analysis_revision"]:
            raise Unavailable("stale")
        return result
    return run


def _counterparty_schema(name):
    properties = {"window": {"type": "string", "enum": list(_SPANS)}} if name == "same_amount_rivals" else {}
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


# The counterparty question's evidence tools (the final-answer tool is lent beside them): bound to
# `binding["record_id"]` and `binding["candidate"]` = [column, start, end] of the number asked about.
COUNTERPARTY_TOOLS = {name: Tool(LIST, _counterparty_run(name), COUNTERPARTY_DESCRIPTIONS[name], _counterparty_schema(name))
                      for name in _COUNTERPARTY_TARGETS}

# --- reading a bound arrival from the case ----------------------------------

_ROW_SQL = """select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,f.balance,
        f.trade_time,f.trade_time_utc,f.summary,f.trade_no,
        f.raw_payer_account,f.raw_payee_account,f.raw_self_account,f.payer_card,f.payee_card,f.self_card
    from effective_flows f where f.case_id=? """

_MOST_ROWS = 2_000


def load(case_id, anchor_id):
    """The arrival and its own ledger's rows from its day to the widest window's end."""
    from ... import db

    found = db.q_raw(_ROW_SQL + "and f.id=?", [case_id, int(anchor_id)])
    if not found or found[0]["trade_time"] is None and found[0]["trade_time_utc"] is None:
        raise Unavailable("stale")
    arrival, = _records(case_id, found, _ENDS)
    if arrival.way != "in":
        raise Unavailable("not_an_arrival")
    # Two days either side: moved to the arrival's offset, a row of another offset can count up to two days
    # away from the day it writes.
    from ...mirror_pairs import _clamped
    first = _clamped(arrival.wall, -timedelta(days=2)).date()
    last = _clamped(arrival.wall, max(span for _label, span in WINDOWS.values()) + timedelta(days=2)).date()
    rows = db.q_raw(_ROW_SQL + f"""and f.self_account=? and f.currency=?
        and cast(coalesce(f.trade_time,f.trade_time_utc) as date) between ? and ?
        order by coalesce(f.trade_time,f.trade_time_utc),f.id limit {_MOST_ROWS + 1}""",
                    [case_id, arrival.account, arrival.currency, first, last])
    if len(rows) > _MOST_ROWS:
        raise Unavailable("outside_limits")
    rows = ordered(case_id, _records(case_id, rows, _ENDS))
    # The arrival as read with its ledger, so its place among rows at its instant is the one its sources state.
    return Ledger(next((row for row in rows if row.id == arrival.id), arrival), rows)


def _read(binding):
    if not isinstance(binding, Mapping):
        raise Unavailable("binding_invalid")
    case_id, anchor, revision = binding.get("case_id"), binding.get("anchor_id"), binding.get("analysis_revision")
    if (type(case_id) is not int or not 0 < case_id < 2 ** 63 or not _valid_id(anchor)
            or not isinstance(revision, str)):
        raise Unavailable("binding_invalid")
    if _revision(case_id) != revision:
        raise Unavailable("stale")
    found = load(case_id, anchor)
    if _revision(case_id) != revision:
        raise Unavailable("stale")
    return found


# --- the two exits -----------------------------------------------------------

_TARGETS = {"window_outflows": ("window",), "balance_recount": ("window",), "counterpart_cells": ("record",),
            "same_amount_rivals": ("record", "window"), "compare_cells": ("record", "other")}
DESCRIPTIONS = {"compare_cells": "回读两条记录（0为到账，n为选项Rn）的原件，按用途逐格比对：原样相同、同值异写、不同、不能比、仅一方有。",
                "balance_recount": "按本账同币种记录逐笔复算到账后的余额变化，说明相符、不符和无法确定的步骤，不分配本金。",
                "window_outflows": "列出收入到账后，本账本在所选时间窗（当天、3天内、7天内）里的各笔流出，"
                                   "并数出其间另有几笔收入；不计算金额。",
                "counterpart_cells": "回读一笔记录（0为到账，n为选项Rn）原件里写对方的各格原值，"
                                     f"并查对方在本案自己的账本里前后{COUNTER_HORIZON}天内同金额反向的记录。",
                "same_amount_rivals": "列出一笔记录（0为到账，n为选项Rn）所在日期前后所选时间窗（同一天、前后2天、6天、9天）内，本案各账本同币种同金额的记录，"
                                      "分本账本、对方账本、其它账本，并标出本题已列的；列表至多12笔可能不全，以计数为准。"}


def schema(name, records=None):
    """The target schema; with `records` (the arrival and its candidates), record numbers are closed to them."""
    if name not in _TARGETS:
        return None
    properties = {}
    for field in ("record", "other"):
        if field not in _TARGETS[name]:
            continue
        properties[field] = ({"type": "integer", "minimum": 0} if records is None
                             else {"type": "integer", "enum": list(range(records))})
    if "window" in _TARGETS[name]:
        properties["window"] = {"type": "string", "enum": list(_SPANS if name in _ON_QUESTION else WINDOWS)}
    return {"type": "object", "additionalProperties": False, "required": list(_TARGETS[name]),
            "properties": properties}


def check(name, target):
    if name not in _TARGETS:
        raise ArgumentError(f"没有这个工具，可用：{'、'.join(_TARGETS)}。")
    fields = _TARGETS[name]
    if not isinstance(target, Mapping) or set(target) != set(fields):
        raise ArgumentError(f"{name} 的参数须正好是：{'、'.join(fields)}。")
    windows = _SPANS if name in _ON_QUESTION else WINDOWS
    if "window" in fields and (not isinstance(target["window"], str) or target["window"] not in windows):
        raise ArgumentError(f"window 须是 {'、'.join(windows)} 之一。")
    for field in ("record", "other"):
        if field in fields and (type(target[field]) is not int or target[field] < 0):
            raise ArgumentError(f"{field} 须是 0（到账）或选项 R 后的数字。")
    return dict(target)


def _question(binding):
    """The arrival and the question's candidate outflows, by tool number, read under the bound revision."""
    from .evidence_pair import load

    ledger = _read(binding)
    ids = binding.get("record_ids")
    if (not isinstance(ids, list) or not all(_valid_id(item) for item in ids)
            or len({binding["anchor_id"], *ids}) != len(ids) + 1):
        raise Unavailable("binding_invalid")
    found = {item.id: item for item in load(binding["case_id"], ids, neighbours=False).records} if ids else {}
    outflows = [found[item] for item in ids]
    if any(item.way != "out" or item.account != ledger.arrival.account for item in outflows):
        raise Unavailable("binding_invalid")
    return Question(binding["case_id"], (ledger.arrival, *outflows))


_ON_QUESTION = {"counterpart_cells": counterpart_cells, "same_amount_rivals": same_amount_rivals,
                "compare_cells": compare_cells}


def _run(name):
    def run(binding, target):
        with shown_text.about(evidence_uses(binding), _option_codes(binding)):
            return read(binding, target)

    def read(binding, target):
        found = check(name, target)
        if name in _ON_QUESTION:
            question = _question(binding)
            result = _ON_QUESTION[name](question, **found)
            if _revision(binding["case_id"]) != binding["analysis_revision"]:
                raise Unavailable("stale")
            return result
        if name == "balance_recount":
            from ... import db
            with db.read_lock():
                ledger = _read(binding)
                result = balance_recount(binding["case_id"], ledger, **found)
                if _revision(binding["case_id"]) != binding["analysis_revision"]:
                    raise Unavailable("stale")
                return result
        return window_outflows(_read(binding), **found)
    return run


TOOLS = {name: Tool(LIST, _run(name), DESCRIPTIONS[name], schema(name)) for name in _TARGETS
         if name not in _ON_QUESTION}
# The tools that read one record of the question need `binding["record_ids"]` (the candidate outflows in the
# order of the options). Offered once the question's scope carries them.
RECORD_TOOLS = {name: Tool(LIST, _run(name), DESCRIPTIONS[name], schema(name)) for name in _ON_QUESTION}


def route_bounds(read):
    """Offer a read of the exact question window, even when it extends beyond seven days."""
    def run(_binding, target):
        if target != {}:
            raise ArgumentError("route_bounds 不接受参数。")
        checked = read()
        if not checked:
            raise Unavailable("source_unavailable")
        result, window, failure = checked
        if result is None:
            # Physical lines go to the reviewer; receipts cite registered record numbers.
            anchor = window.material["本笔入账"]["原行"]
            rows = window.material["全部候选出账"]
            head = (f"已回查入账原第{anchor}行和全部{len(rows)}笔候选出账。{failure}。"
                    "不能据此确定资金去向或金额区间，全部候选仍须保留。")
            lines = [f"原第{row['原行']}行。" for row in rows]
            text, cut, shown = _fit(head, lines, lambda n: f"另{n}笔未列。" if n else "", LIST)
            return Finding(text, {"outflows": len(rows), "listed": shown}, window.cited, cut)
        proof = result["proof"]
        head = (f"本账同币种全部候选出账合计{proof['total']} {proof['currency']}，"
                f"按账面余额可来自本笔的合计为{proof['lower']}至{proof['upper']}。逐笔上限不能相加。")
        lines = [f"原第{row['source_row']}行 {row['lower']}至{row['upper']}。" for row in proof["allocations"]]
        text, truncated, shown = _fit(head, lines, lambda n: f"另{n}笔未列。" if n else "", LIST)
        # The joint bound uses every member, even when the list is long.
        return Finding(text, {"outflows": len(lines), "listed": shown}, window.cited, truncated)

    return Tool(LIST, run, "按本次追踪的完整窗口核对余额和竞争收支，计算整组及每笔出账的条件区间。",
                {"type": "object", "additionalProperties": False, "required": [], "properties": {}})
