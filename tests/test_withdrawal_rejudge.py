"""After a withdrawal the case counts as if only the files that remain had ever been imported.

A file imported beside the withdrawn one took a balance, a number or a direction from it, or waited because of it. All
values are synthetic.
"""
import json
import threading
import time
from itertools import permutations
from types import SimpleNamespace

import pytest

from app import account_identity, funds_projection, source_ledger
from app.services import imports, upgrade_reread, withdrawal_rejudge
from test_cross_source_support import register
from test_mirror_pending_groups import decide
from test_mirror_unnamed_pending import track_all
from test_row_direction_answer import settle, waited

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
         "corrected": table(FIRST, PAID, LAST), "back": table(BACK, LAST),
         # One payment alone: nothing else in the file meets the others.
         "one bare": table(BARE), "one wrong": table(WRONG), "one corrected": table(PAID),
         "one of another": table(line(5, "出", "20.00", "", PAYER))}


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


def unjudged(client, case):
    """How many files the case statistics name as not judged again, and which ones the import records list, once the books
    of the case are compared: until then every file waits (tests/test_ledger_identity.py)."""
    assert account_identity.wait_idle(60)
    return (client.get(f"/api/v1/cases/{case}/stats").json().get("unjudged_files", 0),
            [(item["filename"], item["reason"]) for item in client.get(f"/api/v1/cases/{case}/reread").json()["needs_review"]])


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
    (("one bare", "one wrong", "one corrected"), "one wrong", ()),  # It counted beside the wrong balance, unmarked.
    (("one bare", "one of another", "one corrected"), "one of another", ()),
])
def test_what_only_the_withdrawn_file_stated_decides_nothing(client, database, make_case, before, gone, after):
    case = imported(client, make_case, before)
    kept = sources(database, case)
    assert "import_again" not in withdraw(client, database, case, gone)
    assert unjudged(client, case) == (0, [])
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


def test_a_file_waiting_with_one_account_is_found_though_another_account_counts(client, database, make_case):
    """A held row keeps no account of its own: the other account of its file must not hide it."""
    other = lambda balance: f"2030-06-03 09:00:00,{PAYER},合成丙,{SHOP},合成26,进,7.00,{balance},CNY,20300603090000000009,转账"
    files = {"answered.csv": table(FIRST, line(5, "x", "33.00", "")), "other.csv": table(other("70.00")),
             "both.csv": table(other(""), line(5, "出", "33.00", ""))}
    case, fresh = int(make_case("SYN two accounts")), int(make_case("SYN two accounts, fresh"))
    for name, content in files.items():
        register(client, case, (name, content))
        if name == "answered.csv":
            settle(client, database, case, "in", member="table.csv", row=3)
        else:
            register(client, fresh, (name, content))
    withdraw(client, database, case, "answered")
    assert shown(client, database, case) == shown(client, database, fresh)


def test_a_file_judged_again_beside_a_later_one_is_found_when_that_one_goes(client, database, make_case):
    case = imported(client, make_case, ("wrong", "bare"))
    register(client, case, ("repeated.csv", FILES["wrong"] + b"\n"))
    batches = "select o.batch_id,b.imported_at from import_source_operations o join batches b on b.case_id=o.case_id and b.id=o.batch_id where o.case_id=? and o.active order by 1"
    [_, *kept] = database.q_raw(batches, [case])
    withdraw(client, database, case, "wrong")
    assert database.q_raw(batches, [case]) == kept  # The list of files names the same batches, at their times.
    withdraw(client, database, case, "repeated")
    register(client, case, ("corrected.csv", FILES["corrected"]))
    assert shown(client, database, case) == shown(client, database, imported(client, make_case, ("bare", "corrected")))


def test_what_the_user_did_follows_the_rows_that_are_judged_again(client, database, make_case):
    case = imported(client, make_case, ("wrong", "bare"))
    [flow] = [row["id"] for row in database.q_raw("select id from flows where case_id=? and amount=20", [case])]
    assert client.post("/api/track", json={"case_id": case, "flow_ids": [flow]}).status_code == 200
    withdraw(client, database, case, "wrong")
    [now] = database.q_raw("select id,balance from flows where case_id=? and amount=20", [case])
    assert now["balance"] is None
    assert list(map(int, client.get("/api/graph", params={"case_id": case}).json()["tracked_ids"])) == [now["id"]]


def test_a_second_withdrawal_keeps_the_order_the_files_were_imported_in(client, database, make_case):
    """All files of one withdrawal are written in one transaction, whose time they must not take."""
    order = ["wrong", "bare", "corrected", "back"]
    case = imported(client, make_case, order)
    times = "select i.filename,i.imported_at from import_sources i join import_source_operations o using(case_id,source_id) where i.case_id=? and o.active order by 2"
    before = database.q_raw(times, [case])
    withdraw(client, database, case, "wrong")
    assert database.q_raw(times, [case]) == [row for row in before if row["filename"] != "wrong.csv"]
    withdraw(client, database, case, "corrected")
    assert shown(client, database, case) == shown(client, database, imported(client, make_case, ["bare", "back"]))


@pytest.mark.parametrize("verdict,counted", [("same", 1), ("separate", 2)])
def test_a_verdict_stays_where_only_the_balance_of_the_withdrawn_file_goes(client, database, make_case, verdict, counted):
    paid = lambda balance: table(f"2030-06-05 10:00:00,{OWN},合成甲,{SHOP},合成乙,出,100.00,{balance},CNY,SYNA-LOCAL-0001,货款")
    case = int(make_case(f"SYN verdict {verdict}"))
    register(client, case, ("whole.csv", paid("900.00")))
    register(client, case, ("bare.csv", paid("")))
    register(client, case, ("payee.csv", table(f"2030-06-05 10:00:30,{SHOP},合成乙,{OWN},合成甲,进,100.00,600.00,CNY,SYNB-LOCAL-0001,货款")))
    [group] = track_all(client, case)["mirror_pending"]
    assert decide(client, case, group, verdict).status_code == 200
    withdraw(client, database, case, "whole")
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == counted
    assert not track_all(client, case)["mirror_pending"]


def test_a_file_from_a_case_package_is_named(client, database, make_case):
    package = client.get(f"/api/cases/{imported(client, make_case, ('wrong', 'bare'))}/export")
    case = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)}).json()["case_id"]
    [batch] = database.q_raw("""select o.batch_id from import_source_operations o join import_sources i using(case_id,source_id)
        where o.case_id=? and i.filename='wrong.csv'""", [case])
    done = client.delete(f"/api/batches/{batch['batch_id']}", params={"case_id": case})
    assert done.status_code == 200 and done.json()["import_again"] == {"filenames": ["bare.csv"]}


def test_a_file_judged_again_before_a_case_package_is_named(client, database, make_case):
    """The package does not say beside which files its files were last judged."""
    source = imported(client, make_case, ("wrong", "bare"))
    register(client, source, ("repeated.csv", FILES["wrong"] + b"\n"))
    withdraw(client, database, source, "wrong")
    package = client.get(f"/api/cases/{source}/export")
    case = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)}).json()["case_id"]
    [batch] = database.q_raw("""select o.batch_id from import_source_operations o join import_sources i using(case_id,source_id)
        where o.case_id=? and o.active and i.filename='repeated.csv'""", [case])
    done = client.delete(f"/api/batches/{batch['batch_id']}", params={"case_id": case})
    assert done.status_code == 200 and done.json()["import_again"] == {"filenames": ["bare.csv"]}


def without_memory(client, database, make_case, monkeypatch, names=("wrong", "bare", "back")):
    case = imported(client, make_case, names)
    with monkeypatch.context() as short:
        short.setattr(withdrawal_rejudge, "_judged_again", lambda *args: (_ for _ in ()).throw(MemoryError("synthetic")))
        withdraw(client, database, case, "wrong")
    return case


def test_a_file_not_judged_again_is_listed_until_it_is_replaced_or_withdrawn(client, database, make_case, monkeypatch):
    case = without_memory(client, database, make_case, monkeypatch)
    listed = (2, [("bare.csv", upgrade_reread.UNJUDGED), ("back.csv", upgrade_reread.UNJUDGED)])
    assert unjudged(client, case) == listed
    # The next start reads nothing again and leaves the list; so does what a re-read lists of its own.
    upgrade_reread.start_background()
    upgrade_reread.wait_idle()
    assert unjudged(client, case) == listed
    with database.transaction():
        upgrade_reread._set(case, review_json="[]")
    assert unjudged(client, case) == listed
    # A re-read whose own originals were gone through says so, whatever else is listed.
    with database.transaction():
        upgrade_reread._set(case, state="review")
    assert client.get(f"/api/v1/cases/{case}/reread").json()["message"] == upgrade_reread.REVIEWED
    with database.transaction():
        upgrade_reread._set(case, state="none")
    # Its new preview, confirmed, replaces the registration.
    bare = sources(database, case)["bare.csv"]
    ready = client.post(f"/api/v1/cases/{case}/reread/sources/{bare}/preview").raise_for_status().json()
    assert unjudged(client, case) == listed  # A preview alone changes nothing.
    body = {"mode": ready["mode"], "mapping": ready["mapping"], "mark_accounts": []}
    if evidence := ready.get("ready_evidence") or ready.get("layout_review"):
        body["ready_revision"] = evidence["revision"]
    address = f"/api/v1/cases/{case}/imports/{ready['import_id']}"
    client.post(f"{address}/commit", json=body).raise_for_status()
    while (job := client.get(address).json())["stage"] not in ("done", "error"):
        time.sleep(0.05)
    assert job["stage"] == "done", job
    assert unjudged(client, case) == (1, listed[1][1:])
    withdraw(client, database, case, "back")
    assert unjudged(client, case) == (0, [])


def test_an_entry_keeps_its_reason_when_the_original_comes_back(client, database, make_case, monkeypatch):
    case = without_memory(client, database, make_case, monkeypatch)
    bare = sources(database, case)["bare.csv"]
    with database.transaction():
        upgrade_reread._set(case, review_json=json.dumps([{"source_id": bare, "filename": "bare.csv", "reason": upgrade_reread.MISSING}]))
    monkeypatch.setattr(upgrade_reread, "_restored", lambda case_id, row: [{"import_id": bare}])
    assert unjudged(client, case) == (2, [("bare.csv", upgrade_reread.RESTORED), ("bare.csv", upgrade_reread.UNJUDGED),
                                         ("back.csv", upgrade_reread.UNJUDGED)])


def test_a_later_withdrawal_that_judges_a_file_again_ends_its_entry(client, database, make_case, monkeypatch):
    case = without_memory(client, database, make_case, monkeypatch, ("wrong", "whole", "bare"))
    assert ("bare.csv", upgrade_reread.UNJUDGED) in unjudged(client, case)[1]
    assert "import_again" not in withdraw(client, database, case, "whole")
    assert unjudged(client, case) == (0, [])


def test_a_file_answered_after_another_met_it_is_withdrawn_from_that_one_too(client, database, make_case):
    """The answer registers the file anew, after the one that took its balance."""
    case = int(make_case("SYN answered later"))
    register(client, case, ("wrong.csv", table(FIRST, WRONG, line(7, "x", "33.00", "", PAYER))))
    register(client, case, ("bare.csv", FILES["bare"]))
    started = client.post(f"/api/v1/cases/{case}/imports/{sources(database, case)['wrong.csv']}/row-directions",
                          json={"rows": [{"member_path": "table.csv", "source_row": 4, "direction": "in"}]})
    assert started.status_code == 200, started.text
    assert waited(database, started.json()["import_id"]) == {"stage": "done", "error_code": None}
    withdraw(client, database, case, "wrong")
    register(client, case, ("corrected.csv", FILES["corrected"]))
    assert shown(client, database, case) == shown(client, database, imported(client, make_case, ("bare", "corrected")))


def test_originals_are_read_before_the_write_and_the_step_is_told(client, database, make_case, monkeypatch):
    """Reading takes as long as at the import: meanwhile the user goes on writing, and sees what is being read."""
    case, seen = imported(client, make_case, ("wrong", "bare")), []
    [source] = database.q_raw("""select o.source_id,o.batch_id from import_source_operations o join import_sources i using(case_id,source_id)
        where o.case_id=? and i.filename='wrong.csv'""", [case])
    operation = "00000000-0000-4000-8000-000000000001"

    def told(real, inside):
        def step(*args, **kw):
            assert bool(getattr(database._transaction_state, "depth", 0)) is inside
            seen.append(imports.withdrawal_status(operation, case, source["batch_id"], source["source_id"]))
            return real(*args, **kw)
        return step
    monkeypatch.setattr(imports, "_parse_committed", told(imports._parse_committed, False))
    monkeypatch.setattr(imports, "_run", told(imports._run, True))
    done = client.delete(f"/api/v1/cases/{case}/sources/{source['source_id']}/operation",
                         params={"expected_batch_id": str(source["batch_id"])}, headers={"X-FundsTrace-Withdrawal": operation})
    assert done.status_code == 200, done.text
    assert seen == [{"state": "unknown", "message": message} for message in ("正在重新读取“bare.csv”（1/1）", "正在重新核对“bare.csv”（1/1）")]
    status = imports.withdrawal_status(operation, case, source["batch_id"], source["source_id"])
    assert status["state"] == "withdrawn" and "message" not in status


def test_a_file_imported_while_the_originals_are_read_counts_too(client, database, make_case, monkeypatch):
    case, read, added = imported(client, make_case, ("wrong", "bare")), imports._parse_committed, []

    def meanwhile(session, request):
        if imports.JUDGED_AGAIN_KEY in request and not added:
            added.append(1)
            register(client, case, ("corrected.csv", FILES["corrected"]))
        return read(session, request)
    monkeypatch.setattr(imports, "_parse_committed", meanwhile)
    assert "import_again" not in withdraw(client, database, case, "wrong")
    assert added and shown(client, database, case) == shown(client, database, imported(client, make_case, ("bare", "corrected")))


def test_an_import_under_way_when_the_originals_are_read_is_waited_for(client, database, make_case, monkeypatch):
    """What was read may have taken as long as an import: it is not thrown away."""
    case, read, waited = imported(client, make_case, ("wrong", "bare", "back")), imports._parse_committed, []
    [back] = [source for name, source in sources(database, case).items() if name == "back.csv"]
    stage = lambda value: database.x("update import_sessions set stage=? where import_id=?", [value, back])

    def meanwhile(session, request):
        if not waited:
            stage("importing")
            waited.append(session["import_id"])
        return read(session, request)
    monkeypatch.setattr(imports, "_parse_committed", meanwhile)
    monkeypatch.setattr(withdrawal_rejudge, "time", SimpleNamespace(sleep=lambda seconds: (stage("done"), waited.append(seconds))))
    assert "import_again" not in withdraw(client, database, case, "wrong")
    assert waited[1:] == [1]
    assert shown(client, database, case) == shown(client, database, imported(client, make_case, ("bare", "back")))


@pytest.mark.parametrize("committed", [True, False])
def test_an_import_whose_worker_is_gone_is_not_waited_for_without_end(client, database, make_case, monkeypatch, committed):
    """It wrote its rows but not that it is done: the withdrawal says so for it. It wrote nothing: refused, and all stays."""
    case, read, waited = imported(client, make_case, ("wrong", "bare", "back")), imports._parse_committed, []
    begun = []
    [back] = [source for name, source in sources(database, case).items() if name == "back.csv"]
    first, gone = shown(client, database, case), threading.Thread(target=lambda: None)
    gone.start(), gone.join()

    def meanwhile(session, request):
        if not begun:
            begun.append(back)
            database.x("update import_sessions set stage='importing' where import_id=?", [back])
            if committed:
                monkeypatch.setitem(imports._unreported, back, gone)
        return read(session, request)
    monkeypatch.setattr(imports, "_parse_committed", meanwhile)
    monkeypatch.setattr(withdrawal_rejudge, "time", SimpleNamespace(sleep=waited.append))
    [batch] = [row["batch"] for row in database.q_raw("""select o.batch_id::varchar batch from import_source_operations o
        join import_sources i using(case_id,source_id) where o.case_id=? and o.active and i.filename='wrong.csv'""", [case])]
    answer = client.delete(f"/api/v1/cases/{case}/sources/{sources(database, case)['wrong.csv']}/operation",
                           params={"expected_batch_id": batch})
    if committed:
        assert answer.status_code == 200 and len(waited) <= 1, answer.text
        assert shown(client, database, case) == shown(client, database, imported(client, make_case, ("bare", "back")))
    else:
        assert answer.status_code == 409 and len(waited) == withdrawal_rejudge.WAIT_ALONE, answer.text
        assert shown(client, database, case) == first


def test_a_canvas_saved_meanwhile_waits_for_the_withdrawal(client, database, make_case, monkeypatch):
    case, seen = imported(client, make_case, ("wrong", "bare")), []
    run = imports._run
    monkeypatch.setattr(imports, "_run", lambda *args, **kw: (seen.append(database._canvases_beside), run(*args, **kw))[1])
    withdraw(client, database, case, "wrong")
    assert seen == [0]  # The withdrawal moves the canvases itself: nobody saves one beside it.


def test_an_earlier_file_and_one_that_repeats_it_word_for_word_stay_as_they_are(client, database, make_case):
    case = imported(client, make_case, ("whole",))
    register(client, case, ("again.csv", FILES["whole"] + b"\n"))
    register(client, case, ("bare.csv", FILES["bare"]))
    before = database.q_raw("select id,balance from flows where case_id=? order by id", [case])
    withdraw(client, database, case, "bare")
    withdraw(client, database, case, "whole")
    assert database.q_raw("select id,balance from flows where case_id=? order by id", [case]) == before


@pytest.mark.parametrize("broken", ["original gone", "refused", "refused at the write", "no memory", "no memory to choose"])
def test_a_file_that_cannot_be_judged_again_is_named(client, database, make_case, monkeypatch, broken):
    case = imported(client, make_case, ("wrong", "bare", "back"))
    bare = sources(database, case)["bare.csv"]
    if broken == "original gone":
        [session] = database.q_raw("select suffix from import_sessions where import_id=?", [bare])
        imports._path(bare, session["suffix"]).unlink()
    elif broken == "no memory to choose":
        monkeypatch.setattr(withdrawal_rejudge, "_read_rows", lambda *args: (_ for _ in ()).throw(MemoryError("synthetic")))
    elif broken != "refused":
        error = MemoryError("synthetic") if broken == "no memory" else imports.ServiceError(409, "preview_changed", "合成")
        commit = imports.importer.commit_rows
        monkeypatch.setattr(imports.importer, "commit_rows", lambda name, *args, **kw: commit(name, *args, **kw)
                            if name != "bare.csv" else (_ for _ in ()).throw(error))
    else:
        read = imports._parse_committed
        monkeypatch.setattr(imports, "_parse_committed", lambda session, request: read(session, request)
                            if session["import_id"] != bare else (_ for _ in ()).throw(imports.ServiceError(409, "preview_changed", "合成")))
    assert withdraw(client, database, case, "wrong")["import_again"] == {
        "filenames": ["bare.csv", "back.csv"] if broken.startswith("no memory") else ["bare.csv"]}
    reason = upgrade_reread.UNJUDGED_UNREADABLE if broken == "original gone" else upgrade_reread.UNJUDGED
    names = ["bare.csv", "back.csv"] if broken.startswith("no memory") else ["bare.csv"]
    assert unjudged(client, case) == (len(names), [(name, reason) for name in names])
    # The withdrawal stands, and nothing else is lost.
    assert set(sources(database, case)) == {"bare.csv", "back.csv"}
    assert [row[1:3] for row in shown(client, database, case)[0]].count(("out", "20.00")) == 1
    [session] = database.q_raw("select stage,request_json,result_json from import_sessions where import_id=?", [bare])
    assert session["stage"] == "done" and session["result_json"] and imports.UPGRADE_REREAD_KEY not in json.loads(session["request_json"])
