# 循迹 Agent 工作台 · Claude Code 接手审阅

本次提交把已选定的工作台设计、可运行的合成预览和已进入桌面端的能力交给接手人。冻结基线为 `cec21206822a3fd73ebd81dad349b686b4a1fddc`。请先审本 PR 对当前 main 的差异，选择下面的普通用户入口复验，再决定如何合入与接续。[下一张工单 #163](https://github.com/Eysn0130/FundsTrace/issues/163) 承接后台复核选模。

## 哪一层由谁维护

FundsTrace 负责窗口、案件和画布入口、侧栏、主题、设置及领域操作。前台 Agent 的能力、会话生命周期、Skills 和权限行为跟随用户配置的官方 DeepSeek Harness。消息正文、Markdown、流式增量、工作步骤和工具调用继续使用上游会话组件。这样上游改进可以随固定版本升级，项目只需维护外层交互和领域扩展。

当前桌面设置及历史运行时锁定 DSH `0.2.2-rc.5`；会话视图与 SDK 合成预览锁定 `0.2.3-alpha.2` 的提交 `4b399c39a6d1479cd84ca591b4d7c88e24d38a96`。升级时请审两者的注册、事件、渲染、持久格式和回退契约。下面列出的入口分别说明了现有实现，版本统一及生产接线由后续审阅决定。

## 当前候选

| 状态 | 用户能做什么 | 代码与复验入口 |
| --- | --- | --- |
| 已接入普通桌面，macOS arm64 已验证 | 在同一设置窗口使用外观、会话、模型、权限与隐私、快捷键、关于与更新。主题与重点色即时生效；外观字体、会话预设与工具步骤按实际 DSH 设置呈现。配置预置或自定义 Provider，分别调整连接、模型目录和重试策略。 | [设置外壳](../static/appearance.js)、[会话设置](../static/conversation-settings.js)、[Provider 表单](../static/provider-options.js)、[私有 DSH 宿主](../desktop/harness/managed-runtime.mjs)。凭据由受管服务处理。 |
| 已接入普通桌面，macOS arm64 已验证 | 全局搜索当前可访问案件。空输入展示最近聊天，输入后可按类型筛选。原生持久日志中的用户及助手正文可跨案搜索，点选后切回原案并定位到对应消息。有明确归属的历史进入搜索；已有 DSH 工作区可在「设置 → 会话 → 历史会话」显式关联。 | [共用搜索弹层](../static/agent-global-search.js)、[历史读取与定位](../static/session-history.js)、[原生会话访问](../desktop/harness/session-history.mjs)。普通桌面的历史阅读器按原生消息身份呈现可见正文；右侧完整交互 Agent 的富消息复用见下行。 |
| 已在合成预览验证 | 右侧 Agent 可浮出或分栏，支持会话导航、置顶、搜索、新建与折叠；底部输入区保留案件／画布上下文。头像弹层、导航和控件复用主题 Token。中间区域实际导入 DSH 的用户消息、Assistant Markdown、步骤与工具卡片组件，输入区指令菜单复用上游 MenuView。 | [工作台与宿主](prototypes/agent-workbench/dock.js)、[上游组件导入](prototypes/agent-workbench/dsh/preview-fixture.tsx)、[上游版本与预览启动](prototypes/agent-workbench/README.md)。界面演示和受控 SDK 事件不等同于已交付真实外部 Provider 的端到端流式聊天。 |
| 已在合成预览验证 | 插件与自动化进入右侧内部页面，左侧画布可继续操作。插件提供四项内置配置、原 B「切面单体」图标、分行主副标题、启用项回显。自动化采用周计划和全部任务视角。设置分类与会话选中用整行底色；「新建会话」跟随主题色。 | [插件与周计划](prototypes/agent-workbench/navigation/README.md)、[DSH 接入对照及管理边界](prototypes/agent-workbench/navigation/DSH接入核对.md)。本地演示条目、真实宿主管理操作和正式安装链分别验收。 |
| 待开发 | 正式前台 Agent 根据用户配置在内置模型和 API 模型之间选择，贯通实际回复、工具调用和流式输出。通过 FundsTrace 的 MCP、插件、Skills 或 CLI，让用户在右侧提出任务后能在左侧画布看到可核对的结果。 | 由 Claude 审阅可用的上游扩展点和现有 FundsTrace 画布操作，裁决需要哪些接口、谁授权、怎样定位和验证结果。产品不另建 Agent 引擎。 |
| 独立后续工单 | 后台“2+1”的第三路默认 Qwen3.5-4B，可选择共享 Provider 中的具体模型；全局设定，远程复核按案件启用。两个首判仍先完成各自判断。 | [#163](https://github.com/Eysn0130/FundsTrace/issues/163)。模型适用性、复核 profile、资料范围、Skills、工具、重试与回退均交由 Claude 研究裁决。当前 PR 未上线第三路替换。 |

### 已确认的前端样式

以下是从本候选的合成工作台截取的图，可对照侧栏层级、输入框、消息与画布的比例、B 版插件图标、主副标题和周计划布局。浏览器标注框不属于产品状态。

[工作台与会话](prototypes/agent-workbench/review/workbench.png) · [插件](prototypes/agent-workbench/review/plugins.png) · [自动化](prototypes/agent-workbench/review/automation.png)

## 请 Claude 优先审这四件事

1. **前台与上游的分工。** 核对工作台外层和消息区域的边界。哪些只是预览数据，哪些已使用原生组件，哪些需要接生产事件流？后台为 Qwen 或复核场景做的限制应留在该用途。请依据代码及上游契约判断前台是否误继承了限制。
2. **桌面与预览的边界。** 确认桌面资源清单、原包与 Node 校验、Main/preload 身份检查和退出回收。合成路由只在显式预览启动时注册。公开候选中的预览视图从锁定源重建；通用导航 SVG 使用项目可分发的 Tabler 图形，保留各控件的用途和位置。
3. **案件、会话与持久状态。** 复核工作区关联／解除、过期请求、同名会话、跨案消息定位、多窗口与权限边界。确认模型配置、案件外发许可、工具执行权限各自有清楚的生效位置。
4. **产品业务链路。** 审主线现有的两首判、复核触发、原件核证与正式回执。评估哪些扩展能帮助导入、同笔、追踪减少人工处理，哪些调用仍应待核。请将关于第三路的技术裁决与验收结论记入 #163。

## 已有证据与复验

- 普通 macOS 桌面包用隔离用户目录和真实随包 DSH 做过完整冷启。两个不同案件含同名会话，从乙案搜索仅在助手正文出现的词，打开甲案后核对原生 session ID、事件 seq、message ID、可视焦点和高亮。分页 32/32，错案、错消息 ID 和未关联读取均被拒绝。[可执行验收](../scripts/agent_preview/check-history.mjs)
- 受控浏览器路径覆盖 Provider 新建、凭据状态与重开、会话设置即时生效、会话改名与归档；用新浏览器和重启的 DSH 进程验证跨案搜索。采用合成凭据和本地服务。[集成脚本](../scripts/agent_preview/check-settings.mjs) · [桌面交付与目标平台](desktop-delivery.md)
- 复现普通桌面冷启可运行 `node scripts/agent_preview/check-history.mjs "/absolute/path/to/FundsTrace.app"`，测试环境需提供 Playwright；可用 `FT_PLAYWRIGHT_MODULE` 指向已安装模块。复现界面先按[预览说明](prototypes/agent-workbench/README.md)构建。Windows 安装后验收、真实第三方 API 调用和三域业务效果，均需独立证据。本 PR 的合成结果不能替代这些验收。

审阅回执请注明 PR head、检查入口、实际结果、阻塞项及建议顺序。维护者据此决定合入和后续施工。
