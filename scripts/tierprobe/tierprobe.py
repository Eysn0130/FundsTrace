"""Standalone copy of scripts/review_tier_probe.py for a machine without the repository: same request fields,
order and values as official_review_wire.forwarded_request for a review without tools (checked against it
on the development machine); synthetic-free, it reads the bank through test64.recover()."""
import collections, hashlib, importlib.util, json, socket, statistics, subprocess, sys, time
from http.client import HTTPConnection
from pathlib import Path
P = json.loads(Path(__file__).with_name("product.json").read_text())
def post(port, route, body, timeout=3600):
    c = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request("POST", route, body=body if isinstance(body, bytes) else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        r = c.getresponse(); d = r.read()
        if r.status != 200: raise SystemExit(route + " " + str(r.status))
        return d
    finally: c.close()
def body(prompt, schema, answer, tier):
    b = {"model": P["role"], "stream": True, "store": False, "max_tokens": answer, "messages": [{"role": "user", "content": prompt}],
         "temperature": 0, "seed": P["seed"], "cache_prompt": False, "chat_template_kwargs": P["thinking_off"]}
    if tier:
        b["reasoning_budget_tokens"] = tier; b["max_tokens"] += tier; b["chat_template_kwargs"] = {"enable_thinking": True}
    b["json_schema"] = schema
    return json.dumps(b, ensure_ascii=False, separators=(",", ":")).encode()
def classify(raw, options, gold):
    parts, named, done, finish = [], False, 0, []
    try:
        for line in raw.splitlines():
            line = line.strip()
            if not line or line == b":": continue
            if line == b"data: [DONE]": done += 1; continue
            f = json.loads(line[5:])
            if "model" in f:
                if f["model"] != P["role"]: return "invalid"
                named = True
            for ch in f.get("choices", []):
                parts.append(ch["delta"].get("content") or "")
                if ch.get("finish_reason"): finish.append(ch["finish_reason"])
        a = json.loads("".join(parts))
    except Exception: return "invalid"
    if not (named and done == 1 and finish == ["stop"]) or not isinstance(a, dict) or list(a) != ["choice"] or a["choice"] not in options: return "invalid"
    return "correct" if a["choice"] == gold else "abstain" if a["choice"] == "NONE" else "wrong"
def main(bank, server, model, threads, out, tiers):
    spec = importlib.util.spec_from_file_location("bank", bank); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    tasks = [t for t in m.recover() if t[0] == "dev"]
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    proc = subprocess.Popen([server, "--model", model, "--alias", P["role"], "--port", str(port), "--threads", str(threads), *P["recheck_parameters"]],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    summary = {}
    try:
        for _ in range(600):
            try:
                c = HTTPConnection("127.0.0.1", port, timeout=2); c.request("GET", "/health")
                if c.getresponse().status == 200: break
            except OSError: pass
            time.sleep(0.5)
        for tier in tiers:
            f = out / f"tier-{tier}.jsonl"
            rows = [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
            done = {r["digest"] for r in rows}
            for label, band, gold, prompt, schema, dig in tasks:
                if dig in done: continue
                t0 = time.monotonic()
                n = len(json.loads(post(port, "/tokenize", {"content": prompt, "add_special": False, "parse_special": False}))["tokens"])
                answer = P["context"] - n - P["template_allowance"]
                st = "over_budget" if answer < P["predict"] else classify(post(port, "/v1/chat/completions", body(prompt, schema, answer, tier)), schema["properties"]["choice"]["enum"], gold)
                r = {"digest": dig, "band": band, "tier": tier, "status": st, "seconds": round(time.monotonic() - t0, 1), "prompt_tokens": n}
                with f.open("a", encoding="ascii") as fp: fp.write(json.dumps(r) + "\n")
                rows.append(r); print(tier, len(rows), st, r["seconds"], flush=True)
            summary[tier] = {"n": len(rows), **collections.Counter(r["status"] for r in rows), "median_s": statistics.median(r["seconds"] for r in rows), "max_s": max(r["seconds"] for r in rows),
                             "wrong": [r["digest"][:12] for r in rows if r["status"] == "wrong"]}
    finally: proc.kill(); proc.wait(30)
    print(json.dumps(summary, indent=1))
if __name__ == "__main__":
    a = sys.argv; main(a[1], a[2], a[3], int(a[4]), a[5], [int(x) for x in a[6].split(",")])
