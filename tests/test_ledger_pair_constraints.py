"""A later balance witness must not unite payments the user told apart through the other book."""
from app import account_identity, same_side_pairs
from test_card_account_alias import CARD, LI, PAYER, ZHANG, _payee
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_identity import COUNTERS
from test_ledger_mirror_pairs import listing
from test_mirror_pair_naming import name_pair
from test_mirror_pending_groups import export_import
from test_mirror_recheck_fixes import edges, modal_groups, track_all
from test_same_side_pending import _decide

ACCOUNT_PAYMENT = ("account.csv", PAYER[1].replace(CARD.encode(), LI.encode()))
PRINTED = ("printed.csv", ACCOUNT_PAYMENT[1].replace(LI.encode(), (LI[:4] + "-" + LI[4:]).encode()))
OPENING = ("earlier.csv", PAYER[1].splitlines(keepends=True)[0] +
           f"2026-01-02 09:00:00,{ZHANG},张三,{COUNTERS[4]},丁,贷,1000.00,1000.00,SYN-IN-123\n".encode())


def _add(client, cid, book):
    source = register(client, cid, book)
    assert account_identity.wait_idle(30)
    return source


def _answer(client, cid, payer, payee, verdict):
    graph = track_all(client, cid)
    group = next(group for group in modal_groups(client, cid, payer)
                 if {payer, payee} <= set(group["member_ids"]))
    response = name_pair(client, cid, group, payer, payee, verdict, graph["analysis_revision"])
    assert response.status_code == 200, response.text
    assert account_identity.wait_idle(30)


def _payments(rows):
    # Package import assigns fresh IDs. Identify each of the three source observations as written.
    rows = [row for row in rows if row["amount"] == "100.00"]
    assert len(rows) == 3
    by_ends = {(row["raw_self_account"], row["raw_payee_account"]): row["id"] for row in rows}
    return by_ends[ZHANG, LI], by_ends[ZHANG, CARD], by_ends[LI, LI]


def _check(client, cid, *, opening):
    assert account_identity.wait_idle(30)
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    graph = track_all(client, cid)
    assert graph["ledgers_unread"] is None
    assert (stats["flows"], stats["funds"]["observation_count"], stats["amount_totals"]) == (
        2 + opening, 3 + opening, [{"currency": "CNY", "amount": "1200.00" if opening else "200.00"}])
    assert edges(graph) == ([(1, "1000.00"), (2, "200.00")] if opening else [(2, "200.00")])
    rows = {row["id"]: row for row in listing(client, cid)["items"]}
    p1, p2, q = _payments(rows.values())
    assert all(row["same_side_kept_id"] is None for row in rows.values())
    assert {(key, row["mirror_role"], row["mirror_peer_id"]) for key, row in rows.items()
            if row["mirror_role"]} == {(p2, "kept", q), (q, "folded", p2)}
    for payer, verdict in ((p1, "separate"), (p2, "same")):
        [answer] = [group for group in modal_groups(client, cid, payer) if set(group["member_ids"]) == {payer, q}]
        assert answer["verdict"] == verdict and not answer["facts"].get("dormant")


def test_a_ledger_fold_cannot_reverse_a_mirror_separation(client, database, make_case):
    cid = make_case()
    for book in (ACCOUNT_PAYMENT, PAYER, _payee(card=False)):
        _add(client, cid, book)
    p1, p2, q = _payments(listing(client, cid)["items"])
    _answer(client, cid, p1, q, "separate")
    _answer(client, cid, p2, q, "same")
    _check(client, cid, opening=False)
    earlier = _add(client, cid, OPENING)
    _check(client, cid, opening=True)
    cold_reopen(database)
    account_identity.ensure_all()
    _check(client, cid, opening=True)
    _, restored = export_import(client, cid)
    _check(client, restored, opening=True)
    assert withdraw(client, cid, earlier) == 200
    _check(client, cid, opening=False)


def test_changing_a_mirror_answer_releases_and_reinstates_the_veto(client, make_case):
    # Two spellings of the same account. Unlike a card alias, neither answer changes the account key.
    cid = make_case()
    p1, p2, q = [str(_add(client, cid, book)["rows"][2]["flow_id"])
                 for book in (ACCOUNT_PAYMENT, PRINTED, _payee(card=False))]
    _answer(client, cid, p1, q, "separate")
    _answer(client, cid, p2, q, "same")
    _add(client, cid, OPENING)

    def roles(count=3, total="1200.00"):
        assert account_identity.wait_idle(30)
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert (stats["flows"], stats["amount_totals"]) == (count, [{"currency": "CNY", "amount": total}])
        return {row["id"]: (row["same_side_kept_id"], row["mirror_peer_id"])
                for row in listing(client, cid)["items"] if row["amount"] == "100.00"}

    split = {p1: (None, None), p2: (None, q), q: (None, p2)}
    assert roles() == split
    _answer(client, cid, p2, q, "separate")
    # The two debits can now be copies. Both are distinct from the receipt.
    assert roles() == {p1: (p2, None), p2: (p2, None), q: (None, None)}
    _answer(client, cid, p2, q, "same")
    assert roles() == split
    # Change the first answer instead. Its new match supersedes the second,
    # and the two compatible exports now count once with their receipt.
    _answer(client, cid, p1, q, "same")
    assert roles(2, "1100.00") == {p1: (p2, None), p2: (p2, q), q: (None, p2)}


def test_withdrawing_a_same_side_answer_on_the_other_book_releases_the_ledger_fold(client, make_case):
    cid = make_case()
    p1, p2 = [str(_add(client, cid, book)["rows"][2]["flow_id"]) for book in (ACCOUNT_PAYMENT, PRINTED)]
    receipts = ("receipts.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号\n"
                                 f"2026-01-02 10:00:30,{LI},{ZHANG},贷,100.00,SYN-1-23\n"
                                 f"2026-01-02 10:00:30,{LI},{ZHANG},贷,100.00,SYN123\n").encode())
    source = _add(client, cid, receipts)
    q1, q2 = [str(source["rows"][n]["flow_id"]) for n in (2, 3)]
    _answer(client, cid, p1, q1, "separate")
    _answer(client, cid, p2, q2, "same")
    pair = [("receipts.csv", 2), ("receipts.csv", 3)]
    _decide(client, cid, pair, "same").raise_for_status()
    _add(client, cid, OPENING)

    def copies():
        assert account_identity.wait_idle(30)
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert (stats["flows"], stats["amount_totals"]) == (3, [{"currency": "CNY", "amount": "1200.00"}])
        return {row["id"]: row["same_side_kept_id"] for row in listing(client, cid)["items"]
                if row["same_side_kept_id"]}

    assert copies() == {q1: q1, q2: q1}
    _decide(client, cid, pair, "open").raise_for_status()
    assert copies() == {p1: p2, p2: p2}
    _decide(client, cid, pair, "same").raise_for_status()
    assert copies() == {q1: q1, q2: q1}


def test_opposite_books_share_constraints_but_not_representatives():
    # Two already judged copies on each book, two proposed ledger joins and
    # an unrelated third join. Neither half sees the contradiction alone.
    folds = [(1, 1), (2, 1), (5, 5), (6, 5)]
    legs = [(2, 2), (3, 2), (4, 4), (5, 4), (7, 7), (8, 7)]
    apart = same_side_pairs._Apart()
    mirror = [(1, 4, "same"), (3, 6, "separate")]
    _, blocked = same_side_pairs._ledger_components(folds, legs, apart, mirror)
    assert blocked == {1, 2, 3, 4, 5, 6}
    # Two different confirmed receipts must not displace one another either.
    _, blocked = same_side_pairs._ledger_components(folds, legs, apart, [(1, 4, "same"), (3, 9, "same")])
    assert blocked == {1, 2, 3, 4, 5, 6}
    proposed, blocked = same_side_pairs._ledger_components(folds, legs, apart, [(1, 4, "same"), (3, 6, "same")])
    assert not blocked
    assert proposed == {1: 1, 2: 1, 3: 1, 4: 5, 5: 5, 6: 5, 7: 7, 8: 7}
    apart.add_clique("group", {1: 1, 2: 1, 3: 3})
    _, blocked = same_side_pairs._ledger_components(folds, legs, apart, [(1, 4, "same"), (3, 6, "same")])
    assert blocked == {1, 2, 3, 4, 5, 6}
