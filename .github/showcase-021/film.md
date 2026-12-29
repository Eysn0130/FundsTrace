# 循迹 FundsTrace · 影片 / Films

[🇨🇳&#160;简&#8288;体&#8288;中&#8288;文](#zh-cn) &thinsp; [🇺🇸&#160;English](#en) &thinsp; [🇯🇵&#160;日&#8288;本&#8288;語](#ja) &thinsp; [🇫🇷&#160;Français](#fr) &thinsp; [🇷🇺&#160;Русский](#ru) &thinsp; [🇧🇷&#160;Português](#pt-br) &thinsp; [🇰🇷&#160;한&#8288;국&#8288;어](#ko) &thinsp; [🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文](#zh-tw)

## zh-cn

### 循迹影片与操作说明

[返回循迹首页](../README.md) · [使用指南](https://fundstrace.cn/docs.html)

所有影片均无声。功能演示使用合成数据，部分操作经过剪辑或调速。 中文界面录自循迹 FundsTrace 0.2.1 源码的合成预览。安装包版本见 GitHub 发布页。

#### 图谱旁的 Agent

[看三轮问答 · 42 秒](assets/conversation.mp4?raw=1) · [静态原图](assets/north.webp?raw=1) · [画面说明 (VTT)](site/tracks/zh-CN/conversation.vtt?raw=1)

中文界面实拍。账单为合成数据，三轮对话按预写内容逐段回放，画面用时不代表模型速度。

- `00:00` 左侧是资金流向图。右侧开始回放预写的三轮对话。
- `00:04` 第一问查运费。两笔入账合计 14,291.65 元。
- `00:09` 第 8 行为 12,430.86 元，第 11 行为 1,860.79 元。
- `00:14` 初稿列了 14,611.65 元，比实付多 320 元。
- `00:19` 差额正好是两次装卸费。还要核对发车时间和定稿。
- `00:26` 第三轮补充了派车记录。4 月 22 日和 27 日都在 22 时后发车。
- `00:31` 两趟都适用含装卸的夜班运价。定稿已扣除 320 元。
- `00:36` 复核意见列出附件，注明只核对这两笔，未查其他月份或退款。

#### 读完 Wiki，回到原文

[看原文回查 · 35 秒](assets/library.mp4?raw=1) · [静态原图](assets/library.webp?raw=1) · [画面说明 (VTT)](site/tracks/zh-CN/library.vtt?raw=1)

夜班车费里含不含装卸费？沿引用打开计价附件，核对原页。七份合成材料，条目由人工编排，实拍离线只读版。

- `00:00` 离线阅读器打开四月复核笔记。引文来自七份合成材料。
- `00:07` 切到知识图谱，查看与笔记直接相连的条目。
- `00:11` 回到笔记，沿链接打开运费计价的说明。
- `00:16` 选中「夜班计价与装卸范围」，右侧显示原文摘录。
- `00:23` 从摘录切换到计价附件的原页，放大夜班条款。
- `00:28` 夜班从 22 时至次日 5 时，每趟 745 元，含装卸。

#### 一条连线里，有哪几笔转账？

[看右键追踪 · 42 秒](assets/follow.mp4?raw=1) · [静态原图](assets/trace.webp?raw=1) · [画面说明 (VTT)](site/tracks/zh-CN/follow.vtt?raw=1)

- `00:00` 右键点击收款账户，选择「查看流水」。
- `00:05` FT-8046 有两笔收入和三笔支出。
- `00:11` 关闭左栏，右键点转账连线，在圆环菜单选「去向」。
- `00:16` 这条线包含两笔付款。勾选 5 月 7 日的 12,430.86 元。
- `00:22` 把这笔交易作为追踪起点，回到图谱。
- `00:27` 黄点提示去向还不能确定。点开查看两个待核对项。
- `00:32` 打开「追踪核对」，从明细里找原始记录。
- `00:38` 《北仓运费.csv》第 8 行的金额与起点一致。

#### 只看一个账户的直接往来

[看画布操作 · 27 秒](assets/coast.mp4?raw=1) · [静态原图](assets/coast.webp?raw=1) · [画面说明 (VTT)](site/tracks/zh-CN/coast.vtt?raw=1)

- `00:00` 画布显示 128 个合成账户和 134 组有向关系。
- `00:05` 放大岸桥配送，双击只看与它直接往来的账户。
- `00:10` 还剩 8 个账户和 7 组关系。切换到「资金流向分层」。
- `00:14` 四个账户向它付款，它向另外三个账户付款。
- `00:19` 按住 Ctrl 逐个选中账户，再成组拖开。
- `00:23` 青色箭头指向翰园物流，金额为 78,473.64 元。

#### 两个收款方，后来都给谁付了款？

[看五次双击 · 26 秒](assets/meeting.mp4?raw=1) · [静态原图](assets/warehouse-centre.webp?raw=1) · [画面说明 (VTT)](site/tracks/zh-CN/meeting.vtt?raw=1)

- `00:00` 全图有 16 个合成账户、17 组有向关系。双击岚汀食品（FT-3917）。
- `00:03` 画布只留岚汀和直接往来的五个账户。它付给汐桥冷运 14,291.65 元，付给泊川包材 5,100.10 元。双击汐桥。
- `00:08` 以汐桥（FT-8046）为中心，只看四个账户。第 16 行是 5 月 9 日转给沐岸仓储的 3,340.96 元。双击沐岸。
- `00:12` 在沐岸（FT-8603）左侧有两条入账线。另一笔来自泊川包材，5 月 11 日的 4,240.27 元在第 18 行。沿来款方向回看泊川。
- `00:17` 双击泊川（FT-9381），画布上有五个账户。看看左上角，岚汀也给它付过款。再双击岚汀。
- `00:23` 回到岚汀的六个账户视图。两家都向沐岸付款，无法据此认定转出的是岚汀付给它们的钱。

#### 图谱和流水，导出范围有什么不同？

[看导出范围 · 25 秒](assets/scope.mp4?raw=1) · [静态原图](assets/scope.webp?raw=1) · [画面说明 (VTT)](site/tracks/zh-CN/scope.vtt?raw=1)

- `00:00` 把时间窗口的截止时间设为 5 月 9 日 23:59:59。
- `00:05` 图上留下 11 个账户、11 组关系和 15 笔交易。
- `00:10` 打开导出面板。PNG 只包含当前显示的范围。
- `00:15` 切到交互式 HTML 和 PDF，两者也按当前图谱导出。
- `00:20` 改选 Excel，范围变为画布追踪的全部 22 笔交易。

#### 操作录像

[操作录像](assets/chronology.webp?raw=1) · [静态原图](assets/dates.webp?raw=1)

- `00:00` 按交易时间回放 22 笔流水。每到一个时点，图上补入相应的转账。

[返回循迹首页](../README.md) · [官网](https://fundstrace.cn/)

## en

### FundsTrace films and walkthroughs

[Back to FundsTrace](README.en.md) · [User guide](https://fundstrace.cn/docs.html)

All videos are silent. The walkthroughs use synthetic data. Some sequences have been edited or retimed. The Chinese interface was recorded with synthetic data using the FundsTrace 0.2.1 source. Check GitHub Releases for the installer version.

#### Ask the Agent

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

#### From a Wiki citation to the original

[Follow the citation · 35 s](assets/library.mp4?raw=1) · [Full-size still](assets/library.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/library.vtt?raw=1)

Does the night rate include loading? Follow the reference to the original rate sheet. The read-only offline viewer shows hand-curated entries from seven synthetic files.

- `00:00` The offline reader opens an April review note with citations to seven synthetic documents.
- `00:07` The knowledge graph shows entries linked directly to the note.
- `00:11` Back in the note, a link opens the freight pricing terms.
- `00:16` Selecting the night rate and handling clause shows the source excerpt on the right.
- `00:23` The view switches from the excerpt to the original page and zooms in on the clause.
- `00:28` The CNY 745 rate per trip covers handling from 22:00 to 05:00 the next day.

#### From the total to the source row

[Watch the right-click workflow · 42 s](assets/follow.mp4?raw=1) · [Full-size still](assets/trace.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/follow.vtt?raw=1)

- `00:00` Right-click the receiving account to view transactions.
- `00:05` Account FT-8046 shows two credits and three debits.
- `00:11` Close the left pane. Right-click the transfer edge and choose 去向 to trace outgoing payments.
- `00:16` The edge represents two payments. Select CNY 12,430.86 on May 7.
- `00:22` Set this transfer as the starting point and return to the graph.
- `00:27` The onward path is uncertain. A yellow dot opens two items for review.
- `00:32` Open the trace review panel, then the details for the original record.
- `00:38` Row 8 in 北仓运费.csv matches the starting amount.

#### Who paid this account, and whom did it pay?

[Watch the canvas in action · 27 s](assets/coast.mp4?raw=1) · [Full-size still](assets/coast.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/coast.vtt?raw=1)

- `00:00` The canvas shows 128 synthetic accounts and 134 directed links.
- `00:05` Zoom in on 岸桥配送. Double-click to isolate the accounts it transacts with directly.
- `00:10` Eight accounts and seven links remain. Switch to the layered funds-flow layout.
- `00:14` Four accounts pay this account. It pays three others.
- `00:19` Hold Ctrl to select several accounts, then drag them together.
- `00:23` A cyan arrow marks CNY 78,473.64 paid to 翰园物流.

#### Who did both recipients pay?

[Watch five double-clicks · 26 s](assets/meeting.mp4?raw=1) · [Full-size still](assets/warehouse-centre.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/meeting.vtt?raw=1)

- `00:00` The freight graph starts with 16 synthetic accounts and 17 directed relationships. Double-click FT-3917.
- `00:03` Five other accounts remain. FT-3917 paid CNY 14,291.65 to FT-8046 and CNY 5,100.10 to FT-9381. Double-click FT-8046.
- `00:08` Four accounts surround the first payment, including FT-8046. Row 16 shows its payment of CNY 3,340.96 to FT-8603 on May 9. Double-click FT-8603.
- `00:12` Two arrows enter FT-8603 from the left. The second comes from FT-9381. Its payment of CNY 4,240.27 on May 11 is in row 18. Trace that arrow back.
- `00:17` Double-click FT-9381. The view now has five accounts. At the upper left, FT-3917 also paid this account. Double-click FT-3917 again.
- `00:23` The original six accounts reappear. Both recipients paid FT-8603. The links alone cannot establish that they passed on money received from FT-3917.

#### What goes into each export?

[Compare export scopes · 25 s](assets/scope.mp4?raw=1) · [Full-size still](assets/scope.webp?raw=1) · [Visual descriptions (VTT)](site/tracks/en/scope.vtt?raw=1)

- `00:00` Set the time window to end on May 9 at 23:59:59.
- `00:05` The graph now shows 11 accounts, 11 links and 15 transactions.
- `00:10` Open the export panel. PNG includes only what's visible.
- `00:15` Interactive HTML and PDF also use the current view.
- `00:20` Excel covers all 22 transactions tracked on this canvas.

#### Watch the recording

[Watch the recording](assets/chronology.webp?raw=1) · [Full-size still](assets/dates.webp?raw=1)

- `00:00` All 22 transactions play in time order. Each transfer appears when the timeline reaches it.

[Back to FundsTrace](README.en.md) · [Website](https://fundstrace.cn/)

## ja

### 循迹の映像と操作ガイド

[循迹のトップに戻る](README.ja.md) · [利用ガイド](https://fundstrace.cn/docs.html)

映像はすべて無音です。操作の実演には架空のデータを使用し、一部を編集したり再生速度を調整したりしています。 中国語の画面は、循迹 FundsTrace 0.2.1 のソースから起動したアプリに架空のデータを読み込んで撮影しました。インストーラーのバージョンは GitHub のリリースページでご確認ください。

#### グラフの横で Agent に質問

[3 往復のやりとりを見る（42 秒）](assets/conversation.mp4?raw=1) · [原寸の静止画](assets/north.webp?raw=1) · [映像の説明 (VTT)](site/tracks/ja/conversation.vtt?raw=1)

中国語版の実際の画面です。架空の明細と台本を使い、3 往復の会話を少しずつ再生しています。表示時間はモデルの応答速度を示すものではありません。

- `00:00` 左に資金の流れ、右にあらかじめ用意した3往復の会話が再生されます。
- `00:04` 最初の質問は運賃についてです。入金は2件、計14,291.65人民元です。
- `00:09` 8行目は12,430.86人民元、11行目は1,860.79人民元です。
- `00:14` 請求書の初稿は14,611.65人民元。実際の支払額より320人民元多くなっています。
- `00:19` 荷役料2回分と同額です。出発時刻と最終版を確認します。
- `00:26` 3回目の質問で配車記録が示されます。4月22日、27日ともに22時を過ぎて出発しています。
- `00:31` 両便とも荷役料込みの夜間運賃です。最終版では320人民元が差し引かれました。
- `00:36` 確認メモには添付書類と対象の2件を記載。ほかの月や返金は調べていません。

#### Wiki の引用から原文へ

[引用元を確認する（35 秒）](assets/library.mp4?raw=1) · [原寸の静止画](assets/library.webp?raw=1) · [映像の説明 (VTT)](site/tracks/ja/library.vtt?raw=1)

夜間運賃に荷役料は含まれるか。引用をたどって運賃表の原文を確認します。架空の資料 7 点を手作業で整理し、オフラインの閲覧専用画面で収録しました。

- `00:00` オフライン閲覧画面で4月の確認メモを開きます。引用元は架空の資料7点です。
- `00:07` ナレッジグラフでメモに直接つながる項目を表示します。
- `00:11` メモに戻り、リンクから運賃の算定条件を開きます。
- `00:16` 夜間運賃と荷役の範囲を選ぶと、右に原文の抜粋が表示されます。
- `00:23` 抜粋から料金表の元のページに切り替え、夜間料金の条項を拡大します。
- `00:28` 22時から翌朝5時までの運賃は1便745人民元で、荷役料を含みます。

#### 一本の線には、どの取引が含まれるか

[右クリックで追跡する（42 秒）](assets/follow.mp4?raw=1) · [原寸の静止画](assets/trace.webp?raw=1) · [映像の説明 (VTT)](site/tracks/ja/follow.vtt?raw=1)

- `00:00` 入金先の口座を右クリックし、取引明細を開きます。
- `00:05` FT-8046には入金が2件、出金が3件あります。
- `00:11` 左の欄を閉じ、送金の線を右クリック。円形メニューで「去向」を選びます。
- `00:16` この線には送金が2件あります。5月7日の12,430.86人民元を選びます。
- `00:22` この取引を追跡の起点に設定し、グラフに戻ります。
- `00:27` 送金後の行き先は未確定です。黄色い点を押すと確認項目が2件開きます。
- `00:32` 「追踪核对」を開き、明細から元の記録に進みます。
- `00:38` 「北仓运费.csv」の8行目が起点の金額と一致します。

#### この口座の入金元と支払先を見る

[キャンバスの操作を見る · 27 秒](assets/coast.mp4?raw=1) · [原寸の静止画](assets/coast.webp?raw=1) · [映像の説明 (VTT)](site/tracks/ja/coast.vtt?raw=1)

- `00:00` キャンバスに架空の128口座と134本の有向リンクが表示されます。
- `00:05` 「岸桥配送」を拡大し、ダブルクリックで直接の取引先に絞ります。
- `00:10` 8口座と7本の線が残ります。「资金流向分层」に切り替えます。
- `00:14` この口座は4口座から入金を受け、別の3口座へ送金しています。
- `00:19` Ctrlを押しながら順に選び、まとめてドラッグします。
- `00:23` 水色の矢印は「翰园物流」への78,473.64人民元の送金を示します。

#### 2 つの口座に共通する振込先は？

[5 回のダブルクリックを見る（26 秒）](assets/meeting.mp4?raw=1) · [原寸の静止画](assets/warehouse-centre.webp?raw=1) · [映像の説明 (VTT)](site/tracks/ja/meeting.vtt?raw=1)

- `00:00` 運賃の取引図に架空の 16 口座と、向きを区別した 17 組の取引関係が表示されます。FT-3917 をダブルクリックします。
- `00:03` FT-3917 と直接取引のある 5 口座が残ります。FT-8046 には 14,291.65 元、FT-9381 には 5,100.10 元を送金。FT-8046 をダブルクリックします。
- `00:08` FT-8046 を中心に計 4 口座が並びます。16 行目には 5 月 9 日に FT-8603 へ送金した 3,340.96 元が記載されています。FT-8603 をダブルクリックします。
- `00:12` FT-8603 に向かう矢印は左から 2 本。もう一方の FT-9381 からの入金は、18 行目の 5 月 11 日、4,240.27 元です。
- `00:17` 矢印を逆にたどって FT-9381 をダブルクリック。5 口座のうち左上の FT-3917 からも入金があります。もう一度 FT-3917 をダブルクリックします。
- `00:23` 元の 6 口座に戻ります。両者が FT-8603 に送金した事実だけでは、FT-3917 から受け取った資金を送ったとは断定できません。

#### 書き出す範囲は形式によって変わります

[出力範囲を比較する（25 秒）](assets/scope.mp4?raw=1) · [原寸の静止画](assets/scope.webp?raw=1) · [映像の説明 (VTT)](site/tracks/ja/scope.vtt?raw=1)

- `00:00` 期間の終了時点を5月9日23時59分59秒に設定します。
- `00:05` グラフには11口座、11本の線、15件の取引が残ります。
- `00:10` エクスポートを開きます。PNGの対象は現在の表示範囲です。
- `00:15` 対話型HTMLとPDFも、この表示範囲を使います。
- `00:20` Excelを選ぶと、このキャンバスで追跡中の全22件が対象になります。

#### 操作を見る

[操作を見る](assets/chronology.webp?raw=1) · [原寸の静止画](assets/dates.webp?raw=1)

- `00:00` 22件の取引を時系列で再生します。取引時刻に達するたびに送金がグラフに加わります。

[循迹のトップに戻る](README.ja.md) · [公式サイト](https://fundstrace.cn/)

## fr

### Films et démonstrations de FundsTrace

[Retour à FundsTrace](README.fr.md) · [Guide d’utilisation](https://fundstrace.cn/docs.html)

Toutes les vidéos sont sans son. Les démonstrations utilisent des données fictives. Certaines séquences ont été montées ou leur vitesse modifiée. Les captures montrent l’interface chinoise exécutée à partir du code source de FundsTrace 0.2.1 avec des données fictives. GitHub Releases indique la version de l’installateur.

#### L’Agent à côté du graphe

[Voir les trois échanges · 42 s](assets/conversation.mp4?raw=1) · [Image en taille réelle](assets/north.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/conversation.vtt?raw=1)

Séquence enregistrée dans l’application en chinois avec des données fictives. Les trois échanges écrits à l’avance s’affichent progressivement. Les durées ne mesurent pas la vitesse du modèle.

- `00:00` À gauche, le graphe des virements. À droite, la relecture de trois échanges rédigés à l’avance.
- `00:04` La première réponse relève deux règlements de transport pour un total de 14 291,65 CNY.
- `00:09` La ligne 8 indique 12 430,86 CNY et la ligne 11, 1 860,79 CNY.
- `00:14` Le projet de facture s’élève à 14 611,65 CNY, soit 320 CNY de plus que la somme payée.
- `00:19` L’écart correspond à deux frais de manutention. Il reste à vérifier les départs et la facture finale.
- `00:26` Les bons de transport confirment deux départs après 22 h, les 22 et 27 avril.
- `00:31` Le tarif de nuit inclut la manutention pour les deux trajets. La facture finale déduit 320 CNY.
- `00:36` La note de contrôle énumère les justificatifs. Seuls ces deux paiements ont été vérifiés, sans les autres mois ni les remboursements.

#### Du Wiki au document d’origine

[Remonter à la source · 35 s](assets/library.mp4?raw=1) · [Image en taille réelle](assets/library.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/library.vtt?raw=1)

Le tarif de nuit inclut-il la manutention ? La référence mène au barème d’origine. La visionneuse hors ligne, en lecture seule, présente des fiches rédigées à partir de sept documents fictifs.

- `00:00` Le lecteur hors ligne ouvre la note de contrôle d’avril. Elle cite sept documents fictifs.
- `00:07` Le graphe des connaissances montre les entrées directement liées à la note.
- `00:11` De retour dans la note, un lien ouvre les conditions tarifaires du transport.
- `00:16` La sélection de la clause sur le tarif de nuit et la manutention affiche un extrait à droite.
- `00:23` On passe de l’extrait à la page d’origine, puis on agrandit la clause.
- `00:28` Entre 22 h et 5 h le lendemain, les 745 CNY par trajet comprennent la manutention.

#### Quels virements se cachent derrière une liaison ?

[Suivre un paiement par clic droit · 42 s](assets/follow.mp4?raw=1) · [Image en taille réelle](assets/trace.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/follow.vtt?raw=1)

- `00:00` Un clic droit sur le compte destinataire permet d’ouvrir ses opérations.
- `00:05` Le compte FT-8046 affiche deux crédits et trois débits.
- `00:11` Fermez le volet de gauche. Sur la flèche, faites un clic droit et choisissez 去向 pour suivre les sorties.
- `00:16` La flèche regroupe deux paiements. Cochez celui de 12 430,86 CNY du 7 mai.
- `00:22` Prenez ce virement comme point de départ et revenez au graphe.
- `00:27` La destination reste incertaine. Le point jaune révèle deux éléments à vérifier.
- `00:32` Ouvrez le panneau de vérification du parcours, puis le détail de l’opération d’origine.
- `00:38` Le montant de la ligne 8 de 北仓运费.csv correspond au montant de départ.

#### Qui verse de l’argent sur ce compte et qui en reçoit ?

[Voir la manipulation · 27 s](assets/coast.mp4?raw=1) · [Image en taille réelle](assets/coast.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/coast.vtt?raw=1)

- `00:00` Le graphe représente 128 comptes fictifs et 134 liens orientés.
- `00:05` Zoomez sur 岸桥配送. Un double clic isole les comptes en relation directe avec lui.
- `00:10` Il reste huit comptes et sept liens. Passez à la disposition par niveaux de flux.
- `00:14` Ce compte reçoit des paiements de quatre comptes et en règle trois autres.
- `00:19` Maintenez Ctrl pendant la sélection, puis déplacez les comptes ensemble.
- `00:23` La flèche cyan indique un versement de 78 473,64 CNY à 翰园物流.

#### Quel compte les deux bénéficiaires ont-ils payé ?

[Voir les cinq doubles-clics · 26 s](assets/meeting.mp4?raw=1) · [Image en taille réelle](assets/warehouse-centre.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/meeting.vtt?raw=1)

- `00:00` Le graphe du transport contient 16 comptes fictifs et 17 relations orientées. Double-cliquez sur FT-3917.
- `00:03` Il reste ce compte et ses cinq voisins directs. FT-3917 a versé 14 291,65 CNY à FT-8046 et 5 100,10 CNY à FT-9381. Double-cliquez sur FT-8046.
- `00:08` Quatre comptes s’affichent autour de FT-8046, lui compris. La ligne 16 indique un versement de 3 340,96 CNY à FT-8603 le 9 mai. Double-cliquez sur FT-8603.
- `00:12` Deux flèches arrivent à gauche de FT-8603. L’autre versement vient de FT-9381. La ligne 18 indique 4 240,27 CNY le 11 mai. Remontez cette flèche.
- `00:17` Double-cliquez sur FT-9381. Il reste cinq comptes. En haut à gauche, FT-3917 a aussi payé ce compte. Double-cliquez à nouveau sur FT-3917.
- `00:23` Les six comptes de départ réapparaissent. Les deux bénéficiaires ont payé FT-8603, mais on ne peut pas en déduire qu’ils lui ont reversé les fonds reçus de FT-3917.

#### Que contient chaque export ?

[Comparer les périmètres d’export · 25 s](assets/scope.mp4?raw=1) · [Image en taille réelle](assets/scope.webp?raw=1) · [Description des images (VTT)](site/tracks/fr/scope.vtt?raw=1)

- `00:00` Fixez la fin de la période au 9 mai à 23:59:59.
- `00:05` Il reste 11 comptes, 11 liens et 15 opérations à l’écran.
- `00:10` Ouvrez l’export. Le PNG ne reprend que la partie visible du graphe.
- `00:15` Le HTML interactif et le PDF reprennent eux aussi la vue actuelle.
- `00:20` Avec Excel, les 22 opérations suivies sur ce canevas sont incluses.

#### Voir l’enregistrement

[Voir l’enregistrement](assets/chronology.webp?raw=1) · [Image en taille réelle](assets/dates.webp?raw=1)

- `00:00` Les 22 opérations défilent par ordre chronologique. Chaque virement apparaît à l’heure où il a eu lieu.

[Retour à FundsTrace](README.fr.md) · [Site officiel](https://fundstrace.cn/)

## ru

### Ролик и видеоинструкции FundsTrace

[Вернуться к FundsTrace](README.ru.md) · [Руководство](https://fundstrace.cn/docs.html)

Все видео без звука. В демонстрациях использованы вымышленные данные. Отдельные эпизоды смонтированы или показаны с изменённой скоростью. Китайский интерфейс записан на вымышленных данных в приложении, запущенном из исходного кода FundsTrace 0.2.1. Версия установщика указана в разделе Releases на GitHub.

#### Панель Agent рядом с графом

[Посмотреть три вопроса и ответа · 42 с](assets/conversation.mp4?raw=1) · [Снимок в полном размере](assets/north.webp?raw=1) · [Описание видеоряда (VTT)](site/tracks/ru/conversation.vtt?raw=1)

Запись китайского интерфейса с вымышленными данными. Три заранее написанных ответа появляются по частям. Время на экране не отражает скорость модели.

- `00:00` Слева граф переводов. Справа воспроизводится заранее написанный диалог из трёх вопросов и ответов.
- `00:04` Первый ответ находит две оплаты за перевозку на общую сумму 14 291,65 CNY.
- `00:09` В строке 8 указано 12 430,86 CNY, в строке 11 — 1 860,79 CNY.
- `00:14` В черновике счёта 14 611,65 CNY. Это на 320 CNY больше фактической оплаты.
- `00:19` Разница равна двум сборам за погрузку и разгрузку. Нужно сверить время выезда и итоговый счёт.
- `00:26` Пользователь приводит путевые листы. Оба рейса, 22 и 27 апреля, начались после 22:00.
- `00:31` Ночной тариф уже включает погрузку и разгрузку. Из итогового счёта вычли 320 CNY.
- `00:36` В заключении перечислены приложения. Проверены только два платежа, без других месяцев и возвратов.

#### От ссылки в Wiki к первоисточнику

[Перейти от ссылки к документу · 35 с](assets/library.mp4?raw=1) · [Снимок в полном размере](assets/library.webp?raw=1) · [Описание видеоряда (VTT)](site/tracks/ru/library.vtt?raw=1)

Входит ли погрузка в ночной тариф? Ссылка ведёт к исходному приложению с тарифами. В автономном режиме чтения показаны записи, составленные вручную по семи вымышленным документам.

- `00:00` В автономном режиме открыта апрельская сверка со ссылками на семь вымышленных документов.
- `00:07` На графе знаний видны записи, связанные с заметкой напрямую.
- `00:11` Из заметки по ссылке открываются условия оплаты перевозки.
- `00:16` При выборе пункта о ночном тарифе и погрузке справа появляется отрывок из документа.
- `00:23` Вместо отрывка открывается исходная страница. Пункт о тарифе показан крупнее.
- `00:28` С 22:00 до 05:00 следующего дня ставка 745 CNY за рейс включает погрузку и разгрузку.

#### Какие переводы объединяет линия?

[Проследить платёж через контекстное меню · 42 с](assets/follow.mp4?raw=1) · [Снимок в полном размере](assets/trace.webp?raw=1) · [Описание видеоряда (VTT)](site/tracks/ru/follow.vtt?raw=1)

- `00:00` Щёлкните правой кнопкой по счёту получателя и откройте операции.
- `00:05` На счёте FT-8046 два поступления и три списания.
- `00:11` Закройте левую панель. Щёлкните правой кнопкой по стрелке и выберите 去向 для поиска исходящих переводов.
- `00:16` Стрелка объединяет два платежа. Отметьте перевод 12 430,86 CNY от 7 мая.
- `00:22` Задайте этот перевод как начало пути и вернитесь к графу.
- `00:27` Дальнейший путь не установлен. Нажмите на жёлтую точку, чтобы увидеть два пункта для проверки.
- `00:32` Откройте панель сверки пути и перейдите к исходной записи в деталях.
- `00:38` Сумма в строке 8 файла 北仓运费.csv совпадает с исходной.

#### Кто платил на этот счёт и куда с него переводили деньги?

[Посмотреть работу со схемой · 27 с](assets/coast.mp4?raw=1) · [Снимок в полном размере](assets/coast.webp?raw=1) · [Описание видеоряда (VTT)](site/tracks/ru/coast.vtt?raw=1)

- `00:00` На холсте 128 вымышленных счетов и 134 направленные связи.
- `00:05` Приблизьте 岸桥配送. Дважды щёлкните по счёту, чтобы оставить только прямых контрагентов.
- `00:10` Осталось восемь счетов и семь связей. Выберите расположение по уровням движения средств.
- `00:14` Четыре счёта переводят деньги на этот счёт. С него деньги уходят на три других.
- `00:19` Удерживая Ctrl, выберите несколько счетов и перетащите их вместе.
- `00:23` Голубая стрелка отмечает платёж 78 473,64 CNY в адрес 翰园物流.

#### Кому заплатили оба получателя?

[Пять двойных щелчков · 26 с](assets/meeting.mp4?raw=1) · [Снимок в полном размере](assets/warehouse-centre.webp?raw=1) · [Описание видеоряда (VTT)](site/tracks/ru/meeting.vtt?raw=1)

- `00:00` На графе перевозок 16 вымышленных счетов и 17 направленных связей. Дважды нажмите на FT-3917.
- `00:03` Остались сам счёт и пять его прямых соседей. С FT-3917 на FT-8046 перечислили 14 291,65 юаня, а на FT-9381 — 5 100,10 юаня. Дважды нажмите на FT-8046.
- `00:08` В центре FT-8046, всего на экране четыре счёта. В строке 16 указан перевод на FT-8603 от 9 мая на 3 340,96 юаня. Дважды нажмите на FT-8603.
- `00:12` Слева к FT-8603 ведут две стрелки. Второй платёж пришёл с FT-9381. В строке 18 указано поступление 11 мая на 4 240,27 юаня. Вернитесь по этой стрелке.
- `00:17` Дважды нажмите на FT-9381. Видны пять счетов. Слева вверху — FT-3917, с него тоже был перевод на этот счёт. Снова дважды нажмите на FT-3917.
- `00:23` Вновь видны шесть счетов. Два получателя платили на FT-8603. Из этого не следует, что они перечислили именно деньги, полученные от FT-3917.

#### Что попадёт в экспорт?

[Сравнить варианты экспорта · 25 с](assets/scope.mp4?raw=1) · [Снимок в полном размере](assets/scope.webp?raw=1) · [Описание видеоряда (VTT)](site/tracks/ru/scope.vtt?raw=1)

- `00:00` Установите конец периода на 9 мая, 23:59:59.
- `00:05` На графе остаются 11 счетов, 11 связей и 15 операций.
- `00:10` Откройте экспорт. В PNG попадёт только видимая часть графа.
- `00:15` Интерактивный HTML и PDF также сохраняют текущее представление.
- `00:20` В Excel попадут все 22 операции, отслеживаемые на этом холсте.

#### Запись действий

[Запись действий](assets/chronology.webp?raw=1) · [Снимок в полном размере](assets/dates.webp?raw=1)

- `00:00` Все 22 операции воспроизводятся по времени. Каждый перевод появляется, когда шкала доходит до его отметки.

[Вернуться к FundsTrace](README.ru.md) · [Официальный сайт](https://fundstrace.cn/)

## pt-br

### Filme e demonstrações do FundsTrace

[Voltar ao FundsTrace](README.pt-BR.md) · [Guia de uso](https://fundstrace.cn/docs.html)

Todos os vídeos são silenciosos. As demonstrações usam dados fictícios. Algumas cenas foram editadas ou tiveram a velocidade alterada. As imagens mostram a interface em chinês com dados fictícios, a partir do código-fonte do FundsTrace 0.2.1. Confira a versão do instalador na seção Releases do GitHub.

#### O Agent ao lado do grafo

[Ver as três perguntas e respostas · 42 s](assets/conversation.mp4?raw=1) · [Imagem em tamanho real](assets/north.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/conversation.vtt?raw=1)

Gravação do aplicativo em chinês com dados fictícios. As três respostas seguem um roteiro e aparecem aos poucos. Os tempos exibidos não medem a velocidade do modelo.

- `00:00` À esquerda, o grafo de pagamentos. À direita, a reprodução de três perguntas e respostas preparadas antes da gravação.
- `00:04` A primeira resposta aponta dois pagamentos de frete que somam 14.291,65 CNY.
- `00:09` A linha 8 registra 12.430,86 CNY e a linha 11, 1.860,79 CNY.
- `00:14` A versão preliminar da fatura indica 14.611,65 CNY, ou 320 CNY a mais do que o valor pago.
- `00:19` A diferença equivale a duas taxas de carga e descarga. É preciso conferir as saídas e a fatura final.
- `00:26` Os registros mostram que as viagens de 22 e 27 de abril começaram depois das 22h.
- `00:31` A tarifa noturna já incluía carga e descarga nas duas viagens. A fatura final descontou 320 CNY.
- `00:36` A nota lista os anexos. A conferência cobriu só esses dois pagamentos. Outros meses e reembolsos ficaram de fora.

#### Da citação na Wiki ao original

[Conferir a fonte · 35 s](assets/library.mp4?raw=1) · [Imagem em tamanho real](assets/library.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/library.vtt?raw=1)

O frete noturno inclui carga e descarga? A referência leva à tabela de preços original. A gravação mostra o leitor offline em modo de leitura, com verbetes organizados manualmente a partir de sete arquivos fictícios.

- `00:00` O leitor offline abre a nota de abril, com citações de sete documentos fictícios.
- `00:07` O grafo de conhecimento mostra os itens ligados diretamente à nota.
- `00:11` De volta à nota, um link leva às regras de cobrança do frete.
- `00:16` Ao selecionar a cláusula sobre tarifa noturna e manuseio, o trecho original aparece à direita.
- `00:23` A tela passa do trecho à página original e amplia a cláusula.
- `00:28` Das 22h às 5h do dia seguinte, o valor de 745 CNY por viagem inclui carga e descarga.

#### Quais transferências formam essa ligação?

[Rastrear pelo menu de contexto · 42 s](assets/follow.mp4?raw=1) · [Imagem em tamanho real](assets/trace.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/follow.vtt?raw=1)

- `00:00` Clique com o botão direito na conta de destino e abra as transações.
- `00:05` A conta FT-8046 registra dois créditos e três débitos.
- `00:11` Feche o painel esquerdo. Clique com o botão direito na seta e escolha 去向 para ver as saídas.
- `00:16` A seta reúne dois pagamentos. Selecione o de 12.430,86 CNY de 7 de maio.
- `00:22` Use essa transferência como ponto de partida e volte ao grafo.
- `00:27` O destino ainda é incerto. Clique no ponto amarelo para ver os dois itens a conferir.
- `00:32` Abra a conferência do rastreamento e consulte o registro original nos detalhes.
- `00:38` O valor da linha 8 de 北仓运费.csv é igual ao de partida.

#### Quem pagou a esta conta e quem recebeu dela?

[Ver a organização do grafo · 27 s](assets/coast.mp4?raw=1) · [Imagem em tamanho real](assets/coast.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/coast.vtt?raw=1)

- `00:00` A tela exibe 128 contas fictícias e 134 conexões direcionadas.
- `00:05` Aproxime a conta 岸桥配送. Dê um clique duplo para isolar as contas com transações diretas.
- `00:10` Restam oito contas e sete conexões. Organize o fluxo de valores em camadas.
- `00:14` Quatro contas fazem pagamentos a essa conta. Ela paga a outras três.
- `00:19` Com Ctrl pressionado, selecione várias contas. Arraste o grupo.
- `00:23` A seta azul-clara mostra um pagamento de 78.473,64 CNY a 翰园物流.

#### Para quem os dois destinatários pagaram?

[Ver os cinco cliques duplos · 26 s](assets/meeting.mp4?raw=1) · [Imagem em tamanho real](assets/warehouse-centre.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/meeting.vtt?raw=1)

- `00:00` O grafo de frete começa com 16 contas fictícias e 17 relações direcionadas. Clique duas vezes em FT-3917.
- `00:03` Ficam a conta e as cinco que negociaram diretamente com ela. FT-3917 pagou 14.291,65 CNY a FT-8046 e 5.100,10 CNY a FT-9381. Clique duas vezes em FT-8046.
- `00:08` A tela mostra quatro contas, com FT-8046 no centro. A linha 16 registra um pagamento de 3.340,96 CNY a FT-8603 em 9 de maio. Clique duas vezes em FT-8603.
- `00:12` Duas setas chegam a FT-8603 pela esquerda. A segunda vem de FT-9381. A linha 18 registra 4.240,27 CNY em 11 de maio. Volte por essa seta.
- `00:17` Clique duas vezes em FT-9381. Agora aparecem cinco contas. No alto, à esquerda, FT-3917 também fez um pagamento para essa conta. Clique duas vezes em FT-3917.
- `00:23` Reaparecem as seis contas. Os dois destinatários pagaram a FT-8603. Só esses vínculos não provam que o dinheiro veio de FT-3917.

#### O que entra em cada exportação?

[Comparar o conteúdo das exportações · 25 s](assets/scope.mp4?raw=1) · [Imagem em tamanho real](assets/scope.webp?raw=1) · [Descrição das cenas (VTT)](site/tracks/pt-BR/scope.vtt?raw=1)

- `00:00` Defina o fim do período como 9 de maio às 23:59:59.
- `00:05` O grafo passa a exibir 11 contas, 11 conexões e 15 transações.
- `00:10` Abra a exportação. O PNG inclui apenas a parte visível.
- `00:15` O HTML interativo e o PDF também usam a visualização atual.
- `00:20` Ao selecionar Excel, o escopo passa a incluir todas as 22 transações rastreadas nessa tela.

#### Ver gravação

[Ver gravação](assets/chronology.webp?raw=1) · [Imagem em tamanho real](assets/dates.webp?raw=1)

- `00:00` As 22 transações seguem a ordem cronológica. Cada transferência aparece quando a reprodução chega ao horário correspondente.

[Voltar ao FundsTrace](README.pt-BR.md) · [Site oficial](https://fundstrace.cn/)

## ko

### FundsTrace 영상과 사용법

[FundsTrace 첫 화면으로](README.ko.md) · [사용 안내서](https://fundstrace.cn/docs.html)

모든 영상은 소리가 없습니다. 기능 시연에는 가상 데이터를 사용했으며 일부 장면을 편집하거나 재생 속도를 조정했습니다. 중국어 화면은 FundsTrace 0.2.1 소스에서 앱을 실행하고 가상 데이터를 불러와 촬영했습니다. 설치 파일 버전은 GitHub Releases에서 확인하세요.

#### 그래프 옆에서 Agent에 질문하기

[세 번의 문답 보기 · 42초](assets/conversation.mp4?raw=1) · [원본 크기의 정지 화면](assets/north.webp?raw=1) · [장면 설명 (VTT)](site/tracks/ko/conversation.vtt?raw=1)

중국어 앱에서 가상 거래 내역으로 녹화했습니다. 미리 작성한 세 차례의 문답을 순차적으로 재생하며, 화면의 시간은 모델 응답 속도와 무관합니다.

- `00:00` 왼쪽에는 자금 흐름도가 보이고 오른쪽에는 미리 작성한 세 차례의 문답이 재생됩니다.
- `00:04` 첫 번째 답변에서 운임 두 건의 입금액 합계가 14,291.65위안임을 확인합니다.
- `00:09` 8행은 12,430.86위안, 11행은 1,860.79위안입니다.
- `00:14` 청구서 초안은 14,611.65위안으로 실제 지급액보다 320위안 많습니다.
- `00:19` 차액이 상하차비 두 건과 같습니다. 출발 시각과 최종 청구서를 확인해야 합니다.
- `00:26` 세 번째 질문에 배차 기록이 나옵니다. 4월 22일과 27일 모두 밤 10시 이후에 출발했습니다.
- `00:31` 두 운행 모두 상하차비가 포함된 야간 요금을 적용합니다. 최종 청구서에서 320위안을 뺐습니다.
- `00:36` 검토 의견에 첨부 자료를 명시합니다. 두 건만 대조했고 다른 달의 거래와 환불은 확인하지 않았습니다.

#### Wiki 인용에서 원문까지

[인용 원문 찾기 · 35초](assets/library.mp4?raw=1) · [원본 크기의 정지 화면](assets/library.webp?raw=1) · [장면 설명 (VTT)](site/tracks/ko/library.vtt?raw=1)

야간 운임에 상하차비가 포함될까요? 인용을 따라 운임표 원본을 확인합니다. 가상 문서 7개로 직접 작성한 항목을 오프라인 읽기 전용 화면에서 녹화했습니다.

- `00:00` 오프라인 뷰어에서 4월 검토 메모를 엽니다. 가상 문서 7건을 인용한 메모입니다.
- `00:07` 지식 그래프에서 메모와 직접 연결된 항목을 살펴봅니다.
- `00:11` 메모로 돌아가 링크로 운임 산정 기준을 엽니다.
- `00:16` 야간 요금과 상하차 범위를 선택하면 오른쪽에 원문 발췌가 나타납니다.
- `00:23` 발췌문에서 원본 페이지로 전환하고 야간 요금 조항을 확대합니다.
- `00:28` 밤 10시부터 다음 날 새벽 5시까지는 회당 745위안에 상하차비가 포함됩니다.

#### 선 하나에 어떤 이체가 포함될까요?

[우클릭으로 추적하기 · 42초](assets/follow.mp4?raw=1) · [원본 크기의 정지 화면](assets/trace.webp?raw=1) · [장면 설명 (VTT)](site/tracks/ko/follow.vtt?raw=1)

- `00:00` 입금 계좌를 마우스 오른쪽 버튼으로 클릭해 거래 내역을 엽니다.
- `00:05` FT-8046에는 입금 2건과 출금 3건이 있습니다.
- `00:11` 왼쪽 창을 닫고 연결선을 마우스 오른쪽 버튼으로 클릭해 ‘去向’을 선택합니다.
- `00:16` 두 건 중 5월 7일에 이체한 12,430.86위안을 선택합니다.
- `00:22` 이 거래를 추적 시작점으로 설정하고 그래프로 돌아갑니다.
- `00:27` 이후 경로는 아직 확정되지 않았습니다. 노란 점을 누르면 확인할 항목 두 개가 나옵니다.
- `00:32` ‘追踪核对’를 열고 상세 내역에서 원본 기록으로 이동합니다.
- `00:38` ‘北仓运费.csv’의 8행이 추적 시작 금액과 일치합니다.

#### 이 계좌와 직접 돈을 주고받은 계좌만 보기

[캔버스 조작 보기 · 27초](assets/coast.mp4?raw=1) · [원본 크기의 정지 화면](assets/coast.webp?raw=1) · [장면 설명 (VTT)](site/tracks/ko/coast.vtt?raw=1)

- `00:00` 캔버스에 가상 계좌 128개와 방향이 있는 연결선 134개가 표시됩니다.
- `00:05` ‘岸桥配送’을 확대하고 두 번 클릭해 직접 거래한 계좌만 남깁니다.
- `00:10` 계좌 8개와 연결선 7개가 남습니다. 자금 흐름을 계층형으로 배치합니다.
- `00:14` 이 계좌는 네 계좌에서 돈을 받고 다른 세 계좌로 보냅니다.
- `00:19` Ctrl을 누른 채 계좌를 차례로 선택해 함께 끌어 옮깁니다.
- `00:23` 하늘색 화살표는 ‘翰园物流’로 보낸 78,473.64위안을 가리킵니다.

#### 돈을 받은 두 계좌는 어디에 송금했을까요?

[다섯 번의 더블 클릭 보기 · 26초](assets/meeting.mp4?raw=1) · [원본 크기의 정지 화면](assets/warehouse-centre.webp?raw=1) · [장면 설명 (VTT)](site/tracks/ko/meeting.vtt?raw=1)

- `00:00` 운송비 그래프에 가상 계좌 16개와 방향을 구분한 거래 관계 17개가 보입니다. FT-3917을 더블 클릭합니다.
- `00:03` 선택한 계좌와 직접 거래한 계좌 다섯 개가 남습니다. FT-3917은 FT-8046에 14,291.65위안, FT-9381에 5,100.10위안을 보냈습니다. FT-8046을 더블 클릭합니다.
- `00:08` FT-8046을 중심으로 네 계좌가 보입니다. 16행에서 5월 9일 FT-8603으로 보낸 3,340.96위안을 확인하고 FT-8603을 더블 클릭합니다.
- `00:12` FT-8603으로 들어오는 화살표가 왼쪽에 두 개 있습니다. 다른 하나는 FT-9381에서 보낸 돈입니다. 18행을 보면 5월 11일에 4,240.27위안이 들어왔습니다.
- `00:17` 화살표를 거슬러 FT-9381을 더블 클릭하면 계좌 다섯 개가 보입니다. 왼쪽 위 FT-3917에서도 이 계좌에 송금했습니다. FT-3917을 다시 더블 클릭합니다.
- `00:23` 처음의 여섯 계좌가 보입니다. 두 계좌 모두 FT-8603으로 송금했지만, 그 돈이 FT-3917에서 받은 돈인지는 이 경로만으로 알 수 없습니다.

#### 형식에 따라 달라지는 내보내기 범위

[내보내기 범위 비교 · 25초](assets/scope.mp4?raw=1) · [원본 크기의 정지 화면](assets/scope.webp?raw=1) · [장면 설명 (VTT)](site/tracks/ko/scope.vtt?raw=1)

- `00:00` 조회 기간의 종료 시점을 5월 9일 23시 59분 59초로 설정합니다.
- `00:05` 화면에 계좌 11개와 연결선 11개, 거래 15건이 남습니다.
- `00:10` 내보내기 창을 엽니다. PNG는 현재 보이는 범위만 담습니다.
- `00:15` 대화형 HTML과 PDF 역시 지금 보이는 그래프를 내보냅니다.
- `00:20` Excel을 선택하면 캔버스에서 추적하는 거래 22건이 모두 포함됩니다.

#### 화면 녹화 보기

[화면 녹화 보기](assets/chronology.webp?raw=1) · [원본 크기의 정지 화면](assets/dates.webp?raw=1)

- `00:00` 거래 22건을 시간순으로 재생합니다. 각 거래 시각에 맞춰 이체 내역이 그래프에 추가됩니다.

[FundsTrace 첫 화면으로](README.ko.md) · [공식 사이트](https://fundstrace.cn/)

## zh-tw

### 循迹影片與操作說明

[回到循迹首頁](README.zh-TW.md) · [使用指南](https://fundstrace.cn/docs.html)

所有影片均無聲。功能示範採用模擬資料，部分操作經過剪輯或調整播放速度。 簡體中文介面錄自循迹 FundsTrace 0.2.1 原始碼的模擬資料預覽。安裝程式版本請見 GitHub 發行頁面。

#### 關係圖旁的 Agent

[觀看三輪問答 · 42 秒](assets/conversation.mp4?raw=1) · [完整尺寸靜態圖](assets/north.webp?raw=1) · [畫面說明 (VTT)](site/tracks/zh-TW/conversation.vtt?raw=1)

簡體中文介面實錄。帳單為模擬資料，三輪對話依預寫內容逐段重播。畫面顯示的時間不代表模型速度。

- `00:00` 左側是資金流向圖，右側播放預先寫好的三輪對話。
- `00:04` 第一個問題是運費。兩筆入帳合計人民幣 14,291.65 元。
- `00:09` 第 8 列是人民幣 12,430.86 元，第 11 列是 1,860.79 元。
- `00:14` 初稿列了人民幣 14,611.65 元，比實付金額多 320 元。
- `00:19` 差額正好是兩次裝卸費，還要核對發車時間和定稿。
- `00:26` 第三輪補充了派車紀錄。4 月 22 日和 27 日都是晚上 10 時後發車。
- `00:31` 兩趟都適用含裝卸費的夜間運價，定稿已扣除人民幣 320 元。
- `00:36` 複核意見列出附件，註明只核對這兩筆，未查其他月份或退款。

#### 沿 Wiki 引文查回原文

[查看原文查核過程 · 35 秒](assets/library.mp4?raw=1) · [完整尺寸靜態圖](assets/library.webp?raw=1) · [畫面說明 (VTT)](site/tracks/zh-TW/library.vtt?raw=1)

夜間運費包含裝卸費嗎？沿著引用開啟計價附件，核對原文。離線唯讀版實錄，條目由人工依七份模擬資料編寫。

- `00:00` 離線閱讀器開啟四月複核筆記，引文來自七份模擬文件。
- `00:07` 切換至知識圖譜，查看與筆記直接相連的條目。
- `00:11` 回到筆記，循連結開啟運費計價說明。
- `00:16` 選取夜間計價與裝卸範圍，右側顯示原文摘錄。
- `00:23` 從摘錄切換至計價附件的原始頁面，放大夜間條款。
- `00:28` 夜間時段為晚上 10 時至隔天清晨 5 時，每趟人民幣 745 元，含裝卸費。

#### 一條連線包含哪些轉帳？

[觀看右鍵追蹤 · 42 秒](assets/follow.mp4?raw=1) · [完整尺寸靜態圖](assets/trace.webp?raw=1) · [畫面說明 (VTT)](site/tracks/zh-TW/follow.vtt?raw=1)

- `00:00` 在收款帳戶上按右鍵，查看交易明細。
- `00:05` FT-8046 有兩筆入帳、三筆支出。
- `00:11` 關閉左欄，在轉帳連線上按右鍵，從環形選單選擇「去向」。
- `00:16` 這條線包含兩筆付款。勾選 5 月 7 日的人民幣 12,430.86 元。
- `00:22` 將這筆交易設為追蹤起點，回到圖譜。
- `00:27` 黃點提示去向尚未確定，點開可查看兩個待核對項目。
- `00:32` 開啟「追踪核对」，從明細查看原始紀錄。
- `00:38` 《北仓运费.csv》第 8 列的金額與起點一致。

#### 只看一個帳戶的直接往來

[看畫布操作 · 27 秒](assets/coast.mp4?raw=1) · [完整尺寸靜態圖](assets/coast.webp?raw=1) · [畫面說明 (VTT)](site/tracks/zh-TW/coast.vtt?raw=1)

- `00:00` 畫布上有 128 個模擬帳戶和 134 組有向關係。
- `00:05` 放大「岸桥配送」，按兩下只保留與它直接往來的帳戶。
- `00:10` 剩下 8 個帳戶和 7 組關係。切換至資金流向分層檢視。
- `00:14` 四個帳戶付款給它，它再付款給另外三個帳戶。
- `00:19` 按住 Ctrl 逐一選取帳戶，再整組拖曳。
- `00:23` 青色箭頭指向「翰园物流」，金額為人民幣 78,473.64 元。

#### 兩個收款方後來都付了款給誰？

[看五次切換 · 26 秒](assets/meeting.mp4?raw=1) · [完整尺寸靜態圖](assets/warehouse-centre.webp?raw=1) · [畫面說明 (VTT)](site/tracks/zh-TW/meeting.vtt?raw=1)

- `00:00` 全圖有 16 個模擬帳戶與 17 組有向關係。按兩下嵐汀食品（FT-3917）。
- `00:03` 畫布上只留下嵐汀和直接往來的五個帳戶。嵐汀付給汐橋冷運 14,291.65 元，付給泊川包材 5,100.10 元。按兩下汐橋。
- `00:08` 以汐橋（FT-8046）為中心，共有四個帳戶。第 16 列記錄 5 月 9 日轉給沐岸倉儲的 3,340.96 元。按兩下沐岸。
- `00:12` 沐岸（FT-8603）左側有兩條入帳線。另一筆來自泊川包材，在第 18 列，5 月 11 日匯入 4,240.27 元。往回查這筆款項。
- `00:17` 按兩下泊川（FT-9381），畫布上有五個帳戶。左上角的嵐汀也給它匯過款。再按兩下嵐汀。
- `00:23` 回到嵐汀和直接往來的五個帳戶。兩家都向沐岸付款，無法據此認定轉出的是嵐汀匯給他們的錢。

#### 匯出關係圖與交易明細，範圍有何不同？

[比較匯出範圍 · 25 秒](assets/scope.mp4?raw=1) · [完整尺寸靜態圖](assets/scope.webp?raw=1) · [畫面說明 (VTT)](site/tracks/zh-TW/scope.vtt?raw=1)

- `00:00` 將時間範圍的終點設為 5 月 9 日 23:59:59。
- `00:05` 圖上留下 11 個帳戶、11 組關係和 15 筆交易。
- `00:10` 開啟匯出面板，PNG 只包含目前顯示的範圍。
- `00:15` 互動式 HTML 和 PDF 也依照目前的圖譜匯出。
- `00:20` 改選 Excel，範圍就涵蓋畫布追蹤的全部 22 筆交易。

#### 操作錄影

[操作錄影](assets/chronology.webp?raw=1) · [完整尺寸靜態圖](assets/dates.webp?raw=1)

- `00:00` 按交易時間播放 22 筆明細。每到一個時間點，圖上就會加上對應的轉帳。

[回到循迹首頁](README.zh-TW.md) · [官網](https://fundstrace.cn/)
