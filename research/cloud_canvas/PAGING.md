# Opening a drawer and paging in the same synthetic case

Use the build and isolated environment in [the workbench instructions](README.md). Run one size at a time and keep all output under the temporary directory.

```bash
for n in 7999 8000 8001
do
  python -B "$R/ledger_perf_lab.py" --wasm "$W" --n "$n" --size 501 --rounds 10 --blocks 2 > "$RUN/page-$n"
done
python -B "$R/ledger_report.py" "$RUN/page-7999" "$RUN/page-8000" "$RUN/page-8001" --strict
```

Both arms use G6 4.8.19, the application’s live reads, the same exact-ID decoder and the corrected pager. The control uses the original graph, full JS index and renderer. The candidate enables the combined research workbench. The original production edge drawer’s 500-row limit is a separate failure. Measuring it as though it had completed a 501-row walk would give a misleading comparison.

For each size the same loopback backend serves every profile. Each fresh browser runs alone. The native control runs first in the first block and second in the next. These are warm repeated interactions within each profile. Before collecting input timings both arms remove and restore the same tracked payment through the editor. They use the same manual positions. The camera focuses on the requested item before timing begins. Every cycle uses a trusted click on the real G6 pick, then Enter on the focused graph container, the original inspect command. The tester requires the selection and correct live page, followed by two more animation frames. A page action uses the visible controls. Open time starts at Enter. Pick through open includes the intervening test-driver work. The two values must not be added.

The five-account terminal fixture includes one-sided payments and the two unknown-direction source records. Imported statements add an aggregate edge and a fan with one peer per payment. A disjoint synthetic ring and four links bring both accounts and relationships to the selected size. Each of the mixed account, aggregate edge and fan has 501 observations. The first round of every profile walks every observation and event page and all incident pages of the fan, with each ID checked against the generator. Later rounds repeat the same opening and next-page tasks, giving separate samples for the common operation. These later samples measure those actions only. Every round opens both actual unknown originals and checks the ordered cells and physical rows.

The report uses nearest-rank p95. Queue is first trusted input to the capture listener. Gap is the largest observed animation-frame interval during an action. Event Timing covers only delivered interaction entries above the browser reporting threshold. Missing entries stay missing. The independent RSS sampler observes the runner with its server and the browser process group. Process sums can double-count shared pages and miss short peaks. Peaks include setup and verification. Collected heap and listener changes use the first and last snapshots in each profile.

Compare the complete graph and live models, canonical page contents and natural sequences, visible captions, screen positions, center owners, paint order, camera and bitmap. In the dense fan several paths can share a pixel. Report visible label collisions, overlap with controls and missed center picks. Passing membership checks does not establish visual parity or a performance improvement.

## First pilot and failure control

The initial run used `--n 80 --size 51 --rounds 1 --blocks 1`. It exercised 80 nodes and 80 relationships, 181 tracked observations, four selections, four openings, both unknown originals and 32 sample records per arm including combined times. All pages passed the independent ID and field checks. The graphs, model rows, four bitmaps, visible text, positions, center owners and camera matched. Each profile reported one clipped label at the aggregate edge camera and one overlap with a control in the fan. Both reported 13 px minimum text and no incorrect center owner in these views.

The strict report exited 1 with **nine differences**. The server and G6 orders changed at all four cameras. The fan pages differed as a group. Further comparison found equal complete contents in all three fan views. The relationship and observation sequences differed. Event order matched. The first implementation takes the incident sequence directly from the graph, so the same next-page gesture could show different source IDs. This remains a failed comparison. The physical scene must retain application draw order, including nondeterministic changes. The next test concerns only the separate drawer order.

| Control | Mixed open ms | Aggregate open ms | Fan open ms | Unknown open ms | Worst frame gap ms | Combined sampled peak MiB |
|---|---:|---:|---:|---:|---:|---:|
| Full JS with pager | 3891.5 | 1411.6 | 3604.3 | 4763.1 | 189.9 | 1221.17 |
| Rust with pager | 3922.6 | 1239.2 | 3101.8 | 5292.4 | 143.9 | 1237.39 |

Each opening is a **single observation**. The pilot does not support a p95 or speed claim. The peak sampler had gaps up to 249.3 and 263.9 ms respectively. Both profiles ended with 13 more listeners than before the first drawer. Collected heap rose 1.88 and 1.83 MiB respectively. Longer runs are needed to distinguish initial setup costs from persistent growth.
