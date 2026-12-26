# G6 workspace

Inherits the [root rules](../AGENTS.md). The graph, tables and exports consume the exact values, ranges, unknowns and calculation definitions the back end gives. In the interface, ordinary fund displays count in “笔”, and source observations and audits in “条”.

The [Rust rule](../AGENTS.md#rust) covers back-end parsing, conversion and calculation with settled rules, in Rust wherever that does not delay the version in progress. It does not ask for interface code to be rewritten in Rust.

## Entry points and state

- When changing `loadGraph`, `selectCase`, `activateCanvas`, refresh or the script order, compare with the [wrapping order](../docs/graph-workspace-plan.md#现有入口与包装次序) and [index.html](index.html). Keep the relative order app → canvas-history → canvas-editor → table-workspace → workspace-session, the synchronous or Promise return, capture before clearing a table, reading only after old writes have settled, and the single re-query per binding after the first success. When a caller explicitly takes over the query, do not query ahead of it.
- workspace-shell manages the shell, workspace-camera the camera, table-workspace queries and tables, canvas-editor commands and on-graph state, canvas-history the history within a binding. Changes to the shell keep the camera, the selection, the seven-column transaction table, full amounts and local horizontal scrolling. Hover or focus only hints; an explicit toggle, or a drag released past the threshold, may collapse; a cancelled drag restores the original size.
- Import on the canvas is mounted by [unified-import.js](unified-import.js) from the [shared React entry](../frontend/src/standalone/import-entry.tsx). When changing the shared workflow, also read the [front-end rules](../frontend/AGENTS.md) and build first.

## Code Review Rules

- Keep the edited draft, the submitted conditions and the current result apart. A retry after a failed first query uses the conditions frozen for that query, not a draft edited later. Only when a replacing query fails within the same valid binding is the old result kept, and a refresh uses the old result's conditions. Switching case or canvas clears old rows and details at once; a failed new query does not restore them, and old responses must not append rows.
- History stores only IDs, geometry and display intent, never transaction facts or photos. Restoring re-reads facts and does not replay old writes. Undoing on-graph state compares the expected set atomically by case and canvas; a conflict or failure must not show success or overwrite concurrent changes.
- Clipping affects only drawing and must consider paths that cross the window and label bounds. Hover does not change the layer order; only selecting a single point moves accounts to the front or back. After an edit, recalculate the geometry and keep the anchors of node and relation text, `fundsLabel`, sources, exact amounts, the proportions of manual paths and the complete graph. A visual export states its view and label state. Never derive a financial conclusion from geometry.

## Verification by impact

Through the Python entry in the root rules, choose the [shell](../tests/test_workspace_shell.py), [switching and restoring](../tests/test_workspace_session.py), [queries](../tests/test_table_workspace.py), [editing](../tests/test_canvas_editor.py), [history](../tests/test_canvas_history.py) or [edge details](../tests/test_edge_workspace.py). If the loading chain changes, also check the points where tests extract source. Check the affected workflow in a real browser; where rendering is involved, also check [graph item visibility](../docs/graph-viewport.md) and [labels and clicks](../docs/graph-render.md). A simulated DOM and G6 timings do not replace evidence from a browser.

To replace G6 4.8.19, check version, licence and full hash according to the [local patch](vendor/G6-PATCH.md) and run `.venv/bin/python scripts/patch_g6_validation.py --check`. `--graph-assets` is only for the synthetic preview.
