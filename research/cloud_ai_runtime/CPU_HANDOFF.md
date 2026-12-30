# Isolated CPU handoff

**Keep the serial CPU path as the research reference. Keep application
defaults unchanged.** The strongest result was same-session text
reuse. No change qualified for the issuer and window investigations.

All trials here used synthetic inputs on an isolated Linux host
with a four-vCPU quota and 16 GiB ceiling. Source agreement, runtime
delivery, business verification and actual writes have separate
records. Cost per settled financial task is unknown.

## What to choose for another isolated test

| Demand | Evidence and tradeoff | Boundary |
| --- | --- | --- |
| Ordinary calls | Start with [M22 serial](RUN.md#private-host-interface). Verify the original worker, response and owner before use. | Native Linux b12548 CPU. Use the production manifest, exact build and unmodified gates. |
| Tool-free text inside one current session | [Scoped streaming](RESULTS.md#m22-cli-series--two-orders-full-history) retained 26 of 26 answers. First text P50 / P95 was 7.15 / 44.44 s versus 27.32 / 56.53 s buffered. Correct turns per wall minute rose from 1.96 to 3.79. Streaming without reuse reached 1.77 correct/min. Scoped reuse increased peak tree RSS from 9.47 to 10.05 GiB versus buffered. Its slowest switch took 60.57 s to first text, worse than buffered. | Release only provisional text. Require the exact acknowledged prefix and current owner. Zero transition hits. Do not use this result for reviews, tools or changed authority. |
| Mixed queue | [M22](RESULTS.md#m22-mixed-series--both-orders) kept 22/24 correct per mode. Residency raised correct jobs/min from 4.0726 to 5.1233, cut launches from 16 to 10 and raised peak tree RSS 16.4%. Chat queue maximum and median lookup time worsened. | In [mixed FT25](ft25/MIXED.md#what-changed-with-foreground-residency), foreground work finished sooner but complete investigations fell from 2/4 to 1/4. Leave residency opt-in. |
| Pending embedding work under one grant | [V6](ft25/KNOWLEDGE.md#v6--measured-lookup-packing) preserved all 144 eligible deliveries per mode and withheld six per mode. Correct citations/min rose from 185.210 to 212.268. Setup varied between runs. | Group only requests already present. No extra dwell for a foreground arrival. Verify every original page and rival before publishing a citation. |
| Interactive retrieval during saturated indexing | [V7](ft25/INTAKE.md) served 8 of 8 burst lookups versus 0 of 8. Both retained 256 of 256 index returns. Index P95 rose from 156.566 to 157.657 s. | Use at most one outstanding batch per producer in this workload. Count producer wait from original arrival. Keep eager submission available outside this pattern. |
| Deadline-sensitive first requests | [V8](ft25/DEADLINE.md) reduced P95 notification delay after expiry from 71.204 to 3.323 ms. Dispatch to removal P95 rose from 121.570 to 123.004 ms. | A refusal is separate from confirmed worker removal. Do not spend the same memory or grant on another call before removal. |
| Original issuer and window investigations | [The ordered FT25 comparisons](DSH_RUNTIME.md#v4-complete--no-placement-change) establish no placement fix. Preserve the original 1,800 s timeouts, mixed-stream denials, bounded prefixes and failed proofs. | No retries outside the original clock. Keep the 131,072-byte cap, terminal parser, ordered tool chain and semantic proof separate. |
| Desktop device choice | [The portable policy runner](WINDOWS.md#verified-offline-observations) exercised 624 simulated offers. It has no dispatch capability. | No actual device, driver, heat, TGP, power, headroom, performance or Windows delivery was validated. Never count shared RAM as dedicated memory. |

## Verify existing measurements first

Use the full history on `codex/cloud-ai-runtime` from the repository
root. No model, raw traces, service, compiler or network is required
for these three checks. Each line prints a SHA-256 of the projection
including its final newline. Omit the pipe to read the JSON.

```sh
set -eo pipefail
P=research/cloud_ai_runtime
python3 -BEs "$P/ft25/cpu_replay.py" | sha256sum
python3 -BEs "$P/ft25/cpu_charge.py" | sha256sum
python3 -BEs "$P/ft25/cpu_foreground.py" | sha256sum
```

| Readback | Expected SHA-256 |
| --- | --- |
| [447 pinned files, 90 receipts, 22 verifier results](RUN.md#offline-public-cpu-readback) | `95790aad8865b0fcf70080a8b07c760037675d214e82984abbd893418f38dbaa` |
| [42 timing visits, including readback and preparation](RUN.md#exact-cpu-timing-audit) | `9aa9259903db45463a53087515f5d2812e5b76414944f788783737c80d914976` |
| [234 reconstructed request hashes and both mixed orders](RUN.md#public-foreground-and-mixed-queue-check) | `86f9e7bc7354f670c04b3358a3f0846005ae8bcdd5b48873446f9ebfc9e1c1d3` |

The three readers at `99959899e80097e2da0685c7d62e23d170b9da7b`
agree across Python 3.11.18 and 3.12.14. A prior synthetic timing
assertion sometimes disagrees by one microsecond. Preserve that
failure. The independent integer check found no discrepancy in the
published charges. No old assertion or result was replaced.

For the crosswalk, stage the [five pinned public inputs](ft25/INTEROP.md#public-attempt-readback)
and public transport, then follow the [peer option](RUN.md#offline-public-cpu-readback).
The two extra verifiers compare the actual alias receipt and rejection
controls. Without these inputs the peer comparison remains unperformed.

## Runtime identity

The isolated [Rust supervisor](src/main.rs) and [admission policy](src/scheduler.rs)
at M22 `45d5ddae4a68d3425ce01b1b5a3a8c856db098af` used executable
`4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3`.
The [private host interface](RUN.md#private-host-interface) requires a
trusted issuer in an isolated namespace. Use [setup](RUN.md#setup)
only with verified external artifacts and an unused destination.
The [worker](worker.py) checks b12548, role and manifest weights.
D1-2B and D3-nano use `/v1/systemone` with zero output tokens.
Qwen3.5-9B uses the official DSH CLI in the CLI series and reviews.
Qwen3-Embedding-0.6B supplies vectors. Keep native-only studies separate.

The [FT25 review controller](DSH_RUNTIME.md#controlled-binary-comparisons)
used executable `2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81`.
The original peer executable remains distinct. Changing the compiler
or source layout changed the bytes. Path remapping alone failed.
Holding the compiler and virtual Cargo source root fixed reproduced
all 25 libraries and the executable even after moving the registry,
target and toolchain roots. Require the historical binary for historical
measurements. Keep the [eight other build pairs](ft25/cpu_replay.py)
separate by study.

## What did not qualify

* **2+1 review.** The [public transport](DSH_RUNTIME.md#archived-observation)
  ended in HTTP timeouts for issuer at 1,802.88 s and window at
  1,801.70 s, including unwind. The archive cannot locate the final
  stall. Keep the 180 s first, 360 s blind and 1,800 s overall
  budgets across all retries. Our [two reference orders](DSH_RUNTIME.md#reference-dispatch-results--frozen-controller-020)
  had exact initial inputs but later evidence diverged from the
  timeout traces. Issuer reached a mixed text and tool denial twice.
  Window reached two terminals, with one failed proof and one
  unmeasured vote. [V4](ft25/TOPOLOGY.md#placement-decision) completed
  one investigation out of four per placement. No placement qualified.
* **Interoperability.** The [attempt crosswalk](ft25/INTEROP.md#compatibility-record--ft-audit-5-1229)
  joined four histories and 26 ordered deliveries. All four ID pairs
  differed. Keep eight opaque aliases, four runtime verification nulls,
  four business false values, zero recorded adoptions and four unknown
  measured writes. The [unmatched window prefix](DSH_RUNTIME.md#first-pinned-order--two-failures)
  at `bf671882` observed 131,073 bytes against 131,072 with no terminator
  in the observed bytes. The remaining length and eventual producer
  outcome are unknown. A bounded refusal earns no speed credit.
* **Concurrent first judges.** On [V9 fresh](ft25/LANES.md#v9-separate-fresh-results--three-owners-per-wave)
  serial delivered 0.802 jointly correct pairs/min and three D3
  processes 0.840. Median verified time rose from 37.049 to 46.136 s
  and peak tree RSS from 4.577 to 9.967 GiB. All profiles had 12/48
  jointly correct, including 0/24 mandatory holds. Four of eight
  proposals at 0.75 were wrong. At the carried cut there were no
  proposals. Original counts and exact scaled sums including every
  rival reconciled in all five currencies. Matching the baseline
  preserves its errors. The [incomplete M22 panel](RESULTS.md#m93--fresh-campaign-stopped-without-reveal)
  stays unscored and closed.
* **Placement.** [V12](ft25/PINNING.md#v12-development-results)
  retained all 336 development offers and the original outcomes,
  28/48 jointly correct per mode. The fastest setting gained 20.54%
  over serial. Its mirror lost 4.56%. Neither family met the rule
  for fresh confirmation. No additional sample was drawn.
* **Alternate Qwen settings.** Keep the original [V10 setup failures](ft25/QWEN_CPU.md#v10-first-series--no-completed-reviews)
  separate from [V10.1](ft25/QWEN_CPU.md#v101-measured-recovery--new-positions-only).
  The latter rounded the remaining time down to whole milliseconds.
  It completed 16/16 repeated reviews of one question. All remained
  unresolved. The ik worker changed confidence and token count twice.
  Flash Attention requests led in the short reviews but lost in
  [V11](ft25/GROUNDED.md#results-for-the-registered-eight-positions).
  All 80 alternating turns and 16 citations passed. Original residency
  yielded 1.6874 correct turns/min, stock bridge 1.6268, flash 1.5559
  and read loading 1.4099. Read loading reduced sampled tree RSS
  while increasing anonymous memory and hard limit events.
* **Capacity.** The [backend comparisons](BACKENDS.md) include
  b13368, ik and mistral.rs. Two full 32K chat slots require 24 GiB
  under this experiment's guard. They were refused here. The
  [laptop matrix](WINDOWS.md) covers older cards, Ampere laptops and
  hybrid configurations only through policy simulations. Any physical
  qualification needs its own driver and adapter identity, dedicated
  headroom, host memory, power, thermal, cancellation and cleanup checks.

## Independent decision

The semantic owner's [public replay note](https://github.com/Eysn0130/FundsTrace/blob/f503f5ebdb2a3f3c6cb081a0584726658137d4ab/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
at `f503f5ebdb2a3f3c6cb081a0584726658137d4ab` has SHA-256
`0be2d4dbc3e40c6048cce2255f9e3c9ee18f3ce0c3be938afdfeb066ef41d3aa`.
The [runtime decision](https://github.com/Eysn0130/FundsTrace/blob/f503f5ebdb2a3f3c6cb081a0584726658137d4ab/research/cloud_2p1/phase2/know_v1/runtime_decision.json)
has SHA-256 `9939f4dacc7a614fc563ca6d41a0fc7e2f17d1ae39a5bfe59cda381204395594`.
Its bound [runtime report](DSH_RUNTIME.md) still matches
`f64d529729f47d6d83519818b6cf0666f719d26a0b7cec98cf0301a38eb77397`.
The disposition is `not_selected`, the reason is `no_candidate`
and activation is false. Keep the registered defaults. This decision
applies to the referenced handoff. It supplies no independent
qualification of later CPU studies.

## Admission and rollback

1. Check immutable model, role, backend, CLI, worker and build hashes,
   weight licenses and available memory before the first input. Keep
   the original D1 and D3 confidence contracts. D3 entropy confidence
   near 0.531 on b12548 and vLLM top probability 0.9 for the same
   90/10 distribution are incompatible measurements. Never transfer a
   threshold. See [compatibility checks](test_score.py) and the
   [Rust receipt](ft25/lanes/src/receipt.rs).
2. Establish current case, session, generation, grant, edition and
   source under the trusted host. Check permission, issuance, role,
   revision, model and runtime. Bind each original request before
   dispatch. Account for all workers, context, KV, caller and guard
   memory. [M22](src/scheduler.rs#L271-L296) reserves 2,560 MiB for D1,
   3,584 for D3, 11,520 for Qwen and 1,792 for embedding. Add unrelated
   use and 2,048 MiB of headroom. Unload first judges before either
   of the other roles. Preserve a physical 32K chat slot even for
   a 16K review. The isolated [recovery series](RESULTS.md#m22-process-recovery-and-refusal-checks)
   exercises import holds, cancellations, stale replies and failures.
3. Enforce one authorized evidence call per allowed turn. Keep every
   rival, scale, currency, identity, source coordinate and exact byte
   order. Validate profile and ownership again at the response and
   immediately before handoff.
   An answer or negotiated schema cannot authorize adoption.
4. On withdrawal, source change, pressure, interruption or stale reply,
   block delivery. Cancel pending work and verify the original worker
   group has exited. Invalidate references, credentials and context.
   Preserve the attempt, its deadline and any prior committed records.
   A new grant must establish new authority. Permit a qualified CPU
   fallback only before exposure and after a fresh admission check.
5. The rollback point is the application at
   `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3`. To roll back,
   omit the experimental controller and start a newly authorized
   invocation on the unmodified path. Do not combine measured
   gains across studies. A change of executable, deployment platform,
   device, quantization, window, prompt or authority requires its own
   exact validation and any applicable independent qualification.
