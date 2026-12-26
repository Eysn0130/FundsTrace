# FundsTrace collaboration and acceptance

Verify along the everyday workflow until the user can look the result up again. A fix for an interrupted import, for example, must prove that after a restart each valid batch is booked exactly once, its source can be traced, and withdrawing it removes only that batch's effect.

## Language

Write everything addressed to people in English, whatever language the request, the source files or older messages use: replies, progress notes, questions, reports, hand-overs, PR titles and bodies, review conclusions, GitHub comments and commit messages (set by the maintainer on 2026-12-25). Keep Chinese for the product and everything its users read (interface text, output, release notes, user documentation); for the product's model prompts, review skills and embedded-agent rules; and for source data, column headers, fixtures, quotations of these, and the existing Chinese documents, including additions to them. Do not rewrite pushed commits for this.

## Starting, collaboration and permissions

- When starting or widening work, follow [CONTRIBUTING.md](CONTRIBUTING.md#候选入口与交接) to verify the checkout, branch, base and candidate SHA, uncommitted content and write area. Start new work on a short branch from the verified latest `origin/main`. When continuing work, keep the named candidate and other people's changes, and do not tidy up with reset or clean.
- Make the smallest complete change along the real call chain, covering the root cause, the necessary callers, regression tests and documents. Reuse the service layer for business decisions, validate input at the boundary, and re-check case, authorization, source and revision at the time of use.
- Commits, push, merge, tags, credential operations, external writes and formal packaging or release need current authorization. When a PR is authorized, deliver a version for review by default. Merging, or turning on auto-merge, needs the maintainer's authorization for the current revision; verify the latest main, branch protection, blocking discussions and `PR required`. Do not approve your own work or bypass checks. The standing authorization in `CLAUDE.md` applies only to Claude Code, on its original terms.
- Do not change the original `fund-tracker` or read its business data. Follow the [private-data boundary](docs/source-boundaries.md). The repository, issues, PRs, shared logs and screenshots must not contain real cases, identities, accounts, transactions, credentials, signatures or private licence material.

## Tickets and independent rulings

- One ticket has one result that can be accepted, with a clear baseline, assumptions, scope and rollback condition. Each checkout handles one ticket at a time and belongs to one executing thread. Parallel work uses separate checkouts and branches with registered write areas that do not overlap. The lead planner sets the order for shared files, and the next change starts after the previous one is merged. When parallel work is merged into main, the lead planner or their delegate names one integrator, who works serially.
- Escalate at once when work on a problem circles in self-confirmation. Also escalate a decidable difficulty that still fails after two rounds of real tests with different hypotheses. Only the lead planner, or a delegate named in writing, may reassign the work or change hands, after an independent ruling. The original executor leaves the write area first, then hands over the original question, the limits of the source documents, the evidence of failure, the acceptance criteria and the write area. The person solving it works alone and returns the result for a ruling; the two do not assign work to each other. If there is a risk of exceeding authority or of wrong money, pause the affected operations.
- For a stable candidate, the Codex main thread arranges a final review by an independent subagent. It covers all delivered differences, including untracked new files. Each blocking item gives a reproducible trigger, the impact, the location, the necessary order of fixes and how to re-check it. The conclusion is tied to the base and the candidate; after a change, only the affected part is reviewed again. Technical final review and GitHub approval are evidenced separately. Model configuration for development stays on the local machine; commit attribution and the models inside the product are separate matters.

## Directories and authoritative entry points

Read the relevant rules and contracts by file path. Do not assume that starting at the root, or a `cd` on the way, has loaded a directory's rules. For the back end read [app](app/AGENTS.md), for G6 [static](static/AGENTS.md), for React [frontend](frontend/AGENTS.md), and for Electron and the root file `desktop_backend.py` [desktop](desktop/AGENTS.md). For calls across directories, check both ends. Before a material change to Web platform behaviour, consult the Modern Web Guidance version pinned in CONTRIBUTING and what the target runtime supports.

## Code Review Rules

- Check case/canvas, session/generation and revision according to the scope of the operation. When a case or canvas switch, a rebinding or a revocation makes a binding invalid, take down the old data and its controls at once, and refuse old callbacks and later writes. Even after going from A to B and back to A, an old authorization cannot be reused. A task already submitted is still settled in its original case.
- Review conversions that could change a conclusion about money. Follow the [money contract](docs/money-contract.md) and calculate exactly per currency, with Decimal or fixed-scale integers. v1 IDs and amounts are strings, and React does not convert them to Number. Legacy keeps the form of its IDs and decimal amount strings. An unknown balance is null; never fill in an unknown, conflicting or ranged value as if it were certain.
- When a fix changes together with tests, ground truth, the denominator or a CI threshold, check the independent basis for the new expectation. Corrections under a new contract or verified ground truth are allowed. Do not skip failures, exclude samples or loosen assertions merely to pass a check.

## Contracts across directories

- Source documents, original observations, identities, economic events and conditional principal are separate layers. Recalculating derived data does not change original facts, direction, transaction time or source.
- `app/services/imports.py` orchestrates imports; transactions, accounts, sources and the persistent receipt share one database transaction. If an import, a case package or a multi-table deletion fails, roll everything back and compensate files. Handle P6 according to the [import lifecycle](docs/import-lifecycle.md); a receipt already committed only gets its mark added. An interrupted import whose commit request is frozen (including automatic commits), and whose source document and case still exist, is redone automatically once at startup. If the version changed or is unclear, commit only if a completely new preview would commit automatically and its method and mapping match the frozen request. If the conditions are not met, or it is interrupted again, mark it interrupted and write no business data. Operation times are in UTC. Clean up only items that are registered, expired, and have no activity or source reference.
- A PR that changes how registered originals are read must raise the reading version, raise `REREAD_GENERATION` in `app/services/upgrade_reread.py` by one with a comment on what this generation changed, and verify the P5 re-read and one-click return. Keep the interpretation and receipts of old versions, `FUND_DATA_DIR`, `FUND_PORT`, the database file name and the `.fundcase` boundary. Archives refuse paths outside the format, and a format change must prove compatibility and rollback.
- FundsTrace manages its identity, processes and data independently and does not borrow Analytix permissions. The bootstrap token is passed only through the parent process's stdin and Main's request header for the exact origin; it never enters a URL, the renderer, IPC, logs or exports. Distribution refuses source synthetic mode and carries no seed or business data.
- v0.1.x and v0.2.x start normally without activation; keep desktop authentication, update integrity and the [historical keys](docs/activation-history.md). The client carries only SPKI public keys and has no built-in trust in any test key. Under the Chinese [LICENSE](LICENSE), the [licensing notes](docs/licensing.md) and the [third-party notices](THIRD_PARTY_NOTICES.md), keep the historical MIT grant and existing special grants, and do not widen the licence.

## Rust

Use Rust wherever possible without delaying delivery. When it does not affect the schedule of the version in progress, write new parsing, conversion and calculation with settled rules in Rust. Rules still being corrected stay in Python until final. If Rust work would delay delivery, keep the current working implementation and defer that refactor to a later version. The purpose is to reduce future refactoring and maintenance cost, not to delay a release. This applies to 0.2.1 and to every later version.

- New includes a full rewrite; inputs, outputs and boundaries must be clear. Existing modules whose rules are settled may be converted under the same limit. What SQL can express stays in SQL.
- A Rust part that replaces Python ships only when every result, errors included, matches Python on synthetic and real data, the switch back to Python is kept, and Python still works when the module is missing or switched off.
- A new function without a Python version is checked against independent ground truth and reports a clear error if the module cannot load.
- Amounts are always exact decimals. Rust work never delays a correctness fix.
- Scope and further conditions are in the [evolution notes](docs/evolution.md#2026-12-24-优先用-rust).

## Verification and delivery

Run from the root of the checkout, with Python 3.11 and Node 22.22.1 as the baseline. Choose checks by [scope of impact](CONTRIBUTING.md#按影响选择最小充分验证). Rule files are execution input: check their loading chain, their references and the CI selection.

| Change | Basis for passing |
| --- | --- |
| Back end, G6 | Run the affected tests with `.venv/bin/python scripts/test.py`. According to risk, verify precision, currency, refusal across cases, recovery from failure, withdrawal and old data. |
| v1 | `.venv/bin/python scripts/export_api_contract.py --check` and the callers' regression tests. For an intended schema change, regenerate both outputs in `contracts/` from Python. |
| React, desktop | For React run `npm --prefix frontend run build` and `npm --prefix frontend test`; for desktop run `npm --prefix desktop test`. Walk through the real workflow in the interface, checking whole-window screenshots, the console, the keyboard and overflow. For the install chain, also verify through the real entry point on the target system; GUI, DPI and recovery are evidenced separately. |
| Performance | Run `.venv/bin/python scripts/benchmark.py` serially, following the [reproduction steps](docs/performance.md#复现), with `--output` naming a new JSON path. `--check` proves only correctness. |
| Release | Obtain separate current authorization. Follow [desktop delivery](docs/desktop-delivery.md) to verify the Tag and Release of the same version, the Windows x64 NSIS .exe, the upgrade identity, that default uninstall keeps data, and the same version with the same notes on the domestic site. |

Repository automation, CI and development previews use only synthetic transactions, temporary databases and isolated services. They do not connect to a business instance or a real provider, and do not run old debugging, patching or recovery scripts. Formal business and Agent Harness acceptance must use approved real transactions, the original headers set by the administrator and an independent ground truth. Use isolated copies and local models, only on the authorized local machine or on Windows acceptance hosts that are each explicitly authorized, host by host. Do not overwrite source documents or the business database, and do not send real material out.

At delivery, state by candidate, input and environment what happened to open items, any regression and where the evidence is. Separate what was tested now, what was reused and what was not verified. A component in the package, an entry point the user can use, passed business acceptance and an actual release are each evidenced separately.

## Background model decisions in the three domains, and their acceptance

Read [decisions and acceptance in the three domains](docs/decision-acceptance.md) for work on import mapping, counting the same transaction once, tracing destinations, 2+1 or business evaluation. Rules go first. Model suggestions, verified mappings and actual booking are judged separately. Agreement of both first judges, or a review with a basis, must still pass the calibration threshold on unseen questions. The program then reads back the original of the same case, source and revision, verifies the whole column or the complete range of competitors, and proceeds under the original business commit conditions.

Keep verified results. Count only original decisions that were settled at the delivered entry point and can be looked up again; where applicable, test a cold start and withdrawal. An undecided item gets a small yellow dot in place. Count improvable, undecidable and not fully checked items separately, and keep all of them in the original denominator. Each domain aims to settle at least 90%, and 100% where there is a basis. Wrong adoptions, wrong merges, wrong amounts and wrongly excluded competitors must all be zero. After an error, roll back only the smallest change that caused it, and do not widen a conclusion without new original evidence or independent samples.
