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

What the user says (``services.import_answers``) chooses the day where the balances leave more than one, never against them. It
is kept at the row that prints the day chosen: once that file is withdrawn the question is open again. A payment whose day was
said is a neighbour like one both prints date alike: the day of the next one may follow from it. The first answer given goes first.

Three files may write three days that follow each other: the earliest day the balances close with goes first, and "both" is
then two days or more. Only rows whose day both prints write alike are neighbours here, or the one row two files of one own number state. Rows that follow each other with two days each are
settled together: they all take the one day or the other, until the user gives one of them a day. Then, or where one of those between two agreed rows has three days or more, every
combination of their days is tried, and a day counts as proved only where no combination closes with another. Above ``COMBINED``
combinations none of them is proved, and they are asked. A day that leaves a gap where the other day was closes less well than one
that leaves none. 00:00:00 and 23:59:59 are no clock, so they choose no day.
Both records keep the day their file prints; only which of them stands for the payment is decided. Where payments are chosen by
their time or a canvas states it, every print has the day shown (``dated``, ``adjust_window``): one payment is in one day."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, time, timedelta
from itertools import groupby, product
from math import prod

from . import db

FIELD = "date"

DAY = timedelta(days=1)
NO_CLOCK, EVENING = (time(0), time(23, 59, 59)), time(21)
CHAIN, LATE, OPEN, SAID = "chain", "evening", "open", "said"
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


def _closing(rows, asked, first=None, last=None):
    """``(closed, linked)``: of the classes ``asked`` those whose whole run of such rows closes with the rows before and after it, and
    whether every row from those of the moment ``first`` to those of ``last`` does."""
    ordered, closed, start = _in_chain(rows), set(), 0
    linked = all(one[2] == other[1] for one, other in zip(ordered, ordered[1:])
                 if (first is None or other[0] > first) and (last is None or one[0] < last))
    while start < len(ordered):
        end = start + 1
        if ordered[start][3] in asked:
            while end < len(ordered) and ordered[end][3] in asked:
                end += 1
            around = ordered[max(start - 1, 0):end + 1]
            if len(around) > end - start and all(one[2] == other[1] for one, other in zip(around, around[1:])):
                closed |= {row[3] for row in ordered[start:end]}
        start = end
    return closed, linked


def _sides(agreed, shifted, said=frozenset()):
    """``({class: [the sides of its days the balances close with]}, the classes not all tried)`` of ``shifted`` as
    ``{class: (days, before, after)}``; the side to show stands first. ``said``: the classes of ``agreed`` whose day the user gave."""
    agreed = sorted(agreed, key=lambda row: (row[0], str(row[3])))
    stamps, taken = [row[0] for row in agreed], {day for days, *_ in shifted.values() for day in days}
    # Whether a payment closes is decided between two agreed moments, so each such space is tried alone.
    clear, spaces = sorted(set(stamps) - taken), defaultdict(lambda: defaultdict(list))
    for kept in sorted(shifted, key=lambda kept: (shifted[kept][0], kept)):
        for side, day in enumerate(shifted[kept][0]):
            spaces[bisect_left(clear, day)][kept].append(side)
    closing, untried, linked = set(), set(), defaultdict(list)
    for space, standing in spaces.items():
        choices = [[*sides, None] if len(sides) < len(shifted[kept][0]) else sides for kept, sides in standing.items()]
        days = max(len(shifted[kept][0]) for kept in standing)
        first, last = clear[space - 1] if space else None, clear[space] if space < len(clear) else None
        # One file dates all its late payments alike, until an answer says otherwise of one of them.
        mixed = days > 2 or any(row[3] in said for row in agreed[bisect_left(stamps, first) if space else 0:
                                                                 bisect_right(stamps, last) if last else len(stamps)])
        if mixed and prod(map(len, choices)) <= COMBINED:
            tried = product(*choices)
        else:
            tried = [[side if side in sides else None for sides in standing.values()] for side in range(days)]
            untried.update(standing if mixed else ())
        low = bisect_left(stamps, first) if space else 0
        if space and low + 1 < bisect_right(stamps, first):
            # Payments of one moment stand in the order of their balances, which those before them tell.
            low = max(low - BESIDE, 0)
        near = agreed[low:bisect_right(stamps, last) if last else len(stamps)]
        for sides in tried:
            placed = {kept: side for kept, side in zip(standing, sides) if side is not None}
            closed, whole = _closing([*near, *((shifted[kept][0][side], *shifted[kept][1:], kept) for kept, side in placed.items())],
                                     placed.keys(), first, last)
            if whole:
                linked[space].append(placed)
            if closed:
                closing.add(tuple((kept, side) for kept, side in placed.items() if kept in closed))
    found, shown = defaultdict(set), {}
    # The earliest days first; what is shown fits together where it can.
    for closed in sorted(closing, key=lambda closed: (sum(side for _, side in closed), closed)):
        if all(shown.get(kept, side) == side for kept, side in closed):
            shown.update(closed)
        for kept, side in closed:
            found[kept].add(side)
    # Where two days close, one that leaves a gap at the other is none, if the other leaves none. What falls out may decide the next.
    places, open_ = defaultdict(list), {kept for kept, sides in found.items() if len(sides) > 1}
    for space, standing in spaces.items():
        for kept in open_ & standing.keys():
            places[kept].append(space)

    def fits(space, placed):
        return all(kept not in found or (placed[kept] in found[kept] if kept in placed else not found[kept] <= set(here))
                   for kept, here in spaces[space].items())

    while open_:
        whole, fallen = {space: [placed for placed in linked[space] if fits(space, placed)] for space in {space for kept in open_ for space in places[kept]}}, {}
        for kept in open_:
            left = {side for side in found[kept] if all(any(placed.get(kept) == (side if side in spaces[space][kept] else None) for placed in whole[space])
                                                        for space in places[kept])}
            if left and left < found[kept]:
                fallen[kept] = left
        if not fallen:
            break
        found.update(fallen)
        open_ = {kept for kept in open_ if len(found[kept]) > 1}
    return {kept: sorted(sides, key=lambda side: (side != shown.get(kept), side)) for kept, sides in found.items()}, untried


def _stated_twice(case_id, flow_ids):
    """Of these records those that two files state: equal rows of one own number are kept once."""
    from .near_times import _FILES
    return db.q_raw(f"""with wanted as (select unnest(?::bigint[]) id), filed as ({_FILES})
        select id from filed group by id having count(distinct file)>1""", [flow_ids, case_id]) if flow_ids else []


def _read(agreed, shifted, said=frozenset()):
    """``{kept: (its moment, why, the moments an answer may choose)}`` of the payments ``shifted``, as the balances beside
    those ``agreed`` tell."""
    (closed, untried), found = _sides(agreed, shifted, said), {}
    for kept, (moments, _, _) in shifted.items():
        evening = moments[0].time() >= EVENING and moments[0].time() not in NO_CLOCK
        sides = closed.get(kept, [])
        if not sides or kept in untried or evening and sides[0]:
            why = OPEN
        elif len(sides) > 1:
            why = LATE if evening and len(moments) == 2 else OPEN
        else:
            why = CHAIN
        left = [moments[side] for side in sorted(sides)] if sides and kept not in untried else moments
        found[kept] = moments[sides[0] if sides else 0], why, left
    return found


def _newest(said, flow_ids):
    """The last of the answers kept at these records, as a list of one or none."""
    return sorted((item for flow_id in flow_ids for item in said.get(flow_id, ())), key=lambda item: item["at"])[-1:]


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
    chosen, told, said = {}, [], answers(case_id)
    for book, shifted in asked.items():
        given = set()
        while shifted:
            found = _read(agreed[book], shifted, given)
            first = min(((item["at"], shifted[kept][0][0], shifted[kept][1], kept, moment) for kept, (_, why, left) in found.items() if why in (OPEN, LATE)
                         for item in _newest(said, classes[kept]) for moment in left if f"{moment:%Y-%m-%d}" == item["value"]), default=None)
            if first is None:
                chosen |= {kept: read[:2] for kept, read in found.items()}
                break
            *_, kept, moment = first
            _, before, after = shifted.pop(kept)
            chosen[kept] = moment, SAID
            given.add(kept)
            agreed[book].append((moment, before, after, kept))
    order = rank(sorted({flow_id for kept in chosen for flow_id in classes[kept]}))
    moved = {}
    for kept, (moment, why) in chosen.items():
        here, other = ([flow_id for flow_id in classes[kept] if (rows[flow_id]["stamp"] == moment) is same] for same in (True, False))
        moved[kept] = kept if kept in here else min(here, key=lambda flow_id: (order[flow_id], flow_id))
        told.append((moved[kept], min(other, key=lambda flow_id: (abs(rows[flow_id]["stamp"] - moment), order[flow_id], flow_id)), why))
    return sorted({(flow_id, moved.get(kept, kept)) for flow_id, kept in folds} | {(kept, new) for kept, new in moved.items()}), sorted(told)


# Each other print of these payments beside the time of the record shown.
_MOVED = """select d.flow_id,a.flow_id shown,k.trade_time stamp,k.trade_time_utc utc from posting_days a
    join same_side_folds d on d.case_id=a.case_id and d.kept_id=a.flow_id and d.flow_id<>a.flow_id
    join flows f on f.case_id=a.case_id and f.id=d.flow_id join flows k on k.case_id=a.case_id and k.id=a.flow_id
    where a.case_id={case} and f.trade_time<>k.trade_time"""


def dated(case_id, relation):
    """``relation``, a table or view of records, for a reader that has the time of payments: each print of a payment of two
    days has the time of the record shown."""
    case = int(case_id)
    if not db.q_raw("select 1 from posting_days where case_id=? limit 1", [case]):
        return relation
    return f"""(select r.* replace (case when m.flow_id is null then r.trade_time else m.stamp end as trade_time,
            case when m.flow_id is null then r.trade_time_utc else m.utc end as trade_time_utc)
        from {relation} r left join ({_MOVED.format(case=case)}) m on m.flow_id=r.id where r.case_id={case})"""


def shown(case_id, rows):
    """``rows`` of records already read, with the time ``dated`` gives them; those it moves are copies."""
    moved = {row["flow_id"]: row for row in db.q_raw(_MOVED.format(case=int(case_id)))} if rows else {}
    return [row if (to := moved.get(row["id"])) is None else
            {**row, "trade_time": to["stamp"], "trade_time_utc": to["utc"],
             **({"written_midnights": [f"{to['stamp']:%Y-%m-%d}"]} if row.get("written_midnights") else {})} for row in rows]


def adjust_window(case_id, start, end, inside, outside, partial):
    """Put each other print of these payments where the record shown is: in the window, out of it, or cut by it."""
    for row in db.q_raw(_MOVED.format(case=int(case_id))):
        for found in (inside, outside, partial):
            found.discard(row["flow_id"])
        if row["shown"] in partial:
            partial.add(row["flow_id"])
        elif row["shown"] in inside or row["shown"] not in outside and (not start or start <= row["stamp"]) and (not end or row["stamp"] <= end):
            inside.add(row["flow_id"])
        else:
            outside.add(row["flow_id"])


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


def valid_answer(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def answers(case_id):
    """``{flow: [the days the user said its payment has]}``, at the records whose rows print them, as ``import_answers.told`` lists them."""
    from .services import import_answers
    told = {(row["source_id"], row["record_no"]): row for row in import_answers.told(case_id, FIELD)}
    found = defaultdict(list)
    for row in db.q_raw("""select source_id,source_row,flow_id from flow_sources where case_id=? and (source_id,source_row) in
            (select (unnest(?::varchar[]),unnest(?::bigint[])))""", [case_id, *map(list, zip(*told))]) if told else ():
        found[row["flow_id"]].append(told[row["source_id"], row["source_row"]])
    return found


def _prints(case_id, whys, flow_ids=None):
    """``{the record shown: its payment's active rows}`` of those told ``whys``: first the rows of the record shown, each with
    its ``day``, file and whether an answer can be kept there (``open``: not in one whose original is gone)."""
    found = defaultdict(list)
    for row in db.q_raw("""with asked as (select * from posting_days where case_id=$case and list_contains($whys,why)),
            members as (select flow_id shown,flow_id,why from asked union select flow_id,other_id,why from asked
                union select a.flow_id,d.flow_id,a.why from asked a join same_side_folds d on d.case_id=$case and d.kept_id=a.flow_id)
        select m.shown,m.why,m.flow_id,l.source_id,i.record_no,i.member_path,i.source_row,p.filename,strftime(f.trade_time,'%Y-%m-%d') as day,
            f.trade_time as stamp,f.amount,f.currency,f.self_account own,(s.import_id is null or s.stage='done' and s.source_state='retained') as open
        from members m join flows f on f.case_id=$case and f.id=m.flow_id join flow_sources l on l.case_id=$case and l.flow_id=m.flow_id
        join import_source_operations op on op.case_id=l.case_id and op.source_id=l.source_id and op.active
        join import_sources p on p.case_id=l.case_id and p.source_id=l.source_id
        join import_records i on i.case_id=l.case_id and i.source_id=l.source_id and i.record_no=l.source_row
        left join import_sessions s on s.case_id=l.case_id and s.import_id=l.source_id
        where $flows is null or m.shown in (select shown from members where list_contains($flows::bigint[],flow_id))
        order by m.shown,m.flow_id<>m.shown,l.source_id,i.record_no""",
                        {"case": case_id, "whys": list(whys), "flows": None if flow_ids is None else sorted(map(int, flow_ids))}):
        found[row["shown"]].append(row)
    return found


def _said_at(rows, told):
    """The rows of one payment that hold an answer, the newest first."""
    held = {(item["source_id"], item["record_no"]): item["at"] for row in rows for item in told.get(row["flow_id"], ())}
    return sorted((row for row in rows if (row["source_id"], row["record_no"]) in held),
                  key=lambda row: held[row["source_id"], row["record_no"]], reverse=True)


def _asked(rows, told):
    """The question of one payment, or its answer: the row that stands for it, and the rows that print either day."""
    days = {}
    for row in rows:   # A row at which an answer can be kept goes before one of a restored package.
        if row["day"] not in days or row["open"] and not days[row["day"]]["open"]:
            days[row["day"]] = row
    lead = next(iter(_said_at(rows, told)), None) if rows[0]["why"] == SAID else None
    lead = lead or next((row for row in rows if row["open"]), rows[0])
    place = ("source_id", "member_path", "source_row")
    return {**{key: lead[key] for key in place}, "value": rows[0]["day"] if rows[0]["why"] == SAID else None, "counted_as": rows[0]["day"],
            "days": [{"day": day, "filename": row["filename"], "answerable": row["open"], **{key: row[key] for key in place}} for day, row in sorted(days.items())]}


def question_of(case_id, flow_id):
    """What the card of this record asks or was told of its day, as ``import_answers.question_of`` states a question."""
    for rows in _prints(case_id, (OPEN, SAID), [flow_id]).values():
        found = _asked(rows, answers(case_id))
        return {**found, "field": FIELD, "candidates": [item["day"] for item in found["days"] if item["answerable"]], "covers": 0, "currency": None}
    return None


def listed(case_id):
    """The payments that ask for their day, then those the user gave one."""
    told = answers(case_id)
    found = [{**_asked(rows, told), "amount": rows[0]["amount"], "currency": rows[0]["currency"], "account": rows[0]["own"],
              "clock": f"{rows[0]['stamp']:%H:%M:%S}"} for rows in _prints(case_id, (OPEN, SAID)).values()]
    return sorted(found, key=lambda item: (item["value"] is not None, item["counted_as"], item["clock"]))


def counts(case_id):
    """``{waiting, answered}`` of ``listed``, None where there is neither."""
    [row] = db.q_raw("""select count(*) filter (where why=?) waiting,count(*) filter (where why=?) answered from posting_days
        where case_id=?""", [OPEN, SAID, case_id])
    return row if row["waiting"] or row["answered"] else None


def kept_at(case_id, source_id, member_path, source_row, value):
    """``{source: {(member, row): day or None}}``: where an answer given at this row is kept, and what it takes back there; None
    where nothing is asked. It stands at a row that prints the day chosen, and the payment holds no other."""
    asked = [row["flow_id"] for row in db.q_raw("""select l.flow_id from flow_sources l join import_records i on i.case_id=l.case_id and i.source_id=l.source_id
        and i.record_no=l.source_row where i.case_id=? and i.source_id=? and i.member_path=? and i.source_row=?""", [case_id, source_id, member_path, source_row])]
    here, told = (source_id, member_path, source_row), answers(case_id)
    for rows in _prints(case_id, (OPEN, LATE, SAID), asked).values() if asked else ():
        changed, held = defaultdict(dict), {(row["source_id"], row["record_no"]) for row in _said_at(rows, told)}
        for row in rows:   # each of its rows, so that two answers to one payment meet
            if row["open"] or (row["source_id"], row["record_no"]) in held:
                changed[row["source_id"]][row["member_path"], row["source_row"]] = None
        if value is not None:
            found = [row for row in rows if row["day"] == value and row["open"]]
            if not found:
                return None
            row = min(found, key=lambda row: (row["source_id"], row["member_path"], row["source_row"]) != here)
            changed[row["source_id"]][row["member_path"], row["source_row"]] = value
        return dict(changed)
    return None


def answered(case_id):
    """Choose the days anew after an answer given or taken back."""
    from . import same_side_pairs
    same_side_pairs.after_answer(case_id)


def stands(case_id, source_id, member_path, source_row, value):
    """Whether the payment of this row is now shown on the day said: balances that another answer completed may leave only the other."""
    return bool(db.q_raw("""select 1 from flow_sources l join import_records i on i.case_id=l.case_id and i.source_id=l.source_id and i.record_no=l.source_row
        left join same_side_folds d on d.case_id=l.case_id and d.flow_id=l.flow_id join flows k on k.case_id=l.case_id and k.id=coalesce(d.kept_id,l.flow_id)
        where l.case_id=? and i.source_id=? and i.member_path=? and i.source_row=? and strftime(k.trade_time,'%Y-%m-%d')=?""",
                           [case_id, source_id, member_path, source_row, value]))


_WHY = {SAID: "按你的认定", CHAIN: "余额只与这一天前后相接", LATE: "两天的余额都能相接，深夜的交易由银行次日入账，按较早的一天", OPEN: "余额不能定出是哪一天，待核对"}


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
