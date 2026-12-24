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

Pairs (D6): a reversal-worded or ``是否冲正`` marked row, or two rows of one
own ledger and currency with the same issued number and absolute amount and
opposite signs, pair as one reversal: both rows stay retrievable and neither
counts. The registered archives' strict pairing keeps its own rule.
"""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
import json
import re

from . import account_kinds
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
# (flagged_books). Version 5: rows that share a number are a reversal only
# where wording, a minus or their balances say so (_pairs). 6: what the case's
# account material calls an account (account_kinds) says how its balance reads,
# and the words of a card statement no longer say a direction (_card_notation).
VERSION = 6
# The reading's name and version as a committed source records it
# (importer.SOURCE_READINGS keeps every version a source may carry).
READING = "amount-sign-reading-v6"
# The name a committed source and a session's readings dictionary give it.
RECEIPT_KEY = "amount_sign"
# The readings that run the strict cancellation pairing on every complete
# 32-column table, a standalone one included (v2 on, F65/F69).
STRICT_READINGS = frozenset(("amount-sign-reading-v2", "amount-sign-reading-v3", "amount-sign-reading-v4",
                             "amount-sign-reading-v5", "amount-sign-reading-v6"))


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
UNPROVEN_REASON = "只有冲正字样，余额和流水号都不能证明"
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
# F69: 退汇 (a returned remittance) reverses; 退回 and 退款 are refunds. A
# negated word (未冲正, 非冲正, 不冲正, 无冲正) names no reversal.
REVERSAL_WORDS = ("冲正", "撤销", "冲销", "抹账", "退汇", "沖正", "撤銷", "沖銷", "抹帳", "退匯")
REFUND_WORDS = ("退款", "退货", "退税", "退回", "退貨", "退稅")
# A closed list that may only block a sign reading of that sign.
BLOCK_POSITIVE = ("转出", "付款", "取现")
BLOCK_NEGATIVE = ("转入", "收款")
# F53 (2026-12-04): a credit card or other liability ledger turns the sign
# around (a purchase is positive, a repayment negative). Its header or
# preamble shows such a ledger.
CARD_MARKERS = ("信用卡", "贷记卡", "账单日", "到期还款日", "本期应还", "最低还款", "还款")
CARD_LAST4 = ("卡号后四位", "卡号末四位", "卡号后4位", "卡号末4位")
CARD_POSTING_DATE = ("入账日期", "记账日期", "入账日", "记账日")
ACTION_OUT = ("消费", "取现", "分期", "手续费", "利息", "年费")
ACTION_IN = ("还款", "退货", "退款", "溢缴款转入", "返现")
# Version 6 (user ruling of 2026-12-24): the sign states it alone. The words are
# mostly written by the parties: they may leave a whole book undecided
# (_card_notation), never say a direction.
CARD_BASIS = "source_card_sign"
CARD_CONVENTION = "信用卡账簿的金额正负号：正为卡账户付出、负为卡账户收入"
_ACTION_OUT = re.compile("|".join(ACTION_OUT))
_ACTION_IN = re.compile("|".join(ACTION_IN))
# A column marking reversals (D6) and the values that mark one.
REVERSAL_MARK_HEADINGS = frozenset(("是否冲正", "冲正标志", "冲正标识", "冲正标记", "是否冲正交易", "是否沖正"))
REVERSAL_MARK_VALUES = frozenset(("是", "y", "yes"))
# Recognition: 撤销 names a reversal unless it revokes one of a closed list
# of non-transaction objects (撤销预约, 撤销挂失, …), is negated (未撤销,
# 不可撤销) or sits in a row table_status reads as a limit action (撤销冻结,
# 预授权撤销). Recognition only holds a negative and marks the row; a missed
# object never books a wrong amount (review of be8b34c). Pairing by the
# balance alone needs a strong word (strong_reversal): the other words, a
# 撤销 of anything else (撤销授信费), never pair two real movements.
_REVOKE = ("撤销", "撤銷")
_REVERSAL = re.compile("|".join(word for word in REVERSAL_WORDS if word not in _REVOKE))
NON_TRANSACTION_REVOCATIONS = ("预约", "委托", "账户", "帐户", "挂失", "授权", "止付", "圈存", "冻结", "签约", "绑定",
                               "申请", "登记")
_NOT_REVOKED = re.compile(r"(?:不可|无法|不能)\s*(?:撤销|撤銷)|(?:撤销|撤銷)\s*[-—:：（(]?\s*(?:"
                          + "|".join(NON_TRANSACTION_REVOCATIONS) + ")")
_REVOKED = re.compile(r"撤销|撤銷")
_TRANSACTION_OBJECTS = r"(?:交易|转账|轉賬|轉帳|支付|汇款|匯款|消费|消費|付款|POS|pos|取现|取現|代付|代扣|退货|退貨|存款|取款|预授权完成)"
_STRONG_REVOKED = re.compile(
    rf"{_TRANSACTION_OBJECTS}\s*[-—:：（(]?\s*(?:撤销|撤銷)|(?:撤销|撤銷)\s*[-—:：（(]?\s*{_TRANSACTION_OBJECTS}|已(?:撤销|撤銷)")
_CELLS = re.compile(r"[；;,，、\s]+")
# A refund reversed (退货撤销) is a reversal, not a refund.
_REFUND_REVOKED = re.compile("(?:" + "|".join(REFUND_WORDS) + r")\s*(?:撤销|撤銷)")
_REFUND = re.compile("|".join(REFUND_WORDS))
_NEGATED = re.compile(r"(?:未|非|不|无|無|没有|沒有|没|沒|并未|尚未|未经|未經|未被)\s*(?:" + "|".join(REVERSAL_WORDS + REFUND_WORDS) + ")")
# F69: the original a reversal names in its own text (原交易流水号：…, 原流水号…).
_ORIGINAL_NUMBER = re.compile(r"原(?:交易)?流水号?\s*[:：=]?\s*([0-9A-Za-z][0-9A-Za-z_./-]*)")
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
    text = _NEGATED.sub(" ", text or "")
    if table_status.action(text) in {"hold", "unclear"}:
        return False
    return bool(_REVERSAL.search(text) or _REVOKED.search(_NOT_REVOKED.sub(" ", text)))


# A charge in the reversal's own cell (冲正手续费, 撤销汇款手续费): a fee, not
# the transaction, is named; it never pairs by the balance alone. 消费 is a
# purchase, not a fee.
_CHARGE = re.compile(r"(?<![消])[费費]|佣金|利息")


def strong_reversal(text):
    """Whether a recognised reversal is worded strongly enough to pair by the
    balance alone: 冲正, 冲销, 抹账, 退汇, or 撤销 of a transaction (POS撤销,
    撤销-转账, 已撤销) or as a whole cell, in a cell (the summary and type
    cells are joined by "；") that names no charge (费, 手续费, 服务费, 佣金,
    利息, …)."""
    if not reversal(text):
        return False
    for cell in (text or "").split("；"):
        if not reversal(cell) or _CHARGE.search(cell):
            continue
        cell = _NEGATED.sub(" ", cell)
        if (_REVERSAL.search(cell) or _STRONG_REVOKED.search(cell)
                or any(part in _REVOKE for part in _CELLS.split(cell))):
            return True
    return False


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
# The flags stand and count, but the account material disagrees with the
# postings, or with another material, about what this balance is.
DOUBT_REASON = "收付标志与本账户余额变动相反，账户资料又与流水或另一份资料不符，已按收付标志计入"
SIGN_DOUBT_REASON = "账户资料写明是信用卡等欠款账，或两份资料说法不同，金额正负号与余额却都像存款写法，已按正负号计入"
NOTATION_DOUBT_REASON = "欠款账的正负号怎样表示收付没有足够依据印证，或与摘要相反，已按现有依据计入"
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
                "candidates": {override[1]}, "forced": True, "breakpoint": len(override) > 3 and override[3],
                "doubt": override[4] if len(override) > 4 else None}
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


def _chain_movements(facts, unlocated, breaks, ranks=None):
    """{(path, row): signed movement} the shared balance chain proves (F16).

    One stream per region, own account, card and currency, in physical row
    order (balance_chain.streams); a row the region could not place breaks
    every stream there. Every row is offered both ways (the objective
    balance difference, as the single rule before it), so a written sign is
    compared with what the balances alone prove. A row of the reversal class
    (``breaks``; a decided plain row of a pair is offered only its proven
    movement) and a balance outside the ordinary vocabulary
    (``chain_balance`` false) break the chain in place; a region holding an
    unplaced data row (``unlocated``) is not read. ``ranks``, when given,
    receives each placed row's proven posting place: {(path, row):
    (segment, rank)}.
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
            for index, ((fact, _), movement) in enumerate(zip(stream, chain.movement)):
                if fact is not None and movement:
                    proven[fact["path"], fact["row"]] = movement
                if fact is not None and ranks is not None and chain.segment[index] is not None:
                    ranks[fact["path"], fact["row"]] = ((fact["path"], fact["header"], number, chain.segment[index]),
                                                        chain.rank[index])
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


def _book(fact):
    """One own ledger of one table, a header printed again included."""
    return fact["path"], fact.get("table", fact["header"]), *_ledger(fact)[2:]


def _debt_balances(facts):
    """(books of a debt written as negative balances, books of a debt whose balances no rule can read).

    Where every balance of a card is negative, that is money owed, and moves as
    a deposit's: down with a payment. A positive one is money owed under a card
    statement's own heading (F53), and a negative beside it money paid in
    advance. In a table that only the account material calls a card's, a
    positive balance may be either, so it says no direction there; nor does any
    under a card's heading where the material says a deposit.
    """
    signs = defaultdict(Counter)
    for fact in facts:
        if fact.get("balance") is not None and (fact.get("card_ledger") or fact.get("account_kind") in {"owed", "conflict"}):
            balance = Decimal(fact["balance"])
            signs[_book(fact)][(balance > 0) - (balance < 0)] += 1
    headed = {_book(fact) for fact in facts if fact.get("card_ledger")}
    denied = {_book(fact) for fact in facts if fact.get("card_ledger") and fact.get("account_kind") in {"held", "conflict"}}
    return ({book for book, count in signs.items() if count[-1] and not count[1]},
            denied | {book for book, count in signs.items() if book not in headed and count[1]})


def _nonzero(fact):
    return fact.get("balance") is not None and Decimal(fact["balance"]) != 0


def _chain_in_book(fact, proven, below, unread):
    """chain_direction as the row's own book writes its balance (_debt_balances)."""
    book = _book(fact)
    if book in unread:
        return None, None
    return chain_direction(fact, proven, liability=bool(fact.get("card_ledger")) and book not in below)


def _rising_debts(facts, proven):
    """The books of a debt whose own flags, or signs alone, read so that a payment out raises the balance."""
    raised = Counter()
    for fact in facts:
        movement = proven.get((fact["path"], fact["row"]))
        if (movement and (fact["flag"] and fact["sign"] == "+" or _by_sign_alone(fact)) and not fact.get("reversal")
                and not fact["column"] and (fact.get("card_ledger") or fact.get("account_kind") == "owed")):
            raised[_book(fact)] += 1 if (movement > 0) == (_read(fact, {}) == "out") else -1
    return {book for book, count in raised.items() if count > 0}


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


def _pairs(facts, majorities, ledgers, refused=None):
    """D6: a posting and its reversal: two rows of one own ledger, counterparty and currency with one issued
    number (never a placeholder such as 0000) and absolute amount, read in opposite directions, of which
    something says one takes the other back (2026-12-23): a reversal mark, reversal wording the rest of the
    table bears out (_Ledger.backed), a minus its table does not write as a matter of course, or balances that go
    and come back. One number alone joins money paid in and out again as often as a reversal, so both rows then
    count. ``refused`` receives the pairs only their wording speaks for."""
    groups = defaultdict(list)
    for fact in facts:
        if not placeholder_number(fact["number"]) and _pairable(fact):
            groups[_ledger(fact), fact["number"], fact["amount"]].append(fact)
    paired = {}
    for members in groups.values():
        # Opposite readings; one counterparty as the strict pairing reads it
        # (a row naming none does not differ; two named, different parties
        # are no reversal of each other); a refund is a real movement.
        if len(members) != 2 or _apart_by_day(*members):
            continue
        first, second = members
        found = paired if ledgers.of(first).reverses(first, second) else refused
        if found is paired or found is not None and _worded(first, second) and _partners(first, second, majorities):
            found[first["path"], first["row"]] = second["row"]
            found[second["path"], second["row"]] = first["row"]
    return paired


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


def _worded(first, second):
    return bool(first.get("reversal") or second.get("reversal"))


class _Ledgers:
    """Every own ledger of the facts, each read once when a pair in it is asked about. ``owing``: the (path, row)
    of ledgers whose balance is a debt."""

    def __init__(self, facts, majorities, owing=frozenset()):
        self.majorities, self.owing, self.read = majorities, owing, {}
        self.rows, self.numbers = defaultdict(list), defaultdict(set)
        for fact in facts:
            self.rows[_ledger(fact)].append(fact)
            if fact["number"]:
                self.numbers[fact["path"], fact["number"], (fact["time"] or "")[:10]].add(fact["row"])
        # A table that prints its header again goes on in the next region: the last row of one has a row after it.
        self.regions = Counter((path, *book) for path, _, *book in self.rows)

    def of(self, fact):
        key = _ledger(fact)
        if key not in self.read:
            self.read[key] = _Ledger(self.rows[key], self.majorities, self.owing,
                                     self.regions[key[0], *key[2:]] > 1, self.numbers)
        return self.read[key]


def _apart_by_day(first, second):
    """Whether a counter that starts again (six digits at most) names two postings of different days."""
    digits = re.sub(r"[\W_]", "", first["number"] or "")
    return digits.isdigit() and len(digits.lstrip("0")) <= 6 and (first["time"] or "")[:10] != (second["time"] or "")[:10]


def _own_number(fact):
    """Whether a number names one posting: no short counter, no date, no clock of its own row."""
    digits = re.sub(r"[\W_]", "", fact["number"] or "")
    if not digits.isdigit():
        return True
    clock = re.sub(r"\D", "", fact["time"] or "")[:14]
    return len(digits.lstrip("0")) > 6 and not (digits[:8] == clock[:8] and (
        digits in (clock[:8], clock[:12], clock) or len(digits) == 14 and bool(fact.get("midnight"))))


class _Ledger:
    """One own ledger, read once: its rows by the clock, and what its minus means."""

    def __init__(self, rows, majorities, owing, continued, numbers):
        self.majorities, self.continued, self.numbers = majorities, continued, numbers
        written = sorted(rows, key=lambda fact: fact["row"])
        self.written = {fact["row"]: index for index, fact in enumerate(written)}
        self.untimed = [index for index, fact in enumerate(written) if not fact["time"]]
        self.owing = any((fact["path"], fact["row"]) in owing for fact in rows)
        # flagged_books turned the plain rows of a ledger written the wrong way round, not those with a minus.
        self.turned = any(fact["basis"] == BOOK_BASIS for fact in rows)
        signs = Counter((self.flag(fact), fact["sign"]) for fact in rows if fact["flag"] and not fact["held"])
        self.plain_payments = signs["out", "+"] > signs["out", "-"]
        timed = [fact for fact in rows if fact["time"]]  # A row whose amount nobody can read keeps its place.
        self.ticks, self.place = [], {}
        if len({bool(fact.get("utc")) for fact in timed}) != 1:
            return
        untimed = {fact["time"][:10] for fact in timed if fact.get("midnight")}
        ticks = defaultdict(list)
        for fact in timed:
            moment = _clock(fact)
            day = fact["time"][:10] in untimed
            ticks[datetime.combine(moment.date(), datetime.min.time(), moment.tzinfo) if day else moment].append(fact)
        for index, moment in enumerate(sorted(ticks)):
            self.ticks.append(ticks[moment])
            self.place.update(((fact["path"], fact["row"]), index) for fact in ticks[moment])

    def flag(self, fact):
        return _turned(fact["flag"]) if self.turned and fact["sign"] == "-" else fact["flag"]

    def taken_back(self, fact):
        """Whether a row's minus says its money is taken back: beside 进; beside 出 where the table writes more
        payments without one; or against the sign of its 收入/支出 column. A signed amount alone is a direction."""
        if fact["column"]:
            usual = self.majorities.get((fact["path"], fact["header"], fact["column"]))
            return usual is not None and fact["sign"] != usual
        return fact["sign"] == "-" and (self.flag(fact) == "in" or self.flag(fact) == "out" and self.plain_payments)

    def direction(self, fact):
        """The way the money went: a minus that takes money back turns the flag beside it."""
        if fact["column"] or not fact["flag"] or fact["held"] or fact.get("reversal"):
            return _read(fact, self.majorities)
        return _turned(self.flag(fact)) if self.taken_back(fact) else self.flag(fact)

    def reverses(self, first, second):
        worded = _worded(first, second)
        if not _partners(first, second, self.majorities, None if worded else self.direction):
            return False
        if worded and self.backed(first, second):
            return True
        if self.taken_back(first) or self.taken_back(second):
            # Beside a flag a minus is also how a table writes a payment: the balance must show the money coming
            # back. A 收入 or 支出 column writes the other way in the other column, so there it is enough itself.
            return (self.follows(first, second) and not self.denied(first) and not self.denied(second)
                    and any(self.taken_back(fact) and (fact["column"] or self.moved(fact) == {True})
                            for fact in (first, second)))
        return not worded and self.returned(first, second)

    def backed(self, first, second, number=None):
        """Whether more than its wording says one row reverses the other (2026-12-24): a summary, a remark and at
        some banks the type are free text, which supports a pair but proves none. A column that marks reversals,
        the balance back where it was, or one long number no other row of the table bears that day does, unless
        the balances say a row moved the other way. ``number``: the original's, where the reversal names it."""
        if self.restored(first, second):
            return True
        if self.denied(first) or self.denied(second):
            return False
        if first.get("marked") or second.get("marked"):
            return True
        number = number or first["number"]
        return (all(_own_number({**fact, "number": number}) for fact in (first, second))
                and {row for fact in (first, second) for row in self.numbers.get(
                    (fact["path"], number, (fact["time"] or "")[:10]), ())} <= {first["row"], second["row"]})

    def restored(self, first, second):
        """Whether the balances lead away by the amount and back: what the later row leaves is what stood before
        the earlier one, whatever stands between. A reversal comes after what it reverses."""
        rows = [(self.place.get((fact["path"], fact["row"])), fact) for fact in (first, second)]
        if any(at is None or self.balance(fact) is None for at, fact in rows):
            return False
        (start, one), (end, other) = sorted(rows, key=lambda row: row[0])

        def back(earlier, later):
            if start != end and earlier.get("reversal") and not later.get("reversal"):
                return False
            left = self.balance(later)
            if abs(left - self.balance(earlier)) != Decimal(earlier["amount"]):
                return False
            if earlier.get("before_balance") is not None:
                return Decimal(earlier["before_balance"]) == left
            return any(self.balance(fact) == left for tick in self.ticks[max(start - 1, 0):end + 1] for fact in tick
                       if fact is not earlier and fact is not later)
        return back(one, other) or start == end and back(other, one)

    def change(self, fact):
        amount = Decimal(fact["amount"])
        return amount if (self.direction(fact) == "in") != self.owing else -amount

    def balance(self, fact):
        balance = fact.get("balance") if fact.get("chain_balance", True) else None
        return None if balance is None else Decimal(balance)

    def follows(self, first, second):
        """Whether the row whose minus takes money back comes after the other: money taken back first and then
        paid is a new payment (2026-12-23). In one second or on one date the balance before both must say so."""
        rows = [(self.place.get((fact["path"], fact["row"])), fact) for fact in (first, second)]
        if any(at is None for at, _ in rows):
            return False
        (at, earlier), (then, later) = sorted(rows, key=lambda row: row[0])
        if at != then:
            return self.taken_back(later)
        if len(self.ticks[at]) != 2:
            return False  # Another row of that moment may be what brings the balance back.
        before = {self.balance(fact) for fact in self.ticks[at - 1]} - {None} if at else set()
        return any(self.taken_back(back) and self.balance(back) in before and self.balance(other) not in before
                   for back, other in ((earlier, later), (later, earlier)))

    def denied(self, fact):
        """Whether the balances before a row say it moved the other way."""
        return self.moved(fact) == {False}

    def moved(self, fact):
        """Whether the balances before a row lead to its own by its movement (True), by the opposite one (False)."""
        at, balance = self.place.get((fact["path"], fact["row"])), self.balance(fact)
        if at is None or balance is None:
            return set()
        before = {self.balance(other) for other in [*self.ticks[at], *(self.ticks[at - 1] if at else ())] if other is not fact}
        return {way for way, start in ((True, balance - self.change(fact)), (False, balance + self.change(fact))) if start in before}

    def returned(self, first, second):
        """Whether the balances prove a payment came back at once: B, B - a, B in neighbouring rows, which also
        join the rows before and after them. Any row whose place the clock leaves open decides nothing."""
        paid, back = sorted((first, second), key=lambda fact: self.direction(fact) != "out")
        left, went = (self.place.get((fact["path"], fact["row"])) for fact in (paid, back))
        low, start = self.balance(paid), self.balance(back)
        if (None in (left, went, low, start) or not left or went - left not in (0, 1)
                or any(len(self.ticks[at]) != (2 if left == went else 1) for at in (left, went))
                or paid["time"][:10] != back["time"][:10] or not _own_number(paid) or not _own_number(back)
                or start + self.change(paid) != low):
            return False
        # A row without a clock stands where the table writes it: between the two or next to them it may be the one between.
        first, last = sorted(self.written[fact["row"]] for fact in (paid, back))
        if bisect_left(self.untimed, first - 1) != bisect_right(self.untimed, last + 1):
            return False
        before = {self.balance(fact) for fact in self.ticks[left - 1]}
        after = self.ticks[went + 1] if went + 1 < len(self.ticks) else ()
        return (start in before and not (left == went and low in before)
                and (not after and not self.continued or any(fact.get("amount") is not None and self.balance(fact) is not None
                                      and abs(self.balance(fact) - start) == Decimal(fact["amount"]) for fact in after)))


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


def _tied(members, index):
    """The positions of the rows sharing one clock with members[index], as a
    range: their written order proves no posting order."""
    start = end = index
    while start > 0 and members[start - 1]["time"] == members[index]["time"]:
        start -= 1
    while end + 1 < len(members) and members[end + 1]["time"] == members[index]["time"]:
        end += 1
    return start, end


def _readings(members, index, ranks, placed):
    """[(row just before, balance before that row)] members[index] may be
    posted after. A shared clock says only that the order is unknown, not
    that any tied row is adjacent (review of da73867, high A): when the row
    lies in an oriented segment, the balance chain's proven posting order
    (``ranks``) gives the one reading, or none for the segment's first
    posting; only a row the chain could not place (no oriented segment, or a
    break) is read in the written order forward (index - 1, index - 2) and,
    inside the shared clock, backward (index + 1, index + 2)."""
    fact = members[index]
    if place := ranks.get((fact["path"], fact["row"])):
        # Its segment is oriented: the proven predecessor alone, and none for
        # the segment's first posting (a file's first row or one right after
        # a break; review of 7d7da5a, high 1).
        before = placed.get((place[0], place[1] - 1))
        if before is None:
            return []
        prior = placed.get((place[0], place[1] - 2))
        return [(before, prior["balance"] if prior else None)]
    found = []
    if index >= 1:
        found.append((members[index - 1], members[index - 2]["balance"] if index >= 2 else None))
    start, end = _tied(members, index)
    if index + 1 <= end:
        found.append((members[index + 1], members[index + 2]["balance"] if index + 2 <= end else None))
    return found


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


def _partners(first, second, majorities, read=None):
    """Whether two rows can be one reversal pair: opposite read directions,
    one counterparty as the strict pairing reads it, and no refund."""
    read = read or (lambda fact: _read(fact, majorities))
    # The first of account and name that both write decides; a name may be written two ways beside one account.
    party = next((key for key in ("counter", "counter_name") if first.get(key) and second.get(key)), None)
    names = sorted((first[party], second[party]), key=len) if party else ("", "")
    # A bank cuts a long name short: 某某有限公司 and 某某有限 are one.
    same = names[0] == names[1] or party == "counter_name" and len(names[0]) >= 4 and names[1].startswith(names[0])
    return (read(first) != read(second) and same
            and not first["refund"] and not second["refund"])


def _reversal_pairs(facts, majorities, paired, proven=None, ranks=None, ledgers=None, refused=None):
    """F69: the original of each reversal row D6's shared number did not pair:
    the issued number its own text names (原交易流水号), else the row just
    before it in its ledger whose balance it returns (same amount, the
    balance back where it was before that row). Rows sharing a clock are
    read by the chain's proven posting order, else forward and backward in
    the written order, and pair only when one row fits (_readings). A reversal
    the balance chain proves (``proven``) reads in that direction, not by its
    sign (review of 2668a06, high 4: -10.00 冲正 that brings 90 back to 100
    is received)."""
    found = {}
    taken = set(paired)
    proven, ranks = proven or {}, ranks or {}
    by_key = {(fact["path"], fact["row"]): fact for fact in facts}
    placed = {place: by_key[key] for key, place in ranks.items() if key in by_key}

    rising = _rising_debts(facts, proven)

    def read(fact):
        movement = proven.get((fact["path"], fact["row"])) if fact.get("reversal") else None
        return ("in" if (movement > 0) != (_book(fact) in rising) else "out") if movement else _read(fact, majorities)

    def pair(first, second):
        for one, other in ((first, second), (second, first)):
            found[one["path"], one["row"]] = other["row"]
            taken.add((one["path"], one["row"]))
    for members in _scopes(facts):
        for index, fact in enumerate(members):
            key = fact["path"], fact["row"]
            if not fact.get("reversal") or key in taken or not _pairable(fact):
                continue
            named = fact.get("original_number")
            if named:
                candidates = [item for item in members if item is not fact and item["number"] == named
                              and item["amount"] == fact["amount"] and (item["path"], item["row"]) not in taken
                              and _pairable(item) and not _apart_by_day(item, fact)
                              and _partners(fact, item, majorities, read)]
                if len(candidates) == 1:
                    original = candidates[0]
                    if ledgers is None or ledgers.of(fact).backed(fact, original, named):
                        pair(fact, original)
                    elif refused is not None:
                        refused[key], refused[original["path"], original["row"]] = original["row"], fact["row"]
                continue
            if not fact.get("strong_reversal", True) or fact["balance"] is None:
                continue  # The balance alone pairs only a strong reversal word.
            fits = []
            for before, prior in _readings(members, index, ranks, placed):
                if before.get("before_balance") is not None:
                    prior = before["before_balance"]
                if ((before["path"], before["row"]) in taken or before.get("reversal")
                        or before["amount"] != fact["amount"] or None in (prior, before["balance"])
                        or not _pairable(before) or not _partners(fact, before, majorities, read)):
                    continue
                if (Decimal(fact["balance"]) == Decimal(prior)
                        and (Decimal(before["balance"]) - Decimal(prior)).copy_abs() == Decimal(fact["amount"])
                        and before not in fits):
                    fits.append(before)
            if len(fits) == 1:
                pair(fact, fits[0])
    return found


def _roles(facts, paired):
    """The reversal role of each paired row: a reversal-worded or marked row
    is the reversal and its partner the reversed original; of two alike, the
    later one reverses the earlier."""
    by_key = {(fact["path"], fact["row"]): fact for fact in facts}
    marks = {}
    for key, partner in paired.items():
        fact, other = by_key[key], by_key[key[0], partner]
        later = (bool(fact.get("reversal")), _order(fact)) > (bool(other.get("reversal")), _order(other))
        marks[key] = {"role": "reversal" if later else "reversed"}
    return marks


def _unmatched_marks(facts, paired, outcomes, included):
    """F69: a reversal row left without its original is marked so, and each
    row just beside it in its ledger or under its own number, with an equal amount and no direction, is marked as
    possibly reversed by it. included: the reversal rows to mark."""
    marks = {}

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
    below, unread = _debt_balances(facts)
    for region, members in regions.items():
        if region in unlocated or not any(fact.get("code") is not None for fact in members):
            continue
        for fact in members:
            if fact.get("code") is not None:
                direction, _ = _chain_in_book(fact, proven, below, unread)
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


def _heading_says(ledger):
    """What its headings call a ledger's balance: some of "held", "owed" and "unclear"."""
    return ({fact.get("balance_kind") for fact in ledger} - {None}
            | {"owed" for fact in ledger if fact.get("card_ledger")})


def _postings_show(ledger, moved):
    """What a ledger's postings alone show its balance to be: "held", "owed" or None (see _balance_meaning)."""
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
    # A deposit may pay out and collect loans to others. Beside words of debt the bank's own class must also
    # show cash drawn that lowers the balance, which no debt does.
    drawn = sum(bool(fact.get("cash")) and moved.get(fact["row"]) == {"out"} for fact in ledger)
    if (not shown and not spent["in"] and _deposit_interest(ledger, moved)
            and (not any(fact.get("names_debt") for fact in ledger) or drawn >= 2)):
        shown = "held"
    return shown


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
    said = _heading_says(ledger)
    unclear = "unclear" in said
    said -= {"unclear"}
    if len(said) > 1:
        return "conflict", True
    heading = said.pop() if len(said) == 1 else None
    shown = _postings_show(ledger, moved)
    if heading == "owed" and shown == "held":
        shown = None
    if heading and shown and heading != shown or unclear and shown == "held":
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
    """[(ledger, movements, verdict, rows against, rows in dispute)] of each own ledger with written flags.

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

    What the case's account material calls the account comes before what its
    postings show (account_kinds). Money owed: the flags stand. Money held:
    proved, whatever the postings leave open. Where the material disagrees
    with the postings or a heading, or with another material, no balance
    turns a flag ("kept", or "stand" where most flags agree); three rows or
    more against their flags are then in dispute: they count by their flags
    and carry a question. ``ask`` records which ledgers a material could read
    otherwise, for one that arrives later.
    """
    kinds = account_kinds.active()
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
        stated = _account_kind(ledger)
        solvent = all(Decimal(fact["balance"]) >= 0 for fact in ledger if fact.get("balance") is not None)
        both = all(sum(fact["row"] in against and fact["flag"] == flag for fact in proved) >= 2 for flag in ("in", "out"))
        # Six rows or more of one flag, all interest received but a few, and every balance but the first closing
        # with the one before, at a deposit's yearly rate: no rule of leaving rows out explains that.
        one_flag = (not same and len(against) >= 6 and len(against) + 1 >= len(spoken)
                    and sum(bool(fact.get("earned")) and moved[fact["row"]] == {"in"} for fact in proved) * 2 > len(against)
                    and _deposit_interest(ledger, moved))
        agreeing = same > len(against)

        def judge(meaning, shown):
            turnable = meaning == "held" and solvent and (both or one_flag) and starting * 5 < len(against)
            if meaning == "owed" and same * 10 <= len(against):
                return "owing" if against or shown else "unshown"
            if not against:
                return "question" if doubtful else "stand"
            if len(against) < 3 or len(proved) * 2 < len(spoken):
                # Rows left out of the export explain one or two, and balances that reach less than half
                # the ledger do not read it: too little to speak against the flags. Not in money its interest
                # proves held, whose own right flags would agree somewhere.
                return "question" if meaning == "held" and not same and len(against) >= 3 else "rows"
            if not same:
                return "reversed" if turnable and not minus else "question"
            if same > len(against) and len(against) <= unclosed:
                # A row left out leaves the next balance closing with nothing, and only by chance the other way:
                # three rows and more against their flags, and more than close with nothing, are no rows left out.
                return "rows"
            if same * 5 >= same + len(against):
                return "question"
            return "mostly" if turnable else "question"
        unstated = judge(*_balance_meaning(ledger, moved))
        postings, said = _postings_show(ledger, moved), _heading_says(ledger)
        denied = postings == "owed" or said == {"owed"}
        as_held = "kept" if denied else judge("held", True)
        for fact in ledger:
            kinds.ask(fact["own"], fact.get("card") or "", fact.get("account_kind"), as_held != unstated)
        disputed = stated == "conflict" or stated == "owed" and postings == "held" or stated == "held" and denied
        if stated is None:
            verdict = unstated
        elif disputed or stated == "owed":
            # The flags stand whatever the balances say. How a minus reads by them needs the balance's own side:
            # the flags show it where most agree, and a debt no posting denies is one.
            verdict = ("stand" if agreeing else "kept" if disputed or same * 10 > len(against)
                       else "owing" if against or postings == "owed" else "unshown")
        else:
            verdict = as_held
        if verdict == "reversed":
            wrong.add(_account(ledger[0]))
            tables.add((ledger[0]["path"], ledger[0].get("columns")))
        books.append((ledger, moved, verdict, against, bool(same), disputed))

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
    return [(ledger, moved, "question" if beside_wrong(ledger, moved, verdict, against, same) else verdict, against,
             against if disputed and len(against) >= 3 else frozenset())
            for ledger, moved, verdict, against, same, disputed in books]


def _account_kind(ledger):
    """The kind the account material states for one ledger: its rows' own, or "conflict" where they differ."""
    stated = {fact.get("account_kind") for fact in ledger} - {None}
    return stated.pop() if len(stated) == 1 else "conflict" if stated else None


def _account(fact):
    return fact["path"], *_ledger(fact)[2:], fact.get("columns")


def _plain_flag(fact):
    """A positive amount beside a written flag no other reading decided."""
    return (fact["status"] == DECIDED and fact["flag"] and not fact["column"] and fact["sign"] == "+"
            and not fact["coded"] and not fact.get("declared") and fact["basis"] == "explicit_direction")


def _turned(direction):
    return {"in": "out", "out": "in"}[direction]


def flag_outcomes(books, proven, paired):
    """{(path, row): outcome} of the rows whose flag or minus the balances of their ledger decide.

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
    for ledger, moved, verdict, against, disputes in books:
        proofs, signs, proved = defaultdict(Counter), Counter(), {}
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
                if fact["row"] in disputes:
                    outcomes[key] = ("direction", fact["direction"], fact["basis"], True, DOUBT_REASON)
                elif verdict == "reversed":
                    outcomes[key] = ("direction", fact["direction"], BOOK_BASIS)
                elif verdict == "question" or verdict == "rows" and fact["row"] in against and fact.get("witness"):
                    outcomes[key] = ("question", BOOK_CONFLICT)
                elif verdict == "mostly" and allowed != {fact["flag"]}:
                    outcomes[key] = (("direction", _turned(fact["flag"]), RUNNING_BASIS)
                                     if allowed == {_turned(fact["flag"])} else ("question", BOOK_CONFLICT))
                elif (verdict in {"stand", "rows"} and (fact.get("reversal") or fact["refund"]) and fact.get("witness")
                      and fact.get("account_kind") in {None, "held"}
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
                if verdict == "owing" and direction:
                    direction = _turned(direction)
                elif verdict in {"unshown", "kept"}:
                    direction = None
                proved[key] = direction
                if direction:
                    proofs[fact["flag"], bool(fact["held"])][direction] += 1
        minus_is_out = signs["out", "-"] >= signs["out", "+"]
        # A minus takes a payment back only where the table writes its payments without one: more of them,
        # and a balance that proves one of those paid.
        taken_back = not minus_is_out and any(
            fact["flag"] == "out" and fact["sign"] == "+" and not fact["held"] and moved.get(fact["row"]) == {_turned("out") if verdict == "owing" else "out"}
            for fact in ledger)
        stated_out = verdict in {"stand", "rows", "owing", "unshown", "kept"}
        balanced = any(fact.get("balance") is not None for fact in ledger)
        paid = {fact["amount"] for fact in ledger if _plain_flag(fact) and fact["flag"] == "out"}
        notation = minus_is_out and not signs["out", "+"] and not signs["in", "-"] and verdict in {"stand", "rows", "owing", "unshown", "kept"}
        for fact in ledger:
            key = fact["path"], fact["row"]
            if key not in proved:
                continue
            plain = proofs[fact["flag"], False]
            peers = plain + proofs[fact["flag"], True] if fact["held"] else plain
            steady = verdict in {"stand", "rows", "owing"} and not fact["held"] and not fact.get("witness")
            if steady and fact["flag"] == "out" and proved[key] != "out" and plain["in"] * 5 < plain.total():
                # The table writes a payment with a minus. A balance that reads one as received may be a
                # row left out; one row written another way does not change that.
                direction = "out", "explicit_direction", proved[key] == "in"
            elif verdict == "question" or steady and proved[key] == "in" and (not taken_back or plain["out"] > plain["in"] or fact["flag"] == "in"):
                direction = None
            elif minus_is_out and not proved[key] and set(peers) == {"in"}:
                direction = None
            elif proved[key]:
                direction = proved[key], WITNESS_BASIS if fact.get("witness") else RUNNING_BASIS
            elif len(peers) == 1 and (set(peers) == {"out"} or fact["held"] or peers["in"] >= 2):
                direction = next(iter(peers)), PEER_BASIS
            elif (not peers and not fact["held"] and fact["status"] == DECIDED
                  and (notation or stated_out and fact["flag"] == "out"
                       and not proofs["out", True]["in"] and not (balanced and fact["amount"] in paid)
                       # Nothing says which way this balance runs, and it did move with this row.
                       and not (verdict == "kept" and not minus_is_out and moved.get(fact["row"])))):
                # No balance reads the minus: it agrees with 出 (2026-12-04), unless a like row was money
                # back, or the ledger writes balances and paid the same amount, which this row may take back.
                direction = "out", "explicit_direction"
            else:
                direction = None
            outcomes[key] = (("direction", *direction) if direction else
                             ("question", CONFLICT if fact["flag"] == "in" and not fact["held"] else "negative_amount"))
    return outcomes


def _card_region(members):
    """F53 (review B1): a liability book is named only by its header or
    pre-table markers; action words never make one."""
    return any(fact.get("card_ledger") for fact in members)


def _by_sign_alone(fact):
    """Whether a card statement's row states its direction by the sign of one amount alone."""
    return not (fact["flag"] or fact["column"] or fact.get("declared")) and fact["sign"] in {"+", "-"} \
        and fact["status"] != "other"


def _said(fact):
    """The direction a row's action word names; a reversal or refund repeats the words of what it takes back."""
    return None if fact.get("reversal") else fact.get("action")


def _spoken_for(pairs):
    """How many more of (direction read, direction said) the words agree with than deny."""
    said = [read == word for read, word in pairs if read and word]
    return said.count(True) - said.count(False)


def _shown_plus(shown):
    """What the balances of a book show a plus to mean, five rows for one against at least, else None."""
    if not shown:
        return None
    most, count = shown.most_common(1)[0]
    return most if (sum(shown.values()) - count) * 5 <= count else None


def _card_notation(facts, paired, chain, below, unread):
    """{book of a card statement: (what a plus means there, "out", "in" or None; a reason to ask or None)}.

    Where balances move with the rows, they show the notation: five rows for one
    against at least. Without any, a card statement writes a purchase plus (F53), but
    not in an account the material calls a deposit. A book that writes no minus
    has no signs to read, only balances (None).

    The words never say a direction. Balances all on one side of zero that show
    the usual notation prove it: words against them only make the rows ask.
    Another reading stays open (a positive balance that a purchase lowers may be
    what the card has left to spend, a negative one that it raises money paid in
    advance): where the words speak against it more often than for it, the whole
    book waits, and is not in the result; where they do not speak for it, it
    asks.
    """
    books = defaultdict(list)
    for fact in facts:
        if fact.get("card_ledger") and _by_sign_alone(fact) and (fact["path"], fact["row"]) not in paired:
            books[_book(fact)].append(fact)
    notation = {}
    for book, members in books.items():
        found = {fact["row"]: _chain_in_book(fact, chain, below, unread)[0] for fact in members}
        plus, reason = None, None
        shown = Counter(direction if fact["sign"] == "+" else _turned(direction)
                        for fact in members if (direction := found[fact["row"]]))
        signed = any(fact["sign"] == "-" for fact in members)
        if signed:
            plus = _shown_plus(shown) if shown else None if book in unread else "out"
        read = [((plus if fact["sign"] == "+" else _turned(plus)) if plus else found[fact["row"]], _said(fact))
                for fact in members]
        # A plus that is all a book writes and lowers its balances is a repayment, or what is left to spend.
        usual, spoken = shown and (plus or shown.most_common(1)[0][0]) == "out" and bool(plus or not signed), _spoken_for(read)
        if spoken < 0:
            if not usual or len({fact["balance"].startswith("-") for fact in members if _nonzero(fact)}) > 1:
                continue
            reason = NOTATION_DOUBT_REASON
        elif not spoken and not usual:
            reason = NOTATION_DOUBT_REASON
        notation[book] = plus, reason
    return notation


def _undirected(fact):
    return ("question", "negative_amount" if fact["sign"] == "-" else "missing_direction")


def _card_outcome(fact, chain, notation):
    direction, basis = chain
    plus, reason = notation or (None, None)
    if plus:
        written = plus if fact["sign"] == "+" else _turned(plus)
        basis = CARD_BASIS if plus == "out" else SIGN_BASIS
        return ("direction", written, basis, bool(direction and direction != written), *([reason] if reason else []))
    if notation and direction:
        return ("direction", direction, basis, *([False, reason] if reason else []))
    return _undirected(fact)


def _doubted_signs(facts, paired, proven, below, unread):
    """{(path, row): outcome} of the signed rows only the account material calls a debt's, where a doubt is left.

    They read as a deposit's, plus is received, unless a debt written below zero
    shows its own notation; rows and balances at odds make the book wait. Three
    rows or more whose positive balances run the same way as their signs count,
    and ask: a debt would run so with the signs turned. So do rows with neither
    a balance nor a word to go by, or only balances that turn their signs. Where the words deny the reading more often
    than not, the book waits.
    """
    books = defaultdict(list)
    for fact in facts:
        if (fact.get("account_kind") in {"owed", "conflict"} and not fact.get("card_ledger")
                and _by_sign_alone(fact) and (fact["path"], fact["row"]) not in paired):
            books[_book(fact)].append(fact)
    doubted = {}
    for book, rows in books.items():
        found = {fact["row"]: _chain_in_book(fact, proven, below, unread)[0] for fact in rows}
        signed = any(fact["sign"] == "-" for fact in rows)
        plus, reason = "in", None
        if signed and any(found.values()):
            plus = _shown_plus(Counter(direction if fact["sign"] == "+" else _turned(direction)
                                       for fact in rows if (direction := found[fact["row"]])))
        read = {fact["row"]: (plus and (plus if fact["sign"] == "+" else _turned(plus))) if signed else
                found[fact["row"]] or _read(fact, {}) for fact in rows}
        spoken = _spoken_for((read[fact["row"]], _said(fact)) for fact in rows)
        if spoken < 0 or not plus:
            doubted.update(((fact["path"], fact["row"]), _undirected(fact)) for fact in rows)
            continue
        movements = [(proven.get((fact["path"], fact["row"])), fact["sign"]) for fact in rows]
        if book in unread and sum(bool(moved) and (moved > 0) == (sign == "+") for moved, sign in movements) >= 3:
            reason = SIGN_DOUBT_REASON
        elif not spoken and (plus == "out" or not any(moved for moved, _ in movements)):
            reason = NOTATION_DOUBT_REASON
        if signed and (reason or plus == "out"):
            for fact in rows:
                direction = found[fact["row"]]
                doubted[fact["path"], fact["row"]] = (
                    "direction", read[fact["row"]], CARD_BASIS if plus == "out" else SIGN_BASIS,
                    bool(direction and direction != read[fact["row"]]), *([reason] if reason else []))
    return doubted


def decide(facts, unlocated):
    """Pass-two decisions from pass one's facts, or None when nothing changes.

    A fact: path, header, row, status, direction, basis, candidates, flag,
    held, sign, amount, own, card, currency, number, time, utc, midnight,
    balance, before, witness, sign_read, positive_candidate, contradiction,
    refund, column, reason, coded, strict, declared, account_kind (what the
    case's account material calls the own account). unlocated: (path,
    header) regions holding a data row pass one could not place by own
    account, currency and time. strict: a row of a registered 32-column
    archive member whose strict reversal pairing reads its held rows first;
    their decisions are returned apart ("fallback") for the rows that
    pairing leaves unpaired. flagged_negative, wording, kind_wording,
    balance_kind, table: what flagged_books reads a written flag by.
    """
    final, status_final, fallback = {}, {}, {}
    _by_subaccount(facts)
    # A ledger whose flags all stand against its balances is turned first, so
    # that every step below (reversal pairs too) reads its rows as they moved.
    books, as_written = flagged_books(facts), facts
    kinds = account_kinds.active()
    for own, card, kind in {(fact["own"], fact.get("card") or "", fact.get("account_kind")) for fact in facts}:
        kinds.ask(own, card, kind, False)
    turned = {(fact["path"], fact["row"]) for ledger, _, verdict, *_ in books if verdict == "reversed"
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
    owing = {(fact["path"], fact["row"]) for ledger, _, verdict, *_ in books if verdict == "owing" for fact in ledger}
    ledgers, refused = _Ledgers(facts, majorities, owing), {}
    paired = _pairs(unwatched, majorities, ledgers, refused) if PAIRS else {}
    if PAIRS:
        # The direction the chain proves for a reversal, before the balance
        # pairs it (high 4): read with the D6 pairs and reversal class broken.
        ranks = {}
        early = _chain_movements(facts, unlocated, chain_breaks(facts, paired), ranks)
        paired.update(_reversal_pairs(unwatched, majorities, paired, early, ranks, ledgers, refused))
    # The partner each watched row would have by D6: a pair the strict
    # pairing then refuses is counted by its proven directions and marked.
    candidates = {}
    if PAIRS:
        candidates.update(_pairs([fact for fact in facts if fact.get("strict")], majorities, ledgers, candidates))
    candidates = {(fact["path"], fact["row"]): candidates[fact["path"], fact["row"]] for fact in facts
                  if watched(fact) and (fact["path"], fact["row"]) in candidates}
    # The shared balance chain (F16), broken at the reversal class (F69).
    proven = _chain_movements(facts, unlocated, chain_breaks(facts, paired))
    codes = _code_meanings(facts, unlocated, proven)
    regions = defaultdict(list)
    for fact in facts:
        regions[fact["path"], fact["header"]].append(fact)
    below, unread = _debt_balances(facts)
    doubted = _doubted_signs(facts, paired, proven, below, unread)
    notation = _card_notation(facts, paired, proven, below, unread)
    flagged = flag_outcomes(books, proven, paired)
    for region, members in regions.items():
        card = _card_region(members)
        for fact in members:
            # A registered archive's strict pairing contract requires an
            # explicit success code; the chain does not admit its rows.
            if fact.get("status_unknown") and not fact.get("strict"):
                # D1/F49: a balance chain that proves the balance moved by the
                # amount counts the row; an unproved hold is a limit change.
                moved, _ = chain_direction(fact, proven)
                if moved:
                    status_final[fact["path"], fact["row"]] = "counted"
                elif fact.get("hold"):
                    status_final[fact["path"], fact["row"]] = "void"
        chain = {fact["row"]: _chain_in_book(fact, proven, below, unread) for fact in members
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
                elif key in flagged:
                    target(fact)[key] = flagged[key]
                elif not _by_sign_alone(fact):
                    continue  # A flag, a 收入/支出 column or a closed declaration states the direction (M7).
                else:
                    target(fact)[key] = _card_outcome(fact, chain[fact["row"]], notation.get(_book(fact)))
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
            if key in doubted:
                outcomes[key] = doubted[key]
            elif status == DECIDED and fact["basis"] == WITNESS_BASIS and _book(fact) in unread:
                outcomes[key] = ("question", "missing_direction")  # Only the balances said so.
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
                    and fact["basis"] == outcome[2] and not any(outcome[3:])):
                continue
            if outcome[0] == "question" and fact["status"] != DECIDED and fact["reason"] == outcome[1]:
                continue
            result[key] = outcome
        return result

    outcomes = {**final, **fallback}
    marks = ({**_unmatched_marks(facts, paired, outcomes, lambda fact: not watched(fact)), **_roles(facts, paired)}
             if PAIRS else {})
    # A pair only its wording speaks for: both rows count, dotted for 2+1.
    for key, partner in refused.items():
        if PAIRS and key not in paired and (key[0], partner) not in paired:
            marks[key] = {"role": "reversal" if by_key[key].get("reversal") else "possibly_reversed",
                          "suspect": (partner, UNPROVEN_REASON)}
    # Marks for the strict pairing's own rows, if it leaves them unpaired.
    held_marks = _unmatched_marks(facts, paired, outcomes, watched) if PAIRS else {}
    # The original each strict-read reversal would have by the steps after
    # the shared number, if the strict pairing finds none (review F69, 乙).
    by_fact = {(fact["path"], fact["row"]): fact for fact in facts}
    rescue = ({key: partner for key, partner in _reversal_pairs(facts, majorities, paired, early, ranks, ledgers).items()
               if watched(by_fact[key]) or watched(by_fact[key[0], partner])} if PAIRS else {})
    overrides, fallback = changed(final), changed(fallback)
    if (not overrides and not status_final and not fallback and not candidates and not marks and not held_marks
            and not rescue):
        return None
    return {"direction": overrides, "status": status_final, "fallback": fallback, "candidates": candidates,
            "marks": marks, "held_marks": held_marks, "rescue": rescue}
