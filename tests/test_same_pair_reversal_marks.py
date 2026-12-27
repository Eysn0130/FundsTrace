"""The two-ledger rules read S0's reversal marks only (F69; ruling on the review of daa92cb, 2026-12-05).

A pays B 20.00 at 08:00:09 (A's ledger). B's ledger is varied. Expected values are worked from the rows:

- named: B pays A 20.00 at 08:00:05 (SYN-B0) and books 20.00 back at 08:00:15 typed 转账冲正 naming SYN-B0.
  S0 proves the pair (reversal_pair): neither is booked, both leave the candidates; A's payment stands
  alone. 1 payment, 20.00, no dot.
- unnamed: the same 转账冲正 naming nothing. It says it is a reversal and SYN-B0 is the one payment to A
  before it, so S0 pairs them as well (maintainer, 2026-12-24). 1 payment, 20.00, no dot.
- returned: the same, but SYN-B0 paid C. B's balance is exactly what it was before SYN-B0, so whatever party the 冲正
  names, neither moved money (ruling of 2026-12-27). 1 payment, 20.00, no dot.
- unproven: as returned, but B writes no balance. S0 finds no original, so the mark only says that it is in doubt.
  With local serials nothing proves it A's payment 6 seconds away: 3 records counted, 60.00, one dot. With a
  common clearing reference it is that payment, as any other receipt would be: 2 records, 40.00, no dot.
- compete: B books an ordinary 20.00 from A at 08:00:39 and a 转账冲正 of 20.00 from A at 08:00:49 that
  S0 cannot pair. With local serials the three wait together: 60.00, one dot. With a common clearing
  reference A's payment folds with the receipt it names, and the reversal is booked by itself: 2 records, 40.00,
  no dot. Until v38 the mark alone kept that fold from being made (60.00, one dot): an undecided mark
  must not change what is counted.
- lookalike: B's receipt at 08:00:39 says 撤销预约原交易流水号：SYN-A1. 撤销 of a 预约 (an appointment) is
  no transaction's reversal for S0. With local serials only the two records wait, 40.00. With a
  common clearing reference the rule folds them: 1 payment, 20.00, no dot (bb7adb4's own summary recognition read it as a
  reversal: 2, 40.00, a dot; after the merge that recognition was already unreachable, now it is gone).

Carriers: each ledger alone, both in one ZIP or both in a directory, in either import order.
"""
import json

import pytest

from test_cross_source_support import register
from test_folder_evidence import complete as folder_complete, preview as folder_preview
from test_ledger_mirror_pairs import track_all

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号,交易类型,摘要\n"
A_ROW = "2041-03-02 08:00:09,SYN-A-0001,合成甲,SYN-B-0002,合成乙,借,20.00,100.00,SYN-A1,转账,"


def _book(name, *rows):
    return name, (HEAD + "".join(row + "\n" for row in rows)).encode()


def _clearing(book, *references):
    """Add only the transfers' independent orders. A competing reversal has no order."""
    name, blob = book
    header, *rows = blob.decode().splitlines()
    lines = [header + ",参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号"]
    for row, order in zip(rows, references, strict=True):
        lines.append(row + (f",SYN-BANK,SYN-CLEAR,SYN-PAY,{order}" if order else ",,,,"))
    return name, ("\n".join(lines) + "\n").encode()


A = _book("a.csv", A_ROW)
B_PAYS = "2041-03-02 08:00:05,SYN-B-0002,合成乙,SYN-A-0001,合成甲,借,20.00,80.00,SYN-B0,转账,"
SCENES = {
    "named": (_book("b.csv", B_PAYS, "2041-03-02 08:00:15,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,100.00,"
                                     "SYN-B1,转账冲正,冲正原交易流水号：SYN-B0"), (1, "20.00", 0)),
    "unnamed": (_book("b.csv", B_PAYS, "2041-03-02 08:00:15,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,100.00,"
                                       "SYN-B1,转账冲正,"), (1, "20.00", 0)),
    "returned": (_book("b.csv", B_PAYS.replace("SYN-A-0001,合成甲", "SYN-C-0003,合成丙"), "2041-03-02 08:00:15,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,100.00,"
                                        "SYN-B1,转账冲正,"), (1, "20.00", 0)),
    "unproven": (_book("b.csv", B_PAYS.replace("SYN-A-0001,合成甲", "SYN-C-0003,合成丙").replace(",80.00,", ",,"),
                       "2041-03-02 08:00:15,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,,SYN-B1,转账冲正,"), (3, "60.00", 1)),
    "compete": (_book("b.csv", "2041-03-02 08:00:39,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,120.00,SYN-A1,转账,",
                      "2041-03-02 08:00:49,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,140.00,SYN-B2,转账冲正,"),
                (3, "60.00", 1)),
    "lookalike": (_book("b.csv", "2041-03-02 08:00:39,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,120.00,SYN-A1,转账,"
                                 "撤销预约原交易流水号：SYN-A1"), (1, "20.00", 0)),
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


@pytest.mark.parametrize("scene", ["named", "unnamed", "returned", "unproven", "lookalike"])
def test_summary_description_keeps_proven_and_unproven_reversals_apart(client, make_case, scene):
    (name, raw), expected = SCENES[scene]
    text = raw.decode().replace(",摘要\n", ",摘要描述\n")
    text = text.replace(",转账冲正,冲正", ",转账,冲正").replace(",转账冲正,\n", ",转账,转账冲正\n")
    book = (name, text.encode())
    own = A
    if scene == "lookalike":
        own = _clearing(A, "SYN-ORDER-907")
        book = _clearing(book, "SYN-ORDER-907")
    cid = make_case(f"Synthetic description reversal {scene}")
    _carry(client, cid, "single", own, book)
    assert _state(client, cid) == expected


@pytest.mark.parametrize("b_first", [False, True])
@pytest.mark.parametrize("carrier", ["single", "zip", "directory"])
@pytest.mark.parametrize("scene", SCENES)
def test_the_rules_read_only_s0s_marks_in_every_carrier_and_order(client, make_case, carrier, scene, b_first):
    book, expected = SCENES[scene]
    cid = make_case(f"Synthetic reversal marks {scene} {carrier} {b_first}")
    _carry(client, cid, carrier, *((book, A) if b_first else (A, book)))
    assert _state(client, cid) == ((2, "40.00", 1) if scene == "lookalike" else expected)
    if scene in {"lookalike", "compete", "returned"}:
        # In both controls an ordinary receipt now has sufficient proof, and
        # the additional unproved reversal does not keep it from folding. Of
        # "returned" the reference says that B's row is A's payment: it moved
        # money of its own, and SYN-B0 to C stays.
        a = _clearing(A, "SYN-ORDER-907")
        orders = {"compete": ["SYN-ORDER-907", ""], "returned": ["", "SYN-ORDER-907"]}.get(scene, ["SYN-ORDER-907"])
        b = _clearing(book, *orders)
        scoped = make_case(f"Synthetic clearing reversal marks {scene} {carrier} {b_first}")
        _carry(client, scoped, carrier, *((b, a) if b_first else (a, b)))
        assert _state(client, scoped) == ((2, "40.00", 0) if scene in {"compete", "returned"} else expected)


@pytest.mark.parametrize("b_first", [False, True])
@pytest.mark.parametrize("kind", ["转账", "转账冲正"])
def test_an_undecided_mark_folds_on_the_evidence_any_record_folds_on(client, make_case, kind, b_first):
    a = _clearing(A, "SYN-ORDER-907")
    b = _clearing(_book("b.csv", "2041-03-02 08:00:15,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,120.00,"
                                 f"SYN-B1,{kind},"), "SYN-ORDER-907")
    cid = make_case(f"Synthetic marked receipt {kind} {b_first}")
    _carry(client, cid, "single", *((b, a) if b_first else (a, b)))
    assert _state(client, cid) == (1, "20.00", 0)


@pytest.mark.parametrize("kind", ["转账", "转账冲正"])
def test_an_undecided_mark_leaves_the_balance_chain_whole(client, make_case, kind):
    from app import db
    from app.balance_chain import _member
    rows = [f"2041-03-02 08:0{at}:00,SYN-B-0002,合成乙,SYN-C-{at},合成丙,贷,{amount}.00,{balance}.00,SYN-B{at},"
            f"{kind if at == 3 else '转账'}," for at, amount, balance in
            ((1, 10, 110), (2, 20, 130), (3, 30, 160), (4, 40, 200), (5, 50, 250))]
    cid = make_case(f"Synthetic chain across a mark {kind}")
    register(client, cid, _book("b.csv", *rows))
    [member] = db.q("select distinct source_id,member_path from import_records where case_id=?", [cid])
    marks = db.q("select 1 from import_records where case_id=? and contains(details_json,'reversal_role')", [cid])
    assert bool(marks) == (kind == "转账冲正")
    scopes, breaks, segments = _member(cid, member["source_id"], member["member_path"])
    assert (len(scopes), breaks, len(segments)) == (5, set(), 1)
    assert len({scope for found in scopes.values() for scope, _ in found}) == 1


def test_a_proven_pair_leaves_the_candidates_with_both_records(client, make_case):
    """Both records of a proven pair leave, never one of them. S0 books neither record of a pair it proves,
    so the state is written here as a former record that kept both as flows would carry it: B's 20.00
    receipt from A at 08:00:15 marked the proven reversal of B's 20.00 payment to A at 08:00:05 (its pair
    row), the payment itself unmarked. A also holds both transfers: its payment at 08:00:09 and its receipt
    from B at 08:00:03. Neither of B's records is a candidate: 4 records, 80.00, no dot. Before this change
    only the marked receipt left and B's payment folded with A's receipt by the 120-second rule: 3, 60.00."""
    from app import db, mirror_pairs
    a = _book("a.csv", "2041-03-02 08:00:03,SYN-A-0001,合成甲,SYN-B-0002,合成乙,贷,20.00,120.00,SYN-B0,转账,", A_ROW)
    b = _book("b.csv", B_PAYS, "2041-03-02 08:00:15,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,100.00,SYN-A1,转账,")
    cid = make_case("Synthetic proven pair kept as flows")
    register(client, cid, a)
    register(client, cid, b)
    assert _state(client, cid) == (4, "80.00", 2)
    cid = make_case("Synthetic two independent clearing orders")
    register(client, cid, _clearing(a, "SYN-ORDER-124", "SYN-ORDER-907"))
    upload = register(client, cid, _clearing(b, "SYN-ORDER-124", "SYN-ORDER-907"))
    assert _state(client, cid) == (2, "40.00", 0)
    reversal = upload["rows"][3]
    assert (upload["rows"][2]["source_row"], reversal["source_row"]) == (2, 3)
    db.x("update import_records set details_json=json_merge_patch(details_json, ?) where case_id=? and source_id=? "
         "and source_row=3", [json.dumps({"reversal_role": "reversal", "reversal_pair_row": "2"}), cid,
                              upload["source_id"]])
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert _state(client, cid) == (4, "80.00", 0)


def test_a_mark_without_a_shared_number_neither_folds_nor_stops_the_fold_beside_it(client, make_case):
    """A's payment and B's plain receipt name one order; B also books a marked receipt that names nothing."""
    cid = make_case("Synthetic mark beside a proven pair")
    _carry(client, cid, "single", _clearing(A, "SYN-ORDER-907"), _clearing(SCENES["compete"][0], "SYN-ORDER-907", ""))
    assert _state(client, cid) == (2, "40.00", 0)
    alone = make_case("Synthetic mark alone near a payment")
    marked = _book("b.csv", "2041-03-02 08:00:15,SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,20.00,120.00,SYN-B1,转账冲正,")
    _carry(client, alone, "single", A, marked)
    assert _state(client, alone) == (2, "40.00", 1)


@pytest.mark.parametrize("b_first", [False, True])
def test_a_reversal_repeating_the_receipts_number_leaves_that_receipt_its_pair(client, make_case, b_first):
    a = _clearing(A, "SYN-ORDER-907")
    b = _clearing(SCENES["compete"][0], "SYN-ORDER-907", "SYN-ORDER-907")
    cid = make_case(f"Synthetic mark repeating a number {b_first}")
    _carry(client, cid, "single", *((b, a) if b_first else (a, b)))
    assert _state(client, cid) == (2, "40.00", 0)


def _whole_books(paid, received):
    """Both ledgers with running balances and one posting with a third party at each end of the day."""
    books = []
    for name, own, peer, sign, rows in (("a.csv", "SYN-A-0001,合成甲", "SYN-B-0002,合成乙", -1, paid),
                                        ("b.csv", "SYN-B-0002,合成乙", "SYN-A-0001,合成甲", 1, received)):
        balance, lines = 1000, [HEAD.strip() + ",参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号"]
        for clock, serial, kind, order in (("06:00:00", f"SYN-{name}-1", None, ""), *rows, ("20:00:00", f"SYN-{name}-2", None, "")):
            amount = 7 if kind is None else 20 * sign
            balance += amount
            lines.append(f"2041-03-02 {clock},{own},{peer if kind else 'SYN-C-0003,合成丙'},{'贷' if amount > 0 else '借'},"
                         f"{abs(amount)}.00,{balance}.00,{serial},{kind or '转账'},"
                         + (f",SYN-BANK,SYN-CLEAR,SYN-PAY,{order}" if order else ",,,,"))
        books.append((name, ("\n".join(lines) + "\n").encode()))
    return books


# The four postings with third parties are 28.00 in every scene.
@pytest.mark.parametrize("b_first", [False, True])
@pytest.mark.parametrize("scene,paid,received,expected", [
    # The payment's number stands on the marked receipt five minutes on: it folds with no other receipt.
    ("reference_far", [("08:00:00", "SYN-PA1", "转账", "SYN-X-1")],
     [("08:00:06", "SYN-RB1", "转账", ""), ("08:05:00", "SYN-RB2", "转账冲正", "SYN-X-1")], (7, "88.00", 1)),
    ("serial_far", [("08:00:00", "SYN-PA1", "转账", "")],
     [("08:00:06", "SYN-RB1", "转账", ""), ("08:05:00", "SYN-PA1", "转账冲正", "")], (7, "88.00", 1)),
    # The marked receipt answers the second payment by time alone: these two wait, the first pair folds.
    ("a_proven_pair_beside", [("08:00:00", "SYN-PA1", "转账", "SYN-X-1"), ("08:01:00", "SYN-PA2", "转账", "SYN-X-2")],
     [("08:00:06", "SYN-RB1", "转账", "SYN-X-1"), ("08:01:06", "SYN-RB2", "转账冲正", "")], (7, "88.00", 1)),
    # Each book marks another of the two payments: neither unmarked record is the other's by time.
    ("a_mark_in_each_book", [("08:00:00", "SYN-PA1", "转账", ""), ("08:01:50", "SYN-PA2", "转账冲正", "")],
     [("08:00:06", "SYN-RB1", "转账冲正", ""), ("08:01:56", "SYN-RB2", "转账", "")], (8, "108.00", 1)),
    # One local serial is no proof while either book marks a record beside the two.
    ("a_serial_pair_beside", [("08:00:00", "SYN-S1", "转账", ""), ("08:01:00", "SYN-PA2", "转账冲正", "")],
     [("08:00:06", "SYN-S1", "转账", ""), ("08:01:06", "SYN-RB2", "转账冲正", "")], (8, "108.00", 1)),
    ("a_serial_pair_across", [("08:00:00", "SYN-S1", "转账", ""), ("08:01:50", "SYN-PA2", "转账冲正", "")],
     [("08:00:06", "SYN-RB1", "转账冲正", ""), ("08:01:56", "SYN-S1", "转账", "")], (8, "108.00", 1)),
    ("one_serial", [("08:00:00", "SYN-PA1", "转账", "")], [("08:00:06", "SYN-PA1", "转账冲正", "")], (5, "48.00", 0)),
    ("time_alone", [("08:00:00", "SYN-PA1", "转账", "")], [("08:00:06", "SYN-RB1", "转账冲正", "")], (6, "68.00", 1))])
def test_a_marked_receipt_folds_and_forbids_by_its_numbers_only(client, make_case, scene, paid, received, expected, b_first):
    cid = make_case(f"Synthetic marked receipt {scene} {b_first}")
    books = _whole_books(paid, received)
    _carry(client, cid, "single", *(books[::-1] if b_first else books))
    assert _state(client, cid) == expected
