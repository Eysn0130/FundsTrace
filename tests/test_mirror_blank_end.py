"""A payment and a receipt of one second and amount under one serial are one transfer although a book leaves the other end blank (v54).

A pays B 43 at 10:00:00 under one number that nothing else bears; at least one of the two rows writes no other account.
"""
import pytest

from app import db, mirror_blank_end, mirror_pairs
from test_cross_source_support import register
from test_mirror_mutual import A, B, NAMES, OTHER, _rules
from test_mirror_pending_groups import decide
from test_mirror_recheck_fixes import track_all
from test_mirror_same_number import AFTER, BEFORE, GOT, HEAD, NUMBER, PAID, SPENT, _case, _row
from test_mirror_second_review import book
from test_mirror_unnamed_pending import _blank, _flows, _groups

ANOTHER = "合成别人"


def _unheld(row):
    """The row of a book that writes no holder."""
    return [*row[:2], "", *row[3:]]


def _numbered(number, *rows):
    return [[*row[:9], number, *row[10:]] for row in rows]


@pytest.mark.parametrize("ours,theirs", [
    ([BEFORE, _blank(PAID), AFTER], [GOT, SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT), SPENT]),
    ([BEFORE, _blank(PAID), AFTER], [_blank(GOT), SPENT]),
    # The name each writes is the other book's holder.
    ([BEFORE, _blank(PAID, NAMES[B]), AFTER], [_blank(GOT, NAMES[A]), SPENT]),
    # Who holds the books is not written, and nobody is named.
    ([_unheld(BEFORE), _unheld(_blank(PAID))], [_unheld(_blank(GOT)), _unheld(SPENT)]),
])
def test_one_number_and_second_fold_the_pair(client, make_case, ours, theirs):
    cid = _case(client, make_case, ours, theirs)
    assert _rules(cid) == ["serial"] and _groups(cid) == []
    graph = track_all(client, cid)
    [edge] = [edge for edge in graph["edges"] if (edge["source"], edge["target"]) == (A, B)]
    assert (edge["cnt"], edge["total"]) == (1, "43.00") and not graph["mirror_pending"]
    pair = _flows(cid)
    told = mirror_pairs.rule_pairs(cid, pair)
    assert all("有一行没写对方账号" in told[flow_id]["statement"] for flow_id in pair)


@pytest.mark.parametrize("ours,theirs,asked", [
    ([BEFORE, _blank(PAID), AFTER], [_blank(GOT, _0="2041-03-15 10:00:01"), SPENT], True),
    # Somebody else is named; or somebody, beside a book whose holder nothing says.
    ([BEFORE, _blank(PAID, ANOTHER), AFTER], [_blank(GOT), SPENT], True),
    ([BEFORE, _blank(PAID, NAMES[B]), AFTER], [_unheld(_blank(GOT)), _unheld(SPENT)], True),
    # A payment house or a bank is not the other book's holder either.
    *(([BEFORE, _blank(PAID, name), AFTER], [_blank(GOT), SPENT], True)
      for name in ("合成跨行科技公司", "合成财付通支付科技有限公司", "合成乙银行股份有限公司", "合成某某")),
    # A's book writes one number on several payments that name nobody, or on one to B and one to nobody.
    ([BEFORE, _blank(PAID), *(_blank(_row(A, OTHER, -1, f"2041-03-1{day} 09:00:00", "7.00", number="SYN-M100")) for day in (6, 7))],
     [_blank(GOT), SPENT], True),
    ([BEFORE, _blank(PAID), _blank(_row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", number="SYN-M100")),
      _row(A, B, -1, "2041-03-17 09:00:00", "8.00", number="SYN-M100")], [_blank(GOT), SPENT], True),
    # A number of the other end that cannot be read whole.
    ([BEFORE, _blank(PAID, _3="6222****0002"), AFTER], [_blank(GOT), SPENT], None),
    # A short code, a word, zeros.
    (_numbered("Z5", BEFORE, _blank(PAID), AFTER), _numbered("Z5", _blank(GOT), SPENT), None),
    ([BEFORE, *_numbered("Z5", _blank(PAID)), AFTER], [*_numbered("Z5", _blank(GOT)), SPENT], None),
    ([BEFORE, *_numbered("网银转账", _blank(PAID)), AFTER], [*_numbered("网银转账", _blank(GOT)), SPENT], None),
    ([BEFORE, *_numbered("00000000", _blank(PAID)), AFTER], [*_numbered("00000000", _blank(GOT)), SPENT], None),
    # The number only writes the time.
    ([BEFORE, *_numbered("20410315100000", _blank(PAID)), AFTER], [*_numbered("20410315100000", _blank(GOT)), SPENT], True),
    # The number stands on a third row, whatever it moves.
    ([BEFORE, _blank(PAID), _row(A, OTHER, -1, amount="1.00", balance="956.00")], [_blank(GOT), SPENT], None),
    # A's book lacks a row there: 43 more went out.
    ([BEFORE, _blank(PAID, _7="914.00"), _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "907.00", "SYN-Z006")],
     [_blank(GOT), SPENT], True),
])
def test_anything_less_folds_nothing(client, make_case, ours, theirs, asked):
    cid = _case(client, make_case, ours, theirs)
    assert _rules(cid) == []
    if asked is not None:
        assert (_groups(cid) == [_flows(cid)]) is asked


def test_a_third_row_of_the_number_takes_the_fold_back(client, make_case):
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [_blank(GOT), SPENT])
    pair = _flows(cid)
    assert _rules(cid) == ["serial"]
    register(client, cid, book("late.csv", [_row(OTHER, A, 1, account="")], head=HEAD))
    assert _rules(cid) == [] and set(pair) < {flow_id for group in _groups(cid) for flow_id in group}
    assert db.q_raw("select 1 from mirror_card_ends where case_id=?", [cid]) == []


@pytest.mark.parametrize("one,other,two", [
    ("合成丙银行", "合成乙银行", True), ("中国银行", "中国工商银行", True), ("中国工商银行合成支行", "工商银行", False),
    ("邮储银行", "中国邮政储蓄银行股份有限公司", False), ("合成乙银行 合成支行", "合成乙银行", False), ("", "合成乙银行", False), ("建行", "合成乙银行", False)])
def test_two_banks_are_told_apart_only_for_certain(one, other, two):
    assert mirror_blank_end._two_banks(one, other) is mirror_blank_end._two_banks(other, one) is two


@pytest.mark.parametrize("written,rules", [("合成丙银行", []), ("合成乙银行合成支行", ["serial"]), ("", ["serial"])])
def test_another_banks_name_for_the_other_end_keeps_the_question(client, make_case, written, rules):
    """The account table says which bank B's book is of; A's row writes the bank of whom it paid, and nothing else."""
    from test_folder_evidence import accepted, account, table
    from test_mirror_cards import A as ONE, B as TWO, _book
    cid = make_case("Synthetic banks")
    accepted(client, cid, [("syn/账户.csv", table("account", [account(TWO, "", bank="合成乙银行", **{"账户开户名称": "合成乙"})]))], scope_bank=None)
    for own, flag, bank in ((ONE, "出", written), (TWO, "进", "")):
        accepted(client, cid, [_book(own, "", ("10:00:00", flag, "", "300.00", {"交易流水号": NUMBER, "对手开户银行": bank}))], scope_bank=None)
    pair = [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=300 order by id", [cid])]
    assert _rules(cid) == rules and _groups(cid) == ([] if rules else [pair])


def test_what_the_rule_read_stays_when_cards_are_read_after_it(client, make_case):
    """A payment to a card and a receipt an hour before it meet nobody; the ends read here stay all the same."""
    from test_folder_evidence import accepted
    from test_mirror_cards import A as ONE, B as TWO, CA, CB, _book
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [_blank(GOT), SPENT])
    ends = lambda: db.q_raw("select flow_id,role,account from mirror_card_ends where case_id=? order by 1,2", [cid])  # noqa: E731
    before = ends()
    assert len(before) == 2
    accepted(client, cid, [_book(ONE, CA, ("10:00:00", "出", CB, "300.00"))], scope_bank=None)
    accepted(client, cid, [_book(TWO, CB, ("09:00:00", "进", ONE, "300.00"))], scope_bank=None)
    assert _rules(cid) == ["serial"] and ends() == before
    told = mirror_pairs.rule_pairs(cid, _flows(cid))
    assert all("有一行没写对方账号" in row["statement"] for row in told.values())


def test_the_user_may_answer_two(client, make_case):
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [_blank(GOT), SPENT])
    [group] = mirror_pairs.fact_groups(cid, _flows(cid)) or mirror_pairs.rule_groups(cid, _flows(cid))
    assert decide(client, cid, group, "separate").status_code == 200
    assert _rules(cid) == []


def test_an_answer_of_the_user_keeps_what_it_read_when_cards_come_later(client, make_case):
    from test_folder_evidence import accepted
    from test_mirror_cards import A as ONE, B as TWO, CA, CB, _book
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [_blank(GOT, _0="2041-03-15 10:00:01"), SPENT])
    [group] = track_all(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    ends = lambda: db.q_raw("select flow_id,role,account from mirror_card_ends where case_id=? order by 1,2", [cid])  # noqa: E731
    before = ends()
    assert _rules(cid) == ["decided_same"] and before
    accepted(client, cid, [_book(ONE, CA, ("10:00:00", "出", CB, "300.00"))], scope_bank=None)
    accepted(client, cid, [_book(TWO, CB, ("09:00:00", "进", ONE, "300.00"))], scope_bank=None)
    assert _rules(cid) == ["decided_same"] and ends() == before
