"""Every question which way rows moved takes the user's answer: for its row, or for the whole table it stands for."""
import json
from decimal import Decimal

import pytest

from app import owed_tables, table_amount_sign as sign, table_structure_reading
from app.services import import_answers, upgrade_reread
from test_owed_tables import OWN, PLAIN, _names_the_row_that_asks, _read, _rows, _split, _truth
from test_row_direction_answer import finished, settle, source

HEAD = [f"账号：{OWN}"]


def _flagged(flag, moves=PLAIN, start="9000"):
    """A balance and 收/支 flags that ``flag`` gives each true movement."""
    left, rows = Decimal(start), []
    for day, (word, money) in enumerate(moves, 1):
        left += Decimal(money)
        rows.append([f"2026-03-{day:02d} 10:00:00", word, flag(Decimal(money)), f"{abs(Decimal(money)):.2f}", f"{left:.2f}"])
    return ["交易时间", "摘要", "收支标志", "交易金额", "余额"], rows


def _signed(moves=PLAIN, start="90000", balance=True, gap=()):
    left, rows = Decimal(start), []
    for day, (word, money) in enumerate(moves, 1):
        left += Decimal(money)
        rows.append([f"2026-03-{day:02d} 10:00:00", word, money, *([f"{left:.2f}" if day not in gap else ""] if balance else [])])
    return ["交易时间", "摘要", "交易金额", *(["余额"] if balance else [])], rows


TABLES = {
    "every flag against the balance": ([["明细"], HEAD], *_flagged(lambda money: "支出" if money > 0 else "收入"), sign.BOOK_DOUBT_REASON),
    "one flag on every row": ([["明细"], HEAD], *_flagged(lambda money: "支出"), sign.CONSTANT_REASONS["constant"]),
    "a loan's title": ([["贷款账户明细"], HEAD], *_signed(), sign.DEBT_REASON),
    "signs no balance proves": ([["明细"], HEAD], *_signed(balance=False), sign.UNPROVED_REASON),
}


def _state(database, case):
    """{original row: (way, basis, its question's reason, the row it names, what is said of it)} of what counts."""
    found = {}
    for row in database.q_raw("""select r.source_row,r.details_json,f.payee_account from import_records r
            join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
            join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            join flows f on f.case_id=l.case_id and f.id=l.flow_id where r.case_id=?""", [int(case)]):
        details = json.loads(row["details_json"])
        found[row["source_row"]] = ("in" if row["payee_account"] == OWN else "out", details.get("direction_basis"),
                                    json.loads(details.get(sign.QUESTION) or "{}").get("reason"), details.get(sign.DIRECTION_ASKED_BY),
                                    details.get("sign_convention"))
    return found


def _other(way):
    return {"in": "out", "out": "in"}[way]


@pytest.mark.parametrize("name", TABLES)
def test_one_answer_settles_the_table(client, database, make_case, name):
    titles, headers, rows, reason = TABLES[name]
    *_, records, case = _read(client, make_case, titles, headers, rows)
    before = _state(database, case)
    asks = next(row for row, item in before.items() if item[2] == reason)
    hangs = {row for row, item in before.items() if row != asks and (item[3] == str(asks) or item[2] == reason)}
    assert len(hangs) >= 3
    way = before[asks][0]
    for said in (way, _other(way)):
        settle(client, database, int(case), said, row=asks)
        after = _state(database, case)
        assert after.keys() == before.keys()
        assert {row: item[0] for row, item in after.items() if row in hangs | {asks}} == {
            row: item[0] if said == way else _other(item[0]) for row, item in before.items() if row in hangs | {asks}}
        assert not any(after[row][2] or after[row][3] for row in hangs | {asks}), after
        assert after[asks][4] not in {None, sign.ANSWER_CONVENTION}
        assert {row: item for row, item in after.items() if row not in hangs | {asks}} == {
            row: item for row, item in before.items() if row not in hangs | {asks}}
    settle(client, database, int(case), None, row=asks)
    assert _state(database, case) == before


@pytest.mark.parametrize("name", ["every flag against the balance", "a loan's title"])
def test_a_new_reading_of_the_file_keeps_the_answer(client, database, make_case, monkeypatch, name):
    titles, headers, rows, reason = TABLES[name]
    *_, case = _read(client, make_case, titles, headers, rows)
    before = _state(database, case)
    asks = next(row for row, item in before.items() if item[2] == reason)
    settle(client, database, int(case), _other(before[asks][0]), row=asks)
    told = _state(database, case)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    assert upgrade_reread.run_pending()["reread"] == 1
    assert _state(database, case) == told


def test_a_row_without_a_step_of_its_own_takes_an_answer_for_itself(client, database, make_case):
    headers, rows = _signed([(word, "-" + money.lstrip("-")) for word, money in PLAIN], gap={6, 7})
    *_, case = _read(client, make_case, [["账户明细"], HEAD], headers, rows)
    before = _state(database, case)
    asks = [row for row, item in before.items() if item[2] == sign.UNSEEN_REASON]
    assert len(asks) >= 2
    settle(client, database, int(case), _other(before[asks[0]][0]), row=asks[0])
    after = _state(database, case)
    assert after[asks[0]][0] == _other(before[asks[0]][0]) and not after[asks[0]][2] and {
        row: item for row, item in after.items() if row != asks[0]} == {row: item for row, item in before.items() if row != asks[0]}


def test_what_the_original_shows_stays_beside_the_answer():
    for reason in (sign.BOOK_DOUBT_REASON, sign.DEBT_REASON, sign.UNPROVED_REASON, sign.BESIDE_REASON, *sign.CONSTANT_REASONS.values(),
                   *sign.TABLE_REASONS, sign.KIND_REASON, sign.UNSEEN_REASON, sign.OTHER_CODE_REASON, *owed_tables.COUNTED.values()):
        said = sign.told_against(reason, "in")
        assert said.endswith("；由用户指定为收入") and len(said) > 20 and "已按" not in said and "暂按" not in said and "只问" not in said, said


def _say(client, database, case, row, field, value):
    return client.post(f"/api/v1/cases/{case}/imports/{source(database, int(case))}/answers", json={"answers": [
        {"member_path": "table.csv", "source_row": row, "field": field, "value": value}]})


def test_one_route_takes_a_direction_and_any_other_field(client, database, make_case, monkeypatch):
    titles, headers, rows, reason = TABLES["a loan's title"]
    *_, case = _read(client, make_case, titles, headers, rows)
    monkeypatch.setitem(import_answers.FIELDS, "colour", import_answers.Field(lambda value: value in {"red", "blue"}, lambda *place: place[-1] != 6))
    for row, field, value, status in ((5, "taste", "red", 422), (5, "colour", "green", 422), (6, "colour", "red", 409), (5, "direction", "red", 422)):
        assert _say(client, database, case, row, field, value).status_code == status
    was = _state(database, case)
    assert _say(client, database, case, 5, "colour", "red").json()["started"] is False
    assert [(item["source_row"], item["value"]) for item in import_answers.told(int(case), "colour")] == [(5, "red")] and _state(database, case) == was
    # A direction is read with the original again, and the other answer goes with it.
    asks = next(row for row, item in was.items() if item[2] == reason)
    finished(client, database, int(case), _say(client, database, case, asks, "direction", _other(was[asks][0])).json()["import_id"])
    turned = _state(database, case)
    assert turned[asks][0] == _other(was[asks][0]) and [item["value"] for item in import_answers.told(int(case), "colour")] == ["red"]
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    assert upgrade_reread.run_pending()["reread"] == 1
    assert _state(database, case) == turned and [item["value"] for item in import_answers.told(int(case), "colour")] == ["red"]
    assert _say(client, database, case, 5, "colour", None).status_code == 200 and import_answers.told(int(case), "colour") == []


def test_a_case_package_holds_a_turned_table_and_the_other_answers(client, database, make_case, monkeypatch):
    titles, headers, rows, reason = TABLES["a loan's title"]
    *_, case = _read(client, make_case, titles, headers, rows)
    monkeypatch.setitem(import_answers.FIELDS, "colour", import_answers.Field(lambda value: value == "red", lambda *place: True))
    was = _state(database, case)
    asks = next(row for row, item in was.items() if item[2] == reason)
    settle(client, database, int(case), _other(was[asks][0]), row=asks)
    assert _say(client, database, case, 5, "colour", "red").status_code == 200
    package = client.get(f"/api/cases/{case}/export")
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    other = restored.json()["case_id"]
    assert _state(database, other) == _state(database, case)
    assert [(item["source_row"], item["value"]) for item in import_answers.told(int(other), "colour")] == [(5, "red")]
    # A package that states something else there is refused.
    database.x("update import_records set details_json=json_merge_patch(details_json,'{\"user_answers\":\"red\"}') where case_id=? and source_row=5", [case])
    broken = client.get(f"/api/cases/{case}/export")
    assert broken.status_code != 200 or client.post("/api/cases/import", files={"file": ("b.fundcase", broken.content)}).status_code == 400


def test_whose_account_stands_above_a_ledger_is_answered_and_taken_back(client, database, make_case):
    headers, rows = _split(PLAIN, received="贷方")
    *_, records, case = _read(client, make_case, [["供应商往来明细账"], [f"开户银行：中国银行  账号：{OWN}"]], headers, rows)
    case = int(case)

    def asking(field):
        return [row["source_row"] for row in database.q_raw("""select source_row,details_json from import_records where case_id=? and source_id=?
            order by source_row""", [case, source(database, case)]) if json.loads(json.loads(row["details_json"]).get(sign.QUESTION) or "{}").get("field") == field]

    def say(value, row, status=200):
        answered = _say(client, database, case, row, "account", value)
        assert answered.status_code == status, answered.text
        if status == 200:
            finished(client, database, case, answered.json()["import_id"])

    def shown():
        items = client.get(f"/api/v1/cases/{case}/imports/{source(database, case)}/review", params={"member_path": "table.csv"}).json()["items"]
        return {item["source_row"]: item["table_account"]["value"] for item in items if "table_account" in item}
    [way], [whose], was = asking("direction"), asking("account"), _state(database, case)
    assert shown() == {whose: None}
    say("dealings", way, 409)
    say("dealings", whose)
    held = {row["source_row"]: json.loads(row["details_json"]) for row in database.q_raw(
        "select source_row,details_json from import_records where case_id=? and source_id=? and disposition='unresolved'", [case, source(database, case)])}
    assert len(held) == len(PLAIN) and all("不是本方的" in item["reason"] and sign.QUESTION not in item for item in held.values())
    assert client.get(f"/api/v1/cases/{case}/row-directions").json()["total"] == 0 and shown() == {whose: "dealings"}
    say("dealings", whose, 409)
    say(None, whose)
    assert _state(database, case) == was and shown() == {whose: None}
    # Beside an answer about the direction, whichever comes first; a new reading of the file keeps both.
    say("statement", whose)
    assert asking("account") == [] and asking("direction") == [way]
    settle(client, database, case, _other(was[way][0]), row=way)
    told = _state(database, case)
    assert asking("account") == asking("direction") == [] and shown() == {whose: "statement"}
    assert {row: item[0] for row, item in told.items()} == {row: _other(item[0]) for row, item in was.items()}
    upgrade = upgrade_reread.REREAD_GENERATION
    try:
        upgrade_reread.REREAD_GENERATION = upgrade + 1
        assert upgrade_reread.run_pending()["reread"] == 1
    finally:
        upgrade_reread.REREAD_GENERATION = upgrade
    assert _state(database, case) == told and shown() == {whose: "statement"}
    say(None, whose)
    assert asking("account") and _state(database, case).keys() == told.keys()

def _debt(own, month, start, owed=True, moves=PLAIN):
    """Signed rows of one account; ``owed``: a balance that falls by what comes in."""
    left, rows = Decimal(start), []
    for day, (word, money) in enumerate(moves, 1):
        money = -Decimal(money) if owed else Decimal(money)
        left += money
        rows.append([own, f"2026-{month:02d}-{day:02d} 10:00:00", word, f"{money:.2f}", f"{left:.2f}"])
    return rows


def _ways(database, case):
    return {(row["self_account"], f"{Decimal(row['amount']):.2f}"): "in" if row["payee_account"] == row["self_account"] else "out"
            for row in database.q_raw("select self_account,payee_account,amount from flows where case_id=?", [int(case)])}


def test_an_answer_about_one_account_turns_no_other_account_of_its_table(client, database, make_case):
    other = "6222000000000034"
    *_, case = _read(client, make_case, [], ["账号", "交易时间", "摘要", "金额", "余额"], [*_debt(OWN, 3, "90000"), *_debt(other, 4, "9000", owed=False)])
    before, truth = _ways(database, case), _truth(PLAIN)
    asks = [row for row, item in sorted(_state(database, case).items()) if item[2]]
    assert len(asks) == 2 and asks[0] <= len(PLAIN) + 1 < asks[1]  # Each account asks once, for its own rows.
    settle(client, database, int(case), truth[f"{abs(Decimal(PLAIN[0][1])):.2f}"], row=2)
    after = _ways(database, case)
    assert all(way == truth[amount] for (own, amount), way in after.items())
    assert {key: way for key, way in after.items() if key[0] == other} == {key: way for key, way in before.items() if key[0] == other}
    assert any(item[2] for row, item in _state(database, case).items() if row > len(PLAIN) + 1)  # The other account still asks.


def test_an_answered_row_of_a_loan_asks_nothing_again(client, database, make_case):
    rows = [[*row[:3], ("支出" if Decimal(row[3]) > 0 else "收入") if at in (2, 5) else "", row[3].lstrip("-"), row[4]]
            for at, row in enumerate(_debt(OWN, 3, "90000"))]
    *_, case = _read(client, make_case, [["贷款账户明细"]], ["账号", "交易时间", "摘要", "收支标志", "金额", "余额"], rows)
    before = _state(database, case)
    asks = next(row for row, item in before.items() if item[2])
    settle(client, database, int(case), before[asks][0], row=asks)
    assert _state(database, case)[asks][2] is None


def test_what_one_account_shows_proves_nothing_of_another(client, database, make_case):
    """Wages show that the first account holds money; the second one's balance could as well be a debt, and asks."""
    other = "6222000000000034"
    paid = [("工资", "8000.10"), ("转账", "-120.40"), ("工资", "8000.35"), ("转账", "-45.00"), ("工资", "8000.70")]
    *_, case = _read(client, make_case, [], ["账号", "交易时间", "摘要", "金额", "余额"],
                     [*_debt(OWN, 3, "90000", owed=False, moves=paid), *_debt(other, 4, "9000")])
    asks = [row for row, item in sorted(_state(database, case).items()) if item[2]]
    assert len(asks) == 1 and asks[0] > len(paid) + 1


def test_one_answer_settles_every_open_account_of_a_table_and_is_taken_back_in_one_step(client, database, make_case):
    """Four accounts ask, a fifth shows wages; one of the four is answered by itself before and stays as it was said."""
    owns = [OWN, *(f"62220000000000{number}0" for number in (31, 32, 33, 34))]
    paid = [("工资", "8000.10"), ("转账", "-120.40"), ("工资", "8000.35"), ("转账", "-45.00"), ("工资", "8000.70")]
    few = PLAIN[:4]
    rows = [row for at, own in enumerate(owns) for row in _debt(own, at + 1, f"{9000 * (at + 1)}", owed=at < 4, moves=few if at < 4 else paid)]
    *_, case = _read(client, make_case, [], ["账号", "交易时间", "摘要", "金额", "余额"], rows)
    case = int(case)

    def shown():
        items = client.get(f"/api/v1/cases/{case}/imports/{source(database, case)}/review", params={"member_path": "table.csv"}).json()["items"]
        return {item["source_row"]: (item["row_direction"]["direction"], item["row_direction"].get("accounts")) for item in items if "row_direction" in item}

    def say(row, value, accounts, status=200):
        said = client.post(f"/api/v1/cases/{case}/imports/{source(database, case)}/answers", json={
            "answers": [{"member_path": "table.csv", "source_row": row, "field": "direction", "value": value}], "accounts": accounts})
        assert said.status_code == status, said.text
        if status == 200:
            finished(client, database, case, said.json()["import_id"])
    first = _ways(database, case)
    asks = sorted(shown())
    assert shown() == {row: (None, 4) for row in asks} and len(asks) == 4
    settle(client, database, case, first[owns[0], "500.10"], row=asks[0])  # Held, as it was read.
    before, truth = _ways(database, case), _truth(few)
    assert {row: item for row, item in shown().items() if item[1]} == {row: (None, 3) for row in asks[1:]}
    say(asks[1], truth["500.10"], 4, 409)  # The user saw another number of accounts.
    say(asks[1], truth["500.10"], 3)
    after = _ways(database, case)
    assert all(way == truth[amount] for (own, amount), way in after.items() if own in owns[1:4])
    assert {key: way for key, way in after.items() if key[0] in (owns[0], owns[4])} == {key: way for key, way in before.items() if key[0] in (owns[0], owns[4])}
    assert {row: item for row, item in shown().items() if row in asks[1:]} == {row: (truth["500.10"], 3) for row in asks[1:]}
    say(asks[2], None, 3)
    assert _ways(database, case) == before and {row: item for row, item in shown().items() if item[1]} == {row: (None, 3) for row in asks[1:]}


def _before_and_after(month=3, start="90000"):
    """One balance before and one after each payment: they say which way it moved only where money is held."""
    left, rows = Decimal(start), []
    for day, (word, money) in enumerate(PLAIN[:6], 1):
        before, left = left, left + Decimal(money)
        rows.append([OWN, f"2026-{month:02d}-{day:02d} 10:00:00", word, f"{abs(Decimal(money)):.2f}", f"{before:.2f}", f"{left:.2f}"])
    return rows


@pytest.mark.parametrize("title", ["欠款明细", "贷款账户明细"])
def test_a_loan_with_the_balances_before_and_after_takes_both_answers(client, database, make_case, title):
    *_, case = _read(client, make_case, [[title]], ["账号", "交易时间", "摘要", "交易金额", "交易前账面余额", "交易后账面余额"], _before_and_after())
    case, ways = int(case), lambda of: [item[0] for _, item in sorted(_state(database, of).items())]
    before = _state(database, case)
    [asks] = [row for row, item in before.items() if item[2] == sign.DEBT_REASON]
    settle(client, database, case, before[asks][0], row=asks)
    assert ways(case) == [item[0] for _, item in sorted(before.items())] and not any(item[2] for item in _state(database, case).values())
    settle(client, database, case, _other(before[asks][0]), row=asks)
    assert ways(case) == [_other(item[0]) for _, item in sorted(before.items())] and not any(item[2] for item in _state(database, case).values())
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", client.get(f"/api/cases/{case}/export").content)})
    assert restored.status_code == 200, restored.text
    assert _state(database, restored.json()["case_id"]) == _state(database, case)
    settle(client, database, case, None, row=asks)
    assert _state(database, case) == before


def test_an_answered_loan_with_one_pair_that_does_not_close_is_restored(client, database, make_case):
    rows = _before_and_after()
    rows[2][4] = "1.00"
    *_, case = _read(client, make_case, [["欠款明细"]], ["账号", "交易时间", "摘要", "交易金额", "交易前账面余额", "交易后账面余额"], rows)
    before = _state(database, int(case))
    asks = next(row for row, item in sorted(before.items()) if item[2] == sign.DEBT_REASON)
    settle(client, database, int(case), _other(before[asks][0]), row=asks)
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", client.get(f"/api/cases/{case}/export").content)})
    assert restored.status_code == 200, restored.text
    assert (after := _state(database, restored.json()["case_id"])) == _state(database, case)
    assert all(after[row][0] == _other(item[0]) for row, item in before.items() if row != 5), after


@pytest.mark.parametrize("cells,kind", [
    (["对公活期存款明细", "户名：某小额贷款有限公司"], "held"), (["对公活期存款明细", "户名", "某小额贷款有限公司"], "held"), (["账户名称: 某小额贷款有限公司"], None),
    (["某小额贷款有限公司"], "owed"), (["户名：某小额贷款有限公司", "贷款账户明细"], "owed"), (["户名：某小额贷款有限公司贷款明细"], "owed"),
    (["对公活期存款明细", "户名：张三", "贷款账户"], "unclear")])
def test_the_name_of_the_holder_says_nothing_of_the_balance(cells, kind):
    with table_structure_reading.reading(True):
        assert sign.balance_kind(cells) == kind
