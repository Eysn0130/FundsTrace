<p align="center"><a href="../README.md">简体中文</a> &nbsp;·&nbsp; <a href="README.en.md">English</a> &nbsp;·&nbsp; <strong>繁體中文</strong></p>

<h1 align="center"><img src="../../docs/brand/icons/icon-256.png" width="64" height="64" alt=""> <br>循迹 FundsTrace</h1>

<p align="center"><strong>在圖上追蹤金流，逐筆核對原始交易。</strong><br>桌面金流追蹤與案件分析 · 0.2.1</p>

<p align="center"><a href="https://fundstrace.cn/"><strong>官網</strong></a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/docs.html"><strong>使用指南</strong></a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/download.html"><strong>Windows 下載</strong></a></p>

<a href="assets/workspace.webp">
  <picture>
    <source media="(max-width: 700px)" srcset="assets/linked-mobile.webp">
    <img src="assets/linked.webp" alt="工作畫面中選取的帳戶連線與對應交易明細，箭頭標示付款方向。" width="1200">
  </picture>
</a>

<p align="center"><sub>循迹 0.2.1 工作畫面實拍 · 模擬資料<br><a href="assets/workspace.webp">查看完整工作畫面</a> · <a href="assets/source.webp">原始紀錄截圖</a></sub></p>

把不同帳戶的交易放在同一張圖上。箭頭指向收款方，連線上的金額與筆數可以逐筆查證。

## 對照不同格式的交易欄位

匯入銀行與支付機構的 Excel、CSV 或可辨識的 PDF 對帳單。依照欄位對應表，核對時間、帳號、金額及收支方向。匯入紀錄分別列出已匯入、重複及待核對的資料，方便回查來源檔案。

<a href="assets/mapping.webp"><img src="assets/mapping.webp" width="620" alt="匯入面板列出原始欄名、對應欄位及辨識狀態。"></a>

[查看欄位對應](assets/mapping.webp) · [匯入與復原](../../docs/import-lifecycle.md)

**核對雙方帳簿**

付款方的支出與收款方的入帳可能來自同一筆轉帳。確認後統計只計一次，雙方的原始紀錄都會保留。證據不足時仍分開計算，待確認的紀錄另行列出。金額依幣別分開計算，保留小數點後兩位。

<details>
<summary>付款方向與統計方式</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/payments-zh-TW-dark.svg">
  <img src="assets/payments-zh-TW.svg" width="480" alt="付款帳戶指向收款帳戶。雙方各有一筆紀錄，確認同筆後依幣別計一次，未確認時分開計算。">
</picture>

同筆認定示意 · 保留雙方原始紀錄

</details>

## 沿帳戶往來追查來源與去向

從一筆交易往前查來源、往後看去向。在圖上找出金流分散與匯集的帳戶，用迴圈偵測找出繞回起點的路徑。

設定時間範圍，依時間順序重播有時間紀錄的交易。路徑相通無法證明同一筆資金依序流轉，各段金額也不能相加當作本金。

路徑與迴圈搜尋有範圍與數量限制，結果未必涵蓋所有路徑。 [金額與幣別規則](../../docs/money-contract.md)

**為不同的查核工作保留各自的畫布**

同一案件可儲存多張畫布。將相關帳戶分組、加入註記、固定位置，切換檢視時便能保留整理好的關係圖。 [查看分析工具](assets/analytics.webp)

## 從連線查回原始交易列

選取連線，按 Enter 開啟「资金流向」。按「追踪核对」，再按交易旁的「明细」，核對原始檔名、列號與欄位。若原始檔仍在，可按「查看原件」繼續核對。

<a href="assets/source.webp"><img src="assets/record.webp" alt="原始紀錄顯示來源檔案、原始列號、交易序號、雙方帳號及收支方向。" width="380"></a>

[查看資金流向面板](assets/details.webp) · [原始紀錄截圖](assets/source.webp) · [從關係圖到原始紀錄](assets/flow-zh-TW.svg)

## 查核助手回答所引用的資料

在 Agent 面板中，經授權的本機模型可透過唯讀工具查詢本案交易。搜尋知識庫或閱讀 Wiki 條目，再循引文核對原文。

規則無法判定時，啟用的 2+1 核對會由兩個本機模型獨立判斷。意見不同或信心不足時，由 DeepSeek Harness 協調複審，程式還須重新讀取原始檔查證。未通過的項目保留給人工核對。2+1 複審須視作業系統版本、本機模型及執行設定而定。

[案件查核工具](../../docs/case-database-tools.md) · [知識庫引文](../../docs/knowledge/background-lookup.md) · [查核與複審條件](../../docs/decision-acceptance.md)

## 匯出前，先確認範圍

PNG、PDF 及互動式 HTML 關係圖保留目前顯示範圍。Excel 包含目前畫布上的全部追蹤交易，即使部分連線已隱藏。在「全案分析」產生 HTML 報告時，程式會依上次分析成功的參數重新計算。

[查看匯出設定](assets/export.webp) · [工作環境指南](../../docs/workspace-guide.md)

## 在 Windows 上使用循迹

[Windows 版本與下載](https://fundstrace.cn/download.html) · [GitHub 最新發行版](https://github.com/Eysn0130/FundsTrace/releases/latest) · [系統需求](https://fundstrace.cn/download.html#hardware) · [安裝與升級說明](../../docs/desktop-delivery.md)

請在版本頁核對 Windows x64 安裝檔及對應說明。使用未簽章的預覽版前，先確認來源與校驗值。

升級前先關閉程式，備份資料目錄和原始檔。0.2.1 使用獨立的 `data-v2` 目錄，不會自動移轉舊 `data` 目錄裡的案件。

**哪些資料留在這部電腦？**

案件資料儲存在本機。移轉用的 `.fundcase` 案件包不含上傳的原始檔，請另外備份。一般匯入與追蹤無須下載模型。本機模型的權重可另外下載或離線匯入。

外部模型、外掛或 MCP 服務可能將所選內容傳到外部。啟用前請確認服務提供者、權限及傳送範圍，分享匯出檔前請檢查敏感欄位。 [資料與備份](https://fundstrace.cn/docs.html#data)

## 桌面工作環境如何運作

- [Electron](https://www.electronjs.org/) 管理視窗和本機 Python 服務。[G6](https://g6.antv.antgroup.com/) 繪製帳戶關係，[React](https://react.dev/) 提供案件與匯入面板。
- [FastAPI](https://fastapi.tiangolo.com/) 提供案件介面，[DuckDB](https://duckdb.org/) 儲存案件資料。[Rust](https://rust-lang.org/) 模組處理部分 XLSX 儲存格及匯入暫存編解碼，其餘交由 Python 處理。
- [llama.cpp](https://github.com/ggml-org/llama.cpp) 提供本機推論執行環境。Agent 面板採用 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（DSH）。案件外掛透過 Skills 提供查核步驟，透過 MCP 提供唯讀查核工具。
- 知識庫採用 [WeKnora](https://github.com/Tencent/WeKnora) Lite。

[助手與外掛設定](../../desktop/harness/policy/README.md) · [元件與第三方聲明](../../THIRD_PARTY_NOTICES.md)

<details>
<summary>原始碼、架構與貢獻</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/architecture-zh-TW-dark.svg">
  <img src="assets/architecture-zh-TW.svg" width="480" alt="Electron 管理視窗和本機 Python 服務。G6 與 React 透過 FastAPI 存取案件服務，DuckDB 儲存案件資料，上傳的原始檔另存。">
</picture>

本機資料流程示意 · 另行確認連網服務權限

[架構與演進](../../docs/evolution.md) · [介面規格](../../docs/api-contract.md) · [金額與幣別規則](../../docs/money-contract.md) · [效能量測方法](../../docs/performance.md) · [設計驗收](../../design-qa.md) · [品牌資源](../../docs/brand/README.md)

</details>

<details>
<summary>從原始碼執行一次性模擬預覽</summary>

在儲存庫根目錄使用 Python 3.11、Node 22.22.1 和 uv。開啟終端機顯示的本機網址，結束預覽後會清除暫存資料。

```sh
uv venv --python 3.11
uv pip sync requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/preview_synthetic.py
```

[開發與貢獻](../../CONTRIBUTING.md)

</details>

## 使用授權

循迹採用《循迹 FundsTrace 社区使用与源码许可协议 1.0》，可檢視原始碼，以簡體中文原文為準。個人學習、研究及非商業個人分析免費。

依一般條款，機構試用或部署、商業使用及對外提供線上服務須先取得書面授權。散布修改版須公開完整對應原始碼並保留聲明，既有 MIT 權利、特別授權及第三方授權仍有效。

[簡體中文授權原文及英文參考譯文](../../LICENSE) · [授權說明與聯絡方式](../../docs/licensing.md) · [開發與貢獻](../../CONTRIBUTING.md) · [分享循迹](share.md#zh-tw)

<sub>關係圖、表格及原始紀錄均取自 0.2.1 原始碼的模擬預覽。 截圖保留軟體的簡體中文介面。</sub>
