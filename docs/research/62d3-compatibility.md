# Rust 候选与 0.2.1 的兼容核对

仅作行为比较。只在指定候选保留隔离改动。待核情形继续逐笔保留，计数正确也不能单独证明金额、身份、来源或可撤回。以下仅用合成资料，未验真实业务、独立终审、显卡或发行。

## 固定对象与复查步骤

首次云端复查为 2026-12-29。共同祖先 `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3`，原交接 `2aedf3c23245b5aa522ef6b7142dab6cdfa61202`。下表从共同祖先比较整棵树，不限目录，关闭重命名猜测。原核查点 `72e6ad533a12ac4cbf88a13e1da9b2ce8f41e64b` 有 176 条变更，首次实验 `5fa3536f5123d97b849555ae2f28edc82ab10454` 有 178 条。集成是列车祖先。两次本分支的交集路径数相同，交集中无内容相同的文件。

| 只读比较对象 | 提交 | 根树 | 变更路径 | 与原交接重叠 | 与两次核查重叠 |
| --- | --- | --- | ---: | ---: | ---: |
| claude/project-thread-yrub5d | `725d1657bea1d615b8429fbb4e1aeea44d385b47` | `fc8fbd13c2e0646660701dc03cc033ba1f579932` | 918 | 56 | 69 |
| train/0.2.1-3 | `b854279af7b4e3937b71053f95a6f613364acd51` | `0fd415e0ec55dd4a0da67d5efe5999d4a6729209` | 970 | 57 | 70 |

六个提案查阅当时均为开放草案。表内“含”指精确头已在相应祖先链，不能据此称已合入主线。差额仅指列车共同祖先到该提案头的提交与变更路径。保留不在列车中的方向作独立反例。

| 提案 | 提案头 | 集成含 | 列车含 | 差额 | 校核重点 |
| --- | --- | --- | --- | --- | --- |
| #866 | `a06a077586633634a0021a1b69ddb002d27c48f8` | 是 | 是 | 0 / 0 | 同一本账、两个本方号、两份材料 |
| #891 | `738870eb84632c10c3acb11bd3f0b3b6eacc3906` | 否 | 是 | 0 / 0 | 同日两侧还有等额行时不能借另一对排除它 |
| #893 | `628a6a090dd6a8acbe20f037d3937c7bcfd4dab3` | 否 | 是 | 0 / 0 | 同侧跨时刻的单笔或待核 |
| #875 | `81f8e7f8fb0379fb6b641f8e68b3b3a390cf66ad` | 否 | 否 | 13 / 15 | 仅一方写明另一本账时须核全账完整性 |
| #882 | `c4c338150c96f13d68ac1f71a3cc0fc0e4e10df3` | 否 | 否 | 5 / 25 | 中文紧邻日期时间与重放不串位 |
| #894 | `74c74f7ed04218f277dd9dd3e859ad3e9270139f` | 否 | 否 | 4 / 8 | 同笔无证明时保留竞争和人工裁决 |

重查用 `git ls-remote --heads origin` 限定上表两条引用及本候选，只按完整对象号取新提交，关闭标签、递归、自动维护、引用映射和 FETCH_HEAD 写入。每次对旧头、新头及各提案执行 `git merge-base --is-ancestor`，分叉则另记共同祖先。对共同祖先到两头分别做 `git diff --no-renames --name-only` 后取交，查每个重叠路径及其新增依赖。比对包管理锁、脚本、表定义、所有读法和测试入口。本轮两处对照的 native 源和锁、Python 及前端和桌面 npm 锁与原始基准一致。桌面守卫另有 Cargo.lock 变化，不能据此沿用桌面验收。仅隔离读取固定对象的应用、所需入口、依赖描述及测试夹具，逐一核对对象，不检出对照分支。应用原生模块重建自匹配的锁定源，摘要 `ee17c1043a1908487e914a3a7d15d68bad1eceacecf17334c35dace791dda5ad`。首次候选扩展见接续记录的 3f0b6d8d。

<details>
<summary>两次核查与列车重叠的全部 70 条路径。集成少 app/import_coverage.py，未改共享 CI。</summary>

```text
.github/workflows/native.yml
README.md
THIRD_PARTY_NOTICES.md
app/account_identity.py
app/account_keys.py
app/analysis_snapshot.py
app/analytics.py
app/balance_chain.py
app/bank_posting_pairs.py
app/bank_single_postings.py
app/case_book.py
app/case_packages.py
app/counterparty.py
app/db.py
app/event_resolution.py
app/evidence_resolution.py
app/feedback_import.py
app/funds_projection.py
app/import_coverage.py
app/import_originals.py
app/importer.py
app/ledger_navigation.py
app/main.py
app/mirror_pairs.py
app/mirror_relations.py
app/own_transfers.py
app/same_side_pairs.py
app/services/canvas_query.py
app/services/canvas_sums.py
app/services/case_database.py
app/services/case_database_review.py
app/services/decisions/counterparty_numbers.py
app/services/decisions/evidence_import.py
app/services/decisions/evidence_pair.py
app/services/decisions/evidence_trace.py
app/services/decisions/trace_counterparty.py
app/services/decisions/unread_postings.py
app/services/imports.py
app/services/model_runtime.py
app/services/trace_review.py
app/services/tracing.py
app/services/upgrade_reread.py
app/source_ledger.py
app/table_import.py
app/table_structure_reading.py
app/time_precision.py
app/write_resources.py
desktop_backend.py
docs/automatic-import.md
docs/desktop-delivery.md
docs/import-lifecycle.md
frontend/src/features/import-fields.ts
frontend/src/features/import-workflow.mjs
scripts/model_portability_probe.py
scripts/test.py
static/app.js
static/index.html
static/style.css
tests/context_workspace_harness.mjs
tests/graph_interaction_harness.mjs
tests/test_event_incremental.py
tests/test_event_resolution.py
tests/test_ledger_identity_readers.py
tests/test_model_runtime.py
tests/test_ordinary_role_headers.py
tests/test_own_account_transfers.py
tests/test_product_card_queue.py
tests/test_signs_and_codes_need_evidence.py
tests/test_total_line_and_grouped_rows.py
tests/test_trace_review.py
```

</details>

## 按行为决定隔离与复验

| 风险 | 已定位的差别与危险入口 | 处理和验收 |
| --- | --- | --- |
| 同代不同读法 | 基准代 48、表格 v13、金额方向 v12。候选 49 是支付表格 v14，摘要 `263d23f33a4ec1231ba45dba58b9033b`。比较线 49 是金额方向 v13，另一含义的表格 v14 处理未知币种等。集成 83 / 表格 v23 / 方向 v26，列车 88 / v25 / v28。列车摘要 `fc1249450b906b3b4a3617ab8baaeb20`。 | 不用代次大小代替谱系。会话的读法组合、来源、案件重读行、包及退回快照都要核对，未知或矛盾时拒绝有损操作。新读法用专属标识，历史保留原号。 |
| 旧回执与重放 | imports._pending_readings 逐号比较，upgrade_reread 对大于等于当前代的快照有恢复分支。较新资料会绕开低代升级。 | 冷开在派生写入前阻断不兼容库。已提交只补标，冻结请求依版本核原件，全新解释有变化则拒绝入账。验中断、重试、无原件和退回。 |
| 原件和身份 | posting_identity v12 对 v20。来源记录号与物理行号可能不同，重传支持数不同于原始观察数。 | 按案、活动来源、成员和物理行逐条查证。导入、撤回、重传和包恢复后逐笔相符，跨案独立。 |
| 同账同侧与时钟 | ledger-identity-v2 对列车 v8。整日、分钟、秒和带时区各有不同精度。相同余额可能有资金回到原值。 | 核 #866 和 #893。核实每一份账本内部的重数、原件、余额路径、竞争和人工判分，不能仅用净额、行序或首个时钟。 |
| 两侧与完整性 | 两侧同日或近时的另一条等额行、未指明或同名对方、来源截断都会改变结论。 | 核 #891、#875、#894。镜像需保留所有候选、跨时间复用编号、相反证据和用户决定。未证明者不合。 |
| 时间与冲正 | #882 涉及日期后紧跟时分秒，错误会扩散到冲正和留存余额。 | 原文解析与留存后再读都必须是同一天。检验无原件、成对及单独冲正、同额真重复、方向冲突、失效后恢复。 |
| 方向、币种和余额 | 总额相同也可能两端反向、币种误配、付款对象交换或余额列角色错误。 | 独立的有符号分、前后余额、每个对方和币种核对。未知不能置零，拒绝状态与错误证据不丢。 |
| 内存与提交 | 两线均改 db、write_resources、model_runtime、重读与后台同账。 | 核可用容量和写前预算、已提交修订和私有快照，压测限额下的冷查询与退回。只在业务层确认候选范围后交 Rust 算，SQL 或独立路径须同判。 |

## 159 笔的独立真值

按有符号整数分先生成账本，再导出两种时钟形式。每份包含两个本方号，每号完整打印 159 笔。头三天各有一进一出，另一天等额收支回到前一余额，再有跨日的 151 笔。保留六笔缺号、不同摘要、相同方向以外的竞争。固定真值一次记账合计 CNY 51304.55。每份登记 318 个位置。分母取自导出前的账本，不能取自任一产品实现。

首次产品读数用预览、提交、等同账正式生效、统计和实存链接。候选和独立读法的 30 秒限时不变。两份只读参照先以同一 30 秒测得未完成，另按各自既有夹具 180 秒作行为对照。未完成的轮次保留，不计为限时通过。

| 首轮顺序 | 路径 | 首份笔数 / CNY | 两份笔数 / CNY | 有效行链接 | 两份后未决数 |
| --- | --- | --- | --- | --- | --- |
| A → B | 候选原生、独立分别实测 | 163 / 53304.59 | 167 / 53704.63 | 318 → 636 | 0 |
| B → A | 候选原生、独立分别实测 | 159 / 51304.55 | 165 / 51904.61 | 318 → 636 | 0 |
| A → B | 集成、列车各 30 秒 | 仍在导入 | 未执行 | 未核 | 未核 |
| B → A | 集成、列车各自原时限 | 159 / 51304.55 | 159 / 51304.55 | 318 → 636 | 0 |

两份后四版均有 330 条原观察。候选两个顺序分别有 318、322 条同侧折计，未生成同侧组。两个比较版 B → A 都有 330 条折计、12 组，耗时为集成 100.45 秒、列车 118.79 秒（整例）。登记完整、没有待核均未检出重计。后续验收再核每个原行、每个代表与账本的双向一一对应、标记画布、重传、撤回、冷开和包恢复。

诊断显示 A 单独时，8 条打印被标为时钟竞争，共多计 4 笔。两份后该标记共 12 条。未带时区的午夜已经按整日列入竞争，再由原格是否含冒号决定是否附加分钟竞争，导致第一天和第三天的处理随打印方式变化。同一位置原件的物理行从 2 起，登记号从 1 起，已在试验区分。首版强化断言把资金事件区间当作流水笔数，已核对 funds_projection 的上下界语义。没有另一侧证据时单账并不确认经济事件，仍须分别核 159 条实际流水、159 个不同代表和相应的资金区间。

## 同名版本的隔离边界

第 50 代只在 62d3 谱系排序，固定读法摘要 `b337d5836a8ec5236a4717fc36a75748`。新会话和重读操作登记 `fundstrace-62d3-v1`，结构回执用 `table-structure-62d3-v15`。保留历史第 1 至第 14 个表格版本的槽位、固定标题判别及原始政策名。旧钱包原行和来源仍须互相对应。仅当完整旧读法组合与新版确实仅结构标签不同，才可保留原读法标签而不拆散原行凭据。

| 入口 | 首次失败 | 处理与试验 |
| --- | --- | --- |
| 库打开 | 七类外来或不完整会话、代 88 恢复均被打开 | 模式迁移及派生更新前检查结构、回执、会话和重读谱系，保留原进度和已提交资料。另一轮发现没有任何同案凭据的旧 49 恢复仍能打开，坏 JSON 的数据库异常带入原文。两项已阻断，核旧 49 正例。 |
| 已登记读法与包 | 单独 v14 或与异代组成的读法可能被接纳 | 旧 v14 需同时具备金额方向 v12、单元格 v7、登记 v12、单位 v3。按原交接构建实际登记普通 CSV、银行 CSV、ZIP 和微信 XLSX 核对。改动包内读法后重算包校验，实测拒绝且不新增案件。 |
| 重放、补标和撤回 | 表格固定标题曾只认当前读法和 v12、v13 | 补 v14 历史读法，失配会话不能提交或按旧请求自动补写。原交接版生成一笔合成微信 108.03 元的包，本版恢复、两次重开、不可冒充留存原件、撤回后重开均通过。 |
| 更改读法前已保存的状态 | 缺原件、退回中断和复用旧授权需分别检查 | 实跑 7 项重读、22 项预览和 6 项启动恢复。保留版本筛选证据，完整同版复跑另计。 |

复测入口为 `tests/test_reading_lineage.py`、`tests/test_reading_versions.py`、`tests/test_reading_gate.py`、`tests/test_upgrade_reread.py` 和 `tests/test_import_auto_resume.py`。跨谱系数据库仅拒绝危险解释，未做原库转换。生成旧包需以交接版用 test_wallet_statement 的 WX、WX_OUT 生成一行工作簿，经预览和提交后从案件导出。按无留存原件的案件包恢复，查询分币种金额和有效链接，再撤回唯一的登记批次。

## 第 51 代与真正重复的支付

登记读法 `posting-identity-v13+unmapped-source-reference-v5+62d3`，重读摘要 `bf9e7e6ebc5d3bcb7d4ccd1ab38134a2`，派生身份 `ledger-identity-v2+62d3-clock-2`。旧登记名称未被替换。比较原件时保留旧登记的每一个来源。只有正常余额列、同一原表、本方、币种、钟域、收付、实际行及前后余额均连贯，才能从相同声明间证明有钱退回又付出。不用回到相同余额时的净变动猜次数。多份导出的同一批号先逐张核两端锚点和所有行。绑定原件时只允许收窄原有候选。读派生身份时按已认定账簿的每份打印核连续顺序、余额和时间；不可用的余额或已合并过两笔的旧观察不能据此补证。

| 合成核验 | 首次结果 | 后续 |
| --- | --- | --- |
| 64 笔含两次同额支出和中间一笔退回 | 无号的第二份成 70 笔。共享批号虽报 64 笔，第一份却只剩 126 条观察 | 核 128 个位置和两份的全部来源，两个编号条件均 64 笔，CNY 19086.55 |
| 后交的每组打印改成倒序 | 无号过。共享批号仍报 64 笔、正确金额，两个本方号都将新表第一个支出连到旧表第一个支出，实际次序相反 | 逐笔核代表一定属于本笔原件，改按完整打印的对应位置复验。覆盖冷开、包恢复、撤回和再交 |
| 低精度与缺证 | 五位有效数下从 845771243.73 减 0.01 得 845770000 | 同账调用内部为存储位数和总行数预留精度，退出恢复调用方。逐项注入行间断、冲正、负债类、不同币种、不明收付、缺行、相矛盾的前后余额与倒走时钟 |
| 交接版留存的合成微信和银行原件 | 首次切换测试临时库时读到空夹具，关库和切换改在同一锁内。先验两张登记可见 | 交接版经产品分别登记两行 108.03 的线索。候选打开、重读、冷开、一键退回与冷开均有两条观察和一个银行候选。另一次使合成微信原件暂缺，先报缺件、保留旧观察，重开放回再读并退回。逐个核原行与来源的结构版本一致 |

入口为 `tests/test_ledger_reprints_159.py` 和上节的版本检查。留存原件跨版本试验仅取原交接版独立测试目录中通过测试夹具生成的库和两份原件副本。不得指向实际案件。两份独立对照的 159 笔测试每轮在各自源码下用相同生成器和断言，采用各版本自带的登记限时。

## 第二次按对象核对

2026-12-29 13:32 UTC 复查。以 `05f635103db6d0628c47bdb683732c0a89d8eb05` 的 186 条变更重新核对全树。集成头与上表一致，变更 918 条，重叠 72 条。测试列车 `93fd402690b424c5e8eacff03ec1988fd20a42b6`，树 `6805391179ee30111d6b69555e6e0eb91948d26c`，变更 971 条，重叠 73 条。两组重叠均无全同文件，和首轮清单相比新增 `app/services/import_posting_overlap.py`、`tests/test_historical_posting_support.py` 和 `tests/test_identity_dedup_p0.py`。共同祖先仍为原始基准。旧列车和集成都是新列车祖先。仍按原规则只取固定对象并核对实际运行的源文件。新列车 322 件，四份下列独立提案 #891、#875、#882、#894 分别 316、317、322、321 件，原生文件和依赖锁与基准相同。各自核对原生模块摘要，未写入其他分支。

- 六个提案仍为开放草案。#866、#893、#882、#894 的头和集成、列车包含关系与首表相同。#891 前进到 `4c45b8c3b9f8781b7743ba96d1e0f48308f86b11`，#875 前进到 `b3f83a64563f49af71fa71758b23d2c8c5a4f57a`，均含各自旧头。集成、新列车均不含两个新头。新列车已含首表的 #891，但还不含收款账本自证号码时保留旁有合计的那一对的修正。后者依赖 `number_proof`，不能只看同日核对。
- 新旧列车的 8 条差异含重读、表格、面板、文档和 4 个测试文件，仍为第 88 代。复核重点是按原行识别重读中消失的支付，另一处新增一笔不能抵销它。另核字母账号及表内出现第二个标题的解释。
- 首轮两个固定对象均分别通过两种次序的 159 全生命周期，对照列车共 1748.80 秒、集成共 1990.18 秒，期间并行有其他检查。不得从这些运行时推断速度。仍需对变化的注册和重读依赖复测。

### 同日竞争与跨钟样例

| 实际入口 | 独立账簿 | 固定对象 | 本候选 |
| --- | --- | --- | --- |
| 9 组付款日与到账日，含窗口外、边界及两份完整账本 | 61 笔，CNY 6362.77。五组依次保留 4、4、4、3、3 条待核，余四组共五对 | 集成误合五对，56 笔 5107.52。两版列车通过 | 原生、独立读法初版均同集成。修订后两路都过 |
| 4 组一方没有对方号、陌生中转号、较早一日或明确另一账本 | 29 笔，CNY 2805.62。只折计 251.06 | 新列车通过 | 两路都过 |
| 16 组同侧跨时钟，含唯一编号、余额、重复、不同币种及重复金额 | 92 笔，CNY 1259.30、USD 54.81 | 新列车各组通过。集成 96 笔，CNY 1370.52、USD 91.82 | 待引入单独规则。初版短号不能误作有效编号 |
| 紧邻的中文日期时间、数字有两种切分的时刻 | 3 月 2 日和 9 月 3 日不能移位，歧义留待核 | 新列车实际两套布局均失败，提案 #882 当前表格读法通过 | 两路均把 3 月 2 日错当 21 日。保留未启用当前读法的首次探查，另按实际读法重试 |
| 新读法漏掉原行，另一行补足相同金额 | 旧案不动，须用户核对 | 新列车有保护，需复测 | 初版自动写入，两笔 252.31 表面不变却换了已跟踪行。另一例只余一笔 210.00 |

派生政策 `ledger-mirror-pairs-v38+62d3-day-1`。在决定同日对之前核两本账上等额同币、同向、相近的未配对行。未写对端或中转号不在本案时也要查。另一已知账本、明确凭证和冲正分别处理。按日传播能影响其他配对的遗留行，保留所有竞争，避免较宽的三日规则把刚撤掉的匹配重新计入。旧政策的库重开重算，保留原观察与用户判断。回归入口 `tests/test_mirror_competing_days.py`、`tests/test_mirror_lone_nearby.py`、`tests/test_native_mirror.py` 和四项旧政策重开。另有 29 项通过。还需核 #891 新头、#875 和同侧改动后的全部组合。
