"""Which tool runs of a card the reviewer really read: the host's transcript matched against the runs."""
from app.services import official_review_wire as wire
from app.services.decisions import card_queue


def _call(tool, digest=None, **summary):
    return {"tool": tool, "result_sha256": digest, "summary": summary}


def test_plain_runs_match_the_transcript_in_order():
    reads = [("compare_cells", "a", ((1, 2),)), ("same_time", "b", ())]
    calls = [_call("compare_cells", "a", rows=1), _call("same_time", "b"), _call(wire.SUBMIT, "s", accepted=True)]

    assert card_queue._delivered(calls, reads) == reads
    # Another result under the same tool, a run the transcript lacks, or a call that never ran: no match.
    assert card_queue._delivered([_call("compare_cells", "x"), calls[1]], reads) is None
    assert card_queue._delivered(calls[:1], reads) is None
    assert card_queue._delivered([*calls[:2], _call("same_time", "c")], reads) is None


def test_calls_answered_with_the_gates_own_line_bring_no_evidence():
    # Refused, repeated and unavailable calls never ran to a result; a withheld one ran and was not delivered.
    reads = [("compare_cells", "a", ((1, 2),)), ("same_amount_rivals", "big", ((1, 3),)), ("same_time", "b", ())]
    calls = [_call("case_db_query", "line", unavailable=True, code="busy"),
             _call("compare_cells", "line", refused=True),
             _call("compare_cells", "a"),
             _call("compare_cells", "line", repeated=True, of=3),
             _call("same_amount_rivals", "line", withheld=True, withheld_bytes=9000),
             _call("same_time", "b")]

    assert card_queue._delivered(calls, reads) == [reads[0], reads[2]]


def test_a_mark_that_is_not_exactly_true_is_no_mark():
    # A tool's own summary may use these words for its numbers: only the gate's `True` marks its own lines.
    reads = [("compare_cells", "a", ())]
    assert card_queue._delivered([_call("compare_cells", "a", refused=0, repeated=2)], reads) == reads
