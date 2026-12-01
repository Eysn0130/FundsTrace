"""A ready session prepared by the legacy v4 table parser must be re-previewed.

The v4 parser never checked an amount heading's unit or the currency column's
role: "金额(万元)" 1.5 becomes 1.50, ten thousand times too small. A v4 ready
session is therefore refused at commit; a fresh preview of the same original
uses the current parser, which scales the amount correctly.
"""
from app import importer
from app.services import imports
from test_cross_source_support import funds
from test_reported_endpoint_refresh import poll

RAW = "交易时间,付款方账号,收款方账号,金额(万元)\n2026-01-01 10:00:00,SYN-A,SYN-B,1.5\n"


def test_legacy_parser_would_record_ten_thousand_yuan_as_one_point_five(tmp_path):
    path = tmp_path / "legacy.csv"
    path.write_text(RAW, encoding="utf-8")
    frame, _sheet = importer.read_table(path)
    mode, mapping = importer.analyze(frame)
    rows, _stats = importer.build_rows(frame, mode, mapping)
    assert [str(row["amount"]) for row in rows] == ["1.50"]


def test_a_v4_ready_session_is_refused_and_a_fresh_preview_scales_the_amount(client, make_case, monkeypatch):
    cid = make_case("Synthetic legacy ready session")
    base = f"/api/v1/cases/{cid}/imports"
    with monkeypatch.context() as historical:
        historical.setattr(imports, "TABLE_PROFILE", importer.PARSER_VERSION)
        stale = client.post(base + "/preview", files={"file": ("legacy.csv", RAW.encode())}).json()
    refused = client.post(f"{base}/{stale['import_id']}/commit",
                          json={"mode": stale["mode"], "mapping": stale["mapping"], "mark_accounts": []})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "preview_changed"
    assert funds(client, cid)[0] == 0
    fresh = client.post(base + "/preview", files={"file": ("legacy.csv", RAW.encode())}).json()
    assert fresh["stats"]["ok"] == 1
    job = client.post(f"{base}/{fresh['import_id']}/commit", json={
        "mode": fresh["mode"], "mapping": fresh["mapping"], "mark_accounts": [],
        "ready_revision": (fresh.get("ready_evidence") or fresh["layout_review"])["revision"]})
    assert job.status_code == 200, job.text
    poll(client, cid, fresh["import_id"])
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "15000.00"}])
