"""Scope currency evidence without altering a statement's original cells.

These functions work on reading copies only. They do not infer an amount,
assign an account or turn a title into a transaction's currency.
"""
import re
import unicodedata


def numeric_code(value, codes):
    """Use all three printed digits, including a leading zero. Never pad a bank code."""
    return codes.get(int(value)) if re.fullmatch(r"\d{3}", value) else None


# A second, unsupported code or sign is still evidence against a unique
# account currency. Do not discard it just because only one code is known.
_ALTERNATIVE = re.compile(r"(?<![A-Za-z])[A-Z]{3}(?![A-Za-z])|USDT|[€£¥$]", re.I)
_SIGNS = {"US$": "USD", "HK$": "HKD", "€": "EUR", "£": "GBP", "JP¥": "JPY"}
_SIGN = re.compile(r"(?<![A-Za-z])(?:US\$|HK\$|JP¥)|[€£]", re.I)


def for_comparison(text):
    """Expand unambiguous signs for comparing evidence and listing candidates only."""
    return _SIGN.sub(lambda match: " " + _SIGNS[match[0].upper()] + " ", text)


def ambiguous(value, codes, *, cnh_as_yuan=False):
    """A recognized code plus another writing cannot fill a blank by itself."""
    if len(codes) != 1 or "" in codes:
        return False
    for found in _ALTERNATIVE.finditer(for_comparison(value)):
        word = found[0].upper()
        if cnh_as_yuan and word == "CNH":
            word = "CNY"
        if word not in codes and word not in {"AND", "CCY"} and not (word in {"RMB", "¥"} and "CNY" in codes):
            return True
    return False


# USD Desk can otherwise be split into USD + DES + K. Remove only an
# organisational field, leaving any actual unit after it for the unit reader.
_DESK = re.compile(r"(?:^|(?<=[,;。|]))\s*business\s+units?\s*[:=]\s*[a-z]{3}\s+desk\s*(?=$|[,;。|])", re.I)
_BUSINESS_UNIT = re.compile(r"\bbusiness\s+units?\s*[:=]\s*$", re.I)


def without_desk(text):
    return _DESK.sub(" ", text).strip()


# An exclusion qualifies the next currency or list, not the entire line.
_EXCLUDES = re.compile(
    r"(?:(?:不含|不包括|不包含|不计入?)(?:以|按|用)?|不属[于於]?|不是|不为|(?<!南)非|除[去开了]?|"
    r"(?<![a-z])(?:non|ex|except(?: for)?|exclud(?:e[ds]?|ing)|without|not including|not in|not))"
    r"[\s:_\-]*$", re.I)
_EXCEPTED = re.compile(r"\s*(?:[账帐]户|存款|活期|定期|交易|流水|明细|款项|业务|户)*\s*(?:除外|不在此列)")
_LIST = re.compile(r"(?:[\s/、和及与或+&]|以及|and|or)+", re.I)
_NOT_YUAN = re.compile(r"(?:非|不[为是]|(?<![a-z])(?:non|ex)[- ])\s*(?:人民币|人民幣|CNY|RMB)(?![a-z])", re.I)
_COMPANY = re.compile(r"\s*(?:贸易(?:有限)?公司|商贸(?:有限)?公司|trading\s+(?:company|co\.?|ltd)\b)", re.I)
_DEPOSIT_NOTICE = re.compile(
    r"\s*(?:存款(?:利率|保险|不?受|依照)|deposits?\s+(?:(?:are|is)\s+)?(?:not\s+)?(?:protected|insured)\b)", re.I)
_CONDITIONAL = re.compile(r"(?:不|未|非|不得|不是|可|可以|如|若|如需|若需|如果)(?:以|按)\s*$")
_PAYMENT = re.compile(r"\s*(?:支付|付款|收付|收款|表示|表述)")
_PAYMENT_LEAD = re.compile(r"[以按]\s*$")
_LABEL = re.compile(r"(?:币种|币别|货币|currency|ccy)\s*[:=为是]?\s*$", re.I)
_UNIT = re.compile(r"(?:^|[,;、|/(\[【])\s*units?\s*[:=]\s*$", re.I)
# End the excluded subject at punctuation or a word boundary. Leave a
# second declaration intact even when both clauses share one physical cell.
_ASIDE = re.compile(
    r"(?:余额|金额)?(?:不含|不包括|不包含|不计入|扣除|除去)([一-鿿0-9]{1,64})(?=$|[\s,;。)_|、\]】])"
    r"|(?:存款)?(?:利息|手续费|费用)除外|(?:敬请|请)核[对实]|\bplease\s+(?:check|verify)\b", re.I)
_FEE = re.compile(r"\s*(?:手续费|费用|利息|fees?\b|charges?\b|interest\b)", re.I)
_REMARK_COLUMN = re.compile(r"备注|摘要|附言|用途|留言|说明|注释|remark|memo|note|summary|description|narrative", re.I)


# The number of a customer, a voucher or a query. An account's number may carry its currency (6200…001HKD) and is left out.
_NUMBER_LABEL = re.compile(r"(?:(?<![账帐卡])(?<![账帐]户)号码?|编[号码]|代码|(?<![a-z])(?:no\.?|id|ref\.?|number))\s*[:=]?\s*$", re.I)
_ACCOUNT_NUMBER = re.compile(r"(?:[账帐卡]|(?<![a-z])(?:account|acct\.?|a/c|card))\s*(?:no\.?|number|id)\s*[:=]?\s*$", re.I)
# The label of an account, whatever stands for its number: Account No:, 子账户：, 账号.
_ACCOUNT_LABEL = re.compile(r"(?:[账帐]\s*[户号]|卡\s*号?)(?:号码?|编[号码]|代码)?\s*[:=]?\s*$", re.I)
_LETTERED_NUMBER = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{3}(?=\d{3})(?!\d[\d,]*\.\d|\d{1,3},\d{3})[A-Za-z0-9\-]+")
_DATE = re.compile(r"(?:19|20)\d{2}(?:-?(?:0[1-9]|1[0-2])(?:-?(?:0[1-9]|[12]\d|3[01]))?)?(?!\d)")


def without_lettered_numbers(text, *, anywhere=False):
    """Leave out a number that begins with three letters (客户号KHR20001): they state no currency.

    Behind the label of such a number always; ``anywhere`` also without one,
    where a year or a date behind the letters (USD2024年流水) is still a title.
    """
    text = unicodedata.normalize("NFKC", text)

    def told(found):
        before = text[:found.start()]
        if _NUMBER_LABEL.search(before) and not _ACCOUNT_NUMBER.search(before):
            return " "
        if _ACCOUNT_NUMBER.search(before) or _ACCOUNT_LABEL.search(before):
            return found[0]
        return " " if anywhere and not _DATE.match(text, found.start() + 3) else found[0]
    return _LETTERED_NUMBER.sub(told, text)


def remark_column(heading):
    return bool(_REMARK_COLUMN.search(heading))


def scope(text, mention, *, title=False, bound=False, intact_names=()):
    """Remove only mentions that belong to an exclusion, a notice or another subject.

    The broad title scan must not promote a payment clause to an account title.
    With no currency column, the dedicated unit reader already handles Unit: USD.
    A written cell still has to agree with an explicit unit.
    """
    text = _NOT_YUAN.sub("外币", without_desk(unicodedata.normalize("NFKC", text)))
    parts, start, excluded = [], 0, False
    for match in mention.finditer(text):
        left, right = match.span()
        before, after = text[max(start, left - 48):left], text[right:right + 48]
        # A neighboring label still needs the whole name. Removing 福林
        # from 福林贸易公司 would turn 贸易公司 into an unknown currency value.
        if left == 0 and match[0] in intact_names and re.match(r"[一-鿿]", after) and _COMPANY.fullmatch(text, right):
            continue
        prefix = _EXCLUDES.search(before)
        excluded = bool(prefix or excluded and left - start <= 48 and _LIST.fullmatch(before))
        suffix = _EXCEPTED.match(after)
        payment = _PAYMENT.match(after) and (_CONDITIONAL.search(before) or title and _PAYMENT_LEAD.search(before))
        if not (excluded or suffix or payment or _BUSINESS_UNIT.search(before)
                or _DEPOSIT_NOTICE.match(after) or _COMPANY.match(after)
                or title and not bound and _UNIT.search(before)):
            continue
        end = left - len(prefix[0]) if prefix else left
        # A label with only an exclusion for a value is unreadable, not blank.
        labelled = _LABEL.search(text[max(start, end - 40):end])
        parts.append(text[start:left if labelled else end])
        tail = None if labelled else suffix or (excluded and _FEE.match(after))
        start = right + (len(tail[0]) if tail else 0)
    if parts:
        text = " ".join([*parts, text[start:]])

    def aside(found):
        subject = found[1]
        if subject and (mention.search(subject) or re.search("币种|币别|货币|人民币|本币", subject)):
            return found[0]
        return " "

    return _ASIDE.sub(aside, text).strip()
