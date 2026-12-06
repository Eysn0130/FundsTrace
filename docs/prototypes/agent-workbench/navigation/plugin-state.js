// UI-only workbench preview. Real DSH changes require a plugin/configuration owner.
const prefix='fundstrace.preview.dsh-plugins.v1/';
const changed='fundstrace-preview-plugin-changed';
export const pluginDefaults={
  agent:{depth:1,parallel:8,models:false},
  web:{search:'自动选择',fetch:'本机直接获取'},
  loop:{parallel:4},
  terminal:{timeout:30000,bytes:32768},
};

function keyOf(kind,id){return prefix+kind+'/'+encodeURIComponent(id)}
function save(kind,id,value){
  const key=keyOf(kind,id);
  if(value===null)localStorage.removeItem(key);
  else localStorage.setItem(key,JSON.stringify(value));
  window.dispatchEvent(new Event(changed));
}
function read(kind,id){
  const raw=localStorage.getItem(keyOf(kind,id));return raw===null?null:JSON.parse(raw);
}
function validConfig(id,value){
  const integer=(n,min)=>Number.isSafeInteger(n)&&n>=min;
  if(!value||typeof value!=='object'||!Object.hasOwn(pluginDefaults,id))return false;
  switch(id){
    case 'agent':return integer(value.depth,0)&&integer(value.parallel,1)&&typeof value.models==='boolean';
    case 'web':return ['自动选择','DeepSeek Search API'].includes(value.search)&&value.fetch==='本机直接获取';
    case 'loop':return integer(value.parallel,1);
    case 'terminal':return integer(value.timeout,1)&&integer(value.bytes,1);
  }
}
export function readPluginConfig(id){
  if(!Object.hasOwn(pluginDefaults,id))throw Error('未知插件配置');
  const saved=read('config',id);
  if(saved===null)return {...pluginDefaults[id]};
  if(!validConfig(id,saved))throw Error('插件配置无法读取');
  return Object.fromEntries(Object.keys(pluginDefaults[id]).map(key=>[key,saved[key]]));
}
export function writePluginConfig(id,value,previous){
  if(!validConfig(id,value))throw Error('请检查配置值');
  if(previous&&JSON.stringify(previous)!==JSON.stringify(readPluginConfig(id)))throw Error('配置已在其他窗口更改，请重新打开');
  save('config',id,Object.fromEntries(Object.keys(pluginDefaults[id]).map(key=>[key,value[key]])));
}
export function isPluginEnabled(pkg){return read('enabled',pkg)===true}
export function enablePlugin(pkg,enabled){save('enabled',pkg,enabled?true:null)}

export function pluginSources(kind){
  const start=prefix+kind+'/',values=[];
  for(let i=0;i<localStorage.length;i++){
    const key=localStorage.key(i);
    if(key?.startsWith(start)&&localStorage.getItem(key)==='true')values.push(decodeURIComponent(key.slice(start.length)));
  }
  return values.sort((a,b)=>a.localeCompare(b));
}
export function setPluginSource(kind,spec,add){
  if(!['index','package'].includes(kind)||!spec||spec.length>512||/[\u0000-\u001F\u007F]/.test(spec))throw Error('来源无效');
  if(kind==='index'||/^[a-z][a-z0-9+.-]*:\/\//i.test(spec)){
    let url;try{url=new URL(spec)}catch{throw Error('请输入有效地址')}
    if(kind==='index'&&!['https:','http:'].includes(url.protocol))throw Error('请输入 HTTP 或 HTTPS 索引地址');
    if(url.password||url.username||url.search)throw Error('请使用不含凭据和查询参数的地址');
  }
  save(kind,spec,add?true:null);
}
export function subscribePluginState(fn){
  const storage=e=>{if(e.storageArea===localStorage&&(e.key===null||e.key.startsWith(prefix)))fn()};
  window.addEventListener(changed,fn);window.addEventListener('storage',storage);
  return ()=>{window.removeEventListener(changed,fn);window.removeEventListener('storage',storage)};
}
