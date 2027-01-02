# Agent 面板的 Harness 组成

适用于上游 `dsh-v0.2.3-alpha.4`、Node 24.22.3 的 `web` profile。前台 Agent 面板沿用上游 DeepSeek Harness，下表记录嵌入适配和维护者确认的差异。受管启动用运行包自带的 YAML 解析器读 `--dump-default-config`，校验官方组成的 SHA-256，再生成宿主配置覆盖。

## 与上游的差别（只有这些）

| 项 | 做法 | 原因 |
| --- | --- | --- |
| 上游自带侧栏 `ui-sidebar` | 关，由 FundsTrace 的面板（embed）替代 | 嵌入集成 |
| 会话轨迹 `ui-trajectory` | 关闭官方插件；工具调用和模型重试的「查看」入口随视图注销，历史轨迹视图偏好回落到聊天 | 在原会话展开过程和阅读输出（维护者 2026-12-11） |
| 聊天工作记录 | 由 embed 挂载 FundsTrace 自有的 [D · 循迹线](../../../docs/prototypes/agent-workbench/navigation/work-icons.js)，可展开行悬停或键盘聚焦时，左侧动作图形原位换成下箭头，展开后显示上箭头。仅最外层分组保留一条细竖线，组内明细与工作行左边缘对齐。原控件继续处理键盘、点击和内容 | 标题位置固定，轻染当前主题色 |
| `web-runtime` | `openBrowser:false`、`printUrl:false` | Host 嵌在应用里，不另开浏览器 |
| 本机模型的上下文压缩 | 在未自定义的内置预设中为本机 9B 配置压缩预算，旧本机 4B 会话如需压缩也交给本机 9B | 上游默认预留的 65,536 词元超过本机窗口，会阻止有历史请求的旧会话继续发送 |
| 桌面产品遥测 `desktop-product-telemetry`、产品分析 `product-analytics`、插件清单上报 `plugin-package-inventory-deepseek` | 关 | 不经用户操作就会发往第三方 |
| 会话日志上传 | 设置行保留，设置档首次启动时写为关（`workbench/settings.mjs` seed v3），用户可以自己打开 | 同上 |
| 内置浏览器标签 `ui-sidebar-browser` | 显式开 | 与上游桌面版一致 |
| 自动审查 `dsh-experimental-auto-review` | 用它自带的补丁开启 | 用户要求权限菜单四项与上游一致 |
| 新会话默认权限 | 设置档首次启动时写为完全权限（seed v2），之后以用户选择为准 | 用户要求 |
| 「工作区内修改」 | 显示为「案件内修改」，功能不变 | 用户要求（案件即项目） |
| 案件只读工具 `fundstrace-case-query` | 仅在案件 Host 装入[画布适配器](../workbench/canvas-plugin.mjs)，从当前窗口的 `session/prompt` 关联本次任务，按 DSH Agent 作用域提供四个 MCP 工具和查证规程，核对本机模型路由 | [本案查证、撤销、升级与合成回归](../../../docs/case-database-tools.md#画布会话与上游升级) |
| 命令文字 `fundstrace-command-text` | 案件 Host 装入[一个插件](../workbench/command-text.mjs)，不改上游文件。命令及其子进程统一用 UTF-8（Python 靠 Host 环境变量 `PYTHONUTF8`、`PYTHONIOENCODING`，Windows PowerShell 5.1 另设写文件的编码），仍写 GBK 的程序按原字节解码；损坏的文字标为「〔文字损坏，无法读取〕」并要求换方式读，能读的文字一律不改；回答里的姓名、单位、长号码和金额若不在读到的文字里，末尾写明不能确认 | 中文 Windows 上命令输出的汉字全部损坏，Agent 据此编出姓名 |
| Office 文件 `fundstrace-office-files` | 仅在案件 Host 装入[文件插件](../workbench/office-plugin.mjs)，用公开的 `tools.register`、`tools/pre-execute`、`tools/post-execute`、`llm/stream` 和 `officeKit` 接口提供 `make_office_file`、`edit_office_file` 与 `read_office_file`。文件名按本案文件夹解析，写好后重新打开核对才算存成。网络、权限和上游其他工具不变 | [生成、核对与合成回归](../../../docs/case-database-tools.md#agent-生成的-office-文件) |
| 文件保护 `fundstrace-file-guard` | 仅在案件 Host 装入[保护插件](../workbench/file-guard.mjs)，用公开的 `tools/pre-execute`、`tools/post-execute`、`tools/result` 和 `llm/stream` 事件。拒绝用纯文本工具写 Office、PDF、图片和压缩包。其他会写文件的工具运行前给本案文件留副本，运行后核对，写坏的恢复，改过的在旁边留下“保存前”的一份。上游工具和权限不变 | [保护范围与升级核对](../../../docs/case-database-tools.md#本案文件的保护) |
| 先问再做（随 `fundstrace-file-guard` 装入） | 仅案件 Host。[ask-guard.mjs](../workbench/ask-guard.mjs) 用公开的 `tools/pre-execute` 和上游自己的确认卡：联网、连接器、能联网的命令，以及用户没有要求的命令和文件改动，先给用户看清内容再办，任何权限档都一样 | 用户要求案件数据不得在用户不知情时离开电脑，见[先问再做](../../../docs/agent-asks-first.md) |
| 网页文件预览（`client/embed`） | 以更高优先级占用上游 `.html` 预览的槽位：显示同目录的图片和样式，不运行脚本 | 同上；上游在开发者工具打开时运行脚本 |
| 白板插件 `fundstrace-canvas`（`client/canvas`） | 多插一个客户端插件：经上游公开的 `documentPreviews.register` 和 `sidebar.right.tab.document` 槽位，让 `.canvas`（JSON Canvas）在上游文档标签里以白板打开；React 取上游模块表 | 用户要求 0.2.1 带白板；上游没有这个文件类型 |
| 网关多两条路由 `outputs/save`、`outputs/read`（及 `outputs/create`） | 只对案件目录里已有的 `.canvas` 整份替换或读取，保存带基线哈希，别处改过就不覆盖；新建只建带编号的空白板 | 白板的保存；不是上游接口 |
| 工具角色的 Host（`role:'tools'`） | 每个窗口一个，承载「···」里的浏览器、终端；工作区不属于任何案件，换案件不关；从案件里打开的终端以该案件的工作目录为起点（[插件](../workbench/tools-folder.mjs)用公开的 `working-directory/access` 事件，目录由 Main 经进程管道告知），换案件后另开一个，原来的保留；只复制设置，不复制凭据和 agents；Host 停止后其 home 与关闭的案件一样清理 | 用户要求浏览器、终端不受案件限制 |

除上述确认外，其余能力全部按上游默认，包括 Agent 命令行、上网、插件与插件市场、创造模式、账号登录、远程连接、MCP、子智能体选模型、Office（LibreOffice 随运行包）、文件访问和联网。

## 各案件怎样拿到用户设置

设置页连到一个设置角色的 Host（多插 `settings-host` 桥）。它的 profile（`dsh/profiles/web`：上游的用户层，含插件、模型提供商、权限等全部设置）就是用户设置；每个案件 Host 启动时整份复制过去（连同旁边保存的凭据 `.credentials.yaml`、`.env` 和用户的 agents 目录；取不到设置就不启动），所以设置改动对之后打开的案件对话生效。默认模型：用户没在设置里选过时用本机模型，选过就用用户的。会话和工作区仍按案件分开（每个案件独立的 `DSH_HOME`）。例外是工具角色：浏览器和终端挂在窗口自己的工具 Host 上，不属于任何案件，看不到案件的会话。

反方向也成立：在案件的 Agent 面板里开关插件，上游写的是该案件自己的那份 profile（单个插件是 `cordis.patch.yml` 里某一行的 `disabled`，语音输入这类组合包是 `package.json` 的 bundles 清单）。案件 Host 停止时、以及任何案件启动前，[profile-sync.mjs](../workbench/profile-sync.mjs) 把该案件相对上次同步改过的开关并回设置档。只带开关：在某个案件里选的模型、提供商、权限等仍只属于该案件。组合包只带上游可选清单里、运行包自带的；不带装进案件的包，不带上表“关”的几项。设置这段时间自己改过的同一开关以设置为准。设置 Host 在跑时先让它退出再写。

能启动案件的设置留一份在 `profiles/web.good`。案件在组成核对或 Host 启动阶段被拒（取消、超时和此前的失败不算）时，先用这一份试启动本案；成功才把设置退回这一份，被换下的另存 `profiles/web.replaced`；仍失败则设置不动。

交给上游的 profile 只含官方两项和上游可选清单里、运行包自带的组合包（不含独立的 `dsh-cua-mcp`）。其他名字（装在别处的包、旧运行包才有的包）在 Host 启动前从它要用的那份 profile 里去掉，上游不会去找也不会加载，案件照常启动；设置 Host 用的就是设置本身，名字随之从设置里去掉。名单里有官方两项以外的名字、而 profile 又有自己的依赖或 `node_modules` 时，在上游读到它之前拒绝，也不拿上一份设置重试；因此这样的设置不接收案件带回的组合包开关。以上只管启动时：运行中的 Host 由上游按它自己的 `package.json` 热加载，与上游一致，不带回设置。用户打开了可选组合包时，默认组成与官方指纹不再相同：此时改在一份没人动过的临时 profile 上核对官方指纹（运行包未被替换），覆盖按用户实际组成生成。启动前的核对要求“关”的几项及其所属包的每一条都为关，不只看同 id 的最后一条。

本地语音模型（SenseVoice，约 240 MB）上游下载到各案件的 `DSH_HOME/speech-to-text`。摘要与运行包锁定值一致的文件收进设置目录旁的 `speech-to-text`（安装版为 `userData/agent-workbench-settings/speech-to-text/sensevoice/models/`，下分 `sensevoice-onnx` 与 `silero`），案件启动时以硬链接放回各案件（不能链接时复制），不重复下载。离线电脑把这几个文件按原名放进该目录即可，上游启用时自行校验；放错的文件在某个案件重新下载到正确文件后被替换。

## 保留的底线

1. 不经用户操作就外发的上报默认关（见上表）。
2. 后台 2+1 复核用的 Harness（`app/services/official_review_host.py`）照旧本机隔离、只放本机模型端口，与本目录无关。
3. Main 的引导令牌和 `x-ft-*` 请求头只发往 FundsTrace 自己的服务：不进 Host 的环境变量和参数，不随外部请求，网页也不能借应用源（含 ws:、localhost 写法）发请求、开窗或导航应用窗口（`desktop/host-policy.cjs`）。这条防的是网页和外发请求；前台 Agent 与用户同权限、无沙箱，除应用自己的数据（第 4 条）外，本机文件和进程本来就在它的能力范围内。
4. 案件之间互相隔离：会话、工作区、数据接口按案件分开；安装版在 Windows 上由系统拒绝 Agent 及其启动的进程读写应用自己的数据和其他案件，任何权限档都一样，其他位置与上游一致，做法和挡不住的情形见 [Agent 数据保护](../../../docs/agent-data-guard.md)。画布提问默认只带查账工具，文件和命令工具要由模型先调 `open_other_tools` 才出现，带附件的提问除外。查账工具登记不成时程序直接请用户稍后再问，不把这一问交给带文件工具的通用助手。
5. 全产品一个 Harness 版本：Agent 面板的设置 Host、案件 Host 和工具 Host，在开发版和安装版里都用同一个 0.2.3-alpha.4 运行包（回执见 `runtime/reviewed.json`，安装版放在 `resources/harness-runtime`），rc.5 已移除。后台 2+1 用[同版运行包的核定子集](../../../app/services/official_review_runtime.py)，独立隔离和授权。
6. 答复、文件预览和应用自己的页面不从外部加载任何内容，外部链接要用户看过完整网址并同意才打开（网关的内容策略和 `desktop/host-policy.cjs` 各拦一次），见[先问再做](../../../docs/agent-asks-first.md)。

## 读回与检查

升级前台 Harness 时，在隔离的候选运行树上运行 `node desktop/harness/tests/icons.mjs` 和 `node desktop/harness/tests/workbench.mjs`（环境见 icons.mjs 文件头）。对照新增或变更的过程摘要、组合调用、触发来源、工具专用行和原生控件，先从普通入口核实其行为，再在 work-icons.js 补充语义映射、图形和相应回归。多个动作用同一上游图形时优先按活动或工具名区分。新工作行未识别时先显示循迹线通用工具图形。工作明细中的代码工具栏使用同笔画的复制、换行、取消换行三枚补充图形，已复制和命令成功共用 D 稿对勾。核对深浅色、悬停、键盘展开、重开以及独立资源阻断后的显示，完成后再更新 [桌面回归中的锁文件摘要](../../tests/agent-work-icons.test.cjs)。宿主保留图形源。打包检查会核对[运行树中的工作行与图形清单](../runtime/verify-work-icons.mjs)，并将组装后的 SVG 模块、会话入口和网关逐个与本版源码比对。缺件、旧文件或未核对的清单变化会让检查失败。

- 读回（`readback.mjs`，Host 启动后执行）：上报服务和上游侧栏未挂载；聊天、设置、工作区和浏览器标签都在；本机模型提供商在；权限菜单四项、默认候选三项。
- 升级复核轨迹时，保持官方运行树、锁文件和通知完整。检查 `sessionToolResults` 服务和 `ui-trajectory` 客户端均未挂载；用合成命令走查工具输出仍可展开、旧轨迹偏好重开后仍能在聊天继续。开发者工具的其他选项保留。
- 离线组成检查：`node desktop/harness/policy/check.mjs <stage>`（沿用旧名，检查的是组成，不再是断网）。
- [本机上下文回归](../tests/local-context.mjs)使用正式 Harness 和合成回环答复，核对四种原生预设从 4B 切换到 9B 后能再次发问，旧会话和连续对话能在本机压缩。前台声明窗口为 32,768 词元，未另设普通回复上限时从约 20,480 词元触发压缩，摘要上限为 4,096 词元。ptc 的工具占用较多，最近原文保留目标为 2,048 词元，其余预设沿用 16%。仅为未被用户改写的原生预设配置本机路由，远程选项不变。此处不改变后台复审的 16,384 词元预算。
- 回归：`desktop/harness/tests/settings.mjs`（默认值、重启保留、案件读回默认权限、令牌不在进程里）、`workbench.mjs`（完全权限真能写到案件外、令牌不在任何进程的参数与环境里）、`browser.mjs`（上游浏览流程、网页碰不到应用、请求头不外流、外链经用户同意后走系统浏览器）、`ask-guard.mjs`（藏在资料里的指令）、`nothing-outside.mjs`（答复和预览零外部请求）、`tests/test_official_review_isolation.py`（后台 2+1 断网）。

开发版 `--agent-workbench` 的 profile 每次启动新建，重启后设置不保留属预期；安装版的设置 home 在 userData 下。
