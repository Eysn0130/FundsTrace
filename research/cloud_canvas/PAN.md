# Direct access to clipped or covered captions

These isolated tests keep the original control positions. Run commands separately. A nonzero result from a strict comparison remains a failure even when every source can be opened.

```bash
python -B "$R/pan_lab.py" --wasm "$W" --n 80 --size 51 --read --stable-wire --strict
python -B "$R/pan_lab.py" --wasm "$W" --n 600 --size 501 --read --stable-wire --strict
```

Each profile visits the [four cameras](PAGING.md) after removing and restoring one payment. The test names all captions that intersect a canvas boundary or a control, have a blocked center or have the wrong G6 center owner. The pan pass uses Space, a real pointer press, eight moves, release and Space up to center each target, then reverses the gesture. The read pass also clicks the actual caption, opens the selected item with Enter and verifies every observation page against the generated entries before closing. The read pass intentionally keeps the selection. The test never invokes the caption list to make a pick.

## Ordered controls

At 80 and 600 accounts every centered target was whole, at least 13 px, free of the tested controls and held by its expected G6 item. The browser reached all 52 and 1022 expected row appearances per arm, respectively. The return displacement error was zero on all gestures. All checks on the read rows, selection and camera agreed across arms.

Both strict comparisons failed. At 80 the pan-only pass changed the bitmap and edge digest on return from one target in each arm. The arms agreed on all 16 paired views. At 600, three fan targets still overlapped other text boxes, in both passes and on both arms. The pan-only pass changed the edge digest on 21 of 22 returns on each arm. Across arms 95 of 96 views matched. The remaining failure was the bitmap on return from reading a target in the unknown-account camera. These failures remain even though the targets were clickable.

Clipped and Under controls describe the starting targets and may overlap. Touching text counts a target box intersecting another caption after centering. Return columns count changes in edge model digest and pixels compared with the same camera immediately before panning. The read pass can change order and selection. New view maxima give clipped captions, overlapping caption pairs and blocked centers **anywhere** on the new view, counted separately from the target.

| N | Arm | Pass | Targets | Clipped | Under controls | Touching text | Opened | Rows | Return edge | Return image | New view maxima |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 80 | Full JS | pan | 2 | 1 | 1 | 0 | — | — | 1 | 1 | 1 / 0 / 0 |
| 80 | Full JS | read | 2 | 1 | 1 | 0 | 2 | 52 | 1 | 2 | 1 / 0 / 0 |
| 80 | Rust | pan | 2 | 1 | 1 | 0 | — | — | 1 | 1 | 1 / 0 / 0 |
| 80 | Rust | read | 2 | 1 | 1 | 0 | 2 | 52 | 1 | 2 | 1 / 0 / 0 |
| 600 | Full JS | pan | 22 | 20 | 3 | 3 | — | — | 21 | 0 | 25 / 20 / 5 |
| 600 | Full JS | read | 22 | 20 | 3 | 3 | 22 | 1022 | 12 | 20 | 25 / 20 / 5 |
| 600 | Rust | pan | 22 | 20 | 3 | 3 | — | — | 21 | 0 | 25 / 20 / 5 |
| 600 | Rust | read | 22 | 20 | 3 | 3 | 22 | 1022 | 12 | 21 | 25 / 20 / 5 |

Times in ms include outbound and return gestures. Space to settled is median / nearest-rank p95 / worst from trusted Space down through two settled frames, including browser driver pacing. Release starts at Space up. Queue is the worst dispatch delay within a gesture. Frame gap is the largest interval between animation callbacks or gesture endpoints. These three pairs give p95 / worst across gestures. At four gestures p95 is the maximum. Timing excludes the separate source reads. Active MiB is sampled browser / combined RSS over both passes, including reads. It repeats for the two rows of each profile. Sample gap is the largest observed interval in ms for those memory samples.

| N | Arm | Pass | Gestures | Space to settled | Release to settled | Queue | Frame gap | Active MiB | Sample gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 80 | Full JS | pan | 4 | 409.4 / 517.6 / 517.6 | 33.1 / 33.1 | 31.6 / 31.6 | 62.9 / 62.9 | 913.31 / 1272.05 | 411.5 |
| 80 | Full JS | read | 4 | 478.1 / 715.4 / 715.4 | 60.2 / 60.2 | 50.9 / 50.9 | 103.9 / 103.9 | 913.31 / 1272.05 | 411.5 |
| 80 | Rust | pan | 4 | 505.5 / 543.8 / 543.8 | 78.6 / 78.6 | 42.6 / 42.6 | 70.8 / 70.8 | 919.61 / 1270.75 | 187.8 |
| 80 | Rust | read | 4 | 319.8 / 494.0 / 494.0 | 36.7 / 36.7 | 36.9 / 36.9 | 62.6 / 62.6 | 919.61 / 1270.75 | 187.8 |
| 600 | Full JS | pan | 44 | 1708.0 / 2636.1 / 3223.5 | 76.8 / 140.1 | 167.7 / 190.3 | 383.4 / 504.0 | 1066.06 / 1434.51 | 491.4 |
| 600 | Full JS | read | 44 | 1670.5 / 2243.7 / 2304.9 | 59.8 / 368.9 | 128.6 / 193.8 | 354.1 / 383.1 | 1066.06 / 1434.51 | 491.4 |
| 600 | Rust | pan | 44 | 1643.3 / 2381.7 / 2814.4 | 69.1 / 174.4 | 251.1 / 292.6 | 328.7 / 503.8 | 1074.15 / 1451.41 | 555.7 |
| 600 | Rust | read | 44 | 1642.8 / 2767.7 / 3437.6 | 77.9 / 100.0 | 276.3 / 325.8 | 400.3 / 447.4 | 1074.15 / 1451.41 | 555.7 |

The 600-account read pass measured longer gesture p95 and worse queue and frame tails on Rust. The pan-only pass had a shorter p95 but worse queue time. These are one profile per arm on equal wire order. They do not establish an improvement.

## Natural projections at 7999, 8000 and 8001

```bash
python -B "$R/pan_lab.py" --wasm "$W" --n 7999 --size 501 --read --strict
python -B "$R/pan_lab.py" --wasm "$W" --n 8000 --size 501 --read --strict --reverse
python -B "$R/pan_lab.py" --wasm "$W" --n 8001 --size 501 --read --strict
```

Each fresh browser opened and edited the same synthetic case using its own sequence of projections. At 8000 the Rust candidate went first. Both renderers completed 44 pans in each of two passes at each size. All 528 gestures had zero measured translation error. After centering, all targets were fully on screen, at a readable test size and free of controls, with the right G6 owner. Every read pass opened 22 targets by real click and Enter and verified all 1022 observation appearances. The two arms agreed on all read results. These checks stop at observation rows. See [separate article checks](PAGING.md#caption-access-at-the-transfer-boundary).

Three centered targets at the fan still touched other text in every pass. The same zero-based positions 4, 14 and 15 failed. At both 8000 and 8001, both arms changed the image on the return from the unknown camera target even without a drawer or change to the model digest on that return. After a read all 22 returns per arm and size changed order and selection. The pan-only returns also showed persistent edge model differences. The [ordering experiments](ORDER.md) distinguish related effects at other cameras. They do not establish the cause on these frames.

| N | Arm | Pass | Targets | Clipped | Under controls | Touching text | Opened | Rows | Return edge | Return image | New view maxima |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7999 | Full JS | pan | 22 | 20 | 3 | 3 | — | — | 16 | 0 | 25 / 20 / 5 |
| 7999 | Full JS | read | 22 | 20 | 3 | 3 | 22 | 1022 | 21 | 20 | 25 / 20 / 5 |
| 7999 | Rust | pan | 22 | 20 | 3 | 3 | — | — | 17 | 0 | 25 / 20 / 5 |
| 7999 | Rust | read | 22 | 20 | 3 | 3 | 22 | 1022 | 21 | 21 | 25 / 20 / 5 |
| 8000 | Rust | pan | 22 | 20 | 3 | 3 | — | — | 16 | 1 | 25 / 20 / 5 |
| 8000 | Rust | read | 22 | 20 | 3 | 3 | 22 | 1022 | 21 | 21 | 25 / 20 / 5 |
| 8000 | Full JS | pan | 22 | 20 | 3 | 3 | — | — | 17 | 1 | 25 / 20 / 5 |
| 8000 | Full JS | read | 22 | 20 | 3 | 3 | 22 | 1022 | 21 | 21 | 25 / 20 / 5 |
| 8001 | Full JS | pan | 22 | 20 | 3 | 3 | — | — | 15 | 1 | 25 / 20 / 5 |
| 8001 | Full JS | read | 22 | 20 | 3 | 3 | 22 | 1022 | 21 | 21 | 25 / 20 / 5 |
| 8001 | Rust | pan | 22 | 20 | 3 | 3 | — | — | 18 | 1 | 25 / 20 / 5 |
| 8001 | Rust | read | 22 | 20 | 3 | 3 | 22 | 1022 | 21 | 21 | 25 / 20 / 5 |

### Between renderers

Each pass compared 48 fresh views, four initially and 22 outbound / return pairs. The columns count views with a changed field between arms. The other checked fields agreed. Both model digests include style. Each strict command exited 1. The totals count each differing field plus the local checks for target failures and pan-only return differences. They are not counts of distinct failed frames.

| N | Pass | Projection order | G6 order | Node models | Edge models | Bitmap | Strict total for both passes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 7999 | pan | 48 | 48 | 0 | 41 | 41 | 409 |
| 7999 | read | 48 | 48 | 0 | 48 | 42 | — |
| 8000 | pan | 48 | 48 | 48 | 48 | 41 | 514 |
| 8000 | read | 48 | 48 | 48 | 48 | 42 | — |
| 8001 | pan | 48 | 48 | 48 | 48 | 41 | 514 |
| 8001 | read | 48 | 48 | 48 | 48 | 42 | — |

### Gesture latency and memory

The same timing definitions apply as in [the ordered controls](#ordered-controls). Read-pass gesture p95 increased on Rust at 7999 and 8000 and decreased at 8001. P95 queue time was higher for Rust in every pass. The largest observed Rust frame gap was 706.2 ms and memory sample gaps exceeded one second at 7999. Neither the responsiveness nor the peak memory figures establish an advantage. Only one browser profile per arm and size was run.

| N | Arm | Pass | Gestures | Space to settled | Release to settled | Queue | Frame gap | Active MiB | Sample gap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7999 | Full JS | pan | 44 | 1376.8 / 1984.0 / 2480.3 | 117.6 / 314.8 | 103.3 / 199.9 | 501.2 / 602.2 | 1959.69 / 2376.15 | 920.6 |
| 7999 | Full JS | read | 44 | 1260.4 / 1997.1 / 2163.5 | 129.1 / 421.8 | 206.7 / 352.9 | 506.4 / 561.8 | 1959.69 / 2376.15 | 920.6 |
| 7999 | Rust | pan | 44 | 1401.2 / 2288.2 / 2600.7 | 77.6 / 83.6 | 227.2 / 406.1 | 554.2 / 667.3 | 1868.62 / 2370.53 | 1208.6 |
| 7999 | Rust | read | 44 | 1347.5 / 2213.5 / 2709.3 | 95.7 / 147.9 | 299.4 / 371.0 | 555.6 / 663.5 | 1868.62 / 2370.53 | 1208.6 |
| 8000 | Rust | pan | 44 | 1204.8 / 1708.1 / 2064.5 | 73.3 / 97.3 | 219.5 / 364.8 | 450.0 / 486.4 | 1581.07 / 2017.33 | 824.0 |
| 8000 | Rust | read | 44 | 1374.7 / 2032.6 / 2155.3 | 82.7 / 113.1 | 308.1 / 554.5 | 557.0 / 706.2 | 1581.07 / 2017.33 | 824.0 |
| 8000 | Full JS | pan | 44 | 1366.0 / 1976.1 / 2127.3 | 135.9 / 400.8 | 127.9 / 317.3 | 418.0 / 596.2 | 1591.84 / 2067.40 | 747.9 |
| 8000 | Full JS | read | 44 | 1315.8 / 1885.7 / 2202.8 | 77.0 / 110.4 | 109.3 / 188.8 | 408.8 / 556.3 | 1591.84 / 2067.40 | 747.9 |
| 8001 | Full JS | pan | 44 | 1307.5 / 1582.6 / 2458.4 | 226.6 / 321.3 | 186.1 / 275.6 | 402.7 / 559.1 | 1554.29 / 1966.96 | 616.6 |
| 8001 | Full JS | read | 44 | 1209.2 / 1951.3 / 2050.2 | 86.4 / 124.7 | 126.3 / 296.0 | 390.8 / 476.1 | 1554.29 / 1966.96 | 616.6 |
| 8001 | Rust | pan | 44 | 1297.2 / 1947.3 / 2248.2 | 130.5 / 217.5 | 261.7 / 306.4 | 393.5 / 455.6 | 1532.27 / 1977.44 | 927.5 |
| 8001 | Rust | read | 44 | 1228.7 / 1722.8 / 2446.6 | 110.6 / 198.2 | 254.4 / 526.9 | 335.2 / 570.0 | 1532.27 / 1977.44 | 927.5 |
