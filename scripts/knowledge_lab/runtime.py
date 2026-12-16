"""Private Windows-only acceptance rig. Runs unmodified WeKnora and the pinned model."""
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import time
from urllib.parse import quote
import zipfile

ROOT = Path(os.environ.get("FTKB_ROOT", Path(__file__).resolve().parents[1])).resolve()
LOOP = "127.0.0.1"
NODE = ROOT / "node-v24.22.3-win-x64/node.exe"
DSH = ROOT / "dsh/node_modules/@deepseek-ai/dsh/lib/bin.js"
WK = ROOT / "wk32.exe"
ALIAS = "qwen35-4b"
NINE = {"id": "qwen35-9b", "name": "Qwen3.5-9B-Q4_K_M.gguf",
        "sha256": "cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13",
        "context": 8192}
EMBED = {"id": "qwen3-embedding-06b", "name": "Qwen3-Embedding-0.6B-Q8_0.gguf",
         "sha256": "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439",
         "context": 8192}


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


def check_target():
    if os.name != "nt" or os.cpu_count() != 8 or not (ROOT / "launcher.cmd").is_file():
        raise RuntimeError("Only the isolated 8C32G acceptance host is supported")
    import ctypes
    kb = ctypes.c_ulonglong()
    if not ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb)):
        raise RuntimeError("Cannot verify physical memory")
    if not 30 <= kb.value / 1024**2 <= 34:
        raise RuntimeError("Other host: refused")
    return round(kb.value / 1024**2, 2)


def port():
    with socket.socket() as s:
        s.bind((LOOP, 0))
        return s.getsockname()[1]


def clean_env(folder):
    result = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "ComSpec", "PATHEXT") if k in os.environ}
    home = folder / "profile"
    for name in ("Local", "Roaming", "tmp"):
        (home / name).mkdir(parents=True, exist_ok=True)
    result.update(PATH=str(NODE.parent) + os.pathsep + str(Path(os.environ["SystemRoot"]) / "System32"),
                  HOME=str(home), USERPROFILE=str(home), LOCALAPPDATA=str(home / "Local"),
                  APPDATA=str(home / "Roaming"), TMP=str(home / "tmp"), TEMP=str(home / "tmp"),
                  NO_PROXY="127.0.0.1,localhost")
    return result


class ApiFailure(RuntimeError):
    def __init__(self, path, code, data):
        self.code = code
        self.body = data
        super().__init__(f"{path.split('?')[0]} HTTP {code}")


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
            proc.send_signal(signal.CTRL_BREAK_EVENT)
            proc.wait(timeout=20)
        except (subprocess.TimeoutExpired, OSError):
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)
            raise RuntimeError("Ungraceful shutdown; refusing to publish a snapshot")


def pinned_llama():
    pin = read(ROOT / "pins/llama-runtime.json")
    target = ROOT / "llama"
    target.mkdir(exist_ok=True)
    archive = ROOT / pin["archive"]["name"]
    verify(archive, pin["archive"]["sha256"])
    with zipfile.ZipFile(archive) as z:
        by_name = {Path(f).name: f for f in z.namelist()}
        for name, item in pin["files"].items():
            if "repo" in item:
                continue
            asset = target / name
            if not asset.exists():
                asset.write_bytes(z.read(by_name[item.get("from", name)]))
            verify(asset, item["sha256"])
    return target / pin["server"]


@contextlib.contextmanager
def inference(folder, spec=None):
    spec = spec or next(f for f in read(ROOT / "pins/model-manifest.json")["files"] if f["id"] == ALIAS)
    weight = ROOT / spec["name"]
    verify(weight, spec["sha256"])
    p = port()
    args = [str(pinned_llama()), "--model", str(weight), "--alias", spec["id"], "--port", str(p),
            "--threads", str(os.cpu_count()), "--host", LOOP, "--offline", "--no-webui", "--no-slots",
            "--parallel", "1", "--no-cache-prompt", "--ctx-size", str(spec.get("context", 8192)),
            "--gpu-layers", "0", "--device", "none", "--log-disable"]
    if spec["id"] == EMBED["id"]:
        args += ["--embedding", "--pooling", "last", "--batch-size", "2048", "--ubatch-size", "2048"]
    proc = subprocess.Popen(args, cwd=folder, env=clean_env(folder), stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    try:
        wait_ready(proc, p, timeout=140)
        props = request(p, "/props")
        if ("b12548" not in str(props.get("build_info", ""))
                or props["default_generation_settings"]["n_ctx"] != int(args[args.index("--ctx-size") + 1])
                or request(p, "/v1/models")["data"][0]["id"] != spec["id"]):
            raise ValueError("Unexpected inference service")
        yield p
    finally:
        stop(proc)


class WeKnora:
    """REST control plane. Keys are unique to this separate synthetic workspace."""
    def __init__(self, root, engine=ROOT):
        if engine not in (ROOT, ROOT / "previous"):
            raise ValueError("Only reviewed engines may run")
        self.engine = engine
        self.root = root
        self.p = port()
        self.proc = None
        self.token = None
        self.kb = None

    def start(self, keys, *, register=False):
        self.root.mkdir(exist_ok=True, parents=True)
        for name in ("config", "migrations"):
            dest = self.root / name
            if not dest.exists():
                shutil.copytree(self.engine / "weknora" / name, dest)
        config = self.root / "config/config.yaml"
        cfg = config.read_text("utf8")
        if 'host: "0.0.0.0"' in cfg:
            config.write_text(cfg.replace('host: "0.0.0.0"', 'host: "127.0.0.1"', 1), encoding="utf8")
        if 'host: "127.0.0.1"' not in config.read_text("utf8"):
            raise RuntimeError("Missing local-only server configuration")
        env = clean_env(self.root)
        env.update(JIEBA_DICT_DIR=str(ROOT / "gopath/pkg/mod/github.com/yanyiwu/gojieba@v1.4.7/deps/cppjieba/dict"),
                   SERVER_HOST=LOOP, SERVER_PORT=str(self.p), GIN_MODE="release", LOG_LEVEL="warn",
                   DB_DRIVER="sqlite", DB_PATH="./data/weknora.db", RETRIEVE_DRIVER="sqlite",
                   STORAGE_TYPE="local", LOCAL_STORAGE_BASE_DIR="./data/files",
                   STREAM_MANAGER_TYPE="memory", NEO4J_ENABLE="false", ENABLE_GRAPH_RAG="false",
                   # Office carriers are already normalized locally, so this lab
                   # needs neither spatial nor excel extensions or their network installer.
                   DUCKDB_SKIP_EXTENSION_LOAD="1",
                   WEKNORA_SANDBOX_MODE="disabled", CONCURRENCY_POOL_SIZE="2",
                   DISABLE_REGISTRATION="false" if register else "true",
                   SYSTEM_AES_KEY=keys["aes"], JWT_SECRET=secrets.token_hex(32),
                   SSRF_WHITELIST=LOOP, DOCREADER_ADDR="", OLLAMA_BASE_URL="http://127.0.0.1:11434",
                   HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")
        with (self.root / "server.log").open("ab") as f:
            self.proc = subprocess.Popen([str(self.engine / WK.name)], cwd=self.root, env=env, stdout=f,
                                         stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        try:
            wait_ready(self.proc, self.p, timeout=150)
            login = {"email": "acceptance@example.invalid", "password": keys["password"]}
            if register:
                self.api("/auth/register", {"username": "knowledge-lab", **login})
            self.token = self.api("/auth/login", login)["token"]
        except BaseException:
            self.close()
            raise

    def close(self):
        self.token = None
        stop(self.proc)
        self.proc = None

    def api(self, path, body=None, method=None, **kwargs):
        out = request(self.p, "/api/v1" + path, body, self.token, method, **kwargs)
        if not isinstance(out, dict):
            return out
        return out.get("data", out)

    def create(self, gateway, key, alias=ALIAS, ctx=8192, *, embed=False):
        model = self.api("/models", {"name": alias, "type": "KnowledgeQA", "source": "remote",
            "parameters": {"provider": "openai", "base_url": f"http://{LOOP}:{gateway}/v1",
                           "api_key": key, "context_window": ctx}})
        model_id = model["id"]
        embed_id = ""
        if embed:
            emb = self.api("/models", {"name": EMBED["id"], "type": "Embedding", "source": "remote",
                "parameters": {"provider": "openai", "base_url": f"http://{LOOP}:{gateway}/v1",
                               "api_key": key, "embedding_parameters": {"dimension": 1024}}})
            embed_id = emb["id"]
        knowledge = self.api("/knowledge-bases", {
            "embedding_model_id": embed_id,
            "name": "青禾 · 核对材料", "type": "document", "description": "本机合成资料隔离验证",
            "indexing_strategy": {"keyword_enabled": True, "vector_enabled": embed,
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
        mcp = self.api("/mcp-endpoints", {"name": "FundsTrace local reader", "knowledge_base_ids": [self.kb],
                                         "tools": tools, "enabled": True})
        if mcp["knowledge_base_ids"] != [self.kb] or set(mcp["tools"]) != set(tools):
            raise ValueError("Unexpected endpoint scope")
        return {"model": model_id, "embedding": embed_id, "kb": self.kb, "mcp": mcp["path"], "bearer": mcp["token"]}

    def upload(self, name, data):
        boundary = "ftlab" + secrets.token_hex(16)
        info = json.dumps({"summary_enabled": False})
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="process_config"\r\n\r\n{info}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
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
