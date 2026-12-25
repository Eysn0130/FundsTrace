"""A posting kept by several registered originals is read back from one that still verifies."""
from hashlib import sha256

from app.services import imports
from original_fixtures import overwrite
from test_identity_dedup_p0 import LEDGER_HEAD, _flows, _import, _sources, _table


ROW = ["BANK20260102000001", "SYN-FB-A", "SYN-FB-B", "100.00", "CNY", "900.00", "synthetic"]
BOOK_HEAD = ["交易时间", "交易流水号", "本方账号", "对方账号", "交易金额", "收付标志", "币种"]
BOOK_ROW = ["2026-01-02 10:00:00", "SYN-FB-0001", "SYN-FB-A", "SYN-FB-B", "100.00", "出", "CNY"]


def _shared_posting(client, case_id):
    """``source-T.csv`` keeps the posting on R2; ``source-space.csv`` on R3 (one title line, a space for T)."""
    first = _table([LEDGER_HEAD, ["2026-01-02T10:00:00+08:00", *ROW]], "csv")
    second = "合成流水明细\n".encode() + _table([LEDGER_HEAD, ["2026-01-02 10:00:00+08:00", *ROW]], "csv")
    return _registered_twice(client, case_id, {"source-T.csv": first, "source-space.csv": second})


def _registered_twice(client, case_id, blobs):
    receipts = [_import(client, case_id, name, blob) for name, blob in blobs.items()]
    assert [(item["ok"], item["rows_dup"]) for item in receipts] == [(1, 0), (0, 1)]
    [flow] = _flows(client, case_id)
    origins = {item["filename"]: item for item in _sources(client, case_id, flow["id"])}
    assert [origins[name]["member_row"] for name in blobs] == [2, 3]
    return flow, {name: item["source_id"] for name, item in origins.items()}, blobs


def _canvas(client, case_id, flow):
    canvas = client.post("/api/canvases/from-flows", json={
        "case_id": case_id, "name": "SYN fallback", "flow_ids": [int(flow["id"])], "snapshot": {}})
    assert canvas.status_code == 200, canvas.text
    return canvas.json()["canvas_id"]


def _edge_review(client, case_id, canvas_id):
    graph = client.get("/api/graph", params={"case_id": case_id, "canvas_id": canvas_id})
    assert graph.status_code == 200, graph.text
    graph = graph.json()
    [edge] = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (1, "100.00")
    response = client.post("/api/context/edge", json={
        "case_id": case_id, "canvas_id": canvas_id, "source": edge["source"], "target": edge["target"],
        "forward_ids": list(map(str, edge["ids"])), "reverse_ids": [],
        "analysis_revision": graph["analysis_revision"], "membership_digest": graph["membership_digest"]})
    assert response.status_code == 200, response.text
    return response.json()["review"]["token"], graph["analysis_revision"]


def _damage(source_id, blob):
    """Same size, other bytes: the retained original no longer matches its registered digest."""
    overwrite(imports._path(source_id, ".csv"), blob.replace(b"100.00", b"999.00"))


def _record(client, case_id, canvas_id, flow_id, token):
    return client.get(f"/api/context/0/record/{flow_id}", params={"case_id": case_id, "canvas_id": canvas_id},
                      headers={"X-FundsTrace-Review": token})


def _read(client, case_id, flow):
    canvas_id = _canvas(client, case_id, flow)
    token, _ = _edge_review(client, case_id, canvas_id)
    response = _record(client, case_id, canvas_id, flow["id"], token)
    assert response.status_code == 200, response.text
    return response.json()


def _cells(original):
    return {cell["column"]: cell["value"] for cell in original["cells"]}


def test_a_damaged_first_original_is_read_back_from_the_second_that_still_verifies(client, make_case):
    case_id = make_case("SYN fallback")
    flow, sources, blobs = _shared_posting(client, case_id)
    _damage(sources["source-T.csv"], blobs["source-T.csv"])
    assert client.get(f"/api/v1/cases/{case_id}/sources/{sources['source-T.csv']}/file").status_code == 409

    record = _read(client, case_id, flow)
    [original] = record["originals"]
    assert (original["filename"], original["source_row"]) == ("source-space.csv", 3)
    cells = _cells(original)
    assert (cells[1], cells[5]) == ("2026-01-02 10:00:00+08:00", "100.00")
    download = client.get(original["download_url"])
    assert download.status_code == 200 and download.content == blobs["source-space.csv"]
    assert record["message"] == ("已登记的 source-T.csv 第 2 行当前无法读取原行，"
                                 "本次改用同一流水登记的 source-space.csv 第 3 行。")
    assert len(_flows(client, case_id)) == 1


def test_two_intact_originals_still_read_the_preferred_first_row(client, make_case):
    """The row that created the posting comes before the one later recognized as its duplicate."""
    case_id = make_case("SYN both intact")
    flow, _, blobs = _shared_posting(client, case_id)

    record = _read(client, case_id, flow)
    [original] = record["originals"]
    assert (original["filename"], original["source_row"]) == ("source-T.csv", 2)
    assert (_cells(original)[1], _cells(original)[5]) == ("2026-01-02T10:00:00+08:00", "100.00")
    assert client.get(original["download_url"]).content == blobs["source-T.csv"]
    assert record["message"] == ""


def test_two_damaged_originals_leave_only_their_registered_places(client, make_case):
    case_id = make_case("SYN both damaged")
    flow, sources, blobs = _shared_posting(client, case_id)
    for name, source_id in sources.items():
        _damage(source_id, blobs[name])

    record = _read(client, case_id, flow)
    assert [(item["filename"], item["source_row"], item["cells"], item["download_url"])
            for item in record["originals"]] == [("source-T.csv", 2, [], None), ("source-space.csv", 3, [], None)]
    assert record["message"] == "已登记的 2 处原行位置仍可核对，各份原件字节当前均不可用。"
    assert len(_flows(client, case_id)) == 1


def test_the_fallback_stays_inside_the_review_case_and_flows(client, make_case):
    case_id, other = make_case("SYN scoped review"), make_case("SYN other case")
    flow, sources, blobs = _shared_posting(client, case_id)
    foreign, _, _ = _shared_posting(client, other)
    outside = _import(client, case_id, "unrelated.csv", _table(
        [LEDGER_HEAD, ["2026-01-03T10:00:00+08:00", "BANK20260103000009", "SYN-FB-C", "SYN-FB-D", "7.00", "CNY",
                       "1.00", "synthetic"]], "csv"))
    assert outside["ok"] == 1
    unrelated = next(item["id"] for item in _flows(client, case_id) if item["id"] != flow["id"])
    _damage(sources["source-T.csv"], blobs["source-T.csv"])
    canvas_id = _canvas(client, case_id, flow)
    token, _ = _edge_review(client, case_id, canvas_id)

    allowed = _record(client, case_id, canvas_id, flow["id"], token)
    assert allowed.status_code == 200, allowed.text
    [original] = allowed.json()["originals"]
    assert original["download_url"] == f"/api/v1/cases/{case_id}/sources/{sources['source-space.csv']}/file"
    assert _record(client, other, canvas_id, foreign["id"], token).status_code == 409
    assert _record(client, other, canvas_id, flow["id"], token).status_code == 409
    assert _record(client, case_id, canvas_id, foreign["id"], token).status_code == 404
    assert _record(client, case_id, canvas_id, unrelated, token).status_code == 404
    assert _record(client, case_id, 0, flow["id"], token).status_code == 409
    assert _record(client, case_id, canvas_id, flow["id"], "0" * 32).status_code == 409
    closed = client.delete("/api/context/review", params={"case_id": case_id, "canvas_id": canvas_id},
                           headers={"X-FundsTrace-Review": token})
    assert closed.status_code == 200
    assert _record(client, case_id, canvas_id, flow["id"], token).status_code == 409


def test_a_column_cited_in_the_fallback_original_is_checked_against_its_own_bytes(client, make_case):
    case_id = make_case("SYN fallback citation")
    first = _table([BOOK_HEAD, BOOK_ROW], "csv")
    second = "合成账户明细\n".encode() + first
    flow, sources, _ = _registered_twice(client, case_id, {"book-1.csv": first, "book-2.csv": second})
    _damage(sources["book-1.csv"], first)
    canvas_id = _canvas(client, case_id, flow)
    token, revision = _edge_review(client, case_id, canvas_id)
    response = _record(client, case_id, canvas_id, flow["id"], token)
    assert response.status_code == 200, response.text
    [original] = response.json()["originals"]
    fallback = {"source_id": sources["book-2.csv"], "sha256": sha256(second).hexdigest(),
                "parser_version": "funds-trace-table-v69", "member_path": "table.csv", "source_row": 3,
                "header_row": 2}
    assert original["citation_scope"] == fallback
    assert _cells(original)[4] == "SYN-FB-B"

    def verify(scope, column=4):
        answer = client.post(f"/api/context/0/record/{flow['id']}/verify", headers={"X-FundsTrace-Review": token},
                             json={"case_id": case_id, "canvas_id": canvas_id, "analysis_revision": revision,
                                   "candidate": "account", "citation": {**scope, "column": column}})
        assert answer.status_code == 200, answer.text
        return answer.json()["evidence_status"], answer.json()["reason"]

    assert verify(fallback)[0] == "supported"
    assert verify(fallback, column=3)[0] == "refuted"
    damaged = {**fallback, "source_id": sources["book-1.csv"], "sha256": sha256(first).hexdigest(),
               "source_row": 2, "header_row": 1}
    assert verify(damaged) == ("insufficient", "original_unavailable")
    assert verify({**fallback, "source_row": 2})[0] == "refuted"
    assert len(_flows(client, case_id)) == 1
