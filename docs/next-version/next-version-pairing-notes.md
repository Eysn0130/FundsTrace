# Pairing work left for the version after 0.2.1

Noted 2026-12-26 by the 2+1 line. Counts from the whole-case copy at pairing policy v53; counts only. Nothing here is part of 0.2.1 unless a later pull request says so.

## 1. A gap in one book (PR 722)

- Branch `claude/pair-gap-in-one-book`, head 3d96124a47a8bee8df97aae4996fe974c3103059. The last correction is not reviewed.
- Danger: a payment and its return can vanish together from the complete book, and its balances still follow. Eight counterexamples, each with a test, are in the PR text.
- Still open: a review of the last correction, the complete pairing tests, a recount on real data, and the time the search takes on a large case.

## 2. The whole-book rule

- Idea: one row names another book in full. That book is whole around the date and holds exactly one possible counterpart, which no other row wants. Then the two rows are one payment.
- Would settle 591 of 27,017 open questions completely and 16 in part. How many remain after PR 721 is not counted.
- Contradictions by account number: 0 in 32,402 pairs with a whole book; 5 in 7,118 pairs without one.
- **To look at first:** 2 open pairs with a whole book write the name of somebody who is certainly another person. They may be holding accounts or real refutations.
- It needs the same check on returns as PR 722 (`mirror_doubts._silences`, `_may_write`), and a near-miss test for each condition.
- Leave out the 31 pairs that state only a date or lie within two minutes of midnight.
- Scripts: `whole1.py`, `whole2.py`, `whole3.py` (kept locally in `核对工具/2plus1-scripts-20261226`).
- Bar set for 0.2.1: no refutation, and at least 200 questions left after PR 721 and 722.

## 3. A rule on exact names without a shared serial number

- Idea: both rows write the exact name of the other book's holder, both books are whole around the rows, no other row of the case has this amount within two minutes of the rows, and no written account contradicts.
- Counted on the same copy: 343 open questions have exact names on both sides. The rule settles 28 of them (20 if both books must be whole for three days around).
- In all 28 both rows also write each other's account or card number. Why they still wait is not known; look at that first.
- **Danger:** in 7 of the 343 the names match, but a row writes a number of a different account of the case. An equal name never proves which account is meant.
- Script: `whole4.py` in the same folder.

## 4. Two small rules on names, for pairs that lack only the name (rule v54, PR 721)

- **Place in front:** the longer name is the shorter one with a province, city, district or county in front, taken from a fixed list of administrative places.
- **Cut by the column:** the shorter name stops inside the legal form (有限公 for 有限公司).
- Together they settle all 100 same-party pairs of the last invented test set (names/n-F.json); no model is needed for them.
- Conditions: no second holder of the case fits the short name, and every other condition of v54 holds.
- Reach in the large real case: none of the 167 names there is of either kind.
- Not built. Needed first: near-miss tests, such as a brand that is also a place name, or one short name used in two cities.

## `app/ledger_proof.py`: the basis of a reading made by a rule (noted 2026-12-26)

By reading, `_end` names a payment end that the rules `card` or `number` read (`mirror_card_ends`) as `user_same` where the table has no typed evidence, and as `typed_entity` where it has. Neither is the true basis. Not reproduced for the first case. No product code uses the module in 0.2.1, only its tests, so nothing wrong is shown. Before anything uses it: join `mirror_card_ends` and name the rule from its `basis`.

## Pairs with money passing through, 98 in the large case (12-27)

**Seen:** both rows name each other in the same second, nothing else of that amount stands between the two books within a day, both balances move, and yet the pair is asked. In 86 the payer's book gets the amount from somebody else and the payee's book pays it on in that second.

**Not the cause (invented cases, all of them joined):** several rows of one second, up to eight; books empty before and after; books in which every neighbour passes through; one bank number on all four rows; the holder written with another name; a third party with a blank number or a holder's name.

**Cause on invented cases:** a third account's own book is in the case and writes the same movement, but the payer's or payee's row writes that account under another number, or none. `balance_chain._missing_movements` then takes the third book's row for one this book lacks, and the book no longer counts as whole. On one side only, the other book still proves the pair. On both sides nothing does. That fits the 86, but it is not confirmed on the real case.

**Why this is not simply loosened:** if the payer's book lacks another payment of the amount, its balances still close when it lacks an incoming row of the amount too. The third book's row may be exactly that row. The same function serves every proof that a book is whole, in tracing as well.

**To do:**
1. Count on the real case: `whymutual.py CASE` (read only). Line 4b is this cause; the line below it says what the own rows write for the third party.
2. If "same name, other number" is nearly all of them: let an own row of the same movement, within two minutes, explain the third book's row where the name is the one that book's holder bears, each own row once. A number proved by `number_proof` is the stronger form. Rows without a usable number stay unexplained.
3. Test with known pairs hidden, and with one row of each kind taken away. Review it as a change to the whole-book proof, not to `mutual` alone.

Invented cases: `核对工具/2plus1-scripts-20261226/pass-through/probe_third_books.py` (a test file, run it from `tests/`).

## Receipts booked later (PR 828): two small things left for the next version (12-27)
- A book delivered as several lists: `mirror_mutual._booked_later` passes only the id of the row under the named list as `excused`.
  The balance index may keep the first list's record, so the pair waits although it could be proved. Safe side only. Lead from the
  review, not tried: `excused={one for pair in pairs for row in pair for one in row["records"]}`.
- `decide_pairs`: every answer reads the whole case twice (`_group_pairs`, `_seen`). 50 answers on the large case: 11 of 28 minutes.
  Read once for the whole call, most of this goes.

## Old pair question and number question (12-27)
At 7116b7314 the only background question of the domain "pair" is the number question. `pair_group.feed` is registered nowhere, and
`pair_group.MODEL_PATH` and `card_queue.PAIR_MODEL_PATH` are False: no group is asked twice. If the old question ever gets a feed again:
leave out a group only while its number question is still to be asked or at work. One whose number question ended without an answer
must come back to the old question, else no model asks about it at all.

## Speed of `mirror_mutual` (12-27)
- `_Book.may_name` gives every relation all rows of the book with a blank or masked other end. One book with N payers of one amount
  and N such rows of that amount costs N x N: 1.8 s for 2,000 (invented rows, `blanks.py`). Older than PR 828; real cases not affected so far.
- `_better` and `_another_at_once` have no test that counts their comparisons, as `later` has (suggestion of the review).

## Same-day questions (PR 852, 12-27)
- 22 of the 226 new questions in the large case name a payment institution or clearing account; whether such a name should speak against a pair is open.
- Not asked and not counted: a receipt posted on the next day or later, with a blank other end.
- `_same_day` skips two numbers of one book; no test, because no case produces it.
- Contract wording: say that a name which may be another spelling or a shortened form (张三 and 张三丰 included) is still asked about; the code already does so.
- One book delivered under two numbers is not recognised as one when a single payment spells its other number with spaces in one of the files (test_ledger_identity_transfers scene, 60 rows): all rows then count twice, with one question. Found 2026-12-27, older than PR 852.
- After "same" on one print and a later "separate" on the kept print, the count is right, but the kept row still shows the receipt account as its other end (PR 859, 2026-12-27).
- An older "same" on one print applies again after a later "separate" on the kept print left with its file. Coordinator, 2026-12-28: the latest answer about a payment should win over an older one; next version.

## One book under two numbers, another account written with spaces (2026-12-28)

- **Fault:** two files print one book under two numbers. If one file writes a single payment's other account in groups ("6222 0000 9999 8888") and the other does not, they are not read as one book, and every row counts twice (invented scene: 122 instead of 61).
- **Place:** `account_identity._OWN`, `counter`: the other end's number as written. Own numbers and both ends of a flow go through `account_spellings`.
- **Reach on 2026-12-28:** no row in the large case or the new dataset equals a row of another book but for blanks, hyphens, quotes or dots in this number. Such numbers do occur (235 on 1,625 rows, 38 on 396).
- **First try, not used:** `next-version-number-spelling.patch` (on bbe9ced14, local tag local/number-spelling). It joins the two files, but the independent review reproduced two new double counts that the present program does not have:
  1. `_leg_folds` compares the raw spelling on purpose. Two files of one own number without serials, one spelled in groups: 61 instead of 60. It must keep reading the raw text (`raw_counter`).
  2. `_unless_printed` compares with the stored posting, which is as written. A payment with its reversal, both files spelled in groups: 101 instead of 60. Both sides must go through `account_keys.full_number`.
- **To do then:** all three places, tests for both scenes (with and without serial, reversal at the end and in the middle), dotted groups, and a complete comparison old/new on both real cases: joined books, held pairs, leg folds, counted rows. `_coinciding` alone shows neither fault.
