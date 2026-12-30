<a name="en"></a>
<p align="center"><a name="zh-cn" href="film.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp; <strong>🇺🇸&#160;English</strong> &thinsp; <a name="ja" href="film.ja.md">🇯🇵&#160;日&#8288;本&#8288;語</a> &thinsp; <a name="fr" href="film.fr.md">🇫🇷&#160;Français</a> &thinsp; <a name="ru" href="film.ru.md">🇷🇺&#160;Русский</a> &thinsp; <a name="pt-br" href="film.pt-BR.md">🇧🇷&#160;Português</a> &thinsp; <a name="ko" href="film.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp; <a name="zh-tw" href="film.zh-TW.md">🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</a></p>

# FundsTrace films and walkthroughs

[Back to FundsTrace](README.en.md) · [User guide](https://fundstrace.cn/docs.html)

[Brand film](#film) · [Agent](#agent) · [Library](#library) · [Notes](#notes) · [Trace](#trace) · [Canvas](#coast) · [Payee](#meeting) · [Export](#export) · [Timeline](#time)

All videos are silent. The walkthroughs use synthetic data. Some sequences have been edited or retimed. The Chinese interface was recorded with synthetic data using the FundsTrace 0.2.1 source. Check GitHub Releases for the installer version.

<a name="film"></a>

## Row Eight

[Watch Row Eight · 42 s](assets/fundstrace.mp4?raw=1) · [Full-size still](assets/premiere.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/fundstrace.vtt?raw=1)

From a network of 1,024 accounts, the film cuts to a separate freight bill. Which two dispatch slips explain the extra CNY 320 in the draft?

A silent film with 3D animation and footage of the Chinese interface. Both datasets are synthetic. The conversation is scripted. The report, board and slides were prepared in advance.

- `00:00` A gold edge marks CNY 361,279.92. The camera moves through 1,202 synthetic transactions into the FundsTrace graph.
- `00:03` From a graph of 1,024 accounts, the film picks out the recipient, TW-12583, then the payer, TW-40244. CNY 361,279.92 stays in the centre of both views.
- `00:06` A separate case opens. The question in the Agent panel asks why the draft freight bill for April was CNY 320 too high.
- `00:09` A scripted reply plays back. The trucks left at night on April 22 and 27. The night rate included handling, yet the draft added CNY 160 twice.
- `00:12` The final bill matches the payments. Row 8 shows CNY 12,430.86 and row 11 shows CNY 1,860.79, a total of CNY 14,291.65.
- `00:14` A third prompt requests a review. The reply lists its sources and limits the finding to these two payments.
- `00:17` The camera moves from the reply to a prepared Word memo. It records the extra charge in the draft and the final CNY 14,291.65.
- `00:19` On the Canvas board, lines connect the total to rates, dispatch records and payments.
- `00:22` Three prepared slides show the difference, the two departure times and the amount paid.
- `00:25` A link in the Wiki note leads to a method for checking overnight deliveries. Here the departure time determines the rate.
- `00:28` Three links on the knowledge graph lead from the April 22 dispatch through the two-trip summary and the review note to the final bill summary.
- `00:30` Back on the freight graph, a double-click on FT-3917 leaves just this account and its five direct neighbours on screen.
- `00:32` Two more double-clicks focus on FT-8046, then FT-8603. Both FT-8046 and FT-9381 paid FT-8603. The graph alone cannot tell us which receipts funded those payments.
- `00:35` We return to the freight statement. A gold glint travels along the glass as 22 pages fan out, one per synthetic transaction.
- `00:38` A lens magnifies row 08, dated May 7 at 17:34:31. The amount is CNY 12,430.86.
- `00:40` The icon and the name 循迹 FundsTrace remain on a dark background.

<a name="agent"></a>

## Ask the Agent

[Watch the three exchanges · 42 s](assets/conversation.mp4?raw=1) · [Full-size still](assets/north.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/conversation.vtt?raw=1)

Recorded in the Chinese desktop app with synthetic records. The three exchanges are scripted and replayed in chunks. Timings do not measure model speed.

- `00:00` A payment graph fills the left pane. A scripted, three-turn exchange plays on the right.
- `00:04` The first reply identifies two freight payments totaling CNY 14,291.65.
- `00:09` Row 8 shows CNY 12,430.86. Row 11 shows CNY 1,860.79.
- `00:14` The draft lists CNY 14,611.65, which is CNY 320 more than was paid.
- `00:19` Two handling charges would explain the gap. Check the departure times and the final bill.
- `00:26` The user adds dispatch records. Both April 22 and April 27 trips left after 22:00.
- `00:31` The night rate included handling on both trips. The final bill deducted CNY 320.
- `00:36` The review lists supporting documents. It covers just these two payments. Other months and refunds were not checked.

<a name="library"></a>

## From a Wiki citation to the original

[Follow the citation · 35 s](assets/library.mp4?raw=1) · [Full-size still](assets/library.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/library.vtt?raw=1)

Does the night rate include loading? Follow the reference to the original rate sheet. The read-only offline viewer shows hand-curated entries from seven synthetic files.

- `00:00` The offline reader opens an April review note with citations to seven synthetic documents.
- `00:07` The knowledge graph shows entries linked directly to the note.
- `00:11` Back in the note, a link opens the freight pricing terms.
- `00:16` Selecting the night rate and handling clause shows the source excerpt on the right.
- `00:23` The view switches from the excerpt to the original page and zooms in on the clause.
- `00:28` The CNY 745 rate per trip covers handling from 22:00 to 05:00 the next day.

<a name="notes"></a>

## From the April 22 dispatch to the final bill

[Watch the note and its citation path · 24 s](assets/citations.mp4?raw=1) · [Full-size still](assets/note-path.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/citations.vtt?raw=1)

Edited from full-window captures. The test harness saves a synthetic note to a separate file and reads it back to check the links.

- `00:00` The receiver signed after midnight. Which date sets the rate? Open the April freight review note.
- `00:03` Under the section on overnight deliveries, record that the night rate for this trip depends on departure time.
- `00:06` Type “[[跨日” and select the suggested note on checking a receipt dated the next day.
- `00:09` Preview the note. The test harness saves it to a separate file and reads it back. The link remains at the end.
- `00:12` In the knowledge graph, search for a connection from the April 22 dispatch to the final bill’s summary.
- `00:16` Three citations connect them through the two-trip summary and the April freight review note.
- `00:20` Open the dispatch again. The truck left at 22:18 on April 22. The receiver signed at 00:26 on April 23. The CNY 745 fare plus CNY 184.65 in tolls comes to CNY 929.65.

<a name="trace"></a>

## From the total to the source row

[Watch the right-click workflow · 42 s](assets/follow.mp4?raw=1) · [Full-size still](assets/trace.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/follow.vtt?raw=1)

- `00:00` Right-click the receiving account to view transactions.
- `00:05` Account FT-8046 shows two credits and three debits.
- `00:11` Close the left pane. Right-click the transfer edge and choose 去向 to trace outgoing payments.
- `00:16` The edge represents two payments. Select CNY 12,430.86 on May 7.
- `00:22` Set this transfer as the starting point and return to the graph.
- `00:27` The onward path is uncertain. A yellow dot opens two items for review.
- `00:32` Open the trace review panel, then the details for the original record.
- `00:38` Row 8 in 北仓运费.csv matches the starting amount.

<a name="coast"></a>

## Who paid this account, and whom did it pay?

[Watch the canvas in action · 27 s](assets/coast.mp4?raw=1) · [Full-size still](assets/coast.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/coast.vtt?raw=1)

- `00:00` The canvas shows 128 synthetic accounts and 134 directed links.
- `00:05` Zoom in on 岸桥配送. Double-click to isolate the accounts it transacts with directly.
- `00:10` Eight accounts and seven links remain. Switch to the layered funds-flow layout.
- `00:14` Four accounts pay this account. It pays three others.
- `00:19` Hold Ctrl to select several accounts, then drag them together.
- `00:23` A cyan arrow marks CNY 78,473.64 paid to 翰园物流.

<a name="meeting"></a>

## Who did both recipients pay?

[Watch five double-clicks · 26 s](assets/meeting.mp4?raw=1) · [Full-size still](assets/warehouse-centre.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/meeting.vtt?raw=1)

- `00:00` The freight graph starts with 16 synthetic accounts and 17 directed relationships. Double-click FT-3917.
- `00:03` Five other accounts remain. FT-3917 paid CNY 14,291.65 to FT-8046 and CNY 5,100.10 to FT-9381. Double-click FT-8046.
- `00:08` Four accounts surround the first payment, including FT-8046. Row 16 shows its payment of CNY 3,340.96 to FT-8603 on May 9. Double-click FT-8603.
- `00:12` Two arrows enter FT-8603 from the left. The second comes from FT-9381. Its payment of CNY 4,240.27 on May 11 is in row 18. Trace that arrow back.
- `00:17` Double-click FT-9381. The view now has five accounts. At the upper left, FT-3917 also paid this account. Double-click FT-3917 again.
- `00:23` The original six accounts reappear. Both recipients paid FT-8603. The links alone cannot establish that they passed on money received from FT-3917.

<a name="export"></a>

## What goes into each export?

[Compare export scopes · 25 s](assets/scope.mp4?raw=1) · [Full-size still](assets/scope.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/scope.vtt?raw=1)

- `00:00` Set the time window to end on May 9 at 23:59:59.
- `00:05` The graph now shows 11 accounts, 11 links and 15 transactions.
- `00:10` Open the export panel. PNG includes only what's visible.
- `00:15` Interactive HTML and PDF also use the current view.
- `00:20` Excel covers all 22 transactions tracked on this canvas.

<a name="time"></a>

## Timeline

[Watch the timeline · 4.4 s](assets/chronology.webp?raw=1) · [Full-size still](assets/dates.webp?raw=1)

- `00:00` All 22 transactions play in time order. Each transfer appears when the timeline reaches it.

[Back to FundsTrace](README.en.md) · [Website](https://fundstrace.cn/)
