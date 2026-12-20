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
chain with the movement reversed.

Stable API, version 2 (other rules call it; extend, do not change it):

``eligible_heading(heading) -> bool``
    The registered import reading, including its historical bracket handling.
``proof_heading(heading) -> bool``
    Whether a physical heading can support a derived book-balance proof.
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
    row are ``Entry(None, ())`` in their own stream, at import and at
    analysis, whatever the carrier. A link touching an entry with no movements never closes: such a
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
    a written, consistent direction is never overturned (D4 step 6), so the
    chain decides only rows nothing else decides. ``breaks`` lists each index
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
    BASIS). Different local starts keep their ranks in ``scoped_orders``.
    ``event_resolution.ledger_metadata`` merges it under declared
    fields; consumers read that, not this, directly.
``pending_facts(account, currency, amount, balance) -> str`` and
``pending_entry(facts, disposition=None) -> (key, Entry)``
    What a row that did not become a transaction shows the chain (its own
    account as ``account_key`` of the raw number, currency, amount, balance;
    an unreadable value is None), stored at import in the record's
    ``PENDING_FIELD`` detail, the same in both import passes, and read back
    the same way at analysis. Streams are keyed by ``(account_key, currency)``;
    ``account_key`` uses its own constant, not POLICY.
``closed_rows(case_id, account, currency, start, end, *, after=True)``, ``closed_span(...)``, ``closed_spans(case_id, spans)``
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
    recognised and paired is that reading (S0, F69).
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

from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
import hashlib
from itertools import permutations
import json
import re
import threading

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
ACCOUNT_KEY_POLICY = "balance-chain-account-v1"
_ORDINARY = frozenset(("余额", "账户余额", "交易余额", "交易后余额", "账面余额", "联机余额", "当前余额", "结存余额",
                       "本次余额", "本次交易余额", "交易后账面余额", "本笔交易后余额", "本笔交易后账面余额",
                       "balance", "ledgerbalance", "bookbalance", "closingbalance", "runningbalance",
                       "currentbalance", "accountbalance"))
# Frozen import reading. It is also used to infer directions before registration.
_READING_TAIL = re.compile(r"[(（\[【<《][^()（）\[\]【】<>《》]*[)）\]】>》]$")
_COLUMN_SUFFIX = re.compile(r" \[列[1-9][0-9]*\]$")
_CACHE, _CACHE_LIMIT, _CACHE_LOCK = OrderedDict(), 512, threading.Lock()


def eligible_heading(heading):
    """Registered import reading. For derived proofs use proof_heading instead."""
    text = "".join(str(heading or "").split()).casefold()
    while (stripped := _READING_TAIL.sub("", text)) != text:
        text = stripped
    return text in _ORDINARY


def proof_heading(heading):
    """Only a single, recognized monetary unit can qualify an ordinary balance."""
    from . import table_import
    text = "".join(str(heading or "").split()).casefold()
    if text in _ORDINARY:
        return True
    # The reader scales round and square unit declarations. Other delimiters
    # retain the base unit, so e.g. 【分】 cannot certify a cent conversion.
    for left, right in ("()", "（）", "[]", "【】", "<>", "《》"):
        name, _, suffix = text.partition(left)
        if name in _ORDINARY and suffix.endswith(right):
            unit = re.sub(r"^(?:单位[:：]?|unit[:：])", "", suffix[:-1])
            factor = table_import._UNIT.get(table_import._unit_token(unit))
            return factor is not None and (factor == 1 or left in "(（[")
    return False


def clock(stamp, utc=False):
    if stamp is None:
        return None
    return ("utc" if utc else "wall", stamp, not utc and stamp.time() == time.min)


@dataclass(frozen=True, slots=True)
class Entry:
    """One physical row: its written balance and the signed movements it may be."""
    balance: Decimal | None
    movements: tuple[Decimal, ...] = ()
    clock: tuple[str, datetime, bool] | None = None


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


def _clock_allows(earlier, later):
    if earlier is None or later is None:
        return True
    if earlier[0] != later[0]:
        return False
    if earlier[2] or later[2]:
        return earlier[1].date() <= later[1].date()
    return earlier[1] <= later[1]


def _closes(earlier, later):
    """The movement of ``later`` posted right after ``earlier``, or None."""
    if earlier.balance is None or later.balance is None or not earlier.movements or not later.movements:
        return None
    change = later.balance - earlier.balance
    if change not in later.movements or not _clock_allows(earlier.clock, later.clock):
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
                or not stamp[2] and latest_time is not None and stamp[1] < latest_time):
            pieces.append(current)
            current, latest_time, latest_date, domain = [], None, None, None
        current.append(index)
        if stamp is not None:
            domain = stamp[0]
            latest_date = max(latest_date, stamp[1].date()) if latest_date else stamp[1].date()
            if not stamp[2]:
                latest_time = max(latest_time, stamp[1]) if latest_time else stamp[1]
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


def _book_mapping(case_id, source_id, mapping_json):
    """Test the selected source label, resolving only generated duplicate-column labels."""
    try:
        mapping = json.loads(mapping_json or "{}")
    except ValueError:
        return False
    if not isinstance(mapping, dict):
        return False
    heading = mapping.get("balance")
    if heading is None:
        return True  # No explicit mapping, e.g. a native archive.
    if isinstance(heading, str) and _COLUMN_SUFFIX.search(heading):
        from . import db, table_import
        sessions = db.q_raw("""select i.columns_json,s.parser_version from import_sessions i
            join import_sources s on s.case_id=i.case_id and s.source_id=i.import_id and s.sha256=i.sha256
            where s.case_id=? and s.source_id=?""", [case_id, source_id])
        if not sessions:
            return False
        try:
            columns = json.loads(sessions[0]["columns_json"] or "[]")
        except ValueError:
            return False
        if (not isinstance(columns, list) or not all(isinstance(label, str) for label in columns)
                or columns.count(heading) != 1):
            return False
        heading = table_import._mapping_headers(columns, sessions[0]["parser_version"])[columns.index(heading)]
    return proof_heading(heading)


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


def pending_facts(account, currency, amount, balance):
    """The stored facts of a pending row, shared by import and analysis."""
    return json.dumps({"account": account_key(account), "currency": currency,
                       "amount": None if amount is None else format(abs(amount), "f"),
                       "balance": None if balance is None else format(balance, "f")},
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


def _member_streams(case_id, source_id, member_path):
    """Complete physical streams, including barriers where no posting can be read."""
    from . import db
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
            f.payer_account,f.payee_account,f.self_account,f.trade_time,f.trade_time_utc,s.mapping_json,
            r.pending,{",".join(f"r.{field}" for field in (*REVERSAL_DETAILS, BOOK_KIND_FIELD))}
        from r
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        left join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        left join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
        where s.row_kind in (select unnest(?::varchar[])) and op.active is distinct from false
        order by r.source_row,r.record_no""",
        [case_id, source_id, member_path, list(DATA_DISPOSITIONS), list(SOURCE_ROW_KINDS)])
    if not rows or not _book_mapping(case_id, source_id, rows[0]["mapping_json"]):
        return {}

    def placed():
        for row in rows:
            if row["disposition"] == "cancelled" or row[BOOK_KIND_FIELD] == LIABILITY_BOOK or reversal_break(
                    {field: row[field] for field in REVERSAL_DETAILS if row[field] is not None}):
                # A cancelled pair, a reversal candidate or the row it reverses
                # breaks its own stream in place (its stored account key when it
                # has no flow), never the member's other streams.
                own = row["self_account"] if row["flow_id"] is not None else None
                key = ((account_key(own), row["currency"]) if own and row["currency"]
                       else None if row["flow_id"] is not None else pending_entry(row["pending"])[0])
                yield key, None, Entry(None, ())
                continue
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
                                  clock(row["trade_time_utc"] or row["trade_time"], row["trade_time_utc"] is not None))

    return streams(placed())


def _member(case_id, source_id, member_path):
    """Chain facts of one retained member, its breaks and statement coverage."""
    found, breaks, timelines = defaultdict(list), set(), {}
    for key, stream in _member_streams(case_id, source_id, member_path).items():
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


def unregistered(case_id, ids):
    """A legacy own ledger with neither batches nor original-row links."""
    from . import db
    return not db.q_raw("""select 1 from flows f left join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
            where f.case_id=? and f.id in (select unnest(?::bigint[])) and (f.batch_id is not null or s.flow_id is not null)
            limit 1""", [case_id, list(ids)])


def trace_streams(case_id, ids, *, complete=False, declared=None):
    """Locate trace witnesses together in their own physical book, never across members or table areas.

    Only read a layout when a trace needs to check a new balance link. Reuse the chain's exclusions
    for non-book headings, pending rows, reversals and liability books, including at physical seams.
    """
    from . import db, event_resolution, ledger_navigation, time_precision
    declarations = dict(declared or {})
    areas = defaultdict(set)
    for row in db.q_raw("""select fs.flow_id,r.source_id,r.member_path,
                json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.header_scope') area
            from flow_sources fs join import_records r
              on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""", [case_id, list(ids)]):
        areas[row["source_id"], row["member_path"], row["area"]].add(row["flow_id"])
    if complete and len(areas) != 1:
        return
    for (source, member, area), wanted in areas.items():
        if len(wanted) < 2 or (complete and (not area or wanted != set(ids))):
            continue
        for key, stream in _member_streams(case_id, source, member).items():
            positions = {}
            for index, (row, entry) in enumerate(stream):
                if row and entry.movements and entry.clock and row["flow_id"] in wanted:
                    fid = row["flow_id"]
                    positions[fid] = index if fid not in positions else None
            positions = {fid: pos for fid, pos in positions.items() if pos is not None}
            if len(positions) >= 2:
                # The caller's slice omits intervening rows and the neighbours
                # that can witness a reversal. Their independent declarations
                # constrain the printout too, without adding them to positions.
                missing = {row["flow_id"] for row, _ in stream
                           if row and str(row["flow_id"]) not in declarations}
                if missing:
                    declarations.update(event_resolution._explicit_metadata(case_id, list(missing)))
                numbered = []
                for row, entry in stream:
                    note = row and declarations.get(str(row["flow_id"]))
                    if not note or note.get("order_basis"):
                        continue
                    row["orders"] = event_resolution.scoped_orders(note)
                    if not row["orders"]:
                        continue
                    if entry.clock:
                        numbered.append((row, entry.clock))
                minutes = time_precision.whole_minutes(case_id, {r["flow_id"]: c[1] for r, c in numbered})
                for row, (basis, stamp, day) in numbered:
                    row["order_span"] = (basis, *ledger_navigation._written_span(stamp, day, row["flow_id"] in minutes))
                yield key, stream, positions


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


def _cached(case_id, revision, part, compute):
    """One case's chain facts, kept for its current analysis revision only."""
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
    with _CACHE_LOCK:
        for stale in [item for item in _CACHE if item[:2] == (database, case_id) and item[2] != revision]:
            del _CACHE[stale]
        _CACHE[key] = (connection, value)
        while len(_CACHE) > _CACHE_LIMIT:
            _CACHE.popitem(last=False)
    return value


def _cached_member(case_id, revision, source_id, member_path):
    return _cached(case_id, revision, (source_id, member_path), lambda: _member(case_id, source_id, member_path))


def _case_members(case_id, revision):
    """{flow_id: {(source_id, member_path)}} for the case, cached like members."""
    from . import db
    if revision is None or getattr(db._transaction_state, "depth", 0):
        return None

    def compute():
        index = defaultdict(set)
        for row in db.q_raw("""select distinct fs.flow_id,fs.source_id,r.member_path from flow_sources fs
                join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
                where fs.case_id=?""", [case_id]):
            index[str(row["flow_id"])].add((row["source_id"], row["member_path"]))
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
            # A partial reprint may start at position one. Only compare
            # positions within each actual closing segment.
            if len(scopes) == len(set(kept)):
                result[flow_id].update(scoped_orders=dict(kept), order_basis=BASIS)
    return result



def closed_rows(case_id, account, currency, start, end, *, after=True):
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
    with the earlier neighbour first; read-only."""
    found = _span_rows(case_id, account, currency, start, end, after)
    return None if found is None else _closed(found, ledger_evidence(case_id, found))


def closed_rows_by_time(case_id, account, currency, start, end, *, after=True):
    """Read a complete trace interval with opening balance and optional closing witness.

    The recorded ledger must agree row for row with the effective one. A tie, an
    unresolved observation or a negative balance cannot settle a retention claim.
    """
    return _time_reading(case_id, account, currency, start, end, after=after)[0]


def _time_reading(case_id, account, currency, start, end, *, after):
    """Keep a conflicting printed order distinct from missing time evidence."""
    from . import principal_ledger, time_precision
    found = _span_rows(case_id, account, currency, start, end, after)
    if not found:
        return None, None
    rows = sorted(found.values(), key=lambda row: row["trade_time"])
    stamps = {row["id"]: row["trade_time"] for row in rows}
    if (time_precision.day_only(case_id, stamps)
            or len({stamp.replace(microsecond=0) for stamp in stamps.values()}) != len(rows)
            or any(row["balance"] is None or row["balance"] < 0 for row in rows)):
        return None, None
    first, last = rows[0]["trade_time"], rows[-1]["trade_time"]
    ledger = principal_ledger.read(case_id, account, currency, first, last, local_proof=True)
    if ledger["status"] != "ready" or [int(row["id"]) for row in ledger["rows"]] != list(stamps):
        return None, None
    if not _chains_by_time(rows, [(stamp, stamp) for stamp in stamps.values()], TIE_ORDERS):
        return None, None
    if unregistered(case_id, stamps):
        # Legacy own ledgers have no physical registration. Do not splice in any imported row.
        return (rows, "time") if after else (None, None)
    if time_precision.whole_minutes(case_id, stamps):
        return None, None
    if not declared_order_allows(case_id, rows):
        return None, None
    for key, stream, positions in trace_streams(case_id, stamps, complete=True):
        if positions.keys() != stamps.keys():
            continue
        if after:
            # Retention requires the complete posting chain on both sides of the cutoff.
            return (rows, "time") if _closed(found, ledger_evidence(case_id, found)) == rows else (None, None)
        if competing_order(stream, [positions[key] for key in stamps]):
            return None, "readings_disagree"
        if not _whole_blocks(stream, positions, stamps):
            continue
        statements = _statements(case_id)
        if statements:
            # Include both the new links and the existing posting segments they touch.
            _, _, _, segments = _ledger_segments(case_id, stamps)
            segments["time"] = (*key, tuple((*_wall_span(row), row["id"]) for row in rows))
            if _withheld_segments(case_id, segments, statements):
                return None, None
        return rows, "time"
    return None, None


def _clock_runs(rows):
    """Split a single table area only at a missing or broken clock/balance link."""
    from .principal_ledger import units

    run = []
    for key, moment, movement, balance in rows:
        if not moment or movement is None or balance is None or balance < 0:
            yield run
            run = []
            continue
        post = units(balance)
        change = units(movement.copy_abs()) * (1 if movement > 0 else -1)
        if run and (moment[0] != run[-1][1][0] or post - change != run[-1][-1]):
            yield run
            run = []
        run.append((key, moment, movement, post - change, post))
    yield run


def _alternate_runs(book, numbers):
    """Read the clock chain in each other closing order allowed by a partial sequence.

    A posting is an edge from its pre-balance to its post-balance. Follow
    matching edges, consuming each exactly once. A numbered edge must be
    the next declared one, while an unnumbered one can bridge either way.
    The search budget limits work, never the set of competitors admitted.
    """
    ranks = [numbers.get(row[0]) for row in book]
    known = [n for n in ranks if n is not None]
    if len(known) == len(book) or all(a < b for a, b in zip(known, known[1:])):
        return
    known.sort()
    edges = defaultdict(list)
    for i, row in enumerate(book):
        edges[row[3]].append(i)
    # Iterative backtracking also handles a long, uniquely linked prefix.
    path, used, cursor = [], set(), 0
    choices = [iter(edges[book[0][3]])]
    work = 0
    while choices:
        work += 1
        if work > 100_000 + 4 * len(book):
            yield None
            return
        i = next(choices[-1], None)
        if i is None:
            choices.pop()
            if path:
                previous = path.pop()
                used.remove(previous)
                cursor -= ranks[previous] is not None
            continue
        if i in used or ranks[i] is not None and ranks[i] != known[cursor]:
            continue
        path.append(i)
        used.add(i)
        cursor += ranks[i] is not None
        if len(path) == len(book):
            work += len(book)
            yield path.copy()
        choices.append(iter(edges[book[i][4]]) if len(path) < len(book) else iter(()))


def _bridge_conflicts(case_id, groups, affected):
    """Bring the blank positions back only in the books with a real sequence inversion."""
    from . import db

    sources = sorted({key[0] for key in groups})
    if not sources:
        return
    books = defaultdict(dict)
    scopes = {key[:-1] for key in groups}
    # Some explicit-event tables have no source_ledger_evidence. Use
    # the same physical header boundaries as case-package validation:
    # the first header is omitted and later ones are journal rows.
    for row in db.q_raw("""with positions as (
            select case_id,source_id,member_path,record_no,source_row,reason_code,disposition,
                   lag(source_row,1,0) over(partition by source_id,member_path order by record_no) as prior
            from import_records where case_id=? and source_id in (select unnest(?::varchar[]))),
        placed as (
            select *,max(case when reason_code='repeated_header' then source_row
                              when source_row=prior+2 then source_row-1 end)
                     over(partition by source_id,member_path order by record_no)::varchar area
            from positions)
        select r.source_id,r.member_path,r.area,f.id,f.trade_time,f.trade_time_utc,f.balance,
               case when f.self_account=f.payee_account then f.amount
                    when f.self_account=f.payer_account then -f.amount end movement,
               coalesce(o.entity_id,f.self_account) own_account,f.currency
        from placed r join flow_sources fs
          on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        left join resolved_endpoints o on o.case_id=f.case_id and o.flow_id=f.id and o.role='self'
        where r.area is not null and r.disposition in ('imported','duplicate') order by coalesce(f.trade_time_utc,f.trade_time)""", [case_id, sources]):
        scope = row["source_id"], row["member_path"], row["area"], row["own_account"], row["currency"]
        if scope in scopes:
            moment = clock(row["trade_time_utc"] or row["trade_time"], row["trade_time_utc"] is not None)
            books[scope][row["id"]] = (row["id"], moment, row["movement"], row["balance"])
    for key, group in groups.items():
        numbers = {flow_id: n for n, flow_id, _, _ in group}
        rows = list(books[key[:-1]].values())
        if len(rows) <= len(numbers):
            continue
        for run in _clock_runs(rows):
            if len(run) < 3:
                continue
            for path in _alternate_runs(run, numbers):
                if path is None:
                    for fid, *_ in run:
                        affected[fid].append(None)
                    break
                # These are positions in a possible reading, not new
                # declarations. Only moved postings can invalidate a cut.
                alternative = [(pos, *run[j][:3]) for pos, j in enumerate(path)]
                for pos, j in enumerate(path):
                    if pos != j:
                        affected[run[j][0]].append(alternative)


def _order_conflicts(case_id, sources):
    """Check every numbered posting, including those outside the requested time interval.

    A clock window can exclude a movement only if its position relative to
    the witnesses agrees with the sequence. Scan in both directions in
    number order. The latest required start and earliest required end expose
    both endpoints of every inversion, without tainting unrelated postings.
    """
    from . import db, event_resolution, ledger_navigation, time_precision

    field = event_resolution.LEDGER_FIELD
    records = db.q_raw(f"""with numbered as (
            select case_id,source_id,member_path,record_no,
                   json_extract_string(details_json,'$.{field}') evidence
            from import_records where case_id=? and source_id in (select unnest(?::varchar[]))
              and disposition in ('imported','duplicate') and details_json like '%"{field}"%')
        select r.source_id,r.member_path,r.evidence,f.id,f.trade_time,f.trade_time_utc,
               case when f.self_account=f.payee_account then f.amount
                    when f.self_account=f.payer_account then -f.amount end movement,
               coalesce(o.entity_id,f.self_account) own_account,f.currency
        from numbered r join flow_sources fs
          on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        left join resolved_endpoints o on o.case_id=f.case_id and o.flow_id=f.id and o.role='self'
        where r.evidence is not null""", [case_id, sources])
    groups = defaultdict(list)
    stamps = {}
    for row in records:
        note = event_resolution.validate_ledger(row["evidence"])
        if not note["posting_scope"] or not row["own_account"]:
            continue
        key = (row["source_id"], row["member_path"], note["posting_scope"], row["own_account"], row["currency"])
        stamp = row["trade_time_utc"] or row["trade_time"]
        for column, number in event_resolution.posting_numbers(note).items():
            groups[*key, column].append((number, row["id"], clock(stamp, row["trade_time_utc"] is not None),
                                         row["movement"]))
        stamps[row["id"]] = stamp
    minutes = time_precision.whole_minutes(case_id, stamps)
    affected = defaultdict(list)
    partial = {}
    seen = set()
    for scope, group in groups.items():
        conflicts = set()
        if len(group) < 2:
            continue
        # Identical columns count once, including padded equivalents.
        if scope[-1]:
            signature = (scope[:-1], frozenset((key, n) for n, key, _, _ in group))
            if signature in seen:
                continue
            seen.add(signature)
        group.sort(key=lambda item: item[0])
        previous = None
        intervals = []
        for number, key, moment, _ in group:
            if previous and number == previous[0] and key != previous[1]:
                conflicts.update((previous[1], key))
            previous = (number, key)
            if moment:
                basis, stamp, day = moment
                low, high = ledger_navigation._written_span(stamp, day, key in minutes)
                intervals.append((key, basis, low, high))
        # Clocks on different bases are incomparable. They do not by
        # themselves prove that either declaration is wrong.
        latest = {}
        for key, basis, low, high in intervals:
            if latest.get(basis, low) > high:
                conflicts.add(key)
            latest[basis] = max(low, latest.get(basis, low))
        earliest = {}
        for key, basis, low, high in reversed(intervals):
            if earliest.get(basis, high) < low:
                conflicts.add(key)
            earliest[basis] = min(high, earliest.get(basis, high))
        for key in conflicts:
            affected[key].append(group)
        if conflicts:
            partial[scope] = group
    _bridge_conflicts(case_id, partial, affected)
    return affected


def checked_orders(case_id, declared):
    """Attach only counterevidence here. Never authorize comparing different books."""
    from . import db
    sources = sorted({source for note in declared.values() if not note.get("order_basis")
                      for source in note["source_ids"]})
    if not sources:
        return declared
    state = db.q_raw("select revision from analysis_state where case_id=?", [case_id])
    conflicts = _cached(case_id, state[0]["revision"] if state else None, ("orders", tuple(sources)),
                        lambda: _order_conflicts(case_id, sources))
    # These references are local to proof evaluation. Never add original
    # rows to the public ledger metadata or to a stored decision.
    return {key: {**note, "disputed_books": conflicts[int(key)]} if int(key) in conflicts else note
            for key, note in declared.items()}


def declared_order_allows(case_id, rows, *, declared=None):
    """Compare a proposed sequence only after checking the full original scopes."""
    from . import event_resolution
    if declared is None:
        declared = event_resolution._explicit_metadata(case_id, [row["id"] for row in rows])
    return in_declared_order(rows, checked_orders(case_id, declared))


def in_declared_order(rows, declared):
    """Check one candidate order against the already checked scopes."""
    from . import event_resolution
    previous = {}
    for row in rows:
        note = declared.get(str(row["id"]))
        if not note:
            continue
        if note.get("conflict") or note.get("disputed_books"):
            return False
        for scope, number in event_resolution.scoped_orders(note).items():
            if scope in previous and previous[scope] >= number:
                return False
            previous[scope] = number
    return True


def declared_before(earlier, later):
    """Compare explicit posting numbers only within a shared source scope."""
    left = (earlier or {}).get("orders", {})
    right = (later or {}).get("orders", {})
    common = left.keys() & right.keys()
    return bool(common) and all(left[key] < right[key] for key in common)


def _balance_link(a, b):
    return a.balance is not None and b.balance is not None and b.balance - a.balance in b.movements


def printed_link(stream, i, j):
    """Check a proposed chronological link against its two declarations."""
    left, a = stream[i]
    right, b = stream[j]
    return _balance_link(a, b) and not declared_before(right, left)


def _numbers_fit_clocks(postings):
    """Can this scope's numbered rows occur in order within their written time spans?"""
    # Check the entire shared scope in number order. Overlapping clocks can
    # accommodate that order, but cannot hide a reversal across a coarse row.
    previous = basis = latest = None
    for number, span in sorted(postings, key=lambda item: item[0]):
        if number == previous or span is None:
            return False
        domain, low, high = span
        if latest is not None and (basis != domain or latest > high):
            return False
        previous, basis = number, domain
        latest = max(latest, low) if latest is not None else low
    return True


def printed_sequence(stream, sequence, *, posted_only=False):
    """Keep a closing alternative unless a consistent independent sequence excludes it."""
    postings = defaultdict(list)
    previous = {}
    inverted = False
    last = None
    for i in sequence:
        row, entry = stream[i]
        if posted_only and (not row or len(entry.movements) != 1):
            return False
        # Do not discard a balance link on a local inversion. The same
        # witnesses may contradict both the printout and the time reading.
        if last is not None and not _balance_link(last, entry):
            return False
        last = entry
        if not row:
            continue
        for scope, number in row.get("orders", {}).items():
            if scope in previous and number < previous[scope]:
                inverted = True
            previous[scope] = number
            postings[scope].append((number, row.get("order_span")))
    # A partial copy can repeat a valid comparison while omitting a
    # contradiction in the full statement. Check every scope separately.
    return not inverted or any(not _numbers_fit_clocks(group) for group in postings.values() if len(group) > 1)


def competing_span(stream, span, *, posted_only=False, checked=None):
    """Test a contiguous alternative and the whole posted run that contains it.

    A short reading without an inversion survives even if extending it
    introduces one. Conversely, an inversion in the short reading persists
    in every extension, but a clock contradiction anywhere in the run can
    invalidate its witnesses. These two extremes therefore suffice.
    """
    if printed_sequence(stream, span, posted_only=posted_only):
        return True
    step = span.step
    first, last = span[0], span[-1]
    if checked is not None and (step, first) in checked:
        return False

    def posted(i):
        row, entry = stream[i]
        return row is not None and len(entry.movements) == 1

    def linked(i, j):
        return _balance_link(stream[i][1], stream[j][1])

    # A break inside the proposed span cannot be repaired by extending it.
    if not all(posted(i) and (i == first or linked(i - step, i)) for i in span):
        return False
    while 0 <= first - step < len(stream) and posted(first - step) and linked(first - step, first):
        first -= step
    while 0 <= last + step < len(stream) and posted(last + step) and linked(last, last + step):
        last += step
    whole = range(first, last + step, step)
    if checked is not None:
        checked.update((step, i) for i in whole)
    return whole != span and printed_sequence(stream, whole, posted_only=True)


def competing_order(stream, ordered, *, checked=None):
    """Do the selected rows, or their entire printed span, close in another order?"""
    # A statement may be printed newest first. Try both directions, with
    # and without the interleaved period. Only a *different* closing order
    # competes with the chronological reading. Its clocks cannot veto it:
    # the evidence at issue is precisely whether those clocks are reliable.
    printed = sorted(ordered)
    for sequence in (printed, range(printed[0], printed[-1] + 1)):
        for alternative in (sequence, sequence[::-1]):
            if len(alternative) == len(ordered) and all(a == b for a, b in zip(alternative, ordered)):
                continue
            if isinstance(alternative, range):
                if competing_span(stream, alternative, checked=checked):
                    return True
            elif printed_sequence(stream, alternative):
                return True
    return False


def _whole_blocks(stream, positions, stamps):
    """Time may join whole printed blocks. It may not rearrange a block or skip an unknown seam."""
    ordered = [positions[key] for key in stamps]
    physical = set(ordered)
    if max(physical) - min(physical) + 1 == len(physical):
        return False
    for i, place in enumerate(ordered):
        if place - 1 in physical and (not i or ordered[i - 1] != place - 1):
            return False
        for other in (place - 1, place + 1):
            if other in physical or not 0 <= other < len(stream):
                continue
            row, entry = stream[other]
            if not row or not entry.movements or not entry.clock:
                return False
    low, high = min(stamps.values()), max(stamps.values())
    for index, (row, entry) in enumerate(stream):
        if index in physical or not row:
            continue
        if not entry.clock or entry.clock[0] != "wall" or low <= entry.clock[1] <= high:
            return False
    return True


def closed_rows_read(case_id, account, currency, start, end, *, after=False):
    """Preserve the posting proof. A distinct closing time order must not decide the step."""
    physical = closed_rows(case_id, account, currency, start, end, after=after)
    if not physical:
        return _time_reading(case_id, account, currency, start, end, after=after)
    # Strict clocks exclude a different time order, but cannot exclude
    # an intervening numbered movement outside this physical slice.
    if not (all(row.get("trade_time") is not None for row in physical) and all(
            a["trade_time"] < b["trade_time"] for a, b in zip(physical, physical[1:]))):
        timed = closed_rows_by_time(case_id, account, currency, start, end, after=after)
        if timed and [row["id"] for row in timed] != [row["id"] for row in physical]:
            return None, "readings_disagree"
    if not declared_order_allows(case_id, physical):
        return None, "readings_disagree"
    return physical, "posting"


# Records at the nearest time outside an interval, read whole: past this many the span is not read as closed.
NEIGHBOUR_TIES = 64


def _span_rows(case_id, account, currency, start, end, after=True, *, whole=True):
    """{flow_id: row} of closed_rows' interval with every record at the nearest earlier (and later) time, or
    None when there is none on a side or too many tie there: ties at a neighbouring time are read whole and
    ordered by the chain, never by ID. With ``whole`` false (closed_spans' merged read) a missing or
    crowded side is returned as found, up to NEIGHBOUR_TIES + 1 ties, and each span judges its own sides."""
    from . import db

    columns = f"""select id,payer_account,payee_account,self_account,amount,balance,trade_time,trade_time_utc
        from {db.case_flows(case_id)}
        where case_id=? and self_account=? and currency=? and trade_time is not null"""
    params = [case_id, account, currency]
    inside = db.q_raw(columns + " and trade_time between ? and ?", [*params, start, end])
    sides = [("<", start, "desc")] + ([(">", end, "asc")] if after else [])
    rows = {int(row["id"]): row for row in inside}
    for comparison, bound, order in sides:
        # A nested min/max expands the entire effective projection twice.
        # Keep one extra row to detect a crowded nearest time, then discard
        # all farther times. The order within a tie never decides a posting.
        near = db.q_raw(columns + f" and trade_time {comparison} ? order by trade_time {order} limit ?",
                        [*params, bound, NEIGHBOUR_TIES + 1])
        if near:
            near = [row for row in near if row["trade_time"] == near[0]["trade_time"]]
        if whole and (not near or len(near) > NEIGHBOUR_TIES):
            return None
        rows.update((int(row["id"]), row) for row in near)
    return rows


def _closed(rows, evidence):
    """closed_rows' answer for its rows and their chain evidence: the rows in posting order, or None."""
    from . import event_resolution
    order = event_resolution.common_order([evidence.get(str(key), {}) for key in rows], consecutive=True)
    if order is None:
        return None
    entries = list(rows.values())
    return [entries[i] for i in order]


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


# Also used by the trace window. A journal row with no usable time
# is absent from effective_flows but can compete with any covered period.
_UNTIMED_ROWS = """select json_extract_string(r.details_json,'$.source_ledger_evidence') evidence
        from import_records r join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
        where r.case_id=? and r.disposition='unresolved' and r.reason_code in ('missing_time','invalid_time')"""
UNTIMED_SQL = _UNTIMED_ROWS + " and op.active is distinct from false"
# Reconsider both endpoints even when this is the operation just withdrawn.
BATCH_UNTIMED_SQL = _UNTIMED_ROWS + " and op.batch_id=?"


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


def closed_by_time(case_id, spans, *, account_claims=None, named_pairs=None, same_side=None, pending=None):
    """For each (account, currency, start, end) of ``spans``: whether the account's own ledger in that
    currency chains by its balances, record by record, in the order of the records' own times, from the
    nearest record before ``start`` to the nearest after ``end`` (P0-M v21, ruling of 2026-12-11: W5, closed
    in time order). Records of several source files make one ledger. Overlapping time intervals leave
    some orders open, but a chain must close in an order possible for every written interval: each
    balance is the previous one moved by the amount. Not closed: no record on a side,
    a record with no balance, two records alike in time, amount, direction and balance (a repeated row,
    left to the same-side rule), more than TIE_ORDERS records of one undecided time, or a gap, including
    one another ledger exposes despite the balances closing."""
    by_ledger = {(account, currency) for account, currency, _, _ in spans}
    closes, _ = _window_checks(case_id, by_ledger, account_claims=account_claims, same_side=same_side,
                               pending=pending)
    # Only the three-day rule has separately identified the two original
    # postings. Reserve both slots for this span without removing either.
    return [closes(span, reserved=named_pairs[i // 2] if named_pairs else ()) for i, span in enumerate(spans)]


def _window_checks(case_id, by_ledger, *, account_claims=None, same_side=None, pending=None):
    """Index once for W5 and for the interior run of an otherwise open ledger."""
    from bisect import bisect_left, bisect_right
    from . import event_resolution, mirror_pairs

    timelines, intervals, undated, withheld, reach = _movement_index(
        case_id, by_ledger, account_claims=account_claims, same_side=same_side)
    ids = [row["id"] for _, ledger in timelines.values() for row in ledger]
    notes = event_resolution._explicit_metadata(case_id, ids) if ids else {}
    declared = {i: note for i, note in checked_orders(case_id, notes).items()
                if note.get("posting_order") or note.get("scoped_orders") or note.get("conflict") or note.get("disputed_books")}
    if pending is None:
        pending = mirror_pairs._unresolved_movements(case_id)
    if str(pending.case_id) != str(case_id):
        raise ValueError("Pending movements belong to another case")

    # A different offset can place an in-window posting beyond even the
    # nearest wall-clock neighbour. Count the complete written intervals
    # on the comparison clock, independently of the wall slice.
    periods = defaultdict(list)
    for (account, unit), (_, ledger) in timelines.items():
        digest = account_key(account)
        for row in ledger:
            low, high = reach(row)
            start = mirror_pairs._clock(row)
            periods[digest, unit, row["trade_time_utc"] is not None].append(
                (start, mirror_pairs._clamped(start, high - low)))
    posted = mirror_pairs._movement_counts(periods)

    def closes(span, *, members=None, reserved=(), peer=None):
        account, currency, start, end = span
        key = account, currency
        clocks, ordered = timelines.get(key, ([], []))
        first, last = bisect_left(clocks, start), bisect_right(clocks, end)
        if key in undated or first == last:
            return False
        sample = ordered[first]
        offset = sample["trade_time"] - mirror_pairs._clock(sample)
        window = (currency, sample["trade_time_utc"] is not None,
                  mirror_pairs._clamped(start, -offset), mirror_pairs._clamped(end, -offset))
        # _missing_movements also requires one offset throughout the slice,
        # so every row in it must contribute to this count.
        if posted(account, *window) != last - first:
            return False
        if members is None:
            if first == 0 or last == len(clocks):
                return False
            first, last = bisect_left(clocks, clocks[first - 1]), bisect_right(clocks, clocks[last])
        rows = ordered[first:last]
        if members is not None and not members.issubset(row["id"] for row in rows):
            return False
        # Several cards or original numbers can feed a single effective
        # ledger. No one anchor or representative card covers all of them.
        if pending.rivals:
            numbers = {account, *(row["raw_self_account"] for row in rows)}
            if any(pending(number, *window, peer=peer) for number in numbers if number):
                return False
        return (not any(row["id"] in withheld for row in rows)
                and _chains_by_time(rows, [reach(row) for row in rows], TIE_ORDERS, declared=declared)
                and not _missing_movements(key, start, end, rows, intervals, reserved))

    return closes, reach


# Keep one batch read for every proof window. Group by source so each
# mapping is parsed once, and include only flows in the requested books.
_SOURCE_BALANCES = f"""select fs.source_id balance_source, any_value(s.mapping_json) balance_mapping,
            list(fs.flow_id) balance_ids,
            list(fs.flow_id) filter (where r.details_json like '%{BOOK_KIND_FIELD}%'
                and json_extract_string(r.details_json,'$.{BOOK_KIND_FIELD}')='{LIABILITY_BOOK}') liability_ids
        from flow_sources fs
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
        where fs.case_id=? and op.active is distinct from false and r.disposition<>'removed'
          and fs.flow_id in (select id from ledger where self_account in (select account from wanted))
        group by fs.source_id"""


def _nonbook_rows(case_id, records):
    """A manual mapping preserves a balance value but cannot change its stated meaning."""
    for source in records:
        if not source["balance_ids"]:
            continue
        if not _book_mapping(case_id, source["balance_source"], source["balance_mapping"]):
            yield from source["balance_ids"]
        elif source["liability_ids"]:
            yield from source["liability_ids"]


def _posted_claims_sql(case_id):
    """Possible numbers of the requested ledgers, for vetoes only.

    Compare one direct claim in either direction, including cards that have
    no unique account. F15 may have joined spellings or kept them separate.
    Never walk from one holder through a shared card to another holder.
    """
    cid = int(case_id)
    return f"""written as (
            select raw,account from account_spellings where case_id={cid}
            union all select raw,account from account_spelling_matches where case_id={cid}
        ), spellings as (
            select raw,account from written union all select account,raw from written
        ), originals as (
            select account,account raw from wanted
            union select account,raw from spellings join wanted using(account)
        ), claims as (
            select account,own_card number from flow_source_card_aliases where case_id={cid}
            union select account,card from mirror_card_aliases where case_id={cid}
            union select ledger,member from ledger_identities where case_id={cid}
            union select account,raw from account_partial_matches where case_id={cid}
            union select account,raw_account from resolution_subject_aliases where case_id={cid}
        ), direct as (
            select o.account,c.number raw from originals o join claims c on c.account=o.raw
            union select o.account,c.account from originals o join claims c on c.number=o.raw
        ), possible as (
            select * from originals union select * from direct
            union select d.account,s.raw from direct d join spellings s on s.account=d.raw
        ), stated as (
            -- The selected account is already on the flow. Preserve the other
            -- cells of this observation, including joined and alternate columns.
            select fs.flow_id id,c.side,
                   unnest(list_concat([c.account_value,c.card_value,c.joined_value],
                                      json_extract_string(c.others_json,'$[*].value'))) number
            from import_identity_cells c join flow_sources fs
              on fs.case_id=c.case_id and fs.source_id=c.source_id and fs.source_row=c.record_no
            where c.case_id={cid} and (nullif(c.card_value,'') is not null
                or nullif(c.joined_value,'') is not null or c.others_json<>'[]'
                or c.key_from is distinct from 'account')
            union all
            -- Older sources may have only the typed own-card observation.
            select c.flow_id,case when c.own_account=f.self_account then 'self' else 'counter' end,c.own_card
            from flow_source_cards c join flows f on f.case_id=c.case_id and f.id=c.flow_id
            where c.case_id={cid}
        ), origins as (
            select id,list(distinct number) filter(where side='self') own_numbers,
                      list(distinct number) filter(where side='counter') peer_numbers
            from stated where nullif(number,'') is not null group by id
        )"""


def _possible_books(rows):
    from .account_keys import competition_key
    possible = defaultdict(set)
    for row in rows:
        if row["possible_book"]:
            possible[competition_key(row["possible_number"])].add(row["possible_book"])
    return possible


def _direct_books(possible, numbers):
    """Only the numbers written here can reach a ledger. Never expand a holder again."""
    from .account_keys import competition_key
    return {book for number in numbers if number for book in possible.get(competition_key(number), ())}


def _independent_bookings(case_id, rows):
    """A shared card does not move a documented posting to a second owner's book.

    Require the debit/credit on the original account's own balance chain
    and an independent opposite book naming that exact account. Neither a
    card binding, a displayed name nor a previous fold can establish this.
    """
    from . import db, mirror_closed_side, mirror_pairs
    ids = [r["id"] for r in rows if r["balance"] is not None and r["raw_self_account"] == r["self_account"]
           and all(mirror_closed_side._written(r["raw_" + side]) for side in ("payer_account", "payee_account"))]
    if not ids:
        return set()
    # Use the raw books only. A semi-join keeps this linear in the observations,
    # even when thousands of payments have the same amount and endpoints.
    entries = db.q_raw(f"""with ledger as (
            select id,payer_account,payee_account,self_account,currency,amount,trade_time,trade_time_utc,
                   case when trade_time_utc is null then 'unqualified' else 'utc' end basis
            from {db.case_source_flows(case_id)} where case_id=? and payer_account<>payee_account
              and self_account in (payer_account,payee_account))
        select * from ledger semi join (select * from ledger where id in (select unnest(?::bigint[])))
        using(payer_account,payee_account,currency,amount,basis)
        order by coalesce(trade_time_utc,trade_time)""", [case_id, ids])
    missing = _defaulted_postings(case_id, entries)
    dated = mirror_closed_side._precision(case_id, entries)
    sides = defaultdict(lambda: ([], []))
    for row in entries:
        sides[mirror_pairs._rule_key(row)][row["self_account"] == row["payee_account"]].append(row)
    supported = set()
    for paid, received in sides.values():
        if not paid or not received or any(r["trade_time"] is None for r in (*paid, *received)):
            continue
        linked = mirror_pairs._linked(paid, received, dated)
        windows = defaultdict(lambda: ([], []))
        for side, entries in enumerate((paid, received)):
            for row in entries:
                windows[linked.find(row["id"])][side].append(row)
        for left, right in windows.values():
            # Coverage only, with a different opposite record for each line.
            # This never chooses which payments will be folded.
            if len(left) != len(right) or any(r["id"] in missing or r["id"] in dated or r["id"] in dated.minute
                                             for r in (*left, *right)):
                continue
            if all(mirror_pairs._may_meet(a, b, dated)
                   and mirror_pairs.posting_order(a, b, dated) == mirror_pairs.HOLDS for a, b in zip(left, right)):
                supported.update(r["id"] for r in (*left, *right))
    return {int(key) for key, item in ledger_evidence(case_id, supported.intersection(ids)).items()
            if int(item["posting_order"] or 0) > 1 and not item["chain_break"]}


def _defaulted_postings(case_id, rows):
    """A CNY fallback is a posting, but cannot exclude a competing foreign book."""
    from . import principal_ledger
    ids = {row["id"] for row in rows if row["currency"] == "CNY"}
    if not ids:
        return set()
    return {int(gap["id"]) for gap in principal_ledger.source_currency_gaps(case_id, None, sorted(ids))}


def _movement_index(case_id, by_ledger, *, account_claims=None, same_side=None):
    """Index account and counterpart movements once, before judging any window."""
    from . import db, mirror_pairs, time_precision
    # A third ledger may show a missing movement even when no row of the own ledger names it.
    # Read both in one batch, independently of any folds left over from the previous rebuild.
    books = defaultdict(list)
    accounts = sorted({account for account, _ in by_ledger})
    records = db.q_raw(f"""with wanted as (select unnest(?::varchar[]) account), ledger as (
            select id,payer_account,payee_account,self_account,amount,balance,trade_time,trade_time_utc,currency,
                   raw_payer_account,raw_payee_account,raw_self_account,resolution_policy
            from {db.case_flows(case_id)} where case_id=?
        ), {_posted_claims_sql(case_id)}, numbers as (
            select distinct raw_self_account from ledger where self_account in (select account from wanted)
            union select raw from possible
        )
        select * from ledger left join origins using(id)
          where own_numbers is not null or peer_numbers is not null or self_account in (select raw from possible)
             or payer_account in (select raw from possible) or payee_account in (select raw from possible)
             or raw_payer_account in (select * from numbers) or raw_payee_account in (select * from numbers)
        union all by name (select raw possible_number, account possible_book from possible)
        union all by name {_OTHER_BALANCES}
        union all by name {UNTIMED_SQL}
        union all by name {_SOURCE_BALANCES}""", [accounts, case_id, case_id, case_id, case_id])
    foreign = defaultdict(set)
    for account, unit in by_ledger:
        if unit != "CNY":
            foreign[account].add(unit)
    defaulted = _defaulted_postings(case_id, records) if foreign else set()
    possible = _possible_books(records)
    statements = [data for row in records if row["statement_json"]
                  and (data := read_statement(row["statement_json"])) is not None]
    nonbook = set(_nonbook_rows(case_id, records))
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
    shared = {r["id"]: extra for r in records if r["own_numbers"]
              and (extra := _direct_books(possible, r["own_numbers"]) - {r["self_account"]})}
    for key in _independent_bookings(case_id, [r for r in records if r["id"] in shared]):
        shared.pop(key)
    for row in records:
        if row["id"] is None:
            continue
        # Compare both ends of each movement on the verified ledger coordinates,
        # including a third book that writes only one of the accounts under review.
        if account_claims:
            for side in ("payer_account", "payee_account"):
                row[side] = account_claims.get(row["raw_" + side], row[side])
        own, currency = row["self_account"], row["currency"]
        ends = {row["payer_account"], row["payee_account"]}
        # An alternative never enters the own chain or changes a transfer's endpoints.
        distinct = len(ends) == 2
        ends.update(_direct_books(possible, (*ends, row["raw_payer_account"], row["raw_payee_account"],
                                             *(row["peer_numbers"] or ()))))
        ends.update(shared.get(row["id"], ()))
        # Even the own posting can contest another currency. It never
        # enters that ledger's balance chain or covers a booking there.
        basis = "utc" if row["trade_time_utc"] is not None else "unqualified"
        if row["id"] in defaulted or not currency:
            for account in ends | {own}:
                for unit in foreign.get(account, ()):
                    if row["trade_time"] is None:
                        undated.add((account, unit))
                    else:
                        books[(account, unit), basis].append(row)
        if row["trade_time"] is None:
            undated.update((account, currency) for account in ends | {own})
            continue
        if (own, currency) in by_ledger:
            books[(own, currency), "own"].append(row)
        if distinct:
            for account in ends:
                if account != own and (account, currency) in by_ledger:
                    books[(account, currency), basis].append(row)
    stamps = {int(row["id"]): row["trade_time"] for rows in books.values() for row in rows}
    days = {int(key) for key in time_precision.day_only(case_id, stamps)}
    minutes = {int(key) for key in time_precision.whole_minutes(case_id, stamps)}
    # Only the mirror caller supplies active same-side decisions. A copy
    # cannot erase a competing movement, a different balance or a clock
    # of different precision, even if a user linked the records.
    copies = set()
    if same_side:
        affected = set(same_side) | set(same_side.values())
        by_id = {r["id"]: r for r in records if r["id"] in affected}
        fields = ("self_account", "payer_account", "payee_account", "currency", "amount",
                  "balance", "trade_time", "trade_time_utc", "raw_self_account")
        copies = {key for key, kept in same_side.items() if key in by_id and kept in by_id
                  and (key in days) == (kept in days) and (key in minutes) == (kept in minutes)
                  and all(by_id[key][name] == by_id[kept][name] for name in fields)}

    def reach(row):
        flow_id = int(row["id"])
        return mirror_pairs.written_interval(row["trade_time"],
                                             day_only=flow_id in days and row["trade_time_utc"] is None,
                                             minute_only=flow_id in minutes)

    # Within one precision both ends of the intervals are in the same order. Index each
    # separately so a single date-only record never forces every search to scan a whole day.
    timelines, intervals = {}, defaultdict(lambda: defaultdict(list))
    for (key, basis), records in books.items():
        if copies:
            records = [row for row in records if row["id"] not in copies]
        if basis == "own":
            records.sort(key=lambda row: (row["trade_time"], int(row["id"])))
            timelines[key] = ([row["trade_time"] for row in records], records)
        for row in records:
            low, high = reach(row)
            stamp = row["trade_time_utc"] if basis == "utc" else low
            movement = row["payer_account"], row["payee_account"], row["amount"]
            if row["currency"] != key[1]:
                movement = None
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
    withheld.update(nonbook)
    return timelines, intervals, undated, withheld, reach


def _missing_movements(key, start, end, rows, intervals, reserved):
    """Other books recording a movement in the proof window need a possible booking here.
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
                    yield stamp, stamp + width, movement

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
        for low, high, movement in overlapping(basis, _clamped(start, -late), _clamped(end, -early)):
            if movement is None:
                return True
            required.append((_clamped(low, early - TOLERANCE), _clamped(high, late + TOLERANCE), movement))
    if not required:
        return False
    # A counterpart can be just outside the proof window. Each own row may explain only
    # one other-book record. No existing or about-to-be-made fold is used as evidence.
    own = defaultdict(list)
    lower, upper = min(low for low, _, _ in required), max(high for _, high, _ in required)
    for low, high, movement in overlapping("own", lower, upper):
        own[movement].append((low, high))
    # In order of earliest deadline, consume the compatible own interval that ends first.
    # Swapping it with a later-ending match leaves the latter available to every later deadline.
    for slots in own.values():
        slots.sort(key=lambda span: span[1], reverse=True)
    for low, high, transfer in sorted(required, key=lambda item: item[1]):
        slots = own[transfer]
        for index in reversed(range(len(slots))):
            left, right = slots[index]
            if left <= high and low <= right:
                slots.pop(index)
                break
        else:
            return True
    return False


def _chains_by_time(rows, reach, limit, *, declared=None):
    if any(row["balance"] is None for row in rows):
        return False
    paying = lambda row: row["self_account"] == row["payer_account"]  # noqa: E731
    seen = set()
    for row in rows:
        key = (row["trade_time"], row["amount"], paying(row), row["balance"])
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
        return False
    signed = lambda row: -Decimal(row["amount"]) if paying(row) else Decimal(row["amount"])  # noqa: E731
    # The balances the chain may stand at after each group (None: before the first record).
    states = {None}
    witness = []
    for group in groups:
        reached = set()
        for order in permutations(group):
            if declared and not in_declared_order((row for row, _, _ in order), declared):
                continue
            for state in states:
                balance, earliest = state, order[0][1]
                for row, low, high in order:
                    # Place each record as early as allowed by all preceding ones.
                    earliest = max(earliest, low)
                    if earliest > high or (balance is not None
                                           and Decimal(row["balance"]) - Decimal(balance) != signed(row)):
                        break
                    balance = row["balance"]
                else:
                    reached.add(balance)
                    valid = order
        if not reached:
            return False
        # Every feasible permutation contains the same ranks. One witness
        # per block suffices to check comparisons across disjoint blocks.
        if declared:
            witness.extend(row for row, _, _ in valid)
        states = reached
    return not declared or in_declared_order(witness, declared)
