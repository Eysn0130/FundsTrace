"""Assess one proposed column use against its whole region (`IMPORT-COLUMN-ASSESSED`).

A model only names a column's use. The program then reads the entire region
back, asks whether every written cell can carry that use, lists every other
physical column as a competitor and removes each with a fact it recomputes.
Money, balance and direction columns must also close every balance step that
can be computed, at least one, without the rule's minimum of steps. Over a long
table a few steps may stay open where rows are missing or stand out of order
within their instant (`_ordered`); that is a unit of its own.

Unlike the balance-chain rule this proves nothing beyond doubt, so a supported
result is only a candidate: nothing is adopted without a calibration entry of
exactly its unit (`calibration`). No cell value, heading text or model reply
leaves this module, only codes, positions, counts and digests.
"""
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, time
from decimal import Decimal
from hashlib import sha256
from itertools import groupby
import json
from operator import itemgetter
import re
import unicodedata
from typing import NamedTuple

from ... import balance_chain, import_balance_proof, table_amount_sign, table_financial, table_import
from . import calibration, claims, import_columns, import_identity, registry


CLAIM = "IMPORT-COLUMN-ASSESSED"
VERSION = "import-assessed-v3"
KIND = "assessed_column"
WHOLE, CHAIN, ORDERED = "whole_column", "chain_closed", "chain_ordered"
# ORDERED: rows of one instant printed in another order, and postings the file leaves out, break a true chain.
# It takes this many steps, this share of them closing, and no open step that another reading of its own cells
# or another column of the table closes (`_ordered`, `competition`): what stays open may only be a missing row.
_ORDERED_STEPS, _ORDERED_SHARE = 20, Decimal("0.9")
_SCALES = tuple(Decimal(10) ** n for n in (1, 2, 3, 4, 6, 8))
UNREADABLE = "assessed_region_unreadable"
SHAPE = "assessed_shape_refused"
RIVAL = "assessed_rival_open"
CHAIN_MISSING = "assessed_chain_missing"
CHAIN_BROKEN = "assessed_chain_broken"
FACTS_CHANGED = "assessed_facts_changed"
registry.register_reasons({UNREADABLE}, kind="unfinished")
registry.register_reasons({SHAPE, RIVAL, CHAIN_MISSING, CHAIN_BROKEN, FACTS_CHANGED}, kind="improvable")
_FACTS = ("column_fits", "chain_closes", "chain_orders", "rival_none", "rival_decided", "rival_identity", "rival_empty",
          "rival_other_use", "rival_misfit", "rival_chain_broken", "rival_chain_astray")
claims.register_kinds(_FACTS)

_MONEY = frozenset({"amount", "income_amt", "expense_amt", "balance"})
# Uses the balance equation reads. The others change no amount and no direction.
CHAINED = _MONEY | {"direction"}
_TEXT = frozenset({"summary", "channel"})
# Identity uses stay with the rules (import_queue.RULE_ONLY_FIELDS).
FIELDS = CHAINED | _TEXT | {"trade_time", "time_part", "currency", "trade_no"}
# Headings that state a subject other than this posting's text. Anything not
# listed here or recognised as another standard use stays a competitor.
_OTHER_SUBJECT = re.compile(
    r"(?:交易|开户|受理|经办|营业|所属|对方|对手|本方|业务|记账|发起|操作)*"
    r"(?:机构|网点|支行|分行|银行|开户行|行名|行号|联行号|柜员|柜员号|终端|终端号|地区|地区号|地址|国家|城市|省份|"
    r"IP|IP地址|MAC|MAC地址|设备号)(?:名称|代码|编号|号|编码)?", re.IGNORECASE)
_SERIAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]*")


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
    if field == "trade_no":
        # A posting number repeats on no other row of the region.
        return (len(set(cells)) == len(cells)
                and all(_SERIAL.fullmatch(text.strip()) and re.search(r"\d", text) for text in cells))
    # Free text: a column of nothing but numbers, dates, markers or currencies describes no posting.
    return not any(_carries(other, column, region, profile) for other in ("amount", "trade_time", "time_part",
                                                                         "direction", "currency"))


# What a channel's cells name: the way a posting was made, never whose it is.
_CHANNEL = re.compile(
    r"网银|網銀|网上|網上|手机|手機|掌上|柜[面台员]|櫃[面檯]|自助|终端|線上|线[上下]|电话|電話|短信|微信|支付宝|支付寶|财付通|云闪付|银联|網聯|网联"
    r"|快捷|二维码|扫码|超级网银|大额|小额|批量|代[收付发扣理]|直[连联]|核心|系统|渠道|通道|接口|客户端|小程序|前置|他行|跨行|本行|行内"
    r"|(?<![A-Za-z])(?:ATM|CRS|CDM|POS|EBANK|EPAY|APP|WEB|H5|API|WAP|VTM|STM|BEPS|HVPS|IBPS|NPS|TELLER|COUNTER|MOBILE|ONLINE|BRANCH|INTERNET)(?![A-Za-z])",
    re.IGNORECASE)
# What a remark adds to a channel (网银代发工资, 手机银行付货款).
_PURPOSE_WORD = re.compile("费|款|工资|薪|购|买|租|息|税|奖金|货|报销|退|备用金|红包|还[本贷]")
# What a teller or a system writes for a posting (现存, 转支, 电汇汇入, 销户), and a remark that names itself (用途:…).
_POSTING_WORD = re.compile(
    "现[存支取金]|[转轉][存支取出入账帐賬]|存[现現]|取[现現]|提[现現]|[汇匯]([入出划]|[款兑])|[来來往][账帐賬]|[开開销銷消][户戶]|定[转轉]活|活[转轉]定"
    "|[结結][清息算]|[扣划劃][款划劃收]|[贷貸]款|消[费費]|代[发發收付扣]|手[续續][费費]|工本[费費]|(?:用途|附言|[备備]注|摘要)[:：]")
# The first three digits of a bank's twelve-digit number in the national payment system.
_BANK_NUMBER = re.compile(r"(?:00[1-9]|01[1]|10[2-9]|20[1-3]|30[1-9]|31[0-9]|32[0-9]|40[1-3]|50[1-9]|[5-7][0-9]{2}|78[0-9]|90[1-9])[0-9]{9}")
# The end of an organisation's name, which can hold any word of business before it (合成消费金融有限公司).
_ORGANISATION = re.compile(
    r"(?:公司|集团|集團|银行|銀行|支行|分行|营业部|合作社|信用社|联社|中心|商行|商店|商场|超市|酒店|饭店|餐厅|药房|医院|学校|大学|学院|幼儿园"
    r"|委员会|管理局|财政局|税务局|事务所|经营部|门市部?|工作室|工厂|个体户|[一-鿿]{2}[厂店部局院所社户])(?:[(（].*[)）])?$")


def _account_like(text):
    digits = re.sub(r"[\s\-*]", "", text)
    return bool(re.fullmatch(r"(?:SYN)?[0-9]{8,32}|[0-9]{4,}\*+[0-9]{2,}", digits, re.IGNORECASE)) or "*" in text and digits.isdigit()


def _own_content(field, column, region):
    """Whether the cells of a text or serial column say its use themselves, rather than fit it for want of anything
    that says otherwise. A heading that hints at a remark, a channel or a serial can stand over an account, a party's
    name, a day or another use's text; those are refused, as is a column whose cells show nothing either way."""
    from . import import_proofs

    cells = [unicodedata.normalize("NFKC", str(text)).strip() for text in _written(region.cells.get(column, ()))]
    if field in _TEXT:
        # The same words as a column of the parties is that column's copy.
        parties = {str(text).strip() for n, role in region.decided.items() if n != column and role in import_identity.ROLES
                   for text in _written(region.cells.get(n, ()))}
        def told(text):
            # 手机银行 and 网上银行 are channels, 合成银行 is a party.
            named = re.sub("(?:手机|手機|网上|網上|电话|電話|掌上|移动|移動|电子|電子|微信|企业|個人|个人)[银銀]行", "网银", text)
            if text in parties or _account_like(text) or _ORGANISATION.search(named):
                return False
            if field == "channel":
                return bool(_CHANNEL.search(text) or re.search("(?:移动|移動|电子|電子)[银銀]行", text)) and not _PURPOSE_WORD.search(text)
            return bool(import_proofs._purpose(text) or import_proofs._DESCRIPTION.search(text) or _POSTING_WORD.search(text)
                        or table_amount_sign.action(text) or table_amount_sign.refund(text) or table_amount_sign.reversal(text))
        # A channel's words turn up in a remark too (网银转账): there every cell must name one, and few differ.
        said = sum(map(told, cells))
        if field == "channel":
            return said == len(cells) and (len(cells) < 8 or len(set(cells)) * 2 <= len(cells))
        return said * 2 >= len(cells)
    if field == "trade_no":
        if any(table_import._time(text) is not None for text in cells):
            return False
        days = [n for n, role in region.decided.items() if role == "trade_time"]
        stamps = [table_import._time(text) if text else None for text in region.cells.get(days[0], ())] if len(days) == 1 else []
        dated = sum(any(day.strftime(form) in str(text) for form in ("%Y%m%d", "%y%m%d"))
                    for text, day in zip(region.cells[column], stamps) if text and str(text).strip() and day is not None)
        if dated * 2 > len(cells):
            return True  # the number carries its row's own day
        widths = {len(text) for text in cells}
        if (len(cells) >= 3 and {"self_account", "counter_account"} <= {role for n, role in region.decided.items() if n != column}
                and max(widths) - min(widths) <= 1 and (max(widths) <= 12 and min(widths) >= 6 or min(widths) >= 23)
                and all(re.fullmatch("[0-9A-Za-z]+", text) and sum(map(str.isdigit, text)) * 2 > len(text) for text in cells)
                and not any(_BANK_NUMBER.fullmatch(text) or re.fullmatch("1[3-9][0-9]{9}", text) for text in cells)):
            # Both parties' accounts stand in columns of their own, and none of these is a bank's or a telephone's number.
            return True
        if sum(map(_account_like, cells)) * 2 >= len(cells):
            # Digits alone may be the other party's account: only a run of numbers is told from it.
            if len(cells) < 5 or len({len(text) for text in cells}) != 1 or not all(text.isdigit() for text in cells):
                return False
            steps = [int(b) - int(a) for a, b in zip(cells, cells[1:])]
            return all(step > 0 for step in steps) or all(step < 0 for step in steps)
        # N0001, N0002: one make throughout. Codes of a party (a member's name, a wallet) come in every make.
        makes = {re.sub("[0-9]", "9", text) for text in cells}
        return len(cells[0]) >= 4 and (len(makes) == 1 or min(map(len, cells)) >= 20 and len({len(text) for text in cells}) == 1)
    return True


def _drops_a_clock(field, column, region):
    """Whether these are bare dates while another open column writes the time of day, if not in every row."""
    if field != "trade_time" or "time_part" in region.decided.values():
        return False
    from ... import table_time_columns
    kind = table_time_columns.written_kind
    return kind(region.cells[column]) == "date" and any(
        kind(_written(cells)) in ("clock", "stamp") and len(_written(cells)) * 2 >= len(cells) for n, cells in region.cells.items()
        if n != column and n not in region.decided and not table_time_columns.OTHER_TIME.search(region.headings.get(n, "")))


def _roles(region):
    """{field: column} of the uses the rules gave to exactly one column."""
    given = list(region.decided.values())
    return {role: n for n, role in region.decided.items() if given.count(role) == 1}


def _read_chain(region, roles):
    """(combination, balance column, [rows of one account and currency, ...]) of the balance equation, or None."""
    balance = roles.get("balance")
    amount, income, expense = (roles.get(name) for name in ("amount", "income_amt", "expense_amt"))
    if balance is None or (amount is None) == (income is None or expense is None):
        return None
    if amount is not None and "direction" not in roles and not any(
            str(text).strip().startswith("-") for text in _written(region.cells[amount])):
        # An unsigned amount without a direction column names no movement.
        return None
    combination = import_balance_proof.Combination(
        amount, *((income, expense) if amount is None else (None, None)), balance,
        roles.get("direction") if amount is not None else None)
    # Two columns may both state the own account; each of them keeps its rows apart.
    keys = sorted({roles[name] for name in ("self_account", "currency") if name in roles}
                  | {n for n, role in region.decided.items() if role in ("self_account", "currency") and n not in roles.values()})
    groups = {}
    for index in range(len(region.rows)):
        row = {None: index, **{column: texts[index] for column, texts in region.cells.items()}}
        groups.setdefault(tuple(row.get(key) for key in keys), []).append(row)
    return combination, balance, list(groups.values())


def _stamps(region, roles):
    """The time of each row over the region's time columns, a bare date with the clock beside it; None where
    no column states one, and None in a row whose times cannot be read or disagree."""
    columns = sorted({n for n, role in region.decided.items() if role in ("trade_time", "time_part") and n not in roles.values()}
                     | {roles[name] for name in ("trade_time", "time_part") if name in roles})
    if not columns:
        return None
    found = []
    for texts in zip(*(region.cells[n] for n in columns)):
        days, clocks = set(), set()
        for text in texts:
            text = str(text or "").strip()
            if (clock := table_financial.clock(text)) is not None:
                clocks.add(clock)
            elif (stamp := table_import._time(text) if text else None) is None:
                days.add(None)
            else:
                days.add(stamp.date())
                if not table_import._date_only(text):
                    clocks.add(stamp.time())
        day = days.pop() if len(days) == 1 else None
        found.append(None if day is None or len(clocks) > 1 else datetime.combine(day, *(clocks or {time()})))
    return found


def _ordered(region, roles):
    """(steps, closing rows, open rows, contradicted rows) of the balance equation where the rows of one instant may stand in any order.

    A row closes when the balance before it is the balance another row of the same instant leaves, or what the
    instant before left; every balance serves one row. A row left open is contradicted where it would close with
    the opposite sign, on another scale (元 for 万元) or with its balance on the other side of zero. The instants
    follow the clock, or the rows where none is read. None where a row states no balance, no movement or no time."""
    from . import import_queue

    if (read := _read_chain(region, roles)) is None:
        return None
    combination, balance, groups = read
    stamps = _stamps(region, roles)
    totals = []
    for rows in groups:
        entries = []
        for row in rows:
            index = row[None]
            movement = import_balance_proof._movement(row, combination, import_queue._chain_money, import_queue._chain_flag)
            after = import_queue._chain_money(row.get(balance))
            stamp = index if stamps is None else stamps[index]
            if movement is None or after is None or stamp is None:
                return None
            entries.append((stamp, after - movement, after, movement, index))
        if len(entries) < 2:
            continue
        entries.sort(key=itemgetter(0))
        ways = []
        for forward in (True, False) if stamps is None else (True,):
            closing, astray, against, still = set(), set(), set(), 0
            carried = Counter()
            for _stamp, block in groupby(entries if forward else entries[::-1], key=itemgetter(0)):
                block = list(block)
                # An amount of 0 beside a balance that stands still proves nothing; beside one that moved it is a break.
                paid = [entry for entry in block if entry[3]]
                stands = {entry[2] for entry in paid} | set(carried)
                loose = [entry for entry in block if not entry[3] and entry[2] not in stands]
                if loose and not carried and all(entry[1] in stands or entry[1] in {zero[2] for zero in loose} for entry in paid):
                    # One balance of the first instant may be the one the ledger opens with, where no posting starts from another.
                    loose = [entry for entry in loose if entry[2] != loose[0][2]]
                moved = {entry[4] for entry in loose}
                astray |= moved
                still += len(block) - len(paid) - len(moved)
                block = [entry for entry in block if entry[3] or entry[4] in moved or not carried and not paid]
                left = Counter(entry[2] for entry in block)
                open_rows = []
                for _s, before, after, movement, index in block:
                    if not movement:
                        continue
                    if left[before] > (before == after):
                        left[before] -= 1
                        closing.add(index)
                    else:
                        open_rows.append((after, movement, index))
                started = bool(carried)
                for after, movement, index in open_rows:
                    if carried[after - movement] > 0:
                        carried[after - movement] -= 1
                        closing.add(index)
                        continue
                    # The very first posting has nothing before it.
                    others = [after + movement, -after - movement, *(after - movement * scale for scale in _SCALES),
                              *(after - movement / scale for scale in _SCALES)]
                    if started or len(block) > 1:
                        astray.add(index)
                    if any(carried[before] > 0 or left[before] > (before == after) for before in others):
                        against.add(index)
                carried = +left or carried
            ways.append((len(entries) - 1 - still, closing, astray, against))
        totals.append(max(ways, key=lambda way: len(way[1])))
    if not totals:
        return None
    steps, *rows = zip(*totals)
    return sum(steps), *(frozenset().union(*parts) for parts in rows)


def _closes_ordered(read):
    """Whether what `_ordered` counted proves the columns read together."""
    return (read is not None and read[0] >= _ORDERED_STEPS and not read[3]
            and len(read[1]) >= _ORDERED_SHARE * read[0])


def _chain(region, roles):
    """(steps, closes) of the balance equation under `roles` {field: column}.

    `closes` is True where every step closes one way in every segment and at
    least one can be computed, False where a written step contradicts the
    reading, None where the equation cannot be read: no balance, a row without
    a movement, no direction, or an order the steps or the clock leave open.
    None never excludes a competitor."""
    from . import import_queue

    if (chain := _read_chain(region, roles)) is None:
        return 0, None
    combination, balance, groups = chain
    clock = roles.get("trade_time")
    steps, orders, unread = 0, set(), False
    for rows in groups:
        entries, carried = [], Decimal(0)
        for row in rows:
            movement = import_balance_proof._movement(row, combination, import_queue._chain_money, import_queue._chain_flag)
            if movement is None:
                return 0, None
            carried += movement
            if (written := import_queue._chain_money(row.get(balance))) is not None:
                entries.append(balance_chain.Entry(written, (carried,)))
                carried = Decimal(0)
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


def _fills_a_zero(region, column, rival, rows):
    """Whether on one of ``rows`` the asked column writes 0 and the other one an amount."""
    from . import import_queue
    money = import_queue._chain_money
    return any(money(region.cells[column][row]) == 0 and money(region.cells.get(rival, {row: ""})[row]) for row in rows)


def competition(region, field, column, profile, *, ordered=None):
    """Every other physical column of the region: (column, exclusion fact or None), in column order.

    The set is complete by construction: it is the region's own columns less
    the asked one. A column is removed only by what the rules already decided,
    by its content, by a heading naming another subject, or by a balance chain
    it breaks. An unfamiliar heading over fitting content stays open.
    `ordered`: the rows the asked column itself leaves open where it closes only as
    `_ordered` reads it. No column goes that closes one of those rows, or writes an amount where the asked one writes 0, and a
    money column goes only where fewer than half of its own steps close so."""
    from . import import_proofs, import_queue

    roles = _roles(region)
    found = []
    for n in sorted({*region.headings, *region.cells} - {column}):
        heading, cells = region.headings.get(n, ""), region.cells.get(n, ())
        written, name = len(_written(cells)), table_import._norm(heading)
        numbers, read = {"written": written}, [n, heading, list(cells)]
        kind = None
        if ordered and n not in roles.values() and written and (
                other := _ordered(region, {**roles, field: n})) is not None and other[1] & ordered:
            # Whatever its heading says, it closes a step the asked column leaves open.
            pass
        elif ordered and field in _MONEY and n not in region.decided and _fills_a_zero(region, column, n, ordered):
            pass
        elif n in region.decided:
            kind, read = "rival_decided", [n, region.decided[n]]
        elif import_queue._private_identity(heading):
            kind = "rival_identity"
        elif not written:
            kind = "rival_empty"
        elif field == "balance" and import_queue._NOT_BOOK_BALANCE.search(heading):
            kind = "rival_other_use"
        elif not _carries(field, n, region, profile):
            kind = "rival_misfit"
        elif (uses := import_queue._column_roles(heading, profile)) and field not in uses:
            kind = "rival_other_use"
        elif field in _TEXT and (import_queue._OTHER_NOTE.fullmatch(name) or _OTHER_SUBJECT.fullmatch(name)
                                 or import_proofs._NUMBERED_ROLE.fullmatch(name)):
            kind = "rival_other_use"
        elif field in CHAINED:
            steps, closes = _chain(region, {**roles, field: n})
            if ordered is not None:
                if ((read := _ordered(region, {**roles, field: n})) is not None and len(read[1]) * 2 < read[0]):
                    kind, numbers = "rival_chain_astray", {**numbers, "steps": read[0], "closing": len(read[1])}
                    read = [n, heading, list(cells)]
            elif closes is False:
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
    if (not fits or not _carries(field, column, region, profile) or not _own_content(field, column, region)
            or _drops_a_clock(field, column, region)
            or field == "balance" and import_queue._NOT_BOOK_BALANCE.search(region.headings.get(column, ""))
            # A posting has a time and an amount on every row; an empty one is not this column's use.
            or field in {"amount", "trade_time", "direction"} and len(_written(cells)) != len(cells)):
        return refused("refuted", SHAPE)
    facts = [_fact("column_fits", region, column, {"rows": len(cells), "written": len(_written(cells))},
                   [column, region.headings.get(column, ""), list(cells)])]
    path, ordered = WHOLE, None
    if field in CHAINED:
        roles = {**_roles(region), field: column}
        steps, closes = _chain(region, roles)
        if not closes and _closes_ordered(counted := _ordered(region, roles)):
            facts.append(_fact("chain_orders", region, column, {"steps": counted[0], "closing": len(counted[1])}, sorted(roles.items())))
            path, ordered = ORDERED, counted[2]
        elif not closes:
            return refused("refuted" if closes is False else "insufficient",
                           CHAIN_BROKEN if closes is False else CHAIN_MISSING, facts=tuple(facts))
        else:
            facts.append(_fact("chain_closes", region, column, {"steps": steps}, sorted(roles.items())))
            path = CHAIN
    rivals = competition(region, field, column, profile, ordered=ordered)
    scope = _digest([VERSION, region.member_path, region.header_row, list(region.rows), field, column,
                     [[n, fact.kind if fact else None, fact.digest if fact else None] for n, fact in rivals],
                     [fact.digest for fact in facts]])
    if not rivals:
        facts.append(_fact("rival_none", region, column, {"columns": 0}, []))
    exclusions = tuple(claims.Exclusion(f"column:{n}", fact) for n, fact in rivals)
    if any(fact is None for _n, fact in rivals):
        return refused("insufficient", RIVAL, facts=tuple(facts), exclusions=exclusions, scope_digest=scope)
    return claims.checked(claims.Verified("supported", CLAIM, f"{field}__{path}", None, tuple(facts), exclusions, scope))


class Base(NamedTuple):
    """The rows a preview already accepts and what they state, to be kept by any column it gains."""
    # {member path: [[first row, last row], ...]}
    rows: Mapping
    accepted: int
    digest: str


_CORE = ("currency", "payer_account", "payee_account", "payer_name", "payee_name", "self_account", "self_name")


def _core(plan):
    """{(member, source row): the posting's day, money and parties} of the accepted records."""
    by_record = {row["_source_row"]: row for row in plan["rows"]}
    found = {}
    for record in plan["records"]:
        row = by_record.get(record["record_no"]) if record["disposition"] == "accepted" else None
        if row is not None:
            found[record["member_path"], record["source_row"]] = _digest([
                row["trade_time"].date().isoformat(), str(row["amount"]), *(str(row.get(name) or "") for name in _CORE)])
    return found


def base(plan):
    core = _core(plan)
    ranges = {}
    for member, row in sorted(core):
        spans = ranges.setdefault(member, [])
        if spans and spans[-1][1] == row - 1:
            spans[-1][1] = row
        else:
            spans.append([row, row])
    return Base(ranges, len(core), _digest([[member, row, core[member, row]] for member, row in sorted(core)]))


def keeps(before, plan, fields):
    """Whether `plan`, read with the assessed `fields`, still states everything `before` accepted.
    Only a use the balance equation reads, a time or a currency can make further rows readable."""
    core = _core(plan)
    kept = [(member, row) for member, spans in sorted(before["rows"].items())
            for first, last in spans for row in range(first, last + 1)]
    if len(kept) != before["accepted"] or any(key not in core for key in kept):
        return False
    if not (CHAINED | {"trade_time", "currency"}).intersection(fields) and len(core) != len(kept):
        return False
    return _digest([[member, row, core[member, row]] for member, row in kept]) == before["digest"]


def question(narrowed):
    """The question version a unit is calibrated under: packet, options and this check."""
    asked = import_columns.SCOPED_QUESTION_VERSION if narrowed else import_columns.COLUMN_VERSION
    return f"{import_columns.COLUMN_VERSION}|{asked}|{VERSION}"


def trial(case_id, import_id, revision, scope, field, column):
    """Read the whole original twice through the ordinary parser, without and with this column.

    Returns the rows the preview accepts (`Base`, to be kept again when the
    choice is frozen and when it is written), FACTS_CHANGED where the column
    would alter one of them, or None when the preview moved on. Never called
    under the database lock: each read can take as long as the preview's."""
    from ..cases import ServiceError
    from .. import import_column_decision as decisions, import_column_values, imports
    from . import import_queue

    current = import_queue._current(case_id, import_id, revision)
    if current is None or current[0]["sha256"] != scope["source_sha256"]:
        return None
    session = current[0]
    request, profile = json.loads(session["request_json"] or "{}"), imports._table_profile(session)
    earlier = decisions.frozen(request)

    def read(chosen, use):
        # The plan's rows are staged on disk and readable only until it is closed.
        parsed = import_column_values._plan(session, {
            **request, decisions.KEY: {**(request.get(decisions.KEY) or {}), "decisions": chosen}}, profile)
        try:
            return use(parsed[0].attrs["table_plan"])
        finally:
            imports._close_staging(parsed)

    try:
        before = read(earlier, base)
        kept = read([*earlier, {"member_path": scope["member_path"], "header_row": scope["header_row"],
                                "field": field, "column": column, "basis": decisions.CONFIRMED}],
                    lambda plan: keeps(before._asdict(), plan, {field}))
    except (ServiceError, table_import.TableImportError):
        return FACTS_CHANGED if import_queue._current(case_id, import_id, revision) else None
    if import_queue._current(case_id, import_id, revision) is None:
        return None
    return before if kept else FACTS_CHANGED


def proof(check, before, entry):
    """What a staged choice carries of its check: codes, column numbers, row spans, counts and digests."""
    return {"kind": KIND, "version": VERSION, "level": "assessed", "claim": check.claim, "path": check.path,
            "scope_digest": check.scope_digest, "base": before._asdict(),
            "facts": [{"kind": fact.kind, "places": [list(place) for place in fact.places],
                       "numbers": dict(fact.numbers), "sha256": fact.digest} for fact in check.facts],
            "excluded": {item.rival: item.fact.kind for item in check.exclusions},
            "calibration_sha256": _digest(list(entry))}


def unit_entry(staged):
    """The calibration entry a staged choice was admitted under, if it still stands."""
    held, gate = staged.get("proof") or {}, staged.get("gate") or {}
    if held.get("kind") != KIND or held.get("version") != VERSION or held.get("claim") != CLAIM:
        return None
    entry = calibration.lookup("import", CLAIM, held.get("path"), gate.get("unit_question"), gate.get("unit_model"))
    if entry is None or entry.action != "write" or held.get("calibration_sha256") != _digest(list(entry)):
        return None
    return entry
