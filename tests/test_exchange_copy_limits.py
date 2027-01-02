from decimal import Decimal
from types import SimpleNamespace

from app import confirmed_totals as ct
from app import same_side_pairs as ss
from app import funds_projection, mirror_pairs, source_ledger
from app.services import upgrade_reread


def synthetic_questions(monkeypatch, chains, exchanges=(),
                        usd=(), separate=(), accepted=()):
    classes, apart = ss._Classes(), ss._Apart()
    groups, rows, values, peer, representative = [], {}, {}, {}, {}
    standing = {frozenset(pair): ("same", 1) for pair in accepted}

    for x, y in accepted:
        peer[x], peer[y] = y, x
        representative[y] = x

    for x, y in separate:
        apart.add_pair(x, y, "synthetic-separation")

    for i, edges in enumerate(chains):
        members = sorted({v for edge in edges for v in edge})
        groups.append(dict(
            key=str(i), group_key=str(i), members=members,
            member_ids=members, open_pairs=edges,
        ))

    for edges in [*chains, exchanges, accepted]:
        for edge in edges:
            for v in edge:
                values[v] = (
                    ("USD", Decimal("10.00")) if v in usd
                    else ("CNY", Decimal("70.00"))
                )
                rows[v] = [dict(issued=None)]

    monkeypatch.setattr(ss, "_flow_relation", lambda x, y: None)
    monkeypatch.setattr(ss, "_groups", lambda c: (groups, rows))
    monkeypatch.setattr(ss, "_resolve",
                        lambda *a: (classes, apart, None, None))
    monkeypatch.setattr(ss, "undecided_groups", lambda c: groups)

    entries = [
        (str(i), x, y, "possible", None)
        for i, edges in enumerate(chains) for x, y in edges
    ]
    index = ss._amount_index(1, entries, {}, rows, classes, apart)

    monkeypatch.setattr(
        mirror_pairs, "_standing", lambda c: (standing, {}, []))
    monkeypatch.setattr(
        mirror_pairs, "_standing_facts", lambda c: (standing, {}))
    monkeypatch.setattr(
        funds_projection, "open_two_sided",
        lambda c: [(True, [((x,), (y,)) for x, y in exchanges])])

    def open_questions(case_id, *, dependencies):
        assert case_id == 1 and dependencies is True
        return []

    monkeypatch.setattr(source_ledger, "open_questions", open_questions)
    monkeypatch.setattr(source_ledger, "asked_elsewhere", lambda c, questions: {})
    monkeypatch.setattr(
        upgrade_reread, "disputed_payments", lambda *a, **kw: [])
    monkeypatch.setattr(
        ct, "_payments",
        lambda c, named: {v: representative.get(v, v) for v in values})

    def query(sql, args):
        if "from effective_flows" in sql:
            return [
                dict(id=i, currency=currency, amount=amount,
                     payer="P", payee="R", inside=None)
                for i, (currency, amount) in values.items()
                if i in args[-1]
            ]
        if "from (select unnest(?::bigint[]) id)" in sql:
            return [dict(id=i, leg=i, peer_id=peer.get(i))
                    for i in args[0]]
        if "amount_links" in sql:
            return [dict(group_key=k, amount_links=v)
                    for k, v in index.items()]
        if any(s in sql for s in (
                "mirror_waiting", "case_reversals", "covered_payments")):
            return []
        raise AssertionError(sql)

    monkeypatch.setattr(ct.db, "q_raw", query)
    return ct.Questions(1)


def test_copy_chains_exchange_capacity(monkeypatch):
    q = synthetic_questions(
        monkeypatch,
        chains=[[(1, 2), (2, 3)], [(4, 5), (5, 6)]],
        exchanges=[(1, 4), (2, 5), (3, 6)],
        usd={4, 5, 6},
    )
    part = q.open_part(set(q.money))
    counted = {
        "cnt": 6,
        "amount_totals": [
            {"currency": "CNY", "amount": "210.00"},
            {"currency": "USD", "amount": "30.00"},
        ],
    }
    result = ct.split("settled", counted, part)
    # Each currency can have one remaining payment, and those two
    # payments may be the legs of a single exchange.
    assert result["confirmed"] == {
        "cnt": 1,
        "amount_totals": [
            {"currency": "CNY", "amount": "70.00"},
            {"currency": "USD", "amount": "10.00"},
        ],
    }
    assert result["open"]["cnt"] == 5
    for selector in ({1, 2, 3}, {4, 5, 6}, {1, 3, 4, 6}, {2, 5}, {1, 5}):
        separated = selector == {1, 5}
        assert ct.open_count(q.open_part(selector)) == len(selector) - (2 if separated else 1)


def test_accepted_mirror_preserves_separation(monkeypatch):
    q = synthetic_questions(
        monkeypatch,
        chains=[[(1, 2), (2, 3)]],
        separate=[(1, 3)],
        accepted=[(1, 4)],
    )
    selected = {q.fact_of[1], q.fact_of[3]}
    assert q.open_part(selected) == {}
    assert q.open_part(set(q.money)) == {
        "CNY": (1, Decimal("70.00"))
    }


def test_a_separation_on_the_only_route_also_protects_the_remote_endpoint(monkeypatch):
    q = synthetic_questions(
        monkeypatch, chains=[[(1, 2), (2, 3), (3, 4)]], separate=[(1, 3)],
    )
    assert q.open_part({1, 4}) == {}
    assert q.open_part({2, 4}) == {"CNY": (1, Decimal("70.00"))}


def test_a_second_route_may_still_connect_the_endpoints(monkeypatch):
    q = synthetic_questions(
        monkeypatch, chains=[[(1, 2), (2, 3), (3, 4), (1, 5), (5, 4)]],
        separate=[(1, 3)],
    )
    assert q.open_part({1, 4}) == {"CNY": (1, Decimal("70.00"))}
    assert q.open_part({1, 3}) == {}
