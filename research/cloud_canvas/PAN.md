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
