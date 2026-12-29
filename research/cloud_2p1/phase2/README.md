# FundsTrace 0.2.1 · isolated Linux candidate

This directory contains a local application composition root, an evidence adapter for each domain and a separate measurement harness. Only synthetic inputs are intended. The shared application, desktop tree, model manifest, calibration registry and default startup remain at the original revision. The independent Rust workspace is in [../rust](../rust). Nothing here starts from ordinary FundsTrace startup.

## What counts

One unit is one whole column, one payment group with every rival, or one entire allocation window. A positive requires an actual automatic product write, the same financial answer read after process restart and the appropriate negative, repetition, rollback and withdrawal checks. A confirmation hint, a model answer, a proof in isolation or a local JSON file earns no credit.

[positions.json](positions.json) fixes all 127 old positions against [the original receipt](../evidence.json). For primary cases, subtract the application rule IDs from the proof-only candidate IDs. For the additional controls, subtract application-complete IDs from proof-only IDs. This gives 33 priorities including i01 and i02, twelve generated directions, sixteen issuer groups and three complete windows. The remaining 74 withheld positions include genuine uncertainty. Eighteen of their original external manifests cannot be reconstructed from CSV alone. These include one missing primary record, one repeated primary ID (t08 and t15), and sixteen generated omissions. Keep them all in the denominator. Register the actual CSV and present the separate, inconsistent external manifest at the application boundary to test refusal. Withholding by itself does not establish a negative label. The open corpus supplies regression checks only.

[commitment.json](commitment.json) fixes 24 separate synthetic positions, four supported and four challenged in each domain. The author in [holdbacks.py](holdbacks.py) constructs facts and an independent key before the application or a model sees these records. It permutes the receiving book and correct credit, builds opposite ledger orders and enumerates every assignment of small outflows in cents. The only experiment key reader is the one-time disclosure path. The experiment is a diagnostic small sample with known generator structure. No calibration, training, certification or business acceptance follows from it.

[clearance_spec.py](clearance_spec.py) tests a separate single-debit boundary. An incoming 7.23 and an opening 3.55 can fund a 10.78 debit with a unique deposit share of 7.23. A 10.77 debit leaves one cent and a 7.22–7.23 share. The rule requires the original rows and the independent principal calculations, including the native clearing basis, and preserves the gross debit. A model option saying the entire larger debit came from this deposit would misstate the share. That question is unavailable for diagnostics.

[rival_spec.py](rival_spec.py) registers two complete books, then adds a third with a distinct clock and local serial but a reused issuer reference. It exercises the conflict both after authorization and after actual settlement, reopens with every observation visible and checks the original pairing after withdrawing the conflicting source. It also verifies that stale grants from before the change are rejected.

## Operating boundary

Use `candidate.session(composition.create())` in a fresh Python process. Save the folder returned by `composition.create()` for a cold open in another process. Only private directories created under `research/cloud_2p1/.local/phase2/runs` are admitted. The process must start before any other import of `app.db`. Use closing context managers, one client and dedicated cases for one question each. There is no listener for application requests. FastAPI's in-process client runs real application startup, routes and services on the new DuckDB store.

| Operation on the returned client | Evidence and authority |
| --- | --- |
| `create_case()` | New synthetic case via the ordinary case route. |
| `map_direction(case, raw)` | Automatic table preview, explicit prior balance in every row, partition by account and currency, exact debits and credits, strict clock order in either direction, original verification, repreview, native rule receipt and commit. |
| `register(case, raw, filename)` | Native automatic CSV intake. Repeat only the identical bytes, name and active registration. |
| `register_window(case, raw, filename)` | Native single-book intake with automatic owner detection, checked on the import receipt and in both the declared and effective account tables. |
| `same_payment(case, books)` | Two complete registered books. Read any existing native fold, or extend only a pending complete group with reciprocal synthetic clearing declarations. Every other credit needs a distinct issuer event. |
| `trace_window(case, source, ids, manifest)` | The case's automatically identified main account, a prior balance row, one deposit and every original same-day debit. Re-read the real rule and complete ledger. An amount-only correspondence cannot decide how much of a mixed balance funded a transfer. |
| `mixed_allocation(case, source, ids, manifest)` | Narrow entry for the mixed-money correspondence extension. No allocation may suppress a competing debit. |
| `read(case, domain)` | Live readback of direction, issuer or window, validating current originals. |
| `withdraw(case, source)` | Native source operation bound to case, digest and expected batch. A withdrawn grant cannot authorize a new import of identical bytes. |

For the trace, the declared owner on every original row and the external row inventory define the question. They do not supply a proposed destination or a sum. The native case stores its own flow IDs. Compare through physical source positions. A range can be fully supported while no destination is drawn. Joint bounds are computed for the group. Individual maxima cannot be summed. Only the application's rule tables, trace requests, visible links, source operations, effective flows, conditional-principal and review APIs establish an adoption. The extra scope table stores authorization metadata without amounts or answers.

The Rust binary accepts three *narrow* versioned synthetic CSV layouts with exactly the header spelling in the source, UTF-8 and LF, unquoted cells, local second-precision clocks and two decimal places in USD or CNY. It binds SHA-256 of every file, uses checked integer cents and rejects missing or conflicting evidence. The issuer namespace is synthetic. No inference from a bare serial number or name is authorized. Neither arbitrary bank exports nor arbitrary user cases are supported. The candidate also applies stricter product limits and independent application-side checks. Inspect [engine.py](engine.py), [columns.py](columns.py), [issuer.py](issuer.py), [routes.py](routes.py), [ordinary.py](ordinary.py) and [inventory.py](inventory.py).

## Reproduce in this checkout

Use the pinned environment in [the original replay guide](../REPLAY.md), including Python 3.11.18 and the test lock. Preserve the ignored environment, previous logs and every receipt. The Rust toolchain used here is 1.97.0 with rustfmt and Clippy. The following shell block uses the already installed private toolchain and downloaded crate cache. On a new authorized Cloud instance populate those directories with the pinned Rust toolchain and run `cargo fetch --locked --manifest-path "$C/Cargo.toml"` before the offline steps.

```bash
set -eu -o pipefail
test "$PWD" = /workspace/FundsTrace
test "$(git branch --show-current)" = codex/cloud-2p1-evidence
git merge-base --is-ancestor 53e757aacd565097c9736a8427621f932a6ffa74 HEAD
export R=research/cloud_2p1
export P="$R/phase2" C="$R/rust" D="$PWD/$R/.local/phase2"
export TMPDIR="$D/tmp" FUND_DATA_DIR="$D/offline" MPLCONFIGDIR="$D/mpl"
export CARGO_HOME="$D/cargo" CARGO_TARGET_DIR="$D/target" RUSTUP_HOME="$D/rustup"
export PATH="$CARGO_HOME/bin:$PWD/$R/.venv/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export npm_config_cache="$PWD/$R/.local/npm" npm_config_update_notifier=false
umask 077
mkdir -p "$D/tmp" "$D/logs"
python -V
rustc --version
cargo fmt --manifest-path "$C/Cargo.toml" --check
cargo clippy --manifest-path "$C/Cargo.toml" --release --locked --offline --all-targets -- -D warnings
cargo test --manifest-path "$C/Cargo.toml" --locked --offline
cargo build --manifest-path "$C/Cargo.toml" --locked --offline --release
python -B -m research.cloud_2p1.phase2.freeze | cmp - "$P/positions.json"
python -B -m research.cloud_2p1.phase2.differential | cmp - "$P/differential.json"
python -B -m unittest -v research.cloud_2p1.phase2.{engine_spec,adversary_spec,matrix_spec}
```

Run the following individually. The original verifier and the new application run in different processes. Use the original guide and original temporary-directory settings for `research.cloud_2p1.verify --check`. Its historical scripted gateway cases serve only to preserve the old receipt. They never supply live model observations.

```bash
python -B -m research.cloud_2p1.phase2.preview_spec
python -B -m research.cloud_2p1.phase2.combined_spec
python -B -m research.cloud_2p1.phase2.ordinary_spec
python -B -m research.cloud_2p1.phase2.clearance_spec
python -B -m research.cloud_2p1.phase2.owner_spec
python -B -m research.cloud_2p1.phase2.rival_spec
python -B -m research.cloud_2p1.phase2.manifest_spec
python -B -m research.cloud_2p1.phase2.renewal_spec issuer
python -B -m research.cloud_2p1.phase2.renewal_spec routes
python -B -m research.cloud_2p1.phase2.tool_spec
python -B -m research.cloud_2p1.phase2.compare --pilot direction window issuer
python -B -m research.cloud_2p1.phase2.campaign columns
python -B -m research.cloud_2p1.phase2.campaign issuer
python -B -m research.cloud_2p1.phase2.campaign routes
```

Each campaign prints its new isolated folder name. Run `python -B -m research.cloud_2p1.phase2.last_reopen NAME` for each completed store. This checks every registered batch in history, empty graphs and eight empty financial tables in a fourth process. Timed-out imports require diagnosis before any retry. [interruption.py](interruption.py) checks the preserved interrupted development import on this VM. It works from a verified private copy and leaves the interrupted database and WAL intact. See [recovered.json](recovered.json).

## Real product inference

Use the exact official Linux llama.cpp b12548 release and [pins](linux_pins.json). The product manifest supplies d1-2b, d3-nano and qwen35-9b. The installer downloads only the pinned official artifacts, verifies SHA-256, stages weights serially and checks the Node binary, complete reviewed CLI tree and profile. The reviewed Linux Harness uses Node 24.22.3, npm 11.19.1 and DSH 0.2.3-alpha.4. Use `--offline-npm` with the existing npm cache. Run the workload alone to preserve native timing limits.

```bash
python -B -m research.cloud_2p1.phase2.linux_setup --offline-npm --include-weights
python -B -m research.cloud_2p1.phase2.budget_spec
python -B -u -m research.cloud_2p1.phase2.observe --development window issuer
# Enter the isolated store name printed above.
python -B -m research.cloud_2p1.phase2.transport --store NAME
```

Two development investigations reached Node fetch's independent 300-second header timeout after a valid blind result. [review_budget.cjs](review_budget.cjs) configures the reviewed install's own Undici dispatcher for the same remaining milliseconds that the signed-off profile passes to the SDK. The parent, gateway and provider keep enforcing their original deadlines. No stream content, request, SDK, profile, provider or model is substituted. [budget_spec.py](budget_spec.py) checks the network guard and both expiry and success against a local delayed HTTP 204 with no inference body.

The real product `ModelRuntime` checks its local child listeners on this VM. Each diagnostic receives a new lease. The single arm calls d1 once. The two-first arm calls both independent models again with the same serialized request. The official product gate uses its unchanged confidence and abstention rules. Only eligible disagreements or weak votes go to blind review. The reviewer first receives the question alone with a constrained choice schema. Only after the blind submission can a separate investigation receive both actual first JSON responses and scoped tools. Count a forwarded tool result only with evidence of delivery. Distinguish a failed request, a blind proposal, a matched investigation, a whole-original program check and an authorized write.

The import question is the live pending column item and can show a sample. The whole column remains mandatory for a rule. The pair and trace model schedulers are closed in this revision. The private read-only experiment uses their card materials, choices, live tools and native decision pipeline outside those schedulers, with no publication target. A reversible column layout is used only after validating original size and full reconstruction. The experiment cannot make these questions eligible for production. No threshold, calibration, model identity or deadline is replaced. The official DSH CLI runs in a Linux diagnostic host with a private profile, Node permissions and loopback guard. It does not establish shipped desktop containment.

Compare the three arms on identical synthetic file digests. The native rules run first. Record the baseline after final withdrawal before any fresh inference. Additional stores for the single and two-first arms bind the matching live measurement by digest. No stored response is submitted as a new model response. A failed or unavailable measurement stays in its original denominator. There are no calibration entries granting model write authority. Business results in all arms must therefore come from the application's rules. Report proposal accuracy and delivery separately. [tool_spec.py](tool_spec.py) calls the real scoped tools directly as a control. Those checks confer no credit for reviewer activity.

## What the replay establishes

The frozen suite uses its own driver in [../REPLAY.md](../REPLAY.md). Do not run the two drivers in the same interpreter. From the campaign output, substitute the printed isolated directory name for NAME in these two commands. The second command compares all three original stages and the independent final reopen with their published dispositions.

```bash
python -B -m research.cloud_2p1.phase2.last_reopen NAME
python -B -m research.cloud_2p1.phase2.regression --store NAME
```

The original 127 positions retain the primary and additional denominators separately in [positions.json](positions.json). With the three published receipts, the following checks rebuild the comparison against the original rule results.

```bash
python -B -m research.cloud_2p1.phase2.results
python -B -m research.cloud_2p1.phase2.regression
```

The column check reconciles the v1 flow list, original source links, balances, trade time precision and totals after every automatic import. The payment check preserves reversal rows as non-transactions, compares the complete set of ledger entries, then checks both the surviving book and final withdrawal. The allocation check independently reconciles all registered payments with the import journal, v1 source links, visible balances and per-currency totals. This applies even to cases without an allocation. The review drawer, canvas, current conditional-principal answer and the application rule receipt must agree before a settled range earns credit. [owner_spec.py](owner_spec.py) intentionally relabels two accounts as manual. Both negative controls must lose their earlier authorizations.

## Independent live experiment

[packet_audit.py](packet_audit.py) reconstructs the native import preview at the actual sampled rows or expands a complete card. It checks the row, column, value and competing alternatives against the source bytes. An allocation card contains the deposit and every outgoing posting. Only the program proof uses the entire statement including the preceding day's balance row. The two original books can arrive in either order. A short first packet retains all registered columns, source order, empty cells and alternatives. The change applies only to read-only diagnostics.

[measure.py](measure.py) captures the HTTP body leaving the local client and matches the port and request against the product's transport receipts. A sent POST does not establish a successful answer. Every complete first response must reparse under the product's own JSON keys and choice contract. A separate d1-2b call measures the single-model arm. The two-first lease begins with an empty answer ticket and asks d1-2b and d3-nano again. Both get the same bytes. The review check matches the actual prompt, blind schema, sampling settings, delayed disclosure of both first answers and the granted tool names. Tool execution, forwarding and final agreement are distinct counters. No access keys, HTTP headers, reviewer reasoning, raw CLI sessions or local databases are part of the publication.

The source and executable checks in [fresh.py](fresh.py) bind each run. [seal.py](seal.py) verifies every application store and measurement. The observation set must be in the checked-out commit, verified at the remote branch, before the one-time disclosure step can read the synthetic seed and key. The scoring path compares each *entire* normalized result against its precommitted truth, with every position retained. A proposal is evaluated against its option code separately from any business result. Authority is checked at each stage. Matching outcomes across arms do not establish an effect from a model.

### Audit the published records

[review_audit.py](review_audit.py) identifies actual model POSTs from transport events. It reconciles tool call and result digests against the messages on the next POST and keeps retries in sequence. On an accepted `submit_verdict`, the gateway can reply to the CLI with an acknowledgment of that submission. The terminal gateway hash and the last real model response hash are then separate. A gateway close, refusal, repeated history and verdict submission confer no evidence read.

After publication, the following checks use only repository data and the Python environment. They do not start a model. The older development trial predates the expanded wire records and is preserved verbatim, including the incomplete native transport and blind timeout.

```bash
python -B -m research.cloud_2p1.phase2.pilots
python -B -m research.cloud_2p1.phase2.wire_spec
python -B -m research.cloud_2p1.phase2.transport
python -B -m research.cloud_2p1.phase2.boundaries
python -B -m research.cloud_2p1.phase2.scoring
```

### Repeat on an authorized Linux installation

Run each step serially with the pinned environment and all local product inputs. Preserve the printed experiment name to continue after an interruption. The comparison remains open until all three application arms and all real model attempts have been recorded. Only the original experiment preceded publication of the answers. A repeat on the now-public data is a reproducibility check.

```bash
python -B -m research.cloud_2p1.phase2.replay --prepare
trial=$(python -B -m research.cloud_2p1.phase2.compare --initialize)
echo "$trial"
python -B -u -m research.cloud_2p1.phase2.compare --trial "$trial" --arm rules
python -B -u -m research.cloud_2p1.phase2.observe --trial "$trial"
python -B -u -m research.cloud_2p1.phase2.compare --trial "$trial" --arm single
python -B -u -m research.cloud_2p1.phase2.compare --trial "$trial" --arm two
python -B -m research.cloud_2p1.phase2.replay --trial "$trial"
```

A repeat checks all normalized results, actual packet digests and physical coverage against the published candidate. Report measured timings, transport failures and any different model responses separately. The Linux host exercises the official model runtime and DSH protocol within the scope of this investigation. Windows desktop containment, packaging, private business cases and acceptance on a separately authorized host remain independent requirements.
