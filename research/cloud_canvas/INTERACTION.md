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

## Combined workbench, binding guards and frame visibility

The combined candidate loads retained refresh, hover completion, precise snapshots, the worker, placement controls and the optional offline reader together. The smoke test checked add, remove, and a real observation in the drawer. A 144-account gesture cycle and a 72-account four-edit lifetime check passed. The latter had no retired graph, index or frame reachable in its collection checks. Heap rose by 673568 bytes and live DOM count was unchanged. These short checks establish integration only.

In the 8000-account fractional control, 15 real worker replies contained useful proposals. The test changed one in-page condition at the instant of each delivery. It exercised a different case, canvas, mismatched case and canvas generations with matching IDs, view revision, index, graph object, tracked set, refresh conflict, pan, export, moving arcs, analysis revision, membership digest and resolution revision. Every rejected proposal left the pose and camera unchanged. These are simulated binding changes under an active synthetic command. The full switch and stale-read tests remain separate. A further withheld reply timed out at 5001.3 ms. The delayed input, invalid ordinal and no-improvement controls passed again. Twenty workers started and terminated across the failure cases and valid retry. The successful edit survived undo, redo, inverse payment edits and a cold clone.

An independent frame observer now compares visible G6 label and node boxes against the actual DOM legend, minimap, live graph status and open drawer rectangles. It also asks which DOM element receives each center hit. A synthetic status covering A0 first allowed the pointer through and then accepted pointer events. Only the second phase blocked the browser hit. Both phases recorded the intersection and **neither** changed G6 ownership. This passed at 72 and 8000, including light DPR 2. The live matrix records these checks after timing, including potential rectangular intersections which can include transparent padding. A discrepancy in the identities behind controls or any blocked center fails the new strict comparison. Shared intersections are reported separately. Older matrices lacking these observations remain unmeasured.

Two Chromium controls at 144 accounts with all options and ordered server projections had zero failures in two pairs each. The two Linux Electron controls at 144 used the original live ordering after opening. Bitmap differences occurred in one of two pairs in the first run and two of two on the second. G6 drawing order differed in all four pairs. Models, camera, label content, positions, hit results and clarity counts matched. Both browsers in the second series had no G6 or DOM center failures and no detected text or body intersections with the checked controls. Three local reporting tests covered legacy data, missing and ambiguous observations, shared overlap and blocked centers.

The same 72-account candidate produced HTML, PNG, PDF and XLSX and retained every fact, position and camera on reopen. PNG and PDF recovered all 72 flow IDs. Both scenes still had nine text overlaps and seven body contacts. The PNG minimum font size was 9.57 px and the PDF minimum was 14.36 px. Three short input cycles included 54 events. The p95 dispatch delay was 174.3 ms and worst observed callback gap was 334 ms.

With the reader enabled, all 144 captions and all 72 node bodies appeared whole somewhere across both the four-region wide and 28-region narrow sweeps. All 54 sampled owners matched. Nine overlapping pairs persisted in each view sequence. The first whole-graph narrow fit still had 144 tiny labels. The 144-entry print view and cancel checks passed, and the stale export returned 409 with no unexpected download. Trusted Space key to idle measured 29.2 / 63.3 / 63.3 ms across three wide transitions and 26.7 / 34.0 / 34.8 ms across 27 narrow transitions. These in-page intervals include the busy state and rendering turns. The controller wall time includes Playwright overhead.

Each individual native original visit now records its four durations, independent physical CSV position, synthetic observation ID and page. A two-counterparty trial observed four distinct source rows and completed history. Each click and verification remains on the served browser path. A harness command initially concatenated a Git option and a syntax check and exited before any browser test. The corrected command passed, and both stable Chromium comparisons were independently rerun with the strict CLI returning zero.

## Confirmed pairs at the 500-event boundary

The V6 repeat used each new temporary case's own generated UTF-8 source archive. The original importer, production graph projection and source review own the observations and events. The tests compare the expected pairs to the real served edge or node drawer in 50-entry pages. They verify the complete membership, exact string amounts, currency, direction, event references, row counts and menu actions. Removing the final event must remove both its source observations together and nothing else. Undo, redo and a final undo each check the expected membership and displayed data. These controls did not modify the application's decision or review limits.

| Events | Observations | Event pages | Observation pages | CNY | EUR | Aggregate member IDs | Removal page |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 499 | 998 | 10 | 20 | 417.50 | 830.00 | 998 | 10 |
| 500 | 1000 | 10 | 20 | 417.50 | 835.00 | 1000 | 10 |

The two edge runs each checked the last source on the first and last observation pages using the native context and original article. ID 50 corresponded to physical row 51. IDs 998 and 1000 corresponded to rows 999 and 1001 in their respective archives. All aggregate and page memberships and four article checks passed. Both page-10 menu and history sequences completed.

### One beyond the boundary and one beyond the native review limit

| Events | Observations | Event pages | Observation pages | CNY | EUR | Aggregate review | Removal page |
|---:|---:|---:|---:|---:|---:|---|---:|
| 501 | 1002 | 11 | 21 | 417.50 | 840.01 | All 1002 | 11 |
| 513 | 1026 | 11 | 21 | 437.76 | 880.65 | Refused before request | 11 |

For 501, the aggregate review contained the exact forward set and no reverse IDs. Its original-record action was then exercised separately for every one of the 1002 IDs. Every physical row number, archive name, member path, ordered header and value matched the synthetic generator. These requests were made through the browser under that active review. The first and final page checks also opened individual visible original articles for IDs 50 and 1002. The source data occupied CSV rows 51 and 1003 respectively.

The native review limit is 1024 members. At 513 events the interface displayed its refusal and sent zero aggregate review requests. The served paged drawer remained complete, including the observation whose physical row was 1027. The two page-11 actions each removed just the selected pair. The compare-and-set membership and geometry checks passed after remove, undo, redo and final undo. The tests preserved the original exact CNY and EUR totals independently, including the direction and same-valued lower and upper bounds.

Reproduce these four edge checks with `source_lab.py --wasm "$W" --events N --history --align-menu`, using 499, 500, 501, and 513. Add `--all-originals` only to the 501 run in this comparison. The separate node experiment uses `--fan --visit-originals` to activate and verify each visible article.

## A visible original for each of 1002 observations on one node

```bash
python -B "$R/source_lab.py" --wasm "$W" --events 501 --fan --visit-originals --history --align-menu
```

The node connected to 501 generated counterparties. Each confirmed event had two source observations. The served graph showed CNY 417.50 and EUR 840.01, each with equal lower and upper bounds. There were 11 event pages and 21 observation pages. Every observation button was activated on the current page. Each visit opened the original in the application's review panel and checked the archive name, member, physical row, ordered response cells and the full rendered article against the pre-import record. All 1002 IDs were distinct and the physical rows covered exactly 2 through 1003. The last page had two entries.

Measurements in milliseconds over all 1002 visits, including controller work, HTTP, content checks and layout. P95 uses nearest rank. The context interval starts before the drawer button click and ends when the correct review is ready. The article interval starts there and includes the second click, verification and two animation frames. The next two rows are cumulative. They share the initial start and cannot be added to those intervals. These are deliberately serial operator checks.

| Interval | Median | P95 | Worst | Slowest ID | CSV row | Page |
|---|---:|---:|---:|---:|---:|---:|
| Review ready | 7977.26 | 10502.57 | 14496.77 | 670 | 671 | 13 |
| From review to original article | 1018.18 | 1442.45 | 3726.57 | 357 | 358 | 10 |
| Through article presentation | 9017.84 | 11921.68 | 16098.57 | 244 | 245 | 17 |
| Through close | 9350.90 | 12333.63 | 16593.89 | 244 | 245 | 17 |

The cumulative visit intervals took 9575.0 seconds. The first 100 visits had a median of 9887.46 ms through close. The last 100 had a median of 8903.75 ms. Waiting for the real review dominated. This was a single candidate sequence with an independent fixture, without a paired speed comparison.

| Browser counter | Initial after GC | Highest sampled | After final page before GC | Final after GC |
|---|---:|---:|---:|---:|
| Used JS heap, MiB | 23.72 | 25.86 | 25.18 | 24.57 |
| DOM nodes | 7286 | 10577 | 8387 | 7316 |
| Event listeners | 916 | 966 | 917 | 917 |

The browser counters were sampled before opening the observation list, at each page boundary and after the final collection. The opening and closing checks requested collection twice each. The independent process observer took 72941 samples. Its longest gap was 467.4 ms. Peaks were 1295.24 MiB summed browser RSS, 499.16 MiB Python runner and service RSS, and 1768.30 MiB simultaneous total. Summed process RSS may count shared pages more than once. Brief peaks between samples remain possible.

After the timed sequence, the 11 relationship pages covered all 501 unique keys with disjoint pairs and complete membership. The last relationship was opened by keyboard. Both articles matched again, giving 1004 successful article checks in total. The native menu then removed that pair, followed by undo, redo and undo. Those two repeat visits and history actions are outside the 1002 timing samples. The retained heap increased by 0.85 MiB, the DOM node count by 30 and the listener count by one. The initial page showed events and the final page showed two observations. These endpoints are distinct browser states and this test alone cannot establish a leak or its absence.

The link checks here compare against the current graph and the synthetic pair declarations. The next control binds both endpoints separately to the imported raw accounts.

## Scene and snapshot retirement

A simulated interruption in the harness exposed a gap between computing a change set and rendering the matching publication. Two references to one mutable object could not prove that its metadata was unchanged. A deferred change set could also survive another index request. One captured publication now owns a single-use plan. Store the analysis revision, resolution revision and membership digest by value. Check the current binding, full index, graph, view, screen status and view revision before entering the retained renderer and again during the render. The application advances the revision exactly once before appending models. Loss of eligibility returns to the application's own rendering path.

The deterministic Node test supplied 38 cases per index implementation, including the real Wasm module. Each case invoked the render twice to check single use. The uncorrected adapter failed 54 of the 76 expectations. Both updated arms passed all 76. Injected invalidations include a replacement carrying identical facts, an extra index, a projection, case and canvas A→B→A, and revision changes at entry and inside the renderer. These are deliberate interruptions in a test harness. They do not establish how often production has such a race. The separate 120-step comparisons of JS and Rust against the original index and the lazy edge dependencies also passed.

Three further controls failed on the old code. A failed screen could return an enhanced snapshot. An in-place membership change still allowed a pending hover repaint. An array containing one wide observation ID passed camera validation through implicit string conversion. The corrected controls require a live publication and a positive decimal BIGINT token or a positive safe integer. Snapshot and camera tests passed 17 invalidations each. The hover settlement test accounted for all 21 scheduled callbacks without an invalid paint. Saved camera metadata is omitted on a stale capture. The application's underlying snapshot remains under its own authority.

```bash
node "$R/publication_guard_test.mjs" "$W"
node "$R/camera_test.mjs"
node "$R/snapshot_test.mjs"
node "$R/hover_test.mjs"
python -B "$R/binding_lab.py" --wasm "$W" --n 72
python -B "$R/binding_lab.py" --wasm "$W" --n 8000 --stream
```

The served controls used the unchanged V6 Wasm. Workbench smoke at 72 and 8000 produced two patches each and zero fallbacks. The 72-account interleaving test passed reordered responses, both A→B→A switches, a superseded add, an actual 409 and a held write across a switch. A deliberately lost acknowledgement left one write and 73 members on reopen. At 8000, replacement of a full NDJSON read held after the first 39867 bytes left the latest graph in place. Cancellation was observed 2060.8 ms after replacement began and 0.7 ms after releasing the held read. These are distinct clocks and a single sample.

Cold opening with the combined options at 72 matched all positions, current facts and saved camera. The 8000-account fractional-bend test passed the held, timeout, invalid and non-improving Worker cases. The final cold clone kept two automatic route changes and 11 placed labels. In the tested window 20 bodies and 40 text centers all picked correctly. The minimum measured font was 13 px. No overlap between text boxes or control occlusion was detected there.

## Choosing a live caption behind a different pick

Use `workbench.py --wasm "$W" --n 8000 --captions` or add `--all-tools`. In 视图, 视区标注 opens a native dialog for the currently visible text. The viewport index supplies possible items. The actual G6 text boxes determine inclusion. Each item keeps its own account or directed relationship key, including when positions or captions coincide. The search, page and detail actions operate on the current drawing. Closing, changing camera, changing publication or starting a new membership operation retires the list. The native account or relationship drawer remains the source of the details.

```bash
for n in 72 8000; do
  python -B "$R/caption_lab.py" --wasm "$W" --n "$n" --rounds 20 --capture --faults
  python -B "$R/caption_lab.py" --wasm "$W" --n "$n" --rounds 20 --capture --faults --compact --light
done
```

The first 1280 × 720 light pilot failed. The original test span of 820 CSS pixels placed the coincident account pairs outside that plot. G6 yielded a wrong owner on a relationship but the account condition was untested. Repeated the test at both widths with the same 480-pixel span at zoom 1, and asserted all four endpoint texts and both relationship texts were fully visible. Dark is 1600 × 1000 at DPR 1. Light is 1280 × 720 at DPR 2. These configurations change size, color and DPR together.

In all four coincident windows the G6 center owner differed for A0, A1 and A0 → A1. The list kept both A0 and A2, both A1 and A3, and both superposed outgoing relationships separately. The four native actions per window checked the A0 and A2 accounts and their outgoing relationships. They reached exactly the expected members, directions, currencies and strings, including EUR 9999999999999999.99. Each configuration rejected 15 retired actions and the corresponding detached buttons. Both large trials canceled a scan in progress. Closing preserved the camera, positions, complete control points, manual ratios, labels, tracked set and history count. These checks do not remove the original G6 pick ambiguity.

The overview refits the same graph. The reference walks every visible G6 group directly. The check compared all text and identities in order, 50 per page, with no duplicate or missing entries. Each row's text ranges stayed inside the row and clear of the button. The body text measured 15 CSS px throughout. The minimum reported contrast includes the smaller account or endpoint heading, using computed foreground and opaque background colors. It does not estimate rasterized glyph coverage. Clipped counts refer to text crossing the original drawing boundary that was included in full in the dialog. The large fit's original tiny labels remain.

| Accounts and display | View | Checked | Pages | Clipped | Minimum contrast |
| --- | --- | ---: | ---: | ---: | ---: |
| 72 · dark | coincident | 40 | 1 | 0 | 7.34 |
| 72 · dark | overview | 144 | 3 | 0 | 7.34 |
| 72 · light | coincident | 28 | 1 | 7 | 5.13 |
| 72 · light | overview | 144 | 3 | 0 | 5.13 |
| 8000 · dark | coincident | 40 | 1 | 0 | 7.34 |
| 8000 · dark | overview | 16000 | 320 | 0 | 7.34 |
| 8000 · light | coincident | 29 | 1 | 8 | 5.13 |
| 8000 · light | overview | 16000 | 320 | 0 | 5.13 |

Timing uses 20 opens per row, alternating trusted Enter activation and mouse click. Values are **median / nearest-rank p95 / worst**, in milliseconds. Queue begins at the trusted click timestamp and ends at the capture handler. Ready runs from that same timestamp through the first update with a populated list and one more animation frame. Gap measures the longest interval per open from handler entry through those callbacks. Browser RSS sums the Chromium processes. Combined includes the Python runner and service at the same sample. These peaks cover the opens and the subsequent page-by-page checks.

| Accounts and display | View | Queue | Ready | Frame gap | Browser MiB | Combined MiB | Sampler gap ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 72 · dark | coincident | 12.5 / 22.3 / 24.1 | 79.2 / 94.0 / 94.7 | 52.5 / 58.7 / 73.8 | 879 | 1161 | 147.5 |
| 72 · dark | overview | 10.8 / 24.9 / 31.8 | 72.1 / 96.7 / 110.0 | 46.9 / 66.9 / 72.0 | 889 | 1183 | 138.3 |
| 72 · light | coincident | 10.1 / 26.4 / 29.5 | 72.9 / 104.9 / 114.5 | 49.7 / 60.7 / 84.7 | 1010 | 1297 | 135.5 |
| 72 · light | overview | 10.5 / 26.5 / 29.6 | 76.9 / 110.5 / 150.3 | 50.9 / 66.3 / 122.0 | 1026 | 1315 | 169.0 |
| 8000 · dark | coincident | 9.4 / 23.7 / 34.2 | 81.7 / 125.3 / 161.7 | 52.5 / 103.3 / 121.4 | 1231 | 1540 | 157.2 |
| 8000 · dark | overview | 11.8 / 30.9 / 60.3 | 194.3 / 242.7 / 264.1 | 111.6 / 143.5 / 159.3 | 1422 | 1748 | 271.3 |
| 8000 · light | coincident | 10.8 / 25.6 / 33.3 | 83.3 / 108.4 / 110.9 | 52.6 / 72.0 / 80.6 | 1402 | 1710 | 138.3 |
| 8000 · light | overview | 12.3 / 32.5 / 41.7 | 173.2 / 193.6 / 272.8 | 91.5 / 136.7 / 163.5 | 1633 | 1956 | 175.8 |

The list made all 16000 entries addressable on both overview runs. The 163.5 ms worst frame gap at large scale remains a responsiveness risk. The tests exercise individual access. They do not establish simultaneous legibility on the original drawing.

### Integration with the caption chooser

The seven combined checks passed. Both drawer sizes and the original placement control remained accessible. At 7999 and 8000, after each add and removal the independently expected 502 incident actions were still present and six altered models were refused. A keyboard action opened the intended offscreen CNY 0.07 source. Two trusted cycles at 144 and eight editor changes at 72 passed the gesture and lifetime harnesses. The 72-account offline sweep retained 13 overlapping pairs and one of eight wide and three of 47 narrow sampled center misses. The same caption, number 83, accounted for all four misses and was still accessible by list. The stale export returned 409 without a download.

The 144-account stable order Chromium control passed the strict comparison on both checkbox edits. On Linux Electron 44.7.2 both live pairs matched on pixels, models, camera, text, positions, owner and clarity despite two different wire and painting orders. Neither arm had a blocked center. The earlier Linux Electron mismatches remain in the record.

## Direction and membership after removing a pair

A complete union of IDs and matching global totals cannot detect two equal-valued transactions assigned to each other's edges. The new negative control reverses two reciprocal pairs with the same EUR amount of 9999999999999999.99 and distinct wide observation IDs. It retains the aggregate amount, membership and currency. The directed check rejects the swap. Three test methods cover this case, permutations, a removed pair and eight corrupted records or relationships.

The synthetic importer assigns the account and observation keys. Before requesting any graph, the harness matches each unique original serial number to its raw payer, payee, currency and amount. It checks a bijection between those source numbers and the application's account keys for this single-bank fixture. The oracle then checks each directed relationship independently on the authoritative graph and on the actual G6 model. It verifies both members of every declared pair, the exact strings per currency and equal lower and upper bounds. The source fixture supplies the confirmed pairs. The oracle makes no decision about whether real observations represent one payment.

Both five-event pilots and the following five serial runs passed with `--history --align-menu --all-tools`. The larger runs verified 2514 event memberships and 5028 observations. Each history run checked the starting state, removal, undo, redo and final undo. All camera matrices and surviving positions stayed exact, including the fan where removal deleted a counterparty. For those five large cases this covers 2523 directed edge instances for each representation over the five states.

| Shape | Events | Observations | Relationships before → after removal | Final observation page |
|---|---:|---:|---:|---:|
| Single relationship | 499 | 998 | 1 → 1 | 20 |
| Single relationship | 500 | 1000 | 1 → 1 | 20 |
| Single relationship | 501 | 1002 | 1 → 1 | 21 |
| Single relationship | 513 | 1026 | 1 → 1 | 21 |
| Node with distinct counterparties | 501 | 1002 | 501 → 500 | 21 |

The runs again checked representative original articles and the 513-event refusal. They did not repeat the timed 1002-article walk. That walk is recorded separately above.

## Payments without a second account

Run `python -B "$R/terminal_lab.py" --wasm "$W" --count 51 --faults` with the combined tools and synthetic imports. The test declares all CSV records, including one untracked payment. Real import and table reads associate observation IDs with the declared rows. It checks direction, exact per-currency subtotals, three actual G6 relationships, every ID, both paging modes and the rendered text.

The original optional node list followed incident edges. With five one-sided payments it lost all five on the mixed account (3 of 8), missed the other single payment and missed both unknown-direction source rows. The graph subtotals were already present. The new list keeps the incident IDs, pages the tracked exact account through the native observation endpoint 50 at a time, and admits only canonical postings that are absent from every edge. The source-ledger count includes directed rows. A financial subtotal count is only a lower bound as the application can combine observations into events. Printed aliases require an independent ID read before exclusion. The drawer publishes the set only after the last page passes its guards. Row actions use the existing canvas-bound lookup. For every directed item the payer and payee must match the graph endpoints, allowing the native name-only leaf with its missing counterparty number.

With 51 one-sided payments, both views returned 54 of 54 IDs on the mixed node, 1 of 1 on the other terminal, 2 of 2 on the opposite account, 2 of 2 on the unknown source and 1 of 1 on the name-only leaf. There were 57 distinct tracked observations. Single opening times with faults enabled ranged from 3325 to 5917 ms. These are functional checks. The added reads have a real cost.

The first correction admitted five of 21 injected faults. They changed ownership, simulated a printed alias, or altered economic effect, currency or amount. With count, alias and source fact checks all 21 were denied and clean retries passed. A real page two was completed and withheld, then returned after supersession, a reopen and another account. All three cancellations aborted the signal. Release to old completion took 13.3, 12.8 and 5.1 ms respectively. No partial page appeared or displaced a newer drawer.

The original article test first missed the CSV member `table.csv` in the displayed location. After correcting that expectation four native originals passed. The next two records had no payer or payee. The production context read on the first returned HTTP 422. A separate probe found the correct registered source and a digest-verified 28-cell row through the application's original reader. Both findings are retained for the next check.

## Original evidence for unknown direction

The unmodified context request returned 422 on both the 0.00 and 12.34 records because neither has a payer or payee. The normal context and its authorization remain intact. The research service alone exposes a read of an individual registered original. A tracked observation lookup admits the exact case, canvas, analysis and resolution revisions, membership digest and flow ID, restricted to direction unknown with neither side. The native locator must name the source and record for that flow. The existing original reader verifies the retained file and reads the physical cells. The adapter checks admission again after reading, sends no file, and creates no review or financial action. The browser compares the v1 flow-source manifest and import journal, then rechecks the canvas-bound observation before showing any cells.

The first browser implementation rejected a valid article. The link disposition was `imported`, while the journal disposition was `unresolved`. Also the registration's record number 2 referred to physical CSV row 3. The corrected comparison uses the two distinct locations and statuses. All 28 ordered raw cells from each unknown entry matched the synthetic CSV and the displayed list, including empty fields and exact numbers. The two amounts remained respectively no movement and unknown effect. Four ordinary articles with nine cells each passed through the existing review. The modal retained all 56 header and value elements at 384, 640 and 1600 CSS pixels with 15 px type, no horizontal overflow or clipped cells. Escape and the close button returned focus to the original trigger.

With 498 one-sided rows the mixed node had 501 entries. The complete 504-observation graph had only the three declared relationships. Both modes reached page 11. The first mixed opening took 13010 ms in this single functional run. The sample is too small for latency inference. The eleven requests rejected by the service comprised three retired bindings, missing case and canvas, absent record, unregistered source, another posting's registration, an oriented flow, malformed ID and absent ID. The browser rejected 23 altered replies. Four independent holds covered the manifest, original, journal and final observation. The fifth held the original across a drawer A→B→A switch. Old delivery plus two animation frames took 19.6, 16.8, 20.1, 29.9 and 12.5 ms. Each lost its signal and could not overwrite the new view. All 21 account fault cases, three delayed account reads and retries passed again.

These results exercise the isolated adapter. The production 422 and the product's regular side-based review remain unchanged. An existing alternate case, alternate canvas, exact registration mismatches, history, fresh process and larger matched timings are separate checks.

## Reading the registered row on the intended canvas

M54 is the negative control. The current service checks use `python -B "$R/terminal_authority.py" --wasm "$W"` with a fresh temporary directory and backend. Two canvases have identical selected IDs and the same digest and analysis revision. A second synthetic case uses the same printed account, file name and headers. Both target rows have a registered original in the first case. The other case and the other registration in the first case are real synthetic imports.

The original GET alone accepted a different canvas with identical membership and ignored changes to the case and canvas generations on both rows. It rejected a different case, wrong registered sources, another position in the same file and changed revisions. The corrected workbench binds each read first. It uses the current tracked observation and native registration. Its opaque handle is returned out of the URL, accompanies a single GET in a request header, expires after 90 seconds and is held only in this process. The store is limited to 64 registrations and retains no cells. Changing any bound field consumes and rejects the read. The live registry, revision, positions, membership and source bytes are still checked. Generation numbers belong to the opening client. The service checks their equality across that read. The browser separately checks the current generation and retires the request as the view changes. This is an isolated consistency control, with no product login, permission or review authority conferred.

On both targets, all ten changed-scope GETs per row returned 409. Reuse after any of those failures, reuse after success, a missing handle and seven invalid registrations per row were refused without cells. A fresh request for each original matched the declared 28 cells and the registered physical position. In the separate served browser run all six articles, 11 invalid registration requests, 29 altered replies and six interrupted deliveries passed. The latter included the new binding step. The former incident-only calculation remains an executable control at 0 of 1, 3 of 8 and 0 of 2, alongside the complete drawer result.

## Two source histories and an independent restart

`terminal_replay.py --rebind --history mixed unknown --articles` passed on V6 in Chromium. Before history, each of two separate binding changes held a completed account page and a completed original. On the canvas trip both canvases had exactly the same IDs, revision and digest. On the case trip the previously unseen original had the same printed account and filename and a different 0.41 amount. For every round trip, B opened the correct original, the returning A used a new generation, the prior drawer was disconnected and the old signal was aborted. Releasing A's held reply after new A had opened a different original or its own final page preserved the displayed content. Release plus two frames took 20.4 and 20.0 ms for the canvas and 26.0 and 13.7 ms for the case.

A fresh small case started with 11 tracked observations on five accounts and three relationships. The first series removed a one-sided 0.05 CNY payment, undid, redid and undid. The mixed node's incoming CNY moved through 0.09, 0.04, 0.09, 0.04 and 0.09. Incoming EUR stayed at 0.02, outgoing CNY at 10.09 and outgoing EUR at 0.06. The other terminal retained its 1.27 CNY income. A second series did the same for the 12.34 unknown-direction entry. Only the source counts changed. The 0.00 record remained visible with no movement. Neither record acquired a direction or an edge.

At every step the old drawer and a previously registered original read were unusable. The desired list, prior list, receipt, tracked set, application graph, complete index and G6 items had to agree. The removed observation remained in the native unfiltered ledger. The harness then closed Chromium, stopped the listener and closed the database, exited the child process and launched a different one on the same temporary directory. A fresh profile had an empty undo stack and rejected the pre-restart handle. It re-read every node and both unknown originals.

Across these ten complete states the harness walked 100 event and observation pages with 272 row appearances. It opened the declared nine-cell article ten times and the two 28-cell articles 18 times in total. These counts include repeated checks of the same postings. The old edge-only list still missed all terminal-only and unknown records and found just three of the mixed account's eight opening observations.

## Crossing the final-page boundary during history

`python -B "$R/terminal_replay.py" --wasm "$W" --count 498 --rebind --history mixed --articles` completed the same A→B→A checks with 504 tracked observations, five accounts and three links. The canvas and case switches each withheld the second account page and an unknown original until the returning drawer showed fresh evidence. Release through two frames took 35.2 and 13.5 ms on the canvas and 20.8 and 17.5 ms on the case. No withheld response replaced the final page or article.

| State | Tracked | Mixed entries per view | Pages per mixed view | Incoming CNY | Incoming EUR | Outgoing CNY | Outgoing EUR |
|---|---:|---:|---:|---:|---:|---:|---:|
| Opening | 504 | 501 | 11 | 620.01 | 0.02 | 10.09 | 622.50 |
| Remove | 503 | 500 | 10 | 620.01 | 0.02 | 10.09 | 617.52 |
| Undo | 504 | 501 | 11 | 620.01 | 0.02 | 10.09 | 622.50 |
| Redo | 503 | 500 | 10 | 620.01 | 0.02 | 10.09 | 617.52 |
| Undo again | 504 | 501 | 11 | 620.01 | 0.02 | 10.09 | 622.50 |
| Fresh service and browser | 504 | 501 | 11 | 620.01 | 0.02 | 10.09 | 622.50 |

Each change used the real editor and checked the complete previous and desired membership and the receipt. The removed 4.98 EUR observation was still in the unfiltered ledger. Across the six states both views of all five nodes covered 176 pages at 50 per page with 6080 row appearances. The ID, direction, exact amount, currency, memo and displayed amount were checked against the generated source. The independent incident-only control found three entries on the mixed node, zero on the single terminal and zero on the unknown account in every state.

The nine-cell native article opened once each state. Both registered 28-cell articles passed in every state, including the unassigned economic effect on 12.34 and no movement on 0.00. All 12 corresponding native context requests returned 422. Neither source created a relationship or a directional amount. An outstanding handle from the original service failed on the new process. History opened empty there. This is evidence for a narrow synthetic adapter and leaves native source accounting and business acceptance with their owners.

## Rival articles and visible rows

Run `python -B "$R/detail_lab.py" --wasm "$W" --all-tools` with the application’s synthetic event imports. Two tracked conflict observations each book 37.41 CNY. The graph and G6 model must carry the exact booked 74.82 and the existing range of 0.00 to 74.82. The separate native review is anchored on one 37.41 posting. It must retain both candidates and the anchor scope's 0.00 to 37.41 range. The additional untracked 38.42 rival does not enter the tracked graph. The harness checks all seven local review rows against declared transactions, balances, amounts, units and conflict states. It opens each of the three original records and compares the ordered column numbers, headers and values and the displayed article including member and physical positions.

The companion `terminal_lab.py --count 51 --faults --source-faults --originals` case kept 57 tracked observations. The 12 pages contained 120 appearances across the two modes. All four native and both direction-unknown articles matched. All 21 account faults, 11 invalid registrations and 29 changed replies were denied. Supersession, reopening and switching to another node discarded late account reads, with 9.4, 15.5 and 6.5 ms from release through settling. The six delayed original stages took 8.3 to 43.8 ms from release. These are functional interruption controls.

The rival run passed all three original articles and local rows. On three aggregate edges at 499, 500 and 501 and one 501-entry node it walked 84 pages with 4002 appearances in the two main views. All 501 relationship actions and captions were checked. The detached action did nothing, and the last relationship opened its expected row. The failure harness observed 44 denials including switched endpoints, missing targets, a foreign payer and a nested payee. It also rejected five stale completions. Interrupted removal and node confirmation recovered without a stale action. The log records 48 distinct fault and interruption cases. These checks do not exercise changing a non-representative observation inside an otherwise valid pair. That is measured separately.

## Per-event evidence and exact page order

Run the following against the disposable workbench and a V6 build. Each invocation gets its own synthetic case.

```bash
python -B "$R/page_order_lab.py" --wasm "$W"
for fan in '' '--fan'
do
  python -B "$R/source_lab.py" --wasm "$W" --events 5 --challenge --all-tools $fan
  python -B "$R/source_lab.py" --wasm "$W" --events 26 --challenge --history --align-menu --all-tools $fan
done
```

On the M60 reader, an altered event response could move a non-representative source ID from one confirmed pair to another and move a second ID back. The counts, global set and both representatives were unchanged. This was possible on different incident relationships and on a single aggregate edge. Changing the event reference, booked amount, currency, raw amount and memo independently also bypassed the old page checks. The five-event control accepted all 12 altered replies. M61 preserves the failures.

The research drawer now asks the native observation endpoint for **each proposed source ID** at the same canvas, analysis, resolution and membership, in batches of at most 50. The event's own projection is compared to the fact reference, amount and unit supplied by that endpoint. The representative's raw posting, balance and provenance are checked separately. Each observation's direction is compared to the indicated relationship or recorded single-side entry. Unresolved rows retain one source per listing. A confirmed event can own only one page. No new event calculation is performed. A pending page exposes no row actions. A valid retry is required after each denial. This has a cost, including a second observation request when a page contains 100 sources.

On the node only, the private observation list is sorted by exact positive decimal ID. The relationship list uses the smallest member ID, followed by any empty lists ordered by relationship key. The page names the order. This is a repeatable browsing order with no chronology or identity inference. The event response controls its own order. No graph, incidence array, G6 container or source row is sorted in place.

The wide test deliberately put two values indistinguishable as doubles in positions 50 and 51. The previous reader had all 108 IDs but different positions. After the correction these slots and the complete ordering passed before and after reload. All 54 directed relationships, including both directions with each of 27 peers, kept their graph, index and paint sequences while the test read the last page first and revisited earlier ones. The five-event controls rejected all six mutations in each view. All clean retries and checks against the generated sources passed.

The 26-event fan and aggregate edge needed two source batches per complete event page. All six changed responses in each run were denied and each valid retry passed. Holding the second batch exposed no partial page. A newer observation request displayed the final two rows. Both old reads were cancelled and their withheld responses discarded, with 37.5 and 6.4 ms from release through two frames for fan and edge respectively. A fresh event read passed. The complete source walk, original checks, paired removal, undo, redo and final undo also passed with unchanged camera and surviving coordinates.

## Repeating the history after the event checks

The complete `--count 498 --rebind --history mixed --articles` command above passed again after the stricter event checks and the change in node page order. The six states reproduced every value in the final-page table, including exactly 501 or 500 entries per mixed view. Both dimensions of the A→B→A test superseded completed reads. Release through two frames took 34.6 ms for the account page and 14.8 ms for the original on the canvas switch, and 32.1 and 22.5 ms on the case switch. All 176 pages, 6080 row appearances, six ordinary originals and twelve registered originals passed, including the cold process and profile restart. The twelve normal context checks still returned 422. The incident-only control continued to omit the terminal-only and two unknown entries in every state and returned only three on the mixed node. All five nodes and three directed relationships remained intact.

The separate `detail_lab.py --all-tools` repeat passed all three original rival articles, seven local review rows, 84 pages with 4002 appearances and 501 relationship actions. The harness observed 44 refusals and five stale completions. The distinction between complete evidence in the isolated reader and the product's existing context limitation remains.

## Event limits after source confirmation

Reran the previous event boundary and high fan-out cases with `--all-tools --history --align-menu` on the corrected reader. The aggregate runs at 499 and 500 covered 10 event pages and 20 observation pages each. Both 501 and 513 covered 11 and 21. The exact CNY and EUR results agreed with the two tables above. The 501-event review contained all 1002 source observations. At 513 the interface sent no aggregate request, while the drawer still covered all 1026 members. None of the four runs sent an incomplete review.

The separate 501-peer account walked all 11 event pages, 21 observation pages and 501 directed relationship actions with the same 1002-member coverage. All five removal sequences checked the paired IDs, subsequent undo, redo and final undo. The edge removals used pages 10, 10, 11 and 11 in increasing test size. The node case used the first page of the selected relationship. The five runs included twelve visible native original checks. They did not repeat the earlier individual-article endurance run. The explicit menu alignment leaves the earlier unaligned menu failure open.

## Repeated cancellation with the stricter reader

The single serial V6 `cancel_lab.py --rounds 20 --relations --retirement` run completed 100 superseded and five uninterrupted reads. This uses the corrected first-body barrier from [the earlier measurements](RESULTS.md#corrected-server-cancellation-observations). Every held response had two ASGI body events and one hold. Controls lasted 150.5–152.0 ms and stayed connected. The old requests all aborted and returned stale. All replacements matched the requested second or final page. No observed owner, root, list, rendered row, action or response object survived the closing and collection checks.

Values below are **p95 / worst** in ms across 20 interruptions per row. Signal and settlement are browser intervals from initiating replacement. Dispatch is from the controller command to ASGI disconnect. Ready includes replacement processing and two frames. The server held a completed query response. This does not measure stopping database work.

| View | Signal | Old settlement | Dispatch | Replacement ready |
|---|---:|---:|---:|---:|
| Edge events | 0.30 / 0.40 | 14.80 / 23.50 | 31.66 / 32.87 | 1102.20 / 1136.50 |
| Edge observations | 0.20 / 0.30 | 16.00 / 18.80 | 25.91 / 33.45 | 763.30 / 797.60 |
| Node events | 0.30 / 0.30 | 27.80 / 52.00 | 50.85 / 68.62 | 1829.30 / 2157.80 |
| Node observations | 0.20 / 0.50 | 21.70 / 25.50 | 46.14 / 49.71 | 788.70 / 998.40 |
| Node relationships | 0.40 / 0.40 | 32.90 / 44.50 | 59.38 / 67.22 | 1822.70 / 1927.10 |

Collected heap rose from 23641300 to 23784684 bytes. Listener counts changed from 885 to 877 and DOM nodes from 6709 to 6707. Browser, runner and simultaneous sampled peaks were 791.09, 387.89 and 1171.55 MiB respectively, across 1366 samples with a 227.2 ms maximum gap. This cancellation experiment used the separate 501-entry fixture.

## Terminal retry and binding controls

After correcting the harness's sort-message lookup, the 51-terminal fault command completed on the same declared input with the stricter reader. Its 57 tracked entries, 12 pages, 120 row appearances, four nine-cell native originals and both 28-cell unknown originals passed. The mixed account retained incoming CNY 6.76 and EUR 0.02 and outgoing CNY 10.09 and EUR 6.50. The normal context returned 422 twice. Twenty-one account faults, eleven invalid registrations and 29 changed replies were refused. The three delayed account reads settled in 9.0, 8.5 and 5.4 ms. Release through settling for the manifest, registration, original, journal, last observation and drawer A→B→A took 20.6, 21.8, 34.3, 22.6, 26.2 and 8.0 ms respectively.

The 72-account binding control retired reordered and switched reads, handled a 409 conflict, discarded a 200 write receipt after switching views and recovered one committed write after a lost receipt. Reopening showed 73 tracked entries. At 8000 the separate stream control requested a fresh NDJSON response. It held the first 39867 bytes, completed a replacement refresh, released the first chunk and observed cancellation 0.6 ms later. The first chunk took 1958.2 ms and retirement including the replacement took 1341.0 ms. No subsequent chunk was pulled through the observer, and both the replacement graph and its Rust epoch remained current.

## Membership changes after reading the original

`python -B "$R/original_window_lab.py" --wasm "$W"` put a barrier immediately after the real reader had verified the cells and before the adapter's final check. No payload or source bytes were changed. For each of the two unknown-direction records, one test removed the selected posting and another removed a different one-sided payment while leaving the requested posting present. All four conditional membership changes succeeded. All four old reads returned 409, each with only a detail message. In both cases where the requested entry remained tracked, a fresh registration for the reduced membership returned all 28 cells. Removing the requested entry prevented re-registration under the old scope. After a conditional restoration the consumed reads were still refused and fresh registrations produced the declared headers, positions and values.

A separate boundary control advanced only the isolated registration clock. A use at 89.999 seconds worked. A different registration at exactly 90 seconds was refused. With 65 pending registrations the first was evicted while the second and last still worked. After another 90 seconds a fresh registration succeeded and a prior pending one failed. These are synthetic consistency and lifecycle tests of the research adapter. The application's side-based context still has the recorded limitation.

## Exact review capacity and changing an unknown payment

```bash
python -B "$R/source_lab.py" --wasm "$W" --events 512 --all-tools --history --align-menu
python -B "$R/terminal_replay.py" --wasm "$W" --count 498 --authority --history unknown --articles
```

At 512 two-observation events the aggregate review admitted **exactly 1024** forward IDs. The 11 event pages and 21 observation pages agreed with the generated observation pairs and the totals of CNY 437.76 and EUR 875.52. The two visible original samples matched. Removing the pair on event page 11 and the subsequent undo, redo and final undo passed. The larger 513-event control still stops at the native review limit, without a partial request.

The second command removed the 12.34 posting with no known side, independent of the earlier removal of the outgoing one-sided 4.98 EUR posting. The real registration check used two canvases with equal membership and another case. Both unknown originals passed all 28 ordered cells. Ten altered uses per original returned 409, including a different registered file in the same case, the other case's file and a different row in the correct file. Each fresh use recovered the declared source. The previously recorded browser A→B→A checks were separate.

| State | Tracked | Mixed count | Unknown count | Edges | Incoming CNY / EUR | Outgoing CNY / EUR |
|---|---:|---:|---:|---:|---:|---:|
| Opening | 504 | 501 | 2 | 3 | 620.01 / 0.02 | 10.09 / 622.50 |
| Remove | 503 | 501 | 1 | 3 | 620.01 / 0.02 | 10.09 / 622.50 |
| Undo | 504 | 501 | 2 | 3 | 620.01 / 0.02 | 10.09 / 622.50 |
| Redo | 503 | 501 | 1 | 3 | 620.01 / 0.02 | 10.09 / 622.50 |
| Undo again | 504 | 501 | 2 | 3 | 620.01 / 0.02 | 10.09 / 622.50 |
| New process and browser | 504 | 501 | 2 | 3 | 620.01 / 0.02 | 10.09 / 622.50 |

The last two columns are the mixed node's exact subtotals. Both views of the mixed node reached page 11 throughout. Across all five accounts and six states there were 180 pages and 6080 row appearances. Six nine-cell native articles and ten 28-cell registered articles matched the originals. The 0.00 entry remained visible at all six states with no movement. The 12.34 entry remained unknown whenever present. Neither created a link. The ten corresponding native context replies remained 422. The original service's unconsumed read failed in the new process and the new profile's undo count was zero.
