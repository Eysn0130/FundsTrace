# Harness 开发版能力策略

本目录适用于上游 `dsh-v0.2.3-alpha.4`、Node 24.22.3 和新建的合成 `web` profile。受管启动使用运行包自己的 YAML 解析器读 `--dump-default-config`，校验官方 225 行配置的 SHA-256，并从这份树生成补丁。Cordis 的 `config` 整字段替换，因此工具限制必须写回三份预设（标准、PTC、极简）各自的 `config.plugins`，保留其余配置和 `!!js` 表达式。模块、行、预设或默认值发生漂移时，生成器拒绝继续。[固定源码](https://github.com/deepseek-ai/deepseek-harness/tree/da0d9842537f4ce472691d53ad9467eaa5a0b0a8) · [补丁语义](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/include/src/patch.ts)

| 能力 | 已限制的入口与读回 |
| --- | --- |
| 终端 | 只开放用户自己手动用的终端标签（Host 终端控制器与侧栏终端），运行在本案工作文件夹、与 Host 同一 macOS 沙箱内：无外网，家目录只读（不能埋启动脚本），只能用自己分配的伪终端，不能把操作交给沙箱外（LaunchServices、launchd、Apple 事件）。三种预设的 Bash、PowerShell 和持久终端仍关闭；Agent 终端工具包（实验终端 bundle、终端面板、终端工具）不进运行包。读回检查实际服务、Web 模块、预设激活状态，并确认没有 `terminal_*`、`user_terminal_*` 工具。Windows 上 Host 尚未接通（W2 隔离实测前不运行）。 |
| 内置浏览器 | 开放用户自己的侧栏浏览器标签（纯客户端、无 Host 部分），其网络由 Main 管：像普通浏览器一样默认联网、不弹确认（用户可在本案文件「浏览器」下关闭联网），只能到公网地址：每个外部请求（网页自己发起的也一样）都先解析域名，解析到本机、内网或特殊地址即拒（放行的名字不在 Main 缓存，每次重查；残余：解析检查与浏览器实际连接之间若 DNS 被重绑定到内网，只能靠 Chromium 自身的本地网络限制，尚未实测）；应用本身由请求规则另行拒绝；WebRTC 不走 UDP 旁路（已知缺口：WebRTC 的 TURN/TCP 仍可直连本机或内网 TCP 端口，仅在联网开启且有网页打开时存在，计划由 Main 自有的浏览器流量代理收口，回归记录该数值）；网页发起的请求不带 FundsTrace 凭据头，网页（含其不透明子帧）不能导航应用窗口；开着网页或沙箱预览时一切弹窗被拒（应用自己的「全案分析」等走 Main 专用通道），回复里的远程图片永远不加载（CSP img-src 只放本源），上游「关闭沙箱限制」按钮在对话帧和文件区都隐藏，缺少沙箱属性的网页帧直接卸载；关闭联网时 Main 切断已有连接、面板卸载网页，「在系统浏览器中打开」需联网且只限公网地址。关闭外部应用打开入口（上游 open-in-app 不限类型，本案文件的「用其他应用打开」改走 Main 的白名单）和模型 Web 工具。另关闭全部搜索、抓取适配器，检查两个 Provider 名录均为空。 |
| 权限 | 与上游一致：对话里四项（仅可查看、案件内修改＝上游“工作区内修改”、完全权限、自动审查 EXP，后者由上游可选包 `dsh-experimental-auto-review` 原样开启，用对话自己的模型审查），默认完全权限（设置档首次启动写入一次，之后以用户选择为准）。案件 Host 的 macOS 沙箱按上游完全权限放开文件读写，只拦两类：①自动运行位置（shell 启动文件、`~/.config/fish` 等、`~/.ssh/rc`、`~/Library/LaunchAgents`、`LaunchDaemons`、`StartupItems`、登录项与终端偏好，另禁偏好写入）不可写；② FundsTrace 自身数据（userData、数据目录、全部案件家目录、设置目录及 `FT_AGENT_PROTECTED_PATHS` 追加的本机路径）不可读写，FundsTrace 程序与运行包只读；通往这些位置的各级目录不可改名删除。网络、LaunchServices、launchd、Apple 事件仍全关。设置 Host 始终只能写自己的目录。读回断言默认权限与 Main 带入值一致、四项菜单与三项默认候选都在。Windows 上 Host 尚未运行，对应清单待 W2 实现。 |
| 插件市场 | 固定 Web bundle 名单排除可选终端及市场 bundle。关闭插件管理、推荐、Cordis 运行工具、MCP 管理与账号入口。检查 Host 无市场或安装服务、客户端无对应模块。 |
| 账号及远程连接 | 关闭 DeepSeek 账号、账号推理、账号设置、通知及远程连接。受管入口以 Main 的本地认证插件替换官方 token，保留本地通信。 |
| 遥测 | 关闭会话 OTel、桌面产品 OTel 和客户端产品分析。子进程另显式设 `DSH_TELEMETRY_DISABLED=1`。 |
| 会话日志上传 | 整行关闭 `session-log-deepseek` 及其设置入口，另关闭反馈和独立的 `plugin-package-inventory-deepseek`。在有事件的合成子会话上调用官方请求扩展注册表，确认字段和归属头都为空。 |

此外，策略关闭三个正式模型适配器、官方左侧栏、Office Kit 和定时计划，禁止 Web Host 自动打开浏览器或打印地址。日常开发入口的模型名录为空。交互验收可通过独立 fixture 显式添加一个内存模型，传入预期的 `fundstrace-synthetic` 模型名，由读回核对唯一 Provider 和模型。开启合成模型无需凭据或推理服务。

## 接入与复验

1. 用锁定运行包执行 `--profile web --dump-default-config`，将输出传给 `await createHarnessPolicy({runtimeDir,dump})`。
2. 将补丁及 Main 明确提供的本地插件应用到同一个临时 profile，读取 `--dump-config`。调用 `await verifyHarnessPolicy({runtimeDir,dump,extraEntries,syntheticModel})`，其中 `extraEntries` 是按顺序提供的完整本地插件声明，`syntheticModel` 仅由显式测试入口提供。
3. 在 `ctx.appReady.onReady` 提交后调用 `await readHarnessPolicy(ctx,{syntheticModel})`。父进程收到成功结果后开放入口。启动检查分别覆盖配置合成、进程实际注册的服务、预设和客户端目录。界面渲染及交互由 Electron 验收检查。
4. 使用已预置的运行时执行下列独立验收。参数指向包含 `node_modules` 的目录。脚本创建并清理临时 HOME、工作区及会话，只公布测量结果。macOS 使用 Seatbelt 禁止一切出站。Linux 入口检查网络命名空间的接口名单和回环状态，CI 需预先创建独立命名空间并启用 lo。

```sh
"$HARNESS_NODE" desktop/harness/policy/check.mjs "$HARNESS_RUNTIME_DIR"
```

三个隐私行为在固定 npm 发布物上以进程内请求准备做过开关对照。启用会话日志时，合成子会话产生 `dsh_session_log` 及两个归属头。仅设 `config.enabled: false` 会保留两个归属头。整行禁用后两者都消失。关闭日志后，`dsh_plugin_packages` 仍由独立插件产生，需另行关闭。原生 DeepSeek HTTP 适配器另外写入匿名用户 ID 以及有会话时的会话 ID。这些标识属于适配器本身，所以开发检查同时要求正式模型名录为空。进程级出站限制、临时数据目录及宿主导航策略仍需独立落实。[会话注册逻辑](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/session/session-log-deepseek/src/index.ts#L206-L224) · [插件清单贡献](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/plugin-package-inventory-deepseek/src/index.ts) · [原生适配器头](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/llm-deepseek/src/adapter.ts#L150-L163)

本机 macOS arm64 使用固定 npm 运行包与 Node 24.22.3，对同一离线 profile 分别传入和省略 `--expose-internals`，均能启动并取得 HMR 服务。官方 Loader 可通过本地原生 addon 取得内部模块，HMR 检查的是 Loader 能力。实际裁剪安装、Windows 和其他 Node 版本需用各自的运行包复验。[Loader 回退](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/loader/src/internal.ts#L108-L119) · [HMR 启动条件](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/boot/hmr/src/index.ts#L307-L313)

## 设置角色与新增限制（12-09）

- 创造模式（`preset-cordis`）整行禁用，读回断言只剩标准、PTC、极简三份预设。
- 子智能体选模型：设置页（`ui-settings-subagent`）禁用，`subagent-model-selection-settings` 钉为 `{enabled:false, allowedModels:[]}`，子智能体跟随会话模型；读回断言没有可选路由。
- Agent 工作台模式下，设置页连到一个设置角色的 Host：与案件 Host 同运行包、同沙箱、同策略，多插 `settings-host` 桥。新建设置 profile 时把“显示代码工作视图”写成关。
- 用户设置（`USER_SETTINGS`）：只有这些行、这些键可以和钉死配置不同。主题与语言（`ui-theme`、`locale`）归嵌入会话运行时所有，任何 Host 都只做值域校验（主题限 light/dark/system，语言限语言代码），Main 不携带；所以同一行里的字号字体暂不带到案件。其余（工作步骤展示、收起时机、收起后回复、用量显示、链接打开方式、代码工作视图、默认权限、生成期间发送、默认预设）：设置 Host 按值域校验后剔除，home 持久；每个案件 Host 由 Main 用整行补丁带入设置页当前值（home 根只读），逐项全等、缺项拒绝。设置读不到时案件不启动（不回落上游默认）。「完全权限」在用户裁决前不带到案件（案件维持工作区内修改）。工作台模式下不接受模型提供商变更（外部模型未接入，提供商行不在白名单，写入会让设置 Host 下次启动被拒）。其余任何差异照旧拒绝启动。设置改动对之后打开的案件会话生效。
- 回归：`FT_HARNESS_STAGE=… FT_HARNESS_NODE=… node desktop/harness/tests/settings.mjs`（改设置、重启设置 Host 后仍保留，案件 Host 带着该值启动）；`desktop/tests/agent-settings.test.cjs`（值域、全等、缺项）。
- 开发版 `--agent-workbench` 整个 profile 是一次性的（每次启动新建），所以应用重启后设置不保留属预期；设置 home 在 userData 下，安装版接入工作台时即持久。
