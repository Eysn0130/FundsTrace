# FundsTrace 0.2.1 · independent cloud 2+1 investigation

The research checks found **one additional provable mapping and no additional autonomous completion** on the 39 original questions. Leave the production defaults unchanged. The three domains remain below the [90% completion target](../../docs/decision-acceptance.md). This is a Linux engineering candidate with public, synthetic evidence. Real-model and business acceptance are unmeasured.

[Measured receipt](evidence.json) · [Methods and production paths](METHOD.md) · [Reproduction](REPLAY.md) · [Test targets](regression-targets.json) · [Continuation and first failures](PROGRESS.md)

## Decisions at the original positions

The denominator counts the original questions before rules run. One question may involve many rows, retries, proposals or witnesses. The candidate runs beside the application. It checks proofs and records them in an isolated journal without granting any new right to write. The two completion columns therefore use the same formally adopted rule outcomes, with zero additional adoptions.

| Original question | Rules alone, correct automatic | With research checks, correct automatic | Baseline proof → research proof | Eligible questions completed |
| --- | ---: | ---: | ---: | ---: |
| Direction column | 0/12 | 0/12 | 1 → 2 | 0/2 |
| Same payment | 2/12 | 2/12 | 2 → 2 | 2/2 |
| Fund tracing | 5/15 | 5/15 | 5 → 5 | 5/5 |

The eligible counts are the positive keys under the stated synthetic contracts. The research verifier retained each prior verified position. The change in automatic completions is zero in each domain. It accepted **zero incorrect mappings, false folds, wrong amounts or unsupported rival exclusions** on these positions. An abstention earns no completion credit. The result makes no safety claim for other files, unseen models or untested product paths.

| Still open in the application | Improve with existing evidence | Indeterminate under the contract | Untested at this entry |
| --- | ---: | ---: | ---: |
| Direction | 2 | 10 | 0 |
| Payment | 0 | 10 | 0 |
| Tracing | 0 | 8 | 2 |

- **Direction.** The registered previews accepted 37 of 69 rows while leaving C3 for confirmation in all 12 cases. The additional proof on i02 separates two ledgers and verifies all six physical rows. Default import left R2 and R3 unresolved and committed CNY 1.05 and USD 6.21. Explicit confirmation committed CNY 1.06 and USD 12.46 across all six. On i03 one changed cell invalidated the proof. No manual action counts as automatic.
- **Same payment.** Only p01 and p12 qualify. A payment of 12.34 counts once in each. For p02, choosing either equal credit gives the same total, so the checker requires the original identity and all rivals. Across 22 batches there were 28 physical observations, two reversal exclusions and 26 active flows. In three fresh processes, the 12 first-batch withdrawals left the exact 11 expected flows, with the same amounts and source links.
- **Tracing.** t01, t11 and t14 give exact destinations. t14 preserves CNY `9007199254740993.01`. t02 and t03 give joint intervals of 0.02–0.05 and 0.04–0.05. The amount correspondences on t04, t05, t06 and t12 cannot establish attribution. On t06 the API's conditional calculation returned `ok` while marking broken balances. R4C9 reads 0.02 where arithmetic needs 0.03. The stricter check withheld all five paths, also after clarifying the balance header. The CSV entry cannot express t08's missing manifest member or t15's repeated source ID. Both remain in the denominator.

## Separate generated controls

The [direction generator](holdout.py) constructs movements before introducing a marker error. The [issuer and trace generators](challenges.py) assign event identity before rendering the file or enumerate feasible cent allocations independently of the proposal. All controls are open and deterministic. They were designed in this thread. No sealed or independently administered evaluation was used.

| Group | Correct automatic, baseline and candidate | Research proofs | What remains open |
| --- | ---: | ---: | --- |
| Directions | 0/24 | 12/24 | 12 confirmations and 12 conflicting markers |
| Issuer triples | 0/32 | 16/32 | 16 intact triples stayed separate and 16 had damaged evidence |
| Three-debit windows | 13/32 | 16/32 | 3 supported only a subset and 16 lacked a manifest member |

All 96 issuer postings were accounted for. No extra proof entered application totals through the research journal. Both credits survived each payer withdrawal, then the second withdrawal left the book empty. Four damaged controls had a blank currency cell. The application recorded CNY under the [import contract](../../docs/money-contract.md), including two files with separate USD rows. None of those defaults supplied a missing issuer fact. The invented issuer repeats the event number under two prefixes. This property must be independently established before applying any similar rule elsewhere.

The three subset results covered two, two and one of the three debits. The verifier checks those bounds against every feasible allocation including omitted competitors. A complete mixed interval can legitimately draw no debit. Six complete three-debit ranges had revalidated rule receipts, all three positions and no open graph question. In the separate two-book check, the scoped event folded 0.05 once while the principal reader still reported unknown account identity. A payment link alone cannot establish the holder.

The research-only SQLite journal verified 53 decisions, withheld 74 and revoked all 127. The application also passed six checks across separate processes for default and confirmed imports and exact and mixed tracing. Journal writes contribute zero application completions.

## 2+1 boundary

The harness delivered the same first-judge JSON and ordered choices to two isolated scripted loopback endpoints. It checked each alone, reversed replies, the 0.75 threshold and an isolated blind turn before disclosure. The actual pinned DSH CLI and review gateway served scoped tools. The pair precheck stopped delivery. The separate dormant pair probe examined both rivals and abstained. The trace probe read the bounds after the rule decision. The original invalid `unsupported` callback still reproduces `ValueError: unregistered verification status` in a dedicated negative test. The corrected callback uses registered statuses.

There were **zero formal model adoptions**. The endpoint replies were scripted, the calibration registry was empty and the pair and trace model switches were off. Both real single-model and real 2+1 completion rates are unknown. The fraction completed exclusively by 2+1 is unmeasured for direction, where two eligible questions remained after rules, and undefined for payment and tracing, where none remained. Do not use the scripted probes to claim inference accuracy, calibration, Windows packaging or release readiness.

## Verification and handoff

The code was measured at `c1d18b6d4723b60c0820d646943b5da8767b585c`. The [first published receipt](https://github.com/Eysn0130/FundsTrace/blob/75d6d16ca6d3d60ac1edb257bbbc2f9e4a756e2c/research/cloud_2p1/evidence.json) has file SHA256 `61d53e53377479a7edbba3ed8b763f6b5f98273f1c5d7df5f0dfad528a6b8977`. Its inner SHA256 covers the canonical payload without the digest field. The [replay instructions](REPLAY.md) give the pinned environment, commands and recovery checks.

| Test group | Passed |
| --- | ---: |
| Research checks | 198 |
| Application first answers, review and evidence | 283 |
| Payment and competing-destination controls | 20 |
| Principal ledger and API | 176 |
| Scope, procedure and admission guards | 70 |
| Settled routes | 5 |
| Historical and current import columns | 199 |
| Additional currency checks | 6 |

Two import tests failed in an earlier concurrent run that was interrupted before its traceback. Both passed individually and in order during the full isolated 199-case rerun. The original cause remains unconfirmed. The application groups emitted the existing Starlette test-client deprecation warning. Earlier partial and overlapping runs receive no extra credit.

**Full replay passed.** The static audit regenerated every score. A separately started `python -B -m research.cloud_2p1.verify --check` used fresh stores and no prior stages. It reproduced all 223,562 bytes. The verified payload digest is `0597711031a61658e5908ceb2291157b24c8a211877e395ec6a9677570d4d645`.

Both executions completed the runtime check and all 19 stages. Eighteen raw outputs also matched byte for byte. The payment lifecycle received 22 new service-assigned source IDs. All 96 occurrences pointed to the corresponding fresh originals. Every other field matched. Only the reviewed canonical receipt is published. A fresh run checks all links and calculates its own result.

The 11 commits after `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3` through `3130f1a27ec6371ccc3d827d14c996c3d9bab79a` and the [five-file recovery save](https://github.com/Eysn0130/FundsTrace/commit/8d1ee49208b4b719e9ddddd4c76a126869fb8af9) are in this branch's history. All changes stay under `research/cloud_2p1/`. No production change, deployment or model admission is included. A separately authorized assessment would need independent ground truth, a calibrated unit, real single and 2+1 responses on the same original questions, desktop readback and a separate technical review. Those steps were outside this cloud investigation.
