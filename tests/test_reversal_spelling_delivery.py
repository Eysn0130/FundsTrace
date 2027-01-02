"""A pair changes gross funds by exactly CNY 20.00. A charge leaves both observations in place."""
import json

from app import account_identity, source_ledger, table_amount_sign as sign
from test_cross_source_support import cold_reopen, funds, register
from test_mirror_pending_groups import export_import
from test_reversal_spellings import AMOUNTS, BALANCES, COUNTED, OWN, PAIRED, PARTY, TIMES, bank, statement

# File type, third description, retained ordinals, and the one possible fee.
TRIALS = (
    ("csv", "冲正手续费", COUNTED, True),
    ("csv", "转账", COUNTED, False),
    ("csv", "冲正", PAIRED, False),
    ("csv", "未冲正", COUNTED, False),
    ("csv", "冲正查询费", COUNTED, True),
    ("csv", "手续费冲正", PAIRED, False),
    ("xlsx", "冲正手续费", COUNTED, True),
    ("xlsx", "消费撤销", PAIRED, False),
    ("xlsx", "消费撤消", PAIRED, False),
)


def check_receipt(client, cid, ext, word, kept, fee, *, source_id=None):
    base = f"/api/v1/cases/{cid}"
    total = "55.00" if kept == PAIRED else "75.00"
    assert funds(client, cid) == (len(kept), [{"currency": "CNY", "amount": total}])
    flows = client.get(base + "/flows", params={"sort": "time_asc", "page_size": 50}).raise_for_status().json()["items"]
    assert len(flows) == len(kept)
    source = client.get(base + f"/flows/{flows[0]['id']}/sources").raise_for_status().json()["items"][0]
    if source_id is None:
        assert source["origin"] == "package" and source["source_available"] is False
        source_id = source["source_id"]
    assert source["source_id"] == source_id
    page = client.get(base + f"/imports/{source_id}/records", params={"include_preview": False}).raise_for_status().json()
    assert page["readings"]["amount_sign"] == "amount-sign-reading-v35"
    if ext == "xlsx":
        assert page["readings"]["table_structure"] == "table-structure-reading-v39"
    else:
        assert "table_structure" not in page["readings"]
    offset = 1 if ext == "csv" else 3
    rows = [r for r in page["items"] if r["source_row"] > offset]
    assert [r["source_row"] for r in rows] == [i + offset for i in COUNTED]
    assert [i for i, row in enumerate(rows, 1) if row["flow_id"]] == list(kept)
    expected_marks = [3] if fee else []
    assert [i for i, row in enumerate(rows, 1) if sign.SUSPECT_REASON_FIELD in row["details"]] == expected_marks
    assert not any(sign.QUESTION in row["details"] for row in rows)
    # A reversal nothing proves counts and stays open (ruling of 2027-01-02).
    assert [(q["state"], q["record_no"]) for q in source_ledger.open_questions(cid)] == [("counted", rows[i - 1]["record_no"]) for i in expected_marks]
    suspects = source_ledger.reversal_suspects(cid, [int(f["id"]) for f in flows])
    assert set(map(str, suspects)) == {str(rows[i - 1]["flow_id"]) for i in expected_marks}
    if fee:
        assert rows[2]["details"][sign.SUSPECT_REASON_FIELD] == sign.OF_THE_REVERSAL
    if ext == "csv":
        original = json.loads(rows[2]["details"]["source_field_evidence"])
        assert [cell["raw"] for cell in original if cell["column"] == "摘要说明"] == [word]
    for i, flow in zip(kept, flows, strict=True):
        row = rows[i - 1]
        assert (row["flow_id"], row["disposition"], row["reason_code"]) == (flow["id"], "imported", "transaction_valid")
        assert (flow["currency"], flow["amount"], flow["balance"], flow["trade_time"]) == (
            "CNY", AMOUNTS[i - 1], BALANCES[i - 1], TIMES[i - 1])
        assert (flow["payer_account"], flow["payee_account"]) == ((PARTY, OWN) if i % 2 else (OWN, PARTY))
        assert flow["summary"] == (word if i == 3 else "转账")
        assert bool(flow.get("undecided")) == (i in expected_marks)
        if ext == "csv":
            assert flow["trade_no"] == f"SYN{i - 1}"
    if kept == PAIRED:
        for i, role, partner, way in ((2, "reversed", 3, "out"), (3, "reversal", 2, "in")):
            row = rows[i - 1]
            assert (row["disposition"], row["reason_code"]) == ("non_transaction", "reversal_pair")
            assert sign.reversal_marks(row["details"]) == (role, partner + offset, True)
            posting = json.loads(row["details"]["reversal_posting"])
            assert (posting["currency"], posting["amount"], posting["balance"], posting["time"]) == (
                "CNY", AMOUNTS[i - 1], BALANCES[i - 1], TIMES[i - 1])
            assert (posting["own"], posting["counter"], posting["flag"], posting["sign"]) == (OWN, PARTY, way, "+")
            if ext == "csv":
                assert posting["number"] == f"SYN{i - 1}"


def test_fee_and_word_order_at_booking_and_reopen(client, database, make_case):
    for ext, word, kept, fee in TRIALS:
        cid = make_case(f"Synthetic {ext} {word}")
        data = bank(word) if ext == "csv" else statement(word)
        file = ("a." + ext, data)
        source = register(client, cid, file, timeout=30)
        assert account_identity.wait_idle(20)
        sid = source["source_id"]
        url = f"/api/v1/cases/{cid}/sources/{sid}"
        assert client.get(url + "/file").raise_for_status().content == data
        check_receipt(client, cid, ext, word, kept, fee, source_id=sid)
        if (ext, word) not in {("csv", "冲正手续费"), ("xlsx", "消费撤消")}:
            continue
        cold_reopen(database)
        check_receipt(client, cid, ext, word, kept, fee, source_id=sid)
        _, restored = export_import(client, cid)
        assert account_identity.wait_idle(20)
        check_receipt(client, restored, ext, word, kept, fee)
        client.delete(url + "/operation", params={"expected_batch_id": source["batch_id"]}).raise_for_status()
        assert account_identity.wait_idle(20)
        cold_reopen(database)
        assert funds(client, cid) == (0, [])
        check_receipt(client, restored, ext, word, kept, fee)
        new = register(client, cid, file, timeout=30)
        assert account_identity.wait_idle(20)
        check_receipt(client, cid, ext, word, kept, fee, source_id=new["source_id"])
        check_receipt(client, restored, ext, word, kept, fee)


def test_strict_and_fallback_pairs_have_no_live_direction_question(client, make_case):
    from app import feedback_import
    from test_table_cancellations import COLUMNS, round_trip, source

    for columns, word, strict in ((COLUMNS, "撤消", True), (feedback_import.COLUMNS, "衝正", True), (COLUMNS, "抹賬", False)):
        rows = round_trip()
        rows[-1]["摘要说明"] = word
        _, archive = source(rows, header=columns)
        cid = make_case(f"Synthetic {len(columns)} {word}")
        booked = register(client, cid, ("synthetic.zip", archive), timeout=30)
        assert account_identity.wait_idle(20)
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "1.00"}])
        assert not source_ledger.open_questions(cid)
        a, b = booked["rows"][3], booked["rows"][4]
        assert sign.reversal_marks(a["details"]) == ("reversed", 4, True)
        assert sign.reversal_marks(b["details"]) == ("reversal", 3, True)
        if strict:
            assert [r["disposition"] for r in (a, b)] == ["cancelled"] * 2
            assert [r["reason_code"] for r in (a, b)] == ["matched_cancellation"] * 2
            assert b["details"]["cancellation_amount"] == "-10.00"
            assert b["details"]["cancellation_witness_record_no"] == "1"
        else:
            assert [r["reason_code"] for r in (a, b)] == ["reversal_pair"] * 2
        assert client.get(f"/api/v1/cases/{cid}/sources/{booked['source_id']}/file").raise_for_status().content == archive
