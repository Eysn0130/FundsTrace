# FundsTrace 金额契约

金额契约标记为 `funds-money.v1`。数据库继续使用 `DECIMAL(18,2)`，不迁移原库、不更换图引擎。计算直接取 Decimal；旧 API 与 v1 都把金额输出为固定两位十进制字符串，例如 `"9999999999999999.99"`、`"0.01"`、`"-0.01"`。缺失余额仍为 `null`。计数与允许近似的指标保持 JSON number，不能使用金额格式器格式化计数。

传统界面 `FundsMoney.format` 与 React `formatMoney` 对十进制字符串采用相同显示规则：整数或一至两位小数可带正负号，按千分位显示并补足两位小数，去掉前导零、正号及负零的负号；不截断或舍入分以下精度。`null`、`undefined` 和空串默认显示“—”，其他不符合格式的值显示“金额格式错误”，不会补成零。传统界面仍可为缺失值指定空白等占位，并保留受控旧调用的安全整数输入；这不改变 API 金额必须为字符串的契约。币种、计数、比例及资金范围继续由各自调用方表达，格式器不推定其业务含义。带币种的合计（`FundsMoney.currency`、`totals`）遇到缺失金额显示“币种 金额待定”，不显示“—”或 0。

条件来源份额接口内部使用任意精度整数分，响应中的交易金额、最小/最大来源份额、FIFO 及分配见证仍为十进制字符串。事件金额与分录合计分开；来源本金只在指定账本条件与边界下核对，沿途交易额及各目标独立上界不能累加为本金。见[条件与证据契约](folder-evidence-import.md#事件与条件来源份额)。

| 数据 | 规则 |
| --- | --- |
| 流水、余额、方向汇总、图谱边合计、路径/环路各交易边合计、配对转出合计及差额 | 精确到分；Python Decimal，前端字符串/BigInt |
| 币种 | 独立计算；空字符串与 NULL 统一为“未标注币种”，不推定为人民币。导入时原表没有任何币种栏，或币种栏、未绑定用途的类币种栏本行为空或写明人民币的非零金额行，按人民币入账并记明依据，仅表前写明一种外币时待核（为空的行另在表前列出含外币的多个币种或写外币数字代码时待核）；没有币种栏和类币种栏时，说明行里的外币名称或代码只在币种语境下（如美元账户、某某银行港币账户对账单、交易明细（美元），而非户名或“李福林账户”里的字样）才使该行的币种留空（未标注币种，照常计入、不并入人民币），币种标签只放行封闭清单内的值（全部、人民币、¥ 等）；币种栏写 ¥、￥ 按人民币计；繁体或符号币种栏（交易幣別、外币符号）按类币种栏读，Excel 金额格的格式码写明外币时（不含内置货币格式编号回填的 $），沿用默认、币种格为空或写 ¥ 的行待核；原件没写币种而按人民币入账只是推定，同一本方号码的另一份原件写明外币时，按[一笔还是两笔](#一笔还是两笔)计，见[自动导入](automatic-import.md#币种默认说明格与单位声明) |
| 混合币种、未标注币种或缺失来源金额的普通标量 `total` / `out_amt` / `in_amt` | 返回 `null`；改读 `amount_totals` / `out_totals` / `in_totals`；无该方向交易时为 `"0.00"` |
| 路径/环路 `total` | 各交易边合计，同一资金经多跳可能重复计入，不能当作本金或损失额 |
| 均额 | Decimal 除法后 HALF_EVEN 舍入到分，属于已舍入均额 |
| Z 分数、sigma、时间跨度、延迟、评分、显示百分比 | 允许近似或舍入，不能替代精确交易证据 |
| 容差 | 输入比例用 Decimal 做金额边界判断；输出比例是统计参数 |
| 图谱坐标、斥力、布局采样、图表像素 | 允许浮点/近似，不参与金额判断和汇总 |

`app/money.py` 拒绝把 float 冒充精确金额。旧 `/api/flows` 金额边界以字符串解析，包含等号；非有限值、需舍入的分以下金额、颠倒区间返回 422。`/api/analysis/run` 与 `/report` 金额阈值接受字符串或整数，不接受浮点金额。比例零值有效。

导入延续 HALF_UP 入库规则，例如 `0.005 → 0.01`；筛选不自动舍入。解析器 v3 完整解析科学计数，如 `1e3 → 1000.00`，不再删除未知字符拼接数字；乱码拒绝解析。既有原件和已入库记录不自动重放或重算。文件若在 Excel 保存前已丢失数字，程序不能恢复原值。

旧 API 金额从 number 升为 string 是有意的兼容变化，仓库内 G6、分析、导入预览、上下文、抽屉、导出已同步。外部消费者须改用字符串。本轮 v1 聚合金额允许 `null` 并新增 `funds` 范围；生成契约与 React 调用方同步。

案件、账户、图谱、综合分析的全部发现项、分析报告和画布图内路径使用同一套有效流水统计口径（`selected-transactions-v1`，见下文），笔数和金额各给一个按当前认定计的确定值，另列待认定组数，不显示范围。专门经济事件统计使用 `evidence-bounded-funds-v1`，在同一选择范围内将确认事件计一次，保留未决观察覆盖；它在分析结果中只作为 `funds` 证据字段随附，不作为显示金额。普通明细请求 events 粒度。同笔双边各 100 元计为 1 笔 / 100 元；原始两份金额和余额在来源明细中保留。通用参考号、同秒同额或 120 秒近似镜像均不能确认事件；但两侧账本同一笔（见下文“两侧账本同一笔”）在选择范围内计一次，这是折叠而非事件确认。条件事件统计给出保守上下界，无法确认的事件金额为 `null`，未知币种或金额的上界可为 `null`；不得显示为零或精确事件合计。原观察端点、金额、余额和追踪 ID 不因投影改写。专门事件统计调用方读取 `funds`；普通汇总和分析发现项读取对应笔数及分币种金额字段，范围与口径不同的结果不能直接比较。

画布导出的工作簿里，“资金统计”按币种列交易笔数、交易金额和所选原分录数，与画布各连线的合计同一口径（不是顶部的“账面往来”）：已确认事件、已认定或规则折计的同笔各计一次，其余逐条计。尚未认定的同笔组和同侧可能重复组按原始记录分别计，含该币种记录的组数写在“待认定组数”，不为 0 时该币种的交易笔数和交易金额还没有扣除可能重复的部分，已确认与待认定各列在旁；只有一侧记录在画布的组不计入，另见“统计口径”。登记了疑问而未定的原行每条也计一组（见下段）。来源记账的金额不进这张表。“分析修订”表的“已确认与待认定”取自同一结果。条件事件统计的上下界写在同表的“两侧互证范围”里，并注明它是另一种证据范围，不是已确认金额。

**已确认与待认定**（`app/confirmed_totals.py`，2026-12-29 裁定）。可能是同一笔的两条在认定以前各计一次，合计因此可能偏大。各处的合计都分成两部分，由同一个计算给出：`confirmed` 是无论怎样认定都成立的笔数和金额，`open` 是认定后可能去掉的部分，两者相加等于已计合计，一条也不去掉。

- 同侧两份记录待认定，又有对方账簿记录可能对应其中一份时，三条记录最终可能只剩一笔。先核对完整账簿上可能替换的同侧记录，再算所选范围的已确认和待认定部分。已经明确认定为两笔的不能再列为可能同笔。此计算不改认定结果，不新增可操作的认定组。
- 一对里总有一笔成立，留在已确认；只有可能去掉的那一笔待认定。几对共用一笔、或几组相互重叠的，按最少可能有几笔算，不重复扣；金额不同时先留小的，已确认只会偏低，不会偏高。
- 转入、转出和每个币种分别算。一对的两条分在两个币种或两个方向的，各自待认定。
- 一对里只有一条在所选范围内的，不影响这个范围的合计。账户页和画布的账户面板另写明有几笔可能与别的账户的同一笔（`questions_elsewhere`）。
- 照常计入而自己登记了问题的行：是否动账、币种的问题，处处待认定；方向、哪一方的问题，只在账户的合计里待认定。整张表或整本账只在一行上问一次方向的，随那一行一起改变方向的各行也这样待认定：导入时在这些行上记下所问的原行号（`direction_asked_by`），余额已证明方向的行不记，仍算已确认。
- 一张表把一笔写在两个本方号码下，另一份文件的冲正已带走其中一行，两行是不是同一笔还没认定的，留下的那一行处处待认定。
- 流水还在比对、或比对没有完成时，什么也不写成已确认（`state` 为 `pending` 或 `failed`）。路径查找的结果与文件写明“各份流水的比对没有完成，笔数和金额尚未确认”，全案分析的运行结果写同一句，播放条、全案分析页首、案件操作窗口（含删除说明）和案件包导入结果写“待重新核对”，画布助手不查账并说明原因，后台 2+1 不问也不写本案的同笔和追踪，比对完成后重新列题。

案件概览、案件列表、账户列表和账户页、流水列表、综合分析和报告、单个文件的资金统计简报、画布账户面板及时间回放、工作簿的“资金统计”和“待调取账号”都取这里的数；`tests/test_confirmed_totals.py` 对同一个案件逐处核对。账户列表按已确认的笔数和金额排序。流水列表里待认定的行带小黄点，全案分析“查看明细”里的在摘要前写“待认定”；可能是同一笔的两行都带标记，所以带标记的行可以多于待认定的笔数。环路、路径、快进快出里的一笔若与该项以外的另一笔可能是同一笔，写明有几笔（`undecided_payments`）。追踪范围已经包含的不确定不再另扣一次。

**登记了疑问的原行**（`source_ledger.open_questions`）：规则定不了收付方向、是否动账等，在导入记录里登记了问题（`amount_sign_question`）的行。它可能待核不计（`unresolved`）、照常计入（`imported`、`duplicate`），也可能不计入（`non_transaction`）。案件的待认定组数、工作簿的“待认定组数”、画布小黄点和导出说明都读这一个函数。照常计入的行按同一笔算组：折计为一笔的副本、两本账上的同一笔只算一组。待核和不计入的行没有认定成哪一笔，按原行各算一组，两份导出重叠时各算一组；只有同一张表把带流水号的同一行连同前后几行又打印一遍、已认出是重复打印的待核行，与首次打印的那一行合算一组，因为在首次打印的那一行回答，两行都定。流水号只是逐行编号的、不属同一本方账户的，仍各算一组。行上没有认定币种的归 `""`；只有这类行的币种在“资金统计”里也占一行，笔数和金额为 0。照常计入的行，对方账本有同一笔（两侧折计或已确认事件）且那条记录自己没有疑问的，方向和动账都已有据，不再算，也不亮点，对方那条在不在画布上都一样；两边都有疑问的互相作不了证，仍算一组；同一笔在本方有几条副本时，每条各看对方账本，不拿自己的副本作证；撤回对方账本后恢复。来源已撤回、行已退出有效统计的同样不算。行自己的余额已能证明的，导入时就不登记；另一份导出把同一行写成“成功”的，也不据此消除。它只说明哪些数字还可能变，不改任何笔数和金额；单个发现项的 `undecided_groups` 仍只数同笔组。

**收付方向由用户指定的单行**（`import_row_direction_answer`）：规则、整列含义和余额都定不了方向的原行不计入，按原行列出条数和金额，同一张表里认出是重复打印的只列首次打印的那一行（案件统计 `undecided_rows`、工作簿“收付待定”、画布节点的“收付待定”），不混进已计合计。用户在导入核对表或案件页指定收入或支出后，这一行按所选方向计入各处合计；可以改，也可以收回。只有原件自己定不了方向的行可以指定，另有一种例外：没有余额的账里按还款写法计入的“进”带负号的行，已计入也可以改判。整列的含义先读，单行的指定只改这一行。同一行的原件后来能定方向的，以原件为准，指定不再起作用。金额、账号、时间仍取原格，指定只给方向，记录里写明依据是用户指定。

**已计入仍在提问的行**：收付方向暂按本表写法计入、没有余额可证的行，与未计入的待定行一样列在“收付待定”，写明现按哪个方向计入、对方是谁、提问所据的原格，以及同表另有几行随它认定；画布上提问的行和随它认定的行都亮黄点，点开即可指定。一次指定只管同一张表、同一币种里依同一写法计入的行，表里有几种币种的，写明是哪一种；别的币种一行不动。未计入、问的是“是否计入”的行（结余行与结转行等）同列，答“计入”后照原格计入，答“不计入”后退出合计。两种回答都可以改，也可以收回。

**币种由用户指定的整份原件**（`app/assumed_currency.py`，字段 `currency`）：没写币种、已有一行证明是外币的原件，对其余没写币种的行合问一次（见[一笔还是两笔](#一笔还是两笔)）。用户在案件页“币种待定”为一份原件的一个本方号码答一次：案件里已有的一种外币，或“人民币（照现在计）”。答外币的，这些行按该币种计入各处合计，参加同侧和两侧账本的比较，来源记录注明“按你的答复计为”；答人民币的照旧计，不再问。原件自己写明的币种、已和写明币种的行记作一笔的行都不受答复影响。答复随这份原件的导入请求保存，重读、案件包都保留，可以改，也可以收回；`stats.currency_files` 给出待答和已答的组数，一份原件的一个本方号码算一组。

**金额单位和付收方向由用户对整张表指定**（`app/services/table_questions.py`，答复字段 `unit`、`orientation`）：原件让整张表的单位存疑的（同一工作簿另一张表写明单位而本表没写、上方写单位的一行带读不懂的说明、本表合计另写了单位），以及两端式表中付款方、收款方都写明而金额带负号、分不清谁付给谁的，在案件页“原表待定”合问一次，列出原因、所据原格和涉及的前几行。同一工作表或文件里同样表头、同样问题的几段表（如逐页重复表头）算一项。余额、合计或原件自己写明能证明的由规则决定，不问。

**读不出的币种由用户对整张表指定**（`app/table_currency_answer.py`，答复字段 `written_currency`、`booked_currency`）：币种格写法读不出的（如 02、XYZ）、账户性质或收付标志只写有外币的、表外一行写有外币而各行没写的、同一行写法互相矛盾或连着数量级的（人民币万元，答案同时指定单位），在同一工作表或文件里同样写法只问一次，与金额单位同处办理。答后各行按原件写明该币种同样读入，入账、余额、报表和画布一并跟随，可以改答和撤销，随案件包保留。另有“照原文另计”：币种仍按原文自成一种，不再询问。`booked_currency` 只用于同一行写有两个金额、写明的币种只属于“原币金额”而余额证明不了入账金额的表，按表头所在的一段表回答，也可选按原币金额计。币种不同的金额在答复前后都不相加。

**对方列是谁的号码由用户对整张表指定**（`app/table_party_answer.py`，答复字段 `party`、`party_number`）：表头只写“对方”一类、规则认不出是账号还是户名的列，答“对方账号”“对方户名”“两者都有”或“不是对方”，各行按表头本来就这样写明读入。几列都写对方号码而互不相同的，答以哪一列为准，其余各列当作空白。被电子表格截断的号码等没有读法可选的，只能答“照现在计”，同一文件合问一次，答后不再询问。这两类问题不改变金额、方向和是否计入，只改变对方是谁，同笔、追踪和画布随之重算；可以改答和撤销，随案件包保留。

- 单位存疑的行先按提问时写明的单位计入，各处合计把它们另列为“待认定”，不混进已确认的金额；付收方向存疑的行不计入，列在“收付待定”。
- 答一次管整张表：单位答复换算交易金额和余额，自己写了单位的金额格照原格；由合计引起的，只管该合计所加的账号和币种；“万元”一类是人民币的单位，写明外币的行不按它换算，登记为待定。付收方向答“按原列付款”或“与原列相反”，这些行照没有负号的原件计入，写着手续费、失败等其他疑点的行仍按各自疑点办。
- 答复随这份原件的导入请求保存，以新导入重读原件接替旧的，结果与原件本来就写明时相同；重启、重建、案件包和另一份原件的导入、撤回都不改变它，撤回这份原件时一并撤去。可以改，也可以收回；没有留存原件的不能答。`stats.table_questions` 给出待答和已答的项数。

账户列表 `/api/account-registry?with_activity=true` 为每行给出 `cnt`、`in_cnt`、`out_cnt`、`in_totals`、`out_totals`、`tmin`、`tmax`、`time_basis` 和 `banks`，与账户资料同一口径：每个账户只在自己的流水内折计，转给自己的一笔在收入、支出各计一次，在 `cnt` 计一次。因此各账户笔数相加不等于全案笔数。`banks` 列出流水中该账户一侧写明的开户行，可以有多个。列表可用 `sort=account|count|in_amount|out_amount` 与 `order` 排序；按金额排序每次只比一个币种，多币种案件须给 `currency`（`__none__` 为未标注），否则 422。金额未知或没有该方向、该币种交易的账户升降序都排最后，不当作零；按笔数排序时没有交易的账户就是 0 笔，照 0 参与比较。`tmin/tmax/time_basis` 的空值含义见 [v1 契约](api-contract.md#无损数据与分页)。

综合分析使用同一投影快照。概览的笔数、金额与案件统计同口径（`transaction_fields`），另给分币种的 `undecided_groups`。每个发现项也按当前认定计：环路和路径的 `total`、逐笔 `amount`，快进快出的 `out_total` 与 `diff`，离群账户的 `value` 都是确定值，`transactions` 给出该项所含流水的笔数和分币种金额（快进快出另有 `in_transactions`、`out_transactions`）。同笔尚未认定的先按原始记录分别计，`undecided_groups` 写明该项内有几组：一组中可能是同一笔的两条记录都在该项内才计，只有一条在内的不影响该项金额，不计。用户认定后按认定重算，不再计入。报告与页面显示同一数字，组数不为 0 时附“待认定 N 组”。画布图内路径的每一跳同样给出 `count`、`amount` 和 `undecided_groups`。所含流水有金额未知的，合计和单笔均额为 `null`，显示“金额待定”；深夜笔数、整额笔数和对手数只计金额已知的流水。`statistics_policy` 为 `selected-transactions-v1`；条件事件上下界只在 `funds` 中，`metric_basis` 说明该项是否全由确认事件构成，两者只作证据。`observation_amount` 保留原观察金额。评分不证明资金归属。图谱/画像完整读取期间持有数据库锁；工作簿各表先在同一锁内读取，释放后构建文件。分析算法与报告概览共享快照；各币种独立应用限额与基准，`by_currency` 保留分组结果。

待调取清单以本案仍保存的 `self_account` 本方流水为账簿证据，不以自动或手工主账号角色代替。删除本方批次后，若没有其他本方流水，该账号重新进入清单；主账号角色保留。本人流水疑似在导出上限处截断、或银行反馈写明查询超限的账号仍列入清单，备注写明原因，已计入的行不变。Excel 两张表中的字符串均按字面文本保存，包含以 `=` 开头的账号、户名和摘要，金额与 ID 继续保留精确字符串。候选是当前画布上可定位的账户：有效交易的两端，以及只在来源记账行里出现的账户（含来源记账对手），再扣掉本案确有本方流水的账户。只见于来源记账的账户单列一行，注明“仅见来源记账，资金效果待核”，写明出自哪个本方账号的账簿及其来源角色，保留来源标注方向和带符号原值；该行没有有效交易也就没有币种，笔数填 0、金额单元格留空（与工作簿其他缺值一致），不进有效交易合计；同一账户另有有效交易时，它的每个币种行都注明“另见来源记账”。所选流水对同一账户报有不同户名时，连线、时间窗投影和待调取清单的户名写“多个来源户名”并列出各户名（`source_names`／`target_names`），合计不归到其中一人，单笔仍显示各自原名。

archive-v4与普通文本CSV共享已验证冲正证明时，仅按同案件、成员字节摘要和物理行直接关联，并验证实际资金摘要及本方身份；不同ZIP路径不经CSV传递归并。冲突及其见证依赖链不能提供共享，一个流水的全部真实来源关联分别有有效排除证明才排除。原始流水、来源处置和历史回执保持，金额查询与分析缺口采用同一有效证明关系；不把负数一律解释为退款或冲正，不以绝对值入账代替证明。旧v3同路径的解析与取消政策保持，历史重复事实不自动删除；但v3、table-v5等旧版本对同一物理行给出另一资金解释、且与本案已登记原行可比时，该行按来源范围核对保留待核而不新增第二笔，以它为见证的冲正配对不成立并计入分析缺口（见[自动导入](automatic-import.md#入库统计和恢复)）。

**冲正行重印与再次收付**（`return-interval-v1`）。仅在同一表区、账卡、子账户和币种内判断。时间精度不足以区分多份相同收付及冲正记录时，先核对明确的收付方向、对方、流水号、原交易引用和现有配对，再用前一笔的交易后余额和后一笔的交易前余额核对。区间内只有两种完全相同的原行模式，冲正回到起始余额，且区间净额恰好为一笔原收付时，须有至少两份原收付记录才可保留一笔。净额为零时不因重印增加收付。保留各行、原有可核对的配对和说明，不推断重印次数等于实际付款次数，也不认定哪一份相同原行就是重付。边界余额、引用或账卡归属不全，或有未定位、失败、冲突或跨区间的记录时，不据此改写原有认定。同一文件内出现新表头不能证明账本已结束。另一表区的扣款可能解释同一区间的余额变化时，不额外认定重付。完整重复表区须核对前后记录和收付原行；相同收付对应的后续余额相互矛盾时，保留可能重付的一笔并标为待核，不算入已确认额。保留原有的负号、冲正对象和失败状态提示。旧预览的结果如有变化，须重新预览。升级重读支持按原版本返回。

有明确操作关联的冲正证明仅在仍有有效来源操作时授予排除权限。撤回唯一证明来源后，仍有其他来源支持的正向原记录重新按当前证据计入；保留的 cancelled 历史日志不继续排除它。旧库无可核对操作关联的来源保留原有兼容规则，不从文件名猜补支持。

**同一笔在短表和长表里各列一次。** 短表只列付款，长表重列这笔并明确冲正时，核对每份有效来源的完整收付两端、账簿、原报时刻、币种、金额、余额及完整编号。能证明是已配对的同一行，短表那笔也不计。只换了对方的同号同额付款仍计入。长表另列冲正后的再次付款，余额也证实钱再付了一次时，只计这笔新付款。原交易有几笔都能对应同一条冲正，或几份完整导出给同一行配了不同的原交易或冲正时，各笔仍按原数列出，涉及的记录列入待认定。另一账簿的原行同一时刻写明相同的跨账簿事件参考号、机构、渠道和业务域时，仍按原有事件条件核对。两侧确认为同一笔的，付款计一次，冲正另列待核。撤回证明原件后仍有独立来源支持的流水，按剩余依据重新计入。

**冲正和手续费。** 有明确记账后余额时，付款和冲正之间的每一笔都要核对。只写小时的明细用完整小时核对，不能把存储的零点当成明细发生时间。若手续费 0.03 后余额为 89.96，再冲回 10.01，余额应为 99.97。写成 100.00 就不能用余额证明冲正配对。三行均应保留，合计 20.05，分别展示已确认和待核部分。

既有路径控制已接入 `/run` 和报告。未实现的拆分参数明确不可用，不用空结果冒充分析完成。

XLSX 金额、流水 ID 以文本单元格保存。Excel 只保留 15 位有效数字，不应为方便求和把大金额改回普通数值单元格。[Microsoft 说明](https://support.microsoft.com/en-us/excel/keeping-leading-zeros-and-large-numbers)。HTML 报告保留两位分位和币种，并内嵌安全转义的 `script#funds-trace-report-data` JSON（`funds-report.v1`），支持机器回读。图谱 HTML 快照保留精确源数据与标签。PNG/PDF 属视觉输出，不能作为机器回读账本。

导入成员的当前视图HTML简报采用独立的 `script#funds-report-data`／`import-member-funds-report.v1`，保留精确字符串、币种空组、成员范围、两表页码和修订，不冒充上述全案报告格式或全部来源明细。数据与安全转义约束相同，具体字段和核验边界见[文件资金报告](import-lifecycle.md#文件资金报告)。

回归涵盖相邻大金额分位、0.01/0.10/0.20、负余额、非法阈值、容差边界、币种/案件隔离、并发删改、缺失时间及 XLSX/案件包/图谱 HTML/报告 JSON 回读。入口为 `.venv/bin/python scripts/test.py`；React 构建、测试与版本化契约检查仍按根 AGENTS.md 执行。

## 有效流水与条件事件统计

画布上每个数字的位置、字段和查询见[画布金额口径](canvas-money.md)。

常规案件、列表、账户、当前画布及边详情采用 `selected-transactions-v1`：对本案选择范围中的有效流水按 `(case_id,id)` 唯一化，具有本案完整有效证明的同笔事件在选择范围内计一次，两侧账本同一笔也计一次，其余流水分别保留，再由数据库 Decimal 按原币种求和。确认双边 100 元显示“1笔·¥100.00”，两笔独立同额交易显示“2笔·¥200.00”。确认事件在列表、Excel「追踪流水」与时间窗中由所选成员里原行内容稳定标识（成员摘要与字节数、物理行、成员路径）最小者代表，不按流水 ID，没有导入原行的记录才退回流水 ID（99d0198 复查第 7 项后续 A）；两侧账本同一笔由保留行代表（见下文）。旧库升级重算后，事件或同一笔的代表行可能换到另一侧，列表与导出中的流水号、摘要、展示账号等明细字段随之改变；总笔数、总金额不变；同侧认定为一笔的付款，计资连线会改到保留记录所在的关系。同一账本内的相同金额或接近时间不提供合并权限。

**原件秒精度**　紧凑时间只在完整的交易时间原格与已登记时刻逐位相符时参与秒级核证。交易日期、仅含时分的值、其他列的编号和单独的记账时刻均不能据此缩小交易时段。无明确偏移的午夜继续按日保留竞争。余额衔接、方向、身份和完整竞争核对仍须通过。

**本人账户内划转**（`app/own_transfers.py`，分析修订 v38）。同一账号内活期与定期、理财互转，原件常把本方账号或本方卡号写进对方栏。这样的一行只是该账户账本上的一笔过账，有效流水只按账本方向在一侧计一次：转出计支出，转入计收入，另一端留空，不列为对手，不连外部对手，追踪中作为留存去向；划出与划回各计各的，不互相抵销。同一账户下只有一本账时，自己付自己只计一次；同一账户名下的两张卡各有账本、各有自己的余额时，一出一进是两条过账，各按账面计（合计等于两本余额之和），都标本人账户内划转，不连线，不算对外收付。两份文件各有一行、已认定为同一笔的，只要其中有一行能定方向，这一笔就按该方向计，与由哪一行代表无关；各行所定方向相反时按收付未定处理。认定撤销后各行恢复自己的读法。两端是否同一账户按认定后的账户判（卡号别名、号码写法、同账认定），同一行的对方栏写着本行账号或卡号的也算：导入记录写明“对手账号栏写的是本方账号或卡号”的都认，其余逐格比对（案件包不带逐格身份，改比本行卡号），空白、占位写法、遮蔽和科学计数的号码不算同一号码。对方栏写着账户资料表登记在本账号名下另一张卡的也算（行里写着该卡的户名，且与各份账户资料表给该卡的唯一户名相同，本方写了户名的（含写在付款、收款户名列的）也须相同；该卡号为写全的 8 位以上数字（遮蔽、尾号、科学计数的不算），只登记给这一家银行的这一个账户，行里付款、收款开户行与登记的不相抵触，没有别的来源或别的流水把该卡记给他人，用户或规则没有把它认定为别的账户，资料表给本账号的户名也只有这一个，也没有以该卡为本方的流水；任一条不满足就保留原读法。这些条件只核对本行和该卡，用于账号认定尚未并到一起的卡，认定已并到同一账号的按认定后的账户判）；认定变化、标记或取消主账号、撤回或恢复来源、恢复案件包时，派生表 `own_transfers` 随之重算。改变账号认定的新规则须在写入后调用 `own_transfers.refresh`。

方向依次取本方账号所在的一端、导入时认定的方向、原件的收付标志、同一原件的余额，不看摘要和备注。按自身规则读取的银行反馈表（如 31、37 列表）会把两端都保留为本方账号，导入把这一行当时认定的方向（含按符号、余额链认定的）记入导入记录的 `own_account_direction`，计入时照用，不事后重推。用余额须同时满足：该账户是本表每一行的一端；全表时刻只朝一个方向排列，且逐步递增，同一时刻的几行（或同一天只写日期的行）没有先后，不用，本行与前后行时刻都须不同；本行余额与前一行正好差本行金额，并且从本行往前不断开的一段里已有一笔方向已知的收付对得上，才证明起点余额是该账户的；表内没有一笔已知收付与余额反向（欠款账）；原件中未计入的行在原位断开衔接。缺一项即不定。都定不了的不计收入也不计支出，保留在本账户名下，画布节点单列“本人账户内划转·收付未定”并亮点，点开写明原因，导出另注条数。它另登记了疑问（如是否动账）时，点开和导出也不写“已照常计入”。它本身不进待认定组数，组数只数同笔组和登记了疑问的原行。

对方栏写本方号码、对方户名却是别人的，仍按该户名显示。户名是不是本人的，看本案流水的本方户名、主账号登记的户名和账户资料表的开户名称（先取开户行相符的一条；都没写明时，同号各条户名一致才用），不看对方栏写过什么；银行自己的列（交易类型、渠道）写明的现金、费用、利息仍归各自小计。两者金额口径相同，只是不标“本人账户内划转”。原件各格（`raw_*`）和已登记的流水不改，旧数据不必重读。`effective_flows.own_transfer` 记 `out`、`in` 或 `unknown`。

**同账本同刻重复行**（`same-ledger-repeat-v3`，I7）。同一来源文件同一本方账本同一记账时刻内容逐项相同的 k 行，原件时间精度能区分本组及前后两组，且余额（进组余额＋各笔增减对出组余额）只够一笔且解唯一时，导入层把多出的 k−1 行记为保留行流水的重复（`duplicate`，详情 `same_ledger_repeat` 载进组余额、出组余额与保留行行号），不进有效流水；金额按一笔计，原行可回查。同笔追踪只数有效流水，无需另判。口径见[导入生命周期](import-lifecycle.md)。

**同时列明付款方和收款方的指令。** 本方卡号可以补空，但不能单凭补出的本方账号和相同的支付编号认定两行是同一笔。开户行与发卡行分别核对，状态须看各自表头。同一笔已挂接的每一行都要核对，导入判重和统计折计遵守同一限制。两行均已接纳，每行 13.51 元，收款卡号不同又无独立依据证明是重印，按两笔共 27.02 元计。这一计数只说明原始记账，不能据此断定两次对外结算。只有普通补充备注不同的副本，依据充分时仍只计一次，保留两个原行位置。

**互为副本的一组行恰有一份计入**（`posting-identity-v14`，2026-12-24 协调者裁定）。判定为同一笔的几行只计一份，任何情况下不得全部扣着；不能证明是同一笔的照常计入，再列入同侧待核，不得静默不计。

- 是不是同一笔，看两行都写了的格。一边空白、占位或当时没有认出的列不算不同，两边都写了且不同才算不同。流水号或交易后余额不同就是两笔。同一本方账号、同一流水号、同一时刻、同向、同额、同余额的就是同一笔，卡号、网点、交易类型、对方、摘要写得不同都不拦。两份文件各写的时刻不同时，银行逐笔编的同一流水号加同一余额、相差不到一天的，也是同一笔；只有其中一项相同的，两笔都计并待核（见下方英文判定表之后的 “Two files, two clocks”）。只差前导零的流水号不算不同，也不能单独作证。摘要、备注多由往来人员自填，不同不作为“不是同一笔”的依据，有流水号或余额能证明同一笔的，摘要不同也只计一笔。两行都没有流水号和余额、又都写了摘要而写得不同的，计两笔并待核：不是摘要证明了两笔，而是缺号、缺余额，又不是逐格相同，证明不了是同一笔。名称、开户行在流水号或余额相同时也是如此。
- 账号是账本的身份。同一账号下多张卡、多个户名各列一遍的，是同一本账，只计一份。户名取案件登记的，没有登记的注明不一致。
- 原件可能在任何位置把同一行再列一遍。同一账本内时刻、金额和交易后余额都相同、金额不为 0 的两行，按时间排出余额，只计一份能与前后余额接上、按列出的次数计接不上的，多出的行是重复。同一秒内另有反向金额、或银行在同一秒各行都印期末余额，使两种读法都接得上的，逐行计入。只有日期或只写到分的，前后余额都须接上，当天（当分）还不得有反向等额。余额恒定不动的账，余额不作依据。
- 换页时，重复表头下面开头的几行与紧挨表头上面末尾的几行按同样次序逐格相同的（序号、页码列除外），是上一页的末尾重印一次（2026-12-29 协调者裁定，`posting-identity-v22`，`import_reprints.page_heads`）。这几行的交易后余额逐行接得上、合计又不为 0 的，只计一次，不看时间写到哪一级：再付一次，余额会再动一次；重印的行记为重复并写明是第几行。合计为 0 的，付款、退回又付款而说不清重印了几行的（只重印末行、后面另有退回和付款，余额也接得上），余额没写、恒定不动或接不上的，中间有没认出的行的，两边都计，列入待认定的部分；每一页只问一次，写明行数，一次答案用于这一页重印的几行，也可一次撤回。用户先前已认定其中某一行是另一笔的，更新后照用户的认定两边都计，那一行写明余额显示账户只变动过一次，并列入更新结果“原有认定需重新确认”的笔数。不是紧挨表头上面的末尾几行，不按此认。
- 钱在动而余额不动的，那一栏不是交易后余额（2026-12-30 协调者裁定，`posting-identity-v29`，`import_reprints.still_flows`、`posting_prints.balances`）。同一份文件里，一个账号同一币种写出的余额全都相同，其中相邻两行又是两笔金额不为 0 的不同交易的（全写 0.00、全写同一个数都是），与另一份文件比时，这一栏当作空白：两边余额不同不算两笔，照其余各格判断是一笔、两笔还是待核。两笔之间隔着没写余额的行的、整份只有一行的、退回后余额真的回到原数的，不算不动，余额照旧作依据。两边余额本来就相同的，照原规则。
- 同一份文件内本来就重复出现的行按出现次数一一对应，另一份文件多出的次数另计。
- 同一张表把几行写在同一户名的两个本方号码下的，时刻（到秒）、方向、金额、交易后余额、流水号五项全同，也不单凭这五项算一笔（2026-12-29 协调者裁定，取代 2026-12-24 的裁定）：银行一次批量给同一人的两个新账户各付同样的钱，两行就是这样，余额都等于这笔金额。照常计入并列入同侧待核。只有两个号码另有依据认作一本账的（账户表或表内写明是同一账户的卡号和账号，或整段流水按[一笔还是两笔](#一笔还是两笔)的标准认作一本），两边都写的行才只计一次。五项里有空缺、时刻不到秒、户名没写的，同样照常计入并待核。户名不同的不并，写着两个不同对方的是两笔，不问。用户已经答过的照答案。流水号按本表写的看：本表的行已并入另一份文件登记的那一笔、而那一份写的是别的流水号的，仍按本表自己的号认定，几份文件谁先导入结果相同。
- 整张表逐格相同的只算一张，按解码后的内容认。只是部分行相同的两张工作表逐行比：有流水号或余额可证的折，两样都没有的，至少 20 个不同的秒逐行相同才按重复列出计一次。
- 一份只写余额、一份只写流水号的两行各计一笔并待认定；另有一行两样都写了，与其中一行是同一笔的，即认定三者为同一笔。

**Decision table: when two rows of one own account are one payment** (`posting-identity-v18`, rulings of 2026-12-24 to 2026-12-26). It compares rows of one own account, written instant, direction, amount and currency. A blank, a placeholder, a transaction number of zeros and an unread column state nothing. So does a balance that is zero in every row or never moves, whether the rows that show it are in this upload or already registered. One question is one pair pending on the same side.

| What the rows write | Payments | Question |
| --- | --- | --- |
| 1. Two different transaction numbers, two different balances, two different holders, or two different counterparties without a number in common | two | none, but these are asked: two transaction numbers of two files where the balance after both is one, not zero; two such numbers where a balance is missing and one file writes one of them beside a different payment too, unless they name two counterparties; two holders of one account; two counterparties of two files that write one second, or one moving balance, or a day alone where the two files agree in nine of ten rows of the days both cover; not where either file lists both, a balance or a number of one kind differs, or the amount came back between the two in the order both files list them (`same-side-pending-v36`, 2026-12-29) |
| 2. One transaction number and one balance after the payment | one, whatever else differs. Two where another issued number of one kind differs between two files, or where the balances of a table show that the account paid twice | none for one; two are asked |
| 3. One transaction number, a balance missing | one, where the second is written or the ends agree, no issued number differs, and the table does not list the return under that number | the others |
| 4. One balance, a number missing | one, where the balance is not zero, the counterparties agree, and the account cannot have come back to that balance: the second is written, or the day (the minute) the row writes holds less moved the other way than the amount. In one file, two rows that differ (another card, a blank type) need the second written and one counterparty that both write, or another number of their own that is one, such as the log number | the others |
| 5. Every cell of two rows of one table alike, the balance written | one, unless the balances show that the account moved twice. A row that writes only the day or the minute needs the balances on both sides of it, and one to the second the balance right before it where the table shows that its bank prints the closing balance of a second beside each row | the others |
| 6. Every cell of two rows of one table alike, the balance blank | two | yes |
| 7. No number in either row of two files, no balance or one that proves nothing, and nothing that both write differs | as many as the fuller file lists | none |
| 8. As 7, but on two sheets of one workbook | one, where the two sheets share at least 20 different seconds | the others |
| 9. As 7, but both rows write a summary and the summaries differ | two | yes |
| 10. One row states a number or a balance, and the other states neither | two | yes |

**Two files, two clocks** (`app/near_times.py`, `same-side-pending-v29`, rulings of 2026-12-29). One export may write when a payment was sent and another when it was booked, or one of them the minute as `:00`, or thousandths of a second. Rows of two files of one own account, direction, amount and currency at two different times are compared where neither has its twin in the other file. They meet one to one, those that write most alike first. A row that says 冲正 and nothing else of it, or 冲账 with a minus and the payment's own number, is not compared with the payment it takes back, even where it repeats number and balance. Nor is a row of either wording whose balance is the one that stood before the payment: that balance proves the taking back, and the reversal rules pair the two. Any other wording (冲正后重发, 冲正业务手续费, 冲账 alone) stays asked, and so does a pair where a second earlier row may be the payment.

| What the two rows write | Payments | Question |
| --- | --- | --- |
| One second, which one of them writes with a fraction | as rows of one second (table above); what is not alike or proved counts twice | where not one |
| One issued transaction number and one balance, less than a day apart, also past midnight | one, whatever else differs. Two where as much came back between them | none for one; two are asked |
| One issued number and no two balances to compare, or one balance and no two numbers, less than a day apart | two | yes |
| One issued number and two balances, or one balance and two numbers | two | yes |
| Two numbers that are both the bank's own, or two balances without an issued number in common | two | none |
| One clock on two days that follow each other, exactly 24 hours apart (ruling of 2027-01-02), with one long number that each file writes once, one balance and one counterparty, where each file covers both days | one; `app/posting_days.py` chooses the day. Two where as much came back between them | none for one; two are asked |
| Three or more files of one book, under one own number or several, that date one payment on days that follow each other: each day is compared with the next, whatever the order of import | one where every step is proved as above, shown on the earliest day the balances close with; a print whose step is not proved counts | the day, as with two files; every print that is not proved |
| The same, where one of these is not written or not proved, or the clock is 00:00:00 or 23:59:59 | two | yes, where number or balance is the same |
| The same clock and amount 24 hours apart, no other counterparty, no number and no balance in common, where each file covers both days and lists it once | two | yes |
| One clock exactly 24 hours apart with two balances, two long or issued numbers or two counterparties, or both days in one file | two | none |
| One clock, but only one of the files writes an offset (`10:00:20` beside `10:00:20+08:00`, `02:00:20Z`, or `10:00:20Z` put on local time) | one where the bank's number or the balance proves it, else two | none for one; two are asked |
| Neither a number nor a balance that tells, at most 15 minutes apart, both within the time the other file covers, the counterparties may be one | two | yes |

- A time without an offset gains no zone: it stays stored and shown as written. China's time of the other row, and the clock that row writes, only find the rows that are compared (`near_times._one_clock`, ruling of 2027-01-02). The very moment goes before the written clock.
- A counter's number, a batch's and one that its file writes on several rows are no issued number. They prove nothing here, neither one payment nor two, not even beside one balance: then the balance alone asks. Two numbers that differ prove two payments only where the bank issued both (`_BankNumbers`, ruling of 2026-12-29), also between rows of which one writes the day or the minute alone.
- That two files agree on every other payment keeps no pair quiet: each of them should list both payments, so a lone one in each, minutes apart, is most likely one.
- A row has its twin in the other file where that file writes a row at the very moment whose number, balance and counterparty do not tell the two apart. One row is the twin of one: of two payments of a second beside one, the second is compared further.
- Of more rows than can be weighed in every order (`ORDERED`), each meets the first that it may be. None is dropped. A group of more than 64 rows is one question.
- Several equal payments within minutes in one file are payments of their own and are never compared with each other. Two of one minute that both files print stay two.
- Cost: 15 minutes and one day are choices. Without number and balance, a payment printed more than 15 minutes apart counts twice without a question; so does one that a file prints which starts or ends more than 15 minutes away. A payment made again within 15 minutes, each print in one file only, is asked about. A row that writes the day alone, or midnight, is compared here with rows of the day before and after; with those of its own day by the rule on half-written times below.
- An existing case gets the rule by comparing again; no file is read again.

- Rows 2 to 4 are proof, the others are not. What is not proved is counted. A summary, a branch or a bank name proves neither one payment nor two.
- One balance is proof because one ledger cannot leave it after two payments of an amount above zero unless as much came in between (ruling of 2026-12-26). That is why the rows must bear one complete own account number, and why the balances around them, a running balance of its own on each card, or as much moved the other way within the second refute it. It replaces the ruling of 2026-12-25 under which two cards of one file also needed a number. Two rows of one file that name no counterparty, such as the yearly fee of each card booked in one second, may be two payments beside one closing balance: both count, and are asked. A placeholder, zeros or a masked number name no counterparty. Beside a balance alone, or a balance and a log or voucher number, two different written counterparties are two payments. A transaction number and a balance that are both one within one account number stay one payment, whatever counterparty each row writes (row 1). A bank may print the closing balance of a second beside each of its rows: the proof needs the balance right before in the same file, and that balance has to lead to it with one payment. Where the file holds none, where a movement without a balance, or a row that could not be imported, may lie between, or where as much came back within the second or at a time of that day that is not written, both count and are asked, whatever the order of the files. Limit: a file that leaves out movements of its own period (an export of one direction only) can still lead from one balance to the next by chance. A transaction number does not outweigh balances that count both rows.
- One complete own account number is one account, whatever holder a row writes beside it. Under two cards and two holder names of one file only one transaction number and one balance prove one payment; short of that both count, and are asked. The source rows keep the name each writes (ruling of 2026-12-26). Books that share only a card, or a short or masked account number, and name two holders are never joined (`two_holders`), in one file or in two: every row counts, and where number or balance agree it is asked. Another spelling of one holder (masked, shorter) is no second holder.
- A row that writes the day alone beside a row that writes a time of that day, or the minute alone beside one that writes a second of that minute, in one file or two, may print the same payment: one account, side and amount, and one transaction number, one balance that is not zero, or neither on one of them and one counterparty. Both count, and are asked (`_half_timed`, ruling of 2026-12-26).
- No question is raised about rows alike in one second where the balances before and after that second count every one of them, and would not if any were a repeat, and where the balances printed in that second fit: they lead through every row, or each is the closing one (`all_paid`). Where nothing but the two equal rows moved in the second, the question stays.
- A row is left out as a repeat only where the balances close with every row in its place, whatever its status (ruling of 2026-12-26): a payment paired with its reversal keeps its place among them (`left_out`), and the rows of one second have to lead from the balance before through each of them (`leads`). Where they do not close, or a mark is read the wrong way round, every row counts, and is asked.
- An account whose table lists every one of its rows equally often, every cell alike and no balance blank, counts once where its rows taken once run in one chain of balances from its opening to another closing balance (`listed_whole`, ruling of 2026-12-27). It cannot have moved twice as listed, since it would have to open there twice, so the order of the clocks is not asked. It is not told of an account that ends where it opened, of rows that write fewer than ten different seconds (payments sent, returned in a row that could not be read, and sent again on one day look the same), or where one row is listed another number of times: those stay as the rows above say.
- A row that writes 冲正 is no second print of a row alike without the word (ruling of 2026-12-26): a bank may repeat flag, number, balance and second of the payment on it, so between two tables the two are a payment and its reversal, and neither counts where that pair stands as it would in one table (a running balance that denies it leaves both counted and asked). Another payment of the amount that moved the same way within seven days before, to a party that may be the same, counts and is asked about: it may be what came back. Where one moved the other way, the row without the word is a print of the 冲正 itself, which takes that one back; that a bank copied its payment there as well cannot be told (known limit).
- A payment the table marks 已冲正 and a 冲正 that names a number no row of the case bears are a pair where each fits nothing else marked so and the balances do not deny it.
- A 冲正 that names a long number no row of the case can bear says nothing of which payment came back, so the balances must prove it: they return to what stood before the payment. Where other payments stand between the two they return to none. Then one payment is taken back where the account states no issued number on any row (`serials`: a number of more than six digits on rows of three days or more is none), the payment is the only one of the amount within seven days, still free, that the party of the 冲正 fits, no row nobody can read may be another, and the balances run without a gap from the payment through every row to the 冲正 (`sole`, 2026-12-28). A payment to a party plainly another is no rival on the same or the next day; further back it keeps the question. Where the account states issued numbers, a second payment fits, or a balance is missing or does not run between them, both rows count and the 冲正 is asked.
- A bank may print the rows of one second in any order. Every order in which their balances run on from the row before the second is weighed, however many rows the second has (up to `COURSE_ROWS`). Where the payment stands ahead of its 冲正 in all of them, the two are a pair wherever the page puts them, and what the rows beside them on the page would say is no evidence; where the 冲正 stands ahead in all, they are none. Where a row of the next moment runs on from a balance of the second, only an order that ends on that balance counts; where there are orders but none ends there, the money stayed out, and no payment of that second leaves the count with a 冲正 of it (`stayed`). A row that writes the day alone may be that next row too, and a row printed again is no movement. Known limit: where the true next row is missing from the file and the one after it runs on from a balance inside the second by chance, a true pair counts and is asked. A 冲正 whose balance only repeats that of the row above it on the page belongs to a payment missing from the table, unless the balances of the second before and of its own prove that it moved money (`unmoved`, `moving`). Where the balances allow no order, or orders of both kinds, the page decides as before, and a 冲正 above its payment counts and is asked (`leads`, `follows`, rulings of 2026-12-27).
- A row of such a pair that its table prints again (every cell alike) leaves the count with the pair. Neither print moved money of its own, and no 冲正 takes back another print of itself. This also holds where the rows write no number and no balance and their table lists a run of them twice. The registered 32-column layout follows the same rule.
- A row written as a reversal (not 冲账) also takes back a payment to a counterparty that is plainly written otherwise where the balance returns exactly to what stood before that payment, every row between the two belongs to a pair that cancels out between them, and no other payment of the amount in the seven days before may be the one (`returned_past`, `between`, rulings of 2026-12-27). An earlier one is not where its printed balance says that the money did not come back past it and the balances run from it to the payment without a gap (`unbroken`). A pair between whose own reversal comes later, a fee given back after its payment, is set aside in the comparison where that pair is told without this one and the balances run without a gap from the payment to that later reversal (`restored`). It takes none where a payment of the amount at any earlier time, still free, goes to the party the reversal names or bears its issued number, or where a row of the case nobody can read may be that payment (`_tell_elsewhere`). Nor where the page prints a row without a readable time between the two, or the reversal bears the number of another row that counts, of the days from the payment to the reversal where the number is a short one (`spoken_against`). Nor where the rows about the two show that the money stayed out (`went_on`), or the files state the reversal to be one event with a row of another account: then it is a payment of its own. Short of all this both count, and the reversal is asked. Where the two parties are plainly two, one file only names the payment and asks: the whole case settles the pair once every file is read (`case_reversals`), so that a payment to the named party in another file goes first, whatever the order of the imports. After equal payments the balance returns past the last whichever came back: it settles the total, not the party. Where an earlier one to another party still counts and the reversal names neither party, that earlier one bears the question which payment came back (`equal`). Known limit: in one moment without clock times that holds an equal payment, a reversal whose own payment is missing may take that payment where only the full order of all rows of the moment would show that its money stayed out. Known limit: where a reversal names a third party and takes back a payment that names nobody, an equal payment to another named party is not asked about, though it may be the one; the total is right. Known limit: where the payment that really came back is missing from every file, the one the balance returns past leaves the count. Where the two bear one issued number on one day and what they write of the party may be one (an account of the bank's own books, say), the number is the proof although the reversal copies the payment's flag, unless the balances around them show that both moved (`twice`). Each row keeps the party it writes.
- Of several equal payments a 冲正 takes back the nearest that fits, so one payment leaves the count and the totals stand. One of its own second is nearer than one before it, though the page prints it below, unless the balances put it after. Which payment came back is asked, on the nearest of the others at another time within the seven days before, which counts (`EQUAL_BESIDE`, rulings of 2026-12-27). Nothing is asked where a printed number names the payment, where the counterparty the 冲正 names sets the other apart, or where both payments stand in one moment, unless the balance alone chose between two parties. Nor where the 冲正 brings the balance back to exactly what it was before the payment taken and either names its party or both payments went to one party. That last case rests on the order of the book and its balance, not on a printed number. A payment that names no counterparty has no line on the canvas: its question stands in the detail of the row and in the note of an export. Known limit: a file that holds one of the payments and its 冲正 settles that pair alone, so an equal payment of those seven days that only another file prints counts without the question. The totals are the same.
- One account, time, amount and transaction number that two files mark in opposite directions is one payment in the direction that the running balance of one of them proves, where the other writes no balance or the same one and proves nothing (`_marked_otherwise`). Without that proof each file's row counts, and is asked. A file that lists both ways holds a payment and its return, and so do files whose balances, none of them zero, all follow one another by that amount.
- Two payments the user answered as two stay two. A later file whose rows would prove them one joins nothing: both count and the pair is asked again, until it is answered with that file known (`_told_two`, ruling of 2026-12-26).
- One transaction number does not make two rows of one file under two cards of one account one payment while their balance is blank: both count, and are asked (ruling of 2026-12-26).
- Two files that print one payment under two log numbers are asked, unless one of the file's own prints of it writes the same one.
- A shared card or holder never makes two account numbers one ledger, however many seconds, amounts, balances and serial numbers the two books share (ruling of 2026-12-26: one account may pass on within the second what it received).
- Without a number and a balance, two rows of one table that differ by a text at most both count, and are asked. They are not asked where each is matched with a row of its own in a book whose balances, one after the other by the amount or with every other row of that second in its place, prove each of its rows a payment (`_proved_apart`, ruling of 2026-12-26). An answer never counts fewer payments than such balances prove: "same" is refused with that reason, and one given before the book came waits and applies again once the book is withdrawn.
- A voucher number booked for want of a transaction number tells nothing beside a transaction number: a moving balance that is one proves one payment, and without a balance both rows count and are asked. A table that writes 0.00 in every row states no balance: beside a real one the transaction number tells, as beside a blank balance.
- What one table lists under two own numbers is one posting only where the two are proved to be one book (ruling of 2026-12-29), and by a transaction number the bank issued: one of fewer than eight digits, a counter, or the date or time of its row proves nothing there, and both rows count, and are asked (`account_identity.issued_numbers`, 2026-12-26).
- A number whose own heading calls it an order or voucher number (订单号, 凭证号, 交易订单号, 记账凭证号) names an order or a voucher, which may hold several payments: it never makes two rows one. A balance that proves one payment or two decides; without it both count and one question is asked (`states_own_number`, ruling of 2026-12-29).
- Where two files overlap, or two members of one archive, and rows of one second and amount without a balance differ in a column nobody has read, that column proves nothing either way where it agrees on any other row the two files share: both count and one question is asked. It never holds up a proof that stands without it (a balance on both, the bank's own number). A column that differs on all of them is a counter of the export and says nothing; so does one whose numbers rise by exactly one from row to row through both tables and give one number to two different payments (`line_counter`) (`_OtherColumns`, ruling of 2026-12-29).
- Two different real numbers of one kind are never joined by a balance (ruling of 2026-12-25): both rows count, and are asked. A voucher number beside a transaction number is of another kind and contradicts nothing. A number column that only counts the rows of its table, from 1 on and in the order of the rows, holds row numbers, whatever it is headed: it proves nothing between two tables. A cell without a digit, whatever word fills the column, or of zeros alone is no number: it joins no rows and tells none apart.
- A payment is what all the rows joined to it state together. A row that differs from any of them is not joined to it, though the row that came first left that cell blank, wrote less of a summary or masked the name.
- A further issued number that only one of the two rows writes does not tell them apart.
- Rows are matched one to one within each file. A row of the very facts of a registered payment is that payment before anything else is compared.
- The table is the same for separate files in any order, a folder, a ZIP and the sheets of a workbook, with one exception, row 8. A file imported later may show that a balance proves nothing, because it never moves or the money came back within the day or the minute written: a row joined by that balance alone then counts on its own again, and is asked. Files are exports of a ledger, while the sheets of one workbook usually divide it, so without a number or a balance a match of a few rows is not taken for a copy.

**两侧账本同一笔**（版本见 `mirror_pairs.POLICY`）。流水号原值保留。判断它能否作证时与本侧同笔用同一个判断：格里没有数字（不论整列填的是什么词）或只有零，都等于没写流水号。依赖余额闭合时，核对覆盖原账号、出具机构、币种和期间的余额声明。明确为可用余额等非账面余额，或者同币种相关账簿有时刻不明的有效记录时，不能仅凭该链折计。撤回相应来源后随案重算。

v28 把两侧本地流水号相同视为候选线索。仅凭两份节选同号、同额、时刻相近，不能排除来自不同过账（时刻完全相同、双方互相写明且号码唯一的，见 v44）。短窗内有共同作用域的独立参考、同表卡号与独立原证或已核实的银行过账时，按相应证据办理。需要用余额证明的，按双方原始时间精度查前后余额和窗口竞争。先枚举可行对应，若存在能整组交换收款方的其他配法，则保留待核。摘要不排除竞争，也不增加证明（v34）。日期精度不能把两天当成同一天。用户已认定的同侧副本只有在账簿、金额、余额、时刻及精度均一致时才可在闭合核算中计一次。

v44 起，流水号能直接证明同一笔（`app/mirror_same_number.py`，规则码 `serial`）。一条付款、一条收款分在两本账，同额同币种、原件时刻相同，两行都写明对方的完整账号，流水号相同，且这个号码全案已入账的只有这两条记录写着的，直接折计。未入账的行写着同一号码，这里不查，那一行另列待核。先并同侧重复行，同一笔的两份导出算一条。余额不是条件：账本第一行没有前余额、信用卡账按欠款记余额、没有余额，都照折；旁边有别的同额行，或两侧条数不等，也照折这一对，其余行仍按原规则判。下列情形号码不足以作证，仍按原规则办理：

- 号码在本案还有第三条记录写着，不论金额和方向。
- 两本账另有相同的号码，写着它的两行却既不是同额一出一进，也不在写到秒的同一时刻，说明两边各编各的序号。只写到日期、分钟的，以及秒数为零的时刻，不算同一时刻。
- 任一本账在这两户之间，不论哪个方向，有一个号码写在几笔不同的付款上：那是批次号，这两户之间的号码都不作证。v31 起“整列弱号”的判断照旧用于别的规则，这里不用：手续费与别的付款同号，会让整列变弱，却不说明这一笔的号码靠不住。
- 号码是占位值、有遮蔽、被截成科学计数，或只是记录自己的日期、时刻（年月日、日月年、月日年各种次序，两位年，从月、日或时写起，月日时不补零，年内第几天，12 小时制，格林尼治时间，前后补零，自 1970 年起的秒数、毫秒数，都算；原件只写到分钟而号码多写了秒的也算。时刻后面还接着别的数字的，算号码）；任一行只写日期。
- 任一行只写到分钟，而同一分钟里两户之间还有同额的别的行；或一本账到这一对为止、另一本账又从这一对开始：同一批共用一号的两笔可能各缺一半。写到秒的不设这两项限制。
- 余额明确相反（缺行的认法同下文 `both_ledgers_broken`，窗口内同额或金额读不出的未入账行也算缺行；余额断口处有金额不同的未入账记录时，这里仍算缺行）：两本账都缺行；v49 起，一本账缺行，而另一本的余额不能证明完整，也算，任一行只写到分钟的，另一本完整也不直接折。这只是不凭流水号折，仍交其他规则判，120 秒规则可能照折；同号两侧各自另有一笔对不上的过账（`reciprocal_balance_gaps`）；或收款行的余额恰好等于付款账付出前的余额，那是记在收款人名下的退回（付款账已由余额证明记的是欠款的，付出前的余额是付后余额减去金额；标着信用卡、余额却证明不了是欠款的，仍按存款算，认不出这种退回）；付款后余额为零的除外，全额转入空账户也是这样，照折（只限存款账；记欠款的付款账没有这项豁免，会多待核）。
- 冲正、已确认冲突、参考号互相矛盾，或用户已判为两笔的。

残余风险：两本账各自编号，恰好在同一时刻给两笔不同的款编了同一个号，又没有别的同号行可供识别；或同一批共用一号的两笔，两本账恰好各缺一笔，两本账的余额都看不出缺行（没有余额，或缺的几笔恰好抵平），这两户之间又没有别的批次可供识别（一个号码同时付给几个收款人的，与手续费同号分不开，不据此识别）。这两种会少计一笔。

v55 起，有一行或两行没写对方账号时，流水号也能直接证明同一笔（`app/mirror_blank_end.py`，规则码仍为 `serial`）。一条付款、一条收款分在两本账，同额同币种，原件时刻到秒完全相同，流水号相同且至少六位、含数字，这个号码全案已入账的只有这两条记录写着的，直接折计。两行户主不必相同。写了的内容不得与另一本账矛盾：写了账号的须是另一本账的账号；只写了户名的须是另一本账已知的户主（写支付机构、银行名称的也算写了别人），那本账的户主无从得知时，写了对方完整账号的以账号为准，没写的不折；写了对方开户银行，而另一本账的开户银行（该行所写，或账户资料所载）确是另一家时不折；写的是遮蔽号或认不出的号码时不折。有一行把本账户自己的号码写作对方的（可能是账户内部划转，旁边写着别人户名的也算），不作另一本账的对端，不折；它写的流水号仍计入该号码的条数。原件写了对方号码、导入时未予核准而留空的，不是“没写”，也不折。同一笔有几份来源时，每一份写的对方都要核对，没写流水号的、导入时并入同一条记录的都算；任一份写明冲正的不折。任一本账把一个号码写在几笔同方向、对方为空或就是另一本账的不同流水上，那是批次号，也不折。上文 v44 所列不足以作证的情形照样适用，并且更严：任一本账缺行就不折，不论另一本是否完整。不符合的仍按下文进待核。没写的一端按另一本账的账号读，只在这一条记录上生效，依据随记录保存，原文不变。以后又有记录写着这个号码时，折计撤回，重新待核。残余风险：两行都没写对方任何内容，而付款其实付给案外人、收款其实来自另一案外人，两笔恰好同号、同额、同一秒，本案保存的字段没有任何内容能把它与一笔区分开，会少计一笔。固定银行格式里的对手证件号、商户名称、对手余额没有保存，规则读不到。

v49 起，一本账没写对方账号的行也进待核，不再静默算两笔（只写日期的空白行另按 v64 的同日条款提示）。遮蔽号也按没写对待，看得见的尾号与对方账号不符的仍会登记。另一本账有一行写明了它的账号，或写的卡号正印在它自己的流水上，同额同币种、方向相反、时间口径相同、相差不超过两分钟的，两行登记为一个待核组，画布在写明双方的那条连线上打小黄点，没写对方的那一行画在它自己账户的“无对手方”小计行上，也打小黄点（写了户名的，点打在它与该户名的连线上），规则不折。空白的一行写了对方户名的，须是那本账自己的户名；两行流水号相同的不看户名。写明它的账本不止一本时，几行合成一组，不建议怎么配。对应的那一行已由规则或用户另配的，不登记。v53 起，两行都没写对方账号的，同额同币种、一付一收、两分钟内、分在两本账时照样登记，提示里写明流水号相同、不同、只有部分记录有，还是都没有；两行各有流水号而不同的不登记，除非两行都写了对方的户名（各家银行各编各的号）。只写日期或恰记零点的不登记。流水号格里没有数字的（整表同一个词）、短的行序号都算没有流水号；v54 起，任何两侧同笔规则都不拿没有数字或只有零的流水号格、跨账簿事件参考号格作依据，既不凭它折，也不凭它拦（独立清算对应表或对应说明逐笔写明两侧局部流水的，局部流水按其声明办理；跨账簿事件参考号仍须有数字）。写了别的账号（如银行清算户）的行，两行流水号相同、且在各自账里同一收付方向上只出现一次的，也这样登记；反复出现的是代码，不作依据。此时没有写明双方的连线，判定之前不画猜测的线，小黄点打在两个账户各自的小计行上；同一小计行有几个待核组时只有一个点，逐组打开；时间范围内只剩其中一行时不打点；流水号相同、或时刻金额相合，只说明可能是同一笔，规则不折。用户答“同一笔”后按一笔计，金额留在写明双方的那条连线上；答“两笔”后各自计入。用户可再点一次原来的答案撤回：该对回到未答的样子，更早的答案不恢复，此后也不由模型认定（同一笔款有几份打印件的，答在哪一份上都算；案件包只带仍有效的认定，不带撤回，恢复后的案件里该对按未答过办理）。规则仍按原条件折计。只看同额与时刻，碰巧同额的也会登记，所以只提示、不认定。一行写的卡号可能是几个本方账号的（资料登记归甲、乙的行也印着这张卡；或因户名等反证没有归户，登记的账号、同户名的账号都可能是），有对应反向行的只有一个，就与它待核；不止一个，几行合成一组待核，不改挂到其中一个，相隔超过十天的不并入。没写对方的行也算对应行，登记的账号自己的、同卡另一账号的都算。

v30 起模型认定的“同一笔”只把它所认定那一条记录的卡号读作该账号（逐行读法），不登记全案卡号别名：同卡其他记录的生效账号、画布节点和同笔规则分组都不因模型认定而变；用户认定照旧（F34）。凡说只读一条记录的，不论用户还是模型认定，都包括同一笔记账的其他份：同一本账重复交付、已按同侧去重计一笔（`same_side_folds`）、写着同一个对方号码的，一并读作该账号，留下哪一份都算这笔已认定，不再问第二次；付给这个号码的其他款项不受影响。份数每次重算，来源撤回即不再读。模型认定读出的，在哪一份上都不作号码规则的依据。

v96 起，两本账之间没有折计、也没有别的问题问到的往来，逐笔等用户认定，不再不声不响地各计一笔（`app/mirror_couples.py`）。两边照常各计，一笔也不折，金额、时刻和户名对得再多也一样：经同一批人另外两个账户在同一秒转手的钱，两本账写得一模一样。

- 两本账算有往来，满足一项即可：一本账的某行写明另一本账的账号，或属于它的卡号；两本账各写一个本案查不到主人的号码（或一边写号码、另一边什么对方都没写），两分钟内至少 3 天、3 种金额对得上，其中一边写这个号码的行至少八成对得上，且号码没有同时对上第三本账；写着查不到主人的号码的两行，户名是对方那本账的，或银行流水号相同；一分钟内互为唯一可能的有两对以上。
- 有往来的两本账，凡一付一收、同额同币种、相隔不超过十分钟（没有时刻的按同一天）的都问。两侧条数不同的合成一问。行里明写着别人的账号的不问；写着别人户名的也不问，除非另一行写明的就是这本账。两行写着同一个第三方账号的，是各自与那一方的往来，也不问。
- 两行都没写到对方那本账（账号、卡号、已证明的号码、户名都没写，流水号也不相同）的，还要看相隔多久：两行都写着查不到主人的号码，只问同一秒的；一行写这样的号码、一行什么都没写，问到 10 秒；两行什么都没写，问到 2 分钟。再远的与碰巧同额一样多，不逐笔问，列入下面的清单。上一条里八成对得上的那两个号码之间的往来不受此限。
- 没有往来的两本账，只有一对而相隔不超过 3 秒（只有一行写着号码的，10 秒）的，也问，仍受上一条限制。只有金额和时刻为据的问题评分居中，不建议答案。
- 一行写明付给某本账、而同额的一笔在后来又回到付款方自己账上（对方没写，或写的是那本账）的，不再凭写明的账号直接折计：那本账上的同额入账可能是别人付的。两边各计，问用户。
- 已知限制：两本账没有任何一处相连（账号、卡号、户名、流水号都没有写到对方），之间又只有一对，而相隔 4 秒到一分钟或没有时刻的，以及超出上面时距的，仍各计一笔、不问，列入下面的清单。只要有一处相连，单独一对也问。真实大案中这样的对多数只是金额和时刻碰巧相同。
- 两本账之间同类的问题合成一张卡片回答（v100，`app/mirror_couple_card.py`）。同类是指：同两本账、同币种，各是一付一收，都没写到对方那本账，相隔同属 3 秒以内或同属两分钟以内，写没写号码相同，也没有参考号、次序或余额上的疑点。卡片列出每一笔的时刻、金额和两边原行，理由写在标题里；用户可以先去掉其中几笔再答。回答逐对存放，以后补一份原件或撤回一批，只影响涉及的那几对，也可以单独撤回一对。回答前一笔也不折。
- 因时距不问的，不得不声不响（v100，`app/mirror_possible.py`，表 `mirror_chances`）：全案分析页有一行“可能为同一笔、未核对 N 对”，点开按两本账分列，每对给出两边原行，用户可以选几对认定为同一笔或两笔。不打黄点，不改变合计；随每次重算重新列出，已认定的、已在别的问题里的不再列。

v31 起号码证明加方向（顾问 12-16 裁定，只收紧）：收款不早于付款记账。两侧都写到秒时，收款最多可早于付款 30 秒（`mirror_pairs.AHEAD`）；任一侧只写到分钟或日期时，两侧按较粗单位比较，收款所在的分钟或日期不得早于付款所在的，不另给容差，零点前后宁可不折。时间口径不同的两条不比先后。`mirror_pairs.posting_order` 给出三种结果：确定满足、不矛盾、确定违反；只有确定违反才挡证明。“收款最多早 30 秒”不是真件上的普遍规律（大案里有成体系时钟差、收款早于付款数十秒的真同笔），只用在两处：号码证明的把关；闭合侧证明里的排除（受四个条件约束，且这两本账之间已成立的对若显示收款明显早于付款，就自动停用）。“两分钟内同额唯一”等其余规则不看先后。120 秒窗口里号码选中的一对确定违反时整组不折，原因码 `number_ahead`（单独计数）；三日规则仍按自然日判，确定违反的一对不算同号证明。用户认定不受影响。跨账簿事件参考号仍按时刻完全相同才确认，不在此列。同版起号码复用检测（`mirror_pairs.reused_numbers`）：同一本方账户同一方向（付或收）在本案任何时段把同一流水号写在两笔不同的过账上（时刻、金额、对方或余额有别；同一过账的多份导出各项已知事实一致，不算），这个号码在本案就不算流水号，写它的各条记录一律按无号行读：不能证明同一笔（窗口与三日规则都不认），也不能据以排除别的配法或指向另一条记录；其余证据（同序、同日孤对、两侧余额闭合、已核实的银行过账、第三方账本等）照常办理。窗口因别的原因等待且含复用号记录时，另记原因码 `number_reused`，单独计数，与窗口内“号码不唯一”的 `number_shared`、`number_outside_window` 分开。原来按来源区段判定的整列弱号（`serial_column_reused`）不变。

v33 起，同一时刻（或时段互相交叠）的记录超过 6 笔时，不再一律按未闭合处理，改由按余额重建的整本账（`app/ledger_sequences.py`）回答这一段是否闭合，它答不出的，或账本超过 20 万行的，仍按未闭合。6 笔以内照旧逐个次序试。闭合与否不取决于选哪种走法，但某笔之前或之后还有没有别的收支取决于先后，走法不一致时不下结论。重建答“闭合”只排除单独一条非零记录缺漏，几条金额互相抵消的缺漏在余额上看不出来，因此凡要断言“期间没有其他收支”，还须另查导入时留待核实的原行。

v32 起近邻落单保护（顾问 12-16 裁定，只收紧）：120 秒规则仅凭时刻或两侧本地流水号相同折出的一对，若同一对付收账号（生效账号）、同金额同币种、在任一方本方账本上、在 120 秒这一步尚未被折计（这一步按同日规则折掉的也算已折）、也不是冲正标记或同侧重复折掉的记录，与这一对任一条相距 10 分钟以内（只写日期的按当天，时间口径不可比的一律算在内），这一对不折、等待，原因码 `lone_nearby`（单独计数，归类同条数不等）。落单记录本身不因此等待：后续规则（三日规则、闭合侧证明等）照旧可凭自己的证据折掉它；没有规则能折的，与这一对落在同一待判组里交 2+1 或用户（顾问 12-17 裁定）。打回的一对自己也成了落单，会再检查相邻已折的对，直到不再变化。有共同作用域的独立参考号、卡号证明或已核实银行过账的对不受影响；用户认定不动；三日规则与闭合侧证明不在此列。判定先后（顾问 12-16 认可）：保护在 120 秒规则这一步判，落单只按到这一步为止的折计算；之后才由三日规则或闭合侧证明折掉的记录在这一步仍算落单，所以保护只会比按最终结果判更保守。真件大案上有一组时钟差大于两分钟的账号对因此由错配一位改为待判。

v69 起，只凭同一天折出的一对（规则码 `same_day`，任一行只写日期）另须近旁没有落单：前后 10 个自然日内，两本账里都没有另一行可能是它的付款或收款而还没有折。同一对付收账号的同额记录、没写对方的，以及写着本案没有其账本的号码的（可能是中间人，不论旁边写着谁的户名），都算；只有写明另一本案内账本的不算。有落单的，这一对等待，原因码 `lone_nearby`，后续规则也不再自动折；放开的一对又成为别的对的落单，如此反复，直到不再变化。转账隔几天才到账时，第二笔的付款与第一笔的收款会写着同一天，只凭日期会错配。有同域参考号的一对不受此限。10 天以上才到账的，看不出来。

经中间人的往来是 0.2.1 的已知限度。同额的另一行写着本案没有其账本的号码时，两分钟、双方互写等规则可能把付款配给另一笔的收款：显示的对方可能换了，流向追踪也可能从另一行接下去，笔数和合计不变。两本账都只写中间人的（一本写“甲付丙”，一本写“丙付乙”），原件写的就是两笔往来，按两笔计，不另提问。

v34 起摘要、备注不参与规则折计（2026-12-24 用户裁定：往来人员自行填写，只作线索）。两侧写了不同的编号、订单号、付款指令或对侧流水号，摘要写着另一条记录的流水号，或整格与另一条记录相同，都不挡折计，也不作凭据。声明的流水号列与同域参考号的矛盾照旧挡住，两家银行各编各的流水号不同不算矛盾。原有的证明条件不变。待核组仍可列出两侧摘要单号不同，供查看。冲正标记仍以原件写明的字样为准，模型认定仍可因摘要里的反证而不写回，两者不在此列。残余风险：同一笔在两本账上的记账时差超过两分钟时，一笔的付款可能与另一笔的收款恰在两分钟内。余额只核这一对前后约两分钟，近邻只查十分钟，更远的缺行或落单看不到，会把分属两笔的两行折成一笔。缺行时会少计且无提示，都不缺行时会错配，其余两条待核。过去摘要写了不同订单号时能挡住其中一部分。

v39 起双方互写规则（规则码 `mutual`，`app/mirror_mutual.py`）：两本账各自写明对方账号的一付一收，不要求两侧余额整段闭合，满足以下全部条件时折计为一笔。

- 同额同币种，时间口径相同，都写到分钟或秒，相隔不超过两分钟，收款不确定早于付款（见 v31）。
- 前后 15 天内，这两个账户之间同额同币种的付款与收款笔数相等，按先后一一都在两分钟内，而且换任何一种配法都会超出两分钟。
- 同一窗口内，两本账都没有别的同额同向记录可能是对方：对方为空、遮蔽、占位，或号码不同而户名是对方的，都算可能。
- 同一窗口内，反向的同额记录在两本账里也一一对应。
- 至少一本账的余额能证明没有缺行：付款方账本看这一对之前 3 天零两分钟，收款方账本看之后 3 天零两分钟，窗口外都还有流水。两笔不同的款要被看成一笔，付款方账本须缺这笔收款自己的付款（不晚于收款），收款方账本须缺这笔付款自己的收款（不早于付款），所以有一本完整就够。余额缺失、断开、同刻多行排不出次序的，不算完整。本账有未能入账的记录落在窗口内的，不算完整，其中没写本方账号、或所写账号在本案没有账本的，视为可能属于同一来源成员里的任一本账。另一本账写着、本账却没有的往来，一直查到用来接余额的前后两条流水。只写日期或只到分钟的行可能排在当天或当分钟的任何位置，接余额时连同时段与它重叠的行整段一起看，两端再各取一段；整段之外没有流水的，不算完整。两端那一段是同刻几行、合计又恰好为零的（例如同一秒一进一出同额），接哪一头的余额都说得通，就继续往外取，直到定得下来；取到账本尽头仍定不下来，不算完整。收付方向或金额是凭余额推出来的行（账户内划转没写方向的在内）不能反过来证明余额完整，核对范围里有这样的行，这本账就不算完整。残余风险：原件写着“处理中”“待确认”一类状态的行，余额对得上时按已入账计。这笔其实没成、又恰好与本账缺的那一行同额时，会把缺口补上，两笔会折成一笔。导入现在没有记下“凭余额认定入账”，核不出来。
- 两户之间接连几对同额同币种的收付，其中一对的付款可能是另一对收款自己的付款（收款不早于付款两分钟以上、不晚于 3 天零两分钟）时，连成一片，已由用户或其他规则认定的对也算在内。整片须由同一本账对其中每一对都证明没有缺行，否则整片等待。一本账缺头、另一本缺尾时，每笔付款旁边恰好是别笔的收款，前几对只有一本完整，后几对只有另一本完整，各自看都像没有缺行。
- 两本账都没有被余额证明缺行（判法同下文 `both_ledgers_broken`，这里有一本缺行就不折）。
- 没有下文 `counter_records` 所列的往来。
- v49 起，一行所写的对方户名确是另一个人的，不折、待核；两行流水号或同域参考号相同，或两本账都由余额证明完整的，照折。户主以该账号自己账本所写的户名为准，账本从没写过的，看写这一行的账本以外各本账怎么写它；都没写过的，才看写这一行的账本自己的其他行（不含正在待判的各对；别的账本则都算）。“不详”“-”一类占位户名等于没写。同一本账反复写的不能替自己作证。同一笔的另一份副本（含不写本方账号的付收款明细表）算原来那本账的，不另算一本。别的账本写法不一时，只要有一本也这样写，就不算另一个人。括号里的附注不算户名。流水号只是时刻、或本案还有第三行也写着的，不作凭据。漏字、错一两个字（错的不超过较短一方的一半）、遮蔽、中外文两种写法，以及银行、清算、支付机构一类名称，都不算另一个人。残余风险：只差一两个字的两个人（王明与王伟，或只差两字的两家公司）分不出是写错还是另一人，仍会折；账户自己的账本从没写过户名时，另外两本账都写了同一个错户名，会互相作证而照折；不写本方账号的明细表没有认成副本的（例如流水号写得不同），按另一处说法算，也可能使这条反证不生效；作依据的户名里有银行、支付机构一类名称的，这条反证不生效。
- v49 起，收款行的余额恰好等于付款账付出前的余额的（认法同上文流水号直接折），可能是记在收款人名下的退回，须两本账都由余额证明完整才折。这一条只限互写规则，120 秒规则不看。
- 已由用户或其他规则另配、用户认定为两笔、带冲正标记、参考号或声明的流水号矛盾的，不折。用户在一本账内认定为一笔、却写着两个对方的付款，也不折。同一窗口内一侧超过 32 条的，不判。
- v54 起，户名不符不再单独挡住经常往来的两本账：账户凭完整号码认定，不凭所写户名；户名不同是要多找证据的理由。同时满足以下各项的照折：每一对两边都写全对方号码，没有遮蔽或截短；每一对都是唯一可能的一对，并通过以上其余各项，付款账本前后 10 分钟内没有把同一金额付给别的号码，收款账本也没有从别的号码收到同一金额，不论那一行写什么户名；没通过任何一项的不计数；这样的对（户名相同的不算在内）至少在三个日期、至少有三种金额，下限固定，不按案件调整；两本账的余额都没有相反的证明。只有一两对的仍待核。规则码 `mutual_name`，两个户名都照原样显示，依据里写明户名不同，用户可以改答为两笔。这一条只把付款折计为一笔，不合并户主，也不合并账号。残余风险：一本账被错放在别人的号码下，付款账本又没有余额、也没有写出真正那一笔付款时，案内资料看不出来。
- v54 起，一本账以几个号码各导出一份、已按同一批流水各计一笔，但没有依据说这些号码是同一账户的（见账号归户的“各按一笔计”），上面各项都把这几个号码当作一本账来看：付给其中任一号码的，都算可能的对方，第三本账、早前退回和户主姓名同样按全部号码核对。余额只在对方所写号码自己的那一份里证明，那一份须有这一笔。同一笔在各份里的时刻、余额或流水号不同的，不折，任一份带冲正标记或参考号矛盾的，也不折。号码本身不因此合并。
- v63 起，收款比付款晚记两分钟以上的，另按本条看（规则码 `mutual_later`）：两本账都写全对方号码，没有遮蔽或截短；同日先付后收，相隔不超过 6 小时，两行都写到分钟或秒；前后各 3 天内，两本账都没有别的同额记录可能是对方，不论方向，对方为空、遮蔽或号码不同而户名是对方的都算可能；只写日期的行按整天看；两本账在这 3 天之外都还有流水。另外，不论对方写的是谁，只要还没有认定归属的同额记录里有更合适的一半，也都待核：付款账本在收款前 6 小时到收款后两分钟之间另有同额付款；收款账本在付款前两分钟到付款后 6 小时之间另有同额收款；付款账本在付款之后、收款后两分钟之前收回同额；或这两行之一的流水号另有同向一行也写着，不论何时。两本账须有一本由余额证明在付款前 3 天到收款（或付款到收款后 3 天）之间不缺行，这一对自己的两行视为已在对方账本里；两本都证明不了的待核。有一本缺行、收款恰好回到付款前余额、有下文 `counter_records` 所列往来、流水号或参考号矛盾的，都不折。一行所写的对方户名确是另一个人的也不折，两行流水号相同也不例外；户名为空、占位或遮蔽而相符的不算。只看各本账，不看摘要。残余风险：两笔转账各缺一半，而证明完整的那一本恰好还缺一行或几行、合起来正好抵消，余额因此照样接得上时，案内资料看不出来，会折成一笔；银行晚记超过 6 小时的另一笔也不在查找范围内。依据照样显示，用户可以改答为两笔。

v39 起 120 秒规则另加三道反证，仅凭时刻或两侧本地流水号相同折出的一对，遇到任一种都不折、等待。

- 本案另有同币种同额的往来与这一对对不上（原因码 `counter_records`，`app/mirror_doubts.py`），有以下任一种：
  - 前后 10 分钟内，第三本账写着与两户之一的收付，那一户自己的账本在两分钟内没有对应的一行。与这一对某一行时刻、余额、收付方向相同，流水号也相同（都没写时，对方账号相同）的，是同一本账以另一个号码又给了一遍，不算。第三本账只写日期的，看不到。
  - 前后 3 天内，两本账所记这两户之间的收付，笔数或先后不一致。恰在窗口边上被切开的一收一付，算在一起。
  - 此前 31 天内，收款方曾付给付款方，而只有一本账记着，这笔收款可能是那笔旧款退回。
  - 付款当时退回又重付，或收款当时退出又收到，两行里只要有一行写着完整账号、户名明确是第三人，就不算，但两行写同一个对方的仍算。
  - 前后 10 分钟内，付款方还付给收款方名下另一个号码，或收款方还收自付款方名下另一个号码。那个号码的账本也在本案、两分钟内恰有一行与它对应的，不算。
  - 付款方账本最早的一行就在这一对之前 10 分钟内，收款方账本最晚的一行又在这一对之后 10 分钟内，两边都看不到对方可能缺的那一行。
- 两本账都在上述窗口内缺行（原因码 `both_ledgers_broken`）。一本账缺行有两种认法。一是余额证明：余额至少有一处与发生额相符，又不论中间按什么次序，都不能从最早一刻之前的余额接到最晚一刻之后的余额，所以书写时刻与记账先后不一致不算缺行。没有余额、同刻行有逐格相同或过多的，在该处断开、两边各自判断。断口处有金额不同的未入账记录的，不算证明（同流水号规则除外，见上；币种认不出而已计入的行也不抵消证明）。认得币种的各行自己就接得上、只有币种认不出的行才露出缺口的，看不出来。二是窗口内有未能入账的记录，金额与这一对相同或读不出，它可能正是缺的那一行。没写本方账号的未入账记录，按同一来源成员里的任一本账计，但金额也读不出的，说明不了是哪本账缺行，不计。没有余额、余额从不随发生额变动、有未写时刻的记录的账本，不作证明，照旧折计。
- 3 天内既有一条落单的付款可以是这笔收款的，又有一条落单的收款可以是这笔付款的（原因码 `lone_nearby`）。
- 一条落单的收款、它与一条落单的付款之间已配成的各对，整串错开一位读时，每笔相隔同样长的时间（相差不超过十分钟，每笔不超过 3 天），不论收付谁先谁后（v67，原因码同上）：这一串各对都等待，一对也算一串。一本账的时钟整体偏快或偏慢时，两笔同额转账会这样错位：后一笔的收款正好写着前一笔的付款时刻。

余额在 120 秒规则里只作反证。规则原有的余额整段闭合检查，不看没写本方账号的未入账记录，这类记录只在上面判缺行时计入。被 120 秒规则放开的一对，仍可由双方互写规则凭自己的条件折计。

v50 起卡号对应规则（规则码 `card`，`app/mirror_cards.py`）：一本账写对方的卡号，另一本账是那张卡的账号，两行原先落在两条关系上，两边各计一笔。上面各条规则都没有折、用户也没有认定的记录，才按本条看，所以已折的不会减少。满足以下全部条件时折计为一笔，不要求余额闭合。

- 同额同币种，一付一收，时间口径相同，都写到分钟或秒，相隔不超过两分钟，收款不确定早于付款（见 v31）。
- 卡号写全，并且案内有依据属于对方账本的账号：对方账本这一行自己印着这张卡，或该账本别的行印过，或账户资料表登记在该账号名下。资料表把卡登记给几个账号时，只有其中一个账号的账本有这笔，就是那一笔。
- 两分钟内，这笔付款和这笔收款互为唯一。对方为空、遮蔽或来历不明的同额记录，也算可能的对方。
- 没有相反的依据：资料表没有把这张卡只登记给别的账号（v70 起有一种例外：只登记给一个账号，那个账号在案内没有账本，这张卡又只有对方账本印过、对方这一行（同一笔在一份表里印了几行的，任一行）自己就印着，没有别的账本在“卡号”“查询卡号”下列出它；资料表写了户名的，不得与对方账本的户主明显是两人；对方账本的户主没有资料写明的，只是缺资料、不算相反的依据（v73），这时写卡号的那一行若也写了户名，须与资料表的户名相符，资料表没写户名的照样待判；本案别的行在这本账的账号或只有它印过的卡旁边写了户名的、资料表把它印过的别的卡登记给了别人的，就算户主已知，也须个个与资料表的户名相符，拼音或外文户名对不上中文户名，不算相符），对方账本这一行没有印着另一张卡，写出的户名不明显是两人。两端都只凭一卡多户认定、又各有别的持有账号在案内没有账本或账本没有覆盖那个时刻的，也不折。
- 同额成串、整串错开一笔也说得通的，须有一本账的余额对整串证明没有缺行（同 v42）。
- 附近没有落单的同类记录（同 `lone_nearby`），没有 `counter_records` 所列的往来，两本账都没有被余额证明缺行，没有冲正标记，参考号和声明的流水号不矛盾，用户没有判开。
- v86 的第三本账规则：另一本账同时印有本方账号和同一张卡时，仅凭账户表或另一行的卡号，无法认定收款归属。这两行仍分别计入并提示核对。收款原行（含其任一已核实副本）本身印有此卡，或两行有足以证明同笔的银行流水号且同额、同秒时，才可排除这项疑问。流水号须完整、不见于第三行，且不是时间、行序或批次号（见 v44）。各条使用 `counter_records` 的规则同时适用。两本账若恰好各缺一条不同交易，且收款行印有卡号，仅凭本项仍无法区分。
- 如果只有账户表将卡号归到某账号，用户已把该笔和这个账号的收款判为两笔，便不再用该表限定本笔。保留同日或两分钟内其他符合条件的候选，可按原件认定同笔。撤销认定后恢复原有候选和计数。
- v88 同时保留上述卡号规则与下文的收款副本规则。两个旧试验版本用了相同的 v87 标记，覆盖范围却不同。因此只复用原件及仍有依据的人工认定，重算配对、待核范围和金额下限。

折下的一对，只把这一条记录的卡号读作对方账号（`mirror_card_ends`，只供 effective_flows 一系读取）。卡号不改归户，同卡的其他记录照原样。读法随同笔重建重算，任一来源撤回即消失，案件包不携带。

两分钟内可能是同一笔、却不满足上述条件的，或互相写到对方、收款晚于付款两分钟以上但不超过一天的，不得默默两边都计：登记为待判组，各计一笔、打小黄点（`mirror_card_doubts`）。彼此唯一的一对给出建议配对，用户答“同一笔”即把这一条记录的卡号读作该账号，对侧写的是案内无人认领的号码时一并读作这一方账号。资料表同时把卡绑定给别的账号时也可以这样答，因为依据是这个号码，不只是户名。答案只读这两条记录，资料后来增减不使它失效，某一端写的号码在案内另有自己的账本时除外；答“两笔”后，两条各自仍有别的可能对方的，继续待判。可能对应几条的，只能逐对认定。

几本账写同一个号码、案内没有依据说它属于谁时，`app/number_proof.py` 只回答一个问题：案内资料是否证明，写这个号码的哪几笔付款（或收款）与某一本账的哪几笔各是同一笔。证明本身不折、不写入，也不证明号码属于该账号。须同时满足：

- 对应的一行在这一本账，同额同币种，一付一收，相隔不超过两分钟，写到秒或分钟，并写回付款账本。两本账里都没有第二行可能是它，对方为空、来历不明或写本账自己号码的也算；也没有第三本账写明付款账本的一行可能是它。只写日期的按整天、只写到分钟的按整分钟、时区不同的按可能的范围计。
- 只有这一本账有这样的对应。另一本账只要有一笔对得上，就不成立。
- 唯一对应的付款至少在三天，至少有三种金额，至少来自两本写这个号码的账。下限固定，不按案件调整。
- 没有相反的依据：户名不明显是两人（多一个字的也算），参考号和声明的流水号不矛盾，两本账都没有被余额证明缺行，没有冲正标记，用户没有判开其中任何一笔或它的副本，案内没有一行把这个号码与别的账号写在一起。只有用户的认定或规则的证明能消除一条反证；模型把其中一行认定给了别的流水，反证照旧。写这个号码的任何一行已认定与另一本账的一行是同一笔的，不论由谁认定，都表明号码属于那本账，也是反证。写这个号码的一行，与另一本账的一行流水号、时刻、金额都相同、一付一收，用户没有判开的，同样表明号码属于那本账；对应的一行与别的付款这样相同的，不作这一笔的对应。

只差第三项时，对方账本原件里的一列可以补足：那张表只有该账本的行，至少有两个不同的对方；这个号码单独写满每一行，表头说的是卡号或账号；没有任何一列把它写成对方、旧号或别类编号，该账本也没有与它往来，案内也没有一行把它写在明显是另一人的户名下。此时前后十分钟内也不得有第二行可能是它。表头是否确实指本方号码，程序不判断，由“2+1”或用户判断。写入前用 `confirm` 在同一事务内重查原件、周边流水、余额和流水号，只写它返回的那几笔。

同一答案写下的几笔依据相同，即当时这个号码与该账本的全部对应。用户把其中任何一对判开（不论模型是否写过它），或撤回其中一对的认定，或把写下的一笔改配给第三笔，这个答案写下的几笔就都不再适用，重新待答；用户改回同一笔则恢复。撤回过认定的对，这个号码不再问模型。记录不删除。

后台已核实的几个答案一次写入、一次重算（`mirror_pairs.decide_pairs`），少计的记录与逐个写入相同，每个答案各凭自己的证明成立。每个答案在写入前于同一事务内重核，各留记录，可单独撤回；不再成立的留待，不影响其余。提交之前有用户的写入在等待，后台就整批退回，不写入任何一笔，稍后再写；多次退回之后，在没有人写入时开始的一次不再退回。

号码对应规则（规则码 `number`，v61）按这份证明折计：上面各条都没有折、用户也没有认定的记录，才按本条看；以上各项全部满足时，只把有唯一对应的那几笔各折计为一笔。它不查原件，也不用原件里的一列补足数量。因为不经询问就折计，前后十分钟内也不得有第二行可能是它。规则折计或用户认定为同一笔的对应照样计入数量，也照样作为另一本账的反证；模型认定的不计入数量，也不消除另一本账的反证；另一本账对得上的那一行如果只是按笔数认定，或原来的认定因后来的记录要重新回答，也算反证；用户判开的一对，其中一行后来另有归属也仍是反证。这几个下限在另一批资料上一次验证后固定。写同一号码而没有对应的付款照原样计，不算相反的依据。号码不登记归户，账号不合并。读法存放、重算和撤回与 `card` 相同。

v67 起，写号码的那本账有下列迹象之一时，这一对不计入上述下限（天数、金额种数、写号码的账本数）：一、任何日期，另一本账写明与这本账有一笔往来，这本账余额在那里前后连续，却没有这一行（同额，或加上手续费），说明它不逐笔列出；二、前一天到后一天之间，这本账有一行同方向、金额更大、也没有与别的记录折为一笔的合计，它没写对方号码，或写着本案没有其账本的号码，不论资料里有没有说明是谁的（银行会在这种行上写自己的内部账号或代发公司；与这一行同一个号码的不算），或写明的正是另一半可能所在的那本账。余额连续只说明不缺钱，不说明每笔单列：代发工资、商户结算常合为一行，真正的一笔可能在合计里，而同额的这一行付给了第三人。其余没有迹象的各对仍达到下限时，号码照样证明，有迹象的各对一并折计；达不到的，全部列为待核组，标小黄点，不会不加提示地各计一笔。号码另由这本账自己的表头证明是它的号码时，写这个号码的一行就是写明付给（或收自）这本账，不属于付给第三人，这些迹象不挡那一对。

两行都写案内无人说明的号码时（v97，同一规则码 `number`）：甲的付款写号码 N，乙的收款写号码 Y，案内都没有说是谁的。N 已按本节由别的行证明属于乙、Y 已由别的行证明属于甲时，这两行折计为一笔，两行都留存可查。须同时满足：

- 两个号码的证明都只来自对方写明已知号码的行，各自满足上列全部条件（三天、三种金额、两本写号码的账）。这样折计的对不计入任何号码的证明，也不以它为据再推别的号码；这两行中任何一行出现在任一号码的依据里，都不按本条折。
- 同额同币种，一付一收，相隔不超过两分钟，都写了时刻；先后、户名、参考号、流水号、冲正、两本账余额缺行与周边流水，照本节各条查。
- 前后十分钟内，两本账都没有第二行可能是它：写同一号码、写对方账本、对方为空或遮蔽、写本账自己、写着对方户主的户名，都算。写着另一个完整号码，而没有任何资料或往来把它与对方账本连起来的，写明的是别人，不算。
- 没有第三本账写明其中一本账的同额一行可能是它；第三本账同一分钟内同额而没写对方的一行也算。已有自己对应的行不算。第三本账这样的一行若在被写明的账本里没有别的行可对，就表明号码也指那本账，这个号码不再按本条折任何一对。
- 用户把写着这两个号码的任何一对判开后，这两个号码都不再按本条折。

不满足的两行照计并登记待判：只要其中一个号码已证明，两本账就算有往来，按“两本账之间可能有的往来”询问。同一行旁边另有一行写着别的完整号码的，不作为候选列出。

一方写明规则（规则码 `named`，v71，`app/mirror_named.py`）在以上各条之后，只看它们都没有折、用户和模型也没有认定的记录。乙的账本有一行写明与甲的账号往来，甲的账本在两分钟内有同额、同币种、方向相反的一行，但没写对方账号，或写的号码案内没有任何资料能解释。甲的账本既然完整，乙所写的这笔就在甲的账本里；只有一行可能是它时，就是这一行，不论甲写的是什么号码。须同时满足：

- 乙写的是甲的完整账号，案内没有第二本账用这个号码；或写的是一张只有甲的账本印在本方账号旁、没有别的账本列出或自用、资料也没有写给别的账号的卡（这时乙那一行也读作甲的账号，依据里写明是哪张卡）。凭户名指到甲的不算。
- 甲的账本由它自己的余额证明完整：在另一半可能记账的一侧向外三天、另一侧两分钟的范围内，从范围之前最近的一行到之后最近的一行，按时刻逐笔衔接。只是“没有发现缺行”不够。没有余额、范围外没有相邻的行、有未入账或没有时间的行、有重复的两行、方向或金额是靠余额推出来的行，都不能证明。流水只印了该账号的一部分卡，而资料里还有它别的卡的，也不能证明。
- 前后十五天内，甲的账本没有第二行可能是这一笔：同额同向的行，除非规则或用户已给它确定了自己的对应，或写明的是案内另一本账，都算可能，不论它写了什么、是否遮蔽；按笔数认定的和模型认定的也算可能。前后一天内没有可能是本金加手续费合记的一行，十五天内也没有同额的一笔退回，不论从乙、从未写明的对方，还是从案内没有其账本的任何号码（退回的可能是中间人，旁边写着谁的户名都算）；只有写明案内另一本账的不算。
- 十五天内没有另一行（不论在哪本账）也写明甲的账号或甲的卡，要求同一笔。
- 甲所写的号码不属于案内已知的任何人，没有与别的账本对上过，也没有写在明显是另一人的户名旁；按本条指到两本账的，都不折。
- 甲的账本没有把几笔合成一行记账的迹象（见上，号码对应规则 v67 的两条）。余额连续不说明每笔单列，“只有这一行”在这样的账本里不成立。
- 没有相反的依据：户名、银行、参考号、流水号、冲正标记、两本账的余额和周边流水都不矛盾，收款不早于付款（容差同 `posting_order`）。甲写了户名而乙的户主无从得知的，留待判断。

余额看不出的只有一种情形：甲的账本同时缺了真正的付款和同额反向的一笔，两者相抵。只有别的记录提到其中之一时才会发现（别的账本写明甲、没有本方的收付清单、同额退回），发现即不折。相隔超过两分钟的不在本条之列。读法只作用于这一条记录，号码不登记归户；存放、重算和撤回与 `card` 相同，以后导入的资料解释了这个号码，或带来第二行，下一次重算即不再折，与导入先后无关。

双方余额规则（规则码 `both_books`，v99，`app/mirror_whole_stretch.py`）在一方写明规则之后，只看仍没有认定的记录。一行写明案内另一本账，那本账在两分钟内有同额、同币种、方向相反的一行；两本账在这一段都没有缺行时，写明的这笔就在对方账本里，只有一行可能是它的，就是这一行。须同时满足：

- 写明的一行写的是对方的账号，或只有那本账印在本方账号旁的卡，或已由别的往来证明属于那本账的号码（见号码对应规则）。另一行写明的也是对方，或没写对方，或写的完整号码案内没有资料说明；写的是案内已知的别的号码（含别的往来足以证明属于第三本账、只差这一对不合的），或户名是案内另一本账户主的，不折。
- 两行都写了时刻，相隔不超过两分钟，收款不早于付款（容差同 `posting_order`）。
- 被写明的账本在前后 10 分钟内没有第二行同额同向，除非那一行写明案内第三本账并已在那里认定了对应；写明的一方在前后 10 分钟内没有第二行同额、也写明同一本账。
- 两本账的余额都逐笔衔接：从较早一行之前 10 分钟到较晚一行之后 10 分钟，连同两侧各自最近的一行。同一秒的几行作一步，次序不限。没有余额、两侧没有相邻的行、方向由余额推出，或这一段有未读出、未入账、写明失败的行，都不折，照旧提问。
- 付款没有退回：付款方账本里之后没有同额收款写明是退回的（字样写退汇、退回、退款一类，在 15 天内；或写着这笔付款的流水号，不限时间）。由付款一行写明对方的，当天和次日付款方账本里也没有同额收款，写明是这本对方账本付来的则 15 天内都没有。除非那笔写的是案内已知的别人，或与付款同一秒而写着另一个号码（只是经手转账），或对方账本在这期间也付出了同额的一笔（退回的一行写明对方账本的，那笔须是付给付款方或没写对方）：付款可能没有成功又退回，对方账本里那笔收款是别人付的，而两本账看起来都完整。这样的两边各计，问用户。
- 没写对方的那一行之外，没有更合适的一行：到次日为止，两本账里没有另一行同额、写明对方那本账、又没有自己的对应行。有的，整组各计，问用户。
- 第三本账没有未认定的一行可能是其中任一行的另一半，没有本方的收付清单也没有写成别人；两行各只有这一个对应。

本条只增加认定，不改其他规则的结果。一对认定后，只因它而等待的一对随后也可认定，直到不再变化，与导入先后无关。用户的回答始终优先；存放、重算和撤回与 `named` 相同。余额看不出同一段里整对缺失又恰好抵消的情形，由上面几条限制。已知限制：退款拆成几笔退回的，不按退回看。

单笔余额证明（`bank_single_postings`，v5）在确认“单独一笔”之前按同样的依据查对侧账本：归户后的账号、或资料里这张卡登记的任一账号，有同额反向、互相写到对方的一行，或凭卡写到对方、对侧写的号码案内无人认领而相隔不超过两分钟，就不确认，记 `single_posting_cross_book_candidate`，交上面各条判断。这只说明不能断定是单独一笔，不作折计依据。

一行（付款或收款）的对方写的是一个完整号码（卡号或账号，至少 8 位数字，没有遮蔽或截短；v53 起不再限于 16 至 19 位、校验位合格的卡号），案内没有任何资料指明它属于哪个账号，也没有它自己的账本，而另一本账在两分钟内有同额同币种、方向相反的一行，对方写明就是这一行所在的账本（写它的账号，或资料中属于它的卡号）的，只登记为待判组，两边照计并打黄点，规则不折：两行碰在一起，不能证明号码是谁的。两行都须未折、不是本人账户内划转，都写了时刻；写出的户名明显是两人、参考号矛盾的不登记。有几个可能对方的成组待判，已在别的组里待判的也并在一起问；只有与写明这一行所在账本的行数相比、另一侧写明对方账本的行已够配齐的，才各问各的。用户认定同一笔时只读写着这个号码的那一条，不改号码的归户（付款写的户名正是对方账本户名的，仍按既有户名规则办理）。单笔余额证明遇到这种对侧同样不确认。

两本账流水号、原件时刻、金额、币种都相同，一付一收，全案三样都相同的又只有这两条（号码能否作证同 v44，只写时刻的不算；手续费等别的金额写着同一号码不影响出题），至少一行的对方写的是案内没有账本的号码（登记给没有账本的账号、登记给几个账号、校验位不对、位数多出、带后缀，或无人说明），也不得默默两边都计：登记为待判组，两边照计并打黄点。一行写明的是第三本账的，归那本账，不在此列。一行写的对方就是本账自己的，按没有写明对方办，只出题。

v84 起（2026-12-30 协调者裁定），付款或收款那一边有几条而同侧待核正问它们是不是同一笔时，这几条在本节和下文“只有同日”的提示里只算一个可能的对方：几条一起登记为待判组，不因为多出一条而不问，也不凭号码直接折计（`mirror_cards._may_be_one`）。这几条认定为同一笔后，按剩下的一条重新判断；认定为两笔的，对方仍只可能是其中一条，照旧待判。v87 起，并入另一本账的那一行所在的账号，在同日同额的提示里也读作保留下来的那一行的账号（`mirror_cards._by_print`）：对方只写着没有保留的那个账号时，提示照旧，不论保留哪一行；这样读只用来提问，不作证明。

其中每一行的对方不是对侧账本的账号，就是对侧账本自己的流水上印着、别的账本都没有印、也没有在“卡号”“查询卡号”下列出的那张卡，写到秒，这个号码全案又只有这两条写着，而且没有反证的，按本条折计，只把这两条记录的卡号读作对侧账号。资料表把这张卡登记给没有账本的另一个账号（如主账号）不算反证，因为一张卡下可以有几个账号，流水号和卡号已经指明是这一个。算反证、不按本条折的（下文 v50 的卡号对应规则也不能证明时，登记为待判组）：行上写的户名，或资料表给这张卡的户名，与对侧账本的户名是两个人；资料表把卡登记给案内另一本账；对侧这一行印的是另一张卡；余额显示这笔已退回；v44 所列号码不足以作证的情形。

本方账号旁边只以“卡号”“查询卡号”列出的卡，表头没有说是谁的卡，不足以折计，也不改归户，但足以提问：一行的对方写着这张卡（不要求校验位合格），列出它的那本账在两分钟内有一行同额、同币种、方向相反，写明的是这一行所在的账本，或对方账号空着的，同样登记为待判组，两边照计。资料把这个号码记成别人的（账号，或别的账号的卡），或号码在案内另有自己的账本的，说法相互矛盾，仍只向列出它的那本账提问；付款已与别的账本折成一笔的不再问。用户认定同一笔时只作用于这一条记录，不改归户。别人写着这张卡、即写着列出它的账本，也按这个意思理解，只用来提问。来源撤回即不再有此依据。案件包带上各行的账号与卡号原格（`identity_cells` 层），恢复后问的与原案相同；原格不随包走的早期包在 `meta.json` 的 `listed_own_cards` 里带这些账号与卡号的对照（计入整包摘要），由它恢复的对照不随来源撤回，最多多问，再导出时照样带上。

核对同笔时比较户名，不看名中间隔点的有无和写法（·、•、・、‧、･、．、.）及空格，“阿里木·买买提”与“阿里木•买买提”是同一个写法。

v64 起（2026-12-27 协调者裁定），两本账同日（按原件写的日期，时间口径不同的也按此看）、同额、同币种、方向相反的两行，有一行指得出另一本账，而另一行没有凭号码指回来的，也登记为待判组，两边照计并打黄点，规则不折。指得出，是写了那本账的账号或资料中属于它的卡号，或写了它户主的准确户名、旁边的号码没有任何资料能解释。另一行须没写出案内有主的任何人：没写对方号码，或写着没有任何资料能解释的号码；两行写到时刻还是只写日期都可以（`mirror_cards._same_day`）。须同时满足：按能比较的精度，收款不早于付款（容差同 `posting_order`）；写出的户名、参考号都不相反；没有写着一个对不上的遮蔽号或科学记数号码；两个账号不是同一本账；两行都未折、不是本人账户内划转，也没有被单笔余额证明确认为单独一笔；当天双方互为唯一可能的对方，同一天这个金额的可能行超过 8 条时不再细分，一律不提示。只有同日同额、哪一行都指不出另一本账的，仍不提示。已在别的组里待判的不再问第二次。这类组只问用户，不生成号码问题，不交模型。

写出的户名同对方那一行的户名（该行的户名格、账本户名）明显是两个人的，“张三”与“张三丰”也算两人，不按本条折，登记待判；写法是截短、遮蔽、括号加注、只差间隔号、一方用拉丁字母拼写的不算，写的是支付机构、清算科目的也不算。对方那一行、账户资料表各写的户名有一个不符即待判。“-”一类占位内容不是户名，按整本账写过的本方户名比。

本条各项读币种，把没有币种列、币种格空着读作人民币；只有写了却认不出的才算不明。单笔、互写和卡号同表各条选取候选时相同，余额衔接仍只在写法相同的行之间看。

用户答过“同一笔”的，后来只是多导入了别的账本，答案照旧有效。后来有另一本账也可能是那一行所写号码的账本（那一行没写对方、写的号码案内无从解释的，各本账都可能；遮蔽号看露出的数字，写明的户名不能是另一个人），两分钟内也有同额、同向、写明同一对方（账号或卡）的一行，而它又没有自己的付款的，这项认定就有了矛盾：两行改回各计、重新打黄点，提示说明原因，由用户再答一次。再答时已经可能是对方的记录不再算矛盾。答案可以按任意次序、任意次数更改。资料更正后，两行所写的卡各自属于这一行自己的账号，即都成了本人账户内的往来，认定暂停，两行照账面各计；资料改回后恢复。

一张卡下有两个账号，两本账的对方栏写的都是自己这一行印的这张卡时，两行也按这条规则看，账户资料表把卡登记给谁不作依据。除上列条件外，还须这张卡在案内只属于这两个账号（行上印的、卡清单和账户资料表登记的都算，有第三个账号就登记待判），两行各自的账本在两分钟内没有同额反向、也写自己这张卡或自己账号的一行（有的话可能是本人账户内划转，登记待判，不折），两本账的余额也各自在这一笔前后都接得上，或账本从这一笔开始、到这一笔为止而能与相邻时刻接上（v98；此前“到这一笔为止”的登记待判）。原件是否逐行印着户名不影响结果：另有账号的行也印这张卡时，这样的一行不按本人账户内划转处理，找不到另一半的仍照原读法（v98）。“从这一笔开始”指该账本最早一个时刻的各行与下一时刻的各行余额衔接，此前没有读不出、未入账的行，推出的期初余额不为负；“到这一笔为止”同样看最后两个时刻；欠款账不用这两条。任一行的交易类型、渠道写明现金、费用或利息的不折。两行谁也没写明对方，所以两分钟内另有一本账的行写明的正是这张卡、可能是其中一行的另一半，而它还没有折计的，这两行不折，几行一起登记待判。够不上的登记待判。这张卡号取自导入时记下的原格，早期版本的案件包带来的文件和按自身规则读取的银行反馈表没有原格，取导入记录里的认定依据，或记账时照原格留下的对方号码；两处都没有，只能猜是本行印的卡，就只登记待判。卡同属两个账号不等于两个账号同属一人，所以不标本人账户内划转。同一账号在同一时刻有且只有一出一进、同额，对方栏都写自己的号码或卡、户名相同，原件写到分钟或秒（只有日期或零点整的不算），那一刻没有第三条写自己号码的同额记录（不论哪个账号），而案内不知道这个账号的户名时，标为本人账户内划转，两行照账面各计。案内已知户名又与所写不同的，照原读法。一本账付给某张卡，那张卡下另一本账的对方栏写的正是这张卡（已标本人账户内划转的也算；未标的，写本账户另一张共用的卡也算），两分钟内同额反向、户名不矛盾的，只登记待判，不折。这样的一行不与互相写明的一对竞争：两行中有一行已折计、或已按本条规则同别的行待判的，不再登记；用户把那一对判开后再登记。两行都写自己这张卡的一对不算互相写明，照上文与它一起待判。账户资料表把一张卡登记给几个账号，一本账的行写的是这张卡，另一本账两分钟内同额反向的行没写对方的，也登记待判。

残余风险：付款与收款相隔两分钟以上、任一行只写到日期、对方只写遮蔽号或不足 8 位数字的号码的，上一段不管，两边都计且没有提示；账户表已登记为账号、但没有自己账本的号码按登记办理，也不登记待判；账户表只把一张卡登记在它自己名下的，不说明它属于哪个账号，仍登记待判。另外，甲的账本恰好缺这笔收款自己的付款，乙的账本又恰好缺这笔付款自己的收款，两笔不同的款同额、相隔两分钟内，又都写着对方的卡或账号，会被看成一笔。同一账号同一时刻一出一进已标本人账户内划转，另一账号晚几秒又有同额、写自己号码的一行时，那一行照计，不提示。已标本人账户内划转的一行，对方栏写的是本方账号而不是付款所写的那张卡时，也照计，不提示。

两条规则的前提与残余风险，不满足时会把两笔折成一笔，少计且无提示：

- 同一笔在两本账上的记账相隔不超过 3 天。更早的付款或更晚的收款缺行，看不到。
- 缺行净额不为零。一本账恰好缺一收一付同额两行，余额照样接得上。互写规则下，只要那本账因此被当作完整，另一本账又没有余额可证缺行，就会少计。过账型账户整段缺页时会是这样。
- 付款确实到账。付款方账本里付款后来退回、两行都缺的，看不到。
- 120 秒规则平时只要求两本账在这一对前后各两分钟内完整。v42 起，同额几笔成串时另查一次：付款可能对着另一笔的收款（收款不早于付款两分钟以上、不晚于 3 天零两分钟），整串又错开一笔也说得通的，须由同一本账的余额对每一对都证明没有缺行，否则整串等待（原因码 `ledger_unclosed`）。错开说得通，指到账滞后可能正好等于付款间隔，有下列任一情形：
  - 各间隔都与整小时相差两分钟以内。每天定点批量入账、跳过周末或逢一三五的，都在内。任一边只写到分钟时，这里和下一条的两分钟都放宽到三分钟。
  - 三笔以上时，各间隔都大致是最短间隔的整数倍（k 倍时相差 k+1 个两分钟以内）。
  - 只有两笔时，间隔在一小时内。
  - 按两边书写的精度，仍有收款一定早于自己的付款。
  - 串里还有相隔两分钟内、没折的一付一收。单独落单的付款或收款不在此列，也不能证明没有错开，仍按其余几种情形判断。
- 上一条以外仍会少计一笔的：到账滞后恰好等于付款间隔，而间隔既不近整小时也不成倍数（两笔的，指间隔超过一小时又不近整小时）；或串里只剩一对。两本账各自编号、错位的两行又恰好同号，且滞后超过 3 天时，三日规则也会少计。两本账还须各缺一头，或缺在账面证明不了完整的地方。
- v43 起同日规则折出的对也按上面两条查，与 120 秒规则折出的对连在一起看。相邻两对之间，前一笔付款或后一笔收款只写日期的，到账滞后只知道到天，间隔不论多少都算错开说得通；三对以上只剩一个间隔可比的，也算。
- 120 秒规则下，两本账没有余额，又没有上列往来可作反证的，仍折计。账本起止只看最早、最晚一行：离这一对超过 10 分钟的不算近旁，同一账号中间空着一段没有文件、或当天有只写日期的行的，看不出来。

v49 起，币种写法认不出、照常计入而币种待定的行，在上述各处同未能入账的记录一样看待：它可能正是某一币种账本缺的那一行，本方账号换一种写法的也算。币种为空的旧数据行也按此办理。认得的币种以代码中的清单为准，清单外的 ISO 代码也算认不出，只会多待核。付款、收款本身币种都认不出的，不折也不提示。

规则认定可由用户改答为两笔，新增材料后随案重算。

v41 起笔数相等、配法不唯一的几笔付款与几笔收款，按“这几笔对这几笔”整组折计（规则码 `mutual_group`，组员列在 `mirror_fold_groups`）。条件与双方互写规则相同，只是不要求配法唯一：时刻允许互换收款的几对归为一组，其余各对仍逐笔折计；一组里任一对遇到反证或缺行，整组等待；证明没有缺行的须是同一本账，而且对组内每一对都成立。这样认定的只有笔数。`mirror_pairs` 里的 `kept_id`、`peer_id` 只为少计一次，不表示哪笔收款属于哪笔付款：流水列表和核对弹层不标对侧，弹层列出整组原件行，可整组改答为各自独立；另一本账上的时刻不取；给 Agent 的数据表写“两侧账本同组”和组号。只取组里一部分记录时，按先后次序对应的两条都在才少计一次，所以可能多计，不会少计。

普通待核组和追踪步仅在独立标定与整项原件核证均通过后写回。模型认定的依据绑定来源及竞争范围，不能沿用用户裁决的永久效力。追踪以原币种精确计算每笔支出的可分配下限与上限。下限为零时不能排除本笔参与，不能显示为已证转出。旧案按 `source-evidence-analysis-v45-mirror-pairs-v58` 重算派生投影，原始账面和历史回执保持不变。

以下 v27 及更早版本说明保留用于历史回读。流水号单独作证、旧版待核显示，以及摘要、订单号、付款指令挡住折计的描述，已由上述规则取代。

v27 对同一来源、成员和表头范围的流水号分本方账号、发号行和收付方向核查。同一个号码对应不同过账，且两边原件都写明的字段相互冲突时，该范围的流水号失去单独证明资格。部分缺值、同侧已认定副本、同一时段的不同时间精度不能单独证明重号。带时区的时刻换算为 UTC 比较。双侧时间都只到分钟或日期时，同号还要核对同域参考号或双方各只有一个候选且各自余额闭合。同一表区内双方账号和卡号分别列明、卡号逐字互指、同币种同额且只有一组候选时，双方原表都明确成功且时刻相同并精确到秒，或另有同列同值且不同于流水号的独立凭证号，才可用这组原行相互印证。同一原件重传、单侧重复支持或其他独立表区不会撤销原表区已核实的凭证。账户和卡号均须完整且不同，凭证被遮蔽、与流水号重复、同表区有第三条记录复用这组号码或尚有不能排除的同额原行时，不据此认定。时刻明确的短窗允许跨午夜核算。原有逆序反证继续生效，撤销某个号码的证明资格不会让它的竞争记录自动改配。候选统计用于查因，实际折计以当前已写回的配对为准。

短窗的同号候选如果没有两侧同域同值的独立参考号，另核对两边账面缺口。按同账本、币种与实际时间精度分组，已认定的同侧副本只计一次。仅当前后相邻组各有唯一记录、相关余额与方向齐全且无跨时基竞争时，按后组期末余额减去该组变动，核算当前组前后的差额。若付款侧缺少的支出与收款侧缺少的收入都是本笔金额的同一正整数倍，两份节选可能各缺另一笔的对端，也可能同时缺同一笔。暂按原观察分别计数并提示核对凭证，不能据此断定是两笔。用户已作的认定继续生效。整组认定各自独立后，也可在追踪核对中逐对修改。分析修订为 `source-evidence-analysis-v31-mirror-pairs-v27`。

**v23 起的指令与时序反证。**两侧摘要明确写了不同的本次付款指令，或本笔明指的对侧银行流水号与对侧原行不符时，即使两行同号也不自动折计。明确写出的指令编号按原文整值对照，保留大小写及斜杠。处理状态不充当指令编号，退款、补发所引用的原交易号不充当本次指令。摘要中的这些声明只作反证，不能单独证明同笔。

短窗（含日期精度）和三日规则各自核证后，同一付款方、收款方、金额、币种和时间基准下，两对记录如在两边账本上存在确定相反的先后，两对均交回原核对位置，保留各条观察分别计数。时间区间重叠不视为确定逆序，未经核证的另一对不能据此推翻已有证明。分析修订为 `source-evidence-analysis-v27-mirror-pairs-v23`。这两项核对仍依赖下述单号唯一性等前提，仅凭相同流水号无法识别原件未披露的跨行碰号。

**v22 起的账本对应。**写全的账号在目录与单表里是同一个账户，按普通规则核对同笔。未声明开户行的短号（不足 8 位）可能在不同文件中各有一个实体。v22 仅在核对同笔时，让这样的账本与另一份目录账本或普通单表相遇。双方须用完整账号逐字互指，每个账号在本案只有一个本方账本，账本与对方记录所写的户名不矛盾，其他在案声明无冲突。v37 起，没写户名、写“不详”等占位、打码、写成定期或理财等产品名，以及本人账户内划转一行的对方户名，都不算写了别人；同一户名的全半角、空格、括注写法不算两个人；户名后带产品名的是同一人，产品名括注里写了人名的按括注里的人核对；至少有一处写出户名，写明另一个人名的才算矛盾。同一账号号码就是同一账户，开户行写法不同、账号旁另写了卡号也不算矛盾。目录端须为明确的账号角色，普通单表须有明确的本方、对方账号原列及登记映射。仅卡号、账卡混合列、遮蔽号、不同原号只凭户名、同号却有多份不同本方账本等情形不跨来源匹配。

相遇后仍按现行规则核证金额、币种、时间、竞争、完整单号或余额链。未证的候选分别计数并进入原有同笔核对。确认同笔的两行保留各自实体 ID、余额和原件位置。两条连线都在选择范围内时，只在代表行所在连线上计一次，另一条通过 `counted_elsewhere` 和 `counted_on` 标明计入位置。仅选择一侧时按该侧原记录计。此规则不迁移节点、画布、主账号及个人标记，不确认经济事件。新增冲突证据或撤回账本时随案件重新计算。原先由用户认定的两条记录如仍在、但账号已无法唯一对应，核对弹层会显示原认定暂不生效。旧版案件启动时重算同笔，分析修订为 `source-evidence-analysis-v26-mirror-pairs-v22`。

**历史版本 v21 起（第四遍外部复审后协调者 12-11 裁定）按三条世界公理判对错：W2 声明的交易流水号列或声明作用域的参考号逐笔唯一，两侧各写一次逐字相同即同一笔；W3 同一笔两侧记账时刻相差不超过 120 秒（跨日另按三日规则）；W5 一段余额链按原件时刻序逐行闭合时段内没有缺行，本案其他原件显示可能缺行的除外。构造违反公理的样表（重复使用的“唯一”号码、相差 121 秒的同一笔、两本账各漏一收一付净额为零）归“公理外”，单列计数。v21 的证明：甲同号只认声明的流水号列与声明参考号，整格摘要取号删除；乙同序与丙同日孤对只在孤对（组内每条记录只可能遇到它的对位记录）且两侧同币种余额链都按原件时刻序闭合时成立——各记录按书写精度取区间（只写日期整天、写到分钟整分、写到秒整秒、毫秒精确）后排序，区段内逐行闭合，可跨来源文件拼接，两端须与窗外相邻记录衔接；区间重叠的同刻多行须存在可闭合排列（每行自带余额，行的前余额恒为余额减发生额，故唯一；组超过 6 行不算闭合）；同刻重复行（时刻、金额、方向、余额全同）不算闭合，等导入同侧去重；无余额列一律不闭合；依据写“依 W5 按时刻序闭合”。不孤对、不闭合的组不折，带结构化原因（`ledger_unclosed`、`order_open` 等）交同笔 2+1，2+1 判不了才打小黄点。冲突事件成员进竞争、其组以 `event_conflict` 等待；摘要点名另一条记录或指向组外记录的选中对不折。常驻闸门 `tests/test_adversarial_gate.py` 用真值对抗生成器核对公理内零错并。旧案启动时按 v21 重算、换新分析修订（`source-evidence-analysis-v25-mirror-pairs-v21`）；以下 v20 描述中与此不同处以本段为准。****v20 起（P0-M 重设计，外部复审 12-10 第三轮后协调者裁定）默认不认定，只有下列有限几种正面证明成立才折叠，读不到反例不算证明，下文 v19 及以前的配对、最大配对、64 条上限、联合分量与摘要读号等描述只作历史**：①窗口组：同两端、同金额币种、两本账各自记的记录，凡可能相距 120 秒以内的连成一组（只写日期的记录按整天，时间口径不同的按 UTC-12 至 UTC+14 放宽），冲正标记记录也入组，一组只判一次；组里两侧条数不等、有未证实的冲正、有用户判为两笔的一对（两条都在组内）、有跨关系的同侧认定一笔、或混有两种时间口径的，整组不折、进待判组、打小黄点；条数只数生效记录（`effective_flows`），已由导入证明为同侧重复的行按一行计。②四种证明：甲同号——交易流水号逐字相同、声明的同一参考号、或含数字的整格摘要逐字相同，且两侧各恰有一条写它，且这两条可能相距 120 秒以内；同一号码一侧有多条写出时整组不折（号码不明），但组内每条记录都写着的号码（如整批共用的批次号）不区分任何记录，视同没写；两条记录声明同一作用域而取值不同的参考号时是同一出具方的两张单据，任何证明都不折这一对；按号码配出的几对（连同余下按序配出的对）与两本账的时间先后交叉（一本账确定先甲后乙、另一本账确定先乙后甲）时整组不折；乙同序——其余记录都带时刻时，两侧按（时刻，记账位置）排序第 i 条对第 i 条，每对都在 120 秒以内才折，同一秒并列且摘要有编码字符的不折；丙同日孤对——其余两侧各恰一条、至少一条只写日期、同一天、且不在任一侧覆盖期首末日；丁跨日——原三日规则的条件、两侧区间余额闭合，并须甲类号码相同（流水号或整格摘要在这一关系上两侧各只写一次，或声明的同一参考号）、没有同域不同的参考号、两侧摘要一侧为空或逐字相同。③文字闸门：两侧摘要（端点账号写法换成角色记号后）都含编码字符（任何数字，或拉丁字母，`GATE="coded"`）而不逐字相同的不折；一侧摘要写出对侧另一条记录的流水号的不折；回退口径 `GATE="digits"` 只把数字算作编码字符（真件实测原口径新增黄点 0，未启用）。④自由文本摘要里的订单号、点名流水号、序数不再作为正面证据。每个未折窗口组记下证明不了的原因（`mirror_pairs.unproven_reasons`：counts_unequal、number_shared、text_gate、number_against_order、order_apart、coverage_boundary 等），供测量计数；旧案启动时按 v20 重算、换新分析修订（`source-evidence-analysis-v24-mirror-pairs-v20`）；v5 起同域不同号的参考号不配对、用户认定按记录对生效；v6 起两侧摘要在订单标签后写出同一形态、不同取值的单号也不配对；v7 起认定只看两条记录是否仍在、不因参考号冲突失效，并补“订单号码”标签、`#` 分隔与 8 位日期排除；v8 起两条规则都求不含冲突的最大配对、证据区分不了时转待判组，用户可把规则折叠的一对改答“两笔”，记录暂成同账户转账时认定照常保存随包，黄点与导出说明只按可见成员之间仍未裁决的相邻对计，超限组同样先剔除参考号冲突，逐对列表显示两条原行的本地流水号、余额与来源原行；v9 起超过 64 条记录的规则分量也按同一次序比较、给出与精确比较相同的答案，算不出就整组转待判，不再按时间顺序取最大配对；v10 起不带时区偏移的 00:00:00 一律按“可能只有日期”处理、走同日规则（维护者确认：实践中零点多为丢失时分秒，补不回来）；v11 起同侧认定为一笔的记录（同侧待核）只以保留的那条参与两侧配对，指向其他记录的同笔认定按保留记录读，每次重建重新换算、不落表；v12 起这笔付款经类中任一记录所在的关系与对侧相遇（每个关系一条记录，关系按固定次序配对、一笔只配一次），配对与认定落在保留记录上，保留记录按原行稳定标识选定，与导入先后无关；v13 起付款跨几个关系时这几个关系合成一个分量，只折叠唯一最优答案，否则转待判；v14 起只合成付款自己所在的 120 秒（或当日）分量，关系里其余分量照旧，超过 64 条记录的合成分量按普通超限分量处理；v15 起一对里有同侧认定为一笔的付款时，保留的总是这笔付款的保留记录，这笔转账计在它所在的连线上，配对或用户的同笔认定经哪个关系相遇都不改变，两侧都是同侧认定为一笔的付款时，按规则次序（120 秒规则取时刻早者，同日规则取有时刻者）再按原行内容稳定标识取；同日规则下，同侧认定为一笔的付款即使只有日期也保留它，计资连线不随导入先后变，代价是这笔的显示时间可能只到日期，另一侧原行的时刻仍见其原行与来源明细（维护者 12-04 裁定）；其余平手按原行内容稳定标识（成员摘要与字节数、物理行、成员路径）取，不再按流水 ID；待判组建议配对里哪条显示为保留行、逐对列表里同一时刻的候选谁先列出，也按同一标识取（99d0198 复查第 7 项及后续 B）；v16 起增加三日规则：120 秒与同日规则之后，付款方与收款方本方账本上金额、币种、两端账号相同、方向相反、时间口径相同的两条记录，来源日期相差不超过 3 个自然日，且各自在这 3 日内都只有对方这一条候选（参考号同域不同号或摘要单号不同的对不算候选；被用户判为两笔的对仍算竞争候选，靠用户否定别的候选才剩下的唯一一对不由规则折叠，进待判组、打小黄点，复核 b57bdd9 中 3），两侧账本的覆盖期（各自记录的首日至末日）都包含两条记录之间的整段日期、且两条记录都不在任一侧覆盖期的首日或末日（复核 b57bdd9 高 1），由规则直判为同一笔，可在「同笔」栏改答“两笔”；3 日内有竞争候选、相差 3 至 10 个自然日、时间口径不同、只有日期的记录落在任一侧账本覆盖期首末日、记录只凭户名连到对方账本、或参考号事实冲突的，登记待裁判组、打小黄点；相差超过 10 个自然日不再是可能同笔，各计一笔、不打点（F35，维护者 P2 裁定）；规则只看得见已导入的账本：覆盖期没有包住这一对的（一侧账本只有更早或更晚的记录、或两条记录落在覆盖期首末日），进待判组、打点；覆盖期内导入范围以外的竞争记录仍无从比较，之后导入的记录进入窗口成为竞争者时，重建即改回待判、打点；时间口径不同的唯一一对暂只打点，待 +08:00 可比（F18）后再议（维护者 12-04 裁定）；一个记录在 3 日内候选超过 64 条时按有竞争处理；大组先折规则能唯一配上的对，剩下的才进弹层，待判组内同一时刻或同一天的记录按原行内容稳定标识排序后再求建议配对，不按流水 ID（F36）；v17 起流水号证据（维护者 12-04 裁定）：两侧的交易流水号是各自银行的本地编号，规则仍按时间配对；但对方账本同一关系（两端、金额、币种相同，10 个自然日内）里恰好只有一条记录写着与这条记录相同的流水号（全 0、全同一字符、空白替代值不算）时，那就是另一份证据：时间规则选中的不是那条，两条证据指向不同记录，不自动折叠，进待判组、打小黄点，依据写“时间最近的是第 X 行，流水号相同的是第 Y 行”；选中的正是那条，照常折叠，依据加“流水号相同”；没有流水号证据按时间规则。规则已折叠的对，来源层复核（原行双侧核对与同笔复核）读同一结论，显示“已按 120 秒／同日／三日规则认定为同一笔，可改答为两笔”，不再显示待定，只有规则没折的才待定。**v38 起，未证实的冲正标记只表示存疑：**原交易未定的冲正和可能被冲正的行，与对方账本某一条唯一写同一流水号或参考号的，按普通记录的全部证据折叠；没有这种号码、只是时间金额接近的，自己不自动折、留待判；旁边参考号相同的一对照常折叠。带标记的行所写的号码仍作反证：某行的号码写在带标记的行上、拟配的另一行却没有写，这一对不折。同一 120 秒窗口内旁边一对若只靠本地流水号、时间和余额，带标记的行仍可能是对方账本缺的那一笔，照旧等待。已证实的一对仍两条一起离开候选。这是协调者 2026-12-24 的裁定，改动了下面 v17 段维护者 12-04 的裁定，用户未单独确认。下面 v17 至 v37 关于未证实标记不折、参与竞争的写法只作历史。v17 起冲正类记录不参加自动折叠（维护者 12-04 裁定；12-05 复核 daa92cb 裁定）：冲正的识别与配对只有一处，即 S0 导入时写在记录上的标记（`table_amount_sign.reversal_marks`，F69），两侧同笔不再按字样自行判断，S0 没有标记的记录不论摘要写什么都按普通记录走规则；S0 证实的一对（`reversal_pair`，两条都不计入）两条一起离开两侧同笔候选，绝不只移出一条，对方账本那笔付款按自己的规则走、不打点；S0 标记而未证实的记录（原交易未定的冲正、可能被冲正的记录）照其账本各自计入，不参加 120 秒、同日与三日规则，但仍是竞争候选：它在某条规则自己的窗口内是对方账本某条记录的候选时，这条规则不折叠那一对，几条记录一起进入待判组、打小黄点，用户答“同一笔”后才折叠；v17 起（复核 b57bdd9）三日规则只在两侧账本覆盖期包住这一对时折叠、被用户判为两笔的对仍算竞争候选，用户的“同一笔”逐条读卡号（整卡别名另有条件），认定按成员摘要加物理行认回，写法归一要求分隔位置相同且户名不冲突，遮蔽号与损坏号逐条读、可见位对应多个本方账户时同组待判（F15/F12），v16 的案件启动时按 v17 重算、换新分析修订（分析策略 `source-evidence-analysis-v21-mirror-pairs-v17`：合入 main 时 main 已到 v20，S2b 的 v19 与之不同，合并后取下一号）；T3 合入后为 `source-evidence-analysis-v23-mirror-pairs-v19`（两边之上，T3 在 S2b 的 v21/v17 之上各加一，未发布的 T3 版本号不与已有记录重合）；v19 起（P0-M，取代 42f79ac 的复核竞争判定与 F84 已知差异）竞争在折叠处一次判定：120 秒规则的一个窗口分量（同两端、同金额币种、在规则窗口内相连的记录，同一关系同一天只写日期的记录算在该日每个窗口内）里，付款方账本与收款方账本的条数不等（一侧缺行或多行）时，这个分量都不按规则折叠，各条单独计入，进待判组、打小黄点，交用户裁决；同日规则同一天两侧条数不等时同样不折叠；三日规则选出的唯一一对，还须两侧账本各自在［较早一条前 120 秒，较晚一条后 120 秒］（只写日期的记录取整日）内闭合无缺才折叠：该区间内这个本方账户这个币种的全部记录，连同区间前后最近时刻的整组记录（该时刻并列超过 64 条不判闭合），同属[余额链](#余额链)的一个闭合段、记账名次是连续整数（`balance_chain.closed_span`），否则进待判组、打小黄点；没有余额栏、余额不入链、区间内有断点或待核行、或几份来源的记录没有共同闭合段的，三日规则一律不折；一次重建里多个区间共用一次读取，但缺前后邻居和并列上限逐个区间判定，一个区间不闭合不连累别的区间（外部复审 12-10 第 10 项）；120 秒或同日规则因两侧条数不等扣下的付款，三日规则仍把它们算作竞争候选，但不再折叠（第 5 项）；120 秒窗口里，同一关系同一天只写日期的记录与窗口内对侧带时刻的记录写有相同或冲突的单号、参考号时，这个窗口整体留给同日规则，与只写日期的记录一起配对，同日规则此时也可配对这个窗口里两侧写同一号码的带时刻记录，没写同一号码的带时刻记录不再按 120 秒折叠、进待判组；当天超过 64 条记录时整日待判（第 3 项）；跨关系的同侧认定一笔计条数时，也算上各关系当天只写日期的记录（第 3 项）；摘要写“付款行（交易）流水号 X”的收款、写“收款行（交易）流水号 X”的付款，且 X 恰是对侧同一关系某条记录自己的流水号时，X 作为单号证据：与写 X 的记录优先配对，与流水号不是 X 的记录不配对；X 对不上对侧任何流水号时不作证据（第 6 项）；冲正竞争按日期精度判断，只写日期的冲正在当天每个窗口里竞争，同侧认定为一笔的付款在它每条记录所在的关系上都与冲正竞争（第 4 项）；三日规则选出的唯一一对还须两条记录写有同一号码（相同的流水号、声明的同一参考号、摘要同一订单号，或摘要点名对方行流水号）才折叠，否则进待判组、打小黄点：两本账各缺一收一付、缺口净额为零时余额仍逐分相接，余额链证明不了两天之间没有缺行（外部复审 12-10 第 2 项，顾问裁定为候选，测量线在现有真件上代跑新增黄点 0、少折 0 后采纳）；号码证据只认完整号码（外部复审 12-10 第二轮，顾问裁定的总则）：两条记录就同一类号码（声明参考号、摘要订单号、摘要点名的对方行流水号）比较，两侧读出的号码（通常各一个）折叠全半角与大小写后逐字相同，且两侧摘要写出的序数（“第 N”后接期、笔、次、批、单、回、轮或部分，或“N 期”，阿拉伯或中文数字；“共 N 期”“第三方”不算）一致，才算同号；号码读全：`-`、`_`、`.` 及 `/`、`\`、`|`、`+`、`&`、`@`、`~`、`*` 后紧跟字母或数字时连成一个号码（`PAY-2026/0001` 与 `PAY-2026/0002` 是两个号码），其后不是字母数字时号码到此为止；一侧同类写了多个号码而另一侧写的不是同样几个（按摘要原文计，不先筛去对侧没有的号），或序数不同（如同一订单的第 1 期与第 2 期），都按“不明”处理：与异号一样，这两条之间任何规则都不折叠，规则在其余允许的配对里照常求唯一最优，这两条进待判组、打小黄点；只有序数相同不算同号；点名的对方行流水号前、同一分句里写有“原”字（原付款行流水号、原交易付款行流水号）的是原交易的号码，不读（第 3、4、5 项；顾问复核 c017792）；已知限制：“分期 1/2”这类不带“第”“期”的序数写法读不出；两侧都完全无号时，120 秒与同日规则照旧按条数相等加唯一最优折叠；保护不分路径：同日超过 64 条且含 120 秒规则让来的窗口时整日待判，对跨关系的同侧认定一笔（联合分量）同样生效；120 秒规则让给同日规则的窗口整窗移交，窗口里全部带时刻的关系也一起参加同日比较（第 2、6 项）；只写日期的记录进 120 秒窗口时按整日看：它与［t−120 秒，t＋120 秒］相交即在窗内，跨零点的前一日或后一日也算，计条数、冲正竞争、流水号反证同此（第 7、8 项）；已知限制：一侧本已多一行、又缺另一行而成一比一的，条数看不出，仍可能按最小时差折叠；跨关系的同侧认定一笔（多关系联合分量）按付款计条数（同侧认定为一笔的几条记录计一笔），两侧条数不等同样不折；代价（与 v18 相比的退步）：条数不等的窗口不再比较流水号，即使对方账本恰有一条写着相同流水号，也一并进待判组、打小黄点，依据里不再列“时间最近的是第 X 行，流水号相同的是第 Y 行”；两侧条数相等时照旧按最小时差求唯一配对折叠，笔数金额不变；画布与复核（同笔弹层、模型复核、来源原行比对，一对的两端）读同一结论（`mirror_pairs.rule_conclusions` 即规则折叠的对）；剩余差异：条数相等、最小时差能选出唯一配对但余额链或编号不能逐笔证明时，仍按最小时差折叠，复核也按规则作答，可改答两笔；已知限制：覆盖期只按每个本方账户最早与最晚两笔记录推定，中间缺月（某月整月没有导出）仍算覆盖，规则可能把缺口两侧的一对按唯一候选折叠；普通表格与目录证据导入的记录按各自的本方账户分别计算覆盖期，不合并推定，这只会让规则更保守（少折叠、多打点）；v18 起（T3，合入 S2b 的 v16、v17 之后）同一账本同一秒（或同一只写日期的日）的同组记录，除声明的记账顺序号和本组余额首尾相接外，也按[余额链](#余额链)证明的记账先后排列，这是正当的顺序依据，可能改变先后配对；旧库启动时按案件重算，结果有变的案件换新分析修订；`app/mirror_pairs.py`，恢复 v0.1.14 的 120 秒规则并新增日期规则）：付款账号、收款账号、正金额、ISO 币种与时间口径相同，一条来自付款方本方账本、一条来自收款方本方账本（`self_account` 恰为该端且两端不同），同一账本内互不配对，每条至多配对一次，已确认或冲突的事件成员不参与。两条记录都带同一作用域（参考号机构、渠道、业务域）的有效跨账簿事件参考号而编号不同时，是同一编号机构的两张单据，120 秒与同日规则都不配对，仍可登记为待裁判组由用户认定。画布不推测合并（维护者裁定）：两侧摘要都在订单标签后写出单号、两个单号同一形态而取值不同时（如 PAY-0001 与 PAY-0002），同样不由 120 秒或同日规则折叠，登记为待裁判组、按原始记录分别计并打小黄点，评分不高于 15，依据写明“两侧摘要单号不同”；这只是提示和压分，不拿走用户的裁决权，用户仍可认定“同一笔／同一批”。单号只认紧跟在封闭订单标签之后的串（标签与单号之间只可有空格、冒号或 `#`）：订单、订单号、订单号码、订单编号、支付订单（号）、商户订单（号）、商家订单（号）、交易订单（号）、平台订单（号）、ORDER、ORDER NO、ORDER ID、ORDERID、ORDER_ID、ORDER NUMBER；流水号、凭证号、交易单号、柜员、日志号、传票号等本行编号标签不算，没有标签的串也不算。摘要先做全半角与大小写归一，单号取由字母、数字及 `-`、`_`、`.` 连成的串，须在首个数字前含字母，或是不少于 8 位的纯数字（支付宝、财付通类平台订单号）；恰为 8 位、可读作 19xx 或 20xx 年有效日期（YYYYMMDD）的纯数字是日期，不算单号，9 位及以上照旧算。“同一形态”指相同的非数字前缀、相同长度；与本行流水号（`trade_no`），或与该对任一侧所写的原始付款／收款／本方账号（`raw_payer_account`／`raw_payee_account`／`raw_self_account`）、卡号及展示账号相同的串不算单号（不用已解析成实体 ID 的账号比对）；一侧同一形态里有任一单号与另一侧相同即不算冲突。两家银行各自写的本地流水号、凭证号、柜员号照旧配对，以免黄点泛滥。固有限制：单号前缀是汉字（如“京东0001”只取到纯数字）、两侧单号长度不同、或只有一侧写了单号时，规则判不出两张订单，照常折叠。中文标签按子串匹配，“网银转账订单号 EB…”这类以标签结尾的组合短语也会被读成订单标签；不加前向排除，以免漏掉“全局支付订单”这类真订单，代价是多出可由用户纠正的黄点。只有同一出具方、同一编号域的编号才可比：普通表里没有声明机构、渠道和业务域的独立编号列（如“支付编号”）不映射为任何字段，两家银行各自的本地流水号或支付编号对同一笔转账本来就不同，不作为冲突；要让两侧编号参与比较，须按参考号合同（参考号机构／渠道／业务域＋跨账簿事件参考号）声明。银行记账配对只登记为待核对候选（`event_members.pending_group`，见下文）的两侧记录同样参与：待核对状态、空的确定金额与两侧原值照旧，笔数与金额上界只计一条（v3 起；v2 曾把这类记录留在规则之外，单独交付时计两次）。有时刻的记录在 120 秒内配对；其余记录中至少一侧只有日期（或时刻为不带时区偏移的 00:00:00，见下文时间原格）时在同一日期内配对，该日期是任一侧账本覆盖期首日或末日的不合并。两条规则都在规则允许的配对（时间相符、未被用户判为两笔、两侧参考号或摘要单号不冲突）里求最大配对，冲突对不会占用另一对需要的记录（复查：付款 P1 无单号、P2 写 PAY0002，收款 Q1 写 PAY0001、Q2 写 PAY0002，只交换收款表两行，同秒或相差 90 秒都配 P1–Q1、P2–Q2，计 2 笔 200）。最大配对不唯一时依次比较：两侧写同一单号或同一参考号的对多者优先；再取两侧时刻最近（秒差平方和最小，只有日期的一侧不比时刻）；再取不与各本账记账顺序交叉的配对（不会一本账先记甲后记乙、另一本账却先记乙后记甲）：同一账本、同一秒（或同一只有日期的日子）的记录按同一记账范围内声明的记账顺序号排，没有就看余额能否逐条衔接（下一条余额等于上一条余额减去或加上本金额），都不能则视为无先后。原表行序和记录 ID 不参与选择。比较后仍有另一种同样好、同样不交叉的配对，且所涉记录有区别（时刻、记账次序、两侧都写过的单号形态或参考号作用域里的编号、日期精度不同，或某一对曾被用户判为两笔）时，规则不折叠这一组记录，转待判组、按原始记录分别计并打小黄点，由用户认定；只有一侧写的单号形态不区分记录，各方面都相同的记录可以互换，不构成选择。两侧条数不同时，不交叉的配法常有多种：10:00:00、10:00:10 两笔付款对 10:00:05 一笔收款，或一笔只写日期的付款对当日 09:00、15:00 两笔收款，都转待判；一笔付款对同一秒的两笔收款，两笔收款的记账先后可由余额衔接确定时转待判，无从区分时可互换、照常折叠。不超过 64 条记录的组精确比较：由最优配对的对偶找出所有最优配对可用的对，再在其中逐一比较不交叉的配法（同类记录只试一次），可选配法多到搜索超过上限时同样转待判，宁可多打黄点也不推测合并。超过 64 条记录的组（v9）给出与这项精确比较相同的答案，证明不了就整组转待判，不按时间顺序猜。规则允许 120 秒内任意两条配对、且没有两侧写同一单号的对时，总有一种最优配法不交叉（把交叉的两对换成不交叉的两对仍都在 120 秒内、秒差平方和不增），于是沿两本账的记账次序做动态规划，求不交叉配法中配对最多、秒差平方和最小者，并核对是否只有一种构成；同一记账位置上的记录须完全同类，否则不走此路；两侧各只有一个记账位置时直接折 min(m,n) 对，只有一种构成；两侧条数相同、按记账次序第 k 笔付款与第 k 笔收款都在 120 秒内时，这种一一对应是唯一配齐全部记录的不交叉配法，配对最多即取它。时间分量里没有两侧都写的单号形态或参考号作用域、也没有记录被判过“两笔”时，120 秒内的对天然都允许，不逐对列出，直接走这条路；动态规划上限按条数与状态数设：一个分量不超过 20,000 条、6,000,000 个状态（120 秒内的付款／收款对数，同一记账位置有待配记录时按跳过与否多计），每个状态 8 字节，例如每秒一笔连续 2000 秒、收款晚 60 秒时折 2000 对，少一笔收款时（约 46 万个状态）折 1999 对，同一秒 501 付 501 收且完全同类折 501 对。其余超过 64 条的分量先按编号索引列出规则允许的对（单号冲突的对不逐对比较，超过 250,000 对时整组转待判）。否则把两侧写同一单号、且各自不能与别的记录共享单号的付款与收款先锁成一对，余下记录用同一精确比较（不超过 96 条、2,400 对）或上述动态规划求解，种类与记账次序沿用整组的，不交叉的配法也不得与锁定的对交叉（锁定的对彼此交叉时改比全部最优配法）。锁定只在可证不改变答案时采用：锁定的对加上余下记录的一组最大配对仍是整组的最大配对（不因锁定少配一对），且余下记录在任何配法里两侧同号的对都不多于它最优配法里的；这时整组每一种最优配法都含全部锁定的对。不满足时，不超过 96 条、2,400 对的组直接整组精确比较，否则整组转待判。复查例：33 张付款各 100、收款逐笔晚 60 秒，除 P002／Q002 外每对写同一唯一订单号，只追踪 P003 与 Q003 时为 1 笔 100，行序倒排或交换 Q002／Q003 两行都一样（v8 配成 P002–Q003、P003–Q002，局部 2 笔 200）；33 付 33 收同在一秒、声明记账顺序号且余额衔接时按记账次序逐一配对，任一表倒序都一样。与精确比较一样以整组为单位：组内任一处比不出唯一答案，整组（含锁定的对）都转待判，例如 150 笔付款与 50 笔收款同一秒、两侧余额都逐条衔接时整组 200 笔待判（v8 按时间顺序折叠 50 对）；超过上述规模又无锁定可用的非纯时序大组（如含两侧不同单号的孤立记录），同样整组转待判，宁可多打黄点。在这样的大批量里把其中一对判为“两笔”，这一块就不再是纯时序分量：要逐对列出并比较，超过 250,000 对或 96 条、2,400 对的上限时整块转待判、打黄点，按原始记录分别计；其余对可在逐对列表里逐对认定。精确比较的搜索步数上限（5,000 步）只决定是否转待判：比完的分量按构成取舍，与记录 ID、原表行序无关；接近上限时，同一记账名次的记录按 ID 排定的搜索次序可能决定是否超限，因而决定该分量折叠还是待判，但不会折叠另一种构成（固有限制）。较早（日期规则下为有时刻）的一条为保留行，另一条为折叠行；同侧认定为一笔的付款总保留它自己的保留记录；同一时刻（或同为只有日期）时取原行内容稳定标识较小者，没有导入原行的旧记录才按流水 ID。保留行所在的连线计这笔金额，因此同一组原件不论导入先后、装在哪种容器里，逐条连线的金额都相同。折叠只作用于计数与金额：两条原始记录、余额与来源均保留，列表中两行都显示（折叠行浅色，勾选联动），撤回任一侧来源后自动解除。`evidence-bounded-funds-v1` 中保留行仍为未决观察，`count.upper` 与金额上界只计一次，`observation_count` 仍计两条，另报 `folded_observation_count`；时间窗口只含一侧时照常按一条计，因此相邻窗口之和可大于全量。与 v0.1.14 的差异：只配 ISO 币种、时间口径入键、按案件而非画布配对、窗口切开一对时各计一条、新增日期规则。

**同侧待核**（`same-side-pending-v52`，`app/same_side_pairs.py`，2026-12-03 裁定；v52：写偏移的时间与不写偏移的时间对照，号码或余额证明才算同一笔，否则各计并提问；v51：原件没写的币种不把两行分成两笔；v50：始终不动的余额不把两行分成两笔；v49：同秒或同余额而对方写得不同的也问；v38：同一行并列写出的账号与主账号，分在两份里各写一次的同一笔也问；v34：表头不是同一种的两个编号不证明是两笔；v33：一张表里几乎逐行相同的两个号码，一行的认定用于全部相同的行；v32：两个本方号码的行只差整一天、其余全同的也问；v28：一张表写在两个本方号码下的行，五项全同也不单凭这五项算一笔；v27：计数器、批次号和短号码既不证明是一笔，也不证明是两笔；两个本方号码、时刻不同的也问；v26：没有依据合并的两份写法不论什么形式都问，见[一笔还是两笔](#一笔还是两笔)；v23：同一号码的两种写法、同一编号的行没有余额也问；v22：批次号不算编号，见[一笔还是两笔](#一笔还是两笔)；v21：同一笔的第三份写法也问，只加问题，不改计数；v20 按 2026-12-28 的[一笔还是两笔](#一笔还是两笔)：v18 of 2026-12-26: `_proved_apart`, and a voucher or a zero balance that tells nothing; v17 of 2026-12-26: rows one table lists under two numbers are compared by their counterparties as the two numbers are; v16 of 2026-12-26: two files that mark one posting in opposite directions are one payment where a balance proves the direction, and are asked otherwise; a row that writes the day or the minute alone is asked beside one that writes more, and a zero balance that no row of its table changes states nothing between two files either；v14 按 2026-12-26 裁定，时刻只有日期或正好为 00:00:00 的两行，交易后余额相同、没有编号能证明的，与其他时刻一样计入并待核：零点多半表示时刻不详，不能作证，也不能因此不问；v13 按 2026-12-25 裁定，同一文件里同一账户两张卡的两行，流水号或余额有缺、证明不了的计入并待核，两张卡余额各自连续的是两笔，不出题；原件每一格都相同、余额证明不了是同一笔的两行都计入并待核；同一表内共用本笔编号而都计入的两行一律待核；同一本方账号在两份文件里一份分组、一份连写，或一份写账号、一份写已证明的卡号的，流水号或余额能证明的折为一笔，都证明不了或户名不同的计入并待核；v12 按 2026-12-24 裁定，跨文件的两种副本按规则折为一笔：一份只写日期、另一份写到秒的同一本账，至少八成八的行按日期、金额、方向、余额对上，且对上的行至少有 3 个不同余额，不足的计入并待核；两端式表与本账，两端账号都写全且相同、时刻、金额、币种相同、流水号不冲突的，按各自的笔数一一对应，多出的照计；两张两端式表之间只有一张写了流水号的，照计并待核，除非至少在 20 个不同的秒上逐行对得上，一端空着或打码的计入并待核；两者有一边只写日期的，还须流水号相同，否则计入并待核；同一本账有三份以上原件的，每个文件各自对应，凑成一组只计一份，同一文件的两行、流水号或对方写得不同的不会进同一组；v11 按 2026-12-24 裁定，同一表内没有编号的两行，时刻到秒、金额与余额全同，或只有本方卡号、户名不同的，计入并待核，摘要不同的两行与摘要相同的一样对待；v6 按 2026-12-04 协调者定稿 D3；v7 按 F47 编号角色与跨材料关联；v8 按 2026-12-04 协调者第 1 项让特殊表参与）：同一账本一侧（规范字段、本方账号与户名全同）的两条流水，规则证明不了是一笔还是两笔时，按原始记录分别计入，连线金额右上角打小黄点（与同笔共用一个点，弹层分「同笔」「同侧」两栏），由用户认定。待核边只从两行现存的登记编号格与表区推出，与导入先后、撤回哪份文件无关（实现复核阻断项 1）：两行都来自普通单表、压缩包表格成员（含目录证据压缩包）或证据类表格时，只有两种写法可能是同一编号或一方缺编号的两行（`possible`，如 `PAY123` 与 `PAY-1-23`；2026-12-04 裁定起也包括只差前导零的 `0000123` 与 `00000123`、切位不同的 `SYN-1-23` 与 `SYN-12-3`，以及一方原格可读、另一方原格已读不到的两行；两方都读不到时不连，旧格式 6 案件包恢复后的历史行因此没有同侧候选对，属已知限制）连待核边。v7（F47，2026-12-04 协调者裁定）起编号按本记录、父、关联三种角色读（见[导入生命周期](import-lifecycle.md)的“编号的角色”），只共用父编号或关联编号的两行不因此算一笔；并增加跨材料关联：一行的关联编号等于另一行的本记录编号、两条流水付款账号、收款账号、币种与本方账号相同时，金额相同、120 秒内且一对一的按规则计为一笔（同样记入同侧折叠，在 `fact_rep_id` 合并，不打点，不交用户）；流水号还写在别的交易上或由凭证号顶替、又没有余额可证的两行（2026-12-24 起）照常各计一笔，连 `shared` 待核边；整张表余额都写 0 的按没写余额看；只部分相符的连 `related` 待核边（“关联编号对应、事实部分相符”），按原始记录分别计入并打点，由用户认定；两端不同的手续费单独计。v6 起取消 `ordinal`（同一清单只差逐行编号）、`same_number`（同一编号分列于两份清单，含 R1）与 `historical`（旧版各自成笔）：同号的行在同一文件内由规则定为一笔，没有编号也没有余额的行各计一笔，两份文件按多重集对齐（见[导入生命周期](import-lifecycle.md)），都不交用户、不打点；按旧规则已合并或各自成笔的旧案不改写，需重导。带核验凭证的行、声明不同机构的行不打点，卡号待核的行不入账；按原件判重的 CSV、银行 39 列工作簿、试用表之间及其自身不打点，但与普通表的行同事实时参与（见下）；压缩包的成员就是一个文件：成员内的行与单表一样相关（编号可能相同的两行打点、可认定为同一笔），成员之间与分开的文件一样连边、可认定；没有压缩包专属的“永不同一笔”。按原件判重的直读 CSV 与银行 39 列工作簿、试用表与单表同事实相遇时，原件比对只用来证明特殊表自己的行是已登记行的副本；此外按两边都写着的编号列比较：同号而证明不了是副本的两条都计入，连 `unproved` 待核边（“编号相同、原件比对未能证明是同一行”）并打点，可能相同的连 `possible` 并打点，编号不同或无共有编号列的各自计入、不打点，两种顺序相同（Codex 复查 99d0198 第 5 项；2026-12-04 协调者第 1 项起不再静默扣住同号的后到者，计数依据见[导入生命周期](import-lifecycle.md)）。同组两条流水只要有一对这样的原行、且没有一对原行的编号向量“不同”，就连一条待核边；组是待核边的连通分量，组键取全体成员原行稳定标识（原件摘要与字节数、成员路径与摘要、物理行）的摘要，与流水 ID 和导入顺序无关。认定是成对事实，三值：“同一笔”（两条按一笔计，同币种金额只计一份，币种合计不跨币种；`related` 一对的金额可能不同，计保留记录——原行内容稳定标识最小者——自己的金额，另一条不计，「同侧」栏与 API 的 `kept`、`amount_difference` 事先写明计哪一条、相差多少，2026-12-04 协调者第 3 项）、“不是同一笔”（不再打点）、“撤回认定”（回到黄点）；另有整组认定“其余全部不是同一笔”（`scope=group`），把当时组内各类两两分开（已认定同一笔的仍为一笔），在组上撤回；超过 64 名成员的组不逐对存储，全部认定后不再打点、导出不再计入；仍有开放对时，画布上该组两类以上成员即打点，不逐对核对所示的是哪几类，所以画布只显示其中已互相认定的几类时也会多报一个点（导出的“另有同侧可能重复的记录 N 组”同样多计），用整组认定“其余全部不是同一笔”即可清掉（实现复核第 6 项、e40a2ed 复核低 5）。认定按给出的先后生效：后来的“同一笔”与此前的分开冲突时暂不生效。由其他认定连带的一对（同一笔的传递、整组认定）不单独撤回；对它说“不是同一笔”返回 409 并写明是哪几项认定（第 N 项与时间）；每侧按原行稳定标识记下（存储格式不变），先按完整标识认原行；完整标识已不在本案（撤回后换容器或经目录入口补回、案件包恢复）时，才按原行内容（成员摘要与物理行；摘要已定下字节数）回认，同一份字节无论作为单表、压缩包成员还是经目录入口再来，认定都照常生效，这时字节相同的几份副本都按这条原行读（99d0198 复查第 7 项后续 C）；同一压缩包里字节相同的两个成员是各自的原行，认定只对所指的那一条生效（e1ad329 复核阻断项）；两侧回认到同一条流水的不展开、休眠；一项认定当时就无法生效（休眠）的，提交时返回 409，不记录。每侧几条原行如今分属不同流水，或原行都不在时，认定休眠并在弹层写明原因（原行不在、分属多条记录、参考号已确认为事件、与编号逐段不同的记录或“不是同一笔”冲突），所以撤回再按原字节补回、换容器补回、导包恢复后认定照常生效；取代只按 `supersedes` 显式指向，按案件追加留痕，随案件包（格式 9）携带全部未被取代的认定。“同一笔”若会把两条编号逐段不同的流水并成一类，或与有效的“不是同一笔”冲突，返回 409 `same_side_conflict`，须先撤回那项认定；一侧已与编号不同的记录认定为同一笔的另一对标为 `excluded`，不再询问。计数在 `funds_projection` 的统一代表列 `fact_rep_id` 合并：同侧认定为一笔的一类指向类代表（原行内容稳定标识——成员摘要与字节数、物理行、成员路径——最小者，与流水 ID 和导入先后无关，4e3a1a2 复核裁定 3；v5 起不再比外层原件摘要：同一成员装进压缩包、只改成员修改时间，或单独上传，保留的仍是同一条，99d0198 复查第 7 项；这一选择稳定、可复现，但本身不带任何含义，不偏向原始账号一侧或证据解析一侧，479c9dd 复核裁定 Q1），类代表若与对侧账本配成同笔，再指向同笔代表，同一事实可含两条以上观察；`observation_count` 计全部观察，`folded_observation_count` 含同侧折叠；列表中两行都显示，较晚的一行浅色（`same_side_role`）。参考号确认的事件优先，事件成员上的同侧认定暂不生效。本金分析的本方账簿只列类代表，同侧认定为一笔的其余记录不再作为竞争记录出现（实现复核第 5 项）。画布、HTML、PNG、PDF 与 Excel「统计口径」的说明写“另有同侧可能重复的记录 N 组（编号写法可能相同，关联编号对应而事实部分相符，编号相同而原件比对未能证明是同一行，或流水号还写在别的交易上）……暂按原始记录分别计，待认定”，N 只计所示记录之间仍有开放对的组（局部画布先把所示记录映射到各自的类代表）；开放对只有一条记录在所示范围内的组另写“另有 M 组同侧可能重复的记录只有一条在本图中，与之可能重复的记录不在本图”。一对开放的记录落在画布两条连线上时（例如证据记录的端点解析为实体、单表行仍是原账号），两条连线都打点，点开即是这一对；追踪核对的同侧栏对本次未列出的那条写明“在画布另一条连线上（甲 → 乙，证据解析的账户／原始账号）”或“不在当前画布上”，甲乙按节点所示的户名与号码写，不写内部实体标识；两种节点可能显示同一号码，所以写明是哪一种（d95b76e 终审中 1、4e3a1a2 复核低 2）。这样的一对认定为“同一笔”后，这笔付款只计在类代表所在的连线上；另一条连线照常显示（关系仍在、记录可追），不计这笔，`counted_elsewhere` 给出其中计在别处的记录条数；全部记录都计在别处的连线标签只写“已计入另一连线”，不写笔数与金额，另有本线付款的连线照常写“N笔·¥X”；`counted_on` 列出这些记录计入的连线，侧栏与 HTML 导出的悬停提示写明“本连线有 N 条记录计入另一连线「甲 → 乙，…」，此处不重复计”（4e3a1a2 复核低 3；不写“认定”，因为其中可能有规则折叠、用户并未认定的对侧记录，4ef2fc7 复核低项），HTML 导出标签与画布相同（浏览器实测时 /api/graph 曾因此返回 500，已修）。这条连线仍是这笔事实的真实连接：全案路径与画布路径研判都可经它通行（金额仍只计一份），逐跳时序只用路径实际经过的那个节点上的本方原行，这笔事实在另一节点上的原行（例如证据解析实体上的收款）只证明是同一笔，不作这个节点的先后依据，依据不足时为“顺序未获证明”（`unknown`），全案路径与画布严格时序一致（99d0198 复查第 8 项），画布邻域筛选照常把它当作关系；时间窗结构图与时间窗流水只在计数的那条连线上列出这笔（4e3a1a2 复核低 4，维持现状）。已知限制（479c9dd 复核裁定 Q3，不改代码）：环路检测与时间窗结构图不经其他记录的关系通行；画布路径研判的时序模式下，经其他记录关系的一步若无法证明记账先后会被排除。旧版导入时各自成笔、编号原格（含逐行编号）完全相同的两行，此前标为 `historical` 打点（终审低 3）；v6 起取消，各计一笔、不打点，需重导。启动时按 v6 重算各案的同侧组，此前的 `ordinal`、`same_number`、`historical` 对随之消失、不再打点；此前对这些对作出的认定仍按原行保存并随案件包携带，但两条记录不再成组，认定不生效（已认定“同一笔”的两条重新各计一笔），需按 D3 重导（已知限制）。8fd8bad 复核 H1 已裁定改为：升级后、F44 重读之前，旧行与其上的认定保持原效力，升级本身不改金额；重读后与 D3 冲突或关系已不存在的认定转休眠，在流水与「同侧」栏写明“规则已改（同一文件两行按两笔），原认定未采用”，只有原关系重新形成时才重新生效并显示；尚未实现，待 F44 与 T1 合入后做，设计见[导入生命周期](import-lifecycle.md)“旧案的认定在升级与重读之间”。同侧认定先于同笔规则重建。一笔认定为一笔的同侧付款是经几条记录观察到的同一事实（4e3a1a2 复核裁定）：它经任一记录所在的关系与对侧账本相遇（各记录关系的并集，每个关系取一条记录：保留的那条，否则原行内容稳定标识最小的一条）；这笔付款的记录分在几个关系上时，只有它自己所在的分量（120 秒窗口经它的几条记录连起来的那些记录；只有日期的记录为当日）合成一个分量、付款作为其中一条记录，关系里其余的分量照旧逐关系处理，所以一项认定只改动它自己的分量；合成的分量按两侧规则的同一排序（配对最多、两侧同号、秒差平方和最小、不交叉）只在得出唯一最优答案时折叠，不同关系上的对侧记录互不视为可互换，排不出唯一答案（例如两个关系上的对侧记录与它相差同样秒数、编号不同）时不折叠，各关系上的一对登记为待判组、打小黄点，由用户逐对认定；超过 64 条记录时与普通超限分量一样处理（可沿记账次序唯一配对的照配、可锁定同号对的锁定、规模允许的精确比较，证明不了才整块转待判；列出的候选对超过 250,000 对时同样转待判）（479c9dd 复核裁定 Q2、4ef2fc7 复核阻断项，`ledger-mirror-pairs-v14`）；一笔付款只配一次，配成的同笔与按类换算的用户同笔认定都落在保留记录上，所以无论保留哪条，P–Q 这样的配对或用户对它的认定照常成立；同笔认定在类中任两条位于同一关系、侧别与认定相同的记录上生效，确实无法生效的在「同笔」栏写明“这项认定暂不生效……”，不静默失效：可经接口达到的情形是这笔付款先后与对侧两条记录分别认定为同一笔，而这两条本身是仍待认定的同侧一对（可能是同一笔，B2 因此不拒绝）——在它们认定为同一笔之前只有后一项认定生效，前一项标“暂不生效”，认定之后两项说的是同一件事，都不再标；每次重建按当时的同侧认定重新换算、不落表（复核 B2）。不带偏移的零点与只有日期的记录折叠后照样走同日规则，与单独一条记录的结果相同；时间窗“当日时刻未知”的清单把这一笔只列一次、写出它的全部记录。同侧“同一笔”若会让一笔付款与对侧两条不同记录都是同一笔转账，或与对侧某条既是同一笔又不是同一笔（同笔认定），返回 409 `same_side_conflict`，须先撤回那项同笔认定。

**待裁判组**（工单 P0-2，计数口径经 P0-3 改为 `ledger-mirror-pairs-v4`，现行 `v10`）：规则没有合并的两侧记录，付款、收款、金额、ISO 币种全等，一条在付款方本方账本、一条在收款方本方账本，来源壁钟日期相差不超过 10 个自然日（v16 起，F35；此前为同口径有时刻 24 小时内、其余同日或相邻日），即登记为待裁判组；一侧对手账号在案件中没有本方账本（例如写的是对方的卡号），而它所写的对手户名恰是一个本方账本自报的户名，且只有这一个账本有方向相反、金额与币种相同、另一端相同的记录时，这条记录按该账本的账号登记进同一待裁判组（F34；遮蔽号或损坏号的可见位只与一个本方账号相符时，按号码同样登记，不看户名；与两个及以上本方账号相符时，这条记录与这些账号上方向相反的记录同组待判、打小黄点，原因写“号码可能对应多个本方账户”，规则不折叠、不给建议配对，只能逐对认定，F15/F12），两条记录在两条连线上各计一笔、各打小黄点，规则不折叠；用户答“两笔”即关闭；答“同一笔”即以这项认定为依据把这一条记录的卡号读作该账号（逐条读，与遮蔽号、损坏号一样，`account_partials`），两条记录回到同一关系、按一笔计、黄点消失，改答“两笔”或认定失效（含两条记录之一确认为事件或不成两侧账本形态而休眠）时随之撤销；只有该账号是案件里这个户名唯一的本方账户、且这张卡的其他记录没有按户名连到另一个本方账户时，才同时登记“卡号→账号”别名（`mirror_card_aliases`），让同卡其他记录也读作该账号，否则那些记录保持原样、有歧义的照常打点（复核 b57bdd9 高 2）；认定按原行认回：被认定的记录撤回后以同一成员字节（成员摘要加物理行）重新导入、无论装在哪种容器里，认定与读法随之恢复，只有一条记录持有该原行时才认回；这张卡号已在表格中对应其他账户或多个账户（绑定关系，F48）时不登记别名，答“同一笔”返回 409 `mirror_card_bound`（维护者 12-04 裁定）（连通分量；超过 64 名成员的组不整组作答，见下文逐对认定）；同一作用域、同一编号的两条记录若所报事实不一致（如时刻差 1 秒）不成确认事件、也不进规则，但进入待裁判组由用户认定；多成员组配对时跳过两侧参考号同域不同号的对（超过 64 名成员的组同样跳过，只按编号索引查相邻对、不逐对列出全部组合，建议配对与“参考号同域不同号”不会出现在同一对上；有不矛盾的完整配对就取它；因此配不上某个成员时整组“同一批”不可答，须逐对认定），依据里注明组内含这类参考号；摘要单号不同的对只作偏好：先求不含这类对的最大匹配，与不加这条约束的最大匹配一样大才采用，否则退回后者，“同一批”不因此停用，依据注明组内含摘要单号不同的记录，所给配对含这类对时评分压到不高于 15；所有候选对都矛盾的多成员组没有可记的配对，“同一批”停用并写明原因、评分同样压到不高于 15；用户仍可在逐对列表里亲自指定某一对为同一笔；一付一收的组只有这一对，照常展示，“同一笔”评分压到不高于 15 并在依据里写明“两侧参考号同域不同号”或“两侧摘要单号不同”，由用户亲自认定；时间与日期区间在可表示范围的首尾（0001-01-01、9999-12-31）处截断，不因边界日期令导入失败。不变式（维护者 2026-12-02 决定）：画布关系忠实于资金元数据——规则、2+1 或用户认定“是同一笔”之前，画布、节点收支、案件统计、时间筛选与导出都按原始记录分别计，不折叠；连线内有该组一对仍待裁决的相邻付款／收款记录（两条都在这条连线上、彼此相邻、没有“不是同一笔”的事实）时，连线金额右上角显示小黄点，点击即弹出追踪核对弹层；用户已判两笔的一对不再打点，哪怕组内另一对因成员不在画布上仍未裁决（复查：P1、P2 各付 100、Q 收 100，判 P1–Q 两笔后只把 P1 与 Q 放在画布上，不打点）。画布、HTML、PNG、PDF 与 Excel 导出写的未认定组数按同一口径，只计所示记录之间有这种待裁决对的组。组内最大匹配 k（任意组规模都求精确值）只用于「同笔」栏给出“同一笔”时的笔数 L = m + n − k。待裁判的行不浅色、不联动；同一组两条之间的来源配对在认定前也不在画布账本汇总中扣减（与连线一致），组外的来源配对照常扣减；用户在追踪核对弹层「同笔」栏认定“同一笔”后与规则合并同样呈现，认定“两笔”后各计一条，且不再被来源配对折叠扣减。认定按案件追加留痕，并读作“记录对”上的事实。规则折叠的一对在追踪核对弹层「同笔」栏与其他生效认定同样显示“已认定同一笔”（组键与这两条记录组成的组相同），用户可改答“两笔”，记为这一对的“不是同一笔”事实：规则此后不再配这一对，两条各计一笔；用户之后可再改答“同一笔”撤回，每次都追加留痕并随案件包携带。规则改配之后（例如判开 P–Q1 后规则改配 P–Q2），用户对 P–Q1 的认定仍在弹层里与规则新配的一对并列，可再改答。这一对的两条记录都还是本案有效记录时，事实持续有效并随案件包携带（两条暂时读作同账户转账、付款端等于收款端时也一样，例如账户清单改为两卡互换期间导出的案件包），不因之后导入、撤回其他流水或给同一记录增加、撤回重复原件而改变，也不因无关账簿复用同一参考号（`reference_reused` 等事件冲突）而失效：新冲突在事件成员与案件事件汇总里另行显示，不推翻已有认定。有效不等于当下应用：参考号把其中一条确认为事件期间，事件计数优先；两条记录当前都须是两侧账本形态（付款端与收款端不同、本方为其中一端、正金额、ISO 币种、有来源时间）；“是同一笔”还要求两条记录当前仍在同一付款账户、收款账户、金额与币种上，且一条在付款方本方账本、一条在收款方本方账本、与认定时的付款／收款侧一致（例如撤回把账号与卡号对应起来的账户清单后，两条会分到两条连线）；不满足时事实暂不应用、两条各计一笔，但仍有效、仍随案件包携带，条件恢复后自动重新生效（之后补导的流水可能让规则对已认定的记录重新适用，重建先应用这些事实再运行规则）：认定“两笔／各自独立”记为该组付款侧与收款侧成员两两“不是同一笔”，这一对任何规则都不得互相配对，各自仍可按规则与别的记录配对；认定“同一笔／同一批”只把展示给用户的各匹配对逐对记为“是同一笔”（每对一条认定记录），该对锁定按 1 笔计，两条记录不再参与 120 秒规则、同日规则和其他待裁判组，给一组配对时跳过已认定“不是同一笔”的对（例外：当前连通组里所有相邻的付款／收款对都已有有效的“不是同一笔”事实时——不论这些事实出自一次还是多次认定、成员是否与当初的组相同——该组显示为已答“各自独立”并给出完整配对，用户亲自把它改答“同一笔／同一批”即按这份配对记，被翻转的每一对都是用户自己判开过的；这份配对配不齐全部成员时只能逐对改答），整组“同一批”只在展示的匹配对配齐全部成员时接受，否则由用户逐对认定（A 10:00:00 出与 B 10:10:00 入认定同一笔后补导 B 10:00:30 入：原一对仍计 1 笔，新记录另计 1 笔，全案 2 笔）。同一对的后一次事实取代前一次，新的“是同一笔”还取代与它共用一条记录的旧“是同一笔”；被取代的事实永不复活，不因后来的认定失去记录而回来。多成员认定里某个成员不在了，只去掉涉及它的那些对，其余对照常有效。认定按原行认回（复核 b57bdd9，与同侧认定一致）：被认定的记录撤回后事实随之暂失效；同一成员字节（成员摘要加物理行）再导入、无论装在哪种容器里，且只有一条记录持有该原行时，事实落到这条新记录上重新生效，案件包也按这条记录携带；字节不同的重导是另一条记录，重新走规则，配不上的才进待裁判。还没有事实的对照常走规则或登记待裁判：一组里只要有一对相邻的付款／收款记录尚无事实，整组按原始记录分别计、打点、可再问；所有相邻对都已认定“不是同一笔”时不打点、不再问。改用逐对认定前写入的多成员“同一批”，仅在其成员全部在场、可重新算出当时的匹配对时生效。逐对认定（开放 PR 审查第 7 项）：「同笔」栏为多成员组和超限组列出全部相邻的付款／收款候选对（每页 20 对，含锚点行的对在前、建议配对次之；超过 4,096 名成员的组不算建议配对），每页按需从各付款的相邻时间区间生成，总数按区间计数，不先列出全组配对，逐对认定也只核对所指的一对，工作量随组内记录条数而非配对数增长，每对显示两条原行的时间、金额、摘要，有则显示本地流水号、余额（十进制字符串）、来源文件（单表上传为上传文件名，目录或压缩包为成员路径）、工作表与原行号，以及“建议配对／相差时长／参考号同域不同号／摘要单号不同／已认定两笔”标记，用户可就其中一对答“同一笔”或“两笔”；提交 `scope=pair` 只带这两条记录，后端在同一把锁内核对案件、分析修订、组键与成员、一付一收、相邻关系和既有认定，记为这一对的事实；不满足时分别返回带原因的 `analysis_revision_stale`、`mirror_group_changed`（组已不存在或成员已变）、`mirror_pair_sides`（422／409）、`mirror_pair_not_adjacent`、`mirror_pair_already_judged`（未注明的均为 409），整组作答的修订与分组变化同样返回前两个错误码，弹层显示该原因。整组“同一批”只在建议配对恰好配齐全部成员时提供，并在依据里写明按下列建议配对几对；两侧条数不同或有成员配不上时停用，由用户逐对指定，避免由建议替用户选定对手行。v1 接口同样拒绝：整组 `same` 在建议配对配不齐全部成员（含没有建议配对）时返回 409 `mirror_pair_scope_required`，提示改用 `scope: "pair"` 逐对认定；平衡且恰好配齐的组照旧。超过 64 名成员的组照常进入普通图谱的 `mirror_pending`（标 `oversize`）、打黄点，整组按钮停用，整组作答同样返回该 409，只能逐对认定；整组作答只适用于不超过 64 名成员的组。请求先照常校验字段（成员 ID 列表另有 4096 条的硬上限，防止请求无界），案件存在、组仍存在且确实超限时才给这句提示。不进画布历史，随案件包（格式 8）携带。配对按案件固定：局部选择只放了不同配对的各一侧时按条计。导出在有未认定组时于既有口径说明处写明组数与“暂按原始记录分别计”。重复来源支持不增加同一流水；撤回和冲正遵循 effective_flows。缺金额不会补零，缺币种单独保留，不跨币种合计。该结果直接聚合有效记录，不从条件事件上界反推普通金额，也不代表已证明全部记录的现实结算或唯一性。

`funds` / `in_funds` / `out_funds` 的 `evidence-bounded-funds-v1` 及事件/本金专门分析继续保留条件范围与不确定性，综合分析与报告不以它作显示金额。全案迟到冲突会撤销同笔确认；原始记录中明确的账号、方向和金额仍用于普通明细、图、时间投影、节点／边详情和待调取清单；冲突撤销的是同笔确认及相应经济结论，不删除已追踪原行，也不带入未追踪行。普通画布、节点／边详情、普通统计及对应HTML／Excel沿用既有 `cnt`／数量字段统一显示“N笔”，不按经济状态切换单位，也不改读 `confirmed_event_count`。“笔”是普通展示约定，经济结论仍按原有证据和范围表达；既有混合 `cnt=2` 显示“2笔”，来源详情仍保留实际“3条”来源；展示金额按这些记录合计，不称为排除跨来源重复后的经济总额。过滤或只选部分来源不能隐藏该冲突。只追踪一侧时不自动追踪另一侧，但来源详情仍可核对该确认事件的双方账簿与各自余额；Excel“原始账簿观察”仅包含所选观察，主表使用相同选择范围的有效流水。画布边沿用 main 的“计数·按币种精确金额”与摘要/时间开关；Excel 主表和原始账簿保留原值，资金统计表按画布口径列笔数和金额，事件范围保留在“分析修订”表的“统一资金投影”。

## 一笔还是两笔

几份导出、或一份导出的几个本方号码，印着同一本账的一行时，按下表计（2026-12-28，`ledger-identity-v16`、`same-side-pending-v52`）。

用语：**区间**是只写日期的行的那一天、只写到分钟的行的那一分钟。不带偏移的零点不论写成 `20250110000000` 还是 `2025-01-10 00:00:00`，都只是日期。**走得通**是指区间里每种变动（变动前余额、变动后余额）按写得最多的那一份计次，能从账进入区间时的余额一笔接一笔走到离开时的余额；一份是一个文件里的一个本方号码，同一行再次上传不算第二次；前面或后面没有别的行时，那一头不作判断（`app/interval_walk.py`）。

| 原件写着什么 | 计几笔 | 问不问 |
| --- | --- | --- |
| 一张表把一行列在同一本账的几个本方号码下，两个号码有依据是一本（见下方“同一张表的两个号码”） | 按一个号码写的次数 | 不问 |
| 两份以上导出，时刻、方向、金额、余额相同，编号相同或有一方没写，对方不冲突 | 一次 | 不问 |
| 有一份只写日期或分钟，区间按一笔走得通，再多一笔就走不通 | 一次，不论当天反方向进出多少 | 不问 |
| 同上，但再多一笔也走得通 | 有一份既写这笔又写退回的，一次；付款与退回分在几份里的，各计 | 各计的问 |
| 同一份文件（一个工作簿的几张表是一份）自己写了两行 | 余额只容一笔的，一次；要两笔的，或两种都容的，各计 | 可能问 |
| 区间按一笔走不通，或读不出来（缺余额），又没有相同的编号 | 各计 | 问 |
| 两份写着同一个编号，区间读不出来 | 一次 | 不问 |
| 一份自己就写了两次，余额也要两次才接得上（付出、退回、再付出） | 两次 | 不问 |
| 两份导出的本方号码一个是另一个加上序号，或加上币种代码和一位数字，并且符合下面“加序号的号码”五条；共有的行太少、不够认作同一账户，但共同日期里谁也没有多出的行，每行写到秒、有余额、有只出现一次且不是批次号的编号（余额为零的行不算证据，也不否定） | 一次；两个号码仍是两个账户 | 不问 |
| 两个号码一个是另一个加上序号，五条里有一条不符合，又没有别的依据 | 各计，两个号码不合并 | 逐笔问（2026-12-29）。同一个人的两个零存计划、两笔贷款也这样编号，每月同额同余额 |
| 同上，但两个号码互不相干，或共同日期里有一方多出一行 | 各计 | 方向、金额、余额相同，时刻在两份都写到的精度上相同，编号不是两个不同的，就问；余额为零的，还要同一秒、编号只出现一次且对方相同 |
| 两个互不相干的号码，有一份只写到日或分，因而没有一行同秒 | 各计，两个号码不合并 | 同日、同方向、同金额、同余额的行涉及至少三个不同的余额（为零的、等于本笔金额的不算），编号和对方都不冲突，且没有别的证据表明是两个账户，就按上一行逐笔问；各有对方没有的行不算这种证据 |
| 两个本方号码的行只差整一天：钟点、方向、金额、余额、编号、对方都相同（一份写付款那天，一份写记账那天，多在夜里 11 点以后） | 各计，两个号码不合并；认作一本的照旧只计一次 | 问（2026-12-29，`_run_alike`），待核里标“相差 1 天”。行上有编号，或两本账共有至少三个不同的余额，才问；这不是认作一本的依据。每天同一钟点付同样的钱，余额不同或没写余额的，不算这种行 |
| 一张表把一笔写在两个没有依据认作一本的本方号码下，另一份文件里有这一笔的冲正 | 冲正只带走其中一行，另一行照常计入 | 问（2026-12-29，`case_reversals._prints_beside`）：两行是不是同一笔照旧待认定，留下的那一行另标黄点。答“同一笔”，两行随冲正一起退出；答“不是同一笔”，留下的那一行照计。冲正也写在两个号码下的，各带走自己号码下的那一行 |
| 两个互不相干的号码，每行都到秒、余额也都相同，但付款对方不到 4 个（没写的不算），又没有一行写着银行发的同一个编号，行数也不够认作一本 | 各计，两个号码不合并 | 逐笔问（2026-12-29）。两份写着同一个凭证号、订单号的也一样，只有表头写明是银行的流水号才算（`BANK_SERIALS`）：单位的程序付一笔货款的两半，写的是同一个凭证号。同一段程序可以让两个账户在同一秒收付同样的钱；一个人全天在用、付款对方很少的账户因此也要问。付款对方有 4 个以上的仍认作一本：两个账户若这样完全同步，原件里没有能区分它们的内容 |
| 一张表把两个号码的行写得一样，编号看着是银行逐笔发的，但本案第三个本方号码有一行写着同一个编号，金额或余额却不同 | 这个编号是批次号，不算依据；没有别的依据就各计 | 问（2026-12-29）。那一行隔几天都算：一批可能周五扣两户、周一扣第三户。只有加序号的两个号码共有几行、编号可能只是账户内的行号时，才只看相隔不超过一天的行：有的银行把每个账户的行从 1 起编号，同一个编号会在别的账户、别的日子出现，不说明是批次。同一批扣两笔同额贷款，每个账户每批只有一行，单看一个号码分不出来。反方向同金额的行是付款的另一头，没写余额的行也不算，都不说明是批次。案件里没有第三个账户写着这个编号的，原件看不出是批次，仍按编号认作一笔 |
| 两份表的本方号码可能是同一个号码的两种写法（只看写出的数字：去掉前面的零后相同，或较短的一个不少于 4 位、是另一个的开头或结尾；打码的看露出的数字；被表格软件写成科学计数的看还留着的数字；旁边的银行名、户名、括号、标点和币种不算），行的编号、日期、方向、金额相同，缺余额或余额相同 | 各计，两个号码不合并 | 逐笔问（2026-12-29，`account_keys.one_by_writing`）。编号可能按日或按柜员重复，真有两个账户只差前导零、只差后面的 -1 或 01，或同合一个掩码，所以只问不并；尾号四位的写法也只在编号相同的账户旁边问。户名写着两个人、币种不同、余额不同或编号不同的不问；一行可能属于几个账户时，与每个账户各问一次 |
| 同一个完整账号（至少 12 位）在两份表里分属两个主账号 | 有上面任一种依据（相同的编号，或时刻与余额相同）的，一次；没有依据的各计 | 没有依据的问（2026-12-29）。批次号、计数号不算依据。户名写着两个人的，不论编号和余额，各计并问。不足 12 位的账号（`00001`）是各客户自己的序号，不同主账号下从不合并 |
| 同一行并列写着账号和另一个主账号，另一份表把这笔只写在主账号下 | 各计，两个号码不合并 | 编号、日期、方向、金额相同，缺余额或余额相同的，逐笔问（2026-12-29） |
| 两个本方号码的行时刻、方向、金额相同，没有依据认作一本，分在两份表里或同在一张表里，不论写没写余额、余额为零还是始终不变、有没有编号 | 各计，两个号码不合并 | 两本账连着至少 3 行、至少 3 种金额写得一样，中间谁也没有多出的行，就把相同的行逐笔问（2026-12-29，`_copied_rows`）。同一单位给两个人发工资，两人之间各有自己的行，不问 |
| 两份表（时刻不同的，同一张表也算）的两个本方号码不论像不像，只有一两行相同，却写着银行发的同一个编号，方向、金额也相同，时刻相同或相差不到一天 | 各计，两个号码不合并 | 问（2026-12-29，`_one_number_under_two`）。第三个本方号码也写着这个编号的，可能是批次，不问；对方或余额不同的不问；时刻不同的，编号须在两份里都是银行逐笔发的 |
| 同一本方号码的两份导出，一份写明外币，另一份没有币种栏或币种格为空，两行除币种外每栏相同，并且：余额相同（不为零、不等于本笔金额，且行里有时刻或编号），或写着银行逐笔发的同一个编号，或两份在共同日期里的行全部逐一对上、至少 3 种金额 | 一次，计入写明的外币；没写币种的那一行也显示这个币种，并注明依据（2026-12-29，`app/assumed_currency.py`） | 不问 |
| 同上，但没有这些依据，或摘要不同、编号或余额只有一方写 | 各计 | 问，两份文件合为一个问题。余额不同，或编号是银行发的两个号码，是两笔，不问 |
| 同上，但还有第三份原件为同一行写明另一种币种 | 写明的各计，没写币种的不单独归入哪一份 | 问 |
| 两份原件（或一份原件的两行）各自写明不同币种 | 各计 | 不问 |
| 没写币种的那份里没有对应行的其他行 | 照旧按人民币计 | 同一份原件、同一本方号码只要有一行已按依据或答复与写明外币的行记作一笔（包括下一条里对方账本的行），整份原件合为一个币种问题；一行都没有的不问。已在别的待核组里的、与写明人民币的行记作一笔的不列入 |
| 付款方和收款方的账本不同，一本写明外币，另一本没写币种（2026-12-29，`lent_currencies`） | 没写币种的行按对方账本写明的币种参加[两侧账本同一笔](#流水字段口径)的比较：证明了的计一次，按写明的币种；待认定期间两行都计，也按这个币种显示并注明；答“两笔”以后回到人民币 | 与两本都写明该币种时相同 |
| 两个不同的本方号码，一份写明外币，一份没写币种，至少 3 种金额的行时刻、方向、金额、余额相同 | 各计，两个号码不合并 | 问，两份文件合为一个问题 |
| 两个本方号码至少有三行方向、金额、余额相同（三个不同的余额，为零的、等于本笔金额的不算），时刻相差不到一天；或时刻相同的行连着至少 3 行、3 种金额写得一样，而两份各写各的编号，至少一份是计数器或短号码 | 各计，两个号码不合并 | 逐笔问（2026-12-29，`_run_alike`）。两个编号都是银行逐笔发的、对方或户名是两个人的，不问 |
| 钱进了同一人的一个账户，同一秒又转到这个人的另一个账户：两笔收款的编号、时刻、金额、余额都可能相同 | 两笔 | 不问，两份时钟差几秒也一样（2026-12-29，`_not_passed_on`）：两行中有一行就是这笔转账：它写着另一个账户是对方，或没写对方而另一个账户记着转给它。两行写着同一个对方的，不论是谁，不算这种情形，照样问。同一张表里第二笔没写对方、同一秒而编号相同的，照 2026-12-26 裁定问 |
| 同一本方号码、同一时刻、方向和金额，两份都没写余额，一份只有编号没有对方，另一份只有对方没有编号，或一份两样都有、另一份都没有 | 各计 | 问，三份文件也一样（2026-12-29，`_number_or_party`）。同一份文件自己写的两行不因此问 |
| 要比对原件每一格才认得出是一本的两个号码，有一份原件缺失或读不出 | 此前比对过同样的行的，照那次的结果；没比对过的各计 | 各计的问（2026-12-29）。读不到原件不证明两份不同 |
| 两个不同的编号，表头是同一种、都是银行逐笔发的，或两个完整的不同对方 | 各计 | 照原规则。两份文件同一本方号码、同一时刻、金额和方向也相同，只有对方写成两个的，问（2026-12-29，`_two_named`）：一份可能写支付机构，另一份写商户。余额相同且会变动的一律问；没写余额、余额为零或从不变动的，两行都写到秒就问，只写日期或分钟的，两份文件在共同日期里有九成以上的行一致才问。两份都列有同额退回，而且按各自原表的顺序正好夹在这两行之间的，是两笔，不问。每份文件都列出两行的（批量付款）也不问。计数器、批次号和短号码（如一份写 11 位编号、另一份写 2 位行号）不证明是两笔，余额或时刻相同的照上面各行问（2026-12-29） |
| 两个不同的编号，表头不是同一种（一份写交易流水号，一份写凭证号或订单号），或有一边的表头不清楚 | 当作两边都没写编号：原来凭余额等认得出是一笔的照旧一次，其余各计 | 各计的问（2026-12-29，`same_side_pairs._two_of_a_kind`）。种类只看原件表头：交易流水号、银行流水号等是一种，凭证、传票是一种，订单是一种，核心流水号、只写“流水号”的和其余各自算一种。一份写了几种编号的，同种的互相比；银行流水号或核心流水号有一个相同，别的编号不同也不证明是两笔 |
| 两个本方号码的行，都没有余额，时刻不在同一秒（相差几十秒），编号没写或种类不同 | 各计 | 不问：两个本方号码先当两个账户，这里没有一项依据指向同一本。已知限制，2026-12-29 裁定 |

**加序号的号码**（`_related`、`_kin_book`，2026-12-29）。号码相近只用来找出可能是同一本账的两份，本身不证明。不靠它就能认定的照旧认定；要靠它的，以下五条全部符合才不问：

1. 两个号码分在两份表里。同一张表把两个都写出来，说明它们是两个账户。
2. 本案没有第三个同一主干的本方号码有流水（如“…”“…01”“…02”）。
3. 相同的行里至少 3 笔收、3 笔付，至少 5 种金额。计划只存，贷款只还，达不到。
4. 相同的行至少有 10 个不同的非零余额，较短一份在共同日期里的每一行都在另一份里。
5. 两份印的本方卡号没有一张相同的，不符合；一份没印卡号不影响。卡号相同也不算依据，一张卡下可以有几个账户。

**同一张表的两个号码**（`_listed`、`_own_book`、`written_as_one`，2026-12-29）。同一批次、同样的金额可以付给一个人的两个新账户，时刻、编号、余额全都相同，所以行写得一样不证明是一本。除了行够多、够齐，还要下列之一，否则逐行各计并问：

1. 流水的行或账户表写明两个号码是同一账户的卡号和账号，或同一账户的两张卡。一张卡写在两个账号旁边的不算。
2. 相同的行里，向 4 个以上对方付出 10 种以上不反复出现的金额，两份在每一笔旁都写了余额、余额相同并且随之变动：别人的一次批量付款造不出这样的付款。没有写余额、或余额不动的不算：单位可以把一次工资对半分在两个账户里付，人、金额、时刻全都一样，只有余额分得出来。
3. 相同的行里至少 3 笔收、3 笔付、5 种金额，并有 11 个不同的余额，这些余额不能只由金额推出：从零开始累加的、清零以后的、等于本笔金额的都不算。余额不动或没写余额的，这一条不成立。

第 2、3 条还都要求成批付出的以外付给 4 个以上对方（只有两三个员工的单位，每月换一个钟点从两个账户各付一半工资，不成批，钟点也够），并且付款合起来落在至少 5 个不同的钟点、至少 3 天（`_hours_paid`，2026-12-29）；一天只付一笔的也算，付完余额是 0 的也算。同一对方反复出现 3 次以上的同一金额不算钟点；付完总回到同一个余额的，像日终归集，除非这样付给了 4 个以上对方，也不算。没写时刻的，零点也算没写，不算钟点。工资对半分在两个账户里付，两边又各收到一半的拨款，每一行的余额也会相同，还是两份钱。成批付出的款因此不看，也不算钟点：前后相隔不过 10 分钟、连着付给 3 个以上对方的几笔算一批（`_singly`）。达不到的各计并逐笔问，代价是只在固定钟点付款、几乎只收不付、或几乎都没写时刻的一本账也要问。两份文件各写一个号码的更严，须至少 3 天里一天有几个这样的钟点（`_own_hours`）：行数不多而整本都在另一份里的，须有这些钟点；行数很多而一半以上是成批付出的，另须有单独付给 4 个以上对方的 10 种金额，或这些钟点。

4. 银行自己的流水号（`_own_serials`，2026-12-29）：表头写明是银行的号（交易流水号、银行流水号、核心流水号等；只写“流水号”、凭证号、订单号、业务参考号的不算），相同的行里成批付出的以外，至少有付给 4 个以上对方、分布在 3 天以上的付款，每一笔的号码在两边都只写在这一行上、不是计数器、日期或批次号；两个号码的行一行不差，收款也在内，没有哪一边多出一行，也没有缺时间或方向的行；其中至少有一笔带银行流水号的收款来自别人，即对方户名写明，而且不会是本方户名的另一种写法，也不是银行或过渡户。流水没有写本方户名的，取账户表给这两个号码写的户名；账户表也没有的，不成立。两边都没写号码的行不碍事，也不证明什么。这一条不看钟点和余额，其余条件照旧。单位的程序给一笔货款或工资的两半写同一个凭证号、参考号，银行给两笔付款两个号，所以只认银行的号。还看不出来的只剩一种：两个账户的每次付款都由银行一次指令对半分、只给一个流水号，而且每一笔收款，连别人付来的在内，也都对半分、同一流水号入两个账户。

编号只有几位、是计数器或批次号、或没写的，本身什么也不证明；但两个号码下的行逐行全同、谁也没有自己的行，每行都写了余额而且从第一行接到最后一行（有几个币种的，各币种分别接），有 11 个以上不同的余额，又符合上面第 1 至 3 条之一的，同样认作一本（2026-12-29，`_whole_listing`）。缺一样就各计并问：多出一行、有一行接不上、有一行没写余额，都算缺。

**一张表里几乎逐行相同的两个号码，只问一次**（`same_side_pairs._alike_listed`、`_together`，2026-12-29）。两边各有九成以上的行（重复出现的也计）与对方除本方号码外全同，又没有两行只差在两个不同的流水号上（只差整一天、余额也相同的两行，一份写付款那天、一份写记账那天，算同一行），而且没有证据认作一本的，用户在任何一行上答“同一笔”或“不是同一笔”，两边出现次数相同的相同行全部照此计；一行在两边各出现两次的也一样，同一边的两行算不算一笔仍另问；在其中任何一行上撤回，这些行全部恢复待认定。追踪核对在每一对下写明是哪两个号码、这一次认定用于多少行。只有一边有的行、两边出现次数不同的行不受影响，自己有问题的仍各自问。不到九成的、写在两份文件里的，仍逐笔问。三个号码的，第一与第二、第一与第三都答了“同一笔”，第二与第三随之认定；撤回其中一次，只恢复那一次用于的行和由它连带的行。

**两份文件的编号种类或对方不同，也只问一次**（`_alike_by_kind`，2026-12-29）。两份文件（各取一个本方号码）在共同日期里各有九成以上的行，两份都列出（同一笔），或与对方一行对一行、金额方向相同、只因编号种类不同或对方写成两个而待认定的，一次认定或撤回用于全部这样待认定的行，待核里写明多少行、共多少金额；没有写对方（或写成掩码）的一份不参加比对，既不说明相同也不说明不同；两份都列出的行只用来算九成，不受认定影响。一行可能对应两行的、不到九成的，仍逐笔问。

**一次认定只定当时列出的那几对**（`_together`，2026-12-30 协调者裁定）。这一次用于多少行，就按原行逐对各存一条认定；以后导入的文件带来新的一对，照样待认定，不受先前的认定影响；撤回其中任何一对，同一次存下的全部撤回。先前已另行认定的一对不变。

**留给下一版：开户和销户日期**（2026-12-29，没有实现）。账户表给一个账户列出历次换过的每张卡时，某个号码的开户日期晚于它名下最后一行，或销户日期早于第一行，这个号码就付不出这些款，两个号码是一本账，工资对半分的也不例外。现在导入只保留账户表每行的账号、卡号、银行、户名和币种，不保留日期和证件号码。两种做法：导入时存下来，要改登记格式和案件包校验，并让所有案件重读一次；或比较账户时只对逐行全同而没有别的证据的两个号码回读账户表原件，读不到就照旧问。还没有弄清的一点：银行补发、重开账户时会不会沿用原号码而写新的开户日期。若会，它以前自己付的款也都早于“开户”，对半分的一半就会丢。做之前先查账户表里有没有号码在开户日期之前有自己的、与别的号码不同的行；还要排除日期没写或是占位值（1900、9999）、日期恰是首行或末行当天、户名不同的。

**原件里看不出来的几种情形**（2026-12-29 逐条试过，写明以便核对）：

- 两个账户完全同步：几十行里向 4 个以上对方在同样的时刻收付同样的金额，每行余额也相同；或号码只差序号、各在一份表里、有收有付、从第一行起余额就相同：认作一本，不问。最不罕见的一种：同一单位逐月给一个人的两个账户发同样的工资、扣同样的月费，每月金额都变，流水又从开户以后很久才开始。成批付给 3 个以上对方的不在此列，照问。
- 反过来，两个本方号码只有一两行相同，或相同的行金额都一样，又没有共同的编号，也没有随之变动的相同余额：各计，不问，可能多计。同一单位给两个人发的钱也是这样，原件里分不出来。
- 一份文件里有七行批次号、对方、金额都相同，时刻只写到分钟，没有余额：认作一笔，少计，不问。
- 两个互不相干的本方号码，两份的时刻不同（差几十秒、一份只写日期或只写记账时间），没有银行发的共同编号，也没有随之变动的相同余额：各计，不问，可能多计。只写到分钟而其余连着相同的照样问。
- 同一本方号码，两份的时刻相差 15 分钟以上，同样既没有共同编号也没有变动的余额：各计，不问，可能多计。
- 从同一本账按条件筛出的一份，与另一份号码不同，相同的行之间缺着别的行，又没有共同编号和变动的余额：各计，不问，可能多计；原件里没有内容说明是同一本。
- 同一号码的两种写法，两份都没有余额，也没有相同的编号：各计，不问，可能多计。

摘要、备注和时刻的写法从不决定是一笔还是两笔。分得开的只是写得矛盾的那几行：同一张表列在一起的行仍只计一次，所以两份导出之间一个没答的问题只多出一笔。回答了一个本方号码下的一对，另一个号码下的同一对随之了结（收支方向被别的文件推翻的那一行除外，照样问），再作相反的回答会被拒绝并指出已有的那项认定。回答之后、账本重读完之前，沿用原来的读法，不会暂时按原件逐行计数。同一本方号码下，一份只写日期、另一份写到秒而整本又对不上的，仍按 2026-12-26 裁定各计并问。三份导出把同一笔分别写到日、分、秒，当天又退回并再付一次的，三行都会被问到：先问同一分钟的两行，余下的一行再接在其中一行旁边问，前提是它所在的文件在已问的这几行里还没有一行。两个互不相干的号码之间，记账日相差一天以上的行、以及手续费只在一份里单列的那几行，不会被问到；同一本账其余相同的行照问。

### 两本账写得不一样的同一笔

一笔付款两边都有账，而两边写的金额或对方不一样时，两侧规则读不出它们相关，以前两行都计入、也不提示。自 `ledger-mirror-pairs-v71`（`app/mirror_unequal.py`）起，下列各种都列入同笔待核，答复之前两行照计。依据只取原件写明的数字，按精确小数核对；程序不推算原件没写的数。

| 情形 | 问的条件 |
| --- | --- |
| 手续费含在付款里 | 两行互写对方账号、币种相同，收款不早于付款且在 3 天内；付款减收款恰等于其中一行所印的手续费（单列一栏或写在摘要里） |
| 换汇 | 两行互写对方账号、币种不同，3 天内；其中一行印有汇率，金额乘或除以它（或按每 100 单位）等于另一金额，误差不超过得数币种的一个最小单位 |
| 分几笔到账或分几笔付出 | 两行互写对方账号，3 天内，摘要写有同一批次号（至少 8 位、其中 6 位数字）；几笔之和等于那一笔，或都标明第几／共几笔而合计不超过它 |
| 一行代发多笔 | 付款行没写对方账号，摘要写明共几笔（几人）；收款行写着付款账号，1 天内，条数不超过所写笔数，合计不超过付款 |
| 经支付公司 | 金额、币种相同，3 天内，两行写有同一订单号（至少 10 位、其中 6 位数字；日期、时刻、手机号、证件号、本案的账号卡号不算，配着三个以上不同金额的是商户号或合同号，也不算）；没有写着本案第三本账的 |
| 对方两栏都空 | 金额、币种相同，相差不超过 2 分钟（只写日期的须同日）；两行摘要都写了对方的户名，或对方账号的末四位以上；只有一边写的不问 |
| 收款少一点，原件没写原因 | 自 `ledger-mirror-pairs-v78`：两行都写着对方的完整账号（不是只写户名，也没有打码）、币种相同，收款比付款少，差额不超过 50 或付款的 1%（取大的），收款不早于付款且在 24 小时内；又没有别的手续费、汇率或批次号对得上。时刻相差不超过 2 分钟、10 分钟内没有别的可能的，一对一问；其余几条互相都可能的合为一组问。问题里写明差额没有原因 |

最后一种只问，从不据此合并。只是金额相同、没有共同编号的也不问。已按规则或答复合并的、已在别的待核组里的、写明冲正的行不再参加，所以这里不会改动任何已有的认定。一行已在别的待核组里，又可能与第三行是上述各种之一的，先问前一个，答了再问后一个；在那之前第三行同样加黄点（点开的是前一个问题），金额和笔数列入待认定（`mirror_waiting`，自 `ledger-mirror-pairs-v77`）。手续费和汇率单列一栏时，由导入记在原行的登记里（`printed_figures`）；旧案的原件重读之后才有，在那之前只看摘要。

同侧待核中，甲与乙、乙与丙都可能是同一笔时，若两次认定可同时成立，不能仅因没有直接询问甲与丙，就在已确认金额里把它们计作两笔。即使筛选结果只展示甲与丙也一样。若原件已证明两笔不同，或用户已明确认定两笔不同，则保留这项区别。此处只计算已确认下限与待核部分，不新增待核问题，不改变原始流水和记账结果。撤回认定后按当前依据重算。

为避免查看已确认金额时重新扫描全案，生成同侧待核组时可以一并记录本组未直接提问的行对是否可能重合（`same_side_groups.amount_links`）。这是由当前原件和认定推导的只读提示，不进入案件包、原始记录或用户答复。提示须与版本、案件、组、待核行对和保存的判断位一致；缺失、损坏、折计改变或存在须复查的另一侧认定时，重新计算。旧库缺列时只补空列；不因加速自动补做决定。

待认定的金额（`app/confirmed_totals.py`）只取两边都写了的部分：付 1,005.00、收 1,000.00 的一对，待认定 1,000.00，已确认 1,005.00，因为付款账户无论怎么答都付出了 1,005.00。收款账户自己的收入里，待认定的是付款行的 1,005.00，已确认 1,000.00。两种币种的一对，两边金额各按自己的币种计，无论怎么答都不变，所以都是已确认，待认定的只是笔数。笔数上，会少掉的总是付款行，一条收款覆盖几条付款就可能少几笔：分两笔付出、一笔到账的，待认定 2 笔。

待认定的笔数按原有流水的身份计算。比如付 2,163.23、只见一笔收款 721.07，确认 1 笔、2,163.23，待认定 1 笔、721.07。答“同一笔”后才把付款方剩余的 1,442.16 作为另一笔支出计入。不能预先把这笔余款算成已确认的第二笔。收款账户自己的收入只确认 721.07。

重读有疑问时，分别核算原行保留和不再成立的情形。多笔付款可能对应同一条收款时，每条只能使用一次。已登记但须等另一个问题答复后才可询问的对应，也会影响已确认的下限，提前计入考量不会生成新认定。笔数和金额各自取有依据的下限，不把两个互斥的答案同时扣减。

答“同一笔”以后（`covered_payments`，随同笔认定重算，不随包）：收款各行照原额计；付款行只计所选范围内的收款没有覆盖的部分，单看付款账本时仍是原额，单看收款账本时只有收款。

| 情形 | 付款 | 收款 | 两行都在所选范围内时 |
| --- | --- | --- | --- |
| 手续费 | 1,005.00 | 1,000.00 | 1 笔，1,005.00；其中 1,000.00 在两个账户之间，5.00 只计为付款方的费用，收款方只收到 1,000.00 |
| 分几笔到账，齐全 | 2,163.23 | 721.07、1,442.16 | 2 笔，2,163.23 |
| 代发共 3 笔，案内只有一条收款 | 17,882.05 | 5,000.05 | 2 笔，17,882.05；余下 12,882.00 仍是付款方的另一笔支出 |
| 换汇 | 美元 3,499.00 | 人民币 25,276.78 | 1 笔，两种币种各计原额 |

手续费的一对，问的时候待认定的是 1 笔、1,000.00；答“同一笔”以后少的正是这 1 笔、1,000.00。手续费、换汇和没写原因的差额一次答一对（没写原因的差额不叫手续费，画布上列为付款方的“无对手方支出”）；分笔和代发整组答，几条合起来超过那一笔的不能答“同一笔”。这类认定只由用户作出，可以撤回，随案件包保存；收款撤回后付款行恢复计入相应部分。原行、流水列表和追踪、本金分析里各本账自己的金额都不变。

限度：本方付给支付公司，几分钟后同一家公司又付给本案另一个账户的，是两个账户各自真实的一收一付，不是重复，两笔都计入，也不问；钱是否经这家公司从一户到了另一户，这里不显示。只有两行写着同一订单号的才按上表问。

### 升级重读中仍须核对的金额

升级重读发现旧账中某笔可能不再计入时，保留原登记及回执。按原件成员、物理行和流水依据核对对应关系。另一处新增一笔不能抵消这里少一笔。无法核实的部分与已确认合计分别列出，用户核对后才按新结果重算。

同一笔写为付款 1,005 元、收款 1,000 元，有依据认定为一笔时，手续费或差额不另算一笔。付款的原件待核、收款仍有依据时，笔数仍为一笔，已确认 1,000 元，另有 5 元待认定。两端都失去依据时，这一笔最多撤下一次。不同币种的金额分别保留，合计笔数不按币种内笔数相加。收支一侧仍有疑问，不将原始收支差额标成已确认。

## 交易时间与记账时间

新表格规则 v33/v34/v35、归档规则 v24/v25/v26 按明确列名区分交易时间与记账时间。两列同时存在时，资金流水只使用交易时间，记账时间另存来源依据；只有记账时间的记录保留原值与角色并列为待核对，不将其冒作交易时间；普通单文件表格在结构读法 `table-structure-reading-v1` 下，表头只有记账（入账、会计、受理、处理）时间列、没有交易时间列时，按维护者裁定 P1 取其日期作交易时间（有交易时间列的表中个别行交易时间空白的，仍待核），精度为“可能只有日期”，原值与角色照常保留，见[普通表格的结构读法](automatic-import.md#普通表格的结构读法)。来源详情显示两类原值及所在列。旧版会话和来源按已登记的解析版本保留原解释，不自动重放或改写。

表格 v36/v37/v38、归档 v27/v28/v29 接纳带合法 ISO 显式偏移的资金记录。`flows.trade_time` 保留来源壁钟，另存 `trade_time_utc`、`trade_time_original`、`trade_time_offset`；旧库新增列为空，旧会话与回执不重解释。API 的 `trade_time` 对有区记录返回来源原文，另给壁钟、UTC、偏移和 `trade_time_basis`。来源详情保留原列、原文和微秒；非法或未知偏移不形成资金流水。

金额与成员身份不依赖共同时间轴。边明细与 Excel「追踪流水」「原始账簿观察」用同一行序（同一时刻再按流水 ID 的数值大小，前端按位数再按字符串比较，不转 Number）：有区记录按完整 UTC 瞬间（含微秒）升序，其后是未标时区记录按来源壁钟升序，最后是无时间记录；两种口径不交错，不以显示文本或设备时区作排序键，原报时间照旧显示。有区记录在 UTC 内比较，未标时区记录仅保留无区壁钟；二者混用时不声明绝对先后。无偏移筛选边界按来源壁钟日期，显式偏移边界按 UTC 且仅选有区记录；结束日期包含最后一微秒。不依据设备时区转换。混合画布可按来源壁钟筛选，但不提供共同绝对时间播放；两侧账本同一笔折叠（含用户认定“同一笔”）只合并笔数与金额，时间口径仍按所选范围内全部原始观察判定，一侧有区一侧无区时时间研判与连线均为 `mixed`、无共同起止时刻和播放点；快进快出与环路分时间依据计算，上下文和本金台账在跨依据时保留未知。同瞬间不证明同笔或先后，仍需既有强事件关联和共享账簿过账顺序证据。一张工作表放不下时续写到「追踪流水(2)」等表，表头重复；超过单格 32,767 字的内容在原格保留开头，全文分段列在「超长内容」（`app/workbook_export.py`），全文不丢失；XML 写不下的控制字符按格式规定写成 `_xHHHH_`，电子表格打开即还原。

同一强事件参考的双端资料，若仅因有区与无区时间缺少共同依据，记为 `unknown / time_basis_incomparable`，不当作已证矛盾。两份原始过账与余额仍保留；两份同时参与普通累计时分别保留来源记录数和按币种原金额合计，不声称已确认同笔；事件笔数与金额仍在`funds`中保留范围；单份明确命中UTC窗口时保留该份已知过账金额。双方明确UTC瞬间不同仍记为冲突，不能确认同笔。

时间窗口和播放使用 `summary.transactions` 显示与普通列表、节点、边相同的所选笔数和按币种金额，已确认双方同笔仅计一次。`funds` 的事件可行范围另行保留，不能据该范围抹去已知所选过账事实，也不把所选过账额声称为实际本金归属。

案件包须完整保留并验证已有的交易时间原文、壁钟、偏移与 UTC；无区记录保留原壁钟，不补时区。格式选择及 1–8 兼容以[案件包格式与兼容](import-lifecycle.md#案件包格式与兼容)为准。格式 1–6 保持原时间列与历史解释，不自动重放旧表格规则 v33–v35 及归档规则 v24–v26 曾拒绝的记录。

不带时区偏移的 `00:00:00` 一律按可能只写日期（`date_or_midnight`）处理，不论 CSV、XLSX、XLS，文字格还是日期时间格，也不看同列其他行：零点多为丢失了时分秒、补不回来，零点整秒的真实交易极少；按时刻未知处理只推迟到当日结束计入，不会错计金额。这只管计算，显示另看原格（`time_precision.written_midnights`）：一笔自己的时刻格写着 00:00:00，同一张表同一列又有按其他时刻读入的行，屏幕、追踪工作簿、分析报告和画布连线就照原件写 00:00:00；整列都写 00:00:00 的仍只写日期，案件、账户和简报的起止时间也只写日期。时间播放、两侧账本同一笔（这类记录走同日规则配对，覆盖期首末日登记为待裁判组，不按 120 秒规则静默分计）、条件本金的边界日、复核精度与路径逐跳精度读同一结果；来源说明写“上一笔交易已被拒绝”等指向前笔时，说明所在行写零点或只写日期的，按整日界定该行：同日其他记录都可能在它之前、不能排除为所指前笔而留待核，次日零点起的记录才确定在它之后、照常计入。账户前后流水与批量追踪、导入辅助的余额衔接见证页、原报时钟读数（`recorded-clock` 对这类零点报 `reason=date_only`、`trade_time_precision=date_or_midnight`）以及 2+1 试用的账内相邻判断和账内时钟名次同样按整日看待这类零点：它与同日记录的先后只由同一账簿的记账顺序判定，不以存储的零点作证据。追踪核对卡里“原表记载的下一笔出账”（统一反馈表 CSV 与工作簿、32 列与 39 列银行反馈、2+1 试用的本方出账与账面去向；2+1 试用的所选记账先后上界同样不给出）同样按整日看待：与只写日期或零点的记录同日的出账先后不明，不认定“严格在后”或“首笔”，也不据此写“未见后续出账”，卡片写明“有只写日期或零点的出账与所选入账或其他出账同日，先后不明”（或所选入账本身只写日期或零点）；其他日期照常按日期比较，前一日的零点在所选入账之前，次日的零点在它之后。全案分析的回流环路按每笔记录的时间精度给出跨度区间（只写日期或零点的记录可在当日任何时刻；跨度是环上全部记录最晚可能时刻与最早可能时刻之差，不再是末笔减首笔，按时序走完、每笔只有一条原行的精确环两者相同；同一笔两侧账本各有原行时，跨度按全部原行计，结果可能与旧算法不同）：最长跨度不超过时限的计入环路，最短跨度已超出时限的不是环路，介于两者之间的单列为“可能成环（时刻未知）”，不计入环路数，列出时不报告“未发现”；环路结果因此变化，分析修订策略升为 `source-evidence-analysis-v17-mirror-pairs-v14`（与两侧账本同一笔 v15 的改动合并后为 `source-evidence-analysis-v18-mirror-pairs-v15`）。带时区偏移的原格是绝对时刻，不受此限；偏移不写冒号（+0800）的同样是绝对时刻。2024年01月05日 00时00分00秒、20240105 00:00:00 等普通写法（见[自动导入](automatic-import.md)）按同一规则读，只写日期的 d/m/yyyy 原格读作日期。导入保留的时间原格（`source_time_evidence`）区分只写日期和写了时刻：新导入时，只显示日期的 XLSX 日期格按显示记为该日期（不论格式码大小写，如 `YYYY-MM-DD`、`DD/MM/YYYY`），只有这样的原行标为 `source-time-roles-v2`，其余原行仍为 v1，读法相同；升级前的 `source-time-roles-v1` 把这种 XLSX 日期格记成零点文字，同样读为可能只写日期，不追溯改写旧原行，撤回旧批次并重新上传后按新记录读。两侧账本同一笔的规则版本号随此读法升级，旧库启动时按案件重算已存的同笔折叠（含逐对认定前写入的多成员“同一批”裁决所依的配对），结果有变的案件换新分析修订。两种版本都可随案件包往返；不含这类日期格的普通 CSV 等导入仍可在旧版恢复，含 v2 原行的案件包不能在旧版恢复，旧版校验会以“来源时间依据无效”拒绝。

“业务时间”“时间”“date”等通用表头保留既有兼容解释，新增依据标记为来源角色未明确，不声明其为交易完成或记账时刻。已有明确完整交易时刻时，异值通用时间不覆盖它；两个明确交易时刻相互矛盾仍待核对。完整原生28列中，只有主交易号、凭证类型、凭证号同时提供有效非空值，才按各自角色校验编号；旧规则保持原解释，零元不形成资金事实。

有明确的完整交易时刻时，独立的业务、记账、打印时刻不能补给这笔交易秒数或者时区。即使业务时间的时分和交易时间相同，也要按交易时间原格写明的精度核对。列名和原单元格仍可回查。只写 10:00 的交易覆盖该分钟，不能把 10:00:01 的另一笔先排除再计算再次付款。原表明写零点但未注明时区的，展示时保留原文，按时段计算时仍不认作已证实的零点。

原备注/说明列逐字声明“本文件交易时间表示受理时间，不是交易完成时间或记账时间。”时，新表格规则仅将带此声明的本行列为时间角色待核对，并保留声明和原值，不据此覆盖其他行、工作表、机构或案件，不将该用户可写备注说成平台码表。其他自由文本不作自动时间角色推断；历史固定反馈规则不因此重写。


## 负额与零额的来源记账

维护者 2026-12-04 口径（D4、D6）：负数金额不是问题数据，负号表示本方付出、正号表示本方收到，金额取绝对值。表格的收付方向按[自动导入](automatic-import.md#收付方向的统一先后d4)的统一先后认定；认定后的负数行是普通资金流水，计入统计、画布、追踪和两侧账本同一笔，原带符号原格保留在回执的 `source_signed_amount` 和来源记账的 `signed_amount`。

规则与 2+1 都未认定方向的行不计入资金统计：有收付标志时仍按来源标注方向保留为无金额的来源记账观察（资金影响未确定），画布上画无金额的来源关系线并在线中点打小黄点；回执带待决问题 `amount_sign_question`。列表及 Excel 的来源记账原值不可直接与有效交易相加认定资金总额。零额贡献为零；已有严格冲正配对仍排除双方重复资金，普通表格配成一对冲正（D6）的两行都不计入，原行可回查；没有写明冲正、撤销、冲销、抹账的行不是冲正，流水号相同、负号、余额一去一回都不作数，两行都计入；只写冲账的，余额回到原数或与原交易同号才与原交易配成一对，否则照常计入（见[自动导入](automatic-import.md#冲正的统一识别与标记f69)）；完整 32 列银行反馈无论单文件还是压缩包、目录上传都先走严格配对，计入的金额一致。严格配对证明不了的冲正行，按 D6 找原交易；仍找不到的照常计入，并标明“可能为冲正，未能证明”，导出写明条数。

同一行另写入账金额与入账币种的（如外币消费按人民币入账），资金统计按入账金额和入账币种计一次；交易金额与交易币种作为原件依据留在回执、可回溯，不按币种另计一笔。表里写了入账币种（或账户币种）的按表里，没有的按人民币，交易币种写法认不出的待定。额度变动（冻结、解冻、止付、预授权冻结等）、没有发生的交易（交易关闭、已撤销、未支付等）和受理回执不计入资金统计，原行可回查；余额链证明余额确实按金额变动的额度变动照常计入。

本方余额差只展示同条明确前后余额的差，或同来源成员、表头区域、账号、卡号、币种及可比时间依据中唯一前一条的客观差值；按来源时间排序，与文件行序无关。缺值、无法定位的来源记录、同刻歧义或混合时间依据保留未确定。该差值恰为 ±金额时可按 D4 第 4 步定未写明或互相矛盾的方向；写明且一致的方向不被它推翻，只记断点。它不证明跨账户净流量、结算成功或某笔原交易抵销。

旧版本已完成的案件及回执不自动重放。仅重开旧案不会将旧的负额审计记录补成常规流水；须撤回原导入后按同一原件重新上传，按新读法入账（重传不会被记为字段冲突，见 `tests/test_amount_direction_rules.py`）。旧回执保留原有解释。相同来源成员完整哈希、路径、源行及事实一致时共享来源观察；金额或编号相同不构成去重依据。


## 余额链

`balance-chain-v1`（`app/balance_chain.py`，维护者 2026-12-04 裁定 D4）判断普通余额能否当作交易后账面余额。只有普通余额词表里的表头参与：余额、账户余额、合约账户余额、交易余额、交易后余额、账面余额、联机余额、当前余额、结存余额、本次余额、Balance、Ledger Balance、Book Balance、Current Balance、Running Balance 等（可去掉末尾的单位括号，如“余额(元)”）。词表外的一律不参与，可用余额一类（可用、可支取、可使用、可提现、可动用、Available、Avl、Usable）和日终余额等其他余额都在此列；导入时与分析时同样判断，手工映射也一样，映射的值照常保存和显示。同一来源成员内同一本方账号（按原始账号比较）、同一币种的行按物理行序排列，相邻两行“上一行余额 ± 本行金额 ＝ 本行余额”成立即闭合。相邻两行时钟与行序相反时不闭合；只写日期的行（含不带时区的 `00:00:00`，导入与分析用同一条判断）只按日期比较，一个区段内按记账先后排列时，后一行的确定时刻早于已见的确定时刻即在此断开；同一段两种行序都能读时，只有两种读法都断开的地方才算断点，断点因此与区段取哪个方向无关。

没有成为交易的数据行（待决、读不懂的金额或时间、没走到逐行解释的行）照样占住自己的位置。冲正也在原位断开，与载体无关（ZIP、目录或单表一样）：冲正的识别全项目只有一处，即金额符号读法（`table_amount_sign`，S0；词表、“是否冲正”标志栏、占位流水号排除、摘要里的原交易流水号、没有流水号时按同账号同金额余额一去一回找原交易，都在那里），它在记录上写明冲正类：冲正行、被冲正的原交易、定不了原交易时紧挨冲正行且金额相等的缺方向行（`reversal_role`），以及配成对（含未证明的一对）的两行（`reversal_pair_row`、`possible_reversal_pair`）。余额链只读这些标记（`table_amount_sign.reversal_marks`）：导入时这类记录都在自己账号的余额链里原位断开、从不由余额链定方向或分值。导入后核对余额是否接得上时，只有已证实的一对和取消行断开；未证实的标记不断链，该行按自己的方向、金额和余额留在原位。因此这条余额链不经冲正对证明任何行，被冲正的原交易即使没写方向也留待决。没写方向的普通行另由整本余额重建（`app/ledger_sequences.py`，代次 49 起）判断：冲正把余额准确退回、这一行与前后余额两头都接得上且只有一种走向的，按余额定方向并计入；余额退不回、没写余额，或只有一头接得上的，仍在冲正处断开，留待决。该读法合入（F69）之前没有记录带这些标记，余额链此时不在冲正处断开；本版本之前导入的来源也没有这些标记，登记了读法后由升级重读（F44）补上。余额链定值的行（来源没写方向或写过两位小数，靠余额链定方向或分值）从不充当冲正对的原交易或前序余额见证，冲正对随之留待决（`cancellation_witness_untrusted` 等）；冲正配对在预览时就做一遍与提交相同的证明检查，提交时通不过的配对预览时就不成立，不会出现预览通过、提交才失败。单表不做冲正配对（原有差异，F65），其原交易照常计入。取消行不计入统计，原行照常可见。读得出本方账号和币种的，进入该账号自己的序列：读得出金额就按 ±金额 参与比较，但它自己的方向与金额从不由余额链认定；读不出本方账号或币种的，在本成员所有序列的该位置断开；只要读得出账号，即使余额或金额空着，也只断自己账号的序列（回执记下账号摘要）。上一行没有变动可比（无金额或读不出）的相接一律不闭合，所以这类行只断开、从不充当证明的起点。导入时把这些事实（原始本方账号的摘要、币种、金额、余额；回执不抄写账号本身，摘要使用独立于余额链策略版本的常量）记入该行回执的 `balance_chain_row`，第一遍记下的事实第二遍原样沿用，分析时读同一份事实、按同一摘要比较，导入与分析看到的一样；读不懂的金额记为未知，不当作零。零额行按零变动参与。

每个闭合区段各自成立（D4：断点两侧各自成立）：区段内有只按正序闭合的相邻行，就按正序定记账先后；只按倒序闭合的，就按倒序；区段内相邻行都两种行序都闭合（如同秒等额一收一付），或两种只单向闭合的相邻行并存，这一段不定序、不认余额种类，也不定方向。闭合区段里的余额视为本笔交易后账面余额，行序视为记账先后；首笔可反推紧邻前余额。方向或金额与记账先后用同一道门槛：物理相邻、同账号同币种、同一区段、到分恰好只按一个方向闭合、不违背时钟的一段相接，就证明后一行（区段首笔不证明）。区段已定向时，本行自己两侧的相接即使两种行序都闭合，也由区段方向读出本行变动：另一种读法需要隐藏行巧合到反方向两倍金额，已接受。剩余风险已知并接受：筛选导出隐去的行恰好净额为反方向两倍金额、到分相同时，一段相接会看似闭合（“一段精确相接；接受隐藏行巧合”）；收入／支出分列且标志一致的方向从不被推翻（D4 第 6 步）；单列金额的收付标志与本账户余额相反时，按[标志与余额相反](automatic-import.md#标志与余额相反)办理。断开处的金额照常计入，只记断点（分析读取中的 `chain_break`，本金评估列在 `chain_breaks`）。行序只在一个闭合区段内排同秒或同日的记录，不跨断点、不跨区段，也不在区段外按时钟给只写日期的记录排序。

导入期的本方身份同类列警报（I1，`identity_complement`）只读调用同一个 `balance_chain.analyse`：按本方账号分组（本成员内 F15 拼写键相同归一，任何档的卡在本成员内只对应一个账号时归该账号；没有拼写键的按原文）与整表不分组各算一次闭合行占比，整表至少闭合一半且比分组高 0.2 以上时整表计入行打点 `identity_balance_question`，不改方向、金额、记账先后，也不扣住任何行；分析期的余额链仍按每行的本方账号原值分流，不把同一账户的卡号流与账号流合并（已知限制）。

余额链读的是存款类账簿（余额随入账上升）。信用卡、贷记卡等负债类账簿方向相反：来源标记 `source_book_kind=liability`（F53，S0）的行在导入期和分析期的余额链上都在原位断开，不交给余额链定方向；金额符号读法自己的余额步骤按负债翻转。两侧账本互证（v40）另有一处按欠款读：表头或表头前说明已写明是信用卡等欠款账（即带上述标记），且这本账全部来源的每一行按原件时刻都能以“付出使余额上升、收入使余额下降”逐行相接时，该账的余额按欠款额核证，还款使欠款减少，因此储蓄账户还信用卡的两行可以凭两侧余额闭合折成一笔。写成存款额（欠款为负数）的照旧按存款读。下列账不作认定，余额照旧不作依据：有缺口，或有无时刻、无余额、方向未定的行；前后写法不一；有时刻、金额、方向、余额全同的两行；不论时刻先后，按存款读也可能相接（含恰缺一行）。最后一条还须由方向写得明确的行单独满足：凭余额或整表读法定出方向的行不能反过来作证，“利息”的正负号两种账都可能这样写，也不算。只有正负号、没有收付标志的账单，另须表名本身就是信用卡账单（来源留存 `source_book_named_by`；只提到信用卡或还款的不算，准贷记卡的表名目前也不留存、只会少折并照旧待认定，此前导入的重读后才有），且至少两行写明消费、取现、年费或手续费。其余互证条件不变。v48 起，双方互写、成组、成串核对和“两本账都缺行”这几处也按同一认定读：已证明是欠款账的按欠款接余额，未证明的不凭名称改读。追踪和 2+1 核证不使用这种读法。

金额符号读法第 4 步（`table_amount_sign`，读法 v4）用同一个 `balance_chain.analyse`：每个表区、本方账号、卡号、币种按原表物理行序，每行按收、付两种可能提供。冲正类在原位断开：成对的两行、冲正行及其可能的原交易——原表行序上相邻、等额且没写方向的行，同账簿同流水号同金额的行（中间隔着别的行也一样）。成对中写明方向的普通行只按已证方向留在链上。没有可能原交易的冲正行像普通行一样读。冲正行另有一条**只读自己的变动**：紧前一行的余额可读、记账时间严格更早（不含只写日期、同一时刻），动账效力已知（不是冻结、预授权等状态未定的行），且该行不是它可能的原交易（等额又没定方向）时，冲正行按两者余额差恰为 ±金额读出自己的收付；这一步不给前一行定方向，也不越过冲正行往后连。因此同一张表带时刻与只写日期读法不同：只写日期时没有严格更早的行，冲正行不按这一步计入（例：原交易隔一行后被冲正，带时刻时冲正行按中间行的余额计入，合计 22.00；只写日期时冲正行待定，合计 12.00）。冲正与原交易的余额配对（F69）取紧前一行与再前一行：冲正行所在区段已由余额链定向时，只按证明的记账先后取，冲正行是区段首笔（文件首行或紧跟断点）就不配对、照旧打点或待定，不再倒读到链已证明排在它之后的行；同一时刻只表示先后未知，不表示任意两行相邻，只有余额链放不进区段的冲正行（区段未定向，或它在断点里）才按原表行序正读（前一行、再前一行）与倒读（同一时刻内的后一行、再后一行）各试一次，恰有一行相符才配对，否则冲正行不配对、照旧打点；冲正行有余额链证明的变动时按证明的方向判断是否与原交易方向相反，不按符号默认。

残余风险：余额栏实为交易前余额的版式里，冲正行紧跟在等额原交易后时，“只读自己的变动”可能把它读反（单环节证明，已接受）；表头写明交易前余额的版式不进余额链。

收付标志与余额相反（[办法](automatic-import.md#标志与余额相反)）另有三处残余风险，都是漏行后的表与真写反的表数据完全相同，只看余额分不开：付出都写正数的账里，单有一笔真实付出误写负号，前一笔又恰好漏掉两倍金额的收入，会读成退回；结息证明是存款的账里，收、付各有两行以上，几乎每一行前面都恰好漏掉方向相反、金额两倍的一笔，会被整本反读。第三处是没有负债字样、折合年息低于 1% 的欠款账，它的结息与存款分不开，会被反读。写了负债字样的，只有年息低于 1% 且银行分类把还款写成“取款”的才会。以下几种写反的账照标志计入，方向会错，因为它们与正常账分不开：相反的不到三行；没有结息证明、余额能核的不到一半；写反的一段里漏行很多，接不上的行不少于相反的行；几笔等额来回，读起来与“余额写在交易前”的正常账完全相同。

**追踪复审的声明边界。**复审引用整段账簿的余额说明时，先在该声明的完整期间内逐行核对时间、收付、金额、余额和记账顺序，再据此重算所选入账与出账之间的份额。声明内任何一条用于核证的分录如果另有相反的余额说明，均不能凭该声明认定整段账面余额。声明从 09:00:30 开始时，只写到 09:00 的分录可能跨过起点，精确写为 09:00:00 的分录明确在外。原件没有币种而历史上默认填入人民币的记录，同样按原始精度检查与其他币种账簿的时间交集。

**说明资料的余额含义**（`balance-statement-v3`，提取器 `balance-meaning-v3`）。登记一份作用域明确的说明（任何上传方式）时，只在导入那一刻读一次原文，把否决所需的事实随说明的回执记入 `balance_statement`：账号（只记原始账号的摘要）、开户机构、币种、起止时段，以及它对“余额”的说法和命中的短语（不含数字）、提取器版本。只按种类名词判（账面余额、记账余额、账面 对 可用、可支取、授信、额度、透支、冻结等），交易后、入账后、记账后、过账后这类时点词不算种类（“交易后可用余额”是可用余额）。每句只看“余额”之后第一个带“是、为、指、系”的分句（主谓句）：只肯定了账面类就是交易后账面余额，只肯定了别的余额就是“别的余额”，两类都被肯定时，用“或”并列的不定，其余（如“账面余额加授信额度”）算别的余额；没有主谓句的（如“含冻结金额”）不算。否定词（不是、并非、而非、不为）管到分句结束或“而是、而为、而系”为止，宾语否定（不含、不包括、无、没有）还在“的”处结束（“无透支的账面余额”肯定账面余额），前缀“非”只否定紧跟的词（“非账面的可用余额”说的是可用余额）；带“可能、或者、未说明、不确定”等未定说法的句子和完全没提的不算。只有“明确说是别的余额”才否决。一个闭合区段里相邻余额之差恰为金额，整段余额必是同一种：说明覆盖到区段中任一条记录（本账号按原始账号比较、本币种、本时段，记录写有开户机构时机构也相同；时段按记录原表写的本地时刻比较，带时区的记录不换算成 UTC，只写日期的记录覆盖当天整天），整个区段的余额链余额种类与行序都撤回；不越过断点波及别的区段，也不波及同一次读取中的其他账号、币种或批次。读取时从不重开原件，事实随案件包往返；扫描不完整、原件缺失或说明会话未完成都不构成否决，写入折叠的事务内也一样，因此导入先后、案件包往返或无关的后续导入都不改变结果。本版本之前导入的说明没有这项记录，不产生否决，需重新导入该说明才生效。提取器版本随记录保存，也作为来源的读法 `balance_meaning` 登记在 `importer.SOURCE_READINGS`，随来源出处（`readings_json`）保存，案件包经 readings 层携带，不另占格式号；以后提取器改版时，升级重读（F44）可据此在原件仍在时按新提取器重判；从案件包恢复的案件没有原件，保留包里的旧判断，属已知限制。案件包不签名：结构合法、但被改了值的案件包（含说明的余额含义与待决行事实）照样接收，属已知限制。

**所选账户之间的转账。**多账户联合核算（`source-evidence-multiledger-v5`）把两类收付当作同一笔内部转账：原件的跨账簿参考号已确认的，以及本案已按规则或用户认定一对一折成一笔（`mirror_pairs`）、两条记录都在所选账簿和时段内、一收一付、金额相同、都没有写另一个所选账户，且收款不早于付款的。后一类逐笔列在结果的 `joined_transfers`，写明依据的规则或 `user_judged`。按笔数成组折计的、仍在待认定的、由模型认定的、只写日期的、收款时间在付款之前的，以及两边金额不同（例如扣了手续费）的，照旧答“未知”，不给区间。

余额链不改写原观察、余额或回执，在分析时读取当前来源，缓存按数据库区分（另一个数据库或从副本恢复的库里案件号、修订号可能相同，互不借用），只保留每个案件当前分析修订的一份。同秒排序、路径时序、前后流水、本金追踪（`source-evidence-book-ledger-v4`、`source-evidence-multiledger-v5`）和两侧账本同一笔（`ledger-mirror-pairs-v27`，同秒同组的先后可由余额链给出；三日规则另读 `balance_chain.closed_span` 判断区间内闭合无缺，乙、丙读 `balance_chain.closed_by_time` 按原件时刻序判断闭合）共用这一实现。表头明确的“交易后账面余额”“记账顺序号”仍按来源声明读取，余额链只补未声明的部分；同一流水的声明互相矛盾时不补。分析修订随 `source-evidence-analysis-v26-mirror-pairs-v22` 改变，旧导出须重新分析后再导出。重开时：两侧账本同一笔的折叠是落表的，启动时按既有机制对策略版本落后的案件重算，结果有变的案件换新分析修订，所以旧案第一次打开时统计（笔数、合计、折叠数）可能随之改变；余额链本身不落表，已入库的旧案打开后按余额链读取。导入时读不懂的余额留空、金额照常计入，写明且一致的方向不因本行前后余额对不上而被推翻，只记断点，见[自动导入](automatic-import.md#确定性解释)。

## 31 列银行反馈的双侧源过账

表格 v51–v53、归档 v42–v44 登记 `bank-feedback31-paired-postings-v1`。它只识别完整、列名唯一的原生 31 列分支，主号只作为该表族内的候选。只有同一完整成员和表头区域中双方明确本方账号精确互指、原始收付相反、同币同精确来源时刻同额、对手机构原值相同且非空、无独立日志／传票／凭证号，并且各自账簿有唯一可比前余额、两侧余额差分别等于负／正原金额时，才按一份双侧源过账计一次。不同机构、不同成员之间不据此配对；姓名相同不增加身份或同笔依据。

证明绑定原件成员哈希、源行、双侧各自的前后余额与原方向，保留双方来源和原始金额。`01` 等来源状态仍保留原解释；配对不补造成功、最终结算、最终权属或本金归因条件，配对本身也不把普通“交易余额”改称已证明的交易后账面余额；是否为交易后账面余额另按[余额链](#余额链)判断。

专用证明中的 `source_primary_reference` 是来源主流水号，`source_counterparty_bank` 是来源“对手开户银行”；成员哈希只是来源位置依据，三者均不冒充签发机构、参考号渠道、业务域或明确跨账簿声明。“不详”“未知”等机构占位不提供已知机构依据。当前有效证明通过既有来源详情显示双方本方账号、原收付、目标及前余额来源行、各自前后余额和客观差值；失效或撤回后不再交付该证明。旧四字段合同的显示语义保持。

同一来源、成员和表头范围内的主号复用检查覆盖全部不同过账，不按“对手开户银行”拆成不同签发命名空间。第三条合法上下文按自己的来源含义保留，不能被两侧配对吞并；既有同过账重复支持不增加不同过账数。

每次相关导入或撤回都重判本策略，而非仅回放新增主号的旧缓存。活跃来源中主号复用、迟到第三条、缺少／冲突余额、同刻顺序未知或时区依据不一致时，保留未配对观察，不将匹配失败当成已证矛盾而删除普通流水。相同完整成员的重复来源支持不重复增加资金；原有已登记的同过账重复行契约继续适用。明确的四字段事件参考合同保持原判定逻辑。

同一实际来源成员、表头范围和已知对手机构内，主号相同、原账号互指、收付相反、同币同额且有相同时刻线索的有效过账，若余额依据不足、互相矛盾或该号被第三条复用，则只登记待核对候选。`event_members.pending_group` 是可重建的内部候选分组，不占用已确认 `event_id`，也不伪装成四字段来源声明或时区原因。未证同笔时，普通统计按当前选择范围内的原始记录分别计数计额。经济事件的确定笔数和金额仍待核。资金范围、原金额和两侧余额保留，不把观察合计或范围上界写成确定资金。无对应线索的普通记录及独立同方向两笔不因本规则变为待核对；混合画布的无关边保持自己的已知金额。

来源详情可核对同组候选双方及当前待核对状态；确认失效后不再显示旧配对证明。Excel 主表按普通账面口径显示待核对金额，原值完整保存在“原始账簿观察”，范围仍在“分析修订”表的“统一资金投影”。画布账面金额旁用小黄点提示待核。较早的本策略草案重开时只重建派生判定，原来源、历史回执与旧解析版本不重放。

旧版会话及回执仍按原解析版本解释，仅重开不会采用本规则。明确重导原件后才新增版本化来源支持；来源操作撤回后重新计算派生配对，不改写原件或历史回执。该规则不能证明所给账簿覆盖了完整现实交易，普通未配对观察之和不因此成为结算净额。

隔离桌面的普通画布可对登记的原生 28 列流水显示「账面往来」。程序在同一活动原件表区确认流水号恰好对应两行，双方本方卡及对手账卡互指，本方账号独立，时刻、币额和收付关系相符，并分别用同账号同币种的唯一前、本、后行核对余额变化。原件所记的余额列和交易状态照原义留存。编号复用、账卡歧义、余额矛盾或冲正见证会阻止本次配对。

「账面往来」按当前画布实际所选原行及币种计算。选一侧时计选中的原金额，双侧均在范围内时计一次；前后见证行只有被选中才参与统计。两侧原行及其余额仍能分别回查，配对的结算效力仍待核。该摘要随画布、关系或时间筛选重算，并随来源撤回失效。画布边、经济事件、资金追踪及现有导出继续采用各自已登记的口径。

隔离环境可回查单文件、原生 28 列 Excel 工作表的同一账面口径。核证读已登记的物理工作表和原格，参照值须为原表文本；明确的数字金额及余额按 Excel 存储的精确十进制读取。来源原卡可显示原金额列的正、负、零与空白计数，标明无法解析或超过分精度的值。原流水号、币种及同绝对额的正负组合定位为候选，真实冲正仍由独立原据及现行冲正规则核定。

已登记的原生 32 列银行反馈 CSV 也适用账面往来口径。限定同一活动原件和表区，对整表核定日志号恰有两条记录、卡与本方账号绑定明确、双侧卡号互指、收付相反、同源同刻且同币同额。两侧相邻余额均须衔接。若前一时刻有并列行，须从更早的唯一原余额出发，每步只有一条原行可接，并用尽该时刻全部原行后接上本次记录。同刻实际先后、状态码金融含义及结算效力依各自原据核定。复用的交易流水号和传票号保留原值和出现范围。若可区分的主号或传票号在同一列指向另一个原据相容的对侧，涉及的配对待核，它的两条原行也不能再与别的来源里的记录认定为对应。竞争行只按凭证种类、交易类型和交易结果排除，摘要和备注由收付双方自行填写，不作排除依据。只有分别证实两组有效对应且所有原行各有唯一对侧时，才排除这两组之间的交叉配对。

同案登记的两份原生 32 列 CSV 可对当前所选的两侧原观察核算一笔账面往来。先在活动来源中双向召回，再各自全表核对唯一的明确卡账、本方角色、对侧原文、反向收付、同币同额及本账相邻余额。检索上限为这类版式的原报时刻差 120 秒，时间邻近只用于检索。任何未定候选、同端竞争、冲正或明示失败都不会用两条原观察抵销。双侧同时入选才减一次显示金额，账簿、原行、各自余额及经济事件统计仍可独立回查。

本账相邻余额核对跳过原「交易是否成功」列明示失败的尝试记录。这些行保留原文和编号，其他有据分录的前后余额按实际记载重新核对。原交易类型明确标为冲正或撤销的行保留为原观察，其原号备注继续留源，实际冲正效力另按现行证据核定。

隔离桌面的追踪核对可按这类同源账面往来找到接收账户。一笔或两笔选定付款经各自已核的接收原行定位同账同币的下一笔已记录支出，由接收账原报时钟严格定序。付款和接收原行分别回查。多笔对应同一支出时，各来源单独上限和合计上限按分核算，合计只使用一次该支出的容量。结果以记录有效和原钟反映可用先后为条件，实际份额和结算另核。无法确定接收侧或同刻支出存在多个候选时，保留待核。批量去向选择最近一笔时可将该已证下游原行加入当前画布，同一原行只加入一次。

同一活动 32 列 CSV 的已选双侧可以按原交易账号与混合对手列核对本账身份和方向。两侧账号原值互指、同币同额且相邻账面余额接续，传票、流水、日志和凭证号全空时，原卡可交付候选、两侧原行及全表同侧匹配数。仍须有能关联两条原行的对应凭据，普通画布保留各自原金额和余额，不据此折叠为一笔，也不建立经济事件。

同一案件中已登记的开户资料可按原账号和币种回查到开户原行。每份原件的卡号、账号和登记身份按各自物理列呈现。同一字符在开户资料的卡号列及账号列都有值时，流水中的卡号仍按该流水原格读取。开户、销户和最后交易时间只描述相应来源，不能建立交易时的主体、实际控制、配对或结算。普通画布在仅选同一关系的两条待核观察时，边标签说明观察条数及原金额合计，账簿及事件统计沿各自口径。

表格 v54–v56、归档 v45–v47 继承上述双侧源过账规则，并恢复既已支持的 manifest／账户／子账户辅助证据：完整已知表头、请求目录和机构角色仍须通过原有绑定校验。新增未知辅助表族只保留原文，不提供机构权限。v31–v44 归档规则中被辅助表分类遮蔽的历史结果不自动重解释；旧会话、回执和案件包按其保存的版本恢复，新导入使用新版本。

历史冲正证明没有来源记账快照字段时，已登记的历史来源快照仍可用于核对实际记录；必须核对完整字段及证明中的金额、余额、时间、币种、方向和本方标识。缺字段不豁免已改动的负额或零额记录。此核对不改写原始来源、历史处置或回执。


### 重复页首的余额核对（posting-identity-v24）

页首与上一页末尾逐行相同，还要核对相同时间内的全部收付和两侧余额。先付、退回、再付可能恰好产生相同的两行。后一笔余额必须有这两次付款才接得上时，两笔都保留。没有足够证据时不自动折计。
