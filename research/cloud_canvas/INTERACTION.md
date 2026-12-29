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
