// 白板: JSON Canvas files (jsoncanvas.org, the format Obsidian uses) open in upstream's document tabs through its
// public extension points: a document preview registration for .canvas and a keyed document body. The board is drawn
// with React Flow; edits save back to the same file through FundsTrace's case-folder route.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ReactFlow, ReactFlowProvider, Background, Controls, MiniMap, Handle, Position, NodeResizer,
  applyNodeChanges, applyEdgeChanges, addEdge, useReactFlow, MarkerType,
} from '@xyflow/react';
import flowCss from '@xyflow/react/dist/style.css';
import { SIDES, colourOf, newId, fromCanvas, toCanvas } from './format.js';
export { fromCanvas, toCanvas };

export const BODY_ID = '@fundstrace/canvas/board';
const POSITION = {top: Position.Top, right: Position.Right, bottom: Position.Bottom, left: Position.Left};

// ---- Cards -------------------------------------------------------------------
// Each side's dot is two connection points on one spot. A line starts only at the source one and ends at the target one,
// so its arrow points the way it was dragged: begun at the target, React Flow would make the far card the line's start.
function Sides() {
  return SIDES.flatMap(side => [
    <Handle key={side + '-t'} id={side + '-t'} type="target" position={POSITION[side]} className="ftc-handle" isConnectableStart={false} />,
    <Handle key={side + '-s'} id={side + '-s'} type="source" position={POSITION[side]} className="ftc-handle" isConnectableEnd={false} />,
  ]);
}
function Frame({data, selected, className, children}) {
  const colour = colourOf(data.color);
  return (
    <div className={'ftc-card ' + className + (selected ? ' is-selected' : '')} style={colour ? {'--ftc-accent': colour} : undefined}>
      <NodeResizer isVisible={selected} minWidth={60} minHeight={30} lineClassName="ftc-resize-line" handleClassName="ftc-resize-handle" />
      <Sides />
      {children}
    </div>
  );
}
function TextCard({id, data, selected}) {
  const {updateNodeData} = useReactFlow();
  const [editing, setEditing] = useState(false);
  return (
    <Frame data={data} selected={selected} className="ftc-text">
      {editing
        ? <textarea className="ftc-editor nodrag nowheel" autoFocus defaultValue={data.text || ''}
          onBlur={event => { setEditing(false); updateNodeData(id, {text: event.currentTarget.value}); }}
          onKeyDown={event => { if (event.key === 'Escape') event.currentTarget.blur(); }} />
        : <div className="ftc-body" onDoubleClick={() => setEditing(true)}>{data.text || <span className="ftc-placeholder">双击输入文字</span>}</div>}
    </Frame>
  );
}
function FileCard({data, selected}) {
  const name = String(data.file || '').split('/').pop() || '文件';
  return (
    <Frame data={data} selected={selected} className="ftc-file">
      <div className="ftc-body" onDoubleClick={() => window.dispatchEvent(new CustomEvent('ftc-open-file', {detail: data.file}))}>
        <div className="ftc-file-name" title={data.file}>{name}</div>
        <div className="ftc-file-path">{data.file}</div>
      </div>
    </Frame>
  );
}
function LinkCard({data, selected}) {
  return (
    <Frame data={data} selected={selected} className="ftc-link">
      <div className="ftc-body" onDoubleClick={() => window.dispatchEvent(new CustomEvent('ftc-open-link', {detail: data.url}))}>
        <div className="ftc-link-url" title={data.url}>{data.url}</div>
      </div>
    </Frame>
  );
}
function GroupCard({data, selected}) {
  return (
    <Frame data={data} selected={selected} className="ftc-group">
      {data.label ? <div className="ftc-group-label">{data.label}</div> : null}
    </Frame>
  );
}
const nodeTypes = {'ft-text': TextCard, 'ft-file': FileCard, 'ft-link': LinkCard, 'ft-group': GroupCard};

// ---- The board ---------------------------------------------------------------
export function filePathOf(resourceAddress) {
  const match = /^dsh-resource:\/\/file\/session\/[^/]+\/(.+)$/.exec(String(resourceAddress || ''));
  return match ? match[1].split('/').map(decodeURIComponent).join('/') : null;
}
function AskText({title, value, onClose}) {
  const [text, setText] = useState(value);
  const field = useRef(null);
  useEffect(() => { field.current?.focus(); field.current?.select(); }, []);
  return (
    <form className="ftc-ask" role="dialog" aria-label={title}
      onSubmit={event => { event.preventDefault(); onClose(text); }}
      onKeyDown={event => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); onClose(null); } }}>
      <label>{title}<input ref={field} value={text} onChange={event => setText(event.target.value)} /></label>
      <span className="ftc-ask-actions">
        <button type="button" onClick={() => onClose(null)}>取消</button>
        <button type="submit">确定</button>
      </span>
    </form>
  );
}
// Undo keeps this many steps; each is the whole board as text.
const HISTORY_LIMIT = 100;
// Undo steps by file, kept outside the board: upstream reloads a document tab's content after every save and may
// build the tab's body anew, and a board that started over each time would have nothing to undo.
const HISTORIES = new Map(), HISTORIES_KEPT = 12;
function historyOf(path, compact) {
  let h = path ? HISTORIES.get(path) : null;
  if (!h) h = {past: [], future: [], last: compact};
  // The file is not as this history left it (changed while closed): that state becomes one more step, as when it changes while open.
  else if (h.last !== compact) { h.past.push(h.last); if (h.past.length > HISTORY_LIMIT) h.past.shift(); h.future = []; h.last = compact; }
  h.restoring = false; h.unsaved = false;
  if (path) { HISTORIES.delete(path); HISTORIES.set(path, h); if (HISTORIES.size > HISTORIES_KEPT) HISTORIES.delete(HISTORIES.keys().next().value); }
  return h;
}
function Board({initial, resourceAddress, host}) {
  const parsed = useMemo(() => fromCanvas(initial.doc), [initial]);
  const [nodes, setNodes] = useState(parsed.nodes);
  const [edges, setEdges] = useState(parsed.edges);
  const [state, setState] = useState('已保存');
  const [ask, setAsk] = useState(null);
  const flow = useReactFlow();
  // The JSON Canvas document last read or written: unknown fields carry over from it.
  const doc = useRef(initial.doc);
  const timer = useRef(0);
  // The text waiting to be written, whether a write is under way, and the hash of the file as last read or written.
  const pending = useRef(null), saving = useRef(false), base = useRef(null);
  const board = useRef(null), active = useRef(false);
  const path = filePathOf(resourceAddress);
  const history = useRef(null);
  if (!history.current) history.current = historyOf(resourceAddress, JSON.stringify(toCanvas(parsed.nodes, parsed.edges, initial.doc)));

  // A newer file (the Agent drew on it, another window saved) replaces what is shown; it becomes an undo step.
  const adopt = useCallback(latest => {
    let next;
    try { next = JSON.parse(latest.text); } catch { return; }
    if (!next || typeof next !== 'object' || Array.isArray(next)) return;
    const shown = fromCanvas(next);
    doc.current = next; base.current = latest.hash;
    const h = history.current, compact = JSON.stringify(toCanvas(shown.nodes, shown.edges, next));
    if (compact !== h.last) { h.past.push(h.last); if (h.past.length > HISTORY_LIMIT) h.past.shift(); h.future = []; h.last = compact; }
    setNodes(shown.nodes); setEdges(shown.edges);
  }, []);
  const flush = useCallback(async () => {
    const text = pending.current;
    if (text === null || saving.current) return;
    pending.current = null; saving.current = true;
    // Never a blind write: without the file's hash as base, read it first; unreadable means not saved.
    if (path && base.current === null) base.current = (await host.read(path))?.hash ?? null;
    const result = path && base.current !== null ? await host.save(path, text, base.current) : {saved: false};
    saving.current = false;
    if (result.saved) { base.current = result.hash; if (pending.current === null) setState('已保存'); else flush(); return; }
    if (result.conflict) {
      pending.current = null;
      const latest = await host.read(path);
      if (latest) adopt(latest);
      setState('白板已在别处改动，已载入最新内容，刚才这一步没有保存');
      return;
    }
    setState('未能保存');
  }, [path, adopt]);

  // Saves are debounced; each one records an undo step.
  useEffect(() => {
    const text = JSON.stringify(toCanvas(nodes, edges, doc.current), null, '\t') + '\n';
    const compact = JSON.stringify(toCanvas(nodes, edges, doc.current));
    // An undone or redone board is already the history's current step, and still has to reach the file.
    if (compact === history.current.last && !history.current.unsaved) return;
    pending.current = text;
    clearTimeout(timer.current);
    setState('正在保存…');
    timer.current = setTimeout(() => {
      const h = history.current;
      if (!h.restoring && compact !== h.last) { h.past.push(h.last); if (h.past.length > HISTORY_LIMIT) h.past.shift(); h.future = []; }
      h.restoring = false; h.unsaved = false;
      h.last = compact;
      flush();
    }, 500);
    return () => clearTimeout(timer.current);
  }, [nodes, edges]);

  // Closing the tab or switching files right after a change still saves it.
  useEffect(() => () => {
    clearTimeout(timer.current);
    if (pending.current !== null && path && base.current !== null) host.save(path, pending.current, base.current, {keepalive: true});
  }, [path]);

  // The file as it is now: its hash is the base for saves; while nothing is waiting, changes made elsewhere show.
  useEffect(() => {
    if (!path) return undefined;
    let stopped = false;
    const check = async () => {
      if (stopped || saving.current || pending.current !== null) return;
      if (base.current !== null && (document.hidden || !board.current?.offsetParent)) return;
      const latest = await host.read(path, base.current);
      if (stopped || !latest || typeof latest.text !== 'string' || saving.current || pending.current !== null) return;
      if (base.current === null) { base.current = latest.hash; if (latest.text.trim() && latest.text !== initial.text) adopt(latest); }
      else if (latest.hash !== base.current) adopt(latest);
    };
    check();
    const every = setInterval(check, 3000);
    return () => { stopped = true; clearInterval(every); };
  }, [path, adopt]);

  const restore = useCallback(serialized => {
    const next = fromCanvas(JSON.parse(serialized));
    history.current.restoring = true; history.current.unsaved = true;
    setNodes(next.nodes); setEdges(next.edges);
  }, []);
  const undo = useCallback(() => {
    const h = history.current; if (!h.past.length) return;
    h.future.push(h.last); h.last = h.past.pop(); restore(h.last);
  }, [restore]);
  const redo = useCallback(() => {
    const h = history.current; if (!h.future.length) return;
    h.past.push(h.last); h.last = h.future.pop(); restore(h.last);
  }, [restore]);
  useEffect(() => {
    // Undo keys belong to the board only while the user is working on it (last pointer inside, and it is shown).
    const point = event => { active.current = Boolean(board.current?.contains(event.target)); };
    const key = event => {
      if (!active.current || !board.current?.offsetParent || ask) return;
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== 'z' || event.target.closest?.('textarea,input')) return;
      event.preventDefault(); if (event.shiftKey) redo(); else undo();
    };
    const open = event => host.openFile(event.detail);
    const link = event => host.openLink(event.detail);
    window.addEventListener('pointerdown', point, true);
    window.addEventListener('keydown', key); window.addEventListener('ftc-open-file', open); window.addEventListener('ftc-open-link', link);
    return () => {
      window.removeEventListener('pointerdown', point, true);
      window.removeEventListener('keydown', key); window.removeEventListener('ftc-open-file', open); window.removeEventListener('ftc-open-link', link);
    };
  }, [undo, redo, ask]);

  // An in-page text field (the desktop app has no window.prompt).
  const requestText = (title, value) => new Promise(done => setAsk({title, value, done}));
  const add = async type => {
    const center = flow.screenToFlowPosition({x: window.innerWidth / 2, y: window.innerHeight / 2});
    const size = type === 'group' ? {width: 480, height: 320} : {width: 260, height: 120};
    let data;
    if (type === 'link') {
      const url = (await requestText('网址', 'https://'))?.trim() || '';
      if (!/^https?:\/\/\S+/i.test(url)) return;
      data = {type, url};
    } else data = type === 'text' ? {type, text: ''} : type === 'group' ? {type, label: '分组'} : {type};
    setNodes(list => [...list, {id: newId(), type: 'ft-' + type, position: {x: center.x - size.width / 2, y: center.y - size.height / 2},
      ...size, zIndex: type === 'group' ? -1 : 0, data}]);
  };
  return (
    <div className="ftc-board" ref={board}>
      {ask ? <AskText {...ask} onClose={value => { ask.done(value); setAsk(null); }} /> : null}
      <div className="ftc-toolbar">
        <button type="button" onClick={() => add('text')}>文字卡</button>
        <button type="button" onClick={() => add('group')}>分组</button>
        <button type="button" onClick={() => add('link')}>网页卡</button>
        <span className="ftc-sep" />
        <button type="button" onClick={undo} title="撤销（⌘Z）">撤销</button>
        <button type="button" onClick={redo} title="重做（⇧⌘Z）">重做</button>
        <button type="button" onClick={() => flow.fitView({padding: 0.2, maxZoom: 1})}>适应窗口</button>
        <span className="ftc-state" aria-live="polite">{state}</span>
      </div>
      <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView fitViewOptions={{padding: 0.2, maxZoom: 1}} minZoom={0.1} maxZoom={4}
        onNodesChange={changes => setNodes(list => applyNodeChanges(changes, list))}
        onEdgesChange={changes => setEdges(list => applyEdgeChanges(changes, list))}
        onConnect={connection => setEdges(list => addEdge({...connection, id: newId(), markerEnd: {type: MarkerType.ArrowClosed}, data: {}}, list))}
        onEdgeDoubleClick={async (_event, edge) => {
          const label = await requestText('连线文字', edge.label || '');
          if (label !== null) setEdges(list => list.map(e => (e.id === edge.id ? {...e, label: label || undefined} : e)));
        }}
        onPaneClick={event => { if (event.detail === 2) add('text'); }}
        deleteKeyCode={['Backspace', 'Delete']} multiSelectionKeyCode={['Meta', 'Control', 'Shift']} proOptions={{hideAttribution: true}}>
        <Background gap={20} />
        <Controls showInteractive={false} />
        <MiniMap pannable zoomable nodeColor="var(--dsw-alias-border-l2, #999)" maskColor="color-mix(in srgb, var(--dsw-alias-bg-base, #fff) 70%, transparent)" style={{background: 'var(--dsw-alias-bg-layer-1, #fafafa)'}} />
      </ReactFlow>
    </div>
  );
}

const BOARD_CSS = `
.ftc-board{position:relative;height:100%;min-height:320px;display:flex;flex-direction:column;color:var(--dsw-alias-label-primary,#222);background:var(--dsw-alias-bg-base,#fff)}
.ftc-toolbar{display:flex;align-items:center;gap:6px;padding:6px 10px;border-bottom:1px solid var(--dsw-alias-border-l1,#ddd);font:12px/1.4 system-ui}
.ftc-toolbar button{border:1px solid var(--dsw-alias-border-l2,#ccc);background:var(--dsw-alias-bg-layer-2,#f5f5f5);color:inherit;border-radius:6px;padding:3px 9px;cursor:pointer;font:inherit}
.ftc-toolbar button:hover{background:var(--dsw-alias-bg-overlay,#eee)}
.ftc-sep{width:1px;height:16px;background:var(--dsw-alias-border-l1,#ddd);margin:0 4px}
.ftc-state{margin-left:auto;color:var(--dsw-alias-label-secondary,#888)}
.ftc-board .react-flow{flex:1;--xy-background-color:transparent;--xy-minimap-background-color:var(--dsw-alias-bg-layer-1,#fafafa);--xy-controls-button-background-color:var(--dsw-alias-bg-layer-2,#fff);--xy-controls-button-color:var(--dsw-alias-label-primary,#222);--xy-edge-stroke:var(--dsw-alias-label-secondary,#888)}
.ftc-card{--ftc-accent:var(--dsw-alias-border-l2,#bbb);width:100%;height:100%;box-sizing:border-box;border:1.5px solid var(--ftc-accent);border-radius:10px;background:var(--dsw-alias-bg-layer-1,#fff);overflow:hidden;font:13px/1.55 system-ui}
.ftc-card.is-selected{box-shadow:0 0 0 2px var(--dsw-alias-brand-primary,#3b82f6)}
.ftc-group{background:color-mix(in srgb,var(--ftc-accent) 8%,transparent);border-style:dashed}
.ftc-group-label{position:absolute;top:-22px;left:2px;font-weight:600;color:var(--dsw-alias-label-secondary,#666)}
.ftc-body{height:100%;padding:8px 10px;white-space:pre-wrap;overflow:auto;box-sizing:border-box}
.ftc-placeholder{color:var(--dsw-alias-label-secondary,#999)}
.ftc-editor{width:100%;height:100%;border:0;resize:none;padding:8px 10px;box-sizing:border-box;font:inherit;color:inherit;background:transparent;outline:none}
.ftc-file-name{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ftc-file-path,.ftc-link-url{font-size:11px;color:var(--dsw-alias-label-secondary,#888);word-break:break-all}
.ftc-handle{width:8px;height:8px;background:var(--dsw-alias-brand-primary,#3b82f6);border:0;opacity:0}
.ftc-card:hover .ftc-handle,.ftc-card.is-selected .ftc-handle{opacity:1}
.ftc-ask{position:absolute;z-index:10;top:44px;left:50%;transform:translateX(-50%);display:flex;flex-direction:column;gap:8px;min-width:300px;padding:12px;border-radius:10px;border:1px solid var(--dsw-alias-border-l1,#ddd);background:var(--dsw-alias-bg-layer-1,#fff);box-shadow:0 8px 24px rgb(0 0 0/.18);font:12px/1.4 system-ui}
.ftc-ask label{display:flex;flex-direction:column;gap:6px;color:var(--dsw-alias-label-secondary,#666)}
.ftc-ask input{font:13px system-ui;padding:6px 8px;border-radius:6px;border:1px solid var(--dsw-alias-border-l2,#ccc);background:var(--dsw-alias-bg-base,#fff);color:var(--dsw-alias-label-primary,#222)}
.ftc-ask-actions{display:flex;justify-content:flex-end;gap:6px}
.ftc-ask button{border:1px solid var(--dsw-alias-border-l2,#ccc);background:var(--dsw-alias-bg-layer-2,#f5f5f5);color:inherit;border-radius:6px;padding:3px 12px;cursor:pointer;font:inherit}
.ftc-failed{padding:16px;color:var(--dsw-alias-state-error-primary,#c00);font:13px system-ui}
`;
let styled = false;
function ensureStyles() {
  if (styled) return; styled = true;
  const style = document.createElement('style');
  style.textContent = flowCss + BOARD_CSS;
  document.head.append(style);
}

/** The document body upstream's tab renders for a .canvas file. */
export function makeBody(host) {
  return function CanvasBody({content, resourceAddress}) {
    ensureStyles();
    const ready = content?.kind === 'text' && content.eof;
    // The board opens from the first complete read of a file and then follows the file itself. Upstream's later reads
    // (it re-reads after every save, with the content away meanwhile) must not put an empty board in its place.
    const opened = useRef(null);
    if (opened.current?.address !== resourceAddress) opened.current = null;
    if (ready && !opened.current?.initial.doc) {
      let initial;
      try { initial = {text: content.text, doc: content.text.trim() ? JSON.parse(content.text) : {nodes: [], edges: []}}; } catch { initial = {error: true}; }
      opened.current = {address: resourceAddress, initial};
    }
    const initial = opened.current?.initial;
    if (!initial) return <div className="ftc-board" />;
    if (initial.error) return <div className="ftc-failed">这个白板文件不是有效的 JSON Canvas，未作改动。</div>;
    return <ReactFlowProvider key={resourceAddress}><Board initial={initial} resourceAddress={resourceAddress} host={host} /></ReactFlowProvider>;
  };
}

export function apply(ctx) {
  const sessionOf = address => /^dsh-resource:\/\/file\/session\/([^/]+)\//.exec(String(address || ''))?.[1];
  let lastAddress = null;
  const host = {
    async save(id, text, base, {keepalive = false} = {}) {
      const body = JSON.stringify({id, text, ...(base ? {base} : {})});
      // keepalive (a save as the tab closes) only carries small bodies; a large one goes as an ordinary request.
      const response = await fetch('/__agent/outputs/save', {method: 'POST', headers: {'content-type': 'application/json'}, body, keepalive: keepalive && body.length < 60000}).catch(() => null);
      const result = response?.ok ? await response.json().catch(() => null) : null;
      return result && typeof result === 'object' ? result : {saved: false};
    },
    // With `known`, an unchanged file answers with its hash only (no text).
    async read(id, known = null) {
      const response = await fetch('/__agent/outputs/read?id=' + encodeURIComponent(id) + (known ? '&known=' + known : ''), {cache: 'no-store'}).catch(() => null);
      const result = response?.ok ? await response.json().catch(() => null) : null;
      return typeof result?.hash === 'string' ? result : null;
    },
    openFile(file) {
      const session = sessionOf(lastAddress);
      if (!session || !file) return;
      ctx.sidebarRight.openResource('dsh-resource://file/session/' + session + '/' + String(file).split('/').map(encodeURIComponent).join('/'), {revealIfOpened: true});
    },
    // Web pages open in the window's 浏览器 (which is not the case's); on its own, upstream's browser tab here.
    openLink(url) {
      if (!/^https?:\/\//i.test(String(url))) return;
      if (window.parent !== window) window.parent.postMessage({type: 'fundstrace-preview:browser', url: String(url)}, location.origin);
      else ctx.sidebarRight.openTab('browser', {params: {url}});
    },
  };
  const Body = makeBody(host);
  const Tracked = props => { lastAddress = props.resourceAddress; return <Body {...props} />; };
  ctx.effect(() => ctx.documentPreviews.register({id: BODY_ID, extensions: ['canvas'], priority: 'extension', title: () => '白板', loading: 'text-pages', wrap: false}), 'fundstrace-canvas: definition');
  ctx.effect(() => ctx.slots.inject('sidebar.right.tab.document', () => ctx.slots.register({name: 'sidebar.right.tab.document', key: BODY_ID}, Tracked)), 'fundstrace-canvas: body');
}
