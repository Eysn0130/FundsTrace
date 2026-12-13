"""W2 is a claim about one transfer, not permission to ignore conflicting records."""
import pytest

from test_cross_source_support import register
from test_ledger_mirror_pairs import listing
from test_mirror_second_review import A, B, DAY, Z, book, row, state


@pytest.mark.parametrize("paid,received,fold", [
    ("本次付款指令：桂花", "本次付款指令：荷花", False),
    ("本次付款指令编号：桂花", "本次付款指令编号：荷花", False),
    ("本次付款指令：状态=已受理", "本次付款指令：状态=已完成", True),
    ("本次付款指令：状态：受理", "本次付款指令：状态：成功", True),
    ("本次付款指令：状态已受理", "本次付款指令：状态已完成", True),
    ("本次付款指令：已受理", "本次付款指令：已完成", True),
    ("本次付款指令编号：桂花/甲", "本次付款指令编号：桂花/乙", False),
    ("本次付款指令编号：桂花/甲", "本次付款指令号：桂花/甲", True),
    ("本次付款指令号：Ab/甲", "本次付款指令号：AB/甲", False),
    ("本次付款指令：桂花", "本次付款指令编号：桂花/甲", True),
    ("本次付款指令：桂花", "本次付款指令：桂花", True),
    ("", "本次付款行交易流水号 SYN-903", False),
    ("本次收款行交易流水号 SYN-903", "", False),
    ("", "原付款行交易流水号 SYN-903；本次付款行交易流水号 SYN-902", True),
    ("", "原付款行交易流水号 SYN-903", True),
    ("", "原付款行交易流水号 SYN-902；本次付款行交易流水号 SYN-903", False),
    ("本次付款指令：春日", "备注；本笔付款指令：冬日", False),
    ("本次付款指令：春日", "原付款指令：冬日", True),
])
def test_current_instruction_can_refute_a_shared_serial_even_without_a_matching_alternative(
        client, make_case, paid, received, fold):
    cid = make_case("SYN explicit payment instruction")
    register(client, cid, book("payer.csv", [row("09:00:00", A, B, "借", 43, 957, "SYN-902", paid)]))
    register(client, cid, book("payee.csv", [row("09:00:08", B, A, "贷", 43, 543, "SYN-902", received)]))
    assert state(client, cid) == ((1, "43.00", 0) if fold else (2, "86.00", 1))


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


def test_unproved_long_candidate_does_not_veto_a_valid_short_pair(client, make_case):
    cid = make_case("SYN conflicting long claimant")
    a = [row("10:00:10", A, B, "借", 43, 957, "TX-TRUST-001", "本次付款指令：货款"),
         row("10:10:00", A, B, "借", 43, 914, "TX-OTHER-002", "本次付款指令：材料")]
    b = [row("09:57:00", B, A, "贷", 43, 543, "TX-OTHER-002", "本次付款指令：租金"),
         row("10:00:18", B, A, "贷", 43, 586, "TX-TRUST-001", "本次付款指令：货款")]
    register(client, cid, book("a.csv", a))
    register(client, cid, book("b.csv", b))
    assert state(client, cid)[:2] == (3, "129.00")
    assert sorted(item["trade_no"] for item in listing(client, cid)["items"] if item["mirror_role"]) == ["TX-TRUST-001"] * 2
