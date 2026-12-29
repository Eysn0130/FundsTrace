"""One batch of a question pack, asked of the real local model over the synthetic book `second`. Started by run_pack.py."""
from datetime import date
import json
import os

import test_canvas_questions as plain
from app.services import canvas_dates
from test_canvas_questions import *  # noqa: F401,F403

for name in [name for name in globals() if name.startswith("test_")]:
    del globals()[name]


def test_pack(client, make_case, tmp_path, monkeypatch):
    batch = json.load(open(os.environ["FT_PACK_BATCH"], encoding="utf-8"))
    rows, files, _ = plain.book("second")
    monkeypatch.setattr(plain, "book", lambda name: (rows, files, [(one["id"], one["text"], []) for one in batch]))
    monkeypatch.setattr(canvas_dates, "today", lambda: date(2026, 12, 29))
    monkeypatch.setattr(plain, "judge", lambda *a: [])  # Right or wrong is told elsewhere, by whoever holds the truth.
    monkeypatch.delenv("FT_QUESTIONS", raising=False)
    monkeypatch.setenv("FT_QUESTIONS_BOOK", "second")
    plain.test_plain_questions(client, make_case, tmp_path, monkeypatch)
