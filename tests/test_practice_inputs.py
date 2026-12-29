"""The guard, and that watching changes nothing and keeps what went over the wire (stub models, invented question)."""
import json, sys
from hashlib import sha256
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/practice"))
import practice_inputs as tool
from test_decisions_import_queue import models  # noqa: F401


def _set(folder, name="practice"):
    path = folder / name; path.mkdir(parents=True)
    (path / "questions.jsonl").write_text('{"id":"a"}\n')
    listed = folder / "list.json"
    listed.write_text(json.dumps({"sets": [{"path": str(path), "questions_sha256": sha256(b'{"id":"a"}\n').hexdigest()}]}))
    return path, listed


def test_only_a_named_unchanged_set_that_is_not_apart_runs(tmp_path):
    path, listed = _set(tmp_path)
    tool.allowed(path, listed)
    (path / "truth.jsonl").touch()
    with pytest.raises(SystemExit): tool.allowed(path, listed)
    (path / "truth.jsonl").unlink()
    (path / "questions.jsonl").write_text('{"id":"b"}\n')
    with pytest.raises(SystemExit): tool.allowed(path, listed)
    for name in ("sealed-1", "x-真值与预留", "keeper/one"):
        with pytest.raises(SystemExit): tool.allowed(*_set(tmp_path / name.replace("/", "-"), name))
    other = tmp_path / "other"; other.mkdir(); (other / "questions.jsonl").write_text('{"id":"a"}\n')
    with pytest.raises(SystemExit): tool.allowed(other, listed)


def test_what_went_over_the_wire_is_kept(client, models, tmp_path):  # noqa: F811
    from app.services import desktop_model_trial as native, official_review_gateway as gateway
    from app.services.decisions import heading_meaning as meaning
    seen, rule = models
    rule["answer"] = lambda role, text: ("OWN", .95)
    runtime = client.app.state.model_runtime
    kept = tool.Kept(tmp_path / "inputs.jsonl"); kept.begin("case", 1)
    def ask():
        with runtime.lease() as provider:
            return {t: a.choice for t, a in native.first_answers(provider, *meaning.packet(meaning.OWN_NUMBER, "卡号", "every_row"), None).items()}
    before = ask(); sent = [text for _, text in seen]; seen.clear()
    off = tool.watch(kept, native, gateway)
    try: after = ask()
    finally: off()
    assert before == after and [text for _, text in seen] == sent
    lines = [json.loads(line) for line in (tmp_path / "inputs.jsonl").read_text().splitlines()]
    assert [line["n"] for line in lines] == [1, 2] and all(line["id"] == "case" and line["error"] is None for line in lines)
    assert [line["request"] for line in lines] == [json.loads(text) for text in sent]
    assert all(line["response"] for line in lines)
    ask(); assert len((tmp_path / "inputs.jsonl").read_text().splitlines()) == 2
