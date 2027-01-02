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
                                                       and where the files overlap
One second, which one of the two writes more finely    as two rows of one second: one payment, but for what differs
The very clock, exactly one day apart (``_next_day``)  one payment where a long number that stands once in either
                                                       file, the balance and the counterparty are the same and each
                                                       file covers both days and lists it once; else both count, and
                                                       are asked. Two balances, two long or issued numbers or two
                                                       counterparties: two payments, nothing is asked. No number
                                                       and no balance in common: asked where each file covers both days
More than one day apart (``_far_apart``)               both count, and are asked, where each file lists the payment once
                                                       and both write one long or issued number with one balance, or, each
                                                       covering both days, that number alone or one balance.
                                                       So are the first and the last of a run of nights that one file
                                                       dates a day later throughout: one question for the run
One clock, and only one of them writes an offset       one payment where the bank's number or the balance proves it;
(``_one_clock``)                                       else both count, and are asked
=====================================================  ================================================================

A time without an offset keeps its clock and gains no zone (ruling of 2027-01-02). Only to find the rows that may be one
payment is it set beside China's time of a row that writes an offset, and beside the very clock that row writes: exports
often put Z or another offset on local time.

Rows of two files meet one to one, those that write most alike first. What one file lists several times within minutes are
payments of their own and are never compared with each other. That two files agree otherwise keeps no pair quiet: each
of them should list both payments.

A row that says 冲正 and nothing else of it, and repeats the way, number and balance of a payment, is no late print of that
payment: ``case_reversals`` finds which one it takes back, or asks. The same holds for 冲账 with a minus and the payment's
own number, which prove it there, and for any wording of either beside the balance that stood before the payment. Any other wording (冲正后重发, 冲正业务手续费, 冲账 alone) stands on payments as well and stays
asked, and so does a pair where another earlier row may be the payment (``_taken_back``)."""
import re
from bisect import bisect_right
from collections import defaultdict, deque
from datetime import time, timedelta
from functools import lru_cache
from heapq import merge
from itertools import combinations, islice
from typing import NamedTuple

from . import account_identity, db, table_amount_sign as sign
from .services import import_posting_overlap

# Rows that share a number or a balance are compared so far apart: clocks that differ stay within a day.
WITHIN = timedelta(days=1)
# Rows that share no more than their facts are asked about so far apart. Farther apart a question would mostly meet
# payments of one amount that are made again.
CLOSE = timedelta(minutes=15)
# Rows of one number or balance that are weighed against each row, and pairs of rows that are weighed in every order; what
# is more is paired in the order of time.
WEIGHED, ORDERED = 200, 250_000
# The digits of a number that two rows more than a day apart may be asked by (ruling of 2027-01-02).
FAR_DIGITS = 6
# Rows more than a day later that are weighed against each row.
FAR_WEIGHED = 20

NUMBER, BALANCE, TIME = "number", "balance", "time"
BOTH = "number and balance"
# Where two rows meet: a time with an offset in China's time. No row is stored or shown so.
_MOMENT = "coalesce(trade_time_utc+interval 8 hour,trade_time)"


class Pair(NamedTuple):
    """Two flows that may be one payment: what they share (``kind``), whether that proves it, how far apart they are, and
    whether they write two numbers that tell nothing: one is a counter's, a short one or a voucher's, or the two are of unlike
    kinds (``same_side_pairs._BankNumbers``); ``named`` whether they name one counterparty."""
    left: int
    right: int
    kind: str
    one: bool
    apart: timedelta
    counted: bool = False
    named: bool = False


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
    file that does not write as many such rows at the very moment of the first."""
    from .same_side_pairs import _book, _spelled, _standing_flows
    reach = """(partition by own,currency,paid,amount order by moment
                range between interval 1 day preceding and interval 1 day following)"""
    legs = db.q_raw(f"""
            with legs as materialized (
              select id,self_account own,coalesce(currency,'') currency,payer_account=self_account paid,amount,balance,
                     coalesce(balance::varchar,'') held,trade_time_utc is not null utc,{_MOMENT} moment,trade_time wall,trim(coalesce(trade_no,'')) number,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') other,
                     coalesce(trim(case when payer_account=self_account then payee_name else payer_name end),'') called,
                     trim(coalesce(summary,'')) summary
              from {_spelled(case_id, _book(case_id))} where case_id=? and coalesce(self_account,'')<>'' and amount<>0
                and trade_time is not null and self_account in (payer_account,payee_account)
                and coalesce(payer_account,'')<>coalesce(payee_account,'')
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), wanted as materialized (
              select id,own,currency,paid,amount,utc,moment,number,held,other,called from legs window reach as {reach}
              qualify min(moment) over reach<>max(moment) over reach or bool_or(utc) over reach<>bool_and(utc) over reach
            ), filed as materialized ({_FILES}
            ), stated as (
              select own,currency,paid,amount,utc,moment,number,held,other,called,file,count(*) n from wanted join filed using(id) group by all
            ), reached as (select *,count(distinct file) over reach files from stated window reach as {reach}
            ), alone as (
              select * exclude(file,files,n) from reached group by all having any_value(files)>count(*) or min(n)<max(n)
            )
            select l.* exclude(held),f.files from legs l join alone using(own,currency,paid,amount,utc,moment,number,held,other,called)
            join (select id,list(file order by file) files from filed group by id) f on f.id=l.id""", [case_id, case_id, case_id])
    return legs, {row["id"]: set(row.pop("files")) for row in legs}


def _day_legs(case_id):
    """``(rows, {id: files})`` of the books that stand under several own numbers (``standing_ledger_identities``): the flows
    with another of their ``book``, side, amount and currency at their clock exactly a day before or after."""
    from .same_side_pairs import _book, _spelled, _standing_flows
    books = db.q_raw("""select member,ledger from standing_ledger_identities where case_id=?
        union select ledger,ledger from standing_ledger_identities where case_id=?""", [case_id, case_id])
    if not books:
        return [], {}
    legs = db.q_raw(f"""
            with legs as materialized (
              select id,ledger book,self_account own,coalesce(currency,'') currency,payer_account=self_account paid,amount,balance,
                     trade_time_utc is not null utc,{_MOMENT} moment,trade_time wall,trim(coalesce(trade_no,'')) number,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') other,
                     coalesce(trim(case when payer_account=self_account then payee_name else payer_name end),'') called,
                     trim(coalesce(summary,'')) summary
              from {_spelled(case_id, _book(case_id))} join (select unnest(?::varchar[]) self_account,unnest(?::varchar[]) ledger) using(self_account)
              where case_id=? and amount<>0 and trade_time is not null and self_account in (payer_account,payee_account)
                and coalesce(payer_account,'')<>coalesce(payee_account,'')
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), moments as (select distinct book,currency,paid,amount,utc,moment from legs
            ), wanted as materialized (
              select * from legs semi join (select m.* from moments m semi join (
                  select * replace(moment+interval 1 day as moment) from moments union all select * replace(moment-interval 1 day as moment) from moments) n
                using(book,currency,paid,amount,utc,moment)) using(book,currency,paid,amount,utc,moment)
            ), filed as materialized ({_FILES})
            select l.*,f.files from wanted l join (select id,list(file order by file) files from filed group by id) f on f.id=l.id""",
                    [*map(list, zip(*((row["member"], row["ledger"]) for row in books))), case_id, case_id, case_id])
    return legs, {row["id"]: set(row.pop("files")) for row in legs}


def _far_legs(case_id):
    """``(rows, {id: files})``: the flows with another of their book, side, amount and currency more than a day before or after
    that bears their number or their balance."""
    from .same_side_pairs import _book, _spelled, _standing_flows
    legs = db.q_raw(f"""
            with members as (select member,ledger from standing_ledger_identities where case_id=?
              union select ledger,ledger from standing_ledger_identities where case_id=?),
            legs as materialized (
              select id,coalesce(m.ledger,f.self_account) book,self_account own,coalesce(currency,'') currency,payer_account=self_account paid,amount,balance,
                     trade_time_utc is not null utc,{_MOMENT} moment,trade_time wall,trim(coalesce(trade_no,'')) number,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') other,
                     coalesce(trim(case when payer_account=self_account then payee_name else payer_name end),'') called,
                     trim(coalesce(summary,'')) summary
              from {_spelled(case_id, _book(case_id))} f left join members m on m.member=f.self_account
              where case_id=? and coalesce(self_account,'')<>'' and amount<>0 and trade_time is not null and self_account in (payer_account,payee_account)
                and coalesce(payer_account,'')<>coalesce(payee_account,'')
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), wanted as materialized (
              select id from legs where length(regexp_replace(number,'[^0-9]','','g'))>={FAR_DIGITS}
                window same as (partition by book,currency,paid,amount,number)
                qualify max(moment) over same-min(moment) over same>interval 1 day
              union select id from legs where balance<>0
                window same as (partition by book,currency,paid,amount,balance)
                qualify max(moment) over same-min(moment) over same>interval 1 day
            ), filed as materialized ({_FILES})
            select l.*,f.files from legs l join (select id,list(file order by file) files from filed group by id) f on f.id=l.id""",
                    [case_id] * 5)
    return legs, {row["id"]: set(row.pop("files")) for row in legs}


def _second(row):
    return row["moment"].replace(microsecond=0)


def _finer(one, other):
    """Whether the two write one second, one of them with a fraction and the other without."""
    return _second(one) == _second(other) and (one["moment"].microsecond == 0) != (other["moment"].microsecond == 0)


def _dated(row):
    """Whether the row states no time of its day."""
    return not row["utc"] and row["moment"].time() == time.min


def _clockless(row):
    """Whether the time of a row is only the bound of its day."""
    return row["moment"].time() in (time.min, time(23, 59, 59))


def _crossed(one, other):
    """Whether only one of the two writes its time with an offset."""
    return one["utc"] != other["utc"]


def _one_clock(one, other):
    """Whether only one of two rows writes an offset and both write one second: in China's time, or by the clocks alone."""
    return _crossed(one, other) and (_second(one) == _second(other) or one["wall"].replace(microsecond=0) == other["wall"].replace(microsecond=0))


def _comparable(one, other):
    """Whether the times of two rows, the earlier first, are two and at most a day apart. A row that states only its day
    is compared with the rows of that day elsewhere (``same_side_pairs._dated``, ``_half_timed``)."""
    if _crossed(one, other):
        return other["moment"] - one["moment"] < WITHIN
    return timedelta(0) < other["moment"] - one["moment"] <= WITHIN and (
        one["moment"].date() != other["moment"].date() or not _dated(one) or _finer(one, other))


def _next_day(one, other):
    """Whether two rows, the earlier first, write one clock on two days that follow each other (ruling of 2027-01-02): one
    bank system posts a late payment on its own day, another on the next."""
    return other["moment"] - one["moment"] == WITHIN and not _crossed(one, other)


def _long(number):
    """Whether a number has as many digits as one a bank issues, without the letters and zeros before them."""
    return len(re.sub(r"\D", "", re.sub(r"^\D*0*", "", number))) >= account_identity.ISSUED_DIGITS


class _Slot:
    """The rows of one own account, side, amount and currency, and in which files each has its twin: a row of the very same
    moment that may be it. One row is the twin of one: two payments of a second beside one leave the second alone."""

    def __init__(self, rows, files):
        self.rows, self.files = sorted(rows, key=lambda row: (row["moment"], row["id"])), files
        # ``firm``: the twins but for two long numbers that differ, which tell two payments on following days apart.
        self.twins, self.firm = defaultdict(set), defaultdict(set)
        moments = defaultdict(lambda: defaultdict(list))
        for row in self.rows:
            for file in files[row["id"]]:
                moments[row["utc"], row["moment"]][file].append(row)  # Beside an offset nothing but ``_tell`` shows a twin.
        for placed in moments.values():
            for here, there in combinations(sorted(placed), 2):
                left = [row for row in placed[here] if there not in files[row["id"]]]
                right = [row for row in placed[there] if here not in files[row["id"]]]
                self._pair(left, right, here, there)

    def _pair(self, left, right, here, there):
        free = defaultdict(list)
        for row in reversed(right):
            free[_mark(row)].append(row)
        rest = []
        for row in left:
            if free.get(_mark(row)):
                self._meet(row, free[_mark(row)].pop(), here, there)
            else:
                rest.append(row)
        for row in rest:
            if beside := next((rows for rows in free.values() if rows and _alike(row, rows[-1])), None):
                self._meet(row, beside.pop(), here, there)

    def _meet(self, row, other, here, there):
        self.twins[row["id"]].add(there)
        self.twins[other["id"]].add(here)
        if not (_long(row["number"]) and _long(other["number"]) and row["number"].lstrip("0") != other["number"].lstrip("0")):
            self.firm[row["id"]].add(there)
            self.firm[other["id"]].add(here)

    def loose(self, row, other):
        """Whether no file states both rows and neither has its twin in a file of the other."""
        ours, theirs, twins = self.files[row["id"]], self.files[other["id"]], self.firm if _next_day(row, other) else self.twins
        return ours.isdisjoint(theirs) and twins[row["id"]].isdisjoint(theirs) and twins[other["id"]].isdisjoint(ours)

    def open(self):
        """Whether rows of two files are left that have no twin in the other."""
        places = {file for row in self.rows for file in self.files[row["id"]]}
        left = {(file, there) for row in self.rows for file in self.files[row["id"]]
                for there in places - self.files[row["id"]] - self.twins[row["id"]]}
        return any((there, here) in left for here, there in left)


# The words a row that takes a payment back says of itself; another word beside one (冲正后重发, 冲销借款) says something else.
_PLAIN = re.compile("(?:转账|转帐|交易)?(?:" + "|".join(sign.REVERSAL_WORDS) + ")(?:交易)?")
_AGAIN = re.compile("[重补補再]")


def _plain(text):
    """Whether cells say that the row takes a payment back, and none of them says more of a reversal or a new payment."""
    cells = [cell.strip() for cell in text.split("；") if cell.strip()]
    return any(map(_PLAIN.fullmatch, cells)) and not any(
        _AGAIN.search(cell) or not _PLAIN.fullmatch(cell) and (sign.reversal(cell) or sign.offset(cell)) for cell in cells)


def _undone(first, second):
    """Whether the balance after the second row is the one before the first: the account moved and came back."""
    return None not in (first["written"], second["written"]) and second["written"] == first["written"] + (
        first["amount"] if first["paid"] else -first["amount"])


def _taken_back(slot, books, one, other):
    """Whether the later of two rows takes a payment back, and of all rows before it only the earlier may be that payment.
    Where the two write one number, that is what tells which rows may be, however long before. A row that says in any way that
    it reverses or offsets takes back the payment whose balance it undoes."""
    first, second = (one, other) if one["moment"] <= other["moment"] else (other, one)
    number = second["number"] if first["number"] == second["number"] else ""
    restored = first["back"] is None and second["back"] is not None and _undone(first, second)
    # A restored balance is evidence of a return, not of which of several
    # possible originals the later row reverses.
    if first["back"] or not (restored or second["back"] == "word" or second["back"] == "minus" and number):
        return False
    if number and any(moment < second["moment"] and moment != first["moment"] for moment in books.numbered[second["own"], second["paid"], number]):
        return False
    return not any(row["id"] != first["id"] and not row["back"] and second["moment"] - WITHIN < row["moment"] <= second["moment"]
                   and (not number or row["number"] == number)
                   and not (row["moment"] == first["moment"] and _alike(row, first) and slot.files[row["id"]].isdisjoint(slot.files[first["id"]]))
                   for row in slot.rows)


def _mark(row):
    return row["number"], row["balance"], row["other"], row["called"]


def _marked(row):
    """``_mark`` with all that tells how a row is weighed against another."""
    return *_mark(row), row.get("kinds")


@lru_cache(maxsize=100_000)
def _party(one, other):
    return account_identity.same_party(one, other)


def _counted(one, other):
    """Whether the number of one of the two is no number of the bank's own, or the two are of unlike kinds
    (``same_side_pairs._two_of_a_kind``): two that differ then tell nothing."""
    from .same_side_pairs import _two_of_a_kind
    return one["counter"] or other["counter"] or bool(one["number"] and other["number"]) and "kinds" in one and "kinds" in other and not _two_of_a_kind(one["kinds"], other["kinds"])


def _vouched_apart(one, other):
    """Whether a row whose voucher stands in for its number states another voucher, or another number of one kind, than the other."""
    from .same_side_pairs import _two_of_a_kind
    return not (one["number"] and other["number"]) and "kinds" in one and "kinds" in other and _two_of_a_kind(one["kinds"], other["kinds"], issued=True)


def _alike(one, other):
    """Whether nothing that both rows write tells them apart."""
    return not _vouched_apart(one, other) and not any(one[field] not in ("", None) and other[field] not in ("", None) and one[field] != other[field]
                   for field in (("balance",) if _counted(one, other) else ("number", "balance"))) and _party((one["other"], one["called"]), (other["other"], other["called"])) != "apart"


class _Books:
    """What the files of the accounts in question show as a whole."""

    def __init__(self, case_id, slots):
        from .same_side_pairs import _book, _spelled, _standing_flows
        owns = sorted({row["own"] for slot in slots for row in slot.rows})
        setup = f"""
            with wanted as materialized (
              select id,self_account own,coalesce(currency,'') currency,payer_account=self_account paid,amount,balance,
                     {_MOMENT} moment,trim(coalesce(trade_no,'')) number
              from {_spelled(case_id, _book(case_id))} where case_id=? and self_account in (select unnest(?::varchar[]))
                and trade_time is not null and amount<>0 and id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), filed as materialized ({_FILES}), placed as materialized (select w.*,f.file from filed f join wanted w using(id))"""
        given = [case_id, owns, case_id, case_id]
        # ``moves``: the balances of the file say something: they do not stand still while money moves.
        self.spans, self.moves = {}, set()
        for row in db.q_raw(setup + """ select own,file,min(moment) first,max(moment) last,count(distinct balance) balances,count(*) n
                from placed group by all""", given):
            self.spans[row["own"], row["file"]] = row["first"], row["last"]
            if row["balances"] > 1 or row["n"] == 1:
                self.moves.add((row["own"], row["file"]))
        numbered = sorted({row["own"] for slot in slots if any(row["number"] for row in slot.rows) for row in slot.rows})
        lists, self.numbered = defaultdict(list), defaultdict(set)
        for row in db.q_raw(setup + " select own,file,moment,paid,number from placed where number<>''",
                            [case_id, numbered, case_id, case_id]) if numbered else ():
            lists[row["own"], row["file"]].append((row["moment"], row["paid"], row["number"]))
            self.numbered[row["own"], row["paid"], import_posting_overlap.stated_trade_no({"trade_no": row["number"]})].add(row["moment"])
        # In each file by itself: the other file writes the same number at another time.
        # ``single``: the long numbers a file writes once, whether or not they follow the time there.
        self.issued, self.single, self.stands = {}, {}, {}
        for place, listed in lists.items():
            stands = defaultdict(int)
            for _, _, number in listed:
                stands[number] += 1
            self.stands[place] = stands
            self.issued[place] = {number for number in account_identity.issued_numbers(listed) if stands[number] == 1}
            self.single[place] = {number for number, count in stands.items()
                                  if count == 1 and _long(number)}
        self.back = defaultdict(list)
        for row in db.q_raw(setup + """ select distinct p.own,p.currency,p.paid,p.amount,p.moment from placed p
                join (select unnest(?::varchar[]) own,unnest(?::boolean[]) paid,unnest(?::decimal(38,2)[]) amount) k
                  on k.own=p.own and k.amount=p.amount and k.paid<>p.paid""",
                            [*given, *map(list, zip(*sorted({(row["own"], row["paid"], row["amount"]) for slot in slots for row in slot.rows})))]):
            self.back[row["own"], row["currency"], not row["paid"], row["amount"]].append(row["moment"])

    def alone(self, row, files):
        """Whether the row bears a long number that a file of it writes once."""
        return any(row["number"] in self.single.get((row["own"], file), ()) for file in files[row["id"]])

    def once(self, row, files):
        """Whether the row bears a number that a file of it writes once, however short."""
        return any(self.stands.get((row["own"], file), {}).get(row["number"]) == 1 for file in files[row["id"]])

    def moving(self, row, files):
        return any((row["own"], file) in self.moves for file in files[row["id"]])

    def both_days(self, one, other, files):
        """Whether every file of either row covers the time of the other, so that it would list a second payment there."""
        return all((span := self.spans.get((row["own"], file))) and span[0] <= beside["moment"] <= span[1]
                   for row, beside in ((one, other), (other, one)) for file in files[row["id"]])

    def overlap(self, one, other, files):
        """Whether each of the two rows lies within the time a file of the other covers, but for the reach."""
        def within(row, place):
            span = self.spans.get((row["own"], place))
            return span and span[0] - CLOSE <= row["moment"] <= span[1] + CLOSE
        return any(within(one, there) and within(other, here) for here in files[one["id"]] for there in files[other["id"]])

    def came_back(self, one, other):
        """Whether as much moved the other way between the two rows: a payment, its return and the payment made again."""
        return any(one["moment"] <= at <= other["moment"] for own in {one["own"], other["own"]}
                   for at in self.back.get((own, one["currency"], one["paid"], one["amount"]), ()))


def _tell(one, other, books, files):
    """(what the two rows share, whether it proves one payment), or None for two payments. ``one`` is the earlier. How
    far apart rows may be that share the time alone is told in ``_matched``."""
    from .same_side_pairs import _number_text
    numbers = _number_text(one["number"], other["number"])
    balances = [row["balance"] if books.moving(row, files) else None for row in (one, other)]
    apart = None not in balances and balances[0] != balances[1]
    even = None not in balances and balances[0] == balances[1] != 0
    party = _party((one["other"], one["called"]), (other["other"], other["called"]))
    real = numbers == "same" and all(any(row["number"] in books.issued.get((row["own"], file), ()) for file in files[row["id"]])
                                     for row in (one, other))
    if _next_day(one, other):
        # What is paid at one time every day leaves another balance, number or party. What is left is proved or asked.
        single = all(books.alone(row, files) for row in (one, other))
        once = numbers == "same" and single
        if numbers == "distinct" and (single or not _counted(one, other)) or _vouched_apart(one, other) or apart or party == "apart":
            return None
        if not (once or even):
            # Both files cover both days and each writes the payment on one of them: they cannot both be whole.
            return (TIME, False) if not _clockless(one) and books.both_days(one, other, files) else None
        proved = (once and even and party == "same" and not _clockless(one) and books.both_days(one, other, files)
                  and not books.came_back(one, other))
        return BOTH if once and even else NUMBER if once else BALANCE, proved
    if numbers == "distinct" and not _counted(one, other) or _vouched_apart(one, other):
        return (BALANCE, False) if even else None
    if real and even:
        return BOTH, not books.came_back(one, other)
    if _one_clock(one, other) and (real or even):
        return NUMBER if real else BALANCE, party != "apart" and not apart and not books.came_back(one, other)
    if not real and (apart or party == "apart"):
        # A number that is a counter's or a batch's outweighs neither another balance nor another counterparty.
        return None
    kind = NUMBER if real else BALANCE if even else TIME
    if _finer(one, other) and not apart and not _crossed(one, other):
        # As two rows of one second: what only one of them writes, or both write otherwise, is asked.
        return kind, party == "same" and (kind != TIME or not (
            numbers != "same" and (one["number"] or other["number"]) or balances != [None, None]
            or one["summary"] and other["summary"] and one["summary"] != other["summary"]))
    return kind, False


def _far_apart(slot, books):
    """``_matched`` for rows more than a day apart: nothing proves them one, so each is asked beside the nearest it may be."""
    files, found, alike, nights = slot.files, {}, defaultdict(list), {(row["moment"], row["balance"]) for row in slot.rows}
    places = {file for row in slot.rows for file in files[row["id"]]}

    def covered(one, other, how):
        """Whether a file of both rows, or of any, covers the time of the other and lacks it: a shorter copy of one says nothing."""
        return how(any((span := books.spans.get((row["own"], file))) and span[0] <= beside["moment"] <= span[1] for file in files[row["id"]])
                   for row, beside in ((one, other), (other, one)))

    def nightly(one, other):
        """Whether a payment of this balance stands at this clock on every day between: one file dates the whole run a day later,
        so that of each night but the first and the last both files have a row."""
        return one["balance"] and one["moment"].time() == other["moment"].time() and all(
            (one["moment"] + day * timedelta(days=1), one["balance"]) in nights for day in range(1, (other["moment"] - one["moment"]).days))

    for row in slot.rows:
        if places <= files[row["id"]] | slot.twins[row["id"]]:
            continue  # Every file has it.
        if len(re.sub(r"\D", "", row["number"]).lstrip("0")) >= FAR_DIGITS and (not row["counter"] or books.once(row, files)):
            alike[NUMBER, row["number"].lstrip("0")].append(row)
        if row["balance"] and books.moving(row, files):
            alike[BALANCE, row["balance"]].append(row)
    for (kind, _), listed in alike.items():
        moments = [row["moment"] for row in listed]
        for one in listed:
            start = bisect_right(moments, one["moment"] + WITHIN)
            # The nearest first; of rows that come back again and again a few are enough.
            for other in islice((other for other in islice(listed, start, start + WEIGHED) if slot.loose(one, other)), FAR_WEIGHED):
                balances = [row["balance"] if books.moving(row, files) else None for row in (one, other)]
                even = None not in balances and balances[0] == balances[1] != 0
                if ((one["id"], other["id"]) in found or None not in balances and not even
                        or kind == BALANCE and one["number"] and other["number"] and one["number"].lstrip("0") != other["number"].lstrip("0")
                        and (all(books.alone(row, files) for row in (one, other)) or not _counted(one, other))
                        or not (kind == NUMBER and even) and not covered(one, other, all) and not (
                            even and covered(one, other, any) and nightly(one, other))
                        or _vouched_apart(one, other) or _party((one["other"], one["called"]), (other["other"], other["called"])) == "apart"
                        or _taken_back(slot, books, one, other)):
                    continue
                found[one["id"], other["id"]] = one, other, BOTH if kind == NUMBER and even else kind
    rank, met, chosen = {BOTH: 0, NUMBER: 1, BALANCE: 2}, set(), []
    # A whole run of nights goes before a nearer row: after a Friday the print of Saturday is no print of Monday's payment.
    for one, other, kind in sorted(found.values(), key=lambda entry: (rank[entry[2]], not nightly(*entry[:2]), entry[1]["moment"] - entry[0]["moment"],
                                                                      entry[0]["moment"], entry[0]["id"], entry[1]["id"])):
        ends = {(row["id"], file) for row, beside in ((one, other), (other, one)) for file in files[beside["id"]]}
        if met.isdisjoint(ends):
            met.update(ends)
            chosen.append((one, other, kind, False))
    return chosen


def _matched(slot, books, days=False):
    """``(one, other, kind, whether it is proved)``: of the rows of a slot each one's partner in each other file: those
    that share most first, the nearest of them; rows that share the time alone in its order, so that a clock that is late
    meets its own rows. ``days``: only rows one day apart."""
    files, met, chosen, alike = slot.files, set(), [], defaultdict(list)

    def take(one, other, told):
        ends = {*((one["id"], file) for file in files[other["id"]]), *((other["id"], file) for file in files[one["id"]])}
        if met.isdisjoint(ends):
            met.update(ends)
            chosen.append((one, other, *told))

    for row in slot.rows:
        if any(row["number"] in books.issued.get((row["own"], file), ()) for file in files[row["id"]]):
            alike["number", row["number"].lstrip("0")].append(row)
        if row["balance"] and books.moving(row, files):
            alike["balance", row["balance"]].append(row)
        if books.alone(row, files):
            alike["single", row["number"].lstrip("0")].append(row)
        if not _clockless(row):
            alike["clock", row["moment"].time()].append(row)
    found, clocks_alone = {}, []
    for listed in alike.values():
        for at, row in enumerate(listed):
            weighed = 0
            for later in islice(listed, at + 1, None):
                if later["moment"] - row["moment"] > WITHIN or weighed == WEIGHED:
                    break
                if (_next_day if days else _comparable)(row, later) and slot.loose(row, later) and not _taken_back(slot, books, row, later):
                    weighed += 1
                    if (told := _tell(row, later, books, files)) and told[0] != TIME:
                        found[row["id"], later["id"]] = row, later, told
                    elif told and _next_day(row, later):
                        clocks_alone.append((row, later, told))
    if not days and len({row["utc"] for row in slot.rows}) > 1:
        # One clock, or the day alone beside a time of that day: however far apart the offset sets them.
        clocks = defaultdict(list)
        for row in slot.rows:
            for clock in {_second(row), row["wall"].replace(microsecond=0), *([row["moment"].date()] if row["utc"] or _dated(row) else ())}:
                clocks[clock].append(row)
        for listed in clocks.values():
            bare, zoned = ([row for row in listed if row["utc"] is utc] for utc in (False, True))
            for row, later in islice(((one, other) if one["moment"] <= other["moment"] else (other, one) for one in zoned for other in bare), ORDERED):
                if (row["id"], later["id"]) not in found and slot.loose(row, later) and not _taken_back(slot, books, row, later) and (
                        told := _tell(row, later, books, files)):
                    found[row["id"], later["id"]] = row, later, told
    rank = {BOTH: 0, NUMBER: 1, BALANCE: 2, TIME: 3}
    for entry in sorted(found.values(), key=lambda entry: (rank[entry[2][0]], not entry[2][1], entry[1]["moment"] - entry[0]["moment"],
                                                           entry[0]["moment"], entry[0]["id"], entry[1]["id"])):
        take(*entry)

    places = defaultdict(list)
    for row in slot.rows:
        for file in files[row["id"]]:
            places[file].append(row)
    said = {}

    def told(one, other):
        """What two rows close in time share, or None. What they write is weighed once for all rows that write it."""
        first, second = (one, other) if (one["moment"], one["id"]) <= (other["moment"], other["id"]) else (other, one)
        if not _comparable(first, second) or second["moment"] - first["moment"] > CLOSE or _taken_back(slot, books, first, second):
            return None
        if _finer(first, second):
            return (found := _tell(first, second, books, files)) and found[0] == TIME and found or None
        key = _marked(first), _marked(second), first["placed"], second["placed"]
        if key not in said:
            said[key] = (found := _tell(first, {**second, "moment": first["moment"]}, books, files)) and found[0] == TIME and (TIME, False) or None
        return said[key] and books.overlap(first, second, files) and said[key] or None

    for here, there in () if days else combinations(sorted(places), 2):
        left, right = ([row for row in places[one] if other not in files[row["id"]] and other not in slot.twins[row["id"]]
                        and (row["id"], other) not in met] for one, other in ((here, there), (there, here)))
        for ours, theirs in (part for payees in _by_party(left, right) for part in _stretches(*payees)):
            for one, other in (_in_line if len(ours) * len(theirs) <= ORDERED else _in_turn)(ours, theirs, told):
                first, second = (one, other) if (one["moment"], one["id"]) <= (other["moment"], other["id"]) else (other, one)
                take(first, second, told(one, other))
    # Last what shares its clock alone, a day apart: a row of the same day is the nearer one.
    for entry in clocks_alone:
        take(*entry)
    return chosen


def _by_party(left, right):
    """The rows of two files in parts whose counterparties are shown to be others: each part keeps an order of its own."""
    parts = []
    for party in dict.fromkeys((row["other"], row["called"]) for row in (*left, *right)):
        near = [part for part in parts if any(_party(party, other) != "apart" for other in part)]
        parts = [part for part in parts if part not in near] + [{party}.union(*near)]
    if len(parts) == 1:
        return [(left, right)]
    place = {party: at for at, part in enumerate(parts) for party in part}
    sides = [([], []) for _ in parts]
    for at, rows in enumerate((left, right)):
        for row in rows:
            sides[place[row["other"], row["called"]]][at].append(row)
    return [part for part in sides if all(part)]


def _stretches(left, right):
    """The rows of two files in parts farther than ``CLOSE`` from each other."""
    part, last = ([], []), None
    for row, side in merge(((row, 0) for row in left), ((row, 1) for row in right), key=lambda entry: entry[0]["moment"]):
        if last is not None and row["moment"] - last > CLOSE:
            if all(part):
                yield part
            part = [], []
        part[side].append(row)
        last = row["moment"]
    if all(part):
        yield part


def _in_line(left, right, told):
    """The most pairs of two files' rows that keep the order of both, and of those the nearest together."""
    # best[j]: (pairs, less their distance, the pairs) of the rows so far of the one file and the first j of the other.
    best = [(0, timedelta(0), None)] * (len(right) + 1)
    for one in left:
        line = [best[0]]
        for at, other in enumerate(right):
            now = max(line[at], best[at + 1], key=lambda state: state[:2])
            if best[at][0] + 1 >= now[0] and told(one, other):
                count, less, before = best[at]
                now = max(now, (count + 1, less - abs(other["moment"] - one["moment"]), ((one, other), before)), key=lambda state: state[:2])
            line.append(now)
        best = line
    taken, chain = [], best[-1][2]
    while chain:
        entry, chain = chain
        taken.append(entry)
    return taken[::-1]


def _in_turn(left, right, told):
    """Each row of the one file with the first of the other that it may be and that is still free: for rows too many to
    weigh in every order. No row is left alone beside a free one it may be."""
    waiting, at, taken = {}, 0, []
    for one in left:
        while at < len(right) and right[at]["moment"] - one["moment"] <= CLOSE:
            waiting.setdefault((_marked(right[at]), right[at]["placed"]), deque()).append(right[at])
            at += 1
        for mark, rows in list(waiting.items()):
            while rows and one["moment"] - rows[0]["moment"] > CLOSE:
                rows.popleft()
            if not rows:
                del waiting[mark]
        fitting = [rows for rows in waiting.values() if told(one, rows[0])]
        if fitting:
            taken.append((one, min(fitting, key=lambda rows: (rows[0]["moment"], rows[0]["id"])).popleft()))
    return taken


def _backs(case_id, rows):
    """{flow: how a file writes that it takes a payment back}: "word" for 冲正 and nothing else of it, "minus" for 冲账 with
    a minus, "" for any other wording of a reversal, no entry for a row that says none."""
    found = {}
    for row in db.q_raw(f"""
            select fs.flow_id,json_extract_string(r.details_json,'$.{sign.ROLE_FIELD}') as role,json_extract_string(r.details_json,'$.{sign.POSTING_FIELD}') posting
            from (select unnest(?::bigint[]) id) l join flow_sources fs on fs.case_id=? and fs.flow_id=l.id
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where r.disposition in ('imported','duplicate') and contains(r.details_json,'"{sign.POSTING_FIELD}"')""", [sorted(rows), case_id]):
        posting = sign.read_posting(row["posting"]) or {}
        if row["role"] == "reversal" and not posting.get("offset"):
            found[row["flow_id"]] = "word" if _plain(rows[row["flow_id"]]["summary"]) else ""
        elif posting.get("offset"):
            found[row["flow_id"]] = "minus" if posting["sign"] == "-" else ""
    return found


def pairs(case_id, bank=None):
    """Every ``Pair`` of the case. A book under two own numbers is compared as one where its prints date a payment a day
    apart: the ledger comparison (``account_identity``) joins only two of three days."""
    return [*_paired(case_id, *_legs(case_id), bank), *_paired(case_id, *_day_legs(case_id), bank, days=True),
            *_paired(case_id, *_far_legs(case_id), bank, far=True)]


def _paired(case_id, legs, files, bank, days=False, far=False):
    """The ``Pair``s of these rows. ``days``: of the rows of one ``book`` one day apart those of two own numbers alone. ``far``:
    of the rows of one ``book`` those more than a day apart."""
    from .same_side_pairs import _BankNumbers, _filled, _number_text, _vouched, _zeros_alone
    listed = defaultdict(list)
    for row in legs:
        # Told below, for the rows that are left: until then a number that differs makes no twin.
        row["counter"] = False
        listed[row["book" if days or far else "own"], row["currency"], row["paid"], row["amount"]].append(row)
    slots = [slot for rows in listed.values() if (slot := _Slot(rows, files)).open()]
    if not slots:
        return []
    rows = {row["id"]: row for slot in slots for row in slot.rows}
    _filled(case_id, list(rows.values()))
    zeros = _zeros_alone(case_id, {row["id"] for row in rows.values() if row["balance"] == 0})
    vouched = _vouched(case_id, {row["id"] for row in rows.values() if row["number"]})
    bank = bank or _BankNumbers(case_id)
    bank.read({row["own"] for row in rows.values() if row["number"]})
    backs = _backs(case_id, rows)
    for row in rows.values():
        row["back"] = backs.get(row["id"])
        number = import_posting_overlap.stated_trade_no({"trade_no": row["number"]})
        row["stated"] = number if number.strip("0") else ""
        row["number"] = row["stated"] if row["id"] not in vouched else ""
        row["written"] = row["balance"] = None if row["id"] in zeros else row["balance"]
        row["counter"] = bool(row["number"]) and not bank.issued(row["own"], row["number"], row["moment"])
        row["placed"] = frozenset(files[row["id"]])
    numbered = [row for slot in slots if len({row["stated"] for row in slot.rows} - {""}) > 1 for row in slot.rows if row["stated"]]
    bank.read_kinds(row["id"] for row in numbered)
    for row in numbered:
        row["kinds"] = bank.kinds[row["id"]]
    slots = [slot for one in slots if (slot := _Slot(one.rows, files)).open()]
    if not slots:
        return []
    books = _Books(case_id, slots)
    return [Pair(min(one["id"], other["id"]), max(one["id"], other["id"]), kind, proved, other["moment"] - one["moment"],
                 _number_text(one["stated"], other["stated"]) == "distinct" and (_counted(one, other) or not bank.of_a_kind(one["id"], other["id"])),
                 _party((one["other"], one["called"]), (other["other"], other["called"])) == "same")
            for slot in slots for one, other, kind, proved in (_far_apart(slot, books) if far else _matched(slot, books, days))
            if not days or one["own"] != other["own"]]


def own_prints(case_id):
    """``(pairs, rows)``: the pairs of two files that name one counterparty. Such a row is no print of a payment to another one."""
    from .same_side_pairs import _rows
    near = {pair[:2] for pair in pairs(case_id) if pair.named and pair.apart <= WITHIN}
    return near, _rows(case_id, {flow_id for pair in near for flow_id in pair}) if near else {}


def compared(case_id, bank=None):
    """``(full, {partial: the time between}, rows)`` for ``same_side_pairs._groups``: one payment by rule, and what is asked. Rows of sources
    that keep their own rules, that bear a verified voucher or belong to a confirmed event stay as they are."""
    from .same_side_pairs import _confirmed, _numbers_differ, _rows
    if not (near := pairs(case_id, bank)):
        return set(), {}, {}
    flows = {flow_id for pair in near for flow_id in pair[:2]}
    rows, confirmed = _rows(case_id, flows), _confirmed(case_id, flows)
    full, partial = set(), {}
    for pair in near:
        ends = pair[:2]
        if confirmed.intersection(ends) or any(not rows.get(flow_id) or any(not row["kind"] or row["verified"] for row in rows[flow_id])
                                                for flow_id in ends):
            continue
        both = [rows[flow_id] for flow_id in ends]
        if any(left["scope"] and right["scope"] and left["scope"] != right["scope"] for left in both[0] for right in both[1]):
            continue
        differ = _numbers_differ(*both, counted=pair.counted)
        if differ and pair.kind == TIME:
            continue
        if pair.one and not differ:
            full.add(ends)
        else:
            partial[ends] = min(pair.apart, partial.get(ends, pair.apart))
    return full, partial, {flow_id: rows[flow_id] for pair in full | partial.keys() for flow_id in pair}
