# How many rows should an account request during discovery?

The [natural-order study](BOUNDARY.md) found that the eleven exact-account requests for a mixed 501-row account occupied much of the opening window. The native `GET /api/flows` route allows up to 500 rows. The research question is whether an initial membership check can use that limit while every visible page, event proof and ID-scoped lookup continues at 50. An account listing cannot substitute for the authority check on an original article.

## Checking the existing read contract

```bash
for size in 499 500 501
do
  python -B "$R/account_reads.py" --wasm "$W" --n 600 --size "$size"
done
for n in 7999 8000 8001
do
  python -B "$R/account_reads.py" --wasm "$W" --n "$n" --size 501
done
```

Each row is a separate isolated application with five tracked accounts. The mixed account, fan and aggregate-edge payer each have the declared size. The isolated account has one posting and the unknown account has two. The test binds each account by its resolved key, alternates which request size goes first and reads every page. It compares all returned row fields in their original sequence and every other response field except page and size. It also verifies expected IDs, amounts, units, endpoints and summaries. Neither unknown posting has a payer or payee. The 12.34 entry has unknown economic effect. Its companion has no movement.

All six runs matched. A request for 501 rows returned HTTP 422 without rows in each run. The counts below include successful discovery requests only. Bytes count decoded HTTP content. These are contract measurements, with no timing inference.

| Accounts | Size | Rows checked per limit | Reads at 50 | Reads at 500 | Bytes at 50 | Bytes at 500 |
| --- | --- | --- | --- | --- | --- | --- |
| 600 | 499 | 1500 | 32 | 5 | 2162423 | 2134966 |
| 600 | 500 | 1503 | 32 | 5 | 2166685 | 2139228 |
| 600 | 501 | 1506 | 35 | 8 | 2174001 | 2146544 |
| 7999 | 501 | 1506 | 35 | 8 | 2174001 | 2146544 |
| 8000 | 501 | 1506 | 35 | 8 | 2174001 | 2146544 |
| 8001 | 501 | 1506 | 35 | 8 | 2174001 | 2146544 |

The browser does not need an account scan when the incident edge inventory already establishes membership. For the 501 fixture the proposed change would reduce the mixed account's discovery requests from eleven to two. The unknown account would still require one. Both accounts would still need the normal 50-row ID-scoped read before showing any records. This test alone says nothing about interrupted reads, stale bindings, latency or memory on that path.
