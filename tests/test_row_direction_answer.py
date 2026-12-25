"""A row whose direction its original leaves open counts once the user says in or out, and only then.

The answer is given for one original row, is changed and taken back at will, and stays through a new reading of the
file and a case package. All values are synthetic.
"""
import json
import time
from decimal import Decimal

import pytest

from app import source_ledger
from app.services import imports, upgrade_reread
from test_cross_source_support import register
from test_upgrade_reread import upgrade_amounts

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种,交易流水号,摘要"
OWN, OTHER = "6222000000000018", "6222000000000026"


def line(day, flag, amount, balance=""):
    return f"2026-03-0{day} 10:00:00,{OWN},合成甲,{OTHER},合成乙,{flag},{amount},{balance},CNY,SYN{day},转账"


def table(*rows):
    return "\n".join((HEAD, line(1, "进", "100.00"), *rows, line(9, "出", "20.00"), "")).encode()


OPEN = {"no direction": line(2, "", "50.00"), "unknown flag": line(2, "x", "50.00"), "minus against the flag": line(2, "进", "-50.00")}


@pytest.fixture
def opened(client, make_case):
    def load(content, name="a.csv"):
        case = int(make_case(f"SYN answer {name} {time.monotonic_ns()}"))
        register(client, case, (name, content))
        return case
    return load


def source(database, case):
    return database.q_raw("select source_id from import_source_operations where case_id=? and active", [case])[0]["source_id"]


def ask(client, database, case, direction, row=3, member="table.csv"):
    return client.post(f"/api/v1/cases/{case}/imports/{source(database, case)}/row-directions",
                       json={"rows": [{"member_path": member, "source_row": row, "direction": direction}]})


def settle(client, database, case, direction, **place):
    started = ask(client, database, case, direction, **place)
    assert started.status_code == 200, started.text
    new = started.json()["import_id"]
    for _ in range(600):
        [job] = database.q_raw("select stage,error_code from import_sessions where import_id=?", [new])
        if job["stage"] in ("done", "error"):
            break
        time.sleep(0.05)
    assert (job["stage"], job["error_code"]) == ("done", None)
    assert source(database, case) == new
    return new


def state(client, database, case):
    """The counted rows, what the canvas would read, and what is still asked."""
    flows = sorted((row["payer_account"] == OWN, str(row["amount"])) for row in database.q_raw(
        "select payer_account,amount from effective_flows where case_id=?", [case]))
    stats = client.get("/api/stats", params={"case_id": case}).json()
    assert stats["flows"] == len(flows)
    return flows, len(source_ledger.open_questions(case))


BASE = [(False, "100.00"), (True, "20.00")]


@pytest.mark.parametrize("kind", OPEN)
def test_an_open_row_counts_as_the_user_says_until_he_takes_it_back(client, database, opened, kind):
    case = opened(table(OPEN[kind]))
    assert state(client, database, case) == (BASE, 1)
    for way, out in (("in", False), ("out", True), ("in", False)):
        settle(client, database, case, way)
        assert state(client, database, case) == (sorted([*BASE, (out, "50.00")]), 0)
        # The counted record still stands on its own original row.
        [row] = database.q_raw("""select r.source_row,r.details_json from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
            where f.case_id=? and f.amount=50""", [case])
        assert row["source_row"] == 3 and json.loads(json.loads(row["details_json"])["row_direction_answer"])["direction"] == way
        assert ask(client, database, case, way).status_code == 409  # nothing to change
    settle(client, database, case, None)
    assert state(client, database, case) == (BASE, 1)


def test_a_row_its_original_settles_takes_no_answer(client, database, opened):
    case = opened("\n".join((HEAD, line(1, "进", "100.00", "100.00"), line(2, "", "50.00", "50.00"), line(3, "出", "20.00", "30.00"), "")).encode())
    before = state(client, database, case)
    assert before[1] == 0
    for row in (2, 3, 4, 99):
        refused = ask(client, database, case, "in", row=row)
        assert refused.status_code == 409 and "row_direction_settled" in refused.text, refused.text
    assert state(client, database, case) == before


def test_one_answer_leaves_the_other_rows_open(client, database, opened):
    case = opened(table(line(2, "", "50.00"), line(3, "", "70.00")))
    assert state(client, database, case) == (BASE, 2)
    settle(client, database, case, "in", row=4)
    assert state(client, database, case) == (sorted([*BASE, (False, "70.00")]), 1)
    settle(client, database, case, "out", row=3)
    assert state(client, database, case) == (sorted([*BASE, (False, "70.00"), (True, "50.00")]), 0)
    settle(client, database, case, None, row=4)
    assert state(client, database, case) == (sorted([*BASE, (True, "50.00")]), 1)


def test_an_answer_stays_through_a_case_package(client, database, opened):
    case = opened(table(OPEN["minus against the flag"]))
    settle(client, database, case, "out")
    package = client.get(f"/api/cases/{case}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert state(client, database, int(restored.json()["case_id"])) == (sorted([*BASE, (True, "50.00")]), 0)


def test_an_answer_stays_through_a_new_reading_of_the_file(client, database, opened, monkeypatch):
    case = opened(table(OPEN["no direction"]))
    settle(client, database, case, "in")
    old = source(database, case)
    upgrade_amounts(monkeypatch, {("amount", Decimal("100.00")): Decimal("110.00")})
    outcome = upgrade_reread.reread_case(case)
    assert source(database, case) != old, outcome
    assert state(client, database, case) == ([(False, "110.00"), (False, "50.00"), (True, "20.00")], 0)
    settle(client, database, case, "out")
    assert state(client, database, case) == ([(False, "110.00"), (True, "20.00"), (True, "50.00")], 0)
