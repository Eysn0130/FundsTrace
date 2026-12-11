'use strict';
// Synthetic acceptance stand-in for runtime-unpack.cjs: FT_HARNESS_UNPACK_FIXTURE=slow prepares over about 4 s and
// then hands over the development stage; =fail reports a failure with a reason code; =recheck-fail prepares like
// slow and, a moment after the panel is ready, reports what a failed background full check reports (verify_failed).
function runtimeUnpack({ notify }) {
  const mode = process.env.FT_HARNESS_UNPACK_FIXTURE;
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
