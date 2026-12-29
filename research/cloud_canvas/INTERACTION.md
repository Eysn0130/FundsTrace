# Browser interaction checks

These controls extend [the served evidence](RESULTS.md) and [timed edits](MATRIX.md). They use the V6 Wasm, Chromium 156.0.8078.79, loopback services and isolated synthetic databases in Cloud. [Reproduce from the repository root](README.md). All timings are in ms. Median / p95 / worst use the measured samples and nearest rank for p95. Interactive tests use actual production read and editor operations. Export readers run offline.

## Opening an original and removing a verified pair

The earlier edge test reached all ten originals, then timed out opening Remove. This failure is retained in [the first report](RESULTS.md#individual-original-rows-in-the-browser). Two new single-edge trials repeated all ten original DOM checks with `source_lab.py --events 5 --history --visit-originals`. The second also used `--align-menu`, scrolling the button into view and waiting two frame callbacks before the normal trusted click. In both traces the table scrolled 74 px before the button received pointerdown. Both showed the correct membership, focus and bound first removal action. Both removed the last pair, checked undo, redo and final undo. Neither trial proves that scroll caused the earlier timeout.

In the additional five-counterparty fixture, `--fan --history --visit-originals --align-menu` verified all ten observations and all five relationship actions, reopened the last pair and completed the same history sequence. The timing window covers the ten observation visits only. Each opens the native context and the record, checks the archive, CSV member, physical row, all ordered source fields and values in both response and visible DOM, waits two frame callbacks, then returns and closes. The next observation must still have the same drawer page and row order. Stage times include Playwright and independent assertions. They are not network-only timings.

| Visits | Context ready | Record and verification | From start to verified article | From start through close |
|---:|---:|---:|---:|---:|
| 10 | 8152.1 / 9946.1 / 9946.1 | 1050.6 / 1291.3 / 1291.3 | 9284.0 / 10947.3 / 10947.3 | 9510.3 / 11282.0 / 11282.0 |

For this ten-visit pilot, measured JS heap before and after explicit collection was 9644556 and 10293624 bytes. DOM nodes were 5178 and 5282, event listeners 917 and 922. The interval includes initializing the observation page. It does not isolate retained state or demonstrate a leak. Simultaneous sampled RSS of Chromium and the runner peaked at 1148.1 MiB over 741 sweeps. The largest gap was 326.8 ms.

## Reading the exported 8000-account graph

The first V6 `reader_lab.py --n 8000 --zones --capture` download occupied 27391911 bytes. It passed the 16000-entry list check on 320 pages, covering 8000 observed payments. The wide reading grid used 289 regions. Across these, every node body and every label had a whole view. All 16000 captions were present in the regional lists. Checking each occurrence including overlaps between regions examined 23838 entries over 578 list pages. The minimum size of a whole canvas caption was 13 px. No two whole text boxes intersected. All 578 sampled centers had their expected G6 owner. At an individual region boundary as many as 32 other captions were clipped. The original full fit at 0.02459 zoom had all 16000 captions below 10 px, with no hidden items.

Opening at 1600 px took 1564.0 ms. Across 288 region transitions, trusted-key controller time was 670.1 / 990.0 / 1271.9 ms. Waiting for the keyboard operation and G6 travel is a substantial cost. At 640 px, opening took 1164.9 ms and the first and last of 1782 regions showed 16 and 20 complete captions. This first narrow control sampled only those regions. Both widths returned the camera with zero measured matrix error. Separately, `precision_lab.py --n 8000 --reader` used the streamed graph, rejected a mixed request containing an adjacent nonmember, checked exact IDs after reload and in both drawer modes, and found each of three wide integers in the offline export with no adjacent false match.

## The dense viewport and the DOM controls

The fixture includes 20 node bodies, 40 text boxes, 23 intersecting paths, the original manual bend and a long EUR amount. Every sampled center had its expected G6 owner **before** any edit. A screenshot still showed the legend obscuring the A39 → A40 amount. Both the 72- and 8000-account assertions failed again after adding the DOM controls as fixed obstacles. The amount had no eligible clear position on the original edge. In a later 8000-account trial an independent path check also found A19 → A20 crossing the collapsed minimap controls. These overlay failures were invisible to the earlier center-only checks.

The workbench now measures data, paths and controls separately after explicit placement. It can put the same legend and inactive minimap strip on free space without changing any coordinate or camera to move a control. The initial attempt let the zoom button return home by 144 px between presses. The revised code keeps it fixed during active navigation. In the two 8000-account trials below, two trusted clicks at the identical point reached zoom 1.44, Enter and Space on the opposite control returned zoom to 1 and leaving the controls retired their translation. In the smaller trial the strip needed no move and a camera pan retired the legend. The original key rendered at about 6 px and the moved key at 12 px with all five entries. All five original 17×17 navigation targets retained their DOM center hits.

| Workload | Label overlaps | Body vs label | Path vs control | Text vs control | Sampled foreign path contacts | Moved amounts |
|---|---:|---:|---:|---:|---:|---:|
| 72 dark DPR 1 | 4 → 0 | 2 → 0 | 1 → 0 | 1 → 0 | 10 → 1 | 12 |
| 8000 dark DPR 1 | 5 → 0 | 0 → 0 | 2 → 0 | 1 → 0 | 13 → 7 | 11 |
| 8000 light DPR 2 | 5 → 0 | 0 → 0 | 2 → 0 | 1 → 0 | 13 → 7 | 11 |

The three placed views had all 60 centers, no text below 13 px, no clipped captions, no obscured centers and no omitted viewport witnesses. Undo returned to the original placement including its overlaps and original control positions. Redo returned to the clear control rectangles. Paths and labels can still intersect. A clear control rectangle here does not imply that every camera has an alternative position.

| DPR 1, 40 iterations each | Measured snapshot | Wasm planner and copies | Exhaustive JS planner |
|---|---:|---:|---:|
| 72, 633 chords | 2.90 / 6.00 / 8.10 | 0.90 / 3.00 / 4.90 | 3.85 / 10.90 / 22.70 |
| 8000, 510 chords | 3.40 / 6.50 / 12.70 | 0.90 / 1.40 / 3.40 | 3.45 / 8.10 / 11.70 |

All 80 placement vectors matched the independent exhaustive reference. Each snapshot contained 46 fixed boxes and 18 eligible labels with 64 choices each. This comparison excludes applying the edit, relocating controls and rendering.

The glyph check compares pixels with at least 192/255 mask coverage against the backdrop just before each canvas text fill. The dark controls went from 19 and 20 sites below 4.5 contrast to zero among 4221 and 4231 sites respectively. At light DPR 2 the count fell from 860 to 759 of 23475 final sites, including 83 below 3. Minimum final line medians were 11.644 dark and 18.423 light. Of 82 nonblank fill calls, two touching the right boundary produced no qualifying samples at either density. The live dark and light 8000 canvases differed from clean redraws at 143 and 326 pixels before placement in these trials. All three placed canvases exactly matched their own refreshed pixels. No general contrast or accessibility pass follows from these samples.

## Optional automatic curves and exact restoration

The first 8000-account experiment declined the worker. Its conservative index returned 288 edges, more than the 256-item planning bound. The preflight now uses the complete control polygon and caption to reject only clearly disjoint boxes, including edges with offscreen endpoints. The refined input contained 20 nodes and 23 edges, matching all independently witnessed obstacles. The worker gets only numerical ordinals, path opcodes and geometry. The main thread checks the binding, revision, current measured obstacles, allowed slots, labels and actual G6 quality before retaining the proposed automatic curves.

On the 8000-account scene, 56 trials chose A22 → A23 and A38 → A39. The counts from the application quality evaluator changed from 8 to 5 edge-label collisions and from 34 to 32 crossings. The four edge-node contacts and 13 node-label contacts persisted. Sampled foreign path contacts fell from 7 after label placement to 5. All 40 captions and 20 bodies kept their center hits. The measured first edit used 38.2 ms to capture and evaluate the scene, 358.4 ms from worker request to settlement including 243.9 ms computing, then 38.0 ms to check and apply it. These stages follow label placement. Cold restoration retained 11 ratios and two new automatic routes exactly. In a shorter preliminary two-run trial the median inline search reached 1342.7 ms. The repeated series varied considerably.

The matched control executes the same search on the exact captured input 20 times each way, reversing order every pair and comparing every answer. Worker wall time includes construction, imports, transfer in each direction and termination. The gap is the largest observed interval during a search, including the final partial interval. The synchronous search cannot yield to an animation callback.

| Accounts | Execution | Search | Wall | Largest frame gap | Animation callbacks |
|---|---|---:|---:|---:|---:|
| 8000 | Inline | 280.0 / 369.2 / 463.1 | 280.0 / 369.2 / 463.1 | 280.0 / 369.2 / 463.1 | 0 |
| 8000 | Worker | 207.7 / 303.8 / 361.2 | 240.8 / 380.2 / 394.1 | 18.3 / 21.7 / 74.2 | 293 |
| 72 | Inline | 1.7 / 4.9 / 7.1 | 1.7 / 4.9 / 7.1 | 1.7 / 4.9 / 7.1 | 0 |
| 72 | Worker | 9.4 / 16.4 / 26.6 | 41.7 / 69.0 / 103.9 | 17.5 / 19.1 / 19.9 | 46 |

The worker reduced long frame stalls in the larger search, while p95 wall time increased. In the smaller scene the search found no eligible improvement. The workbench recognized that case locally in 14.5 ms and launched no worker. Its 12 label changes and one remaining sampled contact survived undo, redo, both membership edits and a cold clone. In each graph the camera and every point, bend, policy and text were checked through the edits. Only the changed edge's caption could change while its payment was included.

An earlier small cold comparison failed when 805.0000000000002 became 805. The original snapshot collector rounds coordinates to two decimals. The optional workbench hook carries the exact observed node, control and anchor values in the existing full snapshot fields when it verifies those rounded values against the bound live scene. The fractional test includes a manual bend at (−10.123456789, 115.0625) and fractional offsets at A11. It preserved the original identifiers and metadata. Fifteen retired or inconsistent snapshot controls and filtered passthrough were also exercised. The native collector and production files remain unchanged.

The 8000-account failure control held a real reply until a trusted Shift press, delivered an invalid slot, and forced a proposal that failed the real rendered-quality test. Each attempt kept the label edit, left the automatic curves unchanged and could be undone. Redispatching the delayed reply did not change any route. All four workers including the successful retry terminated. The retry passed the same membership changes and cold comparison with the fractional bend intact.
