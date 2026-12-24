"""Neither a review vote nor an investigation can upgrade a suggestion to a ledger fold."""
import json

import pytest

from app import db
from app.services.decisions import calibration
from app.services.desktop_model_trial import Choice
from test_official_review_tools import agent_review, calls, wire
from test_pair_group import _books, _refresh, _runtime, _settled, local, model_path, review, state  # noqa: F401


@pytest.mark.usefixtures("model_path")
@pytest.mark.parametrize("blind", ["R2", "DEFER"])
def test_checked_pair_suggestion_keeps_both_ledgers_open(client, make_case, local, monkeypatch, blind):
    cid, anchor, _, _ = _books(client, make_case, "forced")
    # Four postings of 43.00 plus four bookends of 1.00, and the distant receipt of 43.00. No fold before confirmation.
    assert state(client, cid) == (9, "219.00", 1)
    runtime = _runtime(local, monkeypatch, reviewed=.90)
    monkeypatch.setattr(calibration, "ENTRIES", tuple(entry._replace(action="suggest")
                                                      for entry in calibration.ENTRIES))
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "reason": None, "review": {"state": "ready"}}
    runtime.single_choice = lambda tag, *_: Choice("R2" if tag == "d1-2b" else "R4", .99)

    def answer(text, *args, **kwargs):
        if not kwargs.get("tools"):
            return {"choice": blind}
        return agent_review(runtime, [calls("compare_cells", {"record": 1, "other": 2}),
                                      calls(wire.SUBMIT, {"answer": "R2", "confidence": .96, "basis": ["R1", "R2"],
                                                          "excluded": []}, "call_2")],
                            text, *args, **kwargs)

    runtime.review_counterparty = answer
    opened = review(client, cid, anchor)
    row = _settled(client, cid, "pair")
    assert (row["outcome"], row["reason"]) == ("undecided", "suggestion_only")
    counts = json.loads(row["counts_json"])
    assert counts["review_asked"] == counts["review_tools_forwarded"] == 1
    assert len(runtime.turns) == 2 and runtime.turns[-1]["messages"][-1]["role"] == "tool"
    card = _refresh(client, cid, anchor, opened).raise_for_status().json()
    assert card["analysis_revision"] == opened["analysis_revision"]
    assert card["review"]["model_check"]["state"] == "unresolved"
    assert not card["review"].get("pair_check_receipt")
    assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])
    assert state(client, cid) == (9, "219.00", 1)
