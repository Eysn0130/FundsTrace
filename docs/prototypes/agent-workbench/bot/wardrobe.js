/* Selected FundsTrace wardrobe, integrated from design 02. */
export function mountWardrobe(element){
const root=element.shadowRoot;
let visible=true;

const shapes=[
 ['圆球','M60 12C86 12 107 32 107 61S85 108 59 108 13 90 13 62 33 12 60 12Z'],
 ['鹅卵石','M58 20C85 15 107 31 108 58S91 101 62 104 13 91 12 69 25 26 58 20Z'],
 ['圆角方','M36 15Q58 12 85 15T106 39L107 85Q104 105 83 106L38 107Q16 105 14 82L15 41Q15 20 36 15Z'],
 ['胶囊','M38 31L79 25C99 23 111 38 111 59S96 93 76 95L38 97C18 97 9 86 10 64S22 34 38 31Z'],
 ['圆角三角','M50 19Q60 7 71 20L102 73Q117 99 90 102L31 103Q6 100 18 76Z'],
 ['圆角六边','M44 17L77 17Q87 18 94 27L107 48Q114 60 106 72L94 95Q89 104 76 105L43 105Q30 103 23 93L13 74Q6 62 13 50L26 29Q34 19 44 17Z'],
 ['云朵','M34 35Q37 10 62 21Q86 13 93 41Q111 45 110 66Q120 91 89 99Q76 113 57 102Q31 109 21 91Q1 85 9 64Q5 43 34 35Z'],
 ['水滴','M56 12Q64 2 72 19C89 47 107 65 103 85Q99 106 62 110Q28 109 19 89C10 65 38 45 56 12Z'],
 ['蛙形','M17 52C5 37 13 19 27 18Q41 15 50 31Q59 35 64 28Q76 9 92 18Q106 25 100 45Q113 58 106 77Q101 106 62 107Q25 110 14 90Q6 72 17 52Z']
];
shapes.push(
 ['圆心','M60 103Q48 96 25 69Q7 47 18 32Q34 10 60 35Q84 9 101 30Q117 49 93 75Z'],
 ['蝶结','M16 31Q26 8 55 34Q62 39 66 34Q94 10 104 35Q110 49 96 63Q110 87 101 95Q88 104 66 88Q58 83 52 89Q29 104 18 95Q8 85 23 63Q8 46 16 31Z'],
 ['豆芽','M51 34Q41 19 44 10Q59 8 64 25Q70 11 82 14Q84 25 72 35C112 46 113 95 79 105Q53 118 28 99Q6 80 17 56Q27 38 51 34Z'],
 ['花团','M47 17Q56 3 70 16Q85 8 93 26Q108 26 107 43Q119 55 108 68Q117 85 102 91Q98 107 79 103Q69 116 54 106Q36 114 29 101Q11 97 15 81Q3 72 13 57Q7 39 23 34Q26 17 41 21Z'],
 ['菱形','M51 15Q60 6 69 15L105 51Q114 60 105 70L69 105Q60 114 50 105L15 70Q6 60 15 51Z']
);
const faces=[
 ['平静',4,10,-15,4,10,-15],['专注',4,11,-3,4,11,3],['惊讶',6,8,0,6,8,0],['兴奋',6,11,8,6,11,-8],['开心',6,3,-14,6,3,14],['大笑',8,3,15,8,3,-15],['严肃',7,3,24,7,3,-24],['低落',4,7,-22,4,7,22],['害怕',6,12,0,6,12,0],['怀疑',4,8,9,5,3,-5],['困惑',3,8,-25,4,4,12],['好奇',4,9,-12,5,9,11],['得意',6,3,-18,4,9,-15],['害羞',3,7,16,3,7,12],['淡然',6,3,0,6,3,0],['困倦',6,2,9,6,2,-9]
];
const colors=[
 ['墨蓝','#374967'],['暖棕','#9d745f'],['陶红','#b95e65'],['柿橙','#d1875c'],['琥珀','#c8a65c'],['芽绿','#91ad56'],['浅青','#649d9a'],['循迹蓝','#558fd8'],['雾紫','#9686c3'],['藕粉','#bc859f'],['钢灰','#98a5b1'],['暖白','#ddd3bf']
];
const actions=[
 ['待机','·'],['思考','…'],['眨眼','⌁'],['睁眼','◉'],['提醒','!'],['通知','•'],['感叹','‼'],['休息','∿'],['蛋形','◒'],['六边形','⬡'],['播放','▷'],['环绕','↻'],['旋转','⟳'],['展开','✧'],['掠过','→']
];

const profiles=[
 ['蓝砾',5,7,0],['芽蛙',8,5,1],['紫团',3,8,0],['暖石',4,11,0],['追踪节点',2,7,2],['流向',1,6,3],['线索',3,7,2],['核证镜',0,8,4],['证链',2,0,2],['警务蓝',4,0,5],['账页',7,10,3],['案卷',2,10,6]
];
const specs={shape:shapes.map(x=>x[0]),face:faces.map(x=>x[0]),color:colors.map(x=>x[0]),glasses:['无','圆框','方框','半框','单镜'],decor:['无','叶芽','节点','流线','镜环','银弧','琥珀点'],texture:['细哑光','软陶','绒面','缎光'],move:actions.map(x=>x[0])};
const sections={shape:'形状',face:'眼睛',glasses:'眼镜',decor:'配饰',texture:'纹理',move:'动作'};
const recommended=[0,1,4,5,7,9], key='fundstrace-avatar-wardrobe-v2';
const defaults=(i)=>({shape:profiles[i][1],face:0,color:profiles[i][2],glasses:0,decor:profiles[i][3],texture:0,move:0});
function validConfig(o){return Object.keys(specs).every(k=>Number.isInteger(o?.[k])&&o[k]>=0&&o[k]<specs[k].length)}
function initial(){
 let start={active:0,wardrobe:[...recommended],looks:profiles.map((_,i)=>defaults(i)),};
 try{
   const v=JSON.parse(localStorage.getItem(key));
   if(v&&Array.isArray(v.wardrobe)&&v.wardrobe.length>0&&v.wardrobe.length<=6&&new Set(v.wardrobe).size===v.wardrobe.length&&v.wardrobe.every(i=>Number.isInteger(i)&&i>=0&&i<profiles.length)&&v.wardrobe.includes(v.active)&&Array.isArray(v.looks)&&v.looks.length===profiles.length&&v.looks.every(validConfig))return v;
   const old=JSON.parse(localStorage.getItem('fundstrace-avatar-design-v1'));
   if(Array.isArray(old?.shortlist)){const ids=[...new Set(old.shortlist.filter(i=>Number.isInteger(i)&&i>=0&&i<profiles.length))].slice(0,6);if(ids.length){start.wardrobe=ids;start.active=ids.includes(0)?0:ids[0]}}
   if(old?.config){const o={...defaults(start.active),...old.config};if(validConfig(o))start.looks[start.active]=o}
 }catch{}
 return start;
}
let model=initial(),page='picker',section='shape',uid=0;
const $=q=>root.querySelector(q),dialog=$('#dialog'),host=$('#content');
const current=()=>model.looks[model.active];
const pencil='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="m5 15-1 5 5-1L20 8l-4-4Z M14.5 5.5l4 4"/></svg>';
$('.pencil').innerHTML=pencil;
const paths={
 glasses:['','<circle cx="46" cy="58" r="12"/><circle cx="75" cy="56" r="12"/><path d="M58 58q3-4 5-1"/>','<rect x="32" y="46" width="26" height="21" rx="5"/><rect x="63" y="44" width="26" height="21" rx="5"/><path d="M58 53h5"/>','<path d="M32 54q12-12 27-4m3-1q13-7 26 2m-29-1 4-1"/>','<circle cx="75" cy="55" r="13"/><path d="M87 60q-1 12 7 14"/>'],
 decor:['','<path d="M52 28Q43 11 60 8q5 12-8 20Z" fill="#7eaa6a"/>','<path d="m80 78 8-6 7 9" fill="none" stroke="#a5c6d6" stroke-width="2.5"/><g fill="#c6dce2"><circle cx="80" cy="78" r="3"/><circle cx="88" cy="72" r="3"/><circle cx="95" cy="81" r="3"/></g>','<path d="M30 82q18 8 33 1t27-1" fill="none" stroke="#c9dce0" opacity=".65" stroke-width="3.2"/>','<ellipse cx="60" cy="60" rx="39" ry="38" fill="none" stroke="#c9cfec" opacity=".55" stroke-width="3"/>','<path d="M46 36q14-14 29-1" fill="none" stroke="#d1d8de" stroke-width="3"/>','<circle cx="83" cy="79" r="4" fill="#e1b273"/>']
};
function bot(v){
 const id='b'+ ++uid,h=colors[v.color][1],d=shapes[v.shape][1],f=faces[v.face];
 const hi=[33,26,41,56][v.texture],shadow=[50,43,53,63][v.texture],grain=[.07,.02,.16,.01][v.texture];
 const eye=(x,y,rx,ry,a)=>'<g transform="rotate('+a+' '+x+' '+y+')"><g class="eye"><ellipse cx="'+x+'" cy="'+y+'" rx="'+rx+'" ry="'+ry+'" fill="#151820"/><ellipse cx="'+(x-rx*.22)+'" cy="'+(y-ry*.54)+'" rx="'+rx*.24+'" ry="'+ry*.16+'" fill="#a0adb8" opacity=".7"/></g></g>';
 return '<svg class="art" data-color="'+h+'" viewBox="0 0 120 120" aria-hidden="true"><defs><radialGradient id="'+id+'g" cx="32%" cy="23%" r="83%"><stop stop-color="color-mix(in srgb,'+h+' '+(100-hi)+'%,white)"/><stop offset=".51" stop-color="'+h+'"/><stop offset="1" stop-color="color-mix(in srgb,'+h+' '+(100-shadow)+'%,#141c29)"/></radialGradient><pattern id="'+id+'t" width="3" height="3" patternUnits="userSpaceOnUse"><circle cx=".7" cy=".7" r=".42" fill="white"/><circle cx="2" cy="2" r=".34" fill="black"/></pattern></defs><g class="bot-motion"><path class="surface" fill="url(#'+id+'g)" d="'+d+'"/><path class="grain" opacity="'+grain+'" d="'+d+'" fill="url(#'+id+'t)"/>'+'<g class="trim">'+paths.decor[v.decor]+'</g><g class="eyes">'+eye(v.shape===8?42:49,57,f[1],f[2],f[3])+eye(75,55,f[4],f[5],f[6])+'</g><g class="glasses" fill="none" stroke="#222b34" stroke-width="2.7" stroke-linejoin="round" stroke-linecap="round">'+paths.glasses[v.glasses]+'</g></g></svg>'
}
function persist(){try{localStorage.setItem(key,JSON.stringify(model));return true}catch{return false}}
window.addEventListener('storage', e=>{
 if(e.key!==key || e.storageArea!==localStorage)return;
 model=initial();mini();if(dialog.open)render();
});
function mini(){
 $('#mini').innerHTML=bot(current());
 element.style.setProperty('--bot-color', colors[current().color][1]);
 syncStatus();
 resetTargets();
}

function goto(level){stop();page=level;section='shape';render()}
function markupHero(edit){return '<div id="hero" class="hero '+(edit?'heroedit':'')+'"><div id="big" role="button" tabindex="0" aria-label="点按头像互动">'+bot(current())+'</div><h2>'+profiles[model.active][0]+'</h2></div>'}
function focusOn(id){root.getElementById(id)?.focus({preventScroll:true})}
function activePick(i){if(model.active===i){goto('edit');getRig($('#big svg')).tap=performance.now()/1000;focusOn('back');return}model.active=i;const ok=persist();mini();render();focusOn('pick'+i);getRig($('#big svg')).tap=performance.now()/1000;$('#msg').textContent=ok?'已设为默认头像':'本页已选中，浏览器未保存'}
function picker(){
 host.innerHTML=markupHero(false)+'<div class="grid" id="tiles"></div><output class="msg" aria-live="polite" id="msg"></output>';
 const tiles=$('#tiles');
 for(const i of model.wardrobe){
  const active=i===model.active,card=document.createElement('div');card.className='tile'+(active?' active':'');
  const b=document.createElement('button');b.className='pick';b.id='pick'+i;b.dataset.idx=i;b.setAttribute('aria-pressed',active);b.setAttribute('aria-label',profiles[i][0]+(active?'，当前默认，编辑外观':'，设为默认'));
  b.innerHTML=bot(model.looks[i])+'<span class="caption">'+profiles[i][0]+'</span>';b.onclick=()=>activePick(i);card.append(b);
  if(active){const edit=document.createElement('button');edit.className='thumbedit';edit.setAttribute('aria-label','编辑'+profiles[i][0]);edit.innerHTML=pencil;edit.onclick=()=>activePick(i);card.append(edit)}
  tiles.append(card);
 }
 const add=document.createElement('button');add.className='catalog';add.id='more';add.innerHTML='<b>＋</b>常用库';add.onclick=()=>{goto('library');focusOn('back')};tiles.append(add);
}
function library(){
 host.innerHTML='<div class="grid managearea" id="library"></div><p class="audit">选择最多六款。当前默认款会保留在常用库中。</p><output class="msg" aria-live="polite" id="msg"></output>';
 profiles.forEach((p,i)=>{const b=document.createElement('button');b.className='manage';b.id='item'+i;b.setAttribute('aria-pressed',model.wardrobe.includes(i));b.setAttribute('aria-label',p[0]);b.innerHTML=bot(model.looks[i])+'<span class="caption">'+p[0]+'</span>';if(i===model.active)b.disabled=true;b.onclick=()=>{if(model.wardrobe.includes(i))model.wardrobe=model.wardrobe.filter(k=>k!==i);else if(model.wardrobe.length<6)model.wardrobe.push(i);else{$('#msg').textContent='已选六款，请先移除一款。';return}persist();render();focusOn('item'+i)};$('#library').append(b)});
}
function bindArrows(el){
 el.onkeydown=e=>{if(!['ArrowRight','ArrowDown','ArrowLeft','ArrowUp','Home','End'].includes(e.key))return;
 const buttons=[...el.querySelectorAll('[role=radio]')];let n=buttons.indexOf(root.activeElement);if(n<0)return;e.preventDefault();
 const newIndex=e.key==='Home'?0:e.key==='End'?buttons.length-1:(n+(['ArrowRight','ArrowDown'].includes(e.key)?1:-1)+buttons.length)%buttons.length;
 buttons[newIndex].click()}
}
function radios(group,prop){
 group.replaceChildren();specs[prop].forEach((name,i)=>{const b=document.createElement('button'),selected=current()[prop]===i;
 b.id=prop+i;b.className=prop==='color'?'sw':'option';b.setAttribute('aria-label',name);b.setAttribute('role','radio');b.setAttribute('aria-checked',selected);b.tabIndex=selected?0:-1;
 if(prop==='move')b.dataset.move=i;
 b.innerHTML=prop==='color'?'<span style="background:'+colors[i][1]+'"></span>':bot(prop==='move'?current():{...current(),[prop]:i})+'<span>'+name+'</span>';
 b.onclick=()=>{
   current()[prop]=i;const ok=persist();
   if(prop==='move'){
     for(const item of group.querySelectorAll('button')){const on=item===b;item.tabIndex=on?0:-1;item.setAttribute('aria-checked',String(on))}
     b.focus({preventScroll:true});play(i)
   }else{stop();mini();drawControls();focusOn(prop+i)}
   if(!ok)$('#notice').textContent='已预览，浏览器未保存'
 };
 group.append(b)});bindArrows(group)
}
// One animation renderer for the chooser, large preview and header avatar.
// Time is in seconds; artwork is expressed in the avatar's 120-unit viewBox.
const motionNames=['待机','思考','眨眼','睁眼','提醒','通知','感叹','休息','蛋形','六边形','播放','环绕','旋转','展开','掠过'];
const english=['Idle','Thinking','Wink','Wide eyes','Alert','Notification','Exclamation','Sleep','Egg','Hexagon','Play','Orbit','Swirl','Burst','Comet'];
const durations=[3.5,3.2,1.55,1.9,2.3,2.1,2.1,2.8,2.05,2.0,2.25,3.5,1.8,2.6,2.65];
const TAU=2*Math.PI,ns='http://www.w3.org/2000/svg';
const unit=x=>Math.max(0,Math.min(1,x));
function ease(x){x=unit(x);return x*x*(3-2*x)}
const mix=(a,b,t)=>a+(b-a)*t;
const round=x=>+x.toFixed(2);
const reducedMotion=matchMedia('(prefers-reduced-motion: reduce)');
const stillTimes=[.7,.9,.64,.8,.76,.78,.7,1.35,.9,.9,1.0,.95,.55,1.05,1.18];
const contours=new Map();
const egg='M60 9C76 9 103 47 103 75C103 97 85 110 60 110C32 110 17 95 17 75C17 47 43 9 60 9Z';
const triangle='M23 22Q20 9 34 15L99 49Q115 58 102 69L33 104Q20 111 21 95Z';
const mark='M53 25Q53 17 60 17Q67 17 67 25L64 70Q64 76 60 76Q56 76 56 70Z';
const dotPath='M60 50A10 10 0 1 1 59.99 50Z';
const circlePath='M60 13A47 47 0 1 1 59.99 13Z';
function points(path){
 if(contours.has(path))return contours.get(path);
 const probe=document.createElementNS(ns,'path');probe.setAttribute('d',path);
 const length=probe.getTotalLength(),count=64;
 let pts=Array.from({length:count},(_,i)=>probe.getPointAtLength(i*length/count));
 const area=pts.reduce((s,p,i)=>{const q=pts[(i+1)%count];return s+p.x*q.y-q.x*p.y},0);
 if(area<0)pts.reverse();
 const first=pts.reduce((b,p,i)=>Math.hypot(p.x-60,p.y)<Math.hypot(pts[b].x-60,pts[b].y)?i:b,0);
 pts=pts.slice(first).concat(pts.slice(0,first));contours.set(path,pts);return pts;
}
function blendPath(a,b,w,c,between=0){
 if(w<.002)return a;if(w>.998&&!c)return b;
 const k=points(a),v=points(b),other=c?points(c):v,p=k.map((a,i)=>[mix(a.x,mix(v[i].x,other[i].x,between),w),mix(a.y,mix(v[i].y,other[i].y,between),w)]);
 const mid=(a,b)=>round((a+b)/2);
 const tail=p[p.length-1];let d='M'+mid(tail[0],p[0][0])+' '+mid(tail[1],p[0][1]);
 p.forEach((pt,i)=>{const n=p[(i+1)%p.length];d+='Q'+round(pt[0])+' '+round(pt[1])+' '+mid(pt[0],n[0])+' '+mid(pt[1],n[1])});return d+'Z'
}
function attr(el,key,value){const s=String(value);if(el.getAttribute(key)!==s)el.setAttribute(key,s)}
function node(tag,props={}){const e=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(props))attr(e,k,v);return e}
const cache=new WeakMap();let sequence=0,rigs=[],frame=0,dirty=true,previous=0,selection=null;
const poseState={base:'idle',phase:'ready'};
const baseFor={ready:'idle',accepted:'working',resume:'working',thinking:'working',tool:'working',stream:'working',wait:'working',retry:'working',stop:'working',done:'idle',cancel:'idle',failed:'idle',lost:'idle',blocked:'idle',limit:'idle',interrupted:'idle',forked:'idle',unrecognized:'idle',rejected:'idle',rest:'sleeping'};
function getRig(svg){
 if(cache.has(svg))return cache.get(svg);
 const body=svg.querySelector('.bot-motion'),surface=svg.querySelector('.surface');
 const back=node('g',{'aria-hidden':true}),front=node('g',{'aria-hidden':true});svg.insertBefore(back,body);svg.append(front);
 const rig={svg,body,surface,grain:svg.querySelector('.grain'),eyes:svg.querySelector('.eyes'),eyeParts:[...svg.querySelectorAll('.eye')],decor:svg.querySelector('.trim'),glasses:svg.querySelector('.glasses'),path:surface.getAttribute('d'),color:svg.dataset.color,back,front,dots:[],arcs:[],gazeX:0,gazeY:0,aimX:0,aimY:0,tap:-100,accent:-100,birth:performance.now()/1000,phase:++sequence*.873};
 for(let i=0;i<10;i++){let e=node('circle',{opacity:0});front.append(e);rig.dots.push(e)}

 for(let i=0;i<4;i++){
  const pair=[back,front].map(l=>{const e=node('path',{fill:'none',stroke:rig.color,'stroke-linecap':'round','stroke-width':2.2,opacity:0});l.append(e);return e});rig.arcs.push(pair);
 }
 cache.set(svg,rig);return rig;
}
function motionPose(r,act,t,weight,clock,base,phase,dt){
 const w=weight,s=Math.sin,pi=Math.PI,phaseTime=clock+r.phase;
 let faceTurn=0,faceWidth=1,x=0,y=0,rot=0,sx=1,sy=1,eyeW=[1,1],eyeH=[1,1],face=1,opacity=1,target=r.path,shapeAmount=0,eyeX=0,eyeY=0;
 const dotSpecs=[],arcSpecs=[];
 function addDot(x,y,rad,alpha=1,fill=r.color,behind=false){dotSpecs.push([x,y,rad,alpha,fill,behind])}
 // An inclined ellipse split by depth keeps the body between rear and front arcs.
 function orbitRing(idx,angle,spin,alpha,rx=50,ry=16,fraction=.85){
  let paths=['',''],prev=-1;
  for(let j=0;j<44;j++){
   let q=spin-TAU*fraction*j/43,u=rx*Math.cos(q),v=ry*s(q);
   let X=60+u*Math.cos(angle)-v*s(angle),Y=60+u*s(angle)+v*Math.cos(angle);
   let z=s(q)>0?1:0;paths[z]+=(z===prev?'L':'M')+round(X)+' '+round(Y);prev=z
  }
  arcSpecs[idx]=[paths,alpha,2.2];
 }
 if(base==='sleeping'){
  sy=.91+.017*s(phaseTime*1.6);sx=1.025;y=4+.8*s(phaseTime*1.6);rot=3.5;eyeH=[.13,.14];
 }else if(base==='working'){
  if(phase==='wait'||phase==='stop'||phase==='retry'){y=.6*s(clock*2);rot=-2;eyeY=-1.5}
  else{y=-3.2*Math.pow(Math.max(0,s(phaseTime*3.3)),1.5);sx+=.017*s(phaseTime*3.3);sy-=.025*s(phaseTime*3.3);rot=2.5*s(phaseTime*2);eyeX=1.1*s(clock*3)}
 }else{
  sy+=.018*s(phaseTime*1.95);sx-=.009*s(phaseTime*1.95);y=.8*s(phaseTime*1.95);rot=1.4*s(phaseTime*1.0);
  eyeX=1.6*s(phaseTime*.87);eyeY=.65*s(phaseTime*1.24);
 }
 let blink=(phaseTime%4.75);if(base!=='sleeping'&&blink<.20){let h=1-.91*s(blink/.20*pi)**2;eyeH=[h,h]}
 if(phase==='stream'){y-=1.7*Math.pow((1+s(clock*3.8))/2,2);eyeX+=1.7*s(clock*2.6)}
 if(phase==='lost'){eyeH=[.65,.65];y=.55*s(clock*1.4);sx=sy=1;rot=-3}
 if(['failed','blocked','limit','interrupted'].includes(phase)){rot=-5;eyeY=2}
 if(phase==='done'&&clock-r.accent<.72){const q=unit((clock-r.accent)/.72);sy-=.07*s(pi*q);y+=2*s(TAU*q)}
 const setShape=(d)=>{target=d;shapeAmount=w};
 switch(act){
 case 0:break;
 case 1:{
  setShape(dotPath);face=1-w;
  const beat=j=>(1+Math.cos(t*6-j*1.55))/2;
  sx=mix(sx,.65+.32*beat(1),w);sy=mix(sy,.65+.32*beat(1),w);
  opacity=1-w*.46*(1-beat(1));
  for(const j of [0,2])addDot(60+(j-1)*25*w,60,(6.5+3.2*beat(j))*w,w*(.48+.52*beat(j)));
  break}
 case 2:{
  const lid=w*ease((t-.48)/.10)*(1-ease((t-.67)/.23));
  eyeH[1]=mix(eyeH[1],.10,lid);eyeW[1]+=.38*lid;rot-=3*w;eyeY-=w;break}
 case 3:eyeH=eyeH.map(h=>mix(h,1.5,w));eyeW=[1+.42*w,1+.42*w];eyeY-=4*w;rot+=4*w;sy+=.04*w;break;
 case 4:case 6:{
  setShape(mark);face=1-w;rot+=act===4?w*(12+3*s(t*4)):0;
  x+=act===4?9*w*s(t*3):0; y+=act===4?-w*2:0;
  let dx=act===4?-8:0;addDot(60+x+dx*w,60+(30+y)*w,6.8*w,w);
  break}
 case 5:{
  eyeH=[1+.23*w,1+.23*w];eyeW=[1+.45*w,1+.45*w];eyeX+=3*w;eyeY-=3*w;rot-=4*w;
  addDot(94,31,(5+2.2*Math.exp(-t*2)*s(t*11))*w,w,'#8bc7ff');break}
 case 7:eyeH=eyeH.map(h=>mix(h,.12,w));sx+=.04*w;sy-=.09*w;y+=w*(4+.8*s(t*2.2));rot+=5*w;break;
 case 8:setShape(egg);rot-=w*(9+1.5*s(t*3));eyeX+=4*w;eyeY+=3*w;break;
 case 9:setShape(shapes[5][1]);rot-=w*(7+2*s(t*2));eyeX+=4*w;eyeY+=2*w;break;
 case 10:setShape(triangle);rot+=w*(4*s(t*5)-6);x+=4*w*s(t*4);eyeX+=3*w;for(let j=0;j<2;j++)arcSpecs[j]=[[`M${15+j*3} ${50+j*13}q5 -2 10 -2`,''],w*(.5+.25*s(t*6+j)),1.5];break;
 case 11:{
  const tilt=-.42,q=t*2.6-.7;
  sx-=.22*w;sy-=.22*w;rot+=3*w*Math.cos(q);eyeX+=4*w*Math.cos(q);
  for(let j=0;j<2;j++){
   const a=q+j*pi,u=51*Math.cos(a),v=15*s(a),depth=s(a);
   orbitRing(j,tilt,a,(j?.30:.60)*w,51,15,j?.13:.25);
   arcSpecs[j][3]=r.color;
   addDot(60+u*Math.cos(tilt)-v*s(tilt),60+u*s(tilt)+v*Math.cos(tilt),(j?2.9:4.8)+depth,w,
    j?r.color:'color-mix(in srgb,'+r.color+' 66%,white)',depth<0);
  }
  break}
 case 12:{
  const p=t/durations[12],yaw=-.23*ease(p/.16)+(TAU+.37)*ease((p-.13)/.66)-.14*ease((p-.79)/.21);
  const near=Math.cos(yaw);
  sx*=1-.36*w*(1-Math.abs(near));y-=2*w*s(Math.PI*p);rot+=w*5*s(yaw);
  faceTurn=29*w*s(yaw);faceWidth=mix(1,Math.max(.12,Math.abs(near)),w);face=1-w*(1-ease((near+.08)/.36));
  break}
 case 13:{
  setShape(circlePath);const push=ease(t/.67);sx=mix(sx,.16,w*push);sy=mix(sy,.16,w*push);face=1-w*push;
  for(let j=0;j<9;j++){let q=(t*.68+j*.079)%1,a=j*TAU/9+.23,rad=(9+40*ease(q))*w;addDot(60+rad*Math.cos(a),60+rad*s(a),(.9+3.4*(1-q))*w,w*Math.sin(q*pi),j%3===1?'#a3c2ec':r.color)}break}
 case 14:{
  const position=u=>{
   const launch=ease((u-.30)/.34);
   return [-22*ease(u/.26)+51*launch-29*ease((u-.65)/.35),
    7*ease(u/.26)-15*launch-5*s(pi*launch)+8*ease((u-.65)/.35)];
  };
  const p=unit(t/durations[14]),[dx,dy]=position(p),speed=s(pi*unit((p-.30)/.34));
  x+=dx*w;y+=dy*w;sx=mix(sx,.59+.12*speed,w);sy=mix(sy,.63-.13*speed,w);rot-=w*(6+9*speed);eyeX+=3*w;
  for(let j=0;j<2;j++){
   let trail='';
   for(let n=0;n<=10;n++){const [a,b]=position(p-.17*n/10);
    trail+=(n?'L':'M')+round(53+a)+' '+round(61+b+4*j)}
   arcSpecs[j]=[[trail,''],w*speed*(j?.30:.67),j?1.6:3.1,r.color];
  }
  break}
 }
 let tap=clock-r.tap;
 if(tap>=0&&tap<.76){
  let crouch=Math.exp(-(((tap-.075)/.052)**2)),hop=Math.sin(Math.PI*unit((tap-.12)/.38)),land=Math.exp(-(((tap-.52)/.07)**2));
  y+=3*crouch-10*hop+2*land;sy+=-.12*crouch+.055*hop-.09*land;sx+=.08*crouch-.025*hop+.07*land;rot+=4*hop
 }
 let lag=1-Math.exp(-dt*12);r.gazeX+=lag*(r.aimX-r.gazeX);r.gazeY+=lag*(r.aimY-r.gazeY);
 // Keep transitions continuous even when a second action interrupts the first.
 let dissolve=1;
 if(r.previousPose){dissolve=ease((clock-r.changedAt)/.19);attr(r.previousPose,'opacity',round(1-dissolve));if(dissolve>=1){r.previousPose.remove();r.previousPose=null}}
 let p=blendPath(r.path,target,shapeAmount);attr(r.surface,'d',p);attr(r.grain,'d',p);
 attr(r.body,'transform',`translate(${round(x)} ${round(y)}) translate(60 60) rotate(${round(rot+r.gazeX*.48*face)}) scale(${round(sx)} ${round(sy)}) translate(-60 -60)`);
 attr(r.body,'opacity',round(opacity*dissolve));[r.eyes,r.decor,r.glasses].forEach(e=>attr(e,'opacity',round(face)));
 const plane=faceTurn||faceWidth!==1?`translate(${round(60+faceTurn)} 0) scale(${round(faceWidth)} 1) translate(-60 0)`:'';
 for(const part of [r.decor,r.glasses])attr(part,'transform',plane);
 attr(r.eyes,'transform',plane+` translate(${round((r.gazeX+eyeX)*face)} ${round((r.gazeY+eyeY)*face)})`);
 r.eyeParts.forEach((e,j)=>{let t=round(eyeW[j])+' '+round(eyeH[j]);if(e.style.scale!==t)e.style.scale=t});
 r.dots.forEach((e,i)=>{const d=dotSpecs[i];if(d){const layer=d[5]?r.back:r.front;if(e.parentNode!==layer)layer.append(e);d[3]*=dissolve;['cx','cy','r','opacity','fill'].forEach((k,j)=>attr(e,k,typeof d[j]==='number'?round(d[j]):d[j]))}else attr(e,'opacity',0)});
 r.arcs.forEach((pair,i)=>pair.forEach((e,layer)=>{const a=arcSpecs[i];if(a&&a[0][layer]){attr(e,'d',a[0][layer]);attr(e,'opacity',round(a[1]*dissolve));attr(e,'stroke-width',a[2]);attr(e,'stroke',a[3]||r.color)}else attr(e,'opacity',0)}));
}
function present(r,i,elapsed,now,base='idle',phase='ready',dt=.033,mini=false){
 const d=durations[i];const w=i===0?0:ease(elapsed/.34)*ease((d-elapsed)/.36);
 motionPose(r,i,elapsed,w,now,base,phase,dt)
}
function resetTargets(){dirty=true;if(!frame&&visible&&!document.hidden)frame=requestAnimationFrame(tick)}
function tick(ms){
 const still=reducedMotion.matches;
 frame=still?0:requestAnimationFrame(tick);if(!still&&ms-previous<32)return;const dt=Math.min(.12,(ms-previous)/1000);previous=ms;
 const now=ms/1000;
 if(dirty){
  rigs=[...(dialog.open?host:$('#launcher')).querySelectorAll('#big svg.art,.pick svg.art,.manage svg.art,[data-move] svg.art,#mini svg.art')].map(getRig);
  dirty=false
 }
 for(const r of rigs){
  if(!r.svg.isConnected)continue;
  const b=r.svg.closest('[data-move]'),large=r.svg.closest('#big'),hero=large||r.svg.closest('#mini');
  const mode=hero?poseState.base:'idle',phase=hero?poseState.phase:'ready';
  if(b){const i=Number(b.dataset.move),held=still||r.hover==null;
   if(held&&r.held)continue;
   r.held=held;
   const t=held?stillTimes[i]:(now-r.hover)%(durations[i]+.32);
   present(r,i,t,held?1:now,'idle','ready',dt,true)
  }else if(still){
   const i=large&&selection?selection.id:hero&&phase==='thinking'?1:0;
   if(r.previousPose){r.previousPose.remove();r.previousPose=null}
   r.gazeX=r.gazeY=r.aimX=r.aimY=0;
   present(r,i,stillTimes[i],1,mode,phase,dt);
  }else if(large&&selection){
   let t=now-selection.start,i=selection.id;
   if(t<durations[i])present(r,i,t,now,'idle','ready',dt);
   else{selection=null;feedback();motionPose(r,0,0,0,now,mode,phase,dt)}
  }else if(hero&&phase==='thinking'){
   let t=(now-r.birth)%durations[1];motionPose(r,1,t,1,now,mode,phase,dt)
  }else if(hero&&phase==='stream'){
   motionPose(r,0,0,0,now,'idle','stream',dt)
  }else{motionPose(r,0,0,0,now,mode,phase,dt)}
 }
}
function startClock(){
 cancelAnimationFrame(frame);frame=0;previous=0;resetTargets();
}
let previewEnd;
function stop(){clearTimeout(previewEnd);selection=null;resetTargets()}
function feedback(){
 const n=$('#notice');if(!n)return;
 n.textContent=selection?'试播 · '+motionNames[selection.id]:'';
}
function play(i){
 const now=performance.now()/1000, svg=$('#big svg');
 if(svg&&selection&&!reducedMotion.matches){const r=getRig(svg);r.previousPose?.remove();const layer=node('g',{'pointer-events':'none','aria-hidden':'true'});for(const e of [r.back,r.body,r.front])layer.append(e.cloneNode(true));r.svg.append(layer);r.previousPose=layer;r.changedAt=now}
 clearTimeout(previewEnd);selection={id:i,start:now};
 previewEnd=setTimeout(()=>{selection=null;feedback();resetTargets()},durations[i]*1000);
 const n=$('#notice');
 if(n)n.textContent='试播 · '+motionNames[i];
 if(svg)getRig(svg).tap=-100;
 resetTargets()
}
function scene(phase,{replay=false,keepPreview=false}={}){
 asleepFromIdle=false;if(!keepPreview)stop();poseState.phase=phase;if(phase!=='lost')poseState.base=baseFor[phase];const svg=$('#big svg');
 for(const target of [svg,$('#mini svg')])if(target){const r=getRig(target);r.birth=performance.now()/1000;r.accent=replay?-100:r.birth}
 syncStatus();feedback();armRest()
}

function liveGaze(e){
 if(e.pointerType==='touch'||!(e.target instanceof Element))return;
 const region=e.target.closest('[data-move],.pick,.manage,#hero,#launcher');
 const svg=region?.querySelector('svg.art');if(!svg)return;
 const r=getRig(svg),b=svg.getBoundingClientRect();if(!b.width)return;
 r.aimX=Math.max(-1,Math.min(1,(e.clientX-b.x-b.width/2)/(b.width*.5)))*4.8;
 r.aimY=Math.max(-1,Math.min(1,(e.clientY-b.y-b.height/2)/(b.height*.5)))*3.5;
}
function restGaze(e){
 if(!(e.target instanceof Element))return;
 const region=e.target.closest('[data-move],.pick,.manage,#hero,#launcher');if(!region||(e.relatedTarget instanceof Node&&region.contains(e.relatedTarget)))return;
 const svg=region.querySelector('svg.art');if(svg){const r=getRig(svg);
 if(e.type==='pointerout'){r.aimX=0;r.aimY=0;r.pointerPreview=false}else r.focusPreview=false;
 if(!r.pointerPreview&&!r.focusPreview)r.hover=null}
}
function sampleTile(e){if(!(e.target instanceof Element)||e.pointerType==='touch')return;const b=e.target.closest('[data-move]');if(!b||(e.relatedTarget instanceof Node&&b.contains(e.relatedTarget)))return;const r=getRig(b.querySelector('svg'));if(e.type==='focusin')r.focusPreview=true;else r.pointerPreview=true;r.hover=performance.now()/1000}
function tapAvatar(e){
 const region=e.target.closest('.pick,.manage,#hero,#launcher');if(!region)return;
 const svg=region.querySelector('svg.art');if(svg)getRig(svg).tap=performance.now()/1000;
}
root.addEventListener('pointermove',liveGaze,{passive:true});
root.addEventListener('pointerout',restGaze);root.addEventListener('focusout',restGaze);
root.addEventListener('pointerover',sampleTile);root.addEventListener('focusin',sampleTile);
root.addEventListener('pointerdown',tapAvatar);root.addEventListener('keydown',e=>{if(e.target.id==='big'&&['Enter',' '].includes(e.key)){e.preventDefault();tapAvatar(e)}});
document.addEventListener('visibilitychange',startClock);
reducedMotion.addEventListener('change',startClock);
function drawControls(){
 $('#big').innerHTML=bot(current());$('#settings').innerHTML='';
 Object.entries(sections).forEach(([k,name])=>{let b=document.createElement('button');b.id='s-'+k;b.textContent=name;b.setAttribute('aria-pressed',k===section);b.onclick=()=>{stop();section=k;drawControls();focusOn('s-'+k)};$('#settings').append(b)});
 const g=$('#opts');g.classList.toggle('movecards',section==='move');g.setAttribute('aria-label',sections[section]);radios(g,section);radios($('#colors'),'color');
 feedback();resetTargets();
}
function editor(){
 host.innerHTML=markupHero(true)+'<nav class="sections" id="settings" aria-label="编辑类别"></nav><div id="opts" class="choices" role="radiogroup"></div><div id="colors" role="radiogroup" aria-label="主色" class="palette"></div><div class="editorfoot"><output id="notice" aria-live="polite"></output></div>';
 drawControls();
}
function render(){
 $('#back').hidden=page==='picker';$('#back').style.display=page==='picker'?'none':'grid';
 $('#title').textContent=({picker:'选择默认头像',library:'管理常用头像',edit:'编辑头像外观'})[page];
 $('#status').textContent=page==='library'?model.wardrobe.length+' / 6':'';
 if(page==='picker')picker();else if(page==='library')library();else editor();resetTargets()
}
function returnPicker(){const was=page;goto('picker');focusOn(was==='library'?'more':'pick'+model.active)}
$('#back').onclick=returnPicker;$('#close').onclick=()=>dialog.close();
dialog.addEventListener('cancel',e=>{if(page!=='picker'){e.preventDefault();returnPicker()}});
dialog.addEventListener('close',()=>{stop();$('#launcher').focus({preventScroll:true})});
function launch(){goto('picker');dialog.showModal();focusOn('pick'+model.active)}
$('#launcher').onclick=launch;
let autoRestTimer=0,asleepFromIdle=false;
function armRest(){
 clearTimeout(autoRestTimer);
 if(!visible||asleepFromIdle||!['ready','done'].includes(poseState.phase)||document.hidden)return;
 autoRestTimer=setTimeout(()=>{if(selection){armRest();return}asleepFromIdle=true;poseState.base='sleeping';syncStatus();feedback();resetTargets()},60000);
}
function onPresence(){
 if(asleepFromIdle){asleepFromIdle=false;poseState.base=baseFor[poseState.phase];syncStatus();feedback();resetTargets()}
 if(['ready','done'].includes(poseState.phase))armRest();
}
document.addEventListener('pointerdown',onPresence);
document.addEventListener('keydown',onPresence);
root.addEventListener('pointermove',e=>{if(e.target.closest('#hero,#launcher'))onPresence()},{passive:true});
document.addEventListener('visibilitychange',()=>{if(document.hidden)clearTimeout(autoRestTimer);else armRest()});


const phaseLabels={ready:'就绪',accepted:'处理中',resume:'工具已返回',thinking:'思考中',tool:'执行工具中',stream:'正在回复',wait:'等待输入',retry:'重试中',stop:'正在停止',done:'已完成',cancel:'已取消',failed:'执行失败',lost:'连接待同步',blocked:'已阻止',limit:'已达输出上限',interrupted:'已中断',forked:'会话已分支',unrecognized:'终态待核',rejected:'请求未受理'};
function syncStatus(){
 const text=profiles[model.active][0]+' · '+(asleepFromIdle?'休眠 · ':'')+phaseLabels[poseState.phase];
 const launcher=$('#launcher');
 launcher.title=text+' · 选择默认头像';launcher.setAttribute('aria-label',launcher.title);
 element.dataset.phase=poseState.phase;element.dataset.pose=poseState.base;
}
mini();startClock();armRest();
return {
 base(){return poseState.base},
 setVisible(next){
  if(visible===next)return;
  visible=next;
  if(!visible && dialog.open)dialog.close();
  startClock();armRest();
 },
 state(phase,baseline=false,lastBase){
  if(!Object.hasOwn(phaseLabels,phase))return;
  if(phase==='lost')poseState.base=lastBase||'idle';
  scene(phase,{replay:baseline,keepPreview:true});
 },
 onPresence
};
}
