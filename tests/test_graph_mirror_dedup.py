"""Two-ledger mirrors count once in public graph funds (ticket P0-1).

The paired graph fixtures explicitly declare a common reference domain. Without one the
samples have no enclosing balance chain, so no rule may fold them. The
independent oracle below covers this W2 subset only. Both original records
always remain listed and tracked.
Direct inserts have no retained time cell. Start the second-precision
fixtures at 10:00:07 so :00 cannot be a truncated minute on both ledgers.
The separate minute-precision control retains the original :00 timestamps.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

import json

import pytest

from funds_assertions import unresolved_funds

ISO = {"CNY", "USD"}


def fold_oracle(rows):
    """The later record of each declared transfer within the 120-second window.

    These samples have one clock basis, no conflict, and no three-day coverage.
    At equal times the representatives have identical parties, amounts and
    currencies, so either gives the same sums.
    """
    pairs = defaultdict(list)
    for row in rows:
        if _own_side(row) and row["trade_time"] is not None and row["trade_no"]:
            pairs[row["payer_account"], row["payee_account"], row["amount"], row["currency"], row["trade_no"]].append(row)
    folded = set()
    for pair in pairs.values():
        if len(pair) != 2 or _own_side(pair[0]) == _own_side(pair[1]):
            continue
        earlier, later = sorted(pair, key=lambda row: row["trade_time"])
        if later["trade_time"] - earlier["trade_time"].replace(microsecond=0) < timedelta(seconds=121):
            folded.add(later["id"])
    return folded


def _own_side(row):
    own = row.get("self_account") or ""
    if (row["currency"] not in ISO or not row["payer_account"] or not row["payee_account"]
            or row["payer_account"] == row["payee_account"] or row["amount"] is None or row["amount"] <= 0):
        return None
    return "payer" if own == row["payer_account"] else "payee" if own == row["payee_account"] else None


def rebuild(database, case_id):
    """Direct inserts bypass imports; run the case rebuild imports perform."""
    from app import mirror_pairs
    with database.transaction():
        mirror_pairs.rebuild(case_id)


def scoped_details(serial):
    """The graph oracle's numbered controls declare their cross-book scope independently of the local ID."""
    from app import event_resolution
    return event_resolution.parse_fields(list(event_resolution.HEADERS.values()),
                                         ["SYN-BANK", "SYN-CLEAR", "SYN-PAY", "SYN-REF-" + serial],
                                         accepted=True) if serial else {}


def register_graph_references(database, cid):
    source = f"{cid:032x}"
    database.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,
        mapping_json,sheet,parser_version,row_kind) values (?,?, 'synthetic-graph.csv',?,1,'A','{}','',
        'funds-trace-table-v188','csv_record')""", [source, cid, "a" * 64])
    database.x("insert into evidence_sources values (?,?,null,true)", [cid, source])
    rows = database.q_raw("select id,trade_no from flows where case_id=? order by id", [cid])
    for i, row in enumerate(rows, 1):
        database.x("insert into flow_sources(case_id,source_id,source_row,flow_id,disposition) values (?,?,?,?,'imported')",
                   [cid, source, i, row["id"]])
        database.x("""insert into import_records values (?,?,?,'table.csv',?,?,'imported','transaction_valid',?)""",
                   [cid, source, i, i + 1, f"SYN-{i}", json.dumps(scoped_details(row["trade_no"]))])


def seed_graph(client, database, make_case, rows, *, drawn=True):
    case_id = make_case("Synthetic graph mirrors")
    ids, sequence = [], Counter()
    for index, overrides in enumerate(rows):
        row = {
            "trade_time": datetime(2026, 1, 1, 10, 0, 7) + timedelta(seconds=overrides.get("second", index)),
            "payer_account": "SYN-A", "payee_account": "SYN-B",
            "payer_name": "Synthetic sender", "payee_name": "Synthetic recipient",
            "amount": Decimal("100.00"), "currency": "CNY", "self_account": "SYN-A",
        }
        row.update({key: value for key, value in overrides.items() if key != "second"})
        # Label transfers independently on each synthetic ledger, before the graph is built.
        key = (row["payer_account"], row["payee_account"], row["self_account"])
        sequence[key] += 1
        row.setdefault("trade_no", f"SYN-{row['payer_account']}-{row['payee_account']}-{sequence[key]}")
        cols = ",".join(row)
        marks = ",".join("?" for _ in row)
        ids.append(database.q(f"insert into flows(case_id,{cols}) values (?,{marks}) returning id",
                              [case_id, *row.values()])[0]["id"])
    register_graph_references(database, case_id)
    rebuild(database, case_id)
    before = database.q_raw("select * from flows where case_id=? order by id", [case_id])
    response = client.post("/api/track", json={"case_id": case_id, "flow_ids": list(reversed(ids))})
    assert response.status_code == 200, response.text
    response = client.get("/api/graph", params={"case_id": case_id})
    assert response.status_code == 200, response.text
    graph = response.json()
    assert sorted(graph["tracked_ids"]) == ids
    if drawn:
        assert sorted(flow_id for edge in graph["edges"] for flow_id in edge["ids"]) == ids
    assert database.q_raw("select * from flows where case_id=? order by id", [case_id]) == before
    raw = client.get("/api/flows", params={"case_id": case_id}).json()
    assert raw["total"] == len(ids)
    assert sorted(row["id"] for row in raw["rows"]) == ids
    if drawn:
        assert_graph(graph, before)
    return graph, mirror_candidates(before)


def mirror_candidates(rows):
    folded = fold_oracle(rows)
    return [row for row in rows if row["id"] not in folded]


def expected_observations(rows, folded):
    # Independent sums of the synthetic ledger facts, never projection output.
    totals = {}
    for row in rows:
        if row["id"] in folded:
            continue
        currency = row["currency"] or None
        totals[currency] = totals.get(currency, Decimal(0)) + row["amount"]
    return unresolved_funds(len(rows), *[(currency, None if None in totals else format(total, ".2f"))
        for currency, total in sorted(totals.items(), key=lambda item: (item[0] is None, item[0] or ""))],
        folded=sum(row["id"] in folded for row in rows))


def assert_graph(graph, rows):
    folded = fold_oracle(rows)
    assert graph["funds"] == expected_observations(rows, folded)
    pairs = {(row["payer_account"], row["payee_account"]) for row in rows}
    assert {(edge["source"], edge["target"]) for edge in graph["edges"]} == pairs
    for edge in graph["edges"]:
        selected = [row for row in rows if (row["payer_account"], row["payee_account"]) == (edge["source"], edge["target"])]
        counted = [row for row in selected if row["id"] not in folded]
        totals = {}
        for row in counted:
            currency = row['currency'] or ''
            totals[currency] = totals.get(currency, Decimal(0)) + row['amount']
        ordinary = [{'currency': currency, 'amount': format(amount, '.2f')} for currency, amount in sorted(totals.items())]
        scalar = ordinary[0]['amount'] if len(ordinary) == 1 and ordinary[0]['currency'] else None
        assert (edge["cnt"], edge["total"]) == (len(counted), scalar)
        assert edge["funds"] == expected_observations(selected, folded)
        assert edge["amount_totals"] == ordinary
    for node in graph["nodes"]:
        for direction, party in (("in", "payee_account"), ("out", "payer_account")):
            selected = [row for row in rows if row[party] == node["account"]]
            counted = [row for row in selected if row["id"] not in folded]
            assert node[direction + "_funds"] == expected_observations(selected, folded)
            assert node[direction + "_observation_count"] == len(selected)
            totals = {}
            for row in counted:
                currency = row['currency'] or ''
                totals[currency] = totals.get(currency, Decimal(0)) + row['amount']
            scalar = format(next(iter(totals.values())), '.2f') if len(totals) == 1 and next(iter(totals)) else None if counted else '0.00'
            assert (node[direction + "_cnt"], node[direction + "_amt"]) == (len(counted), scalar)


@pytest.mark.parametrize("ledgers,expected_count", [
    (["SYN-A", "SYN-B"], 1),
    (["SYN-A", "SYN-A"], 2),
    (["SYN-A", "SYN-B", "SYN-A", "SYN-B"], 2),
    (["SYN-A", "SYN-A", "SYN-B", "SYN-B"], 2),
    (["SYN-A", "SYN-B", "SYN-B", "SYN-A"], 2),
    # Undeclared ledgers were previously paired; approved G01 keeps all of
    # these independent facts because no opposite ledger owner is established.
    (["", None, "", None], 4),
    (["", "SYN-A", "SYN-A"], 3),
    ([None, "SYN-A", "SYN-A"], 3),
    (["SYN-A", "SYN-B", "SYN-C"], 2),
])
def test_each_record_can_only_mirror_one_other_record(client, database, make_case, ledgers, expected_count):
    graph, candidates = seed_graph(client, database, make_case, [{"self_account": ledger} for ledger in ledgers])
    # A folded observation does not certify a settled event.
    assert len(candidates) == expected_count
    assert sum(row["amount"] for row in candidates) == Decimal(expected_count * 100)


@pytest.mark.parametrize("ledgers", [
    ["", None],
    [None, "SYN-A"],
    ["SYN-A", ""],
    ["SYN-C", "SYN-A"],
    ["SYN-B", "SYN-C"],
    ["SYN-C", "SYN-D"],
    [" SYN-A", "SYN-B"],
])
def test_missing_or_third_party_owner_never_justifies_a_mirror(client, database, make_case, ledgers):
    graph, candidates = seed_graph(client, database, make_case, [{"self_account": ledger} for ledger in ledgers])
    assert len(candidates) == 2
    assert sum(row["amount"] for row in candidates) == Decimal("200.00")


def test_unproven_owners_do_not_consume_numbered_payments(client, database, make_case):
    # The two established A/B mirrors still pair 0/120 and 110/220.
    # Unknown/third-party rows are independently retained, never members of a pair.
    graph, candidates = seed_graph(client, database, make_case, [
        {"self_account": "SYN-A", "second": 0},
        {"self_account": "", "second": 1},
        {"self_account": "SYN-C", "second": 2},
        {"self_account": "SYN-A", "second": 110},
        {"self_account": None, "second": 119},
        {"self_account": "SYN-B", "second": 120},
        {"self_account": "SYN-B", "second": 220},
    ])
    assert len(candidates) == 5
    assert sum(row["amount"] for row in candidates) == Decimal("500.00")


def test_serials_identify_overlapping_transfers_in_reverse_import_order(client, database, make_case):
    # Import order differs from time order. Serials pair 0/120 and 110/220;
    # choosing the nearest record would leave the final mirror unpaired.
    graph, candidates = seed_graph(client, database, make_case, [
        {"self_account": "SYN-B", "second": 220},
        {"self_account": "SYN-A", "second": 110},
        {"self_account": "SYN-B", "second": 120},
        {"self_account": "SYN-A", "second": 0},
    ])
    assert len(candidates) == 2
    assert sum(row["amount"] for row in candidates) == Decimal("200.00")


def test_one_open_pair_without_a_shared_serial_counts_both_observations(client, database, make_case):
    graph, candidates = seed_graph(client, database, make_case, [
        {"self_account": "SYN-A", "trade_no": "SYN-LOCAL-A1"},
        {"self_account": "SYN-B", "trade_no": "SYN-LOCAL-B1"},
    ])
    assert len(candidates) == 2 and len(graph["mirror_pending"]) == 1
    assert graph["funds"] == unresolved_funds(2, ("CNY", "200.00"))


# 121 s is beyond the 120-second rule. The only pair within 3 days, it would fold by
# the three-day rule (F35, ruling P2), but each ledger here holds only this day, which
# covers nothing around the pair (review of b57bdd9): a pending group (P0-2).
@pytest.mark.parametrize("seconds,rules,counted,pending", [(120, {"120s"}, 1, 0), (120.9, {"120s"}, 1, 0), (121, set(), 2, 1)])
def test_existing_120_second_boundary_is_preserved(client, database, make_case, seconds, rules, counted, pending):
    # Direct inserts have no source precision metadata. A nonzero seconds
    # component distinguishes an actual second from a possibly truncated minute.
    graph, candidates = seed_graph(client, database, make_case, [
        {"self_account": "SYN-A", "second": 7},
        {"self_account": "SYN-B", "second": 7 + seconds},
    ])
    assert len(candidates) == counted
    case_id = database.q_raw("select case_id from flows order by id desc limit 1")[0]["case_id"]
    assert {row["rule"] for row in database.q_raw("select rule from mirror_pairs where case_id=?", [case_id])} == rules
    assert len(database.q_raw("select 1 from mirror_groups where case_id=? and verdict is null", [case_id])) == pending


# v0.1.14 also paired two blank currencies; P0-1 folds only ISO currencies, so
# an unknown currency is never merged into another record's money.
@pytest.mark.parametrize("currencies,expected_count", [(["CNY", "USD"], 2), ([None, ""], 2), (["CNY", "CNY"], 1)])
def test_same_amount_currency_matching_requires_one_iso_currency(client, database, make_case, currencies, expected_count):
    graph, candidates = seed_graph(client, database, make_case, [
        {"self_account": ledger, "currency": currency}
        for ledger, currency in zip(["SYN-A", "SYN-B"], currencies)
    ])
    assert len(candidates) == expected_count


def test_equal_timestamps_and_null_times_are_handled_without_losing_records(client, database, make_case):
    graph, candidates = seed_graph(client, database, make_case, [
        {"self_account": ledger, "second": 0} for ledger in ["SYN-A", "SYN-B", "SYN-A", "SYN-B"]
    ] + [{"self_account": ledger, "trade_time": None} for ledger in ["SYN-A", "SYN-B"]])
    assert len(candidates) == 4
    assert sum(row["amount"] for row in candidates) == Decimal("400.00")


@pytest.mark.parametrize("offset", [0, 120])
def test_two_whole_minutes_without_a_source_clock_or_balances_keep_both_originals(
        client, database, make_case, offset):
    cid = make_case("SYN unrecorded seconds")
    for owner, seconds in (("SYN-A", 0), ("SYN-B", offset)):
        database.x("""insert into flows(case_id,trade_time,payer_account,payee_account,
            amount,currency,self_account,trade_no) values (?,?,'SYN-A','SYN-B',100,'CNY',?,'SYN-ONE1')""",
                   [cid, datetime(2026, 1, 1, 10) + timedelta(seconds=seconds), owner])
    rebuild(database, cid)
    ids = [item["id"] for item in database.q_raw("select id from flows where case_id=?", [cid])]
    assert len(ids) == 2
    client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).raise_for_status()
    graph = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()
    assert graph["funds"] == unresolved_funds(2, ("CNY", "200.00"))
    assert set(graph["tracked_ids"]) == set(ids) and len(graph["mirror_pending"]) == 1


def test_adding_later_real_transaction_then_its_mirror_updates_graph(client, database, make_case):
    case_id = make_case("Synthetic incrementally tracked mirrors")
    ids = [database.q("""
        insert into flows(case_id, trade_time, payer_account, payee_account, amount, currency, self_account, trade_no)
        values (?, ?, 'SYN-A', 'SYN-B', 100.00, 'CNY', ?, ?) returning id
    """, [case_id, datetime(2026, 1, 1, 10) + timedelta(seconds=second), ledger, f"SYN-XFER-{second // 2}"])[0]["id"]
        for second, ledger in enumerate(["SYN-A", "SYN-B", "SYN-A", "SYN-B"])]
    register_graph_references(database, case_id)
    rebuild(database, case_id)
    for index, expected_count in enumerate([1, 1, 2, 2]):
        tracked = client.post("/api/track", json={"case_id": case_id, "flow_ids": [ids[index]]})
        assert tracked.status_code == 200, tracked.text
        response = client.get("/api/graph", params={"case_id": case_id})
        assert response.status_code == 200, response.text
        graph = response.json()
        assert sorted(graph["tracked_ids"]) == ids[:index + 1]
        assert sorted(graph["edges"][0]["ids"]) == ids[:index + 1]
        selected = database.q_raw("select * from flows where id in (select unnest(?::bigint[])) order by id", [ids[:index + 1]])
        assert_graph(graph, selected)
        candidates = mirror_candidates(selected)
        assert len(candidates) == expected_count
        assert sum(row["amount"] for row in candidates) == Decimal(expected_count * 100)


def test_currencies_and_decimal_cents_remain_separate(client, database, make_case):
    graph, candidates = seed_graph(client, database, make_case, [
        {"self_account": ledger, "currency": currency, "amount": Decimal(amount)}
        for currency, amount in [("CNY", "9999999999999999.99"), ("CNY", "9999999999999999.99"),
                                  ("USD", "0.01"), (None, "0.10"), ("", "0.20")]
        for ledger in ["SYN-A", "SYN-B"]
    ])
    # CNY 2 folds, USD 1 fold; unknown currencies never fold (v0.1.14: 5).
    assert len(candidates) == 7
    candidate_totals = {}
    for row in candidates:
        currency = row["currency"] or ""
        candidate_totals[currency] = candidate_totals.get(currency, Decimal(0)) + row["amount"]
    assert candidate_totals == {"": Decimal("0.60"), "CNY": Decimal("19999999999999999.98"), "USD": Decimal("0.01")}
    assert graph["edges"][0]["funds"] == unresolved_funds(10, ("CNY", None), ("USD", None), (None, None), folded=3)


def test_different_counterparties_and_reverse_direction_never_pair(client, database, make_case):
    graph, candidates = seed_graph(client, database, make_case, [
        {"payer_account": source, "payee_account": target, "self_account": ledger}
        for source, target in [("SYN-A", "SYN-B"), ("SYN-A", "SYN-C"), ("SYN-B", "SYN-A")]
        for ledger in [source, target]
    ])
    assert {(row["payer_account"], row["payee_account"], row["amount"]) for row in candidates} == {
        ("SYN-A", "SYN-B", Decimal("100.00")),
        ("SYN-A", "SYN-C", Decimal("100.00")),
        ("SYN-B", "SYN-A", Decimal("100.00")),
    }
    assert len(candidates) == 3


@pytest.mark.parametrize("ledgers", [["SYN-A", "SYN-A"], ["SYN-A", "SYN-B"], ["", None]])
def test_self_transfer_cannot_establish_two_distinct_ledger_owners(client, database, make_case, ledgers):
    """Both records stay, on SYN-A's own line: a move inside it that states no way is no relation (own_transfers)."""
    graph, candidates = seed_graph(client, database, make_case, [
        {"payer_account": "SYN-A", "payee_account": "SYN-A", "self_account": ledger}
        for ledger in ledgers
    ], drawn=False)
    [node] = graph["nodes"]
    [line] = node["terminal_subtotals"]
    assert (node["account"], graph["edges"], line["direction"], line["cnt"]) == ("SYN-A", [], "unknown", 2)
    assert line["amount_totals"] == [{"currency": "CNY", "amount": "200.00"}]
    assert len(candidates) == 2
    assert sum(row["amount"] for row in candidates) == Decimal("200.00")


@pytest.mark.parametrize("source,target", [(None, "SYN-B"), ("SYN-A", ""), ("", "")])
def test_missing_parties_keep_known_nodes_without_anonymous_edges_or_fact_changes(
        client, database, make_case, source, target):
    case_id = make_case("Synthetic incomplete historic graph identity")
    ids = [database.q("""
        insert into flows(case_id,trade_time,payer_account,payee_account,amount,self_account)
        values (?, '2026-01-01 10:00:00', ?, ?, 100.00, ?) returning id
    """, [case_id, source, target, ledger])[0]["id"] for ledger in ["SYN-A", "SYN-B"]]
    before = database.q_raw("select * from flows where case_id=? order by id", [case_id])
    response = client.post("/api/track", json={"case_id": case_id, "flow_ids": ids})
    known = {value for value in (source, target) if value}
    # L6 of the U2 re-review: records with no account at either end are counted, not drawn, and the
    # request is not refused as a whole (docs/graph-interaction.md, 对手未提供与只有户名).
    assert response.status_code == 200, response.text
    if not known:
        assert response.json() == {"ok": True, "added": 0,
                                    "undrawable": {"count": 2, "reason": "no_displayable_account"}}
    assert database.q_raw("select * from flows where case_id=? order by id", [case_id]) == before
    # With no known endpoint, only a historical membership can exist.
    if not known:
        for flow_id in ids:
            database.x("insert into tracked_flows(case_id,flow_id) values (?,?)", [case_id, flow_id])
    response = client.get("/api/graph", params={"case_id": case_id})
    assert response.status_code == 200, response.text
    assert {node["account"] for node in response.json()["nodes"]} == known
    assert response.json()["edges"] == []
    assert sorted(response.json()["tracked_ids"]) == ids
    stats = client.get("/api/stats", params={"case_id": case_id}).json()
    assert stats["flows"] == 2
    assert stats["funds"] == unresolved_funds(2, ("CNY", "200.00"))
    assert database.q_raw("select * from flows where case_id=? order by id", [case_id]) == before
