# 案件助手接入回执

#164 保持 Draft。设计对照保留在[工作台和导航原稿](prototypes/agent-workbench/README.md)。独立拆分见 [#167 工具栏](https://github.com/Eysn0130/FundsTrace/pull/167)、[#168 采样](https://github.com/Eysn0130/FundsTrace/pull/168)、[#169 外观](https://github.com/Eysn0130/FundsTrace/pull/169)。案件内容的云端使用仍待维护者决定。

## 固定版本与可行性

本次选官方 npm 的 alpha 标签 `0.2.3-alpha.4`。对应 Git 提交 `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`，核查时 npm 的 latest 仍为 rc.5。开发运行直接装载官方 Web profile 的完整页面与公开客户端模块。客户端更新、条件渲染和会话事件折算由上游处理。

| 验证项 | 实际入口和观测 |
| --- | --- |
| 输入栏 | 整块注册 `conversation.composer.bar`，使用会话绑定的 `useInput`、`inputActions.setDraft/submit`。官方流式消息、工具卡和回合结束均从同一次发送获得。[上游契约](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/client/ui-conversation/README.md) · [本地插件](../desktop/harness/client/composer/client.js) |
| 侧栏 | patch 禁用 `ui-sidebar`，自有包使用 `package.json#dsh.client` 和 `sidebar` 插槽挂载。启动图没有原左栏，右侧工具面板和会话服务仍可用。通过 `uiWorkspace` 新建或打开当前宿主会话，保留 `sidebar.settings` 的原生设置占位。[上游加载机制](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/docs/subsystems/client-modules.md) · [本地插件](../desktop/harness/client/sidebar/client.js) |
| 品牌 | `ctx.theme.overrideTokens` 同时提供明暗值，使用 `sidebar.brand.mark` 与 `conversation.hero.brand.mark`。实际页面读回主题值、插件所有者和品牌 DOM。上游样式表保持原版。[主题契约](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/client/ui-theme/README.md) · [本地插件](../desktop/harness/client/brand/client.js) |
| 能力和出站 | 逐项比对 dump 的完整配置、Host 活动服务、下发的客户端模块和预设工具，另以真实合成子会话检查请求扩展。[终端、浏览器、市场、账号、遥测及日志上传明细](../desktop/harness/policy/README.md) |
| 同源承载 | Electron 的隔离 Session 只向自有视图的精确本机 origin 注入 Main 凭据，WebSocket 还须命中当前绑定的 mux 路径。Main 把两段连接分开认证，只有 Python sidecar 接收原桌面 bootstrap，只有当前 Harness 接收私有 stdin 配发的 peer 凭据。关闭、换案或主文档离开时销毁转发与旧 socket。[同源网关](../desktop/harness/workbench/gateway.mjs) · [上游认证契约](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/client/connection/README.md) |

## 接入范围

普通桌面使用原有工作台。源码合成开发模式通过“显示 → 案件助手”打开，默认收起。每个窗口、每次案件创建身份使用独立临时 profile。关闭后在同一窗口重开同一案件可读取上游会话，旧页面地址随绑定失效。退出合成应用后删除临时数据。附件、审批、思考、Agent 提问、子智能体、后台任务、压缩、用量和文件卡均随官方整页加载，专门的真实流回归覆盖输入、流式文本、工具和结束。其他事件类型尚无逐项业务验收。

初版没有跨案件全文搜索、案件间归档管理、头像换装、插件市场或自动化周计划。旧 dock 的开闭和案件失效属于宿主窗口生命周期，由 Main 和薄面板控制；输入、当前案件会话侧栏与品牌分别交给三个客户端插件。图表业务控件、原件和真实案件文件未接入合成宿主。

## 已撤回的宿主注入

原 [settings-host.mjs](https://github.com/Eysn0130/FundsTrace/blob/21ea5403c2bcbef4df2d15e970e3a7ff4980d812/desktop/harness/settings-host.mjs) 与 [session-history.mjs](https://github.com/Eysn0130/FundsTrace/blob/21ea5403c2bcbef4df2d15e970e3a7ff4980d812/desktop/harness/session-history.mjs) 已退出运行。下表区分 Host 插件契约与客户端可调用的 Remote；直接获得 Host 对象不会授予浏览器相同能力。

| 旧服务 | alpha.4 的契约与处置 |
| --- | --- |
| `settings`、`settingsController` | Host 公开 describe、mutate、update 和 writable；客户端使用 settings Remote。原生设置负责文档修订和冲突。[Host settings](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/settings/settings/README.md) · [settings controller](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/api/settings-controller/src/index.ts) |
| `llm` | Host 公开 listProviders、listConfigurableProviders、discoverModels、listModels。远端的 models.catalog 返回分组目录，参数和返回类型与 Host 的单 provider 查询不同。[LLM](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/llm/llm/src/index.ts) · [模型目录](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/api/settings-controller/src/models.ts) |
| `credentials` | Host 有 describe、set、unset；Remote describe 接收引用数组。凭据编辑由上游处理，FundsTrace 不复制表单。[凭据 Remote](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/api/settings-controller/src/credentials.ts) |
| `deepseekAccount`、`agentPresets`、`pluginInventory`、`permissionPresets` | 四者分别拥有账号状态、预设、插件清单、权限目录。Host 的 defaultId 和 Remote 行的 isDefault 是不同表示。业务适配不再依赖服务内部的 provider ID 或 schema 路径。账号和插件管理按策略关闭。[账号](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/account/deepseek-account/src/index.ts) · [预设](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/preset/agent-preset-registry/src/index.ts) · [清单](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/host/plugin-inventory/src/index.ts) · [权限](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/interaction/permission-presets/src/index.ts) |
| `workspaceRegistry` | Host 的 list/create、归档和实体成员操作属于插件 API；客户端改经公开会话导航。宿主仅登记本次隔离工作目录。[工作区](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/workspace/workspace/src/index.ts) · [workspace controller](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/api/workspace-controller/src/index.ts) |
| `sessions`、`sessionPersistence` | Host 管理活动会话和 journal handle；旧实现自行遍历、改写事件，又依赖 JavaScript `Session.create`。alpha.4 的该模块只导出 Session 类型。现由官方会话接口与事件视图处理。[会话类型及导出](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/core/session/src/index.ts) · [存储契约](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/session/session-persistence/src/index.ts) |
| `sessionController`、`agentTeams` | 创建、重命名和选模有公开 Remote；resolveAgent 是 Host 侧方法，alpha.4 没有旧代码调用的 modelCatalog。团队设置的远端契约接受 agentId。现不从宿主向页面投影 Agent 对象。[会话控制器](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/api/session-controller/src/index.ts) · [团队接口](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/team/agent-team/src/index.ts) |

旧代码还按文件布局枚举语言、推断凭据所有者、解释 provider schema 并自建跨进程命令协议，这些假设随旧注入一并移除。公开的 `ctx.get/inject/effect/on` 是 Cordis 的生命周期机制。`--expose-internals` 服务于 Cordis 的 Node 模块加载器和 HMR。所验 Node 24.22.3 与受审原生加载组件能走上游回退路径，新的 Web 启动不传该参数。变更 Node、架构或运行包后须重验。[上游加载器](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/vendor/loader/src/internal.ts) · [HMR 检查](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/boot/hmr/src/index.ts)

保留的 Host 工作限于每次绑定的 peer 认证、初始化合成工作目录和发布前的能力读回。Electron 保留进程启动／回收、同源中转和撤销。配置指纹、运行包摘要、宿主读回、DOM 插槽所有者和真实回合回归共同检出升级不兼容。

## 开发与验收

运行包从精确 npm 锁和完整度摘要取包，按平台逐包过滤并验全文件清单。正式 electron-builder 配置使用原有白名单。详见[运行包](../desktop/harness/runtime/)及[按包清单](../desktop/harness/runtime/reviewed-packages.tsv)。选择 `FT_HARNESS_STAGE` 为受审暂存目录、`FT_HARNESS_NODE` 为官方 Node 24.22.3 可执行文件、`FUNDS_TRACE_PYTHON` 为锁定的 Python 3.11 环境，按 CONTRIBUTING 构建 frontend 后执行 `npm --prefix desktop run agent-workbench`。测试通过显式验收开关安装仅内存的模型，正常开发模式要求活动模型 Provider 为零。

Windows 前台宿主仍关闭。上游 [WebServer 监听器](https://github.com/deepseek-ai/deepseek-harness/blob/da0d9842537f4ce472691d53ad9467eaa5a0b0a8/packages/host/webserver/src/index.ts#L747) 接受 host 和 port。本轮未提供零能力 AppContainer 内的命名管道承载或原生隔离回执。跨平台取包不代表 Windows 零外联实测。相同 alpha.4 暂存为 Web 和 SDK 验收提供运行包。已有后台 2+1 的私有 Mac 研究入口另有原件、profile 与历史 SHA 约束，尚未用此候选完成真实后台复核或 Windows 迁移。新清单不能替换旧回执的证据身份。
