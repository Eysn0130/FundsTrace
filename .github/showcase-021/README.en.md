<p align="center"><a href="../README.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp;<strong>🇺🇸&#160;English</strong> &thinsp;<a href="README.ja.md">🇯🇵&#160;日&#8288;本&#8288;語</a> &thinsp;<a href="README.fr.md">🇫🇷&#160;Français</a> &thinsp;<a href="README.ru.md">🇷🇺&#160;Русский</a> &thinsp;<a href="README.pt-BR.md">🇧🇷&#160;Português</a> &thinsp;<a href="README.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp;<a href="README.zh-TW.md">🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</a></p>

<h1 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/title-dark.webp"><img src="assets/title.webp" width="1200" alt="循迹 FundsTrace"></picture></h1>

<p align="center"><strong>Analyze transactions and trace the flow of funds</strong><br>Combine bank statements in one graph on your PC. Ask Agent about a payment, then follow the link back to the original transactions.</p>

<p align="center"><a href="https://fundstrace.cn/"><strong>Site</strong></a> · <a href="https://fundstrace.cn/download.html"><strong>Windows</strong></a> · <a href="https://fundstrace.cn/docs.html"><strong>Guide</strong></a> · <a href="assets/panorama.mp4?raw=1"><strong>Film</strong></a></p>

<p align="center"><a href="assets/payments.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/payments-motion.webp"><img src="assets/payments.webp" alt="The full FundsTrace window. Five arrows lead into Tingxiu and five lead out. On the right, Agent lists each recipient’s amount and share." width="1200"></picture></a></p>

<p align="center"><sub>Chinese interface · Synthetic data · Scripted Agent replay<br><a href="assets/payments.webp?raw=1">See&nbsp;the&nbsp;full&nbsp;window</a> &ensp; <a href="assets/payments-motion.webp?raw=1">Play&nbsp;animation</a> &ensp; <a href="assets/analysis.mp4?raw=1">Three&nbsp;questions&nbsp;for&nbsp;Agent&nbsp;·&nbsp;54&nbsp;s</a> &ensp; <a href="film.en.md#analysis">Visual&nbsp;transcript</a></sub></p>

## Where the money went

Pick one transfer from a network of 1,024 accounts. Switch to the receiving account to see what happened before and after the money arrived.

<p align="center"><a href="assets/panorama.mp4?raw=1"><img src="assets/opening.webp" alt="Opening frame. A gold band picks out CNY 361,279.92 among rows of synthetic transfers." width="1200"></a></p>

<p align="center"><sub><a href="assets/panorama.mp4?raw=1">Watch&nbsp;the&nbsp;film&nbsp;·&nbsp;33&nbsp;s</a> &ensp; <a href="film.en.md#film">Visual&nbsp;transcript</a> &ensp; <a href="site/tracks/en/panorama.vtt?raw=1">WebVTT</a><br>A silent film combining 3D animation and footage of the Chinese app. The transactions are synthetic, the Agent conversation is scripted and the four files were prepared in advance.</sub></p>

## Ask Agent about the graph

**Which accounts received the most money?** Tingxiu paid five accounts. The top three received CNY 1,099,814.29, or 77.16% of its total payments.

On April 18, Shuangting received CNY 361,279.92 from Tingxiu. It then made 11 payments totaling CNY 522,597.86 to nine accounts.

<p align="center"><a href="assets/recipients.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/recipients-motion.webp"><img src="assets/recipients.webp" alt="Shuangting is in the center. One arrow comes in from the left and nine point to recipients. On the right, the top three totals appear alongside the source rows." width="1200"></picture></a></p>

<p align="center"><sub>The top three received CNY 306,487.27, or 58.65% of the later payments. The presenter selected the links by hand.<br><a href="assets/recipients.webp?raw=1">Full-size&nbsp;still</a> &ensp; <a href="assets/recipients-motion.webp?raw=1">Play&nbsp;animation</a> &ensp; <a href="assets/analysis.mp4?raw=1">Three&nbsp;questions&nbsp;for&nbsp;Agent&nbsp;·&nbsp;54&nbsp;s</a></sub></p>

**Largest payment or highest total?** Zhaodao received the largest single payment, CNY 99,056.67. Group the payments by account and Zhetai comes first, with two transfers totaling CNY 110,858.56.

An arrow points from the paying account to the receiving account. Select it and press Enter to see the count, total and individual transfers beside the graph. In 追踪核对, choose 明细 to check the source file, row number and original field values.

<p align="center"><a href="samples/S-1024.csv?raw=1">Full&nbsp;CSV&nbsp;·&nbsp;1,202&nbsp;transfers</a> &emsp; <a href="samples/selected.csv?raw=1">Two&nbsp;accounts&nbsp;·&nbsp;23&nbsp;transfers</a> &emsp; <a href="samples/chronology.md">Timeline&nbsp;notes</a></p>

<details>
<summary>Check the source rows</summary>

Both files use CNY. The extract keeps the original row numbers in the first column and lists the transfer between the two accounts only once.

Find TW-0418-65446 in S-1024.csv. With the header as row 1, the transfer is on row 443. Row 432 is a payment from the previous day, so it falls outside the window.

Row 443 shows a debit (支出) from Tingxiu (亭岫联运). The same transfer is a credit to Shuangting (霜亭仓储).

Add CNY 57,870.23 on row 469 to CNY 52,988.33 on row 697 to check the total received by Zhetai (柘台包装).

<p align="center"><a href="assets/folio/07.webp?raw=1"><img src="assets/folio/07.webp" alt="Zhaodao received the largest single payment. Zhetai’s two payments add up to the highest total." width="1200"></a></p>

<p align="center"><sub><a href="assets/folio/07.webp?raw=1">Compare both rankings</a></sub></p>

</details>

Timing tells you which payments to examine. You need other records to establish whether the incoming funds paid for them.

<details>
<summary>Find the same payment among 1,024 accounts</summary>

<p align="center"><a href="assets/field.webp?raw=1"><img src="assets/field.webp" alt="FundsTrace arranges 1,024 synthetic logistics accounts in concentric rings." width="1200"></a></p>

<p align="center"><sub>1,202 transfers · 1,024 accounts · 1,065 directed pairs</sub></p>

<p align="center"><a href="assets/junction.webp?raw=1"><img src="assets/junction.webp" alt="Five payers on the left and five recipients on the right surround 亭岫联运." width="1200"></a></p>

<p align="center"><sub>Follow the upper-right arrow. 亭岫联运 paid 霜亭仓储 CNY 361,279.92. Center the graph on 霜亭仓储 and the same payment comes in from the left.<br><a href="assets/relay.webp?raw=1">View the payment from the recipient’s side</a></sub></p>

</details>

Keep the graph in view while you ask the assistant to find transfers by date, check amounts or locate source records.

The model selects a query. The software calculates the amounts. The canvas query tools require a local model authorized to read the entire case. That can include transactions outside the canvas.

> The assistant starts with full permissions, including access to local files and the network. External models, plugins and MCP services may send content off your computer. Check permissions, recipients and the scope of any transfer before you enable them.

<p><a href="../../docs/case-database-tools.md">Case query permissions</a> &nbsp;·&nbsp; <a href="../../desktop/harness/policy/README.md">Assistant permissions</a></p>

## From payment graph to report

Read the findings in Word, compare rankings in the slides, check the calculations in Excel and follow both sets of accounts on the board.

<p align="center"><a href="assets/briefing-window.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/work-motion.webp"><img src="assets/briefing-window.webp" alt="Four document tabs above the workspace. The width of each band on the slide represents an amount. The Agent conversation stays on the right." width="1200"></picture></a></p>

<p align="center"><sub>All four Chinese samples were prepared by hand and opened in the FundsTrace workspace.<br><a href="assets/briefing-window.webp?raw=1">Full-size&nbsp;still</a> &ensp; <a href="assets/work-motion.webp?raw=1">Watch&nbsp;all&nbsp;four&nbsp;views</a></sub></p>

<p align="center"><a href="samples/analysis.docx?raw=1">Word&nbsp;report&nbsp;·&nbsp;8&nbsp;pages</a> &emsp; <a href="samples/concentration.pptx?raw=1">PowerPoint&nbsp;·&nbsp;10&nbsp;slides</a> &emsp; <a href="samples/transfers.xlsx?raw=1">Excel&nbsp;workbook&nbsp;·&nbsp;8&nbsp;sheets</a> &emsp; <a href="samples/connections.canvas?raw=1">Canvas&nbsp;board&nbsp;·&nbsp;35&nbsp;nodes</a></p>

<details>
<summary>View the original pages</summary>

**Word report · 8 pages** · <a href="assets/report-window.webp?raw=1">View in the workspace</a>

<p align="center"><a href="assets/folio/report.webp?raw=1"><img src="assets/folio/report.webp" alt="Report cover page. The summary identifies the top three recipients’ share, an earlier payment and supporting records still needed." width="580"></a></p>

**PowerPoint · 10 slides** · <a href="assets/briefing-window.webp?raw=1">View in the workspace</a>

<p align="center"><a href="assets/folio/04.webp?raw=1"><img src="assets/folio/04.webp" alt="Tingxiu received money from five accounts and paid five others. Wider bands mean larger amounts." width="1200"></a></p>

 - [Page 01](assets/folio/01.webp?raw=1) · Payment concentration. Three accounts received 77.16% of Tingxiu’s payments by value.
 - [Page 02](assets/folio/02.webp?raw=1) · Daily totals. April 16 leads by amount, April 21 by transaction count.
 - [Page 03](assets/folio/03.webp?raw=1) · Tingxiu ranks first and Shuangting second by combined incoming and outgoing amounts.
 - [Page 04](assets/folio/04.webp?raw=1) · Tingxiu received money from five accounts and paid five others. Wider bands mean larger amounts.
 - [Page 05](assets/folio/05.webp?raw=1) · Shuangting ranks second among five recipients with CNY 361,279.92.
 - [Page 06](assets/folio/06.webp?raw=1) · Qinlu was paid twice. Row 432 predates the incoming transfer and row 956 follows it.
 - [Page 07](assets/folio/07.webp?raw=1) · Zhaodao received the largest single payment. Zhetai’s two payments add up to the highest total.
 - [Page 08](assets/folio/08.webp?raw=1) · On the eighth payment, cumulative outflows reached CNY 380,710.07 and first exceeded the incoming amount.
 - [Page 09](assets/folio/09.webp?raw=1) · After the transfer, nine accounts received CNY 522,597.86. The top three accounted for 58.65%.
 - [Page 10](assets/folio/10.webp?raw=1) · Two different periods. Tingxiu’s payments cover the full period. Shuangting’s start after the incoming transfer.

**Excel workbook · 8 sheets** · <a href="assets/workbook-window.webp?raw=1">View in the workspace</a>

<p align="center"><a href="assets/folio/summary.webp?raw=1"><img src="assets/folio/summary.webp" alt="Workbook overview. Sections compare both accounts, payments before and after the transfer and rankings with source rows." width="1200"></a></p>

**Canvas board · 35 nodes** · <a href="assets/board-window.webp?raw=1">View in the workspace</a>

<p align="center"><a href="assets/folio/board.webp?raw=1"><img src="assets/folio/board.webp" alt="The full board separates payment arrows between the accounts from links to supporting records." width="1200"></a></p>

</details>

## Follow a Wiki citation to its source

Three links lead from Tingxiu’s transactions to slide 8. Shuangting’s running total first exceeded the incoming amount on the eighth payment after the transfer.

<p align="center"><a href="assets/references.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/references-motion.webp"><img src="assets/references.webp" alt="The knowledge graph highlights four entries, connecting the account summary to a timeline, the eighth payment and the cumulative chart." width="1200"></picture></a></p>

<p align="center"><sub>Offline, read-only view. The notes were written by hand. Lines on the knowledge graph represent citations.<br><a href="assets/references.webp?raw=1">Full-size&nbsp;still</a> &ensp; <a href="assets/references-motion.webp?raw=1">Play&nbsp;animation</a> &ensp; <a href="assets/timeline-note.webp?raw=1">Read&nbsp;the&nbsp;note</a> &ensp; <a href="assets/reference-page.webp?raw=1">See&nbsp;the&nbsp;chart&nbsp;on&nbsp;slide&nbsp;8</a></sub></p>

With the knowledge engine installed and the required models configured, search case materials and follow citations from Wiki entries.

A unique match opens the original row or cell. Otherwise, open the verified source document and check it there. The shared library provides background only. A Wiki summary is not independent evidence for its own source. <a href="../../docs/knowledge/background-lookup.md">Checking citations</a>

<details>
<summary>How citations in the knowledge base and Wiki work</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/en/wiki-dark.svg"><img src="assets/figures/en/wiki.svg" width="710" alt="Citation diagram. After checking the case library version and source location, a Wiki citation leads to the original position or the document."></picture></p>

</details>

## More ways to use FundsTrace

The following demos use different synthetic statements. Their accounts and amounts are separate from the main film.

<details>
<summary>Agent · Check charges against a statement</summary>

<p align="center"><a href="assets/conversation.mp4?raw=1"><img src="assets/north.webp" alt="The full FundsTrace window. A cyan arrow marks the selected transfers on the left. The Agent reply on the right lists both amounts, timestamps and source rows." width="1200"></a></p>

<p align="center"><sub>Chinese desktop app · Synthetic statement · Three scripted exchanges<br><a href="assets/north.webp?raw=1">Full size</a> &nbsp;·&nbsp; <a href="assets/conversation.mp4?raw=1">Watch the three exchanges · 42 s</a> &nbsp;·&nbsp; <a href="film.en.md#agent">Read the visual transcript</a></sub></p>

Add rows 8 and 11 in the statement. CNY 12,430.86 plus CNY 1,860.79 matches the final bill of CNY 14,291.65.

<p><a href="samples/北仓运费.csv?raw=1">22 transactions (CSV)</a> &nbsp;·&nbsp; <a href="samples/review.docx?raw=1">Review (Word)</a> &nbsp;·&nbsp; <a href="samples/review.canvas?raw=1">Supporting records (Canvas)</a> &nbsp;·&nbsp; <a href="samples/briefing.pptx?raw=1">Three slides (PPT)</a></p>

These samples are in Chinese. We prepared the review, board and slides from the same synthetic statement.

</details>

<details>
<summary>From a Wiki citation to the original</summary>

<p align="center"><a href="assets/library.mp4?raw=1"><img src="assets/library.webp" alt="The offline viewer shows the April freight review with two payments, a discrepancy and a list of related entries." width="1200"></a></p>

<p align="center"><sub>Does the night rate include loading? Follow the reference to the original rate sheet. The read-only offline viewer shows hand-curated entries from seven synthetic files.<br><a href="assets/library.mp4?raw=1">Follow the citation · 35 s</a> &nbsp;·&nbsp; <a href="assets/library.webp?raw=1">Full size</a> &nbsp;·&nbsp; <a href="assets/library-links.webp?raw=1">Open the knowledge graph</a> &nbsp;·&nbsp; <a href="assets/library-source.webp?raw=1">Open the rate sheet</a></sub></p>

<details>
<summary>From the April 22 dispatch to the final bill</summary>

The truck left at night. The receipt was signed the next day. Which date sets the rate?

<p align="center"><a href="assets/note-link.webp?raw=1"><img src="assets/note-link.webp" alt="The editor suggests the existing note about receipts signed after midnight." width="1200"></a></p>

<p align="center"><sub>Type <code>[[跨日</code> in the review note and select the entry on receipts signed after midnight.<br><a href="assets/note-saved.webp?raw=1">Read the saved note</a></sub></p>

This contract uses departure time. In the knowledge graph, select “查关联” to see the three links between the extra trip and the final bill.

<p align="center"><a href="assets/citations.mp4?raw=1"><img src="assets/note-path.webp" alt="Three citations connect the dispatch record, a summary of two extra trips, the review note and the final bill summary." width="1200"></a></p>

<p align="center"><sub>Arrows point from an entry to the one it cites. Edited from full-window captures. The test harness saves a synthetic note to a separate file and reads it back to check the links.<br><a href="assets/citations.mp4?raw=1">Watch the note and its citation path · 24 s</a> &nbsp;·&nbsp; <a href="assets/note-path.webp?raw=1">Full size</a> &nbsp;·&nbsp; <a href="film.en.md#notes">Read the visual transcript</a></sub></p>

</details>

</details>

<details>
<summary>From the total to the source row</summary>

<p align="center"><a href="assets/follow.mp4?raw=1"><img src="assets/trace.webp" alt="The radial menu on the arrow from the food company to the carrier highlights the option for tracing subsequent payments." width="1200"></a></p>

<p align="center"><sub>Right-click an account to see its transactions or an arrow to check subsequent payments. The destination of this CNY 12,430.86 payment is still uncertain. The yellow dot opens the records to review.<br><a href="assets/follow.mp4?raw=1">Watch the right-click workflow · 42 s</a> &nbsp;·&nbsp; <a href="assets/trace.webp?raw=1">Full size</a> &nbsp;·&nbsp; <a href="assets/inquiry.webp?raw=1">Account menu</a> &nbsp;·&nbsp; <a href="assets/outbound.webp?raw=1">Records to review</a></sub></p>

<details>
<summary>See the source row</summary>

<p align="center"><a href="assets/direction.webp?raw=1"><img src="assets/direction.webp" alt="A highlighted line in the full window corresponds to two transfers in the right panel." width="1200"></a></p>

<p align="center"><sub>Transfers in the same direction, itemized beside the graph.</sub></p>

<p align="center"><a href="assets/original.webp?raw=1"><img src="assets/original.webp" alt="The original record shows the source file, sheet, row number and debit or credit entry within the full window." width="1200"></a></p>

<p align="center"><sub>Row 8 of 北仓运费.csv shows CNY 12,430.86 for scheduled April runs, reference DZ-2604-17.</sub></p>

</details>

</details>

<details>
<summary>Who paid this account, and whom did it pay?</summary>

Double-click an account to show just its direct connections. Switch to a layered flow layout, then drag groups of accounts apart to give amounts and labels room.

<p align="center"><a href="assets/coast.mp4?raw=1"><img src="assets/coast.webp" alt="Eight accounts. Four arrows point to 岸桥配送 and three leave it. The cyan arrow leads to 翰园物流." width="1200"></a></p>

<p align="center"><sub>One account in a network of 128 synthetic accounts. Four payers sit on the left and three recipients on the right.<br><a href="assets/coast.mp4?raw=1">Watch the canvas in action · 27 s</a> &nbsp;·&nbsp; <a href="assets/coast.webp?raw=1">Full size</a> &nbsp;·&nbsp; <a href="assets/shore.webp?raw=1">See all 128 accounts</a></sub></p>

</details>

<details>
<summary>Who did both recipients pay?</summary>

FT-3917 paid FT-8046 and FT-9381. Both went on to pay FT-8603. Row 16 shows CNY 3,340.96 and row 18 shows CNY 4,240.27.

<p align="center"><a href="assets/meeting.mp4?raw=1"><img src="assets/warehouse-centre.webp" alt="The graph centres on FT-8603. Two arrows from the left show payments of CNY 3,340.96 and CNY 4,240.27. A separate arrow on the right shows outgoing payments." width="1200"></a></p>

<p align="center"><sub>Five double-clicks in the freight graph. Follow the arrows twice, then work back to FT-3917 against the direction of payment.<br><a href="assets/meeting.mp4?raw=1">Watch five double-clicks · 26 s</a> &nbsp;·&nbsp; <a href="assets/warehouse-centre.webp?raw=1">Full size</a></sub></p>

<details>
<summary>Check four arrows against the statement</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/en/fork-dark.svg"><img src="assets/figures/en/fork.svg" width="596" alt="Payment diagram in CNY. FT-3917 paid 14,291.65 to FT-8046 and 5,100.10 to FT-9381. These accounts paid 3,340.96 and 4,240.27 respectively to FT-8603."></picture></p>

<p align="center"><sub>Four payment relationships in the freight statement, in CNY. The gold ring marks the common recipient.</sub></p>

See the other three accounts &nbsp; <a href="assets/warehouse-origin.webp?raw=1">FT-3917</a> &nbsp;·&nbsp; <a href="assets/warehouse-in.webp?raw=1">FT-8046</a> &nbsp;·&nbsp; <a href="assets/warehouse-out.webp?raw=1">FT-9381</a>

</details>

A connected path alone cannot establish that the same funds moved through every account or what the payments were for.

Replay transactions in time order. A separate cycle search finds paths that return to the starting account.

<p align="center"><a href="assets/chronology.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/chronology.webp"><img src="assets/dates.webp" alt="A full-window replay adds transfers to the graph as each transaction time is reached." width="1200"></picture></a></p>

<p align="center"><sub>Replay transfers in order to see when each connection first appeared.<br><a href="assets/dates.webp?raw=1">Full-size still</a> &nbsp;·&nbsp; <a href="assets/chronology.webp?raw=1">Watch the timeline · 4.4 s</a></sub></p>

Path and cycle searches are limited by scope, hop count and a cap on results.

</details>

<details>
<summary>What goes into each export?</summary>

- PNG, PDF and interactive HTML graphs show the current view.
- Excel includes all transactions traced on this canvas, even those behind hidden lines.
- The case-wide HTML report reruns the analysis with the settings from the last successful run.

<p align="center"><a href="assets/scope.mp4?raw=1"><img src="assets/scope.webp" alt="The PNG dialog shows the filtered view with 11 of 16 accounts and 11 of 17 relationships." width="1200"></a></p>

<p align="center"><sub>The graph shows 15 transactions through May 9. Switch to Excel and the scope still includes all 22 transactions tracked on this canvas.<br><a href="assets/scope.mp4?raw=1">Compare export scopes · 25 s</a> &nbsp;·&nbsp; <a href="assets/scope.webp?raw=1">Full size</a> &nbsp;·&nbsp; <a href="assets/interval.webp?raw=1">Time window</a> &nbsp;·&nbsp; <a href="assets/workbook.webp?raw=1">Excel scope</a></sub></p>

Before sharing an export, check sensitive fields and transfers associated with hidden lines. <a href="../../docs/workspace-guide.md">Workspace guide</a>

</details>

Each canvas keeps its own account groups, notes and layout. <a href="../../docs/workspace-guide.md">Workspace guide</a>

The Chinese interface was recorded with synthetic data using the FundsTrace 0.2.1 source. Check GitHub Releases for the installer version. <a href="film.en.md">All videos and transcripts</a>

## Using FundsTrace on Windows

<p><a href="https://fundstrace.cn/download.html">Windows download guide</a> &nbsp;·&nbsp; <a href="https://github.com/Eysn0130/FundsTrace/releases/latest">Get the latest release</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/download.html#hardware">System requirements</a> &nbsp;·&nbsp; <a href="../../docs/desktop-delivery.md">Installation and upgrades</a></p>

Check the Windows x64 requirements on the official site, then choose an installer from GitHub Releases. For an unsigned installer, verify the source and checksum before running it.

Before upgrading, quit the app and back up the data directory and original files. Version 0.2.1 keeps cases in a separate <code>data-v2</code> directory. It does not automatically migrate cases from <code>data</code>.

Cases are stored locally. A <code>.fundcase</code> archive omits uploaded originals, so back up those files separately. Importing and tracing need no model. For local inference, download the models separately or import them offline. <a href="https://fundstrace.cn/docs.html#data">Data and backups</a>

## When both sides record a transfer

Bring together Excel, CSV and supported PDF statements from banks and payment providers. Check the time, account, amount and direction against the original columns.

Once you confirm that a debit and a credit represent the same transfer, FundsTrace counts it once and retains both records. Unconfirmed entries count separately. Totals stay separate by currency.

<p><a href="../../docs/import-lifecycle.md">Import and recovery</a> &nbsp;·&nbsp; <a href="../../docs/money-contract.md">Amounts and currencies</a></p>

The website has a separate practice statement with 12 synthetic transactions. Open an arrow that represents several transfers and check each one against its source row.

<p><a href="https://fundstrace.cn/docs.html#examples">Try the example</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/assets/fundstrace-synthetic.csv">Download the sample CSV</a></p>

<details>
<summary>Check your result against the sample</summary>

Import just one format. The full graph has 7 accounts and 8 directed relationships. On the arrow from SYN-C001 to SYN-F001, rows 6 and 10 total CNY 162,500.50. Across all payers, SYN-F001 received four payments totaling CNY 437,501.00.

<p><a href="../../docs/examples/harbor-path/fundstrace-synthetic.xlsx?raw=1">Same statement in XLSX</a> &nbsp;·&nbsp; <a href="../../docs/examples/harbor-path/README.md">Walkthrough and sample exports</a></p>

</details>

## When does 2+1 need another review?

Rules check what a column means, whether two records describe the same transfer and where funds went.

With 2+1 enabled, two local models independently assess eligible unresolved items with original records. If they disagree or confidence is low, DeepSeek Harness can coordinate a further review.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/en/review-dark.svg"><img src="assets/figures/en/review.svg" width="680" alt="Two local models make independent assessments. A third review is conditional. The original must still be verified."></picture></p>

FundsTrace must reread and verify the source before accepting a result. Anything still unresolved goes to manual review.

2+1 depends on the Windows build, local models and runtime settings. The 0.2.1 Windows configuration leaves isolated review off by default. <a href="../../docs/decision-acceptance.md">Review requirements</a>

## How FundsTrace runs locally

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/en/layers-dark.svg"><img src="assets/figures/en/layers.svg" width="760" alt="Architecture diagram. Electron manages the desktop and service. The interface calls a Python case service through FastAPI. DuckDB stores case data separately from source documents."></picture></p>

<p align="center"><sub>The desktop and its local data paths</sub></p>

- <a href="https://www.electronjs.org/">Electron</a> manages the windows and local Python service. <a href="https://g6.antv.antgroup.com/">G6</a> draws account relationships. <a href="https://react.dev/">React</a> powers case and import panels.
- <a href="https://fastapi.tiangolo.com/">FastAPI</a> exposes the case API. <a href="https://duckdb.org/">DuckDB</a> stores case data. <a href="https://rust-lang.org/">Rust</a> modules handle a subset of XLSX cells and encode and decode staged import data.
- <a href="https://github.com/ggml-org/llama.cpp">llama.cpp</a> runs local inference. The knowledge base uses <a href="https://github.com/Tencent/WeKnora">WeKnora</a> Lite.
- The assistant uses <a href="https://github.com/deepseek-ai/deepseek-harness">DeepSeek Harness</a> (DSH). Its canvas plugin supplies review procedures through Skills and read-only case queries through MCP.

<p><a href="../../docs/evolution.md">Architecture and evolution</a> &nbsp;·&nbsp; <a href="../../docs/api-contract.md">API contract</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">Third-party notices</a></p>

<details>
<summary>Source and documentation</summary>

<p><a href="../../design-qa.md">Design checks</a> &nbsp;·&nbsp; <a href="../../docs/performance.md">Performance test methods</a> &nbsp;·&nbsp; <a href="../../docs/brand/README.md">Brand assets</a> &nbsp;·&nbsp; <a href="../../docs/source-boundaries.md">Source and data boundaries</a> &nbsp;·&nbsp; <a href="../../CONTRIBUTING.md">Contribution guide</a></p>

**Run a synthetic preview from source**

Use a POSIX shell at the repository root with Python 3.11, Node 22.22.1 and uv. Open the local URL printed in the terminal. Press Ctrl+C to exit and clear temporary data.

~~~sh
uv venv --python 3.11
uv pip sync requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/preview_synthetic.py
~~~

</details>

## Contributing

A column mapped incorrectly? A sentence in the guide left you guessing? We welcome reports of both.

- <a href="https://github.com/Eysn0130/FundsTrace/issues">Report an issue</a> · Include your operating system, app version, steps to reproduce, expected behavior and actual result. Use the smallest synthetic input that shows the problem. Keep real statements, source documents, secrets and local data directories out of submissions.
- <a href="../../CONTRIBUTING.md">Contribution guide</a> · Before changing code, read the contribution guide and data boundaries. Keep each change focused and include relevant tests and results. External contributions require separate confirmation of the rights granted. <a href="../../docs/source-boundaries.md">Source and data boundaries</a>

Thank you to everyone who reproduces bugs, checks statement formats, improves the code or clarifies the docs.

<a href="https://github.com/Eysn0130/FundsTrace/graphs/contributors">GitHub contributors</a> &nbsp; <a href="#star-history"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/star-link-dark.svg"><img src="assets/star-link.svg" width="173" alt="View star history"></picture></a>

## License

FundsTrace is source-available under the FundsTrace Community Use and Source License 1.0. The Chinese text governs. Personal study, research and noncommercial personal analysis are free. Under the general terms, institutional trials or use, commercial use and online services for third parties require prior written permission.

Distributing a modified version requires retaining notices and publishing the complete corresponding source. Historical MIT grants, third-party rights and special grants remain in effect.

<p><a href="../../LICENSE">Chinese license with English translation</a> &nbsp;·&nbsp; <a href="../../docs/licensing.en.md">Terms and licensing contact</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">Third-party notices</a> &nbsp;·&nbsp; <a href="share.md#en">Share FundsTrace</a></p>

## Star History

<p align="center"><a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/stars-dark.svg"><img src="assets/stars.svg" width="580" alt="GitHub stars in 2026. Three on November 1, six on December 1 and seven on December 29."></picture></a></p>

<p align="center"><sub>Three public star counts. The line connects observations only. <a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date">View on Star History</a></sub></p>
