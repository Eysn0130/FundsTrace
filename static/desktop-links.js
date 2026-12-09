// In the desktop app, the app's own links that open their own window (全案分析, 版本与许可, exports) are handed to
// Main directly. Popups are refused while a web page is loaded in the built-in browser (the opener cannot be told
// apart), so these must not depend on window.open. In a browser this file does nothing.
(function (root) {
  'use strict';
  const pages = root.FundsDesktopPages;
  if (!pages?.open) return;
  root.document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest?.('a[target="_blank"][href]');
    if (!link) return;
    let url;
    try { url = new URL(link.href, root.location.href); } catch { return; }
    if (url.origin !== root.location.origin) return;
    event.preventDefault();
    void pages.open(url.href);
  }, true);
})(window);
