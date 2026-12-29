# Missing currency at payment intake

## Measured failure

[Unit exposure](unit_exposure.json) checks the original 44-position payment receipt. Both retained campaigns match. The reported 18 supported folds and 26 withholds remain unchanged. None of the 18 folds uses an unknown currency. The other 26 decisions do not establish that any pair is different.

Across 124 physical rows, two form one verified reversal and 122 appear as live observations. Eighteen reciprocal folds leave 104 entries in the amount projection. After the first withdrawal 59 physical observations survive, with no surviving mirror. Final cold reads are empty. These are counts, never a sum across currencies.

Four distinct withheld positions each have one blank source currency. The real application counted that amount as CNY in all four. This is a discrepancy in the **basis for the unit**. Its true currency is unknown. The first withdrawal removes the blank in two cases. The other two still contribute to the CNY projection. The 40 other positions reconcile exactly by explicit currency. All four discrepancies predate the proposed guard. They prevent a claim of fully evidenced financial totals, even though no false identity adoption was seen.

The original application auditor in `issuer_audit.examine` compares currency only if supplied on the row. It compares monetary sums to application values. The product has currency fallback and currency-basis handling in `app/table_import.py`, with additional CNY fallbacks in `app/importer.py` and `app/services/imports.py`. The evidence establishes the booked unit, without attributing a particular internal branch to an observation. The decision verifier and the booking path exercise different checks. A withheld proof alone cannot secure intake.

## Independent check

Run `python -B -m research.cloud_2p1.phase2.know_v1.unit_evidence --check`. It pins the published payment receipt and reuses the open physical sources, verifying reversals, exact hundredths, membership, folding, rivals and the projection left after retirement. It accepts only explicit CNY and USD for a certain total. It computes the difference between the product projection and the explicit subtotal per currency. A difference equal to the single unknown amount is reported as an exposure. No currency is assigned to that unknown by the checker.

On the two authorized disposable application stores, use `--stores "$FIRST" "$REPEAT" --check`. This additionally checks physical source, amount, original, position, observation identity, mirror symmetry and unit in the retained application records. The initial `--record` requires both distinct stores. Never publish their names or contents. The 1,100 adverse checks include one-cent substitutions, duplicate currencies, wrong exclusions, altered row counts, false folds, invented zeroes and deposits after full withdrawal.

An initial probe incorrectly tried to read the public receipt with the private-checkpoint reader. The first adverse pass assumed every first withdrawal had a surviving amount. Two single-file controls correctly had none. The checker now requires the empty ledger in that case and rejects an invented survivor or a zero. Both first failures are preserved.

## Next isolated control

Before the first application write, bind every physical member of a proposed payment bundle, its exact original bytes and every required monetary unit. A missing unit anywhere keeps the whole proposal pending and the source available for investigation. Never infer a unit from its peer, neighboring rows, an amount match, prior adoption, a selected model or a schema match. Preserve valid mixed currency observations separately. Require new evidence and a new check for any correction.

Keep this control outside the frozen trials. Exercise a fresh synthetic reciprocal pair with a third competitor, an incompatible near-copy with the competitor's unit missing, a last-row omission, a stale or retired proposal and an explicit alternative currency. Refusal requires no product financial mutation at entry, on cold reopen or after retirement. A compatible automatic case must survive physical readback, repeat, rollback, stale checks and withdrawal before counting. This control cannot retroactively correct a baseline result.

## Explicit-unit intake v1

The [opt-in adapter](currency_intake.py) covers two immutable synthetic CSV books in the original payment schema. Use a new `Intake` in the isolated issuer composition, never a production service. File, row and column coordinates use the original physical convention. The profile supports explicit CNY and USD with two fractional digits. It also requires sufficient identities and second-resolution timestamps for this reciprocal-payment path. Keep other inputs available for investigation. A refusal of this narrow path is no determination about the original posting.

Run `python -B -m research.cloud_2p1.phase2.know_v1.currency_controls`. The [open controls](currency_controls.json) cover the original 44 payment groups and 124 physical rows. All 18 supported groups remain eligible for a parser check. Seven groups fall outside this path, including all four blanks. Eligibility alone grants no posting, identity decision or exclusion.

* The source scanner checked 1,732 changed fields and four already blank cells. Of the field checks, 516 concern currency on the final row of a book. It rejected 258 changed headings, 172 encoding or trailing-row errors and 84 incomplete or repeated sets.
* The product parser reconstructed 52 observations from the 36 supported books. It requires one exact amount, balance and currency column with the proper header, member, position and unit factor. All 720 changed bindings and records were rejected, including 288 checks at the physical tail or for omitted rows. No preview sample proves the whole book.

Proposals bind the originals, case, current analysis revision and live session. Replacement, changed bytes, cancellation, replay and stale revisions deny use. Before submission re-read all rows through the product parser. Check each automatic preview and the actual posted inventory after each accepted source. A cancelled operation retires only its own acknowledged sources. A timeout with uncertain write status remains an error requiring reconciliation. This is a compensating withdrawal, with no claim of atomicity across independent HTTP commits. A separate full-rival proof is required to bind a payment.

The source and parser measurements give no new write credit. Test compatible and incompatible inputs, retirement during use, persisted folds, residual per-currency amounts and a fresh empty read in separate applications.
