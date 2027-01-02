"""What two books may have between them that no rule for a named account brings together: both sides count, and it is asked about.

A couple of books has a relation where a row of one names the other (its account, or a card tied to it), or where each writes a
number nothing in the case explains and enough speaks for the two: ``DAYS`` days with ``AMOUNTS`` amounts on which ``FIT`` of one
side's rows have a counterpart, the other holder's name beside a number, or one bank number on both rows. Of such a couple nothing
stays silent that fits by amount, side and time (``WITHIN``, or the day where a row has no clock), unless one of the rows names
somebody else. Of two books without a relation, two pairs of which each row is all the other may be, within a minute (``ALONE``),
make one; a single such pair waits where the clocks stand ``AT_ONCE``, or ten
seconds apart where one row alone writes a number. Where neither row names the other book or its holder, nor
the two bear one bank number, none of it holds beyond ``LIMITS``: there chance alone brings as many together. Nothing is folded for any of it, however well it fits: money
sent on through two further accounts of the same people at the same second reads just the same.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from . import account_keys, counterparty, db, foreground, mirror_cards, mirror_pairs, mirror_unequal

DAYS, AMOUNTS, FIT = 3, 3, (8, 10)
WITHIN = timedelta(minutes=10)
# Seconds. Of single pairs further apart than AT_ONCE three in four only happen to look alike (real case, 2026-12-30).
ALONE, AT_ONCE = 60, 3
# How far apart two rows may stand, in seconds, of which neither names the other book, by a number or its holder's name, nor the
# two bear one bank number: where neither writes a number, where one does, and where both do. Beyond it they are as many as chance
# alone brings together (measured on a real case, 2027-01-02).
LIMITS = 120, 10, 0
# Pairs looked at together, where only a few words of each row are read.
_PART = 50_000
_NEAR = int(mirror_pairs.TOLERANCE.total_seconds()) + 59
_WIDE = int(WITHIN.total_seconds()) + 59

# Each row that names a book of the case other than its own (``names``), or writes a whole number nothing explains (``number``),
# or names nobody (a ``number`` of ''). A row that names a third book, or an account without one here, is in none of them.
_SAID = f"""tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
    books as (select distinct own from moves), known as (select unnest(?::varchar[]) number),
    said as materialized (
        select id,own,paying,amount,currency,clock,other names,null number from moves where not inside and other in (select own from books) and other<>own
        union select m.id,m.own,m.paying,m.amount,m.currency,m.clock,t.account,null from moves m join tied t on t.card=m.number where not m.inside and t.account<>m.own
        union select id,own,paying,amount,currency,clock,null,number from moves where not inside and sure is null
            and regexp_full_match(number,'[0-9]{{{account_keys.ACCOUNT_DIGITS},}}') and number not in (select number from known)
            and number not in (select card from tied) and coalesce(other,'') not in (select own from books)
            and {mirror_cards._KEY.format("other")} not in (select number from known)
        union all select id,own,paying,amount,currency,clock,null,'' from moves
            where not inside and not regexp_matches(coalesce(number,''),'[0-9]') and coalesce(other,'') not in (select own from books))"""


def _met(seconds, where):
    """The opposite rows of two books, one amount and at most ``seconds`` apart, neither of which names a third."""
    piece = f"cast(floor(epoch({{}})/{seconds}) as bigint)"
    return f"""select p.id payer,r.id payee,p.own paid,r.own got,p.number to_number,r.number from_number,p.amount,p.clock,abs(epoch(p.clock)-epoch(r.clock)) gap
        from (select *,unnest([-1,0,1])+{piece.format("clock")} piece from said where paying) p
        join (select *,{piece.format("clock")} piece from said where not paying) r using (piece,amount,currency)
        where p.own<>r.own and (p.names is null or p.names=r.own) and (r.names is null or r.names=p.own) and abs(epoch(p.clock)-epoch(r.clock))<={seconds} and ({where})"""


def _asked_of(case_id, links, proved={}):
    return [*mirror_cards._moves_of(case_id), *mirror_cards._columns(sorted({*links.pairs(), *proved.items()})), sorted(links.known)]


def _named(case_id, links, proved):
    """The couples of which a row of one book names the other, a number the case proves the other's (number_proof) included."""
    return {(row["one"], row["two"]) for row in db.q_raw(f"""with {mirror_cards._MOVES},{_SAID}
        select distinct least(own,names) one,greatest(own,names) two from said where names is not null""", _asked_of(case_id, links, proved))}


def _relations(case_id, links):
    """The couples whose rows, each side writing one unknown number for the other or one side nobody, fit too often to be left
    unasked, though neither names the other: {the couple: {(book, the number its rows write for the other)}}."""
    found = db.q_raw(f"""with {mirror_cards._MOVES},{_SAID}, met as materialized ({_met(_NEAR, "p.number<>'' or r.number<>''")}),
        sided as (select paid<got forward,least(paid,got) one,greatest(paid,got) two,payer,payee,amount,clock,
                case when paid<got then to_number else from_number end one_writes,case when paid<got then from_number else to_number end two_writes
            from met where to_number is not null and from_number is not null),
        relations as (select one,one_writes,two,two_writes,count(distinct case when forward then payer else payee end) one_rows,
                count(distinct case when forward then payee else payer end) two_rows,count(distinct clock::date) as on_days,count(distinct amount) as in_amounts
            from sided group by all having on_days>={DAYS} and in_amounts>={AMOUNTS}),
        spans as (select own,min(clock) low,max(clock) high from moves group by own)
        select r.*,(select count(distinct s.id) from said s join spans o on o.own=r.two where s.own=r.one and s.number=r.one_writes and s.clock between o.low and o.high) one_all,
            (select count(distinct s.id) from said s join spans o on o.own=r.one where s.own=r.two and s.number=r.two_writes and s.clock between o.low and o.high) two_all
        from relations r""", _asked_of(case_id, links))
    fits = lambda row: any(row[side + "_writes"] and row[side + "_rows"] * FIT[1] >= row[side + "_all"] * FIT[0] for side in ("one", "two"))
    found = [row for row in found if min(row["one_rows"], row["two_rows"]) >= DAYS and fits(row)]
    # A number that meets two books so is neither's: a collecting number, or an account of a third.
    meets = defaultdict(set)
    for row in found:
        for number, book in ((row["one_writes"], row["two"]), (row["two_writes"], row["one"])):
            if number:
                meets[number].add(book)
    return {(row["one"], row["two"]): {(row["one"], row["one_writes"] or ""), (row["two"], row["two_writes"] or "")}
            for row in found if all(len(meets[number]) == 1 for number in (row["one_writes"], row["two_writes"]) if number)}


def _list(case_id, pairs):
    """Keep the pairs nobody is asked about, for the list of the case (mirror_possible)."""
    db.x("delete from mirror_chances where case_id=?", [case_id])
    if pairs:
        db.x("insert into mirror_chances(case_id,payer_id,payee_id) select ?,unnest(?::bigint[]),unnest(?::bigint[])",
             [case_id, *map(list, zip(*sorted(pairs)))])


def _rows_that_fit(case_id, links, classes, settled, related, told, proved, by_chance, unlikely):
    """[(what the two books are to each other, payment row, receipt row)] of opposite rows nothing written on them speaks against,
    less those that stand no nearer than chance brings such rows (``by_chance``): these ``unlikely`` takes, {(payment, receipt): None}."""
    from . import event_resolution
    columns = lambda pairs: [[one for one, _ in pairs], [two for _, two in pairs]]
    couples = db.q_raw(f"""with {mirror_cards._MOVES},{_SAID}, related as (select unnest(?::varchar[]) one,unnest(?::varchar[]) two),
            of_books as (select one own from related union select two from related), all_said as (select * from said),
            near as ({_met(_NEAR, "p.number<>'' and r.number<>'' or p.names is null and r.names is null and abs(epoch(p.clock)-epoch(r.clock))<=" + str(ALONE))}),
            wide as ({_met(_WIDE, "p.own in (select own from of_books) and r.own in (select own from of_books)")}),
            days as (select p.id payer,r.id payee,p.own paid,r.own got,p.number to_number,r.number from_number,p.amount,p.clock,86400.0 gap
                from all_said p join all_said r on p.paying and not r.paying and p.amount=r.amount and p.currency=r.currency and p.clock::date=r.clock::date
                where p.own<>r.own and (p.names is null or p.names=r.own) and (r.names is null or r.names=p.own)
                    and (p.clock=date_trunc('day',p.clock) or r.clock=date_trunc('day',r.clock))
                    and p.own in (select own from of_books) and r.own in (select own from of_books))
        select payer,payee,paid,got,min(gap) gap,bool_or(to_number is null) to_named,bool_or(from_number is null) from_named,max(to_number) to_number,max(from_number) from_number
            from (select * from near union all select * from wide union all select * from days)
            group by payer,payee,paid,got order by all""",
                       [*_asked_of(case_id, links), *columns(sorted(related))])
    # Almost every row of a large case may meet some other so: only a few words are read of each before chance is left out.
    said = {}
    for part in foreground.steps(range(0, len(couples), _PART)):
        ids = {one[side] for one in couples[part:part + _PART] for side in ("payer", "payee")} - said.keys() - settled
        said.update((row["id"], (row["name"], row["trade_no"])) for row in db.q_raw("""select id,trim(trade_no) trade_no,
                case when self_account=payer_account then payee_name else payer_name end as name from ledger_key_flows
            where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted(ids)]))
    kept = []
    for one in couples:
        if one["payer"] not in said or one["payee"] not in said or one["payer"] in settled or one["payee"] in settled:
            continue
        (to_name, number), (from_name, other) = said[one["payer"]], said[one["payee"]]
        serial = number == other and mirror_pairs._evident_serial(number) is not None
        # One account on both rows cannot be each side's other party: it is a third's, through whom both were paid.
        if serial or not (one["to_number"] and one["to_number"] == one["from_number"]):
            kept.append({**one, "chance": by_chance({**one, "seconds": one["gap"]}, to_name, from_name, serial)})
    couples = kept
    if not couples:
        return []
    ids = sorted({one[side] for one in couples for side in ("payer", "payee")})
    own = {row["flow_id"] for row in db.q_raw("""select flow_id from own_transfers where case_id=? and (own or direction='unknown')
        and flow_id in (select unnest(?::bigint[]))""", [case_id, ids])}
    _, paired = classes.reversals
    rows = {row["id"]: row for row in mirror_cards._read_open(case_id, dict.fromkeys(ids, (None, None, False)))
            if row["id"] not in own and row["id"] not in paired and row["event"] != "confirmed" and classes.rep(row["id"]) == row["id"]}
    dated, references = mirror_cards._dated(case_id, list(rows.values())), event_resolution.declared_references(case_id, list(rows))
    apart, fitting = mirror_cards._Names(links), []
    # The nearest pairs first. Two rows of two books that those join already stand in one question: of a burst of equal
    # payments each need not be held against each.
    # A day alone says nothing of seconds: two such rows are not at once.
    couples = [{**one, "seconds": 86400.0 if one["payer"] in dated or one["payee"] in dated else one["gap"]} for one in couples]
    # Where a row writes a number proved the other book's, one that writes another whole number is no candidate beside it.
    sides = (("to_number", "got", "payee"), ("from_number", "paid", "payer"))
    for one in couples:
        one["proved"] = any(one[number] and proved.get(one[number]) == one[book] for number, book, _ in sides)
    couples.sort(key=lambda one: (one["chance"], not one["proved"], one["seconds"], one["payer"], one["payee"]))
    answered = set()
    joined = defaultdict(lambda: mirror_pairs._Union(()))
    serials = {flow_id: mirror_pairs._evident_serial(row["trade_no"]) for flow_id, row in rows.items()}
    for one in couples:
        payer, payee = rows.get(one["payer"]), rows.get(one["payee"])
        if payer is None or payee is None:
            continue
        serial = serials[payer["id"]]
        serial = serial is not None and serial == serials[payee["id"]]
        if not serial and any(one[number] and proved.get(one[number]) != one[book] and (one[other], one[book]) in answered
                              for number, book, other in sides):
            continue
        books = joined[one["paid"], one["got"]]
        for flow_id in (payer["id"], payee["id"]):
            books.parent.setdefault(flow_id, flow_id)
        if not serial and books.find(payer["id"]) == books.find(payee["id"]):
            continue
        if (payer["basis"] != payee["basis"] or not mirror_pairs._may_meet(payer, payee, dated, WITHIN)
                or mirror_pairs._numbers_contradict(references, payer["id"], payee["id"])):
            continue
        # Another person's name stands for somebody else, unless the other row names this very book.
        if (not one["from_named"] and apart(payer["payee_name"], payee)) or (not one["to_named"] and apart(payee["payer_name"], payer)):
            continue
        # One account on both rows cannot be each side's other party: it is a third's, through whom both were paid.
        third = payer["payee_account"]
        if not serial and (one["to_number"] and one["to_number"] == one["from_number"]
                           or third and third == payee["payer_account"] and not counterparty.is_placeholder(third)):
            continue
        if one["chance"] or by_chance(one, payer["payee_name"], payee["payer_name"], serial):
            # Of some, only the originals tell that one of them states no time.
            if frozenset((payer["id"], payee["id"])) not in told:
                unlikely[payer["id"], payee["id"]] = None
                books.union(payer["id"], payee["id"])
            continue
        if frozenset((payer["id"], payee["id"])) not in told:
            answered |= {(one[other], one[book]) for number, book, other in sides if one[number] and proved.get(one[number]) == one[book] and one["gap"] <= _NEAR}
            books.union(payer["id"], payee["id"])
        fitting.append(({**one, "serial": serial, "books": (min(one["paid"], one["got"]), max(one["paid"], one["got"]))}, payer, payee))
    return fitting


def _alone(fitting, related):
    """The pairs of two books without a relation, within a minute, of which each row is the only one the other may be."""
    near = [one for one, *_ in fitting if one["seconds"] <= ALONE]
    count = Counter(one[side] for one in near for side in ("payer", "payee"))
    return [one for one in near if one["books"] not in related and count[one["payer"]] == count[one["payee"]] == 1]


def read(case_id, links, classes, settled, asked, apart=frozenset(), proved={}):
    """[(payment row, receipt row)] that wait. ``settled``: the records decided; ``asked``: those that wait already: two of them
    keep the question they have; ``apart``: the pairs told apart. ``classes.lonely`` takes the records of two books that nothing
    but amounts and times bring together, ``classes.neither`` the pairs of which no row names the other's book."""
    holders = {}

    def called(name, book):
        if book not in holders:
            holders[book] = {mirror_cards._unmarked(one) for one in mirror_cards._holders(links.holders(book))}
        return bool(name) and mirror_cards._unmarked(name) in holders[book]
    regular = _relations(case_id, links)
    related = _named(case_id, links, proved) | regular.keys()

    def by_chance(one, to_name, from_name, serial):
        """Whether two rows that name nobody the case knows stand further apart than such rows do but by chance (LIMITS)."""
        if (one["to_named"] or one["from_named"] or serial or any(one[number] and proved.get(one[number]) == one[book] for number, book in (
                    ("to_number", "got"), ("from_number", "paid"))) or called(to_name, one["got"]) or called(from_name, one["paid"])
                or {(one["paid"], one["to_number"] or ""), (one["got"], one["from_number"] or "")} <= regular.get(
                    (min(one["paid"], one["got"]), max(one["paid"], one["got"])), set())):
            return False
        return int(one["seconds"]) > LIMITS[bool(one["to_number"]) + bool(one["from_number"])]
    unlikely = {}
    fitting = _rows_that_fit(case_id, links, classes, settled, related, apart, proved, by_chance, unlikely)
    more = set()
    for one, payer, payee in fitting:
        if one["serial"] or called(payer["payee_name"], one["got"]) or called(payee["payer_name"], one["paid"]):
            more.add(one["books"])
    # Where a name on such a row is the holder's of several books, the row may belong to any of them: all are asked about together.
    written = {(own, name) for one, payer, payee in fitting if one["books"] in related | more
               for own, name in ((one["paid"], payer["payee_name"]), (one["got"], payee["payer_name"])) if name}
    if written:
        books = defaultdict(set)
        for book, name in links.named():
            books[mirror_cards._unmarked(name)].add(book)
        more |= {(min(own, book), max(own, book)) for own, name in written for book in books.get(mirror_cards._unmarked(name), ()) if book != own}
    proper = related | more
    # Two such pairs within a minute are no chance any more. A number that also meets a third book is no hindrance: the money may
    # pass through somebody else, so the question leans to neither answer, but it is asked.
    several = Counter(one["books"] for one in _alone(fitting, proper))
    more |= {books for books, count in several.items() if count > 1}
    if more - related:
        # What is further off between these is read only now.
        related |= more
        unlikely.clear()
        fitting = _rows_that_fit(case_id, links, classes, settled, related, apart, proved, by_chance, unlikely)
    # Whatever stays without a question is listed: of these, what is asked or joined is left out as the list is read.
    _list(case_id, {**unlikely, **{(payer["id"], payee["id"]): None for _, payer, payee in fitting if frozenset((payer["id"], payee["id"])) not in apart}}.keys())
    alone = {(one["payer"], one["payee"]) for one in _alone(fitting, related)
             if one["seconds"] <= (LIMITS[1] if bool(one["to_number"]) != bool(one["from_number"]) else AT_ONCE)}
    pairs, waiting = [], set(asked)
    classes.neither |= {frozenset((payer["id"], payee["id"])) for one, payer, payee in fitting if not one["to_named"] and not one["from_named"]}
    # What stands within two minutes first; what is further off only where neither row has a question by then; last what nothing
    # but amount and time brings together.
    for step in ("two minutes", "further off", "without a relation"):
        added = set()
        for one, payer, payee in fitting:
            both = {payer["id"], payee["id"]}
            if both <= asked or frozenset(both) in apart:
                continue
            if step == "without a relation":
                if (payer["id"], payee["id"]) not in alone or both & waiting:
                    continue
            elif (one["books"] not in related or (one["gap"] <= _NEAR) is not (step == "two minutes")
                    or (both <= waiting if step == "two minutes" else both & waiting)):
                continue
            if one["books"] not in proper:
                classes.lonely |= both
            added |= both
            pairs.append(({**payer, "other": payer["payee_account"]}, {**payee, "other": payee["payer_account"]}))
        waiting |= added
    if not pairs:
        return pairs
    # What the rows print may say more of a pair (an order number, each other's holder in the remarks): that question is the
    # better one, and is asked by mirror_unequal of the rows this leaves alone.
    led = mirror_unequal.leads(case_id, classes, {*settled, *asked}).keys()
    ids = lambda pair: (pair[0]["id"], pair[1]["id"])
    more = {flow_id for pair in pairs if ids(pair) not in led for flow_id in ids(pair)}
    kept = [pair for pair in pairs if ids(pair) not in led or not more.isdisjoint(ids(pair))]
    classes.lonely &= {flow_id for pair in kept for flow_id in ids(pair)}
    return kept
