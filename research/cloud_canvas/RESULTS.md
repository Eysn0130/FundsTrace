# Served canvas candidate

All results here use generated records and temporary services on the designated Cloud machine. The baseline is `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3`. [Build and reproduce](README.md) from the repository root. [Earlier measurements](MEASUREMENTS.md), [the first complete served comparison](SERVED.md), [validation](VALIDATION.md) and [diagnostics](DIAGNOSTICS.md) describe different revisions. Their samples stay separate.

See [browser interactions](INTERACTION.md) for the original-row and export follow-ups. See the [four-block live comparison](MATRIX.md) for 320 trusted edits, stage timings, failure locations and within-arm repeats.

## Scope and method

- The original app owns every read, write, amount, identity, event, conflict, review and history decision. The isolated loopback route injects the research scripts into a response in memory. There is no production bundle change.
- The Rust index receives slots and change bits. Its snapshot contains ordered incidence, dirty and removed ordinals. Account text, money and source IDs remain in the original rows. The optional planner gets measured geometry. The adapter calls the original G6 methods on the main thread and delegates unsupported scenes back to the app. Model, style, route, label, hit order and bitmap checks are independent of a successful write or patch count.
- The timing fixture has a directed ring, one EUR 9999999999999999.99 payment and CNY 10.01 on each other pair. A separate CNY 0.03 payment is checked and unchecked between the same existing accounts. The synthetic oracle checks counts, amounts, direction, unknown values, bounds and complete IDs. A fresh plain graph read after each edit checks the entire returned projection. A separate reference checks the ordered index and live item bindings.
- At 7999 accounts the normal read returns plain JSON. At 8000 and 8001 the response can use references, while two changed endpoints leave fewer than 8000 unaffected accounts for server delta projection. The 8002 control exercises that server delta. These thresholds stay unchanged.
- The matched matrix opens the actual table, clicks a checkbox and closes the overlay. GET-to-usable starts at the graph fetch. Edit-to-usable also includes the write path. Settlement requires the expected published membership, idle history, layout and viewport, two animation-frame callbacks, an enabled camera, an exposed canvas element and a successful G6 hit on A0. These are browser eligibility and presentation proxies. They cannot certify display scanout.
- The original app is the default reference. `--scene-control` is an additional comparison that retains the renderer and rebuilds the full JS index plus the dirty sets. The original comparison includes all adapter and renderer differences. Only the second comparison helps attribute those changes to the indexing implementation. The isolated index benchmarks additionally exclude network and paint.
- Cloud Linux x86-64 had a four-CPU quota. Tooling included Python 3.11.18, Node 22.22.1, rustc 1.101.0 and Chromium 156.0.8078.79. The pinned Linux Electron 44.7.2 check uses Chromium 152.0.7977.149 in a disposable window under Xvfb. G6 4.8.19 passed the repository validation check, SHA-256 `c1fd44126c37e95f372f7fcf75734e7294e247d976595b95b3120eae9b7f56b0`. A clean locked release build reproduced the V5 index and placement Wasm byte for byte, SHA-256 `ca5b502500effa11f22af5a890bce7407fb0dc74d2f0ca3f710140fc2972dfe1`.

## Correctness controls

The following are functional runs. Several ran at the same time. They contribute no comparative latency samples.

| Check | Observed result |
|---|---|
| Rust and JS index references | 11 Rust tests plus Clippy. Both JS and Wasm adapters passed 120 stepwise comparisons with the actual graph-view index, independent change and deletion counts, retained snapshots, binding changes and three fallback cases. |
| Rust placement and viewport | 24960 exhaustive decisions, 360 viewport comparisons and an endpoint-free crossing. The JS audit of the actual served camera also checks candidate order and the final choices. |
| Reversed projection and moved endpoint | All seven compared views and three complete surfaces matched at 7999 and 8000. A 501-outgoing-edge hub at both sizes also passed 7/7 views and 3/3 full surfaces. Each edit dirtied two accounts and 503 relationships. At 8000 each arm checked 88071 crossing records at 68122 distinct same-frame coordinates. At 7999, 499 anchors needed realignment on addition, making the total 502 refreshed nodes. Just 3 needed updating on removal. |
| Drawer completeness | 84 event and observation page reads at 50 per page over populations of 499, 500, 501 and 501 different counterparties. All 501 directed actions were checked on 11 additional pages. A stale detached button had no effect. The live last edge opened the expected observation. |
| Hub after an edit | At both 7999 and 8000, all 502 links were active and matched independent source and target memberships after each of the two edits. G6 copied 16 records after addition and 17 after removal. The original identity-only guard incorrectly disabled copied links. The revised guard verified every field, refused six altered models each time and opened the intended offscreen CNY 0.07 record via keyboard. |
| Native review and provenance | The single-relationship imports at 499, 500 and 501 confirmed pairs covered 998, 1000 and 1002 observations, respectively. In the 501 trial a separate pass opened each original individually. All 1002 original archive names, member paths, row numbers and ordered cells matched. All 11 event and 21 observation pages passed. A separate rival fixture retained both conflicting rows and an unknown bound. With 513 pairs the 1024-member native aggregate review limit refused the entire aggregate. All 1026 observations remained available through 11 event and 21 observation pages, through CSV row 1027. A separate fan of 501 confirmed pairs passed all 1002 observation memberships across 501 different counterparties. Opening its final link by keyboard recovered the expected CSV rows 702 and 703. |
| Supersession and writes | 40 denials including array-valued bindings, corrupt identifiers, event cardinality, amount encoding, stale metadata, transport and partial rendering. Also tested native confirmation, a held rejected removal, actual 409, response reordering, both A→B→A switches, late write receipts and exactly one committed change after losing its response. |
| Native paired removal | The last event on page 2 of the 51-pair fixture and on page 11 of the 501- and 513-pair fixtures each removed exactly its two source IDs from membership. Both originals remained available. Compare-and-set requests, receipts, published and drawn IDs, amounts, bounds, digest, positions and camera agreed after removal, undo, redo and a final undo. |
| Wide IDs | Ordinary JSON parsing merged 9007199254740992 and 9007199254740993. The guarded served read retained both plus 9223372036854775807 on a streamed opening, reload, event and observation pages, context and offline searches. The EUR 0.06 total passed. A separate small served test rejected a mixed request containing both a genuine ID and its adjacent nonmember. The offline reader rejected that nonmember too. Original wide-ID write restrictions remain. |

## Visual limitations

At unit zoom the dense placement control kept all 40 measured labels and all 20 bodies pickable. On 72 accounts it reduced four intersecting text pairs to zero and left one sampled crossing stroke. On 8000 it cleared five text collisions and left seven stroke intersections. With conservative extra padding the final 72 and 8000 cameras still had two and five constrained movable labels respectively. None had a fully clear alternative among 999 samples on its own route while all other anchors stayed fixed. This is a local search result. Manual paths, ratios and pinned annotations stay in place.

The standard 8000-account PNG and PDF overviews and the initial offline HTML fit still have 16000 tiny labels. The additional reader permits exact-ID navigation and inspection with readable type. The companion A4 list retained all 16000 records on 1144 pages, with 2168627 measured text boxes inside the page and a minimum reported size of 9.997 pt. It is an optional text companion to the original drawing. The original PNG and PDF do not become legible at fit.

The live frame and a controlled full repaint can differ even at unchanged geometry. A 144-account two-block order pilot matched four of four model, camera and clarity comparisons but only three bitmaps. At 8000 a prior moving-pointer control differed by 151 and 166 live pixels. Identical hover visits and full repaints later agreed. The original live differences remain failures. No clean repaint is substituted for a measured live result.

With the V5 Wasm, stable wire order, retained refresh and guarded hover, a separate 7999-account moving-pointer pair matched the live addition. The removal differed at 306 pixels, with 255 inside A0. Moving outside left 85 different pixels. Repeating exactly the same visits left 16 differing pixels on addition and 18 on removal. The baseline's whole redraw changed 16 and 18 pixels respectively, the candidate's changed zero. The two clean images matched exactly. Models, all checked paths, boxes, caption content and pick ownership agreed. Only 8 of 313 and 7 of 254 moves hit the canvas directly during the two arms. The remainder hit its surrounding pane during the editor guard. This run overlapped other checks and is excluded from timing.

## Failure handling

With multiple active browser workloads, the unchanged production suite logged three subprocess timeouts at 90, 90 and 30 seconds for the canvas editor, graph interaction and table workspace. The other 111 passed. A 144-account hub replay also once aborted with status 134 during shutdown after seven matching observations. That run failed. The harness now waits for service shutdown and calls the application's database close before its synthetic directory is removed, as in the repository preview. The same replay then passed twice through clean exit. This does not prove the cause of the abort.

The isolated production rerun completed 113 of 114 tests. Only graph interaction timed out. Running the underlying `node --test tests/graph_interaction_harness.mjs` directly passed all 494 tests in 83.753 seconds with zero skipped. Running the unchanged Python wrapper by itself again exceeded the 90-second subprocess deadline. The earlier 114-pass run and both later timeout results remain distinct.

## Serial repository check

The [repository benchmark](../../docs/performance.md) measures a different, server-only graph sample. Ran `python -B scripts/test.py -q tests/test_benchmarks.py` (9 passed), followed by `python -B scripts/benchmark.py` with fresh temporary JSON outputs, default seed 20261014 and two database threads. All four reports passed integrity checks at the same runner source fingerprint `f98aefaed3fc630e622b51a2c42b42d1e6526d71b056f3cc763b039cd0d6a11c`. The 100-row, one-repeat `--check` sample was for correctness only. Each other graph had 2000 tracked payments, 257 nodes and 256 relationships. The last row is one capacity observation. Omit its percentile.

| Synthetic CSV rows | Independent runs | Process wall median, s | Process peak MiB | Graph preparation median, ms | Graph preparation p95, ms |
|---:|---:|---:|---:|---:|---:|
| 10000 | 3 | 28.17 | 324.7 | 793.6 | 1540.5 |
| 100000 | 3 | 44.71 | 561.9 | 2645.3 | 3109.7 |
| 1000000 | 1 | 240.79 | 3161.7 | 7796.0 | — |

No browser runs, other benchmarks or builds overlapped these trials. Documentation, harness editing and checkpoint activity continued. This sequence never loads the candidate. Do not pool it with the browser trials.

## Serial index comparisons

The four `index_cost.py --n N --iterations 30` runs used two genuine graph publications in Chromium. The browser audited the entire graph before and after the editor's one-payment change. Each iteration switched between the same two objects. All six execution orders ran five times. Each row below gives **median / nearest-rank p95 / worst, in ms**. The first timing builds only the native index. Full JS also identifies changed accounts and affected relationships. The Rust adapter includes JS handling, Wasm execution and the copied snapshot. Only the last column isolates `wasm.update()`.

| Accounts | Native index alone | Full JS with changes | Rust adapter | Rust kernel within adapter |
|---:|---:|---:|---:|---:|
| 7999 | 11.10 / 31.80 / 42.90 | 78.30 / 124.80 / 194.70 | 88.25 / 254.80 / 296.30 | 1.70 / 4.70 / 5.20 |
| 8000 | 23.35 / 65.70 / 74.30 | 29.05 / 126.40 / 197.60 | 24.80 / 82.70 / 114.60 | 2.25 / 5.50 / 6.00 |
| 8001 | 25.90 / 76.50 / 219.10 | 27.90 / 143.60 / 151.70 | 24.75 / 73.40 / 100.80 | 2.20 / 5.10 / 14.10 |
| 8002 | 18.55 / 58.90 / 73.90 | 19.70 / 28.00 / 35.00 | 17.70 / 72.30 / 129.70 | 2.40 / 8.30 / 20.40 |

All 120 comparisons passed ordered incidence, membership and binding checks. Each found two accounts and exactly three dirty relationships with no incidence rebuild. At 8000, the JS adapter wrote 128016 bytes into the Wasm input view and copied out 96032 bytes for an independent snapshot. Index memory capacity was 2621440 bytes for every size. The Rust instance in this experiment uses an isolated same-origin frame so repeated calls never replace the visible publication. Costs can include cross-realm access. The repeated inputs exclude network, paint and UI tasks.

The 7999 plain-JSON adapter lost on both median and tail against the full recomputation. Reference frames at the other sizes avoided most of the nested equality work. All three had lower adapter medians than full JS in this sample, but the 8002 p95 regressed to 72.30 ms from 28.00 ms. The original index alone was also cheaper on several workloads. These differences cannot establish an overall interaction benefit.

## Serial label placement

Run `coverage_lab.py --wasm "$W" --n N --dense --placements 60`. On each of 60 fresh geometry snapshots per size the comparison alternated the order of the exhaustive JS search and the Rust grid search. Both used 18 movable labels, 44 fixed rectangles, 64 anchor choices and two passes. All 120 choice vectors agreed. The Rust time includes packing, boundary calls and output copying. Geometry collection is measured separately and shared. Each cell gives median / p95 / worst in ms.

| Accounts | Route segments | Collect geometry | Exhaustive JS search | Rust search |
|---:|---:|---:|---:|---:|
| 72 | 633 | 2.10 / 5.50 / 21.50 | 5.65 / 9.70 / 15.90 | 0.95 / 4.30 / 14.40 |
| 8000 | 510 | 5.15 / 12.00 / 15.80 | 5.95 / 13.80 / 18.40 | 1.20 / 3.60 / 6.00 |

The subsequent real placement command moved 13 and 12 labels respectively. All 20 node bodies and 40 labels remained pickable in each camera, with 13 px minimum nominal text and no clipping. Text overlaps fell from four and five to zero. Sampled stroke intersections fell from ten to one at 72, and from thirteen to seven at 8000. The independent padded-route search still found two and five constrained labels. This supports using Wasm for the measured planner. It does not time a history command, G6 mutation or repaint.

## Serial source drawer

The browser loaded the synthetic fixture in `detail_lab.py`, then requested the pages sequentially from each live drawer. Each time includes the read, the DOM row count and the controller checking every returned row against the fixture. The checks cover the ID and evidence membership, both endpoints, the exact amount including EUR 9999999999999999.99, currency, missing balance and row summary. Event mode rechecks the live membership in an additional read. Times are **median / nearest-rank p95 / worst, ms per page**, at up to 50 per page. At 10 or 11 samples p95 is the maximum.

| Source | Pages per mode | Observations | Events |
|---|---:|---:|---:|
| Edge, 499 | 10 | 1249.1 / 1714.7 / 1714.7 | 2481.6 / 3085.8 / 3085.8 |
| Edge, 500 | 10 | 1099.3 / 1490.0 / 1490.0 | 2431.1 / 3826.8 / 3826.8 |
| Edge, 501 | 11 | 1114.1 / 1743.7 / 1743.7 | 2700.9 / 3841.9 / 3841.9 |
| Node, 501 counterparties | 11 | 1899.1 / 2935.8 / 2935.8 | 3201.8 / 4433.2 / 4433.2 |
| All four | 42 | 1277.9 / 1975.2 / 2935.8 | 2606.4 / 3841.9 / 4433.2 |

Every page passed. The last pages had 49, 50, 1 and 1 entries respectively. Separately all 501 incident actions matched on 11 pages and the last link opened the correct edge. A superseded earlier read returned false and left page 2 active. Original row, rival and unknown-bound checks passed. Fault injection produced 40 rejected responses, five aborted and five stale reads, including the case and canvas return sequences. This is a completeness and latency measurement. The native 500-row truncation cannot provide a like-for-like timing control for all pages.

## Cancellation and owner lifetime

**Correction. The disconnect timing column below is withdrawn.** In this run the test middleware started its timer on every body message. Starlette can relay a payload and a separate empty completion message. A receive on that final message can complete immediately after an earlier disconnect and overwrite the measurement for the first payload. The values below are retained to identify the affected trial. Use neither these server intervals nor their apparent relation to the browser intervals as evidence of cancellation latency. The abort signal, promise settlement, replacement and row checks came from separate browser observations.

`cancel_lab.py --rounds 20 --relations --retirement` held the first ASGI response body after the actual database read. The controller alternated a 50-row middle page and a one-row final page as the replacement. Each row summarizes 20 trials in **median / p95 / worst ms**. Read runs from the first request through the controller learning that the body is held. Signal and settled run from starting its replacement to delivery of the old signal and settlement of the stale promise respectively. The original disconnect column used its own server clock. Ready includes the replacement responses and two frame callbacks. The harness also checks exact order, the visible table and active mode.

| Source | Read | Signal | Settled | Disconnect (withdrawn) | Ready |
|---|---:|---:|---:|---:|---:|
| Edge, events | 1216.35 / 1894.20 / 2107.60 | 0.20 / 2.50 / 5.00 | 25.00 / 54.60 / 55.80 | 0.18 / 3.43 / 3.66 | 2253.95 / 2942.30 / 3245.90 |
| Edge, observations | 1182.40 / 1444.80 / 1936.50 | 0.20 / 1.40 / 1.70 | 25.40 / 42.60 / 91.70 | 0.13 / 2.21 / 5.69 | 1224.70 / 1638.50 / 2148.90 |
| Node, events | 1702.75 / 2760.80 / 2815.70 | 0.20 / 1.00 / 2.50 | 41.50 / 64.40 / 84.40 | 0.08 / 1.02 / 1.68 | 3189.50 / 4976.70 / 5192.70 |
| Node, observations | 1725.85 / 2442.70 / 3339.80 | 0.20 / 1.50 / 1.80 | 36.25 / 82.30 / 88.20 | 0.09 / 0.28 / 0.43 | 1671.95 / 2120.50 / 2330.80 |
| Node, relationships | 1774.90 / 2222.40 / 2938.30 | 0.20 / 2.90 / 33.70 | 34.75 / 97.00 / 169.70 | 0.09 / 0.64 / 1.15 | 3433.05 / 4275.60 / 4619.70 |

All 100 old fetches were aborted and all 100 older promises were stale. ASGI reported disconnects in each exchange. The timing of the initial body must be checked separately. The new page and its exact rendered order matched in every trial. The slowest delivery of the abort signal took 33.70 ms and the earlier promise took up to 169.70 ms to settle. One node event replacement took 5192.70 ms. These limits describe the observed cases only. Disconnect after the query cannot recover the cost of the read already completed.

After closing both drawers and two explicit collections, no watched old drawer, root, list, row, action or page response remained accessible. The live graph still owns relationship records, so the response-object check covers only event and observation data. Used JS heap went from 23459812 to 22961272 bytes, event listeners stayed at 874 and DOM nodes went from 6704 to 6705. Across 2837 sweeps, peak Chromium RSS was 778.5 MiB, runner 382.7 MiB and the largest simultaneous sum 1158.1 MiB. The longest sampling gap was 487.02 ms.

## Corrected server cancellation observations

Reran `test_cancel_body.py` against two payloads and an empty terminator. Both the disconnected and uninterrupted controls passed with one hold and one receive. Then `cancel_lab.py --rounds 2 --relations --retirement` passed ten served exchanges. The series below reruns 20 per group with V5. All 100 interrupted exchanges and five uninterrupted controls produced **two** ASGI body messages and a single hold. The five controls stayed connected for 150.76 to 153.64 ms. Every measured disconnect followed the controller's replacement command. The withdrawn column above is superseded.

Each cell gives median / p95 / worst in ms. Read, signal, settlement and ready are the browser measures described above. Hold and dispatch end at the server's first disconnect. Hold begins when the payload is ready, dispatch just before asking the browser to replace the request. Dispatch includes command transport and browser work. Neither is a browser-to-server one-way latency. The hold starts after the real query, so this verifies cancellation of pending delivery.

| Source | Read | Signal | Settled | Hold | Dispatch | Ready |
|---|---:|---:|---:|---:|---:|---:|
| Edge, events | 1014.75 / 1186.40 / 1365.20 | 0.20 / 1.20 / 2.70 | 19.65 / 29.30 / 30.40 | 36.90 / 60.24 / 62.37 | 36.38 / 56.88 / 61.62 | 1825.75 / 2366.50 / 2714.90 |
| Edge, observations | 727.35 / 1370.30 / 1546.00 | 0.20 / 0.30 / 1.00 | 16.65 / 37.80 / 37.80 | 28.70 / 54.57 / 73.94 | 28.56 / 53.19 / 73.66 | 793.40 / 1329.40 / 1455.10 |
| Node, events | 923.85 / 1331.70 / 1367.40 | 0.20 / 0.40 / 0.50 | 19.35 / 27.00 / 35.00 | 43.75 / 74.52 / 79.27 | 43.12 / 74.25 / 74.30 | 1978.80 / 2874.30 / 3137.70 |
| Node, observations | 1034.55 / 1713.70 / 1874.80 | 0.20 / 0.40 / 1.80 | 20.10 / 41.70 / 48.10 | 49.57 / 85.39 / 86.67 | 49.08 / 84.05 / 85.91 | 1131.95 / 1822.40 / 2059.20 |
| Node, relationships | 927.70 / 1382.40 / 1388.00 | 0.10 / 0.20 / 1.30 | 18.65 / 40.60 / 46.70 | 39.54 / 88.32 / 108.72 | 37.62 / 87.99 / 104.82 | 1904.60 / 2756.80 / 2990.80 |

All 100 superseded fetches aborted and all 100 returned stale. Every replacement displayed the expected page and order. The longest stale settlement took 48.10 ms and the slowest replacement took 3137.70 ms. No watched retired object remained accessible after closing the drawers and collecting twice. JS heap changed from 23409532 to 22970852 bytes, listeners stayed at 874 and DOM nodes changed from 6704 to 6705. Browser, runner and simultaneous sampled peak RSS were 776.7, 383.4 and 1154.4 MiB. The in-process sampler recorded 1994 sweeps with a worst gap of 321.61 ms.

## Gesture pilot at 8000 accounts

The two-cycle `journey_lab.py` pilot used stable order, Rust first and the unmodified renderer second. After a real addition each arm performed ten actions with 34 trusted events in the measured windows. After both cycles it removed the same payment. All ten final poses matched. Each of the four view pairs matched on full node and edge hashes, camera, clarity counts, bitmap, caption text, position and centre hit ownership. Targets included the stationary camera during node drag and the anchored world point during zoom.

**Time from initial input to settled G6 pick, median / worst ms** with only two actions per cell. At this sample size the nearest-rank p95 is also the worst.

| Arm | Select | Drag | Space-pan | Zoom in | Zoom out | Longest frame gap, ms |
|---|---:|---:|---:|---:|---:|---:|
| Original | 217.9 / 228.1 | 460.2 / 487.9 | 393.6 / 523.6 | 349.7 / 351.3 | 316.9 / 360.0 | 186.0 |
| Rust | 242.1 / 354.9 | 551.5 / 756.1 | 528.5 / 630.0 | 612.9 / 939.2 | 282.2 / 286.1 | 516.4 |

Keep the pilot separate from larger repeated measurements. It demonstrates a slow zoom-in on the candidate, despite exact end-state agreement. The gesture time includes the controller, motion and the wait for stable surfaces. It is distinct from browser input delay.

## Offline reading zones, first trial

The optional reader adds camera-only navigation to the downloaded G6 graph. The `reader_lab.py --n 72 --capture --zones --appendix` run kept the unchanged dense layout, including overlap. Both the byte comparison against the plain HTML and the offline check of all 144 entries and original facts passed. The original fit has 144 small captions. In the separate reading zones the minimum measured size was 13 px. At 1600 × 1000, all 144 labels and 72 node bodies had a whole view across four pages. At 640 × 780 they did so across 21. The independent sweep covered the drawing rectangle, including the seams. Returning the camera had zero measured error. Early cancellation, a wheel takeover, a narrow-window refusal, resize, a stale 409 response and export retirement all passed.

Coverage did not guarantee clarity. Both sweeps found 13 intersecting pairs of text boxes. One of eight wide and one of 33 narrow sampled label centres failed to pick its expected G6 owner. Up to nine and seven captions respectively were partially visible on individual pages. The first 640 px zone was empty. The slowest narrow page change took 503.69 ms including controller time. Preserve these failures when checking access to coincident items.

## Individual original rows in the browser

A five-event edge and a separate five-counterparty node were each loaded from a generated ZIP containing ten paired CSV observations. With `source_lab.py --events 5 --history --visit-originals` and a second invocation adding `--fan`, the browser opened all ten observations in each fixture from the actual observation buttons. Each response's archive name, member, physical row and ordered cells matched the independent source. The rendered article heading and every term and value matched as well. Closing each context returned to the active observation page with the same ordered IDs. The node run also checked all five directed links and repeated the two individual visits through its last relationship.

The fan run used the last relationship's native row menu to remove a paired event and checked undo, redo and final undo against both expected membership sets, the authoritative read and the resulting camera and geometry. The single-edge run passed all original checks, then the last row's menu failed. Playwright clicked its More control and timed out after 90 seconds waiting for a visible `#edgeRemove`. No successful removal is recorded for that trial. The earlier 1002-original check used the aggregate review to authorize each detail request.

## V6 · memory when the hub changes

The original index cleared touched incidence vectors, retaining the largest allocation ever requested at each slot. On a 257-account rotating directed star the new native test failed on V5 at hub 36 with 10352 retained slots against an allowance of 10272. V6 asks the allocator to shrink a touched list after refill if capacity exceeds both 32 entries and four times its current length. No allocation pass is added to the stable-endpoint fast path. This can reduce future growth. It cannot return existing linear memory to the browser.

For a matched browser check, open the served 8000-account graph, audit the actual G6 publication, then instantiate the same served Wasm a second time. Feed 8000 slots and 7999 directed edges to that instance for 8000 updates. Fix the hub or change it at every update. A separate arithmetic oracle checks the header, all offsets, incidences, additions and removals at every step and rechecks a retained snapshot at the end. Audit the entire visible graph again. This isolates the index, including effects of its allocator. It does not simulate 8000 financial edits or their UI cost.

The checkpoints are Wasm capacity in MiB after 1, 2000, 4000, 6000 and 8000 updates. Words includes rechecking the first copy. Update time gives median / nearest-rank p95 / worst in ms. The loop wall time also includes packing, comparisons and yields. RSS is sampled during this exercise including the two live audits. Browser and combined are peak MiB. Gap is the worst sampling interval in ms.

| Build | Hub | Capacity | Words | Update ms | Loop ms | Browser | Combined | Gap |
|---|---|---|---:|---:|---:|---:|---:|---:|
| V5 | Fixed | 2.00 / 2.00 / 2.00 / 2.00 / 2.00 | 192064001 | 0.1 / 0.2 / 4.8 | 1320.3 | 973.1 | 1349.9 | 1349.0 |
| V5 | Rotating | 2.00 / 70.25 / 137.75 / 205.50 / 273.00 | 320032003 | 1.1 / 3.2 / 32.0 | 12586.6 | 1204.4 | 1607.4 | 1858.6 |
| V6 | Fixed | 2.00 / 2.00 / 2.00 / 2.00 / 2.00 | 192064001 | 0.1 / 0.2 / 61.9 | 1544.0 | 970.2 | 1365.7 | 1070.4 |
| V6 | Rotating | 2.00 / 2.75 / 2.75 / 2.75 / 2.75 | 320032003 | 0.9 / 3.2 / 44.5 | 11693.5 | 953.0 | 1315.2 | 1822.2 |

V6 used 2.75 MiB at the last rotating checkpoint compared with 273.00 MiB on V5. All offsets and identities passed. The rotating p95 was unchanged at 3.2 ms. Worst calls were longer on both V6 workloads. These single sequences provide no latency guarantee. Coarse RSS samples, including pauses longer than one second, are separate from exact linear-memory capacity.

The clean locked release rebuild matched V6 byte for byte, SHA-256 `c9ff909ace628fe6b4f9d391db833886ac3e7e166ef34597fd037daf477baecc`. The repository G6 check, rustfmt, Clippy with warnings denied and 12 Rust tests passed. Both JS and Rust integrations passed 120 full-index comparisons apiece plus retained snapshots, scope and fallback checks. Also passed 24960 label decisions, 360 viewport comparisons, the endpoint-free crossing, 30 row comparisons and the camera, hover, placement and publication checks.

## Independent RSS observer

The observer now runs as an isolated child of its own runner. It samples the Chromium descendants and runner, excluding the observer and Playwright Node bridge. The first sweep precedes readiness. A closed command pipe ends the interval with a final sweep. In `probe_check.py`, a 1250 ms interpreter-lock hold in the runner still allowed 11 sweeps with a worst interval of 151.7 ms. The second probe exercised a deliberate exception and observer shutdown. A separate process reduces the effect of interpreter stalls. Shared memory and sample spacing still limit RSS accuracy.

Repeating the same four hub controls with this observer yielded the following results. The capacity checkpoints were unchanged. V5 uses the older Wasm in the same new harness. No sample from the original comparison is replaced.

| Build | Hub | Capacity | Words | Update ms | Loop ms | Browser | Combined | Gap |
|---|---|---|---:|---:|---:|---:|---:|---:|
| V5 | Fixed | 2.00 / 2.00 / 2.00 / 2.00 / 2.00 | 192064001 | 0.1 / 0.2 / 3.3 | 1388.6 | 966.9 | 1376.1 | 248.1 |
| V5 | Rotating | 2.00 / 70.25 / 137.75 / 205.50 / 273.00 | 320032003 | 1.3 / 4.2 / 113.3 | 15828.5 | 1214.8 | 1600.4 | 265.9 |
| V6 | Fixed | 2.00 / 2.00 / 2.00 / 2.00 / 2.00 | 192064001 | 0.1 / 0.3 / 7.9 | 1409.3 | 989.0 | 1372.6 | 217.5 |
| V6 | Rotating | 2.00 / 2.75 / 2.75 / 2.75 / 2.75 | 320032003 | 0.8 / 2.2 / 45.1 | 9446.3 | 962.7 | 1353.8 | 197.8 |

With V6, `--n 8000 --steps 16000` passed all 640040003 checked words, including a complete second rotation. Capacity was 2.75 MiB at 8000 changes and 3.25 MiB at both 12000 and 16000. Kernel median / p95 / worst was 0.7 / 1.6 / 29.9 ms. Combined sampled RSS reached 1295.4 MiB. The longest gap was 232.9 ms. With `--n 512 --steps 20000` the test passed 51221539 words in over 39 rotations. Capacity rose from 1.125 MiB after opening to 1.25 MiB at 10000 steps and stayed there at 15000 and 20000. These finite checks do not bound future fragmentation.

## Regional text and explicit label placement

The earlier 72-account trial found a blank opening at 640 px and incorrect G6 ownership at overlapping labels. The revised reader opens the first region with a complete label. It keeps all regions available in spatial order. Its keyboard-operated 本区文字 dialog enumerates every touching caption in the usable rectangle, including boundary fragments. It uses item identity independently of the owner at any pixel, groups 50 entries per page and provides the original export fields. Escape returns focus to the launch button. Another Escape restores the prior camera. This gives access to overlapping content while keeping the source geometry.

Two new V6 downloads were checked in offline Chromium. The second used the explicit placement command before export. It moved 13 automatic labels. All 15 saved ratios survived. In both downloads each complete sweep contained all 72 node bodies and 144 captions. Each list identity, caption and observation ID matched. The last record on every populated page also matched the complete raw field display. Each label appeared in full at 13 px or more somewhere in the grid. The number of list entries includes repeat appearances. Contacts count distinct pairs of overlapping whole caption boxes. Misses are incorrect owners at sampled centers. Travel is the measured key command to region readiness, in median / p95 / worst ms. The wide control has only three transitions.

| Placement | Width | First / regions | Listed entries | Contacts | Max clipped | Misses / tested | Travel |
|---|---:|---:|---:|---:|---:|---:|---:|
| Original | 1600 | 1 / 4 | 250 | 13 | 9 | 1 / 8 | 47.2 / 58.9 / 58.9 |
| Original | 640 | 2 / 28 | 385 | 13 | 6 | 3 / 47 | 44.3 / 80.2 / 93.4 |
| Placed | 1600 | 1 / 4 | 251 | 9 | 10 | 0 / 8 | 77.2 / 84.5 / 84.5 |
| Placed | 640 | 2 / 28 | 390 | 9 | 7 | 0 / 46 | 55.1 / 134.2 / 143.1 |

The three narrow and one wide misses in the original all involved ordinal 83 and the correct record was in the local text list. The remaining nine collisions after placement still matter. The original fit view still had all 144 texts below 10 px. No original objects were hidden. The separate 11-page printed list contained every record with a minimum measured 9.997 pt. The no-extension control matched the original server response. Stale export returned 409 and neither retired workflow produced a stray download. Separate wide-ID verification also passed, including the adjacent negative lookup.
