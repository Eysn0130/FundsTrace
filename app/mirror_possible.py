"""The pairs of a case that may be one transfer, though nobody is asked about them (``mirror_chances``, v100).

Two books hold an equal payment and receipt, neither row names the other book, and they stand no nearer than chance alone
brings such rows together (``mirror_couples.LIMITS``). Both count, and neither bears a mark. So that they do not go unsaid, the
case shows how many there are and lists them by the two books, with both original rows; the user may say of any that it is
one transfer, or two. Each answer is stored for its pair alone, as any other (``mirror_pairs.decide``), and taken back likewise.
"""
from __future__ import annotations

from . import db, mirror_pairs

# So many couples of books, and pairs of one couple, are shown at a time.
COUPLES, ITEMS = 20, 20
# The pairs of which neither row has since been joined or stands in a question.
_OPEN = """open as materialized (select c.payer_id,c.payee_id from mirror_chances c where c.case_id=? and not exists (select 1 from taken t where t.flow_id in (c.payer_id,c.payee_id)))"""
_TAKEN = """taken as materialized (select flow_id from mirror_pairs where case_id=? union select flow_id from mirror_fold_groups where case_id=?
    union select m.flow_id from mirror_group_members m join mirror_groups g using (case_id,group_key) where g.case_id=? and g.verdict is null)"""


def groups(case_id, flow_ids):
    """The listed pair of exactly these two records, as a group the user may answer."""
    named = sorted({int(flow_id) for flow_id in flow_ids})
    if len(named) != 2 or not db.q_raw("""select 1 from mirror_chances where case_id=? and payer_id in (select unnest(?::bigint[]))
            and payee_id in (select unnest(?::bigint[]))""", [case_id, named, named]):
        return []
    rows = mirror_pairs._member_rows(case_id, set(named))
    group = len(rows) == 2 and mirror_pairs._pair_group(case_id, [rows[flow_id] for flow_id in named], None, {"by_chance": True})
    return [group] if group else []


def listed(case_id, offset=0, couple=None, start=0):
    """{total, couples: how many, items: [{books, total, pairs}]}: the couples of books from ``offset`` on, those with the most pairs first,
    each with its first pairs in time order; or the pairs of one ``couple`` (its two accounts) from ``start`` on."""
    found = db.q_raw(f"""with {_TAKEN}, {_OPEN},
            read as (select o.*,least(p.self_account,r.self_account) one,greatest(p.self_account,r.self_account) two,coalesce(p.trade_time_utc,p.trade_time) clock
                from open o join ledger_key_flows p on p.case_id=? and p.id=o.payer_id join ledger_key_flows r on r.case_id=? and r.id=o.payee_id),
            couples as (select one,two,count(*) pairs,row_number() over (order by count(*) desc,one,two) place,count(*) over () couples,sum(count(*)) over () total
                from read group by one,two),
            shown as (select * from couples where case when ?::varchar is null then place>? and place<=? else one=? and two=? end)
        select s.one,s.two,s.pairs,s.couples,s.total,s.place,r.payer_id,r.payee_id from shown s join read r using (one,two)
        qualify row_number() over (partition by s.place order by r.clock,r.payer_id,r.payee_id) between ? and ? order by s.place,r.clock,r.payer_id,r.payee_id""",
                     [*[case_id] * 6, couple and couple[0], offset, offset + COUPLES, *(sorted(couple) if couple else (None, None)), start + 1, start + ITEMS])
    if not found:
        return {"total": 0, "couples": 0, "items": []}
    ids = {row[side] for row in found for side in ("payer_id", "payee_id")}
    rows = {row["id"]: row for row in db.q_raw(f"""select id,trade_time,amount,currency,summary,trade_no,balance,self_account,
            case when self_account=payer_account then payer_name else payee_name end as holder from {db.case_flows(case_id)}
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted(ids)])}
    sources, items = mirror_pairs._pair_sources(case_id, ids), {}
    for row in found:
        payer, payee = rows[row["payer_id"]], rows[row["payee_id"]]
        item = items.setdefault(row["place"], {"books": [{"account": account, "holder": ""} for account in (row["one"], row["two"])], "total": row["pairs"], "pairs": []})
        for book in item["books"]:
            book["holder"] = book["holder"] or next((one["holder"] for one in (payer, payee) if one["self_account"] == book["account"] and one["holder"]), "")
        item["pairs"].append({"payer": mirror_pairs._pair_row(payer, sources.get(payer["id"])), "payer_account": payer["self_account"],
                              "payee": mirror_pairs._pair_row(payee, sources.get(payee["id"])), "payee_account": payee["self_account"]})
    return {"total": int(found[0]["total"]), "couples": found[0]["couples"], "items": list(items.values())}


def decide(case_id, pairs, verdict, expected_revision):
    """Store the user's answer for each of these listed ``pairs`` ([(payment, receipt)]), all with one calculation or none. Refused (409)
    where the analysis has changed, one is listed no more, or two of them share a record and both would be one transfer."""
    from . import analysis_snapshot
    from .services import tracing
    from .services.cases import ServiceError
    asked = [(int(payer), int(payee)) for payer, payee in pairs]
    with db.case_headroom("pair_decision", case_id), tracing.following(case_id), db._lock, db.case_transaction(case_id):
        if analysis_snapshot.revision(case_id) != expected_revision:
            raise ServiceError(409, "analysis_revision_stale", "分析已更新，请重新打开列表后再认定")
        ids = [flow_id for pair in asked for flow_id in pair]
        if len(set(asked)) != len(asked) or verdict == "same" and len(set(ids)) != len(ids):
            raise ServiceError(409, "mirror_pair_shared", "同一条流水只能与一条对方流水认定为同一笔，请只选其中一对")
        standing = {(row["payer_id"], row["payee_id"]) for row in db.q_raw(f"with {_TAKEN}, {_OPEN} select * from open", [case_id] * 4)}
        if not set(asked) <= standing:
            raise ServiceError(409, "mirror_group_changed", "列表已变化，请重新打开后再认定")
        answered = mirror_pairs.answered_cards(case_id)
        checked = [mirror_pairs._checked(case_id, mirror_pairs.group_key(pair), set(pair), verdict, "user", "group", None) for pair in asked]
        decisions = [decision for one in checked for decision in mirror_pairs._store(case_id, one)]
        revision = mirror_pairs._apply_answers(case_id, answered)
    return {"decisions": len(decisions), "verdict": verdict, "analysis_revision": revision}
