// Observe each retained and off-camera drawable. IDs below are data keys.
// G6-generated internal IDs are purposely not stable across full replacements.
()=>{
  const g=state.graph,v=state.graphView;
  const rect=b=>b?[b.minX,b.minY,b.maxX,b.maxY]:null;
  const point=p=>p?[p.x,p.y]:null;
  function shape(s) {
    const a=k=>s.attr?.(k);
    return {
      role:s.get('name'),visible:s.get('visible')!==false,
      body:[a('x'),a('y'),a('r'),a('width'),a('height')],
      transform:s.getMatrix?.(),bounds:rect(s.getCanvasBBox?.()),
      path:a('path'),arrows:[a('startArrow'),a('endArrow')],
      paint:[a('fill'),a('stroke'),a('lineWidth'),a('lineDash'),a('opacity'),
        a('fillOpacity'),a('strokeOpacity'),a('lineCap'),a('lineJoin')],
      text:a('text'),font:[a('fontFamily'),a('fontSize'),a('fontWeight'),a('fontStyle'),
        a('lineHeight'),a('textAlign'),a('textBaseline')]
    };
  }
  function describe(item) {
    const m=item.getModel(),edge=m.source!==undefined,id=edge?edgeKey(m):m.id;
    const group=item.getContainer(),geometry=edge?v.edgeLabelGeometry.get(id):null;
    const fields={id,visible:group.get('visible')!==false,states:item.getStates(),
      transform:group.getMatrix?.(),shape:shape(item.getKeyShape()),
      labels:labelShapes(item).map(shape),anchor:point(geometry?.anchor),
      bounds:rect(geometry?.bounds),displayed:rect(geometry?.displayedBounds),
      manual:edge?[state.edgeLabelPos[id],state.edgeBendPos[id]]:state.positions[id]};
    return fields;
  }
  return JSON.stringify([g.getNodes().map(describe),g.getEdges().map(describe)]);
}
