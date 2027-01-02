# FundsTrace 独立桌面交付

按任务阅读：[发布规则](#v01x-与-v02x-发布规则)、[安装与卸载](#安装升级与卸载)、[Windows 构建](#可重复-windows-构建与验证)说明现行入口与兼容约束；下方按日期／版本保留的候选记录只证明各自执行范围。历史包、旧失败和未执行项不随现行规则更新而改写。

## v0.1.x 与 v0.2.x 发布规则

FundsTrace v0.1.x 与 v0.2.x 正常启动**无需公钥或授权码**（维护者 2026-12-02 决定 0.2.1 沿用现做法）。发行与证据脚本接受 `v0.x.y` 标签，0.1.9、0.1.10、0.1.13 起要求的证据对 0.2.x 一律要求；升级基线的上一版为已发布的 0.1.17。每个实际版本 Tag 对应 GitHub Release，附 Windows x64 NSIS `.exe`，从 [Releases](https://github.com/Eysn0130/FundsTrace/releases/latest) 下载并安装。原生构建与安装结果以对应版本的候选清单和发布报告为准；下方历史记录仅对应各自源码。安装包未签名，不能声称完成代码签名或 Windows 全面兼容验收。

新版 Release 下载区仅上传 Windows `.exe`；Source code ZIP／tar.gz 由 GitHub 自动提供。验证报告、摘要清单和合成截图保存到本仓库专用证据分支 `codex/release-evidence` 的 `releases/<tag>/`；简短 Release 正文保留用户更新说明、兼容性提示和不可变归档链接，安装包名称、字节数、SHA-256 及验证明细在归档清单中核对。整理既有 Release 时，先核对长期归档，再移除非 EXE 附件；原安装包及版本 Tag 保持不变。

v0.1.6 已按此方式整理：[长期验证归档](https://github.com/Eysn0130/FundsTrace/tree/31c83a6baee8ff0a818f1c427babb526d3422a25/releases/v0.1.6) 保留原 12 个验证附件及整理前 Release 元数据。原 EXE 附件仍为 160013027 字节、SHA-256 `fc9c6513079b0ac456b0dabe47b0f8a175eaf9b3b62eceda77a8abddaf6776aa`，Tag 仍指向 `835d526f08901c03fb1d55c48791faeb8d4bea48`；整理没有重新构建或上传安装包。

Python 已移除产品许可门卫，`/api/license/info` 明确返回 `activation_required:false`，如实保留历史 `activated` 状态；`/license` 可直接进入系统。没有公钥、没有授权文件或存在损坏的历史授权都不阻塞业务，不生成测试授权来解锁。FT2／HMAC 验签接口、独立 `desktop/issuer/` 工具和已有材料保留，见 [历史授权维护](activation-history.md)。已发布 alpha.3 不随源码改变。

Windows 候选安装检查分别在首次解包与再次启动后关闭应用，查询当前安装目录下的 Harness Node 可执行文件。再次启动时须实际观察到本次主进程的直接子进程及宿主就绪记录，退出后须在限时内归零。查询不可用、未实际启动或进程残留均不能证明清理成功。验收只记录数量，不按进程名结束程序。这项检查独立于后台复审容器的网络和转储验收。

## 安装、升级与卸载

0.1.13 候选新增三条独立验收链，当前仅实现验收工具；实际 Windows 结果须绑定后续 run、源码提交和安装包 SHA，不能从本地合成检查推断通过：

- `test-windows-standard-user.ps1 -FreshInstallOnly` 在独立普通用户安装当前 EXE。第一次正常 GUI 启动前不存在数据库或偏好，不能先 seed；确认默认空案、免激活、正常认证及退出后，才生成合成兼容 fixture、合并指定测试偏好，并执行格式、重装和卸载保留检查。fresh 报告明确标记 `mode:fresh`、`current-seeded`，与旧版升级报告分开。
- 既有升级链仍由固定公开 0.1.12 的已安装后端创建旧案和旧案件包，再覆盖到 0.1.13；原账户、画布、金额、来源、设置和旧包恢复断言保留。新的 CI-only 格式工具通过已安装 frozen backend 的公共接口核对 CSV/XLSX/XLS/ZIP、冲正链、迟到冲突及无扩展名案件包恢复；开发生成器的 xlwt 不进入运行锁或冻结包。
- 升级后后端会按 P5 把旧版导入重读成新修订：同样的流水换新的流水 id 和批次 id，追踪和画布边随之重映射。所以升级、重装、应用内更新后的核对和卸载后的保留核对，都先应答工作台首屏、等两个旧案的重读落定（`none` 或 `current`），再按流水号比较行与事实（到分）、批次分组、追踪、画布快照、主账号、身份号和原件字节；只允许分配的编号本身变化。保留核对失败时只写固定标签（如 `retention:flow-facts`）；生命周期每一步失败，最后一行日志都写出步骤名、该步自己的固定原因和诊断。
- `candidate_recheck_run_id`、`candidate_recheck_sha256`、`candidate_recheck_bytes` 必须同时指定。独立 Windows run 只读下载首次唯一 artifact 中的同一 EXE，校对来源提交、原始清单、解包文件全集和 native manifest 后重新运行 fresh 与升级链，报告 `rebuilt:false`；不重建、不进入 Release transfer 写入路径。

0.1.13 起发布证据要求成对声明 `checks.freshInstallerLifecycle` 和 `freshUserCompatibilitySha256`。新增 `fresh-user-compatibility.zip` 只收固定报告与报告声明的截图，逐项对应原候选摘要；0.1.12 及更早归档沿用原合同，若显式声明 fresh 证据则同样严格验证。0.2.1 起还要求 `checks.inAppUpdate` 为 `passed` 并附 `updateUserCompatibilitySha256`；`update-user-compatibility.zip` 收入应用内更新账户的全部报告和截图，重开归档时按构建时的同一套规则再读一遍。三条链仍只证明 Windows Server 2022 自动化与合成案件，不代表 Win10/11 实机、DPI 或 SmartScreen 验收，安装包仍未签名。

- 保留 `com.eysn.fundstrace`、FundsTrace 产品名、appId 派生的注册表键及**当前用户**安装范围。标准 NSIS 引导显示已安装版本；安装目录可以选择。使用新版 EXE 覆盖安装，由同一注册信息找到旧卸载器；不另建 Analytix 安装身份。
- 安装替换、静默／交互卸载前，检查选定及注册的旧安装目录。仅向该目录中精确 `FundsTrace.exe` 路径的窗口请求正常关闭，等待所属进程退出；Main 通过 stdin EOF 停止自己的 Python 后端。占用或检查失败时交互 Retry／Cancel，静默返回非零；不按 Python／Electron 名称强杀。
- 覆盖安装时旧卸载器把安装目录下的顶层条目逐个移入 `安装目录\.removing`（同卷改名；安装器和应用以安装目录为当前目录也不受影响），再经 `\\?\` 路径整体删除；Harness 运行树最深处超过 MAX_PATH，NSIS 自带的逐文件改名删不掉。任一条目内有文件被占用时已移出的条目移回原处、旧卸载器中止，静默安装以退出码 2 结束，不弹看不见的对话框；普通卸载同样经 `\\?\` 删除。升级时运行的是已安装版本自带的卸载器，所以这只对带此改动的版本成立：v0.1.17 及更早没有 Harness 运行树，模板卸载器照常可用；此前构建的 0.2.x 内部候选覆盖升级仍会失败（静默安装以退出码 2 结束），须先手动卸载并手工清除超长路径残留。
- Windows“已安装的应用”和程序目录提供卸载入口。`deleteAppDataOnUninstall:false`，默认保留 `%APPDATA%\FundsTrace` 中的案件、上传、设置及历史授权。不要把用户数据放进安装目录；卸载后重装会继续使用同一数据目录。删除真实案件须由用户另行明确操作。
- 顶部更新入口支持显式检查、版本说明、用户确认下载及重启安装；普通退出不会自动安装。使用 FundsTrace 独立 HTTPS 更新记录和安装包完整性检查，详见 [国内下载与应用内更新](domestic-downloads.md)。旧版也可从同项目 Release 或官网下载 EXE 覆盖安装；不套用 Analytix 的更新源。

[installer.nsh](../desktop/installer.nsh) 和 [installer-processes.ps1](../desktop/installer-processes.ps1) 按需适配 Analytix 安装根进程范围和生命周期设计，使用 FundsTrace 自身身份、per-user 范围和正常关窗策略；未引入其大型 React＋WebView2／WinForms 引导器。来源基于只读 commit `c7d2a370855a8d371c61c32cc2422515b9404ef2` 的 [NSIS hook](https://github.com/Eysn0130/analytix/blob/c7d2a370855a8d371c61c32cc2422515b9404ef2/build/standard-win-installer.nsh)、[原生引导器](https://github.com/Eysn0130/analytix/blob/c7d2a370855a8d371c61c32cc2422515b9404ef2/installer/winforms-bootstrapper/AnalytixWinFormsBootstrapper.cs) 和 [更新器](https://github.com/Eysn0130/analytix/blob/c7d2a370855a8d371c61c32cc2422515b9404ef2/src/main/gui-updater.ts)。Apache-2.0 版权、修改通知及许可证随包保留；本轮不修改 Analytix。

## 运行与数据边界

[desktop/main.cjs](../desktop/main.cjs) 负责窗口、受限导航／下载和自己创建的服务。受 sandbox 和 contextIsolation 保护的 [preload](../desktop/preload.cjs) 暴露展示偏好 get/set/remove、固定更新动作、固定[模型下载](#本地模型后台下载与-16-gb-检测)动作及状态订阅，并仅转发固定的工作台 `ready`／`failed` 单向通知；Main 校验窗口归属、主框架及当前精确 origin，只将案件选择、线型、标签、证件／照片显示开关和侧栏宽度写入 `userData/preferences.json`。同一文件里的 `fund_window_state` 和模型“自动下载”开关 `fund_model_auto` 由 Main 独占，renderer 的偏好 IPC 不能读写这两项。随机端口和临时 session 不变；不持久化 token、流水、快照或任意 renderer 键，不提供通用 IPC。G6 `/` 保留完整业务，`/analysis` 为分析，`/workspace/` 为共享 React 试点。0.2.1 的普通桌面案件库在 Electron 自身 `userData/data-v2`，不读取、迁移或清理旧 `data` 中的案件。数据不写入安装资源，不打开 Analytix 数据根。保留单实例，窗口尺寸以当前显示器的 DIP 工作区为准。

首次打开在工作区内居中采用接近16:9的比例（上限1440×810 DIP），正常最小1280×720，工作区更小时同时收紧最小值。用户可自由改变比例；主窗口的正常尺寸、位置与最大化状态保存在同一用户的 `preferences.json`，由 Main 独占管理 `fund_window_state`，renderer IPC 无权读写。调整窗口后及关闭前保存，下次从启动页恢复；分析子窗不覆盖主窗口偏好，最小化与全屏不作为下次默认状态。显示器断开或DPI变化时按当前工作区限制可见窗口，不用临时受限尺寸覆盖用户偏好。`fund_sidebar_width` 在用户拖动结束或键盘调整后保存，跨随机端口重开仍恢复；较窄工作区临时限制显示，不永久缩小原宽度。偏好无效或不可写时应用仍使用可操作的默认布局。

[desktop_backend.py](../desktop_backend.py) 从 stdin 读取严格的 `{protocol:1, token, dataDir, synthetic}` 后才导入应用。随机 token 只经父进程管道和 Main 持有的精确 origin 请求头传递，不进入 URL、argv、renderer、日志或导出。后端绑定 `127.0.0.1:0`，Main 健康检查后才加载页面；冻结后端拒绝 source-only synthetic 模式。

Main 继续丢弃 sidecar 的 stderr，不把未经清理的 traceback 落盘。导入失败、中断恢复和 sidecar 未捕获的异常，只按[导入生命周期](import-lifecycle.md#回执回滚与明确恢复)所述，在数据目录 `logs/diagnostics.jsonl` 记录异常类名和各帧的模块名、函数名、行号，不记文件名、路径、消息和数据；sidecar 只在数据库模块加载后才记录。

桌面认证仍覆盖页面、API、静态资源，核对 token、精确 Host、Origin／Fetch Metadata，并设置 CSP／no-store。独立 session 拒绝未知网络、导航、窗口和权限；renderer 保持 sandbox、contextIsolation、webSecurity，关闭 nodeIntegration。免激活不削弱本地服务归属认证。[Electron 安全规则](https://www.electronjs.org/docs/latest/tutorial/security)

正常退出走 Main → stdin EOF → 后端关闭，超时只终止所持句柄的归属子进程。服务崩溃显示故障。持久任务恢复仍由 Python 服务负责：下次启动时已提交（含自动提交）、原件留存且案件仍在的中断导入自动重做一次（见导入生命周期），其余中断任务等用户确认；重做在工作台页面及首屏数据请求（`/`、`/api/cases`、`/api/stats`）返回后才开始预览和写入，轮询不算，最长等 60 秒；程序已更新时按当前版本当作全新上传预览，预览不占写锁；安装版的代码身份（版本与源码摘要）来自构建时写入后端的 `code-identity.json`，读不到时视为已更新，`scripts/build-windows.ps1` 用 `desktop/tests/backend-identity.cjs` 核对目录候选里的这个文件与 build-manifest.json 的 `codeIdentity` 一致；窗口退出 hook、普通案件崩溃重开与导入进行中恢复是不同证据。[app 生命周期](https://www.electronjs.org/docs/latest/api/app)

下载使用原生保存对话框，处理取消／中断，拒绝任意远程 URL；服务生成成功和磁盘落盘完成分别处理，不自动打开下载 HTML。[DownloadItem](https://www.electronjs.org/docs/latest/api/download-item)

### 隔离模型试用

源码桌面显式启动 `--model-trial` 时，Main 为当前进程创建临时资料和会话目录，偏好仅存于本次内存。普通启动隐藏试用入口，已安装应用拒绝此参数。配置由 Main 从 `FUNDS_TRACE_MODEL_ENDPOINTS` 读取，经私有 stdin 传给同一 sidecar。主线隔离配置使用 `d1-2b`、`d3-nano` 和 `qwen35-9b` 三个不同的数值回环 HTTP 端点。对照配置可显式用 `d3-lite` 替换第二首判，回执记录实际角色，单份配置必须只含其中一套组合。未配置端点时仍可回查规则和待核状态。退出关闭归属 sidecar 并清理试用目录。

导入栏供选择原表区、表头行和起始列，流水核对栏使用当前案件、画布和原卡。两首判收到有界原证，两侧有可核差异才调用。Qwen 关闭思考，在有引用的判断与可核原证冲突时复审。试用返回原列或原行的回查建议，正式导入和资金结论仍使用产品原有核证与确认流程。模型进程由试用操作者独立启动，试用模式不下载模型，也不向外部服务传输案件数据。

导入模型对当前可区分的物理列逐列判断支持、反证或未知。说明安排在对应物理列旁，同一原文只展示一次。确定判断须共同引用原列及确实写明该列用途的原件说明，产品复读并核实声明。竞争列仍未知时保留待核。已登记自动映射与当前原件说明有冲突时，隔离试用保留预览并拒绝提交该映射，供重设映射和重新预览。

两首判独立读取同一首包。样值保留原行、类型、空格和缺格、前导零、零值和同值组。可明确识别的业务原词可保留，账号等原值以本次同值组表示。复审读取双方原答、原据和争点，程序核证结果保留在路由侧。普通导入核对最多复审一次。隔离实验可在导入的 `layout-review/model-trial` 请求显式附 `?experimental_review_read=true`。全区已扫描且发现未展示的首次差异时，复审可从所列位置补读一个原行。服务重查当期预览修订、原件摘要和表区，只交付该行的候选原列形态。两次复审推理共用已有请求时限，补读结果仍须经过原声明核证与整区试算。

Mac 隔离验证宿主可在进程内授权特定原值核对，绑定案件、修订、原件摘要和物理取证范围，并提供经宿主验证的本机推理端点。余额核对只返回可回查的来源角色，笔后时点仍按原件核定。同笔核对可就现有原行进行只读对照，正式事件沿产品原核证。原值授权由隔离宿主登记，普通桌面启动和 HTTP 请求均不登记该权限。

以上两段描述隔离试用入口。安装版从 `modelRuntime` 取得本机运行时。导入预览在规则未决时对原表头和原值提问，首轮与复审的口径见[判定回执](api-contract.md)。安装版核对卡在打开时先核对已有清算说明，唯一可证明的对应关系由规则直接办理。其余支持的同笔问题、待核去向的对方账号或卡号列可按当前原件、窗口和修订排队。这里只核证单行所填的对方列，追踪去向本身不派题。字段核证不能据此认定本金去向，未证的去向仍在原位待核。

复审先独立作答。两票仍需原件核证。查证轮可查看首判候选、直接回答或调用同案只读工具，最终仍须核证原件。关闭核对卡后停止发起下一次请求，过期回执不能写入。原行与模型原答不进共享日志。`desktop/models.cjs` 的 `reviewEnabled()` 表示资源是否齐备，不能代替宿主隔离检查。Windows 上 `official_review_host.WINDOWS_REVIEW` 只在已取证的系统版本上打开（见下文 Windows 隔离宿主一节末），其余版本（含 Windows 10）复审关闭，只有两路首判；不得将本机桩测试或 CI 隔离回归写成这些版本已启用复审。

复审宿主经按次回环网关取用补证工具，工具契约为 MCP。网关在 `/mcp` 以 streamable HTTP 应答，每个 POST 一条 JSON-RPC 消息，回普通 JSON；没有事件流、批量和服务端会话，GET 与 DELETE 一律回 405 且不触及本次复审，POST 的鉴权沿用同一把按次 Bearer 密钥。已登记的方法为 `initialize`、`notifications/initialized`、`ping`、`tools/list` 和 `tools/call`。握手（`initialize`）成功之前只接受 `server/discover`、`initialize` 和 `ping`：版本探测回 JSON-RPC `-32601`，不算未登记方法；其他请求（含 `notifications/initialized`、`tools/list`、`tools/call`）一律拒绝，复审失败，阶段记 `mcp_request_unregistered`，所以从不握手就读不到原据。握手确定版本后不再接受第二次 `initialize`（会话内没有重新协商），同样记 `mcp_request_unregistered`；握手之后再来的版本探测也按未登记方法处理，复审已结束（已有终答或已失败）后再来，与其他 POST 一样被拒并使复审失败。其余方法、其余通知、未登记的工具和图像通道上的 `tools/call` 一律拒绝，本次复审失败，失败阶段 `last_review_stage` 记 `mcp_request_unregistered`；批量和不合 JSON-RPC 形态的消息、模型尚未提出或已应答过的读取、走错通道的读取、范围或修订已变的读取同样被拒，阶段为 `review_unavailable`。先发生的失败保留它的阶段码。`tools/list` 只列本次复审获准的工具，见证页工具 `read_source_witness` 的入参 `page` 的枚举即本次登记的列页，调用方借出的产品工具见下一段；宿主以 `mcp__fundstrace__read_source_witness` 呈现给模型，请求形态白名单按此名逐字核对，模型改用另一个登记名发起调用时阶段记 `native_stream_rejected`。`tools/call` 只应答模型刚提出的那一次调用且须同页，沿用范围绑定、时效核对和 64 KiB 上限。每次复审可取证的总次数默认等于登记页数加 1，不按页限额（单页时两次可都读同一页），调用域也可在 `review_counterparty(..., tool_budget=N)` 另行给定；图像原格核对显式只给 1 次。模型提出调用时先核范围、后核预算：所要列页不在登记范围内即按超出范围拒绝（阶段 `review_unavailable`），即使该调用同时也超出预算；范围内但超出预算的调用被拒绝，本次复审失败，失败阶段记 `tool_budget_exceeded`，失败的复审不出回执。默认值依据 2026-12-04 的实测：固定版本 Harness、真实网关与本机 b12548 Qwen3.5-4B，5 个合成任务在对话与 Responses 两条路由上各跑两遍，结果一致。测量时默认值仍是 1，为了看到模型自然要读几次，仓外的测量驱动对每次复审直接传 `review_counterparty(..., tool_budget=4)`，把预算临时放宽到 4；在这个放宽的预算下，按产品调用方的提示与列页构造器生成的单页任务（子账户列、原表方向）分别读 0 次和 1 次，单页 `P1` 的对方账号列任务读 2 次（读 P1、再读 P1），两页任务读 3 次（P17、P33、再读 P17），都成功作答，读的次数都不超过页数加 1；后两项若用当时的默认值 1，会以 `tool_budget_exceeded` 失败。现行默认值（页数加 1）提交后，只用真实模型复跑过单页 `P1` 的对方账号列任务，对话与 Responses 两条路由各一次，都取默认预算 2、读两次 P1 后 `terminal_matched`，当时握手门和版本头核对已开启；其余测量任务没有在现行默认值下复跑。页名看起来像列号时（如登记 `P17`、涵盖第 17 至 18 列），模型读完后会去要“下一页” `P18`，网关按超出范围拒绝，任何预算都过不了；产品调用方都只登记单页 `P1`，这一点只作记录。成功回执沿用原结构并补记 `tool_budget`、`mcp_methods`（各方法次数）与 `mcp_versions`（按序记每次版本交换：`server/discover` 探测所带的版本 `offered`，不是日期形的记 null，及网关回的 `-32601`；`initialize` 所请求的 `asked` 与网关回的 `answered`）；`initialize` 的 `protocolVersion` 不是 `YYYY-MM-DD` 形的字符串时拒绝，阶段为 `review_unavailable`；握手确定版本后，此后每个 `/mcp` POST 都须带 `MCP-Protocol-Version` 请求头且只有一行、等于确定的版本，比较前去掉值两侧的空格和制表符（RFC 9110 的字段值不含两侧可选空白），空值、逗号相连的多个值和其他版本仍不相符；该头在读请求体之前核对，请求体损坏或不是 JSON 时同样按版本不符处理；只有确定版本早于该头出现的 `2025-06-18`（即 `2025-03-26`、`2024-11-05`）时才可不带，带了仍须相符。不符、多行或该带未带都回 HTTP 400 与 JSON-RPC 错误 `-32000`（`Bad Request: Unsupported protocol version`，不回显请求值），本次复审失败，阶段为 `mcp_protocol_version_rejected`；握手前的 `server/discover` 不核对该头，GET 与 DELETE 仍回 405、不触及复审。固定客户端在已实跑的各次中都先探测、再握手，`initialize` 之后的每个请求都带该头，2026-12-04 实跑在握手门和版本头核对都开启时照常通过；`witness` 记 `tool`、`mcp_method`（仅经 MCP 时）、`page`、`call_id_sha256`、`result_sha256`、`headers`、`data_cells`、`source_sha256` 和 `revision_sha256`，多于一次时全部列入 `witnesses`；图像原格核对的回执是另一组字段，没有 `tool`。过渡期内仍装载插件工具的 profile 以旧名 `read_source_witness` 经 `/read_source_witness` 取证，网关同时接受，两个名称各自只能走自己的通道。图像原格核对（`pdf_cell_review`）不随 0.2.1 发布，也不迁到 `/mcp`，仍只走插件通道，只在 Mac 源码隔离试用里可达。原因是代码本身决定的：其一，随包的模型清单 `desktop/model-manifest.json` 只有三个 GGUF 权重，没有视觉投影文件（mmproj），随包模型读不了图像，换哪种通道都一样；其二，迁到 `/mcp` 是协议改动：网关的 `tools/call` 现在只回文本，要回图像就得加 MCP 图像内容块，宿主把 MCP 图像结果转成模型请求的写法还没有实跑过，`PixelExchange` 的请求白名单钉的是插件通道的说明文字和附图轮次，得随带视觉投影的实跑重定。入口方面：冻结／分发的后端拒绝 `modelTrial` 和全部复审授权字段，打包应用遇 `--model-trial` 直接退出，Electron 宿主也从不转交 `officialPdfCellReviewFile`，所以安装版走不到这条通道。`_PIXELS_PROFILE` 钉住含 `witness-tool.mjs` 的四个 profile 文件摘要，宿主切到 MCP、删掉插件工具后，这条通道在试用启动时就被拒绝，不会悄悄失效。它的观察结果另记 `channel`（`transport` 为 `plugin_tool`、`distribution` 为 `mac_source_trial_only`、`reason` 为 `no_vision_projector_in_shipped_models`），并显式只给 1 次读取。

调用方可以给一次复审借出产品自己的只读证据工具：`review_counterparty(..., tools=(ReviewTool(name, description, input_schema, run), …))`（`official_review_wire.ReviewTool`，或具有这四个属性的对象）。`input_schema` 由调用方按题封闭：一个对象，`additionalProperties` 为假，取证参数全部必填，可选用枚举、限定范围的整数、短记录代码或声明过的限长查询文本，无参工具没有键。名称为小写字母开头的 `[a-z0-9_]`，不超过 47 个字符（宿主的 MCP 客户端只完整保留 64 个字符以内的 `mcp__fundstrace__<name>`），不得与 `read_source_witness` 重名；说明不超过 400 个字符，单个字符串枚举值不超过 96 个字符。网关在 `tools/list` 里列出见证页工具（若有登记页）和这些工具。固定版宿主的 profile 没有配 `toolOrder`，所以宿主按模型看到的名字逐码元排序后交给模型；请求白名单按同一顺序逐字核对这份定义，与借出顺序无关。模型每轮只能提一个调用，并行调用即拒。网关拒绝未借出的工具。取证参数按原始调用核验，布尔值不能充当整数。参数不合规或领域拒绝目标（例如用 `compare_columns` 比较同一列）时只回规则说明，不回显所交值。参数可以改正：连续第三次或一次复审累计第五次不合规，才以 `tool_arguments_invalid` 结束（`official_review_wire.CORRECTIONS_IN_A_ROW`、`CORRECTIONS`）。同样参数的重复调用不再执行，回一行指向已有结果，第二次重复即收回工具。网关在自己进程里（复审容器之外）调用 `run(arguments)`，返回 `(text, summary)`：`text` 原样交给模型，与见证页同口径计入客户端估算和模型上下文。放不下、或放下后留不出终答的 1024 个词元时，结果整条不送达、不截断，网关回一行说明并在下一轮收回工具，由模型按已读证据作答；窗口将满时先行收回工具。见证页放不下仍以 `witness_over_budget` 结束。`summary` 是不超过 1 KiB 的小字典，进回执。产品自己的工具装回执时（`investigate.as_review_tools`），放不下的出处和计数只记总数（`cited_total`、`numbers_total`），不因回执的大小让一次读成的调用失败。`run` 在网关的请求线程里同步调用，须在复审截止前返回，复审进行期间不得等待调用方持有的锁。工具可声明 `limit`（一条结果最多多少字，供网关估算余量）和 `optional`（只供定位，如本案数据库、知识库和 Wiki）。`run` 抛出可能自行恢复的失败（`busy`、`io`、`snapshot_closed`、`knowledge_unavailable`）时先重试两次。仍失败的，这一次调用按没有查成处理，网关回一行固定的话，复审继续：`optional` 工具回“没有查成，不等于没有查到”，本次复审不再执行它；其余工具回“这一次没有查成，是工具自身的原因”，同样参数不再执行，换参数或改用其他工具仍可查。这一行只含工具名，不含原件内容、参数和异常文字。两类合计一次复审最多告知三次，第四次以 `tool_failed` 结束；没有读到的结果不能作答案的依据。告知之后答“判不出”的、给了答案而调用方未采用的、以及第四次告知而结束的，调用方都记为未查完（`investigate.UNREAD`），按登记的次数上限重问。以下情形不论出自哪个工具都立即结束复审、不重试也不降级：题目已变（`stale`、`binding_invalid`、`region_not_in_preview`），超时或被用户、关机打断（`investigation_timeout`、`investigation_interrupted`，各按自己的原因重问，不算工具故障），原件已变或读不回（`source_unavailable`、`source_unreadable`、`source_changed`、`source_missing`）。`run` 抛出其他异常或答非所形，都是上面所说的一次没有查成，不静默当作查到空结果：异常带固定的 `code`（小写字母开头的 `[a-z0-9_]`）时记该代码，否则记 `unclassified`；返回不是 `(非空文字, 小字典)` 这一对（元组或列表）、`summary` 里有非字符串键、NaN 或无穷、嵌套超过 16 层、或序列化后超过 1 KiB 时，记 `result_shape`（`summary` 里的元组按列表记）；异常的文字一律不记。结束复审的那一次的代码记入 `last_tool_failure`。每一次执行失败的工具名和代码记入 `tool_failures`（同一调用被重复、已告知不可用的工具再被调用时不另记，结束复审的那一行照记）：复审完成时在回执里，未完成时在 `last_review_paths` 里。两种情况都按 `review_failed_tool_<工具名>`、`review_tool_failure_<代码>` 计入该次尝试的 `model_attempts` 计数，只有名字和代码，供在用户电脑上诊断是哪个工具、哪种失败。回执中开放文本仅记摘要与长度，超出登记写法的句柄只记长度，未通过参数结构校验的调用只记形状。摘要区禁止记录姓名、账号或金额原文。宿主的模型客户端估算和模型侧上下文检查都计入借出工具的定义。不借出工具时，复审与此前逐字节相同。工具在容器外执行，复审容器的边界、管道和自检都不变。

**调查与交卷（`investigate-v17`）**

复审先独立盲判，进入调查才核对实际首包、题目和首判。两首分歧或任一首低于门槛的待判问题需要匹配的调查终答。未冻结的旧建议在冷开及确认时核对原题、原件、修订和调查回执，缺交保留历史与未决状态，不自动补发。模型在取证调用前写了一句话的，网关丢弃这句话、照常核验并办理该次调用：这句话不作答案，不进宿主、后续轮次和回执，该轮记 `text_dropped`。首次退卷、提前正文与完整混合交卷共用一次终答纠正。正文与交卷混在一轮的内容一律丢弃，只有本题原件读取已通过正式引文和回送核对、申请仍有效且有剩余预算时，才允许撤工具后另交规范答案。交付角色原件时，须在该题下同时回送候选和已核本方列的原格。补取列样本须有实际非空原值。仅查表结构、普通 SQL、拒查说明、同额计数或号码位置均不满足此条件。重交资格与终答引文、采用资格分别核验。原终答已退回一次的，再混合或提前交卷即结束。另有两种交卷各退回一次，不占这次纠正，取证次数和时限不变：一是正文混着交卷而本题原格还没有读到的，回一行请它先读所依据的行，此后没有读到原格的终答一律不收（`native_stream_rejected`）；二是由程序核对行支持答案的题（`VerdictSpec.citable`），依据写了不支持该答案的代码或漏了必需的，回一行说明什么依据有效，再错就照收，由程序拒绝该答案（`review_citation_invalid`）。次数记入 `verdict_handed_back`。

首次请求逐路核对实际发送的字节摘要、长度、输出量及服务报告的输入量。复用被前台打断的同题答案时，须核对运行时修订和两份实收回执。独立盲判只见原题，后续调查才展示两路首判选项、各自把握度、实收量、复审原因和盲判结果。允许复审否定全部提案。复审把握度由复审独立报告，不能借用首判分数。案件库查询只供定位，须由本题的原件工具核实依据。

- 见证页读取与成功取证合用 `tool_budget`，默认值为登记页数加借出工具数再加一。参数被拒和交卷都不消耗取证次数。带产品工具的调查在用完次数或剩余时间仅够作答时，下一轮撤掉所有工具（`budget` 或 `time`）。此时再请求工具，包括交卷工具，均以 `tool_budget_exceeded` 结束。
- 显式指定 `verdict-v2` 的题（导入的列用途题和对方账号题也在内）在有工具时单独调用 `submit_verdict`，结构不合规退回一次，再错记 `verdict_invalid`。接受后由网关回放规范化答案作为宿主结束轮，不再问模型。有工具时提前用文字交卷，或已登记答案结构却收到无法解析的提案，默认模式下撤工具重问同一轮一次（`early_answer`）。撤工具后只收一个按同一 `json_schema` 生成的 JSON 对象，沿用交卷校验，失败没有下一轮。宿主按 JavaScript 规则回放等值把握度（如 1.0 写为 1、1e-5 写为 0.00001）不改变原始判定。
- 追踪对方题的 `counterparty_spec` 指定 `trace-counterparty` 规程。调查前按 [登记摘要](../app/services/decisions/procedures.py) 核对 [规程](../resources/review-skills/trace-counterparty/SKILL.md)，只随本题注入正文。缺失或不匹配时记 `procedure_mismatch`，不发送本轮。规程与调查版本须纳入对应题的标定和绑定，不能凭协议回归启用采用。
- 成功回执的 `tool_count` 包括见证页和所有已应答的工具调用。`tool_calls` 按序列出产品工具的名称、参数记录、调用标识和结果摘要、字数、`summary`、耗时、MCP 方法及含页读的序号 `sequence`。调查的 `review_tool_calls` 只计终答核对相符的调用链，含退回、交卷。`review_tools_executed` 和 `review_tools_forwarded` 分别计已返回有效结果的取证调用和已送达模型请求端的结果，按次计，不按格计。退回、交卷、合成结束轮不增加这两个数，同一结果随重问再次发送只计一次。普通调查和结构化调查都按实际末轮记录 `review_final_constrained`，提前文字作答触发的重问只记 `review_early_answer`。
- 未完成时不产生成功回执，保留实际进度、`review_stage_*`、取证与交卷拒绝次数、提前作答及强制末轮路径。模型违反调用要求或交出无效答复记 `investigation_reply_invalid`，结构化题同轮多调用记 `investigation_mixed_turn`，相同绑定不重复办理。宿主终答错配、调用链或计数矛盾（`receipt_mismatch`）、MCP 协议失败和无法读出的流保留为 `investigation_unserved`，流未完成记 `investigation_interrupted`，允许后续重试。超预算记 `input_over_budget`。以上均不能作为采用依据。

以上是网关一侧已完成的部分。Mac 试用宿主（`LocalOfficialReviewHost`）未切换：它仍只认 `package.json`、`cordis.patch.yml`、`stdin-task.mjs`、`witness-tool.mjs` 这四个插件 profile 文件，它的运行路径走不到 `/mcp`；经 `/mcp` 取证的是下文的成品复审宿主。握手序列已于 2026-12-03 随固定版本实跑核对：在本机解出固定的 `0.2.3-alpha.2` 运行树（四项钉住摘要相符），以合成 profile（此前 Mac 余额 profile 加一项 MCP 客户端，streamable HTTP 指向本次网关的 `/mcp`）经产品 `LocalOfficialReviewHost` 对真实网关和本机真实模型复审，实际依次为：`server/discover`（`_meta` 与 `MCP-Protocol-Version` 头都提出 `2026-07-28`）回 `-32601`；回落 `initialize` 请求 `2025-11-25`，网关回 `2025-11-25`；`notifications/initialized` 回 202；GET 事件流回 405；`tools/list`；此后各请求头带 `2025-11-25`。网关认的版本为 `2025-11-25`、`2025-06-18`、`2025-03-26`、`2024-11-05`，请求其中之一即原样回送，请求其他版本一律回最新的 `2025-11-25`（规范建议回服务端支持的最新版），回执 `mcp_versions` 记下请求与回送。`2026-07-28` 不加入版本表：该修订没有 `initialize` 握手，改由 `server/discover` 协商并逐请求携带 `_meta` 信封，固定客户端只在探测里提出它，与网关现有的握手语义不同；探测被拒后客户端按其 SDK 落到旧握手，回落经 `mcp_versions` 可审计。协议版本清单其余部分依据只读核对上游源码与 MCP SDK 2.2.0。这两个版本号与 `official_review_host.py` 中 `SUPPORTED_RELEASES` 的对应关系如下。`4b399c39a6d1479cd84ca591b4d7c88e24d38a96`（pi-ai `1.3.0`）对应上游 `0.2.3-alpha.2`：该版源码副本的 `pnpm-lock.yaml` 摘要为 `dbe5dc43…37d1`，与此项固定的锁文件摘要相同；锁文件把 MCP 客户端解析为 `@modelcontextprotocol/client` 与 `@modelcontextprotocol/core` `2.2.0`，文中“MCP SDK 2.2.0”即指这两个包（同一锁文件另有 `@modelcontextprotocol/sdk` `1.31.0`，属于与复审无关的子代理包）。这是对源码副本的只读核对，已安装镜像仍由其离线清单约束，未另行比对。`cd5ef8148158c3a752a658978873241fdf8e2bbc`（pi-ai `0.84.2`）与上述两个版本号对不上：它的上游版本号和 MCP 客户端版本均未核对，就 MCP 契约而言属于候选，未固定，握手序列和协议版本清单不适用于它。现有六个调用域都只登记单页 `P1`、取默认预算 2：普通账簿（`ordinary_book_review`）、普通记账（`ordinary_posting_review`）、原表方向（`import_source_direction_review`），以及同经 `subaccount_choice.observe_choice` 的子账户列、`opening_name_response` 和 `reported_residence`。它们的 `read` 回调每次都重新核对时效，不限次数。各次结果累计进后续原生请求，整体仍受 128 KiB 请求上限约束（单次结果上限 64 KiB）；同一列页可被再次读取，模型在两轮中复用同一 call_id 也会被接受，网关对这两点都未作限制。多轮请求形态已随固定宿主实跑核对：上述三次读取的任务在对话与 Responses 两条路由上每轮请求都通过白名单。图像通道只支持一次读取。

成品复审宿主（`official_review_host.ReviewHost`）与上文的 Mac 试用宿主并存，供普通启动的后台 2+1 使用，试用宿主及其回执不变。它运行全产品统一的那一份 DeepSeek Harness（`@deepseek-ai/dsh` `0.2.3-alpha.4`，上游 `da0d9842…`），入口是上游已编译的一次性入口 `lib/bin.js`，任务走 stdin，终答走 stdout；Harness 包零改动，其中没有 FundsTrace 的插件。复审 profile 在 [desktop/review-runtime/profile](../desktop/review-runtime/profile)：`package.json` 不选任何 bundle，`cordis.patch.yml` 只插入 15 行（计时、模型服务与本机提供方、会话存取、系统提示、工具注册、代理循环、MCP 客户端和一次性入口），上游以后在默认组合里新增的行不会自己挂上；内置工具、子代理、技能、工作流、网页提供方、官方模型路由、会话日志、会话落盘和遥测都不在其中。会话数据行不挂持久化后端，一次复审的会话只在内存里。模型只经本次网关的对话路由可达，工具只有网关 `/mcp` 上列出的那些（见证页工具和本次借出的产品工具）；宿主只支持对话协议，同一时间只跑一次复审。宿主交给 Harness 的环境是白名单，共九个变量：`HOME`、`DSH_HOME`、`TMPDIR` 与 `XDG_CACHE_HOME`（指向本次复审临时目录里的三个子目录）、`PATH`、`DSH_TELEMETRY_DISABLED`，以及本次网关的端口、按次密钥和剩余毫秒数。profile 里模型请求的超时、流空闲超时与工具调用超时取这个剩余时间，MCP 握手的启动超时固定 15 秒；剩余时间变量缺失时 Harness 的配置校验不过、直接退出。

复审可加载的文件是同一份已核验运行包的子集，登记在 [official_review_runtime.py](../app/services/official_review_runtime.py)：79 个包加每个平台 1 个原生包，在 macOS arm64 上是 9,227 个文件、约 69 MB，整包约 630 MB。这份清单是 macOS 上契约测试实际加载的包，加上 Harness 的插件加载器从命令行包 `@deepseek-ai/dsh` 找到它们所经的清单链，另有 `undici`：复审不加载它，知识库查证带着封锁外联的代理变量启动时，Harness 要靠它才能启动。它不是各行依赖声明的闭包（闭包另有约 88 个云厂商 SDK 之类的包，复审从不加载）。Windows 上的实际加载集尚未实测。换 Harness 版本时重新导出的办法写在该模块的文档串里，契约测试全部只在子树上运行，子树不够用时它们会失败；知识库查证的启动另由 `tests/test_knowledge_agent.py` 在同一子树上验证，须一并运行。`stage()` 在构建时从运行包复制出这棵子树并保留运行包自己的清单；`verify()` 只接受恰好是这棵子树的目录：清单所列的每个文件都在且摘要相符，没有清单外的文件、没有空目录、任何位置都没有符号链接或其它重解析点，复审包根下也没有嵌套的包；整份运行包因此不被接受。清单本身的摘要与 Node 的摘要取自 `desktop/harness/runtime/reviewed.json`（测试保证两处相等）。宿主对子树与 Node 的整树校验在每个宿主实例上做一次，此后每次复审只复核 profile 的两个文件；本机实测整树校验约 0.5 至 0.7 秒。平台只登记 macOS arm64 与 Windows x64。Windows 的隔离宿主见下一段；开关 `WINDOWS_REVIEW` 按系统 build 决定，build 取自 kernel32 的文件版本（`sys.getwindowsversion().platform_version`，不受兼容性清单影响），只在 `WINDOWS_REVIEW_BUILDS` 所列版本上打开。关闭时 `ReviewHost.available()` 回 `review_isolation_unavailable`，`run()` 以同一阶段码拒绝。macOS 上沿用试用宿主的同一份沙箱规则：只许写本次复审的临时目录，只许连本次网关的回环端口；这份规则不限读。

Windows 后台复审在每轮临时目录内新建独立工作区。创建时只向当前用户赋予该工作区及其子项的访问权。随后只对这个新工作区执行既有的容器写入授权和低完整性标记，不更改临时目录的上级权限。仅能修改访问列表的用户可能没有[设置完整性标记所需的权限](https://learn.microsoft.com/en-us/windows/win32/secauthz/security-information)。工作区创建或标记失败时停止复审，不改用管理员启动。仅清理本轮临时目录时使用 Windows 扩展路径，宿主与 Node 仍使用常规路径。交卷前必须完成清理，清理异常时拒绝该次答复。验收用普通桌面账户，在创建者可以写入文件但缺少该标记权限的临时目录下验证两次新建、复审和退出。

Windows 的[用户模式本地转储](https://learn.microsoft.com/en-us/windows/win32/wer/collecting-user-mode-dumps)独立于崩溃上报。W2 托管机实测（2026-12-16，windows-2022 与 windows-2025，fail-fast 崩溃）：只要有 LocalDumps 键就给所有程序写转储，不论键里有没有值、是不是只给别的程序设了子项、崩溃上报有没有被机器组策略关闭；按用户的崩溃上报排除和按用户的 LocalDumps 项都挡不住；机器级给复审 Node 设 `DumpCount` 0 才挡得住；容器内的普通崩溃（访问违例）不留转储，Job 先结束了进程。所以容器准备时和每次交付复审材料之前按最不利的读法读 LocalDumps：没有键（`absent`）；生效的那一层（有复审 Node 子项就看子项，没有才看全局）明确写了 `DumpCount` 0（`off_for_review`）；或两层里出现的每一个 `DumpFolder` 以及系统默认的用户 `CrashDumps` 目录，沿目录链接与重解析点解析到底后都在本机固定磁盘上（`local_folder`）。这三种照常复审，结果记入容器 `facts.local_dumps`；任一目录解析为共享盘、映射网络盘、非固定磁盘或读不出时停止本次复审（`local_dumps_configured`、`local_dumps_unknown`）。每次准备复审时，在这些本机目录里删掉复审 Node 自己名下的转储（`dumps_removed`、`dumps_left` 只记计数，不记目录），真卸载时删默认目录里的。残余：极少数内存类崩溃会在用户本机留下一个小转储，存在到下一次复审开始；卸载后，管理员自定义的本机转储目录里若还留有，产品不再清理。已知边界：路径解析依赖系统，若链接途中有一级目录当前用户读不到，系统只解析到能读的那一级，判据按这一级判断。只读位置与驱动器类型，不记目录，不改机器配置。

Windows 隔离宿主（[review_isolation_win.py](../app/services/review_isolation_win.py)）按 W2 零外联裁决的方案二实现：Harness 与一个容器内中继在零能力 AppContainer（容器名 `FundsTrace.BackgroundReview`）里运行，同在一个 Job 里（关闭即杀、活动进程上限 2、内存上限 3 GiB、未处理异常即退）；子进程只继承三个标准流句柄，没有控制台；环境变量为白名单，应用数据与临时目录都指向本次复审的临时目录，中继不拿按次密钥。容器对复审子树与 Node 只有读与执行权，对本次临时目录有修改权（低完整性标签）；子树里有任何链接或重解析点即拒绝。查链接、给容器加读权限和崩溃上报排除由 `Container.prepare` 做（`facts` 记耗时 `prepare_seconds`）：已解开的子树（开发与测试）在宿主首次可用性检查时做一次；随包归档在解到新文件夹后做一次，时机见下文 `prepare()`；崩溃上报没能排除（文件名不是专用名或系统调用失败）即不复审，原因码 `crash_reports_not_excluded`；应用升级后重新启动即重做一次。复审用的 Node 以专用文件名 `fundstrace-review-node.exe` 运行（与随包 Node 同一字节、同一摘要），并对当前用户从 Windows 错误报告中排除（`WerAddExcludedApplication`，不需要管理员），只涉及这个文件名，不影响用户的其它 node.exe；`facts` 记 `crash_reports_excluded`。Windows 安装包里，`scripts/build-windows.ps1` 从同一份 Harness stage 生成复审子树 `files/`、`profile/`、`relay.mjs`、`realpath.mjs`，由 [runtime_archive.py](../scripts/runtime_archive.py) 打成 `resources/review-runtime.tar`（收据见下文 Agent 面板一节）；以这个文件名复制的 Node 单独留在 `resources/review-runtime/`。electron-builder 的 `afterPack` 核对归档摘要，并把这个 Node 与 `harness-node` 的 `node.exe` 各按 `reviewed.json` 的回执摘要核对。Main 经 [host-policy.cjs](../desktop/host-policy.cjs) 的 `reviewRuntime` 把三个路径作为 `modelRuntime.review` 交给后端：`archive`（`resources/review-runtime.tar`，files/、profile/ 与两件支持文件）、`unpackRoot`（模型文件夹旁的 `r`）和 `node`（`resources/review-runtime/fundstrace-review-node.exe`）。真正卸载（不是升级时旧卸载程序的那一次）由 `installer.nsh` 的 `customUnInstall` 删除容器 profile 与崩溃上报排除项；升级后下次启动的准备步骤会重新授权、重新排除。唯一出口是一条本次复审随机命名的命名管道：受保护 DACL 只含当前用户与本容器 SID、低完整性标签、拒绝远程客户端、首实例创建；对端按进程令牌核对为本容器、能力数为零才转发到本次回环网关，否则丢弃。Harness 启动前，中继先在容器内自检：本进程在 127.0.0.1、127.0.0.2、::1 开的金丝雀与 203.0.113.7:443 都必须连不上（只接受明确拒绝或超时），解析域名只接受权限拒绝或超时，资源耗尽和不明错误都停止复审。[Node 的 dns.lookup](https://nodejs.org/api/dns.html#dnslookuphostname-options-callback) 也可能在文件描述符不足时返回 ENOTFOUND，该码单独不能证明隔离；中继在网络名之后再解析一次 `localhost`（hosts 文件），这次解析成功时 ENOTFOUND 才算拒绝。Windows Server 2025（build 26100）上容器内解析就以 ENOTFOUND 结束，2022 为超时；W2 托管机实测该名字只在进程内被过滤平台拦下，从未到系统 DNS 客户端服务。这个对照单独不能证明隔离：在 26100 上，“被拒”与“这台机器本来没网”结果相同；隔离由回环金丝雀被拒、管道可通，以及容器内连文档保留地址 203.0.113.7:443 被立即拒绝（各版本结果一致）共同证明。经管道向网关发一次 GET 必须读到完整状态行，HTTP/1.0 或 HTTP/1.1 的状态码必须恰为 405；容器外对每个金丝雀先连一次作阳性对照，结束时容器带来的命中数必须为零。任何一步失败都不启动 Harness，宿主以 `review_isolation_unavailable` 结束，`facts` 记停在哪一步与原因码（不含路径和值）；到点或取消记 `review_interrupted`；宿主返回时已过截止时刻、网关又没记下更早的失败时，网关自己也记 `review_interrupted`。容器内的 Node 带 `--preserve-symlinks --preserve-symlinks-main` 并预载 [realpath.mjs](../desktop/review-runtime/realpath.mjs)：容器令牌读不了盘符根、原生 realpath 被拒，该模块在被拒时回答规范化的绝对路径，只在无链接的树里成立，宿主在每个宿主实例首次可用性检查时核过一次；它与中继 [relay.mjs](../desktop/review-runtime/relay.mjs) 按摘要登记在 `official_review_runtime.SUPPORT_FILES`。Harness 包零改动、零自写插件。模型运行时经 `official_review_host.create_review_host(review)` 拿到宿主。宿主的 `prepare()` 负责准备复审树：归档没解或标记缺失时，先删掉旧的 `v-*` 文件夹，再用 Python `tarfile`（`filter='data'`，只收普通文件和文件夹，文件操作用 `\\?\` 长路径）解到 `r\v-<archive_id>`（标识只由 `official_review_runtime` 的回执常量推出）；然后用 `official_review_runtime.verify()` 逐文件核对；解到新文件夹后重做一次容器准备；核对通过才建标记 `v-<id>.ok`。解包或核对失败就删掉重解，连续第二次失败（`unpack_failed`、`verify_failed`）锁存；不支持的目标、路径超长、磁盘不足、取消或容器准备失败（`unsupported`、`path_too_long`、`disk_full`、`cancelled` 或容器的原因码）一次即锁存。锁存后 `available()` 回 `review_isolation_unavailable`，直到应用重新启动。`prepare()` 从不抛出异常：未预料的文件系统或核对错误一次即锁存为 `prepare_failed`；耗时与结果记在 `host.prepared`。`available()` 只做轻量判断：开关、目标有回执、归档在、未锁存；开关关闭时不解包。`run()` 遇到未核对的树会先自行 `prepare()`，仍不成立就拒跑。`model_runtime.lease()`（`ModelRuntime` 与 `StubRuntime` 都是）在租用锁之内、provider 创建之前调 `prepare()`，所以每次租用都逐文件核对，且不占复审时限；没有 `prepare` 的宿主（未接入的平台、测试替身）跳过这一步。在租用锁之内调用的原因是 `run()` 不持准备锁，复审之间的串行要靠租用保证，否则核对失败会删掉正在运行的复审所用的树。

现有证据只是回归证据：[review-isolation.yml](../.github/workflows/review-isolation.yml) 在 GitHub 的 windows-2022 机器上（管理员账户，另以一次性普通用户、中文用户名配置目录、`%LOCALAPPDATA%\Programs\FundsTrace 复审\resources` 路径各跑一遍）用真实 Harness 跑全套契约：有效组合恰为 15 行，直接裁定、读页、不给工具、超预算、两道页面上限、到点与取消（2026-12-10 运行 48553718560：第 20 秒取消，整次复审 21.3 秒结束；到点 20 秒的复审 20.3 秒结束）、复审内容不落盘、子树篡改被拒、管道拒收非容器客户端，以及自检的阳性对照（管理员给本容器开回环豁免后，自检拦下、零生成请求，历史断言未覆盖本机计词请求）。W2 正式取证按顾问裁决 R5 分两处（套件在 [scripts/w2-evidence](../scripts/w2-evidence)，托管机部分由 [w2-evidence.yml](../.github/workflows/w2-evidence.yml) 手动运行）：要改系统设置的项目只在 GitHub 一次性机器 windows-2022 与 windows-2025 上做（防火墙开、关、托管策略三态拒绝矩阵，安全审计 4688/5156/5157、DNS 客户端日志与 pktmon 按时间窗判读，Defender 实时防护开启下复审，回环豁免自检，fail-fast 崩溃与本地转储矩阵，真卸载痕迹）；验收云电脑（Win11 25H2/26H2）只在原样状态下以标准用户令牌实跑拒绝矩阵、失败路径、事实回读与安装、真卸载痕迹，不改任何系统设置。未覆盖：Win10 实机、第三方安全软件。

开关按已取证的 build 打开（`WINDOWS_REVIEW_BUILDS`）：20348（Windows Server 2022，GitHub 托管机全套 W2）、26100（Windows Server 2025，GitHub 托管机全套 W2；Windows 11 24H2 与它同一 build，经用户决定（12-17）按与 25H2 同内核推断放行，未在 Win11 24H2 实机取证，发行说明写明“24H2 未实机验证”）、26200（Windows 11 25H2，验收云电脑 12-11 实跑 W2 拒绝矩阵）、26300（更新的 Windows 11，验收云电脑原样实跑）。其余版本复审关闭：Windows 10（19045 等）、Windows 11 21H2–23H2（22000、22621、22631）。已知限制：第三方安全软件（杀毒、主机防火墙、EDR）可能改变 AppContainer 与命名管道的行为，未取证；遇到时自检会拦下复审（`review_isolation_unavailable`），两路首判照常。发行说明须写明这两条。

网关随之有五处变化。其一，网关把自己的截止时刻交给宿主，宿主到点终止整个进程组；宿主另有 `cancel()`，供应用退出时立即终止在途复审，此后该宿主不再接受复审。宿主返回后，网关随即关闭本次会话（此后不再读原件、不再转发模型回合），并掐断仍在途的模型请求；Windows 上关断唤不醒另一线程里的接收，网关最多等 1 秒即按未完成收场，不再等到模型侧超时。宿主为未跑完的复审报出的阶段码由网关原样记入 `last_review_stage`：到点或被取消是 `review_interrupted`，隔离不可用是 `review_isolation_unavailable`。其二，三域复审入口 `_completion` 的 `before_request` 可缺省（不绑定可变来源的复审没有可再核对的时效），并接受 `on_generation`：只有到达 `terminal_matched`（流中写明复审模型，且宿主终答与该模型生成的文本一致）才回调一次。带列页、读取回调或来源绑定的复审仍必须给出时效回调，缺省即拒绝。其三，宿主声明了上下文窗口时（成品宿主为 16384，即 `official_review_wire.CONTEXT`），网关量两道上限：第一道按宿主模型客户端（pi-ai 1.8.0）的估算，提示、工具定义、各次工具调用与各页按每 3.5 个字符一个词元累计，不得超过窗口减去 256 再减 4096 即 12032，超过后该客户端会压低输出预算，网关本来也会拒绝那份请求；单页 `P1` 的工具定义占 81 个估算词元，所以提示加一次调用加一页约可容 41,800 个字符。第二道用模型服务的 `/tokenize` 量真实词元，加 256 的输出预算和 512 的模板余量（未经实测标定）不得超过同一窗口，即题面、工具说明与各次结果合计 15,616 个词元。中文题面通常先到这一道。两道上限在启动 Harness 之前先对提示量一次。Windows 先在本地估算字符预算，待中继自检与本地转储策略检查通过后才向本机模型提交提示计词，随后再核对转储策略、授权和剩余时限。超出预算以 `prompt_over_budget` 结束，不启动 Harness。此后每次把列页交给宿主之前再量，超出以 `witness_over_budget` 结束，模型不会读到这一页。没有声明窗口的宿主（试用宿主与测试桩）不受这两道上限约束，仍只有 64 KiB 的单页上限。域在构造列页时把页改小并明示“未显示完”不在这里，仍待各域办理。其四，宿主给出隔离事实时，回执记入 `isolation`（macOS 为沙箱名、profile 名与 Harness 版本）。其五，回执的 `runtime_revision` 对成品宿主是上游提交号 `da0d9842…`，与试用宿主的两个旧提交号不同。

以上的证据分两层。常规检查里，[test_official_review_mcp.py](../tests/test_official_review_mcp.py) 用声明了窗口的桩宿主覆盖两道上限（估算恰为 12032 时通过、12033 时拒绝，并核对送去计词元的正是网关拼的文本）、提示预检、时效规则、隔离事实入回执和宿主阶段码。[test_official_review_runtime.py](../tests/test_official_review_runtime.py) 在登记了运行包位置的 macOS 上，用真实 Harness、真实网关和脚本化的模型端点、且只用子树，跑通：`--dump-config` 的有效组合恰为登记的 15 行；直接裁定、读一页后裁定、不提供工具、超预算；估算恰为 12032 的页两轮请求的输出预算都保持 256，12033 的页在网关被拒，读两次贴近上限时三轮都保持 256；模型不作答时到点终止与取消（均确认 Harness 已把请求发到模型）；读一页的复审结束后临时目录里既没有提示也没有页内容；多一个文件、多一个链接、改一个字节的子树被拒。[review-isolation.yml](../.github/workflows/review-isolation.yml) 在 GitHub 的 macOS 机器上按锁文件取运行包后跑这份契约测试，首次通过之前它不算证据。2026-12-10 另用合成任务经成品宿主、真实网关和本机 b12548 的 Qwen3.5-4B 各跑两遍（当时尚未加提示预检与工具定义一项）：不带列页与带列页的直接裁定均为 `terminal_matched`、读 0 次；要求先读 P1 的任务读两次 P1 后 `terminal_matched`（默认预算 2）；预算给 1 时以 `tool_budget_exceeded` 结束；截止时刻设为 3 秒时约 3.3 秒结束、无回执。Windows 上的运行与零外联证据未取得；成品业务入口尚未接到这个宿主。

三域的思考复审在首判租约未到期时使用同一份总预算，从最初取得租约起最多 300 秒。Qwen 按需加载、独立作答和多轮查证共用这个截止时间，补查不续期，已到期或被明确缩短的授权不延长。普通短答仍按原时限。网关先核对固定版本宿主发来的 256 词元请求，再按本机模型的剩余上下文分配思考和答案空间。总额度中为答复保留原有的 256 个词元，其余才可用于思考，每轮重新计算并记录两项额度。思考流在网关内滤除，不写入会话、下一轮或回执。

后台判题的复审另有按轮固定的思考额度（`review_counterparty` 的 `reasoning`，`official_review_wire.Reasoning`），与上一段“用尽剩余上下文”的方式二选一。额度是固定的词元数，分三处配置在 `app/services/decisions/review.py`：复审盲答、补查中仍可调用工具的轮次、补查中只能作答的轮次；取 0 即该类轮次不思考，请求与不设额度时逐字节相同。三个数写进复审绑定版本名，改任何一个都使旧回执不再结清同一问题。当前三项都是 0，取值只在开发集选档、未见题确认后单独提交修改，一次改一项。额度加在答案原有的额度之上：题面与答案共用 16384 词元，其中一次答案最多 7680，思考另占，单轮最多 16384，合计不超过复审模型服务启动时的 32768 上下文；因此开思考不会让原来送得进的题面变成超预算，也不会因为题面长而缩小思考额度。同一类轮次每轮额度相同，不随对话变长而变化。思考流在网关内滤除，不进入宿主、后续轮次、回执、诊断或日志；回执的 `native_turns` 逐轮记 `reasoning_budget_tokens`（含 0）与 `max_tokens`，有额度的轮次另记 `reasoning_deltas`（被滤除的思考分片数，模型服务大致每词元一片，只是计数），`forwarding.reasoning` 记两类轮次的额度，此时思考开关逐轮不同，不再列入 `fixed_fields`。额度为 0 的轮次若模型仍流出思考，按 `native_stream_unreadable` 拒绝。网关读不了后端返回体时（这一情形、模型身份帧不符、思考内容格式坏等）统一记 `native_stream_unreadable`：它不算模型作答出错，调查路径记 `investigation_unserved`，会重问。导入方向单列题的解码设置（重复惩罚）只在不思考时核对过，作答轮次有思考额度时不追加。时限不随额度变化，超时仍是弃权。模型服务是否按 `reasoning_budget_tokens` 截止思考并照常作答，用 `scripts/review_reasoning_probe.py` 在目标机器上以合成题核对；核对通过之前不得把任何一项额度改为非 0。

复审宿主发来的模型请求只用于结构核对，不进入模型。网关沿用原白名单逐字核对请求结构，原有拒绝一律保留；核对通过后丢弃宿主的字节，按本次复审登记的预期结构自行序列化一份再转发（`fundstrace-compact-v1`）：键序固定为预期结构的构造顺序，分隔符为不带空白的 `,` 与 `:`，非 ASCII 字符不转义，UTF-8 无 BOM；对话协议的首个用户轮次一律写成纯文本 `content`，宿主写成文本或单段内容数组都得到同一份字节。所以宿主一侧的键序、空白、转义写法和编码（含 BOM、UTF-16/32）不影响送到模型的字节；输出预算的其他数字写法（`256.0`、`2.56e2` 等）和重复键仍按原规则拒绝。网关在请求末尾追加登记过的固定字段，与直连路径 `_completion` 取齐：`temperature` 0、`seed` 取直连路径的同一常量、`cache_prompt` 默认 false（同一调查内的续轮按下文逐次登记），以及关闭思考的模板开关 `chat_template_kwargs` `{"enable_thinking":false}`（直连路径用同一开关经 `/apply-template` 渲染，并核对提示以空思考段结尾）；宿主自带这些字段（`chat_template_kwargs` 不论取值）或任何答案格式字段的请求不在白名单内，照旧拒绝。本机模型服务的启动参数不在仓库内，各次试验各自启动，因此温度、种子、提示缓存和思考开关这四项（以及无工具请求的答案格式）以网关追加的字段为唯一依据，不依赖服务端默认值。这句话只对这几项成立：聊天模板本身、惩罚类采样参数（重复、频率、存在惩罚）以及其余未登记的采样设置仍取模型服务的启动值，网关没有固定它们。思考开关于 2026-12-03 用合成请求在本机 llama.cpp b12548 与固定权重 Qwen3.5-4B（sha256 `217002fa…9c14`）上实跑核对，只记布尔与计数：默认启动（思考自动）时，不带开关的 `/apply-template` 渲染以开放的思考标签结尾、不含空思考段，带开关则以空思考段结尾、多 2 个词元；对话与 Responses 两条路由都以 200 接受四个固定字段，不带开关时分别流出 249 段（无工具，256 词元耗尽，结束原因 `length`）和 79 段（带工具）思考，带开关时为 0 段；以 `--reasoning on` 启动时开关同样生效；以 `--jinja --reasoning off` 启动时（此前 Mac 上 Harness 路径试验的启动方式），带与不带开关渲染逐字相同、输出相同，带开关的同一请求重复 5 次只得 1 种输出。网关对思考文本本来就失败关闭：对话流中非空 `reasoning_content`、Responses 流中的思考事件和 `length` 结束都使复审失败，不会把思考当作答案。模型身份须在接受任何输出前得到证明：Responses 流中凡是写了模型名的帧（帧本身或其 `response`）都必须写 `qwen35-9b`，写别的或写 null 即拒绝；直到并包括 `response.completed`，若没有任何一帧写出模型名，同样拒绝；仅 `response.created` 未写模型名不算拒绝理由。本机 b12548 的 Responses 流只在 `response.completed` 写模型名，2026-12-04 经固定版本 Harness 实跑不带列页的合成复审为 `terminal_matched`。对话流按同一规则证明身份：写了模型名的分片都必须写 `qwen35-9b`，直到 `[DONE]` 前至少要有一帧写出，否则拒绝；本机 b12548 每个对话分片都带模型名，实际不受影响。不带工具的复审在调用域登记了答案结构时（经 `_completion` 进入的复审使用直连路径的同一份 schema，`review_counterparty` 可传 `answer_schema`），在固定字段之后追加顶层 `json_schema`，写法同直连路径；带工具的请求不追加，未登记结构的复审也不追加。该约束由 `OfficialReviewProvider(..., answer_format=)` 配置，取 `json_schema`（默认）或 `none`；本机模型服务的对话与 Responses 路由接受四个固定字段已如上实跑；顶层 `json_schema` 的实际支持尚未随真实模型实跑，合成回归只证明网关发出的字节。真实模型实跑清单通过之前，经复审宿主得到的复审结果不计入办结。`answer_format` 开关只留作实跑时的单因素对照，对照结束后删除落选的分支。答案格式约束目前是部分达成：经 `_completion` 进入的调用域（余额、对手方、同笔、追踪，以及导入参照试用的 `reference_policy`）已约束；直接调用 `review_counterparty` 的无工具请求没有登记答案结构，仍未约束，后续从 `desktop_official_pair` 起步补齐。多轮复审的后续轮次含模型服务生成的 `call_id` 和 `item_id`，所以“多次运行送到模型的字节一致”只对首轮成立，比较后续轮次之前须先对这些标识归一；合成回归里的桩模型每次返回相同的标识。盲判和收尾交卷从头计算，同一次带工具调查的后续轮次复用前文，实跑须记录各轮耗时。回执的 `native_turns` 逐轮记录 `request_sha256`（宿主发来的字节）、`forwarded_sha256` 与 `forwarded_bytes`（送到模型的字节）、`added_fields`（本轮追加的字段名）和 `response_sha256`；顶层 `native_wire_sha256` 仍是宿主首个请求的摘要，新增 `forwarded_wire_sha256` 为送到模型的首个请求的摘要，`forwarding` 记序列化版本、固定字段的取值和 `answer_format`（`mode` 为 `json_schema` 时附 `schema_sha256`，为 `none` 时附原因 `no_schema_registered`、`tools_offered` 或 `disabled_by_configuration`）。序列化标签仍为 `fundstrace-compact-v1`：它只描述写法（键序、分隔符、转义、编码和首轮写法），追加了哪些字段由每份回执的 `fixed_fields` 与 `added_fields` 自述。追加思考开关后，同一复审送到模型的字节和 `forwarded_sha256` 与此前不同，跨版本比较转发哈希须同时比较 `fixed_fields`；旧回执不改写。这些字段记录的是网关发出了什么，不证明模型服务已按其生效；模型服务回 4xx 时本次复审只落 `review_unavailable`，没有回执，原因要看模型服务的日志。图像原格核对走同一条转发路径：结构核对沿用它自己的规则，转发的同样是网关的序列化并追加固定字段，没有登记答案结构。判断“本次提供了工具”以登记的列页为准；未登记列页的复审里模型发起的任何工具调用都按超出范围拒绝，阶段为 `review_unavailable`。按次密钥按字节比较，`Authorization` 含非 ASCII 字符时与其他错误密钥一样被拒，不影响持钥方的复审。

隔离试用首次上传可先用已核实的表区说明或交易表中的唯一「本端账号」类原列准备完整映射。产品须验证原件覆盖、竞争列、方向、币种和正式试算的每笔两端，随后沿原有物理映射确认与新修订提交。预览保留原件摘要、表区和用于直判的原列及说明位置。物理映射的历史解释与重放合同继续适用。交易日期与同一原行的交易时刻可由现行解析规则合成，记账时间保持独立来源角色。

材料分类可独立回查各成员、物理表区和 PDF 原页。试用表区可读取有界全列统计、末行与首次分歧位置。模型提出的原列和说明通过完整试算后可生成新的正式预览，提交成功的导入回执记录决定来源和物理位置。

PDF 原页预览使用试用运行环境中的 Poppler。单页文本账簿须由固定版本 pypdf 与 Poppler 分别核实可见原文、账户、币种、逐行金额和开闭余额，才可按 `pdf-text-ledger-v1` 入库。超出范围、缺工具或依据不足的 PDF 保留为原件复核材料。

明确两侧、金额和币种的受限单页 PDF 可把可见原行与位置登记为来源观察。账簿归属或余额口径待核时，观察不参与正式流水或账簿计算。日期、数值及页面坐标都沿原页回查。

同笔核证保留各侧原始账面观察，事件统计使用一个已核证事件。追踪可对原卡里的多笔交易求联合条件区间，来源时钟不可比时留待核。已受理事件和区间实录可以按案件和回执 ID 重启查询。此查询返回当时的原件摘要和结果，当前事项可从原卡重新核证。隔离实录留在该运行数据库。

延迟同笔使用独立清算原件绑定双方各自的流水和账簿。适用的独立说明明确只证实一对时，可从锚行确认这两条原观察，其余竞争记录继续待核。相符的单对旁证可与完整说明并存。来源或反证变化时，按仍有效的原件逐对重算。原时钟、对向余额与其他同额观察可分别回查，时钟不可比时不报告时差。卡号或户名查询在当前案件内回读带有效期的登记原行。卡号入口支持完整数字编号，保留前导零。多个登记保留各自账簿分支，选择的追踪流水和结果受登记期间、案内原据和当前修订约束。

## 本地模型后台下载与 16 GB 检测

当前清单共四份 GGUF 权重（9,971,661,440 字节，约 9.3 GiB，llama.cpp b12548），由已安装应用的 Main 在后台下载，安装包不含权重。`d1-2b` 和 `d3-nano` 负责首判，`qwen35-9b` 负责条件复审，`qwen3-embedding-06b` 仅用于检索。离线恢复验收先核四份摘要。移出一份后重开，面板显示已暂停和进度百分比，验收脚本回读的 `ready/total` 应为 3/4。导入匹配文件后，状态恢复 4/4，下载入口隐藏。Windows 存放在 `%LOCALAPPDATA%\FundsTrace\models`，不放 Roaming，以免漫游配置文件同步约 9.3 GiB；文件夹名取现有用户数据目录 `%APPDATA%\FundsTrace` 的名字，不引入新的 appId 或品牌名。`LOCALAPPDATA` 不可用时，退回 Roaming 同级的 `Local`。其他平台为 `userData/models`。目录只在下载或导入时创建。卸载默认保留；NSIS 的 `--delete-app-data` 只清理 Roaming 数据目录，也不会删除模型。源码、`--synthetic` 和 `--model-trial` 运行不下载。

[desktop/models.cjs](../desktop/models.cjs) 读取随包的 [model-manifest.json](../desktop/model-manifest.json)，其中记录文件名、字节数、sha256 和下载源。清单有三个免费公共源：ModelScope 为首选，hf-mirror 和 Hugging Face 官方站为备用。两个首判模型此前在前两个源经 E0 v3 实测；Hugging Face 官方源由维护者 12-02 决定加入，与 hf-mirror 使用相同修订，调研与本机 2026-12-02 的 16 字节 Range 均返回 206、总长正确。以后增加源，须先实测速度与完整下载哈希。9B 权重使用 Unsloth 的 Q4_K_M 量化文件。三个源的首、中、末段分别核过 256 KiB，内容一致。安装时核对完整文件大小和 SHA-256。历史 4B 评测不能作为 9B 标定。

两首的源都固定了修订：hf-mirror 沿用 E0 使用的提交，2026-12-02 经公开接口核对，该提交下文件的 LFS sha256 和字节数与清单一致；ModelScope 的提交号于 2026-12-02 通过公开文件列表接口匿名查得，该修订下的文件 sha256 和字节数与清单一致，16 字节 Range 请求返回 206、总长正确，文件头为 `GGUF`。清单只接受 https 源和安全的 `.gguf` 文件名。清单由服务在启用时惰性解析；文件损坏或不合规时，模型功能降级为 `unavailable`，不影响应用启动。各模型权重的仓库、修订和许可名称作为事实登记在 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)：权重由用户设备从上游下载，安装包不分发。FundsTrace 不做商业售卖，三个模型保留（维护者 12-02 决定）。

- **选源**：每个文件开始前，先单独用 256 KiB 的 Range 探测首选源（ModelScope），确认返回 206 且总长相符。只有它失败，或首字节超过 3 秒、有效吞吐低于 1 MiB/s 时，才并发探测备用源，取更快的可用源；备用源也都慢时仍用首选源。404/410、不支持 Range 或总长不符的源本轮不用。选定后保持不变，不按分片轮换：只有遇到永久错误、连续失败 4 次时才换下一个源，已写入的字节保留。被换下的源冷却 5 分钟，冷却期间不探测，只在所有源都冷却时作为最后手段。
- **续传与并发**：写入 `<name>.part`，进度记在 `<name>.part.json`。按 16 MiB 分片，免费公共源默认 2 路并发、上限 4 路（12-02 按调研收敛），按升序派发。待云电脑和国内真机测速后再定；Chromium 对同一 HTTP/2 主机可能复用一条连接，实际提速效果也待实测。不设默认限速（维护者优先速度），以后可加全局限速；记录进度前先 `datasync`。暂停、退出或重启后，从已记录的字节继续。
- **重试与状态码**：单连接 30 秒无数据视为中断。网络异常、408、425、429 及暂时性 5xx（500/502/503/504）在同一源按 1、2、4、8、16 秒退避重试，带随机抖动；`Retry-After` 若更晚则按它等待，每次等待封顶 60 秒。401/403 先从固定入口重新解析一次，仍被拒就停用该源。404/410 直接切源。416 时核对返回的全长：相同则按磁盘实际字节重核本地已覆盖区间后重试一次，不同或再次 416 就切源。返回 200（忽略 Range）时停止该分片的响应并切源。所有源都不可用时，等 15 秒、60 秒后再试，共 3 轮；有进展的轮次不计入。仍失败则保留已下载进度，提示“下载源均不可用，可离线导入”，自动模式下 10 分钟后再试。不会自动切换到任何收费服务或项目方付费存储。
- **校验与落盘**：整文件 sha256 一致才改名为最终文件，并记入 `models/verified.json`；改名若遇到 Windows 扫描或索引程序短暂占用（EPERM/EACCES/EBUSY），会短暂重试。启动时大小和 mtime 都相符就不再重算。启动补算哈希期间，若下载任务正在等待它，暂停也会中止这次补算。清除续传残片时，先删进度记录 `.part.json`，再删 `.part`；最终文件已就绪时，启动扫描会顺带清掉遗留的残片和孤儿记录。sha256 不符时删除残片，把供数源排到最后再整文件重下一次，仍不符则报“校验未通过”，不留最终文件。
- **空间**：下载前要求可用空间 ≥ 剩余字节 + 512 MiB，不足则直接报“磁盘空间不足”，不发起请求。离线导入按所选文件大小同样预检。
- **离线导入**：Main 弹出系统打开对话框，按大小匹配清单，一次读取同时完成复制和 sha256 计算。哈希一致才改名落盘，之后再清理该文件的续传残片；不一致则删除临时文件。导入前会暂停正在进行、等待开始或等待重试的下载，导入后继续；期间若暂停或关闭自动下载，则不再继续。多选时，若部分文件导入成功、部分被拒，回报 `IMPORT_PARTIAL`（界面显示“部分文件已导入”），不新增字段。路径只在 Main 内使用。离线导入只接受散装 GGUF，按内置清单的 sha256 识别；带签名的 `.ftmodels` 离线包不在本次范围，列为后续项。
- **网络栈**：使用独立的内存会话 `funds-trace-models`（不缓存、拒绝一切权限），走 Chromium 网络栈，适用系统代理和证书设置；不携带业务 token，也不复用业务 session。Electron 的 fetch 不提供可靠的最终 URL，因此由该会话的 `webRequest.onBeforeRequest` 拒绝每一跳中非 https 或带凭据的请求。服务器返回比请求更短的 206 时，从已收到的位置继续请求。中止时直接取消正在读取的响应。请求显式设置 `credentials: 'omit'`，不携带 cookie 或认证信息。写盘失败始终作为报告原因，即使停滞计时器恰好同时触发也不会被覆盖。
- **IPC 与界面**：通道 `funds-trace:models` 只接受 `state/start/pause/import/auto-on/auto-off`，校验方式与更新通道相同。回报固定为 `{phase, percent, auto, errorCode, importCode, ready, total, files}`，`files` 是清单登记的文件名和字节数；内存低于门槛时只回报 `{phase: 'unsupported'}`。回报不含路径、URL、源、哈希或异常消息。左侧导航栏“更新”上方的 `<funds-desktop-models>` 显示进度环，点击打开原生 popover，提供状态、各文件大小与合计、暂停／继续、离线导入和“自动下载”开关。全部就绪或 `unavailable` 时隐藏整个入口；`unsupported` 时入口保留，只读说明见下条。浏览器版不注册。
- **16 GB 检测**：启动时读 `os.totalmem()`，门槛为 14 GiB（维护者 12-02 裁定）。核显预留较多的标称 16 GB 机器报告值在 14–15 GiB 之间，仍可通过；常见 12 GB 机器低于 12 GiB，不会放行。低于门槛时模型功能不支持，但应用照常安装和使用，只是不启用智能判断（2+1）：Main 不读取清单、不扫描、不建目录，拒绝 start、import、pause 和自动开关，回报只有 `{phase: 'unsupported'}`，`reviewEnabled()` 始终为 false。导航栏入口仍显示，样式中性，不带琥珀警示点。点开后只有一段说明，没有下载、导入或开关：“本机内存不足 16 GB，智能判断（2+1）不启用。规则判不了的同笔记录会在金额右上角打小黄点，由你裁决。需 16 GB 内存才能智能判断。”按钮的 aria-label 和提示文字为“本地模型：本机内存不足 16 GB，智能判断不启用”。维护者 12-02 同意此口径，8 GB 的电脑不会被挡在门外。安装程序不做任何内存检查，内存只在应用启动时由 Main 读取。达到门槛时，工作台就绪 60 秒后自动下载。“自动下载”写入 Main 独占偏好 `fund_model_auto`，关闭后会停止当前下载。物理内存低于 24 GiB 时（标称 24 GB 而系统报告不足的也算），导入、撤回、重读（连同其后的账户认定）和恢复案件包（案内记录加本次满 10 万行）一律先让模型退出并占住内存，直到写完，期间不启动模型；原件解开后约满 16 MB 的，从读取原件（预览、确认导入、重读）起就让出，读完或失败、取消即放回。写完后排队的题自动接着问。写入开始时正在对话的，不打断对话，后台不启动模型，对话结束即让出内存。单项认定仍只在内存不足时才让模型退出。

`models.cjs` 和 `model-manifest.json` 已加入宿主 asar 白名单。发布转运核对（`scripts/transfer_windows_candidate.py`）在 Main 引用 `models.cjs` 时要求这两个文件都存在，并核对它们的源码哈希。

当前证据：`npm --prefix desktop test` 中的 `models.test.cjs` 使用回环 HTTP 服务和合成小文件，覆盖续传、分片合并、校验重下、首选源单独探测与备用源、选定源保持与冷却、401/403/404/410/408/429/5xx/416 的处理、不支持 Range／停滞／短 206 的源、网络失败后自动重试、空间不足、写盘失败、离线导入（含下载中、等待开始时及部分成功的导入）、低内存不支持、清单损坏降级、请求不带凭据、自动开关、IPC 字段和下载会话策略；`model-capsule.test.cjs` 覆盖导航栏入口；源码合成预览只在浏览器中用桩 bridge 看过界面。Windows 安装候选成功后，可在相同提交手动运行 [Model runtime](../.github/workflows/model-runtime-windows.yml)，同时传入候选运行号 `candidate_run_id` 和已核对的安装包摘要 `installer_sha256`。该任务用干净的托管 Windows 环境核对下载、暂停、续传、离线导入和入口显隐。用户机的代理、证书、国内网速和安装提示仍需单独实测。

**未验证**：Electron `session.fetch` 下的 Range/206、取消、逐跳重定向拦截、代理与证书。Windows 安装入口实跑通过前，这部分不随 v0.2.x 发布。0.2.1 发布前必过项：在已安装入口上实测真实下载、暂停、续传、离线导入，以及入口显隐（达到门槛但权重未齐时显示下载入口，校验齐备后隐藏；低于门槛时隐藏全部操作、仅保留上文规定的内存说明，并验证 Main 拒绝操作），并分别记录证据。

安装后烟测：GitHub Windows runner 约 16 GB，达到门槛，而 `installed-app-smoke.cjs` 的常规、`--startup-close` 和 `--update-fixture` 旅程可能运行超过 60 秒。因此在启动当前版客户端前，[installed-model-preference.cjs](../desktop/tests/installed-model-preference.cjs) 会在已核验的合成 CI 用户偏好中写入 `fund_model_auto: "0"`。这是测试数据，不是产品开关，产品代码没有新增任何测试开关；同一用户目录内的更新器重启继承这项设置。以下几种运行不预置，依靠在 60 秒自动开始前结束：

- `--fresh-startup`：首次启动须由客户端自建全部状态，登录检查后立即正常关闭；
- `--presentation-baseline`、`--production-update`：旧版客户端，没有模型下载；
- 发布更新后自动重开的新版本：检测到窗口后立即关闭。

这些旅程若加入长时间检查，须先预置同一偏好。`installed-model-preference.test.cjs` 核对各模式的预置范围、写入发生在启动之前，并用真实偏好存储和模型服务证明，预置后即使内存达标且没有延迟，也不发任何请求。

## 本地模型运行时（Windows 安装版）

已安装的 Windows 应用在 `resources/llama` 随带 llama.cpp b12548 官方 Windows Vulkan 包里 `llama-server` 的最小文件闭包，由后端 [model_runtime.py](../app/services/model_runtime.py) 按需启动。文件清单、上游包的大小和 sha256 钉在 [llama-runtime.json](../desktop/llama-runtime.json)；包里其余的工具程序、`llama-connect.exe`、RPC 组件均不装。`ggml-vulkan.dll` 原字节改名为 `funds-trace-vulkan.dll`，仅由复核及前台共用的 Qwen 通过子进程专用路径加载。未通过设备、驱动或显存检查时使用原 CPU 路径。首判与嵌入模型继续使用 CPU。服务程序改名为 `funds-trace-llama-server.exe`，字节不变。14 个 `ggml-cpu-*.dll` 全部随带，运行时由 ggml 按本机 CPU 挑选一个。

- **设备与运行回执**　程序按本机可识别的独显和可用显存选设备。Qwen 启动前重新核对已验证的 Vulkan 库、设备和显存余量。总量至少 7500 MiB、可用至少 6400 MiB 时卸载 24 层。显存较小或较满的独显（总量至少 3500 MiB）按可用显存卸载 20、16、12 或 8 层，分别要求可用 4900、4300、3750、3150 MiB。每种层数是单独的一种启动，24 层的标定不适用于其他层数。没有自身密封验收的层数只给建议，不写回。同一次复核中途换过层数的，答案作废，重新提问。探测不通过或加载阶段失败时可走 CPU。显卡上的服务进程自行退出后，本次运行内不再用显卡，下一次请求改由 CPU 启动，已中断的问题不自动重发。启动时可用显存变少的，改用放得下的层数，放不下才转用 CPU。因显存不够而转用 CPU 的，模型闲置卸载后再次探测。监听归属和版本失败仍拒绝。不得在接到问题后自动改设备重发。后端种类（CPU 或 Vulkan）、卸载层数、模型与推理参数参与运行修订，变化后原标定不能继续授权采用。显卡型号与驱动只作记录，两档后端须分别标定。复核只在 CPU 上标定过时，复核改在 CPU 上跑，对话仍用显卡，两者交替时重新加载模型：对话停下满 60 秒，复核才换走模型，对话一来随即换回。知识库批处理用当时已加载的那个。两路首判始终在 CPU 上，换显卡不影响它们的标定。
- **同任务前缀**　Qwen 只开一个内存槽，通用缓存关闭，保留 32 个检查点，不存盘。每轮发送完整材料，只有同一案件的画布提问或同一次复审调查的后续请求可使用上游分词后的相同连续前缀。前台一次答复的两步之间，后台复审不插入。会话标题直接取问题原话，不另问模型。盲判、另一次调查、普通问答及 Wiki 都重新计算。换案、任务切换、请求失败和进程替换后，原任务不再具备复用资格。画布回答已开始后被停下的，只有同一案件的下一问可以复用。调查回执逐轮登记 `cache_prompt`。是否真正命中另看模型计时中的 `cache_n`。
- **接线与升级**　画布请求保留官方 DSH 会话和调度。在已核对的本地发送点附单次票，票由桌面主进程通过案件服务申请。接收端核对活动任务、原件和修订，模型服务只接收独立的进程凭据。上游升级须重核锁文件、运行清单、实际请求头和原生的重试、终止、撤权、跨任务隔离及工具回送。无从核实归属的步骤关闭复用。

- **Visual C++ 运行库**：上游二进制用 Visual Studio 2026 工具集构建，导入 `msvcp140.dll`、`vcruntime140.dll`、`vcruntime140_1.dll`，而上游包不含它们，干净的 Windows 也不一定装有。这三个文件按微软支持的“应用本地部署”放在 `resources/llama`，不跑运行库安装器、不需要管理员。构建时由 [harvest-vc-runtime.ps1](../scripts/harvest-vc-runtime.ps1) 在装有 Visual Studio 2026 的 GitHub 机器上从 `VC\Redist` 取件：只认 x64、同一版本、不低于钉中的下限（上游该次构建所用镜像的运行库版本），且须为有效的微软签名（时间戳签名在叶证书过期后仍有效，所以建链只用来认根，不再查时效和吊销）。机器上恰有一个 Visual Studio 2026 安装才取件，多于一个即报错。哈希随镜像更新而变，所以不钉在仓库，而写进构建回执 `build/desktop/llama-receipt.json`，随候选证据保留。同目录副本优先于 System32 和后端自带的旧版运行库加载。应用本地的运行库不随 Windows 更新，安全修补随 FundsTrace 版本走：每次发行取当时镜像的最新 redist。
- **核对**：`scripts/llama_runtime.py stage` 按钉逐个核对上游文件、按回执核对运行库，并检查 PE 导入。仅可选的 Vulkan 后端依赖设备驱动提供的 `vulkan-1.dll`，其他依赖均须在随带文件或 Windows 系统 DLL 中解析。打包后（electron-builder `afterPack`）和安装后（`test-windows-installer.ps1`）各用 [llama-runtime.cjs](../desktop/llama-runtime.cjs) 再核一次：文件名恰好等于钉，上游文件哈希等于钉，运行库按回执核对哈希（没有回执时，例如复检或升级测试拿到的只是候选，则与候选的 `resources/llama` 逐字节相同），并重验 x64、版本下限和微软签名。回执的 sha256 记入候选清单 `llamaRuntimeReceiptSha256` 和 `windows-candidate.sha256`，复检据此拒绝被换过的回执。
- **启动入口**：只有已安装的 Windows 应用、非合成、非隔离试用时，Main 才把 `modelRuntime`（服务程序路径、三份权重的路径／字节／sha256（清单列有知识库检索模型时再加它一份）、内存是否低于 14 GiB 门槛）交给后端；描述不成形时不带它，后端报 `runtime_absent`，应用照常启动。模型目录与下载服务共用同一次计算。启动单行连换行最多 4096 个字符，超长的用户目录同样只关模型。
- **进程**：CPU 基线钉在 `model_runtime.PARAMETERS`（含 `--offline --no-webui --device none --gpu-layers 0`，只监听 127.0.0.1）。先取空闲端口再启动，核对监听者确为本进程（Windows 读 TCP 表，macOS 用 `lsof`）以及 `/props` 的别名、版本和单槽，核对前不放行任何请求。Windows 上进程放进“关闭即杀”的 Job，后端退出（含被杀）时模型进程随之结束；环境变量按白名单，三个标准流接空设备，不落盘。首次启动前按当前用户把 `funds-trace-llama-server.exe` 排除出 Windows 错误报告（进程内存含原值），排除失败则不起模型、报 `runtime_failed`；卸载（非升级）时删除该排除项，安装生命周期测试实测启动后存在、卸载后消失。路径只接受带盘符或 UNC 根的完整路径，Main 与后端按同一口径判断。安装与卸载前等待该进程退出。
- 本机助手首次启动及稍后加载模型时，提供方和本机聊天请求各使用 630 秒的有限等待，覆盖转发器的 25 秒加载等待及 600 秒上游静默时限。只对该进程当前回环地址的聊天请求调整 HTTP 时限。前台对话优先于后台复审（见下）。
- 本机助手主动声明断连即取消。用户停止请求后，转发器会关闭该请求正在等待的模型连接。普通客户端未声明时仍可先关闭发送端再接收答复。取消声明不转发给模型。
- 首判每个进程最多 4 个 CPU 线程。共享 9B 读题时在 Windows 上按物理核数取线程：8 核及以上用 8 个，不足 8 核留一个给界面，大小核混合时只数大核，读不到核数时用 4 个。作答时在每台电脑上都用 4 个：llama.cpp b12548 逐字作答时按线程数切分上文再求和，线程数一变末位小数就变，长答案会走岔。首判和读题按整行切分，线程数不影响结果。因此线程数只记入回执，不参与决策版本和标定，当前进程运行中不更改。
- **换电脑**　同一份标定在各台电脑上都有效，规则见[三域决策与验收](decision-acceptance.md#21-的采用条件)。处理器之间只剩舍入差别，用 [model_portability_probe.py](../scripts/model_portability_probe.py) 以合成题测量，它可以换线程数、处理器库、启动参数和显卡，并与另一台机器的结果逐题对照。报告不得用真实材料生成：里面的词元摘要可以反查出文字。2026-12-24 实测 240 道合成题：把握度不低于 0.75 的答案无一改选，把握度的对数几率在 d1-2B（Mac、Windows、Linux 之间）最多相差 0.44，在 D3-nano（同样三处，Linux 核了 100 题）最多相差 0.19。`DRIFT` 取较大者的三倍 1.35，例如标定机上的 0.75 在别处要到 0.92 才采用，0.90 要到 0.97。标定表有内容时，每个首判模型在本次运行首次使用前先答三道内置合成题（[answer_check.py](../app/services/answer_check.py)）。与登记答案不符，本次运行不采用任何模型结论，诊断里记 `first_answers_differ`。每个模型 180 秒内没答完，诊断里记 `first_answers_missing`，再问一次，仍没答完按不符办理。换案、原件变化或用户开始对话时立即中断，不算没答完。已排队的题不因此失败：自检有了结果后按当时的运行版本重新绑定再问，待确认的建议照常给出。两种情况都不弹提示，也不影响对话。
- 两路首判各用 8,192 个词元，批次与微批次覆盖整个输入窗口。共享的 Qwen3.5-9B 本机进程为前台助手保留 32,768 个词元，以容纳工具定义和会话。后台复审的单题窗口是 16,384 个词元，宿主配置与网关独立核对。放宽的部分用于卷宗和查证结果，单次答案上限不变。
- **前台 Agent 的默认模型**：面板里的 Harness 没配自己的提供商时，用后台那个 Qwen3.5-9B 进程，不另起第二个。它拿不到 Qwen 的真实端口：后端另开一个只监听 127.0.0.1 的转发口（[agent_model.py](../app/services/agent_model.py)），只答 `GET /v1/models`（本地回答，不加载模型）和 `POST /v1/chat/completions`（含流式，原样转发），其余路径一律 404，`/props`、`/completion`、`/tokenize`、`/slots` 都不可达。每次后端启动生成一个随机密钥，请求须带 `Authorization: Bearer <密钥>`，Host 须是该回环地址，带 Origin 的（网页）一律拒绝；密钥不转给 Qwen、不进日志。Main 经已有的令牌通道 `GET /__desktop/agent-model` 取值，须用 Node 的 `http` 发请求（同 `/__desktop/health`），不经 session 或 `net`：带任何 `Sec-Fetch-*` 头的请求（即页面发出的请求，Main 也给它们加会话令牌）一律 403，密钥因此到不了渲染进程。返回值：可用时回 `{"available": true, "baseUrl", "model": "qwen35-9b", "apiKey"}`，不可用时回 `{"available": false, "reason"}`，原因是 `models_missing`、`insufficient_memory`、`runtime_absent`、`runtime_failed` 之一；端口和密钥在后端进程存活期间不变。三档优先级，从高到低：前台对话、后台 2+1、批处理（`runtime.front(wait, kind)` 的 `chat` 与 `batch`）。前台请求到来时，正在用 Qwen 的复审轮立刻被切断（关闭其在途连接，llama-server 察觉后释放唯一的槽位），该题不留回执，待前台安静约 20 秒后由队列重新办理；后台租约要取 Qwen 而前台正在用时，租约让路、同样重排。批处理请求在有租约、前台在用或刚结束时回 429 带 `Retry-After: 2`，在途的批处理请求被前台或取得 Qwen 的复审切断。前台对话中途被切断时，复审宿主（Harness 进程，Windows 上是它的作业对象）一起结束，不等它自己的客户端超时；宿主的 `interrupt()` 只结束正在跑的这一次，下一次复审照常（Windows 上每次复审新建作业对象），与锁死的 `cancel()` 不同。大写入（`runtime.hold_for_write()`）排在前台对话之后、后台工作之前：前台对话在用、刚结束，或对话请求已被告知“加载中”而 Qwen 仍在为它加载时不持有，写入方分块写或稍后再写；否则立即持有，后台租约被切断（该题稍后重办、不留回执），批处理请求被切断，复审宿主的这一次运行结束，全部模型进程停止。切断只是置标记、断连接、杀进程后立即返回，从不等待租约线程（它可能正卡在写入方持有的数据库锁上）；写入方唯一的等待是每个进程最多 5 秒的退出（`STOP_SECONDS`）。被这样中止的加载不计入启动失败次数。持有期间新租约等待，前台与批处理请求回 429。队列只在内存里为每张票留存两路首判都答完的结果，以送给首判模型的字节摘要和运行时修订为键；被对话、大写入或原件变化切断的题重办时直接从复审开始，只装载复审模型，题面或原件一变就重新首判。换案、删案、同一位置出现题面不同的新题时，在途那一题同样立即切断，按“已作废”记，不计失败；导入写入、撤回和升级后重读在提交之后调用 `decisions.queue.source_changed(case_id)`，把该案在途的题切断并重排。后台判题按用户点开的优先、其余按入队先后办理。各域把未决事项登记为可自动排题（`decisions.queue.register_feed`；本版没有域登记，标定表也是空的，因此现在不会自动排题，以下是登记并标定之后的行为），导入、撤回、重读提交后自动触发，追踪确认后同样触发，读画布时分析修订或画布上的流水有变（含追踪、撤销后重读）就触发：队列手头没有题时才为下一个位置现场出题，当前画布上的在前，后打开的案件在前，未轮到的位置在判题状态接口里同样算在办。同一题目版本、模型配置和分析修订已有终态的不重问，软件重启后因此能接着办。模型不可用时余下的位置退出在办、显示小黄点，每 30 秒看一次，可用后自动续办。模型启动失败的题在应用的一次运行中最多自动再问三次，用户点开的照常记失败、可以重试。模型的运行版本变了（内置自检有了结果、显卡退回处理器），后台的题按新版本重新列，不能写回的就不再问。同一案件在应用的一次运行中，后台判题用满 4 小时模型时间（`decisions.queue.RUN_BUDGET_SECONDS`，只计租约内的时间，用户点开的不计）后排到其他案件之后，没有其他案件在等就接着办，不留未办的题。判题状态接口的 `waiting` 字段说明待办在等什么：`conversation`（前台对话占着复审模型）、`write`（大写入占着模型内存）或空。物理内存不足 24 GiB 时两路首判与 Qwen 不同驻：启动一组前先停另一组，复审开始时两路首判已答完；这类机器上前台对话到来时连首判阶段的租约也让路。知识库的检索模型（Qwen3-Embedding-0.6B，`model_runtime.EMBED`）是可选的第四份权重：只看它自己的文件是否就绪，缺了或坏了不影响复审和对话；参数另放在 `EMBED_PARAMETERS`（`--embedding --pooling last`，批次 2048），不进复审回执的参数摘要。它经 `runtime.embed(wait, kind)` 取端口，同样分 `chat`（检索）与 `batch`（建索引），建索引是最低一档，有租约、前台在用或刚结束时回 429；检索切断在途的建索引。内存不足 24 GiB 时它与 Qwen 同组、与两路首判不同驻：检索到来时首判阶段的租约让路，已到复审阶段的租约不受影响。前台第一次请求时若 Qwen 没在跑就加载它，最多等 25 秒，超过则回 503 带 `Retry-After: 5`，加载在后台继续，下次请求接上。前台使用也算“在用”，空闲卸载计时在前台请求结束后重新开始。
- **许可**：llama.cpp（MIT）及其链入组件、LLVM OpenMP 运行库和微软 Visual C++ 运行库的说明见 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)，`resources/llama/NOTICE.txt` 随包。内置网页界面（已关闭但编译在内）的 npm 包与内置代码，连同各自的许可文件、来源仓库和作者，列在 NOTICE 末节。这一节由 [llama_webui_notices.py](../scripts/llama_webui_notices.py) 从固定提交的源码和 `npm ci --ignore-scripts` 装出的依赖生成，只读文件、不构建不运行上游代码，取的是界面源码与其按源码编译的共享库（`ui/lib/ui/src`）实际导入的包，及其运行依赖和已安装的 peer 依赖（比打包结果多，含 Vite 工具链），每个版本与 `package-lock.json` 对照；没有许可文件的包按其声明的许可附作者与标准文本；清单记在 `desktop/licenses/llama-webui-packages.json`。`tests/test_llama_runtime.py` 核对这一节未被手改、与清单一致、与钉是同一版本，升级 llama.cpp 而不重新生成就会失败。其中 llama.cpp 标志素材为 CC BY-NC 4.0，ggml-org 在 `BRAND-USAGE.md` 中另行允许在软件发行中再分发（含商业），原文一并收录。
- **微软运行库的许可核对**：[Visual Studio Community 2026 许可原文](https://visualstudio.microsoft.com/license-terms/vs2026-ga-community/)分别规定个人和组织使用。组织需要按适用活动、企业及关联方规模、并发人数等核对资格，不能只凭公开源码作判断。[微软可再分发清单](https://learn.microsoft.com/en-us/visualstudio/releases/2026/redistribution)列明可分发目录和例外。构建工具仅从发行版 `VC\Redist` 提取已登记的三份 DLL，排除调试和 OneCore 目录。正式发行前须由发行方核实有效许可、分发者和终端用户同意的条款、赔偿责任和分发限制，并核对实际 DLL 的来源与摘要。第三方通知及源代码检查不单独证明已满足分发条件。
- **可重复构建**：先在装有 Visual Studio 2026（x64 C++ 工具）的 Windows 上运行 `scripts/harvest-vc-runtime.ps1 -Out build/desktop/vc-runtime` 取运行库，再运行 `scripts/build-windows.ps1`（参数 `-VcRuntime` 可改取件目录，缺回执即停）；它会按钉下载上游包并生成回执。`windows-candidate.yml` 用 `windows-2025-vs2026` 机器先取件，再交给构建作业。

当前证据：`tests/test_llama_runtime.py`（钉的一致性、只装闭包、合成 PE 上的取件与导入检查）、`desktop/tests/model-runtime-launch.test.cjs` 与 `tests/test_desktop_backend.py`（启动描述、4096 字符边界、跨语言契约）。`model-runtime-windows.yml` 在 Windows 上经运行时起真的随包服务程序，权重为 1 MB 公开玩具模型、放在含中文和空格的目录，并在父进程设置 DLL 目录（同 PyInstaller 后端）的情况下断言运行库、OpenMP 和 llama 模块都从 `resources/llama` 加载；另在不含 Visual C++ 运行库的 nanoserver 容器里证明带运行库能启动、去掉后报 0xC0000135。前台通道见 `tests/test_agent_model.py`（桩模型：只放行两条路由与密钥、按需加载、流式透传、分块与按连接关闭两种回答被切断、发出前被切与回答前被切、429、冷启动 503 后续上、前台使用中不卸载），同一工作流在 Windows 与 macOS 上跑；Windows 上另用真服务程序证明经转发口的流被切断后客户端收不到结束标记、单槽随即可服务后台请求。

**未验证**：最终候选中由冻结后端经导入预览和核对卡租用模型、回读已安装模块路径；真实三份权重在用户机上的加载速度与内存；Windows 10／11 实机（非 GitHub 机器）上的安装与启动；前台通道的 Harness 自动重试端到端、Main 写入 Harness 配置（归面板线）、真实权重下长提示词被切后的让路时延（llama-server 在两轮计算之间才释放槽，Qwen 一轮最多 2048 个 token，时延未测）；Windows 上回答前被切的前台请求最终回 503 这一点，只有桩模型的证据，真服务程序只证明了回答中被切。发行方的许可核实与候选包内三份 DLL 的来源、版本、签名和摘要核对分别留证，要求见上文“微软运行库的许可核对”。

## 导入原件的本机副本

导入窗口对已留存的直接 CSV/TSV/TXT/Excel 文件提供“打开副本”和“显示副本位置”；浏览器仍使用原件下载。`source-copies.cjs` 的受限 IPC 只接受注册案件/来源 ID 和不透明 ticket，Main 复用原件验真下载接口，拒绝重定向、路径名、可执行类型及超过300MiB的流。文件在应用专属临时子目录中以只读权限创建，再由系统默认关联打开；图标来自该副本的系统文件关联，不将已安装的 WPS/Office 冒充默认程序。[shell](https://www.electronjs.org/docs/latest/api/shell)、[getFileIcon](https://www.electronjs.org/docs/latest/api/app#appgetfileiconpath-options)

切换案件/文件、同案重绑定、关闭窗口或嵌入文档失效后，不再派发迟到的系统打开。尚未向外部应用/文件管理器暴露的副本会按本次操作清理；已明确打开或显示的副本作为用户导出的副本保留在系统临时目录，退出不猜测外部应用是否已关闭。它不代表用户最初选择的原件路径，外部修改不会自动回写或重新导入。压缩包成员当前只提供“另存所属压缩包”，没有实现成员物理提取；工作表不以XML大小冒充Excel大小。此能力不改变原件留存、解析规则或导入事务。

## 启动显示与窗口尺寸

2026-11-10 三层工作区源码候选将本节标题区契约改为 44 DIP、24px 图标和 14px 标题字，并同步安装验证脚本的独立断言。导航栏为 52px，右／底外壳边为 4px；见 [本次设计验收](../design-qa.md)。这是源码与合成运行验证，历史安装包及其 32 DIP 证据原样保留；本次尚无新安装包、Windows 原生 GUI／DPI 或发布结论。

[desktop/window-shell.cjs](../desktop/window-shell.cjs) 将每个窗口的本地标题层与业务 `WebContentsView` 分开：左侧24px批准图标、14px「循迹 FundsTrace」及被动预览标记，固定44 DIP；Windows通过 `titleBarStyle: hidden` 和 `titleBarOverlay` 保留原生最小化、最大化／还原、关闭按钮，CSS按实际原生安全区避让。标题层只允许本地四项资源，不拥有后端认证或业务IPC；业务与分析页均在下方44 DIP处开始，重载、业务缩放或页面切换不会替换、缩放标题层。主窗口启动期间由无顶栏全窗启动层覆盖完整客户区（`contentInset: 0`），同时在启动完成前隐藏系统标题栏视觉元素及原生窗口按键（Windows／Linux 将 `titleBarOverlay` 置为全透明，macOS 调用 `setWindowButtonVisibility(false)`）；启动超过 3 秒仍未完成时只显出原生窗口按键（Windows 按键符号用前景色、底色仍透明，macOS 显示交通灯），启动层顶部 44 DIP 为拖动区；前 3 秒按键透明但命中区仍在，之后慢启动期间按键可见，窗口可关闭、最小化和移动。待启动揭幕结束后立即恢复 44 DIP 标题区与原生控制按钮。桌面图谱隐藏原业务栏的重复品牌，浏览器版保留。Windows不再显示原生菜单条或通过Alt临时插入菜单高度；F10／macOS 菜单保留文件、编辑、显示等命令，业务重载、缩放和全屏快捷键单独路由到对应内容。关闭时使用创建阶段保留的视图引用清理监听与业务／启动renderer，避免在closed事件后读取已销毁的原生窗口属性；归属后端继续沿用EOF关闭流程。[Electron原生标题栏](https://www.electronjs.org/docs/latest/tutorial/custom-title-bar)

[desktop/startup.cjs](../desktop/startup.cjs) 在主窗口上方创建独立、透明的本地 `WebContentsView`：先以无顶栏纯净幕布覆盖完整客户区，再在下方准备后端与真实工作台。启动层使用独立受限 session，页面资源请求仅允许本地 `startup/index.html`、`startup/style.css`、`startup/renderer.js` 和 `assets/icon.png` 四项；不接收后端 origin、token 或业务数据，不使用截图或模拟案件。它保留 sandbox、contextIsolation 和 CSP，禁止联网、权限、下载及新窗口；[专用 preload](../desktop/startup/preload.cjs) 只接收固定枚举的启动阶段（`backend`、`database`、`workbench`、`data`，只前进不后退）与就绪通知，并报告淡出完成。完成或关窗时显式关闭该层的 `webContents`，避免仅移除 View 后残留 renderer。

Agent 面板开启时，启动页还要把 Agent 准备好再放行（2026-12-11 启动预热方案定稿）。窗口出现后，Harness 运行树立即开始解包或核对。数据服务就绪后，首次安装先让设置 Host 写入默认值，再按页面同样的规则（保存的案件，否则第一个案件）预启动该案件的 Host，与工作台加载并行。启动页按实际进度显示准备智能助手、校验组件、应用设置、启动智能助手和打开会话。会话绑定后并行预热本窗的工具服务，不提前打开网页或运行终端。首个窗口的会话可以输入或处理待确认事项时才放行。文件和工具首次按需打开时，由循迹显示准备状态，标签就绪后再展示内容。

`startup.cjs` 的 `agentStartup` 只按真实事件前进，每个子步骤有上限，任何失败都显示原因码对应的文字，2 秒后照常进入；页面经 `FundsAgentStartup` 只报固定事件，Main 只认首个窗口主框架、各认一次。首次启动（运行树报告需要解包）改用另一套刻度，让 Agent 占进度条的大部分。启动期间业务页关闭后台节流，放行后恢复。进入后面板里的「准备中」「正在启动」只作兜底：切案、Host 意外重启、首个窗口以外的窗口。

[启动画面](../desktop/startup/index.html) 采用「光锥脉络」无框居中视觉：保留 132px 完整批准 Logo 及原版 112° 扫光与琥珀呼吸，配合 44px／600 字重的“循迹”、17.5px／500 字重的 FundsTrace、副标题、32 条三层景深汇聚光流（带下方字标净空区）与 320px Retina PSF 光学进度轨及阶段读数。宽 380px 的品牌组以 Logo 中心对准窗口正中，默认放大到 1.12 倍（Logo 约 148px），字标与加载反馈区（固定高度 54px）排在下方；高度不足时品牌组先上移（保留底部 24px 留白），仍放不下才整体等比缩小，按四周 24px 留白计算。字标下方净空区用椭圆渐隐，不留硬边。实际 resize 只调整该比例与画布像素缓冲，不重置时钟或退场进度。

常规动效在等待期间始终保持 100% 纯净不透明幕布，不提前显露未就绪界面。进度只反映真实阶段，不按时间推进、不显示虚构进度：Main 依次在数据服务进程拉起、后端报告仍在启动（通常为案件库准备）、后端就绪、工作台文档加载完时发出阶段，进度轨缓动到该阶段的固定刻度（6%、20%、40%、65%、85%）后停住，文案同步为“正在启动数据服务／正在准备案件库／正在打开工作台／正在加载案件数据”；解包、校验等步骤的计数只推进光轨，界面只显示一个与光轨一致的总百分比。进度轨与百分比对读屏隐藏，读屏只播报阶段文案。光流画布按 1x 缓冲、30 fps 绘制，等待超过 10 秒降到约 12 fps，进度轨保留 2x。初始案件、统计、图谱数据和查询列表完成后，业务页才发出 `ready`；后端健康或文档加载结束均不能代替这个信号。该契约不承诺异步 G6 布局已完成，本轮不改变图渲染。真实就绪后先用 180ms 锁定满格光轨并向心汇流，再以定点 `radial-gradient(ellipse farthest-corner at 50% 50%, ...)` 七段余弦高斯蒙版在 1650ms 内从四周边缘先行透出、中心原地消融，平滑露出下方真实主窗口与最新工作台；减少动态效果时跳过光流画布与扫光，就绪后以 140ms 统一淡出收尾，不强制等待演示时长。初始化失效或超时会安全失败，准备中关闭仍清理本次所属窗口、启动层和服务，不输出 token 或内部异常。后端就绪协议仍只有一行 `{"protocol":1,"port":N}`；数据库准备（例如从旧版升级后对每个案件重算派生投影）期间，后端约每 5 秒先报一行 `{"protocol":1,"starting":true}`，宿主据此重置 65 秒停滞计时，启动总时长上限 20 分钟。升级重算按案件逐个提交，中途停止时已完成的案件保留，下次只补其余案件。

启动层收到 Main 的 `ready` 后才开始退场计时。若下一帧迟迟未到，启动层在原动效时长届满后按同一曲线绘制终态，只报告一次完成。关窗或页面销毁会取消收尾。Main 仍校验完成通知的来源，启动层进程异常退出或 10 秒内未收到有效完成通知时按启动失败处理。

[窗口策略](../desktop/host-policy.cjs) 以 **1280×720 DIP** 为常规最小窗口，窗口比例可自由调整。默认创建尺寸上限仍为1440×940，空间充足时四周预留32 DIP；Windows缩放和任务栏使可用工作区不足时，窗口与最小值一并限制在该工作区内。移动到更大的工作区时恢复常规最小值，保留符合边界的用户尺寸和位置。坐标和尺寸直接使用Electron的DIP，不再乘除 `devicePixelRatio`。

顶部保留原27px大图标、12px文字及分组顺序，1280宽时仅收紧留白。业务视口不足1280 CSS px时，只把案件操作栏和工具区整体等比适配；表格、画布及44 DIP原生标题栏不参与这层缩放。四个工具页与收起带均完整呈现，不依靠横向滚动访问命令；浮动工具弹层使用独立视口坐标。表格保留自身原生横向滚动，停用重复的范围滑条。无顶栏启动层以Logo中心对准完整客户区正中；Logo默认约148px；高度不足时先上移，仍放不下才整体缩小。

## Windows 10／11 安装与启动边界

当前目标是 Windows 10／11 **x64**。锁定的 [Electron 44.7.2](https://github.com/electron/electron/blob/v44.7.2/README.md#platform-support) 支持 Windows 10 及以后，Electron 44 已移除 Windows 32 位；本仓库不发布 32 位或原生 ARM64 包，也不凭上游声明推断最低 Win10 build 或任意机器兼容。

| 链路 | 本项目处理与实际验证边界 |
| --- | --- |
| 下载与安装 | 单个 NSIS EXE，当前用户范围，不要求另装 Python、配置公钥或授权码；使用相同安装身份覆盖升级。Windows hosted runner 是管理员且关闭 UAC，因此不能用 CI 证明普通无管理员用户的全部交互路径。 |
| 安全系统拦截 | 当前仍未签名。SmartScreen 可能告警；Win11 Smart App Control 还可能阻止没有信誉的未签名安装器或 backend。它与业务激活无关，不要求用户关闭系统防护来获得通过标记。签名和信誉需独立处理。 |
| 启动反馈 | 先显示不含业务数据的受限本地启动层，后台准备真实工作台；初始案件、图谱数据和查询完成后统一淡出进入业务。准备中关闭会取消并清理本次归属服务，二次双击聚焦同一窗口；初始化失效或超时给出安全错误说明。 |
| 首次报告 | 普通启动、案件和分析入口不再提前初始化 Matplotlib；首次报告才加载。实际报告附件仍由源码回归和包内请求验证，不通过删除依赖制造启动收益。 |
| 体积 | 保留 Python onedir、Electron asar 和宿主文件白名单；Electron 语言资源保留 en-US、zh-CN、zh-TW。构建报告区分安装器字节、安装后字节、backend／语言资源与最大文件，不凭依赖名称裁剪动态模块。 |
| 运行中升级 | 只向已核对路径的本应用请求正常关闭；疑似本应用进程路径不可读时返回检查失败，不能静默当空闲或按名称强杀。 |
| 安装后启用 | 自动链按 `desktop/upgrade-baseline.json` 固定旧版、目标版、旧包摘要和字节数；由旧安装版后端通过公开 API 创建合成案件、金额、画布和追踪，再升级到当前候选。比较原数据、旧案件包迁移和原件摘要，并启动真正的 FundsTrace.exe 检查业务 DOM、快捷键、免激活、单实例、正常关闭和端口释放，再卸载回读合成数据。实际执行结果绑定候选 SHA 记录。 |

安装后 EXE 烟测仅在 Actions 专用合成用户运行，以 Electron 原生 loopback 调试接口观察自身页面；不增加生产 IPC、测试开关或共享授权。安全报告只含检查名与耗时，可保存的图片是 renderer 表面截图。它扩大了“直接启动 backend”的旧证据，但仍不是 Win10／11 普通账户、SmartScreen／SAC、断网首次使用、100%／150%／200% DPI、触屏或原生保存取消的实机验收。`guiAcceptance:false` 等限制继续保留。

依据：[Windows Server 2022 runner](https://github.com/actions/runner-images/blob/main/images/windows/Windows2022-Readme.md)、[hosted runner 管理员权限](https://docs.github.com/en/actions/reference/runners/github-hosted-runners#administrative-privileges)、[Microsoft SmartScreen／SAC](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation)、[PyInstaller onedir／onefile](https://pyinstaller.org/en/stable/operating-mode.html)、[Electron 性能建议](https://www.electronjs.org/docs/latest/tutorial/performance)。

## 可重复 Windows 构建与验证

Windows x64／PowerShell 7、Node 22.22.1、uv、Python 3.11，以及编译 [Rust 模块](../native/README.md)用的 rustup 和 Visual Studio C++ 生成工具：

```powershell
.\scripts\build-windows.ps1
.\scripts\build-windows.ps1 -Installer
```

脚本准备独立构建环境，以锁文件哈希同步依赖，构建 React 与原生 PyInstaller sidecar、执行桌面 Node 回归。客户端输出在 `build/desktop/electron`；默认生成目录候选，`-Installer` 生成一个名称含 `unsigned` 的客户端 NSIS。目标用户不需要安装系统 Python。内置 Python 的补丁版本是网页表格读法的一部分（见 `docs/automatic-import.md`）：发布构建应固定补丁版本；升级内置 Python 时如果标准库 HTMLParser 的行为有变，须把网页表格读法版本加一，按升级重读处理已导入的来源。独立 Issuer 不再默认构建或分发；按需另行维护。PyInstaller 必须在 Windows 原生构建 Windows 后端。[平台约束](https://pyinstaller.org/en/stable/index.html)

未签名构建使用 `signExecutable:false` 保留应用EXE版本资源编辑；构建会读取PE文件属性并核对产品版本及文件主／次／补丁版本。脚本校对实际包内 manifest 与资源，再用包内程序验证中文／空格资源和数据路径、无授权访问业务、无 token 拒绝、一个合成案件崩溃后重开、无 `license.dat` 生成和 EOF 正常退出。`native-backend-smoke.json`、`windows-candidate.json`／`.sha256` 仅含版本、相对产物文件名、内容哈希及检查范围，不含业务数据或 token。

新图标候选另检查实际应用 EXE、NSIS 安装器和安装后卸载器的默认 PE 图标组，与批准 ICO 的全部尺寸和图像内容比对，记录为 `native-icon-resources.json` 及安装报告。安装生命周期读取隔离账户的桌面／开始菜单快捷方式，核对目标、图标位置及 Shell 解析的大小图标；实际应用烟测按所启动 PID 读取主窗口和分析窗口的原生图标句柄，与源 ICO 同尺寸渲染像素比对。它们补充 ASAR 内 PNG／ICO 文件摘要，不能以单纯 builder 配置或 renderer 截图代替。

快捷方式比较通过 `SHGFI_SYSICONINDEX` 和 `ImageList_GetIcon(ILD_NORMAL)` 读取 Shell 的基础图标，不把系统快捷箭头误认为应用图形变化。批准 ICO 也经过同一 Shell 流程，严格比较黑白背景下的完整像素与尺寸；PE 资源仍单独比对源 ICO 全部图像。原生回归使用临时资源 PE 与真实 `.lnk`，要求批准图标通过、DIB 与 PNG 两种错误图标均失败。失败报告保留固定检查名、错误码、尺寸、摘要及有界合成图标像素，方便区分快捷方式缺失、目标错误和图像不一致，不输出原始子进程日志。[Microsoft Shell 图标接口](https://learn.microsoft.com/en-us/windows/win32/api/shellapi/nf-shellapi-shgetfileinfow)

快捷方式通过原生 `IShellLinkW` 和只读 `IPersistFile.Load` 读取 Unicode 目标及图标位置，避免英文 Windows 上 WSH 属性将中文转为 `?`。目标、图标位置与窗口进程路径通过同时打开文件句柄后的卷号及完整 128 位文件标识核对，允许别名指向同一安装文件；相同字节的另一文件仍拒绝。报告仅记录路径文本和文件身份是否一致，不记录路径内容。

安装版主窗口启动后，若当前 CI 桌面存在可见 Shell 任务栏，会另保存 `native-installed-app.taskbar.png`，并记录截图尺寸与 SHA-256。它来自实际屏幕的任务栏矩形，不是 renderer 截图或拼合图。没有 Shell、截图不可用或尚未查看时不记录任务栏外观通过；脚本报告保留 `reviewed:false`，截图核对结果须在对应候选记录中单列。

安装版启动验证精确区分本地 ASAR 启动层和真实业务页。CI 仅在自己的合成安装进程中暂缓业务 renderer 执行，以检查等待画面；最长 45 秒且在成功、失败及清理路径恢复，不注入或伪造就绪通知。报告先记录环境的减少动态效果偏好，再仅对启动 renderer 仿真 `no-preference`，检查无顶栏纯净幕布、金属扫光、阶段进度及约 1650ms 定点四周透出退场，不修改系统偏好或正式应用的无障碍行为。正式启动素材接受 1440×880、1302×604、960×580、960×440、683×284 客户区与 DPR 1／1.25／1.5／2 共 20 组仿真，核对固定 Logo、字标、加载区、居中、留白和整体缩放。随后恢复真实初始化，记录纯净幕布保持、定点边缘透出、整组淡出及启动 renderer 的释放；有界 rAF 样本保留 P95／最大间隔，不以共享 CI 结果承诺用户冷启动耗时或持续 60 FPS。

安装版另识别持久的本地标题层，核对44 DIP、原生 Window Controls Overlay 实际安全区、菜单与拖动命中，确认启动等待期间由全窗启动层覆盖（0 DIP 顶栏留空），启动完成后恢复 44 DIP 标题区并与工作台共享同一标题document。检查真实业务缩放／重载／页面切换后，标题字号和位置不变；分析新窗按唯一新增标题target识别，核对独立布局；关闭其标题层后，必须同时释放该分析内容和标题target，并保留主窗口两个target，以记录实际生命周期耦合。Electron不实现Chrome的 `Browser.getWindowForTarget`，检查不依赖该协议，也不将renderer target或相同尺寸当作原生HWND绑定。原生输入helper按已安装EXE/PID、前台窗口、WM_NCHITTEST和输入桌面约束执行SendInput，记录拖动、原生最小化／最大化／还原／关闭按钮及真实快捷键结果；分析窗关闭仅选择恰好两个归属窗口中已处于前台的一项，随后核对主窗保留和分析层释放。从最小化恢复明确记录为系统ShowWindow命令。缺少可交互桌面时记录unavailable，不能把CDP关窗、设置bounds或CSS仿真当作真实按钮操作通过。

[原生窗口 helper](../scripts/test-windows-startup-window.ps1) 按安装 EXE 的 PID 和文件路径核对归属，读取真实窗口、客户区、显示器工作区、窗口 DPI 及最小跟踪尺寸，再调整并回读最小窗口。hidden/thickFrame普通恢复态的Electron逻辑边界与原始HWND外框不同：报告保留GetWindowRect和WM_GETMINMAXINFO原值，另按同次屏幕客户区的实测边距还原逻辑窗口／最小尺寸；Resize按该边距转换，最后以实际回读验收。DWM可见边界仅用于截图，不替代Electron逻辑尺寸。它不修改系统显示模式或缩放；20 组 CSS／DPR 仿真也不等同于 20 种 Windows 显示设置。`native-installed-app.startup-*.png` 包含启动 renderer 表面截图，以及交互桌面允许时的默认／最小原生窗口合成截图，随候选 SHA-256 清单保留；无法截取或未人工查看时不记录外观验收通过。暂缓业务执行的检查不作为正常冷启动性能数据。

普通安装后生命周期还验证最大化偏好的保存与重开：先通过真实边框拖动建立非默认普通尺寸，再点击原生最大化按钮，等待已安装客户端自行保存普通尺寸和 `maximized:true`，关闭后重启。重启必须观察到原生最大化状态，客户区覆盖当前工作区，标题层仍为 44 DIP；随后原生还原，核对关闭前冻结的普通尺寸、位置及侧栏宽度。启动尺寸验收也支持预先保存的最大化状态：按保存的普通尺寸和当前工作区独立计算期望，验证最大化后先还原，再继续既有最小尺寸与还原检查。最大化时不套用普通窗口的 frame-inset 换算；状态变化、错误还原尺寸或输入不可用均不得报告通过。私有更新 fixture 保留其独立路径，不能冒充这条最大化记忆链。

上述自动检查仍仅覆盖 Windows hosted runner。它不证明 Windows 10／11 任务栏最终外观、既有固定图标缓存、真实系统 DPI 或 SmartScreen；没有可用交互桌面时不能把这些项目记为通过。候选构建默认不创建 Tag 或 Release，未获发布授权时仅保留 Actions 产物，现有 Latest 和下载入口保持原版本。

[Windows Actions](../.github/workflows/windows-candidate.yml) 只手动运行，使用中文源码路径；先执行定向进程／导入恢复／历史验签／资源回归，再复用同一构建入口。`installer=true` 额外传入 `-VerifyInstallerLifecycle`：仅在 GitHub Actions 的全新隔离用户下，以 `desktop/upgrade-baseline.json` 明确指定并固定 SHA-256／字节数的已公开客户端作为旧版本，验证静默安装到中文自定义目录 → 旧安装版后端写入并重开合成案件 → 新安装器不指定目录而自动找到旧版并覆盖升级 → 旧安装目录测试文件清除、设置字节与已安装设置模块读取 → 比对旧流水／金额／币种／画布／追踪和旧案件包往返 → 同版重装后重复资源／数据／设置核对，复审容器与崩溃上报排除项保留 → 真正 EXE 启动／快捷键／单实例／正常关闭 → 卸载保留数据、移除注册入口，并清除复审容器与崩溃上报排除项。实际报告为 `native-installer-smoke.json` 和 `native-installed-app-smoke.json`，前者的 `priorDataChecks`、`upgradedDataChecks` 记录旧数据兼容链。原件仅依据已注册的导入来源核对摘要，不扫描业务目录。该模式拒绝已有 FundsTrace 安装或数据；普通本地构建不自动安装候选。

`desktop/upgrade-baseline.json` 的目标必须等于 `desktop/package.json`，旧版必须早于目标。当前候选固定为 **v0.1.17 → v0.2.1**；`prior_version` 输入和 `-PriorVersion` 参数保留，但只接受当前基线的旧版，取代过时的 `0.1.5`／`0.1.7` 选择。候选清单与两个账户的报告必须携带一致的基线、版本、旧包摘要／字节及当前候选摘要／字节。版本升级但未更新基线、旧包摘要或字节不符、报告属于其他版本对／安装包，均拒绝进入对应安装或候选转移步骤。设置样例由测试写入专用用户目录，再由旧／新已安装 asar 中的真实 store 读取；它不是旧版设置 UI 写入证据。旧目录中的待清理文件也是测试创建的程序文件，不是用户数据。

验证**已发布原包**时，手动调度同一 Windows workflow，指定 `published_target_sha256` 与 `published_target_bytes`。该模式从当前源码版本对应的 Release 下载目标 EXE，先核对固定摘要和长度，再将其中 x64 payload 解包作为资源比较参考；不构建、不替换公开资产。随后复用维护者和一次性普通账户的安装生命周期；安全报告及合成截图保留为独立 `fundstrace-published-upgrade-<run>` artifact。普通构建／候选转移模式继续独立，不把重新构建的同版包当成已发布包证据。该模式只支持与当前 package／baseline 目标相同的已发布版本，并按该版本源码图标和解包 manifest 核对；目标尚未发布时下载会失败，不回退或重建。必须在目标版本的正式 Release 资产存在后运行原包模式。已发布原包、候选构建、候选转移和诊断 probe 互斥。原包模式可同时指定 `in_app_update=true`：先安装固定的旧 Release，以旧版后端写入合成案件和偏好，再操作旧客户端的真实更新按钮，从其内置正式 HTTPS 更新源发现、下载、校验并确认重启安装。测试独立比对下载缓存的长度、SHA-256／SHA-512，要求自动重开目标版本、安装资源与公开 EXE 一致、案件与偏好保留；不改 DNS、证书或正式 feed。普通账户中仅后端保持出站阻断，Electron 为正式更新联网；离线启动证据仍来自独立生命周期。发布前的同一条路径由候选构建的 `update-user` 账户从私有 HTTPS 夹具验证（见下文），二者证据分开记录。

旧数据验证使用一次性的公开合成样例，包含超出 JavaScript 安全整数范围的带分金额、独立 CNY／USD 流水、同账号跨案隔离、具名画布快照和追踪成员。升级前案件包由旧安装版导出，升级后导入为新案件并按流水号比较事实及重映射后的关联；新增路径、时序环路与原子上图在导入副本验证。它证明这些具体旧数据结构和流程的兼容性，不代表已读取或验证维护者的真实案件库。

构建 job 只有仓库读取权限，不接收生产授权／私钥，不执行 Release 写入。Actions 中的所选 EXE 或目录、安全报告及合成窗口截图仅留存 3 天，不上传整个 build 或运行目录。维护者核对成功运行、源码 SHA 和产物摘要后，可显式调度独立 transfer job；该 job 核对 Tag、候选资源及全部报告，先创建并核对长期证据归档，再仅向已存在的草稿上传原候选 EXE，并在正文写入不可变归档链接。该流程不重新构建或公开发布；归档失败不上传 EXE。维护者重新核对上传摘要后单独发布。发布包与 Tag 必须绑定同一 green 源码；构建报告的 `published:false` 表示构建脚本本身没有发布。

转运在受保护的 `main` 分支上调度，输入 `transfer_run_id`、`draft_tag`、`transfer_sha256` 和 `transfer_bytes`。摘要和字节数取自已核对的原始 EXE，文件不得超过 1 GiB。脚本核对构建来自本仓库的 `main`，标签指向该运行的源码提交，且该提交仍在主线历史中。按唯一工件 ID 下载并核对归档摘要，草稿已有文件时先比对指定的摘要与长度。

从 0.2.1 起，转运将后端清单里的前端资源与实际打包的清单逐项比对，包括工作区、独立导入入口和共享资源。模型运行时回执 `llama-receipt.json` 必须与候选摘要、原始校验清单和对应源码版本的运行时清单一致，并随版本归档。历史版本若有该项声明也须通过核对。

长期归档按版本保存原验证附件，包括后端／安装／应用／导入恢复报告、候选和资源清单、SHA-256 文件、两张合成 renderer 截图及普通账户证据 ZIP；`manifest.json` 记录来源运行、候选源码、Tag、安装包摘要及归档文件的大小和 SHA-256，`README.md` 说明范围与验收限制。整理既有 Release 时另保留 `release.original.json`，记录移除附件前的公开 Release 元数据。原安装包继续从 Release 下载，无需在证据分支重复保存。

归档集合由候选声明决定：历史 12 项保留兼容；图标声明要求独立 PE 图标报告和两账户嵌入的快捷方式／窗口报告；`inAppUpdateFixture=true` 要求两账户各自的下载中／就绪截图。各账户任务栏报告为 `captured` 时，必须同时归档 PNG，并核对报告与原候选 SHA 清单中的摘要；`unavailable` 仅保留固定原因，不表示已验收任务栏。0.1.9 起不得删除图标声明降级到历史证据集合。ZIP 拒绝重复、异常路径、NUL 截断、符号链接、目录和加密成员，不按目录扫描推定收录权限。

transfer 使用独立、不可取消的并发组。若上传完成后正文更新中断，可重跑同一候选：仅接受空草稿，或唯一同名、同长度、同 SHA-256 且已完成上传的原 EXE；后者跳过上传并补齐归档链接，不覆盖资产。不同或额外附件立即拒绝。正文完成后再次回读草稿、Tag、唯一 EXE 和归档链接，才报告转移成功。

证据分支只追加新版本，使用 fast-forward 更新，不 force push、不覆盖已有同版本目录，也不合并到产品 `main`。归档后重新读取 Git 提交中的文件并逐项核对摘要；Release 正文使用该提交的永久链接，避免后续分支变化影响追溯。Actions 的短期工件用于传递候选，不能替代该长期归档。安装、升级、旧案件兼容和其他原有检查继续完整执行，下载区简化不减少验收范围。

清单记录 Windows 实际检出字节。未强制 LF 的许可证、SVG、锁文件可能由 `core.autocrlf` 转 CRLF；本地对照须只允许已核实的检出换行转换，安装器和报告按实际字节严格核对。

## 覆盖升级研究与后续边界

2026-10-19 核对 v0.1.6 与 v0.1.7：安装身份、NSIS hook、Main／sidecar 退出、数据库、数据路径、偏好、导入／案件包服务及相关依赖未改变；此次标签修复不需要新增数据迁移。v0.1.7 原发布验收的旧版为 v0.1.5，不能推导出 v0.1.6 原包升级已经验证；单独的原包测试结果必须按运行记录判断。

2026-10-19 的历史验证曾用两个已发布原包补齐 [v0.1.6 → v0.1.7 原生验收](https://github.com/Eysn0130/FundsTrace/actions/runs/39363570681)，测试工具源码为 `f037ba2898bdf620036073d965f380c5d461adb9`，未重新构建应用。旧包 SHA-256 为 `fc9c6513079b0ac456b0dabe47b0f8a175eaf9b3b62eceda77a8abddaf6776aa`，目标包为 `52eabd3c6b0f77270c61066b8d1830b84cb5b316153d399625c7d21badfbeb7a`。维护者及普通账户各通过 33 项安装生命周期、61 项已安装应用检查、15 项冻结后端导入恢复；普通账户另通过 11 项环境／清理检查。升级／重装均自动找到原中文自定义目录；旧程序测试文件自然清除；EXE／asar／sidecar／manifest 资源一致；原有案件、精确金额、币种、画布、追踪、来源原件及设置的受测契约保留；升级后的实际节点标签回归通过。照片、关注节点、导入会话／回执尚未加入这条升级前后逐项比较，不能把其他独立测试等同于它们的跨版本证据。这份旧运行记录不构成 v0.1.8 → v0.1.9 的安装或更新验证。

现有会话采用每次启动的新内存 partition、`cache:false`，桌面后端为全部响应加 `no-store`。正常关闭并替换后，页面会重新从新 sidecar 读取资源。验收仍同时检查 EXE、asar、sidecar 和 manifest 中的静态资源摘要，并执行标签回归；仅看“安装成功”或版本号不足以证明业务页面更新。

| 尚需单独处理的条件 | 当前事实与后续原则 |
| --- | --- |
| 运行中升级、未保存编辑、活动导入 | 正常关窗与 owned sidecar EOF 已有；尚未证明安装器发起关窗时所有草稿／任务都已安全收敛。以后更新入口应先处理业务状态，再进入安装；不能把强杀视为保存。 |
| 旧卸载器丢失／被系统阻止、磁盘满／复制失败 | 锁定的 NSIS 模板有部分恢复及重试，但旧卸载器错误分支可能继续、复制最终回退路径不是完整原子替换。未做本轮故障注入，不能承诺任意失败后自动回滚。 |
| 数据格式演进、跨版本跳升及降级 | 当前无显式持久 schema 上限／最低可读版本、升级前完整备份或降级门。今后改变 schema／DuckDB／案件包时，应单独建立版本契约、事务迁移、失败恢复和最早支持版本的跳升验证。`.fundcase` 不含所有上传原件／导入回执，不能替代完整运行目录备份。 |
| 普通用户、Windows 10／11、安全系统 | 保持同一 Windows 用户的 per-user 安装与 AppData 身份。Server 2022 专用普通账户／程序出站阻断，与 Win10／11 交互向导、系统 DPI、SmartScreen／SAC、整机断网验收分别记录。当前安装器仍未签名。 |

官方文档分清两条更新架构：[Electron 内置 autoUpdater](https://www.electronjs.org/docs/latest/tutorial/updates) 在 Windows 文档中主要使用 Squirrel；FundsTrace 已采用 NSIS，应参考锁定版本的 [electron-builder v26 更新指引](https://www.electron.build/v26/docs/features/auto-update/)。应用内更新还需要更新元数据、客户端集成、包校验、用户选择和安全退出；仅发布 EXE 不会自动获得这些行为。保持 appId 的 [官方身份规则](https://www.electron.build/v26/docs/nsis/#guid-vs-application-name) 继续适用。默认站点部分内容属于尚未发布的 v27，不能当作当前 26.15.3 已支持功能。 每次修复应递增版本并绑定唯一候选包，避免同版本换包导致旧缓存与版本判断不一致。

可借鉴的公开项目机制，均按源码快照而非项目热度判断：

- [Joplin](https://github.com/laurent22/joplin/blob/cf57e5932584c0fbd894d8510f1a31a4d41f2251/packages/app-desktop/services/autoUpdater/AutoUpdaterService.ts#L50-L84) 禁止在普通退出时自动安装，由用户明确调用安装；其 [数据库版本门](https://github.com/laurent22/joplin/blob/cf57e5932584c0fbd894d8510f1a31a4d41f2251/packages/lib/JoplinDatabase.ts#L405-L415) 拒绝未知的新 profile。适合借鉴业务退出控制和独立的数据兼容版本。
- [Signal 安装器](https://github.com/signalapp/Signal-Desktop/blob/f3040f3e13b6dca5021c3db149320e0f7a771f0a/build/installer.nsh#L28-L55) 检查降级并默认取消；其 [更新签名](https://github.com/signalapp/Signal-Desktop/blob/f3040f3e13b6dca5021c3db149320e0f7a771f0a/ts/updater/signature.node.ts#L22-L42) 绑定包摘要和版本。适合借鉴明确降级政策及可信更新身份，不需要照搬其自建 updater。
- Joplin 的 [官方安全公告](https://github.com/laurent22/joplin/security/advisories/GHSA-9wp7-hr9m-3273) 说明安装器签名与更新客户端校验发布者是两项契约；以后增加 updater 时须同时验证，不能只检查 EXE 已签名。

本轮 `Invoke-WebRequest` 下载及 `/S` 安装未模拟浏览器下载后的 Mark of the Web 与 Shell 双击；[微软说明](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation) 指出签名与文件／发布者信誉共同影响防护，未签名包也可能被 Smart App Control 阻止。Win10／11 的浏览器下载→交互向导→启动验收仍需独立实机，不能从本轮无弹窗的静默安装推导。

这些项目没有为 FundsTrace 证明完整 NSIS 回滚；它们清理安装器缓存的代码也不授权扫描删除本项目用户数据。

每次 `installer=true` 的构建默认另用一个普通账户 `update-user` 验证应用内更新，前两个账户的覆盖升级和最大化重启检查不变。该账户先安装固定的旧 Release，由旧版后端写入合成案件和偏好，再在旧版界面里点更新、下载本次候选、确认重启，自动重开后逐项比对原有流水、金额、画布、追踪和旧案件包；然后由候选更新到下一补丁号，覆盖中断下载、损坏校验、重试、圆圈进度、稍后、确认重启、NSIS 静默安装和自动重新打开，再检查安装资源与原有案件。结果记入 `windows-candidate.json` 的 `checks.inAppUpdate`，并写在该次运行的摘要里；`skip_in_app_update=true` 会记为 `not-run` 并给出警告，这样的构建以及缺少该账户证据的构建都不能转入 Release。在 1024 像素宽的窗口里 Agent 面板默认收起，检查会先像用户一样点「展开 Agent」，再要求同一个可用的对话输入框。CI 只为测试构建下一补丁号的私有安装器，通过临时测试 CA 和进程级 DNS 规则承接程序固定 HTTPS 地址。CA 由隔离虚拟机管理员统一加入该虚拟机的根信任，该测试账户只读取加密叶证书夹具，结束后移除；不改变用户电脑或生产证书，不关闭 TLS 验证，不修改生产 feed、系统 hosts 或客户端源码中的地址。临时证书、私钥、服务及私有安装器不作为 Release 资产。该结果须标明私有 HTTPS 测试环境，不能代替国内 CDN 的实际下载验证或未来公开版本的发布链验收。

应用内更新的每次检查（包括重启安装前的发布复核）有 30 秒总等待上限，覆盖连接、重定向和元数据读取。超时返回固定 `ERR_UPDATER_CHECK_TIMEOUT` 类别，取消该实例的元数据请求；下一次检查创建新更新器，旧请求的迟到结果／事件不再改变当前状态。正常下载不受这项元数据检查时限限制，包校验和用户确认重启仍使用原流程；安装前复核超时不会启动安装。

## 当前证据与尚未执行的边界

本节按原观察日期解释“当前”，不代表接续候选已经复验。版本专属的 CI 和包内结果归入对应交付记录；现行构建要求见上方构建章节。

2026-10-21 启动页与窗口尺寸源码候选：桌面 Node 回归共 104 项，其中 98 项通过、6 项跳过；Python 定向回归 6 项通过。macOS 上使用隔离合成状态实际启动源码 Electron，已进入真实工作台，并将原生窗口从 1440×809 调至 960×640。浏览器以候选启动素材核对 1440×880、960×580、960×440 和 683×284 客户区：前三组保持 176px Logo，最后一组整体缩小，均居中且保留至少 24px 留白；淡出中缩放不重置进度。这些结果只覆盖该源码候选，不代表 Windows 安装版、原生 DPI／跨屏或 Win10／11 实机验收；本轮未打包或发布，历史 Windows 报告不覆盖本次新增启动层。

普通账户夹具显式绑定新建账户自己的 `LocalAppData`，并用一次性文件验证缓存基目录可写，避免带着调用者的环境访问其他用户的缓存目录。该准备只适用于 Windows Actions 新建的合成账户，随后仍由真实安装版创建和使用自己的更新缓存；失败时也由原账户清理私有临时文件，再移除测试 profile 和账户。

本机 macOS arm64，无 Win10／11 交互式主机。Server 2022 上真实非管理员账户、中文profile／安装路径、程序外网阻断、安装后renderer／单实例／退出及包内导入进程恢复已执行；Win10／11实际系统100%／150%／200% DPI与跨屏、密集表格字体、交互安装向导、原生保存／取消、运行中安装器关窗和安装版任务中断后的人工恢复仍为 **NOT_EXECUTED（Win10／11 实机）**。程序出站阻断不等于整台主机物理断网，CSS／DPR模拟不等于系统缩放验收。

具备设备后只补上述受影响流程，使用专用合成用户；不连接业务实例，不按名称猜测终止进程。当前未签名，SmartScreen／SAC仍须实机验证，不使用Windows GUI全面验收标记。

## v0.1.3 交付记录

2026-10-15：[Release v0.1.3](https://github.com/Eysn0130/FundsTrace/releases/tag/v0.1.3)、[PR #6](https://github.com/Eysn0130/FundsTrace/pull/6) 与本节 Windows Actions 绑定源码 `2b8eda98bb6a3dae8c8fa0b91ade36a5e6342ef5`。main 合并提交 `5660812a819d4c52d7a2b4ac355c5fbd27f85c54` 包含该候选且仓库tree完全一致，之后仅补发布说明；Tag固定成功构建的原SHA。

v0.1.3 的 [PR CI](https://github.com/Eysn0130/FundsTrace/actions/runs/38845930019) 完成 Python／G6 394 项及108个子测试、React 38项和 Windows 桌面 Node 34项；[Windows Actions](https://github.com/Eysn0130/FundsTrace/actions/runs/38845925970) 绑定源码 `2b8eda98bb6a3dae8c8fa0b91ade36a5e6342ef5`，完成59项定向Python、34项Node、55条资源和13项包内后端检查。维护者与普通账户各完成18项安装生命周期、46项实际EXE应用检查（内含27组CSS视口／DPR）、15项冻结后端导入中断恢复，普通账户另有11项环境和清理检查。旧版证据保留在各版本记录中。

- 修复G6重载／重开后的持久导入接续，以及导入历史跳转丢任务ID。恢复同案原件、映射与账号选项，保留显式空主账号选择；活动／完成任务只读进度，重新预览后仍须用户确认。没有新队列、依赖或数据格式，详见[导入生命周期](import-lifecycle.md)。
- 初次上传先解析内存内容再写原件，新增两项真实进程退出回归；连同既有新库／升级库的写入中与回执后退出，共6项过程回归。不保证文件与数据库之间任意断电、迁移断电或磁盘损坏恢复。
- 空案隐藏无数据的图例和缩略图，保留跨案缩略图偏好；工作区变化、跨屏、拔屏、退出最大化／全屏时按DIP调整越界窗口，仍在工作区内的尺寸不重置。
- 普通账户由CI新建，确认token非管理员、中文用户目录与自己的AppData；复用固定SHA-256的v0.1.2安装升级，安装根为中文空格路径。执行前核实三个有效防火墙profile启用，对安装版Electron和backend出站阻断，保留loopback。安装与数据路径检查、页面导航、恢复、退出、卸载留数据均通过；结束后由创建者清理私有临时目录，再移除profile／账户、规则并恢复防火墙设置。工具仅在Windows Actions运行，不进入安装包。
- 两账户实际安装EXE均渲染G6、React与分析子窗；每页执行960×500、960×640、1280×640与DPR1／1.5／2的9组模拟，共每账户27组。真实指针点击导入／分析导航，确认单实例、正常关窗和backend端口释放。已检查[合成安装版renderer截图](https://github.com/Eysn0130/FundsTrace/releases/download/v0.1.3/native-installed-app.png)，不覆盖系统原生边框和对话框。
- 冻结后端以公开HTTP导入20,003行合成数据，观察活动后终止测试持有的进程；重开识别中断，核对无部分批次／流水／来源，再明确重新预览和提交。完成后20,000笔唯一流水、3笔重复，总额1,240,000.00；来源原件、源行与完成回执重开均核对，未重放写入。普通账户另复测同链；此证据是安装包后端，不是Windows人工恢复UI验收。
- macOS隔离源码Electron实际完成中文文件上传→导入历史→G6恢复同一任务→重新预览保留空主账号选择→手动确认，仅写1笔123.45；九组CSS／DPR下空态按钮可命中、图例／缩略图不遮挡，偏好跨案保持，无页面异常。源码UI证据不替代Windows交互实机。
- 下载的EXE、报告、截图和native manifest均重新计算SHA-256，与候选清单的完整相对路径核对。55条资源中23项与本地字节相同、29项仅有已核实的Windows检出CRLF转换、3项React生成物也与本地锁定构建摘要相同。完整win-unpacked目录由CI核对，未在macOS另行下载执行。

| 文件总字节 | v0.1.2 | v0.1.3 |
| --- | ---: | ---: |
| 安装器 | 159802454 | 159805306 |
| 安装后文件 | 500075954 | 500082615 |
| Electron语言资源 | 1762536（3个） | 1762536（3个） |

安装器仅增加2,852字节、安装后文件增加6,661字节，保留上版裁剪结果；文件总量不是磁盘分配空间。PE FileVersion为`0.1.3`，ProductVersion为`0.1.3.0`。同runner单次观测backend首次就绪1243ms、重开1092ms；安装EXE启动后工作区就绪维护者2822ms、普通账户1925ms。这些流程此前已启动过包内backend，不能作为冷启动或用户机器时限保证，也不能据此声明相对旧版提速。

EXE SHA-256：`62755d8018e4516f8e0a0a5a264fec235ab1a767943d780903b3a408575bc729`。

Release除原生报告外，提供[普通账户证据ZIP](https://github.com/Eysn0130/FundsTrace/releases/download/v0.1.3/standard-user-compatibility.zip)，包含6份已核对的报告／截图；ZIP是维护者对这6份原件的封装，其成员摘要仍对应候选清单。构建报告`published:false`仅表示脚本本身不发布。v0.1.2记录中的空态遮挡已由本版修复，其他实机边界继续保留。

## v0.1.2 交付记录

2026-10-15：[Release v0.1.2](https://github.com/Eysn0130/FundsTrace/releases/tag/v0.1.2)、[PR #4](https://github.com/Eysn0130/FundsTrace/pull/4) 与 [Windows Actions 38840226553](https://github.com/Eysn0130/FundsTrace/actions/runs/38840226553) 绑定源码 `d19a238a935f5169d830bc8cab2df6e7f6303576`。main 合并提交 `dab01c307a1aa0bce0bdecf81761631483141392` 包含该候选且仓库 tree 完全一致；Tag 固定成功构建的原 SHA，后续仅补发布文档。

- 集成 Ctrl／Command 多选、1–10 个呼吸／更多静态、50 个起整体预览和撤销／切换修复；[交互证据](graph-interaction.md) 的46项可执行／样式资源指纹匹配，仅两项品牌 SVG 随已合并品牌更新变化。该浏览器证据不等于 Windows 交互验收。
- 修复桌面白名单漏 `graph-selection.js`；实际HTML引用回归先失败后通过。报告绘图库延迟加载有独立进程真实HTTP回归，报告附件和精确金额保持。
- 新启动提示先于后端准备，准备中取消和二次双击有回归；路径不可读的疑似本应用进程返回检查失败，未扩大终止权限。
- Windows包内55条资源中，52项源码资源与本地候选逐项核对，仅接受已知Windows检出CRLF；3项React生成产物由同候选锁定构建及安装后摘要核对。13项包内后端检查还实际请求本地脚本和延迟报告附件。
- 17项安装生命周期从固定摘要v0.1.1升级至0.1.2，包含实际安装EXE启动、免激活和新模块可用、单实例、正常关闭及后端端口释放，再卸载保留两个合成案件及哨兵；安装应用安全报告11项全通过。[合成安装版renderer截图](https://github.com/Eysn0130/FundsTrace/releases/download/v0.1.2/native-installed-app.png) 为1008×663，不覆盖原生边框、系统保存或Win10／11普通用户验收。
- PE FileVersion `0.1.2`、ProductVersion `0.1.2.0`。EXE、三份smoke报告、native manifest与候选摘要已在本机重新计算SHA-256；完整win-unpacked目录由CI核对，未在macOS另行下载执行。

| 文件总字节 | v0.1.1 | v0.1.2 |
| --- | ---: | ---: |
| 安装器 | 168336906 | 159802454 |
| 安装后文件 | 548923669 | 500075954 |
| Electron语言资源 | 50643501（55个） | 1762536（3个） |

安装器减少8534452字节（约5.1%），安装后文件减少48847715字节（约8.9%）。文件总字节不是磁盘分配空间。新包backend约164.1MB；最大项仍为Electron主体、DuckDB与数值运行库，不以删除所需DLL／许可文件或改onefile进一步压缩。

该runner单次观测：首次backend健康1561ms、同目录重开1210ms、首次空案报告742ms；安装版进程启动后工作区就绪2639ms，正常关闭499ms。没有旧版同条件启动基线，也没有真实Win10／11冷机样本，不能声明全体用户启动上限或相对旧版的提速幅度。

`FundsTrace-0.1.2-windows-x64-unsigned.exe` SHA-256：`667fbc6941f7f848d790f599ea0a73c837b46a46580b49b1942b60f340d12bbf`。

安装器仍未签名；SmartScreen／SAC、普通用户与DPI／原生保存等实机项保留未验收状态。另在上述窄窗口空案截图观察到缩略图占用部分引导文字区域，顶部导入入口可用；这是后续空态布局改进项，不据此宣称启动失败或全界面已验收。构建报告 `published:false` 仍仅表示脚本本身不发布，实际Release由维护者另行上传。

## v0.1.1 交付记录

2026-10-15：[Release v0.1.1](https://github.com/Eysn0130/FundsTrace/releases/tag/v0.1.1) 与 [Windows Actions 38827843574](https://github.com/Eysn0130/FundsTrace/actions/runs/38827843574) 绑定源码 `e7be2f5675dcd2dc896a20d6d644d5aa05125a73`。[PR #1](https://github.com/Eysn0130/FundsTrace/pull/1) 已合并，Tag指向该成功构建；之后只补交付文档。

- 包含查询独立折叠、流水全览即时上图／撤销及流程修复，详见 [使用指南](workspace-guide.md)。原G6节点／边／标签／布局源码保留。
- 桌面版本0.1.1，应用PE文件属性为FileVersion `0.1.1`、ProductVersion `0.1.1.0`。只禁用签名，保留版本资源编辑；安装后EXE摘要与已验证目录候选相同。
- 375项源码、Windows定向Python56项、桌面Node22项、React类型检查／构建、54条资源与11项后端检查通过。
- 14项安装生命周期检查通过：固定摘要的v0.1.0安装 → 0.1.1覆盖升级 → 安装后backend读写／重开合成案件 → 静默卸载移除注册入口、保留两个合成案件及哨兵。测试仅使用runner新建状态。
- 下载并核对一个EXE与五份安全报告／校验文件；EXE和报告的SHA-256、源码入口、资源与锁文件均匹配。CI为1544个目录／安装器文件生成摘要，本机未独立下载并重验整个win-unpacked目录。

`FundsTrace-0.1.1-windows-x64-unsigned.exe`：168336906字节，SHA-256 `81f0e720dc35fa7ed902388cbbd17208881425d6828ae395195135cfcdb35b8d`。

安装器未签名；Windows GUI／DPI、原生保存取消、触屏及活动导入GUI恢复未实机验收。报告中的 `installerLifecycle:passed` 限于上述静默链；`guiAcceptance:false`／`installedAcceptance:false`保留；`published:false`表示构建脚本未执行GitHub发布，实际公开Release另行核对。

品牌展示支线新增的 Logo／桌面图标仅为后续源码候选，未包含在此 Tag 或已发布的 v0.1.1 安装器中；集成到后续安装包仍需另行构建与验证。

## 2026-10-15 工作台源码候选阶段（发布前记录）

以下是发布前的工作台源码候选记录，涉及查询折叠、流水全览、画布历史及流程修复；见 [设计验收](../design-qa.md) 和 [使用指南](workspace-guide.md)。静态资源白名单已加入六个工作台脚本和24个本地 Tabler SVG及许可；本机资源检查通过。

[Windows目录候选 38784969693](https://github.com/Eysn0130/FundsTrace/actions/runs/38784969693) 已成功，绑定源码 `02b6c303d8a4d9f0cf0b390999969a482efdb771`，非安装器模式。56项定向Python、22项桌面Node、React类型检查／构建、54项资源记录及11项包内后端检查通过。54条资源与本地对照：25项原字节、29项仅Windows检出CRLF；报告和锁文件摘要均核对。CI为1542个产物文件生成摘要，本机仅分段读取安全报告，没有重新下载／核验整个目录。

该阶段未生成新安装器、改变版本、打 Tag 或发布 Release，报告为 `installerLifecycle:not-run`、`guiAcceptance:false`、`installedAcceptance:false`、`published:false`。当时的 v0.1.0 绿色记录不覆盖这批 UI；后续 v0.1.1 已以新的源码 SHA 和安装器单独完成静默生命周期，见上文。该目录候选本身的 Windows GUI／DPI／原生保存取消仍未执行，后续文档不改变其原生构建所用源码与资源。

## v0.1.0 交付记录

2026-10-15：[Release v0.1.0](https://github.com/Eysn0130/FundsTrace/releases/tag/v0.1.0) 与 [Windows Actions 38746367500](https://github.com/Eysn0130/FundsTrace/actions/runs/38746367500) 绑定源码 `d7547734f91546fb3b81b30a7e4993b644b77154`。Tag 指向该成功候选，后续仅补交付文档。

- 该阶段源码 API 21 条、React 37 条、前端构建及 API 契约检查通过；免激活回归在修复前失败、修复后通过，源码浏览器从 `/license` 进入业务成功。
- Windows x64：56 项定向 Python、22 项桌面 Node、React 类型检查／构建通过。
- 23 项包内资源与 11 项后端检查通过：无授权访问、token 拒绝、中文／空格路径、合成案件崩溃重开、无授权文件生成、EOF 停止。
- 14 项安装生命周期检查通过：固定 alpha.3 安装 → 0.1.0 覆盖升级 → 安装后真实 backend 读写和重开 → 静默卸载；注册入口与程序移除，保留的两个合成案件及哨兵可回读。测试结束后仅清理该 runner 自建状态。
- 发布包含一个 EXE 与五份报告／校验文件；GitHub 六项资产的上传完成状态、字节数和 SHA-256 已核对。Actions ZIP 摘要、五条下载文件记录及源码资源／锁文件已核对；解包目录的 1513 个文件摘要由 CI 生成，未在 macOS 下载整个目录重新核验。

`FundsTrace-0.1.0-windows-x64-unsigned.exe`：168295250 字节，SHA-256 `c57e357e8f76f4b4badecfe437a3943b116a71738b5d5a7ff6413a83cbe019fc`。

报告中 `installerLifecycle:passed` 限于上述静默流程；`guiAcceptance:false`／`installedAcceptance:false` 保留完整 GUI 和安装体验未验收的限制，`published:false` 表示构建脚本未执行发布。安装器未签名；DPI、原生保存／取消、标准控制面板交互和活动导入的 Windows 桌面恢复未验收，本次发布不使用 GUI 通过标记。

## 历史交付记录

[v0.1.0-alpha.3](https://github.com/Eysn0130/FundsTrace/releases/tag/v0.1.0-alpha.3) 和 [Windows Actions 38733405640](https://github.com/Eysn0130/FundsTrace/actions/runs/38733405640) 绑定源码 `d0d569fe415d7798584f3207d0e8817a7916c75f`：两个未签名客户端／Issuer 安装器，客户端内置公钥指纹 `FEF434964FE89178`，仍要求历史激活。此前的 53 项 Python、16 项 Node、24 项资源和 10 项包内烟测仅属于该候选。alpha.3 客户端 168295048 字节，SHA-256 `0e0454af6907912cfd628849bced6740f02f333f9ad5350e14466cc4f4e22e20`，作为本轮覆盖升级的固定公开输入。

## 团队协作和 Analytix 接入

新成员、分工、审核与发布权限统一见 [CONTRIBUTING.md](../CONTRIBUTING.md)，从其中一个合成用例开始；本页保留桌面与宿主专属边界。

长期入口为 [共享 React 面板＋宿主 adapter](frontend-host-adaptation.md)。`funds-panel.v1` 仍是 UI port；浏览器 DTO 不是已获接受的 IPC／权限契约。保持一个 Core Harness、案件／快照 authority 及每个用例一个数据所有者，不把独立 Electron 或第二套数据库搬进 Analytix。侧栏由有效 contribution、Core enabled/available 和当前案件 session 派生；换案／重绑／撤销先清旧显示和回调，缺宿主能力不回退独立 HTTP。实施前重新核对真实 Host，见 [windows-and-plugin-plan.md](windows-and-plugin-plan.md)。

### 会话设置运行时

外观、会话、模型、权限与隐私、快捷键和关于与更新使用 FundsTrace 的原生工作台表单，运行在 Agent 工作台的设置 Host 上。Agent 面板（含设置页）用 npm `@deepseek-ai/dsh` 0.2.3-alpha.4，配官方 Node 24.22.3（收据见 [desktop/harness/runtime](../desktop/harness/runtime/README.md)）；后台 2+1 复审使用同版本的独立文件子集。两条路径各自校验运行包，后台复审仍受所在平台隔离检查和启用条件限制。Agent 面板随安装版发布，设置里不提供关闭开关（面板本身可以折叠，维护者 12-10 决定）。安装版默认打开面板。运行时损坏时可用 `--no-agent` 单次启动排查，安装测试用正常入口核对进程启动、退出和二次启动。前台面板与后台复审分别启用。面板未开时，设置页的会话、模型、权限分区显示不可用。0.1.x 安装版在 `userData/agent-harness` 里的设置（用户层、密钥、智能体）会在第一次准备设置 Host 时迁入一次：新设置已存在时不覆盖；旧目录和旧会话保持原样，不迁移；老用户原来的权限档位保持不变，完全权限的默认值只用于新安装。迁入的设置如果启动失败，保留用户配置和既有权限，下一次仍用原配置重试。开发态仍只在合成模式下用 `--agent-workbench` 打开，并用 `FT_HARNESS_STAGE`、`FT_HARNESS_NODE` 指定 stage。

Windows 安装包不再直接带 stage 的约 4.2 万个文件（NSIS 写入约 4 分钟，升级与重装同样要删要写）：[runtime_archive.py](../scripts/runtime_archive.py) 把它打成 `resources/harness-runtime.tar`，收据 `resources/runtime-archives.json` 记归档名、SHA-256、解开后字节数、文件数、最深路径长度和标识（清单摘要前 8 位）。归档只含普通文件、按名排序、属主和时间固定；构建拒绝链接、非 ASCII 文件名和超过 186 字符的路径，并用系统 `tar.exe` 解一次逐文件比对。打开 Agent 面板的那次启动在后台把它解到 `%LOCALAPPDATA%\FundsTrace\r\h-<标识>`（[runtime-unpack.cjs](../desktop/runtime-unpack.cjs)；归档经 stdin 交给 `tar.exe`，边解边核归档摘要），刚解包后在工作线程里全量核对，通过才写树外的 `h-<标识>.ok` 并交给 Host；此后每次启动先做快速核对（清单摘要、恰好这些文件、CLI 与原生文件摘要，即归档化之前安装目录每次启动的口径）再交给 Host，面板就绪后在后台全量核对一遍，读失败隔几秒重试一次，仍不符就删标记、报 `verify_failed`（已开的会话不受影响，新开会话被拒），下次启动重解。目录与原安装目录一样由用户可写，这些核对防损坏和缺件，不防篡改；路径超长先退用 8.3 短路径，再不行报 `path_too_long`，另有 `tar_missing`、`disk_full`、`verify_failed`、`unpack_failed`，面板显示准备进度与原因。旧版本的 `h-*` 文件夹在准备新版本时删除；只有真正卸载才经 `\\?\` 删除整个 `r`，升级不删，下载的模型留着。磁盘占用因此约为原来的两倍（安装目录的归档加解出的树各一份：Harness 各约 0.66 GB、复审各约 0.07 GB，合计约 1.5 GB）。GitHub Windows 实测：升级 29.5 秒、同版重装 29.0 秒（原为 237 秒、252 秒），首次打开面板解包 63 秒（Defender 实时防护为机器默认状态）。其他平台的包仍把 stage 放在 `resources/harness-runtime`。Node 放在 `resources/harness-node/bin`，适配层和面板界面放在 `resources/harness-adapter`（界面在其中的 `ui/`），都在 asar 之外。`scripts/build-windows.ps1` 下载官方 node-v24.22.3-win-x64.zip 并核对 SHA-256，再用 `desktop/harness/runtime/stage.py` 构建 win32-x64 stage。electron-builder 不会复制 node_modules，所以其他平台由 afterPack 把 stage 复制进包并全量校验；Windows 的 afterPack 对 stage 全量校验后只带归档。其他平台每次启动只做快速校验，即核对清单、文件齐全、CLI 和原生文件的摘要；Windows 对解出的树按上文做快速核对加后台全量核对。Harness 起不来时只停用 Agent 面板，其余照常启动。原先的 0.2.2-rc.5 运行时已移除。安装版每个案件的 Agent 对话和写出的文件，按案件实例（id 加 created_at）保存在 `userData/agent-workbench/cases/c-<20 位哈希>`，重启后仍在。同一案件开多个窗口时共用一个 Host。目录归属只认 `registry.json` 登记表，不扫描目录。删除案件后，只有在完整案件列表确认删除、登记表属于当前数据目录、且没有 Host 在用时，才把该案件的目录移到回收站；移之前先删掉可重建的 profile 副本。Host 停止后，home 里不留模型密钥副本。案件包导出不含 Agent 对话和工作区。**这个状态不得发版**：安装版默认模型、Windows 进程树收口和默认开启要在后续阶段完成；`build-windows.ps1` 新增的 Harness 构建段也还没有在 Windows 上跑过。

全局搜索从应用自有 DSH 配置的持久会话读取用户消息和助手回复。工作台按案件 ID 和创建时间绑定工作区；已有原生工作区可在对应案件的「设置 → 会话 → 历史会话」关联或解除关联。检索和打开时分别核对案件归属，结果用原生会话 ID、事件序号与消息 ID 定位。打开早期消息时可继续向前、向后翻阅。仅存在于旧预览内存的聊天无法在退出后恢复。
