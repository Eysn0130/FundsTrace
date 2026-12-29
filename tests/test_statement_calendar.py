"""Independent synthetic calendar truth, including closed bank exports and the old receipt."""
from datetime import datetime
from itertools import product
import json

import pytest

from app import account_identity, db, native, table_import
from app.services import imports, upgrade_reread
from test_cross_source_support import cold_reopen, register
from test_reading_gate import _saved_readings
from test_time_spellings import _commit, _preview
from test_upgrade_reread import counted, facts, revert_current, status


@pytest.mark.parametrize("raw, expected", [
    ("2040年9月3日21:42:19", datetime(2040, 9, 3, 21, 42, 19)),
    ("2040年9月3日1:42:19", datetime(2040, 9, 3, 1, 42, 19)),
    ("2040年9月3日21:42:19.004091", datetime(2040, 9, 3, 21, 42, 19, 4091)),
    ("2040年9月3日21:42:19.004091802", datetime(2040, 9, 3, 21, 42, 19, 4091)),
    ("2040年9月3日", datetime(2040, 9, 3)),
    ("2040-09-03日01:02", datetime(2040, 9, 3, 1, 2)),
    ("2040-9-112:05", None), ("2040年9月112:05", None), ("2040/9/119:13", None),
    ("２０４０年９月３日１４:２３:５６", datetime(2040, 9, 3, 14, 23, 56)),
    ("2040.9.059:01", datetime(2040, 9, 5, 9, 1)),
    ("2040/09/176:00", datetime(2040, 9, 17, 6)),
    ("2040-09-1720:00", datetime(2040, 9, 17, 20)),
    ("2040年9月31日12:01", None), ("2040年9月3日24:00", None),
    ("2040年9月3日217:00", None), ("2040年9月3日20400904", None),
    ("2040-9-112:20:56.554607309", None),
])
def test_day_and_hour_have_one_meaning(raw, expected, monkeypatch):
    assert table_import._time(raw) == expected
    monkeypatch.setattr(native, "core", None)
    assert table_import._time(raw) == expected


def test_every_three_digit_split_of_day_and_hour():
    for year, month in [(2000, 2), (2100, 2), (2040, 9), (2040, 12)]:
        for run in range(1000):
            token = f"{run:03}"
            possible = set()
            for i in (1, 2):
                try:
                    possible.add(datetime(year, month, int(token[:i]), int(token[i:]), 17))
                except ValueError:
                    pass
            value = table_import._time(f"{year}-{month}-{token}:17")
            if len(possible) > 1:
                assert value is None, token
            if value is not None:
                assert possible == {value}


def test_current_and_frozen_cells_are_isolated():
    sample = "2026年3月2日10:00:00"
    now, then = datetime(2026, 3, 2, 10), datetime(2026, 3, 21)
    assert table_import._time(sample) == now
    with table_import.recorded_cells({"cell_reading": "cell-reading-v7"}):
        assert table_import._time(sample) == then
        assert table_import._time("2040-9-112:05") == datetime(2040, 9, 11, 2, 5)
        assert table_import._time("2040年9月3日 10时05分") == datetime(2040, 9, 3, 10, 5)
        with table_import.recorded_cells({"cell_reading": "cell-reading-62d3-v8"}):
            assert table_import._time(sample) == now
        assert table_import._time(sample) == then
    assert table_import._time(sample) == now


@pytest.mark.skipif(native.core is None, reason="build the statement reader")
def test_native_calendar_matches_reference(monkeypatch):
    cells = [day + tail for day, tail in product(
        ("2040年2月9日", "2100年2月29日", "2040-2-9", "2040.02.29", "0001年1月1日", "9999/12/31", "2040-09-31"),
        ("", "T", "00:00", "1:02", "12:10", " 7:15:16", "T23:59:59.999999", " 24:59:59", "16:55:03.00001",
         " 12:10:10.0000000", " 12:05+01:00", " 1:5", "\ud800", " 秒"))]
    assert native.core.statement_calendar("2040年2月9日12:01") == (2040, 2, 9, 12, 1, 0, 0)
    assert native.core.statement_calendar("2040-2-112:01") is None
    read = [table_import._time(cell) for cell in cells]
    monkeypatch.setattr(native, "core", None)
    assert read == [table_import._time(cell) for cell in cells]


def _id(index):
    return f"9902{index+601:012d}"


def _cents(n):
    return f"{n // 100}.{n % 100:02d}"


C31 = ("交易卡号 交易账号 交易方户名 交易方证件号码 交易时间 交易金额 交易余额 收付标志 交易对手账卡号 现金标志 对手户名 "
       "对手身份证号 对手开户银行 摘要说明 交易币种 交易网点名称 交易发生地 交易是否成功 传票号 IP地址 MAC地址 对手交易余额 "
       "交易流水号 日志号 凭证种类 凭证号 交易柜员号 备注 商户名称 交易类型 查询反馈结果原因").split()
C37 = ("姓名(查询条件) 证件号码(查询条件) 查询账号 查询卡号 交易类型 借贷标志 币种 交易金额 交易余额 交易时间 交易流水号 交易对方名称 "
       "交易对方账号 交易对方卡号 交易对方证件号码 交易对手余额 交易对方账号开户行 交易摘要 交易网点名称 交易网点代码 日志号 传票号 "
       "凭证种类 凭证号 终端号 交易是否成功 交易发生地 商户名称 商户号 IP地址 MAC地址 交易柜员号 备注 本方账号 本方卡号").split() + ["Unnamed: 35", "Unnamed: 36"]
D = ["2026年3月2日10:00:00", "2040年9月3日21:42:19", "2040-9-112:05", "2040-09-21 08:12:07", "2040-10-30"]


def _day_layout(head, dates=D):
    book, other = _id(101), _id(315)
    body = [",".join(head)]
    end = 72007
    for i, at in enumerate(dates):
        end -= 1080 + i
        given = dict.fromkeys(["交易账号", "本方账号", "查询账号"], book)
        given.update(dict.fromkeys(["交易对方账号", "交易对手账卡号"], other))
        given.update(dict.fromkeys(["币种", "交易币种"], "CNY"))
        given.update(dict.fromkeys(["收付标志", "借贷标志"], "出"))
        given.update({"交易时间": at, "交易金额": _cents(1080 + i), "交易余额": _cents(end),
                      "交易流水号": f"SYN-DAY-{i}", "交易是否成功": "1", "查询反馈结果原因": "成功"})
        body.append(",".join(given.get(k, "") for k in head))
    return f"SYN-layout-{len(head)}.csv", ("\n".join(body) + "\n").encode("utf-8-sig")


@pytest.mark.parametrize("head", [C31, C37], ids=["31", "37"])
def test_fixed_layout_dates(client, make_case, database, head, monkeypatch):
    case = make_case("SYN day boundary")
    hits = set()
    if native.core is not None:
        calendar = native.core.statement_calendar

        def observe(raw):
            answer = calendar(raw)
            if answer is not None:
                hits.add(raw)
            return answer

        monkeypatch.setattr(native.core, "statement_calendar", observe)
    receipt = register(client, case, _day_layout(head))
    if native.core is not None:
        assert set(D[:2]) <= hits
    expected = [("2026-03-02 10:00:00", "10.80"), ("2040-09-03 21:42:19", "10.81"),
                ("2040-09-21 08:12:07", "10.83"), ("2040-10-30 00:00:00", "10.84")]

    def booked():
        return [(str(r["trade_time"]), str(r["amount"])) for r in db.q_raw(
            "select trade_time,amount from flows where case_id=? order by trade_no", [case])]

    assert booked() == expected
    assert receipt["rows"][4]["disposition"] == "unresolved"
    assert not receipt["rows"][4].get("flow_id")
    assert counted(client, case) == (4, "43.28")
    [row] = db.q_raw("select readings_json from import_sources where case_id=? and source_id=?",
                     [case, receipt["source_id"]])
    assert json.loads(row["readings_json"])["cell_reading"] == "cell-reading-62d3-v8"
    cold_reopen(database)
    assert booked() == expected


@pytest.mark.parametrize("at", D[:3])
def test_saved_preview_cannot_commit_a_different_day(client, make_case, at):
    case = make_case("SYN old ready")
    name, body = _day_layout(C31, [at, *D[-2:]])
    view = _preview(client, case, body, name)
    [session] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    saved = json.loads(session["request_json"])["_readings"]
    _saved_readings(view, {**saved, "cell_reading": 7})
    job = _commit(client, case, view)
    assert (job["stage"], job["error_code"]) == ("error", "cell_reading_repreview")
    assert not db.q_raw("select 1 from flows where case_id=?", [case])


@pytest.mark.parametrize("ambiguous", [False, True])
def test_a_previous_registration_keeps_the_old_day_until_a_reversible_change(
        client, make_case, database, monkeypatch, ambiguous):
    case = make_case("SYN earlier registration")
    at = D[2] if ambiguous else D[0]
    # Register through the saved reader, including the original receipt.
    with monkeypatch.context() as old:
        old.setattr(table_import, "CELL_READING_VERSION", 7)
        old.setitem(imports._READING_GATES, "cell_reading", (7, "cell_reading_repreview"))
        old.setattr(upgrade_reread, "REREAD_GENERATION", 51)
        receipt = register(client, case, _day_layout(C37, [at, *D[-2:]]))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    before = facts(database, case)

    def day():
        [entry] = db.q_raw("select trade_time from flows where case_id=? and amount=10.80", [case])
        return entry["trade_time"]

    previous = datetime(2040, 9, 11, 2, 5) if ambiguous else datetime(2026, 3, 21)
    assert day() == previous
    assert counted(client, case) == (3, "32.43")
    [row] = db.q_raw("select readings_json from import_sources where case_id=? and source_id=?",
                     [case, receipt["source_id"]])
    assert json.loads(row["readings_json"])["cell_reading"] == "cell-reading-v7"
    cold_reopen(database)
    assert day() == previous
    upgrade_reread.run_pending()
    current = status(client, case)
    if ambiguous:
        assert current["state"] == "review"
        assert [r["reason"] for r in current["needs_review"]] == ["reread_loses_payments"]
    else:
        assert current["state"] == "current" and current["revert_available"]
        assert current["summary"]["changed"] == 1
        assert day() == datetime(2026, 3, 2, 10)
        assert counted(client, case) == (3, "32.43")
        assert revert_current(client, case).status_code == 200
    cold_reopen(database)
    assert day() == previous
    assert facts(database, case) == before


@pytest.mark.parametrize("head", [C31, C37], ids=["31", "37"])
def test_calendar_in_a_member_and_in_a_restored_case(client, make_case, database, head):
    import io
    import zipfile
    from test_cases import import_package
    from test_cross_source_support import withdraw

    case = make_case("SYN archived calendar")
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(*_day_layout(head))
    receipt = register(client, case, ("SYN-book.zip", payload.getvalue()))

    def evidence(target):
        account_identity.ensure_all()
        assert account_identity.wait_idle(60)
        return db.q_raw("""select r.source_row, r.disposition, f.trade_time, cast(f.amount as varchar) amount,
                    f.currency, f.trade_no, json_extract_string(s.readings_json,'$.cell_reading') reading,
                    json_extract_string(r.details_json, '$.source_time_evidence') raw_time
                from import_records r join import_sources s using(case_id,source_id)
                left join flow_sources l on r.source_id=l.source_id and r.case_id=l.case_id and r.record_no=l.source_row
                left join flows f on f.case_id=l.case_id and l.flow_id=f.id where r.case_id=? order by r.source_row""",
                        [target])

    journal = evidence(case)
    assert [r["source_row"] for r in journal] == [2, 3, 4, 5, 6]
    assert [r["trade_time"] for r in journal] == [datetime(2026, 3, 2, 10), datetime(2040, 9, 3, 21, 42, 19),
                                                  None, datetime(2040, 9, 21, 8, 12, 7), datetime(2040, 10, 30)]
    assert [r["amount"] for r in journal] == ["10.80", "10.81", None, "10.83", "10.84"]
    assert all(r["reading"] == "cell-reading-62d3-v8" for r in journal)
    assert journal[2]["disposition"] == "unresolved"
    for i in (0, 1, 3, 4):
        assert journal[i]["currency"] == "CNY" and journal[i]["trade_no"] == f"SYN-DAY-{i}"
        assert D[i] in journal[i]["raw_time"]
    package = client.get(f"/api/cases/{case}/export").raise_for_status().content
    restored = import_package(client, package).raise_for_status().json()["case_id"]
    assert withdraw(client, case, receipt) == 200
    cold_reopen(database)
    assert not db.q_raw("select 1 from flows where case_id=?", [case])
    assert evidence(restored) == journal
    assert counted(client, restored) == (4, "43.28")


def test_strict_reversal_uses_each_written_day_in_all_carriers(client, make_case):
    from test_review_direction_fixes import _raw_flows, _strict_carriers
    from test_table_cancellations import round_trip

    rows = round_trip()
    for row, clock in zip(rows, ("08:03:05", "10:15:03", "11:24:01")):
        row["交易时间"] = f"2040年9月3日{clock}"
    for carrier, case, _ in _strict_carriers(client, make_case, "SYN calendar reversal", rows):
        assert _raw_flows(client, case) == [("SYN-OWN", "SYN-COUNTER", "1.00")], carrier
        records = db.q_raw("""select source_row, disposition, reason_code,
                    json_extract_string(details_json,'$.cancellation_time') moment,
                    json_extract_string(details_json,'$.cancellation_role') role_name,
                    json_extract_string(details_json,'$.reversal_role') reversal_role,
                    json_extract_string(details_json,'$.reversal_pair_row') partner,
                    json_extract_string(details_json,'$.source_time_evidence') raw_time
                from import_records where case_id=? order by source_row""", [case])
        # Both registrations carry the same two physical links, with the
        # carrier's own receipt. A CSV does a trial pairing without writing
        # the archive's cancellation fields (resolve_strict, record=False).
        assert [(r["partner"], r["reversal_role"]) for r in records[1:]] == [
            ("4", "reversed"), ("3", "reversal")], carrier
        if carrier == "csv":
            assert [(r["source_row"], r["disposition"]) for r in records] == [
                (2, "imported"), (3, "non_transaction"), (4, "non_transaction")]
            assert {r["reason_code"] for r in records[1:]} == {"reversal_pair"}
            assert all(rows[i]["交易时间"] in records[i]["raw_time"] for i in (1, 2))
            continue
        assert [(r["source_row"], r["disposition"]) for r in records] == [
            (2, "imported"), (3, "cancelled"), (4, "cancelled")], carrier
        assert [r["moment"] for r in records[1:]] == [
            "2040-09-03 10:15:03.000000", "2040-09-03 11:24:01.000000"], carrier
        assert {r["reason_code"] for r in records[1:]} == {"matched_cancellation"}
        assert [r["role_name"] for r in records[1:]] == ["original", "cancellation"]
