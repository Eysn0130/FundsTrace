# React 工作区与共享面板

继承[根规则](../AGENTS.md)。`/workspace/` 与 G6 并存。[面板契约](../docs/frontend-host-adaptation.md#当前模块与契约)由 [panel/index.ts](src/panel/index.ts) 导出。面板只消费宿主绑定的案件会话，选案、路由、HTTP 和文件导航由外壳、standalone 和 adapters 负责。UI 接口不授予宿主数据或受保护显示权限，也不代表已接入 Analytix。

- 共享面板样式限于 `.funds-trace`，按容器宽度响应，不重置宿主页。独立页面的全局布局放在 standalone。[开发宿主预览](../docs/frontend-host-adaptation.md#开发期合成宿主)只用内存合成数据，不接业务 API 或业务库。核对[共享资源](src/vite.config.test.ts)可独立加载，生产产物不得含演示夹具。
- 案件页与画布共用导入流程。改共享导入时核对 [React 挂载](src/standalone/import-entry.tsx) 和 [G6 调用](../static/unified-import.js)。先构建再从两端验证，防止画布仍在用旧产物。

## Code Review Rules

- 同案重绑、换案和撤销后，旧请求、已捕获的动作和迟到错误不得影响新界面。核对 caseId、scopeKey、generation 和撤销信号。仅改变导航等待提示时不得误撤销有效会话。
- 嵌入页先验直接父窗口、精确同源和协议。允许初次绑定和合法新代次，拒绝代次倒退或同代冲突。回包须匹配当前绑定的请求，案内通知须匹配当前上下文。切案要等目标上下文到达，不能仅凭成功应答。
- 宿主缺少可选动作时禁用或隐藏，不得绕过宿主另拼 HTTP 或导航。金额、ID 和计算口径按服务原值传递，不从显示文本重算金额、身份、事件或本金。过期预览、未决建议不得冒充已提交。

## 按影响验证

保留本目录 `.npmrc` 和锁文件。新环境或锁变化时从仓库根运行 `npm --prefix frontend ci`，再按根规则构建和测试。

- 宿主边界看[面板](src/panel/FundsPanel.test.tsx)、[桥接](src/standalone/workspaceBridge.test.ts)和 [HTTP 适配](src/adapters/http.test.ts)。覆盖同案重绑、A → B → A、缺失动作和窄分栏。
- 共享导入看[画布入口](src/standalone/import-entry.test.tsx)和[工作流回归](../tests/test_import_workflow.py)。核对预览修订、提交回执和失败重试。组件测试、内存宿主与实际浏览器操作分别取证。
