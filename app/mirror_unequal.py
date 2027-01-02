"""One payment two books write differently: asked about, never folded here (v71, ``short`` v78).

The two-ledger rules read two rows of one amount that an account, a name or a number ties together. One true payment
may be written otherwise in the two books, and would then count twice in silence:

``fee``       the payer's row holds the fee, the receipt does not, and one of the two rows prints the fee;
``exchange``  the two rows write two currencies, and one of them prints the rate that turns one amount into the other;
``parts``     one row here, several there, under one printed batch number: they add up to it, or are marked 1/2, 2/2;
``payroll``   one row paid to nobody named, for a printed number of payments, and receipts that name its account;
``order``     a payment company stands between: neither row names the other book, both print one order number;
``remark``    neither row fills its party, and each remark names the other's holder or the end of the other's number;
``short``     each row names the other's account in full, a little less came in than went out within a day, and no
              row says why.

Each is a question to the user, and says so in its facts (``lead``). Both sides count until it is answered. A lead is
what the rows print, checked by exact arithmetic: two rows of one amount that no number ties are not asked about. It runs last, over records no rule folded and no other question holds, so it takes
nothing from any of them.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, localcontext
import re
import unicodedata

from . import db, mirror_relations, printed_figures

KINDS = ("fee", "exchange", "parts", "payroll", "order", "remark", "short")
UNLIKE = frozenset(("fee", "exchange", "parts", "payroll", "short"))  # Both sides are not of one amount.
ONE_TO_ONE = frozenset(("fee", "exchange", "short"))  # One row stands against one, never against several.
REACH_DAYS = 3
SHORT_AMOUNT, SHORT_SHARE = Decimal(50), Decimal("0.01")  # Less came in by no more than the greater of the two.
CLEARLY_APART = timedelta(minutes=10)  # The next possible partner stands further away than this.
BEFORE = timedelta(seconds=120)  # How far a receipt's clock may stand before its payment's.
PAYROLL_REACH = timedelta(days=1)
# Where a day holds more receipts than one payroll row explains, those nearest to it are read.
PAYROLL_WINDOWS = (PAYROLL_REACH, timedelta(hours=1), timedelta(minutes=10), timedelta(minutes=2))
ORDER_LENGTH, BATCH_LENGTH, LEAST_DIGITS = 10, 8, 6
SHOP_AMOUNTS = 3  # A number beside more different amounts is a shop's or a contract's, not an order's.
_WHOLE_UNITS = frozenset(("JPY", "KRW", "VND", "CLP", "ISK"))  # Currencies without a smaller unit.

_TOKEN = re.compile(r"[A-Z0-9]+(?:[-_][A-Z0-9]+)*")
_PART = re.compile(r"(?<![\d/.])(\d{1,3})\s*/\s*(\d{1,3})(?![\d/.])")
_PART_WORDS = re.compile(r"第\s*(\d{1,3})\s*[笔批次期](?:\D{0,4}共\s*(\d{1,3})\s*[笔批次期])|共\s*(\d{1,3})\s*[笔批次期]\D{0,4}第\s*(\d{1,3})\s*[笔批次期]")
_COUNT = re.compile(r"(?<![第\d.])(\d{1,5})\s*(?:笔|人|户|条|份)")
_DIGITS = re.compile(r"\d+")
_FULL = re.compile(r"\d{8,}(?:[A-Z]{3})?")  # An account number written out, no part of it masked.
# RE2 patterns for the database: what could hold a lead at all. The patterns above decide.
_SQL_COUNT = r"[0-9０-９]\s*(笔|人|户|条|份)"
_WIDE = "translate(upper(coalesce({}, '')),'０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ－＿','0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZABCDEFGHIJKLMNOPQRSTUVWXYZ-_')"
_ENDS = ("raw_payer_account", "raw_payee_account", "raw_self_account", "payer_card", "payee_card", "self_card", "self_source_card",
         "payer_account", "payee_account", "self_account")


def fold(text):
    return unicodedata.normalize("NFKC", text or "").upper()


def _calendar(digits):
    """Whether bare digits read as a date, with or without a clock (20250107, 202501070816, 20250107081608 and so on)."""
    if len(digits) not in (8, 10, 12, 14, 17) or digits[:2] not in ("19", "20"):
        return False
    try:
        date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return False
    clock = [int(digits[place:place + 2]) for place in range(8, min(len(digits), 14), 2)]
    return all(value < limit for value, limit in zip(clock, (24, 60, 60)))


def names_a_payment(token, length):
    """Whether a printed token can be an order or batch number: long enough, mostly digits, and no date, telephone or
    identity number. The accounts of the case are the caller's to exclude."""
    plain = token.replace("-", "").replace("_", "")
    if len(plain) < length or sum(map(str.isdigit, plain)) < LEAST_DIGITS:
        return False
    if all(_calendar(piece) for piece in re.split("[-_]", token)) or _calendar(plain):
        return False
    if re.fullmatch(r"(?:86)?1[3-9]\d{9}", plain):
        return False
    return not (re.fullmatch(r"\d{17}[\dX]", plain) and _calendar(plain[6:14]))


def tokens(text, length):
    return {token.replace("-", "").replace("_", "") for token in _TOKEN.findall(fold(text)) if names_a_payment(token, length)}


def part_of(text):
    """``(number, of how many)`` where a remark marks its row as one part, else None."""
    text = fold(text)
    found = {(int(one), int(all_)) for one, all_ in _PART.findall(text)}
    found |= {(int(one or last), int(all_ or first)) for one, all_, first, last in _PART_WORDS.findall(text)}
    found = {(one, all_) for one, all_ in found if 1 <= one <= all_ and all_ >= 2}
    return found.pop() if len(found) == 1 else None


def payments_stated(text):
    """The number of payments a remark says its one row stands for (共3笔, 3人), else None."""
    counts = [int(value) for value in _COUNT.findall(unicodedata.normalize("NFKC", text or ""))]
    return max(counts) if counts and max(counts) >= 2 else None


def exchanged(one, other, rate):
    """Whether ``rate``, for one unit or for a hundred, turns one ``(amount, currency)`` into the other. Banks work out
    either amount from the other, so either may be the rounded one: it agrees to the smallest unit it is written in."""
    with localcontext() as context:
        context.prec = 40
        for (amount, currency), (result, into) in ((one, other), (other, one)):
            for each in (rate, rate / 100):
                if abs(amount * each - result) <= _unit(into) or abs(result / each - amount) <= _unit(currency):
                    return True
    return False


def _unit(currency):
    return Decimal(1) if currency in _WHOLE_UNITS else Decimal("0.01")


class _Row:
    """One payment of one book, as its rows print it."""

    __slots__ = ("id", "paying", "own", "book", "payer", "payee", "amount", "currency", "utc", "at", "timed", "text", "number",
                 "holder", "fees", "rates", "ends", "in_full")

    def __init__(self, row, one_book):
        def book(number):
            return one_book.get(number, number) if number else ""
        self.id, self.paying = row["id"], row["self_account"] == row["payer_account"]
        self.own = row["self_account"]
        self.book, self.payer, self.payee = map(book, (self.own, row["payer_account"], row["payee_account"]))
        self.amount, self.currency = row["amount"], row["currency"]
        self.utc = row["trade_time_utc"] is not None
        self.at = row["trade_time_utc"] if self.utc else row["trade_time"]
        # Midnight without a zone may be a day alone.
        self.timed = self.utc or self.at.time() != time.min
        self.text, self.number = row["summary"] or "", row["trade_no"] or ""
        self.holder = (row["self_name"] or "").strip()
        self.fees, self.rates = ({value for text in printed_figures.in_text(self.text, kind) if (value := printed_figures.figure(text))}
                                 for kind in (printed_figures.FEE, printed_figures.RATE))
        self.ends = {fold(row[end]) for end in _ENDS if row[end]}
        self.in_full = bool(_FULL.fullmatch(re.sub(r"[\s-]", "", fold(row["raw_payee_account" if self.paying else "raw_payer_account"]))))

    @property
    def day(self):
        return self.at.date()


def _follows(payer, payee, days=REACH_DAYS):
    """Whether the receipt may be the payment's: no earlier, and no more than ``days`` later."""
    if payer.utc != payee.utc:
        return -1 <= (payee.day - payer.day).days <= days
    if payer.timed and payee.timed:
        return payer.at - BEFORE <= payee.at <= payer.at + timedelta(days=days)
    return 0 <= (payee.day - payer.day).days <= days


def _gap(payer, payee):
    """How far apart they stand, None where a clock is not known to the second."""
    return abs(payee.at - payer.at) if payer.timed and payee.timed and payer.utc == payee.utc else None


_COLUMNS = ",".join(f"f.{name}" for name in dict.fromkeys(("id", "amount", "currency", "trade_time", "trade_time_utc", "summary",
                                                          "trade_no", "self_name", *_ENDS)))


def _read(case_id, classes, closed):
    """``(named, payrolls, receipts, bare, ordered)``: the open rows a lead could stand on, one for each payment. ``named``:
    both ends are books of the case. ``receipts``: those that name a payroll's payer. ``ordered``: ``{(payment, receipt):
    order number}``. One statement: reading the case's rows costs more to plan than to do."""
    source, params = mirror_relations.comparison_source(classes.books, case_id)
    one_book, text = dict(classes.one_book), _WIDE.format("text")
    found = db.q_raw(f"""with closed as (select unnest(?::bigint[]) id), delivered as (
            select unnest(?::varchar[]) number,unnest(?::varchar[]) book
        ), rows as materialized (
            select {_COLUMNS},coalesce(d.book,f.self_account) book,f.self_account=f.payer_account paying,cast(f.trade_time as date) on_day,
                -- A statement delivered under several numbers is one book, whichever of them a row names.
                coalesce(p.book,f.payer_account) from_book,coalesce(r.book,f.payee_account) to_book,
                coalesce(case when f.self_account=f.payer_account then coalesce(r.book,f.payee_account) else coalesce(p.book,f.payer_account) end,'') other,
                coalesce(case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end,'') raw_other
            from {source} f left join delivered d on d.number=f.self_account
                left join delivered p on p.number=f.payer_account left join delivered r on r.number=f.payee_account
            where f.case_id=? and f.amount>0 and f.trade_time is not null and coalesce(f.self_account,'')<>''
              and f.self_account in (f.payer_account,f.payee_account) and f.payer_account is distinct from f.payee_account
              and coalesce(f.currency,'')<>'' and not exists(select 1 from closed c where c.id=f.id)
        ), books as materialized (select distinct coalesce(d.book,f.self_account) own from {db.case_flows(case_id)} f left join delivered d on d.number=f.self_account
            where f.case_id=? and coalesce(f.self_account,'')<>''
        ), both_ways as (
            select from_book,to_book from rows where other in (select own from books)
            group by all having bool_or(paying) and bool_or(not paying)
        ), payrolls as materialized (
            -- A payroll row names no account; only its receipts may name it.
            select id,book from rows where paying and other='' and raw_other='' and regexp_matches(coalesce(summary,''),'{_SQL_COUNT}')
        ), bare as materialized (
            select id,book,paying,amount,currency,on_day from rows where other='' and raw_other='' and trim(coalesce(summary,''))<>''
        ), texts as (
            select id,book,paying,amount,currency,on_day,summary text,true remark,other from rows
            union all select id,book,paying,amount,currency,on_day,trade_no,false,other from rows
        ), marks as (
            select * exclude(text),unnest(list_distinct(regexp_extract_all({text},'[A-Z0-9]+(?:[-_][A-Z0-9]+)*'))) written from texts
            where regexp_matches({text},'[A-Z0-9][A-Z0-9_-]{{{ORDER_LENGTH - 1},}}')
        ), plain as materialized (
            select *,replace(replace(written,'-',''),'_','') token from marks where length(replace(replace(written,'-',''),'_',''))>={ORDER_LENGTH}
        ), met as materialized (
            select p.id payer,r.id payee,p.token,min(p.written) written from plain p join plain r
                on r.token=p.token and r.amount=p.amount and r.currency=p.currency
            where p.paying and not r.paying and p.book<>r.book and (p.remark or r.remark) and abs(date_diff('day',p.on_day,r.on_day))<={REACH_DAYS}
              -- A row that names a third book is no payment through a company; one may name the other.
              and (p.other not in (select own from books) or p.other=r.book)
              and (r.other not in (select own from books) or r.other=p.book) group by 1,2,3
        ), shared as (
            select token,count(distinct amount) amounts from plain where token in (select token from met) group by 1
        ), chosen as (
            select 'named' lead,id,null::bigint partner,null::varchar token,null::varchar written from rows
                where other<>book and (from_book,to_book) in (select (from_book,to_book) from both_ways)
            union all select 'payroll',id,null,null,null from payrolls
            union all select 'receipt',id,null,null,null from rows where not paying and from_book in (select book from payrolls)
            -- Neither party written: only amounts that stand on both sides, in two books, within a day.
            union all select 'bare',id,null,null,null from bare b where exists(select 1 from bare o where o.amount=b.amount and o.currency=b.currency
                and o.paying<>b.paying and o.book<>b.book and abs(date_diff('day',o.on_day,b.on_day))<=1)
            union all select 'paid',payer,payee,token,written from met join shared using(token) where amounts<={SHOP_AMOUNTS}
            union all select 'got',payee,payer,token,written from met join shared using(token) where amounts<={SHOP_AMOUNTS}
        -- An import joins as written and holds the right side: the few ids stand there, not the case's rows.
        ) select chosen.lead,partner,token,written,rows.* from rows join chosen using(id) order by rows.id,partner,token""",
        [sorted(closed), list(one_book), list(one_book.values()), *params, case_id, case_id])
    leads, numbered, ordered = defaultdict(dict), [], {}
    for row in found:
        if row["lead"] == "paid":
            numbered.append(row)
        if row["id"] not in leads[row["lead"]]:
            leads[row["lead"]][row["id"]] = _Row(row, one_book)
    payrolls = {key: row for key, row in leads["payroll"].items() if payments_stated(row.text)}
    numbered = [row for row in numbered if names_a_payment(row["written"], ORDER_LENGTH)]
    accounts = _accounts(case_id, {row["token"] for row in numbered}) if numbered else ()
    for row in numbered:
        if row["token"] not in accounts:
            ordered.setdefault((leads["paid"][row["id"]], leads["got"][row["partner"]]), row["token"])
    return leads["named"], payrolls, leads["receipt"], leads["bare"], ordered


def _accounts(case_id, numbers):
    """Those of ``numbers`` the case writes as an account or a card."""
    ends = ",".join(name for name in _ENDS if name != "payer_account")
    return {row["n"] for row in db.q_raw(f"""select distinct upper(n) n from (select unnest([payer_account,{ends}]) n
        from {db.case_flows(case_id)} where case_id=?) where upper(n) in (select unnest(?::varchar[]))""", [case_id, sorted(numbers)])}


def _figures(case_id, rows, classes):
    """Add what the originals print in columns of their own, from any print of a payment."""
    prints = {other: key for key in rows for other in classes.of(key)}
    if not prints:
        return
    # A single source can contain the whole case. Filter to the requested
    # journal positions before extracting any of its fee and rate evidence.
    for found in db.q_raw(f"""with picked as materialized (
            select flow_id,source_id,source_row from flow_sources
            where case_id=? and flow_id in (select unnest(?::bigint[]))),
        noted as materialized (
            select source_id,record_no,json_extract_string(details_json,'$.{printed_figures.FIELD}') figures
            from import_records where case_id=?
              and (source_id,record_no) in (select source_id,source_row from picked)
              and contains(details_json,'"{printed_figures.FIELD}"'))
        select s.flow_id,n.figures from picked s join noted n
            on n.source_id=s.source_id and n.record_no=s.source_row
            order by s.flow_id,s.source_id,s.source_row""", [case_id, sorted(prints), case_id]):
        for entry in printed_figures.read(found["figures"]) or ():
            row = rows[prints[found["flow_id"]]]
            (row.fees if entry["kind"] == printed_figures.FEE else row.rates).add(printed_figures.figure(entry["raw"]))


def _plain(value):
    return format(value, "f")


class _Leads:
    """Payer and receipt rows that may be one payment, with what says so."""

    def __init__(self):
        self.links = {}  # (payer id, payee id): {kind, figure}

    def add(self, payer, payee, kind, figure=None):
        self.links.setdefault((payer.id, payee.id), {"kind": kind, **({"figure": figure} if figure else {})})


def _named_leads(named, leads):
    """Fee, exchange and parts, between two books that name each other."""
    relations = defaultdict(lambda: ([], []))
    for row in named.values():
        relations[row.payer, row.payee][not row.paying].append(row)
    for payers, payees in relations.values():
        by_amount = tuple(defaultdict(list) for _ in range(2))
        for side, rows in enumerate((payers, payees)):
            for row in rows:
                by_amount[side][row.amount].append(row)
        for side, rows in enumerate((payers, payees)):
            for row in rows:
                for fee in (*row.fees, sum(row.fees)) if row.fees else ():
                    other = row.amount - fee if side == 0 else row.amount + fee
                    for mate in by_amount[1 - side].get(other, ()):
                        payer, payee = (row, mate) if side == 0 else (mate, row)
                        if payer.currency == payee.currency and _follows(payer, payee):
                            leads.add(payer, payee, "fee", _plain(fee))
                if row.rates:
                    for mate in (payees, payers)[side]:
                        payer, payee = (row, mate) if side == 0 else (mate, row)
                        if payer.currency != payee.currency and _follows(payer, payee):
                            for rate in sorted(row.rates):
                                if exchanged((payer.amount, payer.currency), (payee.amount, payee.currency), rate):
                                    leads.add(payer, payee, "exchange", _plain(rate))
        _parts(payers, payees, leads)


def _short_leads(named, leads):
    """A receipt a little under a payment, between two books that name each other in full. Only rows no figure explains:
    a printed fee, rate or batch number says more than a likeness. The clock pairs what stands beside each other and far
    from any other; the rest is asked with all it can be, so that a fee nobody prints makes no series count twice."""
    told = {flow_id for pair in leads.links for flow_id in pair}
    receipts, near, back = defaultdict(list), {}, defaultdict(list)
    rows = [row for row in named.values() if row.in_full and row.id not in told]
    for row in rows:
        if not row.paying:
            receipts[row.payer, row.payee, row.currency, row.day].append(row)
    for payer in rows:
        if payer.paying:
            most = max(SHORT_AMOUNT, payer.amount * SHORT_SHARE)
            near[payer] = [payee for days in (-1, 0, 1) for payee in receipts.get((payer.payer, payer.payee, payer.currency, payer.day + timedelta(days=days)), ())
                           if 0 < payer.amount - payee.amount <= most and _follows(payer, payee, 1)]
            for payee in near[payer]:
                back[payee].append(payer)

    def beside(row, others, gap):
        found = [gap(row, other) for other in others]
        close = [other for other, apart in zip(others, found) if apart is not None and apart <= BEFORE]
        return close[0] if len(close) == 1 and None not in found and sum(apart <= CLEARLY_APART for apart in found) == 1 else None

    paired = {payer: payee for payer, payees in near.items() if (payee := beside(payer, payees, _gap)) is not None
              and beside(payee, back[payee], lambda payee, payer: _gap(payer, payee)) is payer}
    taken = set(paired.values())
    for payer, payees in near.items():
        for payee in [paired[payer]] if payer in paired else [payee for payee in payees if payee not in taken]:
            leads.add(payer, payee, "short", _plain(payer.amount - payee.amount))


def _parts(payers, payees, leads):
    marked = [defaultdict(list), defaultdict(list)]
    accounts = set().union(*(row.ends for row in (*payers, *payees)))
    for side, rows in enumerate((payers, payees)):
        for row in rows:
            for token in tokens(row.text, BATCH_LENGTH) - accounts:
                marked[side][token].append(row)
    for side in (0, 1):
        for token, wholes in marked[side].items():
            for whole in wholes:
                near = [row for row in marked[1 - side].get(token, ()) if row.currency == whole.currency and row.amount < whole.amount
                        and _follows(*((whole, row) if side == 0 else (row, whole)))]
                for part in _adding_up(whole, near):
                    leads.add(*((whole, part) if side == 0 else (part, whole)), "parts", token)


def _adding_up(whole, near):
    """Those of ``near`` that are parts of ``whole``: all within reach, else those of its day."""
    for rows in (near, [row for row in near if row.day == whole.day]):
        total = sum((row.amount for row in rows), Decimal(0))
        if len(rows) >= 2 and total == whole.amount:
            return rows
        parts = [part_of(row.text) for row in rows]
        if (rows and None not in parts and len(set(parts)) == len(parts) and len({all_ for _, all_ in parts}) == 1
                and total <= whole.amount):
            return rows
    return ()


def _payroll_leads(payrolls, receipts, leads):
    by_payer = defaultdict(list)
    for row in receipts.values():
        by_payer[row.payer, row.currency].append(row)
    for whole in payrolls.values():
        count = payments_stated(whole.text)
        near = [row for row in by_payer.get((whole.book, whole.currency), ()) if row.book != whole.book
                and row.amount <= whole.amount and _follows(whole, row, PAYROLL_REACH.days)]
        for window in PAYROLL_WINDOWS:
            # A row that prints no clock stands anywhere in its day: only the whole day holds it.
            rows = [row for row in near if window == PAYROLL_REACH or (gap := _gap(whole, row)) is not None and gap <= window]
            if rows and len(rows) <= count and sum(row.amount for row in rows) <= whole.amount:
                for row in rows:
                    leads.add(whole, row, "payroll", str(count))
                break


def _remark_leads(bare, holders, leads):
    """Neither row writes its party. Each remark must name the other: its holder, or the last digits of its number."""
    ends = defaultdict(set)
    for number in holders:
        if len(plain := re.sub(r"\D", "", number)) >= 4:
            ends[plain[-4:]].add((plain, number))
    owners = defaultdict(set)
    for number, names in holders.items():
        for name in names:
            owners[name].add(number)
    known = re.compile("|".join(map(re.escape, sorted(owners, key=lambda name: (-len(name), name))))) if owners else None

    def named(row):
        """``(numbers it may mean, holders' names it writes)``."""
        text, numbers, written = fold(row.text), set(), set()
        for match in _DIGITS.finditer(text):
            digits = match[0]
            # 2025年, 1000.00元 and 1000元 are no account.
            if len(digits) >= 4 and not re.match(r"\s*[年月元.,:]", text[match.end():]):
                numbers |= {number for plain, number in ends.get(digits[-4:], ()) if plain.endswith(digits)}
        for match in known.finditer(text) if known else ():
            written.add(match[0])
        return numbers, written

    meant = defaultdict(list)
    for row in bare.values():
        numbers, written = named(row)
        own = holders.get(row.book, set())
        others = written - own
        partners = numbers - {row.book}
        by_name = set().union(*(owners[name] for name in others)) if others else set()
        # A remark that names two people, or a number that is not that person's, names nobody for certain.
        if len(others) > 1 or by_name and partners and not by_name & partners:
            continue
        for book in (by_name & partners or by_name | partners) - {row.book}:
            meant[row.paying, row.book, book, row.amount, row.currency].append(row)
    for (paying, own, book, amount, currency), payers in sorted(meant.items(), key=lambda item: item[1][0].id):
        for payer in payers if paying else ():
            for payee in meant.get((False, book, own, amount, currency), ()):
                gap = _gap(payer, payee)
                if gap <= BEFORE if gap is not None else payer.utc == payee.utc and payer.day == payee.day:
                    leads.add(payer, payee, "remark")


def _holders(case_id, one_book):
    """``{book: the names its own rows write for its holder}``; a name of one character names nobody."""
    found = defaultdict(set)
    for row in db.q_raw(f"""select distinct self_account number,trim(self_name) name from {db.case_flows(case_id)}
            where case_id=? and coalesce(self_account,'')<>''""", [case_id]):
        names = found[one_book.get(row["number"], row["number"])]
        if len(name := fold(row["name"])) >= 2:
            names.add(name)
    return found


def leads(case_id, classes, closed):
    """``{(payer, receipt): {kind, figure}}`` between the case's open records, none of ``closed``."""
    named, payrolls, receipts, bare, ordered = _read(case_id, classes, closed)
    found = _Leads()
    if named:
        _figures(case_id, named, classes)
        _named_leads(named, found)
    if payrolls and receipts:
        _payroll_leads(payrolls, receipts, found)
    for (payer, payee), token in ordered.items():
        if _follows(payer, payee):
            found.add(payer, payee, "order", token)
    if bare:
        _remark_leads(bare, _holders(case_id, classes.one_book), found)
    _short_leads(named, found)
    return found.links


def with_leads(case_id, classes, settled, apart, groups):
    """``(groups, waiting)``: the groups, and one more for each payment two books write differently. ``waiting``: the
    ``(payer, receipt)`` that may be one as well while one of the two stands in another open question."""
    from . import event_resolution, mirror_pairs
    asked = {classes.rep(flow_id) for group in groups if group["verdict"] is None for flow_id in group["members"]}
    fixed = {classes.rep(row["id"]) for row in db.q_raw("""select flow_id id from event_members where case_id=?
        and (status='confirmed' or status='conflict' and reason<>'conflicting_event_facts')""", [case_id])}
    # Each payment is read through the print kept for it.
    closed = {*settled, *fixed, *(classes.rep(flow_id) for marks in classes.reversals for flow_id in marks),
              *(classes.rep(flow_id) for group in groups if group["verdict"] not in (None, "separate") for flow_id in group["members"]),
              *(flow_id for flow_id, kept in classes.kept.items() if flow_id != kept)}
    links, apart = leads(case_id, classes, closed | asked), classes.expand(apart)
    waiting = {pair for pair in (leads(case_id, classes, closed) if asked - closed else ())
               if not asked.isdisjoint(pair) and frozenset(pair) not in apart}
    if waiting:
        together = defaultdict(set)
        for number, group in enumerate(groups):
            if group["verdict"] is None:
                for flow_id in group["members"]:
                    together[classes.rep(flow_id)].add(number)
        waiting = {pair for pair in waiting if together.get(pair[0], set()).isdisjoint(together.get(pair[1], ()))}
    if not links:
        return groups, waiting
    opened = {pair: lead for pair, lead in links.items() if frozenset(pair) not in apart}
    asking = {flow_id for pair in opened for flow_id in pair}
    # A pair told apart is shown as answered while neither waits in another question.
    held = {flow_id for group in groups for flow_id in group["members"]}
    opened |= {pair: lead for pair, lead in links.items() if pair not in opened and not asking.intersection(pair) and not held.intersection(pair)}
    if not opened:
        return groups, waiting
    # One that stood answered in a group of its own is asked here again, about another record.
    ids = {flow_id for pair in opened for flow_id in pair}
    groups = [group for group in groups if group["verdict"] != "separate" or ids.isdisjoint(group["members"])]
    joined = mirror_pairs._Union(ids)
    for payer, payee in opened:
        joined.union(payer, payee)
    source, params = mirror_relations.comparison_source(classes.books, case_id)
    rows = mirror_pairs._candidate_rows(case_id, source, params, sorted(ids))
    dated = mirror_pairs._precision(case_id, rows)
    dated |= {row["id"] for row in rows if row["trade_time_utc"] is None and row["trade_time"].time() == time.min}
    references, orders = event_resolution.declared_references(case_id, sorted(ids)), mirror_pairs._order_numbers(rows)
    keys, judged = classes.stable(ids), defaultdict(set)
    for pair in apart:
        for flow_id in pair & ids:
            judged[flow_id].add(pair)
    sides, said = defaultdict(lambda: ([], [])), defaultdict(list)
    for row in rows:
        sides[joined.find(row["id"])][0 if row["self_account"] == row["payer_account"] else 1].append(row)
    for (payer, _), lead in sorted(opened.items()):
        said[joined.find(payer)].append(lead)
    more = []
    for root, (payers, payees) in sorted(sides.items()):
        kinds = {lead["kind"] for lead in said[root]}
        unlike = bool(kinds & UNLIKE)
        group = mirror_pairs._waiting_group(payers, payees, dated, judged, references, orders, keys, unlike or len(payers) + len(payees) > 2)
        if unlike:
            # What the two books write is known, and no account is unclear: the amounts alone are not one.
            del group["facts"]["ambiguous_accounts"]
            group["score"] = 50
        elif len(group["members"]) > 2:
            group["facts"]["met"] = True
        kind = min(kinds, key=KINDS.index)
        figures = {lead["figure"] for lead in said[root] if lead["kind"] == kind and "figure" in lead}
        group["facts"]["lead"] = {"kind": kind, **({"figure": figures.pop()} if len(figures) == 1 else {}),
                                  **({side: _sums(rows) for side, rows in (("payer", payers), ("payee", payees))} if unlike else {})}
        more.append(group)
    return groups + more, waiting


def answered(case_id, classes, parts):
    """``(groups, {(record, unit, side, single, named)})`` of the payments answered one though the two books write unlike amounts.

    ``parts``: ``{pair: what its answer was asked for}``. What the records then count is funds_projection's (covered_payments)."""
    from . import event_resolution, mirror_pairs
    if not parts:
        return [], set()
    ids = {flow_id for pair in parts for flow_id in pair}
    joined = mirror_pairs._Union(ids)
    for one, other in map(tuple, parts):
        joined.union(one, other)
    rows = [{**row, "id": flow_id} for flow_id, row in mirror_pairs._present(case_id, ids).items()]
    dated, keys = mirror_pairs._precision(case_id, rows), classes.stable(ids)
    references, sides, said = event_resolution.declared_references(case_id, sorted(ids)), defaultdict(lambda: ([], [])), {}
    for row in rows:
        sides[joined.find(row["id"])][0 if row["self_account"] == row["payer_account"] else 1].append(row)
    for pair, lead in parts.items():
        said[joined.find(min(pair))] = lead
    groups, covered = [], set()
    for root, (payers, payees) in sorted(sides.items()):
        group = mirror_pairs._waiting_group(payers, payees, dated, {}, references, {}, keys, True)
        del group["facts"]["ambiguous_accounts"]
        lead = said[root]
        group.update(verdict="same", score=100)
        group["facts"]["lead"] = {**{key: lead[key] for key in ("kind", "figure") if key in lead}, "payer": _sums(payers), "payee": _sums(payees)}
        groups.append(group)
        covered |= {(row["id"], group["key"], side, lead["kind"] in ONE_TO_ONE, lead["kind"] != "payroll")
                    for side, members in (("payer", payers), ("payee", payees)) for row in members}
    return groups, covered


def _sums(rows):
    totals = defaultdict(Decimal)
    for row in rows:
        totals[row["currency"]] += row["amount"]
    return [{"currency": currency, "amount": format(amount, ".2f")} for currency, amount in sorted(totals.items())]
