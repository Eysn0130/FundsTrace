"""A card that the account register gives to one account is that account's node, also where a record writes it
in a column of counterparty accounts: every view is the same as if the record had written the account."""
import json
from decimal import Decimal

import pytest

from app import ledger_proof
from test_cross_source_support import register, withdraw
from test_folder_evidence import accepted, account, table
from test_ledger_mirror_pairs import listing
from test_mirror_directory_carrier import _folder
from test_one_number_one_account import LEFT, OWN, RIGHT, _facts
from test_proven_destinations import trace

CARD = "6222000000000099"
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易币种\n"
# One ledger per file, or all files as one directory.
CARRIERS = {"singles": lambda client, cid, *books: [register(client, cid, book) for book in books],
            "folders": lambda client, cid, *books: [_folder(client, cid, book) for book in books]}


def _ledger(name, own, *rows):
    names = {OWN: "甲", CARD: "甲", LEFT: "乙", RIGHT: "丙"}
    return name, (HEAD + "".join(f"2026-01-02 {time},{own},{names[own]},{other},{names[other]},{sign},{amount},{balance},CNY\n"
                                 for time, other, sign, amount, balance in rows)).encode()


def _payer(number, time="10:00:00"):
    """LEFT's ledger: one payment to ``number``."""
    return _ledger("left.csv", LEFT, ("09:00:00", RIGHT, "贷", "100.00", "100.00"), (time, number, "借", "10.25", "89.75"))


BOOK = _ledger("own.csv", OWN, ("10:00:20", LEFT, "贷", "10.25", "10.25"), ("10:05:00", RIGHT, "借", "10.25", "0.00"))


def _registered(client, cid, *cards):
    return accepted(client, cid, [("accounts.csv", table("account", [account(number, card) for number, card in cards or [(OWN, CARD)]]))])[1]


def _funds(client, cid):
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    return stats["funds"], stats["amount_totals"]


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("order", ["first", "last"])
def test_every_view_reads_the_card_as_the_account(client, database, make_case, carrier, order):
    shown = {}
    for number in (OWN, CARD):
        cid = make_case(f"SYN card node {carrier} {order} {number}")
        if order == "first":
            _registered(client, cid)
        CARRIERS[carrier](client, cid, _payer(number), BOOK)
        if order == "last":
            _registered(client, cid)
        rows = listing(client, cid)["items"]
        [payment] = [row["id"] for row in rows if row["trade_time"].endswith("10:00:00")]
        client.post("/api/main-accounts", json={"case_id": cid, "account": OWN})
        found = trace(client, cid, int(payment))
        times = {int(row["id"]): row["trade_time"] for row in rows}
        shown[number] = (_facts(client, cid), _funds(client, cid), [times[int(flow)] for flow in found["picked_ids"]],
                         found.get("decision"), found.get("reason"))
        assert database.q_raw("""select payee_account,raw_payee_account from effective_flows
            where case_id=? and payer_account=? and self_account=?""", [cid, LEFT, LEFT]) == [
            {"payee_account": OWN, "raw_payee_account": number}]
        assert ledger_proof.compare(*(ledger_proof.readings(cid, [int(row["id"]) for row in rows])[key] for key in (
            (int(payment), "payee"), (next(int(row["id"]) for row in rows if row["trade_time"].endswith("10:00:20")), "self")))).premise
    assert shown[CARD] == shown[OWN]
    assert (LEFT, OWN) in [edge[:2] for edge in shown[CARD][0][3]] and CARD not in shown[CARD][0][0]


@pytest.mark.parametrize("carrier", CARRIERS)
def test_the_card_is_its_own_node_while_nothing_or_two_accounts_claim_it(client, make_case, carrier):
    cid = make_case("SYN card apart " + carrier)
    CARRIERS[carrier](client, cid, _payer(CARD), BOOK)
    apart = _facts(client, cid)
    assert CARD in apart[0]
    held = _registered(client, cid)
    folded = _facts(client, cid)
    assert CARD not in folded[0] and folded[2] == apart[2]  # the node moves, the amounts stay
    # A ledger headed by the card is the account's too, whichever way it comes in, and gone again.
    for load in CARRIERS.values():
        [ledger] = load(client, cid, _ledger("card.csv", CARD, ("11:00:00", RIGHT, "借", "3.00", "7.00")))
        headed = _facts(client, cid)
        assert CARD not in headed[0] and headed[2] == [{"currency": "CNY", "amount": str(Decimal(folded[2][0]["amount"]) + 3)}]
        assert withdraw(client, cid, ledger) == 200
        assert _facts(client, cid) == folded
    another = _registered(client, cid, (RIGHT, CARD))
    assert _facts(client, cid) == apart
    assert withdraw(client, cid, another) == 200 and _facts(client, cid) == folded
    assert withdraw(client, cid, held) == 200 and _facts(client, cid) == apart


def test_a_register_that_comes_after_the_trace_decides_the_step_again(client, database, make_case):
    """The step stopped at the card: nothing left it. The register names the ledger that paid on, so the step asks
    about that payment, as it does where the payment writes the account; the register's withdrawal takes it back."""
    asked = {}
    for number in (OWN, CARD):
        cid = make_case(f"SYN card traced {number}")
        for book in (_payer(number), BOOK):
            register(client, cid, book)
        rows = {row["trade_time"][-8:]: int(row["id"]) for row in listing(client, cid)["items"]}
        client.post("/api/main-accounts", json={"case_id": cid, "account": number})
        trace(client, cid, rows["10:00:00"])

        def pending():
            return [(row["reason"], json.loads(row["candidate_ids"]) == [rows["10:05:00"]]) for row in database.q_raw(
                "select reason,candidate_ids from trace_pending where case_id=?", [cid])]
        before = pending()
        held = _registered(client, cid)
        asked[number] = pending()
        assert withdraw(client, cid, held) == 200 and pending() == before
    assert before == [] and asked[CARD] == asked[OWN] == [("order_unknown", True)]
