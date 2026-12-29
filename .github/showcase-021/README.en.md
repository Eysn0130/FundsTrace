<p align="center"><a href="../README.md">简体中文</a> &nbsp;·&nbsp; <strong>English</strong> &nbsp;·&nbsp; <a href="README.zh-TW.md">繁體中文</a></p>

<h1 align="center"><img src="../../docs/brand/icons/icon-256.png" width="64" height="64" alt=""> <br>循迹 FundsTrace</h1>

<p align="center"><strong>Trace payments on a graph. Verify the original entries.</strong><br>Desktop transaction tracing · 0.2.1</p>

<p align="center"><a href="https://fundstrace.cn/"><strong>Website</strong></a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/docs.html"><strong>Guide</strong></a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/download.html"><strong>Windows downloads</strong></a></p>

<a href="assets/workspace.webp">
  <picture>
    <source media="(max-width: 700px)" srcset="assets/linked-mobile.webp">
    <img src="assets/linked.webp" alt="A selected connection on the account graph and its transaction details. Arrows show the direction of payment." width="1200">
  </picture>
</a>

<p align="center"><sub>FundsTrace 0.2.1 workspace · Synthetic data<br><a href="assets/workspace.webp">View full workspace</a> · <a href="assets/source.webp">Original record screenshot</a></sub></p>

Map statements from multiple accounts on one graph. Arrows point to the payee. Open a connection to check the payments behind its total.

## Match columns across statements

Import bank and payment statements from Excel, CSV or supported PDFs. Check how the columns map to time, account, amount and payment direction. The import history separates imported, duplicate and pending rows so you can trace issues to the file they came from.

<a href="assets/mapping.webp"><img src="assets/mapping.webp" width="620" alt="The import panel pairs each original column with its mapped field and recognition status."></a>

[View column mapping](assets/mapping.webp) · [Imports and recovery](../../docs/import-lifecycle.md)

**Reconcile both sides of a payment**

A debit and a credit can describe the same transfer. Once confirmed, it counts once in the totals and both original entries remain available. Unresolved entries count separately and are flagged for review. Amounts are calculated separately by currency to two decimal places.

<details>
<summary>Payment direction and counting rules</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/payments-en-dark.svg">
  <img src="assets/payments-en.svg" width="480" alt="The arrow runs from payer to payee. Count both entries separately until they are confirmed as one payment. Keep currencies separate.">
</picture>

Counting diagram · Both source entries are retained

</details>

## Trace incoming and outgoing payments

Start from a transaction and trace payments in either direction. See where transfers split or converge, and use cycle detection to find routes back to the starting account.

Set a time window and replay timestamped payments in order. A connected path alone does not prove that the same funds travelled along it. Adding the amounts across hops does not give the principal.

Path and cycle searches have scope and result limits. They may omit other paths. [Amount and currency rules](../../docs/money-contract.md)

**Keep separate canvases for different lines of inquiry**

Save multiple canvases in one case. Group accounts, add notes and pin positions so you can return to each view without rearranging the graph. [View analysis tools](assets/analytics.webp)

## From a connection to the source row

Select a connection and press Enter to open the payment details (资金流向). Choose 追踪核对, then Details (明细) next to a transaction to check the source filename, row number and fields. If the file is still available, choose 查看原件 to inspect the original.

<a href="assets/source.webp"><img src="assets/record.webp" alt="The original record shows its filename, row number, transaction ID, accounts and direction." width="380"></a>

[View payment details](assets/details.webp) · [Original record screenshot](assets/source.webp) · [From graph to source](assets/flow-en.svg)

## Verify the assistant’s sources

In the Agent panel, an authorised local model can query case transactions through read-only tools. Search the knowledge base or read Wiki entries, then follow citations to check the source material.

When rules leave a decision open, 2+1 checks use two independent local assessments. DeepSeek Harness coordinates a review if the assessments disagree or confidence is low. The software checks the source again before accepting a result. Unresolved items remain for manual review. 2+1 review depends on the OS build, local models and configuration.

[Case review tools](../../docs/case-database-tools.md) · [Knowledge base citations](../../docs/knowledge/background-lookup.md) · [Review criteria](../../docs/decision-acceptance.md)

## Check the scope before exporting

PNG, PDF and interactive HTML graphs use the current view. Excel includes all transactions tracked on the canvas, even when some connections are hidden. Generating an HTML report in 全案分析 reruns the case analysis with the last successful settings.

[View export settings](assets/export.webp) · [Workspace guide](../../docs/workspace-guide.md)

## Run FundsTrace on Windows

[Windows downloads](https://fundstrace.cn/download.html) · [Latest GitHub release](https://github.com/Eysn0130/FundsTrace/releases/latest) · [System requirements](https://fundstrace.cn/download.html#hardware) · [Installation and upgrades](../../docs/desktop-delivery.md)

Check the release notes for the Windows x64 installer. Verify the source and checksum before running an unsigned preview.

Quit the app and back up the data directory and originals before upgrading. Version 0.2.1 uses a separate `data-v2` directory. It does not automatically migrate cases from `data`.

**What stays on your computer?**

Case data lives on your computer. A `.fundcase` transfer omits uploaded originals, so back them up separately. Basic imports and tracing work without model downloads. Download local model weights separately or import them offline.

External models, plugins or MCP services may send selected content off the device. Check the provider, permissions and data scope first. Review exports for sensitive fields before sharing. [Data and backups](https://fundstrace.cn/docs.html#data)

## Inside the desktop app

- [Electron](https://www.electronjs.org/) manages the window and local Python service. [G6](https://g6.antv.antgroup.com/) draws account relationships. [React](https://react.dev/) powers the case and import panels.
- [FastAPI](https://fastapi.tiangolo.com/) exposes the case API. [DuckDB](https://duckdb.org/) stores case data. [Rust](https://rust-lang.org/) handles a subset of XLSX cells and the import staging codec, with Python handling the remaining cases.
- [llama.cpp](https://github.com/ggml-org/llama.cpp) provides the local inference runtime. The Agent panel uses [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) (DSH). Its case plugin supplies review instructions through Skills and read-only case tools through MCP.
- The knowledge base uses [WeKnora](https://github.com/Tencent/WeKnora) Lite.

[Agent and plugin configuration](../../desktop/harness/policy/README.md) · [Components and notices](../../THIRD_PARTY_NOTICES.md)

<details>
<summary>Source, architecture and contributing</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/architecture-en-dark.svg">
  <img src="assets/architecture-en.svg" width="480" alt="Electron manages the window and local Python service. G6 and React use the case service through FastAPI. DuckDB holds case data. Uploaded originals are stored separately.">
</picture>

Local data flow · Check permissions for connected services separately

[Architecture and evolution](../../docs/evolution.md) · [API contract](../../docs/api-contract.md) · [Amount and currency rules](../../docs/money-contract.md) · [Performance methodology](../../docs/performance.md) · [Design QA](../../design-qa.md) · [Brand assets](../../docs/brand/README.md)

</details>

<details>
<summary>Run a disposable synthetic preview from source</summary>

Use Python 3.11, Node 22.22.1 and uv at the repository root. Open the local URL printed in the terminal. Closing the preview removes its temporary data.

```sh
uv venv --python 3.11
uv pip sync requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/preview_synthetic.py
```

[Contributing](../../CONTRIBUTING.md)

</details>

## License

FundsTrace is source-available under the FundsTrace Community Use and Source License 1.0. The Chinese text governs. Personal learning, research and non-commercial personal analysis are free.

Under the general terms, institutional trials or deployments, commercial use and online services for others require prior written permission. Distributing a modified version requires full corresponding source and retained notices. Earlier MIT rights, special grants and third-party licenses remain in effect.

[Chinese license and English reference translation](../../LICENSE) · [Terms and licensing contacts](../../docs/licensing.en.md) · [Contributing](../../CONTRIBUTING.md) · [Share FundsTrace](share.md#en)

<sub>The graph, tables and source records are from a synthetic run of the 0.2.1 source build. Screenshots show the Simplified Chinese interface.</sub>
