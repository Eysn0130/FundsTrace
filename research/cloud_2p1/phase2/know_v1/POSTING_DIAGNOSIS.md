# Literal payment evidence after a template refusal

This diagnostic, `ft2-posting-diagnosis/1`, preserves the [first ledger failure](INCIDENT_LEDGER.md). Its baseline is the verified label-free [arm comparison](incident_totals.json). Keep these results separate from the 127-position regression. No score key, inference, application start, grant, decision, training or new action enters this check.

## Why the original exception remains binding

The v1 ledger audit stopped before completing the payment comparison. The check projects a row through `books.Posting.cells()`, which reconstructs declaration and holder fields. Reconstructing columns 9–11 and 13–14 can lose a conflict, an explicit blank or different text. A difference is a real failure of the original equality requirement. Its presence alone cannot diagnose changed money or verify any identity.

The supplemental reader binds the published aggregate, commitment, protected history, all three stage files, final empty read, original source and build. It calls the unchanged v1 check independently for each of 72 financial applications. Record every refusal, retaining the original exception class and location in the check. A recognized template refusal requires the failure in `books_from` and independently measured differences in the declaration or holder columns. Any other refusal remains unresolved. No refusal can be credited as a successful v1 check.

For all payment observations use an immutable 15-field row with no defaults. Require byte-for-byte round trip and compare physical rows to the stored source positions, exact values, clocks, accounts, currency, balance, transfer numbers and reciprocal links. Bind all rivals. Recompute totals from both original and actual postings by unit and verify the balance of retained observations after withdrawing the first source. Do this even on a strict payment check failure. A template discrepancy is admissible for accounting only when the application withheld, created no fold and had no actor. A missing unit cannot establish currency. A mismatch between observed and original money outside the documented missing-unit pattern interrupts the diagnostic.

The counts for each domain and arm always include eight positions. `v1_passed` and `v1_refused` partition the denominator. `v1_template_failure` and `unresolved_check` partition the refusals. `template_mismatch_rows` counts physical rows, which may have more than one difference. Observed monetary consistency supplies no identity or allocation decision, and no accuracy claim. Exposure counts describe only windows whose proof was checked. Unresolved windows supply no positive or negative amount.

## Verification

Use the prefix `python -B -m research.cloud_2p1.phase2.know_v1.` with each module name. All test material for the first command is public.

1. `posting_diagnosis_spec` starts with literal positive and withheld controls, including an independently scoped reciprocal event. It preserves 20 template denials and requires 34 adverse checks to fail, including a proposed fold against changed source declarations, altered postings and changed withdrawal evidence. The first development run exposed an early return after an unrelated v1 refusal. The additional posting check now runs in that case too.
2. After publishing the supplemental reader, use `posting_diagnosis "$TRIAL" --record` against the original isolated application histories. Keep all enrollment data, execution metadata and logs private. Only the aggregate may be published after review.
3. After verifying its remote SHA, run `posting_diagnosis "$TRIAL"` without the recording flag. Compare the full canonical aggregate with the publication. The original v1 report must remain absent and original scoring closed.
