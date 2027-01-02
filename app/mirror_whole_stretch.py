"""Transfers of which one row names the other's book and around which the balances of both books close (``both_books``, v99, v102).

A's book writes "to B, 300", B's book received 300 within two minutes. If neither book lacks a row around that moment, B's
receipt of A's payment stands in B's book there; if only one receipt of 300 stands there, it is that one, whatever it writes of
its other end: A, nobody, or a number the case does not know. The same the other way round.

What must hold:

- One row names the other book by its account, by a card that book alone prints (``mirror_named._cards``), or by a number that
  other transfers prove to be that book's (``number_proof``). The other names no
  third party the case knows, by number or as the holder of another book, nor a number that as many transfers as prove one
  show to be a third book's, were it not for this pair (``number_proof.Case.backed``). Both write a time, at most TOLERANCE apart, and the
  receipt is not booked before its payment (``mirror_pairs.posting_order``), unless the clock of the book that received is
  shown to be late against the other's (``_late_clock``).
- The book that is named holds no second row of that amount and way within REACH, unless it names another book and is joined
  there. The book that names holds no second one within REACH that names the other book.
- Both books chain by their balances from the nearest row before the stretch to the nearest after it, the stretch reaching REACH
  before the earlier and after the later of the two (``_closed``). A blank balance, a row that failed or could not be read, and
  a way told by the balances themselves prove nothing.
- The payment did not come back (``_returned``): no equal receipt of the payer's book after it says so, by its words within
  RETURNED or by this payment's number. Where only the payment names the other book, none of its day or the next stands there
  either that names nobody else the case knows, unless the other book paid as much out meanwhile: the payment may have failed,
  and the receipt beside it be a stranger's. Both books look whole then.
- No row further off is the better partner (``_better``): one of either book that names the other book, by the end of the next day,
  and has no other half of its own.
- No one clock that is off by a fixed time reads the two and their neighbours otherwise (``_off_clock``).
- What the second row writes as a name is not plainly another person's than the first book's holder (``_named_apart``). Where it is a
  firm's and he a person, or the other way round, no other row of its book, by the end of the next day, writes his name or none. The name of
  the holder of another book speaks against the pair only where the first book's holder is known; where it is not, an equal open row
  of that other book holds the pair back.
- No open row of a third book may be the other half of either, and each has this one partner.

It runs after every rule that reads an end by what the two rows say, on records none decided, and only adds pairs. A row joined
by it frees those that waited for it alone, until nothing changes: the result does not depend on the order. The ends are
read anew with each rebuild.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import timedelta

from . import (account_identity, account_keys, balance_chain, db, foreground, ledger_navigation, mirror_cards, mirror_named, mirror_pairs, mirror_same_number, number_proof,
               reversal_spelling, scoped_flows, table_amount_sign)

RULE = "both_books"
REACH = timedelta(minutes=10)
# A return that does not write the number of its payment is looked for so long after it.
RETURNED = mirror_named.REACH
_REACH_SQL = f"interval {int(REACH.total_seconds())} second"
_OFF_SQL = f"interval {int(mirror_pairs.WHOLE_REACH.total_seconds())} second"
# Rows read beyond the nearest one on each side: outer rows of one second that come back to where they began are passed over.
_BEYOND = 8
# So many pairs are looked at together.
_PART = 2000
# A receipt written so many seconds before its payment is late by a clock, where as many such pairs of the two books on as many days
# stand as far apart, give or take the spread.
LATE, LATE_PAIRS, LATE_SPREAD = 11, 3, 20


def folds(case_id, links, classes, peers, apart, withheld=frozenset(), written=None, proved=None, backed=None, census=None):
    """([(payment, receipt)], {(record, role): (account, basis)} of the ends they are read by), as mirror_named.folds takes and
    gives them. ``proved``: {number: the book other transfers prove it to be} (number_proof);
    ``backed``: {number: the books as many transfers speak for, though others speak against them}."""
    census = Counter() if census is None else census
    cards = {**(proved or {}), **mirror_named._cards(links)}
    met = _met(case_id, links, classes, peers, cards)
    if not met:
        return [], {}
    done = {classes.rep(flow_id) for flow_id, peer in peers.items() if peer is not None}
    pairs = _records(case_id, links, classes, met, apart, withheld, census, backed or {})
    looked_at = {flow_id for key in pairs for flow_id in key}
    for key, (always, unless) in _beside(case_id, links, classes, [pair for pair in pairs.values()], cards).items():
        if always or unless - done - looked_at:
            # No pair of this rule can take these rows out of the way.
            census["second row" if always else "other row"] += 1
            del pairs[key]
        else:
            pairs[key]["unless"] = unless - done
    partners = defaultdict(set)
    for one in met:
        ids = one["namer"], one["silent"]
        for flow_id, other in (ids, ids[::-1]):
            partners[flow_id].add(other)
    closed = _closed(case_id, classes, [pair["rows"] for pair in pairs.values()], withheld)
    kept, whole_ones = {}, {}
    for (key, pair), whole in zip(pairs.items(), closed):
        if not whole:
            census["balances"] += 1
            continue
        pair["unless"] = pair["unless"] | set().union(*(partners[flow_id] - set(key) for flow_id in key))
        whole_ones[key] = pair
    for key in _returned(case_id, links, classes, whole_ones, cards, done):
        census["returned"] += 1
        del whole_ones[key]
    for key in _better(case_id, links, classes, whole_ones, cards, done, partners):
        census["better partner"] += 1
        del whole_ones[key]
    # Pairs that stand the wrong way round are no partner yet to those that do not.
    ordinary = {key: pair for key, pair in whole_ones.items() if not pair["late"]}
    for key in {*_off_clock(case_id, links, classes, ordinary, cards, done), *(
            _off_clock(case_id, links, classes, whole_ones, cards, done) if len(ordinary) < len(whole_ones) else ())}:
        census["clock off"] += 1
        del whole_ones[key]
    for key, pair in whole_ones.items():
        kept[frozenset(key)] = pair if frozenset(key) not in kept or len(pair["unless"]) < len(kept[frozenset(key)]["unless"]) else kept[frozenset(key)]
    found, free, late = [], done, {key for key, pair in kept.items() if pair["late"]}
    while True:
        while ready := [key for key, pair in kept.items() if pair["unless"] <= free and key not in late]:
            found += [kept.pop(key) for key in sorted(ready, key=sorted)]
            free = free | set().union(*ready)
        # Once only, when all else is joined: what a late clock joins speaks for no further pair.
        if not late:
            break
        shown = _late_clock(case_id, classes, peers, found, [kept[key] for key in late if kept[key]["unless"] <= free])
        census["order"] += len(late - shown)
        kept, late = {key: pair for key, pair in kept.items() if key not in late - shown}, set()
    census["other row"] += len(kept)
    census["folded"] += len(found)
    return [pair["rows"] for pair in found], _ends(found, written or {}, proved or {})


def _ahead(payer, payee):
    """How many seconds the receipt is written before its payment."""
    return int((mirror_pairs._clock(payer) - mirror_pairs._clock(payee)).total_seconds())


def _late_clock(case_id, classes, peers, found, late):
    """The keys of those of ``late``, whose receipts are written before their payments, where the clock of the one book is shown to be late
    against the other's: LATE_PAIRS such pairs of the two books, this way, on as many days, and every pair of theirs this way from the first
    of these days to the last, whatever rule joined it (``found``, ``peers``), as far apart but for LATE_SPREAD seconds. Two rows that only
    chance brings together do not keep their distance, and a clock that is right for one transfer is not late for the next."""
    couple = lambda payer, payee: tuple(classes.one_book.get(row["self_account"], row["self_account"]) for row in (payer, payee))
    couples = defaultdict(list)
    for pair in late:
        couples[couple(*pair["rows"])].append(pair)
    joined = defaultdict(list)
    for rows in (*(pair["rows"] for pair in found), *_joined(case_id, classes, peers, couples)):
        if (books := couple(*rows)) in couples:
            joined[books].append((_ahead(*rows), mirror_pairs._clock(rows[0]).date()))
    shown = set()
    for books, pairs in couples.items():
        said = [(_ahead(*pair["rows"]), mirror_pairs._clock(pair["rows"][0]).date()) for pair in pairs] + [one for one in joined[books] if one[0] >= LATE]
        days = {day for _, day in said}
        apart = [ahead for ahead, _ in said] + [ahead for ahead, day in joined[books] if min(days) <= day <= max(days)]
        if max(apart) - min(apart) <= LATE_SPREAD and len(days) >= LATE_PAIRS:
            shown |= {frozenset((pair["namer"], pair["silent"])) for pair in pairs}
    return shown


def _joined(case_id, classes, peers, couples):
    """[(payment, receipt)] of the pairs the rules before this one joined (``peers``) between two books of ``couples``, written to the time
    of day and within TOLERANCE: a transfer that took longer says nothing of the clocks."""
    books = set().union(*couples)
    if not books:
        return []
    accounts = books | {account for account, book in classes.one_book.items() if book in books}
    rows = {row["id"]: row for row in db.q_raw("""select f.id,f.self_account,f.payer_account=f.self_account paying,f.trade_time,f.trade_time_utc
        from ledger_key_flows f join (select unnest(?::bigint[]) id) p on p.id=f.id where f.case_id=? and f.self_account in (select unnest(?::varchar[]))""",
        [sorted(one for one, other in peers.items() if other is not None), case_id, sorted(accounts)])}
    pairs = [(row, rows[peers[flow_id]]) for flow_id, row in rows.items() if row["paying"] and peers[flow_id] in rows]
    return [(payer, payee) for payer, payee in pairs if (payer["trade_time_utc"] is None) == (payee["trade_time_utc"] is None)
            and all(mirror_pairs._clock(row).time() != mirror_pairs.time.min for row in (payer, payee))
            and abs(_ahead(payer, payee)) <= mirror_pairs.TOLERANCE.total_seconds()]


def _placed(links, classes, cards):
    """(SQL, its parameters): every counted row, under the first number of its book and of the book it names."""
    first, tied = classes.one_book, links.pairs()
    return f"""head as (select unnest(?::varchar[]) number,unnest(?::varchar[]) book),
            copies as (select unnest(?::bigint[]) id),
            carded as (select unnest(?::varchar[]) card,unnest(?::varchar[]) book),
            tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) book),
            placed as materialized (select m.id,coalesce(h.book,m.own) book,coalesce(g.book,k.book,m.other,'') far,coalesce(m.number,'') number,
                    k.card,m.inside,m.sure,m.paying,m.amount,m.currency,m.clock,m.bare
                from moves m left join head h on h.number=m.own left join head g on g.number=m.other
                    left join carded k on k.card=m.number and m.other not in (select own from moves)
                where m.id not in (select id from copies)),
            books as (select distinct book from placed)""", [
        list(first), list(first.values()), sorted(flow_id for flow_id, kept in classes.kept.items() if flow_id != kept),
        list(cards), [first.get(book, book) for book in cards.values()],
        [card for card, _ in tied], [first.get(account, account) for _, account in tied]]


def _met(case_id, links, classes, peers, cards):
    """[{namer, silent, number, card, back}]: an open row that names a book here and an open row of that book, the other way within
    TOLERANCE, that names the first one's book back (``back``), nobody, or a whole number nothing explains."""
    placed, params = _placed(links, classes, cards)
    # In pieces of the tolerance, so that no two rows far apart in time are ever put side by side.
    piece = f"cast(floor(epoch({{}})/{int(mirror_pairs.TOLERANCE.total_seconds())}) as bigint)"
    # A second row of its book that says nothing else of its other end, this near, settles already that a row joins nothing (_beside):
    # thousands of equal payments are left out here, before any two are put side by side.
    near = f"order by epoch(clock) range between {int(REACH.total_seconds())} preceding and {int(REACH.total_seconds())} following"
    return db.q_raw(f"""with {mirror_cards._MOVES},{placed},
            counted as materialized (select *,far<>book and not inside and far in (select book from books) names,
                count(*) filter (far=book or inside or far not in (select book from books)) over (partition by book,amount,currency,paying,bare {near}) blanks,
                count(*) over (partition by book,amount,currency,paying,bare,far {near}) alike from placed),
            loose as materialized (select * exclude(names,blanks,alike) from counted where not inside and sure is null and id not in (select unnest(?::bigint[]))
                and case when names then alike=1 else blanks=1 end),
            naming as materialized (select * from loose where far<>book and far in (select book from books))
        select n.id namer,s.id silent,n.book naming,s.book named,s.number,n.card,s.far=n.book back,cast(n.amount as varchar) amount,n.paying
        from loose s join (select *,unnest([-1,0,1])+{piece.format("clock")} piece from naming) n
            on n.far=s.book and n.amount=s.amount and n.currency=s.currency and n.piece={piece.format("s.clock")}
        where s.paying<>n.paying and s.bare=n.bare and s.clock between n.clock-{number_proof._WITHIN} and n.clock+{number_proof._WITHIN}
            and (s.far=n.book or s.far not in (select book from books)
                and (not regexp_matches(s.number,'[0-9]') or regexp_full_match(s.number,'[0-9]{{{account_keys.ACCOUNT_DIGITS},}}')
                    and s.number not in (select unnest(?::varchar[])) and s.number not in (select card from tied)))
        order by all""",
                    [*mirror_cards._moves_of(case_id), *params, sorted(peers), sorted(links.known)])


def _records(case_id, links, classes, met, apart, withheld, census, backed):
    """{(namer, silent): the pair, read whole} that nothing written on the two rows speaks against."""
    from . import event_resolution
    rows = {row["id"]: row for row in mirror_cards._read_open(case_id, {one[side]: (None, None, False) for one in met for side in ("namer", "silent")})}
    dated, references = mirror_cards._dated(case_id, list(rows.values())), event_resolution.declared_references(case_id, sorted(rows))
    marked = {classes.rep(flow_id) for flow_id in {*withheld, *set().union(*classes.reversals)}}
    holders, found, strange = defaultdict(set), {}, mirror_cards._Names(links)
    for account, name in links.named():
        holders[mirror_cards._unmarked(name)].add(classes.one_book.get(account, account))
    for one in met:
        late, whose = False, set()
        namer, silent = rows.get(one["namer"]), rows.get(one["silent"])
        payer, payee = (namer, silent) if one["paying"] else (silent, namer)
        key = one["namer"], one["silent"]
        if not (namer and silent) or not marked.isdisjoint(key) or namer["event"] or silent["event"]:
            why = "marked"
        elif not dated.isdisjoint(key) or payer["basis"] != payee["basis"]:
            why = "clock"
        elif mirror_pairs.posting_order(payer, payee, dated) == mirror_pairs.VIOLATES and not (late := all(
                high - low <= mirror_pairs._SECOND for low, high in (mirror_pairs._reach(row, dated) for row in (payer, payee)))):
            why = "order"
        elif frozenset(key) in apart or mirror_pairs._numbers_contradict(references, *key):
            why = "told apart"
        elif mirror_same_number.sent_back(payer, payee, classes.owed):
            why = "sent back"
        elif not one["back"] and {classes.one_book.get(book, book) for book in backed.get(one["number"], ())} - {one["naming"]}:
            why = "number of another book"
        elif not one["back"] and (said := (silent["payer_name" if one["paying"] else "payee_name"] or "").strip()) and (
                whose := holders.get(mirror_cards._unmarked(said), set()) - {one["named"]}) and one["naming"] not in whose and _held_by_another(links, one, namer, said):
            why = "holder of another book"
        elif not one["back"] and (why := _named_apart(links, strange, said, namer) or (
                "another person" if _two_persons(links, said, namer, key)
                or _two_persons(links, (namer["payee_name" if one["paying"] else "payer_name"] or "").strip(), silent, key) else None)):
            if why == "another person":
                classes.strangers.add(frozenset(key))
        else:
            found[key] = {**one, "rows": (payer, payee), "at": 1 if one["paying"] else 0, "late": late,
                          "whose": set() if one["back"] or one["naming"] in whose else whose,
                          # Joined though the two names differ (_named_apart).
                          "differs": not one["back"] and bool(strange(said, namer) or strange.another(said, namer))}
            continue
        census[why] += 1
    return found


def _held_by_another(links, one, namer, said):
    """Whether the case says who holds the book that names, by the account table, its own rows or what others call its holder, and that
    it is not who the name is of."""
    if mirror_cards._holders(links.holders(namer["self_account"])):
        return True  # And it is not this name: that book is none of its holder's.
    called = links.called(namer["self_account"], {one["namer"], one["silent"]})
    return bool(called) and mirror_cards._unmarked(said) not in set(map(mirror_cards._unmarked, called))


def _named_apart(links, strange, said, row):
    """Why the name the silent row writes for the holder of the other's book, that of ``row``, speaks against the two, or None. Where the
    account table alone says who holds that book, a firm written for a person or a person for a firm is one of its people or its till,
    and no other party; a second person may have paid for the first, which only the user knows."""
    if not (strange(said, row) or strange.another(said, row)):
        return None
    stated = mirror_cards._holders(links.names[row["self_account"]])
    own = {row["self_name"], row["payer_name" if mirror_cards._paying(row) else "payee_name"]}
    links.holders("")
    if not stated or mirror_cards._holders(links._held[row["self_account"]] | own - {None}):
        return "another name"
    kinds = {_kind_of_name(name) for name in stated}
    if kinds == {"person"}:
        return {"firm": None, "person": "another person"}.get(_kind_of_name(said), "another name")
    return None if (kinds, _kind_of_name(said)) == ({"firm"}, "person") else "another name"


def _two_persons(links, said, row, ids):
    """Whether a name written for the holder of ``row``'s book is plainly another person's than everyone who is said to hold it: by its own
    rows or the account table, or, where these are silent, by the rest of the case but for the two (``ids``). A firm, a shop, a platform
    (美团, which no surname begins) or an account money waits in, on either side, is no second person."""
    from .table_import import _ONE_SURNAME
    from .table_structure_reading import _THIRD_PARTY_NAMES
    person = lambda name: (_kind_of_name(name) == "person" and bool(re.match(_ONE_SURNAME, mirror_cards._unmarked(name)))
                           and not _THIRD_PARTY_NAMES.search(name))
    if not person(said) or not mirror_cards._holders({said}):
        return False
    own = {row["self_name"], row["payer_name" if mirror_cards._paying(row) else "payee_name"]} - {None}
    known = mirror_cards._holders(links.holders(row["self_account"]) | own) or links.called(row["self_account"], set(ids))
    return bool(known) and all(person(name) and mirror_cards._another_person(said, name) for name in known)


_FIRM = re.compile(r"(?:公司|有限|集团|企业|厂|店|商行|车行|超市|商场|经营部|服务部|营业部|工作室|合作社|合伙|中心|个体工商户)(?:[(（][^()（）]*[)）])?$")


def _kind_of_name(name):
    """Whether a name is a firm's or a person's; None where it may be neither: a bank, an office, a name cut short or masked."""
    name = mirror_cards._unmarked(name)
    if table_amount_sign._BANK.search(name):
        return None
    if _FIRM.search(name):
        return "firm" if len(name) > 4 else None
    return "person" if re.fullmatch(r"[\u3400-\u9fff]{2,4}|[\u3400-\u9fff]{1,10}(?:·[\u3400-\u9fff]{1,10})+", name) else None


def differing_names(case_id, pairs):
    """{payment: (the name one row writes, the name the account table gives)} of pairs of this rule that were joined though these two
    differ (``_named_apart``). ``pairs``: [(payment, receipt)]."""
    from .mirror_relations import _declared_names
    rows = {row["id"]: row for row in db.q_raw(f"""select id,self_account,raw_self_account,payer_account,payer_name,payee_name from {db.case_flows(case_id)}
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted({one for pair in pairs for one in pair})])}
    stated = defaultdict(set)
    for number, name in _declared_names(case_id, {row["raw_self_account"] or "" for row in rows.values()} | {row["self_account"] or "" for row in rows.values()}):
        stated[number].add(name)
    found = {}
    for pair in pairs:
        payer, payee = (rows.get(one) for one in pair)
        for said, book in ((payer and payer["payee_name"], payee), (payee and payee["payer_name"], payer)):
            for name in sorted(stated[book["raw_self_account"]] | stated[book["self_account"]]) if said and book else ():
                if {_kind_of_name(said), _kind_of_name(name)} == {"firm", "person"}:
                    found[pair[0]] = said, name
    return found


def _beside(case_id, links, classes, pairs, cards):
    """{(namer, silent): (whether a row stands in the way for good, the rows that do until they are joined)}."""
    if not pairs:
        return {}
    placed, params = _placed(links, classes, cards)
    near = lambda row, other, within: number_proof._meets(f"{row}.clock", f"{row}.bare", f"{other}.clock", f"{other}.bare", within)
    found = {(pair["namer"], pair["silent"]): (False, set()) for pair in pairs}
    whose = [(*key, book) for key, pair in zip(found, pairs) for book in sorted(pair["whose"])]
    named = []
    for row in db.q_raw(f"""with {mirror_cards._SOME_MOVES},{placed},
            pairs as (select unnest(?::bigint[]) namer,unnest(?::bigint[]) silent,unnest(?::boolean[]) back,unnest(?::boolean[]) differs),
            whose as (select unnest(?::bigint[]) namer,unnest(?::bigint[]) silent,unnest(?::varchar[]) book),
            met as materialized (select n.id namer,s.id silent,p.back,p.differs,n.book naming,s.book named,n.amount,n.currency,n.paying,
                    n.clock namer_clock,n.bare namer_bare,s.clock silent_clock,s.bare silent_bare
                from placed s join pairs p on p.silent=s.id join placed n on n.id=p.namer),
            -- Every book a row names, a card of several among them.
            names as materialized (select id,far book from placed where not inside union select m.id,t.book from placed m join tied t on t.card=m.number where not m.inside)
        -- A second row of the named book: gone once it is joined with the other book it names.
        select m.namer,m.silent,r.id,not (r.far in (select book from books) and r.far not in (m.naming,m.named) and not r.inside) as always
            from placed r join met m on r.book=m.named and r.amount=m.amount and r.currency=m.currency
            where r.paying<>m.paying and r.id<>m.silent and {near("r", "m_silent", _REACH_SQL)}
        -- A second row of the naming book that names the same one.
        union select m.namer,m.silent,r.id,true from placed r join met m on r.book=m.naming and r.amount=m.amount and r.currency=m.currency
            where r.paying=m.paying and r.id<>m.namer and {near("r", "m_namer", _REACH_SQL)}
                and exists (select 1 from names n where n.id=r.id and n.book=m.named)
        -- A row of a third book that names either of the two, or nobody the case knows where the silent row does not say whose it is.
        union select m.namer,m.silent,r.id,false from placed r join met m on r.amount=m.amount and r.currency=m.currency
            where r.book not in (m.naming,m.named) and not r.inside and (
                r.paying=m.paying and {near("r", "m_silent", number_proof._WITHIN)} and (exists (select 1 from names n where n.id=r.id and n.book=m.named)
                    or not m.back and r.far not in (select book from books) and r.number not in (select unnest(?::varchar[])) and r.number not in (select card from tied))
                or r.paying<>m.paying and {near("r", "m_namer", number_proof._WITHIN)} and exists (select 1 from names n where n.id=r.id and n.book=m.naming))
        -- An equal row of the book whose holder the silent row names: near, or as far off as a transfer may be booked, unless it names a third.
        union select m.namer,m.silent,r.id,false from placed r join (select m.*,w.book theirs from met m join whose w using (namer,silent)) m
                on r.book=m.theirs and r.amount=m.amount and r.currency=m.currency and r.paying=m.paying
            where not r.inside and ({near("r", "m_silent", number_proof._WITHIN)}
                or (r.far=m.named or r.far not in (select book from books)) and case when r.paying then {_follows("r.clock", "m.silent_clock")} else {_follows("m.silent_clock", "r.clock")} end)
        -- Where the silent row's name differs from the holder's, a row of its book that may be meant as well, as far off as a transfer may be
        -- booked. What name that one writes is asked below.
        union select m.namer,m.silent,r.id,null from placed r join met m on r.book=m.named and r.amount=m.amount and r.currency=m.currency
            where m.differs and r.paying<>m.paying and r.id<>m.silent and not r.inside and (r.far=m.naming or r.far not in (select book from books))
                and case when r.paying then {_follows("r.clock", "m.namer_clock")} else {_follows("m.namer_clock", "r.clock")} end
        -- A list of payers and payees that has no book of its own and says of this payment whose it was.
        union select m.namer,m.silent,l.id,true from ledger_key_flows l join met m on l.amount=m.amount and l.currency=m.currency
            where l.case_id=? and coalesce(l.self_account,'')='' and m.named=case when m.paying then l.payee_account else l.payer_account end
                and coalesce(l.trade_time_utc,l.trade_time) between m.silent_clock-{number_proof._WITHIN} and m.silent_clock+{number_proof._WITHIN}
                and coalesce(case when m.paying then l.payer_account else l.payee_account end,'') not in ('',m.naming)
        """.replace("m_silent.", "m.silent_").replace("m_namer.", "m.namer_"),
            [*mirror_cards._moves_of(case_id, sorted({pair["amount"] for pair in pairs})), *params,
             [pair["namer"] for pair in pairs], [pair["silent"] for pair in pairs], [pair["back"] for pair in pairs], [pair["differs"] for pair in pairs],
             *([row[at] for row in whose] for at in range(3)),
             sorted(links.known), case_id]):
        if row["always"] is None:
            named.append(row)
            continue
        always, unless = found[row["namer"], row["silent"]]
        found[row["namer"], row["silent"]] = always or row["always"], unless | {row["id"]}
    if named:
        namers, strange = {pair["namer"]: pair["rows"][1 - pair["at"]] for pair in pairs}, mirror_cards._Names(links)
        writes = {row["id"]: (row["name"] or "").strip() for row in db.q_raw("""select id,case when payer_account=self_account then payee_name else payer_name end as name
            from ledger_key_flows where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted({row["id"] for row in named})])}
        for row in named:
            name, namer = writes[row["id"]], namers[row["namer"]]
            if not (strange(name, namer) or strange.another(name, namer)):
                found[row["namer"], row["silent"]][1].add(row["id"])
    return found


def _follows(paid, got, slack="interval 0 second"):
    """SQL: whether a receipt stands by the end of the day after a payment."""
    return f"({got}>={paid}-{slack} or {got}=date_trunc('day',{paid})) and {got}<date_trunc('day',{paid})+interval 2 day"


def _returned(case_id, links, classes, pairs, cards, done):
    """Those of ``pairs`` whose payment may have come back to the payer's book, by an equal receipt after it that names nobody else
    the case knows: one that is written to return it, or, where only the payment names the other book, one that
    no payment of the other book answers: of its day or the next, or, naming that book itself, of the next fifteen days. Then that book's receipt may be a stranger's."""
    if not pairs:
        return []
    placed, params = _placed(links, classes, cards)
    paid = {key: pair["rows"][0] for key, pair in pairs.items()}
    amounts, known = sorted({pair["amount"] for pair in pairs.values()}), sorted(links.known)
    near = int(mirror_pairs.TOLERANCE.total_seconds())
    met = defaultdict(list)
    for row in db.q_raw(f"""with {mirror_cards._SOME_MOVES},{placed}, asked as (select unnest(?::bigint[]) payment,unnest(?::varchar[]) got),
            -- Every book of the case, one without a row of these amounts too.
            held as (select unnest(?::varchar[]) book),
            back as materialized (select a.payment,a.got,p.book,p.clock paid_at,r.* exclude(book),
                    r.far=a.got or exists (select 1 from tied t where t.card=r.number and t.book=a.got) of_it from asked a join placed p on p.id=a.payment
                join placed r on r.book=p.book and r.amount=p.amount and r.currency=p.currency and not r.paying and not r.inside
                    and (r.clock>=p.clock or r.clock=date_trunc('day',p.clock)) and r.id not in (select unnest(?::bigint[]))
                where r.far in ('',a.got,p.book) or r.far not in (select book from held)),
            -- What the other book paid out meanwhile, to the payer or to nobody the case knows; where the return names that
            -- book, its own row says who was paid, or nobody.
            sent as (select b.payment,b.id,count(distinct o.id) outs from back b join placed o on o.book=b.got and o.amount=b.amount and o.currency=b.currency
                    and o.paying and not o.inside and (o.clock>=b.paid_at or o.clock=date_trunc('day',b.paid_at)) and o.id not in (select unnest(?::bigint[]))
                    and (o.clock<=b.clock+interval {near} second or b.clock=date_trunc('day',b.clock) and o.clock::date<=b.clock::date)
                    and (o.far in ('',b.book) or not b.of_it and o.far not in (select book from held))
                group by all)
        select b.payment,b.id,epoch(b.clock)-epoch(b.paid_at) later,b.of_it and b.clock<=b.paid_at+interval {RETURNED.days} day or b.clock<date_trunc('day',b.paid_at)+interval 2 day
                -- In the payment's own second, what names somebody else only passes through the book.
                and (b.number='' and b.far='' or b.far=b.book or date_trunc('second',b.clock)<>date_trunc('second',b.paid_at) or b.clock=date_trunc('day',b.clock)) as soon,coalesce(s.outs,0) outs,
            b.number in (select unnest(?::varchar[])) and not b.of_it and b.far<>b.book as elsewhere,trim(coalesce(f.summary,'')) summary,trim(coalesce(f.trade_no,'')) trade_no
        from back b join ledger_key_flows f on f.case_id=? and f.id=b.id left join sent s on s.payment=b.payment and s.id=b.id order by b.payment,b.clock,b.id""",
                       [*mirror_cards._moves_of(case_id, amounts), *params, [row["id"] for row in paid.values()],
                        [pair["named"] if pair["at"] else pair["naming"] for pair in pairs.values()],
                        sorted({classes.one_book.get(book, book) for book in links.own}), sorted(done), sorted(done), known, case_id]):
        met[row["payment"]].append(row)
    found, numbers = [], _own_numbers(case_id, classes, pairs, met, links.known)
    for key, payment in paid.items():
        number = numbers.get(key)
        # Each that came back in time needs a payment of its own in the other book.
        soon = [row for row in met[payment["id"]] if row["soon"] and not row["elsewhere"]]
        if (pairs[key]["at"] and any(row["outs"] < at for at, row in enumerate(soon, 1))
                or any(number and _bears(row, number)
                       or _says_returned(row["summary"]) and (row["later"] <= RETURNED.total_seconds() or _bears(row, _number(payment)))
                       for row in met[payment["id"]])):
            found.append(key)
    return found


def _number(payment):
    number = (payment["trade_no"] or "").strip()
    return "" if table_amount_sign.placeholder_number(number) else number


def _bears(row, number):
    return bool(number) and row["trade_no"] == number or bool(number) and re.search(rf"(?<![0-9A-Za-z]){re.escape(number)}(?![0-9A-Za-z])", row["summary"]) is not None


def _own_numbers(case_id, classes, pairs, met, known):
    """{pair: the number of its payment} where a later receipt bears it, and it can only be this operation's own: six characters or
    more, no time of day, account or card, and borne in the case by no posting further than TOLERANCE from the two or from that receipt in
    one of these books (a fee has its operation's number), as a batch, an order or a counter that begins anew would be."""
    asked = {key: number for key, pair in pairs.items() if len(number := _number(pair["rows"][0])) >= 6
             and mirror_pairs._evident_serial(number) and number not in known and not account_identity._tells_time(number, pair["rows"][0]["clock"])
             and any(_bears(row, number) for row in met[pair["rows"][0]["id"]])}
    if not asked:
        return {}
    bears = defaultdict(list)
    for row in db.q_raw("""select id,self_account,trim(trade_no) number,coalesce(trade_time_utc,trade_time) clock from ledger_key_flows
            where case_id=? and trim(trade_no) in (select unnest(?::varchar[]))""", [case_id, sorted(set(asked.values()))]):
        bears[row["number"]].append(row)
    found, book = {}, lambda row: classes.one_book.get(row["self_account"], row["self_account"])
    for key, number in asked.items():
        rows = pairs[key]["rows"]
        of_it = {*map(classes.rep, key)} | {classes.rep(row["id"]) for row in met[rows[0]["id"]] if _bears(row, number)}
        clocks = [mirror_pairs._clock(row) for row in rows] + [row["clock"] for row in bears[number] if classes.rep(row["id"]) in of_it]
        books = {*map(book, rows)}
        if all(classes.rep(row["id"]) in of_it or book(row) in books and row["clock"] is not None
               and any(clock is not None and abs(row["clock"] - clock) <= mirror_pairs.TOLERANCE for clock in clocks) for row in bears[number]):
            found[key] = number
    return found


def _better(case_id, links, classes, pairs, cards, done, partners):
    """Those of ``pairs`` whose silent row is no better a partner than one that stands further off and names the other book: an equal
    receipt by the end of the day after the payment, or an equal payment as long before the receipt, which has no other half of its own.
    ``partners``: {row: the rows this rule met it with}."""
    asked = {key: pair for key, pair in pairs.items() if not pair["back"]}
    if not asked:
        return []
    placed, params = _placed(links, classes, cards)
    near, payer, payee = f"interval {int(mirror_pairs.TOLERANCE.total_seconds())} second", *(
        [pair["rows"][side]["id"] for pair in asked.values()] for side in (0, 1))
    found = defaultdict(lambda: defaultdict(set))
    for row in db.q_raw(f"""with {mirror_cards._SOME_MOVES},{placed},
            held as (select unnest(?::varchar[]) book), pairs as (select unnest(?::bigint[]) payer,unnest(?::bigint[]) payee),
            open as materialized (select * from placed where not inside and id not in (select unnest(?::bigint[]))),
            names as materialized (select id,far book from open union select m.id,t.book from open m join tied t on t.card=m.number),
            rivals as materialized (
                select p.payer,p.payee,r.id,r.book,x.book other,r.paying,r.amount,r.currency,r.clock
                from pairs p join placed x on x.id=p.payer join placed y on y.id=p.payee join open r on r.book=y.book and not r.paying and r.amount=y.amount
                    and r.currency=y.currency and r.id<>y.id and {_follows("x.clock", "r.clock")} and exists (select 1 from names n where n.id=r.id and n.book=x.book)
                union all select p.payer,p.payee,r.id,r.book,y.book,r.paying,r.amount,r.currency,r.clock
                from pairs p join placed x on x.id=p.payer join placed y on y.id=p.payee join open r on r.book=x.book and r.paying and r.amount=x.amount
                    and r.currency=x.currency and r.id<>x.id and {_follows("r.clock", "y.clock")} and exists (select 1 from names n where n.id=r.id and n.book=y.book))
        select r.payer,r.payee,r.id,r.paying,c.id own from rivals r left join open c on c.book=r.other and c.paying<>r.paying and c.amount=r.amount and c.currency=r.currency
            and c.id not in (r.payer,r.payee) and (c.far in ('',r.book,c.book) or c.far not in (select book from held))
            and case when r.paying then {_follows("r.clock", "c.clock", near)} else {_follows("c.clock", "r.clock", near)} end""",
                        [*mirror_cards._moves_of(case_id, sorted({pair["amount"] for pair in asked.values()})), *params,
                         sorted({classes.one_book.get(book, book) for book in links.own}), payer, payee, sorted(done)]):
        # What this rule met with another row is that one's half.
        own = found[row["payer"], row["payee"]][row["id"], row["paying"]]
        if row["own"] is not None and (row["id"] in partners[row["own"]] or not partners[row["own"]]):
            own.add(row["own"])
    return [key for key, pair in asked.items() if (graph := found.get(tuple(row["id"] for row in pair["rows"])))
            and len(mirror_pairs._kuhn(graph, graph)) < len(graph)]


def _off_clock(case_id, links, classes, pairs, cards, done):
    """Those of ``pairs`` that one clock off by a fixed time would read otherwise (``mirror_pairs._crossed``): each receipt is then
    the next payment's, and a payment and a receipt the two books hold beside them, without a partner, the last one's and the
    first one's. Such a row names the other book, or writes of it what the pair's own row does."""
    if not pairs:
        return []
    placed, params = _placed(links, classes, cards)
    # {(the payer's book, the payee's, amount): {payment: its pair}}.
    groups = defaultdict(dict)
    for key, pair in pairs.items():
        books = pair["naming"], pair["named"]
        groups[(*(books if pair["at"] else books[::-1]), pair["amount"], pair["rows"][0]["currency"])][pair["rows"][0]["id"]] = pair["rows"]
    beside = defaultdict(lambda: ([], []))
    for row in db.q_raw(f"""with {mirror_cards._SOME_MOVES},{placed},
            pairs as (select unnest(?::bigint[]) payer,unnest(?::bigint[]) payee),
            sides as materialized (select x.book paid,y.book got,unnest([x.id,y.id]) id,unnest([y.book,x.book]) other
                from pairs p join placed x on x.id=p.payer join placed y on y.id=p.payee)
        select distinct s.paid,s.got,cast(r.amount as varchar) amount,r.currency,r.id,r.paying from sides s join placed x on x.id=s.id
            join placed r on r.book=x.book and r.paying=x.paying and r.amount=x.amount and r.currency=x.currency
                and not r.inside and (r.far=s.other or r.far=x.far and r.number=x.number) and r.clock between x.clock-{_OFF_SQL} and x.clock+{_OFF_SQL}
        where r.id not in (select unnest(?::bigint[]))""",
                        [*mirror_cards._moves_of(case_id, sorted({pair["amount"] for pair in pairs.values()})), *params,
                         *map(list, zip(*((payer["id"], payee["id"]) for payer, payee in (pair["rows"] for pair in pairs.values())))), sorted(done)]):
        beside[row["paid"], row["got"], row["amount"], row["currency"]][row["paying"]].append(row["id"])
    wanted = {}
    for name, joined in groups.items():
        receipts = {payee["id"] for _, payee in joined.values()}
        got, paid = beside[name]
        if receipts.issuperset(got) or joined.keys() >= set(paid):
            continue  # No lone receipt, or no lone payment.
        wanted[name] = [one for one in got if one not in receipts], paid
    if not wanted:
        return []
    read = {row["id"]: row for row in mirror_cards._read_open(
        case_id, dict.fromkeys((one for both in wanted.values() for side in both for one in side), (None, None, False)))}
    dated, crossed = mirror_cards._dated(case_id, list(read.values())), set()
    for name, (got, paid) in wanted.items():
        payments = [read[one] for one in sorted(paid) if one in read]
        crossed |= mirror_pairs._crossed(list(groups[name].values()), [read[one] for one in sorted(got) if one in read], lambda _: payments, dated)
    return [key for key, pair in pairs.items() if pair["rows"][0]["id"] in crossed]


def _says_returned(summary):
    """Whether the text of a receipt says that it is money coming back (the words ``ledger_navigation`` reads in a trace)."""
    memo = ledger_navigation._NOT_PAYMENT_RETURN.sub(" ", summary)
    text = ledger_navigation._NOT_GIVEN_BACK.sub(" ", reversal_spelling.words(memo))
    return bool(re.search(f"{ledger_navigation._BANK_SENT_BACK}|{ledger_navigation._GIVEN_BACK}", text)
                or table_amount_sign.reversal(memo) or table_amount_sign.came_back(memo))


def _closed(case_id, classes, pairs, withheld):
    """For each (payment, receipt), whether both books chain by their balances around the two and every row there was read. Only the
    rows of these stretches are held: a large case has thousands of pairs in books of hundreds of thousands of rows."""
    if not pairs:
        return []
    told = balance_chain.read_from_balances(case_id)
    spent, actions = balance_chain.written_card_actions(case_id, told)
    untold, unread = {*withheld, *(told - spent - actions)}, defaultdict(list)
    for _, scope, period, _ in mirror_pairs._unposted_rows(case_id, unnamed=True, failed=True):
        unread[scope].append(period)
    unread, closed = mirror_pairs._movement_counts(unread), []
    # Together by book, so that each part reads as few books as it can.
    order = sorted(range(len(pairs)), key=lambda at: (pairs[at][0]["self_account"], pairs[at][1]["self_account"], at))
    for at in foreground.steps(range(0, len(order), _PART)):
        closed += _chained(case_id, classes, [pairs[one] for one in order[at:at + _PART]], untold, unread)
    return [whole for _, whole in sorted(zip(order, closed))]


def _chained(case_id, classes, pairs, untold, unread):
    """``_closed`` of some pairs."""
    windows = []
    for pair in pairs:
        clocks = [mirror_pairs._clock(row) for row in pair]
        # A time written without seconds may stand for the whole minute.
        low, high = mirror_pairs._clamped(min(clocks), -REACH), mirror_pairs._clamped(max(clocks), REACH + timedelta(seconds=59))
        for row in pair:
            offset = row["trade_time"] - mirror_pairs._clock(row)
            windows.append((row, (mirror_pairs._clamped(low, offset), mirror_pairs._clamped(high, offset))))
    spans = [(row["self_account"], row["currency"], *span) for row, span in windows]
    ids = [row["id"] for row in db.q_raw(f"""with spans as (select unnest(?::varchar[]) own,unnest(?::varchar[]) currency,unnest(?::timestamp[]) low,unnest(?::timestamp[]) high),
            ledger as materialized (select id,self_account own,currency,trade_time clock,row_number() over (partition by self_account,currency order by trade_time,id) place
                from ledger_key_flows where case_id=? and trade_time is not null and self_account in (select own from spans)),
            before as (select s.*,coalesce(l.place,0) first from spans s asof left join ledger l on l.own=s.own and l.currency=s.currency and l.clock<s.low),
            around as (select s.*,coalesce(l.place,0) last from before s asof left join ledger l on l.own=s.own and l.currency=s.currency and l.clock<=s.high),
            places as (select distinct own,currency,unnest(range(first-{_BEYOND},last+{_BEYOND + 1})) place from around),
            -- A row that states only its day may stand anywhere in it: with it goes the whole day, and what stands next to that.
            days as materialized (select distinct own,currency,low::date on_day from spans union select own,currency,high::date from spans
                union select l.own,l.currency,l.clock::date from ledger l join places p using (own,currency,place) where l.clock=date_trunc('day',l.clock)),
            whole as (select l.own,l.currency,min(l.place) first,max(l.place) last from ledger l join days d on d.own=l.own and d.currency=l.currency and d.on_day=l.clock::date
                group by l.own,l.currency,l.clock::date having bool_or(l.clock=date_trunc('day',l.clock))),
            wanted as (select * from places union select own,currency,unnest(range(first-{_BEYOND},last+{_BEYOND + 1})) from whole)
        select l.id from ledger l join wanted w using (own,currency,place)""",
        [*map(list, zip(*spans)), case_id])]
    rows = db.q_raw(f"""select id,payer_account,payee_account,self_account,amount,balance,trade_time,trade_time_utc,currency,
                raw_payer_account,raw_payee_account,raw_self_account,resolution_policy from {scoped_flows.among(case_id, ids)} where case_id=?
            union all by name {balance_chain._OTHER_BALANCES} union all by name {balance_chain.UNTIMED_SQL}""", [case_id] * 3)
    timelines, intervals, undated, blocked, reach = balance_chain._movement_index(
        case_id, {span[:2] for span in spans}, account_claims=classes.ledger_claims[1],
        same_side=mirror_pairs.same_side_representatives(case_id), records=rows, numbers=classes.one_book)
    # Of other books only some rows were read: they prove no row missing here (_beside asks for those of this amount).
    for key in [key for key in intervals if key[1] != "own"]:
        del intervals[key]
    closed = balance_chain.closed_by_time(case_id, spans, index=(timelines, intervals, undated, blocked | untold, reach), wide=True, owed=classes.owed)
    closed = mirror_pairs._all_read(case_id, windows, closed, unread)
    return [one and other for one, other in zip(closed[::2], closed[1::2])]


def _ends(pairs, written, proved):
    """{(record, role): (account, basis)} of the ends these pairs read."""
    ends = {}
    minutes = int(REACH.total_seconds() // 60)
    for pair in pairs:
        silent, namer = pair["rows"][pair["at"]], pair["rows"][1 - pair["at"]]
        role, other = ("payer", "payee") if pair["at"] else ("payee", "payer")
        proof = f"两本账前后 {minutes} 分钟的余额都连续、没有缺行，同额只有这一对可能对上"
        if pair["card"]:
            ends[namer["id"], other] = silent["self_account"], (
                (f"号码 {pair['card']} 由别的往来证明属于账号 {silent['raw_self_account']} 的账本" if pair["card"] in proved else
                 f"只有账号 {silent['raw_self_account']} 的账本印有卡号 {pair['card']}") + f"，{proof}，这一笔读作该账号（规则）")
        if not pair["back"]:
            said = f"写的号码 {pair['number']} 本案没有别的资料说明" if any(map(str.isdigit, pair["number"])) else "没写对方账号"
            ends[silent["id"], role] = namer["self_account"], (
                f"账号 {namer['raw_self_account']} 的账本写明这笔与账号 {silent['raw_self_account']} 往来，{proof}；"
                f"这一行{said}，这一笔读作账号 {namer['raw_self_account']}（规则）")
        elif (silent["payer_account"] if pair["at"] else silent["payee_account"]) != namer["self_account"]:
            # It names the first one's book by a card of it.
            ends[silent["id"], role] = namer["self_account"], f"这一行写的号码属于账号 {namer['raw_self_account']} 的账本，{proof}，这一笔读作该账号（规则）"
    return {end: read for end, read in ends.items() if end not in written}
