"""The comparison script end to end with stand-in models and two invented headings."""
import json, sys
from hashlib import sha256
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/practice"))
import headings_compare as tool
from test_decisions_import_queue import models  # noqa: F401


def test_each_heading_is_asked_twice_under_each_form(client, models, tmp_path, monkeypatch, request):  # noqa: F811
    from app.services import model_runtime
    seen, rule = models
    rule["answer"] = lambda role, text: ("OWN", .95)
    folder = tmp_path / "set"; folder.mkdir()
    text = "".join(json.dumps({"id": i, "heading": h, "table": ["日期", h, "余额"]}, ensure_ascii=False) + "\n" for i, h in (("a", "卡号"), ("b", "担保账号")))
    (folder / "questions.jsonl").write_text(text)
    listed = tmp_path / "list.json"; listed.write_text(json.dumps({"sets": [{"path": str(folder), "questions_sha256": sha256(text.encode()).hexdigest()}]}))
    (tmp_path / "runtime.json").write_text("{}")
    held = client.app.state.model_runtime
    monkeypatch.setattr(model_runtime, "from_bootstrap", lambda config: held)
    monkeypatch.setattr(type(held), "close", lambda self: None)
    import os
    monkeypatch.setattr(sys, "argv", ["x", os.getcwd(), str(listed), "--set", str(folder), "--out", str(tmp_path / "out"), "--runtime", str(tmp_path / "runtime.json")])
    tool.main()
    sent = [json.loads(line) for line in (tmp_path / "out/inputs.jsonl").read_text().splitlines()]
    read = [json.loads(line) for line in (tmp_path / "out/readings.jsonl").read_text().splitlines()]
    forms = ("shipped", "table", "open", "opentable")
    assert len(sent) == 2 * 4 * 2 * 2 and [(r["id"], r["form"]) for r in read] == [(i, form) for i in "ab" for form in forms]
    shipped, table = (next(s["request"] for s in sent if s["id"] == "a" and s["attempt"] == form) for form in ("shipped", "table"))
    assert shipped["questions"] == table["questions"] and table["state"].startswith(shipped["state"]) and "余额" in table["state"] and "余额" not in shipped["state"]
    opened = next(s["request"] for s in sent if s["id"] == "a" and s["attempt"] == "open")
    more, usual = (one["questions"]["choice"]["criteria"] for one in (opened, shipped))
    assert opened["state"] == shipped["state"] and more == {**usual, tool.practice_inputs.UNSAID: tool.practice_inputs.UNSAID_WORDS}
