"""The maintenance replay of review questions (scripts/review_replay.py), on stand-ins only."""
import json
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import review_replay as replay  # noqa: E402


class FakeBackend:
    """The three routes the replay uses: the card, its readback, the case's queue status, and revocation."""

    def __init__(self, pending_polls=2, final=None):
        self.calls = []
        self.left = pending_polls
        self.final = final or [{"domain": "pair", "position": "group:k1", "state": "unresolved"},
                               {"domain": "trace", "position": "step:0:7:target", "state": "verified",
                                "result": "range"}]

    def _card(self, token, checks):
        return {"review": {"token": token, "model_checks": checks, "model_check": checks[0]}}

    def request(self, method, path, headers=None, body=None):
        self.calls.append((method, path, dict(headers or {})))
        if path == "/api/track/bulk":
            self.tracked = body
            return 200, {"detail": [{"anchor_id": str(body["flow_ids"][0]), "reason": "pending"}],
                         "skipped_not_main": []}
        if method == "DELETE":
            return 200, {"ok": True}
        if "/decisions/status" in path:
            self.left -= 1
            pending = [{"domain": c["domain"], "position": c["position"]} for c in self.final] if self.left > 0 else []
            return 200, {"busy": bool(pending), "pending": pending}
        if headers and replay.REVIEW_HEADER in headers:
            return 200, self._card("b" * 32, self.final)
        return 200, self._card("a" * 32, [{**check, "state": "pending"} for check in self.final])


def _clock():
    now = [0.0]

    def clock():
        return now[0]

    def sleep(seconds):
        now[0] += seconds
    return clock, sleep


def test_replay_waits_for_the_queue_then_reads_back_and_revokes_every_token():
    backend = FakeBackend()
    clock, sleep = _clock()
    reply = replay.replay_one(backend, {"id": "t1", "case_id": 3, "canvas_id": 0, "anchor_id": 7},
                              timeout=100, poll=5, clock=clock, sleep=sleep)
    assert [check["state"] for check in reply["checks"]] == ["unresolved", "verified"]
    assert reply["checks"][1]["result"] == "range"
    assert "timed_out" not in reply
    readbacks = [call for call in backend.calls if call[0] == "GET" and replay.REVIEW_HEADER in call[2]]
    assert len(readbacks) == 1 and readbacks[0][2][replay.REVIEW_HEADER] == "a" * 32
    revoked = {call[2][replay.REVIEW_HEADER] for call in backend.calls if call[0] == "DELETE"}
    assert revoked == {"a" * 32, "b" * 32}
    assert all(call[2] == {} or replay.REVIEW_HEADER in call[2] for call in backend.calls)


def test_replay_marks_a_question_still_pending_at_its_time_limit():
    backend = FakeBackend(pending_polls=10 ** 6)
    clock, sleep = _clock()
    reply = replay.replay_one(backend, {"id": "t1", "case_id": 3, "canvas_id": 0, "anchor_id": 7},
                              timeout=20, poll=5, clock=clock, sleep=sleep)
    assert reply["timed_out"] is True
    assert {check["state"] for check in reply["checks"]} == {"pending"}
    assert any(call[0] == "DELETE" for call in backend.calls)


def test_questions_and_truth_are_checked_before_anything_runs(tmp_path):
    questions = tmp_path / "q.jsonl"
    questions.write_text('{"id":"t1","case_id":1,"canvas_id":0,"anchor_id":5}\n\n'
                         '{"id":"t2","case_id":1,"canvas_id":0,"anchor_id":6}\n', encoding="utf-8")
    listed = replay.read_questions(questions)
    assert [item["id"] for item in listed] == ["t1", "t2"]
    questions.write_text('{"id":"t1","case_id":1,"canvas_id":0,"anchor_id":5}\n'
                         '{"id":"t1","case_id":1,"canvas_id":0,"anchor_id":6}\n', encoding="utf-8")
    with pytest.raises(ValueError):
        replay.read_questions(questions)
    truth = tmp_path / "truth.json"
    truth.write_text(json.dumps({"t1": {"trace": "destination", "pair": 9}}), encoding="utf-8")
    assert replay.read_truth(truth, listed) == {"t1": {"trace": "destination", "pair": 9}}
    for bad in ({"t9": {}}, {"t1": {"trace": "R1"}}, {"t1": {"pair": "9"}}, {"t1": {"import": "x"}}):
        truth.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(ValueError):
            replay.read_truth(truth, listed)


def test_receipts_are_read_as_codes_and_counts_from_the_copy(tmp_path):
    path = tmp_path / "fund.duckdb"
    connection = duckdb.connect(str(path))
    connection.execute("""create table model_attempts (case_id integer, domain varchar, position varchar,
        binding_sha256 varchar, outcome varchar, reason varchar, gate_passed boolean, counts_json varchar,
        material_sha256 varchar, runtime_revision varchar, recorded_at timestamp)""")
    connection.execute("create table mirror_pairs (case_id integer, flow_id bigint, kept_id bigint, peer_id bigint, rule varchar)")
    connection.execute("""insert into model_attempts values
        (1,'trace','step:0:7:target','a','failed','investigation_timeout',null,'{"review_tool_calls":2}',null,'r1','2026-12-17 01:00:00'),
        (1,'trace','step:0:7:target','b','adopted',null,true,'{"review_tool_calls":3}',null,'r2','2026-12-17 02:00:00')""")
    connection.execute("insert into mirror_pairs values (1, 7, 7, 9, 'model')")
    connection.close()
    found = replay.attempts(path, {(1, "trace", "step:0:7:target"), (1, "pair", "group:x")})
    assert found == {(1, "trace", "step:0:7:target"): {"outcome": "adopted", "reason": None, "gate_passed": True,
                                                       "counts": {"review_tool_calls": 3}, "runtime_revision": "r2"}}
    assert replay.peers(path, {(1, 7), (1, 8)}) == {(1, 7): 9, (1, 8): None}


def test_only_an_adopted_answer_is_scored_against_the_truth():
    adopted = {"outcome": "adopted", "reason": None, "counts": {}}
    verified = {"domain": "trace", "state": "verified", "result": "destination"}
    assert replay.judge("trace", verified, adopted, "destination") == "correct"
    assert replay.judge("trace", verified, adopted, "range") == "wrong"
    assert replay.judge("trace", verified, adopted, None) == "adopted"
    # Settled by the rule: no model attempt was adopted.
    assert replay.judge("trace", verified, None, "destination") == "rule"
    pair = {"domain": "pair", "state": "verified"}
    assert replay.judge("pair", pair, adopted, 9, peer_before=None, peer_after=9) == "correct"
    assert replay.judge("pair", pair, adopted, 9, peer_before=None, peer_after=8) == "wrong"
    # An adopted receipt without a new pairing on the copy is reported, never scored.
    assert replay.judge("pair", pair, adopted, 9, peer_before=9, peer_after=9) == "inconsistent"
    assert replay.judge("pair", pair, None, 9, peer_before=9, peer_after=9) == "rule"
    unresolved = {"domain": "pair", "state": "unresolved"}
    classes = {"proof_failed": "unfinished", "window_empty": "undecidable"}
    assert replay.judge("pair", unresolved, {"outcome": "undecided", "reason": "review_abstained"}, 9) == "abstained"
    assert replay.judge("pair", unresolved, {"outcome": "undecided", "reason": "window_empty"}, 9,
                        classes=classes) == "undecidable"
    assert replay.judge("pair", None, None, 9) == "no_question"
    assert replay.judge("trace", {"domain": "trace", "state": "pending"}, None, None) == "unfinished"


def test_two_reports_are_compared_question_by_question():
    first = {"questions": [{"id": "t1", "judged": {"pair": "unfinished", "trace": "correct"}},
                           {"id": "t2", "judged": {"pair": "correct", "trace": "abstained"}},
                           {"id": "t3", "judged": {"pair": "abstained", "trace": "rule"}}]}
    second = {"questions": [{"id": "t1", "judged": {"pair": "correct", "trace": "correct"}},
                            {"id": "t2", "judged": {"pair": "wrong", "trace": "abstained"}},
                            {"id": "t4", "judged": {"pair": "correct", "trace": "rule"}}]}
    result = replay.compare(first, second)
    assert result["pair"]["better"] == 1 and result["pair"]["worse"] == 1
    assert [item["id"] for item in result["pair"]["changed"]] == ["t1", "t2"]
    assert result["trace"]["changed"] == []
    assert result["only_first"] == ["t3"] and result["only_second"] == ["t4"]


def test_a_run_refuses_to_reuse_a_folder(tmp_path):
    snapshot = tmp_path / "snap"
    snapshot.mkdir()
    (snapshot / "fund.duckdb").write_bytes(b"")
    (tmp_path / "q.jsonl").write_text('{"id":"t1","case_id":1,"canvas_id":0,"anchor_id":5}\n', encoding="utf-8")
    (tmp_path / "rt.json").write_text("{}", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(SystemExit):
        replay.main(["run", "--snapshot", str(snapshot), "--work", str(work), "--questions", str(tmp_path / "q.jsonl"),
                     "--runtime", str(tmp_path / "rt.json"), "--out", str(tmp_path / "out.json")])


def test_a_question_id_names_its_capture_folder_and_so_holds_no_path():
    for bad in ("../t1", "a/b", "..", ""):
        line = json.dumps({"id": bad, "case_id": 1, "canvas_id": 0, "anchor_id": 5})
        path = Path(replay.__file__).parent.parent / "tests"  # any folder; the file is written below
        with pytest.raises(ValueError):
            replay.read_questions(_lines(path, line))


def _lines(_folder, text):
    import tempfile
    handle = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8")
    handle.write(text + "\n")
    handle.close()
    return handle.name


def test_the_capture_must_be_new_and_outside_the_checkout(tmp_path):
    snapshot = tmp_path / "snap"
    snapshot.mkdir()
    (snapshot / "fund.duckdb").write_bytes(b"")
    (tmp_path / "q.jsonl").write_text('{"id":"t1","case_id":1,"canvas_id":0,"anchor_id":5}\n', encoding="utf-8")
    inside = Path(replay.ROOT) / "capture-here"
    for capture in (inside, tmp_path):
        with pytest.raises(SystemExit):
            replay.main(["run", "--snapshot", str(snapshot), "--work", str(tmp_path / "work"),
                         "--questions", str(tmp_path / "q.jsonl"), "--capture", str(capture),
                         "--out", str(tmp_path / "out.json")])
    assert not inside.exists() and not (tmp_path / "work").exists()


def test_each_question_takes_the_exchanges_captured_while_it_ran(tmp_path):
    incoming = tmp_path / "cap" / "_incoming"
    incoming.mkdir(parents=True)
    for name in ("00001-first.json", "00002-first.json", "00003-review.json"):
        (incoming / name).write_text("{}", encoding="utf-8")
    (incoming / "00004-review.part").write_text("{", encoding="utf-8")  # still being written: stays
    assert replay.file_capture(incoming, tmp_path / "cap" / "t1") == 3
    assert sorted(path.name for path in (tmp_path / "cap" / "t1").iterdir()) == [
        "00001-first.json", "00002-first.json", "00003-review.json"]
    assert [path.name for path in incoming.iterdir()] == ["00004-review.part"]
    assert replay.file_capture(incoming, tmp_path / "cap" / "t2") == 0 and not (tmp_path / "cap" / "t2").exists()


def test_the_host_opens_only_the_switches_it_finds_and_records_each_exchange(tmp_path, monkeypatch):
    import review_replay_host as host
    from app.services import desktop_model_trial, official_review_gateway
    from app.services.decisions import trace_route

    monkeypatch.setattr(trace_route, "MODEL_PATH", False, raising=False)
    opened = host.open_paths()
    assert "app.services.decisions.trace_route.MODEL_PATH" in opened and trace_route.MODEL_PATH is True

    monkeypatch.setattr(desktop_model_trial._LoopbackProvider, "_request",
                        lambda self, tag, route, payload, **_: {"answer": "R1", "tag": tag})
    monkeypatch.setattr(official_review_gateway.OfficialReviewProvider, "_forward",
                        lambda self, path, raw, **_: b"data: {}\n\n")
    capture = host.Capture(tmp_path / "in")
    host.install_capture(capture)
    assert desktop_model_trial._LoopbackProvider._request(None, "d1-2b", "/v1/systemone", {"q": "原值"}) == {
        "answer": "R1", "tag": "d1-2b"}
    official_review_gateway.OfficialReviewProvider._forward(None, "/v1/chat", "请求".encode(), sending=None)
    first, review = sorted((tmp_path / "in").iterdir())[:2]
    assert first.name == "00001-first.json" and review.name == "00002-review.json"
    desktop_model_trial._LoopbackProvider._request(None, "qwen35-9b", "/tokenize", {"content": "x"})
    assert sorted(path.name for path in (tmp_path / "in").iterdir())[-1] == "00003-count.json"
    assert json.loads(first.read_text(encoding="utf-8"))["request"] == {"q": "原值"}
    recorded = json.loads(review.read_text(encoding="utf-8"))
    assert recorded["request"] == "请求" and recorded["reply"].startswith("data:")


def test_the_runtime_object_links_checked_weights_beside_their_list(tmp_path, monkeypatch):
    import hashlib
    models = tmp_path / "models"
    models.mkdir()
    files = []
    for role, name in (("d1-2b", "a.gguf"), ("d3-nano", "b.gguf")):
        (models / name).write_bytes(name.encode() * 10)
        files.append({"id": role, "name": name, "bytes": len(name.encode() * 10),
                      "sha256": hashlib.sha256(name.encode() * 10).hexdigest()})
    root = tmp_path / "root"
    (root / "desktop").mkdir(parents=True)
    (root / "desktop" / "model-manifest.json").write_text(json.dumps({"files": files}), encoding="utf-8")
    monkeypatch.setattr(replay, "ROOT", root)
    runtime = replay.make_runtime(models, tmp_path / "llama-server", None, None, tmp_path / "w")
    assert set(runtime["weights"]) == {"d1-2b", "d3-nano"} and runtime["lowMemory"] is False and "review" not in runtime
    listed = json.loads((tmp_path / "w" / "verified.json").read_text(encoding="utf-8"))["files"]
    assert set(listed) == {"a.gguf", "b.gguf"} and (tmp_path / "w" / "a.gguf").resolve() == models / "a.gguf"
    (models / "b.gguf").write_bytes(b"x" * len(b"b.gguf" * 10))
    with pytest.raises(SystemExit):
        replay.make_runtime(models, tmp_path / "llama-server", None, None, tmp_path / "w2")


def test_the_host_takes_a_staged_review_and_keeps_every_other_runtime_check(tmp_path):
    import desktop_backend
    import review_replay_host as host

    product = desktop_backend._valid_model_runtime
    try:
        valid = host.accept_staged_review(desktop_backend)
        weights = {role: {"path": str(tmp_path / f"{role}.gguf"), "bytes": 1, "sha256": "0" * 64}
                   for role in desktop_backend._MODEL_ROLES}
        base = {"server": str(tmp_path / "llama-server"), "lowMemory": False, "weights": weights}
        staged = {**base, "review": {"runtime": str(tmp_path / "files"), "node": str(tmp_path / "node")}}
        assert product(staged) is False and valid(staged) is True
        assert valid({**staged, "review": {"runtime": "files", "node": str(tmp_path / "node")}}) is False
        assert valid({**staged, "lowMemory": "no"}) is False
        installed = {**base, "review": {"archive": str(tmp_path / "a"), "unpackRoot": str(tmp_path / "u"),
                                        "node": str(tmp_path / "node")}}
        assert valid(installed) is product(installed) is True
    finally:
        desktop_backend._valid_model_runtime = product


def test_tracking_first_sends_the_users_trace_of_the_anchor_then_opens_its_card():
    backend = FakeBackend()
    clock, sleep = _clock()
    reply = replay.replay_one(backend, {"id": "t1", "case_id": 3, "canvas_id": 0, "anchor_id": 77}, timeout=100,
                              clock=clock, sleep=sleep, track=True)
    assert backend.calls[0][:2] == ("POST", "/api/track/bulk")
    assert backend.tracked == {"case_id": 3, "canvas_id": 0, "flow_ids": [77], "direction": "target", "x": replay.TRACK_X}
    assert backend.calls[1][0] == "GET" and backend.calls[1][1].startswith("/api/context/77?review=true")
    assert reply["tracked"] == {"http": 200, "reason": "pending", "not_main": False}


def test_the_next_question_waits_for_the_case_queue_to_be_idle():
    class Busy:
        def __init__(self):
            self.left = 2

        def request(self, method, path, headers=None, body=None):
            self.left -= 1
            return 200, {"busy": self.left > 0, "pending": []}

    clock, sleep = _clock()
    assert replay.wait_idle(Busy(), 3, timeout=60, clock=clock, sleep=sleep) is True
    stuck = type("Stuck", (), {"request": lambda self, *a, **k: (200, {"busy": True, "pending": []})})()
    assert replay.wait_idle(stuck, 3, timeout=12, poll=5, clock=clock, sleep=sleep) is False


def test_the_host_sets_one_reasoning_allowance_and_names_the_reviewer_after_it(monkeypatch):
    import review_replay_host as host
    from app.services.decisions import review

    for name in ("BLIND_REASONING", "TOOL_TURN_REASONING", "FINAL_REASONING", "REVIEW_VERSION"):
        monkeypatch.setattr(review, name, getattr(review, name))
    name = host.set_reasoning(0)
    assert (review.BLIND_REASONING, review.TOOL_TURN_REASONING, review.FINAL_REASONING) == (0, 0, 0)
    assert "reasoning-0-0-0" in name == review.REVIEW_VERSION
