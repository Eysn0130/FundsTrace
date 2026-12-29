# M6 · Rust implementation and cloud CPU verification active

Static-only stop superseded. Verify the serial baseline first, then implement,
measure and harden the isolated candidate. No Windows runs or GPU jobs.
Laptop placement remains simulation only. Preserve earlier evidence and partials.
M5 verified at 73da4b0c66961bec47cd808edaa41abdb7b4f947.

### M12 Verify 2+1 refusal and recovery and run an isolated CPU pilot
Parent 806411358e504d2a19cbe52d2ed932e39549a5b3. Verify this candidate with git rev-parse HEAD and remote.
evidence/flow_report.json retains both no-source and repeat-call failures
on both paths. With an explicit one-call tool budget, verify native CLI
then withdraw catalog for final turn (official_review_gateway.py 297-320,
385-392). Same answers, valid witness-only stamp, 1 MCP call and verified
readback without adoption. 150.94 s direct, 163.14 Rust. Request hashes
differ on generated call ID only. Synthetic task, no formal qualification.
Isolated pilot packets 0 and 5, all bytes equal on three paths. Cold wall
40.03/38.21/26.80 s direct/Rust serial/paired13. No broad gain inferred.
M11 binary. Active CPU-only ik build /workspace/ft5/ik-build.log session
96153 (functions wait cell 383 then both challenger tests). Upstream public
artifacts and all raw outputs remain in external scratch. No OOM events.
Next harden usage, holdout cost measures and recovery, run real mixed
sessions and ablations, then freeze and collect holdout. Do not change
frozen inputs or candidate. Follow RUN.md and current operating scope.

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
