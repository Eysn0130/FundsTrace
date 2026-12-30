"""Desktop session ownership stays required during activation-free startup."""
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import textwrap
import threading
import time
from types import SimpleNamespace
import urllib.error
import urllib.request

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
import pytest

import desktop_backend
from desktop_backend import DesktopBoundary, read_bootstrap, read_reference_review_scope


TOKEN = "a" * 64  # Public fixture, not a deployed runtime session.
HEADER = {"X-FundsTrace-Desktop": TOKEN}


def assert_owned_desktop_csp(response):
    directives = [part.strip().split() for part in response.headers["content-security-policy"].split(";") if part.strip()]
    expected = {
        "default-src": ["'self'"], "script-src": ["'self'"],
        "style-src": ["'self'", "'unsafe-inline'"], "img-src": ["'self'", "data:", "blob:"],
        "font-src": ["'self'", "data:"], "connect-src": ["'self'"],
        "worker-src": ["'self'", "blob:"], "object-src": ["'none'"], "base-uri": ["'none'"],
        "frame-src": ["'self'"], "frame-ancestors": ["'self'"], "form-action": ["'self'"],
    }
    assert len(directives) == len(expected)
    assert {name: sources for name, *sources in directives} == expected


@pytest.mark.parametrize("change", [
    {"protocol": True}, {"protocol": 2}, {"token": "short"}, {"token": "A" * 64},
    {"dataDir": "relative"}, {"synthetic": "false"}, {"unexpected": 1},
])
def test_bootstrap_rejects_invalid_or_ambiguous_settings(tmp_path, change):
    data = {"protocol": 1, "token": TOKEN, "dataDir": str(tmp_path), "synthetic": False}
    data.update(change)
    with pytest.raises(ValueError):
        read_bootstrap(io.StringIO(json.dumps(data) + "\n"))


@pytest.mark.parametrize("change", [
    {"knowledgeEngine": {"path": "relative", "sha256": "0" * 64}},
    {"knowledgeEngine": {"path": "/abs", "sha256": "A" * 64}},
    {"knowledgeEngine": {"path": "/abs", "sha256": "0" * 64, "extra": 1}},
    {"knowledgeNode": "node"},
])
def test_bootstrap_rejects_an_invalid_knowledge_engine(tmp_path, change):
    data = {"protocol": 1, "token": TOKEN, "dataDir": str(tmp_path), "synthetic": False, **change}
    with pytest.raises(ValueError):
        read_bootstrap(io.StringIO(json.dumps(data) + "\n"))


def test_bootstrap_accepts_the_installed_knowledge_engine(tmp_path):
    engine = {"path": str(tmp_path / "knowledge-engine"), "sha256": "0" * 64}
    data = {"protocol": 1, "token": TOKEN, "dataDir": str(tmp_path), "synthetic": False,
            "knowledgeEngine": engine, "knowledgeNode": str(tmp_path / "node")}
    assert read_bootstrap(io.StringIO(json.dumps(data) + "\n"))["knowledgeEngine"] == engine


def test_knowledge_workers_start_without_a_bootstrap(monkeypatch):
    from app.services.knowledge import intake, worker
    ran = []
    monkeypatch.setattr(worker, "main", lambda: ran.append("worker"))
    monkeypatch.setattr(intake, "main", lambda: ran.append("intake"))
    assert desktop_backend.knowledge_child(["--knowledge-worker"]) is True
    assert desktop_backend.knowledge_child(["--knowledge-intake"]) is True
    assert desktop_backend.knowledge_child([]) is False
    assert desktop_backend.knowledge_child(["--knowledge-worker", "x"]) is False
    assert ran == ["worker", "intake"]


def test_the_pdf_reader_starts_without_a_bootstrap(monkeypatch):
    from app import pdf_glyphs
    ran = []
    monkeypatch.setattr(pdf_glyphs, "main", lambda: ran.append("pdf"))
    assert desktop_backend.knowledge_child([pdf_glyphs.ARGUMENT]) is True
    assert desktop_backend.knowledge_child([pdf_glyphs.ARGUMENT, "x"]) is False
    assert ran == ["pdf"]


def test_bootstrap_never_enables_synthetic_in_frozen_distribution(tmp_path, monkeypatch):
    data = {"protocol": 1, "token": TOKEN, "dataDir": str(tmp_path), "synthetic": True}
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(ValueError, match="unavailable"):
        read_bootstrap(io.StringIO(json.dumps(data) + "\n"))
    with pytest.raises(ValueError):
        read_bootstrap(io.StringIO("x" * 4097))


def test_model_trial_bootstrap_requires_an_isolated_source_runtime(tmp_path, monkeypatch):
    data_dir = tmp_path / "funds-trace-model-trial-local" / "data"
    base = {"protocol": 1, "token": TOKEN, "dataDir": str(data_dir), "synthetic": False}

    def parse(**changes):
        return read_bootstrap(io.StringIO(json.dumps({**base, **changes}) + "\n"))

    assert "modelTrial" not in parse()
    assert parse(modelTrial=None)["modelTrial"] is None
    with pytest.raises(ValueError, match="isolated source profile"):
        parse(modelTrial=None, dataDir=str(tmp_path / "production" / "data"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(ValueError, match="isolated source profile"):
        parse(modelTrial=None)


def test_reference_review_scope_requires_private_mac_bootstrap(tmp_path, monkeypatch):
    data_dir = tmp_path / "funds-trace-model-trial-local" / "data"
    path = tmp_path / "scope.json"
    base = {"protocol": 1, "token": TOKEN, "dataDir": str(data_dir), "synthetic": False,
            "referenceReviewScopeFile": str(path)}

    def parse(**changes):
        return read_bootstrap(io.StringIO(json.dumps({**base, **changes}) + "\n"))

    monkeypatch.setattr(desktop_backend, "sys", SimpleNamespace(platform="darwin"))
    assert parse(modelTrial="{}")["referenceReviewScopeFile"] == str(path)
    with pytest.raises(ValueError, match="private Mac model trial"):
        parse()
    with pytest.raises(ValueError, match="private Mac model trial"):
        parse(modelTrial="{}", referenceReviewScopeFile="relative.json")
    monkeypatch.setattr(desktop_backend.sys, "platform", "linux")
    with pytest.raises(ValueError, match="private Mac model trial"):
        parse(modelTrial="{}")


def test_source_image_review_never_reaches_a_distributed_or_non_mac_backend(tmp_path, monkeypatch):
    # 0.2.1 does not ship the image channel. Only a private Mac source trial may name it.
    data_dir = tmp_path / "funds-trace-model-trial-local" / "data"
    path = tmp_path / "cell.json"
    base = {"protocol": 1, "token": TOKEN, "dataDir": str(data_dir), "synthetic": False, "modelTrial": "{}",
            "officialPdfCellReviewFile": str(path)}

    def parse(**changes):
        return read_bootstrap(io.StringIO(json.dumps({**base, **changes}) + "\n"))

    monkeypatch.setattr(desktop_backend, "sys", SimpleNamespace(platform="darwin"))
    assert parse()["officialPdfCellReviewFile"] == str(path)
    with pytest.raises(ValueError, match="private Mac model trial"):
        parse(modelTrial=None)
    with pytest.raises(ValueError, match="private Mac model trial"):
        parse(synthetic=True)
    monkeypatch.setattr(desktop_backend, "sys", SimpleNamespace(platform="darwin", frozen=True))
    with pytest.raises(ValueError, match="isolated source profile"):
        parse()
    monkeypatch.setattr(desktop_backend, "sys", SimpleNamespace(platform="win32"))
    with pytest.raises(ValueError, match="private Mac model trial"):
        parse()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS file ACL")
def test_reference_review_scope_requires_owner_only_access_on_the_open_file(tmp_path):
    path = tmp_path / "scope.json"
    scope = {"case_id": 1, "source_sha256": "a" * 64, "member_path": "worksheets/0001", "rows": [2, 3, 4]}
    path.write_text(json.dumps(scope), encoding="utf-8")
    path.chmod(0o600)
    assert read_reference_review_scope(path) == scope
    subprocess.run(["/bin/chmod", "+a", "everyone allow read,write", str(path)], check=True, capture_output=True)
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError, match="extended ACL"):
        read_reference_review_scope(path)
    subprocess.run(["/bin/chmod", "-N", str(path)], check=True, capture_output=True)
    assert read_reference_review_scope(path) == scope
    path.chmod(0o644)
    with pytest.raises(ValueError, match="private regular file"):
        read_reference_review_scope(path)
    link = tmp_path / "scope-link.json"
    link.symlink_to(path)
    with pytest.raises(OSError):
        read_reference_review_scope(link)


def test_desktop_front_door_rejects_missing_duplicate_cross_origin_and_wrong_host():
    app = FastAPI()

    @app.get("/private")
    def private():
        return {"reached": True}

    with TestClient(DesktopBoundary(app, TOKEN, 14321), base_url="http://127.0.0.1:14321") as client:
        for headers in [{}, {"X-FundsTrace-Desktop": "b" * 64}, {**HEADER, "Origin": "http://attacker.invalid"},
                        {**HEADER, "Origin": "null"}, {**HEADER, "Host": "localhost:14321"},
                        {**HEADER, "Sec-Fetch-Site": "cross-site"},
                        [("X-FundsTrace-Desktop", TOKEN), ("X-FundsTrace-Desktop", TOKEN)]]:
            response = client.get("/private", headers=headers)
            assert response.status_code == 403
            assert TOKEN not in response.text
        response = client.get("/private", headers={**HEADER, "Origin": "http://127.0.0.1:14321"})
        assert response.json() == {"reached": True}
        assert response.headers["cache-control"] == "no-store"
        assert_owned_desktop_csp(response)
        assert client.get("/__desktop/health", headers=HEADER).json() == {
            "protocol": 1, "service": "FundsTrace", "ready": True}
        # The panel's default model is Main's alone: same front door, and without models it says why.
        assert client.get("/__desktop/agent-model", headers={}).status_code == 403
        for fetch in ({"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Mode": "cors"}, {"Sec-Fetch-Dest": "empty"}):
            page = client.get("/__desktop/agent-model", headers={**HEADER, **fetch})
            assert page.status_code == 403 and "apiKey" not in page.text
        assert client.get("/__desktop/agent-model", headers=HEADER).json() == {
            "available": False, "reason": "runtime_absent"}


@pytest.mark.parametrize("path", ["/", "/workspace/?embedded=1&surface=cases&case_id=2", "/analysis?embedded=1&case_id=2"])
def test_normal_desktop_documents_allow_only_owned_same_origin_embedding(path):
    app = FastAPI()

    def page():
        return HTMLResponse("<!doctype html><title>Synthetic owned workspace</title>",
                            headers={"Content-Security-Policy": "default-src *; frame-src *; frame-ancestors *"})

    for route in ("/", "/workspace/", "/analysis"):
        app.add_api_route(route, page)

    with TestClient(DesktopBoundary(app, TOKEN, 14321), base_url="http://127.0.0.1:14321") as client:
        response = client.get(path, headers={**HEADER, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "iframe"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert_owned_desktop_csp(response)
        assert response.headers["cache-control"] == "no-store"
        for headers in ({"Sec-Fetch-Dest": "iframe"},
                        {**HEADER, "Origin": "http://attacker.invalid", "Sec-Fetch-Dest": "iframe"},
                        {**HEADER, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "iframe"}):
            rejected = client.get(path, headers=headers)
            assert rejected.status_code == 403
            assert TOKEN not in rejected.text


def test_activation_free_desktop_still_requires_owned_session(database, tmp_path, monkeypatch):
    from app.main import app
    monkeypatch.delenv("FUNDS_TRACE_LICENSE_SECRET", raising=False)
    monkeypatch.setenv("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", str(tmp_path / "absent.pem"))
    with TestClient(DesktopBoundary(app, TOKEN, 14321), base_url="http://127.0.0.1:14321") as client:
        assert client.get("/__desktop/health", headers=HEADER).status_code == 200
        for path in ("/", "/analysis", "/api/cases", "/api/v1/cases"):
            assert client.get(path, headers=HEADER, follow_redirects=False).status_code == 200
            assert client.get(path, headers={}).status_code == 403
            assert client.get(path, headers={"X-FundsTrace-Desktop": "b" * 64}).status_code == 403
        info = client.get("/api/license/info", headers=HEADER).json()
        assert info["activation_required"] is False and info["activated"] is False
        assert "无需激活" in client.get("/license", headers=HEADER).text
        script = client.get("/static/license.js", headers=HEADER, follow_redirects=False)
        assert script.status_code == 200
        assert "javascript" in script.headers["content-type"]
        assert "location.replace('/')" in script.text


@pytest.mark.parametrize("synthetic", [False, True])
def test_owned_process_reports_real_listener_and_exits_on_parent_eof(tmp_path, synthetic):
    root = Path(__file__).resolve().parents[1]
    data = tmp_path / "中文 空格 数据"
    working = tmp_path / "中文 工作目录"
    working.mkdir()
    ignored = tmp_path / "must-not-be-used"
    env = dict(os.environ, FUND_DATA_DIR=str(ignored), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHONIOENCODING="cp1252")  # Frozen Windows pipes need an explicit UTF-8 protocol.
    env.pop("FUNDS_TRACE_LICENSE_SECRET", None)
    env["FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE"] = str(tmp_path / "absent-public-key.pem")
    child = subprocess.Popen([sys.executable, str(root / "desktop_backend.py")], cwd=working,
                             env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8")
    ready_queue = queue.Queue()

    def lines():
        # A slow start reports {"protocol":1,"starting":true} before the one readiness line.
        while (line := child.stdout.readline()) and json.loads(line).get("starting") is True:
            assert json.loads(line) == {"protocol": 1, "starting": True}
        ready_queue.put(line)

    threading.Thread(target=lines, daemon=True).start()
    try:
        child.stdin.write(json.dumps({"protocol": 1, "token": TOKEN, "dataDir": str(data), "synthetic": synthetic}, ensure_ascii=False) + "\n")
        child.stdin.flush()
        line = ready_queue.get(timeout=40)
        ready = json.loads(line)
        assert set(ready) == {"protocol", "port"} and ready["protocol"] == 1
        assert type(ready["port"]) is int and 0 < ready["port"] < 65536
        assert TOKEN not in line
        origin = f"http://127.0.0.1:{ready['port']}"

        def get(path, headers=HEADER):
            return urllib.request.urlopen(urllib.request.Request(origin + path, headers=headers), timeout=10)

        assert json.load(get("/__desktop/health"))["ready"] is True
        # The knowledge base is open (knowledge.ENTRY_OPEN) but this run has no engine: its routes are mounted and
        # refuse a bind no page was issued for, the entry every page loads stays the empty script, and no case
        # library is created.
        bind = urllib.request.Request(origin + "/api/knowledge/bind", data=b"{}", method="POST",
                                      headers={**HEADER, "Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as unbound:
            urllib.request.urlopen(bind, timeout=10)
        assert unbound.value.code == 409
        entry = get("/api/knowledge/rail.js").read().decode()
        assert "FTKB" not in entry and "FundsKnowledge" not in entry
        assert not (data / "knowledge" / "cases").exists()
        for path in ("/", "/analysis", "/api/cases", "/api/v1/cases"):
            assert get(path).status == 200
            for headers in ({}, {"X-FundsTrace-Desktop": "b" * 64}):
                with pytest.raises(urllib.error.HTTPError) as unauthorized:
                    get(path, headers)
                assert unauthorized.value.code == 403
        if synthetic:
            cases = json.load(get("/api/cases"))
            assert {case["name"] for case in cases} >= {"合成演示 · 流水核对", "合成演示 · 同账号隔离对照"}
            graph = json.load(get("/api/graph?case_id=2"))
            assert (len(graph["nodes"]), len(graph["edges"])) == (200, 199)
            assert all(e['cnt'] == 1 and isinstance(e['total'], str) for e in graph['edges'])
            assert any(t["lower"] == "0.00" and t["upper"] == "9999999999999999.99" for e in graph["edges"] for t in e["funds"]["totals"])
        else:
            info = json.load(get("/api/license/info"))
            assert info["activated"] is False and info["activation_required"] is False
            assert info["verification_mode"] == "unconfigured"
            assert "无需激活" in get("/license").read().decode("utf-8")
            assert not data.joinpath("license.dat").exists()
        assert not ignored.exists()
        child.stdin.close()
        child.wait(timeout=15)
        assert child.returncode == 0
        assert data.joinpath("fund.duckdb").is_file()
        with pytest.raises(urllib.error.URLError):
            get("/__desktop/health")
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        child.stdout.close()
        child.stderr.close()


def test_a_slow_start_reports_progress_before_the_single_readiness_line(tmp_path):
    # Preparing an upgraded case library can outlast the host's stall timer.
    root = Path(__file__).resolve().parents[1]
    script = textwrap.dedent("""
        import sys, time
        sys.path.insert(0, sys.argv[1])
        import desktop_backend
        from app import main
        from app.services import imports
        desktop_backend.STARTING_REPORT_SECONDS = 0.2
        recover = imports.recover_interrupted
        def slow():
            time.sleep(1.5)
            return recover()
        main.import_service.recover_interrupted = slow
        desktop_backend.main()
    """)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("FUNDS_TRACE_LICENSE_SECRET", None)
    env["FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE"] = str(tmp_path / "absent-public-key.pem")
    child = subprocess.Popen([sys.executable, "-c", script, str(root)], cwd=tmp_path, env=env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    lines = queue.Queue()
    threading.Thread(target=lambda: [lines.put(line) for line in iter(child.stdout.readline, "")], daemon=True).start()
    try:
        child.stdin.write(json.dumps({"protocol": 1, "token": TOKEN, "dataDir": str(tmp_path / "data"),
                                      "synthetic": False}) + "\n")
        child.stdin.flush()
        seen = []
        while not seen or "port" not in seen[-1]:
            seen.append(json.loads(lines.get(timeout=40)))
        assert len(seen) >= 4
        assert all(value == {"protocol": 1, "starting": True} for value in seen[:-1])
        assert set(seen[-1]) == {"protocol", "port"}
    finally:
        child.stdin.close()
        child.wait(timeout=20)
    assert lines.empty()


def _starting_backend(tmp_path, body, **bootstrap):
    """The desktop service with `body` run before it, its bootstrap sent; (process, queue of its lines)."""
    root = Path(__file__).resolve().parents[1]
    script = textwrap.dedent("""
        import sys, time
        sys.path.insert(0, sys.argv[1])
        import desktop_backend
        desktop_backend.STARTING_REPORT_SECONDS = 0.2
    """) + textwrap.dedent(body) + "\ndesktop_backend.main()\n"
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("FUNDS_TRACE_LICENSE_SECRET", None)
    env["FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE"] = str(tmp_path / "absent-public-key.pem")
    child = subprocess.Popen([sys.executable, "-c", script, str(root)], cwd=tmp_path, env=env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    lines = queue.Queue()

    def read():
        for line in iter(child.stdout.readline, ""):
            lines.put((time.monotonic(), json.loads(line)))
        lines.put((time.monotonic(), None))
    threading.Thread(target=read, daemon=True).start()
    child.stdin.write(json.dumps({"protocol": 1, "token": TOKEN, "dataDir": str(tmp_path / "data"),
                                  "synthetic": False, **bootstrap}) + "\n")
    child.stdin.flush()
    return child, lines


@pytest.mark.parametrize("opened_early", [False, True])
def test_opening_the_case_library_slowly_never_silences_the_start(tmp_path, opened_early):
    # After an update the first opening recomputes the library, minutes on a large one, and the host gives up after
    # 65 seconds without a report. With the knowledge base of a case on disk, and with any step opening the library
    # before the server is built, the reports go on through the whole opening (here 3 s, reports every 0.2 s).
    engine = tmp_path / "engine"
    engine.mkdir()
    kept, gone = (tmp_path / "data" / "knowledge" / "cases" / key for key in ("1", "77"))
    for root in (kept, gone):
        root.mkdir(parents=True)
    gone.joinpath("case.json").write_text(json.dumps({"case_id": "77", "created_at": "2026-01-01T00:00:00"}), "utf8")
    child, lines = _starting_backend(tmp_path, f"""
        real = desktop_backend.read_bootstrap
        def patched(stream):
            value = real(stream)
            import os
            os.environ["FUND_DATA_DIR"] = value["dataDir"]
            from app import db
            connect = db._connect
            def slow(path):
                print("opening", file=open("opening", "w"), flush=True)
                time.sleep(3)
                return connect(path)
            db._connect = slow
            if {opened_early}:
                from app.services import imports
                expect = imports.expect_first_screen
                def early():
                    db.q("select 1")
                    expect()
                imports.expect_first_screen = early
            return value
        desktop_backend.read_bootstrap = patched
    """, knowledgeEngine={"path": str(engine), "sha256": "0" * 64})
    try:
        seen = []
        while not seen or "port" not in seen[-1][1]:
            seen.append(lines.get(timeout=40))
            assert seen[-1][1] is not None, "the backend ended before it was ready"
        assert (tmp_path / "opening").exists()
        assert all(value == {"protocol": 1, "starting": True} for _, value in seen[:-1])
        assert len(seen) >= 8
        times = [when for when, _ in seen]
        assert max(later - earlier for earlier, later in zip(times, times[1:])) < 2.5
        # Settled before readiness: the host empties knowledge/removed right after it.
        assert not gone.exists() and kept.exists()
        assert [root.name[:3] for root in (tmp_path / "data" / "knowledge" / "removed").iterdir()] == ["77-"]
    finally:
        child.stdin.close()
        child.wait(timeout=20)


def test_deleted_knowledge_libraries_leave_before_background_work_can_hold_the_library(tmp_path):
    engine = tmp_path / "engine"
    engine.mkdir()
    gone = tmp_path / "data" / "knowledge" / "cases" / "77"
    gone.mkdir(parents=True)
    gone.joinpath("case.json").write_text(json.dumps({"case_id": "77", "created_at": "2026-01-01T00:00:00"}), "utf8")
    child, lines = _starting_backend(tmp_path, """
        def patched(stream, real=desktop_backend.read_bootstrap):
            value = real(stream)
            import os
            os.environ["FUND_DATA_DIR"] = value["dataDir"]
            from app.services import tracing
            def busy(_end=None):
                from app import db
                with db._lock:
                    open("held", "w").write(str(time.monotonic()))
                    time.sleep(8)
            tracing.refresh_all = busy
            return value
        desktop_backend.read_bootstrap = patched
    """, knowledgeEngine={"path": str(engine), "sha256": "0" * 64})
    try:
        value = {}
        while "port" not in value:
            when, value = lines.get(timeout=40)
            assert value is not None, "the backend ended before it was ready"
        assert not gone.exists()
        held = tmp_path / "held"
        assert not held.exists() or when - float(held.read_text() or when) < 6
    finally:
        child.stdin.close()
        child.wait(timeout=30)


@pytest.mark.parametrize("step", ["opening", "sweeping"])
def test_a_failed_start_ends_the_progress_reports_at_once(tmp_path, step):
    # The reports must not cover a failure: the process ends and the host shows it.
    child, lines = _starting_backend(tmp_path, f"""
        def broken(_stream, real=desktop_backend.read_bootstrap):
            value = real(_stream)
            import os
            os.environ["FUND_DATA_DIR"] = value["dataDir"]
            def refuse(*_):
                time.sleep(1)
                open("refused", "w").write(str(time.monotonic()))
                raise RuntimeError("synthetic: the library cannot be used")
            from app import db
            from app.services import case_database
            if {step!r} == "opening":
                db._connect = refuse
            else:
                case_database.sweep_orphans = refuse
            return value
        desktop_backend.read_bootstrap = broken
    """)
    try:
        assert child.wait(timeout=30) != 0
        ended = time.monotonic()
        assert ended - float((tmp_path / "refused").read_text()) < 6
        seen = []
        while (item := lines.get(timeout=5)[1]) is not None:
            seen.append(item)
        assert seen and all(value == {"protocol": 1, "starting": True} for value in seen)
    finally:
        if child.poll() is None:
            child.kill()
        child.stdin.close()


@pytest.mark.parametrize("entry_open", [False, True])
def test_the_knowledge_base_starts_only_when_its_entry_is_open(tmp_path, entry_open):
    # Installed with its engine. Closed (knowledge.ENTRY_OPEN False): nothing is mounted, hashed or created.
    # Open (this release): the backend attaches the knowledge base with the bootstrap's engine.
    root = Path(__file__).resolve().parents[1]
    engine = tmp_path / "engine"
    engine.mkdir()
    marker = tmp_path / "attached"
    script = textwrap.dedent("""
        import sys
        from pathlib import Path
        sys.path.insert(0, sys.argv[1])
        import desktop_backend
        from app.services import knowledge
        from app.services.knowledge import desktop
        knowledge.ENTRY_OPEN = sys.argv[3] == "open"
        def attach(*_args, **_kwargs):
            Path(sys.argv[2]).write_text("attached")
            raise SystemExit(3)
        desktop.attach = attach
        desktop_backend.main()
    """)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("FUNDS_TRACE_LICENSE_SECRET", None)
    env["FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE"] = str(tmp_path / "absent-public-key.pem")
    child = subprocess.Popen([sys.executable, "-c", script, str(root), str(marker),
                              "open" if entry_open else "closed"], cwd=tmp_path, env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             encoding="utf-8")
    lines = queue.Queue()
    threading.Thread(target=lambda: [lines.put(line) for line in iter(child.stdout.readline, "")], daemon=True).start()
    data = tmp_path / "data"
    try:
        child.stdin.write(json.dumps({"protocol": 1, "token": TOKEN, "dataDir": str(data), "synthetic": False,
                                      "knowledgeEngine": {"path": str(engine), "sha256": "0" * 64}}) + "\n")
        child.stdin.flush()
        if entry_open:
            assert child.wait(timeout=40) == 3 and marker.read_text() == "attached"
            return
        seen = []
        while not seen or "port" not in seen[-1]:
            seen.append(json.loads(lines.get(timeout=40)))
        # Ready, with no knowledge routes mounted and no knowledge folder in the data directory.
        assert not marker.exists()
        assert not (data / "knowledge").exists()
    finally:
        child.stdin.close()
        child.wait(timeout=20)
    assert child.returncode == 0 and not marker.exists() and not (data / "knowledge").exists()


@pytest.mark.parametrize("before_server", [False, True])
def test_a_closed_bootstrap_channel_stops_a_starting_backend(tmp_path, before_server):
    # If the host dies during a slow start, the backend must not serve on as
    # an orphan that keeps the case database locked.
    root = Path(__file__).resolve().parents[1]
    script = textwrap.dedent("""
        import sys, time
        sys.path.insert(0, sys.argv[1])
        import desktop_backend
        from app import main
        from app.services import imports
        desktop_backend.STARTING_REPORT_SECONDS = 0.2
        recover = imports.recover_interrupted
        def slow():
            time.sleep(1.5)
            return recover()
        if sys.argv[2] == "True":  # the host is gone before there is a server to stop
            imports.expect_first_screen = lambda: time.sleep(3)
        else:
            main.import_service.recover_interrupted = slow
        desktop_backend.main()
    """)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("FUNDS_TRACE_LICENSE_SECRET", None)
    env["FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE"] = str(tmp_path / "absent-public-key.pem")
    child = subprocess.Popen([sys.executable, "-c", script, str(root), str(before_server)], cwd=tmp_path, env=env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    try:
        child.stdin.write(json.dumps({"protocol": 1, "token": TOKEN, "dataDir": str(tmp_path / "data"),
                                      "synthetic": False}) + "\n")
        child.stdin.flush()
        assert json.loads(child.stdout.readline()) == {"protocol": 1, "starting": True}
        child.stdout.close()
        assert child.wait(timeout=30) is not None
    finally:
        if child.poll() is None:
            child.kill()
        child.stdin.close()


def _model_runtime_value(tmp_path):
    weight = {"path": str(tmp_path / "w.gguf"), "bytes": 3, "sha256": "0" * 64}
    return {"server": str(tmp_path / "llama-server"), "lowMemory": False,
            "weights": {role: dict(weight) for role in ("d1-2b", "d3-nano", "qwen35-9b")}}


def test_model_runtime_bootstrap_shape(tmp_path):
    base = {"protocol": 1, "token": TOKEN, "dataDir": str(tmp_path), "synthetic": False}
    good = _model_runtime_value(tmp_path)
    reviewed = dict(good, review={"archive": str(tmp_path / "review-runtime.tar"), "unpackRoot": str(tmp_path / "r"),
                                  "node": str(tmp_path / "node")})
    embedded = dict(good, weights=dict(good["weights"], **{"qwen3-embedding-06b": dict(good["weights"]["d1-2b"])}))
    for value in (good, reviewed, dict(good, lowMemory=True), embedded):
        assert read_bootstrap(io.StringIO(json.dumps(dict(base, modelRuntime=value)) + "\n"))["modelRuntime"] == value

    def bad(**change):
        return dict(good, **change)

    weights = good["weights"]
    for value in (None, "x", bad(server="relative"), bad(lowMemory=0), bad(extra=1),
                  bad(weights={k: v for k, v in weights.items() if k != "qwen35-9b"}),
                  bad(weights=dict(weights, **{"d3-lite": weights["d3-nano"]})),
                  bad(weights=dict(weights, **{"d1-2b": dict(weights["d1-2b"], bytes=0)})),
                  bad(weights=dict(weights, **{"d1-2b": dict(weights["d1-2b"], bytes=True)})),
                  bad(weights=dict(weights, **{"d1-2b": dict(weights["d1-2b"], sha256="A" * 64)})),
                  bad(weights=dict(weights, **{"d1-2b": dict(weights["d1-2b"], path="w.gguf")})),
                  bad(review={"runtime": str(tmp_path)}), bad(review={"runtime": str(tmp_path), "node": str(tmp_path)}),
                  bad(review=dict(reviewed["review"], unpackRoot="r")),
                  bad(review=dict(reviewed["review"], extra=str(tmp_path)))):
        with pytest.raises(ValueError):
            read_bootstrap(io.StringIO(json.dumps(dict(base, modelRuntime=value)) + "\n"))
    # Never beside the isolated source trial or in synthetic mode.
    with pytest.raises(ValueError):
        read_bootstrap(io.StringIO(json.dumps(dict(base, synthetic=True, modelRuntime=good)) + "\n"))
    trial = tmp_path / "funds-trace-model-trial-x" / "data"
    with pytest.raises(ValueError):
        read_bootstrap(io.StringIO(json.dumps(dict(base, dataDir=str(trial), modelTrial=None,
                                                   modelRuntime=good)) + "\n"))


def test_model_runtime_from_the_installed_host_is_what_the_backend_accepts(monkeypatch):
    """Main's description (host-policy.cjs, backend.cjs) read back by the backend, at and past the line limit."""
    import shutil
    from pathlib import PureWindowsPath

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    script = textwrap.dedent("""
        const { modelRuntimeConfig } = require('./desktop/host-policy.cjs');
        const { bootstrapLine } = require('./desktop/backend.cjs');
        const base = { protocol: 1, token: 'a'.repeat(64), dataDir: 'C:\\\\Users\\\\张 三\\\\AppData\\\\Roaming\\\\FundsTrace\\\\data', synthetic: false };
        const line = length => bootstrapLine(base, modelRuntimeConfig({ resourcesPath: 'C:\\\\Program Files\\\\FundsTrace\\\\resources',
          localModels: { directory: 'C:\\\\' + '模'.repeat(length), totalMemory: 16 * 1024 ** 3 } }));
        let length = 1;
        while (JSON.parse(line(length + 1)).modelRuntime) length += 1;
        const at = directory => bootstrapLine(base, modelRuntimeConfig({ resourcesPath: 'C:\\\\Program Files\\\\FundsTrace\\\\resources',
          localModels: { directory, totalMemory: 16 * 1024 ** 3 } }));
        const roots = ['\\\\\\\\srv\\\\share\\\\模型', '\\\\模型', 'C:模型', 'models'].map(at);
        process.stdout.write(JSON.stringify([line(8), line(length), line(length + 1), ...roots]));
    """)
    lines = json.loads(subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parents[1], check=True,
                                      capture_output=True, encoding="utf-8").stdout)
    # Windows paths, read as the installed (Windows) backend reads them.
    monkeypatch.setattr(desktop_backend, "Path", PureWindowsPath)
    short, longest, past, unc, rootless, drive_relative, relative = (read_bootstrap(io.StringIO(line + "\n")) for line in lines)
    assert short["modelRuntime"]["server"] == r"C:\Program Files\FundsTrace\resources\llama\funds-trace-llama-server.exe"
    assert set(short["modelRuntime"]["weights"]) == {*desktop_backend._MODEL_ROLES, desktop_backend._EMBED_ROLE}
    assert len(lines[1] + "\n") <= 4096 and len(lines[1] + "\n") > 4096 - 3 and "modelRuntime" in longest
    assert "modelRuntime" not in past
    # Main offers exactly the roots the backend accepts: drive or UNC, never rooted-without-drive or relative.
    assert unc["modelRuntime"]["weights"]["d1-2b"]["path"].startswith("\\\\srv\\share\\模型\\")
    assert all("modelRuntime" not in value for value in (rootless, drive_relative, relative))


def test_model_runtime_backend_keeps_trial_closed_and_ends_models_on_parent_eof(tmp_path):
    (tmp_path / "lab").mkdir()
    # A stub model is leased inside the backend; closing the bootstrap channel
    # must end it within the host's wait, and the trial routes stay closed.
    sys.path.insert(0, str(Path(__file__).parent))
    from test_model_runtime import STUB_PYTHON, Lab, _gone
    sys.path.pop(0)
    lab = Lab(tmp_path / "lab")
    root = Path(__file__).resolve().parents[1]
    script = textwrap.dedent("""
        import sys, threading, time
        sys.path.insert(0, sys.argv[1])
        import desktop_backend
        from app.services import model_runtime as mr
        build = mr.ModelRuntime
        def lease(runtime):
            with runtime.lease(("d1-2b",)):
                print("model", runtime._processes["d1-2b"].popen.pid, file=sys.stderr, flush=True)
                time.sleep(120)
        def from_bootstrap(config):
            runtime = build(config, owner_check=lambda port, pid: True, launcher=(sys.argv[2],))
            threading.Thread(target=lease, args=(runtime,), daemon=True).start()
            return runtime
        mr.from_bootstrap = from_bootstrap
        desktop_backend.main()
    """)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("FUNDS_TRACE_LICENSE_SECRET", None)
    env["FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE"] = str(tmp_path / "absent-public-key.pem")
    child = subprocess.Popen([sys.executable, "-c", script, str(root), STUB_PYTHON], cwd=tmp_path, env=env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        child.stdin.write(json.dumps({"protocol": 1, "token": TOKEN, "dataDir": str(tmp_path / "data"),
                                      "synthetic": False, "modelRuntime": lab.config()}) + "\n")
        child.stdin.flush()
        while "port" not in (ready := json.loads(child.stdout.readline())):
            pass
        model = None
        while model is None:
            line = child.stderr.readline()
            assert line, "backend ended before the model started"
            if line.startswith("model "):
                model = int(line.split()[1])
        origin = f"http://127.0.0.1:{ready['port']}"
        request = urllib.request.Request(origin + "/api/v1/cases/1/imports/0123456789ab/review/signed-amounts?member_path=a", headers=HEADER)
        with pytest.raises(urllib.error.HTTPError) as closed:
            urllib.request.urlopen(request, timeout=10)
        assert closed.value.code == 404 and b"model_trial_disabled" in closed.value.read()
        started = time.monotonic()
        child.stdin.close()
        child.wait(timeout=12)
        assert time.monotonic() - started < 12
        assert _gone(model, 5)
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        child.stdout.close()
        child.stderr.close()


def test_only_owned_encoder_worker_may_compile_webassembly():
    api = FastAPI()

    @api.get('/static/{name}')
    def resource(name):
        return HTMLResponse('ok')

    with TestClient(DesktopBoundary(api, TOKEN, 14321), base_url="http://127.0.0.1:14321") as client:
        route = '/static/transfer-worker.js'
        headers = {**HEADER, 'Sec-Fetch-Dest': 'worker'}
        allowed = client.get(route, headers=headers)
        assert allowed.status_code == 200
        policy = allowed.headers['content-security-policy']
        assert policy == desktop_backend.CSP.replace("script-src 'self';", "script-src 'self' 'wasm-unsafe-eval';")
        assert "'unsafe-eval'" not in policy
        for path, other in [(route, HEADER), (route, {**HEADER, 'Sec-Fetch-Dest': 'document'}),
                            ('/static/app.js', headers), ('/static/transfer-engine.wasm', headers),
                            (route, {'Sec-Fetch-Dest': 'worker'})]:
            assert_owned_desktop_csp(client.get(path, headers=other))
