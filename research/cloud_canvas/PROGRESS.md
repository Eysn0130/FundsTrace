# FundsTrace canvas performance research

## Persistent goal and ownership

Active research goal · implementation and verification in progress. Read the newest entry at the end for current results and the next step. Earlier checkpoints are linked below.

Build and exercise an independent Rust crate for incremental indexing and scene updates in the actual G6 4.8.19 workspace. Use an isolated adapter, browser harness and existing authoritative reads. Leave financial computation and decisions with the application. Evaluate Wasm or a Worker on matched evidence, including copy and scheduling costs.

- Sole owner is Cloud MAIN thread 3 in Eysn0130/FundsTrace, branch `codex/cloud-canvas-rust`. Continue this designated candidate from `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3` (tree `b026d77bc265e9c24dba2dd13ca3ae56164c9cae`). The remote main head also matched the base at M0 inspection. Never retarget.
- Only version files under `research/cloud_canvas/`. Read production sources, tests and documentation without modifying them. Leave import, identity, money, tracking decisions, 2+1, models and the root native crate untouched. No edits to other branches, workspaces, PRs, CI, tags or releases. No force, reset, rebase or cleanup of others' work.
- Use this Cloud workspace alone. Synthetic ground truth, isolated temporary services, fresh temporary databases, build output and browser profiles outside the checkout. No business, private or sealed inputs, shared machines or outside compute. Keep the confirmed thread configuration unchanged. Stop before a forced switch. No delegation, external models or independent agent review under this authorization.
- On resume read this file and Git state first. Check branch, HEAD, status and remote tip. Preserve unexpected work and resolve divergence without overwriting it. Resume the pending step. At milestones and before compaction append evidence, regressions, failures and next steps here, check the complete diff against the base, commit only authorized paths, push normally to this exact branch and verify the remote SHA. Identify the checkpoint commit and tree via Git and the thread receipt.

## Acceptance and evidence index

Only the user's active long-term goal defines completion. Timings apply to synthetic Cloud runs and carry no release acceptance. [The M0–M25 log](CHECKPOINTS.md) preserves the original plan, commands, failed attempts and follow-ups verbatim. Later checkpoints continue below.

| Area | Required property and evidence so far |
|---|---|
| M0–M1 · environment and baseline | Read production and test contracts. Consulted the project-pinned Modern Web Guidance 1.0.2 at 2b4aa13a72dd47cd135b06ce5abfccd92e19b24f and targeted Electron 44.7.2 before material changes. First timed the real table → PUT → graph → G6 path at 7999, 8000 and 8001. Use 8002 as a control for 8000 unaffected accounts. |
| M2–M4 · hot path | Independent Rust crate and real G6 4.8.19 via Wasm. Require exact ordered maps, directed incidence, complete facts, references, geometry, drawing, camera and hits. See [first measurements](MEASUREMENTS.md) and [served comparisons](SERVED.md). Index cost was mixed. A 7999 regional repaint differed. |
| M3–M8 · ledger and stale reads | Page all observations and events at 50 from the real graph through original evidence, preserving amounts per currency, unknowns, ranges, IDs, directions and rivals. Verify binding generations, revision, A→B→A switches, conflicts and lost receipts. The unmodified edge drawer displayed 500 of 501. The synthetic pager avoids that truncation. See [controlled validation](VALIDATION.md). |
| M5–M12 · visual and operator behavior | Retain every visible relationship and all label content and manual geometry. Compare complete scene, crossing owners, pan, zoom, select, drag, history, restore, exports, peak memory and input latency. Preserved style, lazy enumeration and exact anchor regressions. Pinned Linux renderer is distinct from installed desktop acceptance. |
| M9–M16 · limitations and remedies | [Diagnostic trials](DIAGNOSTICS.md) include long sessions, cancellation, mixed row costs, 1002 source observations, hover, cold restore, export and dense placement. Ordinary fit exports remain tiny at scale. Dense stroke contacts and live bitmap differences remain. Optional reader and guarded repaint provide additional access and separate evidence. |
| M17–M25 · extended controls | [Current evidence](RESULTS.md) records full print verification, paired source and history, all 501 counterparty links, conflicting read checks, stable hit order on reordered hubs and membership at both sides of the threshold. The 1024-member native review cap still applies. |
| Current comparison | Separate functional adversarial controls from serialized timing. Include full application and an additional full-index renderer control. Retain p95, worst, RSS, failures, copy costs and all visible regressions. Formal business, installed desktop, independent review and release gates remain separate. |

Reproduce with [the workbench and verification commands](README.md). This Cloud session uses temporary tools in /tmp/ftcanvas, with the latest Wasm at target-v5/wasm32-unknown-unknown/release/canvas_delta.wasm under that directory (SHA-256 ca5b502500effa11f22af5a890bce7407fb0dc74d2f0ca3f710140fc2972dfe1). Check the binary or rebuild before use. Python 3.11.18, Node 22.22.1, Rust 1.101.0, Chromium 156.0.8078.79, pinned Linux Electron 44.7.2 with Chromium 152.0.7977.149. No generated outputs belong in Git.

## M26 · 2026-12-29 UTC · frame identity and shutdown

At 7999, the moving stable-order capture matched the live addition and failed the removal by 306 pixels. The removal retained 85 differences after moving outside. Repeated visits left 16 and 18 differences, and both whole repaints agreed. Preserved in RESULTS.md. Only 8/313 baseline and 7/254 candidate moves hit the canvas during the two edits. No timing inference from these checks.

The new frame observer records actual caption content, exact placements, centre hit owners, server order and G6 paint order separately after the live bitmap. A 144-account moving Chromium trial had two live bitmap failures despite identical orders. In a 144-account Electron pilot both bitmaps differed with different orders. Both trials matched every text, position and centre owner. Stable order at 8000 in Chromium matched both live bitmaps, orders, 36 caption observations and 50 centre hits per arm. Minimum nominal type was 13 px, with up to two clipped captions.

The small 30-extra-edge replay matched all views but exited 134 once at process shutdown with FATAL: exception not rethrown. Added explicit shutdown checks and db.close() as in scripts/preview_synthetic.py, then the same workload exited successfully twice. No conclusion about causation. A 513-event run launched before editing the shared shutdown helper encountered a mismatched Python import at the later history step. Repeated the entire run without changes. The >1024-member aggregate was refused, all 1026 observations passed 11 event and 21 observation pages, through CSV row 1027, and paired page 11 removal, undo, redo and undo passed. Keep running harness sources fixed.

All JS syntax checks, both 120-case Node comparisons and the publication, hover, camera and placement checks passed. Python formatting preserved ASTs, Ruff and diff checks passed. Next, verify RSS sampling for both the runner and Chromium, isolate the regression rerun and repository synthetic reference, then continue the serial browser program.

## M27 · 2026-12-29 UTC · resource measurement and isolated regressions

The Chromium harness now measures the browser process tree, the Python service and database runner, and their sum in the same sampling sweep. It also records the actual number of sweeps and worst gap, including both ends. The nominal wait is 100 ms between sweeps. Summed RSS counts shared pages more than once and may miss peaks. The browser JS heap at each timed end and the index memory capacity overlap these measurements.

A 144-account checkbox control passed both arms. At 72 the eight-edit strict run recorded 228 sweeps, up to 380 ms apart. Final collection left zero old graphs, indexes or wire frames. JS heap rose by 1286568 bytes, DOM and Wasm capacity were unchanged. Two interaction cycles reached all 36 trusted event samples, then exports and cold restore passed. A one-round cancellation invocation was rejected by the CLI for omitting the final page case. At two rounds the ten replacements all aborted, went stale and disconnected at ASGI. No watched owners, elements, lists, rows, actions or response objects survived final collection. 383 sweeps, peak combined RSS 1215807488 bytes, worst sampling gap 366 ms. These are setup controls for the longer serial runs.

The unchanged serial production suite passed 113 of 114 tests. The previous editor and table timeouts cleared. The graph interaction wrapper still exceeded its 90-second limit. Directly running node --test tests/graph_interaction_harness.mjs passed all 494 tests without skips in 83753 ms. Retain both results. Next, repeat the unchanged wrapper, finish the separate gesture controls, then run the repository reference and serialized browser program. No production code or watchdog changes.

## M28 · 2026-12-29 UTC · separate gesture and repeatability checks

The initial gesture probe tried to pick A102 with Space already held. The application intentionally suppresses all hits during that gesture. The corrected control checks before keydown and after keyup. At 144 the baseline and candidate each completed two cycles after a real addition. All ten final poses and four camera, geometry, text, pick and bitmap comparisons matched across the two edits and two cycles. The harness checked the chosen node, untouched coordinates, existing manual label ratios and curve, full read and index after edits and the retained camera. Larger runs are pending.

The comparison now includes same-arm checks between adjacent independently launched blocks at the same size and edit position. Verification passed two to five simulated blocks with seeded changes to labels, hits, order, positions and bitmap. Re-read both 144 reports, the 7999 pressure report and the 8000 frame report. The 7999 run refreshed 2700 nodes including 2698 requiring alignment on addition, and two on removal. At 8000 the compact native refresh branch ran as expected. The unchanged production graph interaction wrapper timed out in isolation despite the earlier direct Node pass.

Moved M17–M25 verbatim into the chronological log, preserving the goal and scope here. The repository's separate synthetic performance sequence is running serially. Its nine correctness tests and 100-row smoke passed. No inference from its limited server graph about the browser candidate. Next, finish that reference, four independent index comparisons, measured placement choices, live paging, held cancellations and the 8000 gesture pilot. Continue to the balanced matrix, moving-pointer and full-index controls, pinned Linux renderer, long sessions, and remaining provenance and visual checks. All timings remain conditional on the measured synthetic workloads.

## M29 · 2026-12-29 UTC · synthetic repository reference

All nine repository benchmark regressions passed. The 100-row correctness smoke, three repetitions at 10000 rows, three at 100000 and one at 1000000 all passed integrity with the same source fingerprint. The million-row run took 240.79 s with process peak 3161.7 MiB. Its graph contained 2000 payments and only 257 accounts. See RESULTS.md for the boundary and results. No comparison to the large G6 graph can be inferred.

The 30-iteration browser index, placement, paging, cancellation and 8000 gesture sequence is running, one process at a time. The optional offline reader work remains separate outside this checkpoint. Reconsulted the pinned accessibility, responsive design, breaking up long tasks and interaction paint timing guides, and the Electron 44.7.2 target. Next, verify that every label and world coordinate has a complete readable view in the offline file, including overlap seams and cancellation, and continue the balanced, moving, renderer-control, pinned and memory runs with sources held fixed during each trial.

## M30 · 2026-12-29 UTC · measured indexing and placement

The 30 alternating iterations at each of 7999, 8000, 8001 and 8002 passed all 120 full index comparisons. See RESULTS.md for method, medians, p95, worst and memory. Rust adapter medians were 88.25, 24.80, 24.75 and 17.70 ms versus 78.30, 29.05, 27.90 and 19.70 ms for full JS with change detection. Preserve the plain JSON regression and the 8002 tail regression. The kernel alone ranged from 1.70 to 2.40 ms median. This is an isolated phase comparison.

All 60 measured placement vectors at each of 72 and 8000 matched the exhaustive JS control. At 8000 the Rust search took 1.20 ms median, JS 5.95 and the shared geometry measurement 5.15. All five text overlaps cleared while seven stroke intersections remained. Verified 20 bodies and 40 text picks per size with no clipped or tiny labels in this camera.

The 84-page and repeated held-body checks are underway ahead of the larger gesture pilot. Offline zone and individual-original controls are in development outside this commit. Continue with them and the serial matrix. The main browser and index runs use the unchanged V5 Wasm and do not load optional export navigation.

## M31 · 2026-12-29 UTC · serial source paging and cancellation

All 84 pages matched the independent synthetic records. Median / p95 / worst including validation in ms were 1277.9 / 1975.2 / 2935.8 for observations and 2606.4 / 3841.9 / 4433.2 for events. The last of the 501 incident actions opened the expected observation after checking every target. Forty invalid responses were rejected. Out-of-order, case and canvas returns, originals, rivals and unknown bounds passed.

With 20 held bodies in each of five modes, 100 fetches aborted, 100 older promises were stale and all 100 disconnects reached ASGI. The replacement rows and order passed. Worst stale settlement 169.70 ms, worst replacement 5192.70 ms. No watched page references survived collection. The database had completed its read before the hold. See RESULTS.md for per-mode p95, timing boundaries and sampled memory.

Rechecked the pinned guidance on yielding, efficient background processing and interaction paint measurement plus the Electron 44.7.2 target. The 8000 gesture pilot, offline reading zones and individual original-row tests lead into the large serial matrix. Seven stroke contacts remain after placement at 8000. Investigate whether bounded automatic curves can clear more while respecting manual positions and the native quality check. Optional reader and individual-row changes remain outside this checkpoint.

## M32 · 2026-12-29 UTC · gesture pilot and first export sweep

Both 8000 gesture arms completed two cycles. All ten poses and four model, camera, clarity, bitmap, caption, location and pick comparisons matched. Rust zoom-in reached 939.2 ms worst with a 516.4 ms gap in this small pilot. Keep this result separate from longer measurements.

Opt-in offline HTML reading zones use only camera operations and leave the actual G6 models and geometry intact. At 72 accounts all 144 labels had an intact 13 px or larger view at both tested widths and both camera restorations were exact. The 640 px opening zone was blank, 13 overlapping caption pairs persisted and one sampled owner was wrong at each width. See RESULTS.md. Next, open at a populated region, provide exact text access independent of hit order and test the explicit Wasm placement before export. Reconsulted the project-pinned native dialog guidance. The individual original-row controls and the serial checkbox program remain pending. Keep timed sources fixed.

## M33 · 2026-12-29 UTC · individual source controls and curve feasibility

All ten distinct CSV originals passed through both the edge and five-counterparty node UI. The fan run also reopened the last two observations and passed removal, undo, redo and final undo. The one-edge trial then failed with a 90 s wait for the hidden Remove action after clicking More on row five. Preserve this negative result. Next record focus and scroll while opening the native menu and compare against first scrolling the actual row into view. Keep ordinary pointer input and the existing timeout.

A separate exploratory 8000 dense trial after the Rust placement inspected 23 local paths and 20 nodes. A synchronous speculative G6 experiment tried 60 control points, retained three and reduced the application’s actual edge-to-amount collision keys from eight to four. Independent path sampling went from seven contacts to four. All 60 centre picks passed with 40 captions and 13 px minimum. Reading the entire scene took 358 ms and the edit including speculative trials took 1034 ms. This was a temporary Cloud feasibility study. It is excluded from the main candidate and comparative timing. Next isolate search on immutable geometry, require the production quality predicate after installation and verify rollback, history and frame behavior.

The serial 320-checkbox run has begun with four counterbalanced blocks, stable V5 binary and unchanged served scripts. The new region list and tests are pending validation outside this checkpoint. Continue with them, the individual menu case and the serialized trials listed at M28, without contemporaneous builds or browser workloads.

## M34 · 2026-12-29 UTC · strict comparison and capacity follow-up

The new parity report reproduced the two live bitmap failures in the 144 moving control and isolated the model mismatch to the second edit. Strict mode passed both stationary 144 and 8000 controls. An older moving case at 7999 lacks frame metadata and initially caused a missing-key error. The revised CLI refuses it with an explicit diagnostic. Rechecked all four statuses. A wire permutation alone is reported separately. Insufficient or ambiguous evidence never counts as a pass.

The four-block live checkbox comparison is running alone, one arm at a time. In the first ten pairs at 7999, all models and caption positions matched but six bitmaps differed with changed draw order. All ten 8000 bitmaps agreed. The first block has yet to complete all sizes. No pooled conclusions.

Found a capacity risk in Rust when a new high-degree hub replaces the previous one at every structural edit. Next run a controlled rotating star, verify the entire output after each change and compare the fixed-hub high-water mark before any change to Rust. Preserve the existing V5 binary for the in-flight comparison. Pending separately are the regional reader list, original menu trace, off-thread curve check, additional serial comparisons, longer gesture, memory and provenance trials.
