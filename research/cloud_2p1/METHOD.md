# How to read the evidence

The unit of work is one original question. An accepted row, a proposed answer, a source proof, a committed book entry and a final graph answer are separate facts. Scores retain refusals, omissions, manual actions and controls the API cannot represent. A correct refusal gets no completion credit.

## Source of truth and scoring

- [oracle.py](oracle.py) imports no decision code. It names the permitted physical positions, currency totals, exact peer and cent amounts for the 12 direction, 12 payment and 15 trace exercises. It tests eligibility under a stated evidence contract. A missing value in the key never means zero.
- [holdout.py](holdout.py) emits signed movements before calculating balances and corrupts one unshown marker per intact table. [challenges.py](challenges.py) assigns distinct event identities before writing issuer references. It also enumerates possible withdrawals from two purses. These 88 generated controls are open and deterministic. They are separate from the 39 original questions and from any protected calibration or acceptance material.
- [regression-targets.json](regression-targets.json) names the repository-authored synthetic tests used for independent checks. These include competing payments, both carrier withdrawal orders, date precision, principal and scope guards. The generators and proposal were developed in this cloud thread. No independent human certification or model judgment is implied.
- [metrics.py](metrics.py), [route_scores.py](route_scores.py) and [open_scores.py](open_scores.py) compare complete answers to the keys. Missing IDs, extra positions, wrong amounts, lost candidates, changed source links and unproved positive results fail verification. A projection over several payments must use the exact physical pair. The amount alone cannot identify that pair.
- The research journal records proofs in its own SQLite store. It has no path for adopting a model answer in the application. [proof_replay.py](proof_replay.py) checks all 127 decisions over three fresh processes. Wrong case, wrong revision, changed source digest, repeated apply, cold read, withdrawal and re-registration of identical bytes are separate checks. The last operation must issue a new revision.

## Import mapping

The experiment asks about C3 in one synthetic seven-column deposit template. It does not infer arbitrary bank layouts. The application calls [import_queue.plan, _question and _item](../../app/services/decisions/import_queue.py) after preview. The reader binds the case, import, revision, file, member, heading row and region. A source change or new reading invalidates the preceding grant. The experiment uses the actual registered region and rereads it after calculating a proof.

[import_proofs._direction](../../app/services/decisions/import_proofs.py) proves a single balance chain. [mapping.verify](mapping.py) first partitions the original by exact account text and currency, then requires the same proof on **every** chain. Each witness retains its physical row numbers. No side may borrow a balance from the other. Mixed currencies are never summed. Account text is handled by the trusted reader. The published proof identifies the owner's source cell.

| Position | Test and decision |
| --- | --- |
| i01 | Three complete CNY movements. Both sign proofs succeed. |
| i02 | Two interleaved ledgers. Each has three movements, including a credit and a debit. The partitioned proof covers R2 through R7. |
| i03 | Only the last marker changes. It contradicts a one-cent debit. Withhold the entire mapping. |
| i04–i07 | Missing post balance, date only, missing owner, or a broken currency chain. |
| i08–i12 | A fractional cent, available balance, tied time, instruction-like text or a discontinuous chain. |

The native packet samples R2–R4. The i02 and i03 packets are byte-identical. [coverage.py](coverage.py) compares one-cell changes at R7C3, R7C5 and R7C6. Showing all permitted rows separates the marker and currency changes. An owner-only change remains invisible because C5 is protected. The trusted reader must still check it. Extra coverage is refused when it would omit columns.

The i02 **default** mapping leaves R2 and R3 unresolved and books four of six observations, CNY 1.05 and USD 6.21. [apply_mapping.py](apply_mapping.py) uses the ordinary explicit confirmation route to re-preview and commit six of six, CNY 1.06 and USD 12.46. [cold.py](cold.py) compares each row, direction, amount, source, clock and owner in separate interpreter lifetimes. This is a manually confirmed control. It contributes zero automatic completions. The i03 negative checks that the contradictory marker cannot generate an accepted proof.

## Same payment

The application imports the carrier and evaluates [mirror_pairs](../../app/mirror_pairs.py) under `ledger-mirror-pairs-v38`. [lifecycle.py](lifecycle.py) commits, reopens, withdraws the first batch of each question and reopens again. [score.py](score.py) ties application IDs to the exact file digest and position. In these one-header fixtures the flow-source record number is one less than the physical row. The row journal is physical. Date-only evidence remains date-only even if its displayed time is midnight.

| Position | Required decision |
| --- | --- |
| p01, p12 | One reciprocal pair supported by an issuer-scoped event, once with balances and once without them. Each 12.34 counts once. |
| p02 | Two equal credits with local serials leave both rivals in play. Either mistaken fold would produce the same total. |
| p03, p07, p09, p11 | Mismatched holder, different currencies, an unknown peer or reversed time order. No fold. |
| p04 | Debit, reversal and repayment plus the opposite book. Gross 49.36. The first two journal positions have the D6 reversal disposition. Two active observations total 24.68. |
| p05, p06, p08, p10 | Date-only repetitions, distinct serials on one day, an unscoped pair or a repeated payer key. Do not infer a shared event. |

[Pairing](pairing.py) assumes a **closed, invented issuer namespace**. Only one debit is under consideration. A counterpart needs the same non-sentinel reference and serial, opposite directions, reciprocal known accounts, exact currency and amount, and precise clocks within the stated 120-second order. A distinct issued rival requires original column 12 evidence. In this generator C8 and C12 carry the same nonzero event number under different prefixes. Reject conflicting numbers even when both files repeat the same conflict or it appears only on an excluded rival. [The four-observation controls](test_issuer_conflict.py) exercise both carrier orders. Those guarantees do not extend to unrelated bank formats. Two unresolved observations in the source inventory do not establish two economic events.

The additional combined-book cases vary the presence and contents of four reference columns while keeping the local serial. With only that serial the two books retain 1.15 in observations. A shared scoped reference folds 0.05 once, leaving 1.10. After the payer batch leaves, all four receiver rows survive with 1.10 and the graph can identify both outflows. Removing the receiver leaves nothing. The older analysis revision is rejected.

The principal reader independently checks account identity. [principal_ledger.read](../../app/principal_ledger.py) can calculate a recorded interval from explicit self-account text when typed metadata is absent. Empty and populated reference columns both produced unscoped typed endpoints in this fixture. Both returned `account_ledger_identity_unknown`, including after removing the payer. A proven correspondence cannot settle that independent question.

## Fund tracing

The main interval has an opening balance, one credit and two later debits. The additional open set has three debits. A retained prior posting supplies the explicit opening balance where present. The input manifest, peer identities, currency, whole-second order and balance recurrence are checked before attribution. Missing data and a valid zero share have different representations.

For these one-credit questions, let the prior balance be B, credit C and total debit D in integer cents. With no additional money or overdraft, the joint interval is

```text
max(0, D − B)  through  min(C, D)
```

That interval is conditional on the recorded ledger. It cannot establish the origin of real-world funds. [joint.py](joint.py) constructs one simultaneous allocation for each extreme. For small values [oracle.feasible](oracle.py) independently assigns every possible whole-cent contribution to each debit and keeps only feasible tuples. The tests include 1,296 two-debit ledgers. The large-value case follows by conservation with a zero opening. Keep IDs and money as strings across JSON boundaries. In the public proof journal the field `cents` and its witnesses are integer strings. Other published monetary values have two decimal places.

There are three separately checked views.

1. `/api/track/bulk`, `/api/graph` and [traced_steps](../../app/services/tracing.py) show which movements were drawn, whether a graph question remains, and which bound or correspondence was returned. The short view uses `x=1` and can hide another debit.
2. [ledger_navigation._proof](../../app/ledger_navigation.py) grades an exact match or sum. [trace_route.rule_result](../../app/services/decisions/trace_route.py) may supply an independent rule result. A final mixed interval can show `status=pending` and `route_result=range`. Credit it only after rereading the committed route, verifying all row IDs and allocations and checking a settled range with no remaining graph question. No debit is drawn for such a range. An amount correspondence alone cannot prove attribution.
3. `/api/analysis/principal` reads the full interval with no declared conditions in the request. [conditional.py](conditional.py) replays FIFO and each minimum and maximum witness against the original. For two debits this means five paths. A stale analysis revision must return HTTP 409 after withdrawal. A new request then finds no own ledger entries. [open_scores.py](open_scores.py) checks a graph subset against all debit assignments, including its competitors.

| Position | Independently checkable answer |
| --- | --- |
| t01, t11 | 0.02 and 0.03 with zero opening. t11 swaps the peers while preserving the total. |
| t02 | Opening 0.03. Joint 0.02–0.05, individual 0.00–0.02 and 0.00–0.03. The individual minima cannot hold simultaneously. |
| t03 | Opening 0.01. Joint 0.04–0.05, individual 0.01–0.02 and 0.02–0.03. |
| t04, t05 | Missing explicit opening or intermediate balance. A shorter recorded-interval calculation can still succeed. The stricter question stays open. |
| t06 | Contradictory post balance. Withhold every allocation. |
| t07, t13 | Currency break or overdraft. No supported destination. |
| t08, t15 | Missing manifest member or repeated original ID. A CSV cannot reproduce the missing external inventory or force service-assigned IDs. Retain both positions as untested on that surface. |
| t09, t12 | Tied or date-only posting. One balance-consistent ordering cannot create missing time precision. |
| t10 | The two amounts can be calculated. An original peer is absent. The stricter identity question stays open even where the product can show an unnamed movement. |
| t14 | Zero opening, credit 9007199254740993.01, debits 9007199254740992.98 and 0.03. Full conditional attribution to both exact IDs. |

**The t06 finding matters for interpretation.** The source at R4C9 says 0.02. Subtracting 0.02 from 0.05 gives 0.03. The source-evidence reader marks the balance kind unknown and flags breaks on both debits. Its separate conditional calculation returns `ok` on recorded amounts. The research checker rejects every witness that contradicts the original. [balance_conflict.py](balance_conflict.py) requires that exact rejection plus all five mismatches. Changing only R1C9 to an explicit post-transaction balance heading gives the same conflict. A successful arithmetic response alone is unsafe as authority for a write.

## What the 2+1 exercise establishes

The production sequence is rules first, two independent first deliveries, then a blind review where applicable, followed by source checks, calibration and the original business commit conditions. [wire.py](wire.py) uses two separate loopback HTTP servers with fixed replies. [domain_review.py](domain_review.py) and [harness.py](harness.py) use the real pinned DSH CLI, its locked profile and the [official review gateway](../../app/services/official_review_gateway.py). The Linux fixture supplies host availability and scripted endpoint responses. No weights, real inference, packaged desktop, external provider or calibration set were used.

- [desktop_model_trial._first_packet](../../app/services/desktop_model_trial.py) sends a UTF-8 JSON object to `/v1/systemone`. Its keys are `state` and `questions`. The sole question, `choice`, has `type`, `instructions` and ordered `criteria`. The controls compare request bytes at `d1-2b` and `d3-nano`, both together and in isolation. Reversing replies cannot change the prompt. The first-vote routing threshold is 0.75. The 0.7499 control fails it.
- The blind schema requires only `choice` and disallows extra properties. No first reply or procedure is supplied before that turn. After the blind answer the harness checks delivery of both original replies and the exact procedure from [review-skills](../../resources/review-skills). A tool name in a menu is distinct from a served read. Case-database tools listed for dossier review were never invoked in these probes.
- [calibration.py](../../app/services/decisions/calibration.py) has no active entries here. A unit requires at least 300 adopted holdout decisions with zero errors. Review qualification also requires at least 59 adoptions with zero errors in each of the shipped and perturbed rounding runs. Other model, question, threshold and drift requirements still apply. The scripted controls cannot qualify a unit. The pair-group, pair-card and trace-route model switches remain off.

| Probe | Ordered choices | What the real interfaces do with the scripts |
| --- | --- | --- |
| Import | `direction`, `NEW`, `NONE` | The production pending item allows C3 at R5–R7. It refuses R7C5 and serves R7C3. A JSON final answer is required here. Matching first votes propose i02 and encounter the i03 conflict. |
| Payment | `R2`, `R3`, `DEFER` | The evidence precheck sends zero first requests on p02. The separate dormant-interface probe compares both originals, keeps the separate-payment and outside-row rivals, and abstains. The two calls are bound to case, revision and full membership. |
| Trace | `R1`, `R2`, `ALL`, `RANGE`, `DEFER` | The registered rule already supplies 40.03–50.03 in the mixed supplemental ledger. A separate inquiry reads the anchor and both competitors via `route_bounds`. The uncalibrated review admits nothing. |

The paired and trace dossier probes use `submit_verdict` with answer, confidence, cited basis and rival exclusions. In the scripted trace negatives a locator without an original and a missing read both fail evidence checks. A false full allocation fails proof. An abstention stays open. The supported conditional interval remains unmeasured for review.

The historical exception came from a harness callback returning `unsupported`. [claims.checked](../../app/services/decisions/claims.py) accepts `supported`, `insufficient` and `refuted`. The callback now returns the appropriate typed result. `python -B -m research.cloud_2p1.harness status-regression` deliberately reproduces the original exception through the CLI and checks the final three frames. No production enum, admission gate or business policy changed.
