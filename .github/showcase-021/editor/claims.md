# 陈述与出处

本页留给编辑和复核者。[简体中文首页](../../README.md)和[站点预览](../site/index.html)共用以下依据。基准为 `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3`，技术链接按仓库内的实际路径给出。界面取自隔离的合成演示。未动线上页面，未验收已安装的 Windows 发行版。

## 读者能查到什么

| 位置与表述 | 第一手来源 | 画面或可复算材料 | 可说到哪里 |
| --- | --- | --- | --- |
| 《第八行》从千户图谱转到北仓运费 | [两组独立的合成数据](continuity.md#两个工作区)、[程序原有的图交互](../../../docs/graph-interaction.md) | [片中各镜与时间](../film.md#film)、[机位与图谱](motion.md) | 开头 1,202 笔、1,024 户里选的是 361,279.92 元。6.9 秒后切到另一个有 22 笔的工作区。纸页、光带和透镜为三维动画。不得把剪辑时长换算成处理速度，也不能把两批材料串成一条路径。 |
| 运费初稿多了 320 元 | [七份材料的对应关系](films.md#共同的拍摄材料) | [计价附件](../assets/library-source.webp)、[意见书](../samples/review.docx)、[样张复算](../checks/verify_samples.py) | 两次发车分别在 22:18、22:43。每车的夜班价 745 元已含装卸。初稿 14,611.65 元多列两次 160 元。仅看银行流水无法判断计价条款。 |
| 图上一条线，对应两笔实付 | [原表](../samples/北仓运费.csv)、[金额口径](../../../docs/money-contract.md) | [Agent 整窗](../assets/north.webp)、[核对依据](../samples/review.canvas) | 岚汀食品向汐桥冷运付款。第 8 行 12,430.86 元，第 11 行 1,860.79 元，合计 14,291.65 元。行号包括表头。运价与装卸费的计算需要另查计价材料。 |
| 可以在图旁提问 | [画布的授权条件](../../../docs/case-database-tools.md)、[设置与权限](../../../desktop/harness/policy/README.md) | [三轮回放](../assets/conversation.mp4?raw=1)、[回放方式](films.md#三轮对话与同一条连线) | 原生会话组件接收预写的流式事件。没有向模型发送材料。不能用这段录像推断模型速度、费用、正确率或联网状态。 |
| 知识库引文与笔记 | [后台查证](../../../docs/knowledge/background-lookup.md)、[Wiki 双链](../../../frontend/knowledge/wiki-links.mjs) | [离线只读演示](../assets/library.mp4?raw=1)、[整窗笔记演示](../assets/citations.mp4?raw=1)、[引用路径](../assets/note-path.webp)、[笔记回读](continuity.md) | 七份材料、21 个手编条目、初始 49 条引用，新增链接后 50 条。三步路径只描述笔记间引用。原文不能唯一定位时查来源。没有跨会话自动记忆的实测依据。 |
| 选线、看原行、查去向 | [图交互](../../../docs/graph-interaction.md)、[右键](../../../static/graph-radial-menu.js)、[工作区](../../../docs/workspace-guide.md) | [独立追踪演示](../assets/follow.mp4?raw=1) | 分清节点「查看流水」与连线「去向」。选线后按 Enter，打开「追踪核对」与「明细」。未唯一判明的去向留待核对。 |
| 双击账户能看直接往来 | [邻域逻辑](../../../static/neighborhood.js)、[工作台](../../../static/app.js) | [五次双击](../assets/meeting.mp4?raw=1)、[分支复算](../checks/verify_samples.py) | 第 16、18 行分别是 3,340.96、4,240.27 元。两个付款人都付给了 FT-8603。相邻关系不能证明资金同一性或法律性质。 |
| 不同规模的图 | [实拍与排布](films.md)、[两组镜头对照](continuity.md) | [128 账户演示](../assets/coast.mp4?raw=1)、[1,024 账户](../assets/field.webp)、[入账](../assets/relay.webp)、[付款](../assets/junction.webp) | 岸桥 158 笔、128 户、134 对。亭岫 1,202 笔、1,024 户、1,065 对。361,279.92 元在同一合成账单的收付两端。展示数据集的规模，不外推产品容量。 |
| 确认同笔后只计一次 | [导入规则](../../../docs/import-lifecycle.md)、[金额口径](../../../docs/money-contract.md)、[采用条件](../../../docs/decision-acceptance.md) | [复审示意图](../assets/figures/zh-CN/review.svg)与各语种的同笔说明 | 两侧账单在认定之前保留独立记录。金额按币种分别汇总。2+1 仅处理符合条件的未决项。[基准首页](../../../README.md)记载 Windows 候选的隔离复审开关关闭。 |
| 画布与导出范围 | [工作台指南](../../../docs/workspace-guide.md#分析与导出范围) | [时间与导出实拍](../assets/scope.mp4?raw=1)、[实测结果](films.md#预览范围与实际导出) | 图谱按显示范围，Excel 为当前画布的追踪流水。本次窗口内 15 笔，Excel 仍为 22 笔。全案报告另按最近成功的分析参数计算。 |
| 文稿、白板、简报 | [文件能力](../../../desktop/harness/workbench/outputs.mjs)、[办公文件渲染](../../../desktop/harness/workbench/office-worker.mjs) | [Word、Canvas、PPT 三份样张](continuity.md#对外样张与复算)、[三页简报](../samples/briefing.pptx?raw=1) | 制片时预先编排，分别打开与核对。商业短片使用页面的立体演绎。没有声称 Agent 在录像中生成这些文件。 |
| 官网上的 48 万元练习 | [官方示例](https://fundstrace.cn/docs.html#examples)、[源码中的同名目录](../../../docs/examples/harbor-path/README.md) | [文件、行号与复算](journey.md) | 12 笔、7 户、8 对。第 6、10 行合计 162,500.50 元。远帆供应共收 4 笔、437,501.00 元。官网与北仓两套账各自独立。 |
| 版本、备份和许可 | [版本](../../../desktop/package.json)、[数据目录](../../../desktop/main.cjs)、[案件包](../../../docs/import-lifecycle.md#界面与案件包)、[中文许可](../../../LICENSE) | [下载说明](https://fundstrace.cn/download.html)、[公开发布入口](https://github.com/Eysn0130/FundsTrace/releases/latest)、[贡献指南](../../../CONTRIBUTING.md) | 0.2.1 为源码版本。没有绑定尚未核实的安装包。新目录与旧版分开，案件包不包含上传的原始文件。免费使用范围见许可原文，源码可见不等于 OSI 开源。 |

## 谁负责哪一层

| 技术与上游 | 对应实现 | 范围 |
| --- | --- | --- |
| [Electron](https://www.electronjs.org/) 与 [FastAPI](https://fastapi.tiangolo.com/) | [桌面进程](../../../desktop/main.cjs)、[应用入口](../../../app/main.py)、[交付](../../../docs/desktop-delivery.md) | 桌面窗口和本机 Python 服务。静态活动页独立运行，不启动案件服务。 |
| [DuckDB](https://duckdb.org/) 与 [Rust](https://rust-lang.org/) | [存储](../../../app/db.py)、[按修订只读快照](../../../app/services/case_database.py)、[XLSX](../../../native/src/sheet.rs)、[暂存编解码](../../../native/src/staged.rs) | 本案只读快照有明确的授权与修订。原件另存。部分工作表可回退到 Python。 |
| [G6](https://g6.antv.antgroup.com/) 与 [React](https://react.dev/) | [工作台](../../../static/app.js)、[导入预览](../../../frontend/src/features/ImportDataPreview.tsx) | G6 承载资金关系。React 用于若干交互面板。不可把资金图、白板和知识图谱当作一种推理。 |
| [React Flow](https://reactflow.dev/) 与 [JSON Canvas](https://jsoncanvas.org/spec/1.0/) | [白板](../../../desktop/harness/client/canvas/src/index.jsx)、[文件读写](../../../desktop/harness/workbench/outputs.mjs) | 文件中的 9 个文字节点和 8 条连线表示核对依据。与支付图的账户数和连线数无关。 |
| [WeKnora](https://github.com/Tencent/WeKnora) Lite 与 [D3 Force](https://d3js.org/d3-force) | [知识库查证](../../../docs/knowledge/background-lookup.md)、[知识图谱排布](../../../frontend/knowledge/graph.jsx) | 引擎、模型、只读查阅和知识图谱布局分开说明。引用不能代替原件。 |
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 与 [LibreOffice](https://www.libreoffice.org/) Kit | [案件 Host](../../../desktop/harness/workbench/host.mjs)、[插件与 Skill](../../../desktop/harness/workbench/canvas-plugin.mjs)、[办公组件](../../../desktop/harness/workbench/office-worker.mjs) | DSH 负责会话与工具装配。画布插件动态注册 case-database Skill，MCP 暴露限定的只读查询。文件预览是另一组件。未把这里的权限约束推广到整个助手。 |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | [本机交付约定](../../../docs/desktop-delivery.md)、[模型与权限](../../../desktop/harness/policy/README.md) | 本机推理运行时与权重分别交付。画布案件查询只对获准查阅全案的本机模型开放，可能包括图外交易。新会话的完全权限、文件访问、外部模型、插件与网络仍需单独评估。 |

以上为技术归属。各方权利见[第三方通知](../../../THIRD_PARTY_NOTICES.md)、[图标规范](../../../docs/brand/README.md)、[旗帜许可](../assets/flags/NOTICE.md)和[中文许可](../../../LICENSE)。此处不表示合作、赞助或推荐。复核具体构建时还须核对其运行清单。不同用途的 Harness 预览与桌面依赖版本和模型文件数量不在本页合并推导。

[正式发行替换条件](target.md) · [编辑取舍](../editorial.md) · [镜头诊断](motion.md)
