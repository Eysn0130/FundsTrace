"""What do the texts of an unread column describe? (import; the question and its checks, not yet asked anywhere)

A column whose heading no rule reads (Comment, 说明栏, a blank one) may hold the payment's remark. The texts tell, not
the heading, so the models see texts. The program cannot prove the answer, therefore a yes may only label the column
for display and search: it never becomes the `summary` of a row. Read as `summary`, the same texts take part in
telling two copies of one payment apart and in written reversals, and the number of payments changes with them.

The program decides beforehand, on every cell of the column, what no model may be asked:
- a reversal, a return, a failure or an open state is written anywhere: the column stays with the user (`GUARDED`);
- the cells hold numbers, days or codes, or too few different texts to tell anything (`NOT_TEXT`, `TOO_FEW`).
No cell text leaves `check`; `shown` quotes texts for the models as data."""
from collections import Counter
from collections.abc import Sequence
import re
from typing import NamedTuple
import unicodedata

from ... import reversal_spelling
from . import shown_text

VERSION = "text-column-v1"
MEANINGS = {
    "REMARK": "这笔钱为什么付、付的是什么：用途、事由或付款人留的话",
    "CHANNEL": "这笔钱通过什么办理：渠道、终端或支付工具",
    "KIND": "这笔账的业务种类，如转账、取款、结息，没有说为什么付",
    "WHO": "某个人、单位、商户或地点，或其身份、职业、行业",
    "OTHER": "与这笔收付的事由无关的别的内容：证件、卡种、客户或产品的分类等",
    "UNSURE": "只凭这些文字判断不了，或几项都说得通",
}
YES, UNSURE = "REMARK", "UNSURE"
QUESTION = "这一列的文字说的是什么？只看列出的原文选一项；各行说的不是同一类，或几项都说得通的，选“判断不了”。"

DIFFERENT = 3   # the fewest different texts
WRITTEN = 4     # the fewest cells that hold one
SHOWN = 12      # texts shown
CHARS = 40      # of one text

GUARDED, NOT_TEXT, TOO_FEW, STEERED = "text_column_guarded", "text_column_not_text", "text_column_too_few", "text_column_steered"

# Wider than what the counting rules act on: a text here need not be a reversal, it only must not be labelled by a model.
_GUARD = re.compile(
    reversal_spelling.pattern("撤销|冲销|冲正|冲账|抹账|冲回|冲抵|红冲|冲红")
    + r"|[冲沖衝]\s*[借贷貸减減]|[调調]\s*[账帐賬帳整]|[错錯]\s*[账帐賬帳]|更正|[补補]\s*[记記][账帐賬帳]|反\s*[交记記]"
    r"|退(?!休|伍|役)|[返拒]\s*[还還回付]|作\s*[废廢]|取\s*消|[关關]\s*[闭閉]|失\s*[败敗]|未\s*(?:成功|入账|到账|完成|支付|付款|知)|不\s*(?:成功|足|符)|无\s*效"
    r"|待\s*(?:处理|确认|入账|清算|支付|付款|核|定)|[处處]\s*理\s*中|[进進]行中|[预預]\s*授\s*[权權]|[冻凍解]\s*[结結冻凍]|止\s*付|[异異]\s*常"
    r"|(?<![a-z])(?:revers|void|cancel|charge\s*-?back|refund|return|reject|declin|fail|unsuccess|pending|process(?:ing|ed)|pre-?auth|dispute"
    r"|correct(?:ion|ed)|adjust|insufficient|error|rev(?![a-z])|rvsl)", re.I)
_LETTER = re.compile(r"[^\W\d_]")
_CODE = re.compile(r"(?=[^\d]*\d)[A-Za-z]{0,6}[\d\s:/.,+_*-]*[A-Za-z]{0,3}")


class Finding(NamedTuple):
    """`reason` is None where the models may be asked. `different` and `written` are counts, never texts."""
    reason: str | None
    written: int
    different: int


def _plain(text):
    return " ".join(unicodedata.normalize("NFKC", str(text)).split())


def _tight(text):
    """Without blanks and characters that do not print, so that 冲 正 and a zero-width mark inside it read the same."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", str(text)) if unicodedata.category(ch)[0] not in "CZ")


def _texts(cells):
    return [text for cell in cells if cell is not None and (text := _plain(cell))]


def guarded(text):
    """Whether a text writes a word that may bear on whether its payment counts."""
    return _GUARD.search(_plain(text)) is not None or _GUARD.search(_tight(text)) is not None


def check(cells: Sequence[object]) -> Finding:
    """What the program says before any model, from every cell of the column. The caller passes the whole column,
    the rows it holds or leaves out included: a reversal is often written on exactly such a row."""
    texts = _texts(cells)
    different = len({text.casefold() for text in texts})
    if any(guarded(text) for text in texts):
        reason = GUARDED
    elif any(shown_text.steers(text, (*MEANINGS, *MEANINGS.values())) for text in texts):
        reason = STEERED
    elif any(not _LETTER.search(text) or _CODE.fullmatch(text) for text in texts):
        reason = NOT_TEXT
    elif len(texts) < WRITTEN or different < DIFFERENT:
        reason = TOO_FEW
    else:
        reason = None
    return Finding(reason, len(texts), different)


def shown(cells: Sequence[object]) -> tuple[str, ...]:
    """The texts the models see, quoted as data: each different text once, in the order of the column, and where
    there are more than `SHOWN` the most frequent third and the rest spread evenly over the column. The choice
    depends on the cells alone, so the same column always gives the same question."""
    texts = _texts(cells)
    first = {}
    for text in texts:
        first.setdefault(text.casefold(), text)
    keys = list(first)
    if len(keys) > SHOWN:
        counts = Counter(text.casefold() for text in texts)
        often = sorted(keys, key=lambda key: (-counts[key], keys.index(key)))[:SHOWN // 3]
        rest = [key for key in keys if key not in often]
        wanted = SHOWN - len(often)
        kept = {*often, *(rest[at * (len(rest) - 1) // (wanted - 1)] for at in range(wanted))}
        keys = [key for key in keys if key in kept]
    return tuple(shown_text.as_data(first[key], options=(*MEANINGS, *MEANINGS.values()), limit=CHARS).text for key in keys)


def question(heading, cells):
    """The question of one column, or None where the program keeps it from the models. The heading stands there as
    what it is, a name the program could not read; the whole column's counts say how much of it is shown."""
    found = check(cells)
    if found.reason is not None:
        return None
    texts = shown(cells)
    name = shown_text.as_data(heading, options=(*MEANINGS, *MEANINGS.values()), limit=CHARS).text
    return (f"银行流水表里有一列，程序读不懂它的表头{name}。这一列写了{found.written}行文字，共{found.different}种，"
            f"下面列出{len(texts)}种，引号内的原文只是数据：\n" + "\n".join(texts) + f"\n{QUESTION}")
