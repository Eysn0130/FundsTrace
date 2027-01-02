"""Runs the unmodified, reviewed WeKnora engine on loopback only, with no network model or service."""
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import subprocess
import time
from urllib.parse import quote, unquote

LOOP = "127.0.0.1"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EXECUTABLE = "fundstrace-kb.exe" if os.name == "nt" else "fundstrace-kb"
# Every REST route the knowledge base uses. Anything else, such as web search,
# IM channels, cloud parsers or model endpoints elsewhere, is refused before sending.
_ID = r"[^/?#]+"
ROUTES = tuple(re.compile(p) for p in (
    r"/auth/register", r"/auth/login", r"/models", r"/mcp-endpoints",
    r"/knowledge-bases", rf"/knowledge-bases/{_ID}", rf"/knowledge-bases/{_ID}/knowledge/file",
    rf"/knowledge/{_ID}", rf"/knowledge/{_ID}/reparse", rf"/knowledge/{_ID}/download",
    rf"/chunks/{_ID}",
    rf"/knowledgebase/{_ID}/wiki/(?:pages|pages/.+|graph|rebuild-links|revisions/.+|revert)",
))


# The five dictionaries the engine's Chinese tokenizer (gojieba, C++) loads at process start.
JIEBA_FILES = ("jieba.dict.utf8", "hmm_model.utf8", "user.dict.utf8", "idf.utf8", "stop_words.utf8")


def jieba_dict(engine, cwd):
    """The JIEBA_DICT_DIR value for an engine started in `cwd`.

    The tokenizer opens its dictionaries with narrow C++ file names, which Windows reads in the system code
    page: from an installation folder with Chinese characters it cannot open them and the engine exits at
    once. Such a folder gets a content-named copy beside `cwd` (shared by every edition of the library),
    named by a relative path of ASCII characters only; Windows resolves it from the wide working directory."""
    source = Path(engine) / "dict"
    if str(source).isascii():
        return str(source)
    digest = hashlib.sha256()
    for name in JIEBA_FILES:
        data = (source / name).read_bytes()
        digest.update(b"%s\0%d\0" % (name.encode(), len(data)) + data)
    name = ".jieba-" + digest.hexdigest()[:16]
    target = Path(cwd).parent / name
    if not target.is_dir():
        staged = target.with_name(name + ".tmp-" + secrets.token_hex(4))
        staged.mkdir()
        try:
            for file in JIEBA_FILES:
                shutil.copyfile(source / file, staged / file)
            staged.rename(target)
        except OSError:
            shutil.rmtree(staged, ignore_errors=True)
            if not target.is_dir():
                raise
    return os.path.join("..", name)


_FAILURE = re.compile(r"error|fatal|panic|fail|open|exit|denied|refused", re.IGNORECASE)


def failure_lines(log, begun):
    """This start's own log lines that name a failure, each cut to 200 characters, at most 2 KB in all.

    Only lines written after `begun`: earlier starts may have logged document or question text."""
    with log.open("rb") as stream:
        stream.seek(begun)
        text = stream.read(64 * 1024).decode("utf8", "replace")
    kept = [line[:200] for line in text.splitlines() if _FAILURE.search(line)]
    return "\n".join(kept)[-2048:] or None


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, obj):
    tmp = path.with_name(path.name + ".tmp-" + secrets.token_hex(4))
    with tmp.open("x", encoding="utf8") as out:
        json.dump(obj, out, ensure_ascii=False, sort_keys=True, indent=2)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def verify(path, expected):
    if digest(path) != expected:
        raise ValueError("Digest mismatch: " + path.name)


def port():
    with socket.socket() as s:
        s.bind((LOOP, 0))
        return s.getsockname()[1]


# Every knowledge process (the engine, the background worker, the question's Harness) sends anything that is not
# loopback to a closed local port. Node's fetch reads these only with NODE_USE_ENV_PROXY.
BLACKHOLE = {"HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1", "ALL_PROXY": "http://127.0.0.1:1",
             "http_proxy": "http://127.0.0.1:1", "https_proxy": "http://127.0.0.1:1", "all_proxy": "http://127.0.0.1:1",
             "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost", "NODE_USE_ENV_PROXY": "1"}


def clean_env(folder):
    result = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "ComSpec", "PATHEXT") if k in os.environ}
    home = folder / "profile"
    for name in ("Local", "Roaming", "tmp"):
        (home / name).mkdir(parents=True, exist_ok=True)
    system = str(Path(os.environ["SystemRoot"]) / "System32") if os.name == "nt" else os.defpath
    result.update(PATH=system,
                  HOME=str(home), USERPROFILE=str(home), LOCALAPPDATA=str(home / "Local"),
                  APPDATA=str(home / "Roaming"), TMP=str(home / "tmp"), TEMP=str(home / "tmp"), **BLACKHOLE)
    return result


class ApiFailure(RuntimeError):
    def __init__(self, path, code, data):
        self.code = code
        self.body = data
        super().__init__(f"{path.split('?')[0]} HTTP {code}")

    @property
    def answer(self):
        """What the engine answered, as codes only: its message and data can quote a file name or a document."""
        try:
            body = json.loads(self.body)
            name = body.get("code") or (body.get("error") or {}).get("code")
        except (ValueError, TypeError, AttributeError):
            name = None
        return {"http": self.code, "code": str(name) if re.fullmatch(r"[A-Za-z0-9_]{1,40}", str(name or "")) else None}


def request(p, path, body=None, key=None, method=None, mime="application/json", binary=False):
    headers = {"Accept": "application/json", "Accept-Language": "zh-CN"}
    if key:
        headers["Authorization"] = "Bearer " + key
    if body is not None:
        headers["Content-Type"] = mime
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
    with contextlib.closing(http.client.HTTPConnection(LOOP, p, timeout=600)) as conn:
        conn.request(method or ("GET" if body is None else "POST"), path, body, headers)
        resp = conn.getresponse()
        data = resp.read()
        if not 200 <= resp.status < 300:
            raise ApiFailure(path, resp.status, data)
        if binary:
            return data
        return json.loads(data) if data else {}


def wait_ready(proc, p, path="/health", timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{Path(proc.args[0]).name} exited {proc.returncode}")
        try:
            if request(p, path).get("status") == "ok":
                return
        except (OSError, ApiFailure, http.client.HTTPException):
            pass
        time.sleep(.4)
    raise TimeoutError("Health check did not succeed")


def stop(proc):
    if proc is not None and proc.poll() is None:
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
            proc.wait(timeout=20)
        except (subprocess.TimeoutExpired, OSError):
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            raise RuntimeError("Ungraceful shutdown; refusing to publish a snapshot")


def endpoint(store):
    bound = read(store.root / "binding.json")
    if store.kb != bound["kb"] or not bound["mcp"].startswith("/mcp/"):
        raise ValueError("Wrong knowledge library")
    return bound


def mcp(store, tool=None, args=None):
    bound = endpoint(store)
    headers = {"Authorization": "Bearer " + bound["bearer"], "Content-Type": "application/json",
               "Accept": "text/event-stream, application/json", "MCP-Protocol-Version": "2025-03-26"}
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call" if tool else "tools/list",
            "params": {"name": tool, "arguments": args or {}} if tool else {}}
    with contextlib.closing(http.client.HTTPConnection(LOOP, store.p, timeout=180)) as conn:
        conn.request("POST", bound["mcp"], json.dumps(call).encode(), headers)
        reply = conn.getresponse()
        data = reply.read()
        if reply.status != 200:
            raise ApiFailure("MCP", reply.status, data)
        if "text/event-stream" in reply.getheader("Content-Type", ""):
            data = next(x[5:] for x in data.splitlines() if x.startswith(b"data:") and b'"id"' in x)
        body = json.loads(data)
        if "error" in body:
            raise RuntimeError("MCP protocol error " + str(body["error"]["code"]))
        return body["result"]


# How long the engine lets one embedding request take, in seconds. While a conversation or the review has the model,
# the relay holds the request; the engine's own 60 seconds and three repeats would end the import instead.
EMBEDDING_WAIT = 21600


class WeKnora:
    """REST control plane. Keys are unique to this workspace."""
    def __init__(self, root, engine):
        self.engine = Path(engine)
        self.root = root
        self.p = port()
        self.proc = None
        self.token = None
        self.kb = None
        self.embedding = None  # the one model whose own route may be used, see keep_waiting

    def environment(self, keys, *, register=False):
        env = clean_env(self.root)
        env.update(JIEBA_DICT_DIR=jieba_dict(self.engine, self.root),
                   SERVER_HOST=LOOP, SERVER_PORT=str(self.p), GIN_MODE="release", LOG_LEVEL="warn",
                   DB_DRIVER="sqlite", DB_PATH="./data/weknora.db", RETRIEVE_DRIVER="sqlite",
                   STORAGE_TYPE="local", LOCAL_STORAGE_BASE_DIR="./data/files",
                   STREAM_MANAGER_TYPE="memory", NEO4J_ENABLE="false", ENABLE_GRAPH_RAG="false",
                   # Office carriers are already normalized locally, so the engine
                   # needs neither spatial nor excel extensions or their network installer.
                   DUCKDB_SKIP_EXTENSION_LOAD="1",
                   WEKNORA_SANDBOX_MODE="disabled", CONCURRENCY_POOL_SIZE="2",
                   DISABLE_REGISTRATION="false" if register else "true",
                   SYSTEM_AES_KEY=keys["aes"], JWT_SECRET=secrets.token_hex(32),
                   # Port 9 (discard) is never an Ollama service; no local model is reachable by default.
                   SSRF_WHITELIST=LOOP, DOCREADER_ADDR="", OLLAMA_BASE_URL="http://127.0.0.1:9",
                   OTEL_SDK_DISABLED="true",
                   # A CPU-only local model can need hours for one long Wiki batch.
                   WEKNORA_LLM_CHAT_TIMEOUT_SECONDS="21600", WEKNORA_LLM_STREAM_TIMEOUT_SECONDS="21600")
        return env

    def start(self, keys, *, register=False):
        self.root.mkdir(exist_ok=True, parents=True)
        for name in ("config", "migrations"):
            dest = self.root / name
            if not dest.exists():
                shutil.copytree(self.engine / name, dest)
        config = self.root / "config/config.yaml"
        cfg = config.read_text("utf8")
        # One document may wait for the model for hours (EMBEDDING_WAIT).
        local = cfg.replace('host: "0.0.0.0"', 'host: "127.0.0.1"', 1).replace(
            "document_process_timeout: 2h\n", "document_process_timeout: 24h\n", 1)
        if local != cfg:
            config.write_text(local, encoding="utf8")
        if 'host: "127.0.0.1"' not in config.read_text("utf8"):
            raise RuntimeError("Missing local-only server configuration")
        env = self.environment(keys, register=register)
        # The worker's own hidden console, shared: CTRL_BREAK reaches only a process on the sender's console,
        # so CREATE_NO_WINDOW (a console apart) would make every stop ungraceful and fail the task.
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        log = self.root / "server.log"
        with log.open("ab") as f:
            # Where this start's own lines begin: the log is appended to by every start of this edition.
            begun = f.seek(0, os.SEEK_END)
            self.proc = subprocess.Popen([str(self.engine / EXECUTABLE)], cwd=self.root, env=env, stdout=f,
                                         stderr=subprocess.STDOUT, creationflags=flags)
        try:
            wait_ready(self.proc, self.p, timeout=150)
            login = {"email": "acceptance@example.invalid", "password": keys["password"]}
            if register:
                self.api("/auth/register", {"username": "knowledge-lab", **login})
            self.token = self.api("/auth/login", login)["token"]
        except BaseException as error:
            # The engine's own last words, for the local diagnostics only: the edition folder holding its log
            # is removed with a failed task.
            with contextlib.suppress(OSError):
                error.engine_log = failure_lines(log, begun)
            self.close()
            raise

    def close(self):
        self.token = None
        stop(self.proc)
        self.proc = None

    def api(self, path, body=None, method=None, **kwargs):
        route = path.partition("?")[0]
        # A dot segment could be normalized by the engine's router into another route.
        own = bool(self.embedding) and route == "/models/" + self.embedding
        if (not own and not any(pattern.fullmatch(route) for pattern in ROUTES)
                or {".", ".."} & {unquote(part) for part in route.split("/")}):
            raise ValueError("Engine route not allowed: " + route)
        out = request(self.p, "/api/v1" + path, body, self.token, method, **kwargs)
        if not isinstance(out, dict):
            return out
        return out.get("data", out)

    def create(self, gateway, key, model, embedding=None, ctx=8192):
        chat = self.api("/models", {"name": model, "type": "KnowledgeQA", "source": "remote",
            "parameters": {"provider": "openai", "base_url": f"http://{LOOP}:{gateway}/v1",
                           "api_key": key, "context_window": ctx}})
        model_id = chat["id"]
        embed_id = ""
        if embedding:
            emb = self.api("/models", {"name": embedding, "type": "Embedding", "source": "remote",
                "parameters": {"provider": "openai", "base_url": f"http://{LOOP}:{gateway}/v1",
                               "api_key": key, "embedding_parameters": {"dimension": 1024},
                               "spec": {"compat": {"request_timeout_seconds": EMBEDDING_WAIT}}}})
            embed_id = emb["id"]
        knowledge = self.api("/knowledge-bases", {
            "embedding_model_id": embed_id,
            "name": "FundsTrace 知识库", "type": "document", "description": "本机资料",
            "indexing_strategy": {"keyword_enabled": True, "vector_enabled": bool(embedding),
                                  "wiki_enabled": True, "graph_enabled": False},
            "wiki_config": {"auto_generate": True, "synthesis_model_id": model_id,
                            "extraction_granularity": "focused", "ingest_batch_size": 1,
                            "ingest_map_parallel": 1, "ingest_reduce_parallel": 1, "ingest_max_inflight": 1,
                            "max_pages_per_ingest": 4,
                            "extraction_instructions": "提取文中有明确证据且可以独立阅读的核心概念。保留原始编号，区分登记与实际结果。",
                            "content_instructions": "使用简体中文，保留文号、原始数字、限制和待核信息，不推断材料没有记载的事实。"},
            "summary_model_id": model_id, "chunking_config": {"chunk_size": 512, "chunk_overlap": 48},
            "auto_tag_config": {"enabled": False}, "profile_config": {"enabled": False}})
        self.kb = knowledge["id"]
        tools = ["search_knowledge", "read_document", "wiki_search", "wiki_read_page"]
        reader = self.api("/mcp-endpoints", {"name": "FundsTrace local reader", "knowledge_base_ids": [self.kb],
                                            "tools": tools, "enabled": True})
        if reader["knowledge_base_ids"] != [self.kb] or set(reader["tools"]) != set(tools):
            raise ValueError("Unexpected endpoint scope")
        return {"model": model_id, "embedding": embed_id, "kb": self.kb, "mcp": reader["path"],
                "bearer": reader["token"]}

    def keep_waiting(self, embedding):
        """Give the embedding model of a library made by an earlier version the same time to wait for its turn."""
        if not embedding:
            return
        self.embedding = embedding
        path = "/models/" + embedding
        before = self.api(path)
        stored = before["parameters"]
        spec = stored.get("spec") or {}
        compat = spec.get("compat") or {}
        if compat.get("request_timeout_seconds") == EMBEDDING_WAIT:
            return
        wanted = {**stored, "spec": {**spec, "compat": {**compat, "request_timeout_seconds": EMBEDDING_WAIT}}}
        # The engine keeps the stored key. It takes the description from the request, so that is sent back too.
        self.api(path, {"name": before["name"], "type": before["type"], "source": before["source"],
                        "description": before.get("description") or "", "parameters": wanted}, "PUT")
        after = self.api(path)
        if (after["parameters"] != wanted
                or any(before.get(k) != after.get(k) for k in ("id", "name", "type", "source", "description"))):
            raise ValueError("Embedding model settings were not kept")

    def upload(self, name, data, source):
        """Add one engine document. `source` tells it from every other one of this library.

        The engine refuses a second file of the same type and bytes (HTTP 409 duplicate_file), so two originals that
        read the same could not both be kept. For the channels of its own connectors (usesSourceIdentityDuplicateCheck
        in v0.9.1) it compares only files that come from the same external source; the channel has no other effect.
        A question's model can see `source` beside the document, so it must be short and say nothing."""
        boundary = "ftlab" + secrets.token_hex(16)
        fields = {"process_config": {"summary_enabled": False},
                  "metadata": {"datasource_id": "fundstrace", "external_id": source}}
        body = ("".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
                        for key, value in {**{k: json.dumps(v) for k, v in fields.items()}, "channel": "confluence"}.items())
                + f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n').encode() + data + f'\r\n--{boundary}--\r\n'.encode()
        return self.api(f"/knowledge-bases/{self.kb}/knowledge/file", body,
                        mime=f"multipart/form-data; boundary={boundary}")

    def wiki(self, tail):
        return self.api(f"/knowledgebase/{self.kb}/wiki/" + tail)

    def pages(self):
        pages = []
        index = 1
        while True:
            page = self.wiki(f"pages?page={index}&page_size=100")
            pages.extend(self.wiki("pages/" + quote(rec["slug"])) for rec in page["pages"] or [])
            if index >= page["total_pages"]:
                return pages
            index += 1

    def original(self, doc_id):
        return self.api("/knowledge/" + quote(doc_id, safe="") + "/download", binary=True)
