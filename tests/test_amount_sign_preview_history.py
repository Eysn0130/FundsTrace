"""Frozen previews must not silently switch their postings on a version change."""
import json

import pytest

from app import amount_sign_history, db, import_preview_cache, table_amount_sign
from app.services import imports
from test_automatic_table_import import preview
from test_flag_inverted_segment import HEADING, book, rows
from test_folder_evidence import complete
from test_signed_amount_direction import _observations


def _request(view):
    return json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                               [view["import_id"]])[0]["request_json"])


def _preview_as(client, case, content, version, monkeypatch):
    with monkeypatch.context() as old:
        old.setattr(imports, "AMOUNT_SIGN_READING", version)
        old.setitem(imports._READING_GATES, "amount_sign", (version, table_amount_sign.REPREVIEW))
        view = preview(client, case, content)
    # The user's next launch cannot reuse a parsed plan from the previous process.
    import_preview_cache.discard(view["import_id"])
    assert _request(view)["_readings"]["amount_sign"] == version
    return view


@pytest.mark.parametrize("version", [3, 4, 5])
@pytest.mark.parametrize("scenario", ["regular", "inverse", "cards", "blank"])
def test_only_unchanged_postings_can_use_the_original_preview(client, make_case, monkeypatch, version, scenario):
    case = make_case()
    lines = rows("SYN-B", count=30, inverted=scenario != "regular", blank_at=15 if scenario == "blank" else None)
    if scenario == "cards":
        header = HEADING.rstrip() + ",交易卡号"
        content = ("\n".join([header, *(line + f",SYN-CARD{n // 15}" for n, line in enumerate(lines))]) + "\n").encode()
    else:
        content = book(lines)
    view = _preview_as(client, case, content, version, monkeypatch)
    # Each card's 15 rows fall below the 20-step threshold. Only v4 combined
    # the two cards. v4 also dropped the missing balance before choosing signs.
    held = {"regular": (0, 0, 0), "inverse": (0, 1, 1), "cards": (0, 1, 0), "blank": (0, 2, 3)}
    expected = held[scenario]
    assert view["table_summary"]["unresolved"] == expected[version - 3]
    job = complete(client, case, view, ready=True)
    if expected[version - 3] != expected[-1]:
        assert job["stage"] == "error" and job["error_code"] == table_amount_sign.REPREVIEW
        assert not _observations(client, case)
    else:
        assert job["stage"] == "done"
        assert job["result"]["ok"] == 30 - expected[-1]
        assert job["result"]["readings"]["amount_sign"] == table_amount_sign.READING
        omitted = {0, 15, 16} if scenario == "blank" else {0} if scenario == "inverse" else set()
        actual = {row["trade_time"]: (row["payer_account"], row["payee_account"])
                  for row in _observations(client, case)}
        wanted = {}
        for n in range(30):
            if n in omitted:
                continue
            incoming = (n % 3 != 2) != (scenario == "cards")
            peer = f"SYN-PEER{n % 4}"
            wanted[f"2026-01-01 10:{n:02d}:00"] = (peer, "SYN-B") if incoming else ("SYN-B", peer)
        assert actual == wanted


@pytest.mark.parametrize("version", [1, 2, 999, "5", False, 4.0])
def test_unreplayable_version_requires_a_fresh_preview(client, make_case, version):
    case = make_case()
    view = preview(client, case, book(rows("SYN-B", inverted=False)))
    request = _request(view)
    request["_readings"]["amount_sign"] = version
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), view["import_id"]])
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "error" and job["error_code"] == "amount_sign_repreview"
    assert not _observations(client, case)


def test_replay_is_not_a_new_upload_default():
    assert amount_sign_history.saved(None, table_amount_sign.VERSION) is False
    assert amount_sign_history.saved(table_amount_sign.VERSION, table_amount_sign.VERSION) is True
    for value in (3, 4, 5):
        assert amount_sign_history.saved(value, 6) == value
    with pytest.raises(ValueError):
        amount_sign_history.inverted(True, [], set(), unlocated=False)
