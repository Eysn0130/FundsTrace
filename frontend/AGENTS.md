# React workspace and shared panels

Inherits the [root rules](../AGENTS.md). `/workspace/` exists alongside G6. The [panel contract](../docs/frontend-host-adaptation.md#当前模块与契约) is exported by [panel/index.ts](src/panel/index.ts). A panel only consumes the case session its host has bound; case selection, routing, HTTP and file navigation belong to the shell, standalone and adapters. The UI interface does not grant access to host data or to protected display, and does not mean Analytix is connected.

The [Rust rule](../AGENTS.md#rust) covers back-end parsing, conversion and calculation with settled rules, in Rust wherever that does not delay the version in progress. It does not ask for interface code to be rewritten in Rust.

- Styles of shared panels stay within `.funds-trace`, respond to the container width and do not reset the host page. Global layout for the standalone page goes in standalone. The [development host preview](../docs/frontend-host-adaptation.md#开发期合成宿主) uses only in-memory synthetic data and does not connect to the business API or database. Check that [shared assets](src/vite.config.test.ts) load on their own; production output must not contain demo fixtures.
- The case page and the canvas share the import workflow. When changing the shared import, check the [React mount](src/standalone/import-entry.tsx) and the [G6 call](../static/unified-import.js). Build first, then verify from both ends, so that the canvas is not still using old output.

## Code Review Rules

- After a rebind of the same case, a case switch or a revocation, old requests, captured actions and late errors must not affect the new interface. Check caseId, scopeKey, generation and the revocation signal. Changing only a navigation waiting hint must not revoke a valid session.
- An embedded page first verifies the direct parent window, the exact same origin and the protocol. It allows the first binding and a valid new generation, and refuses a generation that goes backwards or conflicts within the same generation. A reply must match a request of the current binding, and a notification within a case must match the current context. Switching case waits for the target context to arrive; a success reply alone is not enough.
- When the host lacks an optional action, disable or hide it; do not go around the host and build HTTP or navigation separately. Pass amounts, IDs and calculation definitions on as the service gives them; do not recalculate amounts, identities, events or principal from display text. An expired preview or an undecided suggestion must not pass for committed.

## Verification by impact

Keep this directory's `.npmrc` and lock file. In a new environment, or when the lock changes, run `npm --prefix frontend ci` from the repository root, then build and test according to the root rules.

- For the host boundary, see the [panel](src/panel/FundsPanel.test.tsx), the [bridge](src/standalone/workspaceBridge.test.ts) and the [HTTP adapter](src/adapters/http.test.ts). Cover rebinding of the same case, A → B → A, missing actions and narrow columns.
- For the shared import, see the [canvas entry](src/standalone/import-entry.test.tsx) and the [workflow regression](../tests/test_import_workflow.py). Check preview revisions, commit receipts and retry after failure. Component tests, the in-memory host and real browser operation are evidenced separately.
