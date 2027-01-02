"""The analyses read a case piece by piece; every result is the one the whole selection gives at once."""
import json
from decimal import Decimal

import pytest

from app import analytics, db, funds_projection, transaction_time
from test_canvas_money_reference import generate
from test_cross_source_support import register

HOLDERS = ["甲", "乙", "丙", "外一", "SYN-NOBODY"]


def at_once(case_id):
    """``selected_facts`` with all its columns, joined and sorted in one statement: what the pieces must add up to."""
    return db.q_raw(funds_projection.cte("select * from effective_flows where case_id=?") + """
        select f.*,p.account_number payer_account_number,q.account_number payee_account_number,
            json_extract_string(p.details_json,'$.cards[*]') payer_aliases,json_extract_string(q.details_json,'$.cards[*]') payee_aliases
        from selected_facts f left join resolution_entities p on p.case_id=f.case_id and p.entity_id=f.payer_account
            left join resolution_entities q on q.case_id=f.case_id and q.entity_id=f.payee_account
        order by f.trade_time nulls last,f.id""", [case_id])


def mixed_case(client, database, make_case, seed):
    """Folded and undecided pairs, one-sided and name-only records, several currencies; then ties, dates, zones and gaps."""
    rng, files = generate(seed, proof=bool(seed % 2), size=30)
    case_id = make_case(f"SYN analysis read {seed}")
    for file in files:
        register(client, case_id, file)
    # A pair is matched on the times it was imported with; only records outside every pair and group change.
    ids = [row["id"] for row in database.q_raw("""select id from flows where case_id=? and id not in (
        select flow_id from mirror_group_members union all select flow_id from same_side_group_members
        union all select flow_id from mirror_pairs union all select kept_id from mirror_pairs) order by id""", [case_id])]
    for change in ("trade_time=null", "amount=null", "trade_time=date_trunc('day',trade_time)", "trade_time='2026-01-05 10:00:00'",
                   "trade_time='2026-01-06 09:30:00'", "trade_time_utc=trade_time-interval 8 hour,trade_time_offset='+08:00'"):
        database.x(f"update flows set {change} where case_id=? and id in (select unnest(?::bigint[]))",
                   [case_id, rng.sample(ids, len(ids) // 6)])
    # One event of two of them states its own amount, which neither record wrote; two others wait for each other.
    paid = [row["id"] for row in database.q_raw("""select id from flows where case_id=? and id in (select unnest(?::bigint[]))
        and amount is not null and currency='CNY' and payer_account<>'' and payee_account<>'' order by id limit 4""", [case_id, ids])]
    event = f"SYN-EVENT-{seed}"
    database.x("""insert into resolved_events(case_id,event_id,payer_account,payee_account,amount,currency)
        select case_id,?,payer_account,payee_account,77.77,'USD' from flows where id=?""", [event, paid[0]])
    database.x("insert into event_members(case_id,flow_id,event_id,status,reason) select ?,unnest(?::bigint[]),?,'confirmed','synthetic'",
               [case_id, paid[:2], event])
    database.x("""insert into event_members(case_id,flow_id,event_id,status,reason,pending_group)
        select ?,unnest(?::bigint[]),null,'unknown','synthetic','SYN-WAIT'""", [case_id, paid[2:]])
    return rng, case_id


@pytest.mark.parametrize("seed", [1, 4, 6, 7])
def test_reading_by_pieces_changes_no_result(client, database, make_case, monkeypatch, seed):
    rng, case_id = mixed_case(client, database, make_case, seed)
    accounts = [row["payer_account"] for row in database.q_raw(
        "select distinct payer_account from effective_flows where case_id=? and payer_account<>'' order by 1", [case_id])]
    # Nobody types the key itself: a path or a subject is asked for by card, by the number as written or by name.
    written = [row["written"] for row in database.q_raw("""select distinct unnest([payer_display_account,raw_payee_account,payee_card]) written
        from effective_flows where case_id=? order by 1""", [case_id]) if row["written"]]
    ends = rng.sample([*(written if seed % 2 else accounts), *HOLDERS], 2)
    params = {"algorithms": list(analytics.ALGORITHMS), "path_src": ends[0], "path_dst": ends[1], "ff_min_amount": "0",
              "path_order": rng.choice(analytics.PATH_ORDERS), "ff_window_minutes": 1440, "ff_tolerance": 1,
              "cycle_window_days": 60, "out_sigma": 0.5}
    chosen = {**params, "subjects": rng.sample([*accounts, *written, *HOLDERS], 3)}

    def rows():
        """What every reader may ask of a row, with a field left out read as saying nothing or the account itself."""
        read = [{key: value for key, value in row.items() if key != "_clock"} for row in analytics.load_flows(case_id)]
        for row in read:
            for side in ("payer", "payee"):
                for field in (f"raw_{side}_account", f"{side}_display_account"):
                    row[field] = row.get(field) or row[f"{side}_account"]
                for field in (f"{side}_aliases", f"{side}_account_number"):
                    row[field] = row.get(field) or None
            row["pending"] = bool(row.pop("fact_time_pending", None)), bool(row.pop("fact_pair_pending", None))
            row["observation_amount"] = row.get("observation_amount", row["amount"])
        return read

    def results():
        return [json.dumps(result, default=str, sort_keys=True) for result in (
            analytics.run_all(case_id, params), analytics.run_all(case_id, chosen), analytics.trace_paths(case_id, *reversed(ends)))]

    monkeypatch.setattr(analytics, "_READ_ROWS", rng.randint(1, 20))
    pieces, piece_rows = results(), rows()
    with monkeypatch.context() as patch:
        patch.setattr(analytics, "_read_facts", at_once)
        whole, whole_rows = results(), rows()
    assert pieces == whole
    assert [row["id"] for row in piece_rows] == [row["id"] for row in whole_rows]
    for piece, full in zip(piece_rows, whole_rows):
        assert piece == {key: full[key] for key in piece}
        assert all(full[key] is None for key in (*transaction_time.FIELDS, "own_transfer") if key not in piece)
    [event] = [row for row in piece_rows if row["fact_status"] == "confirmed"]
    assert (event["amount"], event["currency"], event["observation_count"]) == (Decimal("77.77"), "USD", 2)
    assert any(row["pending"][1] for row in piece_rows)
    found = json.loads(pieces[0])
    assert found["source_snapshot"]["flows"] and sum(found[name]["count"] for name in analytics.ALGORITHMS)


def test_a_large_case_never_asks_the_engine_for_the_whole_case_at_once(client, database, make_case, monkeypatch):
    _, case_id = mixed_case(client, database, make_case, 5)
    monkeypatch.setattr(analytics, "_READ_ROWS", 7)
    sizes, stream = [], database.raw_rows

    def counted(sql, params=None):
        rows = database.q_raw(sql, params)
        if "trade_no" in sql:
            sizes.append(len(rows))
        return stream(sql, params)

    monkeypatch.setattr(database, "raw_rows", counted)
    analytics.load_flows(case_id)
    assert len(sizes) > 1 and max(sizes) <= 7


def test_the_page_size_of_ledger_clocks_does_not_change_them(client, database, make_case, monkeypatch):
    _, case_id = mixed_case(client, database, make_case, 5)
    whole = analytics.load_flows(case_id)
    assert sum("_entries" in row for row in whole)
    monkeypatch.setattr(analytics, "_READ_ROWS", 1)
    assert analytics.load_flows(case_id) == whole
