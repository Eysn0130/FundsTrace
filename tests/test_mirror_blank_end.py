"""A payment and a receipt of one second and amount under one serial are one transfer although a book leaves the other end blank (v54).

A pays B 43 at 10:00:00 under one number that nothing else bears; at least one of the two rows writes no other account.
"""
import pytest

from app import db, mirror_pairs
from test_cross_source_support import register
from test_mirror_mutual import A, B, NAMES, OTHER, _rules
from test_mirror_pending_groups import decide
from test_mirror_recheck_fixes import track_all
from test_mirror_same_number import AFTER, BEFORE, GOT, HEAD, PAID, SPENT, _case, _row
from test_mirror_second_review import book
from test_mirror_unnamed_pending import _blank, _flows, _groups

ANOTHER = "合成别人"


def _unheld(row):
    """The row of a book that writes no holder."""
    return [*row[:2], "", *row[3:]]


def _numbered(number, *rows):
    return [[*row[:9], number, *row[10:]] for row in rows]


@pytest.mark.parametrize("ours,theirs", [
    ([BEFORE, _blank(PAID), AFTER], [GOT, SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT), SPENT]),
    ([BEFORE, _blank(PAID), AFTER], [_blank(GOT), SPENT]),
    # The name each writes is the other book's holder.
    ([BEFORE, _blank(PAID, NAMES[B]), AFTER], [_blank(GOT, NAMES[A]), SPENT]),
    # Who holds the books is not written, and nobody is named.
    ([_unheld(BEFORE), _unheld(_blank(PAID))], [_unheld(_blank(GOT)), _unheld(SPENT)]),
])
def test_one_number_and_second_fold_the_pair(client, make_case, ours, theirs):
    cid = _case(client, make_case, ours, theirs)
    assert _rules(cid) == ["serial"] and _groups(cid) == []
    graph = track_all(client, cid)
    [edge] = [edge for edge in graph["edges"] if (edge["source"], edge["target"]) == (A, B)]
    assert (edge["cnt"], edge["total"]) == (1, "43.00") and not graph["mirror_pending"]
    pair = _flows(cid)
    told = mirror_pairs.rule_pairs(cid, pair)
    assert all("有一行没写对方账号" in told[flow_id]["statement"] for flow_id in pair)


@pytest.mark.parametrize("ours,theirs,asked", [
    ([BEFORE, _blank(PAID), AFTER], [_blank(GOT, _0="2041-03-15 10:00:01"), SPENT], True),
    # Somebody else is named; or somebody, beside a book whose holder nothing says.
    ([BEFORE, _blank(PAID, ANOTHER), AFTER], [_blank(GOT), SPENT], True),
    ([BEFORE, _blank(PAID, NAMES[B]), AFTER], [_unheld(_blank(GOT)), _unheld(SPENT)], True),
    # A number of the other end that cannot be read whole.
    ([BEFORE, _blank(PAID, _3="6222****0002"), AFTER], [_blank(GOT), SPENT], None),
    # A short code, a word, zeros.
    (_numbered("Z5", BEFORE, _blank(PAID), AFTER), _numbered("Z5", _blank(GOT), SPENT), None),
    ([BEFORE, *_numbered("Z5", _blank(PAID)), AFTER], [*_numbered("Z5", _blank(GOT)), SPENT], None),
    ([BEFORE, *_numbered("网银转账", _blank(PAID)), AFTER], [*_numbered("网银转账", _blank(GOT)), SPENT], None),
    ([BEFORE, *_numbered("00000000", _blank(PAID)), AFTER], [*_numbered("00000000", _blank(GOT)), SPENT], None),
    # The number only writes the time.
    ([BEFORE, *_numbered("20410315100000", _blank(PAID)), AFTER], [*_numbered("20410315100000", _blank(GOT)), SPENT], True),
    # The number stands on a third row, whatever it moves.
    ([BEFORE, _blank(PAID), _row(A, OTHER, -1, amount="1.00", balance="956.00")], [_blank(GOT), SPENT], None),
    # A's book lacks a row there: 43 more went out.
    ([BEFORE, _blank(PAID, _7="914.00"), _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "907.00", "SYN-Z006")],
     [_blank(GOT), SPENT], True),
])
def test_anything_less_folds_nothing(client, make_case, ours, theirs, asked):
    cid = _case(client, make_case, ours, theirs)
    assert _rules(cid) == []
    if asked is not None:
        assert (_groups(cid) == [_flows(cid)]) is asked


def test_a_third_row_of_the_number_takes_the_fold_back(client, make_case):
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [_blank(GOT), SPENT])
    pair = _flows(cid)
    assert _rules(cid) == ["serial"]
    register(client, cid, book("late.csv", [_row(OTHER, A, 1, account="")], head=HEAD))
    assert _rules(cid) == [] and set(pair) < {flow_id for group in _groups(cid) for flow_id in group}
    assert db.q_raw("select 1 from mirror_card_ends where case_id=?", [cid]) == []


def test_the_user_may_answer_two(client, make_case):
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [_blank(GOT), SPENT])
    [group] = mirror_pairs.fact_groups(cid, _flows(cid)) or mirror_pairs.rule_groups(cid, _flows(cid))
    assert decide(client, cid, group, "separate").status_code == 200
    assert _rules(cid) == []
