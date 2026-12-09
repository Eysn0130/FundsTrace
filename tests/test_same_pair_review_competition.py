"""A review answers a folded two-ledger pair by the rule only when no record competes with it (review of
42f79ac, 2026-12-09). A competitor is a record of the same ends, amount and currency on either ledger,
other than the pair's two, inside the window of the rule that folded the pair (120 seconds, the same day,
three days; a record written with its date only competes on its day). Both ends of a pair, the native pair
review and the source-row comparison read one function (mirror_pairs.rule_conclusions). The canvas keeps
the rule's fold either way; counts and money are those of the rule.
"""
import pytest

from test_cross_source_support import register
from test_ledger_mirror_pairs import track_all

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"


def _book(name, *rows):
    return name, (HEAD + "".join(row + "\n" for row in rows)).encode()


def _pay(stamp, balance, serial):
    return f"{stamp},SYN-A-0001,合成甲,SYN-B-0002,合成乙,借,20.00,{balance},{serial}"


def _receive(stamp, balance, serial):
    return f"{stamp},SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,{balance},{serial}"


def _answers(client, monkeypatch, case, uploads):
    """{flow: (native pair answer reason, compare status with the folded peer)} for every folded record."""
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    from app import db
    track_all(client, case)
    folded = {int(row["flow_id"]): int(row["peer_id"]) for row in db.q_raw(
        "select flow_id,peer_id from mirror_pairs where case_id=? and flow_id<>peer_id", [int(case)])}
    rows = {}
    for upload in uploads:
        for item in upload["rows"].values():
            if item.get("flow_id"):
                rows[int(item["flow_id"])] = (upload["source_id"], item)
    answers = {}
    for flow, peer in folded.items():
        context = client.get(f"/api/context/{flow}", params={"case_id": case, "review": "true"}).raise_for_status().json()
        native = client.post(f"/api/v1/cases/{case}/review-model-trial", json={
            "kind": "pair", "anchor_id": str(flow), "canvas_id": "0",
            "review_token": context["review"]["token"]}).raise_for_status().json()
        answers[flow] = native["reason"]
    return folded, answers


def test_a_monthly_payment_of_the_same_money_is_no_competitor(client, make_case, monkeypatch):
    """A pays B 20.00 on 2 March and on 2 April at 08:00:09; B books each 30 seconds later. Each pair is the
    other's only record within 120 seconds; a month apart is outside every rule's window. Both pairs fold
    and every end answers by the rule (42f79ac: every end asked the models)."""
    case = make_case("Synthetic monthly payments")
    uploads = [register(client, case, _book("a.csv", _pay("2041-03-02 08:00:09", "100.00", "SYN-A1"),
                                                     _pay("2041-04-02 08:00:09", "80.00", "SYN-A2"))),
               register(client, case, _book("b.csv", _receive("2041-03-02 08:00:39", "120.00", "SYN-B1"),
                                                     _receive("2041-04-02 08:00:39", "140.00", "SYN-B2")))]
    folded, answers = _answers(client, monkeypatch, case, uploads)
    assert len(folded) == 4
    assert set(answers.values()) == {"two_ledger_rule_same"}


def test_one_payment_and_two_receipts_answer_alike_from_both_ends(client, make_case, monkeypatch):
    """A pays 20.00 at 08:00:09; B books 20.00 from A at 08:00:39 and at 08:00:49. The 120-second rule folds
    the payment with the nearer receipt (the canvas, as on main); the later receipt competes inside 120
    seconds, so neither end of that pair answers by the rule (42f79ac: A's end asked, B's end the rule)."""
    case = make_case("Synthetic one payment two receipts")
    uploads = [register(client, case, _book("a.csv", _pay("2041-03-02 08:00:09", "100.00", "SYN-A1"))),
               register(client, case, _book("b.csv", _receive("2041-03-02 08:00:39", "120.00", "SYN-B1"),
                                                     _receive("2041-03-02 08:00:49", "140.00", "SYN-B2")))]
    folded, answers = _answers(client, monkeypatch, case, uploads)
    assert len(folded) == 2
    assert all(reason != "two_ledger_rule_same" for reason in answers.values()), answers
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    assert (stats["funds"]["count"]["upper"], stats["amount_totals"][0]["amount"]) == (2, "40.00")
