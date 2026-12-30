# 画布金额口径

画布上的每个笔数和金额都按当前认定计：`selected-transactions-v1`，定义见[金额契约](money-contract.md)。本文列出每个数字显示在哪里、取自哪个接口字段、由哪段查询算出，供改动这些位置时核对。

## 共同规则

- 只计入有效流水（`effective_flows`）中属于当前画布的行。冲正、重复不在其中。
- 同一笔有两条记录时计一次，记在代表记录所在的连线上。另一条记录若落在别的连线，那条连线不重复计，标“已计入另一连线”。
- 尚未认定的同笔组按原记录分别计，组数另列，不给金额范围。
- 每个币种单独合计，不同币种不相加。
- 有一笔金额读不出时，所在币种的合计显示“金额待定”，不显示 0，也不显示少算的数。
- 收支方向以流水登记为准。摘要、备注不参与金额、单位和方向。
- 前端不加总。证据范围（`funds` 的上下界）只作依据，不作显示金额，也不用于筛选、线宽和币种选项。

## 数字与来源

除另行注明，下表各项都来自 `app/main.py` 的 `_graph`：取数由 `app/canvas_totals.py` 的 `records` 和 `within` 决定，连线和节点合计由 `funds_projection.graph_summaries` 算出。全图、筛选图和时间窗口走同一条查询，播放帧见[时间播放](#时间播放)。

| 画布上的数字 | 前端位置 | 接口字段 | 说明 |
| --- | --- | --- | --- |
| 连线金额、笔数 | `edgeLabel` | `edges[].amount_totals`、`cnt` | 代表记录在该连线上的各笔 |
| “已计入另一连线” | `edgeLabel`、`countedElsewhereText` | `counted_elsewhere`、`counted_on`、`elsewhere_ids` | 只作说明，不带金额。`elsewhere_ids` 是其中的记录 |
| 节点收入、支出 | 节点资料、节点提示 | `nodes[].in_*`、`out_*` | 等于该节点各连线与各行小计之和 |
| 节点下的取现、费用、利息等小计 | `nodeLabel` | `terminal_subtotals` | 没有对手，或几处原件写的对手互相矛盾的交易，不造节点。同一笔已按另一条记录画在连线上的，不再计入小计。类别只看银行登记的交易类型和渠道 |
| 节点下的“收付待定” | `nodeLabel` | `nodes[].open_rows` | 该账户收付方向未定或是否计入未定的原行，写条数和分币种金额。不计入收入、支出、笔数和任何连线，也不随筛选和时间窗口变。小黄点打开所在的导入记录 |
| 未绘制笔数和金额 | `updateGraphLedgerSummary` | `undrawn` | 两端都没有可显示账号的交易，几条记录写的同一笔只算一笔。随时间窗口变；连线筛选时，同一笔若有另一条记录已画在所选范围内，计在那里，不再计入未绘制 |
| 时间窗口的连线、节点、小计 | `displayGraph` | `/api/canvas/investigation/time` 的 `nodes`、`edges`、`undrawn` | 窗口内重新计，不沿用全图的数 |
| 播放帧的连线、节点、小计 | `displayGraph`、`scopeGraph` | `/api/canvas/investigation/frame` 的同名字段 | 与同一时刻的 `/time`、`/api/graph/view` 逐项相等 |
| 窗口和帧的合计 | `summary`、`frameFacts` | `summary.transactions` | 等于窗口内各连线、小计与未绘制之和 |
| “时间依据不同，未参与播放” | `summary` | `summary.other_clock_count` | 计入窗口合计，但时区依据与播放时间轴不同，不进任何一帧 |
| 关系金额筛选、线宽、币种选项 | `FundsGraphRelations` | `edges[].amount_totals` | 与连线标签同一个数 |
| 点开连线的明细 | 连线侧栏 | `/api/flows`，`ids` 取自该连线 | 列出全部原记录，已并入另一条的标明 |
| 追踪核对的两条方向线 | `contextFundsMarkup` | `/api/context/edge` 的 `directional_funds.booked` | `trace_review._lines`，与连线标签相等 |
| 追踪核对的总额、净值 | `renderContextLines` | `directional_funds.totals` | 两条方向线按币种相加、相减 |
| 账户资料的收支 | 节点侧栏 | `/api/accounts/{账户}/profile` | 整个案件的合计，画布只放一部分流水时会大于节点 |
| 路径各跳的金额、笔数 | 图内找路径 | `/api/canvas/investigation/paths` 的 `steps[].amount`、`count` | 按币种分开，计这条关系上有记录的各笔。一笔计入另一连线时，这里仍写出它的金额，所以各跳不能相加 |
| 工作簿“资金统计”“追踪流水”“待调取账号” | 导出 | `_tracked_workbook`、`_pending_accounts` | 与整张画布相等 |
| 导出网页、图片、PDF 上的连线和节点文字 | `collectGraphSnapshot` | 同画布 | 取画布上写出的字，不重算。计入另一连线的，网页上悬停时说明计在哪条 |

时间窗口的起止都包含在内。结束时间只写日期时，算到当天最后一刻。流水查询、筛选图、时间窗口和路径查找取法相同。

**带出程序的时间。** 只写日期、或写不带时区偏移的 00:00:00 的流水，几点发生不明，工作簿、资金统计分析简报、逐行处置报告、分析报告、来源份额、图内路径文件，以及导出网页、图片、PDF 上的连线文字都只写日期（`transaction_time.written`）。写明时区偏移的零点照写。用户自己选的起止时间和日历时段不是交易时间，不改；原件单元格的原文照录。工作簿的时间列是文本：只写日期的排在当天有时刻的之前，与时间先后一致。

只有户名的对手在各本方账户下各成一个叶子，键为 `ftn_` 开头。它的资料、流水和追踪核对都只取该本方账户下这个户名的记录。`/api/flows` 收到叶子键并带 `account_exact=1` 时按此精确取数，不按户名模糊查。

追踪核对打开时，前端随连线的记录一并送回 `elsewhere_ids`，因为哪条连线计入这一笔取决于当时的窗口和筛选。服务端逐条核实它确与本画布另一连线上的记录是同一笔，否则拒绝。用户作出或撤回认定后，核对窗口按重画后的连线重新取记录。

## 时间播放

播放由 `app/canvas_playback.py` 计数，不逐帧查库：

- 打开播放（`/api/canvas/investigation/playback`）时把窗口内的流水、同笔认定和窗口图一次读出，返回各时间点。
- 每一帧（`/api/canvas/investigation/frame`）取已到时刻的流水，在内存里按同一规则计：同一笔计一次，记在已到各条中排在最前的代表记录上，合计仍由 `funds_projection` 的解码函数写出。只有流水发生变化的账户和连线才重算。
- 打开时先把整个窗口在内存里计一遍，与窗口图逐项比较。不一致就不用内存结果，各帧改为逐帧查库，并记入日志。这项自检只比整个窗口，中途各时刻由下面的用例守护。
- 每一帧都核对案件修订、画布成员和未决的追踪步骤。导入、撤回、认定、上图、移出或作出追踪决定之后，已读出的内容作废，重新读取。
- 播放期间账户的户名和卡号沿用窗口的，不随帧改变。
- 窗口内两端都有账户的流水，有的带时区、有的不带时不能播放，按帧取数一律拒绝。`/api/graph/view` 只看筛选后剩下的流水，剩下的同为一种时仍会作答。缺一端账户或对手只有户名的流水，时间依据与它们不同时不妨碍播放，只是不进任何一帧。

## 供其他模块调用的合计

需要“谁付给谁多少”时调用 `app/canvas_totals.py`，不另写汇总：

- `relation_totals(case_id, account, counterparty, direction, ...)`：一方付给另一方的合计。两边可以各给一个账户或一组账户。`direction` 为 `out` 或 `in`，两个方向不相加。
- `all_relation_totals(case_id, ...)`：一次返回全部关系。没有对手的记录单列一行，对手为空。各行相加等于所选流水的合计。

两者返回 `cnt`、`amount_totals`、`total`、`undecided_groups`，可选参数相同：

| 参数 | 含义 |
| --- | --- |
| `canvas_id` | 只计该画布上的流水。不给则计整个案件 |
| `start`、`end`、`include_undated` | 时间窗口，取法同画布 |
| `currency` | 只计一个币种，空串为未标注币种 |
| `flow_ids` | 只计给定的流水，供先按金额、摘要等条件筛选再合计 |

`undecided_groups` 是两条记录都计在这一行上的待认定组数。两条记录分在两条关系上时，单问哪一条都是 0，把两边的账户一起给 `relation_totals` 才会计入。

账户须是画布节点的键（`nodes[].account`），不是原件上的卡号。这两个函数不核对案件和画布是否存在，由调用方先核对，否则得到的是空结果。

同一笔的两条记录都在所选范围内时计一次，只有一条在内时也计一次。窗口带时区而所选流水都没有时区时，抛出 `ValueError("time_basis_incomparable")`。

顶部的“账面往来”是另一项统计，按原件账面核对口径计，见[金额契约](money-contract.md)，不与连线合计相比。

## 守护用例

`tests/canvas_money_reference.py` 从逐行流水独立计算画布应显示的数，不调用产品的汇总代码。`tests/test_canvas_money_reference.py` 用它逐项核对上表和公用合计，包括画布和导出网页上写出的字。随机案另按原文件逐笔数一遍，撤回一本账后再数一遍，画布与案件统计都须相等。随机案含对方户名为空、写产品名的行，也含“三一”“天一”这类像产品名的真户名。

`tests/playback_frames.py` 把播放帧与同一时刻逐条查库的结果逐项比较，`tests/test_canvas_playback.py` 和 `tests/test_time_playback_*.py` 用它守住播放。

两者不一致时改产品代码。只有本文的规则变了，才改参照。
