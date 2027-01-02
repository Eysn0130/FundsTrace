"""Agent answer to registered original. Synthetic inputs and in-process HTTP only."""
from hashlib import sha256
import os
import re

import pytest

from app import analysis_snapshot
from app.services import canvas_answer, canvas_flows, imports, original_table
from test_canvas_query import binding, call, desktop, register as grant, send  # noqa: F401
from test_cross_source_support import CSV_HEADERS, HEADERS, base_rows, csv_carrier, register, withdraw, workbook_carrier
from test_original_table import _bind
from test_canvas_management import create_canvas
from test_canvas_library import filed  # noqa: F401
from test_unread_files import bring_in, zipped


def carriers(client, case, csv_first=True):
    files = [csv_carrier(base_rows()), workbook_carrier(base_rows(), "equivalent.xlsx")]
    return {name: (register(client, case, (name, data)), data)
            for name, data in (files if csv_first else reversed(files))}


def question(client, desktop, case, name, *, owner=None):
    owner = owner or binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
    key = grant(desktop, owner)
    words = f"查一下 {name} 的流水号 PUBLIC-2 的原件，哪个文件第几行？"
    reply = send(desktop, {"method": "tools/call", "grant": key, "params": {
        "name": "case_db_answer", "arguments": {"text": "[[R1]]"}, "question": words}})
    assert "again" not in reply
    answer = reply["content"][0]["text"]
    assert "交易金额 = 40.21" in answer and "| CNY | 1 | 40.21 |" in answer, answer
    [link] = re.findall(r"\]\((ftrow:[^)]+)\)", answer)
    return owner, key, answer, link


def target(client, case, owner, href):
    link = re.fullmatch(r"ftrow:([1-9][0-9]*):([a-f0-9]{32})", href)
    assert link, href
    path, body = _bind(client, case, link[1], int(owner["canvasId"]))
    body["tracked"] = False  # A file answer can also concern a row outside the drawing.
    body["citation"] = {"session_id": owner["sessionId"], "generation": owner["generation"], "reference": link[2]}
    return path, body


def unavailable(response):
    assert response.status_code in (404, 409), response.text[:200]
    assert all(text not in response.text for text in ("PUBLIC-2", "40.21", "parallel.csv", "equivalent.xlsx", "source_id"))


def assert_original(client, path, body, source, blob, name, *, line=2, headers=HEADERS, member=None):
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text[:200]
    assert response.headers["cache-control"] == "no-store"
    opened = response.json()
    assert opened["citation"]["reference"] == body["citation"]["reference"]
    original = opened["original"]
    assert original["verified"] and original["source_id"] == source
    assert (original["filename"], original["source_row"]) == (name, line)
    if member:
        assert original["member_path"] == member
    table = original["table"]
    assert table["headers"] == headers
    active = table["rows"][table["anchor"] - table["offset"]]
    assert active["line"] == line
    assert [active["values"][headers.index(h)] for h in ("交易流水号", "交易金额", "币种")] == ["PUBLIC-2", "40.21", "CNY"]
    assert client.get(f"/api/v1/cases/{body['case_id']}/sources/{original['source_id']}/file").content == blob
    return table


@pytest.mark.parametrize("csv_first", [True, False])
def test_both_carriers_own_their_link_and_file(client, make_case, desktop, csv_first):
    case = make_case("Synthetic two carriers")
    files = carriers(client, case, csv_first)
    csv, book = "parallel.csv", "equivalent.xlsx"
    flow = files[csv][0]["rows"][2]["flow_id"]
    assert files[book][0]["rows"][2]["flow_id"] == flow
    assert {item[0]["rows"][2]["disposition"] for item in files.values()} == {"imported", "duplicate"}
    for name, heads in ((book, HEADERS), (csv, CSV_HEADERS)):
        expected, blob = files[name]
        owner, key, answer, href = question(client, desktop, case, name)
        prefix = name + (" · Sheet" if name == book else "")
        assert f"原件 {prefix} 第 2 行原格" in answer
        assert href.startswith(f"ftrow:{flow}:") and not any(part in answer for part in (key, expected["source_id"], owner["sessionId"]))
        # A normal turn ends the model's temporary tools before the user clicks.
        send(desktop, {"method": "revoke", "grant": key})
        path, body = target(client, case, owner, href)
        table = assert_original(client, path, body, expected["source_id"], blob, name, headers=heads)
        assert table["count"] == 4
        searched = client.post(path, json=body | {"query": "PUBLIC-3", "key": table["key"]}).raise_for_status().json()
        other = searched["original"]["table"]
        assert other["rows"][other["center"] - other["offset"]]["line"] == 3 and other["anchor"] == table["anchor"]
        result = client.post(path, json=body | {"key": table["key"], "center": table["anchor"],
                                              "column": heads.index("交易金额")}).raise_for_status().json()
        assert result["original"]["table"]["cell"] == {"line": 2, "column": heads.index("交易金额"), "value": "40.21"}


def test_wrong_owner_fabrication_and_generation_cannot_retarget(client, make_case, desktop):
    case = make_case("Synthetic bindings")
    files = carriers(client, case)
    canvas = create_canvas(client, case, "Synthetic current canvas")
    bound = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}, canvas)
    owner, key, _, href = question(client, desktop, case, "equivalent.xlsx", owner=bound)
    path, body = target(client, case, owner, href)
    citation = body["citation"]
    for changed in ({"generation": 2}, {"session_id": "other"}, {"reference": "0" * 32}):
        unavailable(client.post(path, json=body | {"citation": citation | changed}))
    assert client.post(path, json=body | {"citation": citation | {"source_id": files["parallel.csv"][0]["source_id"]}}).status_code == 422
    for change in ({"position": 2}, {"canvas_id": 0}, {"analysis_revision": "0" * 32},
                   {"membership_digest": "0" * 64}, {"case_id": make_case("Synthetic unrelated case")}):
        unavailable(client.post(path, json=body | change))
    other = files["parallel.csv"][0]["rows"][3]["flow_id"]
    unavailable(client.post(f"/api/flows/{other}/original/table", json=body))
    assert client.post(path, json=body).status_code == 200
    send(desktop, {"method": "revoke", "grant": key})
    away = grant(desktop, dict(owner, canvasId="0", generation=2))
    send(desktop, {"method": "revoke", "grant": away})
    new = dict(owner, generation=3, grant=key)
    _, _, _, new_href = question(client, desktop, case, "equivalent.xlsx", owner=new)
    assert href != new_href
    unavailable(client.post(path, json=body))
    unavailable(client.post(path, json=target(client, case, new, href)[1]))
    assert client.post(path, json=target(client, case, new, new_href)[1]).status_code == 200


def test_duplicate_basename_matches_the_registered_member_not_a_heading_or_index(client, make_case, desktop):
    from test_canvas_selection_91 import shown

    case = make_case("Synthetic same headings")
    _, first = csv_carrier(base_rows())
    _, second = csv_carrier(list(reversed(base_rows())))
    name = "copies.zip"
    blob = zipped(**{"one/copy.csv": first, "two/copy.csv": second})
    source = bring_in(client, case, name, blob)["result"]["source_id"]
    ambiguous = shown(client, desktop, case, "查一下 copy.csv 的流水号 PUBLIC-2 的原件，哪个文件第几行？")
    assert "同名" in ambiguous and "ftrow:" not in ambiguous
    owner, _, answer, href = question(client, desktop, case, "two/copy.csv")
    assert "copies.zip · two/copy.csv 第 5 行" in answer and "one/copy.csv" not in answer
    path, body = target(client, case, owner, href)
    table = assert_original(client, path, body, source, blob, name, line=5, headers=CSV_HEADERS, member="two/copy.csv")
    assert table["anchor"] == 0  # First in time, last physically, neither the journal number nor the source position.


def test_damage_restore_and_withdrawal_never_open_the_other_copy(client, make_case, desktop):
    case = make_case("Synthetic revoked originals")
    files = carriers(client, case)
    name = "equivalent.xlsx"
    source, blob = files[name]
    owner, _, _, href = question(client, desktop, case, name)
    path, body = target(client, case, owner, href)
    assert_original(client, path, body, source["source_id"], blob, name)
    kept = imports._path(source["source_id"], ".xlsx")
    missing = kept.rename(kept.with_suffix(".unavailable"))
    unavailable(client.post(path, json=body))
    missing.rename(kept)
    unavailable(client.post(path, json=body))
    _, _, _, restored = question(client, desktop, case, name, owner=owner)
    path, body = target(client, case, owner, restored)
    table = assert_original(client, path, body, source["source_id"], blob, name)
    kept.write_bytes(b"!" + blob[1:])
    unavailable(client.post(path, json=body | {"key": table["key"]}))
    unavailable(client.post(path, json=body))
    kept.write_bytes(blob)
    unavailable(client.post(path, json=body))
    _, _, _, fresh = question(client, desktop, case, name, owner=owner)
    path, body = target(client, case, owner, fresh)
    assert_original(client, path, body, source["source_id"], blob, name)
    assert withdraw(client, case, source) == 200
    unavailable(client.post(path, json=body))
    _, now = target(client, case, owner, fresh)
    unavailable(client.post(path, json=now))
    current = client.post(path, json={k: v for k, v in now.items() if k != "citation"}).raise_for_status().json()
    assert current["original"]["filename"] == "parallel.csv"
    new_source = register(client, case, (name, blob))
    assert new_source["source_id"] != source["source_id"]
    unavailable(client.post(path, json=target(client, case, owner, fresh)[1]))
    new_owner, _, _, new_link = question(client, desktop, case, name)
    assert_original(client, *target(client, case, new_owner, new_link), new_source["source_id"], blob, name)


def test_changed_record_during_read_is_rejected_even_after_restoration(client, make_case, desktop, database, monkeypatch):
    case = make_case("Synthetic journal replacement")
    source = carriers(client, case)["equivalent.xlsx"][0]
    owner, _, _, href = question(client, desktop, case, "equivalent.xlsx")
    path, body = target(client, case, owner, href)
    [row] = database.q_raw("select record_key,record_no from import_records where case_id=? and source_id=? and source_row=2",
                           [case, source["source_id"]])
    update = "update import_records set record_key=? where case_id=? and source_id=? and record_no=?"
    key = [case, source["source_id"], row["record_no"]]
    actual = original_table._lookup

    def replace(*args):
        sheet = actual(*args)
        database.x(update, ["0" * 64, *key])
        return sheet

    with monkeypatch.context() as patch:
        patch.setattr(original_table, "_lookup", replace)
        unavailable(client.post(path, json=body))
    database.x(update, [row["record_key"], *key])
    unavailable(client.post(path, json=body))


def test_membership_loss_seen_by_an_old_callback_cannot_be_undone(client, make_case, desktop):
    case = make_case("Synthetic drawing")
    source = carriers(client, case)["equivalent.xlsx"][0]
    owner, _, _, href = question(client, desktop, case, "equivalent.xlsx")
    path, body = target(client, case, owner, href)
    assert client.post(path, json=body).status_code == 200
    change = {"case_id": case, "flow_ids": [source["rows"][2]["flow_id"]]}
    assert client.post("/api/track", json=change).json()["added"] == 1
    unavailable(client.post(path, json=body))
    assert client.request("DELETE", "/api/track", json=change).status_code == 200
    assert body["membership_digest"] == target(client, case, owner, href)[1]["membership_digest"]
    unavailable(client.post(path, json=body))


def test_standalone_twins_selected_by_material_keep_identical_headers(client, make_case, desktop):
    from app.services import materials
    from test_canvas_selection_91 import shown

    case = make_case("Synthetic twin workbooks")
    name = "same.xlsx"
    first = register(client, case, workbook_carrier(base_rows(), name))
    _, blob = workbook_carrier(list(reversed(base_rows())), name)
    later = register(client, case, (name, blob))
    assert first["rows"][2]["flow_id"] == later["rows"][5]["flow_id"]
    result = shown(client, desktop, case, "查一下 same.xlsx 的流水号 PUBLIC-2 的原件，哪个文件第几行？")
    assert "同名" in result and "ftrow:" not in result
    owner = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
    key = grant(desktop, owner)
    label = materials.source(case, later["source_id"])["material_name"]
    heard = call(desktop, key, "summary", file=label, trade_no="PUBLIC-2", original=True)
    assert "ftrow:" not in heard and "same.xlsx · Sheet 第 5 行" in heard and "交易金额 = 40.21" in heard
    answer = call(desktop, key, "answer", text="[[R1]]")
    assert "〔同名原件 2〕same.xlsx · Sheet 第 5 行" in answer
    [href] = re.findall(r"\]\((ftrow:[^)]+)\)", answer)
    path, body = target(client, case, owner, href)
    assert_original(client, path, body, later["source_id"], blob, name, line=5)


def test_a_cancelled_answer_and_a_tool_read_never_publish_a_click(client, make_case, desktop, monkeypatch):
    case = make_case("Synthetic cancelled answer")
    name, data = csv_carrier(base_rows())
    source = register(client, case, (name, data))
    owner = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
    key = grant(desktop, owner)
    text = call(desktop, key, "summary", file=name, trade_no="PUBLIC-2", original=True)
    assert "ftrow:" not in text and source["source_id"] not in text
    task = desktop.app.canvas_queries.tasks[key]
    [citation] = task.facts.places.values()
    path, body = target(client, case, owner, f"ftrow:{citation.place.flow}:{citation.reference}")
    unavailable(client.post(path, json=body))
    current = task._still_current

    def revoke_before_publication():
        current()
        assert task.facts.cited
        send(desktop, {"method": "revoke", "grant": key})

    monkeypatch.setattr(task, "_still_current", revoke_before_publication)
    call(desktop, key, "answer", status=409, text="[[R1]]")
    unavailable(client.post(path, json=body))


def test_answer_replacement_while_sheet_is_read_cannot_return_either_source(client, make_case, desktop, monkeypatch):
    case = make_case("Synthetic late publication")
    carriers(client, case)
    owner, _, _, href = question(client, desktop, case, "equivalent.xlsx")
    path, body = target(client, case, owner, href)
    actual = original_table._lookup
    replacement = []

    def replace(*args):
        sheet = actual(*args)
        replacement.append(question(client, desktop, case, "parallel.csv", owner=dict(owner, generation=2)))
        return sheet

    with monkeypatch.context() as patch:
        patch.setattr(original_table, "_lookup", replace)
        unavailable(client.post(path, json=body))
    [(new, _, _, link)] = replacement
    fresh = client.post(path, json=target(client, case, new, link)[1]).raise_for_status().json()
    assert fresh["original"]["filename"] == "parallel.csv"


def test_knowledge_and_upload_revocations_do_not_rebind_a_citation(client, make_case, desktop, database, monkeypatch, filed):
    from app.services.knowledge import lookup

    case = make_case("Synthetic grants")
    name, data = csv_carrier(base_rows())
    source = register(client, case, (name, data))
    issued = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
    key = grant(desktop, issued)
    filed(["合成合同 PUBLIC-2，工程对照。"])
    send(desktop, {"method": "tools/call", "grant": key, "params": {
        "name": "case_library_search", "arguments": {"query": "工程对照"}}})
    call(desktop, key, "summary", file=name, trade_no="PUBLIC-2", original=True)
    answer = call(desktop, key, "answer", text="[[R1]][[R2]]")
    [href] = re.findall(r"\]\((ftrow:[^)]+)\)", answer)
    path, body = target(client, case, issued, href)
    assert client.post(path, json=body).status_code == 200
    with monkeypatch.context() as patch:
        patch.setattr(lookup, "bind", lambda case: None)
        unavailable(client.post(path, json=body))
    unavailable(client.post(path, json=body))

    owner, _, _, fresh = question(client, desktop, case, name)
    path, body = target(client, case, owner, fresh)
    assert client.post(path, json=body).status_code == 200
    database.x("update import_sessions set revoked_revision='retired' where case_id=? and import_id=?",
               [case, source["source_id"]])
    unavailable(client.post(path, json=body))


def test_two_citations_of_one_flow_each_resolve_and_count_once(client, make_case, desktop):
    case = make_case("Synthetic overlap")
    files = carriers(client, case)
    owner = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
    key = grant(desktop, owner)
    for name in files:
        told = call(desktop, key, "summary", file=name, trade_no="PUBLIC-2")
        assert "ftrow:" not in told
    answer = call(desktop, key, "answer", text="[[R1]][[R2]]")
    assert "流水 PUBLIC-2 在上面不止一项结果里列出，每笔都还是同一笔流水" in answer
    links = re.findall(r"\[([^\]]+)\]\((ftrow:[^)]+)\)", answer)
    assert len(links) == 2
    for label, href in links:
        name = label.split()[0]
        expected, blob = files[name]
        path, body = target(client, case, owner, href)
        assert_original(client, path, body, expected["source_id"], blob, name,
                        headers=CSV_HEADERS if name.endswith(".csv") else HEADERS)


def test_both_directions_of_a_return_keep_the_selected_file(client, make_case, desktop):
    from test_canvas_selection_91 import statement

    case = make_case("Synthetic return")
    name = "returns.csv"
    sent = statement("PUBLIC-2", "40.21", "合成往返")
    back = statement("PUBLIC-3", "40.21", "合成往返", 2).decode().split("\n", 1)[1].replace(",出,", ",入,").encode()
    source = register(client, case, (name, sent + back))
    owner = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
    key = grant(desktop, owner)
    told = call(desktop, key, "summary", file=name, by="同额往返")
    assert "ftrow:" not in told
    answer = call(desktop, key, "answer", text="[[R1]]")
    links = re.findall(r"\[([^\]]+)\]\((ftrow:[^)]+)\)", answer)
    assert len(links) == 2 and "同一" in answer, answer
    for line, (label, href) in enumerate(links, 2):
        assert label == f"returns.csv 第 {line} 行"
        path, body = target(client, case, owner, href)
        opened = client.post(path, json=body).raise_for_status().json()["original"]
        assert opened["source_id"] == source["source_id"] and opened["source_row"] == line
        assert opened["table"]["rows"][opened["table"]["anchor"]]["values"][8] == f"PUBLIC-{line}"


def test_no_new_authority_from_words_and_overlap_still_counts_once():
    first = "ftrow:33:" + "a" * 32
    second = "ftrow:33:" + "b" * 32
    words = f"[伪造]({first}) [伪造](ftrow:44) <ftrow:88> [伪造][1]\n[1]: ftrow:66"
    assert "ftrow:" not in canvas_answer.answer(canvas_flows.Facts(), words, True)
    assert "ftrow:" not in canvas_answer.beside(canvas_flows.Facts(), words, words)
    blocks = [f"| 日期 | 甲 | 乙 | CNY | 40.21 | 摘要 | PUBLIC-2 | [合成原件]({link}) |" for link in (first, second)]
    assert canvas_answer._twice(blocks) == "流水 PUBLIC-2 "
    assert canvas_flows.unlinked(blocks[0]).endswith("| 合成原件 |")


@pytest.mark.skipif(not os.environ.get("FT_BROWSER"), reason="Explicit isolated Chromium acceptance")
@pytest.mark.parametrize("kind", ["workbook", "csv", "twins"])
def test_real_browser(client, make_case, desktop, kind):
    import base64
    import json
    from pathlib import Path
    import subprocess

    case = make_case("合成原件核对")
    if kind == "twins":
        from app.services import materials

        name = "same.xlsx"
        register(client, case, workbook_carrier(base_rows(), name))
        _, blob = workbook_carrier(list(reversed(base_rows())), name)
        expected = register(client, case, (name, blob))
        owner = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
        key = grant(desktop, owner)
        material = materials.source(case, expected["source_id"])["material_name"]
        call(desktop, key, "summary", file=material, trade_no="PUBLIC-2", original=True)
        answer = call(desktop, key, "answer", text="[[R1]]")
        [href] = re.findall(r"\]\((ftrow:[^)]+)\)", answer)
        record = 5
    else:
        files = carriers(client, case, kind == "workbook")
        name = "equivalent.xlsx" if kind == "workbook" else "parallel.csv"
        expected, blob = files[name]
        owner, key, answer, href = question(client, desktop, case, name)
        record = 2
    send(desktop, {"method": "revoke", "grant": key})
    label = re.search(r"\[([^\]]+)\]\(ftrow:", answer)[1]
    assert f"第 {record} 行" in label and "交易金额 = 40.21" in answer
    assert href.startswith(f"ftrow:{expected['rows'][record]['flow_id']}:")
    details = dict(cid=case, session=owner["sessionId"], href=href, label=label, name=name, record=record, answer=answer,
                   digest=sha256(blob).hexdigest(), heads=CSV_HEADERS if kind == "csv" else HEADERS, kind=kind)
    checks = Path("build/checks").resolve()
    output = Path(os.environ.get("FT_OUT", checks / "ft119-browser")).resolve()
    assert output.is_relative_to(checks)
    (output / kind).mkdir(parents=True, exist_ok=True)
    with subprocess.Popen(["node", "--input-type=module", "-e", _BROWSER], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, encoding="utf-8",
                          env={**os.environ, "FT_OUT": str(output)}) as child:
        def write(data):
            child.stdin.write(json.dumps(data) + "\n")
            child.stdin.flush()
        write(details)
        for line in child.stdout:
            request = json.loads(line)
            if step := request.get("step"):
                assert kind == "workbook"
                if step == "fresh":
                    updated = dict(owner, generation=request["generation"])
                    _, ticket, fresh, link = question(client, desktop, case, name, owner=updated)
                    send(desktop, {"method": "revoke", "grant": ticket})
                    write(dict(key=request["key"], href=link, label=re.search(r"\[([^\]]+)\]\(ftrow:", fresh)[1]))
                else:
                    assert step in {"damage", "restore", "withdraw"}
                    if step == "withdraw":
                        assert withdraw(client, case, expected) == 200
                    else:
                        imports._path(expected["source_id"], ".xlsx").write_bytes(blob if step == "restore" else b"!" + blob[1:])
                    write(dict(key=request["key"], ok=True))
                continue
            path = request["path"]
            assert path.startswith("/") and not path.startswith("//") and not path.startswith("/__desktop/")
            headers = {"content-type": request.get("type") or "application/json"}
            if request.get("review"):
                headers["X-FundsTrace-Review"] = request["review"]
            reply = client.request(request["method"], path, content=request.get("body"), headers=headers)
            write(dict(key=request["key"], type=reply.headers.get("content-type", ""), status=reply.status_code,
                       disposition=reply.headers.get("content-disposition"), body=base64.b64encode(reply.content).decode()))
        assert child.wait(timeout=10) == 0


# As in drawer_browser.mjs, a single TestClient supplies every request at a checked synthetic origin.
_BROWSER = r"""
// FT119 local browser evidence. Same in-process TestClient transport as tests/drawer_browser.mjs.
// No listener, model, network or external app. Only the nested conversation is synthetic.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {createInterface} from 'node:readline';
import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
const require=createRequire(path.resolve('desktop/harness/tests/package.json'));
const module=process.env.FT_PLAYWRIGHT_MODULE || 'playwright-core';
const {chromium}=require(module);
if(!process.env.FT_PLAYWRIGHT_MODULE)
  assert.equal(require('playwright-core/package.json').version,require('./package.json').devDependencies['playwright-core']);
const {sourceCopies}=require('../../source-copies.cjs');
const origin='http://synthetic.invalid', log=console.error;
const input=createInterface({input:process.stdin,crlfDelay:Infinity});
const {cid,session,href,label,name,digest,record,heads,answer,kind}=await new Promise(done=>input.once('line',s=>done(JSON.parse(s))));
const out=path.join(process.env.FT_OUT,kind);
const pending=new Map(), issues=[], calls=[], files=[], opened=[], releases=[];
let key=0, wire=Promise.resolve(), blockPrepare=false, resume, ready, blockTable=false, replyReady, resumeReply;
const deadline=setTimeout(()=>{log('FT119 browser fixture timed out');void browser.close().finally(()=>process.exit(2))},85000);
deadline.unref();
input.on('line',s=>{const reply=JSON.parse(s);pending.get(reply.key)(reply);pending.delete(reply.key)});
function send(request){
  const receipt=wire.then(()=>new Promise(done=>{
    pending.set(++key,done);process.stdout.write(JSON.stringify({key,...request})+'\n');
  }));
  wire=receipt.then(()=>undefined);return receipt;
}
const browser=await chromium.launch({executablePath:process.env.FT_BROWSER,args:[
  '--disable-background-networking','--disable-component-update','--no-first-run','--host-resolver-rules=MAP * ~NOTFOUND',
  '--disable-sync','--disable-domain-reliability','--disable-extensions','--disable-breakpad','--disable-gpu'
]});
const page=await browser.newPage({viewport:{width:1560,height:960},serviceWorkers:'block',reducedMotion:'reduce'});
log('Chrome',browser.version(),'viewport',page.viewportSize());
page.setDefaultTimeout(15000);
page.on('pageerror', e=>{issues.push(e.message);log('Page error',e.stack || e.message)});
page.on('console',m=>{
  if(m.type()!=='error')return;
  log('Console',m.text().slice(0,160));
  if(!m.text().includes('status of 409'))issues.push('Unexpected console error');
});
const folder=await fs.mkdtemp(path.join(out,'copy-')), frame={url:origin+'/'};
const owner={sender:{mainFrame:frame,isDestroyed:()=>false},senderFrame:frame};
const hash=v=>createHash('sha256').update(v).digest('hex');
const copies=sourceCopies({temporaryDirectory:folder,origin, token:'synthetic-only',
  app:{getFileIcon:async()=>{throw Error('No OS icon')}},
  shell:{async openPath(file){
    assert.equal(path.dirname(path.dirname(file)),folder);
    assert.equal((await fs.stat(file)).mode & 0o200,0);
    opened.push({name:path.basename(file),digest:hash(await fs.readFile(file))});return '';
  }},
  async fetchSource(url,options){
    const u=new URL(url);
    assert.equal(u.origin,origin);assert.equal(options.redirect,'error');
    assert.ok(u.pathname.startsWith('/api/v1/cases/'+cid+'/sources/'));
    const r=await send({path:u.pathname,method:'GET'});
    const bytes=Buffer.from(r.body,'base64');files.push(hash(bytes));
    return new Response(bytes,{status:r.status,headers:{'content-disposition':r.disposition}});
  }});
await page.exposeFunction('sourceAction',async(action,value)=>{
  assert.ok(['prepare','perform','release'].includes(action));
  if(action==='release') releases.push(true);
  const response=await copies[action](owner,value);
  if(action==='prepare' && blockPrepare){ready();await new Promise(resolve=>{resume=resolve})}
  return response;
});
await page.addInitScript(()=>{
  if(window!==top)return;
  window.nextGeneration=0;
  window.outputsReady=[];
  new MutationObserver(events=>{
    for (const event of events) for (const node of event.addedNodes) {
      if (node.tagName==='SCRIPT'&&node.src.endsWith('/__agent/ui/outputs.js'))
        window.outputsReady.push(typeof window.FundsAppNavigation?.registerPage);
    }
  }).observe(document,{childList:true,subtree:true});
  window.FundsAgentWorkbench={open:async()=>'/__agent/synthetic/',revoke(){},
    bindCanvas(binding){window.activeBinding=binding;return binding.sessionId?++window.nextGeneration:null}};
  window.FundsDesktopSources=Object.fromEntries(['prepare','perform','release'].map(action=>[action,value=>window.sourceAction(action,value)]));
});
const escape=text=>text.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const [beforeLink,afterLink]=answer.split('['+label+']('+href+')');
assert.ok(afterLink&&beforeLink.includes('PUBLIC-2'));
const html=`<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<style>body{font:15px/1.65 system-ui;margin:22px;color:#243041}a{color:#175cbf}section{white-space:pre-wrap;overflow-wrap:anywhere;border:1px solid #d6dfed;border-radius:10px;padding:12px;font-size:13px}small{color:#586573}</style>
<main data-conversation-variant="main" data-conversation-session="${session}" data-conversation-region="chat">
<small>合成资料 · 画布问答（原文）</small>
<section>${escape(beforeLink)}<a id="answer"></a>${escape(afterLink)}</section>
<div data-composer-seat><div data-composer-input contenteditable="true"></div></div></main>
<script>
const id=${JSON.stringify(session)};
const link=document.querySelector('#answer');link.textContent=${JSON.stringify(label)};link.setAttribute('href',${JSON.stringify(href)});
window.FundsHarnessEmbed={
workspace:async()=>'work',subscribe(fn){window.emit=(active=true)=>fn({current:active?id:null,state:{running:false},sessions:[{id,workspaceId:'work',blank:true}]});emit()},
bound:async()=>true,open:async()=>true,create:async()=>id,appearance(){},permissions:async()=>({}),
annotationDraft(){},start:async()=>id};
</script></html>`;
const panel=path.resolve('docs/prototypes/agent-workbench');
await page.route('**/*',async route=>{
  const r=route.request(),u=new URL(r.url());
  if (u.origin!==origin){issues.push('unexpected origin');return route.abort()}
  if(u.pathname==='/__agent/outputs/list')return route.fulfill({json:[]});
  if(u.pathname==='/__agent/synthetic/')return route.fulfill({contentType:'text/html; charset=utf-8',body:html});
  if(u.pathname==='/__agent/loader.js')return route.fulfill({path:path.resolve('desktop/harness/workbench/loader.js')});
  if(u.pathname==='/__agent/ui/index.html')return route.fulfill({contentType:'text/html; charset=utf-8',body:`
  <!doctype html><html lang="zh-CN"><meta charset="utf-8">
  <style>body{margin:0}iframe{width:100%;border:0;height:100vh}</style>
  <div id="transcripts"></div><script type="module">
  import {connectLive} from './live.js';
  const sessions=new Map(), session={harnessId:${JSON.stringify(session)},id:1};
  sessions.set(1,session);
  const live=connectLive({state(){}},()=>{}, {sessions,createSession:()=>session});
  live.select(session);
  window.agentPreviewPanel={bind(){},setPresented(on){live.show(on)},navigation:{outside(){}}};
  </script></html>`});
  if (u.pathname.startsWith('/__agent/ui/')){
    const file=path.resolve(panel,u.pathname.slice('/__agent/ui/'.length));
    assert.ok(file.startsWith(panel+path.sep));
    return route.fulfill({path:file});
  }
  const tail=u.pathname+u.search;
  if(u.pathname.startsWith('/api/'))calls.push(u.pathname);
  const res=await send({method:r.method(),path:tail,body:r.postData(),type:r.headers()['content-type'],review:r.headers()['x-fundstrace-review']});
  if(res.status>=400){
    if(res.status!==409||!u.pathname.endsWith('/original/table'))issues.push('Unexpected response '+u.pathname);
    log('HTTP',res.status,u.pathname);
  }
  if(u.pathname.endsWith('/original/table') && blockTable){
    blockTable=false;replyReady();await new Promise(resolve=>{resumeReply=resolve});
  }
  const bytes=Buffer.from(res.body,'base64');
  if(u.pathname.endsWith('/file'))files.push(hash(bytes));
  const headers=res.disposition?{'content-disposition':res.disposition}:{};
  await route.fulfill({status:res.status,headers,contentType:res.type,body:bytes}).catch(()=>{});
});
async function shot(title){
  await page.evaluate(()=>document.fonts.ready);
  await page.screenshot({path:path.join(out,title+'.png')});
}
try {
  await page.goto(origin+'/?case_id='+cid+'&canvas_id=0',{waitUntil:'domcontentloaded'});
  await page.waitForFunction(id=>typeof state!=='undefined' && state.caseId===id && !!state.lastGraph.analysis_revision &&
    !state.graphLoading && !state.firstScreen && window.fundsWorkbenchReady,cid);
  const chat=page.frameLocator('#agentPreviewDock > iframe:not([hidden])').frameLocator('iframe.harness-live');
  const link=chat.locator('#answer');
  await link.waitFor();
  await page.waitForFunction(id=>window.activeBinding?.sessionId===id,session);
  assert.deepEqual(await page.evaluate(()=>window.outputsReady),['function']);
  const generation=await page.evaluate(()=>window.nextGeneration);
  assert.equal(generation,1);
  log('Bound session and canvas, generation',generation,'link label',await link.innerText());
  const sheet=page.locator('dialog.flow-original'), active=sheet.locator('[aria-current=true]');
  const shown=async()=>{
    await active.waitFor();
    assert.equal(await active.getAttribute('data-line'),String(record));
    const labels=await sheet.locator('thead th').allTextContents();
    assert.deepEqual(labels.slice(1),heads);
    const values=await active.locator('td').allTextContents();
    assert.deepEqual(['交易流水号','交易金额','币种'].map(key=>values[heads.indexOf(key)]),['PUBLIC-2','40.21','CNY']);
    const place=await sheet.locator('.original-place').innerText();
    assert.ok(place.includes(name),place);
    assert.equal(await sheet.locator('.jump-original').innerText(),'原行 '+record);
    assert.ok(await sheet.locator('.original-sheet-scroll').evaluate(el=>el===document.activeElement));
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    log('Verified',place,heads.length,'headings, active line',record,'PUBLIC-2 CNY 40.21, viewport focus and outer overflow');
  };
  const closed=async()=>{
    await sheet.waitFor({state:'detached'});
    assert.ok(await link.evaluate(el=>el===document.activeElement));
  };
  const requests=()=>calls.filter(p=>p.includes('/original/table')||p.includes('/api/context/')).length;
  await link.evaluate((el,cid)=>{
    el.click();
    top.FundsRecordLocate(String(cid),{currentTarget:window,target:el,isTrusted:true,button:0,
      preventDefault(){},stopImmediatePropagation(){}});
  },cid);
  assert.equal(await sheet.count(),0); assert.equal(requests(),0);
  await link.focus();await shot('01-answer');
  await link.press('Enter');
  await shown();
  await shot('02-linked-record');
  await page.keyboard.press('Control+f');
  const search=sheet.getByRole('textbox',{name:'查找原表'});
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  await search.fill('PUBLIC-2');
  await sheet.locator('td.sheet-hit').waitFor();
  assert.equal(await sheet.locator('td.sheet-hit').innerText(),'PUBLIC-2');
  await shot('03-cited-row');
  await search.fill('PUBLIC-3');
  await sheet.getByText('PUBLIC-3',{exact:true}).and(sheet.locator('td.sheet-hit')).waitFor();
  assert.equal(await sheet.locator('td.sheet-hit').innerText(),'PUBLIC-3');
  await shot('03-search');
  await sheet.locator('.jump-original').click();
  await sheet.locator('td.sheet-hit').waitFor({state:'detached'});
  await shown();
  const action=sheet.getByRole('button',{name:'打开文件'});
  await action.click();
  await page.waitForFunction(()=>!document.querySelector('dialog.flow-original button.source-file').disabled);
  assert.deepEqual(opened,[{name,digest}]); assert.deepEqual(files,[digest]);
  log('Desktop read-only file opened through sourceCopies',name,'byte digest matched original',digest);
  await page.keyboard.press('Escape');await closed();
  const delivered=new Promise(done=>{replyReady=done});
  blockTable=true;await link.click();await delivered;
  await page.keyboard.press('Escape');await closed();resumeReply();
  await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  assert.equal(await sheet.count(),0);
  log('Dismissed while the table response was held. The callback did not recreate the sheet.');
  const before=requests();
  await link.evaluate(el=>el.setAttribute('href','ftrow:1:../../forged'));
  await link.click();
  assert.equal(await sheet.count(),0);assert.equal(requests(),before);
  await link.evaluate(el=>el.setAttribute('href','ftrow:1:'+'0'.repeat(32)));
  await link.click();
  await sheet.locator('.sheet-message button').waitFor();
  assert.equal(await active.count(),0);assert.ok(await sheet.locator('.source-file').isHidden());
  await shot('04-unavailable');
  await page.keyboard.press('Escape');await closed();
  await link.evaluate((el,href)=>el.setAttribute('href',href),href);
  await link.evaluate(el=>el.textContent='另一个原件 第 1 行');
  await link.click();await sheet.locator('.sheet-message button').waitFor();
  assert.equal(await active.count(),0);assert.ok(await sheet.locator('.source-file').isHidden());
  await page.keyboard.press('Escape');await closed();
  await link.evaluate((el,label)=>el.textContent=label,label);
  await link.click();await shown();
  const waiting=new Promise(resolve=>{ready=resolve});
  blockPrepare=true;await action.click();await waiting;
  await link.evaluate(()=>{window.emit(false);window.emit(true)});
  await sheet.waitFor({state:'detached'});
  assert.ok(await page.evaluate(()=>window.nextGeneration>1));
  resume();
  await page.waitForFunction(()=>window.activeBinding.sessionId);
  for(let i=0;i<80&&!releases.length;i++)await new Promise(done=>setTimeout(done,25));
  assert.deepEqual(releases,[true]);assert.equal(opened.length,1);
  await link.click();await sheet.locator('.sheet-message button').waitFor();
  assert.equal(await active.count(),0);assert.ok(await sheet.locator('.source-file').isHidden());
  log('Rejected synthetic and forged actions. Generation A-B-A released the pending file and refused the old link.');
  if(kind==='workbook'){
    await page.keyboard.press('Escape');await closed();
    // Deliberately damage or withdraw only the TestClient's synthetic upload, after
    // Main has prepared bytes but before the sheet rechecks its authority to open.
    for(const change of ['damage','withdraw']){
      const fresh=await send({step:'fresh',generation:await page.evaluate(()=>window.nextGeneration)});
      assert.notEqual(fresh.href,href);assert.equal(fresh.label,label);
      await link.evaluate((el,target)=>el.setAttribute('href',target),fresh.href);
      await link.click();await shown();
      const prepared=new Promise(resolve=>{ready=resolve});
      await action.click();await prepared;
      assert.ok((await send({step:change})).ok);resume();
      await sheet.locator('.sheet-message button').waitFor();
      assert.equal(await active.count(),0);assert.ok(await sheet.locator('.source-file').isHidden());
      assert.equal(opened.length,1);
      await shot('05-'+change);
      if(change==='damage'){
        assert.ok((await send({step:'restore'})).ok);
        const retry=page.waitForResponse(res=>res.url().endsWith('/original/table'));
        await sheet.locator('.sheet-message button').click();
        assert.equal((await retry).status(),409);
        await sheet.locator('.sheet-message button').waitFor();
        assert.equal(await active.count(),0);
        await shot('06-restored-old-link');
      }
      await page.keyboard.press('Escape');await closed();
    }
    assert.equal(releases.length,3);
    log('Damage and withdrawal during file preparation released both tickets. Restoration needed a new answer.');
  }
  assert.ok(!calls.some(p=>p.includes('/api/context/')));
  assert.deepEqual(issues,[]);
} catch(error){
  log('Last requests',calls.slice(-10));
  await shot('99-failure').catch(()=>{});throw error;
} finally {clearTimeout(deadline);await browser.close(); input.close();}
"""
