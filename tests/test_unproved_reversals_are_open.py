"""A written reversal nobody could pair counts beside the payment, and both are open (faults 7, 10 and 12 of 2027-01-02).

Everywhere the same: the totals, the account, the list of questions, the canvas and the exported note. Synthetic rows; what
is certain is written out here.
"""
from decimal import Decimal

import pytest

from app import db, source_ledger
from test_mirror_pending_groups import export_import
from test_ordinary_role_headers import _commit, preview

OWN, PEER, OTHER = "1100000000000000011", "6222000000000000099", "6222000000000000077"
HEAD = "本方账号,对方账号,对方户名,交易时间,交易金额,收付标志,余额,交易币种,交易类型,摘要,交易流水号"


def table(rows, *, balances=True, numbers=True, minute=False):
    """(day, clock, amount, 进 or 出, summary, party) as one statement; the balance runs from 5000.00."""
    lines, held = [HEAD], Decimal(5000)
    for place, (day, clock, amount, way, note, peer) in enumerate(rows):
        held += Decimal(amount) * (1 if way == "进" else -1)
        lines.append(",".join([OWN, peer, "虚构乙" if peer == PEER else "虚构丙", f"2024-03-{day:02d} {clock[:5] if minute else clock}", amount, way,
                               f"{held}" if balances else "", "CNY", "转账", note, f"S{day:02d}{clock.replace(':', '')}" if numbers else ""]))
    return ("\n".join(lines) + "\n").encode()


def between(word, *, near=False, paid="", back=PEER):
    return [(1, "09:00:00", "1000.00", "进", "", PEER), (2, "10:00:00", "300.00", "出", paid, PEER),
            *([] if near else [(2, "10:03:00", "40.00", "出", "", OTHER)]),
            (2, "10:05:00", "300.00", "进", word, back), (4, "12:00:00", "100.00", "出", "", PEER)]


def state(client, case):
    """(certain, open) payments as the case page states them."""
    certainty = client.get(f"/api/v1/cases/{case}/stats").json()["certainty"]
    return certainty["confirmed"]["cnt"], certainty["open"]["cnt"]


def questions(case):
    return sorted((db.q_raw("select source_row from import_records where case_id=? and source_id=? and record_no=?",
                            [case, item["source_id"], item["record_no"]])[0]["source_row"], item["field"], item["state"])
                  for item in source_ledger.open_questions(case))


@pytest.mark.parametrize("word", ["冲账", "冲帐", "冲回", "记账差错，冲回", "冲抵", "冲借", "冲贷", "账务调整", "调账", "冲正-酒店房费"])
@pytest.mark.parametrize("balances", [True, False])
def test_a_written_reversal_without_proof_counts_open_with_its_payment(client, make_case, word, balances):
    case = make_case("open")
    _commit(client, case, preview(client, case, table(between(word, paid="货款"), balances=balances)))
    assert questions(case) == [(5, "status", "counted")]
    assert state(client, case) == (3, 2)


@pytest.mark.parametrize("word,near", [("冲正", False), ("冲正", True), ("冲账", True), ("冲正-货款", False), ("撤消", False)])
def test_a_proved_pair_leaves_and_asks_nothing(client, make_case, word, near):
    case = make_case("pair")
    _commit(client, case, preview(client, case, table(between(word, near=near, paid="货款"))))
    assert questions(case) == [] and state(client, case) == (2 if near else 3, 0)


@pytest.mark.parametrize("repeated", ["payment", "reversal"])
@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("balances,numbers,minute", [(False, False, False), (False, False, True), (False, True, True)])
def test_a_second_export_of_one_half_of_a_pair_is_open(client, make_case, repeated, first, balances, numbers, minute):
    """The first file holds the payment and its 冲正; the second repeats one of the two beside a payment of its own."""
    rows = between("冲正")
    half = rows[1] if repeated == "payment" else rows[3]
    files = [table(rows), table([half, (5, "08:00:00", "7.00", "出", "", PEER)], balances=balances, numbers=numbers, minute=minute)]
    case = make_case("half")
    for raw in files[::1 if first == 0 else -1]:
        _commit(client, case, preview(client, case, raw))
    confirmed, open_ = state(client, case)
    counted = db.q_raw("select count(*) n from case_source_effective_flows(?)", [case])[0]["n"]
    assert confirmed + open_ == counted and confirmed == 4, (confirmed, open_)
    assert counted == 4 or questions(case), "a row that counts beyond the certain ones asks"


def test_an_open_reversal_stays_open_after_a_restart_from_its_package(client, make_case):
    case = make_case("package")
    _commit(client, case, preview(client, case, table(between("冲账"))))
    before = state(client, case), questions(case)
    _, again = export_import(client, case)
    assert (state(client, again), questions(again)) == before == ((3, 2), [(5, "status", "counted")])


@pytest.mark.parametrize("heading", ["记账摘要", "入账附言", "Narration", "摘要"])
def test_a_reversal_in_the_remark_of_the_ledger_pairs(client, make_case, heading):
    """Fault 16: under 记账摘要 or Narration a written 冲正 was no summary, and no pair was found."""
    case = make_case("heading")
    _commit(client, case, preview(client, case, table(between("冲正")).decode().replace(",摘要,", f",{heading},", 1).encode()))
    assert questions(case) == [] and state(client, case) == (3, 0)


@pytest.mark.parametrize("heading", ["交易状态", "处理结果"])
@pytest.mark.parametrize("word,expected", [("失败", (4, 0)), ("已撤销", (4, 0)), ("", (5, 0)), ("余额不足", (4, 1)), ("已退汇", (4, 1)), ("REVERSED", (3, 2)), ("预授权", (4, 1))])
def test_only_a_written_failure_leaves_and_another_status_asks(client, make_case, heading, word, expected):
    """Fault 17, in a file without balances."""
    lines = table(between(""), balances=False).decode().splitlines()
    lines = [line + "," + (heading if at == 0 else word if at == 2 else "成功") for at, line in enumerate(lines)]
    case = make_case("status")
    _commit(client, case, preview(client, case, ("\n".join(lines) + "\n").encode()))
    assert state(client, case) == expected


@pytest.mark.parametrize("word", ["退汇", "他行退汇", "还款失败退回", "拒付退款", "预授权完成", "撤单退款", "交易关闭退款"])
def test_words_of_the_remark_take_no_row_out(client, make_case, word):
    """In the real files 848 payments say 退汇, and none of them is undone by that word."""
    case = make_case("words")
    _commit(client, case, preview(client, case, table(between(word, paid="货款"))))
    assert sum(state(client, case)) == 5
