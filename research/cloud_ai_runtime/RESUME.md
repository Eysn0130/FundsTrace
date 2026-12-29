# M6 · Rust implementation and cloud CPU verification active

Static-only stop superseded. Verify the serial baseline first, then implement,
measure and harden the isolated candidate. No Windows runs or GPU jobs.
Laptop placement remains simulation only. Preserve earlier evidence and partials.
M5 verified at 73da4b0c66961bec47cd808edaa41abdb7b4f947.

### M11 Isolate fresh trials and compare thread and memory profiles
Parent 9f074a437add68d9d508d5419d5dc6e8bceb6a8f. Verify this candidate with git rev-parse HEAD and remote.
All 10 judge profiles in evidence/judge_profiles.json. Stock, threads,
mmap, read, two slots, no continuous batching and forced flash matched
native bytes. Disabling flash shifted confidence up to 0.047, all eight
replies differed. No promotion. Slot performance mixed. New paired13
and joint Q+embedding resident modes require real trials.
13 Rust, 21 Python tests and Clippy passed. 40 synthetic development
seeds checked. Capsule probe passed with loopback only. Real Cordis
registry disposal passed after using plugin fibers instead of ctx.start.
Second evidence diagnostic witness_direct and witness_serial denied
a repeated call. Active dev/budget_direct then budget_serial session
77197 tests tool withdrawal without changing original evidence. Binary
2c7c47e9c2dbd45c3b34790913db8eb98467e8a3fa2757c68dca4509ef4fe0f8.
Next run isolated first pilot and paired13, mixed sessions, repeated
chat, Qwen ablations and ik/mistral CPU probes (verified sources in
/workspace/ft5/upstream). Freeze final holdout only after the code is
stable. Finish validation, evidence, limits, recovery and handoff.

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
