# FundsTrace v1 API

新导入目录的运营时间（会话 `created_at/expires_at`、来源 `imported_at`）使用带 `Z` 的 UTC 字符串，界面明确标注 UTC。交易时间和既有业务表时间保留原口径，不据此推断交易时区。

React 工作台使用 `/api/v1`，G6 工作区继续使用兼容 `/api`。`app/api/v1.py` 声明请求、响应和固定 `operation_id`；两套导入路由都调用 [统一导入服务](../app/services/imports.py)，不再通过 `main._run_commit` 或进程内任务字典执行。服务负责案件／surface 绑定、文件核验、持久任务、事务与留存，导入器保留资金清洗算法。生命周期和操作入口见 [import-lifecycle.md](import-lifecycle.md)。

## 12 个版本化操作

| 方法与路径 | 请求 | 响应 |
| --- | --- | --- |
| `GET /cases` | `with_counts=false` | `CaseList`；`with_counts=true` 时每案另有 `flow_count`、`account_count`、`undecided_groups`，大案首次读取需数秒，界面应先出列表再补数 |
| `POST /cases` | `CaseCreate`，`name` | 201 `Case`；名称唯一冲突 409 |
| `GET /cases/{case_id}/stats` | 无 | `CaseStats`，流水数、账户数、批次数、金额合计，`currency_counts`、`tmin/tmax/time_basis`、`undecided_groups` |
| `GET /cases/{case_id}/flows` | `account`、`kw`、`page=1`、`page_size=50`、`time_from/time_to`、`min_amount/max_amount`、`currency`、`sort=time_desc` | `FlowPage`，`items/total/page/page_size`，及筛选范围的 `cnt`、`amount_totals` |
| `GET /cases/{case_id}/flows/{flow_id}/sources` | `page=1`、`page_size=50` | `FlowSourceList`，来源摘要、源行口径及首次／重复关联 |
| `GET /cases/{case_id}/sources/{source_id}/file` | 无 | 本案已登记的原始上传文件；附件流，`Cache-Control: no-store` |
| `GET /cases/{case_id}/imports` | `limit=100`，1～200 | `ImportSessionList`，按创建时间、ID 倒序的最近会话与持久回执 |
| `POST /cases/{case_id}/imports/cleanup` | `CleanupRequest`，`dry_run=true` | `CleanupResult`；默认预览，`false` 执行本案到期文件清理 |
| `POST /cases/{case_id}/imports/preview` | multipart `file` | `ImportPreview`，模式、列映射、统计、前 8 行及本方账号候选 |
| `POST /cases/{case_id}/imports/{import_id}/preview` | `RepreviewRequest`，`mode/mapping` | `ImportPreview` |
| `POST /cases/{case_id}/imports/{import_id}/commit` | `CommitRequest` | `CommitStarted`，`started` |
| `GET /cases/{case_id}/imports/{import_id}` | 无 | `ImportJob`，进度、结果或安全错误提示 |
| `GET /cases/{case_id}/reread` | 无 | `RereadStatus` 提供重读状态、进度、按原行与币种的变化摘要、待预览原件，以及可退回时本次写入的 `revert_revision` |
| `POST /cases/{case_id}/reread/revert` | `RereadRevertRequest` 必填 `expected_revision` | 返回 `RereadStatus`。同一代重读的修订已变化时返回 409 `reread_revision_changed`。其他写入、画布成员变化或程序更新仍按 `reread_revert_blocked` 处理 |
| `POST /cases/{case_id}/reread/apply` | 可选 `RereadApplyRequest`（`force_large`） | `RereadStatus`；按当前版本重新重读，只能从退回、排队、失败、需要核对、大案件等待、等待导入状态发起，含用户退回过的代次；后台忙时 `queued=true`，后台这一轮会接着读它；有导入进行中时 409；超过案件包成员上限的大案件不带 `force_large=true` 时 409 `reread_deferred` |
| `POST /cases/{case_id}/reread/sources/{source_id}/preview` | 无 | `ImportPreview`；重读留下待核对的原件按“没有旧登记的全新上传”预览，得到用户自己的普通导入会话（出现在导入记录、按主账号勾选、走历史复核、中断后按 F45 重做）；确认提交时在同一写入事务里撤回旧登记，画布引用和认定按原行迁到新登记 |

表中路径均追加在 `/api/v1` 后。契约完整字段见 [OpenAPI](../contracts/openapi-v1.json) 和由同一 schema 生成的 [TypeScript](../contracts/api-v1.d.ts)。

从 0.2.1 起，退回必须使用确认时所见的案件和 `revert_revision`。该标识只在本次重读可退回时提供。确认请求的 `expected_revision` 为该标识原值，须由 32 位小写十六进制字符组成。无请求体、缺少标识或格式错误时返回 422 `invalid_request`，不改动案件。旧客户端需先升级，再读取重读状态，请用户重新确认。遇到 409 后不能用下一次读取的标识自动重试。退回后重新应用、恢复原件后追加重读都会产生新修订，同代次或金额相同也要重新确认。

## 无损数据与分页

案件、流水、批次 ID 是十进制字符串；上传／来源 ID 是 opaque 十六进制字符串，不是授权。账户始终是文本。金额和余额使用固定两位十进制字符串，禁止客户端将资金数值或 ID 转成 JavaScript `number`。缺失余额、交易时间及案件创建时间为 `null`；其余流水文本空值规范化为空字符串。查询在存储层提取原始 Decimal 后序列化，避免经过旧 API 的浮点转换。统计、默认流水页、图与时间投影使用同一 `funds` 契约。选择范围内确认同笔的双边观察计一次；未决观察保留，不能推定为独立经济事件。`funds.count` 给事件数下/上界，`funds.totals` 按币种给精确金额（可为 `null`）、下界和上界（可为 `null`）。统计的 `flows` 和旧金额聚合字段使用原始记录展示口径：确认同笔在所选范围内计一次，其余来源分别保留；它们不是经济事件数或去除未证重复后的资金总额。冲突撤销确认而保留原行、原账号、方向和金额；混合币种合计仍为 `null`，按币种分列；分页 `total` 仍是可显示行数，即确认事件行加未决观察行，不能作为经济事件数。空案件返回 `amount_total:"0.00"`、`currency:null`、`amount_totals:[]`。未知币种以 `null` 表达，不能归为人民币或据此宣称同币种精确合计；既有导入器明确的默认币种规则保留。

流水页默认 `granularity=events`；确认事件行不选用某一方的账簿余额，`balance:null`，并提供 `observation_count`。`observation_ids` 只包含当前查询选择内的原观察，事件行的上图/移出以此集合操作；过滤为单侧时不能扩大到未选择的对向分录。历史缺失金额保持 `amount:null`，不能补零。`granularity=observations` 返回原始观察。既有来源详情会列出确认事件涉及的原观察 ID、原金额、本方原余额与本方账号，不能把这些余额相加为事件余额。`analysis_revision` 绑定资金投影和来源状态。

**筛选、排序与缺值。** `sort` 取 `time_desc`（默认）、`time_asc`、`amount_desc`、`amount_asc`。各种排序都以流水 ID 收尾，修订不变时翻页不漏不重；翻页途中 `analysis_revision` 变化须从第一页重读。带时区的记录先于无时区记录，两种时钟不互相比较。缺时间或缺金额的记录在相应排序中升降序都排最后；设了时间条件就不含缺时间的记录，设了金额条件就不含缺金额的记录。上下限都含等号，只写日期的 `time_to` 含当天全天，只能证明到日期的记录按该日期选入。时间条件与旧 `/api/flows` 同一规则：不带偏移比来源壁钟，带偏移只比 UTC，范围内没有带时区记录时返回 422 `time_basis_incomparable`。`currency` 按登记值精确匹配，`__none__` 表示未标注币种，省略或传空即不筛。按金额排序而所选范围有多个币种时须指定币种，否则 422 `currency_required`，不跨币种比较。金额格式或区间有误为 422 `invalid_amount_range`，时间有误为 `invalid_time_range`。

`cnt` 与 `amount_totals` 是筛选范围内按当前认定计的笔数和分币种金额，口径同案件统计。`total` 是列出的行数，可以大于 `cnt`：已认定同笔的两行都列出但只计一次；资金影响未确定的来源记账行也列出，但不计入 `cnt` 和金额。这类来源记账行同样参与筛选、排序和多币种判断，因此案件统计只有一个币种时，按金额排序仍可能要求指定币种。筛选先于折计，只选中同笔一侧时按一笔计。某币种有金额未知的记录时该币种合计为 `null`，不补零。

`tmin`、`tmax` 只取有时间的记录，缺时间的记录仍计笔数。`time_basis=mixed` 表示带时区与不带时区的记录并存，两种时钟不可比，首尾均为 `null`；没有任何记录带时间时首尾为 `null`，`time_basis` 为 `unqualified`。`undecided_groups` 为全案待认定组数，按币种列出，只列不为 0 的币种，未标注币种写作 `""`；与画布导出工作簿的“待认定组数”同一算法，范围由画布换成全案。这些组仍按原始记录分别计，不为 0 时该币种的笔数和金额还没有扣除可能重复的部分。

默认 `time_desc`：同一时钟内由新到旧，时间相同按 ID 由大到小，缺时间的排最后。`page` 为 1 至 2147483647，`page_size` 为 1 至 200；`account` 在付款、收款、本方及已知中性对方账号上按包含匹配，`kw` 在摘要及流水号上按包含匹配。过滤、计数和分页保持同一案件范围。案件不存在返回 404，不伪装成空列表。

## 导入、恢复与兼容路由

预览成功后，数据库保存案件、surface、文件摘要／大小、模式／映射和到期时间。重新预览、提交和进度均核对案件与会话；不能访问其他案件。提交冻结本次 `mode/mapping` 和主账号选项，再启动后台解析与写入。映射必须引用文件实际列。`self_accounts` 默认 `[]`；`mark_accounts:null` 保留自动标记语义，`[]` 表示明确不勾选文件候选。账号数组不得包含空值、空白或内部接口分隔符。

会话同时绑定案件与 surface。v1 不能接管 legacy 会话，legacy 不能读写 v1 会话。v1 列表可显示同案 legacy 记录，React 将它导向 G6 工作区。新建 legacy 会话可在预览时绑定案件；未绑定者在第一次有效重新预览／提交时绑定，此后不能换案。旧进度接口须提供绑定案件，不接受 glob。此前旧磁盘缓存和旧进程内任务不会被扫描或伪装成新的持久会话。

同一会话并发提交只启动一次；`parsing/importing/done` 状态再次提交返回 `started:false`，不覆盖冻结请求。错误后可重新预览并确认重试。事务同时提交流水、批次、主账号、来源关联与成功回执。`result.ok` 为本次新增流水，`rows_dup` 为重复行，`skipped` 为解析跳过行，`batch_id` 为字符串；进度 `done/total` 不能当作新增笔数。重导原件补回旧规则合并的指令时，旧导入同一原行的重复关联在同一事务内改挂到补回的流水：`rows_corrected` 为改挂条数，`source_corrections` 逐条给出旧来源 `source_id`、记录号 `record_no`、成员路径 `member_path`、物理行 `source_row` 及改挂前后的 `from_flow_id`／`to_flow_id`（字符串）；没有改挂时两个字段都不出现。表格来源记下它按哪种判重读法确认：`readings["posting_identity"]`（如 `posting-identity-v6+unmapped-source-reference-v5`，判重读法版本与未映射原格规则名，8fd8bad 复核 L3），属统一读法机制、随案件包携带；PDF 与旧回执没有。旧导入的回执不变。条件见[普通表格的判重与账户身份](import-lifecycle.md#普通表格的判重与账户身份)。

任务、尝试次数和回执存于数据库。完成状态只在数据事务提交返回后单独标记，`done` 之前进度和会话列表都不返回 `result`。完成标记写失败时，本进程在数据提交已返回且工作线程退出后，由后续的进度、导入记录、提交或按原件撤回请求补标 `done`，不重放写入。已提交（含自动提交）、原件仍留存且案件仍在的导入若被程序关闭中断，下次启动时用保存的原文件自动重做一次（P6）：中断的那次尝试没有写入任何数据，重做仍整笔原子写入、不留半批，所以不会重复入账；程序已更新或版本无法确认时，按当前版本把保存的原文件当作一次全新上传来预览，只有这次全新上传本会自动提交、且方式与映射都与原冻结请求一致时才自动提交，完成提示写明“已按当前版本的读法”，否则标为中断、零写入；重做再次中断、原件已清理或案件已删除时标为中断，等用户重新预览确认。重做的任务在进度与导入记录里 `resumed_after_restart` 为 `true`，完成时进度消息在原完成消息后加一句“该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账”。预览确认绑定了当时受本案历史来源留置的原行；提交时这些原行被释放或判定不同，或会话没有该绑定而本案已有登记来源，任务以 `error/preview_history_changed` 结束、零写入，重新预览后可再确认。启动恢复把回执已提交的旧进程 `importing` 任务补标 `done`；不满足上述自动重做条件的遗留活动任务标为 `error/import_interrupted`，用户从“导入记录”继续，重新预览原文件后确认。已完成回执可重读，即使原文件后来已清理。`ready` 尚未形成任务，进度接口返回 404，应从会话列表发现。`source_available/recoverable` 是廉价文件元数据提示，实际预览／提交仍须完整内容核验。

## 来源、下载与清理

来源响应包括文件名、SHA-256、字节数、模式／映射、工作表、解析器版本、导入时间、`source_row` 与 `disposition`。`csv_record` 按逻辑记录计数，包括表头与空记录；带引号多行字段仍是一条记录。`worksheet_row` 是工作表实际行号；`unknown` 不提供已标定行号保证。同一流水可关联多条首次／重复来源。历史无来源流水返回空列表，不补造文件或源行。

画布追踪核对读取原行时，逐行登记之前导入的 `csv_record` 来源没有成员和逐行索引，改用已登记的 `source_row` 定位，并在原件摘要核验通过后提供下载。只有按上述逻辑记录读到的表头与登记列名逐一相同、且无空名或重名时才显示该记录的原格；否则只给行位和原件。历史 `worksheet_row` 来源未做同样回退。这类原行的 `member_path` 为 `null`，与流水来源响应一致；读完原件后与其他原行一样重新核对核对窗口的修订，已变化时返回 409。

下载核对本案来源和会话摘要，再从不跟随 symlink 的文件描述符生成校验快照；实际发送同一快照，不重新打开路径。包导入来源 `origin=package` 没有本地原始上传，不能下载。成功下载是二进制响应，不能按 JSON 解码。

待确认／重新预览上传为 7 天，完成／失败／启动标记中断任务为 30 天；到期只是最早清理资格。没有定时自动清理，只有显式 UI／API／CLI 调用才处理。活动任务和仍被 `flow_sources` 引用的文件受保护；重新预览撤销旧清理队列并续期，GC 重试也复核到期状态。清理不删除来源元数据或回执，不盲删未知／变更文件，不跟随 symlink；失败保留持久队列。`eligible/protected/queued` 是计划／检查计数，不能简单相加为独立文件总数；执行结果另有 `deleted/missing/failed`。

`.fundcase` 格式 2 携带来源元数据与关联，明确不含原始上传、会话、任务或回执；仍接受格式 1。包不是原始证据文件备份，详见 [生命周期与案件包](import-lifecycle.md)。

## 同侧待核

`POST /api/v1/cases/{case_id}/same-side-decisions` 认定同一账本一侧的两条待核流水（`SameSideDecisionRequest`：`group_key`、`member_ids`、`verdict` 为 `same`／`separate`／`open`、`analysis_revision`、`scope`）；`scope` 为 `pair`（默认）时 `member_ids` 恰两条，为 `group` 时 `member_ids` 是客户端所见的整组成员，只能 `separate`（其余全部不是同一笔）或 `open`（撤回最近一次整组认定）。返回 `SameSideDecisionResult`；拒绝时 409 `analysis_revision_stale`、`same_side_group_changed`、`same_side_pair_already_judged`、`same_side_conflict`（会把编号逐段不同的流水并为一笔、与“不是同一笔”冲突，或要分开由其他认定并为一笔的两条；消息写明是第几项认定，须先撤回），422 `same_side_pair_invalid`。`GET /api/v1/cases/{case_id}/same-side-groups/{group_key}/pairs` 分页列出一组的待核对（`SameSidePairPage`），每对两条 `SameSideRecord` 带来源文件、工作表、物理行与编号原格（`kind` 为 `issued`、`ordinal`，或 `unnamed`：无列名的原格，`heading` 为“无列名”，`column` 为列号），`relation` 为 `possible`（编号写法可能相同）、`related`（一行的关联编号对应另一行的本记录编号，而两端、金额或时间只部分相符；F47，`same-side-pending-v7`）或 `unproved`（特殊表与普通表的行编号相同、原件比对未能证明是同一行；`same-side-pending-v8`）；D3 起取消 `same_number`／`ordinal`／`historical`；两条金额不同时另有 `kept`（认定同一笔时计其金额的一条：`left`／`right`，已认定且保留组内第三条时为 `other`）与 `amount_difference`（两额之差的十进制字符串，跨币种为空），金额相同时两者为空，`judged` 为 `same`／`separate`／`excluded` 或空，`withdrawable` 表示这一对的结论是否出自它自己的认定（连带得出的在组上或源头撤回）。v1 流水项另带 `same_side_role`／`same_side_kept_id`。旧版 `/api/graph` 增加 `same_side_pending`（形同 `mirror_pending`），追踪核对 `/api/context/{flow_id}`（review）与 `POST /api/context/edge` 增加 `same_side_groups`（含 `pair_page`、`open`、整组认定 `group_verdicts` 与休眠认定的 `dormant` 原因）。口径见[金额契约](money-contract.md#有效流水与条件事件统计)“同侧待核”。含同侧组、认定或编号格的案件导出 `.fundcase` 格式 9（`base_format` 照旧，可同时带格式 8 的同笔认定表；同侧各表除认定的 `supersedes` 外每列必填，空值即拒绝导入，整组认定的原行记为 `group` 一侧且至少两行）；新规则下多数含编号列的案件包都是格式 9，旧客户端无法打开，0.2.1 之前可接受。

## 后台判定状态

`GET /api/v1/cases/{case_id}/decisions/status`（`DecisionStatus`，`Cache-Control: no-store`）供界面在 2+1 后台判定进行时轮询：`analysis_revision` 变化即按原路径重载；`models.state` 为 `ready`／`unavailable`，`reason` 为 `runtime_absent`（源码运行、无运行时）、`models_missing`、`insufficient_memory`、`runtime_failed`；`busy` 与 `pending`（`domain` 为 `import`／`pair`／`trace`，`position` 是域内原位代号，只含序号、代码与摘要，不含账号或任何原值）列出排队与在办的项；`ended` 列出同笔待判组（`group:<group_key>`）与追踪待决步（`step:<画布>:<锚点流水>:<target|source>`）中后台已问完而无答案的项，带程序原因码 `reason` 与分类 `reason_class`，画布上该处保留小黄点（导入映射格见列用途决定的 `questions`）。题目已变（过期）的项会重问，不列入；本程序不再认得的旧原因码按 `unfinished` 计。组键随成员增减而变、步键随画布而变，旧键的记录留在列表里但不再匹配，客户端只与当前图谱给出的组与步比对，其余忽略。同笔、追踪程序码的分类是与同笔追踪线约定的 v0，2+1 与程序证明接入后按实测重分。`GET /api/v1/decisions/reason-classes`（`DecisionReasonClasses`）给出全部程序原因码的分类（`improvable` 缺规则、工具或材料，`undecidable` 原件不足、证据矛盾或无唯一解，`unfinished` 模型不可用、超时、超预算或未查完），同一程序版本内不变，供各域原位小黄点按类计数。队列是运行态，重启即空，不进案件包；每项的终态记在 `model_attempts`（只存代码、布尔、计数与摘要，同一绑定只问一次）。案件不存在时 404 `case_not_found`。

判定状态和导入列建议轮询先取当前队列或计划，再用一次已提交的只读快照查询该案修订、办理回执或列建议。重读写入期间不展示未提交的变化。刚结束的任务可能到下一次轮询才显示已办结。案件尚无分析修订时仍须在写锁下初始化，随后按当前案件校验。引擎不支持私有只读事务时保留原加锁路径。

导入预览就绪后，后台只向两路首判提交规则未定、尚未人工改选的物理列。每题显示原表头、行列位置和最多三条非空数据行的样值。保留前导零、空格、空串和缺格的区别。宽表先保留被问列，按位置补入参照列，记录省略列数。

逐列题 `import-column-use-v13` 对目标、参照和工具补取统一核对身份角色。已确定字段只能作获准的参照，身份列不送模型。判定先保留括注内的分句。排除产品的限定不改变持有人姓名的身份属性，明确以产品为主体的名称可作获准参照。原件中未定且获准的参照列如因篇幅省略，复审可通过 `column_samples` 按同表区、同一组样本行读取该列的原表头和样格。原件或修订变化使旧请求失效。首包可见列与复审可查列分别核对，调查协议及取证工具版本也进入复审绑定。未决题在版本更新后可以重判，保留原回执。

账号、卡号及户名的本方与对方归属只由规则判断，无法确定的留在原映射位置交用户确认，不列为模型选项。候选包括当前仍待定且允许询问的方向，以及建议新增原列（`NEW`）和待核（`NONE`）。逐列 v5 在有表头线索的已识别普通表区内，还支持交易时间、分列时刻、金额、收入、支出、币种、余额、流水号、摘要和渠道。这十种建议需整列核对和逐格确认，不沿用旧版记忆或三票资格。原表尚未定位到可读表区，或规则已给出候选时，模型不能代选字段。建议新增列只保留原值，不能创建新标准字段或改变账面。`GET /api/v1/cases/{case_id}/imports/{import_id}/column-decisions?revision=`（`ColumnUseDecisions`，`no-store`）列出当前预览修订已暂存的决定，只含代码、位置、计数与摘要（表头以 `heading_sha256` 表示；`scope.member_path` 是原件自身的成员路径，与导入回执相同），预览已更新时 409 `ready_evidence_stale`，同修订仅到期时 409 `ready_evidence_expired`（带当前修订提交后照常返回，见下段），会话不存在或不属于该案件时 404。一次预览最多提交 256 道物理列题。每题的 `field` 为 `C` 加从 1 起的原列序号，`column` 给出对应整数。原有按字段的回执保留字段名。`POST` 同路径（`ColumnUseAskRequest`：`revision`、`member_path`、`header_row`、`field`）由原映射格触发，排到队首重问（失败过的也重问，已有终态的不重问，返回 `queued`）；无运行时 404 `model_runtime_absent`，该格当前无可问项 404 `column_question_unavailable`。

写回入口（0.2.1）：导入预览响应带 `column_questions`（预览预计需要处理的位置数，含沿用上次确认的格；为 0 时省略。运行时暂不可用时改用 `column_review_positions` 提示待核位置，不为模型延迟提交），`ColumnUseDecisions` 带 `planned`（本次计划已发布，之后不再依靠预览估算）、`pending`（计划要问而尚无回执的格数）、`questions`（本修订每个计划问题的原映射格位置与进度：`deciding` 排队、在问或尚未作答，原格显示忙碌提示；`decided` 已有暂存或冻结的答案；`undecided` 已问完而无答案，带程序原因码 `reason` 与分类 `reason_class`：`improvable` 缺规则、工具或材料，`undecidable` 原件不足或无唯一解，`unfinished` 模型不可用、超时、超预算或未查完；超出单次问题上限的格记 `question_limit`，0.2.1 不可重问，由用户在原格自行选择；历史账号、户名类建议在作答后、采用前（不占数据库写锁）按整列原值核数据形状（从留存原件回读该表区规则读作账目的行，不含页脚与小计；表区末行未知、超过回读上限（三百万格）或原件读不回时一律不采纳）（`import_agreement.field_shape`：至少五个非空格，否则判不了、不采纳；本方账号纯数字格不少于 95% 且不同值不超过 max(3, 5%)，对方账号纯数字格不少于 95% 且不同值不少于 30%，本方户名含数字的格不超过 5% 且不同值不超过 max(3, 5%)，对方户名含数字的格不超过 5% 且不同值不少于 30%；比较前按 NFKC 规范并去首尾空白），不合的不暂存、记 `answer_shape_mismatch`（`improvable`，多可由规则补表头别名收回），非空格不足五个或整列读不回的记 `answer_shape_undecidable`（`undecidable`），均由用户在原格自行选择；方向不在此列；排队中证据已变的记其过期原因，与失败的格一样可在原格重问；其余已结的格由用户在原格自行选择；含超上限的格，不含沿用本机确认记忆的格；重启清空运行计划，已提交来源仍可按有效回执只读查回终态。预览更新后旧修订失效。`pending` 统计当前 `deciding` 格）与每条的 `status`：`suggested`（已暂存）、`frozen`（已冻结进导入会话）、`superseded`（用户其后改了映射、表区或原列用途，建议作废）。重预览（`RepreviewRequest.column_decisions`，一至 64 条 `{receipt_id, confirmed_by_user}`，`receipt_id` 即决定的 `position`）把同一预览修订的暂存决定冻结进会话：整批同一修订，任何一条不成立整批拒绝、无部分冻结（修订已变 409 `ready_evidence_stale`；没有该暂存、与原件不符、同格两条、同列两种用途 422 `column_decision_invalid`；未经整列证明又未带 `confirmed_by_user: true` 422 `column_decision_unproven`；PDF、压缩包、目录及试用路径 422 `column_decision_unsupported`；同一请求改了映射时 422）。经整列证明的（0.2.1 无此输入）记 `model_verified`；用户确认的记 `manual_override`，是用户的决定，回执标 `model_suggested`。冻结的列只填规则在该表区没有任何覆盖的字段（与后台问题同一覆盖口径：方向另看收支分列与收付两端，对方账号另看对方卡号与收付两端账号，对方户名另看收付两端户名），照常经过映射列的全部护栏：与规则列或其他字段同列、查询条件注记、规则按档位读取的本方或查询身份表头（含任何卡号），一律 422 `column_decision_invalid`；本方账号与户名从严：整个表头须正好是“本方词＋可选限定词＋对象词”（本方词：本方、本端、我方、本人；限定词：主体、客户、交易、结算；账号的对象词：账号、帐号、账户、帐户、账户号、帐户号、账号号码、帐号号码；户名的对象词：户名、名称、姓名、账户名称、帐户名称、账户名、帐户名），其余写法一律不收，且表区不是查询本方、收付两端、来源合同本方或支付版式，也没有别的本方或查询身份表头，否则同样 422；解析后该字段须以冻结的依据出现在该表区的 `mapping_evidence`，否则 422 `column_decision_not_applied`。冻结后预览 `automatic` 为假；之后的重预览、读法门的各次解析、导入任务与同版本的中断重做都按冻结决定重放，不再问模型；用户改映射、表区或原列用途时冻结决定转为 `superseded`，并忘记对应的本机确认记忆。提交不收 `column_decisions`（422），带冻结决定的会话提交须带当前预览修订（409 `preview_changed`）。程序更新后的中断重做：用户确认的按手动映射的规则办，经证明的不重放、等用户。导入回执 `model_mapping` 只列代码（字段、成员、表头行、列号、依据、`model_suggested`、`decided_by` 为 `two_plus_one` 或 `user_memory`、`proof_kind`）。带当前预览修订提交后，该修订的问题继续作答，`GET .../column-decisions` 照常返回（晚到的建议仍为 `suggested`，按下文已入账来源的确认与替换条件办理）。用户确认的列另记入本机 `import_column_memory`（整行表头的摘要、字段、列号、该格表头摘要与确认时间，不含原值，不进案件包，不随删案）：此后整行表头完全相同的表区，该格直接以 `basis` `remembered_confirmation` 暂存、不问模型，仍须确认才入账。`GET /api/v1/import-column-memory`（`ColumnMemory`）列出全部记录，`DELETE /api/v1/import-column-memory/{header_sha256}/{field}` 删除一条即忘记（不存在 404 `column_memory_missing`）。

规则直判（0.2.1，`import-balance-proof-v1`）：单文件上传的预览就绪后、派任何问题之前，余额链规则先办该表区规则未定的金额、收入、支出、余额与方向列，不调模型、不看运行时是否可用。表区少于 21 个数据行不回读原件。规则从留存原件整区回读，把形状相符的列（金额类须是普通元单位、整列可读成精确金额；余额列排除表头写着可用、可支取、冻结、透支等非账面余额的列，以及交易前、上次、上笔、期初一类的交易前余额列；方向列须整列是已登记的收付标记）逐一组合试算，余额按 `上一余额 ± 本笔 = 本行余额` 到分精确核对，空白余额行的发生额并入下一个写明的余额；已定本方账号或币种时按本方账号和币种分段、各段各自成链；只按物理顺序或其逆序之一闭合；交易时间列已定时，沿余额链方向时间不得倒退；收入列和支出列都由余额链来定时，还须交易时间列已定且沿链至少一处前进（交易前余额倒序读、收支对调与正确读法是同一条等式，只有时间能分开），否则不认定；须至少 20 步、至少 5 种不同金额、收付两个方向都出现；手续费等列从不拼进发生额。恰好一个组合闭合才认定，两个组合都闭合（即使数值相同）一律不认定，留给原有问题或用户。压缩包成员与单表同样认定，但只限预览样本触及的成员，其余成员暂不经规则也不出题，仍按原样待核；重预览入口不收的来源不认定、不留暂存。认定的列以 `basis` `rule_balance_chain`、证明 `balance_chain_rule` 暂存，经同一重预览入口冻结（冻结前在留存原件上重证一次，证明不同 422 `column_decision_unproven`），映射依据记 `rule_verified`、回执 `decided_by` 记 `rule`；预览 `automatic` 保持规则预览原值，不因规则认定而等用户；认定后才显出须用户确认的情形时改为假。用户改映射时规则认定照常转为 `superseded`，之后不再自动重判。同版本的中断重做按冻结的规则认定照常提交；程序更新后的中断重做不重放、零写入并标为中断；升级后重读不重放，留待用户核对（`reread_needs_review`），均按“经证明的不重放、等用户”办。

扩展字段按待判列的原表头单独列出。明确属于其他交易、开户或账户用途的文字不能作为本笔交易的摘要或渠道。没有相容选项时，以 `column_role_conflict` 保留原位待核。核实全空的可选列和提前排除的列不占用模型题额。只有已完整扫描、单表区且各行均为流水的文本表，才可根据三种以上互异且未见已知方向标志的原值，排除唯一的方向选项。工作簿的公式原文不用于这一排除。选项缩减的题按 `import-column-roles-v11` 同时绑定原表区候选集和实际选项，不能借用单字段标定。

两路独立单选。分歧或一致但把握度未过线时调用官方 Harness 复审。复审先独立答题，可再用本案只读工具查证。无效首答需重试，双方均明确弃权时保留待核。两首高信一致但程序核证不通过时也保留待核。未标定的复审意见记录为 `review_vote_unmeasured`，不获得写回资格。发起复审调用才计入 `review_asked`，程序否决本身不计调用。未定事项在原列标小黄点，`field_rule_only` 表示交给规则及用户，`new_column_suggested` 表示建议保留为新增列。

映射表与汇总按当前预览或已提交回执的 `table_summary.mapping_evidence` 显示实际采用的字段，按成员、表头行和物理列定位。`rule_verified`、`model_verified` 和 `model_agreed` 同样显示“已识别”。`decided`、暂存建议、自动采用资格或单独的冻结回执都不足以表示当前映射已采用。处理中显示进度，建议保留待确认操作，只有最终未决的位置标小黄点。后台 `model_mapping`、原有依据码及修订不变，撤回仍须匹配该格的有效回执。详见[三域决策与验收](decision-acceptance.md#用户看到的结果)。

`table_summary.currency_direction_totals`（0.2.1）按币种给出本文件已计入各行的合计，与 `accepted`、`currency_totals` 同一批行：含与本案已有流水重复的，不含冲正、待判和无资金变动的行。键为币种，值为 `in`、`out` 两个十进制字符串；`in`、`out` 按本方账号在收方还是付方。本方账号同时写在收付两端的行，按该行读出的方向计。计入而没有本方方向的行（表里只写付款方、收款方，没有本方账号）合在 `undirected`，没有这种行时不给此键；三项相加等于该币种的 `currency_totals`。整个币种都没有方向时 `in`、`out` 为 `null`，表示无法区分，不是零。没有计入行，或回执写于此字段之前时，整个字段不出现。

从进度进入完成态时按本案、原件和批次查回已提交修订，和直接打开完成回执走同一列状态查询。首次上传、提交中和完成态的 `planned=false` 均表示计划尚未发布，不能将空列表当作终态。首次自动上传等候 30 秒后可按原规则提交一次。同一观察者继续只读查询原修订，计划在等候上限后再过 30 秒仍未发布时结束查询并提示稍后查看。迟到的建议不发起新的提交、替换或派题。`planned=true` 时按返回的原格状态呈现，无问题时列表为空。计划清理或服务重开后，仅按仍有效的原件、完整提交修订、回执中的成员和表区定位留存终态。位置短码有歧义时不挂接。查询不恢复任务，也不授予重试或写入资格。对无列号的未决事项，识别字段留空，状态写明待核角色，保留表前原格、文件名或工作表名定位。

仅打开“重新核对字段”时，已冻结的人工映射只用于还原旧批次的读法。预览不会写入、恢复或更新本机列记忆。仅本轮有效的新确认按原条件记忆。

摘要的当前材料为 `import-column-use-v13`，整列证明为 `summary_column_agreement` 的 `summary-column-v3`。仅当前独立标定有效、服务核证通过的唯一合格摘要，才可在首次自动上传等待期内以 `confirmed_by_user=false` 单独重预览一次。用户确认前不提交、不替换原批。正式标定为空时不开放。旧 v3 至 v12 材料不取得新的自动资格，已冻结且映射依据一致的自动摘要可在提交前撤回。

导入记录的「查看字段进度」先按所见修订读取旧票。预览已冻结的自动映射对应 `status=frozen` 和 `agreement.withdrawable=true`，该标志由当前预览的实际采用依据生成，仅供撤回。用户明确撤回时用同一修订、保存的映射和对应 `receipt_id` 发送一次 `rejected_by_user=true` 的重预览请求。旧标定失效后直接继续导入，按规则重新预览，保留旧票，不记用户拒绝。尚未冻结的建议（含旧三票）和已经人工确认的字段不能使用这项撤回资格，返回 422，不写拒绝记忆。

历史 `three_vote_agreement` 尚未冻结的建议须用户确认，已冻结的旧回执仍可查阅并可在导入前撤回，撤回记在本机 `import_column_rejections`。新提案均需独立留出题标定和对应原件核证。账号与户名未达标前不得自动采用。暂存、确认、冻结、替换和撤回沿用原会话修订，不得以暂存数代替正式办理数。

同笔核对覆盖有清算说明的参考号复用组和普通待核组。后者按锚点选择对侧原行，并核对双方原件、完整竞争范围与两侧余额。合法的跨修订回读须同时匹配原卡、旧组、锚点、两侧成员、新分析修订与实际折计。账面对应回执为 `pair_check_receipt.kind=mirror_pair`，不生成经济事件确认。

批量追踪带 `expected_ids` 时，`POST /api/track/bulk` 可返回 `trace_reviews`。待画布核实首轮成员集合后，`POST /api/track/review` 提交原 `case_id`、`canvas_id` 与该列表，每项含 `anchor_id` 和 `ticket`。切换案件、画布或结束轮询时，以同一列表和绑定调用 `DELETE /api/track/review` 撤销尚在办理的旧任务。过期凭据不调度，过期撤销不会打断新任务。结果按 `checks` 的位置查询，回到原核对卡读取 `trace_steps`。经核证的全额去向和混同区间分开表示，`route_result=range` 保留待核及原额，不自动追加候选。原行字段核验不构成追踪办结。只读区间另标 `conditional_range`，仅按原行计算份额，不授予任何对手身份或追加权。

已入账来源采用晚到建议（0.2.1，“确认后直接采用”）：`POST /api/v1/cases/{case_id}/imports/{import_id}/column-decisions/apply`（`ColumnApplyRequest`：一至 64 条 `column_decisions`，同重预览；`ColumnApplyResult`）。只收该导入已提交预览修订上仍为 `suggested` 的建议，整批全有或全无：晚到建议须带 `confirmed_by_user=true`（`admission=auto` 且核证为 `assessed_column` 的除外，见下段），历史三票暂存和提交时未采用的摘要也须本人确认，不收 `rejected_by_user`（422 `column_decision_invalid`）；未确认 422 `column_decision_unproven`；建议已不在 409 `column_apply_stale`。来源须仍有效、原件留存（否则 404 `column_apply_source_missing`），是按普通上传预览的 v1 来源（否则 409 `column_apply_unsupported`），且已按本程序读法读过（待升级重读的 409 `column_apply_reread_first`）。导入请求含用户手动决定（原列用途改选、版式确认、引用策略、手动映射、入账行选择、收支方向确认等）时 409 `column_apply_needs_review`（未经用户点击的采用遇到用户确认过的列，也按此拒绝），同一来源已有替换在解析或导入中时 409 `column_apply_in_progress`，均零写入、不留会话。入口按升级重读核对的替换路径把留存原件当作替换该登记的新上传预览：须与入账时同方式且无须用户确认；先把该导入自带的冻结列原样重放，此时映射须与入账时相同，否则 409 `column_apply_needs_review`、零写入、不留会话；再把本批建议暂存到新预览修订，经写回入口冻结（全部护栏同上）。仅在未要求 `preview_only`、本批只有用户本人的确认或 `assessed_column` 且新预览可准备行数与入账时相同时，服务端直接提交（`committed` 为真，用户点一次即完成），新登记在导入自身的写入事务里替换旧登记（画布引用、同侧认定随原行跟过去），失败时旧登记原样保留；请求仅预览、含 `summary_column_agreement` 自动采用的摘要，或行数与入账时不同（`changed` 为 `rows_changed`）时不提交，返回新预览等用户点“导入”。提交前任何一步失败都撤掉新会话与原件副本。旧登记被撤回或替换后不再接收、也不再显示晚到建议（`GET .../column-decisions` 409 `ready_evidence_stale`）。撤销按同一机制反向办理（撤回该来源后重导，或日后的反向入口）。

整列核证（0.2.1，`assessed_column`，`import-assessed-v1`）：两首一致或复审作答后，服务读回整个表区，核对该列每个有值的格都相容，列全其余原列并逐个以程序事实排除。金额、余额与方向列还须能算的余额步数至少一步且全部闭合。结论代号为 `IMPORT-COLUMN-ASSESSED`，路径为标准字段加核证办法，如 `direction__chain_closed`、`summary__whole_column`。只有 `calibration.ENTRIES` 中题面、模型、结论与路径完全相同的单元过线，才以 `admission=auto` 暂存并可用 `confirmed_by_user=false` 采用，冻结依据为 `model_verified`。`proof` 只含代号、列号、行段、计数与摘要。冻结时重核结论、路径与竞争摘要，解析后核对原已采纳的行仍在，且日期、金额、币种和双方未变（余额、摘要、流水号与时刻可因新采用的列而补全，不在此核对之列），入账事务内再查标定与撤回。用户可在入账前撤回，同一表头行的同一列此后只作建议。产品标定表现为空，`agreement.reason` 记未采用的原因。

金额单位的规则直判（0.2.1，`region-reading-balance-v1`）：金额列表头的单位位置只写“账面”或“单位”一类中性字样时，上传后先由余额链判定，不出题、不问用户。条件与余额链规则相同（至少 20 步、5 种金额、有收有支、顺序唯一），且只有一种单位能使每一步算平，才采用。余额链只证明两列的比例：无论结果是哪种单位（包括元），都须有另一金额列在表头写明单位作基准；结果不是元时，表区内还不得有未写单位的金额列（含交易前余额）。写有任何币种或读不懂的字样不判。各表分别采用，一张表的读法被拒不影响其他表和余额链规则；同一成员内表头相同的表区算一张表，单位须全部判出且一致，否则整张不采用。整列日期分不清日月时不由余额链判定，仍按原样待核：账序是记账先后，交易日可以早于记账。采用后仍按普通上传的条件判断能否自动提交，新读出的行若需用户确认则等用户。结果随会话冻结，预览、整列取值、正式导入、同版重做和晚到更新都重放，冻结前按留存原件重算，入账时与流水同事务写入来源回执 `column_readings`（表区、列、取值、规则版本、判定编号）。用户改选映射即作废。压缩包成员同样适用，范围同上段。每次核对要重读整个来源，来源行数乘表区数超过 20 万行、或已重预览 8 次时，其余表区留给后台。

桌面客户端对整份问题都已办结、且全部为可采用的 `assessed_column` 时不等待点击：可自动入账的文件先按规则结果入账，再用同一替换预览办理一次并经宿主提交；须用户确认的文件只重新预览。服务报告原件读法有变时停在预览。

桌面导入入口在申请晚到建议时传入原有 `ready_revision` 和 `preview_only=true`。服务复核该来源已提交的修订，过期返回 409。即使没有行差异，也只返回替换预览，沿用宿主自己的导入写入授权。除上段的 `assessed_column` 外，用户确认前不替换旧批次。已完成的 v1 表格在 `request.ready_revision` 返回已提交的修订。历史回执可读，待当前任务核实原案、来源、批次和有效状态后才开放重新核对。

有预览清单的 v1 `ready` 记录也通过 `request.ready_revision` 返回当前修订和对应映射。查看字段进度只读该修订，继续导入和重试按所见修订重预览。旧修订或缺少修订时试图改写已有冻结确认或手选映射，返回 409，保留确认和记忆。是否有清单以服务端会话为准。到期且未清理时，重预览只收所见的当前 `ready_revision`、保存的 `mode` 和 `mapping`。缺少修订、附带改选或直接提交均拒绝，保留原确认和记忆。原件核验通过后发新修订，须带新修订另行确认。无清单旧会话仍可按原条件重新预览，不能借此改写冻结确认。

首次普通预览尚未登记、没有关联替换或已受理写入时，主动重问仍须核当前案件、预览修订、原格授权及原件。即使长度相同，原件已变也返回 409 `source_changed`，不派题、不写入。恢复原件或模型资源不会自行重发。原件摘要重新核实、修订仍有效且资源可用时，用户可在原格发起一次新的重问。保留旧尝试，新调查单独绑定，不能由此获得提交权限。过期或已换修订须重新预览。

未完成的替换预览通过 `replaces_source_id` 绑定原来源，重预览、列题交付、补查及提交均须核对原登记仍持有同案原回执批次。原登记与替换副本分别核验实际文件的大小和摘要，写入事务在撤下原批前再次核验。任一缺失或变化均不能替换，保留原批和历史。原批已撤回或被替换后旧预览失效。

读取晚到建议时固定原案、活动登记、原回执批次、完整修订与当时资格。创建替换预览的事务内以及冻结确认、写入记忆、最终替换前均按原绑定核对。即使替换预览尚未登记，期间确证换件或缺失也会使旧申请失效，恢复原字节不能续用。手工重新核对可另发新预览，确认前原批保持有效。

未过期且允许省略 `ready_revision` 的普通提交，有清单时服务端仍冻结受理时的修订，仅用于核对失效，不授予补问、补证或历史建议采用权。重启与跨版恢复仍受原绑定约束。原件冲突确证后，已受理的替换任务以 `ready_evidence_unavailable` 提示重新核对，失效请求不得重启原任务。

- 已核实登记文件缺失或变化时，停用其已提交修订和依赖它的在途替换预览修订。仅替换副本受损时停用该副本的修订。替换预览的字段查询分别返回 409 `source_missing`、`source_changed` 或 `reread_source_changed`（原批变化）。建议核证末次回读发现换件或缺失，当次即返回相应原件错误或 `source_issue`，不得按普通待核或无题显示。暂时读不到文件返回 503 `source_unreadable`，不永久撤销资格。其他预览不因这次失败删除原题。
- 原件恢复并验明后，`ColumnUseDecisions.read_only=true` 表示该修订的建议、定位和原因只供回查，`suggested`、`frozen` 仅描述当时的状态。不得补问、补证、改选、撤销确认或提交。未恢复时，`source_issue` 或原件错误仍优先，不能按没有待核项显示。完成回执中的 `source_available` 只表示文件当时可见。
- 继续核对时，未提交的替换预览按上述原方式和映射重新预览。已提交的原登记只可先发起 `manual_review=true`、`preview_only=true` 的重新核对。查验当前活动原批及留存原件，用户确认新修订后才替换。已受理任务仍查原回执，重复提交不再启动。

多文件等待到期后已排队的原规则提交，在列进度临时读取失败时保留一次，包括收到 HTTP 200 后正文中断。读取失败不派题、不追加提交。确证来源或修订失效、改选、停止或撤权时取消尚未发出的提交。

案件核对卡只在有本机运行时且符合核证条件时附带 `model_check`，含 `domain`、`position` 和 `state`。核对窗口使用已有的状态查询按位置回读。独立清算说明须经当前原件、证据范围和竞争方案核证，原行的对方账号或卡号列由原件回读判定。后者只对所引列有效，不改变去向或本金归属。核对窗口失效、案件或分析修订变化后拒绝旧结果。清算说明已经能独立证明唯一方案时直接通过规则核证，不计模型增量。核对卡用原令牌作 `X-FundsTrace-Review` 请求同一锚点的新卡时，仅当原卡仍在且回执与当前案件、画布、前后修订及两条正式成员一致，才返回 `review.pair_check_receipt`（原位置、前后修订、锚点、事件与成员 ID）。该回执供原位展示，不能继续用原令牌提交。

同笔卡携带原 `X-FundsTrace-Review` 的回读及原行 `check_only=true` 仅查当前回执，不发起新判断。模型、复审或查证未完成时不采纳结果，不写同笔确认、原列核证或追踪决定。失败回执归为未查完，`model_check` 以 `state=unavailable`、`retryable=true` 提示可以重新打开。只有确认到期时才带 `timed_out=true`。用户重新打开核对卡或原行可重试当前问题，读取已有引文、后台轮询、过期窗口均无权重试。已办结和有据拒绝仍沿用原绑定。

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
