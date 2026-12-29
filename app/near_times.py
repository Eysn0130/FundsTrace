"""One payment that two files print at different times.

Two exports of one account may write the time a payment was sent and the time it was booked, one of them to the minute as
``:00``, or with thousandths of a second. Their rows then share no moment, and nothing but this module compares them.

Compared are rows of two files with one own account, side, amount and currency, where neither has a row of the very moment
in the other file that may be it. Of what the two rows write (rulings of 2026-12-29):

=====================================================  ================================================================
Transaction number and balance after the payment       The two rows
=====================================================  ================================================================
Both one, the number the bank's own (``_tell``)        one payment, less than a day apart
One of the two, and the other says nothing             both count, and are asked, less than a day apart
Two numbers and one balance, or the reverse            the same
Two numbers, or two balances and no number of the      two payments, nothing is asked
bank's own in common
Neither tells, the counterparties may be one           both count, and are asked, a quarter of an hour apart at most
                                                       and where the files overlap, unless their clocks agree
One second, which one of the two writes more finely    as two rows of one second: one payment, but for what differs
=====================================================  ================================================================

Rows of two files meet one to one, those that write most alike first. What one file lists several times within minutes are
payments of their own and are never compared with each other."""
from collections import defaultdict
from datetime import timedelta
from typing import NamedTuple

from . import account_identity, db
from .services import import_posting_overlap

# Rows that share a number or a balance are compared so far apart: clocks that differ stay within a day.
WITHIN = timedelta(days=1)
# Rows that share no more than their facts are asked about so far apart. Farther apart a question would mostly meet
# payments of one amount that are made again.
CLOSE = timedelta(minutes=15)
# Two files whose clocks agree: this many payments at the very same moment in both, and this many for each that is not.
# The time alone is then no reason to take two rows for one.
AGREED = 10
# Rows of one amount, side and account within reach of each other that are weighed in every order; of more, in turn.
WEIGHED = 200

NUMBER, BALANCE, TIME = "number", "balance", "time"
BOTH = "number and balance"


class Pair(NamedTuple):
    """Two flows that may be one payment: what they share (``kind``), whether that proves it, and how far apart they are."""
    left: int
    right: int
    kind: str
    one: bool
    apart: timedelta
    clocks_agree: bool = False


# The files whose rows state a flow; the sheets of one workbook are one file.
_FILES = """select distinct l.id,case when regexp_full_match(r.member_path,'(|.+/)worksheets/[0-9]{4}')
              then r.source_id || regexp_replace(r.member_path,'worksheets/[0-9]{4}$','') else m.sha256 end as file
            from wanted l join flow_sources fs on fs.case_id=? and fs.flow_id=l.id
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where r.disposition in ('imported','duplicate')"""


def _legs(case_id):
    """``(rows, {id: files})``: the flows with another of their own account, side, amount and currency within reach, in a
    file that writes no such row at the very moment of the first."""
    from .same_side_pairs import _book, _spelled, _standing_flows
    reach = """(partition by own,currency,paid,amount,utc order by moment
                range between interval 1 day preceding and interval 1 day following)"""
    legs = db.q_raw(f"""
            with legs as materialized (
              select id,self_account own,coalesce(currency,'') currency,payer_account=self_account paid,amount,balance,
                     trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) moment,trim(coalesce(trade_no,'')) number,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') other,
                     coalesce(trim(case when payer_account=self_account then payee_name else payer_name end),'') called,
                     trim(coalesce(summary,'')) summary
              from {_spelled(case_id, _book(case_id))} where case_id=? and coalesce(self_account,'')<>'' and amount<>0
                and trade_time is not null and self_account in (payer_account,payee_account)
                and coalesce(payer_account,'')<>coalesce(payee_account,'')
                -- What states no time of its day is compared by the day (``same_side_pairs._dated``, ``_half_timed``).
                and (trade_time_utc is not null or trade_time<>date_trunc('day',trade_time))
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), wanted as materialized (
              select id,own,currency,paid,amount,utc,moment,number,balance from legs window reach as {reach}
              qualify min(moment) over reach<>max(moment) over reach
            ), filed as materialized ({_FILES}
            ), stated as (
              select distinct own,currency,paid,amount,utc,moment,number,coalesce(balance::varchar,'') held,file from wanted join filed using(id)
            ), reached as (select *,count(distinct file) over reach files from stated window reach as {reach}
            ), alone as (
              select * exclude(file,files) from reached group by all having any_value(files)>count(*)
            )
            select l.*,f.files from legs l join alone a on a.own=l.own and a.currency=l.currency and a.paid=l.paid and a.amount=l.amount
              and a.utc=l.utc and a.moment=l.moment and a.number=l.number and a.held=coalesce(l.balance::varchar,'')
            join (select id,list(file order by file) files from filed group by id) f on f.id=l.id""", [case_id, case_id, case_id])
    return legs, {row["id"]: set(row.pop("files")) for row in legs}


def _second(row):
    return row["moment"].replace(microsecond=0)


def _finer(one, other):
    """Whether the two write one second, one of them with a fraction and the other without."""
    return _second(one) == _second(other) and (one["moment"].microsecond == 0) != (other["moment"].microsecond == 0)


def _reached(legs, files):
    """Pairs of legs in reach of each other of which no file states both and neither has its twin in a file of the other:
    those of one number or balance, and those close in time."""
    slots = defaultdict(list)
    for row in legs:
        slots[row["own"], row["currency"], row["paid"], row["amount"], row["utc"]].append(row)

    def differs(one, other, field):
        return one[field] not in ("", None) and other[field] not in ("", None) and one[field] != other[field]

    for slot in slots.values():
        if len(set().union(*(files[row["id"]] for row in slot))) < 2:
            continue
        slot.sort(key=lambda row: (row["moment"], row["id"]))
        beside, alike = defaultdict(list), defaultdict(list)
        for row in slot:
            beside[row["moment"]].append(row)
            for kind, value in (("number", row["number"].lstrip("0")), ("balance", row["balance"])):
                if value:
                    alike[kind, value].append(row)

        def twin(row, other):
            # Another payment may stand at the moment of the row where the one clock is late by just their distance.
            return any(not files[beside_it["id"]].isdisjoint(files[other["id"]])
                       and not differs(row, beside_it, "number") and not differs(row, beside_it, "balance") for beside_it in beside[row["moment"]])

        found = set()
        for reach, listed in ((CLOSE, slot), *((WITHIN, listed) for listed in alike.values())):
            for at, row in enumerate(listed):
                for later in listed[at + 1:at + 1 + WEIGHED]:
                    if (apart := later["moment"] - row["moment"]) > reach or apart >= WITHIN:
                        break
                    if (apart and (row["id"], later["id"]) not in found and files[row["id"]].isdisjoint(files[later["id"]])
                            and not twin(row, later) and not twin(later, row)):
                        found.add((row["id"], later["id"]))
                        yield row, later


class _Books:
    """What the files of the accounts in question show as a whole."""

    def __init__(self, case_id, pairs, files):
        from .same_side_pairs import _book, _spelled, _standing_flows
        owns = sorted({one["own"] for one, _ in pairs})
        wanted = sorted({(one["own"], *sorted((left, right))) for one, other in pairs
                         for left in files[one["id"]] for right in files[other["id"]]})
        setup = f"""
            with wanted as materialized (
              select id,self_account own,coalesce(currency,'') currency,payer_account=self_account paid,amount,balance,
                     trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) moment,trim(coalesce(trade_no,'')) number
              from {_spelled(case_id, _book(case_id))} where case_id=? and self_account in (select unnest(?::varchar[]))
                and trade_time is not null and amount<>0 and id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), filed as materialized ({_FILES}), placed as materialized (select w.*,f.file from filed f join wanted w using(id))"""
        given = [case_id, owns, case_id, case_id]
        # ``moves``: the balances of the file say something: they do not stand still while money moves.
        self.spans, self.moves = {}, set()
        for row in db.q_raw(setup + """ select own,file,utc,min(moment) first,max(moment) last,count(distinct balance) balances,count(*) n
                from placed group by all""", given):
            self.spans[row["own"], row["file"], row["utc"]] = row["first"], row["last"]
            if row["balances"] > 1 or row["n"] == 1:
                self.moves.add((row["own"], row["file"]))
        # Payments both files write at the very same moment.
        self.agreed = {(row["own"], row["one"], row["other"]): row["n"] for row in db.q_raw(setup + """,
              couples as (select unnest(?::varchar[]) own,unnest(?::varchar[]) one,unnest(?::varchar[]) other)
              select c.own,c.one,c.other,count(distinct (a.currency,a.paid,a.amount,a.utc,a.moment)) n
              from couples c join placed a on a.own=c.own and a.file=c.one
              join placed b on b.own=c.own and b.file=c.other and b.currency=a.currency and b.paid=a.paid and b.amount=a.amount
                and b.utc=a.utc and b.moment=a.moment group by all""", [*given, *map(list, zip(*wanted))])} if wanted else {}
        numbered = sorted({one["own"] for one, other in pairs if one["number"] and other["number"]})
        lists = defaultdict(list)
        for row in db.q_raw(setup + " select own,file,moment,paid,number from placed where number<>''",
                            [case_id, numbered, case_id, case_id]) if numbered else ():
            lists[row["own"], row["file"]].append((row["moment"], row["paid"], row["number"]))
        # In each file by itself: the other file writes the same number at another time.
        self.issued = {}
        for place, listed in lists.items():
            stands = defaultdict(int)
            for _, _, number in listed:
                stands[number] += 1
            self.issued[place] = {number for number in account_identity.issued_numbers(listed) if stands[number] == 1}
        self.back = defaultdict(list)
        for row in db.q_raw(setup + """ select distinct p.own,p.currency,p.paid,p.amount,p.moment from placed p
                join (select unnest(?::varchar[]) own,unnest(?::boolean[]) paid,unnest(?::decimal(38,2)[]) amount) k
                  on k.own=p.own and k.amount=p.amount and k.paid<>p.paid""",
                            [*given, *map(list, zip(*sorted({(one["own"], one["paid"], one["amount"]) for one, _ in pairs})))]):
            self.back[row["own"], row["currency"], not row["paid"], row["amount"]].append(row["moment"])

    def overlap(self, one, other, files):
        """Whether each of the two rows lies within the time a file of the other covers, but for the reach."""
        def within(row, place):
            span = self.spans.get((row["own"], place, row["utc"]))
            return span and span[0] - CLOSE <= row["moment"] <= span[1] + CLOSE
        return any(within(one, there) and within(other, here) for here in files[one["id"]] for there in files[other["id"]])

    def came_back(self, one, other):
        """Whether as much moved the other way between the two rows: a payment, its return and the payment made again."""
        return any(one["moment"] <= at <= other["moment"]
                   for at in self.back.get((one["own"], one["currency"], one["paid"], one["amount"]), ()))


def _tell(one, other, books, files):
    """(what the two rows share, whether it proves one payment), or None for two payments."""
    from .same_side_pairs import _number_text
    numbers = _number_text(one["number"], other["number"])
    balances = [row["balance"] if any((row["own"], file) in books.moves for file in files[row["id"]]) else None for row in (one, other)]
    apart = None not in balances and balances[0] != balances[1]
    even = None not in balances and balances[0] == balances[1] != 0
    party = account_identity.same_party((one["other"], one["called"]), (other["other"], other["called"]))
    real = numbers == "same" and all(any(row["number"] in books.issued.get((row["own"], file), ()) for file in files[row["id"]])
                                     for row in (one, other))
    if numbers == "distinct":
        return (BALANCE, False) if even else None
    if real and even:
        return BOTH, not books.came_back(one, other)
    if not real and (apart or party == "apart"):
        # A number that is a counter's or a batch's outweighs neither another balance nor another counterparty.
        return None
    kind = NUMBER if real else BALANCE if even else TIME
    if _finer(one, other) and not apart:
        # As two rows of one second: what only one of them writes, or both write otherwise, is asked.
        return kind, party == "same" and (kind != TIME or not (
            numbers != "same" and (one["number"] or other["number"]) or balances != [None, None] or one["summary"] and other["summary"] and one["summary"] != other["summary"]))
    return (kind, False) if kind != TIME or other["moment"] - one["moment"] <= CLOSE and books.overlap(one, other, files) else None


def _one_to_one(found, files):
    """Of the pairs in reach each row's one partner in each other file: those that share most first, the nearest of them;
    rows that share the time alone in the order of their times, so that a clock that is late meets its own rows."""
    rank = {BOTH: 0, NUMBER: 1, BALANCE: 2, TIME: 3}
    met, chosen, later = set(), [], defaultdict(list)

    def ends(one, other):
        return [(one["id"], file) for file in files[other["id"]]] + [(other["id"], file) for file in files[one["id"]]]

    def take(entry):
        if met.isdisjoint(at := ends(*entry[:2])):
            met.update(at)
            chosen.append(entry)

    for entry in sorted(found, key=lambda entry: (rank[entry[2]], not entry[3], entry[1]["moment"] - entry[0]["moment"],
                                                  entry[0]["moment"], entry[0]["id"], entry[1]["id"])):
        if entry[2] != TIME:
            take(entry)
        else:
            one, other = entry[:2]
            here, there = min(files[one["id"]]), min(files[other["id"]])
            later[one["own"], one["currency"], one["paid"], one["amount"], one["utc"], min(here, there), max(here, there)].append(entry)
    for (*_, first_file, _), entries in sorted(later.items(), key=lambda item: item[0]):
        entries = [entry for entry in entries if met.isdisjoint(ends(*entry[:2]))]
        for entry in _in_line(entries, first_file, files):
            take(entry)
    return chosen


def _in_line(entries, first_file, files):
    """The most pairs of two files' rows that keep the order of both, and of those the nearest together."""
    sides, joined = ({}, {}), {}
    for entry in entries:
        pair = entry[:2] if min(files[entry[0]["id"]]) == first_file else entry[1::-1]
        for side, row in zip(sides, pair):
            side[row["id"]] = row
        joined[pair[0]["id"], pair[1]["id"]] = entry
    left, right = (sorted(side.values(), key=lambda row: (row["moment"], row["id"])) for side in sides)
    if max(len(left), len(right)) > WEIGHED:
        return sorted(entries, key=lambda entry: (entry[1]["moment"] - entry[0]["moment"], entry[0]["moment"], entry[0]["id"]))
    # best[j]: (pairs, less their distance, the pairs) of the rows so far of the one file and the first j of the other.
    best = [(0, timedelta(0), None)] * (len(right) + 1)
    for one in left:
        line = [best[0]]
        for at, other in enumerate(right):
            now = max(line[at], best[at + 1], key=lambda state: state[:2])
            if entry := joined.get((one["id"], other["id"])):
                count, less, before = best[at]
                with_it = (count + 1, less - (entry[1]["moment"] - entry[0]["moment"]), (entry, before))
                now = max(now, with_it, key=lambda state: state[:2])
            line.append(now)
        best = line
    taken, chain = [], best[-1][2]
    while chain:
        entry, chain = chain
        taken.append(entry)
    return taken[::-1]


def pairs(case_id, *, everything=False):
    """Every ``Pair`` of the case. ``everything``: those too that ask nothing because the clocks of their files agree."""
    from .same_side_pairs import _filled, _vouched, _zeros_alone
    legs, files = _legs(case_id)
    near = list(_reached(legs, files))
    if not near:
        return []
    rows = {row["id"]: row for pair in near for row in pair}
    _filled(case_id, list(rows.values()))
    zeros = _zeros_alone(case_id, {row["id"] for row in rows.values() if row["balance"] == 0})
    vouched = _vouched(case_id, {row["id"] for row in rows.values() if row["number"]})
    for row in rows.values():
        number = import_posting_overlap.stated_trade_no({"trade_no": row["number"]})
        row["number"] = number if number.strip("0") and row["id"] not in vouched else ""
        row["balance"] = None if row["id"] in zeros else row["balance"]
    books = _Books(case_id, near, files)
    found = [(one, other, *told) for one, other in near
             if (told := _tell(one, other, books, files))]
    chosen = _one_to_one(found, files)
    couples = lambda one, other: {(one["own"], *sorted((left, right))) for left in files[one["id"]] for right in files[other["id"]]}
    moved = defaultdict(int)
    for one, other, *_ in chosen:
        for couple in couples(one, other):
            moved[couple] += 1
    result = []
    for one, other, kind, proved in chosen:
        agree = kind == TIME and not proved and any(books.agreed.get(couple, 0) >= AGREED * moved[couple] for couple in couples(one, other))
        if everything or not agree:
            result.append(Pair(min(one["id"], other["id"]), max(one["id"], other["id"]), kind, proved, other["moment"] - one["moment"], agree))
    return result


def compared(case_id):
    """``(full, partial, rows)`` for ``same_side_pairs._groups``: one payment by rule, and what is asked. Rows of sources
    that keep their own rules, that bear a verified voucher or belong to a confirmed event stay as they are."""
    from .same_side_pairs import _confirmed, _numbers_differ, _rows
    if not (near := pairs(case_id)):
        return set(), set(), {}
    flows = {flow_id for pair in near for flow_id in pair[:2]}
    rows, confirmed = _rows(case_id, flows), _confirmed(case_id, flows)
    full, partial = set(), set()
    for pair in near:
        ends = pair[:2]
        if confirmed.intersection(ends) or any(not rows.get(flow_id) or any(not row["kind"] or row["verified"] for row in rows[flow_id])
                                                for flow_id in ends):
            continue
        both = [rows[flow_id] for flow_id in ends]
        if any(left["scope"] and right["scope"] and left["scope"] != right["scope"] for left in both[0] for right in both[1]):
            continue
        differ = _numbers_differ(*both)
        if differ and pair.kind == TIME:
            continue
        (full if pair.one and not differ else partial).add(ends)
    return full, partial, {flow_id: rows[flow_id] for pair in full | partial for flow_id in pair}
