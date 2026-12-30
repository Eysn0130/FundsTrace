/* The source sheet is a second, read-only view of the overview grid. It
 * has no tracking checkboxes and never reorders or scrolls the live sidebar. */
(() => {
  'use strict';
  const rowHeight = 30;
  const cellKinds = Object.freeze({formula:'原表公式', saved:'公式的留存结果',
    unavailable:'原表公式未提供结果', error:'原表错误值'});
  const cellLabel = state => Object.hasOwn(cellKinds, state) ? cellKinds[state] : '';
  const count = n => n.toLocaleString('en-US');
  const icon = name => '<img class="ui-icon" alt="" src="/static/ui-icons/' + name + '.svg">';
  const button = (name, title, asset) => '<button class="btn small icon-button" type="button" data-do="' +
    name + '" aria-label="' + title + '" title="' + title + '">' + icon(asset) + '</button>';
  const isNumber = n => Number.isSafeInteger(n) && n >= 0;
  const strings = cells => Array.isArray(cells) && cells.length <= 256 && cells.every(v => typeof v === 'string');

  function frame() {
    const dialog = document.createElement('dialog');
    dialog.className = 'flow-original flow-overview';
    dialog.setAttribute('aria-labelledby', 'originalTitle');
    const grid = window.FundsTableScroll.overview('原始表格');
    const {box, body, table, viewport} = grid;
    viewport.classList.add('original-sheet-scroll');
    table.classList.add('original-grid');
    table.innerHTML = '<colgroup></colgroup><thead></thead><tbody></tbody>';
    box.innerHTML = '<header class="modal-head"><h2 id="originalTitle">原表核对</h2>' +
      '<span class="sheet-count"></span><div class="sheet-sources" hidden>' +
      button('prev','上一来源','chevron-left') + '<span></span>' + button('next','下一来源','chevron-right') +
      '</div><div class="sheet-search">' + icon('search') +
      '<input type="text" aria-label="查找原表" placeholder="查找原表" maxlength="256" autocomplete="off" spellcheck="false">' +
      '<span role="status"></span>' + button('up','上一个匹配项','chevron-up') +
      button('down','下一个匹配项','chevron-down') + '</div>' +
      button('close','关闭','x') + '</header>';
    const foot = document.createElement('footer');
    foot.innerHTML = '<div class="original-place"></div><button type="button" class="btn small source-file" hidden>' +
      icon('external-open') + '<span>打开文件</span></button><span class="file-alert" role="status"></span>' +
      '<button type="button" class="btn small jump-original">' + icon('target') + '<span></span></button>';
    const message = document.createElement('div');
    message.className = 'sheet-message';
    message.innerHTML = '<span role="status"></span><button type="button" class="btn small" hidden>重试</button>';
    const detail = document.createElement('aside');
    detail.className = 'sheet-value flow-value-popover';
    detail.setAttribute('popover','auto');
    detail.innerHTML = '<strong hidden></strong><pre></pre>';
    body.append(message);
    box.append(body, foot, detail);
    dialog.append(box);
    return {...grid, dialog, message, detail, foot};
  }

  // Keep each region's heading above its own physical rows. The first
  // registered header remains available even when it is outside the window.
  function syncHeaders(grid, data) {
    const {table, viewport} = grid;
    const rank = Math.floor((viewport.scrollTop+1) / rowHeight);
    const bands = data.sections || [];
    const region = bands.findLast(b => b.start <= rank) || bands[0] || data;
    if (region === grid.section) return;
    grid.section = region;
    const row = table.tHead.rows[0];
    if (!row) return;
    for (let i=0; i<data.widths.length; i++) {
      const th = row.cells[i+1], label = region.headers[i] || '';
      th.textContent = label; th.title = label;
      if (/[\r\n]/.test(label)) {
        const value = document.createElement('span');
        value.className = 'sheet-multiline'; value.textContent = label; th.replaceChildren(value);
      }
      th.removeAttribute('aria-label'); th.removeAttribute('aria-sort');
      if (!label) th.setAttribute('aria-label','空表头');
      if (i === region.column) {
        th.setAttribute('aria-sort',data.mixed ? 'other' : 'ascending');
        th.title = label + (data.mixed ? ' · 有时区和未标时区的时间分组升序' : ' · 时间升序');
        th.insertAdjacentHTML('beforeend',icon('chevron-up'));
      }
      th.classList.toggle('sheet-hit', Boolean(data.match?.header && i === data.match.column &&
        (region === data || region.start === data.match.rank)));
    }
  }

  // With a fixed visual row height, even 1,048,576 lines fit within Chromium's
  // scroll range. Two non-interactive spacers reserve the unrendered area.
  function renderGrid(grid, data, rowNumber, reveal) {
    const {table, viewport, detail} = grid;
    if (detail.matches(':popover-open')) detail.hidePopover();
    const dimension = JSON.stringify(data.widths);
    const columns = data.widths.length;
    if (dimension !== grid.dimension) {
      grid.dimension = dimension;
      const cols = table.firstElementChild;
      cols.replaceChildren();
      const labels = document.createElement('tr');
      const sizes = [Math.max(50, String(data.count + 1).length * 8 + 18)];
      for (let i = 0; i < columns; i++) {
        const head = data.headers[i] || '';
        const textWidth = grid.textMeasure.measureText(head).width;
        // Use the rendered script and digit widths, including the target.
        const sample = [...data.rows.slice(0,12),data.rows[data.center-data.offset]];
        const bound = Math.max(...sample.map(row =>
          grid.textMeasure.measureText((row.values[i] || '').slice(0,64)).width));
        const width = Math.max(78, textWidth + (i === data.column ? 38 : 20),
          bound + 22, data.widths[i] * 7.05 + 20);
        sizes.push(Math.min(360, Math.ceil(width)));
      }
      for (const [idx, width] of sizes.entries()) {
        const col = document.createElement('col');
        col.style.width = width + 'px'; cols.append(col);
        const th = document.createElement('th');
        if (idx) th.scope = 'col';
        if (!idx) th.setAttribute('aria-label','原始行号');
        labels.append(th);
      }
      table.style.width = sizes.reduce((a,b)=>a+b,0) + 'px';
      table.tHead.replaceChildren(labels);
      table.setAttribute('aria-rowcount', String(data.count + 1));
    }
    const fragment = document.createDocumentFragment();
    function gap(size) {
      if (!size) return;
      const row = document.createElement('tr');
      row.className = 'sheet-space'; row.setAttribute('aria-hidden','true');
      const cell = row.insertCell(); cell.colSpan = columns + 1; cell.style.height = rowHeight * size + 'px';
      fragment.append(row);
    }
    gap(data.offset);
    for (let n = 0; n < data.rows.length; n++) {
      const record = data.rows[n], rank = data.offset + n;
      const row = document.createElement('tr');
      row.dataset.line = String(record.line);
      row.setAttribute('aria-rowindex',String(rank+2));
      if (record.line === rowNumber) row.setAttribute('aria-current','true');
      if (record.heading) row.classList.add('sheet-section');
      const line = document.createElement('th');
      line.scope = 'row'; line.textContent = String(record.line); row.append(line);
      for (let j = 0; j < columns; j++) {
        const td = row.insertCell(), text = record.values[j];
        if (text != null) {
          const clipped = record.clipped?.includes(j);
          const shown = clipped ? text + '…' : text;
          if (clipped || /[\r\n]/.test(text)) {
            const value = document.createElement('span');
            value.className = 'sheet-multiline'; value.textContent = shown; td.append(value);
          } else td.textContent = shown;
          const state = record.kinds?.[j];
          if (state) {
            td.dataset.kind = state;
            const label = cellLabel(state);
            if (label) {
              td.title = label;
              td.setAttribute('aria-label',label + (text ? ' ' + text : ''));
              if (!text) td.textContent = label;
            }
          } else if (text === '') td.setAttribute('aria-label', '空单元格');
          if (clipped) {
            td.dataset.clipped = 'true';
            td.title = [cellLabel(state), '查看完整单元格'].filter(Boolean).join(' · ');
          }
          if (state || clipped || text.length > 24 || /[\r\n]/.test(text)) td.tabIndex = -1;
          if (data.match && Boolean(record.heading) === data.match.header && rank === data.match.rank && j === data.match.column)
            td.classList.add('sheet-hit');
        }
      }
      fragment.append(row);
    }
    gap(data.count - data.offset - data.rows.length);
    table.tBodies[0].replaceChildren(fragment);
    const header = table.tHead.rows[0];
    grid.section = null;
    syncHeaders(grid, data);
    // The shared horizontal control can change the viewport height.
    // Reserve its real space before calculating the target, including when
    // animation has been disabled and no second frame will correct it.
    grid.control.sync();
    if (!reveal) return;
    // Start at the destination window, then travel a few rows. Large jumps never
    // animate through thousands of unloaded rows or trigger intermediate fetches.
    const head = table.tHead.offsetHeight;
    const top = Math.min(Math.max(0, viewport.scrollHeight - viewport.clientHeight),
      Math.max(0, Math.round((data.center + .5)*rowHeight - (viewport.clientHeight - head)/2)));
    const animate = !matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (Math.abs(viewport.scrollTop - top) > rowHeight*4)
      viewport.scrollTop = top + Math.sign(viewport.scrollTop - top) * rowHeight*3;
    const col = data.match && header.cells[data.match.column + 1];
    const left = col ? Math.max(0, Math.min(viewport.scrollWidth - viewport.clientWidth,
      col.offsetLeft - header.cells[0].offsetWidth - 12)) : 0;
    if (Math.abs(viewport.scrollLeft-left)>160)
      viewport.scrollLeft = left+Math.sign(viewport.scrollLeft-left)*100;
    viewport.scrollTo({top, left, behavior:animate ? 'smooth' : 'instant'});
  }

  function validTable(page, original) {
    if (!page || !/^[a-f0-9]{32}$/.test(page.key) || !strings(page.headers) ||
        !Array.isArray(page.widths) || page.widths.length < page.headers.length || page.widths.length > 256 ||
        !page.widths.every(isNumber) || ![page.count,page.offset,page.center,page.anchor].every(isNumber) ||
        !page.count || page.count > 1048576 || page.anchor >= page.count ||
        !Array.isArray(page.rows) || !page.rows.length || page.rows.length > 96 ||
        page.offset > page.center || page.offset + page.rows.length <= page.center ||
        page.offset + page.rows.length > page.count) return false;
    const seen = new Set();
    return page.rows.every((row,i) => {
      if (!row || !isNumber(row.line) || !row.line || seen.has(row.line) ||
          !strings(row.values) || row.values.length > page.widths.length ||
          (page.offset+i === page.anchor) !== (row.line === original.source_row)) return false;
      seen.add(row.line);
      return true;
    });
  }

  function open({trigger, ids, context, current, api, scope}) {
    const grid = frame(), {dialog, viewport, table, body, message, detail, foot} = grid;
    const find = selector => dialog.querySelector(selector);
    const action = key => find('[data-do="' + key + '"]');
    const search = find('.sheet-search input'), results = find('.sheet-search span');
    const source = find('.sheet-sources'), retry = message.querySelector('button');
    const jump = find('.jump-original'), file = find('.source-file'), place = find('.original-place');
    const summary = find('.sheet-count'), notice = find('.file-alert');
    const live = () => dialog.open && dialog.isConnected && current();
    const sources = new Map();
    const request = (id, params, signal) => api('/api/flows/' + encodeURIComponent(id) + '/original/table', {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...scope,...params}),
      cache:'no-store', signal
    });
    let flight, sequence = 0, material = 0, loading = false;
    let index = 0, position = 1, original, page, query = '', hit = 0;
    let watch = 0, scrollFrame = 0, typing = 0;
    const stop = () => {
      sequence++; material++; flight?.abort(); grid.control?.destroy();
      cancelAnimationFrame(watch); cancelAnimationFrame(scrollFrame); clearTimeout(typing);
      table.tBodies[0].replaceChildren();
      original = page = null;
    };
    const close = () => { if (dialog.open) dialog.close(); };
    dialog.onclose = () => {
      stop(); dialog.remove();
      if (trigger.isConnected && current()) trigger.focus({preventScroll:true});
    };
    dialog.onclick = event => event.stopPropagation();
    dialog.onkeydown = event => {
      event.stopPropagation();
      if (event.key === 'Escape') {
        if (detail.matches(':popover-open')) { event.preventDefault(); detail.hidePopover(); }
        return;
      }
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'f') {
        event.preventDefault(); search.focus(); search.select();
      }
    };
    action('close').onclick = close;

    function reset(messageText, canRetry) {
      material++;
      original = page = null;
      if (detail.matches(':popover-open')) detail.hidePopover();
      grid.dimension = null;
      table.tBodies[0].replaceChildren(); table.tHead.replaceChildren();
      table.firstElementChild.replaceChildren();
      dialog.classList.toggle('sheet-unavailable', canRetry || messageText === '没有已登记的原行');
      message.hidden = false; message.firstElementChild.textContent = messageText;
      retry.hidden = !canRetry; summary.textContent = '';
      viewport.hidden = grid.bar.hidden = file.hidden = jump.hidden = true;
      source.hidden = true;
      place.replaceChildren(); notice.textContent = '';
      search.disabled = true; results.textContent = '';
      action('up').disabled = action('down').disabled = true;
      if (canRetry) retry.focus({preventScroll:true});
    }

    function showSource(data) {
      const row = data.original, name = row.filename;
      const ext = name.split('.').at(-1).toLowerCase();
      let member = row.member_label || row.member_path || '';
      if (['xlsx','xls'].includes(ext)) member = '';
      if (['csv','tsv','txt'].includes(ext) && member === 'table.csv') member = '';
      if (row.sheet) member = member.replace(/(?:^|\/)worksheets\/\d+$/, '');
      const parts = [name, member, row.sheet].filter(Boolean);
      place.replaceChildren();
      const type = ['xlsx','xls'].includes(ext) ? 'xls' : ['csv','tsv','txt','pdf'].includes(ext) ? ext : 'generic';
      place.insertAdjacentHTML('beforeend', icon(['zip','rar','7z'].includes(ext) ? 'import-file-zip' : 'import-file-type-' + type));
      const path = document.createElement('bdi');
      path.textContent = parts.join('  /  '); path.title = parts.join(' / '); place.append(path);
      jump.lastElementChild.textContent = '原行 ' + count(row.source_row);
      jump.title = '回到核对行'; jump.hidden = !row.table;
      source.hidden = ids.length === 1 && data.total <= 1;
      sources.set(index, data.total || 1);
      source.querySelector('span').textContent = [ids.length > 1 && '观察 '+(index+1)+' / '+ids.length,
        data.total > 1 && '来源 '+position+' / '+data.total].filter(Boolean).join(' · ');
      action('prev').disabled = index === 0 && position === 1;
      action('next').disabled = index + 1 === ids.length && position >= data.total;
      const available = row.verified && /^[a-f0-9]{12,32}$/.test(row.source_id);
      const openable = window.FundsDesktopSources && window.FundsOpenReviewFile &&
        ['xlsx','xls','tsv','txt','csv','pdf'].includes(ext);
      file.hidden = !available; file.disabled = false;
      file.lastElementChild.textContent = openable ? '打开文件' : '下载原件';
      file.title = openable ? '打开已核验的只读副本' : '下载已核验的原始文件';
      const owner = material;
      const active = () => live() && material === owner && original === row;
      file.onclick = async () => {
        if (!active() || file.disabled) return;
        file.disabled = true; notice.textContent = '';
        const verify = async () => {
          const checkKey = page?.key;
          const other = await request(ids[index], {position, key:checkKey, center:page?.anchor});
          if (!active() || !other.original?.verified || other.case_id !== scope.case_id ||
              other.canvas_id !== scope.canvas_id || other.analysis_revision !== scope.analysis_revision ||
              other.membership_digest !== scope.membership_digest || other.flow_id !== ids[index] ||
              other.original.source_id !== row.source_id || other.original.source_row !== row.source_row ||
              other.position !== position || other.original.member_path !== row.member_path ||
              (checkKey && other.original.table?.key !== checkKey))
            throw Object.assign(new Error('原件已变化'), {status:409});
        };
        try {
          if (openable) await window.FundsOpenReviewFile(context, row.source_id, active, verify);
          else {
            await verify();
            if (!active()) return;
            const link = document.createElement('a');
            link.download = name;
            link.href = '/api/v1/cases/' + scope.case_id + '/sources/' + row.source_id + '/file';
            link.click();
          }
        } catch (error) {
          if (active()) {
            if ([401,403,404,409].includes(error?.status)) invalidate();
            else notice.textContent = '文件无法打开，请重新核对。';
          }
        } finally { if (active()) file.disabled = false; }
      };
    }

    function invalidate() {
      sequence++; flight?.abort(); loading = false; clearTimeout(typing);
      body.setAttribute('aria-busy','false');
      reset('原件或画布已变化，请重新核对。',true);
    }

    function move(delta) {
      if (delta === 1) {
        if (position < sources.get(index)) position++;
        else { index++; position = 1; }
      } else if (position > 1) position--;
      else { index--; position = sources.get(index); }
      clearTimeout(typing); search.value = ''; hit = 0; query = '';
      void read(null, true);
    }
    action('prev').onclick = () => move(-1);
    action('next').onclick = () => move(1);
    retry.onclick = () => read(null, true);

    function match(step) {
      clearTimeout(typing);
      const next = search.value.trim();
      hit = next === query ? hit + step : 0;
      query = next;
      void read();
    }
    action('up').onclick = () => match(-1);
    action('down').onclick = () => match(1);
    search.oninput = event => {
      clearTimeout(typing);
      if (!event.isComposing) typing = setTimeout(() => match(0), 160);
    };
    search.onkeydown = event => {
      if (event.key === 'Enter' && !event.isComposing) {
        event.preventDefault(); match(event.shiftKey ? -1 : 1);
      }
    };
    jump.onclick = () => { search.value = ''; match(0); viewport.focus({preventScroll:true}); };

    async function read(center = null, fresh = false) {
      if (!live()) return;
      const seq = ++sequence, id = ids[index], prior = fresh ? null : page;
      if (fresh) reset('正在定位原行…',false);
      loading = true;
      body.setAttribute('aria-busy','true');
      flight?.abort(); flight = new AbortController();
      try {
        const data = await request(id, {position, center, query, hit, key:prior?.key || null}, flight.signal);
        if (!live() || seq !== sequence) return;
        if (data.case_id !== scope.case_id || data.canvas_id !== scope.canvas_id || data.flow_id !== id ||
            data.analysis_revision !== scope.analysis_revision || data.membership_digest !== scope.membership_digest ||
            data.position !== position || !isNumber(data.total) || position > Math.max(1, data.total)) throw new Error();
        const row = data.original;
        if (!row && data.total === 0) {
          reset('没有已登记的原行',false);
          if (ids.length > 1) {
            sources.set(index,1); source.hidden = false;
            source.querySelector('span').textContent = '观察 '+(index+1)+' / '+ids.length;
            action('prev').disabled = !index;
            action('next').disabled = index === ids.length-1;
          }
          return;
        }
        if (!row || !data.total || typeof row.filename !== 'string' || !isNumber(row.source_row) || !row.source_row)
          throw new Error();
        if (!row.table) {
          reset('原表暂不可读取，请检查留存原件。', true);
          original = row;
          showSource(data);
          return;
        }
        if (!row.verified || !validTable(row.table,row) || (prior && (
            row.table.key !== prior.key || prior.count !== row.table.count || row.table.anchor !== prior.anchor ||
            row.source_id !== original.source_id || row.source_row !== original.source_row ||
            row.member_path !== original.member_path || row.sheet !== original.sheet))) throw new Error();
        if (!prior) {
          dialog.classList.remove('sheet-unavailable');
          original = row; showSource(data);
          message.hidden = true; search.disabled = false;
          grid.bar.hidden = viewport.hidden = false;
        }
        page = row.table;
        summary.textContent = count(page.count) + ' 行';
        summary.title = page.mixed ? '有时区与未标时区的时间分别升序排列' : '';
        hit = page.match?.index || 0;
        results.textContent = !query ? '' : !page.match ? '未找到' : count(hit+1)+' / '+count(page.match.total);
        action('up').disabled = action('down').disabled = !page.match || page.match.total <= 1;
        renderGrid(grid, page, row.source_row, center == null);
        if (fresh) viewport.focus({preventScroll:true});
      } catch (error) {
        if (!live() || seq !== sequence) return;
        reset(error.status === 409 ? '原表或画布已更新，请重新核对。' : '原表读取失败，请重试。', true);
      } finally {
        if (seq === sequence) {
          loading = false;
          body.setAttribute('aria-busy','false');
          checkWindow();
        }
      }
    }

    function ensureWindow() {
      scrollFrame = 0;
      if (!page || !live()) return;
      syncHeaders(grid, page);
      if (loading) return;
      const visible = Math.ceil((viewport.clientHeight - table.tHead.offsetHeight)/rowHeight);
      const start = Math.floor(viewport.scrollTop/rowHeight);
      const end = Math.min(page.count, start+visible);
      const pad = Math.max(0, Math.min(12, Math.floor((page.rows.length-visible)/4)));
      const center = Math.min(page.count-1, Math.floor((start+end)/2));
      if (page.rows.length <= visible+1) {
        if (center < page.offset || center >= page.offset+page.rows.length) void read(center);
      } else if ((page.offset && start < page.offset + pad) ||
                 (page.offset+page.rows.length < page.count && end > page.offset+page.rows.length-pad)) {
        void read(center);
      }
    }
    function checkWindow() {
      if (!scrollFrame && live()) scrollFrame = requestAnimationFrame(ensureWindow);
    }
    viewport.addEventListener('scroll', checkWindow, {passive:true});
    viewport.onkeydown = event => {
      if (event.key === 'Enter' && selectedCell?.isConnected) {
        event.preventDefault(); void revealCell(selectedCell); return;
      }
      if (event.key !== 'Home' && event.key !== 'End') return;
      event.preventDefault();
      viewport.scrollTop = event.key === 'Home' ? 0 : viewport.scrollHeight;
    };
    let selectedCell, detailSeq = 0;
    async function revealCell(td) {
      if (!td || !live() || !td.isConnected || !page || !td.textContent || getSelection()?.toString()) return;
      if (!td.dataset.clipped && !td.dataset.kind && td.scrollWidth <= td.clientWidth &&
          !td.querySelector('.sheet-multiline') && !/[\r\n]/.test(td.textContent)) return;
      const currentDetail = ++detailSeq, prior = page;
      const owner = () => currentDetail === detailSeq && prior === page && live() && td.isConnected;
      let value = td.textContent;
      if (td.dataset.clipped) {
        const row = td.closest('tr'), center = Number(row.getAttribute('aria-rowindex'))-2, column = td.cellIndex-1;
        try {
          const answer = await request(ids[index], {position, key:page.key, center, column});
          if (!owner()) return;
          const cell = answer.original?.table?.cell;
          if (!cell || answer.flow_id !== ids[index] || answer.case_id !== scope.case_id ||
              answer.canvas_id !== scope.canvas_id || answer.position !== position ||
              answer.analysis_revision !== scope.analysis_revision || answer.membership_digest !== scope.membership_digest ||
              answer.original.table.key !== page.key || answer.original.source_id !== original.source_id ||
              cell.line !== Number(row.dataset.line) || cell.column !== column || typeof cell.value !== 'string') {
            invalidate(); return;
          }
          value = cell.value;
        } catch (error) {
          if (!owner()) return;
          if ([401,403,404,409].includes(error.status)) { invalidate(); return; }
          value = '无法读取完整单元格，请重试。';
        }
      }
      if (!owner()) return;
      const kind = cellLabel(td.dataset.kind);
      detail.firstElementChild.hidden = !kind || kind === value && !td.dataset.clipped;
      detail.firstElementChild.textContent = kind;
      // Keep the exact full value separate from the formula or saved-result label.
      detail.lastElementChild.textContent = value;
      if (!detail.matches(':popover-open')) detail.showPopover();
      const rect = td.getBoundingClientRect();
      detail.style.left = Math.max(12,Math.min(innerWidth-detail.offsetWidth-12,rect.left))+'px';
      detail.style.top = Math.max(12,Math.min(innerHeight-detail.offsetHeight-12,rect.bottom+3))+'px';
    }
    table.onclick = event => {
      selectedCell = event.target.closest('tr[data-line] td, thead th[scope="col"]');
      void revealCell(selectedCell);
    };
    document.body.append(dialog);
    dialog.showModal();
    grid.control = grid.connect();
    grid.textMeasure = document.createElement('canvas').getContext('2d');
    grid.textMeasure.font = '500 12px '+getComputedStyle(table).fontFamily;
    function observeBinding() {
      if (!live()) { close(); return; }
      watch = requestAnimationFrame(observeBinding);
    }
    observeBinding();
    void read(null,true);
  }

  window.FundsOriginalSheet = Object.freeze({open});
})();
