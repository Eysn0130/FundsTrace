<p align="center"><a href="../README.md">🇨🇳&#160;简&#8288;体&#8288;中&#8288;文</a> &thinsp;<a href="README.en.md">🇺🇸&#160;English</a> &thinsp;<strong>🇯🇵&#160;日&#8288;本&#8288;語</strong> &thinsp;<a href="README.fr.md">🇫🇷&#160;Français</a> &thinsp;<a href="README.ru.md">🇷🇺&#160;Русский</a> &thinsp;<a href="README.pt-BR.md">🇧🇷&#160;Português</a> &thinsp;<a href="README.ko.md">🇰🇷&#160;한&#8288;국&#8288;어</a> &thinsp;<a href="README.zh-TW.md">🇹🇼&#160;繁&#8288;體&#8288;中&#8288;文</a></p>

<h1 align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/title-dark.webp"><img src="assets/title.webp" width="1200" alt="循迹 FundsTrace"></picture></h1>

<p align="center"><strong>手元のパソコンで資金の流れをたどり、元の取引明細と照合できます。</strong></p>

<p align="center"><a href="https://fundstrace.cn/"><strong>公&#8288;式&#8288;サ&#8288;イ&#8288;ト</strong></a> &thinsp;<a href="https://fundstrace.cn/download.html"><strong>Windows&nbsp;版</strong></a> &thinsp;<a href="https://fundstrace.cn/docs.html"><strong>ガ&#8288;イ&#8288;ド</strong></a> &thinsp;<a href="assets/conversation.mp4?raw=1"><strong>実&#8288;演</strong></a></p>

<p align="center"><a href="assets/north.webp"><img src="assets/north-desktop.webp" alt="循迹のデスクトップ全体。左の水色の矢印が選択中の取引を示し、右の Agent の回答には振込 2 件の日時、金額、元の行番号が並ぶ。" width="1200"></a></p>

<p align="center"><sub>1 本の矢印に運賃の支払いが 2 件。Agent が明細の行番号を示し、請求書の初稿で 320 元多かった理由を確認します。<br>中国語版の実際の画面です。架空の明細と台本を使い、3 往復の会話を少しずつ再生しています。表示時間はモデルの応答速度を示すものではありません。<br><a href="assets/north.webp?raw=1">原寸で見る</a> &nbsp;·&nbsp; <a href="assets/conversation.mp4?raw=1">3 往復のやりとりを見る（42 秒）</a></sub></p>

## グラフの横で Agent に質問

グラフを見ながら、指定日の取引を探したり、金額を照合したり、明細のどこに記録があるかを尋ねたりできます。

照会ツールはモデルが選び、金額はプログラムが計算します。キャンバスの案件照会ツールを使えるのは、案件全体の読み取りを許可したローカルモデルだけです。グラフにない取引も照会の対象になります。

<details>
<summary>Agent のコマンドメニューから権限を確認。</summary>

<p align="center"><a href="assets/commands-motion.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/commands-motion.webp"><img src="assets/commands.webp" alt="左の口座グラフに水色の矢印、右の Agent にはコマンドメニューが表示され、権限の項目にフォーカスがあります。" width="1200"></picture></a></p>

<p align="center"><sub>左で口座間の線を選び、右で Agent のコマンドメニューを開いています。<br><a href="assets/commands.webp?raw=1">原寸の静止画</a> &nbsp;·&nbsp; <a href="assets/commands-motion.webp?raw=1">操作を見る</a></sub></p>

<p align="center"><a href="assets/askdraft.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/askdraft.webp"><img src="assets/agent.webp" alt="左で線を選ぶと、右で Agent を開いて質問を入力します。まだ送信していません。" width="1200"></picture></a></p>

<p align="center"><sub>手動で閲覧のみに設定しました。質問は未送信です。<br><a href="assets/agent.webp?raw=1">原寸の静止画</a> &nbsp;·&nbsp; <a href="assets/askdraft.webp?raw=1">操作を見る</a></sub></p>

</details>

> Agent の初期設定は「完全权限」です。ローカルファイルとネットワークにアクセスできます。外部モデル、プラグイン、MCP サービスはパソコンの外に情報を送信することがあります。有効にする前に権限、送信先、送信範囲を確認してください。

<p><a href="../../docs/case-database-tools.md">案件照会の権限</a> &nbsp;·&nbsp; <a href="../../desktop/harness/policy/README.md">Agent の権限</a></p>

## 一本の線には、どの取引が含まれるか

矢印は支払元の口座から受取口座に向かいます。線を選んで Enter キーを押すと、グラフの横に件数、合計額、個別の取引が表示されます。

<p align="center"><a href="assets/follow.mp4?raw=1"><img src="assets/trace.webp" alt="食品会社から運送会社への矢印を右クリックし、円形メニューで資金の行き先を調べる項目を選んだ画面。" width="1200"></a></p>

<p align="center"><sub>口座を右クリックすると取引一覧が、矢印を右クリックすると出金先を調べるメニューが開きます。12,430.86 元の行き先は未確定です。黄色い点から確認対象を開きます。<br><a href="assets/follow.mp4?raw=1">右クリックで追跡する（42 秒）</a> &nbsp;·&nbsp; <a href="assets/trace.webp?raw=1">原寸で見る</a> &nbsp;·&nbsp; <a href="assets/inquiry.webp?raw=1">口座のメニュー</a> &nbsp;·&nbsp; <a href="assets/outbound.webp?raw=1">要確認の取引</a></sub></p>

「追踪核对」から「明细」を開くと、元のファイル名、行番号、取り込み時の値を確認できます。

<details>
<summary>元の行を見る</summary>

<p align="center"><a href="assets/direction.webp?raw=1"><img src="assets/direction.webp" alt="ウィンドウ全体。選択中の線に対応する取引が右側に 2 件表示されています。" width="1200"></a></p>

<p align="center"><sub>同じ方向の振込をグラフの横で一件ずつ確認できます。</sub></p>

<p align="center"><a href="assets/original.webp?raw=1"><img src="assets/original.webp" alt="元の記録を開いた画面。ファイル名、シート名、元の行番号、入出金の区分が表示されています。" width="1200"></a></p>

<p align="center"><sub>「北仓运费.csv」の 8 行目に、4 月の定期便の運賃 12,430.86 元と照合番号 DZ-2604-17 が記載されています。</sub></p>

</details>

## 資金の分岐と合流をたどる

矢印をたどって振込先の分岐を、逆にたどって入金元を調べます。複数の経路から入金を受けた口座も探せます。

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/branches-dark.svg"><img src="assets/branches.svg" width="710" alt="口座 A から B と C に、B と C からそれぞれ D に支払いがある例。矢印は支払いの向きだけを表します。"></picture></p>

<p align="center"><sub>支払いの向きを示す図 · 分岐と合流</sub></p>

時系列で再生すると振込の前後関係がわかります。出発点に戻る経路は循環検出で探せます。

<p align="center"><a href="assets/chronology.webp?raw=1"><picture><source media="(prefers-reduced-motion: no-preference)" srcset="assets/chronology.webp"><img src="assets/dates.webp" alt="時系列再生中のウィンドウ全体。各取引の時刻になるとグラフに振込が追加されます。" width="1200"></picture></a></p>

<p align="center"><sub>取引時刻の順に再生して、どの関係が先に現れたかを確認します。<br><a href="assets/dates.webp?raw=1">原寸の静止画</a> &nbsp;·&nbsp; <a href="assets/chronology.webp?raw=1">操作を見る</a></sub></p>

経路がつながっていても、同じ資金がすべての口座を経由したとは限りません。取引の性質も経路だけでは判断できません。経路と循環の探索には対象範囲、経由数、結果件数の上限があります。

<details>
<summary>ほかの画面を原寸で見る</summary>

<p align="center"><a href="assets/overview.webp?raw=1"><img src="assets/overview.webp" alt="循迹 FundsTrace のウィンドウ全体。左に取引一覧、右に口座間の入出金を示す矢印があります。" width="1200"></a></p>

<p align="center"><sub>左側で取引を照合し、右側で口座間の関係を確認します。</sub></p>

<p align="center"><a href="assets/hero.webp?raw=1"><img src="assets/hero.webp" alt="循迹の画面全体。資金が左から右へ分岐・合流し、選択した関係は水色の矢印で示されています。" width="1200"></a></p>

<p align="center"><sub>線の太さは金額を表し、水色は選択中の線を示します。</sub></p>

キャンバスごとに口座をまとめ、注釈を付け、配置を保存できます。 <a href="../../docs/workspace-guide.md">ワークスペースの使い方</a>

</details>

## 二つの明細に載った一つの振込

銀行や決済事業者の Excel、CSV、読み取りに対応した PDF の明細をまとめて取り込み、日時、口座番号、金額、入出金の区分を列ごとに確認します。

支払側の出金と受取側の入金が同じ振込だと確認できたら、両方の記録を残したまま 1 件として集計します。未確認の記録は別々に数え、金額は通貨ごとに集計します。

<details>
<summary>取り込み結果で、元の列名と項目の対応を確認できます。</summary>

<p align="center"><a href="assets/reception.webp?raw=1"><img src="assets/reception.webp" alt="取り込み結果の画面全体。元の列名、認識した項目、元の値が並んでいます。" width="1200"></a></p>

<p align="center"><sub>取り込み結果で、元の列名と項目の対応を確認できます。</sub></p>

<p align="center"><a href="assets/register.webp?raw=1"><img src="assets/register.webp" alt="案件と取り込みの画面に口座、取引時刻、入出金区分、金額が並んでいます。" width="1200"></a></p>

<p align="center"><sub>取引一覧には、各振込の入出金区分が残ります。</sub></p>

</details>

<p><a href="../../docs/import-lifecycle.md">取り込みと復旧</a> &nbsp;·&nbsp; <a href="../../docs/money-contract.md">金額と通貨</a></p>

## Wiki の引用から原文へ

ナレッジベースのエンジンをインストールし、必要なモデルを設定すると、案件内の資料を検索し、Wiki の引用から原文を確認できます。

<p align="center"><a href="assets/library.mp4?raw=1"><img src="assets/library.webp" alt="オフライン画面の 4 月分運賃の照合メモ。入金 2 件と差額、右側に関連項目が並んでいます。" width="1200"></a></p>

<p align="center"><sub>夜間運賃に荷役料は含まれるか。引用をたどって運賃表の原文を確認します。架空の資料 7 点を手作業で整理し、オフラインの閲覧専用画面で収録しました。<br><a href="assets/library.mp4?raw=1">引用元を確認する（35 秒）</a> &nbsp;·&nbsp; <a href="assets/library.webp?raw=1">原寸で見る</a> &nbsp;·&nbsp; <a href="assets/library-links.webp?raw=1">ナレッジグラフを見る</a> &nbsp;·&nbsp; <a href="assets/library-source.webp?raw=1">運賃表を見る</a></sub></p>

場所を一意に特定できる場合は、元の行またはセルが開きます。特定できない場合は参照元ファイルで確認します。共通ライブラリは参考資料です。Wiki の要約は、元の資料とは別の独立した証拠にはなりません。 <a href="../../docs/knowledge/background-lookup.md">引用元の確認</a>

<details>
<summary>ナレッジベースと Wiki で引用元を確認する流れ</summary>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/ja/wiki-dark.svg"><img src="assets/figures/ja/wiki.svg" width="710" alt="Wiki の引用から場所を特定できれば元の行またはセルへ、できなければ参照元ファイルへ移ります。"></picture></p>

</details>

## 2+1 で再審査を行う条件

列の用途、二つの記録が同じ振込を指すかどうか、資金の行き先は、まずルールで判定します。

2+1 を有効にすると、元資料があり条件を満たす未決項目を二つのローカルモデルがそれぞれ判定します。意見が分かれたり確信度が低かったりする場合、DeepSeek Harness が再審査を取りまとめます。

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/ja/review-dark.svg"><img src="assets/figures/ja/review.svg" width="680" alt="二つのモデルが独立して判定し、必要な場合だけ再審査します。採用には元資料の検証が必要です。"></picture></p>

結果を採用する前に、プログラムが元資料を読み直して検証します。判断がつかない項目は人が確認します。

2+1 の動作は Windows 版のビルド、ローカルモデル、実行環境に依存します。0.2.1 のソースにある Windows 向け設定では、隔離環境での再審査は初期状態で無効です。 <a href="../../docs/decision-acceptance.md">再審査の条件</a>

## 書き出す範囲は形式によって変わります

- PNG、PDF、操作可能な HTML グラフには、現在表示中の範囲が出力されます。
- Excel には、非表示の線に対応する取引を含め、このキャンバスで追跡した全取引が入ります。
- 案件全体の HTML レポートは、前回分析に成功したときの条件で再計算します。

<p align="center"><a href="assets/scope.mp4?raw=1"><img src="assets/scope.webp" alt="PNG の出力画面に、絞り込み後の口座が 16 件中 11 件、関係が 17 件中 11 件と表示されています。" width="1200"></a></p>

<p align="center"><sub>期間を 5 月 9 日までに絞ると、図に残るのは 15 件です。Excel の出力対象は、このキャンバスで追跡した全 22 件のままです。<br><a href="assets/scope.mp4?raw=1">出力範囲を比較する（25 秒）</a> &nbsp;·&nbsp; <a href="assets/scope.webp?raw=1">原寸で見る</a> &nbsp;·&nbsp; <a href="assets/interval.webp?raw=1">対象期間を見る</a> &nbsp;·&nbsp; <a href="assets/workbook.webp?raw=1">Excel の出力範囲を見る</a></sub></p>

書き出したファイルを共有する前に、機密情報と非表示の線に対応する取引を確認してください。 <a href="../../docs/workspace-guide.md">ワークスペースの使い方</a>

中国語の画面は 0.2.1 のソースから架空のデータで撮影しました。インストールできるバージョンはダウンロードページをご覧ください。

## Windows で使う

<p><a href="https://fundstrace.cn/download.html">Windows 版のダウンロード</a> &nbsp;·&nbsp; <a href="https://github.com/Eysn0130/FundsTrace/releases/latest">公開済みのリリース</a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/download.html#hardware">システム要件</a> &nbsp;·&nbsp; <a href="../../docs/desktop-delivery.md">インストールと更新</a></p>

ダウンロードページで公開済みの Windows x64 版とシステム要件を確認できます。署名のないインストーラーは、入手元とチェックサムを確認してから実行してください。

更新前にアプリを終了し、データディレクトリと元資料をバックアップしてください。0.2.1 は専用の <code>data-v2</code> ディレクトリを使います。旧 <code>data</code> の案件は自動では移行されません。

案件はパソコン内に保存します。<code>.fundcase</code> には取り込んだ元ファイルが含まれないので、別にバックアップしてください。取り込みと追跡にはモデルが不要です。ローカル推論用のモデルは別途ダウンロードするか、オフラインで取り込めます。 <a href="https://fundstrace.cn/docs.html#data">データとバックアップ</a>

## パソコン内での仕組み

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/figures/ja/layers-dark.svg"><img src="assets/figures/ja/layers.svg" width="760" alt="Electron がデスクトップとサービスを管理し、FastAPI を介して Python に接続します。案件データは DuckDB に、元資料は別に保存します。"></picture></p>

<p align="center"><sub>デスクトップとローカルデータの関係</sub></p>

- <a href="https://www.electronjs.org/">Electron</a> がウィンドウとローカルの Python サービスを管理します。口座間の関係は <a href="https://g6.antv.antgroup.com/">G6</a> で描画し、案件と取り込みのパネルには <a href="https://react.dev/">React</a> を使用しています。
- <a href="https://fastapi.tiangolo.com/">FastAPI</a> が案件 API を提供し、<a href="https://duckdb.org/">DuckDB</a> が案件データを保存します。<a href="https://rust-lang.org/">Rust</a> モジュールは XLSX の一部のセルと、取り込み時の一時データの符号化・復号を扱います。
- ローカル推論には <a href="https://github.com/ggml-org/llama.cpp">llama.cpp</a>、ナレッジベースには <a href="https://github.com/Tencent/WeKnora">WeKnora</a> Lite を使用しています。
- Agent は <a href="https://github.com/deepseek-ai/deepseek-harness">DeepSeek Harness</a>（DSH）を使用します。キャンバスのプラグインは Skills で照合手順を、MCP で読み取り専用の案件照会ツールを提供します。

<p><a href="../../docs/evolution.md">設計と変遷</a> &nbsp;·&nbsp; <a href="../../docs/api-contract.md">API 仕様</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">第三者に関する表示</a></p>

<details>
<summary>ソースとドキュメント</summary>

<p><a href="../../design-qa.md">デザイン検証</a> &nbsp;·&nbsp; <a href="../../docs/performance.md">性能の測定方法</a> &nbsp;·&nbsp; <a href="../../docs/brand/README.md">ブランド素材</a> &nbsp;·&nbsp; <a href="../../docs/source-boundaries.md">ソースとデータの取り扱い</a> &nbsp;·&nbsp; <a href="../../CONTRIBUTING.md">貢献ガイド</a></p>

**ソースから架空データで試す**

POSIX シェルでリポジトリのルートに移動します。Python 3.11、Node 22.22.1 と uv を使い、端末に表示されたローカル URL を開きます。Ctrl+C で終了すると一時データが削除されます。

~~~sh
uv venv --python 3.11
uv pip sync requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/preview_synthetic.py
~~~

</details>

## 開発に参加する

列の認識が違っていたり、説明にわかりにくい箇所があったりしたら、ぜひお知らせください。

- <a href="https://github.com/Eysn0130/FundsTrace/issues">問題を報告</a> · OS、アプリのバージョン、再現手順、期待した結果、実際の結果を記載してください。添付するのは再現に必要な最小限の架空データだけにしてください。実際の取引、元資料、秘密鍵や認証情報、ローカルのデータディレクトリは送らないでください。
- <a href="../../CONTRIBUTING.md">貢献ガイド</a> · コードを変更する前に、貢献ガイドとデータの取り扱い規則をご覧ください。変更は一つの課題に絞り、関連テストと検証結果を添えてください。外部からの貢献には、許諾する権利の範囲を別途確認する必要があります。 <a href="../../docs/source-boundaries.md">ソースとデータの取り扱い</a>

問題の再現、明細形式の確認、コードや文書の改善にご協力くださる皆さまに感謝します。

<a href="https://github.com/Eysn0130/FundsTrace/graphs/contributors">GitHub の貢献者</a> &nbsp; <a href="#star-history"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/star-link-dark.svg"><img src="assets/star-link.svg" width="173" alt="スターの推移を見る"></picture></a>

## ライセンス

循迹 FundsTrace は「循迹 FundsTrace 社区使用与源码许可协议 1.0」に基づきソースを公開しています。中国語原文が優先します。個人の学習、研究、非商用の個人分析は無償です。一般条項では、組織による試用や利用、商用利用、第三者向けのオンラインサービスには事前の書面による許可が必要です。

改変版を配布する場合は、通知を保持し、対応するソースをすべて公開する必要があります。過去の MIT 許諾、第三者の権利、特別許諾は引き続き有効です。

<p><a href="../../LICENSE">中国語原文と英語の参考訳</a> &nbsp;·&nbsp; <a href="../../docs/licensing.en.md">ライセンスの説明と問い合わせ先</a> &nbsp;·&nbsp; <a href="../../THIRD_PARTY_NOTICES.md">第三者に関する表示</a> &nbsp;·&nbsp; <a href="share.md#ja">FundsTrace を紹介する</a></p>

## Star History

<p align="center"><a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/stars-dark.svg"><img src="assets/stars.svg" width="580" alt="GitHub のスター数は 2026 年 11 月 1 日に 3、12 月 1 日に 6、12 月 29 日に 7。"></picture></a></p>

<p align="center"><sub>公開されているスター数の観測 3 回分です。線は観測点だけを結んでいます。 <a href="https://www.star-history.com/#Eysn0130/FundsTrace&amp;Date">Star History で見る</a></sub></p>
