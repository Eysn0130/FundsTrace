# Evidence card for the import questions, version 3

Draft of 2026-12-29. It describes a form to be measured, not what the program does today.

The practice run of the three question forms uses the card text of version 2. Version 3 adds the grades below.

Written before any measurement in this form. A change after the first run is a new version.

## Who does what
1. The program reads the whole column and the case's books and works out every line below.
2. Evidence against the column ends the question in the program: no model is asked, the column is not taken.
3. Evidence missing: no model is asked, the column stays open.
4. Only where every required line speaks for the column are the judges and the review asked, and only what the
   program can't work out: whether the heading names somebody else, a purpose or another kind of number.

## The card: fixed sentences, one per line, each opening with 支持, 反对 or 无从核对
| Code | What the program compares | Required to ask |
| --- | --- | --- |
| BOOKS | on payments found in a second book (same number, amount, currency, time, opposite way), the cell is that book's own account | for; at least 4 payments and 3 people |
| WAYS | BOOKS holds on money in and on money out, counted apart | for on both |
| NAMES | the holder of that account in the case's books is the person the row names in its party-name column | not against |
| PAIRS | the same number stands beside the same name wherever it returns | not against |
| OWN | the cell is never the row's own account or card | for |
| ALONE | no other open column of the table agrees with the books as well | for |
| COMPANION | another column with the same stem as the asked heading that holds a name (兜底人名称 beside 兜底人账号) writes the same name as 对方户名 on the filled rows | not against |
| REST | rows no second book covers: how many, and whether their numbers were proved on other rows | shown, never required |

COMPANION is against where the companion clearly names another person, or the book's own holder. It supports where the
names are the same, and says how many different names that covers. It can't be checked where there is no such column,
where the names differ only in spelling or masking, or where several such columns disagree. It is there because NAMES
can't be checked when the second books don't state their holder, while the table itself may hold the answer. A companion
that agrees doesn't change what the heading names: that is still asked.

The verdict word carries the meaning. Counts stand behind it for the record. An earlier run showed that the judges
don't react to bare counts (memory note of 12-27), so no sentence relies on a model comparing two numbers.
No name, account or amount is shown. The judges and the review get the same card, byte for byte.

## The question
Not "does the heading name the other party?" but "does the heading say that these numbers belong to somebody or
something other than the person the money went to or came from?" Answers: another role / a purpose or internal
account / another kind of number / the book itself / none of these.

## Truth, decided before measuring
A column is TRUE (may be taken) if all required lines speak for it and two readers, separately, find that the
heading names none of the four other things. A heading that names only the payer or only the payee is judged with
WAYS: if the books prove the cells on both ways, the one-sided word is not a reason against.
FALSE: the heading names one of the four, or a line of the card speaks against.
OPEN: the readers disagree, or both can't tell. OPEN counts in the full number, and taking it counts as wrong.

## What the card doesn't prove
Rows without a second book rest on the pattern of the proved rows. Where REST has numbers never proved, that
remains an inference, and the result must say so.

## Measurement common to all three areas
One line per case and layer: settled right, settled wrong, unresolved, always of all cases.
Layers: rules; each judge alone; both judges; review alone (asked on every case the judges get, in practice runs);
the whole. A judge counts only if it gives the same answer in both option orders. Wrong is listed by case.
Also reported: true cases lost at each step, cases by kind of truth, and how many real cases raise the question.
The cases are split at random by a recorded seed into a working part and a part held back, before any answer.

## Invented example
A table with the columns 交易时间, 本方账号, 款项往来处账号, 对方户名, 收付标志, 交易金额, 交易流水号. The question is about
款项往来处账号. The card, as the judges and the review would read it:

- 支持：能在本案另一本账里找到的付款，这一列写的都是那本账自己的账号。
- 支持：收入的行和支出的行都如此。
- 支持：这些账号的户主，与同一行写的对方户名一致。
- 支持：同一个号码每次出现，旁边都是同一个户名。
- 支持：这一列从不写本账户自己的账号。
- 支持：表里没有别的未认定的列也符合以上各条。
- 无从核对：表里没有与这个表头同名的户名列。
- 无从核对：另有几行的付款在本案没有第二本账。

If one 对方户名 were not the holder of the account beside it, the line NAMES would open with 反对, the program would
end the question, and no model would be asked.

## Version 3: one gate for both questions
Question A: whose number does a heading name? Question C: a list without another party holds numbers under a plain
heading; are they the books, or the other side of one book? `app/services/decisions/column_facts.py` works out the
facts. Nothing calls it yet.

For question A the import already has a stricter proof, `import_party_proof`: it needs the same posting number in both
books, names and no rival column. That proof stays the one in force; `column_facts.party` only studies tables without a
shared posting number.

| Grade | Who settles it |
| --- | --- |
| proved | a rule, no model |
| supported | the judges and the review, from the words; adopted only if the program finds the fact below |
| against, or nothing found | a question to the user; for words alone, with a suggestion |

The fact that would be different if the answer were wrong:

| Answer | Fact |
| --- | --- |
| A: the other side | payments of two different amounts found opposite, under two numbers, or under one whose holder is known to be somebody else; none missing, passed on, or naming another |
| C: the other side | the other party in the number's statement is the company the list names, or one book outside the list names two listed numbers the same way |
| C: each its own book | the payment also stands in the other party's own statement |

A row that names this book back is no proof: the holder's own second account and an agent who passes money on do so
too. A statement with a gap in its balances is not used: the row that would refute the answer may be the one missing.

Counts so far come from invented worlds written by the author of the check. Independent cases have to confirm them.
