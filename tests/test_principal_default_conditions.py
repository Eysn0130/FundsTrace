"""Conditional source shares fill their conditions from the balance chain (F33).

One synthetic ledger, opening 0.00: +60.00 (SRC1), +40.00 (SRC2), -70.00 (DST).
By hand, each credit's independent share of the 70.00 debit: the 100.00 before
it leaves 30.00 after it, so SRC1 holds 30.00–60.00 (FIFO 60.00) and SRC2
10.00–40.00 (FIFO 10.00). With a declared opening of 20.00 instead, SRC1 holds
max(0, 60 - 50) = 10.00 to 60.00 — but the proved later balances contradict it.
"""
from test_feedback_import_api import complete

OWN = "0000000011112222"
ROWS = [("2026-06-01 09:00:00", "SYN-SRC1", "收", "60.00", "60.00"),
        ("2026-06-01 09:10:00", "SYN-SRC2", "收", "40.00", "100.00"),
        ("2026-06-01 09:20:00", "SYN-DST", "付", "70.00", "30.00")]


def ledger(client, cid):
    content = ("交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,余额,币种\n" + "".join(
        f"{stamp},{OWN},{other},李四,{direction},{amount},{balance},CNY\n"
        for stamp, other, direction, amount, balance in ROWS)).encode()
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("synthetic-sources.csv", content)})
    assert response.status_code == 200, response.text
    assert complete(client, cid, response.json())["stage"] == "done"
    flows = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    return {row["payer_account"] if row["payee_account"] == OWN else row["payee_account"]: row for row in flows}


def shares(value):
    return [(t["amount"], t["min"], t["max"], t["fifo"]) for t in value["targets"]]


def test_two_sources_and_one_destination_get_shares_without_any_condition(client, make_case):
    cid = make_case("Synthetic default conditions")
    flows = ledger(client, cid)
    body = client.get(f"/api/context/{flows['SYN-DST']['id']}", params={"case_id": cid, "side": "payer", "x": 2}).json()
    candidates = {item["source_flow_id"]: item for item in body["principal"]["source_candidates"]}
    assert body["principal"]["status"] == "ok", body["principal"]
    assert shares(candidates[flows["SYN-SRC1"]["id"]]) == [("70.00", "30.00", "60.00", "60.00")]
    assert shares(candidates[flows["SYN-SRC2"]["id"]]) == [("70.00", "10.00", "40.00", "10.00")]
    for item in candidates.values():
        assert item["conditions"]["opening_balance"] == "0.00" and item["conditions"]["balance_kind"] == "post_book"


def test_a_condition_the_chain_leaves_open_is_empty_until_the_user_fills_it(client, make_case):
    cid = make_case("Synthetic changed conditions")
    rows = list(ROWS)
    rows[0] = (*rows[0][:4], "")  # SRC1's balance is blank: nothing proves the opening
    content = ("交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,余额,币种\n" + "".join(
        f"{stamp},{OWN},{other},李四,{direction},{amount},{balance},CNY\n"
        for stamp, other, direction, amount, balance in rows)).encode()
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("synthetic-open.csv", content)})
    assert complete(client, cid, response.json())["stage"] == "done"
    flows = {row["payer_account"] if row["payee_account"] == OWN else row["payee_account"]: row
             for row in client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]}
    request = {"case_id": str(cid), "account": OWN, "currency": "CNY", "start": "2026-06-01T00:00:00",
               "end": "2026-06-01T23:59:59", "source_flow_id": flows["SYN-SRC1"]["id"],
               "target_flow_ids": [flows["SYN-DST"]["id"]]}
    default = client.post("/api/analysis/principal", json=request).json()
    # The chain proves 100.00 and 30.00 but not the opening: left empty, no share.
    assert default["status"] == "unknown" and "opening_balance_unknown" in default["reasons"]
    assert default["conditions"]["opening_balance"] is None and "user_declared" not in default
    declared = {"coverage": "complete_declared", "no_overdraft": True, "funds_available": True}

    def changed(**conditions):
        value = client.post("/api/analysis/principal", json={**request, "conditions": {**declared, **conditions}}).json()
        # The evidence result never changes; the user's conditions are recomputed beside it.
        assert (value["status"], value["targets"]) == ("unknown", [])
        assert value["user_declared"]["condition_basis"] == "user_declared_not_independently_certified"
        return value["user_declared"]

    filled = changed(opening_balance="0.00")
    assert filled["status"] == "ok" and shares(filled) == [("70.00", "30.00", "60.00", "60.00")]
    # 20.00 + 60.00 + 40.00 is not the proved 100.00: the recompute says so.
    contradicted = changed(opening_balance="20.00")
    assert contradicted["status"] == "inconsistency" and contradicted["targets"] == []
    incomplete = client.post("/api/analysis/principal", json={**request, "conditions": {"opening_balance": "0.00"}}).json()
    assert incomplete["user_declared"]["status"] == "unknown" and incomplete["user_declared"]["targets"] == []
