"""Two-ledger mirrors: one transfer booked in the payer's and the payee's ledger.

A pair is a display and statistics fold, never an event confirmation. Both
original records stay untouched; withdrawing either source dissolves the pair
on the next rebuild. Rules (ticket P0-1, restoring the v0.1.14 graph rule):

The numbered rules below describe the historical matcher. Current rebuilds use
proved (v21); v22 also compares exact reciprocal directory account claims via
mirror_relations, without changing the records' own ledger keys. Version 23
checks explicit contradictory instructions and reconciles the order of
independently proved short-window and three-day pairs. Version 28 treats
local serials as leads only: a unique complete assignment still needs
closed ledgers unless the postings have separate source proof.

1. Same payer, payee, positive amount, ISO currency and time basis; one record
   from each endpoint's own ledger (self_account is exactly that endpoint).
   Records within one ledger never pair. Each record pairs at most once.
2. Timed records pair within 120 seconds (seconds truncated). The earlier
   record is kept, the later one folded.
   Two records that both declare a scoped event reference of the same scope
   (issuer, channel, business scope) with different numbers are two orders
   of one numbering authority and never pair by rule. What the summaries say
   decides nothing here (v34): in a pending group, two different order numbers
   (订单号, 支付订单, ORDER NO ...) of one shape only lower the score. A bank's
   own serial, voucher or teller numbers never block.
3. Remaining records pair on the same source date when at least one side has
   date precision only, unless that date is the first or last day of either
   ledger's coverage. The timed record is kept.
3a. Remaining records within 3 natural days of each other fold when each is
   the other's only candidate there, by the same time basis (the three-day
   rule, F35 ruling P2; see _three_day). Records within 10 natural days are
   otherwise registered for judgment; further apart they are two payments.
4. Within each rule the pairs are a maximum matching of the records the rule
   allows to pair (v8): a contradicting pair never takes a record that another
   pair needs. Among maximum matchings, pairs naming one number come first,
   then the nearest clocks, then pairs that do not cross either ledger's own
   posting order (a declared 记账顺序号, else the order the balance chain
   proves (v18), else balances that chain). Physical
   row order and record IDs never choose. Where this evidence still leaves a
   choice between records that differ (their clocks, posting places, or
   numbers of a shape both sides write), the rule folds none of them: they
   are left for judgment (see settle). A component over GROUP_LIMIT records
   gets the same answer or, past the work limits, none (v9, see _large).

The kept record's relation counts the transfer: a same-side payment judged
one keeps its own kept record; a tie under rules 2 and 3 goes to the first
original row by content, never to a record ID (_keeping).

Confirmed and conflicting event members never enter: reference proof wins.
User verdicts are facts about pairs of records and apply before these rules
(see pair_facts, _applies and rebuild).
Records a pair contract left pending (bank posting pairs, single-posting
candidates) fold like any other: the rule needs no reference proof.
"""
from __future__ import annotations

from contextlib import nullcontext
from bisect import bisect_left, bisect_right
from array import array
from collections import Counter, defaultdict, deque
from datetime import date, datetime, time, timedelta
from decimal import Decimal, localcontext
from graphlib import CycleError, TopologicalSorter
import hashlib
from itertools import accumulate
import json
import re
import unicodedata

from . import counterparty, db, foreground, mirror_relations, time_precision
from .lazy_value import lazy_value
from .services.import_posting_overlap import is_placeholder as _numberless
from .table_import import _ISO_CURRENCIES

# v30: a model's "same" answer states no card alias (advisor ruling of 2026-12-16).
# v31: a number proves a transfer only when the receipt may follow the payment (posting_order, AHEAD).
# v32: a 120-second pair with a lone record of its relation within LONE_REACH waits with it (lone_nearby).
# v33: more than six records of one time chain when the ledger rebuilt from its balances closes.
# v34: what the summaries say neither folds a pair nor holds one back (ruling of 2026-12-24: the parties write
# them themselves).
# v35: a move inside one account is one posting of its own book and takes no part in another pair (own_transfers).
# v36: another change of 0.2.1.
# v37: a line that states no holder, a product, a card beside the account or its bank otherwise parts no two books
#      (mirror_relations.ledger_claims).
# v38: an unproven reversal mark neither folds a record nor keeps one from folding (_unnamed_marks).
# v39: two books that name each other fold their only payment and receipt when one of them is whole (mirror_mutual);
# a 120-second pair waits where both books lack a row there (_broken), where other rows of the amount do not add up
# (mirror_doubts), or where a lone payment and a lone receipt that far could be the two records' own (_swaps).
# v40: a ledger a source names a credit card or other liability book closes by its debt, where the whole of it
#      proves that its balances are the debt (balance_chain.owed_ledgers).
# v41: payments and receipts two such books write that could be exchanged fold as one group (mutual_group,
# mirror_fold_groups): how many transfers they are is known, not which receipt is whose.
# v42: 120-second pairs at regular intervals, each of which may hold the receipt of the transfer before, wait unless
# one book is whole around them all (_shifted).
# v43: so do same-day pairs.
# v44: a payment and a receipt of one time that name each other under a number of their own fold on that number, whatever
# their balances leave open (mirror_same_number).
# v48: the rules of v40 and those of v39 to v44 as one: a ledger proved to state its debt is whole, or lacks a row, by the debt.
# v49: a record that names no other account waits with the one of the other ledger that names it, never counted apart in
# silence. No number folds two records where one book is proved to lack a row and the other is not proved whole.
# A row counted in a currency nobody knows may be one a ledger lacks (_unposted_rows).
# v50: a payment to a card and the receipt in the book of the card's account are one transfer when they are each
# other's only one (mirror_cards).
# v51: an unknown card is asked about whichever row names it; an answer a later ledger contradicts is asked again; no
# written currency is CNY; a card only the account table ties to a holder is not read past another person's name.
# v52: a mark written with a name neither ties nor parts two records; a card only listed beside an account is asked about.
# v53: two records neither of which names an account wait together when both write one bank number.
# v54: a serial cell without a digit, or of zeros alone, is no number: no evidence for or against a pair in any rule.
# v55: one number, amount and second fold two rows of which one leaves the other end blank (mirror_blank_end).
# v56: every two rows of one bank number, time and amount are asked about; a card one book alone prints settles whose it is.
# v57: v55 holds every print of a payment to its proof and leaves out a move inside one account (v56 named a trial build).
# v58: the \N of a database export names nobody (counterparty.export_null).
# v59: a row that names any number written whole which nothing in the case explains, not a card's alone, is asked about with
# the receipt that answers it (mirror_cards._UNKNOWN); before, both were counted without a word.
# v60: one ledger delivered under several numbers and counted once is one book to the rule of v39, whichever of them the
# other book names (mirror_relations.one_book). A name alone parts no two books that meet on many days (mirror_mutual).
# v61: a number nothing explains, which only one book answers on several days, in several amounts and to several books,
# has its answered payments folded, each by its own receipt (number_proof).
# v62: all lists of one statement are one book to the meeting question, the 120-second rule and the same-number rule. Two
# rows whose balance shows both moved one book raise no question; a row only another list holds needs its gap in the named one.
# v63: a receipt booked later the same day than its payment folds with it, where the two are alone in both books
# (mirror_mutual.LATER_RULE).
# v64: a pair of one day that only one of the two rows ties to the other's book is asked about, also where the other writes
# only a day, no number, or one nothing explains (mirror_cards._same_day); before, both counted without a word.
# v67: two equal transfers whose receipts a clock off by a fixed time places beside each other's payments are not told apart
# by the two minutes; the pair waits (_crossed). Nor does a payment prove a number where its book may hold the true one in a
# sum (mirror_sums). v65 and v66 belong to other changes.
# v69: a pair only its day joins stands where no other row of the amount that may be either half is left over within
# PENDING_DAYS (proved, without_lone); it waits otherwise, and no later rule takes it up. v68 belongs to another change.
# v70: v69 joined with the comparison of whole books (PR 872, 878, 884); no rule of its own.
# v70, beside that: a card the account table gives to one account without a book here is the card of the only book that prints it, where the
# very row of the match prints it (mirror_cards._Step._printed_here).
# v71: a row that names a book by its account, or by a card that book alone prints, is one transfer with the only row of the
# book it can be, where the book's balances prove that it lacks none and nothing shows that it holds transfers in sums
# (mirror_sums), whatever number that row writes, or none (mirror_named).
# v72: v70 and v71 of two changes joined; no rule of its own.
# v73: a row no import posted stands at the time its cell writes, read as an import reads it (table_import._time): one that
# writes 2026年3月2日10:00:00 stood on the 21st beside the pairs it could compete with.
# v74: v72 and v73 of two changes joined; no rule of its own.
# v75: v74 joined with a change of its own number v73: that nobody knows the holder of the only book that prints a card is no
# contradiction to the account table's holder; a name the row writes must then be the table's (mirror_cards._Step._printed_here).
# v76: one payment two books write in unlike amounts, or that only an order number or both remarks tie, is asked about
# (mirror_unequal); before, both counted without a word.
# v77: a pair of that kind that waits behind another open question is noted (mirror_waiting), marked and open with it.
# v78: a receipt a little smaller, where both books name each other in full and no row says why, is asked too.
# v79: v76 of the joined changes together with v77 and v78; no rule of its own.
# v81: the same rules in train 4, whose trials also bore v80.
# v82: a holder the account table does not name is missing, and no contradiction to a name the row writes (_printed_here); under
# one bank number the neighbour a row at the edge of its book has not is no objection (_closed_at_edges).
# v83: nothing two books with a relation may have between them is counted twice in silence, and all of it is one question of the
# couple (mirror_couples). A card the account table alone gives to one account with a book here names that book for mirror_named.
# v84: equal payments between two whole books of which one names the other, as many as receipts and each beside its own, are
# proved as a set by their count (mirror_named._sets). A pair of two books without a relation is asked about where each is the
# only row the other may be: two such pairs within a minute, or one within three seconds (mirror_couples).
# v85: of two books without a relation the other single pairs wait too, in one list of the whole case (mirror_couples.look_alikes).
POLICY = "ledger-mirror-pairs-v85"
# The claim of a model answer that a number is one of a book's, which several pairs are decided by at once.
NUMBER_CLAIM = "NUMBER-SAME"
TOLERANCE = timedelta(seconds=120)
# The same-pair window (F35, ruling P2): within RULE_DAYS natural days the
# only pair folds by rule (_three_day); within PENDING_DAYS the records wait
# for judgment; further apart they are two payments.
RULE_DAYS, PENDING_DAYS = timedelta(days=3), timedelta(days=10)
# Candidates of one record past which the three-day rule reads competition.
RULE_SCAN = 64
GROUP_LIMIT = 64
DAY = timedelta(days=1)
_CURRENCIES_SQL = "(" + ",".join("'" + value + "'" for value in sorted(_ISO_CURRENCIES)) + ")"


def _reversals(case_id):
    """``(reversals, paired)`` of the records S0 marked (F69; table_amount_sign.reversal_marks is the one
    recognition, this module has none of its own).

    ``paired``: the records of a proven reversal pair, both of them: each record a proven mark names and
    the partner its pair row names in the same source table. A proven pair leaves the two-ledger
    candidates together, never one record of it (review of daa92cb). S0 books neither record of a pair it
    proved, so this holds for any carrier or former record that kept them as flows.

    ``reversals``: every other marked record (a reversal whose original is undecided, a possibly reversed
    record). It counts as its ledger reads it. The mark only says that it is in doubt (v38): it folds
    with the record of the other ledger that shares a number with it, on the evidence any pair needs, and
    never on time and amount alone; without such a number it stands in no other pair's way and waits for
    judgment with a dot when the other ledger holds a candidate for it (_unnamed_marks).
    A record S0 did not mark is an ordinary record whatever its text says."""
    from .table_amount_sign import reversal_marks
    marked, partners = {}, []
    # The journal stands on the left: an import holds the right side of a join in memory (_pair_sources).
    for row in db.q_raw("""select fs.flow_id,r.source_id,r.member_path,r.details_json from import_records r
            join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
            where fs.case_id=? and r.disposition<>'removed'
              and (contains(r.details_json,'reversal') or contains(r.details_json,'cancellation_role'))""", [case_id]):
        role, partner, proven = reversal_marks(json.loads(row["details_json"] or "{}"))
        if not role:
            continue
        flow_id = int(row["flow_id"])
        marked[flow_id] = marked.get(flow_id, False) or proven
        if proven and partner is not None:
            partners.append((row["source_id"], row["member_path"], partner))
    paired = {flow_id for flow_id, proven in marked.items() if proven}
    if partners:
        sources, paths, rows = (list(column) for column in zip(*partners))
        paired.update(int(row["flow_id"]) for row in db.q_raw("""
            with wanted as (select unnest(?::varchar[]) source_id,unnest(?::varchar[]) member_path,
                                   unnest(?::bigint[]) source_row)
            select fs.flow_id from wanted w
            join import_records r on r.case_id=? and r.source_id=w.source_id and r.member_path=w.member_path
                and r.source_row=w.source_row and r.disposition<>'removed'
            join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no""",
            [sources, paths, rows, case_id]))
    return set(marked) - paired, paired


def _span(row, dated):
    """The instants a record may stand at: its whole day when it states only its date, else its second."""
    if row["id"] in dated:
        start = datetime.combine(_stamp(row).date(), time.min)
        return start, start + DAY - timedelta(seconds=1)
    return _stamp(row), _stamp(row)


def _meets(rule, row, other, dated=frozenset()):
    """Whether two records of one key may stand in one window of the rule: within TOLERANCE of each other
    for the 120-second and the one-number rule (a date-only record anywhere in its day, the day before or after a window
    across midnight included: second external review of 2026-12-10, items 7 and 8), on one day for the
    same-day rule, within RULE_DAYS days for the three-day rule."""
    if rule in {"120s", "serial"}:
        if row["basis"] != other["basis"]:
            return False
        (low, high), (other_low, other_high) = _span(row, dated), _span(other, dated)
        return other_low - high <= TOLERANCE and low - other_high <= TOLERANCE
    if rule == "same_day":
        return _day(row) == _day(other)
    return abs(_day(other) - _day(row)) <= RULE_DAYS


def _serial(value):
    """A record's bank serial (交易流水号) as evidence, or None for a blank or placeholder one. A cell without a
    digit is a word that stands on every row, never a number (v54); import_posting_overlap says so for every rule."""
    text = unicodedata.normalize("NFKC", value or "").strip().upper()
    if not text or len(set(text)) == 1 or counterparty.is_placeholder(text) or _numberless(text):
        return None
    return text


def _own_number(row):
    """The record's serial cell, or None when its own ledger writes that number on another posting of the
    same side (``number_reused``, v31): such a number is no serial in this case."""
    return None if row.get("number_reused") else row.get("trade_no")


def _evident_serial(value):
    """_serial, unless a short all-digit one (a per-row counter): no evidence about a pair."""
    serial = _serial(value)
    return None if serial is None or serial.isdigit() and len(serial) < 6 else serial


class _Serials:
    """Bank serial evidence about two-ledger pairs (ruling of 2026-12-04 on S2b).

    The serials of two ledgers are their banks' own numbers, so the rules
    pair by time. But when exactly one record of the other ledger on the same
    relation (same ends, amount and currency, within PENDING_DAYS) writes the
    same serial as a record, that is evidence about which record is its
    counterpart: a pair the time rules choose against it (the serial names
    another record) does not fold and waits with a dot; a pair it agrees with
    folds with "the same serial" in its basis."""

    def __init__(self, case_id, rows=None):
        self.case_id = case_id
        self.by_key = defaultdict(list)
        self.rows = {}
        for row in rows if rows is not None else _rule_candidates(case_id):
            self.rows[row["id"]] = row
            if (serial := _serial(_own_number(row))) is not None:
                self.by_key[_rule_key(row), serial].append(row)
        self.notes = {}
        # Records stating only their date (_precision): each spans its day in a 120-second window.
        self.dated = _precision(case_id, list(self.rows.values())) if self.by_key else set()

    def _within(self, rule, row, other):
        """The window of the rule that chose the pair (review of daa92cb): evidence outside it is none."""
        return _meets(rule, row, other, self.dated)

    def _same(self, row, other_side, rule):
        serial = _serial(_own_number(row))
        # A short all-digit serial (a per-row counter) is no evidence against a pair.
        if serial is None or serial.isdigit() and len(serial) < 6:
            return None
        found = [other for other in self.by_key.get((_rule_key(row), serial), ())
                 if other["id"] != row["id"] and other["self_account"] == other_side
                 and self._within(rule, row, other)]
        return found[0] if len(found) == 1 else None

    def against(self, payer, payee, rule="three_day"):
        """The record the serial names, within the rule's own window, instead of this pair's; else None."""
        for row, other, side in ((payer, payee, payee["self_account"]), (payee, payer, payer["self_account"])):
            same = self._same(row, side, rule)
            if same is not None and same["id"] != other["id"]:
                self.notes[frozenset((payer["id"], payee["id"]))] = (row, other, same)
                return same
        return None


def _candidates(case_id):
    """Only keys with records from at least two different own ledgers; never a marked record (_reversals)."""
    reversals, paired = _reversals(case_id)
    return [row for row in _rule_candidates(case_id) if row["id"] not in reversals and row["id"] not in paired]


def _rule_candidates(case_id, books=None):
    return _two_ledger_rows(case_id, books, cross_basis=False)


def _two_ledger_rows(case_id, books, *, cross_basis, numbers=None):
    """Find the complete two-sided keys before expanding the selected observations.

    The proof world admits conflicts and possible matches across time bases.
    Ordinary rule keys require one basis and exclude conflicts. Neither path
    filters out same-side copies before deciding which ledgers meet. ``numbers``:
    those read as one book (``mirror_relations.one_book_source``).
    """
    source, params = mirror_relations.one_book_source(*mirror_relations.comparison_source(books, case_id), numbers)
    key = "payer_account,payee_account,amount,currency"
    excluded = "m.status='confirmed'" if cross_basis else "m.status in ('confirmed','conflict')"
    basis = "case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis"
    if not cross_basis:
        key += ",basis"
    conflict = "" if not cross_basis else """,exists (
            select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
              and m.status='conflict') in_conflict"""
    # The import planner retains the written join order. Building with
    # IDs on the right avoids retaining all display cells during grouping.
    with nullcontext() if db.in_read_snapshot() else db.transaction():
        chosen = db.q_raw(f"""with base as materialized (
                select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
                       {basis}
                from {source} f
                where f.case_id=? and f.amount>0 and f.currency in {_CURRENCIES_SQL}
                  and coalesce(f.payer_account,'')<>'' and coalesce(f.payee_account,'')<>''
                  and f.payer_account<>f.payee_account
                  and f.self_account in (f.payer_account,f.payee_account)
                  and coalesce(f.trade_time_utc,f.trade_time) is not null
                  and not exists (select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                                  and {excluded})
            ), keys as (
                select {key} from base group by all having min(self_account)<>max(self_account)
            ) select b.id from base b join keys k using ({key})""", [*params, case_id])
        if not chosen:
            return []
        return db.q_raw(f"""select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
                f.trade_time,f.trade_time_utc,f.summary,f.trade_no,f.balance,
                f.raw_payer_account,f.raw_payee_account,f.raw_self_account,f.payer_card,f.payee_card,f.self_card,
                f.self_source_card,f.payer_display_account,f.payee_display_account,f.self_display_account,
                f.book,f.named,{basis}{conflict}
            from {source} f where f.case_id=? and f.id in (select unnest(?::bigint[]))
            order by coalesce(f.trade_time_utc,f.trade_time),f.id""",
                        [*params, case_id, [row["id"] for row in chosen]])


def _shift(value, delta):
    """value + delta, held at the first or last representable date or time."""
    try:
        return value + delta
    except OverflowError:
        return type(value).max if delta > timedelta(0) else type(value).min


def _clock(row):
    return row["trade_time_utc"] if row["trade_time_utc"] is not None else row["trade_time"]


class _Dated(set):
    """The date-only records of a set (a plain set of IDs), with ``minute``: the records whose source
    cell writes no seconds, read as the whole minute (P0-M v21, external review 4, M7)."""
    minute = frozenset()


def _precision(case_id, rows):
    """Date-only records among midnight candidates, judged like trace review; with ``minute``, the records
    of a whole minute (seconds 0 and no seconds written in the source cell)."""
    days = defaultdict(set)
    for row in rows:
        if row["trade_time"] is not None:
            side = row["self_account"] == row["payer_account"]
            days[(row["payer_account"], row["payee_account"], row["amount"], row["currency"], side)].add(
                row["trade_time"].date())

    def opposite_near(row):
        key = (row["payer_account"], row["payee_account"], row["amount"], row["currency"],
               row["self_account"] != row["payer_account"])
        day = row["trade_time"].date()
        return any(_shift(day, DAY * delta) in days.get(key, ()) for delta in range(-PENDING_DAYS.days, PENDING_DAYS.days + 1))

    timed = [row for row in rows if row["trade_time"] is not None]
    midnight = [row["id"] for row in timed
                if row["trade_time"].hour == row["trade_time"].minute == row["trade_time"].second == 0
                and row["trade_time"].microsecond == 0 and opposite_near(row)]
    whole = {row["id"]: row["trade_time"] for row in timed if row["trade_time"].second == 0 and row["trade_time"].microsecond == 0
             and (row["trade_time"].hour or row["trade_time"].minute or row.get("trade_time_utc") is not None)}
    evidence = time_precision.evidence(case_id, {*midnight, *whole})
    dated = _Dated()
    for row in timed:
        if row["id"] in midnight:
            kind, _ = time_precision.of(row["trade_time"], evidence.get(row["id"]) or {})
            if kind in {"date", "date_or_midnight"}:
                dated.add(row["id"])
    dated.minute = frozenset(flow_id for flow_id, stamp in whole.items()
                             if not time_precision.writes_seconds(evidence.get(flow_id) or {}, stamp=stamp))
    return dated


def _coverage(case_id, accounts):
    if not accounts:
        return {}
    return {row["self_account"]: (row["first_day"], row["last_day"]) for row in db.q_raw(f"""
        select self_account,min(cast(trade_time as date)) first_day,max(cast(trade_time as date)) last_day
        from {db.case_flows(case_id)} where case_id=? and self_account in (select unnest(?::varchar[]))
          and trade_time is not null group by self_account""", [case_id, sorted(accounts)])}


def _number_verdict(numbers, left, right):
    """What the two records' numbers of one scope (or shape) say about one transfer (advisor ruling of
    2026-12-10 on the second external review, and its review of c017792): "same" when, in every scope
    both state, the two records read the very same whole numbers (one each, as a rule); "differ" when one
    such scope disagrees, including one record reading several numbers of it and the other not the same
    several (unclear: no evidence for a pair, and these two never fold with each other); None when no scope
    is stated by both. An ordinal (第N, N期) alone is never evidence for a pair, only against one.

    ``numbers`` maps a record to {scope: {number}}: declared references by
    their scope, or free-text order numbers by their shape."""
    ours, theirs = numbers.get(left), numbers.get(right)
    if not (ours and theirs):
        return None
    common = [scope for scope in ours if scope in theirs]
    if not common:
        return None
    # Several numbers of one scope agree only when both records write the very same ones.
    if any(ours[scope] != theirs[scope] for scope in common):
        return "differ"
    return "same" if any(scope != _ORDINAL for scope in common) else None


def _numbers_contradict(numbers, left, right):
    """Both records state numbers of one scope (or shape) that differ, or that are unclear (_number_verdict)."""
    return _number_verdict(numbers, left, right) == "differ"


# A closed set of order labels (after width and case folding). A bank's own
# numbering (流水号, 凭证号, 交易单号, 柜员, 日志号, 传票号 ...) is not in it.
# Chinese labels match as substrings, so a longer phrase ending in one
# (网银转账订单号, 全局支付订单) is read too: a known limit, see money-contract.
_ORDER_LABEL = ("支付订单号|支付订单|商户订单号|商户订单|商家订单号|商家订单|交易订单号|交易订单|平台订单号|平台订单"
                "|订单编号|订单号码|订单号|订单|(?<![0-9A-Z])ORDER(?:[ _-]?(?:NO|ID|NUMBER))?(?![A-Z])")
# The number follows its label directly, with only spaces, colons or # between.
# A number runs on through `-`, `_`, `.` and the joiners `/`, `\`, `|`, `+`, `&`, `@`, `~`, `*` followed by a
# letter or digit (PAY-2026/0001 is one number, never PAY-2026: second external review of 2026-12-10,
# item 3; advisor review of c017792); a joiner followed by anything else ends it.
_NUMBER = r"([0-9A-Z]+(?:[-_./\\|+&@~*][0-9A-Z]+)*)"
_ORDER_NUMBER = re.compile(rf"(?:{_ORDER_LABEL})\.?[\s:#]*{_NUMBER}")
_ENDPOINT_COLUMNS = ("raw_payer_account", "raw_payee_account", "raw_self_account", "payer_card", "payee_card",
                     "self_card", "self_source_card", "payer_display_account", "payee_display_account",
                     "self_display_account", "payer_account", "payee_account")


# A summary naming the other bank's serial of the same transfer: the payer bank's (on a receipt) or the
# payee bank's (on a payment). Read only right after the label, as the order labels are.
# A serial named as the original transaction's (原付款行流水号, 原交易付款行流水号, on a return or a
# reissue) is not this transfer's: not read when 原 stands between the label and the previous separator
# (second external review of 2026-12-10, item 5; advisor review of c017792).
_NAMED_SERIAL = re.compile(rf"(付款|收款)(?:银行|行|方|人)?(?:交易)?流水号?\.?[\s:#]*{_NUMBER}")
_CLAUSE_BREAKS = re.compile(r"[;；,，。、\n]")
# An ordinal of the transfer (第1期, 第二笔, 3期; not 共2期, nor 第三方): two records naming one order but different
# ordinals are two payments of it (item 4). Never evidence for a pair.
_ORDINAL = ("ordinal",)
_CHINESE_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_ORDINAL_NUMBER = re.compile(r"第\s*([0-9]+|[零〇一二两三四五六七八九十百]+)\s*(?:期|笔|次|批|单|回|轮|部分)"
                             r"|(?<![共0-9])(?<!共\s)([0-9]+)\s*期")


def _count(text):
    """A number in Arabic or Chinese digits (up to 999) as an int, or None."""
    if text.isdigit():
        return int(text)
    total, digit = 0, None
    for char in text:
        if char in _CHINESE_DIGITS:
            digit = _CHINESE_DIGITS[char]
        elif char in "十百":
            total += (1 if digit is None else digit) * (10 if char == "十" else 100)
            digit = None
        else:
            return None
    return total + (digit or 0)


def _original(text, start):
    """Whether 原 stands between the clause's start and ``start``: the number named there is the original's."""
    clause = max((match.end() for match in _CLAUSE_BREAKS.finditer(text, 0, start)), default=0)
    return "原" in text[clause:start]


def _fold_text(value):
    return unicodedata.normalize("NFKC", value or "").upper()


def _is_date(token):
    """Eight bare digits that read as a 19xx or 20xx calendar date (YYYYMMDD)."""
    if len(token) != 8 or not token.isdigit() or token[:2] not in {"19", "20"}:
        return False
    try:
        date(int(token[:4]), int(token[4:6]), int(token[6:]))
    except ValueError:
        return False
    return True


def _order_numbers(rows):
    """Order numbers each record's free summary names, by shape.

    Only a token right after an order label counts: one with a letter before
    its first digit, or a bare number of at least 8 digits (platform orders)
    other than an 8-digit 19xx/20xx date (YYYYMMDD).
    A shape is (non-digit prefix, length), so PAY-0001 and PAY-0002 share one
    and two records showing only these name two orders. Compared after width
    and case folding. A token equal to the record's own serial (trade_no), or
    to an account or card number of either endpoint as any record of the same
    pair key writes it, is no order number."""
    endpoints = defaultdict(set)
    for row in rows:
        endpoints[(row["payer_account"], row["payee_account"])].update(
            _fold_text(row.get(column)) for column in _ENDPOINT_COLUMNS if row.get(column))
    found = {}
    for row in rows:
        excluded = endpoints[(row["payer_account"], row["payee_account"])] | {_fold_text(row.get("trade_no"))}
        shapes = defaultdict(set)
        for match in _ORDER_NUMBER.finditer(_fold_text(row.get("summary"))):
            token = match[1]
            digit = next((index for index, char in enumerate(token) if char.isdigit()), None)
            if digit is None or token in excluded:
                continue
            prefix = token[:digit]
            if any(char.isalpha() for char in prefix) or token.isdigit() and len(token) >= 8 and not _is_date(token):
                shapes[(prefix, len(token))].add(token)
        if shapes:
            found[row["id"]] = shapes
    # The other bank's serial a summary names (external review of 2026-12-10, item 6): a receipt naming
    # the payer bank's serial is evidence for the payment writing it as its own serial, and against one
    # writing another; likewise a payment naming the payee bank's. Read only on a pair key where some
    # record names one, so other ledgers' serials stay no evidence.
    # Only a named serial some record of the other side writes as its own counts (advisor, 2026-12-10):
    # another numbering (a clearing number against a core serial) is no evidence either way.
    own = defaultdict(set)
    rows = [row for row in rows if row.get("self_account")]
    for row in rows:
        side = "付款" if row["self_account"] == row["payer_account"] else "收款"
        if (serial := _evident_serial(_own_number(row))) is not None:
            own[(row["payer_account"], row["payee_account"], side)].add(serial)
    named = defaultdict(set)
    for row in rows:
        paying = row["self_account"] == row["payer_account"]
        side = "收款" if paying else "付款"
        key = (row["payer_account"], row["payee_account"], side)
        # Every serial of the other side the summary names, as written: one names a record; several name
        # none (unclear), counted before any is matched to a record (item 5).
        text = _fold_text(row.get("summary"))
        tokens = {_evident_serial(match[2]) for match in _NAMED_SERIAL.finditer(text)
                  if match[1] == side and not _original(text, match.start())}
        tokens = {token for token in tokens if token is not None and any(map(str.isdigit, token))}
        if tokens & own[key]:
            named[key].add(row["id"])
            found.setdefault(row["id"], {})[("named_serial", side)] = tokens
    for row in rows:
        side = "付款" if row["self_account"] == row["payer_account"] else "收款"
        serial = _evident_serial(_own_number(row))
        if serial is not None and named.get((row["payer_account"], row["payee_account"], side)):
            found.setdefault(row["id"], {}).setdefault(("named_serial", side), set()).add(serial)
    # The ordinals of a record that names a number (item 4).
    for row in rows:
        if row["id"] in found and (ordinals := {_count(first or second) for first, second
                                                in _ORDINAL_NUMBER.findall(_fold_text(row.get("summary")))} - {None}):
            found[row["id"]][_ORDINAL] = {",".join(map(str, sorted(ordinals)))}
    return found


def _shares(numbers, left, right):
    """Both records name one whole number of one scope (or shape), and no other number of theirs differs or
    is unclear: positive evidence (_number_verdict)."""
    return _number_verdict(numbers, left, right) == "same"


def _stamp(row):
    return _clock(row).replace(microsecond=0)


def _chain(block, paying, owed=frozenset()):
    """One ledger's same-second records of one key in the order their balances
    chain (each balance is the previous one moved by the amount, a debt the
    other way: ``owed``), or None."""
    if any(row["balance"] is None for row in block):
        return None
    rises = paying == ((block[0]["self_account"], block[0]["currency"]) in owed)
    step = block[0]["amount"] if rises else -block[0]["amount"]
    by_balance = {row["balance"]: row for row in block}
    if len(by_balance) != len(block):
        return None
    heads = [row for row in block if row["balance"] - step not in by_balance]
    if len(heads) != 1:
        return None
    ordered = [heads[0]]
    while (following := by_balance.get(ordered[-1]["balance"] + step)) is not None and len(ordered) < len(block):
        ordered.append(following)
    return ordered if len(ordered) == len(block) else None


def _posting_positions(case_id, rows, owed):
    """Each record's place among its own ledger's records of one key booked in
    the same second (or on the same date-only day).

    A declared 记账顺序号 within one posting scope orders such a block, else
    balances that chain. A block neither orders is left unordered: all its
    records share place 0. Physical row order and record IDs never order it."""
    blocks = defaultdict(list)
    for row in rows:
        blocks[(row["payer_account"], row["payee_account"], row["amount"], row["currency"], row["basis"],
                row["self_account"] == row["payer_account"], _stamp(row))].append(row)
    tied = [(key[5], block) for key, block in blocks.items() if len(block) > 1]
    if not tied:
        return {}
    from . import event_resolution, principal_ledger
    metadata = event_resolution.ledger_metadata(case_id, [str(row["id"]) for _, block in tied for row in block])
    positions = {}
    for paying, block in tied:
        declared = principal_ledger.source_order([{"id": str(row["id"])} for row in block], metadata)
        by_id = {str(row["id"]): row for row in block}
        ordered = [by_id[row["id"]] for row in declared] if declared is not None else _chain(block, paying, owed)
        if ordered is not None:
            positions.update({row["id"]: place for place, row in enumerate(ordered)})
    return positions


def _ranks(rows, positions):
    """Rank of each record by (second, posting place); unordered ties share one."""
    keys = sorted((_stamp(row), positions.get(row["id"], 0)) for row in rows)
    return {row["id"]: bisect_left(keys, (_stamp(row), positions.get(row["id"], 0))) for row in rows}


def _assign(cost):
    """Minimum-cost maximum matching {payer: payee} over ``cost`` {(payer, payee): int}.

    Successive shortest augmenting paths (Bellman-Ford over the residual
    graph): the matching grows to maximum size, each size at least cost."""
    out = defaultdict(list)
    for (payer, payee), value in sorted(cost.items()):
        out[payer].append((payee, value))
    match_payer, match_payee = {}, {}
    while True:
        reach_payer = {payer: 0 for payer in out if payer not in match_payer}
        reach_payee, via_payee = {}, {}
        changed = True
        while changed:
            changed = False
            for payer, distance in list(reach_payer.items()):
                for payee, value in out[payer]:
                    if match_payer.get(payer) != payee and distance + value < reach_payee.get(payee, distance + value + 1):
                        reach_payee[payee], via_payee[payee], changed = distance + value, payer, True
            for payee, distance in list(reach_payee.items()):
                payer = match_payee.get(payee)
                if payer is not None and distance - cost[(payer, payee)] < reach_payer.get(payer, distance - cost[(payer, payee)] + 1):
                    reach_payer[payer], changed = distance - cost[(payer, payee)], True
        free = [payee for payee in reach_payee if payee not in match_payee]
        if not free:
            return match_payer
        payee = min(free, key=lambda item: (reach_payee[item], item))
        while payee is not None:
            payer = via_payee[payee]
            previous = match_payer.get(payer)  # reached through it; None for the free payer the path starts at
            match_payer[payer], match_payee[payee] = payee, payer
            payee = previous


def _kuhn(lefts, adjacent):
    """A maximum matching {left: right}: each left in turn takes the first
    neighbour it can reach by an augmenting path (iterative depth-first)."""
    taken = {}
    for start in lefts:
        seen, stack, via = set(), [(start, iter(adjacent.get(start, ())))], []
        while stack:
            right = next((item for item in stack[-1][1] if item not in seen), None)
            if right is None:
                stack.pop()
                if via:
                    via.pop()
                continue
            seen.add(right)
            if right not in taken:
                for (left, _), item in zip(stack, [*via, right]):
                    taken[item] = left
                break
            via.append(right)
            stack.append((taken[right], iter(adjacent.get(taken[right], ()))))
    return {left: right for right, left in taken.items()}


_SHARED, _CLOCK = 1 << 48, 1 << 20
SEARCH_LIMIT = 5000
# Work limits past GROUP_LIMIT records (see _large): a component compared
# exactly, pairs listed for one rule component naming numbers, records and
# states of the posting-order dynamic programming (8 bytes a state).
EXACT_MEMBERS, EXACT_PAIRS = 96, 2400
LISTED_PAIRS = 250_000
MONOTONE_RECORDS, MONOTONE_STATES = 20_000, 6_000_000


class _Undecided(Exception):
    """The search for the optimal pairings ran past SEARCH_LIMIT."""


def _slack(left, right, cost):
    """A minimum-cost maximum matching and what every optimal one may change.

    The matching is a minimum-cost flow of maximum value; potentials of its
    residual graph (shortest distances from a root reaching every node) give
    each arc a nonnegative reduced cost. Every optimal flow of that value
    differs from it only on arcs of zero reduced cost (complementary
    slackness), so a maximum matching is optimal exactly when each pair it
    adds or drops, and each record it matches or leaves that the first one
    did not, has zero reduced cost. Returns (matching, state of each allowed
    pair: "fixed" in every optimal matching, "tight" usable, None never,
    records whose matched or unmatched state may change)."""
    best = _assign(cost)
    taken = set(best.values())
    arcs = [(("p", payer), "S", 0) if payer in best else ("S", ("p", payer), 0) for payer in left]
    arcs += [("T", ("q", payee), 0) if payee in taken else (("q", payee), "T", 0) for payee in right]
    arcs += [(("q", payee), ("p", payer), -value) if best.get(payer) == payee else (("p", payer), ("q", payee), value)
             for (payer, payee), value in cost.items()]
    distance = dict.fromkeys({node for arc in arcs for node in arc[:2]}, 0)
    for _ in range(len(distance)):
        changed = False
        for tail, head, value in arcs:
            if distance[tail] + value < distance[head]:
                distance[head], changed = distance[tail] + value, True
        if not changed:
            break
    state = {}
    for (payer, payee), value in cost.items():
        reduced = value + distance[("p", payer)] - distance[("q", payee)]
        state[(payer, payee)] = "fixed" if reduced < 0 else "tight" if reduced == 0 else None
    flexible = {payer for payer in left if distance["S"] == distance[("p", payer)]}
    flexible |= {payee for payee in right if distance[("q", payee)] == distance["T"]}
    return best, state, flexible


def _pairings(left, right, best, state, flexible, ranks, kind, uncrossed):
    """Optimal maximum matchings (see _slack), up to records alike in every
    respect: (compositions found, at most two, and the first matching found).

    Payers are placed in posting rank order; with ``uncrossed`` a payer of a
    higher rank never takes a payee ranked below one taken by a payer of a
    lower rank. Payees alike in kind and freedom are tried once, and alike
    payers take them in a fixed order. Raises _Undecided past SEARCH_LIMIT
    steps."""
    size, taken = len(best), set(best.values())
    payees = sorted(right, key=lambda payee: (ranks[payee], payee))
    fixed = {payer: payee for (payer, payee), value in state.items() if value == "fixed"}
    reserved = set(fixed.values())
    may_stay = {payer: payer not in best or payer in flexible for payer in left}
    may_take = {payee: payee not in reserved and (payee in taken or payee in flexible) for payee in right}
    must_keep = {payee for payee in taken if payee not in flexible}
    payers = sorted(left)
    # Records alike in kind, freedom and every pair state are interchangeable.
    # A never-usable pair reads as "" so these keys always sort.
    payee_key = {payee: (repr(kind[payee]), payee in taken, payee in flexible,
                         tuple(state.get((payer, payee)) or "" for payer in payers)) for payee in right}
    profile = {payer: (repr(kind[payer]), may_stay[payer], tuple(state.get((payer, payee)) or "" for payee in payees))
               for payer in left}
    order = sorted(left, key=lambda payer: (ranks[payer], profile[payer], payer))
    menus = {payer: sorted({payee_key[payee] for payee in payees if state.get((payer, payee)) == "tight" and may_take[payee]})
             for payer in left}
    found, first, chosen, used, steps, seen = set(), [], [], set(), [0], {}

    def completes(index, below):
        """Whether the payers left can still take enough payees, each payer
        that must be matched among them (a matching of the pairs left)."""
        rest = order[index:]
        reach = lambda payer: ([fixed[payer]] if payer in fixed and fixed[payer] not in used else [] if payer in fixed else
                               [payee for payee in payees if payee not in used and may_take[payee]
                                and state.get((payer, payee)) == "tight" and (not uncrossed or ranks[payee] >= below)])
        must = [payer for payer in rest if payer in fixed or not may_stay[payer]]
        matched = _kuhn([*must, *(payer for payer in rest if payer not in must)], {payer: reach(payer) for payer in rest})
        return all(payer in matched for payer in must) and len(matched) >= size - len(chosen)

    def place(payer, payee, index, below, current, rank, choice):
        chosen.append((payer, payee))
        used.add(payee)
        reached = visit(index + 1, below, max(current, ranks[payee]), rank, choice)
        chosen.pop()
        used.discard(payee)
        return reached

    def visit(index, below, current, rank, choice):
        """Whether some optimal matching completes this prefix; records the
        compositions met. A state met again after a prefix of another
        composition that completes gives two compositions at once."""
        steps[0] += 1
        if steps[0] > SEARCH_LIMIT:
            raise _Undecided
        if len(found) > 1:
            return True
        if len(chosen) + len(order) - index < size:
            return False
        if index == len(order):
            if len(chosen) != size or not must_keep <= used:
                return False
            found.add(frozenset(Counter((kind[payer], kind[payee]) for payer, payee in chosen).items()))
            if not first:
                first.extend(chosen)
            return True
        payer = order[index]
        if ranks[payer] != rank:
            below, current, rank = max(below, current), -1, ranks[payer]
        if uncrossed and any(payee not in used and ranks[payee] < below for payee in must_keep):
            return False  # a payee every optimal matching keeps is out of reach
        # Payees below the bound are out of reach: only the reachable ones
        # taken so far, counted by kind, tell states apart.
        state_key = (index, len(chosen), below, current, rank, choice, frozenset(Counter(
            payee_key[payee] for payee in used if not uncrossed or ranks[payee] >= below).items()))
        prefix = frozenset(Counter((kind[left], kind[right]) for left, right in chosen).items())
        if state_key in seen:
            earlier, completed = seen[state_key]
            if completed and earlier != prefix:
                found.add(prefix)  # same completions after another prefix: a second composition
                found.add(state_key)
            return completed
        seen[state_key] = (prefix, False)
        if not completes(index, below):
            return False  # too few payees left within reach
        reached = False
        if payer in fixed:
            payee = fixed[payer]
            if payee not in used and (not uncrossed or ranks[payee] >= below):
                reached = place(payer, payee, index, below, current, rank, 0)
        else:
            menu = menus[payer]
            start = choice if index and profile[order[index - 1]] == profile[payer] else 0
            for position in range(start, len(menu)):
                payee = next((payee for payee in payees if payee not in used and payee_key[payee] == menu[position]
                              and state.get((payer, payee)) == "tight" and (not uncrossed or ranks[payee] >= below)), None)
                if payee is not None:
                    reached = place(payer, payee, index, below, current, rank, position) or reached
            if may_stay[payer]:
                reached = visit(index + 1, below, current, rank, len(menu)) or reached
        seen[state_key] = (prefix, reached)
        return reached

    visit(0, -1, -1, None, 0)
    return found, first


def _compose(left, right, best, state, flexible, ranks, kind, fits=None):
    """The pairs of the one composition the preferred optimal matchings share
    (see _pairings), or None when they differ or the search runs past
    SEARCH_LIMIT. The uncrossed ones are preferred, all optimal ones when none
    is. ``fits`` (see _fits) keeps the uncrossed ones to pairs crossing no
    locked pair; False means the locked pairs cross each other, so no
    matching of the whole component is uncrossed."""
    uncrossed = state
    if fits is False or fits and any(value == "fixed" and not fits(*pair) for pair, value in state.items()):
        uncrossed = None
    elif fits:
        uncrossed = {pair: value if fits(*pair) else None for pair, value in state.items()}
    try:
        compositions = set()
        if uncrossed is not None:
            compositions, first = _pairings(left, right, best, uncrossed, flexible, ranks, kind, True)
        if not compositions:
            compositions, first = _pairings(left, right, best, state, flexible, ranks, kind, False)
    except _Undecided:
        return None  # too many ways to weigh: left to the user
    return first if len(compositions) == 1 else None


def settle(payers, payees, allowed, *, positions, numbers, apart_members, dated, timed=True, tags=None):
    """The pairs one rule folds among these records, as [(payer, payee)].

    ``allowed`` holds the (payer, payee) ids the rule may pair. Records the
    allowed pairs connect are settled together. In each such component the
    optimal pairings are the maximum matchings with the most pairs naming one
    number, then the least squared seconds (none for a date-only side); among
    them those crossing neither ledger's posting order (see
    _posting_positions) are preferred, all of them when none is. A component
    of at most GROUP_LIMIT records is compared exactly (_slack, _pairings); a
    larger one gets the same answer or none (see _large). When the preferred
    ones pair records that differ in different ways (by side, posting rank,
    precision, a number of a shape both sides of the component write, or a
    pair told apart), the evidence does not decide: the rule folds nothing in
    that component and its records are left for judgment, as it does when the
    search grows past SEARCH_LIMIT. Records alike in all of these are
    interchangeable and never make a choice; a number only one side writes
    tells nothing apart. ``tags`` ({id: value}) tells records apart beyond
    these: the relations of a same-side payment's counterparts (_joint)."""
    union = _Union([row["id"] for row in (*payers, *payees)])
    for payer, payee in allowed:
        union.union(payer, payee)
    by_id = {row["id"]: row for row in (*payers, *payees)}
    components = defaultdict(lambda: ([], []))
    for row in payers:
        components[union.find(row["id"])][0].append(row)
    for row in payees:
        components[union.find(row["id"])][1].append(row)
    edges = defaultdict(list)
    for payer, payee in allowed:
        edges[union.find(payer)].append((payer, payee))
    result = []
    for root, (left, right) in components.items():
        if not left or not right:
            continue
        found = edges[root]
        if len(found) == 1:
            result.extend(found)
            continue
        ranks = {**_ranks(left, positions), **_ranks(right, positions)}

        def tiers(payer, payee):
            """Shared numbers first, then squared seconds."""
            seconds = int(abs((_stamp(by_id[payer]) - _stamp(by_id[payee])).total_seconds())) if timed and not (
                payer in dated or payee in dated) else 0
            return -any(_shares(table, payer, payee) for table in numbers) * _SHARED + seconds * seconds * _CLOCK

        both = [{scope for row in left for scope in (table.get(row["id"]) or {})}
                & {scope for row in right for scope in (table.get(row["id"]) or {})} for table in numbers]
        kind = {row["id"]: (side, ranks[row["id"]], row["id"] in dated,
                            *(frozenset((scope, frozenset(values)) for scope, values in (table.get(row["id"]) or {}).items()
                                        if scope in shapes) for table, shapes in zip(numbers, both)),
                            row["id"] if row["id"] in apart_members else None, (tags or {}).get(row["id"]))
                for side, rows in (("payer", left), ("payee", right)) for row in rows}
        if len(left) + len(right) > GROUP_LIMIT:
            result.extend(_large(left, right, found, ranks=ranks, kind=kind, tiers=tiers, numbers=numbers, timed=timed))
            continue
        left_ids, right_ids = [row["id"] for row in left], [row["id"] for row in right]
        chosen = _compose(left_ids, right_ids, *_slack(left_ids, right_ids, {pair: tiers(*pair) for pair in found}),
                          ranks, kind)
        result.extend(chosen or ())
    return result


def _window_pairs(left, right):
    """How many payer/payee pairs of these records are within 120 seconds."""
    stamps = sorted(_stamp(row) for row in right)
    return sum(bisect_right(stamps, _shift(_stamp(row), TOLERANCE)) - bisect_left(stamps, _shift(_stamp(row), -TOLERANCE))
               for row in left)


def _plain(left, right, found, shared):
    """Whether the 120-second rule allows every pair of these records within
    120 seconds (no numbers contradict, none was told apart) and none of them
    names one number: then uncrossing two crossing pairs keeps both allowed
    and never adds squared seconds (see _monotone)."""
    return not any(pair in shared for pair in found) and _window_pairs(left, right) == len(found)


def _fits(locked, ranks):
    """Which pairs cross no locked pair, as a test (payer, payee) -> bool, or
    False when the locked pairs cross one another."""
    places = sorted((ranks[payer], ranks[payee]) for payer, payee in locked)
    top, current, group = -1, -1, None
    for payer, payee in places:
        if payer != group:
            top, group = max(top, current), payer
        if payee < top:
            return False
        current = max(current, payee)
    payer_ranks = [payer for payer, _ in places]
    below = list(accumulate((payee for _, payee in places), max))
    above = list(accumulate((payee for _, payee in reversed(places)), min))[::-1]

    def fits(payer, payee):
        place, other = ranks[payer], ranks[payee]
        low, high = bisect_left(payer_ranks, place), bisect_right(payer_ranks, place)
        return (low == 0 or below[low - 1] <= other) and (high == len(places) or other <= above[high])
    return fits


def _augmentable(found, matching):
    """Whether a path alternating from an unmatched payer through these pairs
    reaches an unmatched payee: ``matching`` {payer: payee} is then not maximum."""
    out = defaultdict(list)
    for payer, payee in found:
        out[payer].append(payee)
    owner = {payee: payer for payer, payee in matching.items()}
    frontier = [payer for payer in out if payer not in matching]
    reached, seen = set(frontier), set()
    while frontier:
        following = []
        for payer in frontier:
            for payee in out[payer]:
                if payee not in seen:
                    seen.add(payee)
                    if payee not in owner:
                        return True
                    if owner[payee] not in reached:
                        reached.add(owner[payee])
                        following.append(owner[payee])
        frontier = following
    return False


_GAIN = 1 << 40


def _monotone(left, right, ranks, kind, fits=None):
    """The optimal uncrossed matchings of a plain 120-second component (see
    _plain), by dynamic programming along both ledgers' posting order.

    Some optimal matching of such a component is uncrossed (uncrossing two
    crossing pairs keeps both within 120 seconds and never adds squared
    seconds), so the preferred matchings are the uncrossed ones with the most
    pairs, then the least squared seconds; ``fits`` limits them to pairs
    crossing no locked pair (see _fits). Records of one posting place must be
    alike (else None): each composition is then one canonical matching, in
    which the matched records of a place come first by ID and pairs follow
    the posting order. One place a side pairs min(m, n) records, one
    composition; so do as many payers as payees whose k-th records are
    within 120 seconds of each other, in order. Returns (value, one optimal matching as [(payer, payee)],
    whether it is the only composition), or None past MONOTONE_RECORDS
    records or MONOTONE_STATES states (pairs within 120 seconds, counted
    once more for each way an earlier record of a place was left)."""
    payers = sorted(left, key=lambda row: (ranks[row["id"]], row["id"]))
    payees = sorted(right, key=lambda row: (ranks[row["id"]], row["id"]))
    for rows in (payers, payees):
        if any(ranks[a["id"]] == ranks[b["id"]] and kind[a["id"]] != kind[b["id"]] for a, b in zip(rows, rows[1:])):
            return None
    n, m = len(payers), len(payees)
    if n + m > MONOTONE_RECORDS:
        return None
    payer_ids, payee_ids = [row["id"] for row in payers], [row["id"] for row in payees]
    origin = min(_stamp(row) for row in (*payers, *payees))
    clock = [int((_stamp(row) - origin).total_seconds()) for row in payers]
    other = [int((_stamp(row) - origin).total_seconds()) for row in payees]
    span = int(TOLERANCE.total_seconds())
    if fits is None and ranks[payer_ids[0]] == ranks[payer_ids[-1]] and ranks[payee_ids[0]] == ranks[payee_ids[-1]]:
        count = min(n, m) if abs(clock[0] - other[0]) <= span else 0
        return count * (_GAIN - (clock[0] - other[0]) ** 2), list(zip(payer_ids[:count], payee_ids[:count])), True
    if fits is None and n == m and all(abs(at - other[place]) <= span for place, at in enumerate(clock)):
        # The k-th payer can take the k-th payee: that perfect matching is the
        # only uncrossed one pairing every record, so the most pairs decide.
        return (sum(_GAIN - (at - other[place]) ** 2 for place, at in enumerate(clock)), list(zip(payer_ids, payee_ids)),
                True)
    reach = [(bisect_left(other, at - span), bisect_right(other, at + span)) for at in clock]
    # Whether the next record shares this one's posting place.
    same_payer = [i + 1 < n and ranks[payer_ids[i]] == ranks[payer_ids[i + 1]] for i in range(n)]
    same_payee = [j + 1 < m and ranks[payee_ids[j]] == ranks[payee_ids[j + 1]] for j in range(m)]
    flags = ((False,), (False, True))
    payer_flags = [flags[bool(i) and same_payer[i - 1]] for i in range(n)]
    payee_flags = [flags[any(same_payee[low - 1:high - 1] if low else same_payee[:max(high - 1, 0)])]
                   for low, high in reach]
    if sum((high - low) * len(payer_flags[i]) * len(payee_flags[i]) for i, (low, high) in enumerate(reach)) > MONOTONE_STATES:
        return None
    lows = [low for low, _ in reach]

    def advance(i, j, skipped_payer, skipped_payee):
        """The next state past records no pair can reach any more, or None at
        the end. A skipped flag: an earlier record of the current place was
        left unmatched, so this one is too (canonical form)."""
        while i < n and j < m:
            if other[j] < clock[i] - span:
                skipped_payee, j = same_payee[j], j + 1
            elif clock[i] < other[j] - span:
                skipped_payer, i = same_payer[i], i + 1
            else:
                return i, j, skipped_payer, skipped_payee
        return None

    # Best value from each state on, one int64 array per row and flags.
    table = [None] * n

    def value(state):
        if state is None:
            return 0
        i, j, skipped_payer, skipped_payee = state
        return table[i][skipped_payer, skipped_payee][j - lows[i]]

    def moves(state):
        i, j, skipped_payer, skipped_payee = state
        yield 0, advance(i + 1, j, same_payer[i], skipped_payee), None
        yield 0, advance(i, j + 1, skipped_payer, same_payee[j]), None
        if not skipped_payer and not skipped_payee and (fits is None or fits(payer_ids[i], payee_ids[j])):
            yield _GAIN - (clock[i] - other[j]) ** 2, advance(i + 1, j + 1, False, False), (i, j)

    for i in range(n - 1, -1, -1):
        low, high = reach[i]
        row = table[i] = {(a, b): array("q", bytes(8 * (high - low))) for a in payer_flags[i] for b in payee_flags[i]}
        after, ahead = same_payer[i], table[i + 1] if i + 1 < n else None
        below, ahead_low = (clock[i + 1], lows[i + 1]) if ahead is not None else (None, 0)
        for j in range(high - 1, low - 1, -1):
            # Pair payer i with payee j, or leave either unmatched; each next
            # state is read directly while it is within 120 seconds.
            pair = -1
            if fits is None or fits(payer_ids[i], payee_ids[j]):
                pair = _GAIN - (clock[i] - other[j]) ** 2 + (
                    ahead[False, False][j + 1 - ahead_low] if ahead is not None and j + 1 < m
                    and abs(below - other[j + 1]) <= span else value(advance(i + 1, j + 1, False, False)))
            ties = same_payee[j]
            for skipped_payee in flags[bool(j) and same_payee[j - 1]]:
                down = (ahead[after, skipped_payee][j - ahead_low] if ahead is not None and below <= other[j] + span
                        else value(advance(i + 1, j, after, skipped_payee)))
                for skipped_payer in payer_flags[i]:
                    best = max(down, row[skipped_payer, ties][j + 1 - low] if j + 1 < high
                               else value(advance(i, j + 1, skipped_payer, ties)))
                    row[skipped_payer, skipped_payee][j - low] = (
                        pair if pair > best and not skipped_payer and not skipped_payee else best)
    start = advance(0, 0, False, False)
    # Every pair on some optimal path: one composition exactly when they are
    # as many as the pairs of one optimal matching.
    pairs, seen, stack, chosen, state = set(), set(), [start], [], start
    while stack:
        current = stack.pop()
        if current is None or current in seen:
            continue
        seen.add(current)
        for gain, following, pair in moves(current):
            if gain + value(following) == value(current):
                pairs.update([pair] if pair else ())
                stack.append(following)
    while state is not None:
        gain, state, pair = next(move for move in moves(state) if move[0] + value(move[1]) == value(state))
        chosen.extend([pair] if pair else ())
    return value(start), [(payer_ids[i], payee_ids[j]) for i, j in chosen], len(pairs) == len(chosen)


def _unnumbered(left, right, rules):
    """Whether no record of these was told apart from another and no number
    scope is written on both sides: the 120-second rule then allows every pair
    within 120 seconds and none names one number (see _plain), so the
    component needs no list of its pairs."""
    if any(row["id"] in rules.members for row in (*left, *right)):
        return False
    return not {scope for row in left for scope in rules.scopes(row["id"])} & {
        scope for row in right for scope in rules.scopes(row["id"])}


def _sequence(left, right, positions):
    """settle for one plain 120-second component over GROUP_LIMIT records
    (see _unnumbered): records differ only by side and posting rank."""
    ranks = {**_ranks(left, positions), **_ranks(right, positions)}
    plan = _monotone(left, right, ranks, {row["id"]: (side, ranks[row["id"]]) for side, rows in (("payer", left), ("payee", right))
                                          for row in rows})
    return plan[1] if plan is not None and plan[2] else []


def _large(left, right, found, *, ranks, kind, tiers, numbers, timed):
    """settle for one component over GROUP_LIMIT records: the pairs the exact
    comparison folds there, or none where the work limits cannot show them
    (the records then wait for the user).

    A plain 120-second component (see _plain) is solved along the posting
    order (_monotone). Otherwise the pairs naming one number are locked where
    that is shown to change nothing (_locked), and failing that a component
    within EXACT_MEMBERS and EXACT_PAIRS is compared exactly."""
    named = {flow_id for table in numbers for flow_id in table}
    shared = {pair for pair in found if pair[0] in named and pair[1] in named
              and any(_shares(table, *pair) for table in numbers)}
    if timed and _plain(left, right, found, shared) and (plan := _monotone(left, right, ranks, kind)) is not None:
        return plan[1] if plan[2] else []
    if (chosen := _locked(left, right, found, shared, ranks=ranks, kind=kind, tiers=tiers, timed=timed)) is not None:
        return chosen
    left_ids, right_ids = [row["id"] for row in left], [row["id"] for row in right]
    if len(left_ids) + len(right_ids) <= EXACT_MEMBERS and len(found) <= EXACT_PAIRS:
        return _compose(left_ids, right_ids, *_slack(left_ids, right_ids, {pair: tiers(*pair) for pair in found}),
                        ranks, kind) or []
    return []


def _locked(left, right, found, shared, *, ranks, kind, tiers, timed):
    """Lock each payer and payee that name one number while neither can pair
    with another record naming one of its numbers, and settle the rest: the
    pairs folded (none when the evidence leaves a choice), or None when it
    cannot be shown that locking changes nothing.

    Locking changes nothing when it costs no pair (the locked pairs and a
    maximum matching of the rest form a maximum matching of the component)
    and no other matching of the rest has more pairs naming one number than
    its optimal ones: then every optimal matching of the component holds
    every locked pair, and its other pairs are an optimal matching of the
    rest. The rest is compared exactly within EXACT_MEMBERS and EXACT_PAIRS,
    else along the posting order when plain (see _plain); either way with the
    component's kinds and posting ranks, its uncrossed pairings kept from
    crossing a locked pair, and all its optimal pairings counted when the
    locked pairs cross one another. So the answer is the exact comparison's
    of the whole component."""
    degree = Counter(flow_id for pair in shared for flow_id in pair)
    locked = sorted(pair for pair in shared if degree[pair[0]] == degree[pair[1]] == 1)
    if not locked:
        return None
    held = {flow_id for pair in locked for flow_id in pair}
    rest_left, rest_right = [row for row in left if row["id"] not in held], [row for row in right if row["id"] not in held]
    rest = [pair for pair in found if pair[0] not in held and pair[1] not in held]
    fits = _fits(locked, ranks)
    if len(rest_left) + len(rest_right) <= EXACT_MEMBERS and len(rest) <= EXACT_PAIRS:
        ids = [row["id"] for row in rest_left], [row["id"] for row in rest_right]
        best, state, flexible = _slack(*ids, {pair: tiers(*pair) for pair in rest})
        adjacent = defaultdict(list)
        for payer, payee in rest:
            if (payer, payee) in shared:
                adjacent[payer].append(payee)
        if (len(_kuhn(sorted(adjacent), adjacent)) > sum(pair in shared for pair in best.items())
                or _augmentable(found, {**dict(locked), **best})):
            return None
        chosen = _compose(*ids, best, state, flexible, ranks, kind, fits)
        return [] if chosen is None else [*locked, *chosen]
    if not (timed and fits and _plain(rest_left, rest_right, rest, shared)):
        return None
    plan, preferred = _monotone(rest_left, rest_right, ranks, kind), _monotone(rest_left, rest_right, ranks, kind, fits)
    # When every optimal pairing of the rest crosses a locked pair, all of
    # them count, and only the uncrossed are listed here.
    if plan is None or preferred is None or preferred[0] != plan[0] or _augmentable(found, {**dict(locked), **dict(plan[1])}):
        return None
    return [*locked, *preferred[1]] if preferred[2] else []


def _window(nodes):
    """The 120-second relation of one key as runs, for _Pool."""
    run = _Run(nodes, _stamp)
    return (lambda payer: iter([(run, *run.range(_shift(_stamp(payer), -TOLERANCE), _shift(_stamp(payer), TOLERANCE)))]),
            [run])


def _same_day(dated):
    """The same-day relation of one key and day as runs, for _Pool: a
    date-only record meets every record of the other side, a timed one only
    the date-only ones."""
    def index(nodes):
        every, date_only = _Run(nodes, _stamp), _Run([node for node in nodes if node["id"] in dated], _stamp)
        return (lambda payer: iter([(every, 0, len(every.items)) if payer["id"] in dated
                                    else (date_only, 0, len(date_only.items))]), [every, date_only])
    return index


def _rule_key(row):
    return row["payer_account"], row["payee_account"], row["amount"], row["currency"], row["basis"]


def _unequal_payments(rows):
    """Whether the payer's and the payee's ledgers hold unequal counts of payments among ``rows``, a
    payment judged one on the same side counted once (by its class) whichever relations it stands on."""
    payers, payees = set(), set()
    for row in rows:
        (payers if row["self_account"] == row["payer_account"] else payees).add(row["cls"])
    return len(payers) != len(payees)


def _window_key(row):
    """A record's relation, amount, currency and day: date-only records of it lie in any of its windows."""
    return row["payer_account"], row["payee_account"], row["amount"], row["currency"], row["trade_time"].date()


def _pending_key(row):
    """The key a record waits under: its own, or the one its counterparty's name links it to."""
    return (row["link_payer"] or row["payer_account"], row["link_payee"] or row["payee_account"],
            row["amount"], row["currency"])


def _key_order(item):
    return tuple(str(value) for value in item[0])


def _spanning(buckets):
    """The relations' buckets in groups linked by a same-side payment with records on several of them.

    ``buckets``: [(key, rows)] in a fixed order; each group keeps that order."""
    union = _Union(list(range(len(buckets))))
    first = {}
    for index, (_, members) in enumerate(buckets):
        for row in members:
            union.union(first.setdefault(row["cls"], index), index)
    groups = {}
    for index, bucket in enumerate(buckets):
        groups.setdefault(union.find(index), []).append(bucket)
    # Insertion follows each group's first bucket, so the fixed order holds.
    return list(groups.values())


def _joint(buckets, allowed_of, classes, evidence, timed=True, estimate=None):
    """Settle the component of a same-side payment that spans relations (rulings on 479c9dd, Q2,
    and the review of 4ef2fc7).

    ``buckets`` are that component's records by relation: the records the
    payment's 120-second window links (or its day, for date-only records),
    never a relation's other components. The payment is one record of it,
    whichever relation its counterpart sits on; counterparts on different
    relations are told apart (``tags``), so the rule folds only its unique
    optimum by the usual ranking (exactly up to GROUP_LIMIT records, through
    _large past it) and leaves a tie for the user. ``allowed_of(rows)`` gives
    the pairs the rule allows among one relation's records; past LISTED_PAIRS
    of them (``estimate``) nothing is listed and the records wait, as _listed
    does. Returns ([(payer, payee)] by payment, {payment: its row})."""
    rows = [row for _, members in buckets for row in members]
    if estimate is not None and sum(estimate(members) for _, members in buckets) > LISTED_PAIRS:
        return [], {}
    spans = defaultdict(set)
    for key, members in buckets:
        for row in members:
            spans[row["cls"]].add(key)
    nodes, of = {}, defaultdict(list)
    for row in rows:
        of[row["cls"]].append(row["id"])
        if row["cls"] not in nodes or classes.rank(row["id"]) < classes.rank(nodes[row["cls"]]["_record"]):
            nodes[row["cls"]] = {**row, "id": row["cls"], "_record": row["id"]}
    tags = {node: "payment" if len(keys) > 1 else _key_order((next(iter(keys)),)) for node, keys in spans.items()}
    by_record = {row["id"]: row["cls"] for row in rows}
    allowed = sorted({(by_record[payer], by_record[payee]) for _, members in buckets for payer, payee in allowed_of(members)})
    numbers = tuple({node: {scope: set().union(*(table.get(record, {}).get(scope, set()) for record in records))
                            for scope in {scope for record in records for scope in (table.get(record) or {})}}
                     for node, records in of.items() if any(table.get(record) for record in records)}
                    for table in evidence["numbers"])
    # A payment's posting place on whichever of its relations states one.
    positions = {node: next(evidence["positions"][record] for record in sorted(records, key=classes.rank)
                            if record in evidence["positions"])
                 for node, records in of.items() if any(record in evidence["positions"] for record in records)}
    dated = {node for node, records in of.items() if any(record in evidence["dated"] for record in records)}
    apart = {node for node, records in of.items() if any(record in evidence["apart_members"] for record in records)}
    payers = [row for row in nodes.values() if row["self_account"] == row["payer_account"]]
    payees = [row for row in nodes.values() if row["self_account"] != row["payer_account"]]
    found = settle(payers, payees, allowed, positions=positions, numbers=numbers, apart_members=apart,
                   dated=dated, timed=timed, tags=tags)
    return found, nodes


def pairs(case_id, held=frozenset(), apart=frozenset(), classes=None, withheld=None):
    """Return [(kept_id, folded_id, rule)] for the current effective case.

    Records in ``held`` are locked by a user's "same" verdict and take no part.
    ``apart`` holds frozenset({id, id}) pairs a user judged separate: the rules
    never pair those two with each other, but each may pair with other records.
    Records the rule relates are settled in connected components (settle).
    One over GROUP_LIMIT members naming no number on both sides, none told
    apart, is settled along the posting order without listing its pairs
    (_sequence); for any other the allowed pairs are listed without comparing
    contradicting numbers pair by pair (_listed), and past LISTED_PAIRS it
    folds nothing and waits for the user.

    A same-side payment the user judged one takes part through one record on
    each of its relations (``_Classes``); relations are settled in a fixed
    order and a payment paired on one is out of the others, so it pairs once,
    and the pair names the record kept for it. ``held`` and ``apart`` name
    kept records. The payments of a window or day these rules withhold for
    unequal counts (and of a window left to the same-day rule for a date-only
    record's numbers, when its day is too large to list) are added to
    ``withheld``: no later rule folds them either (external review of
    2026-12-10, items 3 and 5)."""
    withheld = set() if withheld is None else withheld
    classes = classes or _Classes(case_id)
    rows = [row for row in classes.distinct(_candidates(case_id), _rule_key) if row["cls"] not in held]
    if not rows:
        return []
    _mark_reused(rows, classes.reused_numbers)
    dated = _precision(case_id, rows)
    from . import event_resolution
    references = event_resolution.declared_references(case_id, [row["id"] for row in rows])
    orders = _order_numbers(rows)
    positions = _posting_positions(case_id, rows, classes.owed)
    rules = _Rules((references, orders), classes.expand(apart))
    evidence = {"positions": positions, "numbers": (references, orders), "apart_members": rules.members, "dated": dated}

    def sides(members):
        payers = [row for row in members if row["self_account"] == row["payer_account"]]
        return payers, [row for row in members if row["self_account"] != row["payer_account"]]

    def window_allowed(members):
        payers, payees = sides(members)
        payees = sorted(payees, key=_stamp)
        stamps = [_stamp(row) for row in payees]
        return [(payer["id"], payees[index]["id"]) for payer in payers
                for index in range(bisect_left(stamps, _shift(_stamp(payer), -TOLERANCE)),
                                   bisect_right(stamps, _shift(_stamp(payer), TOLERANCE)))
                if rules.allows(payer["id"], payees[index]["id"])]

    result, taken = [], set()
    by_key = defaultdict(list)
    # Records written with their date only, by relation and day, per side: in the 120-second window of
    # every timed record of that relation and day (P0-M).
    undated = defaultdict(lambda: [0, 0])
    undated_rows = defaultdict(list)
    for row in rows:
        if row["id"] not in dated:
            by_key[_rule_key(row)].append(row)
        elif row["trade_time"] is not None:
            undated[_window_key(row)][row["self_account"] != row["payer_account"]] += 1
            undated_rows[_window_key(row)].append(row)

    def window_keys(members):
        """The relations and days these records' 120-second windows reach: the day before or after one
        across midnight too (second external review of 2026-12-10, item 8)."""
        return {(*_window_key(row)[:4], moved.date())
                for row in members for shift in (-TOLERANCE, timedelta(0), TOLERANCE)
                for moved in [_shift(row["trade_time"], shift)]}

    def dated_in(members):
        """The date-only records of these records' relations and days: they lie in any window of them."""
        return [row for key in window_keys(members) for row in undated_rows[key]]

    deferred = set()

    def bearing(members):
        """Whether a date-only record of the window names a number one of its timed records of the other
        ledger shares or contradicts (external review of 2026-12-10, item 3): the window's least gaps
        would then choose against what the numbers say, so the window waits for the same-day rule."""
        for row in dated_in(members):
            for other in members:
                if (row["self_account"] == row["payer_account"]) != (other["self_account"] == other["payer_account"]):
                    if any(_shares(table, row["id"], other["id"]) or _numbers_contradict(table, row["id"], other["id"])
                           for table in (references, orders)):
                        deferred.update(member["id"] for member in members)
                        return True
        return False

    def unequal(left, right):
        """Whether one window holds unequal counts of the relation's records in the two ledgers (P0-M)."""
        extra = [0, 0]
        for key in window_keys((*left, *right)):
            extra[0] += undated[key][0]
            extra[1] += undated[key][1]
        return len(left) + extra[0] != len(right) + extra[1]
    for group in _spanning(sorted(by_key.items(), key=_key_order)):
        # Components of the 120-second relation, linked as in _components, and
        # across relations only through a same-side payment's records: one
        # verdict touches its own component, never a relation's other ones.
        union = _Union([row["id"] for _, members in group for row in members])
        for _, members in group:
            payers, payees = sides(members)
            run = _Run(payees, _stamp)
            for payer in payers:
                low, high = run.range(_shift(_stamp(payer), -TOLERANCE), _shift(_stamp(payer), TOLERANCE))
                if low < high:
                    union.union(payer["id"], run.items[low]["id"])
                    run.link(union, low, high)
        first = {}
        for _, members in group:
            for row in members:
                union.union(first.setdefault(row["cls"], row["id"]), row["id"])
        parts = defaultdict(lambda: defaultdict(list))
        for key, members in group:
            for row in members:
                parts[union.find(row["id"])][key].append(row)
        for part in parts.values():
            if len(part) > 1:
                # A same-side payment judged one, with records on several relations: each payment counts
                # once whichever relations it stands on, and unequal counts fold nothing (P0-M).
                every = [row for members in part.values() for row in members]
                if _unequal_payments([*every, *dated_in(every)]):
                    withheld.update(row["cls"] for row in [*every, *dated_in(every)])
                    continue
                if bearing(every):
                    continue  # Left to the same-day rule with the date-only records of its day (item 3).
                found, nodes = _joint(list(part.items()), window_allowed, classes, evidence,
                                      estimate=lambda members: _window_pairs(*sides(members)))
                for payer, payee in found:
                    result.append(("120s", (payer, _clock(nodes[payer])), (payee, _clock(nodes[payee]))))
                    taken.update((payer, payee))
                continue
            [members] = part.values()
            left, right = sides(members)
            if not left or not right:
                continue
            if unequal(left, right):
                # One ledger lacks a record of this window, or holds one more: the least gap is no evidence
                # of which record has no counterpart, so none of them folds by the rule (P0-M); they wait.
                withheld.update(row["cls"] for row in [*members, *dated_in(members)])
                continue
            if bearing(members):
                continue  # Left to the same-day rule with the date-only records of its day (item 3).
            by_id = {row["id"]: row for row in members}
            if len(left) + len(right) > GROUP_LIMIT and _unnumbered(left, right, rules):
                found = _sequence(left, right, positions)
            elif len(left) + len(right) > GROUP_LIMIT:
                allowed = _listed(left, right, _window, lambda payer, payee: abs(_stamp(payer) - _stamp(payee)) <= TOLERANCE,
                                  rules)
                found = [] if allowed is None else settle(left, right, allowed, **evidence)
            else:
                right = sorted(right, key=_stamp)
                stamps = [_stamp(row) for row in right]
                allowed = [(payer["id"], right[index]["id"]) for payer in left
                           for index in range(bisect_left(stamps, _shift(_stamp(payer), -TOLERANCE)),
                                              bisect_right(stamps, _shift(_stamp(payer), TOLERANCE)))
                           if rules.allows(payer["id"], right[index]["id"])]
                found = settle(left, right, allowed, **evidence)
            for payer, payee in found:
                result.append(("120s", *((by_id[flow_id]["cls"], _clock(by_id[flow_id])) for flow_id in (payer, payee))))
                taken.update((by_id[payer]["cls"], by_id[payee]["cls"]))
    if dated:
        rest = [row for row in rows if row["cls"] not in taken]
        coverage = _coverage(case_id, {row["self_account"] for row in rest})
        days = defaultdict(list)
        for row in rest:
            if row["trade_time"] is not None:
                days[(row["payer_account"], row["payee_account"], row["amount"], row["currency"],
                      row["basis"], row["trade_time"].date())].append(row)
        def day_pair(payer, payee):
            """A date-only record of the day, or two timed records of one window naming one number (a window
            left to this rule for its date-only records' numbers, item 3)."""
            if payer["id"] in dated or payee["id"] in dated:
                return True
            return (payer["id"] in deferred and payee["id"] in deferred and payer["basis"] == payee["basis"] and abs(_stamp(payer) - _stamp(payee)) <= TOLERANCE
                    and any(_shares(table, payer["id"], payee["id"]) for table in (references, orders)))

        def day_allowed(members):
            payers, payees = sides(members)
            return [(payer["id"], payee["id"]) for payer in payers for payee in payees
                    if day_pair(payer, payee) and rules.allows(payer["id"], payee["id"])]

        eligible = []
        for key, members in sorted(days.items(), key=_key_order):
            payer_account, payee_account, *_, day = key
            payers, payees = sides(members)
            # A relation of a window left here whole (``deferred``) takes part even with no date-only record
            # of its own: the window's other relations must not be compared without it (second external
            # review of 2026-12-10, item 6).
            if (not payers or not payees or not any(row["id"] in dated or row["id"] in deferred for row in members)
                    # Boundary day of either ledger: left for user judgment (P0-2).
                    or any(day in coverage.get(account, ()) for account in (payer_account, payee_account))):
                continue
            eligible.append((key, members))
        for group in _spanning(eligible):
            if len(group) > 1:
                # The payment's day is its component under the same-day rule; unequal counts of payments
                # fold nothing (P0-M).
                every = [row for _, members in group for row in members]
                if (_unequal_payments(every)
                        # A window left here from a day too large to list pair by pair waits whole, joint or not
                        # (second external review of 2026-12-10, item 2).
                        or len(every) > GROUP_LIMIT and any(row["id"] in deferred for row in every)):
                    withheld.update(row["cls"] for row in every)
                    continue
                found, nodes = _joint(group, day_allowed, classes, evidence, timed=False,
                                      estimate=lambda members: len(sides(members)[0]) * len(sides(members)[1]))
                undated = {row["cls"] for _, members in group for row in members if row["id"] not in dated}
                for payer, payee in found:
                    # The timed record is kept.
                    result.append(("same_day", *((node, node not in undated) for node in (payer, payee))))
                    taken.update((payer, payee))
                continue
            [(_, members)] = group
            members = [row for row in members if row["cls"] not in taken]
            payers, payees = sides(members)
            if len(payers) != len(payees):
                # Unequal counts on the day: none folds by the rule (P0-M).
                withheld.update(row["cls"] for row in members)
                continue
            if len(members) > GROUP_LIMIT and any(row["id"] in deferred for row in members):
                # A window left here from a group too large to list pair by pair: it waits (item 3).
                withheld.update(row["cls"] for row in members)
                continue
            if len(members) > GROUP_LIMIT:
                allowed = _listed(payers, payees, _same_day(dated),
                                  lambda payer, payee: payer["id"] in dated or payee["id"] in dated, rules)
            else:
                allowed = [(payer["id"], payee["id"]) for payer in payers for payee in payees
                           if day_pair(payer, payee) and rules.allows(payer["id"], payee["id"])]
            found = [] if allowed is None else settle(payers, payees, allowed, timed=False, **evidence)
            by_id = {row["id"]: row for row in members}
            for payer, payee in found:
                result.append(("same_day", *((by_id[flow_id]["cls"], flow_id in dated) for flow_id in (payer, payee))))
                taken.update((by_id[payer]["cls"], by_id[payee]["cls"]))
    return _keeping(result, classes)


# ---- v20: fold only on a finite list of proofs (P0-M redesign, 2026-12-10) ----
_BARE_AHEAD, _BARE_BEHIND = timedelta(hours=14), timedelta(hours=12)
# The text gate's reading of a "coded" summary. "coded": any numeral or Latin letter (adopted: on the
# measured real cases it held back no fold); "digits": numerals only, the fallback should a later
# measurement find the letters cost too many dots.
GATE = "coded"


_SCRIPTS = ("LATIN", "GREEK", "CYRILLIC")


def _coded(text):
    """Whether a cell holds any numeral (Unicode numeric property), or under GATE "coded" a letter of the
    Latin, Greek or Cyrillic scripts, accented or full-width ones included (v21, M9)."""
    return any(unicodedata.numeric(char, None) is not None or GATE == "coded" and char.isalpha()
               and unicodedata.name(char, "").startswith(_SCRIPTS)
               or GATE == "coded" and unicodedata.name(char, "").startswith(("FULLWIDTH LATIN",)) for char in text)


def _cells(payer, payee):
    """The two summaries as written (ends trimmed), each endpoint's own writings replaced by its role."""
    roles = {}
    for row in (payer, payee):
        paying = row["self_account"] == row["payer_account"]
        for column, role in (("raw_payer_account", "\x01"), ("payer_card", "\x01"), ("payer_display_account", "\x01"),
                             ("payer_account", "\x01"), ("raw_payee_account", "\x02"), ("payee_card", "\x02"),
                             ("payee_display_account", "\x02"), ("payee_account", "\x02"),
                             ("raw_self_account", "\x01" if paying else "\x02"), ("self_card", "\x01" if paying else "\x02"),
                             ("self_source_card", "\x01" if paying else "\x02"),
                             ("self_display_account", "\x01" if paying else "\x02")):
            value = (row.get(column) or "").strip()
            if len(value) >= 6 and roles.setdefault(value, role) != role:
                roles[value] = None
    cells = []
    for row in (payer, payee):
        text = (row.get("summary") or "").strip()
        for value in sorted(roles, key=len, reverse=True):
            if roles[value]:
                text = text.replace(value, roles[value])
        cells.append(text)
    return cells


_INSTRUCTION = re.compile(r"(?:本次|本笔)?(?:付款|支付)指令(号|编号)?\s*[:：]\s*(.+)")
_INSTRUCTION_STATE = re.compile(r"(?:状态|进度|时间|结果|备注).*|(?:已|未|正在|待)?(?:受理|提交|执行|完成|处理|结算|支付|确认|成功|失败|撤销|退回|拒绝)中?")


def _instruction_conflict(payer, payee):
    """Compare like declarations, never a processing state with an instruction ID.

    The bank may name this transfer's other serial even when that row
    is missing from the excerpt. A refund's original serial is not it.
    """
    instructions = []
    for row, other, role in ((payer, payee, "收款"), (payee, payer, "付款")):
        numbers, labels = set(), set()
        for clause in _CLAUSE_BREAKS.split(row.get("summary") or ""):
            text = clause.strip()
            if match := _INSTRUCTION.fullmatch(text):
                kind, value = match.groups()
                if kind:
                    # Keep the complete number as written, including case and separators.
                    numbers.add(value)
                elif re.fullmatch(r"[\w-]+", value) and not _INSTRUCTION_STATE.fullmatch(value):
                    labels.add(value)
            if text.startswith(("本次", "本笔")):
                match = _NAMED_SERIAL.fullmatch(_fold_text(text[2:].strip()))
                serial = _plain_serial(other)
                if match and match[1] == role and serial and match[2] != _fold_text(serial):
                    return True
        instructions.append((numbers, labels))
    return any(a and b and a != b for a, b in zip(*instructions))


def _silent(payer, payee):
    """The summaries say nothing against one transfer: the very same cell, or a side with no code at all."""
    ours, theirs = _cells(payer, payee)
    return (ours == theirs or not _coded(ours) or not _coded(theirs)) and not _instruction_conflict(payer, payee)


def _plain_serial(row):
    """The record's own serial as written, when it can name a transfer (verbatim; no folding)."""
    text = (_own_number(row) or "").strip()
    if (not text or len(set(text)) == 1 or counterparty.is_placeholder(unicodedata.normalize("NFKC", text))
            or _numberless(text) or text.isdigit() and len(text) < 6):
        return None
    return text


def _written_numbers(row, references):
    """The numbers a record names a transfer by: its serial and its declared references."""
    serial = _plain_serial(row)
    return {("reference", scope, value) for scope, values in (references.get(row["id"]) or {}).items()
            for value in values} | ({("serial", serial)} if serial is not None else set())


def _unnamed_marks(payers, payees, reversals, references, near):
    """The marked records of one relation that no number ties to one record of the other ledger (v38).

    ``reversals``: records marked as a reversal, or as possibly reversed, without proof (_reversals). Such
    a record takes part in the rules only when it shares a serial or a declared reference with exactly one
    record of the other ledger that ``near(payer, payee)`` admits, and no other record of its own ledger writes
    that number. Any other is left out of the rules, so its mark neither folds it nor keeps the records
    beside it from folding; the numbers it writes still speak (_named_elsewhere)."""
    sides, left_out = (payers, payees), []
    while True:
        written = defaultdict(lambda: ([], []))
        marked = [(side, row) for side in (0, 1) for row in sides[side] if row["id"] in reversals]
        if not marked:
            return left_out
        for side in (0, 1):
            for row in sides[side]:
                for number in _written_numbers(row, references):
                    written[number][side].append(row)
        unnamed = []
        for side, row in marked:
            shared = [written[number] for number in _written_numbers(row, references) if written[number][1 - side]]
            others = {other["id"]: other for both in shared for other in both[1 - side]}
            if (len(others) != 1 or any(len(both[side]) != 1 for both in shared)
                    or not near(*((row, *others.values()) if side == 0 else (*others.values(), row)))):
                unnamed.append(row)
        if not unnamed:
            return left_out
        # A marked record named only by one left out is named by none that stays.
        left_out += unnamed
        gone = {row["id"] for row in unnamed}
        sides = tuple([row for row in rows if row["id"] not in gone] for rows in sides)


def _named_elsewhere(row, others, left_out, references):
    """Whether a marked record left out of the rules writes a number of ``row`` that none of ``others`` does:
    the number says that ``row`` answers that record, so it folds with no other on time or balances."""
    ours = _written_numbers(row, references)
    theirs = {number for other in left_out if other["self_account"] != row["self_account"]
              for number in _written_numbers(other, references)}
    return bool(ours & theirs - {number for other in others for number in _written_numbers(other, references)})


def _clamped(stamp, delta):
    """``stamp + delta``, held at the calendar's ends (records may sit on 0001-01-01 or 9999-12-31)."""
    try:
        return stamp + delta
    except OverflowError:
        return datetime.max if delta > timedelta(0) else datetime.min


_SECOND = timedelta(microseconds=999_999)
_MINUTE = timedelta(seconds=59, microseconds=999_999)


def _reach(row, dated):
    """The instants the record's source cell allows: its whole day, minute or second as written (shown
    times are cut, not rounded), or the very instant of a cell with fractions of a second (v21, M7)."""
    if row["id"] in dated and row["basis"] != "utc":
        day = row["trade_time"].date()
        return datetime.combine(day, time.min), datetime.combine(day, time(23, 59, 59, 999_999))
    stamp = row["trade_time_utc"] if row["basis"] == "utc" else row["trade_time"]
    if stamp.microsecond:
        return stamp, stamp
    return stamp, _clamped(stamp, _MINUTE if row["id"] in getattr(dated, "minute", ()) else _SECOND)


def _may_meet(row, other, dated, within=TOLERANCE):
    """Whether the two records may stand within TOLERANCE (or ``within``) of each other, whatever their precision or basis."""
    (low, high), (other_low, other_high) = _reach(row, dated), _reach(other, dated)
    if row["basis"] != other["basis"]:
        if row["basis"] == "unqualified":
            low, high = _clamped(low, -_BARE_AHEAD), _clamped(high, _BARE_BEHIND)
        else:
            other_low, other_high = _clamped(other_low, -_BARE_AHEAD), _clamped(other_high, _BARE_BEHIND)
    return other_low <= _clamped(high, within) and low <= _clamped(other_high, within)


# How long before the payer's book a payee's book may stand and still be one transfer read on two
# clocks to the second (advisor ruling of 2026-12-16; D1's own time skew refers here).
AHEAD = timedelta(seconds=30)
HOLDS, OPEN, VIOLATES = "holds", "open", "violates"


def posting_order(payer, payee, dated):
    """Whether the payee's record may follow the payer's: HOLDS, OPEN (not contradicted) or VIOLATES.

    A receipt is booked no earlier than its payment. When both cells write the second, the payee may
    stand up to AHEAD before the payer; when either cell writes only its minute or day, both are read
    at that coarser unit and the payee's unit may not precede the payer's, with no further allowance.
    Records of different time bases are never ordered against each other."""
    if payer["basis"] != payee["basis"]:
        return OPEN
    (low, high), (other_low, other_high) = _reach(payer, dated), _reach(payee, dated)
    if high - low <= _SECOND and other_high - other_low <= _SECOND:
        # Both to the second: the written clocks, AHEAD allowed.
        return HOLDS if _clamped(other_low, AHEAD) >= low else VIOLATES
    if other_high < low:
        return VIOLATES
    return HOLDS if other_low > high else OPEN


def _only_matching(pairs, reach):
    """Whether the clocks allow only this assignment.

    From pair i, draw an arc to j when i's payment could match j's
    receipt. An alternative assignment exists exactly when receipts can
    rotate around a cycle. Never use a local serial or a summary to remove an arc.
    """
    if len(pairs) == 1:
        return True
    if 2 * len(pairs) > GROUP_LIMIT:
        return False
    alternatives = TopologicalSorter()
    for index, (payer, _) in enumerate(pairs):
        low, high = reach[payer["id"]]
        for other, (_, payee) in enumerate(pairs):
            start, end = reach[payee["id"]]
            if other == index or low - end > TOLERANCE or start - high > TOLERANCE:
                continue
            alternatives.add(index, other)
    try:
        alternatives.prepare()
    except CycleError:
        return False
    return True


def _exchangeable(pairs, reach, apart, known, index):
    """The indices of the pairs whose receipts could be exchanged with this one's and each other's, itself among them.

    The arcs are those of ``_only_matching``, less the pairs told apart and those of the pairs already ``known``:
    pairs on one cycle can be matched otherwise, and only those."""
    arcs = [[] if number in known else [
        other for other, (_, payee) in enumerate(pairs)
        if other not in known and frozenset((payer["id"], payee["id"])) not in apart
        and reach[payer["id"]][0] - reach[payee["id"]][1] <= TOLERANCE
        and reach[payee["id"]][0] - reach[payer["id"]][1] <= TOLERANCE] for number, (payer, _) in enumerate(pairs)]
    back = [[] for _ in pairs]
    for number, others in enumerate(arcs):
        for other in others:
            back[other].append(number)

    def reached(links):
        seen, waiting = {index}, [index]
        while waiting:
            for other in links[waiting.pop()]:
                if other not in seen:
                    seen.add(other)
                    waiting.append(other)
        return seen
    return sorted(reached(arcs) & reached(back))


def _inversions(pairs, side):
    """Indices whose opposite record precedes an earlier pair's opposite record."""
    other = 1 - side
    by_end = sorted(pairs, key=lambda pair: pair[side][1])
    latest, taken = None, 0
    for index, pair in sorted(enumerate(pairs), key=lambda item: item[1][side][0]):
        while taken < len(by_end) and by_end[taken][side][1] < pair[side][0]:
            low = by_end[taken][other][0]
            latest = low if latest is None else max(latest, low)
            taken += 1
        if latest is not None and latest > pair[other][1]:
            yield index


def _crossing(pairs):
    """Whether two pairs certainly cross the two ledgers' time order (O(n log n))."""
    return next(_inversions(pairs, 0), None) is not None


def _record_order(orders, payer, payee, dated):
    if orders is not None and payer["basis"] == payee["basis"]:
        key = (payer["payer_account"], payer["payee_account"], payer["amount"], payer["currency"], payer["basis"])
        orders[key].append((_reach(payer, dated), _reach(payee, dated), payer["cls"], payee["cls"]))


def _cross_window_conflicts(short, long):
    """Only pairs that passed their own proof can contradict another window.

    A raw number outside the short window can still fail the long rule's
    balance or scope checks. It must not disqualify an unrelated proved pair.
    """
    disputed = set()
    for key in short.keys() & long.keys():
        entries = short[key] + long[key]
        for side in (0, 1):
            for index in _inversions(entries, side):
                disputed.update(entries[index][2:])
    return disputed


def _linked(payers, payees, dated):
    """A _Union joining every payer and payee that may meet (_may_meet), in sweeps over the records'
    reaches (O(n log n), not one test per pair). Records of one basis meet as written; a payer and a payee of
    two bases meet in a second sweep with the unqualified one widened by the zone span (v21, S1: a record
    of the other basis far away no longer widens the rest)."""
    union = _Union([row["id"] for row in (*payers, *payees)])
    bases = {row["basis"] for row in (*payers, *payees)}
    for basis in bases:
        _sweep(union, [row for row in payers if row["basis"] == basis], [row for row in payees if row["basis"] == basis],
               dated, False)
    if len(bases) > 1:
        for basis in bases:
            _sweep(union, [row for row in payers if row["basis"] == basis],
                   [row for row in payees if row["basis"] != basis], dated, True)
    return union


def _sweep(union, payers, payees, dated, widen):
    spans = []
    for side, group in enumerate((payers, payees)):
        for row in group:
            low, high = _reach(row, dated)
            if widen and row["basis"] == "unqualified":
                low, high = _clamped(low, -_BARE_AHEAD), _clamped(high, _BARE_BEHIND)
            # Two records may meet when [low, high + TOLERANCE] of each overlap.
            spans.append((low, _clamped(high, TOLERANCE), side, row["id"]))
    spans.sort(key=lambda span: (span[0], span[2], span[3]))
    active = ([], [])  # per side: (end, id) of records whose reach may still meet a later start
    for low, end, side, flow_id in spans:
        other = [entry for entry in active[1 - side] if entry[0] >= low]
        for _, peer in other:
            union.union(flow_id, peer)
        # The opposite records met here are now one component with this one: the one reaching furthest
        # stands for them all against any later start.
        active[1 - side][:] = [max(other)] if other else []
        active[side][:] = [entry for entry in active[side] if entry[0] >= low] + [(end, flow_id)]


def _world(case_id, classes, paired, key):
    """One record of each payment of a relation both ledgers write, whatever its basis; marked reversals included. The
    numbers one ledger was delivered under are one book here; ``copies``: {number: the payment's record in its list}."""
    rows = _two_ledger_rows(case_id, classes.books, cross_basis=True, numbers=classes.one_book)
    # A payment one list shows reversed is reversed in every list.
    rows = [row for row in rows if row["id"] not in paired
            and (row["self_account"] not in classes.one_book or paired.isdisjoint(classes.of(row["id"])))]
    chosen, copies = classes.distinct(rows, key), defaultdict(dict)
    slot = lambda row: (row["cls"], key(row), row["self_account"])
    for row in sorted((row for row in rows if row["self_account"] in classes.one_book), key=lambda row: classes.rank(row["id"])):
        copies[slot(row)].setdefault(row["book"], row)
    for row in chosen:
        row["copies"] = copies.get(slot(row)) or {row["book"]: row}
        row["in_conflict"] = any(one["in_conflict"] for one in row["copies"].values())
    return chosen


def _left_out(case_id, pairs, dated, classes):
    """The payer record IDs of the pairs one record of which is not in the list of the number the other names, and that
    list is not proved by its balances to lack just this row: what only another list of the book writes may then have been
    moved under another number."""
    from . import balance_chain
    asked = [(payer, row, named) for payer, payee in pairs for row, other in ((payer, payee), (payee, payer))
             if (named := {one["named"] for one in other["copies"].values()}).isdisjoint(row["copies"])]
    if not asked:
        return set()
    index = balance_chain._movement_index(case_id, {(number, row["currency"]) for _, row, named in asked for number in named},
                                          account_claims=classes.ledger_claims[1], same_side=classes.kept, numbers=classes.one_book)
    found = set()
    for payer, row, named in asked:
        low, high = _reach(row, dated)
        offset = row["trade_time"] - _clock(row)
        moved = -row["amount"] if row["self_account"] == row["payer_account"] else row["amount"]
        if not any(balance_chain.lacks_the_row(index, key, _clamped(low, offset), _clamped(high, offset), moved, owed=key in classes.owed)
                   for key in ((number, row["currency"]) for number in sorted(named))):
            found.add(payer["id"])
    return found


def _reciprocal_gaps(case_id, found, references, classes):
    """Find independent evidence of competing postings on both sides of a serial.

    Two extracts can each omit the other posting. An unexplained debit and
    matching credit are a reason to ask, never a reason to pair other rows.
    Only consider a single serial match without a second issued reference.
    """
    def independent_reference(a, b):
        left = references.get(a["id"]) or {}
        right = references.get(b["id"]) or {}
        return any(set(values).intersection(right.get(scope, ())) for scope, values in left.items())

    pairs = [(a, b) for a, b in found
             if a["basis"] == b["basis"] and a["balance"] is not None and b["balance"] is not None
             and _plain_serial(a) and _plain_serial(a) == _plain_serial(b)
             and not independent_reference(a, b)]
    if not pairs:
        return set()
    def movement(r):
        return -r["amount"] if r["payer_account"] == r["self_account"] else r["amount"]

    wanted = {row["id"] for pair in pairs for row in pair}
    accounts = sorted({classes.one_book.get(row["self_account"], row["self_account"]) for pair in pairs for row in pair})
    source, params = mirror_relations.one_book_source(db.case_flows(case_id), [], classes.one_book)
    rows = db.q_raw(f"""select id, self_account, payer_account, payee_account, amount, currency,
        balance, trade_time, trade_time_utc,
        case when trade_time_utc is null then 'unqualified' else 'utc' end basis
        from {source} where case_id=? and self_account in (select unnest(?::varchar[]))
        order by coalesce(trade_time_utc,trade_time)""", [*params, case_id, accounts])
    # Count each payment once, including same-side judgments already in force.
    rows = [r for r in rows if r["id"] not in classes.kept]
    stamps = {r["id"]: r["trade_time"] for r in rows}
    dated = _Dated(time_precision.day_only(case_id, stamps))
    dated.minute = time_precision.whole_minutes(case_id, stamps)
    ledgers = defaultdict(list)
    for row in rows:
        ledgers[row["self_account"], row["currency"], row["basis"]].append(row)
    gaps = {}
    for (account, currency, basis), book in ledgers.items():
        if not any(r["id"] in wanted for r in book) or any(r["trade_time"] is None for r in book):
            continue
        # An unrelated clock months away does not repair a local gap. If
        # its written interval can overlap this span, no gap is established.
        other = "utc" if basis == "unqualified" else "unqualified"
        competing = ledgers.get((account, currency, other), ())
        if any(r["trade_time"] is None for r in competing):
            continue
        intervals = [_reach(r, dated) for r in competing]
        starts = sorted(low for low, high in intervals)
        stops = sorted(high for low, high in intervals)
        # Never infer an order from file position within overlapping times.
        groups, end = [], None
        for r in book:
            low, high = _reach(r, dated)
            if end is None or low > end:
                groups.append([])
                end = high
            groups[-1].append(r)
            end = max(end, high)
        for i in range(1, len(groups) - 1):
            before, group, after = groups[i-1:i+2]
            targets = [r for r in group if r["id"] in wanted]
            if not targets or len(before) != 1 or len(after) != 1:
                continue
            if any(r["balance"] is None or r["amount"] is None
                   or (r["payer_account"] == r["self_account"]) == (r["payee_account"] == r["self_account"])
                   for r in (*before, *group, *after)):
                continue
            if intervals:
                low, high = _reach(before[0], dated)[0], _reach(after[0], dated)[1]
                ahead, behind = (_BARE_AHEAD, _BARE_BEHIND) if basis == "unqualified" else (_BARE_BEHIND, _BARE_AHEAD)
                if bisect_right(starts, _clamped(high, behind)) > bisect_left(stops, _clamped(low, -ahead)):
                    continue
            with localcontext() as context:
                context.prec = 50
                gap = after[0]["balance"] - before[0]["balance"] - movement(after[0]) - sum(map(movement, group))
                for r in targets:
                    count, remainder = divmod(gap, movement(r))
                    if count > 0 and remainder == 0:
                        gaps[r["id"]] = count
    return {r["id"] for a, b in pairs if a["id"] in gaps and gaps[a["id"]] == gaps.get(b["id"])
            for r in (a, b)}


def _voucher_cells(record):
    return [(cell["column_index"], cell["raw"].strip()) for cell in json.loads(record["numbered"] or "[]")
            if cell.get("role") == "independent_voucher_reference" and cell.get("raw")]


def _card_basis(rows, cards, unresolved, occurrences):
    """Return a basis, None for no support, or False for an active contradiction."""
    from .services.trial_pair_comparison import _matching_reference
    from .source_ledger import currency_of
    entries = {r["posting"]["direction"]: r["posting"] for r in rows}
    if set(entries) != {"in", "out"}:
        return None
    for record in rows:
        e = record["posting"]
        account, card = e["row"]["self_account"], e["own_card"]
        if (e["kind"] != "financial" or e["reported_status"] not in {"source_reported_success", "unknown"}
                or not e["header_scope"] or not currency_of(e) or card == account
                or cards.get(record["flow_id"]) != card
                or not all(re.fullmatch(r"[0-9]{1,128}", n or "") and not counterparty.is_placeholder(n)
                           for n in (account, card))):
            return None
    debit, credit = entries["out"], entries["in"]
    a, b = debit["row"], credit["row"]
    if not (currency_of(debit) == currency_of(credit)
            and a["trade_time"] and a["trade_time"] == b["trade_time"]
            and a["trade_time_utc"] == b["trade_time_utc"]
            and a["amount"] == b["amount"] and _plain_serial(a) and _plain_serial(b)
            and _matching_reference(a["trade_no"], b["trade_no"]) and not re.search(r"[xX]{3,}", a["trade_no"])
            and len({a["self_account"], b["self_account"], debit["own_card"], credit["own_card"]}) == 4
            and debit["own_card"] == b["payer_account"] and credit["own_card"] == a["payee_account"]):
        return None
    # An unresolved row need not have a flow ID. A missing cell cannot
    # exclude a competitor, but a known different currency or amount can.
    for evidence in unresolved:
        # A parser may retain the first candidate alongside a conflict.
        # Neither that value nor a missing cell excludes an alternative.
        issues = set(evidence.get("issues", ())) - {"invalid_direction", "missing_direction", "unknown_status"}
        if issues - {"conflicting_amount", "conflicting_time", "invalid_currency"}:
            return False
        if ("invalid_currency" not in issues and evidence.get("source_currency") in _ISO_CURRENCIES
                and evidence["source_currency"] != currency_of(debit)):
            continue
        other = evidence.get("row", {})
        if ("conflicting_amount" not in issues and other.get("amount")
                and Decimal(other["amount"]).copy_abs() != Decimal(a["amount"])):
            continue
        if "conflicting_time" not in issues and other.get("trade_time"):
            other_day = datetime.fromisoformat(other.get("trade_time_utc") or other["trade_time"]).date()
            target_day = datetime.fromisoformat(a["trade_time_utc"] or a["trade_time"]).date()
            # An unqualified wall clock may be on the adjoining UTC day.
            zone_margin = DAY if bool(other.get("trade_time_utc")) != bool(a["trade_time_utc"]) else timedelta()
            if abs(other_day - target_day) > PENDING_DAYS + zone_margin:
                continue
        endpoints = (other.get("self_account"), evidence.get("own_card"),
                     (evidence.get("counterparty") or {}).get("account"))
        if (all(re.fullmatch(r"[0-9]{1,128}", n or "") and not counterparty.is_placeholder(n) for n in endpoints)
                and set(endpoints).isdisjoint({a["self_account"], b["self_account"], debit["own_card"], credit["own_card"]})):
            continue
        return False
    if (all(e["reported_status"] == "source_reported_success" for e in entries.values())
            and all(time_precision.writes_seconds(r, stamp=r["posting"]["row"]["trade_time"]) for r in rows)
            and datetime.fromisoformat(a["trade_time"]).time() != time.min):
        return "同表同刻同额、双方卡号互指"
    vouchers = [_voucher_cells(r) for r in rows]
    if len(vouchers[0]) != 1 or vouchers[0] != vouchers[1]:
        return None
    column, value = vouchers[0][0]
    if (not _plain_serial({"trade_no": value}) or not _matching_reference(value, value)
            or value == _plain_serial(a) or re.search(r"[xX]{3,}", value)):
        return None
    if occurrences[_plain_serial(a), column, value] != 2:
        return False
    return "同表同额、双方卡号互指且独立凭证号相同"


def _card_proofs(case_id, pairs):
    """Read each common active source once, without joining journal JSON.

    Extra support for just one posting neither supplies nor invalidates
    the original two-sided witness. Never splice across header regions.
    """
    if not pairs:
        return {}
    peers = {one: other for a, b in pairs for one, other in ((a, b), (b, a))}
    cards = {r["flow_id"]: r["self_card"] for r in db.q_raw("""select flow_id,self_card
        from flow_source_card_projection where case_id=? and flow_id in (select unnest(?::bigint[]))
        and self_card is not null""", [case_id, list(peers)])}
    if not cards:
        return {}
    sources = defaultdict(dict)
    for link in db.q_raw("""select s.flow_id,s.source_id,s.source_row from flow_sources s
            join import_source_operations op on op.case_id=s.case_id and op.source_id=s.source_id and op.active
            where s.case_id=? and s.flow_id in (select unnest(?::bigint[]))""", [case_id, list(cards)]):
        sources[link["source_id"]][link["source_row"]] = link["flow_id"]
    proofs, contradicted = defaultdict(set), set()
    for source, links in sorted(sources.items()):
        present = set(links.values())
        if not any(peers[key] in present for key in present):
            continue
        regions, open_rows, numbers = defaultdict(lambda: defaultdict(list)), defaultdict(list), defaultdict(Counter)
        headers = defaultdict(list)
        for row in db.q_raw("""select member_path,source_row from import_records
                where case_id=? and source_id=? and reason_code='repeated_header'
                order by member_path,source_row""", [case_id, source]):
            headers[row["member_path"]].append(row["source_row"])
        # fetchmany limits only the Python side. Bound the SQL projection
        # itself, even when withdrawn rows leave large gaps in record_no.
        pages = db.q_raw("""select min(record_no) lo,max(record_no) hi from import_records
            where case_id=? and source_id=? group by record_no // 512 order by lo""", [case_id, source])
        for page in pages:
            with db.raw_rows("""select member_path,record_no,source_row,disposition,
                    json_extract_string(details_json,'$.source_ledger_evidence') evidence,
                    json_extract_string(details_json,'$.source_field_evidence') numbered,
                    json_extract_string(details_json,'$.source_time_evidence') time_evidence,
                    json_extract_string(details_json,'$.source_time_evidence_limited') time_evidence_limited
                from import_records where case_id=? and source_id=? and record_no between ? and ?
                  and disposition in ('imported','duplicate','unresolved','review')""", [case_id, source, page["lo"], page["hi"]]) as records:
                for row in records:
                    e = json.loads(row["evidence"] or "{}")
                    region = row["member_path"], e.get("header_scope")
                    if row["disposition"] in ("unresolved", "review"):
                        if not region[1] and row["source_row"]:
                            starts = headers[region[0]]
                            index = bisect_right(starts, row["source_row"])
                            if index:
                                region = region[0], starts[index - 1]
                        open_rows[region].append((row["source_row"], e))
                        continue
                    if serial := _plain_serial(e.get("row") or {}):
                        for column, value in _voucher_cells(row):
                            numbers[region][serial, column, value] += 1
                    flow = links.get(row["record_no"])
                    if flow is not None and region[1]:
                        regions[region][flow].append(dict(row, posting=e, flow_id=flow))
        for region, rows in regions.items():
            for first, left in rows.items():
                second = peers[first]
                right = rows.get(second, ())
                if first >= second or len(left) != 1 or len(right) != 1:
                    continue
                potential = [e for _, e in open_rows[region]]
                potential.extend(e for number, e in open_rows[region[0], None]
                                 if number is None or number > int(region[1]))
                basis = _card_basis(left + right, cards, potential, numbers[region])
                if basis is False:
                    contradicted.update((first, second))
                elif basis:
                    proofs[first].add(basis)
                    proofs[second].add(basis)
    return {key: "、".join(sorted(values)) for key, values in proofs.items() if key not in contradicted}


def proved(case_id, held=frozenset(), apart=frozenset(), classes=None, reasons=None, census=None, withheld=None, *, proof_order=None, balance_conflicts=None, waiting=None):
    """[(kept, folded, rule)]: the pairs a proof of the finite list folds; every other record waits.

    With ``reasons`` (a list), each window group left (wholly or partly) unfolded adds (reason, record IDs):
    why no proof held, for measuring the dots a reason costs. With ``census`` (a list), each folded pair
    adds (proof kind, payer, payee, group size, whether only the order counterpart may meet), for measuring
    what each proof carries (diagnostic, 2026-12-11). With ``withheld`` (a set), the class of every record a
    window group leaves waiting is added: the three-day rule does not take it up (v21, M6). With ``waiting``
    (a list), each such group also adds (reason, its records, the precision map), so a census can count the
    complete assignments the clocks allow (diagnostic, 2026-12-16)."""
    def wait(reason, rows):
        if reasons is not None:
            reasons.append((reason, sorted(row["id"] for row in rows)))
        if waiting is not None:
            waiting.append((reason, list(rows), dated))
        if withheld is not None:
            withheld.update(row["cls"] for row in rows)
    classes = classes or _Classes(case_id)
    reversals, paired = classes.reversals
    key = lambda row: (row["payer_account"], row["payee_account"], row["amount"], row["currency"])
    rows = [row for row in _world(case_id, classes, paired, key) if row["cls"] not in held]
    if not rows:
        return []
    # A reversal mark or a reference on any list's record of a payment holds for the payment.
    reversals = reversals | {row["id"] for row in rows if any(one["id"] in reversals for one in row["copies"].values())}
    dated = _precision(case_id, rows)
    from . import event_resolution
    references = event_resolution.declared_references(case_id, sorted({one["id"] for row in rows for one in (row, *row["copies"].values())}))
    for row in rows:
        stated = [found for one in row["copies"].values() if (found := references.get(one["id"]))]
        if len(row["copies"]) > 1 and stated:
            references[row["id"]] = {scope: set().union(*(found.get(scope, ()) for found in stated)) for found in stated for scope in found}
    # The rows stand under each ledger's first number, ``owed`` under those it was delivered with.
    positions = _posting_positions(case_id, rows, classes.owed | {
        (classes.one_book[account], currency) for account, currency in classes.owed if account in classes.one_book})
    told = [frozenset(pair) for pair in classes.expand(apart)]
    spanning = Counter(row["cls"] for row in rows)
    from . import mirror_same_number
    numbered = mirror_same_number.pairs(
        case_id, rows, dated, classes, lambda row: not (row["in_conflict"] or row["id"] in reversals
                                                        or spanning[row["cls"]] > 1), set(told), references)
    taken = {row["id"] for pair in numbered for row in pair}
    rows = [row for row in rows if row["id"] not in taken]
    for pair in numbered:
        _record_order(proof_order, *pair, dated)
        if census is not None:
            census.append(("serial", *pair, 1, True))
    by_key = defaultdict(list)
    for row in rows:
        by_key[key(row)].append(row)
    result = [("serial", *((row["cls"], _clock(row)) for row in pair)) for pair in numbered]
    found, unclosed = [], []
    vouched = set()   # payers whose pair a card proof or a verified bank posting witnesses
    weak_numbers, isolated, given = {}, [], frozenset()
    for _, members in sorted(by_key.items(), key=_key_order):
        payers = [row for row in members if row["self_account"] == row["payer_account"]]
        payees = [row for row in members if row["self_account"] != row["payer_account"]]
        left_out = _unnamed_marks(payers, payees, reversals, references,
                                  lambda payer, payee: _may_meet(payer, payee, dated))
        if left_out:
            gone = {row["id"] for row in left_out}
            payers, payees = ([row for row in side if row["id"] not in gone] for side in (payers, payees))
        if not payers or not payees:
            continue
        union = _linked(payers, payees, dated)
        parts = defaultdict(lambda: ([], []))
        for row in payers:
            parts[union.find(row["id"])][0].append(row)
        for row in payees:
            parts[union.find(row["id"])][1].append(row)
        # A serial can suggest a counterpart or contradict another match.
        # Only a reference declared in a common scope identifies a transfer
        # on its own. Local serials on two excerpts can coincide by chance.
        names = defaultdict(lambda: ([], []))
        for side, group in enumerate((payers, payees)):
            for row in group:
                if (serial := _plain_serial(row)) is not None:
                    names["serial", serial][side].append(row["id"])
                for scope, values in (references.get(row["id"]) or {}).items():
                    for value in values:
                        names["reference", scope, value][side].append(row["id"])
        # A name several records of a side write is unclear: it may name any of them. Written by every
        # record of a window group, though, it tells none of them apart and says nothing there.
        twins, unclear = defaultdict(set), []
        for (left, right) in names.values():
            if len(left) == 1 and len(right) == 1:
                twins[left[0]].add(right[0])
                twins[right[0]].add(left[0])
            elif left and right:
                unclear.append({*left, *right})

        def contradict(payer, payee):
            """Both declare a reference of one scope and the references differ: two documents of one issuer."""
            ours, theirs = references.get(payer["id"]) or {}, references.get(payee["id"]) or {}
            return any(ours[scope] != theirs[scope] for scope in ours.keys() & theirs.keys())

        for left, right in parts.values():
            every = [*left, *right]
            ids = {row["id"] for row in every}
            if not left or not right:
                continue
            # A marked record left out may be the counterpart of any record it stands beside, or carry the
            # number of one here. Then only a declared reference folds a pair of this window: local serials
            # and the order in time hold for a complete window, and the other records wait.
            elsewhere = {row["id"] for own, others in ((left, right), (right, left)) for row in own
                         if left_out and _named_elsewhere(row, others, left_out, references)}
            beside = [row for row in left_out if any(_may_meet(row, other, dated) for other in every)]
            partial = "number_outside_window" if elsewhere else "order_open" if beside else None
            if len(left) != len(right):
                paying = sum(row["self_account"] == row["payer_account"] for row in beside)
                if len(left) + paying != len(right) + len(beside) - paying:
                    wait("counts_unequal", every)
                    continue
                partial = "counts_unequal"
            for reason, hit in (("event_conflict", lambda row: row["in_conflict"]),
                                ("told_apart", lambda row: any(row["id"] in pair and pair <= ids for pair in told)),
                                ("number_shared", lambda row: any(row["id"] in name and not ids <= name for name in unclear)),
                                ("joint_payment", lambda row: spanning[row["cls"]] > 1)):
                if any(hit(row) for row in every):
                    break
            else:
                reason = "mixed_basis" if len({row["basis"] for row in every}) > 1 else None
            if reason:
                wait(reason, every)
                continue
            by_id = {row["id"]: row for row in every}
            # Check pairs named alike first. Naming several records or one
            # outside this window leaves the whole window waiting.
            named = [row for row in every if twins[row["id"]]]
            if any(len(twins[row["id"]]) != 1 or next(iter(twins[row["id"]])) not in by_id for row in named):
                wait("number_outside_window", every)
                continue
            chosen = [(payer, by_id[next(iter(twins[payer["id"]]))]) for payer in left if twins[payer["id"]]]
            if any(contradict(payer, payee) for payer, payee in chosen):
                wait("number_conflict", every)
                continue
            if not all(_may_meet(payer, payee, dated) for payer, payee in chosen):
                wait("number_out_of_time", every)
                continue
            # A number proves a transfer only from AHEAD before the payment on (v31): a receipt booked
            # earlier is another posting, however alike, and the window waits.
            if any(posting_order(payer, payee, dated) == VIOLATES for payer, payee in chosen):
                wait("number_ahead", every)
                continue
            # The numbers must not cross the two ledgers' time order: one ledger certainly first, the
            # other certainly second for the same two numbers is no proof of either pairing.
            reach = {row["id"]: _reach(row, dated) for row in every}

            def crossing(found):
                return _crossing([(reach[payer["id"]], reach[payee["id"]]) for payer, payee in found])
            if crossing(chosen):
                wait("number_against_order", every)
                continue
            if partial:
                chosen = [(payer, payee) for payer, payee in chosen if elsewhere.isdisjoint((payer["id"], payee["id"]))
                          and _shares(references, payer["id"], payee["id"])]
            taken = {row["id"] for pair in chosen for row in pair}
            left, right = ([row for row in side if row["id"] not in taken] for side in (left, right))
            rest = [*left, *right]
            presumed, why = [], None
            if not rest:
                pass
            elif partial:
                why = partial
            elif not any(row["id"] in dated for row in rest):
                order = lambda row: (_stamp(row), positions.get(row["id"], 0))
                presumed = list(zip(sorted(left, key=order), sorted(right, key=order)))
                if not all(_may_meet(payer, payee, dated) for payer, payee in presumed):
                    presumed, why = [], "order_apart"
            elif len(left) != 1:
                why = "dated_several"
            elif _day(left[0]) != _day(right[0]):
                why = "dated_other_day"
            else:
                presumed = [(left[0], right[0])]
            if presumed and any(contradict(payer, payee) for payer, payee in presumed):
                presumed, why = [], "number_conflict"
            if why:
                wait(why, rest)
            if crossing(chosen + presumed):
                wait("number_against_order", every)
                continue
            isolated_window = len(every) == 2 and (not ids.intersection(dated) or _day(every[0]) == _day(every[1]))
            for payer, payee in chosen:
                if _shares(references, payer["id"], payee["id"]):
                    continue
                # A serial its ledger writes on another posting (v31) is no proof and removes no competitor:
                # the pair stands as an unnumbered one would, on closure or an independent witness.
                if payer["id"] in classes.reused_numbers or payee["id"] in classes.reused_numbers:
                    weak_numbers[payer["id"]] = "number_reused"
                elif classes.serial_reused(payer, payee):
                    weak_numbers[payer["id"]] = "serial_column_reused"
                elif any(row["id"] in dated or row["id"] in dated.minute for row in (payer, payee)):
                    weak_numbers[payer["id"]] = "coarse_ledger_clocks"
                else:
                    weak_numbers[payer["id"]] = "ledger_unclosed" if isolated_window else "order_open"
                if isolated_window:
                    isolated.append((payer, payee))
            if census is not None:
                for payer, payee in chosen:
                    if weak_numbers.get(payer["id"]) in {"coarse_ledger_clocks", "serial_column_reused", "number_reused"}:
                        if isolated_window:
                            census.append(("same_day" if ids.intersection(dated) else "order_one",
                                           payer, payee, 1, True))
                        continue
                    serial = _plain_serial(payer)
                    kind = ("serial" if serial is not None and serial == _plain_serial(payee) else
                            "reference" if any(set(values) & set((references.get(payee["id"]) or {}).get(scope, ()))
                                               for scope, values in (references.get(payer["id"]) or {}).items())
                            else "cell")
                    census.append((kind, payer, payee, len(left) + len(chosen), True))
                order_kind = ("order_one" if len(presumed) == 1 and not any(row["id"] in dated for row in rest)
                              else "order_many" if not any(row["id"] in dated for row in rest) else "same_day")
                for index, (payer, payee) in enumerate(presumed):
                    # Only its order counterpart may meet each record: no other pairing of the group exists.
                    alone = all(not _may_meet(payer, other, dated) for other_index, (_, other) in enumerate(presumed)
                                if other_index != index)
                    census.append((order_kind, payer, payee, len(presumed), alone))
            # A local serial cannot remove a competing row and turn the
            # remaining two into an isolated pair. Check the complete set
            # without local numbers, then require both books to close for
            # every match. Isolated named pairs have extra proofs below.
            local = [(a, b) for a, b in chosen if a["id"] in weak_numbers] if len(every) > 2 else []
            proposed = local + presumed
            if proposed and not why:
                # A date spans midnight for competition, but the same-day
                # rule cannot use it to identify a payment on another day.
                same_dates = all((a["id"] not in dated and b["id"] not in dated) or _day(a) == _day(b)
                                 for a, b in proposed)
                if same_dates and _only_matching(proposed, reach):
                    unclosed.append((chosen, proposed, rest))
                    continue
                if rest:
                    wait("order_open", rest)
            found.extend(chosen)
    if unclosed:
        closed = {(payer["id"], payee["id"]) for payer, payee in
                  _closed_between(case_id, classes.listed(pair for _, proposed, _ in unclosed for pair in proposed), dated, classes=classes,
                                  account_claims=classes.ledger_claims[1])}
        for chosen, proposed, rest in unclosed:
            found.extend(chosen)
            if all((payer["id"], payee["id"]) in closed for payer, payee in proposed):
                for payer, payee in proposed:
                    if weak_numbers.pop(payer["id"], None) is None:
                        found.append((payer, payee))
            elif rest:
                wait("ledger_unclosed", rest)
    if isolated:
        witnesses = _card_proofs(case_id, [(a["id"], b["id"]) for a, b in isolated
                                           if a["self_source_card"] and b["self_source_card"]
                                           and _clock(a) == _clock(b)])
        if witnesses:
            vouched.update(witnesses)
            for flow_id in witnesses:
                weak_numbers.pop(flow_id, None)
            if census is not None:
                census[:] = [("card_pair" if a["id"] in witnesses else kind, a, b, size, alone)
                             for kind, a, b, size, alone in census]
            isolated = [(a, b) for a, b in isolated if a["id"] not in witnesses]
        from . import bank_posting_pairs
        supported = bank_posting_pairs.balance_correspondences(case_id, [
            (a["id"], b["id"]) for a, b in isolated
            if weak_numbers[a["id"]] in {"serial_column_reused", "number_reused"}
            and a["id"] not in dated and b["id"] not in dated
            and a["id"] not in dated.minute and b["id"] not in dated.minute
            and _clock(a) == _clock(b)])
        vouched.update(supported)
        for flow_id in supported:
            weak_numbers.pop(flow_id, None)
        isolated = [(a, b) for a, b in isolated if a["id"] not in supported]
        # An isolated pair with both ledgers closed needs no shared number.
        for payer, _ in _closed_between(case_id, classes.listed(isolated), dated, classes=classes, account_claims=classes.ledger_claims[1]):
            weak_numbers.pop(payer["id"], None)
        at_edges, given = _closed_at_edges(case_id, [(a, b) for a, b in isolated if weak_numbers.get(a["id"]) in {"ledger_unclosed", "number_reused"}],
                                           dated, classes)
        for payer, _ in at_edges:
            weak_numbers.pop(payer["id"], None)
    gaps = _reciprocal_gaps(case_id, found, references, classes)
    if balance_conflicts is not None:
        balance_conflicts.update(gaps)
    timed, daily = [], []
    left_out = _left_out(case_id, [pair for pair in found if not _shares(references, pair[0]["id"], pair[1]["id"])], dated, classes)
    for payer, payee in found:
        if payer["id"] in gaps:
            wait("reciprocal_balance_gaps", (payer, payee))
            continue
        if payer["id"] in left_out:
            wait("listed_elsewhere", (payer, payee))
            classes.left_out.add((payer["cls"], payee["cls"]))
            continue
        # A date-only row can compete across midnight but cannot prove a
        # same-day pair there. Even with a shared reference, leave it to
        # the three-day rule to check coverage and both balance chains.
        is_dated = payer["id"] in dated or payee["id"] in dated
        if is_dated and _day(payer) != _day(payee) and payer["id"] not in weak_numbers:
            continue
        _record_order(proof_order, payer, payee, dated)
        if payer["id"] in weak_numbers:
            # Keep the original pair as counterevidence to other windows.
            # Do not offer either row to another automatic pairing.
            wait(weak_numbers[payer["id"]], (payer, payee))
            classes.retired.update((payer["cls"], payee["cls"]))
            continue
        if is_dated:
            daily.append((payer, payee))
        else:
            timed.append((payer, payee))

    def independent(payer, payee):
        return payer["id"] in vouched or _shares(references, payer["id"], payee["id"])

    beside = _not_elsewhere(case_id, [pair for pair in daily if not independent(*pair)], reversals)

    def without_lone(timed, daily):
        """The pairs nothing left over nearby speaks against. A pair let go leaves two rows more, so this runs until none goes."""
        while True:
            timed = _lone_nearby(by_key, key, timed, dated, reversals, wait, {row["id"] for pair in daily for row in pair}, independent)
            paired = {row["id"] for pair in (*timed, *daily) for row in pair}
            crowded = [pair for pair in daily if not independent(*pair) and (any(
                row["id"] not in paired and row["id"] not in reversals and any(
                    row["basis"] != one["basis"] or _within(row, one, dated, PENDING_DAYS) for one in pair)
                for row in by_key[key(pair[0])]) or not beside[pair[0]["id"]] <= paired | taken)]
            if not crowded:
                return timed, daily
            for payer, payee in crowded:
                wait("lone_nearby", (payer, payee))
                # The day is all that joins them: no later rule may take it up again.
                classes.retired.update((payer["cls"], payee["cls"]))
            gone = {payer["id"] for payer, _ in crowded}
            daily = [pair for pair in daily if pair[0]["id"] not in gone]

    timed, daily = without_lone(timed, daily)
    asked, gone = [pair for pair in timed if not independent(*pair)], set()
    from . import mirror_doubts
    doubted = mirror_doubts.doubted(case_id, [[pair] for pair in asked], classes, classes.one_book, given)
    broken = {payer["id"] for (payer, _), lacking in
              zip(asked, _broken(case_id, classes.listed(asked), dated, classes.unposted, owed=classes.owed,
                                 account_claims=classes.ledger_claims[1], numbers=classes.one_book)) if all(lacking)}
    for pair in asked:
        if pair[0]["id"] in doubted | broken:
            wait("counter_records" if pair[0]["id"] in doubted else "both_ledgers_broken", pair)
            gone.add(pair[0]["id"])
    if gone:  # A pair let go leaves two lone records.
        timed, daily = without_lone([pair for pair in timed if pair[0]["id"] not in gone], daily)
    shifted = _shifted(case_id, [pair for pair in (*timed, *daily) if not independent(*pair)], by_key, key,
                       {row["id"] for pair in (*timed, *daily) for row in pair}, dated, classes)
    if shifted:
        for pair in (*timed, *daily):
            if pair[0]["id"] in shifted:
                wait("ledger_unclosed", pair)
        timed, daily = without_lone(*([pair for pair in found if pair[0]["id"] not in shifted] for found in (timed, daily)))
    for payer, payee in daily:
        result.append(("same_day", (payer["cls"], payer["id"] in dated), (payee["cls"], payee["id"] in dated)))
    for payer, payee in timed:
        result.append(("120s", (payer["cls"], _clock(payer)), (payee["cls"], _clock(payee))))
    return _keeping(result, classes)


def _not_elsewhere(case_id, pairs, reversals):
    """{payer record ID of a pair: the other rows of either book, within PENDING_DAYS, that may be the pair's payment or receipt
    though they do not name the other book}: same amount, currency and way, and written to nobody or to a number the case has
    no book for. That may be a go-between, whatever name stands beside it (v69)."""
    found = {payer["id"]: set() for payer, _ in pairs}
    if not pairs:
        return found
    from . import mirror_cards
    rows = db.q_raw(f"""with {mirror_cards._SOME_MOVES},
            asked as (select unnest(?::bigint[]) payer,unnest(?::bigint[]) payee),
            books as (select distinct coalesce(i.ledger,f.self_account) own from ledger_key_flows f
                left join standing_ledger_identities i on i.case_id=f.case_id and i.member=f.self_account
                where f.case_id=? and coalesce(f.self_account,'')<>'')
        select a.payer pair,r.id from asked a join moves p on p.id in (a.payer,a.payee) join moves r
            on r.own=p.own and r.paying=p.paying and r.amount=p.amount and r.currency=p.currency and r.id not in (a.payer,a.payee)
                and r.clock between p.clock-interval {PENDING_DAYS.days + 1} day and p.clock+interval {PENDING_DAYS.days + 1} day
        where not r.inside and coalesce(r.other,'') not in (select own from books)
            and r.id not in (select flow_id from same_side_folds where case_id=? and flow_id<>kept_id)""",
                    [*mirror_cards._moves_of(case_id, sorted({str(payer["amount"]) for payer, _ in pairs})),
                     [payer["id"] for payer, _ in pairs], [payee["id"] for _, payee in pairs], case_id, case_id])
    for row in rows:
        if row["id"] not in reversals:
            found[row["pair"]].add(row["id"])
    return found


LONE_REACH = timedelta(minutes=10)
# How far apart two ledgers may book one transfer: as far as the three-day rule reads (RULE_DAYS), on the clock (v39).
WHOLE_REACH = timedelta(days=3)


def _lone_nearby(by_key, key, pairs, dated, reversals, wait, folded, independent):
    """The 120-second pairs that stand, the others waiting with ``lone_nearby`` (advisor ruling of 2026-12-16).

    A pair the rule folds on the clocks or a local serial alone does not stand when a lone record of its
    relation (same ends, amount and currency, on either own ledger, folded by no rule, no reversal mark) is
    booked within LONE_REACH of either record (a date-only record: its day; another time basis: always):
    that record may be either one's counterpart. So it does when a lone payment and a lone receipt within
    WHOLE_REACH could be this receipt's and this payment's own (v39), and when one clock that is off by a fixed time would
    read a lone payment, a lone receipt and all pairs between them otherwise (``_crossed``, v67). The pair waits; the lone records are
    left to the later rules, and those no rule folds wait in the pair's group. A pair let go leaves two lone records, so this runs until nothing changes. A pair a declared reference, a card
    proof or a verified bank posting witnesses (``independent``) stands. ``folded``: the records this step
    folds by the same-day rule, which are no lone records either (advisor review of c85ce5b9)."""
    standing = list(pairs)
    paired = {row["id"] for pair in standing for row in pair} | set(folded)
    while True:
        released = []
        for payer, payee in standing:
            if independent(payer, payee):
                continue
            lone = [row for row in by_key[key(payer)] if row["id"] not in paired and row["id"] not in reversals]
            near = any(row["basis"] != other["basis"] or _within(row, other, dated, LONE_REACH)
                       for row in lone for other in (payer, payee))
            if near or _swaps(payer, payee, lone, dated):
                released.append((payer, payee))
        if not released:
            released = _read_crosswise(by_key, key, standing, dated, reversals, paired, independent)
        if not released:
            return standing
        gone = {row["id"] for pair in released for row in pair}
        for payer, payee in released:
            # Only the pair waits (advisor ruling on the replay of 65040f84): a later rule may still fold
            # the lone records on its own evidence; those it cannot fold join the pair's pending group.
            wait("lone_nearby", [payer, payee])
        standing = [pair for pair in standing if pair[0]["id"] not in gone]
        paired -= gone


def _read_crosswise(by_key, key, standing, dated, reversals, paired, independent):
    """The standing pairs that ``_crossed`` finds on their own relation."""
    groups, found = defaultdict(list), []
    for pair in standing:
        if not independent(*pair):
            groups[key(pair[0])].append(pair)
    for name, pairs in groups.items():
        lone = [row for row in by_key[name] if row["id"] not in paired and row["id"] not in reversals]
        paid = [row for row in lone if row["self_account"] == row["payer_account"]]
        got = [row for row in lone if row["self_account"] != row["payer_account"]]
        if paid and got:
            open_ones = [*paid, *(payer for payer, _ in pairs)]
            crossed = _crossed(pairs, got, lambda receipt: open_ones, dated)
            found += [pair for pair in pairs if pair[0]["id"] in crossed]
    return found


def _swaps(payer, payee, lone, dated):
    """Whether a lone payment may be this receipt's own and a lone receipt this payment's own, within WHOLE_REACH."""
    paid, got = ([row for row in lone if (row["self_account"] == row["payer_account"]) == paying] for paying in (True, False))
    return (any(_within(row, payee, dated, WHOLE_REACH) and posting_order(row, payee, dated) != VIOLATES for row in paid)
            and any(_within(payer, row, dated, WHOLE_REACH) and posting_order(payer, row, dated) != VIOLATES for row in got))


def _crossed(pairs, got, payments, dated):
    """The payer record IDs of the pairs that may be read crosswise by one clock that is off by a fixed time: a lone receipt
    (``got``) is then the first payment's own, each receipt the next payment's, and the last one a lone payment's. All these stand
    equally far apart, whichever comes first, within WHOLE_REACH; what a transfer takes may differ by LONE_REACH.
    ``payments(receipt)``: the open payments that may be this receipt's by their ends, those of ``pairs`` among them."""
    receipt_of, crossed, met = {payer["id"]: payee for payer, payee in pairs}, set(), {}
    def around(receipt):
        """[(payment, least, most time from it to the receipt)] within reach."""
        if receipt["id"] not in met:
            low, high = _reach(receipt, dated)
            met[receipt["id"]] = [(row, low - _reach(row, dated)[1], high - _reach(row, dated)[0]) for row in payments(receipt)
                                  if _within(row, receipt, dated, WHOLE_REACH)]
        return met[receipt["id"]]
    for first in got:
        for payer, least, most in around(first):
            if payer["id"] not in receipt_of:
                continue
            seen, paths = {payer["id"]}, [(payer["id"],)]
            while paths:
                path = paths.pop()
                for other, low, high in around(receipt_of[path[-1]]):
                    if other["id"] in seen or low > most + LONE_REACH or least > high + LONE_REACH:
                        continue
                    if other["id"] in receipt_of:
                        seen.add(other["id"])
                        paths.append((*path, other["id"]))
                    else:
                        crossed.update(path)
    return crossed


def _within(row, other, dated, reach):
    """Whether the two records may stand within ``reach`` of each other, at their written precision."""
    (low, high), (other_low, other_high) = _reach(row, dated), _reach(other, dated)
    return other_low <= _clamped(high, reach) and low <= _clamped(other_high, reach)


def unproven_reasons(case_id):
    """Counter of why window groups of the case were left unfolded, read as if the user had judged no pair
    (diagnostic, for measurement; the stored folds are rebuild's)."""
    reasons = []
    proved(case_id, reasons=reasons)
    return Counter(reason for reason, _ in reasons)


def proof_census(case_id):
    """Candidate diagnostics before final vetoes, not a count of accepted pairs.

    Counter of window candidates by (proof kind, both ledgers
    closed around the pair by balance chains, only the order counterpart may meet), and the unproven
    reasons. Proof kinds: serial, reference, order_one, order_many, same_day."""
    found, reasons, classes = [], [], _Classes(case_id)
    proved(case_id, classes=classes, reasons=reasons, census=found)
    if not found:
        return Counter(), Counter(reason for reason, _ in reasons)
    rows = [row for _, payer, payee, _, _ in found for row in (payer, payee)]
    dated = _precision(case_id, rows)
    closed = {(pair[0]["id"], pair[1]["id"]) for pair in _closed_between(case_id, classes.listed((p, q) for _, p, q, _, _ in found), dated, classes=classes)}
    tally = Counter((kind, (payer["id"], payee["id"]) in closed, alone) for kind, payer, payee, _, alone in found)
    order = [(payer, payee) for kind, payer, payee, _, _ in found
             if kind in {"order_one", "order_many", "same_day"} and (payer["id"], payee["id"]) not in closed]
    for key, count in unclosed_census(case_id, order, dated, classes.owed).items():
        tally[("unclosed", *key)] += count
    return tally, Counter(reason for reason, _ in reasons)


def proof_window(intervals):
    """The envelope of both written intervals on their common comparison clock."""
    bounds = [(low, high) if day_only else (_clamped(low, -TOLERANCE), _clamped(high, TOLERANCE))
              for (low, high), day_only in intervals]
    return min(low for low, _ in bounds), max(high for _, high in bounds)


def _ledger_spans(pairs, dated):
    for pair in pairs:
        low, high = proof_window((_reach(row, dated), row["id"] in dated) for row in pair)
        for row in pair:
            # Balance ledgers use their own wall clock. The comparison clock
            # is UTC when the two records state offsets, which may differ.
            offset = row["trade_time"] - _clock(row)
            yield row, (_clamped(low, offset), _clamped(high, offset))


def _chain_by_time(rows):
    """Whether the rows close as a balance chain in time order, with any order inside a tie of one time
    (tried exhaustively up to 6 rows a tie). Returns (closes, needed a reordered tie, smallest residual)."""
    from itertools import permutations
    groups = defaultdict(list)
    for row in rows:
        groups[row["trade_time"]].append(row)
    ordered = [groups[key] for key in sorted(groups)]
    def moves(row):
        if not row["payer_account"] and not row["payee_account"]:  # a move inside the account that states no way
            return row["amount"], -row["amount"]
        return (row["amount"] if row["self_account"] == row["payee_account"] else -row["amount"],)
    residual, reordered = Decimal(0), False

    def chains(previous, group):
        """Some order of the tie continues the chain from previous: the last row of that order, or None."""
        for order in permutations(group) if len(group) <= 6 else [tuple(group)]:
            balance, ok = previous, True
            for row in order:
                if balance is not None and row["balance"] - balance not in moves(row):
                    ok = False
                    break
                balance = row["balance"]
            if ok:
                return order
        return None
    previous = None
    for group in ordered:
        order = chains(previous, group)
        if order is None:
            # The smallest gap of the plain order, to tell fees and rounding from a missing row.
            balance = previous
            for row in group:
                if balance is not None:
                    gap = min(abs(row["balance"] - balance - moved) for moved in moves(row))
                    residual = gap if not residual or gap < residual else residual
                balance = row["balance"]
            return False, reordered, residual
        reordered = reordered or list(order) != group
        previous = order[-1]["balance"]
    return True, reordered, residual


def unclosed_census(case_id, pairs, dated, owed=frozenset()):
    """Counter of why a side of each pair is not closed around it (diagnostic, 2026-12-11): no_balance,
    source_edge (no record of that ledger before or after the span), same_time_duplicate (two records of the
    ledger at one time, one amount and direction in the span), tie_order (closes in time order once a tie is
    reordered), small_gap (a gap of at most 1.00 or 1% of the amount), closes_by_time (the rows close in time
    order: the chain evidence alone says otherwise), broken (a true break). Keys (side, reason)."""
    from . import balance_chain
    tally = Counter()
    spans = list(_ledger_spans(pairs, dated))
    closed = balance_chain.closed_by_time(case_id, [(row["self_account"], row["currency"], low, high)
                                                    for row, (low, high) in spans], owed=owed)
    reasons = [["closed", "closed"] for _ in pairs]
    for index, ((row, (low, high)), ok) in enumerate(zip(spans, closed)):
        side = "payer" if index % 2 == 0 else "payee"
        if ok:
            continue
        found = balance_chain._span_rows(case_id, row["self_account"], row["currency"], low, high, whole=False) or {}
        rows = sorted(found.values(), key=lambda item: (item["trade_time"], int(item["id"])))
        inside = [item for item in rows if low <= item["trade_time"] <= high]
        if any(item["balance"] is None for item in inside) or not inside:
            reason = "no_balance"
        elif not any(item["trade_time"] < low for item in rows) or not any(item["trade_time"] > high for item in rows):
            reason = "source_edge"
        elif any(count > 1 for count in Counter((item["trade_time"], item["amount"], item["self_account"] == item["payee_account"])
                                                for item in inside).values()):
            reason = "same_time_duplicate"
        else:
            closes, reordered, residual = _chain_by_time(rows)
            if closes:
                reason = "tie_order" if reordered else "closes_by_time"
            elif residual and residual <= max(Decimal("1.00"), row["amount"] / 100):
                reason = "small_gap"
            else:
                reason = "broken"
        tally[side, reason] += 1
        reasons[index // 2][index % 2] = reason
    for payer_reason, payee_reason in reasons:
        tally["pair", payer_reason, payee_reason] += 1
    return tally


def _keeping(found, classes):
    """[(kept, folded, rule)] of pairs given as [(rule, (payment, order), (payment, order))].

    The kept record's relation carries the transfer's money. A same-side
    payment judged one keeps the record kept for it, so its money stays on
    that record's relation whichever of its relations the other ledger meets
    (recheck of 99d0198, item 7). Otherwise ``order``, the rule's own (the
    earlier clock, the timed record), decides, and a tie goes to the first
    original row by content (``same_side_pairs.stable_keys``), never to an
    internal ID; only records with no original row fall back to it."""
    def rank(rule, side):
        payment, order = side
        # A record that names no other account has no relation to carry the money on: rebuild's order says so first.
        return rule == "decided_same" and order[0], payment not in classes.members, order
    stable = classes.stable({payment for rule, left, right in found if rank(rule, left) == rank(rule, right)
                             for payment, _ in (left, right)})
    result = []
    for rule, left, right in found:
        kept, folded = sorted((left, right), key=lambda side: (*rank(rule, side), stable.get(side[0], ()), side[0]))
        result.append((kept[0], folded[0], rule))
    return result


def _candidate_rows(case_id, source, params, ids):
    """What the pending groups read of these records, in time order."""
    return db.q_raw(f"""select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
                f.trade_time,f.trade_time_utc,f.summary,f.trade_no,f.payer_name,f.payee_name,
                f.raw_payer_account,f.raw_payee_account,f.raw_self_account,f.payer_card,f.payee_card,f.self_card,
                f.self_source_card,f.payer_display_account,f.payee_display_account,f.self_display_account,
                case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis,
                exists(select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                       and m.status='conflict') event_conflict
            from {source} f where f.case_id=? and f.id in (select unnest(?::bigint[]))
            order by f.trade_time,f.id""", [*params, case_id, ids]) if ids else []


def _pending_candidates(case_id, used, classes=None):
    """Opposite own-ledger records of one key left unfolded by the rules.

    A record whose counterparty has no own ledger in the case (a card number,
    say, while the owner's ledger books by account) is linked by name alone
    (F34): when the counterparty name it states is the own name one ledger
    states, and exactly one such ledger holds an opposite record of this
    amount and currency with the same other party, the record waits under
    that ledger's key (``link_payer`` / ``link_payee``), never folded by a
    rule: nothing but the name ties the two accounts.

    A masked or scientific-notation number whose visible digits fit several
    own accounts (F15/F12) is ambiguous: the record and every opposite record
    on those accounts come back with ``ambiguous_partners`` (the ambiguous
    records each opposite record may answer), for one group with no pairing.

    A record that names no other account at all (v49) meets an opposite record that names its account, of its amount
    and currency within TOLERANCE of it, in the ledger of that record (``unnamed_partners``, their IDs and ledgers;
    _with_unnamed joins them). A name it states for the other party must be that ledger's own, unless the two
    records write one serial."""
    # Read narrow first, wide last (RR investigation, 2026-12-11): the keys are found on a
    # narrow projection of effective_flows read once, and only the chosen records' display
    # columns are read whole (a large case has some thousand candidates among 10^5 flows;
    # reading every flow whole held about 1 GiB). The names its ledgers state come first, by
    # themselves: the statement then holds one row per possible candidate, and of the number
    # and the name it writes only its counterparty's (1.5 million records, 2026-12-24).
    # All of these reads see one transaction.
    with nullcontext() if db.in_read_snapshot() else db.transaction():
        classes = classes or _Classes(case_id)
        source, params = mirror_relations.comparison_source(classes.books, case_id)
        reversals, paired = classes.reversals
        from . import evidence_resolution
        ledgers = db.q_raw(f"""select distinct self_account account,trim(self_name) own_name
            from {source} where case_id=? and coalesce(self_account,'')<>''""", [*params, case_id])
        # Several accounts of one holder may stand under one card: whose card it is, one of them, says
        # nothing of a payment to the card that another of them books.
        beside = db.q_raw(f"""select distinct {evidence_resolution.sql_key('own_card')} card,account from (
                select distinct c.own_card,e.self_account account from flow_source_cards c join {source} e on e.id=c.flow_id
                where e.case_id=? and c.case_id=? and c.own_card<>e.self_account)""", [*params, case_id, case_id])
        unnamed = _unnamed_partners(case_id, source, params, beside)
        # A row that writes its own card as the other end is read without one (own_transfers); where it waits by that
        # card, the account it may be stands there (mirror_cards).
        payer, payee = ("coalesce(nullif(e.payer_account,''),d.account)", "coalesce(nullif(e.payee_account,''),d.account)")
        chosen = db.q_raw(f"""with unnamed as materialized (
                select unnest(?::bigint[]) id,unnest(?::bigint[]) partner,unnest(?::varchar[]) account,unnest(?::varchar[]) own
            ), base as materialized (
                select e.id,{payer} payer_account,{payee} payee_account,e.self_account=e.payer_account paying,e.amount,e.currency,
                    case when e.self_account=e.payer_account then e.raw_payee_account else e.raw_payer_account end raw_counter,
                    {counterparty.sql_unmarked('case when e.self_account=e.payer_account then e.payee_name else e.payer_name end')} counter_name
                from {source} e left join (select flow_id,min(account) account from mirror_card_doubts where case_id=?
                    group by flow_id) d on d.flow_id=e.id
                where e.case_id=? and e.amount>0 and e.currency in {_CURRENCIES_SQL}
                  and coalesce({payer},'')<>'' and coalesce({payee},'')<>'' and {payer}<>{payee}
                  and e.self_account in (e.payer_account,e.payee_account)
                  and e.trade_time is not null
                  -- Two records sharing one scoped reference whose stated facts
                  -- differ (a second apart, say) are no confirmed event and no
                  -- rule pair, but the user may still judge them.
                  and not exists (select 1 from event_members m where m.case_id=? and m.flow_id=e.id
                                  and (m.status='confirmed' or m.status='conflict' and m.reason<>'conflicting_event_facts'))
            ), ledgers as materialized (
                select unnest(?::varchar[]) account,unnest(?::varchar[]) own_name
            ), own as (
                select distinct account from ledgers
            ), named as (
                select account,own_name from ledgers where coalesce(own_name,'')<>''
            ), loose as (
                select b.id,b.paying,b.payer_account,b.payee_account,b.amount,b.currency,b.raw_counter,b.counter_name,
                    case when b.paying then b.payee_account else b.payer_account end counter
                from base b
            ), carded as (
                -- A card that may be the account another ledger's row stands on, and that row (mirror_cards).
                select flow_id id,account,peer_id,alone from mirror_card_doubts where case_id=?
            ), digits as (
                -- A masked or scientific-notation number whose visible digits fit
                -- an own account links to it by the digits (F15/F12), whatever the name.
                select l.id,m.account from loose l
                    join account_partial_matches m on m.case_id=? and m.flow_id=l.id and m.raw=l.raw_counter
                where m.account in (select account from own) and l.counter not in (select account from own)
            ), disputed as (
                select entity_id account,unnest(json_extract_string(details_json,'$.disputed_cards[*]')) card
                from resolution_entities where case_id=? and contains(details_json,'"disputed_cards"')
            ), beside as (
                select unnest(?::varchar[]) card,unnest(?::varchar[]) account
            ), under as (
                -- Of those, the accounts whose ledger holds an opposite record, and those one that names nobody met (``unnamed``).
                select u.id,u.account from (
                    select l.*,s.account from loose l join beside s on s.card={evidence_resolution.sql_key('l.raw_counter')}
                    where s.account<>l.counter
                    union select l.*,d.account from loose l join disputed d on d.card=l.counter and d.account<>l.counter) u
                where (u.id,u.account) in (select (partner,own) from unnamed)
                    or exists (select 1 from base o where o.paying<>u.paying and o.amount=u.amount and o.currency=u.currency
                        and o.payer_account=case when u.paying then u.payer_account else u.account end
                        and o.payee_account=case when u.paying then u.account else u.payee_account end)
            ), names as (
                select own_name,min(account) first_account,max(account) last_account,count(*)>8 many from named group by own_name
            ), sides as materialized (
                select id,coalesce(paying,false) paying,case when paying then payer_account else payee_account end account,
                    case when paying then payee_account else payer_account end other,amount,currency from base
            ), called as materialized (
                -- The records that name the holder of a ledger. One holder may have thousands of ledgers and be named in
                -- thousands of records, and one ledger may state thousands of names: of a holder of many ledgers only those
                -- with an opposite record are ever put beside the record, never all.
                select l.id,coalesce(l.paying,false) paying,case when l.paying then l.payer_account else l.payee_account end account,
                    l.counter,l.amount,l.currency,l.counter_name,n.many
                from loose l join names n on n.own_name=l.counter_name
            ), fits as (
                -- Only an account whose ledger holds an opposite record, or one that names nobody (``unnamed``), is asked for.
                -- A semi join, which passes the pairs through; an exists held them all, several for each record.
                select l.id,n.account from called l join named n on n.own_name=l.counter_name
                    semi join sides o on o.account=n.account and o.other=l.account
                        and o.amount=l.amount and o.currency=l.currency and o.paying=(not l.paying)
                    where not l.many
                union select l.id,o.account from (select * from called where many) l
                    join (select distinct paying,account,other,amount,currency from sides) o on o.other=l.account
                    and o.amount=l.amount and o.currency=l.currency and o.paying<>l.paying
                    where (o.account,l.counter_name) in (select (account,own_name) from named)
                union select l.id,u.own from called l join unnamed u on u.partner=l.id
                    where (u.own,l.counter_name) in (select (account,own_name) from named)
                union select id,account from digits
                -- A spelling of the same digits that does not join (split at other
                -- places, or under another name) may still be the account (F15).
                union select l.id,m.account from loose l
                    join account_spelling_matches m on m.case_id=? and m.raw=l.raw_counter
                -- A card kept apart from an account (disputed_cards), or written on the own rows of another.
                union select id,account from under
            ), contested as (
                -- Such a payment more than one account answers, the one it is read as or another it may be: it waits
                -- with all of them (``ambiguous``) and is taken from none.
                select l.id,n.account from loose l
                    join (from fits union select id,counter from loose where counter in (select account from own)) n on n.id=l.id
                where (l.id in (select id from under) or l.counter in (select card from disputed))
                  and (l.counter not in (select account from own) or n.account=l.counter or (l.id,n.account) in (select (id,account) from under))
                  and ((l.id,n.account) in (select (partner,own) from unnamed)
                    or exists (select 1 from base o where o.paying<>l.paying and o.amount=l.amount and o.currency=l.currency
                        and o.payer_account=case when l.paying then l.payer_account else n.account end
                        and o.payee_account=case when l.paying then n.account else l.payee_account end))
                qualify count(*) over (partition by l.id)>1
            ), ambiguous as (
                select id from digits group by id having count(distinct account)>1
                union select id from contested
                union select id from carded where not alone
                -- Its name or its digits say another ledger: it may be either's.
                union select c.id from carded c join loose l on l.id=c.id join names n on n.own_name=l.counter_name
                    where (n.first_account<>c.account or n.last_account<>c.account) and l.counter not in (select account from own)
                        -- Which book of that holder it is, the relation of the two books says (mirror_couples).
                        and c.id not in (select unnest(?::bigint[]))
                union select c.id from carded c join digits d on d.id=c.id where d.account<>c.account
                -- Or a record that names nobody may be its other half, or it may be that of a third ledger's (``unnamed``).
                union select c.id from carded c join unnamed u on u.partner=c.id where u.own<>c.account
                union select c.id from carded c join unnamed u on u.id=c.id where u.account<>c.account
            ), carded_names as materialized (
                -- Few rows, found by themselves: met with every ledger row in one join, whatever its order, a case of
                -- a hundred thousand records took more than the budget.
                select * from called l
                where l.id in (select id from carded) and l.id in (select id from ambiguous) and l.counter not in (select account from own)
            ), opposite as (
                select l.id partial_id,o.id from loose l join (from digits union from contested) d on d.id=l.id
                    join base o on case when o.paying then o.payer_account else o.payee_account end=d.account
                    and o.amount=l.amount and o.currency=l.currency
                    and case when l.paying then o.payer_account=l.payer_account and o.payee_account=d.account
                             else o.payee_account=l.payee_account and o.payer_account=d.account end
                where l.id in (select id from ambiguous)
                union select partner,id from unnamed where partner in (select id from ambiguous)
                union select id,partner from unnamed where id in (select id from carded) and id in (select id from ambiguous)
                union select id,peer_id from carded where id in (select id from ambiguous)
                union select l.id,o.id from sides o join (select l.*,n.account named from carded_names l
                        join named n on n.own_name=l.counter_name where not l.many) l on o.account=l.named and o.other=l.account
                    and o.amount=l.amount and o.currency=l.currency and o.paying<>l.paying
                union select l.id,o.id from sides o join (select * from carded_names where many) l on o.other=l.account
                    and o.amount=l.amount and o.currency=l.currency and o.paying<>l.paying
                    where (o.account,l.counter_name) in (select (account,own_name) from named)
            ), linked as (
                select l.id,l.paying,min(n.account) link_account from loose l join fits n on n.id=l.id
                where (l.counter not in (select account from own) or (l.id,n.account) in (select (id,account) from under))
                  and n.account<>l.counter
                  and l.id not in (select id from ambiguous)
                  and (exists (select 1 from base o where case when o.paying then o.payer_account else o.payee_account end=n.account
                      and o.amount=l.amount and o.currency=l.currency
                      and case when l.paying then o.payer_account=l.payer_account and o.payee_account=n.account
                               else o.payee_account=l.payee_account and o.payer_account=n.account end)
                    or (l.id,n.account) in (select (partner,own) from unnamed))
                  and l.id not in (select id from carded)
                group by l.id,l.paying having count(distinct n.account)=1
                union select l.id,l.paying,c.account from loose l join carded c on c.id=l.id
                where l.id not in (select id from ambiguous)
            ), keyed as (
                select b.id,b.payer_account,b.payee_account,b.paying,b.amount,b.currency,
                    case when not k.paying then k.link_account end link_payer,
                    case when k.paying then k.link_account end link_payee
                from base b left join linked k on k.id=b.id
            ), keys as (
                select coalesce(link_payer,payer_account) key_payer,coalesce(link_payee,payee_account) key_payee,amount,currency
                from keyed group by all having count(distinct case when paying then payer_account else payee_account end)>1
            ) select b.id,b.link_payer,b.link_payee,
                (select list(o.partial_id order by o.partial_id) from opposite o where o.id=b.id) ambiguous_partners,
                b.id in (select partial_id from opposite) ambiguous,
                (select list([u.partner::varchar,u.account] order by u.partner) from unnamed u where u.id=b.id) unnamed_partners,
                b.id in (select id from carded union select peer_id from carded) carded
            from (from keyed union all select distinct id,null,null,null::boolean,null,null,null,null from unnamed
                where id not in (select id from keyed)) b where exists(select 1 from keys k where k.key_payer=coalesce(b.link_payer,b.payer_account)
                and k.key_payee=coalesce(b.link_payee,b.payee_account) and k.amount=b.amount and k.currency=b.currency)
              or b.id in (select partial_id from opposite) or b.id in (select id from opposite)
              or b.id in (select id from unnamed) or b.id in (select partner from unnamed)""",
            [*map(list, unnamed), *params, case_id, case_id, case_id, [row["account"] for row in ledgers], [counterparty.unmarked(row["own_name"]) for row in ledgers],
             case_id, case_id, case_id, [row["card"] for row in beside], [row["account"] for row in beside], case_id, sorted(classes.coupled)])
        found = {row["id"]: row for row in chosen}
        rows = _candidate_rows(case_id, source, params, sorted(found))
    for row in rows:
        more = found[row["id"]]
        row.update(link_payer=more["link_payer"], link_payee=more["link_payee"],
                   ambiguous_partners=more["ambiguous_partners"], ambiguous=more["ambiguous"],
                   unnamed_partners=more["unnamed_partners"], carded=more["carded"])
    # Both records of a proven reversal pair are no candidates; any other marked record folds only with
    # the record a number names (_unnamed_marks).
    for row in rows:
        row["reversal"] = row["id"] in reversals
    return [row for row in rows if row["id"] not in used and row["id"] not in paired]


def _unnamed_partners(case_id, source, params, beside):
    """(IDs, partner IDs, partner ledgers, own ledgers), side by side: each record that names no other account, and
    each opposite record it may be (``_pending_candidates``). Read apart from the other candidates and narrow: most records of a
    large case name somebody without a ledger, and few that name nobody have an opposite record. ``beside``: the
    accounts on whose own rows a card is written; a record that names the card may be of any of them."""
    from . import evidence_resolution
    ledgers = [row["account"] for row in db.q_raw(
        f"select distinct self_account account from {source} where case_id=? and self_account<>''", [*params, case_id])]
    # A card kept apart from the account the register gives it to (disputed_cards) may still be that account.
    disputed = [(row["card"], row["account"]) for row in db.q_raw("""select entity_id account,
            unnest(json_extract_string(details_json,'$.disputed_cards[*]')) card
        from resolution_entities where case_id=? and contains(details_json,'"disputed_cards"')""", [case_id])]
    met = db.q_raw(f"""with near as materialized (
            select id,self_account own,self_account=payer_account paying,amount,currency,trade_time_utc is not null utc,
                epoch_us(coalesce(trade_time_utc,trade_time)) clock,
                coalesce(case when self_account=payer_account then payee_account else payer_account end,'') other,
                {evidence_resolution.sql_key('case when self_account=payer_account then raw_payee_account else raw_payer_account end') if beside else "''"} card
            from {source} where case_id=? and amount>0 and currency in {_CURRENCIES_SQL} and trade_time is not null
              and self_account<>'' and self_account in (payer_account,payee_account)
              and payer_account is distinct from payee_account
              and (other in (select unnest(?::varchar[])) or card in (select unnest(?::varchar[])))
        ), kept_apart as (
            select unnest(?::varchar[]) card,unnest(?::varchar[]) account
        ), beside as (
            select unnest(?::varchar[]) card,unnest(?::varchar[]) account
        ), met as (
            from near union select n.* replace(d.account as other) from near n join kept_apart d on d.card=n.other
            union select n.* replace(s.account as other) from near n join beside s on s.card=n.card where n.other<>''
        ) select b.id,o.id partner,o.own account,b.own from near b
            join met o on o.other=b.own and o.paying<>b.paying and o.amount=b.amount and o.currency=b.currency and o.utc=b.utc
        where b.other='' and o.own<>b.own and abs(o.clock-b.clock)<=?""", [*params, case_id, ["", *ledgers, *(card for card, _ in disputed)],
                            [row["card"] for row in beside], [card for card, _ in disputed], [account for _, account in disputed],
                            [row["card"] for row in beside], [row["account"] for row in beside], TOLERANCE // timedelta(microseconds=1)])
    if not met:
        return [], [], [], []
    rows = {row["id"]: row for row in db.q_raw(f"""select id,trim(coalesce(trade_no,'')) number,
            trim(coalesce(case when self_account=payer_account then payee_name else payer_name end,'')) peer
        from {source} f where case_id=? and id in (select unnest(?::bigint[])) and not exists (
            select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                and (m.status='confirmed' or m.status='conflict' and m.reason<>'conflicting_event_facts'))""",
        [*params, case_id, sorted({pair[end] for pair in met for end in ("id", "partner")})])}
    names = {(row["account"], counterparty.unmarked(row["own_name"])) for row in db.q_raw(
        f"""select distinct self_account account,trim(self_name) own_name from {source}
            where case_id=? and self_account in (select unnest(?::varchar[]))""",
        [*params, case_id, sorted({pair["account"] for pair in met})])}
    kept = sorted((pair["id"], pair["partner"], pair["account"], pair["own"]) for pair in met
                  if pair["id"] in rows and pair["partner"] in rows and (
                      not (peer := rows[pair["id"]]["peer"]) or (pair["account"], counterparty.unmarked(peer)) in names
                      or not _numberless(number := rows[pair["id"]]["number"]) and number == rows[pair["partner"]]["number"]))
    return tuple(map(list, zip(*kept))) if kept else ([], [], [], [])


class _Union:
    def __init__(self, keys):
        self.parent = {key: key for key in keys}

    def find(self, key):
        root = key
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[key] != root:
            self.parent[key], key = root, self.parent[key]
        return root

    def union(self, left, right):
        a, b = self.find(left), self.find(right)
        if a != b:
            self.parent[a] = b


class _Run:
    """A sorted run of payees with a skip-pointer chain.

    Components link consecutive members at most once; matching removes members
    as they are reached. Both walk the chain to the next unmarked index. Equal
    values keep the order of the records' original rows (``_order``, set by
    _group, _pending and _GroupPairs), else of their IDs."""

    def __init__(self, items, value):
        self.items = sorted(items, key=lambda node: (value(node), node.get("_order", ()), node["id"]))
        self.values = [value(node) for node in self.items]
        self.position = {node["id"]: index for index, node in enumerate(self.items)}
        self.skip = list(range(len(self.items) + 1))

    def _next(self, index):
        root = index
        while self.skip[root] != root:
            root = self.skip[root]
        while self.skip[index] != root:
            self.skip[index], index = root, self.skip[index]
        return root

    def range(self, low, high):
        return bisect_left(self.values, low), bisect_right(self.values, high)

    def link(self, union, low, high):
        """Union all members in [low, high) (they share one neighbour)."""
        index = self._next(low) if low < high else high
        while index < high - 1:
            union.union(self.items[index]["id"], self.items[index + 1]["id"])
            self.skip[index] = index + 1
            index = self._next(index + 1)

    def first(self, low, high):
        """The first member of [low, high) not yet removed, or None."""
        index = self._next(low)
        return index if index < high else None

    def walk(self, low, high):
        """Each member of [low, high) not yet removed, in order."""
        index = self._next(low)
        while index < high:
            yield index
            index = self._next(index + 1)

    def remove(self, key):
        index = self.position.get(key)
        if index is not None:
            self.skip[index] = index + 1


def _day(node):
    return node["trade_time"].date()


def _index(payees, dated):
    """Payee runs, and each payer's adjacent payees as (run, low, high) ranges.

    Records are adjacent within PENDING_DAYS natural days of their source
    dates, whatever their time basis or precision (F35, ruling P2)."""
    every_day = _Run(payees, _day)

    def ranges(payer):
        day = _day(payer)
        yield (every_day, *every_day.range(_shift(day, -PENDING_DAYS), _shift(day, PENDING_DAYS)))

    return ranges, [every_day]


def _components(payers, payees, dated):
    """Connected components of the pending relation, as ([payers], [payees])."""
    union = _Union([node["id"] for node in (*payers, *payees)])
    ranges, _ = _index(payees, dated)
    touched = set()
    for payer in payers:
        for run, low, high in ranges(payer):
            if low < high:
                union.union(payer["id"], run.items[low]["id"])
                run.link(union, low, high)
                touched.add(payer["id"])
    payer_roots = {union.find(node["id"]) for node in payers if node["id"] in touched}
    groups = defaultdict(lambda: ([], []))
    for node in payers:
        if node["id"] in touched:
            groups[union.find(node["id"])][0].append(node)
    for node in payees:
        root = union.find(node["id"])
        # A payee shares a payer's root only through that payer's ranges.
        if root in payer_roots:
            groups[root][1].append(node)
    return [value for value in groups.values() if value[0] and value[1]]


def _adjacent(payer, payee, dated):
    """The pending relation of _index for one pair."""
    return abs(_day(payer) - _day(payee)) <= PENDING_DAYS


def _three_day(buckets, rules, boundary, spans=None):
    """The pairs the three-day rule folds: ``[(payer row, payee row)]``.

    ``buckets`` are each key's ``(payers, payees)`` records. A payment folds
    with a record of the other ledger when each is the other's only
    candidate within RULE_DAYS natural days (F35, ruling P2), read through
    every relation a payment's records stand on (a same-side payment judged
    one meets the other ledger on each, so a counterpart on two of them is
    two candidates). A pair ``rules`` forbids (told apart, or naming
    different numbers of one scope or shape) is no candidate, so such a pair
    never folds here either. The two records share a time basis; a record
    linked to the other ledger by its counterparty's name only
    (_pending_candidates), or one sharing a scoped reference whose facts
    disagree (no rule pairs it), still competes
    but never folds. A date-only
    record on a boundary day of either ledger (``boundary(row)``) waits, as
    under the same-day rule. A record with more than RULE_SCAN records in
    its window is read as contested.

    The rule sees only what the ledgers cover (review of b57bdd9, high 1):
    a pair folds only when each ledger's coverage (``spans``: own account ->
    first and last day of its records) holds every day from one record to
    the other, and neither record lies on either ledger's first or last day;
    otherwise it waits. A candidate the user told apart (``rules.apart``)
    still competes (medium 3): a pair left unique only because the user
    said "two payments" about another one waits with a dot."""
    order = lambda node: (_day(node), node.get("_order", ()), node["id"])
    near, meets = defaultdict(set), {}
    for payers, payees in buckets:
        for own, others, paying in ((payers, payees, True), (payees, payers, False)):
            others = sorted(others, key=order)
            days = [_day(node) for node in others]
            for node in foreground.steps(own):
                low = bisect_left(days, _shift(_day(node), -RULE_DAYS))
                high = bisect_right(days, _shift(_day(node), RULE_DAYS))
                if high - low > RULE_SCAN:
                    near[node["cls"]].add(None)
                    continue
                for other in others[low:high]:
                    payer, payee = (node, other) if paying else (other, node)
                    if rules.allows(payer["id"], payee["id"]):
                        near[node["cls"]].add(other["cls"])
                        meets[node["cls"], other["cls"]] = (payer, payee)
                    elif frozenset((payer["id"], payee["id"])) in rules.apart:
                        near[node["cls"]].add(other["cls"])
    pairs = []
    for (first, second), (payer, payee) in foreground.steps(sorted(meets.items(), key=lambda item: item[0])):
        if (first == payer["cls"] and near[first] == {second} and near[second] == {first}
                and payer["basis"] == payee["basis"] and not boundary(payer) and not boundary(payee)
                and _covered(payer, payee, spans or {})
                and not any(node["link_payer"] or node["link_payee"] or node["event_conflict"]
                            for node in (payer, payee))):
            pairs.append((payer, payee))
    return pairs


def _unresolved_movements(case_id):
    """Index active, unposted rows which the effective ledger cannot show (``_unposted_rows``)."""
    spans = defaultdict(list)
    for _, scope, period, _ in _unposted_rows(case_id):
        spans[scope].append(period)
    return _movement_counts(spans)


def _unposted_rows(case_id, unnamed=False):
    """[(amount, (own account, currency, whether in UTC), (first, last) instant, whether it names the account)] of the
    active, unposted rows of the ledgers. ``amount``: None where the row has none that can be read.

    A direction or amount still under review can break a balance proof
    just as a missing clock can. Use the raw account, currency and time
    interval, including the stored account digest when no row was posted.
    ``unnamed``: a row whose own account is blank, or is none the case has a
    ledger of, may be of any ledger of its source member.
    A row counted in a currency nobody knows is among them too ("posted" its last
    field): it is in no ledger that could show it, and may be of any currency's.
    """
    from . import account_keys, balance_chain
    found, strangers = [], []
    known = {balance_chain.account_key(row["raw"]): row["raw"] for row in db.q_raw(
        f"select distinct raw_self_account raw from {db.case_flows(case_id)} where case_id=? and coalesce(raw_self_account,'')<>''",
        [case_id])}
    spelled = defaultdict(set)
    for own, raw in known.items():
        spelled[account_keys.spelling_key(raw)].add(own)
    spelled.pop(None, None)
    with db.raw_rows("""select r.source_id,r.member_path,
            json_extract_string(r.details_json,'$.source_ledger_evidence') evidence,
            json_extract_string(r.details_json,'$.balance_chain_row') facts,
            json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
            json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited
        from import_records r left join import_source_operations o
          on o.case_id=r.case_id and o.source_id=r.source_id
        where r.case_id=? and r.disposition in ('unresolved','review') and o.active is distinct from false""",
            [case_id]) as records:
        for record in records:
            data = json.loads(record["evidence"] or "{}")
            raw = data.get("row") or {}
            own, unit = balance_chain.account_key(raw.get("self_account")), raw.get("currency") or ""
            key, entry = balance_chain.pending_entry(record["facts"])
            if not own:
                own, unit = key or (None, "")
            # An own account no ledger bears by this spelling is the ledger another spelling of it names; one that
            # names none, or is blank, may be any ledger of the same source member.
            owners = {own} if own in known else spelled.get(account_keys.spelling_key(raw.get("self_account")))
            issues = data.get("issues", ())
            try:
                amount = Decimal(raw["amount"]) if raw.get("amount") else max(entry.movements, default=None)
            except (TypeError, ArithmeticError):
                amount = None
            if amount is not None and any("amount" in issue for issue in issues):
                amount = None
            if "invalid_currency" in issues:
                unit = ""
            utc = raw.get("trade_time_utc")
            clock = utc or raw.get("trade_time")
            if not raw and not record["time_evidence_limited"]:
                # Invalid direction can withhold the posting entirely while
                # leaving its original, already interpreted clock intact.
                clocks = {(item.get("wall_clock"), item.get("utc"))
                          for item in json.loads(record["time_evidence"] or "{}").get("values", ())
                          if item["role"] in {"transaction", "unspecified"}}
                if len(clocks) == 1:
                    wall, utc = clocks.pop()
                    # A source wall clock is verbatim, including YYYYMMDDHHMMSS.
                    # An unreadable clock cannot bound a competing movement.
                    from .table_import import _time
                    parsed = _time(wall) if wall else None
                    clock = utc or (parsed.isoformat() if parsed else None)
            if not clock or "conflicting_time" in issues:
                low, high = datetime.min, datetime.max
            else:
                low = datetime.fromisoformat(clock).replace(tzinfo=None)
                if not utc and low.time() == time.min:
                    high = datetime.combine(low.date(), time.max)
                elif not low.second and not low.microsecond and not time_precision.writes_seconds(record, stamp=low):
                    high = _clamped(low, _MINUTE)
                else:
                    high = low if low.microsecond else _clamped(low, _SECOND)
            for owner in owners or filter(None, [own]):
                found.append((amount, (owner, unit, bool(utc)), (low, high), True))
            if not owners and unnamed:
                strangers.append(((record["source_id"], record["member_path"]), amount, (unit, bool(utc)), (low, high)))
    if strangers:
        members = defaultdict(set)
        for row in db.q_raw(f"""select distinct r.source_id,r.member_path,f.raw_self_account raw
                from {db.case_flows(case_id)} f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
                join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
                where f.case_id=? and r.source_id in (select unnest(?::varchar[])) and coalesce(f.raw_self_account,'')<>''""",
                            [case_id, sorted({source for (source, _), *_ in strangers})]):
            members[row["source_id"], row["member_path"]].add(balance_chain.account_key(row["raw"]))
        found += [(amount, (owner, *scope), period, False) for member, amount, scope, period in strangers
                  for owner in members[member]]
    for row in db.q_raw(f"""select coalesce(nullif(raw_self_account,''),self_account) own,amount,trade_time,trade_time_utc
            from {db.case_flows(case_id)} where case_id=? and coalesce(currency,'') not in {_CURRENCIES_SQL}""", [case_id]):
        clock, period = row["trade_time_utc"] or row["trade_time"], (datetime.min, datetime.max)
        if clock is not None:
            whole_day = row["trade_time_utc"] is None and clock.time() == time.min
            period = clock, (datetime.combine(clock.date(), time.max) if whole_day
                             else _clamped(clock, _SECOND if clock.second or clock.microsecond else _MINUTE))
        # Its own account, however another ledger of it is spelled.
        owners = {balance_chain.account_key(row["own"])} | spelled.get(account_keys.spelling_key(row["own"]), set())
        found += [(row["amount"], (own, "", row["trade_time_utc"] is not None), period, "posted") for own in owners if own]
    return found


def _movement_counts(spans):
    """Count intervals meeting a window without assigning a zone to a bare clock."""
    from . import balance_chain
    index = {key: (sorted(a for a, _ in periods), sorted(b for _, b in periods))
             for key, periods in spans.items()}

    def count(account, currency, zoned, low, high):
        if not index:
            return 0
        own, hits = balance_chain.account_key(account), 0
        for unit in (currency, ""):
            for basis in (zoned, not zoned):
                if (period := index.get((own, unit, basis))) is None:
                    continue
                start, end = low, high
                if basis != zoned:
                    ahead, behind = (_BARE_BEHIND, _BARE_AHEAD) if zoned else (_BARE_AHEAD, _BARE_BEHIND)
                    start, end = _clamped(low, -ahead), _clamped(high, behind)
                hits += bisect_right(period[0], end) - bisect_left(period[1], start)
        return hits
    return count


def _closed_between(case_id, pairs, dated, *, classes, account_claims=None, named=False):
    """The pairs whose two ledgers are both closed and gapless from the earlier record less TOLERANCE to
    the later one plus it (a date-only record: its whole day): each chains by its balances in the order of
    its records' own times, by balance_chain.closed_by_time in one read (P0-M; v21, ruling of 2026-12-11:
    W5, closed in time order), a ledger proved to state its debt by the debt (v40). A ledger with no balance chain there is not closed: the pair then waits."""
    from . import balance_chain
    windows = list(_ledger_spans(pairs, dated))
    spans = [(row["self_account"], row["currency"], low, high) for row, (low, high) in windows]
    identified = [{one for row in pair for one in (row["id"], classes.rep(row["id"]))} for pair in pairs] if named else None
    same_side = same_side_representatives(case_id)
    index = balance_chain._movement_index(case_id, {span[:2] for span in spans}, account_claims=account_claims, same_side=same_side,
                                          numbers=classes.one_book) if spans else None
    closed = balance_chain.closed_by_time(case_id, spans, account_claims=account_claims, named_pairs=identified, index=index,
                                          same_side=same_side, owed=classes.owed) if spans else []
    closed = _all_read(case_id, windows, closed)
    return [pair for index, pair in enumerate(pairs) if closed[2 * index] and closed[2 * index + 1]]


def _closed_at_edges(case_id, pairs, dated, classes):
    """(The pairs, the payer records of those proved by _given_once) under one bank number of which a row is the first or the
    last of its book (v74): the neighbour it has not is no objection. A gap, a missing balance or another row of that very time stays one.

    Of two transfers under one reused number each book may hold one half, where one begins after the first and the other ends before
    the second. So no other row of the case bears the number, but a fee booked with the transfer; and one book closes around the pair as ever, where the
    second half would stand in it. Where both are at an edge, or a book holds that row alone, both rows must write the same accounts
    and names; and where one book ends with the payment and the other begins with the receipt, or the reverse, the number itself must
    be one that is given once (_given_once): two halves would look the same (docs/money-contract.md names what is left)."""
    from . import balance_chain, mirror_cards, mirror_same_number
    book, asked = lambda account: classes.one_book.get(account, account), []
    for pair in pairs:
        # A number its book writes on another amount as well, as on the fee, still names the transfer.
        rows = [{**row, "number_reused": False} for row in pair]
        number = mirror_same_number._number(rows[0], dated)
        if (number is not None and number == mirror_same_number._number(rows[1], dated) and not any(row["id"] in dated.minute for row in pair)
                and not any(mirror_same_number._only_time(row, dated) for row in rows)):
            asked.append((pair, number))
    # The number of a voucher or an order proves no transfer.
    named = mirror_same_number.bank_given(case_id, {row["id"]: row["trade_no"] for pair, _ in asked for row in pair})
    asked = [(pair, number) for pair, number in asked if all(row["id"] in named for row in pair)]
    if not asked:
        return [], frozenset()
    # Nor does one that any other movement of the case bears: a filler, a batch's. Only a fee, less and booked with it, may.
    bearing = defaultdict(list)
    for row in db.q_raw("""select trim(f.trade_no) number,f.id,coalesce(i.ledger,f.self_account) book,f.amount,coalesce(f.trade_time_utc,f.trade_time) clock
            from ledger_key_flows f left join standing_ledger_identities i on i.case_id=f.case_id and i.member=f.self_account
            where f.case_id=? and trim(f.trade_no) in (select unnest(?::varchar[]))
                and f.id not in (select flow_id from same_side_folds where case_id=? and flow_id<>kept_id)""",
                        [case_id, sorted({row["trade_no"].strip() for pair, _ in asked for row in pair}), case_id]):
        bearing[row["number"]].append(row)

    def another(pair):
        ids, books = {one for row in pair for one in (row["id"], classes.rep(row["id"]), *classes.of(row["id"]))}, {book(row["self_account"]) for row in pair}
        return any(other["id"] not in ids and not (other["book"] in books and other["amount"] < row["amount"] and other["clock"] is not None
                                                   and abs(other["clock"] - _clock(row)) <= TOLERANCE)
                   for row in pair for other in bearing[row["trade_no"].strip()])
    counting = mirror_same_number._own_counts(case_id, [pair for pair, _ in asked], classes)
    pairs = [pair for pair, _ in asked if not another(pair) and (pair[0]["self_account"], pair[1]["self_account"]) not in counting]
    if not pairs:
        return [], frozenset()
    written = {row["id"]: row for row in db.q_raw(f"""select id,payer_name,payee_name,if(self_account=payer_account,payer_name,payee_name) self_name
            from {db.case_flows(case_id)} where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, [row["id"] for pair in pairs for row in pair]])}
    windows = list(_ledger_spans(pairs, dated))
    # Each book closed as ever; where it may begin with the row, or end with it; and where it may hold that row alone.
    forms = [(own if first else (), own if last else ()) for first, last in ((False, False), (True, False), (False, True), (True, True))
             for row, _ in windows for own in [{row["id"], row["cls"], classes.rep(row["id"])}]]
    spans = [(row["self_account"], row["currency"], *span) for row, span in windows] * 4
    same_side = same_side_representatives(case_id)
    index = balance_chain._movement_index(case_id, {span[:2] for span in spans}, account_claims=classes.ledger_claims[1], same_side=same_side,
                                          numbers=classes.one_book)
    closed = _all_read(case_id, windows * 4, balance_chain.closed_by_time(
        case_id, spans, account_claims=classes.ledger_claims[1], index=index, same_side=same_side, owed=classes.owed, edges=dict(enumerate(forms))))
    whole, begins, ends, alone = (closed[at:at + len(windows)] for at in range(0, len(closed), len(windows)))

    def agree(payer, payee):
        if book(payer["payee_account"]) != book(payee["self_account"]) or book(payee["payer_account"]) != book(payer["self_account"]):
            return False
        for role, own in (("payer_name", payer), ("payee_name", payee)):
            names = [written[row["id"]][role] or (written[row["id"]]["self_name"] if row is own else "") for row in (payer, payee)]
            if not all(counterparty.given(name, name=True) and mirror_cards._holders({name}) for name in names) or not mirror_cards._agrees(names[0], {names[1]}):
                return False
        return True

    def differ(payer, payee):
        one, other = written[payer["id"]], written[payee["id"]]
        return any(mirror_cards._apart(name, mirror_cards._holders({other[role]})) for role in ("payer_name", "payee_name")
                   for name in mirror_cards._holders({one[role]}))
    found, crossed, numbers = [], [], {payer["id"]: number for (payer, _), number in asked}
    for at, pair in enumerate(pairs):
        one, two = 2 * at, 2 * at + 1
        near = any(whole[a] and (begins[b] or ends[b]) for a, b in ((one, two), (two, one)))
        far = any(whole[a] and alone[b] for a, b in ((one, two), (two, one))) or begins[one] and begins[two] or ends[one] and ends[two]
        if near and not differ(*pair) or far and agree(*pair):
            found.append(pair)
        elif alone[one] and alone[two] and agree(*pair) and abs(_clock(pair[0]) - _clock(pair[1])) <= AHEAD:
            crossed.append(pair)
    once = _given_once(case_id, crossed, numbers, book)
    return found + [pair for pair in crossed if pair[0]["id"] in once], frozenset(once)


def _given_once(case_id, pairs, numbers, book):
    """The payer record IDs of the pairs whose number a bank gave this one transfer, as far as the case can show: it has 12 characters or
    more, and six beside a day it begins with; no third row of the case bears it; neither book writes any number on two rows; and it is
    no counter: no other number of the two books differs from it by no more than the book has rows."""
    if not pairs:
        return set()
    rows = defaultdict(list)
    for row in db.q_raw("""select coalesce(i.ledger,f.self_account) book,trim(f.trade_no) trade_no from ledger_key_flows f
                left join standing_ledger_identities i on i.case_id=f.case_id and i.member=f.self_account
            where f.case_id=? and coalesce(i.ledger,f.self_account) in (select unnest(?::varchar[]))
                and f.id not in (select flow_id from same_side_folds where case_id=? and flow_id<>kept_id)""",
                        [case_id, sorted({book(row["self_account"]) for pair in pairs for row in pair}), case_id]):
        rows[row["book"]].append(_plain_serial(row))
    asked = sorted({numbers[payer["id"]] for payer, _ in pairs})
    borne = Counter(row["number"] for row in db.q_raw("""select trim(trade_no) number from ledger_key_flows where case_id=?
            and trim(trade_no) in (select unnest(?::varchar[])) and id not in (select flow_id from same_side_folds where case_id=? and flow_id<>kept_id)""",
                                                      [case_id, asked, case_id]))
    reused = {one for one, written in rows.items() if any(count > 1 for number, count in Counter(written).items() if number is not None)}

    def counts(number, written):
        head, tail = re.fullmatch(r"(.*?)([0-9]*)", number, re.S).groups()
        near = (re.fullmatch(r"(.*?)([0-9]*)", other, re.S).groups() for other in written if other not in (None, number) and len(other) == len(number))
        return bool(tail) and any(start == head and end and abs(int(end) - int(tail)) <= len(written) for start, end in near)

    def once(payer, payee):
        number, books = numbers[payer["id"]], {book(row["self_account"]) for row in (payer, payee)}
        left = min((len(number) - len(day) for row in (payer, payee) for day in (f"{_clock(row):%Y%m%d}", f"{_clock(row):%y%m%d}") if number.startswith(day)),
                   default=len(number))
        return len(number) >= 12 and left >= 6 and borne[number] == 2 and not books & reused and not any(counts(number, rows[one]) for one in books)
    return {pair[0]["id"] for pair in pairs if once(*pair)}


def _all_read(case_id, windows, closed, overlaps=None):
    """``closed`` of these (row, span), but False where the case holds a row of the ledger it could not enter there."""
    if not any(closed):
        return closed
    overlaps = overlaps or _unresolved_movements(case_id)
    result = []
    for (row, (low, high)), whole in zip(windows, closed):
        offset = row["trade_time"] - _clock(row)
        result.append(whole and not overlaps(row["raw_self_account"], row["currency"], row["trade_time_utc"] is not None,
                                             _clamped(low, -offset), _clamped(high, -offset)))
    return result


def _swap_windows(case_id, pairs, dated, account_claims, numbers=None):
    """(windows, index): where a row must be missing from each pair's payer ledger and from its payee ledger for the
    two records to be of two different transfers (v39).

    The payer's ledger would lack this receipt's own payment, booked no later than the receipt; the payee's this
    payment's own receipt, booked no earlier than the payment. One transfer is booked at most WHOLE_REACH apart,
    or TOLERANCE more by the clocks."""
    from . import balance_chain
    windows = []
    for number, (row, (low, high)) in enumerate(_ledger_spans(pairs, dated)):
        # The span already reaches TOLERANCE past the two, as far as the clocks may be off (_stretches).
        windows.append((row, (low, _clamped(high, WHOLE_REACH)) if number % 2 else (_clamped(low, -WHOLE_REACH), high)))
    return windows, balance_chain._movement_index(
        case_id, {(row["self_account"], row["currency"]) for row, _ in windows},
        account_claims=account_claims, same_side=same_side_representatives(case_id), numbers=numbers)


def _stretches(pairs, dated):
    """For each pair, the number of the stretch it stands in: the pairs of one relation and amount any payment of
    which could be the one another's receipt was booked for, one transfer being booked at most WHOLE_REACH apart, or a
    little more by the clocks (paid on a Friday, booked on the Monday at the same hour)."""
    root, relations = list(range(len(pairs))), defaultdict(list)

    def find(number):
        while root[number] != number:
            root[number] = number = root[root[number]]
        return number

    for number, (payer, _) in enumerate(pairs):
        relations[payer["payer_account"], payer["payee_account"], payer["amount"], payer["currency"]].append(number)
    for numbers in relations.values():
        receipts = sorted((*_reach(pairs[number][1], dated), number) for number in numbers)
        starts = [low for low, _, _ in receipts]
        for number in foreground.steps(numbers):
            low, high = _reach(pairs[number][0], dated)
            for _, latest, other in receipts[bisect_left(starts, _clamped(low, -TOLERANCE - DAY)):
                                             bisect_right(starts, _clamped(high, WHOLE_REACH + TOLERANCE))]:
                if latest >= _clamped(low, -TOLERANCE):
                    root[find(number)] = find(other)
    return [find(number) for number in range(len(pairs))]


def _shifted(case_id, pairs, by_key, key, folded, dated, classes):
    """The payer record IDs of the 120-second and same-day pairs that may each hold the receipt of the transfer before
    (v42, v43): those of a stretch (``_stretches``) that may stand one off throughout, unless one ledger is whole around all of it.

    Where the payer's book starts after the first of several transfers and the payee's ends before the last, and each
    is booked about as long after it was paid as the next one is paid after it, every payment stands beside the
    receipt of another. The two books show one transfer fewer than were made."""
    beside = []
    for name in {key(payer) for payer, _ in pairs}:
        rows = [row for row in by_key[name] if row["id"] not in folded]
        receipts = sorted(((*_reach(row, dated), row) for row in rows if row["self_account"] != row["payer_account"]),
                          key=lambda item: item[:2])
        starts = [low for low, _, _ in receipts]
        for payer in rows:
            if payer["self_account"] == payer["payer_account"]:
                low, high = _reach(payer, dated)
                beside += [(payer, payee) for _, latest, payee in receipts[bisect_left(starts, _clamped(low, -TOLERANCE - DAY)):
                                                                           bisect_right(starts, _clamped(high, TOLERANCE))]
                           if latest >= _clamped(low, -TOLERANCE)]
    members = defaultdict(list)
    for number, stretch in enumerate(_stretches([*pairs, *beside], dated)):
        members[stretch].append(number)
    asked = [[pairs[number]] for numbers in members.values()
             if len(numbers) > 1 and (numbers[-1] >= len(pairs) or _regular([pairs[number] for number in numbers], dated))
             for number in numbers if number < len(pairs)]
    whole = {payer["id"] for ((payer, _),) in _one_whole(
        case_id, [classes.listed(group) for group in asked], dated, classes.unposted, owed=classes.owed, beside=classes.listed(beside),
        account_claims=classes.ledger_claims[1], numbers=classes.one_book)}
    return {payer["id"] for ((payer, _),) in asked} - whole


def _regular(pairs, dated):
    """Whether every receipt of these may be the one of the payment before: the payments then stand as far apart as
    transfers take. Those paid ahead of a daily or hourly booking stand whole hours apart, others at one interval or at
    multiples of the shortest (a weekend left out); two, within an hour as well. An interval may be off by TOLERANCE, or
    a minute more where a record writes no seconds, and so may the shortest each time it is counted. A receipt certainly
    before its own payment is likelier the one of the payment before. Where the payment or the next one's receipt states
    only its day, any interval may be what the transfer took; and one interval left of several tells nothing alone."""
    if any(_reach(payee, dated)[1] < _reach(payer, dated)[0] for payer, payee in pairs):
        return True
    pairs = sorted(pairs, key=lambda pair: _clock(pair[0]))
    gaps = [_clock(receipt if after["id"] in dated else after) - _clock(before)
            for (before, _), (after, receipt) in zip(pairs, pairs[1:])
            if before["id"] not in dated and receipt["id"] not in dated]
    if len(gaps) < min(2, len(pairs) - 1):
        return True
    least, hour = min(gaps), timedelta(hours=1)
    off = TOLERANCE + timedelta(minutes=any(row["id"] in dated.minute for pair in pairs for row in pair))
    if least <= off or len(gaps) == 1 and least <= hour or all(
            abs(gap - round(gap / hour) * hour) <= off for gap in gaps):
        return True
    return len(gaps) > 1 and all(abs(gap - (times := round(gap / least)) * least) <= (times + 1) * off for gap in gaps)


def _one_whole(case_id, groups, dated, unposted, *, owed, beside=(), account_claims=None, both=False, numbers=None, excused=frozenset()):
    """The groups of pairs one of whose ledgers (``both``: each of them) is proved by its balances to lack no row that would make any
    of them other transfers. What a third ledger shows it lacks counts as far as the records its balances were carried from.
    A record the balances themselves gave its direction proves nothing (balance_chain.read_from_balances).
    ``owed``: the ledgers whose balances are a debt (balance_chain.owed_ledgers), here and in ``_broken``; ``numbers``:
    those read as one book (mirror_relations.one_book); ``excused``: as balance_chain.closed_by_time takes it.

    The one ledger is whole around every pair of a stretch, those not to be folded here (``beside``) among them: where the
    payer's book starts after the first of several transfers and the payee's ends before the last, each payment
    stands beside the receipt of another, the one book is whole around the first pairs and the other around the last."""
    from . import balance_chain
    if not groups:
        return []
    # The pairs of one group stand in one stretch: each could have another's receipt.
    pairs = [*(pair for group in groups for pair in group), *beside]
    stretches = _stretches(pairs, dated)
    firsts = [stretches[at] for at in accumulate(map(len, groups[:-1]), initial=0)]
    held = set(firsts)
    pairs, stretches = zip(*((pair, stretch) for pair, stretch in zip(pairs, stretches) if stretch in held))
    windows, (*index, withheld, reach) = _swap_windows(case_id, pairs, dated, account_claims, numbers)
    index = *index, withheld | balance_chain.read_from_balances(case_id), reach
    spans, whole, first = defaultdict(list), set(), set()
    for _, scope, period, _ in unposted:
        spans[scope].append(period)
    overlaps = _movement_counts(spans)
    for side in (0, 1):
        asked = [(stretch, windows[2 * number + side]) for number, stretch in enumerate(stretches) if stretch not in whole]
        closed = balance_chain.closed_by_time(case_id, [(row["self_account"], row["currency"], *span) for _, (row, span) in asked],
                                              index=index, wide=True, owed=owed, excused=excused)
        closed = _all_read(case_id, [window for _, window in asked], closed, overlaps)
        proved = {stretch for stretch, _ in asked} - {stretch for (stretch, _), held in zip(asked, closed) if not held}
        if both:
            whole, first = (proved & first if side else set()), proved
        else:
            whole |= proved
    return [group for group, stretch in zip(groups, firsts) if stretch in whole]


def _broken(case_id, pairs, dated, unposted, *, owed, account_claims=None, strict=False, numbers=None):
    """For each pair, whether each of its two ledgers lacks a row that could make the two records two transfers:
    [(payer's, payee's)]. Its balances prove it, or a row that was not entered there bears the amount, or none that
    can be read. One of another amount may be what its balances miss, and then they prove nothing; but ``strict`` takes
    the ledger as lacking a row all the same, and a row posted in a currency nobody knows takes no proof away. A row
    that writes neither whose it is nor how much says nothing of any one ledger."""
    from . import balance_chain
    if not pairs:
        return []
    windows, index = _swap_windows(case_id, pairs, dated, account_claims, numbers)
    spans = defaultdict(lambda: defaultdict(list))
    for amount, scope, period, named in unposted:
        if amount is None and not named:
            continue
        for key in {amount, None if amount is None else "read"} - ({"read"} if named == "posted" else set()):
            spans[key][scope].append(period)
    counts = {key: _movement_counts(periods) for key, periods in spans.items()}

    def entered(key, number, low, high):
        if key not in counts:
            return 0
        row = windows[number][0]
        offset = row["trade_time"] - _clock(row)
        return counts[key](row["raw_self_account"], row["currency"], row["trade_time_utc"] is not None,
                           _clamped(low, -offset), _clamped(high, -offset))

    def unread(number, low, high):
        return not strict and entered("read", number, low, high) > entered(windows[number][0]["amount"], number, low, high)
    found = balance_chain.broken_by_time([(row["self_account"], row["currency"], *span) for row, span in windows],
                                         index, unread, owed=owed)
    found = [lacking or bool(entered(row["amount"], number, *span) or entered(None, number, *span))
             for number, (lacking, (row, span)) in enumerate(zip(found, windows))]
    return list(zip(found[::2], found[1::2]))


def _covered(payer, payee, spans):
    """Both ledgers cover every day between the two records, beyond either record's own day."""
    low, high = sorted((payer["trade_time"].date(), payee["trade_time"].date()))
    for ledger in (payer["self_account"], payee["self_account"]):
        first, last = spans.get(ledger, (None, None))
        if first is None or not first < low or not high < last:
            return False
    return True


class _Rules:
    """Pairs a large matching skips without listing them: pairs the user told
    apart, and pairs whose numbers in ``tables`` (declared references or
    summary order numbers, see _numbers_contradict) contradict."""

    def __init__(self, tables, apart=frozenset()):
        self.tables, self.apart = tuple(table for table in tables if table), frozenset(apart)
        self.members = {flow_id for pair in self.apart for flow_id in pair}

    def __bool__(self):
        return bool(self.tables or self.apart)

    def scopes(self, flow_id):
        return frozenset((place, scope) for place, table in enumerate(self.tables) for scope in (table.get(flow_id) or {}))

    def numbers(self, flow_id):
        return [(place, scope, value) for place, table in enumerate(self.tables)
                for scope, values in (table.get(flow_id) or {}).items() for value in values]

    def allows(self, payer, payee):
        return (frozenset((payer, payee)) not in self.apart
                and not any(_numbers_contradict(table, payer, payee) for table in self.tables))

    def plain(self, flow_id):
        return flow_id not in self.members and not self.scopes(flow_id)


class _Pool:
    """The payees one search phase may still take, over implicit neighbour
    ranges (``index(nodes)`` returns ranges and runs as _index does), skipping
    the pairs ``rules`` forbids without listing every pair.

    Payees are split by the number scopes they carry. A payer takes by range
    from a part sharing none of its scopes. From a part sharing one, it may
    take only a payee naming one of its own numbers, checked pair by pair, as
    are the records of pairs told apart; so a large group whose records name
    different numbers costs work in its records, not in its pairs."""

    def __init__(self, payees, index, adjacent, rules=None):
        self.adjacent, self.rules = adjacent, rules or None
        self.by_id = {node["id"]: node for node in payees}
        self.taken, self.special, self.sharing, parts = set(), [], defaultdict(list), defaultdict(list)
        for node in payees:
            if self.rules is not None and node["id"] in self.rules.members:
                self.special.append(node["id"])
            else:
                parts[self.rules.scopes(node["id"]) if self.rules is not None else frozenset()].append(node)
            if self.rules is not None:
                for number in self.rules.numbers(node["id"]):
                    self.sharing[number].append(node["id"])
        self.parts = {key: index(nodes) for key, nodes in parts.items()}
        self.part_of = {node["id"]: key for key, nodes in parts.items() for node in nodes}

    def _remove(self, key):
        self.taken.add(key)
        part = self.part_of.get(key)
        if part is not None:
            for run in self.parts[part][1]:
                run.remove(key)

    def take(self, payer):
        """Remove and return a payee this payer may still take, or None."""
        rules, own, mine = self.rules, payer["id"], frozenset()
        if rules is not None:
            mine = rules.scopes(own)
            named = [key for number in rules.numbers(own) for key in self.sharing.get(number, ())]
            for key in (*named, *self.special):
                if key not in self.taken and self.adjacent(payer, self.by_id[key]) and rules.allows(own, key):
                    self._remove(key)
                    return key
        for part, (ranges, _) in self.parts.items():
            if part & mine:
                continue  # only payees naming one of the payer's numbers, above
            for run, low, high in ranges(payer):
                if rules is not None and own in rules.members:
                    found = next((index for index in run.walk(low, high) if rules.allows(own, run.items[index]["id"])), None)
                else:
                    found = run.first(low, high)
                if found is not None:
                    key = run.items[found]["id"]
                    self._remove(key)
                    return key
        return None


def _listed(payers, payees, index, adjacent, rules):
    """Every pair one rule allows among these records, as [(payer, payee)],
    or None past LISTED_PAIRS.

    As in _Pool, payees are split by the number scopes they carry: a payer
    takes every payee in its ranges of a part sharing none of its scopes
    (only pairs told apart are checked), and of a part sharing one only the
    payees naming one of its own numbers, checked pair by pair; so pairs
    whose numbers contradict are never compared one by one."""
    parts, sharing = defaultdict(list), defaultdict(list)
    for node in payees:
        parts[rules.scopes(node["id"])].append(node)
        for number in rules.numbers(node["id"]):
            sharing[number].append(node)
    ranges = {part: index(nodes)[0] for part, nodes in parts.items()}
    found = []
    for payer in payers:
        own, mine = payer["id"], rules.scopes(payer["id"])
        named = {node["id"]: node for number in rules.numbers(own) for node in sharing.get(number, ())}
        found.extend((own, key) for key, node in named.items() if adjacent(payer, node) and rules.allows(own, key))
        told = own in rules.members
        for part, reach in ranges.items():
            if not part & mine:
                for run, low, high in reach(payer):
                    found.extend((own, node["id"]) for node in run.items[low:high]
                                 if not told or frozenset((own, node["id"])) not in rules.apart)
        if len(found) > LISTED_PAIRS:
            return None
    return found


def _augment(payers, payees, pool, match=None):
    """Complete ``match`` (payer id -> payee id) to a maximum matching.

    Hopcroft-Karp over the implicit neighbour ranges ``pool(nodes)`` gives (a
    _Pool): payees leave a phase's pool as it reaches them, so each phase is
    near-linear in the group size and at most about 2*sqrt(V) phases run."""
    match_payer = dict(match or {})
    match_payee = {payee: payer for payer, payee in match_payer.items()}
    by_id = {node["id"]: node for node in payers}
    while True:
        free = [node["id"] for node in payers if node["id"] not in match_payer]
        if not free:
            break
        # Breadth-first layers from every free payer; each payee is reached once.
        reached, depth, frontier, level, found = {}, dict.fromkeys(free, 0), free, 0, False
        index = pool(payees)
        while frontier and not found:
            following = []
            for payer in frontier:
                while (payee := index.take(by_id[payer])) is not None:
                    reached[payee] = level
                    partner = match_payee.get(payee)
                    if partner is None:
                        found = True
                    else:
                        depth[partner] = level + 1
                        following.append(partner)
            frontier, level = following, level + 1
        if not found:
            break
        last = level - 1
        # Each layer keeps only payees reached at that layer (free ones at the
        # last), so a payer at layer d sees exactly its layered-graph arcs.
        layers = defaultdict(list)
        for node in payees:
            layer = reached.get(node["id"])
            if layer is not None and (layer < last or node["id"] not in match_payee):
                layers[layer].append(node)
        indexes = {layer: pool(nodes) for layer, nodes in layers.items()}
        augmented = False
        for start in free:
            path, payer = [], start
            while True:
                layer = depth[payer]
                payee = indexes[layer].take(by_id[payer]) if layer in indexes else None
                if payee is None:
                    if not path:
                        break
                    payer = path.pop()[0]  # dead end: its payee is already removed
                    continue
                path.append((payer, payee))
                if layer == last:
                    for left, right in path:
                        match_payer[left], match_payee[right] = right, left
                    augmented = True
                    break
                payer = match_payee[payee]
        if not augmented:
            break
    return match_payer


def _matching(payers, payees, dated, rules=None):
    """Maximum matching (payer id -> payee id) of the pending relation,
    skipping the pairs ``rules`` forbids.

    Glover's greedy seeds the equal day windows with records no rule
    concerns, in time order and, within one time, by their original rows
    (``_order``), never their IDs alone; Hopcroft-Karp then completes it (see
    _augment)."""
    match_payer = {}
    plain = (lambda flow_id: True) if not rules else rules.plain
    order = lambda node: (_day(node), _clock(node), node.get("_order", ()), node["id"])
    left = sorted((node for node in payers if plain(node["id"])), key=order)
    right = sorted((node for node in payees if plain(node["id"])), key=order)
    start, queue = 0, deque()
    for payee in right:
        day = _day(payee)
        while start < len(left) and _day(left[start]) <= _shift(day, PENDING_DAYS):
            queue.append(left[start])
            start += 1
        while queue and _day(queue[0]) < _shift(day, -PENDING_DAYS):
            queue.popleft()
        if queue:
            match_payer[queue.popleft()["id"]] = payee["id"]
    return _augment(payers, payees, lambda nodes: _Pool(nodes, lambda part: _index(part, dated),
                                                        lambda payer, payee: _adjacent(payer, payee, dated), rules),
                    match_payer)


def _sources(case_id, flow_ids):
    found = defaultdict(set)
    if flow_ids:
        for row in db.q_raw("""select fs.flow_id,fs.source_id,fs.source_row,s.sha256,s.parser_version
                from flow_sources fs join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
                where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(flow_ids)]):
            found[row["flow_id"]].add((row["source_id"], int(row["source_row"]), row["sha256"] or "",
                                       row["parser_version"] or ""))
    return found


def group_key(member_ids):
    text = ",".join(str(value) for value in sorted(int(item) for item in member_ids))
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _score(sides, matched, dated):
    """Rule score for "one transfer" (P0 initial values; ticket 6 calibrates)."""
    payers, payees = sides
    timed = [pair for pair in matched if pair[2] is not None]
    single = len(payers) == 1 and len(payees) == 1
    if matched and len(timed) == len(matched):
        widest = max(pair[2] for pair in timed)
        if single:
            return 85 if widest <= 600 else 60
        return 60 if widest <= 600 else 30
    if single and matched and all(pair[3] == 0 for pair in matched):
        return 60
    return 30


def _matching_apart(left_rows, right_rows, dated, apart):
    """Maximum matching that never uses a pair in ``apart``: pairs the user
    told apart, or whose scoped references contradict.

    Augmenting paths over the explicit adjacent pairs, payers and payees in
    time order (records of one time by their original rows, ``_order``), for
    a group of any size (an oversized one too, so its suggested pairs skip
    the same pairs)."""
    ranges, _ = _index(right_rows, dated)
    order = {row["id"]: (row["trade_time"], row.get("_order", ()), row["id"]) for row in right_rows}
    adjacent = {payer["id"]: sorted({run.items[position]["id"] for run, low, high in ranges(payer) for position in range(low, high)
                                     if frozenset((payer["id"], run.items[position]["id"])) not in apart}, key=order.get)
                for payer in left_rows}
    return _kuhn([row["id"] for row in left_rows], adjacent)


def _adjacent_contradiction(left_rows, right_rows, dated, numbers):
    """Whether an adjacent payer/payee pair names contradicting numbers.

    Only scopes both sides name, whose records share no one number, can hold
    a contradiction; the adjacent pairs of their records are read until one
    contradicts."""
    sides = [[row for row in rows if row["id"] in numbers] for rows in (left_rows, right_rows)]
    both = set.intersection(*({scope for row in rows for scope in numbers[row["id"]]} for rows in sides))
    common = {}
    for rows in sides:
        for row in rows:
            for scope, values in numbers[row["id"]].items():
                if scope in both:
                    common[scope] = set(values) if scope not in common else common[scope] & values
    open_scopes = {scope for scope, values in common.items() if not values}
    if not open_scopes:
        return False
    payers, payees = ([row for row in rows if open_scopes & numbers[row["id"]].keys()] for rows in sides)
    ranges, _ = _index(payees, dated)
    return any(_numbers_contradict(numbers, payer["id"], run.items[position]["id"])
               for payer in payers for run, low, high in ranges(payer) for position in range(low, high))


def _unnamed(row):
    return not (row["payer_account"] and row["payee_account"])


def _group(left_rows, right_rows, dated, apart=frozenset(), references=None, orders=None, keys=None, unpaired=False):
    """One judgment group (payer rows, payee rows) with its maximum matching.

    The matching is what a "same" answer states pair by pair, so it skips
    the pairs in ``apart`` (pairs of this group the user judged separate; the
    caller passes only those): only the user may replace such a statement.
    Members it leaves unmatched are stated nothing about. ``keys``
    (``same_side_pairs.stable_keys``) orders records of one time, and so
    which of a pair is shown kept, by their original rows' content rather
    than their IDs (recheck of 99d0198, item 7 follow-up B). An ``unpaired``
    group (a record that may be any of several own accounts', F15/F12) gets
    no matching: only the user pairs its records."""
    keys = keys or {}
    for row in (*left_rows, *right_rows):
        row["_order"] = keys.get(row["id"], row.get("_order", ()))
    order = lambda row: (row["trade_time"], row["_order"], row["id"])
    left_rows, right_rows = sorted(left_rows, key=order), sorted(right_rows, key=order)
    members = [row["id"] for row in (*left_rows, *right_rows)]
    rows_by_id = {row["id"]: row for row in (*left_rows, *right_rows)}
    # Among several members the algorithm chooses the pairs, so it also skips
    # a pair whose two records declare different numbers of one reference
    # scope. It prefers pairs whose free summaries do not name different
    # orders, but only while that costs no pair: a summary is no scoped
    # reference, so it lowers the score and never takes the answer from the
    # user. One payer and one payee leave no choice: that pair is shown (with
    # its low score) and only the user's own "same" can state it.
    # A group over GROUP_LIMIT members is never answered as a whole, but its
    # suggested pairs (shown in its pair list) skip the same pairs. Its pairs
    # are never listed for this: its flags read adjacent pairs only, and its
    # matchings skip contradicting pairs through _Rules (review of 143a228).
    if len(members) > GROUP_LIMIT:
        flags = {flag: True for flag, numbers in (("reference_conflict", references), ("order_conflict", orders))
                 if numbers and _adjacent_contradiction(left_rows, right_rows, dated, numbers)}
        matching = _matching(left_rows, right_rows, dated, _Rules((references or {},), apart))
        if flags.get("order_conflict"):
            preferred = _matching(left_rows, right_rows, dated, _Rules((references or {}, orders), apart))
            if len(preferred) == len(matching):
                matching = preferred
    else:
        found = {}
        for flag, numbers in (("reference_conflict", references), ("order_conflict", orders)):
            if numbers and len(members) > 2 and any(flow_id in numbers for flow_id in members):
                found[flag] = frozenset(frozenset((left["id"], right["id"])) for left in left_rows for right in right_rows
                                        if _numbers_contradict(numbers, left["id"], right["id"]))
        flags = {flag: True for flag, contradicting in found.items() if contradicting}
        apart = frozenset(apart) | found.get("reference_conflict", frozenset())

        def maximum(excluded):
            return _matching_apart(left_rows, right_rows, dated, excluded) if excluded else _matching(left_rows, right_rows, dated)

        matching = maximum(apart)
        if found.get("order_conflict"):
            preferred = maximum(apart | found["order_conflict"])
            if len(preferred) == len(matching):
                matching = preferred
    if unpaired:
        matching = {}
    matched = []
    for left_id, right_id in sorted(matching.items(), key=lambda item: order(rows_by_id[item[0]])):
        left, right = rows_by_id[left_id], rows_by_id[right_id]
        timed = left["id"] not in dated and right["id"] not in dated and left["basis"] == right["basis"]
        gap = int(abs((_clock(left) - _clock(right)).total_seconds())) if timed else None
        days = abs((left["trade_time"].date() - right["trade_time"].date()).days)
        candidates = [row for row in (left, right) if row["id"] not in dated]
        # A record that names no other account draws no line: the one that does keeps the money.
        named = [row for row in (left, right) if not _unnamed(row)]
        kept = (named if len(named) == 1 else candidates if len(candidates) == 1 else [min(left, right, key=order)])[0]
        folded = right if kept is left else left
        matched.append((kept["id"], folded["id"], gap, days))
    oversize = len(members) > GROUP_LIMIT
    score = _score(([row["id"] for row in left_rows], [row["id"] for row in right_rows]), matched, dated)
    facts = {"payer_count": len(left_rows), "payee_count": len(right_rows),
             "amount": format(left_rows[0]["amount"], ".2f"), "currency": left_rows[0]["currency"],
             # Shown pairs stay small; counts cover the whole group.
             "pairs": [{"kept": str(kept), "folded": str(folded), "gap_seconds": gap,
                        "dates": sorted({rows_by_id[kept]["trade_time"].date().isoformat(),
                                         rows_by_id[folded]["trade_time"].date().isoformat()})}
                       for kept, folded, gap, _ in matched[:GROUP_LIMIT]],
             "pair_count": len(matched),
             "least_count": len(members) - len(matched), "separate_count": len(members)}
    facts.update(flags)
    return {"key": group_key(members), "members": members,
            "sides": {row["id"]: "payer" for row in left_rows} | {row["id"]: "payee" for row in right_rows},
            "oversize": oversize, "score": score, "facts": facts,
            "pairs": [(kept, folded) for kept, folded, _, _ in matched]}


def _judged_apart(left_rows, right_rows, dated, apart):
    """Whether every adjacent payer/payee pair of this group was judged separate."""
    ranges, _ = _index(right_rows, dated)
    for payer in left_rows:
        for run, low, high in ranges(payer):
            for position in range(low, high):
                if frozenset((payer["id"], run.items[position]["id"])) not in apart:
                    return False
    return True


def _ambiguous_parts(parts, rows, dated):
    """Join to each group a record whose masked or scientific-notation number fits several own
    accounts (F15/F12) and the opposite records on those accounts within PENDING_DAYS of it:
    ``(parts, ambiguous record ids)``. Such a record waits with all of them, paired with none."""
    by_id = {row["id"]: row for row in rows}
    links = []
    for row in rows:
        for partial in row.get("ambiguous_partners") or ():
            mate = by_id.get(partial)
            if mate is not None:
                payer, payee = (mate, row) if mate["self_account"] == mate["payer_account"] else (row, mate)
                if _adjacent(payer, payee, dated):
                    links.append((mate, row))
    if not links:
        return parts, set()
    parts = [(list(left), list(right)) for left, right in parts]
    part_of = {row["id"]: index for index, (left, right) in enumerate(parts) for row in (*left, *right)}
    for pair in links:
        for row in pair:
            if row["id"] not in part_of:
                part_of[row["id"]] = len(parts)
                parts.append(([row], []) if row["self_account"] == row["payer_account"] else ([], [row]))
    joined = _Union(range(len(parts)))
    for mate, row in links:
        joined.union(part_of[mate["id"]], part_of[row["id"]])
    merged = defaultdict(lambda: ([], []))
    for index, (left, right) in enumerate(parts):
        root = merged[joined.find(index)]
        root[0].extend(left)
        root[1].extend(right)
    return [part for part in merged.values() if part[0] and part[1]], {mate["id"] for mate, _ in links}


def _note_unnamed(case_id, groups, classes):
    """State in a waiting group's facts that records of it write no counterparty account, and, where none does, what
    bank numbers they write: none, one and the same, different ones, or only some of them any."""
    members = sorted({flow_id for group in groups for flow_id in group["members"]})
    if not members:
        return
    # Another print of the same payment may be the one that writes its number.
    prints = {flow_id: classes.of(flow_id) for flow_id in members}
    rows = {row["id"]: row for row in db.q_raw("""select id,trade_no,
            coalesce(case when self_account=payer_account then payee_account else payer_account end,'')='' bare
        from flows where case_id=? and id in (select unnest(?::bigint[]))""",
        [case_id, sorted({other for found in prints.values() for other in found})])}
    blank = {flow_id: {number for other in found if other in rows and (number := _evident_serial(rows[other]["trade_no"]))}
             for flow_id, found in prints.items() if flow_id in rows and rows[flow_id]["bare"]}
    for group in groups:
        found = [blank[flow_id] for flow_id in group["members"] if flow_id in blank]
        if found:
            group["facts"]["unnamed"] = ("some" if len(found) < len(group["members"]) else "no_number" if not any(found) else
                                         "one_number" if not all(found) else
                                         "same_number" if set.intersection(*found) else "different_numbers")


def _note_serials(case_id, groups, serials):
    """Name, in a waiting group's facts, the record time chose and the one the serial names."""
    if not serials.notes:
        return
    rows = _pair_sources(case_id, sorted({row["id"] for note in serials.notes.values() for row in note}))
    # A large case has thousands of notes and of groups: each note is looked up only in the groups of its own rows.
    holding, noted = defaultdict(list), set()
    for index, group in enumerate(groups):
        members = set(group["members"])
        for member in members:
            holding[member].append((index, group, members))
    for pair, (_, chosen, same) in sorted(serials.notes.items(), key=lambda item: sorted(item[0])):
        for index, group, members in holding.get(same["id"], ()):
            if index not in noted and pair <= members:  # A group names the first of its notes alone.
                noted.add(index)
                group["facts"]["serial_conflict"] = {
                    "nearest_row": (rows.get(chosen["id"]) or {}).get("source_row"),
                    "same_serial_row": (rows.get(same["id"]) or {}).get("source_row")}
                group["score"] = min(group["score"], 15)


def named_three_day_pair(case_id, ids):
    """Read the independent three-day witnesses for a closure check, without assuming any fold."""
    classes = _Classes(case_id)
    serials = _Serials(case_id, _mark_reused(_rule_candidates(case_id, classes.books), classes.reused_numbers))
    named = _pending(case_id, set(), set(), classes=classes, serials=serials, names_only=True)
    return frozenset(ids) in named


def _waiting_group(left_rows, right_rows, dated, judged, references, orders, keys, unpaired):
    """The group these records wait in, or stand answered in. ``judged``: the pairs told apart, by member."""
    members = {row["id"] for row in (*left_rows, *right_rows)}
    own = frozenset(pair for flow_id in members if flow_id in judged for pair in judged[flow_id] if pair <= members)
    # Every adjacent payer/payee pair of this connected group already
    # carries a standing "separate" fact (whichever answers gave them):
    # nothing is left to ask, the group shows as answered "separate".
    answered = bool(own) and all(flow_id in judged for flow_id in members) and _judged_apart(left_rows, right_rows, dated, own)
    # Such a group is shown with its full matching: every pair that a
    # "same" answer would then turn over is one the user told apart
    # personally, and only the user's own "same" on this group does it.
    # In any other group the matching skips the pairs told apart.
    group = _group(left_rows, right_rows, dated, frozenset() if answered else own, references, orders, keys, unpaired)
    if unpaired:
        # The record may be any of several own accounts' (F15/F12): a yellow dot, never a pairing.
        group["facts"]["ambiguous_accounts"] = True
        group["score"] = min(group["score"], 15)
    for flag, numbers in (("reference_conflict", references), ("order_conflict", orders)):
        if (group["facts"].get(flag) and not group["pairs"]
                or any(_numbers_contradict(numbers, kept, folded) for kept, folded in group["pairs"])):
            # Two numbers of one numbering scope, or two order numbers
            # of one shape: unlikely one transfer.
            group["score"] = min(group["score"], 15)
            group["facts"][flag] = True
    group["verdict"] = "separate" if answered else None
    return group


def _meetings(case_id, classes, settled, busy=frozenset(), apart=frozenset()):
    """[(payment, receipt, by number)]: opposite records of two ledgers, of one amount and currency within TOLERANCE, that
    no account ties together (v53). They meet by one bank number, whomever they name: a bank also writes its clearing
    account beside it. A record that names somebody needs a number its book writes once on that side: a code comes back.
    Two that write no account meet without a number too, and with two different ones when each writes the name of the
    other's holder: every bank has numbers of its own. All of this says that they may be one transfer, never that they are.

    Thousands of equal rows in one second meet each other, all with all. They make one question, so of the meetings
    without a number only as many pairs are listed as join the same records (_joining). ``busy``: payments that meet
    by a number alone. ``apart``: pairs told apart."""
    source, params = mirror_relations.comparison_source(classes.books, case_id)
    window = TOLERANCE // timedelta(microseconds=1)
    copies = {flow_id: kept for flow_id, kept in classes.kept.items() if flow_id != kept}
    found = db.q_raw(f"""with copies as (
            select unnest(?::bigint[]) copy,unnest(?::bigint[]) kept
        ), books as (
            -- A statement listed under two numbers is one book: its receipt is no other book's, whichever print is read.
            select unnest(?::varchar[]) delivered,unnest(?::varchar[]) book
        ), read as materialized (
            -- Every print of a payment judged one is read (one may write the number, another the balance), and counted once.
            select id,coalesce(copies.kept,id) posting,self_account own,coalesce(books.book,self_account) book,trim(self_name) own_name,self_account=payer_account paying,amount,currency,
                upper(trim(translate(nfc_normalize(coalesce(trade_no,'')),'０１２３４５６７８９','0123456789'),chr(32)||chr(9)||chr(10)||chr(13)||chr(160)||chr(12288))) written,trade_time_utc is not null utc,
                epoch_us(coalesce(trade_time_utc,trade_time)) clock,
                trim(coalesce(case when self_account=payer_account then payee_name else payer_name end,'')) peer,
                coalesce(case when self_account=payer_account then payee_account else payer_account end,'')=''
                    and coalesce(case when self_account=payer_account then raw_payee_account else raw_payer_account end,'')='' bare
            from {source} left join copies on copies.copy=id left join books on books.delivered=self_account where case_id=? and amount>0 and currency in {_CURRENCIES_SQL} and trade_time is not null
              and self_account<>'' and self_account in (payer_account,payee_account)
              -- Midnight without a zone may be a day alone (_precision cannot tell two rows of no counterparty), and all
              -- of a day's would stand at one clock.
              and (trade_time_utc is not null or cast(trade_time as time)<>time '00:00:00')
        ), posted as materialized (
            -- As _evident_serial reads it, which has the last word: no digit, or a short count, is no number.
            select * exclude(written,bare),bool_and(bare) over (partition by posting) bare,case when regexp_matches(written,'[0-9]') and not regexp_full_match(written,'[0-9]{{1,5}}')
                    then written else '' end number,
                min(posting) over uses=max(posting) over uses once
            from read window uses as (partition by own,paying,written)
        ), moments as materialized (
            select distinct own,book,paying,amount,currency,utc,clock from posted where bare
        ), around as (
            -- Neighbouring windows as a key: a common amount must not meet every row that has it.
            select unnest([clock//{window}-1,clock//{window},clock//{window}+1]) slot,* from moments where not paying
        ), beside as materialized (
            select p.own payer_own,r.own payee_own,p.clock payer_clock,r.clock payee_clock,p.amount,p.currency,p.utc
            from moments p join around r on r.slot=p.clock//{window} and r.amount=p.amount and r.currency=p.currency and r.utc=p.utc
            where p.paying and r.book<>p.book and abs(r.clock-p.clock)<={window}
        ), met as (
            select payer_own own,true paying,amount,currency,utc,payer_clock clock from beside
            union select payee_own,false,amount,currency,utc,payee_clock from beside
        ), numbered as (
            select p.id,p.posting,r.id other,r.posting other_posting,p.number,r.number other_number from posted p join posted r
                on r.number=p.number and r.amount=p.amount and r.currency=p.currency and r.utc=p.utc
            where p.paying and not r.paying and p.once and r.once and p.number<>'' and r.book<>p.book and abs(r.clock-p.clock)<={window}
        ) select id,posting,null other,null other_posting,book own,paying,amount,currency,utc,clock,number,null other_number,peer,own_name
            from posted where posting in (select posting from posted join met using(own,paying,amount,currency,utc,clock) where bare)
        union all select id,posting,other,other_posting,null,null,null,null,null,null,number,other_number,null,null from numbered""",
        [list(copies), list(copies.values()), list(classes.one_book), list(classes.one_book.values()), *params, case_id])
    if not found:
        return []
    ids = sorted({row[end] for row in found for end in ("id", "other")} - {None})
    fixed = {row["id"] for row in db.q_raw("""select flow_id id from event_members where case_id=?
        and flow_id in (select unnest(?::bigint[]))
        and (status='confirmed' or status='conflict' and reason<>'conflicting_event_facts')""", [case_id, ids])}
    dated = _precision(case_id, _candidate_rows(case_id, source, params, ids))
    fixed = {classes.rep(flow_id) for flow_id in fixed | dated | classes.reversals[0] | classes.reversals[1]} | set(settled)
    pairs, payments = {}, {}
    for row in found:
        number = _evident_serial(row["number"])
        if row["other"] is not None:
            ends = row["posting"], row["other_posting"]
            if number is not None and number == _evident_serial(row["other_number"]) and not fixed.intersection(ends) and ends[0] != ends[1]:
                pairs[ends] = True
        elif row["posting"] not in fixed and row["posting"] not in busy:
            # What any print of a payment writes counts for the payment.
            seen = payments.setdefault(row["posting"], (row["own"], row["paying"], set(), set(), set(), set()))
            for values, value in zip(seen[2:], ((row["amount"], row["currency"], row["utc"], row["clock"]), row["peer"], row["own_name"], number)):
                if value not in ("", None) or values is seen[4]:
                    values.add(value)
    for seen in payments.values():
        if any(seen[4]):
            seen[4].difference_update(("", None))  # A print that leaves its own holder out contradicts no name.
    for payer, payee in _joining(payments, window, {frozenset(map(classes.rep, pair)) for pair in apart}):
        pairs.setdefault((payer, payee), False)
    return [(*ends, same) for ends, same in sorted(pairs.items())]


def _joining(payments, window, apart):
    """Pairs of the payments and receipts that write no account and may meet (_meetings), enough of them to join every
    record with those it meets, directly or through others: rows that write the same are looked at once.

    ``payments``: ``{payment: (book, paying, moments, names written, holder's names, numbers)}``. A name written must be
    the other holder's. Then two numbers must be one, or one side writes none, or both sides write the name."""
    alike = defaultdict(lambda: defaultdict(list))
    for payment in sorted(payments):
        own, paying, moments, names, holders, numbers = payments[payment]
        alike[own, paying, frozenset(moments), frozenset(names), frozenset(holders)][frozenset(numbers)].append(payment)
    kinds, near = {}, defaultdict(set)
    for kind, by_numbers in alike.items():
        shared = defaultdict(list)
        for numbers, members in by_numbers.items():
            for number in numbers:
                shared[number].extend(members)
        kinds[kind] = {None: by_numbers.get(frozenset(), []), **shared,
                       True: [member for numbers, members in by_numbers.items() if numbers for member in members]}
        kinds[kind][False] = kinds[kind][None] + kinds[kind][True]
        if not kind[1]:
            for amount, currency, utc, clock in kind[2]:
                near[amount, currency, utc, clock // window].add(kind)
    partners = defaultdict(set)
    for one, other in map(sorted, (pair for pair in apart if len(pair) == 2)):
        partners[one].add(other)
        partners[other].add(one)
    joined = set()

    def meet(left, right):
        payers, payees = kinds[left[0]][left[1]], kinds[right[0]][right[1]]
        if not payers or not payees:
            return
        receipts = set(payees) if any(payer in partners for payer in payers) else ()
        if any(not partners[payer].isdisjoint(receipts) for payer in payers if payer in partners):
            # Some of these are told apart: walk from record to record around those pairs, and list them too.
            left_over = dict.fromkeys(payers), dict.fromkeys(payees)
            for start in payers:
                if start not in left_over[0]:
                    continue
                del left_over[0][start]
                reached = [(start, 0)]
                while reached:
                    one, side = reached.pop()
                    for other in [other for other in left_over[1 - side] if other not in partners.get(one, ())]:
                        del left_over[1 - side][other]
                        reached.append((other, 1 - side))
                        yield (other, one) if side else (one, other)
            yield from ((payer, payee) for payer in payers for payee in sorted(partners.get(payer, ())) if payee in receipts)
            return
        yield payers[0], payees[0]
        for side, pairs in ((left, ((payer, payees[0]) for payer in payers)), (right, ((payers[0], payee) for payee in payees))):
            if side not in joined:
                joined.add(side)
                yield from pairs

    for kind in kinds:
        own, paying, moments, names, holders = kind
        if not paying:
            continue
        others = {other for amount, currency, utc, clock in moments for slot in (-1, 0, 1)
                  for other in near.get((amount, currency, utc, clock // window + slot), ())
                  if other[0] != own and any(at[:3] == (amount, currency, utc) and abs(at[3] - clock) <= window for at in other[2])}
        for other in sorted(others, key=repr):
            if any(name != holder for name in names for holder in other[4]) or any(name != holder for name in other[3] for holder in holders):
                continue
            if names and other[3]:
                yield from meet((kind, False), (other, False))
                continue
            yield from meet((kind, None), (other, False))
            yield from meet((kind, True), (other, None))
            for number in kinds[kind].keys() & kinds[other].keys() - {None, True, False}:
                yield from meet((kind, number), (other, number))


def _with_meetings(case_id, classes, settled, apart, groups):
    """The groups, and those of the records that only _meetings brings together. It runs last, over the records that
    no rule folded, so nothing it finds takes a fold or a relation away. A record waits in one group: one that already
    waits brings the other into it, unpaired, when a number ties them; without a number it keeps the question it has."""
    place = {flow_id: index for index, group in enumerate(groups) for flow_id in group["members"]}
    asked = {flow_id for flow_id, index in place.items() if groups[index]["verdict"] != "separate"}
    # A group may hold another record of the payment than the one kept (_Classes.distinct).
    waits = {classes.rep(flow_id): flow_id for flow_id in sorted(place, key=lambda flow_id: (flow_id in asked, flow_id))}
    met = _meetings(case_id, classes, settled, {payment for payment, flow_id in waits.items() if flow_id in asked}, apart)
    met += [(*pair, True) for pair in sorted(classes.left_out) if settled.isdisjoint(pair) and (*pair, True) not in met]
    if not met:
        return groups
    apart = classes.expand(apart)
    met = [(waits.get(payer, payer), waits.get(payee, payee), number) for payer, payee, number in met]
    told = [(payer, payee) for payer, payee, _ in met if frozenset((payer, payee)) in apart]
    links = [(payer, payee) for payer, payee, number in met if frozenset((payer, payee)) not in apart
             and (number or not asked.intersection((payer, payee)))
             # Two that wait in one group because an account may be several keep that question: it suggests no pair.
             and not (payer in place and place[payer] == place.get(payee)
                      and groups[place[payer]]["facts"].get("ambiguous_accounts"))]
    # A pair told apart is shown as answered while neither waits elsewhere.
    linked = {flow_id for pair in links for flow_id in pair}
    links += [pair for pair in told if not linked.intersection(pair) and place.keys().isdisjoint(pair)]
    if not links:
        return groups
    touched = {place[flow_id] for pair in links for flow_id in pair if flow_id in place}
    waiting = [groups[index] for index in sorted(touched) if groups[index]["verdict"] != "separate"]
    ids = {flow_id for pair in links for flow_id in pair} | {flow_id for group in waiting for flow_id in group["members"]}
    joined = _Union(ids)
    for group in waiting:
        first, *others = group["members"]
        for flow_id in others:
            joined.union(first, flow_id)
    for payer, payee in links:
        joined.union(payer, payee)
    source, params = mirror_relations.comparison_source(classes.books, case_id)
    rows = _candidate_rows(case_id, source, params, sorted(ids))
    for row in rows:
        row.update(cls=row["id"], link_payer=None, link_payee=None, ambiguous_partners=None, ambiguous=False,
                   unnamed_partners=None, carded=False, reversal=False)
    from . import event_resolution
    dated = _precision(case_id, rows)
    references, orders = event_resolution.declared_references(case_id, sorted(ids)), _order_numbers(rows)
    keys, judged = classes.stable(ids), defaultdict(set)
    for pair in apart:
        for flow_id in pair & ids:
            judged[flow_id].add(pair)
    sides = defaultdict(lambda: ([], []))
    for row in rows:
        sides[joined.find(row["id"])][0 if row["self_account"] == row["payer_account"] else 1].append(row)
    more = [_waiting_group(payers, payees, dated, judged, references, orders, keys, len(payers) + len(payees) > 2)
            for payers, payees in sides.values() if payers and payees]
    unclear = {flow_id for group in waiting if group["facts"].get("ambiguous_accounts") for flow_id in group["members"]}
    for group in more:
        if len(group["members"]) > 2 and unclear.isdisjoint(group["members"]):
            # What made them several is the number or the moment they share, not an account of unclear reading.
            group["facts"]["met"] = True
    return [group for index, group in enumerate(groups) if index not in touched] + more


def _with_unnamed(rows, classes):
    """The rows, each that names no other account (v49) joined to the records it met that still wait: under the key of
    their ledger when it is one, ambiguous when several, and left out when none does and no card says whose it may be. No rule folds it."""
    if not any(row["unnamed_partners"] for row in rows):
        return rows
    rows = [dict(row) for row in rows]
    waiting = defaultdict(list)
    for row in rows:
        waiting[row["cls"]].append(row)
    kept = []
    for row in rows:
        if row["unnamed_partners"]:
            met = {account: payment for flow_id, account in row["unnamed_partners"]
                   if (payment := classes.rep(int(flow_id))) in waiting}
            if not met:
                # What it may be by its card (mirror_cards) it still may be.
                if row["carded"]:
                    kept.append(row)
                continue
            if len(met) == 1:
                row["link_payee" if row["self_account"] == row["payer_account"] else "link_payer"] = next(iter(met))
            else:
                row["ambiguous"] = True
                for flow_id, _ in row["unnamed_partners"]:
                    for mate in waiting.get(classes.rep(int(flow_id)), ()):
                        mate["ambiguous_partners"] = sorted({*(mate["ambiguous_partners"] or ()), row["id"]})
        kept.append(row)
    return kept


def _pending(case_id, used, dated_hint, apart=frozenset(), classes=None, serials=None, withheld=frozenset(), *, names_only=False, proof_order=None):
    """The three-day rule's folds and the pending judgment groups: ``(pairs, groups)``.

    ``pairs`` are given as _keeping takes them. The pairs _three_day folds
    leave first (a large set folds its unique pairs before anything is
    asked, F36); the connected sets of the rest within PENDING_DAYS are
    registered as groups. A group all of whose adjacent pairs the
    user already judged separate has nothing left to ask and carries the
    verdict "separate". A same-side payment judged one is asked about
    through one record on each of its relations; ``used`` and ``apart`` name
    kept records. With names_only, return just the original ID pairs independently
    qualified by the three-day rule before checking their balance chains."""
    classes = classes or _Classes(case_id)
    # Numbers are counted on the whole relation, records other rules settled included (v21, M5).
    every = _mark_reused(classes.pending_rows, classes.reused_numbers)
    rows = [row for row in every if row["cls"] not in used]
    rows = _with_unnamed(rows, classes)
    apart = classes.expand(apart)
    if not rows:
        return set() if names_only else ([], [])
    dated = _precision(case_id, rows)
    dated |= dated_hint
    from . import event_resolution
    references = event_resolution.declared_references(case_id, [row["id"] for row in rows])
    orders = _order_numbers(rows)
    # Told-apart pairs by member, so each group looks only at its own.
    judged = defaultdict(set)
    for pair in apart:
        for flow_id in pair:
            judged[flow_id].add(pair)
    by_key = defaultdict(lambda: ([], []))
    for row in rows:
        by_key[_pending_key(row)][0 if row["self_account"] == row["payer_account"] else 1].append(row)
    # Records of one time or day are ordered by their original rows' content.
    keys = classes.stable({row["id"] for sides in by_key.values() if sides[0] and sides[1] for row in (*sides[0], *sides[1])})
    for row in rows:
        row["_order"] = keys.get(row["id"], ())
    rules = _Rules((), apart)
    buckets, unnamed, left_out_of = [], set(), {}
    marked = {row["id"] for row in rows if row["reversal"]}
    for sides in by_key.values():
        # A marked record no number names is asked about, but neither folds nor competes (v38).
        if left_out := _unnamed_marks(*sides, marked, references,
                                      lambda payer, payee: abs(_day(payer) - _day(payee)) <= RULE_DAYS):
            gone = {row["id"] for row in left_out}
            unnamed |= gone
            sides = tuple([row for row in side if row["id"] not in gone] for side in sides)
            left_out_of.update(dict.fromkeys((row["id"] for side in sides for row in side), left_out))
        if sides[0] and sides[1]:
            buckets.append(sides)
    coverage = classes.pending_coverage if buckets else {}

    def boundary(row):
        """A date-only record on the first or last day of either ledger's coverage."""
        return row["id"] in dated and any(row["trade_time"].date() in coverage.get(account, ())
                                          for account in (row["payer_account"], row["payee_account"]))

    pairs = _three_day(buckets, rules, boundary, coverage)
    # A payment the 120-second or same-day rule withheld (unequal counts, or a large day it could not list)
    # still competes here but never folds: the reason it waits holds across days too (item 5).
    pairs = [(payer, payee) for payer, payee in pairs if payer["cls"] not in withheld and payee["cls"] not in withheld]
    # Candidate (external review of 2026-12-10, item 2; advisor ruling of the same day): balances that
    # chain prove the visible rows, not that no net-zero pair is missing between them, so a pair of two
    # days folds only when the two records also name one number (the same serial, a declared reference,
    # an order number, or the other bank's serial); otherwise it waits with a dot.
    # One number names one transfer only when each side writes it once on this relation.
    written = Counter((row["payer_account"], row["payee_account"], row["amount"], row["currency"],
                       row["self_account"] == row["payer_account"], "serial", value)
                      for row in every if row["id"] not in unnamed and (value := _plain_serial(row)))
    def once(row, kind, value):
        return written[row["payer_account"], row["payee_account"], row["amount"], row["currency"],
                       row["self_account"] == row["payer_account"], kind, value] == 1

    def named(payer, payee):
        if _numbers_contradict(references, payer["id"], payee["id"]):
            return False
        if any(_named_elsewhere(row, (other,), left_out_of.get(row["id"], ()), references)
               for row, other in ((payer, payee), (payee, payer))):
            return False
        # A receipt booked before its payment is not proved by any number (v31).
        if posting_order(payer, payee, dated) == VIOLATES:
            return False
        serial = _plain_serial(payer)
        return (serial is not None and serial == _plain_serial(payee) and once(payer, "serial", serial)
                and once(payee, "serial", serial)
                or _shares(references, payer["id"], payee["id"]))
    pairs = [(payer, payee) for payer, payee in pairs if named(payer, payee)]
    if serials is not None:
        pairs = [(payer, payee) for payer, payee in pairs if serials.against(payer, payee) is None]
    def independent(payer, payee):
        return _shares(references, payer["id"], payee["id"]) or not classes.serial_reused(payer, payee)

    if names_only:
        return {frozenset((payer["id"], payee["id"])) for payer, payee in pairs if independent(payer, payee)}
    # Each ledger must show it lacks no record between the two (P0-M): a
    # record whose counterpart is missing would otherwise fold with the only
    # other one of its key within three days.
    pairs = _closed_between(case_id, pairs, dated, classes=classes, account_claims=classes.ledger_claims[1], named=True)
    if proof_order is not None:
        for payer, payee in pairs:
            _record_order(proof_order, payer, payee, dated)
    pairs = [(payer, payee) for payer, payee in pairs if independent(payer, payee)]
    folds = [("three_day", *((row["cls"], (row["id"] in dated, row["trade_time"])) for row in pair)) for pair in pairs]
    # A payment the rule folded leaves every relation it stands on.
    gone = {row["cls"] for pair in pairs for row in pair}
    parts = []
    for payers, payees in by_key.values():
        payers, payees = [row for row in payers if row["cls"] not in gone], [row for row in payees if row["cls"] not in gone]
        if payers and payees:
            parts.extend((list(left), list(right)) for left, right in _components(payers, payees, dated))
    parts, ambiguous = _ambiguous_parts(parts, [row for row in rows if row["cls"] not in gone], dated)
    groups = []
    for left_rows, right_rows in parts:
        unpaired = any(row["id"] in ambiguous for row in (*left_rows, *right_rows))
        groups.append(_waiting_group(left_rows, right_rows, dated, judged, references, orders, keys, unpaired))
    return folds, groups


def _model_revision(case_id):
    """The originals, effective observations and rival decisions a model proof covered.

    A user answers about a pair for as long as its rows exist. A program
    proof also depended on the absence of competitors and on the rest of
    both balance chains. A changed scope needs a fresh proof, never the
    automatic rebinding of a user's answer to reimported rows.
    """
    sources = db.q_raw("""select s.source_id,s.sha256,s.parser_version,s.origin from import_sources s
        join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id and o.active
        where s.case_id=? order by s.source_id""", [case_id])
    [state] = db.q_raw("""select
        (select revision from resolution_state where case_id=?) as accounts,
        (select revision from event_state where case_id=?) as events,
        (select max(seq) from same_side_decisions where case_id=?) as copies,
        (select max(id) from flows where case_id=?) as last_id,
        (select count(*) from flows where case_id=?) as records""", [case_id] * 5)
    return hashlib.sha256(json.dumps([case_id, POLICY, sources, state], sort_keys=True).encode()).hexdigest()


_ONE = frozenset({"same", "part"})  # What an answer "one payment" says of a pair (pair_facts).


def _decisions(case_id, absent=False):
    """Every recorded decision with its members' sides, by decision id.

    A member names the record it was given on while that record exists. A
    record withdrawn and added again (in another container, say) is another
    record: the member is found again through the original row it was read
    from, by the digest of its member's bytes and its physical row, when
    exactly one record holds such a row now (review of b57bdd9, as the
    same-side answers are found again); otherwise it names no record.

    Model answers that say one number is a book's (``NUMBER_CLAIM``) stand on one ground together: every open pair of the
    number and the book when they were written (``number_proof.Answer.ground``, kept in the proof). Where the user's last word
    of one of these is otherwise, written by the model or not, none of the answers applies, and their pairs are asked about again.

    With ``absent``, what was once answered is asked for, not what applies now: model answers a change has
    set aside are listed too, and a member whose record is gone keeps a negative id of its original row."""
    rows = db.q_raw("""select d.decision_id,d.seq,d.verdict,d.actor,m.flow_id,m.side,m.source_id,m.source_row,
            f.id is not null present,
            case when d.verdict='same' then json_extract(try_cast(d.basis_json as json),'$.facts.lead')::varchar end lead,
            case when d.actor='model' then json_extract_string(try_cast(d.basis_json as json),'$.model_proof.revision') end proof_revision,
            case when d.actor='model' and json_extract_string(try_cast(d.basis_json as json),'$.model_proof.claim')=? then
                json_extract(try_cast(d.basis_json as json),'$.model_proof')::varchar end proof
        from mirror_decisions d join mirror_decision_members m on m.case_id=d.case_id and m.decision_id=d.decision_id
        left join flows f on f.case_id=m.case_id and f.id=m.flow_id
        where d.case_id=?""", [NUMBER_CLAIM, case_id])
    if not absent and any(row["actor"] == "model" for row in rows):
        revision = _model_revision(case_id)
        rows = [row for row in rows if row["actor"] != "model"
                or row["present"] and row["proof_revision"] == revision]
    found = _rebound(case_id, {(row["source_id"], int(row["source_row"])) for row in rows
                               if not row["present"] and row["source_id"]})
    grouped, gone, homes = {}, {}, defaultdict(list)
    for row in sorted(rows, key=lambda item: (item["source_id"], item["source_row"])):
        homes[row["decision_id"], row["flow_id"]].append(
            (row["source_id"], int(row["source_row"])) if row["source_id"] else ("", int(row["flow_id"])))
    for row in rows:
        item = grouped.setdefault(row["decision_id"], {"seq": row["seq"], "verdict": row["verdict"], "actor": row["actor"],
                                                       "sides": {}, "lead": _unlike_lead(row["lead"])})
        flow_id = int(row["flow_id"]) if row["present"] else found.get((row["source_id"], int(row["source_row"])))
        if flow_id is None and absent:
            # One record of several sources is one member: any source found again names it.
            origins = homes[row["decision_id"], row["flow_id"]]
            flow_id = next((found[origin] for origin in origins if origin in found), None)
            if flow_id is None:
                flow_id = gone.setdefault(origins[0], -len(gone) - 1)
        if flow_id is not None:
            item["sides"][flow_id] = row["side"]
    if absent:
        return grouped
    proofs = {row["decision_id"]: json.loads(row["proof"]) for row in rows if row["proof"]}
    gone = {proof["scope_digest"] for key, proof in proofs.items() if _overturned(grouped[key], proof.get("ground") or (), grouped)}
    return {key: item for key, item in grouped.items() if key not in proofs or proofs[key]["scope_digest"] not in gone}


def _unlike_lead(lead):
    """What an answer says of one payment two books write in unlike amounts (mirror_unequal), None for any other."""
    lead = json.loads(lead) if lead else None
    return lead if lead and lead.get("payer") else None


def _overturned(item, ground, decisions):
    """Whether the user's last word on the pair of this answer, or on a pair of its ``ground``, is that it is two, or takes an
    answer back; or, on its own pair, that one of its records and a third are one."""
    own = frozenset(item["sides"])
    for pair in {own, *map(frozenset, ground)}:
        said = [other for other in decisions.values() if other["actor"] == "user" and (
            other["verdict"] in {"separate", "open"} and pair <= other["sides"].keys()
            or other["verdict"] == "same" and (pair == other["sides"].keys() or pair == own and not pair.isdisjoint(other["sides"])))]
        last = max(said, key=lambda other: other["seq"], default=None)
        if last is not None and (last["verdict"] in {"separate", "open"} or not pair <= last["sides"].keys()):
            return True
    return False


def decision_members(case_id, decision_ids):
    """``[(decision, record, side, source id, source row, digest, parser)]`` for a package: each member of
    these decisions as the record it names now, with that record's current sources."""
    decisions = _decisions(case_id)
    wanted = set(decision_ids)
    sides = [(decision_id, flow_id, side) for decision_id, item in decisions.items() if decision_id in wanted
             for flow_id, side in item["sides"].items()]
    sources = _sources(case_id, {flow_id for _, flow_id, _ in sides})
    return sorted({(decision_id, flow_id, side, *source) for decision_id, flow_id, side in sides
                   for source in (sorted(sources.get(flow_id, ())) or [("", 0, "", "")])})


def _rebound(case_id, sources):
    """``{(source id, source row): record}`` for original rows whose record is gone: the one record that
    now holds a row of the same member bytes and physical row, if exactly one does."""
    if not sources:
        return {}
    wanted = sorted(sources)
    rows = db.q_raw("""with original as (
            select k.k_source,k.k_row,m.sha256 member_sha256,r.source_row physical
            from (select unnest(?::varchar[]) k_source,unnest(?::bigint[]) k_row) k
            join import_records r on r.case_id=? and r.source_id=k.k_source and r.record_no=k.k_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        ) select o.k_source,o.k_row,min(fs.flow_id) flow_id,count(distinct fs.flow_id) holders
        from original o
        join import_members m on m.case_id=? and m.sha256=o.member_sha256
        join import_records r on r.case_id=m.case_id and r.source_id=m.source_id and r.member_path=m.member_path
            and r.source_row=o.physical and r.disposition<>'removed'
        join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id and op.active
        join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        group by o.k_source,o.k_row""", [[source for source, _ in wanted], [row for _, row in wanted], case_id, case_id])
    return {(row["k_source"], int(row["k_row"])): int(row["flow_id"]) for row in rows if row["holders"] == 1}


def pair_facts(case_id, decisions, rows):
    """What the decisions say about pairs of records: {frozenset({id, id}): (relation, decision_id)}.

    A decision is read as facts about pairs. "separate" says every payer-side
    member differs from every payee-side member. "same" on one payer and one
    payee says that pair is one transfer; a "same" over more members (recorded
    before verdicts were written pair by pair) names its pairs only while all
    its members are present to match again, and says nothing otherwise.

    "open" takes back what was said about every payer-side and payee-side
    member: nothing stands about these pairs, and no earlier answer returns.

    Facts are replayed in the order they were given. A later fact about a pair
    replaces the earlier one, and a new "same" pair replaces any "same" pair
    that shared one of its records. "part" is a "same" of unlike amounts: the payment is one with this and
    every other receipt its decision names, and replaces and is replaced as "same" is. A replaced fact is gone for good: this is
    history, independent of which records are present now, so withdrawing
    something later never brings an older answer back. Which facts apply now is
    the caller's question (both records must still be present)."""
    facts, locked = {}, {}
    for key, item in sorted(decisions.items(), key=lambda entry: entry[1]["seq"]):
        payers = sorted(flow_id for flow_id, side in item["sides"].items() if side == "payer")
        payees = sorted(flow_id for flow_id, side in item["sides"].items() if side == "payee")
        if item["verdict"] in {"separate", "open"} or item.get("lead"):
            named = [(left, right) for left in payers for right in payees]
        elif len(payers) == 1 and len(payees) == 1:
            named = [(payers[0], payees[0])]
        else:
            members = [rows.get(flow_id) for flow_id in (*payers, *payees)]
            if not payers or not payees or any(row is None or not row["shaped"] for row in members):
                continue
            named = _group(members[:len(payers)], members[len(payers):], _precision(case_id, members))["pairs"]
        named = set(map(frozenset, named))
        if item["verdict"] == "same":
            _join(facts, locked, named, ("part" if item.get("lead") else "same", key))
            continue
        for pair in named:
            _part(facts, locked, pair)
            if item["verdict"] != "open":
                facts[pair] = (item["verdict"], key)
    return facts


def _part(facts, locked, pair):
    """Forget what is said about a pair. ``locked``: the pairs answered one payment, by record."""
    facts.pop(pair, None)
    for flow_id in pair:
        locked.get(flow_id, set()).discard(pair)


def _join(facts, locked, pairs, fact):
    """State that the pairs of one answer are one payment, in place of all that was said to be one with their records."""
    for pair in {held for own in pairs for flow_id in own for held in locked.get(flow_id, ())} - pairs:
        _part(facts, locked, pair)
    for pair in pairs:
        facts[pair] = fact
        for flow_id in pair:
            locked.setdefault(flow_id, set()).add(pair)


def reopened(case_id, pairs, classes=None):
    """Those of these pairs of records whose last word by the user took an answer back: such a pair is the user's to
    decide, and no model's answer is written on it. Read through every print of the two payments."""
    pairs = {frozenset(map(int, pair)) for pair in pairs}
    said = sorted((item for item in _decisions(case_id, absent=True).values() if item["actor"] == "user"),
                  key=lambda item: item["seq"])
    if not any(item["verdict"] == "open" for item in said):
        return set()
    classes = classes or _Classes(case_id)
    found = set()
    for pair in pairs:
        prints = [set(classes.of(flow_id)) for flow_id in pair]
        last = [item["verdict"] for item in said if all(item["sides"].keys() & of for of in prints)]
        if last and last[-1] == "open":
            found.add(pair)
    return found


def _taken_back(case_id, stated, members):
    """What taking back the answers on these payer and payee records writes: ``(opens, kept)``.

    ``opens`` lists ``(members with their sides, decision taken back)``. An answer may stand on any print of a
    payment, so every print is named. An older answer that a "same" taken back had replaced, on another print of
    one of these payments, goes with it: it does not return.
    ``kept`` lists ``(pair, fact, sides)`` to be stated again, each on its own and in this order: the other
    pairs those decisions spoke about, so that no decision remains that still says, for one part, what was
    taken back (a package carries decisions whole), and every later answer about one of these payments, so
    that the order the answers were given in stays. A decision with a record that is withdrawn now is not split
    for that record: should the record return, a package carries the decision whole again."""
    facts, rows, decisions = _standing(case_id)
    classes = _Classes(case_id)
    sides = {copy: members[flow_id] for flow_id in stated for copy in classes.of(flow_id)}
    taken = {pair for pair in facts if {sides.get(flow_id) for flow_id in pair} == {"payer", "payee"}}
    order = {pair: decisions[fact[1]]["seq"] for pair, fact in facts.items()}
    opens = [(sides, key) for key in {facts[pair][1] for pair in taken}]
    if any(facts[pair][0] in _ONE for pair in taken):
        shown = _onto_representatives(case_id, facts, rows, decisions, classes)[0]
        ends = {classes.rep(flow_id) for pair in taken for flow_id in pair}
        hidden = defaultdict(set)
        for pair in facts.keys() - taken:
            target = frozenset(map(classes.rep, pair))
            if len(target) == 2 and target not in shown:
                hidden[target].add(pair)
        # One replaced answer may itself have replaced another.
        while target := next((target for target in hidden if target & ends), None):
            ends |= target
            pairs = hidden.pop(target)
            said = {flow_id: side for pair in pairs for flow_id, side in decisions[facts[pair][1]]["sides"].items()}
            prints = {copy: said[flow_id] for flow_id in frozenset().union(*pairs) for copy in classes.of(flow_id)}
            opens += [(prints, key) for key in {facts[pair][1] for pair in pairs}]
            taken |= pairs
    # Also an older decision a later answer had replaced for this part only.
    spoken = {key for key in {fact[1] for fact in facts.values()} for prints, _ in opens
              if {side for flow_id, side in decisions[key]["sides"].items() if flow_id in prints} == {"payer", "payee"}}
    kept = {pair for pair, fact in facts.items() if pair not in taken and fact[1] in spoken}
    while True:
        first = {}
        for pair in kept:
            for flow_id in map(classes.rep, pair):
                first[flow_id] = min(order[pair], first.get(flow_id, order[pair]))
        later = {pair for pair in facts.keys() - taken - kept
                 if any(first.get(classes.rep(flow_id), order[pair]) < order[pair] for flow_id in pair)}
        # A decision stated again in part is replaced whole: each answer has one decision that stands.
        again = {facts[pair][1] for pair in kept | later}
        later |= {pair for pair in facts.keys() - taken - kept if facts[pair][1] in again}
        if not later:
            break
        kept |= later
    # The first of them names every record of the payments, each further one those of the answer it takes back.
    opens = [(prints if number == 0 or prints is not sides else
              {flow_id: side for flow_id, side in prints.items() if flow_id in decisions[key]["sides"]}, key)
             for number, (prints, key) in enumerate(opens)]
    # An answer about unlike amounts is one statement about all its records.
    parts = defaultdict(frozenset)
    for pair in kept:
        parts[facts[pair] if facts[pair][0] == "part" else pair] |= pair
    said = {parts[facts[pair] if facts[pair][0] == "part" else pair]: facts[pair] for pair in kept}
    return sorted(opens, key=lambda item: (decisions[item[1]]["seq"], sorted(item[0]))), [
        (ids, fact, decisions[fact[1]]["sides"])
        for ids, fact in sorted(said.items(), key=lambda item: (decisions[item[1][1]]["seq"], sorted(item[0])))]


def _present(case_id, flow_ids):
    """The named records that are still effective records of this case, by id,
    whatever their current relation or event membership.

    A fact stands while its two records are effective records of the case
    (second recheck, item 3): withdrawn account evidence can, for a while,
    make a record read as a transfer between an account and itself, and the
    fact must still be kept and carried by packages. ``shaped`` marks a record
    now in the two-ledger shape (two different endpoints, its own ledger one
    of them, the other perhaps not named (v49), a positive amount in an ISO currency, a source time): only then
    can a fact about it apply (see _applies). ``confirmed`` marks a record a
    scoped reference now confirms as an event: reference proof counts it, so
    no fact about it is applied meanwhile. Any other membership (a reference
    reused by an unrelated ledger, say) says nothing about whether two judged
    records are one transfer."""
    if not flow_ids:
        return {}
    return {row["id"]: row for row in db.q_raw(f"""
        select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
            f.raw_payer_account,f.raw_payee_account,
            f.trade_time,f.trade_time_utc,f.summary,f.trade_no,
            case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis,
            coalesce(f.amount>0 and f.currency in {_CURRENCIES_SQL}
                and coalesce(f.self_account,'')<>''
                and (coalesce(f.payer_account,'')='' or coalesce(f.payee_account,'')='' or f.payer_account<>f.payee_account)
                and f.self_account in (f.payer_account,f.payee_account)
                and f.trade_time is not null, false) shaped,
            exists(select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                   and m.status='confirmed') confirmed
        from {db.case_flows(case_id)} f
        where f.case_id=? and f.id in (select unnest(?::bigint[]))""", [case_id, sorted(flow_ids)])}


def _standing(case_id):
    """(facts whose two records are both still present, those rows by id, decisions).

    A fact stands while its two records stand: later imports, withdrawals of
    other records, or a reference conflict found among other ledgers never
    end it (open PR review 4). Whether a standing fact applies now is
    ``_applies``."""
    decisions = _decisions(case_id)
    if not decisions:
        return {}, {}, {}
    rows = _present(case_id, {flow_id for item in decisions.values() for flow_id in item["sides"]})
    facts = {pair: fact for pair, fact in pair_facts(case_id, decisions, rows).items() if all(flow_id in rows for flow_id in pair)}
    return facts, rows, decisions


def same_side_representatives(case_id):
    """``{record: the record kept}`` for records the user judged one payment with another of their own ledger."""
    return {row["flow_id"]: row["kept_id"] for row in db.q_raw(
        "select flow_id,kept_id from same_side_folds where case_id=? and flow_id<>kept_id", [case_id])}


def _different_postings(observations):
    """Compare known facts across representatives, never two supports of one."""
    if len(observations) < 2:
        return False
    previous, clocks = {}, {}
    for supports in observations.values():
        current, ranges = {}, {}
        for values, basis, low, high in supports:
            for field, value in enumerate(values):
                if not value:
                    continue
                if field in previous and previous[field] != {value}:
                    return True
                current.setdefault(field, set()).add(value)
            if low is not None:
                if basis in clocks:
                    latest, earliest = clocks[basis]
                    if high < latest or low > earliest:
                        return True
                latest, earliest = ranges.get(basis, (low, high))
                ranges[basis] = max(latest, low), min(earliest, high)
        previous.update(current)
        for basis, (low, high) in ranges.items():
            latest, earliest = clocks.get(basis, (low, high))
            clocks[basis] = max(latest, low), min(earliest, high)
    return False


def _posting_span(row):
    """The instants a record's clock allows, by the precision its value shows: an exact instant with
    fractions, the whole day at a bare midnight, the whole minute at second zero, else its second."""
    stamp = row["trade_time_utc"] or row["trade_time"]
    if stamp is None:
        return None, None
    if stamp.microsecond:
        return stamp, stamp
    if row["trade_time_utc"] is None and stamp.time() == time.min:
        return stamp, datetime.combine(stamp.date(), time.max)
    return stamp, stamp.replace(second=59 if not stamp.second else stamp.second, microsecond=999_999)


@db.read_lock()
def reused_numbers(case_id, books=None, rep=None, flow_ids=None):
    """The records whose serial their own ledger writes, on the same side, on another posting (v31).

    A serial names one posting of its ledger. Written on two postings of one own account and side that
    differ in time, amount, counterpart or balance, anywhere in the case at any time, it names neither:
    every record writing it reads as unnumbered, so it proves no pair and excludes none, and the other
    proofs go on as for any unnumbered record. Copies of one
    posting (every known fact alike; a fact one copy leaves blank differs from nothing) are no reuse, nor
    are records of one same-side payment (``rep``). With ``flow_ids``, only the numbers these write."""
    rep = rep or (lambda flow_id: flow_id)
    source, params = mirror_relations.comparison_source(books, case_id)
    # Asked of a few records, only the numbers these write are read: all numbers of a large case do not fit the memory limit.
    written = [] if flow_ids is None else sorted({row["serial"] for row in db.q_raw(
        "select distinct trim(trade_no) serial from flows where case_id=? and id in (select unnest(?::bigint[])) and trim(trade_no)<>''",
        [case_id, sorted(flow_ids)]) if _plain_serial({"trade_no": row["serial"]}) is not None})
    if flow_ids is not None and not written:
        return frozenset()
    only = " and trim(f.trade_no) in (select unnest(?::varchar[]))" if flow_ids is not None else ""
    rows = db.q_raw(f"""with numbered as materialized (
            select f.id,f.self_account,f.self_account=f.payer_account paying,trim(f.trade_no) serial,
                   f.trade_time,f.trade_time_utc,f.amount,f.balance,f.payer_account,f.payee_account
            from {source} f where f.case_id=? and f.self_account in (f.payer_account,f.payee_account)
              and f.trade_no is not null and trim(f.trade_no)<>''{only}
        ), repeated as (
            select self_account,paying,serial from numbered group by all having count(*)>1
        ) select n.* from numbered n join repeated using (self_account,paying,serial)""",
                    [*params, case_id, *([written] if written else [])])
    observations = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if _plain_serial({"trade_no": row["serial"]}) is None:
            continue
        low, high = _posting_span(row)
        values = tuple(None if value is None else str(value)
                       for value in (row["amount"], row["balance"], row["payer_account"], row["payee_account"]))
        observations[row["self_account"], row["paying"], row["serial"]][rep(row["id"])].append(
            (values, row["trade_time_utc"] is not None, low, high))
    reused = {number for number, postings in observations.items() if _different_postings(postings)}
    return frozenset(row["id"] for row in rows if (row["self_account"], row["paying"], row["serial"]) in reused)


def _mark_reused(rows, reused):
    """Mark the records whose serial is reused (``reused_numbers``): they read as unnumbered (_own_number)."""
    for row in rows:
        if row["id"] in reused:
            row["number_reused"] = True
    return rows


class _Classes:
    """Same-side payments the user judged one, as the two-ledger rule reads them.

    One judged payment is one fact observed through several records (ruling
    on 4e3a1a2): it meets the other ledger through any of its records'
    relations, and what pairs with it, by rule or by the user's answer, pairs
    with the record kept for it. Records of one payment on one relation are
    read through one of them: the kept record, else the first by original
    row. Recomputed from the folds as they are now, never stored."""

    def __init__(self, case_id):
        self.case_id = case_id
        self.retired = set()
        self.sets = []  # [the records of each set mirror_named proved by its count]
        self.lonely = set()  # the records that wait though only amounts and times bring their two books together (mirror_couples)
        self.alike = set()  # those of them that stand in the list of the whole case
        self.beside = defaultdict(set)  # {record of a clear pair: rows of one amount it could be one with as well}
        self.coupled = set()  # the records that wait for the relation of their two books (mirror_couples)
        self.left_out = set()  # (payment, receipt) of _left_out: no relation ties them, so they are asked about by themselves
        self.kept = same_side_representatives(case_id)
        self.members = defaultdict(set)
        for flow_id, kept in self.kept.items():
            self.members[kept].update((flow_id, kept))
        self.order = {}
        self.stable(set(self.kept) | set(self.kept.values()))

    @lazy_value
    def ledger_claims(self):
        return mirror_relations.ledger_claims(self.case_id)

    @lazy_value
    def one_book(self):
        return mirror_relations.one_book(self.case_id)

    @lazy_value
    def _list_sizes(self):
        return {row["self_account"]: row["n"] for row in db.q_raw(
            f"""select self_account,count(*) n from {db.case_flows(self.case_id)}
                where case_id=? and self_account in (select unnest(?::varchar[])) group by 1""",
            [self.case_id, sorted(self.one_book)])} if self.one_book else {}

    def listed(self, pairs):
        """The pairs with each record as the longest list of its book writes it, where the book was delivered under several
        numbers (``one_book``): the balances are proved in one list, and the longest leaves the fewest rows out."""
        def under(row):
            lists = [one for one in row.get("copies", {}).values()
                     if (one["trade_time"], one["trade_time_utc"]) == (row["trade_time"], row["trade_time_utc"])]
            if len(lists) < 2 and row.get("book") in (None, row["self_account"]):
                return row
            one = min(lists or [row], key=lambda one: (-self._list_sizes.get(one["book"], 0), one["book"]))
            return {**row, "self_account": one["book"], "raw_self_account": one["raw_self_account"], "balance": one["balance"]}
        return [(under(payer), under(payee)) for payer, payee in pairs]

    @lazy_value
    def owed(self):
        from . import balance_chain
        return balance_chain.owed_ledgers(self.case_id, account_claims=self.ledger_claims[1], same_side=self.kept)

    @lazy_value
    def reversals(self):
        return _reversals(self.case_id)

    @lazy_value
    def pending_rows(self):
        # One rebuild can reopen disputed pairs. Only the candidate records
        # are fixed; each pass selects its own rows and recomputes their order.
        return self.distinct(_pending_candidates(self.case_id, set(), self), _pending_key)

    @lazy_value
    def pending_coverage(self):
        # Each own ledger is one of the two endpoints. Include both ends
        # even for records the first pass holds out of a date-only check.
        return _coverage(self.case_id, {row[side] for row in self.pending_rows
                                       for side in ("payer_account", "payee_account")})

    @lazy_value
    @db.read_lock()
    def reused_serial_rows(self):
        """A repeated number in one issuing account, side and source region.

        Read the registered original for each support, not the representative
        flow's serial. Distinct uploads, accounts and credit/debit sequences
        cannot revoke each other's numbering authority.
        """
        supports = defaultdict(set)
        observations = defaultdict(lambda: defaultdict(list))
        # Keep the journal's large JSON blobs out of the join. A source
        # member may have hundreds of thousands of records.
        links = defaultdict(dict)
        with db.raw_rows("""
            with candidates as (
                select self_account, self_account=payer_account paying, trim(trade_no) serial
                from flows where case_id=? and self_account in (payer_account,payee_account)
                  and trade_no is not null and trim(trade_no)<>''
                group by all having count(*)>1
            )
            select s.source_id,s.source_row,f.id,trim(f.trade_no) serial,c.serial is not null repeated
            from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
            join import_source_operations op on op.case_id=s.case_id and op.source_id=s.source_id and op.active
            left join candidates c on c.self_account=f.self_account and c.paying=(f.self_account=f.payer_account)
                and c.serial=trim(f.trade_no)
            where f.case_id=? and f.trade_no is not null and trim(f.trade_no)<>''
              and exists(select 1 from candidates k where k.self_account=f.self_account
                         and k.paying=(f.self_account=f.payer_account))
        """, [self.case_id, self.case_id]) as rows:
            for row in rows:
                links[row["source_id"]][row["source_row"]] = row["id"], row["serial"], row["repeated"]
        for source, records in links.items():
            numbers = sorted(records)
            for offset in range(0, len(numbers), 2048):
                page = numbers[offset:offset + 2048]
                rows = db.q_raw("""
                    select member_path,record_no,
                        json_extract_string(details_json,'$.source_time_evidence') time_evidence,
                        json_extract_string(details_json,'$.source_time_evidence_limited') time_evidence_limited,
                        json_extract_string(json_extract_string(details_json,'$.source_ledger_evidence'),
                            ['$.header_scope','$.row.self_account','$.direction','$.row.payer_bank','$.row.payee_bank',
                             '$.row.trade_no','$.row.trade_time','$.row.trade_time_utc','$.row.amount','$.row.balance',
                             '$.source_currency','$.row.payer_account','$.row.payee_account']) fields
                    from import_records where case_id=? and source_id=? and record_no between ? and ?
                      and record_no in (select unnest(?::bigint[])) and disposition in ('imported','duplicate')
                """, [self.case_id, source, page[0], page[-1], page])
                for row in rows:
                    if row["fields"] is None:
                        continue
                    flow_id, original, repeated = records[row["record_no"]]
                    region, account, direction, payer_bank, payee_bank, number, wall, utc, *values = row["fields"]
                    serial = _plain_serial({"trade_no": number})
                    if not region or not serial or direction not in ("in", "out") or not account or serial != original:
                        continue
                    bank = payer_bank if direction == "out" else payee_bank
                    scope = source, row["member_path"], region, account, direction, bank
                    supports[scope].add(flow_id)
                    if not repeated:
                        continue
                    low = high = datetime.fromisoformat(utc or wall).replace(tzinfo=None) if utc or wall else None
                    if low is not None and not low.microsecond:
                        if not utc and low.time() == time.min:
                            high = datetime.combine(low.date(), time.max)
                        elif not low.second and not time_precision.writes_seconds(row, stamp=low):
                            high = low.replace(second=59, microsecond=999999)
                        else:
                            high = low.replace(microsecond=999999)
                    observations[scope, serial][self.rep(flow_id)].append((values, bool(utc), low, high))
        affected = {scope for (scope, _), rows in observations.items() if _different_postings(rows)}
        return {flow_id for scope in affected for flow_id in supports[scope]}

    @lazy_value
    def reused_numbers(self):
        """``reused_numbers`` of the case, read once per rebuild."""
        return reused_numbers(self.case_id, self.books, self.rep)

    @lazy_value
    def unposted(self):
        """``_unposted_rows`` of the case, those that write no ledger's account among them, read once per rebuild."""
        return _unposted_rows(self.case_id, unnamed=True)

    def serial_reused(self, payer, payee):
        return any(row["id"] in self.reused_serial_rows or row["id"] in self.reused_numbers for row in (payer, payee))

    @property
    def books(self):
        return self.ledger_claims[0]

    def stable(self, flow_ids):
        """``same_side_pairs.stable_keys`` of these records (and of any read before), each read once."""
        missing = set(flow_ids) - self.order.keys()
        if missing:
            from . import same_side_pairs
            self.order.update(same_side_pairs.stable_keys(self.case_id, missing))
        return self.order

    def rep(self, flow_id):
        return self.kept.get(flow_id, flow_id)

    def rank(self, flow_id):
        return flow_id != self.rep(flow_id), self.order.get(flow_id, ()), flow_id

    def of(self, flow_id):
        """The records of this record's payment, the kept one first."""
        rep = self.rep(flow_id)
        return sorted(self.members.get(rep) or {rep}, key=self.rank)

    def expand(self, pairs):
        """Pairs of payments as the pairs of their records."""
        found = set()
        for pair in pairs:
            left, right = sorted(pair)
            found.update(frozenset((first, second)) for first in self.of(left) for second in self.of(right)
                         if first != second)
        return frozenset(found)

    def distinct(self, rows, key):
        """One record of each payment on each relation, in the order given; each row gets ``cls``."""
        chosen = {}
        for row in rows:
            row["cls"] = self.rep(row["id"])
            slot = (row["cls"], key(row))
            if slot not in chosen or self.rank(row["id"]) < self.rank(chosen[slot]["id"]):
                chosen[slot] = row
        picked = {row["id"] for row in chosen.values()}
        return [row for row in rows if row["id"] in picked]


def _onto_representatives(case_id, facts, rows, decisions, classes=None):
    """The standing facts read on the records kept for same-side payments (B2).

    A fact about a record the user judged one payment with another of its
    own ledger is a fact about that payment, so it is read on the record
    kept for it. The mapping follows the same-side folds as they are now:
    it is recomputed on every rebuild and never stored, so withdrawing a
    record or the same-side answer reads the facts on their records again.
    Facts are replayed in the order given; a later "same" for a payment
    replaces an earlier one, as ``pair_facts`` does for one record. Whether
    a mapped fact applies is read through every record of the payment
    (``_applies``), so the rows of all of them are loaded.
    """
    classes = classes or _Classes(case_id)
    kept = classes.kept
    if not kept or not facts:
        return facts, rows, decisions
    mapped_decisions = {key: {**item, "sides": {kept.get(flow_id, flow_id): side for flow_id, side in item["sides"].items()}}
                        for key, item in decisions.items()}
    rows = {**rows, **_present(case_id, {member for pair in facts for flow_id in pair
                                         for member in classes.of(flow_id)} - rows.keys())}
    mapped, locked, parts = {}, {}, defaultdict(set)
    for pair, fact in facts.items():
        if fact[0] == "part":
            parts[fact].add(pair)
    for pair, fact in sorted(facts.items(), key=lambda item: decisions.get(item[1][1], {}).get("seq", 0)):
        targets = {frozenset(kept.get(flow_id, flow_id) for flow_id in one) for one in (parts.pop(fact, ()) if fact[0] == "part" else (pair,))}
        targets = {target for target in targets if len(target) == 2 and all(flow_id in rows for flow_id in target)}
        if fact[0] in _ONE:
            _join(mapped, locked, targets, fact)
            continue
        for target in targets:
            _part(mapped, locked, target)
            mapped[target] = fact
    return mapped, rows, mapped_decisions


def _standing_facts(case_id):
    facts, rows, _ = _standing(case_id)
    return facts, rows


def _one_relation(left, right):
    """Whether two records name one payer and one payee; one of them may leave the other ledger's account out (v49)."""
    ends = [(left[field], right[field]) for field in ("payer_account", "payee_account")]
    return all(one == other or not (one and other) for one, other in ends) and not (_unnamed(left) and _unnamed(right))


def _applies(pair, fact, rows, decisions, classes=None):
    """The two records through which a standing fact applies now, else None.

    It waits while a scoped reference confirms either record as an event
    (the event counts it), or either record is out of the two-ledger shape
    (one reading as a transfer between an account and itself, say), and a
    "same" fact also while its two records do not sit on one relation: the
    same payer and payee account, amount and currency, one in the payer's own
    ledger and one in the payee's, on the sides the user judged them. Account
    evidence withdrawn after the answer can split them onto two relations, or
    a corrected account list can turn each onto its own account; once the
    evidence returns, the fact applies again. A waiting fact still stands and
    is still carried by packages.

    A fact about a same-side payment the user judged one (``classes``) is
    about the payment: a "same" fact applies through any two of its records
    on one relation, on the sides judged (ruling on 4e3a1a2)."""
    reps = sorted(pair)
    if any(rows[flow_id]["confirmed"] or not rows[flow_id]["shaped"] for flow_id in reps):
        return None
    if fact[0] not in _ONE:
        return [rows[flow_id] for flow_id in reps]
    judged = decisions.get(fact[1], {}).get("sides", {})
    sides = [judged.get(flow_id) for flow_id in reps]
    if set(sides) != {"payer", "payee"}:
        return None
    records = classes.of if classes is not None else (lambda flow_id: [flow_id])
    for left_id in records(reps[0]):
        for right_id in records(reps[1]):
            members = [rows.get(left_id), rows.get(right_id)]
            if any(row is None or row["confirmed"] or not row["shaped"] for row in members):
                continue
            left, right = members
            # What the two books write of one payment in unlike amounts agrees in neither amount nor every party.
            if fact[0] != "part" and (left["amount"] != right["amount"] or left["currency"] != right["currency"]):
                continue
            if fact[0] != "part" and not _one_relation(left, right):
                written = left["raw_payer_account"], left["raw_payee_account"]
                if (classes is None or written != (right["raw_payer_account"], right["raw_payee_account"])
                        or written not in classes.books):
                    continue
            if all(side == ("payer" if row["self_account"] == row["payer_account"] else "payee")
                   for side, row in zip(sides, members)):
                return members
    return None


def _card_links(case_id, pairs):
    """``{pair: (card, account)}``: the alias a "same" answer about each (payer, payee) pair would state.

    The payment names, on one side, a number no ledger of the case owns (a
    card, say) where the receipt's own ledger names its own account, the two
    records otherwise alike and both read from tables without typed
    endpoints (F34, ruling of 2026-12-04)."""
    ids = sorted({flow_id for pair in pairs for flow_id in pair})
    if not ids:
        return {}
    # Numbers read by their spelling key (F15), before any card alias.
    raw = {row["id"]: row for row in db.q_raw("""select f.id,coalesce(p.account,f.payer_account) payer_account,
            coalesce(q.account,f.payee_account) payee_account,coalesce(s.account,f.self_account) self_account,
            exists(select 1 from resolved_endpoints e where e.case_id=f.case_id and e.flow_id=f.id) typed
        from flows f
        left join account_spellings p on p.case_id=f.case_id and p.raw=f.payer_account
        left join account_spellings q on q.case_id=f.case_id and q.raw=f.payee_account
        left join account_spellings s on s.case_id=f.case_id and s.raw=f.self_account
        where f.case_id=? and f.id in (select unnest(?::bigint[]))""", [case_id, ids])}
    candidates = {}
    for payer_id, payee_id in pairs:
        payer, payee = raw.get(payer_id), raw.get(payee_id)
        if (payer is None or payee is None or payer["typed"] or payee["typed"]
                or payer["self_account"] != payer["payer_account"] or payee["self_account"] != payee["payee_account"]
                or any(not row[field] or counterparty.is_placeholder(row[field]) for row in (payer, payee)
                       for field in ("payer_account", "payee_account"))):
            continue
        if payer["payer_account"] == payee["payer_account"] and payer["payee_account"] != payee["payee_account"]:
            candidates[(payer_id, payee_id)] = (payer["payee_account"], payee["self_account"])
        elif payer["payee_account"] == payee["payee_account"] and payer["payer_account"] != payee["payer_account"]:
            candidates[(payer_id, payee_id)] = (payee["payer_account"], payer["self_account"])
    if not candidates:
        return {}
    owned = {row["account"] for row in db.q_raw("""select distinct coalesce(s.account,f.self_account) account from flows f
        left join account_spellings s on s.case_id=f.case_id and s.raw=f.self_account
        where f.case_id=? and coalesce(s.account,f.self_account) in (select unnest(?::varchar[]))""",
        [case_id, sorted({card for card, _ in candidates.values()})])}
    return {pair: link for pair, link in candidates.items() if link[0] not in owned}


def _answered_numbers(case_id, pairs):
    """``{(number, account)}``: the numbers the two records of each (payer, payee) pair write for the other's own account."""
    rows = {row["id"]: row for row in db.q_raw("""select id,payer_account,payee_account,self_account from flows
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted({flow_id for pair in pairs for flow_id in pair})])}
    return {(number, account) for payer, payee in pairs if payer in rows and payee in rows
            for number, account in ((rows[payer]["payee_account"], rows[payee]["self_account"]),
                                    (rows[payee]["payer_account"], rows[payer]["self_account"]))
            if number and account and number != account}


def answered_cards(case_id):
    """``{(card, account)}`` the user's standing "same" answers state, whatever the account register's reading of the
    card is meanwhile (evidence_resolution._Disputes). A model's answer states none (_judged_cards)."""
    facts, _, decisions = _standing(case_id)
    return _answered_numbers(case_id, [
        tuple(sorted(pair, key=lambda flow_id: decisions[decision_id]["sides"].get(flow_id) != "payer"))
        for pair, (relation, decision_id) in facts.items() if relation == "same" and decisions[decision_id]["actor"] == "user"])


def _disputed_cards(case_id, numbers):
    """The (card, account) of ``numbers`` the case keeps apart although the register gives the account the card."""
    from . import account_keys
    disputed = {(card, row["entity_id"]) for row in db.q_raw("""select entity_id,json_extract_string(details_json,'$.disputed_cards[*]') cards
        from resolution_entities where case_id=? and contains(details_json,'"disputed_cards"')""", [case_id]) for card in row["cards"]}
    return disputed & {tuple(map(account_keys.full_number, pair)) for pair in numbers}


def _card_bindings(case_id, cards):
    """``{card: {account}}`` the tables of the case state beside each of these numbers."""
    bound = defaultdict(set)
    if cards:
        for row in db.q_raw("""select card,account from card_account_bindings
                where case_id=? and card in (select unnest(?::varchar[]))""", [case_id, sorted(cards)]):
            bound[row["card"]].add(row["account"])
    return bound


def _same_answers(case_id, *, people_only=False):
    """``{(payer, payee): decision_id}`` for the standing "same" facts that can apply now.

    A fact waits while either record is confirmed as an event or out of the
    two-ledger shape (_applies); what it reads then waits with it (review of
    b57bdd9). Whether the two records sit on one relation is what the
    reading itself states, so that is not asked here. With ``people_only``,
    only the answers no model gave."""
    facts, rows, decisions = _standing(case_id)
    same = {}
    for pair, (relation, decision_id) in facts.items():
        if people_only and decisions.get(decision_id, {}).get("actor") == "model":
            continue
        sides = decisions.get(decision_id, {}).get("sides", {})
        payer = next((flow_id for flow_id in pair if sides.get(flow_id) == "payer"), None)
        payee = next((flow_id for flow_id in pair if sides.get(flow_id) == "payee"), None)
        if (relation == "same" and payer is not None and payee is not None
                and not any(rows[flow_id]["confirmed"] or not rows[flow_id]["shaped"] for flow_id in (payer, payee))):
            same[(payer, payee)] = decision_id
    return same


def _seen(case_id, same):
    """The original rows, as [digest, row], that speak against these answers and that the user has before them."""
    from . import mirror_cards
    against = set().union(*mirror_cards.rivals(case_id, list(same)).values())
    return sorted({(source[2], source[1]) for sources in _sources(case_id, against).values() for source in sources}) if against else []


def _contradicted(case_id, same):
    """The pairs (as sets) answered "same" that a record come since contradicts (mirror_cards.rivals): the user is asked
    again. A record that was there when the answer was given, or given again, does not contradict it."""
    from . import mirror_cards
    against = mirror_cards.rivals(case_id, list(same))
    if not against:
        return set()
    seen = {row["decision_id"]: {tuple(one) for one in json.loads(row["basis_json"]).get("seen", ())} for row in db.q_raw(
        "select decision_id,basis_json from mirror_decisions where case_id=? and decision_id in (select unnest(?::varchar[]))",
        [case_id, sorted(set(same.values()))])}
    sources = _sources(case_id, set().union(*against.values()))
    return {pair for pair, decision_id in ((frozenset(pair), decision_id) for pair, decision_id in same.items())
            if any(seen.get(decision_id, set()).isdisjoint((source[2], source[1]) for source in sources.get(flow_id, ()))
                   for flow_id in against.get(pair, ()))}


def judged_readings(case_id):
    """``{(record, number): (account, decision_id)}``: a "same" answer about a record written to a number no
    ledger owns (a card, a masked or scientific-notation number) and a receipt or payment on an own account
    reads that one record's number as the account (F34, F15/F12; review of b57bdd9, high 2). The number may
    be someone else's on another record: whether it is the account's everywhere is _judged_cards' question."""
    same = _same_answers(case_id)
    links = _card_links(case_id, list(same))
    if not links:
        return {}
    ids = sorted({flow_id for pair in links for flow_id in pair})
    raw = {row["id"]: row for row in db.q_raw("""select f.id,f.payer_account,f.payee_account,
            coalesce(q.account,f.payee_account) spelled_payee
        from flows f left join account_spellings q on q.case_id=f.case_id and q.raw=f.payee_account
        where f.case_id=? and f.id in (select unnest(?::bigint[]))""", [case_id, ids])}
    found = {}
    for (payer, payee), (number, account) in links.items():
        # The record written to the number, and the number as that record writes it.
        if raw[payer]["spelled_payee"] == number:
            found[(payer, raw[payer]["payee_account"])] = (account, same[(payer, payee)])
        else:
            found[(payee, raw[payee]["payer_account"])] = (account, same[(payer, payee)])
    return found


def _card_names(case_id, links):
    """``({own name: {own account}}, {pair: (name the answered record states, {names other records of the
    number state})})`` for these answered links."""
    owners = defaultdict(set)
    if not links:
        return owners, {}
    for row in db.q_raw(f"""select distinct self_account,trim(self_name) own_name from {db.case_flows(case_id)}
            where case_id=? and coalesce(trim(self_name),'')<>''""", [case_id]):
        owners[row["own_name"]].add(row["self_account"])
    ids = sorted({flow_id for pair in links for flow_id in pair})
    cards = sorted({card for card, _ in links.values()})
    spelled = """from flows f left join account_spellings p on p.case_id=f.case_id and p.raw=f.payer_account
        left join account_spellings q on q.case_id=f.case_id and q.raw=f.payee_account
        left join account_spellings s on s.case_id=f.case_id and s.raw=f.self_account"""
    rows = db.q_raw(f"""select f.id,coalesce(p.account,f.payer_account) payer,coalesce(q.account,f.payee_account) payee,
            coalesce(s.account,f.self_account) own,trim(coalesce(f.payer_name,'')) payer_name,
            trim(coalesce(f.payee_name,'')) payee_name {spelled}
        where f.case_id=? and (f.id in (select unnest(?::bigint[])) or coalesce(p.account,f.payer_account) in
            (select unnest(?::varchar[])) or coalesce(q.account,f.payee_account) in (select unnest(?::varchar[])))""",
        [case_id, ids, cards, cards])
    by_id = {row["id"]: row for row in rows}
    names = defaultdict(set)
    for row in rows:
        for side in ("payer", "payee"):
            if row[side] in cards and row["own"] != row[side] and row[side + "_name"]:
                names[row[side]].add((row["id"], row[side + "_name"]))
    stated = {}
    for (payer, payee), (card, _) in links.items():
        holder = by_id[payer] if by_id[payer]["payee"] == card else by_id[payee]
        name = holder["payee_name"] if holder["payee"] == card else holder["payer_name"]
        stated[(payer, payee)] = (name, {other for flow_id, other in names[card] if flow_id not in (payer, payee)})
    return owners, stated


def card_aliases(case_id):
    """{(card, account)} the standing answers state (``_judged_cards``)."""
    return {(row["card"], row["account"]) for row in db.q_raw(
        "select card,account from mirror_card_aliases where case_id=?", [case_id])}


def _judged_cards(case_id):
    """Store the card-to-account aliases the standing "same" answers state; True when they changed.

    A "same" answer reads its own record's number as the account
    (judged_readings). It makes the number that account's on the card's other
    records too only when (review of b57bdd9, high 2): the account is the one
    own account of the name the answered record states; no other record
    written to the number names the owner of another own account; and the
    tables tie the number to no other account (F48). The alias has the
    answer as its basis and leaves with it. A masked or scientific-notation
    number is never an alias. A model's answer states no alias: it reads only
    its own record's number (judged_readings) and never the card's other
    records, nodes or rule keys (advisor ruling of 2026-12-16)."""
    from . import account_keys
    same = _same_answers(case_id, people_only=True)
    links = {pair: link for pair, link in _card_links(case_id, list(same)).items()
             if account_keys.partial_number(link[0]) is None}
    bound = _card_bindings(case_id, {card for card, _ in links.values()})
    owners, stated = _card_names(case_id, links)
    found = sorted({(card, account, same[pair]) for pair, (card, account) in links.items()
                    if bound.get(card, {account}) == {account}
                    and owners.get(stated[pair][0]) == {account}
                    and not any(owners.get(name, set()) - {account} for name in stated[pair][1])})
    before = {(row["card"], row["account"], row["decision_id"]) for row in db.q_raw(
        "select card,account,decision_id from mirror_card_aliases where case_id=?", [case_id])}
    if before != set(found):
        db.x("delete from mirror_card_aliases where case_id=?", [case_id])
        if found:
            db.x("""insert into mirror_card_aliases(case_id,card,account,decision_id)
                    select ?,unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::varchar[])""",
                 [case_id, *map(list, zip(*found))])
    return before != set(found)


def rebuild(case_id):
    """Replace this case's pairs and pending groups inside the caller's transaction.

    Returns True when the stored pairs or group verdicts changed.
    """
    # Spellings of one number are read as one account (F15), and the card
    # aliases the user's answers state come next: they decide on which
    # relation the records of those answers now stand.
    from . import account_identity, account_keys, case_derivation, event_resolution, mirror_cards
    case_derivation.require(case_id)
    mirror_cards.clear(case_id)
    aliased = account_keys.refresh(case_id)
    # Whether an answer makes a card an account's is asked of the records as written: an alias that
    # held only because two exports were read as one ledger would unsettle that very reading, which
    # would then be read, taken up and unsettled again without end.
    with account_identity.as_written(case_id):
        judged = _judged_cards(case_id)
    if judged:
        aliased = True
        from . import own_transfers
        own_transfers.refresh(db.con(), case_id)
        # Identities read under the former aliases no longer fit the records: what was derived
        # under them is derived again with each record as written, until the case is read.
        if account_identity.readings_changed(case_id):
            event_resolution.rebuild(case_id, force_full=True)
            return True
    answers = _same_answers(case_id)
    contradicted = _contradicted(case_id, answers)
    mirror_cards.answer(case_id, [pair for pair in answers if frozenset(pair) not in contradicted])
    # The user's facts about pairs of records apply before the rules, for as
    # long as both records of a pair are present, whatever is imported or
    # withdrawn around them (a later import can make a rule applicable to
    # records the user already judged):
    # A "same" that a later record contradicts (_contradicted) is asked again.
    # "same" locks the pair as one transfer and keeps both records out of the
    # rules and of other groups; "separate" keeps the two from pairing with
    # each other under any rule, while each may still pair with other records.
    # Pairs without a fact follow the rules, or are registered for judgment.
    classes = _Classes(case_id)
    facts, rows, decisions = _onto_representatives(case_id, *_standing(case_id), classes)
    locked, judged, held, apart, same, parts = [], [], set(), set(), [], {}
    for pair, fact in sorted(facts.items(), key=lambda entry: sorted(entry[0])):
        relation = fact[0]
        if relation == "same" and pair in contradicted:
            members = [rows[flow_id] for flow_id in sorted(pair)]
        else:
            members = _applies(pair, fact, rows, decisions, classes)
        if members is None:
            continue  # the fact waits (see _applies)
        if relation == "separate":
            apart.add(pair)
            continue
        if relation == "part":
            parts[pair] = decisions[fact[1]]["lead"]
            held.update(pair)
            continue
        payers = [row for row in members if row["self_account"] == row["payer_account"]]
        payees = [row for row in members if row["self_account"] != row["payer_account"]]
        if len(payers) == 1 and len(payees) == 1:
            same.append((pair, payers, payees))
    keys = classes.stable({row["id"] for _, payers, payees in same if payers[0]["trade_time"] == payees[0]["trade_time"]
                           for row in (*payers, *payees)})
    for pair, payers, payees in same:
        dated = _precision(case_id, [*payers, *payees])
        group = _group(payers, payees, dated, keys=keys)
        held.update(pair)
        if pair in contradicted:
            locked.append({**group, "verdict": None, "facts": {**group["facts"], "answer_contradicted": True}})
            continue
        locked.append({**group, "verdict": "same"})
        # Ordered as _group orders them: the timed record, else the earlier.
        order = {row["id"]: (_unnamed(row), row["id"] in dated, row["trade_time"]) for row in (*payers, *payees)}
        judged += [("decided_same", *((classes.rep(flow_id), order[flow_id]) for flow_id in two))
                   for two in group["pairs"]]
    from . import mirror_unequal
    answered_parts, covered = mirror_unequal.answered(case_id, classes, parts)
    locked += answered_parts
    withheld = set()
    short_order, long_order = defaultdict(list), defaultdict(list)
    balance_conflicts = set()
    found = proved(case_id, frozenset(held), frozenset(apart), classes, withheld=withheld,
                   proof_order=short_order, balance_conflicts=balance_conflicts)
    serials = _Serials(case_id, _mark_reused(_rule_candidates(case_id, classes.books), classes.reused_numbers))
    decided = {classes.rep(one): classes.rep(other) for pair in (*(pair[:2] for pair in found), *(pair for pair, *_ in same))
               for one, other in (tuple(pair), tuple(pair)[::-1])}
    from . import mirror_mutual
    mutual = mirror_mutual.folds(case_id, classes, decided, classes.expand(frozenset(apart)), serials, balance_conflicts)
    classes.retired.difference_update(row["cls"] for group in mutual for pair in group for row in pair)
    found += _keeping([(mirror_mutual.rule(group),
                        *((row["cls"], _clock(row)) for row in pair)) for group in mutual for pair in group], classes)
    together = [{row["cls"] for pair in group for row in pair} for group in mutual if len(group) > 1]
    # One number, amount and second, where a book leaves the other end blank (v55).
    from . import mirror_blank_end
    answered = mirror_cards._held(case_id)
    settled = {classes.rep(flow_id) for pair in found for flow_id in pair[:2]} | held | classes.retired
    found += _keeping([(mirror_blank_end.RULE, *((row["cls"], _clock(row)) for row in pair)) for pair in mirror_blank_end.folds(
        case_id, classes, settled, classes.expand(frozenset(apart)), balance_conflicts)], classes)
    used = {flow_id for kept, folded, _ in found for flow_id in (kept, folded)}
    three, groups = _pending(case_id, used | held | classes.retired, set(), frozenset(apart), classes, serials, withheld,
                             proof_order=long_order)
    if disputed := _cross_window_conflicts(short_order, long_order) | classes.retired:
        # Put both sides back in the ordinary pending groups, still bound
        # to the user's standing decisions. Never retry the disputed folds.
        disputed = disputed.union(*(group for group in together if not disputed.isdisjoint(group)))
        together = [group for group in together if disputed.isdisjoint(group)]
        found = [pair for pair in found if disputed.isdisjoint(pair[:2])]
        # What mirror_blank_end read of a pair put back is read no longer; the user's answers stay.
        ends, standing = mirror_cards._held(case_id), {classes.rep(flow_id) for pair in found for flow_id in pair[:2]}
        if withdrawn := {key for key in ends if key not in answered and classes.rep(key[0]) not in standing}:
            mirror_cards._write(case_id, {key: end for key, end in ends.items() if key not in withdrawn})
            for cached in ("pending_rows", "pending_coverage"):
                classes.__dict__.pop(cached, None)
        three, groups = _pending(case_id, (used - disputed) | held, set(), frozenset(apart), classes,
                                 serials, withheld | disputed)
    # Last, the records no rule above folds: a card paid here, its account's own book there.
    settled = {classes.rep(flow_id) for pair in (*found, *_keeping(three, classes)) for flow_id in pair[:2]} | held
    # Of pairs folded by count alone nobody says which receipt is whose. Nor does a model's answer say so to a rule that
    # asks nobody: its records are taken, but neither count for it nor take another book's receipt out of the way.
    grouped = set().union(*together, *(pair for pair, *_ in same if decisions[facts[pair][1]]["actor"] == "model"))
    peers = {one: other for pair in (*found, *_keeping(three + judged, classes)) if pair[0] not in grouped
             for one, other in (pair[:2], pair[1::-1])}
    carded, waiting = mirror_cards.folds(case_id, classes, settled, classes.expand(frozenset(apart)), serials, balance_conflicts,
                                         {classes.rep(flow_id): number for number, group in enumerate((*groups, *locked))
                                          if group["verdict"] != "separate" for flow_id in group["members"]},
                                         peers)
    if carded or waiting:
        found += _keeping([(rule, *((row["cls"], _clock(row)) for row in pair)) for rule, pair in carded], classes)
        together += classes.sets
        settled |= {row["cls"] for _, pair in carded for row in pair}
        for cached in ("pending_rows", "pending_coverage"):
            classes.__dict__.pop(cached, None)
        asked = {classes.rep(row["id"]) for row in classes.pending_rows if row["carded"]}
        more, groups = _pending(case_id, settled, set(), frozenset(apart), classes, serials, withheld | disputed | asked)
        three += more
    # Last, records that no account ties together are asked about: no rule reads these questions.
    settled = {classes.rep(flow_id) for pair in (*found, *_keeping(three, classes)) for flow_id in pair[:2]} | held | classes.retired
    groups = _with_meetings(case_id, classes, settled, frozenset(apart), groups)
    # Of what is still open, one payment the two books write in unlike amounts, or with neither naming the other.
    groups, behind = mirror_unequal.with_leads(case_id, classes, settled, frozenset(apart), groups)
    for group in groups if classes.lonely or classes.beside else ():
        if group["verdict"] is None:
            members = set(map(classes.rep, group["members"]))
            if members <= classes.lonely:
                # Such a question leans to neither answer.
                group["score"], group["facts"]["only_amount_and_time"] = 50, True
            if len(members) == 2 and members <= classes.alike:
                group["facts"]["look_alike"] = True
            if beside := set().union(*(classes.beside.get(member, ()) for member in members)) - members:
                group["facts"]["beside"] = sorted(beside)
    _note_serials(case_id, groups, serials)
    _note_unnamed(case_id, groups, classes)
    for group in groups:
        if balance_conflicts.intersection(group["members"]):
            group["facts"]["reciprocal_balance_gaps"] = True
            group["score"] = 50
    groups += locked
    # Until judged, a possible same transfer stays as the records show it
    # (each side counts); only a "same" decision or a rule folds it (P0-3, v4).
    found += _keeping(three + judged, classes)
    del classes, serials
    sources = _sources(case_id, {member for group in groups for member in group["members"]})
    stored_groups = {(row["group_key"], row["verdict"]) for row in db.q_raw(
        "select group_key,verdict from mirror_groups where case_id=?", [case_id])}
    db.x("delete from mirror_groups where case_id=?", [case_id])
    db.x("delete from mirror_group_members where case_id=?", [case_id])
    if groups:
        rows = [(group["key"], not group["oversize"], json.dumps([str(value) for value in sorted(group["members"])]),
                 hashlib.sha256(json.dumps(sorted((flow_id, *source) for flow_id in group["members"]
                                                  for source in sorted(sources.get(flow_id, ()))),
                                           default=str).encode()).hexdigest()[:32],
                 group["oversize"], group["score"], json.dumps(group["facts"], ensure_ascii=False), group["verdict"])
                for group in groups]
        columns = [list(column) for column in zip(*rows)]
        # One statement over parallel arrays: executemany writes row by row.
        db.x("""insert into mirror_groups(case_id,group_key,stage,question,candidates,candidates_complete,
                location_json,source_revision,oversize,score_same,facts_json,policy,verdict)
                select ?,unnest(?::varchar[]),'same_pair','same_transfer','["same","separate"]',unnest(?::boolean[]),
                    unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::boolean[]),unnest(?::smallint[]),
                    unnest(?::varchar[]),?,unnest(?::varchar[])""",
             [case_id, *columns[:7], POLICY, columns[7]])
        members = [(flow_id, group["key"], group["sides"][flow_id]) for group in groups for flow_id in group["members"]]
        db.x("""insert into mirror_group_members(case_id,flow_id,group_key,side)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[])""",
             [case_id, *map(list, zip(*members))])
    changed_groups = stored_groups != {(group["key"], group["verdict"]) for group in groups}
    before = {(row["flow_id"], row["kept_id"], row["peer_id"], row["rule"]) for row in db.q_raw(
        "select flow_id,kept_id,peer_id,rule from mirror_pairs where case_id=?", [case_id])}
    after = {(folded, kept, kept, rule) for kept, folded, rule in found} | {
        (kept, kept, folded, rule) for kept, folded, rule in found}
    db.x("delete from mirror_pairs where case_id=?", [case_id])
    if found:
        values = [(folded, kept, kept, rule) for kept, folded, rule in found]
        values += [(kept, kept, folded, rule) for kept, folded, rule in found]
        db.x("""insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule)
                select ?,unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::varchar[])""",
             [case_id, *map(list, zip(*values))])
    joined = {(flow_id, group_key(group)) for group in together for flow_id in group}
    stored = {(row["flow_id"], row["group_key"]) for row in db.q_raw(
        "select flow_id,group_key from mirror_fold_groups where case_id=?", [case_id])}
    if joined != stored:
        db.x("delete from mirror_fold_groups where case_id=?", [case_id])
        if joined:
            db.x("""insert into mirror_fold_groups(case_id,flow_id,group_key)
                    select ?,unnest(?::bigint[]),unnest(?::varchar[])""", [case_id, *map(list, zip(*sorted(joined)))])
    before_covered = {tuple(row.values()) for row in db.q_raw(
        "select flow_id,unit,side,single,named from covered_payments where case_id=?", [case_id])}
    if covered != before_covered:
        db.x("delete from covered_payments where case_id=?", [case_id])
        if covered:
            db.x("""insert into covered_payments(case_id,flow_id,unit,side,single,named)
                    select ?,unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::boolean[]),unnest(?::boolean[])""",
                 [case_id, *map(list, zip(*sorted(covered)))])
    before_behind = {tuple(row.values()) for row in db.q_raw("select payer_id,payee_id from mirror_waiting where case_id=?", [case_id])}
    if behind != before_behind:
        db.x("delete from mirror_waiting where case_id=?", [case_id])
        if behind:
            db.x("insert into mirror_waiting(case_id,payer_id,payee_id) select ?,unnest(?::bigint[]),unnest(?::bigint[])",
                 [case_id, *map(list, zip(*sorted(behind)))])
    db.x("insert into mirror_state(case_id,policy) values (?,?) on conflict(case_id) do update set policy=excluded.policy",
         [case_id, POLICY])
    return before != after or changed_groups or aliased or joined != stored or covered != before_covered or behind != before_behind


def derive(case_id):
    """``rebuild`` at a start, of a case an earlier version derived; whether its counts may have changed. Whichever step
    of the start comes to the pairs first marks them as of this version: which payment a reversal of another file takes
    back is found again there, before them. The records are the same, so the identities read from them stand."""
    from . import case_reversals, event_resolution
    if not case_reversals.concerned(case_id):
        return rebuild(case_id)
    event_resolution.rebuild(case_id, force_full=True, ledgers_read=True)
    return True


def stale(case_id=None):
    """The cases (or this one) written before this policy existed."""
    return [row["case_id"] for row in db.q_raw("""select c.id case_id from cases c left join mirror_state m on m.case_id=c.id
        where coalesce(m.policy,'')<>? and (?::integer is null or c.id=?)
          and exists(select 1 from flows f where f.case_id=c.id)""", [POLICY, case_id, case_id])]


def ensure(only=None):
    """Startup (``case_derivation``): compute pairs for cases written before this policy existed; of the case ``only``
    inside its caller's transaction."""
    from . import analysis_snapshot
    if cases := stale(only):
        # One case per transaction: a startup stopped midway keeps the cases
        # already done, and the next start continues with the rest.
        for case_id in cases:
            # Like an import, this joins both complete ledgers. Keep old and
            # new projections atomic and return the interactive budget afterwards.
            budget = nullcontext() if getattr(db._transaction_state, "depth", 0) else db.memory_headroom("mirror_rebuild")
            with budget, db.import_transaction(single_thread=True):
                # Only a case whose counts may have changed gets a new revision.
                if derive(case_id):
                    analysis_snapshot.invalidate(case_id, refresh_source_index=False)
        if only is None:
            with db._lock:
                db.con().execute("checkpoint")


_ROW_SQL = """select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
        f.trade_time,f.trade_time_utc,f.summary,f.trade_no,f.balance,
        f.raw_payer_account,f.raw_payee_account,f.raw_self_account,f.payer_card,f.payee_card,f.self_card,
        f.self_source_card,f.payer_display_account,f.payee_display_account,f.self_display_account,
        case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis
    from {flows} f where f.case_id=? and f.id in (select unnest(?::bigint[]))
        and f.id between ?::bigint and ?::bigint"""


def _member_rows(case_id, flow_ids):
    # Push the bounds down to the wide flow scan. The exact set still
    # decides membership, even when unrelated rows lie between the IDs.
    ids = sorted(flow_ids)
    if not ids:
        return {}
    sql = _ROW_SQL.format(flows=db.case_flows(case_id))
    if len(ids) <= PAIR_PAGE_LIMIT:
        # Between two records far apart lies most of a large case, which does not fit the memory limit. Written out, the
        # few IDs themselves reach the scan.
        sql += f" and f.id in ({','.join(str(int(value)) for value in ids)})"
    return {row["id"]: row for row in db.q_raw(sql, [case_id, ids, ids[0], ids[-1]])}


PAIR_PAGE = 20
PAIR_PAGE_LIMIT = 64
OVERSIZE_REFUSAL = '该组记录过多，不能整组认定；请逐对认定（scope: "pair"）'


SUGGEST_LIMIT = 4096


def _by_time(row):
    return row["trade_time"], row.get("_order", ()), row["id"]


class _PairRows:
    """The case's rows a `_GroupPairs` stands on, read once for the groups of one read."""

    def __init__(self, case_id, flow_ids):
        from . import event_resolution, same_side_pairs
        self.rows = _member_rows(case_id, flow_ids)
        # Records of one time or day are ordered by their original rows, as _pending orders them.
        self.keys = same_side_pairs.stable_keys(case_id, list(self.rows))
        for key, row in self.rows.items():
            row["_order"] = self.keys.get(key, ())
        self.references = event_resolution.declared_references(case_id, list(self.rows))
        self.standing, _ = _standing_facts(case_id)


class _GroupPairs:
    """The adjacent payer/payee pairs of one stored group, produced on demand,
    so a page or one named pair costs work in the group's records, never in
    all its pairs. A pair is adjacent as in the group's own relation
    (same-basis clocks within 24 hours, else the same or an adjacent day).
    ``suggested`` marks the pairs a whole-group "same" states, worked out for
    groups of at most SUGGEST_LIMIT members; ``judged`` a standing "separate"
    fact about the pair."""

    def __init__(self, case_id, sides, unpaired=False, read=None):
        self.unpaired = unpaired
        read = read or _PairRows(case_id, sides)
        self.rows = rows = {key: read.rows[key] for key in sides if key in read.rows}
        self.keys = {key: read.keys[key] for key in rows if key in read.keys}
        self.payers = sorted((rows[key] for key, side in sides.items() if side == "payer" and key in rows), key=_by_time)
        self.payees = sorted((rows[key] for key, side in sides.items() if side == "payee" and key in rows), key=_by_time)
        self.payer_ids, self.payee_ids = {row["id"] for row in self.payers}, {row["id"] for row in self.payees}
        self.dated = _precision(case_id, [*self.payers, *self.payees]) if self.payers and self.payees else set()
        self.ranges, _ = _index(self.payees, self.dated)
        self.references = defaultdict(lambda: defaultdict(set), {key: read.references[key] for key in rows if key in read.references})
        self.orders = _order_numbers(list(rows.values()))
        self.apart = frozenset(pair for pair, (relation, _) in read.standing.items() if relation == "separate" and pair <= set(rows))
        self._suggested = None

    def suggested(self):
        """The suggested pairs as {(payer id, payee id)}."""
        if self._suggested is None:
            self._suggested = set()
            # A group with a record that may be any of several own accounts' suggests nothing (F15/F12).
            if not self.unpaired and self.payers and self.payees and len(self.payers) + len(self.payees) <= SUGGEST_LIMIT:
                group = _group(self.payers, self.payees, self.dated, self.apart, self.references, self.orders, self.keys)
                self._suggested = {(kept, folded) if kept in self.payer_ids else (folded, kept) for kept, folded in group["pairs"]
                                   if frozenset((kept, folded)) not in self.apart}
        return self._suggested

    def reach(self, payer):
        """How many payees this payer is adjacent to (the ranges never overlap)."""
        return sum(high - low for _, low, high in self.ranges(payer))

    def partners(self, payer):
        """The payees adjacent to this payer, by time."""
        return sorted((run.items[position] for run, low, high in self.ranges(payer) for position in range(low, high)),
                      key=_by_time)

    def describe(self, payer, payee, suggested=False):
        timed = payer["id"] not in self.dated and payee["id"] not in self.dated and payer["basis"] == payee["basis"]
        return {"payer": payer, "payee": payee, "suggested": suggested,
                "gap_seconds": int(abs((_clock(payer) - _clock(payee)).total_seconds())) if timed else None,
                "reference_conflict": _numbers_contradict(self.references, payer["id"], payee["id"]),
                "order_conflict": _numbers_contradict(self.orders, payer["id"], payee["id"]),
                "judged": "separate" if frozenset((payer["id"], payee["id"])) in self.apart else None}

    def find(self, payer_id, payee_id):
        """One pair described, or None when the two are not an adjacent
        payer and payee of this group."""
        if payer_id not in self.payer_ids or payee_id not in self.payee_ids:
            return None
        payer, payee = self.rows[payer_id], self.rows[payee_id]
        return self.describe(payer, payee) if _adjacent(payer, payee, self.dated) else None

    def page(self, anchor, offset, limit):
        """(total, the described pairs from ``offset``): pairs holding the
        anchor first, then the suggested pairs, then the rest by time."""
        suggested = self.suggested()
        order = lambda pair: (*_by_time(pair[0]), *_by_time(pair[1]))
        held = self.rows.get(anchor)
        paying, receiving = anchor in self.payer_ids, anchor in self.payee_ids
        first = []
        if paying:
            first = [(held, payee) for payee in self.partners(held)]
        elif receiving:
            first = [(payer, held) for payer in self.payers if _adjacent(payer, held, self.dated)]
        first.sort(key=lambda pair: ((pair[0]["id"], pair[1]["id"]) not in suggested, *order(pair)))
        second = sorted(((self.rows[payer], self.rows[payee]) for payer, payee in suggested if anchor not in (payer, payee)),
                        key=order)
        listed = [*first, *second]
        page, skip, total = listed[offset:offset + limit], max(0, offset - len(listed)), len(listed)
        named = dict(suggested)
        for payer in self.payers:
            if paying and payer["id"] == anchor:
                continue  # all its pairs come first
            # This payer's pairs listed before the rest: with the anchor, or suggested.
            before = {key for key in (named.get(payer["id"]), anchor if receiving and _adjacent(payer, held, self.dated)
                                      else None) if key is not None}
            count = self.reach(payer) - len(before)
            total += count
            if len(page) == limit or skip >= count:
                skip -= min(skip, count)
                continue
            rest = [payee for payee in self.partners(payer) if payee["id"] not in before]
            page += [(payer, payee) for payee in rest[skip:skip + limit - len(page)]]
            skip = 0
        return total, [self.describe(payer, payee, (payer["id"], payee["id"]) in suggested) for payer, payee in page]


def _group_pairs(case_id, group_key):
    """The pairs of one stored group (see _GroupPairs), or None when no such
    group is stored."""
    sides = {int(row["flow_id"]): row["side"] for row in db.q_raw(
        "select flow_id,side from mirror_group_members where case_id=? and group_key=?", [case_id, group_key])}
    if not sides:
        return None
    facts = db.q_raw("select facts_json from mirror_groups where case_id=? and group_key=?", [case_id, group_key])
    unpaired = bool(facts and json.loads(facts[0]["facts_json"] or "{}").get("ambiguous_accounts"))
    return _GroupPairs(case_id, sides, unpaired)


def _pair_sources(case_id, flow_ids):
    """Each record's original file, sheet and physical row, from the source
    the trace review opens first. A single uploaded table is named by its
    upload; a member of an uploaded folder or archive by its own path."""
    if not flow_ids:
        return {}
    # Restrict the links before joining the wide record journal, and keep the journal on the left: an
    # import joins as written and holds the right side in memory, here every record's details in the database.
    return {row["flow_id"]: {"source_file": row["filename"] if row["member_path"] in ("", "table.csv") else row["member_path"],
                             "source_sheet": row["sheet"] or None, "source_row": int(row["source_row"])}
            for row in db.q_raw("""with focus as materialized (
                    select case_id,flow_id,source_id,source_row from flow_sources
                    where case_id=? and flow_id in (select unnest(?::bigint[]))
                )
                select fs.flow_id,s.filename,r.member_path,r.source_row,
                    json_extract_string(r.details_json,'$.sheet') sheet
                from import_records r
                join focus fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
                join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
                left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
                where r.disposition<>'removed'
                qualify row_number() over (partition by fs.flow_id order by
                    (session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no)=1""",
                [case_id, sorted(flow_ids)])}


def _pair_row(row, source=None):
    """One original record of a listed pair, with what tells it from its
    neighbours: its own ledger's serial, balance and original line (second
    recheck, item 6). Missing ones are null; money stays a decimal string."""
    source = source or {}
    return {"id": str(row["id"]), "trade_time": row["trade_time"].isoformat(sep=" ") if row["trade_time"] else None,
            "amount": format(row["amount"], ".2f"), "currency": row["currency"], "summary": row["summary"] or "",
            "trade_no": row["trade_no"] or None, "balance": None if row["balance"] is None else format(row["balance"], ".2f"),
            "source_file": source.get("source_file"), "source_sheet": source.get("source_sheet"),
            "source_row": source.get("source_row")}


def pair_page(case_id, group_key, offset=0, limit=PAIR_PAGE, anchor=None):
    """One page of a pending group's candidate pairs, for naming one pair.

    Pairs holding the anchor record come first, then the suggested pairs, then
    the rest by time. Raises 409 ``mirror_group_changed`` when the group is
    no longer stored."""
    from .services.cases import ServiceError
    found = _group_pairs(case_id, group_key)
    if found is None:
        raise ServiceError(409, "mirror_group_changed", "同笔分组已变化，请重新打开追踪核对")
    anchor = None if anchor is None else int(anchor)
    limit = max(1, min(int(limit), PAIR_PAGE_LIMIT))
    total, page = found.page(anchor, offset, limit)
    sources = _pair_sources(case_id, {item[side]["id"] for item in page for side in ("payer", "payee")})
    return {"group_key": group_key, "anchor": None if anchor is None else str(anchor),
            "total": total, "offset": offset, "limit": limit,
            "items": [{**item, **{side: _pair_row(item[side], sources.get(item[side]["id"])) for side in ("payer", "payee")}}
                      for item in page]}


def decide(case_id, group, member_ids, verdict, expected_revision, *, actor="user", scope="group", model_proof=None, shown=None):
    """Record one same-pair decision (append-only) and refresh the folds.

    Only an internal verified proposal may specify a model actor. A stale
    analysis revision, a changed group or an oversized group is refused (409),
    so a repeated click applies once.

    ``scope="pair"`` names one payer and one payee record of the group, any
    adjacent pair the user chooses (open PR review 7): the verdict is stated
    about that pair only. It works for oversized groups too, so each request
    stays within the request's member limit. ``scope="couple"``: what is said of the group is said of every open question
    of the same two books, each answered on its own in one step, or taken back so (_checked_couple). ``scope="look_alikes"``: none of
    the pairs in the list of the case (mirror_couples.look_alikes) is one transfer; ``shown`` names the list the user saw, and
    another one is refused (409, ``mirror_look_alikes_changed``). A whole-group answer is refused
    (409, ``mirror_pair_scope_required``) for an oversized group, and "same"
    also when the suggested pairs do not pair every member.

    "open" takes a standing answer back: the records are read as if it had never been given.
    """
    from fastapi import HTTPException
    from . import analysis_snapshot, mirror_couples
    # Refusals the modal explains (or that point to a pair answer) are
    # service errors: v1 passes their code and message through, while it
    # rewrites an HTTP 409 detail into a generic message.
    from .services import tracing
    from .services.cases import ServiceError
    if verdict not in {"same", "separate", "open"}:
        raise HTTPException(422, "认定只能是同一笔、两笔或撤回")
    if actor == "model" and verdict != "same":
        # That two rows are two payments is never a model's to write: both count already, and the question stays the user's.
        raise ValueError("a model may only settle a pair as one transfer")
    if scope not in {"group", "pair", "couple", "look_alikes"} or scope in {"couple", "look_alikes"} and actor != "user":
        raise HTTPException(422, "认定范围只能是整组、一对、两本账或全案同额流水")
    if scope == "look_alikes" and verdict == "same":
        raise HTTPException(422, "全案同额流水只能一并认定为两笔，或撤回")
    named = {int(value) for value in member_ids}
    if scope == "pair" and (len(named) != 2 or len(member_ids) != 2):
        raise ServiceError(422, "mirror_pair_sides", "逐对认定须恰好指定付款、收款各一条记录")
    with db.case_headroom("pair_decision", case_id), tracing.following(case_id), db._lock, db.case_transaction(case_id):
        if scope == "look_alikes" and verdict == "separate":
            mirror_couples.unchanged(case_id, shown)
        if analysis_snapshot.revision(case_id) != expected_revision:
            raise ServiceError(409, "analysis_revision_stale", "分析已更新，请重新打开追踪核对后再认定")
        checked = (_checked_couple(case_id, group, named, verdict, scope == "look_alikes") if scope in {"couple", "look_alikes"} else
                   _checked(case_id, group, named, verdict, actor, scope, model_proof))
        answered = answered_cards(case_id)
        decision_id = _store(case_id, checked)[0]
        revision = _apply_answers(case_id, answered)
    return {"decision_id": decision_id, "group_key": group, "verdict": verdict, "analysis_revision": revision}


def decide_pairs(case_id, decisions, expected_revision, receipts=None, *, to_the_end=False):
    """Write several proved model decisions, each "same" for one or more pairs, with one calculation of the case.

    ``decisions``: functions of no argument, called in turn inside the transaction, so that each looks at its originals and
    the case again. Each returns ``([(payment, receipt)], proof)``, or None where it no longer holds. ``proof``: as
    ``decide`` takes ``model_proof``; each pair's own group is put in as ``group_key``. A decision is written with all of
    its pairs or with none. One that does not hold, that ``decide`` would refuse, or that names a record of an earlier one,
    is left open, and the others are written. All of them are checked against the case as it was before the first, and any
    may be taken back alone. Returns ``{"written": [the IDs of each one's decisions, or None], "analysis_revision"}``.

    ``receipts``: called once with that result, after the calculation and before the commit, to record it with the
    decisions or not at all; what it raises undoes everything. It changes no pair. "Written" says that a decision is stored;
    whether its pairs stand as the same is read there. An error a decision function raises undoes everything as well.

    Background work: a write of the user's that waits meanwhile ends it before its commit (``foreground.GaveWay``), and
    nothing is written. ``to_the_end``: it does not give way, for a caller that did so again and again
    (``upgrade_reread.RETRY_AFTER``) and starts while nobody writes. Not called inside a transaction: a large case is calculated under the headroom borrowed here."""
    import threading
    from . import analysis_snapshot, foreground
    from .services import tracing, upgrade_reread
    from .services.cases import ServiceError
    if getattr(db._transaction_state, "depth", 0):
        raise RuntimeError("several decisions are written in a transaction of their own")
    written, taken, gives_way = [], set(), upgrade_reread._GivesWay(None if to_the_end else threading.Event())
    with (db.case_headroom("pair_decision", case_id), tracing.following(case_id), db._lock,
          db.case_transaction(case_id) as connection, gives_way.writing(connection)):
        if analysis_snapshot.revision(case_id) != expected_revision:
            raise ServiceError(409, "analysis_revision_stale", "分析已更新，请重新打开追踪核对后再认定")
        answered, stored = answered_cards(case_id), []
        for decision in decisions:
            written.append(None)
            if (found := decision()) is None:
                continue
            pairs, proof = [tuple(map(int, pair)) for pair in found[0]], found[1]
            ids = {flow_id for pair in pairs for flow_id in pair}
            groups = _groups_of(case_id, pairs)
            if not pairs or len(ids) != 2 * len(pairs) or ids & taken or groups.keys() != set(pairs):
                continue
            try:
                stored.append((len(written) - 1, [
                    _checked(case_id, groups[pair], set(pair), "same", "model", "pair", {**proof, "group_key": groups[pair]})
                    for pair in pairs]))
            except ServiceError:
                continue
            taken |= ids
        # Stored only when all are checked: a proof is good for the decisions it was made beside (_model_revision).
        for at, checked in stored:
            written[at] = [decision_id for one in checked for decision_id in _store(case_id, one)]
        result = {"written": written, "analysis_revision": _apply_answers(case_id, answered) if stored else expected_revision}
        if receipts is not None:
            receipts(result)
        if not to_the_end and foreground.kept_waiting(0):  # also one that came too late to interrupt the calculation
            raise foreground.GaveWay()
    return result


def _groups_of(case_id, pairs):
    """{(payment, receipt): the key of the group the case asks about them in}, of the pairs it asks about in exactly one."""
    rows = db.q_raw("""select a.flow_id payer,b.flow_id payee,min(a.group_key) group_key from mirror_group_members a
            join mirror_group_members b on b.case_id=a.case_id and b.group_key=a.group_key
            join (select unnest(?::bigint[]) payer,unnest(?::bigint[]) payee) p on p.payer=a.flow_id and p.payee=b.flow_id
        where a.case_id=? group by all having count(*)=1""", [*map(list, zip(*pairs)), case_id]) if pairs else []
    return {(int(row["payer"]), int(row["payee"])): row["group_key"] for row in rows}


def _checked(case_id, group, named, verdict, actor, scope, model_proof):
    """What an answer states, checked against the case as it stands, inside the caller's transaction. Refused, it raises
    and nothing is stored (``_store``)."""
    from . import mirror_cards
    from .services.cases import ServiceError
    changed = ServiceError(409, "mirror_group_changed", "同笔分组已变化，请重新打开追踪核对")
    rows = db.q_raw("select oversize,score_same,facts_json from mirror_groups where case_id=? and group_key=?",
                    [case_id, group])
    members = {int(row["flow_id"]): row["side"] for row in db.q_raw(
        "select flow_id,side from mirror_group_members where case_id=? and group_key=?", [case_id, group])}
    if not rows:
        # A pair the rules folded is answered like a group of these two
        # records (second recheck, item 2), whichever scope names it.
        # So is a pair the user answered before that no stored group holds.
        rule = next((item for item in (*rule_groups(case_id, named), *fact_groups(case_id, named))
                     if item["group_key"] == group), None)
        if rule is None or set(map(int, rule["member_ids"])) != named:
            raise changed
        rows = [{"oversize": False, "score_same": rule["score_same"], "facts_json": json.dumps(rule["facts"])}]
        members = {int(flow_id): side for side in ("payer", "payee") for flow_id in rule[side + "_ids"]}
        scope = "group"
        if verdict == "same" and rule["facts"].get("rule") == GROUP_RULE:
            raise ServiceError(409, "mirror_pair_already_judged", "这一组已按笔数认定为同一批，不需要再指明哪笔对哪笔")
    if scope == "group" and rows[0]["oversize"]:
        # The stored group is over the member limit: never answered whole.
        raise ServiceError(409, "mirror_pair_scope_required", OVERSIZE_REFUSAL)
    if set(members) != named if scope == "group" else not named <= set(members):
        raise changed
    facts = json.loads(rows[0]["facts_json"])
    standing, _ = _standing_facts(case_id)
    opens, kept = [], []
    unlike = facts["lead"] if (facts.get("lead") or {}).get("payer") else None
    if unlike:
        _check_unlike(unlike, members, verdict, actor, scope, any(
            relation == "part" and pair <= members.keys() for pair, (relation, _) in standing.items()))
    if verdict == "open":
        opens, kept = _taken_back(case_id, named, members)
        if not opens:
            raise ServiceError(409, "mirror_pair_not_judged", "这里没有可以撤回的认定")
    if scope == "pair":
        if {members[flow_id] for flow_id in named} != {"payer", "payee"}:
            raise ServiceError(409, "mirror_pair_sides", "逐对认定须指定付款、收款各一条记录")
        payer, payee = sorted(named, key=lambda flow_id: members[flow_id] != "payer")
        found = _group_pairs(case_id, group)
        pair = found and found.find(payer, payee)
        if unlike and pair is None:
            pair = {"reference_conflict": False, "order_conflict": False, "gap_seconds": None, **{
                side: row for side, flow_id in (("payer", payer), ("payee", payee)) for row in _present(case_id, {flow_id}).values()}}
        if unlike and verdict == "same":
            unlike = facts["lead"] = _pair_lead(unlike, pair["payer"], pair["payee"])
        if pair is None:
            raise ServiceError(409, "mirror_pair_not_adjacent", "这两条记录不在同一候选范围内（时间相隔过远），不能认定为一对")
        if {"part": "same"}.get(said := standing.get(frozenset(named), ("", ""))[0], said) == verdict and not facts.get("answer_contradicted"):
            raise ServiceError(409, "mirror_pair_already_judged",
                               "这一对已有相同认定" if verdict == "separate" else "这一对已认定为同一笔")
        stated = [[payer, payee]]
        # The basis keeps the group's flags and this pair's gap and dates.
        facts = {**{key: value for key, value in facts.items() if key not in {"pairs", "pair_count", "least_count",
                                                                               "separate_count"}},
                 "named_pair": True, "reference_conflict": pair["reference_conflict"],
                 "order_conflict": pair["order_conflict"],
                 "pairs": [{"gap_seconds": pair["gap_seconds"],
                            "dates": sorted({pair["payer"]["trade_time"].date().isoformat(),
                                             pair["payee"]["trade_time"].date().isoformat()})}]}
    else:
        pair_hint = '请逐对认定（scope: "pair"）'
        # "Separate" is one statement about every payer/payee pair of the
        # group. "Same" states exactly the pairs the user was shown as one
        # transfer, each recorded on its own so it stands or lapses with its
        # two records. It is accepted only when those pairs pair every
        # member: otherwise the suggestion, not the user, would choose
        # which record is the counterpart (open PR review 7).
        stated = ([sorted(members)] if verdict != "same" or unlike else
                  [[int(pair["kept"]), int(pair["folded"])] for pair in facts.get("pairs", ())])
        if any(flow_id not in members for pair in stated for flow_id in pair):
            raise changed
        if not stated:
            raise ServiceError(409, "mirror_pair_scope_required",
                               f"{'这些记录可能对应几条' if facts.get('unnamed') or facts.get('met') else '号码可能对应多个本方账户'}，没有可按同一批合并的配对；{pair_hint}"
                               if facts.get("ambiguous_accounts") else
                               f"两侧参考号同域不同号，没有可按同一批合并的配对；可认定各自独立，或{pair_hint}"
                               if facts.get("reference_conflict") else
                               f"这些记录此前已逐对认定为不是同一笔，没有可按同一批合并的配对；如需改答，{pair_hint}")
        if verdict == "same" and not unlike and {flow_id for pair in stated for flow_id in pair} != set(members):
            raise ServiceError(409, "mirror_pair_scope_required",
                               f"建议配对不能配齐全部成员（两侧条数不同或有记录配不上），不能整组认定为同一批；{pair_hint}")
        # Record IDs are renumbered across case packages; keep only facts.
        facts["pairs"] = [{"gap_seconds": pair["gap_seconds"], "dates": pair["dates"]} for pair in facts.get("pairs", ())]
    if verdict == "open":
        # One row for each answer taken back: ``supersedes`` names one.
        stated = [sorted(sides) for sides, _ in opens]
        members = {flow_id: side for sides, _ in opens for flow_id, side in sides.items()}
    if verdict == "same" and not unlike:
        # A number the tables tie to another account, or to several, is a binding (F48): the
        # answer cannot make it this account's.
        oriented_all = oriented = [tuple(sorted(pair, key=lambda flow_id: members[flow_id] != "payer")) for pair in stated]
        # Where the tables tie the card to this account as well, the answer reads this one record (mirror_cards).
        tied = {(row["flow_id"], row["peer_id"]) for row in db.q_raw(
            "select flow_id,peer_id from mirror_card_doubts where case_id=?", [case_id])}
        # So it does where a later record only asks for the answer again.
        oriented = [] if facts.get("answer_contradicted") else [pair for pair in oriented if not tied & {pair, pair[::-1]}]
        if facts.get("answer_contradicted") and mirror_cards.refused(case_id, oriented_all):
            raise ServiceError(409, "mirror_card_bound", "其中一行写的号码现在是案内另一本账自己的账号，不能再认定为同一笔；请答“两笔”")
        disputed = _disputed_cards(case_id, _answered_numbers(case_id, oriented))
        links = {*_card_links(case_id, oriented).values(), *disputed}
        bound = _card_bindings(case_id, {card for card, _ in links})
        # Where only a holder's name speaks against the register's card, the user may say it is the account's.
        if any(bound.get(card, {account}) - ({card} if actor == "user" and (card, account) in disputed else set()) != {account}
               for card, account in links):
            raise ServiceError(409, "mirror_card_bound", "这张卡号已对应其他账户（一卡绑定多个账户），不能凭户名认定为同一笔")
    sources = _sources(case_id, {flow_id for pair in stated for flow_id in pair})
    basis = {"facts": facts, "score_same": rows[0]["score_same"]}
    if verdict == "same" and not unlike:
        basis["seen"] = _seen(case_id, oriented_all)
    if actor == "model":
        if (not model_proof or scope != "pair" or verdict != "same"
                or frozenset(named) in standing or model_proof["revision"] != _model_revision(case_id)
                or _user_paired(case_id, named) or reopened(case_id, [named])):
            raise changed
        basis["model_proof"] = model_proof
    elif verdict == "open":
        _pause_taken_back(case_id, named, [key for _, key in opens])
    else:
        _pause_overturned(case_id, stated, verdict)
    recorded = _decisions(case_id, absent=True) if verdict != "open" else {}
    supersedes = [key for _, key in opens]
    for stated_members in stated if verdict != "open" else ():
        replaced = next((fact[1] for pair, fact in sorted(standing.items(), key=lambda entry: sorted(entry[0]))
                         if pair <= set(stated_members)), None)
        if replaced is None:
            # An answer set aside with its ground is replaced all the same.
            replaced = max(((item["seq"], key) for key, item in recorded.items()
                            if item["actor"] == "model" and item["sides"].keys() == set(stated_members)), default=(0, None))[1]
        supersedes.append(replaced)
    return {"verdict": verdict, "actor": actor, "score_same": rows[0]["score_same"], "basis": json.dumps(basis, ensure_ascii=False),
            "stated": [(ids, {flow_id: members[flow_id] for flow_id in ids}, old) for ids, old in zip(stated, supersedes)],
            "sources": sources, "kept": kept}


def _checked_couple(case_id, group, named, verdict, whole_case=False):
    """What one answer about two books, or about the list of the ``whole_case``, states: the same of each of their open questions, as ``_checked`` has it for one of them.
    "Same" leaves out a question whose suggested pairs do not take in every record, and one ``_checked`` would refuse: they stay
    open. "Open" takes back whatever still stands of the step that answered these records."""
    from uuid import uuid4
    from . import mirror_cards, mirror_couples
    from .services.cases import ServiceError
    if verdict == "open":
        members = mirror_couples.answered(case_id, named)
        opens, kept = _taken_back(case_id, set(members), members) if members else ([], [])
        if not opens:
            raise ServiceError(409, "mirror_pair_not_judged", "这里没有可以撤回的认定")
        stated = [sorted(sides) for sides, _ in opens]
        return {"verdict": verdict, "actor": "user", "score_same": 0, "basis": json.dumps({"facts": {}, "score_same": 0}),
                "stated": [(ids, {flow_id: sides[flow_id] for flow_id in ids}, key) for ids, (sides, key) in zip(stated, opens)],
                "sources": _sources(case_id, {flow_id for ids in stated for flow_id in ids}), "kept": kept}
    asked = mirror_couples.look_alikes(case_id) if whole_case else mirror_couples.questions(case_id, {group}).get(group, [])
    if named != next((set(one["sides"]) for one in asked if one["key"] == group), None):
        raise ServiceError(409, "mirror_group_changed", "同笔分组已变化，请重新打开追踪核对")
    chosen = [(one, [sorted(one["sides"])] if verdict == "separate" else
               [tuple(sorted((int(pair["kept"]), int(pair["folded"])), key=lambda flow_id: one["sides"][flow_id] != "payer")) for pair in one["facts"]["pairs"]])
              for one in asked if not one["oversize"] and (verdict == "separate" or mirror_couples.even(one["facts"]) and not one["facts"].get("answer_contradicted"))]
    against = {}
    if verdict == "same":
        pairs = [pair for _, stated in chosen for pair in stated]
        tied = {(row["flow_id"], row["peer_id"]) for row in db.q_raw("select flow_id,peer_id from mirror_card_doubts where case_id=?", [case_id])}
        links = _card_links(case_id, [pair for pair in pairs if not tied & {pair, pair[::-1]}])
        disputed = _disputed_cards(case_id, _answered_numbers(case_id, list(links)))
        bound = _card_bindings(case_id, {card for card, _ in links.values()})
        refused = {pair for pair, (card, account) in links.items()
                   if bound.get(card, {account}) - ({card} if (card, account) in disputed else set()) != {account}}
        chosen = [(one, stated) for one, stated in chosen if refused.isdisjoint(stated)]
        against = mirror_cards.rivals(case_id, [pair for _, stated in chosen for pair in stated])
    if not chosen:
        raise ServiceError(409, "mirror_pair_scope_required", "这两本账之间没有可以一并认定的配对，请逐笔认定")
    step, every = (mirror_couples._LIST if whole_case else "") + uuid4().hex, [ids for _, stated in chosen for ids in stated]
    sources = _sources(case_id, {flow_id for ids in every for flow_id in ids}.union(*against.values()))
    _pause_overturned(case_id, every, verdict)
    beside = defaultdict(dict)  # {record: {pair: decision}} of what stands already
    for pair, (_, key) in _standing_facts(case_id)[0].items():
        for flow_id in pair:
            beside[flow_id][pair] = key
    recorded = {frozenset(item["sides"]): key for key, item in sorted(_decisions(case_id, absent=True).items(), key=lambda entry: entry[1]["seq"])
                if item["actor"] == "model"}
    stated, basis = [], []
    for one, groups in chosen:
        facts = {**one["facts"], "pairs": [{"gap_seconds": pair["gap_seconds"], "dates": pair["dates"]} for pair in one["facts"]["pairs"]]}
        for ids in groups:
            standing = sorted((sorted(pair), key) for flow_id in ids for pair, key in beside[flow_id].items() if pair <= set(ids))
            stated.append((list(ids), {flow_id: one["sides"][flow_id] for flow_id in ids}, standing[0][1] if standing else recorded.get(frozenset(ids))))
            seen = {(source[2], source[1]) for flow_id in against.get(frozenset(ids), ()) for source in sources.get(flow_id, ())}
            basis.append((one["score"], json.dumps({"facts": facts, "score_same": one["score"], "couple": step, **({"seen": sorted(seen)} if verdict == "same" else {})},
                                                   ensure_ascii=False)))
    return {"verdict": verdict, "actor": "user", "each": basis, "stated": stated, "sources": sources, "kept": []}


def _check_unlike(lead, members, verdict, actor, scope, answered):
    """Refuse an answer on one payment written in unlike amounts whose sums would not say what counts."""
    from . import mirror_unequal
    from .services.cases import ServiceError
    if actor == "model":
        raise ServiceError(409, "mirror_unequal_amounts", "两侧金额不同，只能由用户认定")
    one_to_one = lead["kind"] in mirror_unequal.ONE_TO_ONE
    if scope == "pair" and len(members) > 2 and (answered or verdict == "same" and not one_to_one):
        raise ServiceError(409, "mirror_unequal_whole", "这一组是一笔付款对多条收款，请整组认定")
    if verdict != "same" or scope == "pair":
        return
    if one_to_one and len(members) > 2:
        raise ServiceError(409, "mirror_pair_scope_required", '这一组有几种可能的对应，不能整组认定为同一笔；请逐对认定（scope: "pair"）')
    counts = [sum(side == way for side in members.values()) for way in ("payer", "payee")]
    paid, received = ({item["currency"]: Decimal(item["amount"]) for item in lead[way]} for way in ("payer", "payee"))
    if min(counts) != 1 or paid.keys() == received.keys() and (
            counts[0] == 1 and any(received[key] > paid[key] for key in paid) or counts[1] == 1 < counts[0] and any(paid[key] > received[key] for key in paid)):
        raise ServiceError(409, "mirror_unequal_amounts", "几条记录的金额合不成一笔，不能整组认定为同一笔；如核实为各自独立，可答“两笔”")


def _pair_lead(lead, payer, payee):
    """What the answer on one pair of such a group says of these two records alone."""
    from .services.cases import ServiceError
    if payer["currency"] == payee["currency"] and payer["amount"] < payee["amount"] or (
            (payer["currency"] != payee["currency"]) != (lead["kind"] == "exchange")):
        raise ServiceError(409, "mirror_unequal_amounts", "这两条记录的金额合不成一笔，不能认定为同一笔")
    return {**lead, **{side: [{"currency": row["currency"], "amount": format(row["amount"], ".2f")}]
                       for side, row in (("payer", payer), ("payee", payee))}}


def _store(case_id, answer):
    """Append what ``_checked`` found an answer to state; the IDs of its decisions."""
    from datetime import datetime, timezone
    from uuid import uuid4
    seq = db.q_raw("select coalesce(max(seq),0)+1 n from mirror_decisions where case_id=?", [case_id])[0]["n"]
    now, decision_ids = datetime.now(timezone.utc).replace(tzinfo=None), []
    for offset, (stated, sides, replaced) in enumerate(answer["stated"]):
        decision_ids.append(uuid4().hex)
        score, basis = answer["each"][offset] if "each" in answer else (answer["score_same"], answer["basis"])
        db.x("""insert into mirror_decisions(case_id,decision_id,seq,verdict,actor,score_same,basis_json,policy,
                created_at_utc,supersedes) values (?,?,?,?,?,?,?,?,?,?)""",
             [case_id, decision_ids[-1], seq + offset, answer["verdict"], answer["actor"], score, basis,
              POLICY, now, replaced])
        db.executemany("""insert into mirror_decision_members(case_id,decision_id,flow_id,side,source_id,source_row,
                sha256,parser_version) values (?,?,?,?,?,?,?,?)""",
            [(case_id, decision_ids[-1], flow_id, sides[flow_id], *source)
             for flow_id in stated for source in (sorted(answer["sources"].get(flow_id, ())) or [("", 0, "", "")])])
    # What stands beside an answer taken back is stated again, each pair on its own (``_taken_back``).
    origins = _sources(case_id, {flow_id for pair, _, _ in answer["kept"] for flow_id in pair}) if answer["kept"] else {}
    for offset, (pair, (_, replaced), sides) in enumerate(answer["kept"], seq + len(decision_ids)):
        again = uuid4().hex
        db.x("""insert into mirror_decisions(case_id,decision_id,seq,verdict,actor,score_same,basis_json,policy,
                created_at_utc,supersedes) select case_id,?,?,verdict,actor,score_same,basis_json,policy,?,?
                from mirror_decisions where case_id=? and decision_id=?""",
             [again, offset, now, replaced, case_id, replaced])
        db.executemany("""insert into mirror_decision_members(case_id,decision_id,flow_id,side,source_id,source_row,
                sha256,parser_version) values (?,?,?,?,?,?,?,?)""",
            [(case_id, again, flow_id, sides[flow_id], *source)
             for flow_id in sorted(pair) for source in (sorted(origins.get(flow_id, ())) or [("", 0, "", "")])])
    return decision_ids


def _apply_answers(case_id, answered):
    """Calculate the case once with the answers stored since ``answered`` (``answered_cards``) was read; its new revision."""
    from . import account_keys, analysis_snapshot
    aliases = card_aliases(case_id)
    changed_cards = {tuple(map(account_keys.full_number, pair)) for pair in answered_cards(case_id) ^ answered}
    if any(account in bound for card, account in changed_cards
           for bound in [_card_bindings(case_id, {card}).get(card, ())]):
        # Whose card it is follows from the answer (evidence_resolution._Disputes), for every record of the card.
        from . import event_resolution, evidence_resolution
        evidence_resolution.rebuild(case_id)
        event_resolution.rebuild(case_id, force_full=True)
    else:
        rebuild(case_id)
    if card_aliases(case_id) != aliases:
        from . import case_reversals, event_resolution
        if case_reversals.concerned(case_id):
            # The card's rows now stand in another own ledger, where a reversal looks for its original.
            event_resolution.rebuild(case_id)
    analysis_snapshot.invalidate(case_id, refresh_source_index=False)
    return analysis_snapshot.revision(case_id)


def _user_paired(case_id, named):
    """Whether the user's last word on one of these records is that it is one transfer with some record, there
    now or not. The answer may be waiting (see _applies) or its other record withdrawn: it is still the
    user's, and a model never takes its record for another pair."""
    decisions = {key: item for key, item in _decisions(case_id, absent=True).items() if item["actor"] == "user"}
    rows = _present(case_id, {flow_id for item in decisions.values() for flow_id in item["sides"] if flow_id > 0})
    if any(relation in _ONE and pair & named for pair, (relation, _) in pair_facts(case_id, decisions, rows).items()):
        return True
    # An old answer over several records names its pairs only while all are there: without them, all count.
    return any(item["verdict"] == "same" and len(item["sides"]) > 2 and named & item["sides"].keys()
               and any(flow_id not in rows for flow_id in item["sides"]) for item in decisions.values())


def _pause_overturned(case_id, stated, verdict):
    """The user contradicts assessed conclusions: each one's unit writes nothing more on this computer.

    Read from every recorded model answer, one an import has since set aside included: it was wrong all the
    same. "Separate" contradicts the pair it names, "same" every other pair of its two records."""
    from .services.decisions import calibration

    rows = db.q_raw("""select decision_id,json_extract_string(try_cast(basis_json as json),'$.model_proof.unit') unit
        from mirror_decisions where case_id=? and actor='model'""", [case_id])
    answered = _decisions(case_id, absent=True) if any(row["unit"] for row in rows) else {}
    for row in rows:
        # A record imported again is the same original row under another id.
        pair = set(answered.get(row["decision_id"], {"sides": ()})["sides"])
        if pair and row["unit"] and any(pair <= set(ids) if verdict == "separate" else pair & set(ids) and pair != set(ids)
                               for ids in stated):
            calibration.pause(row["unit"])


def _pause_taken_back(case_id, named, taken):
    """The same where the user takes a standing answer back that a model gave on the pair they opened. The user's own
    answer, and one that goes with it, says nothing against a unit."""
    from .services.decisions import calibration

    answered, classes = _decisions(case_id, absent=True), _Classes(case_id)
    prints = {copy for flow_id in named for copy in classes.of(flow_id)}
    for row in db.q_raw("""select decision_id,json_extract_string(try_cast(basis_json as json),'$.model_proof.unit') unit
            from mirror_decisions where case_id=? and actor='model' and decision_id in (select unnest(?::varchar[]))""",
                        [case_id, taken]):
        if row["unit"] and answered[row["decision_id"]]["sides"].keys() <= prints:
            calibration.pause(row["unit"])


OPEN_PAIR_LIMIT = 4096


def _open_pairs(payers, payees, apart, dated):
    """Adjacent payer/payee pairs among these rows that no standing fact
    answers, as sorted (payer, payee) ids, at most OPEN_PAIR_LIMIT + 1."""
    if len(payers) * len(payees) <= GROUP_LIMIT:
        # Few shown records (the usual one and one): read each pair directly.
        return sorted((payer["id"], payee["id"]) for payer in payers for payee in payees
                      if not (apart and frozenset((payer["id"], payee["id"])) in apart) and _adjacent(payer, payee, dated))
    ranges, _ = _index(payees, dated)
    found = set()
    for payer in sorted(payers, key=lambda row: row["id"]):
        for run, low, high in ranges(payer):
            for position in range(low, high):
                pair = (payer["id"], run.items[position]["id"])
                if frozenset(pair) not in apart:
                    found.add(pair)
                    if len(found) > OPEN_PAIR_LIMIT:
                        return sorted(found)
    return sorted(found)


def pending_on_canvas(case_id, canvas_id, *, flow_ids=None):
    """Undecided groups with an open pair between members shown on this canvas.

    A pair is open while its payer and payee are adjacent in the group's
    relation and no standing fact answers it (second recheck, item 4): a
    group whose shown pairs the user already told apart is not undecided
    there, though a pair with a record kept off the canvas still is. Each
    group lists those ``open_pairs`` (payer, payee) for the canvas to mark
    the edges holding one, or None past OPEN_PAIR_LIMIT (the canvas then
    marks an edge showing both sides). Oversized groups are listed too,
    marked ``oversize``: they are never answered as a whole, but each of
    their pairs can be named (open PR review 7). With ``flow_ids`` (the
    records an export shows) both records of an open pair must also be
    among those records."""
    shown = None if flow_ids is None else sorted({int(value) for value in flow_ids})
    # One read of the groups with their shown members' clocks, one of the
    # date-only records and one of the standing facts, however many groups
    # the canvas holds (review of 143a228).
    rows = db.q_raw("""select g.group_key,g.score_same,g.facts_json,g.oversize,m.flow_id,m.side,
            t.flow_id is not null and f.id is not null and (?::bigint[] is null or list_contains(?::bigint[],m.flow_id)) shown,
            f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,f.trade_time,f.trade_time_utc,
            case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis,
            exists(select 1 from mirror_waiting w where w.case_id=g.case_id) waits
        from mirror_groups g join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        left join tracked_flows t on t.case_id=m.case_id and t.canvas_id=? and t.flow_id=m.flow_id
        left join effective_flows f on f.case_id=m.case_id and f.id=m.flow_id
        where g.case_id=? and g.verdict is null
          and g.group_key in (select m2.group_key from mirror_group_members m2 join tracked_flows t
              on t.case_id=m2.case_id and t.flow_id=m2.flow_id and t.canvas_id=? where m2.case_id=?)
        order by g.group_key,m.flow_id""", [shown, shown, canvas_id, case_id, canvas_id, case_id])
    groups = {}
    for row in rows:
        item = groups.get(row["group_key"])
        if item is None:
            item = groups[row["group_key"]] = {"row": row, "payer_ids": [], "payee_ids": [], "payer": [], "payee": []}
        item[row["side"] + "_ids"].append(str(row["flow_id"]))
        if row["shown"]:
            item[row["side"]].append(row)
    groups = [item for item in groups.values() if item["payer"] and item["payee"]]
    if not groups:
        return _with_behind(case_id, canvas_id, shown, [])
    standing, _ = _standing_facts(case_id)
    apart = frozenset(pair for pair, (relation, _) in standing.items() if relation == "separate")
    dated = _precision(case_id, [row for item in groups for side in ("payer", "payee") for row in item[side]])
    result = []
    for item in groups:
        found = _open_pairs(item["payer"], item["payee"], apart, dated)
        if found:
            first = item["row"]
            result.append({"group_key": first["group_key"], "score_same": first["score_same"],
                           "facts": json.loads(first["facts_json"]), "oversize": bool(first["oversize"]),
                           "payer_ids": item["payer_ids"], "payee_ids": item["payee_ids"],
                           "member_ids": sorted(item["payer_ids"] + item["payee_ids"], key=int),
                           "open_pairs": None if len(found) > OPEN_PAIR_LIMIT else [[str(payer), str(payee)] for payer, payee in found]})
    return _with_behind(case_id, canvas_id, shown, result) if rows[0]["waits"] else result


def _with_behind(case_id, canvas_id, shown, result):
    """``result`` of ``pending_on_canvas`` with the pairs that wait behind one of these questions (``mirror_waiting``): the
    canvas marks them, and the mark opens the question to be answered first."""
    beside = _behind(case_id)
    if not beside:
        return result
    here = {row["flow_id"] for row in db.q_raw("select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])}
    here &= here if shown is None else set(shown)
    pairs = sorted({(min(one, other), max(one, other)) for one, others in beside.items() for other in others if {one, other} <= here})
    if not pairs:
        return result
    listed, first = {group["group_key"]: group for group in result}, {}
    for group in groups_for_rows(case_id, {flow_id for pair in pairs for flow_id in pair}):
        if group["verdict"] is None:
            for flow_id in group["member_ids"]:
                first.setdefault(int(flow_id), group)
    for pair in pairs:
        found = next((first[flow_id] for flow_id in pair if flow_id in first), None)
        if found is None:
            continue
        group = listed.get(found["group_key"])
        if group is None:
            group = listed[found["group_key"]] = {**{key: found[key] for key in (
                "group_key", "score_same", "facts", "payer_ids", "payee_ids", "member_ids")}, "oversize": bool(found["oversize"]), "open_pairs": []}
            result.append(group)
        if group["open_pairs"] is not None:
            group["open_pairs"].append([str(flow_id) for flow_id in pair])
    return result


def waiting_members(case_id, canvas_id):
    """The records on this canvas that stand in an undecided group, or may be one with a record of one."""
    return {row["flow_id"] for row in db.q_raw("""select m.flow_id from mirror_group_members m
        join mirror_groups g on g.case_id=m.case_id and g.group_key=m.group_key and g.verdict is null
        join tracked_flows t on t.case_id=m.case_id and t.flow_id=m.flow_id and t.canvas_id=?
        where m.case_id=?
        union select t.flow_id from mirror_waiting w join tracked_flows t on t.case_id=w.case_id
          and t.flow_id in (w.payer_id,w.payee_id) and t.canvas_id=? where w.case_id=?""", [canvas_id, case_id] * 2)}


def _behind(case_id, flow_ids=None):
    """``{record: records}``: what may be one payment with it while one of the two stands in another open question."""
    found, ids = defaultdict(set), None if flow_ids is None else sorted({int(value) for value in flow_ids})
    for row in db.q_raw("""select payer_id,payee_id from mirror_waiting where case_id=? and (?::bigint[] is null
            or list_contains(?::bigint[],payer_id) or list_contains(?::bigint[],payee_id))""", [case_id, ids, ids, ids]):
        found[row["payer_id"]].add(row["payee_id"])
        found[row["payee_id"]].add(row["payer_id"])
    return found


def questions_before(case_id, flow_ids):
    """The undecided groups to be answered before it is asked whether these records are one with a member (context modal)."""
    beside = _behind(case_id, flow_ids)
    others = set().union(*(beside.get(int(flow_id), ()) for flow_id in flow_ids)) if beside else set()
    return [group for group in groups_for_rows(case_id, others) if group["verdict"] is None]


def groups_for_rows(case_id, flow_ids):
    """Groups touching these records, with their current verdict (context modal)."""
    if not flow_ids:
        return []
    keys = [row["group_key"] for row in db.q_raw(
        "select distinct group_key from mirror_group_members where case_id=? and flow_id in (select unnest(?::bigint[]))",
        [case_id, sorted({int(value) for value in flow_ids})])]
    if not keys:
        return []
    rows = db.q_raw("""select g.group_key,g.score_same,g.facts_json,g.verdict,g.oversize,m.flow_id,m.side
        from mirror_groups g join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        where g.case_id=? and g.group_key in (select unnest(?::varchar[])) order by g.group_key,m.flow_id""",
        [case_id, keys])
    groups = {}
    for row in rows:
        item = groups.setdefault(row["group_key"], {"group_key": row["group_key"], "score_same": row["score_same"],
                                                    "facts": json.loads(row["facts_json"]), "verdict": row["verdict"],
                                                    "oversize": row["oversize"], "payer_ids": [], "payee_ids": []})
        item[row["side"] + "_ids"].append(str(row["flow_id"]))
    return [{**item, "member_ids": sorted(item["payer_ids"] + item["payee_ids"], key=int)} for item in groups.values()]


RULE_NAMES = {"120s": "120 秒规则", "same_day": "同日规则", "three_day": "三日规则", "mutual": "双方互写规则", "mutual_name": "双方互写规则", "mutual_later": "双方互写规则",
              "serial": "同流水号规则", "card": "卡号对应规则", "number": "号码对应规则", "named": "一方写明规则"}
# Folded by count alone (mirror_fold_groups): kept_id and peer_id of such a pair only keep a transfer from being counted
# twice, and never say which receipt is whose.
GROUP_RULE = "mutual_group"


def _fold_groups(case_id, flow_ids):
    """[[record]] of the groups folded by count that hold these records (``mirror_fold_groups``)."""
    groups = defaultdict(list)
    for row in db.q_raw("""select group_key,flow_id from mirror_fold_groups where case_id=? and group_key in (
            select group_key from mirror_fold_groups where case_id=? and flow_id in (select unnest(?::bigint[])))
            order by group_key,flow_id""", [case_id, case_id, flow_ids]):
        groups[row["group_key"]].append(int(row["flow_id"]))
    return list(groups.values())


@db.read_lock()
def rule_pairs(case_id, flow_ids):
    """``{record: {"peer_id", "rule", "same_serial", "statement"}}`` for these records a rule of RULE_NAMES
    folded with a record of the other ledger. ``peer_id`` is None for a record of a group folded by count
    (GROUP_RULE): which one is its own is not known. Every review reads this one
    conclusion (ruling of 2026-12-04 on S2b): a pair the rules folded is shown as one transfer by that
    rule, which the user may answer two payments, never as pending."""
    named = sorted({int(value) for value in flow_ids})
    if not named:
        return {}
    found = db.q_raw("""select p.flow_id,p.peer_id,p.rule,f.trade_no,o.trade_no peer_trade_no,
            p.rule='serial' and exists(select 1 from mirror_card_ends e where e.case_id=p.case_id and e.flow_id in (p.flow_id,p.peer_id)) blank_end
        from mirror_pairs p join flows f on f.case_id=p.case_id and f.id=p.flow_id
        join flows o on o.case_id=p.case_id and o.id=p.peer_id
        where p.case_id=? and p.flow_id in (select unnest(?::bigint[])) and p.flow_id<>p.peer_id
          and p.rule in (select unnest(?::varchar[]))""", [case_id, named, list(RULE_NAMES)])
    from . import event_resolution, mirror_named
    result = {}
    members = sorted({int(row[key]) for row in found for key in ("flow_id", "peer_id")})
    references = event_resolution.declared_references(case_id, members) if found else {}
    # A reused serial (v31) is none: the pair is never stated as numbered alike.
    reused = reused_numbers(case_id, flow_ids=members) if found else frozenset()
    for row in found:
        row["number_reused"] = row["flow_id"] in reused or row["peer_id"] in reused
    timed = [row for row in found if row["rule"] != "three_day" and _plain_serial(row)
             and _plain_serial(row) == (row["peer_trade_no"] or "").strip()]
    serial_pairs = {tuple(sorted((row["flow_id"], row["peer_id"]))) for row in timed}
    card_proofs = _card_proofs(case_id, serial_pairs)
    for row in found:
        serial = _plain_serial(row)
        same_serial = serial is not None and serial == (row["peer_trade_no"] or "").strip()
        ours, theirs = references.get(row["flow_id"]) or {}, references.get(row["peer_id"]) or {}
        same_reference = any(set(values) & set(theirs.get(scope, ())) for scope, values in ours.items())
        basis = RULE_NAMES[row["rule"]]
        if row["rule"] in ("mutual", "mutual_name"):
            basis += "，两本账各写明对方账号，两分钟内一付一收，前后 15 天没有别的对应，其中一本账的余额连续、没有缺行"
            if row["rule"] == "mutual_name":
                basis += "；两边所写户名不同，但都写全了对方号码，两本账这样逐笔对上的至少有三天、三种金额"
        elif row["rule"] == "mutual_later":
            basis += "，两本账各写全对方账号，同日先付后收，相隔不超过 6 小时，前后 3 天两本账都没有别的对应"
        elif row["rule"] == "card":
            basis += "，一本账写的卡号属于另一本账的账号，两分钟内一付一收，只有这一对"
        elif row["rule"] == "number":
            basis += "，几本账写同一个号码的付款或收款，在本案只有这一本账各有一笔同额、两分钟内、互写对方的对应，这一笔是其中之一"
        elif row["rule"] == "named":
            basis += "，一本账写明另一本账的账号，两分钟内一付一收；被写明的那本账余额连续、没有缺行，前后 15 天同额同向只有这一笔可能是它"
        elif row["rule"] == "serial":
            ends = "其中有一行没写对方账号" if row["blank_end"] else "各写明对方账号"
            basis += f"，两本账所记的流水号、时刻、金额都相同，{ends}，本案没有别的流水用这个号码，据此"
        elif same_reference:
            basis += "，参考号相同"
        elif same_serial and row["rule"] != "three_day":
            proof = card_proofs.get(row["flow_id"])
            basis += f"，{proof or '双方余额依记账顺序闭合'}（原行流水号相同）"
        elif row["rule"] == "three_day":
            basis += "，流水号相同且双方余额闭合"
        else:
            basis += "，依 W5 按时刻序闭合"
        result[int(row["flow_id"])] = {"peer_id": str(row["peer_id"]), "rule": row["rule"], "same_serial": same_serial,
                                       "statement": f"已按{basis}认定为同一笔，可改答为两笔"}
    together = _fold_groups(case_id, named)
    by_name = {row["flow_id"] for row in db.q_raw("""select flow_id from mirror_card_ends where case_id=? and contains(basis,?)
        and flow_id in (select unnest(?::bigint[]))""", [case_id, mirror_named.SET_BASIS, [key for members in together for key in members]])} if together else set()
    for members in together:
        count = len(members) // 2
        for flow_id in set(members) & set(named):
            result[flow_id] = {"peer_id": None, "rule": GROUP_RULE, "same_serial": False, "statement": (
                f"已按一方写明规则整批认定：{count} 笔付款对 {count} 笔收款，共 {count} 笔，一本账写明另一本账的账号，两本账的余额都连续、"
                "没有缺行，按时刻逐一对上；只认定笔数，不单独证明哪笔对哪笔；可改答为各自独立" if set(members) & by_name else
                f"已按双方互写规则整组认定：{count} 笔付款对 {count} 笔收款，共 {count} 笔，"
                "分不清哪笔对哪笔，其中一本账的余额连续、没有缺行；可改答为各自独立")}
    return result


def rule_conclusions(case_id, flow_ids):
    """The pairs a review of these records answers by the rule: every pair the rules folded (rule_pairs).

    Competition is judged once, where the rules fold (P0-M): a window holding unequal counts of a
    relation's records in the two ledgers folds nothing, so the canvas and every review (both ends of a
    pair, the native pair review and the source-row comparison) read one conclusion."""
    return rule_pairs(case_id, flow_ids)


def rule_groups(case_id, flow_ids):
    """Pairs a rule of RULE_NAMES folded that hold these records,
    each shown as an answered group of its two records (second recheck,
    item 2): verdict "same", the rule in its facts. The user may answer it
    "separate": that is stored as a fact about the pair, which the rules never
    pair again, and the user may later answer it "same" again."""
    if not flow_ids:
        return []
    named = sorted({int(value) for value in flow_ids})
    together = _fold_groups(case_id, named)
    rows = _member_rows(case_id, {flow_id for members in together for flow_id in members})
    result = [group for members in together if (group := _whole_group(case_id, [rows[key] for key in members if key in rows]))]
    found = db.q_raw("""select kept_id,peer_id,rule from mirror_pairs where case_id=? and flow_id=kept_id
        and rule in (select unnest(?::varchar[])) and (kept_id in (select unnest(?::bigint[])) or peer_id in (select unnest(?::bigint[])))
        order by kept_id""", [case_id, list(RULE_NAMES), named, named])
    if not found:
        return result
    rows = _member_rows(case_id, {row[key] for row in found for key in ("kept_id", "peer_id")})
    _mark_reused(rows.values(), reused_numbers(case_id, flow_ids=set(rows)))
    for pair in found:
        members = [rows[flow_id] for flow_id in (pair["kept_id"], pair["peer_id"]) if flow_id in rows]
        serial = _plain_serial(members[0]) if len(members) == 2 else None
        same_serial = serial is not None and serial == _plain_serial(members[1])
        facts = {"rule": pair["rule"], **({"same_serial": True} if same_serial else {})}
        if len(members) == 2 and (group := _pair_group(case_id, members, "same", facts)) is not None:
            result.append(group)
    return result


def _whole_group(case_id, members):
    """A group folded by count, as one answered group: its facts name no pair."""
    payers, payees = ([row for row in members if (row["self_account"] == row["payer_account"]) == paying] for paying in (True, False))
    if not payers or len(payers) != len(payees):
        return None
    group = _group(payers, payees, _precision(case_id, members))
    return {"group_key": group["key"], "score_same": group["score"], "verdict": "same", "oversize": False,
            "facts": {**group["facts"], "rule": GROUP_RULE, "pairs": [], "pair_count": len(payers), "least_count": len(payers)},
            "payer_ids": [str(row["id"]) for row in payers], "payee_ids": [str(row["id"]) for row in payees],
            "member_ids": sorted(map(str, group["members"]), key=int)}


def _pair_group(case_id, members, verdict, facts):
    """Two records as an answered group of their own, or None when they are
    not now one payer-side and one payee-side record of the two-ledger shape."""
    payers = [row for row in members if row["self_account"] == row["payer_account"]]
    payees = [row for row in members if row["self_account"] != row["payer_account"]]
    if len(payers) != 1 or len(payees) != 1:
        return None
    from . import same_side_pairs
    keys = (same_side_pairs.stable_keys(case_id, [payers[0]["id"], payees[0]["id"]])
            if payers[0]["trade_time"] == payees[0]["trade_time"] else None)
    group = _group(payers, payees, _precision(case_id, members), keys=keys)
    # Several such pairs can share the anchor: the clocks of both records tell them apart.
    sides = (payers[0], payees[0])
    times = [row["trade_time"].isoformat(sep=" ") for row in sides]
    # For the screen alone, side by side with ``times``: the day whose midnight that record states.
    shown = time_precision.written_midnights(case_id, {row["id"]: row["trade_time"] for row in sides if row["trade_time_utc"] is None})
    midnights = [[stamp[:10]] if row["id"] in shown or row["trade_time_utc"] is not None and stamp.endswith(" 00:00:00") else []
                 for row, stamp in zip(sides, times)]
    return {"group_key": group["key"], "score_same": group["score"],
            "facts": {**group["facts"], **facts, "times": times, **({"written_midnights": midnights} if any(midnights) else {})},
            "verdict": verdict, "oversize": False, "payer_ids": [str(payers[0]["id"])],
            "payee_ids": [str(payees[0]["id"])], "member_ids": sorted(map(str, group["members"]), key=int)}


def fact_groups(case_id, flow_ids):
    """The user's standing answers about pairs holding these records, each as
    an answered group of its two records the user may answer again (review of
    143a228, item 5): a "two transfers" answer the rules then worked around,
    by pairing one of its records with another, is no stored group, yet it
    still stands and must stay in sight."""
    named = {int(value) for value in flow_ids}
    facts, rows, decisions = _standing(case_id)
    classes = _Classes(case_id)
    mapped, mapped_rows, mapped_decisions = _onto_representatives(case_id, facts, rows, decisions, classes)
    result = []
    for pair, (relation, decision_id) in sorted(facts.items(), key=lambda entry: sorted(entry[0])):
        members = [rows[flow_id] for flow_id in sorted(pair)]
        if relation == "part":
            target = frozenset(map(classes.rep, pair))
            if mapped.get(target, (None,))[0] == "part" and _applies(target, mapped[target], mapped_rows, mapped_decisions, classes):
                continue  # its own group shows it
            relation = "same"
        if pair & named and all(row["shaped"] for row in members):
            if (group := _pair_group(case_id, members, relation, {"decided": True})) is not None:
                # An answer about a same-side payment judged one is read on its
                # kept record; one that cannot apply there says so, never silently.
                # Reachable when the payment was answered "same" with two
                # records of the other ledger that may themselves be one (an
                # open same-side pair): only the later answer holds until they
                # are judged one; then both say the same and neither is dormant.
                target = frozenset(classes.rep(flow_id) for flow_id in pair)
                if any(len(classes.of(flow_id)) > 1 for flow_id in pair) and (
                        len(target) < 2 or mapped.get(target, (None,))[0] != relation
                        or _applies(target, mapped[target], mapped_rows, mapped_decisions, classes) is None):
                    group["facts"]["dormant"] = SAME_SIDE_DORMANT
                elif facts[pair][0] == "part":
                    group["facts"]["dormant"] = "这项认定暂不生效，两条记录分别计数"
                elif (relation == "same" and not any(row["confirmed"] for row in members)
                      and all(members[0][key] == members[1][key] for key in ("raw_payer_account", "raw_payee_account"))
                      and _applies(pair, facts[pair], rows, decisions, classes) is None):
                    group["facts"]["dormant"] = "两侧账号已无法唯一对应，原同笔认定暂不生效，两条记录分别计数"
                result.append(group)
    return result


SAME_SIDE_DORMANT = "这项认定暂不生效：所涉付款已与同侧另一条记录认定为同一笔，并已按后来的认定与对侧另一条记录是同一笔；对侧两条认定为同一笔后自动生效"


def undecided_count(case_id, canvas_id=None, flow_ids=None):
    """Undecided groups for export notes: case-wide, with both sides on a
    canvas, or with both sides among the records of that canvas an export shows."""
    if canvas_id is not None:
        return len(pending_on_canvas(case_id, canvas_id, flow_ids=flow_ids))
    return db.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [case_id])[0]["n"]


def least_count_note(count):
    return f"{count} 组可能为同一笔的两侧记录尚未认定，暂按原始记录分别计" if count else ""


def valid_decision_ids(case_id):
    """Decisions that still state a standing fact: the only ones a package carries."""
    facts, _ = _standing_facts(case_id)
    return sorted({decision_id for _, decision_id in facts.values()})
