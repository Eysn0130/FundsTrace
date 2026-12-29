"""Open differential checks for the independent event generator."""
from collections import Counter
from random import Random

from ..engine import require
from ..fresh import binary
from . import flag_guard, flag_inputs


def check():
    results = Counter()
    for seed in range(12):
        for scenario in flag_inputs.SCENARIOS:
            text, expected = flag_inputs.render(Random(seed*31+17), scenario)
            checked = flag_guard.inspect(text.encode())
            require(checked.reason == expected["reason"] and checked.column == expected.get("column"),
                    "different public disposition")
            if expected["adopted"]:
                rows = flag_guard.read(text.encode())
                require(len(rows) == len(expected["physical"]), "public population")
                for actual, expected_row in zip(rows, expected["physical"], strict=True):
                    _, unit, amount, balance, incoming = expected_row
                    require((unit, amount, balance) == (actual[5], actual[1], actual[3])
                            and actual[checked.column-1] == ("贷" if incoming else "借"), "public movement")
            results[checked.reason] += 1
    require(results == {"eligible": 24, "neither_closes": 24, "both_close": 12, "time": 12,
                        "missing_flag": 12, "book": 12}, "wrong differential counts")
    return dict(public=dict(results), independent_trial=False, financial_credit=0)


def crossed():
    passed = 0
    for seed in range(12):
        for scenario in sorted(set(flag_inputs.STUDY)-set(flag_inputs.SCENARIOS)):
            text, expected = flag_inputs.render(Random(seed*31+17), scenario)
            result = flag_guard.inspect(text.encode())
            require(result.reason == "eligible" and result.column == expected["column"],
                    "order used as a direction")
            passed += 1
    require(passed == 24, "missing cross-order tests")
    return passed


if __name__ == "__main__":
    print(binary(dict(**check(), additional_order_controls=crossed())).decode(), end="")
