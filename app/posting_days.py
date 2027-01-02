"""The day of a payment that two prints of one account write a day apart (fault 31, rulings of 2027-01-02).

An account printed under its card number and its account number is one book, and its rows count once. Some banks write a
payment of the late evening under the next day in one of the two, with the same clock, amount and balance. Which day is
shown follows from the balances, never from which of the two rows is the fuller one:

==================================  =======================================================================
The balances close                  The day
==================================  =======================================================================
with one of the two days            that day; beside a real clock of the evening the later day is also asked
with both, the clock 21:00-24:00    the earlier: a bank posts late payments on the next day, never before
with both, any other clock          the earlier one is shown, and asked
with neither                        the earlier one is shown, and asked
==================================  =======================================================================

Only rows whose day both prints write alike are neighbours here, or the one row two files of one own number state. Rows that follow each other with two days each are
settled together: they all take the one day or the other. 00:00:00 and 23:59:59 are no clock, so they choose no day.
Both records keep the day their file prints; only which of them stands for the payment is decided."""
from collections import defaultdict
from datetime import time, timedelta
from itertools import groupby

from . import db

DAY = timedelta(days=1)
NO_CLOCK, EVENING = (time(0), time(23, 59, 59)), time(21)
CHAIN, LATE, OPEN = "chain", "evening", "open"


def _in_chain(rows):
    """``rows`` as ``(moment, before, after, class)`` in the order of time, those of one moment as their balances follow."""
    ordered = []
    for _, group in groupby(sorted(rows, key=lambda row: (row[0], str(row[3]))), key=lambda row: row[0]):
        group = list(group)
        while group:
            at = ordered[-1][2] if ordered else None
            ordered.append(group.pop(next((index for index, row in enumerate(group) if row[1] == at), 0)))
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
        if kept in apart and len(moments) == 2 and moments[1] - moments[0] == DAY:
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
        early, late = (_closing([*agreed[book], *((moments[side], before, after, kept) for kept, (moments, before, after) in shifted.items())],
                                shifted.keys()) for side in (0, 1))
        for kept, (moments, _, _) in shifted.items():
            clock = moments[0].time()
            evening = clock >= EVENING and clock not in NO_CLOCK
            side = int(kept in late and kept not in early)
            if kept in early and kept in late:
                why = LATE if evening else OPEN
            elif kept in early or kept in late:
                why = OPEN if side and evening else CHAIN
            else:
                why = OPEN
            chosen[kept] = moments[side], why
    order = rank(sorted({flow_id for kept in chosen for flow_id in classes[kept]}))
    moved = {}
    for kept, (moment, why) in chosen.items():
        here, other = ([flow_id for flow_id in classes[kept] if (rows[flow_id]["stamp"] == moment) is same] for same in (True, False))
        moved[kept] = kept if kept in here else min(here, key=lambda flow_id: (order[flow_id], flow_id))
        told.append((moved[kept], min(other, key=lambda flow_id: (order[flow_id], flow_id)), why))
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
    """Both printed days of a payment and why the one is shown."""
    row = next(iter(db.q_raw("""select f.trade_time shown,o.trade_time other,a.why from posting_days a
        join flows f on f.case_id=a.case_id and f.id=a.flow_id join flows o on o.case_id=a.case_id and o.id=a.other_id
        where a.case_id=? and ? in (a.flow_id,a.other_id) limit 1""", [case_id, int(flow_id)])), None)
    return row and f"两份流水写的日期相差一天：{row['shown']:%Y-%m-%d} 与 {row['other']:%Y-%m-%d}，时刻、金额和余额相同，是同一笔。现按 {row['shown']:%Y-%m-%d} 计；{_WHY[row['why']]}。"
