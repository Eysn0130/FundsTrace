'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { agentStartup, SCALES, AGENT_KEYS: KEYS, AGENT_REASONS: REASONS, LIMITS } = require('../startup.cjs');

function tracker() {
  const sent = [], timers = [];
  const agent = agentStartup({ send: view => sent.push(view),
    setTimer: (fn, ms) => { const t = { fn, ms, cleared: false }; timers.push(t); return t; }, clearTimer: t => { if (t) t.cleared = true; } });
  const live = () => timers.filter(t => !t.cleared);
  return { agent, sent, timers, live, fire: () => live().at(-1).fn() };
}

test('a first start moves through unpack and check by their real counts, then the Host and the Session', async () => {
  const { agent, sent } = tracker();
  agent.runtime({ state: 'preparing', done: 0, total: 1000 });
  assert.equal(agent.scale, 'first');
  agent.runtime({ state: 'preparing', done: 500, total: 1000 });
  assert.deepEqual(sent.at(-1), { key: 'agent-unpack', at: 0.30 + 0.45 * 0.5, n: 50 });
  agent.runtime({ state: 'preparing', done: 1000, total: 1000, checked: 0, checkTotal: 1000 });
  agent.runtime({ state: 'preparing', done: 1000, total: 1000, checked: 250, checkTotal: 1000 });
  assert.deepEqual(sent.at(-1), { key: 'agent-check', at: 0.75 + 0.13 * 0.25, n: 25 });
  agent.runtime({ state: 'ready', done: 1000, total: 1000 });
  assert.equal(sent.at(-1).key, 'agent-check'); assert.equal(sent.at(-1).at, 0.88); assert.equal(sent.at(-1).n, 99);
  agent.settings('start'); agent.settings('ready');
  assert.deepEqual(sent.at(-1), { key: 'agent-settings', at: 0.90 });
  for (const phase of ['defaultDump', 'mergedDump', 'policyCheck']) agent.hostPhase(phase);
  assert.equal(sent.at(-1).key, 'agent-host');
  agent.hostPhase('hostReady');
  assert.equal(sent.at(-1).key, 'agent-session');
  assert.equal(agent.session('page-loaded'), true);
  assert.equal(agent.session('page-loaded'), false, 'each event counts once');
  assert.equal(agent.session('session-bound'), true);
  assert.equal(agent.session('page-loaded'), false, 'never back');
  assert.equal(agent.session('input-ready'), true);
  assert.deepEqual(await agent.done, { ok: true });
  assert.equal(sent.at(-1).at, 0.99);
  for (let i = 1; i < sent.length; i++) assert.ok(sent[i].at >= sent[i - 1].at, 'the bar never moves back');
  for (const view of sent) assert.ok(KEYS.includes(view.key));
});

test('a normal start keeps the Agent at the end of the bar and takes a reused check as one Host step', async () => {
  const { agent, sent } = tracker();
  agent.runtime({ state: 'preparing', done: 42395, total: 42395 });
  assert.equal(agent.scale, 'normal');
  agent.runtime({ state: 'ready', done: 42395, total: 42395 });
  agent.hostPhase('compositionReused');
  assert.equal(sent.at(-1).key, 'agent-host');
  assert.ok(sent.at(-1).at > SCALES.normal.host[0] && sent.at(-1).at < SCALES.normal.host[1]);
  agent.hostPhase('hostReady');
  for (const event of ['page-loaded', 'session-bound', 'input-ready']) agent.session(event);
  assert.deepEqual(await agent.done, { ok: true });
  assert.equal(sent.at(-1).at, SCALES.normal.session[1]);
});

test('a failure ends the Agent part with a reason the page can name, and nothing moves after it', async () => {
  const { agent, sent } = tracker();
  agent.runtime({ state: 'preparing', done: 10, total: 100 });
  agent.runtime({ state: 'failed', reason: 'disk_full' });
  assert.deepEqual(await agent.done, { ok: false, reason: 'disk_full' });
  assert.equal(sent.at(-1).key, 'agent-failed'); assert.equal(sent.at(-1).reason, 'disk_full');
  const count = sent.length;
  agent.runtime({ state: 'preparing', done: 90, total: 100 }); agent.hostPhase('hostReady'); agent.session('page-loaded');
  assert.equal(sent.length, count);
  const other = tracker();
  other.agent.fail('/Users/someone/secret');
  assert.deepEqual(await other.agent.done, { ok: false, reason: 'harness_start_failed' }, 'an unknown reason is never shown as given');
  assert.ok(REASONS.includes('timeout'));
});

test('every step has a limit: unchanged counts, a silent Host or Session end the part as a timeout', async () => {
  const { agent, live, fire } = tracker();
  agent.runtime({ state: 'preparing', done: 1, total: 100 });
  assert.equal(live().at(-1).ms, LIMITS.idle);
  agent.runtime({ state: 'preparing', done: 1, total: 100 });
  assert.equal(live().length, 1, 'an unchanged count does not restart the limit');
  agent.runtime({ state: 'preparing', done: 2, total: 100 });
  assert.equal(live().length, 1, 'a changed count restarts it');
  fire();
  assert.deepEqual(await agent.done, { ok: false, reason: 'timeout' });
  const host = tracker();
  host.agent.runtime({ state: 'ready', done: 1, total: 1 });
  host.agent.hostPhase('defaultDump');
  assert.equal(host.live().at(-1).ms, LIMITS.host);
  host.agent.hostPhase('hostReady');
  host.agent.dataLineDone();
  assert.equal(host.live().at(-1).ms, LIMITS.session);
  host.fire();
  assert.deepEqual(await host.agent.done, { ok: false, reason: 'timeout' });
});

test('a later Session event stands for the earlier ones Main may have missed', async () => {
  const { agent, sent } = tracker();
  agent.runtime({ state: 'ready', done: 1, total: 1 });
  agent.hostPhase('hostReady');
  assert.equal(agent.session('session-bound'), true);
  assert.equal(agent.session('page-loaded'), false);
  assert.equal(agent.session('input-ready'), true);
  assert.deepEqual(await agent.done, { ok: true });
  assert.equal(sent.at(-1).at, 0.98);
});

test('nothing is timed while the Host cannot start yet: a slow data service is not an Agent timeout', async () => {
  const { agent, live } = tracker();
  agent.runtime({ state: 'preparing', done: 5, total: 5 });
  agent.runtime({ state: 'ready', done: 5, total: 5 });
  assert.equal(live().length, 0, 'ready runtime, data service still starting: no limit runs');
  agent.hostStarting();
  assert.equal(live().at(-1).ms, LIMITS.host);
  agent.hostPhase('hostReady');
  assert.equal(live().length, 0, 'the Session waits for the workbench: no limit runs');
  agent.dataLineDone();
  assert.equal(live().at(-1).ms, LIMITS.session);
});

test('a full check without counts shows as checking and has its own wider limit', () => {
  const { agent, sent, live } = tracker();
  agent.runtime({ state: 'preparing', done: 0, total: 100 });
  agent.runtime({ state: 'preparing', done: 100, total: 100 });
  assert.deepEqual(sent.at(-1), { key: 'agent-check', at: 0.75 });
  assert.equal(live().at(-1).ms, LIMITS.uncounted);
});

test('a data line done with nothing heard from the Agent still has a limit, so entry always comes', async () => {
  const { agent, live, fire } = tracker();
  agent.dataLineDone();
  assert.equal(live().at(-1).ms, LIMITS.host);
  fire();
  assert.deepEqual(await agent.done, { ok: false, reason: 'timeout' });
});

test('a data line done before the runtime is ready: the Host limit starts when the runtime is ready', () => {
  const { agent, live } = tracker();
  agent.runtime({ state: 'preparing', done: 1, total: 10 });
  agent.dataLineDone();
  agent.runtime({ state: 'ready', done: 10, total: 10 });
  assert.equal(live().at(-1).ms, LIMITS.host);
});

test('the settings Host and the case Host each get their own limit', () => {
  const { agent, live } = tracker();
  agent.runtime({ state: 'ready', done: 1, total: 1 });
  agent.settings('start');
  const settingsTimer = live().at(-1);
  assert.equal(settingsTimer.ms, LIMITS.settings);
  agent.settings('ready');
  agent.hostStarting();
  assert.equal(settingsTimer.cleared, true);
  assert.equal(live().at(-1).ms, LIMITS.host);
  assert.notEqual(live().at(-1), settingsTimer);
});

