"""Every pair the closed-side proof proves in the generated worlds is one true transfer.

The proof is run on every pending group of every cell, as a model that nominated every option and raised no
objection would have it run: nothing but the program's own check stands between a claim and its adoption.
The generator's ledgers reach two days before and one day after their transfers, so the horizon and the scan
are held to twelve hours here; a wider horizon only refuses more.
"""
from collections import Counter
from datetime import timedelta
import os
import random

import pytest

import adversarial_world as world
from adversarial_run import _import, origins

SEEDS = (7,)
CELLS = int(os.environ.get("CLOSED_SIDE_CELLS", "1200"))
HORIZON = timedelta(hours=12)


@pytest.mark.parametrize("seed", SEEDS)
def test_the_closed_side_proof_never_pairs_two_transfers(client, database, make_case, seed):
    from app import mirror_closed_side, mirror_pairs
    cells = [world.build(number, values, random.Random(number)) for number, values in enumerate(world.grid(seed, CELLS))]
    by_number = {cell.number: cell for cell in cells}
    stats, wrong = Counter(), []
    for balance in (True, False):
        chosen = [cell for cell in cells if (cell.values["balance"] == "yes") == balance]
        if not chosen:
            continue
        cid = make_case(f"SYN closed side {'bal' if balance else 'nobal'}")
        files, manifest = world.render(chosen, balance)
        for name, blob in files.items():
            _import(client, cid, name, blob)
        truth = {flow: {manifest.get(place) for place in places} for flow, places in origins(database, cid).items()}
        for item in database.q("select group_key from mirror_groups where case_id=? and verdict is null", [cid]):
            group = mirror_pairs._group_pairs(cid, item["group_key"])
            outcome = mirror_closed_side.prove(cid, group, horizon=HORIZON, scan=HORIZON)
            stats["groups"] += 1
            if not outcome.proved:
                stats["refused:" + outcome.reason] += 1
                continue
            for payer, payee in outcome.pairs:
                sides = [truth.get(payer, set()), truth.get(payee, set())]
                one = all(len(side) == 1 and None not in side for side in sides)
                (a,), (b,) = sides if one else ((None,), (None,))
                cell = by_number.get(a[0]) if a else None
                bucket = "+".join(sorted(cell.outside)) if cell is not None and cell.outside else "in_axiom"
                if one and a[:2] == b[:2] and a[1] is not None and {a[2], b[2]} == {"payer", "payee"}:
                    stats["right:" + bucket] += 1
                else:
                    stats["wrong:" + bucket] += 1
                    wrong.append({"outside": bucket, "values": cell.values if cell is not None else None,
                                  "numbers": outcome.numbers})
    print(seed, dict(sorted(stats.items())))
    # The proof does not stand idle: some groups of the grid are proved.
    assert stats["right:in_axiom"] > 0
    assert wrong == [], (dict(stats), wrong[:5])
