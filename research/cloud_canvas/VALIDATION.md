# Retained scene checks and phase costs

These checks follow the [complete served matrix](SERVED.md). The measured adapter is the one in `fd6dbc58eb98e09236432a360ceb9172554f7a81`. The independent crate's release Wasm SHA-256 is `b187f4b2efba8dadcf417673902cefe9ba78e1c02d50318366a6bb370b104678`. Chromium 156, G6 4.8.19, private Linux Cloud services and synthetic input only. Reproduction commands are in the [lab instructions](README.md).

## Same-input replay

The server executes the production write and projection anew for each arm. The replay harness fixes the opening order and either records the reference's subsequent order or imposes a reverse permutation on addition. It reapplies that order to newly computed candidate rows. A digest checks all ordered projected facts before delivery, with tracked ID set order normalized. A separate unconditional read and the ring formula check published values. G6-generated item identifiers are renderer-local. We compare directed keys, account IDs, transaction IDs, item data and observed presentation fields.

| Accounts | Projection order | DPR | Passing frames | Different pixels | Reordered entries | Different model digests |
|---|---|---|---|---|---|---|
| 144 | reverse add | 1 | 3 / 3 | 0 | 0 | 0 |
| 7999 | replayed natural | 1 | 3 / 3 | 0 | 0 | 0 |
| 7999 | reverse add | 2 | 3 / 3 | 0 | 0 | 0 |
| 8000 | reverse add | 1 | 3 / 3 | 0 | 0 | 0 |
| 8001 | replayed natural | 1 | 3 / 3 | 0 | 0 | 0 |

Each row covers opening, add and remove at 1600 × 1000 with manual positions, a pinned bend and two manual ratios. Comparisons include every graph item in order, every node's G6 incident list, edge paint order, camera, full RGBA, visible stroke paths, sampled body and text owners, and owners at independently approximated route intersections. At the three large sizes the closing ring crosses two other visible paths. The native and candidate hits agreed at both intersections. Production's own compact-item path remains in use at and above 8000. No latency estimate uses these instrumented replays.

Keep three distinct failed controls. Independent unpaired services can return different row orders. The earlier 80-edit served run had 7/40 pixel differences. With the same 144 reversed rows before correction, both enumeration arrays were reversed, three edge styles differed and 11 pixels differed on addition. After restoring the array order and removing refresh-only state presets, a 7999 natural replay still found 30 edge models with missing selection presets even though all pixels matched. The current adapter also restores the configured presets before applying the new focus. The passing controlled rows do not certify all shapes, themes or real case content.

## Browser index comparison

Two real snapshots from a fresh opening and a confirmed payment addition are alternated 24 times per size. The six possible execution orders of the three comparators rotate. Timed regions include full index construction, or the corresponding adapter including inspection, row comparison, slot lookup, ABI copies and publication. The Wasm kernel column is nested inside the adapter. Validation, server time and drawing are outside these regions. The adapter uses a fresh same-origin realm and private Wasm instance to avoid editing the live publication. Cross-realm costs and heap scheduling are possible confounders.

Each cell shows **median / nearest-rank p95 / worst** in milliseconds. The first column of times is the existing index alone. The second adds complete JS changed-row and affected-edge computation. Only the latter determines the same extra set as the candidate. Ordered node IDs, main flags, edges, incident lists, directions, neighbors, object bindings, zero rebuilt adjacency lists and the exact dirty edge ordinals are asserted on each iteration.

| Accounts | Native JS index | Full JS with changes | Rust adapter | Wasm kernel |
|---|---|---|---|---|
| 7999 | 11.10 / 16.00 / 28.70 | 96.20 / 140.20 / 142.90 | 105.45 / 186.70 / 276.60 | 1.90 / 4.20 / 4.90 |
| 8000 | 16.20 / 29.80 / 36.10 | 21.15 / 41.30 / 78.30 | 18.70 / 45.60 / 90.60 | 1.95 / 5.30 / 6.10 |
| 8001 | 18.45 / 43.20 / 49.30 | 20.70 / 42.40 / 45.00 | 17.95 / 35.30 / 38.80 | 1.65 / 5.40 / 5.90 |
| 8002 | 16.25 / 31.40 / 39.30 | 17.60 / 29.00 / 33.60 | 17.10 / 49.90 / 54.20 | 1.65 / 5.30 / 5.90 |

The kernel's linear memory reached 2,621,440 bytes for each index workload. The separate optional label instance, JS heap, renderer and server are additional. The plain JSON case pays for full nested equality. Reference frames allow exact backing-object matches. Gains relative to JS with change tracking varied by statistic. End-to-end timing cannot be inferred from these measurements.

## Read cancellation and input eligibility

With 8000 accounts, a fresh streamed response was held after its first 39,867 bytes. A second graph read superseded it. After publication of the replacement, releasing the first chunk produced a stream cancellation in 2.9 ms. Time from starting the superseding read to cancellation was 2187.8 ms and includes the deliberate hold. No stale reference, epoch or membership was published. This is one browser cancellation observation. It gives no guarantee of server-side cancellation.

The editor disables pointer input on the graph during the history transaction in `static/canvas-editor.js`. Motion during this interval can reach the enclosing pane. Counting every move as a canvas response would overstate usability. The newer probe additionally requires the browser's hit target at A0 to be the canvas and its camera controls to be available. Keep these conditions when comparing subsequent runs.
