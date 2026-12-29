# Rust supervisor design

This design predates M6. See [the runnable subset](RUN.md) and measured evidence before assuming coverage. The original desktop remains the sole rollback target. [Protocol](PROTOCOL.md), [device admission](WINDOWS.md), [engine alternatives](BACKENDS.md) and [evaluation](EVALUATION.md) define separate obligations.

## Boundary and decision

Keep the existing host responsible for grants, evidence construction, review policy, calibration, cancellation intent, financial verification, writes and readback. Keep DSH as the actual agent and llama-server as the inference worker. A Rust supervisor owns **when** a validated local request runs, its resource reservation, worker generation, cancellation and transport. It has no business DB connection or authority to settle a result. It cannot rewrite a prompt or mint a grant.

| Alternative | Why consider it | Decision |
|---|---|---|
| Existing Python provider and process lifecycle | Lowest integration and rollback risk, known serial behavior | Immutable control. Retain if scheduling does not improve correct end-to-end outcomes. |
| Rust sidecar with isolated server children | Explicit ownership of concurrent admission, timers, transport and teardown, separate failure containment | Preferred experimental shape. Charge IPC and process cost, require a kill-on-close tree and explicit evidence that Rust dispatched work. |
| Rust library loaded in production process | Fewer IPC copies | Later option only. ABI, panic and process-wide crash risk expand scope. No root native dependency. |
| Direct libllama bindings or Rust inference rewrite | Finer prefill, cache and tensor controls | Defer. Would need to reproduce native decision formatting, normalization, numerical behavior, tokenization, tool and stream handling and containment. |
| Multiplexed external model service | Economies of scale for many active scopes | Exclude remote execution. Later local multi-slot experiment only after isolation and full capacity proof. |

The first implementation can expose the same core through a standalone crate and a local test binary. A test host supplies synthetic role-specific requests over inherited handles with length limits, version negotiation and per-launch challenges. Disallow general URLs, paths and user-provided command lines. Use one control channel for cancellations, independent of full result queues. Do not expose listen ports to a renderer. Validate bounded frames, duplicate keys, unknown fields, integer ranges and end of message before allocating. The host retains the original serialized bytes. A data handle can be redeemed once for its role and attempt.

## Types and invariants

| Object | Required information and ownership |
|---|---|
| Authority | Opaque issuer handle, case instance, canvas where applicable, owning session and generation, binding epoch, source and analysis revisions, preview/edition, permitted stage and tools, expiry, cancellation epoch. Host validates at use. A visible identifier grants nothing. |
| Work | One original decision or conversation turn ID, unique attempt, stage, lane, scope, submission sequence and monotonic constraints. A paired first request has one parent and two immutable child roles. |
| Profile | Weight and backend hashes, build, CLI and profile digests, tokenizer and template, confidence contract, ordered settings, contexts, slots, KV, sampling, layer placement, driver/device cohort and qualification status. Record worker counts even where the host revision omits them. |
| Reservation | Host physical and commit bytes, device-local bytes by adapter and node, active CPU lanes, launch overlap, sequence capacity, owner and generation. Release exactly once after acknowledged completion or confirmed death. |
| Worker | Role, exact profile, opaque child handle, creation identity, checked listener, generation, state, active leases, pending start waiter set, idle epoch and optional last scope. A reused PID or port never carries trust. |
| Attempt receipt | Parent ID, stage and attempt, profile and worker generation, dispatch sequence, input and response digest and lengths, usage, deadlines, transition timestamps, terminal reason, observations of cache and pressure. No raw evidence, secrets, host identifiers or model text in shared logs. |

[Queue binding](../../app/services/decisions/queue.py#L133-L147) includes packet and question versions, policy and threshold. [First and full revisions](../../app/services/decisions/queue.py#L218-L265) are distinct. Never replace either with a Rust fingerprint or a digest of the text alone. Correlate them alongside a more detailed experimental profile. Do not manufacture a product revision on unsupported platforms.

## Single writer and cancellation

Use one state owner for admission, grant epochs, deadline heap and lifecycle. Blocking I/O, token counting, process waits and host checks run outside its critical section. Each completion carries the original worker generation, grant epoch, job and attempt. Ignore stale completions for output but still account cleanup. A bounded command queue reserves capacity for cancel, close, pressure and write hold. Exhaustion returns a typed busy outcome to the caller. No lost accepted jobs.

1. On submit, verify issuer, policy, exact input digest, eligible route and remaining time. Deduplicate only identical attempts from the same issuer. A retry has a fresh attempt tied to the original denominator. Reject conflicting reuse of an ID.
2. Queue by class then by authority scope. Freeze evidence and options in immutable host memory. Waiters hold no model slot. Reserve the joint incremental resource vector in one transition before starting a worker. A queued or cancelled waiter cannot strand a partial resource allocation.
3. Coalesce identical starts. A start is registered before it can accept work. Move through absent, reserved, starting, attesting, ready, leased, idle, draining and reaped. A failed or replaced worker increments its generation and loses its prefix, endpoints and credentials. Old idle timers compare the idle epoch and outstanding leases before acting.
4. After load and connection, recheck the grant, cancellation epoch, source revision, profile and remaining time. Serialize the transition to sending with withdrawal. Mark possible exposure **before** the first send operation. An uncertain send is treated as dispatched. Validate any late host response against the same epochs. Never hold the state lock during a network call.
5. On cancellation revoke immediately, stop new calls, close active sockets, signal owned worker or task, discard partial frames and revoke prefix. Drain or reap before reusing capacity. A stream that already forwarded content ends interrupted. Do not synthesize a final packet. A child that cannot be proved dead remains quarantined with its reservation charged.
6. Terminal evidence returns to the issuer for a separate current-source check. A request has exactly one terminal status. A stale readback cannot succeed. A prior committed result stays with its original case. A subsequent withdrawal has independent readback. Never infer rollback or repeat a write from an interrupted acknowledgement.

## Resource policy

**Serial control.** Match [runtime parameters](../../app/services/model_runtime.py#L49-L106) and [lease creation](../../app/services/model_runtime.py#L733-L785). One active inference at a time in the serial research control. Maintain distinct role processes, one sequence each. Production can serve some independent foreground work concurrently, so also report its unmodified behavior separately. A serial reimplementation alone cannot stand in for production.

**Paired opt-in.** Reserve both judges together. Use separate child processes, each with its own grant, request, connection and reply. Require the exact same immutable question bytes. Start together only when both are healthy within budget. Emit results in D1 then D3 order irrespective of completion. A failure or withdrawal cancels its sibling and invalidates the incomplete pair. Never combine attempts. Serial downgrade is possible only before either input under a predeclared eligible profile. If a profile change requires new authority, return to the host. Keep all first failures.

**CPU.** Bound schedulable workers by affinity, effective quota and configured host allowance, including simultaneous prompt and generation workloads. On a four-CPU budget compare 4 serial against 2+2 and 1+2 with spare headroom. Account for auxiliary server pools and the Harness separately. Do not allocate two four-thread workers concurrently on that budget. Qwen answer generation stays at four under the reference. If unavailable, defer or qualify a new profile. [Windows prompt workers](../../app/services/model_runtime.py#L514-L524) use a separate physical-core rule. Log real process CPU time, oversubscription and throttling. Core count alone is no guarantee.

**Memory.** Use [Windows budget rules](WINDOWS.md) or the tighter of cgroup and physical constraints on Linux. Respect the reference split below 24 GiB total between D1+D3 and Qwen+embedding. At 24 or above still require live capacity. Unknown limits never authorize more concurrency. The four file sizes sum to 9,971,661,440 bytes before runtime costs. Treat the files as identity evidence only. Use observed committed and resident envelopes with reserves. A large write hold prevents any new launch. Release active capacity only after owned teardown. A release notification wakes queued jobs for fresh admission.

**Warm lifecycle.** Match the 120 s start bound, 300 s idle expiry, 5 s stop bound and two consecutive failed starts circuit breaker from the source. Reuse only with verified identical profile and generation. Recheck health, owner, power and pressure before lending. Under pressure drain idle index workers first, then unused incompatible groups, with least-recent use inside a class. A foreground-arrival prediction may never preempt active work on its own. Count every eviction, reason and following reload. Never trade a context reduction for residency.

## Scheduling and fairness

- Preserve [foreground arbitration](../../app/services/model_runtime.py#L1143-L1208). Chat and interactive knowledge have priority. Interrupt conflicting blind review or batch work. A foreground embedding query need not displace a review already in the Qwen group when independently admissible. Under split memory, a switch can displace the first pair. A startup answer check yields to foreground. Batch indexing is eligible only while higher classes and holds permit. Preserve the 20 s grace and 60 s total when changing from foreground GPU to CPU review. No repeated backend switching to accommodate indexing.
- Within each class use FIFO per scope and round-robin across ready scopes in the first experiment. At most one in-flight turn per session, with each scope consuming one grant per round. Compare deficit round-robin as a separate variant for uneven input lengths. Debit bounded estimates of prompt plus allowed output work, reconcile against observed service time, cap carryover and charge a paired job for both children. Never let a stream of new sessions bypass earlier queued scopes by re-entering at the front.
- Skip a temporarily inadmissible head only across independent scopes. Keep its place and first-enqueue time. Count skipped rounds, blocker and eligible wait time. On a fully occupied high-priority lane strict priority can starve indexing. Report wall-clock starvation and concurrency saturation explicitly. Aging can improve order within a class only. Test recovery after a foreground burst and after a write hold releases.
- For multi-slot experiments allocate explicit per-slot scopes and full contexts. Prove per-slot queueing, abort, KV eviction and stream-to-job correlation first. If a backend cannot attest slot affinity or invalidate an abandoned slot, use isolated processes or disable reuse. Never use multi-slot under the baseline one-slot receipt.

## Process and failure boundaries

[Launcher](../../app/services/model_runtime.py#L945-L1000) checks health, exact listener ownership, alias, build and slot count. Match b12548 build data against [upstream formatting](https://github.com/ggml-org/llama.cpp/blob/b12548/common/build-info.cpp.in). Validate the actual executable, weights and dynamic libraries before spawning. Clear inherited proxy, model arguments and unrelated secrets. Use only numeric loopback and owned endpoints. No downloads, web UI, redirects, general routes, client-controlled slots or log bodies. Keep the private Qwen API key separate from front and knowledge keys.

On Windows use an owned [Job Object](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) with kill-on-close, assign before execution, restrict inheritable handles and verify listener PID and creation identity. A job controls lifetime. Network isolation needs a separate mechanism. Retain the independent review container and host policy. On Linux research requires a private process tree, OS-enforced egress restrictions and explicit loopback ownership verification, e.g. socket inode in the correct namespace matched to the live child's file descriptors and process lifetime. Test parent death and orphan cleanup with a dedicated supervisor. [The default production owner check](../../app/services/model_runtime.py#L347-L355) lacks a Linux implementation. Do not bypass it or claim a production lease there.

| Failure point | Disposition |
|---|---|
| Missing or wrong artifact, listener ownership, alias, slots, unknown authority or protocol | Reject before input. Record exact failed check. Never retry through an unchecked worker. |
| GPU spawn or health fails before input | One fully revalidated eligible CPU attempt within remaining deadline after confirmed cleanup. Record original failure. |
| Preempted review | Stop the turn. Requeue only through the host's original policy after grace. On a valid same-task continuation keep only a complete original pair. Always begin a new blind stage. |
| First answer timeout, malformed reply, incomplete pair, interrupted stream, driver reset or uncertain delivery | Fail closed for this attempt. No silent replay, profile change or partial credit. Distinguish deadline, withdrawal, preemption and crash. |
| Tool callback after cancellation, stale revision, session rebind, A-B-A | Ignore output, invalidate associated evidence and prevent write. Late progress never grants a new capability. |
| Host gone or queue closed | Close admission, cancel pending and active work, invalidate credentials, reap all owned processes and verify ports closed and memory reservations retired. |

Never multiply retry allowances across layers. [Queue policy](../../app/services/decisions/queue.py#L42-L65) and host deadlines own deferral and retry. An independently issued new attempt after an interruption is distinct from retrying a delivered request. Per-job telemetry must show both attempts, including user-visible elapsed time.
