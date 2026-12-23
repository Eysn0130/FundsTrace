# 本案 DuckDB 只读工具

## 入口与授权

[工具注册](../app/services/case_database_review.py)为每次授权创建四个工具。模型不指定案件、库路径、修订或授权范围。

- 复审由 [card_queue](../app/services/decisions/card_queue.py) 调用 `for_question(scope, active)`，随本题工具一起借给 MCP。仅为有分析修订的案件题注册。按本题 `member_ids`、`record_ids`、`anchor_id` 和 `record_id` 限定可回读的交易原格。其他竞争观察仍可查登记位置。
- 画布从[当前面板](prototypes/agent-workbench/live.js)和[画布绑定](prototypes/agent-workbench/dock.js)取得会话、所属画布和已显示的分析修订。只可用于获准读全案的本机模型。画布限定发起窗口的授权，查询范围包含画布外的本案竞争。仅收起再展开面板保留同一任务。换案、换画布、换会话、重绑、修订变化或退出撤销原授权，切回原案需重新提问。
- 每次读取前和回送前核对绑定、授权、修订及适用的画布。两端共用[案件快照](../app/services/case_database.py)，各自持有下钻位置。位置只在发出它的注册内有效，最多保留最近 500 个，失效后重新汇总。
- 查询值和必要原格只给授权本机模型。SQL 走 MCP 的限长文本参数，回执只存参数摘要与长度、结果摘要、计数和截断状态。画布本机 `logs/case-query.jsonl` 记时间、案件、语句摘要、涉及的表、行数和结果码。语句和原值不进回执或共享日志。四个工具的 `cited` 均为空，不能凭查询结果授予领域工具的已见记录、正式引文或写入权限。

## 画布会话与上游升级

- [网关](../desktop/harness/workbench/gateway.mjs)按窗口持有绑定。同一案件的多个窗口共用一个案件 Host。[嵌入插件](../desktop/harness/client/embed/client.js)在官方输入框进入发送状态时记下 Main 分配的绑定代次。外层面板也在用户提交时冻结会话和代次，等待打开或创建会话不会补取新代次。Web 连接通过上游的 `webserver/index-inject` 和 `ClientTransportHooks.fetch` 传递该代次。[Main 适配器](../desktop/harness/workbench/canvas-query.mjs)在绑定路径的 `api/session/prompt` 和 `api/session/updateQueue` 核对代次和会话号，消费代次头并原样转发 RPC 正文。等待绘制或附件编码期间发生重绑，旧提问不能借用新授权。仅识别有明确长度且不超过 1 MiB 的请求，超出、无有效绑定或注册失败时保留原会话功能，不借出查询权限。
- [桌面专用入口](../desktop_backend.py)只接受 Main 的回环请求。[画布服务](../app/services/canvas_query.py)核案件创建时间、画布与分析修订，调用 `for_canvas(scope, active)` 取得本题四项定义。Main 持有注册号。Host 通过原父子管道接收定义和调用结果，不取得桌面认证头或数据库路径。每次提问分别注册，工具共享该题的查表和下钻状态。题目结束即撤销。登记请求以 Main 的 4 秒截止时刻为准。插件就绪后最多等 30 秒入队，收到入队事件才转为排队任务。业务拒绝、重复受理但未入队或登记超时会回收登记。只对原窗仍有效的同一排队消息重新核权，编辑或提前发送由新登记接续，删除即结束。单次授权最长 30 分钟，一个桌面后端最多同时保留 128 项。
- [案件 Host](../desktop/harness/workbench/host.mjs)用原 Web profile 装载[画布插件](../desktop/harness/workbench/canvas-plugin.mjs)。按 DSH 实际入队和取用的消息号关联请求，在 `ToolStep` 捕获之前用 `createScope`、`createMcpToolDefinition` 和 `tools.register` 逐个挂载 `mcp__fundstrace__case_db_*`，使用同一管道传递 MCP 工具清单和调用。只给当前 Agent，用前核对本机 9B 选择和 pi-ai 实际回环地址。排队提问各自持有授权。同一步取到多条提问时，失效项不送出，其他提问按原登记分别办理。因撤权中止调查时，仍在收件箱的有效提问可自行接续，用户主动停止不触发接续。设置、浏览器和终端 Host 不挂载。普通会话历史按 DSH 原机制保存在本案，含查证调用的消息不得转给其他模型。
- [查证历史](../desktop/harness/workbench/canvas-history.mjs)用 `readonlyView().evaluateState` 从会话原始事件识别查证来源，覆盖压缩前缀、重开和继承历史。跨会话引用按来源和截点递查，引用之后才发生的查证不改变此前快照。来源或截点无法核清时，按本机限制处理。含查证的会话在 `llm/stream` 拒绝其他模型，并通过 `sessionLogDeepSeek.registerExclusion` 排除会话日志贡献。没有查证记录的会话仍可正常选择模型。
- 已记录工具结果与模型实收分开。下一次送模前复核原任务、案件创建时间、画布、分析修订和已回读的原件。失效则停止该次调查，保留其他排队消息。尚未交付的失效结果用官方 `tool/result` 替换当前上下文中的内容，原事件仍在本地。PTC 子读取成功后，即便外层运算失败，输出仍归原题。未交付即失效时，在下一步前释放该会话的 PTC 计算环境，避免后续运算复用旧变量。
- 可用的 DSH Skills 注册表在本题收到 `case-database` 规程。后台[复审规程](../app/services/decisions/procedures.py)仍由复审按题装入。知识库查证沿独立的[本机入口](../desktop/harness/knowledge/home-bridge.mjs)及其开关。四工具不授予 Wiki、通用库或复审会话访问权。
- 带画布授权的提问默认收起 DSH 自身的编排工具（定时任务、持续目标、子代理、工作流、插件管理等），名单写在画布插件里。收起只看工具名，不看提问措辞，文件、命令、Office、知识库和以后新装的工具照常可见。用户明确要用时，模型调用 `open_management_tools`，下一步恢复，只对本次提问有效。Agent 用程序方式调用工具（`run_code`）时不收起。
- 同一次提问从首轮起即可申请推理票，后续各轮复用本题已算过的前文。提问之间、会话之间和案件之间不复用。
- 升级时核对[运行包契约](../desktop/harness/runtime/README.md)、Web 的 RPC 结构、收件箱事件顺序、工具作用域、模型路由和回送。仓库根运行 `npm --prefix desktop test`，再用 `FT_HARNESS_STAGE=<本机锁定的运行树> FT_HARNESS_NODE=<对应 Node> .venv/bin/python scripts/test.py -q -s tests/test_canvas_query.py`。后者用[合成客户端](../desktop/harness/tests/canvas-query.mjs)和本机脚本化应答核查真实工具注册、连续查询和原件回送。[生命周期用例](../desktop/harness/tests/canvas-lifecycle.mjs)以锁定版会话命令、真实压缩与内存接收端核对切换、拒绝和回收，不调用外部模型或上传日志。未提供运行树时仅跳过需要 DSH 模块的用例。安装入口和本机真模型需另验。

## 查表和计数

先调用 `case_db_schema({})` 获取本次表名、行数、字段含义和类型。画布上接着追问时，表结构已在同一会话里，可直接查询，后台复审每题仍须先查。画布的汇总另附所选流水按币种和方向的合计，由程序算好，模型不自行相加。按对方分组时注明出、入各是谁付谁收。以下五张表都只有当前案件的数据。

| 表 | 粒度与用途 |
| --- | --- |
| `ledger_rows` | 一条生效观察一个 `flow_no`，按 `effective_flows` 读。首选来源与复审核证一致，优先有留存会话的活动来源、入账记录，再按来源号和登记序号排列。金额、余额为精确小数，未知余额为空。号码保留原件写法。`peer_account`、`peer_name` 是对方，出取收款方、入取付款方，方向未定时为空。 |
| `source_records` | 活动来源的每个登记位置 `(source_id,record_no)` 一行。按 `flow_no` 查全部入账和重复支持。用 `sheet`、`header_row`、`src_row` 定位成员、表头区域和物理行。另查 `disposition` 为 `review` 或 `unresolved` 的待核记录，可能没有生效观察。 |
| `pending_members` | 以 `(kind,group_key)` 查双边、同侧或事件待核组全体成员。组内成员未必能互相配对，`candidates_complete` 仅说明登记的候选范围。仍要查组外和未入账的竞争。 |
| `pairs_known` | 已认定的同侧重复、两侧同笔、清算说明同笔，列明成员、保留号、依据和认定方。清算说明关系未记录认定方，写 `unrecorded`。不含待定关系。 |
| `accounts` | 本方登记账号及卡号、户名、主账号标记、观察数、时间范围。账号拼写分组不能单独证明同账。 |

`ledger_rows.time` 取登记本地交易时间，缺时取 UTC。另看 `utc_time` 及各来源的 `source_time`、`time_precision`。来源时钟按该成员、表区登记的日期和时分秒物理列核对登记时刻。已有明示交易时刻时，只有登记读法允许佐证的列才参与核对。未选的业务时间原格仍可下钻查看，不改变交易时刻、时区依据或精度。时分秒格不能单独提供日期，登记时刻或原列依据无法核定时两项均为空。只有日期、午夜未定、仅到分钟、不同时间基准或来源证据不一致时，不能凭排序证明先后。

登记读法确认同一行的多列时刻相容后，明细和汇总下钻均取这些原格共同能确定的最细精度。重复同值或交换列序不改变精度。`20260101123400` 明写到秒，记为 `second`。`2026-01-01 12:34:00.000` 明写小数秒，记为 `fraction`。适用时刻相互冲突时，`source_time` 和 `time_precision` 均为空。

普通折计用 [funds_projection](../app/funds_projection.py) 的同一分区。选中范围内同 `fact_key` 计一次，冲突排除项的键为空，仍保留观察。按 `fact_currency` 核 `fact_amount`。键仅供分组，不能据此决定代表行、顺序或外部结算。按方向、本方等拆组后，同键可能跨组，不能相加各组折计金额求总额，须在原筛选下按币种重新汇总。来源联表会展开重复支持，不能直接求和。另见[金额契约](money-contract.md)。

## 从汇总回到原件

[专用下钻](../app/services/case_database_drill.py)和自由查询使用同一份锁定快照。以下为[合成题](../tests/test_case_database_drill.py)的请求顺序。

1. 查表后，用 `case_db_query` 的 `sql` 核对另一账本和编号竞争。可以依据每次返回自行构造下一条只读查询，复杂关联、计算值和自行编写的聚合只作线索，即便输出了真实登记号也一样。

   ```sql
   SELECT trade_no, own_account, side
   FROM ledger_rows JOIN pending_members USING (flow_no)
   WHERE kind='mirror' ORDER BY trade_no
   ```

   画布的自由查询先核对语法树：金额的合计、比较和排名（含带 LIMIT 的排序）只在直接查 `ledger_rows` 一张表时执行，且每组或条件须限定一个币种。案内有同笔折计时，合计一律改走 `case_db_summary`。套子查询、关联、合并的写法只能列出金额，不能计算，否则不执行并给出改法。画布的汇总另可按月、按摘要分组。没有查到时附上本案的条数、时间范围、币种和账户数，提醒核对条件。后台复审的查询只作线索，不经这两项。

2. 用 `case_db_summary` 固定完整选择和分组。仅接受从 `ledger_rows` 选出含 `flow_no` 的原有列的单表查询，可带 WHERE，其他列不影响结果。不含关联、子查询、计算列、分组、排序和分页。分组始终包含币种，可按工具枚举细分方向、金额、本方账号和对方。按对方分组时，同币种同方向内合计大的排在前面。

   ```json
   {
     "sql": "SELECT flow_no FROM ledger_rows WHERE amount=100.01 AND \"time\">='2026-01-01 09:00' AND \"time\"<'2026-01-01 12:00'",
     "by": "currency,way,amount"
   }
   ```

   `observations/observed` 是观察数和观察金额，`transactions/total` 是本组普通折计笔数和金额。未知币种或不可计算的金额合计为空。`supports` 数登记支持，`pending` 数待核组涉及的观察，`excluded` 数冲突排除项。合成题人民币支出有 2 条观察、4 份支持，按当前待核状态计 2 笔 200.02 元。人民币收入同额 2 笔，含另一账本的入账与另一次反向付款。美元收支各 1 笔 100.01，时段外另 1 笔不计。

3. 用 `case_db_drill` 的 `handle` 原样传回 G 组号。程序重用原 SQL 和完整类型的分组值，按观察号、来源、登记序号逐页列明各份支持。交易列来自生效观察，`source_time` 及定位列来自各份登记。传回 P 号继续未列页。画布另可直接传流水号，查该笔的全部来源。不要从截断的显示文字拼回分组条件。
4. 同一工具传回 D 号，按该份来源的登记序号重查成员和物理行，核验留存原件，读取本表区明确的交易时刻、金额、余额和币种原格。分列日期和时分秒一起回读。金额、收入、支出和余额各自带回对应的独立单位格，金额单位不能代替其他列的单位。列号从 1 起，保留原表头、原值和空格，显式空串与物理缺格分开。身份列不经此工具回送。无法定位或超限时报告未查完，原件变动或不可用时停用该次读取，不改用另一份支持。原格仍需由本题领域工具和程序按完整竞争独立核证。

## 查询与资源边界

- [语句检查](../app/services/case_database_check.py)使用 DuckDB 的 `json_serialize_sql`。只允许一条 SELECT、快照表及白名单内的语法和函数。运行的是检查通过的语法树。下钻只在这份选择外使用固定查询和绑定参数。
- 独立内存库或数据目录 `case-query/` 下的临时库。装数前限制单线程、借用内存 256 MiB 至 2 GiB 并关闭 Python 替换扫描，装数后禁用外部访问、锁定配置。每条查询默认 20 秒。生效流水缺登记来源时建库失败。最多缓存两份快照，按修订重建，闲置清理阈值 10 分钟。
- 注册工具的 SQL 最长 2000 字。复审每页至多 50 行、1500 字，画布每页至多 200 行、6000 字。表结构另限 4000 字，画布因附查账说明限 5000 字。表格长格以 … 结尾，竖线转为 ¦，换行转为空格，空值为 ∅。原件工具单独返回 JSON，不将截短值充作原格。
- 自由查询按指定 ORDER BY 输出，否则按整行排序。总行数只针对当前语句，超过 10 万行只报下限。按唯一键排序后用 LIMIT、OFFSET 续查，偏移按已列行数推进。错误可根据返回说明修正。筛选、截断、空结果和超时都不能排除竞争。
- 画布的自由查询由[合计核对](../app/services/case_money_guard.py)先看语法树。本次流水含多种币种，而金额的 sum、avg、max、min 等既未按币种分组也未限定单一币种时拒绝执行。本案有同笔折计，而金额合计没有用到 `fact_key` 时也拒绝，并指向 `case_db_summary`。后台复审的自由查询不经此项。
