# Matched browser measurements · 2026-12-29 UTC

**Keep the candidate in research.** The 7,999-account edit avoided much of G6 changeData, with extra CPU in JS comparisons, higher sampled peak RSS and a pixel discrepancy. At 8,000 and 8,001 accounts there is no consistent end-to-end improvement. At 8,002 the backend itself switches to a smaller computation. Server, write and table variation preclude attributing elapsed differences to Wasm. No financial or desktop acceptance is implied.

## Input and reproducibility

Cloud Linux x86_64, five reported CPUs, 16 GiB cgroup memory, Chromium 156.0.8078.79 headless, 1600 × 1000 at DPR 1, Python 3.11.18, G6 4.8.19 and Rust 1.101.0. Baseline production source bdb6ea4567e3e54f00f3291c40e76a43e4cfded3. The timing adapter and instrumentation are preserved at 4c58bb709715cd7e3b28e0aee066c578a9058d8b. The timed release Wasm SHA-256 was d90080fe2de9ff98e994d68543a366d06dc7f9d759a250442d901e226993f717. It used the same index kernel before adding the separate optional label planner. The planner, additional drawers and optional pixel diagnostics were inactive during timing.

Run matrix.py and summarize.py as described in [README](README.md). One isolated server and new browser per arm and size. The fixture is a directed ring with one initially untracked duplicate *pair* carrying a different payment, 0.03 CNY. It includes a 9999999999999999.99 EUR payment on another pair. The opening graph is sorted once to control the native exemplar chosen by graph-scene. The manual serpentine grid and zoom are identical. Subsequent responses use their actual order. For each size, a real table overview checkbox alternately adds and removes the payment five times each. Arm order alternates by size, starting with baseline at 7,999. No timed edit was discarded. The two arms run serially, without CPU pinning, browser profile reuse or OS cache control. Ordinary workspace activity and compilation can still affect timings.

Each sample requires settled history, expected membership, a new graph publication, no layout job or queued viewport callback, a timer, two frame callbacks and a successful canvas pick on A0. The two-frame test approximates usable display. It is not a compositor timestamp. After each edit, compare all graph fields against an unconditional GET, the ordered index and adjacency against graph-view, every rendered item's facts against its row, and the directed amounts, ranges, IDs and counts against the fixture. A measured render includes label and viewport work. Overlapping intervals must not be summed.

## Latency

Milliseconds. GET starts at the browser graph fetch. Edit starts at the checkbox change and includes the compare-and-set. The plus sign denotes addition. Each cell uses five observations. Nearest-rank p95 here equals the maximum, so these data do not estimate a stable population tail.

| Accounts | Arm | Edit | GET median | GET p95 | Edit median |
|---|---|---|---|---|---|
| 7999 | base | + | 6206.3 | 7237.4 | 7093.9 |
| 7999 | base | - | 6441.8 | 6688.4 | 6780.7 |
| 7999 | rust | + | 4812.8 | 5547.6 | 5536.7 |
| 7999 | rust | - | 4832.7 | 5000.7 | 5199.6 |
| 8000 | base | + | 3595.6 | 4727 | 4449.4 |
| 8000 | base | - | 3219.5 | 3394.5 | 3412.7 |
| 8000 | rust | + | 3509 | 3583 | 4392.3 |
| 8000 | rust | - | 3669.9 | 3764.9 | 3938.1 |
| 8001 | base | + | 3346 | 3660.6 | 4216.7 |
| 8001 | base | - | 3644.3 | 3955.5 | 4043.4 |
| 8001 | rust | + | 3566.3 | 5250.6 | 4320.7 |
| 8001 | rust | - | 3301.1 | 4129.9 | 3543.7 |
| 8002 | base | + | 1869.1 | 2184.3 | 2892.9 |
| 8002 | base | - | 1814.5 | 2208.7 | 2268 |
| 8002 | rust | + | 1589.3 | 1903.4 | 2533.4 |
| 8002 | rust | - | 1562.2 | 1728.5 | 1877.4 |

## Stage medians

Ten edits per row. PUT, projection, encoding, whole ASGI graph response and table refresh are server times. Body is browser responseStart to responseEnd. Read includes transfer, decoding, expansion and scheduling. Wasm is kernel time inside the total adapter index call. Layout is the sum of observed placement, opening, relayout and layout-run entry points. Zero means no such call during a same-pair edit. Route and model work remains in render. Draw is G6 canvas draw call time and excludes deferred compositor work. KiB gives the encoded graph body size.

| Accounts | Arm | PUT | Projection | Encode | Server | KiB | Body | Read | Index | Wasm | Layout | Render | Labels | Viewport | Draw | Table |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 7999 | base | 321.0 | 1462.6 | 0.0 | 1901.5 | 12188.4 | 39.0 | 2075.6 | 8.3 | 0.0 | 0.0 | 3414.4 | 771.3 | 15.2 | 3.8 | 474.0 |
| 7999 | rust | 378.9 | 1703.9 | 0.0 | 2113.8 | 12188.4 | 45.8 | 2301.7 | 110.8 | 1.5 | 0.0 | 1288.9 | 624.6 | 14.2 | 3.8 | 600.5 |
| 8000 | base | 371.1 | 1577.2 | 246.2 | 2112.5 | 117.5 | 0.9 | 2141.7 | 19.6 | 0.0 | 0.0 | 234.6 | 32.3 | 22.3 | 3.8 | 515.5 |
| 8000 | rust | 359.4 | 1667.9 | 270.7 | 2340.9 | 117.5 | 0.9 | 2367.8 | 20.6 | 1.8 | 0.0 | 218.7 | 30.7 | 19.0 | 3.7 | 532.1 |
| 8001 | base | 439.2 | 1602.2 | 257.7 | 2199.9 | 117.5 | 1.1 | 2225.6 | 15.7 | 0.0 | 0.0 | 248.0 | 30.6 | 24.4 | 4.2 | 527.6 |
| 8001 | rust | 384.0 | 1665.6 | 236.4 | 2226.9 | 117.5 | 1.1 | 2253.5 | 19.7 | 1.5 | 0.0 | 237.9 | 36.1 | 23.2 | 4.7 | 602.0 |
| 8002 | base | 583.3 | 268.6 | 2.9 | 545.4 | 117.5 | 0.7 | 573.5 | 10.0 | 0.0 | 0.0 | 223.4 | 33.7 | 25.1 | 3.8 | 580.0 |
| 8002 | rust | 493.8 | 226.0 | 2.6 | 502.1 | 117.5 | 1.0 | 518.9 | 10.2 | 0.1 | 0.0 | 197.8 | 27.5 | 19.5 | 3.8 | 524.6 |

## Frame and memory observations

Down95 is the p95 delay to the first pointerdown listener. Pick95 times the successful hit. Event95 is the p95 of per-edit maximum reported Event Timing durations, including the overview close gesture. Entries shorter than the browser reporting threshold may be absent. Frame95 is the median of per-edit p95 animation frame gaps. Gap95 and Worst refer to the largest gap in each edit. RSSMax is peak sampled summed Chromium descendant RSS in MiB at 100 ms intervals. Shared pages may count multiple times. HeapMax is the maximum sampled JS heap at the end of edits, in MiB. These are distinct measures.

| Accounts | Arm | Down95 | Pick95 | Event95 | Frame95 | Gap95 | Worst | RSSMax | HeapMax |
|---|---|---|---|---|---|---|---|---|---|
| 7999 | base | 14.6 | 0.7 | 384 | 34.2 | 4116 | 4116 | 2044.2 | 660.3 |
| 7999 | rust | 12.3 | 0.9 | 248 | 34.3 | 1742.8 | 1742.8 | 2194.7 | 585.2 |
| 8000 | base | 17.6 | 0.8 | 424 | 32.4 | 422.1 | 422.1 | 1705.3 | 351.1 |
| 8000 | rust | 9.9 | 0.7 | 272 | 33.2 | 444 | 444 | 1703.7 | 349.3 |
| 8001 | base | 9.9 | 0.8 | 272 | 31.3 | 425 | 425 | 1728.8 | 395.1 |
| 8001 | rust | 13.5 | 3.4 | 304 | 30.0 | 622.9 | 622.9 | 1701.1 | 377.9 |
| 8002 | base | 20.9 | 0.8 | 352 | 75.5 | 488.6 | 488.6 | 1664.9 | 345.3 |
| 8002 | rust | 5.5 | 1 | 280 | 70.0 | 418 | 418 | 1708.3 | 349.3 |

## Completeness and visual checks

Values through Clarity are matched pair counts. Models compares both sorted G6 model digests covering geometry, label strings and selected style fields. Camera compares the full group matrix. Bitmap compares SHA-256 over the RGBA canvas buffer. Clarity compares visible text counts, clipping, tiny text and intersecting pairs. OverlapMax and ClippedMax are worst candidate counts for this camera. Each run saw nine node and nine relationship labels, none below 10 CSS px, with two touching the viewport boundary. This does not establish legibility at every zoom.

| Accounts | Pairs | Models | Camera | Bitmap | Clarity | OverlapMax | ClippedMax |
|---|---|---|---|---|---|---|---|
| 7999 | 10 | 10 | 10 | 0 | 10 | 0 | 2 |
| 8000 | 10 | 10 | 10 | 10 | 10 | 0 | 2 |
| 8001 | 10 | 10 | 10 | 10 | 10 | 0 | 2 |
| 8002 | 10 | 10 | 10 | 10 | 10 | 0 | 2 |

## Follow-up diagnostics

These checks were separate from the preceding matrix. The first interaction pair and pager timings overlapped other Cloud tests. Use them as functional and memory diagnostics only.

- The 7999 reference and candidate capture from the original matrix showed a difference at the right-hand canvas boundary. A second capture with a forced G6 redraw after the live frame found 86 pixels changed per edit. The forced redraw changed zero reference pixels and 83 candidate pixels. The adapter now invokes the production renderer's version-guarded full draw when it intercepts changeData. After this change, a forced second draw changed zero pixels in either arm. Three pixels still differed between arms near (599, 539) on both edits. Differences had at most one RGB level and zero alpha change. Model, text, path, body and sampled hit comparisons matched. The strict comparator still fails. The additional draw belongs inside subsequent timings.
- In Chromium, 42 observation pages had a 912 ms median, 1748 ms p95 and 1877.6 ms maximum. The 42 event pages with membership revalidation took 2078.7, 3153.8 and 3736.9 ms respectively. Timings include browser automation and reading the rows back. Each traversal verified every ID once, exact amounts, currency, direction, unknown balance and summary. These are distinct denominators even when they agree on these fixtures.
- The 72-node saved overview previously reopened at a tiny zoom. With the camera extension, a fresh context restored the exact 3 × 3 matrix and 72 coordinates. All 38 texts visible at save were visible again, eight touched a boundary, none were undersized or intersecting. The comparison now independently reads the reopened canvas ID. Checks rejected stale generations, size mismatch, wrong authority, invalid transforms and an empty view. A regular edit retained the camera without needing this cold-restore extension.
- Unquoted BIGINT IDs 9007199254740992, 9007199254740993 and 9223372036854775807 were parsed as two distinct values with native JSON.parse. The served read adapter preserved all three on a 14-node graph and an 8002-node graph, including the opening NDJSON, reference reload, live G6 models, event and observation rows and selected context. This covers reads. The production editor has its own safe-integer restrictions for membership changes.

### First endurance pair at 8000

100 alternating pan, select and drag cycles in each arm, with a forced garbage collection every 20 cycles. Both recorded 1800 trusted input events. Delay starts at the event timestamp and ends at the capture listener. Two-frame delay ends at the second rAF. Frame gaps include forced collections. History is the editor's reported storage. RSS covers browser descendants during the cycles only.

| Arm | Input p95 ms | Two-frame p95 ms | Frame p95 ms | Worst frame ms | Peak RSS MiB | JS heap start / 20 / 100 MiB | DOM nodes | Listeners |
|---|---|---|---|---|---|---|---|---|
| base | 68.5 | 127.1 | 76.5 | 729.8 | 1134.6 | 112.3 / 109.0 / 109.6 | 6704 | 890 |
| rust | 63.9 | 113.5 | 73.8 | 711.6 | 1129.0 | 112.6 / 109.5 / 110.0 | 6715 | 894 |

DOM and listener counts stayed constant within each arm. Both ended at 51702 history bytes under the configured capacity. The candidate's index memory was 2490368 bytes at all samples. This short run does not rule out slower growth or retention during repeated changes of binding. The optional label planner uses a separate instance.
