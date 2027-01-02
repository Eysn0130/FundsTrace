"""Ordinary statement structures read by rule (table-structure-reading-v39).

Maintainer rulings of 2026-12-04: what a statement states plainly is read by
rule, without further interpretation; what a rule cannot decide is left for a
decision and is never shown as a pending layout.

- F2: a cell beyond the header width that is blank on a data row is ignored.
  After the last transaction, a line of one or two text cells (a printed
  time, a page note) is a footer note, whatever its width.
- F3: exactly one own account or card number written above the header is
  every row's own account, citing its source cell. Several or masked numbers
  are never chosen: the own-account mapping cell is left for a decision.
- F5: split income/expense headings are read as a pair only. A two-row
  workbook header reads a movement parent (发生额, 金额) over its 收入/支出 or
  贷方/借方 children.
- F21: further spellings of common headings (importer.READING_SYNONYMS); a
  heading with 账户 and 名 is a name, never an account column. A posting,
  acceptance or processing time alone is the transaction day (ruling P1).
- F48: query conditions are not own accounts. One query card or account,
  with no own column and no payment-institution fields, is the own one;
  otherwise the own-account mapping cell is left for a decision. A payment
  account (支付账号) is the own account and a card beside it its bound card.
- F25: with no own column and nothing stated above the header, one account
  number (12-19 digits) in the sheet name, else in the file name, is the own
  account unless it is a counterparty number of the table; several numbers
  leave the own-account mapping cell for a decision.
- F27: a sheet or file that only records a freeze (冻结回执), a query notice
  (协助查询通知要素, 查询说明) or, in a workbook, a summary sheet (named
  汇总/统计/合计) with no transaction time column is auxiliary material.
- F51: two or three adjacent rows sharing one explicit group key (the same
  number, or a vertically merged number cell) whose cells complement each
  other into one transaction are read as that transaction; the other rows
  are recorded as its parts. Complete rows are never joined.
- F92 (v15, 2026-12-24): a 币种 beside 原币金额 is the currency of 原币金额 and
  not of 变动金额, 交易金额 or an income or expense column. Where the figures
  differ the balance says which one moved; where it does not, 原币金额 and its
  currency are taken and the row is asked (original_currency).
- F94 (v23, 2026-12-27): in a table that quotes every cell, a line with a bare
  quotation mark inside a cell ("abc"de") that still shows as many cells as
  the table has columns is read with the mark in the cell's text. A line that
  does not is this row's matter alone, held with its text (table_quotes).
- F93 (v15, 2026-12-24): common ways to write a transaction time or amount
  (importer.NEAR_SYNONYMS: 业务日期时间, 账面数额, a pair 存入数额 / 取出数额 ...)
  are read where nothing else in the row names that item. A table without a
  heading row by every rule before, with a row that names an account and either
  a time or an amount beside a column that may be the other in words no rule
  knows (办理日期, 钱数), is shown with that column open: the user, the
  questions or a closing balance chain decide it, and no row is counted on the
  look of a column alone.
- F90 (v13, 2026-12-24): a timed row whose text names a kind before its total
  word (转账合计, 7月份货款合计) may be a payer's remark. It is a total only
  where its amount is the sum of the counted rows and its balance has not
  moved; one that cannot be told is counted and asked.
- F89 (v13, 2026-12-24): statements printed one below the other in a table
  without own numbers each take the account their own 账号：… line states;
  what another line leaves untold is nobody's, never the one's before.
- F88 (v13, 2026-12-24): own account and card columns that write no number in
  any transaction row are read as no such column (F3, F25), so one table with
  — in its own column is not left out whole. One written number, several
  holders, or another holder than the one stated leave the rows as they are.
- F87 (v13, 2026-12-24): a total that names the date, period or page it
  closes, how many rows or how much (7月份合计, 第1页小计, 合计(3笔)) is read as
  F82 reads 合计, also in a name column. A cell that says anything else
  (12月货款合计, 张三7月合计) is no total.
- F82 (v10, 2026-12-23): counting a total as a payment counts the whole
  table's money twice. A row whose text says it is a total (收入合计, 本月累计,
  本页合计 ...), naming no counterparty or number, is never counted while its
  balance is blank or unmoved; without a balance to tell, one that closes the
  table or its page and has no clock of its own is held. A row whose balance
  moves by its own amount is a payment, whatever it says.
  A two-row header whose upper cell names a party (对方信息, 本方信息, 付款方信息)
  gives the plain party labels below it (账号, 户名, 开户行) to that party: over
  a merge the merged columns, else the run of such labels from that cell on.
- F91 (v15, 2026-12-24): what a bank's own system exports. 原币金额 beside a
  currency column is the amount where no other heading speaks of money. The
  currency code 001 is CNY, proved by an equal yuan amount of the row; a row
  whose yuan amount differs, or an unproved one in a column that also writes
  CNY another way, is asked about. A transaction status written I or A that
  the source nowhere explains counts as a blank one. A flag column that writes
  I and O alone means in and out; one of them alone, or beside other words, is
  a code the balances decide, and balances against a flag I or O overrule it.
- F86 (v15, 2026-12-24): a last record that lost only its blank tail is read
  with those cells blank. With its time, amount, direction, currency and own
  account in place it counts, and is asked about, also where its balance does
  not go on or its status is lost; one that lost any of these, or whose cells
  may stand under other headings than their own, is held alone. Role headings (客户帐号 ...) are read beside split amounts as beside
  one. 对方交易账号 names the counterparty and 对方记账账号 only where it is
  blank. A time written twice, to the minute and to the second, is the latter;
  where they truly differ the row counts by it and is marked.
- F81 (v9, 2026-12-23): the own number stated above the header is read whole:
  written in groups (spaces, tabs, hyphens, line breaks), beside the holder's
  name, or followed by a currency. A suffix (-1) stays part of the number as
  written. A number that cannot be read whole, a second number beside it, or
  one too short to be an account leaves the own account for a decision; a part
  of a number is never an account.
- F80 (v8, 2026-12-17): a counterparty account or card written as this very
  row's own account or card (by the identity spelling key) names no counterparty (a bank writes the account itself
  for interest, wealth-product income or cash); the counterparty is then not
  given, so the row is never its own payer and payee. The direction stays the
  row's own. The original cell is kept as written.
- F79 (v7, advisor ruling of 2026-12-17): a split income or expense heading
  followed by a suffix that names the same side (借方发生额_取, 贷方发生额_存)
  is that column; a suffix naming the other side is no heading at all and the
  column waits for the user. Only the closed list SPLIT_SUFFIXES reads so.
- F78 (v6, user ruling of 2026-12-16): further exact own-account and
  own-card headings (importer.OWN_IDENTITY_SYNONYMS); a query account beside
  a query card is one owner's two instruments (F48). An own column named
  after the counterparty (对方, 对端, 对手) is never one of them.
- F19: a footer line (合计, 本页合计, 以下空白, 打印时间 ...) is a note when no
  transaction time is written in its time columns. A stated total is compared
  with the rows it closes; a difference is only recorded.

The reading is versioned on the prepared session (``SESSION_KEY``). Parser
profiles are unchanged: a ready session prepared before this reading is asked
for a new preview when the reading changes its rows (``AFFECTED``).
"""
from contextlib import contextmanager
from contextvars import ContextVar
import functools
import json
import re
import unicodedata


# v36 checks reported status, the stated direction key and the physical
# rows that belong to each open ownership and scale question.
# v37 recognizes equivalent printed reversals without reclassifying
# charges for a reversal. Fixed bank layouts record the sign reader.
# v38 preserves bank roles beside remarks and excludes service footers and transaction currencies from titles.
# v39: a balance word beside a kind of posting in one cell (账户存款余额) opens a book without a payment.
# v39 accepts a complete numeric offset or Z on a minute without inventing seconds. 交易时间戳 and its kin go before the posting
# day beside them, a line of dashes or 查询无结果 is no payment, and a list whose quoted cells end in tabs keeps its commas.
# 单位：某某公司 above a table names whose book it is, and no unit of the amounts.
VERSION = 39
POLICY = "table-structure-reading-v39"
SESSION_KEY = "_table_structure_reading"
# The name under which a committed source records this reading (its receipt
# and provenance), with POLICY as its version.
RECEIPT_KEY = "table_structure"
# Set on a parsed plan: whether its tables were read by this reading, so a
# later re-read of the same original's headers reads them alike.
PLAN_FLAG = "_table_structure_read"
# v2 changed totals, row groups and reprinted headers. v3 also resolves
# additional literal roles against their own table region. v4 checks the
# holder of an independently identified account. v5 reads a literal summary
# description. v6 reads further own identity headings (F78). v7 reads a split
# income or expense heading with its matching deposit or withdrawal suffix (F79).
# v8 does not take the row's own account as its counterparty (F80).
# v9 reads the own number stated above the header whole (F81).
# v10 reads totals by the balance and party headings of two rows (F82).
# v11 reads the other party's account under a heading of its own by its values (F85).
# v12 keeps each column to what its heading says (F84): two writings of one
# name, bank or number, a mark for no entry (无, NULL, -) and a side left blank
# no longer withhold a row.
# v13 reads a total that names the date or page it closes (F87) and fills an own
# column left blank in every row from what is stated above it (F88). Each statement of a
# sheet takes its own account (F89), and a total that names a kind is told by balance and sum (F90).
# v14 counts a row whose currency nobody can read, that currency open as written, and names
# a party by the card written whole beside its masked account; 摘要名称 and 文字摘要 are summaries.
# v15 reads a last record whose blank tail was cut, role headings beside split
# amounts, the counterparty's two accounts and a time written twice (F86);
# 原币金额 as the only amount, 2020-01-02-03.04.05.123456, the domestic currency
# code 001 cell by cell, the unexplained status I or A and the flags I and O (F91).
# It gives a currency column beside 原币金额 to 原币金额 (F92) and looks once more for the
# heading row of a table that writes its date or its amounts in other words (F93).
# v16 reads the balance under headings that name it by themselves (importer.PLAIN_SYNONYMS:
# 本次余额, 结存余额), where nothing else in the row names one.
# v17 leaves a file whose rows none of its headings can place a table with its columns, also where a
# direction column is plain to see, so that they can still be chosen.
# v18 reads 原币类型 as the currency of 原币金额 where that is the only sum, and a chosen 原币 column whose table
# states no currency, or leaves it blank, as yuan like any other sum.
# v19 keeps a table without a transaction time open to a choice also where the column of days has a heading without any
# word for a day (DONGZHANGSJ, TRF_TS). It books nothing by itself.
# v20 reads the counterparty's account or card number under 对方账号卡号, as under 对方账卡号, and the one record of a
# table that lost no more than its note (joint_counterparty_and_single_records).
# v21 reads the literal \N a database export writes for an empty field as a blank cell (exported_nulls).
# It also keeps no record of the heading row of a table that is not read because it names no money
# (known_heading_is_no_record).
# v22 reads a number column that only counts the rows of its table (1, 2, 3 …) as a row number, whatever it is headed,
# and a number's cell without a digit as blank.
# It also keeps a table without a known amount open to a choice also where the unknown heading of its amounts writes its
# unit (款项多少(元), 款项多少(万元)). It books nothing by itself; the chosen column is read in that unit.
# v23 reads a table whose cells hold bare quotation marks (bare_quotes, table_quotes); before, the file was refused.
# Earlier versions a replay reads under their own number.
_REPLAYED = tuple(range(2, VERSION))
# A version's place is its number: a gap made originals recorded under v12 be read as if by none, and what they
# print again counted twice.
POLICIES = ("table-structure-reading-v1", "table-structure-reading-v2", "table-structure-reading-v3",
            "table-structure-reading-v4", "table-structure-reading-v5", "table-structure-reading-v6",
            "table-structure-reading-v7", "table-structure-reading-v8", "table-structure-reading-v9",
            "table-structure-reading-v10", "table-structure-reading-v11", "table-structure-reading-v12",
            "table-structure-reading-v13", "table-structure-reading-v14", "table-structure-reading-v15", "table-structure-reading-v16",
            "table-structure-reading-v17", "table-structure-reading-v18", "table-structure-reading-v19",
            "table-structure-reading-v20", "table-structure-reading-v21",
            "table-structure-reading-v22", "table-structure-reading-v23", "table-structure-reading-v24", "table-structure-reading-v25", "table-structure-reading-v26", "table-structure-reading-v27",
            "table-structure-reading-v28", "table-structure-reading-v29", "table-structure-reading-v30", "table-structure-reading-v31", "table-structure-reading-v32", "table-structure-reading-v33",
            "table-structure-reading-v34", "table-structure-reading-v35", "table-structure-reading-v36", "table-structure-reading-v37", "table-structure-reading-v38", POLICY)


# Set on a plan whose original this reading decoded under a profile it then
# left for one that keeps its own reading (F74): the profile decoded under.
DECODED_AS = "_table_structure_decoded_as"
DECODING_KEY = "table_decoding"


def readings_of(plan):
    """The session-level readings a parsed plan was read by, as a source records them (name -> version).

    A plan whose rows were read by this reading records it; one only decoded
    by it records the profile it was decoded under (table_decoding).
    """
    if plan.get(PLAN_FLAG):
        version = plan[PLAN_FLAG]
        return {RECEIPT_KEY: POLICIES[version - 1] if version in _REPLAYED else POLICY}
    return {DECODING_KEY: plan[DECODED_AS]} if plan.get(DECODED_AS) else {}


def decoded_by(readings):
    """(decode with this reading, the profile to decode under or None) of a source's recorded readings."""
    readings = readings or {}
    return structured(readings) or DECODING_KEY in readings, readings.get(DECODING_KEY)


def structured(readings):
    """Whether a source's recorded readings include this reading, in any of its versions."""
    return (readings or {}).get(RECEIPT_KEY) in POLICIES


def session_reading(version):
    """Keep each replay's own role vocabulary as well as its structural rules."""
    if type(version) is not int:
        return False
    return version if version in _REPLAYED else version == VERSION


def _since(version):
    """Whether the rows are read by the current version or a replay of ``version`` or a later one."""
    return _ACTIVE.get() is True or _ACTIVE.get() >= version


def role_headers():
    return _since(3)


def holder_names():
    return _since(4)


def summary_descriptions():
    return _since(5)


def split_suffixes():
    return _since(7)


def own_counterparty():
    return _since(8)


def whole_own_number():
    return _since(9)


def stated_totals_and_parties():
    """F82 and F83."""
    return _since(10)


def party_accounts():
    """F85: the other party's account told by the heading and the values together."""
    return _since(11)


def cut_tails_and_twin_headings():
    """F86."""
    return _since(15)


def open_currencies():
    """Whether a row counts whose currency nobody can read: from v14 on, closed bank layouts included."""
    return fixed_headings() and (not _ACTIVE.get() or _since(14))


def exported_codes():
    """F91."""
    return _since(15)


def day_before_clock():
    """Whether 2026年3月2日10:00:00 is the 2nd, and 2026-3-112:05, the 1st or the 11th, no time (F91). A replay of an
    earlier version reads the 21st and the 11th, as it did."""
    return _since(15) if _ACTIVE.get() else _DAYS.get()


def original_currency():
    """F92."""
    return _since(15)


def near_headings():
    """F93."""
    return _since(15)


def plain_headings():
    """Balances named by the heading itself (importer.PLAIN_SYNONYMS)."""
    return _since(16)


def counted_rows():
    """Whether a number column that only counts the rows of its table is a row number, whatever it is headed."""
    return _since(22)


def both_sides():
    """Whether 存入金额 pairs with 转出金额 as well as with 支取金额, and a zero beside unread money is no zero amount."""
    return _since(24)


def clocks_and_parties():
    """Whether a clock is read in the spellings statements write it, or named where it is no time of the payment, and
    the cells tell a party's number from its name where the heading leaves that open."""
    return _since(25)


def ask_balance_lookalikes():
    """v26 keeps a payment in the count when only the figures resemble a balance line."""
    return _since(26)


# A saved v25 or v26 still has its original vocabulary and time rules.
# Extra roles, new currency evidence and wider remark readings first join at v28.
EXPANDED_HEADINGS = 28


def expanded_headings():
    """Whether the registered source can use the extended role and row grammar."""
    return _since(EXPANDED_HEADINGS)


def explicit_field_evidence():
    """Apply scoped amounts and explicit denials only to their registered reading."""
    return _since(29)


def printed_clocks():
    """v30 retains printed hours without assigning a point inside the hour."""
    return _since(30)


def named_directions():
    """v31 adds two exact direction labels and the literal bank-card title."""
    return _since(31)


def scoped_headings():
    """v32 separates the balance side and bare annotations from payment facts."""
    return _since(32)


def event_words():
    """v33 keeps ordinary words of a complete event declaration out of scale detection."""
    return _since(33)


def transaction_clock_authority():
    """v34 keeps a neighbouring business time out of the posting's precision."""
    return _since(34)


def scoped_posting_evidence():
    """v35 ties each net to its own book and outcome codes to their printed columns."""
    return _since(35)


def scoped_questions():
    """v36 binds ownership and amount-scale questions to their exact contributing rows."""
    return _since(36)


def explicit_balance_units():
    """An unambiguous yuan balance keeps its own unit beside a table multiplier."""
    return VERSION >= 38 and _since(38)


def minute_offsets():
    """Use the current grammar for source readback and the recorded grammar during replay."""
    return VERSION >= 39 and (not _PARSING.get() or _since(39))


def names_whose_book():
    """单位：某某公司 above a table names whose book it is, and no unit of the amounts."""
    return _since(39)


def open_fixed_currencies():
    """A currency nobody knows keeps no payment of a fixed bank layout out either."""
    return _since(39)


def balance_beside_posting():
    """A balance word beside a kind of posting in one cell (账户存款余额, 承前存款) tells a balance line from a payment."""
    return _since(39)


def payment_time_first():
    return _since(39)


def clocks_left_out():
    """A dash under a column of clocks (业务时刻) is a clock not written, and the column stays one of clocks."""
    return _since(39)


def strict_clock_boundaries():
    """Reject ambiguous date splits and partial zones in the v38 reader."""
    return VERSION >= 38 and _since(38)


def trial_region_proof():
    """All regions must retain the ordinary financial evidence in a bank template."""
    return VERSION >= 38 and _since(38)


def posting_serials():
    """Preserve a posting clock that could be a workbook serial from v38."""
    return VERSION >= 38 and _since(38)


def segment_titles():
    """v38 checks service footers and currency cells before using a title."""
    return VERSION >= 38 and _since(38)


def bank_remark_extensions():
    """A free-text extension alone cannot change the bank's layout."""
    # A dedicated bank profile pauses the ordinary grammar. It still
    # carries the frozen heading version used when the profile was selected.
    fixed = _FIXED.get()
    return VERSION >= 38 and (_since(38) or fixed is True or type(fixed) is int and fixed >= 38)


def reported_outcomes():
    """v37 keeps the question a named success flag actually asks."""
    return VERSION >= 37 and _since(37)


def explicit_letter_legends():
    """v36 reads only the direction keys printed on this physical column."""
    from . import direction_legend
    return direction_legend.enabled(active())


def units_beside():
    """New caption grammar and its scope require both readings at registration."""
    from . import statement_evidence
    return expanded_headings() and statement_evidence.active()


def words_beside():
    """Whether a column of direction words that no heading names is heard where the balances alone tell the direction."""
    return expanded_headings()


def bare_quotes():
    """F94. A replay of an earlier version refuses the file, as it did; a closed layout keeps its version in _FIXED."""
    version = _ACTIVE.get() or _FIXED.get()
    return version is True or not version or version >= 23


def units_under_any_heading():
    """Whether an unknown heading that writes a known unit may still be asked about as the amount."""
    return _since(22)


def mappable_when_unread():
    """Whether a table with a direction column but no known own account stays a table whose columns can be chosen."""
    return _since(17)


def original_is_yuan_unless_stated():
    """The user's rule: a currency the table states is followed, none stated or a blank one is yuan. 原币 states none."""
    return _since(18)


def days_under_any_heading():
    """Whether a column that writes a day in every posting may be the missing time whatever word heads it."""
    return not _ACTIVE.get() or _since(19)


def fixed_headings():
    """F84 and F85 (user ruling of 2026-12-24), read from v12 on, closed bank layouts included."""
    return bool(_FIXED.get())


def joint_counterparty_and_single_records():
    """对方账号卡号, and a table of one record that lost its note."""
    return _since(20)


def known_heading_is_no_record():
    """Whether the heading of a table that names no money, which is shown, is left out of the records that wait."""
    return _since(21)


def exported_nulls():
    """Whether a cell of the literal \\N is blank (counterparty.export_null); a replay of an earlier version keeps it."""
    return _FIXED.get() is True or _FIXED.get() >= 21


def dashed_stamps():
    """Whether 2020-01-02-03.04.05.123456 is read (F91); a replay of an earlier version leaves it out."""
    return not _ACTIVE.get() or _since(15)


def fixes_headings(version):
    """Whether a parse asked for ``version`` (True for the current one) reads F84 and F85."""
    return version is True or version in range(12, VERSION)


def reads_exported_codes(version):
    """Whether a session read by ``version`` (True for the current one) reads F91."""
    return version is True or version in range(15, VERSION)


def dated_totals():
    """F87."""
    return _since(13)


def blank_own_column():
    """F88."""
    return _since(13)


def own_account_segments():
    """F89."""
    return _since(13)


def own_identity_headings():
    return _since(6)


def summary_names():
    return _since(14)


SUMMARY_DESCRIPTION = "摘要描述"
# Summary columns of a bank's coded export, read from v14 on beside its 交易摘要: a 冲正 may stand in any one of them.
SUMMARY_NAMES = frozenset(("摘要名称", "文字摘要"))
# The version from which each heading is read: a file imported before it left the cell unread.
_DESCRIBED_SINCE = {SUMMARY_DESCRIPTION: 5, **dict.fromkeys(SUMMARY_NAMES, 14)}


# A heading that plainly names a remark, by whose or what it is (客户附言, 业务摘要, 资金来源和用途, 备注1). Not one of a
# party, an account or a code (对方备注, 交易账户备注, 摘要代码): those say something of their own. What a bank calls the
# transaction (交易名称, 交易代码描述) is one too.
_REMARK = re.compile(
    "(?:本笔|本次|交易|业务|转账|汇款|支付|付款|资金来源|资金|客户|用户|银行|行内|柜员|柜面|网银|零售|对公|存取款|存款|取款|技术|系统|"
    "扩充|扩展|附加|补充|其他|其它|详细|原始|中文|长)*"
    "(?:(?:摘要|附言|附注|附记|备注|用途|留言|事由)+(?:(?:附加|详细|长)?(?:信息|内容|说明|描述|文字|栏))?|(?<=交易)(?:描述|内容|说明)|(?<=附加)(?:信息|说明|内容)|(?<=补充)(?:信息|说明))[0-9一二三]{0,2}|"
    "(?:交易|业务|记账)(?:类型|类别|种类|代码|码)?(?:名称|描述|说明)|附加描述|"
    "(?:transaction|trans|trade|txn|payment|customer|bank)?(?:remarks?|memo|narrative|description|particulars)[0-9]?")


def remark_columns():
    """Whether every column whose heading plainly names a remark is read, so that no 冲正 stands there unseen."""
    return expanded_headings()


def remark_heading(name):
    """Whether a heading (_norm) plainly names a remark of the payment."""
    return _plain_remark(name) or _ledger_remark(name) and _since(39)


@functools.lru_cache(4096)
def _plain_remark(name):
    return bool(_REMARK.fullmatch(re.sub("[/、,，()（）和与及_ -]", "", name)))


@functools.lru_cache(4096)
def _ledger_remark(name):
    """The remark of the entry in the bank's own ledger (记账摘要, 入账附言, Narration), read since v39."""
    found = re.fullmatch("(?:[记入]?[账帐]务?|会计)(.+)|(?:transaction|trans|trade|txn|payment|customer|bank)?narration[0-9]?", name)
    return bool(found) and (found[1] is None or re.match("摘要|附言|附注|备注|用途", found[1]) is not None and bool(_REMARK.fullmatch(found[1])))


def _described_since(name):
    return _DESCRIBED_SINCE.get(name) or (
        (39 if _ledger_remark(name) else EXPANDED_HEADINGS) if remark_heading(name) and not _read_before(name) else None)


def newly_read_remark(name):
    """Whether the expanded grammar is the first to read this heading, and it is a remark, not the bank's label of a kind (交易名称, 业务类型说明)."""
    return _described_since(name) in (EXPANDED_HEADINGS, 39) and not re.search("名称|代?码|类型|类别|种类|^交易(?:描述|内容|说明)", name)


def _read_before(name):
    from .table_import import _ALIASES, _READING_FIELDS
    return name in _ALIASES["summary"] or name in _READING_FIELDS


def description_column(entry):
    """A mapped description, including the column suffix on duplicate labels."""
    return (entry.get("field") == "summary"
            and _described_since(_description(entry)) is not None)


def _description(entry):
    return plain(entry["column"]).removesuffix(f"[列{entry['column_index']}]")


def description_regions(plan):
    """{region: the version from which all its description columns are read}."""
    found = {}
    for entry in plan.get("mapping_evidence", ()):
        if description_column(entry):
            region = entry["member_path"], entry["header_row"]
            found[region] = max(found.get(region, 0), _described_since(_description(entry)))
    return found


def left_unread(policy, since):
    """Whether a source recorded under ``policy`` (None: before this reading) was read before version ``since``."""
    return policy is None or policy in POLICIES[:since - 1]


REPREVIEW = "table_structure_repreview"
REPREVIEW_MESSAGE = "表头、表尾和本方账号的读法已更新，旧预览中的行现在读法不同。请按同一原件重新预览后确认。"
AFFECTED = "_table_structure_affected"
DETAIL_FIELD = "table_structure_basis"
SYNONYM_BASIS = "reading_header_alias"
PARTY_BASIS = "party_word_and_values"
CLOCK_BASIS = "clock_column_beside_its_day"
EITHER_WAY_BASIS = "either_way_heading_over_flags"
QUERY_OWNER_BASIS = "query_condition_owner"
NAMED_ACCOUNT_BASIS = "own_account_in_name"
FOOTER_REASON = "footer_note"
FOOTER_TEXT = "表尾说明（打印时间、以下空白等）不计入资金统计"
TOTAL_REASON = "total_line"
# A counted row with a time that reads like a total its rows do not make (F75).
TOTAL_QUESTION_FIELD = "total_line_question"
TOTAL_QUESTION_CODE = "total_mismatch_counted"
TOTAL_QUESTION_COUNT = "_total_line_questions"
# [(member, line, first and last column)]: where another table may stand unread beside a row, counted or not.
BESIDE = "_tables_beside"
# A counted row whose two time columns of one name differ beyond the seconds (F86).
TIME_QUESTION_FIELD = "time_columns_question"
# The last record of a file ends early: held where nothing shows which cells it
# lost, counted with its doubts ("balance", "status") where only these are open (F86).
TAIL_QUESTION_FIELD = "cut_tail_question"
# A total its page's counted and listed rows both miss, beside rows read but
# not counted: held, never counted (F75).
TOTAL_PENDING_REASON = "total_line_pending"
TOTAL_UNMOVED_TEXT = "本行余额空缺或没有按本行金额变动，又与各行之和对不上"
TOTAL_UNORDERED_TEXT = "本行余额像按本行金额变动，但表内看不出流水是先旧后新，不能证明动过账"
TOTAL_ONE_SIDE_TEXT = "本行余额只与上下相邻流水中的一行接得上，不能证明动过账，也不能证明没有动账"
TOTAL_ONE_ROW_TEXT = "只与一行流水同额，看不出是合计还是另一笔"
TOTAL_PENDING_TEXT = "像合计行待核：{heading}写明「{word}」，金额（{amounts}）{why}{rows}，本行不计入"
SUMMARY_ROW_REASON = "summary_row"
SUMMARY_ROW_DEFAULT = "汇总行，未计入：与同一工作簿明细表当天同方向同币种各行之和相等"
SUMMARY_ROW_TEXT = "汇总行，未计入：金额等于同一工作簿明细表当天同方向同币种各行之和（{items}）"
TOTAL_TEXT = "合计行，未计入资金统计；金额与本页或整表各行之和的核对见依据"

_ACTIVE = ContextVar("table_structure_reading", default=False)
_SOURCE_NAME = ContextVar("table_structure_source_name", default="")
# F84 and F85 hold for a closed bank layout too, which keeps its own reading
# of headers, totals and notes: a source of one records them with the
# amount-sign reading (table_amount_sign), which reads the same layouts. False, or the version read: True, 12-20.
_FIXED = ContextVar("table_fixed_headings", default=False)
# Whether a parse outside this reading (a closed bank layout, a layout the user confirmed) reads a day apart from the clock
# right behind it, as F91 does: such a source records it with the amount-sign reading (table_amount_sign, 29).
_DAYS = ContextVar("table_day_before_clock", default=False)
# Whether a parse runs at all: _ACTIVE is off both inside one that keeps its own reading and where none runs.
_PARSING = ContextVar("table_structure_parsing", default=False)
_REVERSAL_WORDS = ContextVar("table_reversal_words", default=False)


def current_reversal_words(structure, sign):
    """The expanded vocabulary started with structure v37 and amount sign v33."""
    from . import table_amount_sign
    signs = table_amount_sign.VERSION if sign is True else sign
    reading = VERSION if structure is True else structure
    return (type(reading) is int and 37 <= reading <= VERSION
            and type(signs) is int and 33 <= signs <= table_amount_sign.VERSION)


def reversal_words():
    """The frozen word reading survives a closed bank layout's structural pause."""
    return _REVERSAL_WORDS.get()


@contextmanager
def reading(enabled, source_name="", fixed=None, days=False, *, reversal_spelling=None):
    """Apply this reading to the parse run inside the block; ``source_name`` is the upload's file name.

    ``fixed`` states F84 and F85 apart from the rest, for a profile that keeps its own reading; ``days`` does so for
    a day and the clock right behind it (``day_before_clock``)."""
    reading = VERSION if enabled is True else enabled
    spelling = (type(reading) is int and 37 <= reading <= VERSION) if reversal_spelling is None else reversal_spelling is True
    tokens = ((_ACTIVE, _ACTIVE.set(enabled)), (_SOURCE_NAME, _SOURCE_NAME.set(source_name or "")),
              (_REVERSAL_WORDS, _REVERSAL_WORDS.set(spelling)),
              (_FIXED, _FIXED.set(fixes_headings(enabled) and enabled if fixed is None else fixed)),
              (_DAYS, _DAYS.set(bool(days))), (_PARSING, _PARSING.set(True)))
    try:
        yield
    finally:
        for variable, token in tokens:
            variable.reset(token)


def source_name():
    return _SOURCE_NAME.get()


_PACKAGE_NAME = ContextVar("table_structure_package_name", default="")


@contextmanager
def packed_in(name):
    """The name of the package whose members are read inside the block."""
    token = _PACKAGE_NAME.set(name or "")
    try:
        yield
    finally:
        _PACKAGE_NAME.reset(token)


def package_name():
    return _PACKAGE_NAME.get()


def active():
    """False when off, True for current, or 2-13 on replay (including archive members)."""
    return _ACTIVE.get()


def parsing():
    """Whether a parse, or a replay of one, decides how a cell is read."""
    return _PARSING.get() or bool(_ACTIVE.get())


def pause(fixed=False):
    """Stop the reading for the rest of the enclosing ``reading`` block; ``fixed`` keeps F84 and F85, and a day stays read as the block states."""
    _ACTIVE.set(False)
    _FIXED.set(fixed and _FIXED.get())


def _keyed(value):
    """Notes with every mapping key a string, so one row's notes never fail the whole table."""
    if isinstance(value, dict):
        return {str(key): _keyed(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_keyed(item) for item in value]
    return value


def detail(notes):
    """The record detail naming what this reading did to the row."""
    version = active()
    policy = POLICIES[version - 1] if version in _REPLAYED else POLICY
    return json.dumps(_keyed({"policy": policy, **notes}), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


_GAPS = re.compile(r"\s+")


def plain(text):
    return _GAPS.sub("", unicodedata.normalize("NFKC", text or ""))


# F3 own account above the header ----------------------------------------

PENDING_FIELD = "pending_mapping"
OWN_ACCOUNT_BASIS = "own_account_above_header"
SHOP_STATEMENT = "各行同一商户、不同卡号，可能是商户的收款流水，卡号是顾客的；无法证明这是谁的流水，请指定本方账号"
LISTED_NUMBERS = "本表没有对方列，这些账号可能是本方的，也可能是对方的（如代发工资、收费名单）；请确认：是本方账号，还是对方账号"
LISTED_ONE_BOOK = "本表没有对方列，余额跨不同账号连续变动，像是同一本账，这些账号很可能是对方的；请确认：是本方账号，还是对方账号"
ONE_BOOK_ACROSS = "余额跨这一列的不同号码连续变动，像是同一本账，这些号码不像本方账号；请确认：是本方账号，还是对方账号"
PENDING_OWN_ACCOUNT = "表头上方写有多个或遮蔽的本方账号、卡号，本方账号待选定"
# v6: an exact own-account or own-card heading of importer.OWN_IDENTITY_SYNONYMS.
OWN_IDENTITY_BASIS = "own_identity_heading"
# v7 (F79): a split income or expense heading with its own side's suffix.
SPLIT_SUFFIX_BASIS = "split_heading_suffix"
# v6 (S8): a blank own cell carried between two rows of one own key by the balance chain.
BALANCE_FILL_BASIS = "own_account_balance_fill"
_ACCOUNT_LABELS = ("本方账号", "本方帐号", "本方卡号", "客户账号", "客户帐号", "银行账号", "银行卡号", "交易账号",
                   "交易卡号", "账户号码", "帐户号码", "账号/卡号", "卡号/账号", "账户号", "帐户号", "账号", "帐号",
                   "卡号", "账户", "帐户")
_NAME_LABELS = ("账户名称", "帐户名称", "客户名称", "客户姓名", "账户名", "帐户名", "户名", "姓名")
# Query conditions (F48): never an own account by their label alone.
_QUERY_LABELS = ("查询卡号", "查询账号", "查询帐号")
# v28: read only above a table that states no number by the labels above.
_LATER_ACCOUNT_LABELS = ("资金账号", "资金帐号", "资金账户", "资金帐户", "户口号码", "户口号", "戶口號碼", "戶口號", "賬戶號碼", "帳戶號碼", "賬戶號", "帳戶號", "賬號", "帳號")
_LATER_NAME_LABELS = ("戶名", "賬戶名稱", "帳戶名稱", "客戶名稱", "客戶姓名", "户口名称", "戶口名稱")
_LABELS = (("account", _ACCOUNT_LABELS), ("name", _NAME_LABELS), ("query", _QUERY_LABELS),
           ("later account", _LATER_ACCOUNT_LABELS), ("later name", _LATER_NAME_LABELS))
_LABELLED = {kind: re.compile("(" + "|".join(sorted(labels, key=len, reverse=True)) + r")\s*:\s*([^\s,;|:]+)")
             for kind, labels in _LABELS}
_BARE = {kind: frozenset(labels) for kind, labels in _LABELS}
_ACCOUNT_VALUE = re.compile(r"[0-9A-Za-z*][0-9A-Za-z*\-]{3,63}")


def _account_value(value):
    return bool(_ACCOUNT_VALUE.fullmatch(value)) and sum(char.isdigit() for char in value) >= 4


def _name_value(value):
    return 0 < len(value) <= 40 and not any(char.isdigit() for char in value)


# F81: the own number written after its label. What the label states is read as
# far as the next label, and at most this many characters (a cell may hold a page).
_STATED_LENGTH = 200
_DASHES = re.compile("[\u2010-\u2015\u2212\ufe58\ufe63]")
_INVISIBLE = re.compile("[\u200b-\u200f\u2060\ufeff]")
_LABEL_START = {kind: re.compile("(" + "|".join(sorted(labels, key=len, reverse=True)) + r")\s{0,20}:")
                for kind, labels in _LABELS}
# A label has no digit, bracket or separator, so it never takes the number's last group.
_NEXT_LABEL = re.compile(r"[^\s,;；，、。|:/()\[\]{}<>【】*\-_0-9]{1,20}\s{0,20}:")
_MONEY_SIGNS = {"US$": "USD", "HK$": "HKD", "NT$": "TWD", "MOP$": "MOP", "C$": "CAD", "A$": "AUD", "S$": "SGD"}
_MONEY_SIGN = re.compile("|".join(re.escape(sign) for sign in _MONEY_SIGNS), re.IGNORECASE)
_CODES = ("CNY|RMB|CNH|USD|HKD|EUR|JPY|GBP|AUD|CAD|SGD|NZD|CHF|KRW|THB|MYR|MOP|TWD|RUB|INR|BRL|ZAR|AED|SAR|SEK|"
          "NOK|DKK|PLN|CZK|HUF|TRY|IDR|PHP|VND|MXN|ILS")
_CODE_BEFORE = re.compile(rf"(?:{_CODES})[-_]?(?=[0-9*])", re.IGNORECASE)
_CODE_AFTER = re.compile(rf"(?<=[0-9*])[-_]?(?:{_CODES})$", re.IGNORECASE)
_CODE_NEXT = re.compile(rf"(?:{_CODES})(?![0-9A-Za-z])", re.IGNORECASE)
# A day, month, time or range written as such, and a number of pages, entries or yuan, are no part of a number.
_DAY = r"(?:19|20)[0-9]{2}(?:-[0-9]{1,2}-|/[0-9]{1,2}/|\.[0-9]{1,2}\.)[0-9]{1,2}"
_CLOCK = r"[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?"
_TO = r"\s{0,5}[-~至到]{1,2}\s{0,5}"
_MONTH_DAY = r"[0-9]{1,2}\s?月(?:份|\s?[0-9]{1,2}\s?日)?"
_YEAR = rf"(?:19|20)?[0-9]{{2}}\s?年(?:度|\s?{_MONTH_DAY}|\s?[0-9]{{1,2}}{_TO}{_MONTH_DAY})?"
_YEAR_MONTH = r"(?:19|20)[0-9]{2}[-./](?:0?[1-9]|1[0-2])"
_COUNT = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,6}(?:\s?[/-]\s?[0-9]{1,6})?)"
_WRITTEN_TIME = re.compile(
    rf"(?<![0-9*\-]){_DAY}(?:\s{{0,5}}{_CLOCK})?(?:{_TO}{_DAY}(?:\s{{0,5}}{_CLOCK})?)?(?!\s{{0,5}}-|[0-9*])"
    rf"|(?<![0-9*\-]){_YEAR}(?:{_TO}(?:{_YEAR}|{_MONTH_DAY}|[0-9]{{1,2}}\s?日))?"
    rf"|(?<![0-9*\-]){_YEAR_MONTH}{_TO}{_YEAR_MONTH}(?![0-9*\-])"
    rf"|(?<![0-9*:]){_CLOCK}(?![0-9*:])"
    rf"|[第共]\s?{_COUNT}\s?[页笔条张]|(?:页码|页数|笔数)[\s:]{{0,3}}{_COUNT}(?![0-9,/])"
    r"|(?<![0-9*\-/])[0-9]{1,4}\s?/\s?[0-9]{1,4}\s?页"
    r"|(?<![0-9*\-])(?:[0-9]{1,2}(?:\s?[笔页条]|月)(?![码形])|[0-9]{1,2}(?:,[0-9]{3})+\s?[笔页条]|[1-3]类)"
    # 1113 333,128 笔: its first three digits may be the last group before it.
    r"|(?<![0-9*\-])(?<![0-9*]\s)(?<![0-9*]\s\s)[0-9]{3}(?:,[0-9]{3})+\s?[笔页条]"
    # Behind a number in one piece, or a card's shorter last group, more digits are no group of it.
    r"|(?:(?<=[0-9]{12}\s)|(?<=[0-9]{4} [0-9]{4} [0-9]{4} [0-9]{4} [0-9]{3}\s))[0-9]{3,6}\s?[笔页条](?![码形])"
    r"|(?<=\s)-\s?[1-9][0-9]{0,3}\s?-(?=\s*(?:\n|$))"
    r"|(?<![0-9*.,\-])-?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,9})\.[0-9]{2}(?![0-9.*])元?"
    # Of three digits or more it may be the last group before it.
    r"|(?<![0-9*\-])(?<![0-9*]\s)(?:[0-9]{3,6}[笔页](?!码)|[0-9]{1,9}元)")
# A page of its pages (1/3, Page 1 of 3), standing apart; 001/002 or 3/1 may be the rest of numbers.
_PAGE_OF = re.compile(r"(?<![^\s；;,、|])(?i:page\s?|p\.?\s?)?([1-9][0-9]?)(?:\s?/\s?|\s(?i:of)\s)([1-9][0-9]{0,3})(?![^\s；;,、|])")
_PAGE = re.compile(r"(?<![^\s；;,、|])(?i:page)\s?[1-9][0-9]?(?!\s*[-/0-9*]|[^\s；;,、|])")
_SPAN_DAY, _SPAN_MONTH = r"(?:19|20)[0-9]{6}", r"(?:19|20)[0-9]{2}(?:0[1-9]|1[0-2])"
_SPAN = rf"({_SPAN_DAY})(?:\s{{0,5}}(?:-{{1,2}}|[~至到])?\s{{0,5}}({_SPAN_DAY}))?|{_SPAN_MONTH}(?:\s?[-~至到]\s?{_SPAN_MONTH})?"
_COMPACT_SPAN = re.compile(_SPAN)
_ENDING_SPAN = re.compile(rf"\s(?:{_SPAN})$")
_LONE_SPAN = re.compile(rf"(?<![0-9*])(?<![0-9*][\s\-])(?:{_SPAN}|(?P<stamp>(?:19|20)[0-9]{{12}}))(?!\s{{0,5}}-?[0-9*])")
# Hidden digits however written, except in a holder's name (张**).
_MASK = re.compile(r"(?<![A-Za-z])[xX]{2,}(?![A-Za-z])|(?<![A-Za-z])[oO]{3,}(?![A-Za-z])|(?:[×✕●○•■□▇█▓#?_]|\.(?=\.)|(?<=\.)\.)+")
_NAME_MASK = re.compile(r"(?<=[\u4e00-\u9fff])\*+(?![*\s]*[0-9])|(?<=\s)\*(?=[\u4e00-\u9fff])")
_NAME_POINT = re.compile(r"(?<=[\u4e00-\u9fff])[·•・‧](?=[\u4e00-\u9fff])")
# Digits set as marks (①, ²), which normalization would write onto the number.
_NUMBER_MARK = re.compile("[\u00b2\u00b3\u00b9\u2070-\u2079\u2080-\u2089\u2460-\u24ff\u2776-\u2793]")
_WORD = re.compile(r"[0-9A-Za-z*]+(?:[-_][0-9A-Za-z*]+)*")
_WRITTEN_NUMBER = re.compile(r"[0-9*]+(?:(?:\s{0,5}-{1,2}\s{0,5}|\s{1,5})[0-9*]+)*")
# A number right after one of these words is another kind of number.
_OTHER_NUMBER = re.compile(r"(?:(?:对方|对手|对端)[^0-9*]{0,12}|(?:证件|身份证|护照|营业执照|电话|手机|热线|客服|传真)(?:号码?)?[A-Za-z]?"
                           r"|(?:客户|行|流水|凭证|合同|机构|网点|柜员|订单)(?:号码?|编号|代码)|编号|单号|序号|代码|税号|地区号|余额|金额)[\s:.()]*$")
# What may stand beside the number: words without digits, and a short count inside a Chinese word (第2支行).
_PLAIN_WORDS = re.compile(r"(?:[^\W0-9_]|[\s；;,、。:/|()\[\]{}<>《》【】「」\"'“”‘’!=$€£¥&.-]|(?<=[\u4e00-\u9fff])[0-9]{1,4}(?![0-9*]))*")
_PART_WORDS = re.compile(r"子账|子帐|子户|分户|分账|分帐|序号|册号|笔号|尾号|尾数|[后末][0-9一二三四五六七八九十]{1,2}位|(?<![\u4e00-\u9fff])略|[位号]略|[省从]略|脱敏|隐藏")
_LETTER_SUFFIX = re.compile(rf"\s{{0,5}}[-_]\s{{0,5}}(?!(?:{_CODES})(?![A-Za-z]))[A-Za-z]{{1,3}}(?![A-Za-z])", re.IGNORECASE)
# Letters a bank writes before an account number.
_ACCOUNT_PREFIX = re.compile(r"(?:NRA|OSA|FT[A-Z])[0-9]")
_SHORTEST_ACCOUNT, _SHORTEST_GROUPED, _LONGEST_GROUPED, _LONGEST_ACCOUNT = 8, 10, 21, 25


_JOINED_LABEL = re.compile(r"(?:户名|名称|姓名|开户行|行名|发卡行|证件号码?)$")
# A receiving or repayment account (收款户) is still the owner's; 收款人, 还款账户 and 收款户名 may be another's.
_OTHER_PARTY = re.compile(r"对方|对手|对端|(?:收款|付款|还款|扣款)(?!户(?!名))|转账|转入|转出|汇款|汇入|汇出|他行|受益|代理|绑定|关联")


def _further_own(between):
    """Whether a label after ``between`` names a further own number of the cell.

    A separator or a conjunction stands before it, but not one inside a label
    (户名及账号, 户名/账号), and nothing since the own number names another party.
    """
    joined = re.search("(?:以及|及|和|与|[、。/()\\[\\]【】])$", between)
    if _OTHER_PARTY.search(between) or not joined:
        return not joined and between[-1:].isdigit()
    return joined[0] in ")]】" or not _JOINED_LABEL.search(between[:joined.start()].rstrip())


def _digits(value):
    return len(re.sub(r"[^0-9*]", "", value))


def _days(match):
    return all(_calendar(part * 2) for part in match.groups()[:2] if part)


def _without_pages(value):
    return _PAGE_OF.sub(lambda found: "；" if int(found[1]) <= int(found[2]) else found[0], value)


def _hidden(value):
    return _MASK.sub(lambda found: "*" * len(found[0]), value)


def _lettered(word):
    """A word of letters and digits as an account (SYN-0001), or None: a mask, or a name or note written onto digits."""
    if ("_" in word or "*" in word or not _account_value(word) or re.search(r"[0-9][xX]{2,}[0-9]", word)
            or "-" not in word and _digits(word) < _SHORTEST_ACCOUNT or re.search(r"[0-9][A-Za-z]{3}", word)):
        return None
    if _ACCOUNT_PREFIX.match(word):
        return word if not re.search(r"[0-9]{10}[A-Za-z]", word) else None
    if (re.search(r"[0-9]{10}[A-Za-z]|[A-Za-z][0-9]{10}", word)
            or _digits(word) >= _SHORTEST_GROUPED and re.search(r"[A-Za-z]{2}[0-9]|-[A-Za-z]{4,}$", word)):
        return None
    return word


def _grouped(chunks):
    """Digit groups divided by spaces as one account number, or None.

    The groups are as a card prints them: all of one size, the last one
    possibly shorter (6222 0000 0000 0018 001). Anything else may be two
    numbers, or a number and a note.
    """
    last, _, suffix = chunks[-1].partition("-")
    groups = [*chunks[:-1], last]
    if suffix and re.fullmatch(r"(?:19|20)[0-9]{2}-(?:0[1-9]|1[0-2])", chunks[-1]) or "-" in suffix or len(suffix) > 4 or any(
            "-" in group for group in groups):
        return None
    size, total = len(groups[0]), sum(map(len, groups))
    if (not 3 <= size < _SHORTEST_ACCOUNT or any(len(group) != size for group in groups[:-1])
            or not 3 <= len(groups[-1]) <= size or not _SHORTEST_GROUPED <= total <= _LONGEST_GROUPED):
        return None
    if size != 4 and len(groups) % 2 == 0 and total >= 2 * _SHORTEST_ACCOUNT and len(groups[-1]) == size:
        return None  # as well two numbers in the same groups
    if total == 20 and any(re.fullmatch("(?:19|20)[0-9]{2}", group) for group in (groups[0], groups[-1])):
        return None  # as well a number and a year
    return " ".join(chunks)


def _one_number(written, cut=False):
    """The digits, masks, spaces and hyphens ``written`` as one account number, or None.

    ``cut``: a day or a count was written right after it.
    """
    lines = [line for line in re.split(r"\s*\n\s*", written) if line]
    if "*" in written or len(lines) > 1 and max(map(_digits, lines)) >= _SHORTEST_GROUPED:
        return None  # hidden digits; one number a line
    if ((span := _ENDING_SPAN.search(written)) and _days(span)
            or (span := re.search(r"(?<=[0-9]{12}) (?:19|20)[0-9]{2}-(?:0[1-9]|1[0-2])$", written))):
        written, cut = written[:span.start()], True  # the days or months the statement covers
        if _digits(written) < 12:
            return None
    chunks = re.sub(r"\s*-\s*(?=[0-9]{1,4}$)", "-", written).split()
    if len(chunks) > 1:
        # Of few groups, what was taken for a day may be the last one.
        return _grouped(chunks) if not cut or _digits(written) >= 15 else None
    [number] = chunks
    parts = number.split("-")
    if "" in parts or not (_SHORTEST_ACCOUNT if len(parts) == 1 else _SHORTEST_GROUPED) <= _digits(number) <= _LONGEST_ACCOUNT:
        return None
    if sum(len(part) >= _SHORTEST_GROUPED for part in parts) > 1 or len(number) == 8 and _calendar(number * 2):
        return None
    return number


def _whole_number(written):
    """(value, whole, note) of the own number ``written`` after its label, or None where it states none (F81).

    The value keeps the source's groups and suffix. Where the number cannot be
    read whole, or a second one is written, it is the text as written and
    ``whole`` is False: nothing is registered from it. ``note`` is what is
    written beside the number, whose place it marks with #.
    """
    cut = len(written) >= _STATED_LENGTH
    written = _INVISIBLE.sub("", _DASHES.sub("-", written))
    said = _MONEY_SIGN.sub(lambda found: _MONEY_SIGNS[found[0].upper()], written)
    said = _NAME_MASK.sub("", _hidden(_NAME_POINT.sub("", said)))
    said = _WRITTEN_TIME.sub(lambda found: "；" + "\n" * found[0].count("\n"), said)
    said = _PAGE.sub("；", _without_pages(said))
    said = _LONE_SPAN.sub(lambda found: "；" if (_calendar(found["stamp"]) if found["stamp"] else _days(found)) else found[0], said)
    label = ""
    if following := _NEXT_LABEL.search(said):
        said, label, cut = said[:following.start()], following[0], False
    glued = label if said[-1:].isalnum() else ""
    said = said.strip()
    if following := _NEXT_LABEL.search(written):
        written = written[:following.start()]
    if _digits(said) < 4:
        # Digits alone that read as days or a time are still what the label states.
        return (written.strip(), False, "#" + written.strip()) if re.fullmatch(r"[0-9]{12,}", written.strip()) else None
    first = re.search(r"[0-9*]", said).start()
    word = next(found for found in _WORD.finditer(said) if found.end() > first)
    held = (re.sub(r"\s+", " ", written).strip()[:64], False, f"{said[:first]}#{said[first:]} {label}")
    text, start, end = word[0], word.start(), word.end()
    if code := _CODE_BEFORE.match(text):
        text, start = text[code.end():], start + code.end()
    before = said[:start]
    if code := _CODE_AFTER.search(text):
        text, end = text[:code.start()], end - len(code[0])
    if re.search("[A-Za-z_]", text):
        value = _lettered(text) if not re.search(r"[A-Za-z]\s+$", before) or text[0].isdigit() else None
    else:
        if end == word.end():
            end = _WRITTEN_NUMBER.match(said, start).end()
        value = _one_number(said[start:end], re.match(r"\s*；", said[end:]) is not None)
        # 128 笔 behind a card's groups may be a count, or its last group and a word.
        counted = value and " " in value and re.match(r"\s+[笔页条份](?![码形眉名])", said[end:])
        if counted or re.match("[A-Za-z_笔页元年月]", said[end:] + glued) and not _CODE_NEXT.match(said, end):
            value = None
    rest = said[end:]
    if (value is None or cut and end == len(said) or re.match(r"\s*--", rest) or _OTHER_NUMBER.search(before) or _LETTER_SUFFIX.match(rest)
            or _PART_WORDS.search(before + rest) or not _PLAIN_WORDS.fullmatch(before)
            or before.strip() and (_MOBILE.fullmatch(value) or len(value) == 18 and _calendar(value[6:14] * 2))):
        return held
    # Any other digits must say what they are; else they may be the number's rest or another number.
    beside = _WRITTEN_NUMBER.sub(lambda found: "" if found.start() and (
        _OTHER_NUMBER.search(rest[:found.start()])
        or "*" not in found[0] and (span := _COMPACT_SPAN.fullmatch(found[0])) and _days(span)) else found[0], rest)
    if not _PLAIN_WORDS.fullmatch(beside):
        return held
    return value, True, f"{before}#{rest} {re.sub('[^A-Za-z]+', ' ', text)} {label}"


def _stated_numbers(rows, text, kind):
    """As ``_stated`` for account numbers, each read whole with its cell (F81)."""
    found = []
    for number, row in enumerate(rows, 1):
        cells = [unicodedata.normalize("NFKC", _NUMBER_MARK.sub("；", text(cell))).strip() for cell in row or ()]
        for column, cell in enumerate(cells, 1):
            places, own = [], None
            for match in _LABEL_START[kind].finditer(cell):
                # At the start of a cell or after a separator, or behind another own number (卡号：…（账号：…）).
                if (match.start() == 0 or cell[match.start() - 1].isspace() or cell[match.start() - 1] in ",;|"
                        or own is not None and _further_own(cell[own:match.start()])):
                    own = match.end()
                    places.append((column, cell[own:own + _STATED_LENGTH], match[1]))
            label = cell.rstrip(":").strip()
            if label in _BARE[kind]:
                places = [(index, value, label) for index, value in enumerate(cells[column:], column + 1) if value][:1]
            for index, written, label in places:
                if read := _whole_number(written):
                    after = next((value for value in cells[index:] if value), "")
                    # 6222020200011113333 1/1 in the next cell is as well another number.
                    beside = _without_pages(_WRITTEN_TIME.sub("；", after[:_STATED_LENGTH])).strip(" /、,;；")
                    other = _WRITTEN_NUMBER.match(beside)
                    if other and _digits(other[0]) >= 12 and not (_digits(other[0]) in (12, 14) and _calendar(re.sub("[^0-9]", "", other[0]).ljust(14, "0"))):
                        after = beside
                    if (re.fullmatch(r"[0-9*][0-9* \-]{2,}(?:\([^()]*\))?", _hidden(after))
                            and _number_key(after) != _number_key(read[0])
                            and not re.fullmatch(rf"{_SPAN}|{_YEAR_MONTH}", after)
                            and not (_digits(read[0]) >= 15 and re.fullmatch("(?:19|20)[0-9]{2}|156", after))
                            and _WRITTEN_TIME.sub("", after).strip()):
                        # The next cell may hold the number's rest.
                        read = (f"{read[0]} {after}"[:64], False, f"{read[2]} {after}")
                    found.append({"row": number, "column": index, "value": read[0], "label": label, "whole": read[1], "note": read[2]})
    return found


def beside_own_numbers(rows, text):
    """[(row, what is written beside it)] of each own or query number above the header (F81)."""
    return [(cell["row"], cell["note"]) for kind in ("account", "query")
            for cell in _stated_numbers(rows, text, kind)] if whole_own_number() else []


def without_written_times(text):
    """A text whose days, clocks and spans are taken out, so that no figure of theirs reads as a number."""
    return _WRITTEN_TIME.sub("；", _INVISIBLE.sub("", _DASHES.sub("-", text)))


def states_own_number(row, text):
    """Whether a line states an own or query number by its label."""
    return any(_stated_numbers([row], text, kind) for kind in ("account", "query", *(("later account",) if expanded_headings() else ())))


def _without_fragments(cells):
    """The stated numbers without a remark that only shows part of the one whole number (尾号0018) or a year (2023版)."""
    whole = {_number_key(cell["value"]) for cell in cells if cell["whole"]}
    if len(whole) != 1:
        return cells
    [number] = whole

    def remark(cell):
        if cell["whole"] or "*" in cell["note"]:
            return False
        counted = re.sub(r"(?<![0-9])[0-9]{1,6}(?=[版张份人个户])", "", cell["note"])
        part = re.sub("[^0-9]", "", counted)
        return len(part) < _SHORTEST_ACCOUNT and number.endswith(part)
    return [cell for cell in cells if not remark(cell)]


def _stated(rows, text, kind):
    """Each cell above the header that states a ``kind`` (account or name) by its label.

    A label counts only at the start of a cell or after a separator, so 对方账号
    and 查询账号 are not the own account. The value follows a colon in the same
    cell, or is the next written cell of a bare label.
    """
    valid = _name_value if kind.endswith("name") else _account_value
    found = []
    for number, row in enumerate(rows, 1):
        cells = [unicodedata.normalize("NFKC", text(cell)).strip() for cell in row or ()]
        for column, cell in enumerate(cells, 1):
            for match in _LABELLED[kind].finditer(cell):
                start = match.start(1)
                if (start == 0 or cell[start - 1].isspace() or cell[start - 1] in ",;|") and valid(match[2]):
                    found.append({"row": number, "column": column, "value": match[2], "label": match[1]})
            label = cell.rstrip(":").strip()
            if label in _BARE[kind]:
                following = next(((index, value) for index, value in enumerate(cells[column:], column + 1) if value), None)
                if following and valid(following[1]):
                    found.append({"row": number, "column": following[0], "value": following[1], "label": label})
    return found


_LATER_NUMBER = re.compile(r"(?:(?:新|现|变更后|更换后|换卡后)的?(?:客户|存款|银行)?(?:[账帐][号户]|卡)[账帐]?号?|变更为|更换为):?\s*([0-9][0-9 \-]{6,}[0-9])")


def _replaced_number(rows, text, number):
    """The (row, column, value) above the header that states a newer number of the account than ``number`` (新账号), else None."""
    for line, row in enumerate(rows, 1):
        for column, cell in enumerate(row or (), 1):
            for match in _LATER_NUMBER.finditer(unicodedata.normalize("NFKC", text(cell))):
                if _number_key(match[1]) != number:
                    return {"row": line, "column": column, "value": match[1].strip()}
    return None


_THEIR_SIDE = r"(?:对方|对手|对端|收款|付款|汇款|受益|往来|转入|转出|汇入|汇出|供应|供货)"
_OTHER_PARTY_LABEL = (rf"(?:(?:交易|实际)?{_THEIR_SIDE}(?:方|人|单位|客户|公司|企业|商|户)?(?:开户|账户|[账帐]户)?(?:户名|名称?|姓名|全称)|(?:交易)?(?:对方|对手|对端)(?:方|单位|客户|公司|企业)?(?:[账帐]户)?"
                      rf"|(?:实际)?{_THEIR_SIDE}(?:方|人|单位|客户|公司|企业|商|户)|(?:payee|payer|beneficiary|counter\s?-?party|remitter)(?:'s)?(?:\s*name)?)(?:\s*\([^()\d]{{1,8}}\))?")
_PARTY_STEP = re.compile(
    rf"(?P<theirs>(?:交易)?(?:对方|对手|对端|收款|付款|往来|汇款)(?:方|人|单位|客户)?(?:银行)?(?:[账帐卡][户戶]?号码?))\s*[:]?\s*[\d*][\d* \-]{{6,}}[\d*]"
    rf"|(?P<section>(?:交易)?(?:对方|对手|对端|收款|付款|往来)(?:方|人|单位|客户)?(?:账户)?(?:信息|资料))"
    rf"|(?P<other>(?<![^\W\d_])(?:{_OTHER_PARTY_LABEL}))(?=\s*(?::|$)|\s)"
    rf"|(?P<own>(?:本方|我方|本户|本人|户主|持卡人|开户人|申请人)|(?P<name>(?:客户|账户|单位|公司)(?:名称?|姓名)|户名))"
    rf"|(?P<number>(?<![\d*])[\d*](?:[ \-]?[\d*]){{7,}}(?![\d*]))", re.I)
_THEIR_NUMBER = re.compile(r"(?:交易)?(?:对方|对手|对端|收款|付款|往来|汇款)(?:方|人|单位|客户)?(?:银行)?[账帐卡][户戶]?号码?\s*:?\s*")
# Behind a label of the other party: nobody in particular, as the conditions of a query print it.
_NOBODY = re.compile(r"(?:全部|所有|不限|任意|未(?:选择?|指定|填写?)|请选择|无|空|\\N|[-—_/*.]+)(?=$|[;,|]|\s)|(?:all|any|none|null|n/?a)(?=$|[;,|]|\s+[账帐卡]|\s+a(?:/c|cc))", re.I)
_OF_A_BANK_ONLY = re.compile(r"\s*(?:开户|所属|收款|付款)?(?:银?行|网点|机构)(?:名称?|行?号|地址)?\s*(?::.*)?", re.S)


def _names_nobody(cells, column, end):
    """Whether the label of another party that ends there has no name behind it (对方户名：全部 账号：…, 对方户名： 账号：…)."""
    rest = cells[column][end:].lstrip(" :")
    if not rest.strip():
        after = [cell for cell in cells[column + 1:] if cell.strip()]
        if not after:
            return True
        rest = after[0].strip()
    step = _PARTY_STEP.match(rest) or re.match(r"[^\W\d_]{0,4}[账帐卡][户戶]?号码?", rest)
    if step and step.lastgroup == "number":
        return False  # 收款人：13800138000: the party is named by it.
    return bool(step) or bool(_NOBODY.match(rest))


def without_other_party(rows, text):
    """``rows`` in the same places, without the numbers that stand behind another party's name (ruling of 2026-12-30).

    对方户名：虚构乙 账号：6000…, 收款人：虚构乙 with 账号：6000… beside or below it, 对方信息 above 户名 and 账号: 账号 alone does
    not say there whose it is, the name before it does. The holder's own name (户名, 本方) ends it, and so does a number
    that itself says 对方账号. A label with nobody behind it (对方户名：全部) is a condition of the query and names no party."""
    kept, state, taken = [], None, False
    lines = [[unicodedata.normalize("NFKC", text(cell)) for cell in row or ()] for row in rows]
    for at, row in enumerate(rows):
        cells = lines[at]
        written = [cell for cell in cells if cell.strip()]
        theirs = {}  # {column: a cell of the number that the label 对方账号 before it says}
        for column, cell in enumerate(cells):
            if _THEIR_NUMBER.fullmatch(cell) and (after := next((later for later in range(column + 1, len(cells)) if cells[later].strip()), None)):
                theirs[after] = True
        if state and (taken or not written):
            state, taken = None, False
        carried, changed, steps = state, None, 0
        for column, cell in enumerate(cells):
            cut = []
            if column in theirs and re.fullmatch(r"\s*[\d*][\d* \-]{6,}[\d*]\s*", cell):
                state, taken = None, False
                continue
            for found in _PARTY_STEP.finditer(cell):
                steps += 1
                if found["theirs"]:
                    state, taken = None, False
                elif found["section"]:
                    state, taken = "section", False
                elif found["other"]:
                    alone = len(written) == 1 and not cell[found.end():].strip(": ")
                    if alone:  # A heading, unless the next line goes on with a number and no name.
                        below = next(([cell for cell in line if cell.strip()] for line in lines[at + 1:] if any(cell.strip() for cell in line)), [""])
                        nobody = bool(re.match(r"\s*[^\W\d_]{0,4}[账帐卡][户戶]?号码?", below[0])) and ":" in cell
                    else:
                        nobody = _names_nobody(cells, column, found.end())
                    state, taken = None if nobody else "section" if alone else "name", False
                elif found["own"]:
                    if state == "name" or not found["name"]:
                        state, taken = None, False
                elif state:
                    taken = True
                    cut.append(found.span())
            if cut:
                changed = changed or list(row)
                for start, end in reversed(cut):
                    cell = cell[:start] + cell[end:]
                changed[column] = cell
        if carried == "name" and state == "name" and not taken and not (
                steps and any(found["other"] for cell in cells for found in _PARTY_STEP.finditer(cell))) and not all(map(_OF_A_BANK_ONLY.fullmatch, written)):
            state = None  # Another line of words stands between: what follows is no longer that party's.
        kept.append(changed or row)
    return kept


def own_account(rows, text):
    """The own account that the rows above a header state, or None without one.

    Exactly one unmasked number: {"status": "one", "account": cell, "name":
    cell or None, "query": bool}. Several numbers or a masked one are never
    chosen: {"status": "pending", "cells": [...]}. Query conditions (查询卡号)
    count only where no own account is labelled; the caller decides whether
    the table lets a query condition be the own one (F48).
    """
    if expanded_headings():
        rows = without_other_party(rows, text)
    stated = _stated_numbers if whole_own_number() else _stated
    cells = stated(rows, text, "account")
    query = not cells
    if query:
        cells = stated(rows, text, "query")
    if not cells and expanded_headings():
        cells, query = stated(rows, text, "later account"), False
    if not cells:
        return None
    if whole_own_number():
        cells = _without_fragments(cells)
    if not all(cell.get("whole", True) for cell in cells):
        return {"status": "pending", "cells": [{key: cell[key] for key in ("row", "column", "value")} for cell in cells]}
    numbers = {_number_key(cell["value"]) for cell in cells}
    card = None
    if len(numbers) == 2 and not query and own_identity_headings():
        # v6 (H1): one plainly labelled account and one plainly labelled card,
        # both written in full, are the owner's account and its card.
        kinds = {}
        for cell in cells:
            kinds.setdefault(_label_kind(cell["label"]), set()).add(_number_key(cell["value"]))
        if set(kinds) == {"account", "card"} and all(len(values) == 1 for values in kinds.values()) and not any(
                "*" in value for values in kinds.values() for value in values):
            card = next(cell for cell in cells if _label_kind(cell["label"]) == "card")
            cells = [cell for cell in cells if _label_kind(cell["label"]) == "account"]
            numbers = {_number_key(cells[0]["value"])}
    if len(numbers) != 1 or "*" in next(iter(numbers)):
        return {"status": "pending", "cells": [{key: cell[key] for key in ("row", "column", "value")} for cell in cells]}
    if clocks_and_parties() and not query and (newer := _replaced_number(rows, text, next(iter(numbers)))):
        # 账号：B（已销户） 新账号：A: which of the two the payments below belong to is not said.
        return {"status": "pending", "cells": [{key: cells[0][key] for key in ("row", "column", "value")}, newer]}
    names = _stated(rows, text, "name") or expanded_headings() and _stated(rows, text, "later name") or []
    return {"status": "one", "account": cells[0], "query": query, "card": card,
            "name": names[0] if len({cell["value"] for cell in names}) == 1 else None}


def stated_names(rows, text):
    """Each cell of ``rows`` that states a holder by its label."""
    return _stated(rows, text, "name") or expanded_headings() and _stated(rows, text, "later name") or []


def same_own_number(first, second):
    """Whether two stated own numbers are one, however grouped (F81); before v9, as written."""
    return first == second or whole_own_number() and _number_key(first) == _number_key(second)


def split_own_number(text):
    """(before, number, after) of the first own number read whole in ``text``, normalized; else (text, "", "") (F81)."""
    plain = _INVISIBLE.sub("", _DASHES.sub("-", unicodedata.normalize("NFKC", text)))
    for kind in ("account", "query"):
        for cell in _stated_numbers([[text]], str, kind):
            key = _number_key(cell["value"])
            if cell["whole"] and (written := re.search(r"[\s\-]*".join(map(re.escape, key)), plain)):
                return plain[:written.start()], key, plain[written.end():]
    return plain, "", ""


def stated_own_numbers(rows, text):
    """The own or query numbers some lines state whole, each by its key (number_key)."""
    if expanded_headings():
        rows = without_other_party(rows, text)
    return frozenset(_number_key(cell["value"]) for kind in ("account", "query", *(("later account",) if expanded_headings() else ())) for cell in _stated_numbers(rows, text, kind)
                     if cell["whole"])


def number_key(value):
    """An account number without the blanks and hyphens it is written with."""
    return _number_key(unicodedata.normalize("NFKC", value))


def _number_key(value):
    return re.sub(r"[\s\-]", "", value)


def _label_kind(label):
    """"account", "card" or None (a label naming both, or neither)."""
    account, card = any(word in label for word in ("账", "帐")), "卡" in label
    return "account" if account and not card else "card" if card and not account else None


# One contiguous run of digits, possibly masked, bounded by neither a digit,
# a mask nor a letter (an ID number cut at its X is no account).
_NAMED_RUN = re.compile(r"(?<![0-9A-Za-z*])[0-9*]+(?![0-9A-Za-z*])")
_THIRD_PARTY_NAMES = re.compile("微信|支付宝|财付通|云闪付|alipay|wechat|tenpay", re.IGNORECASE)
_THIRD_PARTY_FIELDS = frozenset(("支付方式", "当前状态", "商户单号", "商家订单号", "交易订单号", "交易状态", "交易创建时间",
                                 "商品", "商品名称", "交易对方", "交易来源地", "服务费(元)"))


def _calendar(digits):
    """Whether digits read as a date, a date and time, or a date range."""
    import datetime as dt
    def day(text):
        try:
            return 1990 <= int(text[:4]) <= 2100 and bool(dt.date(int(text[:4]), int(text[4:6]), int(text[6:8])))
        except ValueError:
            return False
    if len(digits) == 16:
        return day(digits[:8]) and day(digits[8:])
    if len(digits) in (10, 12, 14, 17) and day(digits[:8]):
        clock = digits[8:14]
        return all(int(clock[index:index + 2]) < limit for index, limit in ((0, 24), (2, 60), (4, 60))
                   if len(clock) > index)
    return False


_MOBILE = re.compile(r"1[3-9]\d{9}")


def _doubtful(digits):
    """Whether a run may be other than an account: a millisecond Unix time in
    2000-2100 (13 digits) or a first-generation ID number (15 digits: a
    region, a valid YYMMDD, three digits)."""
    import datetime as dt
    if len(digits) == 13 and 946684800000 <= int(digits) < 4102444800000:
        return True
    if len(digits) == 15:
        try:
            return bool(dt.date(1900 + int(digits[6:8]), int(digits[8:10]), int(digits[10:12])))
        except ValueError:
            return False
    return False


def named_accounts(name):
    """The account-shaped numbers a file or sheet name holds (F25), each {"value", "masked", "doubtful"}.

    A candidate is one contiguous run of 12-25 digits, possibly masked; a
    date, a date and time, a date range, an 18-digit ID number, a mobile
    number and a run joined to letters are no accounts. A run that may be a
    millisecond time or a first-generation ID number is listed as doubtful,
    never selected.
    """
    found = []
    for match in _NAMED_RUN.finditer(unicodedata.normalize("NFKC", name or "")):
        value = match[0]
        digits = value.replace("*", "")
        if not 12 <= len(value) <= 25 or len(digits) < 4 or not value[0].isdigit() or not value[-1].isdigit():
            continue
        if "*" not in value and (len(digits) == 18 or _calendar(digits) or _MOBILE.fullmatch(digits)):
            continue
        if all(value != item["value"] for item in found):
            found.append({"value": value, "masked": "*" in value, "doubtful": "*" not in value and _doubtful(digits)})
    return found


def third_party_bill(headings, name=""):
    """Whether a table is a payment platform's bill (F52 reads those templates later)."""
    names = {plain(heading) for heading in headings}
    return bool(_THIRD_PARTY_NAMES.search(name or "")) or ("收/支" in names and len(names & _THIRD_PARTY_FIELDS) >= 2)


SUMMARY_SHEET = re.compile("汇总|统计|合计")


def summary_sheet(name):
    """A sheet named as a summary never inherits an own account (B3)."""
    return bool(SUMMARY_SHEET.search(name or ""))


_FREEZE_FIELDS = frozenset(("银行名称", "账号", "冻结措施类型", "冻结措施类型名称", "冻结金额", "冻结机关", "冻结开始日期",
                            "冻结截止日期", "措施序号", "备注", "任务流水号", "查控主体类别"))
_QUERY_FIELDS = frozenset(("查询账号", "查询帐号", "查询卡号", "查询对象", "查询内容", "查询开始日期", "查询结束日期",
                           "查询起始日期", "查询截止日期", "通知书编号", "文书编号", "报文类型", "查询类型", "查询类型说明",
                           "明细查询操作的传入参数"))
# 权利优先权反馈（F84）：谁对账户内多少钱主张权利，不是交易。
_PRIORITY_FIELDS = frozenset(("银行名称", "账户人姓名", "账号", "证件类型代码", "账户人证件号", "权利类型", "权利金额", "权利序号",
                              "权利人", "权利人姓名", "权利人联系方式", "权利人通讯地址", "证件号码", "备注", "任务流水号", "查控主体类别"))
_SUMMARY_NAME = SUMMARY_SHEET
AUXILIARY_ROLES = frozenset(("freeze", "priority", "query_notice", "summary"))
# Material of measures and feedback: none of its rows is a posting, however many cells it has (F84).
MATERIAL_ROLES = frozenset(("freeze", "manifest", "priority"))
UNEVEN_MATERIAL_TEXT = "辅助来源资料，不生成资金流水；本行列数与表头不同，各格按原样保留，不逐列对应"


def priority_material(headings):
    """Whether a header names claims on an account (权利类型 beside 权利金额) and nothing else (F84)."""
    names = [plain(heading) for heading in headings]
    return {"权利类型", "权利金额"} <= set(names) <= _PRIORITY_FIELDS | {""} and len(set(names) - {""}) == sum(map(bool, names))


def auxiliary_role(headings, sheet_name, workbook):
    """The auxiliary role of a sheet whose header row holds ``headings`` (F27), else None.

    A freeze receipt has 冻结金额 among only freeze fields; a query notice has
    only query fields. A summary sheet is a sheet of a workbook named
    汇总/统计/合计; the caller has found no transaction header in it.
    """
    names = {plain(heading) for heading in headings} - {""}
    if names and "冻结金额" in names and names <= _FREEZE_FIELDS:
        return "freeze"
    if stated_totals_and_parties() and priority_material(headings):
        return "priority"
    if len(names) >= 2 and names <= _QUERY_FIELDS and any(name.startswith("查询") for name in names):
        return "query_notice"
    if workbook and _SUMMARY_NAME.search(sheet_name or ""):
        return "summary"
    return None


def cited(cell):
    """The own-account source as each record cites it."""
    if "source" in cell:
        return cell["source"]
    return f"表头上方第{cell['row']}行第{cell['column']}列"


# F5 split income / expense headings -------------------------------------

SPLIT_BASIS = "paired_split_heading"
ROW_GROUP_REASON = "row_group_part"
ROW_GROUP_TEXT = "与同组首行合读为一笔交易，各字段原位可查，不另计入资金统计"
UPPER_HEADER_REASON = "header_upper_row"
UPPER_HEADER_TEXT = "两行表头的上层，已与下层合读为字段名，不计入资金统计"
# A two-row header's upper row is looked for among the first rows only.
MAX_UPPER_ROW = 32
_IN_SIDES = frozenset(("收入", "贷方", "存入", "入账", "进账", "收", "贷"))
_OUT_SIDES = frozenset(("支出", "借方", "支取", "出账", "支", "借"))
_MOVEMENT_PARENTS = frozenset(("发生额", "发生金额", "金额", "交易金额", "交易发生额", "本笔发生额", "记账金额",
                               "收支金额", "借贷发生额", "收支发生额"))
# Each flat heading's side and the families it pairs within: 入账金额 is an
# income column only beside 出账金额; on its own it is a second amount of the
# same event (a credit card's posted amount), never a separate payment.
_FLAT = {
    **dict.fromkeys(("收入", "收入额", "收入金额", "收入发生额"), ("in", ("收支",))),
    **dict.fromkeys(("支出", "支出额", "支出发生额"), ("out", ("收支",))),
    "支出金额": ("out", ("收支", "存取金额")),
    **dict.fromkeys(("贷方", "贷方金额", "贷方发生额"), ("in", ("借贷",))),
    **dict.fromkeys(("借方", "借方金额", "借方发生额"), ("out", ("借贷",))),
    "存入": ("in", ("存取",)), "支取": ("out", ("存取",)),
    "存入金额": ("in", ("存取金额",)), "支取金额": ("out", ("存取金额",)),
    "存款金额": ("in", ("存款",)), "取款金额": ("out", ("存款",)),
    "入账金额": ("in", ("入出账",)), "进账金额": ("in", ("进出账金额",)),
    "出账金额": ("out", ("入出账", "进出账金额")),
    "进账": ("in", ("进出账",)), "出账": ("out", ("进出账",)),
}
_QUALIFIED = re.compile(r"(.+?)(?:\((.+)\)|·(.+))")


def _child_side(child):
    return "in" if child in _IN_SIDES else "out" if child in _OUT_SIDES else None


def split_side(heading):
    """(side, families) of a heading naming one side of split amount columns, else None.

    The flat headings (存入金额, 贷方 ...) and a movement parent qualified by a
    side (记账金额（收入）, or 发生额·收入 read from a two-row header), which
    pairs only with its own parent's other side.
    """
    heading = plain(heading)
    if heading in _FLAT:
        return _FLAT[heading]
    match = _QUALIFIED.fullmatch(heading)
    if match and match[1] in _MOVEMENT_PARENTS and (side := _child_side(match[2] or match[3])):
        return side, ("parent:" + match[1],)
    return None


def paired_sides(headings):
    """{column: side} of the split headings that have an opposite side in a shared family."""
    found = {column: reading for column, heading in headings.items() if (reading := split_side(heading))}
    return {column: side for column, (side, families) in found.items()
            if any(other_side != side and set(families) & set(other_families)
                   for other, (other_side, other_families) in found.items() if other != column)}


# One side in plain words, whichever words the other side uses. 入账金额 is not among them: alone it may be the posted
# amount of either side. Bare 收款, 付款, 存款 name a kind of business as well.
_EACH_SIDE = {
    "in": re.compile(r"(?:存入|转入|收入|贷方)(?:发生)?(?:金额|数额|额|数)?|(?:进账|存款|收款|汇入)(?:发生)?(?:金额|数额|额|数)"),
    "out": re.compile(r"(?:支取|转出|支出|借方)(?:发生)?(?:金额|数额|额|数)?|(?:出账|取出|取款|付款|汇出)(?:发生)?(?:金额|数额|额|数)")}


def crossed_sides(headings):
    """{column: side} where exactly one heading names money in and exactly one names money out, in any words."""
    named = {side: [column for column, heading in headings.items() if words.fullmatch(plain(heading))]
             for side, words in _EACH_SIDE.items()}
    return {columns[0]: side for side, columns in named.items()} if all(len(columns) == 1 for columns in named.values()) else {}


def upper_row_candidates(rows, text):
    """1-based rows that may be a movement parent above its side children."""
    found = set()
    for number, row in enumerate(rows[:MAX_UPPER_ROW], 1):
        lower = rows[number] if number < len(rows) else None
        if (lower and any(plain(text(cell)) in _MOVEMENT_PARENTS for cell in row or ())
                and any(_child_side(plain(text(cell))) for cell in lower)):
            found.add(number)
    return found


def combined_header(upper, lower, upper_row, merges, text):
    """The labels of a two-row header read as one, or None when it is not that form.

    Every written lower cell is a side word under a movement parent: written
    right above it, or the anchor of a merge of the upper row covering it. A
    lower cell left blank keeps the upper label (a vertical merge). Both an
    income and an expense side are required. Children read as 发生额·收入.
    """
    width = max(len(upper), len(lower))
    above = [plain(text(upper[index])) if index < len(upper) else "" for index in range(width)]
    below = [plain(text(lower[index])) if index < len(lower) else "" for index in range(width)]
    spans = [(left, right) for left, first, right, last in merges if first == last == upper_row and left < right]
    labels, sides = [], set()
    for column in range(1, width + 1):
        child = below[column - 1]
        if not child:
            labels.append(text(upper[column - 1]) if column <= len(upper) else "")
            continue
        anchor = column if above[column - 1] else next(
            (left for left, right in spans if left < column <= right and above[left - 1]), None)
        side = _child_side(child)
        if side is None or anchor is None or above[anchor - 1] not in _MOVEMENT_PARENTS:
            return None
        sides.add(side)
        labels.append(f"{above[anchor - 1]}·{child}")
    return labels if sides == {"in", "out"} else None


# F82 party headings over two rows -----------------------------------------

_PARTY_GROUPS = {label + rest: party for party, labels in {
    "本方": ("本方", "我方", "本端"), "对方": ("对方", "对手", "对手方", "对端", "交易对手", "交易对手方", "交易对方"),
    "付款方": ("付款方", "付款人"), "收款方": ("收款方", "收款人")}.items()
    for label in labels for rest in ("", "信息", "资料", "账户", "帐户", "账户信息", "帐户信息", "账号信息")}
_PARTY_ACCOUNTS = frozenset(("账号", "帐号", "账户", "帐户", "账户号", "帐户号", "账户号码", "账号/卡号", "卡号/账号", "账卡号",
                             "卡号"))
_PARTY_LEAVES = _PARTY_ACCOUNTS | {"户名", "姓名", "名称", "账户名", "帐户名", "账户名称", "帐户名称", "开户行", "开户银行",
                                   "开户机构", "开户网点", "开户行名称", "银行", "银行名称", "行名", "行号", "开户行号",
                                   "证件号", "证件号码", "证件类型"}
# Two spellings the party's own heading is not known by.
_PARTY_SPELLINGS = {"账号/卡号": "账号", "卡号/账号": "账号", "账卡号": "账号", "银行": "开户行"}
# A plain account beside a party label that may or may not cover it: no own
# account is read from it.
PARTY_UNTOLD = "(归属待定)"


# A short label speaking of the other party in words the groups do not know
# (对方客户信息, 收付款方): whose the accounts below it are stays untold.
_OTHER_PARTY_HEADING = re.compile(r"对方|对手|对端|收付款[方人]")
_LABEL = re.compile(r"[^\d:：,，。;；!！?？]{2,20}")


# The same in further words (v25). 客户 and 本人 mean the own side only beside a group of the other one (_groups).
_LATER_PARTY_GROUPS = {label + rest: party for party, labels in {
    "本方": ("客户", "本人", "己方"), "对方": ("交易对象", "往来方", "往来单位")}.items()
    for label in labels for rest in ("", "信息", "资料", "账户", "帐户", "账户信息", "帐户信息")}


_KNOWN_GROUPS = {**_PARTY_GROUPS, **_LATER_PARTY_GROUPS}
_GROUPS_ALONE = {label: party for label, party in _KNOWN_GROUPS.items() if label in _PARTY_GROUPS or party == "对方"}


def _groups(above=()):
    """The labels that name a side, over a header whose upper row is ``above``."""
    if not expanded_headings():
        return _PARTY_GROUPS
    return _KNOWN_GROUPS if any(_KNOWN_GROUPS.get(label) == "对方" for label in above) else _GROUPS_ALONE


def _names_party(label):
    return label in _groups() or bool(_OTHER_PARTY_HEADING.search(label) and _LABEL.fullmatch(label))


# A title that speaks of the other party (交易对手明细表) groups no columns.
_PARTY_TITLE = re.compile(r"(?:明细|流水|表|清单|账单|帐单|对账单|对帐单|记录|情况|报告)(?:[(（][^()（）]*[)）])?")
_ATTRIBUTED_ACCOUNT = re.compile(r"(?:交易)?(?:对方|对手|对端|对手方)(?:账号|帐号|账户|帐户|卡号|账卡号|账户号|帐户号)")
_LEAF_KINDS = (_PARTY_ACCOUNTS, frozenset(("户名", "姓名", "名称", "账户名", "帐户名", "账户名称", "帐户名称")),
               frozenset(("开户行", "开户银行", "开户机构", "开户网点", "开户行名称", "银行", "银行名称", "行名", "行号", "开户行号")),
               frozenset(("证件号", "证件号码", "证件类型")))


def _party_title(label, column, above, below, spans):
    """Whether a label naming the other party is the table's title: alone, at the start of its row, over a table that
    names that party's account itself (else a plain 账号 below may be that party's). A cell merged over plain party
    labels alone is their group, never a title."""
    if column in spans and all(leaf in _PARTY_LEAVES for leaf in below[column - 1:spans[column]] if leaf):
        return False
    words = [match.end() for match in _PARTY_TITLE.finditer(label)]
    return (label not in _groups() and _names_party(label) and len(label) in words
            and column == 1 and sum(map(bool, above)) == 1 and any(_ATTRIBUTED_ACCOUNT.fullmatch(leaf) for leaf in below))


def _leaf_kinds(leaves):
    return {number for number, kind in enumerate(_LEAF_KINDS) if kind.intersection(leaves)}


@functools.lru_cache(4096)
def _party_words(text, _expanded):
    """Whether a cell's text names a party, and whether it is a plain party label."""
    return _names_party(label := plain(text)), label in _PARTY_LEAVES


def party_upper_row(row, lower, text):
    """Whether a row holds a cell naming a party and the next row plain party labels."""
    def words(cells, which):
        # No such label is written in ASCII, and long words are judged without being kept.
        return any((_party_words if len(said) <= 64 else _party_words.__wrapped__)(said, expanded)[which]
                   for cell in cells or () if not (said := text(cell)).isascii())
    expanded = expanded_headings()
    return words(row, 0) and words(lower, 1)


def party_header(upper, lower, upper_row, merges, text):
    """The labels of a header whose upper row names parties over plain labels (F82), else None.

    A merged cell covers its merge; without one, the plain party labels from
    its own column up to the next written upper cell, another label or a
    label already taken. Where an unclaimed account stands to its left, the
    label may as well be centred: neither side is assigned. So with a label
    of words not known, and with every label when the merges cannot be read
    (``merges`` None). A lower cell left blank keeps the upper label, and a
    movement parent keeps its sides (发生额·收入).
    """
    width = max(len(upper), len(lower))
    above = [plain(text(upper[index])) if index < len(upper) else "" for index in range(width)]
    below = [plain(text(lower[index])) if index < len(lower) else "" for index in range(width)]
    spans = {left: right for left, first, right, last in merges or () if first == last == upper_row and left < right}
    above = ["" if _party_title(label, column, above, below, spans) else label for column, label in enumerate(above, 1)]
    groups = _groups(above)
    if not any(map(_names_party, above)) or not any(leaf in _PARTY_LEAVES for leaf in below):
        return None
    parent, reach = {}, []
    if merges is None:
        parent.update((column, None) for column, leaf in enumerate(below, 1) if leaf in _PARTY_LEAVES)
        above = [""] * width
    for column, label in enumerate(above, 1):
        if column in spans:
            covered = range(column, min(spans[column], width) + 1)
            if label in groups or not _names_party(label):
                parent.update((place, label) for place in covered)
            elif len(covered) >= sum(map(bool, below)):
                # A title over the whole table names no group of columns.
                continue
            else:
                parent.update((place, None) for place in covered if below[place - 1] in _PARTY_LEAVES)
        elif _names_party(label) or label in groups:
            taken = set()
            for covered in range(column, width + 1):
                leaf = below[covered - 1]
                if covered > column and above[covered - 1] or leaf not in _PARTY_LEAVES or leaf in taken:
                    break
                taken.add(leaf)
                parent[covered] = label if label in groups else None
            reach.append((column, len(taken)))
            # The label may stand over the middle or the end of its columns.
            left, seen = [], {below[column - 1]}
            for covered in range(column - 1, 0, -1):
                leaf = below[covered - 1]
                if not taken or above[covered - 1] or parent.get(covered) or leaf not in _PARTY_LEAVES - seen:
                    break
                seen.add(leaf)
                left.append(covered)
            if any(below[covered - 1] in _PARTY_ACCOUNTS for covered in left):
                parent.update((covered, None) for covered in left)
                parent.update((covered, None) for covered in range(column, column + len(taken)))
            else:
                # Beside an account of its own, only what the label's columns lack may be its first.
                theirs = _leaf_kinds(taken) if taken & _PARTY_ACCOUNTS else set()
                parent.update((covered, None) for covered in left if not _leaf_kinds((below[covered - 1],)) & theirs)
        elif label in _MOVEMENT_PARENTS:
            for covered in range(column, width + 1):
                if covered > column and above[covered - 1] or _child_side(below[covered - 1]) is None:
                    break
                parent[covered] = label
    for (start, size), (following, further) in zip(reach, reach[1:]):
        # A column up to the next label, of a kind that label's own columns lack, may as well be its first.
        if start + size == following:
            theirs = _leaf_kinds(below[following - 1:following - 1 + further])
            parent.update((place, None) for place in range(start + 1, following)
                          if not _leaf_kinds((below[place - 1],)) & theirs)
    labels, bound = [], False
    for column in range(1, width + 1):
        leaf, label = below[column - 1], parent.get(column, "")
        written = text(lower[column - 1]) if column <= len(lower) else ""
        if not leaf:
            labels.append(text(upper[column - 1]) if column <= len(upper) else "")
        elif label is None:
            bound = True
            labels.append(written + PARTY_UNTOLD)
        elif label in groups and leaf in _PARTY_LEAVES:
            bound = True
            labels.append(groups[label] + _PARTY_SPELLINGS.get(leaf, leaf))
        elif label in _MOVEMENT_PARENTS and _child_side(leaf):
            labels.append(f"{label}·{leaf}")
        else:
            labels.append(written)
    return labels if bound else None


# F19 footer lines -------------------------------------------------------

_TOTAL_WORDS = ("本页合计", "本页小计", "合计", "小计", "总计", "累计")
_NOTE_WORDS = ("以下空白", "以下无数据", "以下无内容", "以下为空", "打印时间", "打印日期", "打印人", "打印机构", "打印网点")
_FOOTER_WORD = re.compile("(" + "|".join(sorted(_TOTAL_WORDS + _NOTE_WORDS, key=len, reverse=True))
                          + r")(?:金额|笔数)?(?=$|[:(\[【,;/]|\d)")


def footer_word(text):
    """The footer word (合计, 以下空白, 打印时间 ...) that opens a cell's text, or None."""
    match = _FOOTER_WORD.match(plain(text))
    return match[1] if match else None


def total_word(word):
    return word in _TOTAL_WORDS


# A line that holds no payment closes only where every word of it is listed here. 漏打一笔，见凭证 and
# 打印时间：2026-03-01，缺三笔 speak of payments the table lacks: they stay open for the user.
_NOTE_DAY = (r"(?:20\d{12}|\d{1,2}时\d{1,2}分(?:\d{1,2}秒)?|(?:19|20)\d{2}[-/.年]?\d{1,2}[-/.月]?\d{1,2}日?(?:T?\d{1,2}[:时]\d{1,2}(?:[:分]\d{1,2}(?:\.\d+)?秒?)?)?"
             r"|\d{1,2}:\d{2}(?::\d{2})?)")
# Whoever printed it: a name or a number, never a word about what is missing, wrong, returned or not counted.
_NOTE_VALUE = r"(?:(?![^;,|]*[漏缺错錯少多未无無笔筆补補重退冲沖撤账賬额額元另附余餘尚条條见見])(?:[\u4e00-\u9fff·]{2,30}|[A-Za-z0-9*]{1,20}))"
_NOTE_NAME = r"(?:(?![^;,|]*[漏缺错錯少多未无無笔筆补補重退冲沖撤另附条條见見])(?:[\u4e00-\u9fff·*]{1,4}|[A-Za-z0-9*]{1,20}))"
_NOTE_PIECES = (
    r"以下(?:空白|无数据|无内容|为空|无记录|无正文)", r"(?:此页|本页)(?:以下)?(?:空白|无正文)", r"此处空白",
    rf"(?:打印|制表|导出|查询|生成|下载|出单)(?:日期时间|日期|时间)(?:[:;]*{_NOTE_DAY}(?:[;,]?{_NOTE_DAY})?)?",
    _NOTE_DAY + "打印(?:成功|完成)",
    r"第\d{1,5}页(?:[,/;]?共\d{1,5}页)?", r"共\d{1,5}页(?:[,/;]?第\d{1,5}页)?", r"页码[:;]*\d{1,5}(?:/\d{1,5})?", r"\d{1,5}/\d{1,5}页?",
    r"page:?\d{1,5}(?:(?:of|/)\d{1,5})?", r"(?:承|接|续)(?:上|前)页", r"(?:过|转|接)(?:次|下)页",
    rf"(?:打印|制表|制单|经办|复核|审核|记账|操作|授权|会计|主管)(?:柜员|人员|人|员)?(?:[:;]+{_NOTE_NAME})?", rf"柜员号?(?:[:;]+{_NOTE_NAME})?",
    rf"(?:打印|受理|经办|营业|开户)(?:机构|网点)(?:[:;]*{_NOTE_VALUE})?", r"打印(?:次数|份数)[:;]*\d{1,4}",
    r"(?:银行|本行|客户|单位|开户行|经办行)?\(?(?:业务专用章|业务章|专用章|公章|印章|盖章|签章|签字|签名)(?:处)?\)?:?",
    r"本(?:对账单|明细|清单|流水|回单|报表|表)(?:仅供参考|由系统自动(?:生成|打印)|由电脑(?:生成|打印))(?:,?(?:无需|不需)(?:盖章|签章|签字))?",
    r"(?:全国)?(?:客服|客户服务|服务|咨询|投诉)(?:热线|电话)[:;]*[\d-]{5,20}", r"(?:感谢|谢谢)(?:您的?)?(?:使用|惠顾|光临)?",
    r"(?:流水|明细|数据|记录|报表|打印|对账单)(?:完|完毕|结束|到此结束)", r"以上(?:为|是)?(?:全部|所有)(?:交易)?(?:明细|流水|记录|数据)", r"欢迎(?:垂询|来电咨询)", r"如有疑问,?请(?:致电|拨打)[\d-]{5,20}", r"(?:\d{1,2},)?(?:本次)?(?:查询)?结果仅供参考", r"endof(?:statement|report|file|page)", r"(?:printed|print)(?:on|at|date|time)[:;]*" + _NOTE_DAY,
    r"thisisa(?:computer|system)-?generated(?:statement|report)(?:[.,;]?(?:and)?(?:no)signature(?:is)?required)?\.?",
)
# A code beside them (the printer's T0012 in a column of its own) says nothing more, but a code alone is no note.
_NOTE_LINE = re.compile(r"(?!(?!page)[A-Z]{1,4}\d)[-=*#_.,;:|]*(?:(?:" + "|".join(_NOTE_PIECES) + r"|(?<=;)[A-Z]{1,4}\d{3,14}(?=;|$))[-=*#_.,;:|。!]*)+", re.I)
_NOTE_CHARS = 200
# A phone has at most 12 digits, and no second number stands beside it (客服电话 95599 000099998): that may be an account.
_MORE_THAN_A_PHONE = re.compile(r"(?:热线|电话|致电|拨打)[\s:;]*(?:(?:[(]?\d[\s()-]*){13}|(?!0\d{2,3}\s+\d{7,8}(?!\d))\d+\s+\d{6})")


def note_line(cells):
    """Whether the written cells of a line hold nothing but the listed wording of a page mark, a printer's line or a service line."""
    text = ";".join(plain(cell) for cell in cells).replace("、", ",").replace("頁", "页").replace("時間", "时间")
    return len(text) <= _NOTE_CHARS and bool(_NOTE_LINE.fullmatch(text)) and not any(
        _MORE_THAN_A_PHONE.search(unicodedata.normalize("NFKC", cell or "")) for cell in cells)


_STATED_COUNT = re.compile(r"(?:本表|以上|本次查询|查询结果|明细|交易|记录)?(?:共计?|合计|总计)(?:有|查询到)?(\d{1,7})(?:笔|条)(?:交易|记录|明细|流水|数据)*[.。]?")
_PLAIN_UNIT = re.compile(r"(?:金额|货币|交易金额)?单位[:;]*(?:人民币)?元[.。]?")


def stated_count(cells):
    """How many payments a line of one or two cells says the table has, where it says nothing else (共3笔), or None."""
    found = _STATED_COUNT.fullmatch(";".join(plain(cell) for cell in cells).replace(";", ""))
    return int(found[1]) if found else None


def plain_unit(cells):
    """Whether a line says nothing but that the amounts are in yuan."""
    return bool(_PLAIN_UNIT.fullmatch(";".join(plain(cell) for cell in cells)))


# A line of words closes the table only where it states the end (*** 以上为全部交易 ***, --- 结束 ---) or is nothing but the name
# of a bank or of a document. Any other words may speak of payments the table lacks, of payments that do not count or of how
# to take them (漏打一笔, 以上交易均已转回, 以上为对方账户明细, ***英镑***): no list of such words would be complete, so they wait.
_LISTED_THING = r"(?:交易|明细|记录|流水|数据|内容)"
_STATED_END = re.compile(
    rf"(?:以上|至此)?(?:即)?(?:为|是)?(?:本户|本账户|本卡|该账户|该户|本次查询)?的?(?:全部|所有)的?{_LISTED_THING}+"
    rf"|(?:以上|本页|本表)?(?:{_LISTED_THING}|报表|对账单|账单|清单|查询|打印)*(?:到此|至此|已|全部)?(?:完|完毕|结束|终)"
    rf"|(?:以上)?{_LISTED_THING}*(?:到此|至此)为止|(?:以下)?(?:无|没有)(?:更多|其他|其它)的?{_LISTED_THING}+")
_NAME_CHAR = r"(?:(?![存取转入出付收款还为是由自从向给在的对方他其被已均系账户贷借代工资息费汇漏缺错误少多未没无不非补重退冲撤废消失败停另附余尚待疑假伪异条见续下以上])[\u4e00-\u9fff])"
_BANK_NAME = re.compile(rf"{_NAME_CHAR}{{2,10}}(?:银行|信用社|信用联社|信用合作联社)(?:股份有限公司|有限责任公司|有限公司)?(?:{_NAME_CHAR}{{1,12}}(?:分行|支行|营业部|分理处))*")
_DOCUMENT_NAME = re.compile(r"(?:个人|单位|企业|对公|活期|账户|客户|银行|历史|交易|存款)*(?:明细|流水|对账单|清单|账单)(?:单|表|清单)?")


def closing_line(row):
    """Whether a line, words in its first cell alone, states the end of the table or is a bare bank or document name."""
    if not row or not row[0].strip() or any(cell.strip() for cell in row[1:]):
        return False
    text = plain(row[0]).strip("-=*#_~—–.。,;:!|")
    return any(form.fullmatch(text) for form in (_STATED_END, _BANK_NAME, _DOCUMENT_NAME))


# What a bank answers to the query itself: that there is nobody, or nothing, to list.
_ASKED = r"(?:客户|账户|帐户|账号|帐号|卡号|户名|证件号码?|证件|时间段|时段|区间|期间|查询条件|条件|系统|交易|流水|明细|记录|数据|信息|资料|开户|结果|金融|名下|人|户)"
_QUERY_ANSWER = re.compile(
    rf"(?:(?:主机|系统|银行|本行|我行|反馈|查询|结果|说明|备注|返回|信息|原因)*[:])?(?:查询)?(?:成功|完成)?[,.。]?"
    rf"(?:(?:在|经查|根据)?[,]?(?:该|此|本|您|所查|查询|所选)?{_ASKED}*(?:内|下|中|的)?[,]?)"
    rf"(?:无|没有|不存在|查无|未查到|未查询到|未查询|未找到|没有查到|没有查询到|没有找到|未在(?:我|本)行开户|未开户)"
    rf"(?:此|该|相关|符合|对应|任何|满足|的|可反馈)*{_ASKED}*(?:发生|存在)?[.。!]?"
    r"|no(?:such)?(?:customer|account|client|card|transactions?|records?|details?|data|results?)(?:is|are|was|were)?(?:found|exists?)?[.!]?"
    r"|(?:customer|account|client|card|records?|data|details?)(?:is|are|does|do)?not(?:found|exists?)[.!]?", re.I)


def query_answer(cells):
    """Whether each text says only that the bank found nobody or nothing to list (无此客户, 未查到交易明细)."""
    return bool(cells) and all(len(text := plain(cell).replace("，", ",")) <= 40 and _QUERY_ANSWER.fullmatch(text) for cell in cells)


def kept_remarks():
    """Whether a record keeps the text of the remark columns beside a bank's declared summary (flow_remarks)."""
    fixed = _FIXED.get()  # A dedicated bank profile pauses the rest (bank_remark_extensions).
    return VERSION >= 39 and (_since(39) or fixed is True or type(fixed) is int and fixed >= 39)


def pinyin_headings():
    """Whether a heading written in pinyin is read (table_pinyin_headings)."""
    return VERSION >= 39 and _since(39)


def other_clocks():
    """Whether a full time beside a payment's day is read where the table proves it, and named where not (table_other_clocks)."""
    return VERSION >= 39 and _since(39)


def listed_notes():
    """Whether a line without a payment closes on listed wording only, and then anywhere in the table."""
    return VERSION >= 39 and _since(39)


# A row written like a transaction is a total only when its summary says
# 合计, 小计 or 本页合计 outright (the maintainer's X23 ruling); 总计 and 累计
# rows with a time stay transactions.
# A timed 总计 or 累计 stays a transaction (X23 ruling).
_ROW_TOTAL_WORDS = ("本页合计", "本页小计", "合计", "小计")
_TOTAL_CELL = re.compile("(?:" + "|".join(sorted(_ROW_TOTAL_WORDS, key=len, reverse=True)) + r")(?:金额)?:?")
TOTAL_ROW_TEXT = "合计行，未计入：{heading}写明「{word}」，金额等于本页收付为「{side}」的各行之和（{amounts}）"


# F82: a total named by what it closes or by its side (收入合计, 本月合计, 合计收入, 本年累计).
_TOTAL_SCOPE = "本页|本日|当日|每日|本月|当月|本季|本期|当期|本年|当年|年度|全年|全部|以上|上述|整表|本表|账户|人民币|日|月|季|年"
_TOTAL_SIDE = ("收入|支出|借方|贷方|收方|付方|收款|付款|收付|收支|借贷|存入|支取|存款|取款|转入|转出|流入|流出|进账|出账|交易|"
               "发生额?|金额|笔数")
_STATED_TOTAL = re.compile(rf"(?:{_TOTAL_SCOPE})*(?:{_TOTAL_SIDE})*(?:合计|小计|总计|累计)(?:{_TOTAL_SIDE})*"
                           r"(?:\((?:元|人民币|人民币元|收入|支出|借方|贷方)\))?(?:共?\d{1,9}笔)?:?")


# F87: what a total may write beside its word: the year, month, day, quarter or page it closes, how many
# rows and how much, and its currency. What is left must name nothing but the kinds of totals above
# (7月收入合计), so 7月份货款合计 and 张三7月合计 are no totals.
_ORDINAL = r"(?:\d{1,2}|[一二三四五六七八九十]{1,3})"
_COUNTED = r"(?:\d{1,9}|[一二两三四五六七八九十百千]{1,7})"
_TOTAL_PERIOD = re.compile(
    r"(?<!\d)(?:19|20)\d{2}(?:(?P<mark>[-/.]?)(?:1[0-2]|0?[1-9])(?:(?P=mark)(?:3[01]|[12]\d|0?[1-9]))?)?(?![\d年])"
    r"|(?:(?:19|20)?\d{2}|[〇零一二三四五六七八九]{2,4})年度?"
    rf"|{_ORDINAL}(?:[-~至到]{_ORDINAL})?月份?|{_ORDINAL}[日号]"
    rf"|第?{_ORDINAL}周|第?[1-4一二三四]季度?|[上下]半[年月]|[上中下]旬|[承过]?[上去今前次][年月季期页]|[本每上]?周|每[月季年页]"
    r"|[全整][月季期页]|[月季]度|期[初末间内]|目前|本?对?账单"
    rf"|[第共]?{_COUNTED}(?:/\d{{1,5}})?页|\d{{1,2}}:\d{{2}}(?::\d{{2}})?|共?{_COUNTED}笔|(?<=笔数):?\d{{1,9}}"
    r"|¥?\d[\d,]{0,20}(?:\.\d{1,2}元?|元)|\((?:元|人民币元)\)|(?i:cny|rmb)|(?<=[合小总累共]计)[数额]"
    r"|截[至止]|[自从至到止底末前初今]|[-~\u2013\u2014\u2500*=()\[\]【】:,;]")
_TOTAL_WORD = re.compile("合计|小计|总计|累计|共计")
_TOTAL_KINDS = re.compile(f"(?:{_TOTAL_SCOPE}|{_TOTAL_SIDE})*")
_TRADITIONAL = str.maketrans("計總頁貸轉帳", "计总页贷转账")


def _total_text(text):
    text = plain(text)
    return text.translate(_TRADITIONAL) if dated_totals() else text


def _states_dated_total(text):
    kinds, words = _TOTAL_WORD.subn("", _TOTAL_PERIOD.sub("", text))
    return words > 0 and bool(_TOTAL_KINDS.fullmatch(kinds))


def total_cell(text):
    """Whether a cell (a summary) says nothing but 合计, 小计 or 本页合计 (合计：, 本页合计金额).

    Since F82 also a total named by its side or period (收入合计, 本月累计), since F87
    by the date or page it closes (7月份合计, 2026年7月累计, 第1页小计); a plain timed
    总计 or 累计 stays apart (running_total_cell).
    """
    if "计" not in text and "計" not in text:
        return False
    text = _total_text(text)
    if _TOTAL_CELL.fullmatch(text):
        return True
    if not stated_totals_and_parties() or _RUNNING_TOTAL_CELL.fullmatch(text):
        return False
    return (len(text) <= 40 and bool(_STATED_TOTAL.fullmatch(text))
            or dated_totals() and len(text) <= 60 and _states_dated_total(text))


_KIND_TOTAL = re.compile(r".{1,40}(?:合计|小计|总计|累计|共计)(?:金额|[数额])?(?:共?\d{1,9}笔|\(共?\d{1,9}笔\))?(?::?¥?\d[\d,]*(?:\.\d{1,2})?元?)?:?")


def kind_total_cell(text):
    """Whether a cell ends in a total word behind words that name something else (转账合计, 7月份货款合计) (F90)."""
    if "计" not in text and "計" not in text:
        return False
    text = _total_text(text)
    return bool(_KIND_TOTAL.fullmatch(text)) and not total_cell(text) and not _RUNNING_TOTAL_CELL.fullmatch(text)


def plain_total_cell(text):
    """Whether a cell says only 合计, 小计 or 本页合计, as before F82."""
    if type(text) is str and "计" not in text and "計" not in text:
        return False
    return bool(_TOTAL_CELL.fullmatch(_total_text(text)))


_RUNNING_TOTAL_CELL = re.compile(r"(?:总计|累计)(?:金额)?:?")


def running_total_cell(text):
    """Whether a cell says nothing but 总计 or 累计 (累计：, 总计金额).

    With a time such a row is a payment (X23); a later total may include it or leave it out (F75).
    """
    if type(text) is str and "计" not in text and "計" not in text:
        return False
    return bool(_RUNNING_TOTAL_CELL.fullmatch(_total_text(text)))


# A side of a posting, named in a cell above the heading: that cell may be the upper level of the heading.
_SIDE_WORD = re.compile(r"对方|对手|对端|本方|我方|本端|双方|第三方|关联|收方|付方|收款|付款|汇款|转入|转出|汇入|汇出|受益|商户|户主|单位")
# The other side alone: a note may name the own side (本方账号：…) or a unit (单位：元), never this one.
_OTHER_SIDE_WORD = re.compile("|".join(word for word in _SIDE_WORD.pattern.split("|")
                                       if word not in ("本方", "我方", "本端", "单位")) + "|往来|他行")
# A note listing column names (账号、户名) heads those columns.
_LISTED_COLUMNS = re.compile(r"[:：].*(?:[账帐卡]号|[账帐]户|户名|姓名|名称)\s*(?:$|[、,，/和及])")
_TITLE = re.compile(r"(?=\S*(?:交易|流水|收支|往来明细|对[账帐]|报表))\S*(?:明细|流水|清单|对[账帐]单|报表)(?:表|单)?(?:[(（].*[)）])?")
_NOTE = re.compile(r"[^:：]+[:：]\s*\S.*|\S*说明")


def names_side(text):
    """Whether a cell above a heading names one side of the payments (对方, 本方信息, 交易对象)."""
    return bool(_SIDE_WORD.search(text) or re.search("交易对象|往来", text))


def _spaced_title(text):
    """A title that parts the bank's name from its last word by a space (云岭村镇银行 账户交易明细, v25). What writes a
    day with its clock, a sum or a long number behind such a space is a cell of a payment."""
    if not expanded_headings() or len(text) > 60 or re.search(r"\d:\d|\d[.,]\d|\d{5}", text):
        return False
    *names, last = text.split()
    return bool(names and (_TITLE.fullmatch(last) or re.fullmatch(r"(?:账户|资金)明细[表单]?", last)))


def title_or_note(text):
    """Whether a cell above a heading can only be the table's title or a note. Any other words may be the
    heading's upper level, which says whose the columns below it are, so they are never taken for a title."""
    text = unicodedata.normalize("NFKC", text).strip()
    return bool(_NOTE.fullmatch(text) and not _OTHER_SIDE_WORD.search(text) and not _LISTED_COLUMNS.search(text)
                or (_TITLE.fullmatch(text) or _spaced_title(text)) and not _SIDE_WORD.search(text))
