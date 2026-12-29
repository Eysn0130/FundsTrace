# M6 · Rust implementation and cloud CPU verification active

Static-only stop superseded. Verify the serial baseline first, then implement,
measure and harden the isolated candidate. No Windows runs or GPU jobs.
Laptop placement remains simulation only. Preserve earlier evidence and partials.
M5 verified at 73da4b0c66961bec47cd808edaa41abdb7b4f947.

### M8 Verify paired and serial judge parity and guard chat reuse
Parent c56c3f95c258a1ee82e31dfb029496165f50a944. Verify this candidate with git rev-parse HEAD and remote.
M7 binary in evidence/judges-dev.json. All 4 runs match 48/48 native
responses. Direct controls 281.66/265.98 s, Rust serial 249.90 s, Rust
paired 284.72 s with 24/24 intervals overlapping. Both right on 14/24.
No speed conclusion from this non-interleaved trace. No formal adoption.
First tree sampler saw only parent RSS (absent /proc task children).
Discarded that metric. Now Rust samples known child PIDs after readiness.
Ten Rust and nine Python tests passed. Preflight checks budget and exact
rendered usage. Prefix permission requires host ack and verbatim continuation.
Separate b13368 CPU archive verified against upstream v1.2.0 marker, unrun.
Active dev/rust_product session 42736, binary e77ce3681029f728affdd0c093168712995973de853f4b16135ea4e87091fc2f.
Next inspect real CLI and KB receipts, run faults.py, then CPU ablations,
scoped dialogues, source readback and independent fresh holdout.

## Permanent priority · ordinary Windows laptops

Build Rust placement and a portable probe. Compare the fixed 24-layer
7500 total / 6400 free MiB baseline with CPU, Vulkan, CUDA 12/13 and low,
partial and full offload. Cover Laptop RTX 3050 4/6, 3050 Ti 4, 3060 6,
3070 and Ti 8, 3080 8/16 and Ti 16 GiB, GTX 10/16, RTX 20, CPU, hybrid
and secondary devices. Separate desktop and mobile. Verify device identity,
driver and live dedicated memory only, host RAM (16/24/32 GiB and constrained),
per-slot KV for 32K chat and 16K review, busy desktop, AC/battery,
TGP, heat, cancellation, pressure and OOM. Allow safe CPU fallback before
input only. Fail closed on interruption and require exact revalidation
before changes. Cite NVIDIA laptop and CUDA matrices. Separate policy
simulations from hardware evidence.

## Recovery

MAIN 5 owns only research/cloud_ai_runtime on codex/cloud-ai-runtime.
Frozen source and rollback point bdb6ea4567e3e54f00f3291c40e76a43e4cfded3.
Read RESUME.md, PROGRESS.md and git status first. Compare git rev-parse HEAD
with git ls-remote origin refs/heads/codex/cloud-ai-runtime. Preserve this
checkout and the existing client model lock. Stay on the isolated VM with
synthetic material only. No delegation or remote inference.
