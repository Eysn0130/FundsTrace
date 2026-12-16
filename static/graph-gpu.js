/* Transient WebGL2 compositor for the pinned G6 Canvas. The original
 * renderer owns every glyph, arrow, clip, z order and export surface. */
(function (root) {
  'use strict';
  // A dragged circular account is one uniform shared by all the background
  // curves of the fan. Each instance retains just the other endpoint, the
  // two radii and the direction. The active line, arrowheads, text and all
  // editing geometry stay in the native scene.
  function linkFan(gl) {
    const program = gl.createProgram();
    if (!program) return null;
    function attach(type, code) {
      const shader = gl.createShader(type);
      if (!shader) return false;
      gl.shaderSource(shader, '#version 300 es\n' + code);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
      gl.deleteShader(shader);
      return true;
    }
    const vertex = `
      precision highp float;
      layout(location=0) in vec4 endpoint;
      uniform vec2 hub, size;
      uniform float zoom, steps;
      out float distanceAcross;
      out vec2 offsetA, offsetB;
      flat out vec2 alongA, alongB;
      void main() {
        vec2 fixedPoint = endpoint.xy;
        vec2 axis = fixedPoint - hub;
        float span = length(axis);
        vec2 normal = vec2(-axis.y, axis.x) / max(span, 0.0001);
        // Same directed compact quadratic as compactControlPoint(). Work in
        // device pixels relative to the camera to retain subpixel precision.
        vec2 control = 0.5*(hub + fixedPoint) + normal * sign(endpoint.z) * min(28.*zoom,span*.08);
        vec2 a = hub + normalize(control-hub)*abs(endpoint.z);
        vec2 b = fixedPoint + normalize(control-fixedPoint)*endpoint.w;
        float t = float(gl_VertexID/2)/steps;
        vec2 left = mix(a,control,t), right = mix(control,b,t);
        vec2 tangent = normalize(right-left);
        distanceAcross = (float(gl_VertexID%2)*2.-1.)*(.375*zoom+1.);
        vec2 p = mix(left,right,t) + vec2(-tangent.y,tangent.x)*distanceAcross;
        alongA = normalize(control-a);
        alongB = normalize(b-control);
        if (t==0.) p -= alongA*(.375*zoom+1.);
        if (t==1.) p += alongB*(.375*zoom+1.);
        offsetA = p-a;
        offsetB = p-b;
        gl_Position = vec4((2.*p/size-1.)*vec2(1.,-1.),0.,1.);
      }`;
    const fragment = `
      precision highp float;
      in float distanceAcross;
      in vec2 offsetA, offsetB;
      flat in vec2 alongA, alongB;
      uniform float zoom, lightInk;
      out vec4 color;
      void main() {
        float r=.375*zoom;
        float alpha=clamp(min(r,distanceAcross+.5)-max(-r,distanceAcross-.5),0.,1.);
        if (dot(offsetA,alongA)<0.) alpha=clamp(r+.5-length(offsetA),0.,1.);
        if (dot(offsetB,alongB)>0.) alpha=clamp(r+.5-length(offsetB),0.,1.);
        color=vec4(mix(vec3(63.,72.,84.),vec3(201.),lightInk)/255.*alpha,alpha);
      }`;
    if (attach(gl.VERTEX_SHADER,vertex) && attach(gl.FRAGMENT_SHADER,fragment)) gl.linkProgram(program);
    return program;
  }
  function createFan(gl, program, stats) {
    if (!gl.getProgramParameter(program,gl.LINK_STATUS)) { gl.deleteProgram(program); return null; }
    const vao=gl.createVertexArray(), buffer=gl.createBuffer();
    if (!vao || !buffer) {
      gl.deleteVertexArray(vao); gl.deleteBuffer(buffer); gl.deleteProgram(program);
      return null;
    }
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0,4,gl.FLOAT,false,16,0);
    gl.vertexAttribDivisor(0,1);
    gl.bindVertexArray(null);
    gl.bindBuffer(gl.ARRAY_BUFFER,null);
    const uniform = key => gl.getUniformLocation(program,key);
    const hub=uniform('hub'), size=uniform('size'), zoom=uniform('zoom'), steps=uniform('steps');
    const lightInk=uniform('lightInk');
    let previous=null, firstInstance=0;
    function draw(batch,point,width,height,scale,light,first,instances) {
      gl.useProgram(program);
      gl.bindVertexArray(vao);
      if (previous!==batch) {
        gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
        const before=previous?.values, values=batch.values;
        if (before && previous.scale===batch.scale && previous.tx===batch.tx && previous.ty===batch.ty
          && values.length<=before.length && gl.bufferSubData) {
          let start=0, end=values.length;
          while (start<end && before[start]===values[start]) start++;
          while (end>start && before[end-1]===values[end-1]) end--;
          if (start<end) {
            gl.bufferSubData(gl.ARRAY_BUFFER,start*4,values,start,end-start);
            stats.fanBytes+=(end-start)*4;
          } else stats.fanReuses++;
        } else {
          gl.bufferData(gl.ARRAY_BUFFER,values,gl.STATIC_DRAW);
          stats.fanBytes+=values.byteLength;
        }
        gl.bindBuffer(gl.ARRAY_BUFFER,null);
        previous=batch;
      }
      // WebGL2 has no base-instance parameter. Rebase the endpoint
      // attribute in this VAO when only a subrange is visible.
      if (firstInstance!==first) {
        gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
        gl.vertexAttribPointer(0,4,gl.FLOAT,false,16,first*16);
        gl.bindBuffer(gl.ARRAY_BUFFER,null);
        firstInstance=first;
      }
      const count=Math.max(16,Math.ceil(16*Math.sqrt(scale)));
      gl.uniform2f(hub,point.x,point.y);
      gl.uniform2f(size,width,height);
      gl.uniform1f(zoom,scale);
      gl.uniform1f(lightInk,light ? 1 : 0);
      gl.uniform1f(steps,count);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE,gl.ONE_MINUS_SRC_ALPHA);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP,0,2*(count+1),instances);
      gl.disable(gl.BLEND);
      gl.bindVertexArray(null);
    }
    return {draw,clear(){previous=null;},park(){
      // Keep numeric endpoint bytes between gestures, never item or graph
      // references. The next gesture must compare freshly resolved endpoints.
      if (previous) previous={scale:previous.scale,tx:previous.tx,ty:previous.ty,values:previous.values};
    },dispose(){
      previous=null;
      gl.deleteVertexArray(vao); gl.deleteBuffer(buffer); gl.deleteProgram(program);
    }};
  }


  function create(graph, current, interactive, previewCamera, commitLocal) {
    const canvas = graph.get('canvas'), surface = canvas.get('el'), parent = surface.parentElement;
    const layer = surface.ownerDocument.createElement('canvas');
    layer.setAttribute('aria-hidden', 'true');
    layer.className = 'graph-gpu-scene';
    const gl = layer.getContext('webgl2', {alpha:true, premultipliedAlpha:true, depth:false,
      stencil:false, antialias:false, preserveDrawingBuffer:true });
    if (!gl) return null;
    const program = gl.createProgram();
    function shader(type, source) {
      const s = gl.createShader(type);
      gl.shaderSource(s, '#version 300 es\n' + source);
      gl.compileShader(s);
      gl.attachShader(program,s);
      gl.deleteShader(s);
    }
    // A pair of triangles shares a single resident, premultiplied image.
    // Transform in CSS coordinates; texture resolution stays at native DPR.
    shader(gl.VERTEX_SHADER, `
      uniform vec3 camera;
      out vec2 uv;
      void main() {
        uv = vec2(gl_VertexID & 1, gl_VertexID >> 1);
        vec2 pos = uv * camera.z + camera.xy;
        gl_Position = vec4(pos * vec2(2., -2.) + vec2(-1., 1.), 0., 1.);
      }`);
    shader(gl.FRAGMENT_SHADER, `
      precision highp float;
      uniform sampler2D scene;
      in vec2 uv;
      out vec4 color;
      void main() { color = texture(scene, uv); }`);
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program,gl.LINK_STATUS)) { gl.deleteProgram(program); return null; }
    const camera = gl.getUniformLocation(program,'camera'), texture = gl.createTexture();
    gl.useProgram(program);
    gl.bindTexture(gl.TEXTURE_2D,texture);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL,true);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR);
    const limit = gl.getParameter(gl.MAX_TEXTURE_SIZE);
    const stats = {uploads:0, frames:0, heldFrames:0, losses:0,fanUploads:0,fanFrames:0,fanInstances:0,fanSubranges:0,fanBytes:0,fanReuses:0};
    let owner=null, lost=false, wheel=null, timer=null, publishing=false;
    let fan, batch, linking, parallel;
    function prepareFan() {
      if (fan!==undefined || linking || lost || !gl.createVertexArray) return;
      parallel = gl.getExtension('KHR_parallel_shader_compile');
      linking = linkFan(gl);
      if (!linking) fan=null;
    }
    function finishFan() { batch=null; fan?.clear(); }
    function parkFan() { batch=null; fan?.park(); }
    function drawFan(ctx, groups, pivot, matrix, ratio, stroke = '#3f4854', offset = 0, count = groups.length) {
      if (offset<0 || count<=0 || offset+count>groups.length) return false;
      if ((stroke!=='#3f4854' && stroke!=='#c9c9c9') || !groups.length || !pivot || pivot.type!=='circle' || owner || wheel || lost
        || !current() || gl.isContextLost() || surface.width>limit || surface.height>limit) return false;
      if (!linking && fan===undefined) prepareFan();
      if (linking) {
        if (parallel && !gl.getProgramParameter(linking,parallel.COMPLETION_STATUS_KHR)) return false;
        fan=createFan(gl,linking,stats);
        linking=null;
      }
      if (!fan) return false;
      const scale=matrix[0]*ratio, tx=matrix[6]*ratio, ty=matrix[7]*ratio;
      const point={x:pivot.x*scale+tx,y:pivot.y*scale+ty};
      // A label entering the window can split the current run. Its
      // shorter contiguous span still lives in the same endpoint buffer.
      let first=batch?.pivot===pivot && batch.scale===scale && batch.tx===tx && batch.ty===ty
        ? batch.groups.indexOf(groups[offset]) : -1;
      // The G6 draw list is mutable. Snapshot only when uploading, and
      // compare the ordered range in place on subsequent pointer frames.
      if (first>=0 && first+count<=batch.groups.length) {
        for (let j=0;j<count;j++) if (batch.groups[first+j]!==groups[offset+j]) { first=-1; break; }
      } else first=-1;
      if (first<0) {
        first=0;
        const values=new Float32Array(count*4);
        let x0=Infinity, y0=Infinity, x1=-Infinity, y1=-Infinity, radius=0;
        for (let i=0;i<count;i++) {
          const item=groups[offset+i].get('item'), model=item.getModel();
          const from=model.source===pivot.id;
          if (!from && model.target!==pivot.id) return false;
          const other=graph.findById(from ? model.target : model.source)?.getModel();
          if (!other || other===pivot || other.type!=='circle') return false;
          const path=item.getKeyShape().attr('path'), a=path[0], b=path[1];
          const start=from ? [a[1],a[2]] : [b[3],b[4]], end=from ? [b[3],b[4]] : [a[1],a[2]];
          const r=Math.hypot(start[0]-pivot.x,start[1]-pivot.y);
          const s=Math.hypot(end[0]-other.x,end[1]-other.y);
          if (!(r>0 && s>0 && Number.isFinite(r+s))) return false;
          const x=other.x*scale+tx, y=other.y*scale+ty;
          x0=Math.min(x0,x); x1=Math.max(x1,x);
          y0=Math.min(y0,y); y1=Math.max(y1,y);
          radius=Math.max(radius,r,s);
          const j=4*i;
          values[j]=x; values[j+1]=y; values[j+2]=(from?1:-1)*r*scale; values[j+3]=s*scale;
        }
        // A quadratic lies in its control hull. Include the maximum bend,
        // both endpoint radii, the stroke and a guard for antialiasing.
        const pad=(radius+29)*scale+3;
        batch={pivot,scale,tx,ty,groups:groups.slice(offset,offset+count),values,x0,y0,x1,y1,pad};
        stats.fanUploads++;
      }
      if (layer.width!==surface.width || layer.height!==surface.height) {
        layer.width=surface.width; layer.height=surface.height;
        gl.viewport(0,0,layer.width,layer.height);
      }
      fan.draw(batch,point,layer.width,layer.height,scale,stroke==='#c9c9c9',first,count);
      gl.useProgram(program);
      if (gl.isContextLost() || gl.getError()!==gl.NO_ERROR) {
        finishFan();fan.dispose();fan=null;
        return false;
      }
      const x=Math.max(0,Math.floor(Math.min(batch.x0,point.x)-batch.pad));
      const y=Math.max(0,Math.floor(Math.min(batch.y0,point.y)-batch.pad));
      const w=Math.min(layer.width,Math.ceil(Math.max(batch.x1,point.x)+batch.pad))-x;
      const h=Math.min(layer.height,Math.ceil(Math.max(batch.y1,point.y)+batch.pad))-y;
      if (w>0 && h>0) {
        ctx.save();
        try { ctx.resetTransform();ctx.drawImage(layer,x,y,w,h,x,y,w,h); } finally { ctx.restore(); }
      }
      if (count<batch.groups.length) stats.fanSubranges++;
      stats.fanFrames++;
      stats.fanInstances+=count;
      return true;
    }


    function present(key, image, dx=0, dy=0, scale=1) {
      if (lost || gl.isContextLost() || !current() || !surface.width || !surface.height
        || surface.width>limit || surface.height>limit || image.width!==surface.width || image.height!==surface.height) return false;
      if (owner===key && key.image && layer.width===image.width && layer.height===image.height) {
        stats.heldFrames++;
        return true;
      }
      if (owner!==key) {
        if (owner) return false;
        if (layer.width!==image.width || layer.height!==image.height) {
          layer.width=image.width; layer.height=image.height;
          gl.viewport(0,0,image.width,image.height);
        }
        gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,image);
        if (gl.getError()!==gl.NO_ERROR || gl.isContextLost()) return false;
        stats.uploads++;
        owner=key;
        parent.appendChild(layer);
      } else if (image.width!==layer.width || image.height!==layer.height) return false;
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform3f(camera,dx/graph.getWidth(),dy/graph.getHeight(),scale);
      gl.drawArrays(gl.TRIANGLE_STRIP,0,4);
      stats.frames++;
      if (key.image) stats.heldFrames++;
      else surface.style.opacity='0';
      return true;
    }
    function release(key=owner) {
      if (!owner || owner!==key) return;
      if (owner.image && owner.image.width===surface.width && owner.image.height===surface.height) {
        // Restore a complete G6 backing store before native dirty paint,
        // export, focus changes, interruption or WebGL context loss.
        const ctx=canvas.get('context');
        ctx.save();
        try {
          ctx.resetTransform();
          ctx.globalCompositeOperation=owner.direct?'copy':'destination-over';
          ctx.drawImage(owner.image,0,0);
          if (owner.direct) {
            // Drop the final transient foreground, then rebuild G6's live
            // damage bounds at the actual pointer/cancellation position.
            ctx.globalCompositeOperation='source-over';
            const m=owner.matrix, r=canvas.getPixelRatio();
            ctx.setTransform(m[0]*r,m[1]*r,m[3]*r,m[4]*r,m[6]*r,m[7]*r);
            for (const group of owner.groups) if (!group.destroyed && group.get('visible')!==false) group.draw(ctx);
          }
        } finally { ctx.restore(); }
      } else surface.style.opacity='';
      owner.detail?.remove();
      layer.remove();
      owner=null;
    }
    function stop(commit=false) {
      clearTimeout(timer);
      const pending=wheel;
      wheel=null;
      if (pending && previewCamera && current()) previewCamera();
      if (pending?.selection) pending.selection.style.transform='';
      // On cancellation or a round trip to the original scale, a native
      // draw suppressed behind the preview still needs its scheduled frame.
      const resume = () => {
        release();
        if (pending && current() && canvas.get('refreshElements')?.length) graph.paint();
      };
      if (!commit || !pending || !current() || !interactive() || owner!==pending) { resume(); return; }
      const {matrix,dx,dy,scale}=pending;
      const group=graph.get('group'), live=group.getMatrix();
      if (!live || live.some((v,i)=>v!==matrix[i]) || (scale===1 && !dx && !dy)) { resume(); return; }
      const next=matrix.slice();
      for (const i of [0,1,3,4]) next[i]*=scale;
      next[6]=matrix[6]*scale+dx; next[7]=matrix[7]*scale+dy;
      publishing=true;
      try {
        if (pending.local && commitLocal) commitLocal(next);
        else group.setMatrix(next);
        graph.emit('viewportchange',{action:'zoom',matrix:next});
        graph.emit('wheelzoom',{matrix:next});
        graph.paint();
      } finally {
        publishing=false;
        // Keep the last preview visible until the native draw has run.
        root.requestAnimationFrame(()=>release(pending));
      }
    }
    function showDetail(scale,dx,dy) {
      const render = root.FundsGraphViewport?.drawZoomDetail;
      let ready=false;
      if (render && wheel.groups) {
        if (!wheel.detail) {
          const detail=surface.ownerDocument.createElement('canvas');
          detail.className='graph-gpu-scene';
          detail.setAttribute('aria-hidden','true');
          detail.width=surface.width; detail.height=surface.height;
          wheel.detail=detail;
        }
        const ctx=wheel.detail.getContext('2d');
        ready=ctx && render(graph,ctx,wheel,scale,dx,dy);
      }
      if (wheel.local) {
        if (!ready) return false;
        if (!owner) {
          owner=wheel;
          parent.appendChild(wheel.detail);
          surface.style.opacity='0';
        }
        stats.frames++;
        return true;
      }
      if (ready && layer.parentElement) layer.replaceWith(wheel.detail);
      else if (!ready && wheel.detail?.parentElement) wheel.detail.replaceWith(layer);
    }
    // Chromium can truncate WheelEvent.clientX/Y to integers. At a
    // 300x zoom ratio one lost fraction can move the account offscreen.
    // Reuse only a matching primary sample from this live drawing surface.
    let cursorX=NaN, cursorY=NaN;
    function clearCursor() { cursorX=cursorY=NaN; }
    function rememberCursor(event) {
      if (event.target!==surface || event.pointerType!=='mouse' || event.isPrimary===false || event.buttons) {
        clearCursor();return;
      }
      cursorX=event.clientX;cursorY=event.clientY;
    }
    function zoom(event) {
      if (!event.deltaY || event.defaultPrevented || !current() || !interactive()) return;
      if (!wheel) {
        const local=graph.getZoom()>.1;
        // A second burst can arrive after commit but before the old
        // preview's release frame. A local redraw uses live geometry, so it
        // need not wait for (or re-zoom) the old backing store.
        if (local && owner && !owner.image && !publishing) release(owner);
        if (owner || (local ? !previewCamera : canvas.get('refreshElements')?.length)) return;
        const matrix=graph.get('group').getMatrix();
        if (!matrix) return;
        wheel={local,matrix:matrix.slice(),scale:1,dx:0,dy:0,
          selection:parent.querySelector?.('.graph-selection-layer')};
      }
      const r=surface.getBoundingClientRect();
      const precise=event.target===surface && Math.trunc(cursorX)===event.clientX && Math.trunc(cursorY)===event.clientY;
      if (!precise) clearCursor();
      const x=(precise?cursorX:event.clientX)-r.left, y=(precise?cursorY:event.clientY)-r.top;
      const base=wheel.matrix[0], prev=wheel.scale;
      // Preserve the existing 100px wheel notch. High-resolution trackpads
      // emit fractions and Chromium can combine consecutive notches.
      const steps=event.deltaMode===0
        ? Math.max(-4,Math.min(4,event.deltaY/(event.ctrlKey ? 10 : 100)))
        : Math.sign(event.deltaY);
      const scale=Math.max(graph.get('minZoom'),Math.min(graph.get('maxZoom'),
        base*prev*Math.pow(.9,steps)))/base;
      const factor=scale/prev, dx=x+(wheel.dx-x)*factor, dy=y+(wheel.dy-y)*factor;
      // Newly exposed pixels cannot come from a cropped source. Fall back
      // to the geometry renderer, including when reversing zoom direction.
      const outside=dx>.001 || dy>.001 || dx+graph.getWidth()*scale<graph.getWidth()-.001
        || dy+graph.getHeight()*scale<graph.getHeight()-.001;
      if (!wheel.local && outside && wheel.complete===undefined) {
        const bounds=graph.get('group').getCanvasBBox();
        wheel.complete=interactive(true) && bounds.minX>=1 && bounds.minY>=1
          && bounds.maxX<graph.getWidth()-1 && bounds.maxY<graph.getHeight()-1;
      }
      // A cropped reading window cannot supply the pixels revealed by a
      // zoom-out. Draw from world geometry, including newly entering items.
      if (!wheel.local && ((outside && !wheel.complete) || !present(wheel,surface,dx,dy,scale))) {
        stop(true); return;
      }
      if (previewCamera) wheel.groups=previewCamera(scale,dx,dy,wheel.matrix,wheel.local);
      else if (wheel.selection) wheel.selection.style.transform = `translate(${dx}px,${dy}px) scale(${scale})`;
      if (showDetail(scale,dx,dy)===false) { stop(true); return; }
      event.preventDefault();
      event.stopImmediatePropagation();
      Object.assign(wheel,{dx,dy,scale});
      clearTimeout(timer);
      timer=setTimeout(()=>stop(true),100);
    }
    function lostContext() { finishFan(); lost=true; stats.losses++; stop(); }
    function invalidate() { if (!publishing) stop(); }
    function commitWheel() { clearCursor(); if (wheel) stop(true); }
    function dispose() {
      stop();
      layer.removeEventListener('webglcontextlost',lostContext);
      parent.removeEventListener('wheel',zoom,true);
      parent.removeEventListener('pointermove',rememberCursor,true);
      parent.removeEventListener('pointerleave',clearCursor,true);
      parent.removeEventListener('pointercancel',clearCursor,true);
      root.removeEventListener?.('blur',clearCursor);
      parent.removeEventListener('pointerdown',commitWheel,true);
      parent.removeEventListener('keydown',commitWheel,true);
      finishFan(); fan?.dispose();
      if (linking) gl.deleteProgram(linking);
      gl.deleteTexture(texture);
      gl.deleteProgram(program);
    }
    layer.addEventListener('webglcontextlost',lostContext);
    parent.addEventListener('wheel',zoom,{capture:true,passive:false});
    parent.addEventListener('pointermove',rememberCursor,true);
    parent.addEventListener('pointerleave',clearCursor,true);
    parent.addEventListener('pointercancel',clearCursor,true);
    root.addEventListener?.('blur',clearCursor);
    parent.addEventListener('pointerdown',commitWheel,true);
    parent.addEventListener('keydown',commitWheel,true);
    return {stats,present,release,stop,dispose,invalidate,prepareFan,drawFan,finishFan,parkFan, get zooming(){return !!wheel;},
      get settling(){return !!owner && !owner.image && !wheel;}};
  }
  root.FundsGraphGPU=Object.freeze({create});
})(window);
