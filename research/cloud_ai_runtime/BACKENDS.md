# Runtime purchase and engineering decision

**Reuse the upstream inference binaries, build only the supervisory layer in Rust, and retain the original path for rollback.** Avoid purchasing a new engine or maintaining a private kernel fork on present evidence. The highest-value unknown is time lost to cold reloads, conflicting foreground demand and repeated evidence processing per verified outcome. Measure these before investing in a new kernel. This conclusion concerns compatibility risk and validation cost. There is no throughput ranking.

Static source review dated 2026-12-29 UTC. Every linked GitHub blob below identifies a snapshot. “Unverified” means the cited sources did not establish the exact production chain. It does not claim the project can never support it. Results are not transferable across engines, weights, CLI revisions or even distinct parameter profiles of one binary.

## Identical workload requirement

| Artifact from [manifest](../../desktop/model-manifest.json) | Evidence and entry ticket |
|---|---|
| [LiquidAI d1-2B Q4_K_M](https://huggingface.co/LiquidAI/d1-2B-GGUF/blob/4a181094d1b6addfaa3a0956f78e7ab2aa406a0c/README.md) | LFM3 D1 label groups, exact template, option order, calibrated probability mapping, top-probability choice confidence. [LFM license §5](https://huggingface.co/LiquidAI/d1-2B-GGUF/blob/4a181094d1b6addfaa3a0956f78e7ab2aa406a0c/LICENSE) has a commercial-use condition and defines a USD 10 million annual revenue threshold. Confirm eligibility separately before further use or distribution. |
| [ggml-org D3 nano Q8_0](https://huggingface.co/ggml-org/vllm-d3-nano-GGUF/blob/f2256dfaff5b8337e8bf67ca064aeef18ee14a79/README.md) | Apache-2.0 declaration. Exact classification head, label extraction, temperature, ordered probability vector and entropy confidence. Both judges must report zero output tokens. |
| [Unsloth Qwen3.5 9B Q4_K_M](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/blob/3885219b6810b007914f3a7950a8d1b469d598a5/README.md) | Apache-2.0 declaration. Dense hybrid recurrent/attention 9B text model. Verify GGUF tensor layout against the [9B config](https://huggingface.co/Qwen/Qwen3.5-9B/blob/c202236235762e1c871ad0ccb60c8ee5ba337b9a/config.json). Family marketing about MoE is insufficient. Preserve tokenization, chat template, sampling, tools, streaming and terminal wire. |
| [Qwen3 Embedding 0.6B Q8_0](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/blob/370f27d7550e0def9b39c1f16d3fbaa13aa67728/README.md) | Apache-2.0 declaration. Verify pooling, truncation, query instruction, vector dimensions, ordering, normalization and retrieval with citations on the same corpus. |

Check [third-party notices](../../THIRD_PARTY_NOTICES.md#L33-L40). Keep all material outside Git except provenance, safe aggregates and synthetic generators. Before any authorized use verify release asset and extracted files, revision, length, full SHA-256, license and actual loaded modules. A card, magic header, package name or API shape alone cannot establish identity.

## Engine matrix

| Option and primary source | Evidence | Decision and cost of next proof |
|---|---|---|
| [llama.cpp b12548](https://github.com/ggml-org/llama.cpp/blob/f8caa5ea30b5775512906ae3b7ee53b21a7a6e1d/tools/server/server-decision.cpp#L1223-L1251) | Native D1 label groups and D3 labels, [decision endpoint](https://github.com/ggml-org/llama.cpp/blob/b12548/tools/server/server-context.cpp#L6478-L6577), Qwen hybrid and embedding server. Existing desktop bindings. | Reference and first candidate engine. Reproduce exact launch before changing one factor. Linux CPU is a separate reference platform. |
| [llama.cpp v1.2.0](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/tools/server/server-decision.cpp#L1820-L1869) and [later HEAD 4855beff](https://github.com/ggml-org/llama.cpp/blob/4855beff56b2e741b77ff71b808f42189af8df03/tools/server/server-decision.cpp#L2423-L2474) | Latest release returned by GitHub during review and a separate development snapshot. Both show the D3 entropy branch. The [later parser](https://github.com/ggml-org/llama.cpp/blob/4855beff56b2e741b77ff71b808f42189af8df03/tools/server/server-decision.cpp#L678-L696) adds options. | Next same-family comparison. Freeze binary, parser, defaults, GGUF metadata, prompt tokens and public wire. Do not enable new options. Both require distinct build identities and fresh qualification. No newer build is currently qualified here. |
| mistral.rs [registry 3de766de](https://github.com/EricLBuehler/mistral.rs/blob/3de766de0d2742f8362eef532d76f2be354bf9aa/mistralrs-core/src/gguf/arch_registry.rs#L158) and [models 3de766de](https://github.com/EricLBuehler/mistral.rs/blob/3de766de0d2742f8362eef532d76f2be354bf9aa/docs/src/content/docs/reference/supported-models.md#L44-L107) | Rust implementation has qwen35 GGUF routing, dense Qwen3.5 and Qwen3 Embedding coverage. | Plausible isolated Qwen and embedding challengers. Require exact quantized load without supplemental model substitution, template and DSH equivalence. No evidence here of both native typed judges. Linking directly expands process failure scope. |
| ik_llama.cpp [backend limits a542e96c](https://github.com/ikawrakow/ik_llama.cpp/blob/a542e96c6b4cad8965abea59b962f86bd39a7645/README.md#L10-L22), [dense graph a542e96c](https://github.com/ikawrakow/ik_llama.cpp/blob/a542e96c6b4cad8965abea59b962f86bd39a7645/src/graphs/build_qwen35.cpp), [decision types a542e96c](https://github.com/ikawrakow/ik_llama.cpp/blob/a542e96c6b4cad8965abea59b962f86bd39a7645/examples/server/server-decision.cpp#L24-L31) | Dense Qwen path and a systemone implementation, but the decision table lists OpenJEV, LEV and Nimble. Project emphasizes CPU and CUDA and cautions on Vulkan and older GPUs. | CPU/CUDA Qwen challenger only. Reject as drop-in judge replacement. Verify exact quantization, template and tool framing first. |
| vLLM [decision models 457c06d8](https://github.com/vllm-project/vllm/blob/457c06d8f53ff53c5c1510083d843e119b2da4a1/docs/models/structured_decisions_models.md#L24-L45), [GGUF 457c06d8](https://github.com/vllm-project/vllm/blob/457c06d8f53ff53c5c1510083d843e119b2da4a1/docs/features/quantization/gguf.md) | D3 nano and Liquid D1-3B appear in docs. D1-3B cannot substitute for 2B. D3 confidence differs. Experimental GGUF support moved to a [plugin](https://github.com/vllm-project/vllm-gguf-plugin/blob/497542d12327a67f806345438238ea702cadd824/README.md#L77-L102) with Qwen3.5 Q4_K_M backbone coverage. | Consider separate high-concurrency Linux research if later authorized. Plugin, tokenizer, model loaders and GPU stack increase validation cost. Do not reuse gates or treat base-model weights as the shipping GGUF. |
| SGLang [dense model 7bb375ca](https://github.com/sgl-project/sglang/blob/7bb375ca6141e818b6a9cc8a40554f8fc868917b/python/sglang/srt/models/qwen3_5.py#L1834), [GGUF loader 7bb375ca](https://github.com/sgl-project/sglang/blob/7bb375ca6141e818b6a9cc8a40554f8fc868917b/python/sglang/srt/model_loader/loader.py#L3509), [hardware 7bb375ca](https://github.com/sgl-project/sglang/blob/7bb375ca6141e818b6a9cc8a40554f8fc868917b/README.md#L51-L61) | Actual dense code and GGUF loader, RTX 30 listed. Coexistence does not prove hybrid tensor mapping for this file or native decision semantics. | Optional second server candidate for Qwen concurrency. Establish exact loader, prompt and isolation first. Python and accelerator packaging outside the shipping Windows runtime. |
| ONNX Runtime [source c758ae90](https://github.com/microsoft/onnxruntime/blob/c758ae90fa8c1312d9c5b4dddd5903acf64cea61/README.md) | Execution providers for graph inference. The [GenAI model builder](https://onnxruntime.ai/docs/genai/howto/build-model.html) and [model configuration](https://onnxruntime.ai/docs/genai/reference/config.html) describe a separate artifact path. No reviewed exact four-GGUF server path in this evidence. | A graph export, repartitioning or requantization creates a different artifact. Exclude from fixed-weight comparison. Reopen only for a separately approved conversion project. |
| MLX [platforms 526d64c3](https://github.com/ml-explore/mlx/blob/526d64c39bff03fe813cac514d49f194f4ae6293/README.md#L9-L83) | Apple silicon framework with a Linux CUDA install path as well. | No demonstrated Windows desktop stack or compatible decision service. Separate framework, formats and runtime validation. No Apple host in scope. |
| TensorRT-LLM [model table 3baa1242](https://github.com/NVIDIA/TensorRT-LLM/blob/3baa12426801684382079ebc42e0874fa42c6017/docs/source/models/supported-models.md#L61-L67) | Qwen3.5 dense and Qwen3 embedding classes documented. The [deployment example](https://github.com/NVIDIA/TensorRT-LLM/blob/3baa12426801684382079ebc42e0874fa42c6017/docs/source/deployment-guide/deployment-guide-for-qwen3.8-qwen3.5-on-trtllm.md#L6-L24) concerns Blackwell MoE. | No equivalent Windows 4–8 GB GGUF and D1/D3 path established. New engines and precisions need separate evidence. Exclude for this desktop decision. |
| KTransformers [kernel scope ae67a6b0](https://github.com/kvcache-ai/ktransformers/blob/ae67a6b0d5b55a13d557dcd6ee5a8af20e8b7876/kt-kernel/README.md#L1-L45) | Heterogeneous execution, including CPU AVX and AMX MoE experts. | The dense 9B has no routed expert pool to place. Separate integration cost without a demonstrated typed or dense hybrid path for these artifacts. |
| Niko1221/Strata [entry point 233fe3b3](https://github.com/Niko1221/Strata/blob/233fe3b3d56092434d36943ce7128b102cda3534/engine/src/qwen35/q36_main.cpp#L1-L5) and [source 233fe3b3](https://github.com/Niko1221/Strata/blob/233fe3b3d56092434d36943ce7128b102cda3534/README.md) | The qwen35-named entry dispatches Qwen3.6 qwen35moe. Hot expert residency targets a different workload. | Do not infer dense 9B support from the directory name. No demonstrated paired judges or equivalent dense path. |
| jesdga95/basalt [platform requirements bbffe212](https://github.com/jesdga95/basalt/blob/bbffe21223a5c67d017e849ac6c214cf0a396765/README.md#L3-L31) | Blackwell SM 120 x64 and integrated Spark targets, different model list. | Hardware mismatch for Ampere and older. Windows support alone does not resolve this. |
| simplexai-labs/PolyStrata [routed graph 855c145c](https://github.com/simplexai-labs/PolyStrata/blob/855c145c333b389cc63322d422d9d4e679ab3fa7/engine/src/poly/qwen35.cpp#L1-L4) | The active graph describes routed Qwen3.5/3.6 experts. A vendored [dense source](https://github.com/simplexai-labs/PolyStrata/blob/855c145c333b389cc63322d422d9d4e679ab3fa7/engine/third_party/strata-llama/src/models/qwen35.cpp) also exists. | Require a reachable dense 9B service and verified execution trace. Vendored code or an 8 GB MoE demo cannot establish a gain. |
| mw00/project-maya [platform and licensing db0d0a23](https://github.com/mw00/project-maya/blob/db0d0a23bd89298e04249e95fef00c9a44aa09bc/README.md#L34-L50) | Local Windows/Linux execution, mixed RAM, NVMe and GPU use, selected large-model families and engine-specific terms. | No verified exact four-artifact path. SSD spill changes I/O and tail-risk assumptions. Revisit only with exact model support and license review. |

## What to vary, in order

Use [b12548 argument definitions](https://github.com/ggml-org/llama.cpp/blob/b12548/common/arg.cpp) for each flag. Check the resulting server properties. Defaults, supported types and effective kernels vary by build. Each row is a proposed experiment with a cost to measure. None has run.

| Factor | Controlled comparison | Cost and rejection condition |
|---|---|---|
| Scheduling alone | Same binaries, flags and input bytes. Original service versus serial Rust supervisor. Then toggle warm retention within the same class. | Measure queue, launches, missed grace, RSS, authority failures. This isolates orchestration overhead. |
| CPU budget and NUMA | Reference versus bounded paired 2+2 on a four-CPU quota. Sweep 1, 2, 4 prefill workers within quota and physical cores separately. Keep answer workers fixed. Test affinity and NUMA only on verified topology. | Shared bandwidth, SMT, UI headroom, page locality, thermal and tail costs. Reject oversubscription and gate drift. |
| Loading | Compare auto, explicit mmap and none through [load mode](https://github.com/ggml-org/llama.cpp/blob/b12548/common/arg.cpp#L2665-L2680), then supported direct I/O. | Track major faults, private commit, disk bytes, first request and post-idle stalls. Exclude locking on memory-constrained hosts. Never flush machine-wide caches. |
| Placement | Follow [Windows plan](WINDOWS.md). First hold backend and change only layer count. Then hold effective split and change backend. | Extra DLLs, staging, PCIe transfers, local and nonlocal peak, power, crashes. Reject opaque placement. |
| Flash Attention | Compare effective auto, on and off with KV types held constant on Qwen. | Verify selected kernels, prefill, decode, workspace, probability and output parity. A silently ignored toggle is no ablation. |
| KV precision and location | Compare explicit FP16 with supported Q8 K and then V, then lower precision only as a distinct candidate. Vary host KV offload separately. | Check type support, block padding, interaction with Flash Attention, dequantization, long-tail numerical drift and citation recall. Recurrent state remains a separate budget. |
| Scoped prefixes | Disable versus exact same active scope continuation. Compare first, repeated, diverged, revoked and alternating sessions. | Record actual cached tokens and total prompt tokens. [Hybrid state may require reprocessing](https://github.com/ggml-org/llama.cpp/blob/b12548/tools/server/server-context.cpp#L4221-L4240). No global prompt cache or cross-tenant hit. |
| Slots and continuous batching | Fixed full window per active sequence. Compare two isolated workers, two slots without batching, then batching with identical slot count. | Measure effective context, worst-case memory, head-of-line delay, cancellation and fairness. Never expose slot controls. Multi-slot cannot satisfy the existing one-slot attestation. |
| Prefill scheduling | For generative work test smaller physical microbatches and bounded chunks separately. Preserve full prompt, reserved answer and tool allowance. | Track prefill and inter-token gaps under concurrent long input. [Judge batch constraints](https://github.com/ggml-org/llama.cpp/blob/b12548/tools/server/server-context.cpp#L4017-L4068) prohibit applying this generically to first answers. |
| Paged allocation | Compare only within a compatible server once exact weights and hybrid state management are proved. [PagedAttention](https://arxiv.org/abs/2309.06180), [hybrid checkpoints 457c06d8](https://github.com/vllm-project/vllm/blob/457c06d8f53ff53c5c1510083d843e119b2da4a1/docs/features/automatic_prefix_caching.md), [chunked prefill 457c06d8](https://github.com/vllm-project/vllm/blob/457c06d8f53ff53c5c1510083d843e119b2da4a1/docs/configuration/optimization.md#L95). | Measure block waste, saved state, fragmentation, scheduler overhead, isolation and preemption. Paging, reuse and chunking are distinct. No inference from another model's published throughput. |
| Speculative decoding | Qwen generation only, first investigate supported draft-free n-gram speculation with identical verification. No unapproved draft weights. | Measure proposed and accepted tokens, verification cost, rollback snapshots, memory and tool-boundary equivalence. No benefit claim for zero-output judges or vectors. |
| Embedding batches | Same edition and authority, batch sizes 1, 2, 4, 8 within actual token limits, then vary dwell time. | Check index order, output count, vector and rank parity, interactive delays and partial publication after revocation. |

Stop a comparison when the artifact, full context, protocol, authorization or accounting cannot be matched. Record the exclusion, first failure and all demanded jobs. Investigate interactions only after individual factors survive. The candidate remains off by default.

## M15 isolated Linux CPU checks

See [the first challenger receipts](evidence/initial-challengers.json).
No alternative is approved for adoption, score transfer or deployment.

* [mistral.rs v0.9.5](https://github.com/EricLBuehler/mistral.rs/releases/tag/v0.9.5)
  explicitly refused embedding GGUF. CPU Qwen refused deterministic startup
  seeding. A diagnostic without that startup option, still keeping the request
  seed, selected F32, reported an 18 GB CPU map, then failed an 18,874,368-byte
  allocation under the 13 GiB address-space cap. No VM OOM kill. Do not call
  an address-space failure a measured RAM requirement.
* [ik_llama.cpp a542e96c](https://github.com/ikawrakow/ik_llama.cpp/tree/a542e96c6b4cad8965abea59b962f86bd39a7645)
  compiled on CPU. Upstream CMake first tried to emit build-info.cpp into
  read-only common. The retry verified a private code generation directory.
  With the exact embedding GGUF all six requests succeeded and all three
  rankings matched but vector hashes differed. On the exact Qwen GGUF real
  DSH returned the same wrong blind abstention and correct cited tool answer
  as b12548. Process start to completion took 104.09 s. All reported cache
  hits were zero, yet logs showed default RAM checkpoint retention. This
  run is diagnostic only. The last request includes a fresh tool call ID.

[Follow-ups](evidence/retest.json) kept the same GGUFs and limit. The BF16
and F16 mistral.rs probes selected their requested types and failed the same
allocation. ik with `--cache-ram 0` completed the two Qwen stages in 51.45 s.
This cross-run difference is confounded by separate process launches,
page-cache state and variable service time. Use a controlled repeated trial.

## M22 direct Qwen diagnostics · Linux CPU

Reopen the pinned direct reference in [the original DSH receipt](evidence/dsh-dev.json)
using the [separate reader](ft25/qwen_profiles.py). These probes
measure the server with the official Harness, outside Rust dispatch.
The first collection began at `b2d91a6878981101100bf375c2b851bf15489be3`.
The reader follows that start. The additional single-thread prefill,
two-slot guard with batching disabled and closing stock observation
are specified here before their collection. Keep all earlier runs.
Use the [original setup](RUN.md), root and private inputs. Never reuse
a destination. Use both positions in sequence.

```sh
set -eC
d="$R/dev"
python3 -B "$P/ft25/test_qwen_profiles.py"
python3 -B "$P/isolate.py" "$R" "$d/qwen_profiles" ablate qwen \
  stock threads2 threads3 mmap read flash noflash q8 q4 ub128 ub1024 ngram slots
python3 -B "$P/isolate.py" "$R" "$d/qwen_single" ablate qwen threads1 no_cb stock
python3 -B "$P/ft25/qwen_profiles.py" "$d" qwen_profiles qwen_single > "$R/qwen.public"
```

Hold the model, build, original DSH CLI, blind packet, authorized
source and exact budgets constant. The reference blind answer was
wrong. The question is whether each correct outcome survives, including
the required source read and exact code with citation. Retain answers
by digest, possible differences in raw requests and renderings, the
comparison digest with only the validated tool ID replaced, and the
full denominator. Tool call IDs and final native requests may differ.
The CLI-start to first upstream text and tool fragment are separate.
Both include observed work preceding that fragment. They do not
measure first paint or verified terminal time. The remaining interval
after the last native HTTP response includes CLI completion and host
checks. Full-arm costs include setup and cleanup.

The Qwen [launcher](worker.py) applies thread changes to prefill only.
Decode stays at four threads. Compare q8 and q4 KV with the explicit
Flash Attention position. The two-slot configurations require 24 GiB
of cgroup memory for two full 32K slots under this experiment's
admission rule. A refusal earns no speed credit. Recompute the launch
argument digest independently. Build identity, configured flags,
slot count and context do not establish effective kernel selection.
Keep missing draft counters unknown. No decision on production
placement, calibration or tools can be made from these single trials.

## CPU results · direct Harness trials

[All 16 positions](evidence/ft25_qwen_profiles.json), including both
refusals. The second series ran at
`8414f5eef874f2bdb0bf590d952efeb091becc12`. Both use the same ten
pinned code and binary hashes. The binary is mounted but the direct
profile probe invokes no Rust inference. The projection reproduces
byte for byte, SHA-256
`07f10419049405b771d5092ba06e4dd83177dd62e99f2cc434e55a93bb6e3a32`.

Units are seconds except server high-water RSS in GiB. Tool and text
are first upstream fragments from the start of the foreground CLI.
Foreground ends at the observed Harness return. Prefill and decode
sum three native calls. Wall is the entire profile including model
verification, load, blind and foreground work and process teardown.
The final stock observation follows the second memory guard.

| Requested | Verify | Load | Blind | Tool | Text | Foreground | Prefill | Decode | Wall | CPU | RSS |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| stock | 5.73 | 17.09 | 19.13 | 19.04 | 41.02 | 43.41 | 47.54 | 13.11 | 85.63 | 253.87 | 9.16 |
| threads2 | 5.40 | 12.28 | 21.19 | 24.04 | 51.91 | 54.14 | 60.68 | 12.75 | 93.28 | 184.34 | 9.16 |
| threads3 | 5.47 | 12.99 | 20.32 | 23.63 | 50.95 | 53.16 | 58.44 | 12.98 | 92.21 | 237.11 | 9.16 |
| mmap | 5.50 | 10.50 | 16.04 | 19.17 | 42.09 | 44.27 | 45.05 | 12.80 | 76.58 | 238.66 | 9.16 |
| read | 5.45 | 14.42 | 19.50 | 22.97 | 49.31 | 51.55 | 54.93 | 13.89 | 91.19 | 281.22 | 6.61 |
| flash | 5.74 | 10.97 | 16.35 | 20.42 | 47.12 | 49.38 | 50.21 | 13.46 | 82.71 | 260.70 | 9.16 |
| noflash | 5.85 | 11.83 | 15.78 | 20.67 | 46.32 | 48.54 | 49.46 | 12.92 | 82.27 | 259.32 | 9.17 |
| q8 | 5.70 | 9.23 | 15.61 | 18.46 | 39.34 | 41.47 | 42.58 | 12.56 | 72.27 | 227.58 | 8.69 |
| q4 | 5.92 | 8.26 | 16.58 | 22.71 | 49.42 | 51.82 | 52.80 | 13.59 | 82.84 | 270.64 | 8.44 |
| ub128 | 5.60 | 11.71 | 17.58 | 22.68 | 49.42 | 51.68 | 52.78 | 14.50 | 86.83 | 277.39 | 9.16 |
| ub1024 | 5.55 | 9.86 | 17.80 | 26.51 | 47.64 | 49.72 | 49.46 | 15.57 | 83.20 | 261.94 | 9.17 |
| ngram | 5.45 | 9.37 | 15.61 | 18.81 | 39.71 | 41.84 | 42.81 | 12.61 | 72.55 | 228.03 | 9.16 |
| threads1 | 5.28 | 19.27 | 41.70 | 41.97 | 91.25 | 93.53 | 120.59 | 12.84 | 160.03 | 190.71 | 9.16 |
| stock | 5.93 | 13.89 | 19.21 | 18.23 | 39.07 | 41.21 | 45.94 | 12.67 | 80.50 | 244.87 | 9.16 |

The two memory checks took 5.054 s for slots and 5.324 s for no_cb.
Neither launched a server. The first sweep took 1,010.766 s and
3,074.746 CPU seconds. Peak sampled tree RSS was 9,842,248 KiB with
4,122 cgroup max events. The second took 250.285 s and 461.322 CPU
seconds with 9,832,712 KiB peak and no max events. No survivors,
OOMs or timeouts. File cache state was uncontrolled. Lightweight
offline checks and repository work overlapped.

Each successful launch served a blind request and a foreground turn
with one matching authorized tool delivery. All 14 foreground answers
retained the correct code and citation. **Zero of 14 blind answers
were correct.** The ub128 answer changed and required 12 generated
tokens instead of six. No adoption. The 42 POSTs used 15,078 prompt
tokens, no hits and 720 generated tokens. Each comparison to the
initial stock matched the blind and first foreground request bytes.
Each second foreground request differed. All comparisons matched
on rendered prompt digests and the independently ID-mapped requests.
No raw response matched the corresponding first stock response.

* Reducing prefill to one thread cut CPU consumption and more than
  doubled prefill time versus the closing stock. The two-thread run
  also traded wall time for lower CPU use.
* Read loading had the lowest observed server high-water mark. It
  also had slower foreground completion than either stock run.
  File-backed and anonymous pages have different reclaim behavior.
* q8 took 72.27 s versus 82.71 s with explicit Flash Attention,
  with 8.69 versus 9.16 GiB server peak. q4 reduced that peak further
  but lost the wall advantage. The single measurements cannot
  establish precision equivalence or isolate startup variance.
* No draft or accepted draft counter was recorded. Attribute no gain
  to speculation. The 5.13 s stock wall spread, different answer on
  ub128 and one incorrect blind task on every launch rule out using
  this sweep for a default, tail estimate or financial recommendation.

## Repeated foreign control and newer official release

The [M18 receipt](evidence/duels.json) at
`e97809e0baf98eef5c2a65e84658a13e00d571f9` closes the earlier
single launches with an ordered comparison. These are official DSH
calls to the same manifest Qwen model on four CPU threads. New
processes, independent host clocks, one slot, RAM cache disabled.
Each visit offered a blind task and a separate foreground task with
one source tool. The first upstream delta may be a tool fragment.
Tree wall includes setup and cleanup. Each pair of visits contributes
four offers. The two samples per engine give no tail estimate.

| Backend | Arm wall s in visit order | First foreground delta s | Correct / offered | Correct per minute | CPU s | Peak tree KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| b12548 | 76.381, 77.789 | 19.078, 18.255 | 2 / 4 | 0.7784 | 486.293 | 9,820,240 |
| ik a542e96c | 61.187, 66.374 | 14.920, 14.903 | 2 / 4 | 0.9407 | 397.885 | 7,110,812 |

Both implementations retained the same wrong blind answer and the
correct tool-grounded answer twice. No settlement can be inferred.
The full engine change includes server settings. RAM and CPU savings
on two short visits do not qualify this worker as the official backend.
Use fresh destinations after the [pinned setup](RUN.md#metered-cpu-runs).

```sh
set -eC
for entry in a1:b12548 b1:ik b2:ik a2:b12548
do
  python3 -B "$P/isolate.py" "$R" "$R/dev/duel_${entry%:*}" duel "${entry#*:}"
done
python3 -B "$P/duel_report.py" "$R/dev" > "$R/duel.public"
```

The [separate same-family control](evidence/versions.json) at
`448f682f21b6f254420fa87e084992c1e8f60f7d` also has real CPU data.
The [version driver](RUN.md#setup) tried stock before v1.2.0
(b13368), once per role. Both matched all eight original first-worker
replies and both retained only two correct D1 and two correct D3 answers
out of four each. Both matched the embedding ranks and vector digests
at batch sizes one and six. Blind and foreground answers matched the
same earlier controls. Qwen wall was 72.520 and 72.746 s respectively,
D1 12.080 and 11.832 s, D3 38.710 and 37.794 s, embedding 6.380 and
6.763 s. These are direct single-visit observations. Preserve both
build identities. No confidence transfer, desktop substitution or
speed ranking follows.

[The V10 comparison](ft25/QWEN_CPU.md) tests a different workload.
It includes both first workers, blind review, a second DSH inquiry
and original-source readback. Keep its denominator separate.
