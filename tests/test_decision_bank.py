import json

import pytest

from scripts import decision_bank as bank


def write(path, entries):
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")


def fill(path, *rows):
    """Rows are (id, domain, use/kind, group, split, answer)."""
    path.mkdir(exist_ok=True)
    write(path / "questions.jsonl", [dict(id=i, domain=d, group=g, split=s) for i, d, _, g, s, _ in rows])
    write(path / "truth.jsonl", [dict(id=i, answer=a, origin="review", use=u.split("/")[0], kind=u.split("/")[1])
                                 for i, _, u, _, _, a in rows])
    return path


ONE = ("a", "import", "amount/natural", "g1", "sealed", "x")


@pytest.fixture
def here(tmp_path):
    return tmp_path / "bank"


def refused(capsys, *argv):
    assert bank.main([str(a) for a in argv]) == 1
    said = capsys.readouterr()
    assert said.out == ""
    return said.err


def answered(tmp_path, *rows):
    write(tmp_path / "answers.jsonl", [dict(id=i, answer=a, adopted=k) for i, a, k in rows])
    return tmp_path / "answers.jsonl"


@pytest.mark.parametrize("domain", ["import", "trace"])
def test_group_in_both_splits_is_refused_even_across_domains(here, domain):
    with pytest.raises(bank.BankError, match="1 groups are in both"):
        bank.seal(fill(here, ONE, ("b", domain, "other/natural", "g1", "dev", "x")))


def test_group_shared_with_another_bank_is_refused(here, tmp_path, capsys):
    other = fill(tmp_path / "other", ("z", "pair", "same/natural", "g1", "dev", "x"))
    assert "1 groups are also" in refused(capsys, "seal", fill(here, ONE), "--apart-from", other)
    assert not (here / "seal.json").exists()
    fill(other, ("z", "pair", "same/natural", "g2", "dev", "x"))
    assert bank.seal(here, [other])["apart_from"] == [bank.load(other)[2]]


@pytest.mark.parametrize("change", [{"use": "amount"}, {"kind": "natural"}, {"answer": "x"}, {"origin": "review"},
                                    {"domain": "Import"}, {"group": "g1 "}, {"split": "test"}])
def test_question_with_a_giveaway_or_a_bad_field_is_refused(here, change):
    fill(here, ONE)
    write(here / "questions.jsonl", [{**dict(id="a", domain="import", group="g1", split="sealed"), **change}])
    with pytest.raises(bank.BankError, match="a question"):
        bank.seal(here)


@pytest.mark.parametrize("change", [{"answer": 1}, {"answer": None}, {"use": "金额"}, {"kind": "a/b"}, {"origin": ""}])
def test_truth_with_a_bad_field_is_refused(here, change):
    fill(here, ONE)
    write(here / "truth.jsonl", [{**dict(id="a", answer="x", origin="review", use="amount", kind="natural"), **change}])
    with pytest.raises(bank.BankError, match="an answer is not|not a short code"):
        bank.seal(here)


def test_questions_and_truth_must_cover_the_same_ids_once(here):
    fill(here, ONE)
    truth = (here / "truth.jsonl").read_text()
    (here / "truth.jsonl").write_text(truth + truth)
    with pytest.raises(bank.BankError, match="repeats an id"):
        bank.seal(here)
    (here / "truth.jsonl").write_text(truth + truth.replace('"a"', '"b"'))
    with pytest.raises(bank.BankError, match="same ids"):
        bank.seal(here)


@pytest.mark.parametrize("name", bank.FILES)
def test_seal_is_written_once_and_scoring_notices_any_change(here, tmp_path, capsys, name):
    bank.seal(fill(here, ONE))
    assert "already sealed" in refused(capsys, "seal", here)
    text = (here / name).read_text()
    (here / name).write_text(text.replace("g1", "g9").replace('"x"', '"y"'))
    answers = answered(tmp_path, ("a", "x", True))
    assert "changed after" in refused(capsys, "score", here, answers)


def test_score_keeps_everything_in_the_total_and_pools_beside_the_units(here, tmp_path, capsys):
    bank.seal(fill(here, ONE, ("b", "import", "amount/natural", "g1", "sealed", "x"),
                   ("c", "import", "summary/built", "g2", "sealed", "x"),
                   ("d", "import", "summary/natural", "g3", "sealed", "x"),
                   ("e", "import", "summary/natural", "g4", "dev", "x")))
    answers = answered(tmp_path, ("a", "y", True), ("b", "x", True), ("c", "y", False))
    assert bank.main(["score", str(here), str(answers), "--pool", "all=import/amount,import/summary"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["split"] == "sealed" and got["files"] == bank.load(here)[2] and len(got["answers"]) == 64
    assert got["units"] == {
        "import/amount/natural": dict(total=2, unfinished=0, held=0, adopted=2, wrong=1, adopted_groups=1,
                                      wrong_groups=1, wrong_group_rate_upper_95=1.0),
        "import/summary/built": dict(total=1, unfinished=0, held=1, adopted=0, wrong=0, adopted_groups=0,
                                     wrong_groups=0, wrong_group_rate_upper_95=None),
        "import/summary/natural": dict(total=1, unfinished=1, held=0, adopted=0, wrong=0, adopted_groups=0,
                                       wrong_groups=0, wrong_group_rate_upper_95=None)}
    assert got["pools"]["all"]["units"] == list(got["units"])
    assert (got["pools"]["all"]["total"], got["pools"]["all"]["wrong"]) == (4, 1)
    answers = answered(tmp_path, ("e", "x", True))
    assert bank.main(["score", str(here), str(answers), "--split", "dev"]) == 0
    assert json.loads(capsys.readouterr().out)["split"] == "dev"


def test_the_bound_counts_groups_and_shows_the_wrong_ones(here, tmp_path):
    rows = [(f"a{n}", "pair", "same/natural", "big", "sealed", "x") for n in range(20)]
    rows += [(f"b{n}", "pair", "same/natural", f"g{n}", "sealed", "x") for n in range(9)]
    bank.seal(fill(here, *rows))
    got = bank.score(here, answered(tmp_path, *[(r[0], "y" if r[3] == "big" else "x", True) for r in rows]))
    unit = got["units"]["pair/same/natural"]
    assert (unit["wrong"], unit["wrong_groups"], unit["adopted_groups"]) == (20, 1, 10)
    assert unit["wrong_group_rate_upper_95"] == pytest.approx(0.3942, abs=1e-4)


@pytest.mark.parametrize("pools", [["all=import/amuont"], ["all=import/amount,import/amount/natural"], ["all="],
                                   ["all=import"], ["all=import/amount", "all=import/amount"], ["import/amount"]])
def test_a_pool_that_would_drop_or_repeat_a_unit_is_refused(here, tmp_path, pools):
    bank.seal(fill(here, ONE))
    with pytest.raises(bank.BankError, match="a pool"):
        bank.score(here, answered(tmp_path, ("a", "x", True)), pools=pools)


def test_answers_must_fit_the_split_and_say_whether_they_were_adopted(here, tmp_path):
    bank.seal(fill(here, ONE, ("b", "import", "amount/natural", "g2", "dev", "x")))
    with pytest.raises(bank.BankError, match="outside"):
        bank.score(here, answered(tmp_path, ("b", "x", True)))
    with pytest.raises(bank.BankError, match="adopted"):
        bank.score(here, answered(tmp_path, ("a", "x", "yes")))
    write(tmp_path / "answers.jsonl", [dict(id="a", adopted=True)])
    assert bank.score(here, tmp_path / "answers.jsonl")["units"]["import/amount/natural"]["wrong"] == 1


@pytest.mark.parametrize("content", [b"private-content\n", b"private-content \xff\n", b'{"id":' + b"[" * 200_000])
def test_failures_never_repeat_content_or_paths(here, capsys, content):
    fill(here, ONE)
    (here / "truth.jsonl").write_bytes(content)
    said = refused(capsys, "seal", here)
    assert "private" not in said and str(here) not in said and "Traceback" not in said


def test_unexpected_failures_name_only_their_type(here, capsys, monkeypatch):
    def denied(path):
        raise PermissionError(13, "denied", str(path))
    monkeypatch.setattr(bank, "_bytes", denied)
    assert refused(capsys, "seal", here) == "stopped: PermissionError\n"


def test_a_bank_inside_the_repository_is_refused():
    with pytest.raises(bank.BankError, match="outside the repository"):
        bank.load(bank.REPOSITORY / "bank")


def test_exact_bound_is_printed_rounded_up(capsys):
    assert bank.upper_bound(0, 300) == pytest.approx(1 - 0.05 ** (1 / 300), abs=1e-9)
    assert bank.upper_bound(1, 100) == pytest.approx(0.04656, abs=1e-4)
    assert bank.upper_bound(3, 3) == 1.0
    assert 0.04 < bank.upper_bound(200, 5000) < 0.05
    assert bank.main(["bound", "298", "299"]) == 0
    assert json.loads(capsys.readouterr().out) == {"298": 0.0101, "299": 0.01}
