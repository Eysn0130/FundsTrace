# What changed in the fan view

These are untimed controls for the [natural browser comparisons](BOUNDARY.md). They use the same synthetic 501-counterparty case, application graph reads, G6 4.8.19 and V6. See the [crossed projection protocol](PAGING.md#separating-projected-order-from-renderer-choice) and the [drawing sequence control](PAGING.md#separate-drawing-order-control). Each command creates its own isolated service. Run commands separately to retain all strict failures.

```bash
for n in 1000 1001 7999 8000 8001
do
  python -B "$R/focus_order_lab.py" --wasm "$W" --n "$n" --size 501 --paint-order --strict
done
```

The first two browsers use natural projection sequences A on full JS and B on the combined Rust candidate. Two further browsers replay B on JS and A on Rust. Each recomputes its own graph, withdraws a single one-sided record and restores it. A and B apply within one command only. In the camera control the first view is before the pick. The second is after the trusted click, with no drawer. The click starts from the restored native full draw of the first view. The separate drawer walks make no controlled draws.

## At the dense-direction threshold

At 1000 relationships a change in G6 edge traversal was sufficient to produce a 27268-pixel full-draw difference with the same model and measured shapes. Matching edge traversal alone removed it. Changing node traversal alone had no effect here. Both renderers reproduced these results on the same sequence. The original live frames still differed from the native full draws at both cameras.

At 1001, both selected views used the first 80 incident edges for direction detail. Their sets differed on 40 keys. Exactly those keys differed on model style fields `endArrow`, `lineWidth`, `selected` and `stroke`, as well as the key shape's paint. All 40 moved between muted and focused. Matching traversal left 46405 pixels different. The geometry, labels and measured centers stayed the same. Only one node group was traversed in this window. The node control cannot establish general insensitivity to node order.

**Across A and B.** Focus Δ counts keys in the symmetric difference of the two active sets. MN and ME count changed node and edge models by identity. SN and SE count changed node and edge drawing descriptions, including shape, label, bounds, state and manual placement. Other numbers are differing pixels. Live uses the saved frame. Native uses a full G6 draw in each camera’s own viewport order. Match substitutes the A traversal for the named groups in B. Reverse reverses each camera’s native edge traversal. Pixel counts from different comparisons are not additive.

| N | Camera | Focus Δ | MN | ME | SN | SE | Live | Native | Match edges | Match nodes | Match both | Reverse |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1000 | fan | 0 | 0 | 0 | 0 | 0 | 27268 | 27268 | 0 | 27268 | 0 | 25695 |
| 1000 | selected | 0 | 0 | 0 | 0 | 0 | 27256 | 27268 | 0 | 27268 | 0 | 25695 |
| 1001 | fan | 0 | 0 | 0 | 0 | 0 | 7342 | 7342 | 0 | 7342 | 0 | 6777 |
| 1001 | selected | 40 | 0 | 40 | 0 | 40 | 52804 | 52797 | 46405 | 52797 | 46405 | 51976 |

**Within each browser.** Traversal counts node and edge groups. Moved counts different slots in B compared with A. The other columns show pixels different from that browser’s native full draw as A / B. The last native draw reproduced the first in every case, with the original group arrays and observed state intact.

| N | Camera | Traversal N / E | Moved N / E | Match edges | Match nodes | Match both | Reverse | Live vs full |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1000 | fan | 1000 / 1000 | 999 / 999 | 0 / 27268 | 0 / 0 | 0 / 27268 | 59340 / 59372 | 19 / 19 |
| 1000 | selected | 1000 / 1000 | 998 / 999 | 0 / 27268 | 0 / 0 | 0 / 27268 | 59340 / 59372 | 6123 / 6181 |
| 1001 | fan | 1 / 502 | 0 / 502 | 0 / 7342 | 0 / 0 | 0 / 7342 | 28118 / 28107 | 19 / 19 |
| 1001 | selected | 1 / 502 | 0 / 502 | 0 / 8650 | 0 / 0 | 0 / 8650 | 43096 / 43358 | 6184 / 6229 |

Each strict run exited 1. The crossed JS-only and Rust-only changes exactly reproduced the measured natural differences. Both same-order camera comparisons had zero changed fields. All 16 live frames across these two camera controls differed from their native full draws. This excludes the drawer walks below.

## First equal-order failure after a drawer close

With 1000 relationships, two walks in each of four fresh browsers checked the initial page mode up to page two, 14 page views and four original articles per browser. They matched all checked fields, raw table bodies, model and shape descriptions, camera and center picks on each common sequence. The same-order comparison **failed** after selecting the fan, visiting its drawer and closing it. The live frame differed by 103353 pixels on A and 103356 on B on both walks. The other eight cameras per comparison agreed. The full JS and Rust paths differ in several ways, including the optional guarded repaint after hover. The camera-only control above cannot explain this result.
