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
6. A contradiction records a breakpoint. Only an independently established
   inverted flag segment can replace the direction of a flag-only row.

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

POLICY = "amount-sign-direction-v1"
# Session-level reading version, as the currency and duplicate readings are
# versioned on the prepared session; parser versions are unchanged.
SESSION_KEY = "_amount_sign_interpretation"
# 2 (F69): one reversal recognition and pairing for every module, with the
# reversal marks written on the records. 3 (T3, F16): the balance chain step
# reads the shared balance chain (balance_chain.analyse) in place of the
# unique-preceding-record difference, broken at the reversal class. 4 (advisor
# ruling 2026-12-17, case 19): a flag column whose every closing balance-chain
# step in one own account and currency runs against it states the other side
# there. 5: keep barriers in their stream and never read across a gap.
# 6: use posted money and comparable clocks.
# 7: validate posting units and currency before inferring any directions.
# 8: separate book and transaction units and respect uncertain card and clock order.
# 9: check competing spellings, unplaced postings and competing closing balances.
# 10: resolve original, posted and closing amounts and their denominations by physical column.
# 11: check all holder declarations, closing balances and posted denominations.
# 12: keep raw holder vetoes independent of selection and bind all posting declarations.
# 13: distinguish scoped posting scales, adjacent denominations and closing balance rivals.
# 14: retain the final caption clause and read unit assignments on the same physical column.
# 15: isolate statement titles and independent currency clauses before reading their subjects.
# 16: locate a full posting subject after a title and retain unresolved values in its list.
# 17: retain caption ownership and nested qualifiers before selecting currency evidence.
# 18: preserve the account owner across possessive and spacing boundaries.
VERSION = 18
# The reading's name and version as a committed source records it
# (importer.SOURCE_READINGS keeps every version a source may carry).
READING = "amount-sign-reading-v18"
# The name a committed source and a session's readings dictionary give it.
RECEIPT_KEY = "amount_sign"
# The readings that run the strict cancellation pairing on every complete
# 32-column table, a standalone one included (v2 on, F65/F69).
STRICT_READINGS = frozenset(("amount-sign-reading-v2", "amount-sign-reading-v3",
                             "amount-sign-reading-v4", "amount-sign-reading-v5", "amount-sign-reading-v6",
                             "amount-sign-reading-v7", "amount-sign-reading-v8", "amount-sign-reading-v9",
                             "amount-sign-reading-v10", "amount-sign-reading-v11", "amount-sign-reading-v12",
                             "amount-sign-reading-v13", "amount-sign-reading-v14", "amount-sign-reading-v15",
                             "amount-sign-reading-v16", "amount-sign-reading-v17", READING))


def uses_posting_facts(reading):
    """v6 introduced the posted book, UTC clocks and independent direction witnesses."""
    return reading is True or reading in (6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17)


def session_read(request):
    """Select the actual session reading. Only new uploads use today's rules by default."""
    from . import amount_sign_history
    from .services.cases import ServiceError
    from .services.imports import _session_reading

    try:
        return amount_sign_history.saved(_session_reading(request or {}, RECEIPT_KEY), VERSION)
    except ValueError:
        raise ServiceError(409, REPREVIEW, "旧版收付读法无法复现，请重新预览原件") from None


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
# v4: a segment whose flags the balance chain contradicts at every closing step.
FLAG_INVERTED = "flag_contrary_to_balance_chain"
FLAG_INVERTED_REASON = "标志与余额链整段相反"
# Transient fact from the table reader after checking all applicable own
# closing balances in posting units. "conflict" or "ambiguous" vetoes the
# book even if this row lost its selected balance. Omit for a unique value,
# equivalent duplicates or unrelated (e.g. counterparty/available) balances.
FLAG_BALANCE_VETO = "flag_balance_veto"
# The least evidence for reading a segment's flags the other way round.
INVERTED_MIN_STEPS = 20
INVERTED_MIN_AMOUNTS = 5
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
# Detail keys the reading gate compares (what a preview shows as dots,
# pairs and questions); explanatory text is not compared.
DETAILS_FIELDS = frozenset(("source_signed_amount", QUESTION, BREAKPOINT, PAIR_ROW_FIELD,
                            "source_transaction_amount", "source_transaction_currency", BOOK_KIND_FIELD,
                            SUSPECT_FIELD, SUSPECT_REASON_FIELD, ROLE_FIELD, ROLE_NOTE_FIELD))
COMPARED_DETAILS = frozenset((ROLE_FIELD, PAIR_ROW_FIELD, SUSPECT_FIELD, QUESTION, BOOK_KIND_FIELD,
                              "source_transaction_amount", "source_transaction_currency"))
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


def repayment_only(text):
    """还款 alone: a card repayment, or a debit account's payment to its card."""
    return set(_ACTION_IN.findall(text or "")) == {"还款"} and not _ACTION_OUT.search(text or "")


def card_ledger(cells):
    """Whether header or preamble cells mark a credit card or other liability ledger."""
    texts = [text for text in cells if isinstance(text, str) and text]
    if any(marker in text for text in texts for marker in CARD_MARKERS):
        return True
    return (any(name in text for text in texts for name in CARD_LAST4)
            and any(name in text for text in texts for name in CARD_POSTING_DATE))


# F6: flag writings whose meaning is unique.
FLAG_IN = frozenset(("存", "汇入", "来账", "+"))
FLAG_OUT = frozenset(("取", "汇出", "往账", "-"))
CODE_BASIS = "source_code_balance_chain"
CODE_CONVENTION = "收付代码按整份文件的余额链统一认定"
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
        return _status(UNDECIDED, flag=flag, held=held)
    if negative:
        if flag == "in":
            return _status(CONFLICT_STATUS, flag=flag, contradiction=True)
        if flag is None and blocked(text, True):
            return _status(UNDECIDED, blocked=True)
        return _status(DECIDED, direction="out", flag=flag, sign_read=True,
                       basis="explicit_direction" if flag else SIGN_BASIS)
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
    if override[1] == FLAG_INVERTED:
        # Either side may be right: the user decides it at the row (the decision channel).
        return {**sign, "status": CONFLICT_STATUS, "direction": None, "candidates": {"in", "out"},
                "forced": override[1]}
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


def _unassigned_cards(keys):
    """Keys that may belong to any card of the same account and currency."""
    from . import counterparty, table_import

    keys = {key for key in keys if key is not None}
    card_scopes = {key[:2] for key in keys if key[2]}
    return {key for key in keys if key[:2] in card_scopes
            and (not key[2] or not table_import._literal_identity(key[2]) or counterparty.is_placeholder(key[2]))}


def _book_keys(key_names, *, reading=True):
    """Locate postings in one region. F15's letter/digit key finds possible
    competitors, but only compatible spellings can prove a common balance.

    The reader falls back to the card as 'own' when the account is blank.
    Where that card also occurs with an account, such a row is a gap on
    every possible account, never a new independent book or a binding.
    """
    from . import account_keys, counterparty, table_import

    def number(value):
        if not value or not table_import._literal_identity(value) or counterparty.is_placeholder(value):
            return ""
        return account_keys.spelling_key(value) or value

    books, gaps = {}, {}
    with_cards, with_accounts = set(), set()
    for key in key_names:
        own, currency, card = key
        account, token = number(own), number(card)
        book = account, currency, token
        books[key] = book
        if account and card:
            with_cards.add(book[:2])
        if token and account and account != token:
            with_accounts.add(book[1:])

    spellings = defaultdict(list)
    for key, book in books.items():
        account, currency, card = book
        if not account and not card:
            gaps[key] = None
        elif not card and book[:2] in with_cards:
            gaps[key] = book[:2]
        elif not account or (account == card and book[1:] in with_accounts):
            gaps[key] = (None, currency, card)
        else:
            spellings[book].append(key)

    # Different splits or incompatible names are only possible matches.
    # An omitted own_name means the reader did not supply that check.
    # An explicit "" means the original states no name, as in F15.
    uncertain = set()
    for book, variants in spellings.items():
        # A shared name cannot override another declaration, even when the
        # number has only one spelling. Do not change case-wide identity.
        if (reading is True or reading >= 11) and len({
                name for key in variants for name in key_names[key] if name}) > 1:
            uncertain.add(book)
            continue
        if len(variants) == 1:
            continue
        if any(None in key_names[key] for key in variants):
            uncertain.add(book)
            continue
        for index in (0, 2):
            if not book[index]:
                continue
            names = defaultdict(set)
            for key in variants:
                names[key[index]].update(key_names[key] - {""})
            if len(names) > 1 and len(account_keys._clusters(names)) > 1:
                uncertain.add(book)
                break
    return books, gaps, uncertain


def _gap_scopes(book):
    """A missing card on this account, or a missing account on this card."""
    return (book[:2], (None, *book[1:])) if book[2] else (book[:2],)


def _physical_books(rows, fact_for, reading):
    from . import balance_chain

    # The precision pass supplies a digest of the written account. Resolve
    # that digest only from a matching transient fact in this same region.
    names = defaultdict(set)
    originals = {}
    for key, item, _ in rows:
        if key is None:
            continue
        fact = fact_for(item) if fact_for else None
        if fact and key[0] not in originals and (own := fact.get("own")):
            if own == key[0] or balance_chain.account_key(own) == key[0]:
                originals[key[0]] = own
        names[key].update(fact.get("holder_names", (fact.get("own_name"),)) if fact else (None,))
    # No transient fact (e.g. a paired reversal) and no matching account
    # elsewhere: the digest cannot disprove another spelling of the account.
    raw = {key: (originals.get(key[0], "") if fact_for else key[0], key[1], key[2] or "") for key in names}
    books, missing, uncertain = _book_keys({raw[key]: values for key, values in names.items()}, reading=reading)
    gaps, last = Counter(), {}
    for key, item, entry in rows:
        if key is None:
            yield None, item, entry
            continue
        literal = raw[key]
        if literal in missing:
            scope = missing[literal]
            if scope is None:
                yield None, item, entry
            else:
                gaps[scope] += 1
            continue
        book = books[literal]
        if book in uncertain and (reading is True or reading >= 11 or last.get(book) != literal):
            gaps[book] += 1
            last[book] = literal
        if missing or uncertain:
            book = (*book, gaps[book], *(gaps[scope] for scope in _gap_scopes(book)))
        yield book, item, entry


def posting_streams(rows, *, fact_for=None, reading=True):
    """Physical streams for one region, keyed by (own, currency, card) or None.

    An account without card evidence is still a ledger. An unassigned card
    cuts each possible ledger in place and cannot form a ledger of its own.
    """
    from . import balance_chain

    if not isinstance(rows, (list, tuple)):
        rows = list(rows)

    def historical():
        missing = _unassigned_cards(key for key, _, _ in rows)
        if not missing:
            yield from rows
            return
        gaps = Counter()
        for key, item, entry in rows:
            if key in missing:
                gaps[key[:2]] += 1
                continue
            # Preserve a global break (unknown account or currency).
            yield (*key, gaps[key[:2]]) if key else None, item, entry

    physical = reading is True or reading in (9, 10, 11, 12, 13, 14, 15, 16, 17)
    streams = balance_chain.streams(_physical_books(rows, fact_for, reading) if physical else historical())
    if fact_for is not None:
        for stream in streams.values():
            _break_overlaps(stream, fact_for)
    return streams


def _break_overlaps(stream, fact_for):
    """Cut ambiguous posting intervals without changing physical order.

    D4 permits an exact, one-way physical closure at an identical native
    ledger timestamp. That is not a clock witness for converted money or
    a sub-cent repair, or for timestamps of different source precision.
    """
    from . import balance_chain

    if len(stream) < 2:
        return
    times = []
    for index, (item, _) in enumerate(stream):
        fact = fact_for(item) if item is not None else None
        if not fact or not fact.get("time"):
            continue
        start, end = _interval(fact, True)
        strict = bool(fact.get("transaction_money") or fact.get("reason") == "amount_precision")
        times.append((bool(fact.get("utc")), start, end, index, strict))
    times.sort()
    i = 0
    while i < len(times):
        utc, start, end, _, strict = times[i]
        j = i + 1
        while j < len(times) and times[j][0] == utc and times[j][1] <= end:
            _, next_start, next_end, _, other_strict = times[j]
            strict = strict or other_strict or start != next_start or end != next_end
            end = max(end, next_end)
            j += 1
        if strict and j > i + 1:
            for _, _, _, index, _ in times[i:j]:
                stream[index] = (None, balance_chain.Entry(None))
        i = j


def _chain_movements(facts, unlocated, breaks, ranks=None, *, reading):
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
            key = (fact["own"], fact["currency"], fact["card"]) if fact["own"] and fact["currency"] else None
            amount = Decimal(fact["amount"]) if fact.get("amount") is not None else None
            anchored = (fact["status"] == DECIDED and fact.get("direction") in {"in", "out"}
                        and not fact.get("reversal") and not fact.get("held"))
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
        streams = (posting_streams(rows, fact_for=lambda fact: fact, reading=reading)
                   if reading is True or reading in (8, 9, 10, 11, 12, 13, 14, 15, 16, 17) else balance_chain.streams(rows))
        for number, stream in enumerate(streams.values()):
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


def _interval(fact, precise):
    """Inclusive range on the already normalized posting clock (same_ledger_repeat.latest)."""
    stamp = _clock(fact)
    if precise and fact.get("midnight"):
        return stamp, stamp.replace(hour=23, minute=59, second=59, microsecond=999_999)
    if fact.get("minute_only"):
        return stamp, stamp.replace(second=59, microsecond=999_999)
    if precise and not stamp.microsecond:
        return stamp, stamp.replace(microsecond=999_999)
    return stamp, stamp


def _flag_opening(fact):
    """Opening balance that would make this flag true, for refutation only."""
    amount = abs(Decimal(fact["amount"]))
    return Decimal(fact["balance"]) + (amount if fact["flag"] == "out" else -amount)


def _ordered_steps(facts, gaps, precise, rivals):
    """Yield each row, whether it overlaps another row, and any intervening card gap."""
    ordered = sorted(facts, key=_clock)
    times = [_interval(fact, precise) for fact in ordered]
    latest = None
    for index, (fact, (start, end)) in enumerate(zip(ordered, times)):
        tied = ((latest is not None and start <= latest)
                or (index + 1 < len(times) and times[index + 1][0] <= end))
        # A coarse clock can cover more than its immediate neighbour.
        latest = end if latest is None else max(latest, end)
        blocked = False
        if index and gaps:
            # A missing card may precede, lie between or overlap either
            # endpoint. Count starts through the end, minus ends before the
            # previous start, without copying every gap to every possible card.
            blocked = any(bisect_right(starts, end) > bisect_left(ends, times[index - 1][0])
                          for starts, ends in gaps)
        # A possible posting may agree with a flag on either side of a
        # gap. Test only its immediate neighbourhood; never count the link.
        agrees = False
        if rivals and not tied and fact.get("balance") is not None and fact.get("amount") and fact.get("flag"):
            for openings, closings in rivals:
                before = closings.get(_flag_opening(fact), ())
                after = openings.get(Decimal(fact["balance"]), ())
                left, right = bisect_left(before, start), bisect_right(after, end)
                if ((left and (not index or before[left - 1] > times[index - 1][1]))
                        or (right < len(after) and (index + 1 == len(times) or after[right] < times[index + 1][0]))):
                    agrees = True
                    break
        yield fact, tied, blocked, agrees


def _posting_books(members, reading):
    """Group one physical region by the same F15 identities for both checks."""
    names = defaultdict(set)
    for fact in members:
        names[fact["own"], fact["currency"], fact.get("card") or ""].update(
            fact.get("holder_names", (fact.get("own_name"),)))
    books, unassigned, uncertain = _book_keys(names, reading=reading)
    located, missing = defaultdict(list), defaultdict(list)
    for fact in members:
        key = fact["own"], fact["currency"], fact.get("card") or ""
        if key in unassigned:
            missing[unassigned[key]].append(fact)
        else:
            located[books[key]].append(fact)
    return located, missing, uncertain


def _gap_times(times):
    return sorted(start for start, _ in times), sorted(end for _, end in times)


def _flag_only(fact):
    return (fact["status"] == DECIDED and fact["flag"] and fact["direction"] == fact["flag"]
            and not fact["column"] and fact.get("code") is None and not fact.get("coded")
            and not fact.get("sign_read") and not fact.get("declared") and not fact.get("signed_heading")
            and fact.get("reason") in (None, "unknown_status")
            and fact.get("chain_balance") and fact.get("amount") is not None)


def balance_disputes(facts, unlocated, precision_candidates, *, reading=True):
    """Veto only disagreeing cells of a still possible closing balance.

    A different opening level is a competing reading even if all subsequent
    differences agree. Eliminate a physical column only on an impossible
    step of this very book. Missing cells, a tied clock or a possible card
    posting cannot prove a contradiction. No rival supplies a movement.
    """
    regions = defaultdict(list)
    for fact in facts:
        if "balance_rivals" in fact:
            regions[fact["path"], fact["header"]].append(fact)
    disputed = {}

    def compare(rows, excluded):
        for row in rows:
            # A conflict between two mapped aliases may already have
            # cleared the chosen value. It can still veto the whole book.
            values = {value for column, value in row["balance_rivals"].items() if column not in excluded}
            if row.get("balance") is not None:
                values.add(Decimal(row["balance"]))
            if len(values) > 1:
                disputed[row["path"], row["row"]] = "ambiguous" if None in values else "conflict"

    for region, members in regions.items():
        if region in unlocated or any(not row.get("time") for row in members):
            compare(members, ())
            continue
        books, missing, uncertain = _posting_books(members, reading)
        gaps = {}
        for scope, rows in missing.items():
            compare(rows, ())
            gaps[scope] = _gap_times([_interval(row, True) for row in rows])
        for book, rows in books.items():
            scopes = _gap_scopes(book)
            clocks = {bool(row.get("utc")) for row in rows}
            if (book in uncertain or None in missing or len(clocks) > 1
                    or any(bool(row.get("utc")) not in clocks for scope in scopes for row in missing.get(scope, ()))):
                compare(rows, ())
                continue
            obstacles = [gaps[scope] for scope in scopes if scope in gaps]
            excluded, agrees, previous = set(), {}, None
            for row, tied, blocked, _ in _ordered_steps(rows, obstacles, True, ()):
                if tied or row.get("held") or row.get("reversal") or row.get("status_unknown"):
                    previous = None
                    continue
                if blocked:
                    previous = None
                values = row["balance_rivals"]
                candidate = precision_candidates.get((row["path"], row["row"]))
                amounts = ({abs(m) for m in candidate["movements"]} if candidate else
                           {abs(Decimal(row["amount"]))} if row.get("amount") is not None else set())
                if not amounts:
                    previous = None
                    continue
                opening = (Decimal(row["before_balance"]) if row.get("witness")
                           and row.get("before_balance") is not None else None)
                for column, value in values.items():
                    prior = opening
                    if prior is None and previous is not None:
                        prior = previous["balance_rivals"].get(column)
                    if prior is None or value is None:
                        continue
                    delta = value - prior
                    if abs(delta) not in amounts:
                        excluded.add(column)
                    elif (delta and previous is not None and _flag_only(row) and _flag_only(previous)
                          and (delta > 0) == (row["flag"] == "in")):
                        # Equal wherever both are written is insufficient:
                        # the rival can refute the flag inversion at a blank
                        # endpoint, but cannot fill that endpoint itself.
                        gap = row if row.get("balance") is None else previous
                        if gap.get("balance") is None:
                            agrees[column] = gap["path"], gap["row"]
                previous = row
            compare(rows, excluded)
            for column, key in agrees.items():
                if column not in excluded:
                    disputed[key] = "conflict"
    return disputed


def flag_inverted_segments(members, breaks=(), version=VERSION):
    """Directions established against a flag-only column, by original row.

    Keep *every* row in time order within its own book. A held row, an
    unreadable balance or a tie cannot be an endpoint of a closing step.
    Dropping it first could fabricate either an agreeing or an opposing
    step. A pending status or reversal never votes, but it too may need
    its own independently proven direction once the flags are disproved.
    """
    def held(fact):
        return (fact.get("held") or fact.get("reversal") or fact.get("status_unknown")
                or (fact["path"], fact["row"]) in breaks)

    def refutes(fact):
        return fact.get("witness") == fact["flag"] or fact.get("balance_amount_conflict")

    current = version is True or version >= 9
    precise = current or version == 8
    if any(not fact.get("own") or not fact.get("currency") or not fact.get("time") for fact in members):
        return {}  # Cannot place this row relative to the others.
    if current:
        segments, missing, uncertain = _posting_books(members, version)
        if None in missing:
            return {}
    else:
        segments, missing, uncertain = defaultdict(list), defaultdict(list), set()
        for fact in members:
            segments[fact["own"], fact["currency"], fact.get("card")].append(fact)
        if precise:
            for key in _unassigned_cards(segments):
                missing[key[:2]].extend(segments.pop(key))
    gaps, gap_clocks, vetoed, rivals = {}, {}, set(), {}
    for scope, rows in missing.items():
        # An unassigned posting cannot vote for any card, but its independent
        # before/after balances can still contradict the proposed inversion.
        if any(row.get("midnight") or (current and row.get(FLAG_BALANCE_VETO))
               or (_flag_only(row) and not held(row) and refutes(row)) for row in rows):
            vetoed.add(scope)
            continue
        gap_clocks[scope] = {bool(row.get("utc")) for row in rows}
        times = [_interval(row, precise) for row in rows]
        gaps[scope] = _gap_times(times)
        if current:
            openings, closings = defaultdict(list), defaultdict(list)
            for row, (start, end) in zip(rows, times):
                if _flag_only(row) and not held(row) and row.get("balance") is not None:
                    openings[_flag_opening(row)].append(start)
                    closings[Decimal(row["balance"])].append(end)
            for stamps in (*openings.values(), *closings.values()):
                stamps.sort()
            rivals[scope] = openings, closings
    result = {}
    for book, facts in segments.items():
        scopes = _gap_scopes(book) if current else (book[:2],)
        if (len(facts) <= INVERTED_MIN_STEPS or book in uncertain or any(scope in vetoed for scope in scopes)
                or any(fact.get("midnight") or (current and fact.get(FLAG_BALANCE_VETO)) for fact in facts)
                or len({bool(fact.get("utc")) for fact in facts}.union(
                    *(gap_clocks.get(scope, ()) for scope in scopes))) != 1):
            continue
        obstacles = [gaps[scope] for scope in scopes if scope in gaps]
        possible = [rivals[scope] for scope in scopes if scope in rivals]
        targets = {}
        moved = {}
        previous = None
        for fact, tied, blocked, agrees in _ordered_steps(facts, obstacles, precise, possible):
            if not _flag_only(fact):
                previous = None
                continue
            key = fact["path"], fact["row"]
            barrier = held(fact)
            # A same-entry check is independent of the preceding row. Even
            # the first row, a tie or a row following a gap can refute us.
            witness = fact.get("witness")
            if not barrier and (refutes(fact) or agrees):
                break
            targets[key] = witness
            if fact.get("balance") is None or tied or fact.get("balance_amount_conflict"):
                previous = None
                continue
            balance = Decimal(fact["balance"])
            if previous is not None and not blocked:
                change = balance - previous
                amount = abs(Decimal(fact["amount"]))
                if amount and abs(change) == amount:
                    direction = "in" if change > 0 else "out"
                    if barrier:
                        # Only a candidate for this row, subject to its own
                        # status and reversal checks in decide().
                        targets[key] = witness or direction
                    elif direction == fact["flag"] or (witness and witness != direction):
                        break  # A single contrary witness defeats the whole inference.
                    else:
                        moved[key] = (direction, amount)
            previous = None if barrier else balance
        else:
            if (len(moved) >= INVERTED_MIN_STEPS
                    and {side for side, _ in moved.values()} == {"in", "out"}
                    and len({amount for _, amount in moved.values()}) >= INVERTED_MIN_AMOUNTS):
                result.update(targets)
                result.update((key, side) for key, (side, _) in moved.items())
    return result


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


def _reversal_scope(fact):
    # Earlier readings paired by account alone. The posting identity can
    # also distinguish two cards of the same account.
    return fact["path"], fact["header"], fact.get("posting_account", fact["own"]), fact["currency"]


def _pairs(facts, majorities):
    """D6: rows of one own ledger, counterparty and currency, one issued number
    (never a placeholder such as 0000) and absolute amount, read in opposite directions (M5: by the directions read, so a
    收入/支出 pair pairs alike whether its expense is written -100 or 100)."""
    groups = defaultdict(list)
    for fact in facts:
        if not placeholder_number(fact["number"]) and _pairable(fact):
            groups[_reversal_scope(fact), fact["number"], fact["amount"]].append(fact)
    paired = {}
    for members in groups.values():
        # Opposite readings; one counterparty as the strict pairing reads it
        # (a row naming none does not differ; two named, different parties
        # are no reversal of each other); a refund is a real movement.
        if len(members) != 2 or not _partners(*members, majorities):
            continue
        first, second = members
        paired[first["path"], first["row"]] = second["row"]
        paired[second["path"], second["row"]] = first["row"]
    return paired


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
            scopes[_reversal_scope(fact)].append(fact)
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
    return (read(first) != read(second)
            and first.get("transaction_money") == second.get("transaction_money")
            and not (first.get("counter") and second.get("counter") and first["counter"] != second["counter"])
            and not first["refund"] and not second["refund"])


def _reversal_pairs(facts, majorities, paired, proven=None, ranks=None):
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

    def read(fact):
        movement = proven.get((fact["path"], fact["row"])) if fact.get("reversal") else None
        return ("in" if movement > 0 else "out") if movement else _read(fact, majorities)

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
                              and _pairable(item) and _partners(fact, item, majorities, read)]
                if len(candidates) == 1:
                    pair(fact, candidates[0])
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


def decide(facts, unlocated, *, reading=True):
    """Pass-two decisions from pass one's facts, or None when nothing changes.

    A fact: path, header, row, status, direction, basis, candidates, flag,
    held, sign, amount, own, own_name ("" for no stated name), card,
    currency, number, time, utc, midnight, flag_balance_veto (optional),
    balance, before, witness, sign_read, positive_candidate, contradiction,
    refund, column, reason, coded, strict, declared. unlocated: (path,
    header) regions holding a data row pass one could not place by own
    account, currency and time. strict: a row of a registered 32-column
    archive member whose strict reversal pairing reads its held rows first;
    their decisions are returned apart ("fallback") for the rows that
    pairing leaves unpaired.
    """
    final, status_final, fallback = {}, {}, {}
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
    paired = _pairs(unwatched, majorities) if PAIRS else {}
    if PAIRS:
        # The direction the chain proves for a reversal, before the balance
        # pairs it (high 4): read with the D6 pairs and reversal class broken.
        ranks = {}
        early = _chain_movements(facts, unlocated, chain_breaks(facts, paired), ranks, reading=reading)
        paired.update(_reversal_pairs(unwatched, majorities, paired, early, ranks))
    # The partner each watched row would have by D6: a pair the strict
    # pairing then refuses is counted by its proven directions and marked.
    candidates = _pairs([fact for fact in facts if fact.get("strict")], majorities) if PAIRS else {}
    candidates = {(fact["path"], fact["row"]): candidates[fact["path"], fact["row"]] for fact in facts
                  if watched(fact) and (fact["path"], fact["row"]) in candidates}
    # The shared balance chain (F16), broken at the reversal class (F69).
    breaks = chain_breaks(facts, paired)
    proven = _chain_movements(facts, unlocated, breaks, reading=reading)
    codes = _code_meanings(facts, unlocated, proven)
    regions = defaultdict(list)
    for fact in facts:
        regions[fact["path"], fact["header"]].append(fact)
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
                elif fact["flag"] or fact["column"] or fact.get("declared") or fact["sign"] not in {"+", "-"}:
                    continue  # A flag, a 收入/支出 column or a closed declaration states the direction (M7).
                else:
                    target(fact)[key] = _card_outcome(fact, chain[fact["row"]])
            continue
        evidence = any(fact["sign_read"] and (fact["path"], fact["row"]) not in paired
                       and fact.get("action_word") != "还款" for fact in members)
        # M9: a row whose wording blocks its own sign reading waits itself; it
        # does not mark the region as contradicting its signs.
        contradicted = any(fact["contradiction"] for fact in members)
        for fact in members:
            direction = chain.get(fact["row"], (None, None))[0]
            if fact["sign_read"] and direction and direction != fact["direction"]:
                contradicted = True
        positive = (evidence or not POSITIVE_NEEDS_REGION_NEGATIVE) and not contradicted
        if reading is True:
            inverted = {} if region in unlocated else flag_inverted_segments(members, breaks)
        else:
            from . import amount_sign_history
            inverted = amount_sign_history.inverted(reading, members, breaks, unlocated=region in unlocated)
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
                column_direction = None if majority is None else _read(fact, majorities)
                # L1 (narrowed): only a row whose column and an agreeing flag
                # are both written stands against its balances (D4 item 6, a
                # breakpoint). A row with only its column follows step 1: the
                # balance chain's direction comes first, then the column.
                conflict = bool(fact["flag"] and column_direction and fact["flag"] != column_direction)
                ambiguous = (majority is None or fact["sign"] != majority or fact["held"] or conflict
                             or not fact["flag"])
                if not ambiguous:
                    outcomes[key] = ("direction", column_direction, "explicit_direction" if fact["flag"] else "split_amount",
                                     bool(direction and direction != column_direction))
                elif direction:
                    outcomes[key] = ("direction", direction, basis)
                elif column_direction and not conflict and not fact["held"]:
                    outcomes[key] = ("direction", column_direction, "explicit_direction" if fact["flag"] else "split_amount")
                else:
                    outcomes[key] = ("question", "conflicting_direction" if conflict
                                     else "negative_amount" if fact["sign"] == "-" else "missing_direction")
                continue
            status, written = fact["status"], fact["direction"]
            if status == UNDECIDED and fact["positive_candidate"] and positive:
                status, written, written_basis = DECIDED, "in", SIGN_BASIS
            else:
                written_basis = fact["basis"]
            if key in inverted:
                resolved = inverted[key]
                if uses_posting_facts(reading):
                    if fact.get("status_unknown") and status_final.get(key) != "counted":
                        continue  # The status question (or limit change) stands.
                    if (fact.get("reversal") or fact.get("status_unknown") or key in breaks) and direction != resolved:
                        resolved = None  # The shared chain did not prove this movement.
                proof = WITNESS_BASIS if uses_posting_facts(reading) and fact.get("witness") else RUNNING_BASIS
                outcomes[key] = (("direction", resolved, proof) if resolved
                                 else ("question", FLAG_INVERTED))
            elif status == DECIDED:
                # D4 item 6: a written, consistent direction is never overturned.
                outcomes[key] = ("direction", written, written_basis, bool(direction and direction != written))
            elif direction and direction in fact["candidates"]:
                outcomes[key] = ("direction", direction, basis)
            else:
                outcomes[key] = ("question", (fact["reason"] if fact["reason"] in {CONFLICT, "conflicting_direction"} else CONFLICT)
                                 if status == CONFLICT_STATUS
                                 else "negative_amount" if fact["sign"] == "-" else "missing_direction")
    by_key = {(fact["path"], fact["row"]): fact for fact in facts}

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
    marks = ({**_unmatched_marks(facts, paired, outcomes, lambda fact: not watched(fact)), **_roles(facts, paired)}
             if PAIRS else {})
    # Marks for the strict pairing's own rows, if it leaves them unpaired.
    held_marks = _unmatched_marks(facts, paired, outcomes, watched) if PAIRS else {}
    # The original each strict-read reversal would have by the steps after
    # the shared number, if the strict pairing finds none (review F69, 乙).
    by_fact = {(fact["path"], fact["row"]): fact for fact in facts}
    rescue = ({key: partner for key, partner in _reversal_pairs(facts, majorities, paired, early, ranks).items()
               if watched(by_fact[key]) or watched(by_fact[key[0], partner])} if PAIRS else {})
    overrides, fallback = changed(final), changed(fallback)
    if (not overrides and not status_final and not fallback and not candidates and not marks and not held_marks
            and not rescue):
        return None
    return {"direction": overrides, "status": status_final, "fallback": fallback, "candidates": candidates,
            "marks": marks, "held_marks": held_marks, "rescue": rescue}
