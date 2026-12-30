"""A printed counter cannot turn an available balance into a posted book balance."""
import pytest

from test_balance_chain_statements import trial  # noqa: F401
from test_trial_trace_decision import AVAILABLE, BALANCE, BOOK, DAY, ISSUER, LEDGER_PATH, NOTE_PATH, declaration, intake, ledger
from test_rows_that_state_no_payment import HEAD, OWN, PARTY, asked, book


@pytest.mark.parametrize("note,expected", [(AVAILABLE, 0), (BALANCE, 1), (None, 1)])
def test_numbered_first_receipt_requires_a_book_balance(client, make_case, trial, note, expected):
    cid = make_case("Synthetic declaration")
    header = ledger().decode().splitlines()[0]
    source = (header + "\n" +
              f"SOURCE,{DAY} 09:00:00,SYN-EXT,{ISSUER},{BOOK},{ISSUER},{BOOK},{ISSUER},100.00,100.00,CNY,1\n" +
              f"TARGET1,{DAY} 09:00:00,{BOOK},{ISSUER},SYN-TO1,{ISSUER},{BOOK},{ISSUER},100.00,0.00,CNY,2\n")
    materials = {LEDGER_PATH: source.encode()}
    if note:
        materials[NOTE_PATH] = declaration(balance=note)
    intake(client, cid, materials)
    flows = {row["trade_no"]: row for row in
             client.get(f"/api/v1/cases/{cid}/flows?granularity=observations").raise_for_status().json()["items"]}
    client.post("/api/main-accounts", json={"case_id": cid, "account": flows["SOURCE"]["self_account"]}).raise_for_status()
    found = []
    for way, anchor in (("target", "SOURCE"), ("source", "TARGET1")):
        client.delete("/api/graph", params={"case_id": cid}).raise_for_status()
        result = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(flows[anchor]["id"])],
                                                        "direction": way, "x": 5}).raise_for_status().json()
        found.append(result["detail"][0]["picked"])
    assert found == [expected, expected]


def test_failed_line_cannot_explain_a_repeated_balance(book):
    rows = [[OWN, "2024-03-08", "77.00", "进", PARTY, "虚构公司", "77.00", "", "成功"],
            [OWN, "2024-03-08", "77.00", "进", "", "", "77.00", "", "成功"],
            [OWN, "2024-03-08", "77.00", "出", PARTY, "虚构公司", "0.00", "", "失败"],
            [OWN, "2024-03-09", "50.00", "进", PARTY, "虚构公司", "127.00", "", "成功"]]
    counted, waits, records = book(rows, head=[*HEAD, "交易状态"])
    assert 4 not in counted and 3 in counted and asked(records).get(3) == "status"


def test_a_manually_mapped_available_balance_cannot_clear_the_status(client, database, make_case):
    import json
    from test_balance_reading_recovery import _row, csv_of, preview, complete

    case = make_case("Synthetic available balance")
    heading = "Available Balance"
    rows = [_row("08", "进", "77.00", "77.00"), _row("08", "进", "77.00", "77.00", ""),
            _row("08", "出", "77.00", "0.00"), _row("09", "进", "50.00", "127.00")]
    view = preview(client, case, csv_of([*HEAD[:6], heading, *HEAD[7:]], *rows))
    path = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    edited = client.post(path + "/preview", json={"mode": "B", "mapping": {**view["mapping"], "balance": heading}})
    assert complete(client, case, edited.raise_for_status().json())["stage"] == "done"
    [record] = database.q_raw("select details_json from import_records where case_id=? and source_row=3", [case])
    details = json.loads(record["details_json"])
    assert details["source_balance_aside"] == "true"
    assert json.loads(details["amount_sign_question"])["field"] == "status"
