# Windows laptop placement decision

**Recommend a CPU reference and an explicit, single-adapter Vulkan experiment for foreground Qwen first.** Keep first judges and embeddings on CPU initially. Keep review on its qualified profile, with no automatic adoption on any experimental profile. Investigate CUDA separately. Nothing here certifies a machine, grants deployment or predicts throughput. All sizes below are calculations or source observations. No GPU was exercised.

## Which laptops warrant a trial?

[NVIDIA's Laptop GPU table](https://www.nvidia.com/en-us/geforce/laptops/30-series/) lists seven products with nine memory variants. GB in that table is a marketing label. The runtime must use bytes. The table below describes a proposed trial order. Each row includes a separate CPU control. Only attempt a step that passes live admission. Stop on the first incompatible result.

| Laptop GPU | Advertised GB | First experiment after CPU | What to rule out |
|---|---:|---|---|
| RTX 3050 | 4 | Low Vulkan offload | Driver and display headroom may eliminate even the lowest step |
| RTX 3050 | 6 | Low then partial | Distinguish from 4 GB and desktop 3050 |
| RTX 3050 Ti | 4 | Low | Ti suffix provides no extra memory assurance |
| RTX 3060 | 6 | Low then partial | Desktop capacity cannot be assumed |
| RTX 3070 | 8 | Shipping split if eligible, then partial sweep | Desktop occupancy can defeat the 6400 MiB free check |
| RTX 3070 Ti | 8 | Same, separate measurements | Compare AC thermal plateau against cold performance |
| RTX 3080 | 8 | Shipping and partial | Do not use the 16 GB budget |
| RTX 3080 | 16 | Shipping, then full if admitted | Check output tensors, KV and simultaneous workloads |
| RTX 3080 Ti | 16 | Same, separate measurements | Power limits vary by chassis |
| GTX 10 Pascal | Varies | CPU, Vulkan, then compatible CUDA 12 only | Check actual SM, driver, PTX and ops |
| GTX 16 and RTX 20 Turing | Varies | CPU, Vulkan, compatible CUDA 12 and 13 | No assumption of identical kernels or tensor acceleration |
| CPU, UMA only, or unknown | Any | CPU or defer | No use of shared graphics memory as VRAM |
| Hybrid, eGPU or multiple discrete cards | Per adapter | Enumerate all, test one verified discrete adapter at a time | Hot detach, duplicate names, iGPU first, display migration |

Cross each applicable row with 16, 24 and 32 GiB physical hosts, one deliberately constrained available-RAM condition, idle and busy displays, AC and battery. Track mobile, desktop and unknown chassis separately using system enclosure evidence and the actual adapter/subsystem inventory. Keep OEM power policy, TGP limit where exposed, clocks, throttling reasons, temperature and display topology with local measurements. A missing sensor is unknown. Never change power limits, driver settings or clocks. Default to CPU or defer on battery, thermal alarms or unverified power state for the first experiment. Include low-power and sustained-load comparison only under separate hardware authorization. CPU can also be thermally limited.

## Baseline and compatibility

[Product probe](../../app/services/qwen_device.py#L9-L65) verifies the pinned Vulkan library, gives the offline device list at most six seconds, filters descriptions and requires total ≥7500 MiB and free ≥6400 MiB for 24 layers. Its comment reports about 4.8 GiB including context in one tested split. This is insufficient evidence for interpolation. 4096 and 6144 MiB both fail the total gate. The proposed profiles are **new identities**, never a change to that gate. [ModelRuntime](../../app/services/model_runtime.py#L684-L731) binds backend, library, split and prefix policy to review facts. [Cold launch](../../app/services/model_runtime.py#L873-L945) rechecks the adapter and permits CPU recovery for spawn/health failure only.

Use the [b12548 release](https://github.com/ggml-org/llama.cpp/releases/tag/b12548), [Windows workflow](https://github.com/ggml-org/llama.cpp/blob/f8caa5ea30b5775512906ae3b7ee53b21a7a6e1d/.github/workflows/release.yml#L1218-L1297) and [architecture defaults](https://github.com/ggml-org/llama.cpp/blob/f8caa5ea30b5775512906ae3b7ee53b21a7a6e1d/ggml/src/ggml-cuda/CMakeLists.txt#L41-L68). Windows x64 publishes **12.4 and 13.5** CUDA variants with corresponding runtime archives. Ubuntu's 12.8 package is a different build. Neither CUDA flavor is in the [shipping runtime pin](../../desktop/llama-runtime.json). Verify the complete matching DLL set, hashes, notices, loader isolation, ABI and build identifier before a trial. No driver installation, bundled redistribution or arbitrary DLL discovery.

| Candidate | Eligibility evidence required |
|---|---|
| CPU | Explicit device none, zero GPU layers, exact CPU library and launch parameters. Verify local build, role and slots. |
| Vulkan | Pinned library, valid same-node device mapping, discrete local heap and budget evidence, feature and allocation checks, correct observed offload. CUDA version alone cannot establish Vulkan support. |
| CUDA 12.4 | [NVIDIA toolkit table](https://docs.nvidia.com/cuda/cuda-toolkit-release-notes/index.html) gives Windows 551.61 for GA and 551.78 for Update 1 as corresponding drivers. Resolve the exact archive update. Use the conservative corresponding-driver check plus actual runtime load and kernel compatibility. |
| CUDA 13.5 | NVIDIA lists a 580 family minimum for 13.x minor compatibility. This alone cannot admit a build. Require the actual driver API, toolkit requirements, device target and successful feature checks. Exclude Pascal because [13.0 dropped offline compilation and library support before Turing](https://docs.nvidia.com/cuda/archive/13.0.0/cuda-toolkit-release-notes/index.html). |

Check [current capabilities](https://developer.nvidia.com/cuda/gpus) and [legacy list](https://developer.nvidia.com/cuda/gpus/legacy) against the device API. Typical SMs are 8.6 for these GeForce Ampere devices, 7.5 for Turing and 6.1 for GTX 10. The non-native CMake path lists 86-real, 75-virtual and, below CUDA 13, 61-virtual. A virtual target can require driver JIT. Inspect the shipped image and loaded code. [Minor compatibility restrictions](https://docs.nvidia.com/deploy/cuda-compatibility/minor-version-compatibility.html) include PTX and features needing a newer driver. Record driver package version, effective driver API, runtime version and supported code separately. Unsupported or unverified combinations decline GPU admission.

## Probe and worker contract for later implementation

1. A portable signed x64 helper runs locally, without admin, network, model input or user paths. Emit versioned bounded JSON to the parent over an inherited pipe. Keep the baseline six-second upper bound and the shorter remaining deadline. Enumerate via [DXGI factory](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_6/nf-dxgi1_6-idxgifactory6-enumadapterbygpupreference). Preference sorts enumeration only. Read [adapter description](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_2/ns-dxgi1_2-dxgi_adapter_desc2) including vendor, device, subsystem, revision, LUID and DedicatedVideoMemory. Reject remote, software, UMA, ambiguous or mismatched adapters. Require a discrete classification from the backend or architecture query as well. Never sum DedicatedSystemMemory or SharedSystemMemory.
2. Join by valid LUID **and node mask** using [Vulkan ID properties](https://docs.vulkan.org/refpages/latest/refpages/source/VkPhysicalDeviceIDProperties.html) or [cuDeviceGetLuid](https://docs.nvidia.com/cuda/cuda-driver-api/group__CUDA__DEVICE.html). Reconcile PCI IDs and backend ordinal in the exact worker environment, including visibility restrictions. [Vulkan enumeration](https://github.com/ggml-org/llama.cpp/blob/b12548/ggml/src/ggml-vulkan/ggml-vulkan.cpp#L5803-L5868) can filter devices and collapse duplicates. CUDA exposes a [PCI ID](https://github.com/ggml-org/llama.cpp/blob/b12548/ggml/src/ggml-cuda/ggml-cuda.cu#L7038-L7051). Device 0 is not a stable key. The plain server listing cannot prove identity on duplicate devices. If there is no verifiable bridge from backend ordinal to actual worker adapter, withhold the GPU profile. Keep raw identifiers local and ephemeral. Publish only cohort and per-run opaque ID.
3. Read [DXGI local segment budget](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_4/nf-dxgi1_4-idxgiadapter3-queryvideomemoryinfo) for the right node. [Budget and CurrentUsage](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_4/ns-dxgi1_4-dxgi_query_video_memory_info) describe the calling process. A parent helper cannot certify a child’s usage. Require in-worker evidence or independently validated per-process monitoring and conservative reservations. For Vulkan check [heapBudget and heapUsage](https://docs.vulkan.org/refpages/latest/refpages/source/VkPhysicalDeviceMemoryBudgetPropertiesEXT.html) on matching device-local heaps. CUDA [cuMemGetInfo](https://docs.nvidia.com/cuda/cuda-driver-api/group__CUDA__MEM.html) is a snapshot. Obtain an independent live dedicated-free bound where supported. If only shared, missing or stale data is available, refuse GPU. Never add overlapping budgets.
4. Query [physical availability](https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-globalmemorystatusex) and [system commit](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-performance_information) separately. Convert pages with checked multiplication. Apply container/job limits too. Measure the host working set, reclaimable mapped pages, private committed bytes, staging buffers, host KV, graph, UI, database-write reserve and simultaneous child peaks. No assumption that mmap or offload makes host cost zero.
5. Record monotonic sample time, process generation, node, profile digest, observed layer map, available bytes and submitted reservations. Recheck at lease grant, before launch, after load and before input, and on budget-change, resume, hotplug and driver-reset events. Serialize admission per device and host. An outstanding reservation is subtracted only to the extent it is not yet reflected in the sample. Unknown overlap is grounds to wait and resample. The helper is advisory. A later worker check must prove effective device and allocation before sending any evidence.

## Memory arithmetic and sensitivity

Use checked integer bytes. Round requirements up and available capacity down. Derive these quantities from each exact GGUF and launch, then compare with actual allocation telemetry. File bytes are neither a required GPU allocation nor a safe peak estimate.

- The [9B text configuration](https://huggingface.co/Qwen/Qwen3.5-9B/blob/c202236235762e1c871ad0ccb60c8ee5ba337b9a/config.json) has 32 main layers, every fourth full attention, 4 KV heads, dimension 256, 24 linear layers. [b12548 reads recurrent flags and handles MTP separately](https://github.com/ggml-org/llama.cpp/blob/b12548/src/models/qwen35.cpp#L4-L30). Do not assume an MTP tensor exists in the quantization. Read metadata and layer map.
- Under those assumptions, dense-attention FP16 K+V payload per token across eight full layers is 8 × 4 × 256 × (2 + 2) = 32768 bytes. A physical 16384-token slot needs 512 MiB and 32768 needs 1024 MiB for this component alone. Two independent full 32K slots need 2048 MiB before other buffers. Quantized caches require block and scale sizes, alignment and kernel support. Charge only the placed tensors to each device, and the remainder to host.
- [State sizes](https://github.com/ggml-org/llama.cpp/blob/b12548/src/llama-hparams.cpp#L208-L273), [hybrid allocation](https://github.com/ggml-org/llama.cpp/blob/b12548/src/llama-model.cpp#L3360-L3415) and [recurrent rows](https://github.com/ggml-org/llama.cpp/blob/b12548/src/llama-memory-recurrent.cpp#L96-L106) imply an illustrative FP32 state per sequence of 24 × 4 × (128 × 4096 + 3 × (4096 + 2 × 16 × 128)) = 50.25 MiB for one row per layer. Multiply by actual row count including rollback rows. Separately account for serialized checkpoints and their location. The launch's 32 context checkpoints are not a claim of 32 resident GPU copies.
- The **review policy window** is 16384, while the shared Qwen **server** reserves 32768. Charge the latter even for short review input. A smaller physical server changes the profile and can remove reasoning capacity. [Slot capacity](https://github.com/ggml-org/llama.cpp/blob/b12548/tools/server/server-context.cpp#L5018-L5026) depends on the realized sequence context and caps. Increasing parallelism must preserve each full allowance and worst-case simultaneous occupancy.
- [Layer assignment](https://github.com/ggml-org/llama.cpp/blob/b12548/src/llama-model.cpp#L1803-L1831) uses a suffix including the output position and leaves the input on CPU. Inspect actual tensor bytes per buffer type, placement exceptions, padding and duplicates. A 24-layer observation cannot predict 12-layer cost by halving.

For each trial profile define incremental peak bounds from the larger of a validated analytical bound and measured high-water envelope plus uncertainty. No known bound means lab profiling only. Use separate inequalities, all of which must hold.

| Resource | Available before reserve | Incremental cost to count |
|---|---|---|
| Discrete local | Minimum of dedicated capacity, live dedicated free, remaining local process budget and backend headroom | New device tensors, KV, recurrent and rollback state, graph/scratch, runtime, staging, fragmentation and transient overlap |
| Host physical | Minimum of physical available and remaining applicable host/job limit | Newly resident pages, host tensors, private and pinned buffers, active siblings, checkpoints and transient peaks without double counting |
| Host commit | Remaining system commit and applicable private commit limit | Incremental private commit, staging and fallback peak if co-resident |

Subtract unreflected grants and a predeclared desktop/write/pressure reserve on each axis. Reject invalid readings, overflow and usage above budget. Example policy vector only: an 8192 MiB adapter with 6600 MiB live free, 5300 MiB remaining process budget, 5900 MiB backend headroom, 300 MiB pending and 800 MiB reserve offers 4200 MiB. A 4300 MiB incremental bound fails even though the shipped free/total test would pass. These illustrative inputs set no product threshold.

## Offload experiment and failure policy

For each compatible backend compare identical workload and contexts at CPU, low (e.g. 4, 8), partial (12, 16, 20, 24), near-full and full as verified by effective tensor placement. These are exploratory grid coordinates. Use one explicit device, no automatic fit or unintended multi-GPU split. Evaluate KV placement separately. Eliminate infeasible profiles before load. Rank only measured correct survivors by foreground tail, settled throughput and pressure costs. Do not pick the most layers by default. Keep independent receipts for every backend, driver, split, KV format, slot configuration and hardware cohort.

| Event | Required behavior | Later negative test |
|---|---|---|
| Insufficient VRAM before dispatch | Decline GPU, independently admit CPU or defer | Free ≥ total contradiction, stale sample, equal bound and one byte short |
| Low RAM or write hold | Stop admitting, reclaim owned idle workers, await confirmed release | 16 GiB split, 24 GiB equality, 32 GiB under commit pressure |
| GPU cold spawn or health OOM before input | Terminate and reap, quarantine profile, recheck RAM and remaining deadline, at most one eligible CPU cold fallback | Prove zero input bytes before fallback and no duplicate worker |
| Owner, alias, digest or profile mismatch | Reject, tear down, no automatic retry | Simulated port race, replaced DLL, adapter renumbering |
| Pressure, cancellation, OOM or removal after any input | Invalidate output and prefix, terminate if needed, reject late events, release only after cleanup. No replay or tuning of current task | Interrupt prefill, decode and tool return, inject late completion |
| Next independent request | Rebind to a known qualified profile or stay unavailable | Driver reset, power transition and fresh authority generation |

Collect cold, thermally settled and busy-display runs separately with exact hardware, power and driver evidence. Report peak local and nonlocal usage, host peak, budget events, evictions, recovery and any mismatch. A policy simulation can establish refusal logic only. Hardware qualification requires a new authorization and actual Windows observations.

## How to observe an unmodified Windows worker

Separate the inventory helper from a later opt-in research launcher. Inventory must finish without starting a model. A successful inventory grants only eligibility for an isolated trial, never a guarantee of free memory. Use these read-only interfaces where supported.

| Observation | Evidence and limitation |
|---|---|
| UMA and power | [D3D12 architecture query](https://learn.microsoft.com/en-us/windows/win32/api/d3d12/ns-d3d12-d3d12_feature_data_architecture1) returns UMA per node. [GetSystemPowerStatus](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getsystempowerstatus) distinguishes AC and battery status. Neither identifies a laptop SKU by itself. |
| Worker-specific residence | On supported systems, [DXCore adapter state](https://learn.microsoft.com/en-us/windows/win32/api/dxcore_interface/ne-dxcore_interface-dxcoreadapterstate) exposes AdapterMemoryUsageByProcessBytes for committed/resident memory and AdapterEngineRunningTimeByProcessMicroseconds for engine time. Test state support first. Bind the actual child handle, node and adapter. Sample dedicated and shared separately and avoid summing the same residency across engines. This does not supply the child's exact DXGI budget. |
| WDDM pressure | Subscribe to [budget-change notification](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_4/nf-dxgi1_4-idxgiadapter3-registervideomemorybudgetchangenotificationevent). On wake invalidate outstanding samples and requery. The event does not guarantee a successful next allocation. |
| NVIDIA telemetry | [NVML queries](https://docs.nvidia.com/deploy/nvml-api/api/group__nvmlDeviceQueries.html) include memory v2, power limit and thermal readings. Windows manages much of device memory under WDDM. [nvidia-smi](https://docs.nvidia.com/deploy/nvidia-smi/index.html) warns that per-process memory can be unavailable. Never interpret unavailable as zero, equate observed watts with rated TGP, or replace DXGI identity with a name match. |

For the future probe output define a schema version, immutable run ID, monotonic sample interval, OS build, chassis class and evidence, power source, RAM and commit bounds, and an adapter array. Each adapter carries local ordinal, ephemeral LUID/node match status, PCI match status, backend ordinal, driver/runtime and SM, dedicated capacity, available local budget, process usage by class, reserve, freshness, provenance and nullable thermal/power fields. Record each failed API status. Allow only explicit success states to enter the placement calculation. Store locally and redact device identifiers before reporting. No process enumeration outside the owned tree is needed.

Require three kinds of proof for an accelerated row. First, the attested child loaded the exact library and split. Second, the child handle accrued engine time on the intended adapter during the bounded request with corresponding local allocations. Third, the matching native response traversed the Rust lease and host readback. Include an explicit CPU negative control and idle baseline. A busy desktop, a driver DLL being present or a requested layer count cannot establish execution. If the worker cannot expose enough information to distinguish requested and realized offload, record an unverified profile. A diagnostic build that exports more facts is a separate artifact.

### Proposed policy vectors for later tests

| Inputs | Expected result |
|---|---|
| UMA first with 12 GiB shared, verified discrete second with 4 GiB dedicated | Exclude UMA, evaluate the second device's low candidate only if all bounds pass |
| Two same-name adapters and no unique ordinal join | No GPU input |
| Available budget falls below usage between inventory and lease | Zero additional headroom, invalidate grant and resample |
| 16 GiB physical host, apparently idle 16 GiB card, first pair still resident | Preserve group split, drain and verify release before Qwen |
| 24 GiB host, enough physical memory but insufficient commit | Defer despite the nominal split boundary |
| 32 GiB host, second full-context slot exceeds device bound | Keep one slot if independently valid, never divide its window |
| AC becomes battery while a GPU profile is pending | Invalidate pending placement and recheck authority before CPU admission |
| Driver or node changes after first input | Stop, invalidate every partial receipt, no in-place downgrade |
| GTX 10 and CUDA 13, or an unknown driver with a named RTX adapter | Refuse that backend even with ample free memory |

These are expected decisions. Policy tests remain unexecuted.

## Offline policy exercise

[The Rust cross-product](src/matrix.rs) and [summary](evidence/laptops.json)
are entirely simulated. The 13 inventory examples, including CPU-only, cross
3 host capacities, 2 logical contexts, 1 or 2 slots, 3 chassis states and
16 operating conditions for 7,488 vectors. CUDA 12.4 and 13.5 now require
separate compatible-image flags in addition to the verified driver, SM and
identity checks. Missing flags deny that family. Integrated devices are
listed first in the hybrid fixtures. No shared-memory input is accepted.
The measured GGUF header has 32 blocks, attention every fourth block,
4 KV heads and 256 elements for each key and value. The dense F16 KV floor
is 1,024 MiB per 32K slot. The shared physical context stays at 32K even
for a 16K review budget. The illustrative additional slot charge is 1,536
MiB. No simulator estimate is a calibrated allocation bound.

With the illustrative available-display vectors on 16 GiB hosts, the
highest fitting layer counts are 8, 16, 24 and 33 at 4, 6, 8 and 16 GiB
respectively. Those numbers come from invented memory envelopes and serve
only to test the rejection logic. Do not send them to a model server.
The busy-display, missing-identity, battery, hot, TGP, pending allocation
and integrated-only probes admitted no offload. RAM pressure, exhausted
commit and import holds also denied CPU. The CPU-to-device choice remains
unavailable to the live Linux scheduler. No Windows or GPU job ran.

## Offline replay across admission, allocation and cleanup

The earlier single-snapshot simulator answers whether a hypothetical
placement fits its illustrative envelope. The separate
[portable Rust runner](ft25/device/src/main.rs) adds time-ordered
synthetic observations. It consumes no operating-system inventory,
opens no device and cannot launch a worker. Both dispatch permission
and hardware qualification are always false. A completed simulation
means only that the supplied synthetic trace reached clean shutdown.

Use the same Rust 1.91.1 pins in a separate empty target. The
[lockfile](ft25/device/Cargo.lock) adds the local package to the M22
dependency set. Its SHA-256 is
`eb6a29163dc0df7588564ee63b9d76a753338f7c541cb66c90a9a1c0c4a78c66`.
The source checkpoint has passed formatting and offline dependency
resolution only. Defer compilation and simulated replay until the
ordered CPU measurements release the machine.

```sh
export CARGO_BUILD_JOBS=1 CARGO_TARGET_DIR="$R/ft25/device-target-1"
m="$P/ft25/device/Cargo.toml"
cargo fmt --manifest-path "$m" --check
cargo test --release --offline --locked --manifest-path "$m"
cargo clippy --release --offline --locked --manifest-path "$m" --all-targets -- -D warnings
cargo build --release --offline --locked --manifest-path "$m"
runner="$CARGO_TARGET_DIR/release/ft25-device-simulation"
"$runner" --example | "$runner"
"$runner" --matrix
```

The [trace format](ft25/device/src/protocol.rs) limits input to 256 KiB
and 64 events. Version one requires `simulation_only` at both trace
and inventory level. Use `--example` to print a complete synthetic
4 GiB fixture. The same stdin format is intended for an offline
Windows build later. No Windows build or device test is implied.

The [reservation](ft25/device/src/reservation.rs) reuses M17 admission
and binds the selected ordinal, both device identities, node, driver,
architecture, capacity, power and thermal limits. The host, scope, slot
count and physical window must continue to match. A changed edition,
power state, grant, pressure hold, adapter or unsupported image can
invalidate the reservation. A different available adapter cannot take
over the request. A loaded worker must stay inside each ceiling. Charges
are supplied as integer bytes of attributed resident, committed and
dedicated memory. The remaining reservation rounds up to MiB only
after exact subtraction. A one-byte overrun fails. The checks require
the supplied usage to fit the corresponding observed totals. Shared
memory has no input field. A 16K review still reserves 32K per slot.

The [lifecycle](ft25/device/src/lib.rs) allows a single CPU retry for a
pre-input spawn or health failure only after confirmed cleanup, under
the original deadline with a newer observation and fresh CPU admission.
A reported OOM remains distinct and cannot trigger this retry. Owner
loss, cancellation and post-input failure deny release. A reply cannot
complete the simulation before cleanup, which requires the same owner
and return of reserved capacity. A callback from the prior generation
cannot settle its replacement.

The [matrix](ft25/device/src/controls.rs) specifies 624 starting profiles
across the 13 inventory rows, three RAM sizes, two slot counts, two
logical windows and four backends. Every eligible profile receives
negative controls. GPU profiles add power, heat, age, pressure,
driver-change and pre-input fallback scenarios. Nonzero synthetic
device use, an additional discrete device, exact-byte limits, changed
grants, deadline exhaustion and cancellation after reply have separate
[tests](ft25/device/src/tests.rs). Keep the advertised laptop capacities,
compatibility references and hardware validation limits above. No
offload choice from these examples is a deployment recommendation.

### Independent input and recovery checks

The [external reader](ft25/device_replay.py) is limited to a locally
rechecked, normalized build of the offline simulator. It does not query
hardware. The numbers in this section are **predeclared expectations**.
The Rust matrix has 624 offers. Each inventory row should allow ten CPU
examples, since two 16 GiB dual-slot scenarios per row lack host headroom.
Four GiB cards have six assumed fits per applicable accelerator family
and larger cards ten. The simulated GTX 10 row excludes CUDA 13.5.
That gives 436 fits and 188 denials, 5,324 negative transitions and 306
pre-input retries. This arithmetic concerns illustrative envelopes.

The reader independently supplies two sets of ordered JSON traces through
stdin. It fixes budgets before the first input. It neither reads the Rust
generator nor derives its expectations from the simulator's replies.

* 62 admission and allocation traces, ten expected to complete. Check
  every layer split represented in the simulator, both physical slot
  counts, context, exact byte ceilings and one-byte overruns. Vary live
  headroom by one MiB at fixed reservations. Challenge identity, AC,
  driver and image support, scope, cancellation, retuning and cleanup.
  Schedule with expectations SHA-256
  `49d597413a9ea682606532855de7811305f46e96602988ef86af1bddf3487f61`.
* Eight recovery traces, one expected completion. Reap before fresh
  CPU admission after a simulated health failure. Ignore a stale
  callback. Compare every receipt field, including the retained first
  error and remaining time. The variants cover a late reply, withdrawn
  owner, changed grant, exhausted commit, OOM, cancellation and failure
  after dispatch. Schedule SHA-256
  `6cd7bea39f73009cea3e09cb6fe4a882e936b94f7f1f205c3f55a4b29d4f8d63`.

Five Python checks passed on the schedules and reader alone. Real
hardware remains deferred. For offline replay use the corresponding
[build record](DSH_RUNTIME.md#how-to-read-a-published-clean-pair),
its digest from the verified branch and both retained local roots.
Do not rebuild into an existing target.

```sh
python3 -B "$P/ft25/test_device_replay.py"
python3 -B "$P/ft25/device_replay.py" "$R" "$label" "$candidate" "$receipt" "$expected"
```

### Simulator build identity

Use [the normalized build pair](DSH_RUNTIME.md#independently-reproduced-lookup-and-policy-binaries)
for the independent replay above. Both Linux builds and the staged
copy have SHA-256
`04ec4a92d5529fa6ad6d9726fe1bd70f353d609d8680e695053d4e2a47e6891d`.
[Build receipt](evidence/ft25_device_build.json) SHA-256
`4049295bbd7643bcfaa1b30779d7769a9841e2d527abe7fe69ad49540dca2d21`.
The simulation has no dispatch capability.

### Verified offline observations

[Machine-readable replay](evidence/ft25_device_replay.json) SHA-256
`c548665e915e4d61a930ce5bb87316328f677b82ca415347c2795517b54e0f30`.
The first and second Linux CPU simulations agreed byte for byte.
The five external schedule tests passed. The portable example reached
simulated cleanup with both hardware qualification and dispatch false.

| Illustrative backend | Offered | Passed within simulated envelope | Denied |
| --- | ---: | ---: | ---: |
| CPU | 156 | 130 | 26 |
| Vulkan | 156 | 104 | 52 |
| CUDA 12.4 | 156 | 104 | 52 |
| CUDA 13.5 | 156 | 98 | 58 |
| Total | 624 | 436 | 188 |

All 5,324 adverse transitions matched. All 306 permitted pre-input
CPU retries ignored the stale callback from their first worker. Each
of the 62 independent traces and eight separate recovery traces
matched its predeclared outcome. Only ten and one respectively
completed. These counts describe the synthetic scenarios, including
the assumed budgets, incompatible images and missing GPUs. They
cannot estimate laptop success rates, speed or available memory.

[Additional stream checks](ft25/device_frames.py) target the exact
binary above. Three valid traces passed, including 256 KiB exactly
and 64 events exactly. Seventeen denials covered one byte over the
limit, a final byte beyond the limit, a missing closing byte, a second
record, zero or excess events, unsupported versions, invalid simulation
markers, duplicate fields, a foreign dispatch field, a shared-memory
field, fractional byte counts and overflow. All returned explicit
denials without a simulation completion or dispatch capability.
The ordered result digest is
`5745f9e39daee41703dba5e2160d56633170c1e088861ddb8c99eb7b74f0ebc1`.

```sh
set -e
candidate=877183171a14c60c2d9fcbab887d58d3bb682dfa
receipt="$P/evidence/ft25_device_build.json"
expected=4049295bbd7643bcfaa1b30779d7769a9841e2d527abe7fe69ad49540dca2d21
python3 -B "$P/ft25/device_replay.py" "$R" first "$candidate" "$receipt" "$expected" |
  cmp - "$P/evidence/ft25_device_replay.json"
python3 -B "$P/ft25/device_frames.py" "$R"
```

Use these commands with the retained builds. No hardware process was
opened. Keep CPU admission subject to measured headroom. Leave physical
driver, VRAM, RAM, heat, power, device attribution, performance and
desktop validation pending.
