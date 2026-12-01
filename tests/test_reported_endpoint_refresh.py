"""A ready reading that books a masked endpoint literal must be refreshed.

The earlier single-file reader wrote a masked counterparty literal as an
account number. Two different payers reported only as "****8882" then become
one account that never appears in the original, and their money is added
together. The typed endpoint reader keeps the literal as source evidence and
leaves the endpoint unknown. A ready session still holding the earlier reading
is therefore refused at commit until the same original is previewed again.
"""
from app import feedback_import, table_import
from test_api_v1 import poll
from test_feedback31_reference import payload
from test_folder_evidence import transaction

MASKED = "****8882"
OWN = "000007777"


def masked_payers():
    def incoming(name, second, amount, balance):
        return transaction(**{"交易账号": OWN, "交易卡号": "000008881", "收付标志": "进",
                              "交易对手账卡号": MASKED, "对手户名": name, "交易金额": amount, "交易余额": balance,
                              "交易时间": f"2044-05-01 10:00:{second}", "交易流水号": f"SYN-MASKED-{second}",
                              "交易是否成功": "09"})
    return payload([incoming("Synthetic payer one", "21", "17.46", "117.46"),
                    incoming("Synthetic payer two", "29", "30.00", "147.46")], list(feedback_import.COLUMNS))


def complete_refreshed(client, cid, view):
    """Commit a trial preview whose earlier endpoint reading is refused first.

    The same retained original is previewed again with the typed endpoint
    reader, and only that revision is committed.
    """
    job = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"]}
    refused = client.post(job + "/commit", json={**body, "mark_accounts": []})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "preview_changed", refused.text
    fresh = client.post(job + "/preview", json={
        **body, "ready_revision": view["layout_review"]["revision"]}).raise_for_status().json()
    assert fresh["table_summary"]["profile"] == table_import.TYPED_ENDPOINT_PROFILE
    started = client.post(job + "/commit", json={
        "mode": fresh["mode"], "mapping": fresh["mapping"], "mark_accounts": [],
        "ready_revision": fresh["layout_review"]["revision"]})
    assert started.status_code == 200, started.text
    return poll(client, cid, view["import_id"])


def endpoints(rows):
    return sorted((row["payer_account"], row["payer_name"], str(row["amount"])) for row in rows)


def test_earlier_reader_books_two_masked_payers_as_one_account():
    raw = masked_payers()
    earlier = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE)
    assert earlier["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
    assert endpoints(earlier["rows"]) == [(MASKED, "Synthetic payer one", "17.46"),
                                           (MASKED, "Synthetic payer two", "30.00")]
    current = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                                 _auto_event_profile=True)
    assert current["profile"] == table_import.TYPED_ENDPOINT_PROFILE
    assert sorted((row["payer_account"], str(row["amount"])) for row in current["rows"]) == [
        ("", "17.46"), ("", "30.00")]


def test_trial_ready_reading_is_refused_until_the_same_original_is_previewed_again(client, make_case, monkeypatch):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case("Synthetic masked payers")
    base = f"/api/v1/cases/{cid}"
    raw = masked_payers()
    view = client.post(base + "/imports/preview", files={"file": ("masked.csv", raw)}).raise_for_status().json()
    assert view["table_summary"]["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
    assert view["table_summary"]["accepted"] == 2
    job = f"{base}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"]}
    refused = client.post(job + "/commit", json={**body, "mark_accounts": []})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "preview_changed"
    assert client.get(base + "/flows").raise_for_status().json()["total"] == 0

    fresh = client.post(job + "/preview", json={
        **body, "ready_revision": view["layout_review"]["revision"]}).raise_for_status().json()
    assert fresh["table_summary"]["profile"] == table_import.TYPED_ENDPOINT_PROFILE
    assert fresh["table_summary"]["accepted"] == 2
    started = client.post(job + "/commit", json={
        "mode": fresh["mode"], "mapping": fresh["mapping"], "mark_accounts": [],
        "ready_revision": fresh["layout_review"]["revision"]})
    assert started.status_code == 200, started.text
    assert poll(client, cid, view["import_id"])["result"]["ok"] == 2
    flows = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
    assert sorted((row["payer_account"], row["payee_account"], row["amount"]) for row in flows) == [
        ("", OWN, "17.46"), ("", OWN, "30.00")]
    assert client.get(f"{base}/sources/{view['import_id']}/file").content == raw
