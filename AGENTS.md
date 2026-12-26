# FundsTrace 协作与验收

沿日常操作验证到用户能查回的结果。修复中断导入，要能证明重启后合格批次只入账一次、来源可追、撤回只消除该批影响。

## 开始、协作与权限

- 开工或扩围按 [CONTRIBUTING.md](CONTRIBUTING.md#候选入口与交接) 核实 checkout、分支、基准与候选 SHA、未提交内容和写区。新施工从核实的最新 `origin/main` 建短分支，接续保留指定候选和他人修改，不用 reset／clean 整理现场。
- 沿实际调用链做最小完整修改，覆盖根因、必要调用方、回归和文档。业务判定复用服务层，边界校验输入，使用时复核案件、授权、来源和修订。
- 提交、push、merge、Tag、凭据操作、外部写入及正式打包／发布须当前授权。获准提 PR 时默认交付待审版本。合并或开启自动合并须有维护者对当前修订的授权，核实最新 main、分支保护、阻塞讨论和 `PR required`。不自批、不绕过。`CLAUDE.md` 的常设授权仅按原条件适用于 Claude Code。
- 不改原 `fund-tracker`，不读其业务数据。遵守[私有数据边界](docs/source-boundaries.md)。仓库、Issue、PR、共享日志和截图不得含真实案件、身份、账户、交易、凭据、签名或私有许可材料。
- Write PR titles and bodies, review conclusions, GitHub comments, commit messages, hand-overs and reports in English only (维护者 2026-12-25 定). Quoted interface text, source headers and fixtures stay in Chinese, as do the product and these documents. Pushed commits are not rewritten for this.

## 工单与独立裁决

- 一单一个可验收结果，明确基线、假设、范围和回退条件。每个 checkout 同时只办一单，由一个执行线程独占。并行各用独立 checkout 和分支，登记不重叠的写区。公共文件由总规划排定先后，前一项合入后再接续。并行合入 main 时由总规划或其受托人指定一名集成者串行办理。
- 同题自证循环立即升级，可裁难点经两轮不同假设实测仍失败也须升级。仅总规划或其书面受托人经独立裁决后续派或换手。原执行者先退出写区，再交接原问、原件边界、失败证据、验收和写区。攻关者独占处理后交回裁决，不互相派单。遇越权或资金错误风险，暂停受影响操作。
- Codex 主线程对稳定施工候选安排独立子代理终审。审查全部交付差异，含未跟踪的新文件。阻塞项给出可复现触发、影响、位置、必要修复顺序和复验办法。结论绑定基准与候选，变化后只复查受影响部分。技术终审与 GitHub 审批分别取证。施工模型配置留在本机，提交署名和产品内模型另计。

## 目录与权威入口

按文件路径读相关规则与契约，不能假定从根启动或中途 `cd` 已加载子规则。后端读 [app](app/AGENTS.md)，G6 读 [static](static/AGENTS.md)，React 读 [frontend](frontend/AGENTS.md)，Electron 和根目录的 `desktop_backend.py` 读 [desktop](desktop/AGENTS.md)。跨目录调用同时核对两端。实质改变 Web 平台行为前查 CONTRIBUTING 固定的 Modern Web Guidance 和目标运行时支持。

## Code Review Rules

- 按操作范围核对 case/canvas、session/generation 与修订。换案、换画布、重绑或撤销使绑定失效时，立即撤下旧数据和操作入口，拒绝旧回调及后续写入。即使从 A 切到 B 再回 A，也不能复用旧授权。已提交任务仍归原案结算。
- 审查可能改变资金结论的转换。按[金额契约](docs/money-contract.md)用 Decimal 或定标整数分币种精算。v1 ID／金额用字符串，React 不转 Number。legacy 保留 ID 形态和十进制金额字符串。未知余额为 null，不把未知、冲突或区间补成确定值。
- 修复与测试、真值、分母或 CI 门槛同时变化时，核对新预期的独立依据。允许按新契约或经核实的真值纠错。不能只为通过检查而跳过失败、排除样本或放宽断言。

## 跨目录契约

- 原件、原观察、身份、经济事件、条件本金分层。派生重算不改原始事实、方向、交易时间和来源。
- `app/services/imports.py` 编排导入，流水、账户、来源、持久回执同事务。导入、案件包、多表删除失败整笔回滚并补偿文件。按[导入生命周期](docs/import-lifecycle.md)处理 P6，已提交回执只补标。提交请求已冻结（含自动提交）、原件和案件仍在的中断导入，启动时自动重做一次。版本变更或不明时，全新预览会自动提交且方式、映射与冻结请求一致才提交。不符合条件或再次中断，标记中断且不写业务数据。操作时间用 UTC，清理仅限已登记到期且无活动或来源引用的项。
- 改已登记原件读法的 PR 须升读法版本，将 `app/services/upgrade_reread.py` 的 `REREAD_GENERATION` 加一并注释代次变化，验证 P5 重读和一键退回。保留旧版解释与回执、`FUND_DATA_DIR`、`FUND_PORT`、数据库文件名和 `.fundcase` 边界。归档拒绝格式外路径，格式变化须证明兼容和回滚。
- FundsTrace 独立管理身份、进程与数据，不借用 Analytix 权限。bootstrap token 仅经父进程 stdin 和 Main 精确 origin 请求头传递，不进 URL、renderer、IPC、日志或导出。分发拒绝源码 synthetic，不带种子或业务数据。
- v0.1.x／v0.2.x 正常启动免激活，保留桌面认证、更新完整性和[历史密钥](docs/activation-history.md)。客户端仅带 SPKI 公钥，不内置信任测试钥。依中文 [LICENSE](LICENSE)、[许可说明](docs/licensing.md)及[第三方通知](THIRD_PARTY_NOTICES.md)保留历史 MIT 和既有特许，不扩大授权。

## 验证与交付

从 checkout 根目录执行，基线 Python 3.11、Node 22.22.1。按[影响范围](CONTRIBUTING.md#按影响选择最小充分验证)选择检查。规则文件是执行输入，核对加载链、引用和 CI 选择。

| 改动 | 通过依据 |
| --- | --- |
| 后端、G6 | 用 `.venv/bin/python scripts/test.py` 运行受影响用例。按风险验证精度、币种、跨案拒绝、失败恢复、撤回和旧数据。 |
| v1 | `.venv/bin/python scripts/export_api_contract.py --check` 及调用方回归。schema 有意变化时从 Python 同步生成 `contracts/` 两份输出。 |
| React、桌面 | React 跑 `npm --prefix frontend run build` 和 `npm --prefix frontend test`，桌面跑 `npm --prefix desktop test`。界面走实际流程，查整窗截图、控制台、键盘和溢出。安装链补目标系统入口，GUI、DPI 和恢复单独取证。 |
| 性能 | 按[复现步骤](docs/performance.md#复现)串行运行 `.venv/bin/python scripts/benchmark.py`，用 `--output` 指定新的 JSON 路径。`--check` 只证正确性。 |
| 发行 | 单独取得当前授权，依[桌面交付](docs/desktop-delivery.md)核实同版 Tag、Release、Windows x64 NSIS .exe、升级身份、默认卸载留数据和国内同版同说明。 |

仓库自动化、CI 和开发预览只用合成交易、临时库和隔离服务，不接业务实例或真实 Provider，不运行历史调试、修补或恢复脚本。正式业务和 Agent Harness 验收须用获准真实流水、管理员设置的原始表头和独立真值核对。仅在授权本机或逐台明确授权的 Windows 验收主机用隔离副本和本地模型，不覆盖原件或业务库，不外传真实材料。

交付时按候选、输入和环境说明待办去向、退步和证据位置。区分实测、复用与未验项。交付包内组件、用户入口可用、业务验收通过和已发布分别取证。

## 三域后台模型决策与验收

涉及导入映射、同笔折计、流向追踪、2+1 或业务评测时读[三域决策与验收](docs/decision-acceptance.md)。规则先办。模型建议、已核映射、实际入账分开判定。两首一致或复审有据仍须过未见题标定门槛，由程序回读同案、同源、同修订原件，核证整列或完整竞争范围，再按原业务提交条件办理。

保留已核结果，只计在交付入口办结并可查回的原决定，适用时验冷开和撤回。未决项原位标小黄点，按可改进、不可裁、未查完分别计数，均留在原分母。各域办理目标至少 90%，有据争取 100%。错采、误并、错金额、错误排除竞争均须为零。出错只回退致错的最小改动，无新原证或独立样本不扩大结论。
