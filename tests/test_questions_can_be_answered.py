"""Every question about a row that counts, or is held, can be answered where its dot is and in the list of open rows."""
import ast
from pathlib import Path
import re

import pytest

from app import source_ledger
from app.services import import_answers
from test_cross_source_support import register
from test_row_direction_answer import source, waited

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,交易金额,币种,余额,交易流水号,摘要\n"
A, B = "6217000000001110001", "6217000000002220002"
# No column says income or expense: the sign does, and no balance proves what the plus means for the rows without one.
SIGNED = [("2041-03-01 09:00:00", "500.00", "CNY", "9500.00"), ("2041-03-02 09:00:00", "-300.00", "CNY", "9200.00"),
          ("2041-03-03 09:00:00", "250.00", "CNY", ""), ("2041-03-04 09:00:00", "100.00", "CNY", "")]
DOLLARS = [("2041-04-01 09:00:00", "70.00", "USD", "870.00"), ("2041-04-02 09:00:00", "-20.00", "USD", "850.00"),
           ("2041-04-03 09:00:00", "40.00", "USD", ""), ("2041-04-04 09:00:00", "30.00", "USD", "")]


def _table(rows):
    return (HEAD + "".join(f"{time},{A},合成甲,{B},合成乙,{amount},{unit},{balance},S{number},货款\n"
                           for number, (time, amount, unit, balance) in enumerate(rows, 1))).encode()


def _ways(database, case):
    return {str(row["amount"]): "out" if row["self_account"] == row["payer_account"] else "in" for row in database.q_raw(
        "select amount,self_account,payer_account from effective_flows where case_id=?", [case])}


def _flow(database, case, amount):
    return database.q_raw("select id from effective_flows where case_id=? and amount=?", [case, amount])[0]["id"]


def _listed(client, case):
    page = client.get(f"/api/v1/cases/{case}/row-directions")
    assert page.status_code == 200, page.text
    return {(item["source_row"], item["direction"]): item for item in page.json()["items"]}


def _card(client, database, case, amount):
    flow = _flow(database, case, amount)
    return client.get(f"/api/context/{flow}", params={"case_id": case, "review": True}).json(), flow


def _record(client, database, case, amount):
    """What the dot of this record opens on the canvas."""
    card, flow = _card(client, database, case, amount)
    return client.get(f"/api/context/{flow}/record/{flow}", params={"case_id": case},
                      headers={"X-FundsTrace-Review": card["review"]["token"]}).json()


def _answer(client, database, case, asked, value):
    started = client.post(f"/api/v1/cases/{case}/imports/{asked['source_id']}/answers", json={"answers": [
        {**{key: asked[key] for key in ("member_path", "source_row", "field")}, "value": value}]})
    assert started.status_code == 200, started.text
    assert waited(database, started.json()["import_id"])["stage"] == "done"


def _dots(client, database, case):
    ids = {row["id"]: str(row["amount"]) for row in database.q_raw("select id,amount from flows where case_id=?", [case])}
    return sorted(ids[int(flow)] for edge in client.get("/api/graph", params={"case_id": case}).json()["edges"] for flow in (edge.get("direction_question") or {}).get("ids", ()))


def test_a_sign_nobody_can_prove_is_answered_at_its_dot_and_in_the_list(client, database, make_case):
    case = make_case("SYN signs")
    register(client, case, ("s.csv", _table(SIGNED)))
    database.x("insert into tracked_flows(case_id,canvas_id,flow_id) select case_id,0,id from flows where case_id=? on conflict do nothing", [case])
    before = _ways(database, case)
    assert before == {"500.00": "in", "300.00": "out", "250.00": "in", "100.00": "in"}
    # The row that rests on the same sign is open as well, and says which row it goes by.
    assert _dots(client, database, case) == ["100.00", "250.00", "500.00"]
    follows = _record(client, database, case, "100.00")
    assert "原第 4 行" in follows["message"] and "待判定" in follows["message"]
    asked = _record(client, database, case, "250.00")["question"]
    assert asked == {"source_id": source(database, case), "member_path": "table.csv", "source_row": 4, "field": "direction",
                     "value": None, "candidates": ["in", "out"], "counted_as": "in", "covers": 1, "currency": None}
    assert follows["question"] == asked
    assert "question" not in _record(client, database, case, "300.00")
    listed = _listed(client, case)
    assert set(listed) == {(2, None), (4, None)}
    row = listed[4, None]
    assert (row["counted_as"], row["covers"], row["party"]) == ("in", 1, {"account": B, "name": "合成乙"})
    assert {"heading": "交易金额", "raw": "250.00"} in row["cells"] and not source_ledger.open_rows(case)

    _answer(client, database, case, asked, "out")
    assert _ways(database, case) == {**before, "250.00": "out", "100.00": "out"}
    assert _dots(client, database, case) == ["500.00"]
    listed = _listed(client, case)
    assert set(listed) == {(2, None), (4, "out")}
    assert {"heading": "交易金额", "raw": "250.00"} in listed[4, "out"]["cells"]
    said = _record(client, database, case, "250.00")["question"]
    assert said["value"] == "out"
    _answer(client, database, case, said, None)
    assert _ways(database, case) == before and _dots(client, database, case) == ["100.00", "250.00", "500.00"]
    assert set(_listed(client, case)) == {(2, None), (4, None)}


def test_the_rows_of_the_trace_review_say_how_they_count_and_with_whom(client, database, make_case):
    case = make_case("SYN review")
    register(client, case, ("s.csv", _table(SIGNED)))
    fields = {row["amount"]: row["review_fields"] for row in _card(client, database, case, "300.00")[0]["rows"]}
    assert {item["counter_account"] for item in fields.values()} == {B}
    assert (fields["300.00"]["book_direction"], fields["300.00"]["book_direction_basis"]) == ("out", "amount_sign")
    for amount in ("500.00", "250.00", "100.00"):   # Counted, and not decided.
        assert (fields[amount]["book_direction"], fields[amount]["provisional_direction"]) == (None, "in")


@pytest.mark.parametrize("rows", [SIGNED + DOLLARS, DOLLARS + SIGNED], ids=["cny-first", "usd-first"])
def test_an_answer_names_its_currency_and_moves_no_row_of_another(client, database, make_case, rows):
    case = make_case("SYN currencies")
    register(client, case, ("s.csv", _table(rows)))
    before = _ways(database, case)
    yuan, dollars = (_record(client, database, case, amount)["question"] for amount in ("250.00", "40.00"))
    assert (yuan["currency"], yuan["covers"], dollars["currency"], dollars["covers"]) == ("CNY", 1, "USD", 1)
    _answer(client, database, case, dollars, "out")
    assert _ways(database, case) == {**before, "40.00": "out", "30.00": "out"}


CARRIED = f"2041-03-01 00:00:00,{A},合成甲,,,500.00,CNY,500.00,,结转\n"
HELD = (HEAD + CARRIED + f"2041-03-02 09:00:00,{A},合成甲,{B},合成乙,-300.00,CNY,200.00,S2,货款\n"
        f"2041-03-03 09:00:00,{A},合成甲,{B},合成乙,250.00,CNY,450.00,S3,货款\n").encode()
OTHER = (HEAD + f"2041-05-02 09:00:00,{A},合成甲,{B},合成乙,-7.00,CNY,93.00,T2,货款\n"
         f"2041-05-03 09:00:00,{A},合成甲,{B},合成乙,5.00,CNY,98.00,T3,货款\n").encode()


@pytest.mark.parametrize("order", [("held.csv", "other.csv"), ("other.csv", "held.csv")], ids=["held-first", "other-first"])
def test_a_row_held_as_a_balance_line_is_listed_and_settled(client, database, make_case, order):
    case = make_case("SYN held")
    for name in order:
        register(client, case, (name, {"held.csv": HELD, "other.csv": OTHER}[name]))
    before = _ways(database, case)
    assert "500.00" not in before
    items = client.get(f"/api/v1/cases/{case}/row-directions").json()["items"]
    [row] = [item for item in items if item["amount"] == "500.00"]
    assert row["source_row"] == 2 and row["row_status"]["value"] is None and "counted_as" not in row
    assert {"heading": "摘要", "raw": "结转"} in row["cells"]
    shown = client.get(f"/api/v1/cases/{case}/stats").json()
    assert shown["undecided_rows"] == [{"currency": "CNY", "count": 1, "amount": "500.00"}]
    _answer(client, database, case, {**row, "field": "status"}, "counted")
    after = _ways(database, case)
    assert {amount: way for amount, way in after.items() if amount != "500.00"} == before and "500.00" in after


ROOT = Path(__file__).resolve().parents[1]
# Asked, named and counted among the open ones, but settled by no answer yet: a further original or a corrected table does.
WITHOUT_AN_ANSWER = {"party"}


def _asked_fields():
    """The ``field`` of every question the program can register: of a row's own, and of a module that lists its questions."""
    found = {"account", "unit"}   # open_questions reads these two from the scope of a table as well
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if re.search(r"^def questions\(case_id", text, re.M):
            found |= set(re.findall(r"'(\w+)' field\b", text))
        if "table_amount_sign" not in text and path.name != "table_amount_sign.py":
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call) and (isinstance(node.func, ast.Attribute) and node.func.attr == "question" and ast.unparse(node.func.value).endswith("table_amount_sign")
                                               or path.name == "table_amount_sign.py" and isinstance(node.func, ast.Name) and node.func.id == "question"):
                given = next((word.value for word in node.keywords if word.arg == "field"), ast.Constant("direction"))
                # Of "status" if doubt else "direction" both are fields, and the condition is not.
                ways = [given.body, given.orelse] if isinstance(given, ast.IfExp) else [given]
                assert all(isinstance(way, ast.Constant) for way in ways), f"{path.name}:{node.lineno} names its field at run time"
                found |= {way.value for way in ways}
    return found


def test_every_kind_of_question_has_a_name_and_an_answer_the_pages_offer():
    asked = _asked_fields()
    assert {"direction", "status", "currency", "account", "date"} <= asked
    assert asked <= source_ledger._QUESTION_SUBJECTS.keys(), "name it, or the exports call it 原行内容"
    answered = {*import_answers.READ_AGAIN, *import_answers.FIELDS}
    assert asked - answered == WITHOUT_AN_ANSWER, "a question nobody can answer keeps its dot for ever"
    # Of a whole file that writes no currency it is another question than of a table that writes one nobody can read.
    assert set(import_answers.TABLES.values()) <= asked and "currency" in import_answers.FIELDS
    offered = "".join(path.read_text(encoding="utf-8") for path in (ROOT / "frontend/src/features").glob("*.tsx") if ".test." not in path.name)
    of_tables = set(re.findall(r"(\w+): '", re.search(r"const SUBJECTS: .*? = \{(.*?)\};", offered).group(1)))   # TableQuestions.tsx
    assert {field for field in answered - of_tables if f"field: '{field}'" not in offered} == set()
    card = re.search(r"const ROW_ANSWERS = \{(.*?)\n?\};\n", (ROOT / "static/app.js").read_text(encoding="utf-8"), re.S).group(1)
    assert set(re.findall(r"(\w+): \{ title:", card)) == {"direction", "status", "date", *import_answers.TABLES}   # What the dot of one record opens.
