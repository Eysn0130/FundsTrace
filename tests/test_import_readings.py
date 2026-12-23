"""A unit or a day/month order the heading leaves open, settled by the balance chain. Synthetic originals."""
import datetime as dt
from decimal import Decimal
import io
import json
import zipfile

import pytest

from app.services import import_column_decision
from app.services.decisions import evidence_import, import_readings
from app import db, table_import
from test_automatic_table_import import preview
from test_decisions_import_queue import asked_column, models, staged  # noqa: F401
from test_folder_evidence import complete

HEAD = ["交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "余额", "摘要"]


# Day numbers of at most 12 over a month's end: read the other way round, they run back.
DAYS = [dt.datetime(2026, 3, day) for day in (10, 11, 12)] + [dt.datetime(2026, 4, day) for day in (1, 2, 3)]


def _rows(n=24, dates="%Y-%m-%d %H:%M:%S", scale=100):
    cents, rows = 1000000, []
    for i in range(n):
        amount, income = (i % 7 + 1) * 1100 + i * 100, i % 3 == 0
        cents += amount if income else -amount
        rows.append([(DAYS[i // 4] + dt.timedelta(hours=9 + i % 4)).strftime(dates), "SYN-A", "SYN-B",
                     "收入" if income else "支出", f"{Decimal(amount) * Decimal(str(scale)) / 100:f}", f"{cents / 100:.2f}", "合成"])
    return rows


def _csv(rows, **renamed):
    head = [renamed.get(name, name) for name in HEAD]
    return "\n".join(",".join(line) for line in [head, *rows]).encode() + b"\n"


def _zip(**members):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        for path, content in members.items():
            archive.writestr(path, content)
    return packed.getvalue()


UNKNOWN = {"交易金额": "交易金额(账面)", "余额": "余额(元)"}


def _region(rows, **renamed):
    names = [renamed.get(name, name) for name in HEAD]
    fields = ["trade_time", "self_account", "counter_account", "direction", "amount", "balance", "summary"]
    return evidence_import.region("t.csv", 1, dict(enumerate(names, 1)),
                                  [(i, dict(enumerate(row, 1))) for i, row in enumerate(rows, 2)],
                                  decided=dict(enumerate(fields, 1)))


PROFILE = table_import.VOUCHER_REFERENCE_PROFILE
OPEN_DAYS = {"dates": "%d/%m/%Y %H:%M:%S"}


@pytest.mark.parametrize("scale, word", [(100, "分"), (10, "角"), (1, "元"), (0.001, "千元"), (0.0001, "万元")])
@pytest.mark.parametrize("place", ["账面", "单位"])
def test_only_the_scale_that_closes_every_step_is_read(scale, word, place):
    region = _region(_rows(scale=scale), **{**UNKNOWN, "交易金额": f"交易金额({place})"})
    assert import_readings.settle(region, PROFILE) == [("unit", 5, word)]


def test_a_unit_stays_open_without_an_anchor_or_a_closed_chain():
    rows = _rows(scale=100)
    assert import_readings.settle(_region(rows, **{**UNKNOWN, "余额": "余额(账面)"}), PROFILE) == []
    assert import_readings.settle(_region(rows[:15], **UNKNOWN), PROFILE) == []
    # The chain proves a ratio: with the balance silent, one to one may as well be fen throughout.
    assert import_readings.settle(_region(rows, 交易金额="交易金额(账面)"), PROFILE) == []
    assert import_readings.settle(_region(_rows(scale=1), 交易金额="交易金额(账面)"), PROFILE) == []
    broken = [list(row) for row in rows]
    broken[9][5] = "1.00"
    assert import_readings.settle(_region(broken, **UNKNOWN), PROFILE) == []
    # A unit the source states is not asked again.
    assert import_readings.settle(_region(rows, 交易金额="交易金额(分)"), PROFILE) == []


@pytest.mark.parametrize("unit", ["美元", "USD", "比索", "人民币", "港币元", "厘子", "metric", "百万元"])
def test_a_closed_chain_never_decides_what_currency_a_heading_names(unit):
    # Dollars close with dollars: the scale is proved, the currency is not.
    for renamed in ({"交易金额": f"交易金额({unit})"}, {"交易金额": f"交易金额({unit})", "余额": f"余额({unit})"},
                    {"交易金额": "交易金额(账面)", "余额": f"余额({unit})"}):
        if unit == "人民币" and "账面" in renamed["交易金额"]:
            continue  # yuan is written there: an anchor
        assert import_readings.settle(_region(_rows(scale=1), **renamed), PROFILE) == []


def test_a_foreign_heading_is_not_booked_as_rmb(client, make_case):
    case = make_case()
    view = preview(client, case, _csv(_rows(scale=1), 交易金额="交易金额(美元)"))
    assert view["table_summary"]["accepted"] == 0


@pytest.mark.parametrize("dates, order", [("%d/%m/%Y %H:%M:%S", "dmy"), ("%m/%d/%Y %H:%M:%S", "mdy")])
@pytest.mark.parametrize("reverse", [False, True])
def test_the_order_that_never_runs_against_the_chain_is_read(dates, order, reverse):
    rows = _rows(dates=dates, scale=1)
    assert import_readings.settle(_region(rows[::-1] if reverse else rows), PROFILE) == [("day_order", 1, order)]


def test_an_order_both_readings_satisfy_stays_open():
    rows = [[f"0{1 + i // 12}/0{1 + i // 12}/2026 {i % 12:02d}:00:00", *row[1:]] for i, row in enumerate(_rows())]
    assert import_readings.settle(_region(rows), PROFILE) == []


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
def test_the_ledger_states_the_amounts_and_days_the_chain_proves_and_a_reimport_agrees(client, make_case, packed):
    rows = _rows(**OPEN_DAYS)
    content = _csv(rows, **UNKNOWN)
    name = "合成.zip" if packed else "合成.csv"
    if packed:
        # A namesake that states its unit and its dates is left alone.
        other = [[*row[:1], "SYN-D", *row[2:6], "旁表"] for row in _rows(n=3)]
        content = _zip(**{"甲/明细.csv": content, "乙/明细.csv": _csv(other)})
    seen = []
    for _round in range(2):
        case = make_case(f"Synthetic {_round}")
        view = preview(client, case, content, filename=name)
        assert view["table_summary"]["unresolved"] == 0 and view["automatic"] is True
        [session] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
        held = import_column_decision.frozen_readings(json.loads(session["request_json"]))
        assert sorted((item["reading"], item["column"], item["value"]) for item in held) == [
            ("day_order", 1, "dmy"), ("unit", 5, "分")]
        assert "SYN-" not in json.dumps(held) and "合成" not in json.dumps(held, ensure_ascii=False)
        job = complete(client, case, view, ready=True)
        assert job["stage"] == "done" and job["result"]["ok"] == len(rows) + (3 if packed else 0)
        # Written with the rows themselves: which reading, by which rule and version, from which decision.
        [batch] = db.q_raw("select result_json from import_sessions where import_id=?", [view["import_id"]])
        kept = json.loads(batch["result_json"])["column_readings"]
        assert sorted((item["reading"], item["column"], item["value"], item["decided_by"], item["proof_version"],
                       item["member_path"]) for item in kept) == [
            (kind, column, value, "rule", "region-reading-balance-v1", "甲/明细.csv" if packed else "table.csv")
            for kind, column, value in (("day_order", 1, "dmy"), ("unit", 5, "分"))]
        base = f"/api/v1/cases/{case}"
        found = sorted((r["trade_time"], r["amount"], r["balance"]) for r in client.get(
            base + "/flows?granularity=observations&page_size=100").raise_for_status().json()["items"]
            if r["summary"] == "合成")
        expected = _rows(scale=1)
        assert found == sorted((row[0], f"{Decimal(row[4]):.2f}", row[5]) for row in expected)
        seen.append(found)
        client.delete(base + f"/sources/{view['import_id']}/operation",
                      params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
        assert client.get(base + "/flows").json()["total"] == 0
    assert seen[0] == seen[1]


def test_changing_the_mapping_by_hand_drops_the_frozen_readings(client, make_case):
    from test_import_column_decision import repreview

    case = make_case()
    view = preview(client, case, _csv(_rows(), **UNKNOWN))
    mapping = {field: column for field, column in view["mapping"].items() if field != "summary"}
    changed = repreview(client, case, {**view, "mapping": mapping}).raise_for_status().json()
    [session] = db.q_raw("select request_json from import_sessions where import_id=?", [changed["import_id"]])
    assert import_column_decision.frozen_readings(json.loads(session["request_json"])) == []


def test_the_cached_preview_is_not_taken_for_another_reading():
    from app import import_preview_cache

    session = {"import_id": "a", "request_json": "{}"}
    other = {**session, "request_json": json.dumps({import_column_decision.KEY: {"readings": [{"value": "分"}]}})}
    assert import_preview_cache.key(session, "p", False) != import_preview_cache.key(other, "p", False)


def test_a_late_answer_keeps_the_unit_the_rule_settled(client, make_case, models, monkeypatch):
    from app.services.decisions import calibration, import_assessed, import_queue, review
    from test_api_v1 import poll

    models[1]["answer"] = lambda _role, text: ("summary", 0.95) if asked_column(text) == "C7" else ("NONE", 0.99)
    model = calibration.model_revision(client.app.state.model_runtime, review.REVIEW_VERSION)
    monkeypatch.setattr(calibration, "ENTRIES", tuple(calibration.Entry(
        "import", import_assessed.CLAIM, "summary__whole_column", import_assessed.question(narrowed), model,
        0.9, None, 300, 0, "0" * 64) for narrowed in (False, True)))
    case = make_case()
    view = preview(client, case, _csv(_rows(), **UNKNOWN, 摘要="业务事由"))
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert complete(client, case, view, ready=True)["result"]["ok"] == 24
    late = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply", json={
        "ready_revision": view["ready_evidence"]["revision"],
        "column_decisions": [{"receipt_id": decision["position"], "confirmed_by_user": False}]}).raise_for_status().json()
    assert late["committed"] is True and poll(client, case, late["import_id"])["result"]["ok"] == 24
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations&page_size=100").json()["items"]
    assert len(rows) == 24 and {row["summary"] for row in rows} == {"合成"}
    assert sorted(row["amount"] for row in rows) == sorted(f"{Decimal(row[4]):.2f}" for row in _rows(scale=1))


def test_an_unproved_unit_still_waits_for_the_user(client, make_case):
    view = preview(client, make_case(), _csv(_rows()[:10], **UNKNOWN))
    assert view["automatic"] is False and view["table_summary"]["accepted"] == 0


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
def test_a_preview_settled_before_a_restart_imports_the_same_after_it(client, database, make_case, packed):
    from app import import_preview_cache

    content = _csv(_rows(**OPEN_DAYS), **UNKNOWN)
    case = make_case()
    view = preview(client, case, _zip(**{"甲/明细.csv": content}) if packed else content,
                   filename="合成.zip" if packed else "合成.csv")
    # Nothing of the preview's own parse survives: only the session and its retained original.
    import_preview_cache.discard()
    with evidence_import._CACHE_LOCK:
        evidence_import._CACHE.clear()
    with database._lock:
        database._con.close()
        database._con = None
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 24
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations&page_size=100").json()["items"]
    assert sorted((r["trade_time"], r["amount"], r["balance"]) for r in rows) == sorted(
        (row[0], f"{Decimal(row[4]):.2f}", row[5]) for row in _rows(scale=1))


@pytest.mark.parametrize("place", ["账面", "单位"])
def test_a_table_that_writes_no_unit_anywhere_is_not_booked_as_yuan(client, make_case, place):
    fen = [[*row[:5], f"{Decimal(row[5]) * 100:f}", row[6]] for row in _rows(scale=100)]
    view = preview(client, make_case(), _csv(fen, 交易金额=f"交易金额({place})"))
    assert view["automatic"] is False and view["table_summary"]["accepted"] == 0


def _without_unit(rows):
    """A ledger in fen beside a balance in yuan and a balance before that writes no unit."""
    head = [{"交易金额": "交易金额(账面)", "余额": "余额(元)"}.get(name, name) for name in HEAD] + ["交易前余额"]
    before = [Decimal(row[5]) - (1 if row[3] == "收入" else -1) * Decimal(row[4]) / 100 for row in rows]
    return "\n".join(",".join(line) for line in [
        head, *[[*row, f"{value:.2f}"] for row, value in zip(rows, before)]]).encode() + b"\n"


@pytest.mark.parametrize("seen", [True, False], ids=["withheld", "refused_by_the_parser"])
@pytest.mark.parametrize("good", [{**UNKNOWN}, {"余额": "本次余额"}], ids=["unit", "balance_rule"])
def test_one_region_left_open_takes_nothing_from_another(client, make_case, monkeypatch, seen, good):
    if not seen:
        monkeypatch.setattr(import_readings, "_silent_beside", lambda *_args: False)
    rows = _rows(scale=100 if "交易金额" in good else 1)
    sound = _csv(rows, **good)
    alone = preview(client, make_case("单独"), sound)
    assert alone["table_summary"]["accepted"] == 24
    # One workbook, three sheets: the middle one stays open.
    from openpyxl import Workbook

    book, packed = Workbook(), io.BytesIO()
    book.remove(book.active)
    for name, content in (("甲", sound), ("乙", _without_unit(_rows())), ("丙", sound.replace(b"SYN-A", b"SYN-D"))):
        sheet = book.create_sheet(name)
        for line in content.decode().splitlines():
            sheet.append(line.split(","))
    book.save(packed)
    view = preview(client, make_case("合成多表"), packed.getvalue(), filename="合成.xlsx")
    [session] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(session["request_json"])
    taken = [*import_column_decision.frozen_readings(request), *import_column_decision.frozen(request)]
    assert len(taken) == 2 == len({entry["member_path"] for entry in taken})
    assert view["table_summary"]["accepted"] == 48 and view["table_summary"]["unresolved"] == 24


def test_a_rule_refused_after_a_reading_leaves_the_preview_the_session_holds(client, make_case, monkeypatch):
    from app.services import imports
    from app.services.cases import ServiceError

    real = imports.repreview

    def repreview(case_id, import_id, body, **options):
        if any(not choice.receipt_id.rsplit(":", 1)[-1].startswith(("unit", "day_order"))
               for choice in body.column_decisions or ()):
            raise ServiceError(422, "column_decision_unproven", "合成拒绝")
        return real(case_id, import_id, body, **options)

    monkeypatch.setattr(imports, "repreview", repreview)
    case = make_case()
    view = preview(client, case, _zip(**{"甲/明细.csv": _csv(_rows(), **UNKNOWN),
                                         "乙/明细.csv": _csv(_rows(scale=1), 余额="本次余额")}), filename="合成.zip")
    assert "unknown_unit" not in view["table_summary"]["reason_counts"]
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == view["table_summary"]["accepted"]


@pytest.mark.parametrize("dates", ["%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S"])
def test_rows_that_need_the_user_once_read_hold_the_upload(client, make_case, dates):
    def table(rows, note):
        head = [*HEAD, "交易流水号"]
        return "\n".join(",".join(line) for line in [
            head, *[[*row[:6], note, f"SYN{i:04}"] for i, row in enumerate(rows)]]).encode() + b"\n"

    case = make_case()
    first = preview(client, case, table(_rows(scale=1)[:10], "合成"))
    assert complete(client, case, first, ready=True)["result"]["ok"] == 10
    view = preview(client, case, table(_rows(scale=1, dates=dates), "另一种写法"), filename="再传.csv")
    assert view["table_summary"]["accepted"] == 14 and view["automatic"] is False


def test_a_reading_named_twice_is_refused(client, make_case, monkeypatch):
    from app.api.models import ColumnDecisionChoice, RepreviewRequest
    from app.services import imports
    from app.services.cases import ServiceError
    from app.services.decisions import import_queue

    codes = []

    def twice(case_id, import_id, shown, revision, receipts):
        with pytest.raises(ServiceError) as refused:
            imports.repreview(case_id, import_id, RepreviewRequest(
                mode=shown["mode"], mapping=shown["mapping"], ready_revision=revision,
                column_decisions=[ColumnDecisionChoice(receipt_id=item) for item in receipts * 2]))
        codes.append(refused.value.code)
        raise refused.value

    monkeypatch.setattr(import_queue, "_admit_rules", twice)
    preview(client, make_case(), _csv(_rows(), **UNKNOWN))
    assert codes == ["column_decision_invalid"]


def test_tables_under_the_same_headings_go_in_together(client, make_case):
    content = _csv(_rows(), **UNKNOWN)
    view = preview(client, make_case(), content + content.replace(b"SYN-A", b"SYN-D"))
    assert view["automatic"] is True and view["table_summary"]["accepted"] == 48


@pytest.mark.parametrize("rows", [24, 5])
def test_an_ordinary_ledger_that_writes_no_unit_goes_in_as_before(client, make_case, rows):
    # No heading raises a question of units: yuan by the standing contract, whatever the length.
    case, content = make_case(), _csv(_rows(rows, scale=1))
    assert import_readings.settle(_region(_rows(rows, scale=1)), PROFILE) == []
    view = preview(client, case, content)
    assert view["automatic"] is True and view["table_summary"]["accepted"] == rows
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == rows and "column_readings" not in job["result"]
    booked = client.get(f"/api/v1/cases/{case}/flows?granularity=observations&page_size=100").json()["items"]
    assert sorted(row["amount"] for row in booked) == sorted(f"{Decimal(row[4]):.2f}" for row in _rows(rows, scale=1))


@pytest.mark.parametrize("dates", ["%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S"])
def test_a_reference_conflict_only_the_read_rows_show_waits_for_the_user(client, make_case, dates):
    rows = [[*row, f"SYN{i:04}", f"REF{i:04}" if i >= 18 else ""] for i, row in enumerate(_rows(scale=1, dates=dates))]
    content = "\n".join(",".join(line) for line in [[*HEAD, "交易流水号", "凭证号"], *rows]).encode() + b"\n"
    view = preview(client, make_case(), content)
    assert view["table_summary"]["reason_counts"].get("conflicting_field") == 6 and view["automatic"] is False


@pytest.mark.parametrize("stated, order", [(None, ["mdy"]), ("2026-01-05 2026-02-04 2026-03-03", ["mdy"]),
                                           ("2026-05-01 2026-04-02 2026-03-03", [])])
def test_another_date_in_the_row_that_agrees_with_the_refused_order_keeps_it_open(stated, order):
    days = ["01/05/2026", "02/04/2026", "03/03/2026"]
    rows = [[f"{days[i // 8]} {9 + i % 8:02}:00:00", *row[1:]] for i, row in enumerate(_rows(scale=1))]
    region = _region(rows)
    if stated:
        region = evidence_import.region("t.csv", 1, {**region.headings, 8: "起息日期"}, [
            (number, dict(enumerate([*row, stated.split()[i // 8]], 1))) for i, (number, row) in enumerate(enumerate(rows, 2))],
            decided=region.decided)
    assert [value for _reading, _column, value in import_readings.settle(region, PROFILE)] == order


@pytest.mark.parametrize("short", [False, True], ids=["whole", "with_a_short_page"])
def test_many_tables_are_read_a_bounded_number_of_times(client, make_case, monkeypatch, short):
    from openpyxl import Workbook

    from app.services.decisions import import_queue

    book, packed, counts = Workbook(), io.BytesIO(), {"read": 0, "admitted": 0}
    book.remove(book.active)
    for number in range(8):
        sheet = book.create_sheet(f"表{number}")
        lines = _csv(_rows(), **UNKNOWN).replace(b"SYN-A", f"SYN-{number}".encode()).decode().splitlines()
        for line in lines + (lines[:4] if short else []):
            sheet.append(line.split(","))
    book.save(packed)
    read, admit = import_queue._whole_region, import_queue._admit_rules

    def counted(name, call):
        def run(*args, **options):
            counts[name] += 1
            return call(*args, **options)
        return run

    monkeypatch.setattr(import_queue, "_whole_region", counted("read", read))
    monkeypatch.setattr(import_queue, "_admit_rules", counted("admitted", admit))
    view = preview(client, make_case(), packed.getvalue(), filename="合成.xlsx")
    assert view["table_summary"]["accepted"] == (0 if short else 192)
    assert counts["admitted"] == (0 if short else 1) and counts["read"] <= 16
