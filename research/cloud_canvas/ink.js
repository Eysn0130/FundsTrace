// Synthetic diagnostic, never installed in a timed page. Observe the actual
// G6 fillText calls in a clean paint. Keep the pre-fill backdrop including any
// halo and compare the final bitmap with the moment each line was filled.
() => {
  const g=state.graph,c=g.get('canvas'),el=c.get('el'),ctx=c.get('context');
  if (ctx.canvas!==el || G6.version!=='4.8.19') throw Error('unexpected renderer');
  const {width:w,height:h}=el, mask=document.createElement('canvas');
  const pen=mask.getContext('2d',{willReadFrequently:true});
  const layers=[];
  for(let e=el;e;e=e.parentElement) {
    const style=getComputedStyle(e);
    layers.unshift({color:style.backgroundColor,grid:style.backgroundImage!=='none'});
  }
  pen.fillStyle='white';
  pen.fillRect(0,0,1,1);
  for (const layer of layers) {
    pen.fillStyle=layer.color; pen.fillRect(0,0,1,1);
  }
  const paper=Array.from(pen.getImageData(0,0,1,1).data.slice(0,3));
  function luminance(buf,i) {
    const a=buf[i+3]/255;
    const channel=j=>{
      const v=(buf[i+j]*a+paper[j]*(1-a))/255;
      return v<=.04045?v/12.92:((v+.055)/1.055)**2.4;
    };
    return .2126*channel(0)+.7152*channel(1)+.0722*channel(2);
  }
  function contrast(a,b) {return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);}
  const snapshot=()=>ctx.getImageData(0,0,w,h).data;
  function differences(a,b) {
    let count=0;
    for(let i=0;i<a.length;i+=4)
      if (a[i]!==b[i] || a[i+1]!==b[i+1] || a[i+2]!==b[i+2] || a[i+3]!==b[i+3]) count++;
    return count;
  }
  const native=ctx.fillText,prior=Object.getOwnPropertyDescriptor(ctx,'fillText');
  const lines=[], words=[], cells=new Set();
  let shared=0;
  function track(text,x,y,...rest) {
    const m=this.getTransform(),size=this.measureText(text);
    if (m.b!==0 || m.c!==0 || !(m.a>0 && m.d>0) || rest.length && size.width>rest[0])
      throw Error('unexpected line transform');
    const l=Math.max(0,Math.floor((x-size.actualBoundingBoxLeft)*m.a+m.e)-2);
    const r=Math.min(w,Math.ceil((x+size.actualBoundingBoxRight)*m.a+m.e)+2);
    const t=Math.max(0,Math.floor((y-size.actualBoundingBoxAscent)*m.d+m.f)-2);
    const b=Math.min(h,Math.ceil((y+size.actualBoundingBoxDescent)*m.d+m.f)+2);
    if (l>=r || t>=b || !String(text).trim()) return native.apply(this,arguments);
    const width=r-l,height=b-t, area=()=>this.getImageData(l,t,width,height).data;
    const before=area();
    native.apply(this,arguments);
    const after=area();
    // Rasterize the same line on clear paper to distinguish fully covered
    // pixels from antialiased fringes. Preserve subpixel origin and DPR.
    mask.width=width; mask.height=height;
    for(const key of ['font','textAlign','textBaseline','direction','fontKerning','fontStretch',
          'fontVariantCaps','letterSpacing','textRendering','wordSpacing']) pen[key]=this[key];
    pen.setTransform(m.a,0,0,m.d,m.e-l,m.f-t);
    pen.fillText(text,x,y,...rest);
    const coverage=pen.getImageData(0,0,width,height).data;
    const sites=[];
    for(let j=0;j<width*height;j++) {
      const i=j*4;
      if (coverage[i+3]<192) continue;
      const pos=(t+Math.floor(j/width))*w+l+j%width;
      if (cells.has(pos)) shared++;
      cells.add(pos);
      sites.push({pos,old:luminance(before,i),ink:luminance(after,i)});
    }
    words.push(String(text));
    lines.push({sites,l,t});
  }
  const paint=()=>{c._clearFrame(); c._drawAll();};
  const live=snapshot();
  try {
    Object.defineProperty(ctx,'fillText',{configurable:true,value:track});
    paint();
  } finally {
    if (prior) Object.defineProperty(ctx,'fillText',prior);
    else delete ctx.fillText;
  }
  const observed=snapshot();
  paint();
  const clean=snapshot();
  const values=[],examples=[],emptyAt=[],dirty=[w,h,0,0];
  let liveLow=0,liveWeak=0,liveAltered=0,worstChannel=0;
  for(let i=0;i<clean.length;i+=4) {
    let delta=0;
    for(let j=0;j<4;j++) delta=Math.max(delta,Math.abs(clean[i+j]-live[i+j]));
    if(!delta) continue;
    worstChannel=Math.max(worstChannel,delta);
    const x=(i/4)%w,y=Math.floor(i/4/w);
    dirty[0]=Math.min(x,dirty[0]);dirty[1]=Math.min(y,dirty[1]);
    dirty[2]=Math.max(x,dirty[2]);dirty[3]=Math.max(y,dirty[3]);
  }
  let altered=0,empty=0,dim=0,weak=0,low=0,least=Infinity;
  const pct=(v,q)=>v.length?v[Math.ceil(q*v.length)-1]:null;
  const round=x=>Number.isFinite(x)?Number(x.toFixed(3)):null;
  for(const {sites,l,t} of lines) {
    if (!sites.length) {empty++;if(emptyAt.length<6) emptyAt.push([l,t]);continue;}
    const row=[];
    for(const {pos,old,ink} of sites) {
      const end=luminance(clean,pos*4);
      const value=contrast(old,end),previous=luminance(live,pos*4);
      if(contrast(old,previous)<3) liveLow++;
      if(contrast(old,previous)<4.5) liveWeak++;
      if(Math.abs(ink-previous)>.05) liveAltered++;
      row.push(value);values.push(value);
      if (Math.abs(ink-end)>.05) altered++;
      if (value<3) low++;
      if (value<4.5) weak++;
    }
    row.sort((a,b)=>a-b);
    const median=pct(row,.5);
    least=Math.min(least,median);
    if (median<4.5) {
      dim++;
      if (examples.length<6) examples.push({l,t,median:round(median)});
    }
  }
  values.sort((a,b)=>a-b);
  return {paper,pattern:layers.some(x=>x.grid),ratio:w/g.getWidth(),lines:lines.length,
    empty,dim,least:round(least),p10:round(pct(values,.1)),median:round(pct(values,.5)),
    samples:values.length,low,weak,altered,shared,examples,words:words.sort(),
    liveLow,liveWeak,liveAltered,emptyAt,worstChannel,dirty:worstChannel?dirty:null,
    liveDifference:differences(live,clean),observerDifference:differences(observed,clean)};
}
