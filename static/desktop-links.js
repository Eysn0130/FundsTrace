// In the desktop app, the app's own links that open their own window (全案分析 or 版本与许可 with a modifier key or the
// middle button, exports) are handed to Main directly. Popups are refused while a web page is loaded in the built-in
// browser (the opener cannot be told apart), so these must not depend on window.open. Plain clicks the page already
// handles itself (for example 全案分析 shown inside the app) are left alone: this listens after them, in the bubble
// phase, and skips prevented clicks. In a browser this file does nothing.
(function (root) {
  'use strict';
  const pages = root.FundsDesktopPages;
  if (!pages?.open) return;
  const open = event => {
    if (event.defaultPrevented || (event.type === 'click' ? event.button !== 0 : event.button !== 1)) return;
    const link = event.target.closest?.('a[target="_blank"][href]');
    if (!link) return;
    let url;
    try { url = new URL(link.href, root.location.href); } catch { return; }
    if (url.origin !== root.location.origin) return;
    event.preventDefault();
    void pages.open(url.href);
  };
  root.document.addEventListener('click', open);
  root.document.addEventListener('auxclick', open);
})(window);
