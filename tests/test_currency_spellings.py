"""Ordinary CNY spellings of a currency cell are CNY, through the public import flow.

Maintainer list F9 (2026-12-04): 156 (the ISO numeric code), 本币, 人民币 and
CNY/RMB in any case or width, and the offshore CNH are CNY; the record keeps
the written value. A blank currency is CNY (ruled 2026-12-02), also in the
legacy bank feedback package. Row-level codes such as 01 and 001 have no
single meaning: those rows count with their currency open (2026-12-24).
"""
import io
import json
import time

import pytest

from app import case_packages, db, feedback_import, table_import
from test_feedback_import_api import archive, complete, preview as package_preview, transaction

HEAD = "交易流水号,交易时间,付款账号,收款账号,交易金额"


def _case(client, name):
    response = client.post("/api/v1/cases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _preview(client, cid, text, name="currency.csv"):
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, text.encode())})
    assert response.status_code == 200, response.text
    return response.json()


def _commit(client, cid, view):
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(base + "/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    return job


def _records(client, cid, job):
    base = f"/api/v1/cases/{cid}/imports/{job['import_id']}"
    [document] = job["result"]["table_summary"]["documents"]
    items = client.get(base + "/records", params={"member_path": document["member_path"], "include_preview": False,
                                                  "page_size": 100}).json()["items"]
    return {item["source_row"]: item for item in items}


def _totals(client, cid):
    return {item["currency"]: item["amount"] for item in client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]}


# The currency cell as written; each row books 1.00 more than the one before.
CNY_SPELLINGS = ["156", "本币", "rmb", "Rmb", "CNH", "cnh", "ＣＮＹ", "ＲＭＢ", "１５６", "ＣＮＨ"]


def test_each_cny_spelling_of_a_currency_cell_is_cny_and_keeps_what_was_written(client):
    cid = _case(client, "Synthetic CNY spellings")
    rows = [f"SYN-{n},2026-01-02 10:00:0{n},SYN-A,SYN-B,{n + 1}.00,{value}" for n, value in enumerate(CNY_SPELLINGS)]
    view = _preview(client, cid, "\n".join([HEAD + ",币种", *rows]) + "\n")
    assert view["stats"]["reason_counts"] == {"transaction_valid": len(CNY_SPELLINGS)}, view["stats"]
    # 1 + 2 + ... + 10
    assert view["stats"]["currency_totals"] == {"CNY": "55.00"}
    job = _commit(client, cid, view)
    assert job["stage"] == "done", job
    records = _records(client, cid, job)
    assert [records[n + 2]["details"]["currency_basis"] for n in range(len(CNY_SPELLINGS))] == [
        f"原表币种栏本行写{value}，按人民币计" for value in CNY_SPELLINGS]
    assert _totals(client, cid) == {"CNY": "55.00"}


@pytest.mark.parametrize("value,currency", [("人民币", "CNY"), ("CNY", "CNY"), ("RMB", "CNY"), ("¥", "CNY"),
                                            ("USD", "USD"), ("港币", "HKD")])
def test_spellings_read_before_keep_their_reading_and_record(client, value, currency):
    cid = _case(client, f"Synthetic currency control {value}")
    job = _commit(client, cid, _preview(client, cid, f"{HEAD},币种\nSYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,3.00,{value}\n"))
    [record] = _records(client, cid, job).values()
    assert record["reason_code"] == "transaction_valid"
    assert record["details"].get("currency_basis") == ("原表币种栏本行写¥，按人民币计" if value == "¥" else None)
    assert _totals(client, cid) == {currency: "3.00"}


@pytest.mark.parametrize("value", ["1", "10", "CNX", "XYZ", "本外币", "人民币/美元", "RMBX"])
def test_a_row_code_or_another_value_counts_with_its_currency_open(client, value):
    # A code no list knows is not guessed (01 and 001: tests/test_heading_currency.py), and keeps no payment out (ruling of 2026-12-24): it is asked about.
    cid = _case(client, f"Synthetic undecided currency {value}")
    job = _commit(client, cid, _preview(client, cid, f"{HEAD},币种\nSYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,3.00,{value}\n"))
    [record] = _records(client, cid, job).values()
    assert record["reason_code"] == "transaction_valid" and value in record["details"]["currency_basis"]
    assert json.loads(record["details"]["amount_sign_question"])["field"] == "currency"
    assert _totals(client, cid) == {value: "3.00"}


@pytest.mark.parametrize("value", ["CNH", "本币", "156"])
def test_an_unbound_currency_like_column_reads_the_same_spellings(client, value):
    cid = _case(client, f"Synthetic unbound {value}")
    job = _commit(client, cid, _preview(client, cid, f"{HEAD},币种名称\nSYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,4.00,{value}\n"))
    [record] = _records(client, cid, job).values()
    assert (record["reason_code"], record["details"]["currency_basis"]) == (
        "transaction_valid", "原表类币种栏本行写明人民币，按人民币计")
    assert _totals(client, cid) == {"CNY": "4.00"}


@pytest.mark.parametrize("label", ["币种：CNH", "币种：本币", "币种：cnh"])
def test_a_preamble_label_naming_cny_this_way_keeps_the_default(client, label):
    cid = _case(client, f"Synthetic preamble {label}")
    view = _preview(client, cid, f"{label}\n{HEAD}\nSYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,5.00\n")
    assert view["stats"]["reason_counts"] == {"preamble": 1, "transaction_valid": 1}, view["stats"]
    assert view["stats"]["currency_totals"] == {"CNY": "5.00"}


def test_a_preamble_stating_a_foreign_currency_still_contradicts_the_spelling(client):
    cid = _case(client, "Synthetic CNH under a USD note")
    view = _preview(client, cid, f"币种：美元\n{HEAD},币种\nSYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,5.00,CNH\n")
    assert view["stats"]["accepted"] == 0 and view["stats"]["reason_counts"].get("invalid_currency") == 1


def test_a_ready_saved_before_the_currency_spellings_asks_for_a_new_preview(client):
    cid = _case(client, "Synthetic former currency ready")
    text = f"{HEAD},币种\nSYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,6.00,CNH\n"
    view = _preview(client, cid, text)
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request["_readings"]["cell_reading"] == table_import.CELL_READING_VERSION
    request["_readings"]["cell_reading"] = 1  # saved when only the amount spellings were read
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "cell_reading_repreview"), job
    assert _totals(client, cid) == {}
    assert _commit(client, cid, _preview(client, cid, text))["stage"] == "done"
    assert _totals(client, cid) == {"CNY": "6.00"}


def test_the_native_feedback_package_reads_the_same_spellings(client):
    cid = _case(client, "Synthetic native package spellings")
    rows = [transaction(**{"交易流水号": f"SYN-T{n}", "交易币种": value, "交易金额": f"{n + 1}.00"})
            for n, value in enumerate(["CNH", "156", "本币", "rmb", "人民币", ""])]
    view = package_preview(client, cid, archive(rows))
    assert view["stats"]["reason_counts"]["transaction_valid"] == 6, view["stats"]
    # 1 + 2 + 3 + 4 + 5 + 6
    assert view["stats"]["currency_totals"] == {"CNY": "21.00"}


LEGACY_SPELLINGS = ["人民币", "", "156", "本币", "rmb", "CNH", "ＣＮＹ"]


def test_the_frozen_legacy_feedback_profiles_keep_their_reading():
    rows = [transaction(**{"交易币种": value}) for value in LEGACY_SPELLINGS]
    for version in sorted(feedback_import.CURRENCY_PROFILES - feedback_import.SPELLING_PROFILES):
        plan = feedback_import.parse(io.BytesIO(archive(rows, account=False)), profile=version)
        assert plan["rows"] == [], version
        assert {record["reason_code"] for record in plan["records"]} == {"invalid_currency"}


@pytest.mark.usefixtures("legacy_feedback_reader")
def test_the_legacy_feedback_package_reads_cny_spellings_and_a_blank_currency(client, database):
    cid = _case(client, "Synthetic legacy package spellings")
    rows = [transaction(**{"交易流水号": f"SYN-L{n}", "交易币种": value, "交易金额": f"{n + 1}.00"})
            for n, value in enumerate(LEGACY_SPELLINGS)]
    rows.append(transaction(**{"交易流水号": "SYN-L7", "交易币种": "01", "交易金额": "50.00"}))
    view = package_preview(client, cid, archive(rows))
    assert view["feedback"]["profile"] == feedback_import.PROFILE
    assert feedback_import.PROFILE in feedback_import.SPELLING_PROFILES
    assert view["feedback"]["reason_counts"]["transaction_valid"] == len(LEGACY_SPELLINGS)
    assert view["feedback"]["reason_counts"]["invalid_currency"] == 1
    # 1 + ... + 7; the 01 row stays pending.
    assert view["feedback"]["currency_totals"] == {"CNY": "28.00"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == len(LEGACY_SPELLINGS)
    details = [json.loads(row["details_json"]) for row in database.q_raw(
        "select details_json from import_records where source_id=? and disposition='imported' order by record_no",
        [view["import_id"]])]
    assert [(item["source_currency"], item["canonical_currency"]) for item in details] == [
        (value, "CNY") for value in LEGACY_SPELLINGS]
    assert _totals(client, cid) == {"CNY": "28.00"}
    # A case package carries the written currencies and restores the same totals.
    package = case_packages.export_package(cid)[0]
    restored = case_packages.import_package(package)["case_id"]
    assert database.q_raw("select currency,sum(amount) amount from effective_flows where case_id=? group by currency",
                          [restored]) == [{"currency": "CNY", "amount": table_import.Decimal("28.00")}]
