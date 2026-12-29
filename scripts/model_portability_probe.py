"""Does a model answer the same on another computer?

Asks one file of synthetic questions under several start-ups of the pinned llama-server and reports, against
the first start-up, how far the answers moved: other thread counts (`--threads`, `--threads-batch`), other
processor libraries (`--variant haswell` keeps only that ggml-cpu file), a display adapter (`--device`), or
another machine's saved report (`--against`). Everything else is the product's own command line.

First-answer models are asked through /v1/systemone and compared by option and log-odds of the confidence;
the review model through /v1/chat/completions (greedy, the product's seed) and compared token by token.
Synthetic questions only: the report holds no question text, but a digest per token, from which an answer can be
looked up word by word.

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
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time

SEED = 20261122
RECHECK = "qwen35-9b"
ROLES = ("d1-2b", "d3-nano", RECHECK)


def _product():
    """The product's own start parameters, or their copy beside this script on a machine without the source."""
    saved = Path(__file__).with_name("parameters.json")
    if saved.is_file():
        return json.loads(saved.read_text("utf-8"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.services import model_runtime, qwen_device

    return {**{key: list(value) for key, value in model_runtime.PARAMETERS.items()}, "library": qwen_device.LIBRARY}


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
    """`threads[/batch threads][:variant][+further server arguments]`"""

    def __init__(self, text):
        self.name = text
        text, _, further = text.partition("+")
        self.further = further.split()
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
    recheck, product = args.role == RECHECK, _product()
    settings = list(product["recheck" if recheck else "common"])
    settings.remove("--log-disable")
    # b12548 can hide the layer placement at default verbosity. Collect it
    # only in this temporary synthetic probe, never the product server.
    settings.extend(("--verbosity", "4", "--log-colors", "off"))
    if "--threads" in settings:  # `run` names the counts
        at = settings.index("--threads")
        del settings[at:at + 2]
    if args.device:
        settings[settings.index("--device") + 1] = args.device
        settings[settings.index("--gpu-layers") + 1] = str(args.layers)
    port = _port()
    command = [str(server), "--model", args.model, "--alias", args.role, "--port", str(port), "--threads", str(run.threads)]
    if run.batch:
        command += ["--threads-batch", str(run.batch)]
    command += settings
    if not recheck:
        command += product["first"]
    command += run.further
    log = open(Path(scratch) / "server.log", "wb")
    environment = {**os.environ, "LD_LIBRARY_PATH": str(server.parent), "DYLD_LIBRARY_PATH": str(server.parent)}
    if args.device and (library := server.with_name(product["library"])).is_file():
        environment["GGML_BACKEND_PATH"] = str(library)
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
            process.wait(30)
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


def _review(port, role, packet, tokens=0):
    """The product's direct question, one option and a confidence as constrained JSON. With `tokens`, up to three
    sentences of grounds come first, as in an investigation, where a longer text has more places to part."""
    question = packet["questions"]["choice"]
    options = "\n".join(f"{code}：{label}" for code, label in question["criteria"].items())
    state = packet["state"] if isinstance(packet["state"], str) else json.dumps(packet["state"], ensure_ascii=False)
    text = f"{state}\n\n{question['instructions']}\n选项：\n{options}\n"
    body = {"model": role, "temperature": 0, "seed": SEED, "cache_prompt": False, "max_tokens": tokens or 64,
            "logprobs": True, "top_logprobs": 2, "chat_template_kwargs": {"enable_thinking": False}}
    if tokens:
        text += ("先用不超过三句话写出所依据的原格和排除其他选项的理由，"
                 "最后单独一行写 JSON：{\"choice\": 选项代号, \"confidence\": 0 到 1}。")
    else:
        text += "只回答一个 JSON 对象，choice 的值为选项代号，confidence 为 0 到 1 的把握度。"
        body["json_schema"] = {
            "type": "object", "required": ["choice", "confidence"], "additionalProperties": False,
            "properties": {"choice": {"type": "string", "enum": list(question["criteria"])},
                           "confidence": {"type": "number", "minimum": 0, "maximum": 1}}}
    reply = _post(port, "/v1/chat/completions", {**body, "messages": [{"role": "user", "content": text}]})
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
    speed = reply.get("timings") or {}
    return {"read_per_second": speed.get("prompt_per_second"), "write_per_second": speed.get("predicted_per_second"),
            "verdict": verdict, "sha256": sha256(content.encode()).hexdigest()[:16], "trail": trail,
            "prompt_tokens": reply["usage"]["prompt_tokens"]}


def _odds(value):
    value = min(max(float(value), 1e-9), 1 - 1e-9)
    return math.log(value / (1 - value))


def compare(role, base, other):
    """How far `other` moved from `base`, question by question."""
    shared = [key for key in base if key in other]
    if role == RECHECK:
        same, unread, turned, moved, first, drift, leads = 0, 0, [], [], [], 0.0, []
        for key in shared:
            a, b = base[key], other[key]
            same += a["sha256"] == b["sha256"] and a["trail"] == b["trail"]
            if a["verdict"] is None or b["verdict"] is None:
                unread += 1
            elif a["verdict"]["choice"] != b["verdict"]["choice"]:
                turned.append([key, a["verdict"]["confidence"], b["verdict"]["confidence"]])
            elif a["verdict"] != b["verdict"]:
                moved.append([key, a["verdict"]["confidence"], b["verdict"]["confidence"]])
            cut = next((n for n, (x, y) in enumerate(zip(a["trail"], b["trail"])) if x[0] != y[0]), None)
            for x, y in list(zip(a["trail"], b["trail"]))[:cut]:
                drift = max(drift, abs(x[1] - y[1]))
            if cut is not None:
                first.append(cut)
                leads.append(round(a["trail"][cut][2] or 0, 4))
        return {"questions": len(shared), "bit_identical": same, "no_verdict": unread, "other_choice": turned,
                "other_confidence": moved, "text_parted_at": first,
                "lead_where_parted": leads, "max_logprob_drift_before": drift}
    moved = [abs(_odds(base[k]["confidence"]) - _odds(other[k]["confidence"])) for k in shared]
    plain = [abs(base[k]["confidence"] - other[k]["confidence"]) for k in shared]
    return {"questions": len(shared), "bit_identical": sum(base[k] == other[k] for k in shared),
            "other_choice": [k for k in shared if base[k]["choice"] != other[k]["choice"]],
            "max_confidence_drift": max(plain, default=0), "max_log_odds_drift": max(moved, default=0),
            "mean_log_odds_drift": sum(moved) / len(moved) if moved else 0}


def _child_cpu():
    times = os.times()
    return times.children_user + times.children_system


def _child_peak():
    # The largest child reaped so far, NOT a difference between runs or
    # the sum of model sizes. Use one --run per process to isolate it.
    if sys.platform in ("linux", "darwin"):
        import resource
        peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        return peak if sys.platform == "darwin" else peak * 1024
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", required=True)
    parser.add_argument("--role", required=True, choices=ROLES)
    parser.add_argument("--model", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--built-in", action="store_true", help="Synthetic questions from the first-model self check")
    source.add_argument("--questions", help='a JSON list of {"id", "packet"}')
    parser.add_argument("--run", action="append", required=True, help="threads[/batch threads][:processor library][+server arguments]")
    parser.add_argument("--rounds", type=int, choices=range(1, 21), default=1,
                        help="Repeat the same independent question set on one loaded process")
    parser.add_argument("--first", type=int, default=0, help="ask only this many questions")
    parser.add_argument("--skip", type=int, default=0, help="leave out this many questions at the start")
    parser.add_argument("--reasoned", type=int, default=0, help="the review model: ask this many again for grounds first")
    parser.add_argument("--tokens", type=int, default=320, help="most tokens of an answer with grounds")
    parser.add_argument("--device", help="a display adapter's name, for example Vulkan0")
    parser.add_argument("--layers", type=int, default=24)
    parser.add_argument("--minutes", type=float, default=0, help="start no further run after this long")
    parser.add_argument("--against", action="append", default=[], help="another machine's report")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    if args.built_in:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from app.services.answer_check import QUESTIONS
        questions = [{"id": f"synthetic-{n}", "packet": item} for n, item in enumerate(QUESTIONS, 1)]
    else:
        questions = json.loads(Path(args.questions).read_text("utf-8"))
    questions = questions[args.skip:]
    questions = questions[:args.first] if args.first else questions
    began = time.monotonic()
    report = {"role": args.role, "machine": platform.platform(), "processor": platform.processor() or platform.machine(), "runs": {}}
    base = None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        for run in map(Run, args.run):
            if args.minutes and time.monotonic() - began > args.minutes * 60:
                print(f"{args.role} {run.name}: not run, out of time", flush=True)
                continue
            cpu = _child_cpu()
            launch = time.monotonic()
            process, port, loaded = _start(args, run, scratch)
            if process is None:
                print(f"{args.role} {run.name}: did not start: {loaded[-300:]}", flush=True)
                continue
            started = time.monotonic()
            try:
                ask = _review if args.role == RECHECK else _first
                answers, timings = {}, {}
                for repeat in range(args.rounds):
                    suffix = "" if not repeat else f"@{repeat+1}"
                    for item in questions:
                        key = item["id"] + suffix
                        stamp = time.monotonic()
                        answers[key] = ask(port, args.role, item["packet"])
                        timings[key] = round(time.monotonic() - stamp, 6)
                    for item in questions[:args.reasoned if args.role == RECHECK else 0]:
                        key = item["id"] + "+" + suffix
                        stamp = time.monotonic()
                        answers[key] = _review(port, args.role, item["packet"], args.tokens)
                        timings[key] = round(time.monotonic() - stamp, 6)
                finished = time.monotonic()
            finally:
                process.kill()
                process.wait(30)
            # Keep cold load, per-question wall time, and actual offload
            # separate. Requesting a GPU does not demonstrate it was used.
            seconds = round(finished - started, 3)
            log = (Path(scratch) / "server.log").read_text("utf-8", "replace")
            offloaded = re.findall(r"offloaded (\d+)/(\d+) layers to GPU", log)
            report["runs"][run.name] = {"loaded": loaded, "seconds": seconds, "answers": answers,
                "load_seconds": round(started - launch, 6), "question_seconds": timings,
                "child_cpu_seconds": round(_child_cpu() - cpu, 6) if os.name == "posix" else None,
                "child_rss_high_water_bytes": _child_peak(),
                "requested_device": args.device or "none", "requested_layers": args.layers if args.device else 0,
                "actual_layers": list(map(int, offloaded[-1])) if offloaded else None}
            base = base or answers
            if args.role == RECHECK:
                read, write = (statistics.median(answer[key] or 0 for answer in answers.values())
                               for key in ("read_per_second", "write_per_second"))
                print(f"{args.role} {run.name}: tokens per second read {read:.1f}, written {write:.2f}")
            print(f"{args.role} {run.name} {loaded} {seconds}s {json.dumps(compare(args.role, base, answers))}", flush=True)
    for path in args.against if base else ():
        other = json.loads(Path(path).read_text("utf-8"))
        for name, run in other["runs"].items():
            print(f"{args.role} against {path} {name}: {json.dumps(compare(args.role, base, run['answers']))}", flush=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False), "utf-8")


if __name__ == "__main__":
    main()
