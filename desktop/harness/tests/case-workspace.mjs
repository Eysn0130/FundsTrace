// One window, one synthetic case. The tools Host can already be warm at
// startup and shares the temporary root, never the case's workspace.
import assert from 'node:assert/strict';
import {readdir} from 'node:fs/promises';
import path from 'node:path';
import {homeFor} from '../workbench/host.mjs';

export async function caseWorkspace(electron) {
  const root = path.dirname(await electron.evaluate(({app}) => app.getPath('userData')));
  const tools = path.basename(homeFor(root, 'tools-0'));
  const cases = (await readdir(root)).filter(name => name.startsWith('agent-case-') && name !== tools);
  assert.equal(cases.length, 1);
  return path.join(root, cases[0], 'workspace');
}
