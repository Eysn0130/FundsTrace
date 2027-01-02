"""The day of a payment that two prints of one account write a day apart (fault 31, rulings of 2027-01-02).

An account printed under its card number and its account number is one book, and its rows count once. Some banks write a
payment of the late evening under the next day in one of the two, with the same clock, amount and balance. Which day is
shown follows from the balances, never from which of the two rows is the fuller one:

==================================  =======================================================================
The balances close                  The day
==================================  =======================================================================
with one of the two days            that day; beside a real clock of the evening the later day is also asked
with both, the clock 21:00-24:00    the earlier: a bank posts late payments on the next day, never before (two days only)
with both, any other clock          the earlier one is shown, and asked
with neither                        the earlier one is shown, and asked
==================================  =======================================================================

Three files may write three days that follow each other: the earliest day the balances close with goes first, and "both" is
then two days or more. Only rows whose day both prints write alike are neighbours here, or the one row two files of one own number state. Rows that follow each other with two days each are
settled together: they all take the one day or the other. Where one of those between two agreed rows has three days or more, every
combination of their days is tried, and a day counts as proved only where no combination closes with another. Above ``COMBINED``
combinations none of them is proved, and they are asked. 00:00:00 and 23:59:59 are no clock, so they choose no day.
Both records keep the day their file prints; only which of them stands for the payment is decided."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import time, timedelta
from itertools import groupby, product
from math import prod

from . import db

DAY = timedelta(days=1)
NO_CLOCK, EVENING = (time(0), time(23, 59, 59)), time(21)
CHAIN, LATE, OPEN = "chain", "evening", "open"
# Combinations of days tried between two agreed moments, and agreed rows read before them.
COMBINED, BESIDE = 729, 50


def _in_chain(rows):
    """``rows`` as ``(moment, before, after, class)`` in the order of time, those of one moment as their balances follow."""
    ordered = []
    for _, group in groupby(sorted(rows, key=lambda row: (row[0], str(row[3]))), key=lambda row: row[0]):
        group = list(group)
        while group:
            at = ordered[-1][2] if ordered else None
            left = {row[2] for row in group} if len(group) > 1 else ()
            # Where nothing leads to the group, it begins with the row none of its others leads to.
            ordered.append(group.pop(next((index for index, row in enumerate(group) if row[1] == at),
                                          next((index for index, row in enumerate(group) if row[1] not in left), 0))))
    return ordered


def _closing(rows, asked):
    """Of the classes ``asked`` those whose whole run of such rows closes with the rows before and after it."""
    ordered, closed, start = _in_chain(rows), set(), 0
    while start < len(ordered):
        end = start + 1
        if ordered[start][3] in asked:
            while end < len(ordered) and ordered[end][3] in asked:
                end += 1
            around = ordered[max(start - 1, 0):end + 1]
            if len(around) > end - start and all(one[2] == other[1] for one, other in zip(around, around[1:])):
                closed |= {row[3] for row in ordered[start:end]}
        start = end
    return closed


def _sides(agreed, shifted):
    """``({class: [the sides of its days the balances close with]}, the classes not all tried)`` of ``shifted`` as
    ``{class: (days, before, after)}``; the side to show stands first."""
    agreed = sorted(agreed, key=lambda row: (row[0], str(row[3])))
    stamps, taken = [row[0] for row in agreed], {day for days, *_ in shifted.values() for day in days}
    # Whether a payment closes is decided between two agreed moments, so each such space is tried alone.
    clear, spaces = sorted(set(stamps) - taken), defaultdict(lambda: defaultdict(list))
    for kept in sorted(shifted, key=lambda kept: (shifted[kept][0], kept)):
        for side, day in enumerate(shifted[kept][0]):
            spaces[bisect_left(clear, day)][kept].append(side)
    closing, untried = set(), set()
    for space, standing in spaces.items():
        choices = [[*sides, None] if len(sides) < len(shifted[kept][0]) else sides for kept, sides in standing.items()]
        days = max(len(shifted[kept][0]) for kept in standing)
        if days > 2 and prod(map(len, choices)) <= COMBINED:
            tried = product(*choices)
        else:
            tried = [[side if side in sides else None for sides in standing.values()] for side in range(days)]
            untried.update(standing if days > 2 else ())
        low = bisect_left(stamps, clear[space - 1]) if space else 0
        if space and bisect_left(stamps, clear[space - 1]) + 1 < bisect_right(stamps, clear[space - 1]):
            # Payments of one moment stand in the order of their balances, which those before them tell.
            low = max(low - BESIDE, 0)
        near = agreed[low:bisect_right(stamps, clear[space]) if space < len(clear) else len(stamps)]
        for sides in tried:
            placed = {kept: side for kept, side in zip(standing, sides) if side is not None}
            closed = _closing([*near, *((shifted[kept][0][side], *shifted[kept][1:], kept) for kept, side in placed.items())], placed.keys())
            if closed:
                closing.add(tuple((kept, side) for kept, side in placed.items() if kept in closed))
    found, shown = defaultdict(set), {}
    # The earliest days first; what is shown fits together where it can.
    for closed in sorted(closing, key=lambda closed: (sum(side for _, side in closed), closed)):
        if all(shown.get(kept, side) == side for kept, side in closed):
            shown.update(closed)
        for kept, side in closed:
            found[kept].add(side)
    return {kept: sorted(sides, key=lambda side: (side != shown.get(kept), side)) for kept, sides in found.items()}, untried


def _stated_twice(case_id, flow_ids):
    """Of these records those that two files state: equal rows of one own number are kept once."""
    from .near_times import _FILES
    return db.q_raw(f"""with wanted as (select unnest(?::bigint[]) id), filed as ({_FILES})
        select id from filed group by id having count(distinct file)>1""", [flow_ids, case_id]) if flow_ids else []


def settle(case_id, folds, rank):
    """``(folds, [(kept, a record of the other day, why)])``: ``folds`` with each payment of two days kept under a record of
    the day it has. ``rank(ids)``: ``{flow: order}``, the least of one day is kept."""
    if not folds:
        return folds, []
    pairs = list(map(list, zip(*folds)))
    apart = {row["kept"] for row in db.q_raw("""select distinct p.kept from (select unnest(?::bigint[]) id,unnest(?::bigint[]) kept) p
            join flows f on f.case_id=? and f.id=p.id join flows k on k.case_id=f.case_id and k.id=p.kept
            where abs(date_diff('day',f.trade_time,k.trade_time))=1 and f.trade_time::time=k.trade_time::time
              and f.balance=k.balance and f.amount=k.amount and f.currency=k.currency""", [*pairs, case_id])}
    if not apart:
        return folds, []
    members = defaultdict(set)
    for flow_id, kept in folds:
        members[kept] |= {flow_id, kept}
    root = {flow_id: kept for kept, found in members.items() for flow_id in found}
    # The own numbers of a book are those its prints of one payment bear.
    books = {row["own"] for row in db.q_raw("""select distinct self_account own from flows where case_id=? and coalesce(self_account,'')<>''
        and id in (select unnest(?::bigint[]))""", [case_id, sorted({flow for kept in apart for flow in members[kept]})])}
    parent = {}

    def find(own):
        while parent.setdefault(own, own) != own:
            own = parent[own]
        return own

    rows = {row["id"]: row for row in db.q_raw("""select id,self_account own,trade_time as stamp,amount,balance,currency,payer_account=self_account paid
        from flows where case_id=? and self_account in (select unnest(?::varchar[])) and trade_time is not null and balance is not null""",
                                               [case_id, sorted(books)])}
    classes = defaultdict(list)
    for flow_id in rows:
        classes[root.get(flow_id, flow_id)].append(flow_id)
    for kept in apart:
        for flow_id in classes[kept]:
            parent[find(rows[flow_id]["own"])] = find(rows[classes[kept][0]]["own"])
    agreed, asked = defaultdict(list), defaultdict(dict)
    for kept, found in classes.items():
        first = rows[found[0]]
        book = find(first["own"]), first["currency"]
        before = first["balance"] + (first["amount"] if first["paid"] else -first["amount"])
        moments = sorted({rows[flow_id]["stamp"] for flow_id in found})
        if kept in apart and len(moments) > 1 and all(later - one == DAY for one, later in zip(moments, moments[1:])):
            asked[book][kept] = moments, before, first["balance"]
        elif len(found) > 1 and len(moments) == 1:
            agreed[book].append((moments[0], before, first["balance"], kept))
    alone = {found[0]: kept for kept, found in classes.items() if len(found) == 1}
    for row in _stated_twice(case_id, sorted(alone)):
        first = rows[row["id"]]
        agreed[find(first["own"]), first["currency"]].append((
            first["stamp"], first["balance"] + (first["amount"] if first["paid"] else -first["amount"]), first["balance"], alone[row["id"]]))
    chosen, told = {}, []
    for book, shifted in asked.items():
        closed, untried = _sides(agreed[book], shifted)
        for kept, (moments, _, _) in shifted.items():
            evening = moments[0].time() >= EVENING and moments[0].time() not in NO_CLOCK
            sides = closed.get(kept, [])
            if not sides or kept in untried or evening and sides[0]:
                why = OPEN
            elif len(sides) > 1:
                why = LATE if evening and len(moments) == 2 else OPEN
            else:
                why = CHAIN
            chosen[kept] = moments[sides[0] if sides and sides[0] else 0], why
    order = rank(sorted({flow_id for kept in chosen for flow_id in classes[kept]}))
    moved = {}
    for kept, (moment, why) in chosen.items():
        here, other = ([flow_id for flow_id in classes[kept] if (rows[flow_id]["stamp"] == moment) is same] for same in (True, False))
        moved[kept] = kept if kept in here else min(here, key=lambda flow_id: (order[flow_id], flow_id))
        told.append((moved[kept], min(other, key=lambda flow_id: (abs(rows[flow_id]["stamp"] - moment), order[flow_id], flow_id)), why))
    return sorted({(flow_id, moved.get(kept, kept)) for flow_id, kept in folds} | {(kept, new) for kept, new in moved.items()}), sorted(told)


def questions(case_id, flow_ids=None):
    """The payments whose day nothing proves, as ``source_ledger._asking_rows`` lists a row's own question."""
    return db.q_raw(f"""select l.source_id,i.record_no,i.member_path,i.source_row,m.sha256,'date' field,a.flow_id,null::bigint again,
            f.currency,'counted' state,f.self_account own,null::bigint asks_at,false owner_open,false scale_open
        from posting_days a join flows f on f.case_id=a.case_id and f.id=a.flow_id join flow_sources l on l.case_id=a.case_id and l.flow_id=a.flow_id
        join import_source_operations op on op.case_id=l.case_id and op.source_id=l.source_id and op.active
        join import_records i on i.case_id=l.case_id and i.source_id=l.source_id and i.record_no=l.source_row
        left join import_members m on m.case_id=i.case_id and m.source_id=i.source_id and m.member_path=i.member_path
        where a.case_id=? and a.why='{OPEN}' and (?::bigint[] is null or list_contains(?::bigint[],a.flow_id))
          and a.flow_id in (select id from {db.case_source_flows(case_id)} where case_id=?)
        qualify row_number() over (partition by a.flow_id order by l.source_id,i.record_no)=1
        order by l.source_id,i.record_no""", [case_id, *[None if flow_ids is None else sorted(flow_ids)] * 2, case_id])


_WHY = {CHAIN: "余额只与这一天前后相接", LATE: "两天的余额都能相接，深夜的交易由银行次日入账，按较早的一天", OPEN: "余额不能定出是哪一天，待核对"}


def note(case_id, flow_id):
    """The printed days of a payment and why the one is shown."""
    rows = db.q_raw("""with asked as (select a.* from posting_days a where a.case_id=$case and (a.flow_id=$flow or exists (select 1 from same_side_folds s
            where s.case_id=$case and s.kept_id=a.flow_id and s.flow_id=$flow)) limit 1)
        select distinct k.trade_time shown,f.trade_time::date as day,a.why from asked a join flows k on k.case_id=$case and k.id=a.flow_id
        join same_side_folds d on d.case_id=$case and d.kept_id=a.flow_id join flows f on f.case_id=$case and f.id=d.flow_id order by day""",
                    {"case": case_id, "flow": int(flow_id)})
    if not rows:
        return None
    days, shown = [f"{row['day']:%Y-%m-%d}" for row in rows], f"{rows[0]['shown']:%Y-%m-%d}"
    lead = "两份流水写的日期相差一天：" if len(days) < 3 else f"几份流水写了 {len(days)} 个相连的日期："
    others = "、".join(day for day in days if day != shown)
    return f"{lead}{shown} 与 {others}，时刻、金额和余额相同，是同一笔。现按 {shown} 计；{_WHY[rows[0]['why']]}。"
