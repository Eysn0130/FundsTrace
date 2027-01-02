(function () {
  'use strict';

  function bind({ viewport, range, left, right, table }) {
    if (!viewport || !range || !left || !right) return;
    let idleTimer = null, active = true;
    const limit = () => Math.max(0, (viewport.scrollWidth || 0) - (viewport.clientWidth || 0));
    const sync = () => {
      if (!active) return;
      const max = limit(), value = Math.max(0, Math.min(max, viewport.scrollLeft || 0));
      range.max = String(max); range.value = String(value); range.disabled = max === 0;
      left.disabled = value <= 0; right.disabled = value >= max;
      range.setAttribute('aria-valuetext', max ? `水平位置 ${Math.round(value)} / ${Math.round(max)}` : '全部列已显示');
      range.style.setProperty?.('--flow-scroll-progress', `${max ? value / max * 100 : 0}%`);
    };
    const move = value => { if (!active) return; viewport.scrollLeft = Math.max(0, Math.min(limit(), Number(value) || 0)); sync(); };
    const page = () => Math.max(32, Math.round((viewport.clientWidth || 0) * .7));
    const scroll = () => {
      if (!active) return;
      sync(); viewport.classList.add('is-scrolling'); clearTimeout(idleTimer);
      idleTimer = setTimeout(() => viewport.classList.remove('is-scrolling'), 800);
    };
    const key = event => {
      const max = limit(), value = viewport.scrollLeft || 0;
      const next = {ArrowLeft:value-24,ArrowRight:value+24,PageUp:value-page(),PageDown:value+page(),Home:0,End:max}[event.key];
      if (next === undefined) return;
      event.preventDefault(); move(next);
    };
    const input = () => move(range.value), moveLeft = () => move((viewport.scrollLeft || 0) - page()), moveRight = () => move((viewport.scrollLeft || 0) + page());
    range.oninput = input;
    range.addEventListener('keydown', key);
    left.onclick = moveLeft; right.onclick = moveRight;
    viewport.addEventListener('scroll', scroll, {passive:true});
    window.addEventListener('resize', sync);
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(sync) : null;
    observer?.observe(viewport); if (table) observer?.observe(table);
    const destroy = () => {
      if (!active) return;
      active = false;
      clearTimeout(idleTimer); observer?.disconnect();
      viewport.removeEventListener('scroll', scroll); window.removeEventListener('resize', sync);
      range.removeEventListener('keydown', key);
      if (range.oninput === input) range.oninput = null;
      if (left.onclick === moveLeft) left.onclick = null;
      if (right.onclick === moveRight) right.onclick = null;
      viewport.classList.remove('is-scrolling');
    };
    sync();
    return { sync, destroy };
  }

  // A read-only overview shares the live table's structure and controls.
  // It never moves the sidebar, copies canvas actions or reuses their IDs.
  function overview(label) {
    function frame(selector) {
      const view = document.querySelector(selector).cloneNode(false);
      for (const attr of [...view.attributes]) if (attr.name !== 'class') view.removeAttribute(attr.name);
      return view;
    }
    const box = frame('#flowOverview .flow-overview-box');
    const body = frame('#flowOverviewContent'), viewport = frame('#flowTableScroll');
    const table = frame('#flowTable'), bar = frame('#flowHorizontalScroll');
    const button = (name, src) => {
      const node = document.createElement('button');
      node.type = 'button'; node.className = 'btn small';
      node.setAttribute('aria-label', name);
      const icon = document.createElement('img');
      icon.className = 'ui-icon'; icon.alt = ''; icon.src = '/static/ui-icons/' + src + '.svg';
      node.append(icon); return node;
    };
    const left = button('表格向左滚动', 'chevron-left'), right = button('表格向右滚动', 'chevron-right');
    const range = document.createElement('input');
    range.type = 'range'; range.min = '0'; range.value = '0'; range.step = '1';
    range.setAttribute('aria-label', '原表水平位置');
    viewport.tabIndex = 0;
    viewport.setAttribute('role', 'region'); viewport.setAttribute('aria-label', label);
    table.setAttribute('aria-label', label);
    viewport.append(table); bar.append(left, range, right); body.append(viewport, bar);
    return {box, body, viewport, table, bar,
      connect: () => bind({viewport, range, left, right, table})};
  }

  window.FundsTableScroll = { bind, overview };
})();
