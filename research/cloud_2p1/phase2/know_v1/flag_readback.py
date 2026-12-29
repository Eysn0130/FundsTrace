"""Adversarial checks on the four application stages of public flag_practice only."""
from argparse import ArgumentParser
from copy import deepcopy
from decimal import Decimal

from .. import composition, fresh
from ..engine import require
from ..fresh import binary, digest
from . import data, flag_review, guard, open_flags
from .flag_practice import STAGES


def independent(name):
    _, *rows = open_flags.cells(**open_flags.PREVIEWS[name][0])
    if name == "first":
        require(open_flags.opening_check() == {3: [2, 3], 8: [27]}, "different negative")
        return dict(reason="neither_closes", adopted=False)
    physical, totals = [], {}
    possible = {3, 8}
    for n, r in enumerate(rows, 2):
        delta = Decimal(r[3]) - Decimal(r[6])
        require(abs(delta) == Decimal(r[1]) > 0, "different amount")
        physical.append([n, r[5], r[1], r[3], delta > 0])
        totals[r[5]] = totals.get(r[5], Decimal(0)) + abs(delta)
        possible = {c for c in possible if r[c-1] == ("贷" if delta > 0 else "借")}
    column, = possible
    return dict(reason="eligible", adopted=True, column=column, physical=physical,
                totals={k: format(v, ".2f") for k, v in totals.items()})


def checks(folder):
    composition.check(folder)
    stages = [fresh.read(folder / (stage+".json")) for stage in STAGES]
    require(len({record["cancelled"] for record in stages}) == 1
            and all(len(record["cases"]) == 3 for record in stages), "wrong controls")
    denied, movements = 0, 0
    for i, name in enumerate(("first", "left", "right")):
        original = [record["cases"][i] for record in stages]
        raw = open_flags.body(open_flags.PREVIEWS[name][0])
        truth = independent(name)
        result = flag_review.assess(truth, *original, raw=raw)
        movements += result.get("source_rows", 0)
        changes = [((0, "adopted"), None), ((0, "reason"), "unproved"), ((3, "empty"), False),
                   ((3, "empty"), 1), ((3, "empty"), None)]
        if i:
            ledger = original[0]["result"]
            changes.extend([
                ((0, "grant", "source"), "0"*64), ((0, "grant", "revision"), "1"*32),
                ((0, "grant", "case"), original[0]["case"]+1), ((0, "grant", "upload"), "2"*32),
                ((0, "grant", "proof"), "3"*64), ((0, "grant", "analysis"), ""),
                ((0, "request", "mark_accounts"), [1]), ((0, "request", "ready_revision"), ""),
                ((0, "request", "mapping", "direction"), ""), ((0, "result", "column"), 11-ledger["column"]),
                ((0, "result", "totals", "CNY"), "0.00"), ((0, "result", "ids", 0), ledger["ids"][1]),
                ((0, "result", "physical"), ledger["physical"][:-1]),
                ((0, "result", "physical"), ledger["physical"][::-1]),
                ((0, "result", "physical", 0, 1), ""), ((0, "result", "physical", 1, 2), "0.00"),
                ((0, "result", "physical", -1, 3), "0.00"),
                ((0, "result", "physical", 0, 4), not ledger["physical"][0][4]),
                ((1, "readback"), "0"*64), ((2, "withdrawn"), False)])
        else:
            changes.extend([((1, "empty"), False), ((2, "empty"), False)])
        for path, value in changes:
            changed = deepcopy(original)
            part = changed
            for key in path[:-1]:
                part = part[key]
            require(binary(part[path[-1]]) != binary(value), "no change")
            part[path[-1]] = value
            if path[:2] == (0, "result"):
                # Even two agreeing but incorrect records must fail.
                changed[1]["readback"] = digest(binary(changed[0]["result"]))
            try:
                flag_review.assess(truth, *changed, raw=raw)
            except ValueError:
                denied += 1
            else:
                raise ValueError("altered observations accepted")
    require(denied == 57 and movements == 52, "changed coverage")
    return dict(schema="ft2-direction-safety/1/public", registered=2, movements=movements,
                withdrawn=2, no_registration=2, empty=4, altered_receipts_denied=denied,
                inference=False, synthetic_only=True, production=False, activation=False)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("folder")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    result = checks(composition.RUNS / args.folder)
    location = data.HERE / "flag_public.json"
    if args.record:
        guard.record(location, result)
    require(location.read_bytes() == binary(result), "changed public results")
    print("verified", digest(binary(result)))
