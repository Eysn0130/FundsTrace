"""The review card's next recorded outflow never orders a same-day record with no proved time of day.

A date, or a 00:00:00 without an offset, says only which day a posting
happened (time_precision.of): against another record of that day its order is
unknown. The card neither calls such an outflow earlier than the selected
credit nor calls a later outflow the first, and it says why in plain words.
Records of other days still order by date. Synthetic uniform feedback rows in
CSV and as a workbook copy, the 32-column bank feedback CSV, and the
desktop-model card's own-account debit and ledger destination.
"""
import pytest

from test_cross_source_support import csv_carrier, posting
from test_uniform37_padded_workbook import imported, table, xlsx


def carrier(kind, rows):
    return csv_carrier(rows) if kind == "csv" else xlsx(table(rows))


def card(client, cid, flow_id):
    response = client.get(f"/api/context/{flow_id}", params={
        "case_id": cid, "side": "payee", "review": "true", "x": 5, "canvas_id": 0})
    assert response.status_code == 200, response.text
    return response.json()["review"]


def destination(client, make_case, kind, postings, anchor):
    cid = make_case("Synthetic midnight outflow")
    source = imported(client, cid, carrier(kind, postings))
    assert {row["disposition"] for row in source["rows"].values()} == {"imported"}
    review = card(client, cid, source["rows"][anchor]["flow_id"])
    return review, source["rows"]


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_same_day_midnight_outflow_leaves_absence_unproved(client, make_case, kind):
    review, _ = destination(client, make_case, kind, [
        posting("MID-IN", "2033-04-15 09:00:00", "80.00", "收"),
        posting("MID-OUT", "2033-04-15 00:00:00", "17.00", "支", counter="10017"),
    ], anchor=2)
    assert "recorded_destination_absence" not in review
    assert "source_recorded_destination" not in review
    pending = review["source_recorded_destination_pending"]
    assert pending["reason"] == "time_of_day_order_unknown"
    assert pending["physical_source_rows"] == [3]
    assert pending["time_of_day_unknown_rows"] == [3]
    assert pending["anchor_time_of_day_unknown"] is False


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_same_day_midnight_outflow_keeps_a_timed_outflow_from_being_first(client, make_case, kind):
    review, _ = destination(client, make_case, kind, [
        posting("MID-IN", "2033-04-15 09:00:00", "80.00", "收"),
        posting("MID-OUT", "2033-04-15 00:00:00", "17.00", "支", counter="10017"),
        posting("LATE-OUT", "2033-04-15 09:15:00", "23.00", "支", counter="10023"),
    ], anchor=2)
    assert "source_recorded_destination" not in review
    pending = review["source_recorded_destination_pending"]
    assert pending["reason"] == "time_of_day_order_unknown"
    assert pending["physical_source_rows"] == [3, 4]
    assert pending["time_of_day_unknown_rows"] == [3]
    assert pending["anchor_time_of_day_unknown"] is False


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_midnight_credit_has_no_strictly_later_first_outflow_that_day(client, make_case, kind):
    review, _ = destination(client, make_case, kind, [
        posting("MID-IN", "2033-04-15 00:00:00", "80.00", "收"),
        posting("EARLY-OUT", "2033-04-15 09:00:00", "17.00", "支", counter="10017"),
        posting("LATE-OUT", "2033-04-15 09:15:00", "23.00", "支", counter="10023"),
    ], anchor=2)
    assert "source_recorded_destination" not in review
    assert "recorded_destination_absence" not in review
    pending = review["source_recorded_destination_pending"]
    assert pending["reason"] == "time_of_day_order_unknown"
    assert pending["physical_source_rows"] == [3, 4]
    assert pending["time_of_day_unknown_rows"] == []
    assert pending["anchor_time_of_day_unknown"] is True


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
@pytest.mark.parametrize(("other_day", "first"), [
    # A midnight of the day before ends by the credit's day; one of the day after starts after the timed outflow.
    ("2033-04-14 00:00:00", 4),
    ("2033-04-16 00:00:00", 4),
    # A clock cell writing only the date reads the same way, no longer blocking every day.
    ("2033-04-14", 4),
    ("2033-04-16", 4),
])
def test_another_days_midnight_outflow_still_orders_by_date(client, make_case, kind, other_day, first):
    review, rows = destination(client, make_case, kind, [
        posting("MID-IN", "2033-04-15 09:00:00", "80.00", "收"),
        posting("DAY-OUT", other_day, "17.00", "支", counter="10017"),
        posting("LATE-OUT", "2033-04-15 09:15:00", "23.00", "支", counter="10023"),
    ], anchor=2)
    assert "source_recorded_destination_pending" not in review
    debit = review["source_recorded_destination"]["debit"]
    assert (debit["id"], debit["source_row"], debit["amount"]) == (rows[first]["flow_id"], first, "23.00")


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
@pytest.mark.parametrize("written", ["2033-04-16 00:00:00", "2033-04-16"])
def test_a_next_day_midnight_outflow_is_the_first_when_nothing_else_follows(client, make_case, kind, written):
    review, rows = destination(client, make_case, kind, [
        posting("MID-IN", "2033-04-15 09:00:00", "80.00", "收"),
        posting("NEXT-OUT", written, "17.00", "支", counter="10017"),
    ], anchor=2)
    debit = review["source_recorded_destination"]["debit"]
    assert (debit["id"], debit["source_row"], debit["amount"]) == (rows[3]["flow_id"], 3, "17.00")


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
@pytest.mark.parametrize("written", ["2033-04-15", "2033-04-15 00:00:00"])
def test_a_midnight_credit_and_a_same_day_dated_outflow_are_unordered(client, make_case, kind, written):
    review, _ = destination(client, make_case, kind, [
        posting("MID-IN", "2033-04-15 00:00:00", "80.00", "收"),
        posting("DAY-OUT", written, "17.00", "支", counter="10017"),
        posting("NEXT-OUT", "2033-04-16 08:00:00", "23.00", "支", counter="10023"),
    ], anchor=2)
    assert "source_recorded_destination" not in review
    pending = review["source_recorded_destination_pending"]
    assert pending["reason"] == "time_of_day_order_unknown"
    assert pending["physical_source_rows"] == [3, 4]
    assert pending["time_of_day_unknown_rows"] == [3]
    assert pending["anchor_time_of_day_unknown"] is True
    assert pending["same_anchor_reported_clock_rows"] == []


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_later_day_midnight_outflow_ties_with_that_days_timed_outflow(client, make_case, kind):
    review, _ = destination(client, make_case, kind, [
        posting("MID-IN", "2033-04-15 09:00:00", "80.00", "收"),
        posting("TIMED-OUT", "2033-04-16 10:00:00", "23.00", "支", counter="10023"),
        posting("DAY-OUT", "2033-04-16 00:00:00", "17.00", "支", counter="10017"),
    ], anchor=2)
    assert "source_recorded_destination" not in review
    pending = review["source_recorded_destination_pending"]
    assert pending["reason"] == "time_of_day_order_unknown"
    assert pending["physical_source_rows"] == [3, 4]
    assert pending["time_of_day_unknown_rows"] == [4]
    assert pending["anchor_time_of_day_unknown"] is False


def bank32(client, make_case, postings):
    """The 32-column bank feedback CSV, read by its own streaming path."""
    from app import table_import
    from test_automatic_table_import import complete, preview
    from test_feedback31_reference import payload
    from test_folder_evidence import transaction

    rows = [transaction(**{"交易账号": "00000000121", "交易卡号": "00000000221", "交易对手账卡号": peer,
                           "交易金额": amount, "交易余额": "", "交易时间": stamp, "收付标志": side,
                           "交易币种": "CNY", "交易是否成功": "1", "交易流水号": log, "日志号": log,
                           "查询反馈结果原因": ""})
            for log, (stamp, side, amount, peer) in enumerate(postings, 1)]
    cid = make_case("Synthetic bank32 midnight outflow")
    view = preview(client, cid, payload(rows, tuple(sorted(table_import.BANK_FEEDBACK_32_COLUMNS))), "bank32.csv")
    assert complete(client, cid, view)["stage"] == "done"
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/review",
                         params={"member_path": "table.csv"}).raise_for_status().json()["items"]
    ids = {record["source_row"]: record["flow_id"] for record in records}
    return card(client, cid, ids[2]), ids


@pytest.mark.parametrize(("postings", "rows", "dated", "anchor_dated"), [
    # Credit at 09:00 and a same-day midnight debit: no later outflow is proved absent.
    ([("2033-04-15 09:00:00", "进", "80.00", "00000009001"), ("2033-04-15 00:00:00", "出", "17.00", "00000009002")],
     [3], [3], False),
    # Adding a 09:15 debit does not make it the first: the midnight may lie between.
    ([("2033-04-15 09:00:00", "进", "80.00", "00000009001"), ("2033-04-15 00:00:00", "出", "17.00", "00000009002"),
      ("2033-04-15 09:15:00", "出", "23.00", "00000009003")], [3, 4], [3], False),
    # A midnight credit: neither same-day debit is proved later.
    ([("2033-04-15 00:00:00", "进", "80.00", "00000009001"), ("2033-04-15 09:00:00", "出", "17.00", "00000009002"),
      ("2033-04-15 09:15:00", "出", "23.00", "00000009003")], [3, 4], [], True),
    # A next-day midnight debit and a timed debit of that day tie for the first.
    ([("2033-04-15 09:00:00", "进", "80.00", "00000009001"), ("2033-04-16 10:00:00", "出", "23.00", "00000009003"),
      ("2033-04-16 00:00:00", "出", "17.00", "00000009002")], [3, 4], [4], False),
])
def test_bank32_csv_keeps_a_same_day_midnight_unordered(client, make_case, postings, rows, dated, anchor_dated):
    review, _ = bank32(client, make_case, postings)
    assert "source_recorded_destination" not in review
    pending = review["source_recorded_destination_pending"]
    assert (pending["reason"], pending["physical_source_rows"]) == ("time_of_day_order_unknown", rows)
    assert (pending["time_of_day_unknown_rows"], pending["anchor_time_of_day_unknown"]) == (dated, anchor_dated)


@pytest.mark.parametrize(("other_day", "first"), [("2033-04-14 00:00:00", 4), ("2033-04-16 00:00:00", 4)])
def test_bank32_csv_orders_another_days_midnight_by_date(client, make_case, other_day, first):
    review, ids = bank32(client, make_case, [
        ("2033-04-15 09:00:00", "进", "80.00", "00000009001"), (other_day, "出", "17.00", "00000009002"),
        ("2033-04-15 09:15:00", "出", "23.00", "00000009003")])
    assert "source_recorded_destination_pending" not in review
    debit = review["source_recorded_destination"]["debit"]
    assert (debit["id"], debit["source_row"]) == (str(ids[first]), first)


def generic_workbook(client, make_case, monkeypatch, postings):
    """An ordinary workbook read by the desktop-model card's own-account debit path."""
    from io import BytesIO
    from openpyxl import Workbook
    from test_api_v1 import poll

    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case("Synthetic reported debit")
    book = Workbook()
    sheet = book.active
    sheet.append(["交易时间", "本方账号", "对方账号", "对方户名", "交易金额", "收付标志", "币种"])
    for stamp, side, amount in postings:
        peer, name = ("000203", "来款人") if side == "收" else ("000101", "原报对端")
        sheet.append([stamp, "000101", peer, name, amount, side, "CNY"])
    for number in range(2, sheet.max_row + 1):
        sheet.cell(number, 9, "")
    stream = BytesIO()
    book.save(stream)
    base = f"/api/v1/cases/{cid}"
    ready = client.post(base + "/imports/preview", files={"file": ("example.xlsx", stream.getvalue())}).raise_for_status().json()
    job = base + "/imports/" + ready["import_id"]
    submission = {"mode": ready["mode"], "mapping": ready["mapping"]}
    if ready.get("layout_review"):
        submission["ready_revision"] = ready["layout_review"]["revision"]
    client.post(job + "/commit", json=submission).raise_for_status()
    poll(client, cid, ready["import_id"])
    records = client.get(job + "/records", params={"member_path": "worksheets/0001"}).raise_for_status().json()["items"]
    return card(client, cid, next(r["flow_id"] for r in records if r["source_row"] == 2))


@pytest.mark.parametrize(("postings", "first"), [
    ([("2040-06-04 09:00:00", "收", "80.00"), ("2040-06-04 09:15:00", "付", "23.00")], 3),
    ([("2040-06-04 09:00:00", "收", "80.00"), ("2040-06-04 00:00:00", "付", "17.00"),
      ("2040-06-04 09:15:00", "付", "23.00")], None),
    ([("2040-06-04 00:00:00", "收", "80.00"), ("2040-06-04 09:00:00", "付", "17.00"),
      ("2040-06-04 09:15:00", "付", "23.00")], None),
    ([("2040-06-04 09:00:00", "收", "80.00"), ("2040-06-03 00:00:00", "付", "17.00"),
      ("2040-06-04 09:15:00", "付", "23.00")], 4),
])
def test_desktop_card_reported_debit_skips_a_same_day_midnight(client, make_case, monkeypatch, postings, first):
    review = generic_workbook(client, make_case, monkeypatch, postings)
    reported = review.get("reported_destination")
    assert (reported and reported["debit"]["source_row"]) == first
    assert "recorded_destination_absence" not in review


@pytest.mark.parametrize(("variant", "first"), [
    ("recorded_destination", 12),
    ("recorded_destination_same_day_midnight", None),
    ("recorded_destination_earlier_day_midnight", 12),
    ("recorded_destination_next_day_midnight", 12),
    ("recorded_destination_next_day_tied_midnight", None),
    ("recorded_destination_same_day_gap_midnight", None),
    ("recorded_destination_earlier_day_gap_midnight", 12),
])
def test_ledger_destination_keeps_a_midnight_debit_unordered_within_its_day(client, make_case, monkeypatch,
                                                                             variant, first):
    from test_trial_pair_comparison import _native32_short_competition

    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case("Synthetic ledger destination")
    _, source, _, _ = _native32_short_competition(client, cid, variant)
    records = client.get(f"/api/v1/cases/{cid}/imports/{source}/review",
                         params={"member_path": "table.csv"}).raise_for_status().json()["items"]
    payer = next(record["flow_id"] for record in records if record["source_row"] == 7)
    review = client.get(f"/api/context/{payer}", params={"case_id": cid, "review": True, "x": 1}
                        ).raise_for_status().json()["review"]
    destination = review.get("recorded_destination")
    assert (destination and destination["debit"]["source_row"]) == first


@pytest.mark.parametrize(("credit", "listed"), [
    ("2040-06-04 00:00:00", [3]),  # may follow the 09:00 credit, before the next day's debit
    ("2040-06-03 00:00:00", []),   # the day before: earlier than the selected credit
])
def test_desktop_card_lists_a_same_day_midnight_credit_among_other_credits(client, make_case, monkeypatch,
                                                                          credit, listed):
    review = generic_workbook(client, make_case, monkeypatch, [
        ("2040-06-04 09:00:00", "收", "80.00"), (credit, "收", "5.00"), ("2040-06-05 10:00:00", "付", "23.00")])
    reported = review["reported_destination"]
    assert reported["debit"]["source_row"] == 4
    assert [item["source_row"] for item in reported["other_credits"]] == listed
