// Keeps fs.realpath usable for the Harness inside the Windows review container.
//
// A zero-capability container token cannot read the attributes of the drive
// root, and Windows refuses its native realpath on any file. This module
// replaces fs.realpathSync, fs.realpathSync.native, fs.realpath,
// fs.realpath.native and fs.promises.realpath: each asks the native variant
// first, and a refusal (EPERM or EACCES) is answered with the path made
// absolute and normalised. That equals realpath only in a tree without links,
// which the host verifies before every review. Any other error is passed on.
//
// Load with `node --preserve-symlinks --preserve-symlinks-main --import <this file's URL>`;
// the two flags keep the module loaders from resolving links themselves.
// When the process ends the main thread writes one line of counts to stderr:
//   fundstrace-realpath: {"calls":9,"native":0,"answered":9,"passed_on":{}}
// The host reads it into the review's isolation facts.
//
// It rewrites exports of node:fs, which is not a public extension point. It is
// tied to the reviewed Node version and belongs to FundsTrace, not to the Harness.
import fs from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isMainThread } from 'node:worker_threads';

const REFUSED = new Set(['EPERM', 'EACCES']);
const native = Object.freeze({
  sync: fs.realpathSync.native,
  callback: fs.realpath.native,
  promise: fs.promises.realpath,
});
const counts = { calls: 0, native: 0, answered: 0, passed_on: {} };

// Only the encoding matters to the native variants. The CommonJS loader hands
// the walking variant a private cache object, which is dropped here.
function plainOptions(options) {
  if (typeof options === 'string') return options;
  return typeof options?.encoding === 'string' ? { encoding: options.encoding } : undefined;
}

function normalised(target, options) {
  let text;
  if (typeof target === 'string') text = target;
  else if (target instanceof URL) text = fileURLToPath(target);
  else text = Buffer.from(target).toString('utf8');
  const answer = path.resolve(text);
  const encoding = typeof options === 'string' ? options : options?.encoding;
  if (encoding === 'buffer') return Buffer.from(answer, 'utf8');
  if (typeof encoding === 'string' && !/^utf-?8$/i.test(encoding)) return Buffer.from(answer, 'utf8').toString(encoding);
  return answer;
}

// The answer for one refused call, or the original error thrown again.
function answer(error, target, options) {
  const code = String(error?.code ?? '');
  let value;
  if (REFUSED.has(code)) {
    try {
      value = normalised(target, options);
    } catch {
      value = undefined;
    }
  }
  if (value === undefined) {
    counts.passed_on[code] = (counts.passed_on[code] ?? 0) + 1;
    throw error;
  }
  counts.answered += 1;
  return value;
}

function realpathSync(target, options) {
  counts.calls += 1;
  let value;
  try {
    value = native.sync(target, plainOptions(options));
  } catch (error) {
    return answer(error, target, options);
  }
  counts.native += 1;
  return value;
}

function realpath(target, options, callback) {
  const done = typeof options === 'function' ? options : callback;
  const given = typeof options === 'function' ? undefined : options;
  // Without a callback Node raises its own argument error.
  if (typeof done !== 'function') return native.callback(target, options, callback);
  counts.calls += 1;
  return native.callback(target, plainOptions(given), (error, value) => {
    if (!error) {
      counts.native += 1;
      done(null, value);
      return;
    }
    let recovered;
    try {
      recovered = answer(error, target, given);
    } catch (failure) {
      done(failure);
      return;
    }
    done(null, recovered);
  });
}

async function realpathPromise(target, options) {
  counts.calls += 1;
  let value;
  try {
    value = await native.promise(target, plainOptions(options));
  } catch (error) {
    return answer(error, target, options);
  }
  counts.native += 1;
  return value;
}

const sync = (target, options) => realpathSync(target, options);
sync.native = (target, options) => realpathSync(target, options);
const callback = (target, options, done) => realpath(target, options, done);
callback.native = (target, options, done) => realpath(target, options, done);

fs.realpathSync = sync;
fs.realpath = callback;
fs.promises.realpath = realpathPromise;
syncBuiltinESMExports();

if (isMainThread) {
  process.on('exit', () => {
    try {
      fs.writeSync(2, `fundstrace-realpath: ${JSON.stringify(counts)}\n`);
    } catch {
      // Nothing useful is left to do when stderr itself is gone.
    }
  });
}
