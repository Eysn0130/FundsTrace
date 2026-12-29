"""A committed range with no open party can be final without drawing any debit."""
import pytest

from . import open_scores
from .test_open_scores import small_window


def shared_cents():
    source, label, row = small_window()
    row.update(status="pending", actor="rule", kind="range", selected=[], tracked=["0"],
               row_ids=["1", "2", "3"], trace_pending=False, revalidated=True, settled_range=True,
               allocations=[{"flow_id": str(i), "source_row": i+3, "lower": "0.00", "upper": "0.01"}
                            for i in (1, 2, 3)])
    row["proof"].update(basis="balance_range", lower="0.02", upper="0.02")
    return source, label, row


def test_an_exact_group_can_be_the_final_interval_without_a_unique_debit_assignment():
    source, label, row = shared_cents()
    assert open_scores.interval(source, label, row) == "complete"


@pytest.mark.parametrize("change", [
    "open_party", "still_queued", "draft", "lost_debit", "repeated_row", "wrong_id", "no_review",
    "wrong_minimum", "wrong_joint", "premature_draw", "pretend_certain", "substitute_destination",
])
def test_a_pending_status_alone_is_not_a_verified_answer(change):
    source, label, row = shared_cents()
    if change == "open_party":
        row["settled_range"] = False
    elif change == "still_queued":
        row["trace_pending"] = True
    elif change == "draft":
        row["revalidated"] = False
    elif change == "lost_debit":
        row["allocations"].pop()
    elif change == "repeated_row":
        row["allocations"][1]["source_row"] = 4
    elif change == "wrong_id":
        row["row_ids"].reverse()
    elif change == "no_review":
        row["actor"] = None
    elif change == "wrong_minimum":
        row["allocations"][0]["lower"] = "0.01"
    elif change == "wrong_joint":
        row["proof"]["lower"] = "0.00"
    elif change == "premature_draw":
        row["selected"].append(source.manifest[1])
        row["tracked"].append("1")
    elif change == "pretend_certain":
        row["proof"]["grade"] = "balance_proven"
    else:
        row["allocations"][2]["flow_id"] = "1"
    with pytest.raises(ValueError):
        open_scores.interval(source, label, row)
