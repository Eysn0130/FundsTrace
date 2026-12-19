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
# The cells are independent worlds, so they are checked in parts (by cell number), each its own test: CI
# deals the parts to different shards instead of one shard carrying the whole grid in one test.
PARTS = int(os.environ.get("CLOSED_SIDE_PARTS", "8"))
HORIZON = timedelta(hours=12)
# Axiom C: the payee books a transfer no earlier than the payer less thirty seconds. Ten seconds early is
# inside it and must never be paired wrongly; forty-five seconds early breaks it and is reported apart.
EARLY = {"early10": (-10, -10), "early45": (-45, -45)}


def _early_cells(start):
    off = {key: values[0] for key, values in world.DIMENSIONS.items()}
    cells = []
    for delay in EARLY:
        for count in (1, 2, 3):
            for spacing in ("apart", "close"):
                for omit in ("none", "excerpt", "excerpt_swap", "chain_break", "edge_gap"):
                    number = start + len(cells)
                    cell = world.build(number, {**off, "delay": delay, "count": count, "spacing": spacing, "omit": omit},
                                       random.Random(number))
                    if delay == "early45":
                        cell.outside.add("C")
                    cells.append(cell)
    return cells


@pytest.mark.parametrize("part", range(PARTS))
@pytest.mark.parametrize("seed", SEEDS)
def test_the_closed_side_proof_never_pairs_two_transfers(client, database, make_case, seed, part, monkeypatch):
    from app import mirror_closed_side, mirror_pairs
    monkeypatch.setattr(world, "NEAR_DELAYS", {**world.NEAR_DELAYS, **EARLY})
    cells = [world.build(number, values, random.Random(number)) for number, values in enumerate(world.grid(seed, CELLS))]
    cells += _early_cells(len(cells))
    cells = [cell for cell in cells if cell.number % PARTS == part]
    by_number = {cell.number: cell for cell in cells}
    stats, wrong, miscounted = Counter(), [], []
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
            if outcome.count is not None:
                # The count is the number of true transfers with a record in the group: none more, none less.
                members = {flow: truth.get(flow, set()) for flow in group.rows}
                known = all(len(side) == 1 and None not in side for side in members.values())
                transfers = {next(iter(side))[:2] for side in members.values()} if known else set()
                cell = by_number.get(next(iter(transfers))[0]) if transfers else None
                bucket = "+".join(sorted(cell.outside)) if cell is not None and cell.outside else "in_axiom"
                if known and all(key[1] is not None for key in transfers) and len(transfers) == outcome.count:
                    stats["count_right:" + bucket] += 1
                else:
                    stats["count_wrong:" + bucket] += 1
                    miscounted.append({"outside": bucket, "values": cell.values if cell is not None else None,
                                       "count": outcome.count, "transfers": len(transfers), "numbers": outcome.numbers})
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
    print(seed, part, dict(sorted(stats.items())))
    # The proof does not stand idle: some groups of the grid are proved.
    assert stats["right:in_axiom"] > 0
    # Nothing is paired wrongly, inside the axioms or outside them. Where receipts are booked 45 seconds
    # before their payments (C broken), the order of the clocks excludes a candidate only when both ledgers
    # close with equal counts, and then leaves no assignment at all. The one known residue needs clocks that
    # run early for one transfer and late for another between two closed ledgers; the generator's cells give
    # every transfer of a cell the same delay, so it is held by its own test in test_mirror_closed_side.
    print("wrong where C is broken:", sum(1 for item in wrong if "C" in item["outside"].split("+")))
    # pytest does not show what a passing test prints: the statistics also go to the CI run's summary.
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(f"closed-side adversarial seed {seed}, part {part + 1}/{PARTS}, {len(cells)} cells: `{dict(sorted(stats.items()))}`, "
                         f"wrong {len(wrong)}, miscounted {len(miscounted)}\n\n")
    assert wrong == [], (dict(stats), wrong[:5])
    # A proved count is the number of true transfers, in every cell: with one ledger open, with unequal
    # numbers of records, inside the axioms and outside them.
    assert stats["count_right:in_axiom"] > 0
    assert miscounted == [], (dict(stats), miscounted[:5])
