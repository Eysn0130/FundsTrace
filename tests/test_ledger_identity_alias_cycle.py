"""An answer about one transfer and a comparison of two exports must stand together."""
from datetime import timedelta

from app import account_identity
from test_card_account_alias import CARD, LI, PAYER, ZHANG, _answer, _payee
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_identity import THIRD, _book, _busy
from test_mirror_recheck_fixes import graph, modal_groups, track_all


def _export(number):
    # Six postings (42 + 50 + 63 + 76 + 94 + 102), after the 100.00 receipt.
    rows = [(stamp + timedelta(days=7), *rest) for stamp, *rest in _busy(6)]
    return _book(f"{number}.csv", "本方账号", number, rows)


def _settled(client, cid, observations, count, amount):
    def read():
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        state = client.get("/api/graph/ledgers-unread", params={"case_id": cid}).raise_for_status().json()
        return (stats["funds"]["observation_count"], stats["flows"], stats["amount_totals"],
                stats["analysis_revision"], state)

    assert account_identity.wait_idle(15), [read() for _ in range(3)]
    actual, flows, totals, revision, state = read()
    assert (actual, flows, totals) == (observations, count, [{"currency": "CNY", "amount": amount}])
    assert state == {"analysis_revision": revision, "ledgers_unread": None}
    assert read() == (actual, flows, totals, revision, state)


def test_one_answer_and_two_exports_settle_together(client, database, make_case):
    cid = make_case()
    register(client, cid, PAYER)
    register(client, cid, _payee(card=False))
    [group] = track_all(client, cid)["mirror_pending"]
    _answer(client, cid, "same", group).raise_for_status()
    _settled(client, cid, 2, 1, "100.00")
    register(client, cid, _export(LI))
    _settled(client, cid, 8, 7, "527.00")
    second = register(client, cid, _export(THIRD))
    _settled(client, cid, 14, 7, "527.00")
    cold_reopen(database)
    _settled(client, cid, 14, 7, "527.00")
    [answered] = modal_groups(client, cid, group["payer_ids"][0])
    assert answered["verdict"] == "same"
    _answer(client, cid, "separate", answered).raise_for_status()
    _settled(client, cid, 14, 8, "627.00")
    assert withdraw(client, cid, second) == 200
    assert account_identity.wait_idle(15)
    cold_reopen(database)
    _settled(client, cid, 8, 8, "627.00")
    [split] = modal_groups(client, cid, group["payer_ids"][0])
    assert split["verdict"] == "separate"
    _answer(client, cid, "same", split).raise_for_status()
    _settled(client, cid, 8, 7, "527.00")


def test_joined_exports_do_not_extend_an_answer_to_another_payment(client, make_case):
    """Read the exports first, in reverse order. Only the 100.00 was answered.
    Withdrawing the other number leaves one own account, even in two spellings."""
    cid = make_case()
    other = register(client, cid, _export(THIRD))
    register(client, cid, _export(f"{LI[:4]} {LI[4:]}"))
    register(client, cid, _payee(card=False))
    extra = f"2026-01-05 10:00:00,{ZHANG},张三,{CARD},李四,借,50.00,850.00,SYN-PAY-005\n"
    register(client, cid, (PAYER[0], PAYER[1] + extra.encode()))
    _settled(client, cid, 15, 9, "677.00")
    [group] = track_all(client, cid)["mirror_pending"]
    _answer(client, cid, "same", group).raise_for_status()

    def payments():
        return {edge["target"]: (edge["cnt"], edge["total"]) for edge in graph(client, cid)["edges"]
                if edge["source"] == ZHANG}

    _settled(client, cid, 15, 8, "577.00")
    assert payments() == {LI: (1, "100.00"), CARD: (1, "50.00")}
    assert withdraw(client, cid, other) == 200
    _settled(client, cid, 9, 8, "577.00")
    assert payments() == {LI: (2, "150.00")}
    register(client, cid, _export(THIRD))
    _settled(client, cid, 15, 8, "577.00")
    assert payments() == {LI: (1, "100.00"), CARD: (1, "50.00")}
