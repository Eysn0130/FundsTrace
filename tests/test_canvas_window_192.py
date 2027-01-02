"""Which actual payments a wall-clock question proves, using synthetic printed rows."""
from datetime import datetime
from decimal import Decimal
import re

import pytest

from app.services import case_database
from test_agent_file_ways import export
from test_answers_unknown_clock import snap  # noqa: F401
from test_canvas_complement_192 import reply, workbook
from test_canvas_confirmed import reopen
from test_canvas_query import desktop  # noqa: F401
from test_canvas_scope_182 import IN, OUT, owner, task
from test_cross_source_support import register
from test_table_structure_reading import lines


def test_guarded_overnight_keeps_the_offset_payments_and_marks_the_open_days(snap):
    sql = 'select flow_no,"time",payee_name,amount from ledger_rows where hour("time")>=22 or hour("time")<1 order by "time"'
    result = case_database.query(snap, sql, days_alone=True, guard_totals=True)
    assert [r[-1] for r in result.rows] == [Decimal("5.00"), Decimal("6.00")]
    assert "时刻精度不足" in result.text
    grouped = case_database.query(snap, 'select count(*),sum(amount) from ledger_rows where hour("time")=0', guard_totals=True)
    assert grouped.rows == ((2, Decimal("11.00")),)
    assert "时刻精度不足" in grouped.text
    with pytest.raises(case_database.QueryError, match="时刻精度") as refusal:
        case_database.query(snap, 'select flow_no from ledger_rows where hour("time")=0')
    assert refusal.value.code == "time_precision"


DAY, NEXT = "2025-08-31", "2025-09-01"
OWN, PEER = "6210000000000001", "6230000000000002"
# Independent minutes from the printed transaction cells. Every item appears
# on both sides, with a different serial and amount for each physical line.
SCALARS = {1: DAY + " 00:00:00", 2: DAY, 3: DAY + "T00:00:00+08:00", 7: DAY + " 10:25:07",
           10: DAY + " 10:59:59.999999", 11: DAY + " 11:00:00", 12: NEXT + " 00:20:03"}
PRINTED = {4: "93005000", 5: "上午10时", 6: "上午11时", 8: "00时", 9: "23时"}
BOUNDS = {1: (0, 1439), 2: (0, 1439), 3: (0, 0), 4: (0, 1439), 5: (600, 659), 6: (660, 719),
          7: (625, 625), 8: (0, 59), 9: (1380, 1439), 10: (659, 659), 11: (660, 660), 12: (1460, 1460)}


@pytest.fixture
def payments(client, database, make_case):
    case = make_case("Synthetic printed deposits and debits")
    originals, expected = {}, {}
    for name, columns, clocks in (("scalars.csv", ["交易时间"], SCALARS), ("prints.csv", ["日期", "时间"], PRINTED)):
        data = [[*columns, "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号"]]
        for n, value in clocks.items():
            for shift, way in ((0, "出"), (100, "入")):
                amount, serial = f"{shift + n}.01", f"SYN-W{shift + n:03}"
                data.append([*([value] if name == "scalars.csv" else [DAY, value]), OWN, PEER, way, amount, "CNY", serial])
                expected[shift + n] = serial, "CNY", Decimal(amount), f"{name} 第 {len(data)} 行"
        blob = lines(*data)
        book = register(client, case, (name, blob))
        assert [r["disposition"] for r in book["rows"].values()] == ["imported"] * (len(data) - 1)
        originals[book["source_id"]] = blob
    reopen(database, case)
    try:
        yield case, expected
        for source, original in originals.items():
            assert client.get(f"/api/v1/cases/{case}/sources/{source}/file").raise_for_status().content == original
    finally:
        case_database.release(case)


def stamp(minute, last=False):
    return f"{DAY if minute < 1440 else NEXT} {minute // 60 % 24:02}:{minute % 60:02}" + (":59.999999" if last else "")


def test_individual_filters_across_both_ledgers(client, payments):
    case, expected = payments
    snapshot = case_database.snapshot(case)
    url = f"/api/v1/cases/{case}/flows"
    all_rows = client.get(url).raise_for_status().json()["items"]
    assert sorted(Decimal(r["amount"]) for r in all_rows) == sorted(row[2] for row in expected.values())
    serials = {int(r["id"]): r["trade_no"] for r in all_rows}
    records = case_database.query(snapshot, "select flow_no,source_time,time_precision from source_records").rows
    assert len(records) == len(expected)
    for flow, source_time, precision in records:
        n = int(serials[flow][-3:]) % 100
        assert precision == {1: "date_or_midnight", 2: "date", 4: "date", 10: "fraction"}.get(
            n, "hour" if n in PRINTED else "second")
        assert (source_time is None) == (n in PRINTED)
    with pytest.raises(case_database.QueryError, match="时刻精度"):
        case_database.query(snapshot, "select count(*) from source_records where hour(source_time)=0")
    proven = case_database.query(snapshot, """select flow_no from source_records where
        time_precision in ('second','hour') and hour(source_time)=0""").rows
    assert sorted(serials[row[0]] for row in proven) == [expected[n][0] for n in (3, 8, 12, 103, 108, 112)]
    for key, (serial, _, amount, _) in expected.items():
        low, high = BOUNDS[key % 100]
        for first, last in [(low, high), (high + 1, high + 60)] + ([(low + 1, high)] if low < high else []):
            start, end = stamp(first), stamp(last, True)
            cut = client.get(url, params={"min_amount": str(amount), "max_amount": str(amount),
                                          "time_from": start, "time_to": end})
            sql = f"""select trade_no,amount from ledger_rows where amount={amount} and "time" between '{start}' and '{end}'"""
            if low < first <= high:
                assert cut.status_code == 422, (serial, start, end, cut.text)
                with pytest.raises(case_database.QueryError, match="时刻精度"):
                    case_database.query(snapshot, sql)
            else:
                page = cut.raise_for_status().json()
                wanted = [(serial, amount)] if first == low else []
                assert [(r["trade_no"], Decimal(r["amount"])) for r in page["items"]] == wanted
                assert page["amount_totals"] == ([{"currency": "CNY", "amount": str(amount)}] if wanted else [])
                assert list(case_database.query(snapshot, sql).rows) == wanted
    offset = client.get(url, params={"time_from": DAY + "T00:00:00+08:00", "time_to": DAY + "T00:59:59+08:00"})
    assert sorted(r["trade_no"] for r in offset.raise_for_status().json()["items"]) == ["SYN-W003", "SYN-W103"]


def test_question_and_reopened_file_keep_each_side(client, desktop, payments, tmp_path):
    case, expected = payments
    for shift, word, direction in ((0, "付款", OUT), (100, "收款", IN)):
        for first, last in ((600, 659), (620, 625), (660, 719), (0, 59), (1380, 1499), (720, 779), (0, 1439)):
            start, stop = stamp(first)[11:], stamp(last)[11:]
            span = start + "到" + ("次日" if last >= 1440 else "") + stop
            question = f"8月31日{span}的本方{word}"
            args = {**direction, "when": "8月31日", "clock_from": start, "clock_to": stop, "order": "时间从早到晚", "limit": 20}
            selected = [expected[n + shift] for n, (lo, hi) in BOUNDS.items() if first <= lo and hi <= last]
            open_ = [expected[n + shift] for n, (lo, hi) in BOUNDS.items() if first <= hi and lo <= last and
                     not (first <= lo and hi <= last)]
            beside = f"另有 {len(open_)} 笔 CNY {sum(r[2] for r in open_):,.2f} 原件没有写明时刻"
            raw, answer = reply(desktop, owner(client, case), question + "逐笔列出，有几笔？", args)
            for text in (raw, answer):
                assert sorted(re.findall(r"SYN-W\d+", text)) == sorted(r[0] for r in selected), (question, text)
                if selected:
                    assert f"共 {len(selected)} 笔，合计 CNY {sum(r[2] for r in selected):,.2f}" in text, text
                else:
                    assert "没有查到" in text
                assert (beside in text if open_ else "原件没有写明时刻" not in text), text
            asked = "把" + question + "逐笔导出到 result.xlsx"
            with task(desktop, owner(client, case)) as key:
                result = export(desktop, key, asked, conditions=args, each=True)
            if not selected:
                assert result["empty"] and "rows" not in result
                continue
            assert result["count"] == result["payment_count"] == len(selected)
            assert sorted((r[8], r[5], Decimal(r[6]), r[9]) for r in result["rows"]) == sorted(selected)
            assert sum(Decimal(r[-1]) for r in result["sums"]) == sum(r[2] for r in selected)
            disk, notes, _ = workbook(tmp_path, desktop, owner(client, case), asked, args)
            assert sorted(r[:4] for r in disk) == sorted(selected)
            assert (beside in notes if open_ else "原件没有写明时刻" not in notes), notes
            for serial, _, _, _, value, fmt in disk:
                n = int(serial[-3:]) % 100
                shown = value.strftime("%Y-%m-%d %H:%M:%S" if "hh" in fmt else "%Y-%m-%d") if isinstance(value, datetime) else value
                assert shown == (DAY if n in PRINTED else SCALARS[n].replace("T", " ").removesuffix("+08:00"))


def test_free_details_use_the_asked_clock_even_if_the_query_did_not(payments, client, desktop):
    case, expected = payments
    for shift, word in ((0, "付款"), (100, "收款")):
        for start, end, kept, uncertain in (
            ("10:00", "10:59", [5, 7, 10], [1, 2, 4]),
            ("10:20", "10:25", [7], [1, 2, 4, 5]),
            ("00:00", "00:59", [3, 8, 12], [1, 2, 4]),
        ):
            question = f"每天{start}到{end}的本方{word}有几笔？"
            raw, answer = reply(desktop, owner(client, case), question,
                                {"sql": "select flow_no from ledger_rows order by flow_no"}, "query")
            assert "共 24 行" in raw
            assert sorted(re.findall(r"SYN-W\d+", answer)) == sorted(expected[shift + n][0] for n in kept), answer
            assert f"共 {len(kept)} 笔，合计 CNY {sum(expected[shift + n][2] for n in kept):,.2f}" in answer
            assert f"另有 {len(uncertain)} 笔 CNY {sum(expected[shift + n][2] for n in uncertain):,.2f} 原件没有写明时刻" in answer


def test_time_predicates_and_no_certain_match_remain_answerable(payments, client, desktop):
    case, _ = payments
    for way, word, shift in (("出", "付款", 0), ("入", "收款", 100)):
        sql = f"""select flow_no,trade_no,amount from ledger_rows where way='{way}'
            and "time">='2025-08-31 10:00' and "time"<'2025-08-31 11:00' order by flow_no"""
        name = f"8月31日10:00到10:59的本方{word}有几笔？"
        raw, answer = reply(desktop, owner(client, case), name, {"sql": sql}, "query")
        for text in (raw, answer):
            assert sorted(re.findall(r"SYN-W\d+", text)) == [f"SYN-W{shift + n:03}" for n in (5, 7, 10)], text
        none = f"每天12:00到12:59的本方{word}有几笔？"
        raw, answer = reply(desktop, owner(client, case), none, {"sql": f"""select flow_no from ledger_rows
            where way='{way}' and hour("time")=12"""}, "query")
        assert "时刻精度" in raw and "共 0 行" not in raw
        assert "没有查到符合条件" in answer and "SYN-W" not in answer, answer
        assert f"另有 3 笔 CNY {3 * shift + 7}.03 原件没有写明时刻" in answer, answer


def test_excluding_one_print_changes_only_its_own_window(payments, client, desktop, tmp_path):
    case, expected = payments
    for shift, word, direction in ((0, "付款", OUT), (100, "收款", IN)):
        phrase = f"每天10:00到10:59的本方{word}"
        omit = "，不包括交易流水号为 " + expected[shift + 5][0] + " 的交易"
        question = phrase + "有几笔" + omit + "？"
        conditions = {**direction, "clock_from": "10:00", "clock_to": "10:59"}
        wanted = [expected[shift + n] for n in (7, 10)]
        for name, args in (("summary", conditions), ("query", {"sql": "select flow_no from ledger_rows"})):
            raw, answer = reply(desktop, owner(client, case), question, args, name)
            if name == "query":
                assert "case_db_summary" in raw
            for text in ([answer] if name == "query" else [raw, answer]):
                assert sorted(re.findall(r"SYN-W\d+", text)) == [r[0] for r in wanted], text
                assert f"共 2 笔，合计 CNY {2 * shift + 17}.02" in text
                assert f"另有 3 笔 CNY {3 * shift + 7}.03 原件没有写明时刻" in text
        asked = "把" + phrase + "逐笔导出到 result.xlsx" + omit
        disk, notes, _ = workbook(tmp_path, desktop, owner(client, case), asked, conditions)
        assert sorted(r[:4] for r in disk) == wanted
        assert f"另有 3 笔 CNY {3 * shift + 7}.03 原件没有写明时刻" in notes


def test_checked_clock_formats_cannot_shorten_or_lose_the_print(payments):
    case, expected = payments
    snapshot = case_database.snapshot(case)
    for key in (5, 105):
        sql = f"""select trade_no from ledger_rows where amount={expected[key][2]}
            and strftime("time",'%H:%M') between '10:00' and '10:59'"""
        assert case_database.query(snapshot, sql).rows == ((expected[key][0],),)
        assert not case_database.query(snapshot, sql.replace("10:", "11:")).rows
        with pytest.raises(case_database.QueryError, match="时刻精度"):
            case_database.query(snapshot, sql.replace("10:00", "10:20"))
    complete = case_database.query(snapshot, 'select trade_no from ledger_rows where hour("time") between 0 and 23')
    assert sorted(r[0] for r in complete.rows) == sorted(r[0] for r in expected.values())


def test_an_open_clock_in_one_partition_cannot_erase_a_proved_clock_in_another(snap):
    shown = case_database.query(snap, """select amount,
        min("time") over (partition by "time"::date) first_stamp,
        max("time") over (partition by "time"::date) last_stamp
        from ledger_rows where utc_time is null""", days_alone=True)
    assert shown.text.splitlines()[1:-1] == [
        "1.00 | 2026-01-04 | 2026-01-04",
        "2.00 | 2026-01-04 | 2026-01-04",
        "3.00 | 2026-01-04 | 2026-01-04",
        "4.00 | 2026-01-05 09:00:00 | 2026-01-05 09:00:00",
    ]
    assert shown.rows[-1][1:] == (datetime(2026, 1, 5, 9),) * 2
