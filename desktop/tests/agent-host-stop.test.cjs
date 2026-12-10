'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

test('on Windows a Host stops with its whole process tree, chosen by process id only', async () => {
  const { killTree } = await import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'host.mjs')).href);
  const calls = [];
  await killTree(4242, (file, args, options, done) => { calls.push({ file, args, options }); done(null); });
  assert.equal(calls.length, 1);
  assert.match(calls[0].file, /System32[\\/]taskkill\.exe$/i, 'the system taskkill by full path, never found through PATH');
  assert.deepEqual(calls[0].args, ['/PID', '4242', '/T', '/F']);
  assert.equal(calls[0].options.windowsHide, true);
  // A failure (the tree already gone) still ends the stop.
  await killTree(1, (file, args, options, done) => done(new Error('not found')));
});

test('on Windows the real taskkill ends a parent and the child it started', { skip: process.platform !== 'win32' }, async () => {
  const { killTree } = await import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'host.mjs')).href);
  const { spawn } = require('node:child_process');
  const script = "const c=require('node:child_process').spawn(process.execPath,['-e','setInterval(()=>{},1000)'],{stdio:'ignore'});process.stdout.write(String(c.pid));setInterval(()=>{},1000);";
  const parent = spawn(process.execPath, ['-e', script], { stdio: ['ignore', 'pipe', 'ignore'] });
  const childPid = Number(await new Promise(resolve => parent.stdout.once('data', chunk => resolve(String(chunk)))));
  const alive = pid => { try { process.kill(pid, 0); return true; } catch { return false; } };
  assert.ok(alive(parent.pid) && alive(childPid));
  await killTree(parent.pid);
  for (let i = 0; i < 50 && (alive(parent.pid) || alive(childPid)); i++) await new Promise(resolve => setTimeout(resolve, 100));
  assert.equal(alive(parent.pid), false, 'the Host is gone');
  assert.equal(alive(childPid), false, 'and so is what it started');
});
