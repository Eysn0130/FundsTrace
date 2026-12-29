# FundsTrace canvas performance research

## Persistent goal and ownership

Active research goal · implementation and verification in progress. Read the newest entry at the end for current results and the next step. Earlier checkpoints are linked below.

Build and exercise an independent Rust crate for incremental indexing and scene updates in the actual G6 4.8.19 workspace. Use an isolated adapter, browser harness and existing authoritative reads. Leave financial computation and decisions with the application. Evaluate Wasm or a Worker on matched evidence, including copy and scheduling costs.

- Sole owner is Cloud MAIN thread 3 in Eysn0130/FundsTrace, branch `codex/cloud-canvas-rust`. Continue this designated candidate from `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3` (tree `b026d77bc265e9c24dba2dd13ca3ae56164c9cae`). The remote main head also matched the base at M0 inspection. Never retarget.
- Only version files under `research/cloud_canvas/`. Read production sources, tests and documentation without modifying them. Leave import, identity, money, tracking decisions, 2+1, models and the root native crate untouched. No edits to other branches, workspaces, PRs, CI, tags or releases. No force, reset, rebase or cleanup of others' work.
- Use this Cloud workspace alone. Synthetic ground truth, isolated temporary services, fresh temporary databases, build output and browser profiles outside the checkout. No business, private or sealed inputs, shared machines or outside compute. Keep the confirmed thread configuration unchanged. Stop before a forced switch. No delegation, external models or independent agent review under this authorization.
- On resume read this file and Git state first. Check branch, HEAD, status and remote tip. Preserve unexpected work and resolve divergence without overwriting it. Resume the pending step. At milestones and before compaction append evidence, regressions, failures and next steps here, check the complete diff against the base, commit only authorized paths, push normally to this exact branch and verify the remote SHA. Identify the checkpoint commit and tree via Git and the thread receipt.

## Acceptance and evidence index

Only the user's active long-term goal defines completion. Timings apply to synthetic Cloud runs and carry no release acceptance. [The M0–M47 log](CHECKPOINTS.md) preserves the original plan, commands, failed attempts and follow-ups verbatim. Later checkpoints continue below.

| Area | Required property and evidence so far |
|---|---|
| M0–M1 · environment and baseline | Read production and test contracts. Consulted the project-pinned Modern Web Guidance 1.0.2 at 2b4aa13a72dd47cd135b06ce5abfccd92e19b24f and targeted Electron 44.7.2 before material changes. First timed the real table → PUT → graph → G6 path at 7999, 8000 and 8001. Use 8002 as a control for 8000 unaffected accounts. |
| M2–M4 · hot path | Independent Rust crate and real G6 4.8.19 via Wasm. Require exact ordered maps, directed incidence, complete facts, references, geometry, drawing, camera and hits. See [first measurements](MEASUREMENTS.md) and [served comparisons](SERVED.md). Index cost was mixed. A 7999 regional repaint differed. |
| M3–M8 · ledger and stale reads | Page all observations and events at 50 from the real graph through original evidence, preserving amounts per currency, unknowns, ranges, IDs, directions and rivals. Verify binding generations, revision, A→B→A switches, conflicts and lost receipts. The unmodified edge drawer displayed 500 of 501. The synthetic pager avoids that truncation. See [controlled validation](VALIDATION.md). |
| M5–M12 · visual and operator behavior | Retain every visible relationship and all label content and manual geometry. Compare complete scene, crossing owners, pan, zoom, select, drag, history, restore, exports, peak memory and input latency. Preserved style, lazy enumeration and exact anchor regressions. Pinned Linux renderer is distinct from installed desktop acceptance. |
| M9–M16 · limitations and remedies | [Diagnostic trials](DIAGNOSTICS.md) include long sessions, cancellation, mixed row costs, 1002 source observations, hover, cold restore, export and dense placement. Ordinary fit exports remain tiny at scale. Dense stroke contacts and live bitmap differences remain. Optional reader and guarded repaint provide additional access and separate evidence. |
| M17–M25 · extended controls | [Current evidence](RESULTS.md) records full print verification, paired source and history, all 501 counterparty links, conflicting read checks, stable hit order on reordered hubs and membership at both sides of the threshold. The 1024-member native review cap still applies. |
| M26–M33 · serial controls | [Measurements](RESULTS.md) separate the index, label placement, 84 source pages, held cancellations and trusted gestures. M35 withdraws the early server disconnect timings. The optional original-camera sweep kept coverage but showed unresolved label overlaps and misses. Native paired originals passed. A source menu timed out at five events. |
| M34–M39 · live timings, cancellation and memory | [Matched V5 matrix](MATRIX.md) compares 320 measured edits. The corrected first-body ASGI checks and V6 rotating hub memory high-water tests are in [Results](RESULTS.md). V6 used 2.75 MiB of Wasm capacity versus 273 MiB for V5 at 8000 rotations. |
| M40–M47 · regional text, replay and original evidence | [Equal-order replays](MATRIX.md) matched all 42 paired views. [Interaction results](INTERACTION.md) cover exact cold controls, reserved DOM space, improved worker frame gaps with worse wall time, rejected stale proposals, and real two-row events through page 11. Remaining issues include stroke contacts, low contrast sites, tiny fit text, wrong owners and live image differences. |
| Current comparison | Separate functional adversarial controls from serialized timing. Include full application and an additional full-index renderer control. Retain p95, worst, RSS, failures, copy costs and all visible regressions. Formal business, installed desktop, independent review and release gates remain separate. |

Reproduce with [the workbench and verification commands](README.md). This Cloud session uses temporary tools in /tmp/ftcanvas, with the latest Wasm at target-v6/wasm32-unknown-unknown/release/canvas_delta.wasm under that directory (SHA-256 c9ff909ace628fe6b4f9d391db833886ac3e7e166ef34597fd037daf477baecc). Check the binary or rebuild before use. Python 3.11.18, Node 22.22.1, Rust 1.101.0, Chromium 156.0.8078.79, pinned Linux Electron 44.7.2 with Chromium 152.0.7977.149. No generated outputs belong in Git.

## M48 · 2026-12-29 UTC · all node originals

[The live node run](INTERACTION.md#a-visible-original-for-each-of-1002-observations-on-one-node) finished at 16:57 UTC. Each of the 1002 observation IDs opened its actual article through the native review. Checked every ordered cell, file, physical row and DOM entry. Median / p95 / worst through closing were 9350.90 / 12333.63 / 16593.89 ms. The review dominated. The final collected heap was 0.85 MiB above the opening heap. The different final page prevents a leak inference. All 501 incident pairs, both repeated originals, removal, undo, redo and undo passed.

Next exercise negative controls for retired scene updates, unsafe observation tokens on saved camera reads, snapshot and hover invalidation. Then run the new live caption chooser and directed source oracle, the large offline reader sweep, serial matched edits, gestures, memory and focused regressions. No concurrent timed process remains from the source runs.

## M49 · 2026-12-29 UTC · single-use scene plans and exact camera IDs

[The interruption tests](INTERACTION.md#scene-and-snapshot-retirement) reproduced 54 missed guard expectations out of 76 before correction. Failed-screen snapshot, single-element array ID and pending hover controls failed too. Hold the authority fields by value. Require the active revision and publication on plan entry and during render, and validate source IDs before accepting a saved camera. All new checks passed on the corrected adapter. Both 120-step comparisons and the 30 row cases passed.

Six serial browser checks passed including both smoke sizes, switch and conflict cases, lost receipt, stream supersession, 72-account cold camera and the 8000-account fractional cold clone and worker failures. Next run the live chooser on deliberately coincident labels and the additional directed source checks before the large export, performance, interaction and lifetime comparisons.

## M50 · 2026-12-29 UTC · every visible caption

Added the optional live chooser to the workbench via `--captions` or `--all-tools`. [The four browser configurations](INTERACTION.md#choosing-a-live-caption-behind-a-different-pick) verified exactly 144 and 16000 overview captions in each theme and all in-window labels including clipped ones. Each deliberate overlap had three wrong native center owners. Separate actions reached the correct account and edge observation rows in the drawer. The first compact fixture omitted the target nodes. With both pairs moved within the smaller plot, all six target labels were required visible and the same fixture passed at both widths. Twenty opens per view yielded 242.7 and 193.6 ms p95 on the large overview lists. The slowest frame gap was 163.5 ms.

The seven combined checks, strict Chromium 144 and pinned Linux Electron 144 completed. Different paint orders persisted on Electron despite two matching bitmaps. Archived M34–M47 in CHECKPOINTS.md. Next strengthen the original-row comparison with separate checks of every relationship's direction and totals through history, then run the large export sweep and serial V6 performance, motion, interaction, retention and regression suites.

## M51 · 2026-12-29 UTC · directed original evidence

[The stricter route check](INTERACTION.md#direction-and-membership-after-removing-a-pair) rejects an exchange of two equal-value reciprocal pairs and corrupt IDs, totals and ranges. Both small pilots and all five full combined cases passed. They include 2514 events and 5028 observations at the required boundaries, with exact surviving positions and camera through all four history actions. Clarified that M50 opened native observation rows. Original article verification is in M48.

A new synthetic negative control found valid payments with no two-ended relationship. The old optional pager showed 0 of 1 on a terminal-only account, 3 of 8 on a mixed account and 0 of 2 on the unknown-direction source account. The name-only counterparty had the right ID but an empty account cell. The graph itself showed the correct subtotal and no false edges. The pending fixture is excluded here. Next verify a guarded, tracked, exact-account observation read for these rows, adverse and adversarial source controls, the full offline sweep and the V6 matrix, gesture, lifetime and regression runs.

## M52 · 2026-12-29 UTC · node-only membership

[The mixed-account test](INTERACTION.md#payments-without-a-second-account) now finds all 54 mixed IDs and every other expected posting across five nodes in both views. The test exposed five further invalid replies on the first implementation. The corrected reader denied all 21 and discarded all three withheld second pages. A clean retry passed. The 57 entries are synthetic and preserve the two account-less source observations with unknown direction. No graph relationship was added.

The optional six-article check still fails on the fifth row. Four native source articles passed after fixing the expected CSV member. The production context endpoint returned 422 with both directions absent, even though the verified source still exists. Next expose this narrow original through the isolated adapter, exercise the 501-row mixed node, strengthen the rival checks, then continue the full sweep, serial V6 timings, gestures, memory and regressions.

## M53 · 2026-12-29 UTC · registered originals with no stated side

[Both original articles](INTERACTION.md#original-evidence-for-unknown-direction) passed through the isolated reader. The first attempt compared the registration and journal dispositions as one field and rejected a valid row. The test now verifies their separate meanings and both physical locations. The 504-observation fixture passed both 501-entry views, four ordinary reviews, both unknown rows, 21 account faults, 11 server refusals, 23 altered replies and eight delayed reads including drawer A→B→A. Three widths retained all original cells. Product context still returned 422 for both unknown entries. A subsequent unrelated rival probe printed the expected two candidates and locations, but its combined shell ended nonzero with no reported traceback. It does not count as a passing rival test.

Maintainer follow-up FT-AUDIT-3-1229 is active. Inspected the published text scope and the outgoing changes. The prior scope contains a generic Cloud checkout location and a literal PNG prefix used in a test. No generated images, logs, private inputs or original files were added. Use a generic non-routable author and committer on new checkpoints. Preserve the earlier commits.

Next check the registered source against a different real synthetic registration, active second case and canvas, late responses and rebind recovery. Recheck all pages and exact subtotals across removal, undo, redo and an actual process restart. Keep the old 0/1 and 3/8 controls, 501/513 pairs and natural-order paint failures. Then measure matched end-to-end pages, opens, interaction tails and peak memory serially at the large boundary, alongside the pending offline sweep, V6 edit comparisons, gestures, retention and regression runs. No production or release acceptance follows from this evidence.

## M54 · 2026-12-29 UTC · equal membership on a different canvas

The standalone `terminal_authority.py --wasm "$W"` control intentionally fails against M53. It creates two temporary canvases in the same case with identical tracked IDs, an existing second case with the same printed account and filename, and a distinct registered source in the first case. Both original rows matched all 28 cells. The case, different registered source, other case's source, other record in the same file, analysis revision, resolution revision and membership changes were refused for both. The server returned 200 on a changed canvas with the same ID digest and on each of the two changed generation fields. Six missed refusals. Browser checks had guarded their own view, but those checks alone did not distinguish the two server reads. The membership digest covers sorted IDs.

The M53 standalone detail run passed the native rival check and 40 denials. All five paired source reruns passed, including 499, 500, 501, 513 and 501 distinct counterparties, every page and removal, undo, redo and undo. The 513 boundary included 1026 observations. The controls were serial. No previous natural-order visual failure is retired.

Next bind a single registered original read to its opening scope before opening bytes. Repeat both service denials and browser rebinding, then walk every node page through actual history and a fresh process. The pending replay and interruption scripts are outside this negative checkpoint. Continue the large matched end-to-end measurements and remaining verification afterward.

## M55 · 2026-12-29 UTC · one registered read

[The two-canvas service checks](INTERACTION.md#reading-the-registered-row-on-the-intended-canvas) passed on both unknown entries. The 20 altered uses returned 409, including every M54 miss. Invalid registrations, consumed handles and missing handles also yielded no cells. Clean registrations recovered the correct ordered raw records. The separate served browser passed six articles, 11 invalid registrations, 29 altered responses and six delayed deliveries. The old 0/1 and 3/8 counts remain executable controls. The graph, full index and live G6 items agreed on the tested node subtotals, ledger counts and directed relationships.

The disposable backend and browser replay is now running separately. Next verify late deliveries during actual case and canvas rebinds, all pages and per-currency subtotals through history, and a cold restart with a new browser and service process. Then measure same-input opening and paging p95, end-to-end input and memory around 7999/8000 and complete the remaining serial suites. The native context still has no account side to open for these two observations. This adapter remains research only.

## M56 · 2026-12-29 UTC · late service responses on both bindings

The [new replay](terminal_replay.py) held a completed account page and an original article across each native canvas and case switch, A→B→A. B had the same membership on the other canvas and a separate 0.41 unknown posting on the other case. Four cancelled responses were released after fresh evidence appeared. All four left the replacement drawer unchanged and rejected old actions. Release through two frames took 20.4 and 20.0 ms on the canvas and 26.0 and 13.7 ms on the case. Both fresh registrations and the exact 28-cell articles were usable after the switch.

On the small case all five nodes passed both paging modes at opening, removal, undo, redo and undo. The 0.05 incoming payment moved CNY between 0.09 and 0.04, leaving incoming EUR 0.02, outgoing CNY 10.09 and outgoing EUR 0.06 unchanged. Each prior original handle was refused after the membership changed. The independent edge-only check correctly lost all single-side IDs each time.

The same run is continuing with the unknown observation history and cold process restart. Next exercise the 501→500→501 node with all pages through history and restart. Three pending latency harness files remain outside this checkpoint awaiting pilots. Subsequent work includes matched opening, paging, visible input and memory around 7999/8000, the rival and paired controls, full offline sweep, V6 matrix, gestures, retention and regressions.

## M57 · 2026-12-29 UTC · fresh backend and browser

[The complete small restart replay](INTERACTION.md#two-source-histories-and-an-independent-restart) passed with ten complete states. Both undo and redo cycles conserved all directed amounts and per-currency subtotals. Removing or restoring the unknown source affected its source counts alone. All 100 pages, 272 displayed entries, ten nine-cell originals and eighteen 28-cell originals matched. The new process rejected the outstanding read from its predecessor, and the fresh browser re-opened both registered unknowns with empty history.

The same-input trusted paging pilot and the extended 501-row history, 51-terminal faults and stronger rival checks are queued in one serial run. The pending scripts are outside this evidence checkpoint. Continue through the matched large measurements, full offline sweep and remaining V6 work. The adapter results do not clear formal product acceptance.

## M58 · 2026-12-29 UTC · trusted paging pilot

[The first matched paging run](PAGING.md#first-pilot-and-failure-control) used the same synthetic backend, two real membership changes and trusted input for both arms. It passed the declared rows but the strict report failed with nine differences. Natural download and paint orders differed in every view. On the fan all IDs, events and relation contents matched, yet observation and relationship sequences differed. All four bitmaps matched. The edge camera clipped a label and the fan overlapped a control. Worst gaps were 189.9 and 143.9 ms and both profiles added 13 listeners after first use. The one-round pilot cannot support a speed claim.

The extended history and fault runs started from this reader and are still active. Keep them intact. Next isolate the drawer's page sequence from the natural draw sequence, then repeat with a full fan and at 7999, 8000 and 8001. Retain live order and bitmap failures. Follow with the large reader sweep, V6 matrix, gesture, retention and regression checks.

## M59 · 2026-12-29 UTC · 501 rows through a cold restart

[The six-state boundary replay](INTERACTION.md#crossing-the-final-page-boundary-during-history) passed. The visible mixed account changed from 501 to 500 entries twice. Removing the 4.98 EUR outgoing posting changed only that subtotal from 622.50 to 617.52. Across all five nodes both views covered 176 pages and 6080 row appearances. Checked six native nine-cell articles, 12 isolated 28-cell articles, all four real case and canvas holds and the fresh browser and service. The product context returned 422 on all 12 unknown originals. The adapter inferred no side. The 0/1 and 3/8 failures remain in the earlier small control.

The 51-terminal fault run and strengthened rival check are running serially. The pending timing scripts and rival changes remain separate. Next preserve their results, exercise the exact node drawer order and run matched serial page timings, the large reader sweep and the remaining V6 comparisons and regressions.

## M60 · 2026-12-29 UTC · rival evidence and rejected replies

[Both serial controls](INTERACTION.md#rival-articles-and-visible-rows) passed. Verified every ordered cell in three rival articles, two candidates, seven review rows, the separate 0.00 to 74.82 graph and 0.00 to 37.41 anchor bounds in CNY, 84 full event and observation pages, 501 incident rows, 44 denials and five stale completions. The separate terminal check covered 21 account faults, 11 invalid registrations, 29 altered replies, nine delayed deliveries and six articles.

The next negative controls are running against the unchanged reader. They exchange a non-representative ID between valid paired events, change returned fields and place two wide IDs on opposite sides of the first page. Keep these failures and M58's live differences. The pending controls and longer profiling scripts are separate from this checkpoint. Next validate event membership and deterministic node page order through the existing reads and continue the serial comparisons.

## M61 · 2026-12-29 UTC · crossed source rows and a moving page boundary

Negative checkpoint against the M60 reader. On `source_lab.py --events 5 --challenge --all-tools` with and without `--fan`, each fresh page accepted all six altered event replies. Swapping the non-representative observation between two groups conserved every ID, representative and group size. The remaining probes changed the event reference, projected amount, unit, raw observation amount and memo separately. All 12 page checks failed. The ordinary aggregate review still verified ten observations. This failure concerns the research drawer's handling of changed replies.

`page_order_lab.py` failed at its first combined assertion. A diagnostic rerun isolated ordering. The drawer was ready with all 108 IDs and 50 visible entries. Their sequence differed from ascending source IDs including slots 50 and 51, where the fixture places adjacent integers above the safe JS range. All 54 directed links matched the declared observations in the index and G6. M58's matched live results are unchanged.

Next cross-check each proposed event member through the native observation read before enabling its row. Give the node's private page list a deterministic source-ID order without changing G6, authoritative facts or the event ordering. Rerun the failures and include delayed second-batch cancellation before the serial performance comparisons. The timing changes remain outside this checkpoint.

## M62 · 2026-12-29 UTC · source comparisons before event publication

[The new source checks](INTERACTION.md#per-event-evidence-and-exact-page-order) passed both order reads, all 12 failed M61 cases and another 12 on the 26-event fixtures. All four paired runs recovered cleanly. Their 52-observation adverse cases also withheld the second batch and superseded it. Release to two frames took 37.5 ms on the fan and 6.4 ms on the edge. Both history series passed. The independent 108-ID order control now passes through reload without changing graph, index or G6 sequence.

The adapter asks the native service for each proposed posting before displaying an event page. Its separate node lists use a declared ID order. Both arms will pay for the extra data. The pending benchmark and extended memory sampler have passed four unit checks and the sampler lifecycle check. The first two full paging pilots are queued serially. Next verify those pilots and the updated large source and fault cases, then run matched natural-order openings and all pages around 7999 and 8000. Preserve live visual differences through the offline sweep, edit, interaction, retention and regression runs.
