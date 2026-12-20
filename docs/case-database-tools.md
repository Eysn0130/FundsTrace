# 本案 DuckDB 只读工具

## 入口与授权

[工具注册](../app/services/case_database_review.py)为每次授权创建四个工具。模型不指定案件、库路径、修订或授权范围。

- 复审由 [card_queue](../app/services/decisions/card_queue.py) 调用 `for_question(scope, active)`，随本题工具一起借给 MCP。仅为有分析修订的案件题注册。按本题 `member_ids`、`record_ids`、`anchor_id` 和 `record_id` 限定可回读的交易原格。其他竞争观察仍可查登记位置。
- 画布的 Python 注册入口 `for_canvas(scope, active)` 返回本机 MCP 工具元组。宿主提供整数 `case_id`、`canvas_id`、`generation`、会话 `session_id`、`analysis_revision` 及本次绑定的存活检查。只可用于获准读全案的本机会话。画布限定发起窗口的授权，查询范围包含画布外的本案竞争。桌面宿主须在换案、换画布、重绑或退出时撤销原代次，即使回到原案也重新注册。工具注册本身无法证明桌面已接入。
- 每次读取前和回送前核对绑定、授权、修订及适用的画布。两端共用[案件快照](../app/services/case_database.py)，各自持有下钻位置。位置只在发出它的注册内有效，最多保留最近 500 个，失效后重新汇总。
- 查询值和必要原格只给授权本机模型。SQL 走 MCP 的限长文本参数，回执只存参数摘要与长度、结果摘要、计数和截断状态。画布本机 `logs/case-query.jsonl` 记时间、案件、语句摘要、涉及的表、行数和结果码。语句和原值不进回执或共享日志。四个工具的 `cited` 均为空，不能凭查询结果授予领域工具的已见记录、正式引文或写入权限。

## 查表和计数

先调用 `case_db_schema({})` 获取本次表名、行数、字段含义和类型。以下五张表都只有当前案件的数据。

| 表 | 粒度与用途 |
| --- | --- |
| `ledger_rows` | 一条生效观察一个 `flow_no`，按 `effective_flows` 读。首选来源与复审核证一致，优先有留存会话的活动来源、入账记录，再按来源号和登记序号排列。金额、余额为精确小数，未知余额为空。号码保留原件写法。 |
| `source_records` | 活动来源的每个登记位置 `(source_id,record_no)` 一行。按 `flow_no` 查全部入账和重复支持。用 `sheet`、`header_row`、`src_row` 定位成员、表头区域和物理行。另查 `disposition` 为 `review` 或 `unresolved` 的待核记录，可能没有生效观察。 |
| `pending_members` | 以 `(kind,group_key)` 查双边、同侧或事件待核组全体成员。组内成员未必能互相配对，`candidates_complete` 仅说明登记的候选范围。仍要查组外和未入账的竞争。 |
| `pairs_known` | 已认定的同侧重复、两侧同笔、清算说明同笔，列明成员、保留号、依据和认定方。清算说明关系未记录认定方，写 `unrecorded`。不含待定关系。 |
| `accounts` | 本方登记账号及卡号、户名、主账号标记、观察数、时间范围。账号拼写分组不能单独证明同账。 |

`ledger_rows.time` 取登记本地交易时间，缺时取 UTC。另看 `utc_time` 及各来源的 `source_time`、`time_precision`。来源时钟按该成员、表区登记的日期和时分秒物理列核对登记时刻。时分秒格不能单独提供日期，登记时刻或原列依据无法核定时两项均为空。只有日期、午夜未定、仅到分钟、不同时间基准或来源证据不一致时，不能凭排序证明先后。

普通折计用 [funds_projection](../app/funds_projection.py) 的同一分区。选中范围内同 `fact_key` 计一次，冲突排除项的键为空，仍保留观察。按 `fact_currency` 核 `fact_amount`。键仅供分组，不能据此决定代表行、顺序或外部结算。按方向、本方等拆组后，同键可能跨组，不能相加各组折计金额求总额，须在原筛选下按币种重新汇总。来源联表会展开重复支持，不能直接求和。另见[金额契约](money-contract.md)。

## 从汇总回到原件

[专用下钻](../app/services/case_database_drill.py)和自由查询使用同一份锁定快照。以下为[合成题](../tests/test_case_database_drill.py)的请求顺序。

1. 查表后，用 `case_db_query` 的 `sql` 核对另一账本和编号竞争。可以依据每次返回自行构造下一条只读查询，复杂关联、计算值和自行编写的聚合只作线索，即便输出了真实登记号也一样。

   ```sql
   SELECT trade_no, own_account, side
   FROM ledger_rows JOIN pending_members USING (flow_no)
   WHERE kind='mirror' ORDER BY trade_no
   ```

2. 用 `case_db_summary` 固定完整选择和分组。仅接受从 `ledger_rows` 直接选 `flow_no` 的单表查询，可带 WHERE。省略关联、子查询、计算列、分组、排序和分页。分组始终包含币种，可按工具枚举细分方向、金额和本方账号。

   ```json
   {
     "sql": "SELECT flow_no FROM ledger_rows WHERE amount=100.01 AND \"time\">='2026-01-01 09:00' AND \"time\"<'2026-01-01 12:00'",
     "by": "currency,way,amount"
   }
   ```

   `observations/observed` 是观察数和观察金额，`transactions/total` 是本组普通折计笔数和金额。未知币种或不可计算的金额合计为空。`supports` 数登记支持，`pending` 数待核组涉及的观察，`excluded` 数冲突排除项。合成题人民币支出有 2 条观察、4 份支持，按当前待核状态计 2 笔 200.02 元。人民币收入同额 2 笔，含另一账本的入账与另一次反向付款。美元收支各 1 笔 100.01，时段外另 1 笔不计。

3. 用 `case_db_drill` 的 `handle` 原样传回 G 组号。程序重用原 SQL 和完整类型的分组值，按观察号、来源、登记序号逐页列明各份支持。交易列来自生效观察，`source_time` 及定位列来自各份登记。传回 P 号继续未列页。不要从截断的显示文字拼回分组条件。
4. 同一工具传回 D 号，按该份来源的登记序号重查成员和物理行，核验留存原件，读取本表区明确的交易时刻、金额、余额和币种原格。分列日期和时分秒一起回读。金额、收入、支出和余额各自带回对应的独立单位格，金额单位不能代替其他列的单位。列号从 1 起，保留原表头、原值和空格，显式空串与物理缺格分开。身份列不经此工具回送。无法定位或超限时报告未查完，原件变动或不可用时停用该次读取，不改用另一份支持。原格仍需由本题领域工具和程序按完整竞争独立核证。

## 查询与资源边界

- [语句检查](../app/services/case_database_check.py)使用 DuckDB 的 `json_serialize_sql`。只允许一条 SELECT、快照表及白名单内的语法和函数。运行的是检查通过的语法树。下钻只在这份选择外使用固定查询和绑定参数。
- 独立内存库或数据目录 `case-query/` 下的临时库。装数前限制单线程、借用内存 256 MiB 至 2 GiB 并关闭 Python 替换扫描，装数后禁用外部访问、锁定配置。每条查询默认 20 秒。生效流水缺登记来源时建库失败。最多缓存两份快照，按修订重建，闲置清理阈值 10 分钟。
- 注册工具的 SQL 最长 2000 字。复审每页至多 50 行、1500 字，画布每页至多 200 行、6000 字。表结构另限 4000 字。表格长格以 … 结尾，竖线转为 ¦，换行转为空格，空值为 ∅。原件工具单独返回 JSON，不将截短值充作原格。
- 自由查询按指定 ORDER BY 输出，否则按整行排序。总行数只针对当前语句，超过 10 万行只报下限。按唯一键排序后用 LIMIT、OFFSET 续查，偏移按已列行数推进。错误可根据返回说明修正。筛选、截断、空结果和超时都不能排除竞争。
