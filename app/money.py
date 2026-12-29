"""Exact monetary boundaries. Approximate statistics must stay separate."""
from decimal import Decimal, InvalidOperation, localcontext
import re
import unicodedata

CENT = Decimal("0.01")
# CNY written as its ISO numeric code 156, as 本币 (the local currency of the
# statement), as the offshore CNH, or as CNY/RMB/人民币 in another case or width
# (maintainer list F9, 2026-12-04). Readers keep the written value.
CNY_SPELLINGS = frozenset(("CNY", "RMB", "CNH", "156", "本币", "人民币", "人民币元", "人民幣", "人民幣元"))


def cny_spelling(value):
    """Whether a currency value names CNY in one of its ordinary spellings, in any case or width."""
    return unicodedata.normalize("NFKC", value).strip().upper() in CNY_SPELLINGS


def money_decimal(value):
    """Accept exact decimal input; never pretend a float is lossless money."""
    if isinstance(value, (float, bool)) or value is None:
        raise ValueError("金额须为十进制字符串，最多两位小数")
    if not isinstance(value, Decimal) and not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", str(value)):
        raise ValueError("金额须为十进制字符串，最多两位小数")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
        if not amount.is_finite() or amount.adjusted() > 35:
            raise ValueError("金额必须为有限十进制数")
        with localcontext() as context:
            context.prec = 40
            rounded = amount.quantize(CENT)
        if rounded != amount:
            raise ValueError("金额最多两位小数，不自动舍入筛选边界")
        return rounded.copy_abs() if rounded == 0 else rounded
    except (InvalidOperation, TypeError) as error:
        raise ValueError("金额须为十进制字符串，最多两位小数") from error


def money_string(value):
    return format(money_decimal(value), ".2f")


def money_cents(value):
    """An exact integer at the computation boundary, independent of caller precision."""
    numerator, denominator = money_decimal(value).as_integer_ratio()
    cents, rest = divmod(numerator * 100, denominator)
    if rest:
        raise ValueError("金额最多两位小数，不自动舍入筛选边界")
    return cents


def money_display(value):
    return format(money_decimal(value), ",.2f")


def wire_money(value):
    """Encode money explicitly before FastAPI's default Decimal→float path."""
    if isinstance(value, Decimal):
        return money_string(value)
    if isinstance(value, dict):
        return {key: wire_money(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [wire_money(item) for item in value]
    return value
