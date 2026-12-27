"""Two payments the user answered as two stay two: a later file that speaks for one asks again and changes nothing by
itself (ruling of 2026-12-26)."""
import itertools

import pytest

from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_identity import ACCOUNT, CARD, COUNTERS

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号"
OTHER_CARD = "6217000000000107"
STATES = {"number": ("PAY-456", ""), "balance": ("", "900"), "both": ("PAY-456", "900")}


def _file(client, case, name, own=ACCOUNT):
    number, balance = STATES[name]
    rows = [HEAD, f"2026-01-02 09:01:01,{own},合成甲,{COUNTERS[4]},合成丁,贷,1000,1000,CREDIT1",
            f"2026-01-02 09:02:01,{own},合成甲,{COUNTERS[0]},合成乙,借,100,{balance},{number}"]
    return register(client, case, (name + ".csv", ("\n".join(rows) + "\n").encode()))


def _state(client, case):
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    return stats["amount_totals"][0]["amount"], sum(group["count"] for group in stats["undecided_groups"])


def _answer(client, database, case, verdict, scope="pair"):
    """Answers the one open question: its pair, or its whole group."""
    [pair, *_] = database.q_raw("select group_key,left_id,right_id from same_side_group_pairs where case_id=? and judged is null", [case])
    members = [pair["left_id"], pair["right_id"]] if scope == "pair" else [row["flow_id"] for row in database.q_raw(
        "select flow_id from same_side_group_members where case_id=? and group_key=?", [case, pair["group_key"]])]
    answer = client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
        "group_key": pair["group_key"], "member_ids": list(map(str, members)), "scope": scope, "verdict": verdict,
        "analysis_revision": client.get("/api/graph", params={"case_id": case}).json()["analysis_revision"]})
    assert answer.status_code == 200, answer.text


@pytest.mark.parametrize("scope", ["pair", "group"])
@pytest.mark.parametrize("order", list(itertools.permutations(STATES)), ids="-".join)
def test_a_third_file_asks_again_and_joins_nothing(client, database, make_case, order, scope):
    case, done = make_case(), {}
    asked = False
    for name in order:
        done[name] = _file(client, case, name)
        if not asked and _state(client, case)[1]:
            _answer(client, database, case, "separate", scope)
            assert _state(client, case) == ("1200.00", 0)
            asked = True
    # Only the files that prove nothing between them raise the first question; else the three are one payment from the start.
    assert asked == (order[2] == "both")
    if not asked:
        assert _state(client, case) == ("1100.00", 0)
        return
    assert _state(client, case) == ("1200.00", 1)
    cold_reopen(database)
    assert _state(client, case) == ("1200.00", 1)
    _answer(client, database, case, "separate", scope)
    assert _state(client, case) == ("1200.00", 0)
    assert withdraw(client, case, done["both"]) == 200
    assert _state(client, case) == ("1200.00", 0)


@pytest.mark.parametrize("order", [("number", "balance"), ("balance", "number")], ids="-".join)
def test_the_question_asked_again_can_be_answered_one(client, database, make_case, order):
    case = make_case()
    for name in order:
        _file(client, case, name)
    _answer(client, database, case, "separate")
    _file(client, case, "both")
    assert _state(client, case) == ("1200.00", 1)
    _answer(client, database, case, "same")
    assert _state(client, case) == ("1100.00", 0)


@pytest.mark.parametrize("scope", ["pair", "group"])
@pytest.mark.parametrize("third", [ACCOUNT, CARD, OTHER_CARD], ids=["account", "card", "another card"])
def test_the_answer_stands_between_the_card_and_the_account_too(client, database, make_case, third, scope):
    """One payment printed under the account and under its card, answered as two before a third file proves it one."""
    case = make_case()
    link = "交易时间,本方账号,本方户名,本方卡号,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号"
    register(client, case, ("link.csv", (link + f"\n2026-01-01 08:00:00,{ACCOUNT},合成甲,{CARD},{COUNTERS[4]},合成丁,贷,10,10,LINK1"
                                             f"\n2026-01-01 08:01:00,{ACCOUNT},合成甲,{OTHER_CARD},{COUNTERS[4]},合成丁,贷,10,20,LINK2\n").encode()))
    _file(client, case, "number")
    _file(client, case, "balance", CARD)
    assert _state(client, case) == ("1220.00", 1)
    _answer(client, database, case, "separate", scope)
    assert _state(client, case) == ("1220.00", 0)
    _file(client, case, "both", third)
    assert _state(client, case) == ("1220.00", 1)
    _answer(client, database, case, "separate", scope)
    assert _state(client, case) == ("1220.00", 0)


def _line(client, case, name, number="", balance="", own=ACCOUNT, column="", extra="", note="转账", at="09:02:01"):
    """One payment of 100.00, with one column more where ``column`` names it."""
    head = HEAD + ",摘要" + (f",{column}" if column else "")
    line = f"2026-01-02 {at},{own},合成甲,{COUNTERS[0]},合成乙,借,100,{balance},{number},{note}" + (f",{extra}" if column else "")
    return register(client, case, (name + ".csv", f"{head}\n{line}\n".encode()))


@pytest.mark.parametrize("scope", ["pair", "group"])
def test_two_log_numbers_answered_as_two_are_not_joined_by_a_third_file(client, database, make_case, scope):
    """One number and one balance, yet two log numbers: that was asked, so no rule had joined the two before the answer."""
    case = make_case()
    link = "交易时间,本方账号,本方户名,本方卡号,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号"
    register(client, case, ("link.csv", (link + f"\n2026-01-01 08:00:00,{ACCOUNT},合成甲,{CARD},{COUNTERS[4]},合成丁,贷,10,10,LINK1"
                                             f"\n2026-01-01 08:01:00,{ACCOUNT},合成甲,{OTHER_CARD},{COUNTERS[4]},合成丁,贷,10,20,LINK2\n").encode()))
    _line(client, case, "one", "PAY-456", "900", column="日志号", extra="77001")
    _line(client, case, "two", "PAY-456", "900", CARD, column="日志号", extra="88002")
    assert _state(client, case) == ("220.00", 1)
    _answer(client, database, case, "separate", scope)
    assert _state(client, case) == ("220.00", 0)
    third = _line(client, case, "three", "PAY-456", "900", OTHER_CARD)
    assert _state(client, case) == ("220.00", 1)
    assert withdraw(client, case, third) == 200
    assert _state(client, case) == ("220.00", 0)


def test_a_later_file_that_tells_nothing_of_a_payment_leaves_it_one(client, database, make_case):
    """Three prints a rule had joined stay one payment after a group answer about a fourth, whatever comes later."""
    case = make_case()
    _line(client, case, "balance", balance="900")
    _line(client, case, "number", "PAY-456")
    _line(client, case, "both", "PAY-456", "900")
    assert _state(client, case) == ("100.00", 0)
    _line(client, case, "neither", note="别的摘要")
    assert _state(client, case) == ("200.00", 1)
    _answer(client, database, case, "separate", "group")
    assert _state(client, case) == ("200.00", 0)
    _line(client, case, "related", column="业务单号", extra="PAY-456", at="09:02:02")
    assert _state(client, case) == ("200.00", 0)
