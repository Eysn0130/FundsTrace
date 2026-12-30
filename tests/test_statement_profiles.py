"""Pair-by-pair oracle for unnumbered statements with different coverage."""
from collections import Counter, defaultdict
from itertools import combinations, product
import random

from app import statement_questions


def _sample(seed):
    draw = random.Random(seed)
    size, movements = draw.randint(3, 10), draw.randint(6, 12)
    individual, evidence, cells, books = set(), {}, {}, {}
    for k in range(movements):
        peer = "SYN-C" + str(k if k < 8 else draw.randint(0, 7))
        scope = draw.choice((None, "SYN-P", "SYN-Q"))
        common = k < seed % 8
        movement = (k % 2 == 0, "CNY", 3251+k, False, k, peer)
        owners = {}
        for number in range(size):
            if not common and draw.randrange(8) == 0:
                continue
            own = f"SYN-owner-{number}"
            visits = owners[own] = []
            for _ in range(1 + draw.randint(0, 1)):
                flow = len(cells)+1
                balance = 3000 if common else draw.choice((None, None, 5000, 3000, 3000, 3000))
                source = scope if common else draw.choice((scope, scope, None, "SYN-X"))
                if draw.randrange(7) == 0:
                    individual.add(flow)
                visits.append(dict(id=flow, own=own, peer=peer, owner_name="", named="",
                                   balance=balance, documents=frozenset((1,))))
                evidence[flow] = source, frozenset()
                cells[flow] = (own, movement, balance, source)
        if len(owners) > 1:
            books[movement] = owners
    return cells, books, individual, evidence


def _enumerate(cells):
    # Compare all original occurrences before requiring five different
    # counterparties in the same pair of books. No frequency shortcut.
    candidates, peers = defaultdict(set), defaultdict(set)
    for (a, first), (b, second) in combinations(cells.items(), 2):
        left, movement, x, p = first
        right, other, y, q = second
        if left == right or movement != other:
            continue
        if x is not None and y is not None and x != y:
            continue
        if p and q and p != q:
            continue
        key = frozenset((left, right))
        candidates[key].add((a, b))
        peers[key].add(movement[-1])
    return {pair for key in peers if len(peers[key]) >= 5 for pair in candidates[key]}


def _read(books, individual, evidence, focus=None):
    edges, bands = Counter(), Counter()
    for left, right in statement_questions._varied(books, individual=individual, evidence=evidence, focus=focus):
        output = edges
        if left is right:
            if len({row["own"] for row in left}) > 2:
                if focus is not None:
                    # This band has already been indexed for every owner.
                    continue
                output = bands
            pairs = combinations(left, 2)
        else:
            pairs = product(left, right)
        for a, b in pairs:
            if a["own"] != b["own"] and (focus is None or focus in (a["own"], b["own"])):
                output[tuple(sorted((a["id"], b["id"])))] += 1
    return edges, bands


def test_each_eligible_visit_and_each_focused_page():
    for seed in range(512):
        cells, books, individual, evidence = _sample(seed)
        expected = _enumerate(cells)
        edges, bands = _read(books, individual, evidence)
        assert edges + bands == Counter(expected), seed
        for owner in {r[0] for r in cells.values()}:
            wanted = {pair for pair in expected if pair not in bands and any(cells[i][0] == owner for i in pair)}
            assert _read(books, individual, evidence, owner)[0] == Counter(wanted), (seed, owner)
