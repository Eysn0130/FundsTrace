# Electron、安装器与离线签发工具

继承[根规则](../AGENTS.md)。根目录的 [desktop_backend.py](../desktop_backend.py) 也适用本文件。应用保持独立的 appId、数据目录、更新源、升级与签名身份，不借用 Analytix 权限。Issuer 离线运行，不读案件。依[许可说明](../docs/licensing.md)携带许可证，保留[历史签发材料](../docs/activation-history.md)。

## Code Review Rules

- 每次特权操作核对当前窗口、文档来源和绑定。新 IPC、导航、下载不得把 Main 权限或认证头交给页面。允许的外部浏览器请求也不能携带 FundsTrace 请求头。换案、窗口关闭或导航后，旧回调不能取得新上下文的权限。
- 安装、升级与卸载只关闭能证明归属的服务，进程名相同不够。默认卸载保留案件数据。下载失败、更新包不匹配或服务未安全退出时不得继续安装。资源白名单不授予运行时访问权。
- 知识库入口须核对 [Main 策略](host-policy.cjs) 的 `KNOWLEDGE_ENTRY` 与[后端](../app/services/knowledge/__init__.py) 的 `ENTRY_OPEN`。两端须一致。引擎随包且摘要匹配不代表功能已开放。改动时验证关闭分支，开放条件按授权在隔离环境取证。

## 按影响验证

- 从仓库根运行 `npm --prefix desktop ci --ignore-scripts` 可在隔离环境准备 Node 检查，随后运行 `npm --prefix desktop test`。验 GUI 另核 Electron 运行时。按[合成预览](../CONTRIBUTING.md#合成界面与本地启动)隔离临时库、用户和会话目录，改变 Main、preload 或启动流程后重启测试实例。
- 等启动遮罩退出并实际操作工作台。调整真实 `BrowserWindow`，对照内容区、业务 `WebContentsView` 与渲染视口，计入标题栏和缩放，用带边界的整窗截图核对灰边、遮挡与裁切。
- 按改动核对[来源策略](tests/browser-policy.test.cjs)、[会话失效](tests/agent-gateway.test.cjs)、[更新](tests/updates.test.cjs)和[知识库资源](tests/knowledge-engine.test.cjs)。后端与资源改动联查 [Python 资源检查](../tests/test_desktop_resources.py)、构建配置和实际清单。
- 原生后端使用 Python 3.11 和 [桌面锁文件](../requirements-desktop.lock)。安装、升级、卸载、更新安装链或装载契约改动，在目标系统按[桌面交付](../docs/desktop-delivery.md)核对 Windows x64、PowerShell 7 和 [构建入口](../scripts/build-windows.ps1)。仅改状态提示验证实际流程，不默认正式打包。
- 记录候选、版本和安装包摘要。区分源码预览、包内冒烟、静默安装与 Windows GUI、DPI、系统保存和恢复。[知识库专项](../docs/knowledge/windows-acceptance.md)只用合成资料。正式资金业务验收另按根规则，用授权副本从普通安装入口核对导入、同笔、追踪、画布和 Agent Harness。
