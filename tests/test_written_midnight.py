"""A payment whose own clock cell writes 00:00:00, in a column that writes other clocks elsewhere, is shown with it.

It is shown so and no more: time_precision.of and day_only, which every comparison reads, keep its time of day unproved."""
import pytest

from app import db, mirror_pairs, time_precision, transaction_time
from app.services import trace_review
from test_analysis_ledger_clock import run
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


@pytest.mark.parametrize(("day", "written"), [("2024-03-05 00:00:00", True), ("2024-03-05", False)])
def test_a_path_states_a_written_midnight_wherever_it_states_the_payment(client, make_case, day, written):
    cid = make_case("Synthetic path")
    imported(client, cid, HEADERS, [[day, OWN, PEER, "收入", "10.00", "990.00"], [CLOCK, OWN, THIRD, "支出", "10.00", "980.00"]])
    track(client, cid)
    result, html, _ = run(client, cid, PEER, THIRD, minimum="1.00", window=1440)
    [path] = result["paths"]["paths"]
    [check] = path["hop_checks"]
    marks = {"written_midnights": ["2024-03-05"]} if written else {}
    assert {key: path[key] for key in ("written_midnights",) if key in path} == marks
    # The day alone was compared, and the precision says so whatever the original writes.
    assert (check["credit_time"], check["credit_time_precision"], check["order"]) == ("2024-03-05", "date", "credit_first")
    assert (check.get("credit_written_midnight"), "debit_written_midnight" in check) == (written or None, False)
    assert ("入账 2024-03-05 00:00:00 → 出账 " + CLOCK in html, "（仅日期）" in html) == (written, not written)

    drawn = client.post("/api/canvas/investigation/paths", json={"case_id": cid, "start_account": PEER, "end_account": THIRD, "mode": "chronological"})
    assert drawn.status_code == 200, drawn.text
    [path], flows = drawn.json()["paths"], drawn.json()["flows"]
    [check], [first, second] = path["hop_checks"], path["steps"]
    assert (check["credit_time_precision"], check.get("credit_written_midnight")) == ("date", written or None)
    assert (first["first_time"], first["first_time_precision"]) == ("2024-03-05", "date")
    assert {key: first[key] for key in ("written_midnights",) if key in first} == marks and "written_midnights" not in second
    stated = [record for flow in flows for record in (flow, *flow["provenance"]) if record["trade_time"].startswith("2024-03-05")]
    assert len(stated) == 2 and all({key: record[key] for key in ("written_midnights",) if key in record} == marks for record in stated)


def test_a_step_of_two_payments_states_midnight_only_when_both_write_it(client, make_case):
    cid = make_case("Synthetic step")
    imported(client, cid, HEADERS, [["2024-03-05 00:00:00", OWN, PEER, "收入", "10.00", "990.00"], ["2024-03-05", OWN, PEER, "收入", "20.00", "1010.00"],
                                    [CLOCK, OWN, THIRD, "支出", "10.00", "1000.00"]])
    track(client, cid)
    drawn = client.post("/api/canvas/investigation/paths", json={"case_id": cid, "start_account": PEER, "end_account": THIRD, "mode": "topological"}).json()
    [path] = drawn["paths"]
    assert path["steps"][0]["count"] == 2 and "written_midnights" not in path["steps"][0]
    assert sorted("written_midnights" in flow for flow in drawn["flows"]) == [False, False, True]


@pytest.mark.parametrize(("day", "written"), [("2024-03-05 00:00:00", True), ("2024-03-05", False)])
def test_the_line_of_a_relation_and_the_question_of_a_pair(client, make_case, monkeypatch, day, written):
    cid = make_case("Synthetic pair")
    imported(client, cid, HEADERS, rows(day, CLOCK, peers=(PEER,)))
    imported(client, cid, HEADERS, [["2024-03-05", PEER, OWN, "收入", "10.00", "110.00"]])
    found = {row["self_account"]: row["id"] for row in db.q_raw("select id,self_account from flows where case_id=? and trade_time='2024-03-05'", [cid])}
    members = list(mirror_pairs._member_rows(cid, {found[OWN], found[PEER]}).values())
    facts = mirror_pairs._pair_group(cid, members, "same", {})["facts"]
    assert facts["times"] == ["2024-03-05 00:00:00"] * 2  # as compared
    assert facts.get("written_midnights") == ([["2024-03-05"], []] if written else None)

    # A line states the times of confirmed facts alone.
    monkeypatch.setattr(trace_review.event_resolution, "members", lambda _case, ids: [{"flow_id": str(key), "event_id": "SYN-E"} for key in ids])
    read = trace_review.funds_projection.from_rows

    def confirmed(case_id, rows):
        kept, funds = read(case_id, rows)
        return [{**row, "fact_status": "confirmed", "fact_event_id": "SYN-E"} for row in kept], funds
    monkeypatch.setattr(trace_review.funds_projection, "from_rows", confirmed)
    lines = {}
    for ids in ([found[OWN]], [found[OWN], found[PEER]]):
        shown = {row["id"]: row for row in db.q("select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))", [cid, ids])}
        trace_review._decorate_rows(cid, shown, {})
        lines[len(ids)] = trace_review._line_evidence(cid, list(shown.values()))[2]
    assert [line["times"] for line in lines.values()] == [["2024-03-05 00:00:00"] * 2] * 2
    assert lines[1].get("written_midnights") == (["2024-03-05"] if written else None)
    assert "written_midnights" not in lines[2]  # the other record there writes its day alone


def test_the_preview_of_an_import_shows_what_the_case_will(client, make_case):
    cid = make_case("Synthetic preview")
    lines = [",".join(line) for line in [HEADERS, *rows("2024-03-04", "2024-03-05 00:00:00", CLOCK)]]
    preview = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("synthetic.csv", "\n".join(lines).encode())}).json()
    assert [row["written_midnights"] for row in preview["preview"]] == [[], ["2024-03-05"], []]
