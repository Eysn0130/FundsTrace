"""A reversal whose original stands in another file of the case (2026-12-24).

A bank statement is often exported month by month: the payment is in one file, the row that says 冲正 in the
next. Within one file ``table_amount_sign._reversal_pairs`` finds the original; here the same function, with the
same conditions, reads all rows the case holds of one own account and currency, whichever files they came in.
For a table naming both parties, the reader marks the reversal but leaves no ledger posting. Where the linked
observations still name one original unambiguously, ``_ended_pairs`` uses the reader's two-ended rule instead.

The finding is derived, never part of what an import read: ``event_resolution.rebuild`` clears it and finds it
again after every import, withdrawal and restore, so it does not depend on the order of the imports, and a pair
ends when one of its files leaves. ``case_reversals`` holds the flows concerned: ``paired`` ones leave
``source_effective_flows`` (db.py). A disputed same-table pair can enter it under the original links. The others count and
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
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from . import balance_chain, counterparty, db, table_amount_sign as sign, transaction_time, two_ended_reversals as endpoints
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
                or any(row["role"] or (posting := sign.read_posting(row["posting"])) and (posting["offset"] or posting.get("adjusts"))
                       for row in _marked(case_id)))


def _marked(case_id):
    """The records of active sources that a file left as a reversal without its original, or kept out as a pair, and
    marked 已冲正 without its reversal, and those without a role: a 冲账 without its original, and a row recorded as
    not successful."""
    return db.q_raw(f"""select r.source_id,r.record_no,r.member_path,r.source_row,r.reason_code in ('{sign.PAIRED}','matched_cancellation') kept,
            json_extract_string(r.details_json,'$.{sign.POSTING_FIELD}') posting,
            json_extract_string(r.details_json,'$.{sign.ROLE_FIELD}') as role,
            json_extract_string(r.details_json,'$.{sign.PAIR_ROW_FIELD}') partner_row,
            contains(r.details_json,'{sign.RETURNED_PARTY}') proposed,
            contains(r.details_json,'"reversal_support"') retained,
            r.reason_code='{sign.PAIRED}' ledger_pair,
            json_extract_string(r.details_json,'$.source_time_evidence') clocks,
            json_extract_string(r.details_json,'$.source_time_evidence_limited') limited,
            try(json_extract_string(p.readings_json,'$.amount_sign')='amount-sign-reading-v32') former,
            r.reason_code='{sign.PAIRED}' and json_extract_string(r.details_json,'$.reported_status')='unknown' opaque,
            coalesce(try(json_extract_string(p.readings_json,'$.return_interval'))
                     in ('{endpoints.READING}','{endpoints.RANGE_READING}','{endpoints.POSITION_READING}'),false) current_return
        from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where r.case_id=? and r.disposition<>'removed' and (contains(r.details_json,'"{sign.POSTING_FIELD}"')
          or (r.reason_code='{sign.PAIRED}' and contains(r.details_json,'"{sign.ENDS_FIELD}"'))
          or (r.disposition in ('imported','duplicate') and contains(r.details_json,'"{sign.ROLE_FIELD}"')
              and json_extract_string(r.details_json,'$.{sign.ROLE_FIELD}')='reversal'
              and json_extract_string(r.details_json,'$.direction_basis')='explicit_parties'))
          and {active_support_sql('p')} order by r.source_id,r.record_no""", [case_id])


def _failed(row):
    return not row["role"] and not row["offset"] and not row.get("adjusts")


def rebuild(case_id):
    """Find the pairs of the case; True when flows leave the totals for one. ``same_side_folds`` is current."""
    marked = _marked(case_id)
    found = _ledger_pairs(case_id, marked)
    ended = [row for row in marked if row["posting"] is None and row["role"] == "reversal"]
    prints, retries = {}, set()
    if ended:
        found.update(_ended_pairs(case_id, ended, {flow_id for _, flow_id in found}, prints))
    if not found:
        return False
    # Whether a payment stands once or twice is still asked: until it is answered no reversal takes one of the two.
    # Not whether the two of one pair are one payment: that they are a payment and its return answers that.
    waiting = _undecided(case_id, {flow_id for _, flow_id in found if flow_id}, prints, retries, [(value[0], flow_id, value[4]) for (_, flow_id), value in found.items() if value[1]])
    # A written reversal that is proved none takes nothing: it says so beside that question too (2027-01-02).
    rows = [(*record, flow_id, *value[:4]) for (record, flow_id), value in found.items()
            if not value[4] & waiting or not value[1] and value[0] in ("mentioned", "reversal", "other_purpose")
            # The other half stands in no total, as its own file held the pair: one that stayed for that question would be half a pair.
            or value[1] and len(value[4]) == 1 and value[4] == {flow_id}]
    rows = _of_one_fate(rows, found)
    rows += _prints_beside(case_id, rows, retries)
    if rows:
        db.x("""insert into case_reversals(case_id,source_id,record_no,flow_id,role,paired,partner_source,partner_record)
                select ?,unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::boolean[]),
                    unnest(?::varchar[]),unnest(?::bigint[])""",
             [case_id, *map(list, zip(*sorted(rows, key=lambda row: row[:2])))])
    return any(row[4] or row[3] in ("cited_rival", "cited_receipt") for row in rows)


def _of_one_fate(rows, found):
    """``rows``, a pair leaving the totals with every flow of both halves or not at all (ruling of 2027-01-02): a payment that
    went while a print of its return still counts, or the other way round, changes the sum by the whole amount. Such a pair
    counts and asks."""
    while True:
        gone = {row[2] for row in rows if row[4]}
        half = {at for at, row in enumerate(rows) if row[4] and not found[(row[0], row[1]), row[2]][4] <= gone}
        if not half:
            return rows
        rows = [(*row[:3], "mentioned", False, *row[5:]) if at in half else row for at, row in enumerate(rows)]


def _ledger_pairs(case_id, marked):
    told = [{**row, **posting} for row in marked if row["posting"] and (posting := sign.read_posting(row["posting"]))]
    kept = [row for row in told if row["kept"]]
    numbers = {_position(row): row["record_no"] for row in kept}
    for row in kept:
        row["partner"] = numbers.get((row["source_id"], row["member_path"], int(row["partner_row"] or 0)), row["record_no"])
    alone = [row for row in told if not row["kept"] and not _failed(row)]
    if not kept and not alone:
        return {}
    idle = [row for row in told if _failed(row)] if alone else []
    keys = _keys(case_id)
    again = _borne_again(case_id, kept)
    for row in alone:
        row["cites"] = row["role"] == "reversal" and not row["offset"] and bool(sign._serial(row["original_number"]))
    accounts = _accounts(case_id, keys, alone, kept, idle)
    accounts.update(keys.get(row["own"], row["own"]) for row in kept if (row["source_id"], row["record_no"]) in again)
    supports = {}
    if any(row["retained"] or row["former"] for row in kept):
        from . import reversal_support
        # An old table alone keeps its interpretation, with no original read.
        reversal_support.read_originals(case_id, {r["source_id"] for r in kept if r["former"]
                                                 and keys.get(r["own"], r["own"]) in accounts})
        supports = {(leg["source_id"], leg["record_no"]): leg
                    for pair in reversal_support.saved_pairs(case_id) for leg in pair}
    seen = {}
    for row in kept:
        row["support"] = supports.get((row["source_id"], row["record_no"]))
        # No flow yet exists when both files withheld both rows. A common
        # print warrants comparing the recorded claims, not reading an
        # additional original. Leave the original-access gate above intact.
        if row["ledger_pair"] and row["time"] and row["amount"]:
            own = keys.get(row["own"], row["own"])
            key = own, row["currency"], row["amount"], row["role"], _posting_clock(row)
            if seen.setdefault(key, _file(row)) != _file(row):
                accounts.add(own)
    # A disputed pair may now be the only table left. Reconsider its existing links too.
    accounts.update(keys.get(row["own"], row["own"]) for row in kept
                    if row["support"] and row["support"]["id"] is not None)
    if not accounts:
        return {}
    found, facts = {}, _facts(case_id, keys, accounts, kept, alone, idle)
    _tell_strange(case_id, facts, keys)
    _tell_elsewhere(case_id, facts, keys)
    _tell_borne(case_id, facts)
    numbered = {(row["source_id"], row["record_no"]) for row in kept if row.get("by_number")}
    for fact in (fact for group in facts.values() for fact in group if fact["kept"]):
        fact["borne_again"] = fact["record"] in again
        fact["by_number"] = fact["record"] in numbered
    _mixed_clock_precision(case_id, facts)
    taken = {}
    books = []
    for book in sorted(facts):
        # A file's wall clock is never an instant in a different file.
        # Partition before ordering, balance checks and number selection.
        domains, unplaced = defaultdict(list), []
        for fact in facts[book]:
            if fact["idle"] and fact.get("limited"):
                unplaced.append(fact)
            else:
                domains[fact["basis"]].append(fact)
        books.extend(_clock_books(case_id, domains, unplaced))
    for certain in (True, False):
        for book in books:
            # A posting listed under two own numbers stands in both books: what one book paired pairs with nothing else.
            pairs = {row: value for row, value in book.items() if value[1] == certain
                     and all(taken.get(flow_id, value[4]) == value[4] for flow_id in value[4])}
            found.update(pairs)
            taken.update((flow_id, value[4]) for value in pairs.values() for flow_id in value[4])
    return found


_ENDED_COLUMNS = """id,trade_no,trade_time,trade_time_utc,trade_time_original,trade_time_offset,amount,currency,balance,
    self_account,self_name,payer_account,payee_account,payer_bank,payee_bank,payer_name,payee_name,summary,channel"""


def _ended_obstacles(case_id, numbers):
    """The failed or unread originals that are not in the monetary flow set."""
    doubtful = defaultdict(set)
    for item in db.q_raw(f"""select distinct number,facts,blank from ({_KEPT_OUT_NUMBERS})
            where (disposition in ('unresolved','review') or reason_code='failed_transaction')
              and number in (select unnest(?::varchar[]))""", [*[case_id] * 4, numbers]):
        facts = _object(item["facts"])
        doubtful[item["number"]].add((facts.get("account"), facts.get("currency"), _shown_amount(item, facts)))

    def disputed(payment):
        return any((amount is None or amount == payment["amount"])
                   and (not account or not payment["self_account"] or account == balance_chain.account_key(payment["self_account"]))
                   and (currency not in KNOWN_CURRENCIES or currency == payment["currency"])
                   for account, currency, amount in doubtful.get(payment["trade_no"], ()))
    return disputed


def _opposite_receipts(case_id, complete):
    """A live statement of the other book can contest a local pair.

    This is only a veto. The ordinary event reader has to verify the
    institutional scope, typed parties and whole reference group itself.
    """
    from . import event_resolution
    asked = defaultdict(set)
    for group in complete.values():
        for pair in group.values():
            for leg in pair:
                if not (leg["reference"] and leg["identity"] and leg["self_account"]
                        and event_resolution._names_event(leg["reference"])):
                    continue
                payer, payee = leg["payer_account"], leg["payee_account"]
                other = payee if leg["self_account"] == payer else payer
                key = (leg["reference"], payer, payee, other, leg["amount"], leg["currency"],
                       leg["trade_time_utc"] is not None, leg["stamp"])
                asked[key].add((leg["source_id"], leg["record_no"]))
    if not asked:
        return set()
    seen = set()
    for row in db.q_raw(f"""with claims as materialized (
            select s.flow_id,json_extract_string(r.details_json,'$.{event_resolution.DETAIL_FIELD}') evidence
            from import_records r join flow_sources s on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            join evidence_sources b on b.case_id=r.case_id and b.source_id=r.source_id and b.active
            join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
            where r.case_id=? and r.disposition in ('imported','duplicate')
              and p.parser_version in (select unnest(?::varchar[]))
              and json_extract_string(r.details_json,'$.{event_resolution.DETAIL_FIELD}') in (select unnest(?::varchar[])))
        select c.evidence,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,f.trade_time,f.trade_time_utc
        from {db.case_source_flows(case_id)} f join claims c on c.flow_id=f.id""",
        [case_id, sorted(event_resolution.PROFILES), sorted({key[0] for key in asked})]):
        key = (row["evidence"], row["payer_account"], row["payee_account"], row["self_account"],
               row["amount"], row["currency"], row["trade_time_utc"] is not None, row["trade_time_utc"] or row["trade_time"])
        seen.update(asked.get(key, ()))
    return seen


def _ended_candidates(case_id, ended, reopened):
    """Two active, separately booked observations of one numbered pair.

    An unmatched return in mode A has a role and both parties in its linked flow, but no reversal_posting.
    Look up its number before reading the journal. Neither the nearest equal amount nor the order of the imports
    resolves a tie. Exact party and currency keys keep independent payments out of this comparison.
    """
    from . import transaction_time
    complete = defaultdict(dict)
    if any(row["kept"] for row in ended):
        try:
            for paid, back in endpoints.saved_pairs(case_id):
                key = paid["trade_no"], paid["currency"], paid["amount"]
                parties = frozenset((paid["payer_account"], paid["payee_account"]))
                exact = endpoints.print_identity(paid, back), tuple(tuple(row["book"].items()) for row in (paid, back))
                prior = complete[key, parties].setdefault(exact, (paid, back))
                # An identical complete pair can stand in several exports.
                # Any of them may also contain the later, genuine retry.
                locations = prior[0].setdefault("printed_in", set())
                locations.add(_file(paid))
                if any(r["id"] for r in (paid, back)) and not any(r["id"] for r in prior):
                    paid["printed_in"] = locations
                    complete[key, parties][exact] = paid, back
        except (TypeError, KeyError, AttributeError, ValueError, ArithmeticError, RecursionError):
            return []  # A damaged original is neither support nor evidence that there was no rival.
    linked = [(row["source_id"], row["record_no"], row["current_return"]) for row in ended]
    backs = db.q_raw("""select f.id,f.trade_no,f.summary,f.channel,b.current_return from flows f join (
            select s.flow_id,bool_and(r.current_return) current_return from flow_sources s
              join (select unnest(?::varchar[]) source_id,unnest(?::bigint[]) record_no,unnest(?::boolean[]) current_return) r
              on r.source_id=s.source_id and r.record_no=s.source_row where s.case_id=? group by s.flow_id) b
              on f.id=b.flow_id where f.case_id=?""",
        [*map(list, zip(*linked)), case_id, case_id]) if linked else ()
    claims = {row["id"]: claim for row in backs if (claim := endpoints.claim(row, current=row["current_return"]))}
    if not claims and not complete:
        return []
    numbers = sorted({number for number, _ in claims.values()} | {key[0] for key, _ in complete})
    returns, originals = defaultdict(list), defaultdict(list)
    partial = defaultdict(lambda: defaultdict(list))
    for row in db.q_raw(f"""select {_ENDED_COLUMNS}
            from {db.case_source_flows(case_id)} where id in (select unnest(?::bigint[]))
                or trade_no in (select unnest(?::varchar[]))""", [sorted(claims), numbers]):
        ends = row["payer_account"], row["payee_account"]
        number, named = claims.get(row["id"], (row["trade_no"], ""))
        key = number, row["currency"], row["amount"]
        parties = frozenset(end for end in ends if endpoints.whole(end))
        if len(parties) != 2:
            # A rival with a missing or masked end cannot win, but may prevent a unique answer.
            partial[key][next(iter(parties), None)].append(row)
            continue
        row.update(ends=ends, named=named, stamp=transaction_time.clock(row))
        (returns if row["id"] in claims else originals)[key, parties].append(row)
    disputed = _ended_obstacles(case_id, numbers)
    opposite = _opposite_receipts(case_id, complete)
    # A sibling subaccount may use the same serial. Only disqualify a
    # possible original where all active prints state the separate book.
    groups = returns.keys() | complete.keys()
    candidates = {row["id"]: row for key in groups
                  if key in complete or len(originals[key]) > 1 or len(returns[key]) > 1 or partial.get(key[0])
                  or any(map(disputed, originals[key]))
                  for row in (*originals[key], *returns[key])}
    candidates.update((r["id"], r) for key in {k for k, _ in groups} for rows in partial.get(key, {}).values() for r in rows)
    questions = defaultdict(list)
    scopes = _ended_links(case_id, candidates, questions=questions, compare_prints=bool(complete)) if candidates else {}
    confirmed = {row["flow_id"]: row["event_id"] for row in db.q_raw("""select flow_id,event_id from event_members
        where case_id=? and status='confirmed' and flow_id in (select unnest(?::bigint[]))""",
        [case_id, sorted(candidates)])} if candidates else {}

    def elsewhere(row, back):
        books = [back["book"]] if "book" in back else [l.get("book") for l in scopes.get(back["id"], ())]
        prints = scopes.get(row["id"], ())
        return books and prints and all(endpoints.separate_books(book, link.get("book")) for book in books for link in prints)

    def supported(leg, printed):
        # A complete statement supplies its own proof. An extra row
        # borrows that exclusion only on the same book and observed
        # event, with the same role and clock on every active print.
        if leg["id"] is None:
            matched = [row for row in printed
                       if endpoints.print_identity(row) == endpoints.print_identity(leg)
                       and scopes.get(row["id"]) and all(
                           _printed_book(row, link) == leg["book"] and (link["role"] == "reversal") == (leg["role"] == "reversal")
                           and link.get("clock_cells") == endpoints._clock_cells(leg["clock_cells"])
                           for link in scopes[row["id"]])]
            if len(matched) == 1:
                return dict(matched[0], held=leg)
        return dict(leg, held=leg)

    pairs = []
    for key, parties in groups:
        rows, held = returns[key, parties], complete[key, parties]
        if len(held) > 1:
            # A serial repeated on another date cannot annul the first
            # statement's balance check. Keep the shared-leg disputes.
            for first, last in _shared_originals(case_id, held.values(), originals[key, parties], rows, scopes, reopened):
                pairs.append((supported(first, originals[key, parties]), supported(last, rows)))
            continue
        proof = next(iter(held.values()), None)
        back = proof[1] if proof else rows[0]
        # A later payment cannot have been reversed before it was made. If its clock is incomparable it
        # remains a rival. If it may be another print, _undecided still withholds the pair.
        possible = [item for item in originals[key, parties] if not elsewhere(item, back)
                    and (not item["stamp"] or not back["stamp"] or transaction_time.basis(item) != transaction_time.basis(back)
                         or item["stamp"] <= back["stamp"])]
        if proof:
            rows = [row for row in rows if not elsewhere(row, back)]
        # Keep the location of an unidentifiable contender. Its own
        # status is as open as those of the two identified entries.
        incomplete = [r for end in (*parties, None) for r in partial.get(key, {}).get(end, ()) if not elsewhere(r, back)]
        # Two entries of an already confirmed event cannot compete for
        # their own return simply because the two banks print one serial.
        if (not proof and not incomplete and len(possible) == 2 and len(rows) == 1 and not any(map(disputed, possible))
                and possible[0]["id"] in confirmed and confirmed[possible[0]["id"]] == confirmed.get(possible[1]["id"])):
            continue
        opposed = proof and any((row["source_id"], row["record_no"]) in opposite for row in proof)
        contested = (incomplete or disputed(proof[0]) or any(
            _another_original(leg, row) for leg, group in zip(proof, (possible, rows)) for row in group)
            if proof else possible and (incomplete or len(possible) > 1 or len(rows) > 1 or disputed(possible[0])))
        if contested:
            # Every possible original and the return are open, regardless
            # of how many of their own rows happened to have links already.
            # A self-reference records a question, never a chosen partner.
            for item in (*possible, *rows, *incomplete):
                for place in questions.get(item["id"], ()):
                    reopened[place, item["id"]] = ("cited_rival", False, *place, set())
        if contested or opposed:
            if not proof:
                continue
            # A local pair can be disputed after import. Existing linked
            # originals already count. Publish any missing observation at
            # its own source, without borrowing a row from the rival.
            from . import source_ledger
            missing = [leg for leg, group in zip(proof, (possible, rows)) if leg["id"] is None
                       and not any(endpoints.print_identity(row) == endpoints.print_identity(leg) for row in group)]
            if missing:
                source_ledger.reopen_numbered_return(case_id, missing)
            if not contested:
                # An independent other book is no rival original. Just
                # the return remains in question, as on separate files.
                if back["id"] is not None:
                    reopened[(back["source_id"], back["record_no"]), back["id"]] = (
                        "cited_receipt", False, proof[0]["source_id"], proof[0]["record_no"], set())
                else:
                    for row in rows:
                        for link in scopes.get(row["id"], ()):
                            reopened[(link["source_id"], link["record_no"]), row["id"]] = (
                                "cited_receipt", False, proof[0]["source_id"], proof[0]["record_no"], set())
                continue
            for leg, partner in (proof, proof[::-1]):
                if leg["id"] is not None:
                    reopened[(leg["source_id"], leg["record_no"]), leg["id"]] = (
                        "cited_rival", False, partner["source_id"], partner["record_no"], set())
            continue
        if len(rows) > 1 or incomplete:
            continue
        if proof:
            # A proof in the journal may support either print or both.
            # Never attach a separately booked rival to a merely similar leg.
            # A fee may arrive on its own later sheet, without reprinting
            # either of the two rows already excluded by the source reader.
            check_balance = (proof[0]["self_account"] and all(
                leg["book"].get("post") and leg["balance"] is not None for leg in proof))
            if possible or rows or check_balance:
                pairs.append((supported(proof[0], possible), supported(proof[1], rows)))
        elif len(possible) == 1 and not disputed(possible[0]):
            pairs.append((possible[0], back))
    return pairs


def _shared_originals(case_id, pairs, payments, returns, scopes, open_rows):
    """One row cannot support different cancellations in two complete exports.

    One exact print names two distinct partners. Show each observation
    once until withdrawal resolves that choice. Reuse only a current
    link or an identical verified print. Two disjoint pairs that happen
    to have the same local number give no such evidence.
    """
    from . import source_ledger

    def key(row, book, back):
        return endpoints.print_identity(row), tuple(sorted(book.items())), back

    edges, originals = defaultdict(set), {}
    for paid, back in pairs:
        first, last = key(paid, paid["book"], False), key(back, back["book"], True)
        for location, row, partner in ((first, paid, last), (last, back, first)):
            if location not in originals or row["id"] is not None:
                originals[location] = row
            edges[location].add(partner)
    disputed = set()
    for location, choices in edges.items():
        # A difference in local posting order alone is not another movement.
        if len({other[0] for other in choices}) > 1:
            disputed.update(choices)
            disputed.add(location)
    if not disputed:
        return pairs

    def ask(row, flow_id):
        place = row["source_id"], row["record_no"]
        open_rows[place, flow_id] = ("cited_rival", False, *place, set())

    observed = set()
    for group, reversal in ((payments, False), (returns, True)):
        for row in group:
            for link in scopes.get(row["id"], ()):
                if link.get("book") and (link["role"] == "reversal") == reversal:
                    location = key(row, link["book"], reversal)
                    if location in disputed:
                        observed.add(location)
                        ask(link, row["id"])
    missing = defaultdict(list)
    for location, leg in originals.items():
        if location in disputed:
            if leg["id"] is not None:
                ask(leg, leg["id"])
            elif location not in observed:
                missing[leg["source_id"]].append(leg)
    for legs in missing.values():
        source_ledger.reopen_numbered_return(case_id, legs)
        for leg in legs:
            ask(leg, leg["id"])
    return [(paid, back) for paid, back in pairs
            if key(paid, paid["book"], False) not in disputed and key(back, back["book"], True) not in disputed]


def _another_original(leg, candidate):
    """A distinct time on a possibly common book can contest the cited row.

    An extra offset on the very same printed clock cannot authorize
    either exclusion of the earlier print or ordering the two records.
    """
    same_basis = (candidate["trade_time_utc"] is None) == (leg["trade_time_utc"] is None)
    clock = "stamp" if same_basis else "trade_time"
    second_return = (leg["role"] == "reversal" and candidate["trade_no"] and leg["trade_no"]
                     and candidate["trade_no"] != leg["trade_no"])
    return ((candidate[clock] != leg[clock] or second_return)
            and (not endpoints.whole(candidate["self_account"]) or not endpoints.whole(leg["self_account"])
                 or candidate["self_account"] == leg["self_account"])
            and all(candidate[k] == leg[k] for k in ("payer_account", "payee_account"))
            and all(not candidate[k] or not leg[k] or candidate[k] == leg[k] for k in ("payer_bank", "payee_bank")))


def _ended_pairs(case_id, ended, taken, prints):
    """Recheck the active evidence and keep a separate location for each supporting print of a pair."""
    found = {}
    pairs = _ended_candidates(case_id, ended, found)
    if not pairs:
        return found
    between = _ended_between(case_id, pairs)
    observations = {row["id"]: row for rows in (*between.values(), *pairs) for row in rows if row["id"] is not None}
    ids = sorted(observations)
    # A settled fold may involve more than these two observations. Do not cancel only one of its prints or
    # break an event supported on another ledger.
    settled = taken | {row["id"] for row in db.q_raw("""select flow_id id from event_members where case_id=?
            and status='confirmed' and flow_id in (select unnest(?::bigint[]))
        union select unnest([flow_id,kept_id]) from same_side_folds where case_id=? and flow_id<>kept_id
            and (flow_id in (select unnest(?::bigint[])) or kept_id in (select unnest(?::bigint[])))""",
        [case_id, ids, case_id, ids, ids])}
    # Restoring a case can expose a conflict between the revived debit
    # and an earlier event reference. A conflict forbids cancelling that
    # debit, but cannot turn the two open legs into confirmed money.
    blocked = settled | {row["id"] for row in db.q_raw("""select flow_id id from event_members where case_id=?
            and status='conflict' and flow_id in (select unnest(?::bigint[]))""", [case_id, ids])}
    # A bounded hour may establish the order of a separate fee, but
    # can never supply a new original or a return across statements.
    intermediate = set(observations) - {r["id"] for pair in pairs for r in pair}
    links = _ended_links(case_id, observations, intermediate=intermediate)
    for index, (payment, back) in enumerate(pairs):
        flows = {payment["id"], back["id"]} - {None}
        steps = between.get(index, ())
        if not flows and not steps:
            continue
        # A temporary reopening must be reversible. Reinstating the
        # original exclusion is local to its two physical rows. No
        # separate booked copy or confirmed event can participate here.
        reinstating = ("held" in payment and not steps and not flows.intersection(settled)
                       and all(links.get(fid) and all(x.get("reopened") for x in links[fid]) for fid in flows))
        if (flows & blocked and not reinstating or any(row["id"] in blocked for row in steps)
                or not _ended_match(payment, back, links, steps)):
            if steps and "held" in payment and not flows.intersection(settled):
                # Neither a withheld source pair nor an independently booked
                # copy can keep excluding money once its balance proof fails.
                from . import source_ledger
                absent = [leg["held"] for leg in (payment, back) if leg["id"] is None]
                if absent:
                    source_ledger.reopen_numbered_return(case_id, absent)
                for leg, other in ((payment, back), (back, payment)):
                    original, partner = leg["held"], other["held"]
                    fid = leg["id"] if leg["id"] is not None else original["id"]
                    sources = links.get(fid, ()) or (original,)
                    for link in sources:
                        found[(link["source_id"], link["record_no"]), fid] = (
                            "cited_rival", False, partner["source_id"], partner["record_no"], set())
            elif steps and "held" not in payment and not flows.intersection(settled) and all(links.get(fid) for fid in flows):
                # A charge that defeats a separately printed, numbered
                # reversal leaves both observations visible and disputed.
                for leg, other in ((payment, back), (back, payment)):
                    partner = links[other["id"]][0]
                    for link in links[leg["id"]]:
                        found[(link["source_id"], link["record_no"]), leg["id"]] = (
                            "cited_rival", False, partner["source_id"], partner["record_no"], set())
            continue
        if payment["id"] is not None and "held" in payment:
            prints[payment["id"]] = payment["held"], back["held"]
        for one, other, role in ((payment, back, "reversed"), (back, payment, "reversal")):
            if one["id"] is None:
                continue  # The journal already holds this leg without a financial observation.
            partner = other["held"] if other["id"] is None else links[other["id"]][0]
            for link in links[one["id"]]:
                found[(link["source_id"], link["record_no"]), one["id"]] = (
                    role, True, partner["source_id"], partner["record_no"], flows)
    return found


def _possible_step(payment, back, row, copies):
    """Keep an uncertain charge, even one printing an endpoint's timestamp."""
    if "held" in payment:
        books = [leg["held"]["book"] for leg in (payment, back)]
        if copies and all(endpoints.separate_books(b, x.get("book")) for b in books for x in copies):
            return False
        for leg in (payment, back):
            # The same cited position with differing declarations is
            # neither proof of identity nor an intervening fee. It keeps
            # its own money, location and right to review.
            if (leg["trade_no"] and leg["trade_no"] == row["trade_no"] and row["amount"] == leg["amount"]
                    and row["trade_time"] == leg["trade_time"]
                    and all((row[k] or "") == (leg[k] or "") for k in ("summary", "channel"))
                    and (row["trade_time_utc"] is None or leg["trade_time_utc"] is None
                         or row["trade_time_utc"] == leg["trade_time_utc"])
                    and ((row["payer_account"] == row["self_account"]) == (leg["payer_account"] == leg["self_account"]))):
                return False
    limits = [x.get("step_range") for x in copies] if copies else [None]
    return any(endpoints.overlaps(payment, back, row, bounds) for bounds in limits)


def _ended_between(case_id, pairs):
    """Do not compare two balances across an intervening payment. Bound the keys held for overlapping spans.

    One extra ID means the whole span is refused. For a shorter run every ID is present and only the clocks order it.
    """
    spans = [(i, p["id"], b["id"], p["self_account"], p["currency"], p["stamp"], b["stamp"],
              p["trade_time_utc"] is not None, None)
             for i, (p, b) in enumerate(pairs) if p["self_account"] and p["stamp"] and b["stamp"] and p["stamp"] < b["stamp"]
             and None not in (p["balance"], b["balance"])]
    found = defaultdict(list)
    width = sign.RUN_ROWS + 1
    while spans:
        rows = db.q_raw(f"""with steps as materialized (
                select s.span,unnest(min(f.id,{width})) entry from {db.case_source_flows(case_id)} f
                join (select unnest(?::bigint[]) span,unnest(?::bigint[]) original,unnest(?::bigint[]) reversal,unnest(?::varchar[]) own,
                             unnest(?::varchar[]) unit,unnest(?::timestamp[]) lo,unnest(?::timestamp[]) hi,
                             unnest(?::boolean[]) zoned,unnest(?::bigint[]) cursor_id) s
                  on s.own=f.self_account and s.unit=f.currency
                  and (s.cursor_id is null or f.id>s.cursor_id)
                  and ((s.zoned=(f.trade_time_utc is not null)
                        and (coalesce(f.trade_time_utc,f.trade_time) between date_trunc('minute',s.lo) and s.hi
                             or not s.zoned and f.trade_time=date_trunc('day',s.lo)))
                       or (s.zoned<>(f.trade_time_utc is not null)
                           and cast(coalesce(f.trade_time_utc,f.trade_time) as date)
                               between cast(s.lo as date)-1 and cast(s.hi as date)+1))
                where f.id is distinct from s.original and f.id is distinct from s.reversal group by s.span)
            select s.span,{_ENDED_COLUMNS} from flows f join steps s on s.entry=f.id
            where f.case_id=? order by s.span,coalesce(f.trade_time_utc,f.trade_time)""",
                            [*map(list, zip(*spans)), case_id])
        # Page past irrelevant day markers and sibling books. A cap on
        # unfiltered results could hide a real fee or invalidate a return.
        candidates = {r["id"]: r for r in rows}
        links = _ended_links(case_id, candidates, intermediate=candidates) if candidates else {}
        cursors = defaultdict(list)
        for row in rows:
            index = row["span"]
            cursors[index].append(row["id"])
            if len(found[index]) <= sign.RUN_ROWS and _possible_step(*pairs[index], row, links.get(row["id"])):
                found[index].append(row)
        spans = [(*span[:-1], max(cursors[span[0]])) for span in spans
                 if len(cursors[span[0]]) == width and len(found[span[0]]) <= sign.RUN_ROWS]
        width = 64
    for group in found.values():
        group.sort(key=lambda row: row["trade_time_utc"] or row["trade_time"])
    return found


# Direct-party rows retain the same endpoint and denial evidence under
# the printed hour, direction and scoped currency readers. Keep unknown
# future versions out of this ruling until their evidence is qualified.
_ENDED_READINGS = frozenset(f"table-structure-reading-v{n}" for n in (29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39))


def _ended_links(case_id, observations, *, questions=None, intermediate=(), compare_prints=False):
    """Read only the linked journal records. One unsupported print prevents exclusion of the whole observation."""
    from . import event_resolution, import_validation, table_time_formats
    links, refused = defaultdict(list), set()
    with db.raw_rows(f"""with chosen as materialized (
            select s.flow_id,s.source_id,s.source_row,p.readings_json,p.parser_version from flow_sources s join import_sources p
                on p.case_id=s.case_id and p.source_id=s.source_id
            where s.case_id=? and s.flow_id in (select unnest(?::bigint[])) and {active_support_sql('p')})
        select s.flow_id,r.source_id,r.record_no,r.member_path,r.details_json,s.readings_json,s.parser_version,r.disposition
        from import_records r join chosen s on s.source_id=r.source_id and s.source_row=r.record_no
        where r.case_id=? and r.disposition<>'removed'""", [case_id, sorted(observations), case_id]) as records:
        for link in records:
            flow = observations[link["flow_id"]]
            details = _object(link.pop("details_json"))
            stated = import_validation.stated_trade_numbers(details)
            readings = _object(link.pop("readings_json"))
            profile = link.pop("parser_version")
            registered = endpoints.registered(readings, profile)
            # A masked owner may leave direction undetermined. Retain
            # the active location to ask about it, never as authority
            # to exclude money. The proof checks below remain mandatory.
            if (questions is not None and registered and sign.ENDS_BOOK in details
                    and link["disposition"] in ("imported", "duplicate")):
                questions[link["flow_id"]].append((link["source_id"], link["record_no"]))
            earlier_print = (compare_prints or "held" in flow) and endpoints.event_profile(readings, profile)
            # Use only the registered vocabulary that handles explicit denials. Replaying old readings, or
            # reading an original that left no linked observation, belongs to the versioned reader.
            role = details.get(sign.ROLE_FIELD)
            held = flow.get("held")
            if (held and registered and link["disposition"] == "non_transaction"
                    and _file(held) == _file(link) and link["record_no"] == held["record_no"]
                    and details.get(sign.ENDS_FIELD) == held["proof"] and flow["id"] == held["id"]):
                link.update(role=role, book=held["book"], reopened=True)
                links[flow["id"]].append(link)
                continue
            if (link["disposition"] not in ("imported", "duplicate")
                    or readings.get(sign.RECEIPT_KEY) not in {"amount-sign-reading-v31", "amount-sign-reading-v32", "amount-sign-reading-v33", "amount-sign-reading-v34", "amount-sign-reading-v35"}
                    or readings.get("table_structure") not in _ENDED_READINGS and not (registered or earlier_print)
                    or role not in (None, "reversal") or not endpoints.admitted(
                        flow, details, role == "reversal", intermediate=flow["id"] in intermediate)
                    or not import_validation.duplicate_digest_matches(details.get("flow_sha256"), flow, stated,
                                                                    respelled=link["disposition"] == "duplicate")):
                refused.add(flow["id"])
                continue
            if flow["id"] in intermediate:
                link["step_range"] = endpoints.printed_step(flow, details)
            elif compare_prints and table_time_formats.validate_source_time_evidence(details.get("source_time_evidence")):
                link["clock_cells"] = endpoints._clock_cells(details["source_time_evidence"])
            link.update(role=role, scope=details.get("occurrence_scope"), card=_object(details.get("own_card_beside")).get("card"),
                        post=_object(details.get(event_resolution.LEDGER_FIELD)).get("balance_kind") == "post_book")
            if sign.ENDS_BOOK in details or ("held" in flow or compare_prints and not registered) and flow["self_account"]:
                try:
                    if sign.ENDS_BOOK in details:
                        book = endpoints.read_book(details[sign.ENDS_BOOK]) if registered else None
                    else:
                        book = endpoints.previous_book(flow, details) if not registered else None
                except (TypeError, KeyError, ValueError, RecursionError):
                    book = None
                if (not book or not book.get("clear") or book["own"] != flow["self_account"]
                        or link["scope"] and book["bank"] and link["scope"] != book["bank"]
                        or link["card"] and book["card"] != link["card"]):
                    refused.add(flow["id"])
                    continue
                link["book"] = book
            links[flow["id"]].append(link)
    return {fid: sorted(rows, key=lambda row: (row["source_id"], row["record_no"]))
            for fid, rows in links.items() if fid not in refused}


def _printed_book(row, link):
    # A bare two-party statement may have no owner. Match only the
    # declarations it actually printed, both when locating a copy and
    # when verifying the pair. An empty book never supplies an owner.
    return link.get("book") or {**endpoints.NO_BOOK, "own": row["self_account"] or "", "bank": link["scope"] or "",
                                "card": link["card"] or "", "post": link["post"]}


def _scoped_match(payment, back, links, steps):
    """Every independent print must agree. A missing leg can only be the verified journal partner."""
    if "held" not in payment and set(map(_file, links.get(payment["id"], ()))) & set(map(_file, links.get(back["id"], ()))):
        return False
    checked = []
    for row in (payment, back, *steps):
        if row["id"] is None:
            checked.append(row["held"])
            continue
        copies = links.get(row["id"])
        if not copies or any((link["role"] == "reversal") != (row is back) for link in copies):
            return False
        books = [_printed_book(row, link) for link in copies]
        if any(book != books[0] for book in books[1:]):
            return False
        if "held" in row and (books[0] != row["held"]["book"]
                              or any(_file(link) == _file(row["held"]) and not link.get("reopened") for link in copies)):
            return False
        if any(link.get("step_range") != copies[0].get("step_range") for link in copies[1:]):
            return False
        checked.append(dict(row, book=books[0], step_range=copies[0].get("step_range")))
    return endpoints.compatible(checked[0], checked[1], checked[2:])


def _ended_match(payment, back, links, steps):
    """Check both parties, the clock and the evidence of every active print before asking the two-ended reader."""
    # A possible intervening row in the other time domain is a veto. Never
    # assign it an offset to prove an order or silently drop it from the sum.
    if any((step["trade_time_utc"] is None) != (payment["trade_time_utc"] is None) for step in steps):
        return False
    if "held" in payment or any(link.get("book") for row in (payment, back) for link in links.get(row["id"], ())):
        return _scoped_match(payment, back, links, steps)
    own = payment["self_account"]
    if (len(steps) > sign.RUN_ROWS or own != back["self_account"] or own and own not in payment["ends"]
            or payment["amount"] <= 0 or payment["currency"] not in KNOWN_CURRENCIES
            or (payment["trade_time_utc"] is None) != (back["trade_time_utc"] is None)
            or not payment["stamp"] or not back["stamp"] or payment["stamp"] >= back["stamp"]):
        return False
    if set(map(_file, links.get(payment["id"], ()))) & set(map(_file, links.get(back["id"], ()))):
        return False  # The file holding both already answered them.
    scopes, cards, balances = set(), set(), set()
    for flow in (payment, back, *steps):
        rows = links.get(flow["id"])
        if not rows or any((link["role"] == "reversal") != (flow is back) for link in rows):
            return False
        scopes.update(row["scope"] for row in rows if row["scope"])
        cards.update(row["card"] for row in rows if row["card"])
        if flow["balance"] is not None and any(row["post"] for row in rows):
            balances.add(flow["id"])
        if flow["trade_time_utc"] is None and flow["trade_time"].time() == time.min:
            return False
    if len(scopes) > 1 or len(cards) > 1:
        return False
    # A declared post-book balance can contradict a return. A display balance never supplies a missing link.
    if own and {payment["id"], back["id"]} <= balances:
        after, previous = payment["balance"], payment["stamp"]
        for step in steps:
            moment = step["trade_time_utc"] or step["trade_time"]
            if (step["id"] not in balances or not previous < moment < back["stamp"]
                    or (step["payer_account"], step["payee_account"]).count(own) != 1
                    or after + balance_chain._moves(step)[0] != step["balance"]):
                return False
            after, previous = step["balance"], moment
        if after - balance_chain._moves(payment)[0] != back["balance"]:
            return False
    for side, account in zip(("payer", "payee"), payment["ends"]):
        peer = "payer" if back["payer_account"] == account else "payee"
        for field in ("bank", "name"):
            one, other = payment[f"{side}_{field}"], back[f"{peer}_{field}"]
            if one and other and one != other:
                return False
    paired = sign.two_ended([sign.Ended(path="", row=flow["id"], ends=flow["ends"], amount=format(flow["amount"], ".2f"),
                                        negative=False, currency=flow["currency"], number=flow["trade_no"],
                                        time=flow["stamp"].isoformat(sep=" "), reversal=flow is back,
                                        original_number=flow["named"]) for flow in (payment, back)])
    return paired and paired["direction"].get(("", back["id"])) == ("pair", payment["id"])


def _prints_beside(case_id, rows, retries):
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
            if one in taken and other not in said and (one, other) not in retries:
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
_KEPT_OUT = f"""select r.source_id,r.record_no,r.disposition,r.reason_code,json_extract_string(r.details_json,'$.source_field_evidence') cells,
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
    return (at.date() <= back.date() and (any_day or (back.date() - at.date()).days <= sign.ADJACENT_DAYS)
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
    own = facts.get("account")
    return own if isinstance(own, str) and own else None, _shown_amount(row, facts), at and at.replace(tzinfo=None)


def _shown_amount(row, facts):
    """An unreadable row may still state its amount. An unknown amount rules out no competitor."""
    try:
        amount = None if row["blank"] or facts.get("amount") is None else abs(Decimal(str(facts["amount"])))
    except InvalidOperation:
        amount = None
    if amount is not None and not amount.is_finite():
        amount = None
    return amount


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
            basis, stamp = _posting_clock(row)
            books[own, row["currency"] or ""].append(_fact(
                **{key: row[key] for key in ("currency", "amount", "sign", "flag", "balance", "number", "held",
                                             "owed", "chain_balance", "sub", "counter_name", "original_number", "reason")},
                basis=basis, time=stamp, printed_time=row["time"], midnight=row["midnight"] and basis != "utc",
                ledger_pair=row["ledger_pair"],
                limited=row["limited"],
                counter=keys.get(row["counter"], row["counter"]), own=own, rows=[] if row["kept"] or _failed(row) else [(record, None)],
                sources={_file(row)}, told={_file(row)}, position=_position(row), record=record, reversal=row["role"] == "reversal" and not row["offset"], offset=row["offset"], reversed=row["reversed"],
                uncertain_word="；".join(filter(None, (row.get("uncertain") and "冲正",))),
                support=row.get("support"), opaque=row["opaque"] and not row.get("support"),
                doubt="asked" if row.get("support") and row["support"]["pending"] else None,
                partner=(row["source_id"], row.get("partner")), kept=row["role"] if row["kept"] else None, idle=_failed(row)))
    _part_copied_flags(books, copied)
    # Only another print can establish a missing unit. A mere opposite
    # posting in a known currency cannot supply it. Two unresolved
    # headings do not prove the same unit across separate statements.
    _name_currencies(books)
    for key in [book for book in books if not book[1]]:
        del books[key]
    # One ledger is money held or money owed whole: what the table of one file shows is so in the others.
    owing = {(keys.get(row["own"], row["own"]), row["currency"] or "") for row in (*kept, *alone) if row["owed"]}
    for book, facts in books.items():
        if book in owing or any(fact["owed"] for fact in facts):
            for fact in facts:
                fact["owed"] = True
    return books


def _clock_books(case_id, domains, unplaced):
    """A rival from another domain may veto an exclusion but never form a pair.

    An independently returned payment cannot also compete for a different
    return. Resolve ordinary claims before opening any held source positions.
    Reuse each result unless a proven claim actually removed a competitor.
    """
    if len(domains) <= 1:
        return [_pairs(group, case_id=case_id, unplaced=unplaced) for group in domains.values()]
    rivals = {basis: [f for key, rows in domains.items() if key != basis for f in rows
                      if not f["idle"] and not f["kept"] and not sign._says(f)] for basis in domains}

    def propose(group, other):
        # Maintain a separate page order, copy set and decision for this
        # offer. Original links are changed only once, after reconciliation.
        actions = []
        selection = _pairs([dict(f) for f in group], case_id=case_id, unplaced=unplaced,
                           other_clocks=other, deferred=actions)
        return selection, actions

    initial = {basis: propose(group, rivals[basis]) for basis, group in domains.items()}
    claims = {}
    for basis, group in domains.items():
        originals = {f["record"]: f for f in group}
        supports = {link: f for f in group for link in f["rows"]}
        for link, value in initial[basis][0].items():
            if value[0] != "reversed" or not value[1] or not value[4]:
                continue
            paid, back = supports.get(link), originals.get(value[2:4])
            if not paid or not back or paid["kept"] or (back["kept"] and not back.get("support")):
                continue
            # A number alone proves nothing. The complete pairing and
            # surviving registration must also identify this physical copy.
            if (sign._one_number(paid, back)
                    or back["original_number"] == paid["number"] and sign._serial(paid["number"])):
                claims[link] = basis, value
    selected = initial.copy()
    if claims:
        waiting = _undecided(case_id, set().union(*(value[4] for _, value in claims.values())))
        claims = {link: pair for link, pair in claims.items() if not pair[1][4] & waiting}
        for basis, group in domains.items():
            other = [f for f in rivals[basis] if not f["rows"] or not all(link in claims for link in f["rows"])]
            if len(other) != len(rivals[basis]):
                selected[basis] = propose(group, other)
        # A dependency on another tentative decision cannot remove a
        # competitor. Fall back to the unfiltered offers on any drift.
        if any(selected[basis][0].get(link) != value for link, (basis, value) in claims.items()):
            selected, claims = initial, {}
    for _, actions in selected.values():
        for publish in actions:
            publish()
    if any(selected[basis][0].get(link) != value for link, (basis, value) in claims.items()):
        # Abort the enclosing import transaction if its source positions
        # changed during reinstatement. Never publish a half-rebuilt case.
        raise ValueError("冲正所依据的原行已改变，未能核实其余候选。")
    return [result for result, _ in selected.values()]


def _mixed_clock_precision(case_id, books):
    """Narrow only from matching transaction cells on every active print.

    The stored day can be a bounded hour. A stored zero second need not
    mean the whole minute. Keep the original fact and its printed clock.
    """
    from . import table_time_formats, time_precision

    wanted = []
    keys = set()
    for group in books.values():
        if len({f["basis"] for f in group}) < 2:
            continue
        for fact in group:
            if not fact["time"] or not fact["time"].endswith(":00"):
                continue
            positions = {key for key, _ in fact["rows"]} or {fact["record"]}
            keys.update(positions)
            wanted.append((fact, positions))
    if not wanted:
        return
    records = {(r["source_id"], r["record_no"]): r for r in db.q_raw("""
        select r.source_id,r.record_no,json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
            json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited
        from import_records r join (select unnest(?::varchar[]) source_id,unnest(?::bigint[]) record_no) k
        using(source_id,record_no) where r.case_id=?""", [*zip(*keys), case_id])}

    def width(row, fact):
        raw = row.get("time_evidence")
        if row.get("time_evidence_limited") or not table_time_formats.validate_source_time_evidence(raw):
            return None
        if fact["midnight"] and fact["basis"] != "utc":
            return time_precision.bounded_hour(fact["time"], row)
        cells = time_precision.transaction_cells(json.loads(raw))
        if fact["basis"] == "utc":
            expected = datetime.fromisoformat(fact["time"]).isoformat(timespec="microseconds") + "Z"
            if {c["utc"] for c in cells} != {expected}:
                return None
        elif {c["wall_clock"] for c in cells if c["wall_clock"]} != {fact["time"]}:
            return None
        if time_precision.writes_seconds(row, stamp=fact["time"]):
            return "second"
        return None

    for fact, positions in wanted:
        widths = {width(records.get(key, {}), fact) for key in positions}
        if widths == {"second"}:
            fact["interval_seconds"] = True
        elif len(widths) == 1 and None not in widths:
            fact["interval_hour"] = widths.pop()


def _posting_clock(row):
    """Use only the retained instant or the matching transaction cell. Never zone a bare wall time."""
    if leg := row.get("support"):
        return transaction_time.basis(leg), transaction_time.text(transaction_time.clock(leg))
    from . import table_time_formats, time_precision
    raw = row["clocks"]
    if raw and not row["limited"] and table_time_formats.validate_source_time_evidence(raw):
        cells = time_precision.transaction_cells(json.loads(raw))
        matches = {cell.get("utc") for cell in cells if cell.get("wall_clock") == row["time"]}
        if len(matches) == 1 and (instant := matches.pop()):
            return "utc", transaction_time.text(transaction_time.parsed(instant).replace(tzinfo=None))
    return "unqualified", row["time"]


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
        if any(word["role"] == "reversal" for word in words):
            fact["precise"] = all(endpoints.precise(flows[first["flow_id"]], {
                "source_time_evidence": word["clocks"], "source_time_evidence_limited": word["limited"]})
                for word in words if word["role"] == "reversal")
    fact.update(rows=[((link["source_id"], link["record_no"]), link["flow_id"]) for link in rows],
                sources={_file(link) for link in rows}, own=own,
                told={_file(row) for row in words if row["role"] == "reversal" or row["offset"] or row["reversed"]},
                chain_balance=eligible[balanced["source_id"]] and not balanced["aside"], owed=any(link["owed"] for link in rows),
                reversal=any(row["role"] == "reversal" and not row["offset"] for row in words),
                reversed=any(row["reversed"] for row in words), offset=any(row["offset"] for row in words),
                proposed=any(row["proposed"] for row in words),
                adjusts=any(row.get("adjusts") for row in words),
                uncertain_word=(fact["said"] or "冲正") if any(row.get("uncertain") for row in words) else "",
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
    from .currency_twin_proof import open_spelling_sql

    # Use the same veto as open_currency_twins_sql. A denial, a metal or
    # another named unit cannot borrow a currency from a matching print.
    spellings = {unit for _, unit in books if unit and unit not in KNOWN_CURRENCIES}
    if not spellings:
        return
    eligible = {row["unit"] for row in db.q_raw(f"""
        select unit from (select unit,upper(trim(unit)) written from unnest(?::varchar[]) t(unit))
        where written<>'' and {open_spelling_sql('written')}""", [sorted(spellings)])}
    # The legacy "??" control is an already booked copy. It requires
    # an exact numbered print with both balances of a known pair,
    # and never supplies the unit of a held pair itself.
    unread = [key for key in books if key[1] in eligible or key[1] == "??"]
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
               if fact["basis"] == other["basis"] and (fact["kept"] or other["kept"]) and not fact["sources"] & other["sources"]]
        if fact["currency"] == "??":
            return {currency for currency, other in met if not fact["kept"] and fact["rows"] and other["kept"]
                    and not fact["midnight"] and not other["midnight"] and _printed_whole(fact, other)
                    and sign._serial(fact["number"]) and endpoints.whole(fact["number"])
                    and fact["counter"] == other["counter"] and endpoints.whole(fact["counter"])
                    and fact["sub"] == other["sub"] and fact["flag"] == other["flag"] and _alike(fact, other)}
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
            fact["borrowed"] = found != currency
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
    amount, stamp = flow["amount"], transaction_time.clock(flow)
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
    return _fact(currency=flow["currency"] or "", amount=format(abs(amount), ".2f"), sign=mark, flag=flag, status=status,
                 reason=reason, held=mark == "-" and flag is not None, time=stamp.isoformat(sep=" "), basis=transaction_time.basis(flow),
                 midnight=stamp.time().isoformat() == "00:00:00" and not flow["trade_time_utc"],
                 balance=None if flow["balance"] is None else format(flow["balance"], ".2f"), number=flow["trade_no"] or "",
                 counter=keys.get(account, account), counter_name=(name or "").strip(), sub=sign.subaccount(flow["card"]),
                 said=flow["summary"] or "", refund=sign.refund(flow["summary"] or ""), position=_position(link), record=(link["source_id"], link["record_no"]))


def _held_disputes(printed, copies, settled, other_clocks):
    """Test provisional local pairs against unspent external originals, before excluding any short print."""
    if not any(f.get("mate") and f["reversal"] for f in printed):
        return set(), {}
    ordered = [dict(f) for f in printed if id(f) not in copies]
    for row, fact in enumerate(ordered):
        fact["row"] = row
        if fact["kept"] == "reversed" and fact.get("opaque"):
            # A legacy "unknown" can be blank or pending. It can only
            # trigger an evidence question, never publish a posting.
            fact["doubt"] = "asked"
    positions = {f["record"]: f["row"] for f in ordered}
    held = [f for f in ordered if f["kept"]]
    free = [f for f in ordered if not f["kept"] and not f["idle"] and not sign._says(f)
            and not any(settled.get(link, (None, False))[1] for link in f["rows"])]
    if not free and not other_clocks:
        return set(), {}
    sign._by_subaccount(ordered)
    owing = {("", f["row"]) for f in ordered if f["owed"]}
    facts = [f for f in ordered if not f["idle"]]
    ledgers = sign._Ledgers(facts, {}, owing)
    taken = {("", f["row"]) for f in held}
    candidates = defaultdict(dict)
    for back in held:
        mate = back.get("mate")
        if (back["reversal"] and mate and not mate["reversal"] and mate["record"] in positions
                and mate["partner"] == back["record"]):
            candidates[frozenset(back["sources"])][("", back["row"])] = positions[mate["record"]]
    disputed, named = set(), {}
    for sources, pairs in candidates.items():
        # The original selector has already considered its own rows. An unrelated
        # file cannot reopen its historical answer by changing the case policy.
        external = [f for f in free if f["sources"] - sources]
        elsewhere = [f for f in other_clocks if f["sources"] - sources]
        if not external and not elsewhere:
            continue
        refused = sign._of_waiting([*held, *external], (), ledgers, pairs, taken,
                                   case_projection=True, other_clocks=elsewhere)
        for key in refused:
            back, paid = ordered[key[1]], ordered[pairs[key]]
            disputed.update((back["record"], paid["record"]))
            if not (back.get("support") and paid.get("support")):
                continue
            # Invalidating the old choice is not proof of a new one. Only
            # an unambiguous issued number can propose a replacement here.
            number = back["original_number"] or back["number"]
            if sign.placeholder_number(number):
                continue
            specific = [f for f in external if f["number"] == number and f["amount"] == back["amount"]
                        and (back["original_number"] or sign._one_number(f, back))]
            if len(specific) != 1 or len(_flows(specific[0])) != 1:
                continue
            available = [paid, back, *free]
            selected = sign._told_pairs(available, ledgers)
            if (selected.get(key) == specific[0]["row"] and not sign._of_waiting(
                    available, (), ledgers, selected, case_projection=True, other_clocks=elsewhere)):
                named[back["record"]] = specific[0]
    claims = Counter(item["record"] for item in named.values())
    return disputed, {key: item for key, item in named.items() if claims[item["record"]] == 1}


def _shared_claims(originals):
    """Each complete print contributes an edge, including prints that already share a live link."""
    partners = defaultdict(set)
    for leg in originals.values():
        other = originals.get(leg["partner"])
        if (leg["kept"] != "reversed" or not leg.get("ledger_pair") or not other
                or other["kept"] != "reversal" or not other["ledger_pair"] or other["partner"] != leg["record"]):
            continue
        paid, back = (row.get("same", row)["record"] for row in (leg, other))
        partners[paid].add(back)
        partners[back].add(paid)
    # Two prints of the same pair do not constitute another claim. A
    # fork in either direction reopens all original positions at the fork.
    # As many payments as returns among those so tied are all spent, whichever file ties which: nothing is left to dispute.
    spent, seen = set(), set()
    sides = {leg.get("same", leg)["record"]: leg["kept"] for leg in originals.values()}
    for start in partners:
        if start in seen:
            continue
        tied, next_ = {start}, [start]
        while next_:
            for other in partners[next_.pop()] - tied:
                tied.add(other)
                next_.append(other)
        seen |= tied
        if 2 * sum(sides.get(record) == "reversal" for record in tied) == len(tied):
            spent |= tied
    return {key: choices for key, choices in partners.items() if len(choices) > 1 and key not in spent}


def _discharge_shared(shared, printed, copies, prints, found, other_clocks):
    """A second, independently numbered return can free the original pair.

    Never choose by file order. Require two separate identified payments,
    a unique number for at least one return, and a complete one-to-one
    answer from the ordinary case rules, including the waiting test.
    """
    if not shared:
        return
    ordered = [dict(f) for f in printed if id(f) not in copies]
    by_amount, links = defaultdict(list), defaultdict(list)
    for row, fact in enumerate(ordered):
        fact["row"] = row
        by_amount[fact["amount"]].append(fact)
    for link, result in found.items():
        if result[0] == "cited_rival":
            links[link[1]].append(link)
    sign._by_subaccount(ordered)
    ledgers = sign._Ledgers([f for f in ordered if not f["idle"]], {},
                            {("", f["row"]) for f in ordered if f["owed"]})
    for back in ordered:
        key = back["record"]
        if not back["reversal"] or len(shared.get(key, ())) != 2:
            continue
        group = by_amount[back["amount"]]
        if any(f["idle"] or f["midnight"] or f["offset"] for f in group):
            continue
        paid = [f for f in group if f["record"] in shared[key]]
        returns = [f for f in group if f["reversal"]]
        if (len(paid) != 2 or len(returns) != len(paid) or len(group) != len(paid) + len(returns)
                or not all(sign._serial(f["number"]) and endpoints.whole(f["number"]) for f in group)
                or any(not r["kept"] and (not r.get("precise") or r["status"] != sign.DECIDED) for r in returns)
                or len({f["number"] for f in paid}) != 2 or len({f["number"] for f in returns}) != 2
                or any(f["kept"] and not f.get("support") for f in group)):
            continue
        ids = {f["row"]: prints[f["record"]] if f["kept"] else _flows(f) for f in group}
        if (any(len(values) != 1 for values in ids.values()) or len(set().union(*ids.values())) != len(group)
                or any(found.get(link, (None, False))[1] for f in group for link in f["rows"])):
            continue
        selected = sign._told_pairs(group, ledgers)
        if len(selected) != len(group) or sign._of_waiting(
                group, (), ledgers, selected, case_projection=True, other_clocks=other_clocks):
            continue
        matched = [(f, ordered[selected["", f["row"]]]) for f in returns]
        if (any(p["record"] not in shared[key] or p["time"] >= r["time"] or not sign._same_party(p, r)
                or ledgers.way(p) == ledgers.way(r) for r, p in matched)
                or not any(sign._one_number(p, r) and not r["original_number"] for r, p in matched)):
            continue
        for reversal, payment in matched:
            together = ids[reversal["row"]] | ids[payment["row"]]
            for fact, partner, role in ((reversal, payment, "reversal"), (payment, reversal, "reversed")):
                flow_id, = ids[fact["row"]]
                for link in links[flow_id] if fact["kept"] else fact["rows"]:
                    found[link] = (role, True, *partner["record"], together)


def _project_held(case_id, originals, disputed, prints, found):
    """A question belongs to a case revision. Only verified positions acquire permanent source links."""
    from . import source_ledger
    # Build the complete live index *before* allocating anything. An
    # unlinked receipt can sort before the source that already owns the ID.
    # Different written clocks or balances can prove one claim without
    # being interchangeable observations. Only offer exact held prints
    # for reuse. Ordinary links still need the writer's own proof check.
    ordinary = {key: set(ids) for key, ids in prints.items()}
    stored = defaultdict(set)
    for leg in originals.values():
        if (support := leg.get("support")) and support["id"] is not None:
            key = leg.get("same", leg)["record"]
            prints[key].add(support["id"])
            stored[key, endpoints.print_identity(support)].add(support["id"])
    for first in originals.values():
        other = originals.get(first["partner"])
        if (first["kept"] != "reversed" or not other or other["partner"] != first["record"]
                or other["kept"] != "reversal"):
            continue
        pair = first, other
        active = [leg.get("same", leg) for leg in pair]
        contested = any(leg["record"] in disputed for leg in active)
        anchored = all(leg.get("support") for leg in pair)
        if contested and anchored:
            copies = {leg["record"][1]: ordinary.get(main["record"], set())
                      | stored[main["record"], endpoints.print_identity(leg["support"])]
                      for leg, main in zip(pair, active)}
            source_ledger.reopen_held(case_id, [leg["support"] for leg in pair], copies)
        for leg, main in zip(pair, active):
            flow_id = leg["support"]["id"] if anchored else None
            if contested:
                role = "cited_rival" if flow_id is not None else "unproved_return"
                found[leg["record"], flow_id] = (role, False, *leg["partner"], set())
                if flow_id is not None:
                    prints[main["record"]].add(flow_id)
                    stored[main["record"], endpoints.print_identity(leg["support"])].add(flow_id)
            elif flow_id is not None:
                found[leg["record"], flow_id] = (leg["kept"], True, *leg["partner"], set())


def _named_originals(originals, named, prints, found):
    """Reassign a return only after both original positions have verified links. Preserve the old status question."""
    for key, candidate in named.items():
        back = originals[key]
        released = originals[back["partner"]]
        if (not all(f.get("support") and f["support"]["id"] is not None for f in (released, back))
                or len(prints[key]) != 1 or len(prints[released["record"]]) != 1):
            continue
        returned = back["support"]["id"]
        previous = released["support"]["id"]
        paired_ids = _flows(candidate) | {returned}
        if len(paired_ids) != 2 or previous in paired_ids:
            continue
        for link, value in list(found.items()):
            if value[0] != "cited_rival":
                continue
            if link[1] == returned:
                found[link] = ("reversal", True, *candidate["record"], paired_ids)
            elif link[1] == previous:
                if link[0] == released["record"] and released["support"]["pending"]:
                    found[link] = ("reopened_status", False, *key, set())
                else:
                    del found[link]
        for link in candidate["rows"]:
            found[link] = ("reversed", True, *key, paired_ids)


def _unplaced_rival(back, paid, rivals, ledgers):
    """An unreadable rival clock cannot give a date, an order or an exclusion."""
    if (not rivals or not back["reversal"] or paid["idle"] or sign._says(paid)
            or sign._one_number(paid, back) or ledgers.returned(paid, back)
            or back["original_number"] and back["original_number"] == paid["number"]):
        return False
    return any(r["amount"] == back["amount"] and sign._may_be_one(r, back)
               and (not r["sub"] or not back["sub"] or r["sub"] == back["sub"])
               and (sign._read(r, {}) != ledgers.way(back) or r["sign"] != back["sign"])
               for r in rivals)


def _borne_again(case_id, kept):
    """The held reversals that their number alone proved, where it stands on another posting of the case than the two of the
    pair (ruling of 2027-01-02): the number then names neither. A further print of one of the two is no other posting."""
    told = {(row["source_id"], row["record_no"]): row for row in kept if row.get("by_number") and not sign.placeholder_number(row["number"])}
    if not told:
        return set()

    def key(row, amount, at):
        return row["own"], f"{abs(amount):.2f}", str(at)[:19]
    numbers, standing = sorted({row["number"] for row in told.values()}), defaultdict(set)
    for row in db.q_raw("""select f.trade_no number,f.self_account own,f.amount,f.trade_time from flows f left join same_side_folds s
            on s.case_id=f.case_id and s.flow_id=f.id where f.case_id=? and s.flow_id is null
            and f.trade_no in (select unnest(?::varchar[])) and f.trade_time is not null""", [case_id, numbers]):
        standing[row["number"]].add(key(row, row["amount"], row["trade_time"]))
    partners = {(row["source_id"], row["record_no"]): row for row in kept}
    for row in kept:
        if row["number"] in numbers and row["time"] and row["amount"]:
            standing[row["number"]].add(key(row, Decimal(row["amount"]), row["time"]))
    again = set()
    for record, row in told.items():
        paid = partners.get((row["source_id"], row["partner"]))
        pair = [key(each, Decimal(each["amount"]), each["time"]) for each in (row, paid) if each and each["amount"]]
        if any(not any(one[:2] == other[:2] and _one_moment(*({"time": at[2], "midnight": at[2][11:] == "00:00:00"} for at in (one, other)))
                       for other in pair) for one in standing[row["number"]]):
            again.add(record)
    return again


def _tell_borne(case_id, books):
    """How many postings of the whole case bear the number of each row whose words leave a reversal open, or that names a party of its own (``borne_by``)."""
    asked = [fact for facts in books.values() for fact in facts if (fact.get("uncertain_word") or fact["offset"] or fact["reversal"] and sign._plain_party(fact)) and not sign.placeholder_number(fact["number"])]
    if not asked:
        return
    numbers = {fact["number"] for fact in asked}
    # The prints of one posting first (``_prints_of_held``): another file may write it to the minute, or without its balance.
    postings, seen = defaultdict(list), defaultdict(set)
    for book, facts in books.items():
        for fact in sorted((fact for fact in facts if fact["number"] in numbers and fact["time"] and not fact["idle"]),
                           key=lambda fact: (fact["midnight"], fact["time"][17:19] == "00", fact["time"], str(fact["record"]))):
            ids, known = _flows(fact), postings[fact["number"]]
            seen[fact["number"]] |= ids
            place = next((place for place in known if place["ids"] & ids or place["book"] == (book, fact["currency"], fact["amount"])
                          and not place["sources"] & fact["sources"] and all(_fits(row, fact) and _may_be_the_print(row, fact) for row in place["rows"])), None)
            if place is None:
                known.append(place := {"book": (book, fact["currency"], fact["amount"]), "sources": set(), "rows": [], "ids": set()})
            place["sources"] |= fact["sources"]
            place["rows"].append(fact)
            place["ids"] |= ids
    others = defaultdict(set)
    for row in db.q_raw("""select f.trade_no number,f.id,coalesce(s.kept_id,f.id) kept from flows f
            left join same_side_folds s on s.case_id=f.case_id and s.flow_id=f.id
            where f.case_id=? and f.trade_no in (select unnest(?::varchar[]))""", [case_id, sorted(numbers)]):
        if not {row["id"], row["kept"]} & seen[row["number"]]:
            others[row["number"]].add(row["kept"])
    for fact in asked:
        fact["borne_by"] = len(postings[fact["number"]]) + len(others[fact["number"]])


def _pairs(facts, *, case_id=None, unplaced=(), other_clocks=(), deferred=None):
    """{(record, its flow): (role, paired, partner's source, partner's record, flows of the pair)} of one book."""
    facts = sign.evidence_first(facts)
    separate = {frozenset((row["left_id"], row["right_id"])) for row in db.q_raw(
        "select left_id,right_id from same_side_group_pairs where case_id=? and judged='separate'", [case_id])} if case_id is not None else frozenset()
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
    # Establish copy identities first. An open competitor defeats the
    # local exclusion for the original and every print that borrowed it.
    originals_in_order = printed
    prints, matches, contested = defaultdict(set), [], set()
    for certain in (True, False):
        if not certain:
            # Every print of a held row shares its fate, however else that file writes it (ruling of 2027-01-02, fault 34).
            settled, contested = _prints_of_held(known, by_day, gone, separate)
            for posting, fact in settled:
                matches.append((posting, fact, True))
                prints[posting["record"]].update(_flows(fact))
            copies = gone.copy()
        for posting, files in known:
            for fact in by_day.get((posting["time"][:10], posting["amount"]), ()):
                if not certain and posting["record"] in asked:
                    break
                dated = posting["midnight"] or fact["midnight"]
                if id(fact) in gone or fact["sources"] & files or posting["time"] != fact["time"] and not dated:
                    continue
                # The number alone made the held row a return. A print with the same uncertain word says what that one says.
                hedged = posting.get("by_number") and (fact.get("uncertain_word") or fact["offset"])
                unworded = posting["reversal"] and not fact["reversal"] and not hedged
                if unworded:
                    if not _unworded(posting, originals.get(posting["partner"]), fact) or _certain_print(posting, fact) != certain:
                        continue
                elif not _alike(posting, {**fact, "reversal": posting["reversal"], "offset": posting["offset"]} if hedged else fact) or _same_posting(posting, fact) != certain:
                    continue
                if not certain:
                    asked |= {posting["record"], posting["partner"]}
                gone.add(id(fact))
                files |= fact["sources"]
                matches.append((posting, fact, certain))
                if certain:
                    prints[posting["record"]].update(_flows(fact))
    facts = [fact for fact in facts if id(fact) not in gone]
    if any((sign._says(fact) or fact["reversed"] or fact.get("uncertain_word") or fact.get("adjusts")) and not fact["kept"] for fact in facts):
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
        while paired:
            fresh = sign._of_waiting(facts, idle, ledgers, paired, {*answered, *never},
                                      case_projection=True, other_clocks=other_clocks)
            if unplaced:
                fresh.update(key for key, partner in paired.items()
                             if _unplaced_rival(printed[key[1]], printed[partner], unplaced, ledgers))
            if not fresh:
                break
            apart |= fresh
            unclear |= fresh
            doubts.clear()
            rivals.clear()
            paired = sign._told_pairs(facts, ledgers, apart, doubts, idle, rivals)
        paired.update(never)
        if idle:
            left = [fact for fact in idle if ("", fact["row"]) not in never]
            paired.update(sign._undone(facts, left, dict.fromkeys((*paired, *answered)), lambda fact: ("", fact["row"]) not in unclear, owing))
        # A pair that the files make only together has its prints like a held one: what another file writes of either half in fewer
        # words, or to the minute, leaves with it (ruling of 2027-01-02, fault 34).
        made = [fact for _, at in paired if not (fact := printed[at])["kept"] and not fact["idle"]
                and not _answered(fact, printed[paired["", at]]) and not printed[paired["", at]]["kept"]]
        unpaired = defaultdict(list)
        for fact in facts if made else ():
            if not fact["kept"] and ("", fact["row"]) not in paired:
                unpaired[fact["time"][:10], fact["amount"]].append(fact)
        copies_of, open_copies = _prints_of_held([(fact, set(fact["sources"])) for fact in sorted(made, key=lambda fact: not fact["reversal"])], unpaired, set(), separate) if unpaired else ((), set())
        of_row = defaultdict(list)
        for posting, fact in copies_of:
            of_row[posting["row"]].append(fact)
        for fact in made:
            if fact["record"] in open_copies and ("", fact["row"]) in paired:
                other = printed[paired.pop(("", fact["row"]))]
                del paired["", other["row"]]
                back, paid = (fact, other) if sign._says(fact) else (other, fact)
                doubts["", back["row"]] = paid["row"]
        for mark, value in sign._roles(printed, paired).items():
            fact, other = printed[mark[1]], printed[paired[mark]]
            # Two rows of one file were answered where that file was read.
            if not _answered(fact, other):
                alike = [fact, *of_row[fact["row"]]]
                together = set().union(*map(_flows, (*alike, other, *of_row[other["row"]])))
                for row in (row for one in alike for row in one["rows"]):
                    found[row] = (value["role"], True, *other["record"], together)
        spent = {fact["row"] for facts_of in of_row.values() for fact in facts_of}
        for mark, row in sign._named_beside(printed, paired, ledgers).items():
            # Counted, and asked about beside a reversal that took back a payment naming nobody.
            fact, other = printed[mark[1]], printed[row]
            if not fact["kept"] and mark[1] not in spent and not (_answered(fact, other) and _answered(printed[paired["", row]], other)):
                for record in fact["rows"]:
                    found.setdefault(record, ("possibly_reversed", False, *other["record"], _flows(fact)))
        for mark, row in rivals.items():
            # Counted, and asked about: its reversal took the nearest of several equal payments.
            fact, other = printed[mark[1]], printed[row]
            if mark not in paired and mark[1] not in spent and ("", row) in paired and not fact["kept"] and not (
                    _answered(fact, other) and _answered(printed[paired["", row]], other)):
                for record in fact["rows"]:
                    found.setdefault(record, ("equal_beside", False, *other["record"], _flows(fact)))
        here = set()
        for fact in facts:
            if fact.get("rivals") and ("", fact["row"]) in paired:
                # The nearest that still counts may be what came back, and the row its 冲正 repeats a print of it.
                # One whose currency another file named stands in that book, and is answered there.
                here = here or set(map(id, facts))
                free = [other for other in fact["rivals"] if id(other) in here and ("", other["row"]) not in paired and other["row"] not in spent and not other["kept"]]
                near = max(free, key=lambda other: (other["time"], other["row"])) if free else None
                for record in near["rows"] if near else ():
                    found.setdefault(record, ("possibly_reversed", False, *fact["record"], _flows(near)))
        for mark, row in doubts.items():
            # A 冲账 that only the party speaks against counts, and is asked about with the row it may take back.
            fact, other = printed[mark[1]], printed[row]
            if mark not in paired and mark[1] not in spent and not fact["kept"] and not _answered(fact, other):
                role = "other_purpose" if fact["reversal"] and sign.other_purpose(fact, other) else "reversal"
                for row in fact["rows"]:
                    found[row] = (role, False, *other["record"], _flows(fact) | _flows(other))
        for (_, at), row, _ in sign.reversal_questions(facts, paired, ledgers, check_steps=True, idle=idle):
            # Asked as in one file (2027-01-02). A row that has no equal payment in the whole case bears its own file's question.
            if row is None:
                continue
            fact, other = printed[at], printed[row]
            if not fact["kept"] and not other["kept"] and ("", row) not in paired and not _answered(fact, other):
                for record in fact["rows"]:
                    found.setdefault(record, ("mentioned", False, *other["record"], _flows(fact) | _flows(other)))
    # Only an unspent payment can dispute the held pair. No local proof
    # propagates to another document before this check has finished.
    if originals:
        disputed, named = _held_disputes(originals_in_order, copies, found, other_clocks)
        for fact in originals.values():
            if fact.get("borne_again") or fact["record"] in contested:
                disputed.update((fact["record"], fact["partner"]))
        shared = _shared_claims(originals)
        for key, choices in shared.items():
            disputed.add(key)
            disputed.update(choices)
        # Only a one-to-one answer may move a return to a different
        # payment. The first copy's partner cannot speak for all prints.
        named = {key: value for key, value in named.items() if key not in shared and originals[key]["partner"] not in shared}
        for posting, fact, certain in matches:
            for row in fact["rows"]:
                if posting["record"] in disputed:
                    found[row] = ("cited_rival", False, *posting["record"], set())
                else:
                    partner = posting["partner"] if certain else posting["record"]
                    found[row] = (posting["kept"], certain, *partner, _flows(fact))
        # An active copy can already be covered by a numbered pair. Its
        # counterpart is evidence in the preliminary check, but only the
        # final decision may create links or assign a different return.
        def publish():
            _project_held(case_id, originals, disputed, prints, found)
            _named_originals(originals, named, prints, found)
            _discharge_shared(shared, originals_in_order, copies, prints, found, other_clocks)

        if deferred is None:
            publish()
        else:
            deferred.append(publish)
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


def _one_moment(first, second):
    """Whether two rows were printed of one moment as far as both print it: a day, a minute or a second."""
    one, other = first["time"], second["time"]
    return (one == other or one[:10] == other[:10] and (first["midnight"] or second["midnight"])
            or one[:16] == other[:16] and "00" in (one[17:19], other[17:19]))


def _standing(fact):
    """The balance a row prints; a 0 is no evidence of one."""
    return fact["balance"] if fact["balance"] and Decimal(fact["balance"]) else None


def _fits(one, other):
    """Whether two rows of two files may be prints of one posting, by book, way, moment and balance alone."""
    balances = _standing(one), _standing(other)
    return (_one_moment(one, other) and (None in balances or balances[0] == balances[1]) and (not one["sub"] or not other["sub"] or one["sub"] == other["sub"])
            and (sign._read(one, {}) == sign._read(other, {}) or one["reversal"] and other["reversal"]))


def _likeness(one, other):
    """How much of what two prints say is the same."""
    return ((one["reversal"] or one["offset"]) == (other["reversal"] or other["offset"]), bool(one["number"]) and one["number"] == other["number"],
            one["time"] == other["time"], (one.get("said") or "") == (other.get("said") or ""))


def _speaks_against(one, other):
    """Whether two rows bear two numbers a bank issued or name two parties."""
    return (bool(one["number"] and other["number"] and one["number"] != other["number"]
                 and sign.issued_alone(one["number"]) and sign.issued_alone(other["number"])
                 and not sign.placeholder_number(one["number"]) and not sign.placeholder_number(other["number"]))
            or not sign._one_party(one, other))


def _may_be_the_print(one, other):
    """Whether a day or a minute leaves it open that two rows are one posting: money paid, returned and paid again on one
    day leaves the same amount and even the same balance twice. Two issued numbers or two parties then stay two postings
    (ruling of 2027-01-02). What two files print alike in every field is one posting, as everywhere in a case."""
    second = one["time"] == other["time"] and not one["midnight"] and not other["midnight"] and one["time"][17:19] != "00"
    return second or not _speaks_against(one, other)


def _prints_of_held(known, by_day, gone, separate=frozenset()):
    """([(held row, its print)], the held rows that a row of another file leaves open): the prints that other files give of the
    rows one file holds as the halves of a pair (ruling of 2027-01-02). Of one book, amount, way and moment, a row is a print
    where the balance is one, whatever else differs; without a balance, where its file holds no more such rows than the file
    of the pair: each of those is then one of these, and a longer file adds only what it has more. Two issued numbers or two
    parties in one second say neither, and the whole pair is asked. Rows of one file are never prints of each other, nor are
    two that the user called two payments (``separate``)."""
    found, contested, rows = [], set(), defaultdict(list)
    for posting, files in known:
        rows[posting["time"][:10], posting["amount"]].append((posting, files))
    for proved in (True, False):
        for posting, files in known:
            place = posting["time"][:10], posting["amount"]
            others = [fact for fact in by_day.get(place, ()) if id(fact) not in gone and not fact["sources"] & files and _fits(posting, fact)
                      and _may_be_the_print(posting, fact)
                      and not (separate and any(frozenset((one, other)) in separate for one in _flows(posting) for other in _flows(fact)))]
            for name in sorted({name for fact in others for name in fact["sources"]}):
                there = [fact for fact in others if name in fact["sources"] and id(fact) not in gone and not fact["sources"] & files]
                if proved:
                    there = [fact for fact in there if _standing(fact) and _standing(posting)]
                else:
                    # A currency nobody can read is no sameness: without a balance the number has to say that the two are one.
                    there = [fact for fact in there if not fact.get("borrowed") and not posting.get("borrowed") or fact["number"] and fact["number"] == posting["number"]]
                    # What the file of the pair prints that is no print of this other file yet.
                    here = [row for row, covered in rows[place] if covered & files and name not in covered and any(_fits(row, fact) for fact in there)]
                    here += [fact for fact in by_day.get(place, ()) if id(fact) not in gone and fact["sources"] & files and name not in fact["sources"]
                             and any(_fits(fact, other) for other in there)]
                    if len(there) > len(here):
                        # A longer file: only a row that says the same is the print.
                        there = [fact for fact in there if any(_likeness(posting, fact)[1::2])]
                    against = [fact for fact in there if _speaks_against(posting, fact)]
                    there = [fact for fact in there if not _speaks_against(posting, fact)
                             and not any(_likeness(row, fact) > _likeness(posting, fact) for row in here if row is not posting and not _speaks_against(row, fact))]
                    if not there:
                        if any(fact["time"] == posting["time"] and not fact["midnight"]
                               and all(row is posting or _speaks_against(row, fact) for row in here) for fact in against):
                            contested.add(posting["record"])
                        continue
                if there:
                    fact = max(there, key=lambda fact: (_likeness(posting, fact), -fact["row"]))
                    gone.add(id(fact))
                    files |= fact["sources"]
                    found.append((posting, fact))
    return found, contested


def _unworded(reversal, original, fact):
    """Whether a row that does not say 冲正 may be this reversal, printed by a file without its wording: nothing both
    write differs, and it moves the money back the way the original moved it."""
    return (_certain_print(reversal, fact) or original is not None and sign._read(original, {}) != sign._read(fact, {})
            and sign._one_party(reversal, fact)) and all(
        not reversal[key] or not fact[key] or reversal[key] == fact[key] for key in ("number", "balance", "sub"))


def _printed_whole(reversal, fact):
    """Whether two rows write one moment, number and balance after it: no less says that they are one where the wording
    is missing or the other party is written differently."""
    return bool(reversal["time"] == fact["time"] and reversal["number"] and reversal["number"] == fact["number"]
                and not sign.placeholder_number(reversal["number"])
                and None not in (reversal["balance"], fact["balance"]) and reversal["balance"] == fact["balance"])


def _certain_print(reversal, fact):
    """Whether a row without the wording is this reversal: one moment, number and balance, or, where a number is missing
    (a column that runs 1, 2, 3 with its rows is none), one second, balance, direction and account of the other party."""
    return _printed_whole(reversal, fact) or bool(
        reversal["time"] == fact["time"] and not reversal["midnight"] and not fact["midnight"]
        and None not in (reversal["balance"], fact["balance"]) and Decimal(reversal["balance"]) and reversal["balance"] == fact["balance"]
        and not (reversal["number"] and fact["number"]) and reversal["counter"] == fact["counter"]
        and sign._read(reversal, {}) == sign._read(fact, {}))


def _same_member_row(left, right):
    return all(left[key] == right[key] for key in ("member_path", "member_sha256", "position", "proof"))


def _same_posting(first, second):
    # A second registration of exactly this physical row and proof adds
    # support even when neither print gives a number or balance.
    if first.get("support") and second.get("support") and _same_member_row(first["support"], second["support"]):
        return True
    # A balance written 0 is no evidence of one.
    return bool(first["balance"] and Decimal(first["balance"]) and first["balance"] == second["balance"]
                or first["number"] and first["number"] == second["number"] and not sign.placeholder_number(first["number"]))


def _once(postings):
    """The kept-out postings, one of each that several files print, and the others."""
    # A blank must not connect two contradictory balances through the
    # first print encountered. Inspect the whole numbered set up front.
    balances = defaultdict(set)
    for posting in postings:
        support = posting.get("support")
        if support and support["print_key"] and support["balance"] is not None:
            balances[support["print_key"]].add(support["balance"])
    conflicts = {key for key, values in balances.items() if len(values) > 1}
    kept, doubles, by_clock = [], [], defaultdict(list)
    for posting in postings:
        met = by_clock[posting["time"], posting["amount"], posting["kept"]]
        same = next((other for other in met if not other["sources"] & posting["sources"]
                     and _alike(other, posting) and _same_posting(other, posting)
                     and _compatible_held(other, posting, conflicts)), None)
        if same is None:
            kept.append(posting)
            met.append(posting)
        else:
            # A preview of the claims must not widen the original set
            # of sources consulted by the final matching pass.
            same["sources"] = same["sources"] | posting["sources"]
            posting["same"] = same
            doubles.append(posting)
    # Two files that hold the same pair and write one field of it differently hold one posting (``_prints_of_held``).
    places = defaultdict(list)
    for posting in kept:
        places[posting["time"][:10], posting["amount"], posting["kept"]].append(posting)
    for proved in (True, False):
        for met in places.values():
            for at, posting in enumerate(met):
                if "same" in posting:
                    continue
                fitting = [other for other in met[:at] if "same" not in other and not other["sources"] & posting["sources"] and _fits(other, posting)
                           and (_standing(other) and _standing(posting) and _may_be_the_print(other, posting) if proved else not _speaks_against(other, posting))]
                if not fitting:
                    continue
                if not proved:
                    here = sum(other["sources"] & posting["sources"] != set() for other in met if "same" not in other)
                    fitting = [other for other in fitting if here == sum(row["sources"] & other["sources"] != set() for row in met if "same" not in row)]
                    if not fitting:
                        continue
                same = max(fitting, key=lambda other: _likeness(other, posting))
                same["sources"] = same["sources"] | posting["sources"]
                posting["same"] = same
                doubles.append(posting)
    for posting in doubles:
        while "same" in posting["same"]:
            posting["same"] = posting["same"]["same"]
    return [posting for posting in kept if "same" not in posting], doubles


def _compatible_held(first, second, conflicts):
    """Compare complete live readings before allowing one claim to have two source positions."""
    left, right = first.get("support"), second.get("support")
    if not left or not right:
        # Preserve historical questions without lending a different
        # clock spelling to an unverified journal.
        return first["printed_time"] == second["printed_time"]
    if _same_member_row(left, right):
        return True
    key = left["print_key"]
    return key is not None and key == right["print_key"] and key not in conflicts


def _undecided(case_id, flows, prints=None, retries=None, pairs=()):
    """Which of these flows, and the flows they are asked with, may still be one payment with a flow of another file."""
    ids = sorted(flows)
    asked = [(row["left_id"], row["right_id"]) for row in db.q_raw("""select left_id,right_id from same_side_group_pairs
        where case_id=? and judged is null and (left_id in (select unnest(?::bigint[])) or right_id in (select unnest(?::bigint[])))""",
        [case_id, ids, ids])] if ids else []
    if pairs and asked:
        # The flows of one pair, its prints among them, leave together, and no payment is one with a return that takes another back:
        # what is asked of two such is answered. Not where the return writes more than the bank's word for it (冲正后重发, 冲销借款) or a 冲账:
        # such words stand on a second payment too, and both count until the question is answered.
        together, roles = defaultdict(set), defaultdict(set)
        for number, (role, flow_id, pair) in enumerate(pairs):
            roles[flow_id].add(role)
            for member in pair:
                together[member].add(number)
        across = [pair for pair in asked if ("reversal" in roles[pair[0]]) != ("reversal" in roles[pair[1]])]
        backs = sorted({flow_id for pair in across for flow_id in pair if "reversal" in roles[flow_id]})
        from .near_times import returns_alone
        loose = {*backs} - returns_alone(case_id, {row["id"]: row["summary"] for row in db.q_raw(
            "select id,summary from flows where case_id=? and id in (select unnest(?::bigint[]))", [case_id, backs])}) if backs else set()
        answered = {pair for pair in across if loose.isdisjoint(pair)}
        asked = [pair for pair in asked if pair not in answered and (pair in across or not together[pair[0]] & together[pair[1]])]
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
    apart = [(left, right) for left, right in asked if not sources[left] & sources[right]]
    if not prints:
        return {flow_id for pair in apart for flow_id in pair}
    # A linked payment can also stand, unlinked, before its return in the
    # very statement that shows the later debit. Recheck that occurrence
    # instead of relying on a shared number, or the later clock alone.
    candidates = [(one, other) for a, b in apart for one, other in ((a, b), (b, a))
                  if one in prints and prints[one][0]["printed_in"] & sources[other]]
    if candidates:
        rows = {row["id"]: row for row in db.q_raw(f"""select {_ENDED_COLUMNS}
                from {db.case_source_flows(case_id)} where id in (select unnest(?::bigint[]))""",
                [sorted({other for _, other in candidates})])}
        linked = _ended_links(case_id, rows)
        for one, other in candidates:
            paid, back = prints[one]
            if any(_file(link) in paid["printed_in"] and not link["role"] and link.get("book")
                   and endpoints.retry(paid, back, rows[other], link["book"]) for link in linked.get(other, ())):
                retries.add((one, other))
    return {flow_id for pair in apart if pair not in retries and pair[::-1] not in retries for flow_id in pair}


def _name(case_id, row):
    """The file a row stands in, as its reader knows it: of an upload of several tables, which one."""
    # The partner of a repeated two-ended print is a physical row in the
    # member, including when this ZIP happens to hold just the one table.
    show_member = row.get("endpoints") and (row["filename"] or "").lower().endswith(".zip")
    if not show_member and row["filename"] != DIRECTORY_ORIGINAL and db.q_raw("select count(distinct member_path) n from import_records where case_id=? and source_id=?",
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
                contains(details_json,'{sign.RETURNED_PARTY}') otherwise,contains(details_json,'"{sign.ENDS_FIELD}"') endpoints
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
    if row["role"] == "reopened_status":
        return "冲正对应另一笔有相同编号的交易。本行的交易状态仍待核对，照常计入。"
    if row["role"] == "unproved_return":
        return "本案另有可能对应同一冲正的记录，原行依据不足，请回查原件。"
    if row["role"] == "cited_receipt":
        return "另一账簿在相同时刻写明了同一作用域的事件参考号，冲正关系待核对，本行照常计入。"
    if row["role"] == "cited_rival":
        return "本案另有可能对应同一冲正的记录，原配对依据不足，原行分别计入，待核对。"
    if row["paired"] and row["reason_code"] == "failed_transaction":
        return (f"本行冲正的是{file}第 {row['source_row']} 行，那一行写明没有成功或已冲正，钱没有动（跨文件核对）；"
                "本行保留原行，不计入统计和画布。")
    if row["paired"] and row["beside"] and row["otherwise"]:
        return (f"本行与同一份文件第 {row['source_row']} 行是同一对冲正：两行写的对方不同，但余额正好退回付款之前；"
                "两条都保留原行，不计入统计和画布。")
    if row["paired"] and row["beside"] and row["endpoints"]:
        return (f"本行与{file}第 {row['source_row']} 行是同一对冲正，完整编号、收付双方及原行相符。"
                "两条都保留原行，不计入统计和画布。")
    if row["paired"] and row["beside"] and row["reason_code"] == sign.PAIRED:
        return f"本行与同一份文件第 {row['source_row']} 行的冲正配对仍成立，两条都保留原行，不计入统计和画布。"
    if row["paired"] and row["beside"]:
        return (f"本行与同一份文件第 {row['source_row']} 行是同一对冲正：摘要写明的编号在本案流水里都对不上，"
                "按余额只有那一行对得上；两条都保留原行，不计入统计和画布。")
    if row["paired"]:
        return (f"本行与{file}第 {row['source_row']} 行是同一对冲正（跨文件配对），"
                "两条都保留原行，不计入统计和画布。")
    if row["role"] == "possibly_reversed":
        return sign.NAMED_BESIDE.format(f"{file}第 {row['source_row']} 行") + "；本行照常计入，待判定。"
    if row["role"] == "other_purpose":
        return f"本行可能冲正{file}第 {row['source_row']} 行：{sign.OTHER_PURPOSE}；两行照常计入，待判定。"
    if row["role"] == "mentioned":
        return f"本行的文字可能提到冲正或另一次收付，不能确定是否冲回{file}第 {row['source_row']} 行；两行照常计入，待判定。"
    if row["role"] == "equal_beside":
        return sign.EQUAL_BESIDE.format(f"{file}第 {row['source_row']} 行") + "；本行照常计入，待判定。"
    if row["role"] == "print_beside":
        return (f"本行与{file}第 {row['source_row']} 行只有本方号码不同，那一行已随冲正退出统计；"
                "两行是不是同一笔还没认定，本行照常计入，待判定。")
    if not row["reason_code"] or row["reason_code"] not in (sign.PAIRED, "matched_cancellation"):
        return f"本行可能冲正{file}第 {row['source_row']} 行：{sign.OFFSET_PARTY}；本行照常计入，待判定。"
    return (f"{file}第 {row['source_row']} 行与本行时间对得上、金额相同，在那份文件里已配成一对冲正；"
            "时间、余额和流水号还不足以证明是同一笔，本行照常计入，待判定。")
