"""What two books have between them that nobody has settled: asked about as one question of the couple, and answered in one step.

Two parts:

- ``read``: which payments wait although no rule for a named account brings their two rows together. A couple of books has a
  relation where a row of one names the other (its account, or a card tied to it), or where each writes a number nothing in
  the case explains and enough speaks for the two: ``DAYS`` days with ``AMOUNTS`` amounts on which ``FIT`` of one side's rows
  have a counterpart, the other holder's name beside a number, or one bank number on both rows. Of such a couple nothing stays
  silent that fits by amount, side and time (``WITHIN``, or the day where a row has no clock), unless one of the rows names
  somebody else. Nothing is folded for it, however well it fits: money sent on through two further accounts of the same
  people at the same second reads just the same.
- ``summary``, ``questions`` and ``answered``: the open questions whose rows stand in the same two books, taken together. One
  answer is written as an answer to each of them (mirror_pairs._checked_couple), and says nothing of what a later file brings.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
import json

from . import account_keys, db, mirror_cards, mirror_pairs

DAYS, AMOUNTS, FIT = 3, 3, (8, 10)
WITHIN = timedelta(minutes=10)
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


def read(case_id, links, classes, settled, asked, census=None):
    """[(payment row, receipt row)] that wait. ``settled``: the records decided; ``asked``: those that wait already: two of them
    keep the question they have. ``census``: {what became of a pair: how many}."""
    from . import event_resolution
    named = _named(case_id, links)
    related = named | _relations(case_id, links)
    columns = lambda pairs: [[one for one, _ in pairs], [two for _, two in pairs]]
    couples = db.q_raw(f"""with {mirror_cards._MOVES},{_SAID}, related as (select unnest(?::varchar[]) one,unnest(?::varchar[]) two),
            of_books as (select one own from related union select two from related), all_said as (select * from said),
            near as ({_met(_NEAR, "p.number<>'' and r.number<>''")}),
            wide as ({_met(_WIDE, "p.own in (select own from of_books) and r.own in (select own from of_books)")}),
            days as (select p.id payer,r.id payee,p.own paid,r.own got,p.number to_number,r.number from_number,p.amount,p.clock,86400.0 gap
                from all_said p join all_said r on p.paying and not r.paying and p.amount=r.amount and p.currency=r.currency and p.clock::date=r.clock::date
                where p.own<>r.own and (p.names is null or p.names=r.own) and (r.names is null or r.names=p.own)
                    and (p.clock=date_trunc('day',p.clock) or r.clock=date_trunc('day',r.clock))
                    and p.own in (select own from of_books) and r.own in (select own from of_books))
        select payer,payee,paid,got,min(gap) gap,bool_or(to_number is null) to_named,bool_or(from_number is null) from_named,
                (least(paid,got),greatest(paid,got)) in (select (one,two) from related) related
            from (select * from near union all select * from wide union all select * from days) group by payer,payee,paid,got""",
                       [*_asked_of(case_id, links), *columns(sorted(related))])
    couples = [one for one in couples if settled.isdisjoint((one["payer"], one["payee"])) and not {one["payer"], one["payee"]} <= asked]
    if not couples:
        return []
    ids = sorted({one[side] for one in couples for side in ("payer", "payee")})
    own = {row["flow_id"] for row in db.q_raw("""select flow_id from own_transfers where case_id=? and (own or direction='unknown')
        and flow_id in (select unnest(?::bigint[]))""", [case_id, ids])}
    _, paired = classes.reversals
    rows = {row["id"]: row for row in mirror_cards._read_open(case_id, dict.fromkeys(ids, (None, None, False)))
            if row["id"] not in own and row["id"] not in paired and row["event"] != "confirmed" and classes.rep(row["id"]) == row["id"]}
    dated, references = mirror_cards._dated(case_id, list(rows.values())), event_resolution.declared_references(case_id, list(rows))
    apart, holders, fitting = mirror_cards._Names(links), {}, []
    def called(name, book):
        if book not in holders:
            holders[book] = {mirror_cards._unmarked(one) for one in mirror_cards._holders(links.holders(book))}
        return bool(name) and mirror_cards._unmarked(name) in holders[book]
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
        serial = mirror_pairs._evident_serial(payer["trade_no"])
        if not one["related"] and (serial is not None and serial == mirror_pairs._evident_serial(payee["trade_no"])
                                   or called(payer["payee_name"], one["got"]) or called(payee["payer_name"], one["paid"])):
            related.add((min(one["paid"], one["got"]), max(one["paid"], one["got"])))
        fitting.append((one, payer, payee))
    pairs, waiting = [], set(asked)
    # What stands within two minutes first; what is further off only where neither row has a question by then.
    for near in (True, False):
        added = set()
        for one, payer, payee in fitting:
            both = {payer["id"], payee["id"]}
            if ((one["gap"] <= _NEAR) is not near or (min(one["paid"], one["got"]), max(one["paid"], one["got"])) not in related
                    or (both <= waiting if near else both & waiting)):
                continue
            added |= both
            pairs.append(({**payer, "other": payer["payee_account"]}, {**payee, "other": payee["payer_account"]}))
        waiting |= added
        if census is not None:
            census["asked, two minutes" if near else "asked, further off"] += len(added)
    if census is not None:
        census["of books without a relation"] += sum((min(one["paid"], one["got"]), max(one["paid"], one["got"])) not in related for one, *_ in fitting)
    return pairs


def even(facts):
    """Whether a question's suggested pairs take in every record of it."""
    return bool(facts.get("pair_count")) and facts["pair_count"] == facts.get("payer_count") == facts.get("payee_count")


def questions(case_id, keys):
    """{group: [every open question of the same two books]} of these open groups, itself among them; each as {key, facts, score,
    oversize, sides}. A group whose rows stand in more than two books is asked about by itself, and so is one payment the two
    write in unlike amounts (mirror_unequal): what counts of it no answer about the others says."""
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
        if (facts.get("lead") or {}).get("payer"):
            continue
        of[row["one"], row["two"]].append({"key": row["group_key"], "facts": facts, "score": row["score_same"],
                                           "oversize": row["oversize"], "sides": dict(zip(map(int, row["ids"]), row["sides"]))})
    return {one["key"]: held for held in of.values() for one in held if one["key"] in keys}


def summary(case_id, groups):
    """{group: what is asked about its two books altogether} of the open groups among these; and, of one that was answered so,
    how many stand by that answer."""
    found = {}
    for key, held in questions(case_id, {group["group_key"] for group in groups if group["verdict"] is None}).items():
        if len(held) < 2:
            continue
        sums = Counter()
        for one in held:
            sums[one["facts"]["currency"]] += mirror_pairs.Decimal(one["facts"]["amount"]) * one["facts"]["pair_count"]
        found[key] = {"id": held[0]["key"], "questions": len(held), "payments": sum(one["facts"]["pair_count"] for one in held),
                      "sums": [{"currency": currency, "amount": format(amount, ".2f")} for currency, amount in sorted(sums.items())],
                      "uneven": sum(one["oversize"] or not even(one["facts"]) for one in held), "oversize": sum(bool(one["oversize"]) for one in held)}
    answers = _given(case_id) if any(group["verdict"] for group in groups) else {}
    for group in groups:
        if group["verdict"] and (held := answers.get(_step_of(answers, map(int, group["member_ids"])))) and len(held) > 1:
            found[group["group_key"]] = {"answered": len(held)}
    return found


def _given(case_id):
    """{step: {decision: its records' sides}} of the standing answers the user gave of two books in one step."""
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
