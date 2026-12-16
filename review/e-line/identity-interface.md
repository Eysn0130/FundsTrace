# “是否已证同一本账”统一判定：接口约定（E 线，2026-12-16，待 D1、C 线对接口）

临时评审材料，开 PR 前移除。第一版是纯读的小 PR，只包住 main 上已成立的依据，不依赖并类表；并类（两份导出、交错承接）启用读取后，同一个函数多出新的依据代码，调用方不改。

## 模块与函数

新模块 `app/ledger_proof.py`（不放进 `account_identity.py`，免得与在途的 #303 抢同一个文件；并类启用时由 `account_identity` 向它登记新依据）。

```python
class Basis(NamedTuple):
    code: str      # 依据代码，见下表
    source: str    # 'rule' | 'user' | 'model'
    where: tuple   # 原件位置：((source_id, record_no), ...) 至多 3 处见证行；用户或模型认定为 (('decision', decision_id),)
    count: int     # 见证行总数（where 只带前几处）

class Reading(NamedTuple):          # 一条记录的一个端点怎么读
    flow_id: int
    role: str                       # 'self' | 'payer' | 'payee'
    written: str                    # 原件这一格写的号（逐字）
    ledger: str                     # 读成的那本账的键；与 effective_flows 该端的账号一致
    steps: tuple[Basis, ...]        # 从 written 到 ledger 的每一步；逐字即空
    open: str | None                # 这一端归哪本账还没定的原因码；定了为 None

class Verdict(NamedTuple):
    state: str                      # 'same' | 'different' | 'unknown'
    code: str                       # same：最弱一步的依据代码；different／unknown：原因码
    premise: bool                   # 可否作同笔规则的前提：全部步骤来自规则或用户才为真，含模型认定即假
    steps: tuple[Basis, ...]        # 两端合起来的全部步骤（含原件位置）

def readings(case_id, flow_ids) -> dict[tuple[int, str], Reading]
    """批量：这些记录的三个端点各怎么读。按记录号分页读库，不逐对查。"""

def compare(one: Reading, other: Reading) -> Verdict
    """纯函数、不读库：两个端点是否已证为同一本账。"""

def revision(case_id) -> str
    """结论所绑定的分析修订，即 analysis_snapshot.revision(case_id)。"""
```

用法：调用方把一批待核组涉及的记录号一次交给 `readings`，再对每一对端点调 `compare`。本方侧、对方侧都按“记录＋端点”问，所以一卡多户时回答的是“这一行归哪本账”：这一行自己并写了账号，就归那个账号；只写了卡而该卡并现过两个以上账号，这一端 `open='card_serves_ledgers'`。

## 三态

| state | 含义 | 调用方该怎么办 |
| --- | --- | --- |
| `same` | 两端读成同一个键，且每一步都有原件依据或认定 | `premise` 为真才可当同笔规则前提；为假（含模型认定）只可作 2+1 题面事实，不级联 |
| `different` | 有原件依据或用户认定证明是两本账 | 不得并、不得当同一主体 |
| `unknown` | 没有证成同一，也没有证成不同 | 按未证处理（不折、走 2+1） |

## 依据代码（state='same' 时 steps 里出现）

| code | source | 含义 | 第一版 | 可作前提 |
| --- | --- | --- | --- | --- |
| `written` | rule | 两端原件逐字相同（steps 为空时的代码） | 有 | 是 |
| `spelling` | rule | 同一号码的不同写法，按字母数字比较键归一（account_spellings，F15） | 有 | 是 |
| `same_row` | rule | 同一行并写了卡号和账号，且该卡在本案只并现这一个账号（card_account_bindings） | 有 | 是 |
| `user_same` | user | 用户在追踪核对弹层答“是同一笔”所带出的卡号归属（mirror_card_aliases，认定人是用户） | 有 | 是 |
| `model_same` | model | 同上，但认定人是模型 | 有 | 否 |
| `typed_entity` | rule | 类型化来源实体（resolved_endpoints，typed-account-evidence-v1） | 有（如实报出） | 待顾问定，第一版报否 |
| `masked` | rule | 遮蔽号或科学计数号按本行其他证据读成完整号（account_partials） | 有（如实报出） | 待顾问定，第一版报否 |
| `two_exports` | rule | 两份导出逐行重合且并集接成一本账（copies） | 并类启用读取后 | 是 |
| `bridged` | rule | 同一表区内余额链交错承接（bridges） | 并类启用读取后 | 是 |
| `counter_ledger` | rule | 对手账本单笔核证（档乙，走 D1 路径 A） | D1 第 2 步后 | 是 |
| `header_stated` | rule | 同一份原件表头上方同时写明账号和卡号 | 待实现 | 是 |

## 原因码（state='unknown' 或 'different'，以及 Reading.open）

| code | state | 含义 |
| --- | --- | --- |
| `no_evidence` | unknown | 两个号不同，本案没有任何一条依据把它们连起来 |
| `card_serves_ledgers` | unknown | 一端只写了卡号，而该卡并现过两个以上账号（一卡多户），这一行归哪本还没定 |
| `placeholder` | unknown | 一端没写号、写的是占位或不可用的号（counterparty.given 为假） |
| `not_recorded` | unknown | 记录不在案（已撤回、被冲销排除），或不在这次 `readings` 的结果里 |
| `user_different` | different | 用户答“不是同一账户”（裁决随包后才有） |
| `names_differ`、`members_transact`、`counter_posts_twice` | different | 并类的三条否决：户名不同、互为收付对手、对手账本对两个号各记了一笔（并类启用读取后才有） |
| `copy_*`、`class_*` | unknown | 并类比过但规则没并上的原因（并类启用读取后才有） |

第一版里 `different` 不会出现：main 上现有的依据只能证同一，证不了不同。

## 与修订、失效的关系

- `readings` 读的是当前已提交的派生状态，和 `effective_flows` 同源；测试里逐端点断言 `Reading.ledger` 等于 `effective_flows` 的对应账号。
- 写法归一、卡号归属、用户认定都随 `event_resolution.rebuild` 在同一事务里重算，同笔（mirror_pairs）排在它们之后重建，所以依据撤回（撤回来源、用户改答）时依赖它的同笔证明在同一事务里重判。
- 并类启用读取后改回同一事务里算，顺序仍在同笔之前；拆回一个并类时分析修订换代，调用方存下的 `revision` 对不上即失效。
- 调用方若把结论写进证明记录，请同时存 `revision(case_id)` 和 `Verdict.steps`。

## 请 D1、C 线回的两点

1. D1 的核证函数是按“组内全部记录号”一次问，还是逐对问：前者直接用 `readings`，后者我再加一个 `pairs(case_id, [(flow, role, flow, role)])` 包一层。
2. `typed_entity`、`masked` 两种在大案 91 组里各占多少：占比高的话请顾问定它们能否作前提。
