# FundsTrace canvas performance research

## Persistent goal and ownership

The 2026-12-30 stage is closed. Read the [final handover](HANDOVER.md#final-handover) and M99 for measured results, limits and resumption conditions. The earlier plans below are historical.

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
| M48–M52 · complete and missing observations | [Source checkpoints](SOURCE_CHECKPOINTS.md) include all 1002 original articles, 16000 captions, publication retirement, all 501 incident pairs, the 513-event native limit, and initial failures of the incident-only node list at 0 of 1, 3 of 8 and 0 of 2. |
| M53–M60 · authority and histories | [The extended checks](INTERACTION.md#original-evidence-for-unknown-direction) cover both unknown originals through exact registration, altered and delayed reads, competing sources, A→B→A, complete 501-row history with process restart and rival bounds. The native context still returns 422. [The initial pager comparison](PAGING.md) failed on natural order and fan sequences. [The checkpoint record](SOURCE_CHECKPOINTS.md) retains the failed attempts. |
| Current comparison | Separate functional adversarial controls from serialized timing. Include full application and an additional full-index renderer control. Retain p95, worst, RSS, failures, copy costs and all visible regressions. Formal business, installed desktop, independent review and release gates remain separate. |

Reproduce with [the workbench and verification commands](README.md). This Cloud session uses temporary tools in /tmp/ftcanvas, with the latest Wasm at target-v6/wasm32-unknown-unknown/release/canvas_delta.wasm under that directory (SHA-256 c9ff909ace628fe6b4f9d391db833886ac3e7e166ef34597fd037daf477baecc). Check the binary or rebuild before use. Python 3.11.18, Node 22.22.1, Rust 1.101.0, Chromium 156.0.8078.79, pinned Linux Electron 44.7.2 with Chromium 152.0.7977.149. No generated outputs belong in Git.

## M61 · 2026-12-29 UTC · crossed source rows and a moving page boundary

Negative checkpoint against the M60 reader. On `source_lab.py --events 5 --challenge --all-tools` with and without `--fan`, each fresh page accepted all six altered event replies. Swapping the non-representative observation between two groups conserved every ID, representative and group size. The remaining probes changed the event reference, projected amount, unit, raw observation amount and memo separately. All 12 page checks failed. The ordinary aggregate review still verified ten observations. This failure concerns the research drawer's handling of changed replies.

`page_order_lab.py` failed at its first combined assertion. A diagnostic rerun isolated ordering. The drawer was ready with all 108 IDs and 50 visible entries. Their sequence differed from ascending source IDs including slots 50 and 51, where the fixture places adjacent integers above the safe JS range. All 54 directed links matched the declared observations in the index and G6. M58's matched live results are unchanged.

Next cross-check each proposed event member through the native observation read before enabling its row. Give the node's private page list a deterministic source-ID order without changing G6, authoritative facts or the event ordering. Rerun the failures and include delayed second-batch cancellation before the serial performance comparisons. The timing changes remain outside this checkpoint.

## M62 · 2026-12-29 UTC · source comparisons before event publication

[The new source checks](INTERACTION.md#per-event-evidence-and-exact-page-order) passed both order reads, all 12 failed M61 cases and another 12 on the 26-event fixtures. All four paired runs recovered cleanly. Their 52-observation adverse cases also withheld the second batch and superseded it. Release to two frames took 37.5 ms on the fan and 6.4 ms on the edge. Both history series passed. The independent 108-ID order control now passes through reload without changing graph, index or G6 sequence.

The adapter asks the native service for each proposed posting before displaying an event page. Its separate node lists use a declared ID order. Both arms will pay for the extra data. The pending benchmark and extended memory sampler have passed four unit checks and the sampler lifecycle check. The first two full paging pilots are queued serially. Next verify those pilots and the updated large source and fault cases, then run matched natural-order openings and all pages around 7999 and 8000. Preserve live visual differences through the offline sweep, edit, interaction, retention and regression runs.

## M63 · 2026-12-29 UTC · repeated complete page walks

[Both matched pilots](PAGING.md#repeated-pilot-with-51-entries) agreed on all declared row checks, origins, page contents and sequences. The 80-account comparison covered two rounds and the 600-account comparison walked 501 entries in each main view. The strict reports still failed with 18 and nine differences. All natural wire and draw orders differed, as did each fan bitmap. At 600 the fan showed 18 clipped captions and two centers covered by controls. Full JS and Rust had worst gaps of 170.9 and 269.2 ms, and active combined peaks of 1262.29 and 1310.66 MiB. The first Rust mixed opening was slower. No speed claim.

All four schedule, timing, comparison and sampling tests passed, including the original M58 failure report. The independent observer's busy-run and interrupted-run checks passed. M48–M60 are archived verbatim in [the source checkpoint record](SOURCE_CHECKPOINTS.md).

Three separate equal-order controls at 80, 600 and 8000 and the updated adverse, history, 499–513 paired cases, cancellation, hub, wide-ID and binding checks are queued in one serial run. Next retain those results, run repeated complete natural page profiles at 7999, 8000 and 8001 and continue the full offline sweep, edit, interaction, retention and regression runs. Check access to the clipped and obstructed captions separately.

## M64 · 2026-12-29 UTC · ordered comparisons and a transport assumption

[The separate ordered controls](PAGING.md#ordered-controls-and-the-first-8000-account-failure) at 80 and 600 passed strict comparison across 12 paired views. The clipped text and covered centers remained. The 8000 control failed before timing. Its harness expected two streams even though a request with a valid prior frame gets JSON references. The new setup check records the actual response type and reuse for all three graph requests. Five unit tests and the four previous log checks passed. Live validation of this new check is pending.

The 51-terminal repeat reached all 21 account faults, 11 registration refusals, 29 altered replies and nine delays. Its next assertion stopped on a harness KeyError. The browser returns the sort message in `notice`, while the diagnostic log calls it `status`. Corrected that field before the queued history run. This attempt does not count as a completed terminal replay.

The independent serial queue is continuing with rivals, history, paired, cancellation, hub, precision and binding tests. Next rerun the 51-terminal check and the corrected 8000 setup, then verify the obstructed captions and run the repeated large profiles, offline sweep, edit comparisons and remaining gesture, memory and regression checks.

## M65 · 2026-12-29 UTC · history, rivals and request timing

[The history and rival repeats](INTERACTION.md#repeating-the-history-after-the-event-checks) passed after the stricter event and order checks. The mixed replay walked all 176 pages across six states, matching every expected CNY and EUR subtotal and all 18 originals. The two unknown-direction entries remained without a link. The 12 native context checks still returned 422. All four delayed page and article deliveries lost authority across A→B→A switches. A cold restart discarded the old registration.

[Optional timing](PAGING.md#isolating-the-drawer-reads) separates service through headers and completed drawer requests from other same-origin fetches. Seven report tests, two response tests, syntax checks and four old logs passed. Live confirmation of those route counts and the large transport check is pending.

The serial run continues with paired 499 through 513, the fan, cancellation, hub, precision and binding checks. Next verify access to the obstructed labels, rerun the two failed controls, then run repeated large full page walks and the remaining V6 visual, edit, interaction, retention and regression suites.

## M66 · 2026-12-29 UTC · reviewed pairs, cancellation and repeat differences

All [five paired cases](INTERACTION.md#event-limits-after-source-confirmation) passed complete membership, receipts, history and geometry. The native aggregate review still refused 1026 observations without sending a partial request. All 100 held reads aborted and settled stale. The longest stale wait was 52.0 ms. A replacement took up to 2157.8 ms. The 7999 and 8000 hub checks passed 502 actions in both membership states. All three wide IDs and the adjacent negative check passed at 8000.

[The independent report](PAGING.md#independent-comparison-of-saved-profiles) matched the difference lists on all five previous pilots. New within-arm checks found six changed fields per arm between natural walks at 80 accounts and seven with fixed wire order. The latter still passes the original cross-arm checks but now fails repeat strictness. A changed mixed bitmap occurred in both. The native close action keeps selection. Added fixture-role observations and a comparison after the first walk to test this separately. Eight report tests and the five historical log validations passed.

Next finish the binding checks, retry the failed terminal and 8000 cases, test live route timing and selection, and follow obscured labels and in-flight originals. The extra 512-event and large unknown-payment histories precede the long serial measurements and V6 visual, edit, interaction, retention and regression work.

## M67 · 2026-12-29 UTC · corrected live controls

[The terminal retry and binding tests](INTERACTION.md#terminal-retry-and-binding-controls) completed. The 51-terminal case covered six originals, 12 pages and nine delayed reads. The 8000-account decoder retired the held stream without publishing it. The original checker can now verify either declared synthetic file, with the prior name as the default.

[The ordered 7999 and 8000 comparisons](PAGING.md#selection-on-return-and-ordered-boundary-measurements) passed all paired fields. Each included 141 classified drawer requests, 79 pages and both unknown originals per arm. The corrected stream check observed exactly one opening stream at 8000 and two JSON replies with real row reuse. The 80-account three-walk pilot confirmed a different opening selection on the first walk. All paired checks and the second-to-third comparisons agreed. The inclusive repeat report still exited 1. The single ordered large walks gave mixed latency and peak memory results, with up to 510.0 ms frame gaps. No speed claim.

Next finish the live caption and in-flight registration trials, exact member limit and unknown-payment history. Check a separate reversible placement outside the graph when the synthetic browser header has room. The current placement declined both fan cameras. Leave the default unchanged for the large natural profiles, then continue the V6 visual, edit, interaction, retention and regression runs.

## M68 · 2026-12-29 UTC · controlled reads and visual access

[The original reader test](INTERACTION.md#membership-changes-after-reading-the-original) stopped after native verification. All four in-flight reads were denied with no cells when membership changed. Fresh registrations recovered all expected fields. The two expiry boundaries and the 64-registration capacity control passed.

[The chooser visits](PAGING.md#reaching-a-caption-at-a-clipped-or-obstructed-location) reached every affected item on the 80- and 600-account fixtures. At 600 they verified 1022 row appearances and 24 native articles. Fan access through the chooser took p95 3155.5 ms. The in-graph placement declined both fans and left the two direct hit failures at 600. No screenshots or raw logs are included.

The current serial run continues through the exact 1024-member limit and changing an unknown payment on the 501-row case. Next test a separate opt-in use of spare browser header space. The pinned 1.0.2 guides for moving live DOM elements, toolbar targets, CSS layout and complex interactions were consulted. The target Chromium 152 supports moveBefore. Keep the default path unchanged for the repeated large measurements, then continue V6 offline, edit, gesture, memory and regression checks.

## M69 · 2026-12-29 UTC · review limit and an unknown payment through restart

[Both extended controls](INTERACTION.md#exact-review-capacity-and-changing-an-unknown-payment) passed. At 512 events the review admitted all 1024 observations. At 513 it still refused the aggregate while paging all observations. On the large mixed case both unknown records passed the two-canvas and second-case authority checks. The 20 altered uses returned 409. The six-state change to the unknown 12.34 posting covered 180 pages, 6080 appearances and 16 original articles without changing mixed CNY or EUR subtotals or creating an edge. All ten unknown native contexts still returned 422. The restart refused the old handle.

The two pilot checks of optional header placement are in progress. Next retain direct-hit and restoration results before serial natural-order measurements with the standard display. Include both sides of the boundary, complete page and interaction tails, and the remaining V6 regression and duration checks.

## M70 · 2026-12-29 UTC · direct hits under live workspace controls

The first [browser header check](PAGING.md#moving-the-existing-controls-into-the-browser-header) left one fan caption under the query width separator at 600 accounts. The second trial moved the native separator with the legend and navigation controls. It removed both blocked centers and both text overlaps. Direct clicks, both matching originals, keyboard width changes, drag cancellation, navigation and retirement checks passed. The 20 moves took p95 85.2 ms through two frames. The 80-account check passed three moves. Clipped captions remain. The header trial is separate from the default and requires spare browser caption space.

The V6 binary matched the recorded SHA-256. Natural comparisons are running serially at 7999, 8000 and 8001 with two reversed blocks and ten full page walks per arm per block. Next validate request counts, complete outputs, repeated frame and input tails, memory and known visual failures. Separate chooser and header checks at the boundary follow, then V6 offline, edit, gesture, retention and regression coverage.

## M71 · 2026-12-29 UTC · measuring full visits

[The visit report](PAGING.md#complete-visits-and-overlapping-requests) passed six unit checks and reproduced the previous two ordered controls. It still refused the repeated 80-account pilot under strict comparison with 18 differences per arm, and refused a single ordered profile under the full protocol. In the prior ordered 8000 run the 11 exact-account requests occupied 7734.1 of 11388.5 ms on the full JS mixed opening and 8121.9 of 11590.1 ms on Rust. These are single intervals. The original application owns the reads.

The unmodified serial natural comparisons continue at 7999. Next validate all three completed profiles with both reports, retain the full output differences and compare visit, input, frame and memory tails. Continue the scheduled camera, offline, edit, interaction, retention and regression checks.

## M72 · 2026-12-29 UTC · first natural block at 7999

[The first 20 complete walks](PAGING.md#natural-7999-first-block) agreed on source membership and all 35110 row appearances and 20 originals per arm. The 127 paired differences included all fan images and 37 edge model digests. Later page p95 was 1793.6 ms for full JS and 1795.2 ms for Rust. The two ten-walk profiles are part of the ongoing comparison. No speed conclusion.

The new account contract and direct Space-pan probes passed static checks only. Their live tests follow the serial queue. Next check the reversed block and other sizes, isolate model differences with the same wire order, and continue the remaining V6 verification. A separate feasibility check will test the existing exact-account request limit while keeping visible pages at 50. The primary comparisons are unchanged.

## M73 · 2026-12-29 UTC · isolating the live order differences

[The additional untimed comparison](PAGING.md#separating-projected-order-from-renderer-choice) pairs both renderers at each of two observed projection orders. It checks full page records and rendered table bodies alongside before-pick and selected-fan model, shape and pixel comparisons. Eight field, page and pixel tests and five existing order tests passed. Syntax, format and lint passed. The crossed live trials are pending. No edge difference has been assigned to a cause yet.

The reversed 7999 block continues with the same code and protocol. Next verify the two-block comparison and the other sizes. Run the new diagnostic at 1000 and 1001 relationships, then at 7999 and 8000, serially after the existing queue. Keep the primary failures separate from the controlled replays. Continue the remaining verification plan.

## M74 · 2026-12-29 UTC · two complete natural blocks at 7999

[The four profiles](BOUNDARY.md#7999-accounts) completed 1820 trusted inputs, 1580 pages, 70220 row appearances and 40 originals per arm. The two independent request tables agreed on 2820 foreground requests and 148228380 bytes per arm. Later-page p95 was 2324.0 ms on full JS and 1995.3 ms on Rust. Worst frame gaps reached 422.8 and 381.4 ms. Active browser RSS reached 1349.52 and 1412.42 MiB. The service tails and the sign of the mixed opening difference varied. No speed conclusion.

Both strict reports exited 1. Both blocks had the same 127 field differences, including every fan image. Two fan centers were blocked. Observed orders, first-walk changes and 235 repeat differences per arm are retained. A separate inspection of the report text initially failed to parse the last table when the strict exit message and the table were delivered together. Reading the same result with ordered output verified both complete lists. No inputs were rerun.

The 8000 test started after 7999 finished. Next verify the full stream and reference counts and matched outcomes at 8000 and 8001. The direct caption checks, order diagnostic, account contract test and remaining V6 visual, edit, gesture, memory and regression work follow serially.

## M75 · 2026-12-29 UTC · 8000 first block and item state

[The first paired profiles at 8000](PAGING.md#first-natural-block-at-8000) matched all page and article checks. They had 170 visual and order differences. Both model digests differed on every view. All fan images differed. Later-page p95 reached 2194.2 ms for full JS and 2685.8 ms for Rust. Three profiles so far have verified one opening stream and two reference replies apiece, each reusing 7999 node and all 8000 edge rows.

The new compact item overlap check passed alongside all eight prior comparator tests and the five projection tests. The live order control remains pending. Next validate the reversed block, the full 8001 trial and the subsequent access checks. The ongoing timing profiles are unchanged. The remaining diagnostic, visual, edit, interaction, memory and regression plan continues.

## M76 · 2026-12-30 UTC · reconciliation at 05b3a32c

The owned checkout matched the remote at `05b3a32c40607a6fd7dd55bc47e8daafcc59a18c`, tree `c0dcc4094e12c4279a0d3e7f3db62f4b6772a42a`. The focus, direct pan and account diagnostics were already committed. No changes were pending and no old browser runner survived. V6 still matched its recorded binary digest. The 7999 log still validated. The 8001 and subsequent jobs had no logs.

[The interrupted 8000 series](BOUNDARY.md#interrupted-8000-series) preserves the first pair, the entire second Rust profile and all 23 saved visits of the reverse full JS profile. The full protocol refused the incomplete log. The per-profile checks and independent table verification passed. The two Rust profiles also differed on 170 fields against each other, including all ten fan images. No causal attribution yet.

A separate fresh service is running both 8000 blocks from the beginning to keep a single authority and complete browser histories. Its results stay separate. The 8001 run follows serially. Next verify both strict reports, then cross the two real projection orders on both renderers and continue the independent source, clarity, input, edit, memory and regression trials.

## M77 · 2026-12-30 UTC · isolating the drawing sequence

[The new drawing test](PAGING.md#separate-drawing-order-control) compares the untouched live fan camera with full G6 draws that independently vary edge and node traversal. The same-order model and source comparisons stay separate. Ten field and pixel tests plus five projection tests passed. Syntax, formatting and the conflicting-option check passed. The live G6 test is still pending. No evidence from a controlled repaint replaces the natural frame.

Reading the previous 7999 log reproduced all six published tables exactly. The separate fresh two-block 8000 run is active and the 8001 run follows in the same serial queue. Next check these profiles and their strict comparisons. Then run the crossed-order and camera-only diagnostics and continue the independent account, direct pan, accessibility, edit, memory and regression checks.

## M78 · 2026-12-30 UTC · fresh 8000 first block

[Both fresh profiles](BOUNDARY.md#fresh-8000-series-by-block) completed all declared member and source checks. The first pair again had 170 order and visual differences, including all fan images. Later-page p95 was 2951.4 ms on full JS and 4043.6 ms on Rust. Foreground waits covered a median 91.89% and 92.37% of later page time respectively. Server times also rose in the Rust profile. The longest measured frame gaps were 508.3 and 698.3 ms. These numbers are separate from the interrupted trial and do not isolate the renderer.

The reversed pair is active. Next verify it, then the two 8001 blocks and the independent drawing, source, accessibility, gesture, edit, memory and regression checks. Leave the measured code unchanged through the series.

## M79 · 2026-12-30 UTC · complete fresh 8000 series

[The four-profile series](BOUNDARY.md#8000-accounts) matched all checked ledger fields over 70220 row appearances and 40 originals per arm. Both strict reports still failed on 340 paired differences. These include both sorted model digests at every camera and all 20 fan images. Walks 3–10 agreed with walk 2 within each profile. The clipped and obstructed fan captions remain.

Subsequent page p95 was 3408.1 ms on full JS and 3985.7 ms on Rust. Maximum observed frame gaps were 827.4 and 698.3 ms. Combined RSS reached 1863.12 and 1870.33 MiB respectively. Foreground counts and bytes matched but service tails differed. The original interrupted log still has its recorded digest. These series stay separate.

Both 8001 blocks are next in the same serial queue. Verify source coverage, input and frame tails, memory and strict differences. Then compare actual item and shape fields on crossed orders, use the isolated drawing controls and continue direct access, editing, lifetime and regression checks.

## M80 · 2026-12-30 UTC · first 8001 pair

[The first block](BOUNDARY.md#8001-by-block) passed the checked source and page comparisons and differed on 170 model, projection, drawing and image fields. Later page p95 measured 3702.9 ms for full JS and 3250.9 ms for Rust, while Rust's mixed Enter p95 was higher. Both profiles retained 8000 node and 8001 relationship references through each edit. The same counts returned after the first walk with no change in documents, DOM nodes or listeners.

An independent sweep of foreground starts and ends reproduced the request coverage and timing rows at all ten completed profiles. [The earlier 7999 profiles](BOUNDARY.md#7999-by-block) show the variation within a size. No extra timing runs were added.

The reversed 8001 pair is active. Next verify all four profiles and both strict reports, then run the isolated drawing and field comparisons, account and direct pan controls, followed by the remaining V6 checks.

## M81 · 2026-12-30 UTC · complete 8001 series

[The four 8001 profiles](BOUNDARY.md#8001-accounts) matched 70220 row appearances and 40 unknown originals per arm. Both reports rejected 340 differences, including every fan image. Mixed Enter p95 reached 23895.0 ms on full JS and 31245.7 ms on Rust. Later page p95 measured 3445.5 and 3375.7 ms. The order changed between blocks. The maximum observed frame gaps were 664.9 and 731.9 ms, with sampled combined RSS peaks of 1867.72 and 1855.20 MiB. No speed conclusion.

All twelve per-profile coverage rows passed a separate interval calculation. The three complete natural logs and the interrupted control have separate digests. The drawing, focus, account and direct pan pilots have started serially. Next verify the first outputs, resolve diagnostic failures and run the full crossed orders before the remaining access, edit, input, lifetime and regression checks.

## M82 · 2026-12-30 UTC · drawing order versus changed models

The [camera controls](ORDER.md) ran at 1000 and 1001 relationships. All eight same-order pairs across both sizes matched. At 1000, changing only the edge traversal eliminated a 27268-pixel full-draw difference. At 1001, selecting the 501-link fan changed the 80 active directions. Exactly the 40 changed keys differed on both style and shape paint. Matching traversal still left 46405 pixels different. Both strict runs rejected natural differences. All live frames differed from full draws.

[The first independent drawer walk](ORDER.md#first-equal-order-failure-after-a-drawer-close) failed even at equal projection order. On both walks of the 1000 case the post-close fan bitmap differed by 103353 pixels on A and 103356 on B. The other comparisons at equal order matched, including the table bodies.

The 1001 walk, account and direct pan controls are in progress. Next isolate hover completion on each renderer with the same wire order. Keep initial failures and continue the large crossed comparisons, access and main V6 trials.

## M83 · 2026-12-30 UTC · continued selection evidence

At 1001 relationships both [two-walk equal-order comparisons](ORDER.md#first-equal-order-failure-after-a-drawer-close) also failed on the selected fan image only. Across natural orders the first mixed view agreed on every model. The next mixed view retained a difference on 160 edge models in style.selected only, with equal paint and pixels.

The new [post-close test](ORDER.md#isolating-the-hover-repaint) switches the existing hover script on each renderer after obtaining a common order. Its first unit test reused a dictionary after consuming its draw count and failed with a missing key. The observer now checks its complete input without mutation. The two new tests, eleven focus tests and five projection tests passed. The test-only data URI uses a generated in-memory PNG. No picture or raw data is included.

Account and direct pan pilots are running. Next run the hover control and the 7999, 8000 and 8001 traversal and full-page tests in separate browsers, keeping strict failures and remaining V6 work independent.

## M84 · 2026-12-30 UTC · exact-account feasibility

[Five complete contract comparisons](ACCOUNT.md) passed on 499, 500 and 501 entries at 600 accounts and on 501 entries at 7999 and 8000 accounts. The five accounts in each 501 run gave the same 1506 ordered rows and metadata from 35 reads at size 50 and eight reads at size 500. Both unknown observations retained empty endpoints. The native route refused 501 as a request size. The browser still uses 50.

Direct pan pilots are active. Next check them and the additional 8001 contract, crossed order and hover tests. After the unchanged browser comparisons, evaluate an optional 500-row initial scan with cancellation, history and equal-work browser comparisons. Keep all visible pages at 50 and retain the existing source checks.

## M85 · 2026-12-30 UTC · direct camera controls

[Two direct-pan pilots](PAN.md) reached every expected target with the original controls and zero translation error. Both renderers verified 52 observation appearances at 80 accounts and 1022 at 600. The strict tests retained four and 55 issues. At 600 three fan captions still touched other text. Edge model differences persisted on return. One paired bitmap differed on return from a read. Read-pass gesture p95 was 2243.7 ms on full JS and 2767.7 ms on Rust.

The hover tests have started. The 8001 account probe, large drawing controls and crossed full walks follow in the same serial queue. Next verify those outputs before running the original camera and header controls, edit, offline, interaction, duration and regression suites. The initial account scan remains unchanged.

## M86 · 2026-12-30 UTC · hover option on both renderers

At 1000 and 1001 relationships [the centered comparison](ORDER.md#centered-fan-results) matched all five views at each common hover setting. Turning the repaint on changed only the live fan image after drawer close by 103379 and 17973 pixels respectively on both renderers. One guarded draw restored the reference at each size. The original configuration comparison still failed. Raw and viewport full draws agreed here. A separate neighboring-camera test requires an actual change in traversal. Thirteen unit checks and a negative option check passed. The live neighbor test is pending.

[The 8001 discovery control](ACCOUNT.md) also matched all 1506 ordered rows and metadata at both limits. Subsequent verification keeps the original 50-row requests through the large drawing, page and camera comparisons. Next verify the large profiles, the added camera and hover controls, followed by direct and alternate access, edits, offline, gestures, lifetime and regression checks.

## M87 · 2026-12-30 UTC · large drawing controls

[All 12 equal-order camera pairs](ORDER.md#drawing-controls-across-the-transfer-boundary) matched across renderers. Each natural comparison failed. Before selection, matching edge traversal removed the full-draw differences at all three sizes. At 8000 and 8001 four selection-style objects still differed on the first and initially passive identities. After selection exactly 160 edges changed measured paint. Matching drawing order left 173403, 183384 and 185209 differing pixels at 7999, 8000 and 8001 respectively.

The full page and article walks have started at 7999. Next compare all three sizes through close without controlled draws. Check the first-item hypothesis by exchanging only two background slots, then run the additional hover and access controls, V6 edit, gesture, offline, lifetime and regression suites and the separate membership experiment.

## M88 · 2026-12-30 UTC · full walks at 7999 and 8000

Each [full crossed comparison](ORDER.md#full-crossed-page-walks) covered 632 pages, 28088 row appearances and 16 original articles. The declared checks, full published row objects and table bodies agreed. Both common projection orders still failed on the post-close fan image in both walks. At 8000 this meant 79157 changed pixels on A and 13152 on B. Across natural orders, 162 edge models still differed on the second mixed view with no change to measured shapes or pixels.

The 8001 walks are active. Next verify them and run the targeted exchange of initial G6 identities, local direction and accessibility checks. Keep the test-only repaint controls separate from all subsequent V6 measurements.

## M89 · 2026-12-30 UTC · complete crossed page evidence

The [full 8001 walks](ORDER.md#full-crossed-page-walks) matched all checked pages and articles. The equal-order test failed only after closing the fan drawer on both walks. That frame differed by 11163 pixels on A and 13854 on B. With different input order, the first two edge model differences narrowed to one before selecting the fan. One of the original keys also appeared among the 160 active differences.

The [opening controls](ORDER.md#exchanging-only-two-items-at-opening) passed two new tests, the prior 18 tests and the invalid-option check. The neighboring-camera pilot is running. Two 8000 opening exchanges, the larger hover and both access tests and natural direct pan runs are queued. Next verify them independently before the edit, input, offline, duration, regression and discovery experiments.

## M90 · 2026-12-30 UTC · local reading order

At 1001 with a real pointer exit and a visible counterparty, the [four-arm comparison](ORDER.md#camera-with-a-local-counterparty) failed. A single extra hover draw introduced the same 7941 differing pixels against the viewport on both renderers. Both off arms matched the viewport. Repeating the raw draw alone would have missed this regression. All equal-setting pairs matched on all six views.

The 8000 opening exchanges are active. Next check passive model state against both controls, finish the serial centered, direct access and pan tests, then evaluate a separate guarded viewport draw and retain the original as a control. The V6 edit, interaction, export, duration, discovery and regression checks remain independent.

## M91 · 2026-12-30 UTC · opening identities at 8000

[Changing only two opening positions per group](ORDER.md#exchanging-only-two-items-at-opening) altered selection fields on exactly the two first node and two first edge identities. At opening, each group had 7999 passive items per arm. The affected identities were the only passive-set differences. After editing there were no passive items in either group and the model differences remained. The later-slot exchange changed the global group order only. The two exchanges produced no between-order changes to focus, measured shapes or pixels. All 16 live frames differed from their own reference draws. Both strict failures remain.

The three centered camera runs are underway. Next check direct access and pan results, then the corresponding opening exchanges at 7999 and 8001 and the frozen V6 edit and interaction suites. Keep the separate viewport option and discovery trial off those measurements.

## M92 · 2026-12-30 UTC · centered camera across the boundary

The four-arm [centered hover tests](ORDER.md#centered-fan-results) failed strictly at 7999, 8000 and 8001. The repaint changed 16750, 13777 and 12278 pixels respectively after closing the drawer. Both reference draws agreed in this camera. Across renderers, all 30 paired views at equal settings matched. The counterparty-visible regression at M90 remains.

The 7999 access check started. Next review the caption and header trials, then the direct pan, remaining opening controls and frozen V6 suites. The separate viewport and discovery options will follow the frozen profiles.

## M93 · 2026-12-30 UTC · access and placement

At 7999 and 8000, the [caption chooser](PAGING.md#caption-access-at-the-transfer-boundary) reached all 22 affected targets per size and verified 1022 observation appearances and 24 original articles at each. The fan retained 18 clipped captions and two blocked centers at both sizes. From trusted chooser selection through the first observation page the 20 fan visits took 4638.1 and 4862.6 ms at p95. Both separate header experiments failed on rendering or geometry during an active move. The first failures remain unresolved.

Three direct pan checks are running unchanged. Next identify which header fields changed, compare with an input-only control and run the remaining opening exchanges. Continue the frozen V6 comparison, duration and export suites before the two separate browser experiments.

## M94 · 2026-12-30 UTC · natural direct pans

[The three large pan comparisons](PAN.md#natural-projections-at-7999-8000-and-8001) reached every target, with zero measured translation error on 528 gestures. All six read passes verified the 1022 expected row appearances. Three centered captions touched other text in every pass. Each size had 83 pixel mismatches across 96 paired views. Strict totals were 409, 514 and 514. The candidate had higher p95 input queue time in all six comparisons.

The header comparison now reports changed field names and checks again two frames later without discarding the initial failure. A separate input-only control stops the trusted activation before the move. The difference test, invalid-flag check and two suppressed inputs at 600 passed. Next compare move and input-only checks at 7999 and 8000. Then check opening identities at 7999 and 8001, the frozen V6 edit and input suites, duration and offline work, separate interventions and regressions.

## M95 · 2026-12-30 UTC · isolating the header failure

[Ten input-only checks](PAGING.md#header-input-without-moving-the-controls) passed at 600, 7999 and 8000. Moving controls failed on the first activation in both large reruns. Only the bitmap differed and the difference persisted through two more frames. Geometry, publication, models, camera, labels and G6 picks remained stable. The test for the new single-projection observer rejects even a transient difference. Both unit tests and the invalid-option check passed.

The remaining opening exchanges are running. Next verify them and run the new header cycle separately before the frozen V6 series. Preserve the original activation failures. The edit, motion, offline, duration, discovery and guarded viewport experiments remain separate.

## M96 · 2026-12-30 UTC · opening exchanges across the boundary

At 7999 [both exchanges](ORDER.md#opening-identities-on-either-side-of-8000) left all model fields equal. At 8001 the first positions reproduced the four model differences at 8000. The later slots changed only the global G6 order at all three sizes. All 32 additional live images differed from their own full draws even with no between-order image differences. All four strict failures remain.

The single-projection header checks are active. Next validate every control and move separately, then run frozen V6 edit timings with four blocks and five additions and removals per profile. Keep natural orders, same-order controls, motion, offline, duration and source experiments separate.

## M97 · 2026-12-30 UTC · one projection per header test

[Each single-projection header sequence](PAGING.md#testing-movement-on-one-projection) exposed the two blocked centers and restored the original obstruction twice. All 16 suppressed inputs left the previous pixels unchanged. At 600 the moves also left them unchanged. The first moves at 7999, 8000 and 8001 changed only the bitmap, by 5526, 6336 and 5750 pixels respectively. Each change persisted through all remaining inputs. All three strict failures remain. No article verification is claimed for this observer.

The serial V6 edit matrix started with the natural 320-edit series. Next audit its stages, usability, scene, control and memory evidence, then the stable-order, full-index and motion series. Additional gesture, runtime, duration, offline, viewport, discovery and regression tests remain.

## M98 · 2026-12-30 UTC · stage handover

The [interim handover](HANDOVER.md) records the verified branch, V6 inputs, earlier controls, reproduction, fallback and separate source, visual, interaction, latency and memory results. M76 reconciled `05b3a32c` and its diagnostics. M97 was documentation only. The original 8000 evidence, strict failures and reverse profiles remain intact.

Closeout supersedes the pending experiment list. The only active workload is the submitted serial edit matrix, including its preset 8002 control. The queue is guarded against starting more browser runs. Next audit that matrix and its two existing reports once, record all available results and any missing work in the final handover, verify the remote and stop.

## M99 · 2026-12-30 UTC · stage closed

[The final handover](HANDOVER.md#final-handover) records the measured code and interim checkpoint, reproduction steps, rollback, latency, input, memory, source and visual results. The frozen V6 serial series completed all 240 boundary edits and 80 preset control edits. Independent checks of the completed records reproduced the latency summaries, stage medians for indexing and rendering, worst gaps and combined RSS maxima. The V6 digest and four existing drawer log digests matched.

Strict parity exited 1. Both cross-arm and same-arm reports had 40 failures in 160 comparisons, all at 7999 with different G6 order. Of those 40, pixels differed in 23 cross-arm and 17 repeat pairs. All edit camera model digests, hit identities and label positions matched across arms. The independent pan series still differed on 83 of 96 images at each size. Natural selection and drawer-close differences, source limitations and slower p95 results remain recorded. No production adoption is recommended.

The queue stopped at its next preflight without starting another browser. No further experiments are scheduled. A separately authorized continuation should begin from this handover and the saved failing positions at 7999. Keep source authority, captions, selection and cold reopen as independent checks.
