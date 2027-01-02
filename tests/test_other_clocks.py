"""A full time beside a payment's day counts as the payment's only with proof; else the day stands and the table says so once. Synthetic tables."""
import json

import pytest

from app import db, time_precision
from app.services import imports
from test_automatic_table_import import complete, preview

OWN = "6222000000000018"
# (day, clock, way, amount, balance), in the order of the book.
MOVES = [("01", "09:07:11", "出", 10, 90), ("01", "11:20:02", "进", 25, 115), ("01", "15:31:40", "出", 5, 110),
         ("02", "08:59:07", "出", 40, 70), ("02", "16:02:33", "进", 12, 82), ("03", "10:10:10", "出", 7, 75)]


def table(heading, cell, moves=MOVES, day="交易日期", more=(), balance=True):
    """The payments with their day and a second column; ``cell`` writes it from (day, clock); ``more``: (heading, cell) of further ones."""
    columns = [(heading, cell), *more]
    lines = [[day, *(name for name, _ in columns), "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", *(["余额"] if balance else []), "币种"]]
    for at, clock, way, amount, held in moves:
        lines.append([f"2026-03-{at}", *(write(f"2026-03-{at}", clock) for _, write in columns), OWN, "合成甲", "6222000000000101", "合成乙",
                      way, f"{amount}.00", *([f"{held}.00"] if balance else []), "CNY"])
    return "\n".join(map(",".join, lines)).encode() + b"\n"


full = "{} {}".format
DAYS, TIMES = [f"2026-03-{move[0]} 00:00:00" for move in MOVES], [full(f"2026-03-{move[0]}", move[1]) for move in MOVES]


def read(client, make_case, raw, name="clocks"):
    """(the stored times by payment, the clocks the table leaves open), and the money as it must be."""
    cid = make_case(name)
    view = preview(client, cid, raw)
    accepted = view["table_summary"]["accepted"]
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": accepted}
    assert complete(client, cid, view)["stage"] == "done"
    rows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert len(rows) == accepted
    told = [(item["heading"], item["rows"]) for document in view["table_summary"]["documents"] for item in document.get("open_clocks", ())]
    return sorted(str(row["trade_time"]) for row in rows), told


@pytest.mark.parametrize("order", [1, -1])
def test_an_operation_time_every_row_proves_is_the_time_of_the_payment(client, make_case, order):
    assert read(client, make_case, table("操作时间", full, MOVES[::order])) == (TIMES, [])


def test_the_balances_prove_the_order_where_the_rows_do_not_stand_in_it(client, make_case):
    assert read(client, make_case, table("操作时间", full, SHUFFLED)) == (TIMES, [])


SHUFFLED = [MOVES[place] for place in (1, 0, 2, 4, 3, 5)]


@pytest.mark.parametrize("why,raw", [
    ("a later day on one row", table("操作时间", lambda day, clock: full("2026-03-04" if day.endswith("03") else day, clock))),
    ("one blank cell", table("操作时间", lambda day, clock: "" if clock == "15:31:40" else full(day, clock))),
    ("no order, and the balances run with the rows", table("操作时间", lambda day, clock: full(day, {"09:07:11": "12:07:11"}.get(clock, clock)))),
    ("no order and no balances", table("操作时间", full, SHUFFLED, balance=False)),
    ("against the balances", table("操作时间", lambda day, clock: full(day, clock), [
        (day, clock, *move[2:]) for (day, clock, *_), move in zip(MOVES, [("", "", "出", 10, 90), ("", "", "出", 20, 100), ("", "", "出", 30, 120),
                                                                            ("", "", "出", 40, 150), ("", "", "出", 50, 190), ("", "", "出", 60, 240)])])),
    ("a batch in the evening", table("操作时间", lambda day, clock: f"{day} 23:{clock[:2]}:{clock[3:5]}")),
    ("too few payments a day", table("操作时间", full, [MOVES[0], MOVES[1], MOVES[3], MOVES[5]])),
    ("another clock beside it", table("操作时间", full, more=(("录入时间", lambda day, clock: f"{day} 18:00:00"),))),
    ("a clock without a day", table("操作时间", lambda day, clock: clock))])
def test_without_proof_the_day_stands_and_the_table_says_so_once(client, make_case, why, raw):
    times, told = read(client, make_case, raw)
    assert {time[11:] for time in times} == {"00:00:00"}, why
    assert told and told[0][0] == "操作时间", why


@pytest.mark.parametrize("heading", ["录入时间", "创建时间", "审批时间", "更新时间", "记账时间", "入账时间", "处理时间", "受理时间", "CZSJ"])
def test_a_time_of_other_work_is_never_the_payments(client, make_case, heading):
    assert read(client, make_case, table(heading, full)) == (DAYS, [(heading, len(MOVES))])


@pytest.mark.parametrize("heading", ["打印时间", "查询时间", "导出时间"])
def test_the_time_of_a_print_or_a_query_is_nothing_to_tell(client, make_case, heading):
    assert read(client, make_case, table(heading, lambda day, clock: "2026-04-01 10:00:00")) == (DAYS, [])
    # Nor does it stand against the proof.
    raw = table("操作时间", full, more=((heading, lambda day, clock: "2026-04-01 10:00:00"),))
    assert read(client, make_case, raw, "beside") == (TIMES, [])


def test_the_payments_own_time_wins_and_nothing_is_told(client, make_case):
    later = lambda day, clock: f"{day} 20:00:00"
    assert read(client, make_case, table("操作时间", later, more=(("交易时间", lambda day, clock: clock),))) == (TIMES, [])
    assert read(client, make_case, table("录入时间", later, more=(("业务时间", full),)), "second") == (TIMES, [])


def test_numbers_and_sums_are_no_clocks(client, make_case):
    assert read(client, make_case, table("凭证", lambda day, clock: "20260301" + clock.replace(":", ""))) == (DAYS, [])


def stamps(cid):
    with db.raw_rows("select id, trade_time from flows where case_id=? order by trade_time", [cid]) as rows:
        return {row["id"]: row["trade_time"] for row in rows}


@pytest.mark.parametrize("heading,days", [("操作时间", 0), ("录入时间", len(MOVES))])
def test_matching_and_tracing_know_which_payments_have_no_clock(client, make_case, heading, days):
    cid = make_case("precision")
    complete(client, cid, preview(client, cid, table(heading, full)))
    assert len(time_precision.day_only(int(cid), stamps(cid))) == days


@pytest.mark.parametrize("heading,joined,asked", [("操作时间", 4, 2), ("录入时间", 2, 4)])
def test_a_day_alone_joins_two_books_by_proof_and_asks_for_the_rest(client, make_case, heading, joined, asked):
    """The other party's clocks stand hours after midnight. A proved 操作时间 joins as 交易时间 does, an open clock as a day alone."""
    cid = make_case("two books")
    held, lines = 1000, ["交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种"]
    for day, clock, way, amount, _ in MOVES:
        held += amount if way == "出" else -amount
        lines.append(f"2026-03-{day} {clock},6222000000000101,合成乙,{OWN},合成甲,{'进' if way == '出' else '出'},{amount}.00,{held}.00,CNY")
    for raw in (table(heading, full), "\n".join(lines).encode() + b"\n"):
        assert complete(client, cid, preview(client, cid, raw))["stage"] == "done"
    rows = {row["id"]: row for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]}
    folded = [row for row in rows.values() if row["mirror_role"] == "folded"]
    assert len(rows) == 2 * len(MOVES) and len(folded) == joined
    assert all((row["amount"], row["trade_time"][:10]) == ((peer := rows[row["mirror_peer_id"]])["amount"], peer["trade_time"][:10]) for row in folded)
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["undecided_groups"] == [{"currency": "CNY", "count": asked}]


@pytest.mark.parametrize("order", [1, -1], ids=["long first", "short first"])
@pytest.mark.parametrize("withdrawn", ["long", "short"])
def test_a_clock_one_file_proves_shows_in_every_order_and_leaves_with_it(client, make_case, order, withdrawn):
    """Two rows alone prove nothing. Beside the whole table they are the same rows, and their clock is known."""
    cid, batches = make_case("orders"), {}
    shown = lambda: sorted(str(stamp) for stamp in stamps(cid).values())
    for name, moves in (("long", MOVES), ("short", MOVES[:2]))[::order]:
        done = complete(client, cid, preview(client, cid, table("操作时间", full, moves)))
        assert done["stage"] == "done"
        batches[name] = done["result"]["batch_id"]
    assert shown() == TIMES and not time_precision.day_only(int(cid), stamps(cid))
    client.delete(f"/api/batches/{batches[withdrawn]}", params={"case_id": cid}).raise_for_status()
    assert shown() == (TIMES if withdrawn == "short" else DAYS[:2])
    assert len(time_precision.day_only(int(cid), stamps(cid))) == (0 if withdrawn == "short" else 2)


def test_a_clock_taken_from_another_file_stands_through_a_repeat_an_upgrade_and_a_package(client, make_case):
    from app import case_packages
    from app.services import upgrade_reread
    cid = make_case("kept")
    shown = lambda case: sorted(str(stamp) for stamp in stamps(case).values())
    for raw, added in ((table("操作时间", full, MOVES[:2]), 2), (table("操作时间", full), 4), (table("操作时间", full, MOVES[:2]), 0)):
        done = complete(client, cid, preview(client, cid, raw))
        assert (done["stage"], done["result"]["ok"]) == ("done", added)
    assert shown(cid) == TIMES
    client.delete(f"/api/batches/{done['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert shown(cid) == TIMES
    copy = case_packages.import_package(case_packages.export_package(cid)[0])
    assert shown(copy["case_id"] if isinstance(copy, dict) else copy) == TIMES
    for session in db.q_raw("select import_id,request_json from import_sessions where case_id=? and stage='done'", [cid]):
        request = {key: value for key, value in json.loads(session["request_json"]).items() if key != imports.GENERATION_KEY}
        db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), session["import_id"]])
    db.x("update case_rereads set generation=0 where case_id=?", [cid])
    upgrade_reread.run_pending()
    assert client.get(f"/api/v1/cases/{cid}/reread").json()["needs_review"] == []
    assert shown(cid) == TIMES
