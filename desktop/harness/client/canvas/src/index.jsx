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
// Undo steps by file and pane, kept outside the board. Upstream drops a document tab's body whenever the file's version changes,
// which every save causes, and builds it again once it has re-read the file: a board that kept its steps to itself
// would start over after each save and have nothing to undo.
//   last      the board as this history has it now
//   file      the file's content as last known (read, adopted or written here)
//   sent      what a board wrote as it was dropped, without waiting for the answer
//   unsaved   `last` has not reached the file yet
//   restoring the board was just set to a step: what it then reports is that step, not an edit
//   view      where the board was looking (pan and zoom)
const HISTORIES = new Map(), HISTORIES_KEPT = 12;
function historyOf(key, compact) {
  let h = key ? HISTORIES.get(key) : null;
  if (!h) h = {past: [], future: [], last: compact, file: compact, unsaved: false, restoring: false, view: null};
  if (key) { HISTORIES.delete(key); HISTORIES.set(key, h); if (HISTORIES.size > HISTORIES_KEPT) HISTORIES.delete(HISTORIES.keys().next().value); }
  return h;
}
const step = (h, compact) => { if (compact === h.last) return; h.past.push(h.last); if (h.past.length > HISTORY_LIMIT) h.past.shift(); h.future = []; h.last = compact; };
const compactOf = (nodes, edges, doc) => JSON.stringify(toCanvas(nodes, edges, doc));
// A file's text as the board would write it, to tell whether two texts are the same board; null when it is not one.
function normal(text) {
  try {
    const doc = text.trim() ? JSON.parse(text) : {nodes: [], edges: []};
    if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return null;
    const shown = fromCanvas(doc);
    return compactOf(shown.nodes, shown.edges, doc);
  } catch { return null; }
}
// A save is told to every other board on the same file, in this document and in the app's other ones, so they show it
// at once instead of at their next look at the file.
const SAVED = 'fundstrace-canvas-saved';
const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel(SAVED) : null;
const announce = path => { channel?.postMessage(path); window.dispatchEvent(new CustomEvent(SAVED, {detail: path})); };
// Three boards in the file's form: the one both sides started from, the file's and this board's. Null when the file's
// board already is the result.
function mergeBoards(known, theirs, mine) {
  const list = value => (Array.isArray(value) ? value.filter(item => item && typeof item.id === 'string') : []);
  const byId = items => new Map(items.map(item => [item.id, JSON.stringify(item)]));
  let changed = false;
  const side = name => {
    const before = byId(list(known?.[name])), there = list(theirs[name]), here = list(mine[name]), hereById = new Map(here.map(item => [item.id, item]));
    const thereIds = new Set(there.map(item => item.id)), out = [];
    for (const item of there) {
      // Untouched by the file since both sides last agreed: this board's version, or its removal, holds.
      if (before.get(item.id) === JSON.stringify(item)) {
        const own = hereById.get(item.id);
        if (!own) { changed = true; continue; }
        if (JSON.stringify(own) !== JSON.stringify(item)) changed = true;
        out.push(own);
      } else out.push(item);
    }
    // New on this board only. What the file removed stays removed.
    for (const item of here) if (!thereIds.has(item.id) && !before.has(item.id)) { out.push(item); changed = true; }
    return out;
  };
  const nodes = side('nodes'), ids = new Set(nodes.map(node => node.id));
  const edges = side('edges').filter(edge => ids.has(edge.fromNode) && ids.has(edge.toNode));
  // A line of the file's whose card this board removed goes with the card.
  if (edges.length !== list(theirs.edges).filter(edge => ids.has(edge.fromNode) && ids.has(edge.toNode)).length) changed = true;
  return changed ? {nodes, edges} : null;
}
function Board({initial, resourceAddress, slot, host}) {
  const history = useRef(null);
  if (!history.current) { const read = fromCanvas(initial.doc); history.current = historyOf(resourceAddress + '#' + slot, compactOf(read.nodes, read.edges, initial.doc)); }
  // The board opens at its history's current step. When upstream builds it again after a save, the content it hands
  // over was often read before that save landed; the file itself is read below and compared before anything is adopted.
  const opening = useMemo(() => { const doc = JSON.parse(history.current.last); return {doc, ...fromCanvas(doc)}; }, []);
  const [nodes, setNodes] = useState(opening.nodes);
  const [edges, setEdges] = useState(opening.edges);
  const [state, setState] = useState('已保存');
  const [ask, setAsk] = useState(null);
  const flow = useReactFlow();
  // The JSON Canvas document last read or written: unknown fields carry over from it.
  const doc = useRef(opening.doc);
  const timer = useRef(0);
  // The text waiting to be written, whether a write is under way, and the hash of the file as last read or written.
  const pending = useRef(null), saving = useRef(false), base = useRef(null);
  // The board as shown, in the history's form.
  const shown = useRef(history.current.last);
  const board = useRef(null), active = useRef(false);
  // This board was dropped. Its requests still under way may finish, and may no longer touch the history's course:
  // the board that opened in its place reads the file for itself.
  const gone = useRef(false);
  const path = filePathOf(resourceAddress);
  // A board built again after a save looks where the one before it looked; only a board opened for the first time is
  // fitted to its pane.
  const fitted = useRef(!history.current.view);

  // A newer file (the Agent drew on it, another window saved) replaces what is shown; it becomes an undo step.
  const adopt = useCallback(latest => {
    let next;
    // An empty file is an empty board, as it is when opened and when merged (normal).
    try { next = latest.text.trim() ? JSON.parse(latest.text) : {nodes: [], edges: []}; } catch { return; }
    if (!next || typeof next !== 'object' || Array.isArray(next)) return;
    const read = fromCanvas(next), compact = compactOf(read.nodes, read.edges, next), h = history.current;
    doc.current = next; base.current = latest.hash; h.file = compact; h.sent = null; h.unsaved = false; h.restoring = false;
    if (compact === h.last && compact === shown.current) return;
    step(h, compact);
    setNodes(read.nodes); setEdges(read.edges);
  }, []);
  // The file was changed elsewhere before this board's step reached it. The two are merged card by card and line by
  // line against what this board last knew the file held: what only this board changed, added or removed stays so,
  // everything the file changed is the file's, and where both changed the same card the file wins. No notice is shown.
  const yieldTo = (latest, text) => {
    const theirs = normal(latest.text), mine = normal(text);
    // A file that no longer reads as a board is left as it is, and the step stays unsaved.
    if (theirs === null) { setState('未能保存'); return; }
    let merged = null;
    try { merged = mine === null ? null : mergeBoards(JSON.parse(history.current.file), JSON.parse(theirs), JSON.parse(mine)); } catch { /* The file's content alone. */ }
    adopt(latest); setState('已保存');
    if (!merged) return;
    const next = fromCanvas(merged);
    setNodes(next.nodes); setEdges(next.edges);
  };
  const flush = useCallback(async () => {
    const text = pending.current, h = history.current;
    if (text === null || saving.current) return;
    pending.current = null; saving.current = true;
    // What is written is a step of the history, also when it goes out ahead of its save delay behind an earlier write.
    if (!gone.current && !h.restoring) { clearTimeout(timer.current); step(h, shown.current); h.unsaved = true; }
    const wanted = normal(text);
    const done = () => {
      saving.current = false; h.file = wanted;
      if (gone.current) { if (pending.current !== null) flush(); return; }
      h.sent = null;
      if (pending.current === null) { h.unsaved = false; setState('已保存'); } else flush();
      // After this board is settled or writing again: its own look at the file, which the word sets off, finds nothing to do.
      if (path) announce(path);
    };
    // What gives way or is merged is the board as it is by now, with whatever was added while the write was under way.
    const elsewhere = latest => {
      const newest = pending.current ?? text; saving.current = false; pending.current = null;
      if (gone.current) return;
      yieldTo(latest, newest);
    };
    // Never a blind write. Without the file's hash as base, read the file first: unreadable means not saved, and
    // content this board neither read nor wrote was put there by someone else.
    if (path && base.current === null) {
      const latest = await host.read(path);
      if (latest && typeof latest.text === 'string') {
        const there = normal(latest.text);
        if (there === wanted) { base.current = latest.hash; return done(); }
        // A file that no longer reads as a board was not left that way by this one.
        if (latest.text.trim() && (there === null || there !== h.file && there !== h.sent)) return elsewhere(latest);
        base.current = latest.hash;
      }
    }
    const result = path && base.current !== null ? await host.save(path, text, base.current) : {saved: false};
    if (result.saved) { base.current = result.hash; return done(); }
    if (result.conflict) {
      const latest = await host.read(path);
      // This board's own earlier write (sent as its tab was dropped) can be what got there first.
      const there = latest && typeof latest.text === 'string' ? normal(latest.text) : null;
      if (there === wanted) { base.current = latest.hash; return done(); }
      // An earlier board's parting write landed after this one read the file: still this board's own content, write over it.
      if (there !== null && there === h.sent) { h.sent = null; h.file = there; base.current = latest.hash; saving.current = false; if (pending.current === null) pending.current = text; return flush(); }
      const newest = pending.current ?? text; saving.current = false; pending.current = null;
      if (gone.current) return;
      if (latest && typeof latest.text === 'string') yieldTo(latest, newest); else setState('未能保存');
      return;
    }
    saving.current = false;
    setState('未能保存');
  }, [path, adopt]);  // yieldTo reads only refs and stable setters

  // Saves are debounced; each edit records an undo step. An undone or redone board is already its history's current
  // step and still has to reach the file.
  useEffect(() => {
    const h = history.current, compact = compactOf(nodes, edges, doc.current);
    if (h.restoring) { h.restoring = false; h.last = compact; }
    shown.current = compact;
    // Back at what the file holds (an edit taken back within its save delay): nothing waits any more.
    if (compact === h.last && !h.unsaved) { if (pending.current !== null && !saving.current) { pending.current = null; setState('已保存'); } return; }
    pending.current = JSON.stringify(toCanvas(nodes, edges, doc.current), null, '\t') + '\n';
    clearTimeout(timer.current);
    setState('正在保存…');
    timer.current = setTimeout(() => { step(h, compact); h.unsaved = true; flush(); }, 500);
    return () => clearTimeout(timer.current);
  }, [nodes, edges]);

  // Closing the tab, switching files or upstream dropping the body right after a change still saves it, and the
  // history is left at what the board showed, marked as not yet in the file for the board that opens next.
  useEffect(() => () => {
    clearTimeout(timer.current); gone.current = true;
    const h = history.current;
    // A board dropped while hidden has no view of its own to leave behind.
    if (board.current?.offsetParent) h.view = flow.getViewport();
    if (pending.current === null) return;
    step(h, shown.current); h.unsaved = true;
    if (path && base.current !== null) { h.sent = shown.current; host.save(path, pending.current, base.current, {keepalive: true}); }
  }, [path]);

  // The file as it is now: its hash is the base for saves; while nothing is waiting, changes made elsewhere show.
  useEffect(() => {
    if (!path) return undefined;
    let stopped = false;
    const check = async () => {
      if (stopped || saving.current || pending.current !== null) return;
      if (base.current !== null && (document.hidden || !board.current?.offsetParent)) return;
      // A step that failed to reach the file is tried again; the write itself checks what the file holds by now.
      const h = history.current;
      if (h.unsaved && !h.restoring && shown.current === h.last) { pending.current = JSON.stringify(JSON.parse(h.last), null, '\t') + '\n'; setState('正在保存…'); flush(); return; }
      const latest = await host.read(path, base.current);
      if (stopped || !latest || typeof latest.text !== 'string' || saving.current || pending.current !== null) return;
      if (base.current === null) { if (latest.text.trim()) adopt(latest); else base.current = latest.hash; }
      else if (latest.hash !== base.current) adopt(latest);
    };
    check();
    const every = setInterval(check, 3000);
    // The same file is named from its case folder when opened from 更多 and in full when opened from 工作区文件.
    const told = event => { const other = String(event.detail ?? event.data); if (other === path || other.endsWith('/' + path) || path.endsWith('/' + other)) check(); };
    window.addEventListener(SAVED, told); channel?.addEventListener('message', told);
    return () => { stopped = true; clearInterval(every); window.removeEventListener(SAVED, told); channel?.removeEventListener('message', told); };
  }, [path, adopt]);

  // A step that did not reach the file is tried again by itself every few seconds while the board is in view; this is the same try, on the user's word.
  const saveAgain = () => {
    const h = history.current;
    if (saving.current || h.restoring) return;
    if (pending.current === null) { if (!h.unsaved || shown.current !== h.last) return; pending.current = JSON.stringify(JSON.parse(h.last), null, '\t') + '\n'; }
    clearTimeout(timer.current); setState('正在保存…'); flush();
  };

  const restore = useCallback(serialized => {
    const next = fromCanvas(JSON.parse(serialized));
    history.current.restoring = true; history.current.unsaved = true;
    setNodes(next.nodes); setEdges(next.edges);
  }, []);
  // An edit still inside its save delay is a step of its own before anything is undone.
  const undo = useCallback(() => {
    const h = history.current; if (!h.restoring) step(h, shown.current);
    if (!h.past.length) return;
    h.future.push(h.last); h.last = h.past.pop(); restore(h.last);
  }, [restore]);
  const redo = useCallback(() => {
    const h = history.current; if (!h.restoring) step(h, shown.current);
    if (!h.future.length) return;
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
    setNodes(list => {
      // A card added where one already sits steps down and right until its corner is free, so none hides another.
      const position = {x: Math.round(center.x - size.width / 2), y: Math.round(center.y - size.height / 2)};
      while (list.some(node => Math.abs(node.position.x - position.x) < 12 && Math.abs(node.position.y - position.y) < 12)) { position.x += 24; position.y += 24; }
      return [...list, {id: newId(), type: 'ft-' + type, position, ...size, zIndex: type === 'group' ? -1 : 0, data}];
    });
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
        {state === '未能保存' && <button type="button" onClick={saveAgain}>重试</button>}
      </div>
      <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView={fitted.current} fitViewOptions={{padding: 0.2, maxZoom: 1}} minZoom={0.1} maxZoom={4}
        defaultViewport={history.current.view || undefined} onMove={(_event, viewport) => { history.current.view = viewport; }}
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
.ftc-board .react-flow{flex:1;--xy-background-color:transparent;--xy-minimap-background-color:var(--dsw-alias-bg-layer-1,#fafafa);--xy-controls-button-background-color:var(--dsw-alias-bg-layer-2,#fff);--xy-controls-button-color:var(--dsw-alias-label-primary,#222);--xy-edge-stroke:var(--dsw-alias-label-secondary,#888);--xy-edge-label-background-color:var(--dsw-alias-bg-layer-1,#fff);--xy-edge-label-color:var(--dsw-alias-label-primary,#222)}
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
  return function CanvasBody({content, resourceAddress, useTabInfo}) {
    ensureStyles();
    // The same file can be open in two tabs side by side. Each is a board of its own, with its own undo steps and
    // view, as if in two windows: what one saves reaches the other through the file. Upstream's id of the tab tells
    // them apart and stays the same when the tab's body is built again.
    let tab = '';
    try { tab = String(useTabInfo?.().tab?.id ?? ''); } catch { /* A tab upstream no longer knows: one board per file. */ }
    const ready = content?.kind === 'text' && content.eof;
    // The board opens from the first complete read of a file and then follows the file itself: content that goes away
    // or arrives again in parts while it is open does not put an empty board in its place. (Upstream usually drops
    // this whole body instead when the file changes; the undo steps outlive that in HISTORIES.)
    const opened = useRef(null);
    if (ready && !opened.current?.initial.doc) {
      let initial;
      try { initial = {text: content.text, doc: content.text.trim() ? JSON.parse(content.text) : {nodes: [], edges: []}}; } catch { initial = {error: true}; }
      opened.current = {initial};
    }
    const initial = opened.current?.initial;
    if (initial?.error) return <div className="ftc-failed">这个白板文件不是有效的 JSON Canvas，未作改动。</div>;
    if (!initial) return <div className="ftc-board" />;
    return <ReactFlowProvider key={resourceAddress + '#' + tab}><Board initial={initial} resourceAddress={resourceAddress} slot={tab} host={host} /></ReactFlowProvider>;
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
