"""A direction answered on one source can affect only another print of that posting."""
import pytest

from test_cross_source_support import register
from test_row_direction_answer import HEAD, line, settle, state, table


def _row(stamp, flag):
    return line(2, flag, "50.00").replace("2026-03-02 10:00:00", stamp)


@pytest.mark.parametrize("answered,other,same", [
    ("2026-03-02T10:00:00Z", "2026-03-02T10:00:00+08:00", False),
    ("2026-03-02T10:00:00Z", "2026-03-02 10:00:00", False),
    ("2026-03-02 10:00:00", "2026-03-02T10:00:00Z", False),
    ("2026-03-02T10:00:00+08:00", "2026-03-02T02:00:00Z", True),
    ("2026-03-02 10:00:00", "2026-03-02 10:00:00", True),
    ("2026-03-02T10:00:00.123456+08:00", "2026-03-02T02:00:00.123456Z", True),
    ("2026-03-02T10:00:00.123456+08:00", "2026-03-02T02:00:00.123457Z", False),
])
def test_a_direction_answer_applies_only_to_the_same_moment(client, database, make_case, answered, other, same):
    case = int(make_case("SYN clock of the row direction"))
    register(client, case, ("decision.csv", table(_row(answered, ""))))
    settle(client, database, case, "out")
    journal = register(client, case, ("receipt.csv", "\n".join((
        HEAD, _row(other, "进"), line(8, "出", "9.13"), "")).encode()))
    movements = [out for out, amount in state(client, database, case)[0] if amount == "50.00"]
    record = journal["rows"][2]
    assert (movements, record["reason_code"]) == (
        ([True], "direction_answered_elsewhere") if same else ([False, True], "transaction_valid"))


@pytest.mark.parametrize("answered,other,same", [
    ("2026-03-02T10:00:00Z", "2026-03-02T10:00:00+08:00", False),
    ("2026-03-02 10:00:00", "2026-03-02T10:00:00Z", False),
    ("2026-03-02T10:00:00+08:00", "2026-03-02T02:00:00Z", True),
    ("2026-03-02T00:00:00+08:00", "2026-03-01T16:00:00Z", True),
    ("2026-03-02 10:00:00", "2026-03-02 10:00:00", True),
    ("2026-03-02T10:00:00.123456+08:00", "2026-03-02T02:00:00.123456Z", True),
    ("2026-03-02T10:00:00.123456+08:00", "2026-03-02T02:00:00.123457Z", False),
])
def test_an_existing_unnumbered_print_blocks_only_a_conflicting_answer_on_that_moment(
        client, database, make_case, answered, other, same):
    from test_row_direction_answer import _one_answer

    case = int(make_case("SYN clock before the answer"))
    register(client, case, ("decision.csv", table(_row(answered, "").replace("SYN2", ""))))
    register(client, case, ("receipt.csv", "\n".join((
        HEAD, _row(other, "进").replace("SYN2", ""), line(8, "出", "9.13"), "")).encode()))
    result = _one_answer(client, database, case, "decision.csv", 3, "out")
    movements = [out for out, amount in state(client, database, case)[0] if amount == "50.00"]
    assert (result["stage"], result["error_code"], movements) == (
        ("error", "row_direction_shared", [False]) if same else ("done", None, [False, True]))
