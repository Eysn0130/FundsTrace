"""Two whole ledgers prove a pair with no model asked. Every case states what was booked, and what really happened.

A pays 43 to B on 15 March. Each ledger runs from 20 February to 10 April and moves the balance row by row; a move
marked LOST took place and is missing from the file, so the balances after it show it.
"""
import itertools

import pytest

from app import db, mirror_pairs
from app.services.decisions import pair_assessed, pair_books
from test_cross_source_support import register
from test_mirror_second_review import A, B, HEAD, book

C, BANK, OTHER = "SYN-C-0003", "SYN-X-0009", "SYN-D-0004"
NAMES = {A: "合成甲", B: "合成乙", C: "合成丙", BANK: "合成银行城东支行", OTHER: "合成丁戊"}
LOST, ASKED = "lost", "asked"
P, R = ("10:00:00", B, -43), ("10:00:05", A, 43)


def _stamp(clock):
    return clock if len(clock) > 8 else f"2041-03-15 {clock}"


def _ledger(own, moves, last="2041-04-10 09:00:00", opening=1000):
    balance, rows = opening, []
    ends = [("2041-02-20 09:00:00", OTHER, -1), *([(last, OTHER, -1)] if last else [])]
    for clock, peer, amount, *rest in sorted([*moves, *ends], key=lambda move: _stamp(move[0])):
        balance += amount
        if LOST not in rest:
            given = next((item for item in rest if isinstance(item, dict)), {})
            rows.append([_stamp(clock), own, NAMES[own], peer, given.get("name", NAMES.get(peer, "")),
                         "贷" if amount > 0 else "借", f"{abs(amount)}.00", f"{balance}.00", "CNY", "", "转账",
                         given.get("summary", "")])
    return rows


def _prove(client, make_case, ours, theirs, third=None, ends=(None, None), unread=None):
    cid = make_case("Synthetic whole ledgers")
    ends = [{"last": None} if end == "cut" else {} for end in ends]
    found = []
    for own, moves, end, asked in ((A, ours, ends[0], P), (B, theirs, ends[1], R)):
        rows = _ledger(own, moves, **end)
        receipt = register(client, cid, book(f"{own}.csv", rows, head=HEAD))
        [stamp] = [_stamp(move[0]) for move in moves if ASKED in move] or [_stamp(asked[0])]
        way = "借" if own == A else "贷"
        [at] = [n for n, item in enumerate(rows) if (item[0], item[5], item[6]) == (stamp, way, "43.00")]
        found.append(int(receipt["rows"][at + 2]["flow_id"]))
    if third:
        register(client, cid, book("third.csv", _ledger(C, third), head=HEAD))
    if unread:
        register(client, cid, book("unread.csv", [*_ledger(C, [])[:1], unread], head=HEAD))
    held = pair_assessed.prove(cid, *found)
    assert held.path in (None, pair_assessed.BOTH_PATH)
    return held.path or held.reason


@pytest.mark.parametrize("ours,theirs", [
    ([P], [R]),
    # Other business around it, and 43 paid on to somebody else.
    ([("09:59:58", C, 12), P, ("10:00:01", C, -7)], [("10:00:04", C, -3), R, ("11:00:00", C, -43)]),
    # A remark decides nothing.
    ([("10:00:00", B, -43, {"summary": "退回"})], [("10:00:05", A, 43, {"summary": "代付"})]),
    # Sent back a day later, and booked so by both.
    ([P, ("2041-03-16 10:00:00", B, 43)], [R, ("2041-03-16 10:00:03", A, -43)]),
    # Two rows of one second, printed in the order their balances contradict.
    ([P, ("12:00:00", C, 5), ("12:00:00", C, -9)], [R]),
])
def test_two_whole_ledgers_prove_the_pair(client, make_case, ours, theirs):
    assert _prove(client, make_case, ours, theirs) == pair_assessed.BOTH_PATH


@pytest.mark.parametrize("ours,theirs,options,reason", [
    # Returned and paid again, the bank's own account written for the other end: the receipt is the second payment's.
    ([P, ("10:00:20", BANK, 43), ("10:01:10", BANK, -43)], [("10:01:12", A, 43, ASKED)], {}, "pair_rival_open"),
    # The same with clocks five minutes apart.
    ([P, ("10:01:00", BANK, 43), ("10:05:00", BANK, -43)], [R], {}, "pair_return_open"),
    # The payment comes back from one account of the bank's and goes out through another.
    ([P, ("10:00:20", "SYN-X-0010", 43, {"name": "合成钱包科技有限公司"}),
      ("10:01:10", "SYN-X-0011", -43, {"name": "合成网络科技有限公司"})], [("10:01:12", A, 43, ASKED)], {}, "pair_rival_open"),
    # What the payee paid through such an account comes back under the payer's name, and the receipt stands there.
    *[([P], [(paid, "SYN-X-0010", -43, {"name": "合成钱包科技有限公司"}), R,
             ("10:00:40", "SYN-X-0010", 43, {"name": "合成钱包科技有限公司"})], {}, reason)
      for paid, reason in (("09:59:00", "pair_rival_open"), ("2041-03-10 10:00:00", "pair_rival_open"))],
    # The payer's return bears a day only.
    ([("10:00:05", B, -43, ASKED), ("2041-03-15", "SYN-X-0010", 43, {"name": "合成钱包科技有限公司"}),
      ("10:01:10", "SYN-X-0011", -43, {"name": "合成网络科技有限公司"})], [("10:01:12", A, 43, ASKED)], {}, "pair_rival_open"),
    # Paid through one account first, then directly; the direct one comes back next day.
    ([("09:59:50", "SYN-X-0011", -43, {"name": "合成网络科技有限公司"}), P,
      ("2041-03-16 10:00:00", "SYN-X-0010", 43, {"name": "合成钱包科技有限公司"})], [("10:00:03", A, 43, ASKED)], {},
     "pair_rival_open"),
    # The payee's own payment through one account comes back as the receipt; the true one names another.
    *[([P], [(paid, "SYN-X-0010", -43, {"name": "合成钱包科技有限公司"}), R,
             ("10:00:40", "SYN-X-0011", 43, {"name": "合成网络科技有限公司"})], {}, "pair_rival_open")
      for paid in ("09:59:00", "2041-03-10 10:00:00")],
    # A return is not answered by a payment on to a complete number that bears no name.
    ([P, ("10:01:00", BANK, 43)], [R, ("10:02:05", C, -43, {"name": ""})], {}, "pair_return_open"),
    # A return to the payer is not answered by what the payee pays on to somebody else, in the pair's second or not.
    ([P, ("10:01:00", BANK, 43)], [R, ("10:01:05", C, -43)], {}, "pair_return_open"),
    ([P, ("10:00:00", BANK, 43)], [R, ("10:00:05", C, -43)], {}, "pair_return_open"),
    # A payment of four days before arrives now, and the receipt of this one is lost, or was never exported.
    ([("2041-03-11 10:00:00", B, -43), P], [R, ("10:30:00", A, 43, LOST)], {}, "pair_rival_open"),
    ([P], [R, ("10:30:00", A, 43, LOST)], {}, "pair_ledger_open"),
    ([P], [R], {"ends": (None, "cut")}, "pair_ledger_open"),
    # What the payee paid five days before comes back, and this payment's own receipt is lost or stands under a bank.
    ([P], [("2041-03-10 10:00:00", A, -43), R, ("10:30:00", A, 43, LOST)], {}, "pair_return_open"),
    ([P], [("2041-03-10 10:00:00", A, -43), R, ("10:30:00", BANK, 43)], {}, "pair_rival_open"),
    # The same paid five days before, and booked by the payer: no answer says whose return a receipt is.
    ([("2041-03-10 10:00:03", B, 43), P], [("2041-03-10 10:00:00", A, -43), R], {}, "pair_return_open"),
    # A third ledger received this very payment, or made this very receipt.
    ([P], [R], {"third": [("10:00:05", A, 43)]}, "pair_rival_open"),
    ([P], [R], {"third": [("10:00:05", B, -43)]}, "pair_rival_open"),
    ([P], [R], {"third": [("10:00:30", B, -43)]}, "pair_rival_open"),
    # The payer's file ends with the payment: whether it came back is not to be seen.
    ([P], [R], {"ends": ("cut", None)}, "pair_ledger_open"),
    # Two lost rows that together are no 43.
    ([("09:00:00", B, -43, LOST), ("09:10:00", C, -17, LOST), P], [R], {}, "pair_ledger_open"),
    ([P, ("10:10:00", B, 43, LOST), ("10:20:00", C, -17, LOST)], [R], {}, "pair_ledger_open"),
    # The other ledger tells of a return and of any other movement this one lacks, though the balances close.
    ([P], [R, ("2041-03-22 10:00:00", A, -43)], {}, "pair_return_open"),
    ([P], [R, ("2041-03-22 10:00:00", A, 20), ("2041-03-22 11:00:00", A, -20)], {}, "pair_ledger_open"),
    # Further apart than two minutes.
    ([P], [("10:30:00", A, 43, ASKED)], {}, "pair_clocks_apart"),
    ([P], [("2041-03-16 10:00:00", A, 43, ASKED)], {}, "pair_clocks_apart"),
])
def test_what_two_ledgers_leave_open_is_never_proved(client, make_case, ours, theirs, options, reason):
    assert _prove(client, make_case, ours, theirs, **options) == reason


@pytest.mark.parametrize("name", ["内部账户", "在途资金", "网上跨行转账", "资金归集中心", "合成钱包科技有限公司", "合成城东支行"])
def test_a_payment_returned_and_paid_again_through_any_account_leaves_the_pair_open(client, make_case, name):
    ours = [P, ("10:00:20", BANK, 43, {"name": name}), ("10:01:10", BANK, -43, {"name": name})]
    assert _prove(client, make_case, ours, [("10:01:12", A, 43, ASKED)]) == "pair_rival_open"


def test_an_unread_row_of_a_third_ledger_that_writes_the_payee_by_name_leaves_the_pair_open(client, make_case):
    line = ["2041-03-15 10:00:05", "", NAMES[C], "", NAMES[B], "借", "43.00", "900.00", "CNY", "", "转账", ""]
    assert _prove(client, make_case, [P], [R], unread=line) == "pair_unread_open"


def test_a_case_that_changes_meanwhile_proves_nothing(client, make_case, monkeypatch):
    seen = iter(range(99))
    monkeypatch.setattr(mirror_pairs, "_model_revision", lambda case_id: next(seen))
    assert _prove(client, make_case, [P], [R]) == "pair_unread_unchecked"


def test_whether_a_row_names_somebody_else_does_not_depend_on_the_rows_asked_before(client, make_case):
    """Money passes in and out through BANK in B's ledger only, so there alone its name excludes nothing."""
    cid = make_case("Synthetic order of asking")
    register(client, cid, book("b.csv", _ledger(B, [("10:00:00", BANK, -43)]), head=HEAD))

    def asked(own):
        item = {"self_account": own, "payee_account": BANK, "raw_payee_account": BANK, "payee_name": "合成钱包科技有限公司"}
        return item, "payee", A, {NAMES[A]}

    through, read = {(B, BANK)}, pair_books.Books(pair_books.Case(cid), ())
    for order in ((A, B), (B, A)):
        assert dict(zip(order, pair_assessed._naming_others(read, [asked(own) for own in order], through))) == {A: True, B: False}


@pytest.mark.parametrize("share", [pair_assessed.SHARE_ROWS, 1], ids=["one-share", "a-share-each"])
def test_many_pairs_are_answered_as_each_alone(client, make_case, monkeypatch, share):
    """Three ledgers paying each other: whole, short of a row, sent back, twice in one window, never the same."""
    cid, ids = make_case("Synthetic many pairs"), {}
    at = lambda day, clock: f"2041-0{day // 100}-{day % 100:02} {clock}"
    books = {A: [(at(310, "10:00:00"), B, -43), (at(312, "10:00:00"), C, -57), (at(314, "10:00:00"), B, -61),
                 (at(314, "10:01:00"), B, -61), (at(316, "10:00:00"), C, 71)],
             B: [(at(310, "10:00:04"), A, 43), (at(314, "10:00:03"), A, 61), (at(314, "10:01:03"), A, 61),
                 (at(318, "10:00:00"), C, -83), (at(318, "12:00:00"), C, 83, LOST)],
             C: [(at(312, "10:00:02"), A, 57), (at(316, "09:59:58"), A, -71), (at(318, "10:00:05"), B, 83),
                 (at(318, "12:00:04"), B, -83)]}
    for own, moves in books.items():
        rows = _ledger(own, moves)
        receipt = register(client, cid, book(f"{own}.csv", rows, head=HEAD))
        for n, item in enumerate(rows):
            ids[own, item[3], item[5], item[6], item[0]] = int(receipt["rows"][n + 2]["flow_id"])
    paid = [(key, flow) for key, flow in ids.items() if key[2] == "借" and key[1] != OTHER]
    pairs = [(flow, other) for (own, peer, _, amount, _), flow in paid for (writer, named, way, moved, _), other in ids.items()
             if way == "贷" and (writer, named, moved) == (peer, own, amount)]
    alone = {pair: pair_assessed.prove(cid, *pair) for pair in pairs}
    assert len(pairs) >= 7 and {held.path or held.reason for held in alone.values()} > {pair_assessed.BOTH_PATH}
    monkeypatch.setattr(pair_assessed, "SHARE_ROWS", share)
    # A row that is no payment, and one no longer there, are refused beside the others.
    odd = [(pairs[0][1], pairs[0][0]), (pairs[0][0], 10 ** 9)]
    together = dict(pair_assessed.prove_all(cid, [*pairs, *odd, pairs[0]]))
    assert {pair: together.pop(pair).reason for pair in odd} == dict.fromkeys(odd, "pair_shape_unsupported")
    assert together == alone


def test_a_case_changed_while_its_pairs_were_read_answers_none_of_them(client, make_case, monkeypatch):
    cid = make_case("Synthetic changed under way")
    flows = [int(register(client, cid, book(f"{own}.csv", _ledger(own, [move]), head=HEAD))["rows"][3]["flow_id"])
             for own, move in ((A, P), (B, R))]
    assert pair_assessed.prove(cid, *flows).path == pair_assessed.BOTH_PATH
    revisions = itertools.count()
    monkeypatch.setattr(pair_assessed.mirror_pairs, "_model_revision", lambda case_id: str(next(revisions)))
    [(_, held)] = pair_assessed.prove_all(cid, [tuple(flows)])
    assert held.reason == "pair_unread_unchecked" and not held.path


def _two_proved(client, make_case):
    """A pays B, and five days later C: two pairs of one case, each proved alone."""
    cid, later = make_case("Synthetic answers under way"), "2041-03-20 10:00:0"
    books = {A: [P, (later + "0", C, -57)], B: [R], C: [(later + "4", A, 57)]}
    ids = {(own, amount): int(register(client, cid, book(f"{own}.csv", _ledger(own, moves), head=HEAD))["rows"][n + 3]["flow_id"])
           for own, moves in books.items() for n, (_, _, amount) in list(enumerate(moves))[-1:]}
    first = db.q_raw("select id from flows where case_id=? and self_account=? and amount=43", [cid, A])[0]["id"]
    pairs = [(first, ids[B, 43]), (ids[A, -57], ids[C, 57])]
    assert [pair_assessed.prove(cid, *pair).path for pair in pairs] == [pair_assessed.BOTH_PATH] * 2
    return cid, pairs


def _tell_apart(client, cid, pair):
    [group] = mirror_pairs.rule_groups(cid, pair) or mirror_pairs.groups_for_rows(cid, pair)
    response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": list(map(str, pair)), "verdict": "separate", "scope": "pair",
        "analysis_revision": client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]})
    assert response.status_code == 200, response.text


def test_a_pair_the_user_tells_apart_between_two_shares_is_not_proved(client, make_case, monkeypatch):
    cid, pairs = _two_proved(client, make_case)
    monkeypatch.setattr(pair_assessed, "SHARE_ROWS", 1)
    answers = pair_assessed.prove_all(cid, pairs)
    done, held = next(answers)
    assert held.path == pair_assessed.BOTH_PATH
    [other] = set(pairs) - {done}
    _tell_apart(client, cid, other)
    [(pair, held)] = answers
    assert pair == other and held == pair_assessed.prove(cid, *other) and held.reason == "pair_shape_unsupported"


def test_a_pair_the_user_tells_apart_while_its_share_is_read_leaves_the_share_unanswered(client, make_case, monkeypatch):
    cid, pairs = _two_proved(client, make_case)
    proved, told = pair_assessed._proved, []

    def answered_meanwhile(read, pair):
        held = proved(read, pair)
        if not told:
            told.append(_tell_apart(client, cid, pair))
        return held

    monkeypatch.setattr(pair_assessed, "_proved", answered_meanwhile)
    assert [held.reason for _, held in pair_assessed.prove_all(cid, pairs)] == ["pair_unread_unchecked"] * 2


def test_a_record_with_no_own_account_refuses_its_own_pair_only(client, make_case):
    cid, pairs = _two_proved(client, make_case)
    alone = pair_assessed.prove(cid, *pairs[0])
    with db.transaction():
        db.con().execute("update flows set self_account=null where case_id=? and id=?", [cid, pairs[1][1]])
    together = dict(pair_assessed.prove_all(cid, pairs))
    assert together == {pairs[0]: alone, pairs[1]: pair_assessed.prove(cid, *pairs[1])}
    assert alone.path == pair_assessed.BOTH_PATH and not together[pairs[1]].path
