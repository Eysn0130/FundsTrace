"""Identity columns stay with the reader, including ambiguous and unassigned ones."""
import re
import unicodedata

from ... import reported_account_material, table_counterparty, table_import, table_mapping, table_tiered_headers


# A physical column may have several candidates. A single identity candidate
# is enough to withhold it, even if the first candidate is a different role.
ROLES = table_import._REGION_IDENTITIES | {
    "account", "card", "self_mixed", "counterparty_text", "payer_bank", "payee_bank", "counter_bank", "counter_bank_name",
    "reported_account_or_card", "reported_holder_name", "reported_child_account", "reported_opening_account_field",
    "reported_query_account", "reported_query_card", "reported_query_identifier", "reported_query_name",
    "source_account_number", "source_card_number", "source_account_or_card", "source_customer_reference",
    "source_account_name", "source_customer_name", "source_query_account", "source_query_card",
}
# Include the reader's conditional aliases even when this layout cannot
# establish a side (e.g. 对端名称 without a 本端 column or a query-only name).
_LABELS = frozenset(table_import._norm(label) for label in (
    *table_mapping.OWN_HOLDER_NAMES, *table_mapping.QUERY_NAME_HEADERS, *table_counterparty.HEADERS,
    *table_tiered_headers._IDS,
    *(name for group in ("party", "account", "own", "counter") for name in table_tiered_headers._GROUP_LABELS[group]),
    *(name for groups in (table_tiered_headers._OWN_COLUMNS, table_tiered_headers._COUNTER_COLUMNS)
      for words in groups.values() for name in words),
    *table_import._IDENTITY_TIERS, *table_import._IDENTITY_PAYMENT_ACCOUNT_HEADINGS,
    *table_import._REGION_IDENTITY_HEADERS,
    *(name for roles in (table_import._ORDINARY_ROLES, table_import._READING_FIELDS, table_tiered_headers._PARENTS,
                         table_import._OWN_IDENTITY_FIELDS, table_import._FAR_END_HEADINGS,
                         reported_account_material._ROLE) for name, role in roles.items() if role in ROLES),
    *(name for field in ROLES for name in table_import._ALIASES.get(field, ())),
))

# A note between the party and its name can describe who the holder is.
# Keep a competing subject inside the note: the name of a channel, for
# instance, is not the holder's name. Check the unabridged heading too.
_ANNOTATION = re.compile(r"\([^()]*\)|\[[^\[\]]*\]|【[^【】]*】")
_CN_HOLDER = r"(?:个人|单位|机构|企业|公司|法人|自然人|主体)"
_EN_HOLDER = r"(?:individual|company|corporate|organi[sz]ation|person|business)"
_HOLDER = re.compile(rf"{_CN_HOLDER}|{_EN_HOLDER}")
_BUSINESS_SUBJECTS = frozenset(
    label for field in ("channel", "currency", "summary", "balance") for label in table_import._ALIASES[field]
) | {"产品", "product"}
_EXCLUDED_OBJECT = re.compile(r"不(?:含|包含|包括|涉及)[^,;]+")


def _name_scope(note):
    # The predicate starts an exclusion even when joined to its subject.
    # Keep the subject before it and any separate clauses. Thus 个人不涉及产品
    # qualifies the holder, while 个人产品 and 不动产信托产品 name products.
    subjects = _EXCLUDED_OBJECT.sub("", table_import._norm(note[0][1:-1]))
    if _HOLDER.search(subjects) and not any(label in subjects for label in _BUSINESS_SUBJECTS):
        return ""
    return subjects


# Match a name owned by the party. Possession can attach to the party,
# a qualified holder or the name attribute. A new subject (e.g. a product
# or channel) breaks the relation even when the heading starts with a party.
_CN_PARTY = (r"(?:本端|本方|本人|我方|对端|对方|对手方?|交易方|查询对象|开户人?|客户|企业|公司|商户|法人"
             r"|^单位|[收付]单位|[收付汇]款[人方]?|[收付]方|[汇转][入出][人方])")
_CN_QUALIFIERS = rf"(?:(?:或|及|和|的|之)?(?:{_CN_HOLDER}|中文|英文|中英文|法定|登记|注册))*"
_CN_NAME = r"(?:名称|全称|全名|名字|名)"
_EN_PARTY = r"(?:payer|payee|customer|counterparty|cpty|sender|recipient|beneficiary|(?:account|card)?holder)"
_EN_QUALIFIERS = rf"(?:(?:or|and)?(?:{_EN_HOLDER}|legal|registered|english|chinese|full))*"
_PARTY_NAME = re.compile(
    rf"{_CN_PARTY}{_CN_QUALIFIERS}[的之]?{_CN_NAME}"
    rf"|{_EN_PARTY}s?{_EN_QUALIFIERS}name"
    rf"|nameof(?:the)?{_EN_QUALIFIERS}{_EN_PARTY}")

# Compound, annotated and split labels need not be valid mapping candidates.
# Match an identity attribute, not just a side or the word 名称 (渠道名称,
# 币种名称), 账户 (账户余额) or 客户 (客户附言).
_ATTRIBUTE = re.compile(
    r"[账帐](?:户|卡)?号|[账帐]户(?:中文|英文)?(?:名称|全称|名|编号|标识|$)|卡号|户名|姓名|户主|持卡人|持有人"
    r"|身份证|证件(?:号|编号)|证照号|(?:客户|商户)(?:编号|代码|号|id)"
    r"|(?:本端|本方|对端|对方|对手方?|付款人|收款人)$"
    r"|(?:银行|网点|机构|支行|分行|营业部|交易行|开户行)(?:名称|全称|名$)"
    r"|地址|住址|开户人|电子邮箱|手机号|联系电话"
    r"|(?:设备|终端|机器)(?:标识|识别号|编号|序列号|ip$|mac$)|(?:ip|mac)address|device(?:id|number)"
    r"|merchant(?:id|no(?![a-z])|number|name)|(?:account|acct)(?:id|no(?![a-z])|number|name|holder|$)"
    r"|card(?:no(?![a-z])|number|holder|$)")


def plain_label(heading):
    """Whether an identity column's heading is one the rules know word for word, and so holds no value of its own
    (`本方户名: ...` does)."""
    label = table_import._norm(unicodedata.normalize("NFKC", str(heading or "")))
    return label in _LABELS or any(label in table_import._ALIASES.get(role, ()) for role in ROLES)


def private(heading, roles=()):
    if ROLES.intersection(roles):
        return True
    original = unicodedata.normalize("NFKC", str(heading or ""))
    name = table_import._norm(original)
    name = re.sub(r"(?:\[列[1-9]\d*\]|\.[1-9]\d*)$", "", name)
    # A trailing qualification does not make a registered party name public.
    bare = re.sub(r"(?:\([^()]*\)|\[[^\[\]]*\])$", "", name)
    compact = re.sub(r"[\W_]+", "", name)
    scope = re.sub(r"[\W_]+", "", _ANNOTATION.sub(_name_scope, original).lower())
    return bool(_PARTY_NAME.search(scope) or _PARTY_NAME.search(compact) or _ATTRIBUTE.search(compact) or any(
        label in _LABELS or table_mapping.identity_field(label) in ROLES
        or table_mapping.reported_instrument_field(label) or table_mapping.document_number_header(label)
        or table_mapping.counter_instrument_role(label) in {"query", "history"}
        or any(pattern.fullmatch(label) for pattern in table_import._MODEL_OWN_HEADINGS.values())
        for label in {name, bare, compact}))
