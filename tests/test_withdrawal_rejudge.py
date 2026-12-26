"""After a withdrawal the case counts as if only the files that remain had ever been imported.

A file imported beside the withdrawn one took a balance, a number or a direction from it, or waited because of it. All
values are synthetic.
"""
import json
import time
from itertools import permutations

import pytest

from app import funds_projection, source_ledger
from app.services import imports
from test_cross_source_support import register
from test_row_direction_answer import settle

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种,交易流水号,摘要"
OWN, SHOP, PAYER = "6222000000000018", "6222000000000026", "6222000000000042"
SERIAL = "2030060{}100000000001".format


def line(day, flag, amount, balance, other=SHOP, clock="10:00:00", number=None, text="转账"):
    return f"2030-06-0{day} {clock},{OWN},合成甲,{other},合成{other[-2:]},{flag},{amount},{balance},CNY,{number or SERIAL(day)},{text}"


def table(*rows):
    return "\n".join((HEAD, *rows, "")).encode()


FIRST, LAST = line(1, "进", "5.00", "105.00", PAYER), line(9, "进", "1.00", "106.00", PAYER)
PAID, WRONG, BARE = (line(5, "出", "20.00", balance) for balance in ("85.00", "58.00", ""))
# It names a number no row has: only the balances say what it takes back.
BACK = line(5, "进", "20.00", "105.00", clock="10:06:00", number="20300605100600000003", text="冲正原交易，原流水号20300601999988887777")
FILES = {"wrong": table(FIRST, WRONG), "whole": table(FIRST, PAID), "bare": table(line(1, "进", "5.00", "", PAYER), BARE),
         "corrected": table(FIRST, PAID, LAST), "back": table(BACK, LAST)}


def imported(client, make_case, names):
    case = int(make_case(f"SYN withdrawal {time.monotonic_ns()}"))
    for name in names:
        register(client, case, (f"{name}.csv", FILES[name]))
    return case


def withdraw(client, database, case, name):
    [source] = database.q_raw("""select o.source_id,o.batch_id from import_source_operations o join import_sources i using(case_id,source_id)
        where o.case_id=? and o.active and i.filename=?""", [case, f"{name}.csv"])
    done = client.delete(f"/api/v1/cases/{case}/sources/{source['source_id']}/operation",
                         params={"expected_batch_id": str(source["batch_id"])})
    assert done.status_code == 200, done.text
    return done.json()


def shown(client, database, case):
    """What counts, and what is asked."""
    rows = database.q_raw(funds_projection.cte("""select case_id,id,amount,currency,balance from (select * from effective_flows
        where case_id=?) _funds_input""", unique=True) + """select trade_time,amount,balance,payee_account=self_account came
        from effective_flows where case_id=? and id in (select id from ordinary_facts)""", [case, case])
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    assert stats["flows"] == len(rows)
    return (sorted((str(row["trade_time"]), "in" if row["came"] else "out", str(row["amount"]), str(row["balance"])) for row in rows),
            {key: count for key, count in source_ledger.reversal_counts(case).items() if count},
            [(question["field"], question["state"]) for question in source_ledger.open_questions(case)], stats["undecided_groups"])


def sources(database, case):
    return {row["filename"]: row["source_id"] for row in database.q_raw("""select i.filename,i.source_id from import_sources i
        join import_source_operations o using(case_id,source_id) where i.case_id=? and o.active""", [case])}


@pytest.mark.parametrize("before,gone,after", [
    (("wrong", "bare"), "wrong", ("corrected",)),  # Its wrong balance told the corrected print of the payment from the bare one.
    (("wrong", "bare"), "wrong", ("corrected", "back")),
    (("wrong", "bare"), "wrong", ("back", "corrected")),
    (("wrong", "bare", "back"), "wrong", ("corrected",)),
    (("whole", "bare", "back"), "whole", ()),  # Its balance alone proved what the reversal takes back.
    (("whole", "back", "bare"), "whole", ()),
])
def test_what_only_the_withdrawn_file_stated_decides_nothing(client, database, make_case, before, gone, after):
    case = imported(client, make_case, before)
    kept = sources(database, case)
    assert "import_again" not in withdraw(client, database, case, gone)
    # The files that remain keep their registration.
    assert sources(database, case) == {name: source for name, source in kept.items() if name != f"{gone}.csv"}
    for name in after:
        register(client, case, (f"{name}.csv", FILES[name]))
    remaining = [name for name in (*before, *after) if name != gone]
    assert shown(client, database, case) == shown(client, database, imported(client, make_case, remaining))


@pytest.mark.parametrize("order", list(permutations(("wrong", "bare", "corrected"))))
def test_the_payment_counts_once_in_every_order_of_the_files_once_one_is_withdrawn(client, database, make_case, order):
    case = imported(client, make_case, order)
    withdraw(client, database, case, "wrong")
    [paid] = [row for row in shown(client, database, case)[0] if row[2] == "20.00"]
    assert paid[:2] == ("2030-06-05 10:00:00", "out") and paid[3] != "58.00"  # The first print of it books its balance.


def test_a_row_held_for_an_answer_counts_once_the_answered_file_is_gone(client, database, make_case):
    open_row, stated = line(5, "x", "33.00", ""), line(5, "出", "33.00", "")
    case = int(make_case("SYN held for an answer"))
    register(client, case, ("answered.csv", table(FIRST, open_row, LAST)))
    settle(client, database, case, "in", member="table.csv", row=3)
    register(client, case, ("stated.csv", table(line(1, "进", "5.00", "", PAYER), stated)))
    assert [row[1:3] for row in shown(client, database, case)[0] if row[2] == "33.00"] == [("in", "33.00")]
    withdraw(client, database, case, "answered")
    assert [row[1:3] for row in shown(client, database, case)[0]] == [("in", "5.00"), ("out", "33.00")]


def test_what_the_user_did_follows_the_rows_that_are_judged_again(client, database, make_case):
    case = imported(client, make_case, ("wrong", "bare"))
    [flow] = [row["id"] for row in database.q_raw("select id from flows where case_id=? and amount=20", [case])]
    assert client.post("/api/track", json={"case_id": case, "flow_ids": [flow]}).status_code == 200
    withdraw(client, database, case, "wrong")
    [now] = database.q_raw("select id,balance from flows where case_id=? and amount=20", [case])
    assert now["balance"] is None
    assert list(map(int, client.get("/api/graph", params={"case_id": case}).json()["tracked_ids"])) == [now["id"]]


def test_an_earlier_file_and_one_that_repeats_it_word_for_word_stay_as_they_are(client, database, make_case):
    case = imported(client, make_case, ("whole",))
    register(client, case, ("again.csv", FILES["whole"] + b"\n"))
    register(client, case, ("bare.csv", FILES["bare"]))
    before = database.q_raw("select id,balance from flows where case_id=? order by id", [case])
    withdraw(client, database, case, "bare")
    withdraw(client, database, case, "whole")
    assert database.q_raw("select id,balance from flows where case_id=? order by id", [case]) == before


@pytest.mark.parametrize("broken", ["original gone", "refused"])
def test_a_file_that_cannot_be_judged_again_is_named(client, database, make_case, monkeypatch, broken):
    case = imported(client, make_case, ("wrong", "bare", "back"))
    bare = sources(database, case)["bare.csv"]
    if broken == "original gone":
        [session] = database.q_raw("select suffix from import_sessions where import_id=?", [bare])
        imports._path(bare, session["suffix"]).unlink()
    else:
        read = imports._parse_committed
        monkeypatch.setattr(imports, "_parse_committed", lambda session, request: read(session, request)
                            if session["import_id"] != bare else (_ for _ in ()).throw(imports.ServiceError(409, "preview_changed", "合成")))
    assert withdraw(client, database, case, "wrong")["import_again"] == {"filenames": ["bare.csv"]}
    # The withdrawal stands, and nothing else is lost.
    assert set(sources(database, case)) == {"bare.csv", "back.csv"}
    assert [row[1:3] for row in shown(client, database, case)[0]].count(("out", "20.00")) == 1
    [session] = database.q_raw("select stage,request_json,result_json from import_sessions where import_id=?", [bare])
    assert session["stage"] == "done" and session["result_json"] and imports.UPGRADE_REREAD_KEY not in json.loads(session["request_json"])
