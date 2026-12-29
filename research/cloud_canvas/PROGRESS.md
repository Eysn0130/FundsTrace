# FundsTrace canvas performance research

## Persistent goal and ownership

Active research goal · implementation and verification in progress. Read the newest entry at the end for current results and the next step. Earlier checkpoints are linked below.

Build and exercise an independent Rust crate for incremental indexing and scene updates in the actual G6 4.8.19 workspace. Use an isolated adapter, browser harness and existing authoritative reads. Leave financial computation and decisions with the application. Evaluate Wasm or a Worker on matched evidence, including copy and scheduling costs.

- Sole owner is Cloud MAIN thread 3 in Eysn0130/FundsTrace, branch `codex/cloud-canvas-rust`. Continue this designated candidate from `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3` (tree `b026d77bc265e9c24dba2dd13ca3ae56164c9cae`). The remote main head also matched the base at M0 inspection. Never retarget.
- Only version files under `research/cloud_canvas/`. Read production sources, tests and documentation without modifying them. Leave import, identity, money, tracking decisions, 2+1, models and the root native crate untouched. No edits to other branches, workspaces, PRs, CI, tags or releases. No force, reset, rebase or cleanup of others' work.
- Use this Cloud workspace alone. Synthetic ground truth, isolated temporary services, fresh temporary databases, build output and browser profiles outside the checkout. No business, private or sealed inputs, shared machines or outside compute. Keep the confirmed thread configuration unchanged. Stop before a forced switch. No delegation, external models or independent agent review under this authorization.
- On resume read this file and Git state first. Check branch, HEAD, status and remote tip. Preserve unexpected work and resolve divergence without overwriting it. Resume the pending step. At milestones and before compaction append evidence, regressions, failures and next steps here, check the complete diff against the base, commit only authorized paths, push normally to this exact branch and verify the remote SHA. Identify the checkpoint commit and tree via Git and the thread receipt.

## Acceptance and evidence index

Only the user's active long-term goal defines completion. Timings apply to synthetic Cloud runs and carry no release acceptance. [The M0–M33 log](CHECKPOINTS.md) preserves the original plan, commands, failed attempts and follow-ups verbatim. Later checkpoints continue below.

| Area | Required property and evidence so far |
|---|---|
| M0–M1 · environment and baseline | Read production and test contracts. Consulted the project-pinned Modern Web Guidance 1.0.2 at 2b4aa13a72dd47cd135b06ce5abfccd92e19b24f and targeted Electron 44.7.2 before material changes. First timed the real table → PUT → graph → G6 path at 7999, 8000 and 8001. Use 8002 as a control for 8000 unaffected accounts. |
| M2–M4 · hot path | Independent Rust crate and real G6 4.8.19 via Wasm. Require exact ordered maps, directed incidence, complete facts, references, geometry, drawing, camera and hits. See [first measurements](MEASUREMENTS.md) and [served comparisons](SERVED.md). Index cost was mixed. A 7999 regional repaint differed. |
| M3–M8 · ledger and stale reads | Page all observations and events at 50 from the real graph through original evidence, preserving amounts per currency, unknowns, ranges, IDs, directions and rivals. Verify binding generations, revision, A→B→A switches, conflicts and lost receipts. The unmodified edge drawer displayed 500 of 501. The synthetic pager avoids that truncation. See [controlled validation](VALIDATION.md). |
| M5–M12 · visual and operator behavior | Retain every visible relationship and all label content and manual geometry. Compare complete scene, crossing owners, pan, zoom, select, drag, history, restore, exports, peak memory and input latency. Preserved style, lazy enumeration and exact anchor regressions. Pinned Linux renderer is distinct from installed desktop acceptance. |
| M9–M16 · limitations and remedies | [Diagnostic trials](DIAGNOSTICS.md) include long sessions, cancellation, mixed row costs, 1002 source observations, hover, cold restore, export and dense placement. Ordinary fit exports remain tiny at scale. Dense stroke contacts and live bitmap differences remain. Optional reader and guarded repaint provide additional access and separate evidence. |
| M17–M25 · extended controls | [Current evidence](RESULTS.md) records full print verification, paired source and history, all 501 counterparty links, conflicting read checks, stable hit order on reordered hubs and membership at both sides of the threshold. The 1024-member native review cap still applies. |
| M26–M33 · serial controls | [Measurements](RESULTS.md) separate the index, label placement, 84 source pages, held cancellations and trusted gestures. M35 withdraws the early server disconnect timings. The optional original-camera sweep kept coverage but showed unresolved label overlaps and misses. Native paired originals passed. A source menu timed out at five events. |
| Current comparison | Separate functional adversarial controls from serialized timing. Include full application and an additional full-index renderer control. Retain p95, worst, RSS, failures, copy costs and all visible regressions. Formal business, installed desktop, independent review and release gates remain separate. |

Reproduce with [the workbench and verification commands](README.md). This Cloud session uses temporary tools in /tmp/ftcanvas, with the latest Wasm at target-v6/wasm32-unknown-unknown/release/canvas_delta.wasm under that directory (SHA-256 c9ff909ace628fe6b4f9d391db833886ac3e7e166ef34597fd037daf477baecc). Check the binary or rebuild before use. Python 3.11.18, Node 22.22.1, Rust 1.101.0, Chromium 156.0.8078.79, pinned Linux Electron 44.7.2 with Chromium 152.0.7977.149. No generated outputs belong in Git.

## M34 · 2026-12-29 UTC · strict comparison and capacity follow-up

The new parity report reproduced the two live bitmap failures in the 144 moving control and isolated the model mismatch to the second edit. Strict mode passed both stationary 144 and 8000 controls. An older moving case at 7999 lacks frame metadata and initially caused a missing-key error. The revised CLI refuses it with an explicit diagnostic. Rechecked all four statuses. A wire permutation alone is reported separately. Insufficient or ambiguous evidence never counts as a pass.

The four-block live checkbox comparison is running alone, one arm at a time. In the first ten pairs at 7999, all models and caption positions matched but six bitmaps differed with changed draw order. All ten 8000 bitmaps agreed. The first block has yet to complete all sizes. No pooled conclusions.

Found a capacity risk in Rust when a new high-degree hub replaces the previous one at every structural edit. Next run a controlled rotating star, verify the entire output after each change and compare the fixed-hub high-water mark before any change to Rust. Preserve the existing V5 binary for the in-flight comparison. Pending separately are the regional reader list, original menu trace, off-thread curve check, additional serial comparisons, longer gesture, memory and provenance trials.

## M35 · 2026-12-29 UTC · cancellation measurement correction

Withdraw the old server disconnect timing in RESULTS.md, including the 0.18 ms edge event median. Static inspection of the installed Starlette middleware shows that the payload can be followed by an empty completion message. The old harness could wait a second time and replace the first observation with an immediate return from an already disconnected channel. The independent browser abort, stale result, row, timing and weak-reference checks remain recorded. M26–M33 are archived verbatim in CHECKPOINTS.md.

The first 80 edits of the V5 matrix completed. All 40 pairs had matching models, camera, caption content, positions and owners. Six live bitmaps differed, all at 7999. Block two is running with reversed arm order. Keep the current scripts and Wasm fixed until the four blocks finish. Then verify the new cancellation harness against multiple body parts, run all 100 replacements again with an uninterrupted negative control, and run the original and rotating hub memory trials. Continue to independent verification of the latest UI and versioned Rust experiments, moving-pointer, full-index, stable-order, pinned, endurance, provenance and regression work. Unverified harness and candidate edits are still outside this documentation checkpoint.

## M36 · 2026-12-29 UTC · four complete V5 blocks

[Live matrix](MATRIX.md) records the original and served candidate across 320 trusted edits. The matrix and summary finished successfully. The separate strict comparison exited 1 as expected on observed differences. Models, camera, caption boxes, text, clarity counts and owners matched in all 160 pairs. At 7999 all 40 drawing orders and 21 live images differed. Repeat runs of the original and candidate separately differed on 8 and 9 images out of 20. At 8000, 8001 and 8002 all images agreed. At 7999 retained rendering was faster while indexing was slower. At 8000 and 8001 both edit directions regressed on p95. No general speed claim.

Actual gaps in the server-thread RSS sampling reached 2629.2 ms. Preserve these results as partial estimates and isolate the sampler for subsequent comparisons. The V5 hub stress and first-body cancellation suite are running serially. Next reproduce the capacity defect, verify a focused Rust correction, and check independent replay using identical row order, payment checkbox and geometry. The separate reader, curves and source-menu changes still await their browser trials.

## M37 · 2026-12-29 UTC · verified body cancellation

The replay of separate payloads and a final empty marker passed both controls. Ten smoke replacements and 100 measured replacements passed with exact rendered order and no watched retired records reachable after the collection checks. Every live response had two body messages. All five uninterrupted controls stayed connected. All 100 interrupted holds observed the disconnect after dispatch. The [corrected observations](RESULTS.md#corrected-server-cancellation-observations) replace the withdrawn server times. The edge-event median from dispatch to disconnect was 36.38 ms. The 0.20 ms browser signal and the 19.65 ms stale promise settlement used separate endpoints.

The rotating star reached 273 MiB Wasm capacity with V5, compared with 2 MiB for the fixed star. The new Rust regression reproduced historical capacity retention at slot 36. The focused correction passed the first 12 Rust tests and JS checks. The V6 matched rerun and clean build are next to verify before publishing Rust. Pending independent observer, checkbox replay, regional reader, curves, source menus and the additional serial browser series.

## M38 · 2026-12-29 UTC · capacity correction in Rust

The same 8000-slot directed star was fixed or rotated through every slot on V5 and V6 in the browser. All 192064001 fixed-hub and 320032003 rotating-hub words per build checked against the independent formula, including the retained first snapshot. After a failing native regression on V5, shrink only disproportionately large touched lists after structural refill. Rotation now finished at 2.75 MiB of linear memory instead of 273 MiB. Fixed stayed at 2 MiB. The single worst rotating update regressed from 32.0 to 44.5 ms. [Capacity and build evidence](RESULTS.md#v6--memory-when-the-hub-changes) includes the clean rebuild, 12 Rust tests, Clippy and the JS integration tests. Use V6 for the next measurements.

The new out-of-process sampler is being checked separately, including 16000 hub rotations. Next repeat the original controls with better sample coverage and validate the shared checkbox replay. Continue the optional reader and worker changes, source reachability and remaining serial workloads. All still-unverified paths are excluded from this commit.

## M39 · 2026-12-29 UTC · sample coverage and repeated hub rotations

[Observer tests](RESULTS.md#independent-rss-observer) passed during a deliberate 1250 ms runner lock hold and exception shutdown. Repeated both fixed and rotating 8000-hub workloads on V5 and V6. The exact capacity and snapshot counts repeated. The worst sampling interval across the four sequences was 265.9 ms. V6 reached 3.25 MiB of index Wasm at 16000 rotations and 1.25 MiB over 20000 changes at 512 accounts. No missed outputs. The finite traces retain the distinction between process RSS and linear-memory capacity.

Next verify the equal-order checkbox replay and existing direct editor replay, the reader at both widths, real-worker results and source-menu interaction. Keep subsequent performance controls serialized and separate from these correctness trials.

## M40 · 2026-12-29 UTC · text in every region

The optional offline reader now opens a populated region and provides a separate dialog for every touching caption and its export fields. Verified both widths, all 144 labels and bodies of all 72 nodes, ID ordering, 50-row navigation, keyboard focus, resize and exact camera return. One caption accounted for four sampled wrong owners across the original wide and narrow sweeps and remained accessible. Explicit placement reduced 13 overlapping pairs to nine with no sampled misses. All 15 ratios survived. [Full measurements](RESULTS.md#regional-text-and-explicit-label-placement) retain clipping, tiny original fit text and the remaining overlaps.

Pending large reader sweep and large precision control. The optional worker pilot declined the 8000-account scene and failed its expected held-result test. A 72-account cold comparison detected automatic route coordinate rounding by the existing snapshot collector at static/app.js line 11022. Diagnose and verify both before including any worker change. Source menu and repeated row-order replay checks are in progress.

## M41 · 2026-12-29 UTC · repeated production-order replay

The 144-account [checkbox replay](MATRIX.md#same-order-replay-through-the-real-checkbox) had 7 different orders over 7 independent projections. All 11 views matched. The first trial stopped on a composite readiness assertion. The subsequent diagnostic found zoom 0.9999999999999999 on both arms in every edit. Adopted the timing matrix's existing 1e-15 tolerance only for checking unit zoom. Camera equality across arms remains exact. The two-round high-degree direct control passed 9 views including 2739 crossing pairs. Five adversarial order tests passed.

Both small source-menu trials reached the expected removal action and completed history. New per-original timing and memory instrumentation awaits verification. Separate exact snapshot trials passed two 72-account cold clones including a fractional manual bend. The 8000 graph had 288 broad-phase edges, above the optional worker's previous bound. Check the new control-polygon filter against independently observed obstacles before acceptance. The large reader sweep is running. Next run large equal-order replays, the worker and adverse controls, full source history and original rows, and the remaining timing and endurance series.

## M42 · 2026-12-29 UTC · source menu, visit cost and large export

[Interaction evidence](INTERACTION.md) records two ten-original edge trials, both now completing remove and history, and a five-relationship node pilot timing all ten original articles. All source checks passed. The edge-menu timeout remains in the record. At 8000 the 289-region wide sweep verified 16000 labels and 8000 bodies and all 578 sampled owners. Narrow was sampled at the two extremes. The large streamed-ID export check passed.

The revised curve capture narrowed the conservative index query to exactly the 20 bodies and 23 paths independently observed. Three changed curves reduced sampled contacts from 7 to 4, survived undo, redo and inverse edits, and passed exact cold restore. The test rejected delayed, corrupt and non-improving results. A screenshot and separate sibling-control measurement then found a caption behind the legend at both sizes, despite all G6 center checks passing. Fix and rerun before publishing the optional route work. A full-width and narrow export sweep, remaining replay, source, gesture, memory and matrix tests follow.

## M43 · 2026-12-29 UTC · large equal-order replays

At 7999, 8000 and 8001, [the four V6 paired replays](MATRIX.md#large-equal-order-checkbox-results) passed 52 real checkbox edits. All 42 paired views, 30 full drawing comparisons and 72 crossing samples agreed. These include reversing order on addition at DPR 2. Live natural-order failures remain in the results. This isolated control aligns order and does extra checking.

Five new attempts at 72 and 8000 still failed the visual assertion after reserving the legend and minimap as placement obstacles. All 60 center picks passed in each dense view. The original legend still clipped A39 → A40 because moving its amount alone did not find a usable position. Next validate temporary placement of the existing key on empty space, including an independent sibling and path check. A 72-account reader pilot at both widths with explicit placement passed all 32 regional views. Continue the large export, source, full-workbench, serial matrix, interaction and lifetime trials.

## M44 · 2026-12-29 UTC · dense controls, curves and precise cold restore

[Six dense Chromium checks](INTERACTION.md#the-dense-viewport-and-the-dom-controls) passed across 72 and 8000 accounts including light DPR 2. All 80 Rust placement vectors matched the exhaustive reference. Retiring a displaced minimap during navigation initially moved the next target 144 px. With the corrected lifetime, the same two physical presses and two keyboard activations reached 1.44× and returned to 1×. All 60 G6 picks and five DOM targets passed. At 8000 five sampled foreign path contacts persisted after the worker and the light label-only trial retained 759 glyph sites below contrast 4.5.

[The optional worker](INTERACTION.md#optional-automatic-curves-and-exact-restoration) reduced the large search's p95 frame gap from 369.2 to 21.7 ms but p95 wall time rose to 380.2 ms. No worker was needed for the 72-account negative control. The real delayed input, invalid slot and bad-quality checks, exact pose travel, both membership edits and cold restore passed. The pilot and earlier legend, camera and rounding failures remain recorded. Only verified dense and restoration paths are included here.

Next stress positive worker replies at retirement, exercise the combined options in Chromium and Linux Electron, then continue source, export, timing, interaction and lifetime runs. The isolated V6 binary remains unchanged.

## M45 · 2026-12-29 UTC · integrated candidate and stale replies

The full `--all-tools` workbench and the combined interaction, lifetime, offline reader and gesture pilots passed. [The integration evidence](INTERACTION.md#combined-workbench-binding-guards-and-frame-visibility) includes all 15 rejected positive worker proposals, withheld timeout, 20 worker terminations and retained camera and geometry. The PNG and PDF retained nine text overlaps and seven contacts with bodies. A new frame check detected a DOM sibling over an otherwise correct G6 owner at 72 and 8000. Both 144-account ordered Chromium trials passed the strict check. The Linux Electron live controls differed in three of four images with changed drawing order.

Next verify provenance, menu and history at 499, 500, 501 and 513 events. The sequential run started at 13:52 UTC, with the final case set to visit each original behind 501 node relationships. Preserve the per-record log and any timeouts. Continue the full large reader sweep at both widths, repeated browser and pinned comparisons, motion, memory, interaction and production regression controls. V6 Wasm SHA-256 was rechecked before the new source series.

## M46 · 2026-12-29 UTC · two boundary populations

Both [V6 boundary cases](INTERACTION.md#confirmed-pairs-at-the-500-event-boundary) passed all 998 and 1000 source observations. The representative original rows matched every field. Page-10 pair removal, undo, redo and final undo passed. The 501-event aggregate run has verified the first 350 original records. The 513-event refusal and the fan-out DOM visits are queued in the same isolated sequence.

Rechecked the pinned modern-web-guidance@1.0.2 native dialog, accessibility, scrolling, responsive table and long-task guidance and desktop/package.json Electron 44.7.2. Next test an explicit, camera-preserving way to choose a particular live caption when G6 gives one owner at a coincident point. Verify both its account and its relationship actions against the native drawers and full source IDs. The draft is excluded from this checkpoint. Continue the combined large sweep, timing and regression plan after provenance.

## M47 · 2026-12-29 UTC · records beyond 500

The 501-event and 513-event [edge runs](INTERACTION.md#one-beyond-the-boundary-and-one-beyond-the-native-review-limit) completed 11 event pages and 21 observation pages each. The former verified every source cell and position for all 1002 IDs under the native aggregate review. The latter showed the native 1024-member cap, made no partial aggregate request and still paged all 1026 observations. Both final-pair history sequences passed.

The 501-counterparty browser case started at 14:15 UTC. All 1002 observations were represented by 501 events on 11 pages. Actual original-article visits have begun and are recorded per observation in the isolated temporary log. Keep this measured sequence alone until it finishes. Then exercise the new coincident-label checks, large reader sweep, paired timing, gestures, endurance and regression controls. This checkpoint only updates the verified edge evidence.

## M48 · 2026-12-29 UTC · all node originals

[The live node run](INTERACTION.md#a-visible-original-for-each-of-1002-observations-on-one-node) finished at 16:57 UTC. Each of the 1002 observation IDs opened its actual article through the native review. Checked every ordered cell, file, physical row and DOM entry. Median / p95 / worst through closing were 9350.90 / 12333.63 / 16593.89 ms. The review dominated. The final collected heap was 0.85 MiB above the opening heap. The different final page prevents a leak inference. All 501 incident pairs, both repeated originals, removal, undo, redo and undo passed.

Next exercise negative controls for retired scene updates, unsafe observation tokens on saved camera reads, snapshot and hover invalidation. Then run the new live caption chooser and directed source oracle, the large offline reader sweep, serial matched edits, gestures, memory and focused regressions. No concurrent timed process remains from the source runs.

## M49 · 2026-12-29 UTC · single-use scene plans and exact camera IDs

[The interruption tests](INTERACTION.md#scene-and-snapshot-retirement) reproduced 54 missed guard expectations out of 76 before correction. Failed-screen snapshot, single-element array ID and pending hover controls failed too. Hold the authority fields by value. Require the active revision and publication on plan entry and during render, and validate source IDs before accepting a saved camera. All new checks passed on the corrected adapter. Both 120-step comparisons and the 30 row cases passed.

Six serial browser checks passed including both smoke sizes, switch and conflict cases, lost receipt, stream supersession, 72-account cold camera and the 8000-account fractional cold clone and worker failures. Next run the live chooser on deliberately coincident labels and the additional directed source checks before the large export, performance, interaction and lifetime comparisons.
