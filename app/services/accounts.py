"""Read-only account registries; account identity never implies a person merge."""

from collections import defaultdict
import unicodedata

from app import analysis_snapshot, db, transaction_time, evidence_resolution
from .cases import ServiceError, require_case


# The case's records are projected once, and of what they name each account keeps its distinct names: a row per
# record, held beside the projection, is more than the interactive budget has for a large case.
_FLOW_ACCOUNTS = """
with flow_names as materialized (
    select distinct party.account, party.name from (
        select unnest([{account: trim(f.payer_account), name: trim(coalesce(f.payer_name, ''))},
                       {account: trim(f.payee_account), name: trim(coalesce(f.payee_name, ''))},
                       {account: case when (l.flow_id is not null or f.own_transfer='unknown') and f.self_account<>'' then trim(f.self_account) end,
                        name: trim(coalesce(nullif(f.self_name,''), case when f.own_transfer='unknown' then f.payer_name end, ''))},
                       {account: nullif(f.source_counter_id, ''), name: f.source_counter_name}]) as party
        from effective_visible_flows f left join source_ledger_index l on l.case_id=f.case_id and l.flow_id=f.id
        where f.case_id=?)
    where party.account is not null
), own_card_names as (
    -- effective_visible_flows leaves out no record of source_visible_flows, which names no account.
    select c.account, list(distinct c.own_card) as cards
    from flow_source_card_aliases c semi join source_visible_flows f on f.case_id=c.case_id and f.id=c.flow_id
    where c.case_id=? group by c.account
), flow_accounts as (
    select account, max(name) as name from flow_names where account<>'' group by account
)
"""

_ITEM_KEYS = ("account", "name", "id_no", "identity_updated_at", "photo_at", "is_main",
              "main_source", "main_marked_at", "has_flows")


def _metadata(source):
    return f"""
    select a.account, coalesce(nullif(m.name,''), f.name, '') as name,
      i.id_no, i.updated_at identity_updated_at, p.updated_at photo_at,
      p.crop_cx, p.crop_cy, p.crop_r,
      m.account is not null is_main,
      case when m.account is null then null when m.source='auto' then 'auto' else 'manual' end main_source,
      m.marked_at main_marked_at, f.account is not null has_flows
    from {source} a
    left join flow_accounts f on f.account=a.account
    left join effective_account_ids i on i.case_id=? and i.account=a.account
    left join effective_account_photos p on p.case_id=? and p.account=a.account
    left join effective_main_accounts m on m.case_id=? and m.account=a.account
    """


def _item(row):
    return {key: row[key] for key in (*_ITEM_KEYS, "display_account", "account_number", "bank", "kind", "cards", "names", "status") if key in row}


SORTS = ("account", "count", "in_amount", "out_amount")
# The last case summed, so that turning pages, taking another column or another currency does not sum it again.
_RANKING = None


def _ranking(cid, sort, currency):
    """Each account's sort key over the whole case; an account without one is absent.

    One currency at a time: amounts of two currencies are never compared.
    """
    global _RANKING
    from .cases import UNMARKED_CURRENCY
    key = str(db.DB_PATH), cid, analysis_snapshot.revision(cid)
    held = _RANKING
    if held is None or held[0] != key or not _rank_current(cid, *held[1][2:]):
        held = _RANKING = key, _read_rankings(cid)
    counts, amounts, state, stamps = held[1]
    if sort == "count":
        return counts, state, stamps
    if not currency:
        if len(amounts) > 1:
            raise ServiceError(422, "currency_required", "本案有多个币种，按金额排序须指定币种")
        if not amounts:
            return {}, state, stamps
        currency = next(iter(amounts))
    elif currency == UNMARKED_CURRENCY:
        currency = ""
    return amounts.get(currency, ({}, {}))[0 if sort == "in_amount" else 1], state, stamps


def _rank_current(cid, state, stamps):
    # Evidence can be damaged or restored without a database revision.
    from app import confirmed_totals
    from . import upgrade_reread
    return state == confirmed_totals.state(cid) and upgrade_reread.support_is_current(stamps)


def _read_rankings(cid):
    """One pass over the case for every column the list can be sorted by: each account's number of transactions,
    and per currency what came in and what went out. An account some amount of which is unknown on a side has no
    sum there. The currencies are those of the case's effective transactions, whether or not any is counted."""
    from app import confirmed_totals, funds_projection
    source = funds_projection.cte(funds_projection.own_account_source(), scope="_own_account", own=True)
    # An account without a transaction has a known count: none.
    counts, amounts = defaultdict(int), {row["currency"]: ({}, {}) for row in db.q_raw(
        "select distinct coalesce(currency,'') currency from effective_flows where case_id=?", [cid])}
    for row in db.q_raw(source + """
        select _own_account account,coalesce(currency,'') currency,count(*) filter (where not fact_joined) n,
               sum(amount) filter (where _own_payee) paid_in,count(*) filter (where _own_payee) in_rows,
               count(amount) filter (where _own_payee) in_known,
               sum(amount) filter (where _own_payer) paid_out,count(*) filter (where _own_payer) out_rows,
               count(amount) filter (where _own_payer) out_known
        from ordinary_facts group by _own_account,coalesce(currency,'')""", [cid]):
        counts[row["account"]] += row["n"]
        incoming, outgoing = amounts.setdefault(row["currency"], ({}, {}))
        if row["in_rows"] and row["in_known"] == row["in_rows"]:
            incoming[row["account"]] = row["paid_in"]
        if row["out_rows"] and row["out_known"] == row["out_rows"]:
            outgoing[row["account"]] = row["paid_out"]
    # What the list shows first is what is certain, so it is ordered by it.
    reading = confirmed_totals.Reading(cid)
    for account, (whole, received, made) in confirmed_totals.open_by_account(reading).items():
        counts[account] -= confirmed_totals.open_count(whole)
        for side, part in enumerate((received, made)):
            for currency, (_, amount) in part.items():
                if account in amounts.get(currency, _NO_SUMS)[side]:
                    amounts[currency][side][account] -= amount
    stamps = reading.questions.carrier_stamps if reading.state == "settled" else {}
    return counts, amounts, reading.state, stamps


_NO_SUMS = {}, {}


def _ranked(accounts, ranking, descending):
    """Known keys in the asked order, then accounts without one; equal keys by account."""
    unknown = [] if isinstance(ranking, defaultdict) else sorted(set(accounts) - ranking.keys())
    known = sorted(set(accounts) - set(unknown))
    return sorted(known, key=ranking.__getitem__, reverse=descending) + unknown


def _with_activity(cid, rows):
    """Attach each listed account's transactions, counted and summed as its profile does."""
    from app import confirmed_totals, funds_projection
    accounts = [row["account"] for row in rows]
    if not accounts:
        return []
    activity = funds_projection.own_account_activity(cid, accounts)
    empty = funds_projection.empty_source_summary()
    idle = {"total": empty, "incoming": empty, "outgoing": empty,
            "tmin": None, "tmax": None, "time_basis": "unqualified", "banks": []}
    items, certain = [], confirmed_totals.Reading(cid)
    for row in rows:
        own = activity.get(row["account"], idle)
        items.append({**_item(row), "cnt": own["total"]["cnt"],
                      "in_cnt": own["incoming"]["cnt"], "in_totals": own["incoming"]["amount_totals"],
                      "out_cnt": own["outgoing"]["cnt"], "out_totals": own["outgoing"]["amount_totals"],
                      **confirmed_totals.of_account(certain, row["account"], own["total"], own["incoming"], own["outgoing"]),
                      **{key: own[key] for key in ("tmin", "tmax", "time_basis", "banks")}})
    return items


@analysis_snapshot.beside_writes("account_activity")
def list_registry(case_id, source="flows", q="", page=1, page_size=30, account_exact=False,
                  sort="account", order=None, currency=None, with_activity=False):
    """``with_activity`` adds each listed account's transactions; a large case reads them slower than the list."""
    with db.read_lock():
        cid = require_case(str(case_id))
        if source not in {"flows", "identity"}:
            raise ServiceError(422, "invalid_account_source", "账户来源无效")
        if sort not in SORTS:
            raise ServiceError(422, "invalid_account_sort", "账户排序方式无效")
        descending = (order or ("asc" if sort == "account" else "desc")) == "desc"
        keyword = q.strip() if account_exact else unicodedata.normalize("NFKC", q).strip().lower()
        plain = source == "flows" and not account_exact and not keyword
        if plain and sort != "account":
            accounts = [row["account"] for row in db.q_raw(_FLOW_ACCOUNTS + "select account from flow_accounts", [cid, cid])]
            return _ranked_page(cid, source, accounts, sort, descending, currency, page, page_size, with_activity)
        if plain:
            # Metadata is at most one row per account and cannot affect an
            # unfiltered count or page membership. Attach it after pagination.
            total = db.q_raw(_FLOW_ACCOUNTS + "select count(*) total from flow_accounts", [cid, cid])[0]["total"]
            query = _FLOW_ACCOUNTS + """, page_accounts as materialized (
                select account from flow_accounts order by account""" + (" desc" if descending else "") + """ limit ? offset ?
            ) """ + _metadata("page_accounts") + " order by a.account" + (" desc" if descending else "")
            rows = db.q(query, [cid, cid, page_size, (page - 1) * page_size, cid, cid, cid])
            evidence_resolution.decorate_accounts(cid, rows)
            return {"case_id": str(cid), "source": source, "total": total, "page": page,
                    "page_size": page_size, "items": _with_activity(cid, rows) if with_activity else [_item(row) for row in rows]}
        source_sql = "flow_accounts" if source == "flows" else """(
            select distinct s.account from effective_account_subjects s
            join account_ids i on i.case_id=s.case_id and i.account=s.raw_account
            where s.case_id=? and s.account<>''
        )"""
        params = [cid, cid] + ([cid] if source == "identity" else []) + [cid] * 3
        if account_exact:
            predicate = "where a.account=?"
            params += [keyword]
        else:
            predicate = """where contains(lower(a.account), ?) or contains(lower(coalesce(i.id_no,'')), ?)
              or contains(lower(coalesce(m.name,'')), ?)
              or exists (select 1 from flow_names n where n.account=a.account and contains(lower(n.name), ?))
              or exists (select 1 from own_card_names oc where oc.account=a.account and contains(lower(array_to_string(oc.cards,' ')), ?))
              or exists (select 1 from counterparty_other_numbers o where o.case_id=? and o.account=a.account and contains(lower(o.other),?))
              or exists (select 1 from resolution_entities e where e.case_id=? and e.entity_id=a.account and
                (contains(lower(e.account_number),?) or contains(lower(e.display_account),?)
                or contains(lower(array_to_string(json_extract_string(e.details_json,'$.cards[*]'),' ')),?)
                or contains(lower(array_to_string(json_extract_string(e.details_json,'$.names[*]'),' ')),?)))"""
            params += [keyword] * 5 + [cid, keyword, cid] + [keyword] * 4
        query = _FLOW_ACCOUNTS + ", registry as (" + _metadata(source_sql) + predicate + ") "
        if sort != "account":
            accounts = [row["account"] for row in db.q_raw(query + "select account from registry", params)]
            return _ranked_page(cid, source, accounts, sort, descending, currency, page, page_size, with_activity)
        total = db.q_raw(query + "select count(*) total from registry", params)[0]["total"]
        rows = db.q(query + "select * from registry order by account" + (" desc" if descending else "") + " limit ? offset ?",
                    [*params, page_size, (page - 1) * page_size])
        evidence_resolution.decorate_accounts(cid, rows)
        return {"case_id": str(cid), "source": source, "total": total, "page": page,
                "page_size": page_size, "items": _with_activity(cid, rows) if with_activity else [_item(row) for row in rows]}


def _ranked_page(cid, source, accounts, sort, descending, currency, page, page_size, with_activity):
    # Decide page membership and render activity against the same evidence.
    # Retry once if an original changes during the read.
    for _ in range(2):
        ranking, state, stamps = _ranking(cid, sort, currency)
        ordered = _ranked(accounts, ranking, descending)
        shown = ordered[(page - 1) * page_size:page * page_size]
        query = _FLOW_ACCOUNTS + ", page_accounts as (select unnest(?::varchar[]) account) " + _metadata("page_accounts")
        found = {row["account"]: row for row in db.q(query, [cid, cid, shown, cid, cid, cid])} if shown else {}
        rows = [found[account] for account in shown]
        evidence_resolution.decorate_accounts(cid, rows)
        result = {"case_id": str(cid), "source": source, "total": len(ordered), "page": page,
                "page_size": page_size, "items": _with_activity(cid, rows) if with_activity else [_item(row) for row in rows]}
        if _rank_current(cid, state, stamps):
            return result
    raise ServiceError(409, "account_evidence_changed", "排序期间原件发生变化，请重新查询。")


@analysis_snapshot.beside_writes("account_profile", book=True)
def account_profile(case_id, account):
    with db.read_lock():
        cid = require_case(str(case_id))
        account = account.strip()
        # Metadata-only accounts are known without fabricating a transaction or node.
        query = _FLOW_ACCOUNTS + """, known_accounts as (
            select account from flow_accounts
            union select account from effective_account_subjects where case_id=?
            union select account from effective_main_accounts where case_id=?
            union select account from focus_nodes where case_id=?
        ) """ + _metadata("known_accounts") + " where a.account=? and a.account<>''"
        found = db.q(query, [cid] * 8 + [account])
        if not found:
            raise ServiceError(404, "account_not_found", "账号不存在或不属于当前案件")
        metadata = found[0]
        result = {"case_id": str(cid), **_item(metadata)}
        result["photo"] = None if metadata["photo_at"] is None else {
            "updated_at": metadata["photo_at"],
            **{key: 0.5 if metadata[key] is None else metadata[key]
               for key in ("crop_cx", "crop_cy", "crop_r")},
        }
        from app import confirmed_totals, funds_projection
        source = """select * from effective_flows where case_id=?
            and (trim(payer_account)=? or trim(payee_account)=? or own_transfer='unknown' and trim(self_account)=?)"""
        selection = [cid, account, account, account]
        rollups = funds_projection.profile_summaries(source, selection, account)
        funds = rollups[(15, None)]
        sources = funds_projection.profile_summaries(source, selection, account, selected=True)
        source_empty = funds_projection.empty_source_summary()
        result.update(funds=funds, cnt=sources[(15, None)]["cnt"],
                      analysis_revision=analysis_snapshot.revision(cid), statistics_policy=funds_projection.SELECTION_POLICY)
        empty = funds_projection.summarize_rows([])
        result.update(funds_projection.directional_fields(
            rollups.get((14, None), empty), rollups.get((13, None), empty)))
        incoming, outgoing = (sources.get((kind, None), source_empty) for kind in (14, 13))
        result.update(funds_projection.source_directional_fields(incoming, outgoing))
        result.update(confirmed_totals.of_account(cid, account, sources[(15, None)], incoming, outgoing))
        # Range and counterparty labels use exactly the same selected facts.
        # Share that selection instead of replaying its source/event joins.
        details = db.q(funds_projection.cte(source) + f"""
            select 0 detail_kind,null::varchar acct,null::varchar as name,
                   {transaction_time.sql_bounds()} from ordinary_facts
            union all
            select 1 detail_kind,acct,max(name) as name,null::varchar tmin,null::varchar tmax,null::varchar time_basis from (
                select payer_account as acct,payer_name as name from ordinary_facts where trim(payee_account)=?
                union all select payee_account,payee_name from ordinary_facts where trim(payer_account)=?
            ) where coalesce(acct,'')<>'' group by acct""", [*selection, account, account])
        bounds = next(row for row in details if row["detail_kind"] == 0)
        result.update(tmin=bounds["tmin"], tmax=bounds["tmax"], time_basis=bounds["time_basis"])
        names = (row for row in details if row["detail_kind"] == 1)
        result["top_counterparties"] = [{"acct": row["acct"], "name": row["name"] or "",
            **funds_projection.directional_fields(rollups.get((6, row["acct"]), empty), rollups.get((9, row["acct"]), empty))}
            for row in names]
        for counter in result["top_counterparties"]:
            counter.update(funds_projection.source_directional_fields(sources.get((6, counter["acct"]), source_empty), sources.get((9, counter["acct"]), source_empty)))
        # Rank by the ordinary transaction counts displayed in this profile.
        # Source observation counts remain available for audit.
        result["top_counterparties"].sort(key=lambda row: (-(row["out_cnt"] or 0), -(row["in_cnt"] or 0), row["acct"]))
        result["top_counterparties"] = result["top_counterparties"][:20]
        confirmed_totals.of_peers(cid, account, result["top_counterparties"])
        # Resolve labels for the own account and its counterparties in one
        # scoped batch. The temporary alias never enters the response shape.
        metadata["acct"] = metadata["account"]
        evidence_resolution.decorate_accounts(cid, [metadata, *result["top_counterparties"]], key="acct")
        metadata.pop("acct")
        result.update(_item(metadata))
        from app import source_ledger
        result["source_ledger"] = source_ledger.summary(cid, account=account, include_rows=True)
        return result
