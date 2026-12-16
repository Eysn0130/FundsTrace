"""Measure what the llama-server prompt cache costs and whether switching it off changes any answer.

Starts the given server on one weight file twice, with the arguments named "before" and "after", sends the
same synthetic prompts to each (temperature 0, a fixed seed, no prompt reuse asked, as the product sends
them), and reports for each run the process memory after every answer and the SHA-256 of every answer.
Equal digests and a lower, flat memory curve are the evidence for the "after" arguments. `--variant`
adds further argument sets to compare with "before" (for example --variant "--ctx-checkpoints 0", which
changes answers and is therefore not used).

Synthetic prompts only. Nothing is written but this report on standard output.

    python scripts/model_cache_probe.py --server /path/llama-server --model /path/Qwen3.5-9B-Q4_K_M.gguf \\
        --prompts 40 --context 32768 --threads 4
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


def _run(args, extra, prompts):
    port = _port()
    command = [args.server, "--model", args.model, "--alias", "probe", "--port", str(port), "--threads", str(args.threads),
               "--host", "127.0.0.1", "--offline", "--no-webui", "--no-slots", "--parallel", "1", *extra,
               "--ctx-size", str(args.context), "--gpu-layers", "0", "--device", "none", "--log-disable"]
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
        memory, digests, seconds = [_memory(process.pid)], [], []
        for index in range(prompts):
            body = {"model": "probe", "temperature": 0, "seed": SEED, "cache_prompt": False, "max_tokens": args.answer,
                    "chat_template_kwargs": {"enable_thinking": False},
                    "messages": [{"role": "user", "content": _prompt(index, args.rows)}]}
            started = time.monotonic()
            connection = HTTPConnection("127.0.0.1", port, timeout=1800)
            connection.request("POST", "/v1/chat/completions", body=json.dumps(body), headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            data = response.read()
            if response.status != 200:
                raise SystemExit(f"request {index} answered {response.status}")
            content = json.loads(data)["choices"][0]["message"].get("content") or ""
            digests.append(sha256(content.encode()).hexdigest())
            seconds.append(round(time.monotonic() - started, 1))
            memory.append(_memory(process.pid))
        return memory, digests, seconds
    finally:
        process.kill()
        process.wait(30)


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
    args = parser.parse_args()
    report = {}
    variants = [("before", BEFORE), ("after", AFTER)] + [(text, (*BEFORE, *text.split())) for text in args.variant]
    for name, extra in variants:
        memory, digests, seconds = _run(args, extra, args.prompts)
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
