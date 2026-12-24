"""Does a model answer the same on another computer?

Asks one file of synthetic questions under several start-ups of the pinned llama-server and reports, against
the first start-up, how far the answers moved: other thread counts (`--threads`, `--threads-batch`), other
processor libraries (`--variant haswell` keeps only that ggml-cpu file), a display adapter (`--device`), or
another machine's saved report (`--against`). Everything else is the product's own command line.

First-answer models are asked through /v1/systemone and compared by option and log-odds of the confidence;
the review model through /v1/chat/completions (greedy, the product's seed) and compared token by token.
Synthetic questions only. The report holds options, numbers and digests, no question text.

    python scripts/model_portability_probe.py --server DIR/llama-server --role d1-2b --model d1-2B-Q4_K_M.gguf \\
        --questions questions.json --run 4 --run 8 --run 4:haswell --out report.json
"""
import argparse
from hashlib import sha256
from http.client import HTTPConnection
import json
import math
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import model_runtime  # noqa: E402

SEED = 20261122


def _port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _post(port, path, body):
    connection = HTTPConnection("127.0.0.1", port, timeout=1800)
    connection.request("POST", path, body=json.dumps(body, ensure_ascii=False).encode(),
                       headers={"Content-Type": "application/json"})
    response = connection.getresponse()
    data = response.read()
    if response.status != 200:
        raise SystemExit(f"a request answered {response.status}: {data[:200]!r}")
    return json.loads(data)


class Run:
    """`threads[/batch threads][:variant]`"""

    def __init__(self, text):
        self.name = text
        counts, _, self.variant = text.partition(":")
        threads, _, batch = counts.partition("/")
        self.threads, self.batch = int(threads), int(batch) if batch else None


def _directory(server, variant, scratch):
    if not variant:
        return server
    target = Path(scratch) / variant
    if not target.exists():
        target.mkdir()
        for entry in server.parent.iterdir():
            name = entry.name.lower()
            if entry.is_file() and ("ggml-cpu-" not in name or name.split("ggml-cpu-")[1].split(".")[0] == variant):
                shutil.copy2(entry, target / entry.name, follow_symlinks=True)
    return target / server.name


def _start(args, run, scratch):
    server = _directory(Path(args.server).resolve(), run.variant, scratch)
    recheck = args.role == model_runtime.RECHECK
    settings = list(model_runtime.PARAMETERS["recheck" if recheck else "common"])
    settings.remove("--log-disable")
    if args.device:
        settings[settings.index("--device") + 1] = args.device
        settings[settings.index("--gpu-layers") + 1] = str(args.layers)
    port = _port()
    command = [str(server), "--model", args.model, "--alias", args.role, "--port", str(port), "--threads", str(run.threads)]
    if run.batch:
        command += ["--threads-batch", str(run.batch)]
    command += settings
    if not recheck:
        command += model_runtime.PARAMETERS["first"]
    log = open(Path(scratch) / "server.log", "wb")
    environment = {**os.environ, "LD_LIBRARY_PATH": str(server.parent), "DYLD_LIBRARY_PATH": str(server.parent)}
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=server.parent, env=environment)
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
            process.kill()
            log.close()
            tail = (Path(scratch) / "server.log").read_bytes()[-1500:].decode("utf-8", "replace")
            return None, None, tail
        time.sleep(0.2)
    log.close()
    text = (Path(scratch) / "server.log").read_text("utf-8", "replace")
    loaded = [line.split("load_backend: loaded ")[1].split(" from ")[0] + " " + Path(line.strip().split()[-1]).name
              for line in text.splitlines() if "load_backend: loaded " in line]
    return process, port, loaded


def _first(port, role, packet):
    answer = _post(port, "/v1/systemone", packet)["answers"]["choice"]
    return {"choice": answer["choice"], "confidence": answer["confidence"], "probabilities": answer["probabilities"]}


def _review(port, role, packet, tokens):
    question = packet["questions"]["choice"]
    options = "\n".join(f"{code}：{label}" for code, label in question["criteria"].items())
    state = packet["state"] if isinstance(packet["state"], str) else json.dumps(packet["state"], ensure_ascii=False)
    text = (f"{state}\n\n{question['instructions']}\n{options}\n\n先逐条写出所依据的原格和排除其他选项的理由，"
            "最后单独一行写 JSON：{\"choice\": 选项代码, \"confidence\": 0 到 1}。")
    reply = _post(port, "/v1/chat/completions", {
        "model": role, "temperature": 0, "seed": SEED, "cache_prompt": False, "max_tokens": tokens, "logprobs": True,
        "top_logprobs": 2, "chat_template_kwargs": {"enable_thinking": False}, "messages": [{"role": "user", "content": text}]})
    choice = reply["choices"][0]
    steps = choice["logprobs"]["content"]
    # Per token: a short digest, its log-probability and its lead over the runner-up.
    trail = [[sha256(step["token"].encode("utf-8", "surrogatepass")).hexdigest()[:8], step["logprob"],
              step["top_logprobs"][0]["logprob"] - step["top_logprobs"][1]["logprob"] if len(step["top_logprobs"]) > 1 else None]
             for step in steps]
    content = choice["message"].get("content") or ""
    try:
        verdict = json.loads(content[content.rindex("{"):content.rindex("}") + 1])
        verdict = {"choice": verdict.get("choice"), "confidence": verdict.get("confidence")}
    except ValueError:
        verdict = None
    return {"verdict": verdict, "sha256": sha256(content.encode()).hexdigest()[:16], "trail": trail,
            "prompt_tokens": reply["usage"]["prompt_tokens"]}


def _odds(value):
    value = min(max(float(value), 1e-9), 1 - 1e-9)
    return math.log(value / (1 - value))


def compare(role, base, other):
    """How far `other` moved from `base`, question by question."""
    shared = [key for key in base if key in other]
    if role == model_runtime.RECHECK:
        same, verdicts, first, drift, leads = 0, 0, [], 0.0, []
        for key in shared:
            a, b = base[key], other[key]
            same += a["sha256"] == b["sha256"] and a["trail"] == b["trail"]
            verdicts += a["verdict"] == b["verdict"]
            cut = next((n for n, (x, y) in enumerate(zip(a["trail"], b["trail"])) if x[0] != y[0]), None)
            for x, y in list(zip(a["trail"], b["trail"]))[:cut]:
                drift = max(drift, abs(x[1] - y[1]))
            if cut is not None:
                first.append(cut)
                leads.append(round(a["trail"][cut][2] or 0, 4))
        return {"questions": len(shared), "bit_identical": same, "same_verdict": verdicts, "text_parted_at": first,
                "lead_where_parted": leads, "max_logprob_drift_before": drift}
    moved = [abs(_odds(base[k]["confidence"]) - _odds(other[k]["confidence"])) for k in shared]
    plain = [abs(base[k]["confidence"] - other[k]["confidence"]) for k in shared]
    return {"questions": len(shared), "bit_identical": sum(base[k] == other[k] for k in shared),
            "other_choice": [k for k in shared if base[k]["choice"] != other[k]["choice"]],
            "max_confidence_drift": max(plain, default=0), "max_log_odds_drift": max(moved, default=0),
            "mean_log_odds_drift": sum(moved) / len(moved) if moved else 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", required=True)
    parser.add_argument("--role", required=True, choices=model_runtime.ROLES)
    parser.add_argument("--model", required=True)
    parser.add_argument("--questions", required=True, help='a JSON list of {"id", "packet"}')
    parser.add_argument("--run", action="append", required=True, help="threads[/batch threads][:processor library]")
    parser.add_argument("--first", type=int, default=0, help="ask only this many questions")
    parser.add_argument("--tokens", type=int, default=160, help="most tokens of a review answer")
    parser.add_argument("--device", help="a display adapter's name, for example Vulkan0")
    parser.add_argument("--layers", type=int, default=24)
    parser.add_argument("--minutes", type=float, default=0, help="start no further run after this long")
    parser.add_argument("--against", action="append", default=[], help="another machine's report")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    questions = json.loads(Path(args.questions).read_text("utf-8"))
    questions = questions[:args.first] if args.first else questions
    began = time.monotonic()
    report = {"role": args.role, "machine": platform.platform(), "processor": platform.processor() or platform.machine(), "runs": {}}
    base = None
    with tempfile.TemporaryDirectory() as scratch:
        for run in map(Run, args.run):
            if args.minutes and time.monotonic() - began > args.minutes * 60:
                print(f"{args.role} {run.name}: not run, out of time", flush=True)
                continue
            process, port, loaded = _start(args, run, scratch)
            if process is None:
                print(f"{args.role} {run.name}: did not start: {loaded[-300:]}", flush=True)
                continue
            started = time.monotonic()
            try:
                answers = {item["id"]: _review(port, args.role, item["packet"], args.tokens) if args.role == model_runtime.RECHECK
                           else _first(port, args.role, item["packet"]) for item in questions}
            finally:
                process.kill()
                process.wait(30)
            seconds = round(time.monotonic() - started, 1)
            report["runs"][run.name] = {"loaded": loaded, "seconds": seconds, "answers": answers}
            base = base or answers
            print(f"{args.role} {run.name} {loaded} {seconds}s {json.dumps(compare(args.role, base, answers))}", flush=True)
    for path in args.against:
        other = json.loads(Path(path).read_text("utf-8"))
        for name, run in other["runs"].items():
            print(f"{args.role} against {path} {name}: {json.dumps(compare(args.role, base, run['answers']))}", flush=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False), "utf-8")


if __name__ == "__main__":
    main()
