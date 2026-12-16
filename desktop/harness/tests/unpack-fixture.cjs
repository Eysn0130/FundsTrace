'use strict';
// Synthetic acceptance stand-in for runtime-unpack.cjs: FT_HARNESS_UNPACK_FIXTURE=slow prepares over about 4 s and
// then hands over the development stage; =fail reports a failure with a reason code; =recheck-fail prepares like
// slow and, a moment after the panel is ready, reports what a failed background full check reports (verify_failed).
// =real runs the product's own runtime-unpack.cjs on an archive of the development stage (harness/tests/
// unpack-joint.mjs builds it): the system tar unpacks it into FT_HARNESS_UNPACK_LOCAL and the reviewed verifier checks
// every file.
function runtimeUnpack({ notify }) {
  const mode = process.env.FT_HARNESS_UNPACK_FIXTURE;
  if (mode === 'real') {
    return require('../../runtime-unpack.cjs').runtimeUnpack({ notify, resourcesPath: process.env.FT_HARNESS_UNPACK_RESOURCES,
      localAppData: process.env.FT_HARNESS_UNPACK_LOCAL, tar: process.env.FT_HARNESS_UNPACK_TAR || '/usr/bin/tar',
      shorten: async folder => folder });
  }
  const total = 40;
  let state = { state: 'idle', done: 0, total };
  let started = null;
  const set = next => { state = next; notify?.(); };
  function start() {
    if (started) return started;
    started = new Promise((resolve, reject) => {
      let done = 0;
      set({ state: 'preparing', done, total });
      const tick = setInterval(() => {
        done += 4;
        if (mode === 'fail' && done >= 20) { clearInterval(tick); set({ state: 'failed', done, total, reason: 'verify_failed' }); reject(Error('verify_failed')); return; }
        if (done >= total) {
          clearInterval(tick); set({ state: 'ready', done: total, total }); resolve({ runtimeDir: process.env.FT_HARNESS_STAGE });
          if (mode === 'recheck-fail') setTimeout(() => set({ state: 'failed', done: 0, total: 0, reason: 'verify_failed' }),
            Number(process.env.FT_HARNESS_UNPACK_FIXTURE_RECHECK_MS) || 8000);
          return;
        }
        set({ state: 'preparing', done, total });
      }, Number(process.env.FT_HARNESS_UNPACK_FIXTURE_TICK) || 400);
    });
    started.catch(() => {});
    return started;
  }
  return { start, ready: () => start(), state: () => ({ harness: state }) };
}
module.exports = { runtimeUnpack };
