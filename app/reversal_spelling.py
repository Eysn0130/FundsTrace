"""Comparison spellings for reversal words. Never substitute these in source evidence.

read follows the frozen import. plain and pattern are for decisions made
today. Both text functions preserve the positions of all characters.
"""
import re

from . import table_structure_reading

# 消 begins 消费 in 冲消费积分, but 冲消费用 writes off a charge. 撤单退款
# describes a new payment. Neither it nor 撤单位账户 states a reversal.
SPELLINGS = {
    "撤销": r"撤\s*(?:[销銷消]|[单單](?!\s*[位退返]))",
    "冲销": r"[冲沖衝]\s*(?:[销銷]|消(?!\s*[费費](?!\s*用)))",
    "冲正": r"[冲沖衝]\s*正",
    "冲账": r"[冲沖衝]\s*[账帐賬帳]",
    "抹账": r"抹\s*[账帐賬帳]",
    "冲回": r"[冲沖衝]\s*回",
    "冲抵": r"[冲沖衝]\s*抵",
    "红冲": r"[红紅]\s*[冲沖衝]",
    "冲红": r"[冲沖衝]\s*[红紅]",
}
# A whole adjustment label can justify asking about a payment, never
# reversing one. Keep these out of SPELLINGS and the status/mark grammar.
# In particular 冲借款, 调账户, 未調賬 and 调账手续费 describe other things.
ADJUSTMENTS = frozenset((
    "冲借", "冲贷", "冲借方", "冲贷方", "沖借", "沖貸", "沖借方", "沖貸方",
    "冲抵", "沖抵", "衝抵", "账务调整", "帐务调整", "帳務調整", "賬務調整", "调账", "调帐", "調帳", "調賬",
))
_TRANSFER = frozenset(("转账", "转帐", "轉帳", "轉賬", "网银", "手机银行", "柜面", "柜台"))
_WORD = re.compile("|".join(SPELLINGS))
_ALIAS = re.compile("[沖衝銷紅賬帳帐消单單]")
_LETTERS = str.maketrans("沖衝銷紅賬帳帐消单單", "冲冲销红账账账销销销")
_WRITTEN = re.compile("|".join(SPELLINGS.values()))


def adjustment(text):
    """Return the literal label. A separate transfer or channel cell may
    accompany it. A denial, a fee or a different purpose cannot qualify."""
    if text in ADJUSTMENTS:
        return text
    if "；" in text and any(c in text for c in "冲沖调調"):
        cells = set(text.split("；")) - _TRANSFER
        if len(cells) == 1 and cells <= ADJUSTMENTS:
            return cells.pop()
    return None


def plain(text):
    """Fold only the recognized words, leaving other uses of their letters alone."""
    if not text or not _ALIAS.search(text):
        return text or ""
    return _WRITTEN.sub(lambda match: match[0].translate(_LETTERS), text)


def read(text):
    """Use the spelling in force even when a fixed bank layout pauses heading inference."""
    return plain(text) if table_structure_reading.reversal_words() else text or ""


def pattern(expression):
    """Expand canonical words in a regex, outside character classes."""
    return _WORD.sub(lambda match: SPELLINGS[match[0]], expression)


_GAP = re.compile(r"\s")


def words(text, *, later=False):
    """For grammar only, close a gap inside a word, never between unrelated cells."""
    if not (later or table_structure_reading.reversal_words()):
        return text or ""
    if text and _GAP.search(text):
        return _WRITTEN.sub(lambda match: (match[0][0] + match[0][-1]).translate(_LETTERS), text)
    return plain(text)
