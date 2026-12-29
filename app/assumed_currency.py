"""Rows whose original states no currency, beside another original of the account that states a foreign one.

Such a row is booked in CNY (``source_ledger.BLANK_CURRENCY``). That is an assumption, not a fact, and tells no two rows
apart (ruling of 2026-12-29): the row is compared in the currency that the other original states. Rows alike in every
field count once, in the stated currency, where a balance, a number of the bank's own or the whole of what both files
list proves it. Every other pair counts twice and is asked, one question for the two files. Two originals that each
state their currency are two books. A row without a partner counts as it is booked; where its file is proven the book that
another states in a foreign currency, the file asks one question for all such rows (``source_ledger.open_questions``).

``assumed_currencies`` keeps what a rebuild of the same-side groups found, ``settled`` where the row is counted by one
that states the currency: from then on it shows that currency (``source_ledger``)."""
from collections import defaultdict
import datetime
import re
from typing import NamedTuple

from . import db, importer
from .principal_ledger import KNOWN_CURRENCIES

# So many rows of different amounts, all that two files list of an account over the days both cover, prove one book.
BOOK_ROWS = 3
SHOWN = "原件未写币种，按记作同一笔的另一份原件计为 {0}"
ASSUMED = "有原件未写币种，按人民币计"
DOUBTED = "原件未写币种，按人民币计入；同一原件的其他行已证明是 {0}，这一行可能也是，待判定"


class Reading(NamedTuple):
    compared: dict   # {flow: the currency it is compared in}, CNY where others state two
    once: set        # pairs that are one payment
    asked: dict      # {pair: the two files it is asked for}
    assumed: set     # the flows of these own numbers that no original states a currency of
    doubted: dict    # {flow: (file, currency)} of the assumed rows of a file proven the book another states in that currency


NOTHING = Reading({}, set(), {}, set(), {})


def _foreign(case_id):
    return db.q_raw("""select 1 from flows where case_id=? and currency<>'CNY' and currency in (select unnest(?::varchar[]))
        limit 1""", [case_id, list(KNOWN_CURRENCIES)])


def _listed(case_id, book, standing):
    """``{flow: row}`` of the own numbers of which a foreign row meets one in CNY, each with ``files``: what each file
    that lists it states of the currency (True) or leaves open (False)."""
    from .source_ledger import BLANK_CURRENCY
    rows = db.q_raw(f"""
        with rows as materialized (
          select id,self_account own,payer_account=self_account paid,amount,balance,trade_time_utc is not null utc,
                 coalesce(trade_time_utc,trade_time) moment,currency
          from {book} where case_id=? and amount<>0 and trade_time is not null and coalesce(self_account,'')<>''
            and id in (select id from {standing} where case_id=?)
        ), stated as materialized (
          select * from rows where currency<>'CNY' and currency in (select unnest(?::varchar[]))
        ), met as (
          select distinct unnest([s.own,b.own]) own from stated s join rows b on b.currency='CNY' and b.amount=s.amount and b.paid=s.paid
            and b.utc=s.utc and b.moment between s.moment-interval 1 day and s.moment+interval 1 day
            and (b.own=s.own or b.moment=s.moment and b.balance=s.balance)
        )
        select f.* replace(r.own as self_account),r.own,r.paid,r.utc,r.moment,l.source_id,l.member_path,l.basis
        from rows r join {book} f on f.case_id=? and f.id=r.id
        join (select fs.flow_id,fs.source_id,i.member_path,json_extract_string(i.details_json,'$.currency_basis') basis
              from flow_sources fs join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
              join import_records i on i.case_id=fs.case_id and i.source_id=fs.source_id and i.record_no=fs.source_row
              where fs.case_id=? and i.case_id=? and i.disposition in ('imported','duplicate')) l on l.flow_id=r.id
        where r.own in (select own from met) order by r.id""",
                    [case_id, case_id, list(KNOWN_CURRENCIES), case_id, case_id, case_id])
    found = {}
    for row in rows:
        path = row.pop("member_path") or ""
        # The sheets of one workbook are one file: nothing tells whether one of them lists the rows of another again.
        workbook = re.fullmatch(r"(|.+/)worksheets/[0-9]{4}", path)
        file, basis = (row.pop("source_id"), workbook[1] if workbook else path), row.pop("basis")
        files = found.setdefault(row["id"], {**row, "files": {}})["files"]
        files[file] = files.get(file, False) or basis not in BLANK_CURRENCY
    return found


def _facts(row):
    """All that a row states but its currency and its own number, as the import compares two rows."""
    return importer._posting_key({**row, "currency": "", "self_account": ""})


def _slot(row):
    return row["own"], row["utc"], row["moment"], row["amount"], row["paid"]


def _party(row):
    side = "payee" if row["paid"] else "payer"
    return row[side + "_account"] or "", row[side + "_name"] or ""


def read(case_id, book, standing, bank):
    """What the case's rows without a currency are beside those that state one. ``book``: the flows of the case under the
    numbers it reads; ``standing``: those that count; ``bank``: the numbers it issued (``same_side_pairs._BankNumbers``)."""
    from . import account_identity
    if not _foreign(case_id):
        return NOTHING
    rows = _listed(case_id, book, standing)
    open_rows = {flow_id for flow_id, row in rows.items() if row["currency"] == "CNY" and not all(row["files"].values())}
    if not open_rows:
        return NOTHING
    assumed = {flow_id for flow_id in open_rows if not any(rows[flow_id]["files"].values())}
    foreign = [flow_id for flow_id, row in rows.items() if row["currency"] != "CNY" and row["currency"] in KNOWN_CURRENCIES
               and any(row["files"].values())]

    # The rows of one own number, moment, amount and way; and those a day at most apart, for the rules on times.
    slots, near = defaultdict(list), defaultdict(list)
    for flow_id in foreign:
        slots[_slot(rows[flow_id])].append(flow_id)
        near[_near(rows[flow_id])].append(flow_id)
    in_cny = {_slot(row) for flow_id, row in rows.items() if row["currency"] == "CNY" and any(row["files"].values())}
    compared, torn = {}, set()
    for flow_id in sorted(open_rows):
        row = rows[flow_id]
        at_once = {rows[other]["currency"] for other in slots[_slot(row)]}
        around = at_once or {rows[other]["currency"] for other in near[_near(row)]
                             if abs(rows[other]["moment"] - row["moment"]) <= datetime.timedelta(days=1)}
        if at_once and (len(at_once) > 1 or _slot(row) in in_cny):
            # Two originals state two currencies for it: it belongs to neither by itself.
            torn.add(flow_id)
            compared[flow_id] = "CNY"
        elif flow_id in assumed and len(around) == 1:
            [compared[flow_id]] = around

    def apart(one, other):
        ends = [{"own": row["own"], "number": importer._posting_key(row)[0], "moment": row["moment"]} for row in (one, other)]
        return (one["balance"] is not None and other["balance"] is not None and one["balance"] != other["balance"]
                or account_identity.same_party(_party(one), _party(other)) == "apart"
                or all(end["number"] for end in ends) and bank.two(*ends))

    def told(row):
        """Its balance or its number tells the row from every other of the account."""
        clocked = row["moment"].time() != datetime.time()
        number = importer._posting_key(row)[0]
        return bool(row["balance"] and row["balance"] != row["amount"] and (clocked or number)
                    or number and bank.issued(row["own"], number, row["moment"]))

    # One to one: the rows alike in every field first, then those that nothing tells apart.
    pairs, exact, taken = set(), set(), set()
    for alike in (True, False):
        for flow_id in sorted(open_rows):
            if (flow_id in taken and flow_id not in torn) or not slots[_slot(rows[flow_id])]:
                continue
            row, currencies = rows[flow_id], set()
            for other_id in slots[_slot(row)]:
                other = rows[other_id]
                if ((flow_id, other_id) in pairs or other["currency"] in currencies or (other_id in taken and flow_id not in torn)
                        or row["files"].keys() & other["files"].keys() and alike
                        or (_facts(row) == _facts(other)) != alike or not alike and apart(row, other)):
                    continue
                pairs.add((flow_id, other_id))
                currencies.add(other["currency"])
                if alike:
                    exact.add((flow_id, other_id))
                taken |= {flow_id, other_id}
                if flow_id not in torn:
                    break

    listed = defaultdict(set)
    for flow_id, row in rows.items():
        for file in row["files"]:
            listed[file, row["own"]].add(flow_id)

    def couples(pair):
        one, other = (rows[flow_id]["files"] for flow_id in pair)
        return [(left, right) for left in sorted(one) if not one[left] for right in sorted(other) if other[right]]

    paired = defaultdict(set)
    for pair in exact - {pair for pair in exact if pair[0] in torn}:
        for couple in couples(pair):
            paired[(*couple, rows[pair[0]]["own"])].add(pair)

    def one_book(couple, own):
        """Whether the two files are one book: rows proven one by one, or all that both list over the days both cover."""
        found = paired[(*couple, own)]
        if sum(told(rows[flow_id]) for flow_id, _ in found) >= BOOK_ROWS:
            return True
        if len({rows[flow_id]["amount"] for flow_id, _ in found}) < BOOK_ROWS:
            return False
        sides = [{flow_id: rows[flow_id]["moment"].date() for flow_id in listed[file, own]} for file in couple]
        low, high = max(min(side.values()) for side in sides), min(max(side.values()) for side in sides)
        ends = {flow_id for pair in found for flow_id in pair}
        return all(flow_id in ends for side in sides for flow_id, day in side.items() if low <= day <= high)

    proved = {key for key in paired if one_book(key[:2], key[2])}
    once, asked = set(), {}
    for pair in sorted(pairs):
        own = rows[pair[0]]["own"]
        if pair in exact and pair[0] not in torn and (told(rows[pair[0]]) or any((*couple, own) in proved for couple in couples(pair))):
            once.add((min(pair), max(pair)))
        else:
            asked[min(pair), max(pair)] = min(couples(pair), default=None)
    asked.update(_other_numbers(rows, open_rows, foreign, couples, apart))
    books = defaultdict(set)
    for one, other, own in proved:
        books[one, own].update(rows[pair[1]]["currency"] for pair in paired[one, other, own])
    doubted = {flow_id: ("/".join(file), "、".join(sorted(books[file, rows[flow_id]["own"]]))) for flow_id in sorted(assumed)
               for file in sorted(rows[flow_id]["files"]) if (file, rows[flow_id]["own"]) in books}
    return Reading(compared, once, {pair: couple for pair, couple in asked.items() if pair not in once}, assumed, doubted)


def _near(row):
    return row["own"], row["utc"], row["amount"], row["paid"]


def _other_numbers(rows, open_rows, foreign, couples, apart):
    """The rows two own numbers list with the same moments, amounts and balances, ``BOOK_ROWS`` of them at least: the
    two may be one book under two numbers. What proves that compares one currency, so they are asked."""
    moving, met = defaultdict(list), defaultdict(list)
    for flow_id in foreign:
        if (row := rows[flow_id])["balance"] and row["balance"] != row["amount"]:
            moving[row["utc"], row["moment"], row["amount"], row["paid"], row["balance"]].append(flow_id)
    for flow_id in sorted(open_rows):
        row = rows[flow_id]
        for other_id in moving.get((row["utc"], row["moment"], row["amount"], row["paid"], row["balance"]), ()):
            other = rows[other_id]
            if other["own"] != row["own"] and not row["files"].keys() & other["files"].keys() and not apart(row, other):
                met[row["own"], other["own"]].append((flow_id, other_id))
    found = {}
    for pairs in met.values():
        if len({rows[flow_id]["amount"] for flow_id, _ in pairs}) >= BOOK_ROWS:
            found.update(((min(pair), max(pair)), min(couples(pair), default=None)) for pair in pairs)
    return found


def of_case(case_id, *, settled=False):
    """A join of the flows ``f`` with the currency each is compared in, or shown in where ``settled``; "" without any."""
    chosen = "settled" if settled else "compared"
    if not db.q_raw(f"select 1 from assumed_currencies where case_id=? and {chosen} limit 1", [case_id]):
        return ""
    return f"""left join assumed_currencies assumed on assumed.case_id=f.case_id and assumed.flow_id=f.id
        and assumed.{chosen}"""


def notes(case_id, flow_ids):
    """``{flow: (currency, why)}`` of the rows that show, or are asked in, a currency that an original of theirs does not state."""
    return {row["flow_id"]: (row["currency"], SHOWN.format(row["currency"])) if row["settled"] else
            ("CNY", DOUBTED.format(row["currency"]) if row["file"] else ASSUMED) for row in db.q_raw(
        "select flow_id,currency,settled,file from assumed_currencies where case_id=? and flow_id in (select unnest(?::bigint[]))",
        [case_id, sorted(flow_ids)])}


def store(case_id, currencies):
    db.x("delete from assumed_currencies where case_id=?", [case_id])
    if currencies:
        db.x("""insert into assumed_currencies(case_id,flow_id,currency,compared,settled)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),true,false""", [case_id, *map(list, zip(*sorted(currencies.items())))])


def settle(case_id, found, folds, asked):
    """Mark the rows without a currency that are counted by one that states it, and those their file asks about.
    ``asked``: the rows of an open pair, which that question covers."""
    kept = {flow_id: kept_id for flow_id, kept_id in folds if flow_id in found.assumed and kept_id != flow_id}
    if kept:
        db.x("""insert into assumed_currencies(case_id,flow_id,currency,compared,settled)
                select ?,p.flow_id,f.currency,false,true from (select unnest(?::bigint[]) flow_id,unnest(?::bigint[]) kept_id) p
                join flows f on f.case_id=? and f.id=p.kept_id and f.currency<>'CNY' and trim(f.currency)<>''
                on conflict(case_id,flow_id) do update set currency=excluded.currency,settled=true""",
             [case_id, list(kept), list(kept.values()), case_id])
    doubted = [(flow_id, currency, file) for flow_id, (file, currency) in found.doubted.items() if flow_id not in kept and flow_id not in asked]
    if doubted:
        db.x("""insert into assumed_currencies(case_id,flow_id,currency,compared,settled,file)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),false,false,unnest(?::varchar[])
                on conflict(case_id,flow_id) do update set file=excluded.file""", [case_id, *map(list, zip(*doubted))])


def questions(case_id, flow_ids=None):
    """The rows whose file asks for their currency, as ``source_ledger._asking_rows`` lists a row's own question, with ``book``."""
    if not db.q_raw("select 1 from assumed_currencies where case_id=? and file is not null limit 1", [case_id]):
        return []
    return db.q_raw(f"""select l.source_id,i.record_no,i.member_path,i.source_row,m.sha256,'currency' field,a.flow_id,null::bigint again,
            'CNY' currency,'counted' state,a.file book,null::bigint asks_at,false owner_open,false scale_open
        from assumed_currencies a join flow_sources l on l.case_id=a.case_id and l.flow_id=a.flow_id
        join import_source_operations op on op.case_id=l.case_id and op.source_id=l.source_id and op.active
        join import_records i on i.case_id=l.case_id and i.source_id=l.source_id and i.record_no=l.source_row
        left join import_members m on m.case_id=i.case_id and m.source_id=i.source_id and m.member_path=i.member_path
        where a.case_id=? and a.file is not null and (?::bigint[] is null or list_contains(?::bigint[],a.flow_id))
          and a.flow_id in (select id from {db.case_source_flows(case_id)} where case_id=?)
        qualify row_number() over (partition by a.flow_id order by l.source_id,i.record_no)=1
        order by l.source_id,i.record_no""", [case_id, *[None if flow_ids is None else sorted(flow_ids)] * 2, case_id])
