"""Check with the real review model that a review keeps going where it used to end.

Not packaged and never run by the product. It starts the review model on a llama-server of its own, as the
product starts it (model_runtime.PARAMETERS["recheck"]; `--device` puts it on a display adapter to save time),
and runs synthetic reviews through the real gate and the reviewed Harness, as a background decision does:

  window       tools that each bring a large result: the gate must withdraw them before the window fills, and
               the model must still answer, with the final answer's share left;
  unavailable  an optional lookup that cannot answer, and a tool whose column the model is told to ask for
               wrongly first: the review must go on to an answer;
  rows         the import region's granted columns as a table: the model must query it from the task's own
               description of it, without asking for a schema first.

Every prompt, heading and cell is made up. The report holds counts, stages and token figures only.

    FUNDS_TRACE_REVIEW_FILES=/path/stage FUNDS_TRACE_REVIEW_NODE=/path/node \\
        .venv/bin/python scripts/review_reliability_probe.py --server /path/llama-server \\
        --model /path/Qwen3.5-9B-Q4_K_M.gguf [--device MTL0] [--only window]
"""
import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services import desktop_model_trial as models, model_runtime  # noqa: E402
from app.services import official_review_host as host, official_review_wire as wire  # noqa: E402
from app.services.decisions import evidence_import, investigate  # noqa: E402
from app.services.decisions.evidence import Finding, OriginalCells, Tool, Unavailable  # noqa: E402
from app.services.official_review_gateway import OfficialReviewProvider  # noqa: E402

PROFILE = ROOT / "desktop/review-runtime/profile"
ANSWERS = {"YES": "是同一笔", "NO": "不是同一笔", "DEFER": "证据不足，待核"}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["answer"],
          "properties": {"answer": {"type": "string", "enum": list(ANSWERS)}}}


def _port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _serve(server, model, device):
    port = _port()
    arguments = [*model_runtime.PARAMETERS["recheck"]]
    if device:
        at = arguments.index("--gpu-layers")
        arguments[at + 1] = "999"
        arguments[arguments.index("--device") + 1] = device
    process = subprocess.Popen([server, "--model", model, "--alias", models._RECHECK, "--port", str(port), *arguments],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise SystemExit("the model server ended while loading")
        try:
            connection = HTTPConnection("127.0.0.1", port, timeout=2)
            connection.request("GET", "/health")
            if connection.getresponse().status == 200:
                return process, port
        except OSError:
            pass
        time.sleep(2)
    process.kill()
    raise SystemExit("the model server did not load in ten minutes")


def _rows(page, count):
    """Synthetic ledger rows, about 70 characters each: digits and Chinese, as a result of a list tool reads."""
    return "\n".join(
        f"#{page}{n:02d} 2025-03-{(page * 3 + n) % 28 + 1:02d} 10:{n % 60:02d}:00 出 {(page * 7919 + n * 104729) % 9000000 / 100:.2f} "
        f"对方 62{(page * 1000003 + n * 7919) % 10 ** 17:017d} 合成{'甲乙丙丁戊'[n % 5]}商贸" for n in range(count))


def _lend(tools, schemas, optional=()):
    return investigate.as_review_tools(tools, schemas, {"case_id": 1}, optional=optional)


def window():
    pages = [f"P{n}" for n in range(1, 10)]
    schema = {"type": "object", "additionalProperties": False, "required": ["page"],
              "properties": {"page": {"type": "string", "enum": pages}}}

    def read(_binding, target):
        return Finding(f"第{target['page']}页流水：\n" + _rows(int(target["page"][1:]), 52), {"rows": 52}, (), False)

    prompt = ("合成复核：锚点是一笔 2025-03-09 10:07:00 付出的 812345.67 元。九页流水里可能有同额的收款。"
              "请用 ledger_page 一页一页查完 P1 到 P9，每次只查一页，查完再作答；工具被收回时按已读到的作答。"
              "选项：" + "；".join(f"{code}：{label}" for code, label in ANSWERS.items())
              + '\n最终只返回一个 JSON 对象，answer 的值为选项代号。')
    tools = {"ledger_page": Tool(4000, read, "按页号读一页合成流水，每页约五十行。", schema)}
    return prompt, _lend(tools, {"ledger_page": schema}), 12


def unavailable():
    columns = {"type": "object", "additionalProperties": False, "required": ["column"],
               "properties": {"column": {"type": "integer", "enum": [3, 4]}}}
    words = {"type": "object", "additionalProperties": False, "required": ["query"],
             "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 160}}}

    def profile(_binding, target):
        return OriginalCells(f"第{target['column']}列共 120 行，取值“借”80 行、“贷”40 行，没有空格。", {"rows": 120},
                             (("合成/明细.csv", 2, target["column"]),), False)

    def lookup(_binding, _target):
        raise Unavailable("knowledge_unavailable")

    prompt = ("合成复核：判断第 3 列是不是收付方向标志。先用 knowledge_search 查一下“方向标志”，"
              "再调用 column_profile，column 先填 9；工具提示列号不对后，按提示改填 3 再查一次，然后作答。"
              "选项：YES：是方向标志；NO：不是；DEFER：证据不足，待核"
              '\n最终只返回一个 JSON 对象，answer 的值为选项代号。')
    tools = {"column_profile": Tool(300, profile, "看一列的整列情况：行数和各取值的行数。", columns),
             "knowledge_search": Tool(1200, lookup, "按关键词查本案已发布资料，仅供定位。", words, ("query",))}
    return prompt, _lend(tools, {"column_profile": columns, "knowledge_search": words}, {"knowledge_search"}), 6


def rows():
    region = evidence_import.region("合成/明细.csv", 1, {3: "标志", 4: "发生额"}, [
        (row, {3: "借" if row % 3 else "贷", 4: f"{row * 10}.00"}) for row in range(2, 302)])
    table = evidence_import.RegionRows({3, 4})
    tool = table.tool(lambda _binding: region)
    prompt = ("合成复核：判断第 3 列是不是收付方向标志。\n" + table.brief()
              + "请先数一数第 3 列每个取值各有多少行，再作答。"
              "选项：YES：是方向标志；NO：不是；DEFER：证据不足，待核"
              '\n最终只返回一个 JSON 对象，answer 的值为选项代号。')
    lent = investigate.as_review_tools({evidence_import.QUERY_TOOL: tool}, {evidence_import.QUERY_TOOL: tool.target_schema},
                                       {"case_id": 1, "preview_revision": "r1"},
                                       optional={evidence_import.QUERY_TOOL})
    return prompt, lent, 4


SCENARIOS = {"window": window, "unavailable": unavailable, "rows": rows}


def run(name, port, files, node):
    prompt, lent, budget = SCENARIOS[name]()
    provider = OfficialReviewProvider({models._RECHECK: ("127.0.0.1", port)}, host.ReviewHost(files, node, PROFILE),
                                      wire.CHAT)
    provider.begin_decision()
    started = time.monotonic()
    try:
        answer = provider.review_counterparty(prompt, {}, None, (lambda: None), {"case_id": 1}, tools=lent,
                                              tool_budget=budget, answer_schema=SCHEMA,
                                              reasoning=wire.Reasoning(0, 0))
    except (models.ProviderError, TimeoutError, InterruptedError) as error:
        answer = None
        failure = type(error).__name__
    else:
        failure = None
    receipt = provider.official_review_receipt or {}
    turns = receipt.get("native_turns", [])
    report = {
        "scenario": name, "seconds": round(time.monotonic() - started, 1), "stage": provider.last_review_stage,
        "answered": isinstance(answer, dict) and answer.get("answer") in ANSWERS, "failure": failure,
        "tool_failure": provider.last_tool_failure, "paths": provider.last_review_paths and {
            key: value for key, value in provider.last_review_paths.items() if key != "native_turns"},
        "turns": len(turns), "withdrawn": [turn.get("withdrawn_because") for turn in turns],
        "window_tokens": [turn.get("window_tokens") for turn in turns],
        "calls": [{"tool": call["tool"], **{key: call["summary"][key]
                                           for key in ("refused", "withheld", "unavailable", "repeated")
                                           if key in call["summary"]},
                   "chars": call["result_chars"], "numbers": call["summary"].get("numbers")}
                  for call in receipt.get("tool_calls", [])],
        "tools_executed": receipt.get("tools_executed"), "tool_budget": receipt.get("tool_budget"),
        "answer_allowance_left": (wire.CONTEXT - 512 - turns[-1]["window_tokens"]) if turns and turns[-1].get(
            "window_tokens") is not None else None,
    }
    print(json.dumps(report, ensure_ascii=False))
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--device", default=None)
    parser.add_argument("--only", choices=sorted(SCENARIOS), action="append")
    arguments = parser.parse_args()
    files, node = os.environ.get("FUNDS_TRACE_REVIEW_FILES"), os.environ.get("FUNDS_TRACE_REVIEW_NODE")
    if not (files and node):
        raise SystemExit("FUNDS_TRACE_REVIEW_FILES and FUNDS_TRACE_REVIEW_NODE name the reviewed Harness and its Node")
    process, port = _serve(arguments.server, arguments.model, arguments.device)
    try:
        reports = [run(name, port, files, node) for name in arguments.only or SCENARIOS]
    finally:
        process.terminate()
        try:
            process.wait(30)
        except subprocess.TimeoutExpired:
            process.kill()
    sys.exit(0 if all(report["answered"] for report in reports) else 1)


if __name__ == "__main__":
    main()
