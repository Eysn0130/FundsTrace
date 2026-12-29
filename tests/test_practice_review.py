"""The option-order comparison of the review's closing answer, with a stand-in that always takes the last option shown."""
import json, os, re, sys
from hashlib import sha256
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/practice"))
import practice_inputs
import review_compare as tool


def test_every_form_shows_the_same_words_and_answers_come_back_as_codes(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from app.services import model_runtime
    from app.services.decisions import heading_meaning as m, review
    folder = tmp_path / "set"; folder.mkdir()
    text = json.dumps({"id": "a", "heading": "介质号", "table": ["日期", "介质号", "余额"]}, ensure_ascii=False) + "\n"
    (folder / "questions.jsonl").write_text(text, encoding="utf-8")
    listed = tmp_path / "list.json"; listed.write_text(json.dumps({"sets": [{"path": "set", "questions_sha256": sha256(text.encode()).hexdigest()}]}))
    (tmp_path / "runtime.json").write_text("{}")
    asked = []

    class Runtime:
        @contextmanager
        def lease(self, roles):
            assert roles == ("qwen35-9b",)
            yield object()
        def close(self): pass
    monkeypatch.setattr(model_runtime, "from_bootstrap", lambda config: Runtime())
    monkeypatch.setattr(review, "ready", lambda provider: True)
    monkeypatch.setattr(review, "choice", lambda provider, text, question, options: asked.append((text, question, options)) or list(options)[-1])
    monkeypatch.setattr(sys, "argv", ["x", os.getcwd(), str(listed), "--set", str(folder), "--out", str(tmp_path / "out"), "--runtime", str(tmp_path / "runtime.json")])
    tool.main()
    read = {r["form"]: r for r in map(json.loads, (tmp_path / "out/answers.jsonl").read_text("utf-8").splitlines())}
    codes = {*m.OWN_NUMBER.meanings, m.OPEN}
    assert len({(text, question) for text, question, _ in asked}) == 1 and "余额" in asked[0][0]
    assert len(asked) == 2 + len(codes) + 2 + 2 + 2
    usual, opened = ({frozenset(options.values()) for *_, options in some} for some in (asked[:-4], asked[-4:]))
    assert len(usual) == len(opened) == 1 and next(iter(opened)) ^ next(iter(usual)) == {m._OPEN, practice_inputs.UNSAID_WORDS}
    assert all({*order} == codes and answer == order[-1] for r in read.values() for order, answer in zip(r["orders"], r["answers"], strict=True))
    assert sorted(read["rotated"]["answers"]) == sorted(codes) and read["lettered"]["orders"] == read["shipped"]["orders"]
    assert all(re.fullmatch("[A-E]", key) for key in asked[-1][2])
