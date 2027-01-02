"""Exercise exact transaction times at the authorized Agent export boundary."""
from test_canvas_confirmed import office, reopen
from test_canvas_query import desktop  # noqa: F401
from test_canvas_selection_91 import statement
from test_cross_source_support import register


def _csv(rows):
    data = [statement(number, amount, "合成精度验证").decode().replace("2026-03-01 10:00:00", stamp)
            for number, stamp, amount in rows]
    return (data[0].splitlines()[0] + "\n" + "".join(line.split("\n", 1)[1] for line in data)).encode()


def test_distinguish_subsecond_postings_on_reopened_export(client, make_case, desktop, database):
    case = make_case("Synthetic subsecond export")
    rows = (("SYN-302", "2026-03-01 10:00:00.000002", "0.02"),
            ("SYN-301", "2026-03-01 10:00:00.000001", "0.01"),
            ("SYN-304", "2026-03-02 00:00:00", "0.04"),
            ("SYN-303", "2026-03-01 10:00:00.987654", "0.03"))
    register(client, case, ("clock.csv", _csv(rows)))
    reopen(database, case)
    result = office(client, desktop, case)
    assert result["count"] == len(rows)
    assert [(row[8], row[0], row[6], row[9]) for row in result["rows"]] == [
        (number, stamp, amount, f"clock.csv 第 {index} 行")
        for index, (number, stamp, amount) in sorted(enumerate(rows, 2), key=lambda x: x[1][1])]
