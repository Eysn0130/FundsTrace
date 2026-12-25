# 后端与资金核证

继承[根规则](../AGENTS.md)。从[领域入口](../CONTRIBUTING.md#来源基础与三类领域判断)定位既有用例。HTTP 层负责案件校验与适配，services 编排业务，db 与 paths 管事务和运行位置。主账号候选、自动识别与人工标记归 `services/main_accounts.py`。保留路由的事务和供 sample-data 复用的 legacy `CaseIdIn`。

## 证据与写回

- 解析保留源行、字段角色和版本。纯解析器不写库，`importer.commit_rows` 是导入事务内的写入适配。提交时先重建身份再重建事件。撤回、冲突和案件包恢复沿重建链更新派生状态并使旧修订失效，保留仍有独立依据的事实。
- 回滚覆盖批次、来源、辅助证据、回执及文件补偿。旧 parser、profile 和案件包按冻结版本解释，包内来源不能冒充留存原件。核对实际选择和重放分支，不推定旧客户端能读新格式或任意断电都可恢复。
- 选择、修订检查和投影共用既有锁或完整的私有读快照。`funds_projection` 只接收可信应用查询，保留原始列，不占用事实和观察的保留列。派生更新走现有重建链，不在查询中重建整案。
- 同一本账的认定归 `account_identity`。写入事务只把案件标为待算，提交后另起事务整案计算，算成才保存结果、重建派生并更新修订。待算或算不成时读者按未认定读，已提交的写入不因它失败。见[同一本账](../docs/folder-evidence-import.md)第 9c 条。

## Code Review Rules

- 显示归一不能合并账务实体。卡、账号、子账关系有类型、来源与作用域，可撤回。名称、余额、邻近交易或通用编号不能单独证明身份或事件。两侧账本经规则、核证通过的 2+1 或用户有效认定为同笔后才折计。镜像折计不确认经济事件或外部结算。调用方不得再去重或用事件余额替代账簿余额。
- 防止把筛选结果当完整账簿。按修订核对来源顺序、期初、余额类型、可用性、透支、竞争分录及冲正。导入顺序、代表 ID、用户勾选不能补证。缺证保留未知、受限或不一致。非空可行集上下界相同才是模型内确定值，空集为冲突。范围与 FIFO 分列，多跳用联合容量，不能相加独立上界或中途流水。
- 知识库按案和通用库分别授权。换案、删案重建或票据过期后，页面和后台查证的旧访问必须失效。对话查证按提问案件的实例、库版本和原件核对，不随页面换案失效，库版本变化或删案重建后必须失效。后台查证只读本案已发布版本。库不可读不能当作检索无结果：须告知复审并在回执留痕，此时只有经原件核证的结论可以成立，判不出的应报告查证未完成并重问，重问有次数上限，到限留给用户。

## 按影响验证

从根目录用 `.venv/bin/python scripts/test.py` 运行受影响的公共行为用例。

| 改动 | 应验行为与用例 |
| --- | --- |
| [来源、身份与事件](../docs/folder-evidence-import.md#数据层次) | 撤回后独立证据仍有效，跨案不命中。见 [身份](../tests/test_evidence_lifetime.py)、[事件](../tests/test_event_resolution.py)、[资金投影](../tests/test_funds_projection_window.py)。 |
| 两侧同笔 | 核对[用户认定](../tests/test_mirror_free_text_orders.py)、[拆分与撤销](../tests/test_mirror_recheck_fixes.py)前后的计数、金额和两条来源。 |
| 本金、并发读取 | 竞争出账不能被筛选隐藏，读操作不得混用两次提交。见 [本金](../tests/test_principal_evidence_guards.py)、[快照](../tests/test_graph_read_snapshot.py)。 |
| 导入、重开与撤回 | 从原入口验证入账、回执和失败后的旧状态。见 [中断恢复](../tests/test_import_auto_resume.py)、[晚到建议](../tests/test_import_column_apply.py)、[案件包](../tests/test_cases.py)。 |
| 知识库 | 分别验证[跨案与撤销](../tests/test_knowledge_service.py)、[查证范围](../tests/test_knowledge_lookup.py)。入口开放条件联查[桌面规则](../desktop/AGENTS.md)。 |
