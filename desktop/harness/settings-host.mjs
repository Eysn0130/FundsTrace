// Loaded by DSH's profile patch only when FundsTrace owns the profile and child IPC.
import {createSessionHistory} from './session-history.mjs';
import {randomUUID} from 'node:crypto';
import {createRequire} from 'node:module';
import {lstatSync,mkdirSync,readFileSync,readdirSync,unlinkSync,writeFileSync} from 'node:fs';
import path from 'node:path';
import {homedir, userInfo} from 'node:os';

const channel = 'fundstrace.harness.settings.v1';
const fields = {
  fontSize:['ui-theme','fontSize'], codeFontSize:['ui-theme','codeFontSize'], terminalFontSize:['ui-theme','terminalFontSize'],
  textFontFamily:['ui-theme','textFontFamily'], codeFontFamily:['ui-theme','codeFontFamily'], terminalFontFamily:['ui-theme','terminalFontFamily'],
  transcriptView:['ui-chat','transcriptView'], collapseTiming:['ui-chat','collapseTiming'], foldedReplies:['ui-chat','foldedReplies'],
  performanceUsage:['ui-chat','performanceUsage'], developerTools:['ui-settings','enabled'], permission:['permission','defaultPreset'],
  language:['locale','preference'], busyAction:['ui-conversation','busyEnter'], linkOpening:['ui-chat','linkOpening'],
  defaultPreset:['agent-preset-registry','selectedDefault'], sessionLog:['session-log-deepseek','enabled'],
};
const labels = {
  compact:'精简',standard:'标准',detailed:'详细',verbose:'完整',completion:'回答结束后','next-input':'下一条消息时',
  all:'全部回复',final:'仅最终回复',queue:'排队发送',steer:'调整方向',sidebar:'侧边栏','new-tab':'新标签页',
  'read-only':'仅可查看','workspace-write':'案件内修改','danger-full-access':'完全权限',auto:'自动审查',
};
const presetNames = {standard:'标准模式',ptc:'PTC 模式',minimal:'极简模式',cordis:'创造模式'};
const safeId = value => typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(value) &&
  !['__proto__','prototype','constructor'].includes(value);
const own = (obj, key) => obj && Object.hasOwn(obj, key);
function fail(code = 'DSH_INVALID') { throw Object.assign(new Error(code), {code}); }
function textValue(value, max) { return typeof value === 'string' && value.length <= max && !/[\u0000-\u001F\u007F]/u.test(value); }
function schemaNode(row, parts) {
  const refs = row?.schema?.refs;
  let node = refs?.[row.schema.uid];
  for (const part of parts) node = refs?.[node?.type === 'object' ? node.dict?.[part] : node?.inner];
  return node;
}
function optionValues(row, parts) {
  const list = schemaNode(row, parts)?.list ?? [];
  return list.map(id => row.schema.refs[id]?.value).filter(value => typeof value === 'string');
}
function at(obj, parts) {
  for (const part of parts) obj = obj && Object.hasOwn(obj, part) ? obj[part] : undefined;
  return obj;
}
function visibleUrl(value) {
  if (!value) return '';
  try {
    const url = new URL(value);
    if (url.username || url.password || url.search || url.hash || !['http:','https:'].includes(url.protocol)) return '';
    return value;
  } catch { return ''; }
}
function capabilityState(ctx) {
  const rows = ctx.settings.describe({redactSecrets:true});
  return new Map(rows.map(row => [String(row.ns), row]));
}
function directory(ctx, rows) {
  const llm = ctx.get('llm');
  if (!llm) return [];
  const active = new Set(llm.listProviders().map(entry => entry.id));
  const items = llm.listConfigurableProviders();
  return items.filter(item =>
    safeId(item.provider) && (
      item.settingsNs === 'llm-deepseek' && item.provider === 'deepseek-official' && item.settingsPath.length === 0 ||
      item.settingsNs === 'llm-pi-ai' && item.settingsPath.length === 2 && item.settingsPath[0] === 'providers' && item.settingsPath[1] === item.provider
    ) && rows.has(item.settingsNs)
  ).map(item => ({...item, active:active.has(item.provider)}));
}
function providerProfile(entry, row) { return at(row.value, entry.settingsPath) ?? {}; }
function managedRef(id) { return id.toUpperCase().replace(/[^A-Z0-9]+/g, '_')+'_API_KEY'; }
function keyRef(entry, row) {
  // Only the credential actually bound to this adapter, or the adapter's conventional new reference.
  const ref = providerProfile(entry,row).apiKeyEnv;
  return typeof ref === 'string' && /^[A-Za-z][A-Za-z0-9_]{0,200}$/.test(ref) ? ref : managedRef(entry.provider);
}
const inheritable = {baseUrl:'baseURL', protocol:'api', models:'models', retryPolicy:'retryPolicy'};
const retryNumbers = ['maxRetries','initialDelayMs','maxDelayMs','jitterRatio'];
const retryPath = key => key === 'maxRetries' || key === 'retryableCodes' ? [key] : ['backoff',key];
function numericLimits(node) {
  return {min:node.meta?.min ?? 1, max:node.meta?.max ?? Number.MAX_SAFE_INTEGER,
    step:node.meta?.step===1 ? 1 : 'any'};
}
function modelProjection(model, inputKey, allowsReasoning) {
  if (typeof model === 'string') return {id:model,name:model};
  const out={id:model.id,name:model.name ?? model.id};
  for (const key of ['contextWindow','maxTokens']) if(Number.isSafeInteger(model[key]))out[key]=model[key];
  if(Array.isArray(model[inputKey]))out.inputTypes=model[inputKey].filter(x=>x==='text'||x==='image');
  if(allowsReasoning && model.reasoningEfforts===false)out.reasoningEfforts=false;
  else if(allowsReasoning && model.reasoningEfforts && typeof model.reasoningEfforts==='object'){
    out.reasoningEfforts=Object.fromEntries(Object.entries(model.reasoningEfforts)
      .filter(([level,wire])=>safeId(level) && (wire===null || textValue(wire,120))));
  }
  return out;
}
function projectRetry(policy) {
  if(!policy || typeof policy!=='object')return null;
  const out={};
  if(typeof policy.mode==='string')out.mode=policy.mode;
  for(const key of retryNumbers){
    const value=at(policy,retryPath(key));
    if(typeof value==='number'&&Number.isFinite(value)){
      if(key==='maxRetries')out.maxRetries=value;
      else (out.backoff??={})[key]=value;
    }
  }
  if(Array.isArray(policy.retryableCodes))out.retryableCodes=policy.retryableCodes.filter(c=>textValue(c,150));
  return out;
}
function retryBranches(row, path, basePolicy) {
  const refs=row.schema.refs;
  return (schemaNode(row,[...path,'retryPolicy'])?.list || []).flatMap(id=>{
    const branch=refs[id], mode=refs[branch.dict?.mode]?.value;
    if(typeof mode!=='string')return [];
    const fields={};
    for(const key of [...retryNumbers,'retryableCodes']){
      const node=retryPath(key).reduce((node,part)=>refs[node?.dict?.[part]],branch);
      if(!node)continue;
      const value=at(basePolicy,retryPath(key))??node.meta?.default;
      if(node.type==='number')fields[key]={type:'number',...numericLimits(node),default:value};
      else if(node.type==='array'){
        const options=(refs[node.inner]?.list||[]).map(id=>refs[id]?.value).filter(code=>typeof code==='string');
        fields[key]={type:'codes',options,default:Array.isArray(value)?value.filter(code=>textValue(code,150)):[]};
      }
    }
    return [{mode,fields}];
  });
}
function advancedProvider(row, path, kind, reportedBaseUrl='') {
  const current=at(row.value,path)??{},base=at(row.base,path)??{},user=at(row.user,path)??{};
  const owned = Object.fromEntries(Object.entries(inheritable).map(([id,key])=>[id,Boolean(own(user,key))]));
  const branchNode=schemaNode(row,[...path,'models','0','reasoningEfforts']);
  const refs=row.schema.refs;
  const dict=(branchNode?.list||[]).map(id=>refs[id]).find(node=>node?.type==='dict');
  const reasoningLevels=kind==='custom'?(refs[dict?.sKey]?.list||[]).map(id=>refs[id]?.value).filter(v=>typeof v==='string'):[];
  const inputKey=kind==='official'?'inputModalities':'input';
  const limits={};
  for(const key of ['contextWindow','maxTokens']){
    const node=schemaNode(row,[...path,'models','0',key]);
    if(node)limits[key]={...numericLimits(node),step:1,min:Math.max(1,node.meta?.min||1),
      default:current[key==='contextWindow'?'defaultContextWindow':kind==='official'?'maxTokens':'defaultMaxTokens']??null};
  }
  const retry=retryBranches(row,path,base.retryPolicy);
  return {owned,baseUrl:{editable:Boolean(schemaNode(row,[...path,'baseURL'])),default:visibleUrl(base.baseURL||reportedBaseUrl)},
    protocol:{options:kind==='custom'?optionValues(row,[...path,'api']):[],default:base.api??''},
    model:{limits,inputOptions:['text','image'],defaultInput:current.defaultInput??['text'],reasoningLevels,
      inherited:(base.models??[]).map(m=>modelProjection(m,inputKey,kind==='custom'))},
    retry:{branches:retry,defaultMode:base.retryPolicy?.mode??retry[0]?.mode,
      value:projectRetry(user.retryPolicy),effective:projectRetry(current.retryPolicy)}};
}
function checkNumber(value,limits){
  if(typeof value!=='number'||!Number.isFinite(value)||value<limits.min||value>limits.max||
    (limits.step===1&&!Number.isSafeInteger(value)))fail();
}
function retryValue(value,spec) {
  if(!value||typeof value!=='object'||Array.isArray(value))fail();
  const branch=spec.branches.find(b=>b.mode===value.mode);
  if(!branch)fail();
  const result={mode:branch.mode};
  for(const key of Object.keys(value))if(!['mode','maxRetries','backoff','retryableCodes'].includes(key))fail();
  if(own(value,'backoff')&&(!value.backoff||typeof value.backoff!=='object'||Array.isArray(value.backoff)||
    Object.keys(value.backoff).some(k=>!['initialDelayMs','maxDelayMs','jitterRatio'].includes(k))))fail();
  for(const key of [...retryNumbers,'retryableCodes']){
    const raw=at(value,retryPath(key));
    if(raw===undefined)continue;
    const field=branch.fields[key];
    if(!field)fail();
    if(field.type==='number'){
      checkNumber(raw,field);
      if(key==='maxRetries')result[key]=raw;
      else (result.backoff??={})[key]=raw;
    }else{
      if(!Array.isArray(raw)||!raw.length||raw.length>128||new Set(raw).size!==raw.length||
        !raw.every(v=>textValue(v,150)&&v.trim().length))fail();
      result.retryableCodes=[...raw];
    }
  }
  const lower=result.backoff?.initialDelayMs??branch.fields.initialDelayMs?.default;
  const upper=result.backoff?.maxDelayMs??branch.fields.maxDelayMs?.default;
  if(lower>upper)fail();
  return result;
}

// DSH exposes reference-updated but no credential revision or secret verifier.
function credentialClock(){
  const stamps=new Map();
  return {
    current(ref){if(!stamps.has(ref))stamps.set(ref,randomUUID());return stamps.get(ref)},
    changed(ref){if(stamps.has(ref))stamps.set(ref,randomUUID())},
  };
}
function usedByAnotherRoute(ctx,rows,id,ref) {
  return (ctx.get('llm')?.listConfigurableProviders()??[]).some(entry=>{
    if(entry.provider===id)return false;
    const other=at(rows.get(entry.settingsNs)?.value,entry.settingsPath);
    return other?.apiKeyEnv===ref || entry.nativeAuth?.env?.includes(ref) ||
      (!other?.apiKeyEnv && managedRef(entry.provider)===ref);
  });
}
const ownRef = /^FUNDSTRACE_[A-F0-9]{32}_API_KEY$/;
const refName = value => typeof value === 'string' && /^[A-Za-z][A-Za-z0-9_]{0,200}$/.test(value);
const publicRef = value => refName(value) && /^[A-Z0-9_]+$/.test(value) && !ownRef.test(value);

// One immutable record per generated reference: other routes can be changed
// independently, and a later launch can prove who created a reference.
function credentialOwners(home) {
  const dir=path.join(home,'fundstrace-credential-owners');
  function entry(ref) {
    if(!ownRef.test(ref))return null;
    try{return lstatSync(dir).isDirectory()?path.join(dir,ref):null}catch{return null}
  }
  function isOwner(id,ref) {
    const file=entry(ref);
    if(!file)return false;
    try{
      const st=lstatSync(file);
      return st.isFile() && st.size<=170 && readFileSync(file,'utf8')==='1\n'+id+'\n';
    }catch{return false}
  }
  return {
    isOwner,
    reserve(id,ref){
      mkdirSync(dir,{recursive:true,mode:0o700});
      const file=entry(ref);
      if(!safeId(id)||!file)fail('DSH_UNAVAILABLE');
      writeFileSync(file,'1\n'+id+'\n',{encoding:'utf8',mode:0o600,flag:'wx'});
    },
    forget(id,ref){
      if(isOwner(id,ref))unlinkSync(entry(ref));
    },
  };
}
function containsRef(value,ref,exceptPath){
  if(value===ref)return exceptPath?.length!==0;
  if(value===null||typeof value!=='object')return false;
  return Object.entries(value).some(([k,child])=>containsRef(child,ref,
    exceptPath?.[0]===k ? exceptPath.slice(1) : undefined));
}
// A user override can be removed without touching independent readers. Only
// an unshared, generated file reference may also be erased from the store.
function sharedReference(ctx,rows,ref,owner){
  const ignore=owner?[...owner.settingsPath,'apiKeyEnv']:undefined;
  for(const row of rows.values()){
    const path=row.ns===owner?.settingsNs?ignore:undefined;
    if(containsRef(row.base,ref)||containsRef(row.user,ref,path)||containsRef(row.value,ref,path))return true;
  }
  return (ctx.get('llm')?.listConfigurableProviders()??[]).some(e=>e.nativeAuth?.env?.includes(ref));
}
function credentialValue(value){
  if(typeof value!=='string')fail();
  const clean=value.trim();
  if(!clean || clean.length>8192 || !/^[\x21-\x7E]+$/.test(clean) || /^[A-Z][A-Z0-9_]*=[^=]/.test(clean) ||
      ((clean[0]==='"'||clean[0]==="'") && clean.at(-1)===clean[0]))fail();
  return clean;
}
function credentialsFor(ctx){
  const service=ctx.get('credentials');
  if(!service)fail('DSH_UNAVAILABLE');
  return service;
}
async function retireOwned(ctx,owners,id,ref,unchanged=()=>true) {
  if(!owners.isOwner(id,ref))return false;
  const creds=credentialsFor(ctx),info=await creds.describe(ref);
  if(!unchanged()||sharedReference(ctx,capabilityState(ctx),ref))return false;
  if(!info.configured){owners.forget(id,ref);return true}
  if(info.source!=='file'||!info.writable)return false;
  await creds.unset(ref);
  owners.forget(id,ref);
  return true;
}
// Stage an application-owned key privately, then atomically bind all settings
// in one namespace revision. No settings change is required to compensate a
// failed CAS; the fresh reference cannot have been inherited from another route.
async function bindFresh(ctx,entry,revision,ops,value,owners,revisions,check=()=>{}) {
  const creds=credentialsFor(ctx),ref='FUNDSTRACE_'+randomUUID().replaceAll('-','').toUpperCase()+'_API_KEY';
  const info=await creds.describe(ref);
  if(info.configured||!info.writable)fail('DSH_UNAVAILABLE');
  owners.reserve(entry.provider,ref);
  try{
    try{await creds.set(ref,value)}catch{fail('DSH_CREDENTIAL_WRITE_FAILED')}
    check();
    await ctx.settings.mutate(entry.settingsNs,[...ops,{op:'set',path:[...entry.settingsPath,'apiKeyEnv'],value:ref}],revision);
  }catch(error){
    try{await retireOwned(ctx,owners,entry.provider,ref)}catch{fail('DSH_CREDENTIAL_CLEANUP_FAILED')}
    throw error;
  }
  revisions.changed(ref);
}
async function projectProviders(ctx,rows,entries,revisions,owners) {
  const credentials=ctx.get('credentials'),memo=new Map();
  function describe(ref){
    if(!credentials||!refName(ref))return undefined;
    if(!memo.has(ref))memo.set(ref,Promise.resolve().then(()=>credentials.describe(ref)).catch(()=>undefined));
    return memo.get(ref);
  }
  const result=await Promise.all(entries.map(async entry=>{
    const row=rows.get(entry.settingsNs),profile=providerProfile(entry,row);
    const kind=entry.settingsNs==='llm-deepseek'?'official':entry.declared?'custom':'catalog';
    const named=profile.apiKeyEnv,hasNamed=named!==undefined,validNamed=refName(named);
    const baseURLEnv=(entry.baseURLEnv??[]).filter(publicRef);
    const native=entry.nativeAuth;
    const authRefs=hasNamed?(validNamed?[named]:[]):(native?.env??[]).filter(ref=>refName(ref)&&!baseURLEnv.includes(ref));
    const refs=authRefs.filter(ref=>publicRef(ref)&&!/oauth/i.test(ref));
    const infos=await Promise.all(authRefs.map(describe));
    const found=infos.find(info=>info?.configured);
    const key=keyRef(entry,row),keyInfo=await describe(key);
    const source=!found?null:found.source==='file'?'managed':found.source==='env'?'environment':'external';
    const oauthOnly=!hasNamed&&native?.oauth===true&&!native.env?.length;
    const required=hasNamed || kind==='official' || profile.api==='google-generative-ai';
    let state;
    if(hasNamed)state=!validNamed||!infos[0]?'unknown':found?'configured':'missing';
    else if(authRefs.length||native?.oauth)state='external';
    else if(required)state='missing';
    else state='optional';
    const canSet=Boolean(!oauthOnly && (!hasNamed||validNamed) && keyInfo?.writable && ctx.settings.writable);
    const userBinding=at(row.user,[...entry.settingsPath,'apiKeyEnv']);
    const canUnbind=Boolean(validNamed && userBinding===named && ctx.settings.writable);
    const canClear=Boolean(canUnbind && owners.isOwner(entry.provider,named) && found?.source==='file' && found.writable && !sharedReference(ctx,rows,named,entry));
    const auth={state,source,refs,required,canSet,canClear,canUnbind,nativeOAuth:!hasNamed&&native?.oauth===true};
    const configured=entry.settingsPath.length===0 || at(row.value,entry.settingsPath)!==undefined;
    return {id:entry.provider,name:entry.displayName,kind,configured,
      removable:entry.settingsPath.length>0 && at(row.user,entry.settingsPath)!==undefined && at(row.base,entry.settingsPath)===undefined,
      active:entry.active,usable:Boolean(entry.active&&(!hasNamed||found)),auth,baseURLEnv,hasConfigurationError:Boolean(entry.error),
      credentialRevision:revisions.current(key),credentialSet:Boolean(found),credentialWritable:canSet,
      canAddWithoutCredential:kind==='catalog'&&entry.declared===false&&!configured&&!required,
      canDiscover:kind==='catalog'&&entry.declared===false&&typeof ctx.get('llm')?.discoverModels==='function',
      protocol:profile.api??'',baseUrl:visibleUrl(profile.baseURL??entry.defaultBaseURL),
      advanced:advancedProvider(row,entry.settingsPath,kind,entry.defaultBaseURL),
      models:(profile.models??[]).map(m=>modelProjection(m,kind==='official'?'inputModalities':'input',kind==='custom')),
      revision:row.revision};
  }));
  const known=new Set(entries.map(entry=>entry.provider));
  // A mounted adapter with no settings address can already serve prompts.
  // Account presence alone is deliberately insufficient (see account catalog below).
  const llm=ctx.get('llm');
  const extraUsable=llm?.listProviders().some(entry=>entry.id!=='deepseek-account' && !known.has(entry.id) &&
    !llm.listConfigurableProviders().some(route=>route.provider===entry.id));
  const anyUsable=result.some(row=>row.usable)||Boolean(extraUsable);
  for(const row of result)row.needsSetup=!anyUsable&&row.kind==='official'&&row.auth.state==='missing';
  return result;
}
// The account grant is a local presence check. Reading the model group is a
// separate, explicit model-page action: DSH may renew its account listing.
function accountCatalog(ctx) {
  const id='deepseek-account';
  let epoch=0, cached, observed;
  function invalidate(){epoch++;cached=undefined;observed=undefined}
  function source(rows){
    const account=ctx.get('deepseekAccount'),llm=ctx.get('llm');
    if(!account?.getState || !llm?.listModels || !llm.listProviders().some(p=>p.id===id))return null;
    const entry=llm.listConfigurableProviders().find(p=>p.provider===id && p.settingsPath.length===0 && rows.has(p.settingsNs));
    if(!entry)return null;
    return {account,llm,ns:entry.settingsNs,revision:rows.get(entry.settingsNs).revision};
  }
  function same(a,b){
    return !!a && !!b && a.account===b.account && a.llm===b.llm && a.ns===b.ns && a.revision===b.revision;
  }
  function checkRegistration(){
    if(observed && !same(observed,source(capabilityState(ctx))))invalidate();
  }
  return {
    invalidate, checkRegistration,
    modelChanged(provider){if(provider===id)cached=undefined},
    async read(rows,explicit){
      const active=source(rows),hidden={canReadAccountModels:false};
      if(!active){invalidate();return hidden}
      if(observed&&!same(observed,active))invalidate();
      observed=active;
      const start=epoch;
      try{
        if((await active.account.getState()).status!=='credential-stored'){invalidate();return hidden}
        if(start!==epoch||!same(active,source(capabilityState(ctx))))return hidden;
        if(explicit){
          let listing;
          try{listing=await active.llm.listModels(id)}catch{listing=[]}
          if((await active.account.getState()).status!=='credential-stored'){invalidate();return hidden}
          if(start!==epoch||!same(active,source(capabilityState(ctx))))return hidden;
          const models=listing.filter(m=>m.provider===id && textValue(m.id,200) && m.id.length>0)
            .map(m=>({id:m.id,name:textValue(m.name,200)&&m.name.length>0?m.name:m.id}));
          cached=models.length?{
            id,name:'DeepSeek 帐号',kind:'account',configured:true,active:true,usable:true,
            readOnly:true,removable:false,credentialSet:true,credentialWritable:false,needsSetup:false,
            auth:{state:'account',source:null,refs:[],required:false,canSet:false,canClear:false,canUnbind:false,nativeOAuth:false},
            canDiscover:false,canAddWithoutCredential:false,baseURLEnv:[],revision:active.revision,models,
          }:undefined;
        }
        return {canReadAccountModels:true,row:cached};
      }catch{
        invalidate();return hidden;
      }
    },
  };
}

async function readCatalog(ctx,id) {
  const llm=ctx.get('llm'),entry=directory(ctx,capabilityState(ctx)).find(e=>e.provider===id);
  if(!entry||entry.settingsNs!=='llm-pi-ai'||entry.declared!==false||typeof llm?.discoverModels!=='function')fail('DSH_UNAVAILABLE');
  // At rc.5 the provider-only lookup returns the installed pi-ai catalog.
  // A missing catalog without an endpoint fails before any network operation.
  const result=await llm.discoverModels('llm-pi-ai',{provider:id});
  return {models:result.filter(m=>textValue(m.id,200)&&m.id.length).map(m=>modelProjection(m,'inputModalities',false))};
}

async function presetRoster(ctx) {
  const registry = ctx.get('agentPresets');
  if (!registry) return [];
  return (await registry.list()).map(preset => ({id:preset.id,name:localText(preset.name) || presetNames[preset.id] || preset.id,
    description:localText(preset.description),isDefault:preset.id === registry.defaultId,available:!preset.broken,
    requiresDeveloperTools:preset.name === undefined && ['ptc','minimal'].includes(preset.id)}));
}
function localText(value) {
  if (typeof value === 'string') return value;
  return typeof value?.zh === 'string' ? value.zh : typeof value?.en === 'string' ? value.en : '';
}
function inventoryRow(entry) {
  const pkg = typeof entry.moduleName === 'string' && /^(@[a-z0-9._-]+\/)?[a-z0-9._-]+$/i.test(entry.moduleName) ? entry.moduleName : '';
  const id = safeId(entry.entryId) ? entry.entryId : pkg;
  if (!id || id === 'fundstrace-native-settings' || id === 'fundstrace-settings-surface') return null;
  return {id,name:localText(entry.meta?.title) || pkg || id,description:localText(entry.meta?.description),enabled:entry.enabled};
}
async function inventory(ctx) {
  const service = ctx.get('pluginInventory');
  if (!service) return null;
  const result = await service.list();
  return {entries:result.entries.map(inventoryRow).filter(Boolean),
    agentPresets:(result.agentPresets ?? []).map(preset => ({id:preset.id,name:localText(preset.name) || presetNames[preset.id] || preset.id,
      isDefault:preset.isDefault,rows:preset.rows.map(inventoryRow).filter(Boolean)}))};
}
function fieldProjection(ctx,rows,presets,localeIds) {
  const result = {};
  const permission = ctx.get('permissionPresets')?.catalog();
  for (const [id,[ns,key]] of Object.entries(fields)) {
    const row = rows.get(ns), schema = schemaNode(row,[key]);
    if (!schema) continue;
    let value = row.value?.[key];
    let options = optionValues(row,[key]).filter(v => !(id === 'transcriptView' && ['normal','expanded'].includes(v))).map(v => ({value:v,label:labels[v] ?? v}));
    if (id === 'permission') {
      if (!permission) continue;
      options = permission.defaultOptions.map(opt => ({value:opt.value,label:labels[opt.value] ?? opt.name}));
      value ??= permission.defaultPreset;
    } else if (id === 'defaultPreset') {
      if (!presets.length) continue;
      options = presets.filter(opt => opt.available && (rows.get('ui-settings')?.value?.enabled !== false || !opt.requiresDeveloperTools))
        .map(opt => ({value:opt.id,label:opt.name}));
      value ??= presets.find(p => p.isDefault)?.id;
    } else if (id === 'language') {
      options = localeIds.map(locale => ({value:locale,label:new Intl.DisplayNames([locale], {type:'language'}).of(locale)}));
      if (value && !options.some(o => o.value === value)) options.push({value,label:value});
      options.unshift({value:'',label:'跟随浏览器'});value ??= '';
    } else if (id === 'transcriptView' && (value == null || ['normal','expanded'].includes(value))) value = 'detailed';
    if (value === undefined) continue;
    result[id] = {value,revision:row.revision,...(options.length ? {options} : {}),
      ...(schema.type === 'number' ? {min:schema.meta.min,max:schema.meta.max} : {})};
  }
  return result;
}
const controllerRef = ctx => ctx.get('settingsController');
function targetRevision(row, revision) {
  if (!row || !Number.isSafeInteger(revision) || revision < 0) fail();
  if (row.revision !== revision) fail('DSH_CONFLICT');
}
async function updateField(ctx,rows,presets,localeIds,action) {
  if (!safeId(action.id) || !own(fields,action.id)) fail();
  const field = fieldProjection(ctx,rows,presets,localeIds)[action.id];
  if (!field) fail('DSH_UNAVAILABLE');
  const [ns,key] = fields[action.id], row=rows.get(ns);
  targetRevision(row,action.revision);
  const value = action.value;
  if (field.options && !field.options.some(opt => opt.value === value)) fail();
  if (typeof value !== typeof field.value) fail();
  if (typeof value === 'number' && (!Number.isInteger(value) || value < field.min || value > field.max)) fail();
  if (typeof value === 'string' && !textValue(value,256)) fail();
  if (action.id === 'permission' && (value === 'danger-full-access' || value === 'auto') && action.confirmed !== true) fail('DSH_CONFIRMATION_REQUIRED');
  const op = action.id === 'language' && value === '' ? {op:'unset',path:[key]} : {op:'set',path:[key],value};
  await ctx.settings.mutate(ns,[op],row.revision);
  // The upstream preset UI restores Standard when the active built-in coding-only preset becomes hidden.
  if (action.id === 'developerTools' && value === false) {
    const now = capabilityState(ctx);
    const roster = await presetRoster(ctx);
    if (now.get('ui-settings')?.value?.enabled === false && roster.some(p => p.isDefault && p.requiresDeveloperTools)) {
      if (!roster.some(p => p.id === 'standard' && p.available)) fail('DSH_UNAVAILABLE');
      const presetSettings=now.get('agent-preset-registry');
      if (presetSettings) await ctx.settings.update('agent-preset-registry',{selectedDefault:'standard'},presetSettings.revision);
    }
  }
}
function modelValues(models,current,kind,options,protocol) {
  if (!Array.isArray(models) || models.length > 512) fail();
  const ids=new Set(),sources=new Set();
  return models.map(model => {
    if (!model || !textValue(model.id,200) || !model.id.trim() || ids.has(model.id)) fail();
    ids.add(model.id);
    let before=(current??[]).find(item=>item.id===(model.sourceId??model.id));
    if(model.sourceId!=null&&(!textValue(model.sourceId,200)||!before))fail();
    if(before){if(sources.has(before.id))fail();sources.add(before.id)}
    before??={};
    if (model.name != null && !textValue(model.name,200)) fail();
    const value = {...before,id:model.id};
    if(model.name===null)delete value.name;
    else if(model.name && (model.name!==model.id || before.name))value.name=model.name;
    const inputKey=kind==='official'?'inputModalities':'input';
    if(own(model,'inputTypes')){
      if(model.inputTypes===null)delete value[inputKey];
      else{
        const inputs=model.inputTypes;
        if(!Array.isArray(inputs)||!inputs.length||inputs.length!==new Set(inputs).size||!inputs.every(item=>options.inputOptions.includes(item)))fail();
        value[inputKey]=[...inputs];
        if(kind==='official'&&!inputs.includes('image')){delete value.imageMaxBytes;delete value.imagePixelBudget;}
      }
    }
    if(own(model,'reasoningEfforts')){
      if(kind!=='custom')fail();
      const entries=model.reasoningEfforts,gemini=protocol==='google-generative-ai';
      if(entries===null)delete value.reasoningEfforts;
      else if(entries===false)value.reasoningEfforts=false;
      else {
        if(!entries||typeof entries!=='object'||Array.isArray(entries)||!Object.keys(entries).length)fail();
        for(const [level,wire] of Object.entries(entries)){
          if(!options.reasoningLevels.includes(level)||!(textValue(wire,120)&&wire.length>0 || level==='off'&&wire===null))fail();
          if(gemini&&(!['minimal','low','medium','high'].includes(level)||wire!==level))fail();
        }
        value.reasoningEfforts={...entries};
      }
    }
    if(protocol==='google-generative-ai' && value.reasoningEfforts && Object.entries(value.reasoningEfforts).some(([level,wire])=>
      !['minimal','low','medium','high'].includes(level)||wire!==level))fail();
    for (const key of ['contextWindow','maxTokens']) {
      if (own(model,key)) {
        if(!options.limits[key])fail();
        if(model[key]===null)delete value[key];
        else {checkNumber(model[key],options.limits[key]);value[key]=model[key];}
      }
    }
    return value;
  });
}
async function changeProvider(ctx,rows,action,revisions,owners) {
  if (!safeId(action.id)||action.id==='deepseek-account') fail();
  const entries = directory(ctx,rows);
  const known = entries.find(item => item.provider === action.id);
  if(action.type==='createProvider' && known)fail('DSH_CONFLICT');
  if(action.type!=='createProvider' && !known)fail('DSH_CONFLICT');
  const ns = known?.settingsNs ?? 'llm-pi-ai';
  const row = rows.get(ns);
  targetRevision(row,action.revision);
  const entry = known || {provider:action.id,settingsNs:ns,settingsPath:['providers',action.id]};
  const base = entry.settingsPath;
  const current = providerProfile(entry,row);
  if (['removeProvider','clearCredential','unbindCredential'].includes(action.type)) {
    if(action.confirmed!==true)fail('DSH_CONFIRMATION_REQUIRED');
    const ref=current.apiKeyEnv;
    const remove=action.type==='removeProvider';
    if(remove){
      if(!base.length || at(row.user,base)===undefined || at(row.base,base)!==undefined)fail();
    }else{
      if(!refName(ref)||at(row.user,[...base,'apiKeyEnv'])!==ref)fail('DSH_UNAVAILABLE');
      if(action.credentialRevision!==revisions.current(ref))fail('DSH_CONFLICT');
      if(action.type==='clearCredential'){
        const status=await credentialsFor(ctx).describe(ref);
        if(!owners.isOwner(action.id,ref)||sharedReference(ctx,rows,ref,entry)||status.source!=='file'||!status.configured||!status.writable)fail('DSH_UNAVAILABLE');
        if(action.credentialRevision!==revisions.current(ref))fail('DSH_CONFLICT');
      }
    }
    const stamp=ownRef.test(ref||'')?revisions.current(ref):null;
    await ctx.settings.mutate(ns,[{op:'unset',path:remove?base:[...base,'apiKeyEnv']}],row.revision);
    if(action.type!=='unbindCredential' && stamp){
      try{
        const cleared=await retireOwned(ctx,owners,action.id,ref,()=>revisions.current(ref)===stamp);
        if(action.type==='clearCredential'&&!cleared)fail('DSH_CREDENTIAL_CLEANUP_FAILED');
      }
      catch{fail('DSH_CREDENTIAL_CLEANUP_FAILED')}
    }
    return;
  }
  if(action.type==='setCredential'){
    const credentials=credentialsFor(ctx),value=credentialValue(action.value),originalRef=keyRef(entry,row);
    function check(){if(action.credentialRevision!==revisions.current(originalRef))fail('DSH_CONFLICT');}
    check();
    if(!current.apiKeyEnv&&entry.nativeAuth?.oauth===true&&!entry.nativeAuth.env?.length)fail('DSH_UNAVAILABLE');
    if(!(await credentials.describe(originalRef)).writable)fail('DSH_UNAVAILABLE');
    check();
    if(!refName(current.apiKeyEnv)||!owners.isOwner(entry.provider,originalRef)||usedByAnotherRoute(ctx,rows,entry.provider,originalRef)){
      await bindFresh(ctx,entry,row.revision,[],value,owners,revisions,check);
    }else{
      const status=await credentials.describe(originalRef);
      if(!status.writable)fail('DSH_UNAVAILABLE');
      targetRevision(capabilityState(ctx).get(ns),action.revision);check();
      try{await credentials.set(originalRef,value)}catch{fail('DSH_CREDENTIAL_WRITE_FAILED')}
      revisions.changed(originalRef);
    }
    return;
  }
  if (!['saveProvider','createProvider','addCatalogProvider'].includes(action.type)) fail();
  if(action.type==='addCatalogProvider' && (!known||known.declared!==false||ns!=='llm-pi-ai'||at(row.value,base)!==undefined))fail('DSH_CONFLICT');
  if(own(action,'credential') && action.type==='saveProvider')fail();
  if(own(action,'credential') && !current.apiKeyEnv && entry.nativeAuth?.oauth && !entry.nativeAuth.env?.length)fail('DSH_UNAVAILABLE');
  const kind=ns==='llm-deepseek'?'official':!known||known.declared?'custom':'catalog';
  const advanced=advancedProvider(row,base,kind,known?.defaultBaseURL);
  const ops=[];
  const clearing=action.unset??[];
  if(!Array.isArray(clearing)||new Set(clearing).size!==clearing.length||clearing.some(key=>
    typeof key!=='string'||!own(inheritable,key)||own(action,key)||key==='protocol'&&kind!=='custom'))fail();
  for(const key of clearing)ops.push({op:'unset',path:[...base,inheritable[key]]});
  function put(key,value) { ops.push({op:'set',path:[...base,key],value}); }
  if (own(action,'name')) {
    if (!textValue(action.name,128)) fail();
    if(kind==='custom'){
      const label=action.name.trim();
      if(label)put('displayName',label);
      else if(known&&own(at(row.user,base),'displayName'))ops.push({op:'unset',path:[...base,'displayName']});
    }
  }
  if (own(action,'protocol') && action.protocol !== '') {
    if (!advanced.protocol.options.includes(action.protocol)) fail();
    put('api',action.protocol);
  }
  if (own(action,'baseUrl')) {
    if (!textValue(action.baseUrl,2048) || (action.baseUrl && !visibleUrl(action.baseUrl))) fail();
    // A blank control can represent an inherited URL or a deliberately unexposed legacy URL.
    if (action.baseUrl) put('baseURL',action.baseUrl);
    else if (current.baseURL && visibleUrl(current.baseURL)) ops.push({op:'unset',path:[...base,'baseURL']});
  }
  if(own(action,'retryPolicy'))put('retryPolicy',retryValue(action.retryPolicy,advanced.retry));
  const protocol=action.protocol??(clearing.includes('protocol')?advanced.protocol.default:current.api);
  if(own(action,'models'))put('models',modelValues(action.models,current.models,kind,advanced.model,protocol));
  else if(protocol==='google-generative-ai'){
    const effective=clearing.includes('models')?advanced.model.inherited:current.models??[];
    if(effective.some(m=>m.reasoningEfforts&&Object.entries(m.reasoningEfforts).some(([level,wire])=>!['minimal','low','medium','high'].includes(level)||wire!==level)))fail();
  }
  if (!known && (!action.baseUrl || !action.protocol || !action.models?.length)) fail();
  const credential=own(action,'credential') ? credentialValue(action.credential) : null;
  if(protocol==='google-generative-ai' && !current.apiKeyEnv && !credential)fail('DSH_CREDENTIAL_REQUIRED');
  if(action.type==='addCatalogProvider' && !ops.length && !credential)ops.push({op:'set',path:base,value:{}});
  if(credential){await bindFresh(ctx,{...entry,settingsNs:ns},row.revision,ops,credential,owners,revisions);return;}
  if(!ops.length)fail();
  await ctx.settings.mutate(ns,ops,row.revision);
}
function startupMetadata() {
  const require = createRequire(process.argv[1]);
  const manifest = name => require.resolve('@deepseek-ai/'+name+'/package.json');
  const version = JSON.parse(readFileSync(manifest('dsh'),'utf8')).version;
  const localeIds = readdirSync(path.join(path.dirname(manifest('dsh-client-locale')),'locale'))
    .filter(file => /^[a-z]{2,3}\.json$/.test(file)).map(file => file.slice(0,-5));
  return {version,localeIds};
}
const exposedErrors = new Set(['DSH_INVALID','DSH_CONFIRMATION_REQUIRED','DSH_UNAVAILABLE','DSH_CONFLICT','DSH_CREDENTIAL_WRITE_FAILED','DSH_CREDENTIAL_REQUIRED','DSH_CREDENTIAL_CLEANUP_FAILED']);
function errorCode(error) {
  if (error?.code === 'SETTINGS_CONFLICT') return 'DSH_CONFLICT';
  return exposedErrors.has(error?.code) ? error.code : 'DSH_REJECTED';
}
export function apply(ctx) {
  // Only an explicitly configured, application-owned profile and its private parent
  // pipe can activate this adapter. Nobody can reach it through DSH's HTTP gateway.
  const root = process.env.DSH_HOME;
  if (typeof process.send !== 'function' || !root || !path.isAbsolute(root) || root === homedir() ||
      [homedir(),userInfo().homedir].some(home => [home,path.join(home,'.dsh'),path.join(home,'.deepseek')].includes(path.resolve(root)))) return;
  const {version,localeIds} = startupMetadata();
  const workbench = process.env.FT_WORKBENCH_SANDBOX === '1';
  ctx.inject(['settings'], host => {
    const send = message => { if (process.connected) process.send({channel,...message}, () => {}); };
    let resolveHistory;
    let historyReady=new Promise(resolve=>{resolveHistory=resolve});
    host.inject(['sessions','sessionPersistence','workspaceRegistry'],scope=>{
      resolveHistory(createSessionHistory(scope,root));
      scope.effect(()=>()=>{historyReady=new Promise(resolve=>{resolveHistory=resolve})});
    });
    const revisions=credentialClock(),owners=credentialOwners(root),account=accountCatalog(host);
    let changed = false, disposed = false;
    let serial = Promise.resolve();
    function notify() {
      if (changed || disposed) return;
      changed = true;
      queueMicrotask(() => { changed = false; if (!disposed) send({type:'changed'}); });
    }
    async function read(checkAccountModels=false) {
      const rows = capabilityState(host), presets = await presetRoster(host);
      const pi = rows.get('llm-pi-ai');
      const protocols = optionValues(pi,['providers','new-route','api']);
      const providers = await projectProviders(host,rows,directory(host,rows),revisions,owners);
      const {canReadAccountModels,row:accountRow}=await account.read(rows,checkAccountModels);
      if(accountRow){
        for(const provider of providers)provider.needsSetup=false;
        providers.unshift(accountRow);
      }
      const view = {version,canReadAccountModels,writable:host.settings.writable,fields:fieldProjection(host,rows,presets,localeIds),
        presets,providers,providerTypes:protocols.length ? [{id:'custom',protocols,revision:pi.revision,advanced:advancedProvider(pi,['providers','new-route'],'custom')}] : [],
        canOpenConfig:Boolean(controllerRef(host)?.openSettingsDocument)&&!workbench,inventory:await inventory(host)};
      // In the Agent workbench the Host is sandboxed (no system opens) and the embedded conversation is Chinese only,
      // so the config-file opener and the interface-language row would be controls that do nothing.
      if(workbench)delete view.fields.language;
      // Provider changes would land outside the settings the policy accepts and reach no case Host yet.
      if(workbench)view.providersLocked=true;
      if(workbench)view.appliesOnOpen=true;
      return view;
    }
    async function operate(message) {
      if (disposed) fail('DSH_UNAVAILABLE');
      if (message.operation === 'read') return read();
      if (message.operation === 'history') {
        let timer;
        try{
          const handler=await Promise.race([historyReady,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Object.assign(Error(),{code:'DSH_UNAVAILABLE'})),6000)})]);
          return await handler(message.action);
        }finally{clearTimeout(timer)}
      }
      const action = message.action;
      if (message.operation !== 'change' || !action || typeof action !== 'object' || Array.isArray(action)) fail();
      if(action.type==='readModelPage')return read(true);
      if(workbench&&action.type!=='set'&&action.type!=='readCatalog')fail('DSH_UNAVAILABLE');
      if(action.type==='readCatalog')return readCatalog(host,action.id);
      if (action.type === 'openConfig') {
        const controller = controllerRef(host);
        if (!controller?.openSettingsDocument) fail('DSH_UNAVAILABLE');
        await controller.openSettingsDocument(AbortSignal.timeout(10000));
      } else {
        if (!host.settings.writable) fail('DSH_UNAVAILABLE');
        const rows = capabilityState(host);
        if (action.type === 'set') await updateField(host,rows,await presetRoster(host),localeIds,action);
        else await changeProvider(host,rows,action,revisions,owners);
        notify();
      }
      return read();
    }
    function receive(message) {
      if (message?.channel !== channel) return;
      if (message.operation === 'hello') { send({type:'ready'});return; }
      if (typeof message.id !== 'string' || message.id.length !== 36) return;
      serial = serial.then(async () => {
        try { send({type:'response',id:message.id,result:await operate(message)}); }
        catch (error) { send({type:'response',id:message.id,error:errorCode(error)}); }
      });
    }
    process.on('message',receive);
    host.on('settings/document-updated',notify);
    host.on('permission-presets/catalog-changed',notify);
    host.on('llm/adapters-updated',()=>{account.checkRegistration();notify()});
    host.on('llm/models-updated',provider=>{account.modelChanged(provider);notify()});
    host.on('deepseek-account/signed-out',()=>{account.invalidate();notify()});
    host.on('credentials/record-updated',key=>{
      if(key==='deepseek-account-platform/default'){account.invalidate();notify()}
    });
    host.on('credentials/reference-updated',ref => {revisions.changed(String(ref));notify()});
    for(const name of ['credentials','agentPresets','pluginInventory','llm','deepseekAccount']) {
      host.inject([name], scope => {
        if(name==='deepseekAccount'||name==='llm')account.invalidate();
        notify();scope.effect(() => () => {
          if(name==='deepseekAccount'||name==='llm')account.invalidate();
          notify();
        });
      });
    }
    send({type:'ready'});
    host.effect(() => () => { disposed = true;process.off('message',receive); });
  });
}
