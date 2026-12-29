# M6 · Rust implementation and cloud CPU verification active

Static-only stop superseded. Verify the serial baseline first, then implement,
measure and harden the isolated candidate. No Windows runs or GPU jobs.
Laptop placement remains simulation only. Preserve earlier evidence and partials.
M5 verified at 73da4b0c66961bec47cd808edaa41abdb7b4f947.

### M21 Reconcile seven-session traffic, priority waits and resident memory cost
Parent 463cb63fefb6b1d90874d2385771c3e17030cc4c. Verify this candidate with git rev-parse HEAD and remote.
M20 binary 4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3.
22 Rust, 36 Python, Clippy. Both mixed20 arms 12/12 terminal, 11/12 correct.
Job 11 wrong in both, identical judge bytes. Same rotation, no timeout.
Resident 5 vs 8 starts, 121.47 vs 154.97 s, higher RSS and 1229 cgroup
memory.max events. No OOM. See RESULTS.md. Fixed nondeterministic reload
key ordering and byte-rechecked. Recheck in reverse order before conclusions.
Active external session 40934 in /workspace/ft5/dev runs cli20_a1 b1 c1
c2 b2 a2 sequentially with cli_play buffered / uncached / scoped depth 8.
Do not change mounted files, isolate.py or release binary. Monitor counters,
then use cli_report.py. Next implement fresh paired run controls, stage
verified public WeKnora v0.9.1 and Go 1.26.12 in /workspace/ft5/kb for
isolated retrieval (public metadata only so far). Serialize builds, Q
profiles and mixed repeat. Then pilot, commit and collect blinded pairs.
Keep failures, holds and Linux CPU limits.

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
