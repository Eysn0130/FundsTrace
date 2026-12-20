"""Finite identity-header grammar; no scores or value-based role guesses.

The caller supplies a normalized complete header. Existing exact aliases keep
their meaning. Only an explicit role followed by a complete identity attribute
can add a candidate; arbitrary prefixes, suffixes and annotations do not match.
"""

import re
import unicodedata

# Ordinary own-ledger statements only. Full labels nominate a role, never a
# substring, a mixed account/card, a query condition or a numbered alternative.
# The reader must still verify the actual cells of this region.
ORDINARY_ROLES = {
    "direction": ("出进标志", "借贷标志借借贷贷", "交易方向(D:借|C:贷)", "借贷方向“D”-借“C”-贷",
                  "资金收付标志", "借贷方", "增减标志", "进出标识", "交易主体的出入账标识"),
    "self_account": ("本人账号", "核算账号", "我行账户", "客户帐号", "开户账号"),
    "self_card": ("本人卡号",),
    "counter_account": ("对方帐户", "对方记账账号", "对方交易账号"),
    "self_name": ("本人户名", "本人姓名", "账户中文名", "账户姓名", "客户姓名", "交易方户名"),
    "counter_name": ("交易对方名称（对手方户名）", "对手方客户名称", "对方账号姓名", "对方账号名称",
                     "对方交易账号名", "对方客户名", "对手名", "交易对手姓名或名称"),
}

# v4 reads these full labels only beside an independent own instrument.
# A named subject of a query is a lead, never evidence of the holder.
OWN_HOLDER_NAMES = frozenset(("本端户名", "本端姓名", "本端账户名称", "本方账户名", "本方账号名称",
                              "本方账号户名", "本人账户名称", "本人账户名", "本人户名", "本人姓名", "交易方户名"))
QUERY_ACCOUNT_NAMES = frozenset(("查询账号姓名", "查询帐号姓名", "查询账户名称", "查询帐户名称"))
QUERY_NAME_HEADERS = QUERY_ACCOUNT_NAMES | {"姓名(查询条件)", "企业名称(查询条件)", "企业名称/姓名(查询条件)", "查询对象名称"}


_ROLES = {
    "payer": ("付款方", "付款人", "付款", "汇出方", "转出方", "payer", "sender", "from"),
    "payee": ("收款方", "收款人", "收款", "汇入方", "转入方", "payee", "recipient", "to"),
    "self": ("本方", "own", "self"),
    "counter": ("对手方", "交易对手", "交易对方", "对方", "对手", "counterparty", "counter"),
}
_ATTRIBUTES = {
    "account": ("账号", "帐号", "账户", "账户号", "账户号码", "帐户号", "帐户号码",
                "account", "accountnumber", "accountno"),
    "name": ("户名", "姓名", "名称", "账户名称", "账户户名", "name", "accountname", "accountholdername"),
    "bank": ("开户银行", "开户银行名称", "开户行", "开户行名称", "银行", "银行名称", "bank", "bankname"),
}
_IDENTITIES = {}
for _role, _prefixes in _ROLES.items():
    for _attribute, _suffixes in _ATTRIBUTES.items():
        if _role == "self" and _attribute == "bank":
            continue  # No self-bank field exists in the established contract.
        for _prefix in _prefixes:
            for _suffix in _suffixes:
                _IDENTITIES.setdefault(_prefix + _suffix, set()).add(_role + "_" + _attribute)


def identity_field(header):
    candidates = _IDENTITIES.get(header, ())
    return next(iter(candidates)) if len(candidates) == 1 else None


_REPORTED_COUNTER_BANK_NAMES = frozenset(role + name for role in _ROLES["counter"]
                                        for name in ("银行", "银行名称", "行名", "bank", "bankname"))


def reported_counter_bank_name_header(header):
    """A complete counterparty bank name label does not identify an opening bank."""
    return header in _REPORTED_COUNTER_BANK_NAMES


# A qualified opening institution has the same owner as its account.
# Including it here does not nominate the column for automatic mapping.
_OPENING_INSTITUTIONS = {
    prefix + "开户机构" + suffix: side + "_bank"
    for side in ("payer", "payee", "counter") for prefix in _ROLES[side]
    for suffix in ("", "名", "名称")
}


def opening_institution_field(header):
    return _OPENING_INSTITUTIONS.get(header)


def payer_bank_identifier(header, *, qualified=False):
    """Identify a payer account/card attribute. Qualified fragments nominate a column for review only."""
    for role in _ROLES["payer"]:
        if not header.startswith(role):
            continue
        attribute = header[len(role):]
        for prefix in ("银行", "bank"):
            if attribute.startswith(prefix):
                attribute = attribute[len(prefix):]
                break
        for kind, forms in (("account", _ATTRIBUTES["account"]),
                            ("card", ("卡号", "卡号码", "cardnumber", "cardno"))):
            if attribute in forms or qualified and any(attribute.startswith(form) for form in forms):
                return kind
    return None


def possible_counter_account_heading(normalized_header):
    """Find headings worth comparing in a source-only review."""
    return normalized_header.startswith(_ROLES["counter"]) and normalized_header.endswith(_ATTRIBUTES["account"])


_CARD_FORMS = ("卡号", "卡号码", "cardnumber", "cardno")
_MIXED_FORMS = ("账卡号", "帐卡号", "账号/卡号", "帐号/卡号")


def _bank_attribute(attribute, qualified=False):
    for prefix in ("银行", "bank"):
        if attribute.startswith(prefix):
            attribute = attribute[len(prefix):]
            break
    for kind, forms in (("account", _ATTRIBUTES["account"]), ("card", _CARD_FORMS)):
        if attribute in forms or qualified and any(attribute.startswith(form) for form in forms):
            return kind
    return None


_DECLARATION_BRACKETS = re.compile(r"\[([^\[\]()]+)\]|【([^【】()]+)】|〔([^〔〕()]+)〕")


def declaration_text(text):
    """Only paired brackets can delimit a subject. Keep qualifiers and scale options."""
    text = unicodedata.normalize("NFKC", text)
    return _DECLARATION_BRACKETS.sub(lambda m: "(" + next(x for x in m.groups() if x) + ")", text)


_MEASURED_FIELD = r"(金额|余额|结余|发生额|balance)"
_MEASURE_ASSIGNMENT = r"(?:的?(?:计量)?单位[:=为是]|[:=])"


def measured_title(text, *, assignments=False):
    """Keep a stated scale on its monetary subject. A bare 单位 is a separate column."""
    if assignments:
        # Only the separator is interchangeable. Leave the literal scale
        # (including signs or an unreadable value) to the money reader.
        text = re.sub(_MEASURED_FIELD + r"\((?:计量)?单位[:=为是]([^()]*)\)$", r"\1:\2", text)
        text = re.sub(_MEASURED_FIELD + _MEASURE_ASSIGNMENT, r"\1:", text)
    else:
        text = re.sub(_MEASURED_FIELD + r"\s*(?:的?(?:计量)?单位\s*)?:(?=\s*\S)", r"\1:", text)
    text = re.sub(r":\s*人民币\s*\(元\)$", ":人民币元", text)
    # A missing or malformed scale still belongs to the monetary column.
    return re.sub(_MEASURED_FIELD + r":(.*)$", r"\1(\2)", text) if assignments else text


CURRENCY_TERM = (r"(?:币种|币别|货币(?:种类|种|别|/币别)?|币|currency|ccy)"
                  r"(?:代码|代号|码|名称|简称|符号?|类型|种类|单位|code|name|symbol)?"
                  r"(?:\((?:currency|ccy|币别|币种|代码)\))?")

# Only a complete attribute can exempt an instrument-like heading from
# competition. A second account number remains an independent witness.
_INSTRUMENT_ATTRIBUTE = re.compile(
    r"(?:银行)?(?:账户|[账帐]号|卡号)(?:交易|入账|记账)?(?:前|后)?(?:当前)?"
    rf"(?:(?:(?:可用|账面|冻结)?(?:余额|结余))?(?:{CURRENCY_TERM})"
    r"|(?:可用|账面|冻结)?(?:余额|结余)(?:\([^()]+\)|[:/](?:[a-z]{3}|人民币元?|[十百千万亿]?元|角|分)|计量单位|单位)?"
    r"|状态(?:代码|名称|码)?|开户(?:行|银行|机构|网点)名称)")


def counter_instrument_role(header, *, variants=False, physical=False):
    """Classify a physical label. Discovery by itself conveys no posting authority."""
    if variants:
        # Apply the spelling to the entire attribute, including qualified
        # query/history forms. Earlier endpoint readings keep their grammar.
        header = header.replace("帐户", "账户")
    # v5 must try the complete role before the shorter 交易对手 can
    # classify the remaining 方账号 as a merely possible account.
    prefixes = ("交易对手方", *_ROLES["counter"]) if physical else _ROLES["counter"]
    for side in prefixes:
        if not header.startswith(side):
            continue
        attribute = header[len(side):]
        if physical >= 7 and _INSTRUMENT_ATTRIBUTE.fullmatch(
                measured_title(declaration_text(attribute), assignments=physical >= 9)
                if physical >= 8 else declaration_text(attribute)):
            return "attribute"
        if physical >= 6 and re.fullmatch(
                r"(?:银行)?(?:账户|[账帐]号|卡号)(?:(?:可用|账面)?(?:余额|结余)(?:\([^()]+\)|计量单位|单位|币种|币别)?"
                r"|币种|币别|货币|计量单位|单位|开户行|开户银行|开户机构|开户网点|类型)", attribute):
            return "attribute"
        if physical and re.fullmatch(r"(?:银行)?(?:账户|[账帐]号|卡号)(?:可用)?余额(?:\((?:元|分|万元)\))?", attribute):
            return "balance"
        if kind := _bank_attribute(attribute):
            return kind
        if attribute in _MIXED_FORMS:
            return "mixed"
        for qualifier, purpose in (("查询", "query"), ("历史", "history")):
            if attribute.startswith(qualifier) and _bank_attribute(attribute[len(qualifier):]):
                return purpose
            for suffix in ("(" + qualifier + "条件)", "(" + qualifier + ")"):
                if attribute.endswith(suffix) and _bank_attribute(attribute[:-len(suffix)]):
                    return purpose
        # A complete name/bank field is not an instrument even if the
        # attribute contains a word such as "account".
        if attribute in _ATTRIBUTES["name"] + _ATTRIBUTES["bank"] or document_number_header(header):
            return None
        if (possible_counter_account_heading(header)
                or any(part in attribute for part in _ATTRIBUTES["account"] + _CARD_FORMS + _MIXED_FORMS)):
            return "possible"
    return None


def reported_instrument_field(header):
    """Name a source column from its literal instrument and side declarations."""
    if (kind := counter_instrument_role(header)) is not None:
        return {"account": "counter_account", "card": "counter_card", "mixed": "reported_account_or_card"}.get(kind)
    for side in ("self", "payer", "payee"):
        for prefix in _ROLES[side]:
            if not header.startswith(prefix):
                continue
            attribute = header[len(prefix):]
            if attribute in _MIXED_FORMS:
                return "reported_account_or_card"
            kind = _bank_attribute(attribute)
            if kind == "account":
                return side + "_account"
            if kind == "card":
                return "self_card" if side == "self" else "card"
    if header in _MIXED_FORMS:
        return "reported_account_or_card"
    return _bank_attribute(header)


ACCOUNT_CARD_FIELDS = frozenset(("self_account", "self_card", "payer_account", "payee_account",
                                 "counter_account", "counter_card"))
_DOCUMENT_ATTRIBUTES = ("证件号", "证件号码", "证件编号", "身份证", "身份证号", "身份证号码",
                        "身份证件号", "身份证件号码", "居民身份证号", "居民身份证号码", "证照号", "证照号码",
                        "idcardnumber", "identitycardnumber", "identitydocumentnumber")
_DOCUMENT_OWNERS = ("", "交易", "交易方", "开户人", "持卡人", "客户", "本端", "对端", "代办人", "法人代表", "备案",
                    *(prefix for prefixes in _ROLES.values() for prefix in prefixes))
_DOCUMENT_NUMBERS = frozenset(owner + attribute for owner in _DOCUMENT_OWNERS for attribute in _DOCUMENT_ATTRIBUTES)


def document_number_header(normalized_header):
    # Unique labels can include the physical column suffix, or the historical
    # reader's duplicate-name suffix. Neither changes the header's role.
    header = re.sub(r"(?:\[列[1-9][0-9]*\]|\.[1-9][0-9]*)$", "", normalized_header)
    return header.removesuffix("(查询条件)") in _DOCUMENT_NUMBERS
