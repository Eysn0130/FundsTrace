// Shared by Web and installed Electron acceptance. The argument is the official Harness Frame.
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {access, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {verifyWorkRow} from './work-icons.mjs';

async function until(check, failure) {
  const deadline = Date.now() + 25_000;
  while (Date.now() < deadline) {
    const found = await check();
    if (found) return found;
    await delay(75);
  }
  throw Error(failure);
}

async function exists(file) {
  try {
    await access(file);
    return true;
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    return false;
  }
}

/** Read the official Session journal using the page's normal authenticated transport. */
async function readJournal(frame, sessionId, input) {
  return frame.evaluate(async ({sessionId, input}) => {
    const method = 'session/page';
    const response = await fetch('api/' + method, {
      method: 'POST',
      headers: {'content-type': 'application/json'},
      body: JSON.stringify({
        type: 'client-request', rpcId: crypto.randomUUID(), method,
        payload: {args: {request: {address: {kind: 'session', sessionId}, maxMessages: 12}}},
      }),
    });
    if (!response.ok) throw Error('Session journal HTTP ' + response.status);
    const {result} = await response.json();
    if (!result.ok) throw Error('Session journal rejected the read: ' + result.error.code);
    const events = result.value.records.filter(record => record.type === 'event').map(record => record.event);
    const todo = events.find(event => event.type === 'todo/write'
      && event.data.todos.some(row => row.content === 'todo-' + input && row.status === 'completed'));
    const final = events.find(event => event.type === 'assistant/message'
      && event.data.message.content.some(block => block.type === 'text' && block.text === 'complete-' + input));
    const end = events.find(event => event.type === 'turn/end' && event.data.turn === final?.data.turn
      && event.seq > final.seq && event.data.reason.kind === 'completed');
    return todo && final && end ? {todoSeq: todo.seq, assistantSeq: final.seq, completedSeq: end.seq} : null;
  }, {sessionId, input});
}

export async function verifyHarnessFlow(frame, gateDir) {
  const input = 'FT164-' + randomBytes(6).toString('hex');
  const opening = 'opening-' + input;
  const final = 'complete-' + input;
  const callId = 'todo-' + input;
  // The official composer is used as is (the panel keeps only the case/canvas row above it).
  const composer = frame.locator('[data-conversation-variant=main] [data-composer-input]').first();
  const transcript = frame.locator('[data-conversation-region="chat"]').first();
  const notice = frame.getByRole('button', {name: /^(Continue|继续)$/u});
  await until(async () => {
    if (await notice.isVisible()) {
      await notice.click();
      await notice.waitFor({state: 'hidden'});
    }
    return composer.isVisible();
  }, 'The selected workspace did not show the composer');


  const mounted = await frame.evaluate(() => ({
    stockSidebar: globalThis.__DSH_BOOT__.entries.some(row => row.id === '@deepseek-ai/dsh-client-ui-sidebar'),
    sidebar: document.querySelector('[data-slot="sidebar"]')?.dataset.plugin,
    urlHasPayload: Boolean(location.search || location.hash),
  }));
  assert.equal(mounted.stockSidebar, false);
  assert.equal(mounted.sidebar, '@fundstrace/embed');
  assert.equal(mounted.urlHasPayload, false);
  await composer.click();
  await composer.pressSequentially(input, {delay: 15});
  assert.equal((await composer.innerText()).trim(), input);
  await composer.press('Enter');

  const seen = async marker => (await transcript.innerText()).includes(marker);
  const openFile = join(gateDir, input + '.stream-open');
  await until(() => seen(opening), 'The first streaming delta did not render');
  assert.ok(await exists(openFile));
  assert.equal(await seen('suffix-' + input), false);
  assert.equal(await seen(final), false);
  await writeFile(openFile + '.release', '', {flag: 'wx'});

  const toolFile = join(gateDir, input + '.tool-result');
  await until(() => exists(toolFile), 'The model did not receive the successful production tool result');
  const card = frame.locator('[data-chat-call-id="' + callId + '"] [data-tool="todo_write"][data-state="ok"]');
  await card.waitFor({state: 'visible'});
  assert.ok(await seen('suffix-' + input));
  assert.equal(await seen(final), false);
  await writeFile(toolFile + '.release', '', {flag: 'wx'});

  await until(() => seen(final), 'The completed assistant message did not render');
  const sessionId = await transcript.getAttribute('data-conversation-session');
  assert.ok(sessionId);
  const journal = await until(() => readJournal(frame, sessionId, input), 'The Session journal lacked a completed turn');
  assert.ok(journal.todoSeq < journal.assistantSeq && journal.assistantSeq < journal.completedSeq);
  assert.equal((await composer.innerText()).trim(), '');
  return {mounted, sessionId, input, intermediate: opening, tool: 'todo_write', callId, toolState: 'ok', final, journal};
}

/** The command disclosure stays in Chat, even for a Session last viewed in Trajectory. */
export async function verifyNoTrajectory(frame) {
  const input = 'FT-BASH-' + randomBytes(6).toString('hex');
  const composer = frame.locator('[data-conversation-variant=main] [data-composer-input]').first();
  const chat = frame.locator('[data-conversation-region=chat]').first();
  await composer.click();
  await composer.pressSequentially(input);
  await composer.press('Enter');
  const answer = chat.getByText('complete-' + input, {exact: true});
  await answer.waitFor({state: 'visible'});
  const turn = chat.locator('[data-turn-process]').last();
  if (await turn.isEnabled()) {
    if (await turn.getAttribute('aria-expanded') === 'true') await turn.click();
    await turn.click();
  }
  const turnNumber = await turn.getAttribute('data-turn-process');
  const groups = chat.locator('[data-step-process][data-chat-turn="' + turnNumber + '"] button[data-process-activity][aria-expanded=false]');
  for (const group of await groups.all()) if (await group.isVisible()) await group.click();
  const card = chat.locator('[data-chat-call-id="' + input + '"] [data-sample="bash"][data-state="ok"]');
  const disclosure = card.locator('[data-disclosure-row]');
  await verifyWorkRow(disclosure, 'command');
  if (await disclosure.getAttribute('aria-expanded') === 'false') await disclosure.click();
  await card.getByText('synthetic-command-output', {exact: true}).waitFor({state: 'visible'});
  const layout = await card.evaluate(node => {
    const group = node.closest('[data-step-process]');
    const body = group.querySelector('[data-step-process-body]');
    const row = node.querySelector('[data-disclosure-row]');
    const terminal = node.querySelector('[data-terminal]');
    const arrow = group.querySelector('[data-process-activity] [data-ft-work="arrow"]');
    const rect = arrow.getBoundingClientRect();
    return {
      guideWidth: getComputedStyle(body).borderInlineStartWidth,
      centerOffset: Math.abs(body.getBoundingClientRect().left + .5 - rect.left - rect.width / 2),
      groupArrow: getComputedStyle(arrow).opacity,
      detailLine: getComputedStyle(row.parentElement.parentElement, '::before').content,
      edgeOffset: Math.abs(row.getBoundingClientRect().left - terminal.getBoundingClientRect().left),
    };
  });
  assert.equal(layout.guideWidth, '1px');
  assert.ok(layout.centerOffset <= 1, 'one outer guide is centered under the group toggle');
  assert.equal(layout.groupArrow, '1');
  assert.equal(layout.detailLine, 'none');
  assert.ok(layout.edgeOffset <= 1, 'the output aligns with the tool row');
  await card.locator('[data-terminal-banner] [data-ft-work="done"] use[href="#ft-work-check"]').waitFor({state:'visible'});
  await card.hover();
  assert.equal(await card.getByRole('button', {name: /^(查看|Inspect)$/u}).count(), 0, 'command output offers a trajectory jump');
  assert.equal(await frame.evaluate(() => window.__DSH_BOOT__.entries.some(e => e.id === '@deepseek-ai/dsh-client-ui-trajectory')), false);
  const sessionId = await chat.getAttribute('data-conversation-session');
  assert.ok(sessionId);
  await frame.evaluate(({sessionId, callId}) => {
    const key = 'dsh.conversation.' + sessionId, stored = JSON.parse(localStorage.getItem(key) || '{}');
    localStorage.setItem(key, JSON.stringify({...stored, view: 'trajectory', viewRequest: {view: 'trajectory', focus: {kind: 'tool-call', callId}}}));
  }, {sessionId, callId: input});
  await Promise.all([
    frame.waitForNavigation({waitUntil: 'domcontentloaded'}),
    frame.evaluate(() => { setTimeout(() => location.reload(), 0); }),
  ]);
  await answer.waitFor({state: 'visible'});
  assert.equal(await chat.getAttribute('data-conversation-session'), sessionId);
  await disclosure.locator('[data-ft-work="action"][data-ft-glyph="command"]').waitFor({state:'attached'});
  // The reloaded frame must still update both the D rows and the output card.
  const firstTheme = await frame.evaluate(() => document.documentElement.dataset.ftTheme);
  for (const theme of [firstTheme === 'light' ? 'dark' : 'light', firstTheme]) {
    await frame.page().evaluate(value => window.FundsAppearance.save({...window.FundsAppearance.get(), theme:value}), theme);
    await frame.waitForFunction(value => document.documentElement.dataset.ftTheme === value
      && document.documentElement.style.colorScheme === value, theme, {timeout: 5000});
  }
  await composer.waitFor({state: 'visible'});
}
