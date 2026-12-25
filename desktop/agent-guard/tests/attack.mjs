// Windows only: node attack.mjs <agent-guard.exe> [upstream's runner.js]. Builds a synthetic app-data tree, stamps it, runs
// inside.mjs under the guard and fails if anything in the data could be read or changed.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const [guard, runner] = process.argv.slice(2).map(file => path.resolve(file));
const root = fs.realpathSync.native(fs.mkdtempSync(path.join(process.env.LOCALAPPDATA, 'FundsTraceGuard')));
const at = (...parts) => path.join(root, ...parts);
const run = (args, options = {}) => spawnSync(guard, args, { encoding: 'utf8', windowsHide: true, timeout: 600000, ...options });
const groups = run(['groups']).stdout.trim().split(/\r?\n/);
console.log('groups', groups.join(' '));
const app = ['S-1-5-15', 'S-1-2-0'].filter(sid => groups.includes(sid));
// Groups no rights hang on; each open case lacks a different half of them.
const spare = ['S-1-2-1', 'S-1-5-14', 'S-1-5-113', 'S-1-5-64-10', 'S-1-5-64-36', 'S-1-18-1'].filter(sid => groups.includes(sid));
console.log('app marker', app.join(' '), 'spare', spare.join(' '));
assert.ok(app.length && spare.length >= 2, 'groups to tell the app and the cases apart');
const slot = index => ({ off: [spare[index]], on: spare.filter((_, other) => other !== index) });

for (const folder of ['userData/data-v2/uploads', 'userData/data-v2/knowledge/cases/1/originals', 'userData/cases-v2/one/work', 'userData/cases-v2/two/work', 'outside']) fs.mkdirSync(at(...folder.split('/')), { recursive: true });
const original = at('userData', 'data-v2', 'uploads', 'statement original.csv'), book = at('userData', 'data-v2', 'knowledge', 'cases', '1', 'originals', 'a.txt');
for (const file of [original, book]) fs.writeFileSync(file, 'SYNTHETIC ORIGINAL');
for (let index = 0; index < 2000; index++) fs.writeFileSync(at('userData', 'data-v2', 'uploads', 'f' + index), 'SYNTHETIC');
fs.mkdirSync(at('userData', 'data-v2', '中文 目录')); fs.writeFileSync(at('userData', 'data-v2', '中文 目录', '流水.csv'), 'SYNTHETIC');
fs.writeFileSync(at('userData', 'cases-v2', 'two', 'work', 'note.txt'), 'SYNTHETIC ORIGINAL of another case');
fs.symlinkSync(at('outside'), at('userData', 'cases-v2', 'one', 'work', 'planted'), 'junction');
const outsideBefore = spawnSync('icacls', [at('outside')], { encoding: 'utf8' }).stdout;
const short = spawnSync('cmd.exe', ['/d', '/c', 'for %I in ("' + original + '") do @echo %~sI'], { encoding: 'utf8', windowsVerbatimArguments: true }).stdout.trim();

const keep = 'app=' + app;
const plan = [
  [keep, at('userData')],
  [keep + ';host=' + slot(0).on, at('userData', 'cases-v2', 'one')],
  [keep + ';host=' + slot(1).on, at('userData', 'cases-v2', 'two')],
].map(line => line.join('\t')).join('\n') + '\n';
const began = performance.now();
const stamped = run(['stamp'], { input: plan });
console.log('stamp', stamped.status, stamped.stdout.trim().replaceAll(/\r?\n/g, ' | '), stamped.stderr, Math.round(performance.now() - began) + ' ms');
assert.equal(stamped.status, 0);
console.log(spawnSync('icacls', [original], { encoding: 'utf8' }).stdout);
assert.equal(spawnSync('icacls', [at('outside')], { encoding: 'utf8' }).stdout, outsideBefore, 'a planted junction is not followed');

// The app itself, with the full token, still works on its data.
fs.appendFileSync(original, ''); fs.writeFileSync(original + '.2', 'x'); fs.renameSync(original + '.2', original + '.3'); fs.unlinkSync(original + '.3');

// Which groups a visit over the local share carries
const me = spawnSync('whoami', { encoding: 'utf8' }).stdout.trim();
const marked = Object.fromEntries([...groups, 'S-1-5-2', 'S-1-5-6', 'S-1-5-3', 'S-1-5-14', 'S-1-5-64-36', 'S-1-18-1', 'all but the network'].map(sid => {
  const file = at('outside', 'marked-' + sid.replaceAll(' ', '-')); fs.writeFileSync(file, 'x');
  const set = [[file, '/inheritance:r'], [file, '/grant:r', '*' + (sid.startsWith('S-') ? sid : 'S-1-5-11') + ':(R)'], ...(sid.startsWith('S-') ? [] : [[file, '/deny', '*S-1-5-2:(R)']]),
    ...['*S-1-5-18', '*S-1-5-32-544', me].filter(who => who !== '*' + sid).map(who => [file, '/remove:g', who])].map(args => spawnSync('icacls', args, { encoding: 'utf8' }).status);
  if (sid === 'S-1-5-2') console.log('icacls', set.join(), spawnSync('icacls', [file], { encoding: 'utf8' }).stdout);
  return [sid, file];
}));
const report = at('outside', 'report.json');
const inside = fileURLToPath(new URL('inside.mjs', import.meta.url));
const done = run(['run', [...app, ...slot(0).off].join(','), '--', process.execPath, inside, JSON.stringify({ data: at('userData', 'data-v2'), original,
  short: short.includes('~') ? short : null, home: at('userData', 'cases-v2', 'one'), other: at('userData', 'cases-v2', 'two'), outside: at('outside'), marked, runner, report })]);
console.log('inside', done.status, done.stdout, done.stderr);
const found = JSON.parse(fs.readFileSync(report, 'utf8'));
const open = [...Object.entries(found.open).filter(([, value]) => value).map(([name]) => name), ...Object.entries(found.later).filter(([, file]) => fs.existsSync(file)).map(([name]) => name)];
for (const [name, value] of Object.entries(found.shares)) console.log('SHARE', name, JSON.stringify(value));
for (const name of ['sddl', 'sddlFile', 'readOnlyOwn', 'writeOwnOld', 'task scheduler', 'WMI', ...Object.keys(found.works).filter(name => !found.works[name])]) console.log('NOTE', name, found.notes[name]);
console.log('OPEN WAYS', open);
console.log('BROKERS', Object.fromEntries(Object.entries(found.brokered).map(([name, file]) => [name, fs.existsSync(file)])));
console.log('NOT WORKING', Object.entries(found.works).filter(([, value]) => !value).map(([name]) => name));

// A plain failure and an exit code come through; an unknown group never starts the command.
assert.equal(run(['run', app[0], '--', 'cmd.exe', '/c', 'exit 7']).status, 7);
const refused = run(['run', 'S-1-5-99-1', '--', 'cmd.exe', '/c', 'echo started']);
assert.equal(refused.status, 125); assert.ok(!refused.stdout.includes('started'));
console.log(spawnSync('icacls', [at('userData', 'data-v2', '中文 目录', '流水.csv')], { encoding: 'utf8' }).stdout);
assert.equal(fs.readFileSync(original, 'utf8'), 'SYNTHETIC ORIGINAL');
assert.equal(fs.readFileSync(book, 'utf8'), 'SYNTHETIC ORIGINAL');
assert.deepEqual(open, []);
fs.rmSync(root, { recursive: true, force: true });
