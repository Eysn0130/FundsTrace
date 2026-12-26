"""The check for transfers lost between two states of a case, on synthetic books: two cases stand for the two states."""
import importlib.util
import shutil
from pathlib import Path

import pytest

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
    return [outcome for *_, outcome in lost.compare(db.con(), before, db.con(), after)]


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
    assert outcomes(case("SYN before", PAID, GOT), case("SYN after", PAID)) == ["left"]


def test_a_record_without_a_kept_original_is_not_compared(case):
    from app import db
    before, after = case("SYN before", PAID, GOT), case("SYN after", PAID, GOT)
    db.x("delete from import_records where case_id=?", [before])
    assert outcomes(before, after) == ["no_position"]


def test_the_program_prints_counts_and_fails_on_a_silent_loss(case, tmp_path, capsys):
    from app import db
    before, after = case("SYN before", PAID, GOT), case("SYN after", PAID, GOT, AGAIN)
    path, listed = tmp_path / "state.duckdb", tmp_path / "list.tsv"

    def run(*more):
        db.con().execute("checkpoint")
        shutil.copy(db.DB_PATH, path)
        code = lost.main([str(path), str(before), str(path), str(after), *more])
        return code, dict(zip(*(line.split("\t") for line in capsys.readouterr().out.splitlines()[::2])))

    code, total = run()
    assert (code, total["asked"], total["silent"]) == (0, "1", "0")
    db.x("delete from mirror_group_members where case_id=?", [after])
    code, total = run("--list", str(listed))
    assert (code, total["asked"], total["silent"]) == (1, "0", "1")
    [_, line] = listed.read_text(encoding="utf-8").splitlines()
    assert line.startswith("silent\t") and line.count("\t") == 5
