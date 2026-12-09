import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, within } from '@testing-library/react';

const source = readFileSync(resolve(process.cwd(), '../static/appearance.js'), 'utf8');
const defaults = { version: 1, theme: 'dark', accent: 'blue', translucency: false };
const setting = overrides => ({ ...defaults, ...overrides });
let channels, media, mediaListeners;
function load(target = window) { new Function('window', source)(target); return target.FundsAppearance; }
beforeEach(() => {
  document.body.innerHTML = ''; window.localStorage.clear(); delete window.FundsAppearance; delete window.FundsPreferences; delete window.FundsDesktopPreferences; delete window.FundsDesktopUpdates;
  channels = []; mediaListeners = [];
  media = { matches: false, addEventListener: vi.fn((_name, listener) => mediaListeners.push(listener)), removeEventListener: vi.fn() };
  vi.stubGlobal('matchMedia', vi.fn(() => media));
  vi.stubGlobal('BroadcastChannel', class { constructor() { channels.push(this); this.postMessage = vi.fn(); this.close = vi.fn(); } });
});
afterEach(() => {
  window.dispatchEvent(new Event('pagehide')); document.body.innerHTML = ''; delete window.FundsAppearance; delete window.FundsPreferences; delete window.FundsDesktopPreferences; delete window.FundsDesktopUpdates;
  vi.unstubAllGlobals(); vi.restoreAllMocks();
});

describe('application appearance preferences', () => {
  it('uses dark defaults and rejects invalid versions, enums, flags and extra keys', () => {
    window.localStorage.setItem('fund_appearance', JSON.stringify({ ...defaults, caseId: 'not-an-appearance-field' }));
    const api = load(); expect(api.get()).toEqual(defaults); expect(document.documentElement.dataset.ftTheme).toBe('dark');
    for (const invalid of [setting({ version: 2 }), setting({ theme: 'unknown' }), setting({ accent: '#fff' }), setting({ translucency: 'true' }), { ...defaults, caseId: '1' }]) expect(() => api.apply(invalid)).toThrow(/外观设置格式无效/);
    const returned = api.get(); returned.theme = 'light'; expect(api.get().theme).toBe('dark');
  });

  it('applies appearance choices immediately to storage and owned iframes and keeps them after Escape', () => {
    const stored = setting({ theme: 'light', accent: 'teal', translucency: true });
    window.localStorage.setItem('fund_appearance', JSON.stringify(stored));
    const frame = document.createElement('iframe'); document.body.append(frame);
    const post = vi.spyOn(frame.contentWindow, 'postMessage').mockImplementation(() => {});
    const api = load(); api.openSettings();
    fireEvent.click(screen.getByLabelText('深色')); fireEvent.click(screen.getByLabelText('玫红'));
    const wanted = { ...stored, theme: 'dark', accent: 'rose' };
    expect(api.get()).toEqual(wanted);
    expect(JSON.parse(window.localStorage.getItem('fund_appearance'))).toEqual(wanted);
    expect(post).toHaveBeenLastCalledWith({ channel: 'fundstrace:appearance', version: 1, type: 'state', preference: wanted, preview: false }, window.location.origin);
    fireEvent(screen.getByRole('dialog', { name: '设置' }), new Event('cancel', { cancelable: true }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.documentElement.dataset.ftTheme).toBe('dark'); expect(document.documentElement.dataset.ftAccent).toBe('rose');
  });

  it('broadcasts each committed change while the settings remain open', () => {
    const api = load(); api.openSettings();
    const received = [];
    channels[0].postMessage.mockImplementation(message => {
      expect(JSON.parse(window.localStorage.getItem('fund_appearance'))).toEqual(message.preference);
      received.push(message.preference);
    });
    fireEvent.click(screen.getByLabelText('浅色')); fireEvent.click(screen.getByLabelText('琥珀')); fireEvent.click(screen.getByRole('switch', { name: '半透明材质' }));
    expect(received).toEqual([setting({ theme: 'light' }), setting({ theme: 'light', accent: 'amber' }), setting({ theme: 'light', accent: 'amber', translucency: true })]);
    expect(api.get()).toEqual(received[2]); expect(screen.queryByRole('button', { name: '保存' })).toBeNull(); expect(screen.getByRole('dialog')).toBeTruthy();
  });

  it('restores default appearance immediately and hides the reset action when already at defaults', () => {
    window.localStorage.setItem('fund_appearance', JSON.stringify(setting({ theme: 'light', accent: 'violet', translucency: true })));
    const api = load(); api.openSettings(); fireEvent.click(screen.getByRole('button', { name: '恢复默认外观' }));
    expect(api.get()).toEqual(defaults); expect(JSON.parse(window.localStorage.getItem('fund_appearance'))).toEqual(defaults);
    expect(screen.queryByRole('button', { name: '恢复默认外观' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '关闭设置' })); expect(document.documentElement.dataset.ftTheme).toBe('dark');
  });

  it('rolls a failed change back to the last committed appearance and permits retry', () => {
    const setItem = vi.fn().mockImplementationOnce(() => { throw new Error('synthetic persistence failure'); }).mockReturnValue(true);
    window.FundsPreferences = { getItem: () => null, setItem, subscribe: () => () => {} };
    const api = load(); api.openSettings(); fireEvent.click(screen.getByLabelText('浅色'));
    expect(screen.getByText(/外观更改失败/)).toBeTruthy(); expect(api.get()).toEqual(defaults);
    expect(document.documentElement.dataset.ftTheme).toBe('dark'); expect(channels[0].postMessage).not.toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText('浅色')); expect(api.get().theme).toBe('light');
    expect(channels[0].postMessage).toHaveBeenCalledOnce();
  });

  it('does not report a failed save when persistence succeeds but an optional broadcast peer is unavailable', () => {
    const api = load(); channels[0].postMessage.mockImplementation(() => { throw new Error('synthetic closed channel'); });
    expect(() => api.save(setting({ theme: 'light' }))).not.toThrow();
    expect(api.get().theme).toBe('light'); expect(JSON.parse(window.localStorage.getItem('fund_appearance')).theme).toBe('light');
  });

  it('uses Main preference aliases and receives only validated appearance notifications', () => {
    let listener, stored = JSON.stringify(defaults); const setItem = vi.fn((_key, value) => { stored = value; }); window.FundsDesktopPreferences = { getItem: () => stored, setItem, subscribe: callback => { listener = callback; return () => {}; } };
    const api = load(); api.save(setting({ accent: 'teal' })); expect(setItem).toHaveBeenCalledExactlyOnceWith('fund_appearance', JSON.stringify(setting({ accent: 'teal' })));
    listener({ key: 'fund_case', value: '2' }); expect(api.get().accent).toBe('teal');
    stored = JSON.stringify(setting({ theme: 'light', accent: 'rose' }));
    listener({ key: 'fund_appearance', value: JSON.stringify(defaults) }); expect(document.documentElement.dataset.ftTheme).toBe('light');
    stored = JSON.stringify({ ...defaults, token: 'rejected' });
    listener({ key: 'fund_appearance', value: stored }); expect(api.get().accent).toBe('rose');
  });

  it('keeps the current preview when a peer saves, then cancels to the latest committed preference', () => {
    const api = load(); api.preview(setting({ accent: 'rose' }));
    window.localStorage.setItem('fund_appearance', JSON.stringify(setting({ theme: 'light', accent: 'teal' })));
    channels[0].onmessage({ data: { channel: 'fundstrace:appearance', version: 1, type: 'saved', preference: setting({ theme: 'light', accent: 'teal' }) } });
    expect(document.documentElement.dataset.ftAccent).toBe('rose'); expect(api.get().accent).toBe('teal');
    api.cancelPreview(); expect(document.documentElement.dataset.ftTheme).toBe('light'); expect(document.documentElement.dataset.ftAccent).toBe('teal');
  });

  it('sends only the selected field through Main and renders the merged preference', () => {
    const merged = setting({ theme: 'light', accent: 'amber' });
    const changeAppearance = vi.fn(() => JSON.stringify(merged));
    window.FundsDesktopPreferences = { getItem: () => null, changeAppearance };
    const api = load(); api.openSettings();
    fireEvent.click(screen.getByLabelText('琥珀'));
    expect(changeAppearance).toHaveBeenCalledExactlyOnceWith({ accent: 'amber' });
    expect(api.get()).toEqual(merged);
    expect(screen.getByLabelText('浅色').checked).toBe(true);
  });

  it('merges queued browser changes with the latest store and ignores stale notifications', async () => {
    const writes = [];
    vi.stubGlobal('navigator', Object.create(window.navigator, { locks: { value: {
      request: (_name, action) => new Promise(resolve => writes.push(() => resolve(action()))),
    } } }));
    const api = load(); api.openSettings();
    fireEvent.click(screen.getByLabelText('浅色'));
    fireEvent.click(screen.getByLabelText('玫红'));
    expect(document.documentElement.dataset.ftTheme).toBe('light');
    expect(document.documentElement.dataset.ftAccent).toBe('rose');
    expect(api.get()).toEqual(defaults);
    // The other tab's successful write arrives ahead of our two lock callbacks.
    window.localStorage.setItem('fund_appearance', JSON.stringify(setting({ translucency: true })));
    fireEvent.click(screen.getByRole('button', { name: '关闭设置' }));
    writes[0](); writes[1]();
    const final = setting({ theme: 'light', accent: 'rose', translucency: true });
    expect(JSON.parse(window.localStorage.getItem('fund_appearance'))).toEqual(final);
    channels[0].onmessage({ data: { channel: 'fundstrace:appearance', version: 1, type: 'saved', preference: defaults } });
    expect(api.get()).toEqual(final);
  });

  it('resolves system changes without overwriting the saved system preference', () => {
    const api = load(); api.save(setting({ theme: 'system' })); expect(document.documentElement.dataset.ftTheme).toBe('dark');
    media.matches = true; mediaListeners.forEach(listener => listener());
    expect(document.documentElement.dataset.ftTheme).toBe('light'); expect(api.get().theme).toBe('system');
    expect(JSON.parse(window.localStorage.getItem('fund_appearance')).theme).toBe('system'); expect(channels[0].postMessage).toHaveBeenCalledOnce();
  });

  it('accepts parent state only from the exact parent and origin in an iframe', () => {
    const listeners = new Map(), parent = { postMessage: vi.fn() }, childDocument = document.implementation.createHTMLDocument('synthetic child');
    const child = { document: childDocument, parent, location: { origin: window.location.origin }, localStorage: { getItem: () => null }, CustomEvent: window.CustomEvent, dispatchEvent: vi.fn(), addEventListener: (name, listener) => listeners.set(name, listener), removeEventListener: vi.fn(), matchMedia: () => media };
    const api = load(child); const state = { channel: 'fundstrace:appearance', version: 1, type: 'state', preference: setting({ theme: 'light', accent: 'teal' }), preview: true };
    listeners.get('message')({ origin: 'https://unrelated.example', source: parent, data: state }); listeners.get('message')({ origin: window.location.origin, source: {}, data: state });
    expect(childDocument.documentElement.dataset.ftTheme).toBe('dark');
    listeners.get('message')({ origin: window.location.origin, source: parent, data: state }); expect(childDocument.documentElement.dataset.ftTheme).toBe('light'); expect(api.get()).toEqual(defaults);
    listeners.get('message')({ origin: window.location.origin, source: parent, data: { ...state, preview: false } }); expect(api.get().accent).toBe('teal');
    expect(() => api.save(defaults)).toThrow(/主窗口设置保存/);
  });

  it('responds to ready messages only from an iframe owned by this document', () => {
    const frame = document.createElement('iframe'); document.body.append(frame); const post = vi.spyOn(frame.contentWindow, 'postMessage').mockImplementation(() => {}); load(); post.mockClear();
    const data = { channel: 'fundstrace:appearance', version: 1, type: 'ready' };
    window.dispatchEvent(new MessageEvent('message', { origin: window.location.origin, source: window, data })); expect(post).not.toHaveBeenCalled();
    window.dispatchEvent(new MessageEvent('message', { origin: window.location.origin, source: frame.contentWindow, data })); expect(post).toHaveBeenCalledOnce();
  });

  it('uses real workspace navigation and keeps the new appearance after leaving settings', () => {
    const navigation = document.createElement('button'); navigation.dataset.navPage = 'cases'; const clicked = vi.fn(); navigation.onclick = clicked; document.body.append(navigation);
    const api = load(); api.openSettings(); fireEvent.click(screen.getByLabelText('浅色')); fireEvent.click(screen.getByRole('tab', { name: '工作区' }));
    const panel = screen.getByRole('tabpanel', { name: '工作区' }); fireEvent.click(within(panel).getAllByRole('button', { name: '打开' })[0]);
    expect(clicked).toHaveBeenCalledOnce(); expect(document.documentElement.dataset.ftTheme).toBe('light'); expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('supports keyboard movement between setting tabs with labelled panels', () => {
    load().openSettings(); const appearance = screen.getByRole('tab', { name: '外观' });
    fireEvent.keyDown(appearance, { key: 'ArrowDown' });
    const workspace = screen.getByRole('tab', { name: '工作区' });
    expect(workspace.getAttribute('aria-selected')).toBe('true'); expect(document.activeElement).toBe(workspace);
    expect(screen.getByRole('tabpanel', { name: '工作区' })).toBeTruthy();
  });

  it('reads update state without initiating a check and invokes check only on user action', async () => {
    const check = vi.fn(async () => ({ phase: 'current', currentVersion: '0.1.9' })); window.FundsDesktopUpdates = { state: async () => ({ phase: 'idle', currentVersion: '0.1.9' }), check, subscribe: () => () => {} };
    load().openSettings(); fireEvent.click(screen.getByRole('tab', { name: '关于与更新' })); await screen.findByText('可检查桌面更新。');
    expect(check).not.toHaveBeenCalled(); fireEvent.click(screen.getByRole('button', { name: '检查更新' })); await screen.findByText('当前已是最新版本。'); expect(check).toHaveBeenCalledOnce();
  });

  it('restores update checking after a timeout and starts a fresh check on retry', async () => {
    let listener, finishFirstCheck, finishRetry;
    const firstCheck = new Promise(resolve => { finishFirstCheck = resolve; });
    const retry = new Promise(resolve => { finishRetry = resolve; });
    const checking = { phase: 'checking', currentVersion: '0.1.9' };
    const timeout = { phase: 'error', currentVersion: '0.1.9', errorCode: 'ERR_UPDATER_CHECK_TIMEOUT' };
    const available = { phase: 'available', currentVersion: '0.1.9', version: '0.1.10' };
    const check = vi.fn()
      .mockImplementationOnce(() => { listener(checking); return firstCheck; })
      .mockImplementationOnce(() => { listener(checking); return retry; });
    window.FundsDesktopUpdates = {
      state: async () => ({ phase: 'idle', currentVersion: '0.1.9' }), check,
      subscribe: callback => { listener = callback; return () => {}; },
    };
    load().openSettings('about'); await screen.findByText('可检查桌面更新。');
    fireEvent.click(screen.getByRole('button', { name: '检查更新' }));
    expect(check).toHaveBeenCalledOnce(); expect(screen.getByText('正在检查更新…')).toBeTruthy();
    expect(screen.getByRole('button', { name: '检查更新' }).disabled).toBe(true);

    listener(timeout);
    expect(screen.getByText('更新未完成，可重试检查。')).toBeTruthy();
    expect(screen.getByRole('button', { name: '检查更新' }).disabled).toBe(false);
    // The controller's deadline settles the first bridge call before a retry starts.
    finishFirstCheck(timeout); await firstCheck;
    fireEvent.click(screen.getByRole('button', { name: '检查更新' }));
    expect(check).toHaveBeenCalledTimes(2); expect(screen.getByText('正在检查更新…')).toBeTruthy();
    expect(screen.getByRole('button', { name: '检查更新' }).disabled).toBe(true);
    listener(available); finishRetry(available); await retry;
    expect(screen.getByText('有可用更新。')).toBeTruthy();
    expect(screen.getByRole('button', { name: '下载更新' }).disabled).toBe(false);
  });

  it('opens the about and update tab directly for the rail update entry without checking automatically', async () => {
    const state = vi.fn(async () => ({ phase: 'idle', currentVersion: '0.1.9' })), check = vi.fn();
    window.FundsDesktopUpdates = { state, check, subscribe: () => () => {} };
    load().openSettings('about');
    expect(screen.getByRole('tab', { name: '关于与更新' }).getAttribute('aria-selected')).toBe('true');
    expect(screen.getByRole('tabpanel', { name: '关于与更新' })).toBeTruthy();
    expect(screen.queryByRole('tabpanel', { name: '外观' })).toBeNull();
    await screen.findByText('可检查桌面更新。');
    expect(state).toHaveBeenCalledOnce(); expect(check).not.toHaveBeenCalled();
  });

  it('refreshes after a back-forward cache restore and cleans up on the final pagehide', () => {
    let stored = null;
    const unsubscribe = vi.fn(); window.FundsPreferences = { getItem: () => stored, setItem: vi.fn(), subscribe: () => unsubscribe }; const api = load();
    window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true }));
    expect(unsubscribe).not.toHaveBeenCalled(); expect(channels[0].close).not.toHaveBeenCalled();
    stored = JSON.stringify(setting({ accent: 'amber' }));
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));
    expect(api.get().accent).toBe('amber');
    window.dispatchEvent(new Event('pagehide')); expect(unsubscribe).toHaveBeenCalledOnce(); expect(channels[0].close).toHaveBeenCalledOnce();
  });
});
