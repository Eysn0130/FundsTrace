"""Compare reasoning tiers on the product's own review request, one question bank at a time.

The product asks the review model through the review gate (app/services/official_review_gateway.py): the
gate serializes the host's request itself (`official_review_wire.forwarded_request`), with temperature 0,
the product's seed, no prompt reuse, the answer schema, the answer allowance the gate measures
(context - prompt tokens - template allowance) and, for a turn with a reasoning allowance, that many
reasoning tokens on top. The model server runs with the product's own parameters
(`model_runtime.PARAMETERS["recheck"]`, a 32768-token context). This script sends exactly those bytes,
without the review host (which only relays them), so that a tier chosen here is the tier the product runs.

The questions come from a bank module given by --bank: a Python file with `recover()` returning tasks
(label, band, gold, prompt, schema, digest), as the import bank's test64.py does. Only --part questions
are asked (dev by default; a held-out part is for its owner's one final confirmation). Each answer is
classified correct, wrong, abstain (NONE) or invalid; nothing of a prompt or an answer is written, only
the question's digest, its band, the tier, the class, the seconds, the prompt tokens and the completion
tokens. With --compare, rows of an earlier run (test64.py's jsonl, keyed by digest) are compared per
question.

    python scripts/review_tier_probe.py --bank /path/test64.py --server /path/llama-server \\
        --model /path/Qwen3.5-9B-Q4_K_M.gguf --threads 4 --tier 0 --tier 256 --tier 2048 --out /path/out
    python scripts/review_tier_probe.py --make-bundle /path/folder   # for a machine without the application

The bank's dev questions are questions already seen: they choose a tier (and then a temperature), one factor at
a time; the chosen setting is confirmed once on the held-out questions, which stay untouched until then. Answers
are taken on the 16-core machine; the seconds and the final confirmation on the 8-core 16 GB acceptance machine
with the product's thread count, where at least part of the questions is asked again to check the answers agree
question by question (so a calibration must not sit at the edge). The rule is correctness first: fewer wrong
answers and more correct ones, then fewer abstentions, then time; a tier whose reasoning is cut off every time
is chosen only if its numbers are plainly better; of two tiers equally right the faster one.
"""
import argparse
import collections
import hashlib
import importlib
from http.client import HTTPConnection
import importlib.util
import json
from pathlib import Path
import socket
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
BUNDLE = "tier_bundle"


def _product():
    """The product's wire module and the numbers the gate and the runtime use.

    In a checkout they come from the application itself. On a measuring machine without the application's
    dependencies they come from a bundle this script wrote beside itself (--make-bundle): the wire module
    copied byte for byte (its SHA-256 is checked here against the one recorded when the bundle was made),
    and the constants and server parameters read from the application when the bundle was made.
    """
    if (HERE / BUNDLE / "product.json").exists():
        sys.path.insert(0, str(HERE))
        fixed = json.loads((HERE / BUNDLE / "product.json").read_text())
        source = (HERE / BUNDLE / "official_review_wire.py").read_bytes()
        if hashlib.sha256(source).hexdigest() != fixed["wire_sha256"]:
            raise SystemExit("the bundled wire module is not the one the bundle was made from")
        wire = importlib.import_module(BUNDLE + ".official_review_wire")
        return wire, fixed
    sys.path.insert(0, str(ROOT))
    from app.services import desktop_model_trial as models, model_runtime, official_review_wire as wire
    from app.services.official_review_gateway import _TEMPLATE_ALLOWANCE
    return wire, {"role": models._RECHECK, "context": models._CONTEXT, "predict": models._PREDICT,
                  "template_allowance": _TEMPLATE_ALLOWANCE, "recheck_parameters": list(model_runtime.PARAMETERS["recheck"]),
                  "seed": models._SEED, "thinking_off": models._THINKING_OFF,
                  "wire_sha256": hashlib.sha256(Path(wire.__file__).read_bytes()).hexdigest(),
                  "wire_path": wire.__file__}


def _make_bundle(folder):
    wire, fixed = _product()
    target = Path(folder) / BUNDLE
    target.mkdir(parents=True, exist_ok=True)
    (target / "__init__.py").write_text("")
    (target / "official_review_wire.py").write_bytes(Path(fixed.pop("wire_path")).read_bytes())
    # Only what the wire module imports from its sibling, with the application's own values.
    (target / "desktop_model_trial.py").write_text(
        "import json\n"
        f"_PREDICT = {fixed['predict']!r}\n_RECHECK = {fixed['role']!r}\n_SEED = {fixed['seed']!r}\n"
        f"_THINKING_OFF = {fixed['thinking_off']!r}\n"
        "def _json(value):\n    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))\n")
    (target / "product.json").write_text(json.dumps(fixed, ensure_ascii=False, indent=1))
    (Path(folder) / Path(__file__).name).write_bytes(Path(__file__).read_bytes())


def _bank(path):
    spec = importlib.util.spec_from_file_location("bank", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.recover()


def _port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _post(port, route, body, timeout=3600):
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("POST", route, body=body if isinstance(body, bytes) else json.dumps(body).encode(),
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        data = response.read()
        if response.status != 200:
            raise SystemExit(f"{route} answered {response.status}")
        return data
    finally:
        connection.close()


def _request(port, prompt, schema, tier):
    """The bytes the gate forwards for a review that offers no tool, and the measured allowances."""
    tokens = json.loads(_post(port, "/tokenize", {"content": prompt, "add_special": False, "parse_special": False}))["tokens"]
    answer = FIXED["context"] - len(tokens) - FIXED["template_allowance"]
    if answer < FIXED["predict"]:
        return None, len(tokens)
    # The pinned host's request, as the gate approves it (wire.approved_request) for a direct answer.
    approved = {"model": FIXED["role"], "stream": True, "store": False, "max_tokens": FIXED["predict"],
                "messages": [{"role": "user", "content": prompt}]}
    body, _ = wire.forwarded_request(approved, wire.CHAT, prompt, schema, answer_budget=answer, reasoning_tokens=tier)
    return body, len(tokens)


def _classify(raw, options, gold):
    try:
        stream, _ = wire.split_reasoning(raw)
        result = wire.terminal(stream, wire.CHAT)
    except Exception:  # noqa: BLE001 - any malformed stream is an invalid answer
        return "invalid", None
    try:
        answer = json.loads(result) if isinstance(result, str) else result
    except ValueError:
        return "invalid", None
    choice = answer.get("choice") if isinstance(answer, dict) and list(answer) == ["choice"] else None
    if choice not in options:
        return "invalid", None
    return ("correct" if choice == gold else "abstain" if choice == "NONE" else "wrong"), choice


def main():
    global wire, FIXED
    if len(sys.argv) == 3 and sys.argv[1] == "--make-bundle":
        return _make_bundle(sys.argv[2])
    wire, FIXED = _product()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bank", required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--tier", type=int, action="append", required=True, help="reasoning tokens; repeat")
    parser.add_argument("--part", default="dev")
    parser.add_argument("--out", required=True, help="a folder for this run's rows (resumed if present)")
    parser.add_argument("--compare", action="append", default=[], help="tier=path of an earlier run's jsonl rows")
    args = parser.parse_args()
    for tier in args.tier:
        if not 0 <= tier <= wire.REASONING_LIMIT:
            raise SystemExit("a tier is 0 to " + str(wire.REASONING_LIMIT))
    tasks = [task for task in _bank(args.bank) if task[0] == args.part]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    port = _port()
    command = [args.server, "--model", args.model, "--alias", FIXED["role"], "--port", str(port), "--threads",
               str(args.threads), *FIXED["recheck_parameters"]]
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    summary = {}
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
                raise SystemExit("the server did not start")
            time.sleep(0.5)
        for tier in args.tier:
            path = out / f"tier-{tier}.jsonl"
            rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
            done = {row["digest"] for row in rows}
            for label, band, gold, prompt, schema, digest in tasks:
                if digest in done:
                    continue
                options = schema["properties"]["choice"]["enum"]
                started = time.monotonic()
                body, prompt_tokens = _request(port, prompt, schema, tier)
                if body is None:
                    status, completion = "over_budget", None
                else:
                    raw = _post(port, "/v1/chat/completions", body)
                    status, _ = _classify(raw, options, gold)
                    completion = None
                row = {"digest": digest, "band": band, "tier": tier, "status": status,
                       "seconds": round(time.monotonic() - started, 1), "prompt_tokens": prompt_tokens,
                       "completion_tokens": completion}
                with path.open("a", encoding="ascii") as stream:
                    stream.write(json.dumps(row) + "\n")
                rows.append(row)
            counts = collections.Counter(row["status"] for row in rows)
            summary[str(tier)] = {"questions": len(rows), **counts,
                                  "median_seconds": statistics.median(row["seconds"] for row in rows) if rows else None,
                                  "max_seconds": max((row["seconds"] for row in rows), default=None)}
    finally:
        process.kill()
        process.wait(30)
    compared = {}
    for item in args.compare:
        tier, _, earlier = item.partition("=")
        theirs = {row[0]: row[2] for row in (json.loads(line) for line in Path(earlier).read_text().splitlines())}
        ours = {row["digest"]: row for row in (json.loads(line) for line in (out / f"tier-{tier}.jsonl").read_text().splitlines())}
        differing = [{"digest": digest[:12], "prompt_tokens": row["prompt_tokens"], "ours": row["status"],
                      "theirs": theirs[digest]} for digest, row in ours.items()
                     if digest in theirs and theirs[digest] != row["status"]]
        compared[tier] = {"compared": len(set(ours) & set(theirs)), "differing": differing}
    wrong = {tier: [row["digest"][:12] for row in (json.loads(line) for line in (out / f"tier-{tier}.jsonl").read_text().splitlines())
                    if row["status"] == "wrong"] for tier in summary}
    json.dump({"part": args.part, "wire_sha256": FIXED["wire_sha256"], "tiers": summary, "wrong_digests": wrong,
               "compared": compared}, sys.stdout, indent=1)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
