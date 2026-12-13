/* Passive circles and quadratic transfers for the pinned G6 Canvas renderer.
 * Scene slots contain geometry only. Models and all label strings remain owned
 * by the workbench. Editing promotes one item, keeping both hit identities. */
(function (root) {
  'use strict';
  const STRIDE = 8, PAGE = 2048;
  function box(x, y, right, bottom) {
    return {x,y,minX:x,minY:y,maxX:right,maxY:bottom,width:right-x,height:bottom-y};
  }
  function limits(a,b,c) {
    const d=a-2*b+c, t=d ? (a-b)/d : 0;
    const p=t>0 && t<1 ? a+(b-a)*t : a;
    return [Math.min(a,c,p), Math.max(a,c,p)];
  }
  function projectArc(cfg) {
    const {page:v,slot:i}=cfg.group,q=cfg.model.controlPoints[0];
    const a=cfg.sourceNode.getLinkPoint(q),b=cfg.targetNode.getLinkPoint(q);
    v[i]=a.x;v[i+1]=a.y;v[i+2]=b.x;v[i+3]=b.y;
    v[i+4]=.25*a.x+.5*q.x+.25*b.x;v[i+5]=.25*a.y+.5*q.y+.25*b.y;
  }
  function bodyBounds() {
    const {model:m}=this.parent.cfg.item._cfg;
    if (!m.source) {
      const r=(m.size+m.style.lineWidth)/2;
      return box(-r,-r,r,r);
    }
    const {page:v,slot:i}=this.parent, q=m.controlPoints[0];
    const [x0,x1]=limits(v[i],q.x,v[i+2]), [y0,y1]=limits(v[i+1],q.y,v[i+3]);
    const r=(m.style.lineWidth+m.style.lineAppendWidth)/2;
    return box(x0-r,y0-r,x1+r,y1+r);
  }
  function textBounds() {
    const {page:v,slot:i}=this.parent;
    const x=v[i+4]-v[i+6]/2, y=v[i+5]-(this.parent.cfg.item._cfg.type==='edge'?v[i+7]/2:0);
    return box(x,y,x+v[i+6],y+v[i+7]);
  }
  // A passive label already has a measured rectangle in its page.
  // Read that rectangle only when an index or an interaction needs it.
  // An activated edge may subsequently assign its own edited geometry.
  class InlineLabel {
    constructor(text) { this.text=text; }
    get bounds() { return this.text.getBBox(); }
    get displayedBounds() { return this.bounds; }
    get anchor() {
      const g=this.text.parent;
      return g.page ? {x:g.page[g.slot+4],y:g.page[g.slot+5]}
        : {x:this.text.attr('x'),y:this.text.attr('y')};
    }
    set anchor(value) { Object.defineProperty(this,'anchor',{value,writable:true,enumerable:true}); }
    set bounds(value) { Object.defineProperty(this,'bounds',{value,writable:true,enumerable:true}); }
    set displayedBounds(value) { Object.defineProperty(this,'displayedBounds',{value,writable:true,enumerable:true}); }
  }

  function canvasBounds() {
    const b=this.getBBox(),a=this.getTotalMatrix();
    if (!a) return b;
    return box(b.minX*a[0]+a[6],b.minY*a[4]+a[7],b.maxX*a[0]+a[6],b.maxY*a[4]+a[7]);
  }
  function pathOf(g) {
    const {page:v,slot:i}=g, q=g.cfg.item._cfg.model.controlPoints[0];
    return [['M',v[i],v[i+1]],['Q',q.x,q.y,v[i+2],v[i+3]]];
  }
  function point(t) {
    const g=this.parent,{page:v,slot:i}=g,q=g.cfg.item._cfg.model.controlPoints[0],u=1-t;
    return {x:u*u*v[i]+2*t*u*q.x+t*t*v[i+2],y:u*u*v[i+1]+2*t*u*q.y+t*t*v[i+3]};
  }
  function attributes() {
    const g=this.parent,{page:v,slot:i}=g,m=g.cfg.item._cfg.model;
    if (this.type==='text') return {...m.labelCfg.style,font:g.font,text:m.label,
      x:v[i+4],y:v[i+5],textAlign:'center',textBaseline:m.source?'middle':'top',
      fontVariant:'normal',lineAppendWidth:0,opacity:1,fillOpacity:1,strokeOpacity:1,matrix:null};
    return this.type==='circle' ? {...m.style,x:0,y:0,r:m.size/2,matrix:null,lineAppendWidth:0}
      : {opacity:1,...m.style,path:pathOf(g),matrix:null,startArrow:false};
  }
  function read(name) {
    if (name==='textArr') {
      const text=this.parent.cfg.item._cfg.model.label;
      return text.includes('\n') ? text.split('\n') : null;
    }
    if (name==='canvas' || name==='timeline') return this.parent.cfg[name];
    if (name==='attrs') return this.attrs;
    return this[name];
  }
  function attr(name,value) {
    if (!arguments.length) return this.attrs;
    if (arguments.length===1 && typeof name==='string') {
      if (name==='matrix') return null;
      if (name==='text') return this.type==='text' ? this.parent.cfg.item._cfg.model.label : undefined;
      return this.attrs[name];
    }
    promote(this.parent.cfg.item);
    return this.attr(...arguments);
  }
  function drawText(ctx) {
    const g=this.parent, {page:v,slot:i}=g, m=g.cfg.item._cfg.model, s=m.labelCfg.style;
    const x=v[i+4], y=v[i+5], step=s.lineHeight;
    const zoom=root.FundsGraphViewport.textScale(ctx,this), size=s.fontSize*zoom;
    const halo=size>=7;
    ctx.save();
    ctx.font=g.font; ctx.fillStyle=s.fill;
    ctx.textAlign='center';ctx.textBaseline=m.source?'middle':'top';
    if (halo) {
      ctx.lineJoin='round';ctx.lineWidth=Math.min(2.6,size*.18)/zoom;
      ctx.strokeStyle=root.document.documentElement.dataset.ftTheme==='light'?'rgba(255,255,255,.91)':'rgba(24,24,24,.91)';
    }
    const lines=m.label.split('\n'), start=y-(m.source?(lines.length-1)*step/2:0);
    if (halo) for(let j=0;j<lines.length;j++)ctx.strokeText(lines[j],x,start+j*step);
    for(let j=0;j<lines.length;j++)ctx.fillText(lines[j],x,start+j*step);
    ctx.restore();
  }
  function drawGroup(ctx, region) {
    const c=this.cfg, {model:m}=c.item._cfg, {page:v,slot:i}=this;
    if (!region || c.refresh) {
      const label=c.children[1], style=m.style;
      ctx.save();
      ctx.lineWidth=style.lineWidth;ctx.strokeStyle=style.stroke;
      if (m.source) {
        const q=m.controlPoints[0];
        ctx.lineCap='round';ctx.lineJoin='round';
        root.FundsGraphLabelGeometry.clipInline(ctx,label.getBBox());
        ctx.beginPath();ctx.moveTo(v[i],v[i+1]);ctx.quadraticCurveTo(q.x,q.y,v[i+2],v[i+3]);ctx.stroke();
        ctx.restore();
        root.FundsGraphViewport.queueLabel(ctx,label);
      } else {
        ctx.translate(m.x,m.y);ctx.fillStyle=style.fill;
        ctx.beginPath();ctx.arc(0,0,m.size/2,0,Math.PI*2);ctx.fill();ctx.stroke();
        label.draw(ctx);
        if (this.outline) {
          ctx.lineWidth=2;ctx.strokeStyle=this.outline;
          ctx.beginPath();ctx.arc(0,0,m.size/2+3,0,Math.PI*2);ctx.stroke();
        }
        ctx.restore();
      }
      c.cacheCanvasBBox=this.getCanvasBBox();
      c.isInView=true;
    }
    c.refresh=null; c.hasChanged=false;
  }

  // Promote before the first style, position or state write. G6 constructs
  // its own shapes and state snapshots; indices pointing to the old shapes
  // must still point to the objects now painted by the native renderer.
  function promote(item) {
    if (!item?.passive) return;
    const cfg=item._cfg, g=cfg.group, [key,label]=g.cfg.children;
    const add=g.add, original=Object.getPrototypeOf(g);
    // Passive groups share only immutable paint. Restore independent
    // native editing state before G6 touches an item's style or transform.
    cfg.model.style={...cfg.model.style};
    if (Array.isArray(cfg.model.style.lineDash)) cfg.model.style.lineDash=cfg.model.style.lineDash.slice();
    cfg.model.labelCfg={...cfg.model.labelCfg,style:{...cfg.model.labelCfg.style}};
    if (cfg.type==='node') {
      g.attrs.matrix=g.getMatrix();
      g.cfg.totalMatrix=null;
    }
    Object.setPrototypeOf(item,Object.getPrototypeOf(Object.getPrototypeOf(item)));
    Object.setPrototypeOf(g,Object.getPrototypeOf(original));
    g.cfg.children=[];
    g.addShape=function(type,config) {
      const Shape=this.getShapeBase()[type==='text'?'Text':type==='path'?'Path':'Circle'];
      const shape=new Shape({...config,type}), target=type==='text'?label:key;
      Object.setPrototypeOf(target,Object.getPrototypeOf(shape));
      Object.assign(target,shape);
      add.call(this,target);
      return target;
    };
    try {
      g.outline=null;
      item.draw();
    } finally {
      delete g.addShape;
      g.page=null;
    }
    root.FundsGraphViewport.prepareItem(item);
    root.FundsGraphLabelGeometry.useTextLineHit(label,g.measure);
    root.FundsGraphViewport.prepareLabel(label);
    if (cfg.type==='edge') {
      root.FundsGraphLabelGeometry.placeEdge(item,{singlePath:true,visible:true,gap:4,skipSnapshot:true,
        anchor:key.getPoint(.5),style:cfg.model.style});
      root.FundsGraphViewport.layerEdgeLabels(item);
    } else {
      root.FundsGraphLabelGeometry.placeNode(item,{zoom:Math.abs(g.getTotalMatrix()?.[0]||1)});
    }
  }
  function nativeCall(name) {
    return function(...args) {
      const item=this.passive ? this : this.cfg.item;
      promote(item);
      return this[name](...args);
    };
  }
  // Most text never receives a hit. Bind multiline ink measurement on
  // the first candidate only, with the same G6 predicate underneath.
  function firstTextHit(x,y) {
    this.isHit=Object.getPrototypeOf(Object.getPrototypeOf(this)).isHit;
    root.FundsGraphLabelGeometry.useTextLineHit(this,this.parent.measure);
    return this.isHit(x,y);
  }
  function shapeType(sample, name, type, text) {
    const proto=Object.create(Object.getPrototypeOf(sample));
    Object.assign(proto,{name,type,className:sample.get('className'),visible:true,capture:true,draggable:true,
      isKeyShape:!text, labelRelated:text, get:read, attr, getBBox:text?textBounds:bodyBounds,
      getCanvasBBox:canvasBounds,getTotalMatrix(){return this.parent.getTotalMatrix();},
      getMatrix(){return null;},applyMatrix(){},clearCacheBBox(){},
      destroy(){this.destroyed=true;},isGroup(){return false;}});
    Object.defineProperties(proto,{attrs:{get:attributes},cfg:{get(){return this;}},
      _events:{get(){
        const events={};
        Object.defineProperty(this,'_events',{value:events,writable:true,configurable:true});
        return events;
      }}});
    if (text) proto.isHit=firstTextHit;
    if (type==='path') proto.getPoint=point;
    if (text) proto.draw=drawText;
    return proto;
  }
  function factory(item) {
    const group=item.getContainer(), key=item.getKeyShape(), text=group.getChildren().find(s=>s.get('name')==='text-shape');
    if (!text || !key || typeof group.addShape!=='function' || !item.get('shapeFactory')) return;
    const glyph=shapeType(text,'text-shape','text',true);
    const body=shapeType(key,key.get('name'),key.get('type'),false);
    const model=Object.create(Object.getPrototypeOf(item));
    model.passive=true;
    for (const name of ['refresh','update','updatePosition','setState','clearStates']) model[name]=nativeCall(name);
    if (item.getType()==='node') {
      // Moving a passive circle only changes its translation. The host
      // refreshes incident control points in the same edit transaction.
      model.updatePosition=function(p) {
        const {model:m,group:g}=this._cfg, v=g.page, i=g.slot;
        const x=Number.isFinite(p.x)?p.x:m.x, y=Number.isFinite(p.y)?p.y:m.y;
        if (!Number.isFinite(x)||!Number.isFinite(y)) return false;
        m.x=x; m.y=y;
        if (v[i]===x && v[i+1]===y) return false;
        v[i]=x;v[i+1]=y;
        this.clearCache();
        g.onCanvasChange('matrix');
        return true;
      };
      model.addEdge=function(edge) {
        const cfg=this._cfg;
        if (!cfg.edges.length) cfg.edges=[edge];
        else cfg.edges.push(edge);
      };
      model.setBulkOutline=function(ink) {
        const g=this._cfg.group;
        if ((g.outline || null)===ink) return false;
        g.outline=ink;
        g.onCanvasChange('attr');
        return true;
      };
      model.setState=function(name,value) {
        if (name==='selected' && typeof value==='boolean') {
          this._cfg.states=value?['selected']:[];
          return;
        }
        promote(this);
        return this.setState(name,value);
      };
      model.getAnchorPoints=()=>[];
      model.getBBox=function(){
        const m=this._cfg.model, r=(m.size+m.style.lineWidth)/2;
        return {...box(m.x-r,m.y-r,m.x+r,m.y+r),centerX:m.x,centerY:m.y};
      };
    } else {
      model.refresh=function(reason) {
        const cfg=this._cfg,m=cfg.model;
        if (m.type==='quadratic' && m.curvePolicy==='compact-arc' && m.controlPoints?.length===1) {
          projectArc(cfg);
          this.clearCache();
          cfg.group.onCanvasChange('attr');
          return;
        }
        promote(this);
        return this.refresh(reason);
      };
      model.moveInline=function(label) {
        if (!label || label.text!==this._cfg.group.cfg.children[1]) return false;
        this.refresh('move');
        if (!(label instanceof InlineLabel)) {
          label.bounds=label.displayedBounds=label.text.getBBox();
          label.anchor=this.getKeyShape().getPoint(.5);
        }
        return true;
      };
    }
    const nativeGroup=Object.getPrototypeOf(group);
    const container=Object.create(nativeGroup);
    if (item.getType()==='node') {
      // Store a circle's translation in the endpoint slots that only arcs
      // otherwise use. Do not retain two nine-number matrices per account.
      container.getMatrix=function(){
        return [1,0,0,0,1,0,this.page[this.slot],this.page[this.slot+1],1];
      };
      container.getTotalMatrix=function(){
        const a=this.cfg.parentMatrix, v=this.page,i=this.slot;
        if (!a) return this.getMatrix();
        const x=v[i],y=v[i+1];
        return [a[0],a[1],a[2],a[3],a[4],a[5],a[0]*x+a[3]*y+a[6],a[1]*x+a[4]*y+a[7],a[8]];
      };
      container.applyMatrix=function(matrix){this.cfg.parentMatrix=matrix;};
      container.attr=function(name){
        if (name==='matrix' && arguments.length===1) return this.getMatrix();
        if (!arguments.length) return {...this.attrs,matrix:this.getMatrix()};
        if (typeof name==='string' && arguments.length===1) return this.attrs[name];
        promote(this.cfg.item);
        return this.attr(...arguments);
      };
    }
    container.getCanvasBBox=function(){
      const b=nativeGroup.getCanvasBBox.call(this);
      if (!this.outline) return b;
      const gap=4*Math.abs(this.getTotalMatrix()?.[0]||1);
      return box(b.minX-gap,b.minY-gap,b.maxX+gap,b.maxY+gap);
    };
    container.draw=drawGroup;
    container.addShape=nativeCall('addShape');
    return {body,glyph,container,model,styles:item.get('styles'),shapeFactory:item.get('shapeFactory'),
      paints:[],prefix:item.getID()+'-'};
  }

  // Keep the immutable spelling as the lookup key. Layout uses the wider
  // of the ink and the advance plus padding. G6 uses the unpadded advance.
  // A failed worker never invalidates the graph or owns its publication.
  function measureStream(nodeCount,edgeCount,context,styles,current) {
    if (!root.Worker || !root.OffscreenCanvas || !context?.measureText
      || nodeCount<8000 || nodeCount+edgeCount>2100000 || root.document.fonts?.status==='loading') return;
    const tables={};
    for (const kind of ['node','edge']) {
      const style=styles[kind], count=kind==='node'?nodeCount:edgeCount;
      const font=root.FundsGraphLabelGeometry.layoutFont(context,style);
      if (!font || style.fontFamily!=='Arial' || style.fontSize!==13 || style.lineHeight!==18
        || style.fontStyle!=='normal' || style.fontWeight!=='normal') return;
      tables[kind]={...font,css:context.font,slots:new Map(),
        sizes:new Float64Array(count*2),advances:new Float64Array(count)};
    }
    let worker;
    try { worker=new root.Worker('/static/graph-metrics-worker.js?v=1'); }
    catch { return; }
    let sequence=0, resolve, timeout, ended=false;
    const pending=new Map(), result=new Promise(done=>{resolve=done;});
    function close(value) {
      if (!worker) return;
      worker.terminate(); worker=null;
      clearTimeout(timeout);
      pending.clear();
      resolve(value);
    }
    const cancel=()=>close(null);
    worker.onerror=event=>{event.preventDefault();cancel();};
    worker.onmessageerror=cancel;
    worker.onmessage=({data})=>{
      const batch=pending.get(data?.id), sizes=data?.sizes;
      if (!batch || !current() || !(sizes instanceof Float64Array) || sizes.length!==batch.texts.length*2) return cancel();
      const {table,texts}=batch;
      pending.delete(data.id);
      context.font=table.css;
      // Compare a real string in each batch with the window. Different
      // fallback fonts or shaping settings require the native path.
      let checked=false;
      for (let i=0;i<texts.length;i++) {
        const text=texts[i],advance=sizes[2*i],ink=sizes[2*i+1];
        if (!Number.isFinite(advance) || !Number.isFinite(ink) || ink<advance || advance<0) return cancel();
        if (!text || table.slots.has(text)) continue;
        const lines=text.split('\n');
        if (!checked) {
          let a=0,b=0;
          for (const line of lines) {
            const m=context.measureText(line);
            a=Math.max(a,m.width);
            b=Math.max(b,m.width,(m.actualBoundingBoxLeft||0)+(m.actualBoundingBoxRight||0));
          }
          if (a!==advance || b!==ink) return cancel();
          checked=true;
        }
        const n=table.slots.size;
        table.slots.set(text,n*2);
        table.advances[n]=advance;
        table.sizes[n*2]=ink+12;
        table.sizes[n*2+1]=13+(lines.length-1)*18+6;
      }
      if (ended && !pending.size) close(tables);
    };
    return {
      add(kind,rows,format) {
        if (!worker) return;
        const texts=rows.map(row=>format(row)), table=tables[kind], id=++sequence;
        pending.set(id,{table,texts});
        try { worker.postMessage({id,texts,font:table.css}); }
        catch { cancel(); }
      },
      finish() {
        ended=true;
        if (!pending.size) close(tables);
        else timeout=setTimeout(cancel,10000);
        return result;
      },
      cancel,
    };
  }

  const rendering=new WeakMap();
  function render(graph,tables) {
    rendering.set(graph,tables);
    try { graph.render(); } finally { rendering.delete(graph); }
  }


  function equalPaint(current,other) {
    for (const key in current) {
      const value=current[key];
      if (value===other[key]) continue;
      if (key==='lineDash' && value?.length===0 && other[key]?.length===0) continue;
      return false;
    }
    for (const key in other) if (!Object.hasOwn(current,key)) return false;
    return true;
  }

  function sharePaint(type,m) {
    const s=m.labelCfg.style;
    for (const paint of type.paints) {
      if (equalPaint(m.style,paint.body) && equalPaint(s,paint.caption.style)) {
        m.style=paint.body;m.labelCfg=paint.caption;
        return paint.font;
      }
    }
    const font=s.fontStyle+' normal '+s.fontWeight+' '+s.fontSize+'px '+s.fontFamily;
    if (type.paints.length<12) {
      const body={...m.style};
      if (Array.isArray(body.lineDash)) body.lineDash=Object.freeze(body.lineDash.slice());
      type.paints.push({font,body:Object.freeze(body),
        caption:Object.freeze({...m.labelCfg,style:Object.freeze({...s})})});
    }
    return font;
  }

  function install(graph, enabled, measure) {
    const ctrl=graph.get('itemController');
    if (!ctrl?.addItem || !graph.get('nodeGroup') || !graph.get('edgeGroup')) return;
    const add=ctrl.addItem, types=new Map();
    let page, slot=PAGE*STRIDE, next=0;
    ctrl.addItem=function(kind,m) {
      if (!enabled(kind,m)) return add.apply(this,arguments);
      const type=types.get(kind);
      if (!type) {
        const item=add.apply(this,arguments);
        if (item) types.set(kind,factory(item));
        return item;
      }
      const edge=kind==='edge', source=edge&&graph.findById(m.source), target=edge&&graph.findById(m.target);
      if (edge && (!source || !target)) return add.apply(this,arguments);
      if (edge && !m.id) do {m.id=type.prefix+(++next);} while(graph.findById(m.id));
      graph.emit('beforeadditem',{type:kind,model:m});
      const layer=graph.get(kind+'Group'),g=layer.addGroup(), item=Object.create(type.model);
      const key=Object.create(type.body),label=Object.create(type.glyph);
      key.parent=label.parent=g;
      const cfg=item._cfg={id:m.id,type:kind,model:m,group:g,keyShape:key,states:[],visible:true,
        animate:false,locked:false,event:true,styles:type.styles,shapeFactory:type.shapeFactory,currentShape:m.type};
      item.destroyed=false;
      if (edge) {
        cfg.source=cfg.sourceNode=source;cfg.target=cfg.targetNode=target;cfg.linkCenter=false;
        source.addEdge(item);target.addEdge(item);
        m.labelCfg.autoRotate=false;
      } else {
        cfg.edges=[];
        g.cfg.totalMatrix=null;
        m.labelCfg.position='bottom';m.labelCfg.offset=6;
      }
      Object.setPrototypeOf(g,type.container);
      g.cfg.item=item;g.cfg.id=m.id;g.cfg.children=[key,label];
      if(slot===PAGE*STRIDE){page=new Float64Array(PAGE*STRIDE);slot=0;}
      const i=slot;g.slot=i;g.page=page;slot+=STRIDE;
      if (edge) {
        projectArc(cfg);
        m.labelPlacement='inline';
      } else {
        page[i]=m.x;page[i+1]=m.y;page[i+5]=(m.size+m.style.lineWidth)/2+6;
      }
      g.font=sharePaint(type,m);
      g.measure=measure;
      const table=rendering.get(graph)?.[kind], offset=table?.slots.get(m.label);
      if (offset!==undefined && table.advances[offset/2]>0) {
        page[i+6]=table.advances[offset/2];page[i+7]=table.sizes[offset+1]-6;
      } else {
        const bounds=label.calculateBBox();
        page[i+6]=bounds.width;page[i+7]=bounds.height;
      }
      item.setOptimize(graph.getNodes().length>graph.get('optimizeThreshold'));
      graph.get(kind+'s').push(item);graph.get('itemMap')[m.id]=item;
      graph.emit('afteradditem',{item,model:m});
      return item;
    };
  }
  root.FundsGraphScene=Object.freeze({install,promote,measureStream,render,InlineLabel});
})(window);
