"""Plain questions about one synthetic case, answered by the real local model through the whole desktop chain.

Opt-in: FT_HARNESS_STAGE, FT_HARNESS_NODE, FT_LLAMA_SERVER and FT_QWEN_GGUF name local files. The expected
values are computed here from the rows with Decimal, not read back from the product. FT_QUESTIONS_REPORT
names a file for the full record (synthetic data only)."""
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import socket
import subprocess
from threading import Thread
from time import sleep

import pytest

from desktop_backend import DesktopBoundary
from test_canvas_management import create_canvas
from test_desktop_backend import TOKEN
from test_event_import import csv_rows
from test_folder_evidence import accepted

NEEDED = ("FT_HARNESS_STAGE", "FT_HARNESS_NODE", "FT_LLAMA_SERVER", "FT_QWEN_GGUF")
OWN = ("6200000000000001", "合成甲")
PEERS = {"乙": ("6200000000000002", "合成乙商贸"), "丙": ("6200000000000003", "合成丙物流"),
         "丁": ("6200000000000004", "合成丁"), "戊": ("6200000000000005", "合成戊咨询")}
# file, time, way, peer, amount, currency, summary
ROWS = [
    ("一月.csv", "2026-01-03 09:12:05", "入", "乙", "50000.00", "CNY", "货款"),
    ("一月.csv", "2026-01-05 10:30:00", "出", "丙", "1280.50", "CNY", "运费"),
    ("一月.csv", "2026-01-09 14:02:41", "出", "丁", "8000.00", "CNY", "借款"),
    ("一月.csv", "2026-01-15 16:45:10", "出", "乙", "12345.67", "CNY", "退货款"),
    ("一月.csv", "2026-01-28 11:11:11", "入", "戊", "8000.00", "CNY", "服务费"),
    ("二月.csv", "2026-02-02 08:05:00", "出", "丙", "2460.75", "CNY", "运费"),
    ("二月.csv", "2026-02-10 13:20:30", "出", "戊", "36500.00", "CNY", "咨询费"),
    ("二月.csv", "2026-02-14 19:59:59", "入", "乙", "21000.00", "CNY", "货款"),
    ("二月.csv", "2026-02-20 09:00:01", "出", "丁", "3000.00", "USD", "境外汇款"),
    ("二月.csv", "2026-02-25 15:15:15", "入", "丁", "700.00", "USD", "境外退回"),
    ("三月.csv", "2026-03-01 10:10:10", "出", "丙", "990.00", "CNY", "运费"),
    ("三月.csv", "2026-03-08 12:00:00", "出", "乙", "4321.00", "CNY", "货款"),
    ("三月.csv", "2026-03-19 17:30:45", "入", "丁", "8000.00", "CNY", "还款"),
    ("三月.csv", "2026-03-27 20:20:20", "出", "戊", "150.25", "CNY", "手续费"),
]


def total(**want):
    keys = ("file", "time", "way", "peer", "amount", "currency", "summary")
    rows = [dict(zip(keys, row)) for row in ROWS]
    return sum((Decimal(r["amount"]) for r in rows
                if all(r[k].startswith(v) for k, v in {"currency": "CNY", **want}.items())), Decimal(0))


# Every listed text must be in the answer, thousands separators left out. A tuple is any one of its texts.
QUESTIONS = [
    ("total", "这个账户一共转出去多少钱，又收进来多少？",
     [str(total(way="出")), str(total(way="入")), str(total(way="出", currency="USD")), str(total(way="入", currency="USD"))]),
    ("largest", "最大的一笔支出是什么时候、转给谁的？", ["36500", "合成戊", ("2026-02-10", "2月10日")]),
    ("peer", "他跟合成乙商贸之间钱是怎么来往的，各多少？", [str(total(way="出", peer="乙")), str(total(way="入", peer="乙"))]),
    ("reverse", "有没有一笔转出去、又有同样金额转进来的？", ["8000", "合成丁"]),
    ("original", "帮我找一下最大那笔支出的原件，在哪个文件第几行，原来写的金额是多少？", ["二月.csv", re.compile(r"第\s*3\s*行|行号?[^0-9]{0,8}3(?![0-9])"), "36500"]),
    ("month", "三月份一共花了多少？", [str(total(way="出", time="2026-03"))]),
    ("most", "收他钱最多的是谁？", ["合成戊", str(total(way="出", peer="戊"))]),
    ("dollar", "美元进出各是多少？", ["3000", "700"]),
    ("summary", "摘要写着运费的有几笔，加起来多少？", ["3", str(total(way="出", summary="运费"))]),
    ("follow", "谁给他打过钱？", ["合成乙", "合成丁", "合成戊", "二月.csv"], ["其中最近的一笔美元，原件在哪？"]),
    # Asked for the first time after the tools and guides were settled, so that they are not fitted to the ten above.
    ("largest_in", "哪一笔进账最多，谁打来的，哪天？", ["50000", "合成乙", ("2026-01-03", "1月3日")]),
    ("february", "二月里他给出去的人民币合计多少？", [str(total(way="出", time="2026-02"))]),
    ("count", "他一共有多少笔流水，进的几笔、出的几笔？", ["14", "5", "9"]),
    ("loan", "他借给合成丁的钱，后来还了没有？", ["8000", ("2026-03-19", "3月19日")]),
    ("above", "单笔超过一万的有哪些？", ["50000", "12345.67", "36500", "21000"]),
    ("last", "最后一笔流水是哪天，干什么用的？", [("2026-03-27", "3月27日"), "手续费"]),
    ("nobody", "他有没有给合成己转过钱？", [("没有", "未")]),
    ("evening", "晚上七点以后有过哪些交易？", ["21000", "150.25"]),
    ("freight", "付给合成丙物流的钱一共多少，分别是哪几笔？",
     [str(total(way="出", peer="丙")), ("1280.50", "1280.5"), "2460.75", "990"]),
    ("number", "流水号 SYN0009 那笔，原件上怎么写的？", ["3000", ("USD", "美元"), "境外汇款", "二月.csv"]),
]


def missing(answer, wanted):
    # Spaces beside Chinese text are the model's own typesetting.
    text = re.sub(r"(?<=[\u4e00-\u9fff]) +| +(?=[\u4e00-\u9fff])", "", answer.replace(",", "").replace("，", ""))
    return [item for item in wanted
            if not (item.search(text) if isinstance(item, re.Pattern) else any(re.search(r"(?<![0-9.])" + re.escape(part.removesuffix(".00")) + r"(?![0-9])" if part[0].isdigit()
                                 else re.escape(part), text)
                       for part in (item if isinstance(item, tuple) else (item,))))]


@pytest.mark.skipif(not all(os.environ.get(key) for key in NEEDED), reason="Requires the local model and DSH runtime")
def test_plain_questions(client, make_case, tmp_path, monkeypatch):
    import uvicorn
    from app.services import agent_model, model_runtime

    cid = make_case("Synthetic questions")
    files = {}
    for number, (name, when, way, peer, amount, currency, summary) in enumerate(ROWS, 1):
        payer, payee = (OWN, PEERS[peer]) if way == "出" else (PEERS[peer], OWN)
        files.setdefault(name, []).append({
            "交易流水号": f"SYN{number:04}", "交易时间": when, "本方账号": OWN[0], "本方户名": OWN[1],
            "付款账号": payer[0], "付款人名称": payer[1], "收款账号": payee[0], "收款人名称": payee[1],
            "交易金额": amount, "交易币种": currency, "摘要": summary})
    _, result = accepted(client, cid, [(name, csv_rows(rows)) for name, rows in files.items()], scope_bank=None)
    assert result["ok"] == len(ROWS)
    canvas = create_canvas(client, cid, "Synthetic")
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]

    models = tmp_path / "models"
    models.mkdir()
    pins = {f["id"]: f for f in json.loads(Path("desktop/model-manifest.json").read_text())["files"]}
    record, weights = {}, {}
    for role in model_runtime.ROLES:
        # Only Qwen is started. The two others are never opened.
        source = Path(os.environ["FT_QWEN_GGUF"]) if role == model_runtime.RECHECK else tmp_path / f"{role}.gguf"
        if role != model_runtime.RECHECK:
            source.write_bytes(b"unused")
        target = models / source.name
        target.symlink_to(source)
        info = target.stat()
        entry = {"bytes": info.st_size, "sha256": pins[role]["sha256"]}
        record[source.name] = {**entry, "mtimeMs": info.st_mtime_ns / 1e6}
        weights[role] = {**entry, "path": str(target)}
    (models / "verified.json").write_text(json.dumps({"version": 1, "files": record}))
    if device := os.environ.get("FT_LLAMA_DEVICE"):
        settings = list(model_runtime.PARAMETERS["recheck"])
        settings[settings.index("--device") + 1] = device
        settings[settings.index("--gpu-layers") + 1] = "99"
        monkeypatch.setattr(model_runtime, "PARAMETERS", {**model_runtime.PARAMETERS, "recheck": tuple(settings)})
    runtime = model_runtime.ModelRuntime({"server": os.environ["FT_LLAMA_SERVER"], "lowMemory": False, "weights": weights})
    client.app.state.model_runtime = runtime
    only = set(filter(None, os.environ.get("FT_QUESTIONS", "").split(",")))
    asked = [q for q in QUESTIONS if not only or q[0] in only]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(DesktopBoundary(client.app, TOKEN, port), lifespan="off",
                                               access_log=False, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        while not server.started:
            sleep(0.01)
        try:
            payload = {"port": port, "token": TOKEN, "caseId": str(cid), "canvasId": str(canvas), "revision": revision,
                       "timeoutMs": 900000, "questions": [
                           {"id": q[0], "text": q[1], "follow": q[3] if len(q) > 3 else []} for q in asked]}
            done = subprocess.run([os.environ["FT_HARNESS_NODE"], "desktop/harness/tests/canvas-questions.mjs"],
                                  input=json.dumps(payload), text=True, stdout=subprocess.PIPE, timeout=7200,
                                  env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": os.environ["TMPDIR"],
                                       "FT_HARNESS_STAGE": os.environ["FT_HARNESS_STAGE"]})
        finally:
            server.should_exit = True
            thread.join(5)
            agent_model.close(client.app)
            runtime.close()
            del client.app.state.model_runtime
    if report := os.environ.get("FT_QUESTIONS_REPORT"):
        Path(report).write_text(done.stdout)
    replies = {item["id"]: item for item in (json.loads(line) for line in done.stdout.splitlines() if line.startswith("{"))}
    wrong = {}
    for name, _, wanted, *_ in asked:
        reply = replies.get(name)
        if not reply or (reply["end"] or {}).get("kind") != "completed":
            wrong[name] = "unfinished"
        elif lacking := missing(reply["answer"], wanted):
            wrong[name] = lacking
    assert done.returncode == 0 and not wrong, wrong
