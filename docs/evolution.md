# FundsTrace 渐进演进建议

本建议基于源码与公开一手资料；未读取业务数据。**先稳定资金数据契约、拆分职责和实测，再选择新技术。** 文件行数只能提示维护成本，不能证明 Python 是瓶颈。

第二阶段已建立 v1 API、生成契约、合成性能基线及 React 案件／导入／核对试点；具体证据与限制见 [phase-two.md](phase-two.md)、[performance.md](performance.md)。下文有关更大性能样本、完整 React 图谱／导出迁移和真实宿主接入仍属路线研究；已有 G6 图谱和导出继续维护。没有 Rust／Polars 重写，也没有接入 Analytix。未来整合路线见 [analytix-integration.md](analytix-integration.md)。

## 命名与目录

保留仓库名 `funds-trace`，现行对外展示名为 **循迹 FundsTrace**，中文名“循迹”、英文名“FundsTrace”；定位、图标和素材统一见[品牌指南](brand/README.md)。原有技术标识、appId、升级身份和数据目录不随展示文案变更。早期备选品牌讨论不再作为当前命名路线，原态保留在 Git 历史。原 `fund-tracker` 仅作受保护来源，不作为开发工作目录。

当前保持可运行入口，按真实职责逐步迁移；下列目标目录是路线，不要求一次创建所有空层级：

```text
当前                         渐进目标
run.py                       run.py
app/main.py                  app/main.py          # 组装应用与路由
app/analysis_routes.py       app/api/             # 路由与请求/响应契约
app/importer.py              app/services/        # 导入、查询、导出用例
app/analytics.py             app/analytics.py     # 先保留，按热点再拆
app/db.py                    app/storage/         # 连接、事务、查询
app/report.py               app/report.py        # 先保留兼容入口
app/paths.py                 app/paths.py
static/{index.html,          static/              # 迁移期间继续维护
        app.js,style.css}    frontend/src/
static/analysis.*              features/{cases,imports,transactions,graph,exports}/
static/vendor/g6.min.js        components/、api/、styles/
tests/、scripts/             tests/、scripts/、docs/
                             native/              # Rust 模块，见 native/README.md
```

先从 `main.py` 提取一个完整业务用例及必要调用方，避免只按行数切文件。数据库连接与事务仍由统一边界管理；UI 分组不复制数据语义。按用途分离源码、合成样例、测试夹具、生成物和本地运行数据；旧文件名、环境变量及 `.fundcase` 格式保留到有兼容迁移证据时再调整。

### 新文件命名与兼容例外

新 Python 模块及新 Python 脚本用 `snake_case.py`，Python 回归用 `test_<behavior>.py`；新 React 组件用 `PascalCase.tsx`，新 TypeScript 工具和功能文件用 `kebab-case.ts`，对应测试跟随被测文件基名。一般新文档用 `kebab-case.md`，Rust crate 沿用 `snake_case`。其他语言及平台入口遵循既有工具约定，不将 Python 规则泛化为所有脚本。目录按职责组织，避免 `utils2`、`final-new`、`patch_*` 等按修复次数或临时状态命名功能源码。

以下五个既有路径保留为明确的兼容例外：

| 保留路径 | 原因 |
| --- | --- |
| [frontend/src/standalone/browserActions.ts](../frontend/src/standalone/browserActions.ts) | 已采用的浏览器动作模块路径。 |
| [frontend/src/standalone/browserActions.test.ts](../frontend/src/standalone/browserActions.test.ts) | 跟随该模块基名的既有测试。 |
| [frontend/src/standalone/workspaceBridge.ts](../frontend/src/standalone/workspaceBridge.ts) | 已采用的工作台桥接模块路径。 |
| [frontend/src/standalone/workspaceBridge.test.ts](../frontend/src/standalone/workspaceBridge.test.ts) | 跟随该模块基名的既有测试。 |
| [docs/brand/render-showcase-media.py](brand/render-showcase-media.py) | [品牌指南](brand/README.md) 已记录的本地 CLI，保留命令兼容。 |

[.github/pull_request_template.md](../.github/pull_request_template.md) 是平台模板惯例，[docs/licensing.en.md](licensing.en.md) 是语言变体惯例，分别保留，不计入上表五个例外。例外仅限所列路径，不将整个 `standalone/` 放开为 camelCase，也不将所有 Python 工具放开为 kebab-case。

上述五个既有路径本轮保留，不为形式统一重命名或增加 shim。后续确有迁移需求时，先列明实际消费者，再原子同步 imports、测试、HTML／资源、CLI 和文档引用；只有确认存在外部依赖时才评估最小兼容入口。

### 2026-11-12 治理处置

本轮按职责和实际调用关系施工，不用文件行数规定拆分额度：

| 区域 | 实际处置与维护入口 |
| --- | --- |
| 主账号管理 | 从 `main.py` 完整迁出七个入口；[main_account_routes.py](../app/main_account_routes.py) 保留 HTTP／模型／事务边界，[既有 main_accounts 服务](../app/services/main_accounts.py) 集中候选、自动识别和人工标记。其他金额／画像逻辑不随标题搬迁；OpenAPI 与公共行为保持。 |
| 传统菜单 | 移除三个内建单层模型无法到达的分组子环、计时／动画／键盘分支及专属 CSS。单环模型、命令、几何、配色与既有调试输出保持，不预建可配置菜单层。 |
| 图表生命周期 | 实际账户返回问题已按查询所有权和完整绑定修复；包装职责及组合回归见[工作区契约](graph-workspace-plan.md#现有入口与包装次序)。保留经典脚本组装，不再为目录整齐重写整链。 |
| 解析／证据／本金大模块 | 保留冻结版本兼容与完整领域判断；[贡献指南](../CONTRIBUTING.md#来源基础与三类领域判断) 负责导航。只有具体用例证明职责或验证仍难集中时再提取，不把每个历史版本切成独立文件。 |
| 命名与材料 | 保留上表五个兼容例外及平台／语言惯例；生成契约、锁文件、第三方代码和素材独立计量，不当作自有源码压缩。历史计划标明适用日期和后继正文，冻结验收记录不重写。 |

日后修改只同步直接权威正文和受影响入口。源码变化连同实际调用方、资源装载及源码抽取式测试核对；当前实现、已执行检查和未来路线分别表达。

## 数据执行：先 SQL，再试 Polars，最后考虑 Rust

采用 Rust 的现行规则见[2026-12-24 优先用 Rust](#2026-12-24-优先用-rust)。本节其余的 Rust 适用范围和收益门槛是当时的决定，保留作历史记录。

DuckDB 已是原生执行引擎。过滤、分组、窗口和关联优先放在 SQL；导入可先把标准化后的列式数据注册为表，再 `INSERT … SELECT` 批量落库，并保持一次导入的事务与回滚。Excel 的格式识别及字段映射可继续留在 Python。官方明确建议避免逐行插入；把循环搬到 Rust 后仍逐行调用数据库，未必解决原瓶颈。[DuckDB 导入建议](https://duckdb.org/docs/current/guides/performance/import)

Polars 适合需要列式字符串清洗、多步转换的候选路径，可先试其 Python API；lazy 查询支持整体优化，逐元素 Python UDF 仍有调用成本。成本包括另一套表达式、类型转换、依赖体积及重复物化，不能默认替换 pandas 或与 DuckDB 重复计算。[Polars lazy](https://docs.pola.rs/user-guide/lazy/using/)、[UDF 边界](https://docs.pola.rs/user-guide/expressions/user-defined-python-functions/)

Rust/PyO3 只用于剖析确认的 CPU 热点，例如无法合理表达成 SQL 的批量匹配；按数组或批次跨边界，避免每行往返。收益来自具体算法、内存与并行控制；代价是数据转换、错误映射、ABI、跨平台 wheel 与构建链。PyO3 可释放 Python 解释器执行约束，但不会自动消除 I/O、SQL 或前端瓶颈。[PyO3 并行](https://pyo3.rs/main/parallelism)、[分发](https://pyo3.rs/main/building-and-distribution)

建立仅含合成数据的基准：固定硬件、依赖、随机种子，覆盖 1万／10万／100万行及宽表、重复流水、缺失值、中文与异常日期；分别记录解析、清洗、写库、查询、图谱准备和导出，不能只报内部函数耗时。冷启动至少 10 次、预热后至少 30 次，记录中位数、P95、峰值 RSS、磁盘与转换成本。对拍行数、定点金额、方向、日期、原始行来源、聚合口径和失败回滚；账户编号不得数值化丢前导零。

**以下均为建议决策阈值，尚未实测，也不是承诺：**交互查询 P95 持续超过 2秒或导入超过 30秒时先剖析；SQL／批量路径优化后，同一 CPU 热点仍占端到端耗时至少 30%，才做 Rust 小样。小样须在两档以上代表规模让端到端 P95 改善至少 25%，峰值内存不高于基线 10%，全部资金契约与回滚检查通过，且目标系统可离线安装，才考虑合入。Polars 使用同一对拍与端到端收益门槛。阈值应随真实工作规模和用户容忍时间校准。

### 2026-11-06 渐进迁移调整

维护者在上一轮验收后明确要求实际推进 Rust 渐进重构。针对本轮，30% 不再作为拒绝实现的筛选门槛，25% 全链 P95 改善保留为较大阶段目标，不要求每个小模块独自达到。上文固定采样数量也不作为每个增量的要求：先少量配对筛选，只在波动影响采用判断时补采样；样本不足不报告 P95。旧结果和未采用原型保持原记录。

第一增量实际接入有界暂存批量解码：既有压缩 payload、完整性检查、typed JSON 和 Python 值恢复组成一个小接口；Python 继续管理可变对象、来源绑定、索引、资金规则和事务。随后分别处理同事务证据范围重复扫描和完整已提交图请求视图。不得将原生 SQL 耗时归为 Rust 收益，也不将仅覆盖 `_wire/_unwire` 的旧 5.14% 条件估算外推为整个模块上限。

实现、默认启用、合并、发行分别验收。默认启用仍须独立语义检查、包含 FFI 和输出对象构造的重复可观察收益、全链无实质退步、内存与临时存储可控以及相应平台证据。Windows x64 离线加载和正常导入未验证时，限制 Windows 正式采用结论，不阻塞本地实现。完整首增量若无收益，只针对已证原因允许一次边界修正；无新假设则归档，继续交付已证明有效的 SQL／查询改善。

本次完整暂存模块已接入正常导入验证，并完成一次针对中间表示／对象恢复的修正。修正后含FFI的同批对照仍慢约6.7%，未建立模块收益，已归档并恢复原Python候选；不是以旧热点比例拒绝实现。源码、构建、独立语义检查和实际调用记录保留，详见[性能记录中的未采用试验](performance.md#未采用的试验)。后续迁移需要新的可验证假设，不重复同一实验。

随后以已验收来源记账SQL批处理为基线，实际实现三种既有payload策略的批量校验及所需字段投影。包含编码、FFI、返回构造和消费后，复杂775行及金融10k模块中位耗时下降42.10%／45.02%；两个正常入口样本均100%由原生执行，特殊兼容形态保留原Python校验。金融10k两组整链配对仅改善0.31%／2.04%，RSS变化方向不一致；纯校验模块约占整链1.5%。主控据实际收益与双语言规则、兼容层及平台构建的维护成本决定本轮不采用，完整原型归档后精确恢复Python批处理。该结论不否认模块收益，也不是旧阈值或Windows缺证单独否决；没有进行无依据的第二次微调。详见[性能记录中的未采用试验](performance.md#未采用的试验)。原型及原始本机证据留在维护者本地，不是本仓库的构建或复现依赖。

### 2026-12-24 优先用 Rust

维护者决定：以后推进时尽可能用 Rust 实现，收益小也用，避免后期整体换 Rust 时再花一轮重构周期。

- **范围**：原本要用 Python 新写或整体重写的解析、转换和计算，输入输出确定、边界清楚的；口径已定的现有模块也可以主动先换。过滤、分组、关联等 SQL 能表达的仍用 SQL，导入的事务编排不动。
- **不再要求**：上文的热点占比、端到端改善比例、“可观察收益”和“新的可验证假设”不再作为采用条件。
- **仍然要求**：完整操作的耗时和内存无实质退步；Windows x64 可离线安装和加载；第三方许可列全。
- **替换旧实现时另加**：在合成数据和真实原件上与旧实现逐结果对拍一致，包括报错；金额用精确十进制；模块缺失或关闭时旧实现照常工作。全新的功能没有旧实现，用独立真值核对，模块加载失败时明确报错。
- **先不用**：资金口径、方向和同笔等规则还在修改的，定稿前继续用 Python，避免两份口径。已定版本的发行和正确性修复不等 Rust 模块。
- **切回开关**：替换旧实现时保留，并在该 PR 写明什么条件下移除开关和旧实现。

维护者 2026-12-26 补充：在不拖延交付的前提下尽量用 Rust，0.2.1 和以后各版都适用。会拖延交付的，保留现有可用实现，把重构放到以后的版本。目的是减少以后重构和维护的成本。

2026-11 撤回两个原型的决定按当时的条件成立，测量仍可参考：第一个有一层中间表示，修正一次后仍比 Python 慢。再做同类模块时直接构造 Python 对象，并量完整导入，不只量模块本身。

## 前端与图谱选择

React＋TypeScript＋Vite 的价值是组件、类型和状态管理；视觉质量仍依赖信息层级与交互设计。先试一条“案件→导入→表格核对”完整路径，可挂在独立区域或子路径；其余继续使用 `static/`。单个区域只设一个状态所有者。Vite 构建之外还需 `tsc --noEmit`；API 金额建议用十进制字符串，业务校验仍由服务端负责。[React 增量接入](https://react.dev/learn/add-react-to-an-existing-project)、[Vite 类型检查](https://vite.dev/guide/features.html#typescript)

| 图谱方案 | 适用边界与本项目选择 |
| --- | --- |
| G6 | 继续承载资金关系探索；React 包装层负责创建、更新与销毁实例。升级 G6 主版本与 React 迁移分别验证。[官方集成](https://g6.antv.antgroup.com/en/manual/getting-started/integration/react) |
| React Flow | 当产品需要节点表单、连线编辑和工作流编排时评估；现有资金关系图无需因此更换。[项目文档](https://reactflow.dev/learn) |
| AntV X6 | SVG／HTML 节点、吸附等图编辑能力成为明确需求时评估。[项目文档](https://x6.antv.antgroup.com/en/tutorial/getting-started) |
| Cytoscape.js | 图论算法、选择器及关系网络分析成为主要需求时对比；须另测布局、交互和导出。[项目文档](https://js.cytoscape.org/) |

不按演示页或未经复现的节点数量排行。用相同合成图规模测布局、首屏、缩放、选中、筛选及导出；图上合并显示不可改变原始流水和统计口径。只有明确需要桌面安装、系统文件关联、窗口与权限能力时，再评估 [Tauri](https://v2.tauri.app/start/)；它会增加系统 WebView 差异、安装升级与原生权限验收，不是数据加速步骤。

## UI／UX 与开源参考

优先完成可核查的工作流：固定案件上下文；导入前预览映射、导入后显示行数及异常；表格与图谱选择联动并可返回来源流水；过滤条件始终可见；导出明确当前范围、口径与文件内容。金额右对齐，颜色同时配文字或形状，支持键盘焦点、空态、错误恢复和长任务进度；高密度数据界面减少装饰性卡片。

本轮仅用合成数据做了浏览器冒烟：上传、金额预览、导入、上图与案件切换可观察。1280px 截图中顶栏与图谱工具条明显拥挤、部分按钮逐字换行，后续 UI 试点应先重排案件上下文、导入/导出动作及图谱工具分组，再调整视觉主题。这不是完整 UX、可访问性或真实数据验收。

可参考三个原始项目，实施时选一套主要视觉基础，避免并装多套完整组件库：

- [Ant Design Table](https://ant.design/components/table/)：借鉴筛选、固定列、分页与异常信息组织，适合密集表单和数据表；主题仍需结合本项目设计。
- [shadcn/ui](https://ui.shadcn.com/docs)：适合自有品牌和可修改组件；复制进仓库的代码及后续更新由本项目维护。
- [Radix Primitives](https://www.radix-ui.com/primitives/docs/overview/introduction)：可渐进复用对话框、菜单的焦点与键盘机制；无样式基础不等于完整产品设计。

三者已核对上游 [Ant Design MIT](https://github.com/ant-design/ant-design/blob/master/LICENSE)、[shadcn MIT](https://github.com/shadcn-ui/ui/blob/main/LICENSE.md)、[Radix MIT](https://github.com/radix-ui/primitives/blob/main/LICENSE)。灵感参考与代码复制分别记账；复制实质代码须保留版权和许可，图片、图标、字体及第三方模板另查。公开仓库可见不代表当前项目整体可公开；现有 vendored G6 的版本与来源仍需独立核验，不能由上游许可证替代。

## 阶段与验收

| 阶段 | 最小交付与停止条件 |
| --- | --- |
| 1 稳定基础 | 合成数据、案件隔离、金额与方向、导入失败回滚、`.fundcase` 往返检查通过；入口与旧格式可用。 |
| 2 模块与基准 | 提取首个业务用例，API 契约保持；建立上述基线，识别真实热点后停止结构扩张。 |
| 3 UI 试点 | 导入核对、图谱追踪、导出回读三条任务全部完成；键盘、错误恢复、来源追溯、表格图谱联动和 HTML／Excel／案件包导出通过浏览器检查；任务耗时不劣于旧版，再逐页替换。 |
| 4 数据试验 | 按上述渐进迁移调整接入一个完整 Rust 职责；分别裁决语义、实际收益和目标平台采用，保留未采用证据。Polars 不因本轮授权自动引入。 |
| 5 可选桌面 | 有明确分发需求后验证目标系统安装、启动、升级、数据路径、权限和卸载保留策略；本次不做正式打包。 |

GitHub 实践先做小而完整：合成夹具、锁定依赖、可复现命令、每次变更的回归与兼容说明、可审查的小 PR；记录所引依赖版本、来源与许可证。CI、截图、问题报告和公开检索只使用合成材料，真实账户、身份、交易、数据库、授权记录及签名材料留在受保护的本地边界。公开发布、许可证选择和正式发行另行授权。
