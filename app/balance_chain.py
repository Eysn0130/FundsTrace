"""Balance chain: a running balance read as the post-transaction book balance.

Maintainer ruling D4 (2026-12-04). An ordinary balance column is the
post-transaction book balance of its row wherever ``previous balance ± this
row's amount = this row's balance`` closes. Only headings of the ordinary
balance vocabulary feed the chain (余额, 账户余额, 交易余额, 交易后余额, 账面余额,
联机余额, 当前余额, 结存余额, Balance, Ledger Balance ...); an available or any
other balance (可用, 可支取, 可使用, 可提现, Avl, Usable ...) never does, even when
mapped by hand. Each closed segment stands on its own (D4: each side of a
break): its posting order is the physical order (forward) or the reverse, as a
link closing only one way inside that segment shows. A segment whose links
all close both ways proves nothing; inside an oriented segment a row whose own
links close both ways is still placed by its neighbours (the only other
reading needs hidden rows netting to twice the amount). The amounts at a break
still count; only the breakpoint is recorded. Row order orders records only
inside one closed segment, never across a break or across segments by clock.

The chain reads deposit-type ledgers (a balance rises with a credit). A
liability ledger (credit card, 贷记卡) runs the other way: a record the
amount-sign reading marks ``source_book_kind=liability`` (F53) only breaks its
stream at import and at analysis; that reading itself reads such a book's
chain with the movement reversed, and so does the two-ledger rule where the
whole ledger proves its balances are the debt (``owed_ledgers``).

Stable API, version 2 (other rules call it; extend, do not change it):

``eligible_heading(heading) -> bool``
    Whether a balance column may feed the chain (the vocabulary above).
``clock(stamp, utc=False) -> (domain, stamp, day_only) | None``
    The one date-only test for import and analysis alike: a wall-clock
    midnight without an offset may be a date only (time_precision.of).
``Entry(balance, movements=(), clock=None)``
    One physical row of one ledger stream (one member, one raw own account
    and currency, physical order). ``movements`` holds the signed changes the
    row may stand for (``+`` credit, ``-`` debit): one value when the row states
    amount and direction, ``(+a, -a)`` when the direction is open, the cent
    values an over-precise amount may be, ``(0,)`` for a zero row. A data row
    that did not become a transaction keeps its place: with a readable account
    and amount it enters its own account's stream as ``(+a, -a)`` (compared,
    never adopted); otherwise it is ``Entry(None, ())``. A record of the
    amount-sign reading's reversal class (``reversal_break``: a reversal, the
    row it reverses, a possibly reversed row, a row of a pair) and a cancelled
    row are ``Entry(None, ())`` in their own stream at import, whatever the
    carrier. At analysis only a proven pair (``reversal_proven``) and a
    cancelled row are: an undecided mark leaves a booked row its place, with
    its own direction, amount and balance. A link touching an entry with no movements never closes: such a
    row only breaks the chain and is never a starting point.
``streams(rows) -> {key: [(item, entry)]}``
    Split one member's rows, given in physical order as ``(key, item,
    entry)``, into own-account streams in one pass. A ``None`` key (unreadable
    account or currency) breaks every stream of the member at its place.
``analyse(entries) -> Chain``
    Pure; no I/O. Per physical index: ``order`` ("forward", "reverse" or None:
    the orientation of the row's own segment), ``segment`` (closed segment
    number or None), ``rank`` (1-based posting position there), ``movement``
    (the movement the chain proves for the row, or None; never for a segment's
    first-posted row). One exact link that closes one way only proves its later
    row, as it proves posting order (coordinator ruling 2026-12-04): one exact
    link, hidden-row coincidence accepted. A filtered export misleads it only
    when the rows it hides net, to the cent, to twice the amount the other way;
    a split column's written direction is never overturned (D4 step 6), and a
    written flag only by its whole ledger (table_amount_sign.flagged_books). ``breaks`` lists each index
    ``i`` whose link to ``i - 1`` closes in neither direction, or where a
    definite clock would run backwards in every reading the run allows; it
    does not depend on which orientation a segment takes. ``proved(i)``: the
    row lies in a closed segment. ``closes(i)``: the row's movement is proved
    and both its physical neighbours lie in its segment.
``ledger_evidence(case_id, flow_ids) -> {flow_id: evidence}``
    Analysis reading of stored flows from their complete active source
    members, cached for the case's current analysis revision only. Every
    stream flow gets ``chain_break``; proved ones also ``balance_kind``
    "post_book", ``basis`` BASIS and, when every occurrence agrees,
    ``posting_order`` with segment-scoped ``order_scopes`` (``order_basis``
    BASIS). ``event_resolution.ledger_metadata`` merges it under declared
    fields; consumers read that, not this, directly.
``pending_facts(account, currency, amount, balance) -> str`` and
``pending_entry(facts, disposition=None) -> (key, Entry)``
    What a row that did not become a transaction shows the chain (its own
    account as ``account_key`` of the raw number, currency, amount, balance;
    an unreadable value is None), stored at import in the record's
    ``PENDING_FIELD`` detail, the same in both import passes, and read back
    the same way at analysis. Streams are keyed by ``(account_key, currency)``;
    ``account_key`` uses its own constant, not POLICY.
``closed_rows(case_id, account, currency, start, end, *, after=True, opening=None)``, ``closed_span(...)``, ``closed_spans(case_id, spans)``
    One own ledger's records from start to end, with the records at the
    nearest time before (and after) them, in posting order when they lie in one closed
    segment at consecutive positions, else None; closed_span tells whether
    they do, closed_spans for many intervals with one evidence read. The
    three-day same-pair rule and the trace grades read it.
``reversal_break(details) -> bool``
    Whether a record is of the amount-sign reading's reversal class
    (``table_amount_sign.reversal_marks``: role reversal, reversed or
    possibly_reversed, or a pair partner, proven or not); such a record breaks
    its stream in place and is never settled. The one place reversals are
    recognised and paired is that reading (S0, F69). The import reads it;
    the facts of a registered member ask ``reversal_proven`` instead.
``statement(...)`` and ``read_statement(value)``
    A registered description's balance meaning (``STATEMENT_FIELD``, policy
    STATEMENT_POLICY), extracted once at import and stored with its record:
    account (as ``account_key``), issuer, currency, period and meaning
    (post_book, other or unspecified), with the extractor version and the
    decisive phrase (no digits). ``ledger_evidence`` applies it from
    these stored facts only (originals are never reopened, nothing is
    withheld for want of a reading): a statement naming another balance
    ("other") that covers any record of a closed segment (raw account,
    currency, period by the record's written local time, a date-only record
    covering its whole day, and, where the record names one, issuer) withdraws that
    whole segment's balance kind and order, since all its balances are of one
    kind; no other segment, account, currency or record is touched.

Typical calls. Direction step 3 (D4): offer ``(+a, -a)`` for each undecided
row and the written movement elsewhere; a proved ``movement[i]`` gives the
direction, None leaves the row to the decision channel (steps 4–5). Numeric
direction codes (F6): offer ``(+a, -a)`` for every coded row and adopt a code's
meaning for the whole file only when all its proved rows agree. A repaired row
(F23): offer the repaired movement and require ``closes(i)``. A duplicate print
(D3): two equal rows break between them; drop one and read the ``movement`` of
the row after the one kept (a segment's first row has none, so ``closes`` on
the kept row is not the test when it starts the segment). An over-precise
amount (F13): offer both cent values and adopt ``movement[i]``.
"""
from __future__ import annotations

from collections import Counter, OrderedDict, defaultdict, namedtuple
from dataclasses import dataclass
from typing import Literal
from datetime import datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
import hashlib
from itertools import permutations
import json
import re
import threading
import unicodedata

from . import counterparty, foreground, ledger_sequences, table_pinyin_headings

POLICY = "balance-chain-v1"
BASIS = "balance_chain"
SOURCE_ROW_KINDS = ("table_record", "archive_record")
DATA_DISPOSITIONS = ("imported", "duplicate", "unresolved", "review", "non_monetary", "cancelled")
# The dispositions whose linked flow carries the row's own money.
COUNTED_DISPOSITIONS = frozenset(("imported", "duplicate"))
PENDING_FIELD = "balance_chain_row"
# The amount-sign reading's reversal class (S0, table_amount_sign, F69): a
# record whose details name one of these roles or a pair partner breaks the
# chain in place and is never settled by it.
REVERSAL_ROLES = frozenset(("reversal", "reversed", "possibly_reversed"))
# cancellation_role: records imported before the reading carry only that; the
# reading still names their role, with no partner row.
REVERSAL_DETAILS = ("reversal_role", "reversal_pair_row", "possible_reversal_pair", "cancellation_role")
# table_amount_sign.BOOK_KIND_FIELD / LIABILITY_BOOK (F53).
BOOK_KIND_FIELD, LIABILITY_BOOK = "source_book_kind", "liability"
# table_amount_sign.BOOK_NAMED_FIELD: what names the book a card's bill, and not only mentions a card.
BOOK_NAMED_FIELD = "source_book_named_by"
SIGNED_AMOUNT_FIELD = "source_signed_amount"
ACCOUNT_KEY_POLICY = "balance-chain-account-v1"
_ORDINARY = frozenset(("余额", "账户余额", "合约账户余额", "交易余额", "交易后余额", "账面余额", "联机余额", "当前余额", "结存余额",
                       "本次余额", "本次交易余额", "交易后账面余额", "本笔交易后余额", "本笔交易后账面余额",
                       "balance", "ledgerbalance", "bookbalance", "closingbalance", "runningbalance",
                       "currentbalance", "accountbalance",
                       # Read since table-structure-reading-v25 (importer.UNSEEN_SYNONYMS).
                       "结存", "结余", "账户结余", "帐户结余", "期后余额", "帐面余额", "結存", "結餘", "賬戶結餘", "賬面餘額", "餘額", "账户余額"))
# The same headings as the reader of pinyin reads them: zhanghuyue, jiaoyihouyue and the initials.
_ORDINARY |= table_pinyin_headings.spellings(_ORDINARY)
_JOINTS = re.compile(r"[_\-]+")  # as the reader of headings leaves them out (table_import._HEADING_GAPS)
_UNIT_WORD = re.compile(r"(?:单位|unit)[:]?$")
_UNIT_TAIL = re.compile(r"[(（\[【<《][^()（）\[\]【】<>《》]*[)）\]】>》]$")
_CACHE, _CACHE_LIMIT, _CACHE_LOCK = OrderedDict(), 512, threading.Lock()


def _without_unit(text):
    """``text`` without the unit written after it (余额/元, 余额元, 余额/单位:元), as the reader of headings takes it off."""
    from . import table_import  # It imports this module.
    for unit in table_import.UNIT_NAMES:
        if text.endswith(unit):
            return _UNIT_WORD.sub("", text[:-len(unit)]).rstrip("/")
    return text


@lru_cache(maxsize=4096)
def eligible_heading(heading):
    """Whether a balance column may feed the chain: the ordinary vocabulary only, its unit left out."""
    text = "".join(unicodedata.normalize("NFKC", str(heading or "")).split()).casefold()
    while (stripped := _UNIT_TAIL.sub("", text)) != text:
        text = stripped
    return any(name in _ORDINARY or _JOINTS.sub("", name) in _ORDINARY for name in dict.fromkeys((text, _without_unit(text))))


def clock(stamp, utc=False, *, minute=False):
    if stamp is None:
        return None
    if utc and minute:
        return ("utc", stamp, "minute")
    return ("utc" if utc else "wall", stamp, not utc and stamp.time() == time.min)


@dataclass(frozen=True, slots=True)
class Entry:
    """One physical row: its written balance and the signed movements it may be."""
    balance: Decimal | None
    movements: tuple[Decimal, ...] = ()
    clock: tuple[str, datetime, bool | Literal["minute"]] | None = None


@dataclass(frozen=True, slots=True)
class Chain:
    """What the balances prove about one stream, by physical index (see module)."""
    order: tuple[str | None, ...]
    segment: tuple[int | None, ...]
    rank: tuple[int | None, ...]
    movement: tuple[Decimal | None, ...]
    breaks: tuple[int, ...]

    def proved(self, index):
        return self.segment[index] is not None

    def closes(self, index):
        if self.movement[index] is None:
            return False
        neighbours = [other for other in (index - 1, index + 1) if 0 <= other < len(self.segment)]
        return all(self.segment[other] == self.segment[index] for other in neighbours)


def clock_allows(earlier, later):
    if earlier is None or later is None:
        return True
    if earlier[0] != later[0]:
        return False
    if earlier[2] == "minute" or later[2] == "minute":
        # No posting order follows from two overlapping printed intervals.
        return earlier[1].replace(second=0, microsecond=0) < later[1].replace(second=0, microsecond=0)
    if earlier[2] or later[2]:
        return earlier[1].date() <= later[1].date()
    return earlier[1] <= later[1]


def _closes(earlier, later):
    """The movement of ``later`` posted right after ``earlier``, or None."""
    if earlier.balance is None or later.balance is None or not earlier.movements or not later.movements:
        return None
    change = later.balance - earlier.balance
    if change not in later.movements or not clock_allows(earlier.clock, later.clock):
        return None
    return change


def _clock_pieces(entries, posting):
    """Split a posting sequence where a definite clock would run backwards."""
    pieces, current, latest_time, latest_date, domain = [], [], None, None, None
    for index in posting:
        stamp = entries[index].clock
        if stamp is not None and current and (
                domain is not None and stamp[0] != domain
                or latest_date is not None and stamp[1].date() < latest_date
                or stamp[2] is not True and latest_time is not None and not clock_allows(latest_time, stamp)):
            pieces.append(current)
            current, latest_time, latest_date, domain = [], None, None, None
        current.append(index)
        if stamp is not None:
            domain = stamp[0]
            latest_date = max(latest_date, stamp[1].date()) if latest_date else stamp[1].date()
            if stamp[2] is not True:
                latest_time = stamp
    pieces.append(current)
    return pieces


def analyse(entries):
    """Prove balance kind, posting order and movements, segment by segment."""
    entries = list(entries)
    count = len(entries)
    forward = [None] + [_closes(entries[i - 1], entries[i]) for i in range(1, count)]
    reverse = [None] + [_closes(entries[i], entries[i - 1]) for i in range(1, count)]
    order, segment, rank, movement = ([None] * count for _ in range(4))
    breaks = {i for i in range(1, count) if forward[i] is None and reverse[i] is None}
    number, start = 0, 0
    for end in range(1, count + 1):
        if end < count and end not in breaks:
            continue
        links = range(start + 1, end)
        one_way = {"forward": {i for i in links if forward[i] is not None and reverse[i] is None},
                   "reverse": {i for i in links if reverse[i] is not None and forward[i] is None}}
        pieces = {"forward": _clock_pieces(entries, list(range(start, end))),
                  "reverse": _clock_pieces(entries, list(range(end - 1, start - 1, -1)))}
        splits = {way: {max(piece[0], previous[-1]) for previous, piece in zip(parts, parts[1:])}
                  for way, parts in pieces.items()}
        if bool(one_way["forward"]) == bool(one_way["reverse"]):
            # No orientation: a clock break holds only where every reading has it.
            breaks |= splits["forward"] & splits["reverse"]
        else:
            way = "forward" if one_way["forward"] else "reverse"
            breaks |= splits[way]
            for piece in pieces[way]:
                piece_links = {max(a, b) for a, b in zip(piece, piece[1:])}
                if len(piece) < 2 or not piece_links & one_way[way]:
                    continue
                for position, member in enumerate(piece, 1):
                    order[member], segment[member], rank[member] = way, number, position
                for earlier, later in zip(piece, piece[1:]):
                    link = max(earlier, later)
                    movement[later] = forward[link] if way == "forward" else reverse[link]
                number += 1
        start = end
    return Chain(tuple(order), tuple(segment), tuple(rank), tuple(movement), tuple(sorted(breaks)))


def streams(rows):
    """Split a member's rows, in physical order, into own-account streams in one pass."""
    result, barrier, seen = {}, 0, {}
    for key, item, entry in rows:
        if key is None:
            barrier += 1
            continue
        stream = result.setdefault(key, [])
        if stream and seen.get(key) != barrier:
            stream.append((None, Entry(None, ())))
        seen[key] = barrier
        stream.append((item, entry))
    return result


def _scope(*parts):
    return hashlib.sha256(json.dumps([POLICY, *parts], ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), default=str).encode()).hexdigest()


def _balance_heading(mapping_json):
    try:
        mapping = json.loads(mapping_json or "{}")
    except ValueError:
        return None
    return mapping.get("balance") if isinstance(mapping, dict) else None


STATEMENT_FIELD = "balance_statement"
STATEMENT_POLICY = "balance-statement-v3"
_STATEMENT_KEYS = frozenset(("policy", "account", "issuer", "currency", "start", "end", "meaning", "extractor",
                             "phrase"))
_DIGITS = re.compile(r"\d")


def statement(account, issuer, currency, start, end, meaning, extractor, phrase):
    """A description's balance meaning, stored with its record at import: the
    reading's extractor version and the decisive phrase (digits removed)."""
    return json.dumps({"policy": STATEMENT_POLICY, "account": account_key(account), "issuer": issuer, "currency": currency,
                       "start": start.isoformat(sep=" "), "end": end.isoformat(sep=" "), "meaning": meaning,
                       "extractor": extractor, "phrase": _DIGITS.sub("", phrase or "")[:64]},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def read_statement(value):
    """Validated statement facts, or None."""
    try:
        data = json.loads(value)
        if (not isinstance(data, dict) or set(data) != _STATEMENT_KEYS or data["policy"] != STATEMENT_POLICY
                or data["meaning"] not in ("post_book", "other", "unspecified")
                or not all(isinstance(data[key], str) and data[key] for key in ("account", "issuer", "currency", "extractor"))
                or not isinstance(data["phrase"], str) or _DIGITS.search(data["phrase"])):
            return None
        data["start"], data["end"] = datetime.fromisoformat(data["start"]), datetime.fromisoformat(data["end"])
        return data if data["start"] <= data["end"] else None
    except (TypeError, ValueError, KeyError):
        return None


_OTHER_BALANCES = f"""select json_extract_string(r.details_json,'$.{STATEMENT_FIELD}') statement_json
    from import_records r
    join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
    where r.case_id=? and r.disposition='auxiliary'
      and json_extract_string(json_extract_string(r.details_json,'$.{STATEMENT_FIELD}'),'$.meaning')='other'"""


def _statements(case_id):
    """Active descriptions' stored statements that name another balance."""
    from . import db
    return [data for row in db.q_raw(_OTHER_BALANCES, [case_id])
            if (data := read_statement(row["statement_json"])) is not None]


def _withheld_segments(case_id, segments, statements):
    """Segments some statement covers: one of its records in that statement's
    raw account, currency, period and (when the record names one) issuer.

    Every balance of a closed segment is of one kind (each differs from the
    last by exactly the amount), so one covered record withholds the whole
    segment, and nothing beyond it: no other segment, account or currency.
    """
    from bisect import bisect_left, bisect_right
    from datetime import timedelta
    from . import db
    candidates = {}
    for scope, (account, currency, spans) in segments.items():
        starts = [start for start, _, _ in spans]
        for data in statements:
            if data["account"] != account or data["currency"] != currency:
                continue
            # A span starts at most a day before it ends: look back one day.
            low = bisect_left(starts, data["start"] - timedelta(days=1))
            covered = [flow_id for start, end, flow_id in spans[low:bisect_right(starts, data["end"])]
                       if end >= data["start"]]
            if covered:
                candidates.setdefault(scope, []).append((data, covered))
    if not candidates:
        return set()
    ids = sorted({flow_id for items in candidates.values() for _, covered in items for flow_id in covered})
    issuers = {}
    for row in db.q_raw("""select s.flow_id,json_extract_string(e.details_json,'$.bank') issuer
            from resolved_endpoints s
            join resolution_entities e on e.case_id=s.case_id and e.entity_id=s.entity_id and e.kind='account'
            where s.case_id=? and s.role='self' and s.flow_id in (select unnest(?::bigint[]))""", [case_id, ids]):
        issuers.setdefault(row["flow_id"], set()).add(_issuer(row["issuer"]))
    return {scope for scope, items in candidates.items()
            if any(not issuers.get(flow_id) or "" in issuers[flow_id] or _issuer(data["issuer"]) in issuers[flow_id]
                   for data, covered in items for flow_id in covered)}


def _issuer(value):
    import unicodedata
    return unicodedata.normalize("NFKC", value or "").strip().casefold()


def account_key(account):
    """A stream's own account as stored and compared: a digest of the raw
    number (never an fte_ id), so record notes never copy the number itself."""
    return hashlib.sha256(json.dumps([ACCOUNT_KEY_POLICY, account], ensure_ascii=False).encode()).hexdigest() if account else None


def pending_facts(account, currency, amount, balance, again=None):
    """The stored facts of a pending row, shared by import and analysis."""
    return json.dumps({"account": account_key(account), "currency": currency,
                       "amount": None if amount is None else format(abs(amount), "f"),
                       "balance": None if balance is None else format(balance, "f"),
                       **({} if again is None else {"again": again})},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def pending_entry(facts, disposition=None):
    """(key, Entry) of a pending row from its stored facts; key None breaks every stream."""
    try:
        value = json.loads(facts) if facts else {}
        balance = Decimal(value["balance"]) if value.get("balance") is not None else None
        amount = Decimal(value["amount"]) if value.get("amount") is not None else None
    except (ValueError, TypeError, ArithmeticError, KeyError):
        return None, Entry(None, ())
    if not value.get("account") or not value.get("currency"):
        return None, Entry(None, ())
    movements = (Decimal(0),) if disposition == "non_monetary" and amount == 0 else (
        () if amount is None or amount == 0 else (amount, -amount))
    return (value["account"], value["currency"]), Entry(balance, movements)


def _member(case_id, source_id, member_path):
    """Chain facts of one retained member: ({flow_id: (scopes, ranks)}, breaks)."""
    from . import db, table_time_formats
    # The record notes are read in their own projection, before any join and
    # only where they can hold a chain field: a member's notes never pass
    # through the joins (a 200,000-row member stays within the read budget).
    marked = " or ".join(f"details_json like '%{field}%'" for field in REVERSAL_DETAILS)
    rows = db.q_raw(f"""with r as (
            select case_id,source_id,source_row,record_no,disposition,
                case when details_json like '%{PENDING_FIELD}%'
                     then json_extract_string(details_json,'$.{PENDING_FIELD}') end pending,
                {", ".join(f"case when details_json like '%{field}%' then json_extract_string(details_json,'$.{field}') end {field}"
                           for field in (*REVERSAL_DETAILS, BOOK_KIND_FIELD))}
            from import_records
            where case_id=? and source_id=? and member_path=?
              and (disposition in (select unnest(?::varchar[])) or {marked}))
        select r.source_row,r.record_no,r.disposition,f.id flow_id,f.amount,f.balance,f.currency,
            f.payer_account,f.payee_account,f.self_account,f.trade_time,f.trade_time_utc,f.trade_time_original,s.mapping_json,
            r.pending,{",".join(f"r.{field}" for field in (*REVERSAL_DETAILS, BOOK_KIND_FIELD))}
        from r
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        left join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        left join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
        where s.row_kind in (select unnest(?::varchar[])) and op.active is distinct from false
        order by r.source_row,r.record_no""",
        [case_id, source_id, member_path, list(DATA_DISPOSITIONS), list(SOURCE_ROW_KINDS)])
    if not rows or (heading := _balance_heading(rows[0]["mapping_json"])) is not None and not eligible_heading(heading):
        return {}, set(), {}

    def placed():
        for row in rows:
            if (row["disposition"] == "cancelled" or row[BOOK_KIND_FIELD] == LIABILITY_BOOK
                    or reversal_proven({field: row[field] for field in REVERSAL_DETAILS if row[field] is not None})):
                # A cancelled row, or one of a proven reversal pair, breaks
                # its own stream in place (its stored account key when it
                # has no flow), never the member's other streams.
                own = row["self_account"] if row["flow_id"] is not None else None
                key = ((account_key(own), row["currency"]) if own and row["currency"]
                       else None if row["flow_id"] is not None else pending_entry(row["pending"])[0])
                yield key, None, Entry(None, ())
                continue
            if row["disposition"] not in DATA_DISPOSITIONS:
                continue  # read for its mark alone, which proves nothing
            if row["flow_id"] is None or row["disposition"] not in COUNTED_DISPOSITIONS:
                # An observation with no money of its own (a waiting row kept
                # as a source line without amount) is read as at import: by
                # its stored facts, both ways (review of 2668a06, low).
                key, entry = pending_entry(row["pending"], row["disposition"])
                yield key, None, entry
                continue
            own, amount = row["self_account"], row["amount"]
            incoming = row["payee_account"] == own and row["payer_account"] != own
            outgoing = row["payer_account"] == own and row["payee_account"] != own
            movements = () if amount is None else (amount,) if incoming else (-amount,) if outgoing else ()
            key = (account_key(own), row["currency"]) if own and row["currency"] else None
            yield key, row, Entry(row["balance"], movements,
                                  clock(row["trade_time_utc"] or row["trade_time"], row["trade_time_utc"] is not None,
                                        minute=table_time_formats.written_offset_minute(row["trade_time_original"])))

    found, breaks, timelines = defaultdict(list), set(), {}
    for key, stream in streams(placed()).items():
        chain = analyse(entry for _, entry in stream)
        for index, (row, _) in enumerate(stream):
            if row is None:
                continue
            if index in chain.breaks:
                breaks.add(str(row["flow_id"]))
            if chain.segment[index] is not None:
                scope = _scope(source_id, member_path, *key, chain.order[index], chain.segment[index])
                found[str(row["flow_id"])].append((scope, chain.rank[index]))
                if (span := _wall_span(row)) is not None:
                    timelines.setdefault(scope, (key, []))[1].append((*span, row["flow_id"]))
            else:
                found.setdefault(str(row["flow_id"]), [])
    segments = {}
    for scope, ((account, currency), points) in timelines.items():
        points.sort()
        segments[scope] = (account, currency, tuple(points))
    return {flow_id: tuple(sorted(set(items))) for flow_id, items in found.items()}, breaks, segments


def reversal_proven(details):
    """Whether a record is one of a reversal pair the amount-sign reading
    proved. A mark that proves nothing only says the row is in doubt: its
    money is booked and its balance stands, so it keeps its place."""
    from .table_amount_sign import reversal_marks
    return bool(details) and reversal_marks(dict(details))[2]


def reversal_break(details):
    """Whether the amount-sign reading (table_amount_sign.reversal_marks) puts
    a record in the reversal class: a reversal, the row it reverses, a row
    possibly reversed, or one row of a pair, proven or not (F69)."""
    from .table_amount_sign import reversal_marks
    if not details:
        return False
    # A plain dict of the marks: an import's details may be a pooled mapping.
    marks = {field: details[field] for field in REVERSAL_DETAILS if field in details}
    if not marks:
        return False
    role, partner, _ = reversal_marks(marks)
    return role in REVERSAL_ROLES or partner is not None


def off_chain(case_id, flow_ids):
    """Whether a source of these records keeps one of them out of its balance chain: as one of the reversal
    class, of a liability book, or with balances that are not of the ordinary kind."""
    from . import db
    from .table_amount_sign import BALANCE_ASIDE_FIELD
    fields = ",".join(f"json_extract_string(r.details_json,'$.{field}') {field}" for field in (*REVERSAL_DETAILS, BOOK_KIND_FIELD, BALANCE_ASIDE_FIELD))
    return any(row[BOOK_KIND_FIELD] == LIABILITY_BOOK or row[BALANCE_ASIDE_FIELD] == "true"
               or (heading := _balance_heading(row["mapping_json"])) is not None and not eligible_heading(heading)
               or reversal_break({field: row[field] for field in REVERSAL_DETAILS if row[field] is not None})
               for row in db.q_raw(f"""select distinct s.mapping_json,{fields} from import_records r
            join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            left join import_source_operations o on o.case_id=fs.case_id and o.source_id=fs.source_id
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and o.active is distinct from false""",
                                   [case_id, sorted(map(int, flow_ids))]))


def _stated_book(pending, evidence):
    """(account key, currency) a journal row states of itself: by the facts kept for the chain, or, as a cancelled
    payment keeps none, by the observation it was read as. None where it says neither."""
    try:
        facts, read = json.loads(pending or "{}"), json.loads(evidence or "{}")
    except ValueError:
        return None, None
    row = read.get("row") or {}
    return (facts.get("account") or account_key(row.get("self_account")),
            facts.get("currency") or read.get("source_currency") or row.get("currency"))


def reversed_apart(case_id, *, batch_id=None):
    """The rows of the reversal class that post nothing, as both rows of a proven pair do: [(account key, currency,
    first moment, last)], None where the row does not say. The clock is the one written, in whatever zone.
    ``batch_id``: those of this batch alone, withdrawn or not."""
    from . import db, table_import
    marked = " or ".join(f"r.details_json like '%{field}%'" for field in REVERSAL_DETAILS)
    fields = ",".join(f"json_extract_string(r.details_json,'$.{field}') {field}" for field in REVERSAL_DETAILS)
    found = []
    for row in db.q_raw(f"""select {fields},json_extract_string(r.details_json,'$.{PENDING_FIELD}') pending,
                json_extract_string(r.details_json,'$.source_ledger_evidence') evidence,
                json_extract_string(r.details_json,'$.source_time_evidence') clocks,
                json_extract_string(r.details_json,'$.source_time_evidence_limited') limited
            from import_records r left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
            where r.case_id=? and r.disposition not in (select unnest(?::varchar[])) and ({marked})
              and {'o.active is distinct from false' if batch_id is None else 'o.batch_id=?'}""",
                         [case_id, sorted(COUNTED_DISPOSITIONS), *([] if batch_id is None else [batch_id])]):
        if not reversal_break({field: row[field] for field in REVERSAL_DETAILS if row[field] is not None}):
            continue
        clocks = [item for item in json.loads(row["clocks"] or "{}").get("values", ()) if item["role"] in {"transaction", "unspecified"}]
        # The date and the time of day may be written in two columns.
        stamp = (table_import._time(" ".join(item["wall_clock"] or "" for item in clocks))
                 if clocks and not row["limited"] else None)
        last = stamp and (datetime.combine(stamp.date(), time.max) if stamp.time() == time.min
                          else stamp.replace(second=stamp.second or 59, microsecond=999_999))
        found.append((*_stated_book(row["pending"], row["evidence"]), stamp, last))
    return found


def cancelled_apart(case_id):
    """The matched cancellations, whose payment and what undid it are kept in the journal alone:
    {(account key, currency)}, None where the row does not say."""
    from . import db
    return {_stated_book(row["pending"], row["evidence"]) for row in db.q_raw(f"""
        select json_extract_string(r.details_json,'$.{PENDING_FIELD}') pending,
            json_extract_string(r.details_json,'$.source_ledger_evidence') evidence
        from import_records r left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
        where r.case_id=? and r.disposition='cancelled' and o.active is distinct from false""", [case_id])}


def _wall_span(row):
    """The wall-clock span a record covers for a statement's period: the
    source's own written time (a zoned record's local time, not its UTC
    instant); a date-only record covers its whole day."""
    stamp = row["trade_time"]
    if stamp is None:
        return None
    stamp = stamp.replace(tzinfo=None)
    if row["trade_time_utc"] is None and stamp.time() == time.min:
        return stamp, datetime.combine(stamp.date(), time.max)
    return stamp, stamp


def _cached(case_id, revision, part, compute, most=None):
    """One case's chain facts, kept for its current analysis revision only; one of more than ``most`` items is not kept."""
    from . import db
    if revision is None or getattr(db._transaction_state, "depth", 0):
        return compute()
    # The database is part of the key: case ids and revisions restart in
    # another database (a new data directory, a restored one), so a fact of
    # one never answers for another. The entry keeps its connection, so the
    # connection's identity cannot be reused while the entry lives.
    connection = db._con
    database = (str(db.DB_PATH), id(connection))
    key = (database, case_id, revision, part)
    with _CACHE_LOCK:
        if key in _CACHE and _CACHE[key][0] is connection:
            _CACHE.move_to_end(key)
            return _CACHE[key][1]
    value = compute()
    if most is not None and len(value) > most:
        return value
    with _CACHE_LOCK:
        for stale in [item for item in _CACHE if item[:2] == (database, case_id) and item[2] != revision]:
            del _CACHE[stale]
        _CACHE[key] = (connection, value)
        while len(_CACHE) > _CACHE_LIMIT:
            _CACHE.popitem(last=False)
    return value


# Beyond so many rows what a journal says is read again for each question: Python would hold it outside the engine's limit.
_MOST_KEPT = 50_000


def kept(case_id, part, compute):
    """What the journal of a case says as a whole, kept like its chain facts."""
    from . import db
    state = db.q_raw("select revision from analysis_state where case_id=?", [case_id])
    return _cached(case_id, state[0]["revision"] if state else None, ("journal", part), compute, _MOST_KEPT)


def _cached_member(case_id, revision, source_id, member_path):
    return _cached(case_id, revision, (source_id, member_path), lambda: _member(case_id, source_id, member_path))


def _case_members(case_id, revision):
    """{flow_id: {(source_id, member_path)}} for the case, cached like members."""
    from . import db
    if revision is None or getattr(db._transaction_state, "depth", 0):
        return None

    def compute():
        # Most flows of a case lie in one member: those of a member share one set.
        index, shared = {}, {}
        with db.raw_rows("""select distinct fs.flow_id,fs.source_id,r.member_path from flow_sources fs
                join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
                where fs.case_id=?""", [case_id]) as rows:
            for row in rows:
                flow_id, member = str(row["flow_id"]), (row["source_id"], row["member_path"])
                found = frozenset({*index.get(flow_id, ()), member})
                index[flow_id] = shared.setdefault(found, found)
        return index
    return _cached(case_id, revision, None, compute)


def _ledger_segments(case_id, flow_ids):
    """Read complete member chains even when a caller asks about a short interval."""
    from . import db

    ids = sorted({int(value) for value in flow_ids})
    if not ids:
        return None, {}, set(), {}
    state = db.q_raw("select revision from analysis_state where case_id=?", [case_id])
    revision = state[0]["revision"] if state else None
    wanted = {str(value) for value in ids}
    index = _case_members(case_id, revision)
    if index is None:
        members = {(row["source_id"], row["member_path"]) for row in db.q_raw("""select distinct fs.source_id,r.member_path
            from flow_sources fs
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""", [case_id, ids])}
    else:
        members = {member for flow_id in wanted for member in index.get(flow_id, ())}
    places, breaks, segments = {}, set(), {}
    for source_id, member_path in sorted(members):
        found, broken, timelines = _cached_member(case_id, revision, source_id, member_path)
        for flow_id in wanted & found.keys():
            pairs, sources = places.get(flow_id, ((), ()))
            places[flow_id] = ((*pairs, *found[flow_id]), (*sources, source_id))
            segments.update((scope, timelines[scope]) for scope, _ in found[flow_id] if scope in timelines)
        breaks |= broken & wanted
    return revision, places, breaks, segments


def ledger_evidence(case_id, flow_ids):
    """Chain evidence of stored flows, read from their complete source members.

    A stream is one retained member's own-account, single-currency rows in
    physical order; every active record there takes part (pending ones as
    breakpoints), whatever subset the caller asked about. Results are cached
    per member and case analysis revision outside write transactions.
    """
    revision, places, breaks, segments = _ledger_segments(case_id, flow_ids)
    withheld = (_withheld_segments(case_id, segments, statements)
                if segments and (statements := _cached(case_id, revision, "statements", lambda: _statements(case_id)))
                else set())
    result = {}
    for flow_id, (pairs, sources) in places.items():
        kept = [(scope, rank) for scope, rank in pairs if scope not in withheld]
        scopes, ranks = tuple(sorted({scope for scope, _ in kept})), {rank for _, rank in kept}
        base = {"policy": POLICY, "source_ids": sorted(set(sources)), "chain_break": flow_id in breaks}
        if not scopes:
            result[flow_id] = {**base, "balance_kind": "unknown", "posting_order": "", "order_scopes": []}
        elif len(ranks) == 1:
            result[flow_id] = {**base, "balance_kind": "post_book", "basis": BASIS, "posting_order": str(next(iter(ranks))),
                               "order_scopes": list(scopes), "order_basis": BASIS}
        else:
            result[flow_id] = {**base, "balance_kind": "post_book", "basis": BASIS, "posting_order": "", "order_scopes": []}
    return result



def closed_rows(case_id, account, currency, start, end, *, after=True, opening=None):
    """The records of one own ledger from ``start`` to ``end`` in posting order when it is closed and gapless
    there, else None (P0-M; T-A).

    Every record of ``account``'s own ledger in ``currency`` written within
    [start, end] (by its written time), with the nearest record before that
    interval and, when ``after``, the nearest after it, must lie in one closed
    segment of the chain (``ledger_evidence``) at consecutive posting
    positions: no row is missing there, and none was hidden, unless rows
    netting to twice an amount the other way coincide (the chain's own
    accepted coincidence). A ledger with no balance column, a break, a
    pending row, a segment start or end inside the interval, or records of
    several members that no single segment orders is not closed (a break
    before the earlier neighbour only starts the segment). The rows come
    with the earlier neighbour first; read-only. A posting two joined exports print is read once (``_read_once``).

    ``opening``: a record (or records, one of them) that needs no earlier neighbour where the ledger has none. Its written balance less its amount
    is what the account held before it, whatever came earlier. It must be the first in posting order, with its way stated
    by its original and its balance an ordinary one, since no row before it confirms either (as ``closed_from``).
    There the posting numbers the source prints order the rows as well (``_numbered``)."""
    found = _span_rows(case_id, account, currency, start, end, after, whole=opening is None)
    if found is None:
        return None
    found = _read_once(case_id, found)
    if opening is not None:
        earlier = sum(row["trade_time"] < start for row in found.values())
        later = sum(row["trade_time"] > end for row in found.values())
        if max(earlier, later) > NEIGHBOUR_TIES or after and not later:
            return None
        if not earlier:
            rows = _opening_order(case_id, account, currency, found) if found else None
            return rows if rows and _opens(case_id, rows[0], opening) else None
    return _closed(found, ledger_evidence(case_id, found))


def _read_once(case_id, rows):
    """The records without those that repeat another of them: two exports proved one ledger each print a posting, and the
    join says which record repeats which. Two records not joined stay two, one held for a judgment too."""
    from . import db
    if not rows:
        return rows
    again = {row["flow_id"] for row in db.q_raw("""select flow_id from standing_ledger_leg_folds where case_id=? and held is null
        and leg<>flow_id and flow_id in (select unnest(?::bigint[])) and leg in (select unnest(?::bigint[]))""",
        [case_id, list(rows), list(rows)])}
    return {key: row for key, row in rows.items() if key not in again} if again else rows


# What comes after the rows that posting numbers order is read this far: their numbers and the next printed balance.
NUMBERED_REACH = 500
# A balance may be near while a second print of the same counter is much farther away.
# Refuse a proof if even this separate check cannot finish the last day.
NUMBERED_DAY_LIMIT = 4096


def _withheld_balance(case_id, ids):
    """An explicit counter orders entries. It cannot change what a balance measures."""
    from . import db
    statements = kept(case_id, "statements", lambda: _statements(case_id))
    if not statements:
        return False
    # A declaration may cover the numbered rows directly, even when no chain closes,
    # or reach them through another record of a continuous, retained segment.
    spans = {row["id"]: (account_key(row["self_account"]), row["currency"], [(*_wall_span(row), row["id"])])
             for row in db.q_raw("""select id,self_account,currency,trade_time,trade_time_utc from flows
                 where case_id=? and id in (select unnest(?::bigint[])) and trade_time is not null""", [case_id, ids])}
    if _withheld_segments(case_id, spans, statements):
        return True
    _, _, _, chains = _ledger_segments(case_id, ids)
    return bool(_withheld_segments(case_id, chains, statements))


def _opening_order(case_id, account, currency, found):
    """A physical export may happen to close in another order at a tied time.

    Never reverse a declared order to make the opening balance fit. Use the
    numbered proof when it disagrees with a comparable counter. A later
    unrelated break cannot veto an already independent balance proof.
    A partial counter can rule an order out, never supply a missing step.
    """
    rows = _closed(found, ledger_evidence(case_id, found))
    if not rows:
        return _numbered(case_id, account, currency, found)
    if len({row["trade_time"] for row in rows}) == len(rows):
        return rows
    from . import event_resolution
    notes = event_resolution.ledger_metadata(case_id, list(found))
    last = {}
    for row in rows:
        note = notes.get(str(row["id"])) or {}
        if note.get("conflict"):
            return None
        if not note.get("posting_order") or note.get("order_basis") == BASIS:
            continue
        number = int(note["posting_order"])
        for scope in note.get("order_scopes", ()):
            key = scope, row["trade_time"].date()
            if key in last and number <= last[key]:
                return _numbered(case_id, account, currency, found)
            last[key] = number
    return rows


def _numbered(case_id, account, currency, found):
    """The first records of a ledger in the order of the posting numbers their source prints, where every balance follows
    from the one before, else None. Balances of so short a book may close both ways (0, 100, 0 as well as 100, 0, 100), so
    they prove no order (``analyse``); beside numbers without a gap they show that no row is missing. The next balance the
    ledger prints must follow from the last of them, and no number may come twice on one day: else it is no one counter."""
    from . import db, event_resolution, scoped_flows
    later = db.q_raw(f"""select id,payer_account,payee_account,self_account,amount,balance,trade_time
        from {scoped_flows.of(case_id, [account])} where self_account=? and currency=? and trade_time>?
        order by trade_time,id limit ?""", [account, currency, max(row["trade_time"] for row in found.values()), NUMBERED_REACH + 1])
    # Not read to the end of the ledger: the last moment read may be cut, and what comes after it is not known.
    rest = []
    if cut := len(later) > NUMBERED_REACH:
        boundary = later[-1]["trade_time"]
        later = [row for row in later if row["trade_time"] < boundary]
        if any(row["trade_time"].date() == boundary.date() for row in (*found.values(), *later)):
            rest = db.q_raw(f"""select id,trade_time from {scoped_flows.of(case_id, [account])}
                where self_account=? and currency=? and trade_time>=? and cast(trade_time as date)=? limit ?""",
                [account, currency, boundary, boundary.date(), NUMBERED_DAY_LIMIT + 1])
            if len(rest) > NUMBERED_DAY_LIMIT:
                return None
            rest = list(_read_once(case_id, {int(row["id"]): row for row in rest}).values())
    later = list(_read_once(case_id, {int(row["id"]): row for row in later}).values())
    notes = event_resolution.ledger_metadata(case_id, [*found, *(int(row["id"]) for row in (*later, *rest))])
    read = [notes.get(str(key)) or {} for key in found]
    if not all(note.get("posting_order") and note.get("order_scopes") and note.get("order_basis") != BASIS
               and not note.get("conflict") and not note.get("chain_break") for note in read) or not set.intersection(
                   *(set(note["order_scopes"]) for note in read)):
        return None
    ranked = sorted((int(note["posting_order"]), key) for key, note in zip(found, read))
    if [rank for rank, _ in ranked] != list(range(ranked[0][0], ranked[0][0] + len(ranked))):
        return None
    rows = [found[key] for _, key in ranked]
    moves = [_moves(row) for row in rows]
    if any(row["balance"] is None or len(move) != 1 for row, move in zip(rows, moves)) or any(
            late["trade_time"] < early["trade_time"] or Decimal(early["balance"]) + move[0] != Decimal(late["balance"])
            for early, late, move in zip(rows, rows[1:], moves[1:])):
        return None
    numbers, scope = set(), set.intersection(*(set(note["order_scopes"]) for note in read))
    for row in (*rows, *later, *rest):
        note = notes.get(str(row["id"])) or {}
        if note.get("conflict"):
            return None
        if note.get("posting_order") and note.get("order_basis") != BASIS and scope & set(note.get("order_scopes") or ()):
            number = row["trade_time"].date(), int(note["posting_order"])
            if number in numbers:
                return None
            numbers.add(number)
    if not _leads_on(Decimal(rows[-1]["balance"]), later, cut, notes):
        return None
    # Only use statements and headings about the proof, through the whole first
    # later instant with a printed balance. A later unrelated segment is immaterial.
    until = next((row["trade_time"] for row in later if row["balance"] is not None), None)
    required = [*found, *(int(row["id"]) for row in later if until is None or row["trade_time"] <= until)]
    if off_chain(case_id, required) or _withheld_balance(case_id, required):
        return None
    return rows


def _leads_on(balance, later, cut, notes):
    """Whether the next moment that prints a balance follows from this one, every row of it and of those before it moved
    in some order. A ledger that ends without printing one contradicts nothing. Where the reading stops before
    (``cut``, a moment of too many rows, too many values possible), a later balance may contradict it: no proof."""
    from itertools import groupby
    held = {balance}
    for _, rows in groupby(later, key=lambda row: row["trade_time"]):
        rows = list(rows)
        if len(rows) > 8:
            return False
        # A tied moment is unordered only to the extent the source leaves it so.
        # A balance can corroborate an explicit order, never reverse it.
        before = [set() for row in rows]
        declared = {}
        for at, row in enumerate(rows):
            note = notes.get(str(row["id"])) or {}
            if note.get("posting_order") and note.get("order_basis") != BASIS:
                declared[at] = int(note["posting_order"]), set(note.get("order_scopes") or ())
        for at, (rank, scopes) in declared.items():
            before[at] = {other for other, (number, origins) in declared.items()
                          if origins & scopes and number <= rank and other != at}
        states = {(value, frozenset(range(len(rows)))) for value in held}
        printed = any(row["balance"] is not None for row in rows)
        for _ in rows:
            states = {(value + move, left - {at}) for value, left in states
                      for at in left if before[at].isdisjoint(left) for move in _moves(rows[at])
                      if rows[at]["balance"] is None or value + move == Decimal(rows[at]["balance"])}
        held = {value for value, _ in states}
        if printed:
            return bool(held)
        if len(held) > 64:
            return False
    return not cut


def _opens(case_id, row, opening):
    """Whether a ledger's first record says by itself what the account held before it, none of it owed. Its way is stated
    by a flag or column, or by the payer, the payee and the own account written side by side."""
    moves, key = _moves(row), int(row["id"])
    return (key in ({int(opening)} if isinstance(opening, int) else set(opening)) and row["balance"] is not None and len(moves) == 1
            and Decimal(row["balance"]) - moves[0] >= 0
            and (key in _written_ways(case_id, [key])[0] or _parties_written(case_id, key)) and not off_chain(case_id, [key]))


def _parties_written(case_id, flow_id):
    from . import db
    found = {row["basis"] for row in db.q_raw("""select json_extract_string(r.details_json,'$.direction_basis') basis
        from import_records r join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        where s.case_id=? and s.flow_id=?""", [case_id, flow_id])}
    return found == {"explicit_parties"} and not read_from_balances(case_id, [flow_id])


# Records at the nearest time outside an interval, read whole: past this many the span is not read as closed.
NEIGHBOUR_TIES = 64


def _span_rows(case_id, account, currency, start, end, after=True, *, whole=True):
    """{flow_id: row} of closed_rows' interval with every record at the nearest earlier (and later) time, or
    None when there is none on a side or too many tie there: ties at a neighbouring time are read whole and
    ordered by the chain, never by ID. With ``whole`` false (closed_spans' merged read) a missing or
    crowded side is returned as found, up to NEIGHBOUR_TIES + 1 ties, and each span judges its own sides."""
    from . import db, scoped_flows

    # Keep one extra row on each side to detect a crowded nearest time, then
    # discard all farther times. The order within a tie never decides a posting.
    # The account's ledger is read once for the three.
    sides = [(1, "<", start, "desc")] + ([(2, ">", end, "asc")] if after else [])
    found = db.q_raw(f"""with ledger as materialized (
            select id,payer_account,payee_account,self_account,amount,balance,trade_time from {scoped_flows.of(case_id, [account])}
            where self_account=? and currency=? and trade_time is not null)
        select *,0 _side from ledger where trade_time between ? and ?""" + "".join(
        f" union all (select *,{side} from ledger where trade_time {comparison} ? order by trade_time {order} limit ?)"
        for side, comparison, _, order in sides),
        [account, currency, start, end, *(value for _, _, bound, _ in sides for value in (bound, NEIGHBOUR_TIES + 1))])
    split = {side: [] for side in range(3)}
    for row in found:
        split[row.pop("_side")].append(row)
    rows = {int(row["id"]): row for row in split[0]}
    for side, _, _, order in sides:
        near = split[side]
        if near:
            nearest = (max if order == "desc" else min)(row["trade_time"] for row in near)
            near = [row for row in near if row["trade_time"] == nearest]
        if whole and (not near or len(near) > NEIGHBOUR_TIES):
            return None
        rows.update((int(row["id"]), row) for row in near)
    return rows


def _closed(rows, evidence):
    """closed_rows' answer for its rows and their chain evidence: the rows in posting order, or None."""
    if {str(key) for key in rows} - evidence.keys():
        return None
    scopes, ranked = None, []
    for flow_id, row in rows.items():
        item = evidence[str(flow_id)]
        if not item.get("posting_order") or not item.get("order_scopes"):
            return None
        scopes = set(item["order_scopes"]) if scopes is None else scopes & set(item["order_scopes"])
        ranked.append((int(item["posting_order"]), row))
    ranked.sort(key=lambda pair: pair[0])
    ranks = [rank for rank, _ in ranked]
    if not scopes or ranks != list(range(ranks[0], ranks[0] + len(ranks))):
        return None
    return [row for _, row in ranked]


def closed_spans(case_id, spans):
    """closed_span for each (account, currency, start, end) of ``spans``, the nearest records on both
    sides included, reading each ledger's records once (from the earliest start to the latest end of its
    spans, with the ties at the nearest time outside) and the chain evidence of all of them at once. The
    same test serves the three-day same-pair rule and any later program proof of a pair."""
    from bisect import bisect_left, bisect_right
    by_ledger = {}
    for account, currency, start, end in spans:
        low, high = by_ledger.get((account, currency), (start, end))
        by_ledger[account, currency] = (min(low, start), max(high, end))
    ledgers = {key: _span_rows(case_id, *key, low, high, whole=False) for key, (low, high) in by_ledger.items()}
    ids = {flow_id for rows in ledgers.values() if rows for flow_id in rows}
    evidence = ledger_evidence(case_id, ids) if ids else {}
    timelines = {}
    for key, rows in ledgers.items():
        if rows:
            ordered = sorted(rows.values(), key=lambda row: (row["trade_time"], int(row["id"])))
            timelines[key] = ([row["trade_time"] for row in ordered], ordered)
    answers = []
    for account, currency, start, end in spans:
        if (account, currency) not in timelines:
            answers.append(False)
            continue
        clocks, ordered = timelines[account, currency]
        first, last = bisect_left(clocks, start), bisect_right(clocks, end)
        if first == 0 or last == len(clocks):
            answers.append(False)
            continue
        # Every record at the nearest earlier and later time, read whole; too many ties there is not closed.
        before = bisect_left(clocks, clocks[first - 1])
        beyond = bisect_right(clocks, clocks[last])
        if first - before > NEIGHBOUR_TIES or beyond - last > NEIGHBOUR_TIES:
            answers.append(False)
            continue
        first, last = before, beyond
        rows = {int(row["id"]): row for row in ordered[first:last]}
        answers.append(_closed(rows, evidence) is not None)
    return answers


def closed_span(case_id, account, currency, start, end):
    """closed_spans for one interval."""
    return closed_spans(case_id, [(account, currency, start, end)])[0]


# The most records of one undecided time a chain by time weighs in every order.
TIE_ORDERS = 6
# The most records of a ledger rebuilt from its balances to answer for more than that: a larger one is not closed there.
REBUILT_ROWS = 200_000


# Also used by the trace window. A journal row with no usable time
# is absent from effective_flows but can compete with any covered period.
UNTIMED_SQL = """select json_extract_string(r.details_json,'$.source_ledger_evidence') evidence
        from import_records r join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
        where op.active is distinct from false and r.case_id=? and r.disposition='unresolved' and r.reason_code in ('missing_time','invalid_time')"""


def untimed_records(rows):
    for row in rows:
        if not row["evidence"]:
            continue
        try:
            details = json.loads(row["evidence"])
        except (TypeError, ValueError):
            continue
        if isinstance(details, dict) and isinstance(details.get("row"), dict):
            yield details["row"]


def owed_ledgers(case_id, *, account_claims=None, same_side=None):
    """The (account, currency) ledgers whose balances are proved to be the debt.

    A source names the book a credit card or other liability ledger (``source_book_kind``), and every record of the
    ledger, from all its sources and in the order of the written times, joins the next when a payment out raises
    the balance and a receipt lowers it. The name alone proves nothing: many such books write the balance as money
    held, a debt being negative. Nor do the balances alone. Left out, and read as before, is a ledger

    - that could be money held too, whole or with one record missing;
    - with a gap, or with two records alike in time, amount, direction and balance;
    - with a record without a time, balance or direction, or a balance a statement says is no book balance;
    - where the records whose way is written, not told by those balances (``_written_ways``), do not show it alone."""
    from . import db
    named = {(row["account"], row["currency"]) for row in db.q_raw(f"""with marked as (
            select s.flow_id from import_records r
            join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
            join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            where r.case_id=? and op.active is distinct from false and contains(r.details_json,?)
              and json_extract_string(r.details_json,?)=?)
        select distinct self_account account,currency from {db.case_flows(case_id)}
        where case_id=? and id in (select flow_id from marked)""",
        [case_id, f'"{BOOK_KIND_FIELD}"', f"$.{BOOK_KIND_FIELD}", LIABILITY_BOOK, case_id]) if row["account"]}
    if not named:
        return frozenset()
    timelines, _, undated, withheld, reach = _movement_index(
        case_id, named, account_claims=account_claims, same_side=same_side)

    def owed(key):
        rows = timelines.get(key, ([], []))[1]
        if key in undated or not 2 <= len(rows) <= REBUILT_ROWS or any(
                row["balance"] is None or len(_moves(row)) > 1 or row["id"] in withheld for row in rows):
            return False
        posted = [ledger_sequences.Row(row["id"], *reach(row), _moves(row), Decimal(row["balance"])) for row in rows]
        if len({(row.start, row.end, row.moves, row.balance) for row in posted}) < len(posted):
            return False  # one record printed twice, or two: the balances cannot say

        def loose(sign, rows=posted):
            """How many of ``rows`` start, in whatever order, from a balance no record left: one, the first, if all join."""
            started = Counter(row.balance - sign * row.moves[0] for row in rows)
            return (started - Counter(row.balance for row in posted)).total()
        # Money held that lacks one record has two. Where it may join so, even in an order the clocks rule out, the
        # writing is not told: a few round amounts with one of them missing can join as a debt by chance.
        if loose(1) <= 2 or loose(-1) > 1:
            return False
        # A way read from these balances agrees with whatever they were taken for, and so may a sign read as a card's
        # writes it: the rows whose way is written must deny money held by themselves.
        plain, worded = _written_ways(case_id, [row.key for row in posted])
        if loose(1, [row for row in posted if row.key in plain | worded]) <= 2 or loose(
                1, [row for row in posted if row.key in plain]) < 2:
            return False
        ledger = ledger_sequences.rebuild(posted, liability=True)
        return len(ledger.stretches) == 1 and all(
            proof.stretch is not None and proof.same_as is None for proof in ledger.proofs.values())

    return frozenset(key for key in named if owed(key))


# A card's bill writes spending as plus and a deposit as minus: these words with a plus are the first kind. A repayment
# with a minus (还款) is written alike by an account that pays a loan; interest (利息) is received by one.
_SPENT = re.compile("消费|取现|年费|手续费")


def _written_ways(case_id, flow_ids):
    """(plain, worded) of these records: those whose way a flag, a column of its own or a plus beside the word for
    spending states, and those whose way a sign states beside another word than interest. A sign is read as a card's
    bill writes it only in a book named as one (``source_book_named_by``). Every other way
    (direction_basis) is left out: it is told by balances or by the reading of a whole table."""
    from . import db
    plain, worded, signed = set(), set(), f"$.{SIGNED_AMOUNT_FIELD}"
    for row in db.q_raw("""select f.id,f.self_account=f.payer_account paid,concat_ws(' ',f.summary,f.channel) words,
                json_extract_string(r.details_json,'$.direction_basis') basis,
                coalesce(json_extract_string(r.details_json,?),'') signed,
                json_extract_string(r.details_json,?) named
            from import_records r join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            join flows f on f.case_id=s.case_id and f.id=s.flow_id
            where f.case_id=? and f.id in (select unnest(?::bigint[]))""", [signed, f"$.{BOOK_NAMED_FIELD}", case_id, flow_ids]):
        if row["basis"] in ("explicit_direction", "split_amount"):
            if not row["signed"].startswith("-"):  # a negative beside a flag is read by the rest of its table
                plain.add(row["id"])
        elif row["basis"] == "source_card_action" and row["named"] and "利息" not in row["words"]:
            spent = row["paid"] and _SPENT.search(row["words"])
            (plain if spent else worded).add(row["id"])
    told = read_from_balances(case_id, flow_ids)
    spent, actions = written_card_actions(case_id, flow_ids)
    return (plain - told) | spent, (worded - told) | actions


def written_card_actions(case_id, flow_ids):
    """Return spending and other independently stated actions on a named card bill.

    The running balance can supply direction in the receipt. Only the separately
    recorded bank action and matching signed amount can witness it here. Reject
    incomplete or contradictory support, even when another source qualifies.
    """
    from . import db, table_amount_sign as sign
    if not flow_ids:
        return set(), set()
    rows = db.q_raw("""with picked as materialized (
            select flow_id,source_id,source_row from flow_sources
            where case_id=$2 and flow_id in (select unnest($3::bigint[]))),
        -- The notes of these rows alone: a single source can hold the whole case.
        noted as materialized (
            select source_id,record_no,disposition,details_json from import_records
            where case_id=$2 and (source_id,record_no) in (select source_id,source_row from picked)),
        sides as (
            select f.id,f.amount,f.self_account=f.payer_account paid,
                f.self_account=f.payee_account received,trim(f.summary) words,
                r.disposition='imported' and op.active is true
                    and json_extract_string(i.readings_json,'$.amount_sign')='amount-sign-reading-v35'
                    and json_extract_string(r.details_json,'$.source_book_kind')='liability'
                    and json_extract_string(r.details_json,'$.source_book_named_by')='title'
                    and json_extract_string(r.details_json,'$.direction_basis') in
                        ('source_running_balance','same_entry_book_balances','source_amount_sign')
                    and not json_exists(r.details_json,'$.balance_chain_basis')
                    and not json_exists(r.details_json,'$.amount_sign_question')
                    and not json_exists(r.details_json,'$.reversal_role') eligible,
                json_extract_string(r.details_json,$1) card_side,
                json_extract_string(r.details_json,'$.source_signed_amount') signed_cell
            from flows f join picked s on s.flow_id=f.id
            left join import_sources i on i.case_id=f.case_id and i.source_id=s.source_id
            left join import_source_operations op on op.case_id=f.case_id and op.source_id=s.source_id
            left join noted r on r.source_id=s.source_id and r.record_no=s.source_row
            where f.case_id=$2)
        select id, bool_and(paid and words in ('消费','取现','年费','手续费')) spent
        from sides group by id
        having bool_and(coalesce(eligible and paid<>received and amount>0
            and regexp_full_match(signed_cell,'[+-]?[0-9]+([.][0-9]{1,2})?')
            and try_cast(signed_cell as decimal(38,2))=case when paid then amount else -amount end
            and ((paid and card_side='out' and words in ('消费','取现','年费','手续费','分期'))
                or (received and card_side='in' and words='还款')),false))""",
        [f"$.{sign.CARD_ACTION_SIDE}", case_id, sorted(flow_ids)])
    return ({r["id"] for r in rows if r["spent"]}, {r["id"] for r in rows if not r["spent"]})


def closed_by_time(case_id, spans, *, account_claims=None, named_pairs=None, same_side=None, index=None, rebuilt=None,
                   wide=False, owed=frozenset(), excused=frozenset()):
    """For each (account, currency, start, end) of ``spans``: whether the account's own ledger in that
    currency chains by its balances, record by record, in the order of the records' own times, from the
    nearest record before ``start`` to the nearest after ``end`` (P0-M v21, ruling of 2026-12-11: W5, closed
    in time order). Records of several source files make one ledger. Overlapping time intervals leave
    some orders open, but a chain must close in an order possible for every written interval: each
    balance is the previous one moved by the amount. Not closed: no record on a side,
    outermost records of one undecided time that come back to where they began (``_round``) with none beyond them,
    a record with no balance, two records alike in time, amount, direction and balance (a repeated row,
    left to the same-side rule), more than TIE_ORDERS records of one undecided time that the ledger rebuilt
    from its balances (``ledger_sequences``) does not answer closed, or a gap, including
    one another ledger exposes despite the balances closing. ``index``: the ``_movement_index`` of these
    ledgers, when the caller keeps it for several questions, and ``rebuilt`` a dict kept with it, for the
    ledger rebuilt last: whole, since a record that states only its day or minute may stand in a span it is
    not written in, and once for all its spans. ``wide``: what another ledger exposes counts as far as the two
    outer records, whose balances carry the chain across all that lies between them, and the clocks' tolerance.
    ``owed``: the ``owed_ledgers``, whose balances rise with a payment out; every other ledger is read as money held.
    ``excused``: records of other books whose movement the ledger has at another time, as the caller knows."""
    by_ledger = {(account, currency) for account, currency, _, _ in spans}
    index = index or _movement_index(case_id, by_ledger, account_claims=account_claims, same_side=same_side)
    timelines, intervals, undated, withheld, reach = index
    rebuilt = {} if rebuilt is None else rebuilt

    def index_of(key):
        return (*timelines.get(key, ([], [])), reach, intervals.get((key, "own"), ()))

    def closed(key, start, end):
        ledger = rebuilt_ledger(case_id, key, index, rebuilt, owed=key in owed)
        return ledger is not None and ledger.span(start, end).state == ledger_sequences.CLOSED

    answers = [False] * len(spans)
    # One ledger after another: only one is kept rebuilt.
    for number in foreground.steps(sorted(range(len(spans)), key=lambda number: spans[number][:2])):
        account, currency, start, end = spans[number]
        key = account, currency
        clocks, ordered = timelines.get(key, ([], []))
        before, first, last, beyond = _around(index_of(key), start, end)
        if key in undated or before == first or last == beyond:
            continue
        rows = ordered[before:beyond]
        outer = _runs(rows, reach)
        if _round(outer[0]) or _round(outer[-1]):
            continue
        # The three-day rule has separately verified the two original IDs by
        # number. Reserve both slots for this span only: neither can cover
        # another movement. Both remain in the balance chain.
        reserved = {*(named_pairs[number // 2] if named_pairs else ()), *excused}
        low, high = start, end
        if wide:
            from .mirror_pairs import TOLERANCE, _clamped
            low = min(start, _clamped(clocks[before], -TOLERANCE))
            high = max(end, _clamped(max(reach(row)[1] for row in ordered[last:beyond]), TOLERANCE))
        answers[number] = (not any(row["id"] in withheld for row in rows)
                           and _chains_by_time(rows, [reach(row) for row in rows], TIE_ORDERS, lambda: closed(key, start, end),
                                               key in owed)
                           and not _missing_movements(key, low, high, rows, intervals, reserved))
    return answers


def lacks_the_row(index, key, start, end, moved, *, owed=False):
    """Whether the ledger's own balances miss just the movement ``moved`` (out below zero) between the nearest record
    before ``start`` and the nearest after ``end``, in one place: not where the order of the records is open, or one stands twice.
    ``index``: the ``_movement_index`` of the ledger."""
    timelines, intervals, undated, withheld, reach = index
    clocks, ordered = timelines.get(key, ([], []))
    before, first, last, beyond = _around((clocks, ordered, reach, intervals.get((key, "own"), ())), start, end)
    rows = ordered[before:beyond]
    if (key in undated or before == first or last == beyond or len(_runs(rows, reach)) < len(rows)
            or any(row["balance"] is None or row["id"] in withheld or len(_moves(row)) > 1 for row in rows)):
        return False
    way = -1 if owed else 1
    gaps = [way * (Decimal(row["balance"]) - Decimal(last["balance"])) - _moves(row)[0] for last, row in zip(rows, rows[1:])]
    return [gap for gap in gaps if gap] == [moved]


def _around(ledger, start, end):
    """(before, first, last, beyond): places in one ledger's records, in time order. From ``first`` to ``last`` stand
    those whose written times reach into [start, end], with all whose times overlap theirs; from ``before`` and to
    ``beyond`` those next to them, again whole: a record that states only its day may stand before or after any of
    its day. One written to the second stands at its clock against ``start``, which a caller may set just past it.
    Outer records that come back to where they began (``_round``) fix no balance: those next to them are taken too.
    ``ledger``: the clocks, the records, ``reach`` and the widths of the written times."""
    from bisect import bisect_left, bisect_right
    from .mirror_pairs import DAY, _clamped
    clocks, ordered, reach, widths = ledger
    width = max(widths, default=DAY)

    def back(place, stamp, least=timedelta(0)):
        """The first record from which on the written times overlap up to ``stamp``, the time of record ``place``.
        ``least``: how wide the written time of one must be to reach a ``stamp`` that is no record's."""
        while (found := next((number for number in range(bisect_left(clocks, _clamped(stamp, -width)), place)
                              if (ends := reach(ordered[number]))[1] >= stamp and ends[1] - ends[0] >= least), None)) is not None:
            place, stamp, least = found, clocks[found], timedelta(0)
        return place

    def on(place, read):
        """The place past every record whose written time overlaps those from ``read`` to ``place``."""
        while read < place:
            read, place = place, max(place, bisect_right(clocks, max(reach(row)[1] for row in ordered[read:place])))
        return place

    first, last = back(bisect_left(clocks, start), start, timedelta(seconds=1)), bisect_right(clocks, end)
    last = on(last, first)
    before = back(first - 1, clocks[first - 1]) if first else 0
    beyond = on(last + 1, last) if last < len(clocks) else last
    place = first
    while 0 < before < place and _round(ordered[before:place]):
        before, place = back(before - 1, clocks[before - 1]), before
    place = last
    while place < beyond < len(clocks) and _round(ordered[place:beyond]):
        beyond, place = on(beyond + 1, beyond), beyond
    return before, first, last, beyond


def _round(run):
    """Whether records of one undecided time may come back to the balance they began with: any of them may then be
    first, so its balances do not say which one the ledger held before or after them."""
    return len(run) > 1 and (any(len(_moves(row)) > 1 for row in run) or not sum(_moves(row)[0] for row in run))


def broken_by_time(spans, index, unread, *, owed):
    """For each (account, currency, start, end): whether the ledger's own balances prove that it lacks a row there,
    from the nearest record before ``start`` to the nearest after ``end`` as far as the ledger goes.

    They do when they follow the amounts somewhere, and no order at all, in or out of time, carries them all from the
    balance before the first records to the one after the last. Read apart from each other are the stretches either
    side of what proves nothing: records of one undecided time that hold one with no balance or no direction, two
    alike, one a statement contradicts, or more than TIE_ORDERS; and a step that a row of another amount, which the import could
    not enter, may fill (``unread(number, low, high)``: whether span ``number`` has one between two times). ``index``:
    the ``_movement_index`` of these ledgers. ``owed``: the ``owed_ledgers``, whose balances a payment out raises."""
    timelines, intervals, undated, withheld, reach = index
    answers, windows, read = [], [], Counter()
    for account, currency, start, end in foreground.steps(spans):
        key = account, currency
        clocks, ordered = timelines.get(key, ([], []))
        outer, first, last, beyond = _around((clocks, ordered, reach, intervals.get((key, "own"), ())), start, end)
        windows.append(None if key in undated or first == last else (key, outer, beyond))
        if windows[-1]:
            read[key] += beyond - outer
    # A ledger that its windows would read more than once is followed once from end to end first.
    followed = {key: _Followed(timelines[key][1], withheld, reach, -1 if key in owed else 1)
                for key, rows in read.items() if rows > len(timelines[key][1])}
    for number, window in enumerate(foreground.steps(windows)):
        if window is None or window[0] in followed and followed[window[0]].whole(*window[1:]):
            answers.append(False)
            continue
        key, outer, beyond = window
        ordered = timelines[key][1]
        stretches, before = [[]], None
        for run in _runs(ordered[outer:beyond], reach):
            plain = _plain(run, withheld)
            if not plain or before is not None and unread(number, before, run[-1]["trade_time"]):
                stretches.append([])
            if plain:
                stretches[-1].append(run)
            before = run[0]["trade_time"]
        way = -1 if key in owed else 1
        steps = [[[(row["balance"] - way * moved, row["balance"]) for row in run for moved in _moves(row)] for run in runs]
                 for runs in stretches if runs]
        answers.append(any({old for run in runs for old, _ in run} & {new for run in runs for _, new in run} for runs in steps)
                       and not all(map(_one_path, steps)))
    return answers


def _plain(run, withheld):
    """Whether the balances of these records of one undecided time may be followed (``broken_by_time``)."""
    return (len(run) <= TIE_ORDERS and not any(
                row["id"] in withheld or row["balance"] is None or len(_moves(row)) > 1 for row in run)
            and len({(_moves(row), row["balance"]) for row in run}) == len(run))


class _Followed:
    """One ledger's records followed once in one order that carries its balances on, as far as there is one.

    Every stretch of a window whose records all follow each other in that order has an unbroken way (``_one_path``),
    wherever ``unread`` divides it, so that nothing is proven to be missing there. Of any other window this says nothing."""
    def __init__(self, ordered, withheld, reach, way):
        # By the run that begins at each place: how many runs have no order of their own, and how many do not follow
        # the plain run before them, up to it.
        self.runs, self.orderless, self.apart = {}, [0], [0]
        place, at = 0, None
        for run in foreground.steps(_runs(ordered, reach)):
            self.runs[place] = len(self.runs)
            place += len(run)
            orderless = apart = False
            if any(row["amount"] is None for row in run):
                orderless, at = True, None  # Old cases hold some. Only a window that reaches one has to read it.
            elif _plain(run, withheld):
                steps = [(row["balance"] - way * _moves(row)[0], row["balance"]) for row in run]
                end = _walked(steps, at)
                if end is None and at is not None:
                    apart, end = True, _walked(steps, None)
                orderless, at = end is None, end
            else:
                at = None
            self.orderless.append(self.orderless[-1] + orderless)
            self.apart.append(self.apart[-1] + apart)
        self.runs[place] = len(self.runs)

    def whole(self, outer, beyond):
        """Whether the records from ``outer`` to ``beyond`` are whole runs that follow each other."""
        first, last = self.runs.get(outer), self.runs.get(beyond)
        return (first is not None and last is not None and first < last and self.orderless[first] == self.orderless[last]
                and self.apart[first + 1] == self.apart[last])


def _walked(steps, at):
    """The balance at which an order of all the steps (balance before, balance after) ends that starts from ``at``, or
    from anywhere when that is None; None when there is no such order."""
    if not steps:
        return at
    for number, (old, new) in enumerate(steps):
        if at is None or old == at:
            end = _walked(steps[:number] + steps[number + 1:], new)
            if end is not None:
                return end
    return None


def _one_path(runs):
    """Whether the runs' steps (balance before, balance after) make one unbroken way in some order, from a balance
    before the first run to one after the last: an Eulerian path between the two."""
    degree, parent = defaultdict(int), {}

    def root(value):
        while parent.setdefault(value, value) != value:
            parent[value] = value = parent[parent[value]]
        return value
    for old, new in (step for run in runs for step in run):
        degree[old] -= 1
        degree[new] += 1
        parent[root(old)] = root(new)
    starts, ends = {old for old, _ in runs[0]}, {new for _, new in runs[-1]}
    uneven = sorted((count, value) for value, count in degree.items() if count)
    return (len({root(value) for value in degree}) == 1 and
            (bool(starts & ends) if not uneven else [count for count, _ in uneven] == [-1, 1]
             and uneven[0][1] in starts and uneven[1][1] in ends))


def _runs(rows, reach):
    """The records, in time order, by runs whose written times overlap."""
    runs, latest = [], None
    for row in rows:
        low, high = reach(row)
        if latest is not None and low <= latest:
            runs[-1].append(row)
            latest = max(latest, high)
        else:
            runs.append([row])
            latest = high
    return runs


def rebuilt_ledger(case_id, key, index, rebuilt, *, owed=False):
    """The ledger of ``key`` (account, currency) in its ``_movement_index`` as its balances rebuild it
    (``ledger_sequences.Ledger``), or None past REBUILT_ROWS records. ``rebuilt`` keeps the last one asked for.
    ``owed``: its balances are a debt (``owed_ledgers``)."""
    name = case_id, *key, owed
    if name not in rebuilt:
        timelines, reach = index[0], index[4]
        ordered = timelines[key][1] if key in timelines else []
        rebuilt.clear()
        rebuilt[name] = ledger_sequences.rebuild((
            ledger_sequences.Row(row["id"], *reach(row), _moves(row),
                                 None if row["balance"] is None else Decimal(row["balance"]))
            for row in ordered), liability=owed) if len(ordered) <= REBUILT_ROWS else None
    return rebuilt[name]


def movement_rows(case_id, accounts, columns=()):
    """Every record of these ledgers, or of another naming one of them, by its account or a number it is written
    under; then, with no id, what the case states of other balances and of rows without a time."""
    from . import db, scoped_flows
    return db.q_raw(f"""with wanted as (select unnest(?::varchar[]) account), ledger as (
            select id,payer_account,payee_account,self_account,amount,balance,trade_time,trade_time_utc,currency,
                   raw_payer_account,raw_payee_account,raw_self_account,resolution_policy{"".join("," + name for name in columns)}
            from {scoped_flows.of_written(case_id, accounts)}
        ), numbers as (select distinct raw_self_account from ledger where self_account in (select account from wanted))
        select * from ledger where self_account in (select account from wanted)
             or payer_account in (select account from wanted) or payee_account in (select account from wanted)
             or raw_payer_account in (select * from numbers) or raw_payee_account in (select * from numbers)
        union all by name {_OTHER_BALANCES}
        union all by name {UNTIMED_SQL}""", [accounts, case_id, case_id])


def rows_about(rows, accounts):
    """Of the ``movement_rows`` of more ledgers, copies of those read for these accounts alone."""
    numbers = {row["raw_self_account"] for row in rows if row["id"] is not None and row["self_account"] in accounts} - {None}
    return [dict(row) for row in rows if row["id"] is None
            or not accounts.isdisjoint((row["self_account"], row["payer_account"], row["payee_account"]))
            or not numbers.isdisjoint((row["raw_payer_account"], row["raw_payee_account"]))]


def _movement_index(case_id, by_ledger, *, account_claims=None, same_side=None, records=None, numbers=None):
    """Index account and counterpart movements once, before judging any window. ``records``: the
    ``movement_rows`` of these ledgers, when the caller has read them; they are changed here.
    ``numbers``: those read as one book (mirror_relations.one_book). What is written of one is written of each; each
    keeps its own rows and balances."""
    from . import time_precision
    numbers = numbers or {}
    asked = defaultdict(list)
    for account, currency in by_ledger:
        asked[numbers.get(account, account), currency].append(account)
    # A third ledger may show a missing movement even when no row of the own ledger names it.
    # Read both in one batch, independently of any folds left over from the previous rebuild.
    books = defaultdict(list)
    if records is None:
        records = movement_rows(case_id, sorted({account for account, _ in by_ledger} | {
            number for number, first in numbers.items() if any((first, currency) in asked for _, currency in by_ledger)}))
    statements = [data for row in records if row["statement_json"]
                  and (data := read_statement(row["statement_json"])) is not None]
    undated = set()
    if account_claims is None and any(row["resolution_policy"] for row in records):
        from . import mirror_relations
        account_claims = mirror_relations.ledger_claims(case_id)[1]
    for item in untimed_records(records):
        if item.get("payer_account") == item.get("payee_account"):
            continue
        for side in ("payer_account", "payee_account"):
            raw = item.get(side)
            currency = item.get("currency") or ""
            if isinstance(raw, str) and isinstance(currency, str):
                undated.add((raw, currency))
                if account_claims and raw in account_claims:
                    undated.add((account_claims[raw], currency))
    for row in foreground.steps(records):
        if row["id"] is None:
            continue
        # Compare both ends of each movement on the verified ledger coordinates,
        # including a third book that writes only one of the accounts under review.
        if account_claims:
            for side in ("payer_account", "payee_account"):
                # A blank end is the other side of a move inside the account (own_transfers).
                if row[side]:
                    row[side] = account_claims.get(row["raw_" + side], row[side])
        own, currency = row["self_account"], row["currency"]
        # Between two numbers of one book both ends become one: the row keeps the way it went.
        row["book"], row["paying"] = own, own == row["payer_account"]
        for side in ("self_account", "payer_account", "payee_account") if numbers else ():
            row[side] = numbers.get(row[side], row[side])
        if row["trade_time"] is None:
            undated.update((account, currency) for account in (own, row["payer_account"], row["payee_account"]))
            continue
        if (own, currency) in by_ledger:
            books[(own, currency), "own"].append(row)
        if row["payer_account"] != row["payee_account"]:
            for account in (row["payer_account"], row["payee_account"]):
                if account != row["self_account"]:
                    basis = "utc" if row["trade_time_utc"] is not None else "unqualified"
                    for number in asked.get((account, currency), ()):
                        books[(number, currency), basis].append(row)
    undated |= {(number, currency) for account, currency in undated if numbers
                for number in asked.get((numbers.get(account, account), currency), ())}
    stamps = {int(row["id"]): row["trade_time"] for rows in books.values() for row in rows}
    days = {int(key) for key in time_precision.day_only(case_id, stamps)}
    minutes = {int(key) for key in time_precision.whole_minutes(case_id, stamps)}
    # Only the mirror caller supplies active same-side decisions. A copy
    # cannot erase a competing movement, a different balance or a clock
    # of different precision, even if a user linked the records. One of the two may leave
    # the counterparty out, and each may print the account under another of its numbers.
    # A row of another list of one book (``numbers``) stays in its own list, and speaks once against another ledger.
    copies, listed_again = set(), set()
    if same_side:
        affected = set(same_side) | set(same_side.values())
        by_id = {r["id"]: r for r in records if r["id"] in affected}
        fields = ("payer_account", "payee_account", "currency", "amount", "balance", "trade_time", "trade_time_utc")

        def listed(copy, kept):
            # A table of payers and payees states the kept row once more and names no book of its own.
            return (not copy["self_account"] and copy["balance"] in (None, kept["balance"])
                    and all(copy[name] == kept[name] for name in fields if name != "balance"))

        for key, kept in same_side.items():
            if not (key in by_id and kept in by_id and (key in days) == (kept in days) and (key in minutes) == (kept in minutes)):
                continue
            row, other = by_id[key], by_id[kept]
            if listed(row, other):
                copies.add(key)
            elif all(row[name] == other[name] or name in ("payer_account", "payee_account") and not (row[name] and other[name])
                     for name in fields):
                if row["book"] == other["book"]:
                    copies.add(key)
                elif (row["book"] and other["book"] and row["self_account"] == other["self_account"]
                      and all(row[name] == other[name] for name in fields)):
                    listed_again.add(key)

    def reach(row):
        stamp, flow_id = row["trade_time"], int(row["id"])
        if flow_id in days:
            return datetime.combine(stamp.date(), time.min), datetime.combine(stamp.date(), time.max)
        if stamp.microsecond:
            return stamp, stamp
        return stamp, stamp.replace(second=59, microsecond=999_999) if flow_id in minutes else stamp.replace(microsecond=999_999)

    # Within one precision both ends of the intervals are in the same order. Index each
    # separately so a single date-only record never forces every search to scan a whole day.
    timelines, intervals = {}, _Movements(lambda: defaultdict(list))
    intervals.first = numbers.get
    intervals.cards, intervals.words = _claimed_cards(case_id, [row for rows in books.values() for row in rows])
    for (key, basis), records in books.items():
        if gone := copies if basis == "own" else copies | listed_again:
            records = [row for row in records if row["id"] not in gone]
        if basis == "own":
            records.sort(key=lambda row: (row["trade_time"], int(row["id"])))
            timelines[key] = ([row["trade_time"] for row in records], records)
        for row in foreground.steps(records):
            low, high = reach(row)
            stamp = row["trade_time_utc"] if basis == "utc" else low
            movement = row["payer_account"], row["payee_account"], row["amount"]
            intervals[key, basis][high - low].append((stamp, movement, row["id"]))
        if basis != "own":
            for entries in intervals[key, basis].values():
                entries.sort(key=lambda entry: entry[0])

    # A statement can name just one raw account of a resolved ledger.
    # Veto precisely the spans using a covered record (including bookends).
    withheld = set()
    if statements:
        segments = {r["id"]: (account_key(r["raw_self_account"]), r["currency"], [(*reach(r), r["id"])])
                    for _, ordered in timelines.values() for r in ordered}
        withheld = _withheld_segments(case_id, segments, statements)
        # A statement can precede both bookends in the same continuous
        # segment. A real break still prevents it reaching the next segment.
        scopes = {(item["account"], item["currency"]) for item in statements}
        affected = [key for key, (own, unit, _) in segments.items() if (own, unit) in scopes]
        if affected:
            _, places, _, chains = _ledger_segments(case_id, affected)
            blocked = _withheld_segments(case_id, chains, statements)
            withheld.update(int(key) for key, (pairs, _) in places.items()
                            if any(scope in blocked for scope, _ in pairs))
    return timelines, intervals, undated, withheld, reach


class _Movements(defaultdict):
    """The movements of each ledger by clock. ``cards``: {number that keeps a node of its own, a card or a short
    number of two holders: the accounts the case's register or records state for it}; ``words``: {record that
    writes one of either: what it says of its two ends (``_Words``)}; ``first(number, number)``: the number that
    stands for the ledger's, where one ledger has several."""
    cards, words, first = {}, {}, {}.get

    def books(self, own, other, end):
        """Whether a ledger's record books the movement another book records: the ledger's own end the same, and
        at the other ``end`` a number stated for the other book's account. As others may hold that number too,
        the records must also say whose it is here: the same holder's name on both, or, where a name is
        missing, the number printed beside the account on the very row."""
        from . import account_keys
        from .account_identity import _holder_conflict, holder
        (_, _, movement, one), (_, _, transfer, two) = own, other
        left, right = movement[end], transfer[end]
        if movement[1 - end] != transfer[1 - end]:
            return False
        if right in self.cards.get(left, ()):
            number, beside = left, two
        elif left in self.cards.get(right, ()):
            number, beside = right, one
        else:
            return False
        one, two = self.words.get(one, _SILENT), self.words.get(two, _SILENT)
        names = one.names[end], two.names[end]
        if _holder_conflict(set(names)):
            return False
        return (all(counterparty.given(name, name=True) and holder(name)[0] for name in names)
                or (account_keys.spelling_key(number) or number) in self.words.get(beside, _SILENT).numbers[end])


# What a record says of its (payer, payee): their names and the numbers printed for each.
_Words = namedtuple("_Words", "names numbers")
_SILENT = _Words(("", ""), (frozenset(), frozenset()))


def _claimed_cards(case_id, records):
    """``cards`` and ``words`` of these records (``_Movements``)."""
    from . import account_keys, db
    ends = {end for row in records for end in (row["payer_account"], row["payee_account"]) if end}
    cards = defaultdict(set)
    for row in db.q_raw("""with claims as (select card,account from card_accounts where case_id=? and card<>account
                and card in (select unnest(?::varchar[])))
            select card,account from claims union select c.card,e.entity_id from claims c
            join resolution_entities e on e.case_id=? and e.account_number=c.account""", [case_id, sorted(ends), case_id]):
        cards[row["card"]].add(row["account"])
    if not cards:
        return {}, {}
    either = cards.keys() | set().union(*cards.values())
    asked = sorted({int(row["id"]) for row in records if not either.isdisjoint((row["payer_account"], row["payee_account"]))})
    # A name cell filled with a placeholder names nobody: the ledger's own holder is still the one it states.
    name = """coalesce(case when {given} then {side}_name end,case when self_account={side}_account then self_name end,'') {side}"""
    rows = db.q_raw("select id," + ",".join(
        name.format(side=side, given=counterparty.sql_given(side + "_name", name=True)) for side in ("payer", "payee"))
        + " from flows where case_id=? and id in (select unnest(?::bigint[]))", [case_id, asked])
    numbers = defaultdict(lambda: {"payer": set(), "payee": set()})
    for row in db.q_raw("""with asked as (select unnest(?::bigint[]) id)
            select c.flow_id id,case when c.own_account=f.payer_account then 'payer' when c.own_account=f.payee_account then 'payee' end role,
                    c.own_card number
                from flow_source_cards c join flows f on f.case_id=c.case_id and f.id=c.flow_id
                where c.case_id=? and c.flow_id in (select id from asked) and f.payer_account is distinct from f.payee_account
            union select flow_id,role,unnest([endpoint_card,endpoint_account]) from resolved_endpoints
                where case_id=? and flow_id in (select id from asked)
            union select flow_id,role,unnest([counter_card,counter_account]) from flow_counter_cards
                where case_id=? and flow_id in (select id from asked)""", [asked, case_id, case_id, case_id]):
        if row["role"] in ("payer", "payee") and row["number"]:
            numbers[row["id"]][row["role"]].add(account_keys.spelling_key(row["number"]) or row["number"])
    return dict(cards), {row["id"]: _Words((row["payer"], row["payee"]), tuple(
        frozenset(numbers[row["id"]][side]) for side in ("payer", "payee"))) for row in rows}


def _missing_movements(key, start, end, rows, intervals, reserved):
    """Other books recording a movement in the proof window need a possible booking here.
    An own row that writes the other book's card books that book's movement, though the card is no one's node.
    The window already includes W3's tolerance. Its two neighbours test the balance links only:
    a later gap beyond this window may affect a subsequent trace but not this pair."""
    from bisect import bisect_left, bisect_right
    from datetime import timedelta
    from .mirror_pairs import TOLERANCE, _BARE_AHEAD, _BARE_BEHIND, _clamped

    def overlapping(basis, lower, upper):
        for width, entries in intervals.get((key, basis), {}).items():
            first = bisect_left(entries, _clamped(lower, -width), key=lambda entry: entry[0])
            last = bisect_right(entries, upper, key=lambda entry: entry[0])
            for stamp, movement, flow_id in entries[first:last]:
                if flow_id not in reserved:
                    yield stamp, stamp + width, movement, flow_id

    # Bring each book's clock to this ledger's wall time, allowing all supported offsets
    # when just one side has an explicit zone. Do not infer an order across mixed clocks.
    offsets = {row["trade_time"] - row["trade_time_utc"] if row["trade_time_utc"] is not None else None
               for row in rows}
    if len(offsets) != 1:
        return True
    offset = offsets.pop()
    required = []
    for basis in ("unqualified", "utc"):
        if basis == "utc":
            early, late = (-_BARE_BEHIND, _BARE_AHEAD) if offset is None else (offset, offset)
        elif offset is not None:
            early, late = offset - _BARE_AHEAD, offset + _BARE_BEHIND
        else:
            early = late = timedelta()
        for low, high, movement, flow_id in overlapping(basis, _clamped(start, -late), _clamped(end, -early)):
            required.append((_clamped(low, early - TOLERANCE), _clamped(high, late + TOLERANCE), movement, flow_id))
    if not required:
        return False
    # A counterpart can be just outside the proof window. Each own row may explain only
    # one other-book record. No existing or about-to-be-made fold is used as evidence.
    own = defaultdict(list)
    lower, upper = min(item[0] for item in required), max(item[1] for item in required)
    for record in overlapping("own", lower, upper):
        own[record[2]].append(record)
    # In order of earliest deadline, consume the compatible own interval that ends first.
    # Swapping it with a later-ending match leaves the latter available to every later deadline.
    for slots in own.values():
        slots.sort(key=lambda record: record[1], reverse=True)

    def booked(slots, other, fits=lambda record: True):
        for index in reversed(range(len(slots))):
            if slots[index][0] <= other[1] and other[0] <= slots[index][1] and fits(slots[index]):
                slots.pop(index)
                return True
        return False

    required.sort(key=lambda item: item[1])
    # The rows that write the same ends first: what a card may stand for takes only what they leave.
    required = [other for other in required if not booked(own[other[2]], other)]
    if not required or not intervals.cards:
        return bool(required)
    left = defaultdict(list)
    for movement, slots in own.items():
        left[movement[2]] += slots
    for slots in left.values():
        slots.sort(key=lambda record: record[1], reverse=True)
    return not all(booked(left[other[2][2]], other, lambda record: intervals.books(record, other, int(other[2][0] == intervals.first(key[0], key[0]))))
                   for other in required)


def _paying(row):
    return row["paying"] if "paying" in row else row["self_account"] == row["payer_account"]


def _moves(row):
    """What the record may move its ledger's balance by: one signed amount, or either way where a move
    inside the account states no direction (own_transfers)."""
    amount = Decimal(row["amount"])
    if not row["payer_account"] and not row["payee_account"]:
        return amount, -amount
    return (-amount,) if _paying(row) else (amount,)


def read_from_balances(case_id, flow_ids=None):
    """The records whose direction, or amount, only the balances of their ledger tell: following those balances they
    prove no ledger whole. A row the ledger lacks may have turned the record's way, or hidden its amount.
    A flag turned with all the others of its ledger is none of them: one missing row turns no whole ledger, and
    each flag still states its row's way. But beside a reversal it may name the payment taken back.
    Of these ``flow_ids`` only, when they are given: a large case's journal is slow to read through."""
    from . import db, own_transfers
    told = """(contains(r.details_json,'"balance_chain_basis"') or regexp_matches(r.details_json,
            '"direction_basis": ?"(source_running_balance|balance_chain|source_flagged_negative_balance_chain)"')
        or regexp_matches(r.details_json,'"direction_basis": ?"source_flag_reversed_by_balances"')
            and regexp_matches(r.details_json,'"(""" + "|".join(REVERSAL_DETAILS) + """)"'))"""
    if flow_ids is None:
        found = db.q_raw(f"""select distinct s.flow_id from import_records r
            join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            where r.case_id=? and {told}""", [case_id])
        return {int(row["flow_id"]) for row in found} | own_transfers.unstated(case_id)
    links, found = defaultdict(lambda: defaultdict(set)), set()
    for row in db.q_raw("""select source_id,source_row,flow_id from flow_sources
            where case_id=? and flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(flow_ids)]):
        links[row["source_id"]][row["source_row"]].add(int(row["flow_id"]))
    for source, rows in links.items():
        for row in db.q_raw(f"""select r.record_no from import_records r where r.case_id=? and r.source_id=? and r.record_no between ? and ?
                and r.record_no in (select unnest(?::bigint[])) and {told}""", [case_id, source, min(rows), max(rows), list(rows)]):
            found |= rows[row["record_no"]]
    return found | own_transfers.unstated(case_id, flow_ids)


def _chains_by_time(rows, reach, limit, closed, owed=False):
    """Whether some order the written times allow chains ``rows``, an interval with its neighbours. ``closed()``
    answers for the interval when more than ``limit`` of them share an undecided time. Never which record
    stood before which, nor that several which cancel out are not missing: a caller concluding that asks the
    rows the imports kept waiting too. ``owed``: the balances are a debt, which a payment out raises."""
    if any(row["balance"] is None for row in rows):
        return False
    seen = set()
    for row in rows:
        key = (row["trade_time"], row["amount"], _paying(row), row["balance"])
        if key in seen:
            return False
        seen.add(key)
    # Overlap is transitive only for grouping: two precise seconds connected by a minute
    # still have a definite order. Keep every record's interval through the permutation.
    groups, latest = [], None
    for row, (low, high) in zip(rows, reach):
        if groups and latest is not None and low <= latest:
            groups[-1].append((row, low, high))
            latest = max(latest, high)
        else:
            groups.append([(row, low, high)])
            latest = high
    if any(len(group) > limit for group in groups):
        return closed()
    # The balances the chain may stand at after each group (None: before the first record).
    states = {None}
    for group in groups:
        reached = set()
        for order in permutations(group):
            for state in states:
                balance, earliest = state, order[0][1]
                for row, low, high in order:
                    # Place each record as early as allowed by all preceding ones.
                    earliest = max(earliest, low)
                    if earliest > high or (balance is not None
                                           and (Decimal(balance) - Decimal(row["balance"]) if owed else
                                                    Decimal(row["balance"]) - Decimal(balance)) not in _moves(row)):
                        break
                    balance = row["balance"]
                else:
                    reached.add(balance)
        if not reached:
            return False
        states = reached
    return True
