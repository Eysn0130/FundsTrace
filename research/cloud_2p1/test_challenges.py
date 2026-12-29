from dataclasses import replace
from itertools import product

from . import challenges, examples, joint, mapping, oracle, pairing, tracing, windows


def test_different_owners_or_currencies_must_not_share_a_balance_chain():
    first, second = examples.A, examples.B
    # Distinguish both keys independently. Leading zeroes belong to the account.
    for owner, coin in (("000071", "USD"), ("000072", "CNY"), ("0000071", "CNY")):
        changed = [(*row[:4], owner, coin, row[6]) for row in second]
        source = examples.Statement(examples.HEADER, tuple(item for pair in zip(first, changed) for item in pair))
        assert mapping.baseline(source) is None
        proposal = mapping.verify(source)
        assert proposal["choice"] == "direction" and proposal["rows"] == list(range(2, 8))
        assert len(proposal["books"]) == 2
        assert not mapping.verify(source.edit(7, 3, "贷"))["choice"]
        assert not mapping.verify(source.edit(7, 6, ""))["choice"]
    collapsed = tuple((*row[:4], "000071", "CNY", row[6]) for row in examples.MIX.rows)
    assert not mapping.verify(replace(examples.MIX, rows=collapsed))["choice"]


def test_group_extremes_require_distinct_feasible_witnesses():
    for opening, credit, a, b in product(range(6), range(1, 7), range(1, 7), range(1, 7)):
        possible = oracle.feasible(opening, credit, [a, b])
        amounts = (credit, a, b)
        prefix = opening + credit
        posts = (prefix, prefix-a, prefix-a-b)
        rows = tuple(replace(item, amount=value, post=after)
                     for item, value, after in zip(windows.BASE.rows, amounts, posts, strict=True))
        window = replace(windows.BASE, opening=opening, rows=rows)
        result = joint.bound(window, tracing.trace(window))
        if not possible:
            assert result is None
            continue
        totals = {sum(values) for values in possible}
        assert result["cents"] == [min(totals), max(totals)]
        for total, pieces in zip(result["cents"], result["witnesses"], strict=True):
            assert tuple(pieces) in possible and sum(pieces) == total


def test_issuer_rivals_are_identified_by_original_row_and_column():
    tasks, key = challenges.issuer_deck()
    answer = {k: pairing.check(value) for k, value in tasks.items()}
    assert len(tasks) == 32 and len(key) == 32
    for handle, expected in key.items():
        result = answer[handle]
        assert len(result["scope"]) == 3
        if expected is None:
            assert result["pairs"] == [] and not result.get("exclusions")
        else:
            assert result["pairs"] == [expected["positions"]]
            assert pairing.project(tasks[handle], result["pairs"]) == expected["totals"]
            member, row = expected["excluded"]
            assert result["exclusions"] == [dict(member=member, row=row, column=12,
                                                 basis="distinct_issuer_event")]


def test_every_three_outflow_control_including_absent_rivals():
    tasks, key = challenges.window_deck()
    answer = {k: tracing.trace(value) for k, value in tasks.items()}
    assert len(tasks) == len(key) == 32
    for handle, expected in key.items():
        result, window = answer[handle], tasks[handle]
        if expected is None:
            assert result == {"draw": [], "status": "coverage", "shares": None}
            continue
        assert result["shares"] == expected["shares"] and result["draw"] == expected["draw"]
        assert result["targets"] == list(window.manifest[1:])
        assert joint.bound(window, result)["cents"] == expected["joint"]


def test_full_coverage_still_cannot_disclose_a_protected_identity():
    from .coverage import run
    observed = run()
    for name, item in observed.items():
        left, right = item["intact"], item["changed"]
        assert left["sample"] == right["sample"]
        assert (left["complete"] == right["complete"]) == (name == "protected_owner")
        assert left["candidate"] == "direction" and right["candidate"] is None


def test_not_even_individually_achievable_upper_bounds_can_be_added():
    rows = tuple(replace(row, amount=3, post=balance)
                 for row, balance in zip(windows.BASE.rows, [6, 3, 0], strict=True))
    case = replace(windows.BASE, opening=3, rows=rows)
    result = tracing.trace(case)
    assert [s[2] for s in result["shares"]] == [3, 3]
    assert joint.bound(case, result)["cents"] == [3, 3]
    assert (3, 3) not in oracle.feasible(3, 3, (3, 3))
