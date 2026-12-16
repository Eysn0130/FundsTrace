"""The pending census counts what the clocks leave open, and the counted range, on synthetic books."""
import importlib.util
from decimal import Decimal
from pathlib import Path

from test_cross_source_support import register
from test_mirror_second_review import A, B, book, row

_spec = importlib.util.spec_from_file_location(
    "mirror_pending_census", Path(__file__).resolve().parents[1] / "scripts" / "mirror_pending_census.py")
census = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(census)


def test_two_unnumbered_transfers_at_one_time_have_two_assignments_and_an_exact_range(client, make_case):
    cid = make_case("SYN census open pairs")
    register(client, cid, book("a.csv", [row("10:00:00", A, B, "借", 100), row("10:00:00", A, B, "借", 100)]))
    register(client, cid, book("b.csv", [row("10:00:30", B, A, "贷", 100), row("10:00:30", B, A, "贷", 100)]))
    [group] = census.census(cid)
    assert (group["payers"], group["payees"], group["assignments"]) == (2, 2, 2)
    out = census.report([group], amounts=True)
    assert out["assignments"] == {"2–10": 1}
    assert out["counted_total_range"] == {"CNY": ["200.00", "400.00"]}


def test_unequal_counts_are_their_own_class(client, make_case):
    cid = make_case("SYN census unequal")
    register(client, cid, book("a.csv", [row("10:00:00", A, B, "借", 100), row("10:00:00", A, B, "借", 100)]))
    register(client, cid, book("b.csv", [row("10:00:30", B, A, "贷", 100)]))
    [group] = census.census(cid)
    assert (group["class"], group["assignments"]) == ("条数不等", 2)
    assert Decimal(census.report([group], amounts=True)["counted_total_range"]["CNY"][0]) == Decimal("200")


def test_assignments_follow_the_clocks():
    meet = lambda a, b: abs(a - b) <= 1  # noqa: E731
    assert census.assignments([0, 1, 2], [0, 1, 2], meet) == 3  # path graph 0-1-2 on both sides
    assert census.assignments([0, 5], [0, 1], meet) == 0
    assert census.assignments(list(range(21)), list(range(21)), meet) is None
