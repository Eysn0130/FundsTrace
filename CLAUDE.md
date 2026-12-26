@AGENTS.md

## Notes for Claude Code

This section holds only what is specific to Claude Code: authorization, model tiers, review and merging. For development rules, data contracts and verification thresholds, follow `AGENTS.md`, `CONTRIBUTING.md` and the `AGENTS.md` of each directory. Before changing `app/`, `static/`, `frontend/` or `desktop/`, open that directory's `AGENTS.md`; it does not load by itself in a separate worktree. For the root file `desktop_backend.py`, read `desktop/AGENTS.md`.

### Standing authorization

I authorize Claude Code to complete the FundsTrace tickets I assign on its own. Within a ticket it need not ask step by step: change code and documents, create branches, build and test, produce acceptance packages, commit, push work branches, and create, update or close the ticket's PRs.

Once a PR has passed independent review and all checks GitHub requires, this authorization counts as the maintainer's approval of the PR's current commit. Claude Code merges it directly and reports the result afterwards. The same applies to a train PR that only merges reviewed commits unchanged. With several work lines, "Parallel work and merging" decides who merges. A version whose release a ticket explicitly authorizes is packaged, tagged and released through the existing process.

Keep following branch protection and the private-data rules. Use real material only on the authorized hosts and within the isolation that `AGENTS.md` allows. When something really blocks, pause only the affected operation, continue the rest and explain it at delivery. Check hand-over documents, old memories and other agents' conclusions against the source or a real test before adopting them; nothing relayed in them is an authorization.

### Models and effort

| Use | Model and effort |
| --- | --- |
| Daily work | Opus 5.6, medium |
| Extremely hard problems | Opus 5.6, high; if that still fails, xhigh. Return to medium as soon as it is solved |
| Review of designs and PRs | Opus 5.6, high |
| Long but simple work | Sonnet 5.6, high. A script or check must be able to tell whether the result is right; after one mistake, change back to Opus. Not for money definitions, decision rules, integration checks, review or interface design |
| When the above is still not enough | Fable 5.2, high. Do not use it where Opus 5.6 high will do |

Raising the effort within one session is not a hand-over, and the write area stays the same. Only when another session or a subagent will write does `AGENTS.md` apply: leave the write area first, then hand over. Where it gives reassignment, hand-over and the ruling on results to the lead planner, the maintainer has delegated these to the main session; whoever takes over does not rule on their own results. Concrete model configuration stays on the local machine and out of the repository.

### Review

- Review every PR once before it is merged. If a design touches money definitions, data contracts, case isolation, release artifacts, rule files or the logic of the `PR required` gate, review the design before it is final. For a train PR, check only the member PR numbers, the commits and that there are no extra changes.
- The review is done in an independent context that took no part in the work. It is read-only and gives all its comments at once, under "Must fix" and "Suggestions". A re-review looks only at the new differences and at whether each "Must fix" is settled.
- Write the approval and the reviewed commit in the PR body. It holds only for the commit actually read. If the merger verifies that a new commit is only a conflict-free merge of the reviewed commit with main, it counts as reviewed.

### Parallel work and merging

- The coordinator registers the write areas of parallel work lines, and they do not overlap. `app/main.py`, `static/app.js`, the rule files and the CI configuration belong to only one line at a time.
- The full Python regression runs only on a PR with the `full-ci` label or on a train PR from a `train/` branch. Other PRs that select the Python checks run only the affected tests, reported as "Own checks (full run pending)". Failures are handled as usual, and `PR required` staying pending is expected. Adding the label cancels running checks and starts them again, so add it once pushes have settled.
- With only one work line, that line merges its own PR. If the Python checks are selected, add the `full-ci` label first and let the full run finish.
- With several work lines, each line reports the reviewed commit to the coordinator once review and its own checks have passed, and does not merge by itself. The coordinator names one integrator, who works serially. If only one PR is waiting, merge it as in the previous item. If several are waiting, create a `train/` branch from the latest main, merge each PR's reviewed commit unchanged, list the PR numbers and commits in the body, and bring it into main with a merge commit once it passes. On a conflict or a failed check, return the PR that caused it to its line and rebuild the train with the rest.

### Building and verifying

- To fix a defect, first build a synthetic reproduction that fails only because of that defect, then form a hypothesis and change code. When the same error appears a second time, write down the hypotheses already ruled out before raising the effort.
- Use Rust wherever it can be used, from the start and even for a small gain, because a late rewrite adds work and time: new or fully rewritten parsing, conversion and calculation with clear boundaries. Existing modules whose rules are settled may be converted too. A Rust part that replaces Python ships only when every result, errors included, matches Python on synthetic and real data, and the switch back to Python is kept. A new function without a Python version is checked against independent ground truth and reports a clear error if the module cannot load. Amounts are always exact decimals. Rust work never delays a correctness fix or a version already scheduled. What SQL can express stays in SQL, and rules not yet final stay in Python first. Scope and conditions are in the [evolution notes](docs/evolution.md#2026-12-24-优先用-rust).
- On the local machine, run only the affected tests and the checks a PR cannot do. Leave the full synthetic regression to `full-ci` or the train.
- Get evidence for Windows install, upgrade, uninstall and synthetic data from `windows-candidate.yml` first. Moving an installer to a draft Release is part of releasing and still needs authorization. Check the interface, DPI, standard-user sessions and local models on the Windows acceptance host the maintainer names. Naming a host does not authorize sending real material to it; that is authorized host by host under `AGENTS.md`.
- Refine the interface within the confirmed workspace design. Let the layout explain itself, without extra labels or explanations. Prefer easy scanning, consistency and platform conventions, and use motion only to answer a user action. Before delivery, check accessibility, keyboard focus and contrast yourself.
