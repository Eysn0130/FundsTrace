"""What a bank's query feedback states about its own limit: the answer covers only part of what was asked.

Such a row (查询反馈结果原因：查询时间范围超限) is no posting. It says for certain that the account's ledger in
this file is incomplete, which no count of rows can (`services/export_limits.py` reads both, apart).
"""
import json
import re

DETAIL_FIELD = "feedback_limit"
# How a row without a posting is read: as feedback, or, short and last in its table, as its closing note.
REASONS = ("feedback_only", "footer_note")
_MAX_REASON, _MAX_NUMBER = 80, 64
_STATED = re.compile(r"超限|超(?:出|过).{0,16}?(?:范围|上限|限制|最大|条数|笔数|行数)")
_DENIED = re.compile(r"(?:未|没有|没|不|无)(?:超限|超出|超过)")


def stated(text):
    return bool(_STATED.search(_DENIED.sub("", text)))


def detail(reasons, account, card):
    """The row detail for a feedback row whose reason states a limit, or None. Cell texts as written."""
    reason = next((text for text in reasons if stated(text)), None)
    if reason is None:
        return None
    account, card = (number if len(number) <= _MAX_NUMBER else "" for number in (account, card))
    return json.dumps({"account": account, "card": card, "reason": reason[:_MAX_REASON]}, ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"))


def read(value):
    """The stored detail as a dict, or None where it is not one ``detail`` writes."""
    try:
        found = json.loads(value)
    except (TypeError, ValueError):
        return None
    if (not isinstance(found, dict) or set(found) != {"account", "card", "reason"}
            or any(not isinstance(text, str) for text in found.values())
            or len(found["reason"]) > _MAX_REASON or max(len(found["account"]), len(found["card"])) > _MAX_NUMBER or not stated(found["reason"])):
        return None
    return found
