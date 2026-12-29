# The review of a money heading: what it can prove (2026-12-29)

State of this branch: `table_review.py` at aa8a9cea is NOT approved and is called by nothing in the product. Three independent
looks (686668f2, 6d246c40, aa8a9cea) each built tables in which a wrong answer about a balance got a supporting line. Word
lists closed one table and opened the next, in both directions. Don't join it as it stands.

What the program can prove safely:

1. By arithmetic alone: a column is this payment's sum, the balance before it, the balance after it, or none of them. A column
   that holds rises and falls is neither only money in nor only money out.
2. That a balance is money held, and with it which way money went: only through the import's own proof
   (`table_question.money_held`), never through a second list of words here.
3. Not safely: that a balance is owed or is something else. Hence no line may turn money in and out around on a debt.

Agreed smaller form, if the question is taken up again: the lines keep 1; HELD, IN and OUT get a supporting line only from
`money_held`; OWED and OTHER never get one, the column stays open as "not proven held" and the signs with their rows are shown as
facts. Its price: books that name a debt beside an account (X3, X4 of the pack) stay open unless `money_held` proves them.

Why it waits: `money_held` at 298b1ae02 still says yes to six kinds of books of money owed, PR 910 doesn't join for now, and on
193 statements in real layouts the import puts no table to the models for a money heading. The counter-examples of the three
looks stand in `tests/test_table_review.py`.
