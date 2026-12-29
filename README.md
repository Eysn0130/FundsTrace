<h1 align="center"><img alt="" src="docs/brand/icons/icon-256.png" width="112" height="112"><br>循迹 FundsTrace</h1>

<p align="center"><strong>循着资金轨迹，理清往来脉络。</strong><br>本地资金追踪与案件分析工具<br><sub>Local transaction tracing and case analysis.</sub></p>

<p align="center">
  <a href="https://github.com/Eysn0130/FundsTrace/releases/latest"><img src="https://img.shields.io/github/v/release/Eysn0130/FundsTrace?style=flat-square&amp;color=24558A&amp;label=release" alt="GitHub 最新发布版本"></a>
  <a href="docs/desktop-delivery.md"><img src="https://img.shields.io/badge/Windows-x64-151A1E?style=flat-square" alt="平台：Windows x64"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Source--Available%201.0-151A1E?style=flat-square" alt="许可证：循迹 FundsTrace 社区使用与源码许可协议 1.0（源码可见）"></a>
</p>

<p align="center"><strong><a href="https://github.com/Eysn0130/FundsTrace/releases/latest">下载 Windows 版</a></strong> &nbsp; · &nbsp; <a href="docs/workspace-guide.md">使用指南</a> &nbsp; · &nbsp; <a href="#操作演示">操作演示</a></p>

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/showcase/startup-wait-poster.png">
  <img alt="循迹 FundsTrace 启动动画：A 原版 Logo，中英文排版，工作台背景与持续滑动的加载条。" src="docs/media/showcase/startup-wait.png" width="1080">
</picture>

<p align="center"><sub>启动动画预览 · 合成工作台背景 · <a href="docs/media/showcase/startup-wait-poster.png">静态封面</a> · <a href="docs/showcase-validation.md">素材说明</a></sub></p>

## 从流水到图谱

循迹 FundsTrace 把流水核对、账户关系和交易路径放在同一个本地工作台中，帮助你沿资金来源与去向整理分析线索。数据按案件组织，图谱与流水可以相互核对。

| 工作环节 | 你可以做什么 |
| --- | --- |
| 流水核对 | 导入 CSV / XLSX，确认字段与本方账号，按账号、金额和日期等条件筛选交易 |
| 资金追踪 | 沿来源或去向追踪账户往来，结合路径、环路等分析结果复核线索 |
| 图谱整理 | 调整布局、添加标注，用多个画布保存不同的分析视角 |
| 结果交付 | 导出图谱、追踪流水和分析报告，通过案件包迁移案件 |

### 0.2.1 开发预览

本分支可从“导入流水”选择微信支付、支付宝个人账单及已识别的机构明细。打开支付流水详情可回查原行和银行候选。查看[五份合成示例和核对步骤](docs/examples/wallet/README.md)、[支持范围](docs/automatic-import.md#微信支付和支付宝)与[大案计算说明](docs/rust-compute.md)。

桌面工作台可在右侧与循迹助手对话，在左侧查看网页和案件文件。选中文字、单元格或网页元素即可添加批注。使用前台在线服务时，请先确认发送内容和服务提供方。

Windows 安装版的后台核对使用本机模型。三份权重单独下载，也可离线导入。系统报告的物理内存低于 14 GiB 时，仍可使用普通导入、核对和追踪。当前 Windows 候选保留隔离复审开关关闭的设置。核对进度和未决项均回到对应的业务位置。详见[桌面交付说明](docs/desktop-delivery.md)。

## 快速上手

下载 [Windows x64 安装包](https://github.com/Eysn0130/FundsTrace/releases/latest)，安装后开始使用。当前提供未签名预览版，安装与升级说明见[桌面交付文档](docs/desktop-delivery.md)。

1. **导入流水**：新建案件，选择 CSV / XLSX，核对预览、字段和本方账号。
2. **追踪资金**：筛选交易，选择追踪起点和方向，查看账户关系与交易路径。
3. **保存结果**：整理图谱与标注，保存画布，导出所需的图谱、流水或报告。

[下载合成样例 CSV](docs/examples/harbor-path/fundstrace-synthetic.csv?raw=1) · [XLSX](docs/examples/harbor-path/fundstrace-synthetic.xlsx?raw=1) · [跟做步骤与示例结果](docs/examples/harbor-path/README.md)

## 操作演示

### 导入与核对

选择文件、确认字段、检查预览，再提交导入。导入记录与来源关联保留在当前案件中。

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/showcase/import-poster.png">
  <img alt="数据导入 GIF：选择合成文件，核对字段和 12 行预览，确认导入，显示新增 12 笔、重复 0 笔。" src="docs/media/showcase/import-demo.gif" width="1080">
</picture>

[查看静态封面](docs/media/showcase/import-poster.png) · [原始界面](docs/media/showcase/import-mapping.png)

### 资金追踪与研判

支持环路检测、快进快出、离群画像与路径追踪。下面选择起终点、查看路径，再生成 HTML 报告。

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/showcase/analysis-poster.png">
  <img alt="数据分析 GIF：设置云杉工坊至远帆供应、最大 3 跳，得到 6 条交易路径，生成 HTML 分析报告。" src="docs/media/showcase/analysis-demo.gif" width="1080">
</picture>

[查看静态封面](docs/media/showcase/analysis-poster.png) · [完整分析界面](docs/media/showcase/analysis-results.png) · [下载示例报告](docs/examples/harbor-path/exports/analysis-report.html?raw=1)

<sub>示例均为合成数据。路径金额按交易边累加，非去重本金；分析结果需人工复核。</sub>

### 图谱整理与结果交付

调整布局、标注关系，用多画布保存不同的分析视角。图谱可导出 PNG / HTML / PDF，当前画布的追踪流水可导出 Excel，案件可通过 `.fundcase` 迁移。

[完整工作台](docs/media/showcase/workspace.png) · [示例图谱](docs/examples/harbor-path/exports/traced-graph.png) · [示例流水 Excel](docs/examples/harbor-path/exports/tracked-flows.xlsx?raw=1) · [各类导出的范围](docs/workspace-guide.md#分析与导出范围)

## 文档与参与

[使用指南](docs/workspace-guide.md) · [示例数据与操作步骤](docs/examples/harbor-path/README.md) · [开发与贡献](CONTRIBUTING.md)

欢迎提交带合成复现步骤的 [Issue](https://github.com/Eysn0130/FundsTrace/issues) 或范围清楚的 PR。反馈时请勿上传真实案件、身份、账号或照片。案件迁移与完整备份的区别见[案件包说明](docs/import-lifecycle.md#界面与案件包)。

<details>
<summary><strong>开发与架构</strong></summary>

[![FundsTrace 本机架构：Electron Main 管理自己的 Python sidecar 和请求认证；G6 工作台与 React 试点共用 FastAPI 服务；案件数据存入 DuckDB，原件文件独立存储。](docs/media/fundstrace-architecture.svg)](docs/media/fundstrace-architecture.png)

G6 承载追踪图谱，React / TypeScript 提供案件、导入与流水核对试点；Python / FastAPI 共用业务服务，DuckDB 管理案件数据。金额通过十进制字符串契约保留分位与币种。

[架构与演进](docs/evolution.md) · [API 契约](docs/api-contract.md) · [金额契约](docs/money-contract.md) · [代码地图](CONTRIBUTING.md#代码地图与兼容性)

[导入与恢复](docs/import-lifecycle.md) · [性能记录](docs/performance.md) · [设计验收](design-qa.md) · [品牌与展示素材](docs/brand/README.md)

</details>

<details>
<summary><strong>从源码运行一次性合成预览</strong></summary>

使用 Python 3.11、Node 22.22.1；完整环境与测试入口见[贡献指南](CONTRIBUTING.md#环境安装与测试入口)。

```sh
uv venv --python 3.11
uv pip sync requirements-dev.lock
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python scripts/preview_synthetic.py
```

预览打印随机本地地址，退出后清除临时数据。普通运行、Electron 开发、测试与契约检查见[开发与贡献](CONTRIBUTING.md)。

</details>

## 许可 / License

当前维护版本采用自定义的**循迹 FundsTrace 社区使用与源码许可协议 1.0**，源码可见，非 OSI 标准开源。个人非商业使用和开发免费；机构、商业及对第三方在线服务须事先取得书面许可。一般条款下分发修改版须公开完整对应源码并保留通知，禁止未经授权的单独换皮、冒充与转售。历史 MIT、第三方权利及指定贡献者特许见许可说明；免激活启动不等于已获法律授权。

The maintained version uses the custom **FundsTrace Community Use and Source License 1.0**, a source-available license that is not OSI-approved. Personal noncommercial use and development are free; institutional or commercial use and online services for third parties require prior written permission. General distribution terms require complete corresponding source for modifications and retained notices, and prohibit unauthorized standalone rebranding, impersonation and resale. See the guide for historical MIT, third-party rights and designated-contributor permissions. Activation-free startup does not grant legal authorization.

[许可 / License（中英文）](LICENSE)
