"""What a bank's query feedback states about its own limit: the answer covers only part of what was asked.

Such a row (查询反馈结果原因：查询超限，只查询20230101至20231231的数据) is no posting. It says for certain that a
ledger in this file is incomplete, which no count of rows can (`services/export_limits.py` reads both, apart).
"""
import datetime as dt
import json
import re

DETAIL_FIELD = "feedback_limit"
# How a row without a posting is read: as feedback, or, short and last in its table, as its closing note.
REASONS = ("feedback_only", "footer_note")
_MAX_REASON, _MAX_NUMBER = 80, 64
_FIELDS = ("account", "card", "from", "reason", "to")
_NEAR = r"[^，,；;。！!？?\n]"
# The same, up to a word that names a limit of the account.
_ASKED = r"(?:(?!限额|转账|金额|累计)[^，,；;。！!？?\n])"
# A limit of the query itself: what was asked, the period, or the number of rows. A limit of the account's own
# (单日累计超限, 账号位数超出范围) says nothing about the ledger.
_STATED = re.compile(
    r"查询(?:交易|明细|结果|数据|记录|时间|日期|区间|跨度|条数|笔数|行数|的|\s){0,6}超限"
    rf"|(?:时间|日期|查询)范围{_NEAR}{{0,6}}(?:超限|超出|超过)"
    rf"|(?:条数|(?:返回|反馈|导出|明细|记录)(?:交易)?笔数|行数|记录数){_NEAR}{{0,4}}(?:超限|超出|超过)"
    rf"|(?:查询|返回|反馈|导出|结果|明细|记录){_ASKED}{{0,8}}(?:超出|超过){_ASKED}{{0,6}}?(?:上限|限制|\d{{1,12}}\s{{0,4}}[条笔行])")
_DENIED = re.compile(rf"(?:未|没|不|无|是否|有无|如|若){_NEAR}{{0,6}}(?:超限|超出|超过)"
                     r"|(?:超限|超出|超过)\s*[:：=]?\s*(?:否|无|没有|未|不|0|no\b|n\b|false)", re.I)
_DAY = r"(\d{4})\s*[-/.年]?\s*(\d{1,2})\s*[-/.月]?\s*(\d{1,2})\s*日?(?:\s*\d{1,2}[:：]\d{2}(?:[:：]\d{2})?)?"
_SPAN = re.compile(rf"(?<!\d){_DAY}\s*(?:至|到|-|—|~|～)+\s*{_DAY}(?!\d)")


def _limit(text):
    return _STATED.search(_DENIED.sub(lambda match: "。" * len(match[0]), text))


# Whole answers of a query. No word of a list begins with, or is made of, others of it: a long text is read once.
_WHOSE = r"(?:该|此|本|所查|查询|当前|指定|交易|账户|帐户|账号|帐号|账卡号|卡号|卡|客户|证件号码|证件号|证件|时间段|时间|时段|期间|区间|日期|条件|范围|内|下|在|中|的)*"
_WHAT = r"(?:相关|有关|符合|满足|对应|任何|此|该|的|条件|查询结果|交易|账户|帐户|账号|帐号|卡号|明细|流水|记录|数据|结果|信息|客户)*"
_NOTHING = re.compile(rf"{_WHOSE}(?:成功|完成|结果)?(?:无|没有|未查询到|未查到|未查找到|未找到|未检索到|未发生|查无|(?<=查询)不到|查不到)(?=.){_WHAT}|{_WHOSE}不存在")
_FAILED = re.compile(r"(?:交易|查询|请求|调用|反馈|返回)+失败(?:[:：].*)?")
# Words that may mean a part of the rows.
_PART = re.compile(r"[部仅只超限截缺漏余页条笔批第近]|分段|过多|过大|不全|不完整|不齐|未全|中断|还有|其他|历史|柜台|最后")
_MAX_ANSWER = 120


def answer(text):
    """What the bank says of a whole query: "nothing" found, or that it "failed", which gave no rows either but may
    have been about another card of the same account. None for any other wording: it may stand for rows left out."""
    text = re.sub(r"[\s。.!！,，;；]", "", text)
    if len(text) > _MAX_ANSWER or _PART.search(text):
        return None
    if _NOTHING.fullmatch(text):
        return "nothing"
    # 交易失败 alone, or for want of money, tells of a payment.
    return "failed" if ("查询" in text or "调用" in text) and _FAILED.fullmatch(text) else None


def stated(text):
    return _limit(text) is not None


def _span(text):
    """The period the bank says it did answer for, as ISO days, or two blanks."""
    found = _SPAN.search(text)
    try:
        start, end = (dt.date(*map(int, found.groups()[at:at + 3])) for at in (0, 3))
    except (AttributeError, ValueError):
        return "", ""
    return (start.isoformat(), end.isoformat()) if start <= end else ("", "")


def detail(reasons, account, card):
    """The row detail for a feedback row whose reason states a limit, or None."""
    for text in reasons:
        if (found := _limit(text)) is None:
            continue
        start, end = _span(text)
        # Of a long text the part that says it, so that what is stored still does.
        reason = next((part for part in (text, text[found.start():found.start() + _MAX_REASON], found[0])
                       if len(part) <= _MAX_REASON and stated(part)), None)
        if reason is None:
            continue
        account, card = (number if len(number) <= _MAX_NUMBER else "" for number in (account, card))
        return json.dumps(dict(zip(_FIELDS, (account, card, start, reason, end))), ensure_ascii=False,
                          sort_keys=True, separators=(",", ":"))
    return None


def read(value):
    """The stored detail as a dict, or None where it is not one ``detail`` writes."""
    try:
        found = json.loads(value)
    except (TypeError, ValueError):
        return None
    if (not isinstance(found, dict) or tuple(sorted(found)) != _FIELDS
            or any(not isinstance(text, str) for text in found.values())
            or len(found["reason"]) > _MAX_REASON or not stated(found["reason"])
            or max(len(found["account"]), len(found["card"])) > _MAX_NUMBER):
        return None
    if found["from"] or found["to"]:
        try:
            if dt.date.fromisoformat(found["from"]) > dt.date.fromisoformat(found["to"]):
                return None
        except ValueError:
            return None
    return found
