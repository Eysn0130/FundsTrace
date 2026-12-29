# Separate retrieval and delivery experiments

The [runtime crosswalk](INTEROP.md) covers requests, evidence delivery,
responses, revocation and build identity.

No text, tool call, lookup, vector or authorization from these tests is
available to either FT25 investigation. They use a public three-document
synthetic corpus from [M22](../workloads.py), in their own PID and network
namespaces. No knowledge promotion, financial decision or database write
is authorized. Neither experiment claims a WeKnora import or a live desktop
result. The desktop bridge and engine have additional release gates.

## Model work and vector reuse

Use the predeclared four runs and 15 request sequence in [PLAN.md](PLAN.md).
The test derives document order from edition, uses the full query instruction
only on the query side, checks actual prompt counts and reads the original
text on every citation. The control erases retained vectors. Only a valid
matrix in the same session, case, issuance, grant, source, edition, revision,
role, model and runtime may bypass model work. Nothing bypasses ranking
or citation verification. Every rebind or revocation must fail closed.
Use the M22 supervisor and M27 controller, with both binaries verified.
New names are mandatory on repeat.

```sh
for p in a1:control b1:cached b2:cached a2:control
do
    python3 -B "$P/ft25/vector_box.py" "$R" "vector_${p%:*}" "${p#*:}"
done
python3 -B "$P/ft25/vector_report.py" "$R" vector_a1 vector_b1 vector_b2 vector_a2
```

## V5 application relay boundary

Run this separate correctness experiment after the controller and mixed
comparisons. Enable no vector cache here. Use actual
[Relay](../../../app/services/knowledge/relay.py), its engine and
per-question capabilities, one serial M22 supervisor, b12548 and the
shipping Qwen3-Embedding-0.6B. Only the embedding artifact is mounted.
Production source and dependencies are read-only. Use a new source and
query grant per step and fresh relay secrets in memory. The only
positive endpoint is loopback POST `/v1/embeddings`. Each source batch has
three complete documents. Each lookup batch has three complete queries.
The host reads the exact upstream JSON once while authorized and returns
it unmodified. No generation or remote provider.

Exercise A, B, A again with a new epoch, then A with a changed source
order and a separate final revocation attempt. Reject each stale
question capability, DSH embedding call, two generation attempts,
unregistered text and read after revoke. Keep protocol denials separate
from actual model invocations. A deliberate last withdrawal between
real model completion and the first relay byte must deliver no vector
and no citation. Charge that real inference too. Recompute all three
rival ranks and source digests on each released question. Expected totals
are ten actual embedding batches, 60 denied HTTP attempts, one withheld
real query batch and 12 eligible citations. Preserve incorrect results
and all failed attempts. These are test obligations, not observations.

```sh
python3 -B "$P/ft25/relay_box.py" "$R" relay_first
"$R/ft25/venv/bin/python" -B "$P/ft25/relay_readback.py" "$R" relay_first
```

If the process fails, keep the attempt in scratch. The unchanged serial
supervisor alone remains available without this experiment. No automatic
retry, keyword substitution, grant renewal or product activation.
