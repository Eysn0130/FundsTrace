"""Every generated counterexample counts, including violations of the model assumptions."""
import pytest

import adversarial_trace as tworld
import adversarial_world as world
from adversarial_run import same_pair, trace

SEEDS, SAME_PAIR_CELLS = (7, 82471, 12047, 65537), 3000
TRACE_CELLS = 612


@pytest.mark.parametrize("seed", SEEDS)
def test_generated_same_pair_worlds_never_fold_two_transfers(client, database, make_case, seed):
    specs = list(enumerate(world.grid(seed, SAME_PAIR_CELLS)))
    violations, stats = same_pair(client, database, make_case, specs)
    inside = sum(not item["outside"] for item in violations)
    print(seed, dict(stats), "inside", inside, "outside", len(violations) - inside)
    assert stats["right"] > 0
    assert violations == [], (stats, violations[:5])


@pytest.mark.parametrize("seed", (*SEEDS, 11))
def test_generated_trace_worlds_score_only_the_truth(client, database, make_case, seed):
    specs = list(enumerate(tworld.grid(seed, TRACE_CELLS)))
    violations, stats = trace(client, database, make_case, specs)
    inside = sum(not item["outside"] for item in violations)
    print(seed, dict(stats), "inside", inside, "outside", len(violations) - inside)
    assert not stats["anchor_missing"]
    # An equal amount alone proves nothing (PR 903): the steps that stood on it, score 95, are asked now, each naming
    # the right record, and none is drawn. Every step a complete book with balances proves is still proved.
    assert not stats["target:95"] and not stats["source:95"]
    for way in ("target", "source"):
        assert stats[way + ":100"] and stats[way + ":asked"] >= stats[way + ":must_ask"] == 16
        assert stats[way + ":proved"] == stats[way + ":provable"] > 0
    assert violations == [], (stats, violations[:5])


def test_grid_reaches_every_value_of_every_dimension():
    cells = world.grid(SEEDS[0], SAME_PAIR_CELLS)
    for key, values in world.DIMENSIONS.items():
        assert {cell[key] for cell in cells} == set(values), key
