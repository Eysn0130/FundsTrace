"""Selected, evidence-bounded economic funds without changing source ledgers.

Callers hold db._lock or a complete private read snapshot across selection,
revision and projection. SQL inputs are
trusted application queries returning original flow columns, including balance;
they must not contain this module's reserved fact/observation column names.
Representative IDs only make display stable: they confer no temporal ordering.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
import re

from . import db
from .bank_single_postings import POLICY as SINGLE_POSTING_POLICY
from .money import money_decimal
from .table_import import _ISO_CURRENCIES

POLICY = "evidence-bounded-funds-v1"
SOURCE_POLICY = "source-observations-v1"
SELECTION_POLICY = "selected-transactions-v1"
CHUNK = 4096
_CURRENCIES_SQL = "(" + ",".join("'" + value + "'" for value in sorted(_ISO_CURRENCIES)) + ")"


def ordinary_source(source_sql):
    """Exclude globally contradicted event groups, retaining source history."""
    return f"""select eligible.* from ({source_sql}) eligible where not exists (
        select 1 from event_members conflict where conflict.case_id=eligible.case_id
            and conflict.flow_id=eligible.id and conflict.status='conflict')"""


def ordinary_rows(case_id, rows):
    """Filter already loaded representatives using the current case decision."""
    ids = [int(row['id']) for row in rows]
    blocked = set()
    for start in range(0, len(ids), CHUNK):
        blocked.update(str(row['flow_id']) for row in db.q_raw(
            "select flow_id from event_members where case_id=? and status='conflict' "
            "and flow_id in (select unnest(?::bigint[]))", [case_id, ids[start:start + CHUNK]]))
    return [row for row in rows if str(row['id']) not in blocked]


def payments(rows):
    """How many payments these facts are. What a payment's receipts leave uncovered is none of its own; the other
    currency of a payment written in two is one where its currency stands alone."""
    several = len({row.get("currency") or "" for row in rows if row.get("fact_joined")} | {row.get("currency") or "" for row in rows}) > 1
    return len(rows) - sum(bool(row.get("fact_joined")) and (several or bool(row.get("fact_rest"))) for row in rows)


def transaction_fields(rows):
    """Ordinary scalars; pending linkage keeps observation amounts separate."""
    totals = {}
    pending = sum(bool(row.get("fact_time_pending") or row.get("fact_pair_pending")) for row in rows)
    with localcontext() as context:
        context.prec = 50
        for row in rows:
            currency = row.get('currency') or ''
            value = money_decimal(row['amount']) if row.get('amount') is not None else None
            previous = totals.get(currency, Decimal(0))
            totals[currency] = previous + value if previous is not None and value is not None else None
    amounts = [{'currency': currency, 'amount': format(value, '.2f') if value is not None else None}
               for currency, value in sorted(totals.items())]
    return {**({'pending_observation_count': pending} if pending else {}), 'cnt': payments(rows), 'total': '0.00' if not rows else amounts[0]['amount'] if len(amounts) == 1 and amounts[0]['currency'] else None,
            'amount_totals': amounts}


def currency_transactions(rows):
    """One line per currency of ``from_rows`` rows: the canvas's own count and total (``transaction_fields``)."""
    grouped = {}
    for row in rows:
        grouped.setdefault(row.get("currency") or "", []).append(row)
    lines = []
    for currency, values in sorted(grouped.items()):
        fields = transaction_fields(values)
        lines.append({"currency": currency, "count": fields["cnt"], "amount": fields["amount_totals"][0]["amount"],
                      "observations": sum(row["observation_count"] for row in values)})
    return lines


def undecided_by_currency(case_id, two_sided, same_side):
    """How many of these undecided groups (group keys) hold records of each currency ("" where none is stated)."""
    counts = {}
    for table, keys in (("mirror_group_members", two_sided), ("same_side_group_members", same_side)):
        if not keys:
            continue
        for row in db.q_raw(f"""select coalesce(f.currency,'') currency,count(distinct m.group_key) n
                from {table} m join effective_flows f on f.case_id=m.case_id and f.id=m.flow_id
                where m.case_id=? and m.group_key in (select unnest(?::varchar[])) group by 1""", [case_id, keys]):
            counts[row["currency"]] = counts.get(row["currency"], 0) + row["n"]
    return counts


def _two_sided(case_id, wanted=None):
    """The undecided two-ledger groups with a counted record on either side (of ``wanted`` only, where given), and how
    the open pairs between some of their rows are read: ``(whole, pairs)``, a pair as the records either end may be."""
    from . import mirror_pairs
    chosen, ids = ("", []) if wanted is None else (" and m.flow_id in (select unnest(?::bigint[]))", [wanted])
    groups = {}
    for row in db.q_raw(f"""select m.group_key,m.side,f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
                f.trade_time,f.trade_time_utc,case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis
            from mirror_groups g join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
            join effective_flows f on f.case_id=m.case_id and f.id=m.flow_id
            where g.case_id=? and g.verdict is null{chosen}
            order by m.group_key,m.flow_id""", [case_id, *ids]):
        groups.setdefault(row["group_key"], {"payer": [], "payee": []})[row["side"]].append(row)
    groups = [group for group in groups.values() if group["payer"] and group["payee"]]
    if not groups:
        return [], None
    standing, _ = mirror_pairs._standing_facts(case_id)
    apart = frozenset(pair for pair, (relation, _) in standing.items() if relation == "separate")
    dated = mirror_pairs._precision(case_id, [row for group in groups for side in group.values() for row in side])

    def read(payers, payees):
        found = mirror_pairs._open_pairs(payers, payees, apart, dated)
        if len(found) <= mirror_pairs.OPEN_PAIR_LIMIT:
            return True, [((payer,), (payee,)) for payer, payee in found]
        # Past the limit the pairs are not listed: any payer with any payee, as the canvas marks it.
        return False, [tuple([row["id"] for row in rows] for rows in (payers, payees))]

    return groups, read


def open_two_sided(case_id):
    """The open pairs of each undecided two-ledger group of the case, as ``read`` of ``_two_sided`` gives them."""
    groups, read = _two_sided(case_id)
    return [read(group["payer"], group["payee"]) for group in groups]


def undecided_among(case_id, selections):
    """For each selection of facts, how many undecided groups it holds both records of.

    A selection lists its facts, each as the IDs of the records it counts
    once. A group counts where two records of an open pair stand on two
    selected facts: the selection's amount may then count one payment twice.
    A pair with one record outside the selection does not touch its amount
    (the canvas's own reading, ``mirror_pairs.pending_on_canvas``).
    """
    from . import same_side_pairs

    selections = [[tuple(map(int, fact)) for fact in selection] for selection in selections]
    wanted = sorted({flow_id for selection in selections for fact in selection for flow_id in fact})
    if not wanted:
        return [0] * len(selections)
    # Each group as its open pairs, a pair as the records either end may be.
    undecided, crowded = [], {}
    groups, read = _two_sided(case_id, wanted)
    for group in groups:
        whole, found = read(group["payer"], group["payee"])
        if not whole:
            crowded[len(undecided)] = group
        undecided.append(found)
    for group in same_side_pairs.undecided_groups(case_id, wanted):
        members = [int(value) for value in group["member_ids"]]
        undecided.append([(members, members)] if group["open_pairs"] is None
                         else [((int(left),), (int(right),)) for left, right in group["open_pairs"]])
    holding = {}
    for number, found in enumerate(undecided):
        for flow_id in {flow_id for pair in found for end in pair for flow_id in end}:
            holding.setdefault(flow_id, set()).add(number)

    def holds_both(found, fact_of):
        for pair in found:
            left, right = ({fact_of[flow_id] for flow_id in end if flow_id in fact_of} for end in pair)
            if left and right and len(left | right) > 1:
                return True
        return False

    def pairs_among(number, fact_of):
        # Selections are read together; a group past the limit only as a whole is read again within each.
        if number not in crowded:
            return undecided[number]
        return read(*([row for row in crowded[number][side] if row["id"] in fact_of] for side in ("payer", "payee")))[1]

    counts = []
    for selection in selections:
        fact_of = {flow_id: number for number, fact in enumerate(selection) for flow_id in fact}
        near = {number for flow_id in fact_of for number in holding.get(flow_id, ())}
        counts.append(sum(holds_both(pairs_among(number, fact_of), fact_of) for number in near))
    return counts


def canvas_ledger_summary(case_id, observation_ids, transactions, observation_count, *,
                          source_cache=None, cross_source_only=False):
    """Fold proved mirrors in the canvas display, outside economic projections."""
    from . import event_resolution
    from .services import trial_pair_comparison

    selected = set(map(int, observation_ids))
    if not selected:
        return None
    pairs = trial_pair_comparison.canvas_ledger_pairs(
        case_id, selected, cross_source_display=not cross_source_only, cross_source_only=cross_source_only, source_cache=source_cache)
    if not pairs:
        return None
    governed = {int(row["flow_id"]) for row in event_resolution.members(
        case_id, [key for pair in pairs for key in pair["flow_ids"]])}
    # A record already folded with its two-ledger mirror inside this selection
    # is counted once by the projection; deducting its source pair again would
    # remove a second transaction.
    mirrored = {int(row["flow_id"]) for row in db.q_raw(
        "select flow_id from mirror_pairs where case_id=? and flow_id in (select unnest(?::bigint[])) "
        "and peer_id in (select unnest(?::bigint[]))", [case_id, sorted(selected), sorted(selected)])}
    # So is a same-side payment the user judged one, with two records selected.
    mirrored |= {int(row["flow_id"]) for row in db.q_raw(
        "select m.flow_id from fact_fold_members m join fact_fold_members o on o.case_id=m.case_id "
        "and o.kept_id=m.kept_id and o.flow_id<>m.flow_id where m.case_id=? "
        "and m.flow_id in (select unnest(?::bigint[])) and o.flow_id in (select unnest(?::bigint[]))",
        [case_id, sorted(selected), sorted(selected)])}
    # A user's "two transfers" decision outranks any source pairing (P0-2).
    mirrored |= {int(row["flow_id"]) for row in db.q_raw(
        "select m.flow_id from mirror_group_members m join mirror_groups g on g.case_id=m.case_id "
        "and g.group_key=m.group_key where m.case_id=? and g.verdict='separate' "
        "and m.flow_id in (select unnest(?::bigint[]))", [case_id, sorted(selected)])}
    # A pair inside one undecided possible same transfer stays as recorded
    # until judged, like its edge (P0-3); other source pairs still deduct.
    undecided = {}
    for row in db.q_raw(
            "select m.group_key,m.flow_id from mirror_group_members m join mirror_groups g on g.case_id=m.case_id "
            "and g.group_key=m.group_key where m.case_id=? and g.verdict is null "
            "and m.flow_id in (select unnest(?::bigint[]))", [case_id, sorted(selected)]):
        undecided.setdefault(row["group_key"], set()).add(int(row["flow_id"]))
    pairs = [pair for pair in pairs if not governed.intersection(pair["flow_ids"])
             and not mirrored.intersection(map(int, pair["flow_ids"]))
             and not any(members.issuperset(map(int, pair["flow_ids"])) for members in undecided.values())]
    if not pairs:
        return None

    folded = [pair for pair in pairs if selected.issuperset(pair["flow_ids"])]
    with localcontext() as context:
        context.prec = 50
        deductions = {}
        for pair in folded:
            currency = pair["currency"]
            deductions[currency] = deductions.get(currency, Decimal(0)) + pair["amount"]
        totals = [{"currency": row["currency"],
                   "amount": (format(money_decimal(row["amount"]) - deductions.get(row["currency"], Decimal(0)), ".2f")
                              if row["amount"] is not None else None)}
                  for row in transactions["amount_totals"]]
    return {"policy": "selected-ledger-actions-v1", "count": transactions["cnt"] - len(folded),
            "observation_count": observation_count, "folded_pairs": len(folded), "amount_totals": totals}


def _covered(records, within, scope):
    """What a payment's row still counts beside its receipts (covered_payments), of the facts selected together."""
    same = "a.case_id=b.case_id and a.unit=b.unit" + (f" and a.{scope}=b.{scope}" if scope else "")
    return f"""_funds_units as materialized (
        select {",".join("o." + name for name in within.split(","))},coalesce(o.fact_rep_id,o.id) _funds_share,c.unit,c.side='payer' paying,c.single,c.named,
            min(o.fact_amount) amount,min(o.fact_currency) currency
        from {records} o join covered_payments c on c.case_id=o.case_id and c.flow_id=coalesce(o.fact_rep_id,o.id)
        where o.fact_status<>'confirmed' group by all
    ), _funds_receipts as (
        select {within},unit,min(_funds_share) receipt,sum(amount) amount,min(currency) currency from _funds_units where not paying group by all
    ), _funds_covered as (
        select a.*,b.receipt,a.currency<>b.currency exchanged,
            least(a.amount,greatest(0,sum(a.amount) over (partition by {",".join("a." + name for name in within.split(","))},a.unit
                order by a._funds_share rows unbounded preceding)-b.amount)) uncovered
        from _funds_units a join _funds_receipts b on {same} where a.paying
    )"""


def cte(source_sql, *, include_ids=False, scope=None, unique=False, totals=False, ends=False, own=False):
    """WITH prefix exposing original selected_observations and selected_facts.

    Source joins may repeat an ID; an observation is one (case_id,id). Confirmed
    events merge only selected observations, represented by the selected
    member whose original row comes first by content (_funds_event_keys).
    Unresolved observations remain distinct rows without a uniqueness claim.

    ``scope`` names a source column that splits the input into independent
    selections of one case (one per account): each is folded as if it had been
    selected alone. Pending-link flags still read the whole input.

    ``unique`` states that the source holds each (case_id,id) once, as a filter
    over effective_flows or effective_visible_flows does. Ranking every row of
    a large case only to find no repetition takes more memory than its budget.

    ``totals`` is for adding up only. Most records of a large case are in no
    event, fold or pending link; they then pass by without being looked up or
    held, and a pending flag of theirs reads false where a listing gives null.
    ``fact_single_posting`` is false for them too: only an event is ever posted once.

    A payment two books write in unlike amounts, answered one (covered_payments), counts by its receipts. Its own row
    is a fact of what they leave uncovered, if anything (``fact_rest`` as below). ``fact_joined``: that fact is no payment more.
    Where the row names the account that got the receipts, the uncovered part is not that account's. ``ends``: the source has a payee_account, which such a fact then does not
    name. ``own``: the source is what one account's own totals read (_own_payer, _own_payee); they leave out what another
    account paid that way.
    """
    if scope is not None and not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", scope):
        raise ValueError("invalid funds scope column")
    within = f"case_id,{scope}" if scope else "case_id"
    selected_ids = f""",list(cast(id as varchar) order by id) over (partition by {within},fact_event_id,
        case when fact_event_id is null then id end) observation_ids""" if include_ids else ""
    alone_ids = ",[cast(id as varchar)] observation_ids" if include_ids else ""
    distinct = "" if unique else f"qualify row_number() over (partition by {within},id order by id)=1"
    confirmed = f"""m.confirmed and e.event_id is not null
                and e.amount>0 and e.currency in {_CURRENCIES_SQL}"""
    # Who decides anything about its record, and the records that then take the whole way.
    decided, passing = "", ""
    if totals:
        decided = """, _funds_deciding as materialized (
        select * from (
            select case_id,flow_id id from event_members where status='confirmed'
                or status='unknown' and (reason='time_basis_incomparable' or pending_group is not null)
            union select case_id,flow_id from mirror_pairs union select case_id,kept_id from mirror_pairs
            union select case_id,flow_id from same_side_folds union select case_id,kept_id from same_side_folds
            union select case_id,flow_id from covered_payments
        ) semi join (select distinct case_id from _funds_source) using (case_id)
    ), _funds_decided as materialized (
        select s.* from _funds_selected s semi join _funds_deciding d on d.case_id=s.case_id and d.id=s.id
    )"""
        passing = f"""
        union all
        select s.*,null::varchar,false,false,false,'unresolved',null::varchar,null::bigint,null::bigint,null::bigint,null::varchar,
            s.amount,s.currency,false,false,1::bigint,1::bigint,1::bigint,0::bigint{alone_ids}
        from _funds_selected s anti join _funds_deciding d on d.case_id=s.case_id and d.id=s.id"""
    records = "_funds_decided" if totals else "_funds_selected"
    named = (" replace (" + ",".join(f"case when fact_rest then {empty} else {name} end as {name}" for name, empty in (
        ("payee_account", "null"), *([("_own_payee", "false")] if own else ()))) + ")" if ends or own else "")
    theirs = " and not (fact_rest and not coalesce(_own_payer,false))" if own else ""
    # Isolate joined source filters from DuckDB 1.5.6's window rewrite, whose
    # nullability analysis can miscast a BETWEEN expression.
    # Count relevant reference groups before the wide observation projection;
    # an absent group has the original filtered count of zero.
    return f"""with _funds_source as materialized ({source_sql}),
    _funds_selected as (
        select * from _funds_source {distinct}
    ){decided}, _funds_pending_references as (
        select c.case_id,c.flow_id,min(c.reference_key) reference_key
        from event_observation_cache c join {records} s on s.case_id=c.case_id and s.id=c.flow_id
        group by c.case_id,c.flow_id
    ), _funds_pending_groups as (
        select p.case_id,p.reference_key,count(*) pending_count
        from _funds_pending_references p join event_members m on m.case_id=p.case_id and m.flow_id=p.flow_id
        where m.status='unknown' and m.reason='time_basis_incomparable'
        group by p.case_id,p.reference_key
    ), _funds_members as (
        -- What a member decides, without its texts: a large case holds a member per record.
        select case_id,flow_id,event_id,status='confirmed' confirmed,
            status='unknown' and reason='time_basis_incomparable' time_pending,
            status='unknown' and pending_group is not null pair_pending from event_members
    ), _funds_events as (
        select case_id,event_id,amount,currency,
            json_extract_string(evidence_json,'$.policy')='{SINGLE_POSTING_POLICY}' single_posting from resolved_events
    ), _funds_observed as (
        select s.*,
            case when m.time_pending then p.reference_key end fact_pending_reference,
            m.time_pending and (p.reference_key is null or coalesce(g.pending_count,0)>1) fact_time_pending,
            coalesce(m.pair_pending,false) fact_pair_pending,
            coalesce(e.single_posting,false) fact_single_posting,
            case when {confirmed} then 'confirmed' else 'unresolved' end fact_status,
            case when {confirmed} then e.event_id else null end fact_event_id,
            case when {confirmed} then null else coalesce(mp.kept_id,ss.kept_id) end fact_rep_id,
            case when {confirmed} then null else ss.kept_id end fact_same_side_kept,
            case when {confirmed} then null else mp.peer_id end fact_mirror_peer_id,
            case when {confirmed} then null else mp.rule end fact_mirror_rule,
            case when {confirmed} then e.amount else s.amount end fact_amount,
            case when {confirmed} then e.currency else s.currency end fact_currency,
            -- Only these can share their fact with another selected record: the members of
            -- an event, the records of a fold, and any record that a fold is kept as.
            coalesce({confirmed},false) or mp.kept_id is not null or ss.kept_id is not null
                or exists (select 1 from same_side_folds k where k.case_id=s.case_id and k.kept_id=s.id)
                or exists (select 1 from mirror_pairs k where k.case_id=s.case_id and k.kept_id=s.id) _funds_shared
        from {records} s
        left join _funds_members m on m.case_id=s.case_id and m.flow_id=s.id
        left join _funds_pending_references p on p.case_id=s.case_id and p.flow_id=s.id
        left join _funds_pending_groups g on g.case_id=s.case_id and g.reference_key=p.reference_key
        left join _funds_events e on e.case_id=m.case_id and e.event_id=m.event_id
        left join same_side_folds ss on ss.case_id=s.case_id and ss.flow_id=s.id
        left join mirror_pairs mp on mp.case_id=s.case_id and mp.flow_id=coalesce(ss.kept_id,s.id)
    ), selected_observations as not materialized (
        select * exclude (_funds_shared) from _funds_observed
    ), {_covered("_funds_observed", within, scope)}, _funds_counted as (
        select o.* replace (
                case when v.uncovered=0 and not v.exchanged then v.receipt else o.fact_rep_id end as fact_rep_id,
                case when v.uncovered>0 and not v.exchanged then v.uncovered else o.fact_amount end as fact_amount,
                o._funds_shared or exists (select 1 from covered_payments k where k.case_id=o.case_id and k.flow_id=coalesce(o.fact_rep_id,o.id))
                    as _funds_shared),
            coalesce(v.exchanged or v.single and v.uncovered>0,false) fact_joined,
            coalesce(v.named and v.uncovered>0 and not v.exchanged,false) fact_rest,
            coalesce(v.uncovered=0 and not v.exchanged,false) _funds_absorbed,coalesce(o.fact_rep_id,o.id) _funds_own
        from _funds_observed o left join _funds_covered v on v.case_id=o.case_id{f" and v.{scope}=o.{scope}" if scope else ""}
            and v._funds_share=coalesce(o.fact_rep_id,o.id) and o.fact_status<>'confirmed'
    ), _funds_event_records as materialized (
        -- A confirmed event is represented by its member whose original row
        -- comes first by content (member digest and size, physical row,
        -- member path: same_side_pairs.stable_keys), never by the lower ID,
        -- so neither the import order nor a container chooses it.
        -- Joined first and compared after: the engine would otherwise order the
        -- original rows of the whole case before looking up these few.
        select s.case_id,s.id,(m.sha256,m.size_bytes,r.source_row,r.member_path) original
        from {records} s
        join event_members em on em.case_id=s.case_id and em.flow_id=s.id and em.status='confirmed'
        join flow_sources fs on fs.case_id=s.case_id and fs.flow_id=s.id
        join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        where r.disposition in ('imported','duplicate')
    ), _funds_event_keys as (
        select case_id _funds_key_case,id _funds_key_flow,min(original) _funds_key from _funds_event_records group by all
    ), _funds_ranked as (
        -- One fact per event, else per fold: a same-side payment the user
        -- judged one (same_side_folds) joins its kept record, and that record
        -- its two-ledger mirror, so one fact may hold more than two records.
        select * exclude (_funds_key_case,_funds_key_flow,_funds_key,_funds_shared,_funds_absorbed,_funds_own),
            row_number() over (partition by {within},fact_event_id,
                case when fact_event_id is null then coalesce(fact_rep_id,id) end
                order by _funds_absorbed,id<>coalesce(fact_rep_id,id),_funds_key nulls last,id) _funds_rank,
            count(*) over (partition by {within},fact_event_id,
                case when fact_event_id is null then coalesce(fact_rep_id,id) end) observation_count,
            count(*) filter (where fact_same_side_kept is null or fact_same_side_kept=id) over (partition by {within},
                fact_event_id,case when fact_event_id is null then _funds_own end) _funds_mirror_count,
            -- All records of one same-side class share its fact's partition.
            count(fact_same_side_kept) over (partition by {within},
                fact_event_id,case when fact_event_id is null then _funds_own end) _funds_same_side_count{selected_ids}
        from _funds_counted left join _funds_event_keys on _funds_key_case=case_id and _funds_key_flow=id
        where _funds_shared
        union all
        -- Every other record is a fact of its own. A large case holds mostly
        -- these, and its budget no window over them.
        select * exclude (_funds_shared,_funds_absorbed,_funds_own),1::bigint,1::bigint,1::bigint,0::bigint{alone_ids}
        from _funds_counted where not _funds_shared{passing}
    ), selected_facts as (
        select * exclude (amount,currency,balance,fact_amount,fact_currency,_funds_rank,fact_rep_id,
                          fact_mirror_peer_id,fact_mirror_rule,fact_same_side_kept,_funds_mirror_count,_funds_same_side_count){named},
            amount observation_amount,currency observation_currency,balance observation_balance,
            fact_amount amount,fact_currency currency,
            case when fact_status='confirmed' and not fact_single_posting then null else balance end balance,
            -- A receipt that covers its payment's row is the record kept, though no fold names it.
            case when observation_count>=2 then coalesce(fact_rep_id,case when fact_status='unresolved' then id end) end fact_rep_id
        from _funds_ranked where _funds_rank=1{theirs}
    ), ordinary_facts as (select * from selected_facts),
    listed_facts as (
        -- Row listings: a confirmed event shows its representative; every other
        -- observation keeps its own row. A mirror pair present in full marks
        -- its later (folded) row, which the UI renders light and links; so
        -- does a same-side payment judged one with two or more records shown.
        -- A row is listed at the amount its book writes, whatever of it still counts.
        select * exclude (amount,currency,balance,fact_amount,fact_currency,_funds_rank,fact_rep_id,fact_joined,fact_rest,
                          fact_mirror_peer_id,fact_mirror_rule,fact_same_side_kept,_funds_mirror_count,_funds_same_side_count)
                replace (case when fact_status='confirmed' then observation_count else 1 end as observation_count),
            amount observation_amount,currency observation_currency,balance observation_balance,
            case when fact_status='confirmed' then fact_amount else amount end amount,fact_currency currency,
            case when fact_status='confirmed' and not fact_single_posting then null else balance end balance,
            cast(null as bigint) fact_rep_id,
            -- A mirror role only with its peer in the partition (both representatives).
            case when fact_mirror_rule is not null and _funds_mirror_count=2 and fact_mirror_rule<>'pending'
                and (fact_same_side_kept is null or fact_same_side_kept=id)
                then case when id=fact_rep_id then 'kept' else 'folded' end end mirror_role,
            case when fact_mirror_rule is not null and _funds_mirror_count=2 and fact_mirror_rule<>'pending'
                and fact_mirror_rule<>'mutual_group' and (fact_same_side_kept is null or fact_same_side_kept=id)
                then fact_mirror_peer_id end mirror_peer_id,
            case when fact_same_side_kept is not null and _funds_same_side_count>=2
                then case when id=fact_same_side_kept then 'kept' else 'folded' end end same_side_role,
            case when fact_same_side_kept is not null and _funds_same_side_count>=2
                then fact_same_side_kept end same_side_kept_id
        from _funds_ranked where _funds_rank=1 or fact_status<>'confirmed'
    ) """


def totals_cte(source_sql):
    """``cte`` for adding up a selection that holds each record once, with the accounts at its ends."""
    return cte(f"""select case_id,id,payer_account,payee_account,amount,currency,balance
        from ({source_sql}) _funds_input""", unique=True, totals=True, ends=True)


def _result(aggregates, *, meta=None):
    if meta is None:
        meta = next(row for row in aggregates if row["is_total"])
    if meta.get("case_count", 0) > 1 or meta.get("missing_case", False):
        raise ValueError("funds projection requires one case scope")
    observations = int(meta["observations"] or 0)
    confirmed = int(meta["confirmed"] or 0)
    unresolved = int(meta["unresolved"] or 0)
    folded = int(meta.get("folded") or 0)
    unknown_currency = bool(meta["unknown_currency"])
    unknown_amount = bool(meta["unknown_amount"])
    totals = []
    with localcontext() as context:
        context.prec = 50
        for row in sorted((row for row in aggregates if not row["is_total"]),
                          key=lambda row: (row["funds_currency"] is None, row["funds_currency"] or "")):
            lower = row["lower_amount"] or Decimal(0)
            upper = None if unknown_currency or row["unknown_amount"] else lower + (row["unresolved_amount"] or Decimal(0))
            totals.append({"currency": row["funds_currency"],
                           "amount": format(lower, ".2f") if upper is not None and upper == lower else None,
                           "lower": format(lower, ".2f"), "upper": format(upper, ".2f") if upper is not None else None})
    return {"policy": POLICY,
            "status": "unknown" if unknown_currency or unknown_amount else "bounded" if unresolved else "exact",
            "observation_count": observations, "confirmed_event_count": confirmed,
            "unresolved_observation_count": unresolved,
            # Present only when a two-ledger mirror fold is in the selection.
            **({"folded_observation_count": folded} if folded else {}),
            "count": {"lower": confirmed, "upper": confirmed + unresolved - folded}, "totals": totals}


def summary_query(source_sql, group_by=(), *, rollup_groups=None, unique=False, own=False):
    """Aggregation SQL; decode each selected group's small result separately."""
    grouped, aggregate = _summary_parts(group_by, rollup_groups=rollup_groups)
    return cte(source_sql, unique=unique, totals=True, ends="payee_account" in group_by, own=own) + grouped + aggregate


# Whether the rows of one group come from one case, and none without its case.
_ONE_CASE = """case when min(case_id)<>max(case_id) then 2 when count(case_id)>0 then 1 else 0 end case_count,
        bool_or(case_id is null) missing_case"""
_BOUNDS = """sum(observation_count) observations,
        count(*) filter(where fact_status='confirmed') confirmed,
        sum(case when fact_status='unresolved' then observation_count else 0 end) unresolved,
        sum(case when fact_status='unresolved' then observation_count-1+fact_joined::int else 0 end) folded,
        count(*) filter(where funds_currency is null) unknown_currency,
        count(*) filter(where amount is null or amount<0) unknown_amount,
        sum(case when fact_status='confirmed' then amount else 0 end) lower_amount,
        sum(case when fact_status='unresolved' and amount>=0 then amount else 0 end) unresolved_amount"""
_LEDGER = """count(*) filter(where not fact_joined) source_count,count(amount) filter(where not fact_joined) known_amounts,sum(amount) source_amount,
        count(*) filter(where fact_time_pending or fact_pair_pending) pending_observation_count,
        count(*) filter(where fact_pair_pending) pending_pair_observation_count"""


def _account_columns(scoped):
    # Scope grouping only after canonical selection. The grand total keeps
    # every fact, and each affected endpoint keeps all of its counterparties.
    if not scoped:
        return "*"
    return """* replace (
        case when payer_account in (select unnest(?::varchar[])) then payer_account end as payer_account,
        case when payee_account in (select unnest(?::varchar[])) then payee_account end as payee_account)"""


def _summary_parts(group_by=(), *, rollup_groups=None, currency_only=False, with_ledger=False, scoped_accounts=False):
    if any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) for name in group_by):
        raise ValueError("invalid funds grouping column")
    columns = ",".join(group_by)
    prefix = columns + "," if columns else ""
    grouping_sets = f"({columns}),({prefix}funds_currency)"
    grouping_marker = ""
    if rollup_groups is not None:
        if not group_by or any(not set(group) <= set(group_by) for group in rollup_groups):
            raise ValueError("rollup keys must belong to selected groups")
        grouping_sets = ",".join("(" + ",".join(group) + ")" for keys in rollup_groups
                                 for group in (tuple(keys), (*keys, "funds_currency"))
                                 if not currency_only or not group or group[-1] == "funds_currency")
        grouping_marker = f"grouping_id({columns}) _account_group,"
    # Without a grouping column the total row itself spans the selection: no
    # window has to hold every fact to say whether it is one case.
    cases = "" if not columns else """,
            count(distinct case_id) over () _funds_case_count,
            bool_or(case_id is null) over () _funds_missing_case"""
    guard = ("coalesce(max(_funds_case_count),0) case_count,bool_or(_funds_missing_case) missing_case" if columns else
             _ONE_CASE)
    grouped = f""", _funds_grouped as (
        select {_account_columns(scoped_accounts)},case when currency in {_CURRENCIES_SQL} then currency end funds_currency{cases}
        from selected_facts
    ) """
    # ordinary_facts is the same canonical selection as selected_facts.
    # Keep the ledger sum separate from the economic interval, even when
    # both are calculated in the same group. Unknown codes need their own
    # ledger grouping (see graph_summaries).
    ledger = f"""coalesce(funds_currency,'') source_currency,
        {_LEDGER},""" if with_ledger else ""
    return grouped, f"""select {prefix}{grouping_marker}grouping(funds_currency) is_total,funds_currency,{ledger}
        {guard},{_BOUNDS}
        from _funds_grouped group by grouping sets ({grouping_sets})"""


@dataclass(frozen=True)
class LedgerPage:
    """The listed rows of one page, how many rows the listing has, and the totals of its financial records."""
    rows: list
    total: int
    funds: dict
    selected: dict
    currencies: int


@dataclass(frozen=True)
class Financial:
    """The records of a listing that its totals count, where a listing also holds records of no financial book.

    ``selection`` is SQL over the listing's own parameters. ``condition``, over the listing's columns and
    those parameters too, tells what else of a listed record it asks (None: nothing). ``by_ids`` reads the
    records of the book by ``params`` and a list of ids."""
    selection: str
    condition: str | None
    by_ids: str
    params: list


_COUNTED_BY_IDS = 20_000  # So few records are counted by their ids; the filter is not asked of the case again.


def _plain_page(source_sql, params, page_size, offset, payload, financial):
    """The two legacy listing shapes in which the listed and counted records can be identical.

    Check the complete selection contract, including the separate records found only by
    source counterparty, before substituting the stored rows. No other caller opts in.
    """
    from . import scoped_flows, transaction_time
    if not isinstance(financial, Financial) or not financial.params:
        return None
    case = financial.params[0]
    if type(case) is not int or payload != ("select * from visible_flow_rows(?,?::bigint[])", [case]):
        return None
    if (source_sql == "select * from source_visible_flows as flows where case_id = ?" and params == [case]
            and financial == Financial("select * from source_effective_flows as flows where case_id = ?", None,
                "select * from case_source_effective_flows(?) where id in (select unnest(?::bigint[]))", [case])):
        ids = None
        source_sql = "select * from flows where case_id=?"
    elif (source_sql == f"""select * from flows where case_id={case}
            and id in (select unnest(?::bigint[]) union all select unnest(?::bigint[]))"""
            and len(params) == 2 and isinstance(params[0], str) and params[1] == "[]" and financial == Financial(
                f"""select * from {db.case_source_flows(case)}
            where id in (select unnest(?::bigint[])) and id not in (select unnest(?::bigint[]))""", None,
                """select * from case_source_effective_flows(?)
            where id in (select unnest(?::bigint[])) and id in (select unnest(?::bigint[]))""", [case, params[0]])):
        ids = params[0]
    else:
        return None
    if not scoped_flows.plain_listing(case, ids=ids):
        return None
    # No event, pending reference, fold or receipt can alter any of these observations.
    # Check even records outside the page and outside the selected counterparty.
    if db.q_raw("""select 1 from event_members where case_id=$1
            union all select 1 from event_observation_cache where case_id=$1
            union all select 1 from mirror_pairs where case_id=$1
            union all select 1 from same_side_folds where case_id=$1
            union all select 1 from covered_payments where case_id=$1 limit 1""", [case]):
        return None
    # Only a previously counted, small exact-counter block can share a materialized scan.
    # For an entire case, keep two narrow streaming reads and fetch only the page's payload.
    bounded = scoped_flows.bounded_counter(ids)
    source = "_plain_matches" if bounded else f"({source_sql})"
    totals = f"""with ordinary_facts as (
            select case_id,amount,currency,1::bigint observation_count,'unresolved' fact_status,
                false fact_time_pending,false fact_pair_pending,false fact_joined,false fact_rest
            from {source} selected)
        {_SUMMARY_TOTALS}"""
    order = transaction_time.sql_order()
    columns = "case_id,id,trade_time,trade_time_utc,amount,currency,balance"
    page = f"""select {columns},
            null::varchar fact_pending_reference,null::boolean fact_time_pending,false fact_pair_pending,
            false fact_single_posting,'unresolved' fact_status,null::varchar fact_event_id,
            1::bigint observation_count,[cast(id as varchar)] observation_ids,
            amount observation_amount,currency observation_currency,balance observation_balance,
            null::bigint fact_rep_id,null::varchar mirror_role,null::bigint mirror_peer_id,
            null::varchar same_side_role,null::bigint same_side_kept_id
        from (select {columns} from {source} selected order by {order} limit ? offset ?) paged"""
    if bounded:
        [result] = db.q_raw(f"""with _plain_matches as materialized (
                select {columns} from flows where case_id=? and id in (select unnest(?::bigint[])))
            select (select list(t) from ({totals}) t) totals,
                (select list(p order by {order}) from ({page}) p) facts""", [case, ids, page_size, offset])
        ledger, facts = result["totals"], result["facts"] or []
    else:
        ledger = db.q_raw(totals, params)
        facts = db.q_raw(f"{page} order by {order}", [*params, page_size, offset])
    funds, selected, counts = _decode_summaries(ledger)
    rows = _page_rows(source_sql, params, facts, False, (scoped_flows.plain_page_sql(), [case]))
    return LedgerPage(rows, selected["cnt"], funds, selected, len(counts))


def ledger_page(source_sql, params, page_size, offset, *, payload=None, observations=False, order=None, financial=None):
    """One page of a one-case selection holding each (case_id,id) once, read in one scan of it.

    ``payload`` is the (SQL, parameters) the listed rows are read by, given the
    page's ids as its last parameter, if not from the selection itself; its
    columns must depend on (case_id,id) alone.
    ``order`` is a caller's fixed SQL over the narrow columns below, ending in
    id. ``financial`` names the records the totals count, if not all listed.

    A page of a large case costs what its selection's narrow columns cost. No
    wide row is read before the page is known, and no window spans the
    selection: only records that share a fact are ever grouped.
    """
    from . import transaction_time
    if order is None and not observations and db.in_read_snapshot() and not db.snapshot_tables():
        page = _plain_page(source_sql, params, page_size, offset, payload, financial)
        if page is not None:
            return page
    # Fail closed on order changes. The other ledger owner has its own explicit sorts.
    edge_page = (order is not None and payload is not None and not observations
                 and order == f"(trade_time_utc is not null) desc,{transaction_time.sql_clock()} nulls last,id")
    order = order or transaction_time.sql_order()
    listed = "selected_observations" if observations else "listed_facts"
    # Every record is a row of its own, except that a confirmed event shows only its representative, at the event's amount.
    listing, hidden = ("select * from _funds_page_source", "0") if observations else (
        """select s.* replace (coalesce(e.fact_amount,s.amount) as amount) from _funds_page_source s
            left join _funds_page_events e on e.case_id=s.case_id and e.id=s.id where coalesce(e._funds_rank,1)=1""",
        "(select count(*) from _funds_page_events where _funds_rank>1)")
    members = cte("""select s.* from _funds_page_source s semi join event_members m
        on m.case_id=s.case_id and m.flow_id=s.id and m.status='confirmed'""", unique=True)
    facts = cte(_FACT_RECORDS, include_ids=not observations, unique=True)
    asked = financial.condition if financial else None
    columns = "case_id,id,trade_time,trade_time_utc,amount,currency,balance" + (f",coalesce(({asked}),false) _page_counted" if asked else "")
    query = f"""with _funds_page_source as materialized (
        select {columns} from ({source_sql}) flows
    ), _funds_page_events as materialized (
        {members}
        select case_id,id,fact_amount,_funds_rank from _funds_ranked where fact_status='confirmed'
    ), _funds_page_keys as materialized (
        select s.case_id,s.id,row_number() over (order by {order}) _page_position from (
            select * from ({listing}) order by {order} limit ? offset ?) s
    ), _funds_page_facts as (
        {facts}
        select * from {listed} semi join _funds_page_keys using (case_id,id)
    )
    select (select count(*) from _funds_page_source)-{hidden} total,
        (select count(distinct coalesce(currency,'')) from _funds_page_source) currencies,
        (select case when count(*)<={_COUNTED_BY_IDS} then coalesce(list(id){" filter(where _page_counted)" if asked else ""},[]) end
            from _funds_page_source) ids,
        (select count(*) from (select distinct case_id from _funds_page_source)) cases,
        (select list(f order by k._page_position) from _funds_page_facts f join _funds_page_keys k using (case_id,id)) facts"""
    with db.read_lock():
        result = db.q_raw(query, [*(params if asked else ()), *params, page_size, offset])[0]
        if result["cases"] > 1:
            raise ValueError("funds projection requires one case scope")
        # Read apart: together the two hold more of a large case than its budget lets them.
        counted = (source_sql, params) if financial is None else (financial.selection, params) if result["ids"] is None else (
            financial.by_ids, [*financial.params, result["ids"]])
        funds, selected, _ = summaries(*counted, unique=True)
        rows = _page_rows(source_sql, params, result["facts"] or [], observations, payload, edge_page=edge_page)
    return LedgerPage(rows, result["total"], funds, selected, result["currencies"])


# The records of a selection (_funds_page_source) that can share a fact, or a pending reference, with a
# record of its page (_funds_page_keys): the page's facts are decided by these alone. A fold's fact is
# its two-ledger record kept, whose same-side duplicates and mirror each keep one record in turn.
_FACT_RECORDS = """select s.* from _funds_page_source s semi join (
    with events as materialized (
        select case_id,event_id from event_members semi join _funds_page_keys k on k.case_id=event_members.case_id and k.id=flow_id
        where status='confirmed' and event_id is not null
    ), kept as materialized (
        select k.case_id,coalesce(m.kept_id,ss.kept_id,k.id) id from _funds_page_keys k
        left join same_side_folds ss on ss.case_id=k.case_id and ss.flow_id=k.id
        left join mirror_pairs m on m.case_id=k.case_id and m.flow_id=coalesce(ss.kept_id,k.id)
    ), mirrored as materialized (
        select case_id,id from kept
        union select m.case_id,m.flow_id from mirror_pairs m semi join kept k on k.case_id=m.case_id and k.id=m.kept_id
    ), pending as materialized (
        select case_id,reference_key from event_observation_cache c semi join _funds_page_keys k on k.case_id=c.case_id and k.id=c.flow_id
    )
    select case_id,id from _funds_page_keys union select case_id,id from mirrored
    union select ss.case_id,ss.flow_id from same_side_folds ss semi join mirrored k on k.case_id=ss.case_id and k.id=ss.kept_id
    union select m.case_id,m.flow_id from event_members m semi join events e on e.case_id=m.case_id and e.event_id=m.event_id
        where m.status='confirmed'
    union select c.case_id,c.flow_id from event_observation_cache c semi join pending p
        on p.case_id=c.case_id and p.reference_key=c.reference_key
) r on r.case_id=s.case_id and r.id=s.id"""


def _page_rows(source_sql, params, facts, observations, by_ids=None, *, edge_page=False):
    """The page's rows in the order of ``facts``: each fact with the other source columns of its record."""
    keys = [(fact["case_id"], fact["id"]) for fact in facts]
    if not keys:
        return []
    if by_ids:
        payload = db.q_raw(by_ids[0], [*by_ids[1], [number for _, number in keys]])
    else:
        # Bind exact page keys as scalars before fetching payloads. A runtime
        # join can project a whole ID range.
        predicate = " or ".join("(s.case_id=? and s.id=?)" for _ in keys)
        payload = db.q_raw(f"select s.* from ({source_sql}) s where {predicate}",
                           [*params, *[value for key in keys for value in key]])
    indexed = {(row["case_id"], row["id"]): row for row in payload}
    if len(payload) != len(keys) or indexed.keys() != set(keys):
        raise ValueError("funds page payload does not match selected keys")
    fields = ("fact_pending_reference", "fact_time_pending", "fact_pair_pending", "fact_single_posting",
              "fact_status", "fact_event_id")
    fields += (("fact_rep_id", "fact_same_side_kept", "fact_mirror_peer_id", "fact_mirror_rule", "fact_amount", "fact_currency")
               if observations else
               ("observation_count", "observation_ids", "observation_amount", "observation_currency",
                "observation_balance", "amount", "currency", "balance", "fact_rep_id", "mirror_role", "mirror_peer_id",
                "same_side_role", "same_side_kept_id"))
    excluded = () if observations else ("amount", "currency", "balance")
    if edge_page and by_ids and not observations and type(facts) is list and len(keys) <= 500:
        import os
        if os.environ.get("FUNDS_TRACE_EDGE_OVERLAY") == "1":
            # Experimental, off even in native builds. Never reuse a previous page.
            try:
                from . import native
            except ImportError:
                module = None
            else:
                module = native.module
            if (getattr(module, "edge_overlay", None) is not None
                    and all(type(c) is int and type(i) is int for c, i in keys)
                    and all(type(c) is int and type(i) is int for c, i in indexed)):
                try:
                    return module.edge_overlay([indexed[key] for key in keys], facts, fields, excluded)
                except (module.Declined, TypeError, OverflowError):
                    pass
    return [{**{name: value for name, value in indexed[key].items() if name not in excluded},
             **{field: fact[field] for field in fields}} for key, fact in zip(keys, facts)]


def decode_summary(aggregates):
    """Decode one group's rows returned by summary_query, without requerying."""
    return _result(aggregates)


def summary(source_sql, params=None, *, observations=False, selected=False, unique=False):
    """Aggregate a single selected case in SQL; return only small currency rows."""
    with db.read_lock():
        # The totals read only these columns. A whole wide row per record of a
        # large case does not fit the budget, which may not spill.
        query = (source_summary_query(source_sql, canonical=selected)
                 if observations or selected else summary_query(
                     f"select case_id,id,amount,currency,balance from ({source_sql}) _funds_input", unique=unique))
        return (decode_source_summary if observations or selected else decode_summary)(db.q_raw(query, params))


_SUMMARY_TOTALS = f"""
        select grouping(source_currency) is_total,source_currency,{_ONE_CASE},{_LEDGER},{_BOUNDS},
            count(*) filter(where fact_joined and not fact_rest) exchanged from (
            select *,coalesce(currency,'') source_currency,case when currency in {_CURRENCIES_SQL} then currency end funds_currency
            from ordinary_facts) group by grouping sets ((),(source_currency))"""


def summaries(source_sql, params=None, *, unique=False):
    """``(funds, selected, currency counts)`` of one selection from a single scan: ``summary`` both ways.

    The scan groups by every spelling of a currency, as the ledger keeps them.
    The bounds, which collapse the unknown codes, add those groups up."""
    query = cte(f"select case_id,id,amount,currency,balance from ({source_sql}) _funds_input", unique=unique, totals=True)
    with db.read_lock():
        ledger = db.q_raw(query + _SUMMARY_TOTALS, params)
    return _decode_summaries(ledger)


def _decode_summaries(ledger):
    bounds = {}
    with localcontext() as context:
        context.prec = 50
        for row in ledger:
            currency = row["source_currency"] if row["source_currency"] in _ISO_CURRENCIES else None
            held = bounds.setdefault((row["is_total"], currency), {**row, "funds_currency": currency, **dict.fromkeys(_BOUND_SUMS, 0)})
            for field in _BOUND_SUMS:
                held[field] += row[field] or 0
    counts = [{"currency": row["source_currency"], "count": int(row["source_count"] + row["exchanged"])}
              for row in sorted((row for row in ledger if not row["is_total"]), key=lambda row: row["source_currency"])]
    return decode_summary(list(bounds.values())), decode_source_summary(ledger), counts


def grouped_summary(source_sql, params=None, group_by=()):
    """One SQL read returns bounded funds per direction/pair, without ID lists."""
    with db.read_lock():
        rows = db.q_raw(summary_query(source_sql, group_by), params)
        groups = {}
        for row in rows:
            groups.setdefault(tuple(row[name] for name in group_by), []).append(row)
        return {key: decode_summary(values) for key, values in groups.items()}


_ACCOUNT_KEYS = ("payer_account", "payee_account")
_ACCOUNT_GROUPS = ((), ("payer_account",), ("payee_account",), _ACCOUNT_KEYS)
_LEDGER_COUNTS = ("source_count", "pending_observation_count", "pending_pair_observation_count")
_FUNDS_COUNTS = ("observations", "confirmed", "unresolved", "folded", "unknown_currency", "unknown_amount")
_BOUND_SUMS = (*_FUNDS_COUNTS, "lower_amount", "unresolved_amount")


_GRAPH_BOUNDS = ("observations", "confirmed", "unresolved", "folded", "unknown_amount")
_GRAPH_COUNTS = (*_LEDGER_COUNTS, "known_amounts", *_GRAPH_BOUNDS)
_GRAPH_MONEY = ("source_amount", "lower_amount", "unresolved_amount")


def _account_groups(rows):
    buckets = {}
    for row in rows:
        key = (row["_account_group"], row["payer_account"], row["payee_account"])
        buckets.setdefault(key, []).append(row)
    return buckets


def _group_counts(key, rows, fields):
    # The grand total includes the explicit empty grouping set. For the
    # others sum only counts, never money. Case guards are global windows.
    if key[0] == 3:
        return next(row for row in rows if row["is_total"])
    if len(rows) == 1:
        return rows[0]
    return {**rows[0], **{field: sum(row[field] for row in rows) for field in fields}}


def account_summaries(source_sql, params=None, *, observations=False, selected=False, accounts=None, own=False):
    """Group flags distinguish an absent key from a genuine null endpoint."""
    with db.read_lock():
        if observations or selected:
            query = source_summary_query(source_sql, _ACCOUNT_KEYS, rollup_groups=_ACCOUNT_GROUPS,
                                         canonical=selected, currency_only=True, scoped_accounts=accounts is not None, own=own)
            fields, decode = _LEDGER_COUNTS, decode_source_summary
        else:
            grouped, aggregate = _summary_parts(_ACCOUNT_KEYS, rollup_groups=_ACCOUNT_GROUPS, currency_only=True,
                                                 scoped_accounts=accounts is not None)
            query = cte(source_sql, totals=True, ends=True, own=own) + grouped + aggregate
            fields, decode = _FUNDS_COUNTS, _result
        bindings = [*(params or []), accounts, accounts] if accounts is not None else params
        buckets = _account_groups(db.q_raw(query, bindings))
        for key, rows in buckets.items():
            buckets[key] = decode(rows, meta=_group_counts(key, rows, fields))
        return buckets


def _graph_funds(rows):
    """``_result`` of one group, from its rows by spelling of the currency and their money as text."""
    if len(rows) == 1:
        [row] = rows
    else:
        rows = sorted(rows, key=lambda row: (row["currency"] not in _ISO_CURRENCIES, row["currency"]))
        row = {name: sum(row[name] for row in rows) for name in _GRAPH_BOUNDS}
    unresolved, folded, unknown_amount = row["unresolved"], row["folded"], row["unknown_amount"]
    unknown, totals = [], []
    for held in rows:
        if held["currency"] in _ISO_CURRENCIES:
            lower, upper = held["lower_amount"], None if held["unknown_amount"] else held["upper_amount"]
            totals.append({"currency": held["currency"], "amount": lower if upper == lower else None, "lower": lower, "upper": upper})
        else:
            unknown.append(Decimal(held["lower_amount"]))
    if unknown:
        with localcontext() as context:
            context.prec = 50
            totals = [{**total, "amount": None, "upper": None} for total in totals]
            totals.append({"currency": None, "amount": None, "lower": format(sum(unknown), ".2f"), "upper": None})
    result = {"policy": POLICY,
              "status": "unknown" if unknown or unknown_amount else "bounded" if unresolved else "exact",
              "observation_count": row["observations"], "confirmed_event_count": row["confirmed"],
              "unresolved_observation_count": unresolved}
    if folded:
        result["folded_observation_count"] = folded
    result["count"] = {"lower": row["confirmed"], "upper": row["confirmed"] + unresolved - folded}
    result["totals"] = totals
    return result


def _graph_ledger(rows):
    """``decode_source_summary`` of the same rows."""
    if len(rows) == 1:
        [row] = rows
    else:
        rows = sorted(rows, key=lambda row: row["currency"])
        row = {name: sum(row[name] for row in rows) for name in _LEDGER_COUNTS}
    totals = [{"currency": held["currency"],
               "amount": held["source_amount"] if held["known_amounts"] == held["source_count"] else None} for held in rows]
    result = {}
    if row["pending_observation_count"]:
        result["pending_observation_count"] = row["pending_observation_count"]
    if row["pending_pair_observation_count"]:
        result["pending_pair_observation_count"] = row["pending_pair_observation_count"]
    result["cnt"] = row["source_count"]
    result["total"] = "0.00" if not rows else totals[0]["amount"] if len(totals) == 1 and totals[0]["currency"] else None
    result["amount_totals"] = totals
    return result


def graph_summaries(source_sql, params, *, accounts=None):
    """``(funds, ledger)`` of every pair of accounts, every account and the whole selection, from one scan.

    Keyed as ``account_summaries`` keys them, and equal to it both ways. The
    selection holds each record once. Pairs are added up first and the larger
    groups from them, by every spelling of a currency as the ledger keeps them:
    the canvas asks this of a whole case, whose budget holds no window over it."""
    query = totals_cte(source_sql) + f""", _funds_pairs as materialized (
        select case_id,payer_account,payee_account,coalesce(currency,'') currency,{_LEDGER},{_BOUNDS}
        from (select {_account_columns(accounts is not None)},null funds_currency from ordinary_facts) group by all
    ), _funds_sums as (
        select 0 kind,payer_account,payee_account,currency,false mixed,{",".join(_GRAPH_COUNTS)},{",".join(_GRAPH_MONEY)}
        from _funds_pairs
        union all select grouping_id(payer_account,payee_account,currency),payer_account,payee_account,currency,
            coalesce(min(case_id)<>max(case_id),false) or count(case_id)<count(*),
            {",".join(f"sum({name})" for name in (*_GRAPH_COUNTS, *_GRAPH_MONEY))}
        from _funds_pairs group by grouping sets ((payer_account,currency),(payee_account,currency),(currency),())
    ) select kind//2 kind,payer_account payer,payee_account payee,currency,kind=7 whole,mixed,
        {",".join(f"coalesce({name},0)::bigint {name}" for name in _GRAPH_COUNTS)},
        {",".join(f"{name}::decimal(38,2)::varchar {name}" for name in _GRAPH_MONEY[:2])},
        (lower_amount+unresolved_amount)::decimal(38,2)::varchar upper_amount
        from _funds_sums"""
    with db.read_lock():
        rows = db.q_raw(query, [*params, accounts, accounts] if accounts is not None else params)
    groups = {}
    for row in rows:
        if not row["whole"]:
            groups.setdefault((row["kind"], row["payer"], row["payee"]), []).append(row)
        elif row["mixed"]:
            raise ValueError("funds projection requires one case scope")
    groups.setdefault((3, None, None), [])
    return ({key: _graph_funds(values) for key, values in groups.items()},
            {key: _graph_ledger(values) for key, values in groups.items()})


def undrawn_records(case_id, canvas_id, source_sql, params):
    """The canvas's records with no account to draw, and every other record there of their payments.

    ``source_sql`` narrows the case's visible records to a window. ``_fact`` names the payment and ``_funds_rank``
    the record that stands for it (``undrawn_summary``). A canvas rarely has one: the rest of it is not ranked."""
    from . import canvas_totals, counterparty
    chosen = f"""select f.* from ({source_sql}) f join tracked_flows t on t.case_id=f.case_id and t.flow_id=f.id
        where f.case_id=? and t.canvas_id=?"""
    params = [*params, case_id, canvas_id]
    with db.read_lock():
        found = [row["id"] for row in db.q_raw(f"select f.id from ({chosen}) f where not {counterparty.SQL_DRAWABLE}", params)]
        size = 0
        while size < len(found):
            size, found = len(found), [row["id"] for row in db.q_raw(f"""with payments as materialized ({canvas_totals.COUNTED_TOGETHER}),
                    named as materialized (select unnest(?::bigint[]) id)
                select id from named union select q.flow_id from payments p join payments q on q.payment=p.payment
                    where p.flow_id in (select id from named)""", [case_id, case_id, case_id, found])]
        if not found:
            return []
        return db.q_raw(cte(f"select f.* from ({chosen}) f where f.id in (select unnest(?::bigint[]))", unique=True) + f"""
            select f.id,f.fact_currency currency,f.fact_amount amount,f.trade_time,f.trade_time_utc,f._funds_rank,
                coalesce(f.fact_event_id,'record '||coalesce(f.fact_rep_id,f.id)::varchar) _fact,
                not {counterparty.SQL_DRAWABLE} _undrawn from _funds_ranked f""", [*params, found])


def undrawn_summary(records, drawn=()):
    """The payments of ``undrawn_records`` whose standing record has nothing to draw: their number, and their money by
    currency. ``drawn``: records that a filtered view counts, whose payments stand there."""
    drawn, standing, totals = set(drawn), {}, {}
    for row in records:
        if row["_fact"] not in standing or row["_funds_rank"] < standing[row["_fact"]]["_funds_rank"]:
            standing[row["_fact"]] = row
    elsewhere = {row["_fact"] for row in records if row["id"] in drawn}
    payments = [row for fact, row in standing.items() if row["_undrawn"] and fact not in elsewhere]
    for row in payments:
        totals.setdefault(row["currency"], []).append(row["amount"])
    with localcontext() as context:
        context.prec = 50
        return {"count": len(payments), "amount_totals": [
            {"currency": currency, "amount": None if None in amounts else format(sum(amounts), ".2f")}
            for currency, amounts in sorted(totals.items(), key=lambda item: (item[0] is None, item[0] or ""))]}


def relation_summaries(source_sql, params, *, currency=None):
    """``{(payer, payee): {cnt, total, amount_totals}}`` of a one-case selection holding each record once.

    The ledger figures ``graph_summaries`` gives its pairs, without the rest of it: a whole case has too
    many pairs to describe one more than asked. Each currency of ``amount_totals`` also has its own ``cnt``; a payment
    written in two currencies stands in both and once in the relation's.
    A side no record names is None, however it is written. ``currency`` keeps the payments of one, "" those
    of none stated."""
    query = totals_cte(source_sql) + f""", _funds_relations as materialized (
        select case_id,nullif(payer_account,'') payer,nullif(payee_account,'') payee,coalesce(currency,'') currency,
            count(*) filter(where not (fact_joined and fact_rest)) cnt,count(*) filter(where fact_joined and not fact_rest) joined,
            case when count(amount)=count(*) then sum(amount)::decimal(38,2)::varchar end amount
        from ordinary_facts group by all
    ) select payer,payee,currency,cnt,joined,amount,false mixed from _funds_relations {"where currency=?" if currency is not None else ""}
      union all select null,null,null,null,null,null,true from _funds_relations
        having min(case_id)<>max(case_id) or count(case_id)<count(*)
      order by currency"""
    with db.read_lock():
        rows = db.q_raw(query, params if currency is None else [*params, currency])
    relations = {}
    for row in rows:
        if row["mixed"]:
            raise ValueError("funds projection requires one case scope")
        stated = {"currency": row["currency"], "amount": row["amount"], "cnt": row["cnt"]}
        if held := relations.get((row["payer"], row["payee"])):
            held["cnt"] += row["cnt"] - row["joined"]
            held["total"] = None
            held["amount_totals"].append(stated)
        else:
            relations[row["payer"], row["payee"]] = {
                "cnt": row["cnt"] - (row["joined"] if currency is None else 0), "total": row["amount"] if row["currency"] else None, "amount_totals": [stated]}
    return relations


def profile_summaries(source_sql, params, account, *, observations=False, selected=False):
    """Trim the selected own key while retaining original counterparty keys."""
    source = f"""select f.*,trim(payer_account)=? _own_payer,trim(payee_account)=? _own_payee
        from ({source_sql}) f"""
    columns = ("payer_account", "payee_account", "_own_payer", "_own_payee")
    groupings = ((), ("_own_payer",), ("_own_payee",),
                 ("payer_account", "_own_payee"), ("payee_account", "_own_payer"))
    with db.read_lock():
        query = (source_summary_query(source, columns, rollup_groups=groupings, canonical=selected, own=True)
                 if observations or selected else summary_query(source, columns, rollup_groups=groupings, own=True))
        rows = db.q_raw(query, [account, account, *params])
        groups = {}
        for row in rows:
            flag = row["_account_group"]
            # Omitted-key bits: 15 total, 14 incoming, 13 outgoing,
            # 6 incoming by original payer, 9 outgoing by original payee.
            if flag != 15 and not row["_own_payee" if flag in (6, 14) else "_own_payer"]:
                continue
            key = (flag, row["payer_account"] if flag == 6 else row["payee_account"] if flag == 9 else None)
            groups.setdefault(key, []).append(row)
        return {key: (decode_source_summary if observations or selected else decode_summary)(values) for key, values in groups.items()}


def _row_summary(rows):
    groups = {}
    meta = {"is_total": 1, "observations": 0, "confirmed": 0, "unresolved": 0, "folded": 0,
            "unknown_currency": 0, "unknown_amount": 0}
    with localcontext() as context:
        context.prec = 50
        for row in rows:
            currency = row["currency"] if row["currency"] in _ISO_CURRENCIES else None
            value = row["amount"]
            known_amount = value is not None and value >= 0
            confirmed = row["fact_status"] == "confirmed"
            group = groups.setdefault(currency, {"is_total": 0, "funds_currency": currency,
                "lower_amount": Decimal(0), "unresolved_amount": Decimal(0), "unknown_amount": 0})
            meta["observations"] += row["observation_count"]
            meta["confirmed"] += confirmed
            meta["unresolved"] += 0 if confirmed else row["observation_count"]
            meta["folded"] += 0 if confirmed else row["observation_count"] - 1 + bool(row.get("fact_joined"))
            meta["unknown_currency"] += currency is None
            meta["unknown_amount"] += not known_amount
            group["unknown_amount"] += not known_amount
            if known_amount:
                group["lower_amount" if confirmed else "unresolved_amount"] += value
    return _result([meta, *groups.values()])


def summarize_rows(rows):
    """Pure summary of already canonical selected_facts, including wire money."""
    return _row_summary(_canonical_facts(rows))


def _canonical_facts(rows):
    """Each fact's own summary fields, checked one by one: a large case is never copied to be added up."""
    cases, seen = set(), set()
    for row in rows:
        status, event_id, count = row.get("fact_status"), row.get("fact_event_id"), row.get("observation_count")
        if (status not in {"confirmed", "unresolved"} or type(count) is not int or count < 1
                or status == "unresolved" and (event_id is not None or count != 1 and not (
                    count >= 2 and row.get("fact_rep_id") is not None))
                or status == "confirmed" and not event_id):
            raise ValueError("invalid canonical funds fact")
        if row.get("case_id") is not None:
            cases.add(str(row["case_id"]))
        if status == "confirmed":
            if event_id in seen:
                raise ValueError("funds facts must contain one representative per event")
            seen.add(event_id)
        try:
            amount = money_decimal(row.get("amount"))
        except ValueError:
            amount = None
        if status == "confirmed" and (amount is None or amount <= 0 or row.get("currency") not in _ISO_CURRENCIES):
            raise ValueError("invalid confirmed funds amount")
        yield {"fact_status": status, "observation_count": count, "amount": amount, "currency": row["currency"],
               "fact_joined": row.get("fact_joined", False)}
        if len(cases) > 1:
            raise ValueError("funds projection requires one case scope")


def _selected_id(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 < value < 2 ** 63 else None
    if isinstance(value, str) and value.isascii() and value.isdigit():
        number = int(value)
        return number if 0 < number < 2 ** 63 else None
    return None


def _same_amount(left, right):
    if left is None or right is None:
        return left is right
    try:
        return money_decimal(left) == right
    except ValueError:
        return False


def _as_input_money(value, original):
    return format(value, ".2f") if value is not None and isinstance(original, str) else value


def observation_edges(case_id, source_sql, params):
    """Records whose endpoints differ from their fact's: ``[{id, fact_id, payer_account, payee_account,
    rep_payer, rep_payee}]``.

    Same-side judgments and reciprocal directory ledgers can both join records
    on different edges. Count each fact only on its representative's edge and
    retain the other connections, including in a partial selection."""
    if not db.q_raw("""select 1 from fact_fold_members where case_id=$1 and flow_id<>kept_id
            union all select 1 from covered_payments where case_id=$1 limit 1""", [case_id]):
        return []
    return db.q_raw(totals_cte(source_sql) + """, _funds_edge_reps as (
            select id,payer_account,payee_account,first_value(id) over w fact_id,
                first_value(payer_account) over w rep_payer,first_value(payee_account) over w rep_payee
            from (select * from _funds_ranked where observation_count>1)
            window w as (partition by case_id,fact_event_id,case when fact_event_id is null then coalesce(fact_rep_id,id) end
                order by _funds_rank rows between unbounded preceding and unbounded following))
        select id,fact_id,payer_account,payee_account,rep_payer,rep_payee from _funds_edge_reps
        where coalesce(payer_account,'')<>'' and coalesce(payee_account,'')<>''
          and (rep_payer is distinct from payer_account or rep_payee is distinct from payee_account)
        order by fact_id,payer_account,payee_account,id""", params)


def terminals_counted_elsewhere(case_id, source_sql, params):
    """The selected records with no counterparty whose payment is stood for by a record that is not one of them.

    That payment is counted where its representative is drawn, never on the subtotal line as well."""
    from . import counterparty
    if not db.q_raw("""select 1 from fact_fold_members where case_id=$1 and flow_id<>kept_id
            union all select 1 from event_members where case_id=$1 and status='confirmed'
            union all select 1 from covered_payments where case_id=$1 limit 1""", [case_id]):
        return []
    columns = "case_id,id,payer_account,payee_account,payer_name,payee_name,self_account,own_transfer,summary,channel,amount,currency,balance"
    shared = "select * from _funds_ranked where observation_count>1"
    return [row["id"] for row in db.q_raw(cte(f"select {columns} from ({source_sql}) f", unique=True, totals=True) + f""", _funds_alone as (
            select t.*,first_value(t._alone) over (partition by t.case_id,t.fact_event_id,
                case when t.fact_event_id is null then coalesce(t.fact_rep_id,t.id) end
                order by t._funds_rank rows between unbounded preceding and unbounded following) _stands_alone
            from (select f.case_id,f.id,f.fact_event_id,f.fact_rep_id,f._funds_rank,a.id is not null _alone from ({shared}) f
                left join ({counterparty.terminal_records(shared)}) a on a.id=f.id) t)
        select id from _funds_alone where _alone and not _stands_alone order by id""", params)]


def any_covered(case_id, flow_ids):
    """Whether one of these records is the payer's row of a payment written in unlike amounts (covered_payments)."""
    return bool(db.q_raw("""select 1 from covered_payments c where c.case_id=$1 and c.side='payer' and c.flow_id in (
        select unnest($2::bigint[]) union select kept_id from same_side_folds where case_id=$1 and flow_id in (select unnest($2::bigint[])))
        limit 1""", [case_id, list(flow_ids)]))


def rests(case_id, source_sql, params):
    """``[{id, payer_account, currency, amount, single}]``: what of a selection's payments their receipts leave uncovered
    and no account got.
    ``single``: it is no payment more (a printed fee). ``unexplained``: nor does any row say what it was for."""
    if not db.q_raw("select 1 from covered_payments where case_id=? limit 1", [case_id]):
        return []
    found = db.q_raw(totals_cte(source_sql) + "select id,coalesce(fact_rep_id,id) kept,payer_account,currency,amount,fact_joined single from ordinary_facts "
                     "where fact_rest or coalesce(payee_account,'')='' and fact_status='unresolved' and amount<>observation_amount order by id",
                     params)
    unexplained = {row["flow_id"] for row in db.q_raw("""select c.flow_id from covered_payments c join mirror_groups g on g.case_id=c.case_id
        and g.group_key=c.unit where c.case_id=? and json_extract_string(g.facts_json,'$.lead.kind')='short'""", [case_id])} if found else ()
    return [{**row, "unexplained": row["kept"] in unexplained} for row in found]


def _less_covered(case_id, facts):
    """The facts of one selection, a payment two books write in unlike amounts by its receipts there, as ``cte`` counts it."""
    own = {fact.get("fact_rep_id") or fact["id"]: fact for fact in facts if fact["fact_status"] != "confirmed"}
    units = {}
    for row in db.q_raw("select flow_id,unit,side,single,named from covered_payments where case_id=? order by flow_id", [case_id]):
        if row["flow_id"] in own:
            units.setdefault(row["unit"], {"payer": [], "payee": []})[row["side"]].append((own[row["flow_id"]], row))
    absorbed = set()
    with localcontext() as context:
        context.prec = 50
        for unit in units.values():
            if not unit["payee"]:
                continue
            [receipt, _], left = unit["payee"][0], sum(fact["amount"] for fact, _ in unit["payee"])
            for fact, row in unit["payer"]:
                if fact["currency"] != receipt["currency"]:
                    fact["fact_joined"] = True
                    continue
                uncovered, left = max(fact["amount"] - left, Decimal(0)), max(left - fact["amount"], Decimal(0))
                if uncovered:
                    fact.update(amount=uncovered, fact_rest=row["named"], fact_joined=row["single"])
                else:
                    receipt["observation_count"] += fact["observation_count"]
                    receipt["fact_rep_id"] = receipt.get("fact_rep_id") or receipt["id"]
                    absorbed.add(fact["id"])
    return [fact for fact in facts if fact["id"] not in absorbed]


def from_rows(case_id, rows):
    """Return (representative copies, funds) for loaded rows of this case only.

    No returned member list grows with an event. Original detail fields remain
    on the representative; observation_* retain its original ledger values.
    Hold the caller's snapshot lock while loading rows and calling this helper.
    """
    case_id = _selected_id(case_id)
    if case_id is None:
        raise ValueError("invalid funds case scope")
    selected = {}
    for row in rows:
        flow_id = _selected_id(row.get("id"))
        if flow_id is not None and (row.get("case_id") is None or _selected_id(row["case_id"]) == case_id):
            selected.setdefault(flow_id, row)
    from .source_ledger import settled_flows_sql
    grouped = {}
    with db.read_lock():
        ids, book = sorted(selected), settled_flows_sql(case_id, every=True)
        for start in range(0, len(ids), CHUNK):
            query = cte(f"select * from {book} where case_id=? and id in (select unnest(?::bigint[]))")
            observed = db.q_raw(query + "select id,amount,currency,balance,fact_status,fact_event_id,fact_rep_id,fact_amount,fact_currency,fact_time_pending,fact_pending_reference,fact_pair_pending,fact_single_posting "
                                "from selected_observations order by id", [case_id, ids[start:start + CHUNK]])
            for fact in observed:
                original = selected[fact["id"]]
                if (not _same_amount(original.get("amount"), fact["amount"])
                        or original.get("currency") != fact["currency"]
                        or "balance" in original and not _same_amount(original["balance"], fact["balance"])):
                    raise ValueError("loaded funds rows do not match the current selection snapshot")
                kept = fact.get("fact_rep_id")
                key = (("event", fact["fact_event_id"]) if fact["fact_status"] == "confirmed"
                       else ("mirror", kept) if kept is not None else ("observation", fact["id"]))
                grouped.setdefault(key, []).append(fact)
        # The kept record represents a fold; a confirmed event its member whose
        # original row comes first by content, as the cte ranks them.
        from .same_side_pairs import stable_keys
        order = stable_keys(case_id, [fact["id"] for key, values in grouped.items()
                                      if key[0] == "event" and len(values) > 1 for fact in values])
        facts = []
        for key, values in grouped.items():
            fact = (next((fact for fact in values if fact["id"] == key[1]), values[0]) if key[0] == "mirror" else
                    min(values, key=lambda fact: (fact["id"] not in order, order.get(fact["id"], ()), fact["id"]))
                    if key[0] == "event" else values[0])
            facts.append({**fact, "amount": fact["fact_amount"], "currency": fact["fact_currency"],
                          "observation_count": len(values)})
        facts = _less_covered(case_id, facts)
        facts.sort(key=lambda row: row["id"])
        funds = _row_summary(facts)
        canonical = []
        for fact in facts:
            original = selected[fact["id"]]
            canonical.append({**original, "fact_status": fact["fact_status"], "fact_event_id": fact["fact_event_id"],
                "fact_rep_id": (fact.get("fact_rep_id") if fact["observation_count"] >= 2
                                and fact["fact_status"] != "confirmed" else None),
                "observation_count": fact["observation_count"], "observation_amount": original["amount"],
                "observation_currency": original["currency"], "observation_balance": original.get("balance"),
                "amount": _as_input_money(fact["amount"], original["amount"]), "currency": fact["currency"],
                "balance": None if fact["fact_status"] == "confirmed" and not fact["fact_single_posting"] else original.get("balance"),
                "fact_time_pending": fact.get("fact_time_pending", False), "fact_pending_reference": fact.get("fact_pending_reference"),
                "fact_pair_pending": fact.get("fact_pair_pending", False), "fact_single_posting": fact["fact_single_posting"],
                "fact_joined": bool(fact.get("fact_joined")), "fact_rest": bool(fact.get("fact_rest"))})
        pending_counts = {}
        for row in canonical:
            reference = row.get("fact_pending_reference")
            if reference:
                pending_counts[reference] = pending_counts.get(reference, 0) + 1
        for row in canonical:
            if row.get("fact_pending_reference"):
                row["fact_time_pending"] = pending_counts[row["fact_pending_reference"]] > 1
        return canonical, funds


def public_fields(funds):
    """Legacy display fields expose only exact values; ranges remain in funds."""
    totals = funds["totals"]
    return {"cnt": funds["count"]["lower"] if funds["count"]["lower"] == funds["count"]["upper"] else None,
            "total": "0.00" if not funds["observation_count"] else totals[0]["amount"] if funds["status"] == "exact" and len(totals) == 1 and totals[0]["currency"] is not None else None,
            "amount_totals": [{"currency": row["currency"], "amount": row["amount"]} for row in totals]}


def directional_fields(incoming, outgoing):
    result = {"in_funds": incoming, "out_funds": outgoing}
    for direction, funds in (("in", incoming), ("out", outgoing)):
        fields = public_fields(funds)
        result.update({direction + "_cnt": fields["cnt"], direction + "_amt": fields["total"],
                       direction + "_totals": fields["amount_totals"],
                       direction + "_observation_count": funds["observation_count"]})
    currencies = {item["currency"] for funds in (incoming, outgoing) for item in funds["totals"]}
    unknown_in = any(item["currency"] is None for item in incoming["totals"])
    unknown_out = any(item["currency"] is None for item in outgoing["totals"])
    result["currency_totals"] = [{"currency": currency,
        "in_amt": next((item["amount"] for item in incoming["totals"] if item["currency"] == currency), None if unknown_in else "0.00"),
        "out_amt": next((item["amount"] for item in outgoing["totals"] if item["currency"] == currency), None if unknown_out else "0.00")}
        for currency in sorted(currencies, key=lambda item: item or "")]
    return result


def source_summary_query(source_sql, group_by=(), **options):
    """The complete query of ``_source_summary_parts``."""
    return "".join(_source_summary_parts(source_sql, group_by, **options))


def _source_summary_parts(source_sql, group_by=(), *, rollup_groups=None, canonical=False, currency_only=False,
                         scoped_accounts=False, scope=None, own=False):
    """Exact selected amounts; confirmed events collapse only in canonical mode.

    Unconfirmed observations remain separate, without asserting that proximity
    proves one event or that an observed amount proves settlement. This is a
    direct sum over selected records, never an event interval's upper bound.
    Pending links retain original display values; economic uncertainty is separate.
    """
    if any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) for name in group_by):
        raise ValueError("invalid source grouping column")
    columns = ",".join(group_by)
    prefix = columns + "," if columns else ""
    grouping_sets = f"({columns}),({prefix}source_currency)"
    marker = ""
    if rollup_groups is not None:
        if not group_by or any(not set(group) <= set(group_by) for group in rollup_groups):
            raise ValueError("rollup keys must belong to selected groups")
        grouping_sets = ",".join("(" + ",".join(group) + ")" for keys in rollup_groups
                                 for group in (tuple(keys), (*keys, "source_currency"))
                                 if not currency_only or not group or group[-1] == "source_currency")
        marker = f"grouping_id({columns}) _account_group,"
    relation = "ordinary_facts" if canonical else "_funds_selected"
    money = "amount"
    pending = "case when fact_time_pending or fact_pair_pending then 1 else 0 end" if canonical else "0"
    pending_pair = "case when fact_pair_pending then 1 else 0 end" if canonical else "0"
    # As in _summary_parts: without a grouping column the total row itself spans the selection.
    cases = "" if not columns else """,
            count(distinct case_id) over () _source_cases,
            bool_or(case_id is null) over () _source_missing"""
    guard = "coalesce(max(_source_cases),0) case_count,bool_or(_source_missing) missing_case" if columns else _ONE_CASE
    joined = "fact_joined" if canonical else "false"
    return cte(source_sql, scope=scope, totals=True, ends="payee_account" in group_by, own=own), f""", _source_grouped as (
        select {_account_columns(scoped_accounts)},coalesce(currency,'') source_currency,{money} _source_selected_amount,{pending} _source_pending,{pending_pair} _source_pair_pending,{joined} _source_joined{cases}
        from {relation}
    ) """, f"""select {prefix}{marker}grouping(source_currency) is_total,source_currency,
        {guard},
        count(*) filter(where not _source_joined) source_count,count(_source_selected_amount) filter(where not _source_joined) known_amounts,sum(_source_selected_amount) source_amount,sum(_source_pending) pending_observation_count,
        sum(_source_pair_pending) pending_pair_observation_count
        from _source_grouped group by grouping sets ({grouping_sets})"""


def decode_source_summary(rows, *, meta=None):
    if meta is None:
        meta = next(row for row in rows if row["is_total"])
    if meta.get("case_count", 0) > 1 or meta.get("missing_case", False):
        raise ValueError("source statistics require one case scope")
    totals = [{"currency": row["source_currency"],
               "amount": format(row["source_amount"], ".2f") if row["known_amounts"] == row["source_count"] else None}
              for row in sorted((row for row in rows if not row["is_total"]), key=lambda row: row["source_currency"] or "")]
    return {**({"pending_observation_count": int(meta["pending_observation_count"])} if meta.get("pending_observation_count") else {}),
            **({"pending_pair_observation_count": int(meta["pending_pair_observation_count"])} if meta.get("pending_pair_observation_count") else {}),
            "cnt": int(meta["source_count"]),
            "total": "0.00" if not totals else totals[0]["amount"] if len(totals) == 1 and totals[0]["currency"] else None,
            "amount_totals": totals}


def together(fields, rows):
    """A source summary with these facts added."""
    if not rows:
        return fields
    more = transaction_fields(rows)
    totals = {item["currency"]: item["amount"] for item in fields["amount_totals"]}
    with localcontext() as context:
        context.prec = 50
        for item in more["amount_totals"]:
            before = totals.get(item["currency"], "0.00")
            totals[item["currency"]] = None if None in (before, item["amount"]) else format(Decimal(before) + Decimal(item["amount"]), ".2f")
    amounts = [{"currency": currency, "amount": amount} for currency, amount in sorted(totals.items())]
    return {**fields, "cnt": fields["cnt"] + more["cnt"], "amount_totals": amounts,
            "total": amounts[0]["amount"] if len(amounts) == 1 and amounts[0]["currency"] else None}


def own_account_source(accounts=None):
    """One row per effective flow and account at its ends (``_own_account``), as an
    account's profile selects it. Parameters: the case, then ``accounts`` when given."""
    chosen = " and account in (select unnest(?::varchar[]))" if accounts is not None else ""
    return f"""select f.*,own.account _own_account,
            trim(f.payer_account)=own.account _own_payer,trim(f.payee_account)=own.account _own_payee
        from (select case_id,id,amount,currency,balance,trade_time,trade_time_utc,payer_account,payee_account,payer_bank,payee_bank,
                     case when own_transfer='unknown' then self_account end inside_account
              from effective_flows where case_id=?) f,
            lateral (select distinct account from (select unnest([trim(f.payer_account),trim(f.payee_account),trim(f.inside_account)]) account)
                     where account<>''{chosen}) own"""


def own_account_activity(case_id, accounts):
    """``{account: {total, incoming, outgoing, tmin, tmax, time_basis, banks}}`` for many accounts from one scan.

    Each account's counts, money and time span are those of its profile: its
    flows are folded as selected alone. ``banks`` lists the institutions its
    own side of any of them names."""
    from . import transaction_time
    source, grouped, aggregate = _source_summary_parts(
        own_account_source(accounts), ("_own_account", "_own_payer", "_own_payee"),
        rollup_groups=(("_own_account",), ("_own_account", "_own_payee"), ("_own_account", "_own_payer")),
        canonical=True, scope="_own_account", own=True)
    found = db.q_raw(source + grouped + f""", _own_groups as ({aggregate}), _own_spans as (
            select _own_account,{transaction_time.sql_bounds()} from ordinary_facts group by _own_account
        ), _own_banks as (
            select _own_account,list(distinct bank order by bank) banks from (
                select _own_account,unnest([case when _own_payer then trim(payer_bank) end,
                                            case when _own_payee then trim(payee_bank) end]) bank from _funds_source)
            where coalesce(bank,'')<>'' group by _own_account
        ) select (select list(g) from _own_groups g) groups,
                 (select list(s) from (select s.*,b.banks from _own_spans s left join _own_banks b using (_own_account)) s) spans""",
        [case_id, accounts])[0]
    groups = {}
    for row in found["groups"] or []:
        # Omitted-key bits over (account, payer, payee): 3 total, 2 incoming, 1 outgoing.
        kind = {3: "total", 2: "incoming", 1: "outgoing"}[row["_account_group"]]
        if kind != "total" and not row["_own_payee" if kind == "incoming" else "_own_payer"]:
            continue
        groups.setdefault(row["_own_account"], {}).setdefault(kind, []).append(row)
    return {row["_own_account"]: {
        **{kind: decode_source_summary(rows) if (rows := groups[row["_own_account"]].get(kind)) else empty_source_summary()
           for kind in ("total", "incoming", "outgoing")},
        **{key: row[key] for key in ("tmin", "tmax", "time_basis")}, "banks": row["banks"] or []}
        for row in found["spans"] or []}


def empty_source_summary():
    return {"cnt": 0, "total": "0.00", "amount_totals": []}


def source_directional_fields(incoming, outgoing):
    result = {}
    for direction, fields in (("in", incoming), ("out", outgoing)):
        result.update({direction + "_cnt": fields["cnt"], direction + "_amt": fields["total"],
                       direction + "_totals": fields["amount_totals"]})
    currencies = {row["currency"] for fields in (incoming, outgoing) for row in fields["amount_totals"]}
    result["currency_totals"] = [{"currency": currency,
        "in_amt": next((row["amount"] for row in incoming["amount_totals"] if row["currency"] == currency), "0.00"),
        "out_amt": next((row["amount"] for row in outgoing["amount_totals"] if row["currency"] == currency), "0.00")}
        for currency in sorted(currencies)]
    return result
