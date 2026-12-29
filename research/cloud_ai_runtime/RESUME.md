# M6 · Rust implementation and cloud CPU verification active

Static-only stop superseded. Verify the serial baseline first, then implement,
measure and harden the isolated candidate. No Windows runs or GPU jobs.
Laptop placement remains simulation only. Preserve earlier evidence and partials.
M5 verified at 73da4b0c66961bec47cd808edaa41abdb7b4f947.

### M9 Reap owned groups and verify CPU recovery and CLI delivery
Parent 5c6215aa33adf251a4dc715489cfb4564db32228. Verify this candidate with git rev-parse HEAD and remote.
Faults first run stopped at 14. A server remained as an exited zero-RSS
zombie under PID 1 after timeout (6655). No rights over init. Added
isolated process groups and Rust subreaping. Rerun dev/faults2 passed
24/24 statuses, A/B rotation, 20.019 s grace, imports and cleanup.
No OOMs. M8 DSH matched both answers and 3/3 KB ranks including batches.
Second chat wire differed following generated call IDs. Compare separately
with new correlation-only digest. Reported TTFT is upstream, not UI.
Stock and v1.2.0 b13368 CPU comparison in evidence/versions.json, 8/8
judge digests identical on each. No release or threshold changes.
Fourteen Python and ten Rust tests, Clippy passed. See RUN.md.
Active dev/flow_direct then flow_serial (session 3854), M9 binary
abd96bab5e536d723972f0e0a39834a4d6564783a61b7f5b0e5d90aba7059985.
Next check 2+1 readback, scoped cache and multi-session tools, isolated
ablations, independent blinded holdout and integration limits.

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
