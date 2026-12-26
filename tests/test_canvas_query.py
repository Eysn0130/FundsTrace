"""Canvas MCP through the desktop sidecar. All ledger inputs come from synthetic imports."""
import json
import os
from time import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from desktop_backend import DesktopBoundary
from test_canvas_management import create_canvas
from test_case_database_drill import books, RIVALS
from test_cross_source_support import withdraw
from test_desktop_backend import TOKEN, HEADER


PATH = "/__desktop/canvas-query"
MAIN = {**HEADER, "X-FT-Canvas-Owner": "desktop-main"}


@pytest.fixture
def desktop(client):
    return TestClient(DesktopBoundary(client.app, TOKEN, 14321), base_url="http://127.0.0.1:14321", headers=MAIN)


def binding(client, scope, canvas=0):
    case = next(c for c in client.get("/api/cases").json() if c["id"] == scope["case_id"])
    return {"caseKey": str(case["id"]) + "-" + case["created_at"], "canvasId": str(canvas),
            "sessionId": str(uuid4()), "generation": 1, "revision": scope["analysis_revision"]}


def send(desktop, payload, status=200):
    if payload.get("method") == "tools/list":
        payload = {"grant": str(uuid4()), "deadline": int(time() * 1000) + 4000, **payload}
    response = desktop.post(PATH, json=payload)
    assert response.status_code == status, response.text
    return response.json()


def register(desktop, owner):
    result = send(desktop, {"method": "tools/list", **owner})
    assert [t["name"] for t in result["tools"]] == [
        "case_db_summary", "case_db_drill", "case_library_search", "case_db_query", "case_db_schema"]
    assert all(t["inputSchema"]["additionalProperties"] is False for t in result["tools"])
    return result["grant"]


def call(desktop, grant, tool, status=200, **args):
    result = send(desktop, {"method": "tools/call", "grant": grant,
                            "params": {"name": "case_db_" + tool, "arguments": args}}, status)
    if status != 200:
        assert "content" not in result
        return
    return result["content"][0]["text"]


def located(desktop, grant):
    """Every original of one record, by the number a query gives it."""
    number = call(desktop, grant, "query", sql="select flow_no from ledger_rows where trade_no='SYN-P1'").splitlines()[1]
    return call(desktop, grant, "drill", handle=number).splitlines()[1:-1]


def test_canvas_desktop_registration(books, client, desktop, make_case):
    scope, batch = books
    cid = scope["case_id"]
    owner = binding(client, scope)
    for extra in ({"sec-fetch-mode": "cors"}, {"origin": "http://127.0.0.1:14321"}):
        assert desktop.post(PATH, json={"method": "tools/list", **owner}, headers=extra).status_code == 403
    other = create_canvas(client, make_case("Other"), "Other")
    for change in ({"caseKey": str(cid) + "-prior"}, {"canvasId": str(other)}, {"revision": "a" * 32}):
        send(desktop, {"method": "tools/list", **owner, **change}, 409)
    grant = register(desktop, owner)
    # A follow-up question may start with the query itself.
    assert "SYN-Q1" in call(desktop, grant, "query", sql=RIVALS)
    assert "source_records" in call(desktop, grant, "schema")
    call(desktop, grant, "query", 400, sql=RIVALS, case_id=cid + 1)
    assert "SYN-Q1" in call(desktop, grant, "query", sql=RIVALS)
    assert "[[R1]]" in call(desktop, grant, "summary", payer="本方")
    # The answer goes through the same grant, and what was read for one question vouches for no other.
    shown = call(desktop, grant, "answer", text="一共 123,456.00 元。")
    assert "| 付款方 | 收款方 | 币种 |" in shown and "123,456" not in shown
    call(desktop, grant, "answer", 400, text=1)
    handle = located(desktop, grant)[0].split()[0]
    fresh = register(desktop, {**owner, "generation": 2})
    assert "没有此下钻位置" in call(desktop, fresh, "drill", handle=handle)
    assert send(desktop, {"method": "tools/call", "grant": fresh, "params": {
        "name": "case_db_answer", "arguments": {"text": "一共 123,456.00 元。"}}})["again"]
    said = call(desktop, fresh, "answer", text="一共 123,456.00 元。")
    assert said.startswith("这一问没有重新查账") and "123,456" not in said
    apart = register(desktop, {**owner, "sessionId": str(uuid4())})
    assert "不能当作查账结果" in call(desktop, apart, "answer", text="一共 123,456.00 元。")
    send(desktop, {"method": "revoke", "grant": grant})
    call(desktop, grant, "schema", 409)
    slow = register(desktop, {**owner, "generation": 3})
    call(desktop, slow, "summary", payer="本方")
    assert withdraw(client, cid, batch) == 200
    # What was read before the books changed is not shown after, by a slow answer or by one that is late.
    call(desktop, fresh, "answer", 409, text="")
    call(desktop, fresh, "query", 409, sql=RIVALS)
    call(desktop, slow, "answer", 409, text="", late=True)
    send(desktop, {"method": "tools/list", **owner}, 409)


def test_revoke_during_query(books, desktop, client, monkeypatch):
    from app.services import case_database
    scope, _ = books
    grant = register(desktop, binding(client, scope))
    call(desktop, grant, "schema")
    query = case_database.query

    def revoke_after_read(*args, **kwargs):
        result = query(*args, **kwargs)
        send(desktop, {"method": "revoke", "grant": grant})
        return result

    monkeypatch.setattr(case_database, "query", revoke_after_read)
    call(desktop, grant, "query", 409, sql=RIVALS)


@pytest.mark.skipif(not os.environ.get("FT_HARNESS_STAGE"), reason="Requires local DSH runtime modules")
def test_dsh_local_canvas(books, client, database):
    """Opt-in official DSH modules, synthetic completions and a disposable desktop on loopback."""
    import socket
    import subprocess
    from pathlib import Path
    from threading import Thread
    from time import sleep

    import uvicorn

    runtime = os.environ["FT_HARNESS_STAGE"]
    scope, _ = books
    cid = scope["case_id"]
    canvas = create_canvas(client, cid, "Synthetic query")
    owner = binding(client, scope, canvas)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        boundary = DesktopBoundary(client.app, TOKEN, port)
        server = uvicorn.Server(uvicorn.Config(boundary, lifespan="off", access_log=False, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(500):
                if server.started:
                    break
                sleep(0.01)
            assert server.started
            payload = dict(port=port, caseId=str(cid), owner=owner, rivals=RIVALS)
            subprocess.run([os.environ.get("FT_HARNESS_NODE", "node"), "desktop/harness/tests/canvas-query.mjs"],
                           input=json.dumps(payload), text=True, check=True, timeout=60,
                           env={"PATH": os.environ["PATH"], "HOME": str(database.DATA_DIR),
                                "FT_HARNESS_STAGE": str(Path(runtime).resolve())})
        finally:
            server.should_exit = True
            thread.join(5)
        assert not thread.is_alive()
        assert not boundary.canvas_queries.tasks


def test_a_question_that_read_nothing_is_answered_with_the_whole_case(books, desktop, client):
    grant = register(desktop, binding(client, books[0]))
    call(desktop, grant, "schema")
    # Handed back once, then answered by the program.
    assert call(desktop, grant, "answer", text="您指的是哪个账户？") == ""
    shown = call(desktop, grant, "answer", text="您指的是哪个账户？")
    assert "**本案全部往来**" in shown and "| SYN-A | SYN-B | CNY |" in shown


def test_going_round_with_one_tool_does_not_shut_the_others(books, desktop, client):
    grant = register(desktop, binding(client, books[0]))
    texts = [call(desktop, grant, "summary", payer="本方") for _ in range(5)]
    assert "已经查过" in texts[3] and texts[4].startswith("已经查够了")
    searched = send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "name": "case_library_search", "arguments": {"query": "SYN-HT-1"}, "question": "和合同 SYN-HT-1 对得上吗"}})
    assert "知识库" in searched["content"][0]["text"]


def test_a_number_that_is_nowhere_is_read_once_and_not_hunted_for(books, desktop, client, monkeypatch):
    from app.services.knowledge import lookup
    monkeypatch.setattr(lookup, "bind", lambda case: None)
    grant = register(desktop, binding(client, books[0]))

    def asked(**given):
        return send(desktop, {"method": "tools/call", "grant": grant, "params": {
            "name": "case_db_summary", "arguments": given, "question": "QH-RX-740 退款到账了吗？"}})["content"][0]["text"]

    first = asked(trade_no="740")
    assert "程序已按问话先查了知识库和流水" in first and "流水号：QH-RX-740" in first and "知识库里没有这个编号，流水的流水号和摘要里也没有" in first
    assert "不是流水号" in first
    assert "程序已按问话" not in asked(summary="740") and "已经查够了" not in asked(summary="退款") and "已经查够了" in asked(by="对方")
    shown = call(desktop, grant, "answer", text="[[R1]]")
    assert "还没有资料" in shown and "流水号：QH-RX-740" in shown and "本案全部往来" not in shown


def test_a_greeting_in_a_case_with_documents_is_no_look_at_the_books(books, desktop, client, monkeypatch):
    from types import SimpleNamespace
    from pathlib import Path
    from app.services.knowledge import library, lookup, materials
    known = {"pages": [], "documents": [{"id": "a", "name": "退款登记表.docx", "scans": {}, "chunks": [{"id": "a1", "chunk_index": 0, "content": "退款登记表\n登记编号：QH-RX-739"}]}]}
    grant = SimpleNamespace(root=Path("synthetic"), head="edition")
    monkeypatch.setattr(lookup, "bind", lambda case: grant)
    monkeypatch.setattr(library, "snapshot", lambda root, head: known)
    monkeypatch.setattr(materials, "lost", lambda folder, documents: set())
    task = register(desktop, binding(client, books[0]))
    reply = send(desktop, {"method": "tools/call", "grant": task, "params": {
        "name": "case_db_answer", "arguments": {"text": "您好，有什么可以帮您？"}, "question": "你好"}})
    assert "again" not in reply and reply["content"][0]["text"] == "您好，有什么可以帮您？"


def test_what_is_read_ahead_ends_with_the_revision_like_any_read(books, desktop, client, monkeypatch):
    from app import analysis_snapshot
    from fastapi import HTTPException
    grant = register(desktop, binding(client, books[0]))

    def moved(*args, **kwargs):
        raise HTTPException(409)
    monkeypatch.setattr(analysis_snapshot, "revision", moved)
    result = send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "name": "case_db_summary", "arguments": {}, "question": "QH-RX-740 退款到账了吗？"}}, 409)
    assert "content" not in result


def test_verify_before_model_rechecks_revision_and_read_original(books, desktop, client, database):
    scope, copy = books
    owner = binding(client, scope)
    grant = register(desktop, owner)
    call(desktop, grant, "schema")
    handle = next(line.split()[0] for line in located(desktop, grant) if "copy.csv" in line)
    source = json.loads(call(desktop, grant, "drill", handle=handle))["source_id"]
    assert source == copy["source_id"]
    check = {"method": "verify", "grant": grant}
    assert send(desktop, check) == {"current": True}
    other = register(desktop, owner)
    before = {"method": "verify", "grant": other}
    path, = (database.DATA_DIR / "uploads").glob(f"{source}.*")
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    send(desktop, check, 409)
    path.write_bytes(data)
    send(desktop, check, 409)
    assert send(desktop, before) == {"current": True}
    assert withdraw(client, scope["case_id"], copy) == 200
    send(desktop, before, 409)


def test_questions_of_one_case_share_what_the_model_has_read(books, desktop, client, make_case):
    from app import analysis_snapshot
    scope, _ = books
    cid = make_case("Synthetic other")
    other = dict(scope, case_id=cid, analysis_revision=analysis_snapshot.revision(cid))

    def prefix(of):
        grant = register(desktop, binding(client, of))
        return desktop.app.canvas_queries.tasks[grant].prefix
    first = prefix(scope)
    assert prefix(scope) is first and prefix(other) is not first
    # Coming back starts over: the model's one sequence held the other case in between.
    assert prefix(scope) is not first


def test_registration_late_after_deadline_is_not_published(books, desktop, client, monkeypatch):
    from app.services import canvas_query
    scope, _ = books
    owner = binding(client, scope)
    now = time()
    monkeypatch.setattr(canvas_query, "time", lambda: now + 5)
    send(desktop, {"method": "tools/list", **owner, "deadline": int(now * 1000) + 4000}, 409)
    assert not desktop.app.canvas_queries.tasks


@pytest.mark.skipif(not os.environ.get("FT_HARNESS_STAGE"), reason="Requires local DSH runtime modules")
@pytest.mark.parametrize("name", ["lifecycle", "inference"])
def test_dsh_canvas_lifecycle(tmp_path, name):
    import subprocess
    from pathlib import Path

    subprocess.run([os.environ.get("FT_HARNESS_NODE", "node"), f"desktop/harness/tests/canvas-{name}.mjs"],
                   check=True, timeout=60, env={"PATH": os.environ["PATH"], "HOME": str(tmp_path),
                   "FT_HARNESS_STAGE": str(Path(os.environ["FT_HARNESS_STAGE"]).resolve())})


def test_a_question_is_registered_and_answered_beside_a_long_write(books, desktop, client, database):
    """An upgrade re-read writes one case for minutes. The questions on another wait for none of it."""
    import threading
    scope, _ = books
    owner = binding(client, scope)
    writing, written, done = threading.Event(), threading.Event(), []

    def write():
        with database.import_transaction():
            writing.set()
            assert written.wait(120)

    def ask():
        grant = register(desktop, owner)
        done.append("registered")
        assert len(send(desktop, {"method": "inference", "grant": grant})["ticket"]) == 64
        done.append("inference")
        assert "source_records" in call(desktop, grant, "schema")
        assert "SYN-Q1" in call(desktop, grant, "query", sql=RIVALS)
        done.append("queried")
        assert "| SYN-A | SYN-B | CNY |" in call(desktop, grant, "summary", payer="本方")
        assert located(desktop, grant)
        done.append("original")
        assert send(desktop, {"method": "verify", "grant": grant}) == {"current": True}
        assert "SYN-A" in call(desktop, grant, "answer", text="[[R1]]")
        done.append("answered")

    writer, reader = threading.Thread(target=write), threading.Thread(target=ask, daemon=True)
    writer.start()
    try:
        assert writing.wait(30)
        reader.start()
        reader.join(60)
        beside = [*done]
    finally:
        written.set()
        writer.join()
        reader.join(60)
    assert beside == ["registered", "inference", "queried", "original", "answered"]


def test_a_large_case_leaves_the_memory_to_a_write_that_borrowed_it(books, desktop, client, database, monkeypatch):
    """What a question took of the one budget, the write would miss: it cannot spill, and would roll back hours of work."""
    import threading
    from app.services import case_database, case_database_review, upgrade_reread
    scope, _ = books
    owner = binding(client, scope)
    body = {"method": "tools/list", **owner}
    lent, back = threading.Event(), threading.Event()

    def write():
        with database.memory_headroom("synthetic"):
            lent.set()
            assert back.wait(120)

    case_database.release()
    early = register(desktop, owner)  # Asked just before the write began.
    reviewed = []
    reviewer = threading.Thread(target=lambda: reviewed.append(case_database_review._snapshot(scope["case_id"])), daemon=True)
    writer = threading.Thread(target=write)
    writer.start()
    try:
        assert lent.wait(30)
        # A small case is read beside it as ever.
        assert "SYN-Q1" in call(desktop, register(desktop, owner), "query", sql=RIVALS)
        monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 1)
        send(desktop, body, 503)
        # What is read already is no reason to go on: the canvas's sums are taken from the case itself.
        assert "后台正在核对流水" in call(desktop, early, "summary", payer="本方")
        said = call(desktop, early, "answer", text="共 3 笔")
        assert "这一问还没有查账。请稍后再问一次。" in said and "3 笔" not in said
        case_database.release()
        with pytest.raises(case_database.SnapshotError) as busy:
            case_database.snapshot(scope["case_id"])
        assert busy.value.code == "busy"
        # A review in the background waits for the write.
        reviewer.start()
        reviewer.join(1)
        assert reviewer.is_alive() and not reviewed
    finally:
        back.set()
        writer.join()
    reviewer.join(30)
    assert reviewed
    send(desktop, body)


def test_a_question_on_a_deleted_case_is_not_asked_again(books, desktop, client):
    from app.services import case_database_review
    from app.services.decisions import evidence
    scope, _ = books
    owner, case_id = binding(client, scope), scope["case_id"]
    review = {"case_id": case_id, "anchor_id": "1", "analysis_revision": scope["analysis_revision"]}
    tools = case_database_review.for_question(review, lambda: True)
    assert client.delete(f"/api/cases/{case_id}").status_code == 200
    send(desktop, {"method": "tools/list", **owner}, 409)
    with pytest.raises(evidence.Unavailable, match="stale"):
        tools["case_db_schema"].run(review, {})
