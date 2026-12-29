"""Fees and exchange rates an original prints beside a payment, in a column of their own or in the remark.

They change no amount. They say why the two books of one payment write two amounts (``mirror_unequal``).
"""
from decimal import Decimal, InvalidOperation
import json
import re
import unicodedata

FIELD = "printed_figures"
FEE, RATE = "fee", "rate"
_LIMIT = 1024  # What case packages allow a detail (case_packages).
_NUMBER = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_WORDS = {FEE: r"手续费|服务费|汇费|电报费|\bfees?\b|\bcharges?\b", RATE: r"汇率|牌价|(?:exchange|fx)\s*rate|\brate\b"}
_IN_TEXT = {kind: re.compile(rf"(?:{words})\s*(?:为|是|[:：=])?\s*(?:[A-Z]{{3}}|[¥$])?\s*{_NUMBER}(?![\d%‰]|[.,]\d)", re.I)
            for kind, words in _WORDS.items()}
_HEADING = {kind: re.compile(words, re.I) for kind, words in _WORDS.items()}
# A heading that holds one of the words and prints something else: 手续费率, 手续费币种, 手续费账号, 汇率日期.
_OTHER = re.compile(r"费率|币种|币别|货币|账号|帐号|账户|卡号|户名|名称|日期|时间|类型|种类|方式|标志|状态|流水|说明|备注|积分|余额|currency|date|type", re.I)


def columns(headings):
    """``[(column, kind, heading)]`` of the headings that name a fee or a rate."""
    found = []
    for column, heading in enumerate(headings):
        text = unicodedata.normalize("NFKC", heading or "").strip()
        if text and not _OTHER.search(text):
            found += [(column, kind, heading) for kind, pattern in _HEADING.items() if pattern.search(text)][:1]
    return found


def figure(text):
    """A plain positive number as a Decimal, else None."""
    text = unicodedata.normalize("NFKC", str(text or "")).strip().lstrip("¥$").removesuffix("元").strip()
    if not re.fullmatch(_NUMBER, text):
        return None
    try:
        value = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None
    return value if value > 0 else None


def detail(cells):
    """The detail an import keeps for a row; ``cells``: ``[(column, kind, heading, text)]``. None where nothing is printed."""
    kept = []
    for column, kind, heading, text in cells:
        if figure(text) is None:
            continue
        entry = {"kind": kind, "column": heading, "column_index": column + 1, "raw": text}
        if len(json.dumps([*kept, entry], ensure_ascii=False, separators=(",", ":")).encode()) > _LIMIT:
            break
        kept.append(entry)
    return json.dumps(kept, ensure_ascii=False, separators=(",", ":")) if kept else None


def read(value):
    """``[{kind, column, column_index, raw}]`` as ``detail`` writes it, or None where it is not of that form."""
    try:
        entries = json.loads(value)
    except (TypeError, ValueError):
        return None
    if not isinstance(entries, list) or not entries:
        return None
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {"kind", "column", "column_index", "raw"} or entry["kind"] not in _WORDS
                or type(entry["column_index"]) is not int or entry["column_index"] < 1
                or not all(isinstance(entry[key], str) for key in ("column", "raw")) or figure(entry["raw"]) is None):
            return None
    return entries


def in_text(text, kind):
    """The figures of this kind a remark prints, as written."""
    text = unicodedata.normalize("NFKC", text or "")
    return [match[1] for match in _IN_TEXT[kind].finditer(text)]
