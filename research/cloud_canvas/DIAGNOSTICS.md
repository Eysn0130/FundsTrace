# Follow-up diagnostics in the served workspace

Use the [reproduction instructions](README.md). Evidence here is from isolated Cloud Linux services with synthetic inputs. The original [baseline](MEASUREMENTS.md), [served matrix](SERVED.md) and [controlled replays](VALIDATION.md) remain separate. Do not pool these samples. “V3” refers to the release Wasm recorded at M5b, SHA-256 `b187f4b2efba8dadcf417673902cefe9ba78e1c02d50318366a6bb370b104678`. “V4” is the M9 release at commit `8b38ab5`.

## Reader and export integrity

On V3, `source_lab.py --events 501` imported a synthetic CSV pair of observations for each event. The real aggregate edge review reached all 1002 observations. Eleven event pages and 21 observation pages completed at 50 per page. Opening a source row on the first and last observation pages verified every original cell in CSV rows 51 and 1003 for the indicated observations. The fixture independently required 417.50 CNY and 840.01 EUR. No conversion or grouping was performed in the candidate.

The large `interaction_lab.py --n 8000 --offline --restore` run used the same V3 app and original export endpoints. All manual labels, bends, account coordinates, tracked facts and the exact saved matrix survived reopening in a fresh context. Both saved and restored cameras showed 38 texts, eight cut by the viewport boundary and none below 10 CSS px. The HTML file contained 8000 nodes and 8000 edges. The offline renderer, with network access disabled, matched the supplied facts and checked all node positions, pinned ratios and manual control points. At auto-fit (zoom 0.06675) **all 16000 labels were tiny**. A focused A4 hit tested successfully at 13 px. The workbook passed both sheets' row and column checks.

| Accounts | Download | Image size | Minimum text px | Below 10 px | Text overlaps | Text/body intersections | Hidden or clipped |
|---|---|---|---|---|---|---|---|
| 72 | PNG | 2218 × 1630 | 9.57 | 144 | 9 | 8 | 0 |
| 72 | PDF bitmap | 3327 × 2445 | 14.36 | 0 | 9 | 8 | 0 |
| 8000 | PNG | 2218 × 1630 | 1.17 | 16000 | 0 | 0 | 0 |
| 8000 | PDF bitmap | 3327 × 2445 | 1.76 | 16000 | 0 | 0 | 0 |

These are the production print scene's G6 text shapes at serialization. Intersections use bounding boxes. Zoom and font size give the nominal size in the raster, independent of a viewer's physical print size. All required IDs reached the real endpoints. The PNG and the bitmap extracted from the downloaded PDF preserved the submitted pixels. This check does not imply legibility. The print and original-source tests overlapped other functional tests and supply no isolated latency estimate.

## Guarded node refresh

The optional V4 `--reuse` experiment kept 142 of 144 node updates and refreshed two. The initial reversed 144-account replay matched all seven camera captures, including every inspected drawable at opening, addition and removal. At 7999, 7997 node updates were retained. Despite equal rendered pixels, item models, painter order and sampled crossing owners, the stricter surface comparison found **2798 different drawables on each edit**. For example, A999 retained y = 22.750000000001712 instead of 22.75. Two of four roaming views also differed in the visible-label list. This run fails exact geometry. The application corrects label positions against the transformed screen bounds. A correction left over from a different camera can survive a skipped native refresh. Keep this regression and compare the same coordinates without rounding.

A separate regression using the application's actual `appendGraphItems` function failed when a node moved without a changed data row. The candidate eagerly read the compact edge generator before the node pass marked the dependent route. `publication_test.mjs` checks callback order, route control points, row binding and dirty detection. A temporary correction using a lazy iterator passed this probe. Further served verification follows.

## Cost of changed-row detection

`index_cost.py --compare-rows --iterations 10` used two browser publications from the V3 candidate, the unedited graph and the same directed pair with an additional payment. All five strategies had to find exactly A0, A1 and A0 → A1 on every pass in alternating directions. These times exclude the index, scene, network and server. Entries give median / worst milliseconds. Nearest-rank p95 equals the worst in this sample.

| N | Equal object references | Original | Direct loop | Paired keys | Enumerated | JSON encoding |
|---|---|---|---|---|---|---|
| 7999 | 0 | 100.10 / 182.20 | 69.75 / 100.70 | 57.90 / 134.70 | 64.85 / 209.20 | 98.50 / 196.80 |
| 8000 | 7999 | 13.05 / 31.00 | 12.55 / 35.60 | 12.55 / 44.90 | 12.15 / 35.30 | 111.85 / 156.50 |

A direct loop with dense arrays had the lowest worst time in the plain JSON case. Paired keys had the lowest median at that size. The original comparison had the lowest worst time when the server sent references. These observations motivate a loop for plain JSON only. No numerical tolerances, abbreviated identities or probabilistic equality are used.

## Pinned Linux renderer, first repeated matrix

All 36 edits used the isolated V3 candidate or production baseline in Electron 44.7.2 with Chromium 152.0.7977.149. The app, live G6 4.8.19, viewport 1600 × 1000, manual grid, unit camera and checkbox path were the same for each arm. The executable ran with software rendering on a private Xvfb display. There was no desktop bridge, persistent profile or installed application. The active adapter was the M9 version, before the lazy iterator and plain JSON loop. The opening order was fixed. Subsequent negotiated responses kept their own order. The ordinary renderer and the patch each processed three additions and three removals per size. No edits were discarded. A build and native tests during the 8001 baseline opening could overlap the first edit. Preserve this run separately from the final comparisons.

Times in ms. GET starts at the graph request. Edit starts at the checkbox change. Both include history, pending work, viewport, two frames and a successful hit. Down95 is pointer-down dispatch delay. Index, Render and Frame95Median are medians of the per-edit measurements. Worst is the largest frame gap across the cell. Nearest-rank p95 in each three-edit cell is the maximum. PeakMiB is the largest sum of Electron-reported process working sets sampled at 100 ms, including shared pages and the verification after each edit.

| N | Arm | Edit | GET50 | GET95 | Edit50 | Down95 | Index50 | Render50 | Frame95Median | Worst | PeakMiB |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 7999 | base | + | 10965.6 | 12768 | 12426.2 | 85.9 | 21.2 | 6544.5 | 32.8 | 6729.8 | 1670.2 |
| 7999 | base | - | 12231 | 12839.9 | 12724.6 | 26.1 | 12.5 | 6410.2 | 29.1 | 7339.1 | 1670.2 |
| 7999 | rust | + | 8082.5 | 8735.5 | 9922.2 | 64.3 | 204.5 | 2534.7 | 34.2 | 3151.7 | 1641.6 |
| 7999 | rust | - | 9278.3 | 9723.1 | 9662.6 | 15.1 | 138.4 | 2847.1 | 27.7 | 3411.2 | 1641.6 |
| 8000 | base | + | 4836.4 | 7705.9 | 5928.5 | 173.6 | 22.3 | 476 | 30.2 | 1373.5 | 1125.2 |
| 8000 | base | - | 5501.4 | 6494.3 | 5990.4 | 22.1 | 24.8 | 333.9 | 26.2 | 526.6 | 1125.2 |
| 8000 | rust | + | 6215.2 | 6551.9 | 7553.6 | 44.4 | 71.6 | 406.9 | 29.2 | 859.4 | 1297.1 |
| 8000 | rust | - | 5121.1 | 5820.5 | 5553.7 | 43.8 | 31.2 | 381.3 | 30.8 | 583.3 | 1297.1 |
| 8001 | base | + | 5208.1 | 6103.8 | 6212 | 154.9 | 22.5 | 374 | 26 | 786.3 | 1382.3 |
| 8001 | base | - | 5828.9 | 8081.1 | 6259.8 | 22 | 23.7 | 420.3 | 24.4 | 953.2 | 1382.3 |
| 8001 | rust | + | 5671.6 | 7092.6 | 7328.2 | 164.9 | 26.3 | 454 | 31.2 | 912 | 1350.9 |
| 8001 | rust | - | 6119.1 | 6248 | 6701 | 65.1 | 66.8 | 455.7 | 35.4 | 1055.5 | 1350.9 |

| N | Pairs | Models | Camera | Bitmap | Clarity | Collisions | Tiny |
|---|---|---|---|---|---|---|---|
| 7999 | 6 | 6 | 6 | 3 | 6 | 0 | 0 |
| 8000 | 6 | 6 | 6 | 6 | 6 | 0 | 0 |
| 8001 | 6 | 6 | 6 | 6 | 6 | 0 | 0 |

Models, camera and measured clarity agreed in 18/18 comparisons. The ordinary-order bitmap test failed in 3/6 pairs at 7999. At that size the candidate had a lower rendering median and higher indexing median. At 8000 the candidate had a slower median addition and faster removal. At 8001 both candidate medians were slower. None of the worst frame gaps constitute smooth interaction. CPU and OS scheduling were uncontrolled.

## Repeated interaction on 8000 accounts

Two fresh Chromium processes ran sequentially, each with the complete served page, a manual layout and trusted browser input. The production arm used the unmodified app. The candidate used the M11 adapter, no optional small-scene refresh and the V3 Wasm. This trial exercised gestures after the add, undo, redo and remove warmup. The placement command was inactive. Each cycle used space-drag pan, selection and a node drag, with alternating direction. Every cycle required an actual camera change and a distinct new node position with selection retained. The final target was pickable. There was no concurrent benchmark or second test browser. Other ordinary development activity continued.

Triples show median / p95 / maximum in ms, with 1800 trusted events and 1800 paired two-frame samples per arm. Input measures event time to the capturing handler. Two frames measures through a nested animation-frame callback. Neither metric certifies physical display presentation.

| Arm | Frame samples | Frame gap | Input | Two frames | Peak RSS MiB |
|---|---|---|---|---|---|
| Base | 3144 | 20.7 / 91.4 / 510.5 | 9.3 / 94.3 / 547.4 | 60.5 / 196.2 / 705.7 | 1463.3 |
| Rust | 3160 | 21.5 / 95.0 / 508.7 | 9.6 / 93.0 / 487.0 | 63.3 / 204.9 / 548.2 | 1471.1 |

The production JS heap before and after 100 cycles, collected via CDP, was 117906260 and 115049692 bytes. The candidate used 118153872 and 116535440 bytes. The candidate index Wasm memory stayed at 2490368 bytes. This excludes the separate label planner. The two arms respectively held a constant 6701 and 6710 DOM nodes and 893 and 894 listeners at the two collected endpoints. Both histories went from 3 entries and 10626 bytes to 40 entries and 51702 bytes. Peak RSS is a 100 ms sample of the private Chromium descendants summed across processes. There is no evidence of lower interactive latency across these metrics or of improved peak RSS. The endpoint checks cannot rule out a slow leak.

## Matched movement and regional redraw

The 144-account V4 control ran one addition and removal per arm with `--served --motion --stable-wire --capture`. It used the M11 iterator and no optional refresh. The checked-in motion driver revisits the A0 node, then the A0 → A1 label, then moves outside the graph. The last stage is measured before the forced full redraw. Each arm received asynchronous trusted input during the edit. The two arms need not have processed the same number of pointer moves.

| Action | Live differing pixels | After leaving | After equal visits | Whole-canvas difference | Base changed on full draw | Candidate changed on full draw |
|---|---|---|---|---|---|---|
| Add | 258 | 258 | 0 | 0 | 189 | 189 |
| Remove | 0 | 0 | 0 | 0 | 185 | 185 |

Models differed in the first two states on both edits. After the prescribed visits they agreed, including the selected preset. Both arms' own regional paints differed from their whole-canvas repaints, despite equal measured paths, label bounds and hit owners. The application rewrites an edge's base style in response to hover. It is insufficient to sample only the currently hovered item. The comparator now keeps these stages separate and returns a failure even for a same-arm repaint difference. This is a failed control.

On the V5 72-account dense placement fixture, 13 moved labels left 40 texts, zero tiny labels, zero text or body overlaps, no missing items and 40/40 successful label-center picks. The single remaining sampled stroke intersection was A9 → A10 / A20 → A21, down from ten before the explicit action and two after V4. This result covers that camera only.

## Follow-up controls with V5

All runs in this section were functional checks with other isolated trials on the same machine. Exclude these from comparative timing claims.

- The optional exit paint was checked at 144 with stable wire order. Full models matched after equal visits. The unmodified regional bitmap differed from the candidate by 189 and 185 pixels. Forcing a clean draw changed exactly those counts on the unmodified arm, zero pixels on the candidate, and left both arms equal. The earlier live states still differed by 475 and 252 pixels. Preserve the strict failure. Three candidate draws cost 11.1 ms in aggregate with one draw as high as 5.4 ms. A deterministic test exercised 15 scheduling decisions including retired graphs, A→B→A, gesture exclusion, coalescing and page exit.
- In the 144-account reversed replay, shifting an unrelated endpoint by (51, −37) during publication, then reversing the movement on removal, passed all seven comparisons including every drawn item in the three edit states. The through-edge control at 144 put both endpoints of A143 → A0 outside the viewport. Twelve of twelve unobscured path samples returned that exact item. A trusted click on its label followed by Enter opened observation 144.
- The optional HTML reader was tested on a real download, in an offline Chromium context. All 144 accounts and relationships occupied three pages at a minimum 14 px. The pinned curve, very large EUR amount, unknown amount with lower and upper bounds and every observation ID survived. At 1600 × 1000 and 640 × 780 a node and two edges could each be focused at 14 px. Closing restored the exact matrix. The ordinary renderer and stored facts were rechecked after navigation. Both a 409 and retirement during body handling prevented download. A separate case preserved IDs 9007199254740992, 9007199254740993 and 9223372036854775807 and rejected the adjacent nonmember in exact lookup.
- The browser protocol reported a zero-byte body for an attachment, so comparing to it initially failed. A test-only ASGI wrapper captured the server's actual 1936878 bytes. The ordinary downloaded file matched those bytes. Removing only the fixed reader script recovered exactly the original bytes from the enhanced file. A second test incorrectly expected a stale error dialog. The application retires it and refreshes the screen. The corrected check required a new publication, a fresh comparison with the graph endpoint and zero unexpected downloads.
- With a held response body, two replacements per drawer and mode produced eight aborted fetches and eight server disconnects. Each of the four combinations reached both the 50-row middle page and one-row final page. No delayed page published. On the eight-edit 72-account history run, the final two requested garbage collections left zero retired graph and index references accessible. The heap grew by 1234200 bytes including history growth. There were no transfer frames at this size.

The initial V4 8000-account sweep across 15 cameras and edit states checked 189 node centers and 228 paths. There were 417 visible text instances, 54 intersecting viewport boundaries and none below 10 px. All 189 body centers and 384 eligible text centers were successfully picked. No omitted, invisible or misindexed target was detected. This first sweep had no path with both endpoints outside. Use the separate through-edge test for that case.

## Visible path and text controls after M14

The 8000-account closing relationship crosses the viewport while both endpoint bodies are entirely outside it. In both production and V5, 10 interior samples at equal path fractions were on the actual canvas stroke according to the browser's Path2D test. Four resolved to the edge, four to account circles and two to account labels. All competing shapes were visible, their canvas bounds included the sample and their native local hit tests were positive. The two results agreed on every coordinate and owner. Preserve those account targets. Clicking an exposed stretch selected the edge. Escape cleared it. Clicking its label then pressing Enter returned the sole expected observation, ID 8000. The 144-account DPR 2 camera had 12/12 edge hits with no competitor. Coverage beyond these samples remains unverified.

The optional `--ink` diagnostic instruments fillText during a synchronous whole redraw. For each line it saves the pixel backdrop immediately before the fill, including the renderer's own glyph outline, and the foreground just afterward. A temporary canvas draws a mask with the same font, origin, subpixel transform, baseline and alignment. Sample positions have at least 192/255 glyph coverage. "Shared" counts repeated visits to these positions. "Altered" counts samples whose immediate and final luminance differ by more than 0.05. "Weak" counts final contrast below 4.5 against the immediate backdrop, compositing the bitmap over the resolved CSS background. "Minimum" is the lowest line median. The test also measures differences against the live bitmap, then removes the observer and requires zero changes in a new whole repaint. No additional timing evidence is inferred.

| 72-account camera | Stage | Samples | Weak | Shared | Altered | Minimum | Live pixels changed by repaint |
|---|---|---:|---:|---:|---:|---:|---:|
| Dark DPR 1, original regional draw | placed | 4221 | 0 | 0 | 0 | 11.644 | 195 |
| Dark DPR 1, guarded draw | before | 4268 | 19 | 1 | 49 | 10.855 | 0 |
| Dark DPR 1, guarded draw | placed | 4221 | 0 | 0 | 0 | 11.644 | 0 |
| Dark DPR 1, guarded draw | undo | 4268 | 15 | 1 | 46 | 10.855 | 0 |
| Dark DPR 1, guarded draw | redo | 4221 | 0 | 0 | 0 | 11.644 | 0 |
| Light DPR 2, before the travel guard | before | 23235 | 988 | 15 | 258 | 18.423 | 0 |
| Light DPR 2, before the travel guard | placed | 23364 | 752 | 0 | 0 | 18.423 | 0 |
| Light DPR 2, before the travel guard | undo | 23235 | 982 | 15 | 254 | 11.522 | 128 |
| Light DPR 2, before the travel guard | redo | 23364 | 752 | 0 | 0 | 18.423 | 128 |

All four stages retained the same sorted line content, with 80 sampled fills and two marginal draws without core samples at the right edge. The dark pre-guard travel comparison differed at 42 pixels in the last two columns. The guard observes completed travel through the existing membership subscription, checks case, canvas, generations, revision and live publication before requesting one app-owned full paint. Geometry commands remain subject to the existing history controller. The 72-account result still has one unresolved sampled crossing. Overlapping routes, CSS overlays, antialiasing, fragmented shapes and the observed differences in overlapping samples after history replay limit interpretation. These measurements do not establish accessibility compliance or legibility at every scale.

## Matched view and restoration follow-up

The V5 adapter passed reversed projection with a simultaneous move of A199 at 7999 (with optional refresh) and 8000. The three complete surfaces and all seven viewport comparisons per size matched, including crossing owners and local incident order. At 7999 the first edit refreshed 2800 nodes including 2797 displaced anchors, then the inverse refreshed three. The final 8000 offline and export checks confirmed 16000 tiny overview texts. Every PNG and PDF label was present with no content mismatch, but their minimum heights were only 1.17 and 1.76 output pixels respectively. A fresh context recovered the exact camera and all 8000 node coordinates with identical facts. Eight texts touched the boundary. The optional navigator independently checked all 16000 entries on 320 pages. The separate wide-integer case passed all three individual offline ID queries and an adjacent negative lookup after a streamed opening.

At 8000, the dense production and candidate arms each had 143 differing pixels on repaint before placement. After placement the candidate had zero differences with the whole repaint. The same was true after undo and redo, and on the repeated light DPR 2 run at 72. At 8000, ink samples below the contrast threshold fell from 20 of 4259 to 0 of 4231, with no shared core samples after the move. The seven geometric line intersections remain. The production reference has no placement command.

An independent 8000-account motion capture used --served --reuse --motion --settle-hover --stable-wire --capture --rounds 1. Live bitmaps differed by 151 pixels on addition and 166 on removal, including differences near A0 and A1. The neutral camera retained both differences. After identical visits each pair differed by 99 pixels. The production repaint changed 99 pixels and the candidate repaint changed none on either edit. The two clean repaints agreed exactly. Paths, labels, bodies, model fields, camera, crossing owners and order matched. The in-flight visits differed. Keep the strict live failure. These functional tests ran alongside other checks.

The 72-account offline print companion produced 11 A4 pages with 144 entries and 19320 in-page text objects. The original fixed wordmark measured 9 pt in the first trial. The adjusted print stylesheet raised it to 10 pt. The smallest measured text was then 9.9975 pt, and record text 10.5 pt. The initial PDF checker expected margin text at the end of extraction. Chromium serializes it first. After accounting for this and the original wordmark, all ordered entries and their direction, synthetic IDs, currencies, values, unknowns and bounds agreed. Checked original graph and print preview closure without a physical printer. A larger print run is pending. Normal PNG and PDF output remain unchanged.
