"""A traced step follows the ledgers: exports joined after it was drawn, or withdrawn again, decide it anew."""
import json
from time import monotonic, sleep

from app import account_identity, db
from app.services import tracing
from test_cross_source_support import register, withdraw
from test_ledger_identity import ACCOUNT, CARD, _book, _busy
from test_proven_destinations import graph, trace


def _settled(client, cid):
    """The steps as drawn once the ledgers are read and nothing waits."""
    assert account_identity.wait_idle(60)
    end = monotonic() + 30
    while tracing.needs_refresh(cid):
        assert monotonic() < end, "the traced steps were not decided again"
        sleep(.05)
    shown = graph(client, cid)
    assert shown["trace_stale"] is False
    requests = db.q("select anchor_id,direction,drawn_ids from trace_requests where case_id=? order by all", [cid])
    return (sorted((edge["source"], edge["target"], edge["cnt"]) for edge in shown["edges"]),
            sorted(json.dumps(item, sort_keys=True, default=str) for item in shown["trace_pending"]), requests)


def _traced(client, make_case, *books):
    cid = make_case()
    sources = [register(client, cid, book) for book in books]
    assert account_identity.wait_idle(60)
    client.post("/api/main-accounts", json={"case_id": cid, "account": ACCOUNT}).raise_for_status()
    return cid, sources


def test_a_step_drawn_before_the_card_export_arrives_reads_the_joined_ledger(client, make_case):
    """The payer writes the card, the ledger arrives under the account: nothing to follow until the
    card's own export ties the two. The step then reads the one ledger, each posting once."""
    rows = _busy()
    stamp, _, side, amount, balance, number = rows[0]
    payer = "6217000000000099"
    rows[0] = (stamp, payer, side, amount, balance, number)
    paying = [(stamp, CARD, "借", amount, 5000 - amount, number)]
    cid, _ = _traced(client, make_case, _book("acc.csv", "本方账号", ACCOUNT, rows),
                     _book("payer.csv", "本方账号", payer, paying))
    [anchor] = db.q_raw("select id from flows where case_id=? and self_account=?", [cid, payer])
    client.post("/api/main-accounts", json={"case_id": cid, "account": CARD}).raise_for_status()
    trace(client, cid, anchor["id"])
    before = _settled(client, cid)
    card = register(client, cid, _book("card.csv", "本方卡号", CARD, rows))
    joined = _settled(client, cid)
    assert db.q_raw("select member,ledger from standing_ledger_identities where case_id=?", [cid])
    print("BEFORE", before[1:], "JOINED", joined[1:])
    tracing.mark_stale(cid)
    assert tracing.refresh(cid) and _settled(client, cid) == joined
    assert withdraw(client, cid, card) == 200
    assert _settled(client, cid) == before
