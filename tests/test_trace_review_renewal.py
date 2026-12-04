"""A trace-review token stays usable while nothing it read changed (F30), through the public API.

The review window used to lapse after 15 minutes even when the case, the
canvas and the sources were exactly as read. It now has no time limit; a
changed revision or a deleted canvas still rejects it as before.
"""
import pytest

from test_proven_destinations import A, B, D, imported, rows_by, statement


@pytest.fixture
def clock(monkeypatch):
    """The review's clock, moved by hand; a review without a time limit never reads it."""
    from app.services import trace_review
    now = [10_000.0]
    monkeypatch.setattr(trace_review, "monotonic", lambda: now[0], raising=False)
    return now


def opened(client, cid, anchor):
    response = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
    assert response.status_code == 200, response.text
    return response.json()["review"]["token"]


def summary(client, cid, token):
    return client.post("/api/context/summary", json={"case_id": cid, "canvas_id": 0, "flow_ids": []},
                       headers={"X-FundsTrace-Review": token})


def case_with_anchor(client, make_case):
    cid = make_case("SYN review renewal")
    imported(client, cid, statement(A, ("2026-05-06 09:00:00", B, "进", "100.00"),
                                    ("2026-05-06 10:00:00", D, "出", "100.00")), "a.csv")
    return cid, rows_by(client, cid)[(B, A, "100.00")]


def test_an_unchanged_review_renews_past_its_window(client, make_case, clock):
    cid, anchor = case_with_anchor(client, make_case)
    token = opened(client, cid, anchor)
    clock[0] += 901
    assert summary(client, cid, token).status_code == 200
    # Renewed from its last use, not from when it was opened.
    clock[0] += 899
    assert summary(client, cid, token).status_code == 200
    clock[0] += 901
    assert summary(client, cid, token).status_code == 200


def test_a_changed_source_revision_still_rejects_the_review(client, make_case, clock):
    cid, anchor = case_with_anchor(client, make_case)
    token = opened(client, cid, anchor)
    imported(client, cid, statement(D, ("2026-05-06 10:00:00", A, "进", "100.00")), "d.csv")
    clock[0] += 901
    response = summary(client, cid, token)
    assert response.status_code == 409


def test_a_changed_canvas_still_rejects_the_review(client, make_case, clock):
    cid, anchor = case_with_anchor(client, make_case)
    canvas = client.post("/api/canvases/save", json={"case_id": cid, "name": "SYN canvas", "snapshot": {}}).json()["canvas_id"]
    response = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": canvas, "x": 5, "review": "true"})
    assert response.status_code == 200, response.text
    token = response.json()["review"]["token"]
    assert client.delete(f"/api/canvases/{canvas}", params={"case_id": cid}).status_code == 200
    clock[0] += 901
    rejected = client.post("/api/context/summary", json={"case_id": cid, "canvas_id": canvas, "flow_ids": []},
                           headers={"X-FundsTrace-Review": token})
    assert rejected.status_code == 409
