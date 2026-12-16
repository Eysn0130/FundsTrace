"""P0-M: a window whose two ledgers hold unequal counts of one transfer is not folded by a rule.

The 120-second and same-day rules fold a pair of records, one from the payer's own ledger and one from the
payee's, of the same ends, amount and currency inside the rule's window. Where the two ledgers hold equal
counts, matching scoped clearing references prove the pairs. A matching local serial alone leaves the
excerpts open. Where the counts differ (one ledger lacks a row, or holds one more) the rule cannot tell
which record has no counterpart: the least gap is no evidence. None of that window folds by rule; each
record counts on its own and the set waits for judgment with a yellow dot. Worked from the rows (A pays B
20.00; SYN-A-0001 is A's own ledger, SYN-B-0002 B's):

- one_one: A 08:00:09, B 08:00:39. One each: 1 payment, 20.00, no dot.
- two_two: A 08:00:09 and 08:00:12, B 08:00:11 and 08:00:14. Two each: 2 payments, 40.00, no dot.
- one_two: A 08:00:09, B 08:00:11 and 08:00:15. 1 against 2: 3 records, 60.00, one dot (before: the payment
  folded with the nearer receipt, 2 payments, 40.00, no dot).
- two_one: A 08:00:09 and 08:00:14, B 08:00:11. 2 against 1: 3 records, 60.00, one dot (before: the
  receipt folded with the nearer payment, 2 payments, 40.00).
- same_time: A pays twice at 08:00:09 (balances 100.00, 80.00), B books once at 08:00:09. The time cannot
  order them: 3 records, 60.00, one dot (the tie already kept the least-gap matching from folding).
- monthly: A 2 March and 2 April 08:00:09, B each 30 seconds later. Two windows of one each: 2 payments,
  40.00, no dot.

Carriers: each ledger alone, both in one ZIP or both in a directory, in either import order.
"""
import pytest

from mirror_order_evidence import clearing_file
from test_cross_source_support import register
from test_folder_evidence import complete as folder_complete, preview as folder_preview
from test_ledger_mirror_pairs import listing, track_all

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"


def _pay(stamp, balance, serial):
    return f"{stamp},SYN-A-0001,合成甲,SYN-B-0002,合成乙,借,20.00,{balance},{serial}"


def _receive(stamp, balance, serial):
    return f"{stamp},SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,{balance},{serial}"


def _books(pays, receipts):
    a = ("a.csv", (HEAD + "".join(_pay(stamp, balance, f"SYN-W2-{index}") + "\n"
                                  for index, (stamp, balance) in enumerate(pays))).encode())
    b = ("b.csv", (HEAD + "".join(_receive(stamp, balance, f"SYN-W2-{index}") + "\n"
                                  for index, (stamp, balance) in enumerate(receipts))).encode())
    return a, b


DAY = "2041-03-02 "
SCENES = {
    "one_one": (_books([(DAY + "08:00:09", "100.00")], [(DAY + "08:00:39", "120.00")]), (1, "20.00", 0)),
    "two_two": (_books([(DAY + "08:00:09", "100.00"), (DAY + "08:00:12", "80.00")],
                       [(DAY + "08:00:11", "120.00"), (DAY + "08:00:14", "140.00")]), (2, "40.00", 0)),
    "one_two": (_books([(DAY + "08:00:09", "100.00")],
                       [(DAY + "08:00:11", "120.00"), (DAY + "08:00:15", "140.00")]), (3, "60.00", 1)),
    "two_one": (_books([(DAY + "08:00:09", "100.00"), (DAY + "08:00:14", "80.00")],
                       [(DAY + "08:00:11", "120.00")]), (3, "60.00", 1)),
    "same_time": (_books([(DAY + "08:00:09", "100.00"), (DAY + "08:00:09", "80.00")],
                         [(DAY + "08:00:09", "120.00")]), (3, "60.00", 1)),
    "monthly": (_books([("2041-03-02 08:00:09", "100.00"), ("2041-04-02 08:00:09", "80.00")],
                       [("2041-03-02 08:00:39", "120.00"), ("2041-04-02 08:00:39", "140.00")]), (2, "40.00", 0)),
}


def _carry(client, cid, carrier, first, second):
    if carrier == "single":
        register(client, cid, first)
        register(client, cid, second)
    else:
        view = folder_preview(client, cid, [first, second], zipped=carrier == "zip")
        assert folder_complete(client, cid, view)["stage"] == "done"


def _state(client, cid):
    track_all(client, cid)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [total] = stats["amount_totals"]
    return stats["funds"]["count"]["upper"], total["amount"], len(graph["mirror_pending"])


EXCERPTS = {"one_one": (2, "40.00", 1), "two_two": (4, "80.00", 1), "monthly": (4, "80.00", 2)}


def window_case(client, make_case, scene, carrier, b_first, *, scoped):
    (a, b), expected = SCENES[scene]
    if scoped:
        references = [1] if scene == "one_one" else [1, 2]
        a, b = clearing_file(a, references), clearing_file(b, references)
    elif scene in EXCERPTS:
        expected = EXCERPTS[scene]
    cid = make_case(f"Synthetic unequal window {scene} {carrier} {b_first} {scoped}")
    _carry(client, cid, carrier, *((b, a) if b_first else (a, b)))
    assert _state(client, cid) == expected
    items = listing(client, cid)["items"]
    if not scoped:
        assert len(items) == expected[0] and all(item["mirror_peer_id"] is None for item in items)
    else:
        by_id = {item["id"]: item for item in items}
        assert len(items) == 2 * expected[0]
        assert all(by_id[item["mirror_peer_id"]]["trade_no"] == item["trade_no"] for item in items)
    return cid, expected


@pytest.mark.parametrize("b_first", [False, True])
@pytest.mark.parametrize("carrier", ["single", "zip", "directory"])
@pytest.mark.parametrize("scene", SCENES)
def test_a_window_of_unequal_counts_waits_and_equal_counts_require_proof(client, make_case, carrier, scene, b_first):
    window_case(client, make_case, scene, carrier, b_first, scoped=False)
    if scene in EXCERPTS:
        window_case(client, make_case, scene, carrier, b_first, scoped=True)


@pytest.mark.parametrize("scene,scoped", [("one_two", False), ("two_two", False), ("two_two", True)])
def test_a_case_package_reads_the_window_alike(client, make_case, scene, scoped):
    from test_mirror_pending_groups import export_import
    cid, expected = window_case(client, make_case, scene, "single", False, scoped=scoped)
    _, restored = export_import(client, cid)
    assert _state(client, restored) == expected


def test_the_review_reads_the_canvas_conclusion(client, make_case, monkeypatch):
    """One payment, two receipts: nothing folds, so no review answers by the rule; one each: the review of
    the folded pair answers by the rule from both ends."""
    from app import db
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    for scene, ruled in (("one_two", False), ("one_one", False), ("one_one", True)):
        cid, _ = window_case(client, make_case, scene, "single", False, scoped=ruled)
        flows = [int(row["id"]) for row in db.q_raw("select id from effective_flows where case_id=?", [int(cid)])]
        for flow in flows:
            context = client.get(f"/api/context/{flow}", params={"case_id": cid, "review": "true"}).raise_for_status().json()
            native = client.post(f"/api/v1/cases/{cid}/review-model-trial", json={
                "kind": "pair", "anchor_id": str(flow), "canvas_id": "0",
                "review_token": context["review"]["token"]}).raise_for_status().json()
            assert (native["reason"] == "two_ledger_rule_same") == ruled, (scene, native["reason"])


def test_a_date_only_record_of_the_day_counts_in_every_window_of_it(client, make_case):
    """A books a payment at 00:00:00 (no offset: possibly its date only, v10) and one at 08:00:09; B books
    one receipt at 08:00:39. The date-only payment may lie anywhere in the day, so it counts in the
    08:00 window: 2 against 1, nothing folds, 3 records, 60.00, one dot. Counted only by clock, the 08:00
    pair would fold and the midnight payment stand alone (2 payments, 40.00)."""
    cid = make_case("Synthetic date-only in window")
    a, b = _books([(DAY + "00:00:00", "100.00"), (DAY + "08:00:09", "80.00")], [(DAY + "08:00:39", "120.00")])
    register(client, cid, a)
    register(client, cid, b)
    track_all(client, cid)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert (stats["funds"]["count"]["upper"], stats["amount_totals"][0]["amount"], len(graph["mirror_pending"])) == (
        3, "60.00", 1)
