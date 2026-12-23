import json

import pytest

from scripts import decision_bank as bank


def write(path, entries):
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")


@pytest.fixture
def made(tmp_path):
    def make(*rows):
        write(tmp_path / "questions.jsonl", [dict(id=i, domain="import", group=g, split=s) for i, _, g, s, _ in rows])
        write(tmp_path / "truth.jsonl", [dict(id=i, answer=a, origin="review", use=u, kind="natural")
                                         for i, u, _, _, a in rows])
        return tmp_path
    return make


def test_group_in_both_splits_is_refused(made):
    with pytest.raises(bank.BankError, match="1 groups"):
        bank.seal(made(("a", "amount", "g1", "dev", "x"), ("b", "balance", "g1", "sealed", "x")))


def test_group_shared_with_another_bank_is_refused(made, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    write(other / "questions.jsonl", [dict(id="z", domain="import", group="g1", split="dev")])
    write(other / "truth.jsonl", [dict(id="z", answer="x", origin="review", use="amount", kind="natural")])
    path = made(("a", "amount", "g1", "sealed", "x"))
    assert bank.main(["seal", str(path), "--apart-from", str(other)]) == 1
    assert not (path / "seal.json").exists()


def test_question_that_gives_away_its_use_is_refused(made):
    path = made(("a", "amount", "g1", "sealed", "x"))
    write(path / "questions.jsonl", [dict(id="a", domain="import", group="g1", split="sealed", use="amount")])
    with pytest.raises(bank.BankError, match="gives away"):
        bank.seal(path)


def test_seal_is_written_once_and_notices_a_changed_truth(made):
    path = made(("a", "amount", "g1", "sealed", "x"))
    bank.seal(path)
    assert bank.main(["seal", str(path)]) == 1
    write(path / "truth.jsonl", [dict(id="a", answer="y", origin="review", use="amount", kind="natural")])
    with pytest.raises(bank.BankError, match="changed"):
        bank.verify(path)


def test_score_keeps_everything_in_the_total_and_pools_beside_the_uses(made, tmp_path):
    path = made(("a", "amount", "g1", "sealed", "x"), ("b", "amount", "g1", "sealed", "x"),
                ("c", "summary", "g2", "sealed", "x"), ("d", "summary", "g3", "sealed", "x"),
                ("e", "summary", "g4", "dev", "x"))
    bank.seal(path)
    answers = tmp_path / "answers.jsonl"
    write(answers, [dict(id="a", answer="y", adopted=True), dict(id="b", answer="x", adopted=True),
                    dict(id="c", answer="y", adopted=False)])
    got = bank.score(path, answers, pools={"amount": "all", "summary": "all"})
    assert got["import/amount"] == dict(total=2, unfinished=0, held=0, adopted=2, wrong=1,
                                        adopted_groups=1, error_rate_upper_95=1.0)
    assert got["import/summary"] == dict(total=2, unfinished=1, held=1, adopted=0, wrong=0,
                                         adopted_groups=0, error_rate_upper_95=None)
    assert got["import/[all]"]["total"] == 4 and got["import/[all]"]["wrong"] == 1


def test_answer_outside_the_split_is_refused(made, tmp_path):
    path = made(("a", "amount", "g1", "sealed", "x"), ("b", "amount", "g2", "dev", "x"))
    bank.seal(path)
    write(tmp_path / "answers.jsonl", [dict(id="b", answer="x", adopted=True)])
    with pytest.raises(bank.BankError, match="outside"):
        bank.score(path, tmp_path / "answers.jsonl")


def test_bad_line_is_reported_without_its_content(made, capsys):
    path = made(("a", "amount", "g1", "sealed", "x"))
    (path / "truth.jsonl").write_text("private-content\n", encoding="utf-8")
    assert bank.main(["seal", str(path)]) == 1
    assert "private-content" not in capsys.readouterr().err


def test_exact_bound():
    assert bank.upper_bound(0, 300) == pytest.approx(1 - 0.05 ** (1 / 300), abs=1e-9)
    assert bank.upper_bound(1, 100) == pytest.approx(0.04656, abs=1e-4)
    assert bank.upper_bound(3, 3) == 1.0
