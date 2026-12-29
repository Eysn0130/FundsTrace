<p align="center"><strong>简体中文</strong> &nbsp;·&nbsp; <a href="showcase-021/README.en.md">English</a> &nbsp;·&nbsp; <a href="showcase-021/README.zh-TW.md">繁體中文</a></p>

<h1 align="center"><img src="../docs/brand/icons/icon-256.png" width="64" height="64" alt=""> <br>循迹 FundsTrace</h1>

<p align="center"><strong>在图上追踪资金，逐笔核对原始流水。</strong><br>本地资金追踪与案件分析 · 0.2.1</p>

<p align="center"><a href="https://fundstrace.cn/"><strong>官网</strong></a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/docs.html"><strong>使用指南</strong></a> &nbsp;·&nbsp; <a href="https://fundstrace.cn/download.html"><strong>Windows 下载</strong></a></p>

<a href="showcase-021/assets/workspace.webp">
  <picture>
    <source media="(max-width: 700px)" srcset="showcase-021/assets/linked-mobile.webp">
    <img src="showcase-021/assets/linked.webp" alt="工作台上选中的账户连线与对应的转账明细，箭头指示付款方向。" width="1200">
  </picture>
</a>

<p align="center"><sub>循迹 0.2.1 工作台实拍 · 合成数据<br><a href="showcase-021/assets/workspace.webp">查看完整工作台</a> · <a href="showcase-021/assets/source.webp">原始记录截图</a></sub></p>

把不同账户的流水放到一张图上。箭头指向收款方，沿连线可以核对每笔转账。

## 把不同格式的流水对齐

导入银行和支付机构的 Excel、CSV 或可识别的 PDF 账单。在字段映射中核对时间、账号、金额和收支方向。导入记录分别列出已导入、重复和待核对的行，方便回查问题出在哪份文件。

<a href="showcase-021/assets/mapping.webp"><img src="showcase-021/assets/mapping.webp" width="620" alt="导入面板并列显示原始表头、对应字段和识别状态。"></a>

[查看字段映射](showcase-021/assets/mapping.webp) · [导入与恢复](../docs/import-lifecycle.md)

**核对双方账本**

付款方的支出和收款方的入账可能是同一笔转账。确认后统计只计一次，双方原始记录仍可查。证据不足时仍分开计数，待认定的记录单独列出。金额按币种分别计算，精确到分。

<details>
<summary>付款方向与统计口径</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="showcase-021/assets/payments-zh-CN-dark.svg">
  <img src="showcase-021/assets/payments-zh-CN.svg" width="480" alt="付款账户指向收款账户。双方各记一条，确认同笔后按币种计一次，未确认时仍分开统计。">
</picture>

同笔认定示意 · 双方原始记录始终保留

</details>

## 沿账户往来追查来源和去向

从一笔转账出发，查上游来源和下游去向。沿箭头找出分流与汇集的账户，用环路检测查找回到起点的路径。

设定时间窗口，按先后顺序回放带时间的流水。账户相连不能证明同一笔资金依次流转，各段金额也不能相加当作本金。

路径和环路搜索受跳数、搜索范围和结果数量限制。 [金额与币种规则](../docs/money-contract.md)

**在多张画布上分别核对**

同一案件可保存多张画布。把关注的账户分组、加注释、固定布局，切换视角时保留整理好的关系图。 [查看分析工具](showcase-021/assets/analytics.webp)

## 从一条连线查到原始行

选中连线，按 Enter 打开「资金流向」。点「追踪核对」，再点目标流水旁的「明细」，核对原文件名、行号和字段。如果原件仍在，可点「查看原件」对照原文。

<a href="showcase-021/assets/source.webp"><img src="showcase-021/assets/record.webp" alt="原始记录列出来源文件、原行位置、交易流水号、双方账号和收支标志。" width="380"></a>

[查看资金流向面板](showcase-021/assets/details.webp) · [原始记录截图](showcase-021/assets/source.webp) · [从图谱到原始记录](showcase-021/assets/flow-zh-CN.svg)

## 核对助手回答的依据

在 Agent 面板中，可授权本机模型用只读工具查询本案流水。用知识库检索资料或阅读 Wiki 条目，再沿引文核对原文。

规则无法判定时，2+1 核对由两个本地模型分别给出判断。意见不一或把握不足时，由 DeepSeek Harness 协调复审，程序还须回读原件核证。未通过的项目留待人工核对。2+1 复审取决于系统版本、本地模型和运行配置。

[案件查证工具](../docs/case-database-tools.md) · [知识库引文](../docs/knowledge/background-lookup.md) · [核对与复审条件](../docs/decision-acceptance.md)

## 导出前，先看范围

PNG、PDF 和交互式 HTML 图谱保留当前显示范围。Excel 包含当前画布的全部追踪流水，即使部分连线已经隐藏。在「全案分析」生成 HTML 报告时，程序会按上次分析成功时的参数重新计算。

[查看导出设置](showcase-021/assets/export.webp) · [工作台指南](../docs/workspace-guide.md)

## 在 Windows 上使用循迹

[Windows 版本与下载](https://fundstrace.cn/download.html) · [GitHub 最新发布版](https://github.com/Eysn0130/FundsTrace/releases/latest) · [设备要求](https://fundstrace.cn/download.html#hardware) · [安装与升级说明](../docs/desktop-delivery.md)

在版本页核对 Windows x64 安装包和对应说明。使用未签名预览版前，请先确认来源和校验值。

升级前先退出程序，备份数据目录和原件。0.2.1 使用独立的 `data-v2` 目录，不会自动迁入旧 `data` 目录里的案件。

**哪些资料留在本机？**

案件数据保存在本机。迁移用的 `.fundcase` 案件包不含上传原件，请另行备份。普通导入和追踪无需下载模型。本地模型的权重另行下载或离线导入。

外部模型、插件或 MCP 服务可能发送所选内容。启用前核对服务方、权限和发送范围，分享导出文件前检查敏感字段。 [数据与备份](https://fundstrace.cn/docs.html#data)

## 桌面工作台如何运行

- [Electron](https://www.electronjs.org/) 管理窗口和本机 Python 服务。[G6](https://g6.antv.antgroup.com/) 绘制账户关系，[React](https://react.dev/) 负责案件与导入面板。
- [FastAPI](https://fastapi.tiangolo.com/) 提供案件接口，[DuckDB](https://duckdb.org/) 存储案件数据。[Rust](https://rust-lang.org/) 模块处理部分 XLSX 单元格和导入暂存编解码，其余交回 Python。
- [llama.cpp](https://github.com/ggml-org/llama.cpp) 提供本机推理服务。Agent 面板采用 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（DSH）。案件插件通过 Skills 提供查证步骤，通过 MCP 提供只读查证工具。
- 知识库使用 [WeKnora](https://github.com/Tencent/WeKnora) Lite。

[助手与插件配置](../desktop/harness/policy/README.md) · [组件与第三方声明](../THIRD_PARTY_NOTICES.md)

<details>
<summary>源码、架构与贡献</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="showcase-021/assets/architecture-zh-CN-dark.svg">
  <img src="showcase-021/assets/architecture-zh-CN.svg" width="480" alt="Electron 管理窗口和本机 Python 服务。G6 与 React 通过 FastAPI 使用案件服务，DuckDB 保存案件数据，上传原件单独存放。">
</picture>

本机数据路径示意 · 使用联网服务前请检查权限

[架构与演进](../docs/evolution.md) · [接口契约](../docs/api-contract.md) · [金额与币种规则](../docs/money-contract.md) · [性能测量方法](../docs/performance.md) · [设计验收](../design-qa.md) · [品牌资源](../docs/brand/README.md)

</details>

<details>
<summary>从源码运行一次性合成预览</summary>

在仓库根目录使用 Python 3.11、Node 22.22.1 和 uv。打开终端打印的本机地址，退出后临时数据会清除。

```sh
uv venv --python 3.11
uv pip sync requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/preview_synthetic.py
```

[开发与贡献](../CONTRIBUTING.md)

</details>

## 使用许可

循迹采用《循迹 FundsTrace 社区使用与源码许可协议 1.0》，属于源码可见软件，以中文许可原文为准。个人学习、研究和非商业个人分析免费。

一般条款下，机构试用或部署、商业使用及向第三方提供在线服务须事先取得书面许可。分发修改版须公开完整对应源码并保留通知，历史 MIT、特别授权与第三方许可仍然有效。

[中文许可原文与英文参考译文](../LICENSE) · [许可说明与授权联系](../docs/licensing.md) · [开发与贡献](../CONTRIBUTING.md) · [分享循迹](showcase-021/share.md#zh-cn)

<sub>图谱、表格与原始记录均来自 0.2.1 源码的合成预览。</sub>
