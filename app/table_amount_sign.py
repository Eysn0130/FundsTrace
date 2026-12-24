"""The own account's direction, read in the one order D4 fixes for every table.

Maintainer rule (2026-12-04, P0) and the rulings D4/D6 that settle it: what
the data states is booked by a direct rule; what the rules cannot decide
goes to the decision channel (2+1); only what that cannot admit is kept as a
no-money source observation under a yellow dot. On the own account's
statement a negative amount is a payment out and a positive one a receipt;
the amount is the absolute value.

Direction order (D4) for one own-ledger row (mode B):

1. Split 收入/支出 columns: the column decides. A sign shared by most of a
   column's rows is only notation; a row whose sign is opposite to its
   column's majority is that column's reversal or return and reads the other
   way (收入 -100 among positives is an outflow). Where the balance chain
   gives a direction it takes precedence. An even split is undecided.
2. One amount column: a flag and a sign that agree, or the one of them that
   is written, decide. A plus sign is written only in a column whose region
   holds a negative read this way and no row contradicting its sign
   (``POSITIVE_NEEDS_REGION_NEGATIVE``); with a flag it is a magnitude. A
   closed declaration or an explicit signed header makes a plus a claim.
3. A flag/sign conflict, an unwritten direction (all positive, no flag) or a
   negative not read by its sign (reversal or refund wording, a non-closed
   perspective note, a closed blocking word) goes to the balance chain
   (``chain_direction``: the same-row before/after book balances, then the
   shared balance chain, ``balance_chain.analyse``, over the region's own
   ledger and currency in physical order, every row offered both ways).
4. Undecided by the chain: the decision channel (2+1), with the row's
   cells and candidate directions (``QUESTION``).
5. Unadmitted: a no-money source observation; with a flag and both ends,
   its source relation carries the yellow dot.
6. A split column with an agreeing flag is never overturned by the balances:
   a contradiction only records a breakpoint. A flag beside one amount column
   is, where its own ledger's balances decide it (``flagged_books``).

Pairs (D6): a row that says it is a reversal (``reversal``, or a ``是否冲正``
mark) and the row it takes back (``_reversal_pairs``): both rows stay
retrievable and neither counts. No number, minus or balance makes a reversal
of a row that does not say so. The registered archives' strict pairing keeps
its own rule for the rows it proves.
"""
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
import hashlib
from itertools import groupby, islice
import json
import re
from typing import NamedTuple
import unicodedata

from .table_structure_reading import split_own_number

POLICY = "amount-sign-direction-v1"
# Session-level reading version, as the currency and duplicate readings are
# versioned on the prepared session; parser versions are unchanged.
SESSION_KEY = "_amount_sign_interpretation"
# 2 (F69): one reversal recognition and pairing for every module, with the
# reversal marks written on the records. 3 (T3, F16): the balance chain step
# reads the shared balance chain (balance_chain.analyse) in place of the
# unique-preceding-record difference, broken at the reversal class. 4: a
# negative beside a written flag is read by its balances and its table's own
# usage (flag_outcomes), never by the flag alone; and an own ledger whose
# written flags all stand against its balances is read by the balances
# (flagged_books). Version 5: a row is a reversal where it says so and
# nowhere else (_reversal_pairs). Version 6 (2026-12-24): money that came back
# in a row writing the payment's direction again counts as it moved, where the
# balances prove it (table_restorations).
# Version 8: 冲账 pairs with an original its balance or number proves, and of
# one day so does a reversal that writes the same party another way. (7 is a
# change that enters main before this one.)
# Version 11: a 冲正 whose original the table says failed counts nowhere, and a
# table that writes both ends of a row pairs its 冲正 as well (two_ended);
# 退款 in a summary or remark decides no direction (flag_outcomes). (9 and 10
# are changes that enter main before this one.) Version 13: a 冲正 takes back
# no payment where a row that waits may be its original, or where its text names
# the number of another row; 出 beside a minus no balance reaches is asked about.
# (12 is taken by a change that enters main before this one.)
VERSION = 14
# The reading's name and version as a committed source records it
# (importer.SOURCE_READINGS keeps every version a source may carry).
READING = "amount-sign-reading-v14"
# The name a committed source and a session's readings dictionary give it.
RECEIPT_KEY = "amount_sign"
# The readings that run the strict cancellation pairing on every complete
# 32-column table, a standalone one included (v2 on, F65/F69).
STRICT_READINGS = frozenset(("amount-sign-reading-v2", "amount-sign-reading-v3", "amount-sign-reading-v4",
                             "amount-sign-reading-v5", "amount-sign-reading-v6",
                             "amount-sign-reading-v8", "amount-sign-reading-v11",
                             "amount-sign-reading-v13", "amount-sign-reading-v14"))


def session_read(request):
    """Whether a prepared session was read by the current amount-sign reading
    (its readings dictionary, or the key sessions carried before it); a
    re-read of the session uses that reading, never a reader's default (L8)."""
    from .services.imports import _session_reading
    return isinstance(request, dict) and _session_reading(request, RECEIPT_KEY) == VERSION
SIGN_BASIS = "source_amount_sign"
RUNNING_BASIS = "source_running_balance"
WITNESS_BASIS = "same_entry_book_balances"
CONFLICT = "sign_direction_conflict"
PAIRED = "reversal_pair"
REPREVIEW = "amount_sign_repreview"
QUESTION = "amount_sign_question"
QUESTION_POLICY = "amount-sign-question-v1"
BREAKPOINT = "balance_chain_breakpoint"
CONFLICT_REASON = "金额符号与收付标志矛盾"
FLAG_COLUMN_REASON = "收付标志与金额所在的收入／支出列矛盾"
UNDECIDED_REASON = "原表没有可认定收付方向的依据"
COLUMN_REASON = "收入／支出列内正负各半，无法按该列多数认定方向"
# L2: 2+1 is not called yet; the row waits for a decision.
MODEL_NOTE = "规则未能认定收付方向，待判定；保留原行和来源记账，未计入资金统计。"
STATUS_NOTE = "规则未能认定是否动账，待判定；保留原行，未计入资金统计。"
PAIRED_REASON = "与原交易配成一对冲正，两条都保留原行，不计入统计和画布"
BREAKPOINT_NOTE = "写明且一致的收付方向与余额链不符，方向不变，只记余额链断点"
SIGN_CONVENTION = "原金额符号：负为本方支出、正为本方收入（无收付标志）"
AGREEING_CONVENTION = "收付标志与原金额符号一致：负为本方支出"
WITNESS_CONVENTION = "按同笔前后账面余额认定收付方向"
RUNNING_CONVENTION = "按同一本方账簿的余额链（前后余额闭合）认定收付方向"
COLUMN_CONVENTION = "收入／支出列与多数行反号的一行按该列反向：收入列负数为流出，支出列负数为流入"
NOTATION_CONVENTION = "收入／支出列整列同号，符号只是写法，按列认定方向"
# Record details this reading adds (case packages validate them).
# F53: rows of a credit card or other liability book carry this record detail
# (value LIABILITY_BOOK); a deposit-type balance chain does not read them.
BOOK_KIND_FIELD = "source_book_kind"
LIABILITY_BOOK = "liability"
# Review H1: a pair the strict pairing refused is counted by its proven
# directions and marked on both rows (the partner row and the reason).
SUSPECT_FIELD = "possible_reversal_pair"
SUSPECT_REASON_FIELD = "possible_reversal_reason"
# F69: the one reversal recognition. A record's reversal role, written where
# its direction is decided: "reversal" (the row read as a reversal),
# "reversed" (the original it reverses), "possibly_reversed" (beside a
# reversal whose original is not found, with an equal amount and no
# direction); absent: no reversal. reversal_pair_row names a proven
# partner, possible_reversal_pair an unproven one; reversal_marks() reads them.
ROLE_FIELD = "reversal_role"
ROLE_NOTE_FIELD = "reversal_note"
PAIR_ROW_FIELD = "reversal_pair_row"
ROLES = frozenset(("reversal", "reversed", "possibly_reversed"))
UNMATCHED_NOTE = "冲正行，原交易未定"
MINUS_REASON = "标志写“出”而金额带负号，没有余额可证，本账也有不带负号的付款，可能是退回的款项"
FAILED_NOTE = "冲正行，原交易在原表中写明没有办成"
FAILED_REASON = "原交易在原表中写明没有办成，没有动账；这条冲正保留原行，不计入统计和画布"
# Detail keys the reading gate compares (what a preview shows as dots,
# pairs and questions); explanatory text is not compared.
DETAILS_FIELDS = frozenset(("source_signed_amount", QUESTION, BREAKPOINT, PAIR_ROW_FIELD,
                            "source_transaction_amount", "source_transaction_currency", BOOK_KIND_FIELD,
                            SUSPECT_FIELD, SUSPECT_REASON_FIELD, ROLE_FIELD, ROLE_NOTE_FIELD))
COMPARED_DETAILS = frozenset((ROLE_FIELD, PAIR_ROW_FIELD, SUSPECT_FIELD, QUESTION, BOOK_KIND_FIELD))
FACT = "_amount_sign_fact"
FALLBACK = "_amount_sign_fallback"
AFFECTED = "_amount_sign_affected"

# Ruling switches.
POSITIVE_NEEDS_REGION_NEGATIVE = True
PAIRS = True
CHAIN = True

# Reversal wording pairs (D6) and is not read by its sign; refund wording is
# a real movement (never a pair) but its negative is not read by its sign.
# 退汇, a remittance that went out and came back, moved money twice as a
# refund does (2026-12-24). A negated word (未冲正, 非冲正, 不冲正, 无冲正)
# names no reversal.
REVERSAL_WORDS = ("冲正", "撤销", "冲销", "抹账", "抹帐", "沖正", "撤銷", "沖銷", "抹帳")
# A bank also writes 冲账 on postings that take nothing back, so it says so only beside an original the balance or
# the number proves (2026-12-24).
OFFSET_WORDS = ("冲账", "冲帐", "沖账", "沖帐", "沖帳")
REFUND_WORDS = ("退款", "退货", "退税", "退回", "退汇", "退貨", "退稅", "退匯")
# A closed list that may only block a sign reading of that sign.
BLOCK_POSITIVE = ("转出", "付款", "取现")
BLOCK_NEGATIVE = ("转入", "收款")
# F53 (2026-12-04): a credit card or other liability ledger turns the sign
# around (a purchase is positive, a repayment negative). Header or preamble
# markers, or the action words of its rows, show such a ledger; there a
# direction is read only where the action word and the sign agree.
CARD_MARKERS = ("信用卡", "贷记卡", "账单日", "到期还款日", "本期应还", "最低还款", "还款")
CARD_LAST4 = ("卡号后四位", "卡号末四位", "卡号后4位", "卡号末4位")
CARD_POSTING_DATE = ("入账日期", "记账日期", "入账日", "记账日")
ACTION_OUT = ("消费", "取现", "分期", "手续费", "利息", "年费")
ACTION_IN = ("还款", "退货", "退款", "溢缴款转入", "返现")
CARD_BASIS = "source_card_action"
CARD_CONVENTION = "信用卡账簿：摘要动作词与金额符号一致（正为卡账户付出、负为卡账户收入）"
_ACTION_OUT = re.compile("|".join(ACTION_OUT))
_ACTION_IN = re.compile("|".join(ACTION_IN))
# A column marking reversals (D6) and the values that mark one.
REVERSAL_MARK_HEADINGS = frozenset(("是否冲正", "冲正标志", "冲正标识", "冲正标记", "是否冲正交易", "是否沖正"))
REVERSAL_MARK_VALUES = frozenset(("是", "y", "yes"))
# Recognition: 撤销 names a reversal unless it revokes one of a closed list
# of non-transaction objects (撤销预约, 撤销挂失, …), is negated (未撤销,
# 不可撤销) or sits in a row table_status reads as a limit action (撤销冻结,
# 预授权撤销).
_REVOKE = ("撤销", "撤銷")
# How many earlier rows of one amount and party a reversal is held against.
REACH = 512
# The days a 冲正 may stand after the row just before it, whose balance it returns.
ADJACENT_DAYS = 7
_REVERSAL = re.compile("|".join(word for word in REVERSAL_WORDS if word not in _REVOKE))
NON_TRANSACTION_REVOCATIONS = ("预约", "委托", "账户", "帐户", "挂失", "授权", "止付", "圈存", "冻结", "签约", "绑定",
                               "申请", "登记", "协议", "合同", "额度", "限额", "授信")
_NOT_REVOKED = re.compile(r"(?:不可|无法|不能)\s*(?:撤销|撤銷)|(?:撤销|撤銷)\s*[-—:：（(]?\s*(?:"
                          + "|".join(NON_TRANSACTION_REVOCATIONS) + ")"
                          + r"|(?:预约|挂失|止付|圈存|冻结|签约|绑定|登记|协议|合同|额度|限额|授信)\s*已?(?:撤销|撤銷)")
# A reversal that did not go through, or not yet, took nothing back.
_FAILED = re.compile("(?:" + "|".join(REVERSAL_WORDS + OFFSET_WORDS) + r")\s*(?:交易|操作)?\s*(?:失败|失敗|未成功|不成功|未完成|处理中|待定|待确认)")
# One label of two kinds of posting (平台发起冲正/联机批交易, 消费撤销/退货) stands on either and says of no row which;
# 冲正/转账 and 冲正0001/转账, where the word stands by itself, say what the row is.
_KIND_ELSE = re.compile(r"(?:交易|业务|退货|退貨|退款)$")
_TAG = re.compile(r"[（(][^（()）]*[)）]|\s")
_REVOKED = re.compile(r"撤销|撤銷")
# A refund reversed (退货撤销) is a reversal, not a refund.
_REFUND_REVOKED = re.compile("(?:" + "|".join(REFUND_WORDS) + r")\s*(?:撤销|撤銷)")
_REFUND = re.compile("|".join(REFUND_WORDS))
_NEGATED = re.compile(r"(?:(?:未|非|不|没有|沒有|没|沒|并未|尚未|未经|未經|未被)\s*|无|無)(?:" + "|".join(REVERSAL_WORDS + OFFSET_WORDS + REFUND_WORDS) + ")")
_OFFSET = re.compile("(?:" + "|".join(OFFSET_WORDS) + ")(?![户戶])")
# F69: the original a reversal names in its own text (原交易流水号：…, 原流水号…).
_ORIGINAL_NUMBER = re.compile(r"原(?:交易)?流水号?\s*(?:为|是)?\s*[:：=]?\s*([0-9A-Za-z][0-9A-Za-z_./-]*)")
_BLOCK = {True: re.compile("|".join(BLOCK_NEGATIVE)), False: re.compile("|".join(BLOCK_POSITIVE))}
_PERSPECTIVE = re.compile(r"视角|口径|相反|反记|反向|对方|对手|對方|對手")
_SIGN_WORDS = re.compile(r"正负|正負|符号|符號|正数|负数|正數|負數|正值|负值|負值|负号|負號|正号|正號")

DECIDED = "decided"
CONFLICT_STATUS = "conflict"
UNDECIDED = "undecided"


def reversal(text):
    """Whether text names a reversal (F69: never a negated one, nor a row
    table_status reads as a hold or another limit action)."""
    from . import table_status
    text = _FAILED.sub(" ", _NEGATED.sub(" ", text or ""))
    if table_status.action(text) in {"hold", "unclear"}:
        return False
    return any(_REVERSAL.search(cell) or _REVOKED.search(_NOT_REVOKED.sub(" ", cell))
               for cell in text.split("；") if not _either(cell))


def offset(text):
    """Whether text says 冲账, which names a reversal only where its original is proven (_reversal_pairs)."""
    from . import table_status
    text = _FAILED.sub(" ", _NEGATED.sub(" ", text or ""))
    return bool(_OFFSET.search(text)) and table_status.action(text) not in {"hold", "unclear"}


def _says(fact):
    """Whether a row says that it reverses another, or may (冲账)."""
    return bool(fact.get("reversal") or fact.get("offset"))


def kind_text(cell):
    """A cell of the bank's own kind of posting without a reversal that is one of the kinds it lists beside
    others (平台发起冲正/联机批交易): the label stands on postings of either kind."""
    parts = re.split("[/／、或]", cell)
    others = [part for part in parts if part.strip() and not reversal(part)]
    return "/".join(others) if len(parts) > 1 and others else cell


def _either(cell):
    """Whether a cell names two kinds of posting, a reversal or another."""
    parts = [_TAG.sub("", part) for part in cell.split("/")]
    named = [part for part in parts if _REVERSAL.search(part) or _REVOKED.search(part)]
    return (len(parts) > 1 and bool(named) and all(re.search(r"[\u4e00-\u9fff]{4}", part) for part in named)
            and any(part not in named and _KIND_ELSE.search(part) for part in parts))


def refund(text):
    return bool(_REFUND.search(_REFUND_REVOKED.sub(" ", _NEGATED.sub(" ", text or ""))))


def original_number(text):
    """The original's issued number a reversal's text states, or ""."""
    found = _ORIGINAL_NUMBER.search(text or "")
    return found.group(1) if found and not placeholder_number(found.group(1)) else ""


def reversal_marks(details, amount=None):
    """(role, partner_row, proven) of a record's details (F69, read-only).

    role: "reversal", "reversed", "possibly_reversed" or None (no reversal).
    partner_row: the partner's source row, or None. proven: the pair is
    proven (reversal_pair_row) rather than possible (possible_reversal_pair).
    A strict pair recorded before the marks reads from its cancellation role;
    a v1 D6 pair (a partner, no role) from the row's signed amount (amount,
    else source_signed_amount): negative reversal, positive reversed.
    """
    if not isinstance(details, dict):
        return None, None, False
    role = details.get(ROLE_FIELD)

    def row(value):
        return int(value) if isinstance(value, str) and value.isdigit() else None
    if role not in ROLES:
        legacy = {"cancellation": "reversal", "original": "reversed"}.get(details.get("cancellation_role"))
        if legacy:
            return legacy, None, True
        if row(details.get(PAIR_ROW_FIELD)) is not None:
            # A v1 D6 pair: the negative row reversed the positive one.
            signed = str(amount if amount is not None else details.get("source_signed_amount") or "").strip()
            role = ("reversal" if signed.startswith("-") else "reversed") if signed else None
            return role, row(details[PAIR_ROW_FIELD]), True
        return None, None, False
    if row(details.get(PAIR_ROW_FIELD)) is not None:
        return role, row(details[PAIR_ROW_FIELD]), True
    return role, row(details.get(SUSPECT_FIELD)), False


# M9: party labels name a role, not an action ("付款人：…" on a receipt).
_PARTY_LABELS = re.compile(r"(?:收款|付款)(?:人|方|账户|帐户|账号|帐号|户名|单位|银行|行)")
_TOKENS = re.compile(r"[\s,，;；:：、/|()（）\[\]【】\-—_]+")


def blocked(text, negative):
    """Whether a word in the action position (the summary or type cell) names
    the opposite of this sign: a whole token that is, begins or ends with the
    word, after party labels are removed."""
    words = BLOCK_NEGATIVE if negative else BLOCK_POSITIVE
    tokens = [token for token in _TOKENS.split(_PARTY_LABELS.sub(" ", text or "")) if token]
    return any(token.startswith(word) or token.endswith(word) for token in tokens for word in words)


def marked(value):
    return isinstance(value, str) and value.strip().lower() in REVERSAL_MARK_VALUES


def action(text):
    """The card account's direction an action word states, or None."""
    outs = set(_ACTION_OUT.findall(text or ""))
    ins = set(_ACTION_IN.findall(text or ""))
    if outs and ins:
        # A return or refund of a purchase (消费退款) moves money back in.
        return "in" if outs == {"消费"} and ins - {"还款"} else None
    return "in" if ins else "out" if outs else None


def spending(text):
    """Whether the wording names a posting that takes money out: "spend", "interest" or None."""
    text = text or ""
    if reversal(text) or "退" in text or _SPENDING.search(text) and _NOT_SPENT.search(text):
        return None
    return "spend" if _SPENDING.search(text) else "interest" if _INTEREST.search(text) else None


def names_debt(*texts):
    """Whether a posting's words name a debt of any kind, the account's own or not."""
    return any(_DEBT.search(_BANK_NAME.sub("", text or "")) for text in texts)


def cash_drawn(text):
    """Whether the bank's class of a posting ends in cash drawn: ATM取款, not 取现还款."""
    return spending(text) == "spend" and bool(re.search(r"(?:取现|取款)(?=$|\W)", text))


def names_interest(*texts):
    return any(_ANY_INTEREST.search(text or "") for text in texts)


def earned(*texts):
    """Whether a posting's words can only name interest received."""
    return any(_EARNED.search(text or "") for text in texts) and not any(_NOT_EARNED.search(text or "") for text in texts)


def _stated(text):
    """The text without what it says is not in the table (不含信用卡交易)."""
    return _NOT_HERE.sub("", text)


def balance_kind(cells):
    """What the header or preamble says the balances are: "held", "owed", "unclear" or None. Only a deposit no
    word speaks against is "held": whatever names a debt, wherever it stands (代扣贷款账户), leaves it "unclear"."""
    texts = [_BANK_NAME.sub("", _stated(text)) for text in cells if isinstance(text, str) and text]
    held = any(_HELD_TABLE.search(_PAID_BY.sub("", _PAID_FROM.sub("", text))) for text in texts)
    owed = any(_OWED_TABLE.search(_PAID_BY.sub("", text)) for text in texts)
    if owed and not held:
        return "owed"
    return "unclear" if any(_DEBT.search(text) for text in texts) else "held" if held else None


def repayment_only(text):
    """还款 alone: a card repayment, or a debit account's payment to its card."""
    return set(_ACTION_IN.findall(text or "")) == {"还款"} and not _ACTION_OUT.search(text or "")


def card_ledger(cells):
    """Whether header or preamble cells mark a credit card or other liability ledger."""
    texts = [_stated(text) for text in cells if isinstance(text, str) and text]
    if any(marker in text for text in texts for marker in CARD_MARKERS):
        return True
    return (any(name in text for text in texts for name in CARD_LAST4)
            and any(name in text for text in texts for name in CARD_POSTING_DATE))


# F6: flag writings whose meaning is unique.
FLAG_IN = frozenset(("存", "汇入", "来账", "+"))
FLAG_OUT = frozenset(("取", "汇出", "往账", "-"))
CODE_BASIS = "source_code_balance_chain"
CODE_CONVENTION = "收付代码按整份文件的余额链统一认定"
# A negative beside a written flag, read as the same rows of its own ledger
# whose balances prove them (flag_outcomes).
PEER_BASIS = "source_flagged_negative_balance_chain"
PEER_CONVENTION = "收付标志与负号按同一张表、同一账户里余额已证明的同类行认定"
# A written flag its own ledger's balances contradict (flagged_books).
BOOK_BASIS = "source_flag_reversed_by_balances"
BOOK_CONVENTION = "本账户收付标志整本与余额变动相反，按余额认定：标收入的为付出，标支出的为收入"
BOOK_CONFLICT = "balance_direction_conflict"
BOOK_REASON = "收付标志与本账户余额变动相反，原表不足以认定哪一边正确"
# Spending lowers money held and raises money owed (a card, a loan). Interest
# raises both, but only a deposit pays under one percent a year. Wages say
# nothing (an employer pays them), nor does 服务费 (a shop receives it).
_SPENDING = re.compile("消费|零售交易|取现|取款|手续费|年费|工本费|短信费")
# 消费贷款收回, 取现还款, 零售交易入账, 年费减免: money coming back, or the kind of loan.
_NOT_SPENT = re.compile("贷|还款|归还|偿还|还本|收回|入账|返|减免|抵扣|冲|消费(?:金融|分期)")
_INTEREST = re.compile("(?<![贷借]款)结息|存款利息")
# Interest an account is paid, never one it pays: no tax, charge, loan or overdraft.
_EARNED = re.compile("结息|入息|收息|利息收入|存款利息")
_NOT_EARNED = re.compile("扣|税|付|支出|转出|划出|代缴|贷|借|透支|还|欠|罚|退|冲|未|不")
_HELD_TABLE = re.compile("储蓄|活期|借记卡")
_OWED_TABLE = re.compile("(?<!存)贷款|(?<=[一-龥])(?<![借存])贷账?户|贷记卡|信用卡")
_DEBT = re.compile("贷款|贷记|贷账?户|透支|信用(?!代码)|授信|融资|借款|欠款|垫款|按揭")
_ANY_INTEREST = re.compile("(?<!信)息")
_BANK_NAME = re.compile("储蓄(?:银行|所|网点|支行|分行)|信用(?:合作)?(?:联合)?(?:联)?社")
_NOT_HERE = re.compile("(?:不含|不包括|不包含|除外|非)[^，,。；;、)）]*")
# The headings of a bank's own classification of a posting: read before its free summary.
KIND_HEADINGS = frozenset(("交易类型", "交易种类", "交易类别", "业务类型", "业务种类", "业务类别"))
_TITLE = re.compile("明细|流水|账单|对账单|清单|账户|账号|卡号|户名")
# What changes from page to page of one statement, and the foot of a page: neither names another table.
_PAGE = re.compile(r"[第共]?\s*\d+\s*(?:页|/\s*\d+)|页[码次]\s*[:：]?\s*\d+(?:\s*/\s*\d+)?|\d{4}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}\s*日?"
                   r"|\d{1,2}:\d{2}(?::\d{2})?|[-+]?[\d,]+\.\d{2}(?!\d)|\s+")
_FOOT = re.compile("余额|合计|小计|总计|总额|笔数|打印|页$")
# An account money is paid from or to is not the one the table lists.
_PAID_BY = re.compile("(?:扣款|还款|付款|划款|代扣|转出|转入|约定|绑定|关联)[^，,。；;、)）]*")
_PAID_FROM = re.compile("(?:使用|通过|用|从|以)[^，,。；;、)）]*(?=扣款|还款|付款|划款|代扣)")


# Beside an account number read whole, only another currency, a kind of deposit or debt, or further digits
# name another table: a page may or may not write the yuan, the holder or the branch again.
_YUAN = r"(?:CNY|RMB|人民币)"
_HOLDER = re.compile(r"(?:户名|姓名|(?:账户|帐户|客户|户主)名称)\s*:\s*[^\s,;|/()]*[\s,;|/()]*")
_APART = re.compile(r"[0-9*]+|[A-Za-z$€£]+|[一-龥]{0,3}[元币圆金汇钞]|定期|活期|通知|理财|保证|贷|信用|透支|借记|基金|证券"
                    "|一本通|积分|零存|整存|大额|存单|钱包|结构|冻结")


def _named(text):
    """What one title cell names, under readings that read an own number whole."""
    from .table_import import _foreign_currency_alternatives
    before, number, after = split_own_number(text)
    if not number:
        return _PAGE.sub("", before)
    before = re.sub(_YUAN + r"户?[\s\-_/:]*$", "", _HOLDER.sub("", before), flags=re.IGNORECASE)
    after = re.sub(_YUAN, " ", _PAGE.sub(" ", _HOLDER.sub(" ", after)), flags=re.IGNORECASE)
    return _PAGE.sub("", before), number, *sorted({
        *_APART.findall(after.upper()), *re.findall(_foreign_currency_alternatives(), after)})


def titles(cells, *, whole=False):
    """What names a table or its account, as a title above a header does.

    whole: an own number is read whole (table-structure-reading-v9), so a later
    page that writes it otherwise names the same table (_named).
    """
    return {_named(text) if whole else _PAGE.sub("", text) for text in cells
            if isinstance(text, str) and _TITLE.search(text) and not _FOOT.search(text.strip())}


_FLAG_NOTE = re.compile(r"^(?P<main>[^()（）]+)[(（](?P<note>[^()（）]+)[)）]$")


def flag_word(value):
    """'in' or 'out' for a flag writing the established words miss, or None."""
    from .table_import import _IN, _OUT
    def plain(text):
        word = re.sub(r"\s+", "", text or "")
        return ("in" if word in _IN or word in FLAG_IN else "out" if word in _OUT or word in FLAG_OUT else None)
    word = plain(value)
    if word:
        return word
    found = _FLAG_NOTE.match(re.sub(r"\s+", "", value or ""))
    if found and plain(found["main"]) and plain(found["main"]) == plain(found["note"]):
        return plain(found["main"])
    return None


def perspective_note(texts):
    """Whether a sheet holds a non-closed note on perspective or sign."""
    from . import table_sign_declarations
    for text in texts:
        if (isinstance(text, str) and _SIGN_WORDS.search(text) and _PERSPECTIVE.search(text)
                and table_sign_declarations.parse(text) is None):
            return True
    return False


def _status(status, *, direction=None, basis=None, candidates=("in", "out"), flag=None, held=False,
            sign_read=False, positive_candidate=False, contradiction=False, column=None, blocked=False):
    return {"status": status, "direction": direction, "basis": basis, "candidates": set(candidates), "flag": flag,
            "held": held, "sign_read": sign_read, "positive_candidate": positive_candidate,
            "contradiction": contradiction, "column": column, "blocked": blocked}


def classify(*, negative, flag, signed, sign_direction, off, text, coded, mark=False):
    """Pass-one status of a row with one amount column (D4 steps 2 and 3).

    signed: an explicit signed header or a closed declaration gave
    ``sign_direction``; a plus sign is a claim there. coded: the coded trial
    CSV, whose cross-checked reading stands except for a held negative.
    mark: the row's 是否冲正 cell marks a reversal.
    """
    held = mark or negative and (reversal(text) or refund(text))
    # Pass two reads this row again (flag_outcomes): what a minus beside a
    # flag means is the table's own usage, not one row's.
    reread = {"flagged_negative": bool(negative and flag and not coded and not (signed and not held))}
    if coded:
        if not negative or flag != sign_direction:
            return None
        return (_status(UNDECIDED, flag=flag, held=True) if held else
                _status(DECIDED, direction="out", basis="explicit_direction", flag=flag, sign_read=True))
    if signed and not held:
        if flag and flag != sign_direction:
            return {**_status(CONFLICT_STATUS, candidates=(flag, sign_direction), flag=flag, contradiction=True),
                    "claim": True}
        return _status(DECIDED, direction=sign_direction, flag=flag,
                       basis="explicit_direction" if flag else "explicit_signed_amount")
    if not negative and flag and not mark:
        return _status(DECIDED, direction=flag, basis="explicit_direction", flag=flag)
    if off or held:
        return {**_status(UNDECIDED, flag=flag, held=held), **reread}
    if negative:
        if flag == "in":
            return {**_status(CONFLICT_STATUS, flag=flag, contradiction=True), **reread}
        if flag is None and blocked(text, True):
            return _status(UNDECIDED, blocked=True)
        return {**_status(DECIDED, direction="out", flag=flag, sign_read=True,
                          basis="explicit_direction" if flag else SIGN_BASIS), **reread}
    if blocked(text, False):
        return _status(UNDECIDED, blocked=True)
    return _status(UNDECIDED, positive_candidate=True)


def classify_columns(*, flag, column, negative, mark=False):
    """Pass-one status of a row whose amount sits in a 收入 or 支出 column (D4 step 1).

    Pass one reads a positive by its column and a negative the other way;
    pass two corrects a column whose majority is negative (sign as notation).
    mark: the row's 是否冲正 cell marks a reversal; it looks for its original
    by D6 as in one amount column (M8), then the chain, then 2+1.
    """
    direction = ("in" if column == "income" else "out") if not negative else ("out" if column == "income" else "in")
    if mark:
        return _status(UNDECIDED, flag=flag, held=True, column=column)
    if flag and flag != direction:
        return _status(CONFLICT_STATUS, candidates=(flag, direction), flag=flag, contradiction=True, column=column)
    return _status(DECIDED, direction=direction, flag=flag, column=column,
                   basis="explicit_direction" if flag else "split_amount")


def overridden(sign, override):
    """Apply pass two's decision for this row."""
    if sign is None or override is None:
        return sign
    if override[0] == "direction":
        return {**sign, "status": DECIDED, "direction": override[1], "basis": override[2],
                "candidates": {override[1]}, "forced": True, "breakpoint": len(override) > 3 and override[3]}
    if override[0] == "pair":
        return {**sign, "status": PAIRED, "pair": override[1], "forced": True}
    status = CONFLICT_STATUS if override[1] in {CONFLICT, "conflicting_direction"} else UNDECIDED
    return {**sign, "status": status, "direction": None, "forced": override[1]}


TWO_ENDED_REASON = "两端式表的负数没有本方一侧作参照，收付方向原据不足"


def question(candidates, cells, reason, field="direction"):
    """The registered 2+1 question: the cells it needs and the directions it may choose.

    field "direction" chooses the own account's in/out; "orientation" chooses
    whether a two-ended row moved as listed (payer to payee) or reversed."""
    return json.dumps({"policy": QUESTION_POLICY, "field": field, "candidates": sorted(candidates),
                       "cells": cells, "reason": reason,
                       "rules": ["column", "flag_and_sign", "balance_chain"]},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def valid_question(value):
    try:
        item = json.loads(value)
    except (TypeError, ValueError):
        return False
    choices = {"direction": {"in", "out"}, "orientation": {"as_listed", "reversed"},
               "status": {"counted", "not_counted"}}.get(
        item.get("field") if isinstance(item, dict) else None)
    return (isinstance(item, dict) and item.get("policy") == QUESTION_POLICY and choices is not None
            and isinstance(item.get("candidates"), list) and set(item["candidates"]) <= choices
            and len(item["candidates"]) >= 1 and isinstance(item.get("cells"), list))


def _clock(fact):
    return datetime.fromisoformat(fact["time"])


def _chain_movements(facts, unlocated, breaks):
    """{(path, row): signed movement} the shared balance chain proves (F16).

    One stream per region, own account, card and currency, in physical row
    order (balance_chain.streams); a row the region could not place breaks
    every stream there. Every row is offered both ways (the objective
    balance difference, as the single rule before it), so a written sign is
    compared with what the balances alone prove. A row of the reversal class
    (``breaks``; a decided plain row of a pair is offered only its proven
    movement) and a balance outside the ordinary vocabulary
    (``chain_balance`` false) break the chain in place; a region holding an
    unplaced data row (``unlocated``) is not read.
    """
    from . import balance_chain
    regions = defaultdict(list)
    for fact in facts:
        if (fact["path"], fact["header"]) not in unlocated:
            regions[fact["path"], fact["header"]].append(fact)
    proven = {}
    for members in regions.values():
        rows = []
        for fact in sorted(members, key=lambda item: item["row"]):
            key = (fact["currency"], fact["own"], fact["card"]) if fact["own"] and fact["currency"] else None
            amount = Decimal(fact["amount"]) if fact.get("amount") is not None else None
            anchored = (fact["status"] == DECIDED and fact.get("direction") in {"in", "out"}
                        and not fact.get("reversal") and not fact.get("held") and not fact.get("flagged_negative"))
            if ((((fact["path"], fact["row"]) in breaks) and not anchored) or amount is None
                    or fact.get("balance") is None or not fact.get("chain_balance")):
                entry = balance_chain.Entry(None, ())
            else:
                stamp = _clock(fact) if fact.get("time") else None
                if (fact["path"], fact["row"]) in breaks:
                    # A plain row of a D6 pair (no reversal words, not held)
                    # keeps its place with its one proven movement: the chain
                    # never settles it, only reads past it.
                    options = (amount if fact["direction"] == "in" else -amount,)
                else:
                    options = (amount, -amount) if amount else (amount,)
                entry = balance_chain.Entry(Decimal(fact["balance"]), options,
                                            balance_chain.clock(stamp, bool(fact.get("utc"))))
            rows.append((key, fact, entry))
        for number, stream in enumerate(balance_chain.streams(rows).values()):
            chain = balance_chain.analyse(entry for _, entry in stream)
            for (fact, _), movement in zip(stream, chain.movement):
                if fact is not None and movement:
                    proven[fact["path"], fact["row"]] = movement
            # A reversal reads its own movement from the row right before it,
            # strictly earlier, whose balance is readable (a refused pair's
            # original fell 100 -> 89, the reversal rose 89 -> 99: 10.00
            # received; review B3: a reversal the strict pairing refuses goes
            # on to the chain), unless that row may be its original (same
            # amount, no direction of its own). It never settles that row and
            # never links past itself (S0's time-predecessor reading).
            for (earlier, _), (fact, _) in zip(stream, stream[1:]):
                if (fact is None or earlier is None or not fact.get("reversal")
                        or (fact["path"], fact["row"]) in proven or fact.get("balance") is None
                        or not fact.get("chain_balance") or earlier.get("balance") is None
                        or not earlier.get("chain_balance")):
                    continue
                if (earlier["amount"] == fact["amount"] and not earlier.get("reversal")
                        and earlier["status"] != DECIDED):
                    continue  # A possible original: never read against.
                if earlier["status"] == "other" or earlier.get("status_unknown"):
                    continue  # Frozen, authorised only or not read: no balance to read from.
                if (fact["path"], fact["row"]) not in breaks and not earlier.get("reversal") \
                        and (earlier["path"], earlier["row"]) not in breaks:
                    continue  # An ordinary link: the chain itself read it.
                clocks = [balance_chain.clock(_clock(item) if item.get("time") else None, bool(item.get("utc")))
                          for item in (earlier, fact)]
                if (None in clocks or clocks[0][0] != clocks[1][0] or clocks[0][2] or clocks[1][2]
                        or not clocks[0][1] < clocks[1][1]):
                    continue  # Only a unique, strictly earlier row (no shared clock).
                change = Decimal(fact["balance"]) - Decimal(earlier["balance"])
                if change and change.copy_abs() == Decimal(fact["amount"]):
                    proven[fact["path"], fact["row"]] = change
    return proven


def chain_breaks(facts, paired=()):
    """The reversal class the balance chain never settles and breaks at (F69),
    as this reading recognises it: a row of a pair, and a reversal with each
    row beside it with its amount and no direction of its own (a possibly
    reversed row) or another row with its amount and transaction number,
    which is then of the class too. A
    decided plain row of a pair keeps its proven movement in the chain
    (_chain_movements); a reversal with no possible original is read like
    any row. The import's chain pass reads it for rows whose
    marks the strict pairing writes only after the parse."""
    breaks = set(paired)
    for members in _scopes(facts):
        for index, fact in enumerate(members):
            if not fact.get("reversal"):
                continue
            possible = [item for item in _beside(members, index)
                        if item["amount"] == fact["amount"] and not item.get("reversal") and item["status"] != DECIDED]
            named = _same_number(members, fact)
            if possible or named or (fact["path"], fact["row"]) in breaks:
                breaks.add((fact["path"], fact["row"]))
                # Its possible originals: beside it, or anywhere in its ledger
                # under its number and amount (a row between them changes
                # nothing: review of 2668a06, high 1).
                breaks.update((item["path"], item["row"]) for item in (*possible, *named))
            # A reversal with no original beside it and no pair reverses
            # nothing the chain could settle: its own balance difference reads
            # it (S0, review H1 乙: 100 -> 104 reads -4.00 冲正 as 4.00 in).
    return breaks


def chain_direction(fact, proven, *, liability=False):
    """The balance chain's direction for one row, with its basis, or (None, None).

    The same-row before/after book balances, then the shared balance chain
    (``proven``, from _chain_movements). A liability (credit card) balance is
    owed money: it rises with a payment out (F53).
    """
    flip = {"in": "out", "out": "in"} if liability else {"in": "in", "out": "out"}
    if fact.get("witness"):
        return flip[fact["witness"]], WITNESS_BASIS
    if CHAIN and proven:
        movement = proven.get((fact["path"], fact["row"]))
        if movement:
            return flip["in" if movement > 0 else "out"], RUNNING_BASIS
    return None, None


def _read(fact, majorities):
    """The direction a row is read in before D6: its column's reading (the
    written column, reversed for a sign against the column's majority); in
    one amount column its flag (M1: 100 出 and -100 出 read alike) or its
    sign. A held negative with a flag (-20 出 冲正) reverses that flag."""
    if fact["column"]:
        written = "in" if fact["column"] == "income" else "out"
        majority = majorities.get((fact["path"], fact["header"], fact["column"]))
        return written if majority in (None, fact["sign"]) else ("out" if written == "in" else "in")
    if fact["flag"]:
        return ("out" if fact["flag"] == "in" else "in") if fact["held"] and fact["sign"] == "-" else fact["flag"]
    return "in" if fact["sign"] == "+" else "out"


_PAIRABLE_REASONS = frozenset((None, CONFLICT, "conflicting_direction", "negative_amount", "missing_direction",
                               "balance_direction_conflict"))
_BLANK_NUMBERS = frozenset(("无", "空", "n/a", "na", "null", "none", "nil", "-", "--", "/", "—", "——"))


def placeholder_number(number):
    """Whether an issued number is a placeholder, not an identity: blank, a
    blank substitute (无, N/A, -), only zeros and separators (0000, 00-00) or
    one non-alphanumeric character repeated (----, ////, ****). A short real
    number (1, 8888, AAAA) is evidence. A placeholder is no evidence for D6."""
    text = (number or "").strip().lower()
    return (not text or text in _BLANK_NUMBERS or not text.strip("0-_./ ")
            or len(set(text)) == 1 and not text[0].isalnum())


def _book(fact):
    """One own account and currency of one file, whichever printed header a row stands under."""
    return fact["path"], fact["own"], fact["currency"]


def _reversal_pairs(facts, ledgers, taken=(), doubts=None):
    """{(path, row): its partner's row}: each row that says it reverses another, with the row it takes back.

    2026-12-24: a row whose summary, remark, kind or mark column says 冲正 (REVERSAL_WORDS) is a reversal; one
    that does not is none, whatever its number, its minus or the balances, and counts. The original is a row of
    the same book and amount, before it or at its moment, with the same counterparty or one side blank, and
    that the balances do not deny: the row whose number the text names, else one of the reversal's own number,
    else the nearest; of an earlier day, with nothing but amount and party to tie it, only where it stands just
    before the reversal, at most a week, and the balance returns to what it was, or where both rows name that party, and of more than a day before only where every row of the amount does. Where none can be told, the
    reversal counts and is marked for 2+1. ``doubts`` receives {(path, row): the row it may take back} of each 冲账
    whose original only the party speaks against."""
    found, taken, apart_from = {}, set(taken), {}
    books, copies = defaultdict(list), defaultdict(list)
    for fact in facts:
        if _pairable(fact):
            books[_book(fact), fact["amount"]].append(fact)
    numbers = {(fact["path"], fact["number"]) for fact in facts if fact["number"]}

    def named(fact):
        number = fact.get("original_number")
        return number if number and (fact["path"], number) in numbers else None

    def numbered(fact):
        # A short counter starts again each day.
        number = fact["number"]
        return None if placeholder_number(number) else (number, None if _serial(number) else fact["time"][:10])

    def another(original, back):
        """Whether the text of the reversal names the number of another row, in the table or not (2026-12-24)."""
        return bool(back.get("original_number") and _another_number(back["original_number"], original["number"]))

    def tied(original, back):
        return (original["number"] and original["number"] == named(back)
                or numbered(original) and numbered(original) == numbered(back))

    def unlikely(original, back):
        """A row with a later clock than its reversal; and of rows that share no number, where the page puts the
        original last or the balance says that what was taken back is not in the table (2026-12-24)."""
        if original["time"] > back["time"] and not original.get("midnight") and not back.get("midnight"):
            return True
        return not tied(original, back) and (ledgers.behind(original, back) or ledgers.unmoved(original, back))

    def apart(original, back):
        """How many days apart, with no number to tie them and no balance returned to. Where no row is between, equal
        amounts always return it: that ties a row that says 冲正 to one of the week before, never a 冲账. A bank gives
        a number out again, so beyond the next day only the one the text names ties them."""
        days = _days(original, back)
        if back.get("reversal") and days <= ADJACENT_DAYS and ledgers.next_to(original, back) and ledgers.returned(original, back):
            return 0
        if (tied(original, back) if days == 1 else original["number"] and original["number"] == named(back)) or (
                ledgers.place(back) - ledgers.place(original) != 1 and ledgers.returned(original, back)):
            return 0
        return days

    def alone(original, back, rows):
        """Whether no row of the amount before the reversal moved as the original did to another party, or to none
        it names."""
        return not any(other is not back and not _same_party(other, back) and ledgers.moment(other) <= ledgers.moment(back)
                       and (other["path"], other["row"]) not in taken and not other.get("reversal")
                       and ledgers.way(other) == ledgers.way(original) for other in rows)

    def nearest(back, stacks, rows, numbers=False):
        # Of one day, the row the balance returns past comes first, then one written the other way: some banks
        # copy the original's flag onto its reversal, so where no balance says how the reversal moved, a row
        # written the same way may be its original too.
        went, near, best, seen = ledgers.went(back), [], None, []
        written = went or ledgers.way(back)
        for stack in stacks:
            while stack and (stack[-1]["path"], stack[-1]["row"]) in taken:
                stack.pop()
            for original in islice(reversed(stack), REACH):
                moment = ledgers.moment(original)
                if (best and moment[:10] < best[0] and not apart(near[0], back)
                        or numbers and _days(original, back) > 1):
                    break
                other_way = ledgers.way(original) != written
                # -20.00 出 takes 20.00 出 back, where no balance says how it went.
                taken_back = other_way or not went and original["sign"] != back["sign"]
                if (original is back or (original["path"], original["row"]) in taken
                        # Two rows that both say so and moved one way are two reversals.
                        or not other_way and (went or _says(original))
                        # 冲账 alone is no evidence: the balance or the number is, as between rows of two days.
                        or not back.get("reversal") and not (
                            taken_back and not apart(original, back) and (tied(original, back) or ledgers.returned(original, back)))
                        or not _one_party(original, back) or ledgers.refuted(original, back) or ledgers.kept(original, back)
                        or another(original, back) or unlikely(original, back)):
                    continue
                rank = (moment[:10], ledgers.place(original) < ledgers.place(back), ledgers.returned(original, back),
                        other_way, bool(back["counter"]) and original["counter"] == back["counter"], moment)
                seen.append((rank, original))
                if best is None or rank >= best:
                    near = [*near, original] if rank == best else [original]
                    best = rank
        # Several alike in all that is counted: whichever is taken, the same money stays.
        if len({(fact["counter"], fact["counter_name"], fact.get("sub")) for fact in near}) == 1:
            near = [min(near, key=lambda fact: abs(fact["row"] - back["row"]))]
        if near and (days := apart(near[0], back)) and not (
                all(_same_party(other, back) for other in near) and (days == 1 or alone(near[0], back, rows))):
            return None
        if len(near) != 1 or len(best[-1]) == 10:  # Of one day without clocks, the page orders the rows.
            return near[0] if len(near) == 1 else None
        # The balance returns past the last of several payments of one moment whichever of them came back: to
        # another party, on one batch number, each may be the one.
        party, alike = _party(near[0]), (*best[:2], *best[3:])
        return near[0] if all(_party(other) == party for rank, other in seen if (*rank[:2], *rank[3:]) == alike) else None

    def written_otherwise(back, day):
        """The one row of the day that moved the amount the other way before the reversal and whose party, written
        another way, may be the same: the balance returns past it, or it stands just before and no balance is written.
        A 冲账 says less: the balance or the number ties it to the row, which is a doubt where the two plainly name
        two parties."""
        moved = ledgers.went(back)
        went = moved or ledgers.way(back)
        before = [] if named(back) else [
            original for original in day if (original["path"], original["row"]) not in taken and not _says(original)
            and ledgers.moment(original) <= ledgers.moment(back)
            and (ledgers.way(original) != went or not moved and original["sign"] != back["sign"]) and not ledgers.refuted(original, back) and not ledgers.kept(original, back)
            and not another(original, back) and not unlikely(original, back)]
        if not back.get("reversal"):
            before = [original for original in before if tied(original, back) or ledgers.returned(original, back)]
            before = [original for original in before if _may_be_one(original, back)] or before
        if len({_printed(original) for original in before}) != 1:
            return None
        if not _may_be_one(before[0], back):
            if not back.get("reversal"):
                apart_from[back["path"], back["row"]] = before[0]["row"]
            return None
        if not back.get("reversal"):
            return before[0]
        blank = None in (ledgers.balance(before[0]), ledgers.balance(back))
        return before[0] if ledgers.returned(before[0], back) or (
            blank and ledgers.place(back) - ledgers.place(before[-1]) == 1) else None

    def pair(back, original):
        """Of a row printed again, the copy nearest the reversal is taken: each printing keeps its own pair."""
        original = min((other for other in copies[_book(original), _says(original), _printed(original)]
                        if (other["path"], other["row"]) not in taken and other is not back),
                       key=lambda other: abs(other["row"] - back["row"]))
        for one, other in ((original, back), (back, original)):
            found[one["path"], one["row"]] = other["row"]
            taken.add((one["path"], one["row"]))

    def sweep(rows, originals, wanted, worded=False, numbers=False):
        """Once through the rows of a book and amount in time: every original waits under its keys."""
        waiting = defaultdict(list)
        for _, together in groupby(rows, key=ledgers.moment):
            together = list(together)
            for fact in together:
                if worded or not fact.get("reversal"):
                    for key in originals(fact):
                        waiting[key].append(fact)
            for back in together:
                if not _says(back) or (back["path"], back["row"]) in taken:
                    continue
                original = nearest(back, [waiting[key] for key in wanted(back) if key in waiting], rows, numbers)
                if original is not None:
                    pair(back, original)

    for rows in books.values():
        if len(rows) < 2 or not any(map(_says, rows)):
            continue
        rows.sort(key=lambda fact: (ledgers.moment(fact), fact["row"]))
        for fact in rows:
            copies[_book(fact), _says(fact), _printed(fact)].append(fact)
        sweep(rows, lambda fact: (fact["number"],), lambda back: (named(back),) if named(back) else ())
        for worded in (False, True):
            sweep(rows, lambda fact: (numbered(fact),), lambda back: (numbered(back),) if numbered(back) and not named(back) else (),
                  worded, numbers=True)
        sweep(rows, lambda fact: (None, fact["counter"]),
              lambda back: () if named(back) else (back["counter"], "") if back["counter"] else (None,))
        left = [fact for fact in rows if _says(fact) and (fact["path"], fact["row"]) not in taken]
        days = defaultdict(list)
        for fact in rows if left else ():
            days[fact["time"][:10]].append(fact)
        for back in left:
            if original := written_otherwise(back, days[back["time"][:10]]):
                pair(back, original)
    if doubts is not None:
        doubts.update({key: row for key, row in apart_from.items() if key not in found and (key[0], row) not in taken})
    return found


def _of_failed(facts, failed, ledgers, paired):
    """``({(path, row): the failed row}, apart)``: each 冲正 whose original, under its own number or the one its text
    names, the table itself says failed. Nothing was paid, so nothing came back and the 冲正 counts nowhere, unless
    the balances say that something moved or leave it open. ``apart``: every such 冲正, counted or not, which takes
    back no other payment, as the second try that went through: only a balance that returns past that one says so."""
    found, apart, waiting, used = {}, set(), defaultdict(list), set()
    rows = {(fact["path"], fact["row"]): fact for fact in facts}
    for fact in failed:
        if not fact.get("reversal") and not placeholder_number(fact["number"]):
            waiting[_book(fact), fact["amount"], fact["number"]].append(fact)
    for back in sorted(facts, key=_order) if waiting else ():
        key, named = (back["path"], back["row"]), back.get("original_number")
        if not back.get("reversal") or not _pairable(back):
            continue
        number, taken = named or back["number"], rows.get((back["path"], paired.get(key)))
        alike = [fact for fact in waiting.get((_book(back), back["amount"], number), ())
                 if fact["time"] and fact["time"] <= back["time"]
                 # A short counter starts again each day, and a bank gives a number out again.
                 and _days(fact, back) <= (0 if not named and not _serial(back["number"]) else 1 if not named else 3650)
                 and (_read(fact, ledgers.majorities) != ledgers.way(back) or fact["sign"] != back["sign"])
                 and not (fact.get("sub") and back.get("sub") and fact["sub"] != back["sub"])
                 and _may_be_one(fact, back)]
        if not alike or taken and (taken["number"] == number or ledgers.returned(taken, back)):
            continue
        apart.add(key)
        # The nearest before it, whichever way the table is printed; a payment is taken back once.
        original = max((fact for fact in alike if (fact["path"], fact["row"]) not in used), key=_order, default=None)
        if original and ledgers.went(back) is None and ledgers.idle(original, back):
            used.add((original["path"], original["row"]))
            found[key] = original["row"]
    return found, apart


def _bare_number(number):
    """A number without what separates its digits and the zeros before it."""
    return re.sub(r"[^0-9a-z]", "", (number or "").lower()).lstrip("0")


def _another_number(stated, number):
    """Whether the number a text states is plainly not the row's: neither a part of the other, whatever separates its
    digits. A text may cut or mask a number, or leave out its leading zeros; six digits or fewer are a counter's, whole."""
    one, two = _bare_number(stated), _bare_number(number)
    if one and two and min(len(one), len(two)) <= 6:
        return one != two
    return bool(one and two) and not (one.startswith(two) or one.endswith(two) or two.startswith(one) or two.endswith(one))


def _one_number(first, second):
    """Whether two rows bear one issued number: a short counter starts again each day."""
    number = first["number"]
    return (not placeholder_number(number) and number == second["number"]
            and (bool(_serial(number)) or bool(first["time"] and second["time"]) and first["time"][:10] == second["time"][:10]))


def _of_waiting(facts, failed, ledgers, paired):
    """The (path, row) of each 冲正 that may as well take back another row than the payment it is paired with, which no
    number and no balance that returns past it tie to it: a row whose own status leaves open whether it went through,
    unless it is an earlier state of that very payment; or the row whose number the text of the 冲正 names, or whose
    long number it bears, though that row failed or its account, currency, direction, time or amount does not read.
    It counts and is marked, and that payment counts too (2026-12-24)."""
    waiting, bearing, counters = defaultdict(list), defaultdict(list), defaultdict(list)
    wanted = {(back["path"], back.get("original_number") or back["number"]) for back in facts
              if back.get("reversal") and (back.get("original_number") or _serial(back["number"]))}
    counted = {(back["path"], _bare_number(back["original_number"])) for back in facts
               if back.get("reversal") and back.get("original_number") and not _serial(back["original_number"])}
    flagged = {(fact["path"], fact["header"]) for fact in facts if fact["flag"]} if wanted else ()
    for fact in (*facts, *failed):
        if _says(fact):
            continue
        if (fact["path"], fact["number"]) in wanted:
            bearing[fact["path"], fact["number"]].append(fact)
        if counted and fact["time"] and (counter := (fact["path"], _bare_number(fact["number"]))) in counted:
            counters[counter].append(fact)
        if not fact["own"]:
            continue
        if fact.get("reason") == "unknown_status" and fact["time"] and fact["sign"] in {"+", "-"}:
            waiting[_book(fact), fact["amount"]].append(fact)
    rows, unsure = {(fact["path"], fact["row"]): fact for fact in facts} if waiting or bearing or counters else {}, set()

    def opposite(fact, back):
        return _read(fact, ledgers.majorities) != ledgers.way(back) or fact["sign"] != back["sign"]

    def earlier(fact, back):
        if _book(fact) != _book(back) or (fact["path"], fact["row"]) not in ledgers.line:
            # The page order of a failed row, or of one whose book does not read, is not known within a moment.
            moment = ledgers.moment(back)
            return fact["time"][:len(moment)] <= moment
        return (ledgers.moment(fact), ledgers.place(fact)) < (ledgers.moment(back), ledgers.place(back))

    def original(fact, back):
        """Whether a row of the number the reversal states may be its original, what does not read left open."""
        if any(fact[part] and fact[part] != back[part] for part in ("own", "currency")) or fact["time"] and not earlier(fact, back):
            return False
        if back.get("original_number"):
            return True
        # A number is used again after days, and a fee may bear the reversal's: neither is its original.
        undirected = not fact["column"] and not fact["flag"] and (fact["path"], fact["header"]) in flagged
        return ((not fact["time"] or _days(fact, back) <= 1)
                and (fact["amount"] is None or Decimal(fact["amount"]) >= Decimal(back["amount"]) and (undirected or opposite(fact, back))))
    for key, partner in paired.items() if waiting or bearing or counters else ():
        back, taken = rows[key], rows.get((key[0], partner))
        if taken is None or not back.get("reversal") or taken.get("reversal") or ledgers.returned(taken, back):
            continue
        named = back.get("original_number")
        number = named or back["number"]
        if _bare_number(named) and _bare_number(named) == _bare_number(taken["number"]):
            # A short counter starts again each day: a later row of that number is likelier the one named.
            if not _serial(named) and any(fact["time"][:10] > taken["time"][:10] and original(fact, back)
                                          for fact in counters.get((back["path"], _bare_number(named)), ())):
                unsure.add(key)
            continue
        if not named and _one_number(taken, back):
            continue
        for fact in waiting.get((_book(back), back["amount"]), ()):
            # With no number to say so, a row of a day before the payment's is less likely its original.
            if (earlier(fact, back) and _days(fact, back) <= ADJACENT_DAYS and not _one_number(fact, taken)
                    and (fact["time"][:10] >= taken["time"][:10] or fact["number"] == number and not placeholder_number(number))
                    and opposite(fact, back) and not (fact.get("sub") and back.get("sub") and fact["sub"] != back["sub"])
                    and _may_be_one(fact, back)):
                unsure.add(key)
                break
        if taken["number"] != number and any(
                fact is not taken and original(fact, back) for fact in bearing.get((back["path"], number), ())):
            unsure.add(key)
    return unsure


class Ended(NamedTuple):
    """A row of a table that writes the payer and the payee of every row, as two_ended reads it."""
    path: str
    row: int
    ends: tuple
    amount: str
    negative: bool
    currency: str
    number: str
    time: str
    reversal: bool
    original_number: str
    waits: bool = False


def two_ended(facts, numbers=()):
    """The pairs and marks of a table that writes both ends of every row, {"direction", "marks"}, or None.

    ``numbers``: (path, number) of the rows that failed or wait, which are no original. No balance speaks here, so a
    冲正 takes back a row between its two ends: the one its text names, else one of its own number, and only where no
    other row of the table bears that number the nearest of its day, else the only one before it. A minus copies the
    payment's ends; a plain amount may copy them or turn them, and where rows of both ways stand before it, neither
    is taken."""
    if not any(fact.reversal for fact in facts):
        return None
    pending = defaultdict(list)
    for fact in facts:
        if fact.waits and not fact.reversal and any(fact.ends):
            # An end left blank speaks for no other party.
            pending[fact.path, fact.currency, fact.amount, frozenset(fact.ends) if all(fact.ends) else None].append(fact)
    facts = [fact for fact in facts if not fact.waits]
    groups, bearing, direction, marks = defaultdict(list), defaultdict(set), {}, {}
    for key in numbers:
        bearing[key].add("")
    for fact in facts:
        if all(fact.ends):
            groups[fact.path, fact.currency, fact.amount, frozenset(fact.ends)].append(fact)
        if not fact.reversal and fact.number:
            bearing[fact.path, fact.number].add(fact.time[:10])

    def pair(back, original):
        for one, other, role in ((back, original, "reversal"), (original, back, "reversed")):
            direction[one.path, one.row] = ("pair", other.row)
            marks[one.path, one.row] = {"role": role}

    def free(fact):
        return (fact.path, fact.row) not in direction

    def contested(original, back):
        """Whether a row that waits, no earlier state of the original, may be what the reversal takes back."""
        return any((fact.time, fact.row) < (back.time, back.row) and fact.time[:10] >= original.time[:10]
                   and _apart(fact, back) <= ADJACENT_DAYS
                   and all(not end or end == own or not back.negative and end in back.ends for end, own in zip(fact.ends, back.ends))
                   and (placeholder_number(fact.number) or fact.number != original.number)
                   for ends in (frozenset(back.ends), None) for fact in pending.get((back.path, back.currency, back.amount, ends), ()))

    for rows in groups.values():
        if not any(fact.reversal for fact in rows):
            continue
        rows.sort(key=lambda fact: (fact.time, fact.row))
        issued, unnumbered = defaultdict(list), set()
        for fact in rows:
            if not fact.reversal and not fact.negative and not placeholder_number(fact.number):
                issued[fact.number].append(fact)
        for back in rows:  # Those a number ties come first: what they take back is no other's original.
            if not back.reversal:
                continue
            number = back.original_number or back.number
            near = [fact for fact in issued.get(number, ()) if free(fact) and fact.time <= back.time
                    and (not back.negative or fact.ends == back.ends)
                    and (back.original_number or _apart(fact, back) <= bool(_serial(number)))]
            if near and len({fact.ends for fact in near}) == 1:
                pair(back, near[-1])
            elif not back.original_number and not near and (placeholder_number(number) or not (
                    bearing[back.path, number] if _serial(number) else bearing[back.path, number] & {"", back.time[:10]})):
                unnumbered.add(back.row)
        waiting = defaultdict(list)
        for _, moment in groupby(rows, key=lambda fact: fact.time) if unnumbered else ():
            moment = list(moment)
            for fact in moment:
                if not fact.reversal and not fact.negative and free(fact):
                    waiting[fact.ends].append(fact)
            for back in moment:
                if back.row not in unnumbered:
                    continue
                stacks = [stack for ends, stack in waiting.items() if stack and (not back.negative or ends == back.ends)]
                if len(stacks) == 1 and (not _apart(stacks[0][-1], back) or len(stacks[0]) == 1) and not contested(stacks[0][-1], back):
                    pair(back, stacks[0].pop())
    for fact in facts:
        if fact.reversal and free(fact):
            marks[fact.path, fact.row] = {"role": "reversal", "note": UNMATCHED_NOTE, "suspect": (None, "原交易未定")}
    return {"direction": direction, "marks": marks}


def _apart(first, second):
    return (date.fromisoformat(second.time[:10]) - date.fromisoformat(first.time[:10])).days


def _ledger(fact):
    return fact["path"], fact["header"], fact["own"], fact["currency"], fact.get("sub") or ""


_SUBACCOUNT = re.compile(r"[0-9A-Za-z]{5,}[_-]([0-9]{1,6})")


def subaccount(card):
    """The number of the subaccount a card cell ends with (…_2), or ""."""
    found = _SUBACCOUNT.fullmatch(re.sub(r"\s", "", card or ""))
    return found.group(1) if found else ""


def _by_subaccount(facts):
    """Each subaccount keeps a balance of its own: a demand deposit moved whole into a time deposit of the same
    account is two postings, not one taken back (2026-12-24). A row's subaccount parts its ledger only where the
    account writes more than one."""
    written = defaultdict(set)
    for fact in facts:
        if fact.get("sub"):
            written[fact["path"], fact["own"], fact["currency"]].add(fact["sub"])
    for fact in facts:
        if fact.get("sub") and len(written[fact["path"], fact["own"], fact["currency"]]) < 2:
            fact["sub"] = ""


def _serial(number):
    """The letters and digits of a number long enough to name one posting, or "": six at most are a counter that
    starts again or a code of a kind of business, and other writing (网银) is no number."""
    written = re.sub(r"[^0-9A-Za-z]", "", number or "")
    return written if len(written.lstrip("0")) > 6 else ""


class _Ledgers:
    """What the balances of every own ledger of the facts say about a pair in it. ``owing``: the (path, row) of
    ledgers whose balance falls with money in, as a debt does."""

    def __init__(self, facts, majorities, owing=frozenset(), failed=()):
        self.majorities, self.owing = majorities, owing
        # The rows that bear each number, and those the table could not place in an account or a time.
        self.bearing, self.loose = defaultdict(set), defaultdict(list)
        for fact in (*facts, *failed):
            if not fact.get("reversal") and not placeholder_number(fact["number"]):
                self.bearing[fact["path"], fact["number"]].add(fact["row"])
        for fact in facts:
            if not fact["time"] or not fact["own"]:
                self.loose[fact["path"]].append(fact["row"])
        self.rows, self.read = defaultdict(list), {}
        for fact in facts:
            if fact["time"]:
                self.rows[_book(fact)].append(fact)
        # A day that holds a row without a clock is one moment.
        self.days = {(_book(fact), fact["time"][:10]) for rows in self.rows.values() for fact in rows if fact.get("midnight")}

        self.spans = {}
        # The rows of a book in time and, within a moment, down or up the page as its times run, else its balances.
        self.line = {}
        for rows in self.rows.values():
            rows.sort(key=lambda fact: fact["row"])
            falls = (sum((one["time"] > two["time"]) - (one["time"] < two["time"]) for one, two in zip(rows, rows[1:]))
                     or self.follows(rows[::-1]) - self.follows(rows)
                     or self.follows(rows[::-1], False) - self.follows(rows, False))
            rows.sort(key=lambda fact: (self.moment(fact), -fact["row"] if falls > 0 else fact["row"]))
            self.turn(rows)
            self.line.update({(fact["path"], fact["row"]): index for index, fact in enumerate(rows)})

    def turn(self, rows):
        """Rows of one moment that a page prints against its order: turned where every balance then follows, and
        the next moment too."""
        runs, start = [list(run) for _, run in groupby(rows, key=self.moment)], 0
        for run, later in zip(runs, runs[1:]):
            end, before = start + len(run), rows[max(start - 1, 0):start]
            if (len(run) > 1 and self.follows([*before, *run]) < len(before) + len(run) - 1 == self.follows([*before, *run[::-1]])
                    # Of a whole day without clocks, any one row may follow by chance.
                    and (any(self.follows([run[0], *way]) == len(way) for way in (later, later[::-1]))
                         or len(self.moment(later[0])) > 10 and any(self.follows([run[0], fact]) for fact in later))):
                rows[start:end] = run[::-1]
            start = end

    def moment(self, fact):
        day = fact["time"][:10]
        return day if (_book(fact), day) in self.days else fact["time"]

    def follows(self, rows, copies=True):
        """How many of the rows move the balance of the one before to their own, a reversal either way (``copies``),
        as some banks copy the flag of its original; one without an amount moves none."""
        def moves(one, two):
            if None in (self.balance(one), self.balance(two), two["amount"]):
                return False
            moved, stated = self.balance(two) - self.balance(one), self.change(two, _read(two, self.majorities))
            return moved == stated or copies and _says(two) and bool(moved) and moved == -stated
        return sum(moves(one, two) for one, two in zip(rows, rows[1:]))

    def place(self, fact):
        return self.line[fact["path"], fact["row"]]

    def next_to(self, original, back):
        """Whether the reversal stands just after the row, no row between that could not be read, and neither its text
        nor its number is of another row."""
        named, (first, last) = back.get("original_number"), sorted((original["row"], back["row"]))
        return (self.place(back) - self.place(original) == 1 and (not named or named == original["number"])
                and not self.bearing.get((back["path"], back["number"]), set()) - {original["row"]}
                and not any(first < row < last for row in self.loose.get(back["path"], ())))

    def closes(self, fact):
        """The ways ("in", "out") a row may have moved for the balances about it to close: from the last one before it
        to its own, or to the first after it where it states none. Another 出 with a minus among them may have moved
        either way, whatever its text says. Empty where no way closes; {None} where too many of them were not weighed."""
        rows, place = self.rows[_book(fact)], self.place(fact)
        start = next((at for at in range(place - 1, max(place - 65, -1), -1) if self.balance(rows[at]) is not None), None)
        end = next((at for at in range(place, min(place + 65, len(rows))) if self.balance(rows[at]) is not None), None)
        if start is None or end is None:
            return set()
        key = _book(fact), start, end
        if key not in self.spans:
            self.spans[key] = self.span(rows[start + 1:end + 1], self.balance(rows[end]) - self.balance(rows[start]))
        return self.spans[key].get(fact["row"], set())

    def span(self, rows, moved):
        """{row: ways} of the open rows between two balances: 出 with a minus and no word of a reversal."""
        rows = [fact for fact in rows if self.ordinary(fact)]
        opened = [fact for fact in rows if fact["flag"] == "out" and fact["sign"] == "-" and not fact.get("reversal")]
        # What the open rows must have brought back, were all the others and they paid as their flags say: a row
        # received instead brings twice its amount, one way for all, so nothing left means that every one was paid.
        left = moved - sum(self.change(fact, "out" if fact in opened else self.way(fact)) for fact in rows)
        if not left:
            return {fact["row"]: {"out"} for fact in opened}
        turns = [self.change(fact, "in") - self.change(fact, "out") for fact in opened]
        if any((turn > 0) != (left > 0) for turn in turns):
            return {}  # No row received instead brings it nearer: a row is missing.

        def reach(turns):
            sums = [{left * 0}]
            for turn in turns:
                sums.append({total for had in sums[-1] for total in (had, had + turn) if abs(total) <= abs(left)})
                if len(sums[-1]) > 256:
                    return None
            return sums
        before, after = reach(turns), reach(turns[::-1])
        if before is None or after is None:
            return {fact["row"]: {None} for fact in opened}
        ways = {}
        for at, (fact, turn) in enumerate(zip(opened, turns)):
            others = {had + more for had in before[at] for more in after[len(turns) - at - 1]
                      } if len(before[at]) * len(after[len(turns) - at - 1]) <= 4096 else None
            ways[fact["row"]] = ({None} if others is None
                                 else {way for way, total in (("in", left - turn), ("out", left)) if total in others})
        return ways

    def above(self, fact):
        """The balance of the row the page puts just before this one, past the same row printed again."""
        rows, place = self.rows[_book(fact)], self.place(fact)
        alike = ("time", "counter", "amount", "sign", "flag", "number", "balance")
        while place and all(rows[place - 1].get(key) == fact.get(key) for key in alike):
            place -= 1
        return self.balance(rows[place - 1]) if place else None

    def behind(self, original, back):
        """Whether the page puts the original after its reversal and the balances do not say it is the other way.
        A bank prints a row without a clock anywhere among those of its day that have one, unless the reversal's
        balance follows from the row above it."""
        paid, left = self.balance(original), self.balance(back)
        if (bool(original.get("midnight")) != bool(back.get("midnight")) and self.returned(original, back)
                and left - self.change(back, self.way(back)) != self.above(back)):
            return False
        return self.place(original) > self.place(back) and None not in (paid, left) and (
            paid - self.change(original, self.way(original)) != self.above(back))

    def beside(self, fact, other=None):
        """The balances a row may follow: of the rows of its moment and of the moment before. A subaccount keeps a
        balance of its own, which rows that name none may share."""
        book = _book(fact)
        if book not in self.read:
            ticks = defaultdict(list)
            for item in self.rows[book]:
                ticks[self.moment(item)].append(item)
            self.read[book] = ticks, {moment: index for index, moment in enumerate(sorted(ticks))}, sorted(ticks)
        ticks, place, order = self.read[book]
        at, sub = place[self.moment(fact)], fact.get("sub")
        return {self.balance(item) for moment in order[max(at - 1, 0):at + 1] for item in ticks[moment]
                if item is not fact and item is not other
                and not (sub and item.get("sub") and item["sub"] != sub)} - {None}

    def balance(self, fact):
        balance = fact.get("balance") if fact.get("chain_balance", True) else None
        return None if balance is None else Decimal(balance)

    def change(self, fact, way):
        amount = Decimal(fact["amount"])
        return amount if (way == "in") != ((fact["path"], fact["row"]) in self.owing) else -amount

    def way(self, fact):
        """The way a row is read: a code or a bare amount says none, so its balance does where it can."""
        return not fact["flag"] and not fact["column"] and self.went(fact) or _read(fact, self.majorities)

    def unmoved(self, original, back):
        """Whether the reversal leaves the balance the row above it left: what it took back is a row left out, not
        an original with rows between. No evidence where the reversal repeats the flag and balance of its original,
        nor where payments leave theirs as well, one from the original on and another up to the reversal, as where a
        bank writes 0 on every row."""
        def still(fact):
            return self.balance(fact) is not None and self.balance(fact) == self.above(fact)
        rows, first, last = self.rows[_book(back)], self.place(original), self.place(back)
        if last - first < 2 or not still(back) or self.repeats(original, back):
            return False
        # An inquiry of 0, a hold and another reversal whose original is left out leave the balance in any book.
        after, before = ([place for place in places if self.ordinary(rows[place]) and still(rows[place])]
                         for places in (range(first, min(first + 8, last)), range(max(first, last - 8), last)))
        return not (after and before and after[0] != before[-1])

    @staticmethod
    def ordinary(fact):
        """Whether a row is a payment or a receipt that went through and takes nothing back."""
        return (fact["sign"] in {"+", "-"} and not _says(fact) and fact["status"] != "other"
                and not fact.get("status_unknown"))

    def repeats(self, original, back):
        """Whether the reversal is written with the flag and balance of a payment or receipt that is no refund."""
        return original["sign"] == "+" and not original["refund"] and self.balance(original) is not None and all(
            original[key] == back[key] for key in ("flag", "sign", "balance"))

    def kept(self, original, back):
        """Whether nothing came back: from the last balance before the two to the first after them the rows go on as
        if the original alone had moved it. Asked where the reversal repeats its original, writes no balance or
        stands in one moment with it; elsewhere its own balance tells."""
        copied, left = self.repeats(original, back), self.balance(back)
        if not (copied or left in (None, self.balance(original)) or self.moment(original) == self.moment(back)):
            return False
        rows = self.rows[_book(back)]
        first, last = sorted((self.place(original), self.place(back)))
        start = next((place for place in range(first - 1, max(first - 65, -1), -1) if self.balance(rows[place]) is not None), None)
        end = next((place for place in range(last + 1, min(last + 65, len(rows)))
                    if self.ordinary(rows[place]) and self.balance(rows[place]) is not None), None)
        if start is None or end is None or last - first > REACH:
            return False
        running = self.balance(rows[start])
        for fact in rows[start + 1:end + 1]:
            if fact is back:
                if not copied and left not in (None, running):
                    return False  # It moved the balance itself.
            elif self.ordinary(fact):
                running += self.change(fact, self.way(fact))
            elif None not in (self.balance(fact), self.above(fact), fact["amount"]) and abs(
                    moved := self.balance(fact) - self.above(fact)) == Decimal(fact["amount"]):
                running += moved
        return running == self.balance(rows[end])

    def idle(self, failed, back):
        """Whether the balances show that nothing moved from a payment that failed to its reversal, or no balance is
        left to ask: the one before the reversal, or the failed row's own, carries on to the reversal's, else to the
        first after it."""
        def on(running, between):
            return running + sum(self.change(fact, self.way(fact)) for fact in between if self.ordinary(fact))
        rows, place = self.rows[_book(back)], self.place(back)
        start = next((at for at in range(place - 1, max(place - 65, -1), -1) if self.balance(rows[at]) is not None), None)
        stands = set() if start is None else {on(self.balance(rows[start]), rows[start + 1:place])}
        since = next((at for at in range(place, -1, -1) if not at or rows[at - 1]["time"] <= failed["time"]), 0)
        if self.balance(failed) is not None and place - since < 65:
            stands.add(on(self.balance(failed), rows[since:place]))
        if self.balance(back) is not None:
            return self.balance(back) in stands
        end = next((at for at in range(place + 1, min(place + 65, len(rows)))
                    if self.ordinary(rows[at]) and self.balance(rows[at]) is not None), None)
        return end is None or self.balance(rows[end]) in {on(stood, rows[place + 1:end + 1]) for stood in stands}

    def went(self, fact):
        """The way a row went by its balance, or None."""
        balance = self.balance(fact)
        if balance is None:
            return None
        for before in ({self.above(fact)}, self.beside(fact)):
            ways = [way for way in ("in", "out") if balance - self.change(fact, way) in before]
            if len(ways) == 1:
                return ways[0]
        return None

    def returned(self, original, back):
        """Whether the reversal leaves what stood before its original."""
        paid, left = self.balance(original), self.balance(back)
        return left is not None and (left in self.beside(original, back) if paid is None else
                                     paid - self.change(original, self.way(original)) == left)

    def refuted(self, original, back):
        """Whether the balances say the original moved the other way, or both rows moved the money one way."""
        if original.get("sub") and back.get("sub") and original["sub"] != back["sub"]:
            return True
        moved, paid, left = self.change(original, self.way(original)), self.balance(original), self.balance(back)
        if paid is not None:
            before = self.beside(original)
            return paid - moved not in before and paid + moved in before
        # The original writes no balance: what stood before it and what the reversal leaves say it.
        before = self.beside(original, back) if left is not None else ()
        return bool(before) and left not in before and left - 2 * moved in before


def _pairable(fact):
    """A row valid enough to pair: a held invalid time or amount never
    excludes another row's money."""
    return (fact["own"] and fact["time"] and fact["sign"] in {"+", "-"} and fact["status"] != "other"
            and fact["reason"] in _PAIRABLE_REASONS)


def _order(fact):
    return fact["time"] or "", fact["row"]


def _scopes(facts):
    """Timed movements of one own ledger and currency (one table region), in
    time order: "beside" and "just before" are read here."""
    scopes = defaultdict(list)
    for fact in facts:
        if fact["own"] and fact["time"] and fact["sign"] in {"+", "-"}:
            scopes[_ledger(fact)].append(fact)
    return [sorted(members, key=_order) for members in scopes.values()]


def _beside(members, index):
    """The rows just beside members[index] in its ledger, before and after:
    read alike in either written order."""
    return [*members[max(index - 1, 0):index], *members[index + 1:index + 2]]


def _same_number(members, fact):
    """The other non-reversal rows of the ledger under the reversal's own
    issued number and amount (never a placeholder number)."""
    if not fact.get("number") or placeholder_number(fact["number"]):
        return []
    return [item for item in members if item is not fact and not item.get("reversal")
            and item.get("number") == fact["number"] and item["amount"] == fact["amount"]]


def _one_party(first, second):
    """Whether two rows name one counterparty, as the strict pairing reads it, or one of them names none."""
    # The first of account and name that both write decides; a name may be written two ways beside one account.
    party = next((key for key in ("counter", "counter_name") if first.get(key) and second.get(key)), None)
    names = sorted((first[party], second[party]), key=len) if party else ("", "")
    # A bank cuts a long name short: 某某有限公司 and 某某有限 are one.
    return names[0] == names[1] or party == "counter_name" and len(names[0]) >= 4 and names[1].startswith(names[0])


# A subject of the bank's own books named where the counterparty stands, and a bank: no other person's name.
_SUBJECT = re.compile("(?:汇出|汇入|应解|开出)汇款|待(?:处理|清算|结算|划转|核销|销账|销帐|解付|报解)"
                      "|(?:过渡|暂收|暂付|挂账|挂帐|内部)(?:款项?|资金|科目|专?[户戶]|账户|帐户)?$")
_BANK = re.compile("(?:银行(?:股份)?(?:有限)?(?:责任)?(?:公司)?|支行|分行|分理处|储蓄所|信用社|^(?:中国)?[工农中建交招]行)(?:.*营业部)?$")
# A name whole in itself: with a word before it, it names another (南京某某公司 is not 某某公司).
_WHOLE = re.compile("(?:公司|厂|店|中心|商行|超市|部|院|所|社)$")
_MASK = re.compile("[*＊×●○□?？某]+")


def _party_text(value):
    """A name or number as compared: width, spaces and case off."""
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", value or "")).casefold()


def _part_of(one, two, ends=False):
    """Whether one of two texts is the other masked or cut short (ends: a number, to its first or last digits)."""
    for part, whole in ((one, two), (two, one)):
        shown = [re.escape(piece) for piece in _MASK.split(part)]
        if (_MASK.search(part) and re.fullmatch(".*".join(shown), whole)
                or len(part) >= 4 and (whole.startswith(part) or whole.endswith(part) if ends else
                                       part in whole and not (whole.endswith(part) and _WHOLE.search(part)))):
            return True
    return False


def _may_be_one(first, second):
    """Whether what two rows write of their counterparty may be one: a side blank, masked, cut short, or naming the
    account itself, a bank or a subject of its books. The account both write in full decides, else the name."""
    names = [_party_text(fact.get("counter_name")) for fact in (first, second)]
    bare = [re.sub(r"\([^()]*\)", "", name) or name for name in names]
    if (any(map(_SUBJECT.search, bare)) or bool(_BANK.search(bare[0])) != bool(_BANK.search(bare[1]))
            or any(fact.get("counter") and _party_text(fact["counter"]) in {_party_text(fact.get("own")), _party_text(fact.get("card"))}
                   for fact in (first, second))):
        return True
    one, two = (_party_text(fact.get("counter")) for fact in (first, second))
    if one and two:
        if one == two:
            return True
        if not _part_of(one, two, ends=True):
            return False
    if not all(names):
        return True
    # A note in brackets one side leaves out says nothing; 某某(北京)公司 and 某某(上海)公司 are two.
    if (bare[0] == names[0]) != (bare[1] == names[1]):
        names = bare
    return names[0] == names[1] or _part_of(*names)


def _printed(fact):
    return tuple(fact.get(key) for key in ("time", "sub", "counter", "counter_name", "amount", "sign", "flag", "number", "balance"))


def _same_party(first, second):
    """Whether both rows name a counterparty, and the same one."""
    return any(first.get(key) and second.get(key) for key in ("counter", "counter_name")) and _one_party(first, second)


def _days(first, second):
    return (date.fromisoformat(second["time"][:10]) - date.fromisoformat(first["time"][:10])).days


def _party(fact):
    return fact["counter"] or fact["counter_name"] or None


def _roles(facts, paired):
    """The reversal role of each paired row: a reversal-worded or marked row
    is the reversal and its partner the reversed original; of two alike, the
    later one reverses the earlier."""
    by_key = {(fact["path"], fact["row"]): fact for fact in facts}
    marks = {}
    for key, partner in paired.items():
        fact, other = by_key[key], by_key.get((key[0], partner))
        if other is None:  # A row that failed: it counts nowhere.
            marks[key] = {"role": "reversal", "note": FAILED_NOTE}
            continue
        later = (bool(fact.get("reversal")), _says(fact), _order(fact)) > (bool(other.get("reversal")), _says(other), _order(other))
        marks[key] = {"role": "reversal" if later else "reversed"}
    return marks


def _unmatched_marks(facts, paired, outcomes, included, doubts=None):
    """F69: a reversal row left without its original is marked so, and each
    row just beside it in its ledger or under its own number, with an equal amount and no direction, is marked as
    possibly reversed by it. included: the reversal rows to mark. A 冲账 in ``doubts`` names the row it may take back;
    that row, a plain posting, bears no mark."""
    marks = {(fact["path"], fact["row"]): {"role": "reversal", "note": UNMATCHED_NOTE, "suspect": (
                 doubts[fact["path"], fact["row"]], "写明冲账，余额退回原数或流水号相同，但两行写的对方不同")}
             for fact in facts if doubts and (fact["path"], fact["row"]) in doubts and included(fact)}

    def undirected(fact):
        outcome = outcomes.get((fact["path"], fact["row"]))
        return outcome[0] == "question" if outcome else fact["status"] != DECIDED
    for members in _scopes(facts):
        for index, fact in enumerate(members):
            key = fact["path"], fact["row"]
            if not fact.get("reversal") or key in paired or not included(fact):
                continue
            beside = [item for item in _beside(members, index)
                      if item["amount"] == fact["amount"] and not item.get("reversal")
                      and (item["path"], item["row"]) not in paired and undirected(item)]
            # Its undirected rows under its own number and amount, wherever
            # they stand in the ledger (review of 2668a06, high 1).
            beside += [item for item in _same_number(members, fact)
                       if item not in beside and (item["path"], item["row"]) not in paired and undirected(item)]
            why = "原交易未定，与冲正行相邻、金额相等"
            # Counted or waiting, an unmatched reversal is dotted and counted
            # in exports (review of be8b34c), with its neighbour when unique.
            mark = {"role": "reversal", "note": UNMATCHED_NOTE,
                    "suspect": (beside[0]["row"], why) if len(beside) == 1 else (None, "原交易未定")}
            marks[key] = mark
            for item in beside:
                marks.setdefault((item["path"], item["row"]), {
                    "role": "possibly_reversed", "note": f"可能被第 {fact['row']} 行冲正，原交易未定",
                    "suspect": (fact["row"], why)})
    return marks


def _column_majorities(facts):
    counts = defaultdict(Counter)
    for fact in facts:
        if fact["column"] and fact["sign"] in {"+", "-"}:
            counts[fact["path"], fact["header"], fact["column"]][fact["sign"]] += 1
    return {key: ("-" if count["-"] > count["+"] else "+" if count["+"] > count["-"] else None)
            for key, count in counts.items()}


def _code_meanings(facts, unlocated, proven):
    """F6: numeric flag codes with one meaning for the whole file.

    A code means a direction when every row carrying it whose balance chain
    decides reads that direction, at least one does, and no two codes read
    the same direction."""
    regions = defaultdict(list)
    for fact in facts:
        regions[fact["path"], fact["header"]].append(fact)
    votes = defaultdict(set)
    for region, members in regions.items():
        if region in unlocated or not any(fact.get("code") is not None for fact in members):
            continue
        for fact in members:
            if fact.get("code") is not None:
                direction, _ = chain_direction(fact, proven)
                if direction:
                    votes[fact["code"]].add(direction)
    meanings = {code: next(iter(found)) for code, found in votes.items() if len(found) == 1}
    if len(set(meanings.values())) != len(meanings):
        return {}
    return meanings


def _written(fact):
    """The movement a flagged row states: its flag, or money out for a minus."""
    amount = Decimal(fact["amount"])
    return amount if fact["sign"] == "+" and fact["flag"] == "in" else -amount


def _movements(ledger, clocks=True):
    """{row: {direction}} the balances of one own ledger allow each flagged row.

    The row before may be any row its clock allows: another of the same time
    (of the same day where a time of that day is not written) or any of the
    time before; without clocks, the row beside it. What a row states is
    allowed as soon as one of them fits. The opposite counts only where the
    two balances are not simply the other row's own stated movement, read in
    the other order. So no order the clock leaves open turns a right ledger.
    """
    rows = [fact for fact in ledger if fact.get("balance") is not None and fact.get("chain_balance", True)
            and fact.get("amount") is not None]
    if clocks and all(fact.get("time") for fact in rows) and len({bool(fact.get("utc")) for fact in rows}) == 1:
        untimed = {_clock(fact).date() for fact in rows if fact.get("midnight")}
        ticks = defaultdict(list)
        for fact in rows:
            moment = _clock(fact)
            ticks[datetime.combine(moment.date(), datetime.min.time(), moment.tzinfo)
                  if moment.date() in untimed else moment].append(fact)
        order = [ticks[moment] for moment in sorted(ticks)]
        around = [(group, group, order[index - 1] if index else []) for index, group in enumerate(order)]
    else:
        rows.sort(key=lambda fact: fact["row"])
        around = [([fact], [*rows[max(index - 1, 0):index], *rows[index + 1:index + 2]], [])
                  for index, fact in enumerate(rows)]
    found = {}
    for group, tied, earlier in around:
        beside, before = defaultdict(list), {Decimal(fact["balance"]) for fact in earlier}
        for fact in tied:
            beside[Decimal(fact["balance"])].append(fact)
        for fact in group:
            if not fact["flag"] or not Decimal(fact["amount"]):
                continue
            if fact.get("witness"):
                found[fact["row"]] = {fact["witness"]}
                continue
            balance, written = Decimal(fact["balance"]), _written(fact)
            stated, opposite = ("in", "out") if written > 0 else ("out", "in")
            allowed = set()
            if balance - written in before or any(other is not fact for other in beside[balance - written]):
                allowed.add(stated)
            others = [other for other in beside[balance + written] if other is not fact]
            if balance + written in before or any(not other["flag"] or _written(other) != written for other in others):
                allowed.add(opposite)
            elif others and allowed:
                allowed.add(opposite)  # Equal amounts at one time: either order reads.
            found[fact["row"]] = allowed
        if not earlier and len(group) == len(tied):
            # One row of the first time has no row before it, whichever it is: alone, it shows nothing.
            alone = [fact["row"] for fact in group if fact["flag"] and not fact.get("witness")
                     and found.get(fact["row"]) == {"out" if _written(fact) > 0 else "in"}]
            if len(alone) == 1:
                found[alone[0]] = set()
    return found


def _deposit_interest(ledger, moved):
    """Whether the interest a ledger books is a deposit's: under one percent a year of the balance it stood
    on since the interest before, twice at least and one in ten at most above. A posting of interest in other
    words, or one no balance proves, closes a period too but measures none: two periods are never one."""
    if any(not fact.get("time") for fact in ledger) or len({bool(fact.get("utc")) for fact in ledger}) != 1:
        return False
    rows = sorted((fact for fact in ledger if fact.get("balance") is not None),
                  key=lambda fact: (_clock(fact), fact["row"]))
    low, high, since, standing, held = 0, 0, None, None, Decimal(0)
    for fact in rows:
        moment, balance = _clock(fact), Decimal(fact["balance"])
        if standing is not None:
            held += standing[1] * Decimal((moment - standing[0]).total_seconds())
        standing = moment, balance
        named = "interest" in (fact.get("kind_wording"), fact.get("wording"))
        if named and moved.get(fact["row"]) == {"in"} and since is not None and held > 0:
            yearly = Decimal(fact["amount"]) * 365 * 86400
            low, high = low + (yearly * 100 < held), high + (yearly * 100 >= held)
        if named or fact.get("any_interest"):
            since, held = moment, Decimal(0)
    return low >= 2 and high * 10 < low + high


def _balance_meaning(ledger, moved):
    """(whether a ledger's balance is money "held" or "owed", None when nothing shows it, or "conflict";
    whether its postings show it, not the heading alone).

    One thing alone proves money held (2026-12-23): interest at a deposit's
    rate, in a ledger no word of which names a debt and no spending raises.
    Spending that lowers the balance does not: 消费借款 and 消费账单缴款 read
    the same on a debt repaid, and no list of words ends. Spending that raises
    it (two rows at least, one in ten at most the other way) shows a debt, as
    a heading may; a heading against the postings makes a conflict. The
    bank's own classification column is read before the free summary, where
    消费 may also name a sale received.
    """
    said = {fact.get("balance_kind") for fact in ledger} | {"owed" for fact in ledger if fact.get("card_ledger")}
    unclear = "unclear" in said
    said -= {None, "unclear"}
    if len(said) > 1:
        return "conflict", True
    heading = said.pop() if len(said) == 1 else None
    spent = Counter()
    for field, sign in (("kind_wording", "+"), ("wording", "+"), ("kind_wording", "-"), ("wording", "-")):
        spent = Counter(next(iter(moved[fact["row"]])) for fact in ledger if fact.get(field) == "spend"
                        and fact["sign"] == sign and len(moved.get(fact["row"], ())) == 1)
        if spent:
            break
    shown = "owed" if spent["in"] >= 2 and spent["out"] * 10 < spent.total() else None
    proved = [fact for fact in ledger if fact["sign"] == "+" and len(moved.get(fact["row"], ())) == 1]
    repaid = [fact for fact in proved if fact.get("repaid") and fact["flag"] == "in" and moved[fact["row"]] == {"out"}]
    if (not shown and spent["in"] and not spent["out"] and repaid
            and all(fact in repaid or fact.get("retail") for fact in proved)):
        # Nothing but what the bank classes as retail purchases, which raise it, and repayments received, which
        # lower it. 消费 alone may be a shop's sale.
        shown = "owed"
    if heading and shown and heading != shown:
        return "conflict", True
    # A deposit may pay out and collect loans to others. Beside words of debt the bank's own class must also
    # show cash drawn that lowers the balance, which no debt does.
    drawn = sum(bool(fact.get("cash")) and moved.get(fact["row"]) == {"out"} for fact in ledger)
    if (not shown and not spent["in"] and heading != "owed" and _deposit_interest(ledger, moved)
            and (not any(fact.get("names_debt") for fact in ledger) or drawn >= 2)):
        shown = "held"
    if unclear and shown == "held":
        return "conflict", True
    # A title is no proof of money held: a card number to repay from stands beside a loan's table as well.
    return shown or (heading if heading == "owed" else None), bool(shown)


def _stands_before(ledger):
    """How many rows' balances stand where the row's own flag starts from: the next row's balance is this
    one moved by it. A column that prints the balance before each posting reads so, its flags right."""
    rows = [fact for fact in ledger if fact.get("balance") is not None and fact.get("amount") is not None and fact["flag"]]
    timed = all(fact.get("time") for fact in rows) and len({bool(fact.get("utc")) for fact in rows}) == 1
    orders = ([sorted(rows, key=lambda fact: (_clock(fact), way * fact["row"])) for way in (1, -1)] if timed else
              [rows, rows[::-1]])
    return max(sum(Decimal(fact["balance"]) + _written(fact) == Decimal(after["balance"])
                   for fact, after in zip(order, order[1:])) for order in orders)


def flagged_books(facts):
    """[(ledger, movements, verdict, rows against)] of each own ledger with written flags.

    Some exports write a whole ledger's flags the wrong way round (进 beside a
    purchase that lowers the balance). One ledger is one own account and
    currency of one table, a header printed again included; another ledger or
    table of the sheet may be right. Only a positive amount beside a flag
    speaks, never a reversal or a refund, which move money back, nor a row the
    clock lets agree both ways (_movements).

    - "stand": the flags are right. No balance is against them, or the
      balance is money owed, which moves the other way ("owing"; "unshown"
      when only the heading says so, and no balance reads a minus).
    - "reversed": three rows at least and half the ledger are against their
      flags, none agrees, and the balance is money held and never negative.
      Both 进 and 出 must be against twice at least: an export of one side or
      one party leaves rows out by rule, which can turn every row of one
      flag. One flag is enough only where every balance closes and most rows
      name interest received, at a deposit's yearly rate. The balances decide
      the whole ledger, the rows they do not reach included.
    - "rows": one or two rows are against, or most agree. A row left out of
      the export explains each row against its flag, so the flag stands with
      its breakpoint; only the row's own balances before and after, which
      leave no room for one, make it wait.
    - "mostly": most are against, in money held: the balances decide the rows
      they prove, and the others wait.
    - "question": anything else. No row has a direction (2+1). So does a table
      of an account whose other table of the same columns is turned, when its own balances show nothing.

    Balances that stand before each posting (_stands_before) prove no flag wrong.
    """
    ledgers = defaultdict(list)
    for fact in facts:
        if fact["status"] != "other" and not fact["column"]:
            ledgers[fact["path"], fact.get("table", fact["header"]), *_ledger(fact)[2:]].append(fact)
    books, wrong, tables = [], set(), set()
    for ledger in ledgers.values():
        if not any(fact["flag"] for fact in ledger):
            continue
        moved = _movements(ledger)
        witnessed = {fact["row"] for fact in ledger if fact.get("witness")}
        spoken = [fact for fact in ledger if _plain_flag(fact)]
        proved = [fact for fact in spoken if len(moved.get(fact["row"], ())) == 1
                  and not fact.get("reversal") and not fact["refund"]]
        against = {fact["row"] for fact in proved if moved[fact["row"]] != {fact["flag"]}}
        same = len(proved) - len(against)
        unclosed = sum(fact.get("balance") is not None and not moved.get(fact["row"]) for fact in spoken)
        # A minus beside 出 that lowers the balance speaks for the flags too, unless the balance is a debt.
        minus = any(fact["flag"] == "out" and fact.get("flagged_negative") and not fact["held"]
                    and moved.get(fact["row"]) == {"out"} for fact in ledger)
        if same and against:
            # Where some flags hold, a posting order the clock does not follow is likelier than a flag
            # written wrong: the row printed beside it must be against it too.
            printed = _movements(ledger, clocks=False)
            doubted = {row for row in against if printed.get(row) != moved[row]}
            against -= doubted
            doubtful = len(against | doubted) > same and len(doubted) >= 3
        else:
            doubtful = False
        # Minuses these balances read as received are as much against the ledger as its flags.
        raised = sum(fact["flag"] == "out" and bool(fact.get("flagged_negative")) and not fact["held"]
                     and fact["row"] not in witnessed and moved.get(fact["row"]) == {"in"} for fact in ledger)
        starting = _stands_before(ledger) if len(against) + raised >= 3 else 0
        if starting >= same + len(against) + raised and starting >= 3:
            moved, against = {row: allowed for row, allowed in moved.items() if row in witnessed}, against & witnessed
        meaning, shown = _balance_meaning(ledger, moved)
        solvent = all(Decimal(fact["balance"]) >= 0 for fact in ledger if fact.get("balance") is not None)
        both = all(sum(fact["row"] in against and fact["flag"] == flag for fact in proved) >= 2 for flag in ("in", "out"))
        # Six rows or more of one flag, all interest received but a few, and every balance but the first closing
        # with the one before, at a deposit's yearly rate: no rule of leaving rows out explains that.
        one_flag = (not same and len(against) >= 6 and len(against) + 1 >= len(spoken)
                    and sum(bool(fact.get("earned")) and moved[fact["row"]] == {"in"} for fact in proved) * 2 > len(against)
                    and _deposit_interest(ledger, moved))
        turnable = meaning == "held" and solvent and (both or one_flag) and starting * 5 < len(against)
        if meaning == "owed" and same * 10 <= len(against):
            verdict = "owing" if against or shown else "unshown"
        elif not against:
            verdict = "stand"
        elif len(against) < 3 or len(proved) * 2 < len(spoken):
            # Rows left out of the export explain one or two, and balances that reach less than half
            # the ledger do not read it: too little to speak against the flags. Not in money its interest
            # proves held, whose own right flags would agree somewhere.
            verdict = "question" if meaning == "held" and not same and len(against) >= 3 else "rows"
        elif not same:
            verdict = "reversed" if turnable and not minus else "question"
        elif same > len(against) and len(against) <= unclosed:
            # A row left out leaves the next balance closing with nothing, and only by chance the other way:
            # three rows and more against their flags, and more than close with nothing, are no rows left out.
            verdict = "rows"
        elif same * 5 >= same + len(against):
            verdict = "question"
        else:
            verdict = "mostly" if turnable else "question"
        if doubtful and verdict == "stand":
            verdict = "question"
        if verdict == "reversed":
            wrong.add(_account(ledger[0]))
            tables.add((ledger[0]["path"], ledger[0].get("columns")))
        books.append((ledger, moved, verdict, against, bool(same)))

    def beside_wrong(ledger, moved, verdict, against, same):
        # One table written wrong makes two rows against their flags, and none for them, enough to wait:
        # by the clock, or down the page where the clock leaves the first rows' order open.
        if verdict not in {"stand", "rows"} or same:
            return False
        if _account(ledger[0]) in wrong:
            return True
        if not against or (ledger[0]["path"], ledger[0].get("columns")) not in tables:
            return False
        printed = _movements(ledger, clocks=False)
        ways = {fact["row"]: {way == {fact["flag"]} for way in (moved.get(fact["row"], ()), printed.get(fact["row"], ()))
                              if len(way) == 1}
                for fact in ledger if _plain_flag(fact) and not fact.get("reversal") and not fact["refund"]}
        return sum(way == {False} for way in ways.values()) >= 2 and not any(True in way for way in ways.values())
    return [(ledger, moved, "question" if beside_wrong(ledger, moved, verdict, against, same) else verdict, against)
            for ledger, moved, verdict, against, same in books]


def cells_digest(row):
    """A digest of every cell of a row: the same for the same row printed again."""
    return hashlib.blake2b("\x1f".join(map(str, row)).encode(), digest_size=12).digest()


def _strict_reach(facts, watched):
    """The rows the strict pairing reads beside its own: the originals its rows may name, and the rows of the moment
    before either."""
    strict = {(fact["path"], fact["row"]) for fact in facts if watched(fact)}
    if not strict:
        return set()
    named = {(fact["path"], fact["number"], fact["amount"]) for fact in facts if watched(fact)}
    beside = {(fact["path"], fact["row"]) for fact in facts
              if (fact["path"], fact["number"], fact["amount"]) in named} - strict
    for members in _scopes(facts):
        before = []
        for _, tick in groupby(members, key=lambda fact: fact["time"]):
            tick = list(tick)
            if any((fact["path"], fact["row"]) in strict or (fact["path"], fact["row"]) in beside for fact in tick):
                beside |= {(fact["path"], fact["row"]) for fact in (*before, *tick)} - strict
            before = tick
    return beside


def _account(fact):
    return fact["path"], *_ledger(fact)[2:], fact.get("columns")


def _plain_flag(fact):
    """A positive amount beside a written flag no other reading decided."""
    return (fact["status"] == DECIDED and fact["flag"] and not fact["column"] and fact["sign"] == "+"
            and not fact["coded"] and not fact.get("declared") and fact["basis"] == "explicit_direction")


def _turned(direction):
    return {"in": "out", "out": "in"}[direction]


def flag_outcomes(books, proven, paired, ledgers, asked=None):
    """{(path, row): outcome} of the rows whose flag or minus the balances of their ledger decide.

    ``asked`` receives each row counted as paid by its 出 and minus alone, in a ledger that writes as many payments
    without one or paid the same amount so: it counts, and is asked about, since it may be money back (2026-12-24).

    A negative beside a flag: 出 with a minus is a payment in a table that
    writes its payments so, and a payment taken back in a table that writes
    them without one, as a balance of one shows. A balance that reads such a
    row as received is a breakpoint in the first, its direction in the
    second. A row its balances do not reach follows the rows of the same flag
    and sign whose balances prove them, when they all agree
    (reversal and refund wording is only corroboration: such a row speaks for
    its like, never for a plain one); and, with no row proved, a ledger where
    every 出 is negative and every 进 positive, whose minus is notation.
    Anything else has no direction and goes to 2+1.
    """
    outcomes = {}
    for ledger, moved, verdict, against in books:
        proofs, signs, proved, owed, alike = defaultdict(Counter), Counter(), {}, set(), Counter()
        agreed = Counter(chain_direction(fact, proven)[0] == fact["flag"] for fact in ledger if _plain_flag(fact)
                         and not fact.get("reversal") and not fact["refund"] and chain_direction(fact, proven)[0])
        for fact in ledger:
            key = fact["path"], fact["row"]
            if not fact["flag"] or key in paired:
                continue
            signs[fact["flag"], fact["sign"]] += not fact["held"]
            allowed = moved.get(fact["row"], set())
            chain, basis = chain_direction(fact, proven)
            if _plain_flag(fact) or fact["basis"] == BOOK_BASIS:
                if verdict == "reversed":
                    outcomes[key] = ("direction", fact["direction"], BOOK_BASIS)
                elif verdict == "question" or verdict == "rows" and fact["row"] in against and fact.get("witness"):
                    outcomes[key] = ("question", BOOK_CONFLICT)
                elif verdict == "mostly" and allowed != {fact["flag"]}:
                    outcomes[key] = (("direction", _turned(fact["flag"]), RUNNING_BASIS)
                                     if allowed == {_turned(fact["flag"])} else ("question", BOOK_CONFLICT))
                elif (verdict in {"stand", "rows"} and (fact.get("reversal") or fact["refund"]) and fact.get("witness")
                      and allowed == {chain} == {_turned(fact["flag"])}):
                    # 出 beside a reversal may name the payment taken back.
                    outcomes[key] = ("direction", chain, basis)
            elif fact.get("flagged_negative"):
                # A minus stands for money out unless the chain too proves money in.
                direction = next(iter(allowed)) if len(allowed) == 1 else None
                worded, trusted = fact.get("reversal") or fact["refund"], agreed[True] and not agreed[False]
                if direction == "in" and chain != "in" and not (worded and trusted):
                    direction = None
                if len(allowed) != 1 and chain and chain in (allowed or {chain}) and worded and trusted:
                    # One date or second leaves the order open. The written order settles a worded row where it
                    # reads every plain row as its flag does: in a debt it would read them all the other way.
                    direction = chain
                if (worded and verdict in {"stand", "rows"} and agreed[False] and not agreed[True]
                        and not fact.get("witness")):
                    direction = None  # The plain rows all move the other way: this may be a debt.
                    owed.add(key)
                if verdict == "owing" and direction:
                    direction = _turned(direction)
                elif verdict == "unshown":
                    direction = None
                proved[key] = direction
                if direction:
                    proofs[fact["flag"], bool(fact["held"])][direction] += 1
                    if fact["flag"] == "out" and not fact.get("reversal") and not fact.get("marked"):
                        alike[direction] += 1
        # Balances that stand before each posting (flagged_books) say nothing of how a row moved.
        ahead = (not any(moved.get(fact["row"]) for fact in ledger if not fact.get("witness"))
                 and _stands_before(ledger) >= 3)
        minus_is_out = signs["out", "-"] >= signs["out", "+"]
        # A minus takes a payment back only where the table writes its payments without one: more of them,
        # and a balance that proves one of those paid.
        taken_back = not minus_is_out and any(
            fact["flag"] == "out" and fact["sign"] == "+" and not fact["held"] and moved.get(fact["row"]) == {_turned("out") if verdict == "owing" else "out"}
            for fact in ledger)
        stated_out = verdict in {"stand", "rows", "owing", "unshown"}
        balanced = any(fact.get("balance") is not None for fact in ledger)
        paid = {fact["amount"] for fact in ledger if _plain_flag(fact) and fact["flag"] == "out"}
        notation = minus_is_out and not signs["out", "+"] and not signs["in", "-"] and verdict in {"stand", "rows", "owing", "unshown"}
        for fact in ledger:
            key = fact["path"], fact["row"]
            if key not in proved:
                continue
            plain = proofs[fact["flag"], False]
            # 退款 in a summary or a remark decides no direction (ruling of 2026-12-24): where no balance proves the
            # row, it is read as the same row without the word. In the bank's own kind of posting it stands.
            remark = (fact["held"] and fact.get("unworded") and not proved[key] and key not in owed and fact["flag"] == "out"
                      and not fact.get("kind_refund"))
            # The balances about it say that it was received, though they do not prove it: it was not paid.
            ways = (ledgers.closes(fact) if fact["flag"] == "out" and not proved[key] and not fact.get("reversal")
                    and fact["time"] is not None and verdict != "unshown" and not ahead else set())
            received = (fact["flag"] == "out" and not proved[key] and not fact.get("reversal") and fact["time"] is not None
                        and (moved.get(fact["row"]) == {"in"} or ways == {"in"}))
            # The balances say that some of the open rows about it came back, not which.
            unclear = ways == {"in", "out"}
            held, decided = fact["held"] and not remark, fact["status"] == DECIDED or remark
            peers = plain + proofs[fact["flag"], True] if held else plain
            steady = verdict in {"stand", "rows", "owing"} and not held and not fact.get("witness")
            if steady and fact["flag"] == "out" and proved[key] != "out" and plain["in"] * 5 < plain.total():
                # The table writes a payment with a minus. A balance that reads one as received may be a
                # row left out; one row written another way does not change that.
                direction = "out", "explicit_direction", proved[key] == "in"
            elif verdict == "question" or steady and proved[key] == "in" and (not taken_back or plain["out"] > plain["in"] or fact["flag"] == "in"):
                direction = None
            elif fact.get("reversal") and not proved[key]:
                direction = _turned(fact["flag"]), "explicit_direction"  # It takes back what its flag names.
            elif minus_is_out and not proved[key] and set(peers) == {"in"}:
                direction = None
            elif proved[key]:
                direction = proved[key], WITNESS_BASIS if fact.get("witness") else RUNNING_BASIS
            elif len(peers) == 1 and (set(peers) == {"out"} or held or peers["in"] >= 2):
                direction = next(iter(peers)), PEER_BASIS
            elif (not peers and not held and decided
                  and (notation or stated_out and fact["flag"] == "out"
                       and not proofs["out", True]["in"])):
                # No balance reads the minus: it agrees with 出 (2026-12-04), unless a like row was money back.
                direction = "out", "explicit_direction"
                if asked is not None and ways != {"out"} and (
                        balanced and fact["amount"] in paid or signs["out", "-"] <= signs["out", "+"] > 0 and not plain["out"]):
                    asked.add(key)
            else:
                direction = None
            if (received or unclear) and direction and direction[0] == "out" and (remark or len(direction) == 2 and direction[1] == "explicit_direction"):
                direction = None
            if (direction is None and fact["flag"] == "out" and stated_out and not proved[key] and key not in owed
                    and verdict != "unshown" and fact["time"] is not None and agreed[True] and not agreed[False]):
                # The flags of the ledger are right. Where the balances about the row close with it paid, so it was, as
                # its flag says. Else, whatever its summary says, it is as every other 出 with a minus that a balance
                # proves, where those were money back and the ledger writes its payments without a minus.
                if ways == {"out"}:
                    direction = "out", "explicit_direction"
                elif ways <= {"in"} and set(alike) == {"in"} and alike["in"] >= 2 and not minus_is_out and moved.get(fact["row"]) != {"out"}:
                    direction = "in", PEER_BASIS
            outcomes[key] = (("direction", *direction) if direction else
                             ("question", CONFLICT if fact["flag"] == "in" and not fact["held"] else "negative_amount"))
    return outcomes


def _card_region(members):
    """F53 (review B1): a liability book is named only by its header or
    pre-table markers; action words never make one."""
    return any(fact.get("card_ledger") for fact in members)


def _card_outcome(fact, chain):
    written = "out" if fact["sign"] == "+" else "in"
    if fact.get("action") == written:
        return ("direction", written, CARD_BASIS)
    direction, basis = chain
    if direction:
        return ("direction", direction, basis)
    reason = CONFLICT if fact.get("action") else "negative_amount" if fact["sign"] == "-" else "missing_direction"
    return ("question", reason)


def decide(facts, unlocated, failed=()):
    """Pass-two decisions from pass one's facts, or None when nothing changes.

    A fact: path, header, row, status, direction, basis, candidates, flag,
    held, sign, amount, own, card, currency, number, time, utc, midnight,
    balance, before, witness, sign_read, positive_candidate, contradiction,
    refund, column, reason, coded, strict, declared. unlocated: (path,
    header) regions holding a data row pass one could not place by own
    account, currency and time. failed: the facts of the rows whose own status
    cell says they failed, as they would read had they happened. strict: a row of a registered 32-column
    archive member whose strict reversal pairing reads its held rows first;
    their decisions are returned apart ("fallback") for the rows that
    pairing leaves unpaired. flagged_negative, wording, kind_wording,
    balance_kind, table: what flagged_books reads a written flag by.
    """
    from . import table_restorations
    final, status_final, fallback = {}, {}, {}
    _by_subaccount(facts)
    # A ledger whose flags all stand against its balances is turned first, so
    # that every step below (reversal pairs too) reads its rows as they moved.
    books, as_written = flagged_books(facts), facts
    turned = {(fact["path"], fact["row"]) for ledger, _, verdict, _ in books if verdict == "reversed"
              for fact in ledger if _plain_flag(fact)}
    if turned:
        def turn(fact):
            if (fact["path"], fact["row"]) not in turned:
                return fact
            return {**fact, "flag": _turned(fact["flag"]), "direction": _turned(fact["direction"]), "basis": BOOK_BASIS}
        facts = [turn(fact) for fact in facts]
        books = [([turn(fact) for fact in ledger], *rest) for ledger, *rest in books]
    majorities = _column_majorities(facts)
    # A registered strict-pairing format pairs the rows it reads (held or
    # coded rows) itself; D6 never pairs those again, so a pair it refuses is
    # not formed here; a refusal made before any original was read (an
    # unsigned negative, or no original found) is no refusal of a pair, and
    # the balance pairing may still pair it (resolve_strict, "rescue").
    # Every other row of such a table pairs by D6 as anywhere (review H1, 乙).
    # F69: a held row the strict grammar does not claim as a cancellation
    # (冲销, 抹账, 退汇, a reversal naming its original) is not read by it:
    # the one recognition below pairs it as in any table.
    def watched(fact):
        return fact.get("strict") and (fact["coded"] or fact["held"] and fact.get("strict_claim", True))
    unwatched = [fact for fact in facts if not watched(fact)]
    watched_rows = {(fact["path"], fact["row"]): watched(fact) for fact in facts}
    # Balances that run against the flags read the flags' way round, whether as money owed or as a question.
    owing = {(fact["path"], fact["row"]) for ledger, _, verdict, against in books
             if verdict == "owing" or verdict == "question" and len(against) * 2 > len(ledger) for fact in ledger}
    ledgers = _Ledgers(facts, majorities, owing, failed)
    doubts, held_doubts = {}, {}
    paired, voided, apart = _reversal_pairs(unwatched, ledgers, doubts=doubts) if PAIRS else {}, {}, set()
    if PAIRS and failed:
        # The flags of a failed row are written as those of its ledger are.
        reversed_books = {(fact["path"], fact.get("table", fact["header"]), *_ledger(fact)[2:])
                          for ledger, _, verdict, _ in books if verdict == "reversed" for fact in ledger[:1]}
        failed = [{**fact, "flag": _turned(fact["flag"])} if fact["flag"] and (
                      fact["path"], fact.get("table", fact["header"]), *_ledger(fact)[2:]) in reversed_books else fact
                  for fact in failed]
        voided, apart = _of_failed(unwatched, failed, ledgers, paired)
    # Without the reversals told apart, another one may take the payment they leave: it is asked the same.
    fresh = apart | _of_waiting(facts, failed, ledgers, paired)
    while fresh:
        apart |= fresh
        doubts.clear()
        paired = _reversal_pairs([fact for fact in unwatched if (fact["path"], fact["row"]) not in apart], ledgers, doubts=doubts)
        fresh = _of_waiting(facts, failed, ledgers, paired)
    paired |= voided
    # Money that came back in a row writing the payment's direction again. A row the table prints twice is one
    # posting: it is looked for among the first prints, and every copy takes the answer of its first. The strict
    # pairing reads its originals and the rows before them as the table writes them.
    folded = table_restorations.copies(facts)
    once = [fact for fact in facts if (fact["path"], fact["row"]) not in folded]
    returned = table_restorations.spread(table_restorations.find(
        once, majorities, paired=paired, fixed=_strict_reach(once, watched), unlocated=unlocated, folded=folded), folded)
    # The shared balance chain (F16), broken at the reversal class (F69).
    proven = _chain_movements(facts, unlocated, chain_breaks(facts, paired))
    codes = _code_meanings(facts, unlocated, proven)
    regions = defaultdict(list)
    for fact in facts:
        regions[fact["path"], fact["header"]].append(fact)
    minuses = set()
    flagged = flag_outcomes(books, proven, paired, ledgers, minuses)
    for region, members in regions.items():
        card = _card_region(members)
        for fact in members:
            # A registered archive's strict pairing contract requires an
            # explicit success code; the chain does not admit its rows.
            if fact.get("status_unknown") and not fact.get("strict"):
                # D1/F49: a balance chain that proves the balance moved by the
                # amount counts the row; an unproved hold is a limit change.
                moved, _ = chain_direction(fact, proven, liability=card)
                if moved:
                    status_final[fact["path"], fact["row"]] = "counted"
                elif fact.get("hold"):
                    status_final[fact["path"], fact["row"]] = "void"
        chain = {fact["row"]: chain_direction(fact, proven, liability=card) for fact in members
                 if fact["status"] != "other"}

        def target(fact):
            """Strict held rows and both rows of their region's pairs wait for the strict pairing."""
            return fallback if watched(fact) else final

        if card:
            for fact in members:
                key = fact["path"], fact["row"]
                if fact["status"] == "other":
                    continue
                if key in paired:
                    target(fact)[key] = ("pair", paired[key])
                elif key in returned:
                    target(fact)[key] = ("direction", returned[key], RUNNING_BASIS)
                elif key in flagged:
                    target(fact)[key] = flagged[key]
                elif fact["flag"] or fact["column"] or fact.get("declared") or fact["sign"] not in {"+", "-"}:
                    continue  # A flag, a 收入/支出 column or a closed declaration states the direction (M7).
                else:
                    target(fact)[key] = _card_outcome(fact, chain[fact["row"]])
            continue
        evidence = any(fact["sign_read"] and (fact["path"], fact["row"]) not in paired
                       and fact.get("action_word") != "还款" for fact in members)
        # M9: a row whose wording blocks its own sign reading waits itself; it
        # does not mark the region as contradicting its signs.
        contradicted = (any(fact["contradiction"] for fact in members)
                        or any(fact.get("flagged_negative") and flagged.get((fact["path"], fact["row"]), ())[:2] != ("direction", "out")
                               for fact in members))
        for fact in members:
            direction = chain.get(fact["row"], (None, None))[0]
            if fact["sign_read"] and direction and direction != fact["direction"]:
                contradicted = True
        positive = (evidence or not POSITIVE_NEEDS_REGION_NEGATIVE) and not contradicted
        if positive and any(fact["positive_candidate"] and chain.get(fact["row"], (None,))[0] == "out"
                            for fact in members):
            positive = False
        for fact in members:
            key = fact["path"], fact["row"]
            if fact["status"] == "other":
                continue
            outcomes = target(fact)
            if key in paired:
                outcomes[key] = ("pair", paired[key])
                continue
            if key in returned:
                outcomes[key] = ("direction", returned[key], RUNNING_BASIS)
                continue
            if key in flagged:
                outcomes[key] = flagged[key]
                continue
            direction, basis = chain[fact["row"]]
            code = fact.get("code")
            if code is not None and not fact["column"] and not fact["held"]:
                # F6 with review B2: a code's file-wide meaning reads rows that
                # have only a code; a written sign is read by step 2, and an
                # inferred meaning against it is a conflict (chain, then 2+1).
                meaning = codes.get(code)
                if fact["status"] != DECIDED:
                    outcomes[key] = (("direction", meaning, CODE_BASIS) if meaning else
                                     ("question", "negative_amount" if fact["sign"] == "-" else "missing_direction"))
                    continue
                if meaning and meaning != fact["direction"]:
                    outcomes[key] = ("direction", direction, basis) if direction else ("question", CONFLICT)
                    continue
            if fact["column"]:
                majority = majorities.get((fact["path"], fact["header"], fact["column"]))
                reading = None if majority is None else _read(fact, majorities)
                # L1 (narrowed): only a row whose column and an agreeing flag
                # are both written stands against its balances (D4 item 6, a
                # breakpoint). A row with only its column follows step 1: the
                # balance chain's direction comes first, then the column.
                conflict = bool(fact["flag"] and reading and fact["flag"] != reading)
                ambiguous = (majority is None or fact["sign"] != majority or fact["held"] or conflict
                             or not fact["flag"])
                if not ambiguous:
                    outcomes[key] = ("direction", reading, "explicit_direction" if fact["flag"] else "split_amount",
                                     bool(direction and direction != reading))
                elif direction:
                    outcomes[key] = ("direction", direction, basis)
                elif reading and not conflict and not fact["held"]:
                    outcomes[key] = ("direction", reading, "explicit_direction" if fact["flag"] else "split_amount")
                else:
                    outcomes[key] = ("question", "conflicting_direction" if conflict
                                     else "negative_amount" if fact["sign"] == "-" else "missing_direction")
                continue
            status, written = fact["status"], fact["direction"]
            if status == UNDECIDED and fact["positive_candidate"] and positive:
                status, written, written_basis = DECIDED, "in", SIGN_BASIS
            else:
                written_basis = fact["basis"]
            if fact.get("reversal") and fact["flag"]:
                # A reversal without its original moves as the balances say, else by its flag, which a minus turns.
                outcomes[key] = ("direction", direction, basis) if direction else (
                    "direction", _read(fact, majorities), "explicit_direction")
            elif status == DECIDED:
                # D4 item 6: a written direction stands but where flagged_books reads its ledger by the balances.
                outcomes[key] = ("direction", written, written_basis, bool(direction and direction != written))
            elif direction and direction in fact["candidates"]:
                outcomes[key] = ("direction", direction, basis)
            else:
                outcomes[key] = ("question", (fact["reason"] if fact["reason"] in {CONFLICT, "conflicting_direction"} else CONFLICT)
                                 if status == CONFLICT_STATUS
                                 else "negative_amount" if fact["sign"] == "-" else "missing_direction")
    by_key = {(fact["path"], fact["row"]): fact for fact in as_written}

    def changed(outcomes):
        result = {}
        for key, outcome in outcomes.items():
            fact = by_key[key]
            if (outcome[0] == "direction" and fact["status"] == DECIDED and fact["direction"] == outcome[1]
                    and fact["basis"] == outcome[2] and not (len(outcome) > 3 and outcome[3])):
                continue
            if outcome[0] == "question" and fact["status"] != DECIDED and fact["reason"] == outcome[1]:
                continue
            result[key] = outcome
        return result

    outcomes = {**final, **fallback}
    marks = ({**_unmatched_marks(facts, paired, outcomes, lambda fact: not watched(fact), doubts), **_roles(facts, paired)}
             if PAIRS else {})
    for key in minuses:
        if (outcomes.get(key, ("",))[0] == "direction"
                and (by_key[key]["reason"] in _PAIRABLE_REASONS or status_final.get(key) == "counted")):
            marks.setdefault(key, {"why": MINUS_REASON})
    # The pair of each strict-read reversal, with the role of its row, if the strict pairing forms none.
    rescue = _reversal_pairs([fact for fact in facts if (fact["path"], fact["row"]) not in apart], ledgers, paired, held_doubts) if PAIRS else {}
    if rescue:
        def refused():
            told = _of_failed(facts, failed, ledgers, {**paired, **rescue})[1] if failed else set()
            return _of_waiting(facts, failed, ledgers, rescue) | rescue.keys() & told
        while fresh := refused():
            apart |= fresh
            held_doubts.clear()
            rescue = _reversal_pairs([fact for fact in facts if (fact["path"], fact["row"]) not in apart], ledgers, paired, held_doubts)
    rescue = ({key: partner for key, partner in rescue.items()
               if watched_rows[key] or watched_rows[key[0], partner]} if PAIRS else {})
    rescue = {key: (rescue[key], mark["role"]) for key, mark in _roles(facts, rescue).items()}
    # Marks for the strict pairing's own rows, if it leaves them unpaired.
    held_marks = _unmatched_marks(facts, paired, outcomes, watched, held_doubts) if PAIRS else {}
    overrides, fallback = changed(final), changed(fallback)
    if (not overrides and not status_final and not fallback and not marks and not held_marks and not rescue):
        return None
    return {"direction": overrides, "status": status_final, "fallback": fallback,
            "marks": marks, "held_marks": held_marks, "rescue": rescue}
