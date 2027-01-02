"""The open questions of one couple of books on one card, answered together (v100).

Two books that hold many of the same transfers, where no row names the other book, raise one question for each payment
(mirror_couples), and every one of them is read by the same few facts. The card lists them all; the user leaves out
those the answer is not about. Only questions alike share a card (``_kind``): of the same two books and currency, of one payment
and one receipt each, standing equally near in time, with the same said of their numbers, and with nothing that speaks against them.

An answer is stored for each pair by itself, as if it had been given on its own question (mirror_pairs._checked): a file that
comes or goes touches the pairs it concerns, and each may be taken back alone. All are written with one calculation, or none.
"""
from __future__ import annotations

from . import db, mirror_couples, mirror_pairs

# So many pairs stand on one card; the others follow on the next one.
MOST = 2000


def _kind(facts):
    """What the question rests on, or None where it is none of these."""
    pairs = facts.get("pairs") or [{}]
    gap = pairs[0].get("gap_seconds")
    if (not (facts.get("neither_named") or facts.get("other_person")) or len(pairs) != 1 or gap is None or gap > mirror_pairs.TOLERANCE.total_seconds()
            or any(facts.get(name) for name in ("lead", "rule", "dormant", "reference_conflict", "order_conflict", "serial_conflict",
                                                "reciprocal_balance_gaps", "ambiguous_accounts", "answer_contradicted", "met"))):
        return None
    return "moment" if gap <= mirror_couples.AT_ONCE else "minutes", facts.get("unnamed"), bool(facts.get("same_serial")), bool(facts.get("other_person"))


def _alike(case_id, group_key):
    """[(group, its payment, its receipt)] of the open questions like this one, itself first and the others in time order, and their kind."""
    import json
    stored = db.q_raw("select facts_json,verdict,oversize from mirror_groups where case_id=? and group_key=?", [case_id, group_key])
    if not stored or stored[0]["verdict"] is not None or stored[0]["oversize"] or (kind := _kind(json.loads(stored[0]["facts_json"]))) is None:
        return [], None
    # Two rows a question, whose books are these two: whichever of them paid.
    rows = db.q_raw("""with own as (select f.self_account book,f.currency,m.side from mirror_group_members m join ledger_key_flows f on f.case_id=m.case_id and f.id=m.flow_id
                where m.case_id=? and m.group_key=?),
            open as (select m.group_key,m.flow_id,m.side from mirror_group_members m join mirror_groups g using (case_id,group_key)
                where case_id=? and g.verdict is null and not g.oversize qualify count(*) over (partition by m.group_key)=2),
            stands as (select o.group_key,o.side,f.id,f.self_account book,f.currency,coalesce(f.trade_time_utc,f.trade_time) clock
                from ledger_key_flows f join open o on o.flow_id=f.id where f.case_id=? and f.self_account in (select book from own))
        select p.group_key,p.id payer,r.id payee,g.facts_json from stands p join stands r on r.group_key=p.group_key and r.side='payee' and r.book<>p.book and r.currency=p.currency
            join mirror_groups g on g.case_id=? and g.group_key=p.group_key
        where p.side='payer' and p.currency in (select currency from own) order by p.group_key<>?,p.clock,p.id""",
                    [case_id, group_key, case_id, case_id, case_id, group_key])
    return [(row["group_key"], row["payer"], row["payee"]) for row in rows if _kind(json.loads(row["facts_json"])) == kind], kind


def card(case_id, group_key):
    """The card this question stands on with others, or None where it stands alone: {total, moment: whether all
    stand at one moment, other_person: whether one row of each writes another person's name than the account table gives, items: [{group_key, payer, payee}]}."""
    found, kind = _alike(case_id, group_key)
    if len(found) < 2:
        return None
    shown = found[:MOST]
    ids = {flow_id for _, *pair in shown for flow_id in pair}
    rows = {row["id"]: row for row in db.q_raw(f"""select id,trade_time,amount,currency,summary,trade_no,balance from {db.case_flows(case_id)}
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted(ids)])}
    sources = mirror_pairs._pair_sources(case_id, ids)
    return {"total": len(found), "moment": kind[0] == "moment", "other_person": kind[3], "items": [
        {"group_key": key, "payer": mirror_pairs._pair_row(rows[payer], sources.get(payer)), "payee": mirror_pairs._pair_row(rows[payee], sources.get(payee))}
        for key, payer, payee in shown if payer in rows and payee in rows]}


def decide(case_id, group_key, pairs, verdict, expected_revision):
    """Store the user's answer for each of ``pairs`` ([(group, payment, receipt)]) of the card of ``group_key``. Refused (409) as a whole
    where the analysis or one of the questions has changed, or one is not on that card."""
    from . import analysis_snapshot
    from .services import tracing
    from .services.cases import ServiceError
    changed = ServiceError(409, "mirror_group_changed", "同笔分组已变化，请重新打开追踪核对")
    with db.case_headroom("pair_decision", case_id), tracing.following(case_id), db._lock, db.case_transaction(case_id):
        if analysis_snapshot.revision(case_id) != expected_revision:
            raise ServiceError(409, "analysis_revision_stale", "分析已更新，请重新打开追踪核对后再认定")
        asked = [(key, int(payer), int(payee)) for key, payer, payee in pairs]
        if len(set(asked)) != len(asked) or not set(asked) <= set(_alike(case_id, group_key)[0]):
            raise changed
        answered = mirror_pairs.answered_cards(case_id)
        checked = mirror_pairs._checked_each(case_id, asked, verdict)
        decisions = [decision for one in checked for decision in mirror_pairs._store(case_id, one)]
        revision = mirror_pairs._apply_answers(case_id, answered)
    return {"decisions": len(decisions), "verdict": verdict, "analysis_revision": revision}
