"""A table the assistant shows a person writes an unknown time of day as the day alone. All data is synthetic."""
import pytest

from app import db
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
    assert [line.split(" | ")[1] for line in proved] == [
        str(row["trade_time"]) for row in db.q_raw(
            "select trade_time from flows where case_id=? and trade_time_utc is not null order by amount", [snap.case_id])]
    # Without it too, where no other record of that day leaves the clock open.
    alone = _lines(snap, 'select "time" from ledger_rows where amount=6')
    assert alone == [proved[1].split(" | ")[1]]


def test_the_hour_of_a_grouping_is_no_unknown_clock(snap):
    assert _lines(snap, """select date_trunc('hour',"time") + interval 1 day h,count(*) n from ledger_rows where amount=4 group by 1""") == [
        "2026-01-06 09:00:00 | 1"]
    assert _lines(snap, "select timestamp '2026-02-01 00:00:00' h,count(*) n from ledger_rows group by 1")[0].startswith("2026-02-01 00:00:00 | ")


def test_the_values_the_program_checks_and_the_review_reads_are_the_registered_ones(snap):
    sql = 'select "time" from ledger_rows where amount=1'
    assert str(case_database.query(snap, sql, days_alone=True).rows[0][0]) == "2026-01-04 00:00:00"
    assert "2026-01-04 00:00:00" in case_database.query(snap, sql).text
