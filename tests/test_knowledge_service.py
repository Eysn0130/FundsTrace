"""The knowledge page's routes: window and session binding, case libraries, previews and tasks."""
import json
import re
import subprocess
import sys
import threading
import time

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from app import paths as app_paths
from app.services import knowledge as knowledge_package
from app.services.knowledge import engine, library, lookup, paths, routes, service as service_module
from app.services.knowledge.service import KnowledgeService

P = routes.PREFIX
CREATED = "2026-12-01T08:00:00"


class Models:
    embedding_model_id = "qwen3-embedding-06b"
    params = None

    engine = None

    reason = None

    def available(self):
        return self.reason or self.engine

    def engine_reason(self):
        return self.engine

    batch = True

    def batch_ready(self):
        return self.batch

    def chat_models(self):
        return {"9b": "qwen35-9b", "4b": "qwen35-4b"}

    def upstream_spec(self, priority, embedding_only=False):
        return {"kind": "loopback", "port": 9, "key": "k", "priority": priority, "embedding_only": embedding_only}


@pytest.fixture
def kb(tmp_path, monkeypatch):
    data = (tmp_path / "data").resolve()
    bundle = tmp_path / "bundle"
    (bundle / "static" / "knowledge").mkdir(parents=True)
    (bundle / "static" / "knowledge" / "rail.js").write_text('window.FTKB="__FTKB_WINDOW__";', "utf8")
    monkeypatch.setattr(app_paths, "DATA_DIR", data)
    monkeypatch.setattr(app_paths, "BUNDLE_DIR", bundle)
    # These tests cover the page itself; the closed product entry is tested on its own.
    monkeypatch.setattr(knowledge_package, "ENTRY_OPEN", True)
    (tmp_path / "engine").mkdir()
    (tmp_path / "engine" / engine.EXECUTABLE).write_bytes(b"synthetic engine")
    cases = {"7": CREATED, "8": CREATED}
    knowledge = KnowledgeService(tmp_path / "engine", Models(),
                                 lambda key: (int(key), cases[key]) if key in cases else None)
    app = FastAPI()
    routes.mount_entry(app)
    routes.attach(app, knowledge)
    app.state.knowledge = knowledge
    client = TestClient(app)
    client.cases, client.service = cases, knowledge
    yield client
    knowledge.close()


def open_page(client):
    res = client.get(P + "/rail.js")
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    return re.fullmatch(r'window\.FTKB="([0-9a-f]{32})";', res.text).group(1)


def bind(client, window, case="7", *, generation=0, request=1, scope="case"):
    return client.post(P + "/bind", json={"window": window, "generation": generation, "request": request,
                                          "case": case, "scope": scope})


def opened(client, case="7", scope="case"):
    window = open_page(client)
    res = bind(client, window, case, scope=scope)
    assert res.status_code == 200, res.text
    return window, res.json()


def test_engine_smoke_binds_its_served_page_and_rejects_an_empty_entry(kb, monkeypatch):
    from scripts.knowledge.smoke_engine import _open_window

    assets = paths.web_assets()
    open_page(kb)
    window = _open_window(kb, P, assets)
    open_page(kb)
    assert bind(kb, window).raise_for_status().json()["allowed"]
    monkeypatch.setattr(knowledge_package, "ENTRY_OPEN", False)
    with pytest.raises(SystemExit, match="differs"):
        _open_window(kb, P, assets)


def test_window_token_is_required_and_a_new_page_takes_over_only_by_binding(kb):
    assert bind(kb, None).status_code == 409
    assert bind(kb, "0" * 32).json()["detail"] == "原页面已关闭。"
    old = open_page(kb)
    new = open_page(kb)
    assert old != new
    res = bind(kb, old)
    assert res.status_code == 200 and res.json()["allowed"] is True
    session = res.json()["session"]
    # The same window cannot go back to an older request.
    assert bind(kb, old, request=1).json()["detail"] == "旧会话已失效"
    # Loading the entry script again (a reload, another window) changes nothing.
    open_page(kb)
    assert kb.post(P + "/status", json={"case": "7", "session": session, "seq": 0}).status_code == 200
    # A background bind of another page does not take the library over.
    background = kb.post(P + "/bind", json={"window": new, "generation": 0, "request": 1, "case": "7",
                                            "scope": "case", "background": True})
    assert background.json() == {"allowed": False, "busy": True}
    assert kb.post(P + "/status", json={"case": "7", "session": session, "seq": 0}).status_code == 200
    # Opening the page in the other window does, and ends the earlier session.
    assert bind(kb, new, request=2).json()["allowed"] is True
    assert kb.post(P + "/status", json={"case": "7", "session": session, "seq": 0}).status_code == 409


def test_a_page_that_left_gives_the_library_to_the_next_background_bind(kb):
    background = lambda window, case, request: kb.post(P + "/bind", json={
        "window": window, "generation": 0, "request": request, "case": case, "scope": "case", "background": True}).json()
    first, second, third = open_page(kb), open_page(kb), open_page(kb)
    held = background(first, "7", 1)
    assert held["allowed"] and background(second, "8", 1) == {"allowed": False, "busy": True}
    # Only the page that holds the library can give it back.
    kb.post(P + "/leave", json={"window": second}).raise_for_status()
    assert background(second, "8", 2) == {"allowed": False, "busy": True}
    # A reload of the same case carries the binding on; another case gets its own.
    kb.post(P + "/leave", json={"window": first}).raise_for_status()
    assert background(second, "7", 3) == held
    assert background(third, "8", 1) == {"allowed": False, "busy": True}
    kb.post(P + "/leave", json={"window": second}).raise_for_status()
    taken = background(third, "8", 2)
    assert taken["allowed"] and taken["page_binding"] != held["page_binding"]
    # What the old page still had under way does not take its word back.
    status = {"case": "8", "scope": "case", "page_binding": taken["page_binding"],
              "session": kb.service.active["session"], "seq": 0}
    kb.post(P + "/leave", json={"window": third}).raise_for_status()
    kb.post(P + "/status", json=status).raise_for_status()
    assert background(second, "7", 4)["allowed"]


SAID = "合同 QH-SY-01 价款为人民币 500.00 元。"


def ask_of(kb, case, digit, *, connect=True):
    """A question of the conversation of `case`: a function that sends one step of it."""
    ticket = home_ticket(kb, digit * 36, case=case) if connect else {
        "id": digit * 36, "case": case, "case_key": f"{case}-{kb.cases[case]}", "scope": "case", "binding": "0" * 64}

    def send(op, **more):
        return kb.post(P + "/home", headers={"x-ftkb-owner": "desktop-main"}, json={
            **ticket, "op": op, "model": "9b", "question": "合同 QH-SY-01 价款多少？", "skipped": 0, **more}).json()
    return send


def stock(case):
    from knowledge_fixtures import document
    root, head = paths.case_root(case), "edition-000000000001"
    folder = root / head
    folder.mkdir()
    doc = document(folder, 1, "SYN.txt", f"合成说明\n{SAID}".encode())
    engine.write(folder / "view.json", {"documents": [doc], "pages": [], "graph": {"nodes": [], "edges": []}})
    engine.write(folder / "binding.json", {"kb": "syn", "mcp": "/mcp/syn", "bearer": "syn"})
    engine.write(root / "current.json", dict(library.state(root), head=head, sequence=1, lineage=[head]))


def settle(kb):
    for _ in range(400):
        if not kb.service.task["busy"]:
            return
        time.sleep(0.05)
    raise AssertionError("The question did not end")


def page_works(kb, case, session):
    return kb.post(P + "/status", json={"case": case, "session": session, "seq": 0}).status_code == 200


def held(case):
    """Whether this service still owns the case's library."""
    try:
        library.own(paths.case_root(case)).close()
    except RuntimeError:
        return True
    return False


def test_a_question_connects_its_own_case_and_leaves_the_other_windows_page_alone(kb, monkeypatch):
    panel_worker(kb, monkeypatch, f"answer:{SAID}")
    # No page has bound anything: the first question opens the case's library itself.
    ask_of(kb, "8", "1")
    stock("8")
    window, page = opened(kb, "7")
    ask = ask_of(kb, "8", "2")
    assert page_works(kb, "7", page["session"])
    assert ask("start") == {"busy": True}
    # A question of another case waits its turn; the pages go on, also when one is opened again.
    assert "另一个案件" in ask_of(kb, "7", "3")("start")["text"]
    assert "正在处理" in ask_of(kb, "8", "4")("start")["text"]
    page = bind(kb, window, request=2).json()
    settle(kb)
    answer = ask("status")
    assert "500.00" in answer["text"] and answer["references"]
    assert home_ticket(kb, "2" * 36, case="8")["binding"] == answer["binding"]
    assert page_works(kb, "7", page["session"])
    # A deleted case is let go at once.
    assert held("8")
    kb.cases.pop("8")
    kb.service.case_deleted("8")
    assert set(kb.service.held) == {"7"} == set(kb.service.desks)
    assert "案件已变更" in ask("status")["text"] and page_works(kb, "7", page["session"])


@pytest.mark.parametrize("move", ["through", "same case, then away", "home, then away", "reload", "delete", "general"])
def test_nothing_a_page_does_stops_the_question_of_another_conversation(kb, monkeypatch, move):
    release = threading.Event()
    panel_worker(kb, monkeypatch, f"answer:{SAID}", harness=release)
    ask_of(kb, "8", "1")
    stock("8")
    window, _ = opened(kb, "8" if move == "same case, then away" else "7")
    ask = ask_of(kb, "8", "2")

    def act(step):
        if move == "delete":
            if step:
                kb.cases.pop("7")
                kb.service.case_deleted("7")
            return
        cases = {"through": ["8", "7"], "same case, then away": ["7", "8"], "home, then away": ["", "7"],
                 "reload": ["7", "7"], "general": ["7", "7"]}[move]
        for n, case in enumerate(cases):
            scope = {"scope": "general"} if move == "general" and not n else {}
            bind(kb, window, case, request=10 + 10 * step + n, **scope)

    # While the review environment is checked, while the answer is written, and before it is collected.
    assert ask("start") == {"busy": True}
    act(0)
    release.set()
    kb.service.harness_check["thread"].join(20)
    assert ask("status") == {"busy": True} and kb.service.task["home_id"] == "2" * 36
    act(1)
    assert held("8")
    settle(kb)
    if move != "delete":
        act(2)
    assert "500.00" in ask("status")["text"]


def test_an_uncollected_answer_survives_questions_of_other_cases(kb, monkeypatch):
    panel_worker(kb, monkeypatch, f"answer:{SAID}")
    kb.cases["9"] = "2026-01-09"
    for case, digit in ("8", "1"), ("9", "2"):
        ask_of(kb, case, digit)
        stock(case)
    first = ask_of(kb, "8", "3")
    assert first("start") == {"busy": True}
    settle(kb)
    second = ask_of(kb, "9", "4")
    # What is left of an old question neither connects a library nor disturbs one.
    stale = {"text": service_module.STALE_QUESTION}
    assert first("cancel", id="5" * 36) == stale
    opened(kb, "7")
    assert ask_of(kb, "7", "6", connect=False)("status") == stale and "7" not in kb.service.desks
    assert second("start") == {"busy": True}
    assert "500.00" in first("status")["text"]
    settle(kb)
    assert "500.00" in second("status")["text"]


def test_a_case_created_again_with_the_same_id_gets_nothing_of_the_old_question(kb, monkeypatch):
    panel_worker(kb, monkeypatch, f"answer:{SAID}")
    ask_of(kb, "8", "1")
    stock("8")
    old = home_ticket(kb, "2" * 36, case="8")
    assert ask_of(kb, "8", "2")("start") == {"busy": True}
    # A worker that is only being started still shares the library's lock on macOS and Linux.
    for _ in range(400):
        if kb.service.task.get("process"):
            break
        time.sleep(0.01)
    assert kb.service.task.get("process")
    kb.cases["8"] = "2026-12-05T08:00:00"
    kb.service.case_deleted("8")
    assert not kb.service.task["busy"] and "8" not in kb.service.held
    ask = ask_of(kb, "8", "2", connect=False)
    assert "案件已变更" in ask("status", **old)["text"]
    assert ask("status", binding=old["binding"]) == {"text": service_module.STALE_QUESTION}
    assert home_ticket(kb, "2" * 36, case="8")["binding"] != old["binding"]
    assert library.state(paths.case_root("8"))["sequence"] == 0
    # The new case asks the same: nothing of the deleted case's originals is found.
    fresh = ask_of(kb, "8", "2")
    assert "还没有原文" in fresh("start")["text"] and "references" not in fresh("status")
    # A library that could not be moved away is refused, not read.
    kb.cases["8"] = "2026-12-06T08:00:00"
    kb.service.desks.clear()
    refused = kb.service.home({**old, "op": "catalog", "case_key": f"8-{kb.cases['8']}"})
    assert "已删除的案件" in refused["text"] and "binding" not in refused


def test_a_publication_keeps_its_library_while_pages_and_questions_come_and_go(kb, monkeypatch):
    window, bound = opened(kb, "7")
    ticket = plan(kb, bound).json()["ticket"]
    fake_worker(monkeypatch, 'import json,time;print(json.dumps({"event":"loading"}),flush=True);time.sleep(60)')
    assert kb.post(P + "/upload", json=upload_body(bound, ticket)).json() == {"started": True}
    wait(kb, bound, lambda s: s.get("event") == "loading" and kb.service.task.get("process"))
    settled, reconcile = [], service_module.staging_files.reconcile
    monkeypatch.setattr(service_module.staging_files, "reconcile",
                        lambda root, operation=None: settled.append((root.name, operation)) or reconcile(root, operation))
    for request, case in enumerate(["8", "7", "8"], 2):
        kb.post(P + "/bind", json={"window": window, "generation": 0, "request": request, "case": case,
                                   "scope": "case", "background": True}).raise_for_status()
        home_ticket(kb, "1" * 36, case="7")
        assert held("7") and kb.service.task["busy"]
    assert ("7", None) not in settled
    process = kb.service.task["process"]
    kb.cases.pop("7")
    kb.service.case_deleted("7")
    assert process.wait(timeout=10) is not None and "7" not in kb.service.held


def test_a_library_that_could_not_be_settled_is_not_kept(kb, monkeypatch):
    opened(kb, "7")

    def unreadable(*_):
        raise OSError("SYN")

    with monkeypatch.context() as patch:
        patch.setattr(service_module.staging_files, "reconcile", unreadable)
        assert not kb.service.home({"op": "catalog", "id": "3" * 36, "case": "8", "case_key": f"8-{kb.cases['8']}",
                                    "scope": "case"})["enabled"]
    assert "8" not in kb.service.held and not held("8")
    home_ticket(kb, "3" * 36, case="8")


def test_a_question_first_still_tells_the_page_what_was_left_unfinished(kb, monkeypatch):
    opened(kb, "8")
    kb.service.close()
    left = {"discarded": 1, "retained": 0}
    monkeypatch.setattr(service_module.staging_files, "reconcile",
                        lambda root, operation=None: left if root.name == "8" else {"discarded": 0, "retained": 0})
    kb.service = service_module.KnowledgeService(kb.service.engine, kb.service.models, kb.service.case_lookup)
    service = kb.service
    ask = {"op": "catalog", "id": "7" * 36, "case": "8", "case_key": f"8-{kb.cases['8']}", "scope": "case"}
    assert service.home(ask)["enabled"]
    service.open_page()
    window = next(iter(service.issued))
    page = {"window": window, "generation": 0, "case": "8", "scope": "case"}
    assert service.bind({**page, "request": 1})["interrupted"] == left
    assert service.bind({**page, "request": 2})["interrupted"] is None
    # Nothing connects again once the service is closing.
    service.close()
    assert "enabled" not in service.home(ask) and not service.held


def test_cross_case_requests_are_refused(kb):
    window, first = opened(kb, "7")
    session = first["session"]
    assert kb.post(P + "/status", json={"case": "7", "session": session, "seq": 0}).status_code == 200
    other = kb.post(P + "/status", json={"case": "8", "session": session, "seq": 0})
    assert other.status_code == 409 and other.json()["detail"] == "当前案件或会话已经改变。"
    # Switching the window to another case invalidates the first session.
    second = bind(kb, window, "8", request=2).json()
    assert second["allowed"] and second["session"] != session
    assert kb.post(P + "/status", json={"case": "7", "session": second["session"], "seq": 0}).status_code == 409
    assert kb.post(P + "/status", json={"case": "8", "session": session, "seq": 0}).status_code == 409
    assert kb.post(P + "/status", json={"case": "8", "session": second["session"], "seq": 0}).status_code == 200
    # An unknown case is not bound at all.
    assert bind(kb, window, "99", request=3).json() == {"allowed": False}


def test_deleted_and_recreated_case_is_not_read(kb):
    window, first = opened(kb, "7")
    root = paths.case_root("7")
    assert engine.read(root / "case.json") == {"case_id": "7", "created_at": CREATED}
    kb.cases["7"] = "2026-12-09T10:00:00"
    # The open session belonged to the deleted case.
    assert kb.post(P + "/status", json={"case": "7", "session": first["session"], "seq": 0}).status_code == 409
    again = bind(kb, window, "7", request=2)
    assert again.status_code == 409 and "已删除" in again.json()["detail"]
    assert engine.read(root / "case.json")["created_at"] == CREATED


def test_case_marker_is_rechecked_after_binding(kb):
    from knowledge_fixtures import edition
    _, bound = opened(kb)
    root = paths.case_root("7")
    head = "edition-" + "e" * 12
    edition(root, head)
    library.activate(root, library.state(root), head)
    assert lookup.wiki_page("7", "guide")
    engine.write(root / "case.json", {"case_id": "7", "created_at": "other"})
    res = kb.post(P + "/status", json={"case": "7", "session": bound["session"], "seq": 0})
    assert res.status_code == 409
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "guide")
    engine.write(root / "case.json", {"case_id": "7", "created_at": CREATED})
    assert kb.post(P + "/status", json={"case": "7", "session": bound["session"], "seq": 1}).status_code == 409


def test_background_read_refuses_a_recreated_case(kb):
    from knowledge_fixtures import edition
    opened(kb)
    root = paths.case_root("7")
    head = "edition-" + "d" * 12
    edition(root, head)
    library.activate(root, library.state(root), head)
    assert lookup.wiki_page("7", "guide")
    kb.cases["7"] = "2026-12-19T10:30:00"
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "guide")


def test_lookup_rebind_and_undo_restore_require_fresh_permission(kb, monkeypatch):
    from knowledge_fixtures import edition
    window, first = opened(kb)
    root = paths.case_root("7")
    head = "edition-" + "c" * 12
    edition(root, head)
    library.activate(root, library.state(root), head)
    grant = lookup.bind("7")
    assert lookup.wiki_page("7", "guide", binding=grant)
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("8", "guide", binding=grant)
    # Only the cold external engine is substituted. Restore re-reads the snapshot and originals.
    monkeypatch.setattr(library, "verify_candidate", lambda *args, **kw: None)
    body = {"case": "7", "session": first["session"], "seq": 1}
    assert kb.post(P + "/rollback", json=body).json()["seq"] == 2
    assert lookup.wiki_page("7", "guide") is None
    assert kb.post(P + "/restore", json={**body, "seq": 2}).json()["seq"] == 3
    assert lookup.bind("7").head == head
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "guide", binding=grant)
    restored = lookup.bind("7")
    assert lookup.wiki_page("7", "guide", binding=restored)
    assert bind(kb, window, "8", request=2).json()["allowed"]
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "guide")
    assert bind(kb, window, "7", request=3).json()["allowed"]
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "guide", binding=restored)
    assert lookup.wiki_page("7", "guide")
    assert bind(kb, window, "7", request=4, scope="general").json()["allowed"]
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "guide")


def test_a_reopened_service_must_bind_the_published_library_again(kb):
    from knowledge_fixtures import edition
    opened(kb)
    root = paths.case_root("7")
    head = "edition-" + "a" * 12
    edition(root, head)
    library.activate(root, library.state(root), head)
    grant = lookup.bind("7")
    kb.service.close()
    reopened = KnowledgeService(kb.service.engine, Models(), kb.service.case_lookup)
    try:
        with pytest.raises(lookup.Unavailable):
            lookup.wiki_page("7", "guide")
        window = re.fullmatch(r'window\.FTKB="([0-9a-f]{32})";', reopened.open_page())[1]
        assert reopened.bind({"window": window, "generation": 0, "request": 1, "case": "7"})["seq"] == 1
        with pytest.raises(lookup.Unavailable):
            lookup.wiki_page("7", "guide", binding=grant)
        assert "QH-GD-11" in lookup.wiki_page("7", "guide")["content"]
    finally:
        reopened.close()


def test_general_and_case_libraries_are_separate(kb):
    window, case = opened(kb, "7")
    assert case["scope"] == "case" and case["seq"] == 0 and case["nine"] is True
    assert (paths.case_root("7") / "current.json").is_file()
    general = bind(kb, window, "7", request=2, scope="general").json()
    assert general["scope"] == "general" and general["case_name"] == "通用资料 · 独立存储"
    assert (paths.general_root() / "current.json").is_file() and not (paths.general_root() / "case.json").exists()
    assert kb.service.root == paths.general_root()
    bind(kb, window, "8", request=3)
    assert kb.service.root == paths.case_root("8")
    # Only the bound case's library is locked; the previous one is released.
    library.own(paths.case_root("7")).close()
    with pytest.raises(RuntimeError):
        library.own(paths.case_root("8"))


def home_ticket(client, key, scope="case", case="7"):
    request = {"case": case, "case_key": case + "-" + client.cases[case], "scope": scope, "id": key}
    response = client.post(P + "/home", headers={"x-ftkb-owner": "desktop-main"},
                           json={**request, "op": "catalog"}).json()
    assert response["enabled"] and response["case_key"] == case + "-" + client.cases[case]
    assert response["nine"] and re.fullmatch("[a-f0-9]{64}", response["binding"])
    return {**request, "binding": response["binding"]}


def test_unready_models_and_empty_libraries(kb):
    _, bound = opened(kb)
    body = {"case": "7", "session": bound["session"], "seq": 0, "id": "doc-1", "model": "4b"}
    assert kb.post(P + "/compile", json=body).status_code == 409
    ticket = home_ticket(kb, "0" * 36)
    assert kb.post(P + "/home", json={"op": "catalog", "case": "8"},
                   headers={"x-ftkb-owner": "desktop-main"}).json()["enabled"] is False
    assert kb.post(P + "/home", json={"op": "catalog", "case": "7"}).status_code == 403
    start = kb.post(P + "/home", headers={"x-ftkb-owner": "desktop-main"},
                    json={**ticket, "op": "start", "question": "退款",
                          "model": "4b", "skipped": 0})
    assert start.json() == {"text": "本案知识库还没有原文。请先在左侧知识库中添加文档。"}


def plan(kb, bound, name="说明.md", data="# 说明\n\n合成内容。\n".encode()):
    return kb.post(P + "/plan", data={"case": "7", "session": bound["session"], "seq": "0"},
                   files=[("documents", (name, data, "text/markdown"))])


def upload_body(bound, ticket):
    return {"case": "7", "session": bound["session"], "seq": 0, "ticket": ticket, "selected": [0],
            "index_only": True, "model": "4b"}


def fake_worker(monkeypatch, script):
    started = []

    def spawn(payload):
        started.append(payload)
        proc = subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                start_new_session=True)
        proc.stdin.close()
        started.append(proc)
        return proc
    monkeypatch.setattr(service_module, "spawn_worker", spawn)
    return started


def wait(kb, bound, until):
    for _ in range(200):
        status = kb.post(P + "/status", json={"case": "7", "session": bound["session"], "seq": 0}).json()
        if until(status):
            return status
        time.sleep(0.05)
    raise AssertionError(status)


def test_preview_ticket_is_bound_to_session_and_expires(kb, monkeypatch):
    window, bound = opened(kb)
    preview = plan(kb, bound)
    assert preview.status_code == 200, preview.text
    ticket = preview.json()["ticket"]
    assert preview.json()["items"][0]["name"] == "说明.md" and "error" not in preview.json()["items"][0]
    assert kb.post(P + "/upload", json=upload_body(bound, "0" * 40)).status_code == 409
    kb.service.staging["expires"] = time.monotonic() - 1
    expired = kb.post(P + "/upload", json=upload_body(bound, ticket))
    assert expired.status_code == 409 and expired.json()["detail"] == "本次预览已失效，请重新选择文件。"
    # A new session (here: a rebind of a new generation) drops the preview.
    ticket = plan(kb, bound).json()["ticket"]
    rebound = bind(kb, window, generation=1, request=2).json()
    assert kb.post(P + "/upload", json=upload_body(rebound, ticket)).status_code == 409
    # A valid preview starts one worker with everything it needs in its payload.
    ticket = plan(kb, rebound).json()["ticket"]
    started = fake_worker(monkeypatch, 'import json;print(json.dumps({"event":"failed","code":"capacity",'
                                       '"reason":"RuntimeError","stage":"loading","requests":[],'
                                       '"detail":"SYN-RAW path","engine_log":"SYN-RAW document"}))')
    assert kb.post(P + "/upload", json=upload_body(rebound, ticket)).json() == {"started": True}
    payload = started[0]
    assert payload["root"] == str(paths.case_root("7")) and payload["action"] == "upload"
    assert payload["chat_model"] == "qwen35-4b" and payload["upstream"]["priority"] == "batch"
    keys = engine.read(paths.case_root("7") / "private.json")
    assert payload["relay"] == {"port": keys["port"], "key": keys["key"]} and payload["operation"]
    status = wait(kb, rebound, lambda s: not s["busy"])
    assert status["event"] == "failed" and status["reason"] == "capacity"
    journal = kb.service.journal.read_text("utf8")
    assert "worker_error" in journal and "capacity" in journal and "SYN-RAW" not in journal
    # The preview is spent.
    assert kb.post(P + "/upload", json=upload_body(rebound, ticket)).status_code == 409


def test_a_running_task_stays_with_its_page_and_passes_on_when_that_page_goes_quiet(kb, monkeypatch):
    _, bound = opened(kb)
    ticket = plan(kb, bound).json()["ticket"]
    started = fake_worker(monkeypatch, 'import json,time;print(json.dumps({"event":"loading"}),flush=True);'
                                       'time.sleep(60)')
    assert kb.post(P + "/upload", json=upload_body(bound, ticket)).json() == {"started": True}
    status = wait(kb, bound, lambda s: s.get("event") == "loading" and kb.service.task.get("process"))
    assert status["busy"] and status["action"] == "upload"
    proc = started[1]
    run = kb.service.task["run"]
    wrong = kb.post(P + "/cancel", json={"case": "7", "session": bound["session"], "seq": 0, "run": "x"})
    assert wrong.status_code == 409 and proc.poll() is None
    assert kb.service.task["run"] == run
    # A reload or another window loads the entry script again: the task goes on.
    other = open_page(kb)
    time.sleep(0.3)
    assert proc.poll() is None and kb.service.task["busy"]
    # While the first page still follows its task, another page cannot take the library, for any case or scope.
    for case, scope in (("7", "case"), ("8", "case"), ("7", "general")):
        refused = bind(kb, other, case, request=1, scope=scope)
        assert refused.status_code == 409 and refused.json()["detail"] == service_module.OTHER_WINDOW_BUSY
    assert proc.poll() is None and kb.service.task["run"] == run
    # Once quiet, the original page loses access. The same library adopts the
    # running task with a fresh session; another case still waits for it.
    monkeypatch.setattr(service_module, "PAGE_SILENT_SECONDS", 0)
    time.sleep(0.05)
    assert bind(kb, other, "8", request=2).status_code == 409
    adopted = bind(kb, other, request=3).json()
    assert adopted["allowed"] is True and adopted["session"] != bound["session"]
    old = {"case": "7", "session": bound["session"], "seq": 0, "run": run}
    assert kb.post(P + "/status", json=old).status_code == 409
    assert kb.post(P + "/cancel", json=old).status_code == 409
    assert proc.poll() is None and kb.service.task["run"] == run
    assert kb.post(P + "/status", json={"case": "7", "session": adopted["session"], "seq": adopted["seq"]}
                   ).json()["busy"] is True
    # The adopting page can stop it like its own.
    cancelled = kb.post(P + "/cancel", json={"case": "7", "session": adopted["session"], "seq": adopted["seq"],
                                             "run": run})
    assert cancelled.json() == {"cancelled": True}
    assert proc.poll() is not None or proc.wait(timeout=10) is not None


def test_opening_another_page_takes_over_an_idle_library(kb):
    first, bound = opened(kb)
    taken = bind(kb, open_page(kb), "8").json()
    assert taken["allowed"] is True and taken["session"] != bound["session"]
    assert kb.post(P + "/status", json={"case": "7", "session": bound["session"], "seq": bound["seq"]}
                   ).status_code == 409


def test_nothing_is_added_before_the_local_embedding_model_is_ready(kb, monkeypatch):
    _, bound = opened(kb)
    assert bound["embedding"] is True
    monkeypatch.setattr(Models, "embedding_model_id", None)
    _, bound = opened(kb)
    assert bound["embedding"] is False
    ticket = plan(kb, bound).json()["ticket"]  # previewing reads the files here and stays open
    spawned = fake_worker(monkeypatch, "pass")
    refused = kb.post(P + "/upload", json=upload_body(bound, ticket))
    assert refused.status_code == 409 and refused.json()["detail"] == service_module.NO_EMBEDDING
    assert spawned == [] and not kb.service.task["busy"]


def test_libraries_of_deleted_cases_move_to_removed(kb):
    opened(kb, "7")
    bind(kb, open_page(kb), "8")
    removed = paths.knowledge_root() / "removed"
    # Both cases still exist: nothing moves.
    assert kb.service.retire_deleted() == 0 and not removed.exists()
    del kb.cases["7"]
    kb.cases["8"] = "2026-12-09T10:00:00"
    # Case 7 was deleted and its library is closed; case 8 was recreated but its old library is still open (locked).
    assert kb.service.retire_deleted() == 1
    assert not paths.case_root("7").exists() and paths.case_root("8").is_dir()
    (moved,) = removed.iterdir()
    assert moved.name.startswith("7-") and (moved / "current.json").is_file()


def test_history_changes_need_the_engine(kb):
    window, case = opened(kb, "7")
    kb.service.models.engine = "engine_unavailable"
    for action in ("rollback", "restore", "branch"):
        res = kb.post(P + "/" + action, json={"case": "7", "session": case["session"], "seq": 0})
        assert res.status_code == 503 and "引擎不可用" in res.json()["detail"], (action, res.text)


def test_deleting_the_open_case_moves_its_library_at_once(kb):
    window, case = opened(kb, "7")
    del kb.cases["7"]
    assert kb.service.case_deleted(7) == 1
    assert not paths.case_root("7").exists()
    (moved,) = (paths.knowledge_root() / "removed").iterdir()
    assert moved.name.startswith("7-") and (moved / "current.json").is_file()
    assert kb.post(P + "/status", json={"case": "7", "session": case["session"], "seq": 0}).status_code == 409
    # The general library stays bound and usable.
    assert bind(kb, window, "8", request=2, scope="general").status_code == 200


def test_wiki_extraction_waits_for_the_batch_tier(kb):
    window, case = opened(kb, "7")
    assert case["batch"] is True
    kb.service.models.batch = False
    assert bind(kb, window, "7", request=2).json()["batch"] is False
    case = bind(kb, window, "7", request=3).json()
    with pytest.raises(HTTPException) as refused:
        kb.service.begin(case["session"], 0, "compile", "9b", document="d")
    assert refused.value.status_code == 409 and "Wiki 提炼暂未开放" in refused.value.detail
    with pytest.raises(HTTPException) as refused:
        kb.service.begin(case["session"], 0, "upload", "9b", inputs=[], index_only=False)
    assert "Wiki 提炼暂未开放" in refused.value.detail


def test_a_closed_entry_serves_the_empty_script_with_everything_installed(kb, monkeypatch):
    monkeypatch.setattr(knowledge_package, "ENTRY_OPEN", False)
    closed = kb.get(P + "/rail.js")
    # No navigation button, page or settings tab (appearance.js adds the tab only for FundsKnowledgeSettings).
    assert closed.status_code == 200 and closed.headers["content-type"].startswith("text/javascript")
    assert "FTKB" not in closed.text and "FundsKnowledge" not in closed.text and not kb.service.issued
    monkeypatch.setattr(knowledge_package, "ENTRY_OPEN", True)
    assert "FTKB" in kb.get(P + "/rail.js").text


def test_the_entry_is_open_in_this_release_on_both_sides():
    import re
    from pathlib import Path

    assert knowledge_package.ENTRY_OPEN is True
    policy = (Path(__file__).resolve().parents[1] / "desktop" / "host-policy.cjs").read_text("utf8")
    assert re.findall(r"^const KNOWLEDGE_ENTRY = (true|false);$", policy, re.M) == ["true"]


def test_no_knowledge_entry_without_the_engine_or_the_mounted_service(kb):
    (kb.service.engine / engine.EXECUTABLE).unlink()
    empty = kb.get(P + "/rail.js")
    assert empty.status_code == 200 and "__FTKB" not in empty.text and "FTKB" not in empty.text
    app = FastAPI()
    routes.mount_entry(app)
    web = TestClient(app).get(P + "/rail.js")
    assert web.status_code == 200 and web.headers["content-type"].startswith("text/javascript")


def test_indexing_needs_the_embedding_model_but_not_qwen(kb, monkeypatch):
    # Only the embedding model is downloaded: Qwen cannot run, yet documents can be indexed (not extracted).
    _, bound = opened(kb)
    kb.service.models.reason = "models_missing"
    ticket = plan(kb, bound).json()["ticket"]
    started = fake_worker(monkeypatch, 'import json;print(json.dumps({"event":"failed","code":"capacity",'
                                       '"reason":"RuntimeError","stage":"loading","requests":[]}))')
    assert kb.post(P + "/upload", json=upload_body(bound, ticket)).json() == {"started": True}
    assert started[0]["upstream"]["embedding_only"] is True
    wait(kb, bound, lambda s: not s["busy"])
    # Extraction needs Qwen: refused at the entry with a plain reason, never failed in the worker.
    with pytest.raises(HTTPException) as refused:
        kb.service.begin(bound["session"], 0, "upload", "9b", inputs=[], index_only=False)
    assert refused.value.status_code == 400 and refused.value.detail == "该模型未就绪。"
    # Without the embedding model nothing is added at all.
    kb.service.models.embedding_model_id = None
    with pytest.raises(HTTPException) as refused:
        kb.service.begin(bound["session"], 0, "upload", "9b", inputs=[], index_only=True)
    assert refused.value.status_code == 409 and "本机检索模型" in refused.value.detail


def test_a_refused_question_from_the_agent_panel_says_why_and_is_journaled(kb, monkeypatch):
    window, first = opened(kb, "7")
    service = kb.service
    ask = {**home_ticket(kb, "0" * 8 + "-0000-0000-0000-" + "0" * 12), "op": "start",
           "question": "合同编号是什么", "model": "9b", "skipped": 0}
    real = library.snapshot
    monkeypatch.setattr(service_module.library, "snapshot",
                        lambda *a, **k: {**real(*a, **k), "documents": [{"id": "d"}]})
    # No checked Harness tree yet (this service has none): the panel gets the reason, not a generic failure.
    assert service.home(ask) == {"text": "查证环境正在准备，请稍后再试。"}
    assert service.home({**ask, "question": " "}) == {"text": "请输入要查证的问题。"}
    journal = [json.loads(line) for line in service.journal.read_text("utf8").splitlines()]
    refused = [entry for entry in journal if entry["event"] == "home_refused"]
    assert [(e["op"], e["status"], e["reason"]) for e in refused] == [
        ("start", 409, "查证环境正在准备，请稍后再试。"), ("start", 400, "请输入要查证的问题。")]
    # The question itself never reaches the journal.
    assert "合同编号" not in service.journal.read_text("utf8")


def test_a_question_that_ended_without_an_answer_tells_the_panel_why(kb):
    opened(kb, "7")
    service = kb.service
    key = "1" * 8 + "-0000-0000-0000-" + "1" * 12
    status = {**home_ticket(kb, key), "op": "status"}
    for reason, text in [("harness_exit", service_module.ASK_FAILED["harness_exit"]),
                         ("no_evidence", service_module.ASK_FAILED["no_evidence"]),
                         ("other", "本次查询未能完成，没有可核对的答复。"), (None, "本次查询未能完成，没有可核对的答复。")]:
        service.desks["7"]["asked"][key] = dict(scope="case", seq=0, busy=False, event="failed",
                                                **({"reason": reason} if reason else {}))
        assert service.home(status) == {"text": text}
    assert "模型仍在加载" in service_module.ASK_FAILED["harness_exit"]


@pytest.mark.parametrize("failure", [OSError, ValueError, KeyError])
def test_home_refuses_unreadable_original_and_the_answer_of_a_recreated_case(kb, monkeypatch, failure):
    opened(kb)
    service = kb.service
    key = "a" * 36
    status = {**home_ticket(kb, key), "op": "status"}
    task = service.desks["7"]["asked"][key] = dict(scope="case", seq=0, busy=False, answer={
        "ids": ["d"], "text": "SYN-RAW", "positions": {}, "blocked": False, "model": "9b"})
    headers = {"x-ftkb-owner": "desktop-main"}

    def poll(**patch):
        return kb.post(P + "/home", headers=headers, json={**status, **patch}).json()

    def unreadable(*args):
        raise failure("SYN-RAW")

    with monkeypatch.context() as m:
        m.setattr(library, "snapshot", lambda *_: {"documents": []})
        refused = {"text": "未找到可核对的原件，或文件内容已改变。"}
        assert poll() == refused
        m.setattr(library, "snapshot", lambda *_: {"documents": [{"id": "d"}]})
        m.setattr(service, "_version", lambda *_: {"head": "edition-test", "sequence": 0})
        assert poll() == {"text": "查证请求已经失效。"}
        status.update(home_ticket(kb, key))
        task["answer"]["head"] = "edition-test"
        m.setattr(service_module.materials, "reread", unreadable)
        assert poll() == refused
        assert poll(op="SYN-RAW") == {"text": "无效操作。"}
    service.case_deleted("7")
    assert poll() == {"text": "查证请求已经失效。"}
    home_ticket(kb, key)
    assert poll() == {"text": "查证请求已经失效。"}
    assert "SYN-RAW" not in service.journal.read_text("utf8")


def panel_worker(kb, monkeypatch, mode, *, harness=None):
    def spawn(payload):
        command = [sys.executable, "-c", "import sys; sys.path.insert(0, 'tests'); "
                   "from knowledge_fixtures import question_worker; question_worker(*sys.argv[1:])",
                   mode, str(app_paths.DATA_DIR)]
        proc = subprocess.Popen(command, cwd=app_paths.ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                start_new_session=True)
        proc.stdin.write(json.dumps(payload).encode())
        proc.stdin.close()
        return proc

    found = {"node": "syn", "profile": app_paths.ROOT / "desktop/review-runtime/profile"}
    kb.service.harness = (lambda: harness.wait(8) and found) if harness else found
    monkeypatch.setattr(service_module, "spawn_worker", spawn)


@pytest.mark.parametrize("mode", ["before", "before_changed", "during", "during_changed", "after", "after_changed",
                                  "after_replaced", "no_tool", "empty", "no_hit", "ok"])
def test_panel_question_through_worker(kb, monkeypatch, mode):
    from knowledge_fixtures import damage_original, document

    opened(kb)
    root = paths.case_root("7")
    head = "edition-000000000001"
    folder = root / head
    folder.mkdir()
    # Only an amount or a payment that its original states is given in the model's own words.
    said = "合同 QH-SY-01 价款为人民币 500.00 元。"
    doc = document(folder, 1, "SYN.txt", f"合成说明\n{said}".encode())
    engine.write(folder / "view.json", {"documents": [doc], "pages": []})
    engine.write(folder / "binding.json", {"kb": "syn", "mcp": "/mcp/syn", "bearer": "syn"})
    engine.write(root / "current.json", dict(library.state(root), head=head, sequence=1, lineage=[head]))
    original = folder / "originals" / doc["sha256"]
    if mode.startswith("before"):
        damage_original(original, mode)

    panel_worker(kb, monkeypatch, f"answer:{said}" if mode == "ok" else mode)

    ticket = home_ticket(kb, "b" * 36)

    def home(op):
        return kb.post(P + "/home", headers={"x-ftkb-owner": "desktop-main"},
                       json={**ticket, "op": op, "model": "9b",
                             "question": "合同 QH-SY-01 价款多少？" if mode == "ok" else "SYN question", "skipped": 0}).json()

    assert home("start") == {"busy": True}
    for _ in range(400):
        if not kb.service.task["busy"]:
            break
        time.sleep(0.05)
    assert not kb.service.task["busy"]
    if mode.startswith("after"):
        assert kb.service.task["event"] == "answered"
        if mode == "after_replaced":
            # Same id, file name, head and sequence, but a different registered original.
            substitute = document(folder, 1, "SYN.txt", b"SYN different source")
            engine.write(folder / "view.json", {"documents": [substitute], "pages": []})
        else:
            damage_original(original, mode)
    result = home("status")
    if mode.startswith("after"):
        assert result == {"text": "未找到可核对的原件，或文件内容已改变。"}
    elif mode.startswith(("before", "during")):
        assert result["text"].startswith("本次查到的《SYN.txt》原件已损坏或缺失") and "SYN answer" not in result["text"]
        assert result["references"] == []
    elif mode in ("no_tool", "empty"):
        assert result == {"text": "本次查证未完成，未能形成可核对的答复。请稍后重试。"}
    elif mode == "no_hit":
        assert result["text"].startswith("本次没有取得可回查的原文分块") and result["references"] == []
    else:
        assert result["text"] == said and result["references"][0]["ordinal"] == 0
    journal = kb.service.journal.read_text("utf8")
    assert all(text not in journal for text in ("SYN question", "SYN answer", "QH-SY-01", "500.00", "SYN.txt", str(folder), doc["sha256"]))


@pytest.mark.parametrize("said", ["价款为 77777.00 元", "有效"], ids=["amount", "wording"])
def test_a_held_answer_returns_the_originals_own_sentences_with_openable_positions(kb, monkeypatch, said):
    from knowledge_fixtures import document

    opened(kb)
    root = paths.case_root("7")
    head = "edition-000000000001"
    folder = root / head
    folder.mkdir()
    texts = ["合同编号：QH-HT-93\n本合同总价为人民币 125000.00 元。", "合同 QH-HT-93 价款为人民币 90000.00 元。"]
    docs = [document(folder, i, f"资料{i}.md", text.encode()) for i, text in enumerate(texts, 1)]
    engine.write(folder / "view.json", {"documents": docs, "pages": []})
    engine.write(folder / "binding.json", {"kb": "syn", "mcp": "/mcp/syn", "bearer": "syn"})
    engine.write(root / "current.json", dict(library.state(root), head=head, sequence=1, lineage=[head]))
    panel_worker(kb, monkeypatch, f"answer:合同 QH-HT-93 {said}。")
    ticket = {**home_ticket(kb, "b" * 36), "question": "合同 QH-HT-93 的价款是多少？", "model": "9b", "skipped": 0}
    assert kb.service.home({**ticket, "op": "start"}) == {"busy": True}
    for _ in range(400):
        if not kb.service.task["busy"]:
            break
        time.sleep(0.05)
    result = kb.service.home({**ticket, "op": "status"})
    assert said not in json.dumps(result, ensure_ascii=False)
    # Each file keeps its own link. A panel that shows the sentences does not repeat it.
    assert [ref["ordinal"] for ref in result["references"]] == [0, 1] and all(ref["locator"] for ref in result["references"])
    rows = result["excerpts"]["rows"]
    # The second file was never retrieved, yet it states another amount for the same number.
    # The sentence that names the number and the price asked for comes first, the rest as in the originals.
    assert [row["text"] for row in rows] == [texts[1], "合同编号：QH-HT-93", "本合同总价为人民币 125000.00 元。"]
    version = {"sequence": 1, "head": head}
    for row in rows:
        doc, point = service_module._resolve_citation(row["locator"], kb.service.active["case"], "case", version, docs)
        assert doc["locations"][point[0]]["text"][point[1]:point[2]] == row["text"]
    journal = kb.service.journal.read_text("utf8")
    assert "125000" not in journal and "QH-HT-93" not in journal


@pytest.mark.parametrize("ending", ["ready", "absent", "failed", "cancelled", "reopened"])
def test_a_question_waits_for_the_first_harness_check_without_blocking_the_page(kb, monkeypatch, ending):
    _, bound = opened(kb)
    release, checks, begun = threading.Event(), [], []

    def harness():
        checks.append(1)
        assert release.wait(8)
        if ending == "failed":
            raise RuntimeError("SYN private path")
        return None if ending == "absent" else {"node": "syn"}

    kb.service.harness = harness
    monkeypatch.setattr(library, "snapshot", lambda *_: {"documents": [{"id": "d"}]})
    begin = kb.service.begin
    monkeypatch.setattr(kb.service, "begin", lambda *a, **k: begun.append(k) if k.get("harness") else begin(*a, **k))
    ticket = home_ticket(kb, "d" * 36)

    def home(op, **more):
        return kb.service.home({**ticket, "op": op, **more})

    try:
        asked = time.monotonic()
        assert home("start", model="9b", question="SYN question", skipped=0) == {"busy": True}
        # The page's own probe (8 seconds) and the Agent's request (12 seconds) are answered meanwhile.
        page = {"case": "7", "session": bound["session"], "seq": 0}
        assert kb.post(P + "/status", json=page).status_code == 200
        assert home("status") == {"busy": True}
        assert time.monotonic() - asked < 5 and not begun
        if ending == "cancelled":
            assert home("cancel") == {"busy": False}
        elif ending == "reopened":
            kb.service.invalidate()
    finally:
        release.set()
    kb.service.harness_check["thread"].join(20)
    if ending in ("ready", "reopened"):
        assert home("status") == {"busy": True}
        assert begun[0]["harness"] == {"node": "syn"} and begun[0]["question"] == "SYN question"
    elif ending == "absent":
        assert home("status") == {"text": "查证环境正在准备，请稍后再试。"}
    elif ending == "failed":
        with pytest.raises(RuntimeError):
            home("status")
    elif ending == "cancelled":
        assert home("status") == {"text": service_module.STALE_QUESTION}
    if ending not in ("ready", "reopened"):
        assert not begun
    assert not kb.service.desks["7"]["waiting"] and checks == [1]
    if ending == "cancelled":
        # A later question checks again instead of taking what a withdrawn one left behind.
        ticket = home_ticket(kb, "e" * 36)
        assert home("start", model="9b", question="SYN question", skipped=0) == {"busy": True}
        assert checks == [1, 1] and len(begun) == 1


def test_a_waiting_question_is_dropped_when_it_is_refused(kb, monkeypatch):
    opened(kb)
    release = threading.Event()
    kb.service.harness = lambda: release.wait(8) and None
    monkeypatch.setattr(library, "snapshot", lambda *_: {"documents": [{"id": "d"}]})
    ticket = home_ticket(kb, "f" * 36)
    try:
        assert kb.service.home({**ticket, "op": "start", "model": "9b", "question": "SYN question",
                                "skipped": 0}) == {"busy": True}
        kb.service.task = {"busy": True, "event": None}
        assert "正在处理" in kb.service.home({**ticket, "op": "status"})["text"]
        assert not kb.service.desks["7"]["waiting"]
    finally:
        release.set()
        kb.service.task = {"busy": False, "event": None}


def test_panel_refuses_an_unreadable_snapshot_on_the_second_check(kb, monkeypatch):
    opened(kb)
    kb.service.harness = {"node": "syn"}
    reads = []

    def snapshot(*_):
        reads.append(1)
        if len(reads) == 1:
            return {"documents": [{"id": "d"}]}
        raise OSError("SYN private path")

    monkeypatch.setattr(library, "snapshot", snapshot)
    assert kb.service.home({**home_ticket(kb, "c" * 36), "op": "start", "model": "9b",
                            "skipped": 0, "question": "SYN question"}) == {"text": "未找到可核对的原件，或文件内容已改变。"}
    assert len(reads) == 2 and not kb.service.task["busy"]
    assert "SYN" not in kb.service.journal.read_text("utf8")


def test_panel_delayed_start_cannot_claim_a_different_question_or_edition(kb, monkeypatch):
    from knowledge_fixtures import edition

    window, first = opened(kb)
    root = paths.case_root("7")
    head = "edition-" + "1" * 12
    edition(root, head)
    library.activate(root, library.state(root), head)
    request = {"case": "7", "case_key": "7-" + CREATED, "id": "1" * 36, "scope": "case"}
    headers = {"x-ftkb-owner": "desktop-main"}
    for wrong in (None, "7-other"):
        denied = kb.post(P + "/home", headers=headers, json={**request, "case_key": wrong, "op": "catalog"}).json()
        assert not denied["enabled"] and "binding" not in denied
    before = kb.post(P + "/home", headers=headers, json={**request, "op": "catalog"}).json()
    start = {**request, "binding": before.get("binding"), "op": "start", "skipped": 0,
             "model": "9b", "question": "SYN?"}
    refused = {"text": "查证请求已经失效。"}
    assert bind(kb, window, "8", generation=1, request=2).json()["allowed"]
    rebound = bind(kb, window, "7", generation=2, request=3).json()
    assert first["session"] != rebound["session"]
    # The question belongs to the case and its edition, whatever the page opened meanwhile.
    fresh = home_ticket(kb, request["id"])
    assert fresh["binding"] == before["binding"]
    for patch in ({"scope": "general"}, {"id": "2" * 36}, {"binding": None}, {"binding": "0" * 64}):
        assert kb.post(P + "/home", headers=headers, json={**start, **fresh, **patch}).json() == refused
    monkeypatch.setattr(library, "verify_candidate", lambda *args, **kw: None)
    body = {"case": "7", "session": rebound["session"], "seq": 1}
    assert kb.post(P + "/rollback", json=body).json()["seq"] == 2
    assert kb.post(P + "/restore", json={**body, "seq": 2}).json()["seq"] == 3
    assert kb.post(P + "/home", headers=headers, json={**start, **fresh}).json() == refused
    assert not kb.service.task["busy"]


@pytest.mark.parametrize("scope", ["case", "general"])
def test_panel_worksheet_locator_survives_restart_only_with_verified_case_and_source(kb, monkeypatch, scope):
    from io import BytesIO
    from openpyxl import Workbook
    from knowledge_fixtures import document

    window, first = opened(kb)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "合成"
    sheet["A1"], sheet["D1"], sheet["A4"], sheet["D4"] = "编号", "说明", "🚀AA-100-X", "AA-100 金额100元。"
    data = BytesIO()
    workbook.save(data)
    head = "edition-" + "b" * 12
    # The other scope has the same edition number, doc id and bytes.
    for root in (paths.general_root(), paths.case_root("7")):
        folder = root / head
        folder.mkdir()
        doc = document(folder, 1, "SYN.xlsx", data.getvalue())
        engine.write(folder / "view.json", {"documents": [doc], "pages": [], "graph": {"nodes": [], "edges": []}})
        engine.write(folder / "binding.json", {"kb": "syn", "mcp": "/mcp/syn", "bearer": "syn"})
        library.activate(root, library.state(root), head)
    panel_worker(kb, monkeypatch, "worksheet")
    ticket = home_ticket(kb, "c" * 36, scope)
    headers = {"x-ftkb-owner": "desktop-main"}
    start = {**ticket, "op": "start", "model": "9b", "skipped": 0, "question": "AA-100 金额？"}
    assert kb.post(P + "/home", headers=headers, json=start).json() == {"busy": True}
    status = {**ticket, "op": "status"}
    for _ in range(200):
        result = kb.post(P + "/home", headers=headers, json=status).json()
        if not result.get("busy"):
            break
        time.sleep(.05)
    assert result["text"] == "AA-100 金额100元。"
    ref, = result["references"]
    assert result["scope"] == scope and result["binding"] == ticket["binding"]
    offset = len("A4　🚀AA-100-X | D4　")
    assert ref["position"] == [1, offset, offset + 6]
    locator = ref["locator"]
    assert locator.startswith(f"{scope}-v1-r0-b1-{offset}-{offset + 6}-")
    assert all(s not in locator for s in (ticket["binding"], first["session"], "AA-100", "SYN", doc["sha256"]))
    kb.service.close()
    reopened = KnowledgeService(kb.service.engine, Models(), kb.service.case_lookup)
    try:
        app = FastAPI()
        routes.mount_entry(app)
        routes.attach(app, reopened)
        app.state.knowledge = reopened
        client = TestClient(app)
        window = open_page(client)
        base = {"case": "7", "window": window, "generation": 1}
        background = client.post(P + "/bind", json={**base, "request": 1, "background": True}).json()
        assert background["allowed"] and "session" not in background
        refused = {"text": "查证请求已经失效。"}
        for old in (start, status, {**ticket, "op": "cancel"}):
            assert client.post(P + "/home", headers=headers, json=old).json() == refused
        click = {**base, "page_binding": background["page_binding"], "request": 2, "scope": scope, "citation": locator}
        other = "case" if scope == "general" else "general"
        for patch in ({"scope": other, "citation": locator.replace(scope, other)},
                      {"citation": locator.split("-b")[0]}, {"citation": locator.replace("-b1-", "-b0-")},
                      {"citation": locator.replace("-r0-", "-r1-")}, {"generation": 2}, {"page_binding": first["page_binding"]}):
            assert client.post(P + "/bind", json={**click, **patch}).status_code == 409
        result = client.post(P + "/bind", json=click)
        assert result.status_code == 200, result.text
        bound = result.json()
        assert (bound["source"], bound["sourceBlock"], bound["sourceTerm"]) == (doc["id"], 1, "AA-100")
        source = dict(case="7", seq=1, id=doc["id"], scope=scope, session=bound["session"],
                      page_binding=bound["page_binding"], citation=locator)
        readback = client.post(P + "/source", json=source).json()
        assert readback["position"] == [1, offset, offset + 6]
        assert readback["blocks"][1]["cells"][1] == {"coordinate": "D4", "value": "AA-100 金额100元。"}
        for patch in ({"session": first["session"]}, {"page_binding": background["page_binding"]},
                      {"scope": other}, {"id": "unknown"},
                      {"citation": locator + "a"}, {"seq": True}, {"page_binding": None}):
            assert client.post(P + "/source", json={**source, **patch}).status_code == 409
        original = reopened.root / head / "originals" / doc["sha256"]
        original.write_bytes(b"changed")
        assert client.post(P + "/source", json=source).status_code == 409
        original.write_bytes(data.getvalue())
        monkeypatch.setattr(library, "verify_candidate", lambda *args, **kw: None)
        assert client.post(P + "/rollback", json=source).json()["seq"] == 2
        assert client.post(P + "/restore", json={**source, "seq": 2}).json()["seq"] == 3
        assert client.post(P + "/source", json={**source, "seq": 3}).status_code == 409
        assert client.post(P + "/bind", json={**click, "page_binding": bound["page_binding"], "request": 3}).status_code == 409
    finally:
        reopened.close()


def test_saved_document_link_needs_a_new_click_and_cannot_move_to_another_case(kb, monkeypatch):
    from knowledge_fixtures import document

    window, original = opened(kb)
    root, head = paths.general_root(), "edition-000000000001"
    folder = root / head
    folder.mkdir()
    doc = document(folder, 1, "SYN.txt", b"SYN answer from the source")
    engine.write(folder / "view.json", {"documents": [doc], "pages": [], "graph": {"nodes": [], "edges": []}})
    engine.write(folder / "binding.json", {"kb": "syn", "mcp": "/mcp/syn", "bearer": "syn"})
    library.activate(root, library.state(root), head)
    panel_worker(kb, monkeypatch, "ok")
    ticket = home_ticket(kb, "d" * 36, "general")
    headers = {"x-ftkb-owner": "desktop-main"}
    assert kb.post(P + "/home", headers=headers, json={**ticket, "op": "start", "model": "9b",
                   "question": "SYN question", "skipped": 0}).json() == {"busy": True}
    wait(kb, original, lambda s: not s["busy"])
    status = {**ticket, "op": "status"}
    answer = kb.post(P + "/home", headers=headers, json=status).json()
    ref, = answer["references"]
    assert "position" not in ref
    click = {"window": window, "case": "7", "generation": 0, "request": 2, "scope": "general",
             "page_binding": original["page_binding"], "citation": ref["locator"]}

    # The second case has access to exactly the same general document.
    other_window, other = opened(kb, "8")
    assert kb.post(P + "/bind", json={**click, "case": "8", "window": other_window,
                   "page_binding": other["page_binding"]}).status_code == 409
    # A replay cannot take the library back. Even with a fresh request number,
    # the old click must fail until it carries the new page binding.
    assert bind(kb, window, "7").status_code == 409
    rebound = bind(kb, window, "7", request=2).json()
    assert rebound["allowed"] and rebound["page_binding"] != original["page_binding"]
    assert kb.post(P + "/bind", json=click).status_code == 409
    click["request"] = 3
    assert kb.post(P + "/bind", json=click).status_code == 409
    # The answer is still this conversation's; opening its link takes the page's own binding.
    assert kb.post(P + "/home", headers=headers, json=status).json() == answer
    follow = kb.post(P + "/bind", json={**click, "page_binding": rebound["page_binding"]}).json()
    assert follow["source"] == doc["id"] and "sourceBlock" not in follow

    del kb.cases["7"]
    assert kb.service.case_deleted("7") == 1
    kb.cases["7"] = "2026-12-20T11:00:00"
    recreated = bind(kb, window, "7", generation=1, request=4).json()
    assert kb.post(P + "/bind", json={**click, "generation": 1, "request": 5,
                   "page_binding": recreated["page_binding"]}).status_code == 409
    assert not kb.post(P + "/home", headers=headers, json={**ticket, "op": "catalog"}).json()["enabled"]


def left_out_import(kb, monkeypatch, bound, ending="failed", linger=0):
    """Start an import of one synthetic file that ends without it."""
    left = [{"name": "合成甲.txt", "code": "engine", "kind": "ApiFailure", "answer": {"http": 409, "code": "duplicate_file"}}]
    monkeypatch.setattr(service_module.library, "activate", lambda *_: None)

    def spawn(payload):
        last = ({"event": "failed", "code": "engine", "reason": "ApiFailure", "stage": "ready", "rejected": left}
                if ending == "failed" else {"event": "candidate_done", "head": "edition-" + payload["operation"][:12],
                                            "counts": {}, "mode": "index", "rejected": left})
        script = f"import time; print({json.dumps(json.dumps(last))}, flush=True); time.sleep({linger})"
        proc = subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                start_new_session=True)
        proc.stdin.close()
        return proc

    monkeypatch.setattr(service_module, "spawn_worker", spawn)
    ticket = plan(kb, bound).json()["ticket"]
    assert kb.post(P + "/upload", json=upload_body(bound, ticket)).json() == {"started": True}


def ending_of(kb, bound, case="7", **more):
    return kb.post(P + "/status", json={"case": case, "session": bound["session"], "seq": 0, **more}).json().get("ended")


@pytest.mark.parametrize("ending", ["published", "failed"])
@pytest.mark.parametrize("scope", ["case", "general"])
@pytest.mark.parametrize("new_window", [False, True])
def test_what_an_import_left_out_is_kept_until_a_page_has_shown_it(kb, monkeypatch, ending, scope, new_window):
    window, bound = opened(kb, scope=scope)
    left_out_import(kb, monkeypatch, bound, ending)
    settle(kb)
    if scope == "case":
        assert ending_of(kb, bind(kb, window, case="8", request=2).json(), "8") is None
    page = open_page(kb) if new_window else window
    # Opened, and opened again before anything was shown (a refused citation), then while a question runs.
    bind(kb, page, request=3, scope=scope)
    bound = bind(kb, page, request=4, scope=scope).json()
    kb.service.task = {"busy": True, "event": "loading", "home_id": "q", "scope": scope, "session": None}
    seen = ending_of(kb, bound)
    kb.service.task = {"busy": False, "event": None}
    assert {k: seen[k] for k in ("event", "total", "rejected", "reason")} == {
        "event": ending, "total": 1, "rejected": [{"name": "合成甲.txt", "reason": "engine"}],
        "reason": "engine" if ending == "failed" else None}
    assert ending_of(kb, bound, shown="another") == seen
    assert ending_of(kb, bound, shown=seen["id"]) is None and ending_of(kb, bound) is None
    assert "合成甲" not in kb.service.journal.read_text("utf8")


def test_an_import_that_ends_between_opening_and_the_first_poll_is_still_told(kb, monkeypatch):
    window, bound = opened(kb)
    left_out_import(kb, monkeypatch, bound, linger=.5)
    bound = bind(kb, window, request=2).json()
    settle(kb)
    assert ending_of(kb, bound)["event"] == "failed"


def test_a_deleted_case_leaves_no_ending_to_a_new_one(kb, monkeypatch):
    _, bound = opened(kb)
    left_out_import(kb, monkeypatch, bound, linger=.5)
    task = kb.service.task
    while task["event"] != "failed":
        time.sleep(.01)
    kb.service.case_deleted("7")
    while task["busy"]:
        time.sleep(.01)
    assert kb.service.ended == {}
