# 影子模式量数说明（临时评审材料，开 PR 前移除）

影子模式提交只建派生表、算并类与折计候选，画布、统计、同笔、追踪都还不读。以下查询只出计数与量级，不出任何账号、户名、金额明细。

## 怎么触发

- 影子计算默认不开。要让每次导入、撤回、升级重读、案件包恢复之后和启动之后自动算，启动前设环境变量 `FUND_LEDGER_IDENTITY=shadow`。算在提交之后的后台线程里（全进程一个线程，按案件去重），失败只记诊断 `ledger_identity_failed`、该案保持未算，不影响导入。
- 要单独计时（同步执行，返回即算完，不受开关限制）：
  ```python
  from app import account_identity, db
  db.x("delete from ledger_identity_state where case_id=?", [case_id])
  account_identity._read(case_id)
  ```
  请记：总耗时（即占写锁时长，一次重算是一个写事务）、进程内存峰值、是否报内存超限。产品连接关掉了临时目录，不会溢写。一次计算读案件视图约 7 遍，没有案件自连接；重合键的记录按连通分量流式读入，重复腿按账本流式读入，程序里一次只留一个分量或一本账。
- 合成大案上的参考数（云端 4 核，166 万行、约 25 万行逐行重合、187 对）：整次 26 秒（找重合键对 4、逐对判定 13、重复腿 12），引擎预算 1 GiB 和 2 GiB 都跑通。上一个头在同一案上要 301 秒，其中重复腿一步 281 秒。

## 要的数字

```sql
-- 1 每一对重合键的落档分布（verdict='same' 即规则并；其余是原因码）
select verdict, count(*) pairs, sum(shared) records from ledger_identity_pairs where case_id=? group by verdict order by pairs desc;
-- 2 校准用：每对的计数明细。detail 只有计数：
--   numbered 唯一流水号且全同的行数；twins 全同但各带一个不同唯一流水号的行数；two_ways 同一笔两种写法（一侧缺时刻、秒、流水号或对手）的行数；shifted 两份导出把同一笔记在相差一天的日期上（其余全同）的行数；only=a/b 两侧各自独有（共同时段内、配对之后）的行数；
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
-- 5 小案档（档甲）：并上的对里有多少靠它；没并上、两侧都无独有行、重合 20 到 49 行的对各卡在哪一项，
--   其中 detail 里 two_ways 或 shifted 不为 0 的有多少（决定“配对之后无独有行”要不要也算完全一致）
select verdict, detail like '% bar=whole' by_whole, count(*) pairs, sum(shared) records,
       count(*) filter (where detail not like '% two_ways=0 shifted=0%') paired
from ledger_identity_pairs
where case_id=? and (verdict='same' or (detail like '% only=0/0%' and shared between 20 and 49))
group by all order by pairs desc;
-- 6 一卡多户按行归属：每张共用卡下只写了卡号的记录落在哪一类
select basis, count(*) records, count(distinct card) cards, count(distinct ledger) ledgers
from ledger_row_places where case_id=? group by basis order by records desc;
-- 每张共用卡有几个候选账号
select accounts, count(*) cards from (select card, count(*) accounts from card_account_bindings
    where case_id=? group by card having count(*)>1) group by accounts order by accounts;
-- 7 折计候选里被判成“同一张表里出现两次”的组：同表重复的两条是同一个本方号码还是两个
--   （请在 P 线量过的那个头上跑一次，看 148,959 条是哪一种；新头上“同表两个号码”的不再判两笔）
with held as (select l.leg, l.flow_id, f.self_account raw_k, fs.source_id, r.member_path
    from ledger_leg_folds l join flows f on f.case_id=l.case_id and f.id=l.flow_id
    join flow_sources fs on fs.case_id=l.case_id and fs.flow_id=l.flow_id
    join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
    where l.case_id=? and l.held='leg_repeats_in_source'),
per_table as (select leg, source_id, member_path, count(*) records, count(distinct raw_k) own_numbers
    from held group by all having count(*)>1)
select own_numbers>1 two_numbers, max(records) most_in_a_table, count(*) tables_of_legs, count(distinct leg) legs
from per_table group by all;
```

## 请核对

1. 唯一有卡号同行同现证据的那一对：`verdict` 是否为 `same`（顾问的硬性核对）。
2. 已知不是同一本账的键对（户名不同、互为收付对手、一卡多户等）在第 2 条里 `rows=` 的最大值，即“真实反例最大重合长度”。
3. 各 `copy_short_*`、`copy_serial_differs`（看 detail 里 differs 的字段分布，尤其 clock、counter）、`copy_twin_serials`、`copy_two_numberings`、`copy_union_open`、`copy_order_unsettled`、`counter_posts_twice`（取代 `serial_not_unique`）、`names_differ`、`members_transact`、`class_*` 各多少对。
5. 档甲启用前的硬性核对：已知不是同一本账的键对里，`verdict='same'` 且 `detail` 以 `bar=whole` 结尾的必须为 0 对；这些键对的 `shared` 最大值是否仍为 0。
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

## 现有别名里各种依据各占多少（给 D1 的“对方端换算成另一个号码”那一块，不需要新代码）

对每条记录的付款端、收款端，凡原件写的号与生效账号不同的，按生效账号是怎么得来的分类计数。D1 可在最外层加 `and c.id in (...)` 只看待决组里的记录。只出计数。

```sql
with ends as (
  select case_id,id,'payer' role,raw_payer_account raw,payer_account ledger,self_account from effective_flows where case_id=?
  union all select case_id,id,'payee',raw_payee_account,payee_account,self_account from effective_flows where case_id=?
), changed as (
  select e.*,coalesce(s.account,e.raw) spelled from ends e
  left join account_spellings s on s.case_id=e.case_id and s.raw=e.raw
  where coalesce(e.raw,'')<>'' and e.raw<>e.ledger
)
select case when c.ledger=c.self_account then 'own' else 'counter' end side,
  case
    when exists(select 1 from resolved_endpoints r where r.case_id=c.case_id and r.flow_id=c.id and r.role=c.role) then 'typed_entity'
    when exists(select 1 from account_partials p where p.case_id=c.case_id and p.flow_id=c.id and p.raw=c.raw) then 'masked'
    when c.spelled=c.ledger then 'spelling'
    when exists(select 1 from card_account_bindings b where b.case_id=c.case_id and b.card=c.spelled and b.account=c.ledger) then 'same_row'
    when exists(select 1 from mirror_card_aliases m join mirror_decisions d on d.case_id=m.case_id and d.decision_id=m.decision_id
                where m.case_id=c.case_id and m.card=c.spelled and m.account=c.ledger and d.actor<>'model') then 'user_same'
    when exists(select 1 from mirror_card_aliases m where m.case_id=c.case_id and m.card=c.spelled and m.account=c.ledger) then 'model_same'
    else 'other' end basis,
  count(*) ends,count(distinct c.id) records,count(distinct c.raw) numbers
from changed c group by all order by ends desc;
```

读法：`same_row` 是同行并写卡与账号（规则依据，可作前提）；`user_same`、`model_same` 是同笔答案带出的卡号归属（不进可作前提的归并）；同一个卡号既有同行并现又有答案的，这里计入 `same_row`。`other` 若不为 0 请报数量，我查是哪条链。

## 由用户同笔答案带出的别名，有多少能由原件证据独立证明（顾问 12-16 要的一项）

```sql
select d.actor,count(*) aliases,
  count(*) filter (where exists(select 1 from card_account_bindings b
      where b.case_id=m.case_id and b.card=m.card and b.account=m.account)) also_same_row
from mirror_card_aliases m join mirror_decisions d on d.case_id=m.case_id and d.decision_id=m.decision_id
where m.case_id=? group by d.actor;
```

`also_same_row` 是同行并现也能独立证明的。能否由“两份导出”独立证明，现在量不出来：别名生效后，卡号键下的记录已经读在账号键下，并类比的时候看不到它们是两个键。等“可作前提的归并”那一列（只收原件证据、不收答案带出的别名）落地后，并类改读它，这一项才有数。

## 请 F 线代量：统一判定整案查询耗时（顾问 12-16 的必须项）

分支 `claude/e-line-ledger-proof-2`（32e91743），纯读，不需要开关。在真件大案的验收副本上：

```python
import time
from app import db, ledger_proof
case_id = ...  # 大案
begun = time.monotonic()
print(db.q_raw(f"""select count(*) n, count(distinct payer_premise_ledger) a, count(distinct payee_premise_ledger) b,
        count(*) filter (where payee_alias is not null) aliased, count(*) filter (where payee_open is not null) pending
    from ({ledger_proof.flow_ledgers(case_id)})"""), round(time.monotonic() - begun, 1))
ids = [row["id"] for row in db.q_raw("select id from flows where case_id=? order by id limit 200000", [case_id])]
begun = time.monotonic(); ledger_proof.readings(case_id, ids); print(round(time.monotonic() - begun, 1))
```

只回：两个耗时、内存预算、是否报内存不足，以及第一条的五个计数。合成大案参考：0.4 秒、4.4 秒，2 GiB 预算。

## 12-16 晚：量数的代码头改为 `claude/e-line-enable`

从这一条起，真件量数请用分支 `claude/e-line-enable`（头 577d7bd4，基于 #314 的 17db2535）。它就是 0.2.1 要进 main 的那一份：不含小案档（`bar=whole`）、不含一卡多户按行归属、不含 `review/`。触发办法、`_read(case_id)` 和上面第 1 至 4、7 条 SQL 不变；第 5、6 条在这个头上不适用。

这个头相对 8737a80e 的变化：

- 找重合键对改成两条语句，每条只算一遍视图；身份读取改读 `ledger_key_flows`（与 `effective_flows` 同样的三个号码读法，不连卡号展示和实体表）。合成大案（按真件规模补了 133 万行类型化端点、98 万行账卡同行）上，整次重算的最低可用引擎预算从“1 GiB 失败、1.5 GiB 通过”降到“0.5 GiB 失败、0.6 GiB 通过”，耗时 31 至 34 秒。请 P 线同口径复测（含禁止借内存 2 GiB、1 GiB 两档）。
- 折计判据按顾问 12-16 意见：
  - 两个本方号码经两份导出比对并成一本账、且这一组在每张表每个号码下只出现一次：直接按一笔计，不再过余额承接检查。
  - 同一张表同一个号码下出现两次：按一笔计时两头都接得上（前一时刻或同刻有记录留下它的起点余额，且后一时刻或同刻有记录从它的落点出发）就是同一笔印了两遍，折；否则扣住 `leg_repeats_in_source`。
  - 同一个号码、不同表、只是对手写法不同：仍过承接检查，接不上扣住 `leg_no_prior_balance`。
  - 扣住的组都是“可能重复”，启用读取时在节点上打点说明。

```sql
-- 8 新头上的折计落档；held 为空即按一笔计
select held, count(*) records, count(distinct leg) legs from ledger_leg_folds where case_id=? group by held;
-- 9 “同表同号出现两次”的组（旧头 23 组）在新头上各落哪一类
with stated as (select l.leg, l.held, f.self_account raw_k, fs.source_id, r.member_path, count(*) n
    from ledger_leg_folds l join flows f on f.case_id=l.case_id and f.id=l.flow_id
    join flow_sources fs on fs.case_id=l.case_id and fs.flow_id=l.flow_id
    join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
    where l.case_id=? group by all)
select held, count(distinct leg) legs from stated where n>1 group by held;
```

```sql
-- 10 请在旧头 8737a80e 算出的库上跑（顾问要查明那 6 笔为什么接不上）：被扣住 leg_no_prior_balance 的腿各是什么形态。只回计数。
--   date_only 时刻只写到日；others_at_instant 同一时刻还有别的腿；first 账本里没有更早的记录；
--   start_same_day 同一天有记录留下它的起点余额；start_earlier 更早有记录留下它的起点余额；
--   unread_same_day 同一天有余额或方向读不出的记录
with own as materialized (select coalesce(i.ledger, e.self_account) k, e.id, e.trade_time t, e.balance b, e.amount a, e.currency c,
        case when e.payee_account=e.self_account and e.payer_account<>e.self_account then 1
             when e.payer_account=e.self_account and e.payee_account<>e.self_account then -1 end d
    from effective_flows e left join ledger_identities i on i.case_id=e.case_id and i.member=e.self_account
    where e.case_id=?),
held as (select distinct o.k, o.c, o.t, o.b, o.a, o.d from ledger_leg_folds l join own o on o.id=l.leg
    where l.case_id=? and l.held='leg_no_prior_balance'),
seen as (select h.k, h.c, h.t, h.b, h.a, h.d,
        count(*) filter (where o.t=h.t and (o.a, o.b, o.d) is distinct from (h.a, h.b, h.d)) others_at_instant,
        count(*) filter (where o.t<h.t) earlier,
        count(*) filter (where o.b=h.b-h.d*h.a and cast(o.t as date)=cast(h.t as date)) start_same_day,
        count(*) filter (where o.b=h.b-h.d*h.a and o.t<h.t) start_earlier,
        count(*) filter (where cast(o.t as date)=cast(h.t as date) and (o.b is null or o.d is null)) unread_same_day
    from held h join own o on o.k=h.k and o.c=h.c group by all)
select t=date_trunc('day', t) date_only, others_at_instant>0 others_at_instant, earlier=0 first,
       start_same_day>0 start_same_day, start_earlier>0 start_earlier, unread_same_day>0 unread_same_day, count(*) legs
from seen group by all order by legs desc;
```

## 11 “同行并现的那一对必须落在同一本账”怎么核（2ac64f01）

同一行同时写了本方账号和本方卡号的，在并类之前就已经是同一个键：`card_account_bindings`（表内同行并现）进 `card_account_aliases`，`ledger_key_flows` 把写成卡号的本方读成那个账号；带类型化端点的来源由实体号承担同一件事。所以这样的一对不会出现在 `ledger_identity_pairs` 里（那张表只列并类之前键不同、且至少有一条腿逐项全同的键对）。一张卡同行并现过两个账号的不归任何一个（一卡多户，按行归属推后），单列。

门槛按结果核，不问经哪条路并上：凡同行并现过的（卡号，账号），卡号单独作本方写出的记录和账号写出的记录最后必须落在同一本账。只回计数，`apart` 必须为 0。

```sql
with beside as (
    select c.own_card card, c.own_account account,
           count(distinct c.own_account) over (partition by c.own_card) accounts
    from flow_source_cards c
    where c.case_id=? and coalesce(c.own_card,'')<>'' and coalesce(c.own_account,'')<>'' and c.own_card<>c.own_account
    group by all),
landed as (
    select raw, count(distinct k) keys, min(k) k from (
        select distinct f.raw_self_account raw, coalesce(i.ledger, f.self_account) k
        from ledger_key_flows f left join ledger_identities i on i.case_id=f.case_id and i.member=f.self_account
        where f.case_id=?)
    group by raw)
select count(*) pairs,
       count(*) filter (where b.accounts>1) card_of_two_accounts,
       count(*) filter (where b.accounts=1 and c.raw is null) card_never_written_alone,
       count(*) filter (where b.accounts=1 and c.keys=1 and a.keys=1 and c.k=a.k) one_ledger,
       count(*) filter (where b.accounts=1 and c.raw is not null and (a.raw is null or c.keys>1 or a.keys>1 or c.k<>a.k)) apart
from beside b left join landed c on c.raw=b.card left join landed a on a.raw=b.account;
```

F 线原先按“八成以上明细重合”找出的那一对不在配对表里，请用上面 `landed` 的读法回两个数：这两个号码各落在几个键上、是不是同一个键。若不是同一个键，再回这对号码的记录在 流水号、时刻、金额、币种、余额、方向、对手原样写法 这七项里各有多少行只差这一项（判“逐项全同”要七项都同，对手写法两份不同就一行也对不上，这是已知的没覆盖情形，需要知道规模）。

## 12 大案 49 对“同一”的旁证（供顾问裁，全部不用判据本身用到的量，只回计数）

判据用的是：两份都覆盖的日期内逐项全同的腿、并集余额链整段闭合、户名与互转否决。下面四项都不在其中。

1. 号码形态成对：49 对里“一个是卡号形态（16–19 位且过 Luhn）、另一个不是”的对数，两个都是卡号形态的对数，两个都不是的对数。同一本账的两份导出应以前一种为主；两个互不相干的账号碰巧同形态的不会偏向前一种。
2. 对手账本的交叉点名：对手本身在案（有自己的导出）时，取并出账本里只有一侧号码写出的记录（另一侧导出没覆盖到的日期，判据没看过这些行），看对手账本记同一笔时点的是哪个号码。每对回三个数的合计：对手点的是写出这条记录的那个号码、点的是另一个号码（交叉）、两个都没点。交叉数大于零是独立证据；对手在同一时刻对两个号码各记一笔的对数应为 0。
3. 原件里判据没读的本方属性列（开户行、证件号码、客户号、币种账户类型等，在原始列里）：两侧都写出且相同的对数、都写出而不同的对数、至少一侧没写的对数。
4. 来源：两个号码的记录在同一张表里的对数、同一个文件不同表的对数、不同文件的对数；不同文件时文件名里各自带本方号码的对数。

另报一个基线：19 案加大案里，已知不是同一本账的键对在这四项上的同样计数（至少第 1、3 项），用来对照。

## 13 启用读取（27c12cfd 起）真件耗时分步与多出的 4 对

耗时分步：`probes/measure_enabled_read.py`，在大案数据目录的副本上跑 `FUND_DATA_DIR=<副本> python probes/measure_enabled_read.py <代码根> 4`（再跑一次把 4 换成 2）。逐步打印 认定三步（_coinciding、_joined、_leg_folds）、refresh 合计，以及认定之后的整案重建（account_keys.refresh、_rebuild_events、same_side_pairs.rebuild、mirror_pairs.rebuild、_take_up 合计）各自的秒数、引擎占用和进程峰值。合成大案（166 万行）上：认定 32.8 秒，重建 29.3 秒（事件 10.7、同侧 3.8、镜像 14.0），进程峰值 3.6 GB；真件 340 秒必在某一步上，请回这几行。

多出的 4 对：

```sql
select left_key,right_key,shared,detail from ledger_identity_pairs
where case_id=? and verdict='same' and detail like '% bar=issued' order by shared;
```

`bar=issued` 是新判据判的，其余是高门槛判的。请回：bar=issued 的对数；它们与 F 线“支出唯一相同签发流水号 ≥3”那 20 对的差集，以及差集每对的 detail 和下面三个数：共同时段两侧行数、两侧其余原格（摘要、对方户名、网点、凭证号）不同的行数、余额列不动的行数。新判据比的是时刻、方向、金额、余额、币种、对方、流水号七项，不比摘要等原格，也不要求全文件相同（只比两边都覆盖的日期），所以可能比“全行完全相同副本”名单宽。
