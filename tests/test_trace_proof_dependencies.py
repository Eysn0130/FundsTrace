"""Only the original book and its complete competition can establish a trace."""
from decimal import Decimal

import pytest

from app import account_keys
from app.services import tracing
from test_cross_source_support import withdraw
from test_mirror_closed_side_rule import _reopen
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace
from test_trace_direction_contradicted import _book
from test_trace_retained_until import _ROWS, _start
from test_trace_route_split_block import _FORCED, _LATER
from test_trace_unposted_competition import _add, _gap, _main, _matched, _step


@pytest.mark.parametrize("opening", ["absent", "tied", "broken"])
def test_two_visible_entries_alone_cannot_discard_a_closing_printed_block(client, make_case, database, opening):
    cid = make_case()
    # The receipt is last on paper, first in time. In the third case the
    # extra cent breaks the printed reading but not the chronological one.
    prior = [("08:00:00", C, "出", "2.00", "1.00"), ("08:00:00", E, "出", "1.00", "0.00")]
    end = {"absent": ("10.00", "0.00"), "tied": ("7.00", "3.00"), "broken": ("9.99", "0.01")}
    rows = [("10:00:00", D, "出", "100.00", "0.00"), ("11:00:00", D, "进", "10.00", "10.00"),
            ("12:00:00", E, "出", *end[opening]), *(prior if opening == "tied" else []),
            ("09:00:00", B, "进", "100.00", "100.00")]
    imported(client, cid, _book(*rows), "order.csv")
    _main(client, cid)
    ids = rows_by(client, cid)
    credit, debit = ids[B, A, "100.00"], ids[A, D, "100.00"]
    if opening != "broken":
        client.post("/api/track", json={"case_id": cid, "flow_ids": [int(credit)]}).raise_for_status()
        client.post("/api/main-accounts", json={"case_id": cid, "account": D}).raise_for_status()
        assert graph(client, cid)["tracked_ids"] == [int(credit)]
    for anchor, other, direction in ((credit, debit, "target"), (debit, credit, "source")):
        item = trace(client, cid, anchor, direction, x=1)
        if opening == "broken":
            assert item["picked_ids"] == [other]
        else:
            assert item["decision"] == {"status": "pending", "rule": "order_unknown"}
            assert not item["picked_ids"]
            _reopen(database)
            assert "proof" not in _step(client, cid, anchor)


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("intact", [True, False])
def test_adjacent_amounts_can_change_order_with_an_outside_witness(client, make_case, database, reverse, intact):
    # Time order: 100 -> 0 -> 110 -> 100. The printed block can
    # alternatively end with the receipt. A one-cent difference rules
    # out that reading while leaving all the time links intact.
    cid = make_case()
    tail = ("10.00", "100.00") if intact else ("9.99", "100.01")
    paper = [("11:00:00", C, "进", "110.00", "110.00"), ("12:00:00", E, "出", *tail),
             ("10:00:00", D, "出", "100.00", "0.00"), ("09:00:00", B, "进", "100.00", "100.00")]
    imported(client, cid, _book(*(paper[::-1] if reverse else paper)), "printed.csv")
    _main(client, cid)
    ids = rows_by(client, cid)
    credit, debit = ids[B, A, "100.00"], ids[A, D, "100.00"]
    client.post("/api/track", json={"case_id": cid, "flow_ids": [int(credit)]}).raise_for_status()
    client.post("/api/main-accounts", json={"case_id": cid, "account": D}).raise_for_status()
    _reopen(database)
    if intact:
        assert graph(client, cid)["tracked_ids"] == [int(credit)]
    for anchor, other, role in ((credit, debit, "target"), (debit, credit, "source")):
        result = trace(client, cid, anchor, role, x=1)
        assert result["picked_ids"] == ([] if intact else [other])
        if intact:
            assert result["decision"]["rule"] == "order_unknown"
            assert "proof" not in _step(client, cid, anchor)


@pytest.mark.parametrize("third_party", [False, True])
@pytest.mark.parametrize("explicit", [False, True])
def test_currency_of_a_competing_book_needs_original_support(client, make_case, database, third_party, explicit):
    cid = make_case()
    own = _book(("08:00:00", E, "出", "1.00", "0.00"), ("09:00:00", B, "进", "50.00", "50.00"),
                ("10:00:00", D, "出", "50.00", "0.00"), ("11:00:00", C, "进", "1.00", "1.00"))
    imported(client, cid, own.replace(b"CNY", b"USD"), "usd.csv")
    _main(client, cid)
    ids = rows_by(client, cid)
    credit, debit = ids[B, A, "50.00"], ids[A, D, "50.00"]
    assert trace(client, cid, credit)["picked_ids"] == [debit]
    assert _step(client, cid, credit)["proof"]["certain"] == "50.00"
    account, peer, sign = (C, A, "进") if third_party else (A, C, "出")
    moves = statement(account, ("2026-05-19 09:20:00", peer, sign, "50.00"),
                      ("2026-05-19 09:30:00", peer, "出" if third_party else "进", "50.00"))
    if not explicit:
        moves = moves.replace("交易币种,".encode(), b"").replace(b"CNY,", b"")
    batch = imported(client, cid, moves, "other.csv")["result"]["batch_id"]
    assert database.q_raw("select currency,count(*) n from flows where case_id=? and batch_id=? group by currency",
                          [cid, batch]) == [{"currency": "CNY", "n": 2}]
    for fresh in (True, False):
        if not fresh:
            _reopen(database)
        if explicit:
            assert _step(client, cid, credit)["proof"]["certain"] == "50.00"
        else:
            assert int(debit) not in graph(client, cid)["tracked_ids"]
            assert _step(client, cid, credit)["rule"] == "order_unknown"
    for anchor, other, role in ((credit, debit, "target"), (debit, credit, "source")):
        detail = trace(client, cid, anchor, role)
        assert detail["picked_ids"] == ([other] if explicit else [])
        if not explicit:
            assert "proof" not in _step(client, cid, anchor)
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    _reopen(database)
    assert _step(client, cid, credit)["proof"]["certain"] == "50.00"


@pytest.mark.parametrize("split,backwards,ambiguous", [
    (False, False, True), (False, True, True), (True, False, True), (True, True, True),
    (False, False, False), (True, False, False)])
def test_closing_print_order_vetoes_amount_and_single_order_principal(
        client, make_case, database, split, backwards, ambiguous):
    cid = make_case()
    receipt = [("08:00:00", E, "出", "1.00", "0.00"), ("09:00:00", B, "进", "100.00", "100.00")]
    debits = ([("10:00:00", C, "出", "40.00", "60.00"), ("10:05:00", D, "出", "60.00", "0.00")]
              if split else [("10:00:00", C, "出", "100.00", "0.00")])
    tail = [("11:00:00", D, "进", "10.00", "10.00"),
            ("12:00:00", E, "出", "9.00", "1.00") if ambiguous else ("12:00:00", E, "出", "8.00", "2.00")]
    printed = debits + tail + receipt

    def reconciles(rows):
        return all(Decimal(b[-1]) - Decimal(a[-1]) == Decimal(b[3]) * (1 if b[2] == "进" else -1)
                   for a, b in zip(rows, rows[1:]))

    assert reconciles(receipt + debits + tail)
    assert reconciles(printed) is ambiguous
    imported(client, cid, _book(*(printed[::-1] if backwards else printed)), "order.csv")
    _main(client, cid)
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.00"]
    expected = [ids[A, row[1], row[3]] for row in debits]
    # A visible credit can trigger an automatic step when the recipient becomes a main.
    if ambiguous:
        client.post("/api/track", json={"case_id": cid, "flow_ids": [int(anchor)]}).raise_for_status()
        for row in debits:
            client.post("/api/main-accounts", json={"case_id": cid, "account": row[1]}).raise_for_status()
        automatic = graph(client, cid)
        assert automatic["tracked_ids"] == [int(anchor)]
        assert automatic["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "order_unknown"}]
    detail = trace(client, cid, anchor, x=1)
    if not ambiguous:
        assert detail["picked_ids"] == expected
        assert _step(client, cid, anchor)["proof"]["certain"] == "100.00"
        return
    assert detail["decision"] == {"status": "pending", "rule": "order_unknown"}
    assert not detail["picked_ids"] and not detail["principal"]["targets"]
    assert "posting_order_unknown" in detail["principal"]["reasons"]
    _reopen(database)
    view = graph(client, cid)
    assert view["tracked_ids"] == [int(anchor)] and view["trace_pending"]
    assert "proof" not in _step(client, cid, anchor)
    if not split:
        reverse = trace(client, cid, expected[0], "source")
        assert not reverse["picked_ids"] and reverse["decision"]["rule"] == "order_unknown"
        assert all(not item["targets"] for item in reverse["principal"]["source_candidates"])


@pytest.mark.parametrize("side,direction", [("self", "target"), ("counter", "source")])
def test_spelling_recalls_competition_without_identity_confirmation(client, make_case, database, side, direction):
    cid = make_case()
    credit, debit = _matched(client, cid)
    anchor, picked = (credit, debit) if direction == "target" else (debit, credit)
    assert trace(client, cid, anchor, direction)["picked_ids"] == [picked]
    original = _step(client, cid, anchor)
    row = _gap("09:20:12", "借", owner=A if side == "self" else E, peer=C if side == "self" else A,
               second="09:20:14")
    index = 1 if side == "self" else 3
    row[index] = A[:3] + "-" + A[3:] if side == "self" else A[:4] + " " + A[4:]
    row[index + 1] = "另一户名"
    assert account_keys.spelling_key(row[index]) == A
    batch = _add(client, cid, [row], ["conflicting_time"])
    for cold in (False, True):
        if cold:
            _reopen(database)
        view = graph(client, cid)
        assert view["tracked_ids"] == [int(anchor)]
        assert view["trace_pending"] == [{"anchor_id": anchor, "direction": direction, "reason": "order_unknown"}]
    assert trace(client, cid, anchor, direction)["picked_ids"] == []
    assert withdraw(client, cid, batch) == 200
    assert _step(client, cid, anchor) == original


@pytest.mark.parametrize("kind", ["retained", "split", "equal"])
def test_unrelated_journal_preserves_only_the_local_proof(client, make_case, database, kind):
    cid = make_case()
    if kind == "retained":
        anchor = _start(client, cid, _ROWS)
    else:
        rows = ([*_FORCED[:3], *_LATER, _FORCED[-1]] if kind == "split" else
                [*_FORCED[:2], *_LATER, ("10:00:00", C, "出", "100.03", "0.00")])
        imported(client, cid, _book(*rows), "blocks.csv")
        _main(client, cid)
        anchor = rows_by(client, cid)[B, A, "100.03"]
    trace(client, cid, anchor)
    original = _step(client, cid, anchor)
    tracked = set(graph(client, cid)["tracked_ids"])
    if kind == "retained":
        assert original["until"] == "2026-05-19 11:00:00"
    else:
        assert original["proof"]["certain"] == ("50.03" if kind == "split" else "100.03")
    gaps = [_gap("10:15:00", "借", owner=E, peer=C, status="02"),
            _gap("10:16:00", "借", currency="USD", status="02")]
    batch = _add(client, cid, gaps, ["unknown_status"] * 2)
    for cold in (False, True):
        if cold:
            _reopen(database)
        assert set(graph(client, cid)["tracked_ids"]) == tracked
        assert _step(client, cid, anchor) == original
    principal = trace(client, cid, anchor)["principal"]
    assert "unresolved_source_records" in principal["reasons"] and not principal["targets"]
    if kind == "split":
        assert tracing.route_receipt(cid, 0, anchor, reread=True)["proof"] == original["proof"]
    assert withdraw(client, cid, batch) == 200
    assert _step(client, cid, anchor) == original


def test_spelling_in_a_posted_rival_is_not_a_new_identity_proof(client, make_case, database):
    cid = make_case()
    credit, debit = _matched(client, cid)
    assert trace(client, cid, credit)["picked_ids"] == [debit]
    other = A[:6] + "-" + A[6:]
    # The spelling could be A. Its different holder forbids merging it into A.
    data = _book(("09:23:15", C, "出", "5.00", "0.00")).decode().replace(f"{A},甲", f"{other},另一户名")
    batch = imported(client, cid, data.encode(), "other-ledger.csv")["result"]["batch_id"]
    assert database.q_raw("select raw from account_spelling_matches where case_id=? and account=?",
                          [cid, A]) == [{"raw": other}]
    assert graph(client, cid)["tracked_ids"] == [int(credit)]
    assert trace(client, cid, credit)["decision"]["rule"] == "order_unknown"
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert set(graph(client, cid)["tracked_ids"]) == {int(credit), int(debit)}


@pytest.mark.parametrize("column", ["本方卡号", "对方卡号"])
@pytest.mark.parametrize("status,reason", [("02", "unknown_status"), ("1", "transaction_valid")])
def test_pending_card_can_recall_a_book_even_if_both_account_numbers_differ(
        client, make_case, database, column, status, reason):
    from test_cross_source_support import register
    from test_mirror_second_review import HEAD, book

    cid = make_case()
    card = "6217000099998888"
    own = _book(("08:00:00", E, "出", "1.00", "0.00"), ("09:00:00", B, "进", "50.00", "50.00"),
                ("10:00:00", D, "出", "50.00", "0.00")).decode().splitlines()
    data = "\n".join([own[0] + ",本方卡号", *(line + "," + card for line in own[1:])]) + "\n"
    imported(client, cid, data.encode(), "card.csv")
    _main(client, cid)
    ids = rows_by(client, cid)
    credit, debit = ids[B, A, "50.00"], ids[A, D, "50.00"]
    assert trace(client, cid, credit)["picked_ids"] == [debit]
    gap = _gap("09:25:11", "借", owner=E, peer=C, status=status)
    posted = _gap("14:00:00", "借", owner=E, peer=C, amount="7.00")
    source = register(client, cid, book("card-gap.csv", [[*gap, card[:5] + " " + card[5:]], [*posted, ""]],
                                       head=[*HEAD, "交易日期时间", "交易是否成功", column]))
    assert source["rows"][2]["reason_code"] == reason
    _reopen(database)
    assert graph(client, cid)["tracked_ids"] == [int(credit)]
    assert trace(client, cid, credit)["picked_ids"] == []
    assert withdraw(client, cid, source) == 200
    assert set(graph(client, cid)["tracked_ids"]) == {int(credit), int(debit)}


def test_adding_a_card_later_rechecks_earlier_steps_on_both_import_and_withdrawal(client, database, make_case):
    from test_cross_source_support import register
    from test_mirror_second_review import HEAD, book
    from test_proven_destinations import NAMES
    from test_trace_stale_export import _files, _usable

    cid = make_case()
    credit, debit = _matched(client, cid)
    card = "6217000099998888"
    gaps = [[*_gap(f"09:2{i}:11", sign, owner=E, peer=C), card] for i, sign in enumerate(("贷", "借"))]
    register(client, cid, book("separate.csv", gaps, head=[*HEAD, "交易日期时间", "交易是否成功", "对方卡号"]))
    assert trace(client, cid, credit)["picked_ids"] == [debit]
    before = graph(client, cid)
    day = ["2026-08-19 08:00:00", A, NAMES[A], E, NAMES[E], "借", "1.00", "0.00", "CNY",
           "SYN-NEW", "转账", "", card]
    support = register(client, cid, book("card.csv", [day], head=[*HEAD, "本方卡号"]))
    assert graph(client, cid)["tracked_ids"] == [int(credit)]
    _reopen(database)
    assert all(r.status_code == 409 for r in _files(client, cid, before, bound=True).values())
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    current = graph(client, cid)
    assert current["tracked_ids"] == [int(credit)]
    assert current["trace_pending"] == [{"anchor_id": credit, "direction": "target", "reason": "order_unknown"}]
    _usable(client, cid, current, 1)
    assert withdraw(client, cid, support) == 200
    _reopen(database)
    assert set(graph(client, cid)["tracked_ids"]) == set(before["tracked_ids"])
    assert _step(client, cid, credit)["proof"]["certain"] == "50.00"


def test_a_shared_card_is_not_a_link_to_every_entry_of_the_other_book(client, database, make_case):
    from test_cross_source_support import register
    from test_mirror_second_review import HEAD, book
    from test_proven_destinations import NAMES

    cid = make_case()
    card = "6217000099998888"
    own = _book(("08:00:00", E, "出", "1.00", "0.00"), ("09:00:00", B, "进", "50.00", "50.00"),
                ("10:00:00", D, "出", "50.00", "0.00"), ("11:00:00", C, "进", "1.00", "1.00"))
    register(client, cid, ("main.csv", ("\n".join(row + "," + (card if i else "本方卡号")
                                                  for i, row in enumerate(own.decode().splitlines())) + "\n").encode()))
    _main(client, cid)
    ids = rows_by(client, cid)
    credit, debit = ids[B, A, "50.00"], ids[A, D, "50.00"]
    day = ["2026-08-19 08:00:00", E, NAMES[E], C, NAMES[C], "借", "1.00", "0.00", "CNY",
           "SYN-NEW", "转账", "", card]
    register(client, cid, book("holder.csv", [day], head=[*HEAD, "本方卡号"]))
    assert trace(client, cid, credit)["picked_ids"] == [debit]
    for written, unit, competes in (("", "CNY", False), (card, "CNY", True), (card, "USD", False)):
        gap = _gap("09:25:11", "借", owner=E, peer=C, status="02", currency=unit)
        filler = _gap("16:00:11", "借", owner=E, peer=C, amount="7.00")
        batch = register(client, cid, book("extra.csv", [[*gap, written], [*filler, ""]],
                                          head=[*HEAD, "交易日期时间", "交易是否成功", "本方卡号"]))
        _reopen(database)
        assert trace(client, cid, credit)["picked_ids"] == ([] if competes else [debit])
        assert withdraw(client, cid, batch) == 200
        assert set(graph(client, cid)["tracked_ids"]) == {int(credit), int(debit)}


def test_later_posting_cannot_erase_the_earlier_order_dispute(client, make_case):
    cid = make_case()
    # The first five rows close in both orders. The sixth only follows the
    # clock reading. It cannot supply order evidence for the earlier window.
    rows = [("10:00:00", C, "出", "100.00", "0.00"), ("11:00:00", D, "进", "10.00", "10.00"),
            ("12:00:00", E, "出", "9.00", "1.00"), ("08:00:00", E, "出", "1.00", "0.00"),
            ("09:00:00", B, "进", "100.00", "100.00"), ("13:00:00", E, "进", "2.00", "3.00")]
    imported(client, cid, _book(*rows), "later.csv")
    _main(client, cid)
    credit = rows_by(client, cid)[B, A, "100.00"]
    step = trace(client, cid, credit, x=1)
    assert not step["picked_ids"] and step["decision"]["rule"] == "order_unknown"
    assert not step["principal"]["targets"] and "posting_order_unknown" in step["principal"]["reasons"]


def test_missing_party_does_not_certify_a_full_share(client, make_case):
    cid = make_case()
    credit, debit = _matched(client, cid)
    assert trace(client, cid, credit)["picked_ids"] == [debit]
    assert _step(client, cid, credit)["proof"]["certain"] == "50.00"
    gap = _gap("09:25:11", "借", peer=C)
    gap[1] = ""
    source = _add(client, cid, [gap], ["missing_identity"])
    step = _step(client, cid, credit)
    assert not (step.get("proof") or {}).get("certain")
    assert withdraw(client, cid, source) == 200
    assert _step(client, cid, credit)["proof"]["certain"] == "50.00"
