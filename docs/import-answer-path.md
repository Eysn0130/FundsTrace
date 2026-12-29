# The path of an adopted answer about a column

Draft of 2026-12-29 for review. Steps marked "missing" don't exist in the program. No question type may write today.

| Step | Question A: whose number a heading names | Question C: whose numbers a list holds |
| --- | --- | --- |
| 1. Proof before asking | exists: `import_party_proof` (payments with the same posting number in a second book, names, rival columns) | written, not connected: `column_statements`, `column_facts.listed` |
| 2. Stored | exists: file, region, column, heading digest, basis, proof with its digests, the answers' receipt | missing |
| 3. Read again before the write | exists: `check_applied` reads the original again; `check_party` proves the column again inside the write transaction | missing |
| 4. Taken back by the user | exists before the import; afterwards the source is withdrawn or read again | missing |
| 5. Proved again when the case changes | **missing** | missing |

## Step 5, for both questions
Tried on invented files with an adopted column of question A (three proving books, twelve payments):
- A later statement of a payee writes another number of its own on three of these payments. The adopted numbers stay, nothing is asked,
  and the case counts fifteen payments instead of twelve.
- Two of the three proving books are withdrawn. The adopted column stays, nothing is asked.

Proposed:
1. With each adopted column keep what its proof rests on: the sources used, and the least numbers it had to meet.
2. After an import, a withdrawal or a new reading, the adopted columns of the case whose numbers or payments the
   changed files touch are proved again, before the case's totals are settled.
3. Still proved: nothing changes, except that a new source joins the proof.
4. No longer proved, nothing against it (a proving book is gone): the column returns to an open question. The rows keep
   their amounts and directions where those never came from the answer; the number is no longer stated as the other party's.
5. Refuted: the same, and the question shows the row that speaks against it.
6. The user's own confirmation is never taken back; a refutation is shown beside it.
7. Taking back runs as one transaction by the way the program already reads a source again
   (`upgrade_reread`, `withdrawal_rejudge`), so rows, links and totals change together or not at all.

For question C the answer decides the owner and the direction of every row. So while it is not proved the rows wait;
they never count under a guess.

## Near-misses the tests must hold
- The later statement writes a second number of the same holder: a refutation of the number, not of the heading.
- The later statement prints the same payments once more: neither new proof nor a refutation.
- The proving book is withdrawn and imported again: the column returns to adopted only through the full path.
- A cancelled or failed proof run changes nothing and is made up at the next start.
- Two adopted columns rest on the same book: both are proved again, each decides alone.
