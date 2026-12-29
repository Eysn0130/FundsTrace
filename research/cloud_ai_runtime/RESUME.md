# M6 · Rust implementation and cloud CPU verification active

Static-only stop superseded. Verify the serial baseline first, then implement,
measure and harden the isolated candidate. No Windows runs or GPU jobs.
Laptop placement remains simulation only. Preserve earlier evidence and partials.
M5 verified at 73da4b0c66961bec47cd808edaa41abdb7b4f947.

### M6 Verify artifacts, CPU judge control and simulated laptop admission
Parent 73da4b0c66961bec47cd808edaa41abdb7b4f947. Verify this candidate with git rev-parse HEAD and remote.
All four weights and b12548 verified. CLI inventory passed after restoring
the Cloud proxy during npm setup. First installer timed out without it.
D1 confidence initially failed the assumed LFM2 formula. Actual GGUF is
LFM3 and real responses confirm top probability. D3 matches entropy.
24 packets (12 cases with both orders), serial 4 threads, zero output tokens.
D1 18/24 correct P50/P95 2419/3250 ms, D3 14/24 8756/10112 ms.
Control SHA256 21993f0f7f63c14a33006ab70e557e397dba077364470b16b8c83d2938634e99.
First run overlapped staging. Five Python checks, four Rust simulations
and two real CLI predispatch denials passed. No adoption.
Next inspect /workspace/ft5/dev/product1 and products1.log (serial knowledge
and DSH job started), implement Rust dispatch and controlled comparisons.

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
