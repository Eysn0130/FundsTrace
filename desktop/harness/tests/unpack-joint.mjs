// The Agent panel on the product's own unpacking (runtime-unpack.cjs) instead of the stand-in: the development stage
// is packed as the Windows installer packs it, the system tar unpacks it, the reviewed verifier checks every file and
// the conversation starts on the unpacked tree. Then: a second start reuses the checked tree, quitting during an
// unpack stops it and leaves no finished marker, and a start with the panel off still removes older versions' trees.
// Synthetic data only. Run (about 5 minutes, ~1.4 GB under FT_HARNESS_JOINT_ROOT, an empty folder with a short path):
//   FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node> FUNDS_TRACE_PYTHON=<python> FT_HARNESS_JOINT_ROOT=<empty folder>
//   node desktop/harness/tests/unpack-joint.mjs
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import fs from 'node:fs';
import {createRequire} from 'node:module';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import { _electron as electron } from 'playwright-core';

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const repo = path.dirname(desktop.replace(/[\\/]$/, ''));
const root = process.env.FT_HARNESS_JOINT_ROOT;
assert.ok(root && path.isAbsolute(root) && fs.existsSync(root) && fs.readdirSync(root).length === 0, 'FT_HARNESS_JOINT_ROOT: an empty folder');
const resources = path.join(root, 'resources'), local = path.join(root, 'l'), unpacked = path.join(local, 'FundsTrace', 'r');
fs.mkdirSync(path.join(resources, 'harness-adapter', 'runtime'), {recursive: true});
fs.mkdirSync(unpacked, {recursive: true});
for (const name of ['verify.cjs', 'reviewed.json']) fs.copyFileSync(path.join(desktop, 'harness', 'runtime', name), path.join(resources, 'harness-adapter', 'runtime', name));
// The installer's own packing (scripts/runtime_archive.py). The macOS development stage has a deeper name than the
// Windows tree, whose limit leaves room for the user's folder below MAX_PATH; that limit is the Windows build's.
execFileSync(process.env.FUNDS_TRACE_PYTHON, ['-c', `
import hashlib, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts import runtime_archive
runtime_archive.DEEPEST["harness"] = 400
stage, out = Path(sys.argv[2]), Path(sys.argv[3])
receipt, _ = runtime_archive.pack(stage, out / "harness-runtime.tar", "harness")
receipt = {"id": hashlib.sha256((stage / "manifest.json").read_bytes()).hexdigest()[:8], **receipt}
(out / "runtime-archives.json").write_text(json.dumps({"harness": receipt}) + "\\n")
`, repo, process.env.FT_HARNESS_STAGE, resources], {stdio: 'inherit'});
const {id, entries} = JSON.parse(fs.readFileSync(path.join(resources, 'runtime-archives.json'), 'utf8')).harness;
const tree = path.join(unpacked, `h-${id}`), marker = `${tree}.ok`;
// The module keeps the deepest file below MAX_PATH, as on Windows: the macOS stage's deeper names need a short root.
assert.ok(path.win32.join(tree).length + 1 + JSON.parse(fs.readFileSync(path.join(resources, 'runtime-archives.json'), 'utf8')).harness.deepest <= 259,
  'FT_HARNESS_JOINT_ROOT is too long for this stage: use a shorter folder');

const env = {...process.env, FT_HARNESS_UNPACK_FIXTURE: 'real', FT_HARNESS_UNPACK_RESOURCES: resources, FT_HARNESS_UNPACK_LOCAL: local};
delete env.ELECTRON_RUN_AS_NODE;
const executablePath = process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron');
async function launch(panel = true) {
  const app = await electron.launch({args: [desktop, '--synthetic', ...(panel ? ['--agent-workbench'] : [])], executablePath, env, timeout: 60000});
  let page;
  for (let i = 0; i < 240 && !page; i++) { page = app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\/\?/.test(p.url())); if (!page) await delay(250); }
  assert.ok(page, 'the canvas opened');
  return {app, page};
}
// Until the conversation frame is live; the preparing notes seen on the way.
async function conversation(page, limitMs) {
  const notes = new Set(), until = Date.now() + limitMs;
  while (Date.now() < until) {
    const chat = page.frames().find(frame => frame.url().includes('/__agent/ui/index.html'));
    const note = chat ? await chat.evaluate(() => document.querySelector('.harness-preparing')?.textContent || '').catch(() => '') : '';
    if (note) notes.add(note);
    if (page.frames().some(frame => /\/__agent\/[0-9a-f-]{36}\/$/.test(frame.url())) && !note) return notes;
    await delay(250);
  }
  assert.fail('the conversation did not start: ' + [...notes].join(' | '));
}
const tarRunning = () => { try { return execFileSync('pgrep', ['-f', 'tar -xvf -']).toString().trim() !== ''; } catch { return false; } };

// An older version's tree and its marker, and a file the app does not own.
for (const name of ['h-00000000', 'h-11111111']) { fs.mkdirSync(path.join(unpacked, name)); fs.writeFileSync(path.join(unpacked, name, 'old.txt'), 'old'); fs.writeFileSync(path.join(unpacked, `${name}.ok`), name); }
fs.writeFileSync(path.join(unpacked, 'notes.txt'), 'not ours');

let run;
try {
  // 1. First start: unpack, check, conversation on the unpacked tree; the older trees go.
  let started = Date.now();
  run = await launch();
  const notes = await conversation(run.page, 600000);
  assert.ok([...notes].some(note => /Agent 组件准备中… \d+%/.test(note)), 'progress was shown: ' + [...notes].join(' | '));
  assert.deepEqual(await run.page.evaluate(() => window.FundsRuntimeState.get()), {state: 'ready', done: entries, total: entries});
  assert.equal(fs.readFileSync(marker, 'utf8'), id, 'the finished marker names the tree');
  assert.deepEqual(fs.readdirSync(unpacked).sort(), [`h-${id}`, `h-${id}.ok`, 'notes.txt'], 'older trees removed, other files kept');
  console.log(`first start: unpacked and checked ${entries} files, conversation live after ${Math.round((Date.now() - started) / 1000)} s`);
  await run.app.close(); run = null;

  // 2. Second start: the checked tree is reused (checked again, not unpacked).
  const before = fs.statSync(path.join(tree, 'manifest.json')).mtimeMs;
  started = Date.now(); run = await launch();
  await conversation(run.page, 300000);
  assert.equal(fs.statSync(path.join(tree, 'manifest.json')).mtimeMs, before, 'the tree was not unpacked again');
  console.log(`second start: reused the tree, conversation live after ${Math.round((Date.now() - started) / 1000)} s`);
  await run.app.close(); run = null;

  // 3. Quit while unpacking: tar stops with the app and nothing is marked finished.
  fs.rmSync(marker); fs.rmSync(tree, {recursive: true, force: true});
  run = await launch();
  for (let i = 0; i < 480; i++) {
    const state = await run.page.evaluate(() => window.FundsRuntimeState.get());
    if (state.state === 'preparing' && state.done > 0 && state.done < state.total) break;
    await delay(250);
  }
  assert.ok(tarRunning(), 'unpacking had started');
  const quitAt = Date.now();
  await run.app.close(); run = null;
  for (let i = 0; i < 40 && tarRunning(); i++) await delay(250);
  assert.ok(!tarRunning(), 'tar stopped with the app');
  assert.ok(!fs.existsSync(marker), 'an interrupted tree is not marked finished');
  console.log(`quit while unpacking: closed in ${Math.round((Date.now() - quitAt) / 1000)} s, tar stopped, no marker`);

  // 4. Panel off: nothing is unpacked, but an older version's tree still goes.
  fs.mkdirSync(path.join(unpacked, 'h-22222222')); fs.writeFileSync(path.join(unpacked, 'h-22222222.ok'), 'h-22222222');
  run = await launch(false);
  for (let i = 0; i < 120 && fs.existsSync(path.join(unpacked, 'h-22222222')); i++) await delay(250);
  assert.ok(!fs.existsSync(path.join(unpacked, 'h-22222222')) && !fs.existsSync(path.join(unpacked, 'h-22222222.ok')), 'older tree removed with the panel off');
  assert.ok(fs.existsSync(path.join(unpacked, 'notes.txt')), 'other files kept');
  assert.ok(!tarRunning(), 'nothing unpacked with the panel off');
  console.log('panel off: older tree removed, nothing unpacked');
} finally {
  await run?.app.close().catch(() => {});
}
