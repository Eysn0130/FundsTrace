"""What two books have between them that nobody has settled: asked about as one question of the couple, and answered in one step.

Two parts:

- ``read``: which payments wait although no rule for a named account brings their two rows together. A couple of books has a
  relation where a row of one names the other (its account, or a card tied to it), or where each writes a number nothing in
  the case explains and enough speaks for the two: ``DAYS`` days with ``AMOUNTS`` amounts on which ``FIT`` of one side's rows
  have a counterpart, the other holder's name beside a number, or one bank number on both rows. Of such a couple nothing stays
  silent that fits by amount, side and time (``WITHIN``, or the day where a row has no clock), unless one of the rows names
  somebody else. Of two books without a relation, two pairs of which each row is all the other may be, within a minute (``ALONE``), make
  one; a single such pair waits in a question that leans to neither answer. Where the clocks are further apart than ``AT_ONCE``, or
  one row has none, most only happen to look alike: those stand in one list of the whole case (``look_alikes``). Nothing is folded
  for any of it, however well it fits: money sent on through two further accounts of the same
  people at the same second reads just the same.
- ``summary``, ``questions`` and ``answered``: the open questions whose rows stand in the same two books, taken together. One
  answer is written as an answer to each of them (mirror_pairs._checked_couple), and says nothing of what a later file brings.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import time, timedelta
import hashlib
import json

from . import account_keys, db, mirror_cards, mirror_pairs

DAYS, AMOUNTS, FIT = 3, 3, (8, 10)
WITHIN = timedelta(minutes=10)
# Seconds: two pairs of books without a relation this near make one, and a single pair AT_ONCE has a question of its own. Of single
# pairs further apart, which one list of the case holds, three in four only happen to look alike (clocks moved by an hour, two hours and a day, real case, 2026-12-30).
ALONE, AT_ONCE = 60, 3
MARGIN = 10  # Seconds by which every other possible counterpart must stand further off than the nearest, for a pair to be clear.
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


def _asked_of(case_id, links):
    return [*mirror_cards._moves_of(case_id), *mirror_cards._columns(links.pairs()), sorted(links.known)]


def _named(case_id, links):
    """The couples of which a row of one book names the other."""
    return {(row["one"], row["two"]) for row in db.q_raw(f"""with {mirror_cards._MOVES},{_SAID}
        select distinct least(own,names) one,greatest(own,names) two from said where names is not null""", _asked_of(case_id, links))}


def _relations(case_id, links):
    """The couples whose rows, each side writing one unknown number for the other or one side nobody, fit too often to be left
    unasked, though neither names the other."""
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
    return {(row["one"], row["two"]) for row in found if all(len(meets[number]) == 1 for number in (row["one_writes"], row["two_writes"]) if number)}


def _rows_that_fit(case_id, links, classes, settled, related, census):
    """[(what the two books are to each other, payment row, receipt row)] of opposite rows nothing written on them speaks against."""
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
                    and p.own in (select own from of_books) and r.own in (select own from of_books)),
            -- Rows without a clock: the only payment and the only receipt of an amount on a day, each the only row of it in its book.
            once as (select amount,currency,clock::date on_day,min(id) filter (where paying) payer,min(id) filter (where not paying) payee from said where names is null
                group by all having count(distinct id) filter (where paying)=1 and count(distinct id) filter (where not paying)=1
                    and bool_or(clock=date_trunc('day',clock))),
            in_book as (select own,amount,currency,clock::date on_day from moves where not inside group by all having count(distinct id)=1),
            lone as (select distinct p.id payer,r.id payee,p.own paid,r.own got,p.number to_number,r.number from_number,p.amount,p.clock,86400.0 gap
                from once o join all_said p on p.id=o.payer and p.names is null join all_said r on r.id=o.payee and r.names is null
                    join in_book a on a.own=p.own and a.amount=o.amount and a.currency=o.currency and a.on_day=o.on_day
                    join in_book b on b.own=r.own and b.amount=o.amount and b.currency=o.currency and b.on_day=o.on_day
                where p.own<>r.own)
        select payer,payee,paid,got,min(gap) gap,bool_or(to_number is null) to_named,bool_or(from_number is null) from_named,bool_or(lone) lone
            from (select *,false lone from near union all select *,false from wide union all select *,false from days union all select *,true from lone)
            group by payer,payee,paid,got order by all""",
                       [*_asked_of(case_id, links), *columns(sorted(related))])
    couples = [one for one in couples if settled.isdisjoint((one["payer"], one["payee"]))]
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
    for one in couples:
        payer, payee = rows.get(one["payer"]), rows.get(one["payee"])
        if (payer is None or payee is None or payer["basis"] != payee["basis"] or not mirror_pairs._may_meet(payer, payee, dated, WITHIN)
                or mirror_pairs._numbers_contradict(references, payer["id"], payee["id"])):
            continue
        # Another person's name stands for somebody else, unless the other row names this very book.
        if (not one["from_named"] and apart(payer["payee_name"], payee)) or (not one["to_named"] and apart(payee["payer_name"], payer)):
            if census is not None:
                census["names somebody else"] += 1
            continue
        fitting.append(({**one, "books": (min(one["paid"], one["got"]), max(one["paid"], one["got"]))}, payer, payee))
    return fitting


def _alone(fitting, related):
    """The pairs of two books without a relation of which each row is the only one the other may be: within a minute, or on the
    day where one has no clock."""
    near = [one for one, *_ in fitting if one["lone"] or one["gap"] <= ALONE]
    count = Counter(one[side] for one in near for side in ("payer", "payee"))
    return [one for one in near if one["books"] not in related and count[one["payer"]] == count[one["payee"]] == 1]


def _clear(linked):
    """{payment: receipt} of the pairs ``linked`` ({payment: {receipt: seconds apart}}) of which each row is the other's nearest,
    AT_ONCE or less away, with every other one either may be at least MARGIN further off."""
    back = defaultdict(dict)
    for payer, receipts in linked.items():
        for payee, gap in receipts.items():
            back[payee][payer] = gap
    found = {}
    for payer, receipts in linked.items():
        payee, gap = min(receipts.items(), key=lambda item: (item[1], item[0]))
        others = [far for one, far in receipts.items() if one != payee] + [far for one, far in back[payee].items() if one != payer]
        if gap <= AT_ONCE and all(far >= gap + MARGIN for far in others):
            found[payer] = payee
    return found


def read(case_id, links, classes, settled, asked, apart=frozenset(), census=None):
    """[(payment row, receipt row)] that wait. ``settled``: the records decided; ``asked``: those that wait already: two of them
    keep the question they have; ``apart``: the pairs told apart, whose rows are free for others. ``classes.lonely`` takes the records of two books that nothing but amounts and times bring
    together, ``classes.alike`` those of them that stand in the list of the case; ``classes.beside`` {record: the rows it could be one with, had it no clear counterpart}. ``census``: {what became of
    a pair: how many}."""
    holders = {}
    def called(name, book):
        if book not in holders:
            holders[book] = {mirror_cards._unmarked(one) for one in mirror_cards._holders(links.holders(book))}
        return bool(name) and mirror_cards._unmarked(name) in holders[book]
    related = _named(case_id, links) | _relations(case_id, links)
    fitting = _rows_that_fit(case_id, links, classes, settled, related, census)
    more = set()
    for one, payer, payee in fitting:
        serial = mirror_pairs._evident_serial(payer["trade_no"])
        if (serial is not None and serial == mirror_pairs._evident_serial(payee["trade_no"])
                or called(payer["payee_name"], one["got"]) or called(payee["payer_name"], one["paid"])):
            more.add(one["books"])
    proper = related | more
    # Two such pairs within a minute are no chance any more. A number that also meets a third book is no hindrance: the money may
    # pass through somebody else, so the question leans to neither answer, but it is asked.
    several = Counter(one["books"] for one in _alone(fitting, proper) if one["gap"] <= ALONE)
    more |= {books for books, count in several.items() if count > 1}
    if more - related:
        # What is further off between these is read only now.
        related |= more
        fitting = _rows_that_fit(case_id, links, classes, settled, related, None)
    single = _alone(fitting, related)
    alone = {(one["payer"], one["payee"]): one["gap"] <= AT_ONCE and not one["lone"] for one in single}
    linked = defaultdict(dict)
    for one, payer, payee in fitting:
        if one["books"] in related and frozenset((payer["id"], payee["id"])) not in apart:
            linked[payer["id"]][payee["id"]] = one["gap"]
    clear = _clear(linked)
    taken = {**clear, **{payee: payer for payer, payee in clear.items()}}
    pairs, waiting = [], set(asked)
    # What stands within two minutes first; what is further off only where neither row has a question by then; last what nothing
    # but amount and time brings together.
    for step in ("two minutes", "further off", "without a relation"):
        added = set()
        for one, payer, payee in fitting:
            both = {payer["id"], payee["id"]}
            if both <= asked:
                continue
            if step == "without a relation":
                if (payer["id"], payee["id"]) not in alone or both & waiting:
                    continue
            elif one["books"] not in related or (one["gap"] <= _NEAR) is not (step == "two minutes") or both <= waiting:
                continue
            elif step == "further off" and both & waiting:
                # The row that waits has a nearer counterpart: the other is shown beside that question as left over.
                for row, other in ((payer["id"], payee["id"]), (payee["id"], payer["id"])):
                    if row in waiting:
                        classes.beside[row].add(other)
                continue
            elif clear.get(payer["id"]) != payee["id"] and both & taken.keys():
                # One of them has its clear counterpart: this one is shown beside that question, not drawn into it.
                for row, other in ((payer["id"], payee["id"]), (payee["id"], payer["id"])):
                    if row in taken and other not in taken:
                        classes.beside[row].add(other)
                continue
            if one["books"] not in proper:
                classes.lonely |= both
            if step == "without a relation" and not alone[payer["id"], payee["id"]]:
                classes.alike |= both
                if census is not None:
                    census["in the list of the case"] += 1
            # A pair told apart is listed with its answer, and holds neither row from what else it may be.
            if frozenset(both) not in apart:
                added |= both
            pairs.append(({**payer, "other": payer["payee_account"]}, {**payee, "other": payee["payer_account"]}))
        waiting |= added
        if census is not None:
            census["asked, " + step] += len(added)
    # What waits after all is left over by no question.
    for row, others in classes.beside.items():
        others -= waiting
    if census is not None:
        census["clear pairs"] += len(clear)
        census["left over beside a question"] += len(set().union(*classes.beside.values()))
    return pairs


def even(facts):
    """Whether a question's suggested pairs take in every record of it."""
    return bool(facts.get("pair_count")) and facts["pair_count"] == facts.get("payer_count") == facts.get("payee_count")


def _in_order(case_id, held):
    """Give the questions of a couple that have as many payments as receipts, and no full set of suggested pairs, one in the order of
    time: which account a row means may be open, but not between these two books. Each pair no further apart than ``WITHIN``, or on
    one day where a row has no clock, and none told apart or of contradicting numbers; else the question is left as it is."""
    from . import event_resolution
    lacking = [one for one in held if not one["oversize"] and one["facts"].get("payer_count") == one["facts"].get("payee_count") and not even(one["facts"])]
    if not lacking:
        return
    ids = sorted({flow_id for one in lacking for flow_id in one["sides"]})
    rows = {row["id"]: row for row in db.q_raw("""select id,trade_time,case when trade_time_utc is not null then 'utc' else 'unqualified' end basis,
        coalesce(trade_time_utc,trade_time) clock from effective_flows where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, ids])}
    references = event_resolution.declared_references(case_id, ids)
    apart = {pair for pair, (relation, _) in mirror_pairs._standing_facts(case_id)[0].items() if relation == "separate"}
    dayless = lambda row: row["trade_time"].time() == time.min
    for one in lacking:
        payers, payees = (sorted((rows[flow_id] for flow_id, at in one["sides"].items() if at == side and flow_id in rows and rows[flow_id]["trade_time"]),
                                 key=lambda row: (row["clock"], row["id"])) for side in ("payer", "payee"))
        pairs = list(zip(payers, payees))
        if len(payers) != len(payees) or len(payers) + len(payees) != len(one["sides"]) or any(
                paid["basis"] != got["basis"] or frozenset((paid["id"], got["id"])) in apart or mirror_pairs._numbers_contradict(references, paid["id"], got["id"])
                or (paid["trade_time"].date() != got["trade_time"].date() if dayless(paid) or dayless(got) else abs(paid["clock"] - got["clock"]) > WITHIN)
                for paid, got in pairs):
            continue
        one["facts"] = {**one["facts"], "pair_count": len(pairs), "pairs": [
            {"kept": str(paid["id"]), "folded": str(got["id"]), "gap_seconds": None if dayless(paid) or dayless(got) else int(abs((paid["clock"] - got["clock"]).total_seconds())),
             "dates": sorted({paid["trade_time"].date().isoformat(), got["trade_time"].date().isoformat()})} for paid, got in pairs]}


def questions(case_id, keys):
    """{group: [every open question of the same two books]} of these open groups, itself among them; each as {key, facts, score,
    oversize, sides}. A group whose rows stand in more than two books is asked about by itself, and so is one payment the two
    write in unlike amounts (mirror_unequal): what counts of it no answer about the others says. The pairs in the list of the
    case are asked about there."""
    rows = db.q_raw("""with placed as materialized (
            select g.group_key,m.flow_id,m.side,coalesce(i.ledger,f.self_account) own from mirror_groups g
                join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
                join effective_flows f on f.case_id=g.case_id and f.id=m.flow_id
                left join standing_ledger_identities i on i.case_id=f.case_id and i.member=f.self_account
            where g.case_id=? and g.verdict is null),
        couples as materialized (select group_key,min(own) one,max(own) two,list(flow_id order by flow_id) ids,list(side order by flow_id) sides
            from placed group by group_key having count(distinct own)=2 and count(own)=count(*))
        select c.*,g.facts_json,g.score_same,g.oversize from couples c join mirror_groups g on g.case_id=? and g.group_key=c.group_key
            where (c.one,c.two) in (select (one,two) from couples where group_key in (select unnest(?::varchar[]))) order by c.group_key""",
                    [case_id, case_id, sorted(keys)]) if keys else []
    of = defaultdict(list)
    for row in rows:
        facts = json.loads(row["facts_json"])
        if (facts.get("lead") or {}).get("payer") or facts.get("look_alike"):
            continue
        of[row["one"], row["two"]].append({"key": row["group_key"], "facts": facts, "score": row["score_same"],
                                           "oversize": row["oversize"], "sides": dict(zip(map(int, row["ids"]), row["sides"]))})
    for held in of.values():
        _in_order(case_id, held)
    return {one["key"]: held for held in of.values() for one in held if one["key"] in keys}


def answerable(case_id, held):
    """Of these questions of a couple those that "the same" answers, and why each of the others is left out: ``([question], {key: reason})``."""
    why = {}
    for one in held:
        facts = one["facts"]
        if one["oversize"]:
            why[one["key"]] = "oversize"
        elif facts.get("payer_count") != facts.get("payee_count"):
            why[one["key"]] = "uneven"
        elif not even(facts) or facts.get("answer_contradicted"):
            why[one["key"]] = "unpaired"
    left = {one["key"]: stated(one) for one in held if one["key"] not in why}
    refused = mirror_pairs.refused_cards(case_id, [pair for pairs in left.values() for pair in pairs])
    why |= {key: "disputed" for key, pairs in left.items() if not refused.isdisjoint(pairs)}
    return [one for one in held if one["key"] not in why], why


def stated(one):
    """[(payment, receipt)] of a question's suggested pairs."""
    return [tuple(sorted((int(pair["kept"]), int(pair["folded"])), key=lambda flow_id: one["sides"][flow_id] != "payer")) for pair in one["facts"]["pairs"]]


def summary(case_id, groups):
    """{group: what is asked about its two books altogether} of the open groups among these; and, of one that was answered so,
    how many stand by that answer."""
    found, told = {}, {}
    # The rows beside a clear pair are those left over that no question holds.
    in_question = lambda ids: {row["flow_id"] for row in db.q_raw("""select m.flow_id from mirror_group_members m join mirror_groups g
        on g.case_id=m.case_id and g.group_key=m.group_key where m.case_id=? and m.flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(ids)])} if ids else set()
    for key, held in questions(case_id, {group["group_key"] for group in groups if group["verdict"] is None}).items():
        if len(held) < 2:
            continue
        if held[0]["key"] in told:
            found[key] = told[held[0]["key"]]
            continue
        beside = {row for one in held for row in one["facts"].get("beside", ())}
        sums = Counter()
        # Number and sum are of what "the same" would write, and of nothing else.
        answered_by_one, why = answerable(case_id, held)
        for one in answered_by_one:
            sums[one["facts"]["currency"]] += mirror_pairs.Decimal(one["facts"]["amount"]) * one["facts"]["pair_count"]
        found[key] = told[held[0]["key"]] = {"id": held[0]["key"], "questions": len(held), "payments": sum(one["facts"]["pair_count"] for one in answered_by_one),
                      "sums": [{"currency": currency, "amount": format(amount, ".2f")} for currency, amount in sorted(sums.items())],
                      "leaning": not any(one["facts"].get("only_amount_and_time") for one in held),
                      "beside": len(beside - in_question(beside)),
                      **{reason: sum(one == reason for one in why.values()) for reason in ("uneven", "unpaired", "disputed", "oversize")}}
    answers = _given(case_id) if any(group["verdict"] for group in groups) else {}
    for group in groups:
        if group["verdict"] and (held := answers.get(step := _step_of(answers, map(int, group["member_ids"])))) and len(held) > 1:
            found[group["group_key"]] = {"answered": len(held), **({"whole_case": True} if step.startswith(_LIST) else {})}
    return found


def look_alikes(case_id):
    """The open pairs of the whole case that only an amount and a time bring together, more than AT_ONCE apart or without a clock:
    [{key, facts, score, oversize, sides}], by time."""
    rows = db.q_raw("""select g.group_key,g.facts_json,g.score_same,g.oversize,list(m.flow_id order by m.flow_id) ids,list(m.side order by m.flow_id) sides
        from mirror_groups g join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key join flows f on f.id=m.flow_id
        where g.case_id=? and g.verdict is null and json_extract_string(g.facts_json,'$.look_alike')='true'
        group by all order by min(f.trade_time),g.group_key""", [case_id])
    return [{"key": row["group_key"], "facts": json.loads(row["facts_json"]), "score": row["score_same"], "oversize": row["oversize"],
             "sides": dict(zip(map(int, row["ids"]), row["sides"]))} for row in rows]


def look_alike_set(held):
    """How many pairs the list holds, their sum, and what tells this set from any other (``shown``)."""
    sums = Counter()
    for one in held:
        sums[one["facts"]["currency"]] += mirror_pairs.Decimal(one["facts"]["amount"])
    named = json.dumps(sorted((one["key"], one["facts"]["currency"], one["facts"]["amount"]) for one in held))
    return {"questions": len(held), "sums": [{"currency": currency, "amount": format(amount, ".2f")} for currency, amount in sorted(sums.items())],
            "shown": hashlib.md5(named.encode(), usedforsecurity=False).hexdigest()}


def look_alike_page(case_id, offset, limit):
    """One page of that list, each pair with the account, the holder and the time of its two rows."""
    held = look_alikes(case_id)
    page = held[offset:offset + limit]
    rows = {row["id"]: row for row in db.q_raw("""select id,trade_time,amount,currency,self_account account,self_name holder from effective_flows
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted({flow_id for one in page for flow_id in one["sides"]})])}
    def side(one, which):
        row = rows[next(flow_id for flow_id, at in one["sides"].items() if at == which)]
        return {"id": str(row["id"]), "trade_time": row["trade_time"].isoformat(sep=" ") if row["trade_time"] else None,
                "amount": format(row["amount"], ".2f"), "currency": row["currency"], "account": row["account"] or None, "holder": row["holder"] or None}
    return {**look_alike_set(held), "offset": offset, "limit": limit,
            "items": [{"group_key": one["key"], "payer": side(one, "payer"), "payee": side(one, "payee")} for one in page]}


def unchanged(case_id, shown):
    """Refuse an answer about a list other than the one the user saw."""
    from .services.cases import ServiceError
    if (now := look_alike_set(look_alikes(case_id)))["shown"] != shown:
        sums = "、".join(f"{'¥' if item['currency'] == 'CNY' else item['currency'] + ' '}{mirror_pairs.Decimal(item['amount']):,.2f}" for item in now["sums"])
        raise ServiceError(409, "mirror_look_alikes_changed",
                           f"待定的同额流水已变为 {now['questions']:,} 对，合计 {sums}，请重新核对" if now["questions"] else "已没有待定的同额流水")


_LIST = "list:"  # What the step of an answer about the list of the case begins with.


def _given(case_id):
    """{step: {decision: its records' sides}} of the standing answers the user gave of two books, or of the list of the case, in one step."""
    facts, _, decisions = mirror_pairs._standing(case_id)
    standing = sorted({key for _, key in facts.values() if decisions[key]["actor"] == "user"})
    found = defaultdict(dict)
    for row in db.q_raw("""select decision_id,json_extract_string(try_cast(basis_json as json),'$.couple') step from mirror_decisions
            where case_id=? and decision_id in (select unnest(?::varchar[])) and contains(basis_json,'"couple"')""", [case_id, standing]) if standing else ():
        if row["step"]:
            found[row["step"]][row["decision_id"]] = decisions[row["decision_id"]]["sides"]
    return dict(found)


def _step_of(answers, members):
    """The step in which these records were answered, the last there is."""
    named = set(members)
    return next((step for step, held in reversed(answers.items()) if any(len(named & sides.keys()) > 1 for sides in held.values())), None)


def answered(case_id, members):
    """{record: side} of every standing answer given in one step with that on these records."""
    answers = _given(case_id)
    return {flow_id: side for sides in answers.get(_step_of(answers, members), {}).values() for flow_id, side in sides.items()}
