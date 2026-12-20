"""Exercise the uninstall reader on closed copies of public synthetic imports."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import duckdb

from test_cases import exported, import_package
from test_import_integrity import complete, flows, upload


ROOT = Path(__file__).resolve().parents[1]


def test_retained_cases_resolve_to_the_same_uploads_and_package_records(client, database, tmp_path):
    def create(name):
        return client.post("/api/v1/cases", json={"name": name}).json()["id"]

    def capture(cid):
        return dict(caseId=cid, rows=flows(client, cid), defaultTrackedIds=[], canvases=[], mains=[], identities=[])

    empty = create("SYN prior installer lifecycle case")
    original = create("SYN prior compatibility populated case")
    isolated = create("SYN prior compatibility isolated case")
    sources = []
    for cid in (original, isolated):
        content = subprocess.check_output([
            "node", "-e", "const {fixtureCsv} = require('./desktop/tests/upgrade-data-smoke.cjs');"
            "process.stdout.write(fixtureCsv(process.argv[1] === 'isolated'))", "isolated" if cid == isolated else "original",
        ], cwd=ROOT, timeout=15)
        receipt = complete(client, cid, upload(client, cid, content, "synthetic-prior-compatibility.csv"))
        source = receipt["source_id"]
        sources.append(dict(caseId=cid, sourceId=source, relative=f"uploads/{source}.csv",
                            sha256=hashlib.sha256(content).hexdigest()))
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps(dict(emptyCaseId=empty, original=capture(original), isolated=capture(isolated),
                                        sources=sources)), encoding="utf-8")
    restored = str(import_package(client, exported(client, original)).json()["case_id"])
    (tmp_path / "restored.json").write_text(json.dumps([capture(restored)]), encoding="utf-8")
    assert not database.q("select import_id from import_sessions where case_id=?", [restored])

    script = (ROOT / "scripts/test-windows-installer.ps1").read_text(encoding="utf-8")
    code = script.split("$VerifyCode = @'\n", 1)[1].split("\n'@", 1)[0]
    closed = tmp_path / "retained"
    shutil.copytree(database.DATA_DIR / "uploads", closed / "uploads")
    with database._lock:
        database._con.close()
        database._con = None

    def check(mutation=""):
        copy = closed / "fund.duckdb"
        shutil.copyfile(database.DB_PATH, copy)
        if mutation:
            with duckdb.connect(str(copy)) as connection:
                connection.execute(mutation)
        return subprocess.run([sys.executable, "-c", code, snapshot, "copy"], cwd=ROOT,
                              env={**os.environ, "FUND_DATA_DIR": str(closed)},
                              capture_output=True, text=True, timeout=30)

    control = check()
    assert control.returncode == 0, control.stderr
    for sql, label in [
        (f"update cases set name='holding' where id={original};"
         f"update cases set name='SYN prior compatibility populated case' where id={isolated};"
         f"update cases set name='SYN prior compatibility isolated case' where id={original}", "case-identity"),
        (f"update cases set name='other empty case' where id={empty}", "case-identity"),
        (f"update import_sources set row_kind='csv_record' where case_id={original}", "source-registration"),
        (f"update import_sources set row_kind='csv_record' where case_id={restored}", "source-registration"),
        (f"update import_sources set parser_version='funds-trace-table-v70' where case_id={isolated}", "source-registration"),
        (f"update import_members set row_count=1 where case_id={restored}", "source-member"),
        (f"update import_records set source_row=2 where case_id={restored} and record_no=2", "source-journal"),
        (f"update import_sessions set source_state='cleaned' where case_id={original}", "upload-session"),
        (f"update import_sessions set stage='error' where case_id={isolated}", "upload-session"),
        (f"""update import_sessions set result_json=json_merge_patch(result_json,
             '{{"table_summary":{{"members":[]}}}}') where case_id={isolated}""", "upload-session"),
        (f"update import_sessions set result_json='{{}}' where case_id={original}", "upload-session"),
    ]:
        result = check(sql)
        assert result.returncode == 1, sql
        assert result.stderr.strip() == f"Retention check failed at {label}."
