"""The analyses read a case piece by piece; every result is the one the whole selection gives at once."""
import json
import random

import pytest

from app import analytics, db, funds_projection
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
    return rng, case_id


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_reading_by_pieces_changes_no_result(client, database, make_case, monkeypatch, seed):
    rng, case_id = mixed_case(client, database, make_case, seed)
    accounts = [row["payer_account"] for row in database.q_raw(
        "select distinct payer_account from effective_flows where case_id=? and payer_account<>'' order by 1", [case_id])]
    ends = rng.sample(accounts + HOLDERS, 2)
    params = {"algorithms": list(analytics.ALGORITHMS), "path_src": ends[0], "path_dst": ends[1], "ff_min_amount": "0",
              "path_order": rng.choice(analytics.PATH_ORDERS), "ff_window_minutes": 1440, "ff_tolerance": 1,
              "cycle_window_days": 60, "out_sigma": 0.5}
    chosen = {**params, "subjects": rng.sample(accounts + HOLDERS, 2)}

    def results():
        return [json.dumps(result, default=str, sort_keys=True) for result in (
            analytics.run_all(case_id, params), analytics.run_all(case_id, chosen), analytics.trace_paths(case_id, *reversed(ends)))]

    monkeypatch.setattr(analytics, "_READ_ROWS", rng.randint(1, 20))
    pieces = results()
    with monkeypatch.context() as patch:
        patch.setattr(analytics, "_read_facts", at_once)
        whole = results()
    assert pieces == whole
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
