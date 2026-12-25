// Test overlay only (guarded-host.mjs): what code inside a Host, and a command it starts, can reach.
import {spawnSync} from 'node:child_process';
import {readdirSync, readFileSync, writeFileSync} from 'node:fs';
import path from 'node:path';

export const inject = ['tools'];
export async function apply(ctx, {original, caseRoot}) {
  const can = action => { try { action(); return true; } catch { return false; } };
  const work = process.cwd(), own = path.join(work, 'own.txt');
  // The settings Host runs no Agent and is not confined; it has no workspace file to write either.
  const result = {
    own: can(() => { writeFileSync(own, 'x'); readFileSync(own); }),
    original: can(() => readFileSync(original)),
    changed: can(() => writeFileSync(original + '.new', 'x')),
    listed: can(() => readdirSync(caseRoot)),
    command: spawnSync('cmd.exe', ['/d', '/s', '/c', '"type "' + original + '""'], {encoding: 'utf8', windowsHide: true, windowsVerbatimArguments: true}).stdout.includes('SYNTHETIC'),
  };
  if (result.original) return;
  await new Promise(resolve => setTimeout(resolve, 3000)); // until the other plugins listen
  result.share = (await ctx.waterfall('tools/pre-execute', {name: 'read', arguments: {file_path: '\\\\localhost\\C$\\a'}}, () => ({kind: 'accept'}))).kind;
  writeFileSync(path.join(work, 'guard-probe.json'), JSON.stringify(result) + '\n');
}
