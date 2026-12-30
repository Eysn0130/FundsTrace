"""Rows whose original states no currency, beside another original of the account that states a foreign one.

Such a row is booked in CNY (``source_ledger.BLANK_CURRENCY``). That is an assumption, not a fact, and tells no two rows
apart (ruling of 2026-12-29): the row is compared in the currency that the other original states. Rows alike in every
field count once, in the stated currency, where a balance, a number of the bank's own or the whole of what both files
list proves it. Every other pair counts twice and is asked, one question for the two files. Two originals that each
state their currency are two books.

The book of the other party may state the currency as well: the two-book rules (``mirror_pairs``) read the row in it
(``lend``), and join the two or ask as ever. Joined or asked it shows that currency (``lent_currencies``), else CNY again.

A row without a partner counts as it is booked. Once one row of its file is one payment with a row stated in a foreign
currency, by proof or by an answer, the assumption is refuted for that file, which asks one question for all such rows
(``doubt``, ``source_ledger.open_questions``). One answer (``answers``) settles it for every row of that account the file
lists without a currency: they count in the currency said, or stay in CNY ``as_counted``. It is kept with the import
(``services.import_answers``), and what is counted follows from it anew each time the pairs are derived.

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
OPEN = "原件未写币种，对方账本中可能的同一笔写明 {0}，待判定期间按 {0} 计"
TOLD = "原件未写币种，按你的答复计为 {0}"
AS_COUNTED = "as_counted"
FIELD = "currency"
DOUBTED = "原件未写币种，按人民币计入；同一原件的其他行已证明是 {0}，这一行可能也是，待判定"


class Reading(NamedTuple):
    compared: dict   # {flow: the currency it is compared in}, CNY where others state two
    once: set        # pairs that are one payment
    asked: dict      # {pair: the two files it is asked for}
    assumed: set     # the flows of these own numbers that no original states a currency of


NOTHING = Reading({}, set(), {}, set())


def _foreign(case_id):
    return db.q_raw("""select 1 from flows where case_id=? and currency<>'CNY' and currency in (select unnest(?::varchar[]))
        limit 1""", [case_id, list(KNOWN_CURRENCIES)])


def _listed(case_id, book, standing):
    """``{flow: row}`` of the own numbers of which a foreign row meets one in CNY, each with ``files``: what each file
    that lists it states of the currency (True) or leaves open (False)."""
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
        select f.* replace(r.own as self_account),r.own,r.paid,r.utc,r.moment
        from rows r join {book} f on f.case_id=? and f.id=r.id
        where r.own in (select own from met) order by r.id""",
                    [case_id, case_id, list(KNOWN_CURRENCIES), case_id])
    files = defaultdict(dict)
    for row in _places(case_id, [row["id"] for row in rows]):
        file = _file(row["source_id"], row["member_path"])
        files[row["flow_id"]][file] = files[row["flow_id"]].get(file, False) or not row["silent"]
    return {row["id"]: {**row, "files": files[row["id"]]} for row in rows if row["id"] in files}


def _sources(case_id, flow_ids):
    return [row["source_id"] for row in db.q_raw("""select distinct s.source_id from flow_sources s
        join import_source_operations op on op.case_id=s.case_id and op.source_id=s.source_id and op.active
        where s.case_id=? and s.flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(flow_ids)])]


def _places(case_id, flow_ids):
    """Where the active files list these rows, and whether they leave the currency open there (``silent``)."""
    from .source_ledger import BLANK_CURRENCY
    if not (sources := _sources(case_id, flow_ids)):
        return []
    silent = "coalesce(list_contains($2::varchar[],json_extract_string(details_json,'$.currency_basis')),false) silent"
    return db.q_raw(f"""with noted as materialized ({db.noted_sql(case_id, sources, silent, "disposition in ('imported','duplicate')")})
        select s.flow_id,s.source_id,n.member_path,n.silent from flow_sources s
        join noted n on n.source_id=s.source_id and n.record_no=s.source_row
        where s.case_id=$1 and s.flow_id in (select unnest($3::bigint[])) order by s.flow_id,s.source_id,s.source_row""",
                    [case_id, sorted(BLANK_CURRENCY), sorted(flow_ids)])


def _unstated(case_id, flow_ids):
    """Those of these rows of which no original states a currency."""
    silent = {}
    for row in _places(case_id, flow_ids):
        silent[row["flow_id"]] = silent.get(row["flow_id"], True) and row["silent"]
    return {flow_id for flow_id, found in silent.items() if found}


def _file(source_id, path):
    # The sheets of one workbook are one file: nothing tells whether one of them lists the rows of another again.
    workbook = re.fullmatch(r"(|.+/)worksheets/[0-9]{4}", path or "")
    return source_id, workbook[1] if workbook else path or ""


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
        ends = [{"id": row["id"], "own": row["own"], "number": importer._posting_key(row)[0], "moment": row["moment"]} for row in (one, other)]
        return (one["balance"] is not None and other["balance"] is not None and one["balance"] != other["balance"]
                or account_identity.same_party(_party(one), _party(other)) == "apart"
                or all(end["number"] for end in ends) and bank.two(*ends))

    def told(row):
        """Its balance or its number tells the row from every other of the account."""
        clocked = row["moment"].time() != datetime.time()
        number = importer._posting_key(row)[0]
        return bool(row["balance"] and row["balance"] != row["amount"] and (clocked or number)
                    or number and bank.issued(row["own"], number, row["moment"]))

    # What the headings call the numbers that ``apart`` may compare, read at once.
    shared = slots.keys() & {_slot(rows[flow_id]) for flow_id in open_rows}
    bank.read_kinds(flow_id for flow_id in (*open_rows, *foreign) if _slot(rows[flow_id]) in shared and importer._posting_key(rows[flow_id])[0])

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
    return Reading(compared, once, {pair: couple for pair, couple in asked.items() if pair not in once}, assumed)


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
    asked = [case_id, sorted(flow_ids)]
    found = {row["flow_id"]: (row["currency"], SHOWN.format(row["currency"])) if row["settled"] else
             ("CNY", DOUBTED.format(row["currency"]) if row["file"] else ASSUMED) for row in db.q_raw(
        "select flow_id,currency,settled,file from assumed_currencies where case_id=? and flow_id in (select unnest(?::bigint[]))", asked)}
    return found | {row["flow_id"]: (row["currency"], (TOLD if row["told"] else SHOWN if row["joined"] else OPEN).format(row["currency"])) for row in db.q_raw(
        "select flow_id,currency,joined,told from lent_currencies where case_id=? and flow_id in (select unnest(?::bigint[]))", asked)}


def store(case_id, currencies):
    db.x("delete from assumed_currencies where case_id=?", [case_id])
    if currencies:
        db.x("""insert into assumed_currencies(case_id,flow_id,currency,compared,settled)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),true,false""", [case_id, *map(list, zip(*sorted(currencies.items())))])


def settle(case_id, assumed, folds):
    """Mark the rows without a currency that are counted by one that states it."""
    kept = {flow_id: kept_id for flow_id, kept_id in folds if flow_id in assumed and kept_id != flow_id}
    if kept:
        db.x("""insert into assumed_currencies(case_id,flow_id,currency,compared,settled)
                select ?,p.flow_id,f.currency,false,true from (select unnest(?::bigint[]) flow_id,unnest(?::bigint[]) kept_id) p
                join flows f on f.case_id=? and f.id=p.kept_id and f.currency<>'CNY' and trim(f.currency)<>''
                on conflict(case_id,flow_id) do update set currency=excluded.currency,settled=true""",
             [case_id, list(kept), list(kept.values()), case_id])


def state(case_id):
    return db.q_raw("""select flow_id,currency,settled,file,false lent from assumed_currencies where case_id=$1
        union all select flow_id,currency,joined,case when told then 'told' end,true from lent_currencies where case_id=$1 order by flow_id,lent""", [case_id])


def take_back(case_id):
    """Read every row as it is booked again, before the two-book rules look at the case anew."""
    db.x("delete from lent_currencies where case_id=?", [case_id])
    # ``lend`` reads a file whole: what ``doubt`` noted of it at the last run would leave its rows out.
    db.x("delete from assumed_currencies where case_id=? and not compared and not settled", [case_id])
    db.x("update assumed_currencies set file=null where case_id=? and file is not null", [case_id])


def _opposite(case_id, currencies, flow_ids=None):
    """``{flow: currency}``: the currency of the opposite row nearest to each of ``flow_ids``; without them, of every row in
    CNY that meets one in ``currencies`` at all, whichever is nearest. A copy without a currency goes by the one it is
    compared in: it holds no payment for CNY against its own original."""
    from . import mirror_pairs, mirror_unequal
    chosen = ("r.currency='CNY' and r.id not in (select flow_id from assumed_currencies where case_id=$1) and $7::bigint[] is null"
              if flow_ids is None else "r.id in (select unnest($7::bigint[]))")
    return {row["id"]: row["currency"] for row in db.q_raw(f"""with rows as materialized (
          select id,self_account own,payer_account=self_account paid,amount,coalesce(case when f.currency='CNY' then (select a.currency
                     from assumed_currencies a where a.case_id=$1 and a.flow_id=f.id) end,f.currency,'') currency,trade_time_utc is not null utc,
                 coalesce(trade_time_utc,trade_time) moment,
                 coalesce(case when payer_account=self_account then payee_account else payer_account end,'') other
          from {db.case_flows(case_id)} f where case_id=$1 and amount>0 and trade_time is not null and coalesce(self_account,'')<>''
            and payer_account is distinct from payee_account and self_account in (payer_account,payee_account)
        ), unstated as materialized (select r.* from rows r where {chosen}
        ), books as materialized (select distinct own from rows
        ), stating as materialized (select * from rows s where s.currency in (select unnest($2::varchar[]))), met as (
          select u.id,s.currency,s.id other_id,s.moment,u.moment own_moment,u.other=s.own or s.other=u.own named,true alike
          from unstated u join stating s on s.amount=u.amount and s.paid<>u.paid and s.own<>u.own and s.utc=u.utc
            and s.moment between u.moment-to_days($3) and u.moment+to_days($3)
          where (u.other=s.own or u.other not in (select own from books)) and (s.other=u.own or s.other not in (select own from books))
            and (u.other=s.own or s.other=u.own or s.moment between u.moment-interval 1 day and u.moment+interval 1 day)
          -- One payment less a fee (mirror_unequal), where the two books name each other.
          union all select u.id,s.currency,s.id,s.moment,u.moment,true,false from unstated u join stating s on s.own=u.other and s.other=u.own
            and s.paid<>u.paid and s.utc=u.utc and s.moment between u.moment-to_days($4) and u.moment+to_days($4)
          where (case when u.paid then u.amount-s.amount else s.amount-u.amount end) between 0.01 and greatest($5,$6*greatest(u.amount,s.amount))
        )
        select id,currency from met
        qualify row_number() over (partition by id
            order by alike desc,named desc,abs(epoch_us(moment)-epoch_us(own_moment)),currency<>'CNY',currency,other_id)=1
        order by id""", [case_id, sorted(currencies), mirror_pairs.PENDING_DAYS.days, mirror_unequal.REACH_DAYS,
                         mirror_unequal.SHORT_AMOUNT, mirror_unequal.SHORT_SHARE, None if flow_ids is None else sorted(flow_ids)])}


def lend(case_id):
    """``{flow: currency}``: the rows without a currency read in the foreign one that the other party's book states, until
    ``keep``. A row goes by the opposite row of its amount nearest to it, one that a book in CNY holds first of two as near.
    With them go the other rows of the same file and account, whose balances run through all, unless some stand by CNY."""
    told = _told(case_id)
    _write_lent(case_id, {flow_id: (currency, False, True) for flow_id, currency in told.items()})
    if not told and not _foreign(case_id):
        return {}
    foreign = set(KNOWN_CURRENCIES) - {"CNY"}
    # The notes of the originals are read for the rows that meet a foreign one alone, and for their files.
    met = _unstated(case_id, _opposite(case_id, foreign))
    books = _silent_books(case_id, met) if met else {}
    held = {row["flow_id"] for row in db.q_raw("select flow_id from assumed_currencies where case_id=?", [case_id])}
    silent = set().union(*books.values()) - held - told.keys()
    near = _opposite(case_id, foreign | {"CNY"}, silent) if silent else {}
    lent = {flow_id: near[flow_id] for flow_id in met if near.get(flow_id, "CNY") != "CNY"}
    if not lent:
        return told
    for flows in books.values():
        currencies = {near[flow_id] for flow_id in flows if flow_id in near}
        if len(currencies) == 1 and not lent.keys().isdisjoint(flows):
            lent = dict.fromkeys(flows, *currencies) | lent
    lent = {flow_id: currency for flow_id, currency in lent.items() if flow_id not in held}
    lent |= told
    _write_lent(case_id, {flow_id: (currency, False, flow_id in told) for flow_id, currency in lent.items()})
    return lent


def _silent_books(case_id, flow_ids):
    """``{(file, own number): the rows without a currency it lists}`` of the files that list one of ``flow_ids`` without one."""
    books, wanted, sources = defaultdict(set), set(flow_ids), set(_sources(case_id, flow_ids))
    own = {row["id"]: row["own"] for row in db.q_raw("""select id,self_account own from flows where case_id=? and id in (
        select flow_id from flow_sources where case_id=? and source_id in (select unnest(?::varchar[])))""", [case_id, case_id, sorted(sources)])}
    places = _places(case_id, own)
    stated = {row["flow_id"] for row in places if not row["silent"]}
    for row in places:
        if row["source_id"] in sources and row["flow_id"] not in stated:
            books[_file(row["source_id"], row["member_path"]), own[row["flow_id"]]].add(row["flow_id"])
    return {book: flows for book, flows in sorted(books.items()) if not wanted.isdisjoint(flows)}


def _write_lent(case_id, lent):
    take_back(case_id)
    if lent:
        db.x("""insert into lent_currencies(case_id,flow_id,currency,joined,told)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::boolean[]),unnest(?::boolean[])""",
             [case_id, list(lent), *map(list, zip(*lent.values()))])


def keep(case_id, lent, joined, asked):
    """Of the rows ``lend`` gave a currency, leave it to those the two-book rules joined with a row that states it
    (``joined``: pairs), or ask about beside one (``asked``: groups), and to those the user said it of."""
    if not lent:
        return
    told = {row["flow_id"] for row in db.q_raw("select flow_id from lent_currencies where case_id=? and told", [case_id])}
    prints = defaultdict(set)
    for row in db.q_raw("select flow_id,kept_id from same_side_folds where case_id=?", [case_id]):
        prints[row["kept_id"]].add(row["flow_id"])
    kept = {flow_id: (lent[flow_id], False, True) for flow_id in told}
    for groups, one in ((asked, False), (joined, True)):
        for members in groups:
            # A row the user said the currency of states it, for the other party's book too.
            if not all(flow_id in lent and flow_id not in told for flow_id in members):
                kept |= {copy: (lent[flow_id], one, copy in told) for flow_id in members if flow_id in lent
                         for copy in prints.get(flow_id, set()) | {flow_id} if copy in lent}
    _write_lent(case_id, kept)


def doubt(case_id):
    """Note the rows of every file that is refuted: the others it lists of that account without a currency. What another
    question holds, or a row that states CNY is one payment with, is left out."""
    said = answers(case_id)
    proven = {row["flow_id"]: row["currency"] for row in db.q_raw("""select flow_id,currency from assumed_currencies where case_id=$1 and settled
        union all select flow_id,currency from lent_currencies where case_id=$1 and joined""", [case_id])}
    if not proven:
        return
    books = _silent_books(case_id, proven)
    held = {row["flow_id"] for row in db.q_raw("""select flow_id from lent_currencies where case_id=$1
        union select unnest([left_id,right_id]) from same_side_group_pairs where case_id=$1 and judged is null
        union select m.flow_id from mirror_group_members m join mirror_groups g on g.case_id=m.case_id and g.group_key=m.group_key
            where m.case_id=$1 and g.verdict is null""", [case_id])}
    # One payment with a row of another silent book proves nothing of the currency.
    pairs = {row["flow_id"]: row["other"] for row in db.q_raw("""select flow_id,case when flow_id=kept_id then peer_id else kept_id end other
        from mirror_pairs where case_id=? and flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(set().union(*books.values()))])}
    silent = _unstated(case_id, pairs.values())
    held |= {flow_id for flow_id, other in pairs.items() if other not in silent}
    found = {}
    for (file, own), flows in books.items():
        if (file, own) in said:
            continue
        currencies = "、".join(sorted({proven[flow_id] for flow_id in flows if flow_id in proven}))
        for flow_id in flows - held - proven.keys():
            found.setdefault(flow_id, (currencies, "/".join(file)))
    if found:
        db.x("""insert into assumed_currencies(case_id,flow_id,currency,compared,settled,file)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),false,false,unnest(?::varchar[])
                on conflict(case_id,flow_id) do update set file=excluded.file""",
             [case_id, list(found), *map(list, zip(*found.values()))])


def valid_answer(value):
    return value == AS_COUNTED or value in KNOWN_CURRENCIES and value != "CNY"


def answers(case_id):
    """``{(file, own number): the answer}`` in force, each with ``value`` and the row it was given at."""
    from .services import import_answers
    told = import_answers.told(case_id, FIELD)
    if not told:
        return {}
    own = {(row["source_id"], row["record_no"]): row["own"] for row in db.q_raw("""select s.source_id,s.source_row record_no,f.self_account own
        from flow_sources s join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where s.case_id=? and s.source_id in (select unnest(?::varchar[])) and s.source_row in (select unnest(?::bigint[]))""",
        [case_id, sorted({row["source_id"] for row in told}), sorted({row["record_no"] for row in told})])}
    return {(_file(row["source_id"], row["member_path"]), own[row["source_id"], row["record_no"]]): row
            for row in sorted(told, key=lambda row: row["at"]) if (row["source_id"], row["record_no"]) in own}


def _told(case_id):
    """``{flow: currency}`` of the rows whose file the user said the currency of, but for those another original states one of."""
    said = {book: row for book, row in answers(case_id).items() if row["value"] != AS_COUNTED}
    if not said:
        return {}
    # A row only compared with another file's may have turned out another payment: it is told as the rest is.
    held = {row["flow_id"] for row in db.q_raw("select flow_id from assumed_currencies where case_id=? and settled", [case_id])}
    return {flow_id: said[book]["value"] for book, flows in _silent_books(case_id, _all_of(case_id, said)).items() if book in said
            for flow_id in flows - held}


def may_answer(case_id, source_id, member_path, source_row):
    """Whether this row asks for the currency of its file, or the file's question was answered: the answer may be changed."""
    if any(row["source_id"] == source_id and row["member_path"] == member_path and row["source_row"] == source_row for row in questions(case_id)):
        return True
    return any(row["source_id"] == source_id and row["member_path"] == member_path and row["source_row"] == source_row
               for row in answers(case_id).values())


def answered(case_id):
    """Count anew what an answer given or taken back changes."""
    from . import mirror_pairs
    mirror_pairs.rebuild(case_id)


def listed(case_id):
    """The accounts of the case's files that ask for the currency of their rows, then those answered: each with the row that
    asks, how many rows the answer is about, the currency other rows of the file are proven in, and the answer."""
    waiting = {}
    for row in questions(case_id):
        waiting.setdefault(row["book"], []).append(row)
    said = answers(case_id)
    [names, currencies] = [{row["source_id"]: row["filename"] for row in db.q_raw("select source_id,filename from import_sources where case_id=?", [case_id])},
                           [row["currency"] for row in db.q_raw(f"""select distinct currency from {db.case_flows(case_id)} where case_id=?
                               and currency<>'CNY' and currency in (select unnest(?::varchar[])) order by 1""", [case_id, list(KNOWN_CURRENCIES)])]]
    items = [{"source_id": rows[0]["source_id"], "member_path": rows[0]["member_path"], "source_row": rows[0]["source_row"], "account": rows[0]["own"], "rows": len(rows),
              "proven": rows[0]["proven"], "value": None} for _, rows in sorted(waiting.items())]
    counted = {book: len(flows) for book, flows in _silent_books(case_id, _all_of(case_id, said)).items()} if said else {}
    items += [{**{key: row[key] for key in ("source_id", "member_path", "source_row", "value")}, "account": book[1], "rows": counted.get(book, 0), "proven": ""}
              for book, row in sorted(said.items())]
    return {"case_id": str(case_id), "currencies": currencies,
            "items": [{**item, "filename": names.get(item["source_id"], "")} for item in items]}


_COUNTS = {}  # case: (revision, its file counts); the answers stand in the journal, which is long to read


def file_counts(case_id):
    """``{waiting, answered}``: the questions of ``listed``, None where there is neither."""
    from . import analysis_snapshot
    revision = analysis_snapshot.revision(case_id)
    held = _COUNTS.get(int(case_id))
    if held is None or held[0] != revision:
        [waiting] = db.q_raw("""select count(distinct (a.file,f.self_account)) n from assumed_currencies a
            join flows f on f.case_id=a.case_id and f.id=a.flow_id where a.case_id=? and a.file is not null""", [case_id])
        counts = {"waiting": waiting["n"], "answered": len(answers(case_id))}
        if len(_COUNTS) >= 32:
            _COUNTS.clear()
        held = _COUNTS[int(case_id)] = revision, counts if any(counts.values()) else None
    return held[1]


def _all_of(case_id, said):
    return [row["flow_id"] for row in db.q_raw("select flow_id from flow_sources where case_id=? and source_id in (select unnest(?::varchar[]))",
                                              [case_id, sorted({file[0] for file, _ in said})])]


def questions(case_id, flow_ids=None):
    """The rows whose file asks for their currency, as ``source_ledger._asking_rows`` lists a row's own question, with ``book``."""
    if not db.q_raw("select 1 from assumed_currencies where case_id=? and file is not null limit 1", [case_id]):
        return []
    return db.q_raw(f"""select l.source_id,i.record_no,i.member_path,i.source_row,m.sha256,'currency' field,a.flow_id,null::bigint again,
            'CNY' currency,'counted' state,a.file||' '||f.self_account book,f.self_account own,a.currency proven,
            null::bigint asks_at,false owner_open,false scale_open
        from assumed_currencies a join flows f on f.case_id=a.case_id and f.id=a.flow_id join flow_sources l on l.case_id=a.case_id and l.flow_id=a.flow_id
        join import_source_operations op on op.case_id=l.case_id and op.source_id=l.source_id and op.active
        join import_records i on i.case_id=l.case_id and i.source_id=l.source_id and i.record_no=l.source_row
        left join import_members m on m.case_id=i.case_id and m.source_id=i.source_id and m.member_path=i.member_path
        where a.case_id=? and a.file is not null and (?::bigint[] is null or list_contains(?::bigint[],a.flow_id))
          and a.flow_id in (select id from {db.case_source_flows(case_id)} where case_id=?)
        qualify row_number() over (partition by a.flow_id order by l.source_id,i.record_no)=1
        order by l.source_id,i.record_no""", [case_id, *[None if flow_ids is None else sorted(flow_ids)] * 2, case_id])
