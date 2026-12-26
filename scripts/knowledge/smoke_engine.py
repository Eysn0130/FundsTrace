"""Smoke check of a built knowledge engine through the product's own service, worker and engine.

    python -I scripts/knowledge/smoke_engine.py --engine <folder with fundstrace-kb[.exe], config, migrations, dict>

Synthetic material only, in a temporary data folder. A local stub stands in for the models (OpenAI-compatible
/v1/embeddings and /v1/chat/completions on 127.0.0.1); nothing leaves the machine. Through the knowledge routes:
open a case library, preview and index text and Office documents, write a note, then check that the engine retrieves by
meaning through the embedding model (the Harness's search_knowledge tool), and export both ways (Markdown
vault and offline reader). Prints one JSON line and exits non-zero on the first failure.
"""
import argparse
import hashlib
import json
import math
import os
import re
from pathlib import Path
import sys
import tempfile
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[2]
EMBED = "qwen3-embedding-06b"


def _vector(text):
    # Character bigrams hashed into 1024 dimensions: texts that share wording are near, without a model.
    values = [0.0] * 1024
    for a, b in zip(text, text[1:]):
        values[int(hashlib.sha256((a + b).encode()).hexdigest(), 16) % 1024] += 1.0
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return [v / norm for v in values]


class _Models(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # As the product's LoopbackHTTPServer: no getfqdn, whose PTR query would show in the egress capture.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[0], self.server_address[1]

    def __init__(self):
        self.calls = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.calls.append(self.path)
                if self.path.endswith("/embeddings"):
                    items = body["input"] if isinstance(body["input"], list) else [body["input"]]
                    reply = {"object": "list", "model": EMBED, "usage": {"prompt_tokens": 1, "total_tokens": 1},
                             "data": [{"object": "embedding", "index": i, "embedding": _vector(str(t))}
                                      for i, t in enumerate(items)]}
                else:
                    reply = {"id": "smoke", "object": "chat.completion", "model": "qwen35-9b",
                             "choices": [{"index": 0, "finish_reason": "stop",
                                          "message": {"role": "assistant", "content": "{}"}}],
                             "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
                raw = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def embedded(self):
        return sum(path.endswith("/embeddings") for path in self.calls)


DOCUMENTS = {
    "资金说明.md": "# 资金说明\n\n甲公司向乙公司转账用于采购设备，合同编号 HT-001。\n\n"
                   "丙个人账户收到的退款属于预付款返还，不是投资收益。\n",
    "往来记录.txt": "2024年1月5日 乙公司收到甲公司货款 120.50 元。\n2024年1月6日 乙公司退回多付部分。\n",
    # Indexed without a single chat request, like every other kind (the engine has a table task for .csv).
    "流水摘录.csv": "日期,摘要,金额\n2024-01-05,货款,120.50\n2024-01-06,退款,-20.00\n",
}


def _office():
    """One Word, Excel and PowerPoint file with an amount in each part that is not the main text."""
    from io import BytesIO
    from zipfile import ZipFile

    import app  # noqa: F401  (sets how openpyxl reads before it is imported)
    from docx import Document
    from openpyxl import Workbook
    from openpyxl.comments import Comment

    word, book, slides = BytesIO(), BytesIO(), BytesIO()
    paper = Document()
    run = paper.add_paragraph("设备验收单").runs[0]
    paper.sections[0].header.paragraphs[0].text = "页眉列示 9,871.01 元"
    paper.add_comment(run, "批注列示 9,872.02 元", author="合成")
    paper.save(word)
    workbook = Workbook()
    workbook.active.append(["设备", 9873.5])
    workbook.active["B1"].number_format = '"¥"#,##0.00'
    workbook.active["A1"].comment = Comment("附注列示 9,874.04 元", "合成")
    workbook.save(book)
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with ZipFile(slides, "w") as z:
        def links(path, kind, target):
            z.writestr(path, '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                             f'<Relationship Id="r1" Type="{rel}/{kind}" Target="{target}"/></Relationships>')
        links("_rels/.rels", "officeDocument", "ppt/presentation.xml")
        links("ppt/_rels/presentation.xml.rels", "slide", "slides/slide1.xml")
        z.writestr("ppt/presentation.xml", f'<p:presentation xmlns:p="u:p" xmlns:r="{rel}"><p:sldIdLst><p:sldId id="256" r:id="r1"/>'
                                           '</p:sldIdLst></p:presentation>')
        z.writestr("ppt/slides/slide1.xml", '<p:sld xmlns:p="u:p" xmlns:a="u:a"><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r>'
                                            '<a:t>汇报列示 9,875.05 元</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>')
    return {"设备验收.docx": word.getvalue(), "设备清单.xlsx": book.getvalue(), "设备汇报.pptx": slides.getvalue()}


OFFICE_AMOUNTS = {"设备验收.docx": ["9,871.01", "9,872.02"], "设备清单.xlsx": ["¥9,873.50", "9,874.04"], "设备汇报.pptx": ["9,875.05"]}


def _open_window(client, prefix, assets):
    """Use the binding delivered to this page, independent of other windows."""
    script = (assets / "rail.js").read_text("utf8")
    before, marker, after = script.partition("__FTKB_WINDOW__")
    response = client.get(prefix + "/rail.js")
    if not marker or marker in after or response.status_code != 200:
        raise SystemExit("Knowledge entry unavailable")
    window = response.text[len(before):len(response.text) - len(after)]
    if not re.fullmatch("[0-9a-f]{32}", window) or response.text != before + window + after:
        raise SystemExit("Knowledge entry differs from the built page")
    return window


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, required=True)
    engine = parser.parse_args().engine.resolve()
    sandbox = Path(tempfile.mkdtemp(prefix="fundstrace-kb-smoke-"))
    # The worker process reads the data folder from the environment, like the desktop backend's workers.
    # Chinese and a space in the data folder, as under a Chinese user name.
    os.environ["FUND_DATA_DIR"] = str(sandbox / "数据 目录")
    sys.path.insert(0, str(ROOT))
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import paths as app_paths
    from app.services import knowledge
    from app.services.knowledge import engine as engine_files, library, paths, routes
    from app.services.knowledge.models import open_upstream
    from app.services.knowledge.relay import Relay
    from app.services.knowledge.service import KnowledgeService

    models = _Models()

    class Models:
        embedding_model_id = EMBED
        params = None

        def available(self):
            return None

        def engine_reason(self):
            return None

        def batch_ready(self):
            return False  # indexing only: Wiki extraction needs the real model

        def chat_models(self):
            return {"9b": "qwen35-9b"}

        def upstream_spec(self, priority, embedding_only=False):
            return {"kind": "loopback", "port": models.server_port, "key": "smoke"}

    # The built knowledge page (node frontend/knowledge/build.mjs static/knowledge): the exports copy its reader.
    missing = [name for name in ("rail.js", "reader.js", "reader.css", "marked.umd.js")
               if not (app_paths.BUNDLE_DIR / "static" / "knowledge" / name).is_file()]
    if missing:
        raise SystemExit("Build the knowledge page first; missing " + ", ".join(missing))
    knowledge.ENTRY_OPEN = True
    created = "2026-12-01T08:00:00"
    service = KnowledgeService(engine, Models(), lambda key: (int(key), created) if key == "7" else None)
    app = FastAPI()
    routes.mount_entry(app)
    routes.attach(app, service)
    app.state.knowledge = service
    client = TestClient(app)
    report = {}
    prefix = routes.PREFIX

    def call(path, body):
        response = client.post(prefix + "/" + path, json=body)
        if response.status_code != 200:
            raise SystemExit(f"{path}: HTTP {response.status_code} {response.text[:300]}")
        return response.json()

    def settle(bound, seq, timeout=900):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = call("status", {"case": "7", "session": bound["session"], "seq": seq})
            if not status.get("busy"):
                if status.get("event") == "failed":
                    raise SystemExit("task failed: " + json.dumps(status, ensure_ascii=False)[:300])
                return status
            time.sleep(1)
        raise SystemExit("task timed out")

    try:
        window = _open_window(client, prefix, paths.web_assets())
        bound = call("bind", {"window": window, "generation": 0, "request": 1, "case": "7", "scope": "case"})
        # The last one reads the same as the second: another encoding, so another file. The engine must keep both.
        sources = {**{name: text.encode() for name, text in DOCUMENTS.items()}, **_office(),
                   "往来记录（另存）.txt": DOCUMENTS["往来记录.txt"].encode("gb18030")}
        files = [("documents", (name, data, "application/octet-stream")) for name, data in sources.items()]
        plan = client.post(prefix + "/plan", data={"case": "7", "session": bound["session"], "seq": "0"},
                           files=files)
        if plan.status_code != 200:
            raise SystemExit("plan: " + plan.text[:300])
        ticket = plan.json()["ticket"]
        call("upload", {"case": "7", "session": bound["session"], "seq": 0, "ticket": ticket,
                        "selected": list(range(len(sources))), "index_only": True, "model": "9b"})
        status = settle(bound, 0)
        seq = status["manifest"]["seq"]
        documents = status["manifest"]["view"]["documents"]
        if [d["name"] for d in documents] != list(sources) or not all(d["chunks"] for d in documents):
            raise SystemExit("indexed documents differ")
        for doc in documents:
            indexed = "".join(chunk["content"] for chunk in doc["chunks"])
            if missing := [amount for amount in OFFICE_AMOUNTS.get(doc["name"], []) if amount not in indexed]:
                raise SystemExit(f"{doc['name']}: not indexed: {missing}")
        report["indexed"] = len(documents)
        report["indexing_embeddings"] = models.embedded()
        call("note", {"case": "7", "session": bound["session"], "seq": seq, "title": "核对要点",
                      "content": "预付款返还与投资收益要分开记。", "aliases": []})
        status = settle(bound, seq)
        seq = status["manifest"]["seq"]
        report["notes"] = len(status["manifest"]["view"].get("note_ids", []))
        if report["notes"] != 1:
            raise SystemExit("note not saved")
        # Retrieval as the Harness's tool does it, by a paraphrase that shares little wording with the source.
        root = paths.case_root("7")
        before = models.embedded()
        # As a question does (worker.ask): the engine reaches the models through this library's relay.
        keys = engine_files.read(root / "private.json")
        relay = Relay(open_upstream(Models().upstream_spec("foreground"), "foreground"), keys["key"], keys["port"],
                      model="qwen35-9b", embedding=EMBED, generation=False, priority="foreground")
        with relay, library.serve(root, library.state(root)["head"], engine=engine) as store:
            found = json.dumps(engine_files.mcp(store, "search_knowledge", {"query": "退款是不是投资收益"}),
                               ensure_ascii=False)
        report["query_embeddings"] = models.embedded() - before
        if "预付款返还" not in found or not report["query_embeddings"]:
            raise SystemExit("retrieval did not use the embedding model or missed the source: "
                             + json.dumps(report, ensure_ascii=False) + found[:300])
        # The background review's keyword lookup (lookup.search) against the engine's own keyword search on the
        # same edition: the engine falls back to keywords alone when its relay refuses embeddings. Same hit
        # set for a number, a lone Han character and punctuated text, with the engine running and stopped,
        # and not one embedding asked for.
        from app.services.knowledge import lookup
        queries = ["001", "退", "退款，预付款！"]
        before = models.embedded()
        keyword_relay = Relay(open_upstream(Models().upstream_spec("foreground"), "foreground"), keys["key"],
                              keys["port"], model="qwen35-9b", embedding=None, generation=False,
                              priority="foreground")
        # The engine folds equal texts into one hit and the lookup lists them all, so each chunk stands for its text.
        said = {chunk["id"]: chunk["content"] for doc in documents for chunk in doc["chunks"]}
        engine_hits, live_hits = {}, {}
        with keyword_relay, library.serve(root, library.state(root)["head"], engine=engine) as store:
            for query in queries:
                reply = json.dumps(engine_files.mcp(store, "search_knowledge", {"query": query}), ensure_ascii=False)
                engine_hits[query] = sorted({said[key] for key in re.findall(r'chunk_id=\\?"([^"\\]+)', reply)})
                live_hits[query] = sorted({said[hit["chunk"]] for hit in lookup.search("7", query)})
        stopped_hits = {query: sorted({said[hit["chunk"]] for hit in lookup.search("7", query)}) for query in queries}
        report["lookup"] = {"hits": [len(engine_hits[q]) for q in queries], "embeddings": models.embedded() - before}
        if (not all(engine_hits.values()) or engine_hits != live_hits or engine_hits != stopped_hits
                or report["lookup"]["embeddings"]):
            raise SystemExit("keyword lookup differs from the engine: " + json.dumps(
                {"engine": engine_hits, "running": live_hits, "stopped": stopped_hits, **report}, ensure_ascii=False))
        vault = call("export", {"case": "7", "session": bound["session"], "seq": seq})
        reader = call("export", {"case": "7", "session": bound["session"], "seq": seq, "reader": True})
        report["export"] = {"markdown_pages": vault["count"], "reader_files": reader["files"]}
        print(json.dumps({"ok": True, **report}, ensure_ascii=False))
    finally:
        service.close()
        models.shutdown()


if __name__ == "__main__":
    main()
