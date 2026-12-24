"""Exercise the installed-upgrade fixture guard with closed synthetic databases."""
import hashlib
import json
from pathlib import Path
import subprocess

import pytest

from app import duckdb_engine


ROOT = Path(__file__).resolve().parents[1]


def run_helper(body, *paths):
    return subprocess.run(
        ["node", "-e", "const helper = require('./desktop/tests/upgrade-data-smoke.cjs');\n" + body, *paths],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
    )


@pytest.mark.parametrize("change_case", [False, True])
def test_only_checkpoint_changes_may_precede_the_final_freeze(tmp_path, change_case):
    user, fixture = tmp_path / "user", tmp_path / "fixture"
    prior = user / "data"
    (prior / "uploads").mkdir(parents=True)
    fixture.mkdir()
    database = prior / "fund.duckdb"
    with duckdb_engine.connect(str(database)) as connection:
        connection.execute("create sequence case_seq")
        connection.execute("create table cases as select 3 id, timestamp '2026-01-01' created_at")
    original = hashlib.sha256(database.read_bytes()).hexdigest()
    digest = run_helper("helper.priorContents(process.argv[1]).then(console.log)", database)
    digest.check_returncode()
    sources = []
    for value in ("a", "b"):
        relative = f"uploads/{value * 32}.csv"
        (prior / relative).write_bytes(value.encode())
        sources.append({"relative": relative, "sourceId": value * 32, "sha256": hashlib.sha256(value.encode()).hexdigest()})
    (fixture / "legacy.fundcase").write_bytes(b"synthetic package")
    (fixture / "snapshot.json").write_text(json.dumps({
        "priorDatabaseSha256": original, "priorContentsSha256": digest.stdout.strip(),
        "sources": sources, "packageSha256": hashlib.sha256(b"synthetic package").hexdigest(),
    }), encoding="utf-8")
    with duckdb_engine.connect(str(database)) as connection:
        assert connection.execute("select nextval('case_seq')").fetchone() == (1,)
        connection.execute("checkpoint")
        if change_case:
            connection.execute("update cases set created_at=created_at + interval '1 day' where id=3")
    closed = hashlib.sha256(database.read_bytes()).hexdigest()
    assert closed != original
    result = run_helper("helper.priorLibrary(process.argv[1],process.argv[2],true)", user, fixture)
    receipt = fixture / "closed-prior.sha256"
    if change_case:
        assert result.returncode != 0 and "PRIOR_TABLES_CHANGED" in result.stderr
        assert not receipt.exists()
    else:
        result.check_returncode()
        assert receipt.read_text(encoding="utf-8") == closed
    assert hashlib.sha256(database.read_bytes()).hexdigest() == closed
