"""The special bank layouts book a payment on the day its cell writes (amount-sign reading 29). All data is synthetic.

2026年3月2日10:00:00 is the 2nd at ten; up to reading 28 these layouts booked it on the 21st at midnight.
2026-3-112:05 is the 1st at 12:05 or the 11th at 2:05: it was booked on the 11th, and waits now.
"""
import csv
import io
from contextlib import contextmanager

import pytest

from app import table_amount_sign, table_import, table_structure_reading
from app.services import upgrade_reread
from test_amount_spellings import _case, _commit
from test_cross_source_support import register
from test_ledger_mirror_pairs import HEAD, listing
from test_mirror_pending_groups import decide
from test_overlap_reread_followups import COLS31
from test_reading_gate import _saved_readings
from test_uniform37_reference import COLUMNS as COLS37
from test_upgrade_reread import revert_current, status

WRITTEN, OPEN, PLAIN = "2026年3月2日10:00:00", "2026-3-112:05", "2026-03-25 09:00:00"
RIGHT, WRONG = "2026-03-02 10:00:00", "2026-03-21 00:00:00"
LAYOUTS = {"31": COLS31, "37": COLS37}


def bank(layout, *rows, own="SYN-A-0001", other="SYN-B-0002"):
    """A statement of one book in a special layout: (time, amount, balance after, number), all paid out."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(LAYOUTS[layout])
    for when, amount, balance, number in rows:
        cells = {"交易账号": own, "本方账号": own, "查询账号": own, "交易时间": when, "交易金额": amount, "交易余额": balance,
                 "收付标志": "出", "借贷标志": "出", "交易对手账卡号": other, "交易对方账号": other, "交易币种": "CNY", "币种": "CNY",
                 "交易是否成功": "1", "交易流水号": number, "查询反馈结果原因": "成功"}
        writer.writerow([cells.get(column, "") for column in LAYOUTS[layout]])
    return stream.getvalue().encode("utf-8-sig")


TWO = ((WRITTEN, "20.00", "80.00", "SYN-T1"), (PLAIN, "30.00", "50.00", "SYN-T2"))


@contextmanager
def before(monkeypatch, database=None):
    """The program up to amount-sign reading 28; what it registered is recorded so."""
    with monkeypatch.context() as former:
        former.setattr(table_structure_reading, "day_before_clock",
                       lambda: bool(table_structure_reading.active()) and table_structure_reading._since(15))
        yield
    if database is not None:
        current = table_amount_sign.READING
        assert current != "amount-sign-reading-v28"
        assert database.q_raw("select 1 from import_sources where contains(readings_json, ?)", [current])
        database.x("""update import_sources set readings_json=replace(readings_json, ?, 'amount-sign-reading-v28')
            where contains(readings_json, ?)""", [current, current])
        assert not database.q_raw("select 1 from import_sources where readings_json is null or not contains(readings_json,'amount-sign-reading-v28')")


def times(client, cid):
    return sorted(str(item["trade_time"]).replace("T", " ")[:19] for item in listing(client, cid)["items"])


def parsed(layout, cells, **options):
    rows = [(cell, "1.00", str(100 - number), f"SYN-T{number}") for number, cell in enumerate(cells, 1)]
    plan = table_import.parse(io.BytesIO(bank(layout, *rows)), suffix=".csv", profile=table_import.BANK_SOURCE_PROFILE, **options)
    return ([str(row["trade_time"]) for row in plan["rows"]],
            [(record["disposition"], record["reason_code"]) for record in plan["records"]])


@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_special_layout_reads_the_day_its_cell_writes(layout):
    booked, records = parsed(layout, [WRITTEN, OPEN, PLAIN], _amount_sign=True, _structure_reading=True)
    assert booked == [RIGHT, PLAIN]
    assert records == [("accepted", "transaction_valid"), ("unresolved", "invalid_time"), ("accepted", "transaction_valid")]
    # Without the amount-sign reading, as a preview saved before it is compared: the days it showed.
    assert parsed(layout, [WRITTEN, OPEN, PLAIN], _structure_reading=True)[0] == [WRONG, "2026-03-11 02:05:00", PLAIN]


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("carrier", ["csv", "zip"])
def test_an_import_books_that_day_alone_and_in_a_package(client, make_case, layout, carrier):
    import zipfile
    cid, name, blob = make_case("Synthetic special layout"), "bank.csv", bank(layout, *TWO)
    if carrier == "zip":
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as target:
            target.writestr(name, blob)
        name, blob = "bank.zip", package.getvalue()
    register(client, cid, (name, blob))
    assert times(client, cid) == [RIGHT, PLAIN]


@pytest.mark.parametrize("cell, code", [(WRITTEN, "amount_sign_repreview"), (OPEN, "amount_sign_repreview"),
                                        ("2026-03-02 10:00:00", None)])
def test_a_preview_saved_before_is_refused_where_a_day_changes(client, cell, code):
    from app.services import imports
    cid = _case(client, f"Synthetic saved preview {cell}")
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("bank.csv", bank(
        "31", (cell, "20.00", "80.00", "SYN-T1"), TWO[1]))})
    assert response.status_code == 200, response.text
    view = response.json()
    _saved_readings(view, {**imports._current_readings(), "amount_sign": 28})
    job = _commit(client, cid, view)
    assert (job["stage"], job.get("error_code")) == (("error", code) if code else ("done", None)), job
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == (0 if code else 2)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_an_update_corrects_the_day_and_one_click_returns_it(client, database, make_case, monkeypatch, layout):
    cid = make_case("Synthetic old case")
    with before(monkeypatch, database):
        register(client, cid, ("bank.csv", bank(layout, *TWO)))
    assert times(client, cid) == [WRONG, PLAIN]
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert (current["state"], current["needs_review"], current["summary"]["changed"]) == ("current", [], 1)
    assert times(client, cid) == [RIGHT, PLAIN]
    # A copy of the case holds the day as it now stands.
    exported = client.get(f"/api/cases/{cid}/export")
    copy = client.post("/api/cases/import", files={"file": ("case.fundcase", exported.content)})
    assert copy.status_code == 200, copy.text
    assert times(client, int(copy.json()["case_id"])) == [RIGHT, PLAIN]
    assert revert_current(client, cid).status_code == 200
    assert times(client, cid) == [WRONG, PLAIN]


def test_an_update_never_takes_out_a_payment_whose_day_is_open(client, database, make_case, monkeypatch):
    """Read now the row would wait. It stays counted as it was, and the original is listed for the user."""
    cid = make_case("Synthetic old case with an open day")
    with before(monkeypatch, database):
        register(client, cid, ("bank.csv", bank("31", (OPEN, "20.00", "80.00", "SYN-T1"), TWO[1])))
    was = times(client, cid)
    assert was == ["2026-03-11 02:05:00", PLAIN]
    upgrade_reread.run_pending()
    [waiting] = status(client, cid)["needs_review"]
    assert waiting["filename"] == "bank.csv"
    assert times(client, cid) == was


def _counted(client, cid):
    """The payments the canvas draws, one that several files tell of once."""
    flows = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
    return client.get("/api/graph", params={"case_id": cid}).json()["transaction_count"]


ORDINARY = {
    # The same book in an ordinary table, and the other party's own book.
    "same book": HEAD + ",交易流水号\n2026-03-02 10:00:00,SYN-A-0001,SYN-B-0002,借,20.00,80.00,SYN-T1\n",
    "other book": HEAD + ",交易流水号\n2026-03-02 10:00:00,SYN-B-0002,SYN-A-0001,贷,20.00,520.00,SYN-T1\n"}


@pytest.mark.parametrize("told", ORDINARY)
def test_a_payment_in_a_special_and_an_ordinary_table_is_one(client, database, make_case, monkeypatch, told):
    files = ("bank.csv", bank("31", TWO[0])), ("ordinary.csv", ORDINARY[told].encode())
    new = make_case("Synthetic new case")
    for file in files:
        register(client, new, file)
    assert _counted(client, new) == 1
    old = make_case("Synthetic old case")
    with before(monkeypatch, database):
        for file in files:
            register(client, old, file)
    assert _counted(client, old) == 2
    assert upgrade_reread.run_pending()["reread"] >= 1
    assert status(client, old)["needs_review"] == []
    assert _counted(client, old) == 1


def test_an_answer_given_beside_a_wrong_day_is_named_and_comes_back_with_the_return(client, database, make_case, monkeypatch):
    """The user told two payments of 31 January apart; the one was made on the 3rd. The answer is kept in the history,
    named as one to confirm, and stands again after the one-click return."""
    cid = make_case("Synthetic answered case")
    payer = bank("31", ("2026-01-01 09:00:00", "1.00", "999.00", "SYN-T1"), ("2026年1月3日10:00:00", "100.00", "899.00", "SYN-T2"))
    payee = HEAD + ("\n2026-01-01 09:30:00,SYN-B-0002,SYN-A-0001,贷,2.00,502.00"
                    "\n2026-01-31 15:00:00,SYN-B-0002,SYN-A-0001,贷,100.00,602.00\n")
    with before(monkeypatch, database):
        register(client, cid, ("payer.csv", payer))
        register(client, cid, ("payee.csv", payee.encode()))
    _counted(client, cid)
    pending = lambda: client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    [group] = pending()
    assert decide(client, cid, group, "separate").status_code == 200
    assert pending() == []
    given = database.q_raw("select decision_id,verdict,actor from mirror_decisions where case_id=? order by seq", [cid])
    upgrade_reread.run_pending()
    current = status(client, cid)
    assert (current["state"], current["summary"]["verdicts_to_confirm"]) == ("current", 1)
    assert "其中 1 笔原有认定需重新确认" in current["message"]
    assert "2026-01-03 10:00:00" in times(client, cid)
    assert database.q_raw("select decision_id,verdict,actor from mirror_decisions where case_id=? order by seq", [cid]) == given
    assert revert_current(client, cid).status_code == 200
    assert pending() == []


def test_the_strict_pairing_reads_the_days_its_rows_are_booked_on(client, make_case):
    """A payment and its written reversal, both 2026年3月5日 with the clock right behind, leave the count together."""
    from test_review_direction_fixes import _raw_flows, _strict_carriers
    from test_table_cancellations import transaction
    rows = [transaction(**{"交易时间": "2026年3月4日10:00:00"}),
            transaction(**{"交易时间": "2026年3月5日10:00:00", "交易金额": "10.00", "交易余额": "90.00", "交易流水号": "SYN-PAIR1"}),
            transaction(**{"交易时间": "2026年3月5日11:00:00", "交易金额": "-10.00", "摘要说明": "冲正", "交易余额": "100.00",
                           "交易流水号": "SYN-PAIR1"})]
    for carrier, case_id, _view in _strict_carriers(client, make_case, "Synthetic strict days", rows):
        assert _raw_flows(client, case_id) == [("SYN-OWN", "SYN-COUNTER", "1.00")], carrier
