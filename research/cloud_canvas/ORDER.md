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

At 1001 the post-close frame also differed at equal order on both walks, by 11238 pixels on A and 10770 on B. Those were the only changed fields at equal order. Both walk commands exited 1 at the equal-order assertion. These frames are outside the pre-pick camera measurements in [the timing study](BOUNDARY.md).

**Across natural orders in the drawer walks.** Active counts the focused directions. Selected here means after the drawer closes. Other camera names refer to the view before the indicated pick. No page or article fields differed. The two independent projections in this 1001 test used disjoint sets of 80 directions at the fan, unlike the two projections in the earlier camera-only test. At the next camera 77 directions per arm still belonged to that fan. There were 154 changed edge paints, all off the current view. At the next mixed camera only the model's `style.selected` field differed on those original 160 keys. The current focus sets, measured shape fields and mixed bitmap agreed. A changed digest alone cannot show whether the viewer saw a difference.

| N | Visit | Active A / B | Focus Δ | MN | ME | SN | SE | Live |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1000 | 1 mixed | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1000 | 1 edge | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1000 | 1 fan | 1 / 1 | 0 | 0 | 0 | 0 | 0 | 10550 |
| 1000 | 1 fan selected | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 110087 |
| 1000 | 1 unknown | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1000 | 2 mixed | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1000 | 2 edge | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1000 | 2 fan | 1 / 1 | 0 | 0 | 0 | 0 | 0 | 10550 |
| 1000 | 2 fan selected | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 110087 |
| 1000 | 2 unknown | 0 / 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1001 | 1 mixed | 3 / 3 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1001 | 1 edge | 4 / 4 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1001 | 1 fan | 1 / 1 | 0 | 0 | 0 | 0 | 0 | 16077 |
| 1001 | 1 fan selected | 80 / 80 | 160 | 0 | 160 | 0 | 160 | 186786 |
| 1001 | 1 unknown | 80 / 80 | 154 | 0 | 160 | 0 | 154 | 0 |
| 1001 | 2 mixed | 3 / 3 | 0 | 0 | 160 | 0 | 0 | 0 |
| 1001 | 2 edge | 4 / 4 | 0 | 0 | 160 | 0 | 0 | 0 |
| 1001 | 2 fan | 1 / 1 | 0 | 0 | 160 | 0 | 0 | 16077 |
| 1001 | 2 fan selected | 80 / 80 | 160 | 0 | 160 | 0 | 160 | 186786 |
| 1001 | 2 unknown | 80 / 80 | 154 | 0 | 160 | 0 | 154 | 0 |

## Isolating the hover repaint

```bash
python -B "$R/test_fan_close.py"
python -B "$R/fan_close_lab.py" --wasm "$W" --n 1000 --size 501 --strict
python -B "$R/fan_close_lab.py" --wasm "$W" --n 1001 --size 501 --strict
```

This is a third experiment. Each run observes one natural projection sequence on full JS and replays it on three new browsers, recomputing and verifying the graph each time. The loopback document handler toggles only the existing workbench hover script for each renderer. Each arm makes a single walk. The fan close is captured before redrawing. Raw uses G6's full draw. Viewport draws with the application's visible group and reading order. Both must reproduce on a second draw, preserving all models, shape checks, camera, focus and hit evidence. The following unknown visit starts from a controlled viewport draw, so it cannot serve as a natural-order control. Later model reports also identify changed property types without logging their contents.

### Centered fan results

The first two runs isolated the difference to the hover option in these profiles. On either renderer a single guarded draw changed the selected fan bitmap after the drawer closed. Every cross-renderer comparison at the same setting matched all five views, page checks and original articles. Switching the option on each renderer reproduced the difference from full JS off to Rust on. Each strict run exited 1 because the original configurations still differ. Both full draw procedures agreed on this camera.

| Accounts | Pixels different with option changed | Live vs raw off / on | Live vs viewport off / on | Raw vs viewport |
| --- | --- | --- | --- | --- |
| 1000 | 103379 | 103379 / 0 | 103379 / 0 | 0 |
| 1001 | 17973 | 17973 / 0 | 17973 / 0 | 0 |
| 7999 | 16750 | 16750 / 0 | 16750 / 0 | 0 |
| 8000 | 13777 | 13777 / 0 | 13777 / 0 | 0 |
| 8001 | 12278 | 12278 / 0 | 12278 / 0 | 0 |

The three larger tests used the same command with `--n 7999`, `--n 8000` and `--n 8001`. In each one, the original configurations failed on the selected frame alone. Both pairs at equal settings matched across all five views, including the post-close image, the checked pages and original articles. On either renderer a single extra draw removed the difference to both full references in this centered camera. These tests each use one independent opening sequence with the first two pages where available. The full walks below do not redraw after capture.

### Camera with a local counterparty

```bash
python -B "$R/fan_close_lab.py" --wasm "$W" --n 1001 --size 501 --neighbor --strict
```

In the earlier centered dense camera, the only visible node group was the source. The application can instead bring local directions to the front when their targets are in the camera. This additional test zooms and translates the **camera only** after drawer close, bringing the source and a named counterparty to 16% and 84% of the canvas width. It moves a real pointer to the fan and away, then checks the resulting live image before redrawing. It requires the target to be in the direction set, the same visible groups in both draws and at least one changed traversal slot. The test reports failure if it cannot exercise this case.

At 1001 the additional check found a regression in the repaint option. All four arms used the same 60 node and 502 edge groups at zoom 0.65576. The viewport moved 501 edge slots compared with the visible raw order. The two reference draws differed by 7941 pixels. With the option off the live frame matched the viewport on both renderers. With the option on a single draw matched raw G6 and **differed from the viewport by 7941 pixels** on both. Switching between renderers with settings held fixed matched all six views. Switching the option on either renderer changed only two bitmaps, by 8006 pixels at the original drawer close and 7941 pixels here. The strict test exited 1. The reference draws were made only in the second camera.

The guarded repaint calls `paintWorkspaceResize`, which flushes the raw G6 canvas. The normal regional repaint and pointer path use `FundsGraphViewport.withVisibleItems`. When local target directions are present the viewport changes their temporary order for reading. A match to a raw full draw alone is therefore insufficient. Preserve the existing option for comparison and test the viewport traversal separately. Neither pixel agreement nor this control measures text legibility.

## Drawing controls across the transfer boundary

All three strict camera tests rejected the natural differences. Both same-order renderer comparisons matched before and after selection at each size. The change from A to B on JS alone and Rust alone reproduced the same fields and pixel counts as the full JS A to Rust B comparison. This includes all 12 equal-order camera pairs. Every live frame still differed from its own full draw. These tests have no page or latency samples.

Before selection, matching only the order of the G6 edge groups eliminated all full-draw pixel differences at each size. At 7999 there were no changed model fields. At 8000 and 8001 the only model differences were on two nodes and two edges. Each pair coincided with the two identities that exchanged first and passive status at initial construction. On opening there were respectively 0, 7999 and 8000 passive items per kind. By the measured camera there were none. On those keys the `style.selected` object contained or lacked shadow blur, shadow color and text-shape fields. A fill field also differed on the nodes and a line-width field on the edges. Current measured shapes, caption positions and center hits were equal. This association motivates varying only the first items at opening.

After selection, the first 80 fan links in each projection received direction detail. Those two subsets were disjoint at each size. Exactly those 160 edges changed in the measured shape description. At 7999 the change was in paint. At 8000 and 8001 it included arrow attributes and shape bounds. The 160 models changed stroke, line width, end arrow and the presence of a selection preset. The larger two sizes also changed active, inactive, disabled (`disable`) and highlight presets. No manual positions, control points, visible text, camera matrices or center picks changed. Matching both traversals left **173403, 183384 and 185209** differing pixels respectively. The model differences cannot be reduced to a painter-order difference.

The columns follow the [threshold control](#at-the-dense-direction-threshold). Each row represents a separate camera comparison of A and B from the indicated run.

| N | Camera | Focus Δ | MN | ME | SN | SE | Live | Native | Match edges | Match nodes | Match both | Reverse |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7999 | fan | 0 | 0 | 0 | 0 | 0 | 17781 | 17781 | 0 | 17781 | 0 | 17970 |
| 7999 | selected | 160 | 0 | 160 | 0 | 160 | 179330 | 179338 | 173403 | 179338 | 173403 | 179227 |
| 8000 | fan | 0 | 2 | 2 | 0 | 0 | 30709 | 30709 | 0 | 30709 | 0 | 30656 |
| 8000 | selected | 160 | 2 | 162 | 0 | 160 | 197331 | 197497 | 183384 | 197497 | 183384 | 197527 |
| 8001 | fan | 0 | 2 | 2 | 0 | 0 | 25108 | 25108 | 0 | 25108 | 0 | 24969 |
| 8001 | selected | 160 | 2 | 162 | 0 | 160 | 197180 | 197281 | 185209 | 197281 | 185209 | 197309 |

The following changes are relative to each browser’s native full draw. Traversal counts are the viewport’s group arrays. A group in this traversal need not contribute any pixels within the canvas. All 501 incident keys remained present.

| N | Camera | Traversal N / E | Moved N / E | Match edges | Match nodes | Match both | Reverse | Live vs full |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7999 | fan | 1 / 502 | 0 / 502 | 0 / 17781 | 0 / 0 | 0 / 17781 | 28039 / 28112 | 19 / 19 |
| 7999 | selected | 1 / 502 | 0 / 502 | 0 / 28535 | 0 / 0 | 0 / 28535 | 42246 / 44060 | 6125 / 6069 |
| 8000 | fan | 1 / 572 | 0 / 572 | 0 / 30709 | 0 / 0 | 0 / 30709 | 42506 / 42510 | 19 / 19 |
| 8000 | selected | 1 / 572 | 0 / 572 | 0 / 38386 | 0 / 0 | 0 / 38386 | 54967 / 54141 | 7331 / 7436 |
| 8001 | fan | 1 / 572 | 0 / 537 | 0 / 25108 | 0 / 0 | 0 / 25108 | 42542 / 42498 | 19 / 19 |
| 8001 | selected | 1 / 572 | 0 / 537 | 0 / 32131 | 0 / 0 | 0 / 32131 | 53694 / 53828 | 7365 / 7343 |

## Full crossed page walks

```bash
for n in 7999 8000 8001
do
  python -B "$R/focus_order_lab.py" --wasm "$W" --n "$n" --size 501 --strict --all-pages
done
```

If the shell stops on a strict failure, run each size as an individual command. For each size the four fresh browsers each complete two full walks. That is 632 page views, 28088 row appearances and 16 original articles **per size**. Every publication is checked against declared membership and values. The crossed comparisons also cover all published row fields and rendered table bodies. This is an untimed observation, independent of the 20-walk profiles in [the latency report](BOUNDARY.md).

At 7999, 8000 and 8001 all those page and original comparisons matched. All three strict tests failed on each equal-order comparison. Of ten paired cameras within an order, only the selected fan images after each drawer close differed. Before selection the live difference across the two natural sequences was identical on both walks in all three cross-order comparisons. After close, that difference depended on which renderer was used. The following columns are pixels per walk, with Before taken before selecting the fan and the other columns after drawer close.

| N | Before | A JS to B Rust | JS A to B | Rust A to B | A JS to A Rust | B JS to B Rust |
| --- | --- | --- | --- | --- | --- | --- |
| 7999 | 13598 | 179423 | 176682 | 173618 | 30648 | 16916 |
| 8000 | 10579 | 200232 | 201874 | 183382 | 79157 | 13152 |
| 8001 | 16263 | 193396 | 190937 | 190897 | 11163 | 13854 |

The model and shape counts below compare JS A against Rust B. They also reproduce on JS A against JS B and Rust A against Rust B. The labels use the [same definitions as the earlier controls](#at-the-dense-direction-threshold). Fan A and B count active fan directions. The last column counts differing pixels in the live canvas. Other fields include different projection and G6 group order at every camera.

| N | Visit | MN | ME | SN | SE | Fan A | Fan B | Focus Δ | Pixels |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7999 | 1 mixed | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 7999 | 1 edge | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 7999 | 1 fan | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 13598 |
| 7999 | 1 fan selected | 0 | 160 | 0 | 160 | 80 | 80 | 160 | 179423 |
| 7999 | 1 unknown | 0 | 160 | 0 | 154 | 77 | 77 | 154 | 0 |
| 7999 | 2 mixed | 0 | 160 | 0 | 0 | 0 | 0 | 0 | 0 |
| 7999 | 2 edge | 0 | 160 | 0 | 0 | 0 | 0 | 0 | 0 |
| 7999 | 2 fan | 0 | 160 | 0 | 0 | 0 | 0 | 0 | 13598 |
| 7999 | 2 fan selected | 0 | 160 | 0 | 160 | 80 | 80 | 160 | 179423 |
| 7999 | 2 unknown | 0 | 160 | 0 | 154 | 77 | 77 | 154 | 0 |
| 8000 | 1 mixed | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 0 |
| 8000 | 1 edge | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 0 |
| 8000 | 1 fan | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 10579 |
| 8000 | 1 fan selected | 2 | 162 | 0 | 160 | 80 | 80 | 160 | 200232 |
| 8000 | 1 unknown | 2 | 162 | 0 | 154 | 77 | 77 | 154 | 0 |
| 8000 | 2 mixed | 2 | 162 | 0 | 0 | 0 | 0 | 0 | 0 |
| 8000 | 2 edge | 2 | 162 | 0 | 0 | 0 | 0 | 0 | 0 |
| 8000 | 2 fan | 2 | 162 | 0 | 0 | 0 | 0 | 0 | 10579 |
| 8000 | 2 fan selected | 2 | 162 | 0 | 160 | 80 | 80 | 160 | 200232 |
| 8000 | 2 unknown | 2 | 162 | 0 | 154 | 77 | 77 | 154 | 0 |
| 8001 | 1 mixed | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 0 |
| 8001 | 1 edge | 2 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| 8001 | 1 fan | 2 | 1 | 0 | 0 | 0 | 0 | 0 | 16263 |
| 8001 | 1 fan selected | 2 | 160 | 0 | 160 | 80 | 80 | 160 | 193396 |
| 8001 | 1 unknown | 2 | 160 | 0 | 154 | 77 | 77 | 154 | 0 |
| 8001 | 2 mixed | 2 | 160 | 0 | 0 | 0 | 0 | 0 | 0 |
| 8001 | 2 edge | 2 | 160 | 0 | 0 | 0 | 0 | 0 | 0 |
| 8001 | 2 fan | 2 | 160 | 0 | 0 | 0 | 0 | 0 | 16263 |
| 8001 | 2 fan selected | 2 | 160 | 0 | 160 | 80 | 80 | 160 | 193396 |
| 8001 | 2 unknown | 2 | 160 | 0 | 154 | 77 | 77 | 154 | 0 |

With selection held after fan close, 77 directions in each order were still active at the unknown camera, giving 154 changed fan shape descriptions. The unknown account itself acquired no edge. The next mixed account visit had no changed shape descriptions or pixels. A `style.selected` object was still present on one side and absent on the other on 160 fan links. At 8000 this also applied to the active, inactive, disable and highlight presets, in addition to the four initial model differences. Those model differences survived the return to a common focus set.

At 8001 only one edge differed by the first aggregate-edge camera, down from two at the opening mixed view. At fan close one of the two initial keys belonged to the set of changed fan items. The 160 model differences now coincided exactly with those 160 fan keys. At the second mixed visit, the same 160 keys still differed on the five state presets. No change remained in the measured edge shapes. The 8000 and 8001 results show why the number of changed models cannot be predicted by summing the number of initially different keys and the number of changed directions.

## Exchanging only two items at opening

```bash
python -B "$R/test_focus_order.py"
python -B "$R/focus_order_lab.py" --wasm "$W" --n 8000 --size 501 --paint-order --swap first --strict
python -B "$R/focus_order_lab.py" --wasm "$W" --n 8000 --size 501 --paint-order --swap later --strict
```

The common opening order places three synthetic background nodes and three consecutive directed ring links first. The second projection exchanges either positions 1 and 2 or positions 2 and 3 in both groups. The test checks the actual first G6 keys, unchanged membership and every row's position, and requires identical projections and order for the removal and restoration. The same two renderers cross both sequences and use the camera-only controls. The hypothesis is that changing the first native example affects local style fields even with a common order on both edits. The negative control leaves that example fixed.

The unmodified G6 setup in `static/app.js` enables compact items only at or above 8000 accounts, subject to label, type and other eligibility checks. In `static/graph-scene.js`, `install` hands the first eligible item of each kind to the native controller. It uses that item as the example for subsequent passive items. The first positions in this test hold eligible background items.

At 8000, exchanging the first positions changed exactly two node and two edge models in both fan views. In both groups, 7999 of 8000 items were passive at opening. The passive sets differed on exactly the two first identities. After preparation and the two membership edits both sets were empty in each group. The four changed models retained different selection presets. For the two nodes these were fill, shadow blur, shadow color and the text shape. For the two edges line width took the place of fill. Each field was present on just one side per identity and the direction reversed on the other identity. Neither edge participated in the active directions.

Exchanging positions 2 and 3 instead changed G6 group order but left every checked model and shape identical. In both tests the visible traversal was unchanged, with one node and 572 edges. The same 80 directions were active after selection. Each pair of equal-order renderers agreed throughout. Across orders both renderers reproduced the same effects. Each strict command exited 1. Even when live pixels agreed between arms, **all 16 live frames differed from their own full draws**. The two commands have independent starting projections.

MN / ME counts differing node and edge models at either camera. Focus Δ counts direction keys that differ between orders. Live Δ counts pixels that differ between orders. The last two columns compare each arm with its own full draw at native order. The numbers in each of the last four columns are before / after selection.

| N | Opening exchange | G6 order Δ | MN / ME | Focus Δ | Live Δ | Live vs full | Reversed vs full |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 8000 | first | yes | 2 / 2 | 0 / 0 | 0 / 0 | 19 / 7245 | 42533 / 54001 |
| 8000 | later | yes | 0 / 0 | 0 / 0 | 0 / 0 | 19 / 7463 | 42520 / 54770 |

### Opening identities on either side of 8000

Repeat both `--swap` commands with `--n 7999` and then `--n 8001`. At 7999 the first-identity test found zero passive nodes and edges both initially and after editing. At opening the first identities differed in both groups. After the two edits the first identities agreed again, although the global G6 ordering differed. Neither exchange changed any model in the two measured views.

At 8001 the first exchange reproduced the **same four model differences** as 8000, including field names, types and which identities had been passive. There were 8000 passive nodes and 8000 passive edges at opening and none when observed after editing. In each group the two first identities initially differed in passive status. The later exchange changed only the overall G6 order. The node and edge exchanges were made together. These results do not isolate either exchange on its own.

All four strict runs failed. The visible traversal of one node and 502 or 572 edges was unchanged within each test. All equal-order camera pairs matched, and changing the renderer while holding the exchange fixed preserved every observed difference. The live images differed from their own full draws on all 32 frames. The four tests are independent. Fields and units are as above.

| N | Opening exchange | G6 order Δ | MN / ME | Focus Δ | Live Δ | Live vs full | Reversed vs full |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 7999 | first | yes | 0 / 0 | 0 / 0 | 0 / 0 | 19 / 6063 | 28093 / 42502 |
| 7999 | later | yes | 0 / 0 | 0 / 0 | 0 / 0 | 19 / 5993 | 28112 / 43777 |
| 8001 | first | yes | 2 / 2 | 0 / 0 | 0 / 0 | 19 / 7322 | 42507 / 52882 |
| 8001 | later | yes | 0 / 0 | 0 / 0 | 0 / 0 | 19 / 7305 | 42515 / 54981 |
