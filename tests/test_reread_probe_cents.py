"""The destructive positive control is opt-in and belongs only to the synthetic probe."""
import json
import os
from decimal import Decimal
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from app import duckdb_engine


def _probe(root, step, change=None):
    env = {**os.environ, "RR_ROOT": str(root), "RR_STEP": step, "RR_ACCOUNTS": "2", "RR_ROWS": "180",
           "RR_MEMORY": "8", "RR_DIGEST": "0"}
    env.pop("RR_CHANGE", None)
    if change is not None:
        env["RR_CHANGE"] = change
    proc = subprocess.run([sys.executable, "-I", "-B", "scripts/reread_memory_probe.py"], env=env, check=True,
                          capture_output=True, text=True, timeout=120)
    return [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]


def _amounts(root):
    with duckdb_engine.connect(str(Path(root) / "data" / "fund.duckdb"), read_only=True) as db:
        rows = db.execute("""select s.sha256,r.member_path,r.source_row,f.amount,f.currency,f.balance
            from flow_sources x join flows f on f.case_id=x.case_id and f.id=x.flow_id
            join import_sources s on s.case_id=x.case_id and s.source_id=x.source_id
            join import_records r on r.case_id=x.case_id and r.source_id=x.source_id and r.record_no=x.source_row
            order by 1,2,3""").fetchall()
        assert len(rows) == db.execute("select count(*) from flows").fetchone()[0]
        return rows


def test_reread_keeps_every_cent_unless_change_is_explicit(tmp_path):
    baseline = tmp_path / "base"
    _probe(baseline, "build")
    before = _amounts(baseline)
    assert any(row[3] == Decimal("12.34") for row in before)
    for choice in (None, "0", "1"):
        root = tmp_path / str(choice)
        shutil.copytree(baseline, root)
        reports = _probe(root, "reread", choice)
        assert {"synthetic_amount_control": choice == "1"} in reports
        after = _amounts(root)
        if choice == "1":
            assert after == [(source, member, row, Decimal("12.35") if amount == Decimal("12.34") else amount,
                              currency, balance) for source, member, row, amount, currency, balance in before]
            assert after != before
            assert any(item.get("result") == "reverted" for item in _probe(root, "revert"))
            assert _amounts(root) == before
            with pytest.raises(subprocess.CalledProcessError):
                _probe(root, "revert")
            assert _amounts(root) == before
        else:
            assert after == before
            assert any(item.get("result") == "unchanged" for item in reports)
