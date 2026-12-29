# FT25-DSH-1800 · runtime handoff v1

**In progress.** This is a runtime diagnostic for two named public synthetic
development failures. No candidate is ready for independent acceptance yet.
The two clocks below are reconstructed from archived send events. They do
not establish that the final generation stalled inside a model.

## Identity and ownership

- Cloud 5 M22 is `45d5ddae4a68d3425ce01b1b5a3a8c856db098af`. The existing
  collection, candidate, thresholds and comparisons remain separate.
- Cloud 2 [source transport](https://github.com/Eysn0130/FundsTrace/blob/684989fb989ea63aede81f09e6a9888ba464d489/research/cloud_2p1/phase2/transport.json)
  is 18,402 bytes. The copy at `7e70bb56d8c77d9329e5509cff3c0906157506dd`
  is byte-identical. SHA-256 is
  `7caef457718bab24ea328515fe232b5437d65e6db34ff1cae9cc39b0ffd7efb6`.
- The first [replay instructions](https://github.com/Eysn0130/FundsTrace/blob/55d55873f4e191f8b7961d295d14edfd1e6dad35/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
  appeared at `55d55873f4e191f8b7961d295d14edfd1e6dad35`. Only the
  read-only diagnostic path and two development sources are in scope.
  Cloud 2 owns evidence, policy, verification, and the independent decision.
  Cloud 5 owns runtime instrumentation and performance measurements.

## Archived observation

| Case | Bytes | Complete original first request SHA-256 |
|---|---:|---|
| window | 1,297 | `ca24d790f473b9e95fc165d7312c664386d44502763e97de2d8732ad64795911` |
| issuer | 1,968 | `3c4ba5dbf19a379365449ea0c69ceb6e746f87ca401983b5fabfdcd10a412fad` |

| Case | First gate | Chats | Confirmed tool deliveries | Final chat sent at, s | Budget then, s | Wall, s |
|---|---|---:|---:|---:|---:|---:|
| window | disagreement | 6 | 4 | 1,410.492 | 389.508 | 1,801.70 |
| issuer | low confidence | 4 | 2 | 1,497.061 | 302.939 | 1,802.88 |

Both ended at `native_http_timeout`. Neither produced a matching terminal
review. First-stage request bytes, role response hashes, probability shapes,
zero generated tokens and all subsequent send and delivery digests are
checked in [the diagnostic receipt](evidence/ft25_baseline.json). The receipt
contains no prompts or answer keys. It preserves the original exposure
boundary between the blind pass and investigation. A successful standalone
blind pass cannot be counted as a completed investigation.

For issuer the largest pre-final chat-to-next-send interval is 746.3 s.
For window it is 431.9 s. Each includes unknown combinations of input
processing, generation, tool execution and host overhead. The original
trace lacks per-token timestamps, final partial bytes, effective cache hits
and live worker identity. Elapsed time beyond 1,800 s includes unwind.
Never add it to the budget. Keep the fixed 180 s first and 360 s blind
limits, final reserve and original question, disclosure order and tools.

## Recheck the public baseline

Use the original dedicated checkout and private scratch `R` described in
[RUN.md](RUN.md). The preparation command creates two new input files
containing just the exact UTF-8 request strings. Do not give the archive
or any expected answer to an inference worker.

```sh
P=research/cloud_ai_runtime
D="$R/ft25/v1"
mkdir -p "$D"
gh api -H 'Accept: application/vnd.github.raw+json' \
  'repos/Eysn0130/FundsTrace/contents/research/cloud_2p1/phase2/transport.json?ref=684989fb989ea63aede81f09e6a9888ba464d489' > "$D/transport.json"
python3 -B "$P/ft25/transport_v1.py" prepare "$D" | cmp - "$P/evidence/ft25_baseline.json"
python3 -B "$P/ft25/transport_v1.py" audit "$D" | cmp - "$P/evidence/ft25_baseline.json"
```

Only a replay through the registered Harness, unmodified CLI, source-backed
MCP and original blind and investigative passes can count as a full runtime
observation. Binary-only probes, first-only runs and unmatched traces are
separate. A terminal answer still needs independent verification.

## Registered replay v1

Cloud 2 [independently crosschecked the archive](https://github.com/Eysn0130/FundsTrace/blob/95a559f5b455a5c69af8e0f8d96db0fb309b52e6/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
at `95a559f5b455a5c69af8e0f8d96db0fb309b52e6`. All 24 sends and six
tool-result bindings agree. No complete review or adoption.

The new [dependency receipt](evidence/ft25_sources.json) fixes the public
diagnostic source set from `684989fb989ea63aede81f09e6a9888ba464d489`.
The same app, desktop and test trees and locked Python dependencies are
available in the base checkout. Only six source helpers from tests are
mounted. The app runs in-process inside a new PID and loopback namespace
with an empty static directory, a fresh synthetic store and no shared
renderer, home, external sockets or archive. The CLI has the original
permission, profile, loopback and budget guards. Authorities remain empty.
Use the hashes and lengths only as admission checks. Material comes from
the original developer generator and registered CSVs. Each new result
directory is single use.

From the repository root, after the setup above and the Linux inputs in
[RUN.md](RUN.md), use CPython 3.11.18, uv 0.13.9 and private caches.

```sh
export UV_CACHE_DIR="$R/ft25/uv" UV_PYTHON_INSTALL_DIR="$R/python"
uv --no-config venv "$R/ft25/venv" --python "$R/python/cpython-3.11.18-linux-x86_64-gnu/bin/python3"
uv --no-config pip sync --no-build --require-hashes --python "$R/ft25/venv/bin/python" requirements-dev.lock
uv --no-config pip check --python "$R/ft25/venv/bin/python"
python3 -B "$P/ft25/replay_deps.py" "$D" | cmp - "$P/evidence/ft25_sources.json"
"$R/ft25/venv/bin/python" -B -m unittest discover -s "$P/ft25"
python3 -B "$P/ft25/box_v1.py" "$R" check_csv sources window issuer
python3 -B "$P/ft25/box_v1.py" "$R" check_transport budget window issuer
python3 -B "$P/ft25/box_v1.py" "$R" baseline_ab native window issuer
python3 -B "$P/ft25/box_v1.py" "$R" baseline_ba native issuer window
```

The first source-only attempt needed an empty static mount for app startup.
The second reconstructed both byte strings, both presentation digests, all
three CSV digests and both manifest hashes. The 39.27 s run required no
model. No process survived. Window covers four original rows and three
targets. Issuer covers three rows and both rivals. This validates the input
boundary only. The actual replay uses Cloud 2's registered observation and
same blind and investigation path. It rechecks these bindings before each
arm and on readback. Keep the database and local raw results private.

The v1 timing observer runs in this disposable interpreter only and delegates
to the original locks, TCP and HTTP readers. It records process launch and
readiness, lease wait, worker PID, process birth and socket ownership,
requests, remaining time, tokenization, first and last observed stream
events, tool receipts, close and shutdown. The independent WireLog is the
authority for actual sends. A client-side send timestamp slightly precedes
the corresponding WireLog event. Count token usage and KV hits only from
explicit server fields. Chunk and delta counts describe transport progress
including interruptions. They cannot substitute for token counts. No
debug logging switch, sampling change, added request field, host timeout
override or evidence shortening is part of this baseline.
