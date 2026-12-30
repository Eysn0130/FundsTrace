<a name="en"></a>
<p align="center"><a name="zh-cn" href="film.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp; <strong>🇺🇸&#160;English</strong> &thinsp; <a name="ja" href="film.ja.md">🇯🇵&#160;日&#8288;本&#8288;語</a> &thinsp; <a name="fr" href="film.fr.md">🇫🇷&#160;Français</a> &thinsp; <a name="ru" href="film.ru.md">🇷🇺&#160;Русский</a> &thinsp; <a name="pt-br" href="film.pt-BR.md">🇧🇷&#160;Português</a> &thinsp; <a name="ko" href="film.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp; <a name="zh-tw" href="film.zh-TW.md">🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</a></p>

# FundsTrace films and walkthroughs

[Back to FundsTrace](README.en.md) · [User guide](https://fundstrace.cn/docs.html)

[Brand film](#film) · [Payments](#analysis) · [Charges](#agent) · [Library](#library) · [Notes](#notes) · [Trace](#trace) · [Canvas](#coast) · [Payee](#meeting) · [Export](#export) · [Timeline](#time)

All videos are silent. The walkthroughs use synthetic data. Some sequences have been edited or retimed. The Chinese interface was recorded with synthetic data using the FundsTrace 0.2.1 source. Check GitHub Releases for the installer version.

<a name="film"></a>

## Where the money went

[Watch the film · 33 s](assets/panorama.mp4?raw=1) · [Full-size still](assets/panorama.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/panorama.vtt?raw=1)

Pick one transfer from a network of 1,024 accounts. Switch to the receiving account to see what happened before and after the money arrived.

A silent film combining 3D animation and footage of the Chinese app. The transactions are synthetic, the Agent conversation is scripted and the four files were prepared in advance.

<p align="center"><a href="assets/panorama.mp4?raw=1"><img src="assets/panorama.webp" alt="Film poster. Bands of transactions encircle the FundsTrace window, with the account graph on the left and Agent’s breakdown on the right." width="1200"></a></p>

- `00:00` A gold band marks CNY 361,279.92. The camera pulls back from 1,202 synthetic transfers to a graph of 1,024 accounts in FundsTrace.
- `00:04` Five accounts on the left pay Tingxiu (亭岫联运). Five on the right receive payments from it. A question about the largest recipients appears in the Agent panel.
- `00:08` The scripted reply lists all five recipients. The top three received CNY 1,099,814.29, or 77.16% of Tingxiu’s payments.
- `00:12` Selecting the report in the sidebar opens a Word document in the workspace. The conversation stays visible on the right.
- `00:15` On slide 4, wider bands represent larger payments. The workbook shows money in and out for the same accounts.
- `00:18` The board separates two groups of payments. An offline Wiki note marks the moment Shuangting (霜亭仓储) received CNY 361,279.92.
- `00:21` The knowledge graph links Tingxiu’s transactions to Shuangting’s timeline, then to payment eight and the chart of cumulative payments in the slides.
- `00:24` Back on the account graph, the April 17 payment on row 432 predates the receipt on row 443. The analyst has selected that receipt and the next 11 payments by hand.
- `00:27` The top three recipients by total are highlighted in turn. They received 58.65% of the later payments. Timing alone cannot tell us where the money came from.
- `00:31` Light passes over the icon and the name 循迹 FundsTrace.

<a name="analysis"></a>

## Ask Agent about the graph

[Three questions for Agent · 54 s](assets/analysis.mp4?raw=1) · [Full-size still](assets/payments.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/analysis.vtt?raw=1)

Start with the payer, switch to the recipient, then group 11 later payments by account. The conversation is scripted. The presenter switches views manually. The timing does not measure model speed.

- `00:00` A cyan arrow on the left points from Tingxiu (亭岫联运) to Shuangting (霜亭仓储). The first question appears on the right. The full window stays in view during the scripted replay.
- `00:04` Tingxiu paid five accounts in this period. The first question asks Agent to rank them by amount received.
- `00:07` The reply lists Yingquan, Shuangting, Hanhe, Tanhe and Shuotang in descending order. The first three received CNY 1,099,814.29 in total.
- `00:11` From April 7 to 28, Tingxiu paid out CNY 1,425,369.34. The top three recipients account for 77.16% of that amount.
- `00:16` The second question turns to Shuangting. Did every outgoing payment follow the transfer from Tingxiu?
- `00:20` Shuangting paid Qinlu CNY 50,918.16 on April 17, then received CNY 361,279.92 the next day. See rows 432 and 443.
- `00:24` After the receipt at 08:26:36 on April 18, Shuangting made 11 payments totaling CNY 522,597.86. This excludes the previous day’s payment.
- `00:28` The third question asks Agent to group the 11 payments by recipient account and list the top three totals with their source rows.
- `00:33` Of the nine recipients, Zhetai, Zhaodao and Shawan received CNY 306,487.27 in total. That’s 58.65% of the 11 later payments.
- `00:37` Zhetai received CNY 57,870.23 and CNY 52,988.33, adding up to CNY 110,858.56. See rows 469 and 697.
- `00:40` The header counts as row 1 in S-1024.csv. It takes more evidence to establish whether Shuangting used the funds from Tingxiu for those payments.
- `00:46` The graph switches to the analyst’s selection. Cyan lines point in turn to Zhetai, Zhaodao and Shawan. The latter two payments are on rows 510 and 536.
- `00:51` All three accounts are selected. The amounts and row numbers on the right can be checked against the original transactions.

The following demos use different synthetic statements. Their accounts and amounts are separate from the main film.

<a name="agent"></a>

## Agent · Check charges against a statement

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
