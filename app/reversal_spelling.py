"""One spelling for the words that say a payment was taken back.

Banks write 撤销 as 撤消, 撤銷 or, of an order, 撤单, 冲正 as 沖正 or 衝正, 冲销 as 冲消 or 沖銷, 抹账 as 抹帐, 抹賬 or 抹帳 and 红冲 as 紅沖. A list
that lacks one of them counts the payment and its reversal, both, without a word. No list spells them out by itself:

``read``: what a rule of the import looks at. A reading made before table-structure-reading-v25 sees the text as written,
so that it is repeated as it was.
``plain``: the same for a rule that decides now, whatever reading the row came from.
``pattern``: a regular expression whose words are found in every spelling, for a rule that also reports where or what it found.

Each letter becomes one letter, so a place found in the result is the same place in the source, whose text nobody changes.
"""
from __future__ import annotations

import re

from . import table_structure_reading

_LETTERS = str.maketrans("沖衝銷紅賬帳帐", "冲冲销红账账账")
# 消 is the 销 of 撤销 and 冲销; in 冲消费 it begins the next word, unless a charge is written off (冲消费用).
# An order called off and paid back (撤单退款) is a payment of its own, as every 退款 is (ruling of 2026-12-29).
_ORDER = "[单單](?!位|\\s*[退返])"
_MISWRITTEN = re.compile(rf"(?<=撤)(\s*)消|(?<=冲)(\s*)消(?!费(?!用)|費(?!用))|(?<=撤){_ORDER}")
_ANY = re.compile("[沖衝銷紅賬帳帐消]|撤[单單]")
# The canonical words, each with every writing of it. ``pattern`` puts them in for the word.
SPELLINGS = {"撤销": f"撤(?:[销銷消]|{_ORDER})", "冲销": "[冲沖衝](?:[销銷]|消(?!费(?!用)|費(?!用)))", "冲正": "[冲沖衝]正", "冲账": "[冲沖衝][账帐賬帳]",
             "抹账": "抹[账帐賬帳]", "冲回": "[冲沖衝]回", "冲抵": "[冲沖衝]抵", "红冲": "[红紅][冲沖衝]", "冲红": "[冲沖衝][红紅]"}
_WORD = re.compile("|".join(SPELLINGS))


def plain(text):
    """``text`` with these words in their one spelling, letter for letter."""
    if not text or not _ANY.search(text):
        return text or ""
    return _MISWRITTEN.sub(lambda found: (found[1] or found[2] or "") + "销", text.translate(_LETTERS))


def read(text):
    """``plain`` for the import, and the text as it is for a reading that did not know the spellings."""
    return plain(text) if table_structure_reading.reversal_words() else text or ""


def pattern(expression):
    """A regular expression that finds each of its reversal words in every spelling. No word may stand in a set ([...])."""
    return _WORD.sub(lambda found: SPELLINGS[found[0]], expression)
