# FT25-DSH-1800 · Cloud 2 replay and independent acceptance

Source `Eysn0130/FundsTrace@684989fb989ea63aede81f09e6a9888ba464d489`, [transport.json](../transport.json), SHA-256 `7caef457718bab24ea328515fe232b5437d65e6db34ff1cae9cc39b0ffd7efb6`. Exactly two public synthetic **development** failures. Use the archived trace first. No trial, answer file, privilege, live case or external provider is needed.

|case|original UTF-8 bytes|full /v1/systemone SHA-256|chats / results returned|elapsed s|
|---|---:|---|---:|---:|
|window|1297|`ca24d790f473b9e95fc165d7312c664386d44502763e97de2d8732ad64795911`|6 / 4|1801.70|
|issuer|1968|`3c4ba5dbf19a379365449ea0c69ceb6e746f87ca401983b5fabfdcd10a412fad`|4 / 2|1802.88|

## Reconstruct and check without inference

From the pinned source root with the [Phase Two dependencies](../README.md), run the following. Keep the string bytes verbatim. Parsing and reserializing the inner JSON can change the packet. Reconstructed CSVs come from [observe.development](../observe.py) and [fixtures.carriers](../fixtures.py), seed 503174. Use only the two named entries. Their `bodies` in order, `ids` and `manifest` rebuild the original application inputs. Verify every source digest and manifest binding. Never put an answer in a prompt.

```bash
python -B - <<'PY'
import hashlib, json, pathlib
from research.cloud_2p1.phase2 import observe
p = pathlib.Path("research/cloud_2p1/phase2/transport.json")
sha = lambda b: hashlib.sha256(b).hexdigest()
assert sha(p.read_bytes()) == "7caef457718bab24ea328515fe232b5437d65e6db34ff1cae9cc39b0ffd7efb6"
records = json.loads(p.read_bytes())["cases"]
fixtures = observe.development()
for name in ("window", "issuer"):
    r, sample = records[name], fixtures[name]
    assert sample.identity() == r["sources"]
    raw = r["request_json"].encode("utf8")
    assert (len(raw), sha(raw)) == (r["request_bytes"], r["request_sha256"])
    for arm, n in [("single", 1), ("two", 2)]:
        assert [(e["bytes"], e["sha256"]) for e in r[arm]["posts"]
                if e["path"] == "/v1/systemone"] == [(len(raw), sha(raw))] * n
    print(name, len(raw), sha(raw), [sha(b) for b in sample.bodies])
PY
python -B -m research.cloud_2p1.phase2.transport
```

`cases[name].request_json` and `.two.first[role].response_json` are the actual first exchanges. `.two.posts` contains chronological path, send time, body bytes **count** and SHA-256. `.two.review.host` binds the two CLI inputs and remaining SDK/HTTP budgets. `.deliveries` binds each assistant call, arguments and result to a subsequent outbound model-chat ordinal. The raw Qwen transcripts, live worker PIDs, socket headers and secrets are absent. Recreated prompts, tool outputs and workers are reconstructions. Compare hashes and report differences. A send cannot demonstrate that generation finished.

## Authorized isolated reproduction only

Use [linux_pins.json](../linux_pins.json) (SHA-256 `8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51`). Local CPU llama.cpp b12548, parent-owned loopback workers d1-2b and d3-nano on distinct ports, qwen35-9b for DSH. [LinuxReview.run](../linux_review.py) invokes the approved CLI through Node 24.22.3 with permissions, [loopback guard](../loopback.cjs), [transport budget](../review_budget.cjs), DSH 0.2.3-alpha.4 and `--profile fundstrace-review`. Use the application Harness and registered local MCP gate, never a standalone generic chat or replayed verdict. Product Skills enter through `decisions.procedures.block` on a scoped inquiry. The issuer uses `pair-correspondence`. This [window card](../material.py) has no Skill inquiry. No knowledge lookup was lent in these failures.

With the existing verified installation, in an idle isolated store, the original invocation is

```bash
python -B -m research.cloud_2p1.phase2.budget_spec
python -B -u -m research.cloud_2p1.phase2.observe --development window issuer
# Use only the fresh application basename printed above in place of NAME
python -B -m research.cloud_2p1.phase2.transport --store NAME
```

Never pass `--save` on a replay. Report failed attempts too. Single d1 uses a separate lease. In the two-first arm both native judgments receive the same bytes independently. Preserve 0.75, abstention, review eligibility, original evidence and no model writes. Require the question alone for the blind choice, then both raw replies and the independent blind receipt before investigation, scoped MCP results inside the actual model requests and matching host/native terminal evidence. Distinguish an official close from a generated response.

## Timing and business gate

Monotonic seconds from WireLog after lease setup and decision start. Keep the 1800 s overall limit across retries, 180 s first, 360 s blind limits and final-turn reserve. The previous Node 300 s transport issue was addressed separately. Both runs reached `native_http_timeout` on a constrained final request. Neither produced a matched verdict. Wall time includes cancellation and unwind. No acceptance credit.

Cloud 2 independently requires rules first, complete original columns, all payment rivals, full windows including prior funds, exact currencies, same case and revision, stale denial, real durable writes, rollback, repeat, cold read and withdrawal. Speed alone cannot pass. Linux diagnostics confer no production, Windows or business approval.

**Coordination** · `codex/cloud-ai-runtime` at `45d5ddae4a68d3425ce01b1b5a3a8c856db098af` returned GitHub 404 for `research/cloud_ai_runtime/DSH_RUNTIME.md` at 14:57 UTC. No candidate assessed yet. Recheck only the pinned handoff and explicitly identified safe artifacts. Cloud 5 owns the runtime. Append the independent decision here.
