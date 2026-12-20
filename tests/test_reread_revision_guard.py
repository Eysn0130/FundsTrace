"""Only the precise P5 write shown when the user confirmed may be undone."""
from concurrent.futures import ThreadPoolExecutor
import threading

import pytest

from app.services import upgrade_reread
from test_upgrade_reread import counted, facts, old_case, status, tracked, upgrade

pytestmark = pytest.mark.usefixtures("former_amount_sign_reading")


def _current(client, cid, monkeypatch):
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert counted(client, cid) == (3, "150.00")
    return status(client, cid)


def test_revert_requires_an_explicit_current_write(client, old_case, database, monkeypatch):
    cid = old_case
    current = _current(client, cid, monkeypatch)
    url = f"/api/v1/cases/{cid}/reread/revert"
    before = facts(database, cid), tracked(database, cid)
    for body in (None, {}, {"expected_revision": ""}, {"expected_revision": 1},
                 {"expected_revision": "F" * 32}, {"expected_revision": "a" * 32, "another": 1}):
        response = client.post(url, json=body)
        assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_request"
        assert (facts(database, cid), tracked(database, cid)) == before
    stale = client.post(url, json={"expected_revision": "0" * 32})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "reread_revision_changed"
    assert status(client, cid) == current
    assert (facts(database, cid), tracked(database, cid)) == before


def test_an_old_confirmation_cannot_revert_the_same_contents_after_reapplying(client, old_case, database, monkeypatch):
    cid = old_case
    original = _current(client, cid, monkeypatch)
    url = f"/api/v1/cases/{cid}/reread"
    def revision():
        return client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["analysis_revision"]

    first = {"expected_revision": revision()}
    client.post(url + "/revert", json=first).raise_for_status()
    assert counted(client, cid) == (2, "130.00")
    client.post(url + "/apply").raise_for_status()
    upgrade_reread.wait_idle()
    latest = status(client, cid)
    assert latest["state"] == "current" and latest["generation"] == original["generation"]
    assert counted(client, cid) == (3, "150.00")
    second = {"expected_revision": revision()}
    before = facts(database, cid), tracked(database, cid)
    assert first != second
    stale = client.post(url + "/revert", json=first)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "reread_revision_changed"
    assert (facts(database, cid), tracked(database, cid)) == before
    assert latest == status(client, cid)
    assert latest["revert_revision"] == second["expected_revision"]
    assert original["revert_revision"] == first["expected_revision"]
    assert client.post(url + "/revert", json=second).raise_for_status().json()["revert_revision"] is None
    assert counted(client, cid) == (2, "130.00")


def test_two_windows_can_revert_a_revision_only_once(client, old_case, monkeypatch):
    cid = old_case
    first = _current(client, cid, monkeypatch)
    url = f"/api/v1/cases/{cid}/reread/revert"
    barrier = threading.Barrier(2)

    def submit():
        barrier.wait(timeout=10)
        return client.post(url, json={"expected_revision": first["revert_revision"]}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(submit) for _ in range(2)]
        assert sorted(r.result(timeout=30) for r in requests) == [200, 409]
    assert counted(client, cid) == (2, "130.00")
    assert status(client, cid)["state"] == "reverted"
