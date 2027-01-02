"""The corrections of the review of 2027-01-02: an answer, a class and a contradiction reach no further than they prove.

Synthetic rows through the real import. What each row should be is written out here.
"""
import pytest

from app import db
from test_mirror_pending_groups import export_import
from test_ordinary_role_headers import _commit, preview

HEAD = "交易时间,本方账号,对方账号,交易类型,交易金额,余额,交易币种"


def line(day, own, amount, currency="CNY", balance="", kind=""):
    return f"2030-01-{day:02d} 10:00:00,{own},SYN-PEER,{kind},{amount},{balance},{currency}"


def booked(client, case, rows):
    job = _commit(client, case, preview(client, case, ("\n".join([HEAD, *rows]) + "\n").encode()))
    return job["import_id"]


def ways(case):
    return {(row["own"], row["currency"], str(row["amount"])): "out" if row["paid"] else "in" for row in db.q_raw(
        "select self_account own,coalesce(currency,'') currency,amount,payer_account=self_account paid from flows where case_id=?", [case])}


def asking(case):
    return sorted((row["source_row"], row["by"], row["asks"]) for row in db.q_raw("""select r.source_row,
        json_extract_string(r.details_json,'$.direction_asked_by') "by",contains(r.details_json,'"amount_sign_question"') asks
        from import_records r join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id and op.active
        where r.case_id=? and r.disposition='imported'""", [case]))


def answer(client, case, source_row, value):
    [source] = db.q_raw("""select distinct r.source_id,r.member_path from import_records r join import_source_operations op
        on op.case_id=r.case_id and op.source_id=r.source_id and op.active where r.case_id=? and r.source_row=?""", [case, source_row])
    response = client.post(f"/api/v1/cases/{case}/imports/{source['source_id']}/answers", json={"answers": [
        {"member_path": source["member_path"], "source_row": source_row, "field": "direction", "value": value}]})
    assert response.status_code == 200, response.text
    from test_api_v1 import poll
    started = response.json()
    poll(client, case, started.get("import_id") or source["source_id"])


CLASSED = [line(1, "SYN-B", "-5.00", kind="支出"), line(2, "SYN-B", "-6.00", kind="支出"), line(3, "SYN-B", "7.00", kind="收入")]


def test_an_answer_about_one_currency_leaves_the_proven_rows_of_another(client, make_case):
    case = make_case("answers")
    booked(client, case, [*CLASSED, line(4, "SYN-A", "30.00", "USD"), line(5, "SYN-E", "40.00", "EUR")])
    proven = {("SYN-B", "CNY", "5.00"): "out", ("SYN-B", "CNY", "6.00"): "out", ("SYN-B", "CNY", "7.00"): "in"}
    assert ways(case) == {**proven, ("SYN-A", "USD", "30.00"): "in", ("SYN-E", "EUR", "40.00"): "in"}
    # Each unproved currency asks for itself, and no proven row hangs on an answer.
    assert asking(case) == [(2, None, False), (3, None, False), (4, None, False), (5, None, True), (6, None, True)]
    answer(client, case, 5, "out")
    assert ways(case) == {**proven, ("SYN-A", "USD", "30.00"): "out", ("SYN-E", "EUR", "40.00"): "in"}


def test_two_currencies_without_any_proof_ask_apart(client, make_case):
    case = make_case("apart")
    booked(client, case, [line(1, "SYN-A", "30.00", "USD"), line(2, "SYN-B", "-5.00"), line(3, "SYN-B", "7.00")])
    assert asking(case) == [(2, None, True), (3, None, True), (4, "3", False)]
    answer(client, case, 2, "out")
    assert ways(case) == {("SYN-A", "USD", "30.00"): "out", ("SYN-B", "CNY", "5.00"): "out", ("SYN-B", "CNY", "7.00"): "in"}
    answer(client, case, 3, "in")
    assert ways(case) == {("SYN-A", "USD", "30.00"): "out", ("SYN-B", "CNY", "5.00"): "in", ("SYN-B", "CNY", "7.00"): "out"}


@pytest.mark.parametrize("newest", [False, True])
def test_equal_amounts_of_one_account_stay_apart_by_row_and_currency(client, make_case, newest):
    """Five equal payments of one account: each keeps its own source row, currency and direction. What the balances prove in
    CNY proves nothing of the equal USD rows."""
    rows = [line(1, "SYN-A", "100.00", balance="1000.00"), line(2, "SYN-A", "-30.00", balance="970.00"), line(3, "SYN-A", "-30.00", balance="940.00"),
            line(4, "SYN-A", "-30.00", "USD"), line(5, "SYN-A", "30.00", "USD"), line(6, "SYN-A", "30.00", "USD")]
    case = make_case("equal")
    booked(client, case, rows[::-1] if newest else rows)
    found = db.q_raw("""select s.source_row place,f.currency,f.amount,f.payer_account=f.self_account paid from flows f
        join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id where f.case_id=?""", [case])
    assert {(row["currency"], str(row["amount"]), "out" if row["paid"] else "in") for row in found} == {
        ("CNY", "100.00", "in"), ("CNY", "30.00", "out"), ("USD", "30.00", "out"), ("USD", "30.00", "in")}
    assert len(found) == 6 and len({row["place"] for row in found}) == 6
    assert db.q_raw("select count(*) n from fact_fold_members where case_id=?", [case]) == [{"n": 0}]
    records = {row["source_row"]: row for row in db.q_raw("""select r.source_row,contains(r.details_json,'"amount_sign_question"') asks,
        json_extract_string(r.details_json,'$.direction_asked_by') "by" from import_records r where r.case_id=? and r.disposition='imported'""", [case])}
    dollars = sorted(at for at in records if at in ({2, 3, 4} if newest else {5, 6, 7}))
    asks = [at for at in dollars if records[at]["asks"]]
    assert len(asks) >= 1 and all(records[at]["asks"] or records[at]["by"] == str(asks[0]) for at in dollars)
    assert not any(records[at]["by"] for at in records if at not in dollars)


def test_the_classes_of_one_currency_do_not_silence_another(client, make_case):
    case = make_case("classes")
    booked(client, case, [*CLASSED, line(4, "SYN-A", "30.00", "USD"), line(5, "SYN-A", "-4.00", "USD")])
    assert asking(case) == [(2, None, False), (3, None, False), (4, None, False), (5, None, True), (6, "5", False)]


def test_the_later_rows_of_an_account_are_open_with_its_first_one(client, make_case):
    """SYN-C's fall of 20.00 beside a plain 20.00 denies the convention. SYN-A asks once for both its rows, and SYN-D for itself."""
    case = make_case("denied")
    booked(client, case, [line(1, "SYN-A", "-30.00"), line(2, "SYN-A", "-31.00"), line(3, "SYN-D", "-40.00"),
                          line(4, "SYN-C", "100.00", balance="1000.00"), line(5, "SYN-C", "20.00", balance="980.00")])
    assert asking(case)[:3] == [(2, None, True), (3, "2", False), (4, None, True)]
    answer(client, case, 2, "in")
    assert {key[2]: way for key, way in ways(case).items() if key[0] in ("SYN-A", "SYN-D")} == {"30.00": "in", "31.00": "in", "40.00": "out"}


@pytest.mark.parametrize("agreeing,counts", [(2, False), (9, False), (12, True)])
def test_one_odd_row_among_many_speaks_for_itself_alone(client, make_case, agreeing, counts):
    held, rows = 1000, [line(1, "SYN-G", "100.00", balance="1000.00")]
    for place in range(agreeing):
        moved = (10 + place) * (-1 if place % 2 else 1)
        held += moved
        rows.append(line(2 + place, "SYN-G", f"{moved}.00", balance=f"{held}.00"))
    rows += [line(20, "SYN-G", "5.00", balance=f"{held - 5}.00"), line(21, "SYN-N", "1.25"), line(22, "SYN-N", "-3.00")]
    case = make_case("odd")
    booked(client, case, rows)
    found = {key[2]: way for key, way in ways(case).items() if key[0] == "SYN-N"}
    assert found == ({"1.25": "in", "3.00": "out"} if counts else {"3.00": "out"})
    assert {row for row, _, asks in asking(case) if asks} & {len(rows), len(rows) + 1}


@pytest.mark.parametrize("last", ["合计：126.00万元", ""])
def test_a_card_bill_whose_row_asks_about_its_unit_comes_back_from_its_package(client, make_case, last):
    text = "\n".join(["信用卡账单（合成）", "交易时间,本方账号,对方账号,摘要,交易金额,余额", "2030-01-01 10:00:00,SYN-CARD,SYN-SHOP,消费,75.00,75.00",
                      "2030-01-02 10:00:00,SYN-CARD,SYN-BANK,还款,-20.00,55.00", "2030-01-03 10:00:00,SYN-CARD,SYN-SHOP,消费,31.00,86.00", *([last] if last else [])])
    case = make_case("bill")
    _commit(client, case, preview(client, case, (text + "\n").encode()))
    before = ways(case)
    assert len(before) == 3
    assert ways(export_import(client, case)[1]) == before
