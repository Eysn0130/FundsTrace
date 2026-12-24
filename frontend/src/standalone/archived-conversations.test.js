import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const history = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock('../../../static/session-history.js', () => ({
  historyAvailable: () => true, historyRequest: history.request, openTranscript: vi.fn(),
}));
import { mountArchives } from '../../../static/archived-conversations.js';

const row = { caseId: '1', sessionId: 'session-a', title: '合成归档', stamp: 1 };
let dispose, seat;
const show = async answer => {
  history.request.mockResolvedValueOnce(answer);
  dispose = mountArchives(seat);
  await vi.waitFor(() => expect(seat.querySelector('.ft-archive-list').children.length).toBeGreaterThan(0));
  return seat.querySelector('.ft-archive-list');
};
beforeEach(() => {
  document.body.innerHTML = '<select id="caseSelect"><option value="1">合成案</option></select><div id="seat"></div>';
  seat = document.querySelector('#seat');
});
afterEach(() => { dispose(); history.request.mockReset(); });

it('says the archive is empty only when it was read', async () => {
  const list = await show({ items: [] });
  expect(list.textContent).toBe('暂无已归档的会话');
});

it('reports a failure that can be retried when no case could be read', async () => {
  const list = await show({ items: [], incomplete: true });
  expect(list.textContent).toBe('无法读取已归档的会话重试');
  history.request.mockResolvedValueOnce({ items: [row] });
  list.querySelector('button').click();
  await vi.waitFor(() => expect(list.textContent).toContain('合成归档'));
  expect(list.textContent).not.toContain('无法读取');
});

it('keeps what was read and says the rest is missing', async () => {
  const list = await show({ items: [row], incomplete: true });
  expect(list.querySelector('.ft-archive-title').textContent).toBe('合成归档');
  expect(list.querySelector('[role=status]').textContent).toBe('部分历史会话暂时无法读取');
});
