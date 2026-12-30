"""Unblinded synthetic checks only. No store, case, trial identifier or score."""
from collections import Counter
from random import Random

from ..engine import require
from ..fresh import binary, digest
from . import opening_inputs as creator, opening_pair as decision, flag_guard as prior, hint_inputs


def original(rows):
    return ("\n".join(",".join(r) for r in [prior.HEADER,*rows])+"\n").encode()


def family():
    count = Counter()
    for seed in (101,233,701):
        for text,label in creator.draw(seed):
            observed = decision.inspect(text.encode())
            expected = "stock" if label["baseline"] else "opening" if label["asserted"] else "hold"
            require(observed.route==expected and observed.column==label["column"],"unexpected public role")
            if expected=="opening":
                import json
                evidence = json.loads(observed.proof)
                require(evidence["chosen"]==label["column"] and evidence["totals"]==label["totals"]
                        and evidence["steps"]==len(label["physical"])-2
                        and evidence["original"]==digest(text.encode()), "wrong movement proof")
            count[expected] += 1
    require(count=={"opening":12,"hold":42,"stock":6}, "changed coverage")
    for name in hint_inputs.CASES:
        x = decision.inspect(hint_inputs.fixture(name))
        require(x.route=="hold" and x.column is None, "relaxed original short case")
    count["short_original_hold"] = 8
    return count


def boundary():
    text,label = creator.render(Random(37),"early_a")
    rows = prior.read(text.encode())
    kept = [t for currency in ("CNY","USD") for t in [r for r in rows if r[5]==currency][:11]]
    controls = sorted(kept)
    require(len(controls)==22 and decision.inspect(original(controls)).route=="opening",
            "not at minimum step count")
    denials = 0
    for bad in (controls[:-1], controls+[controls[-1]], controls[:10]+controls[11:], controls[::-1][1:]):
        require(decision.inspect(original(bad)).route=="hold", "lost step, gap or duplicate accepted")
        denials += 1
    for col,value in ((0,"2026-03-04"),(1,"0.10"),(2,"x"),(3,"0.00"),(4,""),(5,""),
                      (6,"0.00"),(7,""),(1,"1e-2"),(3,"1.001")):
        modified = [list(r) for r in controls]
        modified[-1][col] = value
        require(decision.inspect(original(modified)).route=="hold", "tail change accepted")
        denials += 1
    for k in prior.FLAGS:
        for n in (0,len(controls)-1):
            variant = [list(r) for r in controls]
            # Force both candidates to contradict a real posting.
            wrong = "贷" if variant[n][label["column"]-1]=="借" else "借"
            variant[n][2] = variant[n][7] = wrong
            if k==8:
                for row in variant:
                    row[2],row[7] = row[7],row[2]
            require(decision.inspect(original(variant)).route=="hold","contradicted sign accepted")
            denials += 1
    # Swapping only the physical flag columns must change the proved coordinate.
    for row_order in (controls,controls[::-1]):
        moved = [list(r) for r in row_order]
        for row in moved:
            row[2],row[7] = row[7],row[2]
        rotated = decision.inspect(original(moved))
        require(rotated.route=="opening" and rotated.column==8, "position or order bias")
    return dict(minimum_steps=20,minimum_accepted=3,mutants_refused=denials)


if __name__=="__main__":
    print("RESULT",digest(binary(dict(family=family(),boundary=boundary()))))
