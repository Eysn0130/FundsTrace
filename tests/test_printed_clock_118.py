"""Synthetic printed times. Expected intervals and amounts come from the literal rows."""
import json

import pytest

from app import source_ledger, time_precision
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen, register
from test_exported_codes import _read
from test_table_structure_reading import basis, committed, lines, records


HEAD = ["日期", "时间", "本方账号", "对方账号", "收付标志", "交易金额"]
PAYMENT = ["6200000000000001", "6200000000000002", "出", "12.34"]
DAY = "2025-08-31"


def _ready_clock(client, cid, view, number=2):
    ready = view.get("ready_evidence") or view["layout_review"]
    [document] = view["table_summary"]["documents"]
    return client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/ready-evidence/recorded-clock", json={
        "revision": ready["revision"], "member_path": document["member_path"], "source_row": number}).raise_for_status().json()


def test_four_printed_hours_survive_lookup_without_inventing_a_minute(client, database, make_case):
    from test_time_playback_date_only import projection, unknown

    cid = make_case("SYN printed hour")
    raw = lines(HEAD, *([DAY, "上午10时", *PAYMENT] for _ in range(4)))
    view = preview(client, cid, raw)
    clock = _ready_clock(client, cid, view)
    assert (clock["state"], clock["reason"], clock["resolution"]) == ("pending", "role_unproved", None)
    assert [(w["column"], w["raw"]) for w in clock["witnesses"]] == [(1, DAY), (2, "上午10时")]
    job, flows, stats = committed(client, cid, view)
    assert (job["result"]["ok"], len(flows), stats["flows"]) == (4, 4, 4)
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "49.36"}]
    cold_reopen(database)
    base = f"/api/v1/cases/{cid}"
    assert client.get(base + f"/sources/{view['import_id']}/file").raise_for_status().content == raw
    for first, last in [(DAY, DAY), (DAY + " 10:00", DAY + " 10:59:59.999999")]:
        found = client.get(base + "/flows", params={"time_from": first, "time_to": last}).raise_for_status().json()
        assert (found["total"], found["amount_totals"]) == (4, [{"currency": "CNY", "amount": "49.36"}])
    ids = {int(flow["id"]) for flow in flows}
    assert len(ids) == 4
    for entry in found["items"]:
        assert (entry["payer_account"], entry["payee_account"], entry["amount"]) == (*PAYMENT[:2], "12.34")
        assert not entry["trade_time_utc"] and not entry["written_midnights"]
        card = client.get(base + f"/flows/{entry['id']}/sources").raise_for_status().json()
        [note] = card["account_readings"]
        assert "上午10时" in note and "10:00 至 11:00（不含）" in note
        [source] = card["items"]
        assert source["source_id"] == view["import_id"]
        assert json.loads(source["record_details"]["table_structure_basis"])["clock_interval"]["precision"] == "hour"
    proof = time_precision.evidence(cid, ids)
    assert proof.keys() == ids
    for locator in proof.values():
        assert time_precision.bounded_hour(DAY + " 00:00:00", locator) == 10
        for stamp in (DAY + " 10:00:00", DAY + " 11:00:00", "2026-05-01 10:00:00"):
            assert time_precision.of(stamp, locator) == (None, None)
            assert not time_precision.writes_seconds(locator, stamp=stamp)
            assert time_precision.bounded_hour(stamp, locator) is None
        assert time_precision.bounded_hour("2026-05-01 00:00:00", locator) is None
    client.post("/api/track", json={"case_id": cid, "flow_ids": sorted(ids)}).raise_for_status()
    frame = projection(client, cid, until=DAY + " 10:30:00")
    assert frame["transaction_count"] == 0 and unknown(frame) == (4, stats["amount_totals"])
    journal = records(client, cid, view)
    assert [row["source_row"] for row in journal] == [2, 3, 4, 5]
    for record in journal:
        cells = json.loads(record["details"]["source_time_evidence"])["values"]
        assert [(cell["column_index"], cell["raw"]) for cell in cells] == [(1, DAY), (2, "上午10时")]
        assert basis(record).get("clock_interval") == {
            "column": 2, "precision": "hour", "start": "2025-08-31 10:00", "end_exclusive": "2025-08-31 11:00"}


@pytest.mark.parametrize("raw_day, expected", [
    ("20260508", "2026-05-08"), ("2026-05-01", "2026-05-01"), ("2026/05/01", "2026-05-01"),
])
def test_the_interval_uses_the_written_day(raw_day, expected):
    plan = _read(HEAD, [raw_day, "上午10时", *PAYMENT])
    [row], [record] = plan["rows"], plan["records"]
    assert row["trade_time"].date().isoformat() == expected
    assert basis(record).get("clock_interval") == {
        "column": 2, "precision": "hour", "start": expected + " 10:00", "end_exclusive": expected + " 11:00"}


@pytest.mark.parametrize("paid, returned", [
    ("上午10时", "上午9时"), ("上午10时", "上午10时"), ("上午10时", "10:01:00"), ("10:05:00", "上午10时"),
    ("93005000", "93005001"),
])
@pytest.mark.parametrize("endpoints", [False, True])
def test_a_day_marker_cannot_order_a_reversal(paid, returned, endpoints):
    # Neither a named original nor any balance proves the order. The earlier hour is impossible,
    # and the other clocks overlap. Swapping physical positions supplies no additional evidence.
    if endpoints:
        head = ["日期", "时间", "付款方账号", "收款方账号", "交易金额", "摘要"]
        original = [DAY, paid, *PAYMENT[:2], "12.34", "转账"]
        reversal = [DAY, returned, *PAYMENT[1::-1], "12.34", "冲正"]
    else:
        head = [*HEAD, "摘要"]
        original = [DAY, paid, *PAYMENT, "转账"]
        reversal = [DAY, returned, *PAYMENT[:2], "进", "12.34", "冲正"]
    for rows in ((original, reversal), (reversal, original)):
        plan = _read(head, *rows)
        assert [record["reason_code"] for record in plan["records"]] == ["transaction_valid"] * 2
        assert len(plan["rows"]) == 2
        [back] = [r for r in plan["records"] if r["details"].get("reversal_role") == "reversal"]
        assert back["source_row"] == rows.index(reversal) + 2
        assert back["details"]["reversal_note"] == "冲正行，原交易未定"


def test_hour_competes_with_another_transaction_clock():
    head = ["交易日期", "交易时间", "交易时刻", *HEAD[2:]]
    plan = _read(head, [DAY, "上午10时", "11:00:00", *PAYMENT], [DAY, "上午10时", "10:15:03", *PAYMENT])
    assert [r["reason_code"] for r in plan["records"]] == ["conflicting_time", "transaction_valid"]
    [row] = plan["rows"]
    assert str(row["trade_time"]) == DAY + " 10:15:03"


def test_written_midnight_is_not_a_copy_of_a_printed_hour(client, make_case):
    cid = make_case("SYN distinct clocks")
    base = f"/api/v1/cases/{cid}"
    for n, clock in enumerate(("上午10时", "上午11时", "00:00:00"), 1):
        register(client, cid, (f"{n}.csv", lines(HEAD, [DAY, clock, *PAYMENT])))
        assert client.get(base + "/stats").raise_for_status().json()["flows"] == n
    assert client.get(base + "/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": "37.02"}]


@pytest.mark.parametrize("version", [24, 25, 26, 28, 29])
def test_previous_structure_readings_keep_their_own_clock_evidence(version):
    from app import table_structure_reading as structures

    plan = _read(HEAD, [DAY, "上午10时", *PAYMENT], [DAY, "93005000", *PAYMENT], version=version)
    assert structures.readings_of(plan) == {"table_structure": f"table-structure-reading-v{version}"}
    first, second = plan["records"]
    assert second["reason_code"] == "invalid_time"
    if version < 28:
        assert first["reason_code"] == "invalid_time" and not plan["rows"]
    else:
        assert first["reason_code"] == "transaction_valid"
        assert basis(first) == {"policy": f"table-structure-reading-v{version}",
                                "clock": "原表的时刻「上午10时」认不出，本行按日期计入，时刻不明"}
    assert {json.loads(r["details"]["source_time_evidence"])["policy"] for r in (first, second)} == {"source-time-roles-v1"}


def _before_hour_reading(old, version=29, generation=109):
    from app import table_structure_reading as structures
    from app.services import imports, upgrade_reread

    # Use the real replay grammar for the selected structure. All unrelated readers stay fixed.
    reading = structures.reading
    old.setattr(structures, "reading", lambda enabled, *a, **k: reading(version if enabled is True else enabled, *a, **k))
    old.setattr(structures, "POLICY", f"table-structure-reading-v{version}")
    old.setattr(upgrade_reread, "REREAD_GENERATION", generation)
    old.setitem(imports._READING_GATES, structures.RECEIPT_KEY, (version, structures.REPREVIEW))


def test_old_ready_cannot_silently_add_an_amount(client, make_case, monkeypatch):
    from app import table_structure_reading as structures
    from test_feedback_import_api import complete

    cid = make_case("SYN held clock ready")
    with monkeypatch.context() as old:
        _before_hour_reading(old)
        view = preview(client, cid, lines(HEAD, [DAY, "93005000", *PAYMENT]))
        assert view["table_summary"]["accepted"] == 0
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", structures.REPREVIEW)
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0


@pytest.mark.parametrize("version,generation", [(24, 88), (25, 88), (26, 99), (28, 108), (29, 109)])
def test_p5_reread_and_return_preserve_the_registered_clock_and_receipt(
        client, database, make_case, monkeypatch, version, generation):
    from app.services import upgrade_reread
    from test_same_ledger_repeat import _records
    from test_table_currency_region_lifecycle import receipt
    from test_upgrade_reread import revert_current, status

    cid = make_case("SYN printed hours P5")
    base = f"/api/v1/cases/{cid}"
    # Before v28 both rows were held. An independent 1.00 with an exact clock keeps the batch nonempty.
    older = version < 28
    anchor = [[DAY, "09:30:05", *PAYMENT[:3], "1.00"]] if older else []
    raw = lines(HEAD, [DAY, "上午10时", *PAYMENT], [DAY, "93005000", *PAYMENT[:3], "5.01"], *anchor)
    old_total = [{"currency": "CNY", "amount": "1.00" if older else "12.34"}]
    with monkeypatch.context() as old:
        _before_hour_reading(old, version, generation)
        view = preview(client, cid, raw)
        job, _, stats = committed(client, cid, view)
    source = view["import_id"]
    before = _records(cid, source)
    assert job["result"]["readings"]["table_structure"] == f"table-structure-reading-v{version}"
    assert stats["amount_totals"] == old_total
    assert before[2]["reason_code"] == ("invalid_time" if older else "transaction_valid")
    assert before[3]["reason_code"] == "invalid_time"
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    state = status(client, cid)
    assert (state["state"], state["generation"]) == ("current", 120), state
    assert state["summary"]["by_currency"] == [{"currency": "CNY", "added": 2 if older else 1, "removed": 0, "changed": 0,
                                                "added_amount": "17.35" if older else "5.01", "removed_amount": "0.00"}]
    [active] = database.q_raw("select source_id from import_source_operations where case_id=? and active", [cid])
    current = active["source_id"]
    assert receipt(client, cid, current)["readings"]["table_structure"] == "table-structure-reading-v34"
    assert basis(records(client, cid, {"import_id": current})[0])["clock_interval"]["start"] == DAY + " 10:00"
    cold_reopen(database)
    assert client.get(base + "/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": "18.35" if older else "17.35"}]
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert receipt(client, cid, source) == job["result"]
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    assert client.get(base + "/stats").json()["amount_totals"] == old_total
    assert _records(cid, source) == before
    assert receipt(client, cid, source) == job["result"]
    assert client.get(base + f"/sources/{source}/file").raise_for_status().content == raw


def test_same_hour_does_not_prove_a_trace_even_with_equal_amounts(client, make_case):
    from test_proven_destinations import A, B, C, rows_by, trace

    cid = make_case("SYN same hour trace")
    packet = lines(HEAD, [DAY, "上午10时", A, B, "进", "12.34"], [DAY, "10:45:19", A, C, "出", "12.34"])
    register(client, cid, ("same-hour.csv", packet))
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    for direction, anchor in (("target", ids[B, A, "12.34"]), ("source", ids[A, C, "12.34"])):
        result = trace(client, cid, anchor, direction)
        assert not result["picked_ids"]
        assert result["decision"] == {"status": "pending", "rule": "order_unknown"}


def test_the_two_sides_do_not_share_a_second(client, make_case):
    cid = make_case("SYN same hour distinct ledgers")
    own, peer = PAYMENT[:2]
    register(client, cid, ("sides.csv", lines(HEAD, [DAY, "上午10时", *PAYMENT], [DAY, "10:00:00", peer, own, "进", "12.34"])))
    page = client.get(f"/api/v1/cases/{cid}/flows").raise_for_status().json()
    assert (page["total"], page["amount_totals"]) == (2, [{"currency": "CNY", "amount": "24.68"}])
    assert all(not item["mirror_role"] and not item["event_id"] for item in page["items"])


@pytest.mark.parametrize("day,clock", [
    ("20260508", "上午10时"), ("2026-05-01", "上午10时"), ("2026/05/01", "上午10时"),
    (DAY, "93005000"), (DAY + " 00:00:00", "09:30:05"), (DAY + " 00:00:00", "上午10时"),
])
def test_p1_never_supplies_a_day_to_an_undated_transaction_clock(day, clock):
    head = ["记账日期", "交易时间", *HEAD[2:]]
    plan = _read(head, [day, clock, *PAYMENT])
    [row], [record] = plan["rows"], plan["records"]
    proof = json.loads(record["details"]["source_time_evidence"])
    assert [(v["role"], v["raw"]) for v in proof["values"]] == [("posting", day), ("transaction", clock)]
    assert "clock_interval" not in basis(record) and clock in basis(record)["clock"]
    assert not row.get("trade_time_utc") and row["trade_time"].time().isoformat() == "00:00:00"
    assert str(row["amount"]) == "12.34"


@pytest.mark.parametrize("clock", ["20260508", "2026-05-01", "2026/05/01"])
def test_a_real_second_day_is_not_a_clock(clock):
    plan = _read(HEAD, [DAY, clock, *PAYMENT])
    assert not plan["rows"] and plan["records"][0]["reason_code"] == "conflicting_time"
    plan = _read(["记账日期", "交易时间", *HEAD[2:]], [DAY, clock, *PAYMENT])
    [row] = plan["rows"]
    expected = "2026-05-08" if clock == "20260508" else "2026-05-01"
    assert str(row["trade_time"]) == expected + " 00:00:00"


@pytest.mark.parametrize("clock", ["09:30:05", "上午10时", "93005000"])
def test_a_written_midnight_in_a_date_column_is_not_a_confirmed_split_time(clock):
    packet = [DAY + " 00:00:00", clock, *PAYMENT]
    plan = _read(HEAD, packet)
    [row], [record] = plan["rows"], plan["records"]
    assert not row.get("trade_time_utc") and str(row["amount"]) == "12.34"
    assert "clock_interval" not in basis(record)
    assert json.loads(record["details"]["time_columns_question"]) == [
        {"column": 1, "value": packet[0]}, {"column": 2, "value": clock}]
    loc = {"time_evidence": record["details"]["source_time_evidence"]}
    assert time_precision.of(row["trade_time"], loc) == ("date_or_midnight", DAY)
    assert not time_precision.writes_seconds(loc, stamp=DAY + " 09:30:05")


@pytest.mark.parametrize("order", [1, -1])
def test_split_files_cannot_reverse_a_later_or_same_hour(client, make_case, database, order):
    from app import account_identity
    from test_mirror_pending_groups import export_import

    cid = make_case("SYN split unproved order")
    examples = [("上午10时", "上午9时", "12.34"), ("上午10时", "09:30:05", "5.60"),
                ("10:05:00", "上午10时", "3.01"), ("上午10时", "上午10时", "1.01")]
    sources = {}
    for side in (0, 1)[::order]:
        raw = lines([*HEAD, "摘要"], *([DAY, clocks[side], *PAYMENT[:2], ("出", "进")[side], clocks[2],
                                      ("转账", "冲正")[side]] for clocks in examples))
        sources[side] = register(client, cid, (("paid.csv", "back.csv")[side], raw))

    def check(case):
        from test_confirmed_totals import shown

        account_identity.ensure_all()
        assert account_identity.wait_idle(30)
        stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        assert (stats["flows"], stats["amount_totals"]) == (8, [{"currency": "CNY", "amount": "43.92"}])
        assert shown(stats["certainty"]) == (0, "0.00", 8, "43.92")
        assert source_ledger.reversal_counts(case)["possible_reversal"] == 8
        assert not database.q_raw("select 1 from case_reversals where case_id=? and paired", [case])
        rows = client.get(f"/api/v1/cases/{case}/flows").json()["items"]
        assert len(rows) == 8 and all(item["undecided"] for item in rows)
        assert "不能证明" in source_ledger.direction_question_note(case, rows[0]["id"])

    cold_reopen(database)
    check(cid)
    _, restored = export_import(client, cid)
    check(restored)
    source = sources[1]
    base = f"/api/v1/cases/{cid}"
    client.delete(base + f"/sources/{source['source_id']}/operation",
                  params={"expected_batch_id": source["batch_id"]}).raise_for_status()
    after = client.get(base + "/stats").json()
    assert (after["flows"], after["amount_totals"]) == (4, [{"currency": "CNY", "amount": "21.96"}])
    assert not database.q_raw("select 1 from case_reversals where case_id=?", [cid])
    check(restored)


def test_flow_windows_only_count_an_entire_source_hour(client, make_case, database):
    cid = make_case("SYN wall windows")
    register(client, cid, ("hours.csv", lines(HEAD, [DAY, "上午10时", *PAYMENT], [DAY, "上午11时", *PAYMENT],
                                               [DAY, "10:25:07", *PAYMENT[:3], "3.00"])))
    cold_reopen(database)
    for endpoint, parameters, fields, key in (
            (f"/api/v1/cases/{cid}/flows", {}, ("time_from", "time_to"), "items"),
            ("/api/flows", {"case_id": cid}, ("tfrom", "tto"), "rows")):

        def ask(start, end, **filters):
            return client.get(endpoint, params={**parameters, fields[0]: start, fields[1]: end, **filters})

        day = ask(DAY, DAY).raise_for_status().json()
        assert day["total"] == 3
        ten = ask(DAY + " 10:00", DAY + " 10:59:59.999999").raise_for_status().json()
        assert (ten["total"], sorted(row["amount"] for row in ten[key])) == (2, ["12.34", "3.00"])
        if key == "items":
            assert ten["amount_totals"] == [{"currency": "CNY", "amount": "15.34"}]
        assert ask(DAY + " 00:00", DAY + " 00:59:59.999999").json()["total"] == 0
        assert ask(DAY + " 11:00", "").json()["total"] == 1
        assert ask("", DAY + " 09:59:59").json()["total"] == 0
        # No unique total exists for part of the hour. Another filter can rule those rows out.
        assert ask(DAY + " 10:15", DAY + " 10:45").status_code == 422
        assert ask(DAY + " 10:15", DAY + " 10:45", account="6200999999999999").json()["total"] == 0
        assert ask(DAY + " 10:00", DAY + " 10:59:59.999999", account=PAYMENT[0]).json()["total"] == 2
        exact = ask(DAY + " 10:15", DAY + " 10:45", max_amount="5.00").raise_for_status().json()
        assert [item["amount"] for item in exact[key]] == ["3.00"]


def test_repeated_source_and_withdrawal_preserve_only_its_own_hour(client, make_case, database):
    case = make_case("SYN hour supports")
    base = f"/api/v1/cases/{case}"
    packet = lines(HEAD, [DAY, "上午10时", *PAYMENT], [DAY, "上午11时", *PAYMENT])
    first = register(client, case, ("a.csv", packet))
    second = register(client, case, ("b.csv", packet))
    cold_reopen(database)
    assert client.get(base + "/flows").json()["total"] == 2
    client.delete(base + f"/sources/{first['source_id']}/operation",
                  params={"expected_batch_id": first["batch_id"]}).raise_for_status()
    for hour in ("10", "11"):
        result = client.get(base + "/flows", params={"time_from": DAY + " " + hour + ":00",
                                                     "time_to": DAY + " " + hour + ":59:59.999999"}).raise_for_status().json()
        [row] = result["items"]
        assert result["amount_totals"] == [{"currency": "CNY", "amount": "12.34"}]
        [remaining] = client.get(base + f"/flows/{row['id']}/sources").json()["items"]
        assert remaining["source_id"] == second["source_id"]
        assert hour + "时" in remaining["record_details"]["source_time_evidence"]


def test_distinct_split_minute_and_second_keep_their_own_printed_precision(client, make_case):
    case = make_case("SYN same minute different evidence")
    for idx, stamp in enumerate(["10:00", "10:00:00"]):
        register(client, case, (f"p{idx}.csv", lines(HEAD, [DAY, stamp, *PAYMENT])))
    page = client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()
    assert (page["total"], page["amount_totals"]) == (2, [{"currency": "CNY", "amount": "24.68"}])
    assert len(time_precision.whole_minutes(case, {row["id"]: row["trade_time"] for row in page["items"]})) == 1


def test_an_hour_in_a_clock_column_does_not_make_an_approval_clock_a_payment():
    for heading in ("时刻", "交易时刻", "时间"):
        plan = _read(["日期", heading, *HEAD[2:]], [DAY, "下午2时", *PAYMENT])
        [record] = plan["records"]
        assert basis(record)["clock_interval"]["start"] == DAY + " 14:00"
    plan = _read(["日期", "审批时间", *HEAD[2:]], [DAY, "下午2时", *PAYMENT])
    [record] = plan["records"]
    assert "clock_interval" not in json.loads(record["details"].get("table_structure_basis", "{}"))


def test_an_hour_that_has_its_own_day_uses_it_even_beside_a_posting():
    plan = _read(["记账日期", "交易时间", *HEAD[2:]], ["2026-05-02", "2026-05-01 23时", *PAYMENT])
    [row], [record] = plan["rows"], plan["records"]
    assert str(row["trade_time"])[:10] == "2026-05-01"
    assert basis(record)["clock_interval"] == {
        "column": 2, "precision": "hour", "start": "2026-05-01 23:00", "end_exclusive": "2026-05-02 00:00"}
    assert time_precision.bounded_hour(row["trade_time"], {"time_evidence": record["details"]["source_time_evidence"]}) == 23


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
def test_calendar_spellings_book_their_own_hours_and_keep_opaque_cells(client, make_case, carrier):
    from io import BytesIO
    from zipfile import ZipFile

    from test_table_structure_reading import workbook_bytes

    dates = ["20260508", "2026-05-01", "2026/05/01", "2026-05-01"]
    clocks = ["上午10时", "上午10时", "下午2时", "93005000"]
    rows = [HEAD, *([date, clock, *PAYMENT] for date, clock in zip(dates, clocks))]
    payload = lines(*rows)
    if carrier == "xlsx":
        payload = workbook_bytes([("合成", rows)])
    if carrier == "zip":
        stream = BytesIO()
        with ZipFile(stream, "w") as archive:
            archive.writestr("SYN.csv", payload)
        payload = stream.getvalue()
    cid = make_case("SYN " + carrier)
    view = preview(client, cid, payload, "SYN." + carrier)
    job, flows, stats = committed(client, cid, view)
    assert job["result"]["ok"] == len(flows) == 4
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "49.36"}]
    assert client.get(f"/api/v1/cases/{cid}/sources/{view['import_id']}/file").raise_for_status().content == payload
    found = records(client, cid, view)
    assert [r["source_row"] for r in found] == [2, 3, 4, 5]
    assert [basis(r).get("clock_interval", {}).get("start") for r in found] == [
        "2026-05-08 10:00", "2026-05-01 10:00", "2026-05-01 14:00", None]
    for record, date, clock in zip(found, dates, clocks, strict=True):
        entries = json.loads(record["details"]["source_time_evidence"])["values"]
        assert [e["raw"] for e in entries] == [date, clock]
        assert clock in basis(record)["clock"]


def test_no_reversal_authority_comes_from_the_unproved_clock(client, make_case):
    cid = make_case("SYN open status")
    packet = lines([*HEAD, "摘要"], [DAY, "上午10时", *PAYMENT, "转账"],
                   [DAY, "10:34:05", *PAYMENT[:2], "进", "12.34", "冲正"])
    register(client, cid, ("hours.csv", packet))
    page = client.get(f"/api/v1/cases/{cid}/flows").raise_for_status().json()
    assert (page["total"], page["amount_totals"]) == (2, [{"currency": "CNY", "amount": "24.68"}])
    assert all(item["undecided"] for item in page["items"])


def test_before_the_hour_and_independently_named_is_still_a_reversal(client, make_case):
    cid = make_case("SYN proved order")
    for name, clock, flag, memo in (("a", "上午9时", "出", "转账"), ("b", "上午10时", "进", "冲正")):
        register(client, cid, (name + ".csv", lines([*HEAD, "摘要", "交易流水号"],
                                                    [DAY, clock, *PAYMENT[:2], flag, "12.34", memo, "SYN-8401742"])))
    assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 0


def test_a_posting_day_does_not_upgrade_a_separate_second_to_an_instant():
    plan = _read(["记账日期", "交易时间", *HEAD[2:]], [DAY, "23:59:59", *PAYMENT])
    [record] = plan["records"]
    locator = {"time_evidence": record["details"]["source_time_evidence"]}
    assert time_precision.of(DAY + " 23:59:59", locator) == (None, None)
    assert not time_precision.writes_seconds(locator, stamp=DAY + " 23:59:59")


def test_an_explicit_original_reference_and_a_later_hour_support_a_return(client, make_case):
    cid = make_case("SYN cited original")
    header = [*HEAD, "摘要", "交易流水号"]
    register(client, cid, ("pay.csv", lines(header, [DAY, "上午9时", *PAYMENT, "转账", "SYN-8401742"])))
    register(client, cid, ("return.csv", lines(header, [
        DAY, "上午10时", *PAYMENT[:2], "进", "12.34", "冲正 原交易流水号：SYN-8401742", "SYN-8401743"])))
    assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 0


def test_a_disputed_same_number_does_not_hide_the_order_after_user_separation(client, make_case, database, monkeypatch):
    from app import same_side_clock_evidence, same_side_pairs
    from test_same_side_pending import _decide

    cid = make_case("SYN adjudicated copies")
    # Version 44 presented this genuine earlier dispute because it only
    # compared storage midnights. Current policy pairs these automatically.
    with monkeypatch.context() as old:
        old.setattr(same_side_pairs, "POLICY", "same-side-pending-v44")
        old.setattr(same_side_clock_evidence, "hours", lambda *_: {})
        for name, clock, flag, memo in (("a", "上午9时", "出", "转账"), ("b", "上午10时", "进", "冲正")):
            register(client, cid, (name + ".csv", lines([*HEAD, "摘要", "交易流水号"],
                                                        [DAY, clock, *PAYMENT[:2], flag, "12.34", memo, "SYN-8401742"])))
        assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 2
        _decide(client, cid, [("a.csv", 2), ("b.csv", 2)], "separate").raise_for_status()
        assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 0
    cold_reopen(database)
    assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 0


def test_an_unrelated_party_in_a_coarse_hour_never_vetoes_a_proved_return():
    other = "6200000000000003"
    plan = _read([*HEAD, "摘要", "交易流水号"],
                 [DAY, "上午10时", PAYMENT[0], other, "出", "12.34", "转账", "SYN-3410411"],
                 [DAY, "10:01:05", *PAYMENT, "转账", "SYN-8401742"],
                 [DAY, "10:02:05", *PAYMENT[:2], "进", "12.34", "冲正 原交易流水号：SYN-8401742", "SYN-8401743"])
    assert [r["reason_code"] for r in plan["records"]] == ["transaction_valid", "reversal_pair", "reversal_pair"]
    [row] = plan["rows"]
    assert row["payee_account"] == other


@pytest.mark.parametrize("heading, day, clock, outcome", [
    ("交易日期(YYYYMMDD)", "20260508", "上午10时", "transaction_valid"),
    ("交易日期(YYYYMMDD)", "2026-05-08", "上午10时", "invalid_time"),
    ("交易日期(YYYYMMDD)", "20260230", "93005000", "invalid_time"),
])
def test_a_date_declaration_must_hold_even_for_a_partial_clock(heading, day, clock, outcome):
    plan = _read([heading, "交易时间", *HEAD[2:]], [day, clock, *PAYMENT])
    [record] = plan["records"]
    assert record["reason_code"] == outcome
    if outcome == "transaction_valid":
        assert basis(record)["clock_interval"]["start"] == "2026-05-08 10:00"
    else:
        assert not plan["rows"]


@pytest.mark.parametrize("clock", ["上午10时", "93005000"])
def test_a_declared_full_clock_cannot_be_silently_relaxed(clock):
    plan = _read(["交易日期", "交易时刻(HHmmss)", *HEAD[2:]], [DAY, clock, *PAYMENT])
    assert not plan["rows"] and plan["records"][0]["reason_code"] == "invalid_time"


def test_a_bounded_reading_cannot_borrow_another_stamp_or_column():
    [record] = _read(HEAD, [DAY, "上午10时", *PAYMENT])["records"]
    raw = record["details"]["source_time_evidence"]
    assert time_precision.bounded_hour(DAY, {"time_evidence": raw}) == 10
    assert time_precision.bounded_hour(DAY, {"time_evidence": raw, "time_evidence_limited": True}) is None
    proof = json.loads(raw)
    day, clock = proof["values"]
    for wrong in ({**proof, "policy": "source-time-roles-v1"}, {**proof, "ordinary_time_role": "transaction"},
                  {**proof, "values": [day, {**clock, "column_index": 1}]},
                  {**proof, "values": [day, {**clock, "role": "posting"}]},
                  {**proof, "values": [day, {**clock, "wall_clock": "10:00:00"}]}):
        assert time_precision.bounded_hour(DAY, {"time_evidence": json.dumps(wrong)}) is None


def test_partial_windows_keep_their_case_and_offset_domain(client, make_case):
    first, second = make_case("SYN boundary one"), make_case("SYN boundary two")
    register(client, first, ("first.csv", lines(HEAD, [DAY, "上午10时", *PAYMENT])))
    register(client, second, ("second.csv", lines(HEAD, [DAY, "10:36:11", *PAYMENT])))
    register(client, first, ("offset.csv", lines(["交易时间", *HEAD[2:]],
                                                 [DAY + "T10:32:43+08:00", *PAYMENT[:3], "4.00"])))
    for cid, start, end, amount in ((second, "10:30", "10:40", "12.34"), (first, "02:30:00Z", "02:40:00Z", "4.00")):
        page = client.get(f"/api/v1/cases/{cid}/flows", params={
            "time_from": DAY + "T" + start, "time_to": DAY + "T" + end}).raise_for_status().json()
        assert page["total"] == 1 and page["amount_totals"] == [{"currency": "CNY", "amount": amount}]


def test_an_opaque_time_never_becomes_a_midnight_or_a_packed_hour(client, make_case):
    cid = make_case("SYN opaque time")
    book = register(client, cid, ("opaque.csv", lines(HEAD, [DAY, "93005000", *PAYMENT])))
    endpoint = f"/api/v1/cases/{cid}/flows"
    assert client.get(endpoint, params={"time_from": DAY, "time_to": DAY}).json()["amount_totals"] == [
        {"currency": "CNY", "amount": "12.34"}]
    for hour in ("00", "09"):
        assert client.get(endpoint, params={"time_from": DAY + " " + hour + ":00",
                                            "time_to": DAY + " " + hour + ":59:59.999999"}).status_code == 422
    loc = {"time_evidence": book["rows"][2]["details"]["source_time_evidence"]}
    assert time_precision.bounded_hour(DAY, loc) is None and not time_precision.writes_seconds(loc, stamp=DAY)


def test_the_case_database_cannot_certify_a_minute_or_second_for_s370(client, make_case):
    from app.services import case_database

    cid = make_case("SYN precision boundary")
    register(client, cid, ("S370.csv", lines(HEAD, *([DAY, "上午10时", *PAYMENT] for _ in range(4)))))
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    try:
        snap = case_database.snapshot(cid)
        source = case_database.query(snap, "select source_time,time_precision from source_records").rows
        assert len(source) == 4 and all(resolution not in {"minute", "second", "fraction"} for _, resolution in source)
        # Record the remaining scalar SQL and summary boundary for integration; neither is the source oracle.
        query = """select date_trunc('hour',"time") h,count(*) n,sum(amount) total from ledger_rows group by 1"""
        print("S370 stats bounds", stats["tmin"], stats["tmax"], "source records", source,
              "SQL hour buckets", case_database.query(snap, query, days_alone=True).text)
    finally:
        case_database.release(cid)



@pytest.mark.parametrize("between", [False, True])
def test_a_partial_hour_cannot_supply_or_hide_a_previous_balance(client, make_case, between):
    cid = make_case("SYN preceding balance")
    columns = [*HEAD, "余额", "交易币种"]
    rows = [
        [DAY, "09:30:05", *PAYMENT[:3], "1.00", "100.00", "CNY"],
        [DAY, "上午10时", *PAYMENT, "87.66", "CNY"],
    ]
    if between:
        rows.append([DAY, "10:10:03", *PAYMENT[:3], "2.00", "85.66", "CNY"])
    rows.append([DAY, "10:30:05", *PAYMENT[:3], "0.00", rows[-1][-2], "CNY"])
    register(client, cid, ("balances.csv", lines(columns, *rows)))
    # A zero movement still reports a balance. The whole-hour payment might actually come later.
    page = client.get(f"/api/v1/cases/{cid}/flows", params={"max_amount": "0.00"}).raise_for_status().json()
    [zero] = page["items"]
    change = zero["source_ledger"]["balance_change"]
    assert (change["status"], change["reason"], change["difference"], change["previous_source_row"]) == (
        "unknown", "posting_order_unknown", None, None)
