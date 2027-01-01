"""Synthetic checks of the two public commands. No model, server, case material or external truth."""
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from scripts import decision_set_number as number, decision_set_run as runner, review_contribution as practice


def response(body, status=200):
    return SimpleNamespace(status_code=status, json=lambda: body)


class Clock:
    """Jump to a last poll just before the limit. A slow read can cross the limit itself."""
    def __init__(self, ready, delay=0):
        self.now, self.ready, self.delay = 0, ready, delay
        self.view = {"automatic": True, "import_id": "i", "mapping": {}, "mode": "test",
                     "ready_evidence": {"revision": "synthetic"}}

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        assert seconds <= .05
        self.now += 1

    def post(self, *_, **__):
        return response(self.view)

    def get(self, *_):
        done = self.now >= self.ready
        if done:
            self.now += self.delay
        return response({"stage": "done" if done else "running"})


@pytest.mark.parametrize("ready,delay,success", [(599, 0, True), (600, 0, False), (601, 0, False), (7201, 0, False), (599, 2, False)])
def test_import_wait_is_strict_for_both_kinds(monkeypatch, ready, delay, success):
    clock = Clock(ready, delay)
    monkeypatch.setattr(runner, "time", clock)
    assert runner._job(clock, 1, clock.view)["stage"] == ("done" if success else "timeout")
    clock = Clock(ready, delay)
    monkeypatch.setattr(number, "time", clock)
    if success:
        number._import(clock, 1, "one.csv", b"test", 7200)
    else:
        with pytest.raises(number.Unfinished, match="import_timeout"):
            number._import(clock, 1, "one.csv", b"test", 7200)
        assert clock.now <= 601


@pytest.mark.parametrize("timeout", [9, 600, 7200])
def test_number_does_not_lend_the_decision_budget_to_a_file_or_extend_short_practice(monkeypatch, timeout):
    seen = []
    monkeypatch.setattr(number, "_import", lambda *args: seen.append(args[-1]))
    monkeypatch.setattr(number.db, "q_raw", lambda *_: [])
    with pytest.raises(number.Unfinished, match="files_not_imported"):
        number.answer(None, 1, {"files": ["a", "b"], "books": []}, {"a": b"a", "b": b"b"}, timeout=timeout)
    assert seen == [min(600, timeout)] * 2


def write_lines(file, *rows):
    file.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def questions(tmp_path, *ids, listed=True):
    root = tmp_path / "questions"
    root.mkdir()
    entries, manifest = [], {}
    for name in ids:
        entries.append({"id": name, "first": [], "table": "one.csv"})
        path = root / "cases" / name / "one.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"synthetic\n{name}\n")
        manifest[path.relative_to(root).as_posix()] = sha256(path.read_bytes()).hexdigest()
    write_lines(root / "questions.jsonl", *entries)
    if listed:
        manifest["questions.jsonl"] = sha256((root / "questions.jsonl").read_bytes()).hexdigest()
    (root / "seal.json").write_text(json.dumps(manifest))
    return root


def invoke(monkeypatch, root, *extra, kind="import-party"):
    monkeypatch.setattr("sys.argv", ["decision_set_run.py", kind, "--set", str(root), "--out", str(root.parent / "out"),
                                    "--runtime", str(root.parent / "unused"), "--held-out", "--start", "cpu", *extra])
    monkeypatch.setattr(runner, "tempfile", SimpleNamespace(mkdtemp=lambda **_: pytest.fail("started a library")))
    runner.main()


@pytest.mark.parametrize("extra", [(), ("--timeout", "7201"), ("--timeout", "nan"), ("--timeout", "7200", "--split"),
                                   ("--timeout", "7200", "--device", "forced"), ("--timeout", "900", "--first-only", "--no-repack")])
def test_held_out_refuses_ineligible_options_before_setup(monkeypatch, tmp_path, extra):
    root = questions(tmp_path, "a")
    with pytest.raises(SystemExit, match="7200|development"):
        invoke(monkeypatch, root, *extra)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("names,listed,kind", [(("a", "a"), True, "import-party"), (("a",), False, "import-party"),
                                               (("a",), True, "number")])
def test_whole_manifest_checked_before_any_selected_range(monkeypatch, tmp_path, names, listed, kind):
    root = questions(tmp_path, *names, listed=listed)
    with pytest.raises(SystemExit, match="duplicate|seal.json|question"):
        invoke(monkeypatch, root, "--timeout", "7200", "--last", "1", kind=kind)
    assert not (tmp_path / "out").exists()


def test_empty_and_uniform_development_runs_are_not_eligible(tmp_path):
    write_lines(tmp_path / "answers.jsonl")
    assert runner.uncountable(tmp_path)
    write_lines(tmp_path / "answers.jsonl", {"id": "a", "column": None})
    write_lines(tmp_path / "details.jsonl", {"id": "a", "run": {"held_out": True, "timeout": 900, "development_split": True}})
    assert runner.uncountable(tmp_path)


@pytest.mark.parametrize("admission", ["suggest", "confirm_required", "auto"])
def test_staged_decisions_are_not_correct_settlement(admission):
    details = {"decisions": [{"field": "counter_account", "column": 4, "status": "suggested", "admission": admission}]}
    assert practice.case(4, {"column": 4}, details, None)[0]["whole"] == "open"


def test_a_missing_column_is_not_a_negative_answer():
    assert practice.case(None, {"column": None}, {}, None)[0]["whole"] == "open"
    with pytest.raises(ValueError):
        practice.case(None, {"joined": [["a", 2]], "routes": []}, {}, None)


def contribution(monkeypatch, folder):
    monkeypatch.setattr("sys.argv", ["review_contribution.py", str(folder), "--truth", str(folder / "truth.jsonl"), "--cases"])
    practice.main()


@pytest.mark.parametrize("fault", ["empty", "number", "null_missing", "duplicate_truth", "duplicate_answer",
                                  "duplicate_detail", "duplicate_look", "foreign_answer", "foreign_look", "held_out", "wrong_kind"])
def test_practice_command_rejects_invalid_evidence(tmp_path, monkeypatch, capsys, fault):
    row = {"id": "a", "column": None}
    truth = tmp_path / "truth.jsonl"
    write_lines(truth, *([] if fault == "empty" else [row] * (1 + (fault == "duplicate_truth"))))
    if fault != "empty":
        answer = ({"id": "a", "joined": [], "routes": []} if fault == "number" else {"id": "a"} if fault == "null_missing"
                  else {**row, "id": "foreign" if fault == "foreign_answer" else "a"})
        write_lines(tmp_path / "answers.jsonl", *[answer] * (1 + (fault == "duplicate_answer")))
        detail = {"id": "a", "run": {"held_out": fault == "held_out", "kind": "number" if fault == "wrong_kind" else "import-party"}}
        write_lines(tmp_path / "details.jsonl", *[detail] * (1 + (fault == "duplicate_detail")))
        if fault in ("duplicate_look", "foreign_look"):
            write_lines(tmp_path / "looked.jsonl", *[{"id": "a" if fault == "duplicate_look" else "b", "yes": True}] *
                        (2 if fault == "duplicate_look" else 1))
    with pytest.raises(SystemExit):
        contribution(monkeypatch, tmp_path)
    assert not capsys.readouterr().out


def test_practice_report_preserves_truth_and_separates_proposal_rule_and_refusal(tmp_path, monkeypatch, capsys):
    names = ("offer", "rule", "refusal", "empty", "missing")
    write_lines(tmp_path / "truth.jsonl", *[{"id": name, "column": truth} for name, truth in zip(names, (4, 4, None, None, 3))])
    write_lines(tmp_path / "answers.jsonl", *[{"id": name, "column": value} for name, value in zip(names, (4, 4, None, None))])
    write_lines(tmp_path / "details.jsonl",
                {"id": "offer", "decisions": [{"field": "counter_account", "status": "suggested", "admission": "confirm_required", "column": 4}]},
                {"id": "rule", "by_rule": True, "import_evidence": {"readback": True, "rule_column": 4}},
                {"id": "refusal", "attempts": [{"position": "c4", "counts": {"party_question": 1}, "reason": "review_evidence_against"}]},
                {"id": "empty"})
    contribution(monkeypatch, tmp_path)
    got = json.loads(capsys.readouterr().out)
    assert got["cases"] == 5 and got["true"] == 3
    assert all(sum(counts.values()) == 5 for counts in got["layers"].values())
    assert got["layers"]["whole"] == {"true_open": 2, "true_right": 1, "false_open": 1, "false_right": 1}
    assert got["proposals"] == {"right": 1, "open": 4}
    assert got["evidence"]["rule_column"] == 1 and got["evidence"]["booking"] is None
    assert got["evidence"]["automatic_adoption"] is None


@pytest.mark.parametrize("mutation", ["revision", "read_only", "source_issue", "pending", "http_error", "two_offers",
                                      "wrong_material", "no_proof", "wrong_runtime", "wrong_position", "eligible", "practice"])
def test_party_offer_needs_a_matching_readback_and_receipt(monkeypatch, mutation, tmp_path):
    from app import db
    from app.services.decisions import heading_meaning, import_queue

    revision = "f" * 64
    position = f"{revision[:12]}:0:1:c4"
    held = mutation != "practice"
    monkeypatch.setattr(heading_meaning, "HELD_OUT", held)
    view = {"import_id": "i", "ready_evidence": {"revision": revision}, "columns": ["a", "b", "c", "d"], "mapping": {}}
    monkeypatch.setattr(runner, "_preview", lambda *_: view)
    waits = []
    monkeypatch.setattr(import_queue, "settle", lambda _, timeout: not waits.append(timeout))
    counts = {"party_question": 1, "claim_supported": int(mutation != "no_proof")}
    if held:
        counts["review_path_accepts"] = 1
    receipt = {"position": position, "outcome": "suggested", "reason": None, "runtime_revision": "runtime",
               "gate_passed": True, "material_sha256": "a" * 64, "counts_json": json.dumps(counts)}
    monkeypatch.setattr(db, "q_raw", lambda *_: [receipt])
    offer = {"position": position if mutation != "wrong_position" else f"{revision[:12]}:1:1:c4",
             "material_sha256": ("a" if mutation != "wrong_material" else "b") * 64,
             "runtime_revision": "runtime" if mutation != "wrong_runtime" else "other",
             "scope": {"preview_revision": revision}, "field": "counter_account", "column": 4,
             "basis": "model_header_choice", "admission": "confirm_required", "status": "suggested"}
    staged = {"revision": revision if mutation != "revision" else "g" * 64, "read_only": mutation == "read_only",
              "pending": int(mutation == "pending"), "source_issue": "source_changed" if mutation == "source_issue" else None,
              "decisions": [offer] * (2 if mutation == "two_offers" else 1)}
    client = SimpleNamespace(post=lambda *_, **__: response({"id": "7"}),
                             get=lambda *_, **__: response(staged, 409 if mutation == "http_error" else 200))
    recorder = SimpleNamespace(clear=lambda: None, first_requests=[{}], readings=[], plans=[],
                               looks=[{"answer": "PARTY"}], reviews=[{"forward": "PARTY", "backward": "PARTY"}])
    ask = lambda: runner.import_party(client, None, {"first": [], "table": "t.csv"}, tmp_path, recorder, 7200)
    if mutation not in ("eligible", "practice"):
        with pytest.raises(runner.Unfinished):
            ask()
    else:
        answer, details, reviewed = ask()
        assert answer == {"asked": True, "path": "review", "column": 4 if held else None}
        assert reviewed == (answer if held else None)
        recorded = details["import_evidence"]
        assert recorded["verified_column"] == 4 and recorded["keeper_only"] is held
        assert recorded["automatic_adoption"] is recorded["booking"] is recorded["withdrawal"] is None
        if not held:
            assert practice.case(4, answer, details, None)[0]["whole"] == "open"
    assert waits == [7200, 7200]


@pytest.mark.parametrize("problem", ["reused_question", "two_digests", "duplicate_key", "missing_file", "invalid_question"])
def test_conflicting_or_missing_seal_records_block_the_command(monkeypatch, tmp_path, problem):
    root = questions(tmp_path, "a", "b")
    manifest = json.loads((root / "seal.json").read_text())
    target = "cases/b/one.csv"
    if problem == "reused_question":
        (root / target).write_bytes((root / "cases/a/one.csv").read_bytes())
        manifest[target] = manifest["cases/a/one.csv"]
    if problem == "two_digests":
        manifest = [{"path": path, "sha256": digest} for path, digest in manifest.items()] + [{"path": target, "sha256": "0" * 64}]
    if problem == "missing_file":
        del manifest[target]
    if problem == "invalid_question":
        with (root / "questions.jsonl").open("ab") as output:
            output.write(b'{"id":"c"\n')
        manifest["questions.jsonl"] = sha256((root / "questions.jsonl").read_bytes()).hexdigest()
    contents = json.dumps(manifest)
    if problem == "duplicate_key":
        contents = '{"questions.jsonl":"0",' + contents[1:]
    (root / "seal.json").write_text(contents)
    with pytest.raises(SystemExit, match="question|seal.json"):
        invoke(monkeypatch, root, "--timeout", "7200", "--fresh", "1")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("log,row", [
    ("starts.jsonl", {"event": "run", "run": {"held_out": False, "kind": "import-party"}, "ids": ["a", "b"]}),
    ("failed.jsonl", {"id": "b", "attempt": 1, "error": "synthetic"}),
    ("starts.jsonl", {"event": "run", "run": {"held_out": True, "kind": "import-party"}, "ids": ["a"]}),
])
def test_the_practice_truth_cannot_omit_a_failed_or_unasked_case(tmp_path, monkeypatch, capsys, log, row):
    write_lines(tmp_path / "truth.jsonl", {"id": "a", "column": 4})
    write_lines(tmp_path / log, row)
    with pytest.raises(SystemExit, match="nothing was counted"):
        contribution(monkeypatch, tmp_path)
    assert not capsys.readouterr().out


def test_unsupported_or_missing_result_does_not_prove_a_negative():
    detail = {"attempts": [{"position": "c1", "counts": {"party_question": 1}}],
              "readings": [[{"readings": {"d1-2b": ["OPEN"], "d3-nano": ["OPEN"]}}]]}
    assert practice.case(None, {"column": None}, detail, None)[0]["whole"] == "open"
    assert practice.case(1, {"column": 1}, {"id": "a"}, None)[0]["whole"] == "open"
    with pytest.raises(ValueError):
        practice.case(2, {"column": 2}, detail, None)


@pytest.mark.parametrize("elapsed,success", [(7199, True), (7200, False), (7201, False)])
def test_number_decision_keeps_its_own_deadline_after_two_files(monkeypatch, elapsed, success):
    from contextlib import nullcontext

    clock = Clock(0)
    waits = []

    def imported(client, case_id, name, contents, timeout):
        assert timeout == 600
        clock.now += 599

    def idle(timeout):
        waits.append((clock.now, timeout))
        clock.now += elapsed
        return True  # A late "idle" must still lose to the original deadline.

    monkeypatch.setattr(number, "time", clock)
    monkeypatch.setattr(number, "_import", imported)
    monkeypatch.setattr(number, "_joined", lambda _: [])
    monkeypatch.setattr(number, "measuring", lambda _: nullcontext())
    clock.app = SimpleNamespace(state=SimpleNamespace(model_runtime=None))
    monkeypatch.setattr(number.queue, "for_app", lambda _: SimpleNamespace(wait_idle=idle))
    monkeypatch.setattr(number.analysis_snapshot, "revision", lambda _: "r")
    monkeypatch.setattr(number.number_question, "candidates", lambda *_: [])
    monkeypatch.setattr(number.number_question, "pending", lambda _: [])
    monkeypatch.setattr(clock, "get", lambda *_, **__: response({}))
    monkeypatch.setattr(clock, "post", lambda *_, **__: response({"canvas_id": 1}))
    monkeypatch.setattr(number.db, "q_raw", lambda sql, _: (
        [{"source_id": 1, "filename": "a"}, {"source_id": 2, "filename": "b"}] if "from import_sources" in sql else []))
    case = {"id": "a", "files": ["a", "b"], "books": [], "credits": []}
    ask = lambda: number.answer(clock, 1, case, {"a": b"a", "b": b"b"}, timeout=7200)
    if success:
        assert ask()["asked"] is False
    else:
        with pytest.raises(number.Unfinished, match="questions_timeout"):
            ask()
    assert waits == [(1198, 7200)]
