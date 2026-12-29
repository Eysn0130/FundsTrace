# Trusted one-payment comparisons

These are isolated Linux Cloud measurements on the synthetic directed ring in [the served experiment](RESULTS.md). G6 4.8.19 renders the real page with its actual graph and tracking contracts. The reference arm uses the original page at baseline `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3`. The experimental page loads the isolated adapter at `/lab/`. Both begin at the same manual coordinates, camera and initial projection order. Each completed addition is followed by its removal. Both change membership of the same CNY 0.03 payment on the existing A0 → A1 relationship. Every edit requires the complete fixture audit and a fresh independent graph read outside the timed window.

## V5 · four blocks of live edits

Chromium 156.0.8078.79. Wasm SHA-256 `ca5b502500effa11f22af5a890bce7407fb0dc74d2f0ca3f710140fc2972dfe1`. Reproduce using the build and scripts at `dd5243d17191172a296ca1b45db5fe0ca2f0e78b` and the [environment instructions](README.md). This series predates the rotating-hub memory correction. Chromium, application and database restart for each arm and size. Order alternates by size and reverses on each successive block. One arm runs at a time. No other tests or builds were scheduled concurrently. All production reads retain their natural row order after the initial projection.

```bash
python -B "$R/matrix.py" --wasm "$W" --served --reuse --rounds 5 --blocks 4
# Set MATRIX_DIR to the temporary directory printed on the first line.
python -B "$R/summarize.py" "$MATRIX_DIR" --rounds 5
python -B "$R/parity.py" "$MATRIX_DIR" --strict
```

The workload has 320 trusted table checkbox edits, 20 additions and 20 removals per arm per size. The main thresholds are 7999 plain, 8000 and 8001 reference reads. The extra control at 8002 allows a delta projection with 8000 unchanged accounts. A successful command completes the timed job. The separate strict comparison also checks drawing order and the actual live bitmap.

### Query-to-usable frame

All durations are in ms. Medians and nearest-rank p95 use the complete series including the first edits. GET starts at the application fetch and edit starts at the table change. Both end after the published graph, history and layout settle, two animation-frame callbacks and the exposed, interactive G6 surface returns the expected hit. This is a usability proxy. Actual display scanout remains unobserved. Plus denotes addition and minus denotes removal.

| Accounts | Arm | Edit | GET median | GET p95 | GET worst | Edit median | Edit p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 7999 | base | + | 10499.6 | 13755.9 | 14348.5 | 11879.2 | 15877.8 |
| 7999 | base | - | 11205.8 | 13880.4 | 14833.9 | 11679.5 | 14527.8 |
| 7999 | rust | + | 6697.6 | 8875.6 | 11553.5 | 8360.8 | 11557.6 |
| 7999 | rust | - | 6570.6 | 9658.7 | 9798.5 | 7313.8 | 10163.6 |
| 8000 | base | + | 5926.2 | 6817.7 | 7711.5 | 7573.7 | 9093 |
| 8000 | base | - | 5826.2 | 6666 | 9242.4 | 6551.3 | 7328.7 |
| 8000 | rust | + | 6046.0 | 8109.8 | 8247.4 | 7496.0 | 10528.2 |
| 8000 | rust | - | 6176.4 | 8683.3 | 9532.1 | 6580.7 | 9370 |
| 8001 | base | + | 5132.7 | 6732 | 8421.7 | 6788.9 | 9447.7 |
| 8001 | base | - | 5082.2 | 6808.2 | 8430.6 | 5591.8 | 7627.8 |
| 8001 | rust | + | 5779.5 | 7040.5 | 7546.4 | 7478.7 | 9372.9 |
| 8001 | rust | - | 5569.3 | 7112.4 | 7345.7 | 6029.0 | 7823.9 |
| 8002 | base | + | 2727.7 | 4095.2 | 5226.7 | 4301.3 | 7336.9 |
| 8002 | base | - | 2708.4 | 3725.9 | 5708.2 | 3586.3 | 4360.8 |
| 8002 | rust | + | 2470.7 | 3441.8 | 4564.3 | 3696.5 | 5960.2 |
| 8002 | rust | - | 2406.7 | 3376 | 4063.9 | 2713.7 | 4072.3 |

Each difference below pairs the same edit direction and position in its block. Negative means the candidate finished earlier. The count column gives how often that happened. Each individual block median has five pairs. Block variation and repeated use of the same sessions limit statistical inference.

| Accounts | Edit | Pairs | Median GET Δ | Earlier | Block 1 Δ | Block 2 Δ | Block 3 Δ | Block 4 Δ |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 7999 | + | 20 | -4300.2 | 20 | -5126.8 | -4751.3 | -3568.9 | -3493.5 |
| 7999 | - | 20 | -4353.2 | 20 | -5447.4 | -3956.7 | -4719.4 | -4271.9 |
| 8000 | + | 20 | 214.4 | 9 | 863.7 | 284.0 | -816.9 | 144.9 |
| 8000 | - | 20 | 785.0 | 6 | 93.0 | 1397.0 | 143.8 | 386.6 |
| 8001 | + | 20 | 476.8 | 6 | 814.4 | 564.7 | 868.8 | -123.6 |
| 8001 | - | 20 | 524.1 | 6 | 537.5 | 1355.6 | -829.2 | 510.7 |
| 8002 | + | 20 | -249.2 | 14 | -187.4 | -113.3 | -50.7 | -319.9 |
| 8002 | - | 20 | -110.0 | 11 | 205.0 | -114.7 | -668.0 | -105.3 |

### Server and browser attribution

Stage medians pool both directions within each arm and size. PUT and server use ASGI entry through the last body message. Projection wraps the actual graph query. Encode wraps graph transfer encoding when called. KiB and body come from browser resource timing, verified against the server graph response size. Read includes network and response handling. JSON is the response.json interval and can include body waiting. Expand reconstructs references. The separate table column times the flows response on the server.

| Accounts | Arm | PUT | Projection | Encode | Server | KiB | Body | Read | JSON | Expand | Table |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 7999 | base | 606.7 | 2525.2 | 0.0 | 3273.4 | 12188.4 | 89.4 | 3526.8 | 261.9 | 0.0 | 821.9 |
| 7999 | rust | 707.8 | 2570.3 | 0.0 | 3360.0 | 12188.4 | 91.8 | 3737.8 | 269.3 | 0.0 | 954.3 |
| 8000 | base | 776.2 | 2658.7 | 414.5 | 3640.2 | 117.5 | 1.8 | 3702.1 | 9.2 | 8.8 | 957.7 |
| 8000 | rust | 626.4 | 2743.3 | 397.7 | 3772.6 | 117.5 | 1.8 | 3834.6 | 10.9 | 11.8 | 1071.5 |
| 8001 | base | 511.5 | 2404.6 | 365.9 | 3243.4 | 117.5 | 1.5 | 3293.7 | 9.6 | 9.6 | 882.6 |
| 8001 | rust | 633.4 | 2657.7 | 364.6 | 3628.1 | 117.5 | 1.3 | 3682.7 | 8.0 | 9.7 | 965.8 |
| 8002 | base | 671.7 | 422.2 | 3.5 | 898.1 | 117.5 | 1.2 | 940.2 | 6.9 | 2.5 | 889.7 |
| 8002 | rust | 588.0 | 339.9 | 3.4 | 710.9 | 117.5 | 0.9 | 742.1 | 5.7 | 2.4 | 734.8 |

Index wraps createIndex, including adapter work. Wasm covers update within it. Layout counts explicit placement, opening overview, run and relayout. The fixed manual positions are retained. Render includes nested scene work. Labels and viewport time the original application functions. Draw covers the G6 canvas draw entry, region and full cover the corresponding drawing implementations. A zero may mean the hook was unused or elapsed less than the displayed resolution. The browser can schedule additional work. Intervals overlap and must not be summed.

| Accounts | Arm | Index | Wasm | Layout | Render | Labels | Viewport | Draw | Region | FullDraw |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 7999 | base | 12.8 | 0.0 | 0.0 | 6128.8 | 1365.9 | 21.7 | 4.6 | 0.5 | 10.8 |
| 7999 | rust | 106.8 | 2.2 | 0.0 | 1267.7 | 75.9 | 23.8 | 6.4 | 0.5 | 31.5 |
| 8000 | base | 28.9 | 0.0 | 0.0 | 413.0 | 44.6 | 36.5 | 5.1 | 56.1 | 0.0 |
| 8000 | rust | 36.5 | 2.2 | 0.0 | 401.8 | 52.4 | 34.8 | 5.4 | 61.6 | 0.0 |
| 8001 | base | 29.5 | 0.0 | 0.0 | 382.0 | 46.6 | 32.9 | 5.1 | 51.6 | 0.0 |
| 8001 | rust | 26.8 | 1.8 | 0.0 | 422.2 | 47.4 | 31.4 | 5.1 | 55.6 | 0.0 |
| 8002 | base | 15.7 | 0.0 | 0.0 | 283.5 | 41.4 | 30.3 | 5.0 | 57.5 | 0.0 |
| 8002 | rust | 13.2 | 0.2 | 0.0 | 261.4 | 40.3 | 29.2 | 4.9 | 45.5 | 0.0 |

### Input, frame gaps and memory

Down95 measures the first pointerdown queue delay. Pick95 covers the G6 center hit. Event95 uses the per-edit maximum Event Timing duration for entries with interaction IDs observed at a 16 ms threshold, using zero without an entry. Gap95 and worst use each edit’s longest animation-frame gap from the armed checkbox through settlement. The table after it uses all frame spans clipped to the GET window, including partial endpoints and time until the final hit. It checks their sum against the measured query. These report responsiveness while editing. Separate running-pointer and gesture controls measure actual movement.

| Accounts | Arm | Down95 | Pick95 | Event95 | Gap95 | Worst |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 7999 | base | 14.1 | 1.4 | 648 | 7737.5 | 8346 |
| 7999 | rust | 25.5 | 1.5 | 608 | 2512.6 | 2736.8 |
| 8000 | base | 39.3 | 1.6 | 568 | 1043 | 1282.7 |
| 8000 | rust | 19.4 | 4.1 | 616 | 851.5 | 1221.4 |
| 8001 | base | 13.1 | 1.3 | 528 | 858.6 | 925 |
| 8001 | rust | 23.4 | 3.2 | 608 | 790.2 | 1134.7 |
| 8002 | base | 18.4 | 1.1 | 736 | 732.3 | 973.5 |
| 8002 | rust | 16.4 | 0.9 | 496 | 605.7 | 884.4 |

| Accounts | Arm | QuerySpans | Median | P95 | Worst | Over50 | TimeInOver50% |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 7999 | base | 9813 | 16.7 | 29.2 | 8346 | 300 | 64.3 |
| 7999 | rust | 10865 | 16.7 | 28.1 | 2736.8 | 293 | 36.4 |
| 8000 | base | 10980 | 16.7 | 24.9 | 1282.7 | 238 | 23.0 |
| 8000 | rust | 11514 | 16.7 | 25.1 | 1221.4 | 275 | 23.3 |
| 8001 | base | 10388 | 16.7 | 23.9 | 925 | 201 | 21.0 |
| 8001 | rust | 10708 | 16.7 | 24.9 | 1134.7 | 242 | 22.9 |
| 8002 | base | 4518 | 16.7 | 41.4 | 973.5 | 195 | 36.8 |
| 8002 | rust | 3953 | 16.7 | 44.6 | 884.4 | 181 | 36.8 |

RSS is sampled about every 100 ms. MaxGapMs records the longest actual interval. Browser sums the runner’s Chromium descendants, runner includes Python and the server, and together takes the largest simultaneous sampled sum. These can double count shared pages and miss short peaks. EndHeapMiB is the maximum reported JS heap at a usable frame. IndexWasmMiB is index-instance capacity. Both can already contribute to process RSS.

| N | Arm | Samples | MaxGapMs | BrowserMiB | RunnerMiB | TogetherMiB | EndHeapMiB | IndexWasmMiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 7999 | base | 3084 | 2438.2 | 2224.9 | 450.3 | 2616.1 | 784.5 | 0.0 |
| 7999 | rust | 1734 | 2387.8 | 2123.2 | 459.2 | 2562.8 | 749.5 | 2.5 |
| 8000 | base | 1433 | 2629.2 | 1668.1 | 466.3 | 2116.3 | 387.3 | 0.0 |
| 8000 | rust | 1453 | 2331.4 | 1718.8 | 467.7 | 2140.7 | 362.8 | 2.5 |
| 8001 | base | 1341 | 1839.3 | 1773.1 | 465.8 | 2228.0 | 405.2 | 0.0 |
| 8001 | rust | 1387 | 1862.5 | 1651.0 | 466.8 | 2114.7 | 385.9 | 2.5 |
| 8002 | base | 1163 | 608.7 | 1764.8 | 450.8 | 2196.4 | 393.3 | 0.0 |
| 8002 | rust | 1056 | 531.5 | 1696.9 | 442.9 | 2124.5 | 401.2 | 2.2 |

### Live agreement and clarity

First table counts matching pairs across the complete model geometry and style digests, camera, live RGBA bytes and clarity counts. The last two columns are the worst candidate counts of intersecting label boxes and labels crossing a viewport edge. The second table compares ordered returned graph identifiers, the actual G6 child order, visible text and boxes and sampled owners. Its last columns split differing images by equal or unequal drawing order. The next table gives total visible labels, minimum nominal on-screen px, text differing from the model, sampled centers inside the viewport and wrong owners.

| Accounts | Pairs | Models | Camera | Bitmap | Clarity | OverlapMax | ClippedMax |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 7999 | 40 | 40 | 40 | 19 | 40 | 0 | 2 |
| 8000 | 40 | 40 | 40 | 40 | 40 | 0 | 2 |
| 8001 | 40 | 40 | 40 | 40 | 40 | 0 | 2 |
| 8002 | 40 | 40 | 40 | 40 | 40 | 0 | 2 |

| N | Pairs | WireOrder | DrawOrder | Text | Positions | Hits | DiffSameOrder | DiffChangedOrder |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 7999 | 40 | 0 | 0 | 40 | 40 | 40 | 0 | 21 |
| 8000 | 40 | 0 | 40 | 40 | 40 | 40 | 0 | 0 |
| 8001 | 40 | 0 | 40 | 40 | 40 | 40 | 0 | 0 |
| 8002 | 40 | 15 | 40 | 40 | 40 | 40 | 0 | 0 |

| N | Arm | Labels | MinPx | WrongText | Picks | WrongOwner |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 7999 | base | 720 | 13 | 0 | 1000 | 0 |
| 7999 | rust | 720 | 13 | 0 | 1000 | 0 |
| 8000 | base | 720 | 13 | 0 | 1000 | 0 |
| 8000 | rust | 720 | 13 | 0 | 1000 | 0 |
| 8001 | base | 720 | 13 | 0 | 1000 | 0 |
| 8001 | rust | 720 | 13 | 0 | 1000 | 0 |
| 8002 | base | 720 | 13 | 0 | 1000 | 0 |
| 8002 | rust | 720 | 13 | 0 | 1000 | 0 |

Within each arm, the same checks pair block 1 with 2 and block 3 with 4 by edit position. DiffSameOrder counts different images with the same draw order. These controls measure run-to-run variation in each implementation. They cannot certify any mismatching pair.

| N | SameArm | Pairs | WireOrder | DrawOrder | Text | Positions | Hits | Models | Camera | Bitmap | DiffSameOrder |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 7999 | base | 20 | 0 | 0 | 20 | 20 | 20 | 20 | 20 | 12 | 0 |
| 7999 | rust | 20 | 0 | 0 | 20 | 20 | 20 | 20 | 20 | 11 | 0 |
| 8000 | base | 20 | 0 | 20 | 20 | 20 | 20 | 20 | 20 | 20 | 0 |
| 8000 | rust | 20 | 0 | 20 | 20 | 20 | 20 | 20 | 20 | 20 | 0 |
| 8001 | base | 20 | 0 | 20 | 20 | 20 | 20 | 20 | 20 | 20 | 0 |
| 8001 | rust | 20 | 0 | 20 | 20 | 20 | 20 | 20 | 20 | 20 | 0 |
| 8002 | base | 20 | 9 | 20 | 20 | 20 | 20 | 20 | 20 | 20 | 0 |
| 8002 | rust | 20 | 8 | 20 | 20 | 20 | 20 | 20 | 20 | 20 | 0 |

### Findings and failures

- All 320 edits completed. Every candidate changed two node slots and three incident edges with zero rebuilds or fallbacks. Each of 8000 center picks returned the expected owner and all 5760 checked captions matched their models. Text measured at least 13 px. No overlapping label boxes appeared at this camera. Two boxes touched the viewport boundary with part outside. Dense scenes, other zooms and exports have separate limitations.
- At 7999 the candidate finished earlier in all 40 pairs. The main difference was rendering, 6128.8 ms against 1267.7 ms. Partial label refresh was used in all 40 edits, with a median of two nodes refreshed and as many as 2700 including 2698 unaligned anchors. Indexing became **slower**, 12.8 ms against 106.8 ms. The Rust call alone took 2.2 ms. Neither that call nor the differences between arms isolate a Rust speedup.
- At 8000 and 8001 the compact scene declined partial refresh in all 80 edits. Pooled add and remove p95 were worse for the candidate at both sizes. Some blocks reversed direction. The server median was also higher in both candidate runs. The 8002 control uses an existing server optimization in both arms. Its smaller server times and mixed per-block results do not transfer to the other workloads.
- The largest candidate gap was still 2736.8 ms. The browser and runner reached a sampled 2562.8 MiB together. The old sampler shared the server process. Actual sample gaps reached 2629.2 ms across the series, so short peaks could have been substantially higher.
- Strict comparison exited 1. All 40 cross-arm and 40 repeat pairs at 7999 differed in paint order. The 21 cross-arm bitmap failures occurred at edits **1, 2, 3, 5, 8, 9** in block 1, **3, 4, 7, 8** in block 2, **1, 2, 3, 6, 8** in block 3 and **2, 3, 5, 6, 8, 10** in block 4. Odd positions are additions. Within-arm comparisons differed in 8 of 20 base and 9 of 20 candidate images. In every comparison with the same G6 draw order the pixels agreed. These observations motivate an equal-order replay. They do not excuse the live failures or prove that order alone caused them.

## Same-order replay through the real checkbox

This control uses a fresh projection per arm for every phase. It records only ordered identities and a digest used to check the second projection. It aligns the second projection to the first without carrying any row contents to the next arm. Full projected facts must then match, normalizing only the ordering of the tracked ID set for the comparison. Separate tests reject changes to a single exact amount digit, changed membership, duplicate endpoints, missing nodes and invalid pairing. Repeated phases have their own order. The data fixture must return to the initial membership before changing arms.

The checkbox variant shares the same grid, click, overlay dismissal and usable-frame probe as the timing matrix. It does extra comparison work around the real GET. Its elapsed times are excluded from performance claims. The first 144-account test failed on a combined readiness assertion without recording which condition failed. The next trial printed the checks for all 12 arm edits. Each had one graph request, an enabled canvas and zoom 0.9999999999999999. The readiness assertion now uses the same absolute 1e-15 unit-zoom tolerance as the timing matrix. The comparison between arms still requires equality of the full camera.

| V6 control at 144 | Projections | Distinct node / edge orders | Views | All drawing comparisons | Crossing pairs / distinct samples | Mismatched views |
|---|---:|---:|---:|---:|---:|---:|
| Checkbox, three rounds | 7 | 7 / 7 | 11 | 7 | 0 / 0 | 0 |
| Direct editor, two rounds, 30 extra links, moved endpoint | 5 | 2 / 2 | 9 | 5 | 2739 / 15 | 0 |

Each row checks the opening, all additions and removals and four subsequent cameras. The drawing comparison covers offscreen G6 shapes in the opening and edit views. Every view checks live pixels, modeled styles, label data, order, incident lists and overlapping picks. In the second control `--hits audit` repeated the pick even at identical coordinates. Neither row is a large-graph comparison.

### Large equal-order checkbox results

Used V6 in independent sequential Chromium sessions with `--reuse --checkbox --surface --hits distinct`. At DPR 1 the opening was ordered. Later production projections in the reference arm used their own natural order. The paired arm then replayed that exact order. The additional DPR 2 run used ascending order on opening and removal and descending order on addition. Every run made a fresh application request for each arm and edit.

| Accounts | Extra flags | Projections | Distinct node / edge orders | Compared views | Whole drawing comparisons | Crossing samples | Different pixel count |
|---:|---|---:|---:|---:|---:|---:|---:|
| 7999 | `--rounds 5 --roam` | 11 | 11 / 11 | 15 | 11 | 26 | 0 |
| 8000 | `--rounds 3 --roam` | 7 | 7 / 7 | 11 | 7 | 18 | 0 |
| 8001 | `--rounds 3 --roam` | 7 | 7 / 7 | 11 | 7 | 18 | 0 |
| 7999 | `--rounds 2 --reverse --dpr 2` | 5 | 2 / 2 | 5 | 5 | 10 | 0 |

All 52 timed-gate checks, 26 per arm, observed one GET with unit zoom. The experiments also compared four opening views and 12 subsequent camera positions for a total of 42 paired views. All models, item order, local incidence order, drawing order, text and pick checks matched. All 30 whole-drawing comparisons matched at the individual drawable level. Each candidate used the patch on every edit with zero fallbacks. These are functional checks with additional instrumentation. They do not replace the live natural-order comparison or establish a timing win.
