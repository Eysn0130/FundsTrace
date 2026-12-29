# M6 · Rust implementation and cloud CPU verification active

Static-only stop superseded. Verify the serial baseline first, then implement,
measure and harden the isolated candidate. No Windows runs or GPU jobs.
Laptop placement remains simulation only. Preserve earlier evidence and partials.
M5 verified at 73da4b0c66961bec47cd808edaa41abdb7b4f947.

### M10 Stream verified chat continuations and exercise laptop simulations
Parent 448f682f21b6f254420fa87e084992c1e8f60f7d. Verify this candidate with git rev-parse HEAD and remote.
M9 binary plus stream support adee8f62fde08917af807ec948a3bab299d1573318e29e6383d9698d636aea69.
Native A-B-A and rebind 5/5 correct per arm. One eligible continuation
hit 630/659 tokens, host first content 28.15 to 2.55 s. All other hits
zero. Total host service 146.97 vs 120.17 s, TTFT median slightly worse.
See evidence/dialogue.json. Repeat before generalizing. 13 Rust and 14
Python tests, Clippy clean. Offline laptop-policy exercised on synthetic
4 GiB sample only. No Windows, CUDA or Vulkan validation.
Both dev/flow_direct and flow_serial refused missing source after blind
abstention. No writes. Separate diagnostic with witness-only receipt
running dev/witness_direct then witness_serial (session 63873).
Next capture both failures and new results, compare repeated cache and
CPU profiles, run long DSH tools and frozen fresh blinded tests.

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
