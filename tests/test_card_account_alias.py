"""A card and its account are one account when a source shows them together (F34).

Zhang San's ledger (account 6217000000000001) pays 100 to Li Si's card 6222000011112222. Li Si's own
ledger books the receipt on her account 6230000000000002, 30 seconds later. When that ledger also states
her own card beside her own account, the card belongs to the account and the canvas draws one Li Si
node even before the user identifies the two records as one transfer. Without that column nothing ties the card to the
account but the name: the two records count as recorded and wait for judgment with a yellow dot,
instead of silently counting twice. A card a source ties to two accounts ties it to neither. All numbers
and names are synthetic.
"""
import pytest

from test_cross_source_support import register
from test_ledger_mirror_pairs import track_all

ZHANG, CARD, LI = "6217000000000001", "6222000011112222", "6230000000000002"
PAYER = ("zhang.csv", ("交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"
                       f"2026-01-02 10:00:00,{ZHANG},张三,{CARD},李四,借,100.00,900.00,SYN-PAY-002\n").encode())


def _payee(card=True, cards=(CARD,), name="李四", serial="SYN-PAY-002"):
    """Li Si's ledger: the receipt, and one more posting per extra card (each on its own account)."""
    head = "交易时间,本方账号," + ("本方卡号," if card else "") + "本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"
    rows = [f"2026-01-02 10:00:30,{LI}," + (f"{cards[0]}," if card else "") + f"{name},{ZHANG},张三,贷,100.00,600.00,{serial}\n"]
    for number, extra in enumerate(cards[1:], 1):
        rows.append(f"2026-01-0{2 + number} 09:00:00,623000000000000{2 + number},{extra},{name},6299000000000009,王五,贷,7.00,{600 + 7 * number}.00,SYN-EXTRA-{number}\n")
    return ("li.csv", (head + "".join(rows)).encode())


def _case(client, make_case, payee, payee_first=False, *, confirm=False):
    cid = make_case(f"Synthetic card alias {payee_first} {payee[1][:40]!r}")
    for book in ((payee, PAYER) if payee_first else (PAYER, payee)):
        register(client, cid, book)
    track_all(client, cid)
    if confirm:
        confirm_payment(client, cid, ZHANG, LI)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edges = sorted((edge["source"], edge["target"], edge["cnt"]) for edge in graph["edges"])
    dots = [sorted(group["member_ids"]) for group in graph["mirror_pending"]]
    return stats["funds"]["count"]["upper"], edges, len(dots)


@pytest.mark.parametrize("payee_first", [False, True])
def test_a_card_stated_beside_its_account_pairs_and_draws_one_node(client, make_case, payee_first):
    """On 99d0198: two payments, two edges (to the card and to the account), no dot."""
    assert _case(client, make_case, _payee(), payee_first, confirm=True) == (1, [(ZHANG, LI, 1)], 0)


@pytest.mark.parametrize("payee_first", [False, True])
def test_the_same_name_without_the_card_column_waits_with_a_dot(client, make_case, payee_first):
    """On 99d0198: two payments and no dot."""
    assert _case(client, make_case, _payee(card=False), payee_first) == (2, [(ZHANG, CARD, 1), (ZHANG, LI, 1)], 1)


def test_another_name_without_the_card_column_counts_twice_and_waits_with_a_dot(client, make_case):
    """The one pair two books have within seconds is asked, whatever name and number they write (PR 973)."""
    assert _case(client, make_case, _payee(card=False, name="王五", serial="SYN-PAY-003")) == (2, [(ZHANG, CARD, 1), (ZHANG, LI, 1)], 1)


def test_a_card_a_source_ties_to_two_accounts_ties_it_to_neither(client, make_case):
    """Li Si's ledger states the card on two of her accounts: the card stays its own node, and the
    payment waits with the receipt by name."""
    count, edges, dots = _case(client, make_case, _payee(cards=(CARD, CARD)))
    assert (count, dots) == (3, 1) and (ZHANG, CARD, 1) in edges and (ZHANG, LI, 1) in edges


def test_one_card_bound_to_two_wallets_is_no_alias(client, database, make_case):
    """F48 counter-example: card K bound to wallet 甲 and wallet 乙 (each wallet's ledger states K beside its
    own account). That is a binding, not an alias: no alias, no merged node, and no path 甲 → K → 乙. A third
    ledger paying K keeps K its own node."""
    card, wallet_a, wallet_b = "6222000099990000", "SYN-WALLET-A", "SYN-WALLET-B"
    head = "交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"
    cid = make_case("Synthetic card bound to two wallets")
    register(client, cid, ("wallet-a.csv", (head + f"2026-01-02 10:00:00,{wallet_a},{card},钱包甲,SYN-PERSON-A,甲,贷,100.10,100.10\n").encode()))
    register(client, cid, ("wallet-b.csv", (head + f"2026-01-03 10:00:00,{wallet_b},{card},钱包乙,SYN-PERSON-B,乙,借,25.45,74.55\n").encode()))
    register(client, cid, ("other.csv", ("交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"
                                         f"2026-01-04 10:00:00,SYN-OTHER,丙,{card},钱包,借,7.00,93.00\n").encode()))
    track_all(client, cid)
    assert database.q_raw("select * from card_account_aliases where case_id=?", [cid]) == []
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert sorted((edge["source"], edge["target"]) for edge in graph["edges"]) == [
        ("SYN-OTHER", card), ("SYN-PERSON-A", wallet_a), (wallet_b, "SYN-PERSON-B")]
    for start, end in (("SYN-PERSON-A", "SYN-PERSON-B"), (wallet_a, wallet_b), ("SYN-OTHER", wallet_a)):
        paths = client.post("/api/analysis/paths", json={"case_id": cid, "src": start, "dst": end})
        assert paths.status_code == 200 and paths.json()["count"] == 0, (start, end, paths.text)


def _answer(client, cid, verdict, group):
    """Answer the user's "same" or "two payments" on Zhang San's payment and Li Si's receipt (one pair)."""
    payer = next(flow for flow in group["member_ids"] if flow in group["payer_ids"])
    payee = next(flow for flow in group["member_ids"] if flow in group["payee_ids"])
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    return client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": [payer, payee], "verdict": verdict,
        "analysis_revision": revision, "scope": "pair"})


def confirm_payment(client, cid, payer, payee):
    """F12/F15/F34 identify the accounts before a user identifies the two 100.00 postings."""
    from funds_assertions import unresolved_funds

    graph = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()
    [edge] = graph["edges"]
    assert sorted(node["account"] for node in graph["nodes"]) == sorted([payer, payee])
    assert (edge["source"], edge["target"], edge["cnt"], edge["total"]) == (payer, payee, 2, "200.00")
    assert graph["funds"] == unresolved_funds(2, ("CNY", "200.00"))
    [group] = graph["mirror_pending"]
    assert set(group["member_ids"]) == set(map(str, edge["ids"]))
    response = _answer(client, cid, "same", group)
    assert response.status_code == 200, response.text
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    assert stats["funds"] == unresolved_funds(2, ("CNY", "100.00"), folded=1)


def test_a_same_answer_on_a_name_only_pair_makes_the_card_the_accounts(client, make_case):
    """Ruling of 2026-12-04 on F34: the user's "same" registers the card as Li Si's account, with the answer
    as its basis: one payment, one Li Si node, no dot. Answering "two payments" removes the alias again."""
    from app import mirror_pairs
    cid = make_case("Synthetic card alias by answer")
    register(client, cid, PAYER)
    register(client, cid, _payee(card=False))
    track_all(client, cid)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    response = _answer(client, cid, "same", group)
    assert response.status_code == 200, response.text
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert ([(edge["source"], edge["target"], edge["cnt"]) for edge in graph["edges"]], graph["mirror_pending"]) == (
        [(ZHANG, LI, 1)], [])
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]["count"]["upper"] == 1
    ids = [int(value) for value in group["member_ids"]]
    [answered] = mirror_pairs.fact_groups(cid, ids)
    assert _answer(client, cid, "separate", {**answered, "member_ids": group["member_ids"],
                                             "payer_ids": group["payer_ids"], "payee_ids": group["payee_ids"]}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert (sorted((edge["source"], edge["target"], edge["cnt"]) for edge in graph["edges"]), graph["mirror_pending"]) == (
        [(ZHANG, CARD, 1), (ZHANG, LI, 1)], [])


def test_a_same_answer_on_a_bound_card_reads_only_that_pair(client, make_case):
    """F48 guard: Li Si's ledger states the card beside two of her accounts, so the pair waits with a dot.
    Her own row of this receipt states the card, so "same" is accepted, for these two records alone: the
    card still belongs to neither account, and a later payment to it stays the card's."""
    cid = make_case("Synthetic bound card answer")
    register(client, cid, PAYER)
    register(client, cid, _payee(cards=(CARD, CARD)))
    register(client, cid, ("zhang-later.csv", PAYER[1].replace(b"2026-01-02", b"2026-02-02")
                           .replace(b"SYN-PAY-002", b"SYN-PAY-003").replace(b"900.00", b"800.00")))
    track_all(client, cid)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    before = client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]["count"]["upper"]
    response = _answer(client, cid, "same", group)
    assert response.status_code == 200, response.text
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert graph["mirror_pending"] == []
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]["count"]["upper"] == before - 1
    edges = {(edge["source"], edge["target"]): edge["cnt"] for edge in graph["edges"]}
    assert edges[(ZHANG, LI)] == 1 and edges[(ZHANG, CARD)] == 1


def test_a_models_same_answer_reads_only_its_own_record(client, database, make_case):
    """Advisor ruling of 2026-12-16: a model's "same" never makes the card the account's on its other
    records. Zhang San pays the card 100.00 (answered) and 50.00 (no receipt): with a person's answer both
    edges go to Li Si; with a model's answer only the answered record reads as Li Si, the 50.00 keeps the
    card, and the answer's withdrawal leaves no reading behind."""
    import json

    from app import mirror_pairs
    cid = make_case("Synthetic card alias by a model's answer")
    later = f"2026-01-09 10:00:00,{ZHANG},张三,{CARD},李四,借,50.00,850.00,SYN-PAY-009\n".encode()
    register(client, cid, (PAYER[0], PAYER[1] + later))
    register(client, cid, _payee(card=False))
    track_all(client, cid)

    def edges():
        graph = client.get("/api/graph", params={"case_id": cid}).json()
        return sorted((edge["source"], edge["target"], edge["cnt"]) for edge in graph["edges"])

    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, "same", group).status_code == 200
    assert edges() == [(ZHANG, LI, 2)]
    # The same answer, given by a model whose proof covers the case as it stands.
    with database.transaction():
        database.x("update mirror_decisions set actor='model' where case_id=?", [cid])
        database.x("update mirror_decisions set basis_json=? where case_id=?",
                   [json.dumps({"model_proof": {"revision": mirror_pairs._model_revision(cid)}}), cid])
        mirror_pairs.rebuild(cid)
    assert database.q_raw("select count(*) n from mirror_card_aliases where case_id=?", [cid])[0]["n"] == 0
    assert edges() == [(ZHANG, CARD, 1), (ZHANG, LI, 1)]
    assert list(mirror_pairs.judged_readings(cid).values())[0][0] == LI
    with database.transaction():
        database.x("delete from mirror_decision_members where case_id=?", [cid])
        database.x("delete from mirror_decisions where case_id=?", [cid])
        mirror_pairs.rebuild(cid)
    assert not mirror_pairs.judged_readings(cid)
