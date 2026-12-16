# 影子模式量数说明（临时评审材料，开 PR 前移除）

影子模式提交只建派生表、算并类与折计候选，画布、统计、同笔、追踪都还不读。以下查询只出计数与量级，不出任何账号、户名、金额明细。

## 怎么触发

- 已有案件：启动后后台线程自动跑 `account_identity.ensure_all()`（每案一个事务，失败记诊断 `ledger_identity_failed`，该案保持未算状态，下次启动再试）。
- 要单独计时：
  ```python
  from app import account_identity, db
  with db.memory_headroom("ledger_identity"), db.import_transaction(single_thread=True):
      account_identity.refresh(case_id)
  ```
  请记：耗时、进程内存峰值、DuckDB 是否写了临时文件（溢写）。`refresh` 对案件自有记录做约 8 次视图扫描，没有案件自连接；重合键的记录按连通分量流式读入 Python，一次只留一个分量。
- 之后每次导入、撤回、升级重读都在同一事务里重算（`event_resolution.rebuild` 开头）。请另量一次大案上“再导入一份小文件”的增量耗时。

## 要的数字

```sql
-- 1 每一对重合键的落档分布（verdict='same' 即规则并；其余是原因码）
select verdict, count(*) pairs, sum(shared) records from ledger_identity_pairs where case_id=? group by verdict order by pairs desc;
-- 2 校准用：每对的计数明细（detail 只有计数：numbered 唯一同号全同行数、twins 全同不同号行数、
--   rows/balances/counters/each_way/days/amounts 为最长闭合段内到秒非零重合行的各项计数；differs 为同号不全同时各字段不同的行数）
select verdict, shared, detail from ledger_identity_pairs where case_id=?;
-- 3 并类规模
select count(*) members, count(distinct ledger) ledgers from ledger_identities where case_id=?;
-- 4 折计候选：held 为空的是会按一笔计的；多计笔数 = records - legs；金额只报量级
select l.held, count(*) records, count(distinct l.leg) legs,
       sum(case when l.flow_id<>l.leg then f.amount end) excess_amount
from ledger_leg_folds l join flows f on f.case_id=l.case_id and f.id=l.flow_id
where l.case_id=? group by l.held;
```

## 请核对

1. 唯一有卡号同行同现证据的那一对：`verdict` 是否为 `same`（顾问的硬性核对）。
2. 已知不是同一本账的键对（户名不同、互为收付对手、一卡多户等）在第 2 条里 `rows=` 的最大值，即“真实反例最大重合长度”。
3. 各 `copy_short_*`、`copy_serial_differs`（看 detail 里 differs 的字段分布，尤其 clock、counter）、`copy_twin_serials`、`copy_two_numberings`、`copy_union_open`、`copy_order_unsettled`、`serial_not_unique`、`names_differ`、`members_transact`、`class_*` 各多少对。
4. 第 4 条里 `leg_repeats_in_source`、`leg_no_prior_balance` 各多少组；大案第 3 组那 1,027 组落在哪一类。
