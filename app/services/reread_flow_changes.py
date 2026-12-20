"""Match counted P5 flows across all their original rows before counting changes."""
from decimal import Decimal

from .. import db


def remember_counted(case_id):
    """Before withdrawal, keep the IDs that a new link could already be supporting."""
    db.x("create temp table reread_counted as select case_id, id from case_source_effective_flows(?)", [case_id])


def match(key, partitions):
    """Match payments and populate reread_unmatched for the totals and original-row samples.

    A posting can be carried by a different original, even one outside the
    current pass. Its ID survives in that case. Re-imported postings get new
    IDs, so pair those by the same physical row and business facts. An equal
    amount (or even identical facts on unrelated rows) never creates an edge.
    """
    db.x("""create temp table reread_edges as
        with touched as (select flow_id from reread_bflows where counted
                         union all select flow_id from reread_aflows where counted)
        select id bid, id aid from reread_counted
        semi join touched on flow_id=id
        semi join source_effective_flows using (case_id, id)""")
    db.x("drop table reread_counted")
    for _, predicate in partitions():
        db.x(f"""insert into reread_edges
            select distinct b.flow_id, a.flow_id
            from (select * from reread_bflows where counted and {predicate}) b
            join (select * from reread_aflows where counted and {predicate}) a
            using ({key}, fact_hi, fact_lo)""")

    # Finish matching *all* partitions before looking at an isolated row.
    # A covered flow gaining/losing a link still changes the row fingerprint
    # in _diff, but it is no longer a candidate for a monetary change there.
    for index, predicate in partitions():
        write = "create temp table reread_unmatched as" if index == 0 else "insert into reread_unmatched"
        db.x(f"""{write}
            with remaining as (
                select 'b' side, b.* from reread_bflows b anti join reread_edges on flow_id=bid
                where counted and {predicate}
                union all
                select 'a' side, a.* from reread_aflows a anti join reread_edges on flow_id=aid
                where counted and {predicate}),
            ranked as (select *, row_number() over (partition by {key}, side order by fact_digest, flow_id) rank,
                              count(*) filter (where side='b') over (partition by {key}) ub,
                              count(*) filter (where side='a') over (partition by {key}) ua
                       from remaining)
            select * exclude (ub, ua),
                   case when rank <= least(ub, ua) then 'changed' when side='a' then 'added' else 'removed' end kind
            from ranked""")
    # If a payment has changed on its original row, another row gaining
    # or losing support for that payment is not a second monetary change.
    db.x("""delete from reread_unmatched u using
            (select distinct side, flow_id from reread_unmatched where kind='changed') c
            where u.kind <> 'changed' and u.side=c.side and u.flow_id=c.flow_id""")


def _splits_and_folds():
    # Only branched components can change multiplicity. Either endpoint
    # may be outside the re-read, so get the amount from the captured side.
    pairs = db.q_raw("""with bd as (select bid from reread_edges group by bid having min(aid) <> max(aid)),
            ad as (select aid from reread_edges group by aid having min(bid) <> max(bid)),
            changed as (select distinct bid, aid from reread_edges
                        where bid in (select bid from bd) or aid in (select aid from ad))
        select bid, aid, coalesce(currency,'') currency, amount
        from reread_bflows b join changed on b.flow_id=changed.bid where b.counted
        union
        select bid, aid, coalesce(currency,'') currency, amount
        from reread_aflows a join changed on a.flow_id=changed.aid where a.counted and bid=aid""")
    db.x("drop table reread_edges")
    parent = {}

    def find(node):
        while parent.setdefault(node, node) != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for pair in pairs:
        left, right = find(("b", pair["bid"])), find(("a", pair["aid"]))
        if left != right:
            parent[left] = right
    components = {}
    for pair in pairs:
        entry = components.setdefault(find(("b", pair["bid"])), {"b": set(), "a": set(), "currency": pair["currency"],
                                                                 "amount": Decimal(pair["amount"])})
        entry["b"].add(pair["bid"])
        entry["a"].add(pair["aid"])
    for entry in components.values():
        delta = len(entry["a"]) - len(entry["b"])
        if delta:
            kind = "added" if delta > 0 else "removed"
            yield entry["currency"], kind, abs(delta), abs(delta) * entry["amount"]


def totals(key):
    """Derive case and currency counts from the same distinct payments."""
    lines = {}

    def line(currency):
        return lines.setdefault(currency, {"currency": currency, "added": 0, "removed": 0, "changed": 0,
                                           "added_amount": Decimal("0.00"), "removed_amount": Decimal("0.00")})

    # A gained or lost supporting row still has a currency. Report zero
    # payments for it when all the underlying postings were already counted.
    for row in db.q_raw(f"""with links as (select {key} from reread_keys where link_changed and kind='other')
            select coalesce(currency,'') currency from reread_bflows semi join links using ({key}) where counted
            union select coalesce(currency,'') currency from reread_aflows semi join links using ({key}) where counted"""):
        line(row["currency"])

    for row in db.q_raw("""select currency, kind, count(*) n, sum(cast(amount as decimal(38,2))) total
            from (select distinct flow_id, coalesce(currency,'') currency, amount, kind from reread_unmatched
                  where side='a' or kind='removed') group by currency, kind"""):
        entry = line(row["currency"])
        kind = row["kind"]
        entry[kind] += row["n"]
        if kind != "changed":
            entry[f"{kind}_amount"] += row["total"]
    for currency, kind, count, amount in _splits_and_folds():
        entry = line(currency)
        entry[kind] += count
        entry[f"{kind}_amount"] += amount

    counts = {kind: sum(row[kind] for row in lines.values()) for kind in ("added", "removed", "changed")}
    currencies = [{**row, "added_amount": format(row["added_amount"], ".2f"),
                   "removed_amount": format(row["removed_amount"], ".2f")} for _, row in sorted(lines.items())]
    return {**counts, "total": sum(counts.values()), "by_currency": currencies}
