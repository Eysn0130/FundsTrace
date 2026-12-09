/*
 * Physical-key protocol and preference operations from @deepseek-ai/dsh-client-shortcuts 0.2.2-rc.5.
 * MIT License
 *
 * Copyright (c) 2026 DeepSeek
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 *
 */
((root)=>{
'use strict';
//#region lib/types/binding.js
const keyNames = {
	Slash: "/",
	Comma: ",",
	Period: ".",
	Backslash: "\\",
	Backquote: "`",
	Minus: "-",
	Equal: "=",
	BracketLeft: "[",
	BracketRight: "]",
	Semicolon: ";",
	Quote: "'",
	Enter: "Enter",
	Escape: "Esc",
	Space: "Space",
	Tab: "Tab",
	Backspace: "Backspace",
	Delete: "Delete",
	ArrowUp: "↑",
	ArrowDown: "↓",
	ArrowLeft: "←",
	ArrowRight: "→"
};
const modifierOrder = [
	"control",
	"alt",
	"shift",
	"meta"
];
/**
* Expand logical modifiers, deduplicate, and validate the physical code.
* @param binding - declared binding.
* @param platform - receiving device platform.
* @returns canonical binding; unsupported codes throw during registration.
*/
function normalizeBinding(binding, platform) {
	const codes = [binding.code, ...binding.secondCode === void 0 ? [] : [binding.secondCode]];
	codes.sort();
	for (const code of codes) if (!/^(Key[A-Z]|Digit[0-9]|F([1-9]|1[0-9]|2[0-4]))$/u.test(code) && !Object.hasOwn(keyNames, code)) throw new Error(`Unsupported shortcut code: ${code}`);
	if (codes.length === 2 && codes[0] === codes[1]) throw new Error("Shortcut keys must be distinct");
	const modifiers = new Set(binding.modifiers.map((value) => value === "primary" ? platform === "macos" ? "meta" : "control" : value));
	return {
		code: codes[0],
		...codes[1] === void 0 ? {} : { secondCode: codes[1] },
		modifiers: modifierOrder.filter((value) => modifiers.has(value))
	};
}
/**
* Produce an exact-match index from a normalized binding.
* @param binding - normalized physical key and modifiers.
* @returns stable index used for both matching and conflict checks.
*/
function bindingKey(binding) {
	const codes = binding.secondCode === void 0 ? [binding.code] : [binding.code, binding.secondCode].sort();
	return [...binding.modifiers, ...codes].join("+");
}
/**
* Format keycaps and ARIA; Windows separates modifiers with plus signs, while chord keys remain adjacent.
* @param binding - normalized binding, or null for an unbound command.
* @param platform - receiving device platform.
* @returns visible keycaps; two-key chords omit ARIA shortcuts, which only support one non-modifier key.
*/
function presentBinding(binding, platform) {
	if (binding === null) return {
		keys: [],
		aria: void 0
	};
	const key = keyNames[binding.code] ?? binding.code.replace(/^(Key|Digit)/u, "");
	const symbols = platform === "macos" ? {
		control: "⌃",
		alt: "⌥",
		shift: "⇧",
		meta: "⌘"
	} : {
		control: "Ctrl",
		alt: "Alt",
		shift: "Shift",
		meta: "Meta"
	};
	const ariaNames = {
		control: "Control",
		alt: "Alt",
		shift: "Shift",
		meta: "Meta"
	};
	const ariaKey = binding.code === "Space" ? "Space" : binding.code === "Escape" ? "Escape" : binding.code.startsWith("Arrow") ? binding.code : key;
	const second = binding.secondCode === void 0 ? [] : [keyNames[binding.secondCode] ?? binding.secondCode.replace(/^(Key|Digit)/u, "")];
	const keys = [...binding.modifiers.map((value) => symbols[value]), key];
	return {
		keys: [...platform === "windows" ? keys.flatMap((label, index) => index === 0 ? [label] : ["+", label]) : keys, ...second],
		aria: binding.secondCode === void 0 ? [...binding.modifiers.map((value) => ariaNames[value]), ariaKey].join("+") : void 0
	};
}
/**
* Check Web combinations: Windows and macOS also admit any three or four modifiers; Linux retains the limited set.
* @param binding - normalized candidate.
* @param platform - receiving device platform.
* @returns whether this combination is admitted; admission does not guarantee browser or system delivery.
*/
function isWebBindingAllowed(binding, platform) {
	if (binding.secondCode !== void 0) return false;
	if (platform === "windows" || platform === "macos") {
		if (binding.modifiers.length >= 3) return true;
		const primary = platform === "macos" ? "meta" : "control";
		if (binding.modifiers.length === 1 && (["Comma", "Backslash"].includes(binding.code) && binding.modifiers[0] === primary || binding.code === "Backquote" && binding.modifiers[0] === "control")) return true;
		if (binding.modifiers.length === 2 && binding.modifiers.includes(primary) && (binding.modifiers.includes("alt") || binding.modifiers.includes("shift"))) return true;
	}
	return [
		{
			code: "Slash",
			modifiers: ["primary"]
		},
		{
			code: "Comma",
			modifiers: ["primary", "shift"]
		},
		{
			code: "Period",
			modifiers: ["primary", "shift"]
		}
	].some((candidate) => bindingKey(binding) === bindingKey(normalizeBinding(candidate, platform)));
}
//#endregion
//#region lib/types/configuration.js
/** Validated preference documents and deterministic conflict resolution, without browser dependencies. */
const record = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const commandPattern = /^[a-z][a-zA-Z0-9-]*(?:\.[a-zA-Z][a-zA-Z0-9-]*)+$/u;
/**
* Validate JSON binding fields before normalization; unknown fields are rejected to prevent lossy rewrites.
* @param value - file or IPC input.
* @returns a binding with a supported physical code, or null for explicit removal.
*/
function parseBinding(value) {
	if (value === null) return null;
	if (!record(value) || Object.keys(value).some((key) => key !== "code" && key !== "secondCode" && key !== "modifiers") || typeof value.code !== "string" || !Array.isArray(value.modifiers) || Object.hasOwn(value, "secondCode") && typeof value.secondCode !== "string" || !value.modifiers.every((modifier) => typeof modifier === "string" && [
		"primary",
		"control",
		"alt",
		"shift",
		"meta"
	].includes(modifier))) throw new Error("Invalid shortcut binding");
	const binding = {
		code: value.code,
		modifiers: value.modifiers,
		...typeof value.secondCode === "string" ? { secondCode: value.secondCode } : {}
	};
	normalizeBinding(binding, "windows");
	return binding;
}
/**
* Decode the complete document while preserving dormant command overrides.
* @param raw - stored JSON, or null for a missing document.
* @returns the accepted document or a classified read failure.
*/
function parseShortcutDocument(raw) {
	if (raw === null) return {
		schemaVersion: 1,
		profiles: {}
	};
	try {
		const value = JSON.parse(raw);
		if (!record(value)) return "invalid";
		if (typeof value.schemaVersion === "number" && value.schemaVersion > 2) return "future";
		if (value.schemaVersion !== 1 && value.schemaVersion !== 2 || !record(value.profiles) || Object.keys(value).some((key) => key !== "schemaVersion" && key !== "profiles")) return "invalid";
		const profiles = {};
		for (const [profile, overrides] of Object.entries(value.profiles)) {
			if (!/^(desktop|web):(macos|windows|linux)$/u.test(profile) || !record(overrides)) return "invalid";
			const bindings = {};
			for (const [id, binding] of Object.entries(overrides)) {
				if (!commandPattern.test(id)) return "invalid";
				const parsed = parseBinding(binding);
				if (value.schemaVersion === 1 && parsed?.secondCode !== void 0) return "invalid";
				bindings[id] = parsed;
			}
			profiles[profile] = bindings;
		}
		return {
			schemaVersion: value.schemaVersion,
			profiles
		};
	} catch (_error) {
		return "invalid";
	}
}
/**
* Check system, editor, and browser reservations using expanded physical modifiers.
* @param binding - normalized candidate.
* @param runtime - receiving application shell.
* @param platform - receiving device.
* @returns the rejection reason, or null when this combination is allowed.
*/
function bindingIssue(binding, runtime, platform) {
	const { code, modifiers } = binding;
	if (runtime === "desktop" && (platform === "windows" || platform === "macos")) return null;
	if (binding.secondCode !== void 0) return "unsupported-key";
	if (modifiers.length === 0 || modifiers.every((modifier) => modifier === "shift")) return "modifier-required";
	if ((platform === "windows" || platform === "macos") && modifiers.length >= 3) return null;
	if (runtime === "web" && (platform === "windows" || platform === "macos") && isWebBindingAllowed(binding, platform)) return null;
	const primary = modifiers.includes(platform === "macos" ? "meta" : "control");
	if ([
		"Escape",
		"Tab",
		"Space",
		"Backspace",
		"Delete",
		"ArrowUp",
		"ArrowDown",
		"ArrowLeft",
		"ArrowRight"
	].includes(code) || code === "Enter" && !modifiers.includes("alt") || primary && [
		"KeyC",
		"KeyV",
		"KeyX",
		"KeyZ",
		"KeyY",
		"KeyQ",
		"KeyH"
	].includes(code) || primary && code === "KeyA" && !modifiers.includes("shift") || platform !== "macos" && (modifiers.includes("meta") || modifiers.includes("alt") && ["F4", "F2"].includes(code)) || platform === "macos" && modifiers.includes("control") && modifiers.includes("meta") || platform === "macos" && modifiers.includes("alt") && !primary) return "reserved";
	if (runtime === "web" && !isWebBindingAllowed(binding, platform)) return "unsupported-browser";
	return null;
}
/**
* Select the command owner's explicit default for one device profile.
* @param definition - command identity and per-profile defaults.
* @param runtime - receiving shell.
* @param platform - receiving device.
* @returns the declared physical binding, or undefined for an unbound action.
*/
function resolveShortcutDefault(definition, runtime, platform) {
	return definition.defaults[`${runtime}:${platform}`];
}
/**
* Resolve overrides and conflicts independently of registration order. Explicit overrides displace defaults.
* @param definitions - active commands.
* @param document - accepted preferences.
* @param runtime - receiving shell.
* @param platform - receiving device.
* @returns every active command, including unavailable conflicting bindings.
*/
function effectiveShortcuts(definitions, document, runtime, platform) {
	const overrides = document.profiles[`${runtime}:${platform}`] ?? {};
	const fixed = definitions.flatMap((row) => row.fixed?.map((binding) => ({
		id: row.id,
		binding: normalizeBinding(binding, platform)
	})) ?? []);
	const rows = definitions.filter((row) => row.fixed === void 0).map(({ id, defaults }) => {
		const modified = Object.hasOwn(overrides, id);
		const candidate = modified ? overrides[id] : resolveShortcutDefault({
			id,
			defaults
		}, runtime, platform);
		const binding = candidate == null ? null : normalizeBinding(candidate, platform);
		return {
			id,
			binding,
			modified,
			issue: binding === null ? null : bindingIssue(binding, runtime, platform)
		};
	});
	return rows.map((row) => {
		const binding = row.binding;
		return {
			...row,
			conflicts: binding === null ? [] : [...new Set([...rows.filter((other) => other.id !== row.id && other.binding !== null && other.issue === null && overlappingBindings(other.binding, binding) && (!row.modified || other.modified)).map((other) => other.id), ...fixed.filter((other) => overlappingBindings(other.binding, binding)).map((other) => other.id)])]
		};
	});
}
/**
* Detect identical combinations or a single key contained in a two-key chord.
* @param left - normalized candidate.
* @param right - normalized occupied binding.
* @returns whether both bindings require the same modifiers and overlap.
*/
function overlappingBindings(left, right) {
	if (left.modifiers.join("+") !== right.modifiers.join("+")) return false;
	if (left.secondCode !== void 0 && right.secondCode !== void 0) return bindingKey(left) === bindingKey(right);
	return [left.code, left.secondCode].some((code) => code !== void 0 && (code === right.code || code === right.secondCode));
}
/**
* Apply an edit without modifying other profiles or dormant overrides.
* @param document - accepted document.
* @param edit - validated operation.
* @param runtime - current shell.
* @param platform - current device.
* @returns the candidate document, pending conflict checks and durable storage.
*/
function editShortcutDocument(document, edit, runtime, platform) {
	const schemaVersion = runtime === "desktop" && (platform === "macos" || platform === "windows") ? 2 : document.schemaVersion;
	const profile = `${runtime}:${platform}`;
	let overrides = { ...document.profiles[profile] };
	switch (edit.type) {
		case "set":
			overrides[edit.id] = edit.binding;
			break;
		case "reset": {
			const { [edit.id]: _removed, ...remaining } = overrides;
			overrides = remaining;
			break;
		}
		case "reset-all":
			overrides = {};
			break;
		/* v8 ignore next -- parseShortcutEdit validates this closed union before persistence. */
		default: throw new TypeError("Invalid shortcut edit");
	}
	return {
		schemaVersion,
		profiles: {
			...document.profiles,
			[profile]: overrides
		}
	};
}

const STORE_KEY = 'fund_conversation_shortcuts';
const specs = [
  ['settings.open', '打开设置', 'Comma'],
  ['sidebar.left.toggle', '显示或收起会话导航', 'KeyB'],
  ['session.new', '新建会话', 'KeyN'],
  ['session.search', '搜索所有案件', 'KeyK'],
];
const definitions = specs.map(([id,label,code]) => {
  const defaults = {};
  for (const platform of ['macos','windows','linux']) {
    defaults['desktop:'+platform] = { code, modifiers:['primary'] };
    if (platform !== 'linux') defaults['web:'+platform] = { code, modifiers:['primary','alt'] };
  }
  return { id, label, defaults };
});
const ids=new Set(specs.map(([id])=>id));
function validPreference(raw) {
  if (typeof raw!=='string' || raw.length>6144) return false;
  const doc=parseShortcutDocument(raw);
  return typeof doc==='object' && doc!==null && Object.values(doc.profiles).every(overrides=>Object.keys(overrides).every(id=>ids.has(id)));
}
if (!root) return;
if (root.top !== root || root.FundsConversationShortcuts) return;
const bridge = root.FundsDesktopPreferences;
const runtime = bridge ? 'desktop' : 'web';
const os = root.navigator.userAgentData?.platform || root.navigator.platform || '';
const platform = /mac|iphone|ipad/i.test(os) ? 'macos' : /win/i.test(os) ? 'windows' : 'linux';
const onMac = platform === 'macos';
const manager = new Set();
const listening = new WeakSet();
let accepted, raw, readable;
function read() {
  try {
    const latest = bridge ? bridge.getItem(STORE_KEY) : root.localStorage.getItem(STORE_KEY);
    if (latest === raw && readable) return;
    if (latest!==null && !validPreference(latest)) throw Error('当前快捷键格式不可用。');
    accepted=latest===null ? {schemaVersion:2,profiles:{}} : parseShortcutDocument(latest);
    raw=latest; readable=true;
  } catch {readable=false;}
}
function command(id) {
  if(id==='settings.open')return root.FundsAppearance?.openSettings ? () => {
    const settings=root.document.querySelector('#fundsAppearanceSettings[open]');
    if (settings) settings.querySelector('[data-settings-close]')?.click();
    else root.FundsAppearance.openSettings();
  } : null;
  return root.agentPreviewDock?.shortcutActions?.()?.[id] || (id==='session.search'&&root.FundsSessionHistory?.open) || null;
}
function rows() {
  const all=effectiveShortcuts(definitions, accepted || { schemaVersion:2,profiles:{} },runtime,platform);
  return all.filter(row=>typeof command(row.id)==='function');
}
function issue(binding) {
  const {code,modifiers} = binding;
  if(!modifiers.some(m=>m!=='shift'))return '请加入 Ctrl、Alt 或 Command 修饰键。';
  const prim=modifiers.includes(onMac?'meta':'control');
  const inputKeys=['Enter','Escape','Space','Tab','Backspace','Delete','ArrowUp','ArrowDown','ArrowLeft','ArrowRight'];
  if(inputKeys.includes(code)||inputKeys.includes(binding.secondCode))return '这个组合用于输入或导航。';
  // Reserved by the FundsTrace graph/editor, system and application menus.
  const reserved=['KeyA','KeyC','KeyV','KeyX','KeyZ','KeyY','KeyF','KeyS','KeyP','KeyQ','KeyH','KeyR','KeyL','KeyT','KeyW','Equal','Minus','Digit0'];
  const keys=[code,binding.secondCode].filter(Boolean);
  if ((prim && !modifiers.includes('alt') && keys.some(key=>reserved.includes(key))) ||
      (!onMac && (modifiers.includes('meta') || (modifiers.includes('alt') && keys.includes('F4')))) ||
      (onMac && modifiers.includes('meta') && modifiers.includes('control') && keys.includes('KeyF')) ||
      keys.includes('F11') || keys.includes('F12'))return '这个组合已由系统或工作台使用。';
  return bindingIssue(binding,runtime,platform) ? '当前平台不支持这个组合。' : '';
}
function modifiers(e) {
  return [e.ctrlKey && 'control',e.altKey && 'alt',e.shiftKey && 'shift',e.metaKey && 'meta'].filter(Boolean);
}
function modifierKey(code){return /^(Control|Shift|Alt|Meta)(Left|Right)$/.test(code)}
function guarded(e){return e.isComposing||e.keyCode===229||e.key==='Process'||e.getModifierState?.('AltGraph')||
  (e.key==='Dead' && !(onMac&&e.metaKey&&e.altKey&&/^Key[A-Z]$/.test(e.code)))}
function editable(path){return path.some(n=>n?.matches?.('input,textarea,select,[role=textbox],[role=combobox]') || n?.isContentEditable)}
function blockedModal(d,e,id){
  const open=root.document.querySelector('dialog[open]'),inside=e.composedPath().some(n=>n?.matches?.('dialog[open],[aria-modal=true]'));
  if(d===root.document && id==='settings.open' && open?.id==='fundsAppearanceSettings' && !open.querySelector('dialog[open]'))return false;
  return !!open||inside||!!d.querySelector('dialog[open]')||!!d.querySelector(':popover-open');
}
function attachWindow(w){
  if (!w || w.top!==root || w.location.origin!==root.location.origin || listening.has(w.document))return;
  const d=w.document;listening.add(d);
  let composing=false;const held=new Set();
  const reset=()=>held.clear();
  d.addEventListener('compositionstart',()=>{composing=true;reset()},true);
  d.addEventListener('compositionend',()=>{composing=false;reset()},true);
  d.addEventListener('visibilitychange',reset);
  w.addEventListener('blur',()=>{composing=false;reset()});
  w.addEventListener('focus',read);
  w.addEventListener('keyup',e=>held.delete(e.code),true);
  w.addEventListener('keydown',e=>{
    if(!e.isTrusted||e.defaultPrevented||e.repeat||!readable||composing||guarded(e)||editable(e.composedPath())||modifierKey(e.code))return;
    // Let the recording control own its keys, including its Escape/Tab cancellation.
    if(e.composedPath().some(n=>n?.dataset?.recording==='true'))return;
    held.add(e.code);if(held.size>2)return;
    const codes=[...held].sort();
    const key=bindingKey({code:codes[0],secondCode:codes[1],modifiers:modifiers(e)});
    for(const r of rows()){
      if(!r.binding||r.issue||r.conflicts.length||issue(r.binding)||bindingKey(r.binding)!==key||blockedModal(d,e,r.id))continue;
      const invoke=command(r.id);
      if(invoke){e.preventDefault();invoke();}return;
    }
  });
}
function present(binding){if(!binding)return '未分配';const keys=presentBinding(binding,platform).keys;return keys.join('')}
async function save(recorded,edit){
  async function update(){
    read();
    if(!readable)throw Error('快捷键配置无法读取，未保存。');
    if(raw!==recorded)throw Error('快捷键已在其他窗口更新，请重新设置。');
    const next=editShortcutDocument(accepted,edit,runtime,platform);
    const proposed=effectiveShortcuts(definitions,next,runtime,platform);
    const current=proposed.find(r=>r.id===edit.id), others=current?.binding ? proposed.filter(r=>r.id!==edit.id&&r.binding&&overlappingBindings(current.binding,r.binding)) : [];
    if(others.length)throw Error('此组合已分配给「'+definitions.find(d=>d.id===others[0].id).label+'」。');
    if(current?.binding){const why=issue(current.binding);if(why)throw Error(why)}
    const data=JSON.stringify(next);
    if(bridge){
      if(bridge.compareAndSetShortcuts(recorded,data)!==true)throw Error('快捷键保存失败或已被其他窗口更改，请重试。');
    }else root.localStorage.setItem(STORE_KEY,data);
    raw=data;accepted=next;
  }
  if(!bridge && root.navigator.locks)await root.navigator.locks.request('funds-conversation-shortcuts',update);
  else await update();
}
function element(doc,type,text,cls){const e=doc.createElement(type);if(text)e.textContent=text;if(cls)e.className=cls;return e}
function mount(seat){
  const doc=seat.ownerDocument,block=element(doc,'div',null,'ft-native-settings');
  block.classList.add('ft-shortcuts');
  const body=element(doc,'div'),status=element(doc,'p');status.setAttribute('role','status');
  block.append(body,status);seat.append(block);
  let recording=null, pending=false;
  function finishRecording(){if(!recording)return;const b=recording.button;recording=null;delete b.dataset.recording;}
  function stop(message,focus){finishRecording();status.textContent=message;draw(focus);}
  function action(label,fn,title){const b=element(doc,'button',label);b.type='button';b.onclick=fn;if(title)b.setAttribute('aria-label',title);return b}
  function draw(focusId){
    if(recording||pending)return;
    read();body.replaceChildren();
    if(!readable){status.textContent='快捷键配置无法读取。';return;}
    for(const r of rows()){
      const name=definitions.find(d=>d.id===r.id).label,row=element(doc,'div',null,'ft-pref-row');
      const title=element(doc,'div',null,'ft-pref-text'),dots=element(doc,'div',null,'ft-pref-actions');
      title.append(element(doc,'strong',name),element(doc,'small',present(r.binding)));row.append(title,dots);body.append(row);
      const edit=action('修改',()=>begin(edit,r.id,name),'修改'+name+'快捷键');dots.append(edit);
      if(r.binding)dots.append(action('移除',()=>commit(raw,{type:'set',id:r.id,binding:null}),'移除'+name+'快捷键'));
      if(r.modified)dots.append(action('恢复默认',()=>commit(raw,{type:'reset',id:r.id}),'恢复'+name+'默认快捷键'));
      if(r.id===focusId)edit.focus({preventScroll:true});
    }
  }
  async function commit(at,change){
    if(pending)return;finishRecording();pending=true;let message='';
    try{await save(at,change);}
    catch(e){message=e?.message||'快捷键未能保存。';}
    pending=false;status.textContent=message;if(block.isConnected)draw(change.id);
  }
  function begin(b,id,name){
    if(pending)return;
    read();if(!readable){draw();return;}
    if(recording){finishRecording();draw(id);return}
    recording={button:b,raw,id,codes:new Set(),mods:null};
    b.dataset.recording='true';b.textContent='录入中';b.focus();
    status.textContent='按下组合键，Esc 取消。';
    b.onkeydown=e=>{
      if(recording?.button!==b)return;
      if(e.key==='Tab'){finishRecording();b.textContent='修改';status.textContent='';return;}
      if(guarded(e))return;
      e.preventDefault();e.stopPropagation();
      if(e.key==='Escape'){stop('',id);return;}
      if(e.repeat||modifierKey(e.code))return;
      if(recording.mods===null)recording.mods=modifiers(e);
      recording.codes.add(e.code);
    };
    b.onkeyup=e=>{
      if(recording?.button!==b || !recording.codes.has(e.code) || guarded(e))return;
      e.preventDefault();e.stopPropagation();
      const {codes,mods,raw:at}=recording;
      if(codes.size>2){stop('最多同时按两个普通键。',id);return}
      try{
        const [code,secondCode]=codes;const candidate=normalizeBinding({code,secondCode,modifiers:mods},platform);
        const why=issue(candidate);if(why){stop(why,id);return}
        void commit(at,{type:'set',id,binding:candidate});
      }catch{stop('当前平台不支持此按键。',id);}
    };
    b.onblur=()=>{if(recording?.button===b){finishRecording();b.textContent='修改';status.textContent=''}};
  }
  const refresh=()=>{if(block.isConnected)draw()};
  manager.add(refresh);draw();
  return ()=>{finishRecording();manager.delete(refresh);block.remove()};
}
read();attachWindow(root);
root.addEventListener('storage',e=>{if(e.key===STORE_KEY||e.key===null){read();for(const refresh of manager)refresh()}});
root.addEventListener('focus',()=>{read();for(const refresh of manager)refresh()});
root.FundsConversationShortcuts=Object.freeze({mount,attachWindow});

})(typeof window==="undefined"?null:window);
