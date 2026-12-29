"""An answer about a same pair can be taken back: the two records read as if it had never been given."""

import random

import pytest

from app import mirror_pairs
from app.services.decisions import pair_group
from test_mirror_mutual import _rules
from test_mirror_pending_groups import decide
from test_mirror_recheck_fixes import track_all
from test_mirror_same_number import AFTER, BEFORE, GOT, PAID, SPENT, _case
from test_mirror_unnamed_pending import SECOND_LATER, _blank, _flows, _groups
from test_product_card_queue import _settled, local
from test_trace_review import review

__all__ = ["local"]


def _answered(client, cid):
    [group] = [group for group in review(client, cid, _flows(cid)[0])["mirror_groups"] if group["verdict"]]
    return group


@pytest.mark.parametrize("answer", ["same", "separate"])
def test_an_answer_taken_back_leaves_the_question_and_the_counts_as_before(client, make_case, answer):
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [_blank(GOT, **SECOND_LATER), SPENT])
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
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [_blank(GOT, **SECOND_LATER), SPENT])
    pair = _flows(cid)
    assert not mirror_pairs.reopened(cid, [pair])
    [group] = track_all(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert decide(client, cid, _answered(client, cid), "open").status_code == 200
    assert mirror_pairs.reopened(cid, [pair]) and _groups(cid) == [pair]
    runtime = local()
    review(client, cid, pair[0])
    assert _settled(client, cid, "pair")["reason"] == "pair_reopened" and not runtime.seen


def _history(monkeypatch, decisions, kept):
    """The answers read without a database: every record present, ``kept`` the record kept for each print."""
    rows = {flow_id: {"shaped": True} for item in decisions.values() for flow_id in item["sides"]}

    class Classes:
        def __init__(self, case_id):
            self.kept = kept

        def rep(self, flow_id):
            return kept.get(flow_id, flow_id)

        def of(self, flow_id):
            return [self.rep(flow_id), *(copy for copy, rep in kept.items() if rep == self.rep(flow_id))]

    monkeypatch.setattr(mirror_pairs, "_present", lambda case_id, ids: {i: rows.get(i, {"shaped": True}) for i in ids})
    monkeypatch.setattr(mirror_pairs, "_decisions", lambda case_id, absent=False: decisions)
    monkeypatch.setattr(mirror_pairs, "_Classes", Classes)

    def shown(which=None):
        chosen = {key: item for key, item in decisions.items() if which is None or key in which}
        facts = mirror_pairs.pair_facts("", chosen, rows)
        return {pair: fact[0] for pair, fact in
                mirror_pairs._onto_representatives("", facts, dict(rows), chosen, Classes(""))[0].items()}
    return shown


def _open(decisions, named):
    """What ``decide`` writes for an answer taken back."""
    opens, again = mirror_pairs._taken_back("", named, {flow_id: "payer" if flow_id < 10 else "payee" for flow_id in named})
    added = [("open", sides, key) for sides, key in opens]
    added += [(fact[0], {flow_id: sides[flow_id] for flow_id in pair}, fact[1]) for pair, fact, sides in again]
    for verdict, sides, key in added:
        decisions[f"d{len(decisions)}"] = {"seq": len(decisions), "verdict": verdict, "actor": "user", "sides": sides,
                                           "supersedes": key}
    return opens


def test_only_the_answer_taken_back_goes_whatever_was_answered_before(monkeypatch):
    """Payments printed twice, answers on either print, one answer over several records: taking one back leaves that
    pair unanswered and every other pair as it was, here and from the decisions a package carries."""
    draw, seen = random.Random(20261225), 0
    for _ in range(3000):
        kept = {payer: payer - 1 for payer in (2, 4) if draw.random() < 0.6} | (
            {12: 11} if draw.random() < 0.6 else {})
        decisions = {}
        for number in range(draw.randint(1, 6)):
            payers, payees = draw.sample([1, 2, 3, 4], draw.choice([1, 1, 2, 3])), draw.sample([11, 12, 13], draw.choice([1, 1, 2]))
            same = draw.random() < 0.5
            if same:
                payers, payees = payers[:1], payees[:1]
            decisions[f"d{number}"] = {"seq": number, "verdict": "same" if same else "separate", "actor": "user",
                                       "sides": {**dict.fromkeys(payers, "payer"), **dict.fromkeys(payees, "payee")}}
        shown = _history(monkeypatch, decisions, kept)
        before = shown()
        if not before:
            continue
        pair = draw.choice(sorted(before, key=sorted))
        carried = lambda: shown({key for _, key in mirror_pairs._standing_facts("")[0].values()})
        whole = carried() == before
        assert _open(decisions, sorted(pair))
        after = shown()
        assert after == {other: verdict for other, verdict in before.items() if other != pair}
        assert pair not in carried() and (carried() == after or not whole)
        # Each answer that stands has one decision, and none that was replaced is read for it.
        replaced = {item.get("supersedes") for item in decisions.values()}
        assert not replaced & {key for _, key in mirror_pairs._standing_facts("")[0].values()}
        assert mirror_pairs.reopened("", [pair]) == {pair} and not _open(decisions, sorted(pair))
        seen += 1
    assert seen > 2500


def test_an_answer_on_a_print_goes_with_the_answer_on_the_payment(client, make_case):
    from test_cross_source_support import register
    from test_same_side_mirror_b2 import PAYEE, PAYER
    from test_same_side_pending import _decide, _flow_of
    cid = make_case("Synthetic answer on either print")
    register(client, cid, PAYER)
    register(client, cid, PAYEE)
    first, second, receipt = (int(_flow_of(client, cid, place)) for place in
                              (("payer.csv", 2), ("payer.csv", 3), ("payee.csv", 2)))
    [group] = mirror_pairs.groups_for_rows(cid, [receipt])
    assert decide(client, cid, group, "separate").status_code == 200
    # Taken back for one print alone: the other print's answer stands by itself.
    group = next(group for group in mirror_pairs.fact_groups(cid, [first]) if str(first) in map(str, group["member_ids"]))
    assert decide(client, cid, group, "open").status_code == 200
    assert set(mirror_pairs._standing_facts(cid)[0]) == {frozenset((second, receipt))}
    # Judged one payment, whichever print is kept: the answer on either goes.
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    [group] = mirror_pairs.fact_groups(cid, [receipt])
    assert decide(client, cid, group, "open").status_code == 200
    assert mirror_pairs._standing_facts(cid)[0] == {} and mirror_pairs.valid_decision_ids(cid) == []
    assert mirror_pairs.reopened(cid, [(first, receipt), (second, receipt)]) == {
        frozenset((first, receipt)), frozenset((second, receipt))}


def test_a_package_does_not_bring_back_a_part_taken_back(client, make_case):
    from test_cross_source_support import register
    from test_mirror_pending_groups import export_import
    from test_same_side_mirror_b2 import PAYEE, PAYER
    from test_same_side_pending import _flow_of
    cid = make_case("Synthetic part taken back")
    register(client, cid, PAYER)
    register(client, cid, PAYEE)
    first, receipt = (int(_flow_of(client, cid, place)) for place in (("payer.csv", 2), ("payee.csv", 2)))
    [group] = mirror_pairs.groups_for_rows(cid, [receipt])
    assert decide(client, cid, group, "separate").status_code == 200
    assert len(mirror_pairs._standing_facts(cid)[0]) == 2
    [group] = mirror_pairs.fact_groups(cid, [first])
    assert decide(client, cid, group, "open").status_code == 200
    assert len(mirror_pairs._standing_facts(cid)[0]) == 1
    _, restored = export_import(client, cid)
    assert len(mirror_pairs._standing_facts(restored)[0]) == 1
