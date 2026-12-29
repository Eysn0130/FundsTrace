# FundsTrace canvas performance research

## Persistent goal and ownership

2026-12-29 UTC · M0 checkpoint · implementation and acceptance pending.

Build and exercise an independent Rust crate for incremental indexing and scene updates in the actual G6 4.8.19 workspace. Use an isolated adapter, browser harness and existing authoritative reads. Leave financial computation and decisions with the application. Evaluate Wasm or a Worker on matched evidence, including copy and scheduling costs.

- Sole owner is Cloud MAIN thread 3 in Eysn0130/FundsTrace, branch `codex/cloud-canvas-rust`. Continue this designated candidate from `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3` (tree `b026d77bc265e9c24dba2dd13ca3ae56164c9cae`). The remote main head also matched the base at M0 inspection. Never retarget.
- Only version files under `research/cloud_canvas/`. Read production sources, tests and documentation without modifying them. Leave import, identity, money, tracking decisions, 2+1, models and the root native crate untouched. No edits to other branches, workspaces, PRs, CI, tags or releases. No force, reset, rebase or cleanup of others' work.
- Use this Cloud workspace alone. Synthetic ground truth, isolated temporary services, fresh temporary databases, build output and browser profiles outside the checkout. No business, private or sealed inputs, shared machines or outside compute. Keep the confirmed thread configuration unchanged. Stop before a forced switch. No delegation, external models or independent agent review under this authorization.
- On resume read this file and Git state first. Check branch, HEAD, status and remote tip. Preserve unexpected work and resolve divergence without overwriting it. Resume the pending step. At milestones and before compaction append evidence, regressions, failures and next steps here, check the complete diff against the base, commit only authorized paths, push normally to this exact branch and verify the remote SHA. Identify the checkpoint commit and tree via Git and the thread receipt.

## M0 evidence

Fresh single-branch, no-tags checkout at `/workspace/fundstrace-canvas-m0`. Local branch, HEAD and remote target agreed at baseline. Initial status clean. Read root, app and static AGENTS, CONTRIBUTING candidate and validation rules, relevant graph docs, source and transfer test excerpts. Preserve the script order in static/index.html: app → canvas-history → canvas-editor → table-workspace → workspace-session. Preserve Promise behavior, binding invalidation, query ownership and write settlement.

Cloud Linux x86_64, Git 2.56.1, Python 3.12.14, Node 24.22.3, Chromium 156.0.8078.79. `python3 -B scripts/patch_g6_validation.py --check` passed for the vendored G6, SHA-256 `c1fd44126c37e95f372f7fcf75734e7294e247d976595b95b3120eae9b7f56b0`. No web changes or performance measurements at M0.

### First production measurement path at baseline

1. Begin with a settled, unfiltered graph. Exercise a real table checkbox for one synthetic payment and its inverse. Preserve all observation IDs. See static/table-workspace.js:1271,1316 and static/canvas-editor.js:795–897. setMembership queues intent, drainMembership serializes via history.run, captures the scene and calls mutateTracked → replaceTracked.
2. PUT /api/track/state (static/canvas-editor.js:231, app/main.py:1479) compares the complete expected set against the case and canvas in a transaction. A mismatch yields 409. Validate the returned membership and the subsequent publication. Include the write in interaction time and report read-to-frame separately.
3. mutateTracked calls loadGraph with tableQuery caller (static/canvas-editor.js:278). Follow the wrappers in static/table-workspace.js:1014 and static/canvas-editor.js:1050 to static/app.js:4801 and readGraphData at 4650ff. GET /api/graph negotiates rows-v1 with the current frame ID when available and accepts NDJSON. app/main.py:766 takes the read snapshot and selects graph_transfer.changes → _graph → encode, with stream_rows for eligible full transfers. Record actual full, reference, fallback and stream paths. Check expanded results against a plain GET and independent fixture truth.
4. After readGraphStream or expandGraphFrame and sequence checks, loadGraph calls FundsGraphView.createIndex (static/graph-view.js:47) even for the same relationships. renderGraph (static/app.js:5234) may retain items via appendGraphItems at 5577. Record which path ran. Include actual layout and route work, hit index, clipping, label geometry and G6 paint. Follow waitLayout, row refresh, camera restoration, revealMembership and deferred viewport and label callbacks through presentation and a successful input hit. A fetch, Promise resolution or paint call alone cannot certify usability.

## Milestones and acceptance

- **M1 pending, baseline first.** Before material web work consult modern-web-guidance@1.0.2 at upstream commit `2b4aa13a72dd47cd135b06ce5abfccd92e19b24f` per CONTRIBUTING and verify target runtime support (desktop/package.json pins Electron 44.7.2). Complete focused contract and test review. Build an isolated synthetic harness. Start above 8,000 nodes with slack for changed endpoints and below the 1,100,000 row frame cap. Warm the frame, add then remove a payment on an existing directed pair, then repeat with topology changes. Keep production thresholds. Separate server query and serialization, wire bytes and transfer, decode, index, layout, label, paint and input timings. Record overlaps, failures, cold and warm conditions, run counts and distributions.
- **M2 pending, Rust.** Execute incremental updates against full recomputation. Compare complete ordered outputs including membership, adjacency, model facts, rendered scene and manual geometry. Exercise deletions, reordering, collisions, invalid references, stale frames and fallback. Retain full recompute on invalidation or mismatch. Measure adapter overhead and compare on matched browser runs before adopting a path.
- **M3 pending, detail integrity.** Exercise node and edge drilldown to source rows with more than 500 entries, 50 per page, complete membership, rivals and out-of-order responses. Guard case, canvas, session, generation and revisions, including A→B→A switches, failed reads, conflicting writes and superseded callbacks.
- **M4 pending, interaction and durability.** Verify viewport crossings, hit testing, dense geometry and readable labels, pan, zoom, drag, selection, undo/redo, camera retention, cold restore, exports and long-session memory. Test real browser interactions and compare visuals and full state. Keep the complete graph independent of clipping.
- **M5 pending, evidence.** Repeat matched workloads with fixed input, viewport, fonts, camera and instrumentation. Preserve every transaction and ID, exact decimal amounts per currency, direction, unknowns, ranges, provenance, visible relationships, readable labels and manual geometry. Keep adverse results and reproducible regressions. Reject apparent wins from skipped work or changed facts. Distinguish measured evidence from formal business, desktop, release and independent review requirements outside this scope.

## Failures, limits and next action

Rustc and Cargo were absent from PATH. Cloud Python and Node differ from repository baselines (3.11 and 22.22.1). No application tests, browser runs, Rust builds or timing claims yet. The synthetic preview limit described in docs/graph-render.md cannot establish the large-graph path. tests/test_graph_transfer.py:119 lowers the threshold for correctness, which must stay unchanged in the timing harness.

Next in this same thread after goal activation: verify Git state, consult pinned guidance and runtime, provision isolated tooling and run M1 through the real table and graph endpoints. Retain synthetic fixture definitions and reproducible evidence under this directory, with raw build and test output in temporary storage.

## M1 · 2026-12-29 UTC · first production-path observations

Goal active. Checked the pinned Modern Web Guidance guides interaction-paint-timing, break-up-long-tasks and efficient-background-processing via the pinned commit before browser work. The next input paint can precede asynchronous graph publication. The probe waits through history, membership, layout, viewport, a timer and two frame callbacks, then requires a successful G6 hit on A0 at unit zoom. This approximates presented usability, without certifying compositor presentation. Electron 44.7.2 uses Chromium 152.0.7977.149 per the Electron release index. Headless Cloud Chromium 156 was used here. Temporary tooling includes Python 3.11.18, Node 22.22.1 and Rust 1.101.0 with wasm32-unknown-unknown.

From the checkout root, use an isolated Python environment with requirements.txt, playwright, psutil and a Chromium executable. Run `PYTHONPATH=. python -B research/cloud_canvas/lab.py --n 7999` and repeat with 8000 and 8001. Each process gets a new temporary data directory, loopback service and browser. One add and one removal per size passed independent directed ring, ID, currency, bounds and count checks plus comparison of all graph fields against a plain GET and all G6 item data against the index. Server row order is normalized for the plain GET only. The expanded scene index is compared in original wire order.

First observations in ms, one sample per cell. The last pair overlapped startup of the next experiment. Timers nest. Draw is canvas draw call time, not GPU completion. Layout entry points recorded no placement or relayout for these same-pair edits. Render includes scene assembly and geometry.

| N | edit | GET to usable | ASGI GET | body | index | render | labels | draw | down delay | max frame gap |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|7999|add|5846|1454|16.7|7.2|3486|849|5.9|3.1|3550|
|7999|remove|6419|1796|34.9|8.3|3620|830|3.3|3.3|3688|
|8000|add|3105|2034|1.9|14.4|226|40|5.2|11|303|
|8000|remove|2997|2077|1.3|11.4|231|51|8.4|3|319|
|8001|add|2983|1917|0.6|12.6|185|32|4|3.8|260|
|8001|remove|3515|2271|0.5|15.7|228|53|4.2|21.8|320|

At 7999 the JSON path and changeData are expensive. At 8000/8001 frames use references but graph_transfer.changes requires at least 8000 *unaffected* nodes, so this pair still needs full server projection. Add 8002 as a control. The opening layout near A0 had 5 node and 4 edge texts at 7999, with zero intersecting label pairs. At 8000/8001 it had 5 and 5 with one overlap and two clipped labels. No sampled visible text below 10 CSS px. Retain this readability issue. Browser RSS sampling was added after 7999. Raw outputs remain temporary.

Next: repeated matched grid runs, implement a Rust scene and incidence update with explicit invalidation and compare the complete live outputs. Measure the expensive fallback separately. No product speed conclusion.

## M2 · 2026-12-29 UTC · executable Rust/Wasm candidate

Standalone dependency-free crate, no root workspace membership. Set CARGO_TARGET_DIR to a new temporary directory. From this directory run `cargo test`, `cargo clippy --all-targets -- -D warnings` and `cargo build --release --target wasm32-unknown-unknown`. Set W to $CARGO_TARGET_DIR/wasm32-unknown-unknown/release/canvas_delta.wasm. From repository root use `node research/cloud_canvas/adapter_test.mjs "$W"` and append `--wasm "$W" --grid --rounds 3` to the lab command. Omit --wasm for the matched reference. The harness injects only after initial graph loading and counts actual Rust invocations and patches. The memory ABI contains slots, epochs and dirty flags only. The adapter rebinds every fact, checks live geometry/styles independently, and defers unsupported topology to production scene reconciliation.

Passed three native tests (500 mutation steps), Clippy after changing chunks_exact to as_chunks, release Wasm build, 120 Node comparisons to real graph-view plus snapshot isolation, A–B–A, revision changes and three invalid-index fallbacks. In Chromium the same-pair edit invalidated two accounts and three incident relationships and rebuilt zero incidence lists. Candidate runs at 7999, 8000, 8001 and 8002 reached the actual G6 item path. The first two candidate launches initially failed during Playwright function assignment, then ran after assigning within a closure. Server delta at 8002 confirmed. At 7999 the retained scene eliminated much of changeData cost, but comparing full JSON rows was expensive. At 8001 the initial adapter increased index time. No general speed claim.

Uncontrolled initial row order caused different native exemplar items in graph-scene.js:437. In a diagnostic 8000 pair two node and two edge selected styles differed, all other compared model fields matched. Eight pixels near a toolbar control differed on add, zero on remove. Preserve the discrepancy. Added --ordered for a deterministic initial exemplar before timed reads, without sorting subsequent reads. First profiling runs overlapped diagnostics and are exploratory. Next: repeat serialized measurements with stable initial geometry, improve adapter cost, validate paging, stale reads, interactions, exports, memory and readability.
