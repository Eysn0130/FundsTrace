"""A reversal pair is matched whichever CNY spelling each leg writes.

Ruling (2026-12-04): rules must not contradict one another. A currency cell
reading CNH, 156, 本币 or 人民币 is CNY for the import (maintainer list F9),
so the archive reversal pairing reads it as CNY too; a foreign currency on one
leg still keeps the two apart.
"""
import pytest

from test_table_cancellations import round_trip, source

pytestmark = pytest.mark.usefixtures("records_read_alone")


def _preview(client, rows):
    cid = client.post("/api/v1/cases", json={"name": "Synthetic CNY reversal pair"}).json()["id"]
    response = client.post(f"/api/v1/cases/{cid}/imports/preview",
                           files={"file": ("synthetic.zip", source(rows)[1])})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("original,reversal", [("CNH", "人民币"), ("156", "CNY"), ("本币", "RMB"), ("CNY", "CNY")])
def test_a_reversal_pairs_across_cny_spellings(client, original, reversal):
    witness, paid, reversed_ = round_trip()
    paid["交易币种"], reversed_["交易币种"] = original, reversal
    view = _preview(client, [witness, paid, reversed_])
    assert view["stats"]["reason_counts"].get("matched_cancellation") == 2, view["stats"]
    assert view["stats"]["currency_totals"] == {"CNY": "1.00"}


def test_a_foreign_leg_does_not_pair_with_a_cny_one(client):
    witness, paid, reversed_ = round_trip()
    paid["交易币种"], reversed_["交易币种"] = "CNH", "USD"
    view = _preview(client, [witness, paid, reversed_])
    assert "matched_cancellation" not in view["stats"]["reason_counts"], view["stats"]


def _committed_round_trip(client, cid, view):
    """Commit the preview, then restore the case package; both must keep the pair."""
    import time
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    assert client.post(base + "/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", job
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("pair.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    return job, restored.json()["case_id"]


# Review of 6a27b30 (medium 3): a blank currency cell is CNY wherever the
# import reads it, so a blank leg pairs with a blank or CNY-spelled one.
@pytest.mark.parametrize("currencies", [("", "", ""), ("CNY", "", "人民币"), ("人民币", "人民币", "CNH")],
                         ids=["blank-blank", "blank-rmb", "rmb-cnh"])
def test_a_table_reversal_pairs_blank_and_cny_spelled_legs(client, currencies):
    rows = round_trip()
    for row, currency in zip(rows, currencies):
        row["交易币种"] = currency
    view = _preview(client, rows)
    assert view["stats"]["reason_counts"].get("matched_cancellation") == 2, view["stats"]
    assert view["stats"]["currency_totals"] == {"CNY": "1.00"}
    cid = view["case_id"]
    _, restored = _committed_round_trip(client, cid, view)
    for case in (cid, restored):
        totals = client.get(f"/api/v1/cases/{case}/stats").json()["amount_totals"]
        assert totals == [{"currency": "CNY", "amount": "1.00"}], (case, totals)


@pytest.mark.usefixtures("legacy_feedback_reader")
@pytest.mark.parametrize("currencies", [("", "", ""), ("CNY", "", "人民币"), ("人民币", "人民币", "CNH")],
                         ids=["blank-blank", "blank-rmb", "rmb-cnh"])
def test_a_legacy_feedback_reversal_pairs_blank_and_cny_spelled_legs(client, currencies):
    import io
    from app import feedback_import
    from test_feedback_import_api import archive, preview, transaction

    rows = [transaction(**{"交易流水号": "SYN-WITNESS1", "交易金额": "1.00", "交易余额": "100.00", "交易是否成功": "01"}),
            transaction(**{"交易流水号": "SYN-PAIR1", "交易时间": "2026-01-01 10:01:00", "交易金额": "10.00",
                           "交易余额": "90.00", "交易是否成功": "01"}),
            transaction(**{"交易流水号": "SYN-PAIR1", "交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00",
                           "交易余额": "100.00", "摘要说明": "冲正", "交易是否成功": "01"})]
    for row, currency in zip(rows, currencies):
        row["交易币种"] = currency
    content = archive(rows)
    # Through the reader's public entry ...
    plan = feedback_import.parse(io.BytesIO(content))
    assert plan["profile"] == feedback_import.PROFILE
    assert plan["cancellations"] == [{"original_record_no": 2, "cancellation_record_no": 3, "witness_record_no": 1}]
    # ... and through the upload, the commit and the case package.
    cid = client.post("/api/v1/cases", json={"name": f"Synthetic legacy pair {currencies}"}).json()["id"]
    view = preview(client, cid, content)
    assert view["feedback"]["cancelled"] == 2, view["feedback"]
    assert view["feedback"]["currency_totals"] == {"CNY": "1.00"}
    _, restored = _committed_round_trip(client, cid, view)
    for case in (cid, restored):
        totals = client.get(f"/api/v1/cases/{case}/stats").json()["amount_totals"]
        assert totals == [{"currency": "CNY", "amount": "1.00"}], (case, totals)
