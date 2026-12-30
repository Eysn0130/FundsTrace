"""Compare a complete dual-currency observation with separately committed signed journal entries."""
from collections import Counter
from decimal import Decimal

from ..engine import require
from ..fresh import binary, digest
from . import opening_pair

FLAGS = dict(activation=False, production=False, synthetic_only=True, inference=False)
PROFILE = "ft25-simultaneous-openings/1"


def scope(practice):
    require(type(practice) is bool, "undefined population")
    if practice:
        return dict(group="public", positions=4, baseline=1, opportunities=1, holds=2, movements=44)
    return dict(group="separate", positions=12, baseline=2, opportunities=4, holds=6, movements=132)


def measure(practice, packets, reference, rows, marker):
    limits = scope(practice)
    require(len(reference)==len(packets)==limits["positions"] and marker["archive"]==digest(binary(rows)),
            "coverage or observation mismatch")
    counts = Counter()
    roles = Counter()
    sums = Counter()
    for raw, label, record in zip(packets, reference, rows["apply"], strict=True):
        require(label["source"]==digest(raw), "different position")
        expected = label["expected"]
        allowed, earlier = expected["eligible"], expected["baseline"]
        require(type(allowed) is bool and type(earlier) is bool and (not earlier or allowed),
                "unregistered expectation")
        require((type(expected["column"]) is int and expected["column"] in (3,8))
                if allowed else expected["column"] is None, "unregistered role")
        # Each existing decision was either retained through the original path or withheld.
        baseline = opening_pair.prior.inspect(raw)
        old = baseline.column is not None
        seen = record.get("original",record)
        posted = seen["adopted"]
        require(type(posted) is bool, "untyped outcome")
        counts["cases"] += 1
        counts["eligible"] += int(allowed)
        counts["eligible_rows"] += len(expected["physical"]) if allowed else 0
        counts["prior_admitted"] += int(old)
        counts["prior_correct"] += int(old and earlier and baseline.column==expected["column"])
        counts["prior_error"] += int(old!=earlier or (old and baseline.column!=expected["column"]))
        counts["missed"] += int(allowed and not posted)
        counts["wrong_disposition"] += int(allowed!=posted)
        counts["unsupported"] += int(posted and not allowed)
        if not posted:
            counts["withheld"] += 1
            continue
        actual = seen["result"]
        exact = all(binary(actual[k])==binary(expected[k]) for k in ("column","totals","physical"))
        counts["wrong_adoption"] += int(not allowed or not exact)
        counts["wrong_column"] += int(actual["column"]!=expected["column"])
        counts["wrong_totals"] += int(binary(actual["totals"])!=binary(expected["totals"]))
        counts["wrong_movements"] += int(binary(actual["physical"])!=binary(expected["physical"]))
        counts["posted"] += 1
        counts["correct"] += int(allowed and exact)
        counts["retained"] += int(earlier and exact and record["route"]=="stock")
        added = allowed and exact and not old and record["route"]=="opening"
        counts["additional"] += int(added)
        if added:
            roles["column_"+str(actual["column"])] += 1
            lines = [s.split(",") for s in raw.decode().splitlines()[1:]]
            indices = {}
            conflicts = []
            for n,cells in enumerate(lines):
                indices[cells[5]] = min(indices.get(cells[5],(cells[0],n)),(cells[0],n))
                if cells[2]!=cells[7]:
                    conflicts.append(n)
            require(len(lines)==22 and len({c[1] for c in lines})==5 and len(conflicts)==2
                    and len(indices)==2 and set(conflicts)=={pair[1] for pair in indices.values()},
                    "opening conflict population")
            roles["ascending" if lines[0][0]<lines[-1][0] else "descending"] += 1
        for _,unit,amount,_,credit in actual["physical"]:
            require(type(amount) is str and type(credit) is bool and unit in ("CNY","USD"),
                    "wrong units")
            sums[unit] += Decimal(amount)
            counts["credits" if credit else "debits"] += 1
        counts["movements"] += len(actual["physical"])
        counts["withdrawals"] += 1
    require(counts["cases"]==counts["posted"]+counts["withheld"]==limits["positions"]
            and counts["eligible"]==limits["opportunities"]+limits["baseline"]
            and counts["eligible_rows"]==limits["movements"], "wrong denominators")
    exact = not any(counts[k] for k in ("missed","unsupported","wrong_column","prior_error",
                                        "wrong_totals","wrong_movements","wrong_adoption","wrong_disposition"))
    roles_ok = (roles==dict(column_8=1,descending=1) if practice else
                roles==dict(column_3=2,column_8=2,ascending=2,descending=2))
    passed = (exact and roles_ok and counts["retained"]==counts["prior_correct"]==limits["baseline"]
              and counts["additional"]==limits["opportunities"] and counts["withheld"]==limits["holds"]
              and counts["movements"]==limits["movements"] and counts["posted"]==counts["correct"])
    return dict(schema=PROFILE+"/aggregate",population=limits,observations=digest(binary(marker)),
                passed=passed,counts=counts,additional=roles,final_empty=len(rows["empty"]),
                gross_by_currency={k:format(v,".2f") for k,v in sums.items()},
                model_write_credit=0,**FLAGS)
