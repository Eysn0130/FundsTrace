# Cloud AI runtime recovery

MAIN 5 owns only research/cloud_ai_runtime on codex/cloud-ai-runtime.
Frozen source and rollback point: bdb6ea4567e3e54f00f3291c40e76a43e4cfded3.
M0 is the documentation commit directly above that base. Resolve its identity
with git log -1 --format=%H -- research/cloud_ai_runtime/RESUME.md at M0,
compare HEAD with the remote branch and check status before continuing.
No active jobs, retries, installed candidate or model results. See PROGRESS.md.

Next, stage verified b12548 and the four pinned GGUFs outside Git, provision
isolated toolchains and audit the full wire and grant paths. Freeze synthetic
truth and original outcomes before tuning. Continue directly into implementation
and measurement on this VM. Preserve the initiating client's engineering lock,
single-thread ownership and synthetic-only boundary. Refresh both records at
each checkpoint and before context rollover with identity, jobs, failures and next action.
