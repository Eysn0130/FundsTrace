# 布局响应性与结构修复交付

## 2026-12-24 按资金方向与中心账户排布（现行）

用户 2026-12-24 要求：小图默认按方向从左到右或从上到下，再次点击布局命令在两个方向间切换；大图按两个以上中心、中心之间的相邻账户和各中心自己的对手展开；节点移动要丝滑。以下是现行规则，下文 2026-10-16 的“自动布局试算第二种引擎”“简单树横向主干”“简单环网格”由本节替代。

- **方向**：`state.layoutDirection` 为 `LR` 或 `TB`，随画布存档、撤销历史和工作草稿保存，旧存档按 `LR`。`TB` 用交换宽高后的同一算法求解再换回，两种读法规则相同。“重新布局”发现当前坐标就是本方向的结果时改算另一方向，用户挪动过节点则先按原方向整理。自动和层次两种布局有方向，其余布局不变。
- **小图（`directed-layers`）**：付款方在前，收款方在后。成环时用贪心次序选出最少的回头关系，次序相同取较小 ID。跨层关系在途经层占一条空道，金额宽高计入层距和行距，细长链按画布长宽比往返折行。
- **闭环（`closed-loop`）**：资金绕一圈回到原处、且没有其他往来时，画成沿画布四边走的一圈。
- **大图（`gathered-centers`）**：中心只按往来结构选，不是业务判断。每个中心的对手围成略方的环，付款方靠来向一侧，收款方靠去向一侧，环内留一圈空带放金额。与多个中心都有往来的账户单独成列，放在这些中心之间。各簇先放最大的，再依次放往来最多的，按画布长宽比试几种松紧，取放得更大且少穿过别的簇的一种。簇间关系超过 130 条且超过簇数的 1.2 倍时已无处可避，减少候选位置和调整轮数；按条数判断，不按耗时，同案结果不变。
- **选择**：不超过 12 个账户或没有分支的用分层；13 到 60 个比较两种排布的适配倍率，分层已看得清时用分层；更多时，四成以上账户各属一个中心才用分簇；400 个以内、有往来的账户对不超过账户数 1.1 倍的图，分层看不清而分簇能大五成时也用分簇，例如很深的分叉树。8,000 个账户以上且中心结构不明显时沿用 `neighborhood-grid`。
- **小图金额不被挡**：全图 36 条关系以内，其中每个相连的小组不超过 14 个账户时，每条关系的金额仍在连线正中，靠挪动账户让开。排好后按画布的画法（弧线或直线）算出每笔金额的位置，有金额被圆点、户名账号或别的金额挡住一成以上时，才在保持付款方向和账户间距的前提下小步挪动、换位或拉开账户，优先挡住的条数为 0，其次画面尽量大，最后把差不多对齐的账户对齐。没有被挡的图保持原样。几个互不相连的小组并排时，各组连同自己的金额一起占位，组间金额不互压。让开需要空间，关系密或四项文字全开的小图，适应全图后会比不让开时小一些。形状简单的树里，画面会把接近水平的金额抬到线的上方，这里仍按正中计算，个别金额可能被挡一部分。试算按次数封顶，不按耗时，同案结果不变。更大的图允许合理遮挡。改用直线或弧线后，第一次点“重新布局”先按原方向为新画法排一次。增量上图只放新账户，不挪已有账户，被挡时点“重新布局”。
- **Accounts added to a small graph** (up to 36 relations, so also after a trace): accounts that are already there keep their place. A new account goes on in payment direction, payees after and payers before the account they were traced from, at a distance that leaves the amount clear of both names. Accounts, names, amounts and lines that are drawn or about to be drawn count as taken, so no amount is covered. After a trace the view moves only when an added account or its amount is not fully visible: it then takes in the whole graph, or only the additions when the whole graph would no longer be readable.
- **Accounts that come back**: the canvas remembers the place of an account that is taken off. When the account is added again and another account, or its name, now lies on that place, the returning account gets the nearest free place, clear of accounts, names and drawn amounts. No other account moves. Of several that come back to one place, one the user fixed keeps it, then the one first by ID. The place of a fixed account is not given to an added account while the fixed one is off the canvas; a new layout or a drag can still put another there, and the fixed account then returns to its place all the same. When more than 32 would have to move, they are put down together beside the graph, as new accounts are. Reading the screen again, for example after an import, is no return: nothing moves. Undo and saved canvases restore the exact places they recorded.
- **Reopening a canvas**: what the user makes on a canvas is kept with the case without a save of his own (`canvas_drafts`, [canvas-drafts.js](../static/canvas-drafts.js)), written within a second of a change and when the canvas, the case or the window is left: notes, groups, fixed accounts, styles, display choices, and, up to 2,000 accounts, positions, direction, layout and hand-made lines. The default canvas (0) has no name and keeps all of it there. A named canvas keeps what was made since its last save, which takes the draft's place. Opening the canvas again, also after a restart, shows it, and a case package carries it. Filters and hidden accounts are not kept. Each write names itself by a new revision and the ones its page knows; the service refuses a page that has not seen the newest, and that window says so and writes no more to this canvas until it is opened again.
- **按画布大小收放**：排布以画布的实际宽高和当前方向评判。放得下时间距宽松；放不下时先收间距再缩小画面，从左到右的分层图层距最少收到金额文字仍能放在两个圆点之间，户名允许与相邻金额挤近；从上到下时金额横写，斜向关系的金额可能压到旁边账户。400 个账户以内的分簇图在适应后小于原始大小时，另试收紧的簇，至少大一成才采用。中心之间往来超过 30 条时只试一种收紧，按条数判断。画布不足的部分仍靠缩小，不隐藏文字。
- **面板开合**：画布右边界移动后，画面仍是上次“适应全图”的样子才会跟着调整，单独拖左侧查询栏不触发。自动或层次布局、没有撤销记录、没有手工折点、坐标与排布结果完全一致的画布（400 个账户以内）按新宽度重排间距，方向不变；其余只平滑地重新适应，账户坐标不变。用户自己缩放或平移过画面时不动。拖动、命令和导出进行中不动，在一分钟内结束的随后补上。切换画布再回来或撤销之后，要先适应一次才会继续跟随。
- **有撤销记录时**：撤销步骤存绝对坐标，面板开合不挪账户，画面会比重排后小。此时点“重新布局”先按原方向为新宽度排一次，再点才换方向。
- **稳定**：尺寸先取整，次序只取决于 ID 和结构，同样大小的画布上，输入顺序和测量末位误差不改变结果。固定的账户坐标不动，展开时原有账户不动。
- **移动**：`graph-layout-motion.js` 只改绘制图形，模型、历史、存档和相机始终是最终值。新账户从来源账户长出。按下指针、滚轮或按键立即显示最终画面，“减少动态效果”和页面隐藏时不播放。超过 400 个图元时用点和线过渡，再淡入完整画面。
- **中心账户**：记录超过 12 条后圆点按对数继续放大，最多再加 24。40 到 7,999 个账户的画布缩小时，中心户名和号码反向放大，目标是屏幕 11px、最多 12 倍，放大到碰到旁边账户的图形或文字为止，所以密的图达不到 11px，也可能压住此时已读不清的关系文字；文字内容、存档和导出不变，放大画面后恢复原字号。其他文字仍随画布缩放、照常全部绘制，不淡出。

合成图实测（云端 Linux、软件绘制）：10 到 2,000 个账户切换方向，动画帧间隔中位 17ms，往返坐标逐点一致；提交最终画面的那一帧 300 个账户约 0.25 秒，2,000 个约 0.8 秒，8,000 个约 1.3 秒。各合成结构完整文字框重叠为 0。未在 Windows 安装版上计时。

日期：2026-10-16。维护源码为 funds-trace，只使用独立合成预览与临时数据库；未改原 fund-tracker 数据，未打包。此记录接续 [三批施工计划](graph-layout-resilience.md)，历史性能记录不作为当前候选的计时证据。

## 本次行为

- 计算期间保留完整旧图，允许画布平移、滚轮缩放、Fit、缩略图定位和功能区相机命令。节点／关系几何、历史、保存与导出等写操作等待当前任务完成；提交期间保持短的同步原子事务。计算后的自动 Fit 只在用户未改相机时执行。
- 字体加载、视口尺寸或覆盖区改变会终止过期任务，合并最新输入后重算。重算继承原相机所有权，避免用户缩放后被迟到 Fit 覆盖。案件、画布、graph/view、revision、requestId 与 taskId 均在回包及提交边界校验。
- 纯文字测量采用每个 Canvas context 的有界缓存，包含内容、真实字体／整形属性与字体代次；不缓存 G6 位置。单次 Fit 复用同倍率包络，最终倍率刷新一次标签；坐标相同不重复刷新全图位置。
- 统一 Worker 协议处理纯布局、候选质量与路由建议；按任务首次加载内核，每个 graphView 最多保留一个成功完成的空闲 Worker，后续候选与路由串行复用；停止任务时销毁活动 Worker，切换画布／重建释放空闲 Worker，停放前清除任务回调。失败以相同输入恢复一次，取消、超时和结束释放 Worker。没有在半更新的 G6 事务内让出线程。
- 小图及力导向保留实际场景上的同步路由；其他布局只有本视图实测规划耗时达到 50ms 才在下次提交前后台规划，避免凭节点数预规划。力导向的下一基线会改变，上一轮规划昂贵并不能证明下一轮会通过真实质量预算。后台建议最终仍用真实 G6 曲线与文字检查七项质量。预算不完整时保留基线，规划器提前停止已确定无法验收的候选计算。未隐藏账户、关系或标签，也未降低金额精度、布局迭代次数或质量门禁。
- 分区在既有社区组内先完成拓扑遍历再分批，修复移走枢纽后大量单点批次；简单有向环按真实连接次序排布，大于 24 点时留出外周闭合通道，避免闭合边中心折线穿过第三节点；多行 SCC／力导向关系文字参与间距偏好。人工折点保持世界坐标，追加与 Fit 不借此自动移动旧节点。

固定下方 6 CSS px 的节点标签、简单支路右弧、简单水平关系上方文字、复杂关系所属线中段留缝，以及文字无底色／边框／引导线，继续使用原共享渲染规则。顶栏与画布区域未重新设计。

## 测量与验收

环境为 Apple M4 Pro、macOS 26.5.2、Codex 内置 Chromium；1280×720 CSS 视口、755×516 实际画布，原功能区和查询区保留。冻结前后静态资源，临时合成数据库独立。计时从真实控件事件到历史空闲及随后两次 rAF；不包括工具控制往返，不等同显示器呈现时间或整机 INP。期间没有并行测试／构建／性能工作。阶段调用相互嵌套，不能相加。

### 重复操作分布

各预热后 30 次；P95 为 nearest rank。千点夹具实际为 1000 个交易账户／990 条关系，早期夹具名中的“1001”不作为计数。

| 图／布局 | 指标 | 基线 | 本候选 |
| --- | --- | ---: | ---: |
| 1000／990，资金流向分层 | 完成中位数 | 355.05ms | 200.75ms |
| 同上 | P95 | 369.60ms | 336.00ms |
| 同上 | 样本最长主线程长任务 | 286ms | 258ms |
| 81／80，智能布局 | 完成中位数 | 130.10ms | 129.05ms |
| 同上 | P95 | 169.80ms | 147.50ms |

千点的重复中位数约 1.77 倍；完整输入缓存与相同坐标跳过刷新在连续重复中起效，**不代表冷启动、首次切换或所有图都有 1.77 倍**。大图仍有 258ms 长任务；不能称为持续 60 FPS 或零卡顿。81 点智能图在初步三次样本中偏慢，30 次中位数基本持平，不隐去波动。

### 跨规模与五种布局

每格为预热后 3 次中位数（ms），用于覆盖与初步对比，不发布各格可靠 P95。各次均保留全部节点／边／标签，候选的 100 次操作均提交成功。

| 节点／关系 | 布局 | 基线 | 本候选 |
| --- | --- | ---: | ---: |
| 18／47 | 智能 | 102.9 | 78.3 |
| 18／47 | 资金流向分层 | 49.9 | 42.6 |
| 18／47 | 复杂图分区 | 84.7 | 77.7 |
| 18／47 | 主叶铺开 | 58.3 | 50.1 |
| 18／47 | 力导向 | 68.4 | 59.9 |
| 81／80 | 智能 | 119.7 | 136.3 |
| 81／80 | 资金流向分层 | 86.3 | 77.7 |
| 81／80 | 复杂图分区 | 118.8 | 103.6 |
| 81／80 | 主叶铺开 | 136.3 | 128.0 |
| 81／80 | 力导向 | 118.4 | 110.5 |
| 160／216 | 智能 | 202.3 | 178.1 |
| 160／216 | 资金流向分层 | 170.0 | 161.1 |
| 160／216 | 复杂图分区 | 218.8 | 137.6 |
| 160／216 | 主叶铺开 | 184.4 | 120.6 |
| 160／216 | 力导向 | 220.3 | 195.0 |
| 400／458 | 智能 | 262.0 | 227.6 |
| 400／458 | 资金流向分层 | 244.7 | 251.7 |
| 400／458 | 复杂图分区 | 203.7 | 194.3 |
| 400／458 | 主叶铺开 | 240.9 | 243.3 |
| 400／458 | 力导向 | 262.3 | 245.7 |
| 1000／990 | 智能 | 562.6 | 461.5 |
| 1000／990 | 资金流向分层 | 346.3 | 319.2 |
| 1000／990 | 复杂图分区 | 436.5 | 403.4 |
| 1000／990 | 主叶铺开 | 361.6 | 336.7 |
| 1000／990 | 力导向 | 643.1 | 603.0 |

22 格中位数更短，3 格更长。400 点分层与主叶布局完成时间略增（约 3%／1%），最长主线程任务的三次中位数则从 209ms 降为 119／118ms：这是本次后台化的响应性收益，不能写成所有场景完成得更快。160 点分区／主叶的中位完成时间约减少 37%／35%。

### 实际交互与持久化

- 千点力导向各 5 次，在 computing 阶段发送真实滚轮：基线 5 次 pointer-events=none，相机均未响应；候选 5 次均改动相机，下一 rAF 回执 3.9—4.4ms。此数是本组已接收事件到下一 rAF，不是普遍输入延迟或物理显示时间。提交阶段仍保持原子锁。
- 真实 SYN-C003 的 7×3 CSS px 微拖动、其他节点不动、6px 下方标签、撤销／重做通过；保存后切换并重开，坐标在既有快照精度内一致（位置保留两位小数，最大约 0.005 世界单位误差）。
- 真实 PNG／HTML 导出按钮执行后，节点位置、控制点和相机恢复一致。此次验证导出后的画布恢复；没有把当前下载文件再作为独立离线浏览器打开验收，不能以此声称所有离线文件目视通过。格式及金额的自动回归另见测试。
- 复杂图 18 节点／47 关系：节点间距 6 CSS px，47 条关系中段留缝，所有标签无底色／边框／引导线。实际画布 755→1280→755 像素及 Fit 后世界坐标不变，间距仍为 6px。

### 检查及证据

- 主体候选的 25 个定向 Python 文件 133 项通过。后续 Worker 复用与执行调度的最终受影响检查：两个完整交互 harness 455 项通过；Worker／桌面资源两文件 5 项通过（含 8 项 Node Worker 协议检查）。结构／质量／Worker 78 项在环闭合修复后通过。以上有包含关系，不相加为独立覆盖数。
- 纯路由与冻结基线对照：完整基线仍全字段相同；不完整基线保持同样的空 routes 和 baseline，明确将 candidates/checks 提前置零，不再把原本注定丢弃的规划跑完。对应对拍及 Worker 共 20 项当时通过；后续只改 Worker 加载／复用方式，内核未变。
- 最终布局内核 265 组合成矩阵，覆盖八类结构、24／81／400 点、两种视口以及五类 1000 点结构。全部身份、输入不可变、有限坐标与独立重叠计数核对通过；80 个 24 点场景重复／倒序一致。仍有 100 组估计 Fit 下节点完整占位重叠、265 组估计字体小于 12px；这是有限画布及几何压力的已知结果，**不是可读性全通过**。该核测试不代表 G6 曲线路由或产品容量。
- 新的 25／81 点大环反例先失败后通过，检查每条中心折线对第三节点完整占位及 8px 余量；真实曲线仍以 G6 门禁为准。
- 最终静态资源 90 文件与冻结指纹相符；语法与 diff 空白检查通过。资源闭包检查不代表 Windows 安装包／GUI／DPI 验收；未打包。

本机证据目录：`/Users/sun/.codex/visualizations/2026/10/16/01a1440e-4a94-7643-8e62-f6f6e77d9059/layout-pipeline/`。最终资产为 `candidate-delivery-assets`，指纹为同名 JSON；计时原始回执为 `browser-matrix.json`（筛 candidate=delivery／baseline）、`browser-repeats.json`、`browser-inputs.json`；内核为 `matrix-final.json`。`ui-*.json` 对应相同渲染／保存实现的 Worker 复用候选，之后只收敛调度阈值与 force 的执行路径，没有改变样式／序列化。中间版本的失败计时保留，不将其写成最终收益。

## 适用边界

内核合法且事实未变不等于任意密集图都可一屏读清。force 的关系长度是优化偏好；非简单 SCC 不保证全局最优交叉。分区是几何布局，不判定业务团体。固定像素的文字间距、完整图跨度与相机最小倍率可能无法同时满足，此时提示局部阅读，不篡改事实或压缩间距来制造可读性通过。

路由单次质量检查预算 120000、最多评估 320 条候选边；超过 3000 节点／1500 边跳过精修。unknown／sampled／limited 不能解释为零碰撞。这些保护值不是产品容量承诺。

主线程仍需原子更新 G6 形状和真实文字；后台化不能保证千点提交持续达到 60 FPS。本次不引入 Rust／Wasm，后续应根据残余真实渲染热点决定批次更新／渲染调度，而非以语言理论速度代替端到端证据。
