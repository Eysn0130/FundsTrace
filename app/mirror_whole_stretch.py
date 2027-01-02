"""Transfers of which one row names the other's book and around which the balances of both books close (``both_books``, v99).

A's book writes "to B, 300", B's book received 300 within two minutes. If neither book lacks a row around that moment, B's
receipt of A's payment stands in B's book there; if only one receipt of 300 stands there, it is that one, whatever it writes of
its other end: A, nobody, or a number the case does not know. The same the other way round.

What must hold:

- One row names the other book by its account or by a card that book alone prints (``mirror_named._cards``). The other names no
  third party the case knows, by number or as the holder of another book. Both write a time, at most TOLERANCE apart, and the
  receipt is not booked before its payment (``mirror_pairs.posting_order``).
- The book that is named holds no second row of that amount and way within REACH, unless it names another book and is joined
  there. The book that names holds no second one within REACH that names the other book.
- Both books chain by their balances from the nearest row before the stretch to the nearest after it, the stretch reaching REACH
  before the earlier and after the later of the two (``_closed``). A blank balance, a row that failed or could not be read, and
  a way told by the balances themselves prove nothing.
- No open row of a third book may be the other half of either, and each has this one partner.

It runs after every rule that reads an end by what the two rows say, on records none decided, and only adds pairs. A row joined
by it frees those that waited for it alone, until nothing changes: the result does not depend on the order. The ends are
read anew with each rebuild.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from . import account_keys, balance_chain, db, foreground, mirror_cards, mirror_named, mirror_pairs, mirror_same_number, number_proof, scoped_flows

RULE = "both_books"
REACH = timedelta(minutes=10)
_REACH_SQL = f"interval {int(REACH.total_seconds())} second"
# Rows read beyond the nearest one on each side: outer rows of one second that come back to where they began are passed over.
_BEYOND = 8
# So many pairs are looked at together.
_PART = 2000


def folds(case_id, links, classes, peers, apart, withheld=frozenset(), written=None, census=None):
    """([(payment, receipt)], {(record, role): (account, basis)} of the ends they are read by), as mirror_named.folds takes and
    gives them."""
    census = Counter() if census is None else census
    cards = mirror_named._cards(links)
    met = _met(case_id, links, classes, peers, cards)
    if not met:
        return [], {}
    done = {classes.rep(flow_id) for flow_id, peer in peers.items() if peer is not None}
    pairs = _records(case_id, links, classes, met, apart, withheld, census)
    for key, (always, unless) in _beside(case_id, links, classes, [pair for pair in pairs.values()], cards).items():
        if always or unless - done - {flow_id for other in pairs for flow_id in other}:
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
    kept = {}
    for (key, pair), whole in zip(pairs.items(), closed):
        if not whole:
            census["balances"] += 1
            continue
        pair["unless"] = pair["unless"] | set().union(*(partners[flow_id] - set(key) for flow_id in key))
        kept[frozenset(key)] = pair if frozenset(key) not in kept or len(pair["unless"]) < len(kept[frozenset(key)]["unless"]) else kept[frozenset(key)]
    found, free = [], done
    while ready := [key for key, pair in kept.items() if pair["unless"] <= free]:
        found += [kept.pop(key) for key in sorted(ready, key=sorted)]
        free = free | set().union(*ready)
    census["other row"] += len(kept)
    census["folded"] += len(found)
    return [pair["rows"] for pair in found], _ends(found, written or {})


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
    return db.q_raw(f"""with {mirror_cards._MOVES},{placed},
            loose as materialized (select * from placed where not inside and sure is null and id not in (select unnest(?::bigint[]))),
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


def _records(case_id, links, classes, met, apart, withheld, census):
    """{(namer, silent): the pair, read whole} that nothing written on the two rows speaks against."""
    from . import event_resolution
    rows = {row["id"]: row for row in mirror_cards._read_open(case_id, {one[side]: (None, None, False) for one in met for side in ("namer", "silent")})}
    dated, references = mirror_cards._dated(case_id, list(rows.values())), event_resolution.declared_references(case_id, sorted(rows))
    marked = {classes.rep(flow_id) for flow_id in {*withheld, *set().union(*classes.reversals)}}
    holders, found = defaultdict(set), {}
    for account, name in links.named():
        holders[mirror_cards._unmarked(name)].add(classes.one_book.get(account, account))
    for one in met:
        namer, silent = rows.get(one["namer"]), rows.get(one["silent"])
        payer, payee = (namer, silent) if one["paying"] else (silent, namer)
        key = one["namer"], one["silent"]
        if not (namer and silent) or not marked.isdisjoint(key) or namer["event"] or silent["event"]:
            why = "marked"
        elif not dated.isdisjoint(key) or payer["basis"] != payee["basis"]:
            why = "clock"
        elif mirror_pairs.posting_order(payer, payee, dated) == mirror_pairs.VIOLATES:
            why = "order"
        elif frozenset(key) in apart or mirror_pairs._numbers_contradict(references, *key):
            why = "told apart"
        elif mirror_same_number.sent_back(payer, payee, classes.owed):
            why = "sent back"
        elif not one["back"] and (said := (silent["payer_name" if one["paying"] else "payee_name"] or "").strip()) and (
                whose := holders.get(mirror_cards._unmarked(said))) and one["naming"] not in whose:
            why = "holder of another book"
        else:
            found[key] = {**one, "rows": (payer, payee), "at": 1 if one["paying"] else 0}
            continue
        census[why] += 1
    return found


def _beside(case_id, links, classes, pairs, cards):
    """{(namer, silent): (whether a row stands in the way for good, the rows that do until they are joined)}."""
    if not pairs:
        return {}
    placed, params = _placed(links, classes, cards)
    near = lambda row, other, within: number_proof._meets(f"{row}.clock", f"{row}.bare", f"{other}.clock", f"{other}.bare", within)
    found = {(pair["namer"], pair["silent"]): (False, set()) for pair in pairs}
    for row in db.q_raw(f"""with {mirror_cards._SOME_MOVES},{placed},
            pairs as (select unnest(?::bigint[]) namer,unnest(?::bigint[]) silent,unnest(?::boolean[]) back),
            met as materialized (select n.id namer,s.id silent,p.back,n.book naming,s.book named,n.amount,n.currency,n.paying,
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
        -- A list of payers and payees that has no book of its own and says of this payment whose it was.
        union select m.namer,m.silent,l.id,true from ledger_key_flows l join met m on l.amount=m.amount and l.currency=m.currency
            where l.case_id=? and coalesce(l.self_account,'')='' and m.named=case when m.paying then l.payee_account else l.payer_account end
                and coalesce(l.trade_time_utc,l.trade_time) between m.silent_clock-{number_proof._WITHIN} and m.silent_clock+{number_proof._WITHIN}
                and coalesce(case when m.paying then l.payer_account else l.payee_account end,'') not in ('',m.naming)
        """.replace("m_silent.", "m.silent_").replace("m_namer.", "m.namer_"),
            [*mirror_cards._moves_of(case_id, sorted({pair["amount"] for pair in pairs})), *params,
             [pair["namer"] for pair in pairs], [pair["silent"] for pair in pairs], [pair["back"] for pair in pairs], sorted(links.known), case_id]):
        always, unless = found[row["namer"], row["silent"]]
        found[row["namer"], row["silent"]] = always or row["always"], unless | {row["id"]}
    return found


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


def _ends(pairs, written):
    """{(record, role): (account, basis)} of the ends these pairs read."""
    ends = {}
    minutes = int(REACH.total_seconds() // 60)
    for pair in pairs:
        silent, namer = pair["rows"][pair["at"]], pair["rows"][1 - pair["at"]]
        role, other = ("payer", "payee") if pair["at"] else ("payee", "payer")
        proof = f"两本账前后 {minutes} 分钟的余额都连续、没有缺行，同额只有这一对可能对上"
        if pair["card"]:
            ends[namer["id"], other] = silent["self_account"], (
                f"只有账号 {silent['raw_self_account']} 的账本印有卡号 {pair['card']}，{proof}，这一笔读作该账号（规则）")
        if not pair["back"]:
            said = f"写的号码 {pair['number']} 本案没有别的资料说明" if any(map(str.isdigit, pair["number"])) else "没写对方账号"
            ends[silent["id"], role] = namer["self_account"], (
                f"账号 {namer['raw_self_account']} 的账本写明这笔与账号 {silent['raw_self_account']} 往来，{proof}；"
                f"这一行{said}，这一笔读作账号 {namer['raw_self_account']}（规则）")
        elif (silent["payer_account"] if pair["at"] else silent["payee_account"]) != namer["self_account"]:
            # It names the first one's book by a card of it.
            ends[silent["id"], role] = namer["self_account"], f"这一行写的号码属于账号 {namer['raw_self_account']} 的账本，{proof}，这一笔读作该账号（规则）"
    return {end: read for end, read in ends.items() if end not in written}
