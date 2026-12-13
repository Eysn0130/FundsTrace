"""An unscoped bank serial suggests a pair. Check the two ledgers independently."""
from itertools import permutations

import pytest

from app import mirror_pairs
from test_cross_source_support import register, withdraw
from test_mirror_second_review import A, B, DAY, Z, book, flows, row, state


@pytest.mark.parametrize("debit,credit", [
    ("10:14:08", "10:14:08"), ("10:14:08", "10:14:48"),
    (f"{DAY} 10:14", "10:14:48"), (DAY, "10:14:48"),
])
@pytest.mark.parametrize("with_balance", [True, False])
def test_two_local_serials_cannot_join_two_excerpts(client, make_case, debit, credit, with_balance):
    cid = make_case("SYN overlapping bank numbers")
    register(client, cid, book("debits.csv", [row(debit, A, B, "借", 27, 273 if with_balance else "", "X-482-93")]))
    register(client, cid, book("credits.csv", [row(credit, B, A, "贷", 27, 157 if with_balance else "", "X-482-93")]))
    assert state(client, cid) == (2, "54.00", 1)
    assert not mirror_pairs.rule_pairs(cid, [item["id"] for item in flows(client, cid)])


@pytest.mark.parametrize("serial", ["", "X-482-93"])
def test_independent_ledger_evidence_appears_and_is_withdrawn(client, database, make_case, serial):
    from app import analysis_snapshot
    from test_mirror_pending_groups import decide, export_import

    cid = make_case("SYN independent evidence for a short transfer")
    register(client, cid, book("debits.csv", [row("10:14:08", A, B, "借", 27, 273, serial)]))
    register(client, cid, book("credits.csv", [row("10:14:48", B, A, "贷", 27, 157, serial)]))
    assert state(client, cid) == (2, "54.00", 1)
    ids = [int(item["id"]) for item in flows(client, cid)]
    # An installation with a pre-upgrade fold must re-evaluate both rows.
    if serial:
        a, b = ids
        database.x("delete from mirror_group_members where case_id=?", [cid])
        database.x("delete from mirror_groups where case_id=?", [cid])
        database.x("""insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule)
                      values (?,?,?,?,'120s'),(?,?,?,?,'120s')""", [cid, a, a, b, cid, b, a, a])
        database.x("update mirror_state set policy='ledger-mirror-pairs-v27' where case_id=?", [cid])
        before = analysis_snapshot.revision(cid)
        with database._lock:
            database._con.close()
            database._con = None
            database.con()
        assert analysis_snapshot.revision(cid) != before
        assert state(client, cid) == (2, "54.00", 1)

    support = register(client, cid, book("bookends.csv", [
        row("10:00:00", A, Z, "借", 1, 300), row("10:35:01", A, Z, "贷", 2, 275),
        row("10:00:00", B, Z, "借", 3, 130), row("10:35:01", B, Z, "贷", 4, 161)]))
    assert state(client, cid) == (5, "37.00", 0)
    proof = mirror_pairs.rule_pairs(cid, ids)
    assert len(proof) == 2 and "闭合" in proof[ids[0]]["statement"]
    assert withdraw(client, cid, support) == 200
    assert state(client, cid) == (2, "54.00", 1)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert state(client, cid) == (1, "27.00", 0)
    _, restored = export_import(client, cid)
    assert state(client, restored) == (1, "27.00", 0)


@pytest.mark.parametrize("numbering", ["absent", "local", "partly-shared", "swapped"])
@pytest.mark.parametrize("second_credit,unique", [("10:03:01", True), ("10:01:51", False)])
def test_numbering_cannot_remove_a_competitor_from_a_balanced_window(
        client, make_case, numbering, second_credit, unique):
    cid = make_case("SYN clock competition on two closed ledgers")
    first, second = ("CNT-36", "CNT-71") if numbering != "absent" else ("", "")
    receipt1, receipt2 = {"absent": ("", ""), "local": (first, second),
                          "partly-shared": (first, "CNT-91"), "swapped": (second, first)}[numbering]
    register(client, cid, book("a.csv", [
        row("09:00:00", A, Z, "贷", 1, 300), row("10:00:01", A, B, "借", 27, 273, first),
        row("10:01:41", A, B, "借", 27, 246, second), row("11:00:00", A, Z, "贷", 1, 247)]))
    register(client, cid, book("b.csv", [
        row("09:00:00", B, Z, "贷", 1, 130), row("10:01:31", B, A, "贷", 27, 157, receipt1),
        row(second_credit, B, A, "贷", 27, 184, receipt2), row("11:00:00", B, Z, "贷", 1, 185)]))
    if unique and numbering != "swapped":
        assert state(client, cid) == (6, "58.00", 0)
        records = {r["trade_time"][-8:]: int(r["id"]) for r in flows(client, cid)}
        paired = mirror_pairs.rule_pairs(cid, records.values())
        assert paired[records["10:00:01"]]["peer_id"] == str(records["10:01:31"])
        assert paired[records["10:01:41"]]["peer_id"] == str(records[second_credit])
    else:
        assert state(client, cid) == (8, "112.00", 1)


def test_clock_uniqueness_checks_the_entire_assignment():
    from datetime import datetime, timedelta
    import random
    rng = random.Random(50203)
    for length in range(1, 7):
        for _ in range(20):
            pairs = [({"id": i}, {"id": i + length}) for i in range(length)]
            reach = {}
            for payer, payee in pairs:
                clock = datetime(2030, 1, 4) + timedelta(seconds=rng.randint(0, 800))
                for r, shift in ((payer, 0), (payee, rng.randint(-120, 120))):
                    start = clock + timedelta(seconds=shift)
                    reach[r["id"]] = (start, start + timedelta(seconds=rng.choice([0, 1, 60])))
            def possible(i, j):
                a, b = reach[i]
                c, d = reach[j + length]
                return max(a - d, c - b) <= timedelta(seconds=120)
            feasible = sum(all(possible(i, j) for i, j in enumerate(order))
                           for order in permutations(range(length)))
            assert mirror_pairs._only_matching(pairs, reach) == (feasible == 1)


@pytest.mark.parametrize("stamp,unit,blocked", [
    ("10:00:13", "CNY", True),
    ("10:00:13", "USD", False),
    ("12:00:13", "CNY", False),
    (f"{DAY} 09:58", "CNY", True),
    ("09:58:09", "CNY", False),
])
def test_unposted_row_in_another_source_competes_at_its_own_precision(
        client, make_case, stamp, unit, blocked):
    from test_mirror_second_review import HEAD
    from test_w5_external_proof import _ledgers

    cid = make_case("SYN incomplete movement on a second statement")
    _ledgers(client, cid)
    assert state(client, cid) == (5, "104.00", 0)
    other = row(stamp, A, B, "未释义", 100, 800, "SECOND-26")
    other[HEAD.index("币种")] = unit
    job = register(client, cid, book("second.csv", [
        other, row("14:20:10", Z, A, "借", 5, 500, "CONTEXT-42")]))
    assert job["rows"][2]["disposition"] == "unresolved"
    assert state(client, cid) == ((7, "209.00", 1) if blocked else (6, "109.00", 0))
    assert withdraw(client, cid, job) == 200
    assert state(client, cid) == (5, "104.00", 0)


@pytest.mark.parametrize("notes,expected", [
    (("本次付款指令编号：东/第3笔", "本次付款指令编号：西/第4笔"), True),
    (("订单号 PY-5610", "订单号 PY-5611"), True),
    (("转账", "转账"), False), (("转账", "货款"), False),
    (("本次付款指令：状态已受理", "本次付款指令：状态已完成"), False),
    pytest.param(("本次付款指令编号：状态已受理", "本次付款指令编号：状态已完成"), False, id="status-as-id"),
    (("订单号 CLEAR-902", "订单号 CLEAR-903"), False),
    (("本次付款行交易流水号 CLEAR-902", "本次付款行交易流水号 CLEAR-903"), False),
    *[pytest.param((f"本次付款指令编号：CLEAR-902{suffix}", f"本次付款指令编号：CLEAR-903{suffix}"),
                   False, id=f"copied-serial-{i}")
      for i, suffix in enumerate(("；备注", ";备注", "，备注", ",备注", "  ；  备注", " 备注"))],
    pytest.param(("本次付款指令编号：CLEAR-902；本笔支付指令号：共同订单",
                  "本次付款指令编号：CLEAR-903；本笔支付指令号：共同订单"), False, id="copied-with-same-instruction"),
    pytest.param(("本次付款指令编号：CLEAR-902；本笔支付指令号：东/第3笔",
                  "本次付款指令编号：CLEAR-903；本笔支付指令号：西/第4笔"), True, id="copied-with-different-instructions"),
    pytest.param(("本次付款指令编号：东/第3笔；备注", "本次付款指令编号：西/第4笔；备注"),
                 True, id="independent-with-note"),
])
def test_complete_series_uses_independent_instruction_conflicts_to_rule_out_swaps(
        client, make_case, notes, expected):
    cid = make_case("SYN independent instructions on complete statement spans")
    for name, account, other, side, start, clocks, balances in (
        ("p.csv", A, B, "借", 900, ("10:00:03", "10:00:30"), (841, 782)),
        ("q.csv", B, A, "贷", 100, ("10:00:06", "10:00:39"), (159, 218)),
    ):
        register(client, cid, book(name, [
            row("09:30:01", account, Z, "贷", 3, start),
            row(clocks[0], account, other, side, 59, balances[0], "CLEAR-902", notes[0]),
            row(clocks[1], account, other, side, 59, balances[1], "CLEAR-903", notes[1]),
            row("10:40:01", account, Z, "借", 4, balances[1] - 4)]))
    assert state(client, cid) == ((6, "132.00", 0) if expected else (8, "250.00", 1))


@pytest.mark.parametrize("first,expected", [
    ("2041-03-02", (8, "250.00", 1)),
    ("2041-03-02 23:59:49", (6, "132.00", 0)),
])
def test_only_a_timed_payment_can_start_a_short_series_across_midnight(client, make_case, first, expected):
    cid = make_case("SYN incomplete calendar clock")
    for name, own, peer, side, a, b, balances in (
        ("p.csv", A, B, "借", first, "2041-03-03 00:01:00", (900, 841, 782, 778)),
        ("q.csv", B, A, "贷", "2041-03-03 00:00:30", "2041-03-03 00:02:30", (100, 159, 218, 214)),
    ):
        register(client, cid, book(name, [
            row("2041-03-01 09:30:00", own, Z, "贷", 3, balances[0]),
            row(a, own, peer, side, 59, balances[1], "CLEAR-902"),
            row(b, own, peer, side, 59, balances[2], "CLEAR-903"),
            row("2041-03-04 09:30:00", own, Z, "借", 4, balances[3])]))
    assert state(client, cid) == expected
