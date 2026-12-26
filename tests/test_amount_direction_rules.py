"""The direction order D4 and the F1 items, through the public v1 API.

Rulings of 2026-12-04 (D4, D6; fix list F1): split 收入/支出 columns decide
by column, a sign shared by most of a column being only notation; one amount
column follows a flag and a sign that agree, or the one written; a conflict,
an unwritten direction or a held negative goes to the balance chain, then to
the decision channel (2+1), and stays a no-money observation when nothing
decides it. A written, consistent direction is never overturned by the
balance chain. Expected values are worked by hand from synthetic rows.
"""
import json

import pytest

from test_signed_amount_direction import (A, B, C, D, _csv, _graph_edges, _import, _money_flows, _records,
                                          _stats, _totals)


def _question(record):
    return json.loads(record["details"]["amount_sign_question"])


def test_f1_one_amount_column_without_a_flag_books_both_signs(client, make_case):
    case_id = make_case("F1 single column")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种"]
    view, job = _import(client, case_id, "single.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "+100", "CNY"], ["2030-02-01 10:00:00", A, C, "-20", "CNY"]]))
    assert job["result"]["ok"] == 2
    assert _money_flows(client, case_id) == [(A, C, "20.00"), (B, A, "100.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "120.00"}


def test_f1_a_parenthesised_amount_is_a_negative(client, make_case):
    case_id = make_case("F1 parentheses")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种"]
    _import(client, case_id, "paren.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "(20.00)", "CNY"], ["2030-02-01 10:00:00", A, C, "35.00", "CNY"]]))
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (C, A, "35.00")]


def test_f1_a_blank_currency_on_a_booked_negative_reads_as_cny(client, make_case):
    case_id = make_case("F1 blank currency")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种"]
    view, job = _import(client, case_id, "blank.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "-20.00", "出", ""], ["2030-02-01 10:00:00", A, C, "35.00", "进", "CNY"]]))
    assert job["result"]["ok"] == 2
    assert _totals(_stats(client, case_id)) == {"CNY": "55.00"}


def test_d4_a_whole_expense_column_written_negative_is_notation(client, make_case):
    case_id = make_case("D4 expense notation")
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "交易币种"]
    view, job = _import(client, case_id, "notation.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "", "-20.00", "CNY"], ["2030-02-01 10:00:00", A, C, "", "-30.00", "CNY"]]))
    assert job["result"]["ok"] == 2
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (A, C, "30.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "50.00"}


def test_d4_a_minority_sign_in_an_income_column_is_its_reversal_and_the_chain_agrees(client, make_case):
    case_id = make_case("D4 income reversal")
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "余额", "交易币种"]
    view, job = _import(client, case_id, "income.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "100.00", "", "1100.00", "CNY"],
        ["2030-02-01 10:00:00", A, B, "200.00", "", "1300.00", "CNY"],
        ["2030-02-01 11:00:00", A, B, "-100.00", "", "1200.00", "CNY"]]))
    assert job["result"]["ok"] == 3
    records = _records(client, case_id, view)
    assert {row: item["disposition"] for row, item in records.items()} == {2: "imported", 3: "imported", 4: "imported"}
    assert _money_flows(client, case_id) == [(A, B, "100.00"), (B, A, "100.00"), (B, A, "200.00")]


def test_d4_the_balance_chain_decides_a_flag_and_sign_conflict(client, make_case):
    case_id = make_case("D4 chain decides conflict")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种"]
    view, job = _import(client, case_id, "chain.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "50.00", "进", "150.00", "CNY"],
        ["2030-02-01 10:00:00", A, C, "-35.00", "进", "115.00", "CNY"]]))
    assert job["result"]["ok"] == 2
    records = _records(client, case_id, view)
    assert records[3]["details"]["direction_basis"] == "source_running_balance"
    assert _money_flows(client, case_id) == [(A, C, "35.00"), (B, A, "50.00")]


def test_d4_the_balances_read_a_negative_beside_a_flag(client, make_case):
    """出 -20.00 that raises the balance by 20.00 is money received where another 出 is written without a minus and
    lowers it. Where it is the only 出, one balance may be a row left out: it counts so and asks
    (2026-12-25)."""
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种"]
    rows = [["2030-02-01 09:00:00", A, B, "50.00", "进", "150.00", "CNY"],
            ["2030-02-01 10:00:00", A, C, "-20.00", "出", "170.00", "CNY"]]
    case_id = make_case("D4 flagged negative")
    view, job = _import(client, case_id, "taken-back.csv", _csv(headers, [
        *rows, ["2030-02-01 11:00:00", A, B, "30.00", "出", "140.00", "CNY"], ["2030-02-01 12:00:00", A, B, "6.00", "出", "134.00", "CNY"]]))
    assert job["result"]["ok"] == 4
    assert _records(client, case_id, view)[3]["details"]["direction_basis"] == "source_running_balance"
    assert _money_flows(client, case_id) == sorted([(A, B, "30.00"), (A, B, "6.00"), (B, A, "50.00"), (C, A, "20.00")])
    alone = make_case("D4 flagged negative alone")
    view, _ = _import(client, alone, "alone.csv", _csv(headers, rows))
    assert "amount_sign_question" in _records(client, alone, view)[3]["details"]
    assert _money_flows(client, alone) == [(B, A, "50.00"), (C, A, "20.00")]


def test_ruling1_an_all_positive_table_without_flags_follows_the_chain_or_the_channel(client, make_case):
    case_id = make_case("Ruling 1 all positive")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种"]
    view, job = _import(client, case_id, "positive.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "10.00", "100.00", "CNY"],
        ["2030-02-01 10:00:00", A, B, "20.00", "120.00", "CNY"],
        ["2030-02-01 11:00:00", A, C, "30.00", "90.00", "CNY"]]))
    records = _records(client, case_id, view)
    # The first row has no preceding balance: the decision channel.
    assert (records[2]["disposition"], records[2]["reason_code"]) == ("unresolved", "missing_direction")
    assert _question(records[2])["candidates"] == ["in", "out"]
    assert _money_flows(client, case_id) == [(A, C, "30.00"), (B, A, "20.00")]
    other = make_case("Ruling 1 without balances")
    view, job = _import(client, other, "plain.csv", _csv(["交易时间", "本方账号", "对方账号", "交易金额", "交易币种"], [
        ["2030-02-01 09:00:00", A, B, "10.00", "CNY"], ["2030-02-01 10:00:00", A, C, "20.00", "CNY"]]))
    assert job["result"]["ok"] == 0 and _money_flows(client, other) == []
    assert all("amount_sign_question" in item["details"] for item in _records(client, other, view).values())


def test_ruling5_a_non_closed_perspective_note_turns_sign_reading_off(client, make_case):
    case_id = make_case("Ruling 5 perspective note")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种", "备注"]
    rows = [["2030-02-01 09:00:00", A, B, "-20.00", "CNY", ""], ["2030-02-01 10:00:00", A, C, "-30.00", "CNY", ""]]
    note = "正负号按对方视角"
    # A line of the source's own below its rows, or a column kept for such notes.
    kept = [*headers[:-1], "金额符号约定"]
    for name, content in (("line.csv", _csv(headers, [*rows, ["注：", "", "", "", "", note]])),
                          ("column.csv", _csv(kept, [[*rows[0][:-1], note], rows[1]]))):
        view, job = _import(client, case_id, name, content)
        assert job["result"]["ok"] == 0
        records = {number: item for number, item in _records(client, case_id, view).items() if number < 4}
        assert all(item["reason_code"] == "negative_amount" and "amount_sign_question" in item["details"]
                   for item in records.values())


def test_a_perspective_a_transaction_notes_changes_no_direction(client, make_case):
    """Its remark is the parties' own (user ruling of 2026-12-24): both rows count as without it."""
    case_id = make_case("Perspective in a remark")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种", "备注"]
    _, job = _import(client, case_id, "note.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "-20.00", "CNY", "正负号按对方视角"],
        ["2030-02-01 10:00:00", A, C, "-30.00", "CNY", ""]]))
    assert job["result"]["ok"] == 2
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (A, C, "30.00")]


def test_ruling8_a_conflict_without_a_deciding_rule_is_a_question_and_a_no_money_observation(client, make_case):
    case_id = make_case("Ruling 8 conflict")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种"]
    view, job = _import(client, case_id, "conflict.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "-100.00", "收", "CNY"]]))
    assert job["stage"] == "done" and job["result"]["ok"] == 0
    record = _records(client, case_id, view)[2]
    assert (record["disposition"], record["reason_code"]) == ("unresolved", "sign_direction_conflict")
    assert record["details"]["reason"].startswith("金额符号与收付标志矛盾")
    question = _question(record)
    assert question["candidates"] == ["in", "out"]
    assert {cell["role"]: cell["raw"] for cell in question["cells"]}.items() >= {"amount": "-100.00", "flag": "收"}.items()
    assert _money_flows(client, case_id) == []
    # The source relation is drawn without money, in the flag's own label,
    # and carries the yellow dot's question.
    assert _graph_edges(client, case_id) == {}
    graph = client.get("/api/graph", params={"case_id": case_id}).json()
    edge = next(item for item in graph["edges"] if item.get("kind") == "source_ledger")
    assert (edge["source"], edge["target"], edge["direction_question"]["count"]) == (B, A, 1)


def test_d6_a_marked_reversal_pairs_with_its_original(client, make_case):
    case_id = make_case("D6 marked reversal")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种", "交易流水号", "是否冲正"]
    view, job = _import(client, case_id, "marked.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "-20.00", "CNY", "SYN-M1", "否"],
        ["2030-02-01 09:10:00", A, B, "20.00", "CNY", "SYN-M1", "是"],
        ["2030-02-01 10:00:00", A, C, "-30.00", "CNY", "SYN-M2", "否"],
        ["2030-02-01 11:00:00", A, D, "5.00", "CNY", "SYN-M3", "是"]]))
    records = _records(client, case_id, view)
    assert [records[row]["reason_code"] for row in (2, 3)] == ["reversal_pair", "reversal_pair"]
    # A marked row without its original counts by its sign, and shows that its original is unknown (2026-12-24).
    assert records[5]["disposition"] == "imported" and records[5]["details"]["reversal_note"]
    assert sorted(_money_flows(client, case_id)) == sorted([(A, C, "30.00"), (D, A, "5.00")])


# M4: a ready prepared before the reading is read both ways; a new preview is
# asked for exactly when a row's disposition, parties, amount, own account or
# time differ. An unexplained code without a balance is held either way.
@pytest.mark.parametrize("row,differs", [
    (["2030-02-01 09:00:00", A, B, "-20.00", "出", "CNY", ""], True),
    # F4, F6 and F49 change rows without a negative amount.
    (["2030-02-01 09:00:00", A, B, "20.00", "出", "CNY", "交易关闭"], True),
    (["2030-02-01 09:00:00", A, B, "20.00", "来账", "CNY", ""], True),
    # The code row is held either way, but for another reason (the reading
    # asks its 2+1 question): rows are compared whole, reasons too.
    (["2030-02-01 09:00:00", A, B, "20.00", "1", "CNY", ""], True)], ids=["negative", "status", "word", "code"])
def test_a_ready_previewed_before_the_reading_asks_for_a_new_preview(client, database, make_case, row, differs):
    from app import table_amount_sign
    case_id = make_case("Repreview")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易状态"]
    blob = _csv(headers, [row])
    response = client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": ("old.csv", blob)})
    view = response.json()
    stored = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                       [view["import_id"]])[0]["request_json"])
    assert stored["_readings"][table_amount_sign.RECEIPT_KEY] == table_amount_sign.VERSION
    stored["_readings"].pop(table_amount_sign.RECEIPT_KEY)
    database.x("update import_sessions set request_json=? where import_id=?",
               [json.dumps(stored, ensure_ascii=False), view["import_id"]])
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    client.post(base + "/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []})
    import time
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    if differs:
        assert job["stage"] == "error" and "amount_sign_repreview" in json.dumps(job, ensure_ascii=False)
    else:
        assert job["stage"] == "done"
    assert _money_flows(client, case_id) == []


def test_old_negative_observation_is_replaced_after_withdrawing_and_uploading_again(client, database, make_case):
    """An old case is not replayed on reopen. Withdrawing the old import and
    uploading the same bytes again books the row under the new reading,
    with no field conflict."""
    case_id = make_case("Withdraw and upload again")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种"]
    blob = _csv(headers, [["2030-02-01 09:00:00", A, B, "-20.00", "出", "CNY"],
                          ["2030-02-01 10:00:00", A, C, "35.00", "进", "CNY"]])
    from app import table_amount_sign
    original = table_amount_sign.classify

    def former(**kwargs):  # The former reading: a negative is a source-only observation.
        return None if kwargs["negative"] else original(**kwargs)

    import app.table_import as reader
    reader.table_amount_sign.classify = former
    try:
        view, job = _import(client, case_id, "old.csv", blob)
    finally:
        reader.table_amount_sign.classify = original
    assert job["result"]["ok"] == 1 and _totals(_stats(client, case_id)) == {"CNY": "35.00"}
    # Reopen: nothing is replayed.
    with database._lock:
        database._con.close()
        database._con = None
        database.con()
    assert _totals(_stats(client, case_id)) == {"CNY": "35.00"}
    withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                              params={"expected_batch_id": job["result"]["batch_id"]})
    assert withdrawn.status_code == 200, withdrawn.text
    again, job = _import(client, case_id, "old.csv", blob)
    records = _records(client, case_id, again)
    assert {row: item["disposition"] for row, item in records.items()} == {2: "imported", 3: "imported"}
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (C, A, "35.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "55.00"}


def test_booked_signed_rows_questions_and_pairs_survive_a_case_package(client, make_case):
    from test_mirror_pending_groups import export_import
    case_id = make_case("Package round trip")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号"]
    _import(client, case_id, "package.csv", _csv(headers, [
        ["2030-02-01 08:00:00", A, B, "10.00", "进", "100.00", "CNY", "SYN-P0"],
        ["2030-02-01 09:00:00", A, B, "-20.00", "出", "80.00", "CNY", "SYN-P1"],
        ["2030-02-01 10:00:00", A, C, "-35.00", "进", "", "CNY", "SYN-P2"],
        ["2030-02-01 11:00:00", A, D, "-7.00", "进", "", "CNY", "SYN-P3"],
        ["2030-02-01 11:05:00", A, D, "7.00", "出", "", "CNY", "SYN-P3"]]))
    # SYN-P1: 100.00 -> 80.00 proves 出 -20.00 a payment.
    # SYN-P3: -7.00 进 contradicts its sign (a question) and 7.00 出 reads out;
    # a minus beside 进 takes received money back, so both are money out and
    # no pair: 7.00 出 counts, the other waits (2026-12-23).
    before = (_money_flows(client, case_id), _totals(_stats(client, case_id)))
    assert before == ([(A, B, "20.00"), (A, D, "7.00"), (B, A, "10.00")], {"CNY": "37.00"})
    _, restored = export_import(client, case_id)
    assert (_money_flows(client, restored), _totals(_stats(client, restored))) == before


def test_f1_the_legacy_feedback_package_reader_books_a_consistent_negative(client, make_case, legacy_feedback_reader):
    """F1 item 4: the legacy feedback package reader (funds-trace-bank-feedback-v11)
    books 出 with -100.00, and a negative without a flag, as outflows; 进
    against a negative is a sign conflict and adds no money."""
    from test_feedback_import_api import archive, complete, preview, transaction
    case_id = make_case("F1 legacy feedback")
    content = archive([
        transaction(**{"交易流水号": "SYN-F1", "交易金额": "-100.00", "收付标志": "出"}),
        transaction(**{"交易流水号": "SYN-F2", "交易金额": "-7.00", "收付标志": "", "交易时间": "2026-01-01 10:01:00"}),
        transaction(**{"交易流水号": "SYN-F3", "交易金额": "-3.00", "收付标志": "进", "交易时间": "2026-01-01 10:02:00"}),
        transaction(**{"交易流水号": "SYN-F4", "交易金额": "5.00", "收付标志": "进", "交易时间": "2026-01-01 10:03:00"})])
    view = preview(client, case_id, content)
    assert view["table_summary"] is None or view.get("feedback_summary", {}).get("profile", "") != ""
    job = complete(client, case_id, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    flows = sorted((row["payer_account"], row["payee_account"], row["amount"])
                   for row in client.get(f"/api/v1/cases/{case_id}/flows",
                                         params={"granularity": "observations"}).json()["items"])
    assert flows == [("SYN-A", "SYN-B", "100.00"), ("SYN-A", "SYN-B", "7.00"), ("SYN-B", "SYN-A", "5.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "112.00"}
    from test_mirror_pending_groups import export_import
    _, restored = export_import(client, case_id)
    assert _totals(_stats(client, restored)) == {"CNY": "112.00"}


def test_ruling8_graph_exports_state_the_rows_whose_direction_is_undecided(client, make_case):
    from test_export_pending_note import descriptions
    case_id = make_case("Ruling 8 export note")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种"]
    _import(client, case_id, "export.csv", _csv(headers, [
        ["2030-02-01 09:00:00", A, B, "-100.00", "收", "CNY"],
        ["2030-02-01 10:00:00", A, C, "-20.00", "出", "CNY"]]))
    # L2: a two-ended orientation is counted apart.
    _import(client, case_id, "two-ended.csv", _csv(["交易时间", "付款人账号", "收款人账号", "交易金额", "交易币种", "交易状态"], [
        ["2030-02-01 11:00:00", A, D, "-5.00", "CNY", "成功"],
        ["2030-02-01 12:00:00", A, D, "6.00", "CNY", "处理中"]]))
    # 处理中 is no record of a failure: the row counts, and its question is no undecided row.
    _graph_edges(client, case_id)
    ids = [row["id"] for row in client.get(f"/api/v1/cases/{case_id}/flows",
                                           params={"granularity": "observations"}).json()["items"]]
    png, pdf = descriptions(client, case_id, ids)
    # The export names the money of the held rows beside their number (source_ledger, note of undecided directions).
    note = ("另有 1 条记录收付方向未能认定，本案 1 条两端式记录付收方向未能认定，"
            "其中收付方向未定的原行金额 100.00 CNY（1 条），均待判定，未计入资金统计")
    assert note in png and note in pdf


def test_trial_coded_csv_reads_a_reversal_worded_negative_by_the_balance_chain_only(client, database, make_case, monkeypatch):
    """Trial v98 aligned with D4/D6: "D:借 -x 冲正" agrees in flag and sign but
    its wording marks a reversal, so neither decides it. The balance chain
    does when the balance moved by exactly the amount (here it rose: the
    money came back); otherwise its minus takes the flag back (2026-12-24), and
    without an original in the table it counts and waits for 2+1."""
    from test_automatic_table_import import coded_bank_csv, complete, preview
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    for index, (balance, expected, booked) in enumerate((("95.00", ("imported", "transaction_valid"), ["1.25", "25.13", "4.25"]),
                                                         ("97.13", ("imported", "transaction_valid"), ["1.25", "25.13", "4.25"]))):
        case_id = make_case(f"Trial coded reversal {index}")
        payload = coded_bank_csv([
            ("C:贷", "25.13", "100.13", "人民币", "10", "", "SYN-PEER"),
            ("D:借", "-4.25", "95.88", "人民币", "10", "", "SYN-PEER"),
            ("D:借", "-1.25", balance, "人民币", "10", "转账冲正", "SYN-PEER"),
        ])
        view = preview(client, case_id, payload)
        assert view["table_summary"]["profile"] == "funds-trace-table-v98"
        receipt = complete(client, case_id, view)
        assert receipt["stage"] == "done"
        records = {item["source_row"]: item for item in client.get(
            f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]}
        assert (records[4]["disposition"], records[4]["reason_code"]) == expected
        assert "possible_reversal_pair" in records[4]["details"]
        flows = {row["amount"]: row for row in client.get(f"/api/v1/cases/{case_id}/flows",
                                                          params={"granularity": "observations"}).json()["items"]
                 if row.get("source_ledger") is None}
        assert sorted(flows) == ["1.25", "25.13", "4.25"]
        assert flows["1.25"]["payee_account"] == "000SYN-ACCOUNT"
        assert records[4]["details"]["possible_reversal_reason"]


def test_ruling6_a_direct_read_two_ended_negative_is_registered_for_the_decision_channel(client, make_case, monkeypatch):
    from earlier_program import earlier_program
    from test_mirror_pending_groups import export_import
    earlier_program(monkeypatch)  # v179; 原币金额 alone is an ordinary amount since table-structure-reading-v15.
    case_id = make_case("Ruling 6 direct read")
    content = ("交易时间,付款方账号,收款方账号,原币金额,货币名称\n"
               "2030-03-04 09:10:11,0000100000001,0000200000002,-100.00,人民币\n"
               "2030-03-04 09:11:11,0000100000001,0000200000002,30.00,人民币\n"
               "2030-03-05 09:10:11,0000100000001\n").encode()
    view, job = _import(client, case_id, "direct.csv", content)
    assert view["table_summary"]["profile"] == "funds-trace-table-v179"
    record = _records(client, case_id, view)[2]
    assert record["disposition"] == "unresolved" and _question(record)["field"] == "orientation"
    assert _totals(_stats(client, case_id)) == {"CNY": "30.00"}
    _, restored = export_import(client, case_id)
    assert _totals(_stats(client, restored)) == {"CNY": "30.00"}
