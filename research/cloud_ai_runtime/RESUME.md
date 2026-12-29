# M6 · Rust implementation and cloud CPU verification active

Static-only stop superseded. Verify the serial baseline first, then implement,
measure and harden the isolated candidate. No Windows runs or GPU jobs.
Laptop placement remains simulation only. Preserve earlier evidence and partials.
M5 verified at 73da4b0c66961bec47cd808edaa41abdb7b4f947.

### M18 Verify matched Qwen challengers and real multi-session CLI source history
Parent 171cd421d7a2fc704916383d387a761a431c3171. Verify this candidate with git rev-parse HEAD and remote.
Binary 94d43c3a259e8d1184988ddbf800b9e493248a27581f147a294ab1e11791c8a3.
22 Rust, 32 Python, Clippy. Exact tool catalog, strict transcript grammar
and review-only schemas. See evidence/live.json. Memory A-B-A 3/3. Source
after memory refused on turn 5 of 6, no credit. New source-first A-B-A-B
4/4 including two single MCP reads and two recall turns, 6/6 retrieval,
no cache hits or survivors. ABBA in evidence/duels.json, identical rendered
prompts. ik lower CPU and RSS here, both engines wrong on both blind attempts.
No change in engine or gates. No OOM. Active session 95381 writes
/workspace/ft5/dev/live-ground4 (10 turns). Keep every attempt. Next run
real review preemption and tool withdrawal, fresh authorized retry, 2+1
replay, longer sessions and Q profiles. Revalidate, freeze fresh commitment
before collection, reveal after all stamps. Linux VM CPU only.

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
