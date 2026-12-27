"""An account register that writes the card number in its account column too says nothing about whose account it is."""
import pytest

from app import evidence_resolution, principal_ledger
from datetime import datetime

from test_folder_evidence import accepted, account, entities, table, transaction

CARD, OWN, OTHER = "6222000011110001", "100000000011110002", "100000000011110003"
PEER = "6222000099990009"


def _rows(*accounts, card=CARD):
    return table("transaction", [transaction(**{
        "交易卡号": card, "交易账号": number, "交易时间": f"2026-01-01 10:0{place}:00", "交易对手账卡号": PEER,
        "交易流水号": f"SYN-R{place}"}) for place, number in enumerate(accounts)])


def _register(*accounts):
    return table("account", [account(number=number, card=CARD) for number in accounts])


def _states(database, cid):
    return {row["endpoint_account"]: row["state"] for row in database.q_raw(
        "select distinct endpoint_account,state from resolved_endpoints where case_id=? and role='self'", [cid])}


@pytest.mark.parametrize("written,registered,states", [
    # It repeats the card, once or beside another file that does.
    ([OWN], [CARD], {OWN: "resolved"}), ([OWN, OWN], [CARD, CARD], {OWN: "resolved"}),
    # It gives the account, or repeats the card in one row and gives the account in another.
    ([OWN], [OWN], {OWN: "resolved"}), ([OWN], [CARD, OWN], {OWN: "resolved"}),
    # It gives a really different one.
    ([OWN], [OTHER], {OWN: "conflict"}), ([OWN], [CARD, OTHER], {OWN: "conflict"}),
    # The statements themselves write two.
    ([OWN, OTHER], [CARD], {OWN: "conflict", OTHER: "conflict"}),
    ([OWN, OTHER], [CARD, OWN], {OWN: "resolved", OTHER: "conflict"})])
@pytest.mark.parametrize("first", ["statement", "register"])
def test_a_repeated_card_number_neither_names_nor_contradicts_an_account(client, database, make_case, written, registered, states, first):
    cid = make_case("SYN register repeats card")
    files = [("flows.csv", _rows(*written)), ("accounts.csv", _register(*registered))]
    for file in files if first == "statement" else files[::-1]:
        accepted(client, cid, [file])
    assert _states(database, cid) == states
    ready = principal_ledger.read(cid, OWN, "CNY", datetime(2026, 1, 1), datetime(2026, 1, 2))
    assert ("account_ledger_identity_unknown" in ready["reasons"]) is ("conflict" in states.values())


@pytest.mark.parametrize("bank", ["Synthetic bank branch", ""])
@pytest.mark.parametrize("number,state", [(OTHER, "conflict"), (OWN, "resolved")])
def test_what_another_register_gives_the_card_counts_whatever_bank_it_writes(client, database, make_case, bank, number, state):
    cid = make_case("SYN register repeats card, another bank text")
    accepted(client, cid, [("flows.csv", _rows(OWN)), ("accounts.csv", table("account", [
        account(number=CARD, card=CARD), account(number=number, card=CARD, bank=bank)]))])
    assert _states(database, cid) == {OWN: state}


def test_a_row_without_an_account_is_read_by_such_a_register_as_before(client, database, make_case):
    cid = make_case("SYN register repeats card alone")
    accepted(client, cid, [("flows.csv", _rows("")), ("accounts.csv", _register(CARD))])
    [row] = database.q_raw("select entity_id,reason,state from resolved_endpoints where case_id=? and role='self'", [cid])
    assert (row["entity_id"], row["state"]) == (CARD, "card_only")


def test_opening_the_case_reads_the_accounts_anew(client, database, make_case, monkeypatch):
    cid = make_case("SYN register repeats card upgrade")
    accepted(client, cid, [("flows.csv", _rows(OWN)), ("accounts.csv", _register(CARD))])
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]
    database.x("update resolved_endpoints set state='conflict' where case_id=? and role='self'", [cid])
    database.x("update resolution_projection_versions set card_version='endpoint-cards-v12-short-accounts' where case_id=?", [cid])
    evidence_resolution.ensure_card_projection()
    assert _states(database, cid) == {OWN: "resolved"}
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["funds"] == stats
    own = next(item for item in entities(client, cid)["entities"] if item["entity_id"] == OWN)
    assert own["status"] == "resolved"
