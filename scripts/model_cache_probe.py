"""Measure what the llama-server prompt cache costs and whether switching it off changes any answer.

Starts the given server on one weight file twice, with the arguments named "before" and "after", sends the
same synthetic prompts to each (temperature 0, a fixed seed, no prompt reuse asked, as the product sends
them), and reports for each run the process memory after every answer and the SHA-256 of every answer.
Equal digests and a lower, flat memory curve are the evidence for the "after" arguments. `--variant`
adds further argument sets to compare with "before" (for example --variant "--ctx-checkpoints 0", which
changes answers and is therefore not used).

With --history the question is another one: does an answer depend on what the process answered before?
The product loads a model on demand and unloads it when idle, so the same question is sometimes answered
by a fresh process and sometimes after dozens of others. For each argument set every prompt is answered
four ways (a fresh process for each prompt; one process, in order; one process, in reverse order; one
process, in order, with a long unrelated conversation request between every two prompts, as the foreground
conversation shares the review model's process) and the four answers are compared prompt by prompt. An
argument set is fit for the product only if they agree. --only limits the run to the given prompt numbers
(the numbers of a full run, so the prompts are the same ones).

With --conversation-cache the conversation between prompts is asked as the Agent panel would ask it with its
prompt cache on: `cache_prompt` true, every turn opening with the same long fixed prefix (as the panel's system
prompt and tool definitions are the same from turn to turn) and ending in a different question. The review
prompts are still sent with `cache_prompt` false. The answers must then still agree four ways. Each such turn's
`timings.prompt_n` is reported, so that the run itself shows the cache was used (from the second turn only the
question is evaluated), and the process memory after every prompt of the "between" order.

--review-form product asks the review prompts in the product's review form: reasoning on with a budget of 2048
tokens, the answer held to a JSON schema, and 2048 more tokens of allowance. The default, plain, is the form
the probe has always used.

With --first the model is a first-answer model (d1-2B, D3-nano): those servers answer only the product's
/v1/systemone route, so each prompt is sent as the product sends a single-choice question (`state` the
material, one `choice` question with its criteria) and the server is started with the product's first-answer
batch sizes (the context in one batch). The answer compared is the server's whole reply for the question, its
choice and confidence together; the conversation between prompts is a long unrelated single-choice question.

Synthetic prompts only. Nothing is written but this report on standard output.

    python scripts/model_cache_probe.py --server /path/llama-server --model /path/Qwen3.5-9B-Q4_K_M.gguf \\
        --prompts 40 --context 32768 --threads 4
    python scripts/model_cache_probe.py --server ... --model ... --prompts 16 --rows 25 --answer 32 \\
        --history --variant "--ctx-checkpoints 0"
    python scripts/model_cache_probe.py --server ... --model ... --rows 25 --answer 32 \\
        --only 0,3,5,8,11,14,17,20,23,26 --history --variant "--ctx-checkpoints 0"
"""
import argparse
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
import socket
import subprocess
import sys
import time

BEFORE = ("--no-cache-prompt",)
AFTER = ("--no-cache-prompt", "--cache-ram", "0", "--ctx-checkpoints", "32", "--fit", "off")
SEED = 20261122


def _memory(pid):
    """Resident memory in MiB of a process and the processes it started (a launcher may wrap the server)."""
    if os.name == "nt":
        script = (f"$ids = @({pid}) + @(Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid}' | "
                  "ForEach-Object { $_.ProcessId }); ($ids | ForEach-Object { (Get-Process -Id $_).WorkingSet64 } | "
                  "Measure-Object -Sum).Sum")
        out = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, check=True).stdout
        return int(float(out.strip())) // (1024 * 1024)
    children = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    out = subprocess.run(["ps", "-o", "rss=", "-p", ",".join([str(pid), *children])], capture_output=True, text=True,
                         check=True).stdout
    return sum(int(line) for line in out.split()) // 1024


def _port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _prompt(index, size):
    """A different synthetic ledger question each time, about `size` rows long."""
    rows = "\\n".join(f"第{row}行 合成账号 SYN-{index:03d}-{row:04d} 金额 {(index * 37 + row * 11) % 9000 + 1}.00 方向 {'借' if (row + index) % 2 else '贷'}"
                     for row in range(size))
    return f"以下是合成流水，第 {index} 题。\\n{rows}\\n请只回答：这些合成行里借方共有几行？"


# The Agent panel's turns open with about 10K tokens that never change (system prompt and tool definitions).
_PREFIX = "\n".join(f"固定说明第{line}条：合成工具 tool_{line:03d} 的用途、参数与返回格式，用于虚构的文件、日程与检索任务，"
                    f"参数 a{line}、b{line}、c{line} 均为字符串，返回一段 JSON。" for line in range(220))


def _cached_conversation(turn):
    """A conversation as the panel sends it with its cache on: the same long prefix, then this turn's question."""
    return [{"role": "system", "content": _PREFIX},
            {"role": "user", "content": f"第 {turn} 轮：请用一句话说明 tool_{turn % 220:03d} 的用途。"}]


def _conversation(turn):
    """A long synthetic conversation unrelated to the ledger prompts, different at each turn."""
    lines = "\n".join(f"第{line}段：合成说明 {turn}-{line}，讨论一份虚构的出行安排、天气与会议日程，"
                      f"共 {(turn * 13 + line * 7) % 97 + 3} 项。" for line in range(160))
    return [{"role": "user", "content": "请阅读下面的合成说明。\n" + lines},
            {"role": "assistant", "content": "已阅读。"},
            {"role": "user", "content": f"用一句话概括第 {turn % 160} 段。"}]


CHOICES = {"A": "借方行数不超过一半", "B": "借方行数超过一半", "NONE": "无法判断"}


def _systemone(port, state, question):
    """A single-choice question as the product's first answers send it (desktop_model_trial.single_choice)."""
    body = {"state": state, "questions": {"choice": {"type": "choice", "instructions": question, "criteria": CHOICES}}}
    connection = HTTPConnection("127.0.0.1", port, timeout=1800)
    connection.request("POST", "/v1/systemone", body=json.dumps(body, ensure_ascii=False).encode(),
                       headers={"Content-Type": "application/json"})
    response = connection.getresponse()
    data = response.read()
    if response.status != 200:
        raise SystemExit(f"a request answered {response.status}")
    return json.dumps(json.loads(data).get("answers"), sort_keys=True, ensure_ascii=False)


_ANSWER_SCHEMA = {"type": "object", "properties": {"debit_rows": {"type": "integer"}}, "required": ["debit_rows"],
                  "additionalProperties": False}
_REASONING = 2048


def _ask(port, messages, answer, first=False, cache=False, form="plain", timings=None):
    if first:
        text = "\n".join(message["content"] for message in messages if message["role"] == "user")
        return _systemone(port, text, "借方行数是否超过一半？")
    body = {"model": "probe", "temperature": 0, "seed": SEED, "cache_prompt": cache, "max_tokens": answer,
            "chat_template_kwargs": {"enable_thinking": False}, "messages": messages}
    if form == "product":
        # As official_review_wire sends a review turn with reasoning and a schema-held answer.
        body.update({"chat_template_kwargs": {"enable_thinking": True}, "reasoning_budget_tokens": _REASONING,
                     "json_schema": _ANSWER_SCHEMA, "max_tokens": answer + _REASONING})
    connection = HTTPConnection("127.0.0.1", port, timeout=1800)
    connection.request("POST", "/v1/chat/completions", body=json.dumps(body), headers={"Content-Type": "application/json"})
    response = connection.getresponse()
    data = response.read()
    if response.status != 200:
        raise SystemExit(f"a request answered {response.status}")
    reply = json.loads(data)
    if timings is not None:
        timings.append({key: reply.get("timings", {}).get(key) for key in ("prompt_n", "prompt_ms", "cache_n")})
    return reply["choices"][0]["message"].get("content") or ""


def _run(args, extra, prompts, *, between=False):
    """Answer prompts 0..prompts-1 in one process, or exactly the indexes of a sequence, in its order.
    With `between` a long unrelated conversation request is answered between every two prompts."""
    order = list(range(prompts)) if isinstance(prompts, int) else list(prompts)
    port = _port()
    command = [args.server, "--model", args.model, "--alias", "probe", "--port", str(port), "--threads", str(args.threads),
               "--host", "127.0.0.1", "--offline", "--no-webui", "--no-slots", "--parallel", "1", *extra,
               "--ctx-size", str(args.context), "--gpu-layers", "0", "--device", "none", "--log-disable"]
    if args.first:
        # model_runtime.PARAMETERS["first"]: a first-answer model evaluates a whole prompt in one batch.
        command += ["--batch-size", str(args.context), "--ubatch-size", str(args.context)]
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 300
        while True:
            try:
                connection = HTTPConnection("127.0.0.1", port, timeout=2)
                connection.request("GET", "/health")
                if connection.getresponse().status == 200:
                    break
            except OSError:
                pass
            if process.poll() is not None or time.monotonic() > deadline:
                raise SystemExit("the server did not start with: " + " ".join(extra))
            time.sleep(0.5)
        memory, digests, seconds, conversation = [_memory(process.pid)], [], [], []
        for position, index in enumerate(order):
            if between and position:
                if args.conversation_cache:
                    _ask(port, _cached_conversation(index), 64, args.first, cache=True, timings=conversation)
                else:
                    _ask(port, _conversation(index), 64, args.first)
            started = time.monotonic()
            content = _ask(port, [{"role": "user", "content": _prompt(index, args.rows)}], args.answer, args.first,
                           form=args.review_form)
            digests.append(sha256(content.encode()).hexdigest())
            seconds.append(round(time.monotonic() - started, 1))
            memory.append(_memory(process.pid))
        return memory, digests, seconds, conversation
    finally:
        process.kill()
        process.wait(30)


def _history(args, extra):
    """The digests of each prompt's answer: from a fresh process, from one process in order, in reverse, and
    in order with a long conversation request between every two prompts."""
    indexes = _indexes(args)
    fresh = [_run(args, extra, [index])[1][0] for index in indexes]
    forward_memory, forward, _, _ = _run(args, extra, indexes)
    _, backward, _, _ = _run(args, extra, indexes[::-1])
    backward = backward[::-1]
    between_memory, between, _, conversation = _run(args, extra, indexes, between=True)
    ways = {"fresh": fresh, "forward": forward, "backward": backward, "between": between}
    differing = [index for position, index in enumerate(indexes)
                 if len({answers[position] for answers in ways.values()}) != 1]
    compared = {f"fresh_vs_{name}": sum(a != b for a, b in zip(fresh, answers))
                for name, answers in ways.items() if name != "fresh"}
    return {"arguments": list(extra), "prompts": indexes, "independent_of_history": not differing,
            "prompts_differing": differing, **compared, "memory_mib_forward": forward_memory,
            "memory_mib_between": between_memory, "conversation_timings": conversation,
            "answers_sha256_fresh": fresh}


def _indexes(args):
    if not args.only:
        return list(range(args.prompts))
    indexes = [int(part) for part in args.only.split(",")]
    if len(set(indexes)) != len(indexes) or min(indexes) < 0:
        raise SystemExit("--only takes distinct prompt numbers from 0")
    return indexes


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--prompts", type=int, default=40)
    parser.add_argument("--rows", type=int, default=60, help="synthetic rows in each prompt")
    parser.add_argument("--answer", type=int, default=48, help="most tokens of an answer")
    parser.add_argument("--context", type=int, default=32768)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--variant", action="append", default=[],
                        help='further arguments to add to "before" and compare, for example "--ctx-checkpoints 0"')
    parser.add_argument("--only", help="comma-separated prompt numbers to ask instead of 0..prompts-1 (with --history)")
    parser.add_argument("--first", action="store_true",
                        help="a first-answer model: ask through /v1/systemone with the product's first-answer batch sizes "
                             "(use --context 8192, the first answers' context)")
    parser.add_argument("--conversation-cache", action="store_true",
                        help="with --history, ask the conversation between prompts as the Agent panel would with its prompt "
                             "cache on (cache_prompt true, the same long prefix every turn); review prompts keep it off")
    parser.add_argument("--review-form", choices=("plain", "product"), default="plain",
                        help="product: review prompts with reasoning (budget 2048), a JSON-schema answer and 2048 more tokens")
    parser.add_argument("--history", action="store_true",
                        help="check that each answer is the same from a fresh process, in order, in reverse order and in "
                             "order with a long conversation request between every two prompts")
    args = parser.parse_args()
    if args.conversation_cache and (args.first or not args.history):
        raise SystemExit("--conversation-cache is for --history with the conversation model, not --first")
    report = {}
    if args.history:
        sets = [("after", AFTER)] + [(text, (*BEFORE, "--cache-ram", "0", "--fit", "off", *text.split())) for text in args.variant]
        for name, extra in sets:
            report[name] = _history(args, extra)
        fresh = {name: run["answers_sha256_fresh"] for name, run in report.items()}
        # The cache was used only if, after the first turn, a conversation evaluated little more than its question.
        cache_used = {name: (lambda turns: bool(turns) and len(turns) > 1 and all(
            (turn["prompt_n"] or 0) * 4 < (turns[0]["prompt_n"] or 0) for turn in turns[1:]))(run["conversation_timings"])
            for name, run in report.items()} if args.conversation_cache else None
        summary = {"prompts": _indexes(args), "conversation_cache": args.conversation_cache, "review_form": args.review_form, "conversation_cache_used": cache_used, "independent_of_history": {name: run["independent_of_history"] for name, run in report.items()},
                   "prompts_differing": {name: run["prompts_differing"] for name, run in report.items()},
                   "fresh_answers_differing_from_after": {name: sum(a != b for a, b in zip(fresh["after"], digests))
                                                          for name, digests in fresh.items() if name != "after"}}
        json.dump({"summary": summary, "runs": report}, sys.stdout, indent=1)
        sys.stdout.write("\n")
        return 0 if all(summary["independent_of_history"].values()) and cache_used is None or all((cache_used or {}).values()) \
            and all(summary["independent_of_history"].values()) else 1
    variants = [("before", BEFORE), ("after", AFTER)] + [(text, (*BEFORE, *text.split())) for text in args.variant]
    for name, extra in variants:
        memory, digests, seconds, _ = _run(args, extra, args.prompts)
        report[name] = {"arguments": list(extra), "memory_mib_after_load": memory[0], "memory_mib_after_each": memory[1:],
                        "memory_mib_growth": memory[-1] - memory[0], "memory_mib_peak": max(memory),
                        "seconds_each": seconds, "answers_sha256": digests}
    same = report["before"]["answers_sha256"] == report["after"]["answers_sha256"]
    differing = {name: sum(a != b for a, b in zip(report["before"]["answers_sha256"], run["answers_sha256"]))
                 for name, run in report.items() if name != "before"}
    summary = {"prompts": args.prompts, "answers_identical": same, "answers_differing": differing,
               "growth_mib": {name: run["memory_mib_growth"] for name, run in report.items()},
               "peak_mib": {name: run["memory_mib_peak"] for name, run in report.items()}}
    json.dump({"summary": summary, "runs": report}, sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
