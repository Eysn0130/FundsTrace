# V10 · Qwen CPU review after a real first disagreement

## Question and scope

Can a change confined to Qwen reduce time or peak memory for a
source-checked 2+1 recovery without losing an answer, changing a gate
or losing a single tool result? The [earlier M18 comparison](../evidence/duels.json)
found lower CPU and peak RSS for the separately identified ik build
on a blind question followed by a different foreground chat. It
reproduced the same wrong blind answer on both visits. The
[profile sweep](../BACKENDS.md#cpu-results--direct-harness-trials)
had one launch for most settings. Neither covered the cost of two
native first judges, investigation and a verified readback together.

Use only the [existing M88 development case](../RESULTS.md#m88--one-development-disagreement-through-both-dsh-stages)
with its complete original 752-byte packet. There is one question,
repeated within this diagnostic. All six prior M88 positions had
first-judge disagreement, a source-consistent blind and final answer
and an unresolved disposition. No new prompts, labels, retrieval or
product policy. This study is separate from the public issuer and
window cases, the M22 blind series and V9. No result here can alter
them. No comparison to unseen answers and no financial qualification.

## Frozen design

The [plan](qcpu_plan.py) requires the exact committed M88 and M18
observations, [release probe](../evidence/versions.json) and
[profile sweep](../evidence/ft25_qwen_profiles.json). It verifies
the prior identities of all eight launch configurations. Hash the
canonical JSON with its newline. No model is started in these checks.

```sh
python3 -B "$P/ft25/test_qcpu_plan.py"
python3 -B "$P/ft25/qcpu_plan.py"
```

Plan SHA-256
`68a00f7cf1dc9076f8cf01e4dbc7b0e8d193a314ffd2f312b71caac52c310d43`.
Run down the table once, then in reverse order with new processes.
Use independent, offline namespaces. No parallel trial, tuning after
first input, retry, shorter request or replacement. Retain failure
positions and partial timings. An incomplete trace earns no success.
Each model must remain on CPU. All Qwen arms use the same manifest
Q4_K_M bytes, one 32K slot, the 16K review limit, four threads, the
same Harness, no prompt caching and no image or GPU work. Preserve a
2,048 MiB guard after measured anonymous, kernel and shared memory.
Also reserve the M22 envelope, crediting only confirmed private
model pages up to the per-role allowance. Fail on insufficient room.

| Name | Qwen backend and change | Compare against |
| --- | --- | --- |
| stock | Official b12548 worker | Previous M88 for correctness and opposite visit |
| release | Official b13368 with identical flags | stock |
| ik | Previously measured ik_llama.cpp build with RAM cache disabled | stock |
| mmap | b12548, explicit mapped loading | stock |
| read | b12548, explicit read loading | mmap |
| flash | b12548, Flash Attention requested | stock |
| q8 | b12548, both KV caches Q8_0 and Flash Attention requested | flash |
| q4 | b12548, both KV caches Q4_0 and Flash Attention requested | flash |

The ik row changes an entire implementation, including its required
server arguments. Keep it a distinct backend. Its [CPU build](../ikbuild.py)
uses [a542e96c](https://github.com/ikawrakow/ik_llama.cpp/tree/a542e96c6b4cad8965abea59b962f86bd39a7645).
Compare end-to-end behavior. No kernel attribution or substitution
into an official worker identity. A requested setting is insufficient
to prove the kernel, actual allocation or precision. Neither challenger
can serve a first-model request or use an alternate confidence mapping.

## Required observations

* Check all bytes, executable identity and grants before use. Start
  with the original M22 serial Rust binary, b12548 and both typed
  first calls. Verify the input, every rival, ordered probabilities,
  choices, confidence, both existing cutpoints and zero output tokens.
  End first-worker residency before loading Qwen. Preserve raw replies
  privately and compare against the six earlier M88 outcomes.
* Use the original blind and separate budgeted investigation helpers.
  No blind tool, one source call, one delivery and a final request
  with the exhausted tool catalogue withdrawn. Never shorten history.
  Retain the unchanged 1,800 s budget, 180 s first stage, 120 s load
  limit, 360 s per review stage and 240 / 240 / 180 s physical review
  limits. Every inner limit is also bounded by the remaining outer
  clock. Start from a fresh grant and end it even on failure.
* Require exact bytes and digests of the issued requests and returned
  responses in their own attempt. Across attempts compare the original
  ID-mapped digest only after checking the live tool ID, arguments,
  result and following use. Report differing unmodified digests too.
  Compare rendered inputs, lengths, every token count, actual hits,
  complete answer digests, numeric confidence, evidence and verified
  readback. Independently reconcile each original at scale two by
  currency. No missing source, duplicate, stale callback, altered
  result, silent truncation or partial stream may count.
* Report both visits including failures. Charge preparation, startup,
  CLI launch, each role, tokenization, prompt evaluation, decode,
  tools, verified host return and cleanup. Include wall and CPU seconds,
  peak tree and anonymous RSS, maximum events, OOMs, survivors, wait
  for the first upstream content event and remaining budget. Missing
  counters remain unknown. No P95 estimate from two observations.
* Require both complete visits with unchanged first votes, rendered
  prompts, source facts, normalized requests, answer bytes and verified
  outcomes for a compatibility lead. Report even a single regression.
  A latency lead must also beat its matched control in each order on
  end-to-end wall. A memory lead must lower peak tree RSS on both visits.
  Report tradeoffs and absolute costs. Count only source-consistent,
  complete recoveries per wall minute and charge every failed offer.
  No performance claim for fragments. Keep all application defaults.
  Omit this isolated adapter to roll back. No result in this study
  confers decision authority.

## Rule for an independent foreground follow-up

Use the original M84 persistent grounded contract only if there is a
reason beyond a short benchmark to try another profile. For each lead
in either metric above, also require that it beat stock on the same
metric in **both** orders. Require complete matching historical controls
for the lead and stock and immediate cleanup of every corresponding
process. For each metric select the smallest worst-order ratio to stock,
breaking ties by table order. Resolve latency first. Deduplicate the
two selections. Keep the complete matched implementation and arguments
of each selected profile fixed. If neither passes, retain the exclusions.

If eligible, separately register an experiment with the original M22
resident path, a stock bridge, then the selected profiles in this order
and the exact reverse. Use the same independent M22 retrieval path and
official DSH host, two separate sessions, two source deliveries, eight
follow-up recalls, alternating owners, original grants and full 32K chat
budget. No prefix sharing, no request rewriting and no switch to a
different engine within a position. Measure first content separately
from tool fragments and verified host return, memory, cost per correct
turn and every refusal. Require both orders. A short comparison cannot
qualify a long interaction or change a desktop default.
