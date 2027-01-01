"""Synthetic own-account statements. Each expected side comes from its physical heading."""
import io
import json
from decimal import Decimal

import pytest

from app import table_amount_sign as sign, table_archive, table_import
from test_explicit_direction_headings_132 import OTHER, OWN, read, signed, simple
from test_folder_evidence import archive
from test_signed_amount_direction import _csv


DC = "交易方向(D:借|C:贷)"
JD = "借贷标志(J:借|D:贷)"
PLAIN = "借贷标志"
REVERSED = "交易方向(D:贷|C:借)"


def _row_sides(plan, expected):
    """Check both endpoints and the physical row, including missing and duplicated postings."""
    assert signed(plan) == list(map(Decimal, expected))
    assert [(row["payer_account"], row["payee_account"]) for row in plan["rows"]] == [
        (OWN, OTHER) if value.startswith("-") else (OTHER, OWN) for value in expected]
    assert plan["stats"]["accepted"] == len(expected)


def _waiting(plan, rows):
    pending = [r for r in plan["records"] if r["disposition"] == "unresolved"]
    assert [r["source_row"] for r in pending] == rows
    assert plan["stats"]["unresolved"] == len(rows)
    for record in pending:
        details = record["details"]
        assert details["financial_effect"] == "undetermined"
        assert "source_ledger_evidence" not in details
        assert json.loads(details[sign.QUESTION])["field"] == "direction"
        assert sign.OPEN_ROW in details


@pytest.mark.parametrize("heading", [DC, "借贷标志(D借C贷)", "收支方向【借D贷C】", "交易方向（Ｃ：贷｜Ｄ：借）",
                                     "借贷方向“D”-借“C”-贷", "收付标志（D:借|C:贷）"])
def test_declared_debits_never_turn_when_j_appears(heading):
    result = read(simple(heading, "DJDJ"))
    _row_sides(result, ["-1.09", "-3.09"])
    _waiting(result, [3, 5])
    assert [r["source_row"] for r in result["records"] if r["disposition"] == "accepted"] == [2, 4]
    for record in result["records"][::2]:
        assert record["details"]["direction_basis"] == "explicit_direction"
        assert sign.QUESTION not in record["details"]
    assert result["documents"][0][table_import.OPEN_FLAGS] == [
        {"header_row": 1, "column": 4, "heading": heading,
         "values": [{"value": "J", "rows": 2, "waiting": 2, "direction": None}]}]


@pytest.mark.parametrize("heading,flags,expected,pending", [
    (DC, "DCDC", ["-1.09", "2.09", "-3.09", "4.09"], []),
    (DC, "DJCD", ["-1.09", "3.09", "-4.09"], [3]),
    (DC, "DD", ["-1.09", "-2.09"], []),
    (DC, "CC", ["1.09", "2.09"], []),
    (DC, "JJ", [], [2, 3]),
    (DC, ["D:借", "C:贷", "收", "付", "J", "X"], ["-1.09", "2.09", "3.09", "-4.09"], [6, 7]),
    (JD, "DJDJ", ["1.09", "-2.09", "3.09", "-4.09"], []),
    ("借贷标志(D贷J借)", "DcJ", ["1.09", "-3.09"], [3]),
    ("资金方向【贷Ｄ借Ｊ】", "ｊＪ", ["-1.09", "-2.09"], []),
    (JD, "DD", ["1.09", "2.09"], []),
    ("交易方向(D:借)", "DJC", ["-1.09"], [3, 4]),
    (REVERSED, "DCDC", [], [2, 3, 4, 5]),
    ("借贷标志(D:借|J:贷)", "DJ", [], [2, 3]),
    ("交易方向(D:借|D:贷)", "DD", [], [2, 3]),
])
def test_closed_books_do_not_complete_themselves_from_the_data(heading, flags, expected, pending):
    plan = read(simple(heading, flags))
    _row_sides(plan, expected)
    _waiting(plan, pending)
    assert not any(sign.QUESTION in r["details"] for r in plan["records"] if r["disposition"] == "accepted")


@pytest.mark.parametrize("extra", ["渠道", "备注", "摘要", "现转标志", "冲正标志", "余额方向", "对方方向", "备注(D:贷|J:借)"])
def test_another_column_cannot_explain_a_letter(extra):
    lines = simple(DC, "DCDJ")
    for row, cell in zip(lines, [extra, "J", "D", "贷", "借"], strict=True):
        row.append(cell)
    plan = read(lines)
    _row_sides(plan, ["-1.09", "2.09", "-3.09"])
    _waiting(plan, [5])


def test_declared_columns_agree_by_meaning_and_disagree_even_on_identical_letters():
    lines = simple(DC, "DCDC")
    for row, cell in zip(lines, [JD, "J", "D", "D", "J"], strict=True):
        row.append(cell)
    for order in (lines, [[*row[:3], row[5], row[4], row[3]] for row in lines]):
        plan = read(order)
        _row_sides(plan, ["-1.09", "2.09"])
        assert [(r["source_row"], r["reason_code"]) for r in plan["records"] if r["disposition"] == "unresolved"] == [
            (4, "conflicting_direction"), (5, "conflicting_direction")]
        for row in plan["records"][2:]:
            assert row["details"]["financial_effect"] == "undetermined"
            evidence = json.loads(row["details"]["source_field_evidence"])
            assert sorted((cell["column_index"], cell["column"], cell["raw"])
                          for cell in evidence if cell["field"] == "direction") == [
                (i + 1, order[0][i], order[row["source_row"] - 1][i]) for i in (3, 5)]


def test_a_later_header_cannot_supply_the_other_half_of_an_earlier_pair():
    lines = simple(PLAIN, "DD") + simple(DC, "JJ") + simple(JD, "DD")
    for day, line in enumerate(lines[1:], 1):
        if line[1] == OWN:
            line[0] = f"2026-06-{day:02} 10:00:00"
    plan = read(lines)
    _row_sides(plan, ["-1.09", "-2.09", "1.09", "2.09"])
    _waiting(plan, [5, 6])
    assert json.loads(plan["records"][0]["details"][sign.QUESTION])["reason"].startswith(sign.LONE_REASON)
    assert sign.QUESTION not in plan["records"][-1]["details"]


def test_an_explicit_book_neither_imports_nor_exports_a_pair_in_an_archive():
    def file(name, heading, flags):
        head, *body = simple(heading, flags)
        return name, _csv(head, body)
    for order in (1, -1):
        raw = archive([file("explicit.csv", DC, "DJDJ"), file("plain.csv", PLAIN, "DD")][::order])
        plan = table_archive.parse(io.BytesIO(raw), structure_reading=True, amount_sign=True, upload_notes=[])
        assert plan["stats"]["currency_direction_totals"] == {"CNY": {"in": "0.00", "out": "7.36"}}
        assert (plan["stats"]["accepted"], plan["stats"]["unresolved"]) == (4, 2)
        notes = plan[table_archive.UPLOAD_NOTES_KEY]
        assert notes["lone"] == ["plain.csv"] and notes["notes"] == []
    raw = archive([file("explicit.csv", DC, "DD")])
    plan = table_archive.parse(io.BytesIO(raw), structure_reading=True, amount_sign=True,
                               upload_notes=[table_archive.LETTER_NOTES["pair"]])
    _row_sides(plan, ["-1.09", "-2.09"])
    assert not any(sign.QUESTION in r["details"] for r in plan["records"])


def test_a_plain_pair_and_the_frozen_reading_keep_the_old_convention():
    _row_sides(read(simple(PLAIN, "DJDJ")), ["1.09", "-2.09", "3.09", "-4.09"])
    _row_sides(read(simple(PLAIN, "CDCD")), ["1.09", "-2.09", "3.09", "-4.09"])
    for version in (28, 29, 30, 31, 32, 33, 34, 35):
        old = read(simple(DC, "DJDJ"), version)
        _row_sides(old, ["1.09", "-2.09", "3.09", "-4.09"])
        assert not any(sign.QUESTION in r["details"] for r in old["records"])


def _with_balances(heading, flags):
    lines = simple(heading, flags)
    # Each step contradicts D debit/C credit, or J 借/D 贷 when the flags are JDJD.
    for row, value in zip(lines, ["账户余额", "101.09", "99.00", "102.09", "98.00"], strict=True):
        row.append(value)
    return lines


@pytest.mark.parametrize("heading,flags", [(DC, "DCDC"), (JD, "JDJD")])
def test_an_opposing_balance_leaves_the_book_question_on_the_correct_account(heading, flags):
    lines = _with_balances(heading, flags)
    next_account = "6200900000000008"
    for n, (key, amount, balance) in enumerate(zip(flags, ["5.70", "6.71", "7.72", "8.73"],
                                                   ["94.30", "101.01", "93.29", "102.02"], strict=True), 5):
        lines.append([f"2026-05-0{n} 10:00:00", next_account, OTHER, key, amount, balance])
    plan = read(lines)
    assert [(r["payer_account"], r["payee_account"], r["amount"]) for r in plan["rows"]] == [
        (OWN, OTHER, Decimal("1.09")), (OTHER, OWN, Decimal("2.09")),
        (OWN, OTHER, Decimal("3.09")), (OTHER, OWN, Decimal("4.09")),
        (next_account, OTHER, Decimal("5.70")), (OTHER, next_account, Decimal("6.71")),
        (next_account, OTHER, Decimal("7.72")), (OTHER, next_account, Decimal("8.73"))]
    details = [r["details"] for r in plan["records"]]
    assert json.loads(details[1][sign.QUESTION])["reason"] == sign.BOOK_DOUBT_REASON
    assert [r.get(sign.DIRECTION_ASKED_BY) for r in details] == ["3", None, "3", "3", None, None, None, None]
    assert all(sign.BREAKPOINT in detail for detail in details[1:4])
    assert all(sign.QUESTION not in detail and sign.BREAKPOINT not in detail for detail in details[4:])


def test_neither_a_balance_nor_a_minus_can_define_a_foreign_key():
    plan = read(_with_balances(DC, "DJDJ"))
    _row_sides(plan, ["-1.09", "-3.09"])
    _waiting(plan, [3, 5])
    assert sign.BREAKPOINT in plan["records"][2]["details"]
    assert sign.QUESTION in plan["records"][2]["details"]
    lines = simple(DC, "DJD")
    lines[2][4] = "-2.09"
    _waiting(read(lines), [3])
    contrary = read(_with_balances(REVERSED, "CDCD"))
    _row_sides(contrary, [])
    _waiting(contrary, [2, 3, 4, 5])


@pytest.mark.parametrize("returned", ["C", "J"])
def test_a_proved_reversal_stays_paired_and_an_undefined_one_cannot_erase_a_debit(returned):
    lines = simple(DC, ["D", returned, "C", "D"])
    for index, (row, extra) in enumerate(zip(lines, [
            ["交易流水号", "是否冲正", "币种"], ["SYN-M0001", "否", "CNY"], ["SYN-M0001", "是", "CNY"],
            ["SYN-M0002", "否", "CNY"], ["SYN-M0003", "否", "USD"]], strict=True)):
        row.extend(extra)
        if index in (1, 2):
            row[4] = "20.01"
    plan = read(lines)
    if returned == "C":
        _row_sides(plan, ["3.09", "-4.09"])
        assert [(r["reason_code"], r["details"]["reversal_pair_row"]) for r in plan["records"][:2]] == [
            ("reversal_pair", "3"), ("reversal_pair", "2")]
    else:
        _row_sides(plan, ["-20.01", "3.09", "-4.09"])
        _waiting(plan, [3])
    assert plan["stats"]["currency_direction_totals"] == {
        "CNY": {"in": "3.09", "out": "0.00" if returned == "C" else "20.01"},
        "USD": {"in": "0.00", "out": "4.09"}}


def _mixed():
    head, *rows = simple(DC, "DJCJDC")
    head.extend(["币种", "交易流水号"])
    for i, (row, currency, amount) in enumerate(zip(
            rows, ["CNY", "CNY", "CNY", "USD", "USD", "USD"],
            ["90071992547409.93", "2.09", "0.07", "4.09", "7.30", "0.01"], strict=True), 1):
        row[4] = amount
        row.extend([currency, f"SYN-FLOW-208-{i}"])
    return head, rows


@pytest.mark.parametrize("suffix", ["csv", "xlsx", "zip"])
def test_cold_bookings_keep_the_undeclared_postings_and_all_cents(client, database, make_case, suffix):
    from app import account_identity, source_ledger
    from test_automatic_table_import import preview
    from test_cross_source_support import cold_reopen
    from test_folder_evidence import complete
    from test_signed_amount_direction import _observations, _records, _xlsx

    cid = int(make_case("SYN printed debit and credit"))
    head, rows = _mixed()
    raw = (_xlsx if suffix == "xlsx" else _csv)(head, rows)
    if suffix == "zip":
        raw = archive([("part.csv", raw)])
    view = preview(client, cid, raw, "letters." + suffix)
    expected = {"CNY": {"in": "0.07", "out": "90071992547409.93"}, "USD": {"in": "0.01", "out": "7.30"}}
    summary = view["table_summary"]
    assert (summary["accepted"], summary["unresolved"], summary["currency_direction_totals"]) == (4, 2, expected)
    task = complete(client, cid, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert task["stage"] == "done", task
    assert account_identity.wait_idle(50)
    source, batch = view["import_id"], task["result"]["batch_id"]
    api = f"/api/v1/cases/{cid}"
    cold_reopen(database)
    assert client.get(f"{api}/sources/{source}/file").raise_for_status().content == raw
    assert client.get(f"{api}/imports/{source}").raise_for_status().json()["result"] == task["result"]
    other = make_case("SYN unrelated case")
    assert client.get(f"/api/v1/cases/{other}/sources/{source}/file").status_code == 404
    assert client.delete(f"/api/batches/{batch}", params={"case_id": other}).status_code == 404
    records = _records(client, cid, view)
    assert {n: row["disposition"] for n, row in records.items()} == {
        2: "imported", 3: "unresolved", 4: "imported", 5: "unresolved", 6: "imported", 7: "imported"}
    assert sorted((q["fact"][-1], q["state"], q["currency"], q["field"], q["flow_id"])
                  for q in source_ledger.open_questions(cid)) == [
        (3, "pending", "CNY", "direction", None), (5, "pending", "USD", "direction", None)]
    for n in (3, 5):
        question = json.loads(records[n]["details"][sign.QUESTION])
        assert [cell for cell in question["cells"] if cell["role"] == "flag"] == [
            {"role": "flag", "heading": DC, "column": 4, "raw": "J"}]
    assert sorted((r["currency"], r["amount"], r["payer_account"], r["payee_account"])
                  for r in _observations(client, cid)) == [
        ("CNY", "0.07", OTHER, OWN), ("CNY", "90071992547409.93", OWN, OTHER),
        ("USD", "0.01", OTHER, OWN), ("USD", "7.30", OWN, OTHER)]
    stats = client.get(api + "/stats").raise_for_status().json()
    assert stats["flows"] == 4
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "90071992547410.00"},
                                      {"currency": "USD", "amount": "7.31"}]
    assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200
    cold_reopen(database)
    assert client.get(api + "/stats").raise_for_status().json()["flows"] == 0
    assert not source_ledger.open_questions(cid)


def _probed_upload(flags):
    head, *rows = simple(DC, flags)
    return _csv(head, rows)


@pytest.mark.parametrize("version,generation", [(33, 116), (35, 124)])
def test_a_stale_direction_preview_refuses_to_commit(client, database, make_case, monkeypatch, version, generation):
    from app import table_structure_reading as structures
    from test_automatic_table_import import preview
    from test_folder_evidence import complete
    from test_printed_clock_118 import _before_hour_reading

    case = make_case("SYN stale directional preview")
    with monkeypatch.context() as old:
        _before_hour_reading(old, version, generation)
        saved = preview(client, case, _probed_upload("DJDJ"))
    assert saved["table_summary"]["currency_direction_totals"] == {"CNY": {"in": "4.18", "out": "6.18"}}
    refused = complete(client, case, saved, ready=bool(saved.get("ready_evidence") or saved.get("layout_review")))
    assert (refused["stage"], refused["error_code"]) == ("error", structures.REPREVIEW)
    for name in ("flows", "import_records", "import_sources", "batches"):
        assert not database.q_raw(f"select 1 from {name} where case_id=?", [case])


@pytest.mark.parametrize("version,generation", [(33, 116), (35, 124)])
@pytest.mark.parametrize("flags", ["DJCJ", "DJDJ"])
def test_upgrade_replays_the_registered_source_without_overwriting_the_original(
        client, database, make_case, monkeypatch, flags, version, generation):
    from app import account_identity
    from app.services import upgrade_reread
    from test_automatic_table_import import preview
    from test_cross_source_support import cold_reopen
    from test_printed_clock_118 import _before_hour_reading
    from test_same_ledger_repeat import _records
    from test_table_currency_region_lifecycle import receipt
    from test_table_structure_reading import committed
    from test_upgrade_reread import facts, revert_current, status

    cid = int(make_case("SYN upgrade of printed keys"))
    raw = _probed_upload(flags)
    with monkeypatch.context() as old:
        _before_hour_reading(old, version, generation)
        original = preview(client, cid, raw)
        job, _, stats = committed(client, cid, original)
    assert account_identity.wait_idle(50)
    source = original["import_id"]
    assert job["result"]["readings"]["table_structure"] == f"table-structure-reading-v{version}"
    before, stored = facts(database, cid), _records(cid, source)
    assert stats["flows"] == (1 if flags == "DJCJ" else 4)
    api = f"/api/v1/cases/{cid}"
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    state = status(client, cid)
    if flags == "DJCJ":
        # D was unbooked. C was already proved. Both J rows stay open.
        assert state["state"] == "current" and state["needs_review"] == [], state
        assert state["summary"]["by_currency"] == [
            {"currency": "CNY", "added": 1, "removed": 0, "changed": 0, "added_amount": "1.09", "removed_amount": "0.00"}]
        assert sorted((r["amount"], r["payer_account"], r["payee_account"]) for r in facts(database, cid)["flows"]) == [
            ("1.09", OWN, OTHER), ("3.09", OTHER, OWN)]
        assert receipt(client, cid, source) == job["result"]
        cold_reopen(database)
        assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
        assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    else:
        # Old DJDJ counted four. Purging two would require human review.
        [review] = state["needs_review"]
        assert (review["source_id"], review["reason"]) == (source, upgrade_reread.LOSES)
        assert upgrade_reread.disputed_payments(cid) == {r["id"] for r in before["flows"]}
        certainty = client.get(api + "/stats").raise_for_status().json()["certainty"]
        assert (certainty["confirmed"]["cnt"], certainty["open"]["cnt"]) == (0, 4)
    cold_reopen(database)
    assert facts(database, cid) == before
    assert _records(cid, source) == stored
    assert receipt(client, cid, source) == job["result"]
    assert client.get(f"{api}/sources/{source}/file").raise_for_status().content == raw


@pytest.mark.parametrize("remove_first", [True, False])
def test_journal_failure_and_independent_supports_keep_exactly_one_booking(
        client, database, make_case, monkeypatch, remove_first):
    from app import account_identity
    from test_automatic_table_import import preview
    from test_cross_source_support import cold_reopen, funds, register, supports, withdraw
    from test_folder_evidence import complete
    from test_signed_amount_direction import _records, _xlsx
    from test_upgrade_reread import facts

    case = int(make_case("SYN two printed books for one posting"))

    def original(heading, keys, encode):
        head, *rows = simple(heading, keys)
        head += ["币种", "交易流水号"]
        for i, row in enumerate(rows):
            row += ["CNY" if i < 2 else "USD", f"SYN-BOOK-{i + 1:04d}"]
        return encode(head, rows)

    first = register(client, case, ("debit.csv", original(DC, "DCDC", _csv)))
    assert account_identity.wait_idle(50)
    before = facts(database, case)
    amounts = [{"currency": "CNY", "amount": "3.18"}, {"currency": "USD", "amount": "7.18"}]
    assert funds(client, case) == (4, amounts)
    data = original(JD, "JDJD", _xlsx)
    view = preview(client, case, data, "pinyin.xlsx")
    ready = bool(view.get("ready_evidence") or view.get("layout_review"))
    insert, failures = database.insert_dataframe, []

    def fail_after_records(table, frame, columns):
        result = insert(table, frame, columns)
        if table == "import_records":
            failures.append(len(frame))
            raise RuntimeError("Synthetic journal failure after the original rows were written")
        return result

    with monkeypatch.context() as inject:
        inject.setattr(database, "insert_dataframe", fail_after_records)
        failed = complete(client, case, view, ready=ready)
    assert failed["stage"] == "error" and failures == [4]
    cold_reopen(database)
    assert facts(database, case) == before
    assert funds(client, case) == (4, amounts)
    # The failed attempt retired its ready revision. Read the very same retained bytes again.
    path = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    refreshed = client.post(path + "/preview", json={
        "mode": view["mode"], "mapping": view["mapping"]}).raise_for_status().json()
    assert refreshed["import_id"] == view["import_id"] and refreshed["preview"] == view["preview"]
    assert refreshed["table_summary"]["currency_direction_totals"] == {
        "CNY": {"in": "2.09", "out": "1.09"}, "USD": {"in": "4.09", "out": "3.09"}}
    again = complete(client, case, refreshed, ready=True)
    assert again["stage"] == "done", again
    assert account_identity.wait_idle(50)
    second = _records(client, case, view)
    assert sorted(second) == [2, 3, 4, 5]
    for n, row in second.items():
        assert (row["disposition"], row["flow_id"]) == ("duplicate", first["rows"][n]["flow_id"])
        assert supports(client, case, row["flow_id"]) == 2
    assert funds(client, case) == (4, amounts)
    removed, remaining = (first, again["result"]) if remove_first else (again["result"], first)
    assert withdraw(client, case, removed) == 200
    cold_reopen(database)
    assert funds(client, case) == (4, amounts)
    for row in second.values():
        proof = client.get(f"/api/v1/cases/{case}/flows/{row['flow_id']}/sources").raise_for_status().json()
        assert [(p["source_id"], p["member_row"]) for p in proof["items"]] == [
            (remaining["source_id"], row["source_row"])]
    assert withdraw(client, case, remaining) == 200
    cold_reopen(database)
    assert funds(client, case)[0] == 0


@pytest.mark.parametrize("heading,cells", [
    (DC, ["D:借", "C:贷", "D:贷", "C:借", "J:借"]),
    (JD, ["J:借", "D:贷", "J:贷", "D:借", "C:贷"]),
])
def test_a_compound_cell_uses_the_letter_of_this_book_and_asks_about_opposing_words(heading, cells):
    plan = read(simple(heading, cells))
    _row_sides(plan, ["-1.09", "2.09", "3.09", "-4.09"])
    _waiting(plan, [6])
    for record in plan["records"][:2]:
        assert record["details"]["direction_basis"] == "explicit_direction"
        assert sign.QUESTION not in record["details"]
    for record in plan["records"][2:4]:
        question = json.loads(record["details"][sign.QUESTION])
        assert question["field"] == "direction" and question["reason"] == sign.OPPOSED_FLAG_REASON


@pytest.mark.parametrize("order", [1, -1])
def test_neighbouring_sheets_have_independent_meanings_even_for_one_letter(order):
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)
    for name, head, flags, own in [
            ("借方", DC, "DJ", OWN), ("拼音", JD, "DJ", "6200900000000005"),
            ("普通", PLAIN, "DD", "6200900000000006")][::order]:
        sheet = book.create_sheet(name)
        header, *rows = simple(head, flags)
        sheet.append(header + ["备注"])
        for row, note in zip(rows, ["J", "交易方向(J:借|D:贷)"], strict=True):
            row[1] = own
            sheet.append(row + [note])
    raw = io.BytesIO()
    book.save(raw)
    plan = table_import.parse(io.BytesIO(raw.getvalue()), suffix=".xlsx", _structure_reading=True, _amount_sign=True)
    assert sorted((r["self_account"], str(r["amount"]), r["payer_account"], r["payee_account"])
                  for r in plan["rows"]) == [
        (OWN, "1.09", OWN, OTHER),
        ("6200900000000005", "1.09", OTHER, "6200900000000005"),
        ("6200900000000005", "2.09", "6200900000000005", OTHER),
        ("6200900000000006", "1.09", "6200900000000006", OTHER),
        ("6200900000000006", "2.09", "6200900000000006", OTHER)]
    assert plan["stats"]["currency_direction_totals"] == {"CNY": {"in": "1.09", "out": "6.36"}}
    assert [(r["details"]["sheet"], r["source_row"]) for r in plan["records"] if r["disposition"] == "unresolved"] == [
        ("借方", 3)]
    assert [(r["details"]["sheet"], r["source_row"]) for r in plan["records"]
            if r["disposition"] == "accepted" and sign.QUESTION in r["details"]] == [("普通", 2)]


@pytest.mark.parametrize("left,right", [(PLAIN, "收付标志"), ("交易方向", "收支方向"), (DC, "收付标志")])
def test_alternating_columns_cannot_form_one_inferred_pair(left, right):
    lines = simple(left, ["D", "", "D", ""])
    for row, cell in zip(lines, [right, "", "J", "", "J"], strict=True):
        row.append(cell)
    for values in (lines, [[*row[:3], row[5], row[4], row[3]] for row in lines]):
        plan = read(values)
        _row_sides(plan, ["-1.09", "-3.09"])
        _waiting(plan, [3, 5])
        asks = [r["source_row"] for r in plan["records"]
                if r["disposition"] == "accepted" and sign.QUESTION in r["details"]]
        assert asks == ([] if left == DC else [2])


@pytest.mark.parametrize("heading", [JD, REVERSED])
def test_an_older_amount_reader_cannot_treat_a_new_caption_as_bare_d(heading):
    head, *body = simple(heading, "DJDC")
    raw = _csv(head, body)
    current = table_import.parse(raw, suffix=".csv", _structure_reading=True, _amount_sign=False)
    _row_sides(current, ["1.09", "-2.09", "3.09"] if heading == JD else [])
    assert current["stats"]["unresolved"] == (1 if heading == JD else 4)
    for amount in (False, 29, True):
        old = table_import.parse(raw, suffix=".csv", _structure_reading=33, _amount_sign=amount)
        _row_sides(old, [])
        assert old["stats"]["unresolved"] == 4


def test_the_rule_only_source_review_agrees_with_the_column_and_keeps_j_open(
        client, database, make_case, monkeypatch):
    from test_automatic_table_import import preview
    from test_import_posting_role_trial import no_models

    no_models(client, monkeypatch)
    case = make_case("SYN physical direction review")
    for heading, flags, expected in [(DC, "DJC", ["out", None, "in"]), (JD, "DJC", ["in", "out", None])]:
        head, *rows = simple(heading, flags)
        view = preview(client, case, _csv(head, rows))
        url = f"/api/v1/cases/{case}/imports/{view['import_id']}/layout-review/model-trial"
        for number, direction in enumerate(expected, 2):
            reply = client.post(url, json={
                "member_path": "table.csv", "header_row": 1, "source_row": number,
                "field": "own_direction_amount", "revision": view["layout_review"]["revision"]
            }).raise_for_status().json()
            assert (reply["first_calls"], reply["recheck_calls"]) == (0, 0)
            if not direction:
                assert (reply["state"], reply["reason"]) == ("pending", "source_direction_question")
                assert "source_posting_roles" not in reply["packet"]["facts"]
                continue
            assert (reply["state"], reply["reason"]) == ("rule", "source_posting_roles_rule")
            proof = reply["packet"]["facts"]["source_posting_roles"]
            assert (proof["direction_column"], proof["amount_column"], proof["financial_admission"]) == (4, 5, False)
            assert proof["rows"] == [{"source_row": number, "direction": direction, "amount_column": 5}]
    assert not database.q_raw("select 1 from flows where case_id=?", [case])


@pytest.mark.parametrize("heading,flags,valid", [
    (DC, ("C", "D"), True), (JD, ("D", "J"), True),
    (JD, ("C", "D"), False), (REVERSED, ("C", "D"), False),
])
def test_only_the_original_columns_own_keys_can_prove_a_balance_column(client, make_case, heading, flags, valid):
    from test_automatic_table_import import preview
    from test_import_balance_rule import OPEN_BALANCE, evidence, frozen, ledger

    data = ledger(OPEN_BALANCE.replace("收付标志", heading), flags=flags)
    view = preview(client, make_case("SYN independent balance proof"), data)
    assert evidence(view, "balance") == ([(6, "rule_verified")] if valid else [])
    assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if valid else [])
    if valid:
        assert view["table_summary"]["reason_counts"] == {"transaction_valid": 24}
    else:
        assert view["table_summary"]["unresolved"] == (16 if heading == JD else 24)


@pytest.mark.parametrize("heading,foreign", [(DC, "J"), (JD, "C")])
def test_the_user_may_answer_only_the_undefined_key_and_revoke_it(client, make_case, heading, foreign):
    from test_automatic_table_import import preview
    from test_direction_values import reread, said, values

    cid = make_case("SYN column answer")
    head, *rows = simple(heading, ["D", foreign, "D", foreign])
    view = preview(client, cid, _csv(head, rows))
    [column] = said(view)
    assert column["values"] == [{"value": foreign, "rows": 2, "waiting": 2, "direction": None}]
    refused = reread(client, cid, view, direction_values=values({"D": "in" if heading == DC else "out"}))
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "direction_values_invalid"
    assigned = reread(client, cid, view, direction_values=values({foreign: "out"})).raise_for_status().json()
    assert assigned["table_summary"]["accepted"] == 4
    assert assigned["table_summary"]["currency_direction_totals"] == {
        "CNY": {"in": "0.00", "out": "10.36"} if heading == DC else {"in": "4.18", "out": "6.18"}}
    cleared = reread(client, cid, assigned, direction_values=[]).raise_for_status().json()
    assert said(cleared) == [column]
    assert cleared["table_summary"]["currency_direction_totals"] == view["table_summary"]["currency_direction_totals"]


@pytest.mark.parametrize("heading,flags", [
    (DC, ["C-贷-CNY", "D-USD", "J-借-CNY", "C-借-CNY"]),
    (JD, ["D-贷-CNY", "J-USD", "C-贷-CNY", "D-借-CNY"]),
])
def test_currency_in_a_compound_flag_does_not_restore_a_foreign_convention(heading, flags):
    plan = read(simple(heading, flags))
    _row_sides(plan, ["1.09", "-2.09"])
    _waiting(plan, [4, 5])
    assert plan["stats"]["currency_direction_totals"] == {
        "CNY": {"in": "1.09", "out": "0.00"}, "USD": {"in": "0.00", "out": "2.09"}}
    assert not any(sign.QUESTION in row["details"] for row in plan["records"][:2])


def test_comments_cannot_open_or_close_an_unlabelled_direction_column():
    lines = simple(PLAIN, "DDJJ")
    for row, note in zip(lines, ["备注", "借贷标志", "交易方向(D:借|C:贷)", "D", "J"], strict=True):
        row.append(note)
    plan = read(lines)
    _row_sides(plan, ["1.09", "2.09", "-3.09", "-4.09"])
    assert not any(sign.QUESTION in row["details"] for row in plan["records"])


@pytest.mark.parametrize("heading,accepted,totals", [
    ("收付标志（D:借|C:贷）", 2, {"in": "0.00", "out": "4.18"}),
    ("收付标志（J:借|D:贷）", 4, {"in": "4.18", "out": "6.18"}),
])
def test_public_routing_keeps_letters_out_of_the_numeric_recheck_profile(client, make_case, heading, accepted, totals):
    from test_automatic_table_import import preview

    head, *rows = simple(heading, "DJDJ")
    view = preview(client, make_case("SYN letter and numeric boundaries"), _csv(head, rows))
    summary = view["table_summary"]
    assert summary["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
    assert view["mapping"]["direction"] == heading
    assert (summary["accepted"], summary["unresolved"]) == (accepted, 4 - accepted)
    assert summary["currency_direction_totals"] == {"CNY": totals}
    assert "direction_recheck" not in summary["documents"][0]


def test_an_answer_after_cold_reopen_is_local_to_the_undefined_row(client, database, make_case):
    from app import account_identity, source_ledger
    from test_cross_source_support import cold_reopen, register
    from test_import_balance_rule import _ways
    from test_row_direction_answer import settle

    case = int(make_case("SYN one open J"))
    register(client, case, ("one.csv", _probed_upload("DJDJ")))
    assert account_identity.wait_idle(50)
    cold_reopen(database)
    assert _ways(case) == {2: "out", 4: "out"}
    settle(client, database, case, "in", row=3)
    cold_reopen(database)
    assert _ways(case) == {2: "out", 3: "in", 4: "out"}
    assert [q["fact"][-1] for q in source_ledger.open_questions(case)] == [5]
    settle(client, database, case, None, row=3)
    cold_reopen(database)
    assert _ways(case) == {2: "out", 4: "out"}
    assert sorted(q["fact"][-1] for q in source_ledger.open_questions(case)) == [3, 5]


def test_an_independently_proved_negative_reversal_has_two_reciprocal_records():
    rows = [["交易时间", "本方账号", "对方账号", DC, "交易金额", "交易流水号", "是否冲正", "币种"],
            ["2026-05-01 10:00:00", OWN, OTHER, "D", "10.01", "SYN-T0001", "否", "CNY"],
            ["2026-05-02 10:00:00", OWN, OTHER, "J", "-10.01", "SYN-T0001", "是", "CNY"],
            ["2026-05-03 10:00:00", OWN, OTHER, "D", "3.09", "SYN-T0002", "否", "CNY"]]
    result = read(rows)
    _row_sides(result, ["-3.09"])
    assert [(r["source_row"], r["disposition"], r["reason_code"], r["details"].get("reversal_pair_row"))
            for r in result["records"]] == [
        (2, "non_transaction", "reversal_pair", "3"), (3, "non_transaction", "reversal_pair", "2"),
        (4, "accepted", "transaction_valid", None)]
