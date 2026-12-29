# Rust 计算与支付流水接续

**状态为保全候选，未通过终审。** 本地工作树冻结，已停工、停队列，云端待接手。仅由指定云端主线程在 `codex/62d3-rust-ledger` 接续。不得重启本地施工、占用其他施工环境、向主线集成或发布。

原始基准为 `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3`。保全前共 143 个变更文件，另加本文。先核交接回报中的提交和根树对象，再用 `git diff --stat bdb6ea4567e3e54f00f3291c40e76a43e4cfded3 HEAD` 清点。保留原历史和验收标准。每个阶段将候选、已用输入、通过与失败及下一步记在同一接续记录。上下文切换后从末次记录继续。

## 目标与判据

1. 微信支付、支付宝和机构明细从预览、原行、提交、冷开到画布、撤回和案件包。保留订单、渠道、支付及处理时间等不同角色。双表有充分依据才折计。银行对应只提供可回查的线索。见[合成示例](../examples/wallet/README.md)和[读法](../automatic-import.md#微信支付和支付宝)。
2. 百万级旧库首次打开分记数据库升级、首次可查询、同账正式生效及后台补画。中断后重开核对完整状态，不以队列空或计数相同代替完成。
3. 特大案追加及撤回小文件，与全量重建逐项对比来源、身份、竞争范围、资金事件、折计、待核组和追踪。跨批、同批和更正均要覆盖。
4. 全案分析以相同输入、阈值和搜索预算逐字段核对。分币种精算，保留未知量、日期精度和冲突。记录墙钟、CPU、进程峰值及数据库预算。
5. 大案逐题分测原件、完整竞争、查证、推理及写回。保留两路首判、条件复审及[原标定门槛](../decision-acceptance.md)。只按实测卸载层数报告显卡结果。
6. 重读期间助手应能查上次提交的修订，写入成功后旧授权失效，回滚仍可查。实测大样本完整 P5 重读及退回。

交付端强制加载 Rust 计算模块。源码环境的独立参考读法用于差分。见[实现、研究来源与复测方法](../rust-compute.md)。不要用更少的样本、较松的判断或跳过未决项换速度。

## 接手顺序

1. 对照根目录和分区协作规则。使用 Python 3.11、Node 22.22.1、仓库锁文件及 `native/rust-toolchain.toml`。重新构建，核对模块携带的源码摘要。所有数据库和服务使用独立临时目录。云端源码交接只带公开源码与合成输入。
2. 先重跑银行来源和首开。前一版银行成员读取函数被同名的折计结果迭代器覆盖，触发 `TypeError`。现已拆为 `_source_members` 与 `_projected_members`，局部读页复查已过，完整重跑在排队时停下。同账升级、故障回滚、稀疏缺链页和全量重建一致性仍待验。
3. 首轮独审提出八项风险。已提交修订候选，逐项复验后再交独立技术复审。
   - 人工判分开后撤回竞争源，单对及整组裁决都要能保留、重开、随包恢复和撤销。
   - 同批内关联编号可在不同时间指向另一笔，金额相等与不同都要对照全算。
   - 不明确户主的同号记录及余额缺口不能跳过。互换重复时间、机构、卡号列不得改变结论。
   - 支付状态和方向冲突不入账。机构平台、两端账号类型、订单号与交易流水号分别核对。
   - 合成双表 3.57 元付款路径应为 10:02:01。原发生日期、银行处理时刻均保留，撤回订单后不补造付款时分秒。
   - 低精度环境的竞争金额必须精确到分。旧候选两档金额曾漏掉竞争，修订后两档金额在默认及低精度下均保持待核。
4. 不放宽原超时。支付端到端有三项通过，另三项到原限时仍在导入中，同标准复测已停止。早期分析差分曾中断。最近一组 92 项在第二项期间因交接中止，仅第一项完成。全套候选未验证。
5. 之后按下列入口复测应用启动、增量及分析，再测大案问答、桌面键盘翻页、切案和撤权。早期 160 万笔无历史登记合成分析三轮中位耗时为基准 50.48 秒、早期候选 5.87 秒，摘要相同。不可用作本候选旧库首开、完整问答或成品性能结论。

## 可复现入口

下列命令留给云端接手后按资源串行执行。通用基准的输入、重复次数和新输出文件遵循[性能复现](../performance.md#复现)。

```sh
.venv/bin/python scripts/build_native.py
export FUNDS_TRACE_NATIVE=1
.venv/bin/python -c 'from app import native, code_identity; assert native.core.SOURCES == code_identity.native_sources()'
.venv/bin/python scripts/test.py tests/test_native_first_ledger.py tests/test_native_journal.py tests/test_native_originals.py
.venv/bin/python scripts/test.py tests/test_wallet_statement.py tests/test_wallet_examples.py tests/test_same_side_pending.py
.venv/bin/python scripts/test.py tests/test_native_*.py tests/test_financial_membership.py tests/test_trace_identity_priority.py
.venv/bin/python scripts/test.py tests/test_reread_assistant.py tests/test_upgrade_reread.py tests/test_import_auto_resume.py
FT_BENCH_JOURNAL_ROWS=1599995 .venv/bin/python scripts/test.py tests/test_registered_question_scale.py -s
.venv/bin/python scripts/export_api_contract.py --check
out=$(mktemp -d)
for phase in startup lifecycle tied-ledgers reference; do
  .venv/bin/python -B -m benchmarks.large_ledger --rows 1600000 --threads 1 --"$phase" --output "$out/$phase.json" || break
done
.venv/bin/python -B -m benchmarks.large_ledger --rows 1600000 --threads 1 --output "$out/native.json"
npm --prefix frontend run build
npm --prefix frontend test
npm --prefix desktop test
```

`--startup` 走应用生命周期，`--lifecycle` 只重开数据库并追加、撤回，`--tied-ledgers` 增加模拟来源、余额和同刻记录。三者不能互相替代。交接前已记录原生严格 lint 和 3 个单测、29 项定向回归、前端构建、API 契约及 35 项 CI 配置用例的通过结果。前端仍有分块大小提示。各项记录来自分步候选，云端应重新绑定同一提交。

原始业务输入、独立真值、私有工具、旧库与写前日志、失败现场、实机截图、权重及构建产物仅在本地保留。云端用仓库内生成器、示例、测试夹具和 `scripts/model_portability_probe.py --built-in` 重建可分享的试验。设备探测已能区分集显和独显，Windows 推理尚未实测。真实业务、GPU 卸载和安装版须各自取得适用证据。

## 云端接续记录

2026-12-29 已接管。原始基准见页首，交接提交 `2aedf3c23245b5aa522ef6b7142dab6cdfa61202`，树 `76a29d4a62e65bd63c25cc4a534a8a016793881b`，直接父提交、143 个原变更文件和本文均已核对。保留该候选作优化前对照，不以早期计时代替。

- 每次恢复或压缩后先读本文和 `git status -sb`，检查在途进程、未提交内容、分支与远端 SHA，再接着做末项。仅在原云端单线程持续施工，不切换模型、不派单、不跨机。禁止 reset、clean、rebase、替换历史、强推、其他分支、PR、共享 CI 和发布。阶段及压缩前更新本文，按阶段提交，仅正常推送指定分支并用 `git ls-remote` 回读核对。受阻时保留本地提交和 bundle。保留失败与未决证据，阶段回报不代表完成。
- 逐项完成上列六项及八项风险复核。优先把实际入口的 Python 热点解析、转换和计算移入 Rust，验证原生调用，保留准确 SQL、独立参照、错误语义和退回。精度、币种、全部竞争、来源、生命周期及可逆性先于速度。按上列命令重建并校验摘要，用独立真值、逆向边界样例和全量重建核对，固定输入、资源和预算串行对比含 160 万笔的墙钟、CPU、峰值内存及完整输出。实测查证、硬件选择和重读中查案。限 4 核配额、16 GiB 内存，无交换空间。
- 只用合成资料。四份授权支付原件仅由另行提供的外部离线私有执行器验证实际构建，只接收安全汇总。不得探查封存材料，原件、个人资料、私库、原始日志与本机路径不得进入模型或仓库。不推断显卡、Windows、独立终审和发行验收。
- 下一步按锁构建交接版，重跑银行来源与首开，检查支付解析跨语言开销并以生产入口差分验证首轮 Rust 改动。继续复测中断的支付超时、92 项、分析及余下各入口。

### 普通金额与时间原生读取

交接版原生摘要 `06f3cb89bce2`，本阶段 `07dba5a5b6fe`。Python 3.11.18 开发锁、Node 22.22.1、npm 10.9.4 两份目录锁和 Rust 1.97.0 锁定构建成功。独立参照用 `FUNDS_TRACE_NATIVE=0`。原有解析版本、拒绝条件和精度不变。见[单元格对照](../rust-compute.md#支付表格单元格对照)。严格 Clippy 通过，首次 Rust 单测缺少动态链接的 Python 3.11 库，按解释器设置进程级库搜索路径后三项通过。全仓 rustfmt 检查发现原有 sheet.rs、staged.rs 排版差异，未混入改动。前端构建仍提示分块，首次多任务负载下有前端限时失败。交接版两项首开（含注入失败）通过，银行来源后续多项失败，该轮与重建重叠，须固定源码复验。

本构建新三项单元格回归均通过（双平台实际入口调用、金额含低精度和错误类别、日期边界），10 行参照生成器烟测通过。银行 tied_before 在新构建单独复现提交失败，不能归因于重建。首轮 React 712 通过、50 失败，含超时和元素未找到，保留原限时待单跑。下一步定位银行提交异常，复测完整来源和支付链。待外部基准完成后，仅对干净提交和摘要一致的扩展顺序执行授权汇总检查。仍欠固定输入大案各阶段、追踪及重读与退回。

### 银行单边凭证

前阶段 0c14292a 已回读。合成诊断定位到单边证明调用已移除的 _blocks，ImportError 导致导入回滚。改为每次最多 4096 条消费原始声明，读尽尾页再给 Rust 判定。tied_before、object 及新增 4096 个无关编号后出现唯一竞争的原生差分共三项通过，API 契约检查通过。旧运行失败不抹除。桌面首轮两个模拟下载探测失败、十个跳过，和前端均须独占复验。交接版受限汇总显示微信 843 关联、7 保留待核，支付宝第一次报告失联，待最终基准回执。候选未验。下一步固定源码重跑完整银行来源，继续核对支付示例，实施大案计算和资源预算优化。

### 重读和导入的资源上限

593a392f 已回读。Linux 同时核对可见 cgroup v2 的本组和祖先内存余量、CPU 配额及原有物理内存和负载限制。只收紧写入预算，保持助手预留和归还逻辑。实机可见 5 核，写入上限核为 4。test_write_resources 的 Linux、模拟设备和异常分支 12 项通过，macOS 实机项跳过，test_reread_memory_headroom 在跑。旧 bank0 进程仍持有修复前解释，wallet1 含首阶段支付回归，外部基准尚无支付宝终态。先收齐回执并复跑修复版，计时单独执行。

### 大案复验入口

fea68019 已回读。large_ledger 新增首次和稳定后流水页、追加预览和提交子阶段、数据库内存设置及实际执行的原生分析项目。子阶段包含在追加总时长中，不能累加。100 行合成原生、参照、应用启动三份完整分析摘要同为 6a6e64a9a720…，原生运行记录 cycles、fast_flows、outliers，参照无。另有登记历史的 lifecycle 追加三行、重开、撤回、重开后与自身初始摘要一致。均为冒烟，不计性能。下一步在源码稳定、无并行负载下串行做 160 万笔；先完成银行、预算、钱包复验。Linux b12548 二进制校验通过，内置合成问答仍待测。
