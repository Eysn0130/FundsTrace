"""The check for transfers lost between two states of a case, on synthetic books: two cases stand for the two states."""
import importlib.util
import shutil
from pathlib import Path

import pytest

from app import duckdb_engine
from test_cross_source_support import register
from test_mirror_second_review import A, B, Z, book, row

_spec = importlib.util.spec_from_file_location("lost_pairs", Path(__file__).resolve().parents[1] / "scripts" / "lost_pairs.py")
lost = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lost)

C = "SYN-C-0003"
# Two whole books: their balances leave no room for another payment of the amount.
PAID = book("a.csv", [row("09:00:00", A, Z, "借", 1, 999), row("10:00:00", A, B, "借", 100, 899), row("11:00:00", A, Z, "借", 1, 898)])
GOT = book("b.csv", [row("09:00:00", B, Z, "贷", 1, 501), row("10:00:30", B, A, "贷", 100, 601), row("11:00:00", B, Z, "贷", 1, 602)])
# One more payment of the amount, at the same time: which of the two was received is open.
AGAIN = book("c.csv", [row("10:00:10", A, B, "借", 100)])
ELSEWHERE = book("d.csv", [row("15:00:00", C, Z, "借", 7, 93)])


@pytest.fixture
def case(client, make_case):
    def build(name, *books):
        cid = make_case(name)
        for one in books:
            register(client, cid, one)
        return cid
    return build


def outcomes(before, after):
    from app import db
    # Background work reads and writes on the program's connection: own cursors, and nothing changes between two reads.
    with db._lock, db.con().cursor() as first, db.con().cursor() as second:
        return [outcome for *_, outcome in lost.compare(first, before, second, after)]


def test_a_pair_stays_joined_when_an_unrelated_file_is_added(case):
    assert outcomes(case("SYN before", PAID, GOT), case("SYN after", PAID, GOT, ELSEWHERE)) == ["joined"]


def test_a_pair_a_new_file_opens_is_asked_and_one_whose_question_is_gone_is_silent(case):
    from app import db
    before, after = case("SYN before", PAID, GOT), case("SYN after", PAID, GOT, AGAIN)
    assert outcomes(before, after) == ["asked"]
    db.x("delete from mirror_group_members where case_id=?", [after])
    assert outcomes(before, after) == ["silent"]


def test_an_answer_of_the_user_is_no_loss(case):
    from app import analysis_snapshot, db, mirror_pairs
    before, after = case("SYN before", PAID, GOT), case("SYN after", PAID, GOT, AGAIN)
    [group] = db.q_raw("select group_key from mirror_groups where case_id=?", [after])
    members = [record["flow_id"] for record in db.q_raw(
        "select m.flow_id from mirror_group_members m where m.case_id=?", [after])]
    mirror_pairs.decide(after, group["group_key"], members, "separate", analysis_snapshot.revision(after))
    assert outcomes(before, after) == ["answered"]


def test_a_pair_whose_file_is_not_there_is_no_silent_loss(case):
    assert outcomes(case("SYN before", PAID, GOT), case("SYN after", PAID)) == ["no_file"]


@pytest.mark.parametrize("state", ["before", "after"])
def test_a_record_without_a_kept_original_is_not_compared(case, state):
    from app import db
    cases = {"before": case("SYN before", PAID, GOT), "after": case("SYN after", PAID, GOT)}
    db.x("delete from import_records where case_id=?", [cases[state]])
    assert outcomes(cases["before"], cases["after"]) == ["not_found"]


def test_an_answer_outlives_a_file_that_is_taken_out_and_imported_again(case, client):
    from app import analysis_snapshot, db, mirror_pairs
    before, after = case("SYN before", PAID, GOT), case("SYN after", PAID, GOT)
    pair = [record["flow_id"] for record in db.q_raw("select flow_id from mirror_pairs where case_id=? order by 1", [after])]
    [group] = mirror_pairs.rule_groups(after, set(pair))
    mirror_pairs.decide(after, group["group_key"], pair, "separate", analysis_snapshot.revision(after))
    # The records of the answer are gone, its rows stand again under other numbers.
    db.x("update mirror_decision_members set flow_id=flow_id+100000 where case_id=?", [after])
    assert outcomes(before, after) == ["answered"]


TABLES = """create table flows(case_id int,id bigint,self_account varchar,payer_account varchar,amount decimal(38,2),currency varchar);
create table flow_sources(case_id int,source_id varchar,source_row bigint,flow_id bigint);
create table import_members(case_id int,source_id varchar,member_path varchar,sha256 varchar);
create table import_records(case_id int,source_id varchar,member_path varchar,record_no bigint,source_row bigint);
create table same_side_folds(case_id int,flow_id bigint,kept_id bigint);
create table same_side_groups(case_id int,group_key varchar,oversize boolean,settled boolean);
create table same_side_group_members(case_id int,group_key varchar,flow_id bigint);
create table same_side_group_pairs(case_id int,group_key varchar,left_id bigint,right_id bigint,judged varchar);
create table import_source_operations(case_id int,source_id varchar,active boolean);
create table mirror_pairs(case_id int,flow_id bigint,peer_id bigint,rule varchar);
create table event_members(case_id int,flow_id bigint,event_id varchar,status varchar);
create table mirror_groups(case_id int,group_key varchar,verdict varchar);
create table mirror_group_members(case_id int,flow_id bigint,group_key varchar,side varchar);
create table mirror_decisions(case_id int,decision_id varchar,seq bigint,verdict varchar,actor varchar);
create table mirror_decision_members(case_id int,decision_id varchar,side varchar,source_id varchar,source_row bigint)"""


@pytest.fixture
def states():
    """Case 1 joins record 1, a payment, with record 2, its receipt; case 2 holds the same rows as 11 and 12, and as 13
    and 14 one more of either book. ``put(table, *rows)`` says what else is so."""
    con = duckdb_engine.connect()
    con.execute(TABLES)

    def put(table, *rows):
        for one in rows:
            con.execute(f"insert into {table} values ({','.join('?' * len(one))})", one)
    for case_id, records in ((1, (1, 2)), (2, (11, 12, 13, 14))):
        for flow in records:
            book_ = "ab"[(flow + 1) % 2]
            put("flows", (case_id, flow, book_, "a", 100, "CNY"))
            put("flow_sources", (case_id, f"{case_id}{book_}", flow % 10, flow))
            put("import_records", (case_id, f"{case_id}{book_}", "m", flow % 10, flow % 10 + 1))
        put("import_members", *((case_id, f"{case_id}{name}", "m", f"sha-{name}") for name in "ab"))
    put("mirror_pairs", (1, 1, 2, "120s"), (1, 2, 1, "120s"))
    put.con = con
    put.outcomes = lambda: [outcome for *_, outcome in lost.compare(con, 1, con, 2)]
    return put


def pair(one, other):
    return (2, one, other, "120s"), (2, other, one, "120s")


def group(key, verdict, *members):
    return ("mirror_groups", (2, key, verdict)), ("mirror_group_members", *((2, flow, key, side) for flow, side in members))


JOINED, OTHERS = ("mirror_pairs", *pair(11, 12)), ("mirror_pairs", *pair(11, 14), *pair(13, 12))
HALF = ("mirror_pairs", *pair(11, 14))


@pytest.mark.parametrize("said,outcome", [
    ([], "silent"),
    ([JOINED], "joined"),
    ([OTHERS], "joined_apart"),
    ([HALF], "silent"),
    ([*group("g", None, (11, "payer"), (12, "payee"))], "asked"),
    # Two records on one side of a question are never one transfer.
    ([*group("g", None, (11, "payer"), (12, "payer"))], "asked_apart"),
    ([*group("g", None, (11, "payer"), (14, "payee")), *group("h", None, (13, "payer"), (12, "payee"))], "asked_apart"),
    ([HALF, *group("g", None, (13, "payer"), (12, "payee"))], "asked_apart"),
    ([*group("g", None, (11, "payer"), (14, "payee"))], "silent"),
    # A question that is answered asks nobody.
    ([*group("g", "separate", (11, "payer"), (12, "payee"))], "silent"),
    ([("event_members", (2, 11, "e", "confirmed"), (2, 12, "e", "confirmed"))], "joined"),
    ([("event_members", (2, 11, "e", "confirmed"), (2, 12, "f", "confirmed"))], "silent"),
    ([("event_members", (2, 11, "e", "unknown"), (2, 12, "e", "unknown"))], "silent"),
    ([("event_members", (2, 11, None, "confirmed"))], "silent"),
    ([("event_members", (2, 11, "e", "confirmed"), (2, 14, "e", "confirmed"), (2, 13, "f", "confirmed"), (2, 12, "f", "confirmed"))],
     "joined_apart"),
    # An event of two prints of the payer's book holds no receipt.
    ([("event_members", (2, 11, "e", "confirmed"), (2, 13, "e", "confirmed")), ("mirror_pairs", *pair(12, 14))], "silent"),
    ([("mirror_pairs", (2, 11, 12, "pending"), (2, 12, 11, "pending"))], "silent"),
], ids=str)
def test_what_a_pair_joined_before_is_now(states, said, outcome):
    for one in said:
        states(*one)
    assert states.outcomes() == [outcome]


@pytest.mark.parametrize("answers,outcome", [
    ([("separate", "user")], "answered"), ([("same", "user"), ("separate", "user")], "answered"),
    ([("separate", "user"), ("same", "user")], "silent"), ([("separate", "model")], "silent")], ids=str)
def test_the_last_answer_of_the_user_stands(states, answers, outcome):
    for seq, (verdict, actor) in enumerate(answers):
        states("mirror_decisions", (2, f"d{seq}", seq, verdict, actor))
        states("mirror_decision_members", (2, f"d{seq}", "payer", "2a", 1), (2, f"d{seq}", "payee", "2b", 2))
    assert states.outcomes() == [outcome]


def printed_twice(states):
    """The payment stands in both prints of its book, 1 and 3, and counts once before."""
    states("flows", (1, 3, "a", "a", 100, "CNY"))
    states("flow_sources", (1, "1a", 3, 3))
    states("import_records", (1, "1a", "m", 3, 4))
    states("same_side_folds", (1, 1, 1), (1, 3, 1))


def test_the_copy_of_a_row_carries_the_payment(states):
    printed_twice(states)
    states("same_side_folds", (2, 11, 13), (2, 13, 13))
    states("mirror_pairs", *pair(13, 12))
    assert states.outcomes() == ["joined"]


def test_a_copy_that_is_left_is_enough(states):
    printed_twice(states)
    states.con.execute("delete from flow_sources where flow_id=11")
    states("mirror_pairs", *pair(13, 12))
    assert states.outcomes() == ["joined"]


def copies(judged, one=11, other=13, key="s"):
    return (("same_side_groups", (2, key, False, False)), ("same_side_group_members", (2, key, one), (2, key, other)),
            ("same_side_group_pairs", (2, key, one, other, judged)))


ASKED = group("g", None, (11, "payer"), (12, "payee"))
LARGE = ("same_side_group_members", (2, "s", 11), (2, "s", 13))
EVENT = ("event_members", *((2, flow, "e", "confirmed") for flow in (11, 12, 13)))


@pytest.mark.parametrize("said,outcome", [
    ([JOINED], "split"),
    ([JOINED, *copies(None)], "split_asked"),
    ([*ASKED, *copies(None)], "split_asked"),
    # The user told the copies apart; a rule that did asks nobody.
    ([JOINED, *copies("separate")], "joined"),
    ([JOINED, *copies("excluded")], "split"),
    # The question about the copies says nothing of the transfer.
    (copies(None), "silent"),
    ([*group("g", None, (11, "payer"), (13, "payer"), (12, "payer")), *copies(None)], "asked_apart"),
    # A question about a third record is none about these two.
    ([JOINED, *copies("excluded"), ("same_side_group_pairs", (2, "s", 11, 15, None))], "split"),
    # A rule told these two apart: no answer about a third makes them one.
    ([JOINED, *copies("excluded"), ("same_side_group_pairs", (2, "s", 11, 15, None), (2, "s", 13, 15, None))], "split"),
    # What is open is asked, whatever else was said of the same two, in either order.
    ([JOINED, *copies("excluded"), ("same_side_group_pairs", (2, "s", 11, 13, None))], "split_asked"),
    ([JOINED, *copies(None), ("same_side_group_pairs", (2, "s", 11, 13, "excluded"))], "split_asked"),
    # Two questions about a third copy ask about these two as well.
    ([JOINED, ("same_side_group_pairs", (2, "s", 11, 15, None), (2, "s", 13, 15, None))], "split_asked"),
    ([JOINED, *copies(None, 11, 15), *copies(None, 13, 16, "t")], "split"),
    ([JOINED, ("same_side_groups", (2, "s", True, False)), LARGE], "split_asked"),
    ([JOINED, ("same_side_groups", (2, "s", True, True)), LARGE], "split"),
    ([JOINED, ("same_side_groups", (2, "s", True, False), (2, "t", True, False)),
      ("same_side_group_members", (2, "s", 11), (2, "t", 13))], "split"),
    # One event counts once, however many records it holds.
    ([EVENT], "joined"),
], ids=str)
def test_copies_that_count_apart_are_seen_beside_what_the_transfer_is(states, said, outcome):
    printed_twice(states)
    for one in said:
        states(*one)
    assert states.outcomes() == [outcome]


def test_a_silent_split_of_the_receipt_shows_beside_an_asked_one_of_the_payment(states):
    printed_twice(states)
    states("flows", (1, 4, "b", "a", 100, "CNY"))
    states("flow_sources", (1, "1b", 4, 4))
    states("import_records", (1, "1b", "m", 4, 5))
    states("same_side_folds", (1, 2, 2), (1, 4, 2))
    states(*JOINED)
    for one in copies(None):
        states(*one)
    assert states.outcomes() == ["split"]


def test_a_third_copy_nobody_asks_about_shows_beside_two_that_are_asked(states):
    printed_twice(states)
    for case_id, flow in ((1, 5), (2, 15)):
        states("flows", (case_id, flow, "a", "a", 100, "CNY"))
        states("flow_sources", (case_id, f"{case_id}a", 5, flow))
        states("import_records", (case_id, f"{case_id}a", "m", 5, 6))
    states("same_side_folds", (1, 5, 1))
    for one in (JOINED, *copies(None)):
        states(*one)
    assert states.outcomes() == ["split"]


def entered_twice(states, *cases):
    """Row 1 of either book entered twice, each a payment of its own: 1 and 2, 5 and 6; later 11 and 12, 15 and 16."""
    for case_id, one, other in cases:
        states("flows", (case_id, one, "a", "a", 100, "CNY"), (case_id, other, "b", "a", 100, "CNY"))
        states("flow_sources", (case_id, f"{case_id}a", 1, one), (case_id, f"{case_id}b", 2, other))
    states("mirror_pairs", (1, 5, 6, "120s"), (1, 6, 5, "120s"))


def test_a_state_compared_with_itself_loses_nothing(states):
    entered_twice(states, (1, 5, 6))
    assert [outcome for *_, outcome in lost.compare(states.con, 1, states.con, 1)] == ["joined", "joined"]


def test_a_joined_payment_does_not_speak_for_one_that_stands_alone(states):
    entered_twice(states, (1, 5, 6), (2, 15, 16))
    states(*JOINED)
    assert states.outcomes() == ["silent", "silent"]
    states("mirror_pairs", *pair(15, 16))
    assert states.outcomes() == ["joined", "joined"]


def test_payments_that_counted_apart_before_excuse_no_further_copy(states):
    printed_twice(states)
    entered_twice(states, (1, 5, 6), (2, 15, 16))
    states(*JOINED)
    states("mirror_pairs", *pair(15, 16))
    assert states.outcomes()[0] == "split"


def test_an_answer_about_one_copy_says_nothing_of_another_payment(states):
    printed_twice(states)
    for one in copies("separate"):
        states(*one)
    answer(states, 1, "separate", 1)
    assert states.outcomes() == ["silent"]
    answer(states, 2, "separate", 3)
    assert states.outcomes() == ["answered"]


def answer(states, seq, verdict, row):
    states("mirror_decisions", (2, f"d{seq}", seq, verdict, "user"))
    states("mirror_decision_members", (2, f"d{seq}", "payer", "2a", row), (2, f"d{seq}", "payee", "2b", 2))


def test_the_last_answer_stands_whichever_copy_it_names(states):
    printed_twice(states)
    states("same_side_folds", (2, 11, 11), (2, 13, 11))
    answer(states, 1, "separate", 1)
    assert states.outcomes() == ["answered"]
    answer(states, 2, "same", 3)
    assert states.outcomes() == ["silent"]


def test_the_answer_about_a_copy_that_is_gone_says_nothing_of_the_other(states):
    printed_twice(states)
    answer(states, 1, "separate", 1)
    states.con.execute("delete from flow_sources where flow_id=11")
    assert states.outcomes() == ["silent"]


def test_a_copy_that_cannot_be_found_is_not_compared_though_another_stands(states):
    printed_twice(states)
    states(*JOINED)
    states.con.execute("update import_records set source_row=99 where case_id=2 and record_no=3")
    assert states.outcomes() == ["not_found"]


@pytest.mark.parametrize("active,outcome", [(True, "not_found"), (False, "no_file")])
def test_a_file_without_payments_is_there_unless_it_was_taken_out(states, active, outcome):
    states(*JOINED)
    states.con.execute("delete from flow_sources where source_id='2a'")
    states.con.execute("delete from import_records where case_id=2 and record_no=1")
    states("import_source_operations", (2, "2a", active))
    assert states.outcomes() == [outcome]


@pytest.mark.parametrize("change,outcome", [
    ("delete from flow_sources where flow_id=11", "no_payment"),
    ("delete from import_members where source_id='2a'", "no_file"),
    ("delete from import_records where source_id='2a'", "not_found"),
    ("delete from flow_sources where source_id='2a'", "no_payment"),
    # The journal of a file that was taken out stays.
    ("delete from flow_sources where source_id='2a'; insert into import_source_operations values (2,'2a',false)", "no_file"),
    ("update flows set amount=101 where id=11", "not_found"),
    ("update flows set currency='USD' where id=11", "not_found"),
])
def test_a_record_that_is_not_there_is_no_clean_result(states, change, outcome):
    states(*JOINED)
    states.con.execute(change)
    assert states.outcomes() == [outcome]


def test_the_payment_is_named_first_whichever_was_imported_first(states):
    states.con.execute("update flows set self_account=case self_account when 'a' then 'b' else 'a' end where case_id=1")
    assert [[sha for sha, _ in side] for _, *sides, _ in lost.compare(states.con, 1, states.con, 2) for side in sides] == [["sha-b"], ["sha-a"]]


def test_the_program_prints_counts_and_its_exit_code_says_what_they_mean(case, tmp_path, capsys):
    from app import db
    before, after, short = case("SYN before", PAID, GOT), case("SYN after", PAID, GOT, AGAIN), case("SYN short", PAID)
    path, listed = tmp_path / "state.duckdb", tmp_path / "list.tsv"

    def run(after, *more):
        with db._lock:  # Nothing is written between the checkpoint and the copy.
            db.con().execute("checkpoint")
            shutil.copy(db.DB_PATH, path)
        code = lost.main([str(path), str(before), str(path), str(after), *more])
        lines = [line.split("\t") for line in capsys.readouterr().out.splitlines()]
        assert lines[0] == [f"before: {db.q_raw('select policy from mirror_state where case_id=?', [before])[0]['policy']} "
                            f"{db.q_raw('select policy from same_side_state where case_id=?', [before])[0]['policy']}"]
        return code, {name: count for name, count in zip(lines[2], lines[-1]) if count != "0"}

    assert run(after) == (0, {"rule": "all", "pairs": "1", "asked": "1"})
    assert run(short) == (4, {"rule": "all", "pairs": "1", "no_file": "1"})
    with pytest.raises(SystemExit) as stop:
        run(after + 1000)
    assert stop.value.code == 2
    capsys.readouterr()
    db.x("delete from mirror_group_members where case_id=?", [after])
    assert run(after, "--list", str(listed)) == (3, {"rule": "all", "pairs": "1", "silent": "1"})
    [_, line] = listed.read_text(encoding="utf-8").splitlines()
    assert line.startswith("silent\t") and line.count("\t") == 3
