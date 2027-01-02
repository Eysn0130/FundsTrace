"""The knowledge engine runs offline: environment and the REST route allowlist."""
import os

import pytest

from app.services.knowledge import engine


def test_engine_environment_is_offline(tmp_path):
    folder = tmp_path / "engine"
    store = engine.WeKnora(tmp_path / "edition", folder)
    env = store.environment({"aes": "a" * 32})
    assert env["JIEBA_DICT_DIR"] == str(folder / "dict")
    assert env["OLLAMA_BASE_URL"] == "http://127.0.0.1:9"
    assert env["OTEL_SDK_DISABLED"] == "true"
    assert env["WEKNORA_LLM_CHAT_TIMEOUT_SECONDS"] == env["WEKNORA_LLM_STREAM_TIMEOUT_SECONDS"] == "21600"
    assert env["NO_PROXY"] == "127.0.0.1,localhost"
    assert env["HTTP_PROXY"] == env["HTTPS_PROXY"] == "http://127.0.0.1:1"
    assert env["SSRF_WHITELIST"] == "127.0.0.1" and env["SERVER_HOST"] == "127.0.0.1"
    assert env["SERVER_PORT"] == str(store.p)
    assert env["DUCKDB_SKIP_EXTENSION_LOAD"] == "1" and env["DOCREADER_ADDR"] == ""
    assert env["DISABLE_REGISTRATION"] == "true"
    assert store.environment({"aes": "a" * 32}, register=True)["DISABLE_REGISTRATION"] == "false"
    assert env["HOME"] == str(tmp_path / "edition" / "profile")
    # Nothing from the caller's environment leaks in apart from the Windows system variables.
    assert set(env) - {"SystemRoot", "WINDIR", "ComSpec", "PATHEXT"} <= {
        "PATH", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TMP", "TEMP", "NO_PROXY", "JIEBA_DICT_DIR",
        "SERVER_HOST", "SERVER_PORT", "GIN_MODE", "LOG_LEVEL", "DB_DRIVER", "DB_PATH", "RETRIEVE_DRIVER",
        "STORAGE_TYPE", "LOCAL_STORAGE_BASE_DIR", "STREAM_MANAGER_TYPE", "NEO4J_ENABLE", "ENABLE_GRAPH_RAG",
        "DUCKDB_SKIP_EXTENSION_LOAD", "WEKNORA_SANDBOX_MODE", "CONCURRENCY_POOL_SIZE", "DISABLE_REGISTRATION",
        "SYSTEM_AES_KEY", "JWT_SECRET", "SSRF_WHITELIST", "DOCREADER_ADDR", "OLLAMA_BASE_URL", "OTEL_SDK_DISABLED",
        "WEKNORA_LLM_CHAT_TIMEOUT_SECONDS", "WEKNORA_LLM_STREAM_TIMEOUT_SECONDS", *engine.BLACKHOLE}
    assert "11434" not in "".join(env.values())


@pytest.mark.parametrize("path", [
    "/web-search-providers", "/tenants/kv/web-search-config", "/im-channels", "/agents", "/sessions",
    "/models/abc", "/knowledge-bases/kb/knowledge/url", "/knowledge-bases/kb/copy", "/initialization/config",
    "/knowledgebase/kb/wiki/settings", "/knowledgebase/kb/wiki/pages/../../../web-search-providers",
    "/knowledgebase/kb/wiki/pages/%2e%2e/x", "/knowledge/a/b", "/mcp-endpoints/1", "/auth/refresh",
    "/health", "", "models",
])
def test_engine_api_refuses_routes_outside_the_allowlist(tmp_path, path):
    store = engine.WeKnora(tmp_path, tmp_path)
    with pytest.raises(ValueError, match="not allowed"):
        store.api(path, {})


@pytest.mark.parametrize("path", [
    "/auth/login", "/models", "/knowledge-bases", "/knowledge-bases/kb", "/knowledge-bases/kb/knowledge/file",
    "/mcp-endpoints", "/knowledge/doc", "/knowledge/doc/reparse", "/knowledge/doc/download",
    "/chunks/doc?page=1&page_size=100", "/knowledgebase/kb/wiki/pages?page=1&page_size=100",
    "/knowledgebase/kb/wiki/pages/synthesis/ft-0a", "/knowledgebase/kb/wiki/graph?mode=overview&limit=500",
    "/knowledgebase/kb/wiki/rebuild-links", "/knowledgebase/kb/wiki/revisions/guide?version=2",
    "/knowledgebase/kb/wiki/revert",
])
def test_engine_api_allows_the_routes_in_use(tmp_path, path):
    store = engine.WeKnora(tmp_path, tmp_path)
    with pytest.raises(OSError):  # passes the allowlist; nothing listens on the reserved port
        store.api(path)


@pytest.mark.skipif(os.name == "nt", reason="POSIX signal path")
def test_stop_terminates_a_child_without_a_console(tmp_path):
    import subprocess
    import sys
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    engine.stop(proc)
    assert proc.poll() is not None


def test_every_knowledge_process_gets_the_closed_proxy(tmp_path):
    # The question's Harness and the engine both start from clean_env; the worker adds BLACKHOLE to its environment.
    env = engine.clean_env(tmp_path)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        assert env[name] == "http://127.0.0.1:1"
    assert env["NO_PROXY"] == env["no_proxy"] == "127.0.0.1,localhost" and env["NODE_USE_ENV_PROXY"] == "1"


def _dictionaries(folder, text="词典"):
    (folder / "dict").mkdir(parents=True)
    for index, name in enumerate(engine.JIEBA_FILES):
        (folder / "dict" / name).write_text(f"{text} {index}\n", encoding="utf8")


def test_dictionaries_under_a_chinese_folder_are_named_by_an_ascii_relative_path(tmp_path):
    # The tokenizer opens its dictionaries with narrow names that Windows reads in the system code page.
    folder = tmp_path / "软件 测试" / "engine"
    _dictionaries(folder)
    library = tmp_path / "数据" / "general"
    first, second = library / "edition-a", library / "edition-b"
    first.mkdir(parents=True)
    second.mkdir()
    value = engine.WeKnora(first, folder).environment({"aes": "a" * 32})["JIEBA_DICT_DIR"]
    assert value.isascii() and not os.path.isabs(value)
    copy = (first / value).resolve()
    assert copy.parent == library.resolve()
    assert all((copy / name).read_bytes() == (folder / "dict" / name).read_bytes() for name in engine.JIEBA_FILES)
    # Shared by every edition of the library, and nothing left over from staging it.
    assert engine.jieba_dict(folder, second) == value
    assert sorted(p.name for p in library.iterdir()) == sorted(["edition-a", "edition-b", copy.name])
    # Another engine's dictionaries get their own copy rather than reusing a stale one.
    other = tmp_path / "另一 版本" / "engine"
    _dictionaries(other, "新词典")
    fresh = engine.jieba_dict(other, first)
    assert fresh != value and (first / fresh / "idf.utf8").read_text(encoding="utf8") == "新词典 3\n"


def test_an_engine_that_exits_at_start_leaves_its_last_log_lines_on_the_error(tmp_path):
    folder = tmp_path / "engine"
    (folder / "config").mkdir(parents=True)
    (folder / "migrations").mkdir()
    (folder / "config" / "config.yaml").write_text('server:\n  host: "127.0.0.1"\n', encoding="utf8")
    if os.name == "nt":
        pytest.skip("the stand-in engine is a POSIX script")
    script = folder / engine.EXECUTABLE
    script.write_text("#!/bin/sh\necho 'starting'\necho 'open dict failed'\nprintf '%0300d\\n' 0 | tr 0 x\n"
                      "echo \"panic: $(printf '%0300d' 0)\"\nexit 3\n", encoding="utf8")
    script.chmod(0o755)
    edition = tmp_path / "edition"
    edition.mkdir()
    # An earlier start of this edition logged text from a document; it never leaves the log.
    (edition / "server.log").write_text("WARN chunk 合同编号 HT-001 error earlier run\n", encoding="utf8")
    store = engine.WeKnora(edition, folder)
    with pytest.raises(RuntimeError, match="exited 3") as caught:
        store.start({"aes": "a" * 32, "password": "p"})
    # Only this start's lines that name a failure, each cut to 200 characters.
    assert caught.value.engine_log == "open dict failed\n" + ("panic: " + "0" * 300)[:200]


def test_a_library_made_earlier_gets_the_long_wait_and_nothing_else(tmp_path, monkeypatch):
    old = {"id": "emb-1", "name": "embed-m", "type": "Embedding", "source": "remote", "description": "",
           "parameters": {"provider": "openai", "base_url": "http://127.0.0.1:5/v1", "spec": {"compat": {"max_batch_size": 4}}}}
    kept, sent = dict(old), []

    def request(port, path, body=None, key=None, method=None):
        assert path == "/api/v1/models/emb-1"
        if body is not None:
            sent.append((method, body))
            kept.update(body)
        return {"success": True, "data": dict(kept)}

    monkeypatch.setattr(engine, "request", request)
    store = engine.WeKnora(tmp_path, tmp_path)
    store.keep_waiting("")
    assert not sent
    store.keep_waiting("emb-1")
    [(method, body)] = sent
    assert method == "PUT" and body["parameters"] == {**old["parameters"], "spec": {
        "compat": {"max_batch_size": 4, "request_timeout_seconds": engine.EMBEDDING_WAIT}}}
    store.keep_waiting("emb-1")
    assert len(sent) == 1
    # No other model, and nothing below this one, is reachable.
    for path in ("/models/emb-2", "/models/emb-1/credentials"):
        with pytest.raises(ValueError, match="not allowed"):
            store.api(path)

    kept = dict(old)
    monkeypatch.setattr(engine, "request", lambda *args, **kwargs: {"data": dict(old)})
    with pytest.raises(ValueError, match="not kept"):
        store.keep_waiting("emb-1")
