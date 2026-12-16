/* In-memory history for case-bound display snapshots and geometry changes. */
(function (global) {
  'use strict';

  function create({ capture, restore, restoreDelta, snapshotDelta, onChange, packSnapshots = false, maxEntries = 40, maxBytes = 8 * 1024 * 1024 }) {
    if (typeof capture !== 'function' || typeof restore !== 'function') {
      throw new TypeError('Canvas history requires capture and restore functions.');
    }
    for (const value of [maxEntries, maxBytes]) {
      if (!Number.isSafeInteger(value) || value < 0) throw new RangeError('History limits must be non-negative integers.');
    }

    let entries = [], cursor = 0, bytes = 0, generation = 0, bindingGeneration = 0, pending = 0;
    let queue = Promise.resolve(), message = '', limitReached = false;

    function status() {
      return {
        busy: pending > 0,
        canUndo: pending === 0 && cursor > 0,
        canRedo: pending === 0 && cursor < entries.length,
        undoLabel: cursor > 0 ? entries[cursor - 1].label : '',
        redoLabel: cursor < entries.length ? entries[cursor].label : '',
        count: entries.length, bytes, message, limitReached,
      };
    }

    function changed() {
      // An observer must not break serialization or leave the controller busy.
      if (typeof onChange === 'function') {
        try { onChange(status()); } catch (_) { /* UI observers do not own history. */ }
      }
    }

    function serialize(value) {
      const json = JSON.stringify(value);
      if (json === undefined) throw new TypeError('History snapshots must be JSON serializable.');
      return json;
    }

    function clear() {
      entries = []; cursor = 0; bytes = 0;
    }

    function reset(_bindingKey) {
      // Every reset is a new binding, including A -> B -> A or a same-key reload.
      generation += 1;
      bindingGeneration += 1;
      queue = Promise.resolve(); pending = 0;
      clear(); message = ''; limitReached = false;
      changed();
    }

    function invalidate() {
      // New graph authority retires old snapshots, but an already-running
      // command still owns its lock until it actually finishes. Later work
      // stays serialized behind it; old queued work cannot start or record.
      generation += 1;
      clear(); message = ''; limitReached = false;
      changed();
    }

    function recordJSON(label, before, after) {
      if (before === after) return false;
      return append(label, { before, after }, before.length + after.length);
    }

    function append(label, entry, length) {
      label = String(label || '');
      // Retain strings, never caller-owned objects. UTF-16 storage is a conservative
      // byte estimate for the serialized data and label (metadata is bounded by maxEntries).
      const size = (entry.packed?.byteLength ?? 2 * length) + 2 * label.length;
      if (maxEntries === 0 || size > maxBytes) {
        // Keeping an older undo after skipping this change would cross an untracked edit.
        clear(); limitReached = true;
        message = '此操作超出历史容量，当前历史已清空。';
        return false;
      }
      while (entries.length > cursor) bytes -= entries.pop().size;
      entries.push({ label, ...entry, size });
      cursor += 1; bytes += size;
      limitReached = false; message = '';
      while (entries.length > maxEntries || bytes > maxBytes) {
        bytes -= entries.shift().size; cursor -= 1;
        limitReached = true; message = '历史容量已满，较早操作已清除。';
      }
      return true;
    }

    function record(label, before, after) {
      if (pending > 0) return false;
      const recorded = recordJSON(label, serialize(before), serialize(after));
      if (recorded || limitReached) changed();
      return recorded;
    }

    function recordDelta(label, change) {
      if (pending > 0 || typeof restoreDelta !== 'function') return false;
      const delta = serialize(change);
      const recorded = append(label, { delta }, delta.length);
      if (recorded || limitReached) changed();
      return recorded;
    }

    function enqueue(operation) {
      const token = generation, binding = bindingGeneration;
      pending += 1;
      const task = queue.then(async () => {
        try {
          if (token !== generation) return false;
          return await operation(token);
        } finally {
          // A late old-binding completion must not release a new binding's busy state.
          if (binding === bindingGeneration) { pending -= 1; changed(); }
        }
      });
      queue = task.catch(() => {});
      changed();
      return task;
    }

    function run(label, action) {
      return enqueue(async token => {
        // Only adapters supplying detached captures may opt into comparing
        // snapshots before serialization. Other callers can mutate in place.
        const incremental = typeof snapshotDelta==='function' && typeof restoreDelta==='function';
        const start = incremental ? capture() : serialize(capture());
        await action();
        if (token !== generation) return false;
        const end = capture();
        if (incremental) {
          const delta = snapshotDelta(start,end);
          if (delta) {
            const text = serialize(delta);
            if (2*(text.length+String(label || '').length)<=maxBytes) {
              return append(label,{delta:text},text.length);
            }
          }
        }
        const before = incremental ? serialize(start) : start;
        const after = serialize(end);
        // A large membership change may exceed the whole budget as UTF-16.
        // Keep both exact snapshots, accounting for the retained bytes.
        if (packSnapshots && before !== after && (before.length + after.length) * 2 > maxBytes
          && typeof CompressionStream === 'function' && typeof DecompressionStream === 'function') {
          let packed;
          try {
            // The two snapshots can share megabytes of exact coordinates,
            // well beyond gzip's matching window. JSON.stringify escapes
            // newlines, so the first two newlines delimit the three fields.
            let shared = 0;
            const limit = Math.min(before.length, after.length);
            while (shared < limit && before.charCodeAt(shared) === after.charCodeAt(shared)) shared++;
            // Blob encodes each part as UTF-8. Never split a surrogate pair.
            if (shared && (before.charCodeAt(shared-1) & 0xfc00) === 0xd800) shared--;
            const stream = new Blob([before, '\n', String(shared), '\n', after.slice(shared)])
              .stream().pipeThrough(new CompressionStream('gzip'));
            packed = await new Response(stream).arrayBuffer();
          } catch (_) { /* Use the existing over-limit path on encoder failure. */ }
          if (token !== generation) return false;
          if (packed) return append(label, { packed }, 0);
        }
        recordJSON(label, before, after);
        return true;
      });
    }

    function travel(direction) {
      return enqueue(async token => {
        const index = direction < 0 ? cursor - 1 : cursor;
        const entry = entries[index];
        if (!entry) return false;
        const target = direction < 0 ? entry.before : entry.after;
        const expected = direction < 0 ? entry.after : entry.before;
        // restore rejects or returns false on a stale binding/state. Stack movement
        // happens only after success; parsed arguments cannot mutate stored history.
        let restored;
        if (entry.packed) {
          const stream = new Blob([entry.packed]).stream().pipeThrough(new DecompressionStream('gzip'));
          const text = await new Response(stream).text();
          if (token !== generation) return false;
          const [original, shared, suffix] = text.split('\n');
          const before = JSON.parse(original);
          const after = JSON.parse(original.slice(0, Number(shared)) + suffix);
          restored = direction < 0 ? await restore(before, after) : await restore(after, before);
        } else restored = entry.delta === undefined
          ? await restore(JSON.parse(target), JSON.parse(expected))
          : await restoreDelta(JSON.parse(entry.delta), direction);
        if (token !== generation || restored === false) return false;
        cursor += direction;
        return true;
      });
    }

    return Object.freeze({ reset, invalidate, run, record, recordDelta, undo: () => travel(-1), redo: () => travel(1), status });
  }

  const api = Object.freeze({ create });
  global.FundsCanvasHistory = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
