"""Synthetic v30 intervals through the case summary and the checked case SQL reader."""
import datetime as dt
from decimal import Decimal

import pytest

from app.services import case_database
from test_cross_source_support import cold_reopen, register
from test_table_structure_reading import lines


DAY = "2025-08-31"
HEADER = ["日期", "时间", "本方账号", "对方账号", "收付标志", "交易金额"]
OWN, PEER = "6200000000000001", "6200000000000002"
HOUR = [DAY, "上午10时", OWN, PEER, "出", "12.34"]


def stats(client, cid):
    return client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()


@pytest.fixture
def four(client, database, make_case):
    cid = make_case("SYN four hours")
    raw = lines(HEADER, HOUR, HOUR, HOUR, HOUR)
    book = register(client, cid, ("four.csv", raw))
    assert [r["disposition"] for r in book["rows"].values()] == ["imported"] * 4
    cold_reopen(database)
    yield cid
    case_database.release(cid)


def test_case_extremes_have_a_day_but_no_first_or_last_instant(client, four):
    summary = stats(client, four)
    assert (summary["flows"], summary["amount_totals"]) == (4, [{"currency": "CNY", "amount": "49.36"}])
    assert (summary["tmin"], summary["tmax"], summary["time_basis"]) == (DAY, DAY, "unqualified")


def test_four_prints_belong_to_the_ten_bucket(four):
    snap = case_database.snapshot(four)
    sql = """select date_trunc('hour',"time") h,count(*) n,sum(amount) total from ledger_rows group by 1"""
    assert case_database.query(snap, sql, days_alone=True).rows == (
        (dt.datetime(2025, 8, 31, 10), 4, Decimal("49.36")),)
    checked = case_database.query(snap, sql, days_alone=True, guard_totals=True)
    assert checked.text.splitlines()[1] == "2025-08-31 10:00:00 | 4 | 49.36"


def test_a_partial_cut_cannot_return_a_zero(four):
    snap = case_database.snapshot(four)
    with pytest.raises(case_database.QueryError, match="时刻精度") as refusal:
        case_database.query(snap, """select count(*) from ledger_rows where "time">='2025-08-31 10:15'
                                     and "time"<'2025-08-31 10:30'""")
    assert refusal.value.code == "time_precision"


def query(snap, sql):
    return case_database.query(snap, sql, days_alone=True).rows


def refused(snap, sql):
    with pytest.raises(case_database.QueryError, match="时刻精度") as exc:
        query(snap, sql)
    assert exc.value.code == "time_precision", sql


def test_checked_selection_preserves_all_four_rows_and_their_actual_precision(client, four):
    from test_case_database_drill import _case_tools, _lines

    snap = case_database.snapshot(four)
    start = dt.datetime(2025, 8, 31, 10)
    assert query(snap, 'select "time",amount from ledger_rows') == ((None, Decimal("12.34")),) * 4
    assert query(snap, 'select count(*) from ledger_rows where "time" is null') == ((4,),)
    listed = case_database.query(snap, "select * from ledger_rows order by flow_no")
    assert listed.columns == tuple(case_database.DESCRIPTIONS["ledger_rows"][1])
    assert len(listed.rows) == 4 and all(row[listed.columns.index("time")] is None for row in listed.rows)
    assert query(snap, "select source_time,time_precision from source_records") == ((None, "hour"),) * 4
    assert query(snap, "select first_time,last_time,records from accounts") == ((None, None, 4),)
    assert query(snap, "select hour(first_time), hour(last_time) from accounts") == ((10, 10),)
    assert query(snap, "select hour(source_time),count(*) from source_records group by 1") == ((10, 4),)
    assert query(snap, 'select "time"::date,count(*) from ledger_rows group by 1') == ((start.date(), 4),)
    assert query(snap, 'select extract(hour from l."time"), count(*) from ledger_rows l group by 1') == ((10, 4),)

    whole = """select flow_no from ledger_rows where "time">='2025-08-31 10:00' and "time"<'2025-08-31 11:00'"""
    limited = whole.replace("10:00", "10:45")
    assert len(query(snap, whole)) == 4
    assert query(snap, """select sum(amount) filter (where "time"::time>=time '10:00' and "time"::time<time '11:00')
                          from ledger_rows""") == ((Decimal("49.36"),),)
    assert query(snap, """select count(*) filter (where amount<10 and "time"<'2025-08-31 10:30')
                          from ledger_rows""") == ((0,),)
    assert not query(snap, whole.replace("10:00", "00:00").replace("11:00", "01:00"))
    assert not query(snap, limited + " and amount < 10")
    assert not query(snap, limited + " and own_account='SYN-ABSENT'")
    tools = _case_tools(client, four)
    text, receipt = tools["case_db_summary"].run({"sql": whole, "by": "currency"})
    assert _lines(text)[0].split(" | ")[1:6] == ["CNY", "4", "49.36", "4", "49.36"]
    assert receipt["numbers"]["listed"] == 1
    for name, args in [("case_db_query", {"sql": limited}), ("case_db_summary", {"sql": limited, "by": "currency"})]:
        text, receipt = tools[name].run(args)
        assert "时刻精度" in text and receipt["numbers"] == {"refused": 1} and not receipt["cited"]


def test_ambiguous_group_or_comparison_is_not_evidence_of_an_empty_selection(four):
    snap = case_database.snapshot(four)
    for sql in (
        """select date_trunc('minute',"time"),count(*) from ledger_rows group by 1""",
        """select minute("time"),count(*) from ledger_rows group by 1""",
        """select strftime("time",'%H:%M'),sum(amount) from ledger_rows group by 1""",
        """select min("time"),max("time") from ledger_rows""",
        """select count(*) from ledger_rows where "time"='2025-08-31 10:00:00'""",
        """select count(*) from ledger_rows where "time"<>'2025-08-31 10:25:00'""",
        """select count(*) from ledger_rows where timestamp '2025-08-31 10:45:12.123456' < "time" """,
        """select count(*) from ledger_rows where "time"::time >= time '10:30'""",
        """select flow_no from ledger_rows where "time" between '2025-08-31 10:15' and '2025-08-31 10:45'""",
        """select flow_no from ledger_rows order by "time",flow_no limit 1""",
        """select sum(amount) filter(where "time"<'2025-08-31 10:32') from ledger_rows""",
        """select count(*) from source_records where source_time >= '2025-08-31 10:30'""",
        """select account from accounts where last_time < '2025-08-31 10:30'""",
        """with a as (select "time" as t from ledger_rows) select second(t) from a""",
        """select a.flow_no from ledger_rows a join ledger_rows b on a."time" < b."time" """,
    ):
        refused(snap, sql)


def test_account_summaries_do_not_identify_the_day_marker_as_an_instant(client, four):
    from test_account_registry import listing, profile

    rows = listing(client, four, with_activity=True)["items"]
    assert {row["account"] for row in rows} == {OWN, PEER}
    for row in [*rows, profile(client, four, OWN)]:
        assert (row["cnt"], row["time_basis"], row["tmin"], row["tmax"]) == (4, "unqualified", DAY, DAY)


def test_mixed_clocks_are_kept_in_scope_and_in_their_own_domains(client, make_case, database):
    cid = make_case("SYN multiple clocks")
    base = f"/api/v1/cases/{cid}"
    packet = lines(HEADER, HOUR, *([DAY, time, OWN, PEER, "出", amount] for time, amount in [
        ("00:00:00", "1.00"), ("10:15", "2.00"), ("10:15:00", "3.00"), ("10:15:00.000001", "4.00"),
        ("10:59:59.999999", "5.00"), ("11:00:00", "6.00")]))
    book = register(client, cid, ("mixed.csv", packet))
    try:
        zoned = lines(["交易时间", *HEADER[2:]], [DAY + "T00:00:00+08:00", OWN, PEER, "出", "7.00"])
        register(client, cid, ("offset.csv", zoned))
        cold_reopen(database)
        summary = stats(client, cid)
        assert (summary["flows"], summary["time_basis"], summary["tmin"], summary["tmax"]) == (8, "mixed", None, None)
        assert summary["amount_totals"] == [{"currency": "CNY", "amount": "40.34"}]
        flows = client.get(base + "/flows").raise_for_status().json()["items"]
        assert {item["amount"] for item in flows if item["written_midnights"]} == {"1.00"}
        snap = case_database.snapshot(cid)
        shown = case_database.query(snap, """select amount,"time" from ledger_rows
            where amount in (1,12.34) order by amount""", days_alone=True)
        assert shown.text.splitlines()[1:-1] == ["1.00 | 2025-08-31 00:00:00", "12.34 | ∅"]
        assert query(snap, f"""select time_precision from source_records where source_id='{book["source_id"]}' order by src_row""") == (
            ("hour",), ("date_or_midnight",), ("minute",), ("second",), ("fraction",), ("fraction",), ("second",))
        assert query(snap, """select amount,"time" from ledger_rows where utc_time is not null""") == (
            (Decimal("7.00"), dt.datetime(2025, 8, 31)),)
        assert query(snap, """select utc_time from ledger_rows where utc_time is not null""") == (
            (dt.datetime(2025, 8, 30, 16),),)
        # Only 7.00 has a proved offset at midnight. The raw 1.00 row
        # remains in the daily amount but cannot enter any exact bucket.
        def guarded(sql):
            refused(snap, sql)
            partial = case_database.query(snap, sql, days_alone=True, guard_totals=True)
            assert "时刻精度不足" in partial.text
            return partial.rows

        refused(snap, """select hour("time"),count(*),sum(amount) from ledger_rows group by 1 order by 1""")
        grouped = query(snap, """select hour("time"),count(*),sum(amount) from ledger_rows
                                 where amount<>1 group by 1 order by 1""")
        assert grouped == ((0, 1, Decimal("7.00")), (10, 5, Decimal("26.34")), (11, 1, Decimal("6.00")))
        assert sum(n for _, n, _ in grouped) == 7
        assert sum(amount for _, _, amount in grouped) + Decimal("1.00") == Decimal("40.34")
        assert guarded("""select count(*),sum(amount) from ledger_rows where hour("time")=0""") == (
            (1, Decimal("7.00")),)
        assert guarded("""select count(*),sum(amount) from ledger_rows where hour("time")=10""") == (
            (5, Decimal("26.34")),)
        assert guarded("""select count(*),sum(amount) from ledger_rows where hour("time")=11""") == (
            (1, Decimal("6.00")),)
        assert guarded("""select amount from ledger_rows where amount<10 and "time" > '2025-08-31 10:15:00'
                          and "time"<='2025-08-31 10:15:00.000001'""") == ((Decimal("4.00"),),)
        assert query(snap, """select minute("time"),sum(amount) from ledger_rows where amount=4 group by 1""") == (
            (15, Decimal("4.00")),)
        assert guarded("""select sum(amount) from ledger_rows where "time" < '2025-08-31 10:00'""") == (
            (Decimal("7.00"),),)
        assert client.get(base + f"/sources/{book['source_id']}/file").raise_for_status().content == packet
    finally:
        case_database.release(cid)


def test_opaque_clock_and_separate_posting_column_never_lend_an_hour(client, make_case, database, monkeypatch):
    cid = make_case("SYN late posting")
    day = dt.date(2025, 8, 31)
    own_day = [DAY + " 23时", "2025-09-01 03:48:12", OWN, PEER, "出", "2.02"]
    register(client, cid, ("late.csv", lines(["交易时间", "记账时间", *HEADER[2:]], own_day)))
    register(client, cid, ("unknown.csv", lines(HEADER, [DAY, "93005000", OWN, PEER, "出", "4.44"])))
    cold_reopen(database)
    monkeypatch.setattr(case_database, "LARGE", 0)  # exercise the lazy clock path on two rows
    try:
        snap = case_database.snapshot(cid)
        assert snap.store == "file" and snap.unread
        assert query(snap, """select "time"::date,count(*),sum(amount) from ledger_rows group by 1""") == (
            (day, 2, Decimal("6.46")),)
        assert query(snap, """select hour("time"),sum(amount) from ledger_rows where amount=2.02 group by 1""") == (
            (23, Decimal("2.02")),)
        assert not query(snap, """select flow_no from ledger_rows where "time">='2025-09-01'""")
        assert query(snap, """select sum(amount) from ledger_rows where amount=2.02 and
            "time">='2025-08-31 23:00' and "time" < '2025-09-01'""") == ((Decimal("2.02"),),)
        refused(snap, """select hour("time"),sum(amount) from ledger_rows group by 1""")
        refused(snap, """select count(*) from ledger_rows where "time">='2025-08-31 09:30'""")
        assert query(snap, "select source_time,time_precision from source_records order by time_precision") == (
            (None, "date"), (None, "hour"))
        assert not snap.unread
        assert (summary := stats(client, cid))["tmin"] == summary["tmax"] == DAY
    finally:
        case_database.release(cid)


def test_standing_prints_keep_only_their_own_evidence_after_withdrawal(client, make_case, database):
    from app.services.decisions import investigate
    from test_case_database_drill import _case_tools
    from test_table_currency_region_lifecycle import receipt

    cid, other = make_case("SYN hour supports"), make_case("SYN another book")
    base = f"/api/v1/cases/{cid}"
    raw = lines(HEADER, HOUR)
    first, second = [register(client, cid, (name, raw)) for name in ("a.csv", "b.csv")]
    original = receipt(client, cid, second["source_id"])
    assert original["readings"]["table_structure"] == "table-structure-reading-v35"
    before = register(client, cid, ("before.csv", lines(HEADER, [DAY, "09:59:59.999999", OWN, PEER, "出", "0.01"])))
    register(client, other, ("other.csv", lines(HEADER, [DAY, "10:30:00.000001", OWN, PEER, "出", "1.23"])))
    cold_reopen(database)

    def withdraw(book):
        client.delete(base + f"/sources/{book['source_id']}/operation",
                      params={"expected_batch_id": book["batch_id"]}).raise_for_status()
        cold_reopen(database)

    sql = """select count(*),sum(amount) from ledger_rows where "time" >= '2025-08-31 10:30'
             and "time" < '2025-08-31 10:45'"""
    try:
        snap = case_database.snapshot(cid)
        value = stats(client, cid)
        assert (value["tmin"], value["tmax"], value["amount_total"]) == (DAY + " 09:59:59.999999", DAY, "12.35")
        assert value["analysis_revision"] == snap.revision
        assert query(snap, "select count(*) from source_records where time_precision='hour'") == ((2,),)
        refused(snap, sql)
        tools = _case_tools(client, cid)
        assert query(case_database.snapshot(other), sql) == ((1, Decimal("1.23")),)
        withdraw(first)
        with pytest.raises(investigate.ReviewToolFailure, match="stale"):
            tools["case_db_query"].run({"sql": sql})
        remaining = case_database.snapshot(cid)
        assert snap.closed and remaining.revision != snap.revision
        with pytest.raises(case_database.QueryError) as stale:
            query(snap, sql)
        assert stale.value.code == "snapshot_closed"
        refused(remaining, sql)
        assert query(remaining, "select source_id from source_records where time_precision='hour'") == (
            (second["source_id"],),)
        assert receipt(client, cid, second["source_id"]) == original
        assert client.get(base + f"/sources/{second['source_id']}/file").raise_for_status().content == raw
        withdraw(second)
        after = case_database.snapshot(cid)
        assert remaining.closed and after.revision != remaining.revision
        assert query(after, sql) == ((0, None),)
        assert case_database.query(after, sql).empty
        assert query(after, "select source_id,amount from ledger_rows") == ((before["source_id"], Decimal("0.01")),)
        value = stats(client, cid)
        assert value["flows"] == 1 and value["tmin"] == value["tmax"] == DAY + " 09:59:59.999999"
    finally:
        case_database.release(cid)
        case_database.release(other)


def test_small_differential_at_a_printed_hour_and_its_adjacent_microseconds(client, make_case):
    # Independent oracle. The first and last rows are exact. The middle row
    # can fall anywhere from 10:00 through 10:59:59.999999 inclusive.
    cid = make_case("SYN interval edge cuts")
    register(client, cid, ("cuts.csv", lines(
        HEADER, [DAY, "09:59:59.999999", OWN, PEER, "出", "0.01"],
        HOUR, [DAY, "11:00:00.000001", OWN, PEER, "出", "0.02"])))
    try:
        snap = case_database.snapshot(cid)
        summary = stats(client, cid)
        assert (summary["tmin"], summary["tmax"]) == (DAY + " 09:59:59.999999", DAY + " 11:00:00.000001")
        expected = [(0, None), (1, "0.01"), None, None, None, (2, "12.35"), (2, "12.35"), (3, "12.37")]
        edges = ["09:59:59.999998", "09:59:59.999999", "10:00:00", "10:00:00.000001",
                 "10:59:59.999998", "10:59:59.999999", "11:00:00", "11:00:00.000001"]
        for cut, known in zip(edges, expected, strict=True):
            sql = f"""select count(*),sum(amount) from ledger_rows where "time" <= timestamp '{DAY} {cut}'"""
            if known is None:
                refused(snap, sql)
            else:
                count, amount = known
                assert query(snap, sql) == ((count, Decimal(amount) if amount else None),), cut
        assert query(snap, """select count(*),sum(amount) from ledger_rows where
            "time" between '2025-08-31 10:00' and '2025-08-31 10:59:59.999999'""") == ((1, Decimal("12.34")),)
        assert query(snap, """select sum(amount) from ledger_rows where "time" < '2025-08-31 10:00'
            or "time" >= '2025-08-31 11:00'""") == ((Decimal("0.03"),),)
        assert query(snap, """select amount from ledger_rows where amount<1 and not
            ("time">='2025-08-31 10:15' and "time"<'2025-08-31 10:45')""") == ((Decimal("0.01"),), (Decimal("0.02"),))
    finally:
        case_database.release(cid)


def test_hour_buckets_and_indirect_order_keep_the_same_precision_boundary(four):
    snap = case_database.snapshot(four)
    for bucket, value in (("""time_bucket(interval 1 hour,"time")""", dt.datetime(2025, 8, 31, 10)),
                          ("""strftime("time",'%Y-%m-%d %H')""", "2025-08-31 10"),
                          ("""date_part('hour',"time")""", 10)):
        assert query(snap, f"select {bucket} h,count(*) from ledger_rows group by 1") == ((value, 4),)
    for sql in (
        """select "time" as given from ledger_rows order by 1 limit 1""",
        """select "time" as given from ledger_rows order by given limit 1""",
        """select "time" as given, minute(given) from ledger_rows""",
        """select count(*) from ledger_rows a join ledger_rows b using("time")""",
        """select count(*) from ledger_rows where "time">='2025-08-31T02:30:00Z'""",
        """select strftime("time",'%M') from ledger_rows""",
        """select _time_lo from ledger_rows""",
    ):
        refused(snap, sql)

def test_account_workbook_cannot_call_the_earlier_payment_the_last_one(client, make_case):
    from test_export_integrity import records, track, workbook

    cid = make_case("SYN account bounds")
    other = "6200000000000003"
    register(client, cid, ("edge.csv", lines(
        HEADER, [DAY, "09:59:59.999999", OWN, PEER, "出", "0.01"], HOUR,
        [DAY, "12:03:04.567891", OWN, other, "出", "0.02"])))
    track(client, cid)
    rows = {row["账号"]: row for row in records(workbook(client, cid)["待调取账号"])}
    assert (rows[PEER]["币种"], rows[PEER]["交易总额"], rows[PEER]["末次交易"]) == ("CNY", "12.35", DAY)
    assert rows[other]["首次交易"] == rows[other]["末次交易"] == DAY + " 12:03:04.567891"


def test_background_drill_never_presents_an_hour_marker_as_a_midnight_payment(client, four):
    from test_case_database_drill import _case_tools, _lines

    tools = _case_tools(client, four)
    result, _ = tools["case_db_summary"].run({"sql": "select flow_no from ledger_rows", "by": "currency"})
    detail, _ = tools["case_db_drill"].run({"handle": _lines(result)[0].split()[0]})
    fields = detail.splitlines()[0].split(" | ")
    entries = [dict(zip(fields, row.split(" | "), strict=True)) for row in _lines(detail)]
    assert [(item["time"], item["source_time"], item["time_precision"]) for item in entries] == [("∅", "∅", "hour")] * 4
