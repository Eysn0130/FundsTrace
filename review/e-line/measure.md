# 影子模式量数说明（临时评审材料，开 PR 前移除）

影子模式提交只建派生表、算并类与折计候选，画布、统计、同笔、追踪都还不读。以下查询只出计数与量级，不出任何账号、户名、金额明细。

## 怎么触发

- 影子阶段不在导入事务里算：每次导入、撤回、升级重读、案件包恢复只把该案标成“未算”，提交后由后台线程在自己的事务里算（`account_identity.read_later`）。算失败只记诊断 `ledger_identity_failed`，该案保持未算，不影响导入。正式启用读取时才改回同一事务、失败整笔回滚。
- 已有案件：启动后后台线程跑 `account_identity.ensure_all()`，逐案一个事务。
- 要单独计时（同步执行，返回即算完）：
  ```python
  from app import account_identity, db
  db.x("delete from ledger_identity_state where case_id=?", [case_id])
  account_identity._read(case_id)
  ```
  请记：耗时、进程内存峰值、DuckDB 是否写了临时文件（溢写）。一次计算对案件自有记录做约 8 次视图扫描，没有案件自连接；重合键的记录按连通分量流式读入 Python，一次只留一个分量。

## 要的数字

```sql
-- 1 每一对重合键的落档分布（verdict='same' 即规则并；其余是原因码）
select verdict, count(*) pairs, sum(shared) records from ledger_identity_pairs where case_id=? group by verdict order by pairs desc;
-- 2 校准用：每对的计数明细。detail 只有计数：
--   numbered 唯一流水号且全同的行数；twins 全同但各带一个不同唯一流水号的行数；two_ways 同一笔两种写法（一侧缺时刻、秒、流水号或对手）的行数；shifted 两份导出把同一笔记在相差一天的日期上（其余全同）的行数；
--   rows/balances/counters/each_way/days/amounts 为最长闭合段内“到秒、非零”重合行的各项计数；
--   coarse 为该段内没写到秒的重合行数，placed 为其中位置被余额唯一确定、可按 placed_rows 档计数的行数；
--   near <字段>=n 为两侧各自独有、只差这一项的行对数（并集不闭合时看它）；differs <字段>=n 为同号同向却不同的行各字段不同次数。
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

## 请 P 线先量：读取生效后的查询耗时（做法一，最外层套一层）

启用读取的提交还没写（等上面的数字和顾问意见），但“最外层套一层”的读法不改代码就能量。先跑完上面的计算让并类表有内容，再各跑三遍取中位数，对比套与不套：

```sql
-- 不套：现状
select payer_account, payee_account, currency, count(*), sum(amount)
from effective_flows where case_id=? group by all;

-- 套一层：每端按并类表读
with read as (
  select r.* replace(coalesce(pl.ledger, r.payer_account) as payer_account,
                     coalesce(ql.ledger, r.payee_account) as payee_account,
                     coalesce(sl.ledger, r.self_account) as self_account)
  from effective_flows r
  left join ledger_identities pl on pl.case_id=r.case_id and pl.member=r.payer_account
  left join ledger_identities ql on ql.case_id=r.case_id and ql.member=r.payee_account
  left join ledger_identities sl on sl.case_id=r.case_id and sl.member=r.self_account)
select payer_account, payee_account, currency, count(*), sum(amount) from read where case_id=? group by all;
```

再各量一次按单个账本取流水（`where case_id=? and self_account=?`，取一个并类后的账本键），这是账本导航和追踪最常走的读法。做法二（并进现有的卡别名、遮蔽号、写法归一那条链）要改投影，等启用读取的提交里给。
