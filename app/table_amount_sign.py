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
   (``POSITIVE_NEEDS_REGION_NEGATIVE``); under a card's number a sign alone
   means nothing until the balances or the bank's classes of the postings
   show it (``_plus_means``); with a flag it is a magnitude. A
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
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
import hashlib
from itertools import groupby, islice, permutations, takewhile
import json
from math import gcd
import re
from typing import NamedTuple
import unicodedata

from . import return_interval, reversal_spelling, table_structure_reading
from . import owed_tables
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
# balances prove it (table_restorations). 7: no other wording of a transaction
# withholds it or turns its sign, a blank status is no record, and a hold is
# told by the balances.
# 9: a heading or a flag that states the direction stands against the balances,
# with a question; only a proved deposit's balances turn its flags. A sign
# alone means what its table's postings show (_plus_means).
# 10: 2 or 02 in a column that asks 是否成功 and writes 1 or 01 for it records no
# success.
# 11: 冲账 pairs with an original its balance or number proves, and of one day so
# does a reversal that writes the same party another way.
# 12: a ledger whose every row writes one same flag, while its balances rise and
# fall, is read by the balances that prove a row (flagged_books, "constant").
# 13: a row that writes no direction moves as its ledger printed the other way
# round proves, a written zero without one is a zero, not a question, and a
# minus no balance reads is notation or money that came back (flag_outcomes).
# A row that a mark column calls 已冲正 is a payment taken back (_told_pairs).
# 14: a flag of several parts (借-人民币, 贷-冲正) states what each of them writes out (compound_flag).
# 15: a 冲正 whose original the table says failed counts nowhere, one that may be of another row takes back none, and a
# table that writes both ends of a row pairs its 冲正 as well (two_ended).
# 16: no direction is silent without evidence (_ask_unproved): a row only its sign reads counts and asks, and a
# table whose signs nothing explains asks once.
# 17: a row whose table heads its balance otherwise than a running balance says so (BALANCE_ASIDE_FIELD).
# 18: a row printed again is known by its cells and balance, however far from its first print (table_restorations.copies).
# 19: a flag column of exactly one pair of opposite words (WORD_PAIRS), and two unknown words by the balances of
# their whole table (_word_meanings).
# 20: a short book beside a book whose flags are proved reversed is reversed with it where its own balances say so (_turned_beside).
# 21: 进 with a minus spells a repayment only where the payments show what was repaid (_paid_for), and a row without a
# direction after the first row of its ledger is read where that one's own open direction makes no difference.
# 22: money that came back later than two minutes, or among several returns of its amount, moves as the balances of a
# complete ledger show, and a flag they contradict without that proof is asked about (table_restorations).
# 23: a likely return in a ledger that passes receipts on in halves, or past a failed query, counts as the balances say
# and asks; a line that only says a query found nothing hides no payment (feedback_limits.answer); a flag the balances
# contradict can be answered.
# A reversal that names a number no row bears takes back the payment directly before it by the clock (_reversal_pairs),
# but none without a number where the balances do not close; a payment to the party a reversal names is asked about where
# the balances gave the reversal to one that names nobody (_named_beside). Many rows of one flag that the balances of a
# ledger deny, as fee refunds booked 出, move as the balances say (table_restorations, _Book.several).
# 24: the balances of one second, not the page, say whether a payment stands before its reversal; a row of a pair printed
# again goes out with it; of several equal payments of a day the one a reversal may as well take back is asked about.
# 25: the order of a second is found however many rows share it; of equal payments one of the reversal's own second goes
# before an earlier one, and the one asked about may be of another day of the week.
# 26: a written reversal takes back a payment of another party, as written, where the balance returns exactly to what
# stood before it and all between cancels out, or where both bear one issued number and the parties may be one.
# 27: a row whose word the balances deny on both sides moves as they say where a second sign says so as well: its payment
# stands right before it, both words of a stretch are exchanged, or several returns follow each other (_Book.beyond).
# 28: so does a return whose payment is made again after it, though the like round could be one printed twice.
# 29: a closed bank layout, a layout the user confirmed and the strict pairing read a day apart from the clock right behind
# it, as an ordinary table does since table-structure-reading-v15 (table_structure_reading.day_before_clock):
# 2026年3月2日10:00:00 was booked on the 21st at midnight; 2026-3-112:05, the 1st or the 11th, has no time and waits.
# 30: where the balance is a debt or a ledger between two companies, no balance step and no sign turns a row in silence:
# a card its document names and its rows prove is read as one, and any other such table waits with one question
# (owed_tables).
# 31: apply the debt-ledger reading together with the verified return interval,
# duplicate-support and statement-evidence rules. Keep both former readings registered.
# 32: independent loan and card books, row-specific action clues and exact debt pairs.
# 33: the reversal words and fee exclusions also apply to closed bank forms.
# 34: use two consecutive signed balance movements to refute an offset hint.
# 35: a contradicted regional convention cannot orient an unsigned amount in a book without steps.
VERSION = 35
# The reading's name and version as a committed source records it
# (importer.SOURCE_READINGS keeps every version a source may carry).
READING = "amount-sign-reading-v35"
# The name a committed source and a session's readings dictionary give it.
RECEIPT_KEY = "amount_sign"
# The readings that run the strict cancellation pairing on every complete
# 32-column table, a standalone one included (v2 on, F65/F69).
STRICT_READINGS = frozenset(("amount-sign-reading-v2", "amount-sign-reading-v3", "amount-sign-reading-v4",
                             "amount-sign-reading-v5", "amount-sign-reading-v6",
                             "amount-sign-reading-v7", "amount-sign-reading-v8", "amount-sign-reading-v9",
                             "amount-sign-reading-v10", "amount-sign-reading-v11", "amount-sign-reading-v12",
                             "amount-sign-reading-v13", "amount-sign-reading-v14", "amount-sign-reading-v15",
                             "amount-sign-reading-v16", "amount-sign-reading-v17", "amount-sign-reading-v18",
                             "amount-sign-reading-v19", "amount-sign-reading-v20",
                             "amount-sign-reading-v21", "amount-sign-reading-v22", "amount-sign-reading-v23",
                             "amount-sign-reading-v24", "amount-sign-reading-v25",
                             "amount-sign-reading-v26", "amount-sign-reading-v27", "amount-sign-reading-v28", "amount-sign-reading-v29",
                             "amount-sign-reading-v30", "amount-sign-reading-v31", "amount-sign-reading-v32", "amount-sign-reading-v33", "amount-sign-reading-v34", "amount-sign-reading-v35"))


# The validation train already stored v29 before the debt-table reading joined.
# A replay needs both its earlier signed-balance logic and its own receipt.
PRE_DEBT = 29
PLAN_VERSION = "_amount_sign_replay"


def earlier(reading):
    return type(reading) is int and (reading == PRE_DEBT or 31 <= reading < VERSION)


def separate_books(reading):
    """Preserve the book and question scope introduced with v32."""
    return VERSION >= 32 if reading is True else type(reading) is int and 32 <= reading < VERSION


def session_read(request):
    """The saved comparison mode. Keep v29 and v31–33 distinct from the current True
    marker and from the disabled path used for older unversioned sessions."""
    from .services.imports import _session_reading
    version = _session_reading(request, RECEIPT_KEY) if isinstance(request, dict) else None
    if earlier(version):
        return version
    return type(version) is int and version == VERSION
SIGN_BASIS = "source_amount_sign"
RUNNING_BASIS = "source_running_balance"
WITNESS_BASIS = "same_entry_book_balances"
CONFLICT = "sign_direction_conflict"
PAIRED = "reversal_pair"
REPREVIEW = "amount_sign_repreview"
QUESTION = "amount_sign_question"
# A row whose direction nothing in its original settles, as the user answers it (table_import.region_readings, row_directions).
# What a row whose direction is open would move once it has one (balance_chain.pending_facts); it is listed with it.
OPEN_ROW = "row_direction_open"
ANSWER = "row_direction_answer"
USER_ANSWERS = "user_answers"     # on the row that asks: what the user said of its table beside a direction (services.import_answers)
DIRECTION_ASKED_BY = "direction_asked_by"     # on a row that counts: the source row whose open question decides its direction or its account too
ANSWER_AGAINST = "user_answer_against"     # beside the user's word on whether a row counts: what the original, as it is read now, says otherwise
ANSWER_POLICY = "row-direction-answer-v1"
ANSWER_BASIS = "user_row_direction"
FOLLOWED_BASIS = "user_table_direction"    # a row an answer about another one of its table speaks for (``unreached``)
FOLLOWED_CONVENTION = "余额核对不到本行，收付方向随用户对同表另一行的指定"
ANSWER_CONVENTION = "原件不能认定本行收付方向，由用户指定"
FOLLOWED_TABLE = "收付方向随用户对同表第 {} 行的指定"
TURNED_ANSWER_CONVENTION = "余额变动与原表写明的收付相反，由用户按余额指定"


def told_against(reason, way):
    """How an answered row says what the original shows (the question's own words, without how it was counted meanwhile)
    beside what the user decided."""
    shown = re.split(r"[，；。](?=已按|各行已按|暂按|暂定|已照|先按|全表|按|若是|请)", str(reason), maxsplit=1)[0]
    return f"{shown}；由用户指定为{'收入' if way == 'in' else '支出'}"


QUESTION_POLICY = "amount-sign-question-v1"
WRITTEN_BASES = frozenset(("explicit_direction", "split_amount", "explicit_parties"))  # the original itself states the direction
BREAKPOINT = "balance_chain_breakpoint"
CONFLICT_REASON = "金额符号与收付标志矛盾"
FLAG_COLUMN_REASON = "收付标志与金额所在的收入／支出列矛盾"
UNDECIDED_REASON = "原表没有可认定收付方向的依据"
OPPOSED_FLAG_REASON = "收付标志的字母与文字相反，余额核不出方向，先按文字计入"
# Money held is what a balance is read as; words of a debt above the table or in its header (贷款账户明细, 欠款) may say
# otherwise. Asked once for the table, at its first counted row that asks nothing else and writes no direction.
DEBT_REASON_V31 = "表头或说明提到贷款、欠款，余额可能是欠款；全表没有写明收付的行先按存款计入，若是欠款账则方向相反"
DEBT_REASON = "表头或说明提到贷款、欠款，余额可能是欠款；先按存款计入，若是欠款账则方向相反。回答只适用于本表区同一账卡和币种中依此判断收付方向的行"
OPPOSED_BALANCE_REASON = "收付标志的字母与文字相反，先按本行交易前后余额计入"
KIND_REASON = "交易类型写的收付与金额正负号相反，已按正负号计入：负为付出、正为收入"
REPAID_REASON = "本表只有还款是负数，可能是信用卡账单；原表没有写明，已按负为付出、正为收入计入"
TURNED_KIND_REASON = "交易类型写的收付与本表其余各行正负号的含义不同，已按正负号计入：正为付出、负为收入"
RAISED_KIND_REASON = "交易类型写的收付与本行余额变动相反，原表没有写明是存款还是欠款，已按余额变动计入"
TURNED_BOOK_REASON = "本表正负号的含义与余额变动相反，原表没有写明是存款还是欠款，已按余额变动计入：正为付出、负为收入"
SIGN_DOUBT_REASON = "金额正负号与本行余额变动相反，本表其余各行余额证明负为付出、正为收入，已按正负号计入"
RAISED_SIGN_REASON = "金额正负号与本行余额变动相反，本表正负号的含义没有别的行可证明，已按余额变动计入"
UNSEEN_REASON = "本行没有上一笔余额可核（账本最早一笔，或余额在此断开），原表也没有写明收付；暂按本表其余各行正负号的含义计入"
UNPROVED_REASON = "本表没有凭据说明正负号的含义：余额核不出一行，原表也没有写明收付；暂按负为付出、正为收入计入"
OWN_KIND_REASON = "交易类型写的收付与本表其余各行正负号的含义不同，本行没有上一笔余额可核；已按本行的交易类型计入"
APART_REASON = "本表余额有缺格，隔行的两个余额与正负号的含义相反，看不出是写法不同还是欠款账，已按负为付出、正为收入计入"
COLUMN_REASON = "收入／支出列内正负各半，无法按该列多数认定方向"
COLUMN_SIGN_REASON = "收入／支出列内正负数都有而负数不少，原表没有写明负数是退回还是该列的写法；余额能核的行按余额，其余按列名计入，负数算退回"
COLUMN_MINUS_REASON = "收入／支出列内负数占多数，另有少数正数，原表没有写明负数是该列的写法还是退回；已按写法计入：负数照列名，正数算退回"
# The verdicts of a ledger whose one flag never changes (flagged_books), and what each asks.
_CONSTANT = "本账户每一行都写同一个收付标志，而余额有增有减，标志看不出收付，"
CONSTANT_REASONS = {
    "constant": _CONSTANT + "也看不出余额是存款还是欠款，已按存款账的余额变动计入；若是信用卡等欠款账，收付相反，请核对",
    "constant_held": _CONSTANT + "已按存款余额的变动计入；请核对是否只导出了一侧",
    "constant_owed": _CONSTANT + "本表标题写明是信用卡账，已按欠款余额的变动计入（余额增加算付出）；请核对"}
CONSTANT = frozenset(CONSTANT_REASONS)
CONSTANT_KEPT_REASON = "本账户写了收付标志的各行都写同一个，与余额变动不符；可能只导出了一侧，也可能标志没有区分收付，已按标志计入，请核对"
CONSTANT_ROW_REASON = "本账户每一行都写同一个收付标志，而余额有增有减，标志看不出收付；本行余额核不出，已按标志计入"
OPPOSED_REASON = "本账户写明收付的各行都与余额变动相反，看不出是存款账还是欠款账；本行没有写明收付，已按余额变动计入"
OPPOSED_COLUMN_REASON = "本账户写明收付的各行都与余额变动相反，只有本行相同，已按列名和正负号计入"
REVERSAL_REASON = "本行写明冲正而找不到原交易，标志与余额变动说法不一，看不出余额是存款还是欠款，请核对收付"
OWED_REASON = "本账户写明收付的各行都与余额变动相反，余额按欠款读；本行没有写明收付，已按欠款余额的变动计入"
LONE_REASON = "收付标志只写了一个字母，原表没有说明它表示收入还是支出，余额也没有证明；各行已按这个字母通常的意思计入，全表只问这一次，请核对收付"
OTHER_CODE_REASON = "标志写的是代码，本行这个代码没有余额能直接证明；另一个代码由余额证明，本代码按与它相反计入，请核对收付"
# L2: 2+1 is not called yet; the row waits for a decision.
MODEL_NOTE = "规则未能认定收付方向，待判定；保留原行和来源记账，未计入资金统计。"
STATUS_NOTE = "规则未能认定是否动账，待判定；保留原行，未计入资金统计。"
CURRENCY_NOTE = "规则未能认定币种，待判定；保留原行，未计入资金统计。"
PAIRED_REASON = "与原交易配成一对冲正，两条都保留原行，不计入统计和画布"
BREAKPOINT_NOTE = "写明且一致的收付方向与余额链不符，方向不变，只记余额链断点"
SIGN_CONVENTION = "原金额符号：负为本方支出、正为本方收入（无收付标志）"
AGREEING_CONVENTION = "收付标志与原金额符号一致：负为本方支出"
WITNESS_CONVENTION = "按同笔前后账面余额认定收付方向"
OPENED_CONVENTION = "本册写明的期初余额与本行余额之差正好是本行金额，按余额增减认定收付方向"
RUNNING_CONVENTION = "按同一本方账簿的余额链（前后余额闭合）认定收付方向"
COLUMN_CONVENTION = "收入／支出列与多数行反号的一行按该列反向：收入列负数为流出，支出列负数为流入"
NOTATION_CONVENTION = "收入／支出列整列同号，符号只是写法，按列认定方向"
# The user may still say otherwise of such a row (choice).
REPAID_CONVENTION = "“进”带负号是本账还款的写法，按收入计入"
# Record details this reading adds (case packages validate them).
# F53: rows of a credit card or other liability book carry this record detail
# (value LIABILITY_BOOK); a deposit-type balance chain does not read them.
BOOK_KIND_FIELD = "source_book_kind"
LIABILITY_BOOK = "liability"
# What names that book a card's bill (BOOK_TITLE: a title above the table, names_card). Absent where the header or
# preamble only mentions a card or a repayment, as a deposit's that pays one does.
BOOK_NAMED_FIELD = "source_book_named_by"
BOOK_TITLE = "title"
# Two independent observations can agree on the same movement. The
# direction read from balances must never prove those balances by itself.
CARD_ACTION_SIDE = "source_card_action_side"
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
# The posting of a row that is one half of a pair, or a reversal left alone in
# its file, or a 冲账 or a row recorded as not successful (without a role), as the
# case-wide pairing reads it (case_reversals.py): the first and the last have
# no flow, the second may have none.
POSTING_FIELD = "reversal_posting"
POSTING_LIMIT = 8192
# A two-ended statement is not an own-ledger posting. Its numbered pair
# has a distinct schema and may never fall through to read_posting.
ENDS_FIELD = "reversal_endpoints"
ENDS_BOOK = "reversal_book"
_POSTING_TEXTS = {"own": 128, "counter": 128, "counter_name": 120, "number": 256, "original_number": 256, "sub": 32}
# Before the number by which a reversal names a row of its own table, one that numbers its rows: no other file holds it.
OWN_ROW = "本表行次"
ROLES = frozenset(("reversal", "reversed", "possibly_reversed"))
UNMATCHED_NOTE = "冲正行，原交易未定"
MARK_UNMOVED = "冲正标志列写明已冲正，余额也没有变动，不计入"
MARK_NOTE = "写明已冲正，冲正行未找到"
MARK_ALONE = "冲正标志列写明已冲正，但没有找到冲正行，余额也没有显示未动账"
MARK_NUMBERED = "冲正标志列写“1”，没有说明本行是冲正还是被冲正，也没有找到唯一对应的另一行"
OTHER_PURPOSE = "写明冲正，但冲正后写的款项与该行所写的不同"
OFFSET_PARTY = "写明冲账，余额退回原数或流水号相同，但两行写的对方不同"
RETURNED_PARTY = "余额正好退回该行付款之前，但冲正写的对方不同"
NAMED_BESIDE = "{}冲正写的对方与本行相同，按余额却与一笔没写对方的付款配对，被冲正的可能是本行"
EQUAL_BESIDE = "{}冲正没有写明冲正哪一笔，已与时间更近的另一笔同额付款配对，被冲正的可能是本行"
RARER_CODE = "{}一列写「{}」，与多数行不同，原表没有说明各代码的意思，不能认定本行是否有效"
ONE_CODE = "{}一列全表只写「{}」，原表没有说明这个代码的意思；各行照常计入，本提示全表只出一次"
EITHER_MARK = "{}一列写「{}」，没有说明是冲正还是补账"
ORIGINAL_NAMED = "{}一列指向本表{}，没有写明是冲正还是退回"
NAMED_AS_ORIGINAL = "本表{}的{}一列指向本行，没有写明是冲正还是退回"
_ANSWERS = frozenset(("y", "n", "yes", "no", "ok"))
_DENIED_EITHER = re.compile("[未非不无無没沒]")
MARK_DISAGREES = "标志列写明冲正，另一列却明确否认，已按原表收付计入，请核对"
MENTION_ONLY = "本行的文字可能提到冲正或另一次收付，不能确定是否冲回原第 {} 行，两行已照常计入，请核对"
MENTION_ALONE = "本行写有冲正、冲销、撤销一类字样，但原表没有证明它冲掉哪一笔，已照常计入，待核对"
MOVED_ALIKE = "本行写有冲正、冲销、撤销一类字样，原第 {} 行与它写得一样；前后余额证明其中有资金变动，两行都已照常计入，待核对"
# How many lines may stand between a balance and two rows printed without one.
UNPRINTED_ROWS = 200
OF_THE_REVERSAL = "摘要写的是冲正的手续费或查询费，看不出本行是收费还是退回，照常计入，请核对"
REMARKS_DISAGREE = "一列备注写冲正、另一列写不是冲正，不能认定本行是冲正"
MINUS_REASON = "标志写“出”而金额带负号，没有余额可证，本账也有不带负号的付款，可能是退回的款项"
FAILED_NOTE = "冲正行，原交易在原表中写明没有办成"
FAILED_REASON = "原交易在原表中写明没有办成，没有动账；这条冲正保留原行，不计入统计和画布"
# The currency of a row that is asked about and has no flow to state it.
CURRENCY_FIELD = "canonical_currency"
# "true" on a row whose table heads its balance otherwise than a running balance is headed (balance_chain.eligible_heading):
# an upload of several tables keeps the headings of one, and the case-wide pairing asks each table's own.
BALANCE_ASIDE_FIELD = "source_balance_aside"
_ASIDE_SINCE = 17


def reads_days(readings):
    """Whether a source with these recorded readings read a day apart from the clock right behind it, in any layout."""
    found = re.fullmatch(r"amount-sign-reading-v([0-9]+)", str((readings or {}).get(RECEIPT_KEY) or ""))
    return bool(found) and int(found[1]) >= 29


def tells_balances_aside(readings_json):
    """Whether a source with these recorded readings marks such rows (BALANCE_ASIDE_FIELD), so that a row without the
    mark has a running balance; an earlier one leaves only the heading registered for the whole source."""
    found = re.fullmatch(r"amount-sign-reading-v([0-9]+)", str(json.loads(readings_json or "{}").get(RECEIPT_KEY) or ""))
    return bool(found) and int(found[1]) >= _ASIDE_SINCE


# A counted row whose columns write different numbers for the other party: the question, its cells and the dot.
PARTY_FIELD = "party_account_question"
PARTY_REASON = "对方的几列写了不同的号码，不能认定哪一个是该方自己的"
OPEN_PARTY_REASON = "这一列有的行写号码，有的行写户名，表头没有写明是账号还是户名，本格没有认作对方"
UNSPLIT_PARTY_REASON = "本格写有号码又写有其他文字，不能证明哪一段是账号；整格按对方户名保留，没有认作账号"
UNREAD_PARTY_REASON = "这一列的表头说的是对方，本行却没有读出对方的账号或户名；没有规则能认定本格写的是哪一个，本格没有认作对方"
# Cells beside a counted row that may be another payment: named with the same mark.
OTHER_TABLE_REASON = "这几列没有表头说明，写有另一笔金额，可能是并排的另一张表，没有读入"
OTHER_PARTY_REASON = "这一列写的号码与本行的对方账号不同，不能认定哪一个是对方"
OWN_OPEN_REASON = "本表每行写明付款方和收款方，没有写明这是哪一个账户的流水，各行没有认定本方"
DAMAGED_REASON = "账号被表格软件写成科学计数，后面的数字已丢失，本表这个号码的各行都按残缺号码保留"
BLANK_PARTY_REASON = "本行对方的账号或户名一列空着，而这一列写有内容，表头没有写明是账号还是户名，本格没有认作对方"
# A minus without a word of reversal is none (2026-12-24): the row counts, against its flag, and is dotted.
PAID_MINUS_REASON = "标志写“出”而金额带负号，余额和同样写法的行都证明不了是付款还是退回，已照标志按付出计入"
PAID_PLUS_REASON = "标志写“出”，而本列其他付款多写负号、这一行写正号，已照标志按付出计入"
CAME_MINUS_REASON = "标志写“出”而金额带负号，余额、冲正字样或同样写法的行显示是收入，与标志不符，已按收入计入"
CARD_WORD_REASON = "本表写明是信用卡账单，但余额、收付标志和交易类型都没有证明这些行的方向；暂按摘要写的消费、还款计入"
CARD_STEP_REASON = "本行动作词与欠款余额变动相反，暂按本行余额变动计入；指定只对本行生效"
CARD_SIGN_REASON = "本行摘要与本账已核实的金额符号含义相反，暂按金额符号计入；指定只对本行生效"
CARD_KIND_REASON = "本行交易类型与本账金额符号的含义相反，暂按交易类型计入；指定只对本行生效"
CARD_ACTION_CONVENTION = "仅按信用卡账单的动作词暂定收付，金额符号不能独立证明方向"
CARD_ROW_REASON = "本行写的消费、还款与正负号在本账单里的含义相反，两样只有一样对，已按较可靠的一样暂定方向计入"
TAKEN_BACK = "负数没有余额可核"
# Detail keys the reading gate compares (what a preview shows as dots,
# pairs and questions); explanatory text is not compared.
DETAILS_FIELDS = frozenset(("source_signed_amount", BALANCE_ASIDE_FIELD, QUESTION, BREAKPOINT, PAIR_ROW_FIELD,
                            "source_transaction_amount", "source_transaction_currency", BOOK_KIND_FIELD, BOOK_NAMED_FIELD, CARD_ACTION_SIDE,
                            SUSPECT_FIELD, SUSPECT_REASON_FIELD, ROLE_FIELD, ROLE_NOTE_FIELD,
                            POSTING_FIELD, CURRENCY_FIELD, PARTY_FIELD, OPEN_ROW, ANSWER, DIRECTION_ASKED_BY, USER_ANSWERS, ANSWER_AGAINST))
COMPARED_DETAILS = frozenset((ROLE_FIELD, PAIR_ROW_FIELD, SUSPECT_FIELD, QUESTION, BOOK_KIND_FIELD, CARD_ACTION_SIDE, PARTY_FIELD, ANSWER,
                              ENDS_FIELD))
FACT = "_amount_sign_fact"
FALLBACK = "_amount_sign_fallback"
AFFECTED = "_amount_sign_affected"

# What the bank's own class of a posting, the whole cell, says of the account by itself: a purchase and cash
# drawn are paid, a purchase returned is received; beside signs it confirms them. By itself it decides only where it
# names the direction (kind_states_way). 还款, 利息 and 转账 go either way.
KIND_BASIS = "source_posting_kind_sign"
KIND_CONVENTION = "原表没有收付标志，按本表余额或交易类型认定收付：支出、取现等为付出，收入、存入等为收入，其余按同一正负号含义"
_KIND_BESIDE = ("(?:POS机?|ATM机?|CRS|CDM|柜面|柜台|网点|网上|网络|线上|线下|互联网|手机|电话|自助|境内|境外|国内|国际|本地|异地|同城|本行|他行|跨行"
                "|银联|联机|脱机|快捷|刷卡|扫码|二维码|无卡|有卡|小额|免密|信用卡|贷记卡|借记卡|银行卡|个人|一般|普通|人民币|外币|现金|商户)*")
_KIND_PAID = re.compile(_KIND_BESIDE + "(?:消费|购物|消费支出|取现|取款|预借现金|支取|支出|付款|转出|转账转出|转账支出|汇出|年费|工本费"
                        "|(?:取现|取款|转账|汇款|分期|外汇)?手续费)(?:交易|类)?", re.IGNORECASE)
_KIND_WAY = re.compile(_KIND_BESIDE + "(?:(?:消费|购物|转账|汇款|溢缴款)?(?:支出|收入|转出|转入|汇出|汇入)|转账转[出入]|取现|取款|支取|存入|存款|存现|付款|收款)(?:交易|类)?",
                       re.IGNORECASE)
_KIND_RECEIVED = re.compile(_KIND_BESIDE + "(?:(?:消费|购物)?(?:退货|退款)|退货退税|退货退款|退税|存入|存款|存现|收款|收入|转入|转账转入|转账收入"
                            "|汇入|代发工资|工资|溢缴款转入|返现)(?:交易|类)?", re.IGNORECASE)

# Ruling switches.
POSITIVE_NEEDS_REGION_NEGATIVE = True
SPELLED_LEAST = 3    # rows that show a minus beside 进 to be notation
SPELLED_BACK = 200   # payments before a repayment that it may pay for
SPELLED_SAMPLE = 60  # amounts tried for how often chance meets one
PAIRS = True
CHAIN = True

# Reversal wording pairs (D6) and is not read by its sign; refund wording is
# a real movement (never a pair) but its negative is not read by its sign.
# 退汇, a remittance that went out and came back, moved money twice as a
# refund does (2026-12-24). A negated word (未冲正, 非冲正, 不冲正, 无冲正)
# names no reversal.
REVERSAL_WORDS = ("冲正", "撤销", "冲销", "抹账", "抹帐", "沖正", "撤銷", "沖銷", "抹帳")
# 红冲 takes a posting back too (coordinator, 2026-12-29); 红冲发票 is an invoice.
RED_WORDS = ("红冲", "紅沖")
_TAKES_BACK = REVERSAL_WORDS + RED_WORDS
# A bank also writes 冲账 on postings that take nothing back, so it says so only beside an original the balance or
# the number proves (2026-12-24).
OFFSET_WORDS = ("冲账", "冲帐", "沖账", "沖帐", "沖帳")
REFUND_WORDS = ("退款", "退货", "退税", "退回", "退汇", "退貨", "退稅", "退匯")
# A closed list that may only block a sign reading of that sign.
BLOCK_POSITIVE = ("转出", "付款", "取现")
BLOCK_NEGATIVE = ("转入", "收款")
# F53 (2026-12-04): a credit card or other liability ledger turns the sign
# around (a purchase is positive, a repayment negative). Header or preamble
# markers identify the ledger. The actions of its rows can then give a
# provisional direction, never the identity of the ledger.
CARD_MARKERS = ("信用卡", "贷记卡", "账单日", "到期还款日", "本期应还", "最低还款", "还款")
CARD_LAST4 = ("卡号后四位", "卡号末四位", "卡号后4位", "卡号末4位")
CARD_POSTING_DATE = ("入账日期", "记账日期", "入账日", "记账日")
ACTION_OUT = ("消费", "取现", "分期", "手续费", "利息", "年费")
ACTION_IN = ("还款", "退货", "退款", "溢缴款转入", "返现")
CARD_BASIS = "source_card_action"
CARD_CONVENTION = "信用卡账簿：摘要动作词与金额符号一致（正为卡账户付出、负为卡账户收入）"
_ACTION_OUT = re.compile("|".join(ACTION_OUT))
_ACTION_IN = re.compile("|".join(ACTION_IN))
_GIVEN_BACK = re.compile("返还|退还|减免")  # 手续费返还, 年费减免: the bank gives back what the word charges.
_CHARGES = frozenset(("手续费", "利息", "年费"))
_INSTALMENT_CHARGE = re.compile("分期(?:付款)?(?=手续费|利息)")
# A column marking reversals (D6) and the values that mark one.
_MARKED = "(?:冲正|沖正|撤销|撤銷|冲销|沖銷|抹[账帐帳]|红冲|紅沖|反交易)"
_MARK_HEADING = re.compile(f"(是否)?(已被?|被)?{_MARKED}(?:交易)?(标[志识记]|標[誌識記]|状态|狀態)?")
_MARK_REVERSED = re.compile(f"(?:[该本]笔)?(?:交易)?(?:已经?被?|被){_MARKED}")
_MARK_REVERSAL = re.compile(f"{_MARKED}(?:交易)?")
# 是 under these says that the row takes another back; under any other such heading (是否撤销), that it was taken back.
REVERSAL_MARK_HEADINGS = frozenset(("是否冲正", "冲正标志", "冲正标识", "冲正标记", "是否冲正交易", "是否沖正", "反交易标志", "反交易标识",
                                    "反交易标记", "是否反交易", "红冲标志", "红冲标识", "红冲标记", "是否红冲", "reversalflag", "isreversal",
                                    "reversalindicator", "reversalind"))
REVERSAL_MARK_VALUES = frozenset(("是", "y", "yes", "true"))
# A flag of corrections either way (冲补标志): it does not say whether the row takes one back or adds one.
_EITHER_MARK_HEADING = re.compile("(?:冲补|補沖|补冲|冲正补账|补账冲正)(?:交易)?(?:标[志识记]|標[誌識記])|是否(?:冲补|补冲)")
# A column of the number of an original: 原交易流水号, 被冲正流水号, 冲正原流水号, 冲销流水号.
_ORIGINAL_NUMBER_HEADING = re.compile(
    "(?:被?(?:冲正|冲销|撤销|抹账|红冲))?(?:的)?原(?:始)?(?:交易|业务|记账|核心|主机|系统)?(?:流水|交易|凭证|订单|参考)(?:编?号码?|序号)|"
    "被?(?:冲正|冲销|撤销|抹账|红冲)(?:的)?(?:原)?(?:交易|业务)?(?:流水|交易)(?:编?号码?|序号)|(?:original|orig)(?:transaction|trans|txn|trade)?(?:no|number|id|ref|serial)")
_SUCCESS_FLAG = re.compile("(?:is)?success(?:flag|ind|indicator)?|succeeded")
_MARK_CODE = re.compile("[0-9]{1,6}|[a-z][0-9]{1,5}|[a-z]{1,3}")
_NO_MARK, _SAYS_NO = re.compile("0+|n|no|否|false"), re.compile("n|no|否|false")  # What a mark column writes on every payment that has no mark.
# Recognition: 撤销 names a reversal unless it revokes one of a closed list
# of non-transaction objects (撤销预约, 撤销挂失, …), is negated (未撤销,
# 不可撤销) or sits in a row table_status reads as a limit action (撤销冻结,
# 预授权撤销).
_REVOKE = ("撤销", "撤銷")
# How many earlier rows of one amount and party a reversal is held against.
REACH = 512
# The days a 冲正 may stand after the row just before it, whose balance it returns.
ADJACENT_DAYS = 7
# The rows from a payment to its reversal whose balances are followed one by one where others stand between.
RUN_ROWS = 6
# The rows of one second whose order the balances are asked for, and the states weighed for it (_Ledgers.course).
COURSE_ROWS, COURSE_STATES = 48, 4096
_REVERSAL = re.compile("|".join(word for word in REVERSAL_WORDS if word not in _REVOKE) + "|(?<!发票)(?<!發票)(?:红冲|紅沖)(?!的?(?:电子)?(?:发票|發票))")
NON_TRANSACTION_REVOCATIONS = ("预约", "委托", "账户", "帐户", "挂失", "授权", "止付", "圈存", "冻结", "签约", "绑定",
                               "申请", "登记", "协议", "合同", "额度", "限额", "授信")
_NOT_REVOKED = re.compile(r"(?:可|无法|不能)\s*(?:撤销|撤銷)|(?:撤销|撤銷)\s*[-—:：（(]?\s*(?:"
                          + "|".join(NON_TRANSACTION_REVOCATIONS) + ")"
                          # A branch or an account that was closed (网点已撤销) says nothing of the payment.
                          + r"|(?:网点|網點|[支分]行|分理处|分理處|储蓄所|儲蓄所|营业[部所]|營業[部所]|营业厅|分社|信用社|机构|機構|账户|帳戶|帐户)\s*[（(]?\s*(?:现|現|目前)?(?:已经?|已經|被|已被)(?:撤销|撤銷)(?!交易)"
                          + r"|(?:预约|挂失|止付|圈存|冻结|签约|绑定|登记|协议|合同|额度|限额|授信)\s*已?(?:撤销|撤銷)")
# A reversal that did not go through, or not yet, took nothing back.
_FAILED = re.compile("(?:" + "|".join(_TAKES_BACK + OFFSET_WORDS) + r")\s*(?:交易|操作)?\s*(?:失败|失敗|未成功|不成功|未完成|处理中|待定|待确认)")
# One label of two kinds of posting (平台发起冲正/联机批交易, 消费撤销/退货) stands on either and says of no row which;
# 冲正/转账 and 冲正0001/转账, where the word stands by itself, say what the row is.
_KIND_ELSE = re.compile(r"(?:交易|业务|退货|退貨|退款)$")
_TAG = re.compile(r"[（(][^（()）]*[)）]|\s")
_REVOKED = re.compile(r"撤销|撤銷")
# A refund reversed (退货撤销) is a reversal, not a refund.
_REFUND_REVOKED = re.compile("(?:" + "|".join(REFUND_WORDS) + r")\s*(?:撤销|撤銷)")
_REFUND = re.compile("|".join(REFUND_WORDS))
_PAID_OUT = re.compile("付|支出|支取|[转轉划劃汇匯]出|扣|给|給")
_NEGATED = re.compile(r"(?:(?:未|非|不|没有|沒有|没|沒|并未|尚未|未经|未經|未被)\s*|无|無|反(?=冲|沖|撤|抹))(?:" + "|".join(_TAKES_BACK + OFFSET_WORDS + REFUND_WORDS) + ")")
# A negation and its object belong together. Remove just that phrase,
# so an independent, affirmative reversal in the same cell is still read.
_DENIAL_OF_ACTION = re.compile(r"(?:不是|並不是|并不是|并非|並非|不属[于於]?|不屬[于於]?)\s*(?:一笔|一筆)?\s*"
                               r"(?:" + "|".join(REVERSAL_WORDS + RED_WORDS + OFFSET_WORDS) + ")")
_DENIED_REVERSAL = re.compile(r"(?:未|非|不是|没有|沒有|没|沒|并未|尚未|未经|未被|无|無)\s*(?:被)?(?:" + "|".join(REVERSAL_WORDS) + ")")
# What explains reversals or is charged by the rules on them, and is none itself (冲正手续费说明, 冲正规则).
_OF_REVERSALS = re.compile("(?:" + "|".join(REVERSAL_WORDS) + r")[^；;，,。\s]{0,8}(?:说明|說明|须知|规则|規則|规定|通知|提示)")
# What is charged for a reversal (冲正手续费) and is none itself, or gives that charge back: the row doesn't say which.
_CHARGE_SUFFIX = r"(?:交易|业务)?的?(?:[\u4e00-\u9fff]{0,4}(?:手续费|手續費|查询费|查詢費|服务费|服務費|管理费|管理費|短信费|工本费)|收费|收費|费用|費用)"
_CHARGE_WORDS = (*_TAKES_BACK, "冲回", "沖回", "冲红")
_CHARGE_OF = re.compile("(?:" + "|".join(_CHARGE_WORDS) + ")" + _CHARGE_SUFFIX)
_CURRENT_WORD = r"(?:冲正|冲销|抹账|撤销|红冲|冲回|冲红|冲账|反交易)"
_CURRENT_CHARGE = re.compile(_CURRENT_WORD + r"\s*" + _CHARGE_SUFFIX)
# A denial is local to its verb. An independent positive can stand in another clause.
_CURRENT_DENIAL = re.compile(
    r"(?:未|非|不是|不属[于於]?|不屬[于於]?|没有|沒有|没|沒|并未|尚未|未经|未經|无|無|否认|否認)\s*(?:被|一笔|一筆)?\s*" + _CURRENT_WORD)
# A capability or the cancellation of a non-payment says nothing about the payment.
_NON_ACTION = re.compile(
    r"(?:可|不能|无法|不得|不予)\s*" + _CURRENT_WORD +
    r"|(?:" + "|".join(NON_TRANSACTION_REVOCATIONS) + r")\s*(?:已经?|被|已被)?撤销(?!交易)"
)
# 冲 正: a bank spreads the two letters over the cell.
_SPREAD = re.compile(r"(?<![\u4e00-\u9fff])([冲沖撤抹红紅])\s+([正销銷账帐帳冲沖])(?![\u4e00-\u9fff])")
_OFFSET = re.compile("(?:" + "|".join(OFFSET_WORDS) + ")(?![户戶])")
# F69: the original a reversal names in its own text (原交易流水号：…, 原流水号…).
_ORIGINAL_NUMBER = re.compile(r"原(?:交易)?流水号?\s*(?:为|是)?\s*[:：=]?\s*([0-9A-Za-z][0-9A-Za-z_./-]*)")
_BLOCK = {True: re.compile("|".join(BLOCK_NEGATIVE)), False: re.compile("|".join(BLOCK_POSITIVE))}
_PERSPECTIVE = re.compile(r"视角|口径|相反|反记|反向|对方|对手|對方|對手")
_SIGN_WORDS = re.compile(r"正负|正負|符号|符號|正数|负数|正數|負數|正值|负值|負值|负号|負號|正号|正號")

# Read since table-structure-reading-v25. 冲回 says so as 冲账 does: only beside an original that is proven.
_LATER_REVERSAL = re.compile(r"反交易(?!标)|(?<!发票)(?:冲红|红字冲)(?!销?的?(?:电子)?发票)|(?<![a-z])revers(?:al|ed)(?![a-z])", re.I)
_LATER_OFFSET = re.compile("冲回|沖回")
_LATER_DENIED = re.compile(r"(?:(?:未|非|不|没有|没|并未|尚未|未经|未被|不予|不得|不可|无法|不能)\s*|无|無)(?:反交易|红冲|冲红|红字冲|冲回|沖回)|"
                           r"(?<![a-z])(?:non|not|no|un|never|without|cannot|can't)[\s_-]*(?:be(?:en)?\s*)?revers\w*|"
                           r"(?:反交易|红冲|冲红|冲回|沖回|revers(?:al|ed))\s*(?:交易|操作)?\s*(?:失败|未成功|不成功|未完成|处理中|待定|待确认|failed|rejected|declined|pending)|"
                           r"(?:红冲|冲回|沖回|reversal)\s*(?:手续费|工本费|申请|说明|通知|fee|request)", re.I)
# What may be revoked, or takes a reversal back, reverses nothing (可撤销存款, 反冲正; ruling of 2026-12-29).
_NO_REVERSAL = re.compile("可(?:撤销|撤銷|冲正|沖正)|反(?:冲正|沖正|撤销|撤銷)")
_LATER_ORIGINAL_NUMBER = re.compile(
    r"原(?:交易|业务|核心|凭证)?(?:流水|编号|序号|单号)号?\s*(?:为|是)?\s*[:：=]?\s*([0-9A-Za-z][0-9A-Za-z_./-]*)")


# 票已红冲，退款: an invoice is taken back, no payment. 传票 is the bank's own slip.
_TICKET_TAKEN_BACK = re.compile("(?<!传)(?<!傳)票[^，,；;。\\s]{0,6}(?:红冲|紅沖|冲红|沖紅|红字冲销?)")


# A sentence that speaks of an order, a ticket or a debt called off, and of no payment (撤销婚礼预订的违约金, 冲销旧账用这笔):
# what it calls off is named next to the word, no payment stands between or before them, and it says something besides.
# 订单撤销 by itself may be a shop's own mark on the payment and stays one. 冲正, 抹账 and 反交易 are the bank's words for the
# payment itself, whatever text of the original follows (冲正-酒店房费); only an invoice is 冲正 in a payer's sentence.
_CALLS_OFF = "(?:" + "|".join((*(word for word in REVERSAL_WORDS if word[-1] not in "正账帐帳"), "冲抵", "冲账", "冲帐", "冲回", "回冲", "取消", "作废")) + ")"
_A_DEBT = "旧[账帐]|舊賬|欠款|欠[账帐]|借款|债务?|債務?|坏[账帐]|借条|欠条|发票|發票"
_AN_ORDER = _A_DEBT + ("|订单|訂單|预订|預訂|预定|预约|預約|行程|航班|机票|機票|车票|船票|门票|戏票|票务|酒店|客房|房间|包间|座位|婚礼|婚宴|宴席|酒席|会议|活动|演出|展位|课程|报名"
                       "|合同|协议|约定|会员|租约|保单|保险|安装|快递|物流")
_ELSE_CALLED_OFF = re.compile(
    rf"(?:撤[销銷]|取消)险|(?<!交易)(?<!支付)(?<!付款)(?<!消费)(?<!转[账帐])(?<!扣款)(?<!汇款){_CALLS_OFF}(?:[了过的掉]|(?!{_AN_ORDER}|交易|支付|付款|消费|转[账帐]|扣|汇|款)[^，,；;。.、/\s\d]){{0,6}}(?:{_AN_ORDER})"
    rf"(?!的?(?:交易|支付|付款|消费|转[账帐]|扣款|扣费|汇款|代扣|收款|缴费|预授权|[费費款金号號编編]))"
    rf"|(?:{_AN_ORDER})(?:(?!交易|支付|付款|消费|转[账帐]|扣|汇|款|[费費金号號编編])[^，,；;。.、/\s\d]){{0,4}}{_CALLS_OFF}(?!交易|支付|付款)"
    r"|(?:发票|發票)[^，,；;。.、/\s\d]{0,4}[冲沖]正(?!交易|支付|付款)")
_BY_ITSELF = re.compile(rf"(?:冲销|沖銷|冲抵)[了过的]?(?:{_A_DEBT})|(?:发票|發票)已?(?:{_CALLS_OFF}|[冲沖]正)")
_BANKS_WORD = re.compile(r"[\W_]*(?:[冲沖]正|抹[账帐賬帳]|反交易)")


def without_else_called_off(text):
    """``text`` without what it says of an order, a ticket or a debt called off, each of its cells read by itself. A cell
    that begins with the bank's own word, or a text that states the 原流水号 of a payment, speaks of the payment."""
    if not text or not _ELSE_CALLED_OFF.search(text) or _ORIGINAL_NUMBER.search(text):
        return text
    return "；".join(left if not _BANKS_WORD.match(cell) and (left := _ELSE_CALLED_OFF.sub(" ", cell)) != cell and (
        _NEUTRAL.sub(" ", left).strip() or _BY_ITSELF.fullmatch(cell.strip())) else cell for cell in text.split("；"))


def speaks_of_else(text):
    """Whether a cell calls off an order, a ticket or a debt and no payment."""
    text = reversal_spelling.words(text)
    return bool(text) and _later_words() and without_else_called_off(text) != text and not reversal(text) and not offset(text)


# As these were read before v25: an earlier reading is repeated as it was.
_FORMER = (
    re.compile("|".join(word for word in REVERSAL_WORDS if word not in _REVOKE)),
    re.compile(r"(?:不可|无法|不能)\s*(?:撤销|撤銷)|(?:撤销|撤銷)\s*[-—:：（(]?\s*(?:" + "|".join(NON_TRANSACTION_REVOCATIONS) + ")"
               + r"|(?:预约|挂失|止付|圈存|冻结|签约|绑定|登记|协议|合同|额度|限额|授信)\s*已?(?:撤销|撤銷)"),
    re.compile("(?:" + "|".join(REVERSAL_WORDS + OFFSET_WORDS) + r")\s*(?:交易|操作)?\s*(?:失败|失敗|未成功|不成功|未完成|处理中|待定|待确认)"),
    re.compile(r"(?:(?:未|非|不|没有|沒有|没|沒|并未|尚未|未经|未經|未被)\s*|无|無)(?:" + "|".join(REVERSAL_WORDS + OFFSET_WORDS + REFUND_WORDS) + ")"))
_LATER_MARKS = re.compile("红冲|紅沖|反交易|reversal")


def _words(later=False):
    """What names a reversal, what revokes something else, one that failed and one denied."""
    return (_REVERSAL, _NOT_REVOKED, _FAILED, _NEGATED) if later or _later_words() else _FORMER


def _later_words():
    # v28–36 used this grammar only in ordinary tables. v37/v33 also
    # applies it while a closed profile keeps its own column roles.
    return table_structure_reading.reversal_words() or table_structure_reading.expanded_headings()


DECIDED = "decided"
CONFLICT_STATUS = "conflict"
UNDECIDED = "undecided"


# Every supported spelling contains one of these letters, including
# 红冲, 反交易 and English "reversed". Spreading and denials can delete
# characters or insert spaces but never introduce one of these letters.
# Do not retain cell contents across rows or replay versions.
_REVERSAL_LETTER = re.compile("[冲沖衝撤抹反Rr]")


def reversal(text, later=False):
    """Whether text names a reversal (F69: never a negated one, nor a row
    table_status reads as a hold or another limit action)."""
    if type(text) is str and not _REVERSAL_LETTER.search(text):
        return False
    from . import table_status
    words, not_revoked, failed, negated = _words(later)
    text = reversal_spelling.words(text, later=later)
    current = later or table_structure_reading.reversal_words()
    if current:
        text = _NON_ACTION.sub(" ", _CURRENT_DENIAL.sub(" ", text))
    elif table_structure_reading.explicit_field_evidence():
        text = _DENIAL_OF_ACTION.sub(" ", text or "")
    if later or _later_words():
        text = without_else_called_off(text)
        charge = _CURRENT_CHARGE if current else _CHARGE_OF
        text = _NO_REVERSAL.sub(" ", charge.sub(" ", _OF_REVERSALS.sub(" ", _TICKET_TAKEN_BACK.sub(" ", _SPREAD.sub(r"\1\2", text or "")))))
    text = failed.sub(" ", negated.sub(" ", text or ""))
    if table_status.action(text) in {"hold", "unclear"}:
        return False
    return any(words.search(cell) or _REVOKED.search(not_revoked.sub(" ", cell))
               for cell in text.split("；") if not _either(cell, later)) or bool(
                   (later or _later_words()) and _LATER_REVERSAL.search(_LATER_DENIED.sub(" ", text)))


def _charge_taken_back(text, later=False):
    """(the text in one spelling, without what it denies; where it names the charge for a reversal), or None."""
    said = _NEGATED.sub(" ", _NON_ACTION.sub(" ", _CURRENT_DENIAL.sub(" ", reversal_spelling.words(text, later=later))))
    found = _CURRENT_CHARGE.search(said)
    return (said, found) if found and not (reversal(text, later) or offset(text, later)) else None


def charge_of_reversal(text, later=False):
    """Whether a cell names the charge for a reversal (冲正手续费) and no reversal: it may be charged or given back."""
    if not text or ("费" not in text and "費" not in text) or not (later or _later_words()):
        return False
    if later or table_structure_reading.reversal_words():
        return _charge_taken_back(text, later) is not None
    return bool(_CHARGE_OF.search(_NEGATED.sub(" ", text))) and not reversal(text)


_A_CHARGE = re.compile("[\u4e00-\u9fff]{0,6}?(手续费|手續費|查询费|查詢費|服务费|服務費|管理费|管理費|短信费|工本费|收费|收費|费用|費用)")
_ANY_CHARGE = frozenset(("收费", "收費", "费用", "費用"))


def charge(text, current=False):
    """The charge a row is, by a cell that names it and nothing else (手续费, 转账手续费), or that a cell names after the
    word of a reversal (冲正手续费), with that word before it; None where it is neither."""
    if not text or not (current or table_structure_reading.reversal_words()) or not any(word in text for word in "费費"):
        return None
    if taken := _charge_taken_back(text, current):
        said, found = taken
        # What is given back or taken for it (退冲正手续费, 收取冲正手续费) is a payment of its own.
        kind = _A_CHARGE.search(found[0])
        return None if not kind or re.search("[退返还還收扣付缴]", said[:found.start()]) else ("back", kind[1])
    named = [found[1] for cell in text.split("；") if (found := _A_CHARGE.fullmatch(cell.strip()))]
    return ("paid", named[0]) if named and not reversal(text, current) and not offset(text, current) and not refund(text) else None


# Whose words these columns hold: the payer's, not the bank's.
_CUSTOMERS = re.compile("附言|附注|附註|附记|用途|留言|事由|客户|客戶|用户|用戶")
# What may stand beside the word where a cell says nothing but that its row is a reversal (该笔交易已冲正, 转账撤销 原流水号 0012).
_NEUTRAL = re.compile("货款|貨款|手续费|手續費|利息|工资|交易|业务|業務|消费|消費|转[账帐]|轉賬|汇款|匯款|支付|付款|收款|存款|取款|代发|代付|代收|代扣|跨行|行内|快捷|网银|柜面|柜台|柜员|银行|"
                      "系统|自动|人工|手工|手动|错[账帐]|錯賬|差错|平台|发起|处理|[当隔]日|同日|被|已经?|该|本|此|原|[的笔条]|流水|凭证|编号|序号|单号|号码?|日期|金额|标志|成功|"
                      r"[\d\W_]|(?<![a-z])(?:transaction|trans|txn|payment|transfer|of|the|ref|no|id|original|orig|auto|system)(?![a-z])|(?<=\d)[a-z]+|[a-z]+(?=\d)", re.I)


# 交易对手:某某公司，货款 冲正: the bank prints the other party before what it says of the posting.
_NAMED_FIRST = re.compile("\\s*交易对手\\s*[:：]\\s*([^，,；;:：]{1,60})\\s*[，,]\\s*")


def wording(text):
    """``text`` without the other party the bank prints before its own words."""
    return _NAMED_FIRST.sub("", text, count=1) if text and table_structure_reading.reversal_words() else text


def customers_sentence(heading, text):
    """Whether a cell of the payer's own words writes a reversal among other things (用途：归还，冲销借款): it says nothing
    certain of the row's own payment, which counts and asks; nor does a remark first read since v25. The bank's word alone (冲正, 转账撤销) says so there too."""
    if not text or not (_CUSTOMERS.search(heading) or table_structure_reading.newly_read_remark(heading)) or not (reversal(text) or offset(text)):
        return False
    words, *_rest = _words()
    left = _SPREAD.sub(r"\1\2", reversal_spelling.words(text))
    for pattern in (words, _REVOKED, _OFFSET, _LATER_REVERSAL, _LATER_OFFSET, _NEUTRAL):
        left = pattern.sub(" ", left)
    return bool(left.strip())


# A sentence about a debt, a new payment after a reversal, or a product
# bearing the word need not say that this posting reverses another one.
# The bank's own prefix (冲正-酒店房费) still names the original payment.
_OBLIGATION = re.compile(r"借款|借支|借据|贷款|押金|备用金|保证金|担保|投资款|货款|工资|诉讼|重开(?:电子)?发票")
_RETRY = re.compile(r"(?:后|重新|另行|再次|另|重)(?:重[新]?)?(?:付|支[付出]|下单|转[账帐]|[汇发])|补(?:上次|上笔|差额)|上[月次笔]|冲正器")
_CALLED_OFF = re.compile("冲销|沖銷|冲抵|冲正|沖正|撤销|撤銷")
_CHOICE = re.compile("[/／、或]")
# An order that the customer took back (客户撤单): whether this posting then returned a payment is not said.
_WITHDRAWN_ORDER = re.compile("(?:客户|客戶|用户|用戶|买家|卖家|商户|本人|持卡人)(?:申请|主动|要求|自行)?(?:撤单|撤單|撤消|撤销|撤銷)(?![销消]|退回)")
# What a bank adds beside its own word without naming the payment.
_BESIDE_THE_WORD = re.compile(r"记[账帐]|記[賬帳]|入[账帐]|[账帐]务|[賬帳]務|更正|调整|调[账帐]|差额|错误|失误|重复|红字|紅字|退款|退回|退还|返还|隔日|次日|日终|批量|联机|柜员|终端|银联|渠道|全额|部分|手机|电子|撤[销单消]|撤[銷單]|冲[正账帐销回]|[沖衝][正賬帳銷回]|ATM|POS|CRS|EPAY", re.I)
# A payment that says no more than how it was made names no purpose that a reversal could contradict.
_HOW_ONLY = re.compile(r"转[账帐]|轉[賬帳]|汇款|匯款|支付|付款|收款|交易|业务|業務|消费|消費|取款|存款|往来|跨行|行内|快捷|网银|手机|电子|银行|柜面|柜台|[\d\W_]")


def _purpose(text, *names):
    """What is left of a cell once the words every posting may bear, and the names of its parties, are taken out."""
    for name in names:
        if name:
            text = text.replace(name, " ")
    return re.sub(r"[\W_]", "", _NEUTRAL.sub(" ", _BESIDE_THE_WORD.sub(" ", text)))


def other_purpose(back, original, shared=False):
    """Whether a reversal names, after the bank's word, something else than the payment before it says of itself
    (冲正-酒店房费 after 货款): the bank then does not say that this payment came back. A payment that says nothing, one
    number on both rows and the number of the original in the text leave no such doubt. ``shared``: that number stands on
    another payment too (a batch, a counter of the day) and names none of them."""
    said, paid = back.get("said") or "", original.get("said") or ""
    across = "strange" in back  # A fact of the whole case: no statement is being read there, and its rows were.
    if not _HOW_ONLY.sub("", paid) or not (across or table_structure_reading.reversal_words()) or back.get("original_number") or not shared and _one_number(back, original):
        return False
    names = {row.get("counter_name") for row in (back, original)}
    for cell in reversal_spelling.words(said, later=across).split("；"):
        if (head := _BANKS_WORD.match(cell)) and (rest := _purpose(cell[head.end():], *names)):
            whole = re.sub(r"[\W_]", "", cell[head.end():]).casefold()
            own = re.sub(r"[\W_]", "", paid).casefold()
            return not (rest.casefold() in own or whole in own or any(
                (left := _purpose(part, *names)) and (left.casefold() in whole or left.casefold() in rest.casefold()) for part in paid.split("；")))
    return False


def withdrawn_order(text):
    return bool(_WITHDRAWN_ORDER.search(text))


def of_a_debt(text):
    """Whether a cell speaks of a debt called off (冲销借款): by itself no reversal of a payment, yet a number may prove it one."""
    return bool(text and _OBLIGATION.search(text) and _CALLED_OFF.search(text) and _ELSE_CALLED_OFF.search(text)
                and not _ORIGINAL_NUMBER.search(text) and not (reversal(text) or offset(text)))


def uncertain_word(heading, text):
    """A mixed label or a mention is only a reason to ask, never a direction or an instruction to cancel."""
    if not table_structure_reading.reversal_words() or not text or not _REVERSAL_LETTER.search(text):
        return False
    text = reversal_spelling.words(text)
    if withdrawn_order(text) or of_a_debt(text):
        return True
    if _CHOICE.search(text):
        parts = [part for part in _CHOICE.split(text) if part.strip()]
        actions = [reversal(part) or offset(part) for part in parts]
        if any(actions) and not all(actions) and (heading in KIND_HEADINGS or _either(text)
                or any(not action and refund(part) for part, action in zip(parts, actions))):
            return True
    if not (_RETRY.search(text) or not _BANKS_WORD.match(text) and _OBLIGATION.search(text) and not original_number(text)):
        return False
    return (reversal(text) or offset(text)) and not customers_sentence(heading, text)


def denies_reversal(text):
    """Whether a cell says that its row is no reversal (未冲正, 非冲正) and nothing else of one."""
    text = reversal_spelling.words(text)
    if table_structure_reading.reversal_words():
        return bool(_CURRENT_DENIAL.search(text)) and not (reversal(text) or offset(text))
    denied = _DENIED_REVERSAL.search(text) or (table_structure_reading.explicit_field_evidence() and _DENIAL_OF_ACTION.search(text))
    return bool(denied) and not reversal(text)


def offset(text, later=False):
    """Whether text says 冲账, which names a reversal only where its original is proven (_reversal_pairs)."""
    if type(text) is str and "冲" not in text and "沖" not in text and "衝" not in text:
        return False
    from . import table_status
    _reversal, _not_revoked, failed, negated = _words(later)
    text = reversal_spelling.words(text, later=later)
    if later or table_structure_reading.reversal_words():
        text = _CURRENT_CHARGE.sub(" ", _NON_ACTION.sub(" ", _CURRENT_DENIAL.sub(" ", text)))
    if later or _later_words():
        text = without_else_called_off(text)
    text = failed.sub(" ", negated.sub(" ", text or ""))
    return bool(_OFFSET.search(text) or (later or _later_words()) and _LATER_OFFSET.search(_LATER_DENIED.sub(" ", text))) and table_status.action(text) not in {"hold", "unclear"}


def _read_now(fact):
    """Whether the rulings of 2027-01-02 hold for a row: a statement is read by them, or it is a fact of the whole case
    (``strange``), where no statement is being read."""
    return table_structure_reading.reversal_words() or "strange" in fact


def _says(fact):
    """Whether a row says that it reverses another, or may (冲账)."""
    return bool(fact.get("reversal") or fact.get("offset"))


def kind_text(cell):
    """A cell of the bank's own kind of posting without a reversal that is one of the kinds it lists beside
    others (平台发起冲正/联机批交易): the label stands on postings of either kind."""
    parts = re.split("[/／、或]", cell)
    others = [part for part in parts if part.strip() and not reversal(part)]
    return "/".join(others) if len(parts) > 1 and others else cell


def _either(cell, later=False):
    """Whether a cell names two kinds of posting, a reversal or another."""
    parts = [_TAG.sub("", part) for part in cell.split("/")]
    named = [part for part in parts if _words(later)[0].search(part) or _REVOKED.search(part)]
    return (len(parts) > 1 and bool(named) and all(re.search(r"[\u4e00-\u9fff]{4}", part) for part in named)
            and any(part not in named and _KIND_ELSE.search(part) for part in parts))


def refund(text):
    return bool(_REFUND.search(_REFUND_REVOKED.sub(" ", _words()[3].sub(" ", reversal_spelling.words(text)))))


def came_back(text):
    """Whether text says that money came back, and nothing that a refund paid out says as well (退货付款, 付退款)."""
    return refund(text) and not _PAID_OUT.search(text)


def original_number(text):
    """The original's issued number a reversal's text states, or ""."""
    found = _ORIGINAL_NUMBER.search(text or "") or _later_words() and _LATER_ORIGINAL_NUMBER.search(text or "") or None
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


def mark_heading(name):
    """Whether a heading asks for a mark of reversals: 是否冲正, 冲正标志, 撤销状态, 是否已冲正."""
    name = reversal_spelling.words(name)
    if not _later_words() and _LATER_MARKS.search(name):
        return False
    if name in REVERSAL_MARK_HEADINGS:
        return True
    found = _MARK_HEADING.fullmatch(name)
    return bool(found and (found[1] or found[3]))


def marked(heading, value):
    """What a cell under such a heading says of its row: "reversal", that it takes another back; "reversed", that it
    was itself taken back (已冲正, or 是 under 是否撤销); None for 正常, 否, 0, a blank and all else."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or "")).lower()
    heading, text = reversal_spelling.words(heading), reversal_spelling.read(text)
    if text in REVERSAL_MARK_VALUES and (text != "true" or _later_words()) or _MARK_REVERSAL.fullmatch(text):
        return "reversal" if heading in REVERSAL_MARK_HEADINGS else "reversed"
    return "reversed" if _MARK_REVERSED.fullmatch(text) else None


def numbered(value):
    """Whether a cell of a reversal mark writes a yes that says nothing of which row of the two it stands on: 1, √."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or "")).lower().lstrip("'")
    return bool(re.fullmatch(r"0*1(?:\.0+)?|[√✓✔]", text))


def _tell_numbered(facts, majorities):
    """The facts, a row marked 1 under 冲正标志 told apart with the one row it can belong to (ruling of 2026-12-29).

    The heading says what the mark is about, not whether 1 stands on the reversal or on the payment taken back. So the
    other row must be proven: the amount, moved the other way or with the other sign, the same counterparty or number,
    of one day or the next, and exactly one such row either way. The later of the two is the reversal. How many rows
    write 1 decides nothing; where every row of the table writes it, it tells no row apart. A 1 may as well mean
    normal: so a word or an issued number must tie the two rows, and every row of the table that writes 1 must have such
    a partner, or none of them leaves the count (review of 2026-12-29). An unproven row keeps ``numbered``: it counts
    and is asked about (_unmatched_marks)."""
    marked = [fact for fact in facts if fact.get("numbered")]
    if not marked:
        return facts
    telling = {(fact["path"], fact["header"]) for fact in facts if not fact.get("numbered")}
    books = defaultdict(list)
    for fact in facts:
        if _pairable(fact) and fact["amount"] and Decimal(fact["amount"]):
            books[_book(fact), fact["amount"]].append(fact)

    def against(fact, other):
        """Whether one of the two gives back what the other moved: 出 and 进, or 出 and 出 with a minus; not 出 and 进 with a minus."""
        ways = [(_read(item, majorities), item["sign"]) for item in (fact, other)]
        if any(item["column"] or item["held"] for item in (fact, other)):
            return ways[0][0] != ways[1][0]  # The sign is read in the way already.
        if ways[0][0] == ways[1][0]:
            return ways[0][1] != ways[1][1]
        return ways[0][1] == ways[1][1] or ("out", "-") in ways

    def partners(fact):
        found = []
        for other in books[_book(fact), fact["amount"]]:
            if (other is not fact and against(fact, other)
                    and abs(_days(fact, other)) <= 1 and (_same_party(fact, other) or _one_number(fact, other))):
                found.append(other)
        return found
    pairs, alone = defaultdict(list), set()
    for fact in marked:
        if (table := (fact["path"], fact["header"])) not in telling:
            continue
        found = partners(fact) if _pairable(fact) else []
        if (len(found) == 1 and [item for item in partners(found[0]) if item.get("numbered")] == [fact]
                and (_says(fact) or _says(found[0]) or _one_number(fact, found[0]) or any(
                    one["original_number"] and one["original_number"] == two["number"] for one, two in ((fact, found[0]), (found[0], fact))))):
            pairs[table].append((fact, found[0]))
        else:
            alone.add(table)
    told = {}
    for table, found in pairs.items():
        for pair in found if table not in alone else ():
            if not any(map(_says, pair)):  # A word tells its rows by itself.
                first, last = sorted(pair, key=_order)
                told[id(first)], told[id(last)] = {"reversed": True, "numbered": False}, {"reversal": True, "marked": True, "numbered": False}
    return [{**fact, **told[id(fact)]} if id(fact) in told else fact for fact in facts]


def silent_heading(name):
    """What a column no reading takes tells of its rows: "mark" (冲正标志), "either" (冲补标志), "success"
    (success_flag), "original" (原交易流水号), else None."""
    name = reversal_spelling.words(name)
    return ("mark" if mark_heading(name) else "either" if _EITHER_MARK_HEADING.fullmatch(name) else
            "success" if _SUCCESS_FLAG.fullmatch(name) else "original" if _ORIGINAL_NUMBER_HEADING.fullmatch(name) else None)


def silent_notes(kind, heading, rows):
    """{row: why it is asked about} of such a column. ``rows``: (row, cell, own number) of each payment.

    A code of a mark column (1, X7) is not explained by the table, so it takes nothing out. Where one value alone is
    written, the table is told once, and not at all where it is 0, N or 否, which marks nothing; where they differ, each row with a rarer one. A number of an original that is
    another payment's here asks about both."""
    rows = [(row, re.sub(r"\s+", "", unicodedata.normalize("NFKC", cell or "")).lower(), number) for row, cell, number in rows]
    notes = {}
    if kind == "original":
        bearing = defaultdict(list)
        for row, _cell, number in rows:
            if not placeholder_number(number):
                bearing[re.sub(r"\s+", "", unicodedata.normalize("NFKC", number)).lower()].append(row)
        for row, cell, number in rows:
            others = [other for other in bearing.get(cell, ()) if other != row] if cell and not placeholder_number(cell) else ()
            if others and row not in bearing[cell]:
                notes.setdefault(row, ORIGINAL_NAMED.format(heading, f"第 {others[0]} 行"))
                for other in others:
                    notes.setdefault(other, NAMED_AS_ORIGINAL.format(f"第 {row} 行", heading))
        return notes
    if kind == "either":
        notes.update((row, EITHER_MARK.format(heading, cell)) for row, cell, _number in rows
                     if cell in REVERSAL_MARK_VALUES or re.search("冲|沖|补|補", cell) and not _DENIED_EITHER.match(cell))
    cells = [(row, "0" if kind != "success" and _NO_MARK.fullmatch(cell) else cell) for row, cell, _number in rows]
    codes = Counter(cell for _row, cell in cells if cell == "0" or _MARK_CODE.fullmatch(cell) and cell not in _ANSWERS)
    if len(codes) == 1:
        if "0" not in codes or kind == "success":
            notes.setdefault(next(row for row, cell in cells if cell in codes), ONE_CODE.format(heading, *codes))
    elif codes:
        most = codes.most_common(2)
        usual = "0" if kind == "mark" and "0" in codes and any(numbered(cell) for cell in codes) or any(kind != "success" and _SAYS_NO.fullmatch(cell) for _row, cell, _number in rows) else (
            most[0][0] if most[0][1] > most[1][1] else None)
        for (row, cell), (_row, written, _number) in zip(cells, rows):
            if cell in codes and cell != usual:
                notes.setdefault(row, RARER_CODE.format(heading, written))
    return notes


def action(text):
    """The card account's direction an action word states, or None."""
    outs = set(_ACTION_OUT.findall(text or ""))
    ins = set(_ACTION_IN.findall(text or ""))
    if outs and ins:
        # A return or refund of a purchase (消费退款) moves money back in.
        return "in" if outs == {"消费"} and ins - {"还款"} else None
    if outs and _GIVEN_BACK.search(text) and set(_ACTION_OUT.findall(_INSTALMENT_CHARGE.sub("", text))) <= _CHARGES:
        return "in"
    return "in" if ins else "out" if outs else None


def charged(text):
    """Whether the wording names an instalment or a charge, which a card's bill often writes the other way round: a
    purchase taken off the bill to be paid by instalments, a fee given back."""
    return bool(set(_ACTION_OUT.findall(text or "")) & {"分期", *_CHARGES})


def spending(text):
    """Classify the posting wording. An adjustment retains its literal label
    for review only. It is neither spending nor evidence of a direction."""
    text = text or ""
    if reversal(text) or "退" in text or _SPENDING.search(text) and _NOT_SPENT.search(text):
        return None
    if _SPENDING.search(text):
        return "spend"
    if _INTEREST.search(text):
        return "interest"
    return reversal_spelling.adjustment(text) if text and table_structure_reading.reversal_words() else None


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


def kind_states_way(cells):
    """Whether the class names the direction itself (支出, 转入, 汇出, 取款, 存款). A purchase, a fee, wages or a refund
    does not: who holds the account decides it (a company's 代发工资 is paid; ruling of 2026-12-29)."""
    return any(_KIND_WAY.fullmatch(re.sub(r"\s+", "", cell)) for cell in cells)


def kind_way(cells):
    """The direction the bank's own class of a posting states by itself, or None."""
    ways = {way for cell in cells for way, words in (("out", _KIND_PAID), ("in", _KIND_RECEIVED))
            if words.fullmatch(re.sub(r"\s+", "", cell))}
    return ways.pop() if len(ways) == 1 else None


def _stated(text):
    """The text without what it says is not in the table (不含信用卡交易)."""
    return _NOT_HERE.sub("", text)


def _without_holder(cells):
    """The cells without the name of a company that holds the account: 户名：某小额贷款有限公司 says nothing of the balance."""
    kept, label = [], False
    for text in cells:
        flat = re.sub(r"\s+", "", text) if isinstance(text, str) else ""
        if not (_COMPANY_HOLDS.fullmatch(flat) or label and _COMPANY.fullmatch(flat)):
            kept.append(text)
        label = bool(_HOLDER_LABEL.fullmatch(flat)) if flat else label
    return kept


def balance_kind(cells):
    """What the header or preamble says the balances are: "held", "owed", "unclear" or None. Only a deposit no
    word speaks against is "held": whatever names a debt, wherever it stands (代扣贷款账户), leaves it "unclear"."""
    if table_structure_reading.payment_time_first():
        cells = _without_holder(cells)
    texts = [_BANK_NAME.sub("", _stated(text)) for text in cells if isinstance(text, str) and text]
    held = any(_HELD_TABLE.search(_PAID_BY.sub("", _PAID_FROM.sub("", text))) for text in texts)
    owed = any(_OWED_TABLE.search(_PAID_BY.sub("", text)) for text in texts)
    if owed and not held:
        return "owed"
    return "unclear" if any(_DEBT.search(text) for text in texts) else "held" if held else None


def repayment_only(text):
    """还款 alone: a card repayment, or a debit account's payment to its card."""
    return set(_ACTION_IN.findall(text or "")) == {"还款"} and not _ACTION_OUT.search(text or "")


_CARD_NAME = r"(?:\d{4}年(?:\d{1,2}月)?|[^，,。；;：:]{0,12}(?:银行|信用社|农商行))?(?:个人|客户|持卡人|本人)?(?:信用卡|贷记卡)"
_CARD_TITLE = re.compile(
    _CARD_NAME + r"(?:账户|帐户|人民币|个人|电子|本期|当期|历史|月度|消费|交易){0,3}(?:对账单|对帐单|账单|帐单|明细表?|流水|清单|记录){1,2}")
_BRACKETED = re.compile(r"[（(\[【〔][^（）()\[\]【】〔〕]*[)）\]】〕]")

# The issuer can be part of the destination in 转出至某银行信用卡账单.
_FUNDING = re.compile(r"(?:还款|扣款|付款|代扣|绑定|关联)(?:来源|资金|储蓄|银行|借记卡)?(?:[账帐]户|[账帐]号|卡号|卡|户)"
                      r"|(?:信用|贷记)卡(?:还款|扣款|代扣)$"
                      r"|(?:还款?|代扣|扣款|偿还|支付|付款|转出|转至|划出|绑定|关联)(?:至|给|到|向)?" + _CARD_NAME)
_OTHER_CARD = re.compile(r"对[方手端]|交易对手|收款[方人]|付款[方人]|是否信用卡|开户机构")

# A card type or a list of repayments can identify the card for F53 without
# naming a complete bill for two-sided proof (names_card). A transfer from
# another account, or a bare mention of repayment, does neither.
_CARD_ACCOUNT = re.compile(
    _CARD_NAME + r"(?:[账帐]户|还款明细表?|还款记录)?"
    r"|(?:本方)?(?:[账帐]户类型|卡种|卡片类型):?(?:信用卡|贷记卡)"
    r"|准贷记卡(?:对[账帐]单|[账帐]单|交易明细)")
_BILL_FIELD = re.compile(r"(?:账单日|到期还款日|本期应还|最低还款)(?:金额|额)?(?=$|[:\d])")
_BILL_SUFFIX = re.compile(r"(?:查询结果|第\d+页|\d{4}年(?:\d{1,2}月)?|币种:?[A-Za-z元人民币]+)")


def statement_titles(cells):
    """Keep only declarations about this book as F53 evidence in v32.

    A bill may name its funding account in parentheses. The title outside
    those parentheses must still identify the bill or the card itself.
    """
    found = []
    for text in cells:
        if not isinstance(text, str) or not text:
            continue
        compact = "".join(unicodedata.normalize("NFKC", text).split())
        title = _BRACKETED.sub("", compact)
        if field := _BILL_FIELD.match(title):
            # A bill date may also describe the account used to pay it.
            found.append(field[0])
        elif _OTHER_CARD.search(title) or _FUNDING.search(title):
            continue
        elif _CARD_TITLE.fullmatch(title):
            found.append(title)
        elif _FUNDING.search(compact) or _OTHER_CARD.search(compact):
            continue
        elif _CARD_ACCOUNT.fullmatch(title):
            found.append(title)
        elif (bill := _CARD_TITLE.match(title)) and (
                _BILL_SUFFIX.fullmatch(title[bill.end():]) or _BILL_FIELD.match(title[bill.end():])):
            found.append(title)
        elif any(marker in compact for marker in CARD_MARKERS):
            # Preserve deposit and loan evidence without calling a payment
            # from that account an action on a credit statement.
            if held := _HELD_TABLE.search(title):
                found.append(held[0])
            elif "贷款" in title:
                found.append("贷款")
        else:
            found.append(text)
    return found


def card_ledger(cells):
    """Whether header or preamble cells mark a credit card or other liability ledger."""
    texts = [_stated(text) for text in cells if isinstance(text, str) and text]
    if any(marker in text for text in texts for marker in CARD_MARKERS):
        return True
    return (any(name in text for text in texts for name in CARD_LAST4)
            and any(name in text for text in texts for name in CARD_POSTING_DATE))


def names_card(cells):
    """Whether a whole cell above the header titles the table itself as a credit card's bill (信用卡账单, 合成银行信用卡交易明细).
    A card that the account pays, a card centre that opened it, a loan and a column about a card title nothing."""
    return balance_kind(cells) == "owed" and any(_CARD_TITLE.fullmatch("".join(_BRACKETED.sub("", unicodedata.normalize("NFKC", text)).split()))
                                                 for text in cells if isinstance(text, str) and text)


# F6: flag writings whose meaning is unique.
FLAG_IN = frozenset(("存", "存款", "汇入", "来账", "+"))
FLAG_OUT = frozenset(("取", "汇出", "往账", "-"))
# Two words that mean in and out only as a pair (来, 去): each says which way the money went where the whole flag
# column writes both and nothing else. Alone, or beside a third word, neither does.
WORD_PAIRS = (("来", "去"), ("来", "往"), ("来款", "去款"), ("来款", "往款"), ("来账", "去账"), ("流入", "流出"), ("划入", "划出"),
              ("拨入", "拨出"), ("进款", "出款"), ("进方", "出方"), ("入方", "出方"), ("收到", "付出"), ("收到", "支付"), ("收进", "付出"),
              ("进来", "出去"))
# What the balance does (增, 减): in and out on an account that holds money, the other way round on one that owes.
RISES = (("增", "减"), ("增加", "减少"), ("增", "減"), ("增加", "減少"))


def word_pair(values, rises=False):
    """{word: its direction} where a flag column writes the two words of one pair and, blanks apart, nothing else.
    ``rises``: also what the balance does, for a table that nothing calls a debt."""
    found = set()
    for value in values:
        if value := letter_code(value).replace("帐", "账"):
            found.add(value)
            if len(found) > 2:
                return {}
    return next((dict(zip(pair, ("in", "out"))) for pair in (*WORD_PAIRS, *(RISES if rises else ())) if found == set(pair)), {})


STATED_CONVENTION = "收付标志的含义由用户指定"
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
# The written flag counts all the same, with this question (user ruling of 2026-12-24).
TURNED_BOOKS = frozenset(("reversed", "reversed_beside"))
TABLE_REASONS = UNPROVED_REASON, APART_REASON, REPAID_REASON, CARD_WORD_REASON  # one question for a table read by its signs or words
BESIDE_REASON = ("同一张表另一本账的余额证明收付标志写反了，本账余额也只按相反方向接得上，已按相反方向计入；"
                 "原表没有写明本账是存款还是欠款，若是欠款账则应照标志计入")
BOOK_DOUBT_REASON = "本账户整本的余额变动与原表写明的收付相反，看不出是存款账还是欠款账，已按原表写明的收付计入"
ROWS_DOUBT_REASON = "本账户有多行的余额变动与原表写明的收付相反，可能漏导了流水，已按原表写明的收付计入"
UNREACHED = "unreached_direction"
# In a counted row's details: the source row of its member whose question decides this row's direction as well.
DIRECTION_ASKED_BY = "direction_asked_by"
UNREACHED_REASON = "这一列的表头没有写明是收付标志，凭余额变动认出"
EDGE_REASON = "本表没有写明收付方向，本行是收是付余额不能证明（余额也可能印在本行之前），已按本表其余各行的读法计入"
EITHER_WAY_REASON = "本表没有写明收付方向，也看不出各行的先后；余额印在本行之后或印在本行之前都对得上，两种读法的收付相反"
ALONE_AGAINST = 10  # More rows of one book that their balances deny say that the export leaves rows out.
TURNED_DOUBT_REASON = "本行余额变动的金额相符，方向却与原表写明的收付相反，已按余额变动的方向计入"
ROW_DOUBT_REASON = "本行余额变动的金额相符，方向却与原表写明的收付相反，已按原表写明的收付计入"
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
_COMPANY = re.compile("[一-龥()（）]{2,40}公司")
_HOLDER_LABEL = re.compile("(?:本方)?(?:[账帐]户|客户|单位|公司|存款人)?(?:户名|名称|全称)[:：]?")
_COMPANY_HOLDS = re.compile(f"(?:{_HOLDER_LABEL.pattern[:-1]}){_COMPANY.pattern}")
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
# A bank's own code beside the word it stands for (0-借, 01:贷, D借, 贷-1).
_FLAG_CODED = re.compile(r"(?P<code>[0-9A-Z]{1,3})(?P<mark>[-_:：.．、|~—–/]*)(?P<word>\D+)|(?P<word2>\D+?)(?P<mark2>[-_:：.．、|~—–/]*)(?P<code2>[0-9A-Z]{1,3})", re.I)


# The export flags I and O: in and out where a column writes both and nothing else (paired_letters).
LETTERS = {"i": "in", "o": "out"}
LETTER_BREAK_NOTE = "收付标志 I、O 与余额链不符，方向按余额计，待核"


def paired_letters(values):
    """Whether a flag column writes I and O and, blanks apart, nothing else."""
    found = set()
    for value in values:
        if value := letter_code(value):
            found.add(value)
            if value not in LETTERS:
                return False
    return found == set(LETTERS)


# In an unexplained pair J is 借 in pinyin and D is 贷. A printed key belongs to its own column.
PINYIN_LETTERS = {"j": "out", "d": "in"}
# The code of such a flag, apart from a J or D of any other column. Beside a C as well D may be either: "djc" means nothing.
PINYIN_CODES = {f"dj:{letter}": way for letter, way in PINYIN_LETTERS.items()} | dict.fromkeys(("djc:d", "djc:j"))


def pinyin_letters(values, company=None):
    """The code under which a flag column's D and J are read: "dj" where it writes both, whatever else it writes; "djc",
    which means nothing, beside a C; LONE_LETTER where only one of them is written: then the table's own balances say what
    it means, or its rows wait. None where D is debit, beside a C or CR of its own column.

    Until v26 a lone letter was read by the other tables of its file: with J beside a D there (``company`` "pair"), as
    nothing where the file used D both ways ("both"), and D as debit otherwise."""
    from .table_structure_reading import words_beside
    codes = {letter_code(value) for value in values}
    found = codes & {"d", "j", "c"}
    if words_beside():
        if len(found) == 1 and "c" not in found:
            return None if found == {"d"} and codes & CREDIT_CODES else LONE_LETTER
        company = None
    if "j" in found:
        return "djc" if "c" in found else "dj" if "d" in found or company else None
    return {"pair": "dj", "both": "djc"}.get(company) if found == {"d"} else None


# A D beside one of these in its own column is debit.
CREDIT_CODES = frozenset(("cr", "credit"))
# Begins the code of a D or J that stands alone; the table it stands in follows, so that no table lends it to another.
LONE_LETTER = "one"


_D, _J = r"(?<![a-z])d(?![a-z])", r"(?<![a-z])j(?![a-z])"
_D_IS_DEBIT = re.compile(rf"(?:{_D}|(?<![a-z])(?:dr|debit)(?![a-z])).*(?:(?<![a-z])(?:c|cr|credit)(?![a-z]))|(?<![a-z])c.*/.*(?:{_D}|(?<![a-z])(?:dr|debit)(?![a-z]))|^(?:dc|drcr)", re.I)
_D_BESIDE_J = re.compile(rf"{_D}.*{_J}|{_J}.*{_D}", re.I)


def letter_explained(heading):
    """How a heading that names both codes has D and J read: "debit" where D stands beside C (D:借|C:贷, Debit/Credit),
    "dj" where it stands beside J, else None."""
    text = unicodedata.normalize("NFKC", heading)
    if _D_BESIDE_J.search(text):
        return None if re.search(rf"{_D}\W*[借付出支]|{_J}\W*[贷收进入]", text, re.I) else "dj"
    return "debit" if _D_IS_DEBIT.search(text) and not re.search(rf"{_D}\W*[贷收进入]", text, re.I) else None


def lone_default(code):
    """The direction an unproved D or J counts in, with one question for its table: as beside its other letter elsewhere in
    the file ("pair"), else D as debit. A J alone in its file waits, and so does a D the file uses both ways ("both")."""
    found = re.search(r"\|(pair|both|debit):([dj])$", code or "")
    return found and (PINYIN_LETTERS[found[2]] if found[1] == "pair" else "out" if found.groups() == ("debit", "d") else None)


def lone_letter(code):
    """Whether this code is that of a D or J that stands alone in its table."""
    return bool(code) and code.startswith(LONE_LETTER + "|")


_FLAG_HEADING = re.compile(r"借贷|收付|收支|进出|出入|存取|方向|标[志识记]|^(?:dc|cd|jd|dr|cr)|flag|sign|direct", re.I)
# What the other members of an archive say of D and J (``pinyin_facts``) while one of them is read.
PINYIN_ELSEWHERE = ContextVar("pinyin_elsewhere", default=frozenset())


# What a page's foot writes, over as many columns as it likes.
_A_FOOT = re.compile(r"(?:制表|制单|填表|打印|复核|审核|经办|主管|记账|签[字名章]|盖章)(?:人员?|员|者)?[:：]?$|以下空?白?$|(?:本页|本月|本日)?[小合总]计|承前|过次|[上本]期余额|期[初末]")
_DATA_CELL = re.compile(r"\d{8}|\d[-/:.]\d")
_MAY_NAME_DIRECTION = re.compile(r"[借贷收付支进出入存取]|方向|标[志识记]|dc|cd|jd|dr|cr|debit|credit|flag|sign|direct|type|类", re.I)


def pinyin_facts(sheets, directs, heads_table, doubts=None, *, declared=None):
    """What the direction columns of these tables write: "pair" where one has D and J and no C, "debit" where one has C
    and no J, "lone" where one has only D or only J. ``directs`` tells whether a heading names the direction, ``heads_table`` whether a row is
    the heading row of a table. A column with its own printed key neither supplies nor borrows a file convention.
    Earlier readers pass no ``declared`` and keep their original column scan."""
    facts = set()

    def ended(number, index, letters, before):
        """The end of a column. Where a row that may head another table (甲, 乙, blank, 类别) or be a page's foot parts it, D and J
        are one pair only if each part writes both, and other letters only if every part writes some: else ``doubts``."""
        parts = [*before.pop(index, ()), letters]
        if len(parts) > 1 and any(parts) and not all({"d", "j"} <= part if any("j" in one for one in parts) else part for part in parts):
            if doubts is not None:
                doubts.add((number, index))
            return
        closed(set().union(*parts))

    def closed(letters):
        if letters:
            facts.add("lone" if len(letters) == 1 and "c" not in letters else "pair" if "c" not in letters
                      else "debit" if "j" not in letters else "")

    letters_of = dict(zip("DJCdjcＤＪＣ", "djcdjcdjc"))

    def letter(cell):
        return isinstance(cell, str) and cell and (letters_of.get(cell) or len(cell) <= 3 and letters_of.get(cell.strip())) or None

    def data_columns(row):
        return frozenset(index for index, cell in enumerate(row or ()) if cell is not None and (
            not isinstance(cell, str) or _DATA_CELL.search(cell)))

    def unknown_heads(rows, at, row, texts, layout):
        """Whether words nobody knows as headings (甲, 乙, 丙, 类别) head a further table: they stand over every cell of the
        next row, or its accounts, days and sums stand in other columns than before. A page's foot (制表人, 张三) does not."""
        if len(texts) < 4 or len(set(texts)) < len(texts) or any(map(_A_FOOT.match, texts)) or any(
                len(text) > 60 or re.search(r"\d", text) or letter(text) or not re.search(r"[^\W\d_]", text) for text in texts):
            return False
        below = next((line for line in rows[at + 1:at + 9] if data_columns(line)), None)
        return below is not None and (data_columns(below) != layout and not data_columns(below) <= layout or all(
            index < len(row) and row[index] for index, cell in enumerate(below) if cell not in (None, "")))

    for number, rows in enumerate(sheets):
        rows = rows if isinstance(rows, (list, tuple)) else list(rows)
        columns = sorted({index for row in rows for index, cell in enumerate(row or ()) if letter(cell)})
        if not columns:
            continue
        # The columns whose heading names the direction, the letters found under it, and the last heading row.
        heads, found, headed, layout, before, written = set(), defaultdict(set), False, frozenset(), {}, set()
        for at, row in enumerate(rows):
            if not row:
                continue
            texts = [cell for cell in row if isinstance(cell, str) and cell and not cell.isspace()]
            # A row with an account, a day or a sum is one of the table.
            data = data_columns(row)
            if not data and texts:
                heading = heads_table(row) or unknown_heads(rows, at, row, texts, layout)
                if heading:
                    named = {index for index, cell in enumerate(row) if isinstance(cell, str) and cell and directs(cell)}
                    # A heading in two or three rows (借贷标志 over D/J or Type) names it in an upper one.
                    if named or not headed:
                        for index in heads:
                            ended(number, index, found[index], before)
                        found.clear()
                        written.clear()
                        heads = {i for i in named if not declared or declared(row[i]) is None}
                    headed = True
                    continue
            if data:
                headed, layout = False, data
            for index in columns:
                if index >= len(row) or not isinstance(cell := row[index], str) or not cell:
                    continue
                if data and index in heads:
                    written.add(index)
                if code := letter(cell):
                    if data and index in heads:
                        found[index].add(code)
                elif (not data and len(texts) > 1 and index in heads and index in written and not directs(cell) and re.search(r"[^\W\d_]", cell)
                        and not any(map(_A_FOOT.match, texts))):
                    before.setdefault(index, []).append(found.pop(index, set()))
                    written.discard(index)
                elif (not declared or not data) and len(cell) <= 60 and _MAY_NAME_DIRECTION.search(cell) and directs(cell):
                    # Its heading in a row that is not known as one.
                    ended(number, index, found.pop(index, set()), before)
                    if declared and declared(cell) is not None:
                        heads.discard(index)
                    else:
                        heads.add(index)
        for index in heads:
            ended(number, index, found[index], before)
    return frozenset(facts - {""})


def pinyin_company(facts):
    """How the tables beside a column that writes only D or only J use the letters."""
    return ("both" if "debit" in facts else "pair") if "pair" in facts else None


# A suspicious-transaction report writes 资金收付标志 as 01 received, 02 paid: 《银行业金融机构反洗钱现场检查数据接口规范
# （试行）》, table 15 (tb_sus_report), field TSDR「01：收；02：付」. Told by its heading beside the other fields of that table.
REPORT_CODES = {"01": "in", "02": "out"}
REPORT_FLAG = "资金收付标志"
REPORT_FIELDS = frozenset({"交易金额折人民币", "交易金额折美元", "涉外收支交易分类与代码"})


def report_codes(values):
    """Whether a flag column writes 01 and 02 as that report does, and, blanks apart, nothing else."""
    found = {value for value in map(letter_code, values) if value}
    return bool(found) and found <= set(REPORT_CODES)


def turns_report_codes(rows):
    """Whether the notes among these rows may say of 01 or 02 anything but received and paid.

    What says 01 received and 02 paid is taken out, and so are dates and the number of a page, a teller or an
    attachment. A code still standing there then speaks against it: in a note whatever stands beside it, in a row that
    writes an amount or a number of its own only within a cell of words or beside a word that names a side."""
    def left(text):
        text = _TWO_SIDED.sub(" ", unicodedata.normalize("NFKC", text))
        return _NUMBERED.sub(" ", _CODES_RIGHT.sub(" ", _DATED.sub(" ", text)))
    for cells in rows:
        rest = left(" ".join(cells))
        if _CODE.search(rest) and ("收付标志" in "".join(cells) or not any(_FIGURE.fullmatch(cell.strip()) for cell in cells) or _ANY_SIDE.search(_NO_SIDES.sub(" ", rest))
                                   or any(_CODE.search(left(cell)) for cell in cells if re.search(r"[^\W\d_]", cell))):
            return True
        # A single figure is a code only beside nothing but a side (1-付), or where 1 and 2 are both given a meaning.
        if _FIGURE_TURNED.search(rest) or {found[1] for found in _FIGURE_MEANS.finditer(rest)} == {"1", "2"}:
            return True
    return False


def letter_code(value):
    """A flag as a code: without spaces, small and in half width."""
    return unicodedata.normalize("NFKC", re.sub(r"\s+", "", value or "")).lower()


_LETTER = r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9类型])"
_SAID_IN = (r"(?:收入|收款|转入|汇入|存入|流入|入账|到账|来账|贷方|收方|进账|增加|(?<![A-Za-z])(?:in(?:come|flow)?|credit|cr?)(?![A-Za-z])|[收进贷入存])")
_SAID_OUT = (r"(?:支出|支付|付款|转出|汇出|支取|流出|出账|扣款|往账|借方|付方|减少|(?<![A-Za-z])(?:out(?:flow)?|debit|dr?)(?![A-Za-z])|[支付借出扣取])")
_SAYS = r"[\s\-:=(\"'“”]*(?:分别)?(?:表示|代表|为|是)?[\s\-:=(\"'“”]*"
_LETTERS_FIRST = re.compile(rf"{_LETTER % 'I'}[\s、,/]*{_LETTER % 'O'}{_SAYS}{_SAID_IN}[\s、,/]*{_SAID_OUT}"
                            rf"|{_LETTER % 'I'}{_SAYS}{_SAID_IN}|{_LETTER % 'O'}{_SAYS}{_SAID_OUT}", re.I)
_WORDS_FIRST = re.compile(rf"{_SAID_IN}[\s\-:=(]*{_LETTER % 'I'}|{_SAID_OUT}[\s\-:=(]*{_LETTER % 'O'}", re.I)
_ANY_LETTER, _ANY_SIDE = re.compile(_LETTER % "[IO]", re.I), re.compile(f"{_SAID_IN}|{_SAID_OUT}", re.I)
_LINK = r"(?:\s|[\-:=.、—–~>)\]】\"'“”]|分别|表示|代表|为|是|指)*(?:资金|款项)?"
# Nothing but the side: 收费, 付息 and 转入他行 say something else.
_WHOLE = r"(?:[款到方出入类项]|资金|金额)*(?![^\W\d_])"
_CODES_RIGHT = re.compile(rf"(?<![\d.])[(\[【]?0?1\s*[、,/和及]\s*0?2(?!\d){_LINK}{_SAID_IN}\s*[、,/和及]\s*{_SAID_OUT}{_WHOLE}"
                          rf"|(?<![\d.])[(\[【]?0?1(?!\d){_LINK}{_SAID_IN}{_WHOLE}|(?<![\d.])[(\[【]?0?2(?!\d){_LINK}{_SAID_OUT}{_WHOLE}", re.I)
_DATED = re.compile(r"\d{4}-\d{3,}|\d{4}\s*[-/.年]\s*\d{1,2}(?!\d)(?:\s*[-/.月]\s*\d{1,2}(?!\d)日?|月)?(?:[\sT]*\d{1,2}:\d{2}(?::\d{2})?(?!\d))?"
                    r"|(?<!\d)\d{8}\s*\d{1,2}:\d{2}(?::\d{2})?(?!\d)|\d{1,2}:\d{2}:\d{2}|(?:时间|时刻|日期)[\s:]*\d{1,2}:\d{2}(?::\d{2})?(?!\d)"
                    r"|\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?|\d{1,2}\s*[时点]\s*\d{1,2}\s*分(?:\s*\d{1,2}\s*秒)?|页码[\s:]*0*\d+\s*/\s*0*\d+")
_NUMBERED = re.compile(r"(?:柜员|操作员|机构|网点|附件|附表|第)号?\s*[:：]?\s*0*[12](?!\d)|共\s*0*[12]\s*[页笔条张份]")
_CODE = re.compile(r"(?:(?<!\d)(?<!\d\.)|(?<=\d\.)(?=\d+\s*[^\W\d_元万]))0{1,3}[12](?![\d%]|[.,]\d)")
_FIGURE = re.compile(r"\d{6,}|[-+]?[\d,]*\.\d\d")
_NO_SIDES = re.compile(r"支行|[借贷]记卡|信用卡|存款账户|存[单折]|贷款")
_FIGURE_TURNED = re.compile(rf"(?<![\d.A-Za-z])(?<!\d,)[12](?![\d%]|[.,]\d){_LINK}(?:{_SAID_IN}|{_SAID_OUT})(?!\w)"
                            rf"|(?:{_SAID_IN}|{_SAID_OUT})\s*[-:=(]\s*[12](?![\d%]|[.,]\d)", re.I)
_FIGURE_MEANS = re.compile(rf"(?<![\d.A-Za-z])(?<!\d,)([12])(?![\d%]|[.,]\d)(?:\s*(?:[-:=(—]|表示|代表|为)\s*[^\W\d_]|(?:{_SAID_IN}|{_SAID_OUT}))", re.I)
_TWO_SIDED = re.compile(r"(?:收付|收支|借贷|进出|出入|收款付款)(?:款)?(?:标志|标识|方向)?|录入|输入|导入|导出|输出")
# Words that name the column, or no side (收付标志, 录入).
_NO_SIDE = re.compile(r"(?:收付|收支|借贷|进出|出入|收款付款)(?:款)?(?:标志|标识|方向)?|\S{1,4}(?:标志|标识)|录入|输入|导入|导出|输出")


def names_letter(text):
    return bool(_ANY_LETTER.search(unicodedata.normalize("NFKC", text)))


def turns_letters(texts):
    """Whether a note says of I or O anything but in and out (I：借 O：贷, 支出(I)).

    A note that writes one of them beside a word of a side must say, for each
    letter, that I is in or O is out, all with the letter first or all with
    the word first; else the letters are not taken for a pair."""
    for text in texts:
        if not isinstance(text, str) or not ("I" in text or "O" in text or "i" in text or "o" in text or not text.isascii()):
            continue
        text = _NO_SIDE.sub(" ", unicodedata.normalize("NFKC", text))
        if not _ANY_LETTER.search(text) or not _ANY_SIDE.search(text):
            continue
        if not _ANY_LETTER.search(_LETTERS_FIRST.sub(" ", text)):
            continue
        rest = _WORDS_FIRST.sub(" ", text)
        if _ANY_LETTER.search(rest) or _ANY_SIDE.search(rest):
            return True
    return False


def coded_direction(value):
    """'in' or 'out' for a flag written as a bank's own code (01 and 02 of the report, I and O), else None. Whether a
    column may be read so is told where it is read (report_codes, paired_letters); what the code means only here."""
    code = letter_code(value)
    return REPORT_CODES.get(code) or LETTERS.get(code)


# What a flag may write beside its direction and say nothing of it: the kind of posting, or (_FLAG_ORDINARY) that it
# is an ordinary one, which no reversal is.
_FLAG_BESIDE = frozenset(("转账", "轉賬", "转帐", "汇款", "现金", "現金", "现钞", "现汇", "钞", "汇", "交易", "记账",
                          "本行", "他行", "跨行", "同城", "异地", "网银", "柜面", "柜台"))
_FLAG_ORDINARY = frozenset(("正常", "普通", "入账成功"))
_FLAG_MARKED = re.compile(f"((?:已经?被?|被)?{_MARKED}(?:交易)?)")
_FLAG_FOREIGN = re.compile(  # A name of a foreign currency, or its number in ISO 4217 (156 is the yuan's): a
    # bank's own code of that number raises a question, and nothing else.
    r"(?:[^\W\d_]{0,3}(?:[元圆圜币镑盾铢郎$€£₩]|卢布|卢比|坚戈|外汇|令吉|第纳尔|先令|雷亚尔)|港纸|美[钞汇]|图格里克|基普|索姆|其[他它]币种|离岸|CNH|NTD|YEN|MNT|UAH"
    r"|036|124|344|360|392|398|410|446|458|496|554|608|643|702|704|756|764|784|826|840|901|978)(?:现汇|现钞|[钞汇户])?")
_FLAG_OWN_CURRENCY = re.compile(
    r"(?:元|圆|[角分万]元?|本币|本位币|本位货币|原币|记账币|人民币元?|数币|数字货币|硬币|纸币|万元)(?:现汇|现钞|[钞汇户])?")
_FLAG_PARTS = re.compile(r"[-\u2010-\u2015\u2212~_:：.．·、,，;；|/\\()（）<>《》\[\]【】+\s]+")


def compound_flag(value):
    return _compound_flag(reversal_spelling.words(value), table_structure_reading.open_currencies())


@lru_cache(4096)
def _compound_flag(value, joined):
    """What each part of a flag of several parts writes out (借-人民币, C-贷-CNY, 贷-冲正, 借:转账); None for one part.

    currencies: every currency a part names, None among them for one that is foreign and not read (韩元, US$), whose
    writing is ``unread``.
    direction and mark (as marked() reads it): None unless every part is known and none contradicts another, so
    借-待定, 借-未冲正, 贷-冲正:N and C-借-USD leave the direction to the balances. ``joined``: a word of direction
    is read off the currency it is written onto (840借), since table-structure-reading-v14."""
    from .table_import import _CURRENCY, _ISO_CURRENCIES, _format_text_names_other_currency, _simplified
    names = {**dict.fromkeys(_ISO_CURRENCIES), **_CURRENCY}
    text = _simplified(unicodedata.normalize("NFKC", value or "")).strip().upper()
    named = "|".join(re.escape(name) if not name.isascii() else rf"(?<![A-Z]){name}(?![A-Z])"
                     for name in sorted(names, key=len, reverse=True))
    written = text
    text = re.sub(rf"非[\W_]*(?:{named})", "|其他币种|", text)
    parts = [part for part in _FLAG_PARTS.split(re.sub(f"({named})", r"|\1|", _FLAG_MARKED.sub(r"|\1|", text))) if part]

    def bare(part):
        way = "(?:[借贷](?:方|记)?|收入|支出|[收付](?:款|方)?|[支出入进]|转[入出]|[DC](?=[0-9])|(?<=[0-9])[DC])"
        return re.sub(f"(?<=.){way}$", "", re.sub(f"^{way}(?=.)", "", part))

    def foreign(part):
        name = bare(part)
        return (_format_text_names_other_currency(part)
                or not _FLAG_OWN_CURRENCY.fullmatch(name) and bool(_FLAG_FOREIGN.fullmatch(name)))

    if len(parts) < 2 and (text.isdigit() or not any(map(foreign, parts))):
        return None
    sides, currencies, marks, unread, known, coded = set(), set(), set(), [], True, False
    # A letter that is no flag (the A of A/C) is a bank's code only beside a word.
    code = r"[A-Z]|[0-9]{1,3}" if any(flag_word(part, beside=False) for part in parts if not part.isascii()) else r"[0-9]{1,3}"
    for part in parts:
        if side := flag_word(part.lower(), beside=False):
            sides.add(side)
        elif part in names:
            currencies.add(names[part] or part)
        elif mark := _FLAG_MARKED.fullmatch(part) and marked("冲正标志", part):
            marks.add(mark)
        elif part in _FLAG_ORDINARY or re.fullmatch(code, part) and not foreign(part):
            coded = True
        elif foreign(part):
            currencies.add(None)
            unread.append(bare(part))
            name = bare(part)
            known &= bool(_FLAG_FOREIGN.fullmatch(name if joined else part))  # No more than the currency: 韩元, US$; not 韩元未付.
            if joined and name != part and (side := flag_word(part.replace(name, "", 1).lower(), beside=False)):
                sides.add(side)  # 借日币, 840借
        elif part not in _FLAG_BESIDE:
            known = False  # Neither a word above nor a bank's own code.
    # Beside a word of reversal a code may be its answer: 冲正:N, 冲正0.
    known = known and len(sides) == 1 and len(currencies) < 2 and len(marks) < 2 and not (marks and coded)
    return {"direction": next(iter(sides)) if known else None, "mark": next(iter(marks), None) if known else None,
            "currencies": tuple(sorted(currencies, key=str)), "unread": " ".join(unread)}


def flag_word(value, *, beside=None):
    """'in' or 'out' for a flag writing the established words miss, or None.

    beside: also what two words of one meaning or a code beside a word say; by default as the reading in force does."""
    from .table_import import _IN, _OUT
    from .table_structure_reading import fixed_headings

    def plain(text):
        word = re.sub(r"\s+", "", text or "")
        return ("in" if word in _IN or word in FLAG_IN else "out" if word in _OUT or word in FLAG_OUT else None)
    word = plain(value) or LETTERS.get(letter_code(value))
    if word:
        return word
    found = _FLAG_NOTE.match(re.sub(r"\s+", "", value or ""))
    if found and plain(found["main"]) and plain(found["main"]) == plain(found["note"]):
        return plain(found["main"])
    # 贷/收, 借/付: two words of one meaning, under a heading that asks for it.
    if not (fixed_headings() if beside is None else beside):
        return None
    parts = {plain(part) for part in (value or "").split("/")} if "/" in (value or "") else ()
    if len(parts) == 1 and None not in parts:
        return next(iter(parts))
    if (stated := compound_flag(value)) and (stated["direction"] or stated["currencies"] or _FLAG_MARKED.search(reversal_spelling.words(value))):
        return stated["direction"]
    found = _FLAG_CODED.fullmatch(re.sub(r"\s+", "", value or ""))
    if not found:
        return None
    code, mark, said = (found["code"], found["mark"], found["word"]) if found["code"] else (found["code2"], found["mark2"], found["word2"])
    if not re.search(r"\w", said):
        return None  # 0--: a mark and a dash, no word.
    # A code that is a flag of its own (D) must name the same. Letters say it only behind a number and a mark (1-D;
    # neither 1D nor A/C).
    return plain(said) if plain(code) in {None, plain(said)} and (not said.isascii() or mark and code.isdigit()) else None


def opposed_flag(value):
    """What the words of D-收入 or C-支出 say, whose letter names the other side: its balances decide first."""
    found = _FLAG_CODED.fullmatch(re.sub(r"\s+", "", value or ""))
    if not found:
        return None
    code, said = (found["code"], found["word"]) if found["code"] else (found["code2"], found["word2"])
    letter, words = flag_word(code, beside=False), flag_word(said, beside=False)
    return words if letter and words and letter != words and code.isascii() and not said.isascii() else None


def perspective_note(texts):
    """Whether a sheet holds a non-closed note on perspective or sign."""
    from . import table_sign_declarations
    for text in texts:
        if (isinstance(text, str) and _SIGN_WORDS.search(text) and _PERSPECTIVE.search(text)
                and table_sign_declarations.parse(text) is None):
            return True
    return False


def _standing(facts, unlocated, proven):
    """The rows in doubt that the balances show moved nothing.

    Such a row repeats the balance before it (its own cell may be blank), no
    row it may follow would lead to its balance by its amount, and the table
    goes on without it: the rows on either side of it join by their own
    amounts, or, below the last of them, the two before it do. Several holds
    in a row are each read so. The rows of one moment follow each other as on
    the page, yet any of them may in fact come right before. A gap on either
    side proves nothing, and the row counts. So does a row the balances prove
    moved (``proven``).

    A bank that posts several rows in one moment may print its last balance on each of them (2026-12-24). Rows
    of one moment that print one balance are therefore added up: a row in doubt among them moved nothing only
    where the others alone lead from the balance before them to that one.
    """
    def balance(fact):
        return Decimal(fact["balance"]) if fact.get("balance") is not None and fact.get("chain_balance") else None

    def moved(one, two):
        """1 where the second row's balance is the first's moved by its amount as its direction says, -1 where
        the other way (money owed), else 0; 2 for a row without a direction."""
        before, after = balance(one), balance(two)
        if None in (before, after) or two["amount"] is None or abs(after - before) != Decimal(two["amount"]) or after == before:
            return 0
        return 2 if two.get("direction") not in {"in", "out"} else 1 if (after > before) == (two["direction"] == "in") else -1

    def together(before, rows):
        """``moved`` of rows that print one balance, added up."""
        start, end = balance(before), balance(rows[0])
        if None in (start, end) or any(row["amount"] is None or row.get("direction") not in {"in", "out"} for row in rows):
            return 0
        net = sum(Decimal(row["amount"]) * (1 if row["direction"] == "in" else -1) for row in rows)
        return 1 if start + net == end else -1 if start - net == end else 0

    def evens(rows):
        """Whether some of the rows, one without a balance among them, moved and came out even: a payment of 300
        whose balance is left out and 300 back leave the balance that no movement leaves."""
        sums = {(Decimal(0), False)}
        for fact in rows:
            amount, open_ = Decimal(fact["amount"]), balance(fact) is None
            ways = {"in": (amount,), "out": (-amount,)}.get(fact.get("direction"), (amount, -amount))
            sums |= {(total + way, open_ or seen) for total, seen in sums for way in ways}
            if len(sums) > 4096:
                return True
        return (Decimal(0), True) in sums

    def read(members, days, falls):
        """The rows of one ledger found so, its moments read down the page, or up where ``falls``."""
        def moment(fact):
            return fact["time"][:10] if fact["time"][:10] in days else fact["time"]
        groups = [list(rows) for _, rows in groupby(
            sorted(members, key=lambda fact: (moment(fact), -fact["row"] if falls else fact["row"])), key=moment)]
        # Of the rows that print one balance in one moment, those in doubt are read last.
        groups = [[fact for _, run in groupby(rows, key=balance) for fact in sorted(run, key=lambda fact: bool(fact.get("doubt")))]
                  for rows in groups]
        found, still, before, last_known = set(), set(), set(), None
        for rows in groups:
            beside = {balance(fact) for fact in rows}
            for fact in rows:
                above, last_known = last_known, last_known if balance(fact) is None else balance(fact)
                if not fact.get("doubt") or fact["amount"] is None or (fact["path"], fact["row"]) in proven or fact.get("witness"):
                    continue
                stands, amount = balance(fact), Decimal(fact["amount"])
                if stands is not None and fact.get("before_balance") is not None:
                    if Decimal(fact["before_balance"]) == stands:
                        found.add((fact["path"], fact["row"]))
                        still.add(fact["row"])
                    continue
                # No row but this one, for the amount is not zero, prints a balance its amount leads from.
                if above is not None and (stands is None or stands == above and not {stands + amount, stands - amount} & (before | beside)):
                    still.add(fact["row"])
            before = {balance(item) for item in rows} - {None} or before
        # The rows that remain, with the place of each group and of each row found among them.
        rest, places, gaps = [], [], defaultdict(list)
        for rows in groups:
            first = len(rest)
            for fact in rows:
                (gaps[len(rest)] if fact["row"] in still else rest).append(fact)
            places.append((first, len(rest)))
        links = [moved(one, two) for one, two in zip(rest, rest[1:])]
        for first, last in places:
            for _, run in groupby(range(first, last), key=lambda place: balance(rest[place])):
                run = list(run)
                if len(run) > 1 and run[0]:
                    # One movement, and one link: the other rows (None) join as the first does.
                    links[run[0] - 1:run[-1]] = [together(rest[run[0] - 1], [rest[place] for place in run]), *[None] * (len(run) - 1)]
        owed, joins = links.count(-1) > 1 and not links.count(1), []
        for link in links:
            joins.append(joins[-1] if link is None else link in {2, -1 if owed else 1})
        for rows, (first, last) in zip(groups, places):
            around = joins[max(first - 1, 0):last] or joins[-1:]
            opening = [fact for fact in rest[:last] if balance(fact) == balance(rest[0])] if not first else ()
            if opening and together({"balance": "0", "chain_balance": True}, opening) != 1:
                # No balance stands before what the page opens with, unless it brings the first money to the account:
                # it does not show what moved beside it.
                still -= {fact["row"] for fact in rows if balance(fact) in {None, balance(rest[0])}}
            if not (all(around) if around else len(rest) == 1):
                still -= {fact["row"] for fact in rows}
        for place, rows in gaps.items():
            # Without a balance of its own a row is shown to have moved nothing only where another follows, and
            # where no other may have moved in its stead, unless the bank's own type of it is a hold.
            blank = [fact for fact in rows if balance(fact) is None and not fact.get("limit_type")]
            beside = {item["amount"] for item in rest[max(place - 1, 0):place + 1]}
            # The rows up to each balance that stood: one that may have moved leaves the others open too.
            stretches = [[]]
            apart = len({*map(moment, rows)}) == len(rows)
            for fact in rows:
                stretches[-1].append(fact)
                if balance(fact) is not None and apart:
                    stretches.append([])
            for stretch in stretches:
                empty = [fact for fact in stretch if balance(fact) is None]
                if (all(fact["row"] in still for fact in stretch) and not (empty and evens(stretch)) and all(
                        (place < len(rest) or len(empty) < len(stretch))
                        and (fact.get("limit_type") or len(blank) == 1 and fact["amount"] not in beside) for fact in empty)):
                    found.update((fact["path"], fact["row"]) for fact in stretch)
        return found

    # A table that writes one code and a balance of 0 on every row, whoever's it is: a bank that prints neither. It
    # shows of no row that it moved nothing. Another balance that never moves may be one.
    tables = defaultdict(list)
    for fact in facts:
        tables[fact["path"], fact.get("columns")].append(fact)
    blank = {table for table, rows in tables.items() if len(rows) > 2 and all(balance(fact) == 0 for fact in rows) and (
        rows[0].get("state") and all(fact.get("state") == rows[0]["state"] for fact in rows)
        or all(fact.get("doubt") == "unexplained" for fact in rows))}
    found = set()
    for members in _scopes([fact for fact in facts if (fact["path"], fact["header"]) not in unlocated]):
        if not any(fact.get("doubt") for fact in members):
            continue
        if all((fact["path"], fact.get("columns")) in blank for fact in members):
            continue
        days = {fact["time"][:10] for fact in members if fact.get("midnight")}
        page = sorted(members, key=lambda fact: fact["row"])
        falls = sum((one["time"] > two["time"]) - (one["time"] < two["time"]) for one, two in zip(page, page[1:]))
        if not falls:
            # One moment all through: the page may run either way, as the amounts then tell.
            falls = (sum(moved(two, one) > 0 for one, two in zip(page, page[1:]))
                     - sum(moved(one, two) > 0 for one, two in zip(page, page[1:])))
        found |= read(members, days, falls > 0) if falls else read(members, days, False) & read(members, days, True)
    return found


def _status(status, *, direction=None, basis=None, candidates=("in", "out"), flag=None, held=False,
            sign_read=False, positive_candidate=False, contradiction=False, column=None):
    return {"status": status, "direction": direction, "basis": basis, "candidates": set(candidates), "flag": flag,
            "held": held, "sign_read": sign_read, "positive_candidate": positive_candidate,
            "contradiction": contradiction, "column": column}


def classify(*, negative, flag, signed, sign_direction, off, text, kind, coded, mark=False):
    """Pass-one status of a row with one amount column (D4 steps 2 and 3).

    text: all the row's wording, read for a reversal's name only, which looks
    for its original first; where none is found the row is read as without
    that word ("unworded"). No other wording speaks against the sign (user
    ruling of 2026-12-24). kind: the bank's own type of the row; where it names
    the other direction (收款 beside a minus) the row counts by its sign with
    a question ("asked").

    signed: an explicit signed header or a closed declaration gave
    ``sign_direction``; a plus sign is a claim there. coded: the coded trial
    CSV, whose cross-checked reading stands except for a held negative.
    mark: the row's 是否冲正 cell marks a reversal.
    """
    worded = not mark and negative and reversal(text)
    if worded:
        plain = classify(negative=negative, flag=flag, signed=signed, sign_direction=sign_direction, off=off,
                         text="", kind=kind, coded=coded)
        unworded = ("direction", plain["direction"], plain["basis"]) if plain and plain["status"] == DECIDED else None
    else:
        unworded = None
    held = mark or worded
    # Pass two reads this row again (flag_outcomes): what a minus beside a
    # flag means is the table's own usage, not one row's.
    reread = {"flagged_negative": bool(negative and flag and not coded and not (signed and not held))}
    if coded:
        if not negative or flag != sign_direction:
            return None
        return ({**_status(UNDECIDED, flag=flag, held=True), "unworded": unworded} if held else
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
        return {**_status(UNDECIDED, flag=flag, held=held), **reread, "unworded": unworded}
    if negative:
        if flag == "in":
            return {**_status(CONFLICT_STATUS, flag=flag, contradiction=True), **reread}
        return {**_status(DECIDED, direction="out", flag=flag, sign_read=True,
                          basis="explicit_direction" if flag else SIGN_BASIS), **reread,
                "asked": KIND_REASON if flag is None and blocked(kind, True) else None}
    return {**_status(UNDECIDED, positive_candidate=True), "asked": KIND_REASON if blocked(kind, False) else None}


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
                "doubt": override[4] if len(override) > 4 else None, "told": override[5] if len(override) > 5 else None}
    if override[0] == "pair":
        return {**sign, "status": PAIRED, "pair": override[1], "forced": True}
    status = CONFLICT_STATUS if override[1] in {CONFLICT, "conflicting_direction"} else UNDECIDED
    return {**sign, "status": status, "direction": None, "forced": override[1]}


def of_table(asked, header):
    """A question with the header row of its table, as the like questions of its other accounts name it."""
    return json.dumps({**json.loads(asked), "table": header}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


TWO_ENDED_REASON = "两端式表的负数没有本方一侧作参照，收付方向原据不足"


def question(candidates, cells, reason, field="direction", table=None):
    """The registered 2+1 question: the cells it needs and the directions it may choose.

    field "direction" chooses the own account's in/out; "orientation" chooses
    whether a two-ended row moved as listed (payer to payee) or reversed;
    "currency" whether the money is CNY; "account" whose the rows are, the
    account's of the part above or the one stated between the two, or whether the
    table is a statement of the account above it or lists dealings with its holder
    (``table``: its header row); "party" which column's number is the other party's own;
    "unit" what the amounts of a sheet are counted in where another sheet of its workbook
    names a unit, or a line names one beside words nobody here can read;
    "status" whether the row counts."""
    return json.dumps({"policy": QUESTION_POLICY, **({"table": table} if table else {}), "field": field, "candidates": sorted(candidates),
                       "cells": cells, "reason": reason,
                       "rules": ["column", "flag_and_sign", "balance_chain"]},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def answer(direction, cells):
    """What a row the user gave a direction keeps in its journal: the answer and the cells it stands on."""
    return json.dumps({"policy": ANSWER_POLICY, "direction": direction, "cells": cells},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def answered(value):
    """"in" or "out" where ``value`` is such an answer, else None."""
    try:
        item = json.loads(value)
    except (TypeError, ValueError):
        return None
    if (isinstance(item, dict) and set(item) == {"policy", "direction", "cells"} and item["policy"] == ANSWER_POLICY
            and item["direction"] in ("in", "out") and isinstance(item["cells"], list)
            and all(isinstance(cell, dict) for cell in item["cells"])):
        return item["direction"]
    return None


def choice(disposition, details, booked=None):
    """What the user may say of a journal row's direction: None where its original settles it, else ``{direction,
    answered}``. ``direction`` is how the row stands now, None while it waits, or counts and asks (``doubted_flag``); ``answered``: by an answer about this very
    row, which taken back leaves what the user said of the whole column, or the open question. ``booked``: the direction
    the row's record was booked in."""
    if disposition == "removed":
        return None
    if disposition != "duplicate" and (given := answered(details.get(ANSWER))):
        return {"direction": given, "answered": True}  # A copy follows the row it repeats.
    if (told := details.get("sign_convention") or "") == STATED_CONVENTION or disposition == "imported" and told.startswith(REPAID_CONVENTION):
        return {"direction": booked, "answered": False}
    if doubted_flag(disposition, details) or (disposition == "unresolved" and valid_question(details.get(QUESTION))
                                        and json.loads(details[QUESTION])["field"] == "direction"):
        return {"direction": None, "answered": False}
    return None


def doubted_flag(disposition, details):
    """Whether a journal row counts and asks which way it moved, for itself or for its table: every such question takes
    the user's answer."""
    return (disposition == "imported" and valid_question(details.get(QUESTION))
            and json.loads(details[QUESTION])["field"] == "direction")


def _doubted(reason):
    """Whether a question is about one flag, or the flags of one account, that the balances beside contradict, or about
    those no balance reaches (import_balance_proof.unreached)."""
    return bool(reason) and str(reason).startswith((ROW_DOUBT_REASON, ROWS_DOUBT_REASON, TURNED_DOUBT_REASON, UNREACHED_REASON,
                                                    EITHER_WAY_REASON, EDGE_REASON, *owed_tables.COUNTED_REASONS))


def user_told(details):
    """Whether a row counts as the user said, of itself or of another row of its table."""
    told = details.get("sign_convention") or ""
    return bool(details.get(ANSWER)) or told == FOLLOWED_CONVENTION or told.startswith(FOLLOWED_TABLE.split("{}")[0])


def valid_answers(value):
    """Whether the details of a row hold such answers (a case package brings them from elsewhere)."""
    try:
        items = json.loads(value)
    except (TypeError, ValueError):
        return False
    return isinstance(items, list) and 1 <= len(items) <= 8 and all(
        isinstance(item, dict) and set(item) == {"field", "value", "at"} and all(
            isinstance(text, str) and 1 <= len(text) <= 64 for text in item.values()) for item in items)


def valid_question(value):
    try:
        item = json.loads(value)
    except (TypeError, ValueError):
        return False
    choices = {"direction": {"in", "out"}, "orientation": {"as_listed", "reversed"},
               "status": {"counted", "not_counted"}, "currency": {"cny", "other"},
               "account": {"above", "stated", "statement", "dealings"}}.get(
        item.get("field") if isinstance(item, dict) else None)
    if (isinstance(item, dict) and item.get("field") == "party" and isinstance(item.get("cells"), list)
            and all(isinstance(cell, dict) for cell in item["cells"])):
        choices = {f"column_{cell.get('column')}" for cell in item["cells"]}
    if isinstance(item, dict) and item.get("field") == "unit" and isinstance(item.get("candidates"), list) and "元" in item["candidates"] and all(
            isinstance(unit, str) and 0 < len(unit) <= 40 for unit in item["candidates"]):
        choices = set(item["candidates"])   # 元 and the unit a line or another sheet names; the reason says which one counts.
    return (isinstance(item, dict) and item.get("policy") == QUESTION_POLICY and choices is not None
            and isinstance(item.get("candidates"), list) and set(item["candidates"]) <= choices
            and len(item["candidates"]) >= 1 and isinstance(item.get("cells"), list))


def open_facts(value):
    """The stored facts of a row whose direction is open (``OPEN_ROW``), or None when they are not such facts.
    ``again``, where the table prints the row a second time: the original row of its first print. ``party``, where it
    names another party: the number and the name as written."""
    try:
        item = json.loads(value)
    except (RecursionError, TypeError, ValueError):
        return None
    if not isinstance(item, dict) or type(item.pop("again", 1)) is not int:
        return None
    party = item.pop("party", ["", ""])
    if not isinstance(party, list) or len(party) != 2 or any(not isinstance(text, str) or len(text) > 256 for text in party):
        return None
    if (set(item) != {"account", "currency", "amount", "balance"}
            or any(not (fact is None or isinstance(fact, str)) for fact in item.values())
            or any(item[key] is not None and not re.fullmatch(sign + r"\d{1,30}(\.\d{1,10})?", item[key], re.ASCII)
                   for key, sign in (("amount", ""), ("balance", "-?")))):
        return None
    return {**item, "party": party}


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
                                            balance_chain.clock(stamp, bool(fact.get("utc")),
                                                                minute=fact.get("offset_minute", False)))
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
                        or fact["amount"] is None  # An amount nobody can read proves no movement: the row asks.
                        or not fact.get("chain_balance") or earlier.get("balance") is None
                        or not earlier.get("chain_balance")):
                    continue
                if (earlier["amount"] == fact["amount"] and not earlier.get("reversal")
                        and earlier["status"] != DECIDED):
                    continue  # A possible original: never read against.
                if earlier["status"] == "other":
                    continue  # Not read: no balance to read from.
                if (fact["path"], fact["row"]) not in breaks and not earlier.get("reversal") \
                        and (earlier["path"], earlier["row"]) not in breaks:
                    continue  # An ordinary link: the chain itself read it.
                clocks = [balance_chain.clock(_clock(item) if item.get("time") else None, bool(item.get("utc")),
                                              minute=item.get("offset_minute", False)) for item in (earlier, fact)]
                if (None in clocks or clocks[0][2] is True or clocks[1][2] is True
                        or not balance_chain.clock_allows(*clocks) or not clocks[0][1] < clocks[1][1]):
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
    written column, reversed for a sign against the column's majority, or for a
    minus where it has none); in
    one amount column its flag (M1: 100 出 and -100 出 read alike) or its
    sign. A held negative with a flag (-20 出 冲正) reverses that flag."""
    if fact["column"]:
        written = "in" if fact["column"] == "income" else "out"
        majority = majorities.get((fact["path"], fact["header"], fact["column"]))
        return written if (majority or "+") == fact["sign"] else ("out" if written == "in" else "in")
    if fact["flag"]:
        return ("out" if fact["flag"] == "in" else "in") if fact["held"] and fact["sign"] == "-" else fact["flag"]
    return "in" if fact["sign"] == "+" else "out"


_PAIRABLE_REASONS = frozenset((None, CONFLICT, "conflicting_direction", "negative_amount", "missing_direction",
                               "balance_direction_conflict"))


def placeholder_number(number):
    """Whether an issued number is a placeholder, not an identity: blank, only zeros and separators (0000, 00-00), or
    no digit at all, whatever word fills the column. A short real number (1, 8888) is evidence. A placeholder is no
    evidence for D6."""
    from .services.import_posting_overlap import is_placeholder
    return is_placeholder(number)


def _book(fact):
    """One file, account, currency and comparable clock basis across its printed headers."""
    base = fact["path"], fact["own"], fact["currency"] or fact.get("open_currency") or ""
    return (*base, "utc") if fact.get("comparison_utc") else base


def _names(back, original):
    """How a reversal that came back by its balance names one of several equal payments in its own text (ruling of 2027-01-02):
    (by its number, by its text). The bank may write the number behind others (冲正007311200001/… of 311200001): that chooses
    between payments and proves none. The text stands behind the bank's word, or in a cell of its own beside it,
    and the whole case keeps the text without the column that holds the word."""
    said = reversal_spelling.words(back.get("said") or "", later="strange" in back)
    number = _serial(original["number"])
    parts = [(_BANKS_WORD.match(cell), cell) for cell in said.split("；")]
    cells = [re.sub(r"[\W_]", "", cell[head.end():]).casefold() for head, cell in parts if head]
    beside = {re.sub(r"[\W_]", "", cell).casefold() for head, cell in parts if not head} if cells or "strange" in back else set()
    told = [re.sub(r"[\W_]", "", part).casefold() for part in (original.get("said") or "").split("；") if _HOW_ONLY.sub("", part)]
    return (bool(number) and any(run.endswith(number) for run in re.findall(r"[0-9A-Za-z]+", said)),
            max((len(part) for part in told if part and (part in beside or any(re.fullmatch(r"\d*" + re.escape(part), cell) for cell in cells))), default=0))


def _alike_in_all(one, other):
    """Whether two payments of a book and amount are alike in party, direction and kind: whichever leaves, count and sum are the same."""
    return (one["flag"] == other["flag"] and one["sign"] == other["sign"] and (one.get("said") or "") == (other.get("said") or "")
            and all(_party_text(one.get(field)) == _party_text(other.get(field)) for field in ("counter", "counter_name")))


def _came_back(original, back, ledgers):
    """Whether the balances prove that one such payment came back."""
    return ledgers.reversal_movement(back) == _turned(ledgers.way(original)) is not None


def _of_one_group(rows, found, taken, ledgers):
    """Of several payments alike in all one came back, and nothing yet says which (rulings of 2027-01-02): a bank
    that takes back a transfer and its fee gives both reversals one number, so the one that bears the number of what another
    reversal of the group takes back leaves, else the nearest before it, which is the one found. Each is used once."""
    backs = [fact for fact in rows if fact.get("reversal") and (fact["path"], fact["row"]) in found and not placeholder_number(fact["number"])]
    if not backs:
        return
    by_line = ledgers.facts_by_line()
    for back in backs:
        original = by_line.get((back["path"], found[back["path"], back["row"]]))
        if original is None or _says(original) or back.get("original_number") or _one_number(original, back):
            continue
        group = {by_line[fact["path"], found[fact["path"], fact["row"]]]["number"] for fact in ledgers.under((back["path"], back["number"]))
                 if fact is not back and fact.get("reversal") and (fact["path"], fact["row"]) in found
                 and (fact["path"], found[fact["path"], fact["row"]]) in by_line}
        group = {number for number in group if not placeholder_number(number) and issued_alone(number)}
        if not group or original["number"] in group:
            continue
        tied = [fact for fact in rows if fact["number"] in group and not _says(fact) and (fact["path"], fact["row"]) not in taken
                and ledgers.moment(fact) <= ledgers.moment(back) and _days(fact, back) <= ADJACENT_DAYS and _alike_in_all(fact, original)]
        if len(tied) == 1:
            for one, other in ((tied[0], back), (back, tied[0])):
                found[one["path"], one["row"]] = other["row"]
            del found[original["path"], original["row"]]
            taken.discard((original["path"], original["row"]))
            taken.add((tied[0]["path"], tied[0]["row"]))


def _reversal_pairs(facts, ledgers, taken=(), doubts=None, rivals=None):
    """{(path, row): its partner's row}: each row that says it reverses another, with the row it takes back.

    2026-12-24: a row whose summary, remark, kind or mark column says 冲正 (REVERSAL_WORDS) is a reversal; one
    that does not is none, whatever its number, its minus or the balances, and counts. The original is a row of
    the same book and amount, before it or at its moment, with the same counterparty or one side blank, and
    that the balances do not deny: the row whose number the text names, else one of the reversal's own number,
    else the nearest; of an earlier day, with nothing but amount and party to tie it, only where it stands just
    before the reversal, at most a week, and the balance returns to what it was, or where both rows name that party, and of more than a day before only where every row of the amount does. Where none can be told, the
    reversal counts and is marked for 2+1. ``doubts`` receives {(path, row): the row it may take back} of each 冲账
    whose original only the party speaks against, and in one file of each 冲正 that only the balance ties to a payment
    of a party plainly written otherwise: the whole case settles that one (``returned_past``). ``rivals`` receives {(path, row) of a payment that counts: the row of
    the reversal it may belong to}: of several equal payments the nearest is taken, and where neither a number
    nor the balance names it another of the week may as well be the one (2026-12-27)."""
    found, taken, apart_from, returned_by, by_case = {}, set(taken), {}, {}, set()
    books, copies = defaultdict(list), defaultdict(list)
    for fact in facts:
        if _pairable(fact):
            books[_book(fact), fact["amount"]].append(fact)
    by_line = {(fact["path"], fact["row"]): fact for fact in facts}
    numbers = {(fact["path"], fact["number"]) for fact in facts if fact["number"]}
    from .table_import import _MONEY_QUESTION, _QUESTION_FIELDS
    # The rows held for a question of their own. One whose amount is the question is kept with the status "other", as a
    # failed one. What the question is about counts as unknown (``lone``); a row bears the first of its questions only.
    vague = [fact for fact in facts if not _pairable(fact) and not _says(fact) and (
        fact["reason"] in _QUESTION_FIELDS or fact["status"] != "other" and not (fact["time"] and fact["amount"] and fact["own"]))]

    def named(fact):
        number = fact.get("original_number")
        return number if number and (fact["path"], number) in numbers else None

    def numbered(fact):
        # A short counter starts again each day.
        number = fact["number"]
        return None if fact.get("row_number") or placeholder_number(number) else (number, None if _serial(number) else fact["time"][:10])

    def another(original, back):
        """Whether the text of the reversal names the number of another row, in the table or not (2026-12-24). A number
        no row of the case can bear (``strange``, case_reversals) speaks neither way, so there the balances must prove
        the row, and that row alone (2026-12-26), or no other may fit (``sole``). A row that bears no number, whether its cell is blank or holds zeros
        or a word, is another one where the balances do not close (the reversal's neither returns to before it nor
        follows from the row above). It may not be the one a 冲正 names by a long number either: again the balances must
        prove it. Neither holds where they say nothing there and one payment alone fits (``lone``). A 冲账 and a row a
        mark calls reversed are never told ``strange``: what ties those to a payment is asked for elsewhere. In the
        reversal's own file a short number may be the row's in its table, which no posting keeps: its table was asked."""
        if _of_another(original, back, ledgers):
            return True
        named = back.get("original_number") or ""
        if named.startswith(OWN_ROW) or not original["number"] and 0 < len(_bare_number(named)) <= 6 and not (
                {*original.get("sources", ())}.isdisjoint(back.get("sources", ()))):
            return True
        unproven = len(_bare_number(named)) > 6 and back.get("reversal") and not back.get("reversed")
        return bool(named and (_another_number(named, original["number"])
                               or placeholder_number(original["number"]) and (unproven or ledgers.unclosed(original, back))
                               and not lone(original, back))
                    and not (back.get("strange") and (proven(original, back) or both_say(original, back) or sole(original, back))))

    def sole(original, back):
        """Whether in a book that states no issued number (``serials``, case_reversals) this is the one payment of the week
        still free that the party of the reversal fits, and the balances run on from the row before it through every row
        to the reversal: no payment is missing there that may be the one (2026-12-28). With other rows between the
        two the balance returns to no payment, and denies none."""
        way, paid = ledgers.way(original), ledgers.balance(original)
        return (back.get("strange") and not back.get("serials", True) and placeholder_number(original["number"]) and _same_party(original, back)
                and None not in (way, paid) and paid - ledgers.change(original, way) in ledgers.beside(original)
                and ledgers.went(back) == _turned(way)
                and 0 <= _days(original, back) <= ADJACENT_DAYS and not any(
                    fact is not original and fact is not back and not _says(fact) and (fact["path"], fact["row"]) not in taken
                    and _days(fact, back) <= ADJACENT_DAYS and ledgers.moment(fact) <= ledgers.moment(back)
                    and ledgers.way(fact) in (None, way) and _may_be_one(fact, back) for fact in books[_book(back), back["amount"]])
                and unbroken(original, back, (back, original)))

    def both_say(original, back):
        """Whether the table marks this payment as reversed and it and the 冲正 fit nothing else (2026-12-26): both state
        it in words, so a number no row of the case bears speaks against neither. The balances may still deny it."""
        def fits(fact, other):
            return _days(fact, other) <= ADJACENT_DAYS and ledgers.moment(fact) <= ledgers.moment(other) and _may_be_one(fact, other)
        if not (original.get("reversed") and fits(original, back)) or ledgers.unclosed(original, back):
            return False
        alike = books[_book(back), back["amount"]]
        return not any(fact.get("reversed") and fact is not original and fits(fact, back)
                       or fact.get("reversal") and fact is not back and (fact["path"], fact["row"]) not in taken and fits(original, fact)
                       for fact in alike) and not any(
            fact.get("reversed") and fact["amount"] in (None, "", back["amount"]) and _may_be_one(fact, back) for fact in vague)

    def unread(back):
        """Whether a row whose time, amount or account nobody can read may be the payment of a reversal."""
        def may_be(fact):
            own = fact["own"] in (None, "", back["own"])
            amount = fact["amount"] in (None, "", back["amount"]) or _QUESTION_FIELDS.get(fact["reason"]) == _MONEY_QUESTION
            time = None if _QUESTION_FIELDS.get(fact["reason"]) == _QUESTION_FIELDS["invalid_time"] else fact["time"]
            known = 10 if time and (back.get("midnight") or fact.get("midnight")) else 19
            return (own and amount and _may_be_one(fact, back)
                    and (not time or time[:known] <= back["time"][:known] and _days(fact, back) <= ADJACENT_DAYS))
        return any(map(may_be, vague))

    def lone(original, back):
        """Whether the balances do not run at the payment either, and of all payments of the week it alone fits the
        party, the amount and the account of the reversal. A row whose time, amount or account nobody can read may
        fit as well; over the files of a case ``strange`` has weighed those."""
        return (back.get("strange", True) and _same_party(original, back) and _days(original, back) <= ADJACENT_DAYS and ledgers.adrift(original) and not any(
            fact is not original and not _says(fact) and _days(fact, back) <= ADJACENT_DAYS and ledgers.moment(fact) <= ledgers.moment(back)
            and ledgers.way(fact) in (None, ledgers.way(original)) and _may_be_one(fact, back) for fact in books[_book(back), back["amount"]])
            and not unread(back))

    def proven(original, back):
        """Whether the balances say that the money of this row, and of no other row still free, came back. A row that
        writes no balance may be the one as well, and one whose way nobody can read. In a book that states no serial
        (``strange`` is "unnumbered") the nearest of several that the balances fit is the one (2026-12-26)."""
        key = back["path"], back["row"], len(taken)
        if key not in returned_by:
            way = ledgers.went(back)
            fits = [fact for fact in books[_book(back), back["amount"]]
                                if way and fact is not back and (fact["path"], fact["row"]) not in taken
                                and not _says(fact) and ledgers.way(fact) != way
                                and ledgers.moment(fact) <= ledgers.moment(back) and _days(fact, back) <= ADJACENT_DAYS
                                and _may_be_one(fact, back)
                                and (None in (ledgers.balance(fact), ledgers.way(fact)) or ledgers.returned(fact, back))]
            if fits and back["strange"] == "unnumbered" and not any(None in (ledgers.balance(fact), ledgers.way(fact)) for fact in fits):
                nearest = max(fits, key=lambda fact: (ledgers.moment(fact), ledgers.place(fact)))
                # A date alone may be any time of its day: beside a clock of that day neither row is the nearer.
                if not any(bool(fact.get("midnight")) != bool(nearest.get("midnight")) and fact["time"][:10] == nearest["time"][:10]
                           for fact in fits):
                    fits = [nearest]
            returned_by[key] = {_printed(fact) for fact in fits}
        return (ledgers.balance(original) is not None and ledgers.returned(original, back)
                and returned_by[key] == {_printed(original)})

    clocks = ledgers.clocks

    def just_before(back):
        """The payment whose clock stands directly before that of a reversal naming a number no row bears, where it
        states no other number itself (or the case shows that the named one tells nothing: ``strange``), names the
        same party and the balance returns exactly to what it was: that one came back, however many like it stand
        further away (2026-12-26). Read by the clock alone: on a day that has a row without one the page orders the
        rows, and a page need not run by the clock. A few other rows may stand between or share a moment where the
        balances run on without a gap from the row before the payment to the reversal (``runs``). Not where another
        row bears the reversal's own number, nor where a like payment without a clock may stand between."""
        book = _book(back)
        rows, times, bearing = clocks(book)
        last = bisect_right(times, back["time"])
        # A marked row stands in as a reversal by a copy, which is no row of the ledger.
        if back.get("midnight") or not any(fact is back for fact in rows[bisect_left(times, back["time"]):last]):
            return None

        def like(fact):
            return (fact is not back and (fact["path"], fact["row"]) not in taken and fact["amount"] == back["amount"] and not _says(fact)
                    and _pairable(fact) and _same_party(fact, back) and ledgers.balance(fact) is not None and not ledgers.refuted(fact, back))
        original = next(filter(like, reversed(rows[max(last - RUN_ROWS, 0):last])), None)
        if original is None:
            return None
        first = bisect_left(times, original["time"])
        run = rows[first:last]
        if len(run) == 2 and original["time"] < back["time"]:
            original = original if ledgers.returned(original, back) else None
        else:
            earlier = rows[bisect_left(times, rows[first - 1]["time"]):first] if first else []
            original = runs(earlier, run, like, back) if len(run) <= RUN_ROWS and not any(
                rival(fact, back) and not like(fact) for fact in run) else None
        if (original is None or _days(original, back) > 1 or not any(fact is original for fact in books[book, back["amount"]])
                or not back.get("strange") and another(original, back) or any(fact is not original for fact in bearing.get(back["number"], ()))):
            return None
        return None if any(
            fact.get("midnight") and original["time"][:10] <= fact["time"][:10] <= back["time"][:10] and (fact["path"], fact["row"]) not in taken
            and _may_be_one(fact, back) and (ledgers.balance(fact) is None or ledgers.returned(fact, back))
            for fact in books[book, back["amount"]]) else original

    def rival(fact, back):
        """A free row of the amount, not moved as the reversal, whose party may be the one it names."""
        return (fact is not back and (fact["path"], fact["row"]) not in taken and fact["amount"] == back["amount"] and not _says(fact)
                and ledgers.way(fact) != ledgers.went(back) and _may_be_one(fact, back))

    def stated(fact):
        return bool(fact["amount"]) and ledgers.balance(fact) is not None

    def orders(earlier, run):
        """Every order of the run that its clocks allow and in which the balances follow from a row earlier."""
        starts = {ledgers.balance(fact) for fact in earlier}

        def go(done, rest):
            if not rest:
                yield done
                return
            first = min(fact["time"] for fact in rest)
            for at, fact in enumerate(rest):
                if fact["time"] == first and (ledgers.follows([done[-1], fact]) if done else any(
                        ledgers.balance(fact) - ledgers.change(fact, way) in starts
                        for way in (("in", "out") if _says(fact) else (_read(fact, ledgers.majorities),)) if way)):
                    yield from go([*done, fact], rest[:at] + rest[at + 1:])
        return go([], list(run))

    def leads(original, back):
        """Whether the balances put a payment of one second before its reversal: True where in every order they allow
        more payments like it than reversals like this one stand before, False where in none a payment like it does;
        None where they allow no order or leave it open. Payments alike in party and amount are one here: whichever is taken, the money stays."""
        run, before, _ = ledgers.course(back)
        if before is None:
            return None
        here = {fact["row"] for fact in run}

        def bits(alike):
            # A pair already made within the second still stands in every order of it.
            return sum(1 << at for at, fact in enumerate(run) if fact["amount"] == back["amount"] and alike(fact) and (
                (fact["path"], fact["row"]) not in taken or found.get((fact["path"], fact["row"])) in here))
        if _says(original):  # A 冲账 that a 冲正 takes back is alike with nothing.
            itself = bits(lambda fact: fact["row"] == original["row"])
            stands = {bool(seen & itself) for seen in before}
            return stands.pop() if len(stands) == 1 else None
        paid = bits(lambda fact: not _says(fact) and ledgers.way(fact) == ledgers.way(original) and _party(fact) == _party(original))
        backs = bits(lambda fact: fact["row"] != back["row"] and fact.get("reversal") and _party(fact) == _party(back))
        if all((seen & paid).bit_count() > (seen & backs).bit_count() for seen in before):
            return True
        # Of two like reversals either may be the one the only payment came before.
        return None if any(seen & paid for seen in before) else False

    def runs(earlier, run, like, back):
        """The payment nearest before the reversal where the balances follow from a row ``earlier`` through the whole
        run, or None: in every order the clocks allow one stands before it and is what it returns. Of several alike
        any is taken, the money is the same."""
        if not all(map(stated, run)) or any(ledgers.balance(fact) is None for fact in earlier):
            return None
        found = None
        for order in orders(earlier, run):
            at = next(index for index, fact in enumerate(order) if fact is back)
            paid = next(filter(like, reversed(order[:at])), None)
            if paid is None or ledgers.balance(back) - ledgers.balance(order[at - 1]) != -ledgers.change(paid, ledgers.way(paid)):
                return None
            found = found or paid
        return found

    def tied(original, back):
        return (original["number"] and original["number"] == named(back)
                or numbered(original) and numbered(original) == numbered(back))

    def follows(original, back):
        """Whether the balances of its second prove that a reversal gave back a payment before it. What the rows beside
        the two on the page would say is no evidence then. A row that says it is a reversal is no such payment."""
        return (not _says(original) and original["time"] == back["time"] and not original.get("midnight") and not back.get("midnight")
                and None not in (way := ledgers.way(original), ledgers.course(back)[1]) and ledgers.course(back)[2] == {_turned(way)}
                and leads(original, back) is True)

    def printed_after(original, back):
        """Whether nothing but the page puts a payment after a reversal of its second: the balances do not say."""
        return (original["time"] == back["time"] and not original.get("midnight") and not back.get("midnight")
                and not tied(original, back) and leads(original, back) is None and ledgers.behind(original, back))

    def unlikely(original, back):
        """A row with a later clock than its reversal; and of rows that share no number, where the page puts the
        original last or the balance says that what was taken back is not in the table (2026-12-24). A bank may print
        the rows of one second in any order: where their balances run in one, it decides and not the page (2026-12-27)."""
        if original["time"] > back["time"] and not original.get("midnight") and not back.get("midnight"):
            return True
        if tied(original, back):
            return False
        first = leads(original, back) if original["time"] == back["time"] and not original.get("midnight") else None
        return first is False or first is None and ledgers.behind(original, back) or (
            ledgers.unmoved(original, back) and not ledgers.moving(back))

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
        went, near, best, seen, below = ledgers.reversal_movement(back), [], None, [], []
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
                        # Two rows that both say so and moved one way are two reversals, and two prints are one.
                        or not other_way and (went or _says(original))
                        or _says(original) and _printed(original) == _printed(back)
                        # 冲账 alone is no evidence: the balance or the number is, as between rows of two days.
                        or not back.get("reversal") and not (
                            taken_back and not apart(original, back) and (tied(original, back) or ledgers.returned(original, back)))
                        or not _one_party(original, back) or another(original, back) or ledgers.stayed(original, back)):
                    continue
                proof = follows(original, back)
                if not proof and (ledgers.refuted(original, back) or ledgers.kept(original, back)):
                    continue
                if not proof and unlikely(original, back):
                    if printed_after(original, back):
                        below.append(original)
                    continue
                rank = (moment[:10], ledgers.place(original) < ledgers.place(back) or original["time"] == back["time"], ledgers.returned(original, back),
                        other_way, bool(back["counter"]) and original["counter"] == back["counter"], moment)
                seen.append((rank, original))
                if best is None or rank >= best:
                    near = [*near, original] if rank == best else [original]
                    best = rank
        # Several alike in all that is counted: whichever is taken, the same money stays.
        if len({(fact["counter"], fact["counter_name"], fact.get("sub")) for fact in near}) == 1:
            near = [min(near, key=lambda fact: abs(fact["row"] - back["row"]))]
        # One of the reversal's own second is nearer than any before it, though the page prints it below: the page is no
        # evidence within a second. Not where a number or the balance names the other (2026-12-27).
        if (near and below and near[0]["time"] != back["time"] and len({_party(fact) for fact in below}) == 1
                and (_same_party(below[0], back) or not _same_party(near[0], back))
                and not tied(near[0], back) and not ledgers.returned(near[0], back)):
            return min(below, key=lambda fact: abs(fact["row"] - back["row"]))
        if near and (days := apart(near[0], back)) and not (
                all(_same_party(other, back) for other in near) and (days == 1 or alone(near[0], back, rows))):
            return None
        if len(near) != 1 or len(best[-1]) == 10:  # Of one day without clocks, the page orders the rows.
            return near[0] if len(near) == 1 else None
        # The balance returns past the last of several payments of one moment whichever of them came back: to
        # another party, on one batch number, each may be the one.
        party, alike = _party(near[0]), (*best[:2], *best[3:])
        return near[0] if all(_party(other) == party for rank, other in seen if (*rank[:2], *rank[3:]) == alike) else None

    def equal(original, back, free):
        """The nearest other payment of the week that the reversal may as well take back and that counts, or None. Not
        where a number names the one taken, nor one that a party named on both sides sets apart; and of one moment
        there is nothing to choose. After equal payments the balance returns past the last whichever came back: it
        settles the total, and the party only where the reversal names the one taken or both went to one (2026-12-27)."""
        exact = ledgers.returned(original, back) or (back["path"], back["row"]) in past
        if exact and _same_party(original, back) or (one_number := tied(original, back) and not _reprinted(original, back)) and not _read_now(back):
            return None
        named = _same_party(original, back)

        def other(fact):
            if one_number and not tied(fact, back):
                return False  # Of two that bear the number the nearer is taken, and the other may as well be the one.
            if exact:
                return (_printed(fact) != _printed(original) and bool(_party(fact) or _party(original))
                        and not _same_party(fact, original))
            return ledgers.moment(fact) != ledgers.moment(original) and (_same_party if named else _one_party)(fact, back)
        for fact in reversed(free[:bisect_right(free, ledgers.moment(back), key=ledgers.moment)]):
            if _days(fact, back) > ADJACENT_DAYS:
                break
            if ((fact["path"], fact["row"]) not in rivals
                    and ledgers.way(fact) == ledgers.way(original) and other(fact)
                    and (fact["time"] <= back["time"] or fact.get("midnight") or back.get("midnight"))
                    # Of the first moment of a book no row before it says how a payment moved: its flag does.
                    and (exact and ledgers.moment(fact) == ledgers.moment(ledgers.rows[_book(fact)][0]) or not ledgers.refuted(fact, back))
                    and not another(fact, back)
                    and (fact["time"] != back["time"] or leads(fact, back) is not False)):
                return fact
        return None

    def written_otherwise(back, day):
        """The one row of the day that moved the amount the other way before the reversal and whose party, written
        another way, may be the same: the balance returns past it, or it stands just before and no balance is written, or
        both bear one issued number and no balance shows two movements, whichever flag the reversal copies (2026-12-27).
        A 冲账 says less: the balance or the number ties it to the row, which is a doubt where the two plainly name
        two parties."""
        by_balance = ledgers.reversal_movement(back)
        went = by_balance or ledgers.way(back)
        before = [] if named(back) else [
            original for original in day if (original["path"], original["row"]) not in taken and not _says(original)
            and ledgers.moment(original) <= ledgers.moment(back)
            and (ledgers.way(original) != went or not by_balance and (
                original["sign"] != back["sign"] or back.get("reversal") and tied(original, back) and not ledgers.twice(original, back)))
            and not another(original, back) and not ledgers.stayed(original, back) and (follows(original, back) or not ledgers.refuted(original, back) and not ledgers.kept(original, back)
                 and not unlikely(original, back))]
        if not back.get("reversal"):
            before = [original for original in before if tied(original, back) or ledgers.returned(original, back)]
            before = [original for original in before if _may_be_one(original, back)] or before
        else:
            before = [original for original in before if tied(original, back)] or before
        if len({_printed(original) for original in before}) != 1:
            return None
        if not _may_be_one(before[0], back):
            if not back.get("reversal"):
                apart_from[back["path"], back["row"]] = before[0]["row"]
            return None
        if not back.get("reversal"):
            return before[0]
        blank = None in (ledgers.balance(before[0]), ledgers.balance(back))
        return before[0] if ledgers.returned(before[0], back) or tied(before[0], back) or (
            blank and ledgers.place(back) - ledgers.place(before[-1]) == 1) else None

    def between(original, back):
        """The rows that may stand between a payment and its reversal, their own second prints aside: by the balances of
        their moments where those tell, else by the page."""
        ends, moments = (original, back), (ledgers.moment(original), ledgers.moment(back))

        def outside(fact):
            if ledgers.moment(fact) == moments[0]:
                run, before, _ = ledgers.course(original)
                at = next((at for at, one in enumerate(run) if one is fact), None)
                if before is None or at is None:
                    if ledgers.place(fact) < ledgers.place(original):
                        return True
                elif all(stood >> at & 1 for stood in before):
                    return True
            if ledgers.moment(fact) == moments[1]:
                run, before, _ = ledgers.course(back)
                at = next((at for at, one in enumerate(run) if one is fact), None)
                return (ledgers.place(fact) > ledgers.place(back) if before is None or at is None
                        else not any(stood >> at & 1 for stood in before))
            return False
        printed = {(_says(fact), _printed(fact)) for fact in ends}
        return (fact for fact in ledgers.within(original, back) if (_says(fact), _printed(fact)) not in printed and not outside(fact))

    def partner(fact):
        """The other half of a pair told so far, here or by one file (``mate``, case_reversals), or None."""
        return fact.get("mate") or by_line.get((fact["path"], found.get((fact["path"], fact["row"]))))

    def way(fact):
        """The way a row moved: a reversal of a pair the other way than its payment, whatever flag it copies."""
        paid = fact.get("reversal") and partner(fact)
        return _turned(ledgers.way(paid)) if paid else ledgers.way(fact)

    def unbroken(first, last, given=()):
        """Whether the balances run from one row to a later one through every row between, each printing of a posting
        once: at the end of each moment some row states what the amounts leave. ``given``: a reversal not yet told and its payment."""
        rows = [first, *{(_says(fact), _printed(fact)): fact for fact in between(first, last)}.values(), last]
        ways = [_turned(ledgers.way(given[1])) if given and _printed(fact) == _printed(given[0]) else way(fact) for fact in rows]
        if None in ways or any(ledgers.balance(fact) is None or not fact["amount"] for fact in rows):
            return False
        stands = ledgers.balance(first)
        steps = sorted(zip(rows[1:], ways[1:]), key=lambda step: ledgers.moment(step[0]))
        for _, together in groupby(steps, key=lambda step: ledgers.moment(step[0])):
            together = list(together)
            stands += sum(ledgers.change(*step) for step in together)
            if stands not in (ledgers.balance(fact) for fact, _ in together):
                return False
        return stands == ledgers.balance(last)

    def aside(original, back):
        """The rows, each printing once, between a payment and its reversal whose own reversal comes after it, or None where a row between
        belongs to no pair told so far, or to one that begins before the payment."""
        inside, later = {}, {}
        for fact in between(original, back):
            inside[id(fact)] = mate = partner(fact)
            if mate is None:
                return None
        for fact in between(original, back):
            mate = inside[id(fact)]
            if id(mate) not in inside:
                if not mate.get("reversal") or _printed(mate) == _printed(back) or ledgers.moment(mate) < ledgers.moment(back) or _book(mate) != _book(back):
                    return None
                later[_printed(fact)] = fact
        return [*later.values()]

    def restored(original, back, latest):
        """Whether the balance is exactly what stood before a payment, every row between belonging to a pair that cancels
        out: between them, or after the reversal, where the balances run on without a gap to the last of those. Past a
        payment that still counts none is restored so: only the ``latest`` one is asked."""
        if ledgers.balance(original) is None or not ledgers.stood(original):
            return False
        returned = ledgers.returned(original, back)
        if not returned and _printed(original) != _printed(latest) and ledgers.moment(latest) not in (ledgers.moment(original), ledgers.moment(back)):
            return False
        if (later := aside(original, back)) is None:
            return False
        if not later:
            return returned
        left = ledgers.balance(original) - ledgers.change(original, ledgers.way(original))
        return (ledgers.balance(back) == left + sum(ledgers.change(fact, way(fact)) for fact in later)
                and unbroken(original, max(map(partner, later), key=lambda fact: (ledgers.moment(fact), ledgers.place(fact))), (back, original)))

    def went_on(original, back):
        """Whether a row of the one moment of a payment and its reversal, or of the next, goes on from the balance the
        payment left: then the money stayed out, or may have, whichever the page prints first and whatever else follows.
        Where none goes on from either, as at the end of a book, the balances they come from say it: a payment that
        leaves what stood before the moment came after its reversal. A row of a pair told so far says nothing of it."""
        if ledgers.moment(original) != ledgers.moment(back):
            return False
        rows = ledgers.rows[_book(back)]
        first = bisect_left(rows, ledgers.moment(back), key=ledgers.moment)
        last = end = bisect_right(rows, ledgers.moment(back), key=ledgers.moment)
        if last < len(rows):
            last = bisect_right(rows, ledgers.moment(rows[last]), key=ledgers.moment)

        def others(run):
            return [fact for fact in run if _printed(fact) not in (_printed(original), _printed(back)) and partner(fact) is None
                    and ledgers.balance(fact) is not None]
        starts = {ledgers.balance(fact) - ledgers.change(fact, way(fact)) for fact in others(rows[first:last]) if fact["amount"] and way(fact)}
        paid, left = ledgers.balance(original), ledgers.balance(back)
        if paid in starts or left in starts:
            return paid in starts
        # The balances the moment before may have ended on: all of that moment, for the page is no evidence of its order.
        earlier = rows[bisect_left(rows, ledgers.moment(rows[first - 1]), key=ledgers.moment):first] if first else []
        stood = {ledgers.balance(fact) for fact in (*earlier, *others(rows[first:end]))}
        return paid in stood and left not in stood

    def spoken_against(original, back):
        """Whether the page prints a row nobody can date between a payment and its reversal, or the reversal bears the
        number of another row that still counts, of the days from the payment on where the number is a short one."""
        first, last = sorted((original["row"], back["row"]))
        if any(first < row < last for row in ledgers.loose.get(back["path"], ())):
            return True
        if not numbered(back) or tied(original, back):
            return False
        bearers = (by_line.get((back["path"], row)) for row in ledgers.bearing.get((back["path"], back["number"]), ()))
        return any(fact is not None and fact is not back and (fact["path"], fact["row"]) not in taken and _book(fact) == _book(back)
                   and _printed(fact) != _printed(original) and fact["time"]
                   and (_serial(back["number"]) or original["time"][:10] <= fact["time"][:10] <= back["time"][:10]) for fact in bearers)

    def returned_past(back, rows):
        """The payment of another party, as written, that a row written as a reversal returns the balance past, or None
        (rulings of 2026-12-27): ``restored``, and no other payment of the amount in the week before may be the one. An
        earlier one is not where its balance says that the money did not come back past it and the balances run from it
        to the payment without a gap. Nor may a free row of the amount before it name the party of the reversal or bear
        its number, or one nobody can read be the payment."""
        if not back.get("reversal") or ledgers.balance(back) is None:
            return None
        earlier = rows[:bisect_right(rows, ledgers.moment(back), key=ledgers.moment)][::-1]
        before = [fact for fact in takewhile(lambda fact: _days(fact, back) <= ADJACENT_DAYS, earlier)
                  if (fact["path"], fact["row"]) not in taken and not _says(fact)]
        original = next((fact for fact in before if restored(fact, back, before[0])), None)
        if (original is None or another(original, back) or ledgers.stayed(original, back)
                or not follows(original, back) and (ledgers.refuted(original, back) or unlikely(original, back))):
            return None
        if went_on(original, back) or spoken_against(original, back):
            return None
        # One 冲正 its table prints twice takes back one payment, never two.
        if any(mate is not None and _printed(mate) != _printed(original) for mate in (
                partner(copy) for copy in copies[_book(back), True, _printed(back)] if copy is not back)):
            return None

        def named_by(fact):
            return _same_party(fact, back) or numbered(back) and numbered(fact) == numbered(back)
        others = {_printed(fact): fact for fact in before if ledgers.way(fact) == ledgers.way(original) and _printed(fact) != _printed(original)}
        if any(named_by(fact) or ledgers.balance(fact) is None or ledgers.returned(fact, back)
               or (ledgers.moment(fact), ledgers.place(fact)) > (ledgers.moment(original), ledgers.place(original))
               for fact in others.values()):
            return None
        # The balances from the earliest of them run through the later ones.
        if others and not unbroken(min(others.values(), key=lambda fact: (ledgers.moment(fact), ledgers.place(fact))), original):
            return None
        if not _may_be_one(original, back) and (unread(back) or "elsewhere" in back and back["elsewhere"]() or any(
                fact is not original and not _says(fact) and (fact["path"], fact["row"]) not in taken and _printed(fact) != _printed(original)
                and named_by(fact) for fact in earlier)):
            return None
        return original

    def pair(back, original):
        """Of a row printed again, the copy nearest the reversal is taken: each printing keeps its own pair."""
        if back.get("reversal") and not _says(original) and _read_now(back) and not named(back) and not tied(original, back) and (
                ledgers.balance(back) is None or _came_back(original, back, ledgers)):
            # All that may be the one are held against its words first. The nearest stands where they name none.
            fitting = [fact for fact in books.get((_book(back), back["amount"]), ()) if (fact["path"], fact["row"]) not in taken and not _says(fact)
                       and ledgers.way(fact) == ledgers.way(original) and ledgers.moment(fact) <= ledgers.moment(back) and _days(fact, back) <= ADJACENT_DAYS
                       and (_party(fact) == _party(original) or not _party(back)) and not another(fact, back)]
            best = max((_names(back, fact) for fact in fitting), default=(False, 0))
            if any(best) and _names(back, original) != best:
                original = max((fact for fact in fitting if _names(back, fact) == best), key=ledgers.order)
        original = min((other for other in copies[_book(original), _says(original), _printed(original)]
                        if (other["path"], other["row"]) not in taken and other is not back),
                       key=lambda other: abs(other["row"] - back["row"]))
        if _of_another(original, back, ledgers):
            apart_from[back["path"], back["row"]] = original["row"]
            taken.add((back["path"], back["row"]))
            return
        if _by_number_alone(original, back):
            by_case.add((back["path"], back["row"]))
        if not back.get("reversal") and not back.get("uncertain_word") and _read_now(back) and not ledgers.returned(original, back):
            # 冲账 alone is no evidence: without the balance only one issued number on these two postings of the whole case is.
            bearers = {_printed(by_line[back["path"], row]) for row in ledgers.bearing.get((back["path"], back["number"]), ())
                       if (back["path"], row) in by_line}
            if not (_one_number(original, back) and issued_alone(back["number"]) and len(bearers) <= 2 and back.get("borne_by", 2) == 2) and not named(back):
                apart_from[back["path"], back["row"]] = original["row"]
                taken.add((back["path"], back["row"]))
                return
            back["by_number"] = True
        if back.get("reversal") and _read_now(back) and _one_number(original, back) and not _may_be_one(original, back):
            # One number, yet plainly two parties: a party that differs is a doubt no number settles (ruling of 2027-01-02).
            apart_from[back["path"], back["row"]] = original["row"]
            taken.add((back["path"], back["row"]))
            return
        if back.get("reversal") and not back.get("given_back") and other_purpose(back, original, shared=len(
                {row for row in ledgers.bearing.get((back["path"], back["number"]), ()) if row != original["row"]}) > 0) or (
                back.get("uncertain_word") and not back.get("reversal")):
            # Words that leave open whether the row reverses anything take nothing back (``evidence_first`` read the number). It counts beside the payment, and asks.
            apart_from[back["path"], back["row"]] = original["row"]
            taken.add((back["path"], back["row"]))
            return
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
        cites = [fact for fact in rows if fact.get("reversal") and fact.get("original_number") and not named(fact)]
        for back in sorted(cites, key=lambda fact: fact["time"]):
            if (back["path"], back["row"]) not in taken and (original := just_before(back)):
                pair(back, original)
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
    # What stands between two rows may be a pair of any amount: asked once all the others are told, until none is left.
    waiting = [(back, rows) for rows in books.values() for back in rows if back.get("reversal")] if any(
        map(_says, facts)) else []
    waiting.sort(key=lambda item: (ledgers.moment(item[0]), ledgers.place(item[0])) if item[0]["time"] else ("", 0))
    told, loose, waits, past = True, {}, set(), set()
    while told:
        told = False
        for back, rows in waiting:
            if (back["path"], back["row"]) not in taken and (original := returned_past(back, rows)):
                pair(back, original)
                told = True
                if (back["path"], back["row"]) not in found:
                    continue  # Apart after all (``pair``): it counts and asks.
                past.add((back["path"], back["row"]))
                # A pair that rests on such a one between its rows waits with it.
                if "strange" not in back and (not _may_be_one(original, back) or waits and any(
                        (fact["path"], fact["row"]) in waits for fact in between(original, back))):
                    loose[back["path"], back["row"]] = found[back["path"], back["row"]]
                    waits |= {(back["path"], back["row"]), (back["path"], found[back["path"], back["row"]])}
    for rows in books.values() if facts and _read_now(facts[0]) else ():
        _of_one_group(rows, found, taken, ledgers)
    # Plainly two parties, or a pair about such a one, tied by the balance alone: another file may hold a payment to the party named, so only the
    # whole case takes it back (case_reversals, whose facts tell ``strange``). One file names the row and asks.
    # So with a pair that only the number of both ties, where the payment names nobody (``_by_number_alone``): another file may show a third row under it.
    loose.update({key: found[key] for key in by_case if key in found and "borne_by" not in by_line[key]})
    for key, row in loose.items():
        del found[key], found[key[0], row]
    if doubts is not None:
        doubts.update(loose)
        doubts.update({key: row for key, row in apart_from.items() if key not in found and (key[0], row) not in taken})
    if rivals is not None:
        for rows in books.values():
            by_row = {fact["row"]: fact for fact in rows}
            free = [fact for fact in rows if (fact["path"], fact["row"]) not in taken and not _says(fact)]
            for back in rows:
                original = by_row.get(found.get((back["path"], back["row"])))
                if (original is not None and back.get("reversal") and not _says(original) and (fact := equal(original, back, free))
                        and not (_read_now(back) and _came_back(original, back, ledgers) and (
                            _alike_in_all(fact, original) or _names(back, original) > _names(back, fact)))):
                    rivals[fact["path"], fact["row"]] = back["row"]
    return found


def _charges_taken_back(facts):
    """冲正手续费 takes back such a charge (user, 2026-12-24) where one of the same party and amount stands at most a week
    before it and the balance is again what it was before that charge. Beside any other payment the words may as well name what
    the bank asks for a reversal: the row counts and asks (ruling of 2026-12-29)."""
    asked = [fact for fact in facts if not _says(fact) and _pairable(fact) and fact["balance"] is not None and (charge(fact.get("said"), _read_now(fact)) or ("",))[0] == "back"]
    if not asked:
        return facts
    paid, given_back = defaultdict(list), set()
    for fact in facts:
        if not _says(fact) and _pairable(fact) and fact["balance"] is not None and (named := charge(fact.get("said"), _read_now(fact))) and named[0] == "paid":
            paid[_book(fact), fact["amount"]].append((fact, named[1]))
    for back in asked:
        kind = charge(back["said"], _read_now(back))[1]
        for fact, named in paid[_book(back), back["amount"]]:
            ways = _read(fact, {}), _read(back, {})
            if (None not in ways and ways[0] != ways[1] and _same_party(fact, back) and (named == kind or kind in _ANY_CHARGE)
                    and (fact["time"], fact["row"] or 0) < (back["time"], back["row"] or 0) and _days(fact, back) <= ADJACENT_DAYS
                    and Decimal(back["balance"]) - Decimal(fact["balance"]) == Decimal(back["amount"]) * (1 if ways[0] == "out" else -1)):
                given_back.add(id(back))
    return [{**fact, "reversal": True, "offset": False, "uncertain_word": "", "given_back": True} if id(fact) in given_back else fact for fact in facts]


def issued_alone(number):
    """Whether a number is long enough to be one the bank gave out once: six letters or digits. A shorter one counts again each day."""
    return len(re.sub(r"[^0-9A-Za-z]", "", number)) >= 6


def evidence_first(facts, others=()):
    """The facts, each row whose words leave open whether it reverses anything (冲销 货款, 冲正/转账) read as a reversal where
    the table itself proves it (rulings of 2027-01-02): one issued number of six characters or more on exactly two rows,
    whatever became of them (``others``: failed or refused), of one day or the next, or with no other row of the account between them, one amount and currency, the same party on both, the payment
    plainly earlier, and the money turned: the way is the other one, the balance went back, or both print one balance beside a
    party named on both, as a bank does that books neither. ``borne_by``: how many postings of the
    whole case bear the number of a row, where the facts are those of one book (``case_reversals``). Words for paying again make the row the new payment: nothing proves it a reversal."""
    facts = _charges_taken_back(facts)
    if not any(fact.get("uncertain_word") and not fact.get("reversal") for fact in facts):
        return facts
    bearing = defaultdict(list)
    for fact in (*facts, *others):
        if not fact.get("row_number") and not placeholder_number(fact["number"]):
            bearing[fact["path"], fact["number"]].append(fact)

    def proved(back):
        if back.get("row_number") or _RETRY.search(back["uncertain_word"]) or back.get("original_number"):
            return False
        both = bearing.get((back["path"], back["number"]), ())
        if len(both) != 2 or back.get("borne_by", 2) != 2 or not _pairable(back) or not issued_alone(back["number"]):
            return False
        original = next((fact for fact in both if fact is not back), None)
        if (original is None or not any(fact is original for fact in facts) or not _pairable(original) or _says(original)
                or original.get("uncertain_word") or original.get("doubt") or original.get("kept")
                or _book(original) != _book(back) or original["amount"] != back["amount"]
                or not _one_party(original, back) or _of_another(original, back) or "borne_by" not in back and _by_number_alone(original, back) or original.get("midnight") or back.get("midnight")
                or not original["time"] < back["time"]):
            return False
        if _days(original, back) > 1 and any(
                original["time"] <= fact["time"] <= back["time"] for fact in (*facts, *others)
                if fact is not original and fact is not back and fact["time"] and fact["own"] == back["own"]):
            return False
        if None not in (original["balance"], back["balance"]):
            moved = Decimal(back["balance"]) - Decimal(original["balance"])
            if _read(original, {}) and moved == Decimal(back["amount"]) * (1 if _read(original, {}) == "out" else -1):
                return "balance"
            if not moved and back["counter"]:
                return True
        ways = _read(original, {}), _read(back, {})
        # -300.00 出 beside 300.00 出 went the other way too.
        return None not in ways and (ways[0] != ways[1]) != (bool(back["flag"]) and not back["held"] and original["sign"] != back["sign"])
    return [{**fact, "reversal": True, "offset": False, "uncertain_word": "", "by_number": proof != "balance"}
            if fact.get("uncertain_word") and not fact.get("reversal") and (proof := proved(fact)) else fact for fact in facts]


def _told_pairs(facts, ledgers, taken=(), doubts=None, unmoved=(), rivals=None):
    """``_reversal_pairs``, where some rows are marked as taken back (``reversed``: 已冲正 in a mark column). A reversal
    takes back such a row before any other of its table, which the same column leaves unmarked: after two like payments
    the balance returns past the later one whichever came back. Not where it bears the number of a row without the
    mark, or returns the balance past one of a file (``sources``) that marks none. Of two rows marked alike with no
    word for which of them is the reversal, the later takes the earlier back, of one day or the next or where the
    balance returns. ``unmoved``: rows left out as recorded not successful, whose files may mark none but them."""
    unprinted = _settle_unprinted(facts, ledgers, taken) if facts and _read_now(facts[0]) else {}
    taken = {*taken, *unprinted, *((fact["path"], fact["row"]) for fact in facts if fact.get("moved_alike") or fact.get("alike"))}

    def free(fact):
        return (fact["path"], fact["row"]) not in taken
    said = [fact for fact in facts if fact.get("reversed") and _pairable(fact)]
    if not said:
        return unprinted | _reversal_pairs(facts, ledgers, taken, doubts, rivals)
    plain = {(_book(fact), fact["amount"], fact["number"]) for fact in facts
             if not _says(fact) and not fact.get("reversed") and not placeholder_number(fact["number"])}
    marking = {source for fact in (*said, *(fact for fact in unmoved if fact.get("reversed"))) for source in fact.get("sources") or (fact["path"],)}
    silent = defaultdict(list)
    for fact in facts:
        if not _says(fact) and _pairable(fact) and marking.isdisjoint(fact.get("sources") or (fact["path"],)):
            silent[_book(fact), fact["amount"]].append(fact)

    def elsewhere(back):
        return ({(_book(back), back["amount"], number) for number in (back.get("original_number"), back["number"])} & plain
                or any(ledgers.returned(fact, back) and _one_party(fact, back) and fact["time"] <= back["time"]
                       for fact in silent[_book(back), back["amount"]]))
    found = _reversal_pairs([*said, *(fact for fact in facts if fact.get("reversal") and _pairable(fact) and not elsewhere(fact))],
                            ledgers, taken)
    found.update(_reversal_pairs(facts, ledgers, {*taken, *found}, doubts, rivals))
    taken, alike = {*taken, *found}, defaultdict(list)
    for fact in sorted(filter(free, said), key=ledgers.place):
        earlier = alike[_book(fact), fact["amount"]]
        # Of two that moved one way neither takes the other back.
        against = [other for other in earlier[-REACH:] if free(other) and (ledgers.way(other), other["sign"]) != (ledgers.way(fact), fact["sign"])
                   and (_days(other, fact) <= 1 or ledgers.returned(other, fact))]
        if pair := _reversal_pairs([*against, {**fact, "reversal": True}], ledgers) if against else None:
            found.update(pair)
            taken.update(pair)
        else:
            earlier.append(fact)
    return unprinted | found
def _number_reach(fact, back):
    """How far the number a reversal bears or names reaches to a row that failed: "own" where it is that row's; "open"
    where a long number is days old, so that a bank may have given it out again; "" beyond."""
    days = _days(fact, back)
    if days <= (3650 if back.get("original_number") else 1):
        return "own"
    return "open" if days <= ADJACENT_DAYS and _serial(back["number"]) else ""


def _of_failed(facts, failed, ledgers, paired, used=()):
    """``({(path, row): the failed row}, apart)``: each 冲正 whose original, under its own number or the one its text
    names, the table itself says failed. Nothing was paid, so nothing came back and the 冲正 counts nowhere, unless
    the balances say that something moved or leave it open. ``apart``: every such 冲正, counted or not, which takes
    back no other payment, as the second try that went through: only a balance that returns past that one says so."""
    found, apart, waiting, used = {}, set(), defaultdict(list), set(used)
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
                 and _number_reach(fact, back)
                 and (_read(fact, ledgers.majorities) != ledgers.way(back) or fact["sign"] != back["sign"])
                 and not (fact.get("sub") and back.get("sub") and fact["sub"] != back["sub"])
                 and _may_be_one(fact, back)]
        if not alike or taken and (taken["number"] == number or ledgers.returned(taken, back)):
            continue
        apart.add(key)
        # The nearest before it, whichever way the table is printed; a payment is taken back once.
        original = max((fact for fact in alike if (fact["path"], fact["row"]) not in used and _number_reach(fact, back) == "own"),
                       key=_order, default=None)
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
    return (not first.get("row_number") and not placeholder_number(number) and number == second["number"]
            and (bool(_serial(number)) or bool(first["time"] and second["time"]) and first["time"][:10] == second["time"][:10]))


def _instant_clock(fact):
    # The file reader supplies comparison_utc. The case reader already
    # supplies a normalized time and its domain.
    return bool(fact.get("comparison_utc")) or fact.get("basis") == "utc"


def _other_clock_window(fact, taken, back, full_week):
    """Could the other clock place this row in the payment window?

    Allow the full UTC-12 through UTC+14 range only to rule out a rival.
    Do not attach an offset to an original or order two unlike clocks.
    Take differences so even the calendar endpoints remain representable.
    """
    zoned = _instant_clock(fact)
    advance, delay = (12, 14) if zoned else (14, 12)
    when, end = _clock(fact), _clock(back)
    start = end.replace(hour=0, minute=0, second=0, microsecond=0)
    paid_day = _clock(taken).replace(hour=0, minute=0, second=0, microsecond=0)

    def upper(row, stamp):
        if row.get("midnight") and not _instant_clock(row):
            return stamp.replace(hour=row.get("interval_hour", 23), minute=59, second=59, microsecond=999999)
        if not stamp.second and not stamp.microsecond and not row.get("interval_seconds"):
            return stamp.replace(second=59, microsecond=999999)
        return stamp

    if "interval_hour" in fact:
        when = when.replace(hour=fact["interval_hour"])
    when_end, end = upper(fact, when), upper(back, end)
    return (when - end <= timedelta(hours=advance)
            and start - when_end <= timedelta(days=ADJACENT_DAYS, hours=delay)
            and (full_week or paid_day - when_end <= timedelta(hours=delay)))


def _of_waiting(facts, failed, ledgers, paired, spent=frozenset(), known=None, *, case_projection=False, other_clocks=()):
    """The (path, row) of each 冲正 that may as well take back another row than the payment it is paired with, which no
    number and no balance that returns past it tie to it: a row that failed, or whose own status leaves open whether it
    went through, no earlier state of that payment; another payment where the one it is
    paired with is itself so left open; or the row whose number the text of the 冲正 names, or whose
    long number it bears, though that row failed or its account, currency, direction, time or amount does not read.
    It counts and is marked, and that payment counts too (2026-12-24). ``spent``: the rows taken back already. ``known``:
    every pair there is, where only those of ``paired`` are asked for."""
    rivals, bearing, counters = defaultdict(list), defaultdict(list), defaultdict(list)
    tried = {(fact["path"], fact["row"]) for fact in failed}

    def open_(fact):
        """Whether nothing tells if the row went through. A code nobody explains, on every row of a book, asks nothing."""
        return bool(fact.get("doubt")) and ledgers.went(fact) is None and not (
            fact["doubt"] == "status" and ledgers.one_code(_book(fact)))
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
        if fact["time"] and fact["amount"] is not None and ((fact["path"], fact["row"]) in tried or _pairable(fact)):
            rivals[_book(fact), fact["amount"]].append(fact)
    rows, unsure = {(fact["path"], fact["row"]): fact for fact in facts}, set()

    # A second clock cannot select an original, but an open pending
    # movement in its possible range still prevents automatic exclusion.
    mixed = defaultdict(list)
    if other_clocks or (not case_projection and table_structure_reading.reversal_words()
                        and any(f.get("comparison_utc") for f in facts)):
        for fact in other_clocks if case_projection else facts:
            if (_says(fact) or not _pairable(fact) or fact.get("kept") or fact.get("idle")
                    or not case_projection and ((fact["path"], fact["row"]) in spent
                                                or (fact["path"], fact["row"]) in (known or paired))):
                continue
            zoned = _instant_clock(fact)
            mixed[_book(fact)[:3], fact["amount"], zoned].append(fact)

    def opposite(fact, back):
        return _read(fact, ledgers.majorities) != ledgers.way(back) or fact["sign"] != back["sign"]

    def earlier(fact, back):
        if _book(fact) != _book(back) or (fact["path"], fact["row"]) not in ledgers.line:
            # The page order of a failed row, or of one whose book does not read, is not known within a moment.
            moment = ledgers.moment(back)
            return fact["time"][:len(moment)] <= moment
        return (ledgers.moment(fact), ledgers.place(fact)) < (ledgers.moment(back), ledgers.place(back))

    def later(fact, tried):
        """Whether a row stands after one that failed, whose page order within a moment is not known."""
        moment = ledgers.moment(fact)
        return moment > tried["time"][:len(moment)]

    # Per-file interpretation follows its recorded reading. Across files the active
    # competitors are a case finding, even when some receipts predate this rule.
    current = case_projection or table_structure_reading.reversal_words()

    def competes(fact, taken, back, doubted, number):
        """Compare the pending date to the ordinary payment's, whichever was provisionally nearest.
        A copied flag is possible unless the balances rule out that original. Showing which way the
        reversal moved need not show which of two debits it took back."""
        pending, paid = (taken, fact) if doubted else (fact, taken)
        if current and pending.get("doubt") in {"status", "conflict", "asked"}:
            # Even when both statuses are pending, a credit cannot
            # reverse another credit. Balance evidence precedes either flag.
            way = ledgers.way(fact)
            movement = ledgers.reversal_movement(back)
            if (movement and way == movement or ledgers.stayed(fact, back) or ledgers.refuted(fact, back)
                    or ledgers.kept(fact, back) or ledgers.unmoved(fact, back)):
                return False
            # Only a settled payment supplies the date that can rule out
            # a prior pending state. With two unsettled originals the
            # copied flag cannot select one of two eligible movements.
            both_open = doubted and open_(fact)
            if not both_open and pending["time"][:10] < paid["time"][:10] and not (
                    pending["number"] == number and not placeholder_number(number)):
                return False
            return opposite(fact, back) or way == ledgers.way(taken)
        return ((fact["time"][:10] >= taken["time"][:10] or fact["number"] == number and not placeholder_number(number))
                and opposite(fact, back))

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
    for key, partner in paired.items():
        back, taken = rows[key], rows.get((key[0], partner))
        if (taken is None or not back.get("reversal") or taken.get("reversal") or taken.get("reversed")
                or ledgers.returned(taken, back)):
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
        doubted = open_(taken)
        if mixed:
            zoned = _instant_clock(back)
            for other in mixed.get((_book(back)[:3], back["amount"], not zoned), ()):
                same_reference = bool(number and not placeholder_number(number) and other["number"] == number)
                if (not (doubted or other.get("doubt") in {"status", "asked", "conflict"})
                        or _one_number(other, taken) or not _may_be_one(other, back)
                        or other.get("sub") and back.get("sub") and other["sub"] != back["sub"]
                        or not _other_clock_window(other, taken, back, doubted or same_reference)):
                    continue
                way = _read(other, ledgers.majorities)
                if (way != ledgers.reversal_movement(back)
                        and (opposite(other, back) or way == ledgers.way(taken))):
                    unsure.add(key)
                    break
        for fact in rivals.get((_book(back), back["amount"]), ()):
            place = fact["path"], fact["row"]
            if place in spent or place not in tried and (fact is taken or place in (known or paired) or not doubted and not open_(fact)):
                continue
            if (earlier(fact, back) and _days(fact, back) <= ADJACENT_DAYS and not _one_number(fact, taken)
                    and not (fact.get("sub") and back.get("sub") and fact["sub"] != back["sub"])
                    and _may_be_one(fact, back)
                    and (not later(taken, fact) and opposite(fact, back) if place in tried
                         else competes(fact, taken, back, doubted, number))
                    # Where the balances about it show the money come back, a row that moved none is not what it takes back.
                    and not (place in tried and ledgers.came(back, tried, (taken,)))):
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
    waits: str = ""
    failed: bool = False
    zoned: bool = False
    interval_seconds: bool = False


def two_ended(facts, numbers=(), *, plan=None, page_pairs=None):
    """The pairs and marks of a table that writes both ends of every row, {"direction", "marks"}, or None.

    ``numbers``: (path, number) of the rows that failed or were not read; those are no original, though where nothing
    tells one that ``failed`` from the payment before it, neither is taken. No balance speaks here, so a
    冲正 takes back a row between its two ends: the one its text names, else one of its own number, and only where no
    other row of the table bears that number the nearest of its day, else the only one before it. A minus copies the
    payment's ends; a plain amount may copy them or turn them, and where rows of both ways stand before it, neither
    is taken."""
    if not any(fact.reversal for fact in facts):
        return None
    if plan is not None:
        from . import two_ended_reversals
        return two_ended_reversals.resolve(facts, numbers, plan, page_pairs=page_pairs)
    # A status nobody explains, the same on every row of the table, tells none from another.
    states = defaultdict(set)
    for fact in facts:
        if not fact.failed:
            states[fact.path].add(fact.waits)
    facts = [fact._replace(waits="") if fact.waits and (fact.reversal or len(states[fact.path]) == 1) else fact for fact in facts]
    pending = defaultdict(list)
    for fact in facts:
        if (fact.waits or fact.failed and not fact.reversal) and any(fact.ends):
            # An end left blank speaks for no other party.
            pending[fact.path, fact.currency, fact.amount, frozenset(fact.ends) if all(fact.ends) else None].append(fact)
    groups, bearing, direction, marks = defaultdict(list), defaultdict(set), {}, {}
    for key in numbers:
        bearing[key].add("")
    facts = [fact for fact in facts if not fact.failed]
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
        """Whether another row, no earlier state of the original, may as well be what the reversal takes back: one that
        failed or whose status is open; any, where the original's is."""
        rivals = [fact for ends in (frozenset(back.ends), None) for fact in pending.get((back.path, back.currency, back.amount, ends), ())]
        if original.waits:
            rivals += [fact for fact in groups[back.path, back.currency, back.amount, frozenset(back.ends)]
                       if not fact.waits and not fact.reversal and not fact.negative and free(fact)]
        return any(fact is not original and free(fact)
                   and (original.time <= fact.time <= back.time if fact.failed else
                        (fact.time, fact.row) < (back.time, back.row) and fact.time[:10] >= original.time[:10])
                   and _apart(fact, back) <= ADJACENT_DAYS
                   and all(not end or end == own or not back.negative and end in back.ends for end, own in zip(fact.ends, back.ends))
                   and (placeholder_number(fact.number) or fact.number != original.number) for fact in rivals)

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
                pair(back, next((fact for fact in reversed(near) if not fact.waits), near[-1]))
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
    ledgers whose balance falls with money in, as a debt does. ``constant``: the rows of ledgers whose one flag
    tells no direction (flagged_books). ``idle``: those of the facts recorded as not successful."""

    def __init__(self, facts, majorities, owing=frozenset(), constant=frozenset(), failed=(), idle=()):
        self.majorities, self.owing, self.constant = majorities, owing, constant
        self.unpaid = {(fact["path"], fact["row"]) for fact in idle}
        # The rows that bear each number, and those the table could not place in an account or a time.
        self.bearing, self.loose = defaultdict(set), defaultdict(list)
        for fact in (*facts, *failed):
            if not fact.get("reversal") and not placeholder_number(fact["number"]):
                self.bearing[fact["path"], fact["number"]].add(fact["row"])
        for fact in facts:
            if not fact["time"] or not fact["own"]:
                self.loose[fact["path"]].append(fact["row"])
        self.given, self._lines, self._numbers = facts, None, None
        self.rows, self.read, self.codes, self.clocked, self.dated, self.courses = defaultdict(list), {}, {}, {}, {}, {}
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
        for run, later in zip(runs, [*runs[1:], []]):
            end, before = start + len(run), rows[max(start - 1, 0):start]
            if (len(run) > 1 and later and self.follows([*before, *run]) < len(before) + len(run) - 1 == self.follows([*before, *run[::-1]])
                    # Of a whole day without clocks, any one row may follow by chance.
                    and (any(self.follows([run[0], *way]) == len(way) for way in (later, later[::-1]))
                         or len(self.moment(later[0])) > 10 and any(self.follows([run[0], fact]) for fact in later))):
                rows[start:end] = run[::-1]
            elif (len(run) > 1 and before and any(fact["flag"] == "out" and fact["sign"] == "-" for fact in run)
                    # 出 beside a minus may have moved either way: the amounts alone must close, one way only.
                    and self.joins([*before, *run[::-1], *later[:1]]) and not self.joins([*before, *run, *later[:1]])):
                rows[start:end] = run[::-1]
            start = end

    def joins(self, rows):
        """Whether every row moves the balance of the one before to its own by its amount, either way."""
        return all(None not in (self.balance(one), self.balance(two), two["amount"])
                   and abs(self.balance(two) - self.balance(one)) == abs(Decimal(two["amount"])) for one, two in zip(rows, rows[1:]))

    def course(self, back):
        """The rows of the second of a row, and for every order in which their balances run on from a row of the moment
        before through all of them the rows that stand before it, one bit each, and the ways it moves the balance in
        them; None and no way where no order does or there are too many to weigh. Where a row of the next moment runs on
        from a balance of the second, an order that ends on another balance is none (2026-12-27). The rows of a second are steps from one balance to the next, so few orders are open even in
        a long one."""
        key = _book(back), back["time"]
        if key not in self.courses:
            rows, times, _ = self.clocks(key[0])
            first, last = bisect_left(times, back["time"]), bisect_right(times, back["time"])
            earlier, run = rows[bisect_left(times, times[first - 1]):first] if first else [], rows[first:last]
            later = self.next_rows(key[0], back["time"][:10], rows[last:bisect_right(times, times[last])] if last < len(times) else [])
            asked = earlier and self.weighable(run)
            # Where the second before has an order of its own, this one goes on from the row that ends it.
            ended, start = earlier, bisect_left(times, times[first - 1]) if first else 0
            if asked and len(earlier) > 1:
                ended = self.closing(rows[bisect_left(times, times[start - 1]):start] if start else [], earlier)
            passages, stayed = self.passages(ended, run, later) if asked and ended else (None, False)
            proven = passages is not None
            if asked and not proven and ended is not earlier:
                passages, stayed = self.passages(earlier, run, later)
            once = list({_printed(fact): fact for fact in run}.values())
            if asked and passages is None and len(once) < len(run):
                # A row printed again moved nothing: where the second ends is told without it.
                closes, without = self.passages(earlier, once, later)
                if closes and stayed:
                    passages = self.passages(earlier, run, [])[0]
                stayed = without or stayed and not closes
            self.courses[key] = run, passages, stayed, proven
        run, passages, *_ = self.courses[key]
        found = next((passages[at] for at, fact in enumerate(run) if fact["row"] == back["row"]), None) if passages else None
        return run, *(found or (None, set()))

    def within(self, first, last):
        """The rows of a book from the moment of one row to that of another, the two aside."""
        rows, low, high = self.rows[_book(last)], self.moment(first), self.moment(last)
        start, end = bisect_left(rows, low, key=self.moment), bisect_right(rows, high, key=self.moment)
        return [fact for fact in rows[start:end] if fact is not first and fact is not last]

    def stood(self, fact):
        """Whether a row beside it left what stood before a payment, or no row stands before it."""
        before = self.beside(fact)
        return not self.place(fact) or self.balance(fact) - self.change(fact, self.way(fact)) in before

    def twice(self, original, back):
        """Whether the rows about a payment and its reversal go on as if both had moved the money one way."""
        rows = self.rows[_book(back)]
        first, last = sorted((self.place(original), self.place(back)))
        start = next((place for place in range(first - 1, max(first - 65, -1), -1) if self.balance(rows[place]) is not None), None)
        end = next((place for place in range(last + 1, min(last + 65, len(rows)))
                    if self.ordinary(rows[place]) and self.balance(rows[place]) is not None), None)
        if start is None or end is None or last - first > REACH:
            return False
        moves = [fact for fact in rows[start + 1:end + 1] if fact["amount"] and (fact is back or self.ordinary(fact))]
        return self.balance(rows[start]) + sum(self.change(fact, self.way(fact)) for fact in moves) == self.balance(rows[end])

    def weighable(self, run):
        return len(run) <= COURSE_ROWS and all(fact["amount"] and self.balance(fact) is not None for fact in run)

    def closing(self, earlier, run):
        """The rows that end a second in the orders its balances allow, a row printed again asked once; [] where none do."""
        run = list({_printed(fact): fact for fact in run}.values())
        passages = self.passages(earlier, run, [])[0] if earlier and self.weighable(run) else None
        whole = (1 << len(run)) - 1
        return [fact for at, fact in enumerate(run) if whole ^ 1 << at in passages[at][0]] if passages else []

    def next_rows(self, book, day, later):
        """The rows of which one is the next after a second of a day: those of the next clock, and those that write
        the day alone up to its day, or of the next such day where no clock follows."""
        if book not in self.dated:
            self.dated[book] = sorted((fact for fact in self.rows[book] if fact.get("midnight")), key=lambda fact: fact["time"][:10])
        dated = self.dated[book]
        first = bisect_left(dated, day, key=lambda fact: fact["time"][:10])
        if not dated[first:first + 1]:
            return later
        after = bisect_right(dated, day, key=lambda fact: fact["time"][:10])
        until = later[0]["time"][:10] if later else dated[min(after, len(dated) - 1)]["time"][:10]
        return [*later, *dated[first:bisect_right(dated, until, key=lambda fact: fact["time"][:10])]]

    def stayed(self, original, back):
        """Whether the row after the second of a payment and its reversal shows that the money stayed out: the balances
        of the second run on in some order, but in none that ends where the next moment goes on (2026-12-27)."""
        if original["time"] != back["time"] or original.get("midnight") or back.get("midnight"):
            return False
        self.course(back)
        return self.courses[_book(back), back["time"]][2]

    def passages(self, earlier, run, later):
        """[({the rows passed before each row, one bit each}, {the ways it moves})] over every order of ``course``, or
        None; and whether there are orders, but none that ends where the next moment goes on."""
        starts, whole = {self.balance(fact) for fact in earlier}, (1 << len(run)) - 1
        after = [[at for at, fact in enumerate(run) if fact is not one and self.follows([one, fact])] for one in run]
        ends = ({at for at, fact in enumerate(run) if any(self.follows([fact, next_row]) for next_row in later)}
                or set(range(len(run))))

        def ways(fact, stood):
            """The ways the row may move one of these balances to its own: a reversal either way, another as it reads."""
            read = ("in", "out") if _says(fact) else (_read(fact, self.majorities),)
            return {way for way in read if way and self.balance(fact) - self.change(fact, way) in stood}
        opened = [at for at, fact in enumerate(run) if ways(fact, starts)]
        # Every state is the rows passed and the last of them. Forward to all that can be reached, then back from the whole.
        found, waiting = {}, [(1 << at, at) for at in opened]
        found.update(dict.fromkeys(waiting))
        while waiting:
            passed, at = waiting.pop()
            found[passed, at] = steps = [(passed | 1 << to, to) for to in after[at] if not passed >> to & 1]
            for step in steps:
                if step not in found:
                    if len(found) == COURSE_STATES:
                        return None, False
                    found[step] = None
                    waiting.append(step)
        through, before = set(), [(set(), set()) for _ in run]
        for state in sorted(found, key=lambda state: -state[0].bit_count()):
            steps = [step for step in found[state] if step in through]
            if steps or state[0] == whole and state[1] in ends:
                through.add(state)
                passed, at = state
                before[at][0].add(passed & ~(1 << at))
                for _, to in steps:
                    before[to][1].update(ways(run[to], {self.balance(run[at])}))
                if passed == 1 << at:
                    before[at][1].update(ways(run[at], starts))
        return (before, False) if through else (None, any(passed == whole for passed, _ in found))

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

    def order(self, fact):
        """Where a row stands in its book: by its printed second, then by the balances and the page. The nearest earlier
        payment is the last before by this order, wherever the file lists it."""
        return self.moment(fact), self.place(fact)

    def next_to(self, original, back):
        """Whether the reversal stands just after the row, no row between that could not be read, and neither its text
        nor its number is of another row."""
        named, (first, last) = back.get("original_number"), sorted((original["row"], back["row"]))
        return (self.place(back) - self.place(original) == 1 and (not named or named == original["number"])
                and not self.bearing.get((back["path"], back["number"]), set()) - {original["row"]}
                and not any(first < row < last for row in self.loose.get(back["path"], ())))

    def closes(self, fact, owed=False):
        """The ways ("in", "out") a row may have moved for the balances about it to close: from the last one before it
        to its own, or to the first after it where it states none. Another 出 with a minus among them may have moved
        either way, whatever its text says. Empty where no way closes; {None} where too many of them were not weighed.
        ``owed``: the balances are money owed. A row these ledgers leave out, printed again, closes nothing."""
        if (fact["path"], fact["row"]) not in self.line:
            return set()
        rows, place = self.rows[_book(fact)], self.place(fact)
        start = next((at for at in range(place - 1, max(place - 65, -1), -1) if self.balance(rows[at]) is not None), None)
        end = next((at for at in range(place, min(place + 65, len(rows))) if self.balance(rows[at]) is not None), None)
        if start is None or end is None:
            return set()
        key = _book(fact), start, end, owed
        if key not in self.spans:
            moved = self.balance(rows[end]) - self.balance(rows[start])
            self.spans[key] = self.span(rows[start + 1:end + 1], -moved if owed else moved)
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
        """The way a row is read: a code, a bare amount or a flag every row writes says none, so its balance does
        where it can."""
        unsaid = not fact["flag"] and not fact["column"] or (fact["path"], fact["row"]) in self.constant
        return unsaid and self.went(fact) or _read(fact, self.majorities)

    def facts_by_line(self):
        if self._lines is None:
            self._lines, self._numbers = {(fact["path"], fact["row"]): fact for fact in self.given}, defaultdict(list)
            for fact in self.given:
                self._numbers[fact["path"], fact["number"]].append(fact)
        return self._lines

    def under(self, key):
        """The rows that bear a number, whatever their book or amount."""
        self.facts_by_line()
        return self._numbers.get(key, ())

    def reversal_movement(self, back):
        """The way a reversal went by its balance: in the one order its second allows, else as the page has it. An order
        that goes on from no known end of the second before, as where a row is missing, says nothing against the page."""
        _, before, ways = self.course(back)
        went = self.went(back)
        return next(iter(ways)) if before and len(ways) == 1 and (went is None or self.moving(back)) else went

    def moving(self, back):
        """Whether the balances of the second before a row and of its own prove that it moved money, though the row above
        it on the page leaves its balance too: the page printed the second before in another order."""
        return self.course(back)[1] is not None and self.courses[_book(back), back["time"]][3]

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

    def ordinary(self, fact):
        """Whether a row is a payment or a receipt that went through and takes nothing back. A code
        nobody explains, the same on every row of the book (00), tells none from another; 处理中 on this one does."""
        return (fact["sign"] in {"+", "-"} and not _says(fact) and fact["status"] != "other"
                and (fact["path"], fact["row"]) not in self.unpaid
                and (fact.get("doubt") in {None, "unexplained"} or fact["doubt"] == "status" and self.one_code(_book(fact))))

    def one_code(self, book):
        if book not in self.codes:
            codes = {fact.get("state") for fact in self.rows[book]}
            self.codes[book] = len(codes) == 1 and None not in codes
        return self.codes[book]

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

    def came(self, back, idle, originals=()):
        """Whether the balances around a reversal that writes none show its amount to have moved with it (True), or not
        to (False); None where the rows between them do not add up either way, or another reversal among them writes no
        balance either. ``idle``: the (path, row) of rows that moved nothing. ``originals``: what moved came back
        against one of them."""
        if self.balance(back) is not None:
            return None
        rows, at = self.rows[_book(back)], self.place(back)
        start = next((place for place in range(at - 1, max(at - 65, -1), -1) if self.balance(rows[place]) is not None), None)
        end = next((place for place in range(at + 1, min(at + 65, len(rows))) if self.balance(rows[place]) is not None), None)
        if start is None or end is None:
            return None
        others = [fact for fact in rows[start + 1:end + 1] if fact is not back and (fact["path"], fact["row"]) not in idle]
        if any(fact["amount"] is None or _says(fact) and self.balance(fact) is None for fact in others):
            return None
        left = self.balance(rows[end]) - self.balance(rows[start]) - sum(self.change(fact, self.way(fact)) for fact in others)
        if not left:
            return False
        ways = {_turned(self.way(fact)) for fact in originals if self.way(fact)} or {"in", "out"}
        return True if left in {self.change(back, way) for way in ways} else None
    def idle(self, failed, back):
        """Whether the balances show that nothing moved from a payment that failed to its reversal, or no balance is
        left to ask: the one before the reversal, or the failed row's own, carries on to the reversal's, else to the
        first after it."""
        def on(running, between):
            return running + sum(self.change(fact, self.way(fact)) for fact in between if self.ordinary(fact))
        rows, place = self.rows[_book(back)], self.place(back)
        # What a failed row prints may be the debit it was given back.
        start = next((at for at in range(place - 1, max(place - 65, -1), -1)
                      if self.balance(rows[at]) is not None and (rows[at]["path"], rows[at]["row"]) not in self.unpaid), None)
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
        if balance is None or fact["amount"] is None:
            return None
        for before in ({self.above(fact)}, self.beside(fact)):
            ways = [way for way in ("in", "out") if balance - self.change(fact, way) in before]
            if len(ways) == 1:
                return ways[0]
        return None

    def step(self, fact):
        """What the balance moved by from the row above, where that is the row's own amount one way or the other."""
        balance, above = self.balance(fact), self.above(fact)
        moved = None if None in (balance, above) else balance - above
        return moved if moved and fact["amount"] and abs(moved) == Decimal(fact["amount"]) else None

    def equal_steps(self, original, back):
        """The opening balance and both changes must be consecutive in one ledger."""
        at = self.place(original)
        if not at or self.place(back) != at + 1:
            return False
        opening = self.rows[_book(original)][at - 1]
        # Clock order can omit an unplaced row. Never bridge a gap on the
        # page or borrow a close from a different card of the same account.
        stride = original["row"] - opening["row"]
        if abs(stride) != 1 or back["row"] - original["row"] != stride:
            return False
        rows = opening, original, back
        if (not original["currency"] or not _ledger(opening) == _ledger(original) == _ledger(back)
                or len({row.get("card") for row in rows}) != 1):
            return False
        # An unrelated date-only entry can put a whole day in page order.
        # Verify the actual clocks, already normalized for an instant ledger.
        if not opening["time"] <= original["time"] <= back["time"]:
            return False
        banks = {row["interval_bank"] for row in rows if row.get("interval_bank")}
        for row in rows:
            if row.get("unresolved_opening") or row.get("midnight"):
                return False
            if row.get("open_currency") or row.get("interval_currency_conflict") or row.get("interval_alternatives"):
                return False
            banks.update(row.get("interval_banks", ()))
        if len(banks) > 1:
            return False
        start, middle, end = map(self.balance, rows)
        if None in (start, middle, end) or middle == start or middle - start != end - middle:
            return False
        # A declared opening takes precedence over the preceding close.
        # The witness is the raw change in balance, even for a debt book.
        declared = any(row.get("before_balance") is not None for row in rows)
        step = middle - start
        movement = "in" if step > 0 else "out"
        for row, previous in ((original, start), (back, middle)):
            before = row.get("before_balance")
            if declared and (before is None or Decimal(before) != previous):
                return False
            if row.get("witness") not in (None, movement) or abs(step) != Decimal(row["amount"]):
                return False
        return True

    def returned(self, original, back):
        """Whether the reversal leaves what stood before its original."""
        paid, left = self.balance(original), self.balance(back)
        return left is not None and (left in self.beside(original, back) if paid is None else
                                     paid - self.change(original, self.way(original)) == left)

    def clocks(self, book):
        """The rows of a book by the clock alone, their times, and the rows that bear each number. Kept: a table with a
        mark column pairs its rows in many small calls."""
        if book not in self.clocked:
            rows, bearing = sorted((fact for fact in self.rows[book] if not fact.get("midnight")), key=lambda fact: fact["time"]), defaultdict(list)
            for fact in self.rows[book]:
                if not fact.get("reversal") and not placeholder_number(fact["number"]):
                    bearing[fact["number"]].append(fact)
            self.clocked[book] = rows, [fact["time"] for fact in rows], bearing
        return self.clocked[book]

    def led(self, back):
        """The balances a reversal may follow by the clock: of the last moment before it and of its own, but for a row
        of its own that follows from it, as where the amount is paid again."""
        if back.get("midnight"):
            return set()
        rows, times, _ = self.clocks(_book(back))
        first, last, left = bisect_left(times, back["time"]), bisect_right(times, back["time"]), self.balance(back)
        beside = [fact for fact in rows[first:last] if (fact["path"], fact["row"]) != (back["path"], back["row"]) and not (
            fact["amount"] and self.balance(fact) is not None and self.balance(fact) - self.change(fact, self.way(fact)) == left)]
        return {self.balance(fact) for fact in [*(rows[bisect_left(times, times[first - 1]):first] if first else ()), *beside]} - {None}

    def adrift(self, fact):
        """Whether a row writes a balance that neither follows from one before it nor leads to one after it, on the page
        or by the clock: the balances do not run there. Not told of a row without a clock, nor where none stands before."""
        balance, rows, place, before = self.balance(fact), self.rows[_book(fact)], self.place(fact), self.beside(fact)
        if (balance is None or fact.get("midnight") or not before or balance - self.change(fact, self.way(fact)) in before
                or self.step(fact) is not None or place + 1 < len(rows) and self.step(rows[place + 1]) is not None):
            return False
        clocked, times, _ = self.clocks(_book(fact))
        first, last = bisect_left(times, fact["time"]), bisect_right(times, fact["time"])
        later = clocked[first:bisect_right(times, times[last]) if last < len(times) else last]
        return not any(row["amount"] and (row["path"], row["row"]) != (fact["path"], fact["row"])
                       and self.balance(row) is not None and self.balance(row) - self.change(row, self.way(row)) == balance for row in later)

    def unclosed(self, original, back):
        """Whether the reversal writes a balance that neither returns to before the original nor moves by the amount
        from the row above it, or gives the money back to one it may follow by the clock (``led``), where the original
        or the row above writes a balance as well."""
        left = self.balance(back)
        return (left is not None and (self.balance(original), self.above(back)) != (None, None)
                and not self.returned(original, back) and self.step(back) is None
                and left + self.change(original, self.way(original)) not in self.led(back))

    def refuted(self, original, back):
        """Whether the balances say the original moved the other way, or both rows moved the money one way."""
        if original.get("sub") and back.get("sub") and original["sub"] != back["sub"]:
            return True
        if None not in (steps := [self.step(original), self.step(back)]) and steps[0] == steps[1]:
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
    return bool(fact["own"] and fact["time"] and fact["sign"] in {"+", "-"} and fact["status"] != "other"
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


def _name(fact):
    """The name of the counterparty, or "" where its cell holds none: mostly digits, or the row's own summary again, as a bank
    prints a terminal and a shop in both (ruling of 2027-01-02, F21). A name of letters alone stays a name beside a summary that repeats it."""
    name = fact.get("counter_name") or ""
    digits = sum(map(str.isdigit, name))
    if digits and digits * 2 > len(re.findall(r"[^\W_]", name)):
        return ""
    said = fact.get("said") or ""
    if name and said and (digits or not _HOW_ONLY.sub("", name)) and _party_text(name) in map(_party_text, (said, *said.split("；"))):
        return ""
    return name


def _one_party(first, second):
    """Whether two rows name one counterparty, as the strict pairing reads it, or one of them names none."""
    # The first of account and name that both write decides; a name may be written two ways beside one account.
    party = "counter" if first.get("counter") and second.get("counter") else "counter_name" if first.get("counter_name") and second.get("counter_name") else None
    names = (first["counter"], second["counter"]) if party == "counter" else (_name(first), _name(second)) if party else ("", "")
    if not all(names):
        return True
    names = sorted(names, key=len)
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
    names = [_party_text(_name(fact)) for fact in (first, second)]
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


# A product a bank sells, named where the counterparty stands: no person and no company.
_PRODUCT = re.compile("理财|基金|存款|存单|国债|债券|信托|贵金属|黄金|保险|产品|申购|赎回|认购")
_CARD = re.compile(r"62\d{14,17}")


def _plain_party(fact):
    """Whether a row names a person or a company as its counterparty, by name or by a bank card: not a subject of the bank's
    books (a clearing account), a bank, a product, nor the account itself."""
    name, number = _party_text(_name(fact)), _party_text(fact.get("counter"))
    if number and number in {_party_text(fact.get("own")), _party_text(fact.get("card"))}:
        return False
    if name:
        return not (_SUBJECT.search(name) or _BANK.search(name) or _PRODUCT.search(name) and not _WHOLE.search(name)) and bool(re.search(r"[^\W\d_]", name))
    return bool(_CARD.fullmatch(number))


def _across_clocks(facts, paired, ledgers):
    """{key: the other row} of the pairs of one file whose halves write their time with a zone and without one (ruling of
    2027-01-02, fault 40): the two clocks are never compared, but one page prints both rows. A written reversal takes back the one
    payment of its amount that stands before it on the page, where its balance follows from the row before it and it moves the money
    the other way. Two such payments, a balance that does not follow or another party: nothing is paired, and the 冲正 asks."""
    books = defaultdict(list)
    for fact in facts:
        if fact["own"] and fact["time"]:
            books[_book(fact)[:3]].append(fact)
    found = {}
    for rows in books.values():
        if len({_instant_clock(fact) for fact in rows}) < 2:
            continue
        rows = sorted(rows, key=lambda fact: fact["row"])
        free = [at for at, fact in enumerate(rows) if (fact["path"], fact["row"]) not in paired and _pairable(fact)]
        for at in free:
            back = rows[at]
            if not back.get("reversal") or back.get("offset") or not _read_now(back) or (back["path"], back["row"]) in found:
                continue
            ways = []
            for step in (-1, 1):  # The page runs down or up in time.
                if not 0 <= at + step < len(rows):
                    continue
                now, before = ledgers.balance(back), ledgers.balance(rows[at + step])
                if None in (now, before) or now == before or abs(now - before) != Decimal(back["amount"]):
                    continue
                day = date.fromisoformat((back.get("printed_time") or back["time"])[:10])

                def near(fact):
                    days = (day - date.fromisoformat((fact.get("printed_time") or fact["time"])[:10])).days
                    return 0 <= days <= ADJACENT_DAYS
                paid = [rows[other] for other in free if (other - at) * step > 0 and not _says(rows[other])
                        and (rows[other]["path"], rows[other]["row"]) not in found and rows[other]["amount"] == back["amount"] and near(rows[other])]
                ways.append((now - before, paid))
            if len(ways) != 1 or len(ways[0][1]) != 1:
                continue
            (moved, [original]) = ways[0]
            # Money in raises a balance, and lowers what is owed.
            if (ledgers.change(original, ledgers.way(original)) != -moved if ledgers.way(original) in {"in", "out"} else True):
                continue
            if (_instant_clock(original) == _instant_clock(back) or _of_another(original, back) or not _may_be_one(original, back)
                    or original.get("sub") and back.get("sub") and original["sub"] != back["sub"]):
                continue
            found[back["path"], back["row"]] = original["row"]
            found[original["path"], original["row"]] = back["row"]
    return found


def _of_another(original, back, ledgers=None):
    """Whether a reversal names a party of its own who is not the one of the payment, or whom the payment does not name
    (rulings of 2027-01-02): it never takes that payment back, whatever its word and however the balances run, for an equal amount paid right
    after a receipt always restores the balance. Only the payment's own number, named in the text or borne by a written reversal, says
    that it does all the same; of two parties plainly two, not even the number both bear. A number so borne is one the bank issued,
    and stands on these two rows alone in the file and in the case: a batch or a counter of the day names no payment. ``ledgers`` is
    left out where the caller has counted them."""
    if not _plain_party(back) or not _read_now(back):
        return False
    if named := back.get("original_number"):
        if not placeholder_number(original["number"]) and not _another_number(named, original["number"]):
            return False
    if _plain_party(original):
        return not _may_be_one(original, back)
    if original.get("counter") and _party_text(original["counter"]) == _party_text(back.get("counter")):
        return False
    if not back.get("reversal") or not _one_number(original, back) or not issued_alone(back["number"]) or back.get("borne_by", 2) > 2 or (
            re.sub(r"\D", "", back["number"]) in {(fact["time"] or "")[:10].replace("-", "") for fact in (original, back)}):
        return True
    if ledgers is None or "borne_by" in back:  # The whole case has gathered the prints of each posting and counted.
        return False
    bearing = ledgers.under((back["path"], back["number"]))
    return len({fact["row"] for fact in bearing} | ledgers.bearing.get((back["path"], back["number"]), set())) > 2


def _reprinted(original, back):
    """Whether a row of another file may be the very reversal, printed there without its word: one second, number, flag, sign and
    balance. Taken for its payment all the same, its number names it no more than an equal payment before it."""
    return ("strange" in back and not original.get("midnight") and all(original[key] == back[key] for key in ("time", "number", "flag", "sign", "balance"))
            and not placeholder_number(back["number"]) and {*original.get("sources", ())}.isdisjoint(back.get("sources", ())))


def _by_number_alone(original, back):
    """Whether nothing but the number both bear lets a reversal that names a party take this payment back. A third posting under it
    anywhere ends that, so only the whole case decides it, where ``borne_by`` counts them."""
    return not back.get("original_number") and _of_another(original, {**back, "number": ""})


def _same_party(first, second):
    """Whether both rows name a counterparty, and the same one."""
    return bool(first.get("counter") and second.get("counter") or _name(first) and _name(second)) and _one_party(first, second)


def _days(first, second):
    return (date.fromisoformat(second["time"][:10]) - date.fromisoformat(first["time"][:10])).days


def _party(fact):
    return fact["counter"] or _name(fact) or None


def reversal_questions(facts, paired, ledgers, *, check_steps, idle=()):
    """``((path, row), the row it may belong to or None, why)`` of each row that names a reversal, counts and is proved none:
    in one file and over the whole case alike. Whatever keeps it from its payment (one second, a number on four rows, no equal
    payment at all), it asks (rulings of 2027-01-02)."""
    found = {}
    for fact in facts:
        key = fact["path"], fact["row"]
        if fact.get("moved_alike") and key not in paired and (_says(fact) or fact.get("uncertain_word")):
            found[key] = fact["moved_alike"], MOVED_ALIKE.format(fact["moved_alike"])
        elif fact.get("alike") and key not in paired:
            found[key] = fact["alike"], MENTION_ONLY.format(fact["alike"])
    for key, row in _mentioned_beside(facts, paired, ledgers, check_steps=check_steps, idle=idle):
        found.setdefault(key, (row, MENTION_ONLY.format(row)))
    for key, row in _under_its_number(facts, paired, ledgers):
        found.setdefault(key, (row, MENTION_ONLY.format(row)))
    kinds = _names_of_kinds(facts, ledgers)
    for fact in facts:
        key = fact["path"], fact["row"]
        if (fact.get("uncertain_word") and not fact.get("reversal") and key not in paired and _pairable(fact) and fact["uncertain_word"] not in kinds
                # 冲正后重付 is the new payment, and a debt called off asks beside an equal payment alone.
                and not _RETRY.search(fact["uncertain_word"]) and not of_a_debt(fact["uncertain_word"])):
            found.setdefault(key, (None, MENTION_ALONE))
    return [(key, *value) for key, value in found.items()]


# From how many rows on one text may be the name of a kind of posting: two or three rows may each be a reversal.
_KIND_ROWS = 4


def _names_of_kinds(facts, ledgers):
    """The texts that name a kind of posting and say nothing of a row (ruling of 2027-01-02): one text, word for word, on rows
    of both directions, most of them without an equal payment of the other way in the week before, where the book reaches
    back at all. Such a row asks only beside an equal payment. A word on a few rows speaks of those rows."""
    texts = defaultdict(list)
    for fact in facts:
        if fact.get("uncertain_word") and not fact.get("reversal") and _pairable(fact) and (fact["path"], fact["row"]) in ledgers.line:
            texts[fact["uncertain_word"]].append(fact)
    texts = {text: rows for text, rows in texts.items() if len(rows) >= _KIND_ROWS and {"in", "out"} <= {ledgers.way(fact) for fact in rows}}
    if not texts:
        return set()
    wanted = {(_book(fact), fact["amount"]) for rows in texts.values() for fact in rows}
    begins, equal = {}, defaultdict(list)
    for fact in facts:
        if fact["time"]:
            begins[_book(fact)] = min(begins.get(_book(fact), fact["time"]), fact["time"])
            if (key := (_book(fact), fact["amount"])) in wanted and not fact.get("uncertain_word") and not _says(fact) and _pairable(fact):
                equal[*key, ledgers.way(fact)].append(fact)

    def covered(fact):
        return _days({**fact, "time": begins[_book(fact)]}, fact) >= 1

    def has_payment(fact):
        return any(other["time"] <= fact["time"] and _days(other, fact) <= ADJACENT_DAYS for other in equal[_book(fact), fact["amount"], _turned(ledgers.way(fact))])
    kinds = set()
    for text, rows in texts.items():
        known = [fact for fact in rows if covered(fact)]
        if len(known) >= _KIND_ROWS and 2 * sum(map(has_payment, known)) < len(known):
            kinds.add(text)
    return kinds


def _under_its_number(facts, paired, ledgers):
    """A 冲账 that counts and shares an issued number with an equal payment of the week before, whichever way the two are
    printed: nothing proves it a return, and the number forbids silence."""
    asked = [fact for fact in facts if fact.get("offset") and not fact.get("reversal") and _pairable(fact) and (fact["path"], fact["row"]) not in paired
             and (fact["path"], fact["row"]) in ledgers.line and not placeholder_number(fact["number"])]
    if not asked:
        return
    bearing = defaultdict(list)
    for fact in facts:
        if not _says(fact) and _pairable(fact) and (fact["path"], fact["row"]) not in paired and (fact["path"], fact["row"]) in ledgers.line:
            bearing[_book(fact), fact["amount"], fact["number"]].append(fact)
    for back in asked:
        before = [fact for fact in bearing.get((_book(back), back["amount"], back["number"]), ())
                  if ledgers.moment(fact) <= ledgers.moment(back) and _days(fact, back) <= ADJACENT_DAYS]
        if before:
            yield (back["path"], back["row"]), max(before, key=ledgers.order)["row"]


def _mentioned_beside(facts, paired, ledgers, *, check_steps, idle=()):
    """Only the row with the ambiguous words asks. A later payment, a different
    amount or currency, or an earlier payment over a week away supplies no reason.
    No pairing is inferred from adjacency or from a return to the starting balance. ``idle``: rows that failed or were
    refused; one of the row's own number may be what it speaks of."""
    amounts = defaultdict(set)
    failed = {(_book(fact), fact["amount"], fact["number"]): fact for fact in idle if not placeholder_number(fact["number"]) and fact["time"]}
    for fact in facts:
        if fact.get("uncertain_word") or fact.get("offset") or fact.get("adjusts"):
            amounts[_book(fact)].add(fact["amount"])
    for book, wanted in amounts.items():
        prior = {}
        for fact in ledgers.rows.get(book, ()):
            key = fact["path"], fact["row"]
            if fact["amount"] not in wanted or key in paired or not _pairable(fact) or fact.get("reversal"):
                continue
            way = ledgers.way(fact)
            if (fact.get("uncertain_word") or fact.get("offset") or fact.get("adjusts")) and way:
                # -300.00 出 冲帐 takes 300.00 出 back: the balance tells it, else its minus.
                if fact["sign"] == "-" and fact["flag"] and not fact["held"]:
                    way = ledgers.reversal_movement(fact) or _turned(way)
            if not way:
                continue
            if fact.get("uncertain_word") or fact.get("offset") or fact.get("adjusts"):
                if _RETRY.search(fact.get("uncertain_word") or ""):
                    prior[fact["amount"], way] = fact  # 冲正后重付 is the new payment, here as in ``reversal_questions``.
                    continue
                spent = failed.get((book, fact["amount"], fact["number"]))
                if spent and spent["time"] <= fact["time"] and _days(spent, fact) <= ADJACENT_DAYS:
                    yield key, spent["row"]
                    continue
                other = prior.get((fact["amount"], _turned(way)))
                if other and _days(other, fact) <= ADJACENT_DAYS and not (
                        other.get("sub") and fact.get("sub") and other["sub"] != fact["sub"]):
                    # A bare 冲账 beside an equal opposite payment asks (ruling of 2027-01-02). Every posting has a
                    # number of its own, so two different numbers do not say that the two have nothing to do with each other.
                    if fact.get("offset") and not fact.get("uncertain_word") and not fact.get("original_number"):
                        # Opposite flags alone cannot suggest a return if the two
                        # consecutive balances each moved by the amount the same
                        # way. A shared issued number is independent evidence.
                        if check_steps and not _one_number(other, fact) and ledgers.equal_steps(other, fact):
                            continue
                    yield key, other["row"]
            if not fact.get("offset"):
                prior[fact["amount"], way] = fact


def _adjustment_questions(wanted, facts, outcomes, statuses, paired, rescue, folded, hours):
    """Ask on the adjustment alone, citing physical rows, never choosing a partner.

    Read the final directions, including a correction of a whole book. A nearer
    posting to somebody else must not hide an earlier eligible one. The index
    only covers the books and amounts for which there is an adjustment.
    """
    postings, labels = defaultdict(list), []
    for fact in facts:
        group = _book(fact), fact["amount"]
        if group not in wanted:
            continue
        key = fact["path"], fact["row"]
        if (key in paired or key in rescue or key in folded or _says(fact) or fact.get("reversed")
                or not _pairable(fact) or not fact["currency"] or fact.get("open_currency")
                or fact.get("interval_currency_conflict") or fact.get("interval_alternatives")
                or statuses.get(key, "counted") != "counted"):
            continue
        outcome = outcomes.get(key)
        if outcome and outcome[0] != "direction":
            continue
        way = outcome[1] if outcome else fact["direction"]
        # A zoned wall clock alone cannot establish order. Never compare it
        # to an unzoned one, even if the two accounts and amounts agree.
        zoned = bool(fact.get("utc"))
        clock = fact.get("comparison_utc") if zoned else return_interval.clock(fact, hours)
        if clock and zoned and fact.get("offset_minute"):
            # The UTC comparison key contains zero seconds even when
            # the source names only the minute. Compare ISO prefixes.
            clock = clock[:16]
        if not clock or way not in {"in", "out"}:
            continue
        postings[group, zoned, way].append((clock, fact["row"], fact))
        if (fact.get("wording") in reversal_spelling.ADJUSTMENTS and not fact.get("doubt")
                and (fact["sign"] == "+" or outcome) and not (outcome and any(outcome[4:]))):
            labels.append((group, zoned, way, clock, fact))
    for rows in postings.values():
        rows.sort()
    for group, zoned, way, clock, fact in labels:
        rows = postings.get((group, zoned, _turned(way)), ())
        day = date.fromisoformat(clock[:10])
        originals = []
        for i in range(bisect_left(rows, (clock,)) - 1, -1, -1):
            stamp, row, other = rows[i]
            if (day - date.fromisoformat(stamp[:10])).days > ADJACENT_DAYS:
                break
            if (stamp + "~" >= clock or any(fact.get(k) and other.get(k) and fact[k] != other[k]
                                           for k in ("sub", "card", "interval_bank")) or not _may_be_one(other, fact)):
                continue
            originals.append(row)
            if len(originals) > 20:
                break
        if originals:
            named = "、".join(map(str, sorted(originals[:20])))
            more = "等" if len(originals) > 20 else ""
            yield (fact["path"], fact["row"]), (
                f"本行写有「{fact['wording']}」，与原第 {named} 行{more}的收付同额反向，不能确定是否冲回，均已照常计入，请核对")


def _says_more(back, original):
    """Whether a reversal writes more than the bank's word and how it was made, and the payment does not write it too."""
    words, *_rest = _words()
    paid = re.sub(r"[\W_]", "", original.get("said") or "")
    for cell in reversal_spelling.words(back.get("said") or "").split("；"):
        for pattern in (words, _REVOKED, _OFFSET, _HOW_ONLY):
            cell = pattern.sub(" ", cell)
        if (left := _purpose(cell, back.get("counter_name"), original.get("counter_name"))) and left not in paid:
            return True
    return False


def _settle_unprinted(facts, ledgers, taken):
    """{(path, row): its partner's row} of the pairs that the printed balances settle. Where they prove that money moved both
    rows bear ``moved_alike``, the other's row; where they do not tell, the row with the words bears ``alike``. A pair is a row
    with the bank's word and the payment it takes back, printed alike (one flag, one sign, one amount), both without a balance,
    with 0 in its place or with one balance (rulings of 2026-12-30 and 2027-01-02). The balances printed about the two tell: where
    they run on without either of them, neither moved money, whatever the serials; where they show one or both, both count.
    Rows between are added up. A 0 so printed is never read as a balance."""
    def printed(fact):
        """What the page prints beside it: one way, sign, amount and balance, where 0 says as little as an empty cell."""
        return _book(fact), fact["amount"], fact["flag"], fact["column"], fact["sign"], ledgers.balance(fact) or None

    def speaks(fact):
        return _says(fact) or bool(fact.get("uncertain_word"))
    asked = [fact for fact in facts if speaks(fact) and _pairable(fact) and (fact["path"], fact["row"]) in ledgers.line
             and (fact["path"], fact["row"]) not in taken]
    if not asked:
        return {}
    alike, wanted = defaultdict(list), set(map(printed, asked))
    for fact in facts:
        if (not speaks(fact) and _pairable(fact) and printed(fact) in wanted and (fact["path"], fact["row"]) in ledgers.line and not fact.get("reversed")
                and (fact["path"], fact["row"]) not in taken):
            alike[printed(fact)].append(fact)
    running, pairs, used, unread = {}, [], set(), {}
    for back in sorted(asked, key=ledgers.order):
        book = _book(back)
        if book not in running:
            running[book] = [at for at, fact in enumerate(ledgers.rows[book]) if ledgers.balance(fact) and not speaks(fact)]
        if len(running[book]) < 2:
            continue
        if ledgers.balance(back) and ledgers.step(back):
            continue  # Its own balance shows that the money came back: an ordinary return, whose payment stands nearer.
        number = back.get("original_number")
        before = [fact for fact in alike[printed(back)]
                  if (fact["path"], fact["row"]) not in used and ledgers.moment(fact) <= ledgers.moment(back) and _days(fact, back) <= ADJACENT_DAYS]
        if before and not _says(back):
            unread[back["path"], back["row"]] = max(before, key=ledgers.order)["row"]
        fitting = [fact for fact in before if _one_party(fact, back) and not _of_another(fact, back, ledgers)
                   and ("borne_by" in back or not _by_number_alone(fact, back)) and not (number and not number.startswith(OWN_ROW) and _another_number(number, fact["number"]))]
        if fitting:
            # A 冲正 takes back the equal posting of the other way that stands nearer, as one of a receipt.
            last = max(map(ledgers.place, fitting))
            if any(fact["amount"] == back["amount"] and not speaks(fact) and ledgers.way(fact) == _turned(ledgers.way(back))
                   for fact in ledgers.rows[book][last + 1:ledgers.place(back)]):
                unread.pop((back["path"], back["row"]), None)
                continue
            original = max(fitting, key=lambda fact: (bool(_one_number(fact, back)), bool(_same_party(fact, back)), ledgers.order(fact)))
            used.add((original["path"], original["row"]))
            pairs.append((original, back))
            if not _says(back) or not ledgers.balance(back) and not _one_number(original, back) and _says_more(back, original):
                unread[back["path"], back["row"]] = original["row"]
    halves = {(fact["path"], fact["row"]) for pair in pairs for fact in pair}
    found = {}
    for original, back in pairs:
        rows = ledgers.rows[_book(back)]
        known = [at for at in running[_book(back)] if (rows[at]["path"], rows[at]["row"]) not in halves]
        first, last = sorted((ledgers.place(original), ledgers.place(back)))
        starts = [at for at in known[max(bisect_left(known, first) - 4, 0):bisect_left(known, first)] if first - at <= UNPRINTED_ROWS]
        ends = [at for at in known[bisect_right(known, last):bisect_right(known, last) + 4] if at - last <= UNPRINTED_ROWS]
        if not starts or not ends or last - first > UNPRINTED_ROWS:
            continue
        lines, left = [rows[at]["row"] for at in (starts[-1], ends[0])], set()
        if any(min(lines) < row < max(lines) for row in ledgers.loose.get(back["path"], ())):
            continue
        one = ledgers.change(original, ledgers.way(original))
        for start in starts:
            for end in ends:
                between = [fact for fact in rows[start + 1:end + 1] if (fact["path"], fact["row"]) not in halves]
                if all(fact["amount"] and _pairable(fact) and ledgers.way(fact) in {"in", "out"} and not (speaks(fact) and (fact["path"], fact["row"]) not in taken)
                       for fact in between):
                    left.add(ledgers.balance(rows[end]) - ledgers.balance(rows[start]) - sum(ledgers.change(fact, ledgers.way(fact)) for fact in between))
        shown = left & {one, 2 * one}
        if 0 in left and not shown:
            back.update(reversal=True, offset=False, uncertain_word="")
            found[back["path"], back["row"]], found[original["path"], original["row"]] = original["row"], back["row"]
        elif shown and 0 not in left:
            back["moved_alike"], original["moved_alike"] = original["row"], back["row"]
    for back in asked:
        if (row := unread.get((back["path"], back["row"]))) is not None:
            back["alike"] = row
    return found


def _named_beside(facts, paired, ledgers):
    """{(path, row) of a payment that counts: the row of the reversal it may belong to}: the reversal names a party and
    took back a payment that names none, and no number ties the two. The nearest payment to that party, of its day or
    the day before, may be the one; the money is the same, the party is not (2026-12-26)."""
    by_key, found = {(fact["path"], fact["row"]): fact for fact in facts}, {}
    taken = [(by_key[key], by_key.get((key[0], partner))) for key, partner in paired.items() if key in by_key]
    taken = [(back, original) for back, original in taken if back.get("reversal") and _party(back) and original is not None
             and not _says(original) and not _party(original) and (original["path"], original["row"]) in ledgers.line
             and (placeholder_number(original["number"]) or original["number"] not in (back["number"], back.get("original_number")))]
    books, wanted = defaultdict(list), {(_book(back), back["amount"]) for back, _ in taken}
    for fact in facts if taken else ():
        # A row recorded as not successful is in no ledger and moved nothing.
        if ((_book(fact), fact["amount"]) in wanted and (fact["path"], fact["row"]) in ledgers.line
                and (fact["path"], fact["row"]) not in paired and not _says(fact) and _pairable(fact)):
            books[_book(fact), fact["amount"]].append(fact)
    for rows in books.values():
        rows.sort(key=lambda fact: (ledgers.moment(fact), ledgers.place(fact)), reverse=True)
    for back, original in taken:
        fact = next((fact for fact in books[_book(back), back["amount"]] if ledgers.moment(fact) <= ledgers.moment(back)
                     and _days(fact, back) <= 1 and _same_party(fact, back) and ledgers.way(fact) == ledgers.way(original)), None)
        if fact:
            found.setdefault((fact["path"], fact["row"]), back["row"])
    return found


def _roles(facts, paired, posting=None):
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
        marks[key] = {"role": "reversal" if later else "reversed", **({"posting": posting(fact)} if posting else {})}
    return marks


def _posting(fact, majorities, owing=frozenset(), rows=frozenset()):
    """A row as the case-wide pairing meets it in another file (case_reversals.py): what it writes, the way its
    column reads by the signs of its table, and whether its table's balances are money owed."""
    ways = ({"flag": _read(fact, majorities), "sign": "+", "held": False} if fact["column"] else
            {"flag": fact["flag"], "sign": fact["sign"], "held": bool(fact["held"])})
    texts = {key: (fact.get(key) or "")[:limit] for key, limit in _POSTING_TEXTS.items()}
    if fact.get("row_number"):
        texts["number"] = ""
    if (fact["path"], _bare_number(texts["original_number"])) in rows:
        texts["original_number"] = OWN_ROW + texts["original_number"]
    return json.dumps({**{key: fact[key] for key in ("currency", "amount", "midnight", "balance", "reason")}, **ways, **texts,
                       "time": fact.get("printed_time", fact["time"]),
                       # Words that leave it open stand as 冲账 does in the whole case, and say so.
                       **({"uncertain": True} if fact.get("uncertain_word") and not fact.get("reversal") else {}),
                       **({"adjusts": True} if fact.get("wording") in reversal_spelling.ADJUSTMENTS and not _says(fact)
                          and not fact.get("uncertain_word") else {}),
                       # Its number alone told that it is a reversal: a third posting under it anywhere in the case ends that.
                       **({"by_number": True} if fact.get("by_number") else {}),
                       "offset": bool(fact.get("offset") or fact.get("uncertain_word")) and not fact.get("reversal"), "reversed": bool(fact.get("reversed")),
                       "chain_balance": bool(fact.get("chain_balance", True)), "owed": (fact["path"], fact["row"]) in owing},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def idle_posting(fact):
    """``_posting`` of a row recorded as not successful, or None where it says too little to have an original's place."""
    return _posting(fact, {}) if (not _says(fact) and fact["amount"] and Decimal(fact["amount"])
                                  and fact["currency"] and _pairable(fact)) else None


def read_posting(text):
    """The facts ``_posting`` wrote, or None for anything else."""
    try:
        row = json.loads(text)
        if (not isinstance(row, dict) or len(text.encode("utf-8")) > POSTING_LIMIT
                or row.get("uncertain", True) is not True or row.get("adjusts", True) is not True or row.get("by_number", True) is not True
                or row.keys() - {"uncertain", "adjusts", "by_number"} != {"currency", "amount", "time", "midnight", "balance", "reason", "flag", "sign", "held",
                                  "offset", "reversed", "chain_balance", "owed", *_POSTING_TEXTS}
                or any(not isinstance(row[key], str) or len(row[key]) > limit for key, limit in _POSTING_TEXTS.items())
                or any(not isinstance(row[key], bool) for key in ("midnight", "held", "offset", "reversed", "chain_balance", "owed"))
                or any(row[key] is not None and not isinstance(row[key], str) for key in ("currency", "amount", "time", "balance", "reason"))
                or row["flag"] not in (None, "in", "out") or row["sign"] not in ("+", "-")
                or any(row[key] is not None and not re.fullmatch(r"-?\d{1,18}\.\d{2}", row[key]) for key in ("amount", "balance"))
                or row["time"] is not None and datetime.fromisoformat(row["time"]).tzinfo is not None):
            return None
    except (TypeError, ValueError):
        return None
    return row


def _unmatched_marks(facts, paired, outcomes, included, posting, doubts=None):
    """F69: a reversal row left without its original is marked so, and each
    row just beside it in its ledger or under its own number, with an equal amount and no direction, is marked as
    possibly reversed by it. included: the reversal rows to mark. A 冲账 in ``doubts`` names the row it may take back;
    that row, a plain posting, bears no mark; so does a 冲正 that only the balance ties to its row. Any other 冲账 without its original is a plain posting too, and keeps
    what it writes for the files its original may be in."""
    marks = {(fact["path"], fact["row"]): {"role": "reversal", "note": UNMATCHED_NOTE, "suspect": (
                 doubts[fact["path"], fact["row"]], OFFSET_PARTY), "posting": posting(fact)}
             if doubts and (fact["path"], fact["row"]) in doubts else {"role": None, "posting": posting(fact)}
             for fact in facts if (fact.get("offset") or fact.get("uncertain_word")) and not fact.get("reversal")
             and (fact["path"], fact["row"]) not in paired and included(fact) and _pairable(fact)}
    # 调账 beside an equal payment asks as well, and that payment may stand in another file.
    marks.update({key: {"role": None, "posting": posting(fact)} for fact in facts
                  if fact.get("wording") in reversal_spelling.ADJUSTMENTS and not _says(fact) and not fact.get("uncertain_word")
                  and (key := (fact["path"], fact["row"])) not in paired and key not in marks and included(fact) and _pairable(fact)})
    # Marked as taken back, by a row this file does not show: it counts, and is asked about.
    marks.update({(fact["path"], fact["row"]): {"role": "possibly_reversed", "note": MARK_NOTE, "suspect": (None, MARK_ALONE),
                                                "posting": posting(fact)}
                  for fact in facts if fact.get("reversed") and fact["amount"] and Decimal(fact["amount"]) and (fact["path"], fact["row"]) not in paired and included(fact)})

    # A table that writes 1 on every row tells none apart: it asks once (silent_notes).
    telling = {(fact["path"], fact["header"]) for fact in facts if not fact.get("numbered")}
    marks.update({(fact["path"], fact["row"]): {"role": "possibly_reversed", "note": MARK_NOTE, "suspect": (None, MARK_NUMBERED)}
                  for fact in facts if fact.get("numbered") and (fact["path"], fact["header"]) in telling and not fact.get("reversal") and fact["amount"] and Decimal(fact["amount"])
                  and (fact["path"], fact["row"]) not in paired and included(fact)})

    by_key = {(fact["path"], fact["row"]): fact for fact in facts} if doubts else {}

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
                    "suspect": (doubts[key], OTHER_PURPOSE if (named := by_key.get((key[0], doubts[key]))) and other_purpose(fact, named)
                                else RETURNED_PARTY) if doubts and key in doubts else (beside[0]["row"], why) if len(beside) == 1 else (None, "原交易未定"),
                    "posting": posting(fact)}
            marks[key] = mark
            for item in beside:
                marks.setdefault((item["path"], item["row"]), {
                    "role": "possibly_reversed", "note": f"可能被第 {fact['row']} 行冲正，原交易未定",
                    "suspect": (fact["row"], why)})
    return marks


def _column_majorities(facts, way=None):
    """({column: the sign it usually writes, or None where it says too little}, {column: what to ask of it}).

    A plus is what the heading names, and a minus takes its place where one row in ten at most is a plus. A
    reversal says nothing of that: its minus takes the column's money back. Between the two the balances say it
    (``way``: the direction they show for a row), and without them a minus on three rows for each plus; the column
    is then asked about once, unless three balances say it and none otherwise, in a ledger whose other column
    says whether its balance is money held or owed. The question: (its reason, whether any row may carry it,
    or only one no balance reads)."""
    counts = defaultdict(Counter)
    for fact in facts:
        if fact["column"] and fact["sign"] in {"+", "-"}:
            counts[fact["path"], fact["header"], fact["column"]][fact["sign"]] += not (fact["held"] or fact.get("reversal"))
    usual = {key: "-" if count["-"] and count["+"] * 10 < count.total() else "+" if count["+"] > count["-"] or not count.total() else None
             for key, count in counts.items()}
    mixed = {key for key, sign in usual.items() if sign is None}
    if not mixed:
        return usual, {}
    votes, turned, known = defaultdict(Counter), {"+": "-", "-": "+"}, set()
    if way is not None:
        stated = _columns_stated(facts, usual, way)
        for fact in facts:
            key = fact["path"], fact["header"], fact["column"]
            if key in mixed and fact["sign"] in turned and not fact["held"] and not fact.get("reversal") and (moved := way(fact)):
                # Where the ledger's other column runs against its balances they are read as money owed.
                against, agree = stated[_ledger(fact)]
                known.update({key} if len(against) != len(agree) else ())
                named = (moved == ("in" if fact["column"] == "income" else "out")) != (len(against) > len(agree))
                votes[key][fact["sign"] if named else turned[fact["sign"]]] += 1
    asked = {}
    for key in mixed:
        count, vote = counts[key], votes[key]
        often = count["-"] >= 3 * count["+"]
        if vote["-"] > vote["+"] or often and vote["-"] == vote["+"]:
            usual[key] = "-"
        if not (vote["-"] >= 3 and not vote["+"] and key in known):
            asked[key] = COLUMN_MINUS_REASON if usual[key] else COLUMN_SIGN_REASON, key not in known
    return usual, asked


def _file_code(code):
    """Whether a flag is a number, or an I or O no pair explains."""
    from .table_structure_reading import exported_codes
    return bool(code) and (code.isdigit() or code in LETTERS and exported_codes() or _pinyin(code))


def direction_word(value):
    """Whether a cell writes nothing but a direction, or a code that says one beside its fellow (1 and 0, D and J)."""
    return bool(flag_word(letter_code(value), beside=False)) or letter_code(value) in {"0", "1", "d", "j"}


def bare_code(value):
    """Whether a flag is a number or a sign, which a column of another meaning may write as well."""
    return letter_code(value) in {"0", "1", "+", "-"}


def _said_beside(values):
    """{cell: direction} of a column no heading names, as its cells read together; empty where they leave it open."""
    codes = {value: letter_code(value) for value in values}
    written = set(codes.values())
    if "j" in written:
        return {value: way for value, code in codes.items() if (way := PINYIN_LETTERS.get(code))} if written == {"d", "j"} else {}
    if written & {"0", "1"}:
        return {}  # What a code means only the balances say, whatever 1 and 0 mean elsewhere (ruling of 2026-12-29); see ``owed_tables.unshown``.
    return {} if written == {"d"} else {value: flag_word(code, beside=False) for value, code in codes.items()}


def _denied_by_words(facts, beside, outcomes):
    """The rows whose direction only the balances tell, in a ledger where a column nobody has read writes a direction
    that says the opposite throughout: the balance may be money owed, and then every one of them moved the other way.

    ``beside``: {(path, header): {column: {row: cell}}}, columns that write nothing but directions. Codes (1 and 0) and
    signs must deny both ways, words may write one way alone. A reversal says nothing either way."""
    ledgers = defaultdict(list)
    for fact in facts:
        outcome = outcomes.get((fact["path"], fact["row"]), ("",))
        if outcome[0] == "direction" and not fact["flag"] and not fact["column"] and (
                outcome[2] in {RUNNING_BASIS, WITNESS_BASIS} or outcome[2] == CODE_BASIS and (_file_code(fact.get("code")) or lone_letter(fact.get("code")))):
            ledgers[_ledger(fact)].append((fact, outcome[1]))
    denied = set()
    for (path, header, *_), rows in ledgers.items():
        for cells in beside.get((path, header), {}).values():
            said = _said_beside(set(cells.values()))
            against = Counter(way for fact, way in rows if not fact.get("reversal")
                              and (word := said.get(cells.get(fact["row"]))) and word != way)
            agree = sum(said.get(cells.get(fact["row"])) == way for fact, way in rows if not fact.get("reversal"))
            bare = all(map(bare_code, cells.values()))
            if {letter_code(cell) for cell in cells.values() if letter_code(cell)} in ({"i"}, {"o"}):
                continue  # One letter on every row says nothing by itself: read by the balance, which asks once.
            if agree and len(set(said.values())) == 1:
                continue  # 余额方向: 贷 on receipts and payments alike is the side of the balance.
            if against.total() > agree and (len(against) == 2 or not bare):
                denied.update((path, fact["row"]) for fact, _way in rows)
    return denied


def _pinyin(code):
    from .table_structure_reading import both_sides
    return code in PINYIN_CODES and both_sides()


def _code_meanings(facts, unlocated, proven):
    """``_balance_codes``; but D beside J is 贷 and J 借 (PINYIN_LETTERS), whether or not the table writes balances. One
    balance that moves the other way may be that of a debt, or show the letters turned: then neither means anything."""
    # They have no part in what the balances say of the other codes: beside D for in, a 1 for in is no contradiction.
    meanings, unshown = _balance_codes([{**fact, "code": None} if _pinyin(fact.get("code")) else fact for fact in facts], unlocated, proven)
    meanings = {**meanings, **_lone_meanings(facts, unlocated, proven)}
    pinyin = {fact["code"] for fact in facts if _pinyin(fact.get("code"))}
    if not pinyin:
        return meanings, unshown
    regions = defaultdict(list)
    for fact in facts:
        regions[fact["path"], fact["header"]].append(fact)
    against = any(PINYIN_CODES.get(fact.get("code")) and (way := chain_direction(fact, proven, liability=_card_region(members))[0]) and way != PINYIN_CODES[fact["code"]]
                  for region, members in regions.items() if region not in unlocated for fact in members if _pinyin(fact.get("code")))
    return {**meanings, **({} if against else {code: way for code in pinyin if (way := PINYIN_CODES[code])})}, unshown


def _order_shown(moments):
    """Whether the moments of a book's rows show in which order they were booked: all of them different, or running one
    way through the table over two or more. On one day without a clock 5000, 4900, 4760 beside 100, 140, 175 is money out
    with the balance before each row, oldest first, and as well money in with the balance after it, newest first."""
    if not all(moments) or len(set(moments)) < 2:
        return False
    return len(set(moments)) == len(moments) or list(moments) in (sorted(moments), sorted(moments, reverse=True))


def _reads_as_before(rows, proven, card):
    """Whether these rows of one book, in the order of their times, fit their balances as well when each balance stands
    before its payment, with another direction for one of them: -100, 100, -150, 150 beside 50000, 49900, 50000, 49850."""
    rows = sorted(rows, key=lambda fact: (fact["time"], fact["row"]))
    if len({fact["time"] for fact in rows}) < len(rows):
        rows = rows if [fact["row"] for fact in rows] == sorted(fact["row"] for fact in rows) else sorted(rows, key=lambda fact: -fact["row"])
    before = {}
    for fact, later in zip(rows, rows[1:]):
        if fact.get("balance") and later.get("balance") and fact.get("amount") and abs(
                moved := Decimal(str(later["balance"])) - Decimal(str(fact["balance"]))) == abs(Decimal(str(fact["amount"]))):
            before[fact["row"]] = "in" if (moved > 0) != card else "out"
    after = {fact["row"]: way for fact in rows if (way := chain_direction(fact, proven, liability=card)[0])}
    return len(before) >= len(after) and any(before.get(row, way) != way for row, way in after.items())


def _book_orders(rows):
    """The orders in which the rows of a book may have been booked: by their times where the table shows an order, those of
    one moment in either order of the table, else all of them in either order."""
    rows = sorted(rows, key=lambda fact: fact["row"])
    orders = [rows, rows[::-1]]
    return [sorted(listed, key=lambda fact: fact["time"]) for listed in orders] if _order_shown([fact["time"] for fact in rows]) else orders


def _reached(rows, ways):
    """The rows whose balance follows from that of the row before them in the direction ``ways`` gives them."""
    found = set()
    for listed in _book_orders(rows):
        listed = [fact for fact in listed if fact.get("balance") is not None and fact.get("amount")]
        for earlier, fact in zip(listed, listed[1:]):
            moved = Decimal(str(fact["balance"])) - Decimal(str(earlier["balance"]))
            if moved.copy_abs() == Decimal(str(fact["amount"])).copy_abs() and ways.get(fact["row"]) == (
                    "in" if (moved > 0) != fact["card"] else "out"):
                found.add(fact["row"])
    return found


def _either_way(rows, ways, coded=False):
    """``({row: direction}, whether it differs)`` of the other reading of a book in which only the balances tell how its
    rows moved, where they fit it as well: each balance printed before its payment. None where only the reading in
    ``ways`` {row: direction} fits. Where no direction differs, the rows of ``ways`` it does not reach stand at the edge:
    100, 100, 100 beside 5000, 4900, 4800 on three days say nothing of the last (ruling of 2026-12-29).

    The rows stand in one of ``_book_orders``; a row that moves nothing may stand among them. ``coded``: each code of the
    book means one direction, so it tells the row no balance reaches."""
    orders, edge = _book_orders(rows), None
    for listed in (*orders, *([fact for fact in listed if fact["status"] != "other"] for listed in orders)):
        before, codes = {}, defaultdict(set)
        for fact, later in zip(listed, listed[1:]):
            if fact.get("balance") is None or later.get("balance") is None or not fact.get("amount"):
                continue
            moved = Decimal(str(later["balance"])) - Decimal(str(fact["balance"]))
            if moved and moved.copy_abs() == Decimal(str(fact["amount"])).copy_abs():
                before[fact["row"]] = "in" if (moved > 0) != fact["card"] else "out"
                codes[fact.get("code")].add(before[fact["row"]])
        if coded:
            if any(len(found) > 1 for found in codes.values()):
                continue
            before = {**{fact["row"]: next(iter(codes[fact.get("code")])) for fact in listed
                         if fact["row"] in ways and codes.get(fact.get("code"))}, **before}
        if len(before) < len(ways) or not before:
            continue
        if any(before.get(row, way) != way for row, way in ways.items()):
            return before, True
        if edge is None and ways.keys() - before.keys():
            edge = before, False
    return edge


def _lone_meanings(facts, unlocated, proven):
    """{code: direction} of each D or J that stands alone in its table and moves its balances one way, twice or more. Not
    where plain amounts and amounts with a minus move them alike: a balance printed before its row shows a return so."""
    votes, signs = defaultdict(Counter), defaultdict(set)
    for (code, sign), found in _lone_votes(facts, unlocated, proven).items():
        votes[code].update(found)
        signs[code].add(sign)
    return {code: next(iter(found)) for code, found in votes.items() if len(found) == 1 and found.total() >= 2 and len(signs[code]) == 1}


def _lone_votes(facts, unlocated, proven):
    """{(code, sign): how often the balances move each way} beside a D or J that stands alone in its table."""
    regions, votes = defaultdict(list), defaultdict(Counter)
    if not any(lone_letter(fact.get("code")) for fact in facts):
        return votes
    for fact in facts:
        regions[fact["path"], fact["header"]].append(fact)
    for region, members in regions.items():
        if region not in unlocated:
            card, books = _card_region(members), defaultdict(list)
            for fact in members:
                books[_book(fact)].append(fact)
            ordered = {book for book, rows in books.items() if _order_shown([fact["time"] for fact in sorted(rows, key=lambda fact: fact["row"])])}
            ordered -= {book for book in ordered if _reads_as_before(books[book], proven, card)}
            for fact in members:
                if lone_letter(fact.get("code")) and (fact.get("witness") or _book(fact) in ordered) and (
                        way := chain_direction(fact, proven, liability=card)[0]):
                    votes[fact["code"], fact["sign"]][way] += 1
    return votes


def _balance_codes(facts, unlocated, proven):
    """F6: numeric flag codes, and a lone I or O (F91), with one meaning for the whole file.

    A code means a direction when every row carrying it whose balance chain
    decides reads that direction, at least one does, and no two codes read
    the same direction. Where the chain leaves a code
    open, ``_two_codes`` reads the file's balances for both of its codes
    together. A word no reader knows gets no such meaning: the balances of its
    own row read it, or those of a table of two such words (``_word_meanings``).

    Returned with the code no balance shows, if any: it means what the other does not, and asks once."""
    regions = defaultdict(list)
    for fact in facts:
        regions[fact["path"], fact["header"]].append(fact)
    votes, read = defaultdict(Counter), []
    for region, members in regions.items():
        coded = [fact for fact in members if _file_code(fact.get("code"))]
        if region in unlocated or not coded:
            continue
        card = _card_region(members)
        read.append((members, card))
        for fact in coded:
            direction, _ = chain_direction(fact, proven, liability=card)
            if direction:
                votes[fact["code"]][direction] += 1
    meanings = {code: next(iter(found)) for code, found in votes.items() if len(found) == 1}
    if len(set(meanings.values())) != len(meanings):
        return {}, None
    codes = sorted({fact["code"] for fact in facts if _file_code(fact.get("code"))})
    if len(codes) == 2 and len(meanings) < 2 and all(len(found) == 1 for found in votes.values()):
        both, unshown = _two_codes(read, codes)
        if both:
            return both, unshown
    return meanings, None


def _word_meanings(facts, unlocated):
    """{(member, header row): {word: direction}} where every flag of a table is one of two words no reader knows and the
    balances of all its ledgers allow only one meaning, each word shown twice or more. It reads only the rows nothing
    else reads, such as the first of a ledger. Amounts written with a minus say more than such words: it stays out."""
    regions, meanings = defaultdict(list), {}
    for fact in facts:
        regions[fact["path"], fact["header"]].append(fact)
    for region, members in regions.items():
        words = {fact.get("code") for fact in members}
        if (region in unlocated or len(words) != 2 or None in words or any(map(_file_code, words))
                or any(fact["sign"] == "-" for fact in members)):
            continue
        both, unshown = _two_codes([(members, _card_region(members))], sorted(words), 2)
        if both and unshown is None:
            meanings[region] = both
    return meanings


def _two_codes(regions, codes, each=0):
    """The one meaning of a file's two codes that its balances allow, or {}, and the code no row shows, if any.

    The rows of one moment may run down the page or up it: they run as the codes keep one meaning. Every balance
    must follow from the one before it, at least two rows must show the meaning, and a code no row shows only
    opens its ledgers: then it means what the other does not. ``each``: how many rows must show every code."""
    ledgers = defaultdict(list)
    for members, card in regions:
        for fact in sorted(members, key=lambda fact: fact["row"]):
            ledgers[fact["path"], fact["header"], fact["currency"], fact["own"], fact["card"], card].append(fact)
    allowed = []
    for ways in (("in", "out"), ("out", "in")):
        meaning, shown, unread = dict(zip(codes, ways)), Counter(), set()
        for (*_, card), ledger in ledgers.items():
            found = next(filter(None, (_shown(order, meaning, card) for order in _orders(ledger))), None)
            if found is None:
                break
            shown += found[0]
            unread |= found[1]
        else:
            if shown.total() >= 2 and all(shown[code] >= each for code in codes) and all(shown[code] or code not in unread for code in codes):
                allowed.append((meaning, next((code for code in codes if not shown[code]), None)))
    return allowed[0] if len(allowed) == 1 else ({}, None)


def _orders(ledger):
    """A ledger's rows in the order of their clock, those of one moment down the page and up it."""
    if not all(fact.get("time") for fact in ledger) or len({bool(fact.get("utc")) for fact in ledger}) > 1:
        return [ledger, ledger[::-1]]
    days = any(fact.get("midnight") for fact in ledger)
    def moment(fact):
        return _clock(fact).date() if days else _clock(fact)
    return [sorted(rows, key=moment) for rows in (ledger, ledger[::-1])]


def _shown(rows, meaning, card):
    """(how many rows of each code move the balance before them as it means, the codes of rows without a balance to
    read), or None where a balance does not follow."""
    shown, unread = Counter(), set()
    for one, two in zip(rows, rows[1:]):
        amount = Decimal(two["amount"] or 0)
        if two.get("code") not in meaning or not amount:
            continue
        if any(fact.get("balance") is None or not fact.get("chain_balance") for fact in (one, two)):
            unread.add(two["code"])
        elif Decimal(two["balance"]) - Decimal(one["balance"]) != (amount if (meaning[two["code"]] == "in") != card else -amount):
            return None
        else:
            shown[two["code"]] += 1
    return shown, unread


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


def _one_flag_closes(ledger, moved):
    """Whether a ledger of one written flag leaves nothing open: every row at a time of its own, and each balance
    after the first one way from the one before by the row's own amount. The clock then gives the posting order,
    however the rows are printed."""
    if (len({fact["flag"] for fact in ledger}) != 1 or not ledger[0]["flag"]
            or any(not fact.get("time") or fact.get("midnight") or fact.get("balance") is None for fact in ledger)
            or len({bool(fact.get("utc")) for fact in ledger}) != 1 or len({_clock(fact) for fact in ledger}) != len(ledger)):
        return False
    first = min(ledger, key=_clock)
    return all(len(moved.get(fact["row"], ())) == 1 for fact in ledger if fact is not first)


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


def _titled_debt(ledger, meaning):
    """Whether the table itself is titled a credit card's bill (names_card) and nothing shows money held. A card that
    a note beside a deposit names (信用卡自动还款), and 消费 or 还款 in a summary, title nothing."""
    return meaning == "owed" and any(fact.get("card_named") for fact in ledger)


def _reads_upwards(ledger, debt):
    """Whether the balances follow every flag from the last moment back to the first: a statement printed latest first
    whose order, not whose flags, runs against its balances."""
    rows = sorted((fact for fact in ledger if fact.get("balance") is not None and fact["time"]),
                  key=lambda fact: (fact["time"], fact["row"]))
    return len(rows) > 2 and all(
        fact["flag"] and Decimal(fact["balance"]) - Decimal(before["balance"]) == _written(fact) * (-1 if debt else 1)
        for before, fact in zip(rows[1:], rows))


def _stands_before(ledger):
    """How many rows' balances stand where the row's own flag starts from: the next row's balance is this
    one moved by it. A column that prints the balance before each posting reads so, its flags right."""
    rows = [fact for fact in ledger if fact.get("balance") is not None and fact.get("amount") is not None and fact["flag"]]
    timed = all(fact.get("time") for fact in rows) and len({bool(fact.get("utc")) for fact in rows}) == 1
    orders = ([sorted(rows, key=lambda fact: (_clock(fact), way * fact["row"])) for way in (1, -1)] if timed else
              [rows, rows[::-1]])
    return max(sum(Decimal(fact["balance"]) + _written(fact) == Decimal(after["balance"])
                   for fact, after in zip(order, order[1:])) for order in orders)


def one_currency(facts):
    """Take the currency nobody can read from the rows of an account whose table writes another beside it, and return
    the (path, header) they stand under. One balance column may then run through both, and the rows of either
    alone would close by chance."""
    written = defaultdict(set)
    for fact in facts:
        written[fact["path"], fact["own"]].add(fact["currency"])
    regions = set()
    for fact in facts:
        if fact.get("open_currency") and len(written[fact["path"], fact["own"]]) > 1:
            fact["currency"] = ""
            if fact["sign"] != "0":
                regions.add((fact["path"], fact["header"]))
    return regions


def _closes(ledger, follows):
    """Whether some order the clock leaves open makes every balance follow from the one before: ``follows(before, fact)``.

    Rows of one time (of one day where a time of it is not written) may stand in any order; None where they are too many."""
    untimed, ticks = {_clock(fact).date() for fact in ledger if fact.get("midnight")}, defaultdict(list)
    for fact in ledger:
        moment = _clock(fact)
        ticks[datetime.combine(moment.date(), datetime.min.time(), moment.tzinfo) if moment.date() in untimed else moment].append(fact)
    if max(map(len, ticks.values())) > 6:
        return None
    ends = [None]
    for moment in sorted(ticks):
        ends = {order[-1]["row"]: order[-1] for order in permutations(ticks[moment])
                if all(follows(before, fact) for before, fact in zip(order, order[1:]))
                and any(end is None or follows(end, order[0]) for end in ends)}.values()
        if not ends:
            return False
    return True


def _turned_beside(ledger, meaning):
    """Whether the balances of a short book read all its flags the wrong way round, as another book of its table proves.

    That proof tells how the table writes its flags; the book must then say so itself. Every balance follows from the
    one before it with the flags turned, and not all do with the flags as written, whether the balance stands after
    each posting or before it, or the clock runs backwards. A sign of debt (a word, a repayment, spending under 出)
    keeps the flags, which written right move a debt so too; without one the turned book still asks. Only a book below
    the six rows any full proof may need is read so (flagged_books)."""
    if (not 2 <= len(ledger) < 6 or meaning == "owed" or len({bool(fact.get("utc")) for fact in ledger}) > 1 or not all(
            _plain_flag(fact) and not fact.get("reversal") and not fact["refund"] and fact["time"] and Decimal(fact["amount"])
            and fact.get("balance") is not None and fact.get("chain_balance", True) and Decimal(fact["balance"]) >= 0
            and not (fact["flag"] == "out" and "spend" in (fact.get("wording"), fact.get("kind_wording"))) for fact in ledger)
            or any(fact.get(name) for fact in ledger for name in (
                "card_ledger", "card_named", "balance_kind", "names_debt", "kind_debt", "repaid"))):
        return False

    def moves(before, fact):
        return Decimal(fact["balance"]) - Decimal(before["balance"])
    return (_closes(ledger, lambda before, fact: moves(before, fact) == -_written(fact))
            and not any(_closes(ledger, reading) is not False for reading in (
                lambda before, fact: moves(before, fact) == _written(fact),
                lambda before, fact: moves(before, fact) == _written(before),
                lambda before, fact: moves(before, fact) == -_written(before))))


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
    - "reversed_beside": a book too short for that, whose own balances say the
      same as another "reversed" book of its table (_turned_beside), where no
      book of the table proves its flags right. It is turned and asks once.
    - "rows": one or two rows are against, or most agree. A row left out of
      the export explains each row against its flag, so the flag stands with
      its breakpoint; only the row's own balances before and after, which
      leave no room for one, make it wait.
    - "mostly": most are against, in money held: the balances decide the rows
      they prove, and the others count as written with a question.
    - "constant": every row of the ledger writes one same flag, and three
      balances at least move each way by the row's own amount: a flag that
      never changes tells no direction. The balances decide the rows they
      prove; the others count as written with a question. "constant_owed":
      its own title is a credit card's (_titled_debt), whose balance rises
      with money out; one row the other way is enough there.
      "constant_held": interest proves money held. Either asks once. Where
      nothing tells which, the rows read as money held and each one turned
      asks: were it a debt, every one of them would be the other way round.
      In an export of one side a payment of 2a left out before one of a turns
      it too, as where a sum came in two halves: three different amounts that
      no agreeing row has are what no such habit explains, or two over six
      rows or more against it where every row has a time of its own and every balance closes
      (_one_flag_closes).
    - "question": anything else, and a book that shows nothing where the other books of its table are "reversed". The flags count as written; the rows against
      them carry a question, or the first alone where none agrees (_asked). So does a table of
      an account whose other table of the same columns is turned, when its own balances show nothing.

    Balances that stand before each posting (_stands_before) prove no flag wrong.
    """
    ledgers = defaultdict(list)
    for fact in facts:
        if fact["status"] != "other" and not fact["column"]:
            ledgers[fact["path"], fact.get("table", fact["header"]), *_ledger(fact)[2:]].append(fact)
    books, wrong, tables, short, shown_ways = [], set(), set(), {}, defaultdict(set)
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
        # Where the clock leaves nothing open, "constant" below reads by it alone, however the rows are printed.
        whole, clocked = _one_flag_closes(ledger, moved), against
        if same and against:
            # Where some flags hold, a posting order the clock does not follow is likelier than a flag
            # written wrong: the row printed beside it must be against it too.
            printed = _movements(ledger, clocks=False)
            doubted = {row for row in against if printed.get(row) != moved[row]}
            against = against - doubted
            doubtful = len(against | doubted) > same and len(doubted) >= 3
        else:
            doubtful = False
        # Minuses these balances read as received are as much against the ledger as its flags.
        raised = sum(fact["flag"] == "out" and bool(fact.get("flagged_negative")) and not fact["held"]
                     and fact["row"] not in witnessed and moved.get(fact["row"]) == {"in"} for fact in ledger)
        before = _stands_before(ledger)
        before_posting = before >= same + len(against) + raised and before >= 3
        starting = before if len(against) + raised >= 3 else 0
        if starting and before_posting:
            moved, against = {row: allowed for row, allowed in moved.items() if row in witnessed}, against & witnessed
            whole = False
        meaning, shown = _balance_meaning(ledger, moved)
        solvent = all(Decimal(fact["balance"]) >= 0 for fact in ledger if fact.get("balance") is not None)
        both = all(sum(fact["row"] in against and fact["flag"] == flag for fact in proved) >= 2 for flag in ("in", "out"))
        # Six rows or more of one flag, all interest received but a few, and every balance but the first closing
        # with the one before, at a deposit's yearly rate: no rule of leaving rows out explains that.
        one_flag = (not same and len(against) >= 6 and len(against) + 1 >= len(spoken)
                    and sum(bool(fact.get("earned")) and moved.get(fact["row"]) == {"in"} for fact in proved) * 2 > len(against)
                    and _deposit_interest(ledger, moved))
        turnable = meaning == "held" and solvent and (both or one_flag) and starting * 5 < len(against)
        if meaning == "owed" and same * 10 <= len(against):
            verdict = "owing" if against or shown else "unshown"
        elif not against:
            verdict = "stand"
        elif len(against) < 3 or len(proved) * 2 < len(spoken) and (same or meaning != "held"):
            # Rows left out of the export explain one or two, and balances that reach less than half
            # the ledger do not read it: too little to speak against the flags. Not in money its interest
            # proves held, whose own right flags would agree somewhere.
            verdict = "rows"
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
        if (whole or not doubtful) and solvent and len({fact["flag"] for fact in ledger if fact["flag"]}) == 1:
            contrary, agreeing = clocked if whole else against, same >= 3
            ready = verdict in {"rows", "question", *(("stand",) if whole else ())} and meaning in {None, "held"}
            if _titled_debt(ledger, meaning):
                # The balance of a debt rises with money out: what moves with the flag is what stands against it. The
                # title has told what the balance is, so one row that moves the other way shows the flag idle.
                printed = moved if whole else _movements(ledger, clocks=False)
                contrary = {fact["row"] for fact in proved if moved.get(fact["row"]) == {fact["flag"]} == printed.get(fact["row"])}
                agreeing = any(moved.get(fact["row"]) == {_turned(fact["flag"])} for fact in ledger if fact["flag"])
                ready = verdict in {"rows", "question", "stand"}
            if (ready and agreeing and len(contrary) * 2 > unclosed
                    and len({fact["amount"] for fact in proved if fact["row"] in contrary}
                            - {fact["amount"] for fact in proved if fact["row"] not in contrary}) >= (2 if whole and len(contrary) >= 6 else 3)):
                verdict, against = {"held": "constant_held", "owed": "constant_owed"}.get(meaning, "constant"), contrary
                if meaning == "owed":
                    moved = {row: {_turned(way) for way in ways} for row, ways in moved.items()}
        if verdict == "reversed":
            wrong.add(_account(ledger[0]))
            tables.add((ledger[0]["path"], ledger[0].get("columns")))
        table = ledger[0]["path"], ledger[0].get("table", ledger[0]["header"])
        shown_ways[table].add("wrong" if verdict == "reversed" else "right" if same or minus or before_posting or verdict in {"owing", "unshown"} else None)
        if verdict in {"stand", "rows", "question"} and not same and not any(fact.get("flagged_negative") for fact in ledger):
            short[len(books)] = table, meaning
        books.append((ledger, moved, verdict, against, bool(same)))
    for place, (table, meaning) in short.items():
        # Where every book that tells reads its flags the wrong way round, one that does not tell is asked about.
        if "wrong" in shown_ways[table] and "right" not in shown_ways[table]:
            books[place] = (*books[place][:2], ("reversed" if meaning == "held" else "reversed_beside")
                            if _turned_beside(books[place][0], meaning) else "question", *books[place][3:])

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


def _prints(folded):
    """{(path, row): the row of the first print} of every print of a posting a table prints again, the first too."""
    return {**{(path, first): first for (path, _), first in folded.items()}, **folded}


def _printed_once(facts, folded):
    """flagged_books of the first prints, each copy (``folded``) read as its first: a row printed again proves no more."""
    if not folded:
        return flagged_books(facts)
    again = defaultdict(list)
    for fact in facts:
        if (first := folded.get((fact["path"], fact["row"]))) is not None:
            again[fact["path"], first].append(fact)
    books = []
    for ledger, moved, verdict, against in flagged_books([fact for fact in facts if (fact["path"], fact["row"]) not in folded]):
        copies = [(fact["row"], copy) for fact in ledger for copy in again.get((fact["path"], fact["row"]), ())]
        books.append(([*ledger, *(copy for _, copy in copies)],
                      moved | {copy["row"]: moved[first] for first, copy in copies if first in moved}, verdict,
                      against | {copy["row"] for first, copy in copies if first in against}))
    return books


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


def _asked(rows, against, agreed):
    """{row: reason}: what is asked of a ledger whose rows count as written though ``against`` move the other way
    by their own amount. Where none agrees it is one question on the whole ledger, put on its first such row."""
    if agreed:
        return {fact["row"]: ROW_DOUBT_REASON for fact in rows if fact["row"] in against}
    return {fact["row"]: BOOK_DOUBT_REASON for fact in ([fact for fact in rows if fact["row"] in against] or rows)[:1]}


def _asks(key, outcomes, asked, reasons):
    """Whether the row bears a question that begins as one of these."""
    said = asked.get(key)
    return any(isinstance(reason, str) and reason.startswith(reasons)
               for reason in (*outcomes.get(key, ())[4:5], *(said if isinstance(said, tuple) else (said,))))


def _asked_by(groups, outcomes, asked):
    """{(path, row): the row that asks for it too} of the rows that count and ask nothing themselves. ``groups``: (the
    rows of a table or book, how the question put once for them begins, the bases that hang on it, or None for any)."""
    found = {}
    for keys, reasons, bases in groups:
        asks = next((key for key in keys if _asks(key, outcomes, asked, reasons)), None)
        for key in keys if asks else ():
            outcome = outcomes.get(key, ("direction", None, "explicit_direction"))
            if (key != asks and outcome[0] == "direction" and not any(outcome[4:5]) and key not in asked and outcome[2] != ANSWER_BASIS
                    and (bases is None or outcome[2] in bases)):
                found[key] = asks[1]
    return found


def _answered_as_asked(answers, by_key, outcomes_of, asked, folded, marked, groups, apart, debt_key):
    """Give the rows that count and ask what the user said of them, where nothing else does (``marked``, a row that waits).

    One that asks for its whole table or book (``groups``, as ``_asked_by`` has them) answers for each row whose
    direction hangs on it: said to have moved the other way, they all did. Returns the books of a loan
    or an unclear balance whose one question, which the parse puts itself (``DEBT_REASON``), is answered so."""
    def now(key):
        fact = by_key[key]
        return outcomes_of(key).get(key) or (("direction", fact["direction"], fact["basis"]) if fact["status"] == DECIDED else ("question",))

    standing, debts = {key: now(key) for key in by_key}, set()
    hangs = _asked_by(groups, standing, asked)
    for key, way in answers.items():
        if (was := standing[key])[0] != "direction" or {key, (key[0], folded.get(key, key[1]))} & marked:
            continue
        reason, fact = next(filter(None, (*was[4:5], asked.get(key))), None), by_key[key]
        reason = reason[0] if isinstance(reason, tuple) else reason
        following = [other for other, row in hangs.items() if (other[0], row) == key]
        if reason == CONSTANT_REASONS["constant"]:  # Every row that its balance turned asks the same: they all hang together.
            following = next(([other for other in keys if other != key and (standing[other][4:5] or (None,))[0] in {None, reason}
                               and standing[other][0] == "direction"] for keys, reasons, _ in groups if reasons == (reason,) and key in keys), [])
            for other in following:
                if any(standing[other][4:5]):
                    outcomes_of(other)[other] = (*standing[other][:4], None)
        if (not reason and fact.get("balance_kind") in {"owed", "unclear"} and not was[5:] and was[2] not in WRITTEN_BASES
                and (debt_key is _region_of or not fact.get("card_ledger"))):
            reason, region = (DEBT_REASON_V31 if debt_key is _region_of else DEBT_REASON), debt_key(fact)
            debts.add(region)
            following = [other for other, outcome in standing.items() if other != key and debt_key(by_key[other]) == region
                         and outcome[0] == "direction" and outcome[2] not in WRITTEN_BASES and not any(outcome[4:5]) and not asked.get(other)]
        if not reason:
            continue  # The original came to settle it.
        turned = fact["flag"] in ("in", "out") and way != fact["flag"] and str(reason).startswith(BOOK_DOUBT_REASON)
        outcomes_of(key)[key] = "direction", way, ANSWER_BASIS, False, None, TURNED_ANSWER_CONVENTION if turned else told_against(reason, way)
        asked.pop(key, None)
        for other in following if way != was[1] else ():
            if other not in answers and other not in apart:
                outcomes_of(other)[other] = "direction", _turned(standing[other][1]), FOLLOWED_BASIS, False, None, FOLLOWED_TABLE.format(key[1])
    return debts


def _region_of(fact):
    return fact["path"], fact["header"]


def _spelled(ledger, signs, against=False, came=None):
    """(The time up to which a ledger without a balance writes money in as 进 with a minus, what shows it), or (None, None).

    A card's repayments are printed so: 出 never bears a minus, and no 进 without one stands before them, so
    there is nothing the minus could take back. That alone contradicts nothing and proves nothing: the payments
    must show that these rows paid for them (`_paid_for`). The rows after the first 进 written without one say nothing.
    ``against``, ``came``: what the whole file says of the account (`_accounts`)."""
    rows = [fact for fact in ledger if fact["flag"] == "in" and not fact["held"]]
    if against or signs["out", "-"] or not signs["out", "+"] or any(fact["sign"] == "+" and not fact["time"] for fact in rows):
        return None, None
    rows = [fact for fact in rows if fact["time"]]
    until = min((fact["time"] for fact in rows if fact["sign"] == "+"), default="9999")
    until = until if came is None else min(until, came)
    minus = [fact for fact in rows if fact["sign"] == "-" and fact["time"] <= until]
    repaid = _paid_for(ledger, minus) if len(minus) >= SPELLED_LEAST else None
    return (until, repaid) if repaid else (None, None)


def _accounts(facts):
    """{(own account, currency): (whether some row of the file denies that 进 with a minus is a repayment there, when
    money first came in written without one, or None, the amounts and times of what came in so)}, over every table of the file. A balance could say how these rows
    moved and is asked instead; a 进 with a minus that names a reversal shows what the account writes a minus for."""
    found = {}
    for fact in facts:
        key = fact["own"], fact["currency"]
        against, came, printed = found.get(key, (False, None, set()))
        if fact.get("balance") is not None or fact["flag"] == "in" and fact["sign"] == "-" and (fact["held"] or fact.get("reversal")):
            against = True
        if fact["sign"] == "+" and not fact["held"] and "in" in {fact["flag"], fact.get("direction")}:
            against, came = against or not fact["time"], min(came or "9999", fact["time"] or "9999")
            printed.add((fact["amount"], fact["time"]))
        found[key] = against, came, printed
    return found


def _paid_for(ledger, minus):
    """{row: the rows of the payments it repays} of the rows of ``minus`` that each repay to the cent two payments or
    more standing one after the other before it, or None where fewer than three amounts do, or no more than chance
    would. Payments of one moment stand by their amounts, so that the order a table is printed in decides nothing."""
    amounts = defaultdict(list)
    for fact in minus:
        if Decimal(fact["amount"]):
            amounts[abs(Decimal(fact["amount"]))].append(fact)
    paid = sorted((fact for fact in ledger if fact["flag"] == "out" and _plain_flag(fact) and fact["time"] and Decimal(fact["amount"])),
                  key=lambda fact: (fact["time"], abs(Decimal(fact["amount"])), fact["row"]))
    # Whole numbers of the smallest unit written, a cent at most.
    places = max((2, *(-Decimal(fact["amount"]).as_tuple().exponent for fact in (*paid, *minus))))

    def units(amount):
        return int(abs(Decimal(amount)).scaleb(places))
    times, sizes, sums = [fact["time"] for fact in paid], [units(fact["amount"]) for fact in paid], [0]
    for size in sizes:
        sums.append(sums[-1] + size)
    found, asked = {}, []

    def before(end):
        # Every payment is more than nothing: a sum is reached at one place only.
        first = max(0, end - SPELLED_BACK)
        return first, {total: first + place for place, total in enumerate(sums[first:end + 1])}
    for amount in sorted(amounts):
        fact = min(amounts[amount], key=lambda fact: (fact["time"], fact["row"]))
        end, amount = bisect_right(times, fact["time"]), units(amount)
        _, reached = before(end)
        run = min(((place - start, -place) for total, place in reached.items()
                   if (start := reached.get(total - amount, place)) <= place - 2), default=None)
        if run:
            found[fact["row"]] = [other["row"] for other in paid[-run[1] - run[0]:-run[1]]]
        asked.append((amount, end, sizes[-run[1] - run[0]:-run[1]] if run else ()))
    if len(found) < SPELLED_LEAST:
        return None
    # Of very many amounts an even sample tells how often chance does it.
    sample = asked[::-(-len(asked) // SPELLED_SAMPLE)]
    chance = Fraction(0)
    for amount, end, run in sample:
        first, reached = before(end)
        chance += _by_chance(amount, reached, sizes[first:end], run, 10 ** places)
    chance = chance / len(sample) * len(asked)
    return found if len(found) >= 10 * chance else None


def _by_chance(amount, reached, sizes, run, yuan):
    """How often an amount like this one is a sum of payments that stand together: the share of its neighbours that
    are, at the step where most are. The steps are a cent, a yuan and its tens, hundreds and so on up to the amount
    (thousands with one fee each meet thousands with a few), and what the amount has in common with a quarter
    of the payments or with those it repays: hundreds among hundreds, or multiples of one price, meet any other."""
    steps, common = {max(1, yuan // 100), yuan, *takewhile(lambda step: step <= amount, (yuan * 10 ** power for power in range(1, 40)))}, Counter(gcd(amount, size) for size in sizes)
    shared = sorted((step for step in common if sum(size % step == 0 for size in sizes) * 4 >= len(sizes)), reverse=True)
    steps.update(shared[:6])
    if run:
        steps.add(gcd(amount, *run))
        steps.update([step for power in range(9) for step in (yuan * 10 ** power, 5 * yuan * 10 ** power)
                      if all(size % step == 0 for size in run)][-1:])
    share = Fraction(0)
    for step in steps:
        near = [amount + way * step * n for n in range(1, 11) for way in (1, -1) if amount > way * -step * n]
        met = sum(any(reached.get(total - other, place) <= place - 2 for total, place in reached.items()) for other in near)
        share = max(share, Fraction(met, len(near)))
    return share


def _repaid_note(row, repaid):
    """What a row says of being read as a repayment: its own payments where they are known, and those of others."""
    def named(rows):
        rows = sorted(rows)
        return "、".join(map(str, rows)) if len(rows) <= 6 else f"{'、'.join(map(str, rows[:5]))} 等 {len(rows)} "
    shown = sorted(repaid, key=lambda other: (other != row, len(repaid[other]), other))[:SPELLED_LEAST]
    note = REPAID_CONVENTION if row in repaid else REPAID_CONVENTION + "（本行自己没有对上的合计）"
    return note + "：" + "；".join(f"第 {other} 行等于第 {named(repaid[other])} 行付款的合计" for other in shown)


def _turns(ledger, flag):
    """Whether a table without a balance changed to writing the rows of a flag with a minus: from the first of
    them on none is written without one. Rent paid each month in one amount reads like money that came back."""
    rows = [fact for fact in ledger if fact["flag"] == flag and fact["time"] and not fact["held"]]
    minus = [fact["time"] for fact in rows if fact["sign"] == "-"]
    return len(minus) >= SPELLED_LEAST and not any(fact["sign"] == "+" and fact["time"] > min(minus) for fact in rows)


def _likes(ledger, spent):
    """{(flag, amount): its rows without a minus, by time} that a minus may take back, but those in ``spent``."""
    likes = defaultdict(list)
    for fact in ledger:
        if _plain_flag(fact) and fact["time"] and not fact.get("reversal") and (fact["path"], fact["row"]) not in spent:
            likes[fact["flag"], fact["amount"]].append(fact)
    for rows in likes.values():
        rows.sort(key=lambda fact: (fact["time"], fact["row"]))
    return likes


def _last_like(fact, rows):
    """Take out of ``rows`` the last one up to ``fact`` and of its party, one that names it first."""
    end = bisect_right(rows, fact["time"], key=lambda other: other["time"])
    for alike in (_same_party, _one_party):
        for index in range(end - 1, -1, -1):
            if alike(rows[index], fact):
                return rows.pop(index)
    return None


def _takes_back(fact, likes, signs, known=None):
    """The row a minus takes back where no balance says how the money moved: the last like it of its flag and
    amount, in a table that writes most rows of that flag without a minus. Nothing else takes it back.
    ``known``: the one a refund already found (_refunded)."""
    if signs[fact["flag"], "+"] <= signs[fact["flag"], "-"]:
        return None
    return known or _last_like(fact, likes.get((fact["flag"], fact["amount"]), ()))


def _refunded(ledger, likes):
    """The rows of ``likes`` that a row saying it is a refund gives back, each taken out of them: a minus beside
    the row's own flag, or money the other way. And {(path, row) of the refund: the row it found}."""
    given, refunds = defaultdict(list), {}
    for fact in sorted((fact for fact in ledger if fact["flag"] and fact["time"] and (fact["held"] or fact["refund"])),
                       key=lambda fact: (fact["time"], fact["row"])):
        flag = fact["flag"] if fact["sign"] == "-" else _turned(fact["flag"])
        if (back := _last_like(fact, likes.get((flag, fact["amount"]), ()))) is not None:
            given[flag, fact["amount"]].append(back)
            refunds[fact["path"], fact["row"]] = back
    for rows in given.values():
        rows.sort(key=lambda fact: (fact["time"], fact["row"]))
    return given, refunds


def flag_outcomes(books, proven, paired, taken, spent=(), folded=(), ledgers=None, minuses=None, received_back=None,
                  accounts=None):
    """{(path, row): outcome} of the rows whose flag or minus the balances of their ledger decide. ``taken``
    receives {(path, row): the row its minus takes back}: counted against its flag though no balance shows it; None
    where that is no more likely than a payment, a question unless the balances around it tell.
    ``spent``: the rows of every reversal, those left to the strict pairing too. ``folded``: the copies of a table
    printed twice (table_restorations.copies): a copy without a balance takes the answer of its first print.

    ``minuses`` receives each row counted as paid by its 出 and minus alone, in a ledger that writes as many payments
    without one or paid the same amount so: it counts, and is asked about, since it may be money back (2026-12-24).
    ``received_back`` receives each 出 with a minus that counts as received if it is left to a question: only so do
    the balances about it close, or, where they do not tell, two rows like it at least were received and none paid,
    in a ledger that writes most of its payments without a minus. ``accounts``: `_accounts` of the file.

    A negative beside a flag: 出 with a minus is a payment in a table that
    writes its payments so, and a payment taken back in a table that writes
    them without one, as a balance of one shows. A balance that reads such a
    row as received is a breakpoint in the first, its direction in the
    second. A row its balances do not reach follows the rows of the same flag
    and sign whose balances prove them, when they all agree
    (reversal and refund wording is only corroboration: such a row speaks for
    its like, never for a plain one); and, with no row proved, a ledger where
    every 出 is negative and every 进 positive, whose minus is notation.
    A minus no balance reads is notation where a card's repayments are printed so (_spelled). Beside 进 it is else
    money given back where a like row that went through stands before it (_takes_back) and the table did not change
    its notation (_turns); beside 出 such a row proves nothing. Any other negative has no direction and goes to
    2+1; a positive beside a flag always has the flag's, unless a proved deposit's balances turn it.
    """
    outcomes = {}
    for ledger, moved, verdict, against in books:
        proofs, signs, proved, contrary, alike = defaultdict(Counter), Counter(), {}, set(), Counter()
        asked = _asked([fact for fact in ledger if _plain_flag(fact)], against,
                       any(moved.get(fact["row"]) == {fact["flag"]} for fact in ledger if _plain_flag(fact)))
        agreed = Counter(chain_direction(fact, proven)[0] == fact["flag"] for fact in ledger if _plain_flag(fact)
                         and (fact["path"], fact["row"]) not in folded
                         and not fact.get("reversal") and not fact["refund"] and chain_direction(fact, proven)[0])
        constant, turned = verdict in CONSTANT, 0
        # One flag on every row and too little to say why a balance moves the other way: as written, and asked about
        # once. A row whose order is open is no proof (against), but enough to ask.
        debt = verdict in {"owing", "unshown"} or (
            verdict not in CONSTANT and any(fact.get("card_named") for fact in ledger)
            and _titled_debt(ledger, _balance_meaning(ledger, moved)[0]))
        one_flag = len({fact["flag"] for fact in ledger if fact["flag"]}) == 1
        # A reversal is read by the balance below, except on a card. So is, under one flag, a row whose own two balances
        # deny it: it asks. Under two flags table_restorations weighs such a row.
        stepped = {fact["row"] for fact in ledger if one_flag and not debt and _plain_flag(fact) and not fact.get("reversal")
                   and verdict in {"stand", "rows"} and fact.get("witness") and moved.get(fact["row"]) == {_turned(fact["flag"])}
                   and chain_direction(fact, proven)[0] == _turned(fact["flag"])}
        # Where no more rows bear their flag out than deny it, the whole book may be read upside down (a loan, two columns
        # exchanged): nothing is turned.
        if len(stepped) > ALONE_AGAINST or len(stepped) >= sum(moved.get(fact["row"]) == {fact["flag"]} for fact in ledger if fact["flag"]):
            stepped = set()
        contra = {fact["row"] for fact in ledger if _plain_flag(fact) and fact["row"] not in stepped
                  and not (fact.get("reversal") and not (debt and fact.get("card_ledger")))
                  and moved.get(fact["row"]) == {fact["flag"] if debt else _turned(fact["flag"])}}
        kept = ((verdict in {"rows", "stand", "owing", "unshown"} or verdict == "question" and not against) and contra
                and one_flag and not _reads_upwards(ledger, debt))
        asks = next((fact for fact in ledger if (fact["path"], fact["row"]) not in paired), None) if verdict == "reversed_beside" else None
        for fact in ledger:
            key = fact["path"], fact["row"]
            if not fact["flag"] or key in paired:
                continue
            signs[fact["flag"], fact["sign"]] += not fact["held"] and key not in folded
            allowed = moved.get(fact["row"], set())
            chain, basis = chain_direction(fact, proven)
            if _plain_flag(fact) or fact["basis"] == BOOK_BASIS:
                if verdict in TURNED_BOOKS:
                    outcomes[key] = ("direction", fact["direction"], BOOK_BASIS, False, BESIDE_REASON if fact is asks else None)
                elif kept and fact["row"] in contra and not (fact.get("witness") and fact["row"] in against):
                    kept = False
                    outcomes[key] = "direction", fact["direction"], fact["basis"], True, CONSTANT_KEPT_REASON
                elif verdict == "question":
                    # Only the balances of a proved deposit turn a flag; anything less leaves it standing.
                    outcomes[key] = ("direction", fact["direction"], fact["basis"], bool(allowed) and fact["flag"] not in allowed,
                                     asked.get(fact["row"]))
                elif fact["row"] in stepped:
                    outcomes[key] = "direction", chain, basis, False, TURNED_DOUBT_REASON
                elif verdict == "rows" and fact["row"] in against and fact.get("witness"):
                    outcomes[key] = ("question", BOOK_CONFLICT)
                elif (constant or verdict == "mostly") and allowed != {fact["flag"]}:
                    turned += allowed == {_turned(fact["flag"])}
                    outcomes[key] = (("direction", _turned(fact["flag"]), RUNNING_BASIS, False,
                                      CONSTANT_REASONS[verdict] if verdict == "constant" or constant and turned == 1 else None)
                                     if allowed == {_turned(fact["flag"])} else
                                     ("direction", fact["direction"], fact["basis"], True,
                                      CONSTANT_ROW_REASON if constant else ROW_DOUBT_REASON))
                elif (verdict in {"stand", "rows"} and fact.get("reversal") and fact.get("witness")
                      and allowed == {chain} == {_turned(fact["flag"])}):
                    # 出 beside a reversal may name the payment taken back.
                    outcomes[key] = ("direction", chain, basis)
            elif fact.get("flagged_negative"):
                # A minus stands for money out unless the chain too proves money in.
                direction = next(iter(allowed)) if len(allowed) == 1 else None
                if verdict == "constant_owed" and chain:
                    chain = _turned(chain)  # The chain reads every balance as money held.
                worded, trusted = fact.get("reversal") or fact["refund"], agreed[True] and not agreed[False]
                if direction == "in" and chain != "in" and not (worded and trusted):
                    direction = None
                if len(allowed) != 1 and chain and chain in (allowed or {chain}) and worded and trusted:
                    # One date or second leaves the order open. The written order settles a worded row where it
                    # reads every plain row as its flag does: in a debt it would read them all the other way.
                    direction = chain
                if (verdict in {"stand", "rows"} and agreed[False] >= (1 if fact.get("reversal") else 2) and not agreed[True]
                        and not fact.get("witness")):
                    # The plain rows all move the other way: this may be a debt, whose minus is money back.
                    direction = None
                    contrary.add(key)
                if verdict == "owing" and direction:
                    direction = _turned(direction)
                elif verdict == "unshown":
                    direction = None
                proved[key] = direction
                if direction and key not in folded:  # A row printed again is no second proof.
                    proofs[fact["flag"], bool(fact["held"])][direction] += 1
                    if fact["flag"] == "out" and not fact.get("reversal") and not fact.get("marked"):
                        alike[direction] += 1
        # Balances that stand before each posting (flagged_books) say nothing of how a row moved.
        ahead = (not any(moved.get(fact["row"]) for fact in ledger if not fact.get("witness"))
                 and _stands_before(ledger) >= 3)
        copies = {(fact["path"], fact["row"]): (fact["path"], folded[fact["path"], fact["row"]]) for fact in ledger
                  if (fact["path"], fact["row"]) in folded} if proved else {}
        for key, first in copies.items():
            if key in proved and first in proved:
                shown = {proved[key], proved[first]} - {None}
                proved[key] = proved[first] = shown.pop() if len(shown) == 1 else None
        minus_is_out = signs["out", "-"] >= signs["out", "+"]
        # A minus takes a payment back only where the table writes its payments without one: more of them,
        # and a balance that proves one of those paid.
        taken_back = not minus_is_out and any(
            fact["flag"] == "out" and fact["sign"] == "+" and not fact["held"] and moved.get(fact["row"]) == {_turned("out") if verdict == "owing" else "out"}
            for fact in ledger)
        stated_out = constant or verdict in {"stand", "rows", "owing", "unshown"}
        balanced = any(fact.get("balance") is not None for fact in ledger)
        paid = {fact["amount"] for fact in ledger if _plain_flag(fact) and fact["flag"] == "out"}
        notation = minus_is_out and not signs["out", "+"] and not signs["in", "-"] and verdict in {"stand", "rows", "owing", "unshown"}
        written_minus = any(fact["flag"] == "out" and fact["sign"] == "-" and not fact["held"] and not _says(fact)
                            for fact in ledger)
        firsts = [fact for fact in ledger if (fact["path"], fact["row"]) not in folded] if proved else []
        printed = Counter((fact["flag"], fact["sign"]) for fact in firsts
                          if not fact["held"] and (fact["path"], fact["row"]) not in paired)
        # Neither a payment taken back nor one that may not have been made shows what was repaid.
        against_minus, came_first, came_printed = (accounts or {}).get((ledger[0]["own"], ledger[0]["currency"]), (False, None, ()))
        until, repaid = (None, None) if balanced or not stated_out else _spelled(
            [fact for fact in firsts if (fact["path"], fact["row"]) not in paired and (fact["path"], fact["row"]) not in spent
             and not (fact["flag"] == "out" and fact.get("reversal")) and fact.get("doubt") in {None, "unexplained"}],
            printed, against_minus, came_first)
        # Whether two rows at least like an 出 with a minus were received and none paid, by whether it says so itself.
        ways_out = {held: Counter(way for fact in firsts if fact["flag"] == "out" and (held or not fact["held"])
                                  and (way := proved.get((fact["path"], fact["row"])))) for held in (False, True)}
        likely = {held: ways["in"] >= 2 and not ways["out"] for held, ways in ways_out.items()}
        likes, turns = _likes(firsts, spent), {flag: _turns(firsts, flag) for flag in ("in", "out")}
        received = {(fact["amount"], fact["time"]) for rows in likes.values() for fact in rows if fact["flag"] == "in"}
        refunded, refunds = _refunded([fact for fact in firsts if (fact["path"], fact["row"]) not in spent], likes)
        written_plus = any(fact["flag"] == "out" and fact["sign"] == "+" and not fact["held"] and not _says(fact)
                           for fact in ledger)
        for fact in ledger:
            key = fact["path"], fact["row"]
            if key not in proved or copies.get(key) in proved:
                continue
            plain = proofs[fact["flag"], False]
            # The balances about it say that it was received, though they do not prove it: it was not paid.
            ways = (ledgers.closes(fact) if fact["flag"] == "out" and not proved[key] and not fact.get("reversal")
                    and fact["time"] is not None and verdict != "unshown" and not ahead else set())
            came_in = (fact["flag"] == "out" and not proved[key] and not fact.get("reversal") and fact["time"] is not None
                       and (moved.get(fact["row"]) == {"in"} or ways == {"in"}))
            # The balances say that some of the open rows about it came back, not which.
            unclear = ways == {"in", "out"}
            peers = plain + proofs[fact["flag"], True] if fact["held"] else plain
            steady = verdict in {"stand", "rows", "owing"} and not fact["held"] and not fact.get("witness")
            bare = stated_out and not peers and not fact["held"] and fact["time"] and fact.get("balance") is None
            if steady and fact["flag"] == "out" and proved[key] != "out" and plain["in"] * 5 < plain.total():
                # The table writes a payment with a minus. A balance that reads one as received may be a
                # row left out; one row written another way does not change that.
                direction = "out", "explicit_direction", proved[key] == "in"
            elif verdict == "question" or steady and proved[key] == "in" and (not taken_back or plain["out"] > plain["in"] or fact["flag"] == "in"):
                direction = None
            elif fact.get("reversal") and not proved[key]:
                # It takes back what its flag names, unless the ledger writes every payment 出 with a minus.
                usual = fact["flag"] == "out" and written_minus and not written_plus
                direction = "out" if usual else _turned(fact["flag"]), "explicit_direction"
            elif minus_is_out and not proved[key] and set(peers) == {"in"}:
                direction = None
            elif proved[key]:
                direction = proved[key], WITNESS_BASIS if fact.get("witness") else RUNNING_BASIS
            elif len(peers) == 1 and (set(peers) == {"out"} or fact["held"] or peers["in"] >= 2):
                direction = next(iter(peers)), PEER_BASIS, *((True, CONSTANT_ROW_REASON) if constant else ())
            elif bare and fact["flag"] == "in" and until and fact["time"] <= until:
                # The turn of the notation may print one row both ways, in another table of the file too: then the other one counts.
                direction = None if (fact["amount"], fact["time"]) in received or (fact["amount"], fact["time"]) in came_printed else (
                    "in", "explicit_direction", False, None, _repaid_note(fact["row"], repaid))
            elif bare and fact["flag"] == "out" and _takes_back(fact, likes, printed, refunds.get(key)) is not None:
                # A payment like it before proves nothing (2026-12-25): it counts as paid, and asks.
                direction = taken[key] = None
            elif bare and (back := _takes_back(fact, likes, printed, refunds.get(key))) is not None:
                direction = taken[key] = None
                if not turns[fact["flag"]] and not back.get("doubt"):
                    direction, taken[key] = (_turned(fact["flag"]), "explicit_direction"), back["row"]
            elif bare and _takes_back(fact, refunded, printed) is not None:
                # A refund that says so gave that row back: this may be it once more, or a payment.
                direction = taken[key] = None
            elif (not peers and not fact["held"] and fact["status"] == DECIDED and key not in contrary
                  and (notation or stated_out and fact["flag"] == "out"
                       and not proofs["out", True]["in"])):
                # No balance reads the minus: it agrees with 出 (2026-12-04), unless a like row was money back.
                direction = "out", "explicit_direction", *((True, CONSTANT_ROW_REASON) if constant else ())
                if minuses is not None and ways != {"out"} and (
                        balanced and fact["amount"] in paid or signs["out", "-"] <= signs["out", "+"] > 0 and not plain["out"]):
                    minuses.add(key)
            else:
                direction = None
            if ((came_in or unclear) and direction == ("out", "explicit_direction")
                    or (unclear or ways == {"out"}) and direction == ("in", PEER_BASIS)):
                direction = None  # The balances about a row come before what its like were.
            if (direction is None and key not in taken and fact["flag"] == "out" and stated_out and not proved[key] and key not in contrary
                    and verdict != "unshown" and fact["time"] is not None and agreed[True] and not agreed[False]):
                # The flags of the ledger are right. Where the balances about the row close with it paid, so it was, as
                # its flag says. Else, whatever its summary says, it is as every other 出 with a minus that a balance
                # proves, where those were money back and the ledger writes its payments without a minus.
                if ways == {"out"}:
                    direction = "out", "explicit_direction"
                elif ways <= {"in"} and set(alike) == {"in"} and alike["in"] >= 2 and not minus_is_out and moved.get(fact["row"]) != {"out"}:
                    direction = "in", PEER_BASIS
            if received_back is not None and fact["flag"] == "out" and verdict != "question":
                told = moved.get(fact["row"], set())
                # In what may be a debt, the balances tell the opposite of what they would of money held.
                shown_ways = [{proved[key]} - {None}, ways, told]
                if key in contrary:
                    shown_ways = [ledgers.closes(fact, owed=True) if fact["time"] is not None else set(), set(map(_turned, told))]
                seen = next((way for way in shown_ways if len(way) == 1), None)
                if seen == {"in"} or seen is None and not unclear and not minus_is_out and likely[bool(fact["held"])]:
                    received_back.add(key)
            outcomes[key] = (("direction", *direction) if direction else
                             ("question", CONFLICT if fact["flag"] == "in" and not fact["held"] else "negative_amount"))
        for key, first in copies.items():
            if key in proved and first in outcomes:
                outcomes[key] = outcomes[first]
                if first in taken:
                    taken[key] = taken[first]
                if received_back is not None and first in received_back:
                    received_back.add(key)
    return outcomes


def card_side_stands(details):
    """Whether nothing else the row notes leaves the side of its card action open."""
    return {QUESTION, "balance_chain_basis", ROLE_FIELD, PAIR_ROW_FIELD, SUSPECT_FIELD}.isdisjoint(details)


def card_action_side(details, flow):
    """A second proof requires the original sign, named bill and a complete, agreeing action.

    Recheck at the file boundary. A balance-derived side, a free-form
    fragment or a role in the other party's book is insufficient.
    """
    value = details.get("source_signed_amount")
    if (details.get(BOOK_NAMED_FIELD) != BOOK_TITLE or details.get(BOOK_KIND_FIELD) != LIABILITY_BOOK
            or details.get("direction_basis") not in {RUNNING_BASIS, WITNESS_BASIS, SIGN_BASIS}
            or not card_side_stands(details)
            or not isinstance(value, str) or not re.fullmatch(r"[+-]?[0-9]{1,36}(?:[.][0-9]{1,2})?", value)):
        return None
    amount = Decimal(value)
    own, words = flow.get("self_account"), (flow.get("summary") or "").strip()
    if (not own or not amount or amount.copy_abs() != flow.get("amount") or not flow.get("currency")
            or flow.get("payer_account") == flow.get("payee_account")):
        return None
    if amount > 0 and own == flow.get("payer_account") and words in {"消费", "取现", "年费", "手续费", "分期"}:
        return "out"
    if amount < 0 and own == flow.get("payee_account") and words == "还款":
        return "in"
    return None


def _confirmed_purchase_classes(facts):
    """A repeated header can continue the very same card statement.

    Check only the bank's own classes. A balance, a memo, a different
    account, currency, title or sheet cannot supply these observations.
    """
    classes = defaultdict(set)
    repeated = defaultdict(set)
    denied = set()
    for f in facts:
        if not f.get("by_card") or f.get("card_ledger") or not f.get("table") or not f.get("own"):
            continue
        book = (f["path"], f["table"], f["columns"], f["own"], f.get("card"), f.get("sub"), f["currency"])
        if (not _signed_alone(f) or f.get("balance") is not None or f.get("open_currency")
                or not f.get("countable") or f.get("reversal") or not f.get("shop")):
            denied.add(book)
            continue
        way = f.get("kind_way")
        if not way:
            continue
        if way != ("out" if f["sign"] == "+" else "in"):
            denied.add(book)
            continue
        classes[book, f["header"]].add(way)
        if way == "out":
            repeated[book].add((f["path"], f["row"]))
    supported = {book for (book, _), ways in classes.items() if len(ways) == 2}
    return {row for book in supported - denied for row in repeated[book]}


def _columns_stated(facts, majorities, way):
    """{ledger: ({rows whose balances move against their 收入 or 支出 column}, {rows whose balances agree})} of the
    rows that column states: no flag that denies it, no reversal, the sign the column usually writes."""
    ledgers = defaultdict(lambda: (set(), set()))
    for fact in facts:
        if (fact["column"] and not fact["held"] and not fact.get("reversal") and fact["status"] != "other"
                and fact["sign"] == majorities.get((fact["path"], fact["header"], fact["column"]))
                and fact["flag"] in {None, "", _read(fact, majorities)} and (moved := way(fact))):
            ledgers[_ledger(fact)][moved == _read(fact, majorities)].add(fact["row"])
    return ledgers


def _opposed(against, agree):
    """How a row that states no direction reads the balances of a ledger whose written directions they deny: True
    as money owed, where three deny them and one in ten at most agrees, False as they stand, None where they do not."""
    return (len(against) >= 3 and len(agree) * 10 <= len(against)) if len(against) > len(agree) else None


def _flags_opposed(books, proven):
    """{(path, row): _opposed} of the rows no flag settles, in the ledgers with written flags.

    Where the moments say nothing of the order (a day of several rows), the balances are taken row after row as
    the rows' own directions are."""
    rows = {}
    for ledger, moved, verdict, against in books:
        agree = {fact["row"] for fact in ledger if _plain_flag(fact) and not fact.get("reversal") and not fact["refund"]
                 and moved.get(fact["row"]) == {fact["flag"]}}
        reads = (True if verdict in {"owing", "unshown"} else _opposed(against, agree) if verdict in {"question", "rows"} else None)
        if reads is None and verdict in {"stand", "rows"}:
            said = {fact["row"]: way == fact["flag"] for fact in ledger
                    if _plain_flag(fact) and not fact.get("reversal") and not fact["refund"]
                    and (way := chain_direction(fact, proven)[0])}
            reads = _opposed({row for row, same in said.items() if not same}, {row for row, same in said.items() if same})
        if reads is not None:
            rows.update({(fact["path"], fact["row"]): reads for fact in ledger
                         if not _plain_flag(fact) or fact.get("reversal")})
    return rows


def _card_region(members):
    """F53 (review B1): a liability book is named only by its header or
    pre-table markers; action words never make one."""
    return any(fact.get("card_ledger") for fact in members)


def _signed_alone(fact):
    """Whether nothing written on a row but its sign says which way the money went."""
    return (not fact["flag"] and not fact["column"] and not fact.get("declared") and not fact["coded"]
            and fact["sign"] in {"+", "-"} and fact["status"] != "other" and fact["basis"] in {None, SIGN_BASIS}
            and (fact["sign_read"] or fact["positive_candidate"] or bool(fact.get("unworded"))))


def _owed_by_kind(members, chain):
    """({rows of a book whose balance is money owed}, {rows of a book it may be}, {rows to ask about}, {rows of a
    book whose balances deny a class}).

    Purchases that raise the balance show a card's debt where the account is written as a card and nothing calls
    it a deposit: three rows prove it, one in ten at most saying otherwise, and fewer leave the whole book open,
    as half of the rows do.
    Elsewhere they may be a shop's sales: such rows keep what their balances say, and ask where the balances
    deny most of the classes the book writes."""
    books, owed, unsure, asked, denied = defaultdict(list), set(), set(), set(), set()
    for fact in members:
        if not fact["flag"] and not fact["column"] and fact["status"] != "other":
            books[_book(fact)].append(fact)
    for book in books.values():
        said = {fact["row"]: fact["kind_way"] == chain[fact["row"]][0] for fact in book
                if fact.get("kind_way") and not fact["held"] and not fact.get("reversal") and chain.get(fact["row"], (None,))[0]}
        rows, against = {fact["row"] for fact in book}, {row for row, agrees in said.items() if not agrees}
        if not against:
            continue
        most = len(against) * 2 >= len(said)
        if (most and all(fact.get("by_card") for fact in book)
                and not any(fact.get("balance_kind") == "held" for fact in book)):
            # One class in ten may be written oddly: it asks, and turns no book.
            proved = len(against) >= 3 and (len(said) - len(against)) * 10 < len(said)
            (owed if proved else unsure).update(rows)
            asked |= said.keys() - against if proved else set()
        else:
            denied |= rows
            asked |= against if most or all(fact.get("by_card") for fact in book) else set()
    return owed, unsure, asked, denied


def _agreed(counts):
    """The way that rows agree on, one in ten at most the other way (2026-12-24), or None."""
    return next((way for way in ("in", "out") if counts[way] and counts[_turned(way)] * 10 < counts.total()), None)


def _plus_shown(rows, chain):
    """How often the balances show a plus as money received ("in") and as money paid ("out")."""
    return Counter(way if fact["sign"] == "+" else _turned(way) for fact in rows
                   if not fact.get("reversal") and (way := chain.get(fact["row"], (None,))[0]))


def _kinds_say(rows):
    """How often the bank's own class of a posting names a plus as money received ("in") and as money paid ("out").
    A reversal says nothing: its class names the posting taken back."""
    return Counter(fact["kind_way"] if fact["sign"] == "+" else _turned(fact["kind_way"]) for fact in rows
                   if fact.get("kind_way") and not fact.get("reversal"))


def _shown_apart(members, alone):
    """What two balances around a row without one show a plus to mean: "out" where the later moved by the opposite
    of the signed sum of the rows after the earlier, "in" where by the sum itself and none denies it, or None.
    A row without an account stands in the one account of its table. Too little to read a sign by, it raises a question alone; rows of one moment have no order to add in."""
    owns = {fact["own"] for fact in members if fact["own"]}
    ledgers, borne = defaultdict(list), None
    for fact in members:
        if fact["status"] != "other" and (fact["own"] or len(owns) == 1):
            ledgers[fact["own"] or next(iter(owns)), fact["currency"]].append(fact)
    for ledger in ledgers.values():
        ledger.sort(key=lambda fact: fact["row"])
        times = [fact["time"] or "" for fact in ledger]
        if any(fact.get("by_card") for fact in ledger) or len(set(times)) < len(times):
            continue
        if times == sorted(times, reverse=True):
            ledger.reverse()
        elif times != sorted(times):
            continue
        last = total = None
        for fact in ledger:
            plain = fact["row"] in alone or _signed_alone(fact) and not fact["own"]
            total = (total + Decimal(fact["amount"]) * (1 if fact["sign"] == "+" else -1)
                     if total is not None and plain and not fact["held"] and not fact.get("reversal") else None)
            if fact.get("balance") is not None and fact.get("chain_balance"):
                balance = Decimal(fact["balance"])
                if total and last - balance == total:
                    return "out"
                if total and balance - last == total:
                    borne = "in"
                last, total = balance, Decimal(0)
    return borne


def _earliest(rows, members):
    """The first posting by time of the rows that enter the ledger, or None. Those of one moment follow the page, up
    it where the table prints the latest first."""
    rows = [fact for fact in rows if fact.get("countable")]
    times = [fact["time"] for fact in sorted(members, key=lambda fact: fact["row"]) if fact["time"]]
    newest = bool(times) and times[0] > times[-1]
    return min(rows, key=lambda fact: (fact["time"] or "", -fact["row"] if newest else fact["row"]), default=None)


def _ask_unproved(members, outcomes_of, asked, shown, *, disputed=frozenset(), borrowed=frozenset(), linked=False):
    """Leave no direction without evidence silent (2026-12-25): a row that nothing but its sign reads counts, and asks.

    Evidence is the row's own balance or class, or what the table shows a sign to mean (``shown``: whether the
    balances read any row, the currencies in which a minus is vouched for as money paid, what the balances say of each row,
    the rows of books that owe, and the currencies whose classes alone read a card's bill: both signs and no balance).
    Where the balances read other rows, each row they do not reach asks for itself, and of those that write no
    balance the earliest of an account for all. Where they read none, one question stands for the table.
    ``disputed``: the currencies whose balances deny the convention: there each account asks for itself.
    ``borrowed``: the currencies that take the convention from another one's minus, which vouches for none of them.
    Each currency asks for itself (ruling of 2027-01-02): no answer passes from one to another.
    ``linked``: returns ``[(rows, how their question begins, bases)]``, the rows that wait for one answer (``_asked_by``)."""
    signs, vouched, placed, owed, classed = shown
    waiting = []
    for fact in members:
        key = fact["path"], fact["row"]
        outcome = outcomes_of(fact).get(key)
        if (outcome is None or outcome[0] != "direction" or outcome[2] not in {SIGN_BASIS, KIND_BASIS}
                or fact["flag"] or fact["column"] or fact.get("declared") or fact["sign"] not in {"+", "-"}):
            continue
        way, kind = outcome[1], fact.get("kind_way")
        if kind and fact.get("reversal"):
            kind = _turned(kind)
        if (kind == way or placed.get(fact["row"], (None,))[0] == way
                or fact["currency"] in vouched and fact["currency"] not in borrowed and way == ("in" if fact["sign"] == "+" else "out")
                or outcome[2] == KIND_BASIS and fact["currency"] in classed and fact["row"] not in owed):
            continue
        waiting.append((fact, bool(asked.get(key) or outcome[4:] and outcome[4])))
    if not waiting:
        return []
    # If the region disproves a common convention, one account cannot answer
    # for another. The question stays with each unreached ledger.
    each = bool(signs) or any(fact["row"] in owed for fact, _ in waiting)
    alone = [item for item in waiting if each or item[0]["currency"] in disputed]
    shared = [item for item in waiting if not each and item[0]["currency"] not in disputed]
    chosen, groups, at = [], [], lambda fact: (fact["path"], fact["row"])
    if alone:
        blank = defaultdict(list)
        for fact, _ in alone:
            if fact.get("balance") is None:
                blank[_ledger(fact)].append(fact)
        first = {found["row"] for rows in blank.values() if (found := _earliest(rows, members))}
        chosen += [(fact, UNSEEN_REASON) for fact, told in alone if not told and (
            fact.get("balance") is not None or fact["row"] in first)]
        groups += [([at(fact) for fact in rows], (UNSEEN_REASON,), {SIGN_BASIS, KIND_BASIS}) for rows in blank.values() if len(rows) > 1]
    if shared:
        # A question that stands on a row already speaks for its currency; before the reading of each currency by itself, for the table.
        spoken = {fact["currency"] if linked else None for fact in members if fact["currency"] not in disputed
                  and asked.get((fact["path"], fact["row"])) in {APART_REASON, REPAID_REASON} and fact.get("countable")}
        parts = defaultdict(list)
        for fact, _ in shared:
            parts[fact["currency"] if linked else None].append(fact)
        for currency, rows in parts.items():
            if currency in spoken:
                continue
            first = _earliest(rows, members)
            chosen += [(first, UNPROVED_REASON)] if first else []
            groups.append(([at(fact) for fact in rows], (UNPROVED_REASON,), {SIGN_BASIS, KIND_BASIS}))
    for fact, reason in chosen:
        key, outcomes = (fact["path"], fact["row"]), outcomes_of(fact)
        outcome = (*outcomes[key], False)[:4]
        outcomes[key] = *outcome, asked.get(key) or reason
    return groups if linked else []


def _by_currency(rows, apart):
    """The rows one answer for the table may reach: those of one currency, or where not ``apart`` (earlier readings) all."""
    parts = defaultdict(list)
    for fact in rows:
        parts[fact["currency"] if apart else None].append(fact)
    return parts.values()


def _plus_means(rows, chain, owed=False):
    """{row: what a plus means on it, "in", "out" or None}, of one table's rows that write no direction but a sign.

    An account's statement writes money received as plus, a card's bill writes it as minus. The balances show
    which it is; without them the bank's own class of the postings. Where the own account is written as a
    card, its sign alone says nothing (2026-12-24): balances or classes must agree. Under an account's heading
    a plus is received (D4) unless the balances that can be read deny it (one alone, among more than ten rows,
    speaks for its own row), or the classes on more than half of the rows; then it is open, for 消费 may be a
    shop's sale there. Balances turn the signs where three rows agree on it and the classes do not stand against
    them: such a book may owe its balance. Fewer than three never overrule the classes of a card.
    ``owed``: rows of books that do."""
    shown = _plus_shown(rows, chain)
    denied = _agreed(shown) == "out"
    turned = denied and shown["out"] >= 3 and (owed or _agreed(_kinds_say(rows)) != "in")
    meant = {}
    for by_card in (True, False):
        some = [fact for fact in rows if bool(fact.get("by_card")) == by_card]
        classes = _kinds_say(some)
        if turned:
            way = "out"
        elif owed and shown:
            way = "in" if shown["in"] else "out"
        elif not by_card and shown:
            way = None if denied and (shown["out"] > 1 or len(some) <= 10) else "in"
        elif not by_card:
            way = None if classes["out"] * 2 > len(some) else "in"
        elif shown:
            way = "in" if _agreed(shown) == "in" and (shown["in"] >= 3 or _agreed(classes) != "out") else None
        elif classes:
            way = _agreed(classes)
        else:
            way = "in" if all(fact.get("balance_kind") == "held" for fact in some) else None
        meant.update((fact["row"], way) for fact in some)
    return meant


def _card_balances(members, chain):
    """({row: (way, basis)}, whether they were turned, whether they are borne out): what the balances of a card's bill
    say of each row. Read as money owed they may deny the rows that say 消费 or 还款, two at least and twice as many
    as agree: then they are the credit left, or a debt written with a minus, and tell the opposite, as far as those
    words are right. Where the signs of the bill bear out the debt, only one such row in ten may agree, or one in ten
    of those that name no instalment and no charge (``charged``). They are borne out where as many agree, turned or not."""
    worded = [fact for fact in members if fact.get("action") and not fact.get("reversal") and chain[fact["row"]][0]]
    told = Counter(chain[fact["row"]][0] == fact["action"] for fact in worded)
    firm = Counter(chain[fact["row"]][0] == fact["action"] for fact in worded if not fact.get("charged"))
    if told[False] >= 2 and told[False] >= 2 * told[True] and (
            _agreed(_plus_shown(members, chain)) != "out" or told[True] * 10 < told.total()
            or firm[False] >= 2 and firm[True] * 10 < firm.total()):
        return {row: (_turned(way), CARD_BASIS) if way else (way, basis) for row, (way, basis) in chain.items()}, True, True
    return chain, False, told[True] >= 2 and told[True] >= 2 * told[False]


def _card_plus(members, chain, *, separate=False):
    """The proved meaning of a plus and the fallback suggested by a named bill.
    Independent steps must agree on both signs in the separate-book reading.
    The bank's own classes can also prove a convention. A memo cannot."""
    if not {fact["sign"] for fact in members} >= {"+", "-"}:
        return None, None
    shown, classes = _plus_shown(members, chain), _kinds_say(members)
    worded = Counter(fact["action"] if fact["sign"] == "+" else _turned(fact["action"]) for fact in members
                     if fact.get("action") and not fact.get("reversal"))
    if separate:
        # A spend raises debt. A sign without its own step cannot help prove
        # the convention that would in turn give that row its direction.
        rises = owed_tables.positive_rises(
            (fact["sign"], way == "out") for fact in members
            if (way := chain[fact["row"]][0]) and chain[fact["row"]][1] in {RUNNING_BASIS, WITNESS_BASIS})
        proved = None if rises is None else "out" if rises else "in"
        if not proved and classes.total() >= 2 and (kind := _agreed(classes)) and not shown[_turned(kind)]:
            proved = kind
    else:
        proved = "out" if shown["out"] >= 2 and _agreed(shown) == "out" else _agreed(classes) if classes.total() >= 2 else None
    return proved, proved or (_agreed(worded) if all(fact.get("card_named") for fact in members) else None)


def _card_settled(members):
    """Whether a table named a card's bill writes amounts of either sign, and its worded rows bear a plus for money
    spent out but for one in ten (2026-12-24)."""
    worded = Counter(fact["action"] == ("out" if fact["sign"] == "+" else "in") for fact in members
                     if fact.get("action") and fact["sign"] in {"+", "-"})
    return (all(fact.get("card_named") for fact in members) and any(fact["sign"] == "-" for fact in members)
            and worded[True] and worded[False] * 10 <= worded.total())


def _card_outcome(fact, chain, owes=False, proved=None, meant=None, settled=False, *, separate=False):
    """A row of a card's bill. Its balance comes first, then a proved sign convention.
    A memo is a clue. ``owes`` means the balances corroborate the convention or the other actions."""
    written, action, (direction, basis) = "out" if fact["sign"] == "+" else "in", fact.get("action"), chain
    back = action and fact.get("reversal")  # The word names the posting taken back.
    if separate and owes and action and direction and direction != action and not back and basis in {RUNNING_BASIS, WITNESS_BASIS}:
        return ("direction", direction, basis, False, CARD_STEP_REASON)
    if separate and proved and not direction and not fact.get("reversal") and not fact.get("pair_conflict"):
        # A proved convention outranks a memo even if the memo happens to
        # match the usual card convention. A bank's own class outranks both.
        signed = proved if fact["sign"] == "+" else _turned(proved)
        kind = fact.get("kind_way")
        convention = "同一表区、本方账卡和币种的记录证明，" + (
            "正为本方付出、负为本方收入" if proved == "out" else "正为本方收入、负为本方付出")
        if kind and kind != signed:
            return ("direction", kind, KIND_BASIS, False, CARD_KIND_REASON,
                    convention + "；本行交易类型与此相反，暂按交易类型计入")
        opposed = action and action != signed
        if opposed:
            convention += "；本行摘要与此相反，暂按金额符号计入"
        return ("direction", signed, SIGN_BASIS, False, CARD_SIGN_REASON if opposed else None, convention)
    if action == written and not (back and (direction or not fact.get("marked"))):
        if owes and direction and direction != written:
            return ("direction", direction, basis, False, RAISED_SIGN_REASON)
        # A question about a memo cannot turn a direction its own balance proves.
        if separate and direction == written and basis in (RUNNING_BASIS, WITNESS_BASIS):
            return ("direction", written, basis)
        return ("direction", written, CARD_BASIS)
    if direction:
        return ("direction", direction, basis)
    signed = written if settled and not action or meant == "out" else _turned(written) if meant else None
    if back:
        return ("direction", signed or (written if fact.get("marked") else _turned(action)), CARD_BASIS)
    if not action:
        return ("direction", signed, CARD_BASIS) if signed else (
            "question", "negative_amount" if fact["sign"] == "-" else "missing_direction")
    if signed in {None, action} or not proved and not fact.get("kind_way"):
        return ("direction", action, CARD_BASIS)
    # The bank's own class stands against the sign; a mere word does not where the sign is proved.
    return ("direction", action if fact.get("kind_way") else signed, CARD_BASIS, False, CARD_ROW_REASON)


def _ask_card_words(members, outcomes_of, chain, proved, turned, borne_out, *, row_answers=None):
    """One question for a card's bill whose directions rest on what its summaries say (2026-12-25): a word there is
    a clue, and no proof. The row's own balance is, or its class, or what the bill's signs are proved to mean; but
    not where the balances had to be turned to agree with the words, or deny the row."""
    def open_(fact, way):
        shown = chain[fact["row"]][0]
        if turned or shown and shown != way:
            return True
        # A class that opposes the sign of its row explains nothing while the signs are open.
        return not (proved or shown or way == fact.get("kind_way") == ("out" if fact["sign"] == "+" else "in"))
    waiting = [fact for fact in members if (outcome := outcomes_of(fact).get((fact["path"], fact["row"])))
               and outcome[0] == "direction" and outcome[2] not in {SIGN_BASIS, KIND_BASIS}
               and outcome[4:5] != (CARD_STEP_REASON,) and (
                   open_(fact, outcome[1]) if outcome[2] == CARD_BASIS else
                   # A balance that denies the word may be the credit left, unless other rows bear the debt out.
                   not borne_out and fact.get("action") and not fact.get("reversal") and fact["action"] != outcome[1])]
    reason = CARD_WORD_REASON
    if row_answers is not None:
        # The row-direction entry discloses no bulk decision about action words.
        # An answer resolves its row. The remaining clues still need a review.
        reason += "；指定只对本行生效，其余待核行需另行核对"
        unanswered = []
        for fact in waiting:
            key = fact["path"], fact["row"]
            if way := row_answers.get(key):
                outcomes_of(fact)[key] = ("direction", way, ANSWER_BASIS)
            else:
                outcome = outcomes_of(fact)[key]
                if outcome[2] == CARD_BASIS:
                    outcomes_of(fact)[key] = (*outcome[:3], False, None, CARD_ACTION_CONVENTION)
                unanswered.append(fact)
        waiting = unanswered
    if first := _earliest(waiting, members):
        key = first["path"], first["row"]
        outcome = outcomes_of(first)[key]
        outcomes_of(first)[key] = (*outcome[:3], False, reason, *outcome[5:])
    return [(fact["path"], fact["row"]) for fact in waiting]


def _refused(facts, unlocated):
    """The rows whose code says that they did not succeed (table_status.success_code), and that no balance shows to have
    moved money: their own balance before, that of the row before them in their book, or the balance chain. A book the
    chain cannot read as a whole (a row elsewhere without a time or an account) still shows its own rows. Where no code
    for a success stands, only a balance that repeats the one before it says that the row moved nothing. So it is of a
    row marked 已冲正, where the balances are those of each row (``told``)."""
    # The tables of one layout in which a code for a success stands: there the other code records none.
    answered = {fact.get("columns") for fact in facts if fact.get("success") == "yes"}
    asked = [fact for fact in facts if fact.get("success") == "no" or fact.get("reversed")]
    if not asked:
        return []
    ledgers, proven = _Ledgers(facts, _column_majorities(facts)[0]), _chain_movements(facts, unlocated, chain_breaks(facts))

    def change(fact):
        """What the balance changed by since the row before, or None."""
        before = fact.get("before_balance")
        if before is None and fact["time"] and ledgers.place(fact):
            before = ledgers.rows[_book(fact)][ledgers.place(fact) - 1].get("balance")
        return None if None in (before, fact.get("balance")) else Decimal(fact["balance"]) - Decimal(before)

    def told(fact):
        """Whether the row before or after moves the balance by its own amount: a table that prints the balance of the
        day's end on every row repeats it on all of them, so the row after tells only within the day, or beside a day
        of this row alone."""
        rows, place = ledgers.rows[_book(fact)], ledgers.place(fact)

        def moves(other):
            now, above = ledgers.balance(other), ledgers.above(other)
            return None not in (now, above, other["amount"]) and abs(now - above) == Decimal(other["amount"]) != 0
        while place and rows[place - 1].get("reversed") and rows[place - 1]["time"][:10] == fact["time"][:10] and (
                None is not ledgers.balance(rows[place - 1]) == ledgers.above(rows[place - 1])):
            place -= 1  # Another of the day that moved nothing.
        before, after = rows[max(place - 1, 0):place], rows[ledgers.place(fact) + 1:ledgers.place(fact) + 2]
        return any(map(moves, before)) or any(moves(other) and (
            other["time"][:10] == fact["time"][:10] or not before or before[0]["time"][:10] != fact["time"][:10]) for other in after)

    def failed(fact):
        if chain_direction(fact, proven)[0] or fact["amount"] is None:
            return False
        moved = change(fact)
        if fact.get("success") != "no":
            return moved == 0 and bool(fact["time"]) and told(fact)
        return moved == 0 if fact.get("columns") not in answered else moved is None or abs(moved) != Decimal(fact["amount"])
    return [fact for fact in asked if failed(fact)]


def _never_moved(facts, refused, taken=frozenset(), owing=frozenset()):
    """({(path, row): its partner's row}, open): the reversals that take back a row recorded as not successful before any
    successful one is asked: those of its number, and those the balance shows to have moved nothing (what a success
    moved comes back by moving). A reversal whose balance moved, or whose number a successful row bears, is none.
    ``open``: those with neither a number nor a balance to tell by that follow a row not successful more closely than
    a successful one; they take back neither, and are marked. A row that says itself that it was taken back (已冲正) is
    the one, unless a number says otherwise, or another that says so did move and has no reversal yet. ``taken``: the rows that have an answer already."""
    ledgers, found, unclear = _Ledgers([*facts, *refused], _column_majorities(facts)[0], owing, idle=refused), {}, set()
    idle = {(fact["path"], fact["row"]) for fact in refused}
    waiting, numbers = defaultdict(list), defaultdict(list)
    for fact in facts:
        if not fact.get("reversal") and fact["time"] and not placeholder_number(fact["number"]):
            numbers[_book(fact), fact["amount"], fact["number"]].append(fact)
    for fact in refused:
        if not fact.get("reversal") and _pairable(fact):
            waiting[_book(fact), fact["amount"]].append(fact)
    for back in sorted((fact for fact in facts if fact.get("reversal") and _pairable(fact)
                        and (fact["path"], fact["row"]) not in taken), key=_order):
        rows = [fact for fact in waiting[_book(back), back["amount"]] if (fact["path"], fact["row"]) not in found
                and ledgers.place(fact) < ledgers.place(back) and _one_party(fact, back)]
        number = back.get("original_number") or back["number"]
        if not rows or ledgers.went(back) or any(  # A short counter starts again each day; a receipt is no original.
                ledgers.place(fact) < ledgers.place(back) and _number_reach(fact, back)
                and (_read(fact, ledgers.majorities) != ledgers.way(back) or fact["sign"] != back["sign"])
                for fact in numbers.get((_book(back), back["amount"], number), ())):
            continue
        alike = [] if placeholder_number(number) else [fact for fact in rows if fact["number"] == number]
        same = [fact for fact in alike if _number_reach(fact, back) == "own"]
        if (came := ledgers.came(back, idle, rows)):
            continue

        def before(fact):
            key = fact["path"], fact["row"]
            return (key not in taken and key not in found and _book(fact) == _book(back) and fact["amount"] == back["amount"]
                    and _pairable(fact) and ledgers.place(fact) < ledgers.place(back) and _one_party(fact, back))
        still = ledgers.balance(back) is not None and ledgers.balance(back) == ledgers.above(back) or came is False
        if same or still:
            original = max(same or rows, key=ledgers.place)
            if not still and not ledgers.idle(original, back):
                # The balances about it say that something moved, or have nothing to say it by.
                unclear.add((back["path"], back["row"]))
                continue
            found[original["path"], original["row"]], found[back["path"], back["row"]] = back["row"], original["row"]
        elif sum(map(before, (fact for fact in facts if fact.get("reversed")))) > sum(map(before, (fact for fact in facts if fact.get("reversal")))):
            continue  # One marked as taken back that did move still waits for its reversal.
        elif ledgers.balance(back) is None and any(fact.get("reversed") for fact in rows):
            original = max((fact for fact in rows if fact.get("reversed")), key=ledgers.place)
            found[original["path"], original["row"]], found[back["path"], back["row"]] = back["row"], original["row"]
        elif (far := any(_number_reach(fact, back) for fact in alike)) or ledgers.balance(back) is None:
            last = max(map(ledgers.place, rows))
            paid = [ledgers.place(fact) for fact in facts if not fact.get("reversal") and _pairable(fact) and fact["amount"] == back["amount"]
                    and _book(fact) == _book(back) and ledgers.place(fact) < ledgers.place(back) and _one_party(fact, back)]
            if paid and (far or max(paid) < last):
                unclear.add((back["path"], back["row"]))
    return found, unclear


def _undone(facts, refused, paired, left, owing=frozenset()):
    """{(path, row): its partner's row}: the reversals left without an original that take back a row that a
    mark calls taken back (已冲正) and that moved nothing, where no balance says that the reversal moved money and no
    successful row may be its original: neither of the two moved any. A row that only failed is not told so: the
    reversal counts and is marked (2026-12-24). ``left``: the reversals to ask for."""
    refused = [fact for fact in refused if fact.get("reversed")]
    if not refused:
        return {}
    ledgers, idle = _Ledgers([*facts, *refused], _column_majorities(facts)[0], owing), {(fact["path"], fact["row"]) for fact in refused}
    paid = defaultdict(list)
    for fact in facts:
        if not fact.get("reversal") and (fact["path"], fact["row"]) not in paired and _pairable(fact):
            paid[_book(fact), fact["amount"]].append(fact)
    backs = [fact for fact in facts if fact.get("reversal") and (fact["path"], fact["row"]) not in paired
             and left(fact) and fact["time"] and ledgers.went(fact) is None and not ledgers.came(fact, idle)
             and not any(_one_party(item, fact) and not ledgers.refuted(item, fact) and item["time"] <= fact["time"]
                         and ledgers.way(item) != ledgers.way(fact) for item in paid[_book(fact), fact["amount"]])]
    return _reversal_pairs([*backs, *(fact for fact in refused if not fact.get("reversal"))], ledgers) if backs else {}


def _bounded_returns(facts, ledgers, paired, final, folded, unlocated, idle, blocked, endpoint_rows, evidence=None):
    """Count a returned payment and its retries in one source range.

    Two different cell patterns describe opposite edges between two balances.
    Starting at the pre-payment balance, every feasible walk alternates. With
    at least one pair, the only possible excess is zero or one payment. The
    next posting's starting balance decides which. Print counts are capacities,
    never amounts. Neither gross multiplicity nor a particular copy is proved.
    """
    workbook = return_interval.version() >= 3
    hours = evidence.hours if workbook and evidence is not None else {}
    idle_books = defaultdict(set)
    if workbook:
        for f in idle:
            idle_books[_ledger(f)[:4]].add(subaccount(f["card"]))
    else:
        idle = {(f["path"], f["header"]) for f in idle}

    def key(f):
        return f["path"], f["row"]

    def reliable(f):
        return (_plain_flag(f) and f["direction"] == f["flag"] and f["countable"]
                and f["currency"] and f["own"] and f.get("cells") and f["chain_balance"]
                and f["amount"] and f["balance"] is not None and not f["reason"] and not f["strict"]
                and not any(f.get(k) for k in ("before", "held", "standing", "unreached", "utc",
                                               "card_ledger", "card_named", "open_currency", "reversed"))
                and f.get("balance_kind") not in {"owed", "unclear"} and key(f) not in blocked)

    def boundary(rows):
        return (len({f["cells"] for f in rows}) == 1 and all(
            reliable(f) and not _says(f) and key(f) not in paired
            and not any(final.get(key(f), ())[3:])
            and final.get(key(f), ("direction", f["flag"]))[:2] == ("direction", f["flag"])
            for f in rows))

    def prove(run, left, right, payments, returns):
        ledger = _ledger(run[0])
        if not workbook and ledger[:2] in unlocated:
            return "表区有未定位的记录，需核实账号、币种和时间"
        failed = idle_books.get(ledger[:4])
        if (not workbook and ledger[:2] in idle or failed and (
                "" in failed or not (sub := subaccount(run[0]["card"])) or sub in failed)):
            return "需排除同表区失败或未入账记录的影响"
        if not boundary(left):
            return "需唯一可信的同币种前一笔余额"
        if not boundary(right):
            return "需同币种后一笔唯一可信的余额、金额和收付方向"
        if not all(map(reliable, run)) or len({f["card"] for f in (*left, *run, *right)}) != 1:
            return "需核实同一账卡的余额、状态和明示收付方向"
        d, r = payments[0], returns[0]
        banks = {f["interval_bank"] for f in (*left, *run, *right) if f.get("interval_bank")}
        if workbook:
            from .account_keys import whole_number
            if not whole_number(d["own"]):
                return "需核实本方账号"
            for f in (*left, *run, *right):
                if f.get("interval_alternatives") or f.get("interval_currency_conflict"):
                    return "需核实同一账卡和币种"
                banks.update(f.get("interval_banks", ()))
            # A coarser clock cannot order an overlapping boundary.
            earlier, later = return_interval.clock(left[0], hours), return_interval.clock(right[0], hours)
            if any(earlier + "~" >= stamp or stamp + "~" >= later
                   for stamp in (return_interval.clock(f, hours) for f in run)):
                return "需核实冲正区间与前后交易的先后顺序"
        if len(banks) > 1:
            return "需核对本方开户行与余额所属账本"
        if not d["counter"] or len({(f["counter"], f["counter_name"]) for f in run}) != 1:
            return "需核实原交易与冲正的对方账号及户名"
        if (len({f["number"] for f in run}) != 1 or any(f["row_number"] for f in run)
                or any(f["original_number"] and (not f["reversal"] or placeholder_number(d["number"])
                                                 or f["original_number"] != d["number"]) for f in run)):
            return "需核实交易流水号和原交易引用"
        if (len({(f["cells"], _printed(f), f["reversal"]) for f in run}) != 2
                or len({f["time"] for f in run if not f["midnight"]}) > 1
                or _says(d) or d["refund"] or d["flag"] == r["flag"] or d["amount"] != r["amount"]):
            return "需分清同一时段的其他交易及重印记录"
        start, end = left[0], right[0]
        opening = ledgers.balance(start)
        paid = opening + ledgers.change(d, d["flag"])
        closing = ledgers.balance(end) - ledgers.change(end, end["flag"])
        if (ledgers.balance(r) != opening or ledgers.balance(d) != paid
                or closing not in (opening, paid) or paid == opening):
            return "需核对冲正前后余额和区间内缺漏的交易"
        retry = closing == paid
        if len(payments) < 1 + retry:
            return "余额显示再次收付，缺少重付原行"

        # Prefer an existing reciprocal link. A second containing redundant
        # prints can defeat the full sequence check. Require the same matcher
        # to find a pair on the shortest feasible walk of actual source rows.
        pairs = paired
        reverse_rows = {f["row"] for f in returns}
        anchor = next((f for f in payments if pairs.get(key(f)) in reverse_rows
                       and pairs.get((f["path"], pairs[key(f)])) == f["row"]), None)
        if anchor is None:
            sample = [start, *payments[:1 + retry], r, end]
            pairs = _told_pairs(sample, _Ledgers(sample, {}))
            anchor = next((f for f in payments if pairs.get(key(f)) == r["row"]), None)
        if anchor is None:
            return "缺少可核实的原交易与冲正配对"
        # Allocate only after proof. Preserve an already free representative
        # where possible. For interchangeable prints retain the matcher's
        # nearest-copy convention for links, never for the count.
        free = min((key(f) for f in payments if f is not anchor),
                   key=lambda k: (k in paired, k not in folded, -abs(k[1] - pairs[key(anchor)]))) if retry else None
        originals = {f["row"] for f in payments if key(f) != free}
        # A later printing needs the same opening entry, the exact payment
        # and return cells, and the same closing operation. Conflicting
        # closings can only leave a proposed payment open for review.
        close = tuple(end.get(field) for field in (
            "time", "amount", "flag", "sign", "card", "counter", "counter_name", "number", "original_number"))
        if workbook:
            close += (return_interval.clock(end, hours),)
        scope = (_book(d)[1:], d["card"], frozenset(banks)) if workbook else (_book(d), d.get("sub"))
        signature = (*scope, start["cells"], close, d["cells"], r["cells"])
        intervals.append((left, run, right, signature))
        for f in run:
            k = key(f)
            link(k, key(anchor))
            old = paired.get(k)
            if k == free:
                proposed[k] = None
            elif f["reversal"]:
                proposed[k] = old if old in originals else anchor["row"]
            else:
                proposed[k] = old if old in reverse_rows else pairs[key(anchor)]
        return None

    def link(a, b):
        links[a].append(b)
        links[b].append(a)

    # A different book cannot supply an edge or the closing balance.
    involved = {_ledger(f) for f in facts if f.get("time") and f.get("reversal")}
    books, links, notes, proposed = defaultdict(list), defaultdict(list), {}, {}
    intervals = []
    for f in facts:
        if f["time"] and _ledger(f) in involved:
            books[_ledger(f)].append(f)
    for rows in books.values():
        if not any(f["reversal"] for f in rows):
            continue
        days = {f["time"][:10] for f in rows if f["midnight"] and hours.get(key(f)) is None}

        def moment(f):
            if f["time"][:10] in days:
                return f["time"][:10]
            return return_interval.clock(f, hours) if f["midnight"] else f["time"]

        groups = [list(g) for _, g in groupby(sorted(rows, key=moment), moment)]
        for i, run in enumerate(groups):
            if len(run) < 3 or not any(f["reversal"] for f in run):
                continue
            payments = [f for f in run if not f["reversal"]]
            returns = [f for f in run if f["reversal"]]
            if not payments or len({f.get("cells") for f in run}) == len(run):
                continue
            shared = {f["amount"] for f in payments} & {f["amount"] for f in returns}
            if not shared:
                continue
            why = prove(run, groups[i - 1] if i else [], groups[i + 1] if i + 1 < len(groups) else [],
                        payments, returns)
            if why:
                notes.update((key(f), "重付笔数未定：" + why) for f in run if f["amount"] in shared)

    # A physical header does not start another account. Check other
    # sections of the book, including an unlocated row or a link whose two
    # ends are both in proposed. Freeze the vetoes before applying a change.
    if not intervals:
        if notes:
            return_interval.observed()
        return notes

    owners = {}
    closings = defaultdict(set)
    for _, run, right, signature in intervals:
        closings[signature].add(ledgers.balance(right[0]))
        for f in run:
            owners[key(f)] = signature
    if workbook:
        veto = return_interval.competitors(intervals, facts, endpoint_rows, unlocated, evidence, subaccount)
    else:
        veto = _earlier_competitors(intervals, facts, unlocated, idle, endpoint_rows)
    for k, row in paired.items():
        other = k[0], row
        if k in proposed or other in proposed:
            link(k, other)
            if owners.get(k) != owners.get(other):
                veto.update((k, other))
    pending = list((links.keys() - proposed.keys()) | veto)
    while pending:
        for k in links[pending.pop()]:
            if k in proposed:
                del proposed[k]
                notes[k] = "重付笔数未定：需核实跨区间的冲正配对"
                pending.append(k)
    if notes or proposed:
        return_interval.observed()
    for k, row in proposed.items():
        if row is None:
            notes[k] = (return_interval.CONFLICT if len(closings[owners[k]]) > 1 else
                        "同一时段有重印记录，前后余额证实冲正后仍有一笔收付。相同原行中哪一行是再次收付，无法区分。")
            paired.pop(k, None)
            final.pop(k, None)
        else:
            paired[k] = row
            final[k] = "pair", row
    return notes


def _earlier_competitors(intervals, facts, unlocated, idle, endpoint_rows):
    """The sheet-local competition check recorded by return-interval-v1/v2."""
    def key(f):
        return f["path"], f["row"]

    regions = defaultdict(set)
    touched = {_book(run[0]) for _, run, _, _ in intervals}
    incomplete = set()
    unknown = {path for path, _ in unlocated | idle}
    for f in facts:
        book = _book(f)
        if book in touched:
            regions[book].add(f["header"])
            if not f.get("time") or f.get("utc"):
                incomplete.add(book)
        if not f.get("own") or not f.get("currency") or f.get("open_currency"):
            unknown.add(f["path"])
    # Tables headed payer and payee enter a separate reading. An operation
    # there can still be the use of the balance in this account's interval.
    extra = defaultdict(list)
    for record in endpoint_rows:
        if not all(record.ends) or not record.currency or record.waits:
            unknown.add(record.path)
        for account in set(record.ends):
            book = record.path, account, record.currency
            if book not in touched:
                continue
            if not record.time or record.failed or record.zoned:
                incomplete.add(book)
            else:
                extra[book].append(record)
    incomplete.update(book for book in touched if book[0] in unknown)
    # Sorting a coarse timestamp puts it at the start of its interval.
    # Even the very next posting under the same header can therefore be
    # inside the claimed balance interval. The copies map below excludes
    # only the participants in this exact proof.
    same_header = return_interval.version() >= 2
    overlapping = touched if same_header else {k for k, headers in regions.items() if len(headers) > 1} | extra.keys() | incomplete
    veto = set()
    if overlapping:
        # A day, a minute, a second and an exact instant are different
        # intervals. Use the coarser of a boundary and an outside posting
        # for each comparison. A second strictly past the close cannot
        # account for money that had already moved.
        def width(f):
            if f.get("midnight"):
                return 10
            stamp = f["time"]
            if stamp.endswith(":00") and not f.get("interval_seconds"):
                return 16
            return 26 if len(stamp) > 19 else 19

        timeline = defaultdict(list)
        copies = defaultdict(set)
        for f in facts:
            if (book := _book(f)) in overlapping and f.get("time"):
                extent = width(f)
                timeline[book, extent].append((f["time"][:extent], f["row"], f["header"], f.get("sub") or ""))
        for book, entries in extra.items():
            for entry in entries:
                extent = width({"time": entry.time, "midnight": entry.time.endswith(" 00:00:00"),
                                "interval_seconds": entry.interval_seconds})
                timeline[book, extent].append((entry.time[:extent], entry.row, -1, ""))
        for values in timeline.values():
            values.sort()
        for left, run, right, signature in intervals:
            if signature[0] in overlapping:
                for f in (*left, *run, *right):
                    copies[key(f)].add(signature)
        for left, run, right, signature in intervals:
            book = signature[0]
            if book not in overlapping:
                continue
            for extent in (10, 16, 19, 26):
                values = timeline.get((book, extent), ())
                start, stop = left[0], right[0]
                first = bisect_left(values, (start["time"][:min(extent, width(start))],))
                last = bisect_left(values, (stop["time"][:min(extent, width(stop))] + "~",))
                if (book in incomplete or last - first > 512
                        or any((same_header or header != run[0]["header"])
                               and not (sub and signature[1] and sub != signature[1])
                               and signature not in copies.get((book[0], row), ())
                               for _, row, header, sub in values[first:last])):
                    veto.add(key(run[0]))
                    break
    return veto


def decide(facts, unlocated, failed=(), answers=None, no_payment=None, beside=None, *, endpoint_rows=(), pre_debt=False, separate_books=True,
           interval_evidence=None, check_offset_steps=True, check_region_signs=True):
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
    pairing leaves unpaired. no_payment: {(path, row): "nothing" or
    "failed"} of the bank's answers to a query (feedback_limits.answer). flagged_negative, wording, kind_wording,
    balance_kind, table: what flagged_books reads a written flag by.
    beside: the columns of direction words that no heading names (words_beside).
    """
    from . import table_restorations
    from .table_structure_reading import words_beside
    final, status_final, fallback, asked, debts, unread = {}, {}, {}, {}, set(), set()
    if table_structure_reading.reversal_words() and any(f.get("comparison_utc") for f in facts):
        # Compare instants in their common domain. Keep the printed local
        # time on the journal and leave unzoned rows on their own clock.
        hours = interval_evidence.hours if interval_evidence is not None else {}

        def comparable(fact):
            instant = fact.get("comparison_utc")
            if instant:
                return {**fact, "printed_time": fact["time"], "time": instant}
            hour = hours.get((fact["path"], fact["row"]))
            return {**fact, "interval_hour": hour} if hour is not None else fact

        facts = [comparable(fact) for fact in facts]
        failed = [comparable(fact) for fact in failed]
    _by_subaccount(facts)
    # A row recorded as not successful takes part in nothing below, as one that writes 失败 does not.
    refused = _refused(facts, unlocated)
    if refused:
        left_out = {(fact["path"], fact["row"]) for fact in refused}
        facts = [fact for fact in facts if (fact["path"], fact["row"]) not in left_out]
    cards_read, waits = set(), []
    if not pre_debt:
        facts = owed_tables.signed(facts)

    # The same printed copies must not vote twice for either the book
    # orientation or the interpretation of a flag.
    def copies_of(rows):
        found = table_restorations.copies(rows)
        return owed_tables.book_reprints(rows, found) if separate_books else found

    reprints = copies_of(facts)
    if not pre_debt:
        cards_read, waits = owed_tables.verdicts(
            facts, lambda rows: _chain_movements(rows, unlocated if separate_books else (), chain_breaks(rows)),
            separate=separate_books, reprints=reprints)
    debt_key = owed_tables.book_key if separate_books else _region_of
    if cards_read:
        facts = [{**fact, "card_ledger": True} if debt_key(fact) in cards_read else fact for fact in facts]
        debts.update((fact["path"], fact["row"]) for fact in facts if debt_key(fact) in cards_read)
    written = facts
    own_books, unsaid_sides = set(), []
    if not pre_debt:
        own_books, unsaid_sides = owed_tables.mirrored(facts, lambda rows: _chain_movements(rows, (), chain_breaks(rows)))
    if own_books:
        facts = [owed_tables.turn(fact) if (fact["path"], fact["row"]) in own_books else fact for fact in facts]
    # A table waits for one thing at a time.
    held = {(fact["path"], fact["row"]) for _, rows, _ in waits for fact in rows}
    waits += [item for item in unsaid_sides if not any((fact["path"], fact["row"]) in held for fact in item[1])]
    # A ledger whose flags all stand against its balances is turned first, so
    # that every step below (reversal pairs too) reads its rows as they moved.
    books, as_written = _printed_once(facts, reprints), written
    del reprints
    turned = {(fact["path"], fact["row"]) for ledger, _, verdict, _ in books if verdict in TURNED_BOOKS
              for fact in ledger if _plain_flag(fact)}
    if turned:
        def turn(fact):
            if (fact["path"], fact["row"]) not in turned:
                return fact
            return {**fact, "flag": _turned(fact["flag"]), "direction": _turned(fact["direction"]), "basis": BOOK_BASIS}
        facts = [turn(fact) for fact in facts]
        books = [([turn(fact) for fact in ledger], *rest) for ledger, *rest in books]
    majorities, mixed = _column_majorities(facts)
    if mixed and any(fact.get("balance") is not None for fact in facts):
        cards, seen = {(fact["path"], fact["header"]) for fact in facts if fact.get("card_ledger")}, _chain_movements(facts, (), chain_breaks(facts))
        majorities, mixed = _column_majorities(facts, lambda fact: chain_direction(
            fact, seen, liability=(fact["path"], fact["header"]) in cards)[0])
    if not pre_debt:
        facts = _tell_numbered(facts, majorities)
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
    facts = evidence_first(facts, (*failed, *refused))
    unwatched = [fact for fact in facts if not watched(fact)]
    watched_rows = {(fact["path"], fact["row"]): watched(fact) for fact in facts}
    # Balances that run against the flags read the flags' way round, whether as money owed or as a question.
    owing = {(fact["path"], fact["row"]) for ledger, _, verdict, against in books
             if verdict in {"owing", "constant_owed"} or verdict == "question" and len(against) * 2 > len(ledger) for fact in ledger}
    constant = {(fact["path"], fact["row"]) for ledger, _, verdict, _ in books if verdict in CONSTANT for fact in ledger}
    ledgers = _Ledgers(facts, majorities, owing, constant, (*failed, *refused))
    doubts, held_doubts, rivals, held_rivals = {}, {}, {}, {}
    if PAIRS and failed:
        # The flags of a failed row are written as those of its ledger are.
        reversed_books = {(fact["path"], fact.get("table", fact["header"]), *_ledger(fact)[2:])
                          for ledger, _, verdict, _ in books if verdict in TURNED_BOOKS for fact in ledger[:1]}
        failed = [{**fact, "flag": _turned(fact["flag"])} if fact["flag"] and (
                      fact["path"], fact.get("table", fact["header"]), *_ledger(fact)[2:]) in reversed_books else fact
                  for fact in failed]
    # Written 失败 or by its code, a row that failed is asked for the same; one that says 失败 is no record of the ledger.
    idle, told = (*refused, *failed), {(fact["path"], fact["row"]) for fact in failed}

    def of_told(pairs):
        """The reversals among the pairs whose original says 失败, and the pairs of recorded rows."""
        return ({key: row for key, row in pairs.items() if (key[0], row) in told and not watched_rows.get(key)},
                {key: row for key, row in pairs.items() if key not in told and (key[0], row) not in told})
    never, unclear = _never_moved(facts, idle, owing=owing) if idle and PAIRS else ({}, set())
    voided, never = of_told(never)
    held_never = {key: row for key, row in never.items() if watched_rows.get(key) or watched_rows.get((key[0], row))}
    never = {key: row for key, row in never.items() if key not in held_never}
    settled = {*never, *unclear, *voided}
    paired, apart = _told_pairs(unwatched, ledgers, settled, doubts, rivals=rivals) if PAIRS else {}, set()
    if PAIRS and failed:
        found, apart = _of_failed([fact for fact in unwatched if (fact["path"], fact["row"]) not in settled], failed, ledgers, paired,
                                  {(key[0], row) for key, row in voided.items()})
        voided.update(found)
    # Without the reversals told apart, another one may take the payment they leave: it is asked the same.
    spent = {*never, *held_never, *((key[0], row) for key, row in voided.items())}
    fresh = apart | (_of_waiting(facts, idle, ledgers, paired, spent) if paired else set())
    while fresh:
        apart |= fresh
        doubts.clear()
        rivals.clear()
        paired = _told_pairs(unwatched, ledgers, {*settled, *apart}, doubts, rivals=rivals)
        fresh = _of_waiting(facts, idle, ledgers, paired, spent) if paired else set()
    paired |= voided
    left, undone = of_told(_undone(facts, idle, {**paired, **never, **held_never}, lambda fact: (
        not watched(fact) and (fact["path"], fact["row"]) not in apart), owing) if idle and PAIRS else {})
    paired |= left
    undone |= never
    if undone:
        paired.update(undone)
        back = [fact for fact in refused if (fact["path"], fact["row"]) in undone]
        facts, as_written = [*facts, *back], [*as_written, *back]
        watched_rows.update({(fact["path"], fact["row"]): False for fact in back})
        refused = [fact for fact in refused if (fact["path"], fact["row"]) not in undone]
    status_final.update({(fact["path"], fact["row"]): "refused" if fact.get("success") == "no" else "taken_back" for fact in refused})
    if PAIRS and table_structure_reading.reversal_words() and any(fact.get("comparison_utc") for fact in facts):
        paired.update(_across_clocks([fact for fact in facts if not watched_rows.get((fact["path"], fact["row"]))], {**paired, **held_never}, ledgers))
    # Money that came back in a row writing the payment's direction again. A row the table prints twice is one
    # posting: it is looked for among the first prints, and every copy takes the answer of its first. The strict
    # pairing reads its originals and the rows before them as the table writes them.
    folded = copies_of(facts)
    once = [fact for fact in facts if (fact["path"], fact["row"]) not in folded]
    if paired:
        # A row of a pair that is printed again goes out with it: neither print moved money of its own (2026-12-27).
        halves = {(key[0], folded.get(key, key[1])): partner for key, partner in paired.items()}
        paired.update({key: halves[key[0], first] for key, first in _prints(folded).items()
                       if key not in paired and (key[0], first) in halves and key not in apart and not watched_rows.get(key)})
    against_flag, likely = {}, {}
    returned = table_restorations.spread(table_restorations.find(
        once, majorities, paired=paired, fixed=_strict_reach(once, watched), unlocated=unlocated, folded=folded,
        refused=(*refused, *failed), contradicted=against_flag, answers=answers, likely=likely, no_payment=no_payment,
        stepped=check_region_signs), folded)
    # The balances about a row close over each posting once, however often the table prints it.
    single = (_Ledgers([fact for fact in once if (fact["path"], fact["row"]) in ledgers.line], majorities, owing, constant)
              if folded else ledgers)
    # The shared balance chain (F16), broken at the reversal class (F69).
    proven = _chain_movements(facts, unlocated, chain_breaks(facts, paired))
    if folded:
        # What the rows as printed leave open, each posting chained once under each header may tell: a copy stands between
        # it and the rows about it. Where both tell, the rows as printed do: leaving copies out joins rows that never met.
        seen, chained = set(), []
        for fact in sorted(facts, key=lambda fact: fact["row"]):
            key = fact["path"], fact["header"], folded.get((fact["path"], fact["row"]), fact["row"])
            if key not in seen:
                seen.add(key)
                chained.append(fact)
        proven = table_restorations.spread(_chain_movements(chained, unlocated, chain_breaks(chained, paired)), folded) | proven
    codes, unshown = _code_meanings(facts, unlocated, proven)
    words = _word_meanings(facts, unlocated)
    regions, adjustments = defaultdict(list), set()
    for fact in facts:
        regions[fact["path"], fact["header"]].append(fact)
        if fact.get("wording") in reversal_spelling.ADJUSTMENTS:
            adjustments.add((_book(fact), fact["amount"]))
    # The pair of each strict-read reversal, if the strict pairing forms none.
    settled = {*paired, *held_never, *unclear, *((fact["path"], fact["row"]) for fact in facts if fact.get("moved_alike") or fact.get("alike"))}
    rescue = _reversal_pairs(facts, ledgers, {*settled, *apart}, held_doubts, held_rivals) if PAIRS else {}
    if rescue:
        def untold():
            told = _of_failed(facts, failed, ledgers, {**paired, **held_never, **rescue})[1] if failed else set()
            return rescue.keys() & (told | _of_waiting(facts, idle, ledgers, rescue, spent, {**paired, **rescue}))
        while fresh := untold():
            apart |= fresh
            held_doubts.clear()
            held_rivals.clear()
            rescue = _reversal_pairs(facts, ledgers, {*settled, *apart}, held_doubts, held_rivals)
    taken, minuses, received_back = {}, set(), set()
    flagged = flag_outcomes(books, proven, paired, taken, {**paired, **rescue}, folded, single, minuses, received_back,
                            _accounts(facts))
    opposed = _flags_opposed(books, proven)
    standing = _standing(facts, unlocated, proven)
    # The ledgers whose other written flags bear the balances out, more of them than deny them.
    borne = Counter()
    for fact in facts:
        if _plain_flag(fact) and not fact.get("reversal") and not fact["refund"] and (way := chain_direction(fact, proven)[0]):
            borne[_ledger(fact)] += 1 if way == fact["flag"] else -1
    shown, borrowing, card_questions = [], [], []

    def printed_once(rows):
        """The rows without those printed again beside their first: a copy proves nothing more of what a sign means."""
        there = {(fact["path"], fact["row"]) for fact in rows}
        return [fact for fact in rows if (fact["path"], folded.get((fact["path"], fact["row"]))) not in there]
    timed = {(fact["path"], fact["row"]): moved.get(fact["row"]) for ledger, moved, *_ in books for fact in ledger}
    purchases = _confirmed_purchase_classes(facts) if separate_books and check_region_signs else set()
    contrary_signs = set()
    for region, members in regions.items():
        card, borne_signs = _card_region(members), defaultdict(Counter)
        # A book with a step can disprove the column convention for a book without
        # one. It cannot supply that book's direction or lend it a balance.
        if separate_books and check_region_signs and not card:
            for f in members:
                if _signed_alone(f) and not f.get("reversal") and (f["path"], f["row"]) not in paired:
                    way = chain_direction(f, proven)[0]
                    if way and (f["path"], f["row"]) not in folded:
                        borne_signs[f["currency"]]["in" if way == ("out" if f["sign"] == "-" else "in") else "out"] += 1
            # Three steps that agree and less than one in ten against prove it: the odd row speaks for itself alone.
            contrary_signs.update((region, currency) for currency, told in borne_signs.items()
                                  if told["out"] and not (told["in"] >= 3 and _agreed(told) == "in"))
        # One status code on every row tells none from another: the first that counts asks what it means.
        same_code = (len(members) > 1 and members[0].get("state") and len({fact.get("state") for fact in members}) == 1
                     and not any((fact["path"], fact["row"]) in standing for fact in members))
        for fact in members:
            if fact.get("doubt"):
                # The row counts; the balances alone can settle its question.
                if chain_direction(fact, proven, liability=card)[0]:
                    status_final[fact["path"], fact["row"]] = "counted"
                elif (fact["path"], fact["row"]) in standing:
                    status_final[fact["path"], fact["row"]] = "refused" if fact.get("success") == "no" else {"hold": "void", "conflict": "failed"}.get(fact["doubt"], "pending")
                elif same_code:
                    status_final[fact["path"], fact["row"]] = "same", fact["state"]
    # Status codes describe the printed column. Sign evidence follows the balance streams.
    sign_groups = list(owed_tables.sign_groups(regions.values(), proven)) if separate_books else regions.values()

    def convention_of(fact):
        """What the sign convention is judged by: one region can mix currencies, and a balance speaks for its own alone."""
        return fact["currency"] if separate_books and check_region_signs else None
    for members in sign_groups:
        region, card = _region_of(members[0]), _card_region(members)
        chain = {fact["row"]: chain_direction(fact, proven, liability=card) for fact in members
                 if fact["status"] != "other"}

        def target(fact):
            """Strict held rows and both rows of their region's pairs wait for the strict pairing."""
            return fallback if watched(fact) else final

        if card:
            plain = [fact for fact in members if fact["row"] in chain and fact["sign"] in {"+", "-"} and not (
                fact["flag"] or fact["column"] or fact.get("declared") or (fact["path"], fact["row"]) in paired)]
            fresh = printed_once(plain)
            told, turned, borne_out = _card_balances(fresh, chain)
            witnesses = [fact for fact in fresh if owed_tables.sign_eligible(fact) and not fact.get("code")
                         and (fact["path"], fact["row"]) not in folded
                         and (fact["path"], fact["row"]) not in returned] if separate_books else fresh
            proved, meant = _card_plus(witnesses, told, separate=separate_books)
            shown_plus = _plus_shown(witnesses, told)
            owes = borne_out or ((separate_books or proved == "out") and proved is not None
                                  and shown_plus[proved] >= 2 and _agreed(shown_plus) == proved)
            settled = _card_settled(witnesses if separate_books else members)
            for fact in members:
                key = fact["path"], fact["row"]
                if fact["status"] == "other":
                    continue
                if key in paired:
                    target(fact)[key] = ("pair", paired[key])
                elif key in returned:
                    target(fact)[key] = ("direction", returned[key], RUNNING_BASIS)
                elif (separate_books and fact.get("flagged_negative") and not fact["held"]
                      and not fact.get("declared") and owed_tables.sign_eligible(fact)
                      and (debt_key(fact) in cards_read or borne_out)
                      and told[fact["row"]] in {(fact["flag"], RUNNING_BASIS), (fact["flag"], WITNESS_BASIS)}):
                    # The flag and the debt step agree. The generic negative
                    # fallback reads a rise as a deposit and could reverse it.
                    target(fact)[key] = ("direction", fact["flag"], "explicit_direction")
                elif key in flagged:
                    target(fact)[key] = flagged[key]
                elif fact["flag"] or fact["column"] or fact.get("declared") or fact["sign"] not in {"+", "-"}:
                    continue  # A flag, a 收入/支出 column or a closed declaration states the direction (M7).
                elif separate_books and fact.get("pair_conflict"):
                    # The first pass kept the cent conflict. A missing-side
                    # question would mask it with a generic negative warning.
                    continue
                elif (separate_books and debt_key(fact) in cards_read and fact.get("titled") == owed_tables.CARD
                      and not (fact.get("credit") and fact.get("shop"))
                      and not told[fact["row"]][0] and not proved and not meant
                      and not fact.get("reversal") and not fact.get("kind_way")):
                    # The steps identify the debt. A grade or network alone is
                    # no bill, and a lone minus is no stronger than a magnitude.
                    target(fact)[key] = ("question", "negative_amount" if fact["sign"] == "-" else "missing_direction")
                else:
                    target(fact)[key] = _card_outcome(
                        fact, told[fact["row"]], owes, proved, meant, settled, separate=separate_books)
            waiting = _ask_card_words(plain, target, told, proved, turned, borne_out,
                                      row_answers=(answers or {}) if separate_books else None)
            if separate_books and waiting:
                card_questions.append((waiting, (CARD_WORD_REASON,), None))
            continue
        # Balances that deny the directions a ledger writes read its other rows as money owed, or raise a question.
        for row, (way, basis) in list(chain.items()):
            if way and opposed.get((region[0], row)):
                chain[row] = _turned(way), basis
        negatives = [fact for fact in members if (fact["sign_read"] or fact.get("unworded"))
                     and (fact["path"], fact["row"]) not in paired]
        placed = chain
        if region in unlocated and any(not fact["flag"] and not fact["column"] and fact.get("balance") is not None for fact in members):
            # A row without an account leaves these balances unread. They still show what the signs of the others
            # mean, and whether a card owes them.
            seen = _chain_movements(members, (), chain_breaks(members, paired))
            if folded:
                fresh = printed_once(members)
                seen = table_restorations.spread(_chain_movements(fresh, (), chain_breaks(fresh, paired)), folded) | seen
            placed = {row: chain_direction(fact, seen) for fact in members if (row := fact["row"]) in chain}
        owed, unsure, doubted, denied = _owed_by_kind(members, placed)
        chain.update((fact["row"], chain_direction(fact, proven, liability=True)) for fact in members if fact["row"] in owed)
        alone = {fact["row"]: fact for fact in members if _signed_alone(fact) and (fact["path"], fact["row"]) not in paired
                 and (fact["path"], fact["row"]) not in flagged and not codes.get(fact.get("code"))}
        # Where a title or the bank's own classes speak of money owed, or a class (还款 may be money either way) says
        # otherwise of any row, the first of a ledger too, no balance says what a word means.
        named = words.get(region, {})
        if owed or unsure or doubted or denied or any(
                fact.get("balance_kind") in {"owed", "unclear"} or fact.get("kind_debt") or fact.get("action_word")
                or fact.get("kind_way") and not fact.get("reversal")
                and fact["kind_way"] != named.get(fact.get("code")) for fact in members):
            named = {}
        # Books whose balance is a debt speak for their own signs, and one that may be for none.
        others = [fact for row, fact in alone.items() if row not in owed and row not in unsure]
        both, fresh = any(fact["sign"] == "-" for fact in alone.values()), printed_once(others)
        meant = {**_plus_means(fresh, placed),
                 **_plus_means(printed_once([fact for row, fact in alone.items() if row in owed]), chain, True)}
        meant |= {row: meant[folded[fact["path"], row]] for row, fact in alone.items()
                  if row not in meant and folded.get((fact["path"], row)) in meant}
        balanced = any(fact.get("balance") is not None for fact in members)
        # Signs turned by the balances alone are asked about once.
        turned_row = next((fact["row"] for fact in others if meant[fact["row"]] == "out" and fact["own"] and fact.get("countable")), None) if (
            both and balanced and not any(fact.get("kind_way") for fact in others)) else None
        signs = _plus_shown(fresh, placed)
        card_kinds = _agreed(_kinds_say([fact for fact in fresh if fact.get("by_card")]))
        # A minus that three balances show as paid stands on every row, as a written flag does. A row whose
        # balance denies it is asked about by itself, and leaves the others as they are.
        firm = _agreed(signs) == "in" and signs["in"] >= 3
        denying = _agreed(signs) == "out" and signs["out"] >= 3
        # Two rows whose balances show a minus as paid, and none that shows otherwise, let the signs speak for the
        # rows no balance reaches: a ledger's first, and the first after a break (2026-12-24). So do the bank's own
        # classes that agree, a minus among them (two beside balances that prove too little), and two balances
        # around a row without one that no class denies. A column that writes every amount with a minus tells
        # nothing by it, as a flag that never changes does not (2026-12-25).
        paid_out, classes = [fact for fact in fresh if fact["sign"] == "-"], _kinds_say(fresh)
        mixed_signs = len(paid_out) < len(fresh)
        gaps = _shown_apart(members, alone) if both and not signs else None
        vouched = mixed_signs and not signs["out"] and (
            _plus_shown(paid_out, placed)["in"] >= 2 or gaps == "in" and not classes["out"]
            or _agreed(classes) == "in" and _kinds_say(paid_out)["in"] > balanced)
        classed, currencies = mixed_signs and not balanced, {fact["currency"] for fact in members}
        if separate_books and check_region_signs and len(currencies) > 1:
            # What vouches for a sign in one currency vouches for none in another.
            vouched, classed = set(), set()
            for currency in currencies:
                own, mine = [fact for fact in members if fact["currency"] == currency], [fact for fact in fresh if fact["currency"] == currency]
                minus, kinds, steps = [fact for fact in mine if fact["sign"] == "-"], _kinds_say(mine), _plus_shown(mine, placed)
                held_here = any(fact.get("balance") is not None for fact in own)
                if not 0 < len(minus) < len(mine):
                    continue
                if not held_here:
                    classed.add(currency)
                between = _shown_apart(own, {fact["row"]: fact for fact in own if fact["row"] in alone}) if not steps else None
                if not steps["out"] and (_plus_shown(minus, placed)["in"] >= 2 or between == "in" and not kinds["out"]
                                         or _agreed(kinds) == "in" and _kinds_say(minus)["in"] > held_here):
                    vouched.add(currency)
        else:
            vouched, classed = (currencies if proof else set() for proof in (vouched, classed))
        shown.append((members, (signs, vouched, placed, owed, classed)))

        placed_apart = {fact["row"] for fact in others} if firm or signs["out"] * 10 < len(fresh) else set()
        table_way = {meant[fact["row"]] for fact in others} if both else set()
        unread.update((region[0], row) for row in unsure)
        debts.update((region[0], row) for row in (*owed, *(
            fact["row"] for fact in others if fact.get("by_card") and meant[fact["row"]] == "out" and not balanced)))
        refuted = {convention_of(fact) for fact in members if fact["contradiction"]
                   or fact.get("flagged_negative") and flagged.get((fact["path"], fact["row"]), ())[:2] != ("direction", "out")}
        reached = set()
        for fact in members:
            direction = chain.get(fact["row"], (None, None))[0]
            if direction:
                reached.add(convention_of(fact))
            if fact["row"] not in placed_apart and (fact["sign_read"] and direction and direction != fact["direction"]
                                                    or fact["positive_candidate"] and direction == "out"):
                refuted.add(convention_of(fact))
        # Another book of this currency denies the convention, and no balance in this group speaks for it.
        denied_here = {currency for named_region, currency in contrary_signs if named_region == region}
        refuted |= denied_here - reached
        # A minus shows that the column writes signs. A currency without one of its own may take the convention from
        # another whose balances do not deny it; its rows then count, and ask. No direction or balance is taken over.
        writing = {convention_of(fact) for fact in negatives} - refuted
        positive = ({convention_of(fact) for fact in members} - refuted
                    if writing or not POSITIVE_NEEDS_REGION_NEGATIVE else set())
        borrowing.append(positive - writing if separate_books and check_region_signs else set())
        if gaps == "out" and (first := _earliest([fact for fact in others if fact["own"] and meant[fact["row"]] == "in"], members)):
            asked[region[0], first["row"]] = APART_REASON
        if (writing and all(fact.get("action_word") == "还款" for fact in negatives)
                and not any(chain[fact["row"]][0] for fact in members if fact["row"] in chain)
                and (first := next((fact for fact in negatives if fact.get("countable")), None))):
            # Nothing but repayments is negative: the signs count as written,
            # and one question asks whether this is a card's bill.
            asked[first["path"], first["row"]] = REPAID_REASON
        columns, columns_asked = _columns_stated(members, majorities, lambda fact: chain[fact["row"]][0]), {}
        for against, agree in columns.values():
            # A flag that agrees with the column leaves nothing to ask.
            spoken = [fact for fact in members if fact["row"] in against | agree and not fact["flag"]]
            if any(fact["row"] in against for fact in spoken):
                columns_asked.update(_asked(spoken, against, any(fact["row"] in agree for fact in spoken)))
        # Whether the balances confirm (True) or deny (False) each flag I or O, in the order of its own ledger.
        lettered = defaultdict(list)
        for fact in sorted((fact for fact in members if fact.get("letter")), key=lambda fact: (fact["time"] or "", fact["row"])):
            moved = chain[fact["row"]][0]
            lettered[_ledger(fact)].append((fact["row"], None if moved is None else moved == fact["flag"]))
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
            direction, basis = chain[fact["row"]]
            if (direction and direction != fact["flag"] and not fact.get("reversal")
                    and (ledger := lettered[_ledger(fact)] if fact.get("letter") else ())):
                # I and O say less than a word: between two rows that follow them the balances overrule
                # one, with a question. Elsewhere the row is read as with 进 and 出.
                place = [row for row, _told in ledger].index(fact["row"])
                if 0 < place < len(ledger) - 1 and ledger[place - 1][1] and ledger[place + 1][1]:
                    outcomes[key] = ("direction", direction, basis, True, LETTER_BREAK_NOTE)
                    continue
            if key in flagged:
                outcomes[key] = flagged[key]
                continue
            doubt = None if (turn := opposed.get(key)) is None or not direction else OWED_REASON if turn else OPPOSED_REASON
            code = fact.get("code")
            if code is not None and not fact["column"] and not fact["held"]:
                # F6 with review B2: a code's file-wide meaning reads rows that
                # have only a code; a written sign is read by step 2, and an
                # inferred meaning against it is a conflict (chain, then 2+1).
                meaning = codes.get(code) if turn is None else None
                if fact["status"] != DECIDED:
                    if meaning:
                        # Every row read against the other code says so; the first that counts asks for all of them.
                        outcomes[key] = ("direction", meaning, "explicit_direction" if _pinyin(code) else CODE_BASIS, False,
                                         OTHER_CODE_REASON if code == unshown else None)
                    elif direction:
                        outcomes[key] = "direction", direction, basis, False, doubt
                    elif turn is None and not fact.get("reversal") and named.get(code):
                        outcomes[key] = "direction", named[code], CODE_BASIS
                    else:
                        outcomes[key] = "question", "negative_amount" if fact["sign"] == "-" else "missing_direction"
                    continue
                if meaning and meaning != fact["direction"]:
                    outcomes[key] = ("direction", direction, basis) if direction else ("question", CONFLICT)
                    continue
            if fact["row"] in unsure and fact["row"] in alone:
                outcomes[key] = ("question", "negative_amount" if fact["sign"] == "-" else "missing_direction")
                continue
            kind, plus, ask = fact.get("kind_way"), meant.get(fact["row"]), RAISED_KIND_REASON if fact["row"] in doubted else doubt
            if kind and fact.get("reversal"):
                kind = _turned(kind)  # A reversal moves against the posting its class names.
            # Without signs a class speaks for its own row alone, and never before a balance that may be read. A purchase
            # names no direction by itself; on a card whose bill writes balances it does, and they are held against it.
            typed = (kind if (pre_debt or fact.get("kind_states_way", True) or key in purchases or fact.get("by_card") and balanced) and not both and not direction and fact["row"] not in denied
                     and (fact.get("by_card") or not balanced or plus == kind == "out") else None)
            written = "in" if fact["sign"] == "+" else "out"
            # Beside a row the table could not place, no balance is read; what they show still raises a question.
            seen = direction or (placed.get(fact["row"], (None,))[0] if fact["row"] not in owed else None)
            against = bool(seen) and seen != written
            if fact["row"] in alone and (plus != "in" or typed):
                way = typed if not both else plus if fact["sign"] == "+" and plus else _turned(plus) if plus else fact["row"] in owed and kind
                ask = TURNED_BOOK_REASON if fact["row"] == turned_row else ask
                if both and not plus and direction and (
                        against and not denying or fact.get("by_card") and card_kinds and (card_kinds if fact["sign"] == "+" else _turned(card_kinds)) != direction):
                    ask = ask or RAISED_SIGN_REASON
                if direction:
                    outcomes[key] = ("direction", direction, basis, False, ask)
                elif way and both and seen != way and (signs or fact["row"] in owed):
                    # What a plus means here was read off the balances of other rows: the row's own class goes before
                    # it, and a row that writes none asks (_ask_unproved).
                    outcomes[key] = ("direction", kind or way, KIND_BASIS, False,
                                     ask if kind == way else OWN_KIND_REASON if kind else ask)
                elif way:
                    outcomes[key] = ("direction", way, SIGN_BASIS if plus == "in" and both else KIND_BASIS, False,
                                     (TURNED_KIND_REASON if plus == "out" else KIND_REASON) if kind and kind != way else ask)
                else:
                    outcomes[key] = ("question", "negative_amount" if fact["sign"] == "-" else "missing_direction")
                continue
            if fact["row"] in alone and both:
                if against and not (direction and fact.get("reversal")):
                    outcomes[key] = (("direction", written, SIGN_BASIS, True, SIGN_DOUBT_REASON) if firm or not direction else
                                     ("direction", direction, basis, False, RAISED_SIGN_REASON))
                    continue
                if against:
                    outcomes[key] = ("direction", direction, basis)
                    continue
                if not direction and kind and kind != written:
                    asked[key] = KIND_REASON
            if fact["column"]:
                majority = majorities.get((fact["path"], fact["header"], fact["column"]))
                reading = _read(fact, majorities)
                # The heading over the amount (收入, 支出) states the direction and
                # no balance changes it (user ruling of 2026-12-24): money owed
                # moves the other way, and nothing here says which it is. A
                # balance against it is a breakpoint, and asks where no flag
                # agrees with the column. Only a row its column leaves open (a
                # sign unlike its column's, a mark of a reversal, a flag against
                # it) is read by the balances.
                conflict = bool(fact["flag"] and reading and fact["flag"] != reading)
                column = fact["path"], fact["header"], fact["column"]
                # One question speaks for all rows of a column; beside its flag a row needs none.
                ask, anywhere = mixed.get(column, (None, False))
                if fact["flag"] or direction and not anywhere:
                    ask = None
                elif ask:
                    del mixed[column]
                opposing, agreeing = columns[_ledger(fact)]
                contrary = len(opposing) > len(agreeing)
                if (majority is not None and fact["sign"] == majority and not fact["held"] and not conflict
                        and not (direction and fact.get("reversal"))):
                    outcomes[key] = ("direction", reading, "explicit_direction" if fact["flag"] else "split_amount",
                                     bool(direction and direction != reading), columns_asked.get(fact["row"], ask))
                elif direction and not contrary:
                    outcomes[key] = ("direction", direction, basis, False, RAISED_SIGN_REASON if direction != reading and not (
                        fact["flag"] or fact["held"] or fact.get("reversal")) else ask)
                elif not conflict:
                    # Balances that deny what the columns state move with this row too, or it asks.
                    outcomes[key] = ("direction", reading, "explicit_direction" if fact["flag"] else "split_amount",
                                     bool(direction and direction != reading), OPPOSED_COLUMN_REASON if direction == reading else ask)
                else:
                    outcomes[key] = ("question", "conflicting_direction" if conflict
                                     else "negative_amount" if fact["sign"] == "-" else "missing_direction")
                continue
            status, written = fact["status"], fact["direction"]
            if status == UNDECIDED and fact["positive_candidate"] and convention_of(fact) in positive:
                status, written, written_basis = DECIDED, "in", SIGN_BASIS
            else:
                written_basis = fact["basis"]
            if fact.get("reversal") and fact["flag"]:
                # A reversal without its original moves as the balances say, else by its flag, which a minus turns.
                # Balances the other flags deny, too few to say whose they are, prove nothing against this one, and
                # a balance the other flags do not bear out, or the moments leave open, turns it only with a question.
                stated = _read(fact, majorities)
                if doubt or direction and direction != stated and (
                        borne[_ledger(fact)] <= 0 or timed.get(key) != {direction}):
                    doubt = REVERSAL_REASON
                outcomes[key] = ("direction", direction, basis, False, doubt) if direction and turn is not False else (
                    "direction", stated, "explicit_direction", False, doubt)
            elif status == DECIDED:
                # D4 item 6: a written direction stands but where flagged_books reads its ledger by the balances.
                outcomes[key] = ("direction", written, written_basis, bool(direction and direction != written))
            elif direction and direction in fact["candidates"]:
                outcomes[key] = ("direction", direction, basis, False, ask)
            elif fact.get("unworded"):
                outcomes[key] = tuple(fact["unworded"])
            elif fact.get("marked") and not fact["flag"] and fact["sign"] in {"+", "-"} and table_way in ({"in"}, {"out"}):
                # A mark (是否冲正) without its original leaves the row to its sign, as the table writes it.
                [plus] = table_way
                outcomes[key] = ("direction", plus if fact["sign"] == "+" else _turned(plus), SIGN_BASIS if plus == "in" else KIND_BASIS)
            else:
                outcomes[key] = ("question", (fact["reason"] if fact["reason"] in {CONFLICT, "conflicting_direction"} else CONFLICT)
                                 if status == CONFLICT_STATUS
                                 else "negative_amount" if fact["sign"] == "-" else "missing_direction")
    by_key = {(fact["path"], fact["row"]): fact for fact in as_written}
    # A J or D the balances of the file do not bear out stays open on every row, never on half of them; a number
    # in one column with them means nothing either: only the balances of its own row may read it.
    lettered = {(fact["path"], fact["header"]) for fact in as_written if _pinyin(fact.get("code")) or lone_letter(fact.get("code"))}
    for outcomes in (final, fallback):
        for key, outcome in outcomes.items():
            code = by_key[key].get("code") if key in by_key else None
            letter = _pinyin(code) or lone_letter(code)
            if (letter and not codes.get(code) or outcome[2:3] == (CODE_BASIS,) and not letter
                    and (by_key[key]["path"], by_key[key]["header"]) in lettered) and outcome[0] == "direction" and by_key[key]["status"] != DECIDED:
                outcomes[key] = "question", "negative_amount" if by_key[key]["sign"] == "-" else "missing_direction"
    # A minus beside a lone D or J that nothing proves says no more than the letter does; nor does the letter say what it
    # means beside a minus where the balances prove it only beside plain amounts (a payment taken back).
    beside_sign = _lone_votes(facts, unlocated, proven)
    for key, fact in by_key.items():
        outcomes = fallback if watched(fact) else final
        way = outcomes.get(key, ("direction", fact["direction"], fact["basis"]) if fact["status"] == DECIDED else ("question",))
        if (lone_letter(fact.get("code")) and not fact["flag"] and not fact["column"] and way[0] == "direction" and (
                way[2] in {SIGN_BASIS, KIND_BASIS, CODE_BASIS} and (fact["code"], fact["sign"]) not in beside_sign
                or not codes.get(fact["code"]) and way[2] in {SIGN_BASIS, KIND_BASIS, RUNNING_BASIS, CODE_BASIS})):
            outcomes[key] = "question", "negative_amount" if fact["sign"] == "-" else "missing_direction"
    # Where the balances show nothing of such a letter, or one row alone, it counts so, and its table asks once.
    lettered_alone = defaultdict(list)
    shown_alone = defaultdict(Counter)
    for (code, _sign), found in beside_sign.items():
        shown_alone[code].update(found)
    for key, fact in sorted(by_key.items(), key=lambda item: item[0][1]):
        code, outcomes = fact.get("code"), fallback if watched(fact) else final
        if not lone_letter(code) or codes.get(code) or fact["flag"] or fact["column"] or fact["sign"] != "+" or shown_alone[code].total() > 1:
            continue  # Two balances or more that do not agree on it, or not beside a minus, leave it open.
        if (way := next(iter(shown_alone[code]), None) or lone_default(code)) and outcomes.get(key) == ("question", "missing_direction"):
            outcomes[key] = "direction", way, CODE_BASIS, False, None if lettered_alone[code] else LONE_REASON
            lettered_alone[code].append(key)
    # The flag counts, and what denies it is asked about where nothing else is.
    for outcomes in (final, fallback):
        for key in likely.keys() & outcomes.keys():
            if outcomes[key][:3] == ("direction", returned.get(key), RUNNING_BASIS) and not any(outcomes[key][4:]):
                outcomes[key] = (*outcomes[key][:3], False, f"{TURNED_DOUBT_REASON}。{likely[key]}")
        for key in against_flag.keys() & outcomes.keys():
            if outcomes[key][:3] == ("direction", by_key[key]["flag"], "explicit_direction") and not any(outcomes[key][4:]):
                whole, doubt = against_flag[key]
                outcomes[key] = (*outcomes[key][:3], True, f"{ROWS_DOUBT_REASON if whole else ROW_DOUBT_REASON}。{doubt}")
    # A row that writes no direction and that its neighbours in print do not read: the ledger rebuilt from its
    # balances may still have one place for it, as where rows of one moment are printed the other way round. What
    # an unknown code means is asked of the file. Any other question may have moved either way.
    ways = {key: (None if key in taken or outcome == ("question", "missing_direction") and by_key[key].get("code") is None
                  else outcome[1] if outcome[0] == "direction" else "either")
            for outcomes in (final, fallback) for key, outcome in outcomes.items() if outcome[0] in {"direction", "question"}}
    # Where the balances leave the flags of a whole ledger in doubt, they do not tell its other rows either.
    doubtful = {(fact["path"], fact["row"]) for ledger, _, verdict, _ in books if verdict == "question" for fact in ledger}
    said = {key: way for key, way in table_restorations.unsaid(once, majorities, ways, unlocated, taken).items()
            if key not in doubtful}
    # A copy may have found its place already, as one row of a pair: then neither print is read here.
    settled = {(key[0], first) for key, first in folded.items() if ways.get(key, "") not in {None, "either"}}
    for key, way in table_restorations.spread({key: way for key, way in said.items() if key not in settled}, folded).items():
        (final if key in final else fallback)[key] = ("direction", way, RUNNING_BASIS)
        taken.pop(key, None)
    taken = {key: row for key, row in taken.items() if row is not None}
    if beside:
        denied = _denied_by_words(as_written, beside, {**final, **fallback})
        for outcomes in (final, fallback):
            outcomes.update(dict.fromkeys(denied & outcomes.keys(), ("question", BOOK_CONFLICT)))
    for ledger, *_ in books if taken else ():
        # Balances before and after a row could tell how it moved. Where they do not say, its minus alone does not.
        balances = [fact["time"] for fact in ledger if fact.get("balance") is not None and fact["time"]]
        for fact in ledger if len(balances) > 1 else ():
            key = fact["path"], fact["row"]
            if key in taken and min(balances) <= fact["time"] <= max(balances):
                (final if key in final else fallback)[key] = (
                    "question", CONFLICT if fact["flag"] == "in" else "negative_amount")
                del taken[key]

    # 出 beside a minus leaves its direction open, not its amount or its account: it counts, and asks (2026-12-25).
    # 进 beside a minus contradicts itself, and waits.
    def split(fact):
        return fact["flag"] == "out" and fact["column"] == "expense"
    # What the balances showed of the rows like it in one ledger, each printed row once.
    alike = defaultdict(Counter)
    for outcomes in (final, fallback):
        for key, outcome in outcomes.items():
            fact = by_key[key]
            if (split(fact) and fact["sign"] == "-" and not fact.get("reversal") and key not in folded
                    and outcome[0] == "direction" and outcome[2] in {RUNNING_BASIS, WITNESS_BASIS}):
                alike[_ledger(fact)][outcome[1]] += 1
    for outcomes in (final, fallback):
        for key, outcome in outcomes.items():
            fact = by_key[key]
            if outcome == ("question", "conflicting_direction") and split(fact):
                if fact["sign"] == "+" and not fact.get("reversal"):
                    outcomes[key] = "direction", "out", "explicit_direction", False, PAID_PLUS_REASON
                    continue
                first = by_key[key[0], folded.get(key, key[1])]
                ways, like = single.closes(first) if fact["time"] is not None else set(), alike[_ledger(fact)]
                # A reversal takes back what its flag and its column name.
                if fact.get("reversal") or ways == {"in"} or len(ways) != 1 and like["in"] >= 2 and not like["out"]:
                    received_back.add(key)
            elif not (outcome == ("question", "negative_amount") and fact["flag"] == "out" and not fact["column"]):
                continue
            back = key in received_back
            # A row that already asks how it ended says beside it that its way is open too.
            (minuses.add if fact.get("doubt") not in {None, "unexplained"} and not back else minuses.discard)(key)
            outcomes[key] = ("direction", "in" if back else "out", RUNNING_BASIS if back else "explicit_direction", False,
                             CAME_MINUS_REASON if back else PAID_MINUS_REASON)
    unproved = []
    for (members, evidence), borrowed in zip(shown, borrowing, strict=True):
        unproved += _ask_unproved([fact for fact in members if fact["status"] != "other"],
                      lambda fact: fallback if watched(fact) else final, asked, evidence,
                      disputed={currency for region, currency in contrary_signs if region == _region_of(members[0])},
                      borrowed=borrowed, linked=separate_books and check_region_signs)

    # Of a flag column known by the balances alone, the rows no balance reaches ask once for the table.
    unreached, speakers = defaultdict(list), set()
    for fact in as_written:
        if fact.get("unreached"):
            unreached[fact["path"], fact["header"]].append(fact)
    for (path, _header), rows in unreached.items():
        # Every row that has no other word than the column's follows. One that waits for something else, or asks it, cannot
        # ask this too; where there is no other, each of them waits for its direction first.
        plain = [fact for fact in rows if fact["whole"] and fact["status"] == DECIDED and fact["basis"] == "explicit_direction"
                 and (at := (path, fact["row"])) not in paired and at not in folded and all(
                     at not in outcomes or outcomes[at][:3] == ("direction", fact["direction"], "explicit_direction") and not any(outcomes[at][3:])
                     for outcomes in (final, fallback))]
        if not plain:
            continue
        free = [fact for fact in plain if fact["countable"] and not fact["reason"] and not fact["standing"]]
        # A status nobody can read is asked once for the table, at whatever row asks nothing else.
        speaks = next(iter(free or (fact for fact in plain if fact["state"] and fact["doubt"] == "status")), None)
        if speaks is None:
            for fact in plain:
                (fallback if watched(fact) else final)[path, fact["row"]] = "question", UNREACHED
            continue
        way = (answers or {}).get((path, speaks["row"]))
        speakers.add((path, speaks["row"]))
        for fact in plain:
            outcomes = fallback if watched(fact) else final
            if fact is speaks:
                outcomes[path, fact["row"]] = ("direction", fact["direction"], "explicit_direction", False,
                                               f"{UNREACHED_REASON}；本表有 {len(plain)} 行前后没有余额可核对，已按这一列计入，本行的回答对这些行一并生效")
            elif way and way != speaks["direction"]:
                outcomes[path, fact["row"]] = ("direction", "in" if fact["direction"] == "out" else "out", FOLLOWED_BASIS)
    # A book whose balances alone tell how its rows moved, and fit as well when each stands before its payment, counts as
    # it is read, and asks once; the answer turns every row to the other reading (rulings of 2026-12-29). A code or a word
    # nobody reads tells no more, unless another book of the file shows the order and with it what the code means.
    counted_alone = {key for keys in lettered_alone.values() for key in keys}
    unsaid, shown_codes, both, written, plainly, edges = defaultdict(list), set(), [], defaultdict(set), set(), set()
    if words_beside():
        for fact in as_written:
            if fact["status"] != "other":
                written[fact["path"], fact["header"]].add(letter_code(fact.get("code") or ""))
            if (fact["path"], fact["row"]) not in folded:
                unsaid[_ledger(fact)].append(fact)
    for rows in unsaid.values():
        at = lambda fact: (fact["path"], fact["row"])
        ends = {fact["row"]: outcome for fact in rows for outcomes in (final, fallback) if (outcome := outcomes.get(at(fact)))}
        told = {row: outcome[1] for row, outcome in ends.items() if outcome[0] == "direction" and outcome[2] in {RUNNING_BASIS, CODE_BASIS}
                and (rows[0]["path"], row) not in counted_alone}
        if not told and any(at(fact) in counted_alone for fact in rows):
            continue  # Its table asks what the letter means.
        # One letter nobody reads on every row (I, O, X) names no direction, and neither does its column.
        said = [fact for fact in rows if fact["status"] != "other"]
        named = any(fact.get("flag") in {"in", "out"} for fact in said) or len({fact.get("code") for fact in said}) > 1 or not any(
            fact.get("code") for fact in said) and any(fact.get("flag") or fact.get("column") for fact in rows)
        bases = {ends[fact["row"]][2] if ends.get(fact["row"], ("",))[0] == "direction" else fact["basis"]
                 for fact in rows if fact["row"] in ends or fact["status"] == DECIDED}
        if any(fact.get("flag") in {"in", "out"} for fact in rows) or named and bases - {None, RUNNING_BASIS, CODE_BASIS}:
            continue  # The original says it on some row.
        by_code = any(outcome[0] == "direction" and outcome[2] == CODE_BASIS for outcome in ends.values())
        coded = by_code and len({fact.get("code") for fact in rows if fact["status"] != "other"}) > 1
        signs = {(fact["sign"], told.get(fact["row"])) for fact in rows} if told else set()
        card = _card_region(rows if separate_books else regions[rows[0]["path"], rows[0]["header"]])
        # On a card a minus is as often what was repaid: there it proves nothing of the balance's place.
        if not told or any(fact.get("witness") for fact in rows) or {("-", "out")} <= signs and not signs & {("-", "in")} and not card:
            other = None  # Balances before and after on one row, or a minus on what was paid, tell how it moved.
        elif by_code and written[rows[0]["path"], rows[0]["header"]] == {"0", "1"} and {
                (letter_code(fact.get("code")), told[fact["row"]]) for fact in rows if fact["row"] in told} <= {("1", "in"), ("0", "out")} and (
                not owed_tables.names_debt(rows, _chain_movements(rows, (), chain_breaks(rows)))) and not (
                    (against := _either_way([{**fact, "card": False} for fact in rows], told, True)) and against[1]):
            other = None  # A column of 1 and 0 means received and paid, every balance bears it out and none the opposite, and nothing names a debt.
            plainly.update(map(at, rows))
        else:
            # One code on every row says nothing: what only it tells, no balance does.
            facts_of = [{**fact, "card": card} for fact in rows]
            reached = _reached(facts_of, told) if by_code and not coded else told.keys()
            seen = {row: way for row, way in told.items() if row in reached}
            other = _either_way(facts_of, seen, coded)
            if (other and other[1] and separate_books and rows[0].get("titled") == owed_tables.CARD
                    and debt_key(rows[0]) in cards_read and not by_code):
                # Equal amounts can support a before-balance numerically. The
                # alternative must also account for the two independent actions
                # that identified this book. A lone edge is still a question.
                opposed = Counter(fact["card_word"] for fact in rows if fact.get("card_word") and
                                  (expected := {"spent": "out", "repaid": "in"}[fact["card_word"]]) == seen.get(fact["row"])
                                  and other[0].get(fact["row"]) == _turned(expected))
                if min(opposed["spent"], opposed["repaid"]) >= 2:
                    other = None
            if by_code and not coded and seen.keys() != told.keys() and not (other and other[1]):
                other = {row: way for row, way in told.items() if row in seen and (not other or row in other[0])}, False
        if other:
            both.append((rows, told, other, by_code))
        elif by_code:
            shown_codes.update((fact["code"], told[fact["row"]]) for fact in rows if fact["row"] in told and fact.get("code"))
    for rows, told, (other, differs), by_code in both:
        if by_code and shown_codes:  # Another table of the file shows what the codes mean: the same as here, or it proves nothing.
            here = {(fact["code"], told[fact["row"]]) for fact in rows if fact["row"] in told and fact.get("code")}
            if here & shown_codes and not here & {(code, "in" if way == "out" else "out") for code, way in shown_codes}:
                continue
        free = [fact for fact in rows if fact["row"] in told and at(fact) not in paired and not any(
            any(outcomes[at(fact)][3:]) for outcomes in (final, fallback) if at(fact) in outcomes)
            and fact["countable"] and fact["reason"] in {None, "missing_direction", "invalid_direction"} and not fact["standing"]]
        if not differs:
            for fact in free:
                if fact["row"] not in other:
                    outcomes = fallback if watched(fact) else final
                    outcomes[at(fact)] = "direction", told[fact["row"]], outcomes[at(fact)][2], False, EDGE_REASON
                    speakers.add(at(fact))
                    edges.add(at(fact))
            continue
        if not free:
            continue
        speaks = next((fact for fact in free if fact["row"] in other), free[0])  # Its answer has to tell the others.
        way = (answers or {}).get(at(speaks))
        speakers.add(at(speaks))
        for fact in rows:
            outcomes = fallback if watched(fact) else final
            if way and way != told[speaks["row"]] and fact is not speaks and at(fact) not in paired:
                if fact["row"] in told and fact["row"] not in other:
                    # No balance reaches it in the other reading: it turns with the others and asks.
                    outcomes[at(fact)] = "direction", "in" if told[fact["row"]] == "out" else "out", FOLLOWED_BASIS, False, EDGE_REASON
                    speakers.add(at(fact))
                    edges.add(at(fact))
                elif fact["row"] in other:
                    outcomes[at(fact)] = "direction", other[fact["row"]], FOLLOWED_BASIS
        outcomes = fallback if watched(speaks) else final
        outcomes[at(speaks)] = ("direction", told[speaks["row"]], outcomes[at(speaks)][2], False,
                                f"{EITHER_WAY_REASON}；已按余额印在本行之后计入 {len(told)} 行，本行的回答对这些行一并生效")
    # Where the balance is no money held on this account, nothing it or a sign says is taken: the rows wait, and one of
    # them asks for all.
    speaks_for, asked_for = {}, [(keys, (LONE_REASON,), None) for keys in lettered_alone.values()] + [([(fact["path"], fact["row"]) for fact in rows], (UNREACHED_REASON,), {"explicit_direction"})
                                  for rows in unreached.values()]
    asked_for += [([(fact["path"], fact["row"]) for fact in rows], (EITHER_WAY_REASON,), None) for rows, _, (_, differs), _ in both if differs]
    for ledger, _, verdict, _ in books:
        if reasons := {"question": (BOOK_DOUBT_REASON,), "reversed_beside": (BESIDE_REASON,), "constant": (CONSTANT_REASONS["constant"],), "constant_held": (CONSTANT_REASONS["constant_held"],),
                       "constant_owed": (CONSTANT_REASONS["constant_owed"],)}.get(verdict):
            asked_for.append(([(fact["path"], fact["row"]) for fact in ledger if fact["flag"]], reasons,
                              {RUNNING_BASIS} if verdict in {"constant_held", "constant_owed"} else None))
    for outcomes in (final, fallback):
        for key in own_books & outcomes.keys():
            if outcomes[key][0] == "direction" and outcomes[key][2] in {"split_amount", "explicit_direction"}:
                outcomes[key] = (*outcomes[key][:2], BOOK_BASIS, *(*outcomes[key][3:5], False, None)[:2], owed_tables.OWN_CONVENTION)
    pending_basis = {}
    for reason, rows, moved in waits:
        rows = [fact for fact in rows if (fact["path"], fact["row"]) not in paired]
        # A card whose own classes prove its debt is read so already (_owed_by_kind): what counts stands against its balance.
        if reason == owed_tables.WAITS[owed_tables.CARD] and owed_tables.classed(rows, moved):
            read = {fact["row"]: ((fallback if watched(fact) else final).get((fact["path"], fact["row"])) or ("",))[:2] for fact in rows}
            ways = {way == ("out" if moved[row] > 0 else "in") for row, (state, *way) in read.items() if state == "direction" and moved.get(row) for way in way}
            if ways == {True}:
                continue
        # A payment with no evidenced change cannot answer for a book. A shared
        # question does not make different payments duplicate prints.
        scoped = separate_books and reason in owed_tables.BOOK_QUESTIONS
        linked = owed_tables.changes(rows, moved, balance_marks=scoped, reprints=folded)
        ways, owes = owed_tables.follow(rows, linked, answers or {})
        first = next((fact for fact in sorted(rows, key=lambda fact: fact["row"])
                      if fact.get("countable") and fact["sign"] != "0" and (not scoped or fact["row"] in linked)), None)
        if told := owed_tables.counted(reason, rows):
            asked_for.append(([(fact["path"], fact["row"]) for fact in rows], (told,), None))
            for fact in rows:
                key, outcomes = (fact["path"], fact["row"]), fallback if watched(fact) else final
                now = outcomes.get(key) or ("direction", fact["direction"], fact["basis"])
                asked.pop(key, None)
                if now[0] != "direction":
                    continue
                if fact is first:
                    outcomes[key] = (*now[:3], False, told)
                    speakers.add(key)
                elif (way := ways.get(fact["row"])) not in {None, now[1]}:
                    outcomes[key] = "direction", way, FOLLOWED_BASIS
                elif any(now[3:]):
                    outcomes[key] = now[:3]
            continue
        # A row printed again, under a header of its own too, waits and is told with its first print.
        there = {(fact["path"], fact["row"]) for fact in rows}
        copies = [by_key[key] for key, row in folded.items() if (key[0], row) in there and key not in there | paired.keys()
                  and by_key[key].get("own") == by_key[key[0], row].get("own")]
        # Cite an answer that actually supplied the orientation, never a
        # separately answered opener or the first unanswered row.
        anchor = next((fact["row"] for fact in rows if fact["row"] in linked
                       and (fact["path"], fact["row"]) in answers), None) if scoped and ways else None
        ways.update({fact["row"]: ways[row] for fact in copies if (row := folded[fact["path"], fact["row"]]) in ways})
        for fact in [*rows, *copies]:
            key, outcomes = (fact["path"], fact["row"]), fallback if watched(fact) else final
            way = ways.get(fact["row"]) if key not in (answers or {}) else None
            if way and anchor is not None:
                outcomes[key] = "direction", way, FOLLOWED_BASIS, False, None, FOLLOWED_TABLE.format(anchor)
            else:
                outcomes[key] = ("direction", way, FOLLOWED_BASIS) if way else ("question", reason)
            asked.pop(key, None)
            taken.pop(key, None)
            minuses.discard(key)
            debts.discard(key)
            answered = key in (answers or {}) and (not scoped or fact["row"] in linked)
            (debts if owes and reason != owed_tables.WAITS[owed_tables.BOOK] and (way or answered) else unread).add(key)
            if not way and first is not None and fact is not first:
                if not scoped:
                    speaks_for[key] = first["row"]
                elif fact["row"] in linked and not fact.get("pair_conflict"):
                    pending_basis[key] = first["row"]
    apart = {(fact["path"], fact["header"]) for _, rows, _ in waits for fact in rows} | cards_read | {
        (fact["path"], fact["header"]) for fact in facts if fact.get("card_ledger")}
    reserved = apart
    if separate_books:
        reserved = cards_read | {owed_tables.book_key(fact) for _, rows, _ in waits for fact in rows}
        reserved.update(owed_tables.book_key(fact) for fact in facts if fact.get("card_ledger"))
    unshown = () if pre_debt else owed_tables.unshown(
            as_written, lambda fact: None if (fact["path"], fact["row"]) in plainly else (fallback if watched(fact) else final).get((fact["path"], fact["row"])) or (
                ("direction", fact["direction"], fact["basis"]) if fact["status"] == DECIDED else None),
            {RUNNING_BASIS, SIGN_BASIS, CODE_BASIS, "explicit_signed_amount"}, reserved,
            lambda rows: proven if separate_books else _chain_movements(rows, (), chain_breaks(rows)),
            separate=separate_books, asked=asked, edges=edges)
    for table, books_without, moved in unshown:
        reason = owed_tables.WAITS["held"]
        told = owed_tables.COUNTED[reason] if separate_books else owed_tables.HELD_V31
        if any(_asks((fact["path"], fact["row"]), fallback if watched(fact) else final, asked, (*TABLE_REASONS, EITHER_WAY_REASON, LONE_REASON)) for fact in table):
            continue  # One question stands for the table already.
        # An answer says what the balance of its own account is, so each account without proof asks once.
        for rows in books_without:
            shows = owed_tables.changes(rows, moved)
            ways, _ = owed_tables.follow(
                rows, shows, {key: way for key, way in (answers or {}).items() if key not in edges})  # That answer tells its own row alone.
            read_now = lambda fact: (fallback if watched(fact) else final).get((fact["path"], fact["row"])) or (
                ("direction", fact["direction"], fact["basis"]) if fact["status"] == DECIDED else ("question",))
            turned = any(ways.get(fact["row"], way) != way for fact in rows for now in (read_now(fact),) if now[0] == "direction" for way in now[1:2])
            # The question stands on a row whose answer tells the others, where there is one.
            tells = any(fact.get("countable") and (key := (fact["path"], fact["row"])) not in asked and key not in edges and fact["row"] in shows for fact in rows)
            for fact in sorted(rows, key=lambda fact: fact["row"]):
                key, outcomes, now = (fact["path"], fact["row"]), fallback if watched(fact) else final, read_now(fact)
                if now[0] != "direction" or key in paired or key in folded:
                    continue
                if turned and key not in (answers or {}) and (key in edges or fact["row"] not in shows) and now[2] in {RUNNING_BASIS, CODE_BASIS}:
                    # No balance tells surely how this row moved: read like the others so far, it turns with them, and asks as before.
                    outcomes[key] = "direction", "in" if now[1] == "out" else "out", FOLLOWED_BASIS, *now[3:]
                    continue
                if key in edges:
                    continue
                if key in (answers or {}):
                    outcomes[key] = (*now[:3], False, told)  # Its answer is put in its place below.
                elif ways:
                    if ways.get(fact["row"], now[1]) != now[1]:
                        outcomes[key] = "direction", ways[fact["row"]], FOLLOWED_BASIS
                elif fact.get("countable") and key not in asked and not any(now[4:5]) and (not tells or fact["row"] in shows):
                    outcomes[key] = (*now[:3], False, told)
                    break
            asked_for.append(([(fact["path"], fact["row"]) for fact in rows], (told,), None))
    # What the original leaves open moves as the user says, and so does a minus read as the spelling of a repayment and
    # a flag the balances beside it contradict; what it settles does not. A row printed again follows.
    marked = {key for outcomes in (final, fallback) for key, outcome in outcomes.items() if any(map(_doubted, outcome[4:]))}
    sides = defaultdict(list)
    for fact in facts:
        if fact["status"] != "other" and fact["column"]:
            sides[_ledger(fact)].append((fact["path"], fact["row"]))
    asked_for += [(keys, (BOOK_DOUBT_REASON,), None) for keys in sides.values()]
    asked_for += [([(fact["path"], fact["row"]) for fact in rows if fact["status"] != "other" and not fact["column"]],
                   tuple(reason for reason in TABLE_REASONS if reason != UNPROVED_REASON) if separate_books and check_region_signs
                   else TABLE_REASONS, {SIGN_BASIS, CARD_BASIS}) for group in sign_groups
                  if not separate_books or not _card_region(group)
                  for rows in _by_currency(group, separate_books and check_region_signs)]
    asked_for += card_questions + unproved
    answered_debts = _answered_as_asked(answers, by_key, lambda key: fallback if watched(by_key[key]) else final, asked, folded, marked,
                                        [group for group in asked_for if not any(map(_doubted, group[1]))], {*paired, *folded},
                                        debt_key) if answers else set()
    for key, way in (answers or {}).items():
        for outcomes in (final, fallback):
            denied = bool({key, (key[0], folded.get(key, key[1]))} & marked)
            outcome = outcomes.get(key, ("",))
            # A description of a proved card sign is not an invitation to
            # override it with a saved answer to a former question.
            if (separate_books and outcome[0] == "direction" and outcome[2] == SIGN_BASIS
                    and by_key[key].get("card_ledger") and not any(outcome[4:5])):
                continue
            if outcome[0] == "question" or outcome[5:] and outcome[2] != ANSWER_BASIS or outcome[0] == "direction" and denied:
                against = denied and key not in speakers and by_key[key]["flag"] in ("in", "out") and way != by_key[key]["flag"]
                said = TURNED_ANSWER_CONVENTION if against else told_against(outcome[4], way) if any(
                    str(reason).startswith(owed_tables.COUNTED_REASONS) for reason in outcome[4:5] if reason) else None
                outcomes[key] = "direction", way, ANSWER_BASIS, *((False, None, said) if said else ())
    # 出 beside a minus, alike in every cell of the original, moves one way: that of the one its balances show, else of
    # the first, and one turned so asks. Where the balances show both ways, a payment stands beside its return: each
    # keeps its own, as does a row paired with its reversal and one that waits.
    # Before that, a row printed again moves as its first print, whatever stands about it.
    for key, row in folded.items():
        first, outcomes = (key[0], row), fallback if watched(by_key[key]) else final
        if key in paired or first in paired or key in rescue or first in rescue or by_key[key].get("own") != by_key[first].get("own"):
            continue
        told, own = (final.get(at) or fallback.get(at) or (("direction", by_key[at]["direction"], by_key[at]["basis"])
                                                           if by_key[at]["status"] == DECIDED else ("question",)) for at in (first, key))
        if told[0] == "direction" and (own[0] == "question" or own[0] == "direction" and own[1] != told[1]):
            outcomes[key] = told
            taken.pop(key, None)
            (minuses.add if first in minuses else minuses.discard)(key)
        if status_final.get(first) in {"pending", "void", "failed", "refused"}:
            status_final[key] = status_final[first]  # What does not count once does not count again.
    twins = defaultdict(list)
    for outcomes in (final, fallback):
        for key, outcome in outcomes.items():
            fact = by_key[key]
            if (outcome[0] == "direction" and fact["flag"] == "out" and fact["sign"] == "-" and fact.get("cells")
                    and key not in paired and key not in rescue):
                twins[key[0], fact["cells"]].append((key, outcomes))
    for rows in twins.values():
        if len({outcomes[key][1] for key, outcomes in rows}) < 2:
            continue
        rows.sort(key=lambda row: row[0][1])
        borne = {outcomes[key][1] for key, outcomes in rows if outcomes[key][2] in {WITNESS_BASIS, RUNNING_BASIS}
                 or single.closes(by_key[key]) == {outcomes[key][1]}}
        if len(borne) == 2:
            continue
        way = next(iter(borne)) if borne else rows[0][1][rows[0][0]][1]
        for key, outcomes in rows:
            if outcomes[key][1] != way:
                outcomes[key] = ("direction", way, RUNNING_BASIS if way == "in" else "explicit_direction", False,
                                 CAME_MINUS_REASON if way == "in" else PAID_MINUS_REASON)
                taken.pop(key, None)
                (minuses.add if way == "out" and by_key[key].get("doubt") not in {None, "unexplained"} else minuses.discard)(key)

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

    limits = {}
    if PAIRS and return_interval.active() and any(f.get("reversal") for f in facts):
        limits = _bounded_returns(
            facts, ledgers, paired, final, folded, unlocated, idle,
            owing | constant | doubtful | unread | set(status_final) | set(answers or ()) | set(taken) | apart,
            endpoint_rows, interval_evidence)

    outcomes = {**final, **fallback}
    asked_by = _asked_by(asked_for, outcomes, asked)
    asked_by.update((key, row) for key, row in pending_basis.items()
                    if outcomes.get(key, ("",))[0] == "question" and outcomes.get((key[0], row), ("",))[0] == "question")

    counted_rows = {(fact["path"], number) for fact in facts if fact.get("row_number") and (number := _bare_number(fact["number"]))}

    def posting(fact):
        return _posting(fact, majorities, owing, counted_rows)
    marks = ({**_unmatched_marks(facts, paired, outcomes, lambda fact: not watched(fact), posting, doubts),
              **_roles(facts, paired, posting)} if PAIRS else {})
    # Preserve the measured movement separately from a copied flag for a disputed D6 return.
    for key in paired:
        if key in marks and marks[key]["role"] == "reversal" and marks[key].get("posting"):
            marks[key]["movement"] = ledgers.reversal_movement(by_key[key])
    # Marks for the strict pairing's own rows, if it leaves them unpaired.
    held_marks = _unmatched_marks(facts, paired, outcomes, watched, posting, held_doubts) if PAIRS else {}
    for key, row in taken.items():
        # It counts, and says that nothing but its minus tells so. The word 退款 says it too: that row asks nothing,
        # and moves no other way than the same row without the word.
        if by_key[key]["refund"]:
            continue
        mark = (held_marks if watched_rows[key] else marks).setdefault(key, {"role": None})
        mark.setdefault("suspect", (row, TAKEN_BACK))
    if PAIRS and table_structure_reading.reversal_words():
        for key, _, why in reversal_questions(facts, {**rescue, **paired}, ledgers, check_steps=check_offset_steps, idle=idle):
            mark = (held_marks if watched_rows[key] else marks).setdefault(key, {"role": None})
            if not mark.get("suspect"):
                mark.setdefault("why", why)
    for key, row in _named_beside(facts, paired, ledgers).items() if PAIRS else ():
        (held_marks if watched_rows[key] else marks).setdefault(key, {"why": NAMED_BESIDE.format(f"第 {row} 行")})
    rescue = {key: partner for key, partner in rescue.items() if watched_rows[key] or watched_rows[key[0], partner]}
    for found, pairs in ((rivals, paired), (held_rivals, rescue)):
        for key, row in found.items():
            if (key[0], row) in pairs and key not in paired and key not in rescue:
                (held_marks if watched_rows[key] else marks).setdefault(key, {"why": EQUAL_BESIDE.format(f"第 {row} 行")})
    for key in minuses:
        if (key not in taken and outcomes.get(key, ("",))[0] == "direction"
                and (by_key[key]["reason"] in _PAIRABLE_REASONS or status_final.get(key) == "counted")):
            marks.setdefault(key, {"why": MINUS_REASON})
    if (adjustments and PAIRS and table_structure_reading.reversal_words()
            and READING in {"amount-sign-reading-v33", "amount-sign-reading-v34", "amount-sign-reading-v35"}
            and table_structure_reading.POLICY in {"table-structure-reading-v37", "table-structure-reading-v38", "table-structure-reading-v39"}):
        hours = interval_evidence.hours if interval_evidence is not None else {}
        for key, reason in _adjustment_questions(adjustments, facts, outcomes, status_final, paired, rescue, folded, hours):
            mark = (held_marks if watched_rows[key] else marks).setdefault(key, {"role": None})
            if not mark.get("suspect"):
                mark.setdefault("why", reason)
    # An interval explanation must never take the place reserved for a
    # reversal partner, a warning or a strict-reading mark. In particular a
    # suspect which has no declared role still needs the explicit null role.
    for key, reason in limits.items():
        primary = held_marks if watched_rows[key] else marks
        mark = primary.setdefault(key, {"role": None})
        if mark.get("note") != FAILED_NOTE:
            mark["note"] = "。".join(filter(None, (mark.get("note"), reason)))
        if reason == return_interval.CONFLICT:
            mark["disputed_interval"] = True
    if refused and PAIRS:
        rescue.update(held_never)
        rescue.update(_undone(facts, refused, {**paired, **rescue}, watched, owing))
    rescue = {key: (rescue[key], mark["role"]) for key, mark in _roles([*facts, *refused], rescue).items()}
    # Either row of a pair the strict pairing may form by itself.
    amounts = {fact["amount"] for fact in facts if watched(fact) and fact["sign"] == "-"}
    postings = {(fact["path"], fact["row"]): posting(fact) for fact in [*facts, *refused]
                if fact.get("strict") and fact["amount"] in amounts} if PAIRS else {}
    overrides, fallback = changed(final), changed(fallback)
    # A copy whose direction stays open waits with its first print: the answer given there settles both. Only what is
    # counted as one payment afterwards: one transaction number, not a count of the rows, in one own account's table.
    again = {key: folded[key] for fact in facts if (key := (fact["path"], fact["row"])) in folded
             and fact["number"] and not fact.get("row_number") and not placeholder_number(fact["number"])
             and fact.get("own") == by_key[first := (key[0], folded[key])].get("own")
             and not {key, first} & (paired.keys() | rescue.keys())
             and fact["status"] != DECIDED and outcomes.get(key, ("question",))[0] == "question"}
    again.update((key, row) for key, row in speaks_for.items() if outcomes.get(key, ("",))[0] == "question"
                 and outcomes.get((key[0], row), ("",))[0] == "question")
    # The strict pairing of a registered table asks for them: a print of a row it pairs goes out with the pair.
    prints = _prints({key: first for key, first in folded.items() if by_key[key].get("strict")}) if PAIRS else {}
    if (not overrides and not status_final and not fallback and not marks and not held_marks and not rescue and not prints
            and not asked and not unread and not postings and not again and not asked_by):
        return None
    return {"direction": overrides, "status": status_final, "asked": asked, "owed": debts, "unread": unread, "fallback": fallback,
            "marks": marks, "held_marks": held_marks, "rescue": rescue, "postings": postings, "again": again,
            "prints": prints, "asked_by": asked_by, "answered_debts": answered_debts}
