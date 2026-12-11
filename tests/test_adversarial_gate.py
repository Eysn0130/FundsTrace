"""Resident gate: generated worlds with a known truth, run through the ordinary import.

Inside the world axioms (docs/money-contract.md, same-pair section: W2 declared numbers are unique,
W3 both sides within 120 seconds, W5 a closed balance chain has no missing rows) two different
transfers must never fold into one, and a trace score of 100 or 95 must match the truth. Cells
whose construction breaks an axiom are counted apart and are not failures.
"""
from __future__ import annotations

import adversarial_trace as tworld
import adversarial_world as world
from adversarial_run import same_pair, trace

SAME_PAIR_SEED, SAME_PAIR_CELLS = 7, 1200
TRACE_SEED, TRACE_CELLS = 11, 160


def test_generated_same_pair_worlds_never_fold_two_transfers(client, database, make_case):
    specs = list(enumerate(world.grid(SAME_PAIR_SEED, SAME_PAIR_CELLS)))
    violations, stats = same_pair(client, database, make_case, specs)
    inside = [item for item in violations if not item["outside"]]
    assert stats["right"] > 0
    assert inside == [], (stats, inside[:5])


def test_generated_trace_worlds_score_only_the_truth(client, database, make_case):
    specs = list(enumerate(tworld.grid(TRACE_SEED, TRACE_CELLS)))
    violations, stats = trace(client, database, make_case, specs)
    inside = [item for item in violations if not item["outside"]]
    assert stats["target:100"] and stats["target:95"]
    assert inside == [], (stats, inside[:5])


def test_grid_reaches_every_value_of_every_dimension():
    cells = world.grid(SAME_PAIR_SEED, SAME_PAIR_CELLS)
    for key, values in world.DIMENSIONS.items():
        assert {cell[key] for cell in cells} == set(values), key
