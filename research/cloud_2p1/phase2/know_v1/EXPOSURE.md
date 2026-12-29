# Debit subsets and prior funds

[Read the independent check](exposure.json) with the [47-window application evidence](CENSUS.md). The unit here is a nonempty subset of physical outflows in a supported window. These subsets overlap. They reuse the same observations and earn no additional decision credit. The 127 subsets happen to have the same count as the original cross-domain population. No score, adoption or model attribution changes.

## Can a matching amount identify a destination?

Twenty subsets have the same gross amount as the incoming principal. **Fifteen admit a smaller contribution from the principal**, across eleven different windows. Ten of those fifteen are proper subsets. Four of the fifteen can be paid entirely with earlier money. The gross sum alone cannot prove that the principal funded those destinations. Conversely a positive lower bound establishes some contribution, without establishing the entire amount.

| Explicit currency | Supported windows | With earlier funds | Debits | Subsets | Fixed contribution | Variable contribution | Gross match | Match without forced attribution | Could use only earlier funds on a match |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| CNY | 13 | 6 | 34 | 71 | 38 | 33 | 13 | 8 | 2 |
| USD | 8 | 8 | 24 | 56 | 3 | 53 | 7 | 7 | 2 |

Within the currency-specific counts, 52 CNY subsets and 33 USD subsets have a strictly positive minimum. A positive minimum can still admit a range. In 14 windows the joint minimum exceeds the sum of individual minima. In eight, summing individual maxima would exceed the joint maximum. Never draw simultaneous conclusions by adding bounds attained in different allocations.

## Three priority windows

The three new rule completions contain nine debits. All include prior funds. Of 21 overlapping nonempty subsets, 20 have a variable contribution. All six matches to the gross principal are proper subsets. Each admits a smaller contribution, and four admit zero. Each of the three windows has both joint bounds strictly tighter than the sums of the corresponding individual bounds. A single selected route would overstate the evidence in each window.

## Independent method

Run `python -B -m research.cloud_2p1.phase2.know_v1.exposure`. It verifies the published coordinate receipt and reconstructs the open statements, original inventories and manifests. The checker accounts for all 203 physical rows, including the preceding balance row in each statement. Among 26 withheld windows, seventeen physical inventories lack a required observation and one supplies a repeat in place of a required observation. None of those 26 is used to infer a value, a lower bound, a destination or a negative transfer.

For the other 21 windows, all funds are available before the debits. Establish the account, exact currency, earlier balance, principal, every debit, closing balance and strictly increasing times. Use integer hundredths throughout. Treat each debit and the carried balance as a separate use of funds. Each can receive between zero and its gross capacity from the principal. The assignments across **all** uses must exhaust that principal. Earlier funds fill every remainder. Check conservation and both funding balances after each physical movement.

To find all subset endpoints, assign every use except one either zero or its full capacity. Compute the last allocation by subtraction and keep only feasible schedules. This suffices because if two allocations are strictly inside their bounds, one can move a small amount between them in either direction and remain feasible. Such a point is not a vertex. Linear subset sums attain their extrema at vertices, and here every vertex has integral cents. Compare actual per-debit and joint readbacks to these independently generated bounds. Recompute the tracked selection with physical positions, preserving ranges without destination edges.

## Checks and limits

The proof digest binds exact assignments and endpoints to the source, manifest and currency. It never publishes original labels or combines money across windows. The proof covers one inflow followed by at most four debits in this specific statement format. Interleaved inflows require a separate proof.

The small independent exhaustive oracle evaluated 3,600 ledgers, including 2,313 impossible ones. All 12,341 subset endpoint comparisons in feasible ledgers matched. Separate controls cover malformed money, out-of-scope selections, and a principal one cent above the consecutive-integer limit for binary64. The public readbacks rejected 357 changed rows, balances, clocks, monetary fields, selections and claims. These are offline controls only.
