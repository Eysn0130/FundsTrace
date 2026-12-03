"""The rules' choice among pairings, checked against exhaustive enumeration.

docs/money-contract.md (两侧账本同一笔): among the maximum matchings of the
pairs a rule allows, those with the most pairs naming one number, then the
least squared seconds, are optimal; among them those crossing neither
ledger's posting order are preferred (all optimal ones when none is). When
the preferred ones pair records that differ in a different way, the rule
folds nothing there. Records differ by side, posting rank (second, then
proven place), date precision, numbers of a shape both sides of the component
write, and pairs the user told apart.

Small synthetic components (at most five records a side, fixed seeds) are
solved by brute force here and by ``mirror_pairs.settle``; the two must agree
on every component.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import combinations
import random

import pytest

from app import mirror_pairs

BASE = datetime(2026, 1, 2, 10)


def instance(seed, timed):
    rng = random.Random(seed)
    rows, counter = [], iter(range(1, 100))
    for side, count in (("payer", rng.randint(1, 5)), ("payee", rng.randint(1, 5))):
        for _ in range(count):
            flow_id = next(counter)
            dated = not timed and rng.random() < 0.5
            stamp = BASE.replace(hour=0) if dated else BASE + timedelta(seconds=rng.choice((0, 10, 20, 30)))
            rows.append({"id": flow_id, "side": side, "trade_time": stamp, "trade_time_utc": None, "basis": "unqualified",
                         "self_account": "A" if side == "payer" else "B", "payer_account": "A", "payee_account": "B",
                         "amount": Decimal("100.00"), "currency": "CNY", "dated": dated})
    payers = [row for row in rows if row["side"] == "payer"]
    payees = [row for row in rows if row["side"] == "payee"]
    references, orders = defaultdict(dict), defaultdict(dict)
    for row in rows:
        if rng.random() < 0.2:
            references[row["id"]][("issuer", "channel", "scope")] = {rng.choice("xy")}
        if rng.random() < 0.4:
            orders[row["id"]][(rng.choice(("PAY-", "ORD-")), 8)] = {rng.choice("ABC")}
    # Proven posting places for some same-second blocks of one side.
    positions = {}
    for side_rows in (payers, payees):
        blocks = defaultdict(list)
        for row in side_rows:
            blocks[row["trade_time"]].append(row["id"])
        for block in blocks.values():
            if len(block) > 1 and rng.random() < 0.5:
                rng.shuffle(block)
                positions.update({flow_id: place for place, flow_id in enumerate(block)})
    apart = set()
    if rng.random() < 0.2:
        apart.add(frozenset((rng.choice(payers)["id"], rng.choice(payees)["id"])))
    dated = {row["id"] for row in rows if row["dated"]}
    numbers = (dict(references), dict(orders))
    allowed = [(payer["id"], payee["id"]) for payer in payers for payee in payees
               if (timed or payer["id"] in dated or payee["id"] in dated)
               and frozenset((payer["id"], payee["id"])) not in apart
               and not any(mirror_pairs._numbers_contradict(table, payer["id"], payee["id"]) for table in numbers)]
    return payers, payees, allowed, positions, numbers, apart, dated


def expected(payers, payees, allowed, positions, numbers, apart, dated, timed):
    """Per component: the composition the rule folds, or None when it folds nothing."""
    by_id = {row["id"]: row for row in (*payers, *payees)}
    parent = {flow_id: flow_id for flow_id in by_id}

    def find(flow_id):
        while parent[flow_id] != flow_id:
            flow_id = parent[flow_id]
        return flow_id

    for payer, payee in allowed:
        parent[find(payer)] = find(payee)
    components = defaultdict(list)
    for pair in allowed:
        components[find(pair[0])].append(pair)
    result = {}
    for root, edges in components.items():
        left = sorted({payer for payer, _ in edges})
        right = sorted({payee for _, payee in edges})
        # Ranks by (second, proven place) within each side of the component.
        rank = {}
        for side in (left, right):
            keys = sorted((by_id[flow_id]["trade_time"], positions.get(flow_id, 0)) for flow_id in side)
            rank.update({flow_id: keys.index((by_id[flow_id]["trade_time"], positions.get(flow_id, 0))) for flow_id in side})
        both = [{scope for flow_id in left for scope in table.get(flow_id, {})}
                & {scope for flow_id in right for scope in table.get(flow_id, {})} for table in numbers]
        members = {flow_id for pair in apart for flow_id in pair}
        kind = {flow_id: (side, rank[flow_id], flow_id in dated,
                          *(frozenset((scope, frozenset(values)) for scope, values in table.get(flow_id, {}).items() if scope in shapes)
                            for table, shapes in zip(numbers, both)),
                          flow_id if flow_id in members else None)
                for side, ids in (("payer", left), ("payee", right)) for flow_id in ids}
        matchings = [[]]
        for size in range(1, min(len(left), len(right)) + 1):
            for chosen in combinations(edges, size):
                if len({p for p, _ in chosen}) == size and len({q for _, q in chosen}) == size:
                    matchings.append(list(chosen))
        top = max(len(matching) for matching in matchings)
        maximum = [matching for matching in matchings if len(matching) == top]

        def tiers(matching):
            shared = sum(any(mirror_pairs._shares(table, p, q) for table in numbers) for p, q in matching)
            seconds = sum(int(abs((by_id[p]["trade_time"] - by_id[q]["trade_time"]).total_seconds())) ** 2
                          if timed and p not in dated and q not in dated else 0 for p, q in matching)
            return -shared, seconds

        best = min(tiers(matching) for matching in maximum)
        optimal = [matching for matching in maximum if tiers(matching) == best]
        uncrossed = [matching for matching in optimal
                     if not any(rank[a] < rank[c] and rank[b] > rank[d] or rank[a] > rank[c] and rank[b] < rank[d]
                                for (a, b), (c, d) in combinations(matching, 2))]
        candidates = uncrossed or optimal
        compositions = {frozenset(Counter((kind[p], kind[q]) for p, q in matching).items()) for matching in candidates}
        result[root] = (next(iter(compositions)) if len(compositions) == 1 else None, candidates, kind, find)
    return result


@pytest.mark.parametrize("timed", [True, False], ids=["120-second", "same-day"])
def test_settle_agrees_with_exhaustive_enumeration(timed):
    for seed in range(3000):
        payers, payees, allowed, positions, numbers, apart, dated = instance(seed, timed)
        folded = mirror_pairs.settle(payers, payees, allowed, positions=positions, numbers=numbers,
                                     apart_members={flow_id for pair in apart for flow_id in pair}, dated=dated, timed=timed)
        for root, (composition, candidates, kind, find) in expected(payers, payees, allowed, positions, numbers, apart, dated, timed).items():
            mine = sorted(pair for pair in folded if find(pair[0]) == root)
            if composition is None:
                assert mine == [], (seed, mine)
            else:
                assert frozenset(Counter((kind[p], kind[q]) for p, q in mine).items()) == composition, (seed, mine)
                assert any(sorted(matching) == mine for matching in candidates), (seed, mine)
