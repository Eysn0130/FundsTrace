"""A unit the heading leaves open, settled by the balance chain. Synthetic originals."""
import datetime as dt
from decimal import Decimal
import io
import json
import zipfile

import pytest

from app.services import import_column_decision
from app.services.decisions import evidence_import, import_queue, import_readings
from app import db, table_import
from test_automatic_table_import import preview
from test_decisions_import_queue import models, staged  # noqa: F401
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


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
def test_the_ledger_states_the_amounts_the_chain_proves_and_a_reimport_agrees(client, make_case, packed):
    rows = _rows()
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
            ("unit", 5, "分")]
        assert "SYN-" not in json.dumps(held) and "合成" not in json.dumps(held, ensure_ascii=False)
        job = complete(client, case, view, ready=True)
        assert job["stage"] == "done" and job["result"]["ok"] == len(rows) + (3 if packed else 0)
        # Written with the rows themselves: which reading, by which rule and version, from which decision.
        [batch] = db.q_raw("select result_json from import_sessions where import_id=?", [view["import_id"]])
        kept = json.loads(batch["result_json"])["column_readings"]
        assert sorted((item["reading"], item["column"], item["value"], item["decided_by"], item["proof_version"],
                       item["member_path"]) for item in kept) == [
            ("unit", 5, "分", "rule", "region-reading-balance-v1", "甲/明细.csv" if packed else "table.csv")]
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
    from app.services.decisions import import_party_proof
    from test_api_v1 import poll
    from test_import_party_second_book import ASKED, OWN, _calibrate, account, book, meaning, reviewer

    # Money out goes to three people whose own books are in the case, in yuan; money in comes from a fourth.
    lines, yuan = _rows(), [f"{Decimal(row[4]):.2f}" for row in _rows(scale=1)]
    party = [3 if row[3] == "收入" else n // 2 % 3 for n, row in enumerate(lines)]
    number = [f"SYNB2026{n:04d}77" for n in range(len(lines))]
    models[1]["answer"] = lambda _role, text: ("PARTY" if meaning(text) else "NONE", 0.99)
    reviewer.__wrapped__(monkeypatch)  # for this test alone: as a fixture it would answer in every test of this file
    _calibrate(client, monkeypatch, import_party_proof.PATH)
    case = make_case()
    paid = [(row[0], to, amount, no) for row, to, amount, no in zip(lines, party, yuan, number) if to < 3]
    for to in range(3):
        book(client, case, paid, to)
    content = "\n".join(",".join(line) for line in [
        ["交易时间", "本方账号", "本方户名", ASKED, "对方户名", "收支标志", UNKNOWN["交易金额"], UNKNOWN["余额"], "摘要", "交易流水号", "币种"],
        *([row[0], OWN, "合成甲", account(to), f"合成{to}", *row[3:], no, "CNY"]
          for row, to, no in zip(lines, party, number))]).encode() + b"\n"
    view = preview(client, case, content)
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (decision["field"], decision["admission"]) == ("counter_account", "auto")

    def state(import_id):
        """The frozen readings of an import, and the (amount, other party) of the rows the case holds of this book."""
        [session] = db.q_raw("select request_json from import_sessions where import_id=?", [import_id])
        readings = import_column_decision.frozen_readings(json.loads(session["request_json"]))
        flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations&page_size=100").json()["items"]
        return ([(item["reading"], item["column"], item["value"]) for item in readings],
                sorted((row["amount"], row["payer_account"] if row["payee_account"] == OWN else row["payee_account"])
                       for row in flows if row["self_account"] == OWN))

    assert complete(client, case, view, ready=True)["result"]["ok"] == 24
    readings, rows = state(view["import_id"])
    # The second books tell the three they belong to already; the fourth is told by the column alone.
    assert readings == [("unit", 7, "分")] and [amount for amount, _ in rows] == sorted(yuan)
    assert account(3) not in {other for _, other in rows}
    late = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply", json={
        "ready_revision": view["ready_evidence"]["revision"],
        "column_decisions": [{"receipt_id": decision["position"], "confirmed_by_user": False}]}).raise_for_status().json()
    assert late["committed"] is True and poll(client, case, late["import_id"])["result"]["ok"] == 24
    assert late["import_id"] != view["import_id"]
    assert state(late["import_id"]) == ([("unit", 7, "分")], sorted(zip(yuan, map(account, party))))


def test_an_unproved_unit_still_waits_for_the_user(client, make_case):
    view = preview(client, make_case(), _csv(_rows()[:10], **UNKNOWN))
    assert view["automatic"] is False and view["table_summary"]["accepted"] == 0


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
def test_a_preview_settled_before_a_restart_imports_the_same_after_it(client, database, make_case, packed):
    from app import import_preview_cache

    content = _csv(_rows(), **UNKNOWN)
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
@pytest.mark.parametrize("good", [{**UNKNOWN}, {"余额": "Ledger Balance"}], ids=["unit", "balance_rule"])
def test_one_region_left_open_takes_nothing_from_another(client, make_case, monkeypatch, seen, good):
    # Ledger Balance: a heading no rule names. 当前余额 is read by its own steps.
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
        if any(not choice.receipt_id.rsplit(":", 1)[-1].startswith("unit")
               for choice in body.column_decisions or ()):
            raise ServiceError(422, "column_decision_unproven", "合成拒绝")
        return real(case_id, import_id, body, **options)

    monkeypatch.setattr(imports, "repreview", repreview)
    case = make_case()
    view = preview(client, case, _zip(**{"甲/明细.csv": _csv(_rows(), **UNKNOWN),
                                         "乙/明细.csv": _csv(_rows(scale=1), 余额="Ledger Balance")}), filename="合成.zip")
    assert "unknown_unit" not in view["table_summary"]["reason_counts"]
    job = complete(client, case, view, ready=True)
    # Both files print one ledger: what the second lists again supports the first's rows and adds none.
    result = job["result"]
    assert job["stage"] == "done" and result["ok"] + result["rows_dup"] == view["table_summary"]["accepted"]
    assert result["ok"] > 0


@pytest.mark.parametrize("unit_open", [False, True])
def test_rows_that_need_the_user_once_read_hold_the_upload(client, make_case, unit_open):
    """Ten rows under the numbers of ten booked before, with one more column of notes, in tables without an own
    account: held for the user. (Another summary alone holds none any more, ruling of 2026-12-24.)"""
    def table(unit_open=False, more=False, **size):
        renamed = {**(UNKNOWN if unit_open else {"余额": "余额(元)"}), "本方账号": "付款账号", "对方账号": "收款账号"}
        head = [*[renamed.get(name, name) for name in HEAD], "交易流水号", *(["备注"] if more else [])]
        rows = _rows(scale=100 if unit_open else 1)[:size.get("n")]
        return "\n".join(",".join(line) for line in [
            head, *[[*row, f"SYN{i:04}", *(["附注"] if more else [])] for i, row in enumerate(rows)]]).encode() + b"\n"

    case = make_case()
    assert complete(client, case, preview(client, case, table(n=10)), ready=True)["result"]["ok"] == 10
    view = preview(client, case, table(unit_open, more=True), filename="再传.csv")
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


@pytest.mark.parametrize("unit_open", [False, True])
def test_another_reference_in_some_rows_keeps_none_of_them_out(client, make_case, unit_open):
    renamed = UNKNOWN if unit_open else {}
    rows = [[*row, f"SYN{i:04}", f"REF{i:04}" if i >= 18 else ""]
            for i, row in enumerate(_rows(scale=100 if unit_open else 1))]
    content = "\n".join(",".join(line) for line in [
        [*[renamed.get(name, name) for name in HEAD], "交易流水号", "凭证号"], *rows]).encode() + b"\n"
    view = preview(client, make_case(), content)
    # A second number says nothing against the money its row writes (F84, 2026-12-24): six rows used to wait.
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 24}
    # Which column names the payment is still the user's to say where its headings were read, not known.
    assert view["automatic"] is (not unit_open)


def test_a_new_reference_conflict_takes_back_the_automatic_import():
    from app.services.decisions import import_queue

    before, after = [{"reference_policy_available": True, "table_summary": {
        "accepted": 18, "unresolved": 6, "reason_counts": {"conflicting_field": count}}} for count in (0, 6)]
    assert import_queue._waits(before, after, {}) is True and import_queue._waits(after, after, {}) is False


def test_a_chain_does_not_decide_which_part_of_a_date_is_the_day(client, make_case):
    rows = _rows(scale=100, dates="%d/%m/%Y %H:%M:%S")
    assert import_readings.settle(_region(rows, **UNKNOWN), PROFILE) == [("unit", 5, "分")]
    view = preview(client, make_case(), _csv(rows, **UNKNOWN))
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (0, 24)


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


def _later_members(count=3):
    """A first member that fills the preview's sample and its examples, and later ones whose unit is not read."""
    rows = [[row[0], f"SYN-F{book}", *row[2:]] for book in range(5) for row in _rows(scale=1)]
    first = _csv([[*row[:4], "", *row[5:]] if i < 15 else row for i, row in enumerate(rows)])
    return {"0/明细.csv": first, **{f"{n}/明细.csv": _csv(
        [[row[0], f"SYN-L{n}", *row[2:]] for row in _rows(scale=100)], **UNKNOWN) for n in range(1, count + 1)}}


def test_the_later_members_of_a_package_take_the_same_rules(client, make_case):
    case = make_case("合成多成员")
    view = preview(client, case, _zip(**_later_members()), filename="合成.zip")
    # Their rows are neither shown nor among the examples: only the preview's own tables are granted.
    assert {scope["member_path"] for scope in view["ready_evidence"]["scopes"]} == {"0/明细.csv"}
    assert "unknown_unit" not in view["table_summary"]["reason_counts"]
    assert view["table_summary"]["accepted"] == 105 + 3 * 24
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 105 + 3 * 24
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations&page_size=200").json()["items"]
    assert sorted(row["amount"] for row in rows if row["self_account"] == "SYN-L2") == sorted(
        f"{Decimal(row[4]) / 100:.2f}" for row in _rows(scale=100))


def test_the_later_members_of_a_package_are_asked_about(client, make_case):
    from app.services.decisions import import_queue

    members = _later_members(1)
    members["2/明细.csv"] = _csv(_rows(5, scale=1), 余额="本次结存数")
    case = make_case("合成多成员出题")
    view = preview(client, case, _zip(**members), filename="合成.zip")
    asks, skipped = import_queue.plan(case, view["import_id"], view)
    assert any(key[0] == "2/明细.csv" for _, key, *_ in [*asks, *skipped])


def test_a_package_of_very_many_tables_keeps_the_previews_own_evidence(client, make_case, monkeypatch):
    from app.services import import_ready_evidence as evidence

    monkeypatch.setattr(evidence, "_MAX_FURTHER_BYTES", 900)
    view = preview(client, make_case("合成很多成员"), _zip(**_later_members(4)), filename="合成.zip")
    [session] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    kept = json.loads(session["request_json"])[evidence._KEY]
    assert view["ready_evidence"]["scopes"] and len(kept.get(evidence.FURTHER, ())) < 4
    assert view["table_summary"]["reason_counts"].get("unknown_unit", 0) % 24 == 0


# Trade days of six months, at most 12 each: read the other way round, they run back at every month's end.
def _dated(months=(1, 2, 3, 4, 5, 6), days=(3, 5, 8, 11), written="%d/%m/%Y", **more):
    """A closed ledger dated in one written form, with `more` columns: {heading: day -> text}."""
    when = [dt.date(2026, month, day) for month in months for day in days]
    rows = [[day.strftime(written), *row[1:], *(value(day) for value in more.values())]
            for day, row in zip(when, _rows(len(when), scale=1))]
    names = [*HEAD, *more]
    fields = ["trade_time", "self_account", "counter_account", "direction", "amount", "balance", "summary"]

    def region(outside=()):
        return evidence_import.region("t.csv", 1, dict(enumerate(names, 1)),
                                      [(i, dict(enumerate(row, 1))) for i, row in enumerate(rows, 2)],
                                      decided=dict(enumerate(fields, 1)), outside=outside)
    return rows, region


SHORT = {"months": (1, 2), "days": (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12)}


def _order(region, booked=None):
    return import_readings.settle(region, PROFILE, (), booked and (lambda _factors: booked))


@pytest.mark.parametrize("written, order", [("%d/%m/%Y", "dmy"), ("%m/%d/%Y", "mdy"), ("%d.%m.%Y", "dmy")])
def test_a_day_order_stands_on_many_places_over_several_months(written, order):
    rows, region = _dated(written=written)
    assert _order(region()) == [("day_order", 1, order)]
    # The same ledger listed newest first.
    rows.reverse()
    assert _order(region()) == [("day_order", 1, order)]
    # One date that runs back under the right reading too: nothing is told.
    rows[3][0], rows[14][0] = rows[14][0], rows[3][0]
    assert _order(region()) == []


def test_a_blank_date_neither_speaks_for_an_order_nor_stops_one():
    """The user's ruling of 2026-12-24: a blank cell only says nothing was entered there."""
    for blanks in ((0,), (-1,), (7,), (0, 7, 13, -1)):
        rows, region = _dated()
        for index in blanks:
            rows[index][0] = ""
        assert _order(region()) == [("day_order", 1, "dmy")]
    rows, region = _dated()
    rows[7][0] = "未记录"
    assert _order(region()) == []


def test_too_few_places_or_months_leave_the_day_order_open():
    assert _order(_dated(**SHORT)[1]()) == []
    # Four month ends are four places at most where each month has one day beyond it.
    assert _order(_dated(months=(1, 2, 3), days=(4, 5, 6, 7, 8, 9, 10, 11))[1]()) == []


@pytest.mark.parametrize("beside, order", [
    ({"记账日期": lambda day: f"{day + dt.timedelta(1):%Y-%m-%d}"}, "dmy"),  # booked the next day
    ({"起息日": lambda day: f"{day + dt.timedelta(1):%d-%b-%Y}"}, "dmy"),  # an English month
    ({"起息日": lambda day: f"{day:%b %d, %Y}"}, "dmy"),
    ({"对账日期": lambda day: f"{day + dt.timedelta(1):%d/%m/%Y}"}, "dmy"),  # another column proves day first
    ({"对账日期": lambda day: f"{day + dt.timedelta(9):%d/%m/%Y}"}, None),  # too far from the rows to be their day
    ({"对账日期": lambda day: f"{day + dt.timedelta(9):%m/%d/%Y}"}, None),  # or month first: against the chain
    ({"记账日期": lambda day: f"{day.year}-{day.day:02}-{day.month:02}"}, None),  # it states the refused day
    ({"记账日期": lambda day: f"{day:%d/%m/%y}"}, None),  # a two-digit year says nothing
    ({"开户日期": lambda day: "2011-06-09"}, None),
])
def test_another_dated_column_backs_or_stops_the_chain(beside, order):
    assert _order(_dated(**SHORT, **beside)[1]()) == ([("day_order", 1, order)] if order else [])
    if order is None and "%d" not in str(beside):
        many = _order(_dated(**beside)[1]())
        assert many == ([("day_order", 1, "dmy")] if next(iter(beside.values()))(dt.date(2026, 1, 3)) in (
            "03/01/26", "2011-06-09", "12/01/2026") else [])


@pytest.mark.parametrize("line, order", [
    ("查询期间：2026-01-01 至 2026-02-28", "dmy"),
    ("起始日期 2026年1月1日  终止日期 2026年2月28日", "dmy"),
    ("查询期间：2026-03-01 至 2026-12-31", None),  # it leaves the chain's own reading out
    ("开户日期 2026-01-01，打印日期 2026-02-28", None),
])
def test_the_period_a_table_states_backs_or_stops_the_chain(line, order):
    outside = ((1, {1: line}, evidence_import.NEAR),)
    assert _order(_dated(**SHORT)[1](outside)) == ([("day_order", 1, order)] if order else [])
    if "03-01" in line:
        assert _order(_dated()[1](outside)) == []


def test_the_rows_a_case_already_holds_back_or_stop_the_chain():
    rows, region = _dated(**SHORT)
    days = [dt.datetime.strptime(row[0], "%d/%m/%Y").date() for row in rows]
    assert _order(region(), {index: (day, True) for index, day in enumerate(days)}) == [("day_order", 1, "dmy")]
    assert _order(region(), {index: (day, False) for index, day in enumerate(days)}) == []
    assert _order(region(), {0: (days[0], True), 1: (days[1], True)}) == []
    turned = {index: (dt.date(day.year, day.day, day.month), False) for index, day in enumerate(days)}
    assert _order(region(), turned) == [] == _order(_dated()[1](), {1: (dt.date(2026, 5, 1), False)})


@pytest.mark.parametrize("written", ["%d/%m/%y", "%d-%b-%Y", "%y/%m/%d"])
def test_other_written_forms_are_not_given_a_day_order(written):
    assert _order(_dated(written=written)[1]()) == []


def _file(rows, *more):
    return "\n".join(",".join(line) for line in [[*HEAD, *more], *rows]).encode() + b"\n"


def test_a_day_order_goes_in_with_its_source_named(client, make_case):
    rows, _region_ = _dated()
    case = make_case("合成日月")
    view = preview(client, case, _file(rows))
    assert view["automatic"] is True and view["table_summary"]["accepted"] == 24
    job = complete(client, case, view, ready=True)
    [kept] = job["result"]["column_readings"]
    assert (kept["reading"], kept["value"], kept["basis"]) == ("day_order", "dmy", "凭余额先后推定")
    booked = client.get(f"/api/v1/cases/{case}/flows?granularity=observations&page_size=100").json()["items"]
    assert sorted(row["trade_time"][:10] for row in booked) == sorted(
        f"{dt.datetime.strptime(row[0], '%d/%m/%Y'):%Y-%m-%d}" for row in rows)


def test_a_short_ledger_takes_its_day_order_from_the_rows_the_case_holds(client, make_case):
    rows, _region_ = _dated(**SHORT)
    case = make_case("合成日月重叠")
    rows = [[row[0], "SYN-A1", *row[2:]] for row in rows]
    dated = [[f"{dt.datetime.strptime(row[0], '%d/%m/%Y'):%Y-%m-%d}", *row[1:]] for row in rows]
    assert preview(client, case, _file(rows))["table_summary"]["accepted"] == 0
    view = preview(client, case, _file(dated[:12]))
    assert complete(client, case, view, ready=True)["result"]["ok"] == 12
    view = preview(client, case, _file(rows), filename="另一份.csv")
    assert "invalid_time" not in view["table_summary"]["reason_counts"]
    # An order inferred here is no witness for the next table.
    complete(client, case, view, ready=True)
    region = evidence_import.region("t.csv", 1, dict(enumerate(HEAD, 1)),
                                    [(i, dict(enumerate(row, 1))) for i, row in enumerate(rows, 2)],
                                    decided={1: "trade_time", 2: "self_account", 4: "direction", 5: "amount", 6: "balance"})
    held = import_readings.booked_days(case, region, {5: Decimal(1), 6: Decimal(1)})
    assert len(rows) == 24 and {index for index, (_day, sure) in held.items() if sure} == set(range(12))
    # Restored from a package the imports are no longer on record: the days can only speak against.
    from app import case_packages
    restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    held = import_readings.booked_days(restored, region, {5: Decimal(1), 6: Decimal(1)})
    assert held and not any(sure for _day, sure in held.values())


@pytest.mark.parametrize("second", ["turned", "proven"])
def test_two_tables_under_the_same_headings_that_disagree_stay_open(client, make_case, second):
    day_first, month_first = _dated()[0], _dated(written="%m/%d/%Y")[0]
    if second == "proven":
        month_first[-1][0] = "06/28/2026"
    members = {"甲/明细.csv": _file(day_first),
               "乙/明细.csv": _file([[row[0], "SYN-Z", *row[2:]] for row in month_first])}
    view = preview(client, make_case("合成日月不一"), _zip(**members), filename="合成.zip")
    assert view["table_summary"]["reason_counts"]["invalid_time"] == (48 if second == "turned" else 24)
    alone = preview(client, make_case("合成日月一致"), _zip(**{"甲/明细.csv": members["甲/明细.csv"]}), filename="合成.zip")
    assert alone["table_summary"]["accepted"] == 24


@pytest.mark.parametrize("heading, text", [("摘要", "25/12/2025"), ("备注", "退款 25/12/2025"), ("对方开户日期", "25/03/2011"),
                                           ("开户日期", "25/03/2011")])
def test_one_date_in_another_column_is_no_witness(heading, text):
    rows, region = _dated(**SHORT)
    assert _order(region()) == []
    names = [*HEAD, heading]
    cells = [(i, dict(enumerate([*row, text if i == 9 else ""], 1))) for i, row in enumerate(rows, 2)]
    beside = evidence_import.region("t.csv", 1, dict(enumerate(names, 1)), cells, decided={
        1: "trade_time", 4: "direction", 5: "amount", 6: "balance"})
    assert _order(beside) == []


@pytest.mark.parametrize("heading", ["开卡日期", "合同日期", "发票日期", "建档日期", "申请日期", "对账单日期"])
def test_a_few_old_dates_written_day_first_are_no_witness(heading):
    rows, region = _dated(**SHORT)
    names = [*HEAD, heading]
    cells = [(i, dict(enumerate([*row, "25/03/2011" if i in (5, 9, 14) else ""], 1))) for i, row in enumerate(rows, 2)]
    beside = evidence_import.region("t.csv", 1, dict(enumerate(names, 1)), cells, decided={
        1: "trade_time", 4: "direction", 5: "amount", 6: "balance"})
    assert _order(beside) == []


def test_a_period_written_month_first_speaks_against_day_first():
    _rows_, region = _dated()
    assert _order(region()) == [("day_order", 1, "dmy")]
    around = region()._replace(outside=((1, {1: "查询期间：01/01/2026 至 06/30/2026"}, "preamble"),))
    assert _order(around) == []


@pytest.mark.parametrize("unit, scale", [("元", 1), ("分", 100), ("万元", Decimal("0.0001"))])
def test_rows_booked_under_the_other_days_stop_the_order_on_any_scale(client, make_case, unit, scale):
    rows, _region_ = _dated()
    rows = [[row[0], "SYN-A1", *row[2:]] for row in rows]
    turned = [[f"{dt.datetime.strptime(row[0], '%d/%m/%Y'):%Y-%d-%m}", *row[1:]] for row in rows]
    case = make_case("合成单位相反")
    view = preview(client, case, _file(turned))
    assert complete(client, case, view, ready=True)["result"]["ok"] == 24
    scaled = [[*row[:4], format(Decimal(row[4]) * scale, "f"), format(Decimal(row[5]) * scale, "f"), *row[6:]] for row in rows]
    text = _file(scaled).decode().replace("交易金额", f"交易金额({unit})", 1).replace("余额", f"余额({unit})", 1).encode()
    view = preview(client, case, text, filename="另一份.csv")
    assert view["table_summary"]["accepted"] == 0


@pytest.mark.parametrize("second", ["both", "short", "few places"])
def test_a_sibling_table_that_speaks_against_the_order_stops_it(client, make_case, second):
    day_first, other = _dated()[0], _dated(written="%m/%d/%Y")[0]
    if second == "both":
        other[-1][0], other[-2][0] = "06/28/2026", "28/06/2026"
    elif second == "short":
        other = other[:10]
        other[-1][0] = "06/28/2026"
    else:
        other = _dated(written="%m/%d/%Y", **SHORT)[0]
    view = preview(client, make_case("合成同表头"), _zip(**{
        "甲/明细.csv": _file(day_first), "乙/明细.csv": _file([[row[0], "SYN-Z", *row[2:]] for row in other])}),
        filename="合成.zip")
    assert view["table_summary"]["reason_counts"]["invalid_time"] >= 24


def test_a_table_past_the_list_of_regions_still_stops_the_order(client, make_case, monkeypatch):
    from app.services import import_ready_evidence

    monkeypatch.setattr(import_ready_evidence, "_MAX_FURTHER_BYTES", 1)
    day_first, other = _dated()[0], _dated(written="%m/%d/%Y")[0]
    other[-1][0] = "06/28/2026"
    members = {f"{n:02d}/明细.csv": _file(day_first) for n in range(9)}
    view = preview(client, make_case("合成清单外"), _zip(**members, **{"99/明细.csv": _file(other)}), filename="合成.zip")
    assert view["table_summary"]["reason_counts"]["invalid_time"] >= 9 * 24


def test_more_readings_than_one_repreview_takes_are_taken_in_turns(client, make_case, monkeypatch):
    monkeypatch.setattr(import_queue, "RULE_BATCH", 1)
    monkeypatch.setattr(import_queue, "RULE_SECONDS", 600)
    members = {f"{n}/明细.csv": _file([[row[0], f"SYN-{n}", *row[2:]] for row in _dated()[0]]) for n in range(3)}
    view = preview(client, make_case("合成分批"), _zip(**members), filename="合成.zip")
    assert view["table_summary"]["accepted"] == 72
