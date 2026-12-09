# F78：无开户行账户实体按账号归并与节点 ID 迁移（设计说明）

状态：设计稿，待 S2b 合入 main 后本分支合 main 再实现（裁定 2026-12-09）。判据复用 `app/account_keys.py`（F15），不复制。

## 问题
目录入口读出带类型端点（`resolved_endpoints`）。没有声明开户行时，`evidence_resolution._compute` 把账户实体的范围定为 `"unscoped:" + 来源`，同一账号在两份账本里成了两个实体，两侧同笔规则永远对不上（4 笔 300.00 而非 2 笔 150.00）。回归：`tests/test_mirror_directory_carrier.py`（6 例严格 xfail）。

## 口径
1. 无开户行实体按账号本身归并，节点 ID 就是账号（与普通表格的原始账号节点相同）。同号判据用 F15：去分隔后相同、分段不冲突、户名不冲突（`account_keys`）。
2. 同号而户名冲突：不合并，记“可能同一”（`account_spelling_matches`），一付一收相遇时进待判组打点。
3. 已声明开户行的实体 ID 这次不变；声明不同开户行的同号不合并；一边声明、一边未声明：户名不冲突读作同一（落到已声明的实体），冲突打点。
4. 混合载体（目录实体与单独上传的原始账号）落到同一节点、同一套两侧同笔候选。

## 版本拆分
- `ENTITY_ID_VERSION`：实体 ID 公式自成常量，参与哈希；以后升解析策略不改它，ID 不随之变动。已声明开户行的实体沿用现有公式与取值（即把现行 `POLICY` 字面值 `typed-account-evidence-v1` 固定为该常量的值），保证这次不变。
- `POLICY`（解析策略）升为 v2，只记在 `resolution_state`，用于触发启动重建与新分析修订；结果有变的案件换新分析修订。

## 迁移表
```
create table if not exists entity_node_migrations (
    case_id integer not null, run_id varchar not null, table_name varchar not null,
    old_id varchar not null, new_id varchar,            -- new_id 为空：迁不了
    outcome varchar not null,                            -- moved / kept / conflict / unmapped
    old_row_json varchar not null,                       -- 旧行摘要（照片只记文件名与裁剪参数，不存图像）
    created_at_utc timestamp not null,
    primary key (case_id, run_id, table_name, old_id))
```
旧实体 ID 可由旧公式重算（`[旧POLICY, "unscoped:"+来源, kind, number]`），映射在重建时得出：旧 ID → 新节点 ID（账号或已声明实体）。

## 改写顺序（一个事务，任一步失败整体回滚，迁移表一并回滚）
1. 计算映射（旧实体 → 新节点），写迁移表的计划行。
2. `main_accounts`（主键 case_id+account）
3. `account_ids`
4. `account_photos`（只改 account 键，不动照片文件）
5. `focus_nodes`
6. `canvases.snapshot`：改写 JSON 里以节点 ID 为键或值的部分——`positions`、`edgeLabelPos`、`edgeBendPos`、`edgeSnapshotLabels`、`autoRoutes` 中的 `source|target` 边键、`presentation` 里的节点引用、分组成员；未知字段原样保留。
7. 重建 `resolution_entities` / `resolved_endpoints`、`account_keys`、两侧与同侧同笔，换分析修订。
触发：启动时发现 `resolution_state.policy` 旧于当前；案件包导入后。两者调用同一函数。

## 冲突口径
- 一对一：直接改键，`outcome=moved`。
- 多对一：按 (来源时间早、行内容稳定标识小) 保留一条，`kept`；其余 `conflict`，不写入目标表，界面在该节点详情与案件首页提示“有 N 项设置因节点合并待更新”，可逐项查看旧值、选用或丢弃。主账号标记：任一为主即为主（不冲突）；证件号或照片不同即冲突。
- 画布快照：同一画布里两个旧节点并成一个，位置取保留者，其余记 `conflict`；边键合并后重复的边标注取保留者。
- 新节点已有同键行（例如普通表格那边已标过）：以已有行为准，旧行记 `conflict`。
- 映射不出（旧实体已无记录支持）：原行不动，`unmapped`，提示“节点已不在案件中”。

## 案件包
- 新层 `entity_nodes`（格式号按现有分层规则递增）：携带迁移表的未决项（conflict / unmapped），使导入方看得到同样的待更新提示。
- 旧包（无此层）导入：按导入后重建生成映射，走同一迁移；旧包必须仍能导入。只懂旧格式的客户端遇到新层按现有规则整包拒收（安全失败）。

## 回归清单
1. 6 例 xfail 去掉后全过（5 载体 × 2 顺序：2 笔 150.00 无点）；撤回再加回、案件包往返一致；金额为 Decimal 字符串、分币种。
2. 反例：声明不同开户行的同号不合并；一边声明一边未声明且户名冲突 → 打点；同号户名冲突（两个来源都未声明）→ 打点不合并。
3. 混合载体：目录 + 单独上传落同一节点、同一边。
4. 迁移：主账号、证件号、照片、重点节点、画布位置/折点/标注在旧库升级与旧包导入后都落到新节点；多对一冲突转待更新并可见；迁不了的显式列出；中途注入失败整体回滚、迁移表无残留。
5. 兼容对照：旧库升级前后、旧包恢复前后，笔数与合计只减少重复计、不增加；已声明开户行案件的实体 ID 与结果不变。
6. 实体 ID 版本独立：仅升解析策略不改变任何实体 ID。

## 预计改动文件
`app/evidence_resolution.py`（范围键、ID 公式常量、映射）、`app/db.py`（迁移表、投影）、新模块 `app/entity_node_migration.py`、`app/case_packages.py`（新层与导入迁移）、`app/main.py` / `app/services/main_accounts.py`（待更新提示接口）、`static/app.js`（提示）、`docs/folder-evidence-import.md`、`docs/money-contract.md`、测试若干（含 `tests/test_mirror_directory_carrier.py`）。
