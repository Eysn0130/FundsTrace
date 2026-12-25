"""An answer about a same pair can be taken back: the two records read as if it had never been given."""

import pytest

from app import mirror_pairs
from app.services.decisions import pair_group
from test_mirror_mutual import _rules
from test_mirror_pending_groups import decide
from test_mirror_recheck_fixes import track_all
from test_mirror_same_number import AFTER, BEFORE, GOT, PAID, SPENT, _case
from test_mirror_unnamed_pending import _blank, _flows, _groups
from test_product_card_queue import _settled, local
from test_trace_review import review

__all__ = ["local"]


def _answered(client, cid):
    [group] = [group for group in review(client, cid, _flows(cid)[0])["mirror_groups"] if group["verdict"]]
    return group


@pytest.mark.parametrize("answer", ["same", "separate"])
def test_an_answer_taken_back_leaves_the_question_and_the_counts_as_before(client, make_case, answer):
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [_blank(GOT), SPENT])
    stats = lambda: client.get(f"/api/v1/cases/{cid}/stats").json()
    before, [group] = stats()["funds"], track_all(client, cid)["mirror_pending"]
    assert decide(client, cid, group, answer).status_code == 200
    assert not track_all(client, cid)["mirror_pending"]
    taken = decide(client, cid, _answered(client, cid), "open")
    assert taken.status_code == 200 and taken.json()["verdict"] == "open"
    [again] = track_all(client, cid)["mirror_pending"]
    assert again["group_key"] == group["group_key"] and stats()["funds"] == before
    refused = decide(client, cid, group, "open")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "mirror_pair_not_judged")
    # The next answer holds, and nothing taken back is carried in a package.
    assert decide(client, cid, again, "same").status_code == 200
    assert len(mirror_pairs.valid_decision_ids(cid)) == 1


def test_a_rule_s_fold_is_not_an_answer_to_take_back(client, make_case):
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [GOT, SPENT])
    assert _rules(cid) == ["serial"]
    group = _answered(client, cid)
    assert decide(client, cid, group, "open").json()["error"]["code"] == "mirror_pair_not_judged"
    # Told apart and taken back: the rule folds the pair again.
    assert decide(client, cid, group, "separate").status_code == 200 and _rules(cid) == []
    assert decide(client, cid, _answered(client, cid), "open").status_code == 200 and _rules(cid) == ["serial"]


def test_no_model_answers_a_pair_the_user_took_back(client, make_case, local, monkeypatch):
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [_blank(GOT), SPENT])
    pair = _flows(cid)
    assert not mirror_pairs.reopened(cid, set(pair))
    [group] = track_all(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert decide(client, cid, _answered(client, cid), "open").status_code == 200
    assert mirror_pairs.reopened(cid, set(pair)) and _groups(cid) == [pair]
    runtime = local()
    review(client, cid, pair[0])
    assert _settled(client, cid, "pair")["reason"] == "pair_reopened" and not runtime.seen
