// The rail is on screen before the workbench scripts below it have loaded. A page chosen on it meanwhile is kept
// here and opened by app-navigation.js once it is ready, in place of the page the address asked for.
window.FundsEarlyNavigation = (() => {
  let page = null;
  const keep = event => { const item = event.target?.closest?.('#appRail [data-nav-page]'); if (item) page = item.dataset.navPage; };
  document.addEventListener('click', keep, true);
  return Object.freeze({ take() { document.removeEventListener('click', keep, true); const chosen = page; page = null; return chosen; } });
})();
