<p align="center"><a href="../README.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp;<a href="README.en.md">🇺🇸&#160;English</a> &thinsp;<a href="README.ja.md">🇯🇵&#160;日&#8288;本&#8288;語</a> &thinsp;<a href="README.fr.md">🇫🇷&#160;Français</a> &thinsp;<a href="README.ru.md">🇷🇺&#160;Русский</a> &thinsp;<a href="README.pt-BR.md">🇧🇷&#160;Português</a> &thinsp;<a href="README.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp;<strong>🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</strong></p>

<h1 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/title-dark.webp"><img src="assets/title.webp" width="1200" alt="循迹 FundsTrace"></picture></h1>

<p align="center"><strong>資金資料分析與流向追蹤</strong><br>在本機將多份交易明細匯成一張資金圖。向 Agent 提問，再沿著連線逐筆核對原始紀錄。</p>

<p align="center"><a href="https://fundstrace.cn/"><strong>官&#8288;網</strong></a> · <a href="https://fundstrace.cn/download.html"><strong>Windows&nbsp;版</strong></a> · <a href="https://fundstrace.cn/docs.html"><strong>指&#8288;南</strong></a> · <a href="assets/panorama.mp4?raw=1"><strong>短&#8288;片</strong></a></p>

<p align="center"><a href="assets/payments.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/payments-motion.webp"><img src="assets/payments.webp" alt="循迹 FundsTrace 完整視窗。左側有五個箭頭指向亭岫聯運，另五個從它出發。右側 Agent 回覆列出五個收款帳戶的金額與占比。" width="1200"></picture></a></p>

<p align="center"><sub>簡中介面實錄 · 模擬交易 · Agent 對話依腳本重播<br><a href="assets/payments.webp?raw=1">看&#8288;完&#8288;整&#8288;視&#8288;窗</a> &ensp; <a href="assets/payments-motion.webp?raw=1">播&#8288;放&#8288;動&#8288;圖</a> &ensp; <a href="assets/analysis.mp4?raw=1">看&#8288;三&#8288;輪&#8288;問&#8288;答&nbsp;·&nbsp;54&nbsp;秒</a> &ensp; <a href="film.zh-TW.md#analysis">逐&#8288;鏡&#8288;說&#8288;明</a></sub></p>

## 資金的去向

從 1,024 個帳戶中選取一筆轉帳。切換到收款方，看看入帳前後有哪些交易。

<p align="center"><a href="assets/panorama.mp4?raw=1"><img src="assets/opening.webp" alt="影片首幀。模擬交易紀錄中，一道金色光帶標出人民幣 361,279.92 元。" width="1200"></a></p>

<p align="center"><sub><a href="assets/panorama.mp4?raw=1">看《&#8288;資&#8288;金&#8288;的&#8288;去&#8288;向&#8288;》&nbsp;·&nbsp;33&nbsp;秒</a> &ensp; <a href="film.zh-TW.md#film">逐&#8288;鏡&#8288;說&#8288;明</a> &ensp; <a href="site/tracks/zh-TW/panorama.vtt?raw=1">WebVTT</a><br>無聲短片，結合 3D 動畫與簡體中文介面實錄。交易均為模擬資料，Agent 對話依腳本重播，四份檔案均預先編製。</sub></p>

## 在資金圖旁繼續問 Agent

**款項主要付給哪些帳戶？** 亭岫聯運付款給五個帳戶，前三戶共收到 1,099,814.29 元，占總支出的 77.16%。

4 月 18 日，霜亭倉儲收到亭岫聯運匯入的 361,279.92 元。之後分 11 筆付給 9 個帳戶，共 522,597.86 元。

<p align="center"><a href="assets/recipients.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/recipients-motion.webp"><img src="assets/recipients.webp" alt="霜亭倉儲在中央，左側一個箭頭表示匯入款項，另有九個箭頭通往收款帳戶。右側列出前三戶的收款總額與來源檔列號。" width="1200"></picture></a></p>

<p align="center"><sub>前三戶共收到 306,487.27 元，占後續支出的 58.65%。連線由示範者手動選取。<br><a href="assets/recipients.webp?raw=1">靜&#8288;態&#8288;原&#8288;圖</a> &ensp; <a href="assets/recipients-motion.webp?raw=1">播&#8288;放&#8288;動&#8288;圖</a> &ensp; <a href="assets/analysis.mp4?raw=1">看&#8288;三&#8288;輪&#8288;問&#8288;答&nbsp;·&nbsp;54&nbsp;秒</a></sub></p>

**逐筆比較，還是依帳戶加總？** 單筆收款最高的是照島運輸，收到 99,056.67 元。依帳戶加總後，柘台包裝排到第一，兩筆共收到 110,858.56 元。

箭頭從付款帳戶指向收款帳戶。選取連線並按 Enter，就能在圖旁查看筆數、總額與各筆明細。從「追踪核对」開啟「明细」，即可核對原始檔名、列號和欄位值。

<p align="center"><a href="samples/S-1024.csv?raw=1">完&#8288;整&#8288;明&#8288;細&nbsp;·&nbsp;1,202&nbsp;筆</a> &emsp; <a href="samples/selected.csv?raw=1">兩&#8288;個&#8288;帳&#8288;戶&#8288;摘&#8288;錄&nbsp;·&nbsp;23&nbsp;筆</a> &emsp; <a href="samples/chronology.md">收&#8288;付&#8288;順&#8288;序&#8288;筆&#8288;記</a></p>

<details>
<summary>核對原始交易明細</summary>

原表與摘錄都以人民幣元計。摘錄第一欄保留原表列號，兩個帳戶之間的轉帳只列一次。

在 S-1024.csv 搜尋 TW-0418-65446。欄位名稱算第 1 列，這筆入帳在第 443 列。第 432 列的付款發生在前一天，不計入後續支出。

第 443 列以亭岫聯運（亭岫联运）為本方，標記為「支出」。從收款方霜亭倉儲（霜亭仓储）來看，同一筆轉帳就是入帳。

把第 469 列的 57,870.23 元與第 697 列的 52,988.33 元相加，就能核對柘台包裝（柘台包装）的收款總額。

<p align="center"><a href="assets/folio/07.webp?raw=1"><img src="assets/folio/07.webp" alt="單筆收款最高的是照島運輸。依帳戶加總，柘台包裝兩筆收款合計第一。" width="1200"></a></p>

<p align="center"><sub><a href="assets/folio/07.webp?raw=1">比較兩種排名</a></sub></p>

</details>

收付順序能協助劃定查核範圍。要確認後續付款是否動用了這筆匯入款項，還需要其他憑證。

<details>
<summary>從 1,024 個帳戶中找到同一筆轉帳</summary>

<p align="center"><a href="assets/field.webp?raw=1"><img src="assets/field.webp" alt="循跡畫布將模擬聯運網路的 1,024 個帳戶排成同心圓。" width="1200"></a></p>

<p align="center"><sub>1,202 筆交易 · 1,024 個帳戶 · 1,065 組有向關係</sub></p>

<p align="center"><a href="assets/junction.webp?raw=1"><img src="assets/junction.webp" alt="亭岫联运位於中央，左側是五個付款方，右側是五個收款方。" width="1200"></a></p>

<p align="center"><sub>看右上方的箭頭，亭岫联运匯了人民幣 361,279.92 元給霜亭仓储。換成以霜亭仓储為中心，同一筆款項就從左側匯入。<br><a href="assets/relay.webp?raw=1">從收款方看這筆轉帳</a></sub></p>

</details>

在圖旁就能請循迹助手查某一天的交易、核對轉帳金額，或找出原始紀錄的位置。

模型選擇查詢工具，金額由程式計算。畫布的案件查詢工具只開放給獲准讀取全案的本機模型。查詢範圍可能包含畫布外的交易。

> 助手預設為「完全权限」，可以存取本機檔案與網路。外部模型、外掛程式和 MCP 服務可能將內容傳出電腦。啟用前請確認權限、接收方與傳送範圍。

<p><a href="../../docs/case-database-tools.md">案件查詢權限</a> &nbsp;·&nbsp; <a href="../../desktop/harness/policy/README.md">助手權限</a></p>

## 從資金圖到分析報告

報告說明判斷依據，簡報比較收款排名，活頁簿保留逐筆計算，白板呈現兩組帳戶的往來關係。

<p align="center"><a href="assets/briefing-window.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/work-motion.webp"><img src="assets/briefing-window.webp" alt="工作區上方列出四個檔案索引標籤，右側保留 Agent 對話。簡報以色帶寬度表示金額。" width="1200"></picture></a></p>

<p align="center"><sub>四份中文範例均由人工預先編製，再以循迹 FundsTrace 工作區開啟。<br><a href="assets/briefing-window.webp?raw=1">靜&#8288;態&#8288;原&#8288;圖</a> &ensp; <a href="assets/work-motion.webp?raw=1">看&#8288;四&#8288;份&#8288;檔&#8288;案&#8288;如&#8288;何&#8288;切&#8288;換</a></sub></p>

<p align="center"><a href="samples/analysis.docx?raw=1">Word&nbsp;專&#8288;題&#8288;報&#8288;告&nbsp;·&nbsp;8&nbsp;頁</a> &emsp; <a href="samples/concentration.pptx?raw=1">PowerPoint&nbsp;簡&#8288;報&nbsp;·&nbsp;10&nbsp;頁</a> &emsp; <a href="samples/transfers.xlsx?raw=1">Excel&nbsp;活&#8288;頁&#8288;簿&nbsp;·&nbsp;8&nbsp;張&#8288;工&#8288;作&#8288;表</a> &emsp; <a href="samples/connections.canvas?raw=1">Canvas&nbsp;白&#8288;板&nbsp;·&nbsp;35&nbsp;個&#8288;節&#8288;點</a></p>

<details>
<summary>查看原始頁面</summary>

**Word 專題報告 · 8 頁** · <a href="assets/report-window.webp?raw=1">在工作區中查看</a>

<p align="center"><a href="assets/folio/report.webp?raw=1"><img src="assets/folio/report.webp" alt="專題報告首頁。摘要列出收款前三戶的占比、入帳前的一筆付款與待查憑證。" width="580"></a></p>

**PowerPoint 簡報 · 10 頁** · <a href="assets/briefing-window.webp?raw=1">在工作區中查看</a>

<p align="center"><a href="assets/folio/04.webp?raw=1"><img src="assets/folio/04.webp" alt="亭岫聯運向五戶收款，再付款給另外五戶。色帶越寬，金額越高。" width="1200"></a></p>

 - [第 01 頁](assets/folio/01.webp?raw=1) · 收款集中度。亭岫聯運付給前三戶的金額占總支出的 77.16%。
 - [第 02 頁](assets/folio/02.webp?raw=1) · 每日比較。4 月 16 日總額最高，4 月 21 日筆數最多。
 - [第 03 頁](assets/folio/03.webp?raw=1) · 依收支合計排名，亭岫聯運第一，霜亭倉儲第二。
 - [第 04 頁](assets/folio/04.webp?raw=1) · 亭岫聯運向五戶收款，再付款給另外五戶。色帶越寬，金額越高。
 - [第 05 頁](assets/folio/05.webp?raw=1) · 五個收款帳戶中，霜亭倉儲排名第二，收到 361,279.92 元。
 - [第 06 頁](assets/folio/06.webp?raw=1) · 沁麓果業兩次收款。第 432 列在入帳前，第 956 列在入帳後。
 - [第 07 頁](assets/folio/07.webp?raw=1) · 單筆收款最高的是照島運輸。依帳戶加總，柘台包裝兩筆收款合計第一。
 - [第 08 頁](assets/folio/08.webp?raw=1) · 第八筆付款後，累計支出達到 380,710.07 元，首次超過匯入金額。
 - [第 09 頁](assets/folio/09.webp?raw=1) · 入帳後九戶共收到 522,597.86 元，前三戶占 58.65%。
 - [第 10 頁](assets/folio/10.webp?raw=1) · 兩種範圍。亭岫聯運整段期間的支出與霜亭倉儲入帳後的支出分開統計。

**Excel 活頁簿 · 8 張工作表** · <a href="assets/workbook-window.webp?raw=1">在工作區中查看</a>

<p align="center"><a href="assets/folio/summary.webp?raw=1"><img src="assets/folio/summary.webp" alt="活頁簿首頁。分區列出兩戶收付、入帳前後與付款排名，並註明原表列號。" width="1200"></a></p>

**Canvas 白板 · 35 個節點** · <a href="assets/board-window.webp?raw=1">在工作區中查看</a>

<p align="center"><a href="assets/folio/board.webp?raw=1"><img src="assets/folio/board.webp" alt="白板全圖。兩組帳戶關係並列，付款箭頭與查核依據分開標示。" width="1200"></a></p>

</details>

## 沿 Wiki 引用查回原文

從亭岫聯運的收付紀錄出發，沿著三個引用連結找到簡報第 8 頁。霜亭倉儲入帳後，第八筆付款讓累計支出首次超過匯入金額。

<p align="center"><a href="assets/references.webp"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/references-motion.webp"><img src="assets/references.webp" alt="知識圖譜標出四個條目。從收付範圍、收付順序、第八筆付款，連到累計支出圖。" width="1200"></picture></a></p>

<p align="center"><sub>離線唯讀畫面。筆記由人工整理，知識圖譜的連線表示引用關係。<br><a href="assets/references.webp?raw=1">靜&#8288;態&#8288;原&#8288;圖</a> &ensp; <a href="assets/references-motion.webp?raw=1">播&#8288;放&#8288;動&#8288;圖</a> &ensp; <a href="assets/timeline-note.webp?raw=1">讀&#8288;筆&#8288;記</a> &ensp; <a href="assets/reference-page.webp?raw=1">看&#8288;第&nbsp;8&nbsp;頁&#8288;的&#8288;累&#8288;計&#8288;支&#8288;出&#8288;圖</a></sub></p>

安裝知識庫引擎並設定所需模型後，即可搜尋本案資料，沿 Wiki 條目的引文核對原文。

若引文可定位到唯一一處，就能開啟對應的原始列或儲存格。若無法定位到唯一一處，請回到來源檔案核對。通用知識庫僅供參考。Wiki 摘要不能當作獨立於原文的另一份證據。 <a href="../../docs/knowledge/background-lookup.md">引文查核</a>

<details>
<summary>知識庫與 Wiki 引文的查核路徑</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/zh-TW/wiki-dark.svg"><img src="assets/figures/zh-TW/wiki.svg" width="710" alt="Wiki 引文可明確定位時開啟對應的原始列或儲存格，否則回到來源檔案。"></picture></p>

</details>

## 更多操作示範

以下示範使用另一組模擬交易明細，請與主片的帳戶和金額分開核對。

<details>
<summary>Agent · 依交易明細核對費用</summary>

<p align="center"><a href="assets/conversation.mp4?raw=1"><img src="assets/north.webp" alt="循迹完整桌面。左側的青色箭頭標出一組轉帳，右側 Agent 回覆按時間列出兩筆金額和原始列號。" width="1200"></a></p>

<p align="center"><sub>簡體中文介面實錄 · 模擬帳單 · 三輪對話依腳本重播<br><a href="assets/north.webp?raw=1">查看原圖</a> &nbsp;·&nbsp; <a href="assets/conversation.mp4?raw=1">觀看三輪問答 · 42 秒</a> &nbsp;·&nbsp; <a href="film.zh-TW.md#agent">閱讀分鏡說明</a></sub></p>

開啟帳單，把第 8 列和第 11 列加起來。人民幣 12,430.86 元加上 1,860.79 元，正好是定稿上的 14,291.65 元。

<p><a href="samples/北仓运费.csv?raw=1">22 筆交易（CSV）</a> &nbsp;·&nbsp; <a href="samples/review.docx?raw=1">複核意見（Word）</a> &nbsp;·&nbsp; <a href="samples/review.canvas?raw=1">核對依據（Canvas）</a> &nbsp;·&nbsp; <a href="samples/briefing.pptx?raw=1">三張投影片（PPT）</a></p>

簡體中文模擬資料。複核意見、白板和投影片都依同一份帳單預先編製。

</details>

<details>
<summary>沿 Wiki 引文查回原文</summary>

<p align="center"><a href="assets/library.mp4?raw=1"><img src="assets/library.webp" alt="離線知識庫開啟北倉四月運費複核筆記。正文列出兩筆入帳與差額，右側列出相關條目。" width="1200"></a></p>

<p align="center"><sub>夜間運費包含裝卸費嗎？沿著引用開啟計價附件，核對原文。離線唯讀版實錄，條目由人工依七份模擬資料編寫。<br><a href="assets/library.mp4?raw=1">查看原文查核過程 · 35 秒</a> &nbsp;·&nbsp; <a href="assets/library.webp?raw=1">查看原圖</a> &nbsp;·&nbsp; <a href="assets/library-links.webp?raw=1">查看知識圖譜</a> &nbsp;·&nbsp; <a href="assets/library-source.webp?raw=1">查看計價原頁</a></sub></p>

<details>
<summary>從 4 月 22 日的派車單到結算定稿</summary>

貨車夜間出發，簽收單卻寫著隔天的日期。這筆運費要算哪一天？

<p align="center"><a href="assets/note-link.webp?raw=1"><img src="assets/note-link.webp" alt="筆記下方的建議清單出現「跨日簽收的核對方法」。" width="1200"></a></p>

<p align="center"><sub>在複核筆記輸入 <code>[[跨日</code>，選取〈跨日簽收的核對方法〉。<br><a href="assets/note-saved.webp?raw=1">查看儲存後的筆記</a></sub></p>

這份合約按發車時間計價。在知識圖譜按「查关联」，就能從加派紀錄沿三條引用找到定稿。

<p align="center"><a href="assets/citations.mp4?raw=1"><img src="assets/note-path.webp" alt="三條引用串起加派紀錄、兩次加派的摘要、運費複核筆記及定稿摘要。" width="1200"></a></p>

<p align="center"><sub>箭頭代表引用方向。以完整視窗實拍，依操作順序剪輯。測試程式將模擬筆記存入獨立檔案，再讀取檔案查看引用。<br><a href="assets/citations.mp4?raw=1">看筆記與三步引用 · 24 秒</a> &nbsp;·&nbsp; <a href="assets/note-path.webp?raw=1">查看原圖</a> &nbsp;·&nbsp; <a href="film.zh-TW.md#notes">閱讀分鏡說明</a></sub></p>

</details>

</details>

<details>
<summary>一條連線包含哪些轉帳？</summary>

<p align="center"><a href="assets/follow.mp4?raw=1"><img src="assets/trace.webp" alt="資金流向圖上，食品公司與運輸公司之間的連線開啟圓形選單，選中「去向」。" width="1200"></a></p>

<p align="center"><sub>在帳戶上按右鍵查交易，在連線上按右鍵選「去向」。這筆人民幣 12,430.86 元的去向仍未確定，點選黃點即可檢視待核對的紀錄。<br><a href="assets/follow.mp4?raw=1">觀看右鍵追蹤 · 42 秒</a> &nbsp;·&nbsp; <a href="assets/trace.webp?raw=1">查看原圖</a> &nbsp;·&nbsp; <a href="assets/inquiry.webp?raw=1">帳戶右鍵選單</a> &nbsp;·&nbsp; <a href="assets/outbound.webp?raw=1">檢視待核對項目</a></sub></p>

<details>
<summary>查看原始列</summary>

<p align="center"><a href="assets/direction.webp?raw=1"><img src="assets/direction.webp" alt="完整畫布中，反白的連線對應右側的兩筆轉帳。" width="1200"></a></p>

<p align="center"><sub>同方向的轉帳，在圖旁逐筆展開。</sub></p>

<p align="center"><a href="assets/original.webp?raw=1"><img src="assets/original.webp" alt="完整視窗中的原始紀錄列出檔名、工作表、原始列號與收支欄位。" width="1200"></a></p>

<p align="center"><sub>《北仓运费.csv》第 8 列列出四月固定班次運費人民幣 12,430.86 元，對帳編號為 DZ-2604-17。</sub></p>

</details>

</details>

<details>
<summary>只看一個帳戶的直接往來</summary>

按兩下帳戶，畫布只留下它和直接往來的帳戶。切換到「资金流向分层」，再一次拖曳多個節點，讓金額和帳號分開顯示。

<p align="center"><a href="assets/coast.mp4?raw=1"><img src="assets/coast.webp" alt="畫面有 8 個帳戶。4 支箭頭指向岸桥配送，3 支從它出發。青色箭頭指向翰园物流。" width="1200"></a></p>

<p align="center"><sub>從 128 個模擬帳戶選出一個。左側 4 個帳戶匯款給它，右側 3 個帳戶收到它的匯款。<br><a href="assets/coast.mp4?raw=1">看畫布操作 · 27 秒</a> &nbsp;·&nbsp; <a href="assets/coast.webp?raw=1">查看原圖</a> &nbsp;·&nbsp; <a href="assets/shore.webp?raw=1">查看 128 個帳戶的全圖</a></sub></p>

</details>

<details>
<summary>兩個收款方後來都付了款給誰？</summary>

嵐汀食品分別付款給汐橋冷運和泊川包材。沿兩條線往下查，沐岸倉儲都收到了款項。第 16 列是 3,340.96 元，第 18 列是 4,240.27 元。

<p align="center"><a href="assets/meeting.mp4?raw=1"><img src="assets/warehouse-centre.webp" alt="沐岸倉儲在圖中央，左側汐橋冷運與泊川包材分別匯入人民幣 3,340.96 元和 4,240.27 元，右側另有支出。" width="1200"></a></p>

<p align="center"><sub>在北倉的關係圖依序按兩下五個位置。先沿著付款方向走兩步，再逆著箭頭回到嵐汀食品。<br><a href="assets/meeting.mp4?raw=1">看五次切換 · 26 秒</a> &nbsp;·&nbsp; <a href="assets/warehouse-centre.webp?raw=1">查看原圖</a></sub></p>

<details>
<summary>用帳單查核這四條連線</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/zh-TW/fork-dark.svg"><img src="assets/figures/zh-TW/fork.svg" width="596" alt="收付款關係示意，單位為人民幣元。FT-3917 付給 FT-8046 共 14,291.65，付給 FT-9381 共 5,100.10。兩個帳戶分別付給 FT-8603 共 3,340.96 與 4,240.27。"></picture></p>

<p align="center"><sub>北倉帳單中的四組收付款關係，單位為人民幣元。金圈標出共同收款方。</sub></p>

從其他三個帳戶查看 &nbsp; <a href="assets/warehouse-origin.webp?raw=1">FT-3917</a> &nbsp;·&nbsp; <a href="assets/warehouse-in.webp?raw=1">FT-8046</a> &nbsp;·&nbsp; <a href="assets/warehouse-out.webp?raw=1">FT-9381</a>

</details>

路徑相連，無法證明沿途流動的是同一筆錢，也不能據此認定款項性質。

依交易時間重播，核對轉帳的先後順序。也可用迴路偵測找出回到起點的路徑。

<p align="center"><a href="assets/chronology.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/chronology.webp"><img src="assets/dates.webp" alt="完整桌面視窗依交易時間重播，逐步加入當時已發生的轉帳。" width="1200"></picture></a></p>

<p align="center"><sub>依交易時間累計重播，查看各段關係出現的順序。<br><a href="assets/dates.webp?raw=1">完整尺寸靜態圖</a> &nbsp;·&nbsp; <a href="assets/chronology.webp?raw=1">看時間重播 · 4.4 秒</a></sub></p>

路徑與迴路搜尋受範圍、跳數及結果筆數上限限制。

</details>

<details>
<summary>匯出關係圖與交易明細，範圍有何不同？</summary>

- PNG、PDF 及互動式 HTML 關係圖只包含目前顯示的範圍。
- Excel 包含這張畫布追蹤的所有交易，也包含隱藏連線對應的明細。
- 全案 HTML 報告會依上次成功分析的參數重新計算。

<p align="center"><a href="assets/scope.mp4?raw=1"><img src="assets/scope.webp" alt="PNG 匯出視窗顯示篩選後的範圍，16 個帳戶中有 11 個，17 組關係中有 11 組。" width="1200"></a></p>

<p align="center"><sub>期間設到 5 月 9 日為止，圖上有 15 筆。切換到 Excel，範圍仍是這張畫布追蹤的全部 22 筆。<br><a href="assets/scope.mp4?raw=1">比較匯出範圍 · 25 秒</a> &nbsp;·&nbsp; <a href="assets/scope.webp?raw=1">查看原圖</a> &nbsp;·&nbsp; <a href="assets/interval.webp?raw=1">檢視時間範圍</a> &nbsp;·&nbsp; <a href="assets/workbook.webp?raw=1">檢視 Excel 範圍</a></sub></p>

分享匯出檔前，請檢查敏感欄位及隱藏連線涉及的交易。 <a href="../../docs/workspace-guide.md">工作區指南</a>

</details>

每張畫布都能分別整理帳戶、加註說明與保留配置。 <a href="../../docs/workspace-guide.md">工作區指南</a>

簡體中文介面錄自循迹 FundsTrace 0.2.1 原始碼的模擬資料預覽。安裝程式版本請見 GitHub 發行頁面。 <a href="film.zh-TW.md">所有影片與說明</a>

## 在 Windows 上使用循迹

<p><a href="https://fundstrace.cn/download.html">Windows 下載說明</a> &nbsp;·&nbsp; <a href="https://github.com/Eysn0130/FundsTrace/releases/latest">取得已發行版本</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/download.html#hardware">系統需求</a> &nbsp;·&nbsp; <a href="../../docs/desktop-delivery.md">安裝與升級</a></p>

先在官網查看 Windows x64 系統需求，再到 GitHub 發行頁面選擇安裝程式。如安裝程式未簽署，執行前請確認來源與校驗值。

升級前請先結束程式，備份資料目錄與原件。0.2.1 使用獨立的 <code>data-v2</code> 目錄，不會自動移轉舊 <code>data</code> 目錄中的案件。

案件儲存在本機。<code>.fundcase</code> 案件包不含上傳的原件，請另外備份。匯入與追蹤無須使用模型。本機推論的模型可另行下載或離線匯入。 <a href="https://fundstrace.cn/docs.html#data">資料與備份</a>

## 兩份對帳單，同一筆轉帳

將銀行與支付機構的 Excel、CSV 或可辨識的 PDF 對帳單放在一起，逐欄核對時間、帳號、金額與收支方向。

如果付款方與收款方都留有紀錄，確認是同一筆轉帳後只計一次，雙方原始紀錄都會保留。尚未確認的紀錄分別計算，金額依幣別分開加總。

<p><a href="../../docs/import-lifecycle.md">匯入與復原</a> &nbsp;·&nbsp; <a href="../../docs/money-contract.md">金額與幣別</a></p>

想自己試試看？官網另有一份含 12 筆模擬交易的練習對帳單。點開彙整多筆轉帳的箭頭，逐筆核對原始列。

<p><a href="https://fundstrace.cn/docs.html#examples">跟著官網練習</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/assets/fundstrace-synthetic.csv">下載模擬對帳單 CSV</a></p>

<details>
<summary>怎麼核對練習結果？</summary>

兩種格式擇一匯入。完整圖上有 7 個帳戶、8 組有向關係。選取青禾工程匯給遠帆供應的連線，第 6 列和第 10 列合計人民幣 162,500.50 元。遠帆供應共收到 4 筆，合計人民幣 437,501.00 元。

<p><a href="../../docs/examples/harbor-path/fundstrace-synthetic.xlsx?raw=1">同一份帳單的 XLSX 檔</a> &nbsp;·&nbsp; <a href="../../docs/examples/harbor-path/README.md">跟著操作並比對匯出範例</a></p>

</details>

## 2+1 何時需要複核？

欄位用途、兩筆紀錄是否為同一筆轉帳，以及資金去向，都先由規則判斷。

啟用 2+1 後，兩個本機模型會各自判斷符合條件且有原件可查的未決項目。若意見不同或信心不足，可由 DeepSeek Harness 協調複核。

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/zh-TW/review-dark.svg"><img src="assets/figures/zh-TW/review.svg" width="680" alt="兩個本機模型各自判斷，必要時再複核一次。採用結果前仍須查證原件。"></picture></p>

程式須重新讀取原件並查證，才能採用結果。仍待釐清的項目留給使用者核對。

2+1 取決於 Windows 版本、本機模型與執行環境。0.2.1 原始碼的 Windows 設定預設關閉隔離複核。 <a href="../../docs/decision-acceptance.md">複核條件</a>

## 循迹如何在本機運作

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/zh-TW/layers-dark.svg"><img src="assets/figures/zh-TW/layers.svg" width="760" alt="Electron 管理視窗與本機服務，介面透過 FastAPI 存取 Python 案件服務。DuckDB 儲存案件資料，原件另存。"></picture></p>

<p align="center"><sub>桌面與本機資料路徑示意</sub></p>

- <a href="https://www.electronjs.org/">Electron</a> 管理視窗和本機 Python 服務。<a href="https://g6.antv.antgroup.com/">G6</a> 繪製帳戶關係圖，<a href="https://react.dev/">React</a> 建構案件與匯入面板。
- <a href="https://fastapi.tiangolo.com/">FastAPI</a> 提供案件介面，<a href="https://duckdb.org/">DuckDB</a> 儲存案件資料。<a href="https://rust-lang.org/">Rust</a> 模組處理部分 XLSX 儲存格與匯入暫存資料的編解碼。
- <a href="https://github.com/ggml-org/llama.cpp">llama.cpp</a> 在本機執行模型推論。知識庫採用 <a href="https://github.com/Tencent/WeKnora">WeKnora</a> Lite。
- 助手使用 <a href="https://github.com/deepseek-ai/deepseek-harness">DeepSeek Harness</a>（DSH）。畫布外掛透過 Skills 提供查證步驟，透過 MCP 提供唯讀的案件查詢工具。

<p><a href="../../docs/evolution.md">架構與演進</a> &nbsp;·&nbsp; <a href="../../docs/api-contract.md">API 規格</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">第三方聲明</a></p>

<details>
<summary>原始碼與文件</summary>

<p><a href="../../design-qa.md">設計驗收</a> &nbsp;·&nbsp; <a href="../../docs/performance.md">效能測試方法</a> &nbsp;·&nbsp; <a href="../../docs/brand/README.md">品牌素材</a> &nbsp;·&nbsp; <a href="../../docs/source-boundaries.md">原始碼與資料規範</a> &nbsp;·&nbsp; <a href="../../CONTRIBUTING.md">貢獻指南</a></p>

**從原始碼執行合成預覽**

以下指令適用於 POSIX 終端機。在儲存庫根目錄使用 Python 3.11、Node 22.22.1 與 uv。開啟終端機顯示的本機網址。按 Ctrl+C 結束時，暫存資料會一併清除。

~~~sh
uv venv --python 3.11
uv pip sync requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/preview_synthetic.py
~~~

</details>

## 參與貢獻

對帳單有一欄辨識錯誤，或是指南裡有一段難以理解？歡迎告訴我們。

- <a href="https://github.com/Eysn0130/FundsTrace/issues">回報問題</a> · 請提供作業系統、軟體版本、重現步驟、預期結果與實際結果。只附上足以重現問題的最小合成資料。請勿提交真實交易明細、原件、金鑰或本機資料目錄。
- <a href="../../CONTRIBUTING.md">貢獻指南</a> · 修改程式前先讀貢獻指南與原始碼及資料規範。每次聚焦一個問題，附上對應測試與驗證結果。外部貢獻須另行確認授權範圍。 <a href="../../docs/source-boundaries.md">原始碼與資料規範</a>

感謝每一位協助重現問題、核對對帳單格式、改進程式和文件的貢獻者。

<a href="https://github.com/Eysn0130/FundsTrace/graphs/contributors">GitHub 貢獻者</a> &nbsp; <a href="#star-history"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/star-link-dark.svg"><img src="assets/star-link.svg" width="173" alt="查看星號歷史"></picture></a>

## 授權條款

循迹依《循迹 FundsTrace 社区使用与源码许可协议 1.0》提供原始碼，以簡體中文原文為準。個人學習、研究及非商業個人分析可免費使用。依一般條款，機構試用或使用、商業用途及向第三方提供線上服務，皆須事先取得書面許可。

散布修改版須保留聲明並公開完整的對應原始碼。歷來的 MIT 授權、第三方權利與特別授權繼續有效。

<p><a href="../../LICENSE">中文授權原文與英文參考譯文</a> &nbsp;·&nbsp; <a href="../../docs/licensing.md">條款說明與授權聯絡方式</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">第三方聲明</a> &nbsp;·&nbsp; <a href="share.md#zh-tw">分享循迹</a></p>

## Star History

<p align="center"><a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/stars-dark.svg"><img src="assets/stars.svg" width="580" alt="GitHub 星號數。2026 年 11 月 1 日為 3，12 月 1 日為 6，12 月 29 日為 7。"></picture></a></p>

<p align="center"><sub>三個日期的公開星號數，折線只連接觀測點。 <a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date">在 Star History 查看</a></sub></p>
