# FundsTrace v1 API

新导入目录的运营时间（会话 `created_at/expires_at`、来源 `imported_at`）使用带 `Z` 的 UTC 字符串，界面明确标注 UTC。交易时间和既有业务表时间保留原口径，不据此推断交易时区。

React 工作台使用 `/api/v1`，G6 工作区继续使用兼容 `/api`。`app/api/v1.py` 声明请求、响应和固定 `operation_id`；两套导入路由都调用 [统一导入服务](../app/services/imports.py)，不再通过 `main._run_commit` 或进程内任务字典执行。服务负责案件／surface 绑定、文件核验、持久任务、事务与留存，导入器保留资金清洗算法。生命周期和操作入口见 [import-lifecycle.md](import-lifecycle.md)。

## 12 个版本化操作

| 方法与路径 | 请求 | 响应 |
| --- | --- | --- |
| `GET /cases` | 无 | `CaseList`，`items: Case[]` |
| `POST /cases` | `CaseCreate`，`name` | 201 `Case`；名称唯一冲突 409 |
| `GET /cases/{case_id}/stats` | 无 | `CaseStats`，流水数、账户数、批次数、金额合计 |
| `GET /cases/{case_id}/flows` | `account`、`kw`、`page=1`、`page_size=50` | `FlowPage`，`items/total/page/page_size` |
| `GET /cases/{case_id}/flows/{flow_id}/sources` | `page=1`、`page_size=50` | `FlowSourceList`，来源摘要、源行口径及首次／重复关联 |
| `GET /cases/{case_id}/sources/{source_id}/file` | 无 | 本案已登记的原始上传文件；附件流，`Cache-Control: no-store` |
| `GET /cases/{case_id}/imports` | `limit=100`，1～200 | `ImportSessionList`，按创建时间、ID 倒序的最近会话与持久回执 |
| `POST /cases/{case_id}/imports/cleanup` | `CleanupRequest`，`dry_run=true` | `CleanupResult`；默认预览，`false` 执行本案到期文件清理 |
| `POST /cases/{case_id}/imports/preview` | multipart `file` | `ImportPreview`，模式、列映射、统计、前 8 行及本方账号候选 |
| `POST /cases/{case_id}/imports/{import_id}/preview` | `RepreviewRequest`，`mode/mapping` | `ImportPreview` |
| `POST /cases/{case_id}/imports/{import_id}/commit` | `CommitRequest` | `CommitStarted`，`started` |
| `GET /cases/{case_id}/imports/{import_id}` | 无 | `ImportJob`，进度、结果或安全错误提示 |

表中路径均追加在 `/api/v1` 后。契约完整字段见 [OpenAPI](../contracts/openapi-v1.json) 和由同一 schema 生成的 [TypeScript](../contracts/api-v1.d.ts)。

## 无损数据与分页

案件、流水、批次 ID 是十进制字符串；上传／来源 ID 是 opaque 十六进制字符串，不是授权。账户始终是文本。金额和余额使用固定两位十进制字符串，禁止客户端将资金数值或 ID 转成 JavaScript `number`。缺失余额、交易时间及案件创建时间为 `null`；其余流水文本空值规范化为空字符串。查询在存储层提取原始 Decimal 后序列化，避免经过旧 API 的浮点转换。统计、默认流水页、图与时间投影使用同一 `funds` 契约。选择范围内确认同笔的双边观察计一次；未决观察保留，不能推定为独立经济事件。`funds.count` 给事件数下/上界，`funds.totals` 按币种给精确金额（可为 `null`）、下界和上界（可为 `null`）。统计的 `flows` 和旧金额聚合字段使用原始记录展示口径：确认同笔在所选范围内计一次，其余来源分别保留；它们不是经济事件数或去除未证重复后的资金总额。冲突撤销确认而保留原行、原账号、方向和金额；混合币种合计仍为 `null`，按币种分列；分页 `total` 仍是可显示行数，即确认事件行加未决观察行，不能作为经济事件数。空案件返回 `amount_total:"0.00"`、`currency:null`、`amount_totals:[]`。未知币种以 `null` 表达，不能归为人民币或据此宣称同币种精确合计；既有导入器明确的默认币种规则保留。

流水页默认 `granularity=events`；确认事件行不选用某一方的账簿余额，`balance:null`，并提供 `observation_count`。`observation_ids` 只包含当前查询选择内的原观察，事件行的上图/移出以此集合操作；过滤为单侧时不能扩大到未选择的对向分录。历史缺失金额保持 `amount:null`，不能补零。`granularity=observations` 返回原始观察。既有来源详情会列出确认事件涉及的原观察 ID、原金额、本方原余额与本方账号，不能把这些余额相加为事件余额。`analysis_revision` 绑定资金投影和来源状态。

流水按 `trade_time DESC NULLS LAST, id DESC` 排序。`page` 为 1 至 2147483647，`page_size` 为 1 至 200；`account` 在付款、收款、本方及已知中性对方账号上按包含匹配，`kw` 在摘要及流水号上按包含匹配。过滤、计数和分页保持同一案件范围。案件不存在返回 404，不伪装成空列表。

## 导入、恢复与兼容路由

预览成功后，数据库保存案件、surface、文件摘要／大小、模式／映射和到期时间。重新预览、提交和进度均核对案件与会话；不能访问其他案件。提交冻结本次 `mode/mapping` 和主账号选项，再启动后台解析与写入。映射必须引用文件实际列。`self_accounts` 默认 `[]`；`mark_accounts:null` 保留自动标记语义，`[]` 表示明确不勾选文件候选。账号数组不得包含空值、空白或内部接口分隔符。

会话同时绑定案件与 surface。v1 不能接管 legacy 会话，legacy 不能读写 v1 会话。v1 列表可显示同案 legacy 记录，React 将它导向 G6 工作区。新建 legacy 会话可在预览时绑定案件；未绑定者在第一次有效重新预览／提交时绑定，此后不能换案。旧进度接口须提供绑定案件，不接受 glob。此前旧磁盘缓存和旧进程内任务不会被扫描或伪装成新的持久会话。

同一会话并发提交只启动一次；`parsing/importing/done` 状态再次提交返回 `started:false`，不覆盖冻结请求。错误后可重新预览并确认重试。事务同时提交流水、批次、主账号、来源关联与成功回执。`result.ok` 为本次新增流水，`rows_dup` 为重复行，`skipped` 为解析跳过行，`batch_id` 为字符串；进度 `done/total` 不能当作新增笔数。重导原件补回旧规则合并的指令时，旧导入同一原行的重复关联在同一事务内改挂到补回的流水：`rows_corrected` 为改挂条数，`source_corrections` 逐条给出旧来源 `source_id`、记录号 `record_no`、成员路径 `member_path`、物理行 `source_row` 及改挂前后的 `from_flow_id`／`to_flow_id`（字符串）；没有改挂时两个字段都不出现。旧导入的回执不变。条件见[普通表格的判重与账户身份](import-lifecycle.md#普通表格的判重与账户身份)。

任务、尝试次数和回执存于数据库。完成状态只在数据事务提交返回后单独标记，`done` 之前进度和会话列表都不返回 `result`。完成标记写失败时，本进程在数据提交已返回且工作线程退出后，由后续的进度、导入记录、提交或按原件撤回请求补标 `done`，不重放写入。已提交（含自动提交）、原件仍留存且案件仍在的导入若被程序关闭中断，下次启动时用保存的原文件自动重做一次（P6）：中断的那次尝试没有写入任何数据，重做仍整笔原子写入、不留半批，所以不会重复入账；程序已更新或版本无法确认时，按当前版本把保存的原文件当作一次全新上传来预览，只有这次全新上传本会自动提交、且方式与映射都与原冻结请求一致时才自动提交，完成提示写明“已按当前版本的读法”，否则标为中断、零写入；重做再次中断、原件已清理或案件已删除时标为中断，等用户重新预览确认。重做的任务在进度与导入记录里 `resumed_after_restart` 为 `true`，完成时进度消息在原完成消息后加一句“该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账”。预览确认绑定了当时受本案历史来源留置的原行；提交时这些原行被释放或判定不同，或会话没有该绑定而本案已有登记来源，任务以 `error/preview_history_changed` 结束、零写入，重新预览后可再确认。启动恢复把回执已提交的旧进程 `importing` 任务补标 `done`；不满足上述自动重做条件的遗留活动任务标为 `error/import_interrupted`，用户从“导入记录”继续，重新预览原文件后确认。已完成回执可重读，即使原文件后来已清理。`ready` 尚未形成任务，进度接口返回 404，应从会话列表发现。`source_available/recoverable` 是廉价文件元数据提示，实际预览／提交仍须完整内容核验。

## 来源、下载与清理

来源响应包括文件名、SHA-256、字节数、模式／映射、工作表、解析器版本、导入时间、`source_row` 与 `disposition`。`csv_record` 按逻辑记录计数，包括表头与空记录；带引号多行字段仍是一条记录。`worksheet_row` 是工作表实际行号；`unknown` 不提供已标定行号保证。同一流水可关联多条首次／重复来源。历史无来源流水返回空列表，不补造文件或源行。

画布追踪核对读取原行时，逐行登记之前导入的 `csv_record` 来源没有成员和逐行索引，改用已登记的 `source_row` 定位，并在原件摘要核验通过后提供下载。只有按上述逻辑记录读到的表头与登记列名逐一相同、且无空名或重名时才显示该记录的原格；否则只给行位和原件。历史 `worksheet_row` 来源未做同样回退。这类原行的 `member_path` 为 `null`，与流水来源响应一致；读完原件后与其他原行一样重新核对核对窗口的修订，已变化时返回 409。

下载核对本案来源和会话摘要，再从不跟随 symlink 的文件描述符生成校验快照；实际发送同一快照，不重新打开路径。包导入来源 `origin=package` 没有本地原始上传，不能下载。成功下载是二进制响应，不能按 JSON 解码。

待确认／重新预览上传为 7 天，完成／失败／启动标记中断任务为 30 天；到期只是最早清理资格。没有定时自动清理，只有显式 UI／API／CLI 调用才处理。活动任务和仍被 `flow_sources` 引用的文件受保护；重新预览撤销旧清理队列并续期，GC 重试也复核到期状态。清理不删除来源元数据或回执，不盲删未知／变更文件，不跟随 symlink；失败保留持久队列。`eligible/protected/queued` 是计划／检查计数，不能简单相加为独立文件总数；执行结果另有 `deleted/missing/failed`。

`.fundcase` 格式 2 携带来源元数据与关联，明确不含原始上传、会话、任务或回执；仍接受格式 1。包不是原始证据文件备份，详见 [生命周期与案件包](import-lifecycle.md)。

## 同侧待核

`POST /api/v1/cases/{case_id}/same-side-decisions` 认定同一账本一侧的两条待核流水（`SameSideDecisionRequest`：`group_key`、`member_ids`、`verdict` 为 `same`／`separate`／`open`、`analysis_revision`、`scope`）；`scope` 为 `pair`（默认）时 `member_ids` 恰两条，为 `group` 时 `member_ids` 是客户端所见的整组成员，只能 `separate`（其余全部不是同一笔）或 `open`（撤回最近一次整组认定）。返回 `SameSideDecisionResult`；拒绝时 409 `analysis_revision_stale`、`same_side_group_changed`、`same_side_pair_already_judged`、`same_side_conflict`（会把编号逐段不同的流水并为一笔、与“不是同一笔”冲突，或要分开由其他认定并为一笔的两条；消息写明是第几项认定，须先撤回），422 `same_side_pair_invalid`。`GET /api/v1/cases/{case_id}/same-side-groups/{group_key}/pairs` 分页列出一组的待核对（`SameSidePairPage`），每对两条 `SameSideRecord` 带来源文件、工作表、物理行与编号原格，`relation` 为 `possible`／`same_number`／`ordinal`，`judged` 为 `same`／`separate`／`excluded` 或空，`withdrawable` 表示这一对的结论是否出自它自己的认定（连带得出的在组上或源头撤回）。v1 流水项另带 `same_side_role`／`same_side_kept_id`。旧版 `/api/graph` 增加 `same_side_pending`（形同 `mirror_pending`），追踪核对 `/api/context/{flow_id}`（review）与 `POST /api/context/edge` 增加 `same_side_groups`（含 `pair_page`、`open`、整组认定 `group_verdicts` 与休眠认定的 `dormant` 原因）。口径见[金额契约](money-contract.md#有效流水与条件事件统计)“同侧待核”。含同侧组、认定或编号格的案件导出 `.fundcase` 格式 9（`base_format` 照旧，可同时带格式 8 的同笔认定表；同侧各表除认定的 `supersedes` 外每列必填，空值即拒绝导入，整组认定的原行记为 `group` 一侧且至少两行）；新规则下多数含编号列的案件包都是格式 9，旧客户端无法打开，0.2.1 之前可接受。

## 后台判定状态

`GET /api/v1/cases/{case_id}/decisions/status`（`DecisionStatus`，`Cache-Control: no-store`）供界面在 2+1 后台判定进行时轮询：`analysis_revision` 变化即按原路径重载；`models.state` 为 `ready`／`unavailable`，`reason` 为 `runtime_absent`（源码运行、无运行时）、`models_missing`、`insufficient_memory`、`runtime_failed`；`busy` 与 `pending`（`domain` 为 `import`／`pair`／`trace`，`position` 是域内原位代号，只含序号、代码与摘要，不含账号或任何原值）列出排队与在办的项。队列是运行态，重启即空，不进案件包；每项的终态记在 `model_attempts`（只存代码、布尔、计数与摘要，同一绑定只问一次）。案件不存在时 404 `case_not_found`。

导入预览就绪后（成品路径：有模型运行时、未手动改映射），后台对规则未定的列用途向两首各问一次“哪一原列是某字段”：每个流水表区（有规则认定的交易时间与金额列、单层表头）按原件读表头与其后前三个非空数据行的原值，方向只在该表区有缺方向或方向无效的行时问，本方账号与户名只在有缺本方身份的行时问（多表区文件按预览给出的有限例行定位到表区，定位不到的不问；预览未覆盖全部表区时可能归到前一表区而多问一项，只暂存不采用），对方账号与户名在没有规则列覆盖时问；只有一个候选的规则列算已定，并列候选不算。两首一致且过门槛的答复暂存为“列用途决定”v0，绑定预览修订，`proof.kind` 为 `none`、`admission` 为 `confirm_required`，不改映射、不计办结，待导入写回入口做整列证明。`GET /api/v1/cases/{case_id}/imports/{import_id}/column-decisions?revision=`（`ColumnUseDecisions`，`no-store`）列出当前预览修订已暂存的决定，只含代码、位置、计数与摘要（表头以 `heading_sha256` 表示；`scope.member_path` 是原件自身的成员路径，与导入回执相同），预览已更新、已提交或已过期时 409 `ready_evidence_stale`，会话不存在或不属于该案件时 404。一次预览最多问 40 项。`POST` 同路径（`ColumnUseAskRequest`：`revision`、`member_path`、`header_row`、`field`）由原映射格触发，排到队首重问（失败过的也重问，已有终态的不重问，返回 `queued`）；无运行时 404 `model_runtime_absent`，该格当前无可问项 404 `column_question_unavailable`。暂存决定存于 `import_column_decisions`，不进案件包，删案时一并删除。两首分歧且至少一首过门槛时，复审宿主就绪才问复审第一轮（同一材料与原问，不看两首答案、不带工具，单选）；复审与某一首过门槛的选择相同即成两票，但这种组合尚未测量，0.2.1 只在 `model_attempts` 记为 `review_vote_unmeasured`、不暂存；复审另记 `review_disagree`、`review_abstained`、`review_invalid`。宿主未就绪时不问，绑定里的复审键为 `none`，宿主就绪后同一格会重新问；作答时宿主失败记 `review_isolation_unavailable`（失败，原映射格可重问），复审时本机模型不可用（如内存不足）记 `model_not_enabled`。绑定新增复审键后，升级前的回执各重问一次。

## 错误与生成

JSON 错误统一为 `{"error":{"code":"...","message":"..."}}`。400 表示文件或请求不能处理，403 未激活，404 案件／会话／来源不存在或不属于当前范围，405 方法不支持，409 状态冲突（案件重名、原文件缺失／变化、已开始会话重新预览等），422 参数或映射无效，500 内部失败。界面可显示 `message` 并根据 `code` 决定恢复动作。响应和任务轮询不返回服务器路径、异常原文或 traceback。应用组装时同时挂载 `router` 并调用 `install_error_handlers(app)`，覆盖 v1 路由级 404／405；旧路径沿用兼容异常格式。

运行 `.venv/bin/python scripts/export_api_contract.py` 更新两个契约文件，运行同一命令追加 `--check` 检测漂移。生成器在导入任何应用模块前强制使用临时 `FUND_DATA_DIR`，只导出 v1 路径和可达 schema，不接触运行中的业务目录；无需 Node 依赖。HTTP 回归使用临时真实 DuckDB 与合成 CSV/Excel，不代表浏览器、安装包或发行验收。

## 条件来源份额与共同修订

新接口 `POST /api/analysis/principal` 及 `/network` 属于独立的条件分析边界，不改变既有路径评分的含义。case/flow ID 与金额均使用字符串；起止时间为保留原始语义的无时区 ISO 时间。单账本按 `account,currency,start,end` 读取全部本方竞争分录，`source_flow_id` 指定入账、`target_flow_ids` 指定展示目标。`conditions` 与 `boundary` 保留请求兼容，但调用方声明不构成来源事实。后端从来源明确的本笔后账面余额、同账簿可比记账顺序反推首记录紧邻前余额，在非负账面容量模型下计算；覆盖完整性、授信和实际可用性仍可为未知。区间按原格精度读取：来源只写日期（或无法证明写了时刻）的本方分录，只要所在日与区间相交就读入，即使其存储的午夜早于区间起点。它与同日有时刻的分录先后不可确定，包括区间只覆盖边界日一部分时留在区间外的当日分录；单账本、多账本及两份导出一律返回 `unknown / boundary_date_precision_unknown`，不给份额。不带时区偏移、写 `00:00:00` 的分录与只写日期的分录同样处理（见下文时间原格）；带偏移的分录是绝对时刻。多账本以 `accounts:[{account,conditions}]` 指定账簿集合，内部流转须有已确认双边事件；采用首次退出边界，不宣称外部资金实际不回流。

原“追踪去向”以明确入账锚点自动评估所选出账的条件份额；原“追踪来源”及出账侧前后流水分别评估有界入账候选，不选择评分最高者作为真实来源。批量追踪回执的 `detail[].principal` 与前后流水共享该服务；同刻先后仅由本方共同来源记账顺序建立，未知项不按导入 ID 选取。关系路径继续表示探索线索。

`GET /api/context/{flow_id}` 在来源排序后截取前后各 `x` 条。无法确定顺序的边界组不能任选成员：`ordering.status/reasons` 说明省略原因；锚点同刻未定观察至多另保留 `2*x+1` 条，超过时只保留锚点，整个窗口最多 `4*x+1` 条。`pos` 在锚点同刻位置未知时为 `null`；`context_relation` 区分 `anchor/same_transaction/before/after/same_time`。该窗口不是完整本金账簿，条件模型另读全部适用竞争分录。

全案分析路径和环路的 `temporal_status` 为 `continuous/reversed/unknown`，对应 `continuous` 为 `true/false/null`；小数秒不截断。同刻未知不等于连续。相邻两跳在中转账户上比较，中转账户是路径实际经过的那个节点：一笔事实经另一条原行所在的关系到达它（同侧认定为一笔，证据解析实体与原始账号各有一条原行）时，`hop_checks[].account` 是该节点，只取该节点本方的原行；同一事实在别的节点上的原行只证明是同一笔，不作这个节点的先后依据（下述“各原行时间不一致”仍把它们算在内，所以它们只会使结论成为 `unknown`）。同一事件或同一笔两侧账本各有原行时，取中转账户本方的入账、出账原行，不用付款方的发起时刻代替收方入账时刻；中转账户没有本方原行且各原行时间不一致时为 `unknown`，一致时沿用该时间：原行中有标明本方账户的记为 `counterparty_ledger`，都未标明本方账户的记为 `unattributed`。一个事实只有一条观察时沿用这条观察的时间，即使它来自对方账簿或未标明本方账户，并在结果中标明来源。路径和环路的 `hop_checks[]` 逐个中转账户给出实际比较的 `credit_time`、`debit_time`、各自的 `*_time_precision`（`time/date`）、`*_time_source`（`own_ledger/counterparty_ledger/unattributed`）、`*_entry_id`（所比较时刻所在的原行 ID，字符串；在 `GET /api/v1/cases/{case_id}/flows/{id}/sources` 中取 `observation_flow_id` 等于它的一项即回查到原格；多条原行一致给出该时刻时为 `null`）和 `order`（`credit_first/debit_first/unknown`）；`credit_id/debit_id` 是相邻两跳各自的事实 ID，即该笔的代表原行；同一笔有多条原行时它不一定是被比较的那一条，定位原格须用 `*_entry_id`。全案分析中 `credit_id/debit_id` 仍为整数，画布结果中为字符串。页面和报告把这对时刻印在时序结论旁。环路的 `span_days_min`、`span_days_max` 是按各笔时间精度算出的记录跨度区间（近似天数，只写日期或不带偏移零点的记录可在当日任何时刻；跨度取环上全部记录的最晚与最早可能时刻之差，不再是末笔减首笔，按时序走完、每笔只有一条原行的精确环两者相同；同一笔两侧账本各有原行时，跨度按全部原行计，结果可能与旧算法不同），区间确定时 `span_days` 与两者相同，否则为 `null`。最长跨度不超过 `window_days` 的计入 `cycles` 与 `count`（`window_fit=within`）；最短跨度已超出的不是环路；其余列入 `possible_cycles` 与 `possible_count`（`window_fit=possible`），页面和报告标为“可能成环（时刻未知）”，不计入环路数，列出时不写“未发现”。画布图内找路径的严格时序（`mode=chronological`）按同一口径逐跳判断，只收入账被证明早于出账的相邻交易，每条路径附同样的 `hop_checks[]`，`summary.excluded_unproved_order_step_count` 和 `excluded_reversed_order_step_count` 分别给出因先后未定、因比对为出账在前而排除的不同相邻交易对数，只计出账一侧按有向关系仍能在剩余跳数内到达终点的交易对；这一判断不考虑时序和已经过的账户，计数是上界；搜索截断时 `excluded_order_counts_complete` 为 `false`，计数只含已检查部分。同一事件或已认定同一笔的另一侧原行不在画布或时间窗口内时，仍用于中转账户本方时刻：该侧 `*_entry_in_scope` 为 `false`，`*_entry_provenance` 给出这条原行的时间与来源文件、行号。两种模式下，每跳的 `first_time/last_time` 和 `flows[].trade_time` 只取本次画布和时间窗内的原行：同一笔优先取其中的付款方原行，没有时取其中最早的原行，`flows[].trade_time_entry_id` 标明取自哪条原行，不随导入顺序改变；`first_time_precision/last_time_precision/trade_time_precision`（`time/date`）标明精度，只写日期的原行在每跳时间中只给日期，各原行自身时间仍见 `provenance[]`。画布时间窗口接口 `/api/canvas/investigation/time` 的 `flows` 和边的 `tmin/tmax` 是显示时间，按同一口径取范围内原行、付款方原行优先，`flows[].trade_time_entry_id` 标明取自哪条原行。`timeline[].time` 是播放时间点，含义不同：取该笔在范围内最早一条原行的时刻，也就是累计到该点的播放帧第一次纳入这一笔的时刻。播放帧保留用户原来的 `start/end`，另以 `until` 传入时间点：先按窗口及其依据（无偏移为来源壁钟，带偏移为UTC）确定原行，再只留其中时钟不晚于该点的原行，有区原行比UTC瞬间、未标时区原行比来源壁钟；`until` 须与窗口内两端账号齐全、带时间的原行同一依据，否则返回 422 `time_basis_incomparable`；只有一端账号的原行依据不同时不报错，只是不进入该帧。`/api/canvas/investigation/paths`、`/api/graph/view` 接受同一字段，后者附带的来源账簿记录也只留不晚于该点的部分；图谱 HTML 导出的 `view.time_window.until` 记录该点。来源壁钟窗口配UTC时间点的帧不能写成单一时间窗口，界面不提供“应用此帧”。来源未证明当日时刻的原行（只写日期，或存为不带时区偏移的零点）当天何时发生未知：落在当天内部的时间点，包括零点，都不证明它已发生，该帧不计入它，只在 `summary.time_of_day_unknown` 单列 `date`、`dates`（所列原行的日期，升序）、`cnt`、按币种分列的 `amount_totals`（十进制字符串）、原行 `ids`、`possible_same_count`（其中与已计入原行同属尚未认定的同笔组的条数；只计两侧账簿的待认定同笔配对，不含银行反馈同参考号的待核对配对 `event_members.pending_group`）和 `source_ledger_count`（本画布同样未计入的来源记账条数，仅时间投影给出，只读时间点所在日及窗口起止所在日、存为零点且未证明时刻的候选；带偏移的时间点不读来源记账）；到当天最后一微秒（`YYYY-MM-DD 23:59:59.999999`，界面写作“当日结束”）或此后的时间点才计入。同一笔另有原行已被该点证明时照常计入、不再单列。有 `until` 时总返回此字段：没有这类原行时 `cnt` 为 0；`date` 是时间点所在日，时间点带偏移或正是当日结束时为 `null`。来源壁钟窗口的 `start` 落在某日内部（晚于该日零点）时，该日来源未证明时刻的原行可能早于起点，也可能在窗口内：没有 `until` 的窗口仍按其存储零点不选入；不早于 `start` 的不带偏移时间点都不能证明它在窗口内，各帧（包括当日结束和以后各日）都把它列入此字段的 `cnt`、`amount_totals` 与 `ids`，不计入确定金额，也不产生播放点；`source_ledger_count` 同样包括该日这类来源记账，`date` 仍是时间点所在日。已知限制：窗口内只有这类原行、没有带时间的流水时没有播放帧；这类原行已与窗口外的对方账簿原行折为同一笔时仍列为“可能”；带偏移的时间点不列未标时区的原行；`ids` 可含与 `date` 不同日的原行。找路径的帧按请求的 `currency` 只列该币种。相应地，`timeline[].time` 对这类原行取当日结束；来源壁钟窗口的 `end` 早于当日结束时取 `end`，该帧仍把它列为当日时刻未知；它可能晚于 `end`，所以从该日零点起，`end` 之后的时间点（包括当日结束和以后各日）也都把它列入此字段、不计入确定金额，`/api/graph/view` 和来源账簿记录同样不绘出。窗口选取规则不变：没有 `until` 的窗口照旧按其存储日期选入并计入。`/api/graph/view` 和来源账簿记录在同一帧按同一规则剔除；`/api/canvas/investigation/paths` 的帧不以它作一跳，并返回同一字段。图谱 HTML 导出的 `view.time_window` 可附 `settled_transactions`、`time_of_day_unknown`（其 `date` 可为 `null`）与 `narrower_view`，标题写“确定 N 笔 · 金额；另有时刻未知 N 笔 · 金额（所列原行的日期），未计入”，后续各日的帧据此写明是哪一天的记录，各币种以“ / ”分列，另写明可能同笔的条数；来源记账只在邻域、筛选等窄于本帧的视图（`/api/graph/view`）里绘出，所以只有这时才写“另有时刻未知的来源记账 N 条，未计入”；视图窄于本帧（邻域、筛选）时写作“全画布本帧：……（可能大于当前可见子图）”。播放条和 PNG/PDF 说明行写同一句。不播放的保存窗口，起点或终点不带偏移且落在当日内部时，说明行与 HTML 标题另写“起点在当日内部：该日只写日期或零点的记录按日期计在起点之前，不选入”或“终点在当日内部：该日只写日期或零点的记录按日期选入”。这样的帧，以及读数已不在缓存中的帧，不能“应用此帧”：存为窗口后会按存储日期计入，或因早于起点而排除。帧内只要有一条原行就纳入整笔，所以每一帧累计的笔数等于时间点不晚于该帧的笔数，结果不随导入顺序变化；同一笔在列表中的显示时间可以晚于它的时间点，随着付款方原行进入窗口也可能改变。它的 `summary.time_incomparable_count` 按原观察计数，同一笔中未标时区、不能与 UTC 窗口比较的每条原观察各计一次。带偏移的窗口边界换算成 UTC 后若越过公历首尾，按公历边界处理，画布、流水筛选和条件来源份额一致。事件显示时间固定取付款侧原行，结论不随导入顺序改变。只写日期的原行与其他日期按日期比较；同日内，以及同一时刻的记录，只有同一账簿可核验的记账顺序能定先后，否则为 `unknown`。账户前后流水（`/api/context`）与批量追踪（`/api/track/bulk`）同此：锚点当日有只写日期或不带偏移零点的记录（或锚点本身如此）时，它与锚点的先后只由同一账簿可核验的记账顺序判定，否则列为同刻（`same_time`），不选为来源或去向，`ordering.reasons` 含 `posting_order_unknown`，`pos` 为 `null`；其他日期的记录照常按日期比较。追踪核对卡（`review=true`）的“原表记载的下一笔出账”同此：与只写日期或零点的记录同日的出账不认定严格在后或首笔，也不据此给出 `recorded_destination_absence`；只因此不能确定时 `source_recorded_destination_pending.reason` 为 `time_of_day_order_unknown`，`time_of_day_unknown_rows` 列出其中只写日期或零点的出账原行，`anchor_time_of_day_unknown` 标明所选入账本身是否如此。2+1 试用的所选记账先后上界（`selected_order_upper_bound`）同此：所选入账与出账同日且其一只写日期或零点时不给上界。这样的锚点当日整日另读，不占其他日子“最近 N 笔”的名次，当天记录再多也不挤掉能证明更早或更晚的其他日记录；整日超过读取上限（4096 条）时返回 `limited / neighbor_interval_resource_limit`；已知限制：这时前后流水整页只列锚点、批量追踪不选候选，不分段读取。截断当天是否还有未选记录按账簿整日判断，不受只读最近名次所限。“最近 N 笔”的截断落在含只写日期或零点记录的那一天时，选中的仍都在锚点之前或之后，但那一天里哪几笔最近未经证明，`ordering.reasons` 含 `neighbor_boundary_order_unknown`。只写日期的原行不进入快进快出的分钟窗口，不给 `max_delay_min`；一条观察在所有被考察的账户侧都没有时刻时才计入 `unassessed_observations`。不带时区偏移的 `00:00:00` 一律按可能只写日期（`date_or_midnight`）比较，不论 CSV、XLSX、XLS，文字格还是数字格式显示时刻的日期型单元格，也不看同列其他行：零点多为丢失了时分秒、补不回来，零点整秒的真实交易极少；按时刻未知处理只推迟到当日结束计入，不会错计金额。带时区偏移的原格是绝对时刻，不受此限。是否只写日期取自导入保留的时间原格（`source_time_evidence`）：新导入时数字格式只显示日期的 XLSX 日期格（格式码不分大小写）记为该日期（复核精度为 `date`），只有这样的原行标为 `source-time-roles-v2`，其余仍为 v1；升级前的 `source-time-roles-v1` 把这种 XLSX 日期格记成零点文字，按同一规则读为 `date_or_midnight`，不迁移，撤回旧批次并重新上传后按新记录读。快进快出各组的 `in_flow.time`、`out_flows[].time` 是配对所用的时间，`time_source` 标明它取自配对账户本方原行还是对方账簿。分析报告列出每组全部转出明细。原图内路径响应的 `principal` 以该路径内部账户集合为 `model_scope.accounts`，在请求时间区间内独立计算每个首笔候选的多账簿份额；无显式区间时使用这些账户的已记录账簿时间跨度。该集合采用 `first_exit`，外部再入不恢复来源标签。原 JSON 下载保留模型范围、候选、限制和 witness；路径金额和评分仍是关系探索量，不能与本金混用。

响应状态为 `ok`、`unknown`、`inconsistency` 或 `limited`；后三者不含可用的目标分配。`ok` 的每个目标分别给出精确字符串 `amount,min,max,fifo` 和极值见证，多个独立最大值不可相加。单/多账本 `/export` 接口要求 `expected_revision`，返回包含条件、缺口和见证的 HTML。缺少证据不以空余额、号码相似或时序 ID 填补。

`analysis_revision` 绑定案件事实、身份和事件的事务版本；单/多账本响应命名为 `revision`。v1 流水项另带 `event_id/event_state`，统计带 `event_summary`；原交易字段保持。legacy 表、图、时间投影、前后流水和分析报告携带同一修订。当前 UI 的图和追踪 XLSX 导出传入该修订，变化返回 409；XLSX 新增“分析修订”页和事件 ID/状态列，原分录金额不去重。兼容旧图快照的可选修订字段不代表旧调用方已完成版本核验。证据字段、资源上限和保守拒绝范围见[导入与本金契约](folder-evidence-import.md#事件与条件来源份额)。

方向未知的原始观察以 `source_ledger.policy=source-ledger-unoriented-v2` 返回，原方向码在 `source_direction`，已知对方在 `counter_account/counter_name/counter_bank`；不填付款／收款角色，不生成定向资金边。这些记录可查询、追踪和导出，独立于经济事件统计。旧版来源仍按原解析版本解释。
