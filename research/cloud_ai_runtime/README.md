# FundsTrace local inference research

**Decision for this phase: retain production unchanged.** The next engineering candidate, if separately authorized, should be a Rust scheduler around pinned llama.cpp b12548 children and the official DSH CLI. Start with one CPU inference at a time. Compare opt-in paired CPU judges and foreground-only partial Vulkan offload independently. Keep the shipping path for rollback. No speedup, GPU compatibility, model accuracy or financial adoption was established.

The active phase is static research only. The draft Cargo files, empty placement module and incomplete staging utility predate that boundary. They do not implement a usable runtime. Do not execute them as a qualification procedure. No real model was loaded. The [progress log](PROGRESS.md) distinguishes artifact probes, prior setup, failures and planned work.

## Decisions and evidence

| Question | Decision | Supporting analysis |
|---|---|---|
| What is worth building? | Small Rust supervisor for admission, fair dispatch, process lifetime and receipts. Keep numerical kernels and agent composition upstream. | [Scheduler and failure handling](SCHEDULER.md) |
| Can 4 or 6 GB laptops participate? | Existing 7500 MiB total gate excludes them. Test lower splits on individually verified hardware later. Never promise fit by product name. | [Windows matrix, memory arithmetic and measurement](WINDOWS.md) |
| Can a compatible-looking endpoint reuse a threshold? | No. D3 confidence differs across engines. Individual agreement and blind votes cannot confer write access. | [2+1, DSH, chat and knowledge](PROTOCOL.md) |
| Which alternative comes first? | Compare a newer same-family release before a new inference stack. Keep mistral.rs and ik_llama.cpp as Qwen-only challengers. Evaluate scalable servers separately if authorized. | [Pinned backend matrix and ablations](BACKENDS.md) |
| What constitutes a win? | More correct verified outcomes per cost or better foreground time with original correctness, isolation, deadlines, fairness and resource limits intact. | [Independent evaluation protocol](EVALUATION.md) |

## What the sources change

- **A GPU can help a foreground session yet harm the whole queue.** If the review profile stays on CPU, alternating calls may reload Qwen and extend post-chat grace. Charge that transition, preempted reviews, revalidation and pressure to the same offered trace. [Runtime switch policy](../../app/services/model_runtime.py#L694-L708).
- **A 16K review does not free half of the shared 32K server.** For the upstream 9B layout, dense FP16 KV alone is about 1 GiB at 32K before recurrent state, graphs, checkpoints or weights. The split and placement determine which pool pays. Verify against the actual file and worker.
- **Measure the first pair by latency.** At a four-CPU quota, parallelism wins only if the slower concurrent branch plus synchronization and added load is shorter than both serial calls together. Cache contention can reverse that relation. Measure the end-to-end result.
- **Chat latency and correctness depend on the full transcript.** A prefix hit, a smaller tool catalog or a shortened prompt can look like a gain. Require unchanged grants, evidence, ordered options and token accounting, plus proof that the right response reached the same current owner.
- **There is no calibrated adoption path for this experiment.** At the frozen base the calibration table is empty. A valid proposal, a verified synthetic transaction and a formal adoption are separate outcomes. No financial throughput number can be inferred from a model benchmark.

## Later implementation order

Each row is conditional on a new authorization. Do not advance after a failed gate. Keep work in the dedicated research directory and all build outputs, model files, traces and private replay packages outside Git. No deployment is implied.

| Stage | Deliverable | Required exit evidence |
|---|---|---|
| 1. Provenance and baseline | Verify external toolchain, exact weights and Linux CPU or separately authorized Windows artifacts. Freeze synthetic source and independent labels. | Full hashes, allowable use, clean environment, versioned fixture inventory, original outcomes and retained first failures. The interrupted partial file cannot serve as verified input. |
| 2. Transport control | Serial reference, private local worker launcher, native D1 and D3 adapter, strict scorer and audit log. | Authenticated ownership, full request parity, all native probabilities, confidence refusal cases and zero output tokens. A disabled Rust dispatch path must prevent the candidate receipt. |
| 3. Complete original flow | Exact DSH release and registered blind/investigation profiles, foreground multi-session chat, knowledge engine and real embeddings. | Matched transcript and tool results, actual citation readback, valid source checks, no ambient authority or egress. Report platform exclusions without weakening host checks. |
| 4. Scheduler | Standalone Rust library and driver, single owner event loop, serial control, fair queues, reservations, warm lifecycle and bounded paired judges. | Deterministic state-machine tests, crash and cancellation replay, actual process cleanup and original-task reconciliation. Verify every role's Rust dispatch and backend response. |
| 5. Laptop probe | Read-only Windows inventory and separately scoped worker telemetry, policy vectors, isolated CPU and GPU experiments. | Actual adapter join and headroom, observed effective layer map and per-process engine activity. Classify simulations separately. No driver or power changes. |
| 6. Performance | One-factor experiments on development data, then frozen paired evaluation on fresh synthetic holdout. | Report distributions, denominators, failures, confident or inconclusive comparisons and all correctness diffs. No broader qualification from isolated runs. |
| 7. Optional concurrency | Full-context multiple slots or separate workers. Compare continuous batching, cache, prefill and compatible server alternatives. | Per-slot isolation, revocation, fair recovery, unchanged output contract and bounded memory. Preserve a safe single-worker mode. |
| 8. Handoff | Reviewable profile identity, rollback evidence, unresolved risks and separately reviewable integration proposal. | Technical review, formal independent qualification and explicit integration authorization remain separate. No automatic rollout. |

### Evidence that the candidate did the work

The future driver must record one chain per accepted request. Bind the host's request digest and authority epoch to the scheduler's dispatch ordinal, worker birth identity, checked endpoint, profile digest, transport byte count, native usage, reply digest, verified tool deliveries and host terminal receipt. Record worker exits and rejected attempts on the same timeline. Correlate using opaque local IDs. A process-local timer or log message alone is insufficient.

As negative controls, disable the candidate channel, withhold a worker lease, invalidate a generation between response and delivery, and supply a mismatched profile. The system must not silently use a direct provider and still issue a candidate receipt. For paired work verify actual overlapping request intervals on independent processes, not merely two queued jobs. For a cache claim require native cached-token evidence. For offload require the process-specific evidence in [WINDOWS.md](WINDOWS.md).

### Handoff and rollback

For the later opt-in design, the host chooses one immutable profile before exposure. It delegates timing and bounded transport only. An unsupported profile returns unavailable. A valid CPU fallback can be chosen before first input under the documented narrow failure policy. A mid-flight error fails that attempt closed. Stop new admissions, revoke active grants, drain or reap owned children, verify no remaining listeners, drop process credentials and cached scopes, and return subsequent independently authorized work to the original path. Preserve the original case's committed results. Rollback never rewrites an earlier receipt or grants a new write.

**Current stopping point:** static design is complete. Wait for a separate implementation or hardware decision. No job is scheduled to start.
