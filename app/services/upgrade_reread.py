"""Re-read registered originals after an interpretation upgrade (maintainer decision P5).

When a release changes how a registered original is read, it bumps
``REREAD_GENERATION``. After the start's interrupted-import recovery (F45), a
low-priority background worker re-reads, case by case, every retained
original whose import used an older generation: the earlier operation is
withdrawn and the original committed again under the current reading, in one
transaction with a snapshot of the case's previous revision. Rows are compared
by original-row identity (original digest, member, physical row). The previous
revision can be inspected and restored exactly by one click while the case has
not been written since. Originals and receipts are never changed. See
docs/import-lifecycle.md「升级后自动重读」.
"""
import datetime as dt
import contextlib
import hashlib
import json
from pathlib import Path
import re
import shutil
import threading
import time
import uuid

import duckdb

from .. import analysis_snapshot, case_derivation, db, diagnostics, foreground, import_progress
from . import tracing
from .cases import ServiceError

# The interpretation generation. Every change to how a registered original is
# read (parser, profile or interpretation rule) bumps it by one and adds a line
# here saying what it changed; old cases are then re-read once at start.
#   0  re-reading introduced (F44); nothing to re-read yet.
#   1  table structure reading table-structure-reading-v1 (T1: F2, F3, F5, F19,
#      F21, F25, F27, F48, F51): headers, footers, own accounts above the
#      header, split movement columns, joined part rows, auxiliary sheets.
#   2  cell reading cell-reading-v7 (amounts, currencies, time spellings,
#      formula results, joined summaries; #165) and the duplicate reading
#      posting-identity-v6 recorded with each table and archive source (S1:
#      ruling D3, B1 number members and unnamed cells, unknown registered
#      numbers held). Sources whose posting_identity is below 4 or missing
#      (the former sources H1 names) are read again here.
#   3  amount-sign reading amount-sign-reading-v2 (S0, #170: signed amounts,
#      direction words and reversal marks of own ledgers), merged after F44,
#      recorded by the table and archive profiles that read own ledgers.
#   4  duplicate reading posting-identity-v7 (F77, H1 of the review of
#      97af85f): a placeholder in the mapped transaction number column (- — /
#      \ N/A No. 无 空 null) states no number, in the duplicate decision, the
#      overlap guard and the same-side analysis alike.
#   5  the T3 and S2b readings (merged after S1): table structure reading
#      table-structure-reading-v2 (F75: totals, joined rows, repeated
#      headers), amount-sign reading amount-sign-reading-v3 (the shared
#      balance chain), the balance reading balance-reading-v1, the balance
#      meaning balance-meaning-v3, the long-number reading
#      xlsx-long-number-reading-v1 (F12) and the table decoding a family table
#      records (F74). Sources recorded before them are read again here.
#      The duplicate decisions of 2026-12-10 (review of ec995dc, medium 1:
#      two members of one archive or directory meet as two uploads do; two
#      exports stating the same real transaction number, apart only in text,
#      hold the later row across uploads too) are rules of the same duplicate
#      reading v7 and ride on this generation.
#   6  the same-class identity reading identity-column-complement-v1 (I1,
#      ruling of 2026-12-10): own account and card columns of one class
#      (本方, 本端, 交易, 查询, bare 账号/卡号) read row by row by tier, the
#      uniform bank query-feedback families included. Recorded only where a
#      header has a column it reads otherwise; sources imported before this
#      generation are read again here.
#   7  the same-ledger repeat reading same-ledger-repeat-v1 (I7, ruling of
#      2026-12-10): rows of one own ledger at one moment, equal in every
#      original cell and mapped fact, whose balance covers one posting only (one
#      closing solution), are written as duplicates of the kept row. Recorded
#      only where it wrote such a row; sources imported before this
#      generation are read again here.
#   8  unit-statement-reading-v1 (R1): distinguish narrative remarks from
#      claims of monetary scale and scope in tables and archive members.
#   9  currency interpretation 7: preserve the currency value of an account
#      block aligned with a ledger's time and amount columns.
#  10  table-structure-reading-v3: verify additional literal direction and
#      own/counterparty identity headings against their region's transaction rows.
#  11  same-ledger-repeat-v2: require strictly ordered original time
#      intervals for opening, closing and interior balance witnesses.
#  12  table-structure-reading-v4: keep query subjects distinct from proven
#      holders and locate new name roles independently in each ledger region.
#  13  short-tab-prefix-v1: register only intact own-ledger rows before
#      an incomplete final TAB record, leaving its actual cells unassigned.
#  14  Standalone bank auxiliary CSVs: retain original cells without
#      turning customer, account and request metadata into transfers.
#  15  Recognize equipment inspections, bank fee labels and balance
#      disclaimers within transaction notes, retaining competing scale claims.
#  16  Standalone auxiliary CSV registrations record the duplicate policy
#      only. They have no financial cell or unit-statement reading.
#  17  Same-class identity v2: project account and card evidence by kind.
#      Editing another field no longer turns an inferred card into an account.
#  18  table-structure-reading-v5: read the complete summary description
#      heading on ordinary statements, preserving earlier source readings.
#  19  posting-identity-v8: F75 duplicates keep the supported posting's
#      facts and record the newly read fields separately on their source.
#  20  posting-identity-v9: compare alternative summary readings and
#      recover a retained transaction code omitted by earlier versions.
#  21  same-ledger-repeat-v3: compact transaction clocks matching the
#      stored instant can prove seconds in a ledger balance check.
#  22  table-structure-reading-v6 (F78, user ruling of 2026-12-16): further
#      own account and card headings and own role words; joined account/card
#      columns read value by value (card by check digit, else account; masks,
#      scientific numbers, placeholders and digit-less values key no row); a
#      placeholder read as blank for keys (counterparty.is_placeholder); an
#      endpoint whose account cell is blank or a placeholder keyed by its
#      card (P1); blank own cells the balance chain carries filled (S8); each
#      row's identity cells registered (import_identity_cells); one plainly
#      labelled account and one plainly labelled card stated in full above
#      the header are the owner's account and its card (H1); a bank's query
#      feedback without query annotations is told by its branch and voucher
#      fields beside a query account and read by the same-class reading.
#  23  cancellation-reference-v2: a placeholder transaction number ("-",
#      N/A, 无 ...; import_posting_overlap.is_placeholder) is no reference, so it
#      no longer pairs a strict cancellation; such a row reads as having no
#      number (trade_no_basis "none", an empty trade_no) in every reference role.
#      posting-identity-v10: "nan" alone is such a placeholder too. Also covers
#      the two readings added to generation 22 after it reached main (the
#      account and card above the header; a bank's query feedback).
#  24  table-structure-reading-v7 (F79): a split income or expense heading
#      with a suffix of its own side (借方发生额_取, 贷方发生额_存) is that column.
#  25  table-structure-reading-v8 (F80): a counterparty account written as the
#      row's own account names no counterparty; the row is no longer its own payer and payee.
#  26  amount-sign-reading-v4: a negative beside a written flag is read by its
#      balances and its own ledger's usage, and an own ledger whose flags all
#      stand against its balances by the balances.
#  27  amount-sign-reading-v5: a row is a reversal where its summary, remark,
#      kind or mark column says 冲正, 撤销, 冲销 or 抹账 and nowhere else; rows
#      left out for one number, a minus or their balances count again, and so
#      do remittances returned (退汇).
#  28  table-structure-reading-v9 (F81): the own number stated above the header
#      is read whole (written in groups, beside a name, with a currency); a part
#      of a number, or one of several, is never registered as the own account.
#  29  posting-statement-reading-v2: a transaction's summary, remark or purpose
#      no longer withholds it, another row or the table (R and digits inside a
#      number were read as a row of the table), and a number written so above
#      the header or in a footnote no longer withholds the table.
#  30  unit-statement-reading-v3: no
#      wording in a remark, summary or name of a transaction row sets the unit of an
#      amount or holds the row or the table; headings, amount, unit and currency cells
#      and text outside the transactions do.
#      A currency cell written CN is CNY where its column writes CNY too and
#      nothing else.
#      table-structure-reading-v10 (F82): a row that states a total (收入合计,
#      本页合计 ...) and moves no balance is not counted, a dated one included;
#      a two-row header whose upper cell names a party (对方信息, 本方信息) gives
#      the plain 账号, 户名 and 开户行 below it to that party.
#      Newest first, a total is told from a payment by the balances also where
#      every flag of its ledger stands against them; one above every posting is held.
#      F83: 记账日, 本次发生额, 往来单位简称 ... are read where nothing else names the item.
#  31  taken by a change that enters main before this one.
#  32  amount-sign-reading-v6: money that came back in a row writing the payment's
#      own flag counts as it moved, where the balances of its ledger prove it.
#  33  posting-identity-v11: a row whose number cells cannot be compared is one more
#      print of a registered posting when own account, written second, amount,
#      direction and balance after it are the same and either side has one such row
#      (31 and 32 belong to changes under way beside this one).
#  34  amount-sign-reading-v7, posting-statement-reading-v3: a cell of a transaction
#      gives its own row's value in its own column and states nothing of the table
#      (currency, unit, sign, receipt, posting); only a status or outcome column
#      withholds its row, and only by a failure it records that no other one of its row
#      contradicts with a success (the balances settle those); a refund counts, a
#      reversal without its original counts, a hold is told by the balances.
#  35  table-structure-reading-v12 (F84,
#      user ruling of 2026-12-24): a heading says what its column holds and no
#      cell changes that. Two columns of one name, bank or posting number that
#      differ no longer withhold the row: the closest heading is read and both
#      cells stay. 无, NULL, N/A, - and / are blank cells in status, flag,
#      currency and amount columns; - is a flag only where the column writes +
#      too. A two-ended row with one side blank counts with that side blank.
#      amount-sign-reading-v9: a written flag the balances contradict counts as
#      written, with a question, unless they prove money held; an income or
#      expense column says its own direction; 存款 in a direction column is money
#      received. F85: how an account is written (blank, a name, masked, all
#      zeros, two own or two other columns that differ) never withholds a row
#      whose amount, direction and own account or card are read, and no cell
#      chooses the reading of a table; registered bank layouts included. A query
#      account or card is the own one whatever merchant or terminal number its row
#      writes, and a payer or payee cell left blank or written otherwise beside the
#      ledger's own heading withholds nothing.
#      posting-identity-v12: two rows that both write a transaction number, or a
#      balance after the posting, and write them differently are two postings.
#      A row whose status columns write both a success and a failure is told by its balances,
#      and counts with a question where they cannot tell.
#  36  region readings settled at upload (decisions/import_readings.py): units, day orders and heading rows the
#      whole table bears out; a table lacking only its time or its amount keeps its heading row, so that
#      column can be asked of the models and chosen by the user. One whose heading row was not found is read again.
#      table-structure-reading-v11: freeze, feedback and rights material whose lines have another number
#      of cells than their header is auxiliary, up to the first line that may be another table's.
#      The other party's account under a heading of no known meaning (往来单位代码) is told by the heading
#      and the values together; one query-account column with no other account is the own one. A row of amount 0
#      whose balance is proved not to move is settled without its direction or status.
#      A broken posting's remark holds no table; (人民币) or (CNY) in a heading names a currency, no unit.
#      A blank unit cell is yuan where its column writes nothing or yuan, and waits where it writes another unit.
#      In a column that asks 是否成功 and writes 1 or 01 for a success, 2 or 02 records none
#      (amount-sign-reading-v10): the row is not counted unless the balances show that it
#      moved money. Where no such code stands, only a balance that repeats the one before
#      it leaves the row out.
#      A later header's 单位 column reads alike in an archive, a folder and a file of its own.
#  46  amount-sign-reading-v11: 冲账 is paired with the payment its balance or its
#      number proves; of one day a reversal pairs with the one payment its balance
#      returns past though the two name the party differently. (37 to 45 are taken by
#      changes that enter main beside this one.)
#  47  amount-sign-reading-v12: an account whose every row writes one same flag while its balances rise and fall
#      is read by the balances that prove a row; its other rows count as written, with a question.
#  48  table-structure-reading-v13. F87: a total that names the date or page it closes, or how many rows and
#      how much (7月份合计, 第1页小计, 合计(3笔)), is read as 合计 is, also in a name
#      column. F88: own account and card columns blank in every transaction row are
#      read as no such column, so the account stated above the header or in the file
#      or sheet name is every row's own.
#      An own account in a cell merged down is every row's of the merge. F89: of statements one below the other
#      each takes the account its own first lines state. F90: a total that names a kind (转账合计) is one by the balance and the sum.
#  49  amount-sign-reading-v13: a row that writes no direction, among rows of one
#      moment printed the other way round, moves as the balances of its whole
#      ledger prove; a written zero without a direction is a zero, not a question;
#      money that came back right beside a reversal of the same amount is read too.
#      A minus no balance reads is a card's repayment where the table prints them
#      so, or money back from a like row before it; it is no refused reversal.
#  50  a reversal or a 冲账 left alone in its file, both rows of a pair, and a row recorded as not
#      successful keep their posting (reversal_posting), which the case-wide pairing reads (case_reversals).
#  51  amount-sign-reading-v14: a flag of several parts (借-人民币, C-贷-CNY, 贷-冲正) states the direction, the
#      currency and the reversal it writes out; one with a part of no known meaning is left to the balances.
#  52  pdf-v1 in archives and directories: a text PDF member is read as its
#      tables and held to its pages like the same file alone; it was only kept.
#  53  pdf-v2: where a PDF's balances break and close again, the stretches on
#      either side count; the whole original waited before.
#  54  a liability book whose title names it a credit card's bill says so on its records
#      (source_book_named_by); no direction, amount or count changes in the reading.
#  55  amount-sign-reading-v15: a 冲正 whose original the table says failed counts nowhere, tied to it by a number or a
#      balance, and counts and is marked where neither tells; it takes back no payment where a row that failed, or
#      whose status leaves it open, may be its original, nor where its number or the one its text names is another
#      row's. A table that writes payer and payee pairs its 冲正 as well. 出 beside a minus counted as paid is marked
#      where the ledger writes as many payments without one or paid the same amount.
#  56  A row whose income and expense stand in two columns keeps the own card written beside
#      its own account (source_ledger.OWN_CARD_FIELD), which its case then reads on that account.
#      A number with a character no reader sees keeps its typed evidence (evidence_resolution.number_text).
#  57  table-structure-reading-v14 (ruling of 2026-12-24): a row whose currency cell nobody can read (01, 本外币)
#      counts, its currency open as written; another currency column or the money heading of the row names it.
#      A card written whole beside a masked account names the party, own or other.
#      摘要名称 and 文字摘要 are summary columns.
#  58  unit-statement-reading-v4: the currency the lines above and below the
#      transactions state is read however its label is spaced (币　种：美元) or
#      written beside the own number (账号：6222… USD). A blank currency cell is
#      that currency, one that names another is held; a currency named without
#      saying whose it is holds the rows and asks (currency_question); a table without
#      a currency column counts its rows in no currency and asks once.
#      table-structure-reading-v15 (F86): a last record whose blank tail was cut no longer
#      leaves the whole table out; 客户帐号 and alike are the own account beside split
#      amounts too; 对方交易账号 names the counterparty, 对方记账账号 where that is blank;
#      a time written to the minute and to the second counts by the latter.
#      F91: 原币金额 is the amount where no other
#      heading speaks of money; 2020-01-02-03.04.05.123456 is read; the currency
#      code 001 is CNY cell by cell, proved by an equal yuan amount, and an open
#      currency where one denies it; a status I or A nowhere explained counts as blank;
#      a flag I or O is in or out, or what the balances prove; a day that reads counts
#      where its clock does not (20240105., 5).
#      A counterparty number named twice in one heading, or as the payee or payer
#      beside an own account, is the counterparty's.
#      F92: a currency column beside 原币金额 is the currency of 原币金额. Another
#      amount of the row that differs from it is read in the account's currency
#      where the balances move by it, and otherwise 原币金额 is taken with its currency.
#      F93: 业务日期时间, 账面数额, 存入数额 / 取出数额 ... are read as time and amounts where
#      nothing else in the row names the item; a ledger whose time or amount is headed in
#      words no rule knows is shown with that column open instead of not at all, and counts
#      nothing until it is decided; an original the reading before could read is read alike.
#  59  posting-identity-v14: rows are compared by their original cells first. An account listed once for
#      each of its cards or holder names, rows listed again anywhere in the file and a copy read with one
#      more column count once; where every copy was held one of them counts.
#  60  amount-sign-reading-v16: a direction that nothing but the sign of an amount tells counts with a question,
#      one for the whole table where neither its balances nor its classes show what a sign means.
#      出 beside a minus that nothing explains counts with a question; so does a card's bill its words alone explain.
#      Balances close over a block printed again once, and 出 -x alike in every cell moves one way.
#  61  amount-sign-reading-v17: a row whose table heads its balance otherwise than a running balance says so (source_balance_aside), so that
#      each table of an archive or a workbook is asked for its own; no direction, amount or count changes in the reading.
#  62  amount-sign-reading-v18: a row printed again is known by its cells and its balance, however far it stands from
#      its first print, and balances close over it once. Two alike of one second printed against their order close too.
#  63  amount-sign-reading-v19: a direction column that writes the two words of one pair and nothing else (来 / 去) says in and out;
#      two words no rule knows mean what the balances of their whole table allow.
#  64  table-structure-reading-v16: a balance whose heading names it by itself (本次余额) is read where nothing else
#      of the row names one.
#  65  posting-identity-v15: rows of one account that differ only by their card count once where their number and the
#      balance after the posting prove one, else each, with a question; an export that a wrong or shared number
#      parted from the registered posting follows it, and stands for it once that is withdrawn. A number's cell without
#      a digit, whatever its word, or of zeros alone states no number.
#  67  table-structure-reading-v17: a file with a time, a direction and a balance whose own account no heading names
#      keeps its columns open to a choice instead of being kept as a source only (table-v175). 66 was never used.
#  68  table-structure-reading-v18: 原币类型 is read as the currency of 原币金额 where that is the only sum; a chosen 原币
#      column without a stated currency is yuan.
#  69  table-structure-reading-v19: a table without a transaction time whose column of days has a heading without a word
#      for a day (DONGZHANGSJ) keeps its columns open to a choice instead of being an unknown table. A posting day the user names beside
#      a clock column the user names is the day of that clock.
#  70  a row whose direction its original leaves open writes its amount, currency, time and account beside the question
#      (row_direction_open), so that it is listed with them and can be given a direction; no other row reads otherwise.
#  71  amount-sign-reading-v20: a short book beside a book of its table whose flags the balances prove reversed is read
#      the same way where its own balances say so and no book of the table proves its flags right.
#      table-structure-reading-v20: 对方账号卡号 is the counterparty's number, as 对方账卡号 is, and a table of one record
#      that lost no more than the cell of its note is read.
#  74  amount-sign-reading-v21: 进 with a minus in a ledger without a balance counts as a repayment only where three
#      of these rows repay runs of earlier payments to the cent; a row without a direction right after the first row of
#      its ledger takes the direction its balances give.
#  75  the rows of a RAR or a 7z are compared for repeats, in the file and with the rest of the case, as those of a ZIP;
#      before, each of them counted, however often it was printed. posting-identity-v16: one balance after two rows of
#      one file, account, second, amount and side with one other party or one log number is one payment.
#  76  amount-sign-reading-v22: money that came back later than two minutes, or among several returns of its amount,
#      moves as the balances of a complete ledger show; a flag the balances contradict without that proof is asked
#      about.
#  77  a copy of a payment also keeps the other party it writes itself (import_reprints.PARTY, counterparty_copies), so that
#      the party can be named from any copy that stands; no direction, amount or count changes.
#      amount-sign-reading-v23: a likely return in a ledger that passes receipts on in halves, or with a failed query
#      printed before it, counts as the balances say and asks; a line that only says a query found nothing hides no
#      payment; many rows of one flag that the balances of a ledger deny (fee refunds booked 出) move as the balances
#      say. One payment two files print both ways counts once, by the file whose balances show how it moved.
#      table-structure-reading-v21: the literal \N a database export writes for an empty field is a blank cell: no own
#      account, party, number, currency or status.
#      The heading of a table that names a time and an account and no money is no record of its own; before, it waited as
#      one more unread row.
#      A written reversal that names a number no row bears takes back the payment directly before it by the clock, of
#      the same party and with the balance returned exactly, not the one nearest on the page; none without a number where
#      the balances do not close; a payment to the party it names is asked about where it took back one that names nobody.
#      posting-identity-v17: one transaction number and one balance of one complete own account are one payment under
#      two cards with two holder names of one file as well; formerly each row counted without a question.
#      table-structure-reading-v22: a number column that only counts the rows of its table (1, 2, 3 …) is a row number,
#      whatever it is headed: two exports that number their own rows print one posting under two such numbers.
#      A number's cell without a digit is blank in every comparison.
#      What one table lists under two numbers is counted by its counterparties (ledger-identity-v5,
#      same-side-pending-v17): no original is read otherwise, and cases kept from before are counted again.
#      A waiting row that its table prints a second time names the row of its first print (row_direction_open.again),
#      and the list of waiting payments shows it once.
#  78  amount-sign-reading-v24: a payment its bank prints below its reversal within one second is taken back where the
#      balances of that second put it first; formerly both counted. A reversal or payment printed again goes out with
#      its pair; formerly the second print counted. Of several equal payments of one day the one a reversal may as well
#      take back carries a question.
#      table-structure-reading-v23: a table that quotes every cell and holds a bare quotation mark inside one ("abc"de") is
#      read; before, the file or the member of an archive was refused whole. A line whose cells cannot be told waits alone.
#  79  amount-sign-reading-v25: a payment and its reversal in a second of more than six rows leave the count where the
#      balances put the payment first; formerly both counted. A payment of the reversal's own second is taken before one
#      hours earlier, and an equal payment of another day of the week carries the question which of them came back.
#      No reversal takes back another print of itself: a payment and its reversal printed twice in one second leave whole.
#      A pair stays where the row after the second runs on from the balance that only the payment left.
#      A reversal that the balances prove moved money takes its payment back also where the page prints a row with the
#      same balance above it; formerly both counted.
#  80  posting-identity-v18: an account that its table lists whole more than once counts once also where its times and
#      balances disagree; formerly a few of the repeated rows counted twice and were asked.
#  81  amount-sign-reading-v26: a written reversal and its payment leave the count where the two write their party
#      otherwise, if the balance returns exactly to what stood before the payment and every row between belongs to a
#      pair that cancels out, or if both bear one issued number and what they write may be one party; formerly both
#      counted. A row printed twice beside a reversal, or one missing before it, no longer turns the way it moved.
#  83  posting-identity-v20: a payment made again under one number after its return at the same written time counts
#      twice where the balance the next moment starts from needs both; formerly the second was read as a reprint.
#      (82, posting-identity-v19, was a candidate that did not join.)
#  85  amount-sign-reading-v27: a payment that came back within ten minutes in a row writing 出 again, a stretch with both
#      words exchanged and several returns in a row count as the balances say; formerly as written, with a question.
#  86  amount-sign-reading-v28: such a return counts as the balances say, with its question, where the payment is made again
#      after it; formerly as written, with a question.
#      (87 was not used: 88 holds the readings of PR 873 and PR 876.)
#  88  table-structure-reading-v24, import-balance-proof-v3: 存入金额 beside 转出金额, and every other pair in which one
#      heading names money in and one money out, are both read; formerly the rows of one side were passed over as zero
#      amounts. The reread adds the missing side by itself where every row counted before stays exactly as it was
#      (_adds_the_other_side); otherwise the original is listed as lacking a side (ONE_SIDE). A zero beside money
#      nobody has read waits, and so does one whose balance moves by a figure beside it, a fee included. D beside J
#      is 贷 and J 借, and all their rows wait where a balance says otherwise; formerly D counted as money out. Balances alone no longer make a column the amount where
#      its heading or its table leaves room for a principal or a total.
#      table-structure-reading-v25: a clock written 093005000, 93005.0, 09：30：05 or as a part of the day is read where
#      its column proves it, and any other counts its row by the day; so does a clock without a date beside a posting
#      date, formerly held. 账号 is the own account beside 主账号, a number beside a name in the account columns is the
#      account, and 6200990000000000001.0 is that number without its decimal: formerly an account of its own, whose
#      payments could count twice. The other party is read under more headings (对手账/卡号, 转出户名, bare 对方).
#      An original whose columns change by this waits for the user, its earlier reading still counted.
#      (89 to 95 were trials.)
#  96  Days and times are stored as an import reads them (882). Four silent import faults (907): a row wider than its
#      heading, one that only names a balance, and own accounts stated above the table.
#  98  posting-identity-v22: the rows a page prints again under its repeated header, right after they stood at the end of
#      the page before, count once where the running balance proves it, and are one question for the page where it
#      does not. Formerly they counted twice, without a question where no balance is written. (97 stands on other branches.)
#  99  table-structure-reading-v26 counts payments resembling a balance by figures alone and asks about their status.
#      A day clears that question only when all its movements fit the adjoining balances.
#      posting-identity-v24 retains repeated page rows when a refund and the following balance require them.
# 100  unit-statement-reading-v5: a yuan suffix or a separate unit line can contradict the scale of a column.
#      Re-read the original without silently replacing counted money when that would drop a posting.
# 101 and 102 were allocated to other trial readers. Do not reuse either marker.
# 103  unit-statement-reading-v6: stop at conflicting standalone amount units, including
#      a label and value in separate cells. Keep the original booking pending review.
# 104  return-interval-v1: retain a further payment when the two boundary balances prove it
#      despite an extra printing of the reversal. Do not reinterpret frozen or restored evidence.
# 105  statement-evidence-v1 checks the signed balance, reversal denial and the latest scoped unit.
# 106  statement-evidence-v2 keeps a yuan caption from filling blank per-row units
#      or closing a disputed currency. Retain v1 for replay and one-click return.
# 107  return-interval-v2 considers a competing debit with overlapping printed
#      precision even when the ledger repeats no header. V1 remains replayable.
# 108  table-structure-reading-v28, amount-sign-reading-v31 and posting-identity-v25 join
#      independent account and header evidence, multi-row direction questions, debt statements
#      and checks for competing columns without dropping the earlier reversal and unit evidence.
#      v26 and v27 were used on separate branches. A frozen version is never renamed in place.
# 109  table-structure-reading-v29 binds an adjacent, single-column amount scale
#      and excludes explicit negations from the reversal wording.
# 110  table-structure-reading-v30 retains printed hour bounds and marks clocks
#      that cannot establish a point on the booked day (source-time-roles-v3).
# 111  table-structure-reading-v31 recognizes the two named direction labels
#      and rechecks a bank-card title against the entire liability chain.
# 112  unit-statement-reading-v7 checks a change of amount scale beside a
#      currency caption before the next transfer in the same region.
# 113  table-structure-reading-v32 keeps balance-side markers separate from
#      split payments and respects a row currency beside an unlabelled note.
# 114  return-interval-v3 checks competing postings across sheets of one workbook.
#      Positive proofs remain local. Keep v1 and v2 for replay and return.
# 115  table-structure-reading-v33 keeps a failed amount in its event group
#      when an ordinary reference channel resembles a succession of currency codes.
# 116  return-interval-v4 checks both stated endpoints, book and order before
#      cancellation and retains evidence for repeated exports of either leg.
# 117  return-interval-v5 compares intervening time ranges and explicit
#      local row order. A day marker never becomes a midnight payment.
# 118  posting-identity-v26 distinguishes customers of different banks
#      using the registered account columns of each physical table.
# 119  table-structure-reading-v34 keeps role and clock precision together.
#      A separate business timestamp cannot turn a minute into a second.
# 120  unit-statement-reading-v8 retains intervening amount declarations,
#      scopes currency notes and checks the printed digits of numeric ISO codes.
# 121  return-interval-v6 checks the complete clock sequence, separate books,
#      explicit ordering and the ranges of imprecise intervening entries.
# 122  unit-statement-reading-v9 distinguishes a currency heading from
#      an intervening name or remark in its actual column.
# 123  table-structure-reading-v35 verifies gross less fees against the
#      same ledger and keeps unrelated status codes out of the decision.
# 124  posting-identity-v27 separates contradictory instruction evidence
#      from differences in supplementary customer notes.
# 125  posting-identity-v28 retains the roles of two-ended instructions even
#      beside a stated own account, a printed hour or a duplicate receipt.
#      Opposing directions use the same instant and time basis as the posting.
#      unit-statement-reading-v10 preserves names beside currency labels
#      and compares CNH as CNY. Table structure v36 preserves reported
#      cancellations, scopes questions and binds D/C keys to their column.
#      Amount sign v32 separates loan and card books, their evidence and
#      the postings covered by an answer.
# 126  Table structure v37 keeps reported success flags and opposing
#      outcomes. Together with amount sign v33 it recognizes alternate
#      reversal spellings and distinguishes fees on fixed bank layouts.
#      Preserve the ordinary reading of a supported reversal pair so an
#      independent posting can reopen it without changing either receipt.
#      Compare offset clocks by instant. Different clock bases may block a
#      pairing. A separate adjustment hint never removes a movement.
# 127  Amount sign v34 distinguishes consecutive equal balance movements
#      from an unproved offset. Retain the v33 hint in its original receipt.
#      Structure v38 keeps independent bank remarks, voucher roles and
#      the confirmed book balance column in trial parsing. Service footers
#      and currency cells of an entry no longer split an account. Keep
#      ambiguous posting serials and explicit CNY balance units intact.
# 128  Amount sign v35 defers an unsigned amount when the sign convention
#      of that currency in its region is contradicted and the book shows
#      no step. Structure v39 preserves a minute with an explicit offset,
#      and reads 交易时间戳 and its kin before the posting day beside them.
#      A dash under 业务时刻 is a clock not written: 系统时刻 beside it gives
#      no time in its place, and the payments keep their day.
#      unit-statement-reading-v11 takes no currency from the letters of a
#      customer's or a voucher's number. A column no rule knows holds no row
#      whose own currency column names its currency.
#      posting-identity-v29: a balance that stays the same while money moves
#      is no balance beside another file's. It reads like an empty column,
#      where the two files list the same payments on the days both cover.
#      A written reversal nobody could pair stays open with its payment, and
#      记账摘要 or Narration is read as the remark of the entry.
#      账户存款余额 on the first row of a book, its amount being its balance,
#      states a balance and no payment; 3月货款余额 there counts and asks.
#      Structure v39 also closes a line without a payment on listed wording only
#      (漏打一笔，见凭证 stays open), and takes 0.00 without a time, an account
#      or a balance for no payment. Words alone below the last payment that
#      state the end (*** 以上为全部交易 ***) close the table too. A record short
#      of blank cells at its end is read wherever it stands; any other short
#      record with a time and an amount asks whether it counts.
#      or a balance for no payment. It reads known headings in pinyin, whole
#      (duifangzhanghao) or by initials (DFZH) where the cells bear them out.
#      A loan or debt table with a balance before and after each payment takes
#      the answer to its question which way it moved, and the name of a company
#      that holds the account (某小额贷款有限公司) no longer counts as a debt.
#      Amount sign v35 also counts a row as its balances say, with a question,
#      where the steps before and after it close only against its flag.
#      It reads 操作时间 beside 交易日期 where every row proves it, and names the
#      clocks that stay open.
#      A long table in an archive is read as a short one: rows already read can
#      still be looked back at (read_rows.py).
#      单位：某某公司 above a table names whose book it is, and no unit.
#      A row that prints 0 or nothing while the balance moves asks for its
#      amount (row_amounts).
#      A balance headed in pinyin (jiaoyihouyue, YE) or with a joint
#      (running_balance) proves what one headed 余额 proves.
REREAD_GENERATION = 128
# The readings each generation pins (tests/test_upgrade_reread.py): a change of
# reading without a new generation fails that test. It pins importer.SOURCE_READINGS
# (the readings a source records with itself) and the reading versions the program
# carries besides. It pins versions, not code: a change of parsing behaviour must
# bump the reading version it belongs to (docs/import-lifecycle.md).
READINGS_PINNED = {128: "67e114f58532caa3f3011792d41c919c"}


def readings_digest():
    """A digest of every versioned reading of registered originals in this program."""
    from app import importer, pdf_import, pdf_text_import, table_archive, table_contracts, table_import
    from app import source_posting_scope
    from app import pdf_tables, table_sign_declarations, table_time_formats, feedback_import, evidence_resolution, table_cancellations
    from .decisions import import_readings
    from .import_posting_overlap import POSTING_IDENTITY_VERSION
    from .imports import SOURCE_CURRENCY_INTERPRETATION_VERSION
    readings = {"profiles": sorted({*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES,
                                    *feedback_import.SUPPORTED_PROFILES, *evidence_resolution.PROFILES,
                                    pdf_import.PROFILE, pdf_text_import.PROFILE, importer.PARSER_VERSION}),
                "versions": [table_time_formats.SOURCE_TIME_POLICY, SOURCE_CURRENCY_INTERPRETATION_VERSION,
                             POSTING_IDENTITY_VERSION, table_contracts.VERSION, table_sign_declarations.VERSION,
                             table_cancellations.REFERENCE_READING, source_posting_scope.READING, import_readings.VERSION,
                             import_readings.HEADER_VERSION, import_readings.OPEN_HEADER_VERSION, import_readings.DAY_VERSION, pdf_tables.READING],
                "source_readings": {name: sorted(versions) for name, versions in importer.SOURCE_READINGS.items()},
                "current": {profile: current_readings(profile, amount_sign=True) for profile in sorted({
                    *table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES})
                    if current_readings(profile, amount_sign=True)}}
    return hashlib.sha256(json.dumps(readings, sort_keys=True).encode()).hexdigest()[:32]


def current_readings(parser_version, *, amount_sign=None):
    """The readings (importer.SOURCE_READINGS) this program records for a source of this parser profile.

    A source whose recorded readings (``import_sources.readings_json``) differ
    is read again, whatever generation its import used.

    It states the tests the write makes (table_import.source_readings): the
    structure reading for its profiles; the cell and unit-statement readings for every table and
    archive parse (table_import.parse and table_archive's parse set it); the
    duplicate reading for the profiles importer.reading_profiles names, whose
    commit always captures number members (held_rows, NUMBER_MEMBERS in the
    plan; a commit with no comparable row captures none, vacuously); the
    amount-sign reading for the profiles that read own ledgers, while new
    sessions read by it (``imports.AMOUNT_SIGN_READING``; ``amount_sign``
    overrides, as the readings digest does).
    """
    from app import importer, table_amount_sign, table_archive, table_import, table_structure_reading
    from app import unit_statement_reading
    from .import_posting_overlap import POSTING_IDENTITY_READING
    readings = {}
    if parser_version in table_import.READING_PROFILES:
        readings[table_structure_reading.RECEIPT_KEY] = table_structure_reading.POLICY
    if parser_version in importer.reading_profiles("posting_identity"):
        readings["posting_identity"] = POSTING_IDENTITY_READING
        # standalone_source_auxiliary retains physical cells via the
        # auxiliary reader. It never enters the financial table parser.
        if parser_version != table_import.STANDALONE_SOURCE_AUXILIARY_PROFILE:
            readings[table_import.CELL_READING_RECEIPT_KEY] = table_import.cell_reading_policy(table_import.CELL_READING_VERSION)
            readings[unit_statement_reading.RECEIPT_KEY] = unit_statement_reading.POLICY
    if amount_sign is None:
        from . import imports
        amount_sign = imports.AMOUNT_SIGN_READING
    if amount_sign and parser_version in table_import.SOURCE_LEDGER_PROFILES | table_import.CSV_DIRECT_ORIGINAL_PROFILES:
        # The amount-sign reading reads these profiles (table_import's
        # sign_reading); an archive records it when it read such a member.
        readings[table_amount_sign.RECEIPT_KEY] = table_amount_sign.READING
    return readings


def _data_readings():
    """Readings a source records only when its rows needed them, so a profile cannot state them
    (``current_readings``): {name: whether a recorded version is the one this program writes}.
    A recorded one is current when it names that version; its absence is current too."""
    from app import identity_complement, long_number_reading, return_interval, same_ledger_repeat, statement_evidence, table_import, table_structure_reading
    from . import trial_trace_decision
    from app import importer
    decoding = importer.SOURCE_READINGS[table_structure_reading.DECODING_KEY]
    return {table_import.BALANCE_READING_RECEIPT_KEY: lambda value: value == table_import.BALANCE_READING,
            trial_trace_decision.MEANING_READING: lambda value: value == trial_trace_decision.MEANING_EXTRACTOR,
            long_number_reading.RECEIPT_KEY: lambda value: value == long_number_reading.POLICY,
            identity_complement.RECEIPT_KEY: lambda value: value == identity_complement.POLICY,
            same_ledger_repeat.RECEIPT_KEY: lambda value: value == same_ledger_repeat.POLICY,
            return_interval.RECEIPT_KEY: lambda value: value == return_interval.POLICY,
            statement_evidence.RECEIPT_KEY: lambda value: value == statement_evidence.POLICY,
            table_structure_reading.DECODING_KEY: lambda value: value in decoding}


def read_otherwise(recorded, parser_version):
    """Whether a source with these recorded readings is read otherwise now (read again).

    Every reading the profile records (``current_readings``) must be recorded
    at its current version; a reading recorded only when the rows needed it
    (``_data_readings``: balance, balance meaning, long numbers, the
    same-class identity reading, same-ledger repeats, the table decoding of a family
    table) must name the version this program writes.
    Anything else recorded is a reading this program no longer records.
    """
    if recorded is None:
        return True
    current = current_readings(parser_version)
    if any(recorded.get(name) != version for name, version in current.items()):
        return True
    data = _data_readings()
    return any(name not in current and not (name in data and data[name](version))
               for name, version in recorded.items())


def _recorded_readings(text):
    try:
        value = json.loads(text) if text else {}
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


BLOCKED = "升级后这个案件又有新的导入或认定，不能一键退回"
UPDATED_AGAIN = "程序在重读之后又更新过，上一修订不能一键退回"
NOTHING_TO_REVERT = "当前没有可以退回的升级重读"
# User data that is not part of a revision: canvases keep their layout, main
# marks and identity notes stay as the user left them, receipts are history.
_KEPT = {"account_ids", "account_photos", "analysis_state", "canvas_drafts", "canvases", "focus_nodes", "import_sessions",
         "import_intake_entries", "import_intake_files", "import_intake_sessions",
         "main_accounts", "tracked_flows", "case_rereads"}
_SAMPLES = 100
_ROW_GROUP = 20000
_DIFF_ROWS = 65536
REREAD_BUSY = "正在自动重读升级后的原件，请稍后再预览"
# Until case packages split large tables (F61), a re-read that would take the
# case's source records past what one package member holds waits for the user:
# about 0.3 KB per record in Parquet (measured 1,000,000 records, 296 MB), so
# twice 900,000 records exceeds the 512 MiB member limit. Removed with F61.
PACKAGE_SAFE_RECORDS = 1_800_000
# Originals of one case are previewed one at a time. Their parsed plans wait in
# memory for the case's single write only up to this many records in all (about
# two of the largest originals); the others are parsed at the write, one at a
# time, each released after its own rows are written (review L3).
_PARSED_RECORDS = 500_000
# How many rows of a case are captured in one statement, a larger source apart: withdrawing one file of
# a large case captures all that were judged beside it, and their facts are joined in memory.
_CAPTURED_RECORDS = 500_000
_FOLDER = re.compile(r"[0-9a-f]{32}")
_worker = None
_running = None  # the worker thread while it drains; guarded by _worker_lock
_requeued = set()  # cases "apply" queued since the worker last looked; guarded by _worker_lock
_worker_lock = threading.Lock()


class _Unchanged(Exception):
    pass


class _Moved(Exception):
    """The case was written while its originals were being read: try again at the next start."""


def revision_root():
    return Path(db.DATA_DIR) / "revisions"


def _now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _row(case_id):
    rows = db.q_raw("select * from case_rereads where case_id=?", [case_id])
    return rows[0] if rows else None


def _unjudged(row):
    """The entries of files that stay as they were judged beside one withdrawn since (``list_unjudged``)."""
    return [item for item in json.loads((row or {}).get("review_json") or "[]") if item.get("reason") == UNJUDGED]


def _set(case_id, *, verified_sources=(), replaced_sources=(), **fields):
    current = _row(case_id) or {"case_id": case_id, "generation": 0, "declined_generation": 0, "state": "none",
                                "snapshot_dir": None, "staging_dir": None, "write_revision": None,
                                "summary_json": None, "progress_done": 0, "progress_total": 0,
                                "code_identity": None, "review_json": None}
    if "review_json" in fields and (unjudged := _unjudged(current)):
        # What a re-read lists does not end these: each stays until its own registration is gone.
        fields["review_json"] = json.dumps([*json.loads(fields["review_json"] or "[]"), *unjudged], ensure_ascii=False)
    if "review_json" in fields:
        # An omitted source is not a successful comparison. In particular, a
        # missing archive can prevent checking a *different*, readable copy.
        # A new complete loss comparison supersedes the old scope for that
        # registration. Unrelated warnings must not overwrite that comparison.
        prior = _money_reviews(current)
        pending = prior.keys() - set(verified_sources) - _money_reviews(fields).keys()
        if pending:
            # The journal is outside the snapshot. A new registration can be
            # verified while the one it replaces still needs its old review
            # if restored. Only active registrations affect money and export.
            # Preserve these entries across reads appended to that snapshot.
            snapshot = current.get("snapshot_dir")
            if snapshot and fields.get("snapshot_dir", snapshot) == snapshot:
                keep = pending
            else:
                keep = pending.intersection(replaced_sources)
                keep.update(row["source_id"] for row in db.q_raw("""select source_id from import_source_operations
                    where case_id=? and active and source_id in (select unnest(?::varchar[]))""", [case_id, sorted(pending)]))
            items = json.loads(fields["review_json"] or "[]")
            listed = {item["source_id"]: item for item in items if item["reason"] != UNJUDGED}
            for previous in json.loads(current["review_json"]):
                source = previous["source_id"]
                if source not in keep or previous["reason"] == UNJUDGED:
                    continue
                if source not in listed:
                    listed[source] = dict(previous)
                    items.append(listed[source])
                listed[source]["_affected_records"] = prior[source]
                keep.remove(source)
            fields["review_json"] = json.dumps(items, ensure_ascii=False)
    # A refused read retains the old booking. Its certainty can change even
    # when the observation rows, user choices and import receipts do not.
    changed = ("review_json" in fields and "write_revision" not in fields
               and _money_reviews(current) != _money_reviews(fields))
    current.update(fields, updated_at_utc=_now())
    columns = list(current)
    db.x(f"insert or replace into case_rereads({','.join(columns)}) values ({','.join('?' for _ in columns)})",
         [current[name] for name in columns])
    if changed:
        with same_write(case_id):
            analysis_snapshot.invalidate(case_id, refresh_source_index=False)


def _case_tables():
    rows = db.q_raw("""select c.table_name from information_schema.columns c join information_schema.tables t
        on t.table_name=c.table_name and t.table_schema=c.table_schema
        where c.column_name='case_id' and c.table_schema='main' and t.table_type='BASE TABLE' order by 1""")
    return [row["table_name"] for row in rows if row["table_name"] not in _KEPT]


_PENDING_COPY = "_replayed_earlier_reading"


def _needs_reading(request, source):
    from . import imports
    return (request.get(_PENDING_COPY) or request.get(imports.GENERATION_KEY, 0) < REREAD_GENERATION
            or read_otherwise(_recorded_readings(source["source_readings"]), source["source_parser"]))


def _supporting_copies(case_id, prior, copies):
    """Which registrations of these same bytes support a posting of a prior registration?"""
    return {row["source_id"] for row in db.q_raw("""
        select distinct source_id from flow_sources
        where case_id=? and source_id in (select unnest(?::varchar[])) and disposition in ('imported','duplicate')
          and flow_id in (select flow_id from flow_sources where case_id=?
              and source_id in (select unnest(?::varchar[])) and disposition in ('imported','duplicate'))""",
        [case_id, sorted(copies), case_id, sorted(prior)])}


def _preserve_disputes(case_id, batch_id, state):
    """Before removing the old links, attach their open questions to the same bookings on surviving copies.

    A journal number belongs to one registration. Another reading may have
    numbered the same physical row differently, or never booked it at all.
    Whether a surviving registration can be re-read is a separate question.
    """
    held = _money_reviews(state)
    if not held:
        return set()
    # A repacked archive can carry the same member at a different journal
    # offset. Neither an identical outer archive nor a session is required.
    copies = db.q_raw("""
        with dropping as (
            select distinct m.source_id,m.sha256,m.size_bytes from import_members m
            join import_source_operations o using(case_id,source_id)
            where m.case_id=? and o.active and o.batch_id=? and m.source_id in (select unnest(?::varchar[]))
              and m.sha256<>'')
        select distinct d.source_id,m.source_id import_id,s.filename from import_members m
        join dropping d on d.sha256=m.sha256 and d.size_bytes=m.size_bytes
        join import_source_operations o on o.case_id=m.case_id and o.source_id=m.source_id
        join import_sources s on s.case_id=m.case_id and s.source_id=m.source_id
        where m.case_id=? and o.active and o.batch_id<>?""", [case_id, batch_id, list(held), case_id, batch_id])
    if not copies:
        return set()
    reviews = {row["source_id"]: held[row["source_id"]] for row in copies}
    survivors = {row["import_id"]: row for row in copies}
    # Restrict the journal to links of the disputed payments first. Avoid
    # comparing all pairs of rows when many repeats share a single flow.
    # A standalone file has no archive location. Each packed copy of that
    # file can carry its posting. Between archives a repeated member needs
    # its exact path, even when other members print the same flow.
    inherited = {}
    with db.raw_rows("""
        with holds as (select unnest($prior::varchar[]) source_id, unnest($positions::bigint[][]) positions),
        specific as (select source_id,unnest(positions) record_no from holds),
        disputed as materialized (
            select source_id,source_row,flow_id from flow_sources where case_id=$cid
              and source_id in (select source_id from holds) and disposition in ('imported','duplicate')
              and (source_id in (select source_id from holds where len(positions)=0)
                   or (source_id,source_row) in (select source_id,record_no from specific))),
        links as (
            select *,true challenged from disputed union all
            select source_id,source_row,flow_id,false from flow_sources where case_id=$cid
              and source_id in (select unnest($kept::varchar[])) and disposition in ('imported','duplicate')
              and flow_id in (select flow_id from disputed)),
        members as (
            select m.source_id,m.member_path,m.sha256,m.size_bytes,
                   m.sha256=s.sha256 and m.size_bytes=s.size_bytes standalone,
                   count(*) over (partition by m.source_id,m.sha256,m.size_bytes) copies
            from import_members m join import_sources s using(case_id,source_id)
            where m.case_id=$cid and m.source_id in (select unnest($sources::varchar[])) and m.sha256<>''),
        journal as materialized (
            select r.source_id,r.record_no,r.member_path,r.source_row,m.sha256,m.size_bytes,m.copies,m.standalone,
                   f.flow_id,f.challenged,json_extract_string(r.details_json,'$.flow_sha256') facts
            from import_records r join links f on f.source_id=r.source_id and f.source_row=r.record_no
            join members m on m.source_id=r.source_id and m.member_path=r.member_path
            where r.case_id=$cid and r.source_id in (select unnest($sources::varchar[]))
              and r.disposition in ('imported','duplicate'))
        select k.source_id,k.record_no from journal k semi join journal d
          on d.challenged and k.flow_id=d.flow_id and k.sha256=d.sha256 and k.size_bytes=d.size_bytes
          and k.source_row=d.source_row and k.facts is not distinct from d.facts
          and (k.member_path=d.member_path or d.facts is not null
               and (d.standalone or k.standalone or k.copies=1 and d.copies=1))
        where not k.challenged""",
        {"cid": case_id, "prior": list(reviews), "positions": list(reviews.values()), "kept": list(survivors),
         "sources": [*reviews, *survivors]}) as rows:
        for row in rows:
            inherited.setdefault(row["source_id"], set()).add(row["record_no"])
    if not inherited:
        return set()
    # Keep the original public refusal (e.g. a trial's mapping needs review)
    # and union the private scope with any questions already on that copy.
    items = json.loads(state["review_json"])
    listed = {item["source_id"]: item for item in items if item["reason"] != UNJUDGED}
    for source, records in inherited.items():
        if held.get(source) == []:
            continue  # An older warning without row detail already covers this whole source.
        if source not in listed:
            listed[source] = _review_item(survivors[source], LOSES)
            items.append(listed[source])
        listed[source]["_affected_records"] = sorted(records.union(held.get(source, ())))
    # The enclosing withdrawal invalidates the case revision in this transaction.
    db.x("update case_rereads set review_json=? where case_id=?", [json.dumps(items, ensure_ascii=False), case_id])
    return set(inherited)


def _pending_splits(case_id, batch_id, state):
    """Registrations which may have inherited the withdrawn source's posting split.

    Even for a current copy, a missing or manually mapped registration can
    have kept a previous re-read from correcting that split.
    """
    copies = db.q_raw("""select old.source_id, old.parser_version source_parser, old.readings_json source_readings,
            previous.request_json, kept.import_id
        from import_source_operations dropping
        join import_sources old on old.case_id=dropping.case_id and old.source_id=dropping.source_id
        join import_sessions previous on previous.case_id=old.case_id and previous.import_id=old.source_id
        join import_sessions kept on kept.case_id=old.case_id and kept.sha256=old.sha256 and kept.size_bytes=old.size_bytes
        join import_source_operations staying on staying.case_id=kept.case_id and staying.source_id=kept.import_id
        where dropping.case_id=? and dropping.batch_id=? and dropping.active and staying.active
          and staying.batch_id<>dropping.batch_id and kept.stage='done' and kept.source_state='retained'""",
        [case_id, batch_id])
    if not copies:
        return set()
    waiting = {item["source_id"] for item in json.loads(state.get("review_json") or "[]") if item.get("reason") != UNJUDGED}
    pending = [copy for copy in copies if copy["source_id"] in waiting
               or _needs_reading(json.loads(copy["request_json"] or "{}"), copy)]
    if not pending:
        return set()
    return _supporting_copies(case_id, {copy["source_id"] for copy in pending}, {copy["import_id"] for copy in pending})


def preserve_pending_copies(case_id, batch_id, *, replacing=False):
    """Retain disputes in the withdrawal transaction. Schedule only retained copies for another comparison."""
    from . import imports
    rows = db.q_raw("select generation,state,review_json from case_rereads where case_id=?", [case_id])
    state = rows[0] if rows else {}
    pending = _preserve_disputes(case_id, batch_id, state)
    if not replacing:
        pending.update(_pending_splits(case_id, batch_id, state))
    if not pending:
        return
    retained = db.q_raw("""select import_id,request_json from import_sessions where case_id=? and stage='done'
        and source_state='retained' and import_id in (select unnest(?::varchar[]))""", [case_id, sorted(pending)])
    for copy in retained:
        # Only scheduling metadata changes. The saved generation, source
        # readings, original cells and completed receipts stay as they were.
        kept = json.loads(copy["request_json"] or "{}")
        db.x("update import_sessions set request_json=? where case_id=? and import_id=?",
             [imports._json({**kept, _PENDING_COPY: True}), case_id, copy["import_id"]])
    if retained and state.get("generation") == REREAD_GENERATION and state["state"] in ("current", "none", "waiting", "pending"):
        # A user's withdrawal invalidates the previous snapshot. Take a
        # fresh one on the next pass, never append across that withdrawal.
        _set(case_id, generation=0, restore_due=False)


def _eligible(case_id):
    """Retained originals of this case read otherwise now: their import used an older
    generation, the readings their source records differ from this program's,
    or a concurrent registration of the same original needs that re-read."""
    return _candidates(case_id)[0]


def _candidates(case_id):
    """(readable, missing): the registrations read otherwise now whose retained original can be
    read, and those whose original is registered as retained but cannot be read at the moment
    (moved, or its volume not mounted). A withdrawn registration, a package-restored source or
    a PDF has no original to read again and is in neither."""
    from . import imports
    rows = db.q_raw("""select s.*,o.batch_id,src.parser_version source_parser,src.readings_json source_readings
        from import_sessions s
        join import_sources src on src.case_id=s.case_id and src.source_id=s.import_id and src.origin='upload'
        join import_source_operations o on o.case_id=s.case_id and o.source_id=s.import_id and o.active
        where s.case_id=? and s.stage='done' order by s.created_at,s.import_id""", [case_id])
    retained, due, current = [], {}, {}
    for row in rows:
        request = json.loads(row["request_json"] or "{}")
        if ("mode" not in request or row["source_state"] != "retained"
                or imports._table_profile(row) in imports._PDF_PROFILES):
            continue
        original = row["sha256"], row["size_bytes"]
        group = due if _needs_reading(request, row) else current
        group.setdefault(original, set()).add(row["import_id"])
        retained.append((original, row))
    # A current upload of the very same bytes can still be replaying the
    # former flow IDs. Rebind those copies together, keeping each registration's
    # independent fresh-upload, mapping and review checks in _prepare.
    # Sharing the original alone is insufficient: a different manual
    # mapping may have left every row unresolved, with no posting to replay.
    for original in due.keys() & current.keys():
        due[original].update(_supporting_copies(case_id, due[original], current[original]))
    sources, missing = [], []
    for original, row in retained:
        if row["import_id"] in due.get(original, ()):
            (sources if imports._source_available(row) else missing).append(row)
    return sources, missing


def _candidate_ids(candidates):
    # With its last write: a withdrawal may have written a registration again meanwhile (withdrawal_rejudge).
    return tuple({(source["import_id"], source["updated_at"]) for source in group} for group in candidates)


def _busy(case_id, own=()):
    """Whether an import of the case runs, or the case waits to be derived after an update: read again before, it would
    lose the user's marks on accounts the new rules name otherwise (``case_derivation``)."""
    return case_derivation.waits(case_id) or bool(db.q_raw("""select 1 from import_sessions where case_id=? and stage in ('parsing','importing')
        and import_id not in (select unnest(?::varchar[])) limit 1""", [case_id, list(own)]))


def _due():
    """The cases a start re-reads: those an older generation read, and those this generation read
    completely but for originals unreadable then that are readable again (``_restored``)."""
    if REREAD_GENERATION <= 0:
        return []
    with db._lock:
        cases = [row["id"] for row in db.q_raw("""select c.id from cases c left join case_rereads r on r.case_id=c.id
            where coalesce(r.generation,0)<? and coalesce(r.declined_generation,0)<? order by c.id""",
            [REREAD_GENERATION, REREAD_GENERATION])]
        due = [case_id for case_id in cases if _eligible(case_id)]
        # Only a re-read that finished (current, none) or is still to run (pending, waiting): a
        # revert (declined), a failure or a review waits for the user, who is told (``restored``).
        for row in db.q_raw("""select case_id from case_rereads where generation=? and coalesce(declined_generation,0)<?
                and state in ('current','none','pending','waiting') and review_json like ? order by case_id""",
                            [REREAD_GENERATION, REREAD_GENERATION, f'%"{MISSING}"%']):
            if row["case_id"] not in due and _restored(row["case_id"], _row(row["case_id"]) or {}):
                due.append(row["case_id"])
        return sorted(due)


def _restored(case_id, row):
    """The originals this generation could not read in this case that can be read again now."""
    listed = {item["source_id"] for item in (json.loads(row["review_json"]) if row.get("review_json") else [])
              if item.get("reason") == MISSING}
    return [source for source in _eligible(case_id) if source["import_id"] in listed] if listed else []


# The persisted facts of a flow, by meaning (review L6): the business facts that
# money, identity and time rest on; the display facts (original time text,
# names, summary and channel), whose change is shown apart and never counted
# as a content change; and the facts a same-pair verdict rests on.
_FACT_COLUMNS = ("trade_no", "trade_time", "payer_account", "payer_bank", "payee_account", "payee_bank", "amount",
                 "balance", "currency", "trade_time_utc", "trade_time_offset", "self_account")
_DISPLAY_COLUMNS = ("trade_time_original", "payer_name", "payee_name", "self_name", "summary", "channel")
_PAIR_COLUMNS = ("amount", "currency", "payer_account", "payee_account", "trade_time", "trade_time_utc", "balance")
# Original-row identity: original digest, member, member digest, physical row.
_KEY = ("original", "member_path", "member", "source_row")
_K = ",".join(_KEY)
_TEMP = ("reread_sources", "reread_before", "reread_after", "reread_before_src", "reread_after_src",
         "reread_bflows", "reread_aflows", "reread_unmatched", "reread_kept", "reread_tangled", "reread_keys", "reread_pairs", "reread_records",
         "reread_tracked", "reread_elsewhere", "reread_owned", "reread_edges", *tracing.HELD)


def _hold(case_id, replacing, pair=_PAIR_COLUMNS):
    """Before the replaced registrations are withdrawn: what the comparison and the carry-over need.

    ``replacing``: {old source: new source}. Other active registrations of the
    same originals are compared too, as themselves: a new reading may move
    their links (``correct_former_folds``).
    """
    olds, news = list(replacing), list(replacing.values())
    db.x("""create temp table reread_sources as
        select ?::integer case_id, unnest(?::varchar[]) old_source, unnest(?::varchar[]) new_source, true replaced""",
         [case_id, olds, news])
    db.x("""insert into reread_sources
        select distinct o.case_id, o.source_id, o.source_id, false from import_sources o
        join import_source_operations op on op.case_id=o.case_id and op.source_id=o.source_id and op.active
        join import_sources s on s.case_id=o.case_id and s.sha256=o.sha256 and s.size_bytes=o.size_bytes
        where o.case_id=? and s.source_id in (select unnest(?::varchar[]))
          and o.source_id not in (select unnest(?::varchar[]))""", [case_id, olds, [*olds, *news]])
    _capture("reread_before", case_id, "old_source", pair)
    db.x("create temp table reread_tracked as select flow_id,canvas_id,tracked_at from tracked_flows where case_id=?",
         [case_id])
    tracing.hold(case_id)
    db.x("create temp table reread_elsewhere as select 'b' side, (" + _ELSEWHERE + ") n", [case_id, case_id])


def _follow(case_id, pair=_PAIR_COLUMNS):
    """After the new readings are written: the flow each original row now uses."""
    _capture("reread_after", case_id, "new_source", pair)
    db.x("insert into reread_elsewhere select 'a' side, (" + _ELSEWHERE + ") n", [case_id, case_id])
    # Group in the same whole-physical-row partitions as the comparison.
    # All copies of a row stay together even across registrations; the
    # digest only routes the work, never proves two postings equal.
    for index, predicate in _row_partitions():
        for side, source in (("b", "reread_before"), ("a", "reread_after")):
            write = f"create temp table reread_{side}flows as" if index == 0 else f"insert into reread_{side}flows"
            db.x(f"""{write}
                select {_K}, flow_id, bool_or(counted) counted, any_value(fact_digest) fact_digest,
                       any_value(fact_hi) fact_hi, any_value(fact_lo) fact_lo, any_value(display_digest) display_digest,
                       any_value(both_hi) both_hi, any_value(both_lo) both_lo, any_value(pair_digest) pair_digest,
                       any_value(amount) amount, any_value(currency) currency, any_value(payer_account) payer_account,
                       any_value(payee_account) payee_account, any_value(trade_time) trade_time, any_value(balance) balance
                from {source} where flow_id is not null and {predicate} group by {_K}, flow_id""")


# Number cells other registrations gained: an upload stores those of registered
# rows it read under their own source (import_posting_overlap), insert only, so
# the rows gained are the difference of the counts.
_ELSEWHERE = """select (select count(*) from source_number_cells where case_id=? and source_id not in (select old_source
        from reread_sources union select new_source from reread_sources))
    + (select count(*) from source_number_members where case_id=? and source_id not in (select old_source
        from reread_sources union select new_source from reread_sources))"""


def _captured_together(case_id, side):
    """The compared sources in groups of at most ``_CAPTURED_RECORDS`` rows, a larger one alone; never none."""
    groups, held = [[]], 0
    for row in db.q_raw(f"""select w.source_id, coalesce(r.n,0) n from (select distinct {side} source_id from reread_sources) w
            left join (select source_id, count(*) n from import_records where case_id=? group by source_id) r on r.source_id=w.source_id
            order by w.source_id""", [case_id]):
        if groups[-1] and held + row["n"] > _CAPTURED_RECORDS:
            groups.append([])
            held = 0
        groups[-1].append(row["source_id"])
        held += row["n"]
    return groups


def _capture(name, case_id, side, pair):
    """Every record of the compared sources with its complete persisted facts, in the engine (never in Python).

    Per original row: its record (key, disposition, reason, details), its
    number cells, and the business and display facts of its flow. Per source:
    how it was read (mode, mapping, sheet, parser, row kind, recorded
    readings), its members, the members whose number cells were read whole,
    and its material label.
    """
    fact = ",".join(f"f.{column}" for column in _FACT_COLUMNS)
    display = ",".join(f"f.{column}" for column in _DISPLAY_COLUMNS)
    text = lambda columns: "to_json(struct_pack(" + ",".join(f"{column} := f.{column}" for column in columns) + "))"
    facts, both, pair = text(_FACT_COLUMNS), text((*_FACT_COLUMNS, *_DISPLAY_COLUMNS)), text(pair)
    record = ("to_json(struct_pack(k := r.record_key, d := case when r.disposition in ('imported','duplicate') then 'linked' "
              "else r.disposition end, c := r.reason_code, j := r.details_json, hi := c.hi, lo := c.lo))")
    sources = f"(select {side} from reread_sources)"
    here = "(select unnest(?::varchar[]))"
    # import_transaction fixes join order. Restrict the links before
    # building any hash table of wide flow facts. The effective view still
    # evaluates cancellation and ledger membership against the entire case.
    for index, group in enumerate(_captured_together(case_id, side)):
        write = f"create temp table {name} as" if index == 0 else f"insert into {name}"
        db.x(f"""{write}
        with links as materialized (
            select case_id, source_id, source_row, flow_id from flow_sources
            where case_id=? and disposition in ('imported','duplicate') and source_id in {here}),
        facts_here as materialized (
            select id,case_id,{','.join((*_FACT_COLUMNS, *_DISPLAY_COLUMNS))}
            from flows where case_id=? and id in (select flow_id from links)),
        counted_here as materialized (
            select id,case_id from source_effective_flows
            where case_id=? and id in (select flow_id from links)),
        cells as (
            select source_id, member_path, source_row, sum(md5_number_upper(cell)) hi, sum(md5_number_lower(cell)) lo
            from (select *, to_json(struct_pack(h := header_row, w := header_width, c := column_index, t := heading,
                                                l := literal, k := kind)) cell
                  from source_number_cells where case_id=? and source_id in {here}) group by all)
        select s.sha256 original, r.member_path, m.sha256 member, r.source_row, r.source_id, r.record_no, s.filename,
               md5_number_upper({record}) record_hi, md5_number_lower({record}) record_lo,
               f.id flow_id, e.id is not null counted, r.disposition in ('imported','duplicate') booked,
               case when f.id is not null then hash({fact}) end fact_digest,
               case when f.id is not null then md5_number_upper({facts}) end fact_hi,
               case when f.id is not null then md5_number_lower({facts}) end fact_lo,
               case when f.id is not null then hash({display}) end display_digest,
               case when f.id is not null then md5_number_upper({both}) end both_hi,
               case when f.id is not null then md5_number_lower({both}) end both_lo,
               case when f.id is not null then md5_number({pair}) end pair_digest,
               cast(f.amount as varchar) amount, f.currency, f.payer_account, f.payee_account,
               cast(f.trade_time as varchar) trade_time, cast(f.balance as varchar) balance
        from import_records r
        semi join (select unnest(?::varchar[]) source_id) wanted on wanted.source_id=r.source_id
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        left join cells c on c.source_id=r.source_id and c.member_path=r.member_path and c.source_row=r.source_row
        left join links fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        left join facts_here f on f.case_id=fs.case_id and f.id=fs.flow_id
        left join counted_here e on e.case_id=f.case_id and e.id=f.id
        where r.case_id=?""", [case_id, group, case_id, case_id, case_id, group, group, case_id])
    db.x(f"""create temp table {name}_src as
        with described as (
            select i.source_id, i.readings_json reading,
                   struct_pack(o := i.sha256, z := i.size_bytes, mo := i.mode, ma := i.mapping_json, sh := i.sheet,
                               pv := i.parser_version, rk := i.row_kind, og := i.origin, fn := i.filename,
                       members := (select list(struct_pack(p := m.member_path, r := m.role, s := m.sha256, b := m.size_bytes,
                                                           e := m.encoding, n := m.row_count) order by m.member_path)
                                   from import_members m where m.case_id=i.case_id and m.source_id=i.source_id),
                       numbers := (select list(n.member_path order by n.member_path) from source_number_members n
                                   where n.case_id=i.case_id and n.source_id=i.source_id),
                       labels := (select list(struct_pack(g := x.group_id, f := x.file_no, m := x.material_name,
                                                          o := x.origin_name))
                                  from import_materials x where x.case_id=i.case_id and x.source_id=i.source_id)) facts
            from import_sources i where i.case_id=? and i.source_id in {sources})
        select source_id, reading, md5_number(to_json(facts)) digest from described""", [case_id])


def _drop_temp():
    for name in _TEMP:
        db.con().execute(f"drop table if exists {name}")


def _release(error=None):
    """Drop the comparison tables. A failure to drop them never hides the error that ended
    the write. When that error aborted the write's transaction (an engine error such as an
    out-of-memory inside a query), the transaction refuses every statement: the tables are
    then dropped after its rollback (``_after_rollback``), never recorded as a second failure."""
    try:
        _drop_temp()
    except Exception:
        if error is None:
            raise


def _after_rollback():
    """After a failed write rolled back: drop what the aborted transaction could not.
    A failure here is a real second failure and is recorded on its own."""
    try:
        with db._lock:
            _drop_temp()
    except Exception as cleanup:
        diagnostics.record("import_failed", error=cleanup, code="upgrade_reread_cleanup_failed")


@contextlib.contextmanager
def _rolled_back_cleanly():
    """Around a write transaction: once it has rolled back on an error, its comparison tables go."""
    try:
        yield
    except BaseException:
        _after_rollback()
        raise


def _fact_of(row):
    return None if row is None else {"amount": row["amount"], "currency": row["currency"],
                                     "payer_account": row["payer_account"], "payee_account": row["payee_account"],
                                     "trade_time": row["trade_time"], "balance": row["balance"]}


def _row_partitions():
    # Keep all observations of a physical row together. The hash routes
    # work only; equality and all sums still use the complete original key.
    size = db.q_raw("""select greatest((select count(*) from reread_before),
                                       (select count(*) from reread_after)) n""")[0]["n"]
    buckets = max(1, (size + _DIFF_ROWS - 1) // _DIFF_ROWS)
    for index in range(buckets):
        yield index, f"hash({_K}) % {buckets} = {index}" if buckets > 1 else "true"


def _diff():
    """What the re-read changed, by original-row identity, with the flow each row now uses.

    Kinds of an original row: a content change (a counted flow added, removed
    or with other business facts), ``display`` (the business facts of its
    flows agree, their display facts differ; its record, which keeps a copy
    of them, then differs too) and ``other`` (another persisted fact: an
    uncounted flow's business facts, its record, its number cells). Content changes are counted as distinct
    flows, the unit of the currency lines; ``display`` and ``other`` count
    original rows; ``sources`` counts originals whose reading (mode, mapping,
    sheet, parser, row kind, members, number-cell coverage, label) changed.
    An original registered more than once counts each of its flows once.
    """
    from decimal import Decimal
    # Counted flows no counted flow of equal business facts answers, ranked within their row.
    for index, predicate in _row_partitions():
        write = "create temp table reread_unmatched as" if index == 0 else "insert into reread_unmatched"
        db.x(f"""{write}
            with b as (select *, row_number() over (partition by {_K}, fact_digest order by flow_id) n from reread_bflows where counted and {predicate}),
                 a as (select *, row_number() over (partition by {_K}, fact_digest order by flow_id) n from reread_aflows where counted and {predicate}),
                 ub as (select b.* from b anti join a using ({_K}, fact_digest, n)),
                 ua as (select a.* from a anti join b using ({_K}, fact_digest, n)),
                 both_sides as (select 'b' side, * from ub union all select 'a' side, * from ua),
                 ranked as (select *, row_number() over (partition by {_K}, side order by fact_digest, flow_id) rank from both_sides),
                 sizes as (select {_K}, count(*) filter (where side='b') ub, count(*) filter (where side='a') ua
                           from both_sides group by {_K})
            select ranked.*, case when rank <= least(ub, ua) then 'changed' when side='a' then 'added' else 'removed' end kind
            from ranked join sizes using ({_K})""")
    # Per original row, fixed-size fingerprints instead of lists (lists of every flow and record per
    # row exceed the engine's 1 GiB budget on a million rows, measured, and cannot spill): the count
    # and the sums of both 64-bit halves of each element's MD5 over its canonical JSON, apart for
    # counted and uncounted flows. Each element thus carries 128 independent bits; the 64-bit
    # hash() digests elsewhere only pair flows. A collision here would leave the new reading
    # unapplied (the write rolls back as unchanged), and that is never to happen silently.
    multiset = lambda hi, lo: (f"struct_pack(n := count(*) filter (where counted), h := sum({hi}) filter (where counted), "
                               f"l := sum({lo}) filter (where counted), un := count(*) filter (where not counted), "
                               f"uh := sum({hi}) filter (where not counted), ul := sum({lo}) filter (where not counted))")
    for index, predicate in _row_partitions():
        where = f"where {predicate}"
        write = "create temp table reread_keys as" if index == 0 else "insert into reread_keys"
        db.x(f"""{write}
        with fb as (select {_K}, {multiset('fact_hi', 'fact_lo')} fi, {multiset('both_hi', 'both_lo')} di
                    from reread_bflows {where} group by {_K}),
             fa as (select {_K}, {multiset('fact_hi', 'fact_lo')} fi, {multiset('both_hi', 'both_lo')} di
                    from reread_aflows {where} group by {_K}),
             rb as (select {_K}, struct_pack(n := count(*), h := sum(record_hi), l := sum(record_lo)) ri
                    from (select distinct {_K}, record_hi, record_lo from reread_before {where}) group by {_K}),
             ra as (select {_K}, struct_pack(n := count(*), h := sum(record_hi), l := sum(record_lo)) ri
                    from (select distinct {_K}, record_hi, record_lo from reread_after {where}) group by {_K}),
             keys as (select {_K} from reread_before {where} union select {_K} from reread_after {where}),
             money as (select distinct {_K}, true is_content from reread_unmatched {where}),
             compared as (select keys.*, money.is_content, fb.fi bfi, fa.fi afi, fb.di bdi, fa.di adi, rb.ri bri, ra.ri ari
                          from keys left join money using ({_K}) left join fb using ({_K}) left join fa using ({_K})
                          left join rb using ({_K}) left join ra using ({_K}))
        select {_K}, case when is_content then 'content' when bfi is distinct from afi then 'other'
                          when bdi is distinct from adi then 'display' else 'other' end kind
        from compared where is_content or bfi is distinct from afi or bri is distinct from ari or bdi is distinct from adi""")
    rows = db.q_raw("select count(*) filter (where kind='display') display, count(*) filter (where kind='other') other from reread_keys")[0]
    elsewhere = abs(db.q_raw("""select coalesce(sum(case side when 'a' then n else -n end), 0) n
        from reread_elsewhere""")[0]["n"])
    sources = db.q_raw("""select count(*) filter (where b.digest is distinct from a.digest) reread_by_reading,
            count(*) filter (where b.digest is distinct from a.digest or b.reading is distinct from a.reading) n
        from reread_sources p
        left join reread_before_src b on b.source_id=p.old_source left join reread_after_src a on a.source_id=p.new_source""")[0]
    # A re-read can fold repeated prints or separate genuine movements a
    # former balance shortcut merged (I7). Each row still has a flow of the
    # same facts, so none is unmatched above. Count the net change over each
    # connected set of before/after flows. One-to-one pairs need no adjustment.
    # A flow may occur under several physical keys, including keys
    # in different buckets. Only the two IDs need to survive the join.
    # Classify globally, counting duplicate edges just once.
    for index, predicate in _row_partitions():
        write = "create temp table reread_edges as" if index == 0 else "insert into reread_edges"
        db.x(f"""{write}
            select distinct b.flow_id bid, a.flow_id aid
            from (select * from reread_bflows where counted and {predicate}) b
            join (select * from reread_aflows where counted and {predicate}) a using ({_K})
            where b.fact_digest is not distinct from a.fact_digest""")
    # Payments another original still supports after the re-read copies moved off them stay counted.
    db.x("""create temp table reread_kept as select id from source_effective_flows
        where case_id=(select case_id from reread_sources limit 1) and id in (select flow_id from reread_bflows where counted)""")
    # Leftovers their own rows tell alone (gained, lost, or one payment read as one other) are counted here. One that
    # also stands beside an equal flow or meets different ones is told below from its connected set, together with
    # whatever else is left over at the same rows. So is a row where a kept payment is not the only one left over:
    # the kept one takes no part, and must not stand in for the partner of another.
    facing = (f"""reread_unmatched u left join reread_unmatched o on o.rank=u.rank and o.side<>u.side and """
              + " and ".join(f"o.{column} is not distinct from u.{column}" for column in _KEY))
    db.x(f"""create temp table reread_tangled as
        select side, flow_id from reread_unmatched
        where case side when 'b' then flow_id in (select bid from reread_edges) else flow_id in (select aid from reread_edges) end
        union
        select side, flow_id from reread_unmatched where flow_id in (select id from reread_kept)
            and flow_id in (select bid from reread_edges union all select aid from reread_edges)
        union
        select side, flow_id from reread_unmatched where ({_K}) in (select ({_K}) from reread_unmatched group by {_K}
            having bool_or(flow_id in (select id from reread_kept)) and max(rank) > 1)
        union
        select u.side, u.flow_id from {facing} group by all having count(distinct coalesce(o.flow_id, -1)) > 1""")
    size, grown = 0, db.q_raw("select count(*) n from reread_tangled")[0]["n"]
    while grown > size:
        db.x(f"""insert into reread_tangled
            select distinct side, flow_id from reread_unmatched
            where ({_K}) in (select ({_K}) from reread_unmatched semi join reread_tangled using (side, flow_id))
              and (side, flow_id) not in (select (side, flow_id) from reread_tangled)""")
        size, grown = grown, db.q_raw("select count(*) n from reread_tangled")[0]["n"]
    by_currency = {}

    def tell(currency, kind, count, amount):
        counts[kind] += count
        entry = by_currency.setdefault(currency, {"currency": currency, "added": 0, "removed": 0, "changed": 0,
                                                  "added_amount": Decimal("0.00"), "removed_amount": Decimal("0.00")})
        entry[kind] += count
        if kind != "changed":
            entry[f"{kind}_amount"] += amount

    counts = {"added": 0, "removed": 0, "changed": 0}
    # A kept payment is neither gained nor lost; one kept under the same number with other facts was changed in place.
    for row in db.q_raw(f"""with told as (
            select distinct u.flow_id, u.currency, u.amount, case when o.flow_id is not null and o.flow_id not in (select id from reread_kept)
                       then 'changed' when u.side='a' then 'added' else 'removed' end kind, u.side
            from {facing}
            where u.flow_id not in (select id from reread_kept) and (u.side, u.flow_id) not in (select (side, flow_id) from reread_tangled)
            union all
            select distinct a.flow_id, a.currency, a.amount, 'changed', 'a' from reread_aflows a
            join reread_bflows b on a.flow_id=b.flow_id and a.counted and b.counted and a.fact_digest is distinct from b.fact_digest)
        select coalesce(currency,'') currency, kind, count(*) n, cast(sum(cast(amount as decimal(38,2))) as varchar) total
        from told where side='a' or kind='removed' group by all order by all"""):
        tell(row["currency"], row["kind"], row["n"], Decimal(row["total"]))
    pairs = db.q_raw("""with bd as (select bid from reread_edges group by bid having min(aid) <> max(aid)),
            ad as (select aid from reread_edges group by aid having min(bid) <> max(bid)),
            changed as (select distinct bid, aid from reread_edges
                        where bid in (select bid from bd) or aid in (select aid from ad)
                           or bid <> aid and (bid in (select id from reread_kept) or aid in (select id from reread_kept))
                           or bid in (select flow_id from reread_tangled where side='b')
                           or aid in (select flow_id from reread_tangled where side='a'))
        select distinct bid, aid, coalesce(b.currency,'') currency,
               cast(cast(b.amount as decimal(38,2)) as varchar) amount
        from reread_bflows b join changed on b.flow_id=changed.bid where b.counted""")
    left_over = db.q_raw(f"""select {_K}, side, flow_id, coalesce(currency,'') currency,
               cast(cast(amount as decimal(38,2)) as varchar) amount
        from reread_unmatched semi join reread_tangled using (side, flow_id) order by {_K}, side, rank""")
    facts = {}
    for pair in pairs:
        facts[("b", pair["bid"])] = facts[("a", pair["aid"])] = pair["currency"], Decimal(pair["amount"])
    for row in left_over:
        facts[(row["side"], row["flow_id"])] = row["currency"], Decimal(row["amount"])
    # A different original can still support a payment after the re-read copies move off it: it stands on both sides.
    kept = db.q_raw("select id from reread_kept where id in (select unnest(?::bigint[]))",
                    [list({flow for _, flow in facts})]) if facts else []
    db.x("drop table reread_edges")
    db.x("drop table reread_tangled")
    pairs.extend({"bid": row["id"], "aid": row["id"]} for row in kept)
    for row in kept:
        before, after = ("b", row["id"]), ("a", row["id"])
        facts[before] = facts[after] = facts.get(before) or facts[after]
    parent = {node: node for node in facts}

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for pair in pairs:
        parent[find(("b", pair["bid"]))] = find(("a", pair["aid"]))
    net = dict.fromkeys(map(find, facts), 0)
    for node in facts:
        net[find(node)] += 1 if node[0] == "a" else -1
    # A payment lost and one gained at the same row are one payment read differently.
    rows_left = {}
    for row in left_over:
        sides = rows_left.setdefault(tuple(row[column] for column in _KEY), {"b": [], "a": []})
        sides[row["side"]].append((row["side"], row["flow_id"]))
    for sides in rows_left.values():
        for was in sides["b"]:
            for now in sides["a"]:
                lost, gained = find(was), find(now)
                if net[lost] < 0 < net[gained]:
                    net[lost] += 1
                    net[gained] -= 1
                    tell(facts[gained][0], "changed", 1, None)
    told = {root: "added" if n > 0 else "removed" for root, n in net.items() if n}
    for root, kind in told.items():
        tell(facts[root][0], kind, abs(net[root]), abs(net[root]) * facts[root][1])
    summary = {"added": counts["added"], "removed": counts["removed"], "changed": counts["changed"],
               "display": rows["display"], "other": rows["other"] + elsewhere, "sources": sources["n"],
               "_read": sources["reread_by_reading"]}
    summary["total"] = summary["added"] + summary["removed"] + summary["changed"]
    if not (summary["total"] or summary["display"] or summary["other"]):
        # Rows that only changed places on the same payments leave every count, and are a change all the same.
        summary["other"] = db.q_raw("select count(*) n from reread_keys where kind='content'")[0]["n"]
    samples = []
    for key in db.q_raw(f"select * from reread_keys order by kind='display', kind='other', {_K} limit {_SAMPLES}"):
        match = " and ".join(f"{column} is not distinct from ?" for column in _KEY)
        values = [key[column] for column in _KEY]
        found = db.q_raw(f"""select *, flow_id in (select id from reread_kept) stays from reread_unmatched
            where {match} order by side, rank""", values)
        name = db.q_raw(f"""select filename from (select 0 side,filename from reread_after where {match}
                            union all select 1,filename from reread_before where {match}) order by side,filename limit 1""",
                        [*values, *values])
        identity = {"filename": name[0]["filename"] if name else "", "member_path": key["member_path"],
                    "original": key["original"][:12], "source_row": key["source_row"]}
        befores = [row for row in found if row["side"] == "b"]
        afters = [row for row in found if row["side"] == "a"]
        if not found:
            samples.append({**identity, "change": key["kind"], "before": None, "after": None})
        for index in range(max(len(befores), len(afters))):
            previous = befores[index] if index < len(befores) else None
            current = afters[index] if index < len(afters) else None
            shown = current or previous
            kind, node = shown["kind"], (shown["side"], shown["flow_id"])
            if kind != "changed" and (told.get(find(node)) != kind if node in facts else shown["stays"]):
                kind = "other"  # the row moved; the payment it stood on or joins is still counted as before
            samples.append({**identity, "change": kind, "before": _fact_of(previous),
                            "after": _fact_of(current)})
    db.x("drop table reread_kept")
    currencies = [{**entry, "added_amount": format(entry["added_amount"], ".2f"),
                   "removed_amount": format(entry["removed_amount"], ".2f")} for _, entry in sorted(by_currency.items())]
    return {**summary, "by_currency": currencies, "rows": samples[:_SAMPLES]}


def _changed(summary):
    """Whether a new revision is needed: a source whose reading label alone differs is not one (review 中1)."""
    return any(summary[name] for name in ("added", "removed", "changed", "display", "other", "_read"))


def _labels():
    """The reading labels to record in place on the replaced sources, when nothing else changed."""
    return [(row["old_source"], row["reading"]) for row in db.q_raw("""select p.old_source, a.reading from reread_sources p
        join reread_before_src b on b.source_id=p.old_source join reread_after_src a on a.source_id=p.new_source
        where p.replaced and b.reading is distinct from a.reading""")]


def own_retained_flows(case_id):
    """After the replaced registrations are withdrawn: a flow another active source still holds, whose
    importing record went with them, is imported by that source's earliest record, as a fresh
    upload into the case without them would have it (review 中2). Not a change of reading."""
    db.x("""create temp table reread_owned as
        with linked as (
            select fs.flow_id, fs.source_id, fs.source_row, fs.disposition, i.imported_at
            from flow_sources fs
            join import_source_operations o on o.case_id=fs.case_id and o.source_id=fs.source_id and o.active
            join import_sources i on i.case_id=fs.case_id and i.source_id=fs.source_id
            where fs.case_id=? and fs.disposition in ('imported','duplicate')
              and fs.flow_id in (select flow_id from reread_before where flow_id is not null))
        select flow_id, arg_min(struct_pack(s := source_id, r := source_row),
                                struct_pack(t := imported_at, s := source_id, r := source_row)) pick
        from linked group by flow_id having count(*) filter (where disposition='imported') = 0""", [case_id])
    db.x("""update flow_sources f set disposition='imported' from reread_owned o
            where f.case_id=? and f.flow_id=o.flow_id and f.source_id=o.pick.s and f.source_row=o.pick.r""", [case_id])
    db.x("""update import_records r set disposition='imported' from reread_owned o
            where r.case_id=? and r.source_id=o.pick.s and r.record_no=o.pick.r and r.disposition='duplicate'""", [case_id])
    db.con().execute("drop table reread_owned")


def _pair_flows():
    """The flow each original row now uses, for every flow (counted or not): equal facts first
    (business and display, then business alone), then in order; and, record by record, the
    record of the new registration that takes each replaced record's place.

    ``same_pair`` keeps a same-pair verdict: its facts (amount, currency, both
    accounts, time and balance) are unchanged.
    """
    for index, predicate in _row_partitions():
        write = "create temp table reread_pairs as" if index == 0 else "insert into reread_pairs"
        db.x(f"""{write}
            with b as (select {_K}, flow_id, fact_digest, display_digest, pair_digest,
                          row_number() over (partition by {_K}, fact_digest, display_digest order by flow_id) n
                       from reread_bflows where {predicate}),
                 a as (select {_K}, flow_id, fact_digest, display_digest, pair_digest,
                          row_number() over (partition by {_K}, fact_digest, display_digest order by flow_id) n
                       from reread_aflows where {predicate}),
                 whole as (select {_K}, b.flow_id old_id, a.flow_id new_id, b.pair_digest = a.pair_digest same_pair
                           from b join a using ({_K}, fact_digest, display_digest, n)),
                 b2 as (select b.*, row_number() over (partition by {_K}, fact_digest order by flow_id) n2
                        from b anti join (select {_K}, old_id flow_id from whole) w using ({_K}, flow_id)),
                 a2 as (select a.*, row_number() over (partition by {_K}, fact_digest order by flow_id) n2
                        from a anti join (select {_K}, new_id flow_id from whole) w using ({_K}, flow_id)),
                 facts as (select {_K}, b2.flow_id old_id, a2.flow_id new_id, b2.pair_digest = a2.pair_digest same_pair
                           from b2 join a2 using ({_K}, fact_digest, n2)),
                 rb as (select b2.*, row_number() over (partition by {_K} order by fact_digest, flow_id) k
                        from b2 anti join (select {_K}, old_id flow_id from facts) w using ({_K}, flow_id)),
                 ra as (select a2.*, row_number() over (partition by {_K} order by fact_digest, flow_id) k
                        from a2 anti join (select {_K}, new_id flow_id from facts) w using ({_K}, flow_id)),
                 rest as (select {_K}, rb.flow_id old_id, ra.flow_id new_id, rb.pair_digest = ra.pair_digest same_pair
                          from rb join ra using ({_K}, k))
            select * from whole union all select * from facts union all select * from rest""")
    # Each replaced record (old source, record) -> the record of its new registration with the same
    # original row on the paired flow (review H-1: an original registered twice keeps both records).
    on = lambda left, right: " and ".join(f"{left}.{column}={right}.{column}" for column in _KEY)
    for index, predicate in _row_partitions():
        write = "create temp table reread_records as" if index == 0 else "insert into reread_records"
        db.x(f"""{write}
            with b as (select r.source_id old_source, r.record_no old_row, r.flow_id old_id, s.new_source, {', '.join(f'r.{c}' for c in _KEY)},
                              row_number() over (partition by s.new_source, {', '.join(f'r.{c}' for c in _KEY)}, r.flow_id
                                                 order by r.record_no) n
                       from (select * from reread_before where {predicate}) r join reread_sources s on s.old_source=r.source_id and s.replaced
                       where r.flow_id is not null),
                 a as (select source_id new_source, record_no new_row, flow_id new_id, {_K},
                              row_number() over (partition by source_id, {_K}, flow_id order by record_no) n
                       from reread_after where {predicate} and flow_id is not null
                         and source_id in (select new_source from reread_sources where replaced))
            select b.old_source, b.old_row, b.old_id, a.new_source, a.new_row, p.new_id, p.same_pair
            from b join (select * from reread_pairs where {predicate}) p on {on('p', 'b')} and p.old_id=b.old_id
            join a on a.new_source=b.new_source and {on('a', 'b')} and a.new_id=p.new_id and a.n=b.n""")


def _quoted(path):
    return "'" + str(path).replace("'", "''") + "'"


def _snapshot(case_id, directory):
    """The case's revision tables as Parquet files, with a manifest of their digests."""
    directory.mkdir(parents=True, exist_ok=False)
    # The same folded ID on two canvases may have come from different
    # selections. Track the IDs referenced by the layout separately from
    # tracked_flows: a saved snapshot need not have tracked its edges.
    refs = {}
    for canvas in db.q_raw("select id,snapshot from canvases where case_id=? and snapshot is not null", [case_id]):
        try:
            value = json.loads(canvas["snapshot"])
        except ValueError:
            continue
        ids = set()
        for edge in value.get("edges", ()) if isinstance(value, dict) else ():
            data = edge.get("data") if isinstance(edge, dict) else None
            if isinstance(data, dict) and isinstance(data.get("ids"), list):
                ids.update(int(item) for item in data["ids"] if str(item).isdigit())
        refs[str(canvas["id"])] = sorted(ids)
    manifest = {"case_id": case_id, "tables": {}, "canvas_refs": refs}
    for table in [*_case_tables(), "tracked_flows"]:
        path = directory / f"{table}.parquet"
        # Bounded row groups: within the re-read's transaction a million source
        # records in one group exceed the engine's 1 GiB budget (measured).
        db.con().execute(f'copy (select * from "{table}" where case_id={int(case_id)}) to {_quoted(path)} '
                         f'(format parquet, row_group_size {_ROW_GROUP})')
        manifest["tables"][table] = {"sha256": _file_digest(path)}  # streamed, never read whole
    (directory / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    return manifest


def _remap_canvases(case_id, pairs, *, previous=None):
    """Canvas snapshot edges name flows: those of re-read rows follow them (``pairs``: old -> new)."""
    canvases = db.q_raw("select id,snapshot from canvases where case_id=? and snapshot is not null", [case_id])
    named = set()
    values = {}
    for canvas in canvases:
        try:
            value = json.loads(canvas["snapshot"])
        except ValueError:
            continue
        values[canvas["id"]] = value
        for edge in value.get("edges", ()) if isinstance(value, dict) else ():
            data = edge.get("data") if isinstance(edge, dict) else None
            if isinstance(data, dict) and isinstance(data.get("ids"), list):
                named.update(int(item) for item in data["ids"] if str(item).isdigit())
    if not named:
        return
    # A re-read can split one observation or fold several. Preserve
    # every successor, independent of SQL traversal and bucket order.
    mapping = pairs(sorted(named))
    for canvas_id, value in values.items():
        original = set(previous.get(str(canvas_id), ())) if previous is not None else None
        tracked = None
        changed = False
        for edge in value.get("edges", ()) if isinstance(value, dict) else ():
            data = edge.get("data") if isinstance(edge, dict) else None
            if isinstance(data, dict) and isinstance(data.get("ids"), list):
                if not any(str(item).isdigit() and int(item) in mapping for item in data["ids"]):
                    continue
                ids, seen = [], set()
                for item in data["ids"]:
                    if not str(item).isdigit():
                        ids.append(item)
                        continue
                    targets = mapping.get(int(item), (int(item),))
                    if original is not None and len(targets) > 1:
                        # A single ID restored to a different canvas must
                        # never expand this canvas's original selection.
                        selected = [target for target in targets if target in original]
                        if not selected:
                            # The user may have tracked the originals before
                            # saving a layout for the first time. The restored
                            # membership of this same canvas is authoritative.
                            if tracked is None:
                                tracked = {row["flow_id"] for row in db.q_raw(
                                    "select flow_id from tracked_flows where case_id=? and canvas_id=?",
                                    [case_id, canvas_id])}
                            selected = [target for target in targets if target in tracked]
                        targets = selected
                    for target in targets:
                        if target not in seen:
                            ids.append(type(item)(target))
                            seen.add(target)
                changed |= ids != data["ids"]
                data["ids"] = ids
        if changed:
            db.x("update canvases set snapshot=? where id=? and case_id=?",
                 [json.dumps(value, ensure_ascii=False), canvas_id, case_id])


def _tracked_digest(case_id):
    row = db.q_raw("""select count(*) n, cast(coalesce(sum(hash(flow_id, canvas_id)), 0) as varchar) h
        from tracked_flows where case_id=?""", [case_id])[0]
    return f"{row['n']}:{row['h']}"


def _carry_over(case_id):
    """Keep what the user did on the flow each original row now uses (set-based, in the engine).

    Canvas references follow the row, counted or not, also when its fact
    changed, but never onto a canvas deleted since. A same-pair verdict follows
    only unchanged pair facts (amount, currency, accounts, time and balance),
    record by record: each replaced record names the record of its new
    registration (an original registered twice keeps both). Otherwise it goes
    back to the user. Same-side verdicts follow their original row; main marks
    are kept by account.
    """
    # A migration needs the pairing map. An unchanged reading rolls
    # back before this point, without ever constructing those windows.
    _pair_flows()
    db.x("""insert or ignore into tracked_flows(case_id,flow_id,canvas_id,tracked_at)
            select ?, coalesce(p.new_id, t.flow_id), t.canvas_id, t.tracked_at
            from reread_tracked t left join reread_pairs p on p.old_id=t.flow_id
            where exists (select 1 from flows f where f.case_id=? and f.id=coalesce(p.new_id, t.flow_id))
              and (t.canvas_id=0 or exists (select 1 from canvases c where c.case_id=? and c.id=t.canvas_id))""",
         [case_id, case_id, case_id])
    if db.q_raw("select 1 from mirror_decision_members where case_id=? limit 1", [case_id]):
        db.x("""update mirror_decision_members d set flow_id=m.new_id, source_id=m.new_source, source_row=m.new_row,
                  parser_version=i.parser_version
                from reread_records m join import_sources i on i.case_id=? and i.source_id=m.new_source
                where m.same_pair and d.case_id=? and d.source_id=m.old_source and d.source_row=m.old_row
                  and d.flow_id=m.old_id""", [case_id, case_id])
        # A member whose pair facts changed goes back to the user: it names no
        # original row, so the ledger pairs (mirror_pairs._rebound, T3) do not
        # find it again through the re-read row of the same bytes and position.
        cleared = db.q_raw("""select distinct d.decision_id,d.flow_id,d.source_id,d.source_row
                from mirror_decision_members d join reread_records m
                on not m.same_pair and d.source_id=m.old_source and d.source_row=m.old_row and d.flow_id=m.old_id
                where d.case_id=?""", [case_id])
        if cleared:
            # One member per decision, record and row may name no row: an
            # original registered twice gave the same record two members of
            # one row (review of ec995dc, high 1), and an earlier re-read may
            # have cleared one already. The others are deleted, never
            # cleared onto the same key.
            blank = {(row["decision_id"], row["flow_id"], row["source_row"]) for row in db.q_raw(
                "select decision_id,flow_id,source_row from mirror_decision_members where case_id=? and source_id=''",
                [case_id])}
            keep, drop = {}, []
            for row in sorted(cleared, key=lambda row: row["source_id"]):
                key = (row["decision_id"], row["flow_id"], row["source_row"])
                if key in blank or key in keep:
                    drop.append(row)
                else:
                    keep[key] = row
            for row in drop:
                db.x("""delete from mirror_decision_members where case_id=? and decision_id=? and flow_id=?
                        and source_id=? and source_row=?""",
                     [case_id, row["decision_id"], row["flow_id"], row["source_id"], row["source_row"]])
            for row in keep.values():
                db.x("""update mirror_decision_members set source_id='' where case_id=? and decision_id=? and flow_id=?
                        and source_id=? and source_row=?""",
                     [case_id, row["decision_id"], row["flow_id"], row["source_id"], row["source_row"]])
            # The pairs were derived at the write, while the member still named
            # its row: derive them again so the verdict is the user's to give.
            from app import analysis_snapshot, mirror_pairs
            if mirror_pairs.rebuild(case_id):
                analysis_snapshot.invalidate(case_id, refresh_source_index=False)
    if db.q_raw("select 1 from same_side_decision_members where case_id=? limit 1", [case_id]):
        db.x("""update same_side_decision_members d set flow_id=p.new_id from reread_pairs p
                where d.case_id=? and d.flow_id=p.old_id and p.old_id<>p.new_id and d.source_sha256=p.original
                  and d.member_path=p.member_path and d.member_sha256=p.member and d.source_row=p.source_row""", [case_id])
    _remap_canvases(case_id, lambda ids: {row["old_id"]: row["successors"] for row in db.q_raw(
        """select old_id,list(distinct new_id order by new_id) successors from reread_pairs
           where old_id in (select unnest(?::bigint[])) group by old_id having bool_or(old_id<>new_id)""", [ids])})
    tracing.carry(case_id)


def hold_replacement(case_id, old_id, new_id):
    """Inside a user's confirmed review import (``imports._run``), before it withdraws the old
    registration: what lets canvas references and verdicts follow the original's rows."""
    _drop_temp()
    _hold(case_id, {old_id: new_id})


def release_replacement():
    """After that import whatever its outcome, under the write lock: no comparison table outlives it."""
    with db._lock:
        try:
            _drop_temp()
        except Exception as cleanup:
            diagnostics.record("import_failed", error=cleanup, code="upgrade_reread_cleanup_failed")


def follow_replacement(case_id, pair=_PAIR_COLUMNS):
    """After that import wrote its rows, in the same transaction: carry the user's work over."""
    _follow(case_id, pair)
    _carry_over(case_id)
    _drop_temp()


def _new_mapped_column(preview, old):
    # The public mapping represents only the first region. A name or summary
    # in a later region, or a new column joining a summary, can change facts.
    from app import table_structure_reading

    def positions(summary):
        return {(row["member_path"], row["header_row"], row["column_index"], row["column"])
                for row in (summary or {}).get("mapping_evidence", ())
                if row.get("basis") in {"reported_holder_name", "matched_query_account_name"}
                or table_structure_reading.description_column(row)}

    current = positions(preview.get("table_summary"))
    return bool(current and current - positions(json.loads(old["result_json"] or "{}").get("table_summary")))


def _headings(case_id, preview, surface):
    """The preview with the heading rows a new upload is given by rule (generation 36)."""
    from .decisions import import_queue

    if surface != "v1" or not preview.get("table_summary"):
        return preview
    try:
        return import_queue.settle_headers(case_id, preview["import_id"], preview)
    except ServiceError:
        return preview  # as for an upload: the preview stands as it was read


# How long a write of the user's waits for a case that is being written before the case gives way.
GIVE_WAY_AFTER = 1.0
# A case that gave way is taken again once the user has written nothing for this long, and longer
# each time; after the last it is read to its end, so that it does not give way for ever.
RETRY_AFTER = (30.0, 60.0, 120.0, 240.0, 480.0)
# Nor does it wait for that quiet longer than this: then it runs at the next moment nobody writes.
RETRY_LIMIT = 3600.0


class _GivesWay(import_progress.Rows):
    """What ends the re-read of a case before its commit once the user waits (``foreground.GaveWay``).

    ``asked`` is set by a preview that waits for the slot, or, inside ``writing``, once a write waits
    for the lock. A running statement is interrupted; reading an original stops at its next rows.
    Whoever catches either of them on the way, ``check`` before the commit has the last word: a write
    that was interrupted anywhere is rolled back whole.
    """

    def __init__(self, asked):
        super().__init__()
        self.asked = asked  # None: the case is read to its end

    def check(self):
        if self.asked is not None and self.asked.is_set():
            raise foreground.GaveWay()

    def at(self, position):
        self.check()
        super().at(position)

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if name == "member_share" and "asked" in self.__dict__:
            self.check()  # rows interpreted (import_progress.rows_interpreted)

    @contextlib.contextmanager
    def writing(self, connection):
        """Around the statements of the write, inside its transaction and before its commit or rollback."""
        if self.asked is None:
            yield
            return
        over, guard = threading.Event(), threading.Lock()

        def watch():
            while not over.wait(0.05):
                if self.asked.is_set() or foreground.kept_waiting(GIVE_WAY_AFTER):
                    self.asked.set()
                    with guard:  # never a statement of the rollback, or of whoever writes next
                        if not over.is_set():
                            connection.interrupt()

        watcher = threading.Thread(target=watch, daemon=True, name="upgrade-reread-watch")
        watcher.start()
        try:
            with foreground.giving_way(self.check):
                yield
        except BaseException as error:
            if self.asked.is_set():
                raise foreground.GaveWay() from error
            raise
        finally:
            with guard:
                over.set()
            watcher.join()
        self.check()


ONE_SIDE = "reread_one_side_missing"
ZERO_ROWS = "reread_zero_rows_wait"
LOSES = "reread_loses_payments"
_SIDES = frozenset(("income_amt", "expense_amt"))


def _adds_the_other_side(before, after):
    """Whether a mapping is the former one, which read money in or money out alone, with the other side beside it."""
    return bool(before and after and len(_SIDES & before.keys()) == 1 and _SIDES <= after.keys()
                and {field: column for field, column in after.items() if field in before} == before
                and after.keys() - before.keys() <= _SIDES)


def _keeps_every_row(case_id, old, parsed):
    """Whether each row the original counts now is counted again with exactly the same transaction."""
    plan = parsed[0].attrs.get("table_plan") or {}
    again = {(record["member_path"], int(record["source_row"]), record["details"].get("flow_sha256"))
             for record in plan.get("records") or () if record["disposition"] == "accepted"}
    return all((row["member_path"], int(row["source_row"]), row["digest"]) in again for row in db.q_raw(
        """select member_path,source_row,json_extract_string(details_json,'$.flow_sha256') digest from import_records
           where case_id=? and source_id=? and disposition in ('imported','duplicate')""", [case_id, old["import_id"]]))


def _counted_among(case_id, import_id, rows):
    """Whether the case counts one of these rows (member, physical row) of an original."""
    return bool(rows) and bool(db.q_raw("""select 1 from import_records r
        join (select unnest(?::varchar[]) path, unnest(?::bigint[]) source_row) w on w.path=r.member_path and w.source_row=r.source_row
        where r.case_id=? and r.source_id=? and r.disposition in ('imported','duplicate') limit 1""",
        [*map(list, zip(*rows)), case_id, import_id]))


class _LostPayments(ServiceError):
    def __init__(self, records, refusal=None):
        super().__init__(409, LOSES if refusal is None else refusal.code,
                         "新的读法会漏掉已经计入的流水，仍按原读法保留，其中的金额可能有误" if refusal is None else str(refusal))
        self.records = records


def _balanced_coordinates(plan):
    """Only a particular original row can be covered by the opposite book.

    Plan ordinals are one based and span all members, unlike source rows.
    Never let the mere presence of one balanced reason exempt the next hold.
    """
    from .imports import HELD_DISPOSITIONS
    from .import_posting_overlap import BALANCED_REASON, HOLD_REASONS

    names = plan.get(HOLD_REASONS, {})
    if BALANCED_REASON not in names.values():
        return set()
    covered, waiting = set(), set()
    for ordinal, row in enumerate(plan["records"], 1):
        if row["disposition"] not in HELD_DISPOSITIONS:
            continue
        reason = names.get(ordinal, names.get(str(ordinal)))
        group = covered if reason == BALANCED_REASON and row.get("reason_code") == BALANCED_REASON else waiting
        group.add((row["member_path"], int(row["source_row"])))
    return covered - waiting


def _unproved_bookings(case_id, source_id, records, *, balanced=()):
    """Find any original bookings left without an identical new posting, including absent rows.

    A payment for a different source row cannot cover the old one. Walk the two
    streams together and retain only unmatched keys, rather than building two
    full ledgers. A key includes the member, physical row and amount-bearing
    digest. No evidence means the booking cannot yet be called certain.
    """
    from collections import Counter, defaultdict
    from itertools import zip_longest

    waiting, credits = defaultdict(list), Counter()
    after = (item for item in records if item["disposition"] == "accepted")
    with db.raw_rows("""select record_no,member_path,source_row,json_extract_string(details_json,'$.flow_sha256') digest
        from import_records where case_id=? and source_id=? and disposition in ('imported','duplicate')
        order by record_no""", [case_id, source_id]) as before:
        for old, new in zip_longest(before, after):
            if old and (old["member_path"],old["source_row"]) not in balanced:
                key = old["member_path"], old["source_row"], old["digest"]
                if credits.get(key):
                    credits[key] -= 1
                    if not credits[key]:
                        del credits[key]
                else:
                    waiting[key].append(old["record_no"])
            if new and (digest := new["details"].get("flow_sha256")):
                key = new["member_path"], int(new["source_row"]), digest
                if key in waiting:
                    waiting[key].pop()
                    if not waiting[key]:
                        del waiting[key]
                else:
                    credits[key] += 1
    return sorted(number for numbers in waiting.values() for number in numbers)


def _lost_record_numbers(case_id, old_id, new_id):
    """Inside the write: which former journal records no longer count by the
    new one. Row by row: a payment gained elsewhere in the original never hides one lost. A row that waits because
    another file counts the same payment the other way is no loss, nor is one that waited before and only stood on the canvas. What a kept row says may change: that is a correction."""
    from .import_posting_overlap import BALANCED_REASON
    return [row["record_no"] for row in db.q_raw("""select b.record_no from reread_before b where b.source_id=? and b.booked and not exists (
        select 1 from import_records r where r.case_id=? and r.source_id=? and r.member_path=b.member_path and r.source_row=b.source_row
          and (r.disposition in ('imported','duplicate') or r.reason_code=?)) order by b.record_no""", [old_id, case_id, new_id, BALANCED_REASON])]


def _prepare(case_id, old, replacing, budget, gives_way):
    """A new session reading this original as a new upload would, committed but not yet written.

    Returns its id, its parsed plan (or None: parsed at the write, see
    ``_PARSED_RECORDS``) and the original rows its preview left for review.
    """
    from . import imports
    from .. import source_column_use
    from ..api.models import CommitRequest
    # As for an import redone after an update (F45): the original is previewed as
    # a fresh upload of it would be, and committed only when that upload would
    # commit on its own and maps it as its import did.
    frozen = json.loads(old["request_json"] or "{}")
    # Choosing a physical column may leave the public mapping unchanged.
    # A plain upload cannot reproduce the user's per-region choices.
    if frozen.get(source_column_use.CHOICES) or not imports._fresh_upload_reproduces(old, frozen):
        raise ServiceError(409, "reread_needs_review", "新版本读法需要人工核对这份原件的映射")
    surface = old["surface"]
    # Marked when inserted: a stop before its commit leaves no upload of the user's (F45).
    with imports._source(old, snapshot=True) as stream, imports._redo_preview(REREAD_BUSY, gives_way):
        # Read as a fresh upload into the case without the registration it replaces (from
        # the re-read's own list, never a scan); overlap with every other source counts.
        # Another source re-read in the same pass is met as registered now; the
        # write binds each new reading again after all earlier ones are withdrawn.
        held, disputed, balanced = set(), [], set()

        registered = None

        def counted():
            nonlocal registered
            if registered is None:
                registered = db.q_raw("""select count(*) n from import_records where case_id=? and source_id=?
                    and disposition in ('imported','duplicate')""", [case_id, old["import_id"]])[0]["n"]
            return registered

        def compare_bookings(plan):
            # A newly paired reversal is no longer a posting but may not
            # appear in the held set. Compare physical coordinates while the
            # plan is open so only genuinely unsupported amounts stay open.
            if len(plan["rows"]) < counted() or _counted_among(case_id, old["import_id"], held):
                balanced.update(_balanced_coordinates(plan))
                disputed.extend(_unproved_bookings(case_id, old["import_id"], plan["records"], balanced=balanced))

        preview = imports._upload_sync(gives_way or threading.Event(), case_id, stream, old["filename"], surface,
                                       redo_probe_of=old["import_id"], replacing=replacing, held_out=held,
                                       compare_bookings=compare_bookings)
        preview = _headings(case_id, preview, surface)
    new_id = preview["import_id"]
    try:
        imports.share_original(old, new_id)
        kept = json.loads(db.q_raw("select request_json from import_sessions where import_id=?", [new_id])[0]["request_json"] or "{}")
        if imports.pdf_cut_short(kept):
            # A PDF was not read to its end this time: never settled as this generation's reading.
            raise ServiceError(409, imports.PDF_INTERRUPTED, imports._errors[imports.PDF_INTERRUPTED])
        mapped, other_side = preview.get("mapping") == frozen.get("mapping"), _adds_the_other_side(frozen.get("mapping"), preview.get("mapping"))
        lacking = ServiceError(409, ONE_SIDE, "旧的合计缺少收入或支出一侧，请重新导入这份原件")
        # Rows formerly passed over as zero whose sum now shows as unread take no answer once imported: the user imports again.
        unread = imports._one_side_waits(preview.get("table_summary") or {}) and (
            preview["table_summary"]["reason_counts"]["missing_amount"] > db.q_raw(
                "select count(*) n from import_records where case_id=? and source_id=? and reason_code='missing_amount'",
                [case_id, old["import_id"]])[0]["n"])
        # A payment the case counts is never taken out on the program's own word: it stays, and the original is listed.
        # What only the write can tell, it tells there (``_lost_record_numbers``).
        reading = (preview.get("table_summary") or {}).get("accepted")
        shortfall = 0 if reading is None else counted() - reading
        fewer = (shortfall > 0 and (not balanced or bool(disputed) or shortfall > len(balanced))
                 or _counted_among(case_id, old["import_id"], held - balanced))
        if (preview.get("automatic") is not True or fewer or preview.get("mode") != frozen.get("mode")
                or not (mapped or other_side) or _new_mapped_column(preview, old) or unread):
            if other_side:
                refusal = lacking
            elif unread:
                refusal = ServiceError(409, ZERO_ROWS, "原先按零金额略过的行写有未认定的数，请重新导入这份原件核对")
            elif fewer and preview.get("automatic") is True and mapped and preview.get("mode") == frozen.get("mode"):
                raise _LostPayments(disputed)
            else:
                refusal = ServiceError(409, "reread_needs_review", "新版本读法需要人工核对这份原件的映射")
            # Even an entirely held preview can contradict an old booking.
            # Keep its more specific public reason and private effect together.
            if fewer:
                raise _LostPayments(disputed, refusal)
            raise refusal
        evidence = preview.get("ready_evidence") or preview.get("layout_review") or {}
        revision = evidence.get("revision") if surface == "v1" else None
        # The user's own-account choice is read again; main marks are kept as they are.
        body = CommitRequest(mode=preview["mode"], mapping=preview["mapping"], mark_accounts=[],
                             self_accounts=frozen.get("self_accounts") or [],
                             **({"ready_revision": revision} if revision else {}),
                             **({"reference_policy": frozen["reference_policy"]} if frozen.get("reference_policy") else {}))
        with db.transaction():
            # No longer a probe once committed as the re-read's own session, in one step.
            stored = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                         [new_id])[0]["request_json"] or "{}")
            stored.pop(imports._REDO_PROBE_OF, None)
            db.x("update import_sessions set request_json=? where import_id=?",
                 [imports._json(stored) if stored else None, new_id])
            imports._commit(case_id, new_id, body, surface, start=False,
                            extra={imports.UPGRADE_REREAD_KEY: old["import_id"]})
        records = int((preview.get("stats") or {}).get("total") or 0)
        if other_side:
            # The user chose none of these columns, and the original may only gain rows: any other change is theirs to see.
            with db._lock:
                session = db.q_raw("select * from import_sessions where import_id=?", [new_id])[0]
            parsed = imports._parse_committed(session, json.loads(session["request_json"]))
            try:
                if not _keeps_every_row(case_id, old, parsed):
                    raise lacking
            finally:
                imports._close_staging(parsed)
        if budget[0] < records:
            return new_id, None, held  # parsed at its write, then released
        budget[0] -= records
        with db._lock:
            session = db.q_raw("select * from import_sessions where import_id=?", [new_id])[0]
        # Parsed here, outside the write lock; the plan is held until the write.
        return new_id, imports._parse_committed(session, json.loads(session["request_json"])), held
    except BaseException:
        with db.transaction():
            _retire(new_id)
        imports.purge_deleted_case_uploads()
        raise


def _sharing_sources(case_id, sources):
    """{source: the sources among ``sources`` that registered one of its tables from the same bytes}."""
    ids = sorted(source["import_id"] for source in sources)
    found = {}
    for row in db.q_raw("""
            with tables as (select source_id,sha256 from import_members where case_id=? and role in ('table','transaction')
                              and source_id in (select unnest(?::varchar[])))
            select distinct a.source_id,b.source_id other from tables a join tables b using(sha256) where a.source_id<>b.source_id""",
            [case_id, ids]):
        found.setdefault(row["source_id"], set()).add(row["other"])
    originals = {}
    for source in sources:
        originals.setdefault((source["sha256"], source["size_bytes"]), []).append(source["import_id"])
    for same in originals.values():
        for source in same if len(same) > 1 else ():
            found.setdefault(source, set()).update(set(same) - {source})
    return found


def _active_originals(case_id):
    """Every registration that stands in the case, whether or not it can be read again."""
    return db.q_raw("""select s.source_id import_id, s.sha256, s.size_bytes from import_sources s
                       join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id and o.active
                       where s.case_id=?""", [case_id])


def _held_at_write(case_id, import_id):
    """The original rows the write left for review."""
    from .imports import HELD_DISPOSITIONS
    return {(row["member_path"], int(row["source_row"])) for row in db.q_raw(
        """select distinct member_path, source_row from import_records
           where case_id=? and source_id=? and disposition in (select unnest(?::varchar[]))""",
        [case_id, import_id, list(HELD_DISPOSITIONS)])}


def _counted_beside(case_id, import_id):
    """The original rows the write left waiting because another file counts the same payment, the other way."""
    from .import_posting_overlap import BALANCED_REASON
    return {(row["member_path"], int(row["source_row"])) for row in db.q_raw(
        "select member_path, source_row from import_records where case_id=? and source_id=? and reason_code=?",
        [case_id, import_id, BALANCED_REASON])}


def _by_balance_first(prepared):
    """The files in the order they are written: of two that print one payment both ways, the one whose balances say how
    it moved comes before the one that waited for it, and counts it."""
    from .import_posting_overlap import BALANCED_HERE, BALANCED_REASON, HOLD_REASONS
    ids, place = [new_id for _, new_id, *_ in prepared], {}
    for row in db.q_raw("select import_id,request_json from import_sessions where list_contains(?::varchar[],import_id)", [ids]):
        request = json.loads(row["request_json"] or "{}")
        place[row["import_id"]] = (0 if request.get(BALANCED_HERE) else
                                   2 if BALANCED_REASON in request.get(HOLD_REASONS, {}).values() else 1)
    return sorted(prepared, key=lambda item: place[item[1]])


def _counted_rows(case_id, import_ids):
    """{source: its original rows that count, or repeat a counted posting}."""
    found = {}
    for row in db.q_raw("""select distinct source_id, member_path, source_row from import_records
                           where case_id=? and source_id in (select unnest(?::varchar[])) and disposition in ('imported','duplicate')""",
                        [case_id, sorted(import_ids)]):
        found.setdefault(row["source_id"], set()).add((row["member_path"], int(row["source_row"])))
    return found


def _queue_folder(path):
    """Inside a transaction: a revision folder no longer needed, deleted after the commit."""
    if path:
        db.x("insert or ignore into reread_folder_gc(path,registered_at) values (?,?)", [str(path), _now()])


def _revision_folder(path):
    """Whether a registered path is exactly ``<revisions>/<case id>/<32 hex digits>``, a real folder."""
    root = revision_root()
    try:
        relative = path.relative_to(root)
    except ValueError:
        return False
    parts = relative.parts
    return (len(parts) == 2 and parts[0].isdigit() and str(int(parts[0])) == parts[0] and bool(_FOLDER.fullmatch(parts[1]))
            and not path.is_symlink() and not path.parent.is_symlink() and not root.is_symlink())


def _drain_folders():
    """Delete the queued revision folders, then their queue rows; by registration only, and
    only a path of the revision layout itself (review L9): anything else is never deleted."""
    for row in db.q_raw("select path from reread_folder_gc"):
        path = Path(row["path"])
        inside = _revision_folder(path)
        if inside:
            shutil.rmtree(path, ignore_errors=True)
            try:
                path.parent.rmdir()
            except OSError:
                pass  # another revision of the case is still there
        if not inside or not path.exists():
            with db.transaction():
                db.x("delete from reread_folder_gc where path=?", [row["path"]])


def _retire(import_id):
    """Inside a transaction: drop a re-read session that never completed. Its copy of the
    original is deleted by registration after commit (imports.purge_deleted_case_uploads)."""
    from . import imports
    imports.import_preview_cache.discard(import_id)
    rows = db.q_raw("select suffix,sha256 from import_sessions where import_id=? and result_json is null and stage<>'done'",
                    [import_id])
    if rows:
        db.x("insert or ignore into import_file_gc(import_id,suffix,sha256,delete_after) values (?,?,?,?)",
             [import_id, rows[0]["suffix"], rows[0]["sha256"], _now()])
        db.x("delete from import_sessions where import_id=?", [import_id])


class _NeedsReview(Exception):
    """The write found rows to hold that its preview did not: nothing is written."""


# What a write may refuse in one original alone: it holds a file another registration holds under
# another scope, or a PDF in it was not read to its end this time.
_REFUSALS = frozenset(("evidence_context_overlap", "historical_evidence_overlap", "pdf_read_interrupted"))


class _Refused(Exception):
    """The write refused one original (source, reason) that its preview accepted: nothing is written yet."""


def _record_count(case_id):
    return db.q_raw("select count(*) n from import_records where case_id=?", [case_id])[0]["n"]


# A write this large (5 KiB per journal row, as serial_write) asks the local
# models to make way when it cannot borrow its full headroom.
LARGE_WRITE_BYTES = 2 * 1024**3


def large_write(case_id, *, incoming=0):
    return (_record_count(case_id) + incoming) * 5120 >= LARGE_WRITE_BYTES


# On a computer too small for all the models at once, from this many journal rows: a real archive of 325,082
# transactions took 4.4 GB, which does not fit beside a loaded review model.
SMALL_COMPUTER_ROWS = 100_000


def models_give_way(case_id, *, incoming=0):
    """How an import, a withdrawal, a re-read, a package restore or the account reading after it asks the local models for their memory
    (db.memory_headroom ``relieve``): on a small computer whatever is free when it starts. A single decision keeps
    ``large_write``: stopping and loading the models for each adopted answer would cost more than it frees."""
    if db._relief_always and _record_count(case_id) + incoming >= SMALL_COMPUTER_ROWS:
        return db.GIVE_WAY
    return large_write(case_id, incoming=incoming)


def serial_write(case_id, limit, *, incoming=0):
    """Budget 5 KiB per journal row before allowing parallel import workers."""
    return (_record_count(case_id) + incoming) * 5120 >= limit


def _large(case_id):
    """Too large to re-read without the user's word until case packages split large tables (F61)."""
    return 2 * _record_count(case_id) > PACKAGE_SAFE_RECORDS


def snapshot_sources(case_id):
    """The registrations the case's snapshot can put back; None where it cannot be read."""
    rows = db.q_raw("select snapshot_dir from case_rereads where case_id=? and snapshot_dir is not null", [case_id])
    if not rows:
        return set()
    # A failed read ends the transaction it is made in, which here is the user's own write.
    with db.con().cursor() as beside:
        try:
            return {source for source, in beside.execute(
                f"select source_id from read_parquet({_quoted(Path(rows[0]['snapshot_dir']) / 'import_sources.parquet')})").fetchall()}
        except duckdb.Error:
            return None


def over_package_limit(case_id):
    """Whether the case's journals, as they stand, are more than one package member holds."""
    return _record_count(case_id) > PACKAGE_SAFE_RECORDS


def _memory_failure(row):
    # The failed receipt survives the user's request to retry (state pending).
    return json.loads(row.get("summary_json") or "{}").get("error") in ("MemoryError", "OutOfMemoryException")


def _withdraw_originals(case_id, batches, *, serial=False):
    """One projection for the transient withdrawals of an untouched ledger.

    No new import reads the case between these withdrawals. Shared postings
    still transfer to the next active source one batch at a time. A canvas,
    main account or judgment can depend on intermediate facts: in that case
    retain the ordinary withdrawal path, including each trace refresh.
    """
    from . import imports, trial_pair_decision

    state = ("main_accounts", "tracked_flows", "untracked_flows", "trace_requests", "trace_pending",
             "trace_verifications", "trace_judgments", "trace_party_refusals", "trace_status", "trace_unfinished",
             "mirror_decisions", "same_side_decisions")
    # Older accepted settlement pairs are replayed from event evidence.
    # An intermediate withdrawal can invalidate that earlier decision.
    if (len(batches) < 2
            or any(db.q_raw(f"select 1 from {table} where case_id=? limit 1", [case_id]) for table in state)
            or db.q_raw("""select 1 from resolved_events where case_id=?
                           and json_extract_string(evidence_json,'$.policy')=? limit 1""",
                        [case_id, trial_pair_decision.POLICY])):
        for batch in batches:
            imports._withdraw_batch(case_id, batch)
        return False
    from .. import account_keys, counterparty_copies, event_resolution, evidence_resolution

    # Each replacement needs a current identity projection for its own
    # receipt. Only the final event projection is observed on an untouched
    # case. Retaining intermediate generations until commit can exhaust
    # the write budget. A prior fold or card alias may affect later reads.
    defer_events = serial and not any(
        db.q_raw(f"select 1 from {table} where case_id=? limit 1", [case_id])
        for table in ("mirror_decision_members", "same_side_decision_members", "mirror_card_aliases", "mirror_card_ends"))
    for batch in batches:
        imports._withdraw_batch(case_id, batch, defer_projection=True)
    analysis_snapshot.invalidate(case_id)
    if defer_events:
        # The serial path reads raw accounts and source postings before
        # the first replacement. There is no receipt or event projection
        # for the transient withdrawal. Each replacement still resolves
        # identities before issuing its own receipt, in this transaction.
        counterparty_copies.refresh(case_id)
        account_keys.refresh(case_id)
    else:
        evidence_resolution.rebuild(case_id)
        event_resolution.rebuild(case_id, force_full=True)
    return defer_events


def reread_case(case_id, *, to_the_end=False):
    """Re-read one case; returns ``current``, ``unchanged``, ``waiting``, ``review``, ``deferred`` or ``failed``,
    or, unless ``to_the_end``, ``gave_way`` when the user waited for it: the case is as it was, to be read again.

    A case this generation already read is read again only for originals that were unreadable
    then and are back (``_due``): that is the same upgrade. It keeps the case's state, its
    snapshot from before this generation and its revert, and a revert undoes both reads.
    """
    gives_way = _GivesWay(None if to_the_end else threading.Event())
    left = {}
    with import_progress.reporting(gives_way):
        while isinstance(outcome := _reread_pass(case_id, gives_way, left), _Refused):
            left[outcome.args[0]] = outcome.args[1:]
    return outcome


def _reread_pass(case_id, gives_way, left):
    """One read and write of a case, as ``reread_case``, or the ``_Refused`` original it met.

    ``left``: {source: (reason, optional affected records)} the write of an earlier pass refused; they are listed and the rest is read.
    """
    from . import imports
    with db._lock:
        row = _row(case_id) or {}
        restoring = (row.get("generation") or 0) >= REREAD_GENERATION
        if _busy(case_id):
            # A read back finds the case busy: it is due again at the next start (its originals are
            # still listed), and the panel does not wait for it meanwhile.
            _set(case_id, **({"restore_due": False} if restoring else {"state": "waiting"}))
            return "waiting"
        if not restoring and not row.get("forced") and _large(case_id):
            _set(case_id, state="deferred")
            return "deferred"
        sources, missing = _candidates(case_id)
        selected = _candidate_ids((sources, missing))
        # A missing copy would pin its former flows. Keep this group due
        # so the existing restoration path rebinds it when the copy returns.
        unavailable = {(source["sha256"], source["size_bytes"]) for source in missing}
        sources = [source for source in sources if (source["sha256"], source["size_bytes"]) not in unavailable]
        previous = row
        # Added to the revision of this generation (its snapshot stays the one revert point).
        appending = restoring and previous.get("state") == "current" and bool(previous.get("snapshot_dir"))
        with db.transaction():
            if restoring:
                _set(case_id, restore_due=True, progress_done=0, progress_total=len(sources))
            else:
                _set(case_id, state="running", progress_done=0, progress_total=len(sources),
                     attempts=(row.get("attempts") or 0) + 1)
    # An original that cannot be read now is listed as unreadable under this generation; the case
    # records this generation as always (it schedules, and names what a revert declines). A start
    # reads such an original again once it is back, only after a re-read that finished (``_due``).
    prepared, skipped, staging = [], [_review_item(old, MISSING) for old in missing], None
    sharing, together = _sharing_sources(case_id, sources), set()
    # Retry under the same memory cap. Keep just the plan being written and
    # avoid parallel query buffers, still committing all originals together.
    low_memory = previous.get("state") in ("pending", "waiting", "failed") and _memory_failure(previous)
    budget = [0 if low_memory else _PARSED_RECORDS]
    try:
        for done, old in enumerate(sources, 1):
            if refusal := left.get(old["import_id"]):
                skipped.append(_review_item(old, refusal[0], affected=refusal[1] if len(refusal) > 1 else None))
                continue
            itself = frozenset({old["import_id"]})
            copies = itself | {source for source in sharing.get(old["import_id"], ()) if source not in left}
            try:
                try:
                    prepared.append((old, *_prepare(case_id, old, itself, budget, gives_way.asked)))
                except ServiceError as error:
                    gives_way.check()
                    if error.code not in _REFUSALS and error.code not in ("reread_needs_review", ONE_SIDE, ZERO_ROWS, LOSES) or copies == itself:
                        raise
                    # Registrations of one file, alone or in an archive, refuse or
                    # hold each other's former reading: they are replaced together.
                    prepared.append((old, *_prepare(case_id, old, copies, budget, gives_way.asked)))
                    together.add(old["import_id"])
            except ServiceError as error:
                gives_way.check()  # its reading was cut short: that says nothing about the original
                skipped.append(_review_item(old, error.code, affected=error.records if isinstance(error, _LostPayments) else None))
            with db.transaction():
                _set(case_id, progress_done=done)
            gives_way.check()
            time.sleep(0)  # yield to request threads between originals
        if not prepared:
            raise _Unchanged()
        directory = Path(previous["snapshot_dir"]) if appending else revision_root() / str(case_id) / uuid.uuid4().hex
        if not appending:
            staging = directory
            with db.transaction():
                _set(case_id, staging_dir=str(staging))
        # The write keeps the case's new and withdrawn rows in one transaction: it runs under
        # the memory headroom (db.memory_headroom), reset whichever way it ends.
        # Parallel Parquet writers each retain input buffers. At 480k
        # journal rows they exhausted 2 GiB even with 2048-row groups.
        # Budget 5 KiB per record for parallel work, or serialize the write.
        from .. import case_reversals, event_resolution
        with (db.memory_headroom("upgrade_reread", relieve=models_give_way(case_id) or True) as limit, _rolled_back_cleanly(),
              db.import_transaction(single_thread=(serial := low_memory or serial_write(case_id, limit))) as connection):
            old_ids = [old["import_id"] for old, *_ in prepared]
            new_ids = [new_id for _, new_id, *_ in prepared]
            now = _row(case_id) or {}
            # A copy can finish importing between preview and write, even
            # when every selected registration is still active.
            # A revert finished meanwhile wins (review M-4).
            if (_busy(case_id, new_ids) or _candidate_ids(_candidates(case_id)) != selected
                    or restoring and (now.get("state") != previous.get("state")
                                      or (now.get("declined_generation") or 0) >= REREAD_GENERATION)):
                raise _Moved()
            try:
                with gives_way.writing(connection):
                    _hold(case_id, dict(zip(old_ids, new_ids)))
                    if not appending:
                        _snapshot(case_id, staging)
                    # A file also registered by a source that keeps its former reading: its rows would
                    # wait beside that source's, and go with it when it is withdrawn.
                    beside = _sharing_sources(case_id, _active_originals(case_id))
                    counted = _counted_rows(case_id, [source for source in old_ids if beside.get(source, set()) - set(old_ids)])
                    # An appended mapping lives in the previous snapshot directory.
                    # Complete event checks before writing into that retained tree.
                    defer_events = _withdraw_originals(
                        case_id, [old["batch_id"] for old, *_ in prepared], serial=serial and not appending)
                    own_retained_flows(case_id)
                    held = []
                    prepared[:] = _by_balance_first(prepared)
                    for index, (old, new_id, parsed, expected) in enumerate(prepared):
                        prepared[index] = (old, new_id, None, expected)  # the write owns and releases it
                        try:
                            if defer_events:
                                imports._run(new_id, parsed, defer_events=True)
                            else:
                                imports._run(new_id, parsed)
                        except ServiceError as error:
                            if error.code not in _REFUSALS:
                                raise
                            raise _Refused(old["import_id"], error.code) from None
                        stage = db.q_raw("select stage,error_code from import_sessions where import_id=?", [new_id])[0]
                        if stage["stage"] != "done" and stage["error_code"] in _REFUSALS:
                            raise _Refused(old["import_id"], stage["error_code"])
                        if stage["stage"] != "done":
                            raise RuntimeError(f"re-read import ended {stage['stage']} {stage['error_code']}")
                        # By original row, not by number: a row held now that its preview accepted
                        # needs the user, even when as many others were released (review L4).
                        waiting = _held_at_write(case_id, new_id)
                        # The public reason and the economic impact are
                        # independent. Record both before the rollback
                        # removes the comparison tables. A balanced exception
                        # covers its own original coordinates only.
                        lost = _lost_record_numbers(case_id, old["import_id"], new_id)
                        if waiting & expected & counted.get(old["import_id"], set()):
                            raise _Refused(old["import_id"], "reread_needs_review", lost or None)
                        if found := waiting - expected - _counted_beside(case_id, new_id):
                            if old["import_id"] in together:
                                # A source it was to be replaced with stays as it was read.
                                raise _Refused(old["import_id"], "reread_needs_review", lost or None)
                            held.append(_review_item(old, "reread_held_at_write", len(found), affected=lost or None))
                        elif lost:
                            raise _Refused(old["import_id"], LOSES, lost)
                    if held:
                        raise _NeedsReview(held)
                    if defer_events and case_reversals.concerned(case_id):
                        # What a reversal of another file takes back is part of what the re-read changed.
                        event_resolution.rebuild(case_id, force_full=True)
                    _follow(case_id)
                    summary = _diff()
                    if not _changed(summary):
                        raise _Unchanged(_labels(), _identity_cells_read(directory))
                    summary.pop("_read")
                    _carry_over(case_id)
                    mapping = _write_mapping(directory, previous.get("mapping_file") if appending else None)
                    lost = db.q_raw("""select count(distinct m.flow_id) n from mirror_decision_members m
                        where m.case_id=? and m.flow_id in (select flow_id from reread_bflows)
                          and not exists (select 1 from flows f where f.case_id=m.case_id and f.id=m.flow_id)""", [case_id])[0]["n"]
                    from .import_posting_overlap import PAGE_ANSWER_REASON
                    # An answer that stands although the original speaks against it.
                    lost += db.q_raw("""select count(*) n from import_records where case_id=? and source_id in (select unnest(?::varchar[]))
                        and contains(details_json->>'reason',?)""", [case_id, new_ids, PAGE_ANSWER_REASON])[0]["n"]
            except BaseException as error:
                _release(error)
                raise
            _release()
            if defer_events:
                # Still in the same write transaction. All changed sources,
                # including corrected links, must participate before publish.
                with gives_way.writing(connection):
                    event_resolution.rebuild(case_id, force_full=True)
            summary.update(verdicts_to_confirm=lost, skipped_sources=_public_reviews(skipped), generation=REREAD_GENERATION,
                           sessions=new_ids, completed_at_utc=_now().isoformat(timespec="seconds") + "Z")
            if appending:
                summary = _combined(json.loads(previous["summary_json"]), summary)
            analysis_snapshot.invalidate(case_id)
            issued = analysis_snapshot.revision(case_id)
            if previous.get("snapshot_dir") and not appending:
                _queue_folder(previous["snapshot_dir"])
            _set(case_id, replaced_sources=old_ids, generation=REREAD_GENERATION, state="current",
                 snapshot_dir=str(directory), staging_dir=None,
                 summary_json=json.dumps(summary, ensure_ascii=False), write_revision=issued, issued_revision=issued,
                 progress_done=len(sources), attempts=0, forced=False, restore_due=False, mapping_file=mapping,
                 tracked_digest=_tracked_digest(case_id), review_json=json.dumps(skipped, ensure_ascii=False),
                 **({} if appending else {"code_identity": imports.code_identity()}))
        _drain_folders()
        # Committed: the case's running background decision is cut and asked again.
        from .decisions import queue as decision_queue
        decision_queue.source_changed(case_id)
        if tracing.needs_refresh(case_id):
            tracing.refresh_later(case_id)
        return "current"
    except _Unchanged as unchanged:
        # The cells file lives in the staging folder _discard queues for deletion: read it first.
        cells = unchanged.args[1] if len(unchanged.args) > 1 else None
        with db.transaction():
            # Nothing persisted changes: the generation is recorded, any earlier revision stays as it was.
            # The originals read alike are marked read under this generation, in place; a source whose
            # reading label alone differs records the current one, without rewriting a record (review 中1).
            _mark_read(case_id, [old for old, *_ in prepared], unchanged.args[0] if unchanged.args else (), cells)
            verified = {old["import_id"] for old, *_ in prepared}
            if restoring:  # the same upgrade: its state, snapshot and revert stay as they are
                _set(case_id, verified_sources=verified, restore_due=False, progress_done=len(sources),
                     review_json=json.dumps(skipped, ensure_ascii=False))
            else:
                state = previous.get("state") if previous.get("state") in ("current", "reverted") else "none"
                _set(case_id, verified_sources=verified, generation=REREAD_GENERATION, staging_dir=None,
                     attempts=0, forced=False, state=state, progress_done=len(sources), review_json=json.dumps(skipped, ensure_ascii=False),
                     **_unreachable(previous, state))
        _discard(prepared, staging)
        _drain_folders()
        return "unchanged"
    except _NeedsReview as reasons:
        _discard(prepared, staging)
        with db.transaction():
            # Not one source of the case is written: the user reviews before any new reading applies.
            if appending:
                _set(case_id, restore_due=False, review_json=json.dumps([*skipped, *reasons.args[0]], ensure_ascii=False))
            else:
                _set(case_id, generation=REREAD_GENERATION, staging_dir=None, state="review", attempts=0, forced=False,
                     restore_due=False, review_json=json.dumps([*skipped, *reasons.args[0]], ensure_ascii=False),
                     **_unreachable(previous, "review"))
        _drain_folders()
        return "review"
    except _Refused as refused:
        # Only this original meets another one's new rows: it is listed, and the rest is read without it.
        _discard(prepared, staging)
        with db.transaction():
            if not restoring:
                _set(case_id, staging_dir=None, state=previous.get("state") or "pending", attempts=previous.get("attempts") or 0)
        _drain_folders()
        return _Refused(*refused.args)  # Without its traceback, which holds what this pass parsed.
    except _Moved:
        _discard(prepared, staging)
        with db.transaction():
            if restoring:
                _set(case_id, restore_due=False)
            else:
                _set(case_id, staging_dir=None, state="waiting", attempts=0)
        return "waiting"
    except (foreground.GaveWay, imports._PreviewCancelled):
        _discard(prepared, staging)
        with db.transaction():
            # As it was before this attempt; the worker reads it again (``_drain``), or the next start does.
            # What the user waited for may have been its deletion.
            if not restoring and db.q_raw("select 1 from cases where id=?", [case_id]):
                _set(case_id, staging_dir=None, state="pending", attempts=previous.get("attempts") or 0, progress_done=0)
        return "gave_way"
    except Exception as error:
        diagnostics.record("import_failed", error=error, code="upgrade_reread_failed")
        _discard(prepared, staging)
        with db.transaction():
            if appending:
                # The revision of this generation and its revert stay; the originals that came back are
                # listed as not read again, and are not retried at every start.
                _set(case_id, restore_due=False, review_json=json.dumps(
                    [*skipped, *(_review_item(old, RESTORE_FAILED) for old, *_ in prepared)], ensure_ascii=False))
            else:
                _set(case_id, generation=REREAD_GENERATION, staging_dir=None, state="failed", attempts=0, forced=False,
                     restore_due=False, summary_json=json.dumps({"error": type(error).__name__}, ensure_ascii=False),
                     **_unreachable(previous, "failed"))
        _drain_folders()
        return "failed"


def _write_mapping(directory, earlier):
    """Inside the write: the file mapping every flow of the case now back to the flow it replaced
    before this generation; a read added to the revision composes with the earlier mapping."""
    name = f"mapping-{uuid.uuid4().hex}.parquet"
    pairs = "select new_id, old_id from reread_pairs where old_id<>new_id"
    if earlier:
        first = _quoted(directory / earlier)
        pairs = f"""with r as ({pairs}), m0 as (select new_id, old_id from read_parquet({first}))
            select r.new_id, coalesce(m0.old_id, r.old_id) old_id from r left join m0 on m0.new_id=r.old_id
            union all select new_id, old_id from m0 where new_id not in (select old_id from r)"""
    db.con().execute(f"copy ({pairs}) to {_quoted(directory / name)} (format parquet, row_group_size {_ROW_GROUP})")
    return name


def _combined(earlier, later):
    """The summary of this generation's revision with a read of originals that came back added."""
    from decimal import Decimal
    combined = {**earlier, "restored": True, "completed_at_utc": later["completed_at_utc"],
                "skipped_sources": later["skipped_sources"],
                "sessions": [*earlier.get("sessions", []), *later.get("sessions", [])]}
    for key in ("added", "removed", "changed", "display", "other", "sources", "total", "verdicts_to_confirm"):
        combined[key] = (earlier.get(key) or 0) + (later.get(key) or 0)
    currencies = {entry["currency"]: dict(entry) for entry in earlier.get("by_currency", [])}
    for entry in later.get("by_currency", []):
        into = currencies.setdefault(entry["currency"], {"currency": entry["currency"], "added": 0, "removed": 0, "changed": 0,
                                                         "added_amount": "0.00", "removed_amount": "0.00"})
        for key in ("added", "removed", "changed"):
            into[key] += entry[key]
        for key in ("added_amount", "removed_amount"):
            into[key] = format(Decimal(into[key]) + Decimal(entry[key]), ".2f")
    combined["by_currency"] = [currencies[key] for key in sorted(currencies)]
    combined["rows"] = [*earlier.get("rows", []), *later.get("rows", [])][:_SAMPLES]
    return combined


_IDENTITY_COLUMNS = ("record_no", "side", "account_column", "account_value", "card_column", "card_value",
                     "joined_column", "joined_value", "joined_shape", "key_from", "others_json")


def _identity_cells_read(directory):
    """The identity cells the re-read wrote for its replaced sources, kept past the rollback.

    Exported by the engine (never read into Python) to a file in this re-read's
    own working directory, which its end and the start's recovery clear: a
    source read alike keeps its records, numbered as before, and takes these
    cells in place (_mark_read)."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"identity-cells-{uuid.uuid4().hex}.parquet"
    columns = ",".join(f"c.{column}" for column in _IDENTITY_COLUMNS)
    literal = path.as_posix().replace("'", "''")  # COPY takes no parameter for its target
    db.x(f"""copy (select p.old_source source_id,{columns} from reread_sources p join import_identity_cells c
                   on c.case_id=p.case_id and c.source_id=p.new_source where p.replaced)
             to '{literal}' (format parquet, compression zstd)""")
    return path


def _mark_read(case_id, originals, labels, cells=None):
    """Inside a transaction: these registrations read as this generation reads them.

    Written after the compared write rolled back, in a transaction of its own (DuckDB has no
    savepoint to keep it in that one): the write lock is released in between, so a label is
    recorded only on a registration still active; at worst a registration withdrawn meanwhile
    keeps its old label, with no effect on the case's facts."""
    from . import imports
    # The identity cells of a source read alike, written in place by the engine: its records stand as
    # they were. Only a registration still active takes them.
    if cells is not None:
        try:
            columns = ",".join(_IDENTITY_COLUMNS)
            active = """exists (select 1 from import_source_operations o
                         where o.case_id=? and o.source_id=x.source_id and o.active)"""
            path = Path(cells).as_posix()
            content = f"select count(*) n,sum(hash(source_id,{columns})) h from import_identity_cells where case_id=?"
            before = db.q_raw(content, [case_id])
            db.x(f"""delete from import_identity_cells where case_id=? and source_id in
                     (select distinct x.source_id from read_parquet(?) x where {active})""", [case_id, path, case_id])
            db.x(f"""insert into import_identity_cells(case_id,source_id,{columns})
                     select ?,x.source_id,{columns} from read_parquet(?) x where {active}""", [case_id, path, case_id])
            # A counterparty cell can now be read as the own number of its row, and what a waiting row writes of itself
            # is kept for one revision (ledger_navigation._of_case).
            from app import analysis_snapshot, own_transfers
            if own_transfers.refresh(db.con(), case_id) or db.q_raw(content, [case_id]) != before:
                analysis_snapshot.invalidate(case_id, refresh_source_index=False)
        finally:
            Path(cells).unlink(missing_ok=True)
    for source_id, reading in labels:
        db.x("""update import_sources set readings_json=? where case_id=? and source_id=? and exists (select 1
                from import_source_operations o where o.case_id=? and o.source_id=? and o.active)""",
             [reading, case_id, source_id, case_id, source_id])
    for old in originals:
        current = db.q_raw("select request_json from import_sessions where import_id=?", [old["import_id"]])
        request = json.loads(current[0]["request_json"] or "{}") if current else None
        if request is not None and "mode" in request:
            request.pop(_PENDING_COPY, None)
            db.x("update import_sessions set request_json=? where import_id=?",
                 [imports._json({**request, imports.GENERATION_KEY: REREAD_GENERATION}), old["import_id"]])


def _unreachable(previous, state):
    """Inside a transaction: a previous revision's snapshot no state can restore any more is queued
    for deletion (review L2); only ``current`` offers a revert."""
    if state == "current" or not previous.get("snapshot_dir"):
        return {}
    _queue_folder(previous["snapshot_dir"])
    return {"snapshot_dir": None}


def _review_item(old, reason, rows=None, *, affected=None):
    return {"source_id": old["import_id"], "filename": old["filename"], "reason": reason,
            **({"rows": rows} if rows is not None else {}),
            **({"_affected_records": affected} if affected is not None else {})}


def _public_reviews(items):
    """Only fields declared by RereadSkippedSource can cross the API boundary."""
    return [{k: item[k] for k in ("source_id", "filename", "reason", "rows") if k in item} for item in items]


def _money_reviews(row):
    # Older refusal records carry no usable row detail. Keep the source open
    # until a fresh reading, independent support or a withdrawal resolves it.
    held = {}
    for item in json.loads(row.get("review_json") or "[]"):
        if item["reason"] != LOSES and "_affected_records" not in item:
            continue
        source = item["source_id"]
        records = item.get("_affected_records")
        if not records:
            held[source] = None  # unknown coverage includes the whole source
        elif source not in held or held[source] is not None:
            held.setdefault(source, set()).update(records)
    return {key: sorted(rows) if rows else [] for key, rows in held.items()}


def has_pending_payment_review(case_id):
    """A package has neither retained originals nor the re-read journal needed to settle a disputed reading."""
    held = _money_reviews(_row(case_id) or {})
    return bool(held and db.q_raw("""select 1 from import_source_operations where case_id=? and active
        and source_id in (select unnest(?::varchar[])) limit 1""", [case_id, list(held)]))


def _support_stamp(source, suffix):
    from . import imports
    import stat

    try:
        info = imports._path(source, suffix).lstat()
        if stat.S_ISREG(info.st_mode):
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    except (OSError, ServiceError):
        pass
    return None


def support_is_current(stamps):
    return all(_support_stamp(*key) == value for key, value in stamps.items())


def _posting_proof(entry):
    """Compare all stated roles of a registered posting, not its amount or its digest alone."""
    from .. import source_ledger
    try:
        details = json.loads(entry["details_json"] or "{}")
        proof = json.loads(details.get(source_ledger.FIELD) or "{}")
        row = proof["row"]
        if (proof["kind"] != "financial" or proof["policy"] != source_ledger.POLICY or proof["issues"]
                or proof["direction"] not in ("in","out") or not row["self_account"] or not row["trade_no"]
                or not row["trade_time"] or not row["amount"] or not row["currency"]
                or not re.fullmatch("[0-9a-f]{64}", details.get("flow_sha256",""))
                or not all(key in row for key in source_ledger.FLOW_FIELDS)
                or details.get("trade_no_basis") not in (None,"source_transaction_id")):
            return None
        entries = json.loads(details["source_field_evidence"] or "[]")
        # The ordinary workbook profile records trade_no for both references,
        # without a trade_no_basis. Only a literal source serial column on
        # such a receipt can qualify here. Never infer one from a voucher.
        serials = [item for item in entries if item.get("field") == "trade_no" and (
            item.get("role") == "source_transaction_id" or
            (details.get("trade_no_basis") is None and item.get("role") == "trade_no"
             and item.get("column") == "交易流水号"))]
        if len(serials) != 1 or serials[0].get("raw") != row["trade_no"]:
            return None
        # Different printed column positions are expected across file formats.
        proof.pop("header_scope", None)
        return details["flow_sha256"], json.dumps(proof, sort_keys=True, ensure_ascii=False)
    except (ValueError, KeyError, AttributeError, TypeError):
        return None


def _other_carriers(case_id, impacted, reviews, stamps):
    """A later warning cannot remove a separately witnessed observation.

    Only original links to this very flow participate. Ignore copies of the
    same bytes, replayed interpretations, retired sources, older schemas,
    and incomplete or conflicting evidence. A warning remains on the original.
    """
    from collections import defaultdict
    from . import imports
    from .import_posting_overlap import SUPPORT_NOTE
    if not impacted:
        return set()
    # Multiple registrations of the same bytes cannot witness each other.
    # Keep their potentially large journal out of Python even on a full hold.
    # A review limited to specific records does not disqualify unrelated
    # records in that file. A source-wide warning still disqualifies all.
    available = db.q_raw("""select f.flow_id from flow_sources f
        join import_source_operations o using(case_id,source_id)
        join import_sources s using(case_id,source_id)
        where f.case_id=? and o.active and s.origin='upload' and f.disposition in ('imported','duplicate')
          and f.flow_id in (select unnest(?::bigint[]))
        group by f.flow_id having count(distinct s.sha256) > 1""", [case_id, sorted(impacted)])
    if not available:
        return set()
    selected = [item["flow_id"] for item in available]
    rows = db.q_raw("""select f.flow_id,f.source_id,r.record_no,r.details_json,r.disposition,
            s.sha256,m.sha256 member_digest from flow_sources f
        join import_records r on r.case_id=f.case_id and r.source_id=f.source_id
            and r.record_no=f.source_row and r.disposition=f.disposition
        join import_sources s on s.case_id=f.case_id and s.source_id=f.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        where f.case_id=? and f.flow_id in (select unnest(?::bigint[]))
          and r.disposition in ('imported','duplicate') and s.origin='upload'
          and exists(select 1 from import_source_operations o where o.case_id=f.case_id
            and o.source_id=f.source_id and o.active)""", [case_id, selected])
    affected, other = defaultdict(list), defaultdict(list)
    held = {source: set(positions) for source, positions in reviews.items()}
    for record in rows:
        flow, source = record["flow_id"], record["source_id"]
        if source in held and (not held[source] or record["record_no"] in held[source]):
            affected[flow].append(record)
        else:
            other[flow].append(record)
    checked = {}

    def verified(source):
        if source in checked:
            return checked[source]
        checked[source] = False
        try:
            session = imports._source_session(case_id, source)
            if session["stage"] != "done" or session["source_state"] != "retained":
                return False
            frozen = json.loads(session["request_json"] or "{}")
            [reading] = db.q_raw("""select parser_version source_parser,readings_json source_readings
                    from import_sources where case_id=? and source_id=?""", [case_id,source])
            if _needs_reading(frozen, reading) or not imports._fresh_upload_reproduces(session, frozen):
                return False
            key = source, session["suffix"]
            stamp = stamps[key] = _support_stamp(*key)
            if stamp is not None:
                imports._source(session)
                checked[source] = stamp == _support_stamp(*key)
        except (ServiceError, ValueError, KeyError, OSError, TypeError):
            return False
        return checked[source]

    supported = set()
    for flow, challenged in affected.items():
        wanted = [_posting_proof(one) for one in challenged]
        if not all(wanted) or len(set(wanted)) != 1:
            continue
        for helper in other.get(flow, ()):
            if not helper["sha256"] or not helper["member_digest"] or any(
                    not row["sha256"] or not row["member_digest"] or row["sha256"] == helper["sha256"]
                    or row["member_digest"] == helper["member_digest"] for row in challenged):
                continue
            if _posting_proof(helper) != wanted[0]:
                continue
            # Ordinary repeats or a note without the complete evidence cannot
            # supply a second, independent observation.
            if not any(row["disposition"] == "duplicate" and SUPPORT_NOTE in
                       (json.loads(row["details_json"]).get("reason") or "") for row in [helper,*challenged]):
                continue
            if verified(helper["source_id"]):
                supported.add(flow)
                break
    return supported


def disputed_payments(case_id, *, stamps=None):
    """Current payments supported only by a disputed old reading, in the caller's case snapshot."""
    rows = db.q_raw("select review_json from case_rereads where case_id=? and review_json is not null", [case_id])
    if not rows or not (reviews := _money_reviews(rows[0])):
        return set()
    # Use the journal identity, not the physical line alone. Joining the
    # disputed record relation once avoids a per-flow scan of a long list.
    keys = list(reviews)
    impacted = db.q_raw("""
        with active as (select distinct source_id from import_source_operations where case_id=? and active),
        holds as (select unnest(?::varchar[]) source_id, unnest(?::bigint[][]) positions),
        specific as (select source_id,unnest(positions) record_no from holds),
        affected as (
            select f.source_id,f.flow_id from flow_sources f join specific s
              on s.source_id=f.source_id and s.record_no=f.source_row where f.case_id=?
            union all
            select f.source_id,f.flow_id from flow_sources f where f.case_id=?
              and f.source_id in (select source_id from holds where len(positions)=0))
        select distinct f.flow_id from affected f join active a using(source_id)""",
        [case_id, keys, list(reviews.values()), case_id, case_id])
    flows = {r["flow_id"] for r in impacted}
    return flows - _other_carriers(case_id, flows, reviews, stamps if stamps is not None else {})


def _discard(prepared, staging):
    from . import imports
    with db.transaction():
        for _, new_id, *_ in prepared:
            _retire(new_id)
        if staging:
            _queue_folder(staging)
    imports.purge_deleted_case_uploads()
    for _, _, parsed, _ in prepared:
        imports._close_staging(parsed)
    _drain_folders()


def cleanup():
    """At start: remove what a stopped re-read left, by registration only.

    A re-read stopped once is tried again at this start; one stopped again is
    failed, shown to the user, and waits for "重新尝试".
    """
    from . import imports
    with db.transaction():
        for row in db.q_raw("select case_id,staging_dir,state,attempts from case_rereads where staging_dir is not null or state='running'"):
            _queue_folder(row["staging_dir"])
            if row["state"] != "running":
                _set(row["case_id"], staging_dir=None)
            elif (row["attempts"] or 0) >= 2:
                _set(row["case_id"], staging_dir=None, state="failed", attempts=0, generation=REREAD_GENERATION,
                     summary_json=json.dumps({"error": "interrupted"}, ensure_ascii=False))
            else:
                _set(row["case_id"], staging_dir=None, state="pending")
        for session in db.q_raw("select import_id,request_json from import_sessions where stage<>'done'"):
            if json.loads(session["request_json"] or "{}").get(imports.UPGRADE_REREAD_KEY):
                _retire(session["import_id"])
    imports.purge_deleted_case_uploads()
    _drain_folders()


def _mark_due():
    """Before the first screen: the cases this start will re-read show as pending at once. A case
    this generation already read, to be read again for originals that came back, keeps its state
    (and its revert): it is marked apart (review M-1)."""
    with db.transaction():
        for case_id in _due():
            row = _row(case_id) or {}
            if (row.get("generation") or 0) >= REREAD_GENERATION:
                _set(case_id, restore_due=True)
            elif row.get("state") not in ("running", "failed"):
                _set(case_id, state="pending", progress_done=0, progress_total=len(_eligible(case_id)))


# Files still listed hold the next case back this long after the import was last at work: a list the
# user left behind (its window closed, a question unanswered) does not put the re-read off for good.
QUEUED_IMPORT_LIMIT = 300.0


def _yield_to_user(gave_way=0, since=0.0, *, requested=True):
    """Before a case is taken: wait while the user writes, waits for an answer or imports; False when a
    case the user asks for meanwhile comes first (not unless ``requested``).

    One that gave way ``gave_way`` times, the last time at ``since``, also waits for a longer quiet.

    A case holds the write lock from withdrawing its old readings to its commit, and this worker
    would take the lock again before a request that waited for the last case got it.
    """
    from . import import_intake_queue
    while foreground.busy() or (time.monotonic() - foreground.imported_at < QUEUED_IMPORT_LIMIT
                                and import_intake_queue.unread()) or (
            gave_way and foreground.idle_for() < RETRY_AFTER[min(gave_way, len(RETRY_AFTER)) - 1]
            and time.monotonic() - since < RETRY_LIMIT):
        if requested and gave_way and _requeued:
            return False
        time.sleep(0.1)
    return True


def _drain():
    """Re-read every due case, one at a time, until none is due; the user goes before each (``_yield_to_user``).

    A case the user asks to re-read again while this runs ("apply") is taken
    up again even when this run already passed it; whether to stop is decided
    under the worker lock, the same lock "apply" queues under (review M-2).
    """
    global _running
    counts = {"reread": 0, "skipped": 0}
    seen, gave_way = set(), {}  # case -> how often it gave way, and when last
    while True:
        with _worker_lock:
            seen -= _requeued
            for case_id in _requeued:
                gave_way.pop(case_id, None)  # asked for by the user: at once
            _requeued.clear()
        due = sorted((case_id for case_id in _due() if case_id not in seen), key=lambda item: item in gave_way)
        if not due:
            _settle_pending()
            with _worker_lock:
                if _requeued:
                    continue
                if _running is threading.current_thread():
                    _running = None
                return counts
        for case_id in due:
            times, since = gave_way.get(case_id, (0, 0.0))
            if not _yield_to_user(times, since):
                break
            seen.add(case_id)
            if not db.q_raw("select 1 from cases where id=?", [case_id]):
                continue  # deleted meanwhile
            outcome = reread_case(case_id, to_the_end=True) if times >= len(RETRY_AFTER) else reread_case(case_id)
            if outcome == "gave_way":
                gave_way[case_id] = times + 1, time.monotonic()
                seen.discard(case_id)
                break
            counts["reread" if outcome in ("current", "unchanged") else "skipped"] += 1


def _settle(case_id, missing, **fields):
    """Inside a transaction: a case with nothing readable to read again is read as this generation
    reads it; registered originals unreadable now are listed (``source_missing``), and a start reads
    them once they are back (``_due``)."""
    _set(case_id, generation=REREAD_GENERATION, state="none", progress_done=0, progress_total=0,
         review_json=json.dumps([_review_item(old, MISSING) for old in missing], ensure_ascii=False), **fields)


def _settle_pending():
    """A case left pending with nothing readable to read again any more is settled, so its
    panel never waits for a run that will not come."""
    with db.transaction():
        for row in db.q_raw("select case_id from case_rereads where state='pending'"):
            sources, missing = _candidates(row["case_id"])
            if not sources:
                _settle(row["case_id"], missing)


def run_pending():
    """Re-read every due case once; never more than one case at a time."""
    if REREAD_GENERATION <= 0:
        return {"reread": 0, "skipped": 0}
    from . import imports
    case_derivation.settle_all()  # before the interrupted imports, which wait for their own case
    try:
        imports.wait_resumed()  # interrupted imports are redone first (F45)
    except Exception as error:  # noqa: BLE001 - the re-read still runs; each case checks for busy imports itself
        from app import diagnostics
        diagnostics.record("upgrade_reread_wait_failed", error=error)
    imports._await_first_screen()  # and the workbench's first screen is answered first
    cleanup()
    return _drain()


def _start(target, *args):
    """Start the worker unless one is running; a running one takes up what was queued meanwhile."""
    global _worker, _running
    with _worker_lock:
        if _running is not None:
            return False
        _running = _worker = threading.Thread(target=_work, args=(target, *args), daemon=True, name="upgrade-reread")
        _worker.start()
        return True


def _work(target, *args):
    global _running
    try:
        target(*args)
    finally:
        with _worker_lock:
            if _running is threading.current_thread():
                _running = None  # ended by a failure before its own check


def start_background():
    """Called after startup recovery: removes what a stopped re-read left, marks the due
    cases pending (before the first screen), then returns at once."""
    cleanup()
    if REREAD_GENERATION <= 0:
        return False
    _mark_due()
    return _start(run_pending)


def wait_idle(timeout=600):
    worker = _worker
    if worker is not None:
        worker.join(timeout)


def _require_case(case_id):
    if not db.q_raw("select 1 from cases where id=?", [case_id]):
        raise ServiceError(404, "case_not_found", "案件不存在")


def status(case_id):
    """Read from a committed snapshot: never waits for a re-read's write."""
    with db.read_snapshot():
        _require_case(case_id)
        row = _row(case_id) or {}
        state = row.get("state", "none")
        summary = json.loads(row["summary_json"]) if row.get("summary_json") and state in ("current", "reverted") else None
        if summary:
            summary.pop("sessions", None)
            if "skipped_sources" in summary:
                summary["skipped_sources"] = _public_reviews(summary["skipped_sources"])
        blocked = _blocked(case_id, row) if state == "current" else None
        review = _still_to_review(case_id, row)
        review += _restored_without_cells(case_id, {item["source_id"] for item in review if item["reason"] in (UNJUDGED, UNJUDGED_UNREADABLE)})
        message = _message(summary) if summary else _state_message(state)
        if state == "failed" and _memory_failure(row):
            message = "重读时内存不足，案件保持原样。重新尝试时将逐份解析原件，使用单线程写入。"
        rereadable = None
        if state == "review" and not [item for item in review if item["reason"] not in (UNJUDGED, UNJUDGED_UNREADABLE, WITHOUT_CELLS)]:
            message = REVIEWED  # the user went through every original the write held
            rereadable = len(_eligible(case_id))  # what "完成重读" reads again
        can_revert = state == "current" and blocked is None
        return {"case_id": str(case_id), "generation": REREAD_GENERATION, "state": state,
                "progress": {"done": row.get("progress_done", 0), "total": row.get("progress_total", 0)}
                if state in ("running", "pending") else None,
                "summary": summary, "message": message,
                "revert_available": can_revert, "revert_blocked": blocked,
                "revert_revision": row["write_revision"] if can_revert else None,
                "needs_review": review, "large": _large(case_id), "rereadable": rereadable,
                "restoring": bool(row.get("restore_due"))}


def _still_to_review(case_id, row):
    """The originals left for review whose registration is still the one the re-read left."""
    items = json.loads(row["review_json"]) if row.get("review_json") else []
    if not items:
        return []
    active = {item["source_id"] for item in db.q_raw("""select source_id from import_source_operations
        where case_id=? and active and source_id in (select unnest(?::varchar[]))""", [case_id, [item["source_id"] for item in items]])}
    # An original unreadable then and readable again now says so (the panel says what happens next).
    back = {source["import_id"] for source in _restored(case_id, row)} if any(
        item.get("reason") == MISSING for item in items) else set()
    items = [{**item, "reason": RESTORED} if item["reason"] == MISSING and item["source_id"] in back else item
             for item in items if item["source_id"] in active]
    if any(item["reason"] == UNJUDGED for item in items):
        from . import imports
        readable = {session["import_id"] for session in db.q_raw("""select * from import_sessions
            where case_id=? and import_id in (select unnest(?::varchar[]))""", [case_id, [item["source_id"] for item in items]])
                    if imports._source_available(session)}
        items = [{**item, "reason": UNJUDGED_UNREADABLE} if item["reason"] == UNJUDGED and item["source_id"] not in readable
                 else item for item in items]
    # The journal coordinates belong to this reading, never the public status or its API contract.
    return _public_reviews(items)


def cell_readers():
    """The readings whose files may have the cells their rows print accounts and cards in (import_identity_cells)."""
    from .. import table_import
    return sorted(table_import.READING_PROFILES)


def sources_without_cells(case_id):
    """The standing files that a case package written before those cells travelled brought (case_packages.WITHOUT_CELLS)."""
    return [row["source_id"] for row in db.q_raw("""select b.source_id from restored_without_cells b
        join import_source_operations o on o.case_id=b.case_id and o.source_id=b.source_id and o.active
        where b.case_id=? order by 1""", [case_id])]


def _restored_without_cells(case_id, listed):
    """Those of them whose original has not been imported again, as the same file or with the same tables in another archive:
    what is one account and one payment is judged by less than in the case they came from. One ``listed`` already is to be
    imported again for that reason."""
    if not (bare := sources_without_cells(case_id)):
        return []
    rows = db.q_raw("""with again as (select s.source_id,s.sha256,s.size_bytes from import_sources s
                join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id and o.active
                where s.case_id=$case and s.source_id not in (select unnest($bare::varchar[]))),
            tables as (select m.source_id,m.sha256 from import_members m where m.case_id=$case and m.role='table')
        select s.source_id import_id,s.filename from import_sources s where s.case_id=$case and s.source_id in (select unnest($bare::varchar[]))
            and exists(select 1 from flow_sources f where f.case_id=s.case_id and f.source_id=s.source_id)
            and not exists(select 1 from again a where a.sha256=s.sha256 and a.size_bytes=s.size_bytes)
            and (not exists(select 1 from tables t where t.source_id=s.source_id) or exists(select 1 from tables t where t.source_id=s.source_id
                and t.sha256 not in (select sha256 from tables where source_id in (select source_id from again))))
        order by s.imported_at,s.source_id""", {"case": case_id, "bare": bare})
    return [_review_item(row, WITHOUT_CELLS) for row in rows if row["import_id"] not in listed]


def list_unjudged(case_id, kept, again=()):
    """Inside a withdrawal: list the files that stay as they were judged beside the withdrawn one, ``kept``, until
    each is replaced or withdrawn itself. ``again``: those judged again now, which leaves nothing open of before."""
    row = _row(case_id)
    earlier = _unjudged(row)
    listed = {item["source_id"]: item for item in earlier if item["source_id"] not in again}
    for source in db.q_raw("""select source_id import_id,filename from import_sources
            where case_id=? and source_id in (select unnest(?::varchar[])) order by imported_at,source_id""", [case_id, list(kept)]):
        listed.setdefault(source["import_id"], _review_item(source, UNJUDGED))
    if list(listed.values()) != earlier:
        others = [item for item in json.loads((row or {}).get("review_json") or "[]") if item.get("reason") != UNJUDGED]
        _set(case_id)  # the row, where the case has none
        db.x("update case_rereads set review_json=? where case_id=?",
             [json.dumps([*others, *listed.values()], ensure_ascii=False), case_id])


def unjudged_sources(case_id):
    """Those files, for a case package: a restored case holds no originals to judge them again by."""
    listed = [item["source_id"] for item in _unjudged(_row(case_id))]
    return [row["source_id"] for row in db.q_raw("""select distinct source_id from import_source_operations
        where case_id=? and active and source_id in (select unnest(?::varchar[])) order by source_id""", [case_id, listed])] if listed else []


def unjudged_count(case_id):
    """How many files of the case count as they were judged beside one withdrawn since. All that state payments, while the
    comparison of their books runs or where it broke off (``account_identity.unread``): what several of them print may
    count more than once."""
    from .. import account_identity
    if account_identity.unread(case_id):
        return db.q_raw("""select count(distinct op.source_id) n from import_source_operations op
            join flow_sources fs on fs.case_id=op.case_id and fs.source_id=op.source_id where op.case_id=? and op.active""", [case_id])[0]["n"]
    return len(unjudged_sources(case_id))


def review_preview_sync(cancelled, case_id, source_id):
    """A preview of an original left for review, read as a fresh upload into the case without
    its old registration; confirming it replaces that registration in the same write."""
    from . import imports
    with db._lock:
        _require_case(case_id)
        listed = {item["source_id"] for item in _still_to_review(case_id, _row(case_id) or {})}
        rows = db.q_raw("""select s.* from import_sessions s join import_source_operations o
            on o.case_id=s.case_id and o.source_id=s.import_id and o.active where s.case_id=? and s.import_id=?""",
                        [case_id, source_id])
    if source_id not in listed or not rows:
        raise ServiceError(404, "reread_review_not_found", "这份原件不在需要核对的列表中")
    old = rows[0]
    with imports._source(old, snapshot=True) as stream:
        return _headings(str(case_id), imports._upload_sync(
            cancelled, str(case_id), stream, old["filename"], old["surface"],
            replacing=frozenset({source_id}), review_of=source_id), old["surface"])


DEFERRED = "案件较大，待案件包分片功能上线后再重读"
# A registered original that cannot be read at the moment: listed as unreadable under this
# generation; listed as RESTORED once it can be read again.
MISSING = "source_missing"
RESTORED = "source_restored"
RESTORE_FAILED = "restore_failed"
# A file that counts as it was judged beside one withdrawn since; whose original cannot be read says so.
UNJUDGED = "judged_beside_withdrawn"
UNJUDGED_UNREADABLE = "source_judged_beside_withdrawn"
# A file of a case package written before the cells of its rows travelled with it.
WITHOUT_CELLS = "source_restored_without_cells"
REVIEWED = "待核原件已处理完"
_STATES = {
    "deferred": DEFERRED,
    "review": "写入时出现了预览时没有的待核行，本案没有写入任何新读法，请核对下列原件",
    "waiting": "本案有导入进行中，下次启动时再按新版本重读",
    "failed": "按新版本重读没有完成，案件保持原样",
}


def _state_message(state):
    return _STATES.get(state)


def _blocked(case_id, row):
    """Why the previous revision cannot be restored as it was, or None."""
    from . import imports
    # A snapshot is restored only under the program that wrote it: a later
    # update may have migrated or re-derived what the snapshot holds.
    if row.get("code_identity") != imports.code_identity():
        return UPDATED_AGAIN
    if (analysis_snapshot.revision(case_id) != row.get("write_revision")
            or _tracked_digest(case_id) != row.get("tracked_digest")):
        return BLOCKED
    return None


@contextlib.contextmanager
def redrawing(case_id):
    """Around the canvas changes of a tracing refresh, inside its transaction: they are no edit of the user's,
    so a revert that was open before them stays open (it restores the canvas as it was)."""
    row = _row(case_id) or {}
    open_before = row.get("state") == "current" and row.get("tracked_digest") == _tracked_digest(case_id)
    yield
    if open_before:
        _set(case_id, tracked_digest=_tracked_digest(case_id))


@contextlib.contextmanager
def same_write(case_id):
    """In the caller's transaction: the revision moves inside for what is derived from the case as its last
    write left it (which numbers are one ledger, ``account_identity``). Where that write was the re-read, the
    case still stands as re-read and can be reverted."""
    row = _row(case_id) or {}
    stands = row.get("state") == "current" and row.get("write_revision") == analysis_snapshot.revision(case_id)
    yield
    if stands:
        db.x("update case_rereads set write_revision=? where case_id=?", [analysis_snapshot.revision(case_id), case_id])


def _message(summary):
    return _summary_text(summary) + ("（含恢复原件后的补读）" if summary.get("restored") else "") + "。"


def _summary_text(summary):
    # Counted as distinct flows, the unit of the currency lines (review L5); display
    # information and other persisted facts count original rows (review L6).
    text = (f"本次升级改了 {summary['total']} 笔流水（按不同流水计）：新增 {summary['added']}，"
            f"移除 {summary['removed']}，内容变化 {summary['changed']}")
    extra = [f"{summary[name]} {unit}" for name, unit in (("display", "个原行仅显示信息变化"),
                                                          ("other", "个原行其他信息变化"),
                                                          ("sources", "份原件的读法信息变化")) if summary.get(name)]
    if extra:
        text += "；另有 " + "，".join(extra)
    if summary.get("verdicts_to_confirm"):
        text += f"；其中 {summary['verdicts_to_confirm']} 笔原有认定需重新确认"
    return text


def revert(case_id, *, expected_revision):
    """Restore the previous revision exactly, atomically, while the case has not been written since."""
    from .. import account_identity
    from . import imports
    with (db.memory_headroom("upgrade_reread_revert", relieve=models_give_way(case_id) or True) as limit, _rolled_back_cleanly(),
          db.import_transaction(single_thread=serial_write(case_id, limit))):
        _require_case(case_id)
        row = _row(case_id)
        if not row or row["state"] != "current" or not row["snapshot_dir"]:
            raise ServiceError(409, "reread_revert_unavailable", NOTHING_TO_REVERT)
        # Reapplying the same generation and appending a restored original
        # both issue a fresh write revision, even with the same snapshot.
        # What the case's ledgers were read to be since (same_write) is no new revision to the user, and
        # this very request may have waited for that read: the one the re-read issued still names it.
        if not expected_revision or expected_revision not in (row.get("write_revision"), row.get("issued_revision")):
            raise ServiceError(409, "reread_revision_changed", "重读修订已变化，请刷新导入记录并重新确认。")
        if reason := _blocked(case_id, row):
            raise ServiceError(409, "reread_revert_blocked", reason)
        directory = Path(row["snapshot_dir"])
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        if manifest["case_id"] != case_id:
            raise ServiceError(409, "reread_revert_unavailable", NOTHING_TO_REVERT)
        for table, entry in manifest["tables"].items():
            if _file_digest(directory / f"{table}.parquet") != entry["sha256"]:
                raise ServiceError(409, "reread_revert_unavailable", "上一修订的快照已损坏，不能退回")
        mapping = _quoted(directory / (row.get("mapping_file") or "mapping.parquet"))
        for table in manifest["tables"]:
            if table == "tracked_flows":
                continue
            db.x(f'delete from "{table}" where case_id=?', [case_id])
            db.con().execute(f'insert into "{table}" by name select * from read_parquet({_quoted(directory / (table + ".parquet"))})')
        # _blocked already verified that tracked membership has not
        # changed since re-reading. Restore the original set per canvas.
        # Reversing the current IDs as well would add every predecessor
        # of a fold even when this canvas only ever tracked one.
        db.x("delete from tracked_flows where case_id=?", [case_id])
        db.x(f"""insert or ignore into tracked_flows(case_id,flow_id,canvas_id,tracked_at)
            select ?, t.flow_id, t.canvas_id, t.tracked_at from read_parquet({_quoted(directory / 'tracked_flows.parquet')}) t
            where exists (select 1 from flows f where f.case_id=? and f.id=t.flow_id)
              and (t.canvas_id=0 or exists (select 1 from canvases c where c.case_id=? and c.id=t.canvas_id))""",
             [case_id, case_id, case_id])
        _remap_canvases(case_id, lambda ids: {row["new_id"]: row["predecessors"] for row in db.q_raw(
            f"""select new_id,list(distinct old_id order by old_id) predecessors from read_parquet({mapping})
                where new_id in (select unnest(?::bigint[])) group by new_id""", [ids])},
            previous=manifest.get("canvas_refs"))
        summary = json.loads(row["summary_json"])
        for session in db.q_raw("select import_id,request_json from import_sessions where case_id=? and import_id in "
                                "(select unnest(?::varchar[]))", [case_id, summary.get("sessions", [])]):
            request = {**json.loads(session["request_json"]), imports.UPGRADE_REVERTED_KEY: True}
            db.x("update import_sessions set request_json=? where import_id=?", [imports._json(request), session["import_id"]])
        # The restored tables hold what was read of the case's ledgers when the snapshot was taken, or
        # nothing where that reading still waited: read them again under this program.
        account_identity.read_later(case_id)
        analysis_snapshot.invalidate(case_id)
        _queue_folder(row["snapshot_dir"])
        _set(case_id, state="reverted", declined_generation=REREAD_GENERATION, snapshot_dir=None, restore_due=False,
             mapping_file=None)
    # Committed: the case's running background decision is cut and asked again.
    from .decisions import queue as decision_queue
    decision_queue.source_changed(case_id)
    _drain_folders()
    return status(case_id)


def _file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def apply(case_id, force_large=False):
    """Re-read on the user's request: after a revert, a failure, a review or a large-case wait.

    A case too large for one package member is re-read only when the request
    says so (``force_large``); otherwise the answer is the reason it waits.
    Queued when the worker is busy: the status says so instead of claiming it started.
    """
    with db.transaction():
        _require_case(case_id)
        row = _row(case_id) or {}
        if row.get("state") not in ("reverted", "pending", "failed", "review", "deferred", "waiting"):
            raise ServiceError(409, "reread_apply_unavailable", "当前没有可以重新应用的升级重读")
        case_derivation.require(case_id)
        if _busy(case_id):
            raise ServiceError(409, "import_in_progress", "请在当前案件的导入结算后再按新版本重读。")
        sources, missing = _candidates(case_id)
        if not sources:
            # Nothing to read again now, never left pending (review 中3). Without a registered
            # original left to read, the case is read as this generation reads it; an original
            # registered but unreadable now is listed and read at a start once it is back.
            _settle(case_id, missing, declined_generation=0, attempts=0, forced=False)
        else:
            large = _large(case_id)
            if large and not force_large:
                raise ServiceError(409, "reread_deferred", DEFERRED)
            _set(case_id, declined_generation=0, generation=0, state="pending", attempts=0, forced=large,
                 progress_done=0, progress_total=len(sources))
    if not sources:
        return {**status(case_id), "queued": False}
    with _worker_lock:
        _requeued.add(case_id)
    started = _start(_drain)
    result = status(case_id)
    result["queued"] = not started
    return result


def forget_case(case_id):
    """Inside a case deletion: drop its registration and queue its revision folders (deleted after commit)."""
    row = _row(case_id) or {}
    db.x("delete from case_rereads where case_id=?", [case_id])
    for path in (row.get("snapshot_dir"), row.get("staging_dir")):
        _queue_folder(path)
    return []


def remove_folders(paths):
    """After a case deletion commits: delete what it queued."""
    _drain_folders()
