"""The day of a payment that two files of one account print a day apart, where the balances prove neither: the user chooses it.
Synthetic rows only."""
from datetime import timedelta
from decimal import Decimal
import io
import zipfile

import openpyxl
import pytest

from app import account_identity, db, event_resolution, evidence_resolution, posting_days, source_ledger
from test_mirror_pending_groups import export_import
from test_ordinary_role_headers import _commit, preview
from test_posting_days import ACCOUNT, CARD, DAY, _at, _book, _count, _rows, _three

EARLY, LATE = "2024-03-22", "2024-03-23"


def _both(extra=()):
    """The two prints of one book, with a payment of the 22nd that the second dates on the 23rd."""
    asked = _at(22, "23:59:59")
    rows = _rows([(asked, Decimal("44.40"), "出"), *extra, (_at(25, "10:00:00"), Decimal("12.00"), "出"), (_at(29, "10:00:00"), Decimal("13.00"), "出")])
    return _book(CARD, rows), _book(ACCOUNT, [(at + DAY if at == asked else at, *rest) for at, *rest in rows]), len(rows)


def _settled():
    assert account_identity.wait_idle(60)


def _packed(*prints):
    """One archive of several files, so that one import holds them."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for number, raw in enumerate(prints, 1):
            archive.writestr(f"{number}.csv", raw)
    return out.getvalue()


def _bring(client, case, raw, name="synthetic.csv"):
    found = _commit(client, case, preview(client, case, raw, name))
    _settled()
    return found


def _shown(client, case, amount="44.40"):
    """The days on which a payment of this amount counts in the list; its other print stays listed as folded."""
    rows = [row for row in client.get(f"/api/v1/cases/{case}/flows", params={"page_size": 200}).raise_for_status().json()["items"] if row["amount"] == amount]
    assert len(rows) == db.q_raw("select count(*) n from effective_flows where case_id=? and amount=?", [case, amount])[0]["n"]
    return [row["trade_time"][:10] for row in rows if row["same_side_role"] != "folded"]


def _listed(client, case):
    return client.get(f"/api/v1/cases/{case}/date-questions").raise_for_status().json()["items"]


def _say(client, case, item, value, place=None):
    row = place or item
    return client.post(f"/api/v1/cases/{case}/imports/{row['source_id']}/answers", json={"answers": [
        {"member_path": row["member_path"], "source_row": row["source_row"], "field": "date", "value": value}]})


def _open(case):
    return [item["field"] for item in source_ledger.open_questions(case)]


@pytest.mark.parametrize("order", [1, -1], ids=["as made", "turned"])
def test_the_user_chooses_the_day_and_takes_it_back(client, make_case, order):
    early, late, count = _both()
    case = make_case("the day")
    for raw in (early, late)[::order]:
        _bring(client, case, raw)
    [item] = _listed(client, case)
    assert (item["value"], item["counted_as"], item["amount"], item["clock"]) == (None, EARLY, "44.40", "23:59:59")
    assert [(row["day"], row["answerable"]) for row in item["days"]] == [(EARLY, True), (LATE, True)]
    assert len({row["source_id"] for row in item["days"]}) == 2
    assert "交易日期待判定" in source_ledger.question_export_note(case)
    stats = lambda: client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    before = stats()
    assert before["date_rows"] == {"waiting": 1, "answered": 0}
    for value, day in ((LATE, LATE), (EARLY, EARLY), (LATE, LATE), (None, EARLY)):
        _say(client, case, item, value).raise_for_status()
        [item] = _listed(client, case)
        assert (item["value"], item["counted_as"]) == (value, day)
        assert _shown(client, case) == [day] and _count(client, case) == count
        assert _open(case) == ([] if value else ["date"])
        now = stats()
        assert now["date_rows"] == {"waiting": int(value is None), "answered": int(value is not None)}
        assert now["amount_totals"] == before["amount_totals"] and now["funds"] == before["funds"]
        # One answer is kept, at the row that prints its day.
        assert [told["value"] for found in posting_days.answers(case).values() for told in found] == ([value] if value else [])
    assert _say(client, case, item, "2024-03-24").status_code == 409
    assert _say(client, case, item, "23 March").status_code == 422


def _withdraw(client, case, found):
    client.delete(f"/api/v1/cases/{case}/sources/{found['import_id']}/operation", params={"expected_batch_id": str(found["result"]["batch_id"])}).raise_for_status()
    _settled()


def _asked(client, make_case, name, extra=()):
    early, late, count = _both(extra)
    case = make_case(name)
    first, second = (_bring(client, case, raw) for raw in (early, late))
    [item] = _listed(client, case)
    return case, first, second, item, count, (early, late)


def test_the_answer_survives_a_clean_rebuild_and_a_package_and_can_be_changed_there(client, make_case):
    case, _, _, item, count, _ = _asked(client, make_case, "kept")
    _say(client, case, item, LATE).raise_for_status()
    with db.case_transaction(case):
        evidence_resolution.rebuild(case)
        event_resolution.rebuild(case, force_full=True)
    _settled()
    assert _shown(client, case) == [LATE] and not _open(case)
    _, restored = export_import(client, case)
    _settled()
    restored = int(restored)
    for value, day in ((None, EARLY), (LATE, LATE), (EARLY, EARLY)):
        [item] = _listed(client, restored)
        assert (item["value"], item["counted_as"]) == ((LATE, LATE) if value is None else (None, EARLY) if value == LATE else (LATE, LATE))
        assert _shown(client, restored) == [item["counted_as"]] and _count(client, restored) == count
        _say(client, restored, item, value).raise_for_status()
        assert _shown(client, restored) == [day]
    assert _shown(client, case) == [LATE]


def test_the_question_is_open_again_once_the_file_of_the_day_chosen_is_gone(client, make_case):
    case, _, second, item, count, (_, late) = _asked(client, make_case, "withdrawn")
    _say(client, case, item, LATE).raise_for_status()
    _withdraw(client, case, second)
    assert _shown(client, case) == [EARLY] and _count(client, case) == count and not _listed(client, case) and not _open(case)
    _bring(client, case, late)   # The same file once more states the day, not what was said of the former one.
    [item] = _listed(client, case)
    assert item["value"] is None and _open(case) == ["date"] and _count(client, case) == count


def test_the_answer_stands_when_the_other_file_is_withdrawn_and_comes_back(client, make_case):
    case, first, _, item, count, (early, _) = _asked(client, make_case, "other withdrawn")
    _say(client, case, item, LATE).raise_for_status()
    _withdraw(client, case, first)
    assert _shown(client, case) == [LATE] and _count(client, case) == count
    _bring(client, case, early)
    [item] = _listed(client, case)
    assert (item["value"], item["counted_as"]) == (LATE, LATE) and _count(client, case) == count


def test_the_card_of_the_record_and_the_canvas_ask_and_follow_the_answer(client, make_case):
    case, _, _, item, _, _ = _asked(client, make_case, "card")
    db.x("insert into tracked_flows(case_id,canvas_id,flow_id) select case_id,0,id from flows where case_id=? on conflict do nothing", [case])

    def dots():
        return [edge["direction_question"]["count"] for edge in client.get("/api/graph", params={"case_id": case}).json()["edges"] if edge.get("direction_question")]

    def card(flow):
        review = client.get(f"/api/context/{flow}", params={"case_id": case, "review": True}).raise_for_status().json()["review"]["token"]
        return client.get(f"/api/context/{flow}/record/{flow}", params={"case_id": case}, headers={"X-FundsTrace-Review": review}).raise_for_status().json()

    flows = [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=44.40 order by trade_time", [case])]
    assert dots() == [1]
    for flow in flows:   # Either print of the payment opens the question, with both original rows.
        shown = card(flow)
        assert EARLY in shown["message"] and LATE in shown["message"]
        asked = shown["question"]
        assert (asked["field"], asked["value"], asked["candidates"]) == ("date", None, [EARLY, LATE])
        assert [(row["day"], row["source_row"]) for row in asked["days"]] == [(row["day"], row["source_row"]) for row in item["days"]]
    _say(client, case, asked, LATE).raise_for_status()
    assert not dots()
    shown = card(flows[1])
    assert shown["question"]["value"] == LATE and "按你的认定" in shown["message"]
    _say(client, case, shown["question"], None).raise_for_status()
    assert dots() == [1]


def test_balances_that_come_to_prove_a_day_go_before_what_was_said(client, make_case):
    """A third print of the book lists a payment of the 23rd that closes with the later day alone."""
    early, late, count = _both()
    between = [(_at(23, "08:00:00"), Decimal("5.00"), "出")]
    full_early, full_late, more = _both(between)
    case = make_case("proven later")
    for raw in (full_early, full_late):
        _bring(client, case, raw)
    assert not _listed(client, case) and not _open(case)
    shown = _shown(client, case)
    assert shown == [EARLY] and _count(client, case) == more


NOON = _at(22, "12:00:00")


def _two(shifted=(NOON, NOON + timedelta(hours=1)), alike=()):
    """Two payments that follow each other, each dated a day later by the second print; ``alike``: those the first dates so too."""
    rows = _rows([(shifted[0], Decimal("44.40"), "出"), (shifted[1], Decimal("55.50"), "出"),
                  (_at(25, "10:00:00"), Decimal("12.00"), "出"), (_at(29, "10:00:00"), Decimal("13.00"), "出")])
    return [_book(CARD, [(at + DAY if at in alike else at, *rest) for at, *rest in rows]),
            _book(ACCOUNT, [(at + DAY if at in shifted else at, *rest) for at, *rest in rows])], len(rows)


def _day_of(client, case, amount):
    [day] = _shown(client, case, amount)
    return day


def test_the_payment_that_follows_has_the_day_the_answer_leaves_it(client, make_case):
    (early, late), count = _two()
    case, stated = make_case("one answered"), make_case("one stated")
    for raw in (early, late):
        _bring(client, case, raw)
    for raw in _two(alike=(NOON,))[0]:
        _bring(client, stated, raw)
    assert {item["amount"] for item in _listed(client, case)} == {"44.40", "55.50"} and not _listed(client, stated)
    both = {item["amount"]: item for item in _listed(client, case)}
    _say(client, case, both["44.40"], LATE).raise_for_status()
    assert [_day_of(client, one, amount) for one in (case, stated) for amount in ("44.40", "55.50")] == [LATE] * 4
    assert [item["amount"] for item in _listed(client, case)] == ["44.40"] and not _open(case) and _count(client, case) == count
    # The balances leave the other no second day now.
    assert _say(client, case, both["55.50"], EARLY).status_code == 409 and _day_of(client, case, "55.50") == LATE
    _say(client, case, both["44.40"], None).raise_for_status()
    assert len(_listed(client, case)) == 2 and _open(case) == ["date", "date"]
    _say(client, case, both["55.50"], EARLY).raise_for_status()
    assert [_day_of(client, case, amount) for amount in ("44.40", "55.50")] == [EARLY] * 2 and not _open(case)


def test_an_answer_leaves_a_neighbour_open_where_both_its_days_still_close(client, make_case):
    """44.40 of the 21st, 55.50 and 66.60 of the next night. With 55.50 on the 23rd, 66.60 is there too, and nothing stands between the days of 44.40."""
    asked = [(_at(21, "14:00:00"), Decimal("44.40"), "出"), (_at(22, "01:22:00"), Decimal("55.50"), "出"), (_at(22, "04:30:00"), Decimal("66.60"), "出")]
    rows, moved = _rows([*asked, (_at(25, "10:00:00"), Decimal("12.00"), "出")]), {at for at, *_ in asked}
    case = make_case("a neighbour")
    for raw in (_book(CARD, rows), _book(ACCOUNT, [(at + DAY if at in moved else at, *rest) for at, *rest in rows])):
        _bring(client, case, raw)
    items = {item["amount"]: item for item in _listed(client, case)}
    assert len(items) == 3
    _say(client, case, items["55.50"], LATE).raise_for_status()
    assert _day_of(client, case, "66.60") == LATE and {item["amount"] for item in _listed(client, case) if item["value"] is None} == {"44.40"}
    for day in ("2024-03-21", "2024-03-22"):
        _say(client, case, items["44.40"], day).raise_for_status()
        assert [_day_of(client, case, amount) for amount in items] == [{"44.40": day}.get(amount, LATE) for amount in items] and not _open(case)


def test_an_answer_goes_against_no_balance_in_the_evening_either(client, make_case):
    raws, count = _two((_at(22, "20:37:00"), _at(22, "23:37:00")))
    case = make_case("evening")
    for raw in raws:
        _bring(client, case, raw)
    first = next(item for item in _listed(client, case) if item["amount"] == "44.40")
    _say(client, case, first, LATE).raise_for_status()
    [second] = [item for item in _listed(client, case) if item["amount"] == "55.50"]
    assert _say(client, case, second, EARLY).status_code == 409 and _day_of(client, case, "55.50") == LATE
    _say(client, case, second, LATE).raise_for_status()
    assert not _open(case) and _count(client, case) == count


def test_a_day_that_leaves_a_gap_behind_is_no_second_one():
    """44.40 out at the end of the 22nd and back in on the 23rd, the last row: after that row the payment would close too, but not the row."""
    agreed = [(_at(22, "09:00:00"), 110, 100, "before"), (_at(23, "09:35:00"), 60, 100, "back")]
    days = [_at(22, "23:59:59"), _at(23, "23:59:59")]
    assert posting_days._sides(agreed, {"out": (days, 100, 60)}) == ({"out": [0]}, set())
    assert posting_days._read(agreed, {"out": (days, 100, 60)}) == {"out": (days[0], posting_days.CHAIN, days[:1])}
    # Without the row that comes back both close.
    assert posting_days._sides(agreed[:1], {"out": (days, 100, 60)}) == ({"out": [0, 1]}, set())


def test_one_request_gives_a_payment_one_day(client, make_case):
    early, late, count = _both()
    case = make_case("one file")
    _bring(client, case, _packed(early, late), "两份.zip")
    [item] = _listed(client, case)
    days = [{"member_path": row["member_path"], "source_row": row["source_row"], "field": "date", "value": row["day"]} for row in item["days"]]
    assert client.post(f"/api/v1/cases/{case}/imports/{item['source_id']}/answers", json={"answers": days}).status_code == 422
    assert not posting_days.answers(case) and _open(case) == ["date"] and _count(client, case) == count


def test_two_answers_the_balances_do_not_allow_together_are_refused(client, make_case):
    raws, count = _two()
    case = make_case("against each other")
    _bring(client, case, _packed(*raws), "两份.zip")
    both = {item["amount"]: item for item in _listed(client, case)}
    given = [{"member_path": item["member_path"], "source_row": item["source_row"], "field": "date", "value": day}
             for item, day in ((both["44.40"], LATE), (both["55.50"], EARLY))]
    assert client.post(f"/api/v1/cases/{case}/imports/{both['44.40']['source_id']}/answers", json={"answers": given}).status_code == 409
    assert not posting_days.answers(case) and len(_listed(client, case)) == 2 and _count(client, case) == count


def test_a_day_holds_the_payment_only_where_it_is_shown(client, make_case):
    """Also while the day is asked, and on a canvas that holds one of the two prints."""
    early, late, _ = _both()
    case = make_case("a day's list")
    for raw in (early, late):
        _bring(client, case, raw)
    [item] = _listed(client, case)
    prints = [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=44.40 order by trade_time", [case])]

    def listed(day):
        found = client.get(f"/api/v1/cases/{case}/flows", params={"page_size": 200, "time_from": day, "time_to": day}).raise_for_status().json()
        return found["cnt"]

    def drawn(**view):
        edges = client.get("/api/graph", params={"case_id": case, **view}).raise_for_status().json()["edges"]
        return [(edge["cnt"], edge["tmin"][:10], edge["tmax"][:10]) for edge in edges]

    def played(day):
        body = {"case_id": case, "canvas_id": 0, "scope": "all", "start": f"{day}T00:00:00", "end": f"{day}T23:59:59"}
        found = client.post("/api/graph/view", json=body).raise_for_status().json()["edges"]
        return sum(edge["cnt"] for edge in found)

    for tracked in (prints[:1], prints[1:], prints):
        db.x("delete from tracked_flows where case_id=?", [case])
        db.x("insert into tracked_flows(case_id,canvas_id,flow_id) select ?,0,unnest(?::bigint[])", [case, tracked])
        for value, day, other in ((None, EARLY, LATE), (LATE, LATE, EARLY), (EARLY, EARLY, LATE)):
            _say(client, case, item, value).raise_for_status()
            assert (listed(day), listed(other)) == (1, 0), (value, tracked)
            assert drawn() == [(1, day, day)] and (played(day), played(other)) == (1, 0), (value, tracked)
            book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case}).raise_for_status().content))
            written = {name: {day for row in book[name].iter_rows(values_only=True) for day in (EARLY, LATE) if day in " ".join(map(str, row))}
                       for name in ("追踪流水", "待调取账号", "原始账簿观察")}
            # The sheet of the original rows alone keeps what each file prints.
            assert written == {"追踪流水": {day}, "待调取账号": {day}, "原始账簿观察": {(EARLY, LATE)[prints.index(flow)] for flow in tracked}}, (value, tracked)


def test_any_of_three_days_can_be_chosen(client, make_case):
    at, rows, files = _three((CARD, ACCOUNT, CARD))
    case = make_case("three days")
    for raw in files:
        _bring(client, case, raw)
    [item] = _listed(client, case)
    days = [f"{at + place * DAY:%Y-%m-%d}" for place in range(3)]
    assert sorted({row["day"] for row in item["days"] if row["answerable"]}) == days
    for day in (days[2], days[1], days[0]):
        _say(client, case, item, day).raise_for_status()
        assert _shown(client, case) == [day] and not _open(case) and _count(client, case) == len(rows)
        found = [client.get(f"/api/v1/cases/{case}/flows", params={"page_size": 200, "time_from": one, "time_to": one}).raise_for_status().json()["cnt"]
                 for one in days]
        assert found == [int(one == day) for one in days]
    _say(client, case, item, None).raise_for_status()
    assert _open(case) == ["date"]
