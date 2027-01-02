"""Assess one proposed column use against its whole region (`IMPORT-COLUMN-ASSESSED`).

A model only names a column's use. The program then reads the entire region
back, asks whether every written cell can carry that use, lists every other
physical column as a competitor and removes each with a fact it recomputes.
Money, balance and direction columns must also close every balance step that
can be computed, at least one, without the rule's minimum of steps. A direction
needs ten that move the balance, both ways (`_tells_direction`), an amount more
(`_moves`, `_its_own`): other columns state every step as well.

Unlike the balance-chain rule this proves nothing beyond doubt, so a supported
result is only a candidate: nothing is adopted without a calibration entry of
exactly its unit (`calibration`). No cell value, heading text or model reply
leaves this module, only codes, positions, counts and digests.
"""
from collections import Counter
from collections.abc import Mapping, Sequence
import datetime as dt
from decimal import Decimal
from hashlib import sha256
from itertools import permutations
import json
import re
from typing import NamedTuple
import unicodedata

from ... import balance_chain, import_balance_proof, reversal_spelling, table_financial, table_import
from . import calibration, claims, import_columns, registry


CLAIM = "IMPORT-COLUMN-ASSESSED"
VERSION = "import-assessed-v10"
KIND = "assessed_column"
# How a supported use may enter: "assessed" under the unit two agreeing models were measured in, "rule" on a path
# the check may take by itself (`import_verified`, `calibration.RULE_PATHS`).
ASSESSED, RULED = "assessed", "rule"
RULE_VERSION = f"{VERSION}:import-verified-v1"
WHOLE, CHAIN = "whole_column", "chain_closed"
# The amount states every balance step and agrees with the direction, but only the times tell the order of the rows.
MOVES = "balance_moves"
_MOVE_STEPS, _MOVE_SIZES = 12, 3
# Times nothing else in their rows bears out, under a heading that itself names the posting (发生日, 交易时间). Under any
# other heading they are refused: the day of a clearing, an approval or a file reads the same as that of the posting,
# and a table may state no time of its postings at all.
ONLY_DATE = "only_date"
# A heading outside those (TRNSFR_TS, 钱款进出那天) says something the program cannot read: an answer about it may enter
# by this path alone, never a rule.
ANSWERED = "heading_answered"
# The same where the postings' own numbers carry the day of the column: a bank that builds them from the day of a run
# writes that day in both, so the numbers prove nothing and these columns are measured apart.
ANSWERED_IN_NUMBERS = "heading_answered_day_in_numbers"
# The fewest closing balance steps that bear a direction column out: a flag of another meaning fits five of them by
# chance in one table of 32.
_DIRECTION_STEPS = 10
# Open columns of sums among which a balance, an income and an expense are looked for to order the rows.
_OPEN_SUMS = 10
# Rows of a long table on which a choice of them is tried before the whole of it is read.
_FIRST_ROWS = 200
UNREADABLE = "assessed_region_unreadable"
SHAPE = "assessed_shape_refused"
RIVAL = "assessed_rival_open"
CHAIN_MISSING = "assessed_chain_missing"
CHAIN_BROKEN = "assessed_chain_broken"
NOT_ITS_OWN = "assessed_sum_not_its_own"
OTHER_DAY = "assessed_rows_state_another_day"
DAY_UNWITNESSED = "assessed_day_unwitnessed"
TIME_AGAINST_ORDER = "assessed_time_against_order"
FACTS_CHANGED = "assessed_facts_changed"
registry.register_reasons({UNREADABLE}, kind="unfinished")
registry.register_reasons({SHAPE, RIVAL, CHAIN_MISSING, CHAIN_BROKEN, NOT_ITS_OWN, OTHER_DAY, DAY_UNWITNESSED,
                           TIME_AGAINST_ORDER, FACTS_CHANGED},
                          kind="improvable")
_FACTS = ("column_fits", "chain_closes", "rival_none", "rival_decided", "rival_identity", "rival_empty",
          "rival_other_use", "rival_misfit", "rival_chain_broken", "rival_steps_missed",
          "days_in_numbers", "balance_moves")
claims.register_kinds(_FACTS)

_MONEY = frozenset({"amount", "income_amt", "expense_amt", "balance"})
# Uses the balance equation reads. The others change no amount and no direction.
CHAINED = _MONEY | {"direction"}
_TEXT = frozenset({"summary", "channel"})
# Uses that can make a row readable the preview still held; no other use may add a row.
OPENING = CHAINED | {"trade_time", "currency"}
# Identity uses stay with the rules (import_queue.RULE_ONLY_FIELDS).
# Nor is a serial number told by its column: account numbers, codes and times differ from row to row as well.
FIELDS = CHAINED | _TEXT | {"trade_time", "time_part", "currency"}
_POSTED = ("amount", "income_amt", "expense_amt")
_ORIGINAL = re.compile(r"原币|外币")
# Headings that state a subject other than this posting's text. Anything not
# listed here or recognised as another standard use stays a competitor.
_OTHER_SUBJECT = re.compile(
    r"(?:交易|开户|受理|经办|营业|所属|对方|对手|本方|业务|记账|发起|操作)*"
    r"(?:机构|网点|支行|分行|银行|开户行|行名|行号|联行号|柜员|柜员号|终端|终端号|地区|地区号|地址|国家|城市|省份|"
    r"IP|IP地址|MAC|MAC地址|设备号)(?:名称|代码|编号|号|编码)?", re.IGNORECASE)


# A day of the row's own handling by somebody's system, beside those `table_import._OTHER_ITEM` lists.
_OTHER_EVENT = re.compile(
    r"提交|递交|轧[账帐]|导入|导出|入库|落库|采集|上传|下载|同步|抓取|转换|推送|接收|受理|复核|核准|稽核|交收|交割|清算|结算|对[账帐]|录入|制单|生成|回单|签收"
    r"|上次|上笔|上一|上个|上日|前次|前笔|前一|下次|下笔|下一|下个|(?<![本此每])次日|原交易|原业务|原日|对方|对手|退款|退汇|" + reversal_spelling.pattern("撤销|冲正|冲销|抹账|红冲") + r"|扫描|核销|挂失"
    r"|处理|归档|确认|登记|授权|放款|[结计付]息|承兑|出票|生效|失效|通知|送达|调取|调证|跑批|批量|兑付|冻结|解冻|起始|截止|预约|计划"
    r"|submit|import|export|upload|download|clear|clr_|settl|stl_|review|audit|approv|accept|acpt|val(?:ue)?_?d(?:a?t|ay)|val_|matur|due_?d"
    r"|effect|expir|recei?v|rcv|process|proc_|etl|load|sync|sys_?(?:time|date|dt)|archiv|confirm|notif|regist|batch|creat|updat|modif"
    r"|prev|pre_|pretran|prior|next|orig|refund|revers|cancel|scan", re.I)
# The same words where a heading spells them in full (FUHE_SHIJIAN), at the start of a word of it.
_OTHER_EVENT_SPELLED = re.compile(
    r"(?<![a-z])(?:tijiao|daoru|daochu|ruku(?!an)|luoku|caiji|shangchuan|xiazai|tongbu|zhuaqu|tuisong|jieshou|shouli|fuhe|hezhun|jihe|jiaoshou"
    r"|jiaoge|qingsuan|jiesuan|duizhang|luru|zhidan|shengcheng|huidan|qianshou|shangci|shangbi|xiaci|xiabi|tuikuan|tuihui|chexiao|chongzheng"
    r"|saomiao|hexiao|guashi|chuli|guidang|queren|dengji|shouquan|fangkuan|jiexi|fuxi|jixi|chengdui|chupiao|shengxiao|shixiao|tongzhi|songda"
    r"|paopi|piliang|duifu|dongjie|jiedong|qishi|jiezhi|yuyue|jihua|kaihu|xiaohu|daoqi(?!an)|qixi|youxiao|chaxun|dayin|shenqing|shenpi|shenhe"
    r"|xiadan|chuangjian|gengxin|xiugai|kaishi|jieshu|fankui|yuanjiaoyi|yuanyewu|qianbi|denglu|duifang|duishou|qianyue|zhuanhuan|diaoqu)", re.I)
# The English ones, whole: a heading may leave their vowels out (STLMNT, CNFRMTN).
_OTHER_EVENT_WORDS = ("submit", "submitted", "import", "export", "upload", "download", "clear", "clearing", "settle", "settled", "settlement",
                      "review", "reviewed", "audit", "audited", "approve", "approved", "approval", "accept", "accepted", "acceptance", "maturity",
                      "effective", "expire", "expiry", "expired", "receive", "received", "process", "processed", "archive", "archived",
                      "confirm", "confirmed", "confirmation", "notify", "notified", "register", "registered", "batch", "create", "created", "update",
                      "updated", "modify", "modified", "previous", "original", "refund", "refunded", "reverse", "reversed", "reversal", "cancel",
                      "cancelled", "print", "printed", "query", "opened", "login")
# A heading made of nothing but the posting itself and a word for its day or clock.
_NAMES_POSTING = re.compile(
    r"(?:本笔|该笔|每笔|实际|流水|业务|[账帐]务|款项|资金|银行)*(?:交易|发生|动[账帐]|走[账帐]|[划转汇]款|划付|转[账帐]|收付款?|收支|进出[账帐])+"
    r"(?:的)?(?:日期时间|日期|日|时间点|时间|时点|时刻|时)|(?:tran|trans|txn|trx|transaction|trade)(?:date|time|datetime|ts|dt|when|day|timestamp)",
    re.I)
# A heading made of nothing but words for a day, a clock or a place in the table (时间栏, 日期一, DT, RQ) names no event.
_NEUTRAL_TIME = re.compile(
    r"(?:datestr|timestr|datetime|timestamp|riqi|shijian|dates?|times?|days?|dtm|dt|tm|ts|column|col|field|fld|value|val|string|str|unnamed"
    r"|rq|sj|yyyy|yy|mm|dd|hh|mi|sss|ss|\d+|(?<![a-z])[a-z](?![a-z])|字段|信息|数据|具体|格式|类型|内容|北京|utc"
    r"|[年月日天期时间分秒刻点钟戳某第栏列项值当记子一二三四五六七八九十])++")
_BARE_CLOCK = re.compile(r"时点|时刻|时间补充|时分秒|时分")
# A date written inside a posting's number, and how many rows on how many days make it a witness.
_DAY_INSIDE = re.compile(r"(?=(20\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])))")
_WITNESS_ROWS, _WITNESS_DAYS, _NEAR_DAYS = 5, 2, 400
# The posting's own number, and the numbers of something else: a batch, a contract, a clearing, an earlier posting.
_POSTING_NUMBER = re.compile(r"流水(?:号|编号|单号|序号)?|交易(?:单号|编号|号码?|序号|唯一编码)|(?:trans?|txn|trx|transaction|trade|serial|seq)_?(?:no|id|number|num|seq)",
                             re.I)
_OTHER_NUMBER = re.compile(r"批|合同|协议|订单|商户|凭证|传票|票据|支票|原|申请|请求|指令|任务|查询|反馈|授权|对方|对手|借据|保单|发票|终端|柜员|退|冲|关联|"
                           r"batch|contract|order|orig|voucher|request|merch", re.I)


# A heading that is nothing but the posting's own number.
_OWN_NUMBER = re.compile(r"(?:本笔|银行|业务)?交易(?:流水)?(?:号|单号|编号|号码|序号|唯一编码)|(?:银行|业务|本笔)?流水(?:号|编号|单号)|"
                         r"(?:trans?|txn|trx|transaction|trade)_?(?:serial_?|seq_?)?(?:no|id|number|num|seq)", re.I)


_TRADITIONAL = str.maketrans("欄創處轉進還審錄沖銷掛筆導請傳載製簽歸檔確認預約凍結發單授權調個業軋遞",
                             "栏创处转进还审录冲销挂笔导请传载制签归档确认预约冻结发单授权调个业轧递")


def _bare(word):
    """An English word without its vowels, the first letter kept, and without doubled letters."""
    return re.sub(r"(.)\1+", r"\1", word[0] + re.sub(r"[aeiouy]", "", word[1:]))


_OTHER_EVENT_BARE = frozenset(bare for word in _OTHER_EVENT_WORDS if len(bare := _bare(word)) >= 4) | {"stlm"}  # Sttlm, ISO 20022
_CLOCK_WORD = re.compile(r"(?:datetime|timestamp|date|time|dte|tim|dtm|day|dt|tm|ts|at|on)$")


def _abbreviates_event(heading):
    """Whether a word of a heading is one of those English ones with its vowels left out, a word for day or clock
    written on to it or not. Four letters at least: PRNT and CNCL tell, CLR and STL are too short to."""
    for word in re.findall(r"[a-z]+", re.sub(r"(?<=[a-z])(?=[A-Z])", "_", heading).lower()):
        for _ in range(4):  # STLMNT DT TM: a few clock words at the end, no more
            if word and not re.search("[aeiouy]", word[1:]) and _bare(word) in _OTHER_EVENT_BARE:
                return True
            if (rest := _CLOCK_WORD.sub("", word)) == word:
                break
            word = rest
    return False


def _plain(heading):
    return table_import._simplified(unicodedata.normalize("NFKC", heading or "")).translate(_TRADITIONAL)


def _names_no_event(heading):
    """Whether a heading, blank ones included, says nothing but day, clock or column."""
    return all(_NEUTRAL_TIME.fullmatch(word) for word in re.split(r"[\W_]+", _plain(heading).lower()) if word)


def _other_event(heading):
    """Whether a plain heading names another event, spelled out in pinyin or without its vowels included."""
    return bool(_OTHER_EVENT.search(heading) or _OTHER_EVENT_SPELLED.search(heading) or _abbreviates_event(heading))


# A heading that ends in a sum (对手金额) holds one: 金额方向 does not, nor one that names both sides (借贷发生额).
_SUM = re.compile(r"(?:金额|余额|发生额|数额)[/\s]*元?$")
_BOTH_SIDES = re.compile(r"借\W?贷|收\W?[付支]|[进出]\W?[进出]")


def names_other(field, heading, profile, spelled=False):
    """Whether a heading says outright that its column is not `field`: 起息日 or 提交时间 for the time of a posting,
    单日限额 for its amount, 对手金额 for its direction. What a heading states no content changes. `spelled`: an event read from pinyin or from
    consonants counts as well. That is a guess at a spelling: it may refuse a column, never rule out a competitor."""
    from . import import_queue

    if field == "direction":
        plain = _plain(heading)
        return not _BOTH_SIDES.search(plain) and bool(_SUM.search(re.sub(r"\([^()]*\)|\[[^\[\]]*\]", "", plain).strip()))
    item = "trade_time" if field == "trade_time" else "amount" if field in _POSTED else None
    if item is None or field in import_queue._open_uses(heading, profile):
        return False
    if item == "trade_time" and _names_posting(heading, profile):
        return False  # 发生日 is no 生日
    name = table_import._norm(_plain(heading)).replace("发生日", "")  # no 生日 in it
    return bool(table_import._OTHER_ITEM[item].search(name) or item == "trade_time" and (
        _other_event(_plain(heading)) if spelled else _OTHER_EVENT.search(_plain(heading))))


def _names_posting(heading, profile):
    """Whether a heading states by itself that its column is the time of the posting."""
    from . import import_queue

    return ("trade_time" in import_queue._open_uses(heading, profile)
            or bool(_NAMES_POSTING.fullmatch(re.sub(r"[\W_]+", "", _plain(heading)))))


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _written(cells):
    return [text for text in cells if text is not None and str(text).strip()]


def _fact(kind, region, column, numbers, read):
    return claims.Fact(kind, ((region.member_path, region.header_row, column),), numbers, _digest(read))


def _carries(field, column, region, profile):
    """Whether every written cell of the column could be read as `field`, whatever its heading says."""
    cells = _written(region.cells.get(column, ()))
    if not cells:
        return False
    if field in _MONEY:
        from . import import_queue
        return all(import_queue._chain_money(text) is not None
                   and not re.fullmatch(r"\d{8,}", table_import._enum(text)) for text in cells)
    if field == "direction":
        marks = [table_import._enum(text) for text in cells]
        return all(mark in table_import._IN or mark in table_import._OUT for mark in marks)
    if field == "trade_time":
        return all(table_import._time(text) is not None for text in cells)
    if field == "time_part":
        return all(table_financial.clock(text) for text in cells)
    if field == "currency":
        return all(table_import._source_currency(text.strip()) in table_import._ISO_CURRENCIES for text in cells)
    # Free text: a column of nothing but numbers, dates, markers or currencies describes no posting.
    return not any(_carries(other, column, region, profile) for other in ("amount", "trade_time", "time_part",
                                                                         "direction", "currency"))


# What the account may owe, may spend or has blocked: no other sum of the posting. 贷方金额 (CREDIT_AMT), 透支 and 圈存 are.
_STANDING_SUM = re.compile(r"(?:授信|可用|剩余)(?:总)?(?:数额|金额)|(?:冻结|止付)(?:数额|金额)|available(?:amount|amt)|(?:frozen|hold|held)(?:amount|amt)")


def one_sum(region, posted, *, standing=False):
    """Whether the `posted` columns are the only sums the region writes: beside another one (原币金额, 折人民币) a
    currency column may mean either. `standing`: whether 冻结金额 and its like count as another sum too, which the
    balance rule keeps since it adopts without a calibration."""
    return not any(n not in posted and table_import.other_sum(heading)
                   and (standing or not _STANDING_SUM.fullmatch(table_import._norm(heading)))
                   and _written(region.cells.get(n, ()))
                   for n, heading in region.headings.items())


def _one_sum(region, column):
    """Whether the currency column can only name the sum the rows are posted in."""
    posted = [n for n, use in region.decided.items() if use in _POSTED]
    names = {n: table_import._norm(heading) for n, heading in region.headings.items()}
    if not one_sum(region, posted):
        return False
    return bool(posted) and (not _ORIGINAL.search(names.get(column, ""))
                             or all(_ORIGINAL.search(names.get(n, "")) for n in posted))


def _one_code(field, cells):
    """Whether a time, clock or currency column says one thing throughout, which a code of another kind reads as too
    (a branch number as a clock, a status as a currency number). A currency written by name is no such code."""
    said = {text.strip() for text in _written(cells)}
    return field in {"trade_time", "time_part", "currency"} and len(said) == 1 and not (
        field == "currency" and not said.pop().isdigit())


def _roles(region):
    """{field: column} of the uses the rules gave to exactly one column."""
    given = list(region.decided.values())
    return {role: n for n, role in region.decided.items() if given.count(role) == 1}


def _combination(region, roles):
    """The columns that state every movement and the balance after it under `roles`, or None where they do not."""
    balance = roles.get("balance")
    amount, income, expense = (roles.get(name) for name in ("amount", "income_amt", "expense_amt"))
    if balance is None or (amount is None) == (income is None or expense is None):
        return None
    if amount is not None and "direction" not in roles and not any(
            str(text).strip().startswith("-") for text in _written(region.cells[amount])):
        # An unsigned amount without a direction column names no movement.
        return None
    return import_balance_proof.Combination(
        amount, *((income, expense) if amount is None else (None, None)), balance,
        roles.get("direction") if amount is not None else None)


def _ledgers(region, roles):
    """The row indexes of each own account and currency, as printed."""
    keys, ledgers = [region.cells[roles[name]] for name in ("self_account", "currency") if name in roles], {}
    for index in range(len(region.rows)):
        ledgers.setdefault(tuple(cells[index] for cells in keys), []).append(index)
    return list(ledgers.values())


def _written_steps(region, roles, combination, turned=False):
    """The (rows, balance entries) of each ledger under `roles`; None in place of the entries where a row has no
    movement. `turned`: the rows from the last to the first, as a file that lists the newest first was booked."""
    from . import import_queue

    for indexes in _ledgers(region, roles):
        indexes = indexes[::-1] if turned else indexes
        rows = [{column: texts[index] for column, texts in region.cells.items()} for index in indexes]
        entries, carried = [], Decimal(0)
        for row in rows:
            movement = import_balance_proof._movement(row, combination, import_queue._chain_money, import_queue._chain_flag)
            if movement is None:
                yield rows, None
                break
            carried += movement
            if (written := import_queue._chain_money(row.get(combination.balance))) is not None:
                entries.append(balance_chain.Entry(written, (carried,)))
                carried = Decimal(0)
        else:
            yield rows, entries


def broken_steps(region, field, column):
    """(steps compared, steps that do not close) of the balance with `column` read as `field`, in the order of the rows
    that breaks fewer: a blank balance carries its movement on, so a file with the newest row first reads differently."""
    roles = {**_roles(region), field: column}
    if (combination := _combination(region, roles)) is None:
        return 0, 0
    found = []
    for turned in (False, True):
        ledgers = [entries for _rows, entries in _written_steps(region, roles, combination, turned)]
        if any(entries is None for entries in ledgers):
            return 0, 0
        ledgers = [entries for entries in ledgers if len(entries) > 1]
        found.append((sum(len(balance_chain.analyse(entries).breaks) for entries in ledgers), sum(len(entries) - 1 for entries in ledgers)))
    broken, compared = min(found)
    return compared, broken


def _chain(region, roles):
    """(steps, closes) of the balance equation under `roles` {field: column}.

    `closes` is True where every step closes one way in every segment and at
    least one can be computed, False where a written step contradicts the
    reading, None where the equation cannot be read: no balance, a row without
    a movement, no direction, or an order the steps or the clock leave open.
    None never excludes a competitor.

    To be corrected before any path of this check is opened: a blank balance carries its movement on in the order of
    the file only, which is wrong where the file lists the newest row first (import_balance_proof._segment sums each
    order for itself)."""
    if (combination := _combination(region, roles)) is None:
        return 0, None
    clock = roles.get("trade_time")
    steps, orders, unread = 0, set(), False
    for rows, entries in _written_steps(region, roles, combination):
        if entries is None:
            return 0, None
        if len(entries) < 2:
            continue
        read = balance_chain.analyse(entries)
        if read.breaks:
            return steps, False
        ways = set(read.order)
        if None in ways or len(ways) != 1 or len(set(read.segment)) != 1:
            unread = True
            continue
        if clock is not None and import_balance_proof._clock(
                rows, *ways, lambda row: table_import._time(row[clock]) if row.get(clock) else None) is False:
            unread = True
            continue
        steps += len(entries) - 1
        orders |= ways
    return steps, True if steps and len(orders) == 1 and not unread else None


# A balance that is owed moves by the principal, not by what was paid.
_DEBT = re.compile(r"贷款|借款|欠|负债|本金|融资|应还|未还|待还|loan|debt|principal|owed|outstanding", re.I)
# What may part one account's ledger into several: the headings of accounts, sub-accounts, savings types and cash or remittance.
_ACCOUNT_WORD = re.compile(r"[账帐][号户]|卡号|子[账帐]|子户|分户|分[账帐]|储种|存款种类|钞|册号|笔号|account|acct|card", re.I)
# A share of the principal moves an owed balance, whatever that balance is headed.
_REPAID = re.compile(r"还本|归还|还款|repay", re.I)
_PARTY_WORD = re.compile(r"对[方手]|往来|收款|付款|汇款|转[入出]|counter|oppo|other|payee|payer|benef", re.I)
_UNIT = re.compile(r"(?:百万|十万|[亿万千百])元?(?=$|[\W_])|(?<=[\W_额])[分角](?=[\W_]|$)")


class _Steps(NamedTuple):
    """The balance steps in the order the postings were made, {row: signed step}, and the same rows read the other way."""
    taken: Mapping
    other: Mapping


def _steps(region, roles, column, profile):
    """The balance steps of a region, or None where the order of the postings or the account of a row is not settled.

    A column of the differences between neighbouring balances states every step of the wrong reading, or of accounts
    read as one: only the decided times tell the reading, and only a decided account column the sequences."""
    from . import import_queue

    balance, clock = roles.get("balance"), roles.get("trade_time")
    if balance is None or clock is None or not {"self_account", "self_card"} & roles.keys():
        return None
    if (_DEBT.search(table_import._norm(region.headings.get(balance, "")))
            or _REPAID.search(table_import._norm(region.headings.get(column, "")))):
        return None
    for n, cells in region.cells.items():
        if n not in region.decided and n != column and len({str(text or "").strip() for text in cells}) > 1:  # a blank is a value here
            name = table_import._norm(region.headings.get(n, ""))
            if (_ACCOUNT_WORD.search(name) and not _PARTY_WORD.search(name)
                    or "currency" in import_queue._open_uses(region.headings.get(n, ""), profile)
                    or _carries("currency", n, region, profile)):
                return None  # it may part the rows into accounts or currencies
    balances = [import_queue._chain_money(text) for text in region.cells[balance]]
    times = [table_import._time(text) if text else None for text in region.cells[clock]]
    if None in balances or None in times:
        return None
    keys = [n for n, role in sorted(region.decided.items()) if role in ("self_account", "self_card", "currency")]
    down, up, last, ahead, back = {}, {}, {}, False, False
    for index, balance_now in enumerate(balances):
        key = tuple(region.cells[n][index] for n in keys)
        if key in last:
            before = last[key]
            down[index], up[before] = balance_now - balances[before], balances[before] - balance_now
            ahead, back = ahead or times[index] > times[before], back or times[index] < times[before]
        last[key] = index
    if ahead == back or len(down) * 2 < len(balances):
        return None  # no order, both orders, or mostly rows no step reaches
    return _Steps(down, up) if ahead else _Steps(up, down)


def _money_at(region, column):
    from . import import_queue
    return [import_queue._chain_money(text) for text in region.cells[column]]


def _moves(region, roles, column, profile):
    """The balance steps (`_Steps`) whose size `column` states, every one of them, or None.

    A dozen steps of three different sizes. Every direction that can be read, and every minus sign, must agree with
    its step. That each sum is its own row's posting is for `_its_own` to say."""
    from . import import_queue

    steps = _steps(region, roles, column, profile)
    if steps is None or len(steps.taken) < _MOVE_STEPS:
        return None
    units = [(_UNIT.findall(_plain(heading)), table_import._header_parts(heading, profile)[1])
             for heading in (region.headings.get(n, "") for n in (column, roles["balance"]))]
    money, balances = _money_at(region, column), _money_at(region, roles["balance"])
    sizes = {abs(money[index]) for index, step in steps.taken.items() if step and money[index] is not None and abs(money[index]) == abs(step)}
    if (units[0] != units[1] or len(sizes) < _MOVE_SIZES
            or any(money[index] is None or abs(money[index]) != abs(step) for index, step in steps.taken.items())
            # What no step reaches is borne out by nothing: there a difference column writes a zero or the balance itself.
            or any(index not in steps.taken and (not size or abs(size) == abs(balances[index])) for index, size in enumerate(money))):
        return None
    flags = region.cells[roles["direction"]] if "direction" in roles else (None,) * len(money)
    for index, step in steps.taken.items():
        side = import_queue._chain_flag(flags[index]) if flags[index] else None
        if step and (side is not None and (side == "in") != (step > 0) or side is None and money[index] < 0 < step):
            return None
    return steps


_NUMBERING = re.compile(r"[号序码]|行次|笔数|次数|柜员|机构|网点|(?<![a-z])(?:no|id|seq|code|teller|branch|org)(?![a-z])", re.I)
# One number with what may be written around a sum: signs, brackets, a currency, a unit.
_ONE_NUMBER = re.compile(r"\(?([^\d\s.,+()-]{0,5})\s*[+-]?\s*(\d[\d,]*(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\s*([^\d\s.,+()-]{0,5})\)?")
_SUM_UNITS = "百千万萬亿億元圆角分整¥$€£"
# The part of the rows that share their account, day and side with another one.
_SHARED_ROWS = 4


def _sum_written(text, named):
    """The number of a cell that may state a sum, without its sign, else None. A long whole number is an
    account, a serial or a date, except under a heading that names a sum (`named`)."""
    from . import import_queue

    if not named and re.fullmatch(r"\d{8,}", table_import._enum(text)):
        return None
    if (read := import_queue._chain_money(text)) is not None:
        return format(abs(read), "f") if read % 1 or "." in unicodedata.normalize("NFKC", text) else str(abs(int(read)))  # it is padded to cents
    match = _ONE_NUMBER.fullmatch(unicodedata.normalize("NFKC", text).strip())
    if match is None:
        return None
    before, number, after = match.groups()
    for word in (before, after):
        if not any(not part or table_import._source_currency(part) in table_import._ISO_CURRENCIES
                   for part in (word, word.lstrip(_SUM_UNITS), word.strip(_SUM_UNITS))):
            return None
    return number


def _may_be_a_sum(region, column, profile):
    """Whether a column nobody has read may hold sums: half of its cells or more are figures in any spelling, not all
    zero. Whole numbers do not count under a heading that names a number, a code or another use, unless the same
    heading names a sum (机构实扣金额)."""
    from . import import_options, import_queue

    heading = region.headings.get(column, "")
    named = table_import.other_sum(heading)
    written = [text for text in _written(region.cells[column])
               if not import_options._NOTHING.fullmatch(text.strip()) and not table_import._no_entry(text.strip())]
    figures = [number for text in written if (number := _sum_written(text, named)) is not None]
    if len(figures) * 2 < len(written) or not any(re.search("[1-9]", number) for number in figures):
        return False
    if named or any("." in number for number in figures):
        return True
    uses = import_queue._open_uses(heading, profile)
    return not (import_queue._private_identity(heading) or _NUMBERING.search(_plain(heading)) or uses and not _MONEY.intersection(uses))


def _its_own(region, roles, column, profile):
    """Whether each sum belongs to the posting of its row, which the balance steps alone never show.

    The principal's share of a payment, the net change or the two totals of a day and the difference between two
    balances of unstated sub-accounts state every step too. So the decided direction is read in every row (`_moves`
    and the balance equation hold it against the step), a quarter of the rows or more share account, day and side
    with another posting, and no other column may hold sums."""
    from . import import_queue

    flags = region.cells[roles["direction"]] if "direction" in roles else (None,)
    sides = [import_queue._chain_flag(flag) if flag else None for flag in flags]
    if None in sides:
        return False
    keys = [n for n, role in sorted(region.decided.items()) if role in ("self_account", "self_card", "currency")]
    days = Counter((*(region.cells[n][index] for n in keys), table_import._time(text).date(), sides[index])
                   for index, text in enumerate(region.cells[roles["trade_time"]]))
    return sum(rows for rows in days.values() if rows > 1) * _SHARED_ROWS >= len(sides) and not any(
        _may_be_a_sum(region, n, profile) for n in region.cells if n != column and n not in region.decided)


def _misses(region, column, steps):
    """(steps stated, steps written) where a rival states fewer than half of the steps it writes a sum at, in either
    reading, else None. A blank or a zero says nothing where others are written: 收入 is empty where money went out."""
    money, found = _money_at(region, column), []
    for reading in steps:
        written = [(abs(money[index]), abs(step)) for index, step in reading.items() if money[index]]
        stated = sum(size == step for size, step in written)
        if not written:
            # Zeros throughout are no sum of these postings; a sum written at none of the steps is not told.
            zeros = sum(size is not None and bool(reading.get(index)) for index, size in enumerate(money))
            if any(money) or not zeros:
                return None
            written = [None] * zeros
        elif stated * 2 >= len(written):
            return None
        found.append((stated, len(written)))
    return max(found)


def _numbers_postings(region, column, profile):
    """(whether a column may hold the postings' own numbers, whether it surely does): the first may speak against a
    day, only the second for one. A file's, a log's or a batch's serial number carries the day of that process."""
    from . import import_queue

    heading = _plain(region.headings.get(column, ""))
    if _OTHER_NUMBER.search(heading) or _OTHER_EVENT.search(heading):
        return False, False
    sure = (region.decided.get(column) == "trade_no" or "trade_no" in import_queue._open_uses(heading, profile)
            or bool(_OWN_NUMBER.fullmatch(heading.strip())))
    # A guess at a spelling keeps a number from vouching for a day, not from speaking against one.
    return sure or bool(_POSTING_NUMBER.search(heading)), sure and not _other_event(heading)


def _days_in_numbers(region, column, profile):
    """What the dates written in the postings' own numbers say of the days in `column`: (rows stating another day,
    the first column that states this very day in every row or None).

    Every such column is read. A place where many of its numbers carry a date holds one, whatever day it states.
    Digits elsewhere are a day only near the row's own, and a few in a long table are chance."""
    days = [None if text is None or (read := table_import._time(text)) is None else read.date() for text in region.cells[column]]
    against, witness = 0, None
    for n in sorted(region.cells.keys() - {column}):
        may, sure = _numbers_postings(region, n, profile)
        if not may:
            continue
        dated = [{found.start(): day.date() for found in _DAY_INSIDE.finditer(str(text or "")[:64])
                  if (day := table_import._time(found[1])) is not None} for text in region.cells[n]]
        written = len(_written(region.cells[n]))
        places = {place for place, rows in Counter(place for row in dated for place in row).items()
                  if rows == written or rows >= 3 and rows * 100 >= written}
        other, loose = 0, 0
        for own, row in zip(days, dated):
            if own is None:
                continue
            if fixed := {row[place] for place in places & row.keys()}:
                other += own not in fixed
            elif near := {day for day in row.values() if abs((day - own).days) <= _NEAR_DAYS}:
                loose += own not in near
        against += other + (loose if loose * 1000 >= len(days) else 0)
        if (sure and witness is None and len(days) >= _WITNESS_ROWS and len(set(days)) >= _WITNESS_DAYS and None not in days
                and any(all(row.get(place) == own and all(day == own or abs(at - place) < 8 for at, day in row.items() if at in places)
                            for own, row in zip(days, dated)) for place in places)):
            witness = n
    return against, witness


def _other_days(region, column, other):
    """Whether two columns of times state different days in some row."""
    pairs = [[text and table_import._time(text) for text in pair] for pair in zip(region.cells[column], region.cells[other])]
    return any(one and two and one.date() != two.date() for one, two in pairs)


def _against_order(region, column):
    """Whether the times of a column run back somewhere against the order the balance tells there: in every stretch of
    three postings or more that closes one way, whatever is missing elsewhere. A day without a clock is a whole day.
    Where the sums can be read in more than one way, every one of them has to say so."""
    return bool(readings := _readings(region, column)) and all(_runs_back(region, column, roles) for roles in readings)


def _readings(region, column):
    """The uses under which the balance tells the order of the rows: as the rules gave them, or, where they left the
    balance, the income or the expense open, every choice among the open columns that closes ten steps or more and
    breaks none. This names no use of those columns; it only orders the rows. Income and expense both open are left
    alone: the two swapped close as well, the other way round."""
    roles = {name: n for name, n in _roles(region).items() if name != "trade_time"}
    if _combination(region, roles) is not None:
        return [roles]
    lacking = [name for name in (("balance",) if "amount" in roles else ("balance", "income_amt", "expense_amt")) if name not in roles]
    money = [n for n in sorted(region.cells) if n != column and n not in region.decided and _carries("balance", n, region, None)]
    if not lacking or {"income_amt", "expense_amt"} <= set(lacking) or not len(lacking) <= len(money) <= _OPEN_SUMS or not set(region.decided.values()).isdisjoint(lacking):
        return []
    found, first = [], region._replace(cells={n: cells[:_FIRST_ROWS] for n, cells in region.cells.items()},
                                       rows=region.rows[:_FIRST_ROWS])
    for chosen in permutations(money, len(lacking)):
        if _chain(first, {**roles, **dict(zip(lacking, chosen))})[1] is False:
            continue
        steps, closes = _chain(region, reading := {**roles, **dict(zip(lacking, chosen))})
        if closes and steps >= _DIRECTION_STEPS:
            found.append(reading)
    return found


def _runs_back(region, column, roles):
    from . import import_queue

    combination = _combination(region, roles)
    texts = region.cells[column]
    for indexes in _ledgers(region, roles):
        entries, places, carried = [], [], Decimal(0)
        for index in indexes:
            row = {n: cells[index] for n, cells in region.cells.items()}
            movement = import_balance_proof._movement(row, combination, import_queue._chain_money, import_queue._chain_flag)
            if movement is None:
                # Nothing follows across a row nobody can read: it parts the stretch it stands in, no other.
                entries.append(balance_chain.Entry(None, ()))
                places.append(index)
                carried = Decimal(0)
                continue
            carried += movement
            if (written := import_queue._chain_money(row.get(roles["balance"]))) is not None:
                entries.append(balance_chain.Entry(written, (carried,)))
                places.append(index)
                carried = Decimal(0)
        read, stretches = balance_chain.analyse(entries), {}
        for index, number, rank in zip(places, read.segment, read.rank):
            if number is not None:
                stretches.setdefault(number, []).append((rank, index))
        for stretch in stretches.values():
            stated = [(time, table_import._date_only(texts[index])) for _rank, index in sorted(stretch)
                      if (time := table_import._time(texts[index])) is not None]
            if len(stretch) >= 3 and any(two.date() < one.date() or two < one and not (whole or day)
                                         for (one, whole), (two, day) in zip(stated, stated[1:])):
                return True
    return False


def _tells_direction(region, roles, column):
    """Whether the closing balance steps bear a direction column out: enough of them, both ways, and not under its
    reverse. A row without a movement, or with no balance beside it, tells nothing of its mark. Which way the ledger
    runs is left aside: enough rows must be told either way."""
    from . import import_queue

    sides = [import_queue._chain_flag(text) if text else None for text in region.cells[column]]
    money = [[import_queue._chain_money(text) for text in region.cells[roles[name]]] for name in ("amount", "balance")]
    ledgers = _ledgers(region, roles)
    for beside in (-1, 1):
        told = [sides[index] for indexes in ledgers for place, index in enumerate(indexes)
                if 0 <= place + beside < len(indexes) and money[0][index]
                and None not in (money[1][index], money[1][indexes[place + beside]])]
        if len(told) < _DIRECTION_STEPS or not {"in", "out"} <= set(told):
            return False
    turned = tuple({"in": "付", "out": "收"}.get(side, text) for side, text in zip(sides, region.cells[column]))
    return _chain(region._replace(cells={**region.cells, column: turned}), roles)[1] is False


def _mostly_times(cells):
    """A column of times with a few unreadable cells is still another time of the row."""
    written = _written(cells)
    return bool(written) and sum(table_import._time(text) is not None for text in written) * 2 >= len(written)


def competition(region, field, column, profile, *, moves=None):
    """Every other physical column of the region: (column, exclusion fact or None), in column order.

    The set is complete by construction: it is the region's own columns less
    the asked one. A column is removed only by what the rules already decided,
    by its content, by a heading naming another subject, or by a balance chain
    it breaks. An unfamiliar heading over fitting content stays open. `moves`:
    the balance steps the asked amount states (`_moves`); a column is out only
    where it misses them in both readings, and never one whose heading may name
    the posted sum, an income or an expense."""
    from . import import_proofs, import_queue

    roles = _roles(region)
    found = []
    for n in sorted({*region.headings, *region.cells} - {column}):
        heading, cells = region.headings.get(n, ""), region.cells.get(n, ())
        written, name = len(_written(cells)), table_import._norm(heading)
        numbers, read = {"written": written}, [n, heading, list(cells)]
        kind = None
        if n in region.decided:
            kind, read = "rival_decided", [n, region.decided[n]]
        elif import_queue._private_identity(heading):
            kind = "rival_identity"
        elif not written:
            kind = "rival_empty"
        elif field == "balance" and import_queue._NOT_BOOK_BALANCE.search(heading):
            kind = "rival_other_use"
        elif not _carries(field, n, region, profile) and not (field == "trade_time" and _mostly_times(cells)):
            kind = "rival_misfit"
        elif field != "direction" and names_other(field, heading, profile):
            # A sum's heading only keeps its own column from being asked for the direction: what writes 借 and 贷 stays a rival.
            kind = "rival_other_use"
        elif moves is not None and set(import_queue._column_roles(heading, profile)) & set(_POSTED):
            kind = None
        elif (uses := import_queue._column_roles(heading, profile)) and field not in uses:
            kind = "rival_other_use"
        elif field in _TEXT and (import_queue._OTHER_NOTE.fullmatch(name) or _OTHER_SUBJECT.fullmatch(name)
                                 or import_proofs._NUMBERED_ROLE.fullmatch(name)):
            kind = "rival_other_use"
        elif (field == "trade_time" and _names_posting(region.headings.get(column, ""), profile)
              and not _names_posting(heading, profile) and _other_days(region, column, n)):
            # One heading names the posting; the other does not, and its rows state other days.
            kind = "rival_other_use"
        elif field in CHAINED:
            if moves is not None:
                if missed := _misses(region, n, moves):
                    kind, numbers = "rival_steps_missed", {**numbers, "stated": missed[0], "compared": missed[1]}
            else:
                steps, closes = _chain(region, {**roles, field: n})
                if closes is False:
                    kind, numbers = "rival_chain_broken", {**numbers, "steps": steps}
        found.append((n, _fact(kind, region, n, numbers, read) if kind else None))
    return found


def verify(region, field, column, profile):
    """`claims.Verified` for one column use, recomputed from the original's cells alone."""
    from . import import_queue

    def refused(status, reason, **more):
        return claims.checked(claims.Verified(status, CLAIM, reason=reason, **more))

    if not region or not region.rows or column not in region.cells or field not in FIELDS:
        return refused("insufficient", UNREADABLE)
    cells = region.cells[column]
    if column in region.decided or table_import._MODEL_COVERS[field].intersection(region.decided.values()):
        return refused("refuted", SHAPE)
    if field == "direction":
        fits = import_queue._direction_refusal(region, column, require_pair=False) is None
    else:
        fits = import_queue._field_shape(field, column, region, profile) == "fits"
    if (not fits or not _carries(field, column, region, profile)
            or field == "balance" and import_queue._NOT_BOOK_BALANCE.search(region.headings.get(column, ""))
            # A posting has a time and an amount on every row; an empty one is not this column's use.
            or field in {"amount", "trade_time", "direction"} and len(_written(cells)) != len(cells)
            or _one_code(field, cells) or field == "currency" and not _one_sum(region, column)
            or field in _POSTED and "currency" in region.decided.values() and not one_sum(
                region, {column, *(n for n, use in region.decided.items() if use in _POSTED)})):
        return refused("refuted", SHAPE)
    if names_other(field, region.headings.get(column, ""), profile, spelled=True):
        return refused("refuted", SHAPE)
    facts = [_fact("column_fits", region, column, {"rows": len(cells), "written": len(_written(cells))},
                   [column, region.headings.get(column, ""), list(cells)])]
    if field == "time_part" and _BARE_CLOCK.fullmatch(table_import._norm(region.headings.get(column, ""))):
        # 时刻 beside the day of the posting may be the clock of a run that evening: its cells do not tell.
        return refused("insufficient", DAY_UNWITNESSED, facts=tuple(facts))
    path, moves = WHOLE, None
    if field in CHAINED:
        roles = {**_roles(region), field: column}
        steps, closes = _chain(region, roles)
        if closes is not False and field == "amount":
            moves = _moves(region, roles, column, profile)
        if moves is None and (not closes or field == "amount"):
            return refused("refuted" if closes is False else "insufficient",
                           CHAIN_BROKEN if closes is False else CHAIN_MISSING, facts=tuple(facts))
        if field == "direction" and not _tells_direction(region, roles, column):
            return refused("insufficient", CHAIN_MISSING, facts=tuple(facts))
        if closes:
            facts.append(_fact("chain_closes", region, column, {"steps": steps}, sorted(roles.items())))
        if moves is not None:
            facts.append(_fact("balance_moves", region, column, {"steps": len(moves.taken)},
                               [column, roles["balance"], [[index, str(step)] for index, step in sorted(moves.taken.items())]]))
        path = CHAIN if closes else MOVES
    if field == "trade_time":
        against, number = _days_in_numbers(region, column, profile)
        if against:
            return refused("refuted", OTHER_DAY, facts=tuple(facts))
        # Under a heading that does not name the posting nothing in the table tells whose time it is: a run that evening
        # keeps the order of the postings, and their numbers may carry the day of the run. One that names nothing (时间栏)
        # stays with the user; what another one says (经办日, TRNSFR_TS) only an answer can tell.
        names = _names_posting(region.headings.get(column, ""), profile)
        if _against_order(region, column):
            # One posting booked late is enough: under a heading that names the posting that settles nothing.
            return refused("insufficient" if names else "refuted", TIME_AGAINST_ORDER, facts=tuple(facts))
        if not names and _names_no_event(region.headings.get(column, "")):
            return refused("insufficient", DAY_UNWITNESSED, facts=tuple(facts))
        path = ONLY_DATE if names else ANSWERED if number is None else ANSWERED_IN_NUMBERS
        if names and number is not None:
            facts.append(_fact("days_in_numbers", region, number, {"rows": len(cells)}, [number, list(region.cells[number])]))
            path = WHOLE
    rivals = competition(region, field, column, profile, moves=moves)
    scope = _digest([VERSION, region.member_path, region.header_row, list(region.rows), field, column,
                     [[n, fact.kind if fact else None, fact.digest if fact else None] for n, fact in rivals],
                     [fact.digest for fact in facts]])
    if not rivals:
        facts.append(_fact("rival_none", region, column, {"columns": 0}, []))
    exclusions = tuple(claims.Exclusion(f"column:{n}", fact) for n, fact in rivals)
    if any(fact is None for _n, fact in rivals):
        return refused("insufficient", RIVAL, facts=tuple(facts), exclusions=exclusions, scope_digest=scope)
    if field == "amount" and not _its_own(region, roles, column, profile):
        return refused("insufficient", NOT_ITS_OWN, facts=tuple(facts), exclusions=exclusions, scope_digest=scope)
    if field in ("amount", "trade_time") and field not in import_queue._open_uses(region.headings.get(column, ""), profile):
        # Its heading says nothing of this use (F93): a path of its own, which only an answer can enter by.
        path = f"unfamiliar_{path}"
    return claims.checked(claims.Verified("supported", CLAIM, f"{field}__{path}", None, tuple(facts), exclusions, scope))


def check(case_id, region, field, column, profile):
    """`claims.Verified` for a use an answer may name: of one column use, or of the other party's account, which only
    the case's other books can tell."""
    from . import import_party_proof

    if field == import_party_proof.FIELD:
        return import_party_proof.verify(case_id, region, column)
    return verify(region, field, column, profile)


class Base(NamedTuple):
    """The rows a preview already accepts and what they state, to be kept by any column it gains."""
    # {member path: [[first row, last row], ...]}
    rows: Mapping
    accepted: int
    digest: str
    # {member path: [digest, digest without the other party's account, how many rows state one]}: a column that names it
    # may change nothing else of its own table, and nothing at all of another.
    members: Mapping = {}
    # The directions the user had given rows of the original when it was read: a later one moves a row, not the column.
    answers: Sequence = ()


_CORE = ("currency", "payer_account", "payee_account", "payer_name", "payee_name", "self_account", "self_name")


def _core(plan, *, apart=False):
    """{(member, source row): the posting's day, money and parties} of the accepted records. `apart`: without the other
    party's account, and with whether the row states one."""
    by_record = {row["_source_row"]: row for row in plan["rows"]}
    found = {}
    for record in plan["records"]:
        row = by_record.get(record["record_no"]) if record["disposition"] == "accepted" else None
        if row is not None:
            own = str(row.get("self_account") or "")
            other = "payee_account" if str(row.get("payer_account") or "") == own else "payer_account"
            told = _digest([row["trade_time"].date().isoformat(), str(row["amount"]),
                            *(str(row.get(name) or "") for name in _CORE if not (apart and name == other)), *([other] if apart else [])])
            found[record["member_path"], record["source_row"]] = (told, bool(row.get(other))) if apart else told
    return found


def base(plan):
    core, apart = _core(plan), _core(plan, apart=True)
    ranges, members = {}, {}
    for member, row in sorted(core):
        spans = ranges.setdefault(member, [])
        if spans and spans[-1][1] == row - 1:
            spans[-1][1] = row
        else:
            spans.append([row, row])
        members.setdefault(member, []).append(row)
    return Base(ranges, len(core), _digest([[member, row, core[member, row]] for member, row in sorted(core)]),
                {member: _stated(core, apart, member, rows) for member, rows in members.items()})


def _stated(core, apart, member, rows):
    return [_digest([[row, core[member, row]] for row in rows]), _digest([[row, apart[member, row][0]] for row in rows]),
            sum(apart[member, row][1] for row in rows)]


def opened(entries):
    """The regions (member, heading row) in which one of these column choices can make further rows readable."""
    return {(entry["member_path"], entry["header_row"]) for entry in entries if entry["field"] in OPENING}


def keeps(before, plan, regions, party=frozenset()):
    """Whether `plan` still states everything `before` accepted, and accepts further rows only in `regions`. `party`: the
    members a choice names the other party's account in; where no accepted row stated one, that alone may be new."""
    core = _core(plan)
    kept = [(member, row) for member, spans in sorted(before["rows"].items())
            for first, last in spans for row in range(first, last + 1)]
    if len(kept) != before["accepted"] or any(key not in core for key in kept):
        return False
    headings = {document["member_path"]: sorted(document.get("header_rows") or ()) for document in plan["documents"]}
    for member, row in core.keys() - set(kept):
        heading = max((n for n in headings.get(member, ()) if n < row), default=None)
        if (member, heading) not in regions:
            return False
    if _digest([[member, row, core[member, row]] for member, row in kept]) == before["digest"]:
        return True
    if not party or not before.get("members"):
        return False
    apart, rows = _core(plan, apart=True), {}
    for member, row in kept:
        rows.setdefault(member, []).append(row)
    for member, its in rows.items():
        whole, beside, named = before["members"][member]
        now = _stated(core, apart, member, its)
        if now[0] != whole and (member not in party or named or now[1] != beside):
            return False
    return True


def names_party(entries):
    """The members one of these column choices names the other party's account in."""
    from . import import_party_proof
    return {entry["member_path"] for entry in entries if entry["field"] == import_party_proof.FIELD}


# Which first answers the review is asked about: also two sure ones that name no field.
REVIEWS = "reviews-new-and-none-v1"


def question(narrowed, second_book=False):
    """The question version a unit is calibrated under: packet, options and this check. A second-book question also
    asks the first models what the heading names. The review answers on the program's lines, which are part of it."""
    from .column_evidence import VERSION as evidence

    if second_book:
        from . import heading_meaning
        # A unit is named without a plus sign.
        return "|".join((import_columns.SECOND_BOOK_QUESTION.replace("+", "|"), heading_meaning.version(heading_meaning.PARTY_ACCOUNT).replace("+", "|"), VERSION, evidence))
    from . import investigate

    asked = import_columns.SCOPED_QUESTION_VERSION if narrowed else import_columns.COLUMN_VERSION
    return f"{import_columns.COLUMN_VERSION}|{asked}|{VERSION}|{evidence}|{REVIEWS}|{investigate.VERSION}"


def _reader(session, request, profile):
    """Read the original through the ordinary parser with these frozen choices and hand its plan to `use`."""
    from .. import import_column_decision as decisions, import_column_values, imports

    def read(chosen, use):
        # The plan's rows are staged on disk and readable only until it is closed.
        parsed = import_column_values._plan(session, {
            **request, decisions.KEY: {**(request.get(decisions.KEY) or {}), "decisions": chosen}}, profile)
        try:
            return use(parsed[0].attrs["table_plan"])
        finally:
            imports._close_staging(parsed)
    return read


def unkept(session, request, plan, bases, regions, party):
    """Whether one of these `bases` is not kept (`keeps`). A direction the user gave a row, or took back, since a base
    was read is not the column's doing: it is judged on the original read with the answers of then, once for all bases
    of the same answers. An answer can move other rows too (its prints, a reversal), so the two are never told apart
    by row."""
    from .. import import_column_decision as decisions, imports

    groups = {}
    for before in bases:
        then = list(before.get("answers") or ())
        groups.setdefault(json.dumps(then, sort_keys=True), (then, []))[1].append(before)
    for then, held in groups.values():
        def judge(reading):
            return all(keeps(before, reading, regions, party=party) for before in held)
        if not (judge(plan) if then == list(request.get(decisions.ROWS) or ()) else
                _reader(session, {**request, decisions.ROWS: then}, imports._table_profile(session))(
                    decisions.frozen(request), judge)):
            return True
    return False


def standing(session):
    """The rows this preview accepts as it stands (`Base`)."""
    from .. import import_column_decision as decisions, imports

    request = json.loads(session["request_json"] or "{}")
    return _reader(session, request, imports._table_profile(session))(decisions.frozen(request), base)._replace(
        answers=request.get(decisions.ROWS) or [])


def trial(case_id, import_id, revision, scope, field, column):
    """Read the whole original twice through the ordinary parser, without and with this column.

    Returns the rows the preview accepts (`Base`, to be kept again when the
    choice is frozen and when it is written), FACTS_CHANGED where the column
    would alter one of them, or None when the preview moved on. Never called
    under the database lock: each read can take as long as the preview's."""
    from ..cases import ServiceError
    from .. import import_column_decision as decisions, imports
    from . import import_queue

    current = import_queue._current(case_id, import_id, revision)
    if current is None or current[0]["sha256"] != scope["source_sha256"]:
        return None
    session = current[0]
    request = json.loads(session["request_json"] or "{}")
    earlier, read = decisions.frozen(request), _reader(session, request, imports._table_profile(session))

    try:
        before = read(earlier, base)._replace(answers=request.get(decisions.ROWS) or [])
        choice = {"member_path": scope["member_path"], "header_row": scope["header_row"],
                  "field": field, "column": column, "basis": decisions.CONFIRMED,
                  "decision": {"agreement": {"second_book": bool(scope.get("second_book"))}}}
        kept = read([*earlier, choice], lambda plan: keeps(before._asdict(), plan, opened([choice]), party=names_party([choice])))
    except (ServiceError, table_import.TableImportError):
        return FACTS_CHANGED if import_queue._current(case_id, import_id, revision) else None
    if import_queue._current(case_id, import_id, revision) is None:
        return None
    return before if kept else FACTS_CHANGED


def proof(check, before, entry):
    """What a staged choice carries of its check: codes, column numbers, row spans, counts and digests."""
    return {"kind": KIND, "version": VERSION, "level": ASSESSED, "claim": check.claim, "path": check.path,
            "scope_digest": check.scope_digest, "base": before._asdict(),
            "facts": [{"kind": fact.kind, "places": [list(place) for place in fact.places],
                       "numbers": dict(fact.numbers), "sha256": fact.digest} for fact in check.facts],
            "excluded": {item.rival: item.fact.kind for item in check.exclusions},
            "calibration_sha256": _digest(list(entry))}


def unit_entry(staged):
    """The calibration entry, or the open rule path, a staged choice was admitted under, if it still stands."""
    held, gate = staged.get("proof") or {}, staged.get("gate") or {}
    if held.get("kind") != KIND or held.get("version") != VERSION or held.get("claim") != CLAIM:
        return None
    # A retained calibration of an older competitor check cannot admit a frozen automatic choice.
    from . import import_party_proof
    if held.get("path") == import_party_proof.PATH and gate.get("unit_question") != question(False, second_book=True):
        return None
    if held.get("level") == RULED:
        entry = calibration.rule_path("import", CLAIM, held.get("path"), RULE_VERSION)
        return entry if entry and held.get("calibration_sha256") == _digest(list(entry)) else None
    entry = calibration.lookup("import", CLAIM, held.get("path"), gate.get("unit_question"), gate.get("unit_model"))
    if entry is None or entry.action != "write" or held.get("calibration_sha256") != _digest(list(entry)):
        return None
    return entry
