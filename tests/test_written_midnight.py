"""A payment whose own clock cell writes 00:00:00, in a column that writes other clocks elsewhere, is shown with it.

It is shown so and no more: time_precision.of and day_only, which every comparison reads, keep its time of day unproved."""
import pytest

from app import db, time_precision, transaction_time
from test_export_integrity import imported, track

HEADERS = ["交易时间", "本方账号", "对方账号", "收支标志", "金额", "余额"]
OWN, PEER, THIRD = "SYN-OWN-1", "SYN-PEER-2", "SYN-PEER-3"
CLOCK = "2024-03-06 10:20:30"


def rows(*stamps, peers=(PEER, THIRD)):
    return [[*([stamp] if isinstance(stamp, str) else stamp), OWN, peers[number % len(peers)], "支出", "10.00", f"{990 - 10 * number}.00"]
            for number, stamp in enumerate(stamps)]


def listed(client, cid):
    """{the day of a payment: the days whose midnight its row names}, the same in the list and on the case page."""
    old = client.get("/api/flows", params={"case_id": cid, "size": 100}).json()["rows"]
    new = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]
    found = {row["trade_time"][:10]: row.get("written_midnights") or [] for row in old}
    assert found == {row["trade_time"][:10]: row["written_midnights"] for row in new}
    return found


def unproved(cid):
    stamps = {row["id"]: row["trade_time"] for row in db.q_raw("select id,trade_time from flows where case_id=?", [cid])}
    return {transaction_time.text(stamps[key])[:10] for key in time_precision.day_only(cid, stamps)}


@pytest.mark.parametrize("midnight", ["2024-03-05 00:00:00", "2024/03/05 00:00", "20240305000000", "2024-03-05T00:00:00"])
def test_a_day_a_written_midnight_and_a_clock(client, make_case, midnight):
    cid = make_case("Synthetic three times")
    imported(client, cid, HEADERS, rows("2024-03-04", midnight, CLOCK))
    assert listed(client, cid) == {"2024-03-04": [], "2024-03-05": ["2024-03-05"], "2024-03-06": []}
    assert unproved(cid) == {"2024-03-04", "2024-03-05"}  # no comparison reads the mark


def test_a_separate_clock_column(client, make_case):
    cid = make_case("Synthetic clock column")
    imported(client, cid, ["交易日期", *HEADERS], rows(["2024-03-05", "00:00:00"], ["2024-03-06", "10:20:30"]))
    assert listed(client, cid) == {"2024-03-05": ["2024-03-05"], "2024-03-06": []}


def test_a_column_that_writes_midnight_in_every_row_states_days(client, make_case):
    cid = make_case("Synthetic midnights")
    imported(client, cid, HEADERS, rows("2024-03-05 00:00:00", "2024-03-06 00:00:00"))
    # Another file's clocks say nothing about this one's column.
    imported(client, cid, HEADERS, rows("2024-04-05 10:20:30", "2024-04-06 11:20:30", peers=("SYN-PEER-4",)))
    assert not any(listed(client, cid).values())


def test_a_clock_beside_a_posting_day_is_not_the_payments_time(client, make_case):
    cid = make_case("Synthetic posting day")
    imported(client, cid, ["记账日期", *HEADERS], rows(["2024-03-05", "10:06:59"], ["2024-03-06", "00:00:00"], ["2024-03-07", "11:20:05"]))
    found = listed(client, cid)
    assert len(found) == 3 and not any(found.values())


def test_the_transactions_around_one(client, make_case):
    cid = make_case("Synthetic context")
    imported(client, cid, HEADERS, rows("2024-03-04", "2024-03-05 00:00:00", CLOCK, peers=(PEER,)))
    flow = db.q_raw("select id from flows where case_id=? and trade_time='2024-03-05'", [cid])[0]["id"]
    for review in ("false", "true"):
        shown = client.get(f"/api/context/{flow}", params={"case_id": cid, "side": "payer", "review": review}).json()
        assert {row["trade_time"][:10]: row.get("written_midnights") for row in shown["rows"]} == {
            "2024-03-04": None, "2024-03-05": ["2024-03-05"], "2024-03-06": None}, review


def test_a_relation_names_a_midnight_only_when_every_payment_there_writes_it(client, make_case):
    cid = make_case("Synthetic relation")
    imported(client, cid, HEADERS, rows("2024-03-05 00:00:00", CLOCK, peers=(PEER,)))
    track(client, cid)
    edge = lambda: next(edge for edge in client.get("/api/graph", params={"case_id": cid}).json()["edges"])
    assert edge()["written_midnights"] == ["2024-03-05"]
    imported(client, cid, HEADERS, [["2024-03-05", OWN, PEER, "支出", "77.00", "500.00"]])
    track(client, cid)
    assert "written_midnights" not in edge()


def test_the_preview_of_an_import_shows_what_the_case_will(client, make_case):
    cid = make_case("Synthetic preview")
    lines = [",".join(line) for line in [HEADERS, *rows("2024-03-04", "2024-03-05 00:00:00", CLOCK)]]
    preview = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("synthetic.csv", "\n".join(lines).encode())}).json()
    assert [row["written_midnights"] for row in preview["preview"]] == [[], ["2024-03-05"], []]
