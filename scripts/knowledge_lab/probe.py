"""Small, self-contained check of the exact Windows installation before the end-to-end run."""
from pathlib import Path
from time import sleep
import json
import os
import re
import secrets
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime as rt


def main():
    start = time.monotonic()
    work = rt.ROOT / ("probe-" + secrets.token_hex(3))
    work.mkdir()
    results = {}
    marker = rt.ROOT / "logs/probe.json"

    def log(stage, **values):
        results.update(stage=stage, seconds=round(time.monotonic() - start, 1), **values)
        print(stage, values, flush=True)
        rt.write(marker, results)

    log("host", cpu=os.cpu_count(), memory=rt.check_target())
    pins = rt.read(rt.ROOT / "harness/reviewed.json")["win32-x64"]
    rt.verify(rt.NODE, pins["nodeSha256"])
    rt.verify(rt.ROOT / "dsh/manifest.json", pins["manifestSha256"])
    log("dsh", manifest=pins["manifestSha256"], packages=pins["installedPackages"], files=pins["files"])
    if "--engine" not in sys.argv:
        check_llama(work, log)
    check_engine(work, log)


def check_llama(work, log):
    with rt.inference(work) as p:
        props = rt.request(p, "/props")
        log("llama", build=props["build_info"], alias=props["model_alias"],
            slots=props["total_slots"], context=props["default_generation_settings"]["n_ctx"])
        input_text = "只提取下列材料的编号，原样保留所有字符。材料为“退款资料编号 RK-0825，暂未收到回单。”"
        answer = rt.request(p, "/v1/chat/completions", {"model": rt.ALIAS, "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False}, "max_tokens": 80, "stream": False,
            "messages": [{"role": "user", "content": input_text}]})
        text = answer["choices"][0]["message"]["content"].strip()
        log("llama_answer", exact=text == "RK-0825", has_code="RK-0825" in text,
            code_matches=len(re.findall(r"[A-Z]{2}-[0-9]{4}", text)), reply_chars=len(text),
            usage=answer["usage"], tokens_per_second=answer.get("timings", {}).get("predicted_per_second"))


def check_engine(work, log):
    if not rt.WK.exists():
        return log("await_build")
    store = rt.WeKnora(work / "engine")
    keys = {"password": secrets.token_hex(14) + "yY0!", "aes": secrets.token_hex(16)}
    log("server", binary=rt.digest(rt.WK), bytes=rt.WK.stat().st_size, run=work.name)
    try:
        store.start(keys, register=True)
        log("registered")
        conf = store.create(rt.port(), secrets.token_hex(16))
        kb = store.api("/knowledge-bases/" + store.kb)
        log("knowledge", indexing=kb.get("indexing_strategy"), scoped_endpoint=bool(conf["bearer"]))
    finally:
        store.close()
    store.start(keys)
    try:
        log("restart", persisted=store.api("/knowledge-bases/" + store.kb)["id"] == store.kb)
        if "--without-embedding" in sys.argv:
            from fixtures import FIRST
            doc = store.upload(*FIRST)
            log("posted", accepted=bool(doc.get("id")))
            for _ in range(65):
                row = store.api("/knowledge/" + doc["id"])
                state = row["parse_status"]
                if state in ("failed", "completed", "cancelled"):
                    break
                sleep(1)
            reason = str(row.get("error_message") or "")
            log("no_embedding", status=state, embedding_error="embed" in reason.lower(),
                error_size=len(reason))
    finally:
        store.close()
    log("complete")


if __name__ == "__main__":
    try:
        main()
    except rt.ApiFailure as exc:
        print("API:", exc, flush=True)
        try:
            detail = json.loads(exc.body).get("error")
            print("Error type", detail.get("code") if isinstance(detail, dict) else type(detail).__name__)
            if isinstance(detail, str) and not re.search(r"[A-Za-z0-9]{16,}", detail):
                print(detail[:140])
        except ValueError:
            pass
        raise
