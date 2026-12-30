"""A reversal whose original stands in another file of the case (2026-12-24).

A bank statement is often exported month by month: the payment is in one file, the row that says 冲正 in the
next. Within one file ``table_amount_sign._reversal_pairs`` finds the original; here the same function, with the
same conditions, reads all rows the case holds of one own account and currency, whichever files they came in.

The finding is derived, never part of what an import read: ``event_resolution.rebuild`` clears it and finds it
again after every import, withdrawal and restore, so it does not depend on the order of the imports, and a pair
ends when one of its files leaves. ``case_reversals`` holds the flows concerned: ``paired`` ones leave
``source_effective_flows`` (db.py), as the rows of a pair within one file never enter it; the others count and
bear the yellow dot.

A file is one table: each member of an archive or a folder, and each sheet of a workbook, is one, as where the same
tables come one upload at a time (``_file``).

One posting printed in two exports is one posting here: the records judged one payment (``same_side_folds``) are
read once, and a row that repeats a posting another file already holds with its counterpart (``reversal_posting``)
goes with that posting, where the balance or the number says that it is the same.

Two rows of one file pair here only where the 冲正 names a number no row of the case can bear (``_tell_strange``), or
where the balance alone ties it to a payment of a party plainly written otherwise (``returned_past``, 2026-12-27): the
file alone cannot know whether another one holds a better payment, and asks.

A row recorded as not successful moved nothing, so a reversal of it takes nothing back: it is asked before any
payment that went through, as in one file (``table_amount_sign._never_moved``), and the reversal leaves the totals.
"""
import json
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from . import balance_chain, counterparty, db, table_amount_sign as sign
from .principal_ledger import KNOWN_CURRENCIES
from .source_ledger import open_currency_twins_sql, settled_flows_sql
from .table_archive import DIRECTORY_ORIGINAL
from .table_cancellation_links import active_support_sql


def clear(case_id):
    """Forget the finding of a case; True when there was one."""
    found = bool(db.q_raw("select 1 from case_reversals where case_id=? limit 1", [case_id]))
    if found:
        db.x("delete from case_reversals where case_id=?", [case_id])
    return found


def concerned(case_id):
    """Whether which records are one payment may change a pair of two files."""
    return bool(db.q_raw("select 1 from case_reversals where case_id=? limit 1", [case_id])
                or any(row["role"] or (posting := sign.read_posting(row["posting"])) and posting["offset"]
                       for row in _marked(case_id) if row["posting"]))


def _marked(case_id):
    """The records of active sources that a file left as a reversal without its original, or kept out as a pair, and
    marked 已冲正 without its reversal, and those without a role: a 冲账 without its original, and a row recorded as
    not successful."""
    return db.q_raw(f"""select r.source_id,r.record_no,r.member_path,r.source_row,r.reason_code in ('{sign.PAIRED}','matched_cancellation') kept,
            json_extract_string(r.details_json,'$.{sign.POSTING_FIELD}') posting,
            json_extract_string(r.details_json,'$.{sign.ROLE_FIELD}') as role,
            json_extract_string(r.details_json,'$.{sign.PAIR_ROW_FIELD}') partner_row,
            contains(r.details_json,'{sign.RETURNED_PARTY}') proposed,
            case when not contains(r.details_json,'"{sign.SUSPECT_FIELD}"') and not contains(r.details_json,'"{sign.ROLE_NOTE_FIELD}"')
                then json_extract_string(r.details_json,'$.{sign.WORDING_FIELD}') end wording
        from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where r.case_id=? and r.disposition<>'removed'
          and (contains(r.details_json,'"{sign.POSTING_FIELD}"') or contains(r.details_json,'"{sign.WORDING_FIELD}"'))
          and {active_support_sql('p')} order by r.source_id,r.record_no""", [case_id])


def _failed(row):
    return not row["role"] and not row["offset"]


def rebuild(case_id):
    """Find the pairs of the case; True when flows leave the totals for one. ``same_side_folds`` is current."""
    marked = _marked(case_id)
    left = _find_pairs(case_id, marked)
    if worded := [row for row in marked if row["wording"] and not row["role"]]:
        _ask_beside(case_id, worded, [{**row, **posting} for row in marked if not row["role"] and row["posting"]
                                      and (posting := sign.read_posting(row["posting"])) and not posting["offset"]])
    return left


def _ask_beside(case_id, worded, failed):
    """Ask about each row whose words name a reversal among others and whose own file holds no payment it may belong to, where
    another file of the case holds one (ruling of 2026-12-30): of its own account, currency and amount, at most a week before
    it, or of the number the words state. The one written the other way goes before others, then a failed one. Both count."""
    keys = _keys(case_id)
    said = {(row["source_id"], row["record_no"]): row for row in worded}
    rows = db.q_raw(f"""with said as materialized (select unnest(?::varchar[]) source_id,unnest(?::bigint[]) record_no),
            backs as materialized (select s.source_id,s.source_row,f.id,f.self_account,f.currency,f.amount,f.trade_time,f.payer_account from flow_sources s join said on said.source_id=s.source_id and said.record_no=s.source_row
                join {db.case_source_flows(case_id)} f on f.id=s.flow_id where s.case_id=?)
        select source_id,source_row,id,self_account own,currency,amount,trade_time,payer_account=self_account pays from backs
        where trade_time is not null and amount<>0 and coalesce(self_account,'')<>'' order by all""", [*map(list, zip(*sorted(said))), case_id])
    taken = {row["flow_id"] for row in db.q_raw("select flow_id from case_reversals where case_id=? and flow_id is not null", [case_id])}
    rows = [row for row in rows if row["id"] not in taken]
    if not rows:
        return
    raws = defaultdict(set)
    for raw, key in keys.items():
        raws[key].add(raw)
    wanted = sorted({(raw, format(abs(row["amount"]), ".2f")) for row in rows for raw in raws.get(keys.get(row["own"], row["own"]), ()) or (row["own"],)})
    # The records stream past the narrow side, as in _accounts.
    near = db.q_raw(f"""with met as materialized (select f.id,f.self_account own,f.currency,abs(f.amount) amount,f.trade_time,f.trade_no,f.balance,
                f.payer_account=f.self_account pays from {db.case_source_flows(case_id)} f
            join (select unnest(?::varchar[]) own,unnest(?::varchar[])::decimal(38,2) amount) w on w.own=f.self_account and w.amount=abs(f.amount)
            where f.trade_time is not null),
        links as materialized (select m.*,s.source_id,s.source_row from met m join flow_sources s on s.case_id=? and s.flow_id=m.id
            join import_sources p on p.case_id=s.case_id and p.source_id=s.source_id where {active_support_sql('p')})
        select l.*,r.member_path from import_records r join links l on r.source_id=l.source_id and r.record_no=l.source_row where r.case_id=?""",
                    [*map(list, zip(*wanted)), case_id, case_id])
    folds = {row["flow_id"]: row["kept_id"] for row in db.q_raw("select flow_id,kept_id from same_side_folds where case_id=?", [case_id])}
    books, printed = defaultdict(list), defaultdict(set)
    for row in near:
        books[keys.get(row["own"], row["own"]), row["currency"] or "CNY", row["amount"]].append(row)
        printed[folds.get(row["id"], row["id"])].add(_file(row))
    for row in failed:
        if row["time"] and row["amount"]:
            books[keys.get(row["own"], row["own"]), row["currency"] or "CNY", Decimal(row["amount"])].append({
                "id": None, "source_id": row["source_id"], "source_row": row["record_no"], "member_path": row["member_path"],
                "trade_time": datetime.fromisoformat(row["time"]), "trade_no": row["number"], "pays": row["flag"] == "out"})
    found = {}
    for row in rows:
        mark, own = said[row["source_id"], row["source_row"]], folds.get(row["id"], row["id"])
        number = mark["wording"].partition(" ")[2]
        files = printed[own] | {_file(mark)}

        def fits(other):
            if other["id"] in taken or other["id"] is not None and folds.get(other["id"], other["id"]) == own or _file(other) in files:
                return False
            if (other["source_id"], other["source_row"]) in said:  # Two rows that speak of a reversal: neither is the payment.
                return False
            days = (row["trade_time"].date() - other["trade_time"].date()).days
            return 0 <= days <= sign.ADJACENT_DAYS or days >= 0 and bool(number) and number == other["trade_no"]
        if beside := [other for other in books.get((keys.get(row["own"], row["own"]), row["currency"] or "CNY", abs(row["amount"])), ()) if fits(other)]:
            other = min(beside, key=lambda other: (not number or other["trade_no"] != number, other["pays"] == row["pays"], other["id"] is None,
                                                   abs(row["trade_time"] - other["trade_time"]), other["source_id"], other["source_row"]))
            found.setdefault((row["source_id"], row["source_row"]), (row["id"], other["source_id"], other["source_row"]))
    if found:
        db.x("""insert into case_reversals(case_id,source_id,record_no,flow_id,role,paired,partner_source,partner_record)
                select ?,unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::bigint[]),'worded_beside',false,unnest(?::varchar[]),unnest(?::bigint[])""",
             [case_id, *map(list, zip(*((*record, *value) for record, value in sorted(found.items()))))])


def _find_pairs(case_id, marked):
    """The pairs of ``rebuild``, among the rows of ``_marked``."""
    told = [{**row, **posting} for row in marked if row["posting"] and (posting := sign.read_posting(row["posting"]))]
    kept = [row for row in told if row["kept"]]
    numbers = {_position(row): row["record_no"] for row in kept}
    for row in kept:
        row["partner"] = numbers.get((row["source_id"], row["member_path"], int(row["partner_row"] or 0)), row["record_no"])
    alone = [row for row in told if not row["kept"] and not _failed(row)]
    if not kept and not alone:
        return False
    idle = [row for row in told if _failed(row)] if alone else []
    keys = _keys(case_id)
    for row in alone:
        row["cites"] = row["role"] == "reversal" and not row["offset"] and bool(sign._serial(row["original_number"]))
    accounts = _accounts(case_id, keys, alone, kept, idle)
    if not accounts:
        return False
    found, facts = {}, _facts(case_id, keys, accounts, kept, alone, idle)
    _tell_strange(case_id, facts, keys)
    _tell_elsewhere(case_id, facts, keys)
    taken = {}
    books = [_pairs(facts[book]) for book in sorted(facts)]
    for certain in (True, False):
        for book in books:
            # A posting listed under two own numbers stands in both books: what one book paired pairs with nothing else.
            pairs = {row: value for row, value in book.items() if value[1] == certain
                     and all(taken.get(flow_id, value[4]) == value[4] for flow_id in value[4])}
            found.update(pairs)
            taken.update((flow_id, value[4]) for value in pairs.values() for flow_id in value[4])
    if not found:
        return False
    # Whether a payment stands once or twice is still asked: until it is answered no reversal takes one of the two.
    waiting = _undecided(case_id, {flow_id for _, flow_id in found if flow_id})
    rows = [(*record, flow_id, *value[:4]) for (record, flow_id), value in found.items() if not value[4] & waiting]
    rows += _prints_beside(case_id, rows)
    if rows:
        db.x("""insert into case_reversals(case_id,source_id,record_no,flow_id,role,paired,partner_source,partner_record)
                select ?,unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::boolean[]),
                    unnest(?::varchar[]),unnest(?::bigint[])""",
             [case_id, *map(list, zip(*sorted(rows, key=lambda row: row[:2])))])
    return any(row[4] for row in rows)


def _prints_beside(case_id, rows):
    """The rows that count beside a paired one while the user is asked whether the two are one payment: one table lists it
    under two own numbers that are not proved one book. The reversal took one print; the other may be the same payment, and is
    asked about in its place (ruling of 2026-12-29). ``rows``: what ``rebuild`` found."""
    taken = {flow_id: record for *record, flow_id, _, paired, _, _ in rows if paired and flow_id}
    said = {row[2] for row in rows}
    beside = {}
    for row in db.q_raw("""select left_id,right_id from same_side_group_pairs where case_id=? and judged is null
            and (left_id in (select unnest(?::bigint[])) or right_id in (select unnest(?::bigint[]))) order by left_id,right_id""",
                        [case_id, sorted(taken), sorted(taken)]) if taken else ():
        for one, other in ((row["left_id"], row["right_id"]), (row["right_id"], row["left_id"])):
            if one in taken and other not in said:
                beside.setdefault(other, taken[one])
    return [(link["source_id"], link["source_row"], link["flow_id"], "print_beside", False, *beside[link["flow_id"]]) for link in db.q_raw(f"""
        select s.flow_id,s.source_id,s.source_row from flow_sources s join import_sources p on p.case_id=s.case_id and p.source_id=s.source_id
        where s.case_id=? and s.flow_id in (select unnest(?::bigint[])) and {active_support_sql('p')} order by all""",
        [case_id, sorted(beside)])] if beside else []


def _accounts(case_id, keys, alone, kept, idle):
    """The own accounts, as the case's keys name them, whose books hold a row in another file that may answer one."""
    wanted = {(keys.get(row["own"], row["own"]), row["amount"], *_file(row)) for row in (*alone, *kept)
              if row["own"] and row["amount"] and row["time"]}
    if not wanted:
        return set()
    # A number the text names is weighed against every number of the case, which one file does not show (_tell_strange).
    # So is a payment that the balance alone ties to a 冲正 of another party: no other file may hold a better one.
    citing = {keys.get(row["own"], row["own"]) for row in alone if (row["cites"] or row["proposed"]) and row["own"] and row["amount"] and row["time"]}
    raws = defaultdict(set)
    for raw, key in keys.items():
        raws[key].add(raw)
    asked = sorted({(raw, amount, *file) for key, amount, *file in wanted for raw in raws.get(key, ()) or (key,)})
    # The records stream past the narrow side: an import joins in the declared order.
    met = db.q_raw("""with links as materialized (
            select f.self_account own,s.source_id,s.source_row,w.source_id wanted_source,w.member_path wanted_member from flows f
            join (select unnest(?::varchar[]) own,unnest(?::varchar[])::decimal(38,2) amount,unnest(?::varchar[]) source_id,
                    unnest(?::varchar[]) member_path) w
              on w.own=f.self_account and w.amount=abs(f.amount)
            join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
            where f.case_id=?)
        select distinct own from links where source_id<>wanted_source
        union select l.own from import_records r join links l
            on r.source_id=l.source_id and r.record_no=l.source_row and l.source_id=l.wanted_source and r.member_path<>l.wanted_member
        where r.case_id=?""", [*map(list, zip(*asked)), case_id, case_id])
    failed = defaultdict(set)
    for row in idle:
        failed[keys.get(row["own"], row["own"]), row["amount"]].add(_file(row))
    return citing | {keys.get(row["own"], row["own"]) for row in met} | {
        key for key, amount, *file in wanted if failed.get((key, amount), set()) - {tuple(file)}}


def _tell_strange(case_id, books, keys):
    """Mark each 冲正 whose text names a long number no row of the case can bear (``strange``): longer by two digits or
    more than every serial its own book writes, and in no other row of the case. A row that writes it whole speaks
    against the pair whatever its amount; one that writes a part of it, or shows it masked or as a spreadsheet shortens
    it, does where it may be the payment itself (``_leave_out``). A day of the calendar inside the number is no number of
    a row (2026-12-26). A bank may name its own trace number there, not the serial it prints: that
    speaks neither for a payment nor against one (2026-12-26). ``serials``: whether the book states a number issued to a posting. A row nobody could read bears its number all the same,
    and where it may be the payment itself the balances prove no other (``_unread``)."""
    citing, forms, account_of, unnumbered = {}, {}, {}, set()
    for (account, _), facts in books.items():
        backs = [fact for fact in facts if fact["reversal"] and sign._serial(fact["original_number"])]
        if not backs:
            continue
        written = [bare for fact in facts if not sign.placeholder_number(fact["number"]) and not _SHORTENED.search(fact["number"])
                   and (bare := sign._bare_number(fact["number"]))]
        if any(_SHORTENED.search(fact["number"] or "") for fact in facts):
            # A number of it is masked or cut: how long its numbers are is not known, nor whether the named one is of them.
            continue
        # A book that states no number for any row (one word, zeros or nothing in every cell) has no form of its own.
        longest = max(map(len, written), default=0)
        # One long number on rows of three days and more, as an account's own, was issued to no posting. A short one starts again each day.
        borne_on = defaultdict(set)
        for fact in facts:
            if fact["time"] and not sign.placeholder_number(fact["number"]):
                borne_on[fact["number"]].add(fact["time"][:10])
        serials = any(len(days) < 3 or not sign._serial(number) for number, days in borne_on.items())
        for fact in backs:
            fact["serials"] = serials
            # Letters before the digits may be a label (NO.), which makes no number longer, or a part of the number:
            # another row may write it with them or without.
            stated = unicodedata.normalize("NFKC", fact["original_number"])
            bare = sign._bare_number(stated)
            digits = re.sub(r"^[a-z]+0*", "", bare)
            if not _SHORTENED.search(stated) and longest + 1 < len(digits) and len(bare) <= LONGEST_NUMBER:
                citing.setdefault(bare, []).append(fact)
                forms[bare] = {bare, digits}
                account_of[id(fact)] = account
                if not written:
                    unnumbered.add(id(fact))
    if not citing:
        return
    # A number cut short keeps its first or its last digits. A few digits from the middle may be a branch that every
    # number of a bank names: ten of them have to be alike, or seven that are not such a branch (``COMMON_PART``).
    parts = {(bare, bare[start:end]) for bare in citing for start in range(len(bare)) for end in range(start + 7, len(bare) + 1)}
    common = Counter(part for _, part in parts)
    parts = [(bare, part) for bare, part in parts
             if not _is_date(part) and (len(part) >= 10 or any(form.startswith(part) or form.endswith(part) for form in forms[bare])
             or common[part] < COMMON_PART or 2 * common[part] < len(citing))]
    borne, named = _named(case_id, forms, parts)
    left = {bare: facts for bare, facts in citing.items() if bare not in borne}
    raws = defaultdict(set)
    for raw, key in keys.items():
        raws[key].add(balance_chain.account_key(raw))
    names = {account: raws[account] | {balance_chain.account_key(account)} for account in account_of.values()}
    if named and left:
        keyed = lru_cache(maxsize=4096)(balance_chain.account_key)
        with db.raw_rows("""select distinct trade_no number,self_account own,abs(amount) amount,trade_time from flows
                where case_id=? and trade_no in (select unnest(?::varchar[]))""", [case_id, sorted(named)]) as rows:
            bearing = ((row["number"], keyed(row["own"]), row["amount"], row["trade_time"]) for row in rows)
            _leave_out(left, named, names, account_of, bearing)
        _leave_out(left, named, names, account_of, _kept_out(case_id, sorted(named)))
    strange = [fact for facts in left.values() for fact in facts]
    if not strange:
        return
    unread = _unread_of(case_id, books)
    for fact in strange:
        fact["strange"] = not any((own is None or own in names[account_of[id(fact)]]) and _may_be(fact, amount, at)
                                  for own, amount, at in unread) and ("unnumbered" if id(fact) in unnumbered else True)


def _unread_of(case_id, books):
    """``_unread``, and the money of a currency nobody can read, which stands in a book of its own."""
    unread = _unread(case_id)
    for (account, currency), facts in books.items():
        if (currency or "").strip().upper() not in KNOWN_CURRENCIES:
            unread += [(balance_chain.account_key(account), Decimal(fact["amount"]), datetime.fromisoformat(fact["time"]))
                       for fact in facts if fact["time"] and not fact["reversal"]]
    return unread


def _of_another_account(case_id, flows):
    """Whether the files state one of these flows to be one event with the other side of it in another own account: by a member of the
    same event, or by a reference both declare in one scope (event_resolution)."""
    if not flows:
        return False
    from .event_resolution import declared_references
    others = {row["id"]: row["one"] for row in db.q_raw("""with these as materialized (
                select f.self_account own,abs(f.amount) amount,f.self_account=f.payer_account pays,m.event_id from flows f
                left join event_members m on m.case_id=f.case_id and m.flow_id=f.id
                where f.case_id=? and f.id in (select unnest(?::bigint[])))
            select f.id,coalesce(m.event_id in (select event_id from these where event_id is not null),false) one from flows f
            left join event_members m on m.case_id=f.case_id and m.flow_id=f.id
            where f.case_id=? and abs(f.amount) in (select amount from these) and f.self_account not in (select own from these)
              and (f.self_account=f.payer_account) not in (select pays from these)""",
        [case_id, sorted(flows), case_id])}
    if any(others.values()):
        return True
    stated = declared_references(case_id, {*flows, *others}) if others and declared_references(case_id, flows) else {}

    def references(ids):
        return {(scope, reference) for flow_id in ids for scope, named in stated.get(flow_id, {}).items() for reference in named}
    return bool(references(flows) & references(others))


def _tell_elsewhere(case_id, books, keys):
    """Let each 冲正 say whether the case holds what speaks against a payment of another party that the balance alone
    ties to it (``elsewhere``): a row nobody could read that may be its payment, or a row of another account that the
    files state to be one event with it, so that it moved money of its own. Read only where ``returned_past`` asks."""
    unread, raws = lru_cache(maxsize=1)(lambda: _unread_of(case_id, books)), defaultdict(set)
    for raw, key in keys.items():
        raws[key].add(balance_chain.account_key(raw))

    def of(fact, names):
        return lru_cache(maxsize=1)(lambda: _of_another_account(case_id, _flows(fact)) or any(
            (own is None or own in names) and _may_be(fact, amount, at) for own, amount, at in unread()))
    for (account, _), facts in books.items():
        for fact in facts:
            if fact["reversal"]:
                fact["elsewhere"] = of(fact, raws[account] | {balance_chain.account_key(account)})


# The rows of the case the journal holds without a posting of their own, or as a repeat of one.
# Parameters: the case, twice.
_KEPT_OUT = f"""select r.source_id,r.record_no,json_extract_string(r.details_json,'$.source_field_evidence') cells,
        json_extract_string(r.details_json,'$.source_ledger_evidence') evidence,
        json_extract_string(r.details_json,'$.{balance_chain.PENDING_FIELD}') facts,
        json_extract_string(r.details_json,'$.{sign.POSTING_FIELD}') posting,
        json_extract_string(r.details_json,'$.source_time_evidence') clocks,
        json_extract_string(r.details_json,'$.source_time_evidence_limited') limited,
        contains(coalesce(json_extract_string(r.details_json,'$.validation_issues'),''),'missing_amount') blank
    from import_records r
    -- The active files on their own: asked of each row, the engine holds the rows with all their details (tests/test_import_query_memory.py).
    semi join (select p.source_id from import_sources p where p.case_id=? and {active_support_sql('p')}) p on p.source_id=r.source_id
    where r.case_id=? and r.disposition not in ('imported','removed')"""
# The number each states: in the cell kept of it, or in what was read of the row.
_KEPT_OUT_NUMBERS = f"""select * exclude (cell),json_extract_string(cell,'$.raw') number from (
            select * exclude (cells),unnest(json_extract(cells,'$[*]')) cell from ({_KEPT_OUT}) where json_valid(cells))
        where json_extract_string(cell,'$.field')='trade_no'
    union all select * exclude (cells),json_extract_string(evidence,'$.row.trade_no') number from ({_KEPT_OUT}) where json_valid(evidence)"""


def _named(case_id, forms, parts):
    """What the numbers written in the case are to the named ones: those some row writes whole, and ``{number as written:
    {named number: whether ten digits of it stand there}}`` for those that are a part of one or show one shortened."""
    numbers = f"""with written as materialized (select distinct number from (
            select trade_no number from flows where case_id=? union all select number from ({_KEPT_OUT_NUMBERS})) where coalesce(number,'')<>''),
        plain as (select number,ltrim(regexp_replace(lower(translate(number,'０１２３４５６７８９','0123456789')),'[^0-9a-z]','','g'),'0') bare from written)"""
    whole, scope = [(bare, form) for bare in forms for form in forms[bare]], [case_id] * 5
    borne = {row["bare"] for row in db.q_raw(f"""{numbers}
            select distinct c.bare from plain p join (select unnest(?::varchar[]) bare,unnest(?::varchar[]) form) c
              on length(p.bare)>=length(c.form) and contains(p.bare,c.form)""", [*scope, *map(list, zip(*whole))])}
    named = defaultdict(dict)
    for row in db.q_raw(f"""{numbers}
            select p.number,c.bare,length(c.part)>=10 long from plain p join (select unnest(?::varchar[]) bare,unnest(?::varchar[]) part) c
              on c.part=p.bare""", [*scope, *map(list, zip(*parts))]) if parts else ():
        named[row["number"]][row["bare"]] = row["long"]
    for row in db.q_raw(f"{numbers} select number from written where regexp_matches(number,?)", [*scope, _SHORTENED.pattern]):
        pieces = [piece for part in _SHORTENED.split(unicodedata.normalize("NFKC", row["number"])) if (piece := sign._bare_number(part))]
        if pieces and not (len(pieces) == 1 and _is_date(pieces[0])):
            for bare in forms:
                if any(_shows(pieces, form) for form in forms[bare]):
                    named[row["number"]].setdefault(bare, False)
    return borne, named


def _kept_out(case_id, numbers):
    """``(number, account key, amount, time)`` of the rows without a posting of their own that write one of the numbers,
    None for what is not known: of the posting a repeat goes with, else as read, of a failed payment too, else what the row shows."""
    # The few rows that write one are found first, then their postings: all three tables are as long as the case.
    for row in db.q_raw(f"""with met as materialized (select * from ({_KEPT_OUT_NUMBERS}) where number in (select unnest(?::varchar[]))),
                linked as materialized (select s.source_id,s.source_row,s.flow_id from flow_sources s
                    where s.case_id=? and (s.source_id,s.source_row) in (select (source_id,record_no) from met)),
                posted as materialized (select id,self_account,amount,trade_time from flows where case_id=? and id in (select flow_id from linked))
            select distinct n.number,n.facts,n.posting,n.clocks,n.limited,n.blank,json_valid(n.evidence) and f.id is null as told,
                coalesce(f.self_account,case when json_valid(n.evidence) then json_extract_string(n.evidence,'$.row.self_account') end) own,
                abs(coalesce(f.amount,case when json_valid(n.evidence) then try_cast(json_extract_string(n.evidence,'$.row.amount') as decimal(38,2)) end)) amount,
                coalesce(f.trade_time,case when json_valid(n.evidence) then try_cast(json_extract_string(n.evidence,'$.row.trade_time') as timestamp) end) trade_time,
                f.id is not null posted
            from met n left join linked s on s.source_id=n.source_id and s.source_row=n.record_no left join posted f on f.id=s.flow_id""",
                        [*[case_id] * 4, numbers, case_id, case_id]):
        if row["posted"] or row["told"]:
            yield row["number"], balance_chain.account_key(row["own"]), row["amount"], row["trade_time"]
        elif stated := sign.read_posting(row["posting"]):
            yield (row["number"], balance_chain.account_key(stated["own"]), stated["amount"] and abs(Decimal(stated["amount"])),
                   stated["time"] and datetime.fromisoformat(stated["time"]))
        else:
            yield row["number"], *_shown(row)


def _leave_out(left, named, names, account_of, rows):
    """Take from ``left`` each 冲正 for whose payment one of the rows speaks. A part of its number does where the row may
    be that payment: of its amount, and of its own account on any day before, for the text may name an old one, else
    within the days a payment is looked for. Ten digits of it on a row of its own account do whatever the row says."""
    for number, own, amount, at in rows:
        for bare, long in named[number].items():
            if left.get(bare):
                left[bare] = [fact for fact in left[bare] if not (
                    (same := own is None or own in names[account_of[id(fact)]]) and long or _may_be(fact, amount, at, any_day=same))]


def _may_be(fact, amount, at, any_day=False):
    """Whether a row of this amount and time may be the payment a reversal took back; None is not known. A date alone may
    be any moment of its day."""
    if amount is not None and amount != Decimal(fact["amount"]):
        return False
    if at is None:
        return True
    back = datetime.fromisoformat(fact["time"]).replace(tzinfo=None)
    timed = not fact["midnight"] and at.time() != time.min
    return (at.date() <= back.date() and (any_day or back.date() <= at.date() + timedelta(days=sign.ADJACENT_DAYS))
            and (not timed or at <= back))


def _is_date(part):
    """Whether eight digits are a day a bank writes into its numbers (20260105): it tells no row from another."""
    if len(part) != 8 or part[:2] not in ("19", "20"):
        return False
    try:
        return bool(datetime.strptime(part, "%Y%m%d"))
    except ValueError:
        return False


def _object(text):
    """A stored JSON object; what is none says nothing."""
    try:
        found = json.loads(text or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _unread(case_id):
    """What the rows nobody could read say of themselves, ``(account key, amount, time)``, None for what is not to
    be read: each may be the payment a 冲正 took back, however well another fits the balances. Its direction decides
    nothing, for a bank may copy the flag of the payment on its reversal."""
    found = []
    for row in db.q_raw(f"""select distinct json_extract_string(r.details_json,'$.{balance_chain.PENDING_FIELD}') facts,
                json_extract_string(r.details_json,'$.source_time_evidence') clocks,
                json_extract_string(r.details_json,'$.source_time_evidence_limited') limited,
                contains(coalesce(json_extract_string(r.details_json,'$.validation_issues'),''),'missing_amount') blank
            from import_records r
            semi join (select p.source_id from import_sources p where p.case_id=? and {active_support_sql('p')}) p on p.source_id=r.source_id
            where r.case_id=? and r.disposition='unresolved' and contains(r.details_json,'"{balance_chain.PENDING_FIELD}"')""",
                        [case_id, case_id]):
        found.append(_shown(row))
    return found


def _shown(row):
    """``(account key, amount, time)`` of a row nobody could read, None for what is not to be read."""
    from . import table_import
    facts = _object(row["facts"])
    # As written, whatever the form, the date and the time of day perhaps in two columns (balance_chain.reversed_apart).
    values = _object(row["clocks"]).get("values")
    clocks = [str(item.get("wall_clock") or "") for item in (values if isinstance(values, list) else ())
              if isinstance(item, dict) and item.get("role") in ("transaction", "unspecified")]
    at = table_import._time(" ".join(clocks)) if clocks and not row["limited"] else None
    try:
        amount = None if row["blank"] or facts.get("amount") is None else abs(Decimal(str(facts["amount"])))
    except InvalidOperation:
        amount = None
    if amount is not None and not amount.is_finite():
        amount = None
    return own if isinstance(own := facts.get("account"), str) and own else None, amount, at and at.replace(tzinfo=None)


# How many of the numbers named in a case, and at least half of them, hold a piece that names a branch.
COMMON_PART = 10
# No bank writes a longer number: what is longer is text.
LONGEST_NUMBER = 64
# A number masked (6222****4444, 6222xxxx4444), cut (6222...4444) or shortened by a spreadsheet (2.03E+27).
_SHORTENED = re.compile(r"[*＊×●○□?？某…#＃]|\.\.|[xXｘＸ]{3,}|[0-9][eE][+][0-9]+|[.][0-9]+[eE][0-9]+")


def _shows(pieces, number):
    """Whether what a shortened number still shows stands in a number, piece after piece."""
    at = 0
    for piece in pieces:
        if (at := number.find(piece, at)) < 0:
            return False
        at += len(piece)
    return True


def _keys(case_id):
    """{own number as written: the ledger the case reads it as}, where all its rows read alike."""
    found = defaultdict(set)
    for row in db.q_raw("""select distinct k.raw_self_account raw,coalesce(l.ledger,k.self_account) account from ledger_key_flows k
            left join standing_ledger_identities l on l.case_id=k.case_id and l.member=k.self_account
            where k.case_id=? and coalesce(k.raw_self_account,'')<>''""", [case_id]):
        found[row["raw"]].add(row["account"])
    return {raw: next(iter(accounts)) for raw, accounts in found.items() if len(accounts) == 1}


def _facts(case_id, keys, accounts, kept, alone, idle):
    """{(account, currency): the facts of its postings}, as ``table_amount_sign`` reads them in one file."""
    raws = sorted({raw for raw, key in keys.items() if key in accounts} | set(accounts))
    folds = {row["flow_id"]: row["kept_id"] for row in db.q_raw(
        "select flow_id,kept_id from same_side_folds where case_id=?", [case_id])}
    # What counts, and the rows whose way is still asked: nothing another rule has cancelled. An import keeps the
    # build side of a join as declared (same_side_pairs._rows): the narrow side stands right, wide rows stream.
    book = settled_flows_sql(case_id)
    # Another original's print of a posting that is kept once: its records are the kept one's, and what they write
    # (冲正 on one of the two alone) is written of it.
    again = {} if book == "flows" else {row["flow_id"]: row["kept_id"] for row in db.q_raw(
        f"select flow_id,kept_id from ({open_currency_twins_sql(int(case_id))}) where flow_id<>kept_id")}
    # A posting printed under another number of its holder, or by a table without an own column, goes whole.
    members = defaultdict(set)
    for flow_id, kept_id in folds.items():
        members[kept_id] |= {flow_id, kept_id}
    own = {row["id"] for row in db.q_raw("""select id from flows where case_id=? and id in (select unnest(?::bigint[]))
            and self_account in (select unnest(?::varchar[]))""", [case_id, sorted(set().union(*members.values())), raws])} if members else set()
    beside = sorted(set().union(*(flow_ids for flow_ids in members.values() if flow_ids & own)) - own)
    flows = {row["id"]: row for row in db.q_raw(f"""select id,trade_time,trade_time_utc,amount,balance,currency,trade_no,summary,
                self_account own,payer_account,payee_account,payer_name,payee_name
            from {book} where case_id=? and (self_account in (select unnest(?::varchar[])) or id in (select unnest(?::bigint[])))
              and trade_time is not null and amount<>0""", [case_id, raws, beside])}
    counted = {row["id"] for row in db.q_raw(
        f"select id from {db.case_source_flows(case_id)} where self_account in (select unnest(?::varchar[])) or id in (select unnest(?::bigint[]))",
        [raws, beside])}
    cards = {row["flow_id"]: row["card"] for row in db.q_raw("""select flow_id,min(own_card) card from flow_source_cards
        where case_id=? and flow_id in (select unnest(?::bigint[])) group by flow_id having count(distinct own_card)=1""",
        [case_id, sorted(flows)])}
    for flow_id, flow in flows.items():
        flow.update(counted=flow_id in counted, card=cards.get(flow_id))
    # The pair's own row gives its flow no support. Another file that prints the posting may stand on the same flow.
    own_rows = {(row["source_id"], row["record_no"]) for row in kept}
    links = defaultdict(list)
    for row in db.q_raw(f"""with links as materialized (
                select s.flow_id,s.source_id,s.source_row from flow_sources s join import_sources p
                  on p.case_id=s.case_id and p.source_id=s.source_id
                where s.case_id=? and s.flow_id in (select unnest(?::bigint[])) and {active_support_sql('p')})
            select s.flow_id,r.source_id,r.record_no,r.member_path,r.source_row,r.disposition,r.reason_code,
                contains(r.details_json,'"{sign.BOOK_KIND_FIELD}":"{sign.LIABILITY_BOOK}"') owed,
                contains(r.details_json,'"{sign.BALANCE_ASIDE_FIELD}"') aside,
                contains(r.details_json,'\\"field\\":\\"status\\"') asked,
                case when r.disposition='unresolved' then json_extract_string(r.details_json,'$.source_ledger_evidence') end evidence
            from import_records r join links s on s.source_id=r.source_id and s.source_row=r.record_no
            where r.case_id=? and r.disposition<>'removed'""", [case_id, sorted({*flows, *(flow for flow, kept in again.items() if kept in flows)}), case_id]):
        if (row["source_id"], row["record_no"]) not in own_rows:
            row["flow_id"] = again.get(row["flow_id"], row["flow_id"])
            links[row["flow_id"]].append(row)
    prints = {(row["source_id"], row["member_path"]): (row["sha256"], row["size_bytes"]) for row in db.q_raw(
        "select source_id,member_path,sha256,size_bytes from import_members where case_id=?", [case_id])}
    # A source registers the headings of one of its tables: where its rows tell a balance of another kind, they speak
    # for each table, and for each part of one.
    eligible = {row["source_id"]: sign.tells_balances_aside(row["readings_json"])
                or (heading := balance_chain._balance_heading(row["mapping_json"])) is None or balance_chain.eligible_heading(heading)
                for row in db.q_raw("select source_id,mapping_json,readings_json from import_sources where case_id=?", [case_id])}
    said = {(row["source_id"], row["record_no"]): row for row in alone}
    books, classes, met = defaultdict(list), defaultdict(list), set()
    for flow_id in flows:
        if links.get(flow_id):
            classes[folds.get(flow_id, flow_id)].append(flow_id)
    copied = []
    for members in classes.values():
        rows = sorted((link for flow_id in members for link in links[flow_id]),
                      key=lambda link: (*prints[link["source_id"], link["member_path"]], link["source_row"], link["member_path"]))
        for own in sorted({keys.get(number, number) for flow_id in members if (number := flows[flow_id]["own"])} & accounts):
            fact = _of_class(rows, flows, own, keys, said, eligible)
            if fact is None:
                continue
            met |= {(link["source_id"], link["record_no"]) for link in rows}
            books[own, fact["currency"]].append(fact)
            tables = {_file(link) for link in rows if (word := said.get((link["source_id"], link["record_no"])))
                      and word["role"] == "reversal" and not word["offset"]}
            plain, worded = ([link for link in rows if (_file(link) in tables) is told] for told in (False, True))
            if plain and worded:
                copied.append((fact, *(_of_class(part, flows, own, keys, said, eligible) for part in (plain, worded))))
    for row in (*kept, *idle, *(row for row in alone if (row["source_id"], row["record_no"]) not in met)):
        own, record = keys.get(row["own"], row["own"]), (row["source_id"], row["record_no"])
        if own in accounts and row["time"] and row["amount"]:
            books[own, row["currency"] or "CNY"].append(_fact(
                **{key: row[key] for key in ("currency", "amount", "sign", "flag", "time", "midnight", "balance", "number", "held",
                                             "owed", "chain_balance", "sub", "counter_name", "original_number", "reason")},
                counter=keys.get(row["counter"], row["counter"]), own=own, rows=[] if row["kept"] or _failed(row) else [(record, None)],
                sources={_file(row)}, told={_file(row)}, position=_position(row), record=record, reversal=row["role"] == "reversal" and not row["offset"], offset=row["offset"], reversed=row["reversed"],
                partner=(row["source_id"], row.get("partner")), kept=row["role"] if row["kept"] else None, idle=_failed(row)))
    _part_copied_flags(books, copied)
    _name_currencies(books)
    # One ledger is money held or money owed whole: what the table of one file shows is so in the others.
    owing = {(keys.get(row["own"], row["own"]), row["currency"] or "CNY") for row in (*kept, *alone) if row["owed"]}
    for book, facts in books.items():
        if book in owing or any(fact["owed"] for fact in facts):
            for fact in facts:
                fact["owed"] = True
    return books


def _of_class(rows, flows, own, keys, said, eligible):
    """The fact of one posting of an own account, of all the rows that print it, None where the pairing may not read it."""
    first = next((link for link in rows if keys.get(number := flows[link["flow_id"]]["own"], number) == own), None)
    fact = first and _of_flow(flows[first["flow_id"]], first, keys)
    if not fact:
        return None
    # A copy that leaves its balance or number blank says nothing against one that writes it.
    balanced = next((link for link in rows if flows[link["flow_id"]]["balance"] is not None), first)
    if fact["balance"] is None and flows[balanced["flow_id"]]["balance"] is not None:
        fact["balance"] = format(flows[balanced["flow_id"]]["balance"], ".2f")
    fact["number"] = fact["number"] or next((number for link in rows
                                             if (number := _number(flows[link["flow_id"]]["trade_no"]))), "")
    words = [said[key] for link in rows if (key := (link["source_id"], link["record_no"])) in said]
    if words:
        # As the row writes it: a minus counted by its flag is a plus among the flows.
        fact.update({key: words[0][key] for key in ("flag", "sign", "held")})
    fact.update(rows=[((link["source_id"], link["record_no"]), link["flow_id"]) for link in rows],
                sources={_file(link) for link in rows}, own=own,
                told={_file(row) for row in words if row["role"] == "reversal" or row["offset"] or row["reversed"]},
                chain_balance=eligible[balanced["source_id"]] and not balanced["aside"], owed=any(link["owed"] for link in rows),
                reversal=any(row["role"] == "reversal" and not row["offset"] for row in words),
                reversed=any(row["reversed"] for row in words), offset=any(row["offset"] for row in words),
                proposed=any(row["proposed"] for row in words),
                original_number=next((row["original_number"] for row in words if row["original_number"]), ""))
    # Whether every print of it went through is asked: it may not be what a reversal takes back.
    fact["doubt"] = "asked" if all(link["asked"] for link in rows) else None
    return fact


def _part_copied_flags(books, copied):
    """Read a payment and its 冲正 apart that two files print alike but for the word (2026-12-26): a bank may repeat
    the flag, the number and the balance of the payment on its 冲正, of the same second even, and the rows then stand as
    one posting. They are two unless the 冲正 has a payment of its own, one that moved the other way: then the file
    without the word printed the 冲正 itself. A payment before it that moved the same way may be that one as well, for
    the 冲正 copies the flag: it counts, and is asked about (``rival``)."""
    copied = [entry for entry in copied if None not in entry[1:]]
    alike, parted = defaultdict(list), {}
    if copied:
        wanted = {(fact["own"], fact["currency"], fact["amount"]) for fact, _, _ in copied}
        for facts in books.values():
            for fact in facts:
                if (key := (fact["own"], fact["currency"], fact["amount"])) in wanted and not sign._says(fact):
                    alike[key].append(fact)
    for fact, plain, worded in copied:
        way = sign._read(fact, {})
        before = [other for other in alike[fact["own"], fact["currency"], fact["amount"]]
                  if (other["time"] <= fact["time"] or other["midnight"] and other["time"][:10] == fact["time"][:10])
                  and sign._days(other, fact) <= sign.ADJACENT_DAYS and sign._may_be_one(other, fact)]
        if all(sign._read(other, {}) in (None, way) for other in before):
            worded["rivals"] = before
            parted[id(fact)] = [plain, worded]
    for book in {(fact["own"], fact["currency"]) for fact, _, _ in copied} if parted else ():
        books[book] = [part for fact in books[book] for part in parted.get(id(fact), (fact,))]


def _file(row):
    """The table a row stands in: a member of an upload is a file of its own."""
    return row["source_id"], row["member_path"]


def _name_currencies(books):
    """Move a pair kept out whose currency nobody can read, or a row of one, to the currency the other original names.

    ``open_currency_twins_sql`` does so for the rows that are flows. Here a row is another original's print on the terms
    ``_pairs`` matches it on, or on one moment, balance and way where the wording or the other party differs, and one
    currency alone stands among those who name it. Where nothing proves the likeness, the pair moves all the same,
    so that it is asked about as it is between two files of one currency: a row goes only if nothing beside it is of
    its amount."""
    unread = [key for key in books if key[1] not in KNOWN_CURRENCIES]
    if not unread:
        return
    told = defaultdict(list)
    for (own, currency), facts in books.items():
        for fact in facts:
            if currency in KNOWN_CURRENCIES:
                told[own, fact["time"][:10], fact["amount"]].append((currency, fact))

    def one(fact, other):
        if _alike(fact, other) and _same_posting(fact, other):
            return fact["time"] == other["time"] or fact["midnight"] or other["midnight"]
        return (fact["time"] == other["time"] and fact["balance"] is not None and fact["balance"] == other["balance"]
                and sign._read(fact, {}) == sign._read(other, {}) and (
                    fact["number"] == other["number"] and (fact["number"] or not fact["midnight"])
                    or bool(fact["number"]) != bool(other["number"]) and not fact["midnight"]))

    def named(own, fact, sole):
        met = [(currency, other) for currency, other in told.get((own, fact["time"][:10], fact["amount"]), ())
               if (fact["kept"] or other["kept"]) and not fact["sources"] & other["sources"]]
        return ({currency for currency, other in met if one(fact, other)}
                or {currency for currency, other in met if (fact["kept"] or sole) and _alike(fact, other)
                    and (fact["time"] == other["time"] or fact["midnight"] or other["midnight"])})

    for own, currency in unread:
        facts = books.pop((own, currency))
        amounts = Counter(fact["amount"] for fact in facts)
        said = {fact["record"]: named(own, fact, amounts[fact["amount"]] == 1) for fact in facts}
        for fact in facts:
            # The two rows of a pair stand in one currency, whichever of them the other original prints.
            found = said[fact["record"]] | (said.get(fact["partner"], set()) if fact["kept"] else set())
            found = found.pop() if len(found) == 1 else currency
            fact["currency"] = found  # In place: a 冲正 may hold the row among its rivals.
            books[own, found].append(fact)


def _position(row):
    return row["source_id"], row["member_path"], int(row["source_row"])


def _number(text):
    """A posting's number, "" where its cell states none: it joins no reversal to a payment."""
    return "" if not text or sign.placeholder_number(text) else text


def _fact(**known):
    known["number"] = _number(known.get("number"))
    return {"path": "", "header": 0, "status": sign.DECIDED, "reason": None, "refund": False, "doubt": None,
            "held": False, "column": None, "witness": None, "original_number": "", "strange": False, "serials": True, "proposed": False, "rivals": (), "owed": False, "kept": None, "idle": False, "offset": False, "reversed": False, **known}


def _of_flow(flow, link, keys):
    """The fact of a flow, or None where it is no posting the pairing may read."""
    ends = {"in": ("payer_account", "payer_name"), "out": ("payee_account", "payee_name")}
    amount, stamp = flow["amount"], flow["trade_time"]
    if flow["counted"]:
        payer, payee = flow["payer_account"] or "", flow["payee_account"] or ""
        if payer == payee or flow["own"] not in (payer, payee):
            return None
        flag, mark, reason, status = "in" if payee == flow["own"] else "out", "+", None, sign.DECIDED
        account, name = (flow[key] or "" for key in ends[flag])
    elif link["evidence"] and link["reason_code"] in sign._PAIRABLE_REASONS:
        # Its way is asked: the flag and the sign as the row writes them.
        evidence = json.loads(link["evidence"])
        flag = {"进": "in", "入": "in", "出": "out"}.get(evidence.get("source_direction"))
        mark = "-" if str(evidence.get("signed_amount") or "").startswith("-") else "+"
        party = evidence.get("counterparty") or {}
        account, name, reason, status = party.get("account") or "", party.get("name") or "", link["reason_code"], "undecided"
    else:
        return None
    # A placeholder (-, 0, 无) names nobody, as in one file.
    account, name = account if counterparty.given(account) else "", name if counterparty.given(name, name=True) else ""
    return _fact(currency=flow["currency"] or "CNY", amount=format(abs(amount), ".2f"), sign=mark, flag=flag, status=status,
                 reason=reason, held=mark == "-" and flag is not None, time=stamp.isoformat(sep=" "),
                 midnight=stamp.time().isoformat() == "00:00:00" and not flow["trade_time_utc"],
                 balance=None if flow["balance"] is None else format(flow["balance"], ".2f"), number=flow["trade_no"] or "",
                 counter=keys.get(account, account), counter_name=(name or "").strip(), sub=sign.subaccount(flow["card"]),
                 refund=sign.refund(flow["summary"] or ""), position=_position(link), record=(link["source_id"], link["record_no"]))


def _pairs(facts):
    """{(record, its flow): (role, paired, partner's source, partner's record, flows of the pair)} of one book."""
    printed = _in_order(facts)
    facts, idle = [fact for fact in printed if not fact["idle"]], [fact for fact in printed if fact["idle"]]
    known, found = [fact for fact in facts if fact["kept"]], {}
    originals = {fact["record"]: fact for fact in known}
    known, doubles = _once(known)
    gone = {id(fact) for fact in doubles}
    for fact in known:
        if mate := originals.get(fact["partner"]):
            fact["mate"] = mate.get("same", mate)
    # A row another file holds as one half of a pair goes with that pair.
    by_day = defaultdict(list)
    for fact in facts:
        if not fact["kept"]:
            by_day[fact["time"][:10], fact["amount"]].append(fact)
    covered = [set(posting["sources"]) for posting in known]
    # What a balance or a number proves goes first, so that no lesser likeness takes its place. A pair that nothing
    # proves is asked about once, of its reversal where that is printed again.
    known, asked = sorted(zip(known, covered), key=lambda item: not item[0]["reversal"]), set()
    for certain in (True, False):
        for posting, files in known:
            for fact in by_day.get((posting["time"][:10], posting["amount"]), ()):
                if not certain and posting["record"] in asked:
                    break
                dated = posting["midnight"] or fact["midnight"]
                if id(fact) in gone or fact["sources"] & files or posting["time"] != fact["time"] and not dated:
                    continue
                unworded = posting["reversal"] and not fact["reversal"]
                if unworded:
                    if not _unworded(posting, originals.get(posting["partner"]), fact) or _printed_whole(posting, fact) != certain:
                        continue
                elif not _alike(posting, fact) or _same_posting(posting, fact) != certain:
                    continue
                if not certain:
                    asked |= {posting["record"], posting["partner"]}
                gone.add(id(fact))
                files |= fact["sources"]
                for row in fact["rows"]:
                    found[row] = (posting["kept"], certain, *(posting["partner"] if certain else posting["record"]), _flows(fact))
    facts = [fact for fact in facts if id(fact) not in gone]
    if any((sign._says(fact) or fact["reversed"]) and not fact["kept"] for fact in facts):
        printed = [fact for fact in printed if id(fact) not in gone]
        for row, fact in enumerate(printed):
            fact["row"] = row
        sign._by_subaccount(printed)
        owing, answered = {("", fact["row"]) for fact in printed if fact["owed"]}, {("", fact["row"]) for fact in facts if fact["kept"]}
        ledgers = sign._Ledgers(facts, {}, owing, frozenset(), idle)
        never, unclear = sign._never_moved(facts, idle, answered, owing) if idle else ({}, set())
        doubts, rivals, apart = {}, {}, {*answered, *never, *unclear}
        paired = sign._told_pairs(facts, ledgers, apart, doubts, idle, rivals)
        # One that may as well take back another row takes back none, as in one file, and another may then take its payment.
        while paired and (fresh := sign._of_waiting(facts, idle, ledgers, paired, {*answered, *never})):
            apart |= fresh
            unclear |= fresh
            doubts.clear()
            rivals.clear()
            paired = sign._told_pairs(facts, ledgers, apart, doubts, idle, rivals)
        paired.update(never)
        if idle:
            left = [fact for fact in idle if ("", fact["row"]) not in never]
            paired.update(sign._undone(facts, left, dict.fromkeys((*paired, *answered)), lambda fact: ("", fact["row"]) not in unclear, owing))
        for mark, value in sign._roles(printed, paired).items():
            fact, other = printed[mark[1]], printed[paired[mark]]
            # Two rows of one file were answered where that file was read.
            if not _answered(fact, other):
                for row in fact["rows"]:
                    found[row] = (value["role"], True, *other["record"], _flows(fact) | _flows(other))
        for mark, row in sign._named_beside(printed, paired, ledgers).items():
            # Counted, and asked about beside a reversal that took back a payment naming nobody.
            fact, other = printed[mark[1]], printed[row]
            if not fact["kept"] and not (_answered(fact, other) and _answered(printed[paired["", row]], other)):
                for record in fact["rows"]:
                    found.setdefault(record, ("possibly_reversed", False, *other["record"], _flows(fact)))
        for mark, row in rivals.items():
            # Counted, and asked about: its reversal took the nearest of several equal payments.
            fact, other = printed[mark[1]], printed[row]
            if mark not in paired and ("", row) in paired and not fact["kept"] and not (
                    _answered(fact, other) and _answered(printed[paired["", row]], other)):
                for record in fact["rows"]:
                    found.setdefault(record, ("equal_beside", False, *other["record"], _flows(fact)))
        here = set()
        for fact in facts:
            if fact.get("rivals") and ("", fact["row"]) in paired:
                # The nearest that still counts may be what came back, and the row its 冲正 repeats a print of it.
                # One whose currency another file named stands in that book, and is answered there.
                here = here or set(map(id, facts))
                free = [other for other in fact["rivals"] if id(other) in here and ("", other["row"]) not in paired and not other["kept"]]
                near = max(free, key=lambda other: (other["time"], other["row"])) if free else None
                for record in near["rows"] if near else ():
                    found.setdefault(record, ("possibly_reversed", False, *fact["record"], _flows(near)))
        for mark, row in doubts.items():
            # A 冲账 that only the party speaks against counts, and is asked about with the row it may take back.
            fact, other = printed[mark[1]], printed[row]
            if mark not in paired and not fact["kept"] and not _answered(fact, other):
                for row in fact["rows"]:
                    found[row] = ("reversal", False, *other["record"], _flows(fact) | _flows(other))
    return found


def _answered(fact, other):
    """Whether one file holds both rows and writes what either says of a reversal. A longer file that prints both and
    leaves the word out has answered nothing."""
    if fact.get("strange") or other.get("strange"):
        # One file asks about a number it does not hold; the numbers of the whole case tell more.
        return False
    if fact["proposed"] or other["proposed"]:
        # Nor does one file settle what only the balance ties: another may hold a payment to the party named.
        return False
    together, told = fact["sources"] & other["sources"], fact["told"] | other["told"]
    return bool(together & told if told else together)


def _flows(fact):
    return {flow_id for _, flow_id in fact["rows"] if flow_id}


def _in_order(facts):
    """The rows of all files down one page: by day, then file by file, each in the order its own page and balances give."""
    files = defaultdict(list)
    for fact in facts:
        files[fact["position"][:2]].append(fact)
    ranked = []
    for rows in files.values():
        for fact in rows:
            fact["row"] = fact["position"][2]
        line = sign._Ledgers(rows, {}, {("", fact["row"]) for fact in rows if fact["owed"]}).line
        first = min((fact["time"], fact["amount"], fact["balance"] or "") for fact in rows)
        ranked += [((fact["time"][:10], first, line["", fact["row"]]), fact) for fact in rows]
    return [fact for _, fact in sorted(ranked, key=lambda pair: (pair[0], pair[1]["time"], pair[1]["amount"], pair[1]["number"]))]


def _alike(first, second):
    """Whether two rows of two files may be one posting: nothing both write differs, but the other party where the moment,
    way, number and balance are one (``_printed_whole``). A reversal is told by its wording: its way may be read apart where
    one table's signs or balances say less than the other's."""
    return ((first["reversal"] or sign._read(first, {}) == sign._read(second, {})) and first["reversal"] == second["reversal"]
            and (sign._one_party(first, second) or _printed_whole(first, second) and sign._read(first, {}) == sign._read(second, {}))
            and all(not first[key] or not second[key] or first[key] == second[key] for key in ("number", "balance", "sub")))


def _unworded(reversal, original, fact):
    """Whether a row that does not say 冲正 may be this reversal, printed by a file without its wording: nothing both
    write differs, and it moves the money back the way the original moved it."""
    return (_printed_whole(reversal, fact) or original is not None and sign._read(original, {}) != sign._read(fact, {})
            and sign._one_party(reversal, fact)) and all(
        not reversal[key] or not fact[key] or reversal[key] == fact[key] for key in ("number", "balance", "sub"))


def _printed_whole(reversal, fact):
    """Whether two rows write one moment, number and balance after it: no less says that they are one where the wording
    is missing or the other party is written differently."""
    return bool(reversal["time"] == fact["time"] and reversal["number"] and reversal["number"] == fact["number"]
                and not sign.placeholder_number(reversal["number"])
                and None not in (reversal["balance"], fact["balance"]) and reversal["balance"] == fact["balance"])


def _same_posting(first, second):
    # A balance written 0 is no evidence of one.
    return bool(first["balance"] and Decimal(first["balance"]) and first["balance"] == second["balance"]
                or first["number"] and first["number"] == second["number"] and not sign.placeholder_number(first["number"]))


def _once(postings):
    """The kept-out postings, one of each that several files print, and the others."""
    kept, doubles, by_clock = [], [], defaultdict(list)
    for posting in postings:
        met = by_clock[posting["time"], posting["amount"], posting["kept"]]
        same = next((other for other in met if not other["sources"] & posting["sources"]
                     and _alike(other, posting) and _same_posting(other, posting)), None)
        if same is None:
            kept.append(posting)
            met.append(posting)
        else:
            same["sources"] |= posting["sources"]
            posting["same"] = same
            doubles.append(posting)
    return kept, doubles


def _undecided(case_id, flows):
    """Which of these flows, and the flows they are asked with, may still be one payment with a flow of another file."""
    ids = sorted(flows)
    asked = [(row["left_id"], row["right_id"]) for row in db.q_raw("""select left_id,right_id from same_side_group_pairs
        where case_id=? and judged is null and (left_id in (select unnest(?::bigint[])) or right_id in (select unnest(?::bigint[])))""",
        [case_id, ids, ids])] if ids else []
    if not asked:
        return set()
    sources = defaultdict(set)
    for row in db.q_raw("""with links as materialized (select flow_id,source_id,source_row from flow_sources
                where case_id=? and flow_id in (select unnest(?::bigint[])))
            select l.flow_id,l.source_id,coalesce(r.member_path,'') member_path
            from (select source_id,record_no,member_path from import_records where case_id=?) r
            right join links l on r.source_id=l.source_id and r.record_no=l.source_row""",
                        [case_id, sorted({flow_id for pair in asked for flow_id in pair}), case_id]):
        sources[row["flow_id"]].add(_file(row))
    return {flow_id for pair in asked if not sources[pair[0]] & sources[pair[1]] for flow_id in pair}


def _name(case_id, row):
    """The file a row stands in, as its reader knows it: of an upload of several tables, which one."""
    if db.q_raw("select count(distinct member_path) n from import_records where case_id=? and source_id=?",
                [case_id, row["source_id"]])[0]["n"] < 2:
        return f"《{row['filename']}》"
    path = row["member_path"]
    shown = db.q_raw("""select json_extract_string(result_json,'$.table_summary.member_names') names from import_sessions
        where case_id=? and import_id=?""", [case_id, row["source_id"]])
    # A name an old packer wrote in GBK is shown as the import showed it.
    path = json.loads(shown[0]["names"] or "{}").get(path, path) if shown else path
    member, sheet = re.fullmatch(r"(.*?)/?(?:worksheets/([0-9]{4}))?", path).groups()
    # A folder is no file its reader chose.
    names = [name for name in (row["filename"], member) if name and name != DIRECTORY_ORIGINAL]
    return "内".join(f"《{name}》" for name in names) + (f"第 {int(sheet)} 张表" if sheet else "")


def note(case_id, flow_id):
    """What the detail of a flow found here says: its own row, the row it pairs with and the file that holds it."""
    # Two rows of the journal, sought by their places: joined, all of it would be held while an import runs.
    row = None
    for found in db.q_raw("""select x.paired,x.role,x.source_id own_source,x.record_no own_record,x.partner_source source_id,
                x.partner_record,p.filename from case_reversals x
            join import_sources p on p.case_id=x.case_id and p.source_id=x.partner_source
            where x.case_id=? and x.flow_id=? order by x.source_id,x.record_no""", [case_id, int(flow_id)]):
        places = {(record["source_id"], record["record_no"]): record for record in db.q_raw(f"""
            select source_id,record_no,member_path,source_row,reason_code,
                contains(details_json,'{sign.RETURNED_PARTY}') otherwise
            from import_records where case_id=? and (source_id=? and record_no=? or source_id=? and record_no=?)""",
            [case_id, found["own_source"], found["own_record"], found["source_id"], found["partner_record"]])}
        if partner := places.get((found["source_id"], found["partner_record"])):
            own = places.get((found["own_source"], found["own_record"]))
            row = {**found, **partner, "otherwise": partner["otherwise"] or own is not None and own["otherwise"],
                   "beside": own is not None and own["source_id"] == partner["source_id"]
                   and own["member_path"] == partner["member_path"]}
            break
    if row is None:
        return None
    file = _name(case_id, row)
    if row["paired"] and row["reason_code"] == "failed_transaction":
        return (f"本行冲正的是{file}第 {row['source_row']} 行，那一行写明没有成功或已冲正，钱没有动（跨文件核对）；"
                "本行保留原行，不计入统计和画布。")
    if row["paired"] and row["beside"] and row["otherwise"]:
        return (f"本行与同一份文件第 {row['source_row']} 行是同一对冲正：两行写的对方不同，但余额正好退回付款之前；"
                "两条都保留原行，不计入统计和画布。")
    if row["paired"] and row["beside"]:
        return (f"本行与同一份文件第 {row['source_row']} 行是同一对冲正：摘要写明的编号在本案流水里都对不上，"
                "按余额只有那一行对得上；两条都保留原行，不计入统计和画布。")
    if row["paired"]:
        return (f"本行与{file}第 {row['source_row']} 行是同一对冲正（跨文件配对），"
                "两条都保留原行，不计入统计和画布。")
    if row["role"] == "possibly_reversed":
        return sign.NAMED_BESIDE.format(f"{file}第 {row['source_row']} 行") + "；本行照常计入，待判定。"
    if row["role"] == "equal_beside":
        return sign.EQUAL_BESIDE.format(f"{file}第 {row['source_row']} 行") + "；本行照常计入，待判定。"
    if row["role"] == "worded_beside":
        return (sign.ONCE_BESIDE_FAILED if row["reason_code"] == "failed_transaction" else sign.ONCE_BESIDE_ELSEWHERE).format(
            f"{file}第 {row['source_row']} 行") + "，待判定。"
    if row["role"] == "print_beside":
        return (f"本行与{file}第 {row['source_row']} 行只有本方号码不同，那一行已随冲正退出统计；"
                "两行是不是同一笔还没认定，本行照常计入，待判定。")
    if not row["reason_code"] or row["reason_code"] not in (sign.PAIRED, "matched_cancellation"):
        return f"本行可能冲正{file}第 {row['source_row']} 行：{sign.OFFSET_PARTY}；本行照常计入，待判定。"
    return (f"{file}第 {row['source_row']} 行与本行时间对得上、金额相同，在那份文件里已配成一对冲正；"
            "时间、余额和流水号还不足以证明是同一笔，本行照常计入，待判定。")
