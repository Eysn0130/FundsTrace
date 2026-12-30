# Cloud canvas research candidate

This is an isolated experiment against baseline `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3`. See [results and limitations](RESULTS.md), [matched edits](MATRIX.md), [browser interaction checks](INTERACTION.md) and [the checkpoint](PROGRESS.md) for scope and evidence. Use only synthetic data in a disposable Cloud workspace. No production build step, deployment or migration is involved.

## Build and open

Use Python 3.11, Node 22.22.1, an installed Chromium executable and Rust with the `wasm32-unknown-unknown` target. Tested tool versions are recorded in the checkpoint. From the checkout root in Bash, choose an isolated temporary directory. Keep all tool caches, profiles, logs and compiled artifacts outside the repository.

```bash
export RUN="$(mktemp -d)"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD"
export CARGO_TARGET_DIR="$RUN/target" MPLCONFIGDIR="$RUN/mpl"
export PIP_CACHE_DIR="$RUN/pip"
export R=research/cloud_canvas
python3.11 -m venv "$RUN/venv"
source "$RUN/venv/bin/activate"
python -m pip install -r requirements.txt playwright psutil httpx pytest pillow
cargo build --manifest-path "$R/Cargo.toml" --locked --release --target wasm32-unknown-unknown
export W="$CARGO_TARGET_DIR/wasm32-unknown-unknown/release/canvas_delta.wasm"
python -B "$R/workbench.py" --wasm "$W" --n 8000
```

Open the printed loopback URL in an isolated browser on that same Cloud machine. The badge indicates readiness. Use 流水全览 to check and uncheck the latest synthetic payment. Select a node or relationship and press Enter for details. 按笔查看 uses event rows, 来源观察 uses the frozen observation IDs, and 回查 opens the existing review. On an account, 关联流向 lists all incident directed relationships on the frozen canvas in 50-row pages. It keeps the case-wide TOP20 separate. The list preserves the exact account keys, direction, G6 label and number of observations. 查看流向 opens the existing relationship drawer, including when many curves share one hit target. A relationship outside the active filtered view has no substituted action. In the view label options, 避让重叠金额 requests a reversible placement edit. Press Ctrl+C to end the temporary service. Use `--smoke` to run the automated entry point instead. The app is unmodified on disk. The lab URL adds script tags to a response in memory.

Use `--reader` to make an extra checkbox available after selecting HTML in the export dialog. Checking it adds a self-contained reader to that download. The original server response passes through byte-for-byte when the option is off. The offline 逐条阅读 panel lists 50 accounts or directed relationships per page, searches labels and exact observation IDs (prefix the ID with `#`), and focuses the original G6 item. 查看导出字段 exposes the supplied fields. Closing the panel restores the camera unless a resize has fitted a new viewport. The panel cannot supply ledger rows absent from the file. The standard HTML, PNG, PDF and Excel commands remain available.

The additional 分区看图 button moves the original G6 camera through the same drawing in overlapping windows. It starts with a window containing a complete label. The page number follows the physical row and column order. All regions stay reachable, including windows containing only part of a long relationship. Use the arrow keys in the navigation bar, a page number and Enter, or the previous and next controls. 本区文字 opens a separate keyboard-accessible list of all captions that touch the exposed part of that region, including partially visible text. It identifies each item from the original graph. Coincident labels may resolve to a single G6 hit. Their list entries remain separate. Escape closes the list, then Escape again leaves the regions and restores the prior view. Manual camera interaction or resizing hands control back to the application.

From the offline panel, choose 打印清单 to preview the exported accounts and directed relationships as selectable text. The report follows export order. N and E numbers are references within the same file. The report keeps each endpoint label, supplied transaction amount, funding amount and range by currency and supplied flow IDs. It copies the original scope note. For more than 250 records it opens the first numbered section. Choose 全部 for the whole file. A search never limits this report. Select 打印 / 保存 PDF only after verifying the selected range and page count. Returning to the graph cancels unfinished work. This is an additional print view of the supplied graph, separate from the original HTML canvas and ordinary bitmap exports.

Use `--settle-hover` to request one guarded whole-canvas paint after leaving an item. This addresses differences between the regional bitmap and the same camera's full repaint. This option preserves history and gesture locks. These presentation options operate alongside the Rust index.

Use `--captions` for the live 视区标注 list on the View tab. Open it on a settled drawing with the detail drawer closed. It lists the current account and relationship text in top-to-bottom order at 50 per page. 边界处 identifies text crossing a canvas boundary. Search by endpoint, account or caption. Press 查看详情 to open the existing drawer for that specific item. This also works when several labels occupy the same point. Escape closes the list. A change of view, camera or publication retires the selection. Original positions, camera and hit order stay intact.

Add `--all-tools` to enable the combined candidate used for the measurements. This enables the retained refresh, hover completion paint, precise snapshot with automatic curve checks, live caption list and optional HTML reader. Curve placement stays an explicit edit. The extra reader still requires choosing it in the export dialog.

```bash
python -B "$R/workbench.py" --wasm "$W" --n 72 --all-tools --smoke
python -B "$R/caption_lab.py" --wasm "$W" --n 8000 --rounds 20 --faults --capture
python -B "$R/caption_lab.py" --wasm "$W" --n 8000 --rounds 20 --faults --compact --light --capture
python -B "$R/ui_lab.py" --wasm "$W" --all-tools --capture
python -B "$R/interaction_lab.py" --wasm "$W" --n 72 --all-tools --cycles 3 --exports --offline --restore
python -B "$R/reader_lab.py" --wasm "$W" --n 72 --all-tools --placed --appendix --capture --all-zones
python -B "$R/curve_lab.py" --wasm "$W" --n 8000 --retire --require-change --require-clear --faults --iterations 2 --fractional --cold
python -B "$R/test_frame.py"
```

The served matrix and the pinned Linux renderer also support `--all-tools`. For example, use `matrix.py --wasm "$W" --served --all-tools --sizes 144 --rounds 1 --stable-wire`. These options leave the base arm in the application. When using `--scene-control`, both the full-index reference and the Rust arm use the requested scene options. `--all-zones` sweeps the regional grid at both widths even on the largest graph. This can take much longer than `--zones`, which samples the narrow endpoints at large sizes.

### Optional browser header

Add `--header-controls` on the workbench with `--all-tools`. In standard view with the sidebar open and minimap collapsed, use 画布工具置顶 to move the legend, zoom controls and query width separator into the browser header. Use it again to return them. A narrow or hidden browser header cannot host the controls. This is a separate trial outside the measured combination. See [direct pointer checks](PAGING.md#moving-the-existing-controls-into-the-browser-header).

### Optional curve and control checks

The explicit 避让重叠金额 edit uses boxes measured on live G6 items and a Rust search over alternative ratios along the same paths. The planner includes the visible legend and minimap. A valid G6 pick can still be behind a DOM control. After the edit, the workbench can move the existing legend into measured free space and enlarge its half-size key to 12 px when it fits. The collapsed and inactive minimap controls may also move along a screen edge. The camera, account coordinates, label contents and manual routes stay fixed. The temporary control placement retires when its view changes. During navigation the clicked buttons keep their positions until the interaction ends. If a safe position cannot be verified, the workbench leaves the control in its original location.

Add `--curves` to `workbench.py` for an additional step in that edit. It checks eligible automatic curves of newly placed labels with the application's routing and quality scripts. It can change up to six automatic quadratic controls if the real G6 result strictly reduces line-to-label collisions without new collision keys. Active input, incomplete geometry or an obsolete result can cancel the refinement. The independently checked label edit can still succeed. One undo restores the previous pose. Full unfiltered snapshots in this mode retain the exact G6 coordinates where the original collector rounded them to two decimals. See [the browser evidence](INTERACTION.md).

```bash
node "$R/legend_test.mjs"
node "$R/snapshot_test.mjs"
python -B "$R/coverage_lab.py" --wasm "$W" --n 8000 --dense --placements 40 --ink --capture --require-clear
python -B "$R/coverage_lab.py" --wasm "$W" --n 8000 --dense --ink --light --dpr 2 --require-clear --capture
python -B "$R/curve_lab.py" --wasm "$W" --n 8000 --iterations 20 --require-change --require-clear --capture --cold
python -B "$R/curve_lab.py" --wasm "$W" --n 72 --iterations 20 --fractional --cold --require-clear --capture
python -B "$R/curve_lab.py" --wasm "$W" --n 8000 --require-change --require-clear --faults --iterations 2 --fractional --cold
```

The dense check with `--require-clear` independently examines measured text, bodies, path interiors and DOM control hits. It checks undo, redo, camera retirement and navigation. The curve check adds a fresh cold clone with `--cold`. Worker timings replay one captured numerical input in alternating order with the same search inline. The browser tests also compare actual live routes, text and independently witnessed obstacles. The switch does not assert general readability or the absence of all path contacts.

## Reproduce

Run these from the same shell. Pass `--browser /path/to/chromium` where needed. Use one measurement process at a time.

```bash
cargo test --manifest-path "$R/Cargo.toml" --locked
cargo clippy --manifest-path "$R/Cargo.toml" --all-targets -- -D warnings
node "$R/adapter_test.mjs" "$W"
node "$R/publication_test.mjs" "$W"
node "$R/publication_guard_test.mjs" "$W"
node "$R/camera_test.mjs"
node "$R/hover_test.mjs"
node "$R/placement_repaint_test.mjs"
node "$R/geometry_test.mjs" "$W"
python -B "$R/matrix.py" --wasm "$W" --rounds 5 --served
# Use the printed temporary directory for the summary.
python -B "$R/summarize.py" "$MATRIX_DIR"
python -B "$R/probe_check.py"
python -B "$R/churn_lab.py" --wasm "$W" --n 8000 --steady
python -B "$R/churn_lab.py" --wasm "$W" --n 8000
python -B "$R/detail_lab.py" --wasm "$W"
python -B "$R/detail_lab.py" --wasm "$W" --all-tools
python -B "$R/page_order_lab.py" --wasm "$W"
python -B "$R/source_lab.py" --wasm "$W" --events 26 --challenge --history --align-menu --all-tools
python -B "$R/source_lab.py" --wasm "$W" --events 26 --challenge --history --align-menu --all-tools --fan
python -B "$R/test_ledger_report.py"
python -B "$R/terminal_lab.py" --wasm "$W" --originals --source-faults
python -B "$R/terminal_authority.py" --wasm "$W"
python -B "$R/terminal_replay.py" --wasm "$W" --rebind --history mixed unknown --articles
python -B "$R/terminal_replay.py" --wasm "$W" --count 498 --rebind --history mixed --articles
python -B "$R/terminal_lab.py" --wasm "$W" --count 498 --originals --source-faults --faults
python -B "$R/test_cancel_body.py"
python -B "$R/cancel_lab.py" --wasm "$W" --rounds 10
python -B "$R/cancel_lab.py" --wasm "$W" --rounds 20 --relations --retirement
python -B "$R/reader_lab.py" --wasm "$W" --capture --appendix
python -B "$R/reader_lab.py" --wasm "$W" --n 72 --zones --capture
python -B "$R/reader_lab.py" --wasm "$W" --n 72 --zones --placed --capture
python -B "$R/reader_lab.py" --wasm "$W" --n 8000 --zones --capture
python -B "$R/precision_lab.py" --wasm "$W" --reader
python -B "$R/source_lab.py" --wasm "$W"
python -B "$R/source_lab.py" --wasm "$W" --fan
python -B "$R/source_lab.py" --wasm "$W" --events 501 --all-originals
python -B "$R/source_lab.py" --wasm "$W" --events 513
python -B "$R/source_lab.py" --wasm "$W" --events 5 --history --visit-originals
python -B "$R/source_lab.py" --wasm "$W" --events 5 --fan --history --visit-originals --align-menu
python -B "$R/source_lab.py" --wasm "$W" --events 51 --history
python -B "$R/source_lab.py" --wasm "$W" --events 501 --history
python -B "$R/test_source_routes.py"
for events in 499 500 501 513; do
  python -B "$R/source_lab.py" --wasm "$W" --events "$events" --history --align-menu --all-tools
done
python -B "$R/source_lab.py" --wasm "$W" --events 501 --fan --history --align-menu --all-tools
python -B "$R/precision_lab.py" --wasm "$W"
python -B "$R/precision_lab.py" --n 8000 --wasm "$W"
python -B "$R/topology.py" --wasm "$W"
python -B "$R/interaction_lab.py" --wasm "$W"
python -B "$R/interaction_lab.py" --wasm "$W" --n 8000 --cycles 100
python -B "$R/lifetime_lab.py" --wasm "$W" --n 8000 --cycles 5 --strict
python -B "$R/interaction_lab.py" --wasm "$W" --n 8000 --offline --restore
python -B "$R/binding_lab.py" --wasm "$W" --n 72
python -B "$R/binding_lab.py" --wasm "$W" --n 8000 --stream
python -B "$R/ui_lab.py" --wasm "$W" --capture
python -B "$R/ui_lab.py" --wasm "$W" --hub 8000
python -B "$R/topology.py" --wasm "$W" --n 7999
python -B "$R/topology.py" --wasm "$W" --n 8002 --extended
```

For same-input controls, isolated phase measurement and pointer motion use the following commands. See [validation data](VALIDATION.md) for the scope and failure history. The unsorted replay records and reapplies the baseline projection order. The reverse replay sorts the addition in the opposite order. These runs are outside the measurement matrix.

```bash
for count in 144 7999 8000 8001; do
  python -B "$R/replay_lab.py" --wasm "$W" --n "$count" --reverse
done
python -B "$R/replay_lab.py" --wasm "$W" --n 7999
python -B "$R/replay_lab.py" --wasm "$W" --n 7999 --reverse --dpr 2
for count in 7999 8000 8001 8002; do
  python -B "$R/index_cost.py" --wasm "$W" --n "$count" --iterations 24
done
python -B "$R/index_cost.py" --wasm "$W" --n 7999 --compare-rows --iterations 10
python -B "$R/matrix.py" --wasm "$W" --served --motion --sizes 7999 8000 8001 --rounds 3
python -B "$R/summarize.py" "$MOTION_DIR" --sizes 7999 8000 8001 --rounds 3
python -B "$R/runtime_matrix.py" --electron "$ELECTRON" --wasm "$W" --rounds 3
```

The motion driver sends one trusted pointer move at a time, up to 60 per second. Events received by the pane and by the canvas are counted separately. A long main-thread task can reduce the number of dispatched inputs. Check worst delivery gap and worst host wait alongside the per-edit input percentiles. The live pointer endpoint may differ by arm. An additional untimed neutral comparison moves it outside the graph in both arms. Use the temporary directories printed by the driver in place of `MATRIX_DIR` and `MOTION_DIR`. The Electron driver records stdout and stderr separately there and supports `--report DIR` for a second reading. No browser or service needs a persistent profile.

For focused diagnostics, run the two arms with identical inputs and separate output prefixes. Use a fresh temporary directory for each comparison.

```bash
python -B "$R/lab.py" --n 7999 --ordered --grid --capture "$RUN/reference"
python -B "$R/lab.py" --n 7999 --ordered --grid --capture "$RUN/candidate" --wasm "$W" --served
python -B "$R/visual_diff.py" "$RUN/reference" "$RUN/candidate"
```

The capture also repeats the live draw after a forced full repaint. Add `--stable-wire` to both capture commands to order all server projections for the separate crossing and painter order control. Leave this off for timings. The comparator returns a failure on any pixel, modeled property, measured label or sampled hit discrepancy. Keep that evidence. For the separate Electron check, supply an official checksum-verified Linux Electron 44.7.2 executable to `runtime.py --electron "$ELECTRON" --wasm "$W"`. This runs a disposable BrowserWindow on a private Xvfb display (requires xvfb-run and xauth) with only the loopback app and no desktop integration.

## Retained refresh and detailed diagnostics

For repeated served pairs, add `--blocks 4 --rounds 5` to matrix.py. This opens fresh processes and reverses the starting arm for each successive block per size. Pass the printed root to summarize.py with the same sizes and rounds per block. It reads the temporary workload manifest, rejects incomplete blocks and compares all matched rows in run order. The per-block differences are medians of Rust minus the reference for each paired GET-to-usable interval.

Use `python -B "$R/parity.py" "$MATRIX" --strict` with the directory printed by a completed current served matrix. Every result column lists the one-based edits that differed within a block. Odd numbers add the payment and even numbers remove it. The second table pairs adjacent blocks of the same arm. Strict mode exits 1 on a model, camera, G6 order, clarity, caption, placement, hit or bitmap failure. It counts an incorrect label or missed owner even if both arms share the error. Wire order alone is reported separately because row order can change before drawing. Older reports with only aggregate counts cannot establish frame identity. Use `summarize.py` to read those.

In Chromium runs the RSS observer samples the isolated Chromium process tree and this Python runner (including its loopback service and database) in one sweep. The observer runs in a separate child of the benchmark so a long server call holding the interpreter lock cannot directly block it. It signals readiness after the first sweep, waits 100 ms between sweeps and samples once more on pipe closure. The observer itself is excluded. Run `probe_check.py` to check sampling while the test runner holds its interpreter lock and verify shutdown after a deliberate exception. The report gives separate maxima and the largest same-sweep sum, with actual sample count and worst gap including window boundaries. Shared pages may be counted more than once, short peaks can be missed and the Playwright Node bridge is excluded. The JS heap is sampled at the end of each timed edit. IndexWasm is the index instance's linear memory capacity, excluding the separate placement instance. These values overlap and must not be added. The Electron measurement uses the runtime's own process metrics.

For new runs, the interval table pools animation callback gaps clipped to the graph-fetch window, including the final hit-test interval. Their sum must equal the query time. TimeInOver50% is the fraction of query time inside gaps longer than 50 ms. In moving-pointer runs the target table additionally pools each trusted move's dispatch delay and time until a second subsequent frame callback. It separates canvas, surrounding pane and other targets. Those counts differ between arms because the driver waits for each move to return. The per-edit summaries and worst stalls are retained alongside the pooled values.

In the current harness an additional check records projected node and relationship order and actual G6 group order. It takes place after the live bitmap and outside each timing window. Text compares the identity and content of every visible in-camera caption. Positions compares measured rectangles and font sizes without rounding. Hits compares the actual owners at in-bounds centres of labels and node bodies. WrongText and WrongOwner count discrepancies from the owning model and intended item. DiffSameOrder and DiffChangedOrder split live bitmap failures by G6 order. This diagnoses association. It cannot establish what caused the pixels to differ.

With two or more complete blocks, SameArm compares the same implementation at the same size and edit position in disjoint adjacent block pairs. This tests repeatability when the order of the arms reverses. If the number of blocks is odd, the final unpaired block is used only in the main comparisons. The refresh table separates partial work and compact scenes. Anchor counts measure the nodes that required realignment.

For a separate control, add `--scene-control` to the served matrix. Its `full` arm builds the original graph-view index and scans it for changed endpoints and relationships in JavaScript. It uses the same retained renderer, input, exact ID handling and guards as the Wasm arm. The optional label planner loads in both, but the ordinary edit never invokes it. The `full` record must show a complete index rebuild, zero index Wasm bytes, the proper dirty set and the same number of scene patches. The default comparison still uses the original application. Run `node "$R/adapter_test.mjs" "$W" --full-control` for the separate JavaScript control checks.

The workbench's optional `--reuse` flag applies only to supported, noncompact, unchanged topology. The original renderer still owns uncertain, selected, filtered or modal transitions. It performs a complete viewport rebuild and paint. Inspect `canvasDelta.reuse` after each edit for the actual decision, invalidations and the number of accounts delegated to G6. See [diagnostic evidence and limitations](DIAGNOSTICS.md). Keep activation separate from the production baseline.

```bash
python -B "$R/coverage_lab.py" --wasm "$W" --n 72 --dense
python -B "$R/coverage_lab.py" --wasm "$W" --n 8000 --dense --capture
python -B "$R/coverage_lab.py" --wasm "$W" --n 8000 --dense --placements 40
python -B "$R/coverage_lab.py" --wasm "$W" --n 72 --dense --ink --light --dpr 2
python -B "$R/coverage_lab.py" --wasm "$W" --n 8000 --through-only
python -B "$R/coverage_lab.py" --wasm "$W" --n 8000 --through-only --base
python -B "$R/coverage_lab.py" --wasm "$W" --n 7999 --reuse
python -B "$R/test_replay.py"
python -B "$R/replay_lab.py" --wasm "$W" --n 144 --checkbox --reuse --rounds 3 --surface --roam --hits audit
python -B "$R/replay_lab.py" --wasm "$W" --n 7999 --checkbox --reuse --rounds 5 --surface --roam --hits distinct
python -B "$R/replay_lab.py" --wasm "$W" --n 7999 --reverse --surface --roam --reuse
python -B "$R/replay_lab.py" --wasm "$W" --n 8000 --reverse --move --surface --roam
python -B "$R/replay_lab.py" --wasm "$W" --n 144 --reverse --move --surface --roam --reuse --fan 30 --hits audit
python -B "$R/replay_lab.py" --wasm "$W" --n 8000 --reverse --move --surface --roam --fan 500 --hits distinct
python -B "$R/matrix.py" --wasm "$W" --served --reuse --rounds 5
python -B "$R/runtime_matrix.py" --electron "$ELECTRON" --wasm "$W" --reuse --rounds 3
```

Use `--fan 500` in the replay to add 500 outgoing relationships on 500 existing accounts. The served replay invokes the editor membership API. The timing matrix clicks the actual table checkbox. The `ui_lab.py --hub 8000` test uses this same fixture after both edits to open the hub, traverse all 502 links and navigate to an edge with an offscreen caption. It checks the complete data of copied G6 rows and tries conflicting row models before enabling a genuine action.

During a synchronous crossing audit, `--hits distinct` reuses a G6 hit only for exactly identical numerical canvas coordinates. `--hits audit` calls G6 at every pair and verifies stability for repeated locations. Both compare complete ordered records. Their output shows a digest instead of potentially hundreds of thousands of entries. This observer runs outside latency tests.

For a dense camera, `--placements 40` compares the Rust plan with a full JavaScript search on 40 snapshots using identical measured boxes, route segments, candidate positions and edit order. It checks all choices, times them separately from geometry collection and samples 999 positions on remaining constrained routes with the other labels fixed.

In `replay_lab.py`, `--checkbox` uses the matrix's actual table, grid and readiness checks. By default replay uses the application's direct membership command and a scene with manual geometry. Use `--rounds` for complete addition and removal cycles. Each publication has its own identity order and an independently recomputed projection. Replay and `--stable-wire` are correctness controls. They have different ordering and CPU costs than the live timing run.

In `replay_lab.py`, `--surface` checks all drawing shapes, including offscreen coordinates, styles, transforms, arrowheads and text bounds on the opening and both edits. `--roam` then checks another four cameras. `--move` additionally shifts an unrelated endpoint at publication to test the ordering of dependent route updates. The separate coverage sweep uses actual G6 shape commands and independently subdivides curves to find viewport crossings. Its checks for omitted or invisible elements, label placement and unambiguous hit owners are separate from its reported overlaps, tiny type and boundary clipping.

For a dense camera, `--ink` measures pixel contrast, shared glyphs and paint differences before placement, after placement, on undo and on redo. `--capture` includes the same checks plus temporary screenshots. Use `--regional` to reproduce the older partial redraw. See [the pixel method and limitations](DIAGNOSTICS.md#visible-path-and-text-controls-after-m14).

With `--relations`, the interruption test also covers the account's directed relationship list. Add `--retirement` to watch weak references to replaced page lists, DOM rows and actions, drawer owners, roots and server response rows. It takes two garbage collections before and after the experiment. The active graph owns relationship objects independently of the list, so those objects stay outside the retired response check. Browser heap, DOM and listener counts can change even when all the sampled objects are gone.

Add `--history` to the source test with at least two synthetic pairs to remove one displayed event using the native row menu. On one large relationship this targets the last event on the last page. In fan mode it targets the final link in the node list. The test derives the pair from the source event reference, verifies both sides of each real compare-and-set and checks the receipt, every live edge ID, totals, graph publication, camera and geometry across removal, undo, redo and undo. The source observations must remain readable. `--fan` also checks the provenance of each grouping and reopens both original rows of the last relationship.

For the source import test, `--all-originals` uses the current aggregate review to read every original in sequence from the server, then verifies archive, member path, source row and every column in order. Use one relationship with at most 512 paired events. The separate 513-event check exercises the server limit and the individual pages without requesting a partial aggregate. The exhaustive run can take a long time.

For history trials `--align-menu` positions the final More control in view and waits two animation-frame callbacks before the normal button click. The harness observes scroll, focus, pointer, menu state and bound ID. Timings with `--visit-originals` include real context and record reads, the DOM assertions, two frame callbacks and a return to the original drawer. It also samples Chromium and runner RSS during the observation pages. See [the interaction evidence](INTERACTION.md).

Use `--visit-originals` to open the context of **every** observation through its drawer button and request the original with the native review control. This path works without a whole-edge aggregate. It compares the returned archive, member, row and ordered cells with the fixture. It separately reads the rendered heading and each term and value in order. It closes the context and checks the original page and row order before continuing. Each visit makes multiple service calls. Use small counts for a first check, then use `--events 501 --fan` for all 1002 observations on 501 directed links.

For the explicit endpoint-free crossing, append `--through` to the coverage sweep. The final camera moves onto the long closing relationship. The probe tests sampled points against the actual stroke, competing owners and the G6 picker. A browser click on a free stretch must select the edge. Another click on its label followed by Enter must reach the original observation through the drawer. In the publication lifetime test a cycle is add, undo, redo, remove. Each step compares the full graph after publication. The probe holds weak references to old graph, index and frame objects. The optional strict check fails if any remain after two requested garbage collections at the final observation. Pass `--base` to the lifetime or gesture test for the production control.

Use `reader_lab.py --zones` to check the original HTML response and optional extension in an offline Chromium context. A geometric sweep checks continuous coverage across actual camera rectangles including the gaps between labels. It checks ownership and content separately, lists each region's touching labels at 50 per page and counts clipped and overlapping text. Small graphs cycle through all regions at both widths. The larger runs cycle through every wide region and check the opening and ends of the narrow view. `--placed` explicitly runs the label arrangement command before exporting and checks the exported ratios. It requires a fixture where that command has work to do.

For the cancellation test an ASGI wrapper pauses one real response body after its headers. Each replacement must abort the old fetch, reach a server disconnect and present the correct middle or final page. The reported server wait includes orchestration. The database query has already completed when the hold starts. The harness holds only the first nonempty payload once, even if a separate empty terminal body follows. For each mode an uninterrupted control must remain connected through a 150 ms hold. The reported server times run from the first hold and the controller's replacement command on the server clock. The latter also includes browser command dispatch. The browser measures abort, settlement and readiness on its own clock. No clock subtraction crosses processes.

For the separate hover diagnostic, run `matrix.py --served --motion --capture --stable-wire --settle-hover --sizes 144 --rounds 1 --wasm "$W"`. Compare the printed directory's two prefixes `base-144-capture-` and `rust-144-capture-` with `visual_diff.py`. It retains live, outside, matched and full-repaint failures. With the correction active, native regional pixels can differ from the candidate even when both arms agree after a full draw. Keep that distinction in the report.

## Individual trusted gestures

Use isolated logs for the two arms. Run these commands serially. Use the same size and cycle count, reversing arm order on the next size.

```bash
GESTURES=$(mktemp -d)
python -B "$R/journey_lab.py" --wasm "$W" --n 8000 --cycles 20 --base > "$GESTURES/base.log"
python -B "$R/journey_lab.py" --wasm "$W" --n 8000 --cycles 20 > "$GESTURES/rust.log"
python -B "$R/journey_lab.py" --compare "$GESTURES/base.log" "$GESTURES/rust.log" --cycles 20
```

After a real membership addition, each cycle uses a trusted selection, node drag, Space-pan and two wheel notches of opposite signs. Each action starts from a settled camera. An empty-space click clears the selection before each new selection. The driver measures event queue delay and two subsequent animation callbacks. Ready includes input delivery from the first press or wheel timestamp, motion, release, observed change, two stable callbacks, retirement of pan and zoom surfaces and a fresh G6 pick on A102. Release95 starts at the last observed input timestamp. Both include controller overhead. Gap95 and MaxGap cover frame callbacks in this gesture window. AnchorPx is the largest displacement of the world point under a wheel event. These isolated actions complement the continuous endurance and in-flight pointer runs.

The check requires the selected item, drag and pan displacement, anchored zoom direction, unaffected coordinates and manual bends and ratios. It records every final pose and compares actual text, placements, pick owners, camera, models and bitmap after each cycle and the two bookending edits. This diagnostic fixes wire order. Use the separate checkbox matrix for real-order query timings.

## Same-input drawer measurements

[The repeated paging comparison](PAGING.md) uses a single synthetic case with a mixed account, a many-entry edge, a high fan-out account and two direction-unknown originals. Both arms walk the same corrected drawer. Use `--all-pages` to include every page in every round. The report checks both arm schedules and shows whole-profile and active-period memory separately. `--strict` returns nonzero for a changed wire or paint order even when the bitmap matches.

[The natural results](BOUNDARY.md) separate membership and original checks from time, memory and visual differences at 7999, 8000 and 8001 accounts. [The order controls](ORDER.md) isolate G6 traversal, model changes and repaint behavior. [The direct pan tests](PAN.md) use Space and the original canvas to reach clipped or covered captions. [The account checks](ACCOUNT.md) compare the two native discovery sizes.

## One-sided payments and unknown direction

In the candidate, open a node and choose 来源观察. A payment on a single account can appear on that account without a connecting relationship. A payment with no stated direction stays unknown. The pager checks the native tracked account read against the graph, then verifies the complete observation set in batches of 50. A pending or rejected read has no source actions.

Use 回查 for the usual native review. Choose 查看原行 for a registered source posting with neither account side. This case cannot open the native side-based context. The temporary workbench reads the selected original via the application's verified source reader. The article shows the ordered raw cells and separate registration and journal statuses. The workbench first binds an original read to the registration and opening case, canvas, generations, revisions and membership, then consumes it once. Invalid requests have no cells. The replay command holds real pages across case and canvas switches, then closes both the temporary server process and the browser and reopens the same disposable database. It accepts no external data path. The adapter offers no review decision and never adds a side or an edge. Close the dialog with Escape or 关闭. See [source checks](INTERACTION.md#payments-without-a-second-account) for the limits of this comparison.

## Read and render boundaries

- The original table and canvas history still issue the compare-and-set and reload the full membership. The app negotiates ordinary JSON, NDJSON or row references. An independent plain GET checks every returned field after timing. The rig checks exact directed pairs, counts, IDs, currencies, nulls and evidence bounds separately from that equality test.
- Rust receives dense integer slots, epochs and dirty flags. JS retains the original rows and strings. The Wasm kernel validates directed pairs, maintains ordered incidence, remaps permutations, expands changed endpoints to incident edges and reports deletions. Copied output keeps older snapshots independent of future Wasm memory growth. The adapter uses the original graph-view neighborhood cache and rechecks live styles and geometry before retaining any G6 item.
- The candidate patch is limited to an unfiltered same-topology membership edit in the same binding and revisions. The plan can be consumed once. The adapter rechecks the graph, view, authority fields and index on entry and after the application's normal view revision increment. A newer index, failed screen or refresh requirement retires it. The general renderer handles structural changes. Plain reads without reusable frame objects cost more comparison time. A fresh binding starts with a fresh slot map. Transactions, history, identity, model use, financial policies, native crate and production assets are unchanged.
- The served reader preserves unsafe integer tokens as decimal strings before JavaScript rounding. It relies on the target runtime's JSON.parse reviver source context. It leaves the original editor's restrictions on changing wide IDs in place. The overview camera extension records a validated transform in the disposable saved snapshot and uses only the current pending opening to restore it.
- Observation mode requests at most 50 IDs in each canvas-bound read. A node lists observations by exact ascending ID and directed relationships by their minimum ID. It leaves raw data and drawing order unchanged. Event mode sends the complete ID set by POST, keeps native event order and checks every proposed member in canvas-bound batches of up to 50 through the observation endpoint. That endpoint provides both projected and original amounts. A new request retires previous actions. The adapter verifies original decimal amounts with the app's parser and rejects inconsistent representative IDs, event groupings and cross-page duplicates. Native write confirmation or removal prevents a read from taking over. A rejected write can resume on its still-bound publication. Aborting the browser request does not guarantee cancellation of server work. The original review service owns rivals, source authority and any limits.
- The optional planner uses measured boxes and alternate positions along the actual path. Rust checks grid candidates against both rectangles and padded line segments from recursively subdivided visible curves. It prefers clear anchors and rejects new crossing relationships. It cannot invent or delete labels. It preserves pinned ratios, manual bends, types and existing review dots. The planner declines oversized sets and verifies the actual G6 result before keeping a move. Existing G6 code updates clip bounds and hits. Narrow or impossible layouts can still overlap.
- Treat these results as synthetic candidate evidence. Browser timing, pixel parity, usable interactions, installed desktop validation and formal financial acceptance are separate checks.
