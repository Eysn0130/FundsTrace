"""Exercise the uninstall reader on closed copies of public synthetic imports."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from app import account_identity, duckdb_engine
from app.services import imports, upgrade_reread
from scripts import upgrade_baseline
from test_cases import exported, import_package
from test_import_integrity import complete, flows, upload


ROOT = Path(__file__).resolve().parents[1]


def test_installer_fixture_writer_overrides_inherited_openpyxl_setting(tmp_path):
    script = (ROOT / "scripts/test-windows-installer.ps1").read_text(encoding="utf-8")
    block = script.split("$FixtureEnvironment = @{", 1)[1].split("}", 1)[0]
    settings = dict(re.findall(r"(\w+)\s*=\s*'([^']+)'", block))
    invocation = script.split("scripts/windows_import_fixtures.py", 1)[1].split("-TimeoutSeconds", 1)[0]
    assert "-Environment $FixtureEnvironment" in invocation
    env = {**os.environ, "OPENPYXL_LXML": "False", **settings}
    subprocess.run([sys.executable, "scripts/windows_import_fixtures.py", "--output-dir", tmp_path],
                   cwd=ROOT, env=env, check=True, timeout=30)
    receipt = json.loads((tmp_path / "fixture-receipt.json").read_bytes())
    upgrade_baseline._validate_format_inputs(dict(
        generatorSha256=receipt["generatorSha256"], developmentLockSha256=receipt["developmentLockSha256"],
        fixtureVersions=receipt["versions"], fixtureFiles=receipt["files"]))


def seed_cases(client, database, tmp_path):
    def create(name):
        return client.post("/api/v1/cases", json={"name": name}).json()["id"]

    def capture(cid):
        return dict(caseId=cid, rows=flows(client, cid), defaultTrackedIds=[], canvases=[], mains=[], identities=[])

    default, = client.get("/api/v1/cases").json()["items"]
    assert (default["id"], default["name"]) == ("1", "默认案件") and default["created_at"]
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
    snapshot.write_text(json.dumps(dict(schemaVersion=1, defaultCase=default, emptyCaseId=empty, original=capture(original),
                                        isolated=capture(isolated), sources=sources)), encoding="utf-8")
    restored = str(import_package(client, exported(client, original)).json()["case_id"])
    (tmp_path / "restored.json").write_text(json.dumps([capture(restored)]), encoding="utf-8")
    assert not database.q("select import_id from import_sessions where case_id=?", [restored])
    return empty, original, isolated, restored


def closed_reader(database, tmp_path, mode):
    snapshot = tmp_path / "snapshot.json"
    script = (ROOT / "scripts/test-windows-installer.ps1").read_text(encoding="utf-8")
    code = script.split("$VerifyCode = @'\n", 1)[1].split("\n'@", 1)[0]
    closed = tmp_path / "retained"
    shutil.copytree(database.DATA_DIR / "uploads", closed / "uploads")

    def check(mutation="", params=None):
        with database._lock:
            if database._con is not None:
                database._con.close()
                database._con = None
        copy = closed / "fund.duckdb"
        shutil.copyfile(database.DB_PATH, copy)
        if mutation:
            with duckdb_engine.connect(str(copy)) as connection:
                connection.execute(mutation, params)
        return subprocess.run([sys.executable, "-c", code, snapshot, mode], cwd=ROOT,
                              env={**os.environ, "FUND_DATA_DIR": str(closed)},
                              capture_output=True, text=True, timeout=30)

    control = check()
    assert control.returncode == 0, control.stderr
    return check


def check_receipt_units(client, check, cid, source, fields):
    job, = client.get(f"/api/v1/cases/{cid}/imports?import_id={source}").json()["items"]
    evidence = job["result"]["table_summary"]["mapping_evidence"]
    for field in fields:
        item, = [row for row in evidence if row["field"] == field]
        assert (item["unit"], item["unit_factor"]) == ("元/默认基础单位", "1")
        for key, value in (("unit", "分"), ("unit_factor", "0.01")):
            changed = [{**row, key: value} if row is item else row for row in evidence]
            patch = json.dumps({"table_summary": {"mapping_evidence": changed}}, ensure_ascii=False)
            result = check("update import_sessions set result_json=json_merge_patch(result_json, ?) where import_id=?",
                           [patch, source])
            assert result.returncode == 1 and result.stderr.strip() == "Retention check failed at source-columns."


def test_retained_cases_resolve_to_the_same_uploads_and_package_records(client, database, tmp_path):
    empty, original, isolated, restored = seed_cases(client, database, tmp_path)
    check = closed_reader(database, tmp_path, "copy")
    for source in json.loads((tmp_path / "snapshot.json").read_bytes())["sources"]:
        check_receipt_units(client, check, source["caseId"], source["sourceId"], ("amount", "balance"))
    for sql, label in [
        ("update cases set id=999 where id=1", "case-identity"),
        ("update cases set name='other default' where id=1", "case-identity"),
        ("update cases set created_at=created_at + interval '1 second' where id=1", "case-identity"),
        ("update import_sessions set case_id=1", "empty-case"),
        (f"update batches set case_id={empty}", "empty-case"),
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
        (f"""update import_sessions set result_json=json_merge_patch(result_json,
             '{{"table_summary":{{"currency_totals":{{"USD":"950.30"}}}}}}') where case_id={original}""", "receipt-amounts"),
        (f"""update import_sessions set result_json=json_merge_patch(result_json,
             '{{"table_summary":{{"currency_totals":{{"USD":"0.00"}}}}}}') where case_id={isolated}""", "receipt-amounts"),
        (f"update batches set rows_imported=905 where case_id={restored}", "batch-facts"),
        (f"update batches set rows_dup=1 where case_id={original}", "batch-facts"),
        (f"update batches set rows_skipped=1 where case_id={isolated}", "batch-facts"),
        (f"update batches set filename='other.csv' where case_id={restored}", "batch-facts"),
    ]:
        result = check(sql)
        assert result.returncode == 1, sql
        assert result.stderr.strip() == f"Retention check failed at {label}."

    for key in ("ok", "total", "rows_dup", "skipped", "record_total", "accepted", "effective_added",
                "cancelled", "excluded_flows", "unresolved", "non_monetary", "non_transaction", "auxiliary"):
        patch = {key: 905}
        if key not in ("ok", "total", "rows_dup", "skipped"):
            patch = {"table_summary": patch}
        result = check(f"""update import_sessions set result_json=json_merge_patch(result_json, '{json.dumps(patch)}')
                           where case_id={original}""")
        assert result.returncode == 1 and result.stderr.strip() == "Retention check failed at receipt-counts.", key

    for cid in (original, restored):
        for old, new, label in [
            ("SYN-UP-1", "SYN-UP-OTHER1", "source-fields"),
            ('column_index\\":1', 'column_index\\":2', "source-fields"),
            ('field\\":\\"trade_no', 'field\\":\\"summary', "source-fields"),
            ("10:00:00", "10:01:00", "source-time"),
            ('column_index\\":2', 'column_index\\":1', "source-time"),
        ]:
            result = check(f"""update import_records set details_json=replace(details_json,'{old}','{new}')
                               where case_id={cid} and record_no=1""")
            assert result.returncode == 1, (cid, old)
            assert result.stderr.strip() == f"Retention check failed at {label}."

    # A second genuine import leaves every seeded and restored case intact.
    other = json.loads((tmp_path / "snapshot.json").read_bytes())["sources"][1]
    content = (database.DATA_DIR / other["relative"]).read_bytes()
    complete(client, "1", upload(client, "1", content, "synthetic-prior-compatibility.csv"))
    assert [(r["trade_no"], r["amount"]) for r in flows(client, "1")] == [("SYN-UP-OTHER1", "777.77")]
    result = check()
    assert result.returncode == 1 and result.stderr.strip() == "Retention check failed at empty-case."


def workbench_readback(client, database, tmp_path, cid, canvas, original, active, freeze):
    """Feed the installed helper actual public responses, with no server or desktop credentials."""
    base = f"/api/v1/cases/{cid}"
    routes = ["/api/v1/cases", f"{base}/flows?page_size=200", f"{base}/stats", f"{base}/imports",
              f"/api/canvases?case_id={cid}", f"/api/canvases/{canvas}?case_id={cid}",
              f"/api/graph?case_id={cid}", f"/api/graph?case_id={cid}&canvas_id={canvas}",
              f"/api/main-accounts?case_id={cid}", f"/api/account-ids/list?case_id={cid}",
              f"/api/batches?case_id={cid}"]
    for source in {active, original}:
        routes.extend([f"{base}/sources/{source}/report", f"{base}/sources/{source}/metadata",
                       f"{base}/imports?import_id={source}", f"{base}/sources/{source}/file",
                       f"{base}/imports/{source}/review?member_path=table.csv"])
    routes.extend(f"{base}/flows/{row['id']}/sources" for row in flows(client, cid))
    for empty in ("1", json.loads((tmp_path / "snapshot.json").read_bytes())["emptyCaseId"]):
        routes.extend(f"/api/v1/cases/{empty}/{suffix}" for suffix in ("stats", "flows?page_size=200", "imports"))
        routes.extend(f"/api/{route}?case_id={empty}" for route in
                      ("canvases", "graph", "main-accounts", "account-ids/list", "batches"))
    answers = {}
    for route in set(routes):
        response = client.get(route)
        assert response.status_code == 200, route
        answers[route] = response.content.decode("utf-8")
    program = """
    const assert = require('node:assert/strict');
    const {workbenchCheckpoint} = require('./desktop/tests/upgrade-data-smoke.cjs');
    const {answers, data, fixture, binding, sources, caseId} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
    const read = async route => { assert.ok(Object.hasOwn(answers, route)); return new Response(answers[route]); };
    const check = () => workbenchCheckpoint({read}, data, fixture, binding);
    (async () => {
      const changes = [
        ['/api/v1/cases/1/stats', stats => { stats.amount_total = '777.77'; }],
        ['/cases/' + caseId + '/flows?', page => { page.items[1].amount = '900.02'; }],
        ['/api/graph?case_id=' + caseId, graph => { graph.edges.pop(); }],
        ['/api/canvases/', canvas => { canvas.snapshot.edges[0].data.ids = []; }],
        ['/api/batches?case_id=' + caseId, batches => { batches[0].rows_imported = 903; }],
      ];
      const history = '/api/v1/cases/' + caseId + '/imports';
      if (JSON.parse(answers[history]).items.some(job => job.upgrade_reverted)) {
        for (const [key, value] of [['unit', '分'], ['unit_factor', '0.01']]) {
          changes.push([history, page => {
            const undone = page.items.find(job => job.upgrade_reverted);
            undone.result.table_summary.mapping_evidence[6][key] = value;
          }]);
        }
      }
      for (const source of sources) {
        const receipt = '/imports?import_id=' + source, report = '/sources/' + source + '/report';
        const review = '/imports/' + source + '/review?';
        changes.push(
          [receipt, page => { page.items[0].result.table_summary.currency_totals.CNY = '12345678902479.70'; }],
          [receipt, page => { page.items[0].result.table_summary.cancelled = 1; }],
          [receipt, page => { page.items[0].result.table_summary.mapping_evidence[6].column_index = '8'; }],
          [receipt, page => { page.items[0].result.table_summary.mapping_evidence[6].unit = '分'; }],
          [receipt, page => { page.items[0].result.table_summary.mapping_evidence[6].unit_factor = '0.01'; }],
          [report, page => { page.items[0].details.source_field_evidence =
            page.items[0].details.source_field_evidence.replace('SYN-INST-1', 'SYN-UP-OTHER1'); }],
          [report, page => { page.items[0].details.source_time_evidence =
            page.items[0].details.source_time_evidence.replace('10:00:00', '10:01:00'); }],
          [report, page => { page.items[0].details.flow_sha256 = '0'.repeat(64); }],
          [report, page => { page.items[0].source_row++; }],
          [review, page => { page.items[1].original[6].value = '900.02'; }],
          [review, page => { page.items[0].original[1].column = 1; }],
        );
      }
      for (const [part, mutate] of changes) {
        const key = Object.hasOwn(answers, part) ? part : Object.keys(answers).find(path => path.includes(part));
        const saved = answers[key], changed = JSON.parse(saved);
        mutate(changed);
        answers[key] = JSON.stringify(changed);
        await assert.rejects(check(), {code:'ERR_ASSERTION'});
        answers[key] = saved;
      }
      await check();
      if (binding) await assert.rejects(check(), {code:'ERR_ASSERTION'});
    })().catch(error => { console.error(error); process.exitCode = 1; });
    """
    payload = dict(answers=answers, caseId=cid, data=str(database.DATA_DIR), fixture=str(tmp_path), sources=sorted({original, active}),
                   binding=dict(caseId=cid, canvasId=str(canvas)) if freeze else None)
    subprocess.run(["node", "-e", program], cwd=ROOT, input=json.dumps(payload).encode(), check=True, timeout=20)


def test_workbench_import_follows_its_source_tracking_and_saved_canvas_through_reread(client, database, tmp_path):
    seed_cases(client, database, tmp_path)
    name = "SYN current installer lifecycle case"
    cid = client.post("/api/v1/cases", json={"name": name}).json()["id"]
    data = subprocess.check_output(["node", "-e", "process.stdout.write(require("
                                    "'./desktop/tests/installed-graph-journey.cjs').fixtureCsv())"], cwd=ROOT, timeout=15)
    receipt = complete(client, cid, upload(client, cid, data, "synthetic-installed-chain.csv"))
    original = receipt["source_id"]
    rows = sorted(flows(client, cid), key=lambda row: row["trade_no"])
    assert [row["amount"] for row in rows] == ["12345678901234.01", "0.02", "345.67"]
    assert client.post("/api/track", json=dict(case_id=cid, flow_ids=[row["id"] for row in rows])).status_code == 200
    graph = client.get(f"/api/graph?case_id={cid}").json()
    snapshot = dict(case_id=int(cid), case_name=name, nodes=[dict(id=node["account"]) for node in graph["nodes"]],
                    edges=[dict(source=edge["source"], target=edge["target"], data=edge) for edge in graph["edges"]],
                    presentation=dict(annotations=[dict(id="SYN-INST-D", text="SYN installed note\nVerified exact cents")]))
    canvas = client.post("/api/canvases/clone", json=dict(case_id=cid, from_canvas=0,
                         name="SYN installed saved graph", snapshot=snapshot)).json()["canvas_id"]
    workbench_readback(client, database, tmp_path, cid, canvas, original, original, True)

    # Simulate an older registration without the optional evidence-family tag.
    # P5 writes new IDs from the same bytes; neither the amounts nor the drawing change.
    database.x("update import_sessions set request_json=json_merge_patch(request_json, ?) where case_id=?",
               [json.dumps({imports.GENERATION_KEY: 1}), cid])
    database.x("update case_rereads set generation=1 where case_id=?", [cid])
    database.x("""update import_records set details_json=json_merge_patch(details_json, '{"evidence_family":null}')
                  where case_id=?""", [cid])
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    # The books are compared in the background after a re-read; until then the case says that they wait.
    assert account_identity.wait_idle(60)
    current = flows(client, cid)
    assert {row["id"] for row in current}.isdisjoint(row["id"] for row in rows)
    assert {row["batch_id"] for row in current}.isdisjoint(row["batch_id"] for row in rows)
    active = client.get(f"/api/v1/cases/{cid}/flows/{current[0]['id']}/sources").json()["items"][0]["source_id"]
    assert active != original
    workbench_readback(client, database, tmp_path, cid, canvas, original, active, False)
    check = closed_reader(database, tmp_path, "current")
    for sql, label in [
        (f"update flows set amount=amount+900 where case_id={cid} and trade_no='SYN-INST-2'", "flow-facts"),
        (f"update cases set name='changed' where id={cid}", "case-identity"),
        (f"delete from tracked_flows where case_id={cid} and canvas_id=0", "tracking-default"),
        (f"delete from tracked_flows where case_id={cid} and canvas_id={canvas}", "workbench-canvas"),
        (f"update canvases set snapshot='{{}}' where case_id={cid}", "canvas-snapshot"),
        (f"delete from flow_sources where case_id={cid}", "upload-sources"),
        (f"delete from import_source_operations where source_id='{original}'", "retired-operation"),
        (f"update import_records set source_row=1 where source_id='{original}' and record_no=1", "source-journal"),
        (f"update import_records set disposition='imported' where source_id='{original}'", "source-journal"),
        (f"""update import_sessions set result_json=json_merge_patch(result_json,
             '{{"table_summary":{{"mapping_evidence":[]}}}}') where import_id='{original}'""", "source-columns"),
        (f"""update import_records set details_json=json_merge_patch(details_json,'{{"flow_sha256":"changed"}}')
             where source_id='{original}' and record_no=2""", "source-amount"),
    ]:
        result = check(sql)
        assert result.returncode == 1 and result.stderr.strip() == f"Retention check failed at {label}."
    for source in (original, active):
        check_receipt_units(client, check, cid, source, ("amount",))
        result = check(f"""update import_sessions set result_json=json_merge_patch(result_json,
            '{{"table_summary":{{"currency_totals":{{"CNY":"12345678902479.70"}}}}}}') where import_id='{source}'""")
        assert result.returncode == 1 and result.stderr.strip() == "Retention check failed at receipt-amounts."
        for old, new, label in [
            ("SYN-INST-1", "SYN-UP-OTHER1", "source-fields"),
            ("10:00:00", "10:01:00", "source-time"),
            ('column_index\\":2', 'column_index\\":1', "source-time"),
        ]:
            result = check(f"""update import_records set details_json=replace(details_json,'{old}','{new}')
                               where source_id='{source}' and record_no=1""")
            assert result.returncode == 1 and result.stderr.strip() == f"Retention check failed at {label}."
        file = tmp_path / "retained" / "uploads" / f"{source}.csv"
        assert file.read_bytes() == data
        file.unlink()
        result = check()
        assert result.returncode == 1 and result.stderr.strip() == "Retention check failed at original-kept."
        file.write_bytes(data)

    # The restored revision owns its old IDs again. The undone reread keeps
    # its separate historical receipt, without becoming another active batch.
    base = f"/api/v1/cases/{cid}"
    available = client.get(f"{base}/reread").raise_for_status().json()
    assert available["revert_available"] and available["revert_revision"]
    assert client.post(f"{base}/reread/revert").status_code == 422
    confirmed = client.post(f"{base}/reread/revert", json={"expected_revision": available["revert_revision"]})
    assert confirmed.raise_for_status().json()["state"] == "reverted"
    assert account_identity.wait_idle(60)
    revision = client.get(f"{base}/stats").json()["analysis_revision"]
    assert revision and revision not in {rows[0]["analysis_revision"], current[0]["analysis_revision"]}
    assert sorted(flows(client, cid), key=lambda row: row["trade_no"]) == [
        {**row, "analysis_revision": revision} for row in rows]
    workbench_readback(client, database, tmp_path, cid, canvas, original, original, False)
    history = client.get(f"{base}/imports?import_id={active}").json()["items"]
    assert len(history) == 1 and history[0]["upgrade_reverted"]
    assert history[0]["result"]["table_summary"]["currency_totals"] == {"CNY": "12345678901579.70"}
    reverted = check()
    assert reverted.returncode == 0, reverted.stderr
    for source in (original, active):
        check_receipt_units(client, check, cid, source, ("amount",))
