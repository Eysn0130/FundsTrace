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

除另行注明，下表各项都来自 `app/main.py` 的 `_graph`：连线和节点合计由 `funds_projection.graph_summaries` 算出，全图、筛选图、时间窗口和播放帧走同一条查询。

| 画布上的数字 | 前端位置 | 接口字段 | 说明 |
| --- | --- | --- | --- |
| 连线金额、笔数 | `edgeLabel` | `edges[].amount_totals`、`cnt` | 代表记录在该连线上的各笔 |
| “已计入另一连线” | `edgeLabel`、`countedElsewhereText` | `counted_elsewhere`、`counted_on`、`elsewhere_ids` | 只作说明，不带金额 |
| 节点收入、支出 | 节点资料、节点提示 | `nodes[].in_*`、`out_*` | 等于该节点各连线与各行小计之和 |
| 节点下的取现、费用、利息等小计 | `nodeLabel` | `terminal_subtotals` | 没有对手的记录，不造节点 |
| 未绘制笔数和金额 | `updateGraphLedgerSummary` | `undrawn` | 两端都没有可显示账号的记录，随时间窗口变 |
| 时间窗口、播放帧的连线、节点、小计 | `displayGraph` | `/api/canvas/investigation/time` 的 `nodes`、`edges`、`undrawn` | 窗口内重新计，不沿用全图的数 |
| 窗口和帧的合计 | `summary`、`frameFacts` | `summary.transactions` | 等于窗口内各连线、小计与未绘制之和 |
| 关系金额筛选、线宽、币种选项 | `FundsGraphRelations` | `edges[].amount_totals` | 与连线标签同一个数 |
| 点开连线的明细 | 连线侧栏 | `/api/flows`，`ids` 取自该连线 | 列出全部原记录，已并入另一条的标明 |
| 追踪核对的两条方向线 | `contextFundsMarkup` | `/api/context/edge` 的 `directional_funds.booked` | `trace_review._lines`，与连线标签相等 |
| 追踪核对的总额、净值 | `renderContextLines` | `directional_funds.totals` | 两条方向线按币种相加、相减 |
| 账户资料的收支 | 节点侧栏 | `/api/accounts/{账户}/profile` | 整个案件的合计，画布只放一部分流水时会大于节点 |
| 工作簿“资金统计”“追踪流水”“待调取账号” | 导出 | `_tracked_workbook`、`_pending_accounts` | 与整张画布相等 |

时间窗口的起止都包含在内。结束时间只写日期时，算到当天最后一刻。流水查询、筛选图和时间窗口取法相同。

只有户名的对手在各本方账户下各成一个叶子。它的资料、流水和追踪核对都只取该本方账户下这个户名的记录。

顶部的“账面往来”是另一项统计，按原件账面核对口径计，见[金额契约](money-contract.md)，不与连线合计相比。

## 守护用例

`tests/canvas_money_reference.py` 从逐行流水独立计算画布应显示的数，不调用产品的汇总代码。`tests/test_canvas_money_reference.py` 用它逐项核对上表。

两者不一致时改产品代码。只有本文的规则变了，才改参照。
