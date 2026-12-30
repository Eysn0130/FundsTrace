# Opening a drawer and paging in the same synthetic case

See [the repeated boundary measurements](BOUNDARY.md) for the complete serial profiles after the reader changes.

Use the build and isolated environment in [the workbench instructions](README.md). Run one size at a time and keep all output under the temporary directory.

```bash
RUN="$(mktemp -d)" || exit 1
for n in 7999 8000 8001
do
  python -B "$R/ledger_perf_lab.py" --wasm "$W" --n "$n" --size 501 --rounds 10 --blocks 2 --all-pages --route-timing > "$RUN/page-$n"
done
python -B "$R/ledger_report.py" "$RUN/page-7999" "$RUN/page-8000" "$RUN/page-8001" --strict
```

Both arms use G6 4.8.19, the application’s live reads, the same exact-ID decoder and the corrected pager. The control uses the original graph, full JS index and renderer. The candidate enables the combined research workbench. The original production edge drawer’s 500-row limit is a separate failure. Measuring it as though it had completed a 501-row walk would give a misleading comparison.

For each size the same loopback backend serves every profile. Each fresh browser runs alone. The native control runs first in the first block and second in the next. These are warm repeated interactions within each profile. Before collecting input timings both arms remove and restore the same tracked payment through the editor. They use the same manual positions. The camera focuses on the requested item before timing begins. Every cycle uses a trusted click on the real G6 pick, then Enter on the focused graph container, the original inspect command. The tester requires the selection and correct live page, followed by two more animation frames. A page action uses the visible controls. Open time starts at Enter. Pick through open includes the intervening test-driver work. The two values must not be added.

The five-account terminal fixture includes one-sided payments and the two unknown-direction source records. Imported statements add an aggregate edge and a fan with one peer per payment. A disjoint synthetic ring and four links bring both accounts and relationships to the selected size. Each of the mixed account, aggregate edge and fan has 501 observations. With `--all-pages` every round walks all observation, event and fan relationship pages, checks each ID against the generator, and opens both actual unknown originals including the ordered cells and physical rows. Each 501-entry round covers 79 page views with 3511 row appearances. There are 91 trusted input samples and four combined intervals. The shorter protocol, used without this flag, has a complete first round and then repeats only opening, the first next-page gesture where available, both originals and closing. The report validates each requested action sequence, even when the two arms have identical omissions.

The report uses nearest-rank p95. Queue is first trusted input to the capture listener. Gap is the largest observed animation-frame interval during an action. Event Timing covers only delivered interaction entries above the browser reporting threshold. Missing entries stay missing. The independent RSS sampler observes the runner with its server and the browser process group. Process sums can double-count shared pages and miss short peaks. Peaks include setup and verification. Collected heap and listener changes use the first and last snapshots in each profile. The latest protocol also samples retained memory after the first full walk in a repeated run. It reports separate peaks over the periods from first camera focus through final close, including in-round checks and the first-use collection. The independent sampler computes both windows from one series, including gaps at the two inner boundaries.

Compare the complete graph and live models, canonical page contents and natural sequences, visible captions, screen positions, center owners, paint order, camera and bitmap. In the dense fan several paths can share a pixel. Report visible label collisions, overlap with controls and missed center picks. Passing membership checks does not establish visual parity or a performance improvement.

## First pilot and failure control

The initial run used `--n 80 --size 51 --rounds 1 --blocks 1`. It exercised 80 nodes and 80 relationships, 181 tracked observations, four selections, four openings, both unknown originals and 32 sample records per arm including combined times. All pages passed the independent ID and field checks. The graphs, model rows, four bitmaps, visible text, positions, center owners and camera matched. Each profile reported one clipped label at the aggregate edge camera and one overlap with a control in the fan. Both reported 13 px minimum text and no incorrect center owner in these views.

The strict report exited 1 with **nine differences**. The server and G6 orders changed at all four cameras. The fan pages differed as a group. Further comparison found equal complete contents in all three fan views. The relationship and observation sequences differed. Event order matched. The first implementation takes the incident sequence directly from the graph, so the same next-page gesture could show different source IDs. This remains a failed comparison. The physical scene must retain application draw order, including nondeterministic changes. The next test concerns only the separate drawer order.

| Control | Mixed open ms | Aggregate open ms | Fan open ms | Unknown open ms | Worst frame gap ms | Combined sampled peak MiB |
|---|---:|---:|---:|---:|---:|---:|
| Full JS with pager | 3891.5 | 1411.6 | 3604.3 | 4763.1 | 189.9 | 1221.17 |
| Rust with pager | 3922.6 | 1239.2 | 3101.8 | 5292.4 | 143.9 | 1237.39 |

Each opening is a **single observation**. The pilot does not support a p95 or speed claim. The peak sampler had gaps up to 249.3 and 263.9 ms respectively. Both profiles ended with 13 more listeners than before the first drawer. Collected heap rose 1.88 and 1.83 MiB respectively. Longer runs are needed to distinguish initial setup costs from persistent growth.

## Protocol after the correctness changes

Use the command at the top of this file. The M58 failure above used the previous reader. The new comparison includes [per-event checks and stable node paging](INTERACTION.md#per-event-evidence-and-exact-page-order) in both arms. Both check the complete G6 model data against the live index, incident sequences against the publication, expected positions and all declared amounts. The harness checks graph transfer separately at opening and after each payment change. The corrected boundary protocol is described below. No order normalization is applied to the server or paint sequence in the primary runs. The separate `--stable-wire` option is only for diagnosis.

For network context, a resource observer counts completed same-origin fetches initiated within each trusted input interval. The longest such request, time through last observed response byte and remaining interval through two frames are separate metrics. Local loopback request time includes queueing, service, serialization and transfer. Concurrent requests can overlap. A missing entry remains missing. The numbers do not isolate database time. Raw URLs, row data, registered handles and source bytes are excluded from the aggregate tables.

Read `page` as a next-page action in the opening mode, events for the edge and observations for each account. `observationsPage`, `eventsPage` and `relationsPage` include the initial switch into that view and every subsequent page. `article` spans a trusted button press through displaying the verified original, separately from closing it. Pick plus open is a combined wall interval. Its gap and Event Timing columns use the larger of the two individually observed actions and exclude the driver gap between them. The measured camera starts at the source node for the edge. Any clipping or occlusion there is still reported.

## Repeated pilot with 51 entries

`--n 80 --size 51 --rounds 2 --blocks 1 --all-pages` completed for both arms. Per arm there were 32 page views, 722 row appearances and four original openings. Both final rows and complete first pages were included. Every source ID was checked against the generated set and fields. The node lists were also checked against the declared order. Across the eight matched views both arms agreed on page contents **and sequence**. The complete graph and model data matched. All 66 sampled centers in each arm hit their intended owners and every measured caption matched its model at 13 px. The selected targets were fully in view. Both rounds retained a clipped caption at the edge camera and a fan overlap with a control.

The strict report exited 1 with **18 differences**. All eight natural wire orders and all eight paint orders differed. Two bitmaps differed, both fan views. The other six images matched. The longest frame gaps were 179.9 and 233.6 ms for the full JS and Rust arms. Combined sampled peaks were 1207.28 and 1239.47 MiB, including verification, and 1171.64 and 1195.38 MiB during the rounds. Both profiles had 13 additional listeners after one walk, then no further listener, document or DOM node growth at the second collection. Collected heap rose a further 0.30 and 0.31 MiB between walks. Two rounds cannot establish a steady state or speedup.

## Full 501-entry pilot

One round of `--n 600 --size 501 --rounds 1 --blocks 1 --all-pages` verified 1601 tracked observations, 600 relationships, 600 accounts, 79 pages and two unknown originals per arm. All checked transaction fields, declared node list orders, cross-arm sequences, camera matrices, complete graph and model checks passed. Both cases used JSON. Ordinary graph order was retained.

| View | Full JS open | Rust open | Full JS next median / worst | Rust next median / worst | Full JS walk | Rust walk |
|---|---:|---:|---:|---:|---:|---:|
| Mixed | 11268.5 | 16601.9 | 756.2 / 1075.7 | 676.4 / 1123.8 | 41209.3 | 40527.9 |
| Edge | 1651.6 | 1196.7 | 1518.4 / 1891.8 | 1227.0 / 1419.6 | 29511.2 | 26082.7 |
| Fan | 5234.4 | 4334.6 | 875.8 / 1042.1 | 797.7 / 1172.6 | 51880.7 | 41703.7 |
| Unknown | 6186.6 | 7986.9 | — | — | 17784.1 | 19147.9 |

Times are ms. Each walk runs from the trusted pick through closing, including intervening checks on every page. Next gives the ten transitions in the first mode. Each opener and walk was measured once. The largest frame gaps were 170.9 and 269.2 ms. Peak combined RSS was 1342.97 and 1366.79 MiB over the whole profiles and 1262.29 and 1310.66 MiB over the active rounds. Whole-profile sampling gaps reached 321.9 and 267.3 ms. A single round provides no reliable latency tail for opening.

Strict comparison again exited 1. All four natural wire and paint orders differed. The fan bitmap changed, giving **nine differences**. At this fan camera 18 of 36 visible captions crossed the viewport boundary. Two of 23 sampled centers had a browser control above them even though every G6 center pick had the expected owner. The edge and unknown cameras each had another clipped label. All four selected targets were in view and the minimum measured text size was 13 px. Both arms had these same clarity counts.

## Ordered controls and the first 8000-account failure

Repeat both pilots with `--stable-wire --strict`. At 80 accounts, both rounds and all eight paired views passed. At 600, all four paired views passed. In both runs the page sequences, complete graph and model checks, camera, wire and paint orders, caption positions, center owners and all bitmaps agreed. The ordered control changes the order of a fresh native projection before transfer. It does not replace the natural comparisons. Equal order did not clear the clipped captions or the two centers covered by controls at the 501-peer fan. At 600 accounts the largest observed frame gaps were 286.7 and 337.6 ms for full JS and Rust respectively.

The first `--n 8000 --size 501 --rounds 1 --blocks 1 --all-pages --stable-wire --strict` attempt failed before collecting a single timed input. The graph had a frame and the harness incorrectly required at least two NDJSON reads. [The graph route](../../app/main.py) streams a large opening when negotiated and there is no frame base. A request with an accepted base receives JSON with row references. The original assertion did not log the actual stream count. It only established fewer than two. Neither an 8000 timing nor a product failure can be inferred from that attempt.

The correction observes response type and presence of a requested base at opening, removal and restoration. Weak sets of prior backing objects count actual node and edge reuse. The observer is removed before timing, and neither frame tokens nor object data enter these counts. This fixture expects ordinary JSON and no backing frame below 8000. At 8000 and above it expects one initial stream followed by two accepted JSON frame reads with actual reuse. The [transfer service](../../app/graph_transfer.py) can decline the separate partial projection optimization on a case with a source ledger. Reused row references do not establish partial server computation.

## Isolating the drawer reads

Add `--route-timing` to both arms of a run. The temporary ASGI wrapper emits a Server Timing duration from application entry through response headers. It leaves the response status and body alone. Metrics use fixed categories. They contain no request targets, source locators or handles. The observer records the category, duration, start, response start, response end and encoded body byte count. It retains the separate all-fetch totals used above. A response must start its request and finish its body inside the input window to count, with one millisecond of tolerance for the start timestamp. Main account and profile reads may finish outside that window. All operator intervals still include the full observed wait.

The reporter checks the request counts against the fixture separately from the row checks. Each observation or counterpart page requires one observation read. Each event page requires the event lookup and one confirmation batch because this particular fixture has one observation per event. Opening the mixed node adds all 11 exact-account pages at 501, and opening the two unknown records adds one. Opening each original requires a manifest, registration, original, journal and final observation read. Native main account and profile requests are included if complete. Other traffic is counted separately. Missing required reads fail the check.

In the action table Server95 and Client95 are p95 across actions of the longest foreground service and request times in each action. LastByte95 is relative to trusted input. Remaining95 measures from that last response through the usable frame. The route table instead uses individual requests. Headers95 includes client queueing and service. Body95 uses response end minus response start. Times on parallel requests and independently sampled percentiles must not be added. These measures are specific to this loopback setup.

```bash
python -B "$R/test_response_clock.py"
python -B "$R/test_ledger_report.py"
```

## Independent comparison of saved profiles

The report reconstructs the cross-arm difference list from the complete recorded fields. It checks both coverage and multiplicity, including the original pilot's coarser page mismatch field. Omitting a single changed pixel digest or sequence, adding a duplicate, removing one side of the comparison or assigning a pair to the wrong block now fails validation. It also compares each later complete walk to the first in its arm, including across browser profiles. The runner's `--strict` option still checks paired arms. In the report `--strict` now additionally fails on differences across repeated walks.

The five saved pilot logs reproduced every reported cross-arm difference. The within-arm checks found an additional result. At 80 accounts the second natural walk differed from the first in six fields per arm. Both changed the mixed bitmap, mixed and edge model style or geometry digests for edges, and mixed, edge and fan paint order. The ordered control changed the same six and also the paint order at the unknown camera, seven per arm. The ordered 80 run still passed every cross-arm check but the expanded strict report exited 1. The ordered 600 comparison had only a single walk and still exited 0.

The native drawer close handler in [app.js](../../static/app.js) retains selection. Selecting a relationship or account can change stacking within a G6 layer. The old logs lack the selection and hover details at these cameras. The new probe records them by fixture role before the trusted click. A second comparison checks walk three and later against walk two in the same browser. The probe does not clear selection or change the camera sequence to align the results.

## Selection on return and ordered boundary measurements

The three-walk `--n 80 --size 51 --rounds 3 --blocks 1 --all-pages --stable-wire --strict --route-timing` control passed all 12 cross-arm view comparisons. Each arm completed 126 identified drawer requests. The observer separately counted 28 and 32 other requests in the full JS and Rust arms. Both started with no selection. The second and third walks reached the mixed view with the previous walk's unknown account selected. Each walk reached the edge, fan and unknown views with the mixed account, edge and fan selected respectively. No account hover was recorded there.

The report's expanded strict check exited 1. Comparing the first walk to either later walk gave nine differences per arm each time, the seven from the earlier ordered trial and two new observations of the retained selection. Walks two and three agreed on every recorded field in each arm. This distinguishes a different initial state from drift within the repeated sequence. It does not explain every style or stacking change or remove the earlier failures.

Run the same flags with `--n 7999` or `--n 8000`, changing size to 501 and rounds to one. All eight cross-arm view comparisons passed, including bitmap, captions, camera, membership, contents and sequences. The two strict reports exited 0. Each profile made 141 drawer requests with a total encoded body size of 7411419 bytes in the active windows. The four profiles had 41, 38, 36 and 39 other requests in table order. At 7999 all three graph replies were plain JSON. At 8000 each arm opened one NDJSON stream and made two base-referencing JSON reads. Both edits reused 7999 node rows and all 8000 relationship rows. This confirms the corrected boundary check.

Openings are **single timings in ms**. Later pages include the 75 post-opening page actions across all modes, shown as median / p95 / worst. Active and full are peaks of simultaneous runner and browser RSS in MiB. Gap is the worst observed action frame in ms.

| Accounts | Arm | Mixed | Edge | Fan | Unknown | Later pages | Gap | Active | Full |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 7999 | Full JS | 21021.6 | 1509.9 | 3686.7 | 7170.1 | 1067.2 / 2323.6 / 3609.3 | 510.0 | 1670.51 | 2479.06 |
| 7999 | Rust | 18221.5 | 1502.5 | 4423.3 | 6167.9 | 1075.2 / 1864.5 / 1985.6 | 408.5 | 1753.09 | 2328.27 |
| 8000 | Full JS | 11388.5 | 1500.9 | 3250.8 | 5305.2 | 862.9 / 1785.1 / 2107.7 | 149.1 | 1584.90 | 1747.25 |
| 8000 | Rust | 11590.1 | 1754.4 | 4776.3 | 6337.8 | 1207.8 / 1960.8 / 2119.1 | 305.7 | 1609.32 | 1835.63 |

The last drawer response on the mixed opening arrived at 20965.1, 18125.8, 11327.1 and 11536.8 ms from input. All four waits included the full account walk. Each profile had 13 more listeners after the initial walk. RSS gaps reached 524.0, 648.5, 261.3 and 282.2 ms. The fan camera still clipped 18 of 36 captions with two centers obstructed, plus one clipped caption each at the edge and unknown cameras. All measured text reached 13 px and every sampled G6 center had the intended owner. The matched, fixed-order controls do not establish a natural-order performance improvement.

## Reaching a caption at a clipped or obstructed location

```bash
python -B "$R/ledger_access_lab.py" --wasm "$W" --n 80 --size 51 --rounds 2 --articles --capture
python -B "$R/ledger_access_lab.py" --wasm "$W" --n 600 --size 501 --rounds 5 --articles --capture
```

These visits used the four original unit-zoom cameras on the same type of mixed graph. Capture writes only to a fresh temporary directory. First the independent probe enumerated G6 text boxes, compared actual text and ownership and tested for clipping and overlapping DOM controls. It checked the list against every visible G6 caption at each camera. The separate control placement attempt required unchanged pixels, camera, model geometry, visible items, text and G6 center picks. The original positions were restored before attempting access. The chooser used real click or Enter and opened the declared account or directed edge. It checked the complete observation list and the smallest and largest ID's native original articles where requested. An expected single observation needed one such article. The before and after checks verified the publication, index, rendered models, camera, history count and manual geometry.

At 80 accounts all 21 visible caption appearances were available through the list. The edge camera clipped one label and the legend touched another at the fan. The two affected targets opened 52 entries between them and the three selected originals agreed with the generated statements. At 600 the four cameras showed 8, 3, 36 and 7 captions. There was one clipped caption each at the edge and unknown cameras. The fan clipped 18 captions and had **two additional covered centers**. A browser control could intercept the click even though G6 reported the intended item.

The 22 affected entries reached all 1022 expected observation appearances and the 24 selected native articles. The chooser's list measured at least 15 px and 7.34:1 contrast. The 20 affected fan entries took 2546.1 / 3155.5 / 3160.1 ms from trusted chooser selection through their observation rows, as median / nearest-rank p95 / worst. This includes driver time and the change to observation mode. Each original opened afterward. Neither fan provided a safe placement for the live controls using the in-graph planner. The earlier legend overlap and both blocked centers remained. Separate access by list leaves the simultaneous readability and direct-pointer failures open.

## Moving the existing controls into the browser header

This extra workbench option was kept off for all matched page profiles. It follows the pinned Modern Web Guidance 1.0.2 on moving live elements without losing state, toolbar targets, layout and complex interactions. It uses feature-detected `moveBefore` on the existing controls. The target Chromium 152 supports that operation. The experiment requires a visible browser caption with enough space in the standard layout. The installed shell has no equivalent spare space reserved here.

The first version moved only the legend and navigation panel. On the 80-account fan it cleared the one overlap. The 600-account test **failed**. The browser still intercepted one label center. A second diagnostic run found the native query width separator 0.54 CSS px into the graph at the target. The move had cleared both measured text box overlaps with the legend and navigation panel, leaving this separate hit failure.

The revised toggle moves the same keyboard and pointer separator with the other controls. It checks header bounds and unchanged positions of the other header items, plot and focus. It restores original parents and sibling order on return. Narrow or hidden headers, expanding the minimap, a changed scene or binding and history edits retire the placement. Restoration waits for an active divider drag. No table scrollbar or handle hit areas have to be trimmed.

```bash
python -B "$R/ledger_access_lab.py" --wasm "$W" --n 80 --size 51 --rounds 3 --header-controls --capture
python -B "$R/ledger_access_lab.py" --wasm "$W" --n 600 --size 501 --rounds 20 --header-controls --articles --capture
```

| Accounts | Moves | Text overlaps before → after | Blocked centers before → after | Input through two frames, median / p95 / worst ms | Queue p95 ms | Worst frame gap ms |
| --- | --- | --- | --- | --- | --- | --- |
| 80 | 3 | 1 → 0 | 0 → 0 | 38.0 / 57.4 / 57.4 | 22.7 | 24.6 |
| 600 | 20 | 2 → 0 | 2 → 0 | 46.5 / 85.2 / 87.5 | 35.5 | 53.0 |

Both trials alternated Enter and pointer activation and reversed every move. They kept the camera, G6 checks, pixels, label text, focus and exact control identities. The moved legend measured 14 px and the smallest navigation or resize target measured 26 px. Each formerly blocked center at 600 accepted a direct click on the unchanged drawing. Enter opened exactly the requested relationship. Both single observations and all nine cells of each original matched. Resizing by 20 px using the arrow keys, cancelling a 32 px drag, zooming and returning to 100%, expanding the minimap, narrowing the window, hiding the caption and a remove/add sequence passed. The 18 clipped labels and the 501 converging strokes are still present. The user still needs other cameras or the chooser to inspect these. These trials do not establish coverage at other positions or in the desktop shell.

## Complete visits and overlapping requests

```bash
python -B "$R/test_ledger_paths.py"
python -B "$R/ledger_paths.py" "$RUN/page-7999" "$RUN/page-8000" "$RUN/page-8001" --strict
```

This extra report reuses the strict profile reader. It requires natural order, the two reversed blocks of ten walks per arm, the 501-entry input and every page with request categories. `--pilot` also admits smaller and ordered complete route-timed runs. It checks visits, ID counts, page coverage, service counts, original article reads and frame thresholds. The four pick-through-open summaries in each walk never count as additional inputs or frames.

Pair by block, view and walk number. The difference is Rust minus full JS. Earlier counts strictly negative differences. Each block column uses the median of its own differences. The pick+close interval covers the entire visit from the first trusted pointer input to the settled close, including every page, the two articles on the unknown account, and driver and checking time between inputs. The camera was already positioned. Individual inputs use the previously defined browser windows. Later collects all post-opening page actions including mode switches. Interior and last include only next-page actions. At 501 each last page has one entry.

Covered is the length of the union of the completed foreground request intervals within one trusted input window. Account and MainOrProfile use subsets of those same intervals. Outside is the time in that window outside the union. AfterLast includes only time after the final foreground response. These measurements include client scheduling and overlap. They cannot isolate server CPU, database work, rendering or screen scanout. All reported p95 values are calculated separately. Do not add or subtract percentiles.

The single ordered controls have the following **individual** mixed openings. Both sides issued 14 completed foreground requests and received 772251 encoded body bytes in the opening window, including the 11 exact-account pages. The mixed visit includes 22 page views. Times are in ms.

| Accounts | Arm | Pick through close | Open | Covered | Exact account | Main or profile | Outside | After last |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7999 | Full JS | 55407.3 | 21021.6 | 20801.0 | 16444.4 | 3684.0 | 220.6 | 56.5 |
| 7999 | Rust | 47582.7 | 18221.5 | 17923.7 | 13986.5 | 3248.8 | 297.8 | 95.7 |
| 8000 | Full JS | 38433.8 | 11388.5 | 11183.6 | 7734.1 | 2698.1 | 204.9 | 61.4 |
| 8000 | Rust | 35206.0 | 11590.1 | 11369.5 | 8121.9 | 2594.9 | 220.6 | 53.3 |

Both ordered controls passed strict comparison with `--pilot`. Without that flag the single ordered block at 8000 was rejected. The three-walk ordered pilot at 80 reproduced 18 differences in each arm against the first walk, zero when comparing the last walk against the second, and zero between arms. Strict comparison still exited 1. These results reuse the earlier sessions and do not increase sample sizes.

## Natural 7999 first block

The first completed block of the long run used the M70 browser code without the header experiment. Before the reversed block, the profile checks confirmed the three plain JSON graph replies, 9000 tracked observations and identical opening and closing inventories in each arm. For each arm the ten walks contained 910 trusted inputs, 790 page views, 35110 row appearances, 20 original articles and 1410 foreground requests with 74114190 encoded body bytes. The three larger natural runs use 50 for both the pre-opening checks and the visible page size.

| Arm | Mixed open p95 | Edge open p95 | Fan open p95 | Unknown open p95 | Later page p95 | Original p95 | Worst gap | Active combined MiB | Full combined MiB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Full JS | 14488.3 | 1892.7 | 4996.1 | 6070.0 | 1793.6 | 4718.5 | 348.5 | 1835.93 | 2457.83 |
| Rust | 15961.6 | 1937.0 | 5527.1 | 6922.2 | 1795.2 | 4352.8 | 364.1 | 1995.10 | 2318.03 |

Times are in ms. The ten-sample opening p95 values are maxima. The full-profile sampler gaps reached 355.1 and 584.5 ms respectively. Retained heap changed by +991160 and +1084684 bytes after the first walk. Document, node and listener counts stayed fixed between first use and the end.

The independent comparison reproduced **127 paired differences**. All 40 camera pairs changed wire and draw order. All ten fan images differed. The sorted edge model digest also differed in all ten unknown views and in the mixed, edge and fan views on walks two through ten. The 37 digest differences do not identify a specific style or coordinate. None of the page memberships, sequences, labels, camera matrices, measured picks or original article fields differed between arms. In both profiles walks three through ten matched walk two. These first ten walks are part of the twenty-walk series. They must not be counted again.

## Separating projected order from renderer choice

```bash
python -B "$R/test_replay.py"
python -B "$R/test_focus_order.py"
for n in 1000 1001
do
  python -B "$R/focus_order_lab.py" --wasm "$W" --n "$n" --size 501 --strict > "$RUN/focus-$n"
done
for n in 7999 8000
do
  python -B "$R/focus_order_lab.py" --wasm "$W" --n "$n" --size 501 --strict --all-pages > "$RUN/focus-$n"
done
```

Run these individually when the shell stops on a strict difference. The workbench always recomputes the projection. The first JS visit records the order A of nodes and directed relationships on opening, withdrawal and restoration. The first Rust visit records B at those same three points. Two more fresh browsers cross the choices by replaying B on JS and A on Rust. The replay keeps its own facts and compares the whole recomputed projection with the order donor, sorting only the tracked ID list for that equality check. Server row order is the only intervention.

The observer checks each camera immediately before the next pick, then the fan again after selection and drawer close. It compares model fields, shape attributes, label boxes, manual positions, ordered groups, camera, visibility, center picks and pixel differences. The colors include the alpha channel. InCurrent counts changed relationship keys among the current symmetric difference of focused edges. OutsideSeen counts changed keys outside the union of all those differences observed so far. Intermediate focus changes can go unobserved. Prefix checks whether the active fan links form a prefix of incidence order. The normal dense direction policy begins above 1000 relationships and reserves up to 80, also accounting for local directions.

The same trusted visit checks still validate identity, direction, exact amounts, currencies, original cells and page sequence. The additional observer compares the entire published row objects and rendered table body for each checked page, and verifies transaction times against both the generated input and the visible table. The shorter runs check the initial mode and up to two pages per visit. The longer ones request all modes and pages. Both use two walks by default. The probe retains no images or raw rows on disk. These extra operations exclude this test from the latency and memory profiles. Equal-order discrepancies fail even without `--strict`. Strict mode also fails on different natural orders.

### First natural block at 8000

The first ten walks on each arm completed the same 35110 row appearances and 20 unknown originals as the 7999 profiles. Each opening used one streamed graph reply. Both membership changes reused 7999 node and 8000 relationship rows in each arm. The mixed Enter p95 reached 18794.7 ms for full JS and 18446.3 ms for Rust. Later pages had p95 values of 2194.2 and 2685.8 ms. Observed active combined peaks were 1774.78 and 1806.59 MiB. These are part of the two-block series.

All 40 camera pairs differed on both sorted model digests as well as on projection and draw order. All ten fan images differed. Those 170 fields account for the complete list. The extra replay now also checks whether differing items coincide with the first G6 item or a change in passive state at the initial and observed cameras. The compact scene creates a native item before using its factory for subsequent eligible items. The observer compares item identity across order changes without forcing promotion. Coincidence alone cannot establish the cause.

### Separate drawing-order control

```bash
python -B "$R/focus_order_lab.py" --wasm "$W" --n 8000 --size 501 --paint-order --strict
```

This separate run uses the four real projection and renderer combinations and the same withdrawal and restoration. It visits the fan before and after a trusted selection. It does no page walk and supplies no interaction latency. The test stores each untouched live frame in memory before invoking the renderer again. It observes the temporary group traversal inside the application's viewport helper. This sequence can differ from the persistent scene order because a reading window can bring local directions to the front.

For each camera the first JS run supplies the reference traversal by item identity. The test requires identical membership. G6 draws the same items repeatedly on the original canvas with its full draw routine. The passes use native order, reference edges alone, reference nodes alone, both reference orders, reversed native edges and native order again. No input occurs during the interventions. The original arrays must be restored by identity and sequence. Models, measured shapes, label and camera checks, centered picks, passive state and selection must be intact on return. The two native full draws must agree. A live discrepancy stays a separate failure even when both full draws match. The experiment has no effect on the timed runs or on the other order test.

## Caption access at the transfer boundary

```bash
for n in 7999 8000
do
  python -B "$R/ledger_access_lab.py" --wasm "$W" --n "$n" --size 501 --rounds 20 --articles
done
```

Both runs used the combined V6 candidate after removing and adding one payment. They alternated Enter and pointer activation of the chooser. Each size verified 54 caption appearances in four cameras, 22 affected targets, 1022 observation appearances at 50 per page and 24 original articles. The before and after publication, index, model, camera, membership and manual geometry checks agreed. G6 returned the expected tested centers, but two were blocked by browser controls on each fan. The original control-placement attempt found no safe space in either case. The chooser gave separate access with 15 px text and at least 7.33:1 contrast. All canvas failures remain.

**Picking an affected caption in the chooser.** View names identify cameras. For example, the clipped target under “unknown” had 501 observations. Its timing does not measure the two unknown-direction records. The clipped target at the edge camera also had 501. Each of the 20 affected fan entries had one. Pick to rows starts at trusted chooser selection and ends after the first observation page plus two frames, including driver time and the switch from events where applicable. Later pages and underlying articles were verified separately. Times are median / nearest-rank p95 / worst in ms. Singletons are individual observations.

| N | View | Visible | Clipped | Overlays | Blocked | Wrong G6 owner | Visits | Pick to rows ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7999 | mixed | 8 | 0 | 0 | 0 | 0 | 0 | — |
| 7999 | edge | 3 | 1 | 0 | 0 | 0 | 1 | 3072.5 / 3072.5 / 3072.5 |
| 7999 | fan | 36 | 18 | 2 | 2 | 0 | 20 | 3386.0 / 4638.1 / 5042.5 |
| 7999 | unknown | 7 | 1 | 0 | 0 | 0 | 1 | 28282.9 / 28282.9 / 28282.9 |
| 8000 | mixed | 8 | 0 | 0 | 0 | 0 | 0 | — |
| 8000 | edge | 3 | 1 | 0 | 0 | 0 | 1 | 5697.3 / 5697.3 / 5697.3 |
| 8000 | fan | 36 | 18 | 2 | 2 | 0 | 20 | 3542.9 / 4862.6 / 5139.2 |
| 8000 | unknown | 7 | 1 | 0 | 0 | 0 | 1 | 15838.6 / 15838.6 / 15838.6 |

**Opening the chooser.** These are separate 20-open samples per camera, ending one frame after the list is observed ready. The queue and frame gaps are measured within this input. Gap p95 is across the largest gaps per opening. The isolated sampler covers the chooser series through list and close checks. Peak MiB gives sampled browser / runner / combined RSS, each at its own maximum. Max interval is the worst gap between memory samples in ms. Shorter peaks can be missed. These samples exclude the separate source visits above. [The full page profiles](BOUNDARY.md) measure memory on a separate direct graph path.

| N | View | Opens | List ready ms | Queue p95 | Gap p95 | Max gap | Peak MiB | Samples | Max interval |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7999 | mixed | 20 | 87.3 / 132.4 / 136.5 | 57.1 | 71.6 | 81.3 | 1730.8 / 472.9 / 2181.41 | 59 | 223.5 |
| 7999 | edge | 20 | 89.4 / 128.3 / 132.3 | 35.5 | 74.4 | 77.3 | 1804.75 / 445.46 / 2242.43 | 61 | 220.2 |
| 7999 | fan | 20 | 97.7 / 146.9 / 516.6 | 30.9 | 107.8 | 425.7 | 1230.36 / 438.17 / 1665.71 | 63 | 366.5 |
| 7999 | unknown | 20 | 71.4 / 86.4 / 108.8 | 26.4 | 62.2 | 75.2 | 1236.83 / 470.63 / 1707.41 | 49 | 227.2 |
| 8000 | mixed | 20 | 95.9 / 161.8 / 174.2 | 37.5 | 110.6 | 143.4 | 1226.78 / 431.26 / 1640.51 | 75 | 412 |
| 8000 | edge | 20 | 99.7 / 221.2 / 233.6 | 36.5 | 132.1 | 156.1 | 1214.84 / 410.77 / 1625.32 | 67 | 254.8 |
| 8000 | fan | 20 | 108.7 / 163.8 / 193.6 | 42.7 | 90.3 | 90.7 | 1106.14 / 427.24 / 1528.37 | 74 | 386.4 |
| 8000 | unknown | 20 | 87.3 / 176.4 / 180.5 | 57.9 | 83.2 | 135 | 1123.53 / 485.14 / 1608.5 | 64 | 243.6 |

### First header results at 7999 and 8000

The same commands with `--header-controls` both exited 1 in the verification of an active move. The browser reported `rendering or geometry changed` before either series could report its total. Neither run reached direct pointer or original-article verification with the controls moved. This check includes pixels, model digests, camera, visible text, bounds, picks, order and legend text. It does not establish which field changed. The earlier 600-account result does not extend to these two runs.

### Header input without moving the controls

```bash
python -B "$R/test_header_check.py"
python -B "$R/ledger_access_lab.py" --wasm "$W" --n 600 --size 501 --rounds 2 --header-controls --header-input-only
for n in 7999 8000
do
  python -B "$R/ledger_access_lab.py" --wasm "$W" --n "$n" --size 501 --rounds 4 --header-controls --header-input-only
  python -B "$R/ledger_access_lab.py" --wasm "$W" --n "$n" --size 501 --rounds 20 --header-controls --articles
done
```

After the original failures the observer reported the changed fields and a second observation two frames later. In a separate browser the control accepted trusted Enter and pointer activation but stopped the click before the action could move any elements. This test checks focus, original DOM structure, controls, geometry, complete graph checks and images. It deliberately has zero visits and no article or timing claim. Both activations at 600 and all four activations at each large size left the checked state unchanged.

At 7999 the repeat with movement ran before the control. At 8000 it ran after. Both repeats exited 1 on the first Enter activation. The only differing field was `scene.bitmap`. All model, camera, order, text, bounds, legend and sampled G6 pick digests agreed. The additional geometry and publication check passed. Two frames later the image remained different from the initial one, with no additional changes. These profiles use different natural orders.

### Testing movement on one projection

```bash
python -B "$R/ledger_access_lab.py" --wasm "$W" --n 600 --size 501 --header-controls --header-cycle
```

This separate experiment alternates suppressed and real inputs in one camera. For each of Enter and click, it checks a suppressed input at home, a move, a suppressed input while moved and a return. It checks actual exposure of the two initially blocked targets and the DOM state. It counts canvas calls and compares all nine live images with both the initial and preceding image. Only after the final return does it compare the saved images to repeated raw and viewport draws. The command retains a failure if any signature changes, even for just one input. This test is untimed.

The command at 600 and repeats at 7999, 8000 and 8001 exercised all eight trusted inputs per size. Every real move cleared the two overlays and exposed both blocked centers. Every return restored both obstructions. All four suppressed inputs per size kept the previous pixels. The suppressed steps recorded no calls to the monitored draw, paint, clear or resize methods. Raw and viewport references agreed on these centered cameras.

At each large size **the first real move changed only the bitmap**. It stayed changed for the remaining six inputs, including the two returns. No measured control action called the full draw or changed the canvas size. The display at 600 stayed unchanged across all inputs but still differed from its own full draw by 19 pixels. The strict exit here concerns within-sequence changes. Distances to the controlled redraws are separate evidence. This sequence checks whether direct input is exposed, without visiting articles or changing membership during the sequence.

The three call-count columns follow the four unsuppressed actions in order, Enter to move and return, then pointer to move and return. Paint and scheduled draw counts agreed. The remaining differences are pixels. One isolated browser per size cannot estimate recurrence or attribute the change to a specific invalidation path.

| N | Paint calls | Regional draws | Rectangle clears | First move Δ | Initial vs full | Final vs full | Exit |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 600 | 1 / 1 / 1 / 1 | 1 / 1 / 1 / 1 | 0 / 0 / 0 / 0 | 0 | 19 | 19 | 0 |
| 7999 | 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 | 1 / 0 / 0 / 0 | 5526 | 19 | 5545 | 1 |
| 8000 | 2 / 2 / 2 / 2 | 2 / 2 / 1 / 2 | 1 / 1 / 1 / 1 | 6336 | 19 | 6355 | 1 |
| 8001 | 2 / 2 / 2 / 2 | 2 / 2 / 2 / 1 | 1 / 1 / 1 / 1 | 5750 | 19 | 5769 | 1 |
