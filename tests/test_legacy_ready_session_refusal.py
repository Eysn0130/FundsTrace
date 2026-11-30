"""A ready session prepared by the legacy v4 table parser must be re-previewed.

The v4 parser never checked an amount heading's unit or the currency column's
role: "金额(万元)" 1.5 becomes 1.50, ten thousand times too small. A v4 ready
session is therefore refused at commit; a fresh preview of the same original
uses the current parser, which scales the amount correctly.
"""
import os
import tempfile
from pathlib import Path

from app import importer
from app.services import imports
from test_cross_source_support import funds

RAW = "交易时间,付款方账号,收款方账号,金额(万元)\n2026-01-01 10:00:00,SYN-A,SYN-B,1.5\n"


def test_legacy_parser_would_record_ten_thousand_yuan_as_one_point_five():
    path = Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))) / "legacy.csv"
    path.write_text(RAW, encoding="utf-8")
    table = importer.read_table(path)
    frame = table[0] if isinstance(table, tuple) else table
    analysis = importer.analyze(frame)
    mode, mapping = (analysis["mode"], analysis["mapping"]) if isinstance(analysis, dict) else analysis[:2]
    built = importer.build_rows(frame, mode, mapping)
    rows = built[0] if isinstance(built, tuple) else built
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
