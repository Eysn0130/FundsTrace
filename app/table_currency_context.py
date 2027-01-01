"""Currency words in table context, unit-statement reading v8.

A currency instruction, an account title and a payment's own words have
different scopes. These predicates do not assign a currency to a transaction.
"""
import re
import unicodedata

from . import unit_statement_reading


def active():
    return unit_statement_reading.version() >= 8


# The technical term names a design tool. Unknown nouns can identify
# ledgers (CAD loans, CAD savings), so a suffix alone is not enough.
_DRAWING = re.compile(r"(?:\s*/\s*CAM)?\s*(?:(?:设计|工程|施工|建筑|机械)?图[纸紙]?|绘图|制图|drawings?\b|blueprints?\b)", re.I)
_CURRENCY_LABEL = re.compile(r"(?:币[种别]|货币|currency|ccy|units?|金额|单位)\s*[:=为是]?\s*$", re.I)
_BUSINESS_UNIT = re.compile(r"(?:^|[;,|])\s*business\s+unit\s*[:=]?\s*$", re.I)
_DESK = re.compile(r"\s+desk\s*(?:$|[;,|])", re.I)
_MULTIPLE = re.compile(r"(?:(?:账户|交易|记账|结算|原)?(?:币[种别]|货币|currency|ccy)\s*[:=为是]?\s*)?多币种(?:账户)?", re.I)
_ACCOUNT = re.compile(r"\s+(?:(?:savings?|current|checking)\s+)?(?:accounts?|acct\.?)\s*(?=[)\]】]?\s*[:=]?$)", re.I)
_PARTY = re.compile(r"(?:(?:本方|我方|对方|对手|付款方?|收款方?)?开户(?:银)?行(?:名称)?|"
                    r".*(?:备注|摘要|附言|用途|留言)|memo|remarks?|narrative|purpose|business unit)", re.I)


def incidental(found):
    """Ignore only the matched occurrence. A second instruction may follow it."""
    if found[0] == "CAD" and _DRAWING.match(found.string, found.end()):
        return not _CURRENCY_LABEL.search(found.string, 0, found.start())
    return bool(_DESK.match(found.string, found.end()) and _BUSINESS_UNIT.search(found.string, 0, found.start()))


def business_value(previous, text):
    """The same department can be written either in one cell or beside its label."""
    return bool(len(text) <= 32 and re.fullmatch(r"[A-Za-z]{3}\s+desk", unicodedata.normalize("NFKC", text), re.I)
                and _BUSINESS_UNIT.fullmatch(unicodedata.normalize("NFKC", previous)))


def multiple(text):
    """A nonspecific list contradicts no explicitly written currency."""
    return bool(_MULTIPLE.fullmatch(text))


def desk(text, currencies):
    """The word Desk alone or after a code is not a three-letter code and a final K."""
    return text == "desk" or len(text) == 7 and text.endswith("desk") and text[:3].upper() in currencies


def account_title(text):
    """Let 'USD account' use the same single-cell rule as USD账户."""
    return _ACCOUNT.sub("账户", text)


def party_column(heading):
    """These free-text columns do not become a currency column by repetition."""
    return bool(_PARTY.fullmatch(heading))
