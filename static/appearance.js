/* Presentation preferences only: no case facts, account values or general IPC. */
(function (root) {
  'use strict';
  if (root.FundsAppearance) return;
  const doc = root.document, KEY = 'fund_appearance', CHANNEL = 'fundstrace:appearance';
  const defaults = Object.freeze({ version: 1, theme: 'dark', accent: 'blue', translucency: false });
  const themes = ['dark', 'light', 'system'], accents = ['blue', 'teal', 'violet', 'rose', 'amber'];
  const keys = ['accent', 'theme', 'translucency', 'version'];
  const media = typeof root.matchMedia === 'function' ? root.matchMedia('(prefers-color-scheme: light)') : null;
  const bridge = root.FundsPreferences || root.FundsDesktopPreferences;
  let saved = { ...defaults }, temporary = null, dialog = null, focusBefore = null, disposed = false;
  let broadcast = null, unsubscribe = () => {}, updateUnsubscribe = () => {}, updateEpoch = 0;
  const copy = value => ({ version: 1, theme: value.theme, accent: value.accent, translucency: value.translucency });
  function valid(value) {
    return value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).sort().join() === keys.join()
      && value.version === 1 && themes.includes(value.theme) && accents.includes(value.accent) && typeof value.translucency === 'boolean';
  }
  function checked(value) { if (!valid(value)) throw new TypeError('外观设置格式无效。'); return copy(value); }
  function parse(value) { try { const item = JSON.parse(value); return valid(item) ? copy(item) : null; } catch (_) { return null; } }
  const pending = [];
  function current() { return temporary || Object.assign({}, saved, ...pending); }
  function stateMessage() { return { channel: CHANNEL, version: 1, type: 'state', preference: copy(current()), preview: temporary !== null }; }
  function sendAppearance(frame, message) {
    // The desktop feature page hosts another document. Apply the same-origin
    // snapshot in this paint rather than waiting for a second message turn.
    if (frame.id === 'agentDesignPage') {
      const child = frame.contentWindow?.FundsAppearance;
      if (child) {
        if (message.preview) child.preview(message.preference);
        else child.apply(message.preference);
        return;
      }
    }
    frame.contentWindow?.postMessage(message, root.location.origin);
  }
  function children(message) {
    for (const frame of doc.querySelectorAll('iframe')) {
      if (frame.src && frame.src !== 'about:blank' && new URL(frame.src, doc.baseURI).origin !== root.location.origin) continue;
      try { sendAppearance(frame, message); } catch (_) { /* A foreign frame cannot receive the same-origin snapshot. */ }
    }
  }
  function render() {
    const preference = current();
    const resolvedTheme = preference.theme === 'system' ? media?.matches ? 'light' : 'dark' : preference.theme;
    const element = doc.documentElement;
    element.dataset.ftTheme = resolvedTheme; element.dataset.ftAccent = preference.accent;
    element.dataset.ftTranslucency = preference.translucency ? 'true' : 'false';
    element.style.colorScheme = resolvedTheme;
    children(stateMessage());
    root.dispatchEvent(new root.CustomEvent('funds-appearance-change', { detail: { preference: copy(preference), resolvedTheme, preview: temporary !== null } }));
  }
  function apply(value) { saved = checked(value); temporary = null; render(); return copy(saved); }
  function preview(value) { temporary = checked(value); render(); return copy(temporary); }
  function cancelPreview() { temporary = null; render(); return copy(saved); }
  function committed(value) {
    saved = checked(value);
    render();
    syncControls();
  }
  function save(value) {
    const preference = checked(value), serialized = JSON.stringify(preference);
    if (root.parent !== root && !bridge) throw Error('请在主窗口更改外观。');
    if (bridge) {
      if(bridge.setItem(KEY,serialized)===false)throw Error('外观更改失败。');
    } else root.localStorage.setItem(KEY,serialized);
    saved = preference; temporary = null; render();
    try { broadcast?.postMessage({ channel: CHANNEL, version: 1, type: 'saved', preference: copy(saved) }); } catch (_) { /* Persistence succeeded; an unavailable peer does not undo it. */ }
    return copy(saved);
  }
  function appearanceError(text='') {
    if(!dialog)return;
    const output=dialog.querySelector('[data-appearance-error]');
    output.textContent=text;output.hidden=!text;
  }
  function syncControls() {
    if(!dialog)return;
    const value=current();
    for(const input of dialog.querySelectorAll('[name="ft-theme"]'))input.checked=input.value===value.theme;
    for(const input of dialog.querySelectorAll('[name="ft-accent"]'))input.checked=input.value===value.accent;
    dialog.querySelector('[data-translucency]').checked=value.translucency;
    dialog.querySelector('[data-settings-reset]').hidden=(value.theme===defaults.theme && value.accent===defaults.accent && value.translucency===defaults.translucency);
  }
  function changeAppearance(fields){
    appearanceError();
    temporary=null;
    if(bridge?.changeAppearance){
      try{
        const accepted=parse(bridge.changeAppearance(fields));
        if(!accepted)throw Error();
        committed(accepted);
      }catch{readCommitted();syncControls();appearanceError('外观更改失败，请重试。')}
      return;
    }
    pending.push(fields);
    render();syncControls();
    const persist=()=>{
      const index=pending.indexOf(fields);
      // The unload flush already wrote it (pagehide below), or this window is gone.
      if(index<0||disposed)return;
      pending.splice(index,1);
      try{
        const raw=bridge?.getItem ? bridge.getItem(KEY) : root.localStorage.getItem(KEY);
        save({... (parse(raw) || saved), ...fields});
      }catch{readCommitted();render();appearanceError('外观更改失败，请重试。')}
      syncControls();
    };
    // One writer at a time across this profile's windows (#169), each merging its fields into the latest stored value.
    if(root.navigator?.locks?.request)root.navigator.locks.request('fundstrace-save-appearance',persist).catch(()=>{
      const index=pending.indexOf(fields);
      if(index<0||disposed)return;
      pending.splice(index,1);readCommitted();render();syncControls();appearanceError('外观更改失败，请重试。');
    });
    else persist();
  }
  let closing=false;
  async function closeSettings() {
    if (!dialog?.open||closing) return;
    const active=doc.activeElement;
    if(dialog.contains(active)&&active.matches('input,textarea'))active.blur();
    const settled=mountedContributions.get('models')?.beforeClose?.();
    if(settled){
      closing=true;
      try{if(!await settled){
        dialog.querySelector('[data-settings-results]').hidden=true;
        dialog.querySelector('[data-find-settings]').value='';
        switchSection('models');
        const problem=dialog.querySelector('#fta-panel-models [aria-invalid=true], #fta-panel-models [role=alert]:not([hidden]), #fta-panel-models .fta-status:not([hidden])');
        if(problem){problem.tabIndex=-1;problem.focus({preventScroll:true});problem.scrollIntoView({block:'nearest'})}
        return;
      }}finally{closing=false}
    }
    updateEpoch++; dialog.close(); updateUnsubscribe(); updateUnsubscribe = () => {};
    if (focusBefore?.isConnected) focusBefore.focus({ preventScroll: true });
  }
  const mountedContributions = new Map();
  function switchSection(name) {
    if(name==='workspace')name='conversation';
    if(!Array.from(dialog.querySelectorAll('[data-settings-section]')).some(tab=>tab.dataset.settingsSection===name))name='appearance';
    if (root.FundsConversationSettings && !mountedContributions.has(name)) {
      const seat = dialog.querySelector(`[data-conversation-settings="${name}"]`);
      if (seat) mountedContributions.set(name, root.FundsConversationSettings.mount(name, seat));
    }
    if(name==='knowledge'&&!mountedContributions.has(name)){
      mountedContributions.set(name,root.FundsKnowledgeSettings.mount(dialog.querySelector('[data-settings-panel=knowledge]')));
    }
    if(name==='archives'&&!mountedContributions.has(name)){
      mountedContributions.set(name,root.FundsSessionHistory.mountArchives(dialog.querySelector('[data-settings-panel=archives]')));
    }
    if(name==='shortcuts' && !mountedContributions.has(name)){
      const seat=dialog.querySelector('[data-settings-panel="shortcuts"]');
      mountedContributions.set(name,root.FundsConversationShortcuts.mount(seat));
    }
    for (const button of dialog.querySelectorAll('[data-settings-section]')) { const selected = button.dataset.settingsSection === name; button.setAttribute('aria-selected', String(selected)); button.tabIndex = selected ? 0 : -1; }
    const heading=dialog.querySelector('[data-section-heading]');
    heading.textContent=dialog.querySelector('[data-settings-section="'+name+'"]').textContent;
    for (const panel of dialog.querySelectorAll('[data-settings-panel]')) panel.hidden = panel.dataset.settingsPanel !== name;
  }
  function renderUpdate(state) {
    if (!dialog?.open) return;
    const text = dialog.querySelector('[data-update-state]'), button = dialog.querySelector('[data-check-updates]');
    const version = dialog.querySelector('[data-product-version]');
    if (typeof state?.currentVersion === 'string' && state.currentVersion.length < 80) version.textContent = `循迹 FundsTrace ${state.currentVersion} · 预览版`;
    const labels = { idle: '可检查桌面更新。', current: '当前已是最新版本。', checking: '正在检查更新…', available: '有可用更新。', downloading: '正在下载更新…', ready: '更新已就绪，重启后安装。', installing: '正在重启安装…', error: '没有检查到更新结果，请重试。', unavailable: '当前运行环境未启用桌面自动更新。' };
    // A found version is still known when its download or installation fails.
    if (state?.version) labels.error = '更新未完成，请重试。';
    text.textContent = labels[state?.phase] || '无法读取更新状态，请重试。';
    button.dataset.action = state?.phase === 'available' ? 'download' : state?.phase === 'ready' ? 'install' : 'check';
    button.textContent = state?.phase === 'available' ? '下载更新' : state?.phase === 'ready' ? '重启并更新' : '检查更新';
    button.disabled = !root.FundsDesktopUpdates || ['unavailable', 'checking', 'downloading', 'installing'].includes(state?.phase);
  }
  function connectUpdates() {
    const updates = root.FundsDesktopUpdates;
    if (!updates || typeof updates.state !== 'function') return;
    const epoch = ++updateEpoch; let received = false;
    if (typeof updates.subscribe === 'function') updateUnsubscribe = updates.subscribe(state => { if (epoch !== updateEpoch) return; received = true; renderUpdate(state); });
    Promise.resolve(updates.state()).then(state => { if (epoch === updateEpoch && !received) renderUpdate(state); }).catch(() => { if (epoch === updateEpoch) renderUpdate(null); });
  }
  function themeThumbnail(mode){
    // The same canvas in both palettes makes the system preview readable at small sizes.
    const scene=`<rect width="96" height="56" rx="4" class="preview-base"/>
      <path d="M2 3h92v8H2zM2 12h12v41H2z" class="preview-chrome"/>
      <path d="M6 7h14m4 0h7M6 26h4m-4 5h4" class="preview-ink"/>
      <rect x="5" y="15" width="6" height="6" rx="1.5" class="preview-accent"/>
      <path d="m28 37 13-9 14 12 13-15m-27 3 9-9" class="preview-edge"/>
      <g class="preview-node"><circle cx="28" cy="37" r="2.6"/><circle cx="50" cy="19" r="2.6"/><circle cx="55" cy="40" r="2.6"/><circle cx="68" cy="25" r="2.6"/></g>
      <circle cx="41" cy="28" r="4" class="preview-accent"/>
      <rect x="76" y="16" width="14" height="33" rx="2" class="preview-chrome"/>
      <path d="M80 22h6m-6 6h4m-4 6h6" class="preview-ink"/>`;
    const drawing=mode==='system'
      ? `<defs><clipPath id="fta-preview-half"><rect x="48" width="48" height="56"/></clipPath></defs><g class="preview-light">${scene}</g><g class="preview-dark" clip-path="url(#fta-preview-half)">${scene}</g>`
      : `<g class="preview-${mode}">${scene}</g>`;
    return `<svg class="fta-theme-sample" viewBox="0 0 96 56" aria-hidden="true" focusable="false">${drawing}</svg>`;
  }
  function buildSettings() {
    dialog = doc.createElement('dialog'); dialog.className = 'fta-settings'; dialog.id = 'fundsAppearanceSettings';
    dialog.setAttribute('aria-labelledby', 'fta-settings-title');
    const integrated=Boolean(root.FundsConversationSettings);
    dialog.toggleAttribute('data-integrated',integrated);
    const tabIcons={knowledge:'layers',appearance:'sun',conversation:'messages',models:'rail-model',privacy:'lock',archives:'archive',shortcuts:'keyboard',about:'info-circle'};
    const tabs=[['appearance','外观']];
    if(integrated)tabs.push(['conversation','会话'],['models','模型'],['privacy','权限与隐私']);
    if(root.FundsSessionHistory?.mountArchives&&(root.FundsSessionHistory.historyAvailable()||root.agentPreviewDock))tabs.push(['archives','已归档的会话']);
    if(root.FundsConversationShortcuts)tabs.push(['shortcuts','快捷键']);
    // After the confirmed tabs, so their order stays as it was.
    if(root.FundsKnowledgeSettings)tabs.push(['knowledge','知识库']);
    tabs.push(['about','关于与更新']);
    const themes=[['system','跟随系统'],['light','浅色'],['dark','深色']];
    const colors=[['blue','蓝色'],['teal','青绿'],['violet','紫色'],['rose','玫红'],['amber','琥珀']];
    dialog.innerHTML = `<div class="fta-shell">
      <aside class="fta-nav"><h2 id="fta-settings-title">设置</h2>
        <label class="fta-find"><img alt="" src="/static/ui-icons/search.svg"><input type="search" data-find-settings aria-label="搜索设置" placeholder="搜索设置" autocomplete="off"></label>
        <div id="fta-categories" role="tablist" aria-label="设置分类" aria-orientation="vertical">${tabs.map(([id,label])=>`<button type="button" role="tab" data-settings-section="${id}"><img alt="" src="/static/ui-icons/${tabIcons[id]}.svg"><span>${label}</span></button>`).join('')}</div>
      </aside>
      <div class="fta-main">
        <header class="fta-heading"><h3 data-section-heading tabindex="-1">外观</h3><button type="button" data-settings-close aria-label="关闭设置"><img src="/static/ui-icons/x.svg" alt=""></button></header>
        <div data-settings-results hidden aria-label="设置搜索结果"></div>
        <section data-settings-panel="appearance">
          <h4 class="fta-group-title">颜色与材质</h4>
          <div class="fta-visual-row fta-mode-row" role="group" aria-labelledby="fta-mode-name">
            <div class="ft-pref-text"><strong id="fta-mode-name">颜色模式</strong><small>跟随系统时随设备外观切换。</small></div>
            <div class="fta-theme-options">${themes.map(([value,label])=>`<label class="fta-theme-card"><input type="radio" name="ft-theme" value="${value}">${themeThumbnail(value)}<span>${label}</span></label>`).join('')}</div>
          </div>
          <div class="fta-visual-row" role="group" aria-labelledby="fta-accent-name">
            <div class="ft-pref-text"><strong id="fta-accent-name">重点色</strong><small>用于按钮、选中项和键盘焦点。</small></div>
            <div class="fta-accent-options">${colors.map(([value,label])=>`<label class="fta-accent" data-accent="${value}" title="${label}"><input type="radio" name="ft-accent" value="${value}" aria-label="${label}"><span aria-hidden="true"></span></label>`).join('')}</div>
          </div>
          <label class="fta-visual-row fta-material"><span class="ft-pref-text"><strong>半透明材质</strong><small>应用于导航栏和浮层。</small></span><input type="checkbox" data-translucency role="switch" aria-label="半透明材质"></label>
          <button type="button" class="fta-restore" data-settings-reset hidden>恢复默认外观</button>
          <p class="fta-status" data-appearance-error data-error="true" role="alert" hidden></p>
          ${integrated?'<div class="fta-contribution" data-conversation-settings="appearance"></div>':''}
        </section>
        ${tabs.filter(([id])=>!['appearance','about'].includes(id)).map(([id])=>
          `<section data-settings-panel="${id}" hidden>${['knowledge','shortcuts','archives'].includes(id)?'':`<div data-conversation-settings="${id}"></div>`}</section>`).join('')}
        <section data-settings-panel="about" hidden>
          <div class="fta-product"><img alt="" src="/static/favicon-32.png"><strong data-product-version>循迹 FundsTrace · 预览版</strong></div>
          <div class="fta-update"><p data-update-state role="status"></p><button type="button" data-check-updates disabled>检查更新</button></div>
          <a class="fta-license" href="/license" target="_blank" rel="noopener">版本与许可</a>
          ${integrated?'<div class="fta-contribution" data-conversation-settings="about"></div>':''}
        </section>
      </div>
    </div>`;
    if(!root.FundsDesktopUpdates)dialog.querySelector('.fta-update').hidden=true;
    const compact=root.matchMedia('(max-width:640px)');
    const categories=dialog.querySelector('#fta-categories');
    const orientTabs=()=>categories.setAttribute('aria-orientation',compact.matches?'horizontal':'vertical');
    compact.addEventListener('change',orientTabs);orientTabs();
    for (const button of dialog.querySelectorAll('[data-settings-section]')) {
      const name = button.dataset.settingsSection; button.id = `fta-tab-${name}`; button.setAttribute('aria-controls', `fta-panel-${name}`);
      const panel = dialog.querySelector(`[data-settings-panel="${name}"]`); panel.id = `fta-panel-${name}`; panel.setAttribute('role', 'tabpanel'); panel.setAttribute('aria-labelledby', button.id);
      button.addEventListener('keydown', event => {
        if (!['ArrowDown','ArrowUp','ArrowRight','ArrowLeft','Home','End'].includes(event.key)) return;
        event.preventDefault(); const tabs = Array.from(dialog.querySelectorAll('[data-settings-section]')), at = tabs.indexOf(button);
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (at + (['ArrowDown','ArrowRight'].includes(event.key) ? 1 : -1) + tabs.length) % tabs.length;
        tabs[next].click();tabs[next].focus();
      });
    }
    doc.body.append(dialog);
    dialog.addEventListener('cancel', event => { if(event.target===dialog){event.preventDefault();closeSettings()} });
    dialog.addEventListener('close', () => {
      for (const dispose of mountedContributions.values()) dispose();
      mountedContributions.clear();
      updateEpoch++; updateUnsubscribe(); updateUnsubscribe = () => {}; });
    dialog.querySelector('[data-settings-close]').onclick = () => closeSettings();
    dialog.querySelector('[data-settings-reset]').onclick = () => {
      changeAppearance({theme:defaults.theme,accent:defaults.accent,translucency:defaults.translucency});
      dialog.querySelector('[name="ft-theme"]:checked').focus({preventScroll:true});
    };
    const find=dialog.querySelector('[data-find-settings]');
    const matches=dialog.querySelector('[data-settings-results]');
    const fixed=[
      ['appearance','颜色模式','[name=ft-theme]:checked','主题 浅色 深色 跟随系统'],['appearance','重点色','[name=ft-accent]:checked','颜色'],
      ['appearance','半透明材质','[data-translucency]',''],['about','版本与许可','.fta-license','许可证'],
    ];
    fixed.push(['archives','已归档的会话','input[type=search]','恢复 归档 聊天']);
    if(root.FundsConversationShortcuts)fixed.push(['shortcuts','快捷键','.ft-shortcuts button','键盘 按键']);
    function selectPage(id){
      find.value='';matches.hidden=true;switchSection(id);
    }
    const privacy=dialog.querySelector('[data-settings-panel="privacy"]');
    if(privacy&&dialog.querySelector('[data-settings-section="archives"]')){
      const archives=doc.createElement('button');archives.type='button';archives.className='fta-archives-link';
      archives.textContent='已归档的会话';archives.onclick=()=>{selectPage('archives');dialog.querySelector('.ft-archive-controls input')?.focus()};
      privacy.append(archives);
    }
    for(const tab of dialog.querySelectorAll('[data-settings-section]')) tab.onclick=()=>selectPage(tab.dataset.settingsSection);
    function findSettings(){
      const term=find.value.trim().toLocaleLowerCase();
      const active=dialog.querySelector('[role=tab][aria-selected=true]').dataset.settingsSection;
      if(!term){selectPage(active);return}
      matches.replaceChildren();matches.hidden=false;
      for(const panel of dialog.querySelectorAll('[data-settings-panel]'))panel.hidden=true;
      dialog.querySelector('[data-section-heading]').textContent='搜索结果';
      const dynamic=[...(root.FundsConversationSettings?.searchEntries()||[]),...(root.FundsKnowledgeSettings?.searchEntries?.()||[])];
      const entries=[...fixed,...dynamic];
      for(const [id,name,selector,keywords] of entries){
        const category=tabs.find(([key])=>key===id)?.[1];if(!category)continue;
        if(![category,name,keywords||''].join(' ').toLocaleLowerCase().includes(term))continue;
        const hit=doc.createElement('button');hit.type='button';hit.className='fta-hit';
        const label=doc.createElement('span'),where=doc.createElement('small');
        label.textContent=name;where.textContent=category;hit.append(label,where);
        hit.onclick=()=>{selectPage(id);
          const target=dialog.querySelector('[data-settings-panel="'+id+'"]').querySelector(selector);
          if(!target)return;
          const detail=target.closest('details');if(detail)detail.open=true;
          target.focus({preventScroll:true});target.scrollIntoView({block:'nearest'});
        };
        matches.append(hit);
      }
      if(!matches.children.length){const message=doc.createElement('p');message.textContent='没有匹配的设置';message.setAttribute('role','status');matches.append(message)}
    }
    find.oninput=findSettings;
    find.onkeydown=event=>{
      if(event.isComposing)return;
      if(event.key==='Escape'&&find.value){event.preventDefault();event.stopPropagation();selectPage(dialog.querySelector('[role=tab][aria-selected=true]').dataset.settingsSection)}
      if(event.key==='Enter'&&find.value){event.preventDefault();matches.querySelector('button')?.click()}
      if(event.key==='ArrowDown'&&find.value){event.preventDefault();matches.querySelector('button')?.focus()}
    };
    root.addEventListener('funds-conversation-settings-change',()=>{if(dialog.open&&find.value)findSettings()});
    for (const input of dialog.querySelectorAll('[name="ft-theme"]')) input.onchange = () => { if (input.checked) changeAppearance({theme:input.value}); };
    for (const input of dialog.querySelectorAll('[name="ft-accent"]')) input.onchange = () => { if (input.checked) changeAppearance({accent:input.value}); };
    dialog.querySelector('[data-translucency]').onchange = event => changeAppearance({translucency:event.target.checked});
    dialog.querySelector('[data-check-updates]').onclick = async event => {
      const button = event.currentTarget, updates = root.FundsDesktopUpdates, action = button.dataset.action;
      if (!updates || !['check','download','install'].includes(action) || typeof updates[action] !== 'function') return;
      button.disabled = true; const epoch = updateEpoch;
      try { const state = await updates[action](); if (epoch === updateEpoch) renderUpdate(state); } catch (_) { if (epoch === updateEpoch) renderUpdate({ phase: 'error', version: action === 'check' ? '' : action }); }
    };
  }
  function openSettings(section = 'appearance') {
    if (!doc.body) return;
    if (!dialog) buildSettings();
    if (dialog.open) { dialog.querySelector('[data-settings-close]').focus(); return; }
    dialog.querySelector('[data-find-settings]').value='';dialog.querySelector('[data-settings-results]').hidden=true;
    focusBefore = doc.activeElement; syncControls(); switchSection(section); appearanceError();
    dialog.showModal(); dialog.querySelector('[data-settings-close]').focus(); connectUpdates();
  }
  function onMessage(event) {
    const data = event.data;
    if (event.origin !== root.location.origin || !data || data.channel !== CHANNEL || data.version !== 1) return;
    if (data.type === 'ready') {
      const frame = Array.from(doc.querySelectorAll('iframe')).find(item => item.contentWindow === event.source);
      if (frame) sendAppearance(frame, stateMessage());
    } else if (data.type === 'state' && root.parent !== root && event.source === root.parent && valid(data.preference) && typeof data.preview === 'boolean') {
      if (data.preview) preview(data.preference); else apply(data.preference);
    }
  }
  try { saved = parse(bridge?.getItem ? bridge.getItem(KEY) : root.localStorage.getItem(KEY)) || { ...defaults }; } catch (_) { /* Invalid or unavailable preference stores use dark defaults. */ }
  function readCommitted(){
    if(root.parent!==root)return;
    try{const raw=bridge?.getItem?bridge.getItem(KEY):root.localStorage.getItem(KEY);const persisted=raw===null?defaults:parse(raw);if(persisted)committed(persisted)}catch{/* Keep the last accepted state if storage is temporarily unavailable. */}
  }
  if (typeof root.BroadcastChannel === 'function') {
    try { broadcast = new root.BroadcastChannel(CHANNEL); broadcast.onmessage = event => { const value = event.data; if (value?.channel === CHANNEL && value.version === 1 && value.type === 'saved' && valid(value.preference)) readCommitted(); }; } catch (_) { broadcast = null; }
  }
  if (typeof bridge?.subscribe === 'function') unsubscribe = bridge.subscribe(event => { if (event?.key === KEY)readCommitted(); });
  const onStorage = event => { if (!bridge && (event.key === KEY || event.key === null))readCommitted(); };
  const onPageShow = event => { if (event.persisted) readCommitted(); };
  const onSystem = () => { if (current().theme === 'system') render(); };
  root.addEventListener('storage', onStorage); root.addEventListener('message', onMessage); root.addEventListener('pageshow', onPageShow); media?.addEventListener?.('change', onSystem);
  // Unload: changes still waiting for the profile lock are written now, synchronously, so none is lost.
  root.addEventListener('pagehide', event => { if (event.persisted) return;
    if(pending.length){
      const changes=pending.splice(0);
      try{const raw=bridge?.getItem?bridge.getItem(KEY):root.localStorage.getItem(KEY);save(Object.assign({},parse(raw)||saved,...changes))}catch{/* No active window remains to display a storage error. */}
    }
    disposed = true; unsubscribe(); updateUnsubscribe(); broadcast?.close(); root.removeEventListener('storage', onStorage); root.removeEventListener('message', onMessage); root.removeEventListener('pageshow', onPageShow); media?.removeEventListener?.('change', onSystem); }, { once: true });
  root.FundsAppearance = Object.freeze({ get: () => copy(saved), apply, preview, cancelPreview, save, openSettings });
  render();
  if (root.parent !== root && !disposed) root.parent.postMessage({ channel: CHANNEL, version: 1, type: 'ready' }, root.location.origin);
})(window);
