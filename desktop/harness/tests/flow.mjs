// Shared by Web and installed Electron acceptance. The argument is the official Harness Frame.
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {access, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';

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
