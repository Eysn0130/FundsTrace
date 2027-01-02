"""Figures under a clock heading that write the day beside them: a workbook's day number or the day in six figures."""
import datetime as dt
import io

import pytest

from app import table_import

DAYS = [dt.date(2024, 11, 9) + dt.timedelta(days=n) for n in (0, 1, 2, 3, 9)]
CLOCKS = ["09:30:05", "14:02:40", "08:15:10", "23:59:01", "10:20:30"]


def times(cells, heading="交易时间", days=DAYS):
    raw = f"账号,交易日期,{heading},交易金额,借贷标志,对方账号\n" + "".join(
        f"6200990000000000001,{day},{cell},5.00,借,6000990000000000011\n" for day, cell in zip(days, cells))
    plan = table_import.parse(io.BytesIO(raw.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    return [str(row["trade_time"]) for row in plan["rows"]], plan["stats"]["reason_counts"]


def number(day):
    return (day - dt.date(1899, 12, 30)).days


@pytest.mark.parametrize("heading", ["交易时间", "时间", "交易时刻"])
def test_a_day_number_with_a_fraction_writes_its_clock(heading):
    seconds = [sum(int(part) * unit for part, unit in zip(clock.split(":"), (3600, 60, 1))) for clock in CLOCKS]
    found, _reasons = times([f"{number(day) + second / 86400:.6f}" for day, second in zip(DAYS, seconds)], heading)
    assert found == [f"{day} {clock}" for day, clock in zip(DAYS, CLOCKS)]


@pytest.mark.parametrize("form", [lambda day: str(number(day)), lambda day: f"{number(day)}.0", lambda day: f"{number(day)}.40",
                                  lambda day: f"{day:%d%m%y}", lambda day: f"{day:%m%d%y}", lambda day: f"{day:%y%m%d}", lambda day: f"{day:%d%m%y}".lstrip("0")])
@pytest.mark.parametrize("count", [1, 5])
def test_a_day_beside_the_same_day_is_no_clock(form, count):
    found, reasons = times([form(day) for day in DAYS[:count]])
    assert found == [f"{day} 00:00:00" for day in DAYS[:count]] and reasons["transaction_valid"] == count


def test_one_row_that_writes_its_own_day_has_no_clock_and_changes_no_other():
    found, _reasons = times(["091124", "45606", "081510", "235901", "102030"])
    assert found == [f"{day} {clock}" for day, clock in zip(DAYS, ["00:00:00", "00:00:00", "08:15:10", "23:59:01", "10:20:30"])]


@pytest.mark.parametrize("figures", [["236010"] * 5, ["23060509"] * 5, ["100001", "100002", "100003", "100004"], ["100004", "100003", "100002"],
                                     ["100001", "100002", "100003", "100005", "100006"]])
def test_figures_that_count_the_rows_or_repeat_are_no_clock(figures):
    found, _reasons = times(figures)
    assert found == [f"{day} 00:00:00" for day in DAYS[:len(figures)]]


def test_one_figure_in_every_row_that_can_be_a_clock_stays_the_time():
    """A payment that always runs at one hour: the heading names the time, and the figure is one."""
    assert times(["101010"] * 5)[0] == [f"{day} 10:10:10" for day in DAYS]


def test_the_card_names_the_figures_that_were_no_clock(client, make_case):
    from test_import_notes_on_payments import flows, imported, notes

    lines = "".join(f"2024-11-09,{clock},6200990000000000001,6000990000000000011,借,{n}.00\n" for n, clock in enumerate(("110924", "093005", "150000"), 1))
    case = imported(client, make_case, ("a.csv", "交易日期,交易时间,本方账号,对方账号,收付标志,交易金额\n" + lines))
    assert ["110924" in " ".join(notes(client, case, row)) for row in flows(client, case)] == [True, False, False]


def test_two_payments_a_second_apart_keep_their_clocks():
    assert times(["100001", "100002"])[0] == [f"{DAYS[0]} 10:00:01", f"{DAYS[1]} 10:00:02"]


@pytest.mark.parametrize("cells", [["2023-01-05 050123", "2023-01-06 060123"], ["2023-01-05 44931", "2023-01-06 44932"], ["20230105 230105", "20230106 230106"],
                                   ["2023-01-05 120001", "2023-01-05 120002", "2023-01-06 120003"], ["2023.01.05 230106"]])
def test_a_day_or_a_count_behind_the_day_is_no_clock(cells):
    raw = "交易时间,交易金额,借贷标志,账号,对方账号\n" + "".join(f"{cell},5.00,借,6200990000000000001,6000990000000000011\n" for cell in cells)
    plan = table_import.parse(io.BytesIO(raw.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    assert [str(row["trade_time"])[11:] for row in plan["rows"]] == ["00:00:00"] * len(cells)


def test_a_day_number_of_another_day_waits():
    found, reasons = times([f"{number(day) - (n == 2)}.395891" for n, day in enumerate(DAYS)])
    assert reasons.get("conflicting_time") == 1 and len(found) == 4


@pytest.mark.parametrize("cells", [
    ["2024-01-05,105143005", "2024-01-12,112143005"], ["2023-01-05,230105001", "2023-01-06,230106002"], ["2023-06-05,23060509", "2023-06-06,23060614"],
    ["2024-01-05,01050930", "2024-01-06,01061402", "2024-01-08,01072359"], ["2024-01-05,05093005", "2024-01-06,06140205", "2024-01-08,07235959"],
    ["2024-11-09,081124", "2024-11-29,271124"], ["2012-01-05,120105.0"]])
def test_figures_that_begin_with_their_day_or_fit_no_clock_are_none(cells):
    days, figures = zip(*(cell.split(",") for cell in cells))
    found, reasons = times(figures, days=days)
    assert found == [f"{day} 00:00:00" for day in days] and reasons["transaction_valid"] == len(cells)


@pytest.mark.parametrize("cells", [["093005000", "140240123"], ["09300500", "14024012"], ["93005", "140240"], ["93005.0", "140240.0"]])
def test_packed_clocks_are_still_read(cells):
    found, _reasons = times(cells, days=["2024-01-05", "2024-01-06"])
    assert [stamp[:19] for stamp in found] == ["2024-01-05 09:30:05", "2024-01-06 14:02:40"]


def test_a_day_written_twice_in_one_cell_is_no_clock():
    raw = ("交易时间,交易金额,借贷标志,账号,对方账号\n2023-01-05 230105,5.00,借,6200990000000000001,6000990000000000011\n"
           "2023-01-06 093005,5.00,借,6200990000000000001,6000990000000000011\n").encode()
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True)
    assert [str(row["trade_time"]) for row in plan["rows"]] == ["2023-01-05 00:00:00", "2023-01-06 09:30:05"]
