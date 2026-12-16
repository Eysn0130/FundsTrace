"""A user's same-pair verdict outlives later rule opportunities; extreme dates import.

Expected counts are worked by hand from the synthetic ledgers below.
"""
import pytest

from app import db, mirror_pairs
from test_cross_source_support import register, withdraw
from test_ledger_mirror_pairs import HEAD, ledger, listing, stats
from test_mirror_pending_groups import decide, name_pairs, refused_whole_same

A, B = "SYN-A-0001", "SYN-B-0002"


def out(name, *rows, numbered=False):
    return ledger(name, [f"{stamp},{A},{B},借,{amount},{balance}" for stamp, amount, balance in rows], numbered=numbered)


def into(name, *rows, numbered=False):
    return ledger(name, [f"{stamp},{B},{A},贷,{amount},{balance}" for stamp, amount, balance in rows], numbered=numbered)


def canvas(client, cid):
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [edge] = graph["edges"]
    return edge["cnt"], edge["total"], len(graph["mirror_pending"])


def decisions(cid):
    return [(row["verdict"], row["actor"]) for row in db.q_raw(
        "select verdict,actor from mirror_decisions where case_id=? order by seq", [cid])]


def test_untracked_later_imports_do_not_overturn_a_separate_verdict(client, make_case):
    cid = make_case("Synthetic separate verdict durability")
    # 3 January is the last covered day of both ledgers, so the date-only
    # outgoing 100 and the 15:00 incoming 100 are left for the user.
    register(client, cid, out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00")))
    register(client, cid, into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"), ("2026-01-03 15:00:00", "100.00", "602.00")))
    first_four = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert len(first_four) == 4
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": first_four}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [group] = graph["mirror_pending"]
    assert canvas(client, cid) == (4, "203.00", 1)
    assert decide(client, cid, group, "separate").status_code == 200
    assert canvas(client, cid) == (4, "203.00", 0)

    # Later days for both ledgers, never put on the canvas: 3 January is now
    # inside both coverages and the date rule could fold the judged records.
    register(client, cid, out("payer-later.csv", ("2026-01-04 10:00:00", "3.00", "896.00")))
    last = register(client, cid, into("payee-later.csv", ("2026-01-04 11:00:00", "4.00", "606.00")))
    assert canvas(client, cid) == (4, "203.00", 0)
    hundred = [item for item in listing(client, cid)["items"] if item["amount"] == "100.00"]
    assert [item["mirror_role"] for item in hundred] == [None, None]
    # Case statistics: 1 + 2 + 100 + 100 + 3 + 4.
    count, totals, folded = stats(client, cid)
    assert (count["upper"], totals, folded) == (6, [{"currency": "CNY", "amount": "210.00"}], 0)

    assert withdraw(client, cid, last) == 200
    assert canvas(client, cid) == (4, "203.00", 0)
    assert decisions(cid) == [("separate", "user")]
    assert len(client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]) == 5


def test_a_same_verdict_still_counts_once_after_later_imports(client, make_case):
    cid = make_case("Synthetic same verdict durability")
    register(client, cid, out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00")))
    register(client, cid, into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"), ("2026-01-03 15:00:00", "100.00", "602.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert canvas(client, cid) == (3, "103.00", 0)
    register(client, cid, out("payer-later.csv", ("2026-01-04 10:00:00", "3.00", "896.00")))
    register(client, cid, into("payee-later.csv", ("2026-01-04 11:00:00", "4.00", "606.00")))
    assert canvas(client, cid) == (3, "103.00", 0)


def _verdict_entry(name, own, posting, *, numbered, scoped):
    """Preserve the local-number excerpts and contrast an independently identified transfer.

    In the declared format each bank identifies its own ledger across files. The mixed
    counterparty column resolves against that ledger but cannot attest an economic event.
    """
    stamp, amount, balance = posting
    peer, side = (B, "借") if own == A else (A, "贷")
    head = HEAD
    row = f"{stamp},{own},{peer},{side},{amount},{balance}"
    if numbered:
        head += ",交易流水号"
        row += ",SYN-TRANSFER-0001"
    if scoped:
        head = head.replace("对方账号", "交易对手账卡号") + ",本方开户银行,对手开户银行,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号"
        row += f",Bank-{own},Bank-{peer}" + (",SYN-ISSUER,SYN-CLEAR,SYN-PAY,SYN-ORDER-24" if numbered else ",,,,")
    return name, f"{head}\n{row}\n".encode()


def judged_pair(client, make_case, name, verdict, payer_row, payee_row, *, numbered_payer=False, scoped=False):
    cid = make_case(name)
    register(client, cid, _verdict_entry("payer.csv", A, payer_row, numbered=numbered_payer, scoped=scoped))
    register(client, cid, _verdict_entry("payee.csv", B, payee_row, numbered=False, scoped=scoped))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, verdict).status_code == 200
    return cid


def case_counted(client, cid):
    count, totals, folded = stats(client, cid)
    return count["upper"], totals[0]["amount"], folded


def test_a_same_amount_neighbour_cannot_fold_records_judged_separate(client, make_case):
    cid = make_case("Synthetic separate verdict with an equal later record")
    register(client, cid, out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00")))
    register(client, cid, into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"), ("2026-01-03 15:00:00", "100.00", "602.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    assert canvas(client, cid) == (4, "203.00", 0)
    # Untracked later rows: 3 January is now inside both coverages, and the
    # incoming ledger gains another 100.00 four days after the date-only one
    # (past the three-day rule, within the 10-day window: F35).
    register(client, cid, out("payer-later.csv", ("2026-01-04 10:00:00", "3.00", "896.00")))
    register(client, cid, into("payee-later.csv", ("2026-01-07 11:00:00", "100.00", "702.00")))
    # The two judged records are never folded with each other. Their
    # neighbourhood now holds a third record, so the question is open again
    # for the case: every record counts as recorded. The canvas shows only the
    # pair told apart (the new record is not on it), so its edge has no dot
    # (second recheck, item 4).
    assert canvas(client, cid) == (4, "203.00", 0)
    assert mirror_pairs.undecided_count(cid) == 1
    hundred = [item for item in listing(client, cid)["items"] if item["amount"] == "100.00"]
    assert [item["mirror_role"] for item in hundred] == [None, None, None]
    # 1 + 2 + 100 + 100 + 3 + 100.
    assert case_counted(client, cid) == (6, "306.00", 0)
    assert decisions(cid) == [("separate", "user")]


@pytest.mark.parametrize("side", ["incoming", "outgoing"])
def test_a_neighbour_within_three_days_of_a_pair_told_apart_still_waits(client, make_case, side):
    """The two neighbour tests above, with the equal record a day after the pair instead (review of b57bdd9,
    medium 3): the pair told apart leaves the neighbour and the record of the other side as each other's
    only candidate, but only because of that answer. They wait; on b57bdd9 the three-day rule folded them."""
    cid = make_case(f"Synthetic told apart then a near {side} neighbour")
    register(client, cid, out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00")))
    register(client, cid, into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"), ("2026-01-03 15:00:00", "100.00", "602.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    # Both ledgers now cover 1 to 10 January.
    register(client, cid, out("payer-later.csv", ("2026-01-10 10:00:00", "3.00", "896.00")))
    register(client, cid, into("payee-later.csv", ("2026-01-10 11:00:00", "4.00", "606.00")))
    if side == "incoming":
        register(client, cid, into("payee-neighbour.csv", ("2026-01-04 11:00:00", "100.00", "706.00")))
    else:
        register(client, cid, out("payer-neighbour.csv", ("2026-01-04 10:00:00", "100.00", "796.00")))
    # 1 + 2 + 100 + 100 + 3 + 4 + 100, none folded; one question open.
    assert case_counted(client, cid) == (7, "310.00", 0)
    assert mirror_pairs.undecided_count(cid) == 1


def test_the_equal_neighbour_on_the_outgoing_side_changes_nothing_either(client, make_case):
    cid = make_case("Synthetic separate verdict with an equal outgoing record")
    register(client, cid, out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00")))
    register(client, cid, into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"), ("2026-01-03 15:00:00", "100.00", "602.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    # Four days after the receipt: past the three-day rule, within the 10-day window (F35).
    register(client, cid, out("payer-later.csv", ("2026-01-07 10:00:00", "100.00", "799.00")))
    register(client, cid, into("payee-later.csv", ("2026-01-04 11:00:00", "4.00", "606.00")))
    # Open for the case, not on the canvas: its only pair was told apart.
    assert canvas(client, cid) == (4, "203.00", 0)
    assert mirror_pairs.undecided_count(cid) == 1
    # 1 + 2 + 100 + 100 + 100 + 4.
    assert case_counted(client, cid) == (6, "307.00", 0)


@pytest.mark.parametrize("scoped", [False, True], ids=["local", "clearing"])
def test_a_rule_may_pair_a_judged_separate_record_with_another_record(client, make_case, scoped):
    cid = judged_pair(client, make_case, "Synthetic separate verdict and a 120-second partner", "separate",
                      ("2026-01-02 10:00:00", "100.00", "900.00"), ("2026-01-07 10:10:00", "100.00", "600.00"),
                      numbered_payer=True, scoped=scoped)
    assert canvas(client, cid) == (2, "200.00", 0)
    # A second incoming record 30 seconds after the outgoing one, not tracked.
    # The verdict only keeps 10:00:00 and 5 days later apart. An independent
    # reference can still pair 10:00:00 with 10:00:30.
    extra = register(client, cid, _verdict_entry("payee-more.csv", B, ("2026-01-02 10:00:30", "100.00", "700.00"),
                                                 numbered=True, scoped=scoped))
    roles = {item["trade_time"]: item["mirror_role"] for item in listing(client, cid)["items"]}
    if scoped:
        assert roles == {"2026-01-02 10:00:00": "kept", "2026-01-02 10:00:30": "folded", "2026-01-07 10:10:00": None}
        assert case_counted(client, cid) == (2, "200.00", 1)
    else:
        assert roles == {"2026-01-02 10:00:00": None, "2026-01-02 10:00:30": None, "2026-01-07 10:10:00": None}
        assert case_counted(client, cid) == (3, "300.00", 0)
    # The canvas holds the two judged records only: two transfers, nothing to ask.
    assert canvas(client, cid) == (2, "200.00", 0)
    assert withdraw(client, cid, extra) == 200
    assert case_counted(client, cid) == (2, "200.00", 0)
    assert canvas(client, cid) == (2, "200.00", 0)
    assert decisions(cid) == [("separate", "user")]


@pytest.mark.parametrize("scoped", [False, True], ids=["local", "clearing"])
def test_a_same_verdict_keeps_its_pair_when_a_closer_record_arrives(client, make_case, scoped):
    cid = judged_pair(client, make_case, "Synthetic same verdict and a closer record", "same",
                      ("2026-01-02 10:00:00", "100.00", "900.00"), ("2026-01-07 10:10:00", "100.00", "600.00"), scoped=scoped)
    assert canvas(client, cid) == (1, "100.00", 0)
    # 30 seconds after the outgoing record, not tracked. The judged pair stays
    # locked; the new record finds no unjudged partner and counts on its own.
    receipt = register(client, cid, _verdict_entry("payee-more.csv", B, ("2026-01-02 10:00:30", "100.00", "700.00"),
                                                   numbered=True, scoped=scoped))
    roles = {item["trade_time"]: item["mirror_role"] for item in listing(client, cid)["items"]}
    assert roles == {"2026-01-02 10:00:00": "kept", "2026-01-07 10:10:00": "folded", "2026-01-02 10:00:30": None}
    assert canvas(client, cid) == (1, "100.00", 0)       # the judged transfer, counted once
    assert case_counted(client, cid) == (2, "200.00", 1)  # plus the new record
    assert decisions(cid) == [("same", "user")]
    # The new outgoing record can pair with only the unjudged receipt.
    payment = register(client, cid, _verdict_entry("payer-more.csv", A, ("2026-01-02 10:00:40", "100.00", "800.00"),
                                                   numbered=True, scoped=scoped))
    rows = {item["trade_time"]: item for item in listing(client, cid)["items"]}
    assert rows["2026-01-02 10:00:00"]["mirror_peer_id"] == rows["2026-01-07 10:10:00"]["id"]
    if scoped:
        assert rows["2026-01-02 10:00:40"]["mirror_peer_id"] == rows["2026-01-02 10:00:30"]["id"]
        assert case_counted(client, cid) == (2, "200.00", 2)
    else:
        assert rows["2026-01-02 10:00:40"]["mirror_role"] is rows["2026-01-02 10:00:30"]["mirror_role"] is None
        assert case_counted(client, cid) == (3, "300.00", 1)
    assert canvas(client, cid) == (1, "100.00", 0)
    assert withdraw(client, cid, payment) == 200
    assert case_counted(client, cid) == (2, "200.00", 1)
    assert withdraw(client, cid, receipt) == 200
    assert case_counted(client, cid) == (1, "100.00", 1)
    assert decisions(cid) == [("same", "user")]
    assert canvas(client, cid) == (1, "100.00", 0)


def boundary_day_case(client, make_case, name, verdict="separate"):
    """A date-only outgoing 100.00 and a 15:00 incoming 100.00 on 3 January, the
    last covered day of both ledgers, judged by the user; all four rows tracked."""
    cid = make_case(name)
    register(client, cid, out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00")))
    register(client, cid, into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"), ("2026-01-03 15:00:00", "100.00", "602.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, verdict).status_code == 200
    return cid


def test_longer_overlapping_statements_do_not_fold_records_judged_separate(client, make_case):
    cid = boundary_day_case(client, make_case, "Synthetic separate verdict under overlapping statements")
    assert canvas(client, cid) == (4, "203.00", 0)
    # Each ledger again for a longer period: the two original rows (the same
    # records, now with one more source) plus a 4 January row. 3 January ends
    # up inside both coverages, where the date rule applies.
    register(client, cid, out("payer-longer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00"),
                              ("2026-01-04 10:00:00", "3.00", "896.00")))
    assert len(listing(client, cid)["items"]) == 5  # the overlap added sources, not records
    assert canvas(client, cid) == (4, "203.00", 0)
    longer = into("payee-longer.csv", ("2026-01-01 09:30:00", "2.00", "502.00"), ("2026-01-03 15:00:00", "100.00", "602.00"),
                  ("2026-01-04 11:00:00", "4.00", "606.00"))
    register(client, cid, longer)
    assert len(listing(client, cid)["items"]) == 6
    assert canvas(client, cid) == (4, "203.00", 0)
    # The identical file once more, and its withdrawal: nothing changes.
    repeated = register(client, cid, longer)
    assert canvas(client, cid) == (4, "203.00", 0)
    assert withdraw(client, cid, repeated) == 200
    assert canvas(client, cid) == (4, "203.00", 0)
    assert case_counted(client, cid) == (6, "210.00", 0)  # 1 + 2 + 100 + 100 + 3 + 4
    assert [item["mirror_role"] for item in listing(client, cid)["items"] if item["amount"] == "100.00"] == [None, None]
    assert decisions(cid) == [("separate", "user")]


def neighbour_case(client, make_case, name):
    """The judged-separate pair, coverage extended on both sides by separate
    files, and one more incoming 100.00 on 7 January in a file of its own (four
    days after the date-only record: past the three-day rule, F35)."""
    cid = boundary_day_case(client, make_case, name)
    register(client, cid, out("payer-later.csv", ("2026-01-05 10:00:00", "3.00", "896.00")))
    register(client, cid, into("payee-later.csv", ("2026-01-05 11:00:00", "4.00", "606.00")))
    assert canvas(client, cid) == (4, "203.00", 0)
    neighbour = register(client, cid, into("payee-neighbour.csv", ("2026-01-07 11:00:00", "100.00", "702.00")))
    # The third record reopens the question for the case; the canvas, which
    # shows only the pair told apart, has no dot (second recheck, item 4).
    assert canvas(client, cid) == (4, "203.00", 0)
    assert mirror_pairs.undecided_count(cid) == 1
    return cid, neighbour


def answer(client, cid, verdict):
    """Answer the undecided group as the trace review modal lists it."""
    [group] = [item for item in mirror_pairs.groups_for_rows(cid, [int(item["id"]) for item in listing(client, cid)["items"]])
               if item["verdict"] is None]
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    assert decide(client, cid, group, verdict, revision).status_code == 200
    return group


def test_withdrawing_a_neighbour_judged_independent_leaves_the_pair_separate(client, make_case):
    cid, neighbour = neighbour_case(client, make_case, "Synthetic independent answer then withdrawal")
    group = answer(client, cid, "separate")
    assert len(group["member_ids"]) == 3
    assert canvas(client, cid) == (4, "203.00", 0)
    assert case_counted(client, cid) == (7, "310.00", 0)   # 1 + 2 + 100 + 100 + 3 + 4 + 100
    # Without the neighbour its answer no longer names a present trio, and the
    # first answer was replaced by it. What the user said about the remaining
    # two records still stands: two transfers, no mark, no question.
    assert withdraw(client, cid, neighbour) == 200
    assert canvas(client, cid) == (4, "203.00", 0)
    assert case_counted(client, cid) == (6, "210.00", 0)
    assert [item["mirror_role"] for item in listing(client, cid)["items"] if item["amount"] == "100.00"] == [None, None]
    assert decisions(cid) == [("separate", "user"), ("separate", "user")]

    # A package carries the fact, not the replaced answer nor the absent record.
    from test_mirror_pending_groups import export_import
    _, restored = export_import(client, cid)
    assert case_counted(client, restored) == (6, "210.00", 0)
    assert [item["mirror_role"] for item in listing(client, restored)["items"] if item["amount"] == "100.00"] == [None, None]
    assert client.get("/api/graph", params={"case_id": restored}).json()["mirror_pending"] == []
    carried = db.q_raw("""select d.verdict,count(distinct m.flow_id) members from mirror_decisions d
        join mirror_decision_members m on m.case_id=d.case_id and m.decision_id=d.decision_id
        where d.case_id=? group by d.decision_id,d.verdict""", [restored])
    assert [(row["verdict"], row["members"]) for row in carried] == [("separate", 2)]
    # And it survives a second round trip unchanged.
    _, again = export_import(client, restored)
    assert case_counted(client, again) == (6, "210.00", 0)
    assert client.get("/api/graph", params={"case_id": again}).json()["mirror_pending"] == []


def test_a_same_batch_answer_does_not_pair_records_already_told_apart(client, make_case):
    cid, _ = neighbour_case(client, make_case, "Synthetic same batch around a separate pair")
    [group] = [item for item in mirror_pairs.groups_for_rows(cid, [int(item["id"]) for item in listing(client, cid)["items"]])
               if item["verdict"] is None]
    hundred = {item["id"]: item["trade_time"] for item in listing(client, cid)["items"] if item["amount"] == "100.00"}
    # One outgoing (3 January, date only) against two incoming. The pair shown
    # for "same batch" is not the one the user told apart (3 January 15:00):
    # it is the 7 January record.
    [shown] = group["facts"]["pairs"]
    assert sorted(hundred[key] for key in (shown["kept"], shown["folded"])) == ["2026-01-03 00:00:00", "2026-01-07 11:00:00"]
    # One against two leaves an incoming record unpaired: the user names the pair.
    refused_whole_same(decide(client, cid, group, "same"))
    name_pairs(client, cid, [shown])
    roles = {item["trade_time"]: item["mirror_role"] for item in listing(client, cid)["items"] if item["amount"] == "100.00"}
    assert roles["2026-01-03 15:00:00"] is None
    assert {roles["2026-01-03 00:00:00"], roles["2026-01-07 11:00:00"]} == {"kept", "folded"}
    # 1 + 2 + 100 (outgoing with the 7 January incoming) + 100 (3 January 15:00) + 3 + 4.
    assert case_counted(client, cid) == (6, "210.00", 1)
    # The canvas holds the outgoing record and the 15:00 one: still two transfers, nothing asked.
    assert canvas(client, cid) == (4, "203.00", 0)
    assert decisions(cid) == [("separate", "user"), ("same", "user")]


def test_a_one_to_one_same_answer_is_the_users_own_change_of_mind(client, make_case):
    cid = judged_pair(client, make_case, "Synthetic changed mind", "separate",
                      ("2026-01-02 10:00:00", "100.00", "900.00"), ("2026-01-07 10:10:00", "100.00", "600.00"))
    [group] = mirror_pairs.groups_for_rows(cid, [int(item["id"]) for item in listing(client, cid)["items"]])
    assert group["verdict"] == "separate" and len(group["facts"]["pairs"]) == 1
    assert decide(client, cid, group, "same").status_code == 200
    assert canvas(client, cid) == (1, "100.00", 0)


def test_withdrawing_a_neighbour_after_a_same_batch_answer_keeps_the_stated_pair(client, make_case):
    cid = make_case("Synthetic same batch then withdrawal")
    register(client, cid, out("payer.csv", ("2026-01-02 10:00:00", "100.00", "900.00")))
    register(client, cid, into("payee.csv", ("2026-01-02 10:10:00", "100.00", "600.00")))
    neighbour = register(client, cid, into("payee-neighbour.csv", ("2026-01-02 10:20:00", "100.00", "700.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    assert canvas(client, cid) == (3, "300.00", 1)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    # One outgoing against two incoming: "same batch" would choose the
    # counterpart, so the user names the pair (the earlier incoming record).
    assert [pair["gap_seconds"] for pair in group["facts"]["pairs"]] == [600]
    refused_whole_same(decide(client, cid, group, "same"))
    name_pairs(client, cid, group["facts"]["pairs"])
    assert canvas(client, cid) == (2, "200.00", 0)
    roles = {item["trade_time"]: item["mirror_role"] for item in listing(client, cid)["items"]}
    assert roles == {"2026-01-02 10:00:00": "kept", "2026-01-02 10:10:00": "folded", "2026-01-02 10:20:00": None}
    assert withdraw(client, cid, neighbour) == 200
    assert canvas(client, cid) == (1, "100.00", 0)
    from test_mirror_pending_groups import export_import
    _, restored = export_import(client, cid)
    assert case_counted(client, restored) == (1, "100.00", 1)


def two_by_two(client, make_case, name, verdict):
    cid = make_case(name)
    register(client, cid, out("payer.csv", ("2026-01-02 10:00:00", "100.00", "900.00"), ("2026-01-02 10:30:00", "100.00", "800.00")))
    register(client, cid, into("payee-first.csv", ("2026-01-02 10:10:00", "100.00", "600.00")))
    second = register(client, cid, into("payee-second.csv", ("2026-01-02 10:40:00", "100.00", "700.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    assert canvas(client, cid) == (4, "400.00", 1)
    assert len(answer(client, cid, verdict)["member_ids"]) == 4
    return cid, second


def test_a_missing_member_removes_only_its_own_pairs_from_an_independent_answer(client, make_case):
    cid, second = two_by_two(client, make_case, "Synthetic four independent then one withdrawn", "separate")
    assert canvas(client, cid) == (4, "400.00", 0)
    assert withdraw(client, cid, second) == 200
    # The three remaining records were all told apart: nothing is asked again.
    assert canvas(client, cid) == (3, "300.00", 0)
    assert decisions(cid) == [("separate", "user")]


def test_a_missing_member_removes_only_its_own_pair_from_a_same_batch_answer(client, make_case):
    cid, second = two_by_two(client, make_case, "Synthetic two pairs then one withdrawn", "same")
    assert canvas(client, cid) == (2, "200.00", 0)      # 10:00 with 10:10, 10:30 with 10:40
    assert decisions(cid) == [("same", "user"), ("same", "user")]   # one statement per pair
    assert withdraw(client, cid, second) == 200
    # 10:00 with 10:10 stays one transfer; 10:30 lost its partner and counts alone.
    assert canvas(client, cid) == (2, "200.00", 0)
    roles = {item["trade_time"]: item["mirror_role"] for item in listing(client, cid)["items"]}
    assert roles == {"2026-01-02 10:00:00": "kept", "2026-01-02 10:10:00": "folded", "2026-01-02 10:30:00": None}


def shown_groups(client, cid):
    """The judgment groups the review modal lists for this case's records."""
    return mirror_pairs.groups_for_rows(cid, [int(item["id"]) for item in listing(client, cid)["items"]])


def test_the_rest_of_an_independent_batch_can_still_be_answered_same(client, make_case):
    cid, second = two_by_two(client, make_case, "Synthetic three left of four independent", "separate")
    assert withdraw(client, cid, second) == 200
    # 10:00 and 10:30 outgoing, 10:10 incoming: every adjacent pair was told
    # apart, so the group shows as answered and offers its full matching.
    [group] = shown_groups(client, cid)
    assert (group["verdict"], len(group["member_ids"]), len(group["facts"]["pairs"])) == ("separate", 3, 1)
    refused_whole_same(decide(client, cid, group, "same"))
    name_pairs(client, cid, group["facts"]["pairs"])
    roles = {item["trade_time"]: item["mirror_role"] for item in listing(client, cid)["items"]}
    assert roles == {"2026-01-02 10:00:00": "kept", "2026-01-02 10:10:00": "folded", "2026-01-02 10:30:00": None}
    assert canvas(client, cid) == (2, "200.00", 0)


def test_pairs_told_apart_one_by_one_are_merged_exactly_as_shown(client, make_case):
    cid = judged_pair(client, make_case, "Synthetic accumulated separate answers", "separate",
                      ("2026-01-02 10:00:00", "100.00", "900.00"), ("2026-01-07 10:10:00", "100.00", "600.00"))
    # Five and six days after the payment (past the three-day rule, F35): all three wait together.
    register(client, cid, into("payee-more.csv", ("2026-01-08 10:20:00", "100.00", "700.00")))
    clock = lambda: {item["id"]: item["trade_time"][11:16] for item in listing(client, cid)["items"]}
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [int(key) for key in clock()]}).status_code == 200
    shown = lambda group: sorted(sorted(clock()[pair[side]] for side in ("kept", "folded")) for pair in group["facts"]["pairs"])
    merged = lambda: sorted(sorted((clock()[item["id"]], clock()[item["mirror_peer_id"]]))
                            for item in listing(client, cid)["items"] if item["mirror_role"] == "kept")
    # Three records, 10:00 and 10:10 told apart: the batch shown pairs 10:00 with 10:20.
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert shown(group) == [["10:00", "10:20"]]
    refused_whole_same(decide(client, cid, group, "same"))
    name_pairs(client, cid, group["facts"]["pairs"])
    assert merged() == [["10:00", "10:20"]] and canvas(client, cid) == (2, "200.00", 0)
    # The user turns that pair back into two transfers.
    [pair] = [item for item in shown_groups(client, cid) if item["verdict"] == "same"]
    assert decide(client, cid, pair, "separate").status_code == 200
    assert merged() == [] and canvas(client, cid) == (3, "300.00", 0)
    # Both adjacent pairs now carry a "separate" fact from different answers.
    # The three form one group shown as answered; naming the pair the modal
    # shows merges exactly it, and the third record counts on its own.
    [trio] = shown_groups(client, cid)
    assert (trio["verdict"], len(trio["member_ids"])) == ("separate", 3)
    assert shown(trio) == [["10:00", "10:10"]]
    refused_whole_same(decide(client, cid, trio, "same"))
    name_pairs(client, cid, trio["facts"]["pairs"])
    assert merged() == [["10:00", "10:10"]]
    assert canvas(client, cid) == (2, "200.00", 0)
    assert case_counted(client, cid) == (2, "200.00", 1)
    assert decisions(cid) == [("separate", "user"), ("same", "user"), ("separate", "user"), ("same", "user")]


def test_a_reimported_side_keeps_the_answer_given_on_its_row(client, make_case):
    cid = make_case("Synthetic re-imported side")
    register(client, cid, out("payer.csv", ("2026-01-02 10:00:00", "100.00", "900.00")))
    # Five days on: past the three-day rule (F35), so the user answers.
    payee_source = register(client, cid, into("payee.csv", ("2026-01-07 10:10:00", "100.00", "600.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    answer(client, cid, "same")
    assert case_counted(client, cid) == (1, "100.00", 1)
    # Withdrawn and imported again, the incoming row is a new record holding the
    # row the answer was given on (member digest and physical row): the answer
    # applies again (review of b57bdd9, low; before, the question was open again).
    assert withdraw(client, cid, payee_source) == 200
    assert case_counted(client, cid) == (1, "100.00", 0)
    register(client, cid, into("payee.csv", ("2026-01-07 10:10:00", "100.00", "600.00")))
    assert case_counted(client, cid) == (1, "100.00", 1)
    assert len(mirror_pairs.valid_decision_ids(cid)) == 1


def said(seq, verdict, payers, payees):
    return {"seq": seq, "verdict": verdict, "actor": "user",
            "sides": {**dict.fromkeys(payers, "payer"), **dict.fromkeys(payees, "payee")}}


def test_a_replaced_statement_about_a_pair_never_returns():
    pair = lambda *ids: frozenset(ids)
    facts = lambda *history: {key: value[0] for key, value in mirror_pairs.pair_facts(
        1, {f"d{n}": item for n, item in enumerate(history)}, {}).items()}
    # A later statement about the same pair replaces the earlier one.
    assert facts(said(1, "separate", [1], [2]), said(2, "same", [1], [2])) == {pair(1, 2): "same"}
    assert facts(said(1, "same", [1], [2]), said(2, "separate", [1], [2, 3])) == {pair(1, 2): "separate", pair(1, 3): "separate"}
    # Record 1 was then said to be the same transfer as 3. Its earlier pairing
    # with 2 is replaced for good: it is not a fact any more, whether or not
    # record 3 is still present (presence is applied afterwards, per pair).
    assert facts(said(1, "same", [1], [2]), said(2, "same", [1], [3])) == {pair(1, 3): "same"}
    assert facts(said(1, "same", [1], [2]), said(2, "same", [1], [3]), said(3, "separate", [1], [3])) == {pair(1, 3): "separate"}
    # Statements about other pairs are untouched.
    assert facts(said(1, "separate", [1, 4], [2]), said(2, "same", [1], [2])) == {pair(1, 2): "same", pair(4, 2): "separate"}
    # A batch recorded before pair-by-pair statements names no pair once a member is absent.
    assert facts(said(1, "same", [1, 4], [2, 5])) == {}


@pytest.mark.parametrize("extreme", ["9999-12-31 10:00:00", "0001-01-01 10:00:00"])
@pytest.mark.parametrize("extreme_first", [True, False])
def test_an_extreme_accepted_date_does_not_block_the_other_ledger(client, make_case, extreme, extreme_first):
    cid = make_case("Synthetic extreme date")
    carriers = [out("payer.csv", (extreme, "100.00", "900.00")),
                into("payee.csv", ("2026-11-01 16:20:10", "100.00", "600.00"))]
    for carrier in (carriers if extreme_first else carriers[::-1]):
        register(client, cid, carrier)
    items = listing(client, cid)["items"]
    assert sorted(item["trade_time"] for item in items) == sorted([extreme, "2026-11-01 16:20:10"])
    count, totals, folded = stats(client, cid)
    assert (count["upper"], totals, folded) == (2, [{"currency": "CNY", "amount": "200.00"}], 0)
    assert client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"] == []


# A timed pair lies 5 days apart (past the three-day rule, F35); a date-only record on a
# ledger's only day waits anyway.
@pytest.mark.parametrize("extreme,near", [("9999-12-31 10:00:00", "9999-12-26 08:00:00"), ("9999-12-31", "9999-12-30 08:00:00"),
                                          ("0001-01-01 10:00:00", "0001-01-06 12:00:00"), ("0001-01-01", "0001-01-02 12:00:00")])
def test_records_next_to_an_extreme_date_still_register_for_judgment(client, make_case, extreme, near):
    cid = make_case("Synthetic extreme neighbours")
    register(client, cid, out("payer.csv", (extreme, "100.00", "900.00")))
    register(client, cid, into("payee.csv", (near, "100.00", "600.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    assert canvas(client, cid) == (2, "200.00", 1)
