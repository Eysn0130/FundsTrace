// Main-process adapter. The renderer receives typed DTOs through its host, never this child handle.
import {randomUUID} from 'node:crypto';
import {fileURLToPath} from 'node:url';

const channel = 'fundstrace.harness.settings.v1';

export function settingsServicePatch() {
  const entry = fileURLToPath(new URL('./settings-host.mjs', import.meta.url));
  return '- insert:\n    - id: fundstrace-native-settings\n      name: ' + JSON.stringify(entry) + '\n';
}

export function startHarnessSettings({child}) {
  if (!child?.connected || typeof child.send !== 'function') throw Error('DSH_DISCONNECTED');
  const waiting = new Map();
  const subscribers = new Set();
  let closed = false;
  let ready = false;
  function dispatch(item) {
    if (item.sent || closed || !ready) return;
    item.sent = true;
    child.send({channel, id:item.id, operation:item.operation, action:item.action}, error => {
      if (error) finish(item.id, 'DSH_DISCONNECTED');
    });
    item.action = undefined;
  }
  function finish(id, error, data) {
    const item = waiting.get(id);
    if (!item) return;
    clearTimeout(item.timer);
    waiting.delete(id);
    if (error) item.reject(Object.assign(new Error(error), {code:error}));
    else item.resolve(data);
  }
  function onMessage(message) {
    if (message?.channel !== channel) return;
    if (message.type === 'ready') {
      ready = true;
      for (const item of waiting.values()) dispatch(item);
    } else if (message.type === 'changed') {
      for (const listener of subscribers) listener();
    } else if (message.type === 'response') {
      finish(message.id, message.error, message.result);
    }
  }
  function close() {
    if (closed) return;
    closed = true;
    child.off('message', onMessage);
    child.off('disconnect', close);
    child.off('exit', close);
    child.off('error', close);
    for (const id of waiting.keys()) finish(id, 'DSH_DISCONNECTED');
    subscribers.clear();
  }
  child.on('message', onMessage);
  child.once('disconnect', close);
  child.once('exit', close);
  child.once('error', close);
  // The owner may already have loaded before Main attached this handle.
  child.send({channel, operation:'hello'}, error => { if (error) close(); });
  function request(operation, action) {
    if (closed) return Promise.reject(Object.assign(new Error('DSH_DISCONNECTED'), {code:'DSH_DISCONNECTED'}));
    const id = randomUUID();
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => finish(id, 'DSH_TIMEOUT'), 12000);
      const item = {id, operation, action, resolve, reject, timer, sent:false};
      waiting.set(id, item);
      dispatch(item);
    });
  }
  return {
    read: () => request('read'),
    change: action => request('change', action),
    history: envelope => request('history', envelope),
    subscribe(listener) {
      if (!closed) subscribers.add(listener);
      return () => subscribers.delete(listener);
    },
    close,
  };
}
