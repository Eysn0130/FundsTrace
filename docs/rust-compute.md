# 大案计算与支付账单核对

本页说明开发分支的实现、证据边界和复测办法。安装版需要 [Rust 扩展](../native/README.md)。每次更新原生源码，先按锁定工具链构建，再核对模块返回的源码摘要。源码下可关掉原生实现，用独立的 Python 和 SQL 读法复验。

各版的固定输入、完整性检查、耗时、内存和退步见[云端合成验收记录](research/62d3-cloud-validation.md)。

## 怎样比较结果

| 日常操作 | 计时起止 | 同时检查 |
| --- | --- | --- |
| 第一次打开 | 连接旧库到升级事务提交，另记同账核对、自动补画与用户第一次查询 | 再次启动、原观察、金额、方向、有效来源、原有认定、剩余待核和画布 |
| 追加一个文件 | 预览、提交、回执及同账完成分开记录 | 原件、行号、竞争记录、前后余额、跨案拒绝和任务恢复 |
| 撤回一个文件 | 删除接口、同账完成、重新查询分开记录 | 保留其他来源和操作历史，金额与计数回到追加前，仍需重判的追踪项可查 |
| 全案分析 | 从普通分析入口请求到完整响应 | 同一阈值、路径与次序，逐币种对金额、笔数、未知、区间和排序。忽略每次分配的新修订令牌 |
| 模型核对 | 原件定位、原格复读、竞争范围、推理、规则核证、写回各自计时 | 模型、启动参数、题面、答案、采用门槛、原始证据与写回修订 |
| 重读时提问 | 前台第一次授权到工具回查和模型响应 | 忙时返回码、已提交修订、回滚、失效授权、进程关闭及内存预算复位 |

进程最大常驻内存是累计高水位。数据库预算、进程内存、显存、桌面总内存分开记录。合成库可重复做对照。人工加入的流水、合成回放和旧版本真实材料升级的负载不同。未完成的后台任务仍计未完成。

## 数据怎样流经 Rust

1. 导入保留每份原件、成员、物理行和原始观察。支付状态、主动方向、单位与日期由已识别的表头决定。交易单号、商户订单号、清算流水号和卡号分别保留。见[微信支付和支付宝](automatic-import.md#微信支付和支付宝)。
2. 来源索引以有序的登记键切页。Rust 解码同一页的记账声明与卡号。超出支持范围回到原始版本视图，整页核对。证据重放只在同一不可变计算里保留有界字典。后续每遍仍核对完整 gzip 内容和条数，返回新对象。存储不足时从完整登记重读，重放损坏使事务回滚。
3. 同账比较先按账户、币种、收支、精确金额、余额及两种时钟找候选。每次恢复短事务时核对连接、案件、修订和同账状态。并发写入改变解释时丢弃旧结果。自动补画在事务之间让同案比较先行。停机可退出等待，其他案件不受此队列限制。
4. 首次升级旧库时，只有从无同账结果、无既有折计裁决和卡号别名的大案可以把首次同账核对放到同侧关系重建之后，避免先建一份随即失效的镜像关系。所需第二轮按新账本重读所有相关事件。若该次联合读取失败，先回滚这一案件，再走独立读取路径。普通导入的提交条件保持不变。
5. 追加和撤回的增量范围由来源、键、有效行、投影、交易引用和金额竞争共同约束。小批次必须独占每条新增或移除的来源，且无更正、取消或身份重读。只有核过其余部分不变，才能沿用已有证明。失配、歧义、旧程序或预算不足时执行完整计算。银行卡别名、用户认定、同侧组、镜像核对、旧欠画和撤回追踪各有自己的依赖，不能因事件索引命中而省略。
6. 镜像核对把候选比较所用号码和实际入账两端分别交给 Rust。同一写事务内可共享余额窗口的基础记录，每次仍对所问账簿补齐所有原账、两端涉及其号码的账簿、未列时刻与余额声明。没有余额、只有日期、混合时钟及同刻多解都可能阻止证明成立。
7. 全案分析用定标整数保存金额，按币种分别统计。先读影响折计的记录，再顺序读取窄列。多条观察保留各自的时刻和本方账簿。同刻比较必须有共同的、由原始记录证明的顺序。Rust 计算路径、回路、快进快出和离群候选，展示时再取完整字段。完整结果按原分析契约比较。
8. 模型查证按原件分组。同一次读取只核验和制作一份上传副本，分别核对每个成员、表头与行号。CSV 稀疏取证依登记的编码解码，Rust 逐字符检查引号、换行与字段上限，选中的原行仍经原 CSV 阅读器解析。不符合条件时回到完整遍历。未决行再次使用前，还要验证原件当前可读且摘要相同。
9. 模型查证先按不受账号解释影响的原始条件找到可能记录，再用当前修订的有效视图执行原判据。选择过宽时重读完整范围。不能拿原卡号直接排除别名、未读行或第三方竞争记录。完整账本的结果只能在有效授权和当前修订下读取。

同刻记录要查清整份原件的顺序。只有本案没有可能声明顺序的来源版本、没有需要核对时间区段的余额说明、能绑定修订且所有相关成员都已完整核对时，才由 Rust 在一页内直接合并顺序。每个来源和成员的比较范围仍按原规则计算。没有证明的行不提供顺序。所有给出顺序的记录必须同位，有一个不同即不能采用，即使后来又有多条相符。任何一个成员不能按此读取都放弃整页结果，改查完整凭据。大案试验的 `native_order_pages` 记本次返回的原生顺序页数。仅在本版独立的 `--tied-ledgers` 原生分析要求非零。交接、独立参考、无同刻或带其他启动步骤的案件另计。

一条分析结果中的待核组数按它选中的资金事实计算。当前修订没有未判镜像组时，免去为镜像组解析两端。对同侧组先按案和选中原行查哪些组至少有两个成员入选，只有这些组能影响结果。再把整组所有原行交给原裁决，包括未选中但与选中行已折计为一笔的成员。过大组、明确分开和逐个结果各自的竞争范围照原规则处理。

## 本地推理与助手

Windows 交付使用项目固定的 [llama.cpp b12548](https://github.com/ggml-org/llama.cpp/releases/tag/b12548)。前台问答和复审共用 Qwen 进程。Rust 选择 CPU、24 层或 33 层。启动前再核验设备和内存，只对未接收问题的启动失败逐级退让。层数与参数纳入运行修订。显卡档没有适用标定时，保留已测 CPU 复核路径。首判和嵌入模型的产品设置保持不变。[采用条件](decision-acceptance.md#21-的采用条件)和[交付要求](desktop-delivery.md#本地模型运行时windows-安装版)均适用。

Linux 运行时取进程亲和性、可见逻辑核心和各级 cgroup v2 CPU 配额中的最小值，限制首判和 Qwen 读题线程。用物理内存与各级 memory.max 中的最小值选择模型是否分开驻留，在本次启动内固定。已标定的逐字生成参数不变。重读加预算另看当时的 memory.current 和系统可用内存。

后台重读和同账检查触及大写入门槛时，暂停后台核对，给对话模型、前台检索和上下文保留启动空间，只从剩余可用内存中增加数据库预算。查案只读上一次提交的版本。登记、查回原行、调用模型和后续轮次都要重验授权。提交推进修订后旧票失效，回滚后原修订仍可查。内存不足、权重缺失、桌面未授权和用户取消仍按原规则处理。

## 复测

以下命令从独立 checkout 根目录运行。使用新的输出目录，确保没有其他占用资源的计时任务。完整通用基准见[性能复现步骤](performance.md#复现)。

```sh
.venv/bin/python scripts/build_native.py
FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/test.py tests/test_native_*.py tests/test_wallet_statement.py tests/test_wallet_examples.py
FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/test.py tests/test_reread_assistant.py tests/test_trace_identity_priority.py tests/test_financial_membership.py
FT_BENCH_WALLET_ROWS=10000 FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/test.py tests/test_wallet_lifecycle_scale.py -s
FT_BENCH_ALIPAY_PAYMENTS=1000 FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/test.py tests/test_registered_alipay_scale.py -s
FT_BENCH_OLD_LEDGER_ROWS=1600000 FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/test.py tests/test_large_first_open.py -s
FT_BENCH_REREAD_ROWS=1600000 FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/test.py tests/test_reread_assistant.py::test_large_registered_case_runs_the_real_upgrade_and_can_revert_with_live_chat -s
FT_BENCH_CANVAS_ROWS=1600000 FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/test.py tests/test_canvas_snapshot_scale.py -s
FT_BENCH_BANK_ROWS=32800 FT_BENCH_LINKED_ROWS=1567200 FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/test.py tests/test_large_journal_replay.py -s
FT_BENCH_JOURNAL_ROWS=1599995 FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/test.py tests/test_registered_question_scale.py -s
FT_BENCH_JOURNAL_ROWS=1599995 FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/test.py tests/test_registered_writeback_scale.py -s
out=$(mktemp -d)
.venv/bin/python -B -m benchmarks.large_ledger --rows 1600000 --threads 1 --output "$out/native.json"
.venv/bin/python -B -m benchmarks.large_ledger --rows 1600000 --threads 1 --reference --output "$out/reference.json"
.venv/bin/python -B -m benchmarks.large_ledger --rows 1600000 --threads 1 --lifecycle --output "$out/lifecycle.json"
.venv/bin/python -B -m benchmarks.large_ledger --rows 1600000 --threads 1 --tied-ledgers --output "$out/tied.json"
```

支付规模试验逐笔对照同一生成器的微信和支付宝个人 CSV，逐条使用相同的订单号、时刻与金额。把第 12 笔各自标记到画布，再登记三条同额、同秒、同号的合成银行流水。一条明确写财付通，一条写支付宝，一条都未写。冷开后每笔只能找到自己平台的银行线索，画布和资金仍分开计。撤回银行后两份旧查询均应失效，依次撤回两个钱包，每次冷开检查留下的原行、链接和精确金额。默认每表 12 行，沿用原有 30 秒提交限时。选用更大文件时按容量试验计时，不代替默认回归。

机构支付宝另做余额与订单双表试验。前者从余额十万元起逐条扣 3.57 元，有处理时间的小数秒。后者保留到秒的支付时间，按相反顺序登记。逐条对照相应文件与物理行，选中两个订单的四个观察，撤回订单表前后画布均只计两笔。撤回最后一份表后原行不再用于画布和统计。

机构双表先核原行声明和绑定。双方都必须是平台的完整发行号，方向、币种也须一致。两行时由 Rust 直接校验两端。多行同号时按订单所属组、两端和币种分别列出记账与订单位置，保留重复位置及全部相容组合。每一页在完整的组后结束。是否能自动折计仍按整组原始行数、余额、时钟、竞争、资料完整性和用户裁决检查。其他对手的同号行即使不能构成这一对，也能阻止自动折计。银行联系只是线索，查下一页仍核对案件、画布、修订和成员。

旧库重开试验用两个合成原件分别按账号和卡号登记同一组 60 笔账，标记全部 120 行，再加生成的带来源记录至指定总行数。只把同账派生结果与卡号投影等版本退到待升级状态。第一次实际同账认定后，在同一事务内改两条金额、核对改动并抛错。重开前只读核对库中未留改动。然后连续两次从应用入口检查首屏、后台补画、正式认定、原行和来源逐表摘要、分币种统计及标记的画布。嵌套耗时不可相加。中断模拟的是事务中异常，未模拟突然断电或历史版文件格式。默认 32,768 行。

银行增量复验用 32,800 行可回读的合成银行 CSV 和 1,567,200 行带来源链接的生成旁证，标记首笔支出到账户画布，指定主账号，登记一次追查来源的请求。该账簿只有支出，不能补出首笔之前的来款。分别核对首次冷开前的空编号版本和补读后的当前版本，然后从普通入口追加一笔、撤回。两次必须命中正式增量和既有折计复用。各自冷开，按表对全部列逐行取摘要、排序后保留重复次数，与强制重建身份、事件和折计后的结果比较。强制重建前后核对原追踪答复、请求、凭据和待核状态。撤回后再对照首次冷开后的全部活动数据，另保留来源操作历史。小规模默认输入在索引门槛以下，应走全算。

`large_ledger` 的底库用 SQL 生成，初始行没有历史来源日志。生命周期试验通过真实上传入口追加三行，再撤回并比较完整分析。另用 `--tied-ledgers` 给底库逐笔加上生成的来源、原始行位置和滚动余额。160 万笔中有 650,013 笔与另一笔在同一时刻发生，必须读取实际的记账顺序。带来源的核对试验先导入五行原件，再用 SQL 增加其余有登记的旁证。核证结果必须与扩容前相同。重读试验覆盖 420,001 条合成旁证和独立导入的原始记录，使用本机回环合成应答。它们均不构成未见题标定。

查证和写回使用相同的五行实传合成原件及指定数量的旁证。查证读完全部竞争与原件，两边账簿都须闭合的核证必须拒绝，只要求付款侧闭合的独立核证才可支持。另一进程的写回复验只在测试内给原有模拟运行时登记一个合成标定单元。两首判使用固定合成答复，经真实后台队列在事务内复核并写回。付款和收款各有一笔 43 元，另有三笔各一元。认定后金额只增 46 元，用户推翻后增 89 元，两次都要冷开核对两币种、原观察、回执、裁决历史及标定单元停用状态。卡片和写回事务均在端到端时间内。它不能证明真实模型的正确率、标定或交付时获准写回。

另设 `FT_BENCH_REREAD_ROWS` 时以登记行总数计，须超过 90 万。开启同账比较，先验自动重读推迟和未确认的请求被拒，再从接口明确确认。本例中旧版保留三条原始观察，负数那行原样保留，但只有另外两笔进入有效账簿。按合成新版读法生效后，三笔均计入，人民币增加 20.00。退回后逐条对照原观察与有效账簿。写入者撤完旧流水、尚未写新流水时，桌面侧另起读者取得授权，冷查旧版的两笔。核对提交后旧授权立即失效、三笔新结果、同账认定、退回后原有流水及全部旁证链接，退回也不能恢复旧授权。聊天使用合成回环。快照和对话在重读内部计时，不能和外层相加。

大案的桌面查案工具首次询问时，如果经过语句检查只读 `ledger_rows`，可先独立建立这张表。它含本案当前修订的全部有效观察、账面和折计金额、两端、状态、冲突和首选原件的登记键。逐行核对登记，缺链或重复编号不得发布。预判只使用空的锁定引擎。实际查询仍在另一份已禁外部访问的案件快照中再次检查，先核对修订、登记和授权。选择的原语句、限时、币种和重复合计检查均不变。查结构、查来源、分组、钻取和跨表调用仍用完整快照。缓存有同版完整快照时优先复用，旧版晚完成不能驱逐已发布的新版。各种快照均按原规则释放。

Rust 再按已经检查的完整语法树核对所需列。单一流水表、每个列名都属于登记键、时刻、金额、余额、币种、三方账号、事实和冲突字段时，可只复制这 16 列。任何整行引用、通配列、位置引用、源列重命名、联表或子查询均走原列宽。查询和排序条件、窗口也要查。两种列宽共用登记优先顺序、完整的生效成员、事实、主键、升序及来源完整性验证。执行前对实际语句重做同一核验。不能从列少的快照查其余列，也不补空值代替缺列。缓存仍有两份上限。

完整快照要能回答画布分组。先用全案各端、别名和所有待核组认定各方，再按已经读完的生效流水编号段写出带标签的宽表。各段按相同升序连续写入，不按页认定人名或分开计算同笔。独立读法一次写完整张表。设 `FT_BENCH_CANVAS_ROWS` 时检查每条物理次序、登记号、两端、币种和金额，再用画布汇总全部边，按独立的分币种生成公式核对。分别用原生和 `FUNDS_TRACE_NATIVE=0` 在新进程运行。相同 DuckDB 版本才比较 14 张表的行数和含位置的整行散列汇总。待查时钟列沿用大案按需读法，另由原件回查用例核实。

用 [model_portability_probe.py](../scripts/model_portability_probe.py) 的 `--built-in` 测三道合成题，可加 `--rounds 2` 检查同进程再次提问。对同一权重、固定启动参数分别测 CPU 以及指定设备和层数。报告中有加载用时、逐题用时、请求和实际层数。只有服务日志确认卸载才记录实测层数。不同机器的 Metal 与 Vulkan 结果分开报告。不得用真实案件题目生成可分享的报告。

## 研究资料与取舍

| 问题 | 对照资料 | 在循迹中的取舍 |
| --- | --- | --- |
| 微信、支付宝表头和收支 | [微信公开样例](https://github.com/deb-sig/double-entry-generator/blob/97a4f653347dcacfc383580ab00d78d7e8eeda8f/example/wechat/example-wechat-records.csv)、[支付宝样例](https://github.com/deb-sig/double-entry-generator/blob/97a4f653347dcacfc383580ab00d78d7e8eeda8f/example/alipay/example-alipay-records.csv)、[账单导入测试](https://github.com/tu1918/auto_billing/blob/HEAD/test/domain/alipay_csv_test.dart)、[旧版网页导出](https://github.com/jiegec/china_bean_importers/blob/0c69ec90f2b48f044481d14492ed90e5449ac315/china_bean_importers/alipay_web/__init__.py)、[旧表头对照](https://github.com/curiselven/mio-money/blob/HEAD/internal/billimport/parse_test.go)、[对账说明](https://help.alipay.com/enterprise/knowledgeDetail.htm?knowledgeId=201603401913) | 用样例找格式、退款和内部划转反例。业务证据仍以实际原件、声明和余额为准，保留其他记账工具可能过滤的行 |
| 竞争记录与先后关系 | [实体消歧的分组与过滤综述](https://arxiv.org/abs/1905.06167)、[时序网络局部结构](https://arxiv.org/abs/1612.09259)、[资金轨迹算法实现](https://github.com/carolinamattsson/follow-the-money/blob/3c5205fbf1ed78d2ba8ecd2aa8d8f6fd9d820711/follow.py) | 只在能保持完整竞争范围的条件下缩小检索。并列时刻不能以导入顺序代替过账顺序。按比例、先进先出或后进先出分配属于假设，需要与银行原记录可直接证明的事实区分 |
| 更新与撤回 | [DBSP 论文](https://arxiv.org/abs/2203.16684)、[Feldera 的增量连接](https://github.com/feldera/feldera/blob/main/crates/dbsp/src/operator/dynamic/join.rs) | 增删都要看另一侧依赖。无法证明其余部分不变时重建，索引与业务表同事务 |
| 内存、排序和联表 | [DuckDB 外存聚合](https://duckdb.org/pdf/ICDE2024-kuiper-boncz-muehleisen-out-of-core.pdf)、[Saving Private Hash Join](https://duckdb.org/library/saving-private-hash-join-vldb/)、[排序实现](https://duckdb.org/2025/09/24/sorting-again)、[谓词传递](https://duckdb.org/library/robust-predicate-transfer/) | 优先切分窄键、削减哈希表宽度和重复投影。保留项目的临时文件及内存边界，不把所有原文带进连接 |
| 文本和语言边界 | [Arrow 字符串视图](https://datafusion.apache.org/blog/2024/09/13/string-view-german-style-strings-part-1/)、[hashbrown](https://github.com/rust-lang/hashbrown/blob/v0.17.1/Cargo.toml)、[PyO3 性能](https://pyo3.rs/main/performance) | 每次操作维护一份 UTF-8 字典，以整数位置保存索引。哈希只定位候选，再逐字比较。按页跨 Python 边界 |
| 推理启动和负载 | [llama-server](https://github.com/ggml-org/llama.cpp/blob/b12548/tools/server/README.md)、[llama-bench](https://github.com/ggml-org/llama.cpp/blob/b12548/tools/llama-bench/README.md)、[FlexGen](https://arxiv.org/abs/2303.06865)、[PowerInfer](https://arxiv.org/abs/2312.12456) | 区分加载、读题和逐字生成。按实际可用显存放置权重，不能直接把另一个模型、稀疏算法或吞吐基准的倍数当作本机收益 |
| 前台与后台争用 | [ConServe](https://arxiv.org/abs/2410.01228)、[HyGen](https://arxiv.org/abs/2501.14808)、[Sarathi-Serve](https://arxiv.org/abs/2403.02310) | 让后台任务分段交还资源。坚持同案、同授权、单槽和答复不重发，未引入跨案合批 |

### 支付表格单元格对照

可给下面两条命令均加 `--quoted` 并另取输出文件名，核对全列带引号的 CSV。单独的引号检查只计完整已解码文本扫描，正式解析仍从原字节开始再做全部核对。每块至多 262,144 个字符，块间保留字段状态，换行、转义双引号和超长字段按原规则处理。稀疏原件定位与导入共用引号转换，定位到最后一个所需原行仍不能代替全文件检查。

`native/src/statement.rs` 只处理基础单位、至多 16 位整数和 2 位小数的普通金额，以及定宽年月日和可选时分秒。保持负零，交由 Python 日历验证日期。缩放、指数、括号、非标准拼写、受限指数环境等仍走原有版本判断和错误处理。原行、时刻精度、记账与来源规则不变。

读入交易前按最终列映射检查数据类型。Rust 在本行实际取值的位置核实普通文本及空值，包括表头给出的账号和按规则拆出的字段。末尾缺列仍读空值。工作簿公式、带类型的错误、需先核对其他列的姓名和其他未确认类型回到原来的完整检查。此步仅省去对同一个普通单元格多次核对公式和类型，金额、方向、状态及原始字段仍按版本逐项解释。

以下入口只生成合成微信、支付宝 CSV，分别在新进程测首次一行、两种表各一万行的完整解析。核对每笔金额和订单号，比较两份输出的 `checks`（输入、流水及处理记录摘要）。不计提交、冷开和画布，进程内存为累计峰值。

```sh
out=$(mktemp -d)
.venv/bin/python -B -m benchmarks.statement_cells --reference --output "$out/reference.json"
.venv/bin/python -B -m benchmarks.statement_cells --output "$out/native.json"
```

### 双段账本的异号竞争

只有整段原行已经通过逐笔规则时才查全案是否另有同号。原生读法每段至多 65536 个整数位置，每次输入至多 8192 行，仅将肯定无关的 ASCII 号码排除。大小写、分隔符和前导零只用于找候选。凡带标签、非 ASCII 或其他未支持的写法均交原号码读法。可能相同的号码仍按生效观察、实际户主、对手方、时刻、相反方向、币种和精确金额核实。无原生模块时保留逐条读完整有效投影的实现。独立用例覆盖页尾、页首、多个相同写法、另一案、第三个户主和相反方向的收据。

```sh
.venv/bin/python scripts/test.py tests/test_ledger_reference_filter.py tests/test_dual_statement_proof.py
```

双段原件的保留状态随本次比较写入本案的派生状态。比较标记只存作证的上传编号和验证结果，不存原文或路径。冷开、结果存入与正式生效时复查。状态有变先撤去旧派生结果，重算同账、镜像和待核。一次比较期间原件的保留状态改变只再试一次，再次变化保留未读提示。未能核实两段都是同一份明细时保留观察和问题。旧版只确认登记和原件是否仍在。自 `ledger-identity-v2+62d3-listing-7` 起，双段同账及跨件冲正所依赖的上传另核本次登记和会话的大小、摘要，再用同一文件描述符分块校验内容，每块最多 1 MiB。结束时重验同名普通文件仍对应这个描述符。这个步骤不复制、解析或重新导入表格。展示页的原件可用提示只说明登记与存在情况，不能独立授权折计。案件包只认包内完整登记和映射，不把没有附带的原件视为本机上传。用户裁决和原有的重读退回另行核查。

```sh
.venv/bin/python scripts/test.py tests/test_ledger_witness.py tests/test_ledger_identity_lifecycle.py
.venv/bin/python scripts/test.py tests/test_retained_witness.py tests/test_statement_retained.py tests/test_replacement_witness.py
.venv/bin/python scripts/test.py tests/test_statement_receipts_159.py
```

### 原生页、持有人和原行回查

一次分析、镜像或余额窗口只在当前事务或只读快照内使用。DuckDB 每次最多交给调用方 8192 行。Rust 暂时固定该页的元组，完整检查字段类型后借用字符串，只有需要跨页保留的文字才进入各自的字典。原件账号和比较坐标仍分列。同一段足以覆盖物理流水时直接取首尾 ID 和行数，超过内存预算仍按原分段读取。时间、分币种整数分、未知量和冲突均沿原契约。

机构支付宝读法要求开户号完整，括号逐层配对，括号内出现另一完整开户号则不取身份。过深嵌套交原读法。机构户主只读一次。CSV 查证只在记录边界跳过未选中的完整无引号行，字节长度须同时满足行和字段字符上限，另核列数。多行、混合换行、跨块与异常输入仍逐字符读，无法确认时交独立读法。选中行照旧由 CSV 解析器解释。

```sh
.venv/bin/python scripts/test.py tests/test_native_analysis.py tests/test_native_balance_chain.py tests/test_native_mirror.py
.venv/bin/python scripts/test.py tests/test_native_originals.py tests/test_native_statement_cells.py
```

### 有明确日期边界的原格

第 52 代的单元格 v8 保留年月日、小时与微秒。常见定长数字继续走 `statement_clock`。带“日”、位数不齐或有小数的日历时间可由 `statement_calendar` 按原文的分隔符读取。两条路径均由同一公历构造函数校验范围。未声明小时分界的连续数字、非 ASCII 数字、长小数或罕见写法留给版本化的单元格读法。两种有效切分不会按第一种入账。单元格 v7 不调用新入口。不能用新格式重新解释旧登记的实际读法。

运行 `tests/test_statement_calendar.py` 检查两个银行版式、可恢复的旧日、更改旧预览的拒绝与逐笔金额与原行核对。合成对照跨四个月份逐一检查全部三位日时组合。用 `FUNDS_TRACE_NATIVE=1` 检查实际导入对原生函数的调用，另以 `FUNDS_TRACE_NATIVE=0` 核独立读法。


### 异文件原行的余额复原

交易按本方、币种和原记账时刻排序。`app/statement_offsets.py` 在原生分支把账本序号、微秒时刻、收付分值、余额分值和冲正标记交给 `returning_movements`。每页至多 8192 行，另带上页最后五行。检查四笔及首尾同刻竞争，跨页的最后两个候选等到下一页。空余额、同刻并列或加法越界均不能成立。Rust 返回候选位置，Python 按原件和现有认定核查，统一使用当前的有效流水投影。独立分支用 Python 整数差复算。

将 `FUNDS_TRACE_NATIVE` 分别设为 `1` 和 `0`，运行 `.venv/bin/python scripts/test.py tests/test_statement_offsets.py tests/test_upgrade_receipt_time.py`。前者还要验证产品导入确实调用原生窗口。详见[金额契约](money-contract.md)。升级测量把余额窗口、登记、合格对数和慢锁等候分列，只记录固定操作名和数值。

### 完全相同的同表原格

同表同刻的收付可能是多笔。预览和写入仍给每一条物理原行自己的判断、说明和去向。单个成员、同一表区、相同规范事实、相同识别列且至少 16 条时，`same_statement_page` 每次最多比对 1024 行。每页都与整组第一行比较，逐列核表头和字面量，保留空值、前导零、宽窄字形和空白的区别。不是精确的字符串或空值则退回原读法。无抽样和摘要替代。

仅当每个对手在未映射单元格比较中的输入完全相同，且原规则要求把本行和每个对手分开登记，才把本行反复写同一说明的工作合为一次。没有合并这些行。同表的唯一指令号、余额、疑问与裁决仍由原规则处理。压缩包、跨件历史、异表区、还原后再付、另种映射与匹配候选仍走完整核对。

分别用 `FUNDS_TRACE_NATIVE=1` 和 `FUNDS_TRACE_NATIVE=0` 运行 `.venv/bin/python scripts/test.py tests/test_native_repeated_rows.py tests/test_booking_clocks.py::test_dense_clock_review`。检查末页最后一格、逐笔来源、首末竞争、重传、冷开和实际调用。独立读法保留原有两两比较。

### 未入账的交易流水号

`app/listed_books.py` 在双段账的号码专属性检查中读取活动登记。没有方向、没有记账编号的原行也能提供反证。只用原有的交易流水号角色和号码读法。备注和凭证里恰好相同的字面量不能据此质疑另一笔。原始栏位摘录标明受限时，不能从缺少该栏推断号码没有出现。依赖专属性的认定保留为问题，不为未入账行补金额或方向。

查询按来源、登记位置分段，每段至多 512 行。原生 `ReferenceFilter.possible_fields` 对紧凑的文字栏位取原字面量，只排除不可能匹配的普通编号。含转义、非普通拼写或不能按声明解码的输入继续交同一个角色和读法检查。没有原生模块时逐行检查全部摘录。原生调用只传当前页以及待查范围内的编号，不读取文件。活动未定位行加入同账复核签名，版本改变后须先撤旧结论，再由账本比较发布结果。此步骤没有重新导入文件。

```sh
FUNDS_TRACE_NATIVE=1 .venv/bin/python -B scripts/test.py -q tests/test_ledger_reference_filter.py tests/test_unresolved_statement_rival.py
FUNDS_TRACE_NATIVE=0 .venv/bin/python -B scripts/test.py -q tests/test_ledger_reference_filter.py tests/test_unresolved_statement_rival.py
```

### 同账问题的范围与旧决定

`app/statement_questions.py` 在固定读取中把整案账本按户主号码及币种排序，分批送入 `native/src/statement_scope.rs`。每批至多 8192 行。余额先用十进制换算成分，保留正负和缺值。读取器只求比较不可缺少的条件，不决定哪两行同笔。可能有短序号、发行号、空值、异常拼写的账户保留给问题规则。可能有相同编号或相同非零余额的账户保留给时钟规则。前导零、字母或分隔符造成的额外碰撞只扩大复核范围。某一币种保留就复查该户所有币种。数字集合到 65536 后留整户，名单超过 4096 户则不限范围。缺少固定视图、页序错误或规则占位值出现数字均回原读取。跨户及跨文档重数在过滤之前计算。

`native/src/account_keys.rs` 每页至多 4096 个不同的原始拼写。只处理规范化不变的 ASCII 子集，其余仍按原规则解包装及规范化。字符判断不得替代同名冲突、缺位号码、持卡和主体认定。限定复用的只是同一事务内固定的来源，随时重查映射、镜像别名、卡和用户决定。大案首开只有在同次开库已重建且所有来源及两份产物仍吻合时才可复用索引，初次分析修订仍须提交。账本统计复用事实代表，额外账号超过范围、来源重复、位置冲突或处置不明仍按全量查询。分币种精确聚合保留在 DuckDB。

`native/src/pair_history.rs` 把“分开”两侧各存一次，按记录号索引出现次序，显式同笔另存。只展开页所需成员。后来同笔再被第三条取代，也不能复活更早的“分开”。整组同笔的原始成员、顺序和时钟须在完整范围重放后才能投影。编号的含义、撤回、同侧代表、模型资格和支付结论留在应用规则中。

分别设 `FUNDS_TRACE_NATIVE=1` 和 `0`，运行 `.venv/bin/python scripts/test.py tests/test_statement_scope.py tests/test_initial_source_indexes.py tests/test_linear_coverage.py tests/test_mirror_projection_scope.py tests/test_mirror_selection.py tests/test_own_transfer_probe.py tests/test_stats_account_count.py`。大账首开初始代、已有分析修订重开、同账采用、来源重读和补报是不同入口。时间与未过的门槛见[阶段记录](research/62d3-compatibility.md#活动原件窗口与限域读取合用)。

### 整组分开后再改答

`app/mirror_pairs.py` 按决定顺序解析仍有效的来源。旧式整组同笔在全部原行仍在时先用原规则匹配，不能只在页内重配。一个人的末次回答在相关原件离开后仍可能阻止模型采用。`app/mirror_history.py` 先在原观察上重放，再读同侧代表。投到同一付款时按原重放次序处理重新改答。顺序号相同的旧案另核最初插入位置，保留逐对判定，避免把同额不同来源当作相同答案。

`native/src/pair_history.rs` 把原始两侧作为成员集合，单独保存显式同笔。只在两个端点的最后同笔一致且未被后来的分开撤销时才保留它。反向判断旧分开是否仍有原行支持时，按其后的排除记录分组，再查明确改过的原行。投到代表后还要检查两笔付款间较新的决定。已被取代的同笔不能恢复旧分开。只有在能证明所查两侧每对均被覆盖时，才可只取曾被改答的位置，一并核对时间、身份、冲突、建议顺序和显示上限。并不据此认定这些位置同笔。覆盖不足就用原范围查全体竞争者。

独立读法保留集合操作和小组逐对真值。两路运行 `.venv/bin/python scripts/test.py tests/test_mirror_history_admission.py tests/test_mirror_history_projection.py tests/test_mirror_history_rectangles.py tests/test_mirror_history_winners.py tests/test_mirror_selection.py tests/test_mirror_missing_members.py`，分别设 `FUNDS_TRACE_NATIVE=1`、`0`。配对时间、来源及权限仍由应用解释。成员索引不持久化。失去后来确认的成员时，先保留旧位置参与历史重放，最后只让现存的事实生效。镜像采用 `ledger-mirror-pairs-v38+62d3-day-1-history-2`，分析修订采用 `source-evidence-analysis-v40-mirror-pairs-v38+62d3-statement-9-history-2`。旧状态由启动入口逐案处置，原观察和用户回答不改写。

案件包的历史层只存重放所需的回答与位置。恢复使用实际的投影重新判定，不接受包声明哪条答案有效。表 `mirror_history_members` 中退出或被取代的成员只供重放。`mirror_recorded_members` 联合两种成员。重读对支持已经变化的原位置另取全案唯一持有者，变动时撤回旧绑定。多个持有者也要检查原行是否有变，不提前选一条。没有用户回答就不建这张重读用的临时表。未变的题不需要再次生成映射。重读前后及退回只在同一版本的合成案上检验。

补测用 `tests/test_mirror_history_upgrade.py`、`tests/test_mirror_replay_package.py`、`tests/test_replaced_mirror_members.py` 和 `tests/test_rebound_user_answers.py`。新层的两个文件及原版本的解释见[导入生命周期](import-lifecycle.md)。

应用在刷新配对与账号时另外记下决定的用途。助手的 `pairs_known` 按本案当前两侧的代表查 `mirror_pair_decisions`，不看旧成员碰巧命中了哪一侧。账本的 `ledger_proof.readings` 按本案、流水和原号查 `account_reading_decisions`，有明确回答的遮号也保留回答出处。两者使用本次已经判定生效的答案。只换出处也要更新分析。改答、中断、冷开、撤回及删案见 `tests/test_mirror_rebound_proof.py`。这两张派生表不进包，旧库升级时从原有证据重新判定。

### 首屏原行与统计范围

列表的来源可见性与资金成员资格分别判断。旧接口和 v1 的明细共用 `source_ledger.visible_page`。仅在启用原生模块且 `financial_membership.fixed` 已在本次锁或读快照内核完排除项时，才可从原行排序取页。冲正与非资金记录仍可见。若有旧式取消，每个被排除的编号还要核对本案的 `visible_ledger_index`。逐行内容一律按列示时的投影还原。涉及账号等映射的筛选仍从完整投影选择。

统计与明细各自使用所在读快照的资金范围，不在请求之间传递结果。账户补集与排除项分别设有容量界限，溢出时回到完整规则。金额按币种保持定点精度。关闭原生模块可重走原读法。这里改变的是数据库查询计划，不把 SQL 计作 Rust 计算。检查见 `tests/test_source_book_page.py`。

### 内部调动的首开检查

`own_transfers` 的输入摘要按同一事务中的实际范围检查取消登记。库级须查所有案件，案件级只查本案。没有取消登记时仍要排除冲正和非资金原行。原始本方与对方证据先按原优先级固定对方的首个有效格，随后才核号码完整及是否等于本方。不改占位词、科学记数、遮号和原文声明的判定。

原行两端已相同就须核实完整键。即使很小的案也须查到最后一行，查过所有可能的改写及关联卡，原件也无本方声明，才可省去全套键联查。旧的内部调动仍须撤销并向调用方报告变化。用 `tests/test_opening_account_keys.py`、`tests/test_own_mention_order.py`、`tests/test_own_transfer_probe.py` 和 `tests/test_own_account_transfers.py` 中原限大表检查。关闭原生模块可走完整投影和原格表达式。

### 配对问题使用的原件

两侧与同侧的 v1 取页从同一次提交读取成员、原始行号、金额及修订号。使用 `analysis_snapshot.beside_writes` 的整案读准入。借用内存的大写入仍有原来的限制。原件校验在准入与读成后均须成立。核验失败的请求不交付旧页，退出快照后安排重查。

判定所在的写事务以 `statement_support.answering` 保留本次出题所依赖的正反见证。写入后重核原要求，如派生要求改变也查新要求。拒答会连同本次判定、派生及修订一起回滚。依据未改变时仍按原判定规则、原修订检查和作用范围办。两种读法都需要这道检查，不新增包内凭据。复测见 `tests/test_candidate_pair_support.py`。回退到没有这道检查的旧程序前，必须隔离原件已经变化、尚未核清的案件。

两侧候选的端点展示只在同一事务或读快照内使用直接投影，原件显示格和账簿改写后的端点始终分列。只要存在卡、别名、残号、端点认定、旧版取消、有关记录的占位符或超出批限，就保留完整读取。账簿解释与冲正、内部调动仍共用原先的 SQL。原生开关在这里选择查询计划，不能把 SQL 查询时间归为 Rust 内核运行时间。核对方法见[两侧取行](research/62d3-compatibility.md#两侧题仍读原行现行端点与全部竞争)。

### 可单独复核的计算与停用的账户并集

以下边界按调用点划分。取用单个计算时，保留调用程序对输入、交易、证据和版本的裁决。

| 计算 | 适用输入 | 超界和使用限制 |
| --- | --- | --- |
| `page::pin`、`page::read`、`texts::Texts` | 逐页固定元组，在持有页期间借用字符串，入字典时按全部字节复核 | 保留页及词典的生存期和容量检查。散列与临时序号均不能作持久标识，类型或分配错误要传回 |
| `statement::same_statement_page` | `import_posting_overlap._identical_region` 先核同成员、同区域和列集。每页至多 1024 行，表头和原格对同一锚逐项相等 | 任何一页不同、条件不合或原生拒绝时保留逐对比较。完全相等只说明比较输入相同，不能减少真实付款的重数 |
| `ledger_index::ledger_index_page` | `journal_index._blocks` 同一来源每段至多 4096 个登记位置，保留缺号，按版本选择原行声明和卡号 | 只在两侧的表格版本、取消语义、字段和支持策略相符时逐页取用，超界走整页原读法 |
| `statement_scope::StatementScan`、`physical::PhysicalOrders` | 同一快照内先核账户范围，或已知物理顺序的完整成员 | 前者只能否证，仍先在全部持有人和文件上求重数。后者若有无法投影的成员、时间段或余额声明，交回原读法 |
| `pair_history::PairHistory` 及配对、冲正、时钟、身份和推理依据 | 依赖当前政策、原行、代表关系、历史回答及完整竞争 | 不能独立替换另一版本的业务规则。先对齐政策与旧案重放，再与独立读法逐条核对 |

`source_accounts::SourceAccounts` 只计算两个已经分别去重的非空 UTF-8 账户流的并集大小。不能从账户相同推出同一人或同一笔。`cases._dense_count` 在同一视图按字节顺序读来源，再读对应范围的普通事实。遇到容不下的第一个键，来源计一次，两侧相邻区间均不含该键。即使单键超过预算也向前推进。每页最多 8192 项。字典计费不超过 96 MiB，不能当成进程峰值上限。排序、数据库中间结果和多次扫描另计。原生拒绝即丢弃部分结果，用原查询全部重算。

`_DENSE_ACCOUNT_INDEX` 保持关闭。既有小补集先查至多 4096 行，超过时仍走完整投影。只有隔离试验强制进入并集路径，见 `tests/test_dense_account_count.py`。比较时两个入口都要计入普通事实、可见账簿、待定内部划转和已经解析的端点。若目标版本另列配对冲正，先核那一版本的来源集合。尚无足以启用新路径的串行耗时和内存证据。
