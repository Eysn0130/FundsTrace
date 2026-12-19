# G6 工作台

继承[根规则](../AGENTS.md)。图、表和导出消费后端给出的精确值、范围、未知与计算口径。普通资金展示用“笔”，来源观察与审计用“条”。

## 入口与状态

- 改 `loadGraph`、`selectCase`、`activateCanvas`、刷新或脚本顺序时，对照[包装次序](../docs/graph-workspace-plan.md#现有入口与包装次序)与 [index.html](index.html)。保留 app → canvas-history → canvas-editor → table-workspace → workspace-session 的相对次序、同步或 Promise 返回、清表前捕获、旧写结算后再读，以及首次成功后按绑定单次重查。调用方明确接管查询时不抢查。
- workspace-shell 管外壳，workspace-camera 管镜头，table-workspace 管查询和表格，canvas-editor 管命令和上图状态，canvas-history 管绑定内历史。外壳调整保留相机、选择、七列流水表、完整金额和局部横滚。悬停或聚焦只提示，显式切换或拖过阈值松手可折叠，取消拖动要恢复原尺寸。
- 画布导入由 [unified-import.js](unified-import.js) 挂载[共享 React 入口](../frontend/src/standalone/import-entry.tsx)。改动共用流程时联读[前端规则](../frontend/AGENTS.md)并先构建。

## Code Review Rules

- 区分编辑草稿、已提交条件和当前结果。首次查询失败后重试沿用该次冻结条件，不读取后来编辑的草稿。仅同一有效绑定内替换查询失败时保留旧结果，刷新沿用旧结果条件。换案或换画布立即清除旧行和明细，新查询失败也不恢复，旧响应不得追加行。
- 历史只存 ID、几何与显示意图，不保存交易事实或照片。恢复应重读事实，不重放旧写入。上图状态撤销须按案件和画布原子比较预期集合，冲突或失败不得显示成功或覆盖并发修改。
- 裁剪只影响绘制，须考虑路径穿窗和标签边界。悬停不改层序，单点选择才调整账户前后。编辑后重算几何，保留节点和关系文字锚点、`fundsLabel`、来源、精确金额、手工路径比例和完整图。视觉导出注明视图与标签状态，不能据几何推导金融结论。

## 按影响验证

经根规则的 Python 入口选[外壳](../tests/test_workspace_shell.py)、[切换与恢复](../tests/test_workspace_session.py)、[查询](../tests/test_table_workspace.py)、[编辑](../tests/test_canvas_editor.py)、[历史](../tests/test_canvas_history.py)或[边详情](../tests/test_edge_workspace.py)。改加载链要联查源码抽取点。实际浏览器核对受影响流程，涉及渲染时联查[图元可见性](../docs/graph-viewport.md)和[标签与点击](../docs/graph-render.md)，模拟 DOM 与 G6 耗时不能替代浏览器证据。

更换 G6 4.8.19 须按[本地补丁](vendor/G6-PATCH.md)核版本、许可和完整哈希，跑 `.venv/bin/python scripts/patch_g6_validation.py --check`。`--graph-assets` 仅用于合成预览。
