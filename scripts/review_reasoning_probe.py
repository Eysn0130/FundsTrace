"""Check on a real llama-server that a fixed reasoning allowance behaves as the review gate assumes.

The gate (app/services/official_review_gateway.py) grants a review turn `reasoning_budget_tokens` = N and
`max_tokens` = answer allowance + N, with the template's thinking switch on. That only works if the server

1. stops the reasoning at about N tokens and still writes the answer (never spends the answer's share);
2. keeps the answer inside the JSON schema although reasoning came first;
3. gives the same answer to the same request twice.

For each allowance this sends the same synthetic questions (temperature 0, the product's seed, no prompt
reuse) with a one-key answer schema, and reports per question the reasoning tokens (counted by the
server's own tokenizer), the answer tokens, the finish reason, whether the answer fits the schema and
the seconds taken. It exits 1 if any reply breaks 1 to 3. Allowance 0 is asked with thinking off, as the
product asks without reasoning, for comparison.

Synthetic prompts only. The reasoning text is counted and dropped; nothing is written but this report.

    python scripts/review_reasoning_probe.py --server /path/llama-server --model /path/Qwen3.5-9B-Q4_K_M.gguf \\
        --allowance 0 --allowance 256 --allowance 2048 --prompts 6 --threads 4
"""
import argparse
from http.client import HTTPConnection
import json
import subprocess
import sys
import time

from model_cache_probe import AFTER, SEED, _port, _prompt

ANSWER = 256
SCHEMA = {"type": "object", "properties": {"rows": {"type": "integer", "minimum": 0}}, "required": ["rows"],
          "additionalProperties": False}
# Tokens a server may still write to close a sentence after the allowance is reached.
SLACK = 64


def _post(port, route, body):
    connection = HTTPConnection("127.0.0.1", port, timeout=3600)
    connection.request("POST", route, body=json.dumps(body), headers={"Content-Type": "application/json"})
    response = connection.getresponse()
    data = response.read()
    if response.status != 200:
        raise SystemExit(f"{route} answered {response.status}")
    return json.loads(data)


def _ask(port, index, rows, allowance):
    body = {"model": "probe", "temperature": 0, "seed": SEED, "cache_prompt": False, "max_tokens": ANSWER + allowance,
            "chat_template_kwargs": {"enable_thinking": bool(allowance)}, "json_schema": SCHEMA,
            "messages": [{"role": "user", "content": _prompt(index, rows) + "只回答一个 JSON 对象，rows 的值为行数。"}]}
    if allowance:
        body["reasoning_budget_tokens"] = allowance
    started = time.monotonic()
    reply = _post(port, "/v1/chat/completions", body)
    seconds = round(time.monotonic() - started, 1)
    choice = reply["choices"][0]
    content = choice["message"].get("content") or ""
    reasoning = choice["message"].get("reasoning_content") or ""
    count = lambda text: len(_post(port, "/tokenize", {"content": text, "add_special": False})["tokens"]) if text else 0
    try:
        answer = json.loads(content)
        fits = type(answer) is dict and set(answer) == {"rows"} and type(answer["rows"]) is int and answer["rows"] >= 0
    except ValueError:
        fits = False
    return {"reasoning_tokens": count(reasoning), "answer_tokens": count(content),
            "completion_tokens": reply.get("usage", {}).get("completion_tokens"), "finish": choice.get("finish_reason"),
            "answer_fits_schema": fits, "seconds": seconds, "answer": content if fits else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--allowance", type=int, action="append", required=True, help="reasoning tokens; repeat to compare")
    parser.add_argument("--prompts", type=int, default=6)
    parser.add_argument("--rows", type=int, default=25, help="synthetic rows in each prompt")
    parser.add_argument("--context", type=int, default=32768)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    port = _port()
    command = [args.server, "--model", args.model, "--alias", "probe", "--port", str(port), "--threads", str(args.threads),
               "--host", "127.0.0.1", "--offline", "--no-webui", "--no-slots", "--parallel", "1", *AFTER,
               "--ctx-size", str(args.context), "--gpu-layers", "0", "--device", "none", "--log-disable"]
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    report, broken = {}, []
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
        for allowance in args.allowance:
            replies = [_ask(port, index, args.rows, allowance) for index in range(args.prompts)]
            again = [_ask(port, index, args.rows, allowance)["answer"] for index in range(args.prompts)]
            for index, reply in enumerate(replies):
                if reply["reasoning_tokens"] > allowance + (SLACK if allowance else 0):
                    broken.append((allowance, index, "reasoning_over_allowance"))
                if reply["finish"] != "stop" or not reply["answer_fits_schema"]:
                    broken.append((allowance, index, "answer_cut_or_outside_schema"))
                if reply["answer"] != again[index]:
                    broken.append((allowance, index, "answer_not_repeated"))
            report[str(allowance)] = [{key: value for key, value in reply.items() if key != "answer"} for reply in replies]
    finally:
        process.kill()
        process.wait(30)
    answers = {name: [reply["reasoning_tokens"] for reply in replies] for name, replies in report.items()}
    json.dump({"summary": {"holds": not broken, "broken": broken, "reasoning_tokens": answers}, "runs": report},
              sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
