"""A table the assistant shows a person writes an unknown time of day as the day alone. All data is synthetic."""
from decimal import Decimal

import pytest

from app.services import case_database
from test_cross_source_support import register

BOOK = ("交易时间,本方账号,对方账号,收付标志,交易金额,交易币种\n"
        "2026-01-04 00:00:00,SYN-A,SYN-B,出,1.00,CNY\n"
        "2026-01-04,SYN-A,SYN-C,出,2.00,CNY\n"
        "2026-01-04 10:00:00,SYN-A,SYN-D,出,3.00,CNY\n"
        "2026-01-05 09:00:00,SYN-A,SYN-E,出,4.00,CNY\n")
PROVED = ("交易时间,本方账号,对方账号,收付标志,交易金额,交易币种\n"
          "2026-01-04T00:00:00+08:00,SYN-F,SYN-G,出,5.00,CNY\n"
          "2026-01-06T00:00:00+08:00,SYN-F,SYN-G,出,6.00,CNY\n")


@pytest.fixture
def snap(client, make_case):
    cid = make_case("Synthetic unknown clocks")
    for name, text in (("book.csv", BOOK), ("proved.csv", PROVED)):
        register(client, cid, (name, text.encode()))
    yield case_database.snapshot(cid)
    case_database.release(cid)


def _lines(snap, sql, **options):
    return case_database.query(snap, sql, days_alone=True, **options).text.splitlines()[1:-1]


def test_an_unknown_clock_is_the_day_alone_and_a_proved_midnight_stays(snap):
    assert _lines(snap, 'select amount,"time" from ledger_rows where utc_time is null order by amount') == [
        "1.00 | 2026-01-04", "2.00 | 2026-01-04", "3.00 | 2026-01-04 10:00:00", "4.00 | 2026-01-05 09:00:00"]
    # Beside its proof a midnight stays, also on a day that another record writes without a clock.
    proved = _lines(snap, 'select amount,"time",utc_time from ledger_rows where utc_time is not null order by amount')
    assert [line.split(" | ")[1] for line in proved] == ["2026-01-04 00:00:00", "2026-01-06 00:00:00"]
    # Without it only where no other record of that day leaves the clock open: a statement is written by the day.
    assert _lines(snap, 'select "time" from ledger_rows where amount=6') == ["2026-01-06 00:00:00"]
    assert _lines(snap, 'select "time" from ledger_rows where amount=5') == ["2026-01-04"]


@pytest.mark.parametrize("sql", [
    """select date_trunc('hour',"time") h,count(*) n from ledger_rows where amount<4 group by 1 order by 1""",
    """select date_trunc('hour',"time"),count(*) n from ledger_rows where amount<4 group by 1 order by 1""",
    """select time_bucket(interval 1 hour,"time") h,count(*) n from ledger_rows where amount<4 group by 1 order by 1""",
    """with b as (select date_trunc('hour',"time") h,count(*) n from ledger_rows where amount<4 group by 1) select h as start,n from b order by 1"""])
def test_the_hour_of_a_grouping_keeps_its_clock_on_a_day_that_has_an_unknown_one(snap, sql, client, make_case):
    """A stored day and an unzoned midnight do not establish two midnight payments."""
    with pytest.raises(case_database.QueryError, match="时刻精度") as failure:
        _lines(snap, sql)
    assert failure.value.code == "time_precision"
    # A grouping key must itself be proved. The date total is still available.
    with pytest.raises(case_database.QueryError, match="时刻精度"):
        case_database.query(snap, sql, days_alone=True, guard_totals=True)
    assert _lines(snap, 'select count(*),sum(amount) from ledger_rows where amount<4') == ["3 | 6.00"]
    if not sql.startswith("with "):
        proved = sql.replace("amount<4", "amount in (3,5)")
        assert _lines(snap, proved) == ["2026-01-04 00:00:00 | 1", "2026-01-04 10:00:00 | 1"]

    # With two explicit midnight instants the original query must produce
    # both complete groups, including through the named SQL subquery.
    cid = make_case("SYN verified groups")
    timed = BOOK.replace("2026-01-04 00:00:00,", "2026-01-04T00:00:00+08:00,").replace(
        "2026-01-04,SYN", "2026-01-04T00:00:03+08:00,SYN")
    register(client, cid, ("known.csv", timed.encode()))
    try:
        assert _lines(case_database.snapshot(cid), sql) == ["2026-01-04 00:00:00 | 2", "2026-01-04 10:00:00 | 1"]
    finally:
        case_database.release(cid)


def test_a_time_beside_a_bucket_is_still_the_day_alone(snap):
    assert _lines(snap, """select date_trunc('month',"time") m,"time" from ledger_rows where amount=1""") == [
        "2026-01-01 00:00:00 | 2026-01-04"]
    # A bucket that only divides the rows makes the time no bucket.
    assert _lines(snap, """select min("time") over (partition by date_trunc('day',"time")) first from ledger_rows where amount=1""") == ["2026-01-04"]


def test_the_sentence_on_an_equal_amount_names_the_day_alone(snap):
    from app.services import canvas_flows
    given = lambda amount: {"payer": "SYN-A" if amount < 5 else "SYN-F", "at_least": Decimal(amount), "at_most": Decimal(amount)}
    with snap.lock:
        assert [canvas_flows.times(snap, given(amount)) for amount in (1, 2, 3, 5)] == [
            ["2026-01-04 00:00:00"], ["2026-01-04"], ["2026-01-04 10:00:00"], ["2026-01-04 00:00:00"]]


def test_the_values_the_program_checks_and_the_review_reads_are_the_registered_ones(snap):
    sql = 'select "time" from ledger_rows where amount=1'
    assert str(case_database.query(snap, sql, days_alone=True).rows[0][0]) == "2026-01-04 00:00:00"
    assert "2026-01-04 00:00:00" in case_database.query(snap, sql).text


def _drilled(tools, handle):
    text, _receipt = tools["case_db_drill"].run({"handle": handle})
    head, line = text.splitlines()[:2]
    return dict(zip(head.split(" | "), line.split(" | "), strict=True))


@pytest.mark.parametrize("amount,time", [(1, "2026-01-04"), (2, "2026-01-04"), (3, "2026-01-04 10:00:00"), (6, "2026-01-06 00:00:00")])
def test_one_transaction_opened_by_the_assistant_names_the_day_alone_and_the_review_reads_the_registered_time(client, snap, amount, time):
    from test_case_database_drill import _ask, _canvas, _case_tools
    scope = {"case_id": snap.case_id, "analysis_revision": snap.revision}
    [[flow]] = case_database.query(snap, f"select flow_no from ledger_rows where amount={amount}").rows
    canvas = _canvas(scope)
    _ask(canvas, "schema")
    opened = _drilled(canvas, str(flow))
    assert (opened["time"], opened["source_time"]) == (time, time)
    # The original's own cell still opens from that line.
    assert "原值" in _ask(canvas, "drill", handle=opened["handle"])
    review = _case_tools(client, snap.case_id)
    summary = _ask(review, "summary", sql=f"select flow_no from ledger_rows where amount={amount}", by="currency")
    registered = _drilled(review, summary.splitlines()[1].split(" | ")[0])
    assert registered["time"] == (time if " " in time else time + " 00:00:00")


def test_a_table_of_the_model_s_own_query_names_the_day_alone(snap):
    from app.services import canvas_flows
    facts = canvas_flows.Facts(question="都有哪些转账？")
    sql = "select flow_no from ledger_rows where amount in (1,2,3)"
    assert not canvas_flows.Flows(facts, print).queried(snap, case_database.query(snap, sql), sql)
    told = canvas_flows.listing(facts)
    # The midnight its original writes among other clocks stays, the day written alone stays alone.
    assert "| 2026-01-04 |" in told and "| 2026-01-04 10:00:00 |" in told and told.count("| 2026-01-04 00:00:00 |") == 1 and "其中 3 笔不在查询结果里" in told


def test_a_statement_writes_the_midnight_the_original_writes(client, make_case):
    cid = make_case("Synthetic written midnights")
    # The second file reads no clock at all: its 00:00:00 states only the day.
    bare = "".join(line if n == 0 else line.replace("10:00:00", "00:00:00").replace("09:00:00", "00:00:00").replace("SYN-A", "SYN-H").replace("2026-01-0", "2026-02-0")
                   for n, line in enumerate(BOOK.replace("2026-01-04,", "2026-01-04 00:00:00,").splitlines(True)))
    register(client, cid, ("written.csv", BOOK.replace("2026-01-04,SYN-A", "2026-01-07,SYN-A").encode()))
    register(client, cid, ("bare.csv", bare.encode()))
    snap = case_database.snapshot(cid)
    try:
        assert _lines(snap, """select amount,"time" from ledger_rows where payer_account like '%SYN-A%' order by amount""") == [
            "1.00 | 2026-01-04 00:00:00", "2.00 | 2026-01-07", "3.00 | 2026-01-04 10:00:00", "4.00 | 2026-01-05 09:00:00"]
        assert {line.split(" | ")[1] for line in _lines(snap, """select amount,"time" from ledger_rows where payer_account like '%SYN-H%'""")} == {"2026-02-04", "2026-02-05"}
    finally:
        case_database.release(cid)
