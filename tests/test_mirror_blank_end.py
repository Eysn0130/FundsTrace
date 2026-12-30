"""A payment and a receipt of one second and amount under one serial are one transfer although a book leaves the other end blank (v55).

A pays B 43 at 10:00:00 under one number that nothing else bears; at least one of the two rows writes no other account.
"""
from datetime import timedelta
from decimal import Decimal

import pytest

from app import account_identity, db, mirror_blank_end, mirror_pairs
from test_cross_source_support import register
from test_ledger_identity import ACCOUNT, CARD, _busy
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
    # B's account in full beside another's name; B's book calls its holder by an account's name too.
    ([BEFORE, [*PAID[:4], ANOTHER, *PAID[5:]], AFTER], [_blank(GOT), [*SPENT[:2], NAMES[B] + "往来户", *SPENT[3:]]], True),
    # A payment house or a bank is not the other book's holder either.
    *(([BEFORE, _blank(PAID, name), AFTER], [_blank(GOT), SPENT], True)
      for name in ("合成跨行科技公司", "合成财付通支付科技有限公司", "合成乙银行股份有限公司", "合成某某")),
    # A's book writes one number on several payments that name nobody, or on one to B and one to nobody.
    ([BEFORE, _blank(PAID), *(_blank(_row(A, OTHER, -1, f"2041-03-1{day} 09:00:00", "7.00", number="SYN-M100")) for day in (6, 7))],
     [_blank(GOT), SPENT], True),
    ([BEFORE, _blank(PAID), _blank(_row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", number="SYN-M100")),
      _row(A, B, -1, "2041-03-17 09:00:00", "8.00", number="SYN-M100")], [_blank(GOT), SPENT], True),
    ([BEFORE, _blank(PAID), *(_blank(_row(A, OTHER, -1, f"2041-03-1{day} 09:00:00", "7.00", number="SYN-M100"), _3="6222****0002") for day in (6, 7))],
     [_blank(GOT), SPENT], True),
    # A row that names its own account moved money inside it: one batch number on two such rows, or on one and a blank one.
    ([BEFORE, _blank(PAID, _3=A), AFTER], [_blank(GOT, _3=B), SPENT], True),
    ([BEFORE, _blank(PAID, NAMES[A], _3=A), AFTER], [_blank(GOT, NAMES[B], _3=B), SPENT], True),
    ([BEFORE, _blank(PAID, _3=A), AFTER], [_blank(GOT), SPENT], True),
    ([BEFORE, _blank(PAID), AFTER], [_blank(GOT, _3=B), SPENT], True),
    # Both rows are blank, and A's book writes the number of the pair's kind on two payments to B: it numbers batches.
    ([BEFORE, _blank(PAID), *(_row(A, B, -1, f"2041-03-1{day} 09:00:00", "8.00", number="SYN-M200") for day in (6, 7))],
     [_blank(GOT), SPENT], True),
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
    ("邮储银行", "中国邮政储蓄银行股份有限公司", False), ("合成乙银行 合成支行", "合成乙银行", False), ("", "合成乙银行", False), ("建行", "合成乙银行", False),
    ("中国农业银行", "中国农业发展银行", True), ("浦发银行", "上海浦东发展银行", False), ("合成乙银行", "合成乙村镇银行", True)])
def test_two_banks_are_told_apart_only_for_certain(one, other, two):
    assert account_identity.two_banks(one, other) is account_identity.two_banks(other, one) is two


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


def test_a_pair_put_back_as_disputed_reads_blank_again(client, make_case):
    """Four transfers of 43 from A to B: T1 is two days late in B's book, T2 and T3 cross it by the clock, T4 stands apart."""
    def ours(own, opened, *moves):
        rows = []
        for clock, amount, number, bare in moves:
            peer = OTHER if amount != 43 else B if own == A else A
            sign = 1 if own == B and amount == 43 else -1
            opened += sign * amount
            row = _row(own, peer, sign, clock, f"{amount}.00", f"{opened}.00", number)
            rows.append(_blank(row) if bare else row)
        return rows
    cid = _case(client, make_case, ours(A, 1000, ("2041-03-05 09:00:00", 5, "SYN-A001", 0), ("2041-03-14 10:00:00", 43, "SYN-N0002", 0),
                                        ("2041-03-15 10:00:00", 43, NUMBER, 0), ("2041-03-15 10:00:30", 43, "SYN-N0003", 1),
                                        ("2041-03-15 15:00:00", 43, "SYN-N0004", 0), ("2041-03-25 09:00:00", 6, "SYN-A009", 0)),
                ours(B, 1000, ("2041-03-05 09:30:00", 7, "SYN-B001", 0), ("2041-03-15 10:00:00", 43, NUMBER, 1),
                     ("2041-03-15 10:00:30", 43, "SYN-N0003", 0), ("2041-03-15 15:00:00", 43, "SYN-N0004", 1),
                     ("2041-03-16 10:00:00", 43, "SYN-N0002", 0), ("2041-03-25 09:30:00", 8, "SYN-B009", 0)))
    assert _rules(cid) == ["serial"] and [len(group) for group in _groups(cid)] == [6]
    ends = db.q_raw("select f.trade_no number from mirror_card_ends e join flows f on f.id=e.flow_id where e.case_id=?", [cid])
    assert [end["number"] for end in ends] == ["SYN-N0004"]
    assert db.q_raw("""select count(*) n from effective_flows where case_id=? and trade_no in (?,'SYN-N0003')
        and (coalesce(payer_account,'')='' or coalesce(payee_account,'')='')""", [cid, NUMBER])[0]["n"] == 2


@pytest.mark.parametrize("written", [OTHER, "6222****0002", ""])
def test_a_number_the_import_did_not_trust_is_no_blank(client, make_case, written):
    """A note on the other end makes the import leave out its number: the original still writes somebody there."""
    cid = make_case("Synthetic note on the other end")
    rows = [[*row, "对手账号待核" if written and row[0] == PAID[0] else ""] for row in (BEFORE, _blank(PAID, _3=written), AFTER)]
    register(client, cid, book("a.csv", rows, head=[*HEAD, "端点说明"]))
    register(client, cid, book("b.csv", [_blank(GOT), SPENT], head=HEAD))
    assert _rules(cid) == ([] if written else ["serial"])
    assert (_groups(cid) == [_flows(cid)]) is bool(written)


@pytest.mark.parametrize("ours,theirs,note,rules", [
    ("", None, "", ["serial"]), ((B, NAMES[B]), None, "", ["serial"]),
    ((OTHER, ""), None, "", []), ((OTHER, ""), None, "对手账号待核", []), (("", ANOTHER), None, "", []), (("6222****0002", ""), None, "", []),
    (None, (OTHER, ""), "", []), (None, ("", ANOTHER), "", [])])
def test_what_a_print_without_the_number_writes_counts_too(client, make_case, ours, theirs, note, rules):
    """One book is in the case twice: one file has the number and a blank end, the other no number and what is given here."""
    cid = make_case("Synthetic two prints")
    bare = lambda row: [value for index, value in enumerate(row) if index != 9]
    register(client, cid, book("a.csv", [BEFORE, _blank(PAID), AFTER], head=HEAD))
    register(client, cid, book("b.csv", [_blank(GOT), SPENT], head=HEAD))
    if ours is not None:
        account, name = ours or ("", "")
        rows = [[*bare(row), note if row[0] == PAID[0] else ""] for row in (BEFORE, _blank(PAID, name, _3=account), AFTER)]
        register(client, cid, book("a2.csv", rows, head=[*bare(HEAD), "端点说明"]))
    else:
        register(client, cid, book("b2.csv", [bare(row) for row in (_blank(GOT, theirs[1], _3=theirs[0]), SPENT)], head=bare(HEAD)))
    assert [rule for rule in _rules(cid) if rule == "serial"] == rules
    assert bool(_groups(cid)) is not bool(rules)


@pytest.mark.parametrize("payer,account,name,first,rules", [
    (True, B, NAMES[B], False, ["serial"]), (True, "", "", False, ["serial"]),
    (True, OTHER, "", False, []), (True, "", ANOTHER, False, []), (True, OTHER, "", True, []),
    (False, OTHER, "", False, []), (False, A, NAMES[A], False, ["serial"])])
def test_what_a_row_merged_into_the_record_writes_counts_too(client, make_case, payer, account, name, first, rules):
    """The second file writes the number too: the import makes both rows one record, whichever file comes first."""
    cid = make_case("Synthetic merged rows")
    whole = lambda ours, theirs: ([BEFORE, ours, AFTER], [theirs, SPENT])
    a, b = whole(_blank(PAID), _blank(GOT))
    again = whole(_blank(PAID, name, _3=account), _blank(GOT, name, _3=account))[not payer]
    files = [("a.csv", a), ("b.csv", b), ("again.csv", again)]
    for file, rows in files[::-1] if first else files:
        register(client, cid, book(file, rows, head=HEAD))
    assert _rules(cid) == rules and bool(_groups(cid)) is not bool(rules)
    assert db.q_raw("select 1 from same_side_folds where case_id=? and flow_id<>kept_id", [cid]) == []


def test_a_reversal_written_in_the_other_file_counts_too(client, make_case):
    cid = make_case("Synthetic reversal in one file")
    bare = lambda row: [value for index, value in enumerate(row) if index != 9]
    register(client, cid, book("a.csv", [BEFORE, _blank(PAID), AFTER], head=HEAD))
    register(client, cid, book("b.csv", [_blank(GOT), SPENT], head=HEAD))
    register(client, cid, book("a2.csv", [bare(row) for row in (BEFORE, _blank(PAID, _10="冲正"), AFTER)], head=bare(HEAD)))
    assert "serial" not in _rules(cid)


@pytest.mark.parametrize("ours,theirs", [(PAID, _blank(GOT)), (_blank(PAID), GOT)])
def test_a_list_of_payers_and_payees_agrees_with_the_pair(client, make_case, ours, theirs):
    cid = make_case("Synthetic list of transfers")
    register(client, cid, book("a.csv", [BEFORE, ours, AFTER], head=HEAD))
    register(client, cid, book("b.csv", [theirs, SPENT], head=HEAD))
    register(client, cid, book("list.csv", [[PAID[0], A, NAMES[A], B, NAMES[B], "43.00", "CNY", ""]],
                               head=["交易时间", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额", "币种", "交易流水号"]))
    assert "serial" in _rules(cid) and _groups(cid) == []


def test_a_row_between_two_numbers_of_one_ledger_is_nobodys_other_end(client, make_case):
    """The account's export numbers the row and leaves its other end blank; the card's export has no numbers and writes the account."""
    cid = make_case("Synthetic joined ledger")
    rows = _busy()
    at, balance = rows[-1][0] + timedelta(hours=1), rows[-1][4]

    def export(name, column, own, holder, moves, numbered=True):
        head = f"交易时间,{column},本方户名,对方账号,对方户名,借贷标志,交易金额,余额" + ",交易流水号" * numbered
        lines = [f"{when:%Y-%m-%d %H:%M:%S},{own},{holder},{peer},,{way},{amount:.2f},{left:.2f}" + f",{number}" * numbered
                 for when, peer, way, amount, left, number in moves]
        return name, "\n".join([head, *lines, ""]).encode()

    moved = lambda peer: [*rows, (at, peer, "借", Decimal(12), balance - 12, "SYN-L-9001")]
    far, peer = "6230000000000317", "6217000000000082"
    register(client, cid, export("account.csv", "本方账号", ACCOUNT, "合成李四", moved("")))
    register(client, cid, export("card.csv", "本方卡号", CARD, "合成李四", moved(ACCOUNT), numbered=False))
    register(client, cid, export("far.csv", "本方账号", far, "合成王五", [
        (at - timedelta(days=5), peer, "贷", Decimal(100), Decimal(100), "SYN-B-0001"),
        (at, "", "贷", Decimal(12), Decimal(112), "SYN-L-9001"),
        (at + timedelta(days=5), peer, "借", Decimal(3), Decimal(109), "SYN-B-0002")]))
    assert "serial" not in _rules(cid) and len(_groups(cid)) == 1
    # The receipt still counts by itself.
    assert len(db.q_raw("select id from effective_flows where case_id=? and self_account=? and amount=12", [cid, far])) == 1
