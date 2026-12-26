"""The totals of a whole case are added up within the shipped memory budget, and are the totals they always were."""
from decimal import Decimal

import pytest

from app import funds_projection as funds
from test_large_case_pages import large_case, shared_case


def spread_case(database, make_case, seed):
    """``shared_case`` between several accounts, some of them written as nothing, and folds that name their kept record only as such."""
    cid, ids, draw = shared_case(database, make_case, seed)
    for number in ids:
        database.x("update flows set payer_account=?,payee_account=? where id=? and case_id=?",
                   [*(draw.choice(("SYN-A", "SYN-B", "SYN-C", "", None)) for _ in range(2)), number, cid])
    for table in ("mirror_pairs", "same_side_folds"):
        database.x(f"delete from {table} where case_id=? and flow_id=kept_id and flow_id%2=0", [cid])
    kept, folded = [row["id"] for row in database.q_raw("""select id from flows where case_id=? and id not in (select flow_id from event_members
        union all select flow_id from mirror_pairs union all select kept_id from mirror_pairs union all select flow_id from same_side_folds)
        order by id limit 2""", [cid])]
    database.x("insert into same_side_folds values (?,?,?)", [cid, folded, kept])
    return cid, ids, draw


@pytest.mark.parametrize("seed", range(3))
def test_totals_read_the_facts_a_listing_reads(database, make_case, seed):
    """Records nothing decides about pass by the projection; every fact, amount and flag stays the listing's."""
    cid, ids, draw = spread_case(database, make_case, seed)
    source = "select *,id%3 part from flows where case_id=? and id in (select unnest(?::bigint[]))"
    names = """id,payer_account,payee_account,amount,currency,balance,observation_amount,observation_count,fact_status,fact_event_id,
        fact_rep_id,coalesce(fact_time_pending,false) time_pending,coalesce(fact_pair_pending,false) pair_pending"""
    kinds = set()
    for size, scope in ((60, None), (25, None), (60, "part")):
        selection = [cid, sorted(draw.sample(ids, size))]
        read = lambda **options: database.q_raw(
            funds.cte(source, scope=scope, include_ids=True, **options) + f"select {names},observation_ids from selected_facts order by id", selection)
        facts = read()
        assert read(totals=True) == read(totals=True, unique=True) == facts
        kinds |= {(row["fact_status"], row["observation_count"] > 1, row["time_pending"], row["pair_pending"]) for row in facts}
    assert len(kinds) > 4, kinds


@pytest.mark.parametrize("seed", range(3))
def test_the_sums_of_pairs_and_accounts_are_those_of_their_facts(database, make_case, seed):
    cid, ids, draw = spread_case(database, make_case, seed)
    source = "select * from flows where case_id=? and id in (select unnest(?::bigint[]))"
    for size in (60, 25, 1, 0):
        selection = [cid, sorted(draw.sample(ids, size))]
        for accounts in (None, ["SYN-A"], ["SYN-A", "SYN-C", "SYN-NONE"]):
            kept, ledger = funds.graph_summaries(source, selection, accounts=accounts)
            assert kept == funds.account_summaries(source, selection, accounts=accounts)
            assert ledger == funds.account_summaries(source, selection, selected=True, accounts=accounts)
            assert repr(ledger[(3, None, None)]) == repr(funds.summary(source, selection, selected=True))
        facts = database.q_raw(funds.cte(source) + "select * from ordinary_facts order by id", selection)
        for currency in (None, "CNY", "", "SYN"):
            expected = {}
            for row in facts:
                if currency in (None, row["currency"] or ""):
                    pair = expected.setdefault((row["payer_account"] or None, row["payee_account"] or None), {})
                    pair.setdefault(row["currency"] or "", []).append(row["amount"])
            assert funds.relation_summaries(source, selection, currency=currency) == {pair: {
                "cnt": sum(map(len, stated.values())),
                "total": totals[0]["amount"] if len(stated) == 1 and totals[0]["currency"] else None,
                "amount_totals": totals} for pair, stated in expected.items() for totals in [[
                    {"currency": code, "amount": None if None in stated[code] else f"{sum(stated[code], Decimal(0)):.2f}",
                     "cnt": len(stated[code])}
                    for code in sorted(stated)]]}


@pytest.mark.parametrize("seed", range(3))
def test_a_record_counted_on_another_edge_is_the_one_its_fold_is_not_kept_as(database, make_case, seed):
    cid, ids, _ = spread_case(database, make_case, seed)
    source = "select * from flows where case_id=?"
    kept = {}
    for row in database.q_raw(funds.cte(source) + "select * from _funds_ranked order by _funds_rank", [cid]):
        kept.setdefault(row["fact_event_id"] or row["fact_rep_id"] or row["id"], []).append(row)
    expected = [{"id": row["id"], "fact_id": first["id"], "payer_account": row["payer_account"], "payee_account": row["payee_account"],
                 "rep_payer": first["payer_account"], "rep_payee": first["payee_account"]}
                for first, *rest in kept.values() for row in rest if row["payer_account"] and row["payee_account"]
                and (row["payer_account"], row["payee_account"]) != (first["payer_account"], first["payee_account"])]
    expected.sort(key=lambda row: (row["fact_id"], row["payer_account"], row["payee_account"], row["id"]))
    assert funds.observation_edges(cid, source, [cid]) == expected != []


def test_a_selection_of_two_cases_is_refused(database, make_case):
    from test_funds_projection import flow

    cases = [make_case(f"Synthetic mixed totals {number}") for number in range(2)]
    for number, cid in enumerate(cases, 1):
        flow(database, cid, number, "1.00", ("CNY", "USD")[number - 1], payer=f"SYN-{number}")
    both = "select * from flows where case_id in (?,?)"
    nowhere = "select * replace (null::bigint as case_id) from flows where case_id=?"
    for read in (funds.graph_summaries, funds.relation_summaries,
                 lambda *selection: funds.relation_summaries(*selection, currency="CNY"),
                 lambda *selection: funds.relation_summaries(*selection, currency="EUR"),
                 funds.summary, lambda *selection: funds.summary(*selection, selected=True)):
        for source, params in ((both, cases), (nowhere, cases[:1])):
            with pytest.raises(ValueError, match="one case"):
                read(source, params)


def test_a_whole_case_is_added_up_within_the_budget_of_its_size(database, make_case):
    """One and a half million records took 4 GiB of the 2 GiB the product has."""
    cid = large_case(database, make_case)
    source = "select * from effective_flows where case_id=?"
    facts, amount = database.con().execute(funds.cte(source) + "select count(*),sum(amount) from ordinary_facts", [cid]).fetchone()
    connection = database.con()
    before, threads = database._current_limit(connection), database.q_raw("select current_setting('threads') n")[0]["n"]
    try:
        connection.execute("set threads=4")
        # Measured 2026-12-26 on 160,000 records, each read 12 times: none ran out at 280 MiB, some still did at 272.
        # The query graph_summaries had before (``_summary_parts`` over ``cte(source)``) still runs out at 296.
        database._set_memory_limit(connection, 296 * 1024**2)
        ledger = funds.graph_summaries(source, [cid])[1]
        relations = funds.relation_summaries(source, [cid])
        funds.observation_edges(cid, source, [cid])
    finally:
        connection.execute(f"set threads={threads}")
        database._set_memory_limit(connection, before)
    assert (ledger[(3, None, None)]["cnt"], ledger[(3, None, None)]["total"]) == (facts, f"{amount:.2f}")
    for figures in relations.values():
        assert figures["cnt"] == sum(stated.pop("cnt") for stated in figures["amount_totals"])
    assert relations == {(payer, payee): figures for (kind, payer, payee), figures in ledger.items() if kind == 0}
    assert sum(figures["cnt"] for figures in relations.values()) == facts
