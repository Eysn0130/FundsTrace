// 白板: JSON Canvas files (jsoncanvas.org, the format Obsidian uses) open in upstream's document tabs through its
// public extension points: a document preview registration for .canvas and a keyed document body. The board is drawn
// with React Flow; edits save back to the same file through FundsTrace's case-folder route.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ReactFlow, ReactFlowProvider, Background, Controls, MiniMap, Handle, Position, NodeResizer,
  applyNodeChanges, applyEdgeChanges, addEdge, useReactFlow, MarkerType,
} from '@xyflow/react';
import flowCss from '@xyflow/react/dist/style.css';

export const BODY_ID = '@fundstrace/canvas/board';
const SIDES = ['top', 'right', 'bottom', 'left'];
const POSITION = {top: Position.Top, right: Position.Right, bottom: Position.Bottom, left: Position.Left};
// JSON Canvas preset colours 1–6 (red, orange, yellow, green, cyan, purple).
const PRESET = {1: '#e5484d', 2: '#f76b15', 3: '#e2b203', 4: '#30a46c', 5: '#12a5b0', 6: '#8e4ec6'};
const colourOf = value => (value ? PRESET[value] || value : null);
let idSeed = 0;
const newId = () => Date.now().toString(16) + (idSeed++).toString(16).padStart(4, '0');

// ---- JSON Canvas ↔ React Flow ------------------------------------------------
export function fromCanvas(doc) {
  const nodes = (Array.isArray(doc?.nodes) ? doc.nodes : []).filter(n => n && typeof n.id === 'string').map(n => ({
    id: n.id, type: ['text', 'file', 'link', 'group'].includes(n.type) ? 'ft-' + n.type : 'ft-text',
    position: {x: Number(n.x) || 0, y: Number(n.y) || 0},
    width: Math.max(40, Number(n.width) || 250), height: Math.max(30, Number(n.height) || 60),
    zIndex: n.type === 'group' ? -1 : 0,
    data: {...n},
  }));
  const ids = new Set(nodes.map(n => n.id));
  const edges = (Array.isArray(doc?.edges) ? doc.edges : []).filter(e => e && ids.has(e.fromNode) && ids.has(e.toNode)).map(e => ({
    id: typeof e.id === 'string' ? e.id : newId(), source: e.fromNode, target: e.toNode,
    sourceHandle: SIDES.includes(e.fromSide) ? e.fromSide + '-s' : null, targetHandle: SIDES.includes(e.toSide) ? e.toSide + '-t' : null,
    label: typeof e.label === 'string' ? e.label : undefined,
    markerEnd: e.toEnd === 'none' ? undefined : {type: MarkerType.ArrowClosed},
    markerStart: e.fromEnd === 'arrow' ? {type: MarkerType.ArrowClosed} : undefined,
    style: colourOf(e.color) ? {stroke: colourOf(e.color)} : undefined,
    data: {...e},
  }));
  return {nodes, edges};
}
export function toCanvas(nodes, edges, previous) {
  const extra = previous && typeof previous === 'object' ? Object.fromEntries(Object.entries(previous).filter(([k]) => k !== 'nodes' && k !== 'edges')) : {};
  return {
    ...extra,
    nodes: nodes.map(n => {
      const {id: _id, x: _x, y: _y, width: _w, height: _h, ...rest} = n.data || {};
      return {...rest, id: n.id, type: n.type.slice(3), x: Math.round(n.position.x), y: Math.round(n.position.y),
        width: Math.round(n.width ?? n.measured?.width ?? 250), height: Math.round(n.height ?? n.measured?.height ?? 60)};
    }),
    edges: edges.map(e => {
      const {id: _id, fromNode: _f, toNode: _t, fromSide: _fs, toSide: _ts, ...rest} = e.data || {};
      const side = handle => (handle ? handle.replace(/-[st]$/, '') : undefined);
      const out = {...rest, id: e.id, fromNode: e.source, toNode: e.target};
      if (side(e.sourceHandle)) out.fromSide = side(e.sourceHandle);
      if (side(e.targetHandle)) out.toSide = side(e.targetHandle);
      if (typeof e.label === 'string' && e.label) out.label = e.label; else delete out.label;
      return out;
    }),
  };
}

// ---- Cards -------------------------------------------------------------------
function Sides() {
  return SIDES.flatMap(side => [
    <Handle key={side + '-s'} id={side + '-s'} type="source" position={POSITION[side]} className="ftc-handle" />,
    <Handle key={side + '-t'} id={side + '-t'} type="target" position={POSITION[side]} className="ftc-handle" />,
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
function Board({initial, resourceAddress, host}) {
  const parsed = useMemo(() => fromCanvas(initial.doc), [initial]);
  const [nodes, setNodes] = useState(parsed.nodes);
  const [edges, setEdges] = useState(parsed.edges);
  const [state, setState] = useState('已保存');
  const flow = useReactFlow();
  const history = useRef({past: [], future: [], last: JSON.stringify(toCanvas(parsed.nodes, parsed.edges, initial.doc))});
  const timer = useRef(0);
  const path = filePathOf(resourceAddress);

  // Saves are debounced; each one records an undo step.
  useEffect(() => {
    const text = JSON.stringify(toCanvas(nodes, edges, initial.doc), null, '\t') + '\n';
    const compact = JSON.stringify(toCanvas(nodes, edges, initial.doc));
    if (compact === history.current.last) return;
    clearTimeout(timer.current);
    setState('正在保存…');
    timer.current = setTimeout(async () => {
      if (!history.current.restoring) { history.current.past.push(history.current.last); history.current.future = []; }
      history.current.restoring = false;
      history.current.last = compact;
      const ok = path ? await host.save(path, text) : false;
      setState(ok ? '已保存' : '未能保存');
    }, 500);
    return () => clearTimeout(timer.current);
  }, [nodes, edges]);

  const restore = useCallback(serialized => {
    const next = fromCanvas(JSON.parse(serialized));
    history.current.restoring = true;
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
    const key = event => {
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== 'z' || event.target.closest?.('textarea,input')) return;
      event.preventDefault(); if (event.shiftKey) redo(); else undo();
    };
    const open = event => host.openFile(event.detail);
    const link = event => host.openLink(event.detail);
    window.addEventListener('keydown', key); window.addEventListener('ftc-open-file', open); window.addEventListener('ftc-open-link', link);
    return () => { window.removeEventListener('keydown', key); window.removeEventListener('ftc-open-file', open); window.removeEventListener('ftc-open-link', link); };
  }, [undo, redo]);

  const add = type => {
    const center = flow.screenToFlowPosition({x: window.innerWidth / 2, y: window.innerHeight / 2});
    const size = type === 'group' ? {width: 480, height: 320} : {width: 260, height: 120};
    const data = type === 'text' ? {type, text: ''} : type === 'group' ? {type, label: '分组'} : type === 'link' ? {type, url: window.prompt('网址', 'https://') || ''} : {type};
    if (type === 'link' && !/^https?:\/\//i.test(data.url)) return;
    setNodes(list => [...list, {id: newId(), type: 'ft-' + type, position: {x: center.x - size.width / 2, y: center.y - size.height / 2},
      ...size, zIndex: type === 'group' ? -1 : 0, data}]);
  };
  return (
    <div className="ftc-board">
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
        onEdgeDoubleClick={(_event, edge) => {
          const label = window.prompt('连线文字', edge.label || '');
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
    const initial = useMemo(() => {
      if (!ready) return null;
      try { return {doc: content.text.trim() ? JSON.parse(content.text) : {nodes: [], edges: []}}; } catch { return {error: true}; }
    }, [ready, resourceAddress]);
    if (!initial) return <div className="ftc-board" />;
    if (initial.error) return <div className="ftc-failed">这个白板文件不是有效的 JSON Canvas，未作改动。</div>;
    return <ReactFlowProvider><Board initial={initial} resourceAddress={resourceAddress} host={host} /></ReactFlowProvider>;
  };
}

export function apply(ctx) {
  const sessionOf = address => /^dsh-resource:\/\/file\/session\/([^/]+)\//.exec(String(address || ''))?.[1];
  let lastAddress = null;
  const host = {
    async save(id, text) {
      const response = await fetch('/__agent/outputs/save', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({id, text})}).catch(() => null);
      return Boolean(response?.ok && (await response.json().catch(() => null))?.saved);
    },
    openFile(file) {
      const session = sessionOf(lastAddress);
      if (!session || !file) return;
      ctx.sidebarRight.openResource('dsh-resource://file/session/' + session + '/' + String(file).split('/').map(encodeURIComponent).join('/'), {revealIfOpened: true});
    },
    openLink(url) { if (/^https?:\/\//i.test(String(url))) ctx.sidebarRight.openTab('browser', {params: {url}}); },
  };
  const Body = makeBody(host);
  const Tracked = props => { lastAddress = props.resourceAddress; return <Body {...props} />; };
  ctx.effect(() => ctx.documentPreviews.register({id: BODY_ID, extensions: ['canvas'], priority: 'extension', title: () => '白板', loading: 'text-pages', wrap: false}), 'fundstrace-canvas: definition');
  ctx.effect(() => ctx.slots.inject('sidebar.right.tab.document', () => ctx.slots.register({name: 'sidebar.right.tab.document', key: BODY_ID}, Tracked)), 'fundstrace-canvas: body');
}
