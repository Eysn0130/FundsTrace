# M6 · Rust implementation and cloud CPU verification active

Static-only stop superseded. Verify the serial baseline first, then implement,
measure and harden the isolated candidate. No Windows runs or GPU jobs.
Laptop placement remains simulation only. Preserve earlier evidence and partials.
M5 verified at 73da4b0c66961bec47cd808edaa41abdb7b4f947.

### M14 Preserve warm reservations and validate before preemption
Parent 70860bcfda2d1a523e885b732131c3ca2141dfb3. Verify this candidate with git rev-parse HEAD and remote.
Queue rotates ready sessions by arrival and rejects malformed foreground
input before preemption. Revalidate memory envelopes while active, hold
the joint cold reservation until PID is known. Added paired first limit,
source byte-range checks and scoped session audit. See evidence/limits.json.
Real HTTP 500 for 19236 and 19291 tokens against 8192. Overlong Q review,
chat and embedding refused. Revoke after one provisional fragment withheld
answer. 27/27 expected faults including actual crash and retry, no remaining
live descendants. Timing excluded due to compiler. 19 Rust and 24 Python
tests, Clippy. Binary 61d64478a31345f0424dc2d582aa148d07238022564117e9087933368ae47c96.
First ik build failed at read-only common/build-info.cpp. Verified private
copy for generation, retry /workspace/ft5/ik-build2.log session 1207 then
ik isolated probes. mistral.rs rejected embedding GGUF and CPU startup
seed. Next retry Qwen without startup seed as diagnostic only, then real
sessions serial/resident, repeated chat, Qwen ablations, blinded holdout.
Record and verify original failures. No formal settlement.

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
