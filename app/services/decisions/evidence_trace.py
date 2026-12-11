"""Read-only evidence tools for the trace review steps (2+1, 资金追踪).

A trace question asks where money that arrived in an account went next. These
tools restate what the account's own ledger books after the arrival; amounts
are never added up here (trace amounts come only from principal_ledger's
evidence calculation), so a list says which rows exist, not how much of the
arrival each carries.

`window_outflows` lists the account's outflows from the arrival to the end of
a closed window, in the ledger's own time order, and counts the other
arrivals in between (they mix with the traced money). A row with only a date
on the arrival's day cannot be placed before or after it and is marked so.
"""
from datetime import timedelta
from typing import Mapping, NamedTuple

from .evidence import Finding, Tool, Unavailable
from .evidence_pair import (ArgumentError, _ENDS, _fit, _line, _order, _records, _revision, _show, _when,
                            _written)

VERSION = "evidence-trace-v1"
LIST = 1_500
WINDOWS = {"day": ("当天", timedelta(days=0)), "3days": ("3天内", timedelta(days=2)),
           "7days": ("7天内", timedelta(days=6))}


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
    if row.time.replace(microsecond=0) == arrival.time.replace(microsecond=0):
        return "same"
    return "after" if row.time > arrival.time else None


def _day(row, arrival):
    """The day a row counts in the arrival's window: the calendar day the arrival's original writes. A row with an
    offset, beside an arrival with one, is moved to the arrival's offset first (two offsets write different days
    for one instant); any other row counts on the day it writes."""
    if row.utc and arrival.utc:
        return (row.time + (arrival.wall - arrival.time)).date()
    return row.wall.date()


_MARK = {"after": "", "same": "（同一时刻）", "undated_arrival": "（到账仅日期，先后不定）",
         "undated": "（仅日期，先后不定）", "other_basis": "（时间基准不同，先后不可比）"}


def window_outflows(ledger, window):
    """The ledger's outflows from the arrival to the window's end, and how many other arrivals fall between."""
    if not isinstance(window, str) or window not in WINDOWS:
        raise ArgumentError(f"window 须是 {'、'.join(WINDOWS)} 之一。")
    label, span = WINDOWS[window]
    arrival = ledger.arrival
    placed = [(row, _after(arrival, row)) for row in ledger.rows
              if row.id != arrival.id and 0 <= (_day(row, arrival) - arrival.wall.date()).days <= span.days]
    placed = [(row, where) for row, where in placed if where is not None]
    out = [(row, where) for row, where in placed if row.way == "out"]
    arrivals = [(row, where) for row, where in placed if row.way == "in"]
    unordered = sum(1 for _row, where in arrivals if where != "after")
    equal = sum(1 for row, _where in out if row.amount == arrival.amount and row.currency == arrival.currency)
    head = (f"{_show(arrival.account)}于{_when(arrival)}{_written(arrival)}收{arrival.amount}{arrival.currency}"
            + (f"（来自{_show(arrival.counterpart)}）" if arrival.counterpart else "")
            + f"，{label}{'（按到账原件所写日期计）' if arrival.utc else ''}本账本同币种流出{len(out)}笔（其中与收入同额{equal}笔），其间另有收入{len(arrivals)}笔"
            + (f"（其中{unordered}笔与到账先后不定或不可比）" if unordered else ""))
    parts = [f"{'：' if index == 0 else '；'}{_line(row)}{_MARK[where]}"
             + (f" 去向{_show(row.counterpart)}" if row.counterpart else "")
             for index, (row, where) in enumerate(out)]
    text, cut, shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}笔未列）" if dropped else ""), LIST)
    numbers = {"outflows": len(out), "equal_amount": equal, "other_arrivals": len(arrivals),
               "arrivals_order_unknown": unordered,
               "order_unknown": sum(1 for _row, where in placed if where in ("undated", "undated_arrival")),
               "other_basis": sum(1 for _row, where in placed if where == "other_basis"),
               "same_instant": sum(1 for _row, where in placed if where == "same"), "listed": shown}
    cited = tuple(row.source for row in (arrival, *(row for row, _where in out[:shown])) if row.source)
    return Finding(text, numbers, cited, cut)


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
    first = arrival.wall.date() - timedelta(days=2)
    rows = db.q_raw(_ROW_SQL + f"""and f.self_account=? and f.currency=?
        and cast(coalesce(f.trade_time,f.trade_time_utc) as date) between ? and ?
        order by coalesce(f.trade_time,f.trade_time_utc),f.id limit {_MOST_ROWS + 1}""",
                    [case_id, arrival.account, arrival.currency, first,
                     first + max(span for _label, span in WINDOWS.values()) + timedelta(days=4)])
    if len(rows) > _MOST_ROWS:
        raise Unavailable("outside_limits")
    return Ledger(arrival, tuple(sorted(_records(case_id, rows, _ENDS), key=_order)))


def _read(binding):
    case_id, anchor, revision = binding.get("case_id"), binding.get("anchor_id"), binding.get("analysis_revision")
    if (not isinstance(case_id, int) or isinstance(case_id, bool) or not isinstance(anchor, str)
            or not (anchor.isascii() and anchor.isdigit()) or not isinstance(revision, str)):
        raise Unavailable("binding_invalid")
    if _revision(case_id) != revision:
        raise Unavailable("stale")
    found = load(case_id, anchor)
    if _revision(case_id) != revision:
        raise Unavailable("stale")
    return found


# --- the two exits -----------------------------------------------------------

_TARGETS = {"window_outflows": ("window",)}
DESCRIPTIONS = {"window_outflows": "列出收入到账后，本账本在所选时间窗（当天、3天内、7天内）里的各笔流出，"
                                   "并数出其间另有几笔收入；不计算金额。"}


def schema(name):
    if name not in _TARGETS:
        return None
    return {"type": "object", "additionalProperties": False, "required": ["window"],
            "properties": {"window": {"type": "string", "enum": list(WINDOWS)}}}


def check(name, target):
    if name not in _TARGETS:
        raise ArgumentError(f"没有工具 {name}，可用：{'、'.join(_TARGETS)}。")
    if not isinstance(target, Mapping) or set(target) != {"window"}:
        raise ArgumentError(f"{name} 的参数须正好是：window。")
    if not isinstance(target["window"], str) or target["window"] not in WINDOWS:
        raise ArgumentError(f"window 须是 {'、'.join(WINDOWS)} 之一。")
    return dict(target)


def _run(name):
    def run(binding, target):
        found = check(name, target)
        return window_outflows(_read(binding), **found)
    return run


TOOLS = {name: Tool(LIST, _run(name), DESCRIPTIONS[name], schema(name)) for name in _TARGETS}
