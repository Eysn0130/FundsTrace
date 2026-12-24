"""A ready reading that books a masked endpoint literal must be refreshed.

The earlier single-file reader wrote a masked counterparty literal as an
account number. Two different payers reported only as "****8882" then become
one account that never appears in the original, and their money is added
together. The typed endpoint reader keeps the literal as source evidence and
leaves the endpoint unknown. A ready session still holding the earlier reading
is therefore refused at commit until the same original is previewed again.

A table is now read by its headings alone. A masked cell no longer selects the
typed endpoint reader, and each masked payer stays its own account.
"""
import pytest

from app import feedback_import, table_import
from earlier_program import earlier_program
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


def current_revision(view):
    """The revision of a ready preview; both receipts name the same one."""
    return (view.get("ready_evidence") or view["layout_review"])["revision"]


def complete_current(client, cid, view):
    """Commit a typed endpoint preview with its current revision.

    The import dialog always returns the revision it displayed. A request
    that omits it is refused first and leaves the ready preview usable.
    """
    assert view["table_summary"]["profile"] == table_import.TYPED_ENDPOINT_PROFILE
    job = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    refused = client.post(job + "/commit", json=body)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "preview_changed", refused.text
    started = client.post(job + "/commit", json={**body, "ready_revision": current_revision(view)})
    assert started.status_code == 200, started.text
    return poll(client, cid, view["import_id"])


def complete_ready(client, cid, view):
    """Commit a trial preview read by its headings; nothing in it needs a refresh."""
    assert view["table_summary"]["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
    started = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit", json={
        "mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []})
    assert started.status_code == 200, started.text
    return poll(client, cid, view["import_id"])


def assert_rows_disposed_as_before(raw, records):
    """Each registered row keeps the disposition the earlier reader gave it."""
    plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE)
    assert plan["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
    written = {"accepted": "imported"}
    assert [(row["source_row"], row["disposition"], row["reason_code"]) for row in records] == [
        (row["source_row"], written.get(row["disposition"], row["disposition"]), row["reason_code"])
        for row in plan["records"]]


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
        **body, "ready_revision": current_revision(view)}).raise_for_status().json()
    assert fresh["table_summary"]["profile"] == table_import.TYPED_ENDPOINT_PROFILE
    started = client.post(job + "/commit", json={
        "mode": fresh["mode"], "mapping": fresh["mapping"], "mark_accounts": [],
        "ready_revision": current_revision(fresh)})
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
    earlier_program(monkeypatch)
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


@pytest.mark.parametrize("trial", [False, True])
def test_masked_payers_are_read_by_the_headings_and_stay_two_accounts(client, make_case, monkeypatch, trial):
    if trial:
        monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case("Synthetic masked payers")
    base = f"/api/v1/cases/{cid}"
    view = client.post(base + "/imports/preview",
                       files={"file": ("masked.csv", masked_payers())}).raise_for_status().json()
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    assert complete_ready(client, cid, view)["result"]["ok"] == 2
    flows = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
    assert sorted((*row["payer_account"].split("·")[:2], row["payee_account"], row["amount"]) for row in flows) == [
        (MASKED, "Synthetic payer one", OWN, "17.46"), (MASKED, "Synthetic payer two", OWN, "30.00")]


def test_typed_table_does_not_move_an_endpoint_to_another_column(client, make_case):
    """A manual choice cannot replace a reported endpoint column.

    The earlier reader followed such a choice. Two payments to two named
    counterparty accounts were then booked to the one account found in a
    note column, and neither named counterparty received anything.
    """
    from test_automatic_table_import import preview
    from test_direction_recheck import csv_bytes
    raw = csv_bytes(
        ["交易时间", "本方账号", "对方账号", "交易对方卡号", "复核说明账号", "交易金额", "收付标志", "交易币种"],
        ["2044-05-02 10:00:00", "SYN-OWN", "SYN-PEER-A", "SYN-CARD-A", "SYN-NOTE", "100.00", "出", "CNY"],
        ["2044-05-02 11:00:00", "SYN-OWN", "SYN-PEER-B", "SYN-CARD-B", "SYN-NOTE", "40.00", "出", "CNY"])
    cid = make_case("Synthetic moved endpoint")
    base = f"/api/v1/cases/{cid}"
    view = preview(client, cid, raw)
    assert view["table_summary"]["profile"] == table_import.TYPED_ENDPOINT_PROFILE
    moved = {**view["mapping"], "counter_account": "复核说明账号"}
    earlier = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                                 mode="B", mapping=moved)
    assert sorted((row["payee_account"], str(row["amount"])) for row in earlier["rows"]) == [
        ("SYN-NOTE", "100.00"), ("SYN-NOTE", "40.00")]

    refused = client.post(f"{base}/imports/{view['import_id']}/preview", json={"mode": "B", "mapping": moved})
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "invalid_table_file", refused.text
    assert client.get(base + "/flows").raise_for_status().json()["total"] == 0
    assert complete_current(client, cid, view)["result"]["ok"] == 2
    flows = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
    assert sorted((row["payer_account"], row["raw_payee_account"], row["amount"]) for row in flows) == [
        ("SYN-OWN", "SYN-PEER-A", "100.00"), ("SYN-OWN", "SYN-PEER-B", "40.00")]
