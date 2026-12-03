"""Rule components over 64 records get the small groups' answer, or none.

docs/money-contract.md (两侧账本同一笔): a component of at most 64 records is
compared exactly by ``mirror_pairs.settle`` (itself checked against
exhaustive enumeration in test_mirror_settle_exhaustive). A larger one is
settled along the posting order when every pair within 120 seconds is
allowed and none names one number, or by locking the payer and payee that
alone name one number and comparing the rest exactly. Synthetic components
of 66 to about 110 records (fixed seeds) are settled both ways: by the large
path, and by the same exact comparison with the 64-record and search limits
lifted. The large path never folds a composition the exact comparison does
not (no fold by guess), and here it leaves nothing undecided that the exact
comparison folds.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import random

import pytest

from app import mirror_pairs

BASE = datetime(2026, 1, 2, 10)
SHAPE = ("PAY-", 8)


class Instance:
    def __init__(self):
        self.rows, self.references, self.orders = [], defaultdict(dict), defaultdict(dict)
        self.positions, self.apart, self.dated = {}, set(), set()

    def add(self, side, stamp, dated=False):
        row = {"id": len(self.rows) + 1, "side": side, "trade_time": stamp, "trade_time_utc": None, "basis": "unqualified",
               "self_account": "A" if side == "payer" else "B", "payer_account": "A", "payee_account": "B",
               "amount": Decimal("100.00"), "currency": "CNY"}
        self.rows.append(row)
        if dated:
            self.dated.add(row["id"])
        return row["id"]

    def place(self, rng, chance):
        """Proven posting places for some same-second blocks of each side."""
        for side in ("payer", "payee"):
            blocks = defaultdict(list)
            for row in self.rows:
                if row["side"] == side:
                    blocks[row["trade_time"]].append(row["id"])
            for block in blocks.values():
                if len(block) > 1 and rng.random() < chance:
                    rng.shuffle(block)
                    self.positions.update({flow_id: place for place, flow_id in enumerate(block)})

    def settle(self, timed):
        payers = [row for row in self.rows if row["side"] == "payer"]
        payees = [row for row in self.rows if row["side"] == "payee"]
        numbers = (dict(self.references), dict(self.orders))
        allowed = [(payer["id"], payee["id"]) for payer in payers for payee in payees
                   if (abs(payer["trade_time"] - payee["trade_time"]) <= mirror_pairs.TOLERANCE if timed
                       else payer["id"] in self.dated or payee["id"] in self.dated)
                   and frozenset((payer["id"], payee["id"])) not in self.apart
                   and not any(mirror_pairs._numbers_contradict(table, payer["id"], payee["id"]) for table in numbers)]
        folded = mirror_pairs.settle(payers, payees, allowed, positions=self.positions, numbers=numbers,
                                     apart_members={flow_id for pair in self.apart for flow_id in pair},
                                     dated=self.dated, timed=timed)
        return allowed, folded

    def kinds(self, allowed):
        """Each component's records by kind, as settle reads them."""
        parent = {row["id"]: row["id"] for row in self.rows}

        def find(flow_id):
            while parent[flow_id] != flow_id:
                flow_id = parent[flow_id]
            return flow_id

        for payer, payee in allowed:
            parent[find(payer)] = find(payee)
        members = defaultdict(list)
        for row in self.rows:
            members[find(row["id"])].append(row)
        numbers = (dict(self.references), dict(self.orders))
        told = {flow_id for pair in self.apart for flow_id in pair}
        kind = {}
        for rows in members.values():
            sides = {side: [row for row in rows if row["side"] == side] for side in ("payer", "payee")}
            rank = {}
            for side in sides.values():
                keys = sorted((row["trade_time"], self.positions.get(row["id"], 0)) for row in side)
                rank.update({row["id"]: keys.index((row["trade_time"], self.positions.get(row["id"], 0))) for row in side})
            both = [{scope for row in sides["payer"] for scope in table.get(row["id"], {})}
                    & {scope for row in sides["payee"] for scope in table.get(row["id"], {})} for table in numbers]
            for row in rows:
                kind[row["id"]] = (row["side"], rank[row["id"]], row["id"] in self.dated,
                                   *(frozenset((scope, frozenset(values)) for scope, values in table.get(row["id"], {}).items()
                                               if scope in shapes) for table, shapes in zip(numbers, both)),
                                   row["id"] if row["id"] in told else None)
        return find, kind


def core(rng, instance, *, apart=True):
    """A small random component as in test_mirror_settle_exhaustive."""
    ids = {side: [instance.add(side, BASE + timedelta(seconds=rng.choice((0, 10, 20, 30)))) for _ in range(rng.randint(1, 6))]
           for side in ("payer", "payee")}
    for flow_id in (*ids["payer"], *ids["payee"]):
        if rng.random() < 0.15:
            instance.references[flow_id][("issuer", "channel", "scope")] = {rng.choice("xy")}
        if rng.random() < 0.4:
            instance.orders[flow_id][rng.choice((SHAPE, ("ORD-", 8)))] = {rng.choice("ABC")}
    if apart and rng.random() < 0.2:
        instance.apart.add(frozenset((rng.choice(ids["payer"]), rng.choice(ids["payee"]))))
    return ids


def locked(rng, instance, count, *, spread=60, gap=50):
    """Pairs naming one order number no other record names."""
    for number in range(count):
        at = BASE + timedelta(seconds=rng.randint(-spread, spread))
        payer = instance.add("payer", at)
        payee = instance.add("payee", at + timedelta(seconds=rng.randint(0, gap)))
        for flow_id in (payer, payee):
            instance.orders[flow_id][SHAPE] = {f"L{number:03d}"}


def plain(rng, instance, payers, payees, seconds):
    """Records naming no number, with ties in some seconds."""
    for side, count in (("payer", payers), ("payee", payees)):
        for _ in range(count):
            instance.add(side, BASE + timedelta(seconds=rng.choice(seconds)))


def numbered(seed):
    rng = random.Random(seed)
    instance = Instance()
    core(rng, instance)
    locked(rng, instance, rng.randint(30, 40))
    instance.place(rng, 0.5)
    return instance


def chain(seed):
    rng = random.Random(seed)
    instance = Instance()
    payers = rng.randint(33, 50)
    payees = payers + rng.choice((0, 0, 1, -1, 3))
    plain(rng, instance, payers, payees, range(0, rng.choice((1, 3, 40, 400)), rng.choice((1, 2, 5))))
    instance.place(rng, rng.choice((0.0, 0.5, 1.0)))
    return instance


def mixed(seed):
    rng = random.Random(seed)
    instance = Instance()
    locked(rng, instance, rng.randint(20, 34), spread=200, gap=rng.choice((0, 5, 50)))
    plain(rng, instance, rng.randint(1, 8), rng.randint(1, 8), range(-200, 200, rng.choice((1, 10, 30))))
    instance.place(rng, 0.5)
    return instance


def same_day(seed):
    rng = random.Random(seed)
    instance = Instance()
    day = BASE.replace(hour=0)
    for _ in range(rng.randint(1, 3)):
        flow_id = instance.add("payer", day, dated=True)
        if rng.random() < 0.3:
            instance.orders[flow_id][SHAPE] = {rng.choice("ABC")}
    for number in range(rng.randint(32, 40)):
        payer = instance.add("payer", day + timedelta(hours=9, seconds=rng.randint(0, 3000)))
        payee = instance.add("payee", day, dated=True)
        for flow_id in (payer, payee):
            instance.orders[flow_id][SHAPE] = {f"L{number:03d}"}
    for _ in range(rng.randint(0, 3)):
        instance.add("payee", day + timedelta(hours=rng.randint(9, 17)))
    instance.place(rng, 0.5)
    return instance


FAMILIES = {"numbered": (numbered, True, 120), "chain": (chain, True, 120), "mixed": (mixed, True, 120),
            "same-day": (same_day, False, 60)}


def counting(monkeypatch, used):
    """Count how often the posting-order and locking paths decide or decline."""
    for name in ("_monotone", "_locked"):
        def call(*args, _name=name, _function=getattr(mirror_pairs, name), **kwargs):
            found = _function(*args, **kwargs)
            used[_name, "decided" if found is not None else "declined"] += 1
            return found
        monkeypatch.setattr(mirror_pairs, name, call)


@pytest.mark.parametrize("family", FAMILIES)
def test_large_components_fold_what_the_exact_comparison_folds(family, monkeypatch):
    build, timed, count = FAMILIES[family]
    tally, used = Counter(), Counter()
    for seed in range(count):
        instance = build(seed)
        counting(monkeypatch, used)
        allowed, mine = instance.settle(timed)
        monkeypatch.undo()
        # The same exact comparison as for 64 records or fewer, its limits lifted.
        monkeypatch.setattr(mirror_pairs, "GROUP_LIMIT", 10 ** 9)
        # Ten times the production limit: on these seeds 10 ** 6 steps gives
        # up on the same component and returns the same tally, but its memo
        # grows to about 8 GB, which a test runner must not hold.
        monkeypatch.setattr(mirror_pairs, "SEARCH_LIMIT", 50_000)
        # It can still give up on many alike records: no reference answer then.
        gave_up, search = set(), mirror_pairs._pairings

        def recorded(left, *args):
            try:
                return search(left, *args)
            except mirror_pairs._Undecided:
                gave_up.update(left)
                raise
        monkeypatch.setattr(mirror_pairs, "_pairings", recorded)
        _, exact = instance.settle(timed)
        monkeypatch.undo()
        find, kind = instance.kinds(allowed)
        for root in {find(payer) for payer, _ in allowed}:
            members = {row["id"] for row in instance.rows if find(row["id"]) == root}
            if len(members) <= mirror_pairs.GROUP_LIMIT:
                continue
            ours = Counter((kind[p], kind[q]) for p, q in mine if find(p) == root)
            theirs = Counter((kind[p], kind[q]) for p, q in exact if find(p) == root)
            if gave_up & members:
                tally["exact gave up"] += 1
                continue
            if ours:
                assert ours == theirs, (family, seed)  # never a fold the exact comparison does not make
            tally["folded" if ours else "left" if not theirs else "only exact"] += 1
    assert tally["only exact"] == 0, (family, tally)
    assert tally["folded"] and tally["left"], (family, tally)  # both outcomes are exercised
    assert tally["exact gave up"] <= count // 4, (family, tally)
    path = "_monotone" if family == "chain" else "_locked"
    assert used[path, "decided"] >= sum(tally.values()) // 2, (family, tally, used)


@pytest.mark.parametrize("timed", [True, False], ids=["120-second", "same-day"])
def test_the_large_path_agrees_with_exhaustive_enumeration_on_small_components(timed, monkeypatch):
    """Every component of two records or more takes the large path (posting
    order, locking, exact comparison as the fallback), checked against the
    brute force of test_mirror_settle_exhaustive."""
    from test_mirror_settle_exhaustive import expected, instance
    monkeypatch.setattr(mirror_pairs, "GROUP_LIMIT", 1)
    used = Counter()
    counting(monkeypatch, used)
    for seed in range(3000):
        payers, payees, allowed, positions, numbers, apart, dated = instance(seed, timed)
        folded = mirror_pairs.settle(payers, payees, allowed, positions=positions, numbers=numbers,
                                     apart_members={flow_id for pair in apart for flow_id in pair}, dated=dated, timed=timed)
        for root, (composition, candidates, kind, find) in expected(payers, payees, allowed, positions, numbers, apart,
                                                                     dated, timed).items():
            mine = sorted(pair for pair in folded if find(pair[0]) == root)
            if composition is None:
                assert mine == [], (seed, mine)
            else:
                assert frozenset(Counter((kind[p], kind[q]) for p, q in mine).items()) == composition, (seed, mine)
                assert any(sorted(matching) == mine for matching in candidates), (seed, mine)
    assert used["_locked", "decided"] > 100, used
    if timed:
        assert used["_monotone", "decided"] > 100, used


def relabelled(seed, payers, payees, allowed, positions, numbers, apart, dated):
    """The same records under other IDs in another order (rows, numbers,
    places, pairs told apart, date-only records), and the way back."""
    rng = random.Random(seed)
    ids = [row["id"] for row in (*payers, *payees)]
    to = dict(zip(ids, rng.sample(range(10 ** 6, 2 * 10 ** 6), len(ids))))
    back = {value: key for key, value in to.items()}
    rows = lambda side: [{**row, "id": to[row["id"]]} for row in rng.sample(side, len(side))]
    return (rows(payers), rows(payees), [(to[p], to[q]) for p, q in rng.sample(allowed, len(allowed))],
            {to[key]: place for key, place in positions.items()},
            tuple({to[key]: value for key, value in table.items()} for table in numbers),
            {frozenset(to[key] for key in pair) for pair in apart}, {to[key] for key in dated}), back


@pytest.mark.parametrize("timed", [True, False], ids=["120-second", "same-day"])
def test_record_ids_and_row_order_never_choose_a_composition(timed):
    """docs/money-contract.md: physical row order and record IDs never
    choose. The same components under shuffled IDs and rows fold the same
    composition (small ones exactly, large ones on the large path)."""
    from test_mirror_settle_exhaustive import expected, instance
    cases = [instance(seed, timed) for seed in range(1500)]
    for family in ([numbered, chain, mixed] if timed else [same_day]):
        for seed in range(25):
            built = family(seed)
            payers = [row for row in built.rows if row["side"] == "payer"]
            payees = [row for row in built.rows if row["side"] == "payee"]
            allowed, _ = built.settle(timed)
            cases.append((payers, payees, allowed, built.positions, (dict(built.references), dict(built.orders)),
                          built.apart, built.dated))
    for seed, (payers, payees, allowed, positions, numbers, apart, dated) in enumerate(cases):
        settle = lambda payers, payees, allowed, positions, numbers, apart, dated: mirror_pairs.settle(
            payers, payees, allowed, positions=positions, numbers=numbers,
            apart_members={flow_id for pair in apart for flow_id in pair}, dated=dated, timed=timed)
        original = settle(payers, payees, allowed, positions, numbers, apart, dated)
        moved, back = relabelled(seed, payers, payees, allowed, positions, numbers, apart, dated)
        again = [(back[p], back[q]) for p, q in settle(*moved)]
        for root, (_, _, kind, find) in expected(payers, payees, allowed, positions, numbers, apart, dated,
                                                 timed).items() if len(payers) + len(payees) <= 12 else ():
            mine = Counter((kind[p], kind[q]) for p, q in original if find(p) == root)
            assert mine == Counter((kind[p], kind[q]) for p, q in again if find(p) == root), seed
        if len(payers) + len(payees) > 12:
            instance_kinds = Instance()
            instance_kinds.rows = [*payers, *payees]
            instance_kinds.references, instance_kinds.orders = (defaultdict(dict, table) for table in numbers)
            instance_kinds.positions, instance_kinds.apart, instance_kinds.dated = positions, apart, dated
            find, kind = instance_kinds.kinds(allowed)
            assert Counter((kind[p], kind[q]) for p, q in original) == Counter((kind[p], kind[q]) for p, q in again), seed
