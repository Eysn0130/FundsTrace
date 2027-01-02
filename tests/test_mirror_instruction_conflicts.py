"""Independent proof of a transfer must still survive contradictory instructions."""
import pytest

from app import mirror_pairs
from test_cross_source_support import register
from test_ledger_mirror_pairs import listing
from test_mirror_second_review import A, B, DAY, Z, book, row, state
from test_mirror_serial_source import serial_book


@pytest.mark.parametrize("scoped", [False, True], ids=["local", "scoped"])
@pytest.mark.parametrize("paid,received", [
    ("本次付款指令：桂花", "本次付款指令：荷花"),
    ("本次付款指令编号：桂花/甲", "本次付款指令编号：桂花/乙"),
    ("本次付款指令：已受理", "本次付款指令：已完成"),
    ("本次付款指令：桂花", "本次付款指令：桂花"),
    ("", "本次付款行交易流水号 SYN-903"),
    ("本次收款行交易流水号 SYN-903", ""),
    ("转账 FT2601021000567", "跨行 TX0000123402"),
])
def test_a_remark_neither_proves_nor_refutes_a_pair(client, make_case, paid, received, scoped):
    cid = make_case("SYN payment instruction in a remark")
    register(client, cid, serial_book("payer.csv", [row("09:00:00", A, B, "借", 43, 957, "SYN-902", paid)], scoped))
    register(client, cid, serial_book("payee.csv", [row("09:00:08", B, A, "贷", 43, 543, "SYN-902", received)], scoped))
    # The parties write remarks themselves: only the shared clearing reference decides, or the ledgers.
    assert state(client, cid) == ((1, "43.00", 0) if scoped else (2, "86.00", 1))
    if not scoped:
        assert mirror_pairs.unproven_reasons(cid) == {"ledger_unclosed": 1}


@pytest.mark.parametrize("paid,received", [
    ("转账 FT2601021000567", "跨行 TX0000123402"), ("订单 PAY-0001", "订单 PAY-0002"),
    ("本次付款指令编号：甲/一", "本次付款指令编号：乙/一"), ("", "本次付款行交易流水号 SYN-903"),
])
def test_two_closed_ledgers_fold_whatever_the_remarks_number(client, make_case, paid, received):
    """The two banks number the transfer each its own way: it was counted twice for that alone."""
    cid = make_case("SYN remarks numbered apart")
    for own, peer, way, balance, serial, note in ((A, B, "借", 957, "SYN-901", paid), (B, A, "贷", 543, "SYN-902", received)):
        before = balance + 43 if way == "借" else balance - 43
        register(client, cid, book(f"{own}.csv", [
            row("2041-03-01 09:00:00", own, Z, "借", 1, before),
            row("09:00:00" if own == A else "09:00:08", own, peer, way, 43, balance, serial, note),
            row("2041-03-03 09:00:00", own, Z, "借", 1, balance - 1)]))
    assert state(client, cid) == (5, "47.00", 0)


@pytest.mark.parametrize("delay", ["10:02:01", "10:02:00.800"])
def test_the_short_window_and_the_three_day_rule_cannot_each_take_one_crossed_pair(client, make_case, delay):
    # The first receipt is outside the first payment's short window, and
    # the last receipt outside both. The two serial matches cross.
    cid = make_case("SYN crossing across proof windows")
    a = [row("2041-03-01 09:00:00", A, Z, "借", 1, 1000),
         row(f"{DAY} 10:00:00.100", A, B, "借", 43, 957, "SYN-101"),
         row(f"{DAY} 10:00:40.200", A, B, "借", 43, 914, "SYN-102"),
         row("2041-03-03 09:00:00", A, Z, "贷", 1, 915)]
    b = [row("2041-03-01 09:00:00", B, Z, "贷", 1, 500),
         row(f"{DAY} {delay}", B, A, "贷", 43, 543, "SYN-102"),
         row("10:02:41", B, A, "贷", 43, 586, "SYN-101"),
         row("2041-03-03 09:00:00", B, Z, "贷", 1, 587)]
    register(client, cid, book("payer.csv", a))
    register(client, cid, book("payee.csv", b))
    assert state(client, cid) == (8, "176.00", 1)
    assert all(not item["mirror_role"] for item in listing(client, cid)["items"])


@pytest.mark.parametrize("scoped", [False, True], ids=["local", "scoped"])
def test_unproved_long_candidate_does_not_veto_a_valid_short_pair(client, make_case, scoped):
    cid = make_case("SYN conflicting long claimant")
    a = [row("10:00:10", A, B, "借", 43, 957, "TX-TRUST-001", "本次付款指令：货款"),
         row("10:10:00", A, B, "借", 43, 914, "TX-OTHER-002", "本次付款指令：材料")]
    b = [row("09:57:00", B, A, "贷", 43, 543, "TX-OTHER-002", "本次付款指令：租金"),
         row("10:00:18", B, A, "贷", 43, 586, "TX-TRUST-001", "本次付款指令：货款")]
    register(client, cid, serial_book("a.csv", a, scoped))
    register(client, cid, serial_book("b.csv", b, scoped, at=1))
    assert state(client, cid)[:2] == ((3, "129.00") if scoped else (4, "172.00"))
    paired = sorted(item["trade_no"] for item in listing(client, cid)["items"] if item["mirror_role"])
    assert paired == (["TX-TRUST-001"] * 2 if scoped else [])


@pytest.mark.parametrize("scoped", [False, True], ids=["local", "scoped"])
@pytest.mark.parametrize("left_gap,right_gap,reciprocal", [
    (43, 43, True), (86, 86, True), (43, 0, False), (0, 43, False),
    (43, 42, False), (44, 44, False), (43, 86, False), (0, 0, False),
])
def test_reciprocal_missing_movements_need_the_original_voucher(
        client, make_case, left_gap, right_gap, reciprocal, scoped):
    cid = make_case("SYN matching gaps in two independent extracts")
    a = [row("09:00:00", A, Z, "贷", 1, 1000),
         row("10:00:00", A, B, "借", 43, 957, "TX-209"),
         row("11:00:00", A, Z, "贷", 1, 958 - left_gap)]
    b = [row("09:00:00", B, Z, "贷", 1, 500),
         row("10:01:20", B, A, "贷", 43, 543 + right_gap, "TX-209"),
         row("11:00:00", B, Z, "贷", 1, 544 + right_gap)]
    register(client, cid, serial_book("payer.csv", a, scoped, at=1))
    register(client, cid, serial_book("payee.csv", b, scoped, at=1))
    # Any break defeats balance proof. Matching multiples additionally
    # indicate that each book may be missing the other's posting.
    pending = not scoped and (left_gap != 0 or right_gap != 0)
    assert state(client, cid) == ((6, "90.00", 1) if pending else (5, "47.00", 0))
    if pending:
        from test_mirror_pending_groups import decide
        [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
        assert bool(group["facts"].get("reciprocal_balance_gaps")) is reciprocal
        reason = "reciprocal_balance_gaps" if reciprocal else "ledger_unclosed"
        assert mirror_pairs.unproven_reasons(cid) == {reason: 1}
        assert decide(client, cid, group, "same").status_code == 200
        assert state(client, cid) == (5, "47.00", 0)


@pytest.mark.parametrize("later,expected", [
    (row("2041-06-02 14:00:00", A, B, "借", 43, 872, "SYN-JUNE1"), "133.00"),
    (row("2041-06-03T14:00:00+08:00", A, Z, "借", 93, 822, "SYN-OTHER-JUNE1"), "183.00"),
])
def test_later_payments_do_not_clear_an_earlier_pair_of_gaps(client, make_case, later, expected):
    cid = make_case("SYN unchanged conflicting books with a later transfer")
    register(client, cid, book("a.csv", [
        row("09:00:00", A, Z, "贷", 1, 1000), row("10:00:00", A, B, "借", 43, 957, "TX-209"),
        row("11:00:00", A, Z, "贷", 1, 915)]))
    register(client, cid, book("b.csv", [
        row("09:00:00", B, Z, "贷", 1, 500), row("10:01:20", B, A, "贷", 43, 586, "TX-209"),
        row("11:00:00", B, Z, "贷", 1, 587)]))
    assert state(client, cid) == (6, "90.00", 1)
    register(client, cid, book("june.csv", [later]))
    assert state(client, cid) == (7, expected, 1)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert group["facts"]["reciprocal_balance_gaps"]


@pytest.mark.parametrize("judged", [True, False], ids=["judged", "one number"])
def test_closed_when_copies_count_once(client, make_case, judged):
    """A copy under another number counts until the user judges it the same (posting-identity-v15, row 1). One number
    and one balance after the payment need no answer (row 2)."""
    from test_mirror_second_review import HEAD
    from test_same_side_pending import _decide

    cid = make_case("SYN matched unique TX with closed balances and confirmed copies")
    header = [*HEAD, "支付唯一编号"]
    for name, own, peer, direction, before, target, offset, after, code in [
        ("a", A, B, "借", 1000, 957, 1000, 1001, "PAY"),
        ("b", B, A, "贷", 500, 543, 500, 501, "GET"),
    ]:
        reverse = "贷" if direction == "借" else "借"
        opposite = row("10:00:00", own, Z, reverse, 43, offset, "SYN-OFFSET1-" + code)
        entries = [row("09:00:00", own, Z, "贷", 1, before) + [""],
                   row("10:00:00", own, peer, direction, 43, target, "TX-209") + [""],
                   opposite + ["" if judged else code + "-1-23"],
                   row("11:00:00", own, Z, "贷", 1, after) + [""]]
        register(client, cid, book(name + ".csv", entries, header))
        copy = row("10:00:00", own, Z, reverse, 43, offset, ("SYN-OFFSET2-" if judged else "SYN-OFFSET1-") + code)
        register(client, cid, book(name + "_extra.csv", [copy + ["" if judged else code + "123"]], header))
    if judged:
        assert state(client, cid)[0] == 10
        for name in ("a", "b"):
            response = _decide(client, cid, [(name + ".csv", 4), (name + "_extra.csv", 2)], "same")
            assert response.status_code == 200, response.text
    assert state(client, cid) == (7, "133.00", 0)


@pytest.mark.parametrize("leftref", ["", "SYN-A-ONLY1"])
def test_single_side_reference(client, make_case, leftref):
    from test_event_import import transaction, csv_rows
    from test_folder_evidence import accepted

    cid = make_case("SYN incomplete cross reference")
    for own, balances in [("SYN-A", [1000, 957, 915]), ("SYN-B", [500, 586, 587])]:
        entries = []
        middle = "10:00:00" if own == "SYN-A" else "10:01:20"
        for i, stamp in enumerate(["09:00:00", middle, "11:00:00"]):
            payer, payee = ("SYN-A", "SYN-B") if i == 1 else ("SYN-Z", own)
            entries.append(transaction(own, **{
                "交易流水号": "TX-209" if i == 1 else "SYN-" + own + str(i), "交易时间": DAY + " " + stamp,
                "付款账号": payer, "收款账号": payee, "交易金额": "43.00" if i == 1 else "1.00",
                "本笔交易后账面余额": str(balances[i]), "记账顺序号": str(i + 1),
                "跨账簿事件参考号": leftref if i == 1 and own == "SYN-A" else ""}))
        accepted(client, cid, [(own + ".csv", csv_rows(entries))], scope_bank=None)
    assert state(client, cid) == (6, "90.00", 1)
