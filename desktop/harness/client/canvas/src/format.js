// JSON Canvas (jsoncanvas.org) ↔ React Flow, without React: the board's file format, tested on its own.
export const SIDES = ['top', 'right', 'bottom', 'left'];
// JSON Canvas preset colours 1–6 (red, orange, yellow, green, cyan, purple).
const PRESET = {1: '#e5484d', 2: '#f76b15', 3: '#e2b203', 4: '#30a46c', 5: '#12a5b0', 6: '#8e4ec6'};
export const colourOf = value => (value ? PRESET[value] || value : null);
// React Flow's MarkerType.ArrowClosed.
const ARROW = 'arrowclosed';
let idSeed = 0;
export const newId = () => Date.now().toString(16) + (idSeed++).toString(16).padStart(4, '0');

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
    markerEnd: e.toEnd === 'none' ? undefined : {type: ARROW},
    markerStart: e.fromEnd === 'arrow' ? {type: ARROW} : undefined,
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

