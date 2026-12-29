# Complete served candidate · 2026-12-29 UTC

The [first matrix](MEASUREMENTS.md) ran the index and scene adapter in isolation. This second 80-edit run used the served candidate at `e7a04a6c7b00a9cab077df8b9593bf3479568b37`, including the full repaint correction, exact ID reader, pager, camera extension and optional label control. The placement button was available and no label was moved by the harness during timing. Use `matrix.py --served --wasm "$W" --rounds 5` and `summarize.py` per the [instructions](README.md). Production and G6 are unchanged. The Wasm SHA-256 was `b187f4b2efba8dadcf417673902cefe9ba78e1c02d50318366a6bb370b104678`.

**The observations support a specialized follow-up at 7999.** Render median fell from 3889 to 1244 ms and the worst frame gap fell from 5975 to 1724 ms. Indexing increased from 9.5 to 104.3 ms, of which 1.4 ms was inside the Rust update. Sampled peak browser RSS increased by 224 MiB. The server also took less time in that arm. Ordinary-order pixels failed strict equality on seven edits. Both arms remained slow enough to block interactive work. The candidate had longer GET medians on both edits at 8000 and 8001. At 8002 the addition median fell and the removal median rose. Retain this branch as a research candidate. These numbers cannot isolate a causal Rust benefit.

The same directed ring, G6 4.8.19 on Cloud Chromium 156.0.8078.79, 1600 × 1000 viewport, DPR 1, ordered opening, manual grid and unit zoom were used. The app issued live writes, table reads, graph GETs and unconditional verification reads against a private service. Browser and server arms ran one at a time in fresh processes. The starting arm alternated by size. No other benchmark or test browser ran concurrently. The environment was available for ordinary development work. The OS cache, CPU frequencies and scheduling were uncontrolled. No measured edit was discarded. Results exclude initialization. Each arm and size contributed five additions and five removals in alternation.

## Query and edit latency

Milliseconds. GET starts at graph fetch and Edit starts at the checkbox change. Both stop after the new membership, graph publication, history, pending layout, queued viewport, timer, two animation frames and a successful G6 hit. This is a usability proxy. The compositor was not independently instrumented. Nearest-rank p95 equals the maximum in each five-edit cell.

| Accounts | Arm | Edit | GET median | GET p95 | Edit median |
|---|---|---|---|---|---|
| 7999 | base | + | 6956.7 | 8873.8 | 8107.9 |
| 7999 | base | - | 7614.6 | 10399.8 | 7906.9 |
| 7999 | rust | + | 4503.5 | 4593.8 | 5382.8 |
| 7999 | rust | - | 4549.6 | 4703.6 | 4766.1 |
| 8000 | base | + | 3112 | 3384.3 | 3965.4 |
| 8000 | base | - | 3318.8 | 3556.8 | 3600.2 |
| 8000 | rust | + | 3323.8 | 3800.2 | 4229.9 |
| 8000 | rust | - | 3782.6 | 4121.7 | 3964.2 |
| 8001 | base | + | 3455.6 | 4781.8 | 4811 |
| 8001 | base | - | 3663.2 | 3999.6 | 3987.7 |
| 8001 | rust | + | 3586 | 3836.8 | 4591.2 |
| 8001 | rust | - | 3707.6 | 4756.3 | 3969.4 |
| 8002 | base | + | 2106.7 | 3477.1 | 3340.8 |
| 8002 | base | - | 1897.4 | 3003.6 | 2466 |
| 8002 | rust | + | 1718.2 | 1926.2 | 2686.3 |
| 8002 | rust | - | 1987.3 | 2199.1 | 2219.2 |

## Stage medians

Milliseconds over ten edits. PUT is the membership write. Projection, Encode and Server are nested backend graph timings. KiB is the graph body size. Body is browser responseStart to responseEnd. Read includes the asynchronous read and expansion. JSON is response consumption, including any remaining body wait, decoding and parsing. Expand resolves rows-v1 references. Index includes Wasm. Render includes layout, labels and viewport work. Layout zero means no observed placement, opening, relayout or layout-run call. Draw, Region and FullDraw instrument G6 draw, _drawRegion and _drawAll. These can nest and may be deferred. Table is the server's flows response. Do not sum the columns.

JSON carried the full 7999 projection. The other arms opened via NDJSON and used references on all measured edits. The server still recomputed full projections at 8000 and 8001 because the changed pair touches two endpoints and its incremental route requires 8000 unaffected nodes. At 8002 the server used its own delta. Rust marked two nodes and three incident relationships on every edit and rebuilt zero adjacency lists. All 40 candidate edits invoked the retained scene path and none reported an index fallback.

| Accounts | Arm | PUT | Projection | Encode | Server | KiB | Body | Read | JSON | Expand | Index | Wasm | Layout | Render | Labels | Viewport | Draw | Region | FullDraw | Table |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 7999 | base | 422.8 | 1884.4 | 0.0 | 2386.4 | 12188.4 | 43.7 | 2601.8 | 174.6 | 0.0 | 9.5 | 0.0 | 0.0 | 3889.1 | 998.6 | 13.6 | 4.2 | 0.4 | 6.6 | 552.5 |
| 7999 | rust | 393.6 | 1553.4 | 0.0 | 1969.1 | 12188.4 | 44.9 | 2132.4 | 186.2 | 0.0 | 104.3 | 1.4 | 0.0 | 1243.8 | 571.6 | 10.2 | 4.1 | 0.2 | 21.9 | 511.1 |
| 8000 | base | 352.0 | 1498.8 | 239.2 | 2059.1 | 117.5 | 1.0 | 2086.2 | 3.8 | 5.0 | 16.3 | 0.0 | 0.0 | 238.3 | 31.6 | 21.8 | 4.1 | 42.2 | 0.0 | 495.9 |
| 8000 | rust | 371.5 | 1661.3 | 241.7 | 2186.0 | 117.5 | 0.8 | 2216.9 | 4.6 | 5.4 | 20.2 | 1.5 | 0.0 | 267.9 | 31.8 | 22.7 | 3.9 | 33.8 | 0.0 | 552.4 |
| 8001 | base | 426.1 | 1725.7 | 240.7 | 2432.7 | 117.5 | 1.4 | 2459.7 | 5.9 | 4.8 | 17.2 | 0.0 | 0.0 | 249.6 | 28.0 | 20.1 | 4.2 | 37.2 | 0.0 | 543.6 |
| 8001 | rust | 378.1 | 1671.0 | 251.1 | 2252.0 | 117.5 | 1.5 | 2281.8 | 4.4 | 5.0 | 19.0 | 1.6 | 0.0 | 312.1 | 36.0 | 44.0 | 3.8 | 77.0 | 0.0 | 609.7 |
| 8002 | base | 521.1 | 296.1 | 3.7 | 597.2 | 117.5 | 1.2 | 638.5 | 4.1 | 1.9 | 10.6 | 0.0 | 0.0 | 270.9 | 37.7 | 28.3 | 3.7 | 49.4 | 0.0 | 685.9 |
| 8002 | rust | 441.5 | 297.1 | 3.3 | 575.7 | 117.5 | 0.9 | 601.1 | 5.0 | 1.6 | 12.5 | 0.2 | 0.0 | 215.0 | 32.5 | 22.2 | 4.2 | 37.0 | 0.0 | 587.1 |

## Timed frames and memory

Milliseconds until the RSS column. Down95 measures capture listener delay, Pick95 the final successful hit, Event95 the p95 of the largest per-edit Event Timing duration, including closing the overview. Browser reporting thresholds apply. Frame95 is the median of per-edit p95 rAF gaps. Gap95 and Worst summarize the maximum gaps per edit. Peak RSS sums sampled browser descendant resident pages every 100 ms, so shared pages may count repeatedly. HeapMax is the largest end-of-edit JS heap sample. Both are MiB.

| Accounts | Arm | Down95 | Pick95 | Event95 | Frame95 | Gap95 | Worst | RSSMax | HeapMax |
|---|---|---|---|---|---|---|---|---|---|
| 7999 | base | 37.2 | 1.6 | 376 | 39.6 | 5975.2 | 5975.2 | 2040.0 | 665.0 |
| 7999 | rust | 11 | 0.9 | 336 | 36.3 | 1724.1 | 1724.1 | 2263.5 | 614.6 |
| 8000 | base | 46.7 | 1.2 | 256 | 32.2 | 439 | 439 | 1672.9 | 340.3 |
| 8000 | rust | 6 | 0.7 | 328 | 30.9 | 586.2 | 586.2 | 1678.0 | 386.6 |
| 8001 | base | 10.1 | 1.2 | 296 | 26.9 | 559.4 | 559.4 | 1708.2 | 339.0 |
| 8001 | rust | 11.8 | 0.6 | 320 | 29.1 | 705.2 | 705.2 | 1700.4 | 347.7 |
| 8002 | base | 19.8 | 0.7 | 368 | 80.6 | 538.3 | 538.3 | 1726.5 | 338.8 |
| 8002 | rust | 9.1 | 0.7 | 288 | 65.2 | 424.6 | 424.6 | 1623.0 | 337.8 |

## Full-output and visibility checks

Each edit matched the unconditional graph read, complete ordered graph-view index, incidence and every rendered row. The fixture independently checked transaction IDs, direction, exact totals by currency, unknown bounds, counts and graph-wide totals. Models compares ordered digests by key over G6 presentation fields. Camera compares the complete group transform. Bitmap compares SHA-256 of the entire RGBA buffer. Clarity compares measured text counts, small text, clipping and overlaps. All 80 observations had nine node and nine edge labels in view. No measured text was smaller than 10 CSS px. Two labels touched the viewport boundary.

The 7999 baseline produced four distinct bitmaps across the two alternating membership states. The served candidate produced two. The other sizes each produced two in both arms. Differences remain failures under exact pixel equality. The separate all-projections-sorted control matched both edits, all pixels and both sampled crossing hit owners. That control is outside these timing tables.

| Accounts | Pairs | Models | Camera | Bitmap | Clarity | OverlapMax | ClippedMax |
|---|---|---|---|---|---|---|---|
| 7999 | 10 | 10 | 10 | 3 | 10 | 0 | 2 |
| 8000 | 10 | 10 | 10 | 10 | 10 | 0 | 2 |
| 8001 | 10 | 10 | 10 | 10 | 10 | 0 | 2 |
| 8002 | 10 | 10 | 10 | 10 | 10 | 0 | 2 |
