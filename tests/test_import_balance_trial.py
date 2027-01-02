"""Source-scoped balance mapping through the ordinary desktop trial entry point."""
import csv
import io
import json

import pytest

from app import table_structure_reading
from app.services import desktop_model_trial
from test_api_v1 import poll


def sample(balance_heading):
    fields = ["本方账号", "交易时间", "借贷标志", "交易金额(分)", balance_heading,
              "可用余额", "对方余额", "对方账号", "币种", "交易流水号"]
    rows = [
        ["000021", "2041-02-03 07:08:00", "贷", "32", "40", "40", "40", "000031", "CNY", "POS-1"],
        ["000021", "2041-02-03 07:08:01", "借", "22", "", "90", "90", "000032", "CNY", "POS-2"],
        ["000021", "2041-02-03 07:08:02", "贷", "17", "0", "90", "0", "000033", "CNY", "POS-3"],
    ]
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows([fields, *rows])
    return stream.getvalue().encode(), rows


@pytest.mark.parametrize(("heading", "expected_factor", "expected_balance"),
                         [  # Amounts in 分 beside a balance of no written unit that no step proves: the balance stays empty,
                            # and the confirmation says so too (rulings of 2026-12-24).
                             ("联机余额", "", None), ("交易余额(分)", "0.01", "0.40")])
def test_balance_role_binds_original_column_and_preserves_formal_confirmation(
        client, database, make_case, monkeypatch, heading, expected_factor, expected_balance):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    monkeypatch.setattr(desktop_model_trial, "_LoopbackProvider", lambda *_: pytest.fail("Use provable original roles"))
    case = make_case()
    base = f"/api/v1/cases/{case}"
    raw, originals = sample(heading)
    before = client.post(base + "/imports/preview", files={"file": ("synthetic.csv", raw)}).raise_for_status().json()
    assert before["table_summary"]["profile"] == "funds-trace-table-v69"
    job = f"{base}/imports/{before['import_id']}"
    route = job + "/layout-review/model-trial"
    request = {"revision": before["layout_review"]["revision"], "member_path": "table.csv", "header_row": 1,
               "field": "balance"}
    for column, row, role in ((6, 2, "own_reported_balance"), (7, 2, "peer_balance"),
                              (5, 3, "own_reported_balance")):
        refused = client.post(route, json={**request, "candidate": {"column": column, "source_row": row, "role": role}})
        assert refused.raise_for_status().json()["reason"] == "balance_citation_rejected"
    # An unconfigured provider is sufficient to accept a verified positional
    # claim. The existing provenance checks run before preview or commit.
    decision = client.post(route, json={**request,
        "candidate": {"role": "own_reported_balance", "column": 5, "source_row": 2}}).raise_for_status().json()
    assert decision["state"] == "proposal" and decision["first_calls"] == decision["recheck_calls"] == 0
    binding = decision["prepared_preview"]["source_balance_binding"]
    assert binding == {"member_path": "table.csv", "header_row": 1, "column": 5, "source_rows": [2, 4],
                       "unit_factor": expected_factor, "interpretation": "own_reported_balance"}
    assert client.post(route, json=request).status_code == 409

    assert client.get(base + "/flows").raise_for_status().json()["total"] == 0
    ready = decision["prepared_preview"]
    assert ready["mapping"]["balance"] == heading and not ready["automatic"]
    payload = {"mode": ready["mode"], "mapping": ready["mapping"], "mark_accounts": [],
               "ready_revision": ready["layout_review"]["revision"]}
    assert client.post(job + "/commit", json=payload).status_code == 200
    rec = poll(client, case, ready["import_id"])["result"]
    assert rec["ok"] == 3
    with database._lock:
        database._con.close()
        database._con = None
    restored = client.get(base + "/imports").raise_for_status().json()["items"][0]
    assert restored["mapping"]["balance"] == heading
    flows = client.get(base + "/flows?granularity=observations").raise_for_status().json()["items"]
    # 分 in the amount's heading says nothing of a balance whose own heading names no unit, and these balances join
    # in neither unit: they stay blank, their cells kept as written, and every amount counts (docs/automatic-import.md).
    assert {flow["trade_no"]: (flow["amount"], flow["balance"]) for flow in flows} == {
        "POS-1": ("0.32", expected_balance), "POS-2": ("0.22", None),
        "POS-3": ("0.17", "0.00" if expected_balance else None)}
    rows = client.get(job + "/review", params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
    assert [[cell["value"] for cell in row["original"]] for row in rows] == originals
    src = f"{base}/sources/{before['import_id']}"
    assert client.get(src + "/file").content == raw
    assert client.delete(src + "/operation", params={"expected_batch_id": rec["batch_id"]}).status_code == 200
    assert client.get(base + "/flows").raise_for_status().json()["total"] == 0
    assert client.post(route, json=request).status_code == 409


def source_balance_notes(client, job):
    intake = client.get(job + "/intake").raise_for_status().json()
    return [item["balance_role"] for item in intake.get("source_field_notes", ()) if "balance_role" in item]


@pytest.mark.parametrize("heading", ["可用余额", "交易后可用余额"])
def test_available_balance_role_survives_confirmation_without_mapping_it(
        client, database, make_case, monkeypatch, heading):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    case = make_case()
    base = f"/api/v1/cases/{case}"
    header = ["本方账号", "交易时间", "借贷标志", "交易金额", "对方账号", heading, "对方余额", "币种", "交易流水号"]
    rows = [
        ["000021", "2041-02-03 07:08:00", "贷", "32", "000031", "0", "0", "CNY", "AV-1"],
        ["000021", "2041-02-03 07:08:01", "借", "22", "000032", "", "18", "CNY", "AV-2"],
    ]
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows([header, *rows])
    raw = stream.getvalue().encode()
    ready = client.post(base + "/imports/preview", files={"file": ("sample.csv", raw)}).raise_for_status().json()
    assert ready["table_summary"]["profile"] == "funds-trace-table-v69"
    assert ready["table_summary"]["accepted"] == 2 and "balance" not in ready["mapping"]
    job = base + "/imports/" + ready["import_id"]
    query = {"field": "balance", "member_path": "table.csv", "header_row": 1,
             "revision": ready["layout_review"]["revision"]}
    route = job + "/layout-review/model-trial"

    [declared] = source_balance_notes(client, job)
    assert declared == {"member_path": "table.csv", "header_row": 1, "column": 6, "heading": heading,
                        "source_rows": [2], "role": "available_balance", "account_column": None,
                        "subaccount_column": None, "unit_factor": "1",
                        "book_balance_timing": "unproved", "financial_admission": False}
    for col, row, role in ((6, 2, "own_reported_balance"), (7, 2, "available_balance"),
                           (6, 3, "available_balance")):
        refused = client.post(route, json={**query, "candidate": {"column": col, "source_row": row, "role": role}})
        assert refused.raise_for_status().json()["reason"] == "balance_citation_rejected"
    supported = client.post(route, json={**query,
            "candidate": {"column": 6, "source_row": 2, "role": "available_balance"}}).raise_for_status().json()
    assert supported["state"] == "rule" and supported["source_balance_roles"] == [declared]
    assert supported["prepared_preview"] is None and supported["first_calls"] == supported["recheck_calls"] == 0
    body = {"mode": ready["mode"], "mapping": ready["mapping"], "ready_revision": query["revision"]}
    wrong = client.post(job + "/preview", json={**body, "mapping": {**ready["mapping"], "balance": heading}})
    assert wrong.status_code == 422 and wrong.json()["error"]["code"] == "invalid_mapping"
    updated = client.post(job + "/preview", json=body).raise_for_status().json()
    assert client.post(route, json=query).status_code == 409
    assert client.post(job + "/commit", json={**body, "ready_revision": updated["layout_review"]["revision"]}).status_code == 200
    receipt = poll(client, case, ready["import_id"])["result"]
    assert receipt["ok"] == 2
    with database._lock:
        database._con.close()
        database._con = None
    assert source_balance_notes(client, job) == [declared]
    source_rows = client.get(job + "/review", params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()
    assert [[cell["value"] for cell in item["original"]] for item in source_rows["items"]] == rows
    flows = client.get(base + "/flows").raise_for_status().json()["items"]
    assert len(flows) == 2 and all(row["balance"] is None for row in flows)
    src = base + "/sources/" + ready["import_id"]
    assert client.delete(src + "/operation", params={"expected_batch_id": receipt["batch_id"]}).status_code == 200
    assert not source_balance_notes(client, job) and client.get(src + "/file").content == raw


def test_current_balance_cites_unpadded_tail_row_without_expanding_admission(client, make_case, monkeypatch, earlier_tails):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    case = make_case()
    base = f"/api/v1/cases/{case}"
    columns = ["本方账号", "子账户序号", "交易时间", "借贷标志", "交易金额", "当前余额", "对方账号",
               "币种", "交易流水号", "原交易键"]
    rows = [
        ["000010", "02", "2041-04-03 08:00:00", "借", "3.80", "8.00", "000015", "CNY", "CB-1", ""],
        ["000010", "02", "2041-04-03 08:00:01", "贷", "2.10", "10.10", "000016", "CNY", "CB-2", ""],
        ["000010", "02", "2041-04-03 08:00:02", "贷", "0.50", "10.60", "000017", "CNY", "CB-3"],
    ]
    stream = io.StringIO(newline="")
    csv.writer(stream, delimiter="\t").writerows([columns, *rows])
    ready = client.post(base + "/imports/preview", files={"file": ("sample.csv", stream.getvalue().encode())}).raise_for_status().json()
    assert ready["table_summary"]["profile"] == "funds-trace-table-v108"
    assert ready["table_summary"]["reason_counts"] == {"transaction_valid": 2, "csv_tail_incomplete_record": 1}
    job = base + "/imports/" + ready["import_id"]
    [declared] = source_balance_notes(client, job)
    assert declared == {"member_path": "table.csv", "header_row": 1, "column": 6, "heading": "当前余额",
                        "source_rows": [2, 3, 4], "role": "own_reported_balance", "account_column": 1,
                        "subaccount_column": 2, "unit_factor": "1",
                        "book_balance_timing": "unproved", "financial_admission": False}
    query = {"field": "balance", "member_path": "table.csv", "header_row": 1,
             "revision": ready["layout_review"]["revision"],
             "candidate": {"column": 6, "source_row": 4, "role": "own_reported_balance"}}
    result = client.post(job + "/layout-review/model-trial", json=query).raise_for_status().json()
    assert result["state"] == "rule" and result["source_balance_roles"] == [declared]
    assert result["prepared_preview"] is None
    body = {"mode": ready["mode"], "mapping": ready["mapping"], "ready_revision": query["revision"]}
    assert client.post(job + "/commit", json=body).status_code == 200
    assert poll(client, case, ready["import_id"])["result"]["ok"] == 2
    review = client.get(job + "/review", params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
    assert [bool(row["flow_id"]) for row in review] == [True, True, False]
    assert [cell["value"] for cell in review[-1]["original"]] == rows[-1]
    assert source_balance_notes(client, job) == [declared]


@pytest.mark.parametrize("context", ["agreeing_owners", "owner_conflict", "recognized_owner_conflict",
                                     "same_peer_text", "本方卡号", "本人卡号", "卡号"])
def test_reported_balance_role_does_not_require_an_executable_financial_mapping(
        client, database, make_case, monkeypatch, context):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    case = make_case()
    base = f"/api/v1/cases/{case}"
    # The first two fixtures retain a source header with clock, direction
    # and currency, without an admitted amount mapper. The third retains a
    # separately labeled opponent role whose text equals the book's account.
    card_only = context.endswith("卡号")
    if card_only:
        header = [context, "交易时间", "借贷标志", "币种", "反馈用途", "本次余额", "交易对手账卡号"]
        rows = [["000021", "2041-02-03 07:08:00", "贷", "CNY", "原表记载", "30.25", "000028"]]
    elif context == "same_peer_text":
        header = ["本方账号", "交易时间", "借贷标志", "币种", "交易金额", "本次余额", "对方账号"]
        rows = [["000021", "2041-02-03 07:08:00", "贷", "CNY", "10.25", "30.25", "000021"]]
    else:
        header = ["本人账号", "公司账号", "交易时间", "借贷标志", "币种", "本次余额", "对方账号"]
        if context == "recognized_owner_conflict":
            header[:2] = ["本方账号", "本方账户号码"]
        other = "000029" if context in {"owner_conflict", "recognized_owner_conflict"} else "000021"
        rows = [["000021", other, "2041-02-03 07:08:00", "贷", "CNY", "30.25", "000028"]]
    stream = io.StringIO(newline="")
    csv.writer(stream, delimiter="\t").writerows([header, *rows])
    ready = client.post(base + "/imports/preview", files={"file": ("source.csv", stream.getvalue().encode())}).raise_for_status().json()
    job = base + "/imports/" + ready["import_id"]
    body = {"field": "balance", "member_path": "table.csv", "header_row": 1,
            "revision": ready["layout_review"]["revision"]}
    action = job + "/layout-review/model-trial"
    answer = client.post(action, json=body).raise_for_status().json()
    assert answer["prepared_preview"] is None
    if context in {"owner_conflict", "recognized_owner_conflict"}:
        assert answer["state"] == "pending" and not source_balance_notes(client, job)
        return
    [declared] = source_balance_notes(client, job)
    assert answer["state"] == "rule" and answer["source_balance_roles"] == [declared]
    assert (declared["column"], declared["source_rows"]) == (6, [2])
    if card_only:
        assert declared["account_column"] is None and declared["card_column"] == 1
        note = client.get(job + "/intake").raise_for_status().json()["source_field_notes"][0]["text"]
        assert "原卡号回查" in note and "原账号回查" not in note
    else:
        assert declared["account_column"] == 1 and "card_column" not in declared
    assert declared["book_balance_timing"] == "unproved" and not declared["financial_admission"]
    rejected = client.post(action, json={**body, "candidate": {"column": 6, "source_row": 2,
                                                                "role": "available_balance"}}).raise_for_status().json()
    assert rejected["state"] == "pending"
    if card_only:
        confirmation = {"mode": ready["mode"], "mapping": ready["mapping"], "ready_revision": body["revision"]}
        assert client.post(job + "/commit", json=confirmation).status_code == 200
        assert poll(client, case, ready["import_id"])["result"]["ok"] == 0
        with database._lock:
            database._con.close()
            database._con = None
        assert source_balance_notes(client, job) == [declared]


@pytest.mark.parametrize("last_balance", ["0", "--"])
def test_balance_placeholders_do_not_witness_source_proof_even_after_old_cached_commit(
        client, database, make_case, monkeypatch, last_balance):
    from app.services import import_ready_evidence

    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    case = make_case()
    base = f"/api/v1/cases/{case}"
    rows = [
        ["本方账号", "交易时间", "借贷标志", "交易金额", "对方账号", "可用余额", "币种", "交易流水号"],
        ["000021", "2041-02-03 07:08:00", "贷", "32", "000031", "--", "CNY", "PLACE-1"],
        ["000021", "2041-02-03 07:08:01", "借", "22", "000032", last_balance, "CNY", "PLACE-2"],
    ]
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    raw = stream.getvalue().encode()
    ready = client.post(base + "/imports/preview", files={"file": ("sample.csv", raw)}).raise_for_status().json()
    job = base + "/imports/" + ready["import_id"]
    action = job + "/layout-review/model-trial"
    query = {"field": "balance", "member_path": "table.csv", "header_row": 1,
             "revision": ready["layout_review"]["revision"]}
    expect = [3] if last_balance == "0" else []
    assert [n for x in source_balance_notes(client, job) for n in x["source_rows"]] == expect
    response = client.post(action, json={**query, "candidate": {"column": 6, "source_row": 2, "role": "available_balance"}})
    assert response.raise_for_status().json()["state"] == "pending"
    # Simulate a receipt written before numeric witnesses had a proof version.
    stored = database.q_raw("select request_json,sha256 from import_sessions where import_id=?", [ready["import_id"]])[0]
    document = json.loads(stored["request_json"])
    key = import_ready_evidence._SOURCE_BALANCE_ROLES
    document[key] = {"sha256": stored["sha256"], "profile": ready["table_summary"]["profile"], "revision": query["revision"],
                     "roles": [{"member_path": "table.csv", "header_row": 1, "column": 6, "heading": "可用余额",
                                "source_rows": [2, 3], "unit_factor": "1", "role": "available_balance",
                                "book_balance_timing": "unproved", "financial_admission": False}]}
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(document), ready["import_id"]])
    assert [n for x in source_balance_notes(client, job) for n in x["source_rows"]] == expect
    assert client.post(job + "/commit", json={"mode": ready["mode"], "mapping": ready["mapping"],
                                            "ready_revision": query["revision"]}).raise_for_status().json()["started"]
    receipt = poll(client, case, ready["import_id"])["result"]
    with database._lock:
        database._con.close()
        database._con = None
    assert [n for x in source_balance_notes(client, job) for n in x["source_rows"]] == expect
    source = base + "/sources/" + ready["import_id"]
    assert client.delete(source + "/operation", params={"expected_batch_id": receipt["batch_id"]}).status_code == 200
    assert not source_balance_notes(client, job) and client.get(source + "/file").content == raw


@pytest.fixture
def earlier_tails(monkeypatch):
    """The profile of a cut last record is what sessions read before table-structure-reading-v15 hold (F86)."""
    monkeypatch.setattr(table_structure_reading, "cut_tails_and_twin_headings", lambda: False)


@pytest.mark.parametrize(("heading", "role"), [
    ("余额", "own_reported_balance"), ("当前余额", "own_reported_balance"), ("可用余额", "available_balance"),
])
def test_ambiguous_last_numeric_cell_never_certifies_a_balance_even_from_an_old_receipt(
        client, database, make_case, monkeypatch, heading, role, earlier_tails):
    from app.services import import_ready_evidence

    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    case = make_case()
    base = f"/api/v1/cases/{case}"
    raw = (f"交易时间\t本方账号\t对方账号\t借贷标志\t交易金额\t{heading}\t原交易键\n"
           "2026-03-07 11:00:00\t0010001\t0010002\t借\t10\t90\t\n"
           "2026-03-07 12:00:00\t0010001\t0010002\t贷\t110\t005").encode()
    view = client.post(base + "/imports/preview", files={"file": ("SYN-gap.csv", raw)}).raise_for_status().json()
    assert view["table_summary"]["profile"] == "funds-trace-table-v108"
    iid = view["import_id"]
    job = base + "/imports/" + iid
    revision = view["layout_review"]["revision"]
    [declared] = source_balance_notes(client, job)
    assert declared["column"] == 6 and declared["source_rows"] == [2] and declared["role"] == role
    query = {"field": "balance", "member_path": "table.csv", "header_row": 1, "revision": revision,
             "candidate": {"column": 6, "source_row": 3, "role": role}}
    action = job + "/layout-review/model-trial"
    refused = client.post(action, json=query).raise_for_status().json()
    assert refused["state"] == "pending" and refused["reason"] == "balance_citation_rejected"
    assert not refused.get("source_balance_roles") and refused["prepared_preview"] is None
    query["candidate"]["source_row"] = 2
    assert client.post(action, json=query).raise_for_status().json()["source_balance_roles"] == [declared]
    # Simulate a pre-fix persisted claim, without changing the original.
    stored = database.q_raw("select request_json from import_sessions where import_id=?", [iid])[0]
    request = json.loads(stored["request_json"])
    receipt = request[import_ready_evidence._SOURCE_BALANCE_ROLES]
    receipt["proof_version"] = 2
    receipt["roles"][0]["source_rows"] = [2, 3]
    old = json.dumps(request)
    database.x("update import_sessions set request_json=? where import_id=?", [old, iid])
    assert source_balance_notes(client, job) == [declared]
    assert client.post(action, json=query).raise_for_status().json()["source_balance_roles"] == [declared]
    assert database.q_raw("select request_json from import_sessions where import_id=?", [iid]) == [{"request_json": old}]
    query["candidate"]["source_row"] = 3
    assert client.post(action, json=query).raise_for_status().json()["state"] == "pending"
    body = {"mode": view["mode"], "mapping": view["mapping"], "ready_revision": revision}
    client.post(job + "/commit", json=body).raise_for_status()
    assert poll(client, case, iid)["result"]["ok"] == 1
    [frozen] = database.q_raw("select request_json from import_sessions where import_id=?", [iid])
    assert json.loads(frozen["request_json"])[import_ready_evidence._SOURCE_BALANCE_ROLES] == receipt
    with database._lock:
        database._con.close()
        database._con = None
    assert source_balance_notes(client, job) == [declared]
    assert database.q_raw("select request_json from import_sessions where import_id=?", [iid]) == [frozen]
    assert client.get(f"{base}/sources/{iid}/file").content == raw
    assert client.get(base + "/flows").raise_for_status().json()["total"] == 1


def test_generic_intake_note_does_not_cite_a_short_row_when_the_full_balance_is_blank(
        client, make_case, monkeypatch, earlier_tails):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    case = make_case()
    raw = ("交易时间\t本方账号\t对方账号\t借贷标志\t交易金额\t当前余额\t交易流水号\t原交易键\n"
           "2026-03-07 11:00:00\t0010001\t0010002\t借\t10\t\t001\t\n"
           "2026-03-07 12:00:00\t0010001\t0010002\t贷\t110\t005\t002").encode()
    base = f"/api/v1/cases/{case}/imports"
    view = client.post(base + "/preview", files={"file": ("SYN-blank.csv", raw)}).raise_for_status().json()
    assert view["table_summary"]["profile"] == "funds-trace-table-v108"
    job = base + "/" + view["import_id"]
    notes = client.get(job + "/intake").raise_for_status().json()["source_field_notes"]
    assert not source_balance_notes(client, job)
    [generic] = [n for n in notes if "本方流水的原表余额" in n["text"]]
    assert generic["rows"] == [2] and "0行非空、1行空白" in generic["text"]
    assert all(3 not in n["rows"] for n in notes if n.get("money_role"))


@pytest.mark.parametrize("change", [
    {1: "000011"}, {2: "03"}, {3: "2041-04-03 08:00:01"}, {4: "借"},
    {5: "0.51"}, {6: "000017"}, {7: "000156"}, {8: "USD"}, {8: "17"},
])
def test_partial_balance_corroboration_needs_an_independent_anchor_and_an_exact_chain(change):
    from app import table_import
    from app.services import import_balance_trial as balances

    labels = ["本方账号", "子账户序号", "交易时间", "借贷标志", "交易金额", "当前余额", "对方账号",
              "币种", "交易流水号", "原交易键"]
    values = [
        ["000010", "02", "2041-04-03 08:00:00", "借", "3.80", "8.00", "000015", "CNY", "SYN-1", ""],
        ["000010", "02", "2041-04-03 08:00:01", "贷", "2.10", "10.10", "000016", "CNY", "SYN-2", ""],
        ["000010", "02", "2041-04-03 08:00:02", "贷", "0.50", "10.60", "000017", "CNY", "SYN-3"],
    ]
    for column, text in change.items():
        values[-1][column - 1] = text
    header = [{"value": v, "kind": "text"} for v in labels]
    grid = {n: [{"value": v} for v in cells] for n, cells in enumerate(values, 2)}
    scope = {"member_path": "table.csv", "header_rows": [1]}
    [role] = balances._source_roles_from_grid(scope, header, grid, table_import.CSV_TAIL_COMPLETE_ROWS_PROFILE, "B")
    assert role["source_rows"] == [2, 3] and role["financial_admission"] is False


_CUT = "交易时间\t本方账号\t对方账号\t借贷标志\t交易金额\t{}\t原交易键\n2026-03-07 11:00:00\t0010001\t0010002\t借\t10\t90\t\n" \
       "2026-03-07 12:00:00\t0010001\t0010002\t贷\t110\t005"
_WHOLE = ("本方账号\t交易时间\t借贷标志\t交易金额\t当前余额\t对方账号\t币种\t交易流水号\t原交易键\n"
          "000010\t2041-04-03 08:00:00\t借\t3.80\t8.00\t000015\tCNY\tCB-1\t\n"
          "000010\t2041-04-03 08:00:01\t贷\t2.10\t10.10\t000016\tCNY\tCB-2\t\n"
          "000010\t2041-04-03 08:00:02\t贷\t0.50\t10.60\t000017\tCNY\tCB-3\n")


@pytest.mark.parametrize("raw,amounts,held", [
    (_WHOLE, ["0.50", "2.10", "3.80"], {}), (_CUT.format("余额"), ["10.00"], {3: "row_width"}), (_CUT.format("可用余额"), ["10.00"], {3: "row_width"})],
    ids=["whole", "own", "available"])
def test_today_a_last_record_counts_when_whole_and_asks_when_its_last_figure_may_be_cut(
        client, database, make_case, monkeypatch, raw, amounts, held):
    """F86: a record short of one blank tail cell counts; one that stops within its money waits alone, with a question."""
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    case = make_case()
    base = f"/api/v1/cases/{case}"
    ready = client.post(base + "/imports/preview", files={"file": ("SYN.csv", raw.encode())}).raise_for_status().json()
    job = f"{base}/imports/{ready['import_id']}"
    client.post(job + "/commit", json={"mode": ready["mode"], "mapping": ready["mapping"]}).raise_for_status()
    assert poll(client, case, ready["import_id"])["result"]["ok"] == len(amounts)
    records = client.get(job + "/records").raise_for_status().json()["items"]
    assert {row["source_row"]: row["reason_code"] for row in records if row["flow_id"] is None} == held
    assert database.q_raw("""select source_row from import_records where case_id=? and contains(details_json,'"cut_tail_question"')""",
                          [case]) == [{"source_row": number} for number in held]
    assert sorted(flow["amount"] for flow in client.get(base + "/flows").raise_for_status().json()["items"]) == amounts
