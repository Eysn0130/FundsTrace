# 循迹 Agent 工作台 · Claude Code 交接

本候选在 `codex/agent-workbench-interaction-preview`，基于 main `cec21206822a3fd73ebd81dad349b686b4a1fddc`。两轮开发共用 Draft PR #164。首次审阅请看完整差异，已审过第一轮的接手人可从 `444ac90e5d74c674d9958c48f1c8857e85ea9b50` 开始审增量。交接以 PR 当前 head 为准，最终检查结果和运行链接见 PR 正文。[完整差异](https://github.com/Eysn0130/FundsTrace/pull/164/files) · [第二轮增量](https://github.com/Eysn0130/FundsTrace/compare/444ac90e5d74c674d9958c48f1c8857e85ea9b50...codex/agent-workbench-interaction-preview)

## 当前能从哪里使用

| 入口 | 用户操作 | 验证范围 |
| --- | --- | --- |
| FundsTrace 普通桌面设置 | 外观、会话、模型、权限与隐私、快捷键及关于与更新共用设置窗口。主题和会话偏好即时生效，预置与自定义 Provider 共用凭据管理。 | 第一轮在 macOS arm64 验证包检查桌面接线。隔离 rc.5 宿主与 Chromium 覆盖 Provider 的新建、编辑、凭据读回和冲突处理。[设置外壳](../static/appearance.js) · [Provider 与会话设置](../static/conversation-settings.js) |
| 全局搜索与归档 | 从任一获准案件搜索持久的聊天正文，打开命中后切回原案并定位消息。「设置 → 已归档的会话」支持按案件、标题和更新时间查找、查看、恢复和删除。 | 第一轮 macOS 包验证过重启后跨案原消息定位。第二轮的归档页已接入普通桌面 IPC，并经 Chromium 和真实 rc.5 宿主验证，尚待安装版 GUI 复验。[历史适配](../desktop/harness/session-history.mjs) · [归档设置](../static/archived-conversations.js) |
| 普通 G6 画布工具栏 | 命令超宽时显示一条无边框底部滑轨，普通鼠标滚轮可横移，空间足够时自动收起。 | Chromium 实测普通 G6 和带 Agent 的入口、按钮位置与尺寸、分隔线调宽、四个页签、紧凑模式、菜单和画布缩放。Windows 鼠标与安装后 DPI 待验。[工具栏](../static/ribbon.js) · [尺寸契约](graph-workspace-plan.md) |
| 右侧 Agent 合成预览 | 新建、置顶、重命名、全局搜索、归档与删除会话，使用底部输入区、头像、插件和自动化。左侧画布保持可操作。 | 完整右侧 Agent 从源码预览进入。配对 rc.5 时，前台会话可从真实模型目录选模型和推理等级、启停团队协作。宿主设置与历史写回已验证，真实外部模型端到端推理、工具调用和流式回复仍待生产接线。[工作台](prototypes/agent-workbench/README.md) · [模型选择器](prototypes/agent-workbench/model-chooser.js) |
| 后台 2+1 | 现行版本由两首独立判断，满足复核条件时使用本地 Qwen3.5-4B。 | 可替换第三路复核模型单独由 #163 接续。[工单 #163](https://github.com/Eysn0130/FundsTrace/issues/163) |

## 已确定的交互

第一轮确立工作台外层、会话消息区域和设置的分工。FundsTrace 维护窗口、导航、输入区、设置、案件与画布授权。中间消息区域复用上游的用户消息、Assistant Markdown、工作步骤和工具卡片，指令菜单复用上游 MenuView。前台 Agent 的 Skills、权限与会话生命周期跟随官方 DSH 和用户配置。桌面设置及历史宿主固定为 `0.2.2-rc.5`，消息视图与 SDK 合成预览固定为 `0.2.3-alpha.2` 的提交 `4b399c39a6d1479cd84ca591b4d7c88e24d38a96`。[原生组件导入](prototypes/agent-workbench/dsh/preview-fixture.tsx) · [DSH 接入对照](prototypes/agent-workbench/navigation/DSH接入核对.md)

本轮在这些入口上补齐了以下操作。

- **导航和输入。** 会话侧栏贴合消息区域，悬停交界可拖动。「新建会话」旁收起侧栏，右上角收起整个 Agent。置顶图钉位于行尾，鼠标移开后恢复普通状态。加号保持中性色，完全权限用红色标示。头像动作支持悬停、键盘试播和系统减少动效偏好。
- **归档和删除。** 空闲会话直接归档，Toast 提示结果，在设置的「已归档的会话」取消归档。运行中归档需确认停止任务并核对回执。删除使用 FundsTrace 整窗居中确认框，默认焦点在「取消」。删除按案件实例持久记录移除标记，作用于导航、搜索和按 ID 读取，底层 DSH 日志保留。
- **插件和自动化。** 插件名称和说明分行，启用的实验项回显在父页。自动化 B 版周计划可以切周、按状态筛选、打开任务或查看运行记录，同一任务跨日同色、同刻任务分行。接真实自动化宿主时，日期和投递记录由宿主提供。右侧试验页的合成排程用于核对交互。
- **画布工具栏。** 滑轨跟随当前命令行，保留选定的 16px 命中区。鼠标滚轮、拖动与键盘共用原滚动位置。上方案件／画布选择保持原位。

设计图和运行截图分开保留。以下三张为合成案件的实际工作台截图。[工作台](prototypes/agent-workbench/review/workbench.png) · [插件](prototypes/agent-workbench/review/plugins.png) · [周计划](prototypes/agent-workbench/review/automation.png)

## 请 Claude Code 审什么

1. **上游边界。** 对照两个固定版本复查消息、流式事件、工具调用和指令菜单。核对模型、推理等级及团队开关是否写回正确的前台会话。小模型复核的限制留在后台 profile，前台继续随官方上游升级。
2. **案件与窗口边界。** 从乙案搜索甲案同名会话的正文，核对案件、原生 session ID、事件 seq 和 message ID。再检查工作区解除关联、两个窗口恢复同一会话、删除后重开和「包含已归档」搜索。归档页与侧栏应读回同一结果。
3. **普通入口与分发。** 核对 Electron Main/preload 对历史操作的授权、桌面资源白名单、宿主锁定版本和回退。配对预览里的前台选模以及预览 SDK 的合成消息需独立于普通安装包验收。Windows 安装后补验鼠标滚动、DPI、下拉菜单与画布缩放。
4. **业务扩展。** 研究用 FundsTrace 的 MCP、插件、Skills 或 CLI 把用户在右栏提出的任务落实到左侧画布，保留案件授权、原件核证与正式写回。由 Claude 裁决各扩展的职责和施工顺序。

## 怎么复验

- 从仓库根目录按[预览构建说明](prototypes/agent-workbench/README.md)编译锁定的原生视图，运行 `scripts/preview_synthetic.py --agent-workbench --graph-nodes 7 --graph-shape hub`。在启动输出的 Agent workbench 地址后加 `&navDesign=rail`，可从同一窗口核对侧栏、插件、周计划、主题及滑轨。
- 在 macOS 运行 `node scripts/agent_preview/check-settings.mjs`，用 `FT_DSH_NODE`、`FT_DSH_CLI` 指定固定 rc.5 的 Node 与 CLI。可通过 `FT_PREVIEW_PYTHON`、`FT_PLAYWRIGHT_MODULE` 和 `FT_BROWSER` 指定本机测试依赖。该脚本使用临时 profile、合成凭据和禁止外连的宿主，覆盖设置、归档、恢复及重启后跨案定位。[设置与冷启集成测试](../scripts/agent_preview/check-settings.mjs) · [双窗口归档测试](../scripts/agent_preview/check-archive-windows.mjs)
- 工具栏回归使用 `python scripts/test.py tests/test_ribbon.py tests/test_toolbar_menu.py tests/test_ribbon_commands.py tests/test_workspace_shell.py tests/test_desktop_resources.py -q`，桌面回归使用 `npm --prefix desktop test`。对要验收的 macOS 包运行 `node scripts/agent_preview/check-history.mjs "/absolute/path/to/FundsTrace.app"`，核对真实随包 DSH 日志的冷开、分页和可视定位。[普通桌面冷启测试](../scripts/agent_preview/check-history.mjs)

## 接续 #163

请先对 #164 的当前 head 给出审阅回执，写清入口、证据、阻塞项和建议顺序，由维护者决定合入。#163 复用 Provider 配置，前后台独立选模。后台全局默认本地 Qwen3.5-4B，用户选定具体 API 模型后按案件显式启用远程复核。规则和两路本地首判先行，只替换满足复核条件的第三路。模型就绪判断、可外发材料、后台 Skills、工具、重试与失败处理由 Claude Code 研究裁决，并在原业务入口核验结果和回执。[工单及验收范围](https://github.com/Eysn0130/FundsTrace/issues/163)
