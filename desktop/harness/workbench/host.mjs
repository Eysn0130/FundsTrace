import {commandEnv} from './command-text.mjs';
import { execFile, spawn } from 'node:child_process';
import { promisify } from 'node:util';
import { once } from 'node:events';
import { createHash, randomBytes } from 'node:crypto';
import { cp, lstat, mkdir, readFile, readdir, readlink, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { createRequire } from 'node:module';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { createHarnessPolicy, verifyHarnessPolicy, localProvider } from '../policy/policy.mjs';
import { verifyStage, verifyNode } from '../runtime/verify.cjs';
import { caseHomeName, loadRegistry, purgePlan, saveRegistry } from './registry.mjs';
import { unarchiveLive, unarchiveStored } from './case-archive.mjs';
import { carryBack, clear, collectSpeech, goodSettings, keepGood, layKept, markSynced, readKept, restoreGood, seedSpeech, speechAssets } from './profile-sync.mjs';
import { disabledRows } from '../policy/policy.mjs';

const run = promisify(execFile);
const adapterRoot = fileURLToPath(new URL('../', import.meta.url));

/** A Host's home folder under root for an identity (a case incarnation, or the settings Host). */
// The Host and every process it started, by process id (taskkill /T walks the tree; nothing is chosen by name).
export function killTree(pid, run = execFile) {
  const taskkill = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'taskkill.exe');
  return new Promise(resolve => run(taskkill, ['/PID', String(pid), '/T', '/F'], {windowsHide: true, timeout: 10000}, () => resolve()));
}

// A case home is the Agent's to write: a link it left under this name is replaced, never followed.
async function writeFresh(file, content) {
  await clear(file);
  await writeFile(file, content, {mode: 0o600, flag: 'wx'});
}

async function dropKeys(home) {
  for (const name of ['.credentials.yaml','.env']) await clear(path.join(home,'dsh',name));
}

export function homeFor(root, identity) {
  return path.join(root,'agent-case-'+createHash('sha256').update(identity).digest('hex'));
}

async function availablePort() {
  const socket=net.createServer();
  await new Promise((resolve,reject)=>{socket.on('error',reject);socket.listen(0,'127.0.0.1',resolve);});
  const port=socket.address().port;
  await new Promise(resolve=>socket.close(resolve));
  return port;
}

// All paths and optional fixture entries come from the development launcher in Main.
// Hosts run as upstream's do (no extra confinement): the Agent panel follows the user's own settings.
// settingsProfile() returns the settings Host's profile folder (upstream's user layer: plugins, providers, permission
// and every other setting); each case Host starts from a copy of it. settingsRoot keeps the settings Host's home.
// caseRoot (the installed app): case and tools homes persist there, owned through registry.mjs, and homes of deleted
// cases go to the Recycle Bin (trash) after dataDir is confirmed. Without it (development) they live under
// temporaryRoot for the run.
// The local model's relay listens on a new loopback port at every data-service start, and upstream takes a provider's
// address only as written (no environment lookup). Its place in the checked patch is kept as a fixed mark that is not
// an address, and the current address is put back on reuse; the port changes nothing the composition check looks at.
// The relay can wait 25 s to load Qwen and 600 s for a silent model. Allow five seconds for
// delivery on both the adapter's next output and the SDK's first HTTP response.
const LOCAL_MODEL_TIMEOUT_MS = 630_000;
// Each step of a start. A busy or slow computer takes well over half a minute; a process that ends is noticed at once.
const START_TIMEOUT_MS = 120_000;
const LOCAL_ENTRY='fundstrace-local-model', ORIGIN_MARK='"baseURL":"FT_LOCAL_MODEL_ADDRESS"';
const loopbackModel=value=>{
  if (typeof value!=='string' || !/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/v1$/.test(value)) throw Error('Invalid local model address');
  return '"baseURL":'+JSON.stringify(value);
};
const count=(text,part)=>text.split(part).length-1;
// patch -> the form kept for reuse, or null when it cannot be kept (address is the local entry's, or none).
export function patchTemplate(patch,address) {
  if (address===null) return count(patch,ORIGIN_MARK)===0 ? patch : null;
  const literal=loopbackModel(address);
  return count(patch,literal)===1 && count(patch,ORIGIN_MARK)===0 ? patch.replace(literal,()=>ORIGIN_MARK) : null;
}
// The kept form -> the patch for this start, or null when it does not fit (then the check runs again).
export function patchFromTemplate(template,address) {
  if (address===null) return count(template,ORIGIN_MARK)===0 ? template : null;
  const literal=loopbackModel(address);
  return count(template,ORIGIN_MARK)===1 ? template.replace(ORIGIN_MARK,()=>literal) : null;
}
const localAddress=entries=>entries.find(entry=>entry.id===LOCAL_ENTRY)?.config?.baseURL ?? null;

// What the composition check depends on: the reviewed runtime, Node, FundsTrace's policy code and this module (which
// writes the patch), the command, the plug-ins and model route, upstream's home layer (dsh/cordis.patch.yml, applied
// before the profile) and the profile the Host starts from (every file of dsh/profiles/web by name and digest, a link
// by its target). Credentials are not part of it.
async function compositionKey({manifestSha256,policyDigest,node,args,role,home,entries,overlay,fixture,model}) {
  const hash=createHash('sha256');
  // The local model entry counts with its address left out (see ORIGIN_MARK): whether it is there and all else of it.
  const keyed=entries.map(entry=>entry.id===LOCAL_ENTRY && entry.config ? {...entry,config:{...entry.config,baseURL:'FT_LOCAL_MODEL_ADDRESS'}} : entry);
  hash.update(JSON.stringify({version:3,manifestSha256,policyDigest,node,args,role,home,entries:keyed,overlay,fixture,model}));
  const walk=async (folder,prefix)=>{
    const items=await readdir(folder,{withFileTypes:true}).catch(error=>{ if(error?.code==='ENOENT') return []; throw error; });
    for (const item of items.sort((a,b)=>a.name<b.name?-1:a.name>b.name?1:0)) {
      const relative=prefix+item.name, full=path.join(folder,item.name);
      if (item.isDirectory()) { hash.update('d:'+relative+'\0'); await walk(full,relative+'/'); }
      else if (item.isFile()) hash.update('f:'+relative+'\0'+createHash('sha256').update(await readFile(full)).digest('hex')+'\0');
      else if (item.isSymbolicLink()) hash.update('l:'+relative+'\0'+await readlink(full)+'\0');
      else hash.update('o:'+relative+'\0');
    }
  };
  const homePatch=await readFile(path.join(home,'dsh','cordis.patch.yml')).catch(error=>{ if(error?.code==='ENOENT') return null; throw error; });
  hash.update('home:'+(homePatch===null?'absent':createHash('sha256').update(homePatch).digest('hex'))+'\0');
  await walk(path.join(home,'dsh','profiles','web'),'');
  return hash.digest('hex');
}

export async function prepareHosts({runtimeDir,nodePath,temporaryRoot,fixture,localModel,settingsProfile,settingsRoot,verify='quick',
  caseRoot,dataDir,trash,guard,settingsQuiet=work=>work(),speechRoot=settingsRoot && path.join(settingsRoot,'speech-to-text')}) {
  // Installed on Windows (data-guard.mjs): no Host before the app's data opens to the app alone.
  await guard?.protect();
  runtimeDir=await realpath(runtimeDir);
  const node=await verifyNode(nodePath);
  // Every start checks the inventory, presence and native files (about 2 s); the full read is for packaging.
  const {cliPath,manifestSha256}=await verifyStage(runtimeDir,{mode:verify});
  // FundsTrace's own policy code (a new version of it invalidates every reused composition check).
  const policyHash=createHash('sha256'), policyRoot=path.join(adapterRoot,'policy');
  for (const name of (await readdir(policyRoot)).sort()) if (name.endsWith('.mjs')) policyHash.update(name+'\0').update(await readFile(path.join(policyRoot,name)));
  policyHash.update('host.mjs\0').update(await readFile(fileURLToPath(import.meta.url)));
  const policyDigest=policyHash.digest('hex');
  const {stdout}=await run(node,['--version']);
  if (stdout.trim()!=='v24.22.3') throw Error('Unexpected Harness Node version');
  const extraEntries=[
    {id:'fundstrace-peer',name:path.join(adapterRoot,'workbench/auth.mjs')},
    {id:'fundstrace-embed',name:path.join(adapterRoot,'client','embed','index.js')},
    // 白板: .canvas files open as JSON Canvas boards in upstream's document tabs.
    {id:'fundstrace-canvas',name:path.join(adapterRoot,'client','canvas','index.js')},
    ...(fixture?.entries || []),
  ];
  // The default foreground model when the user has not chosen one: the local Qwen the background 2+1 review uses,
  // through the data service's loopback relay (it yields to the review; upstream's own retry carries the answer on).
  // localModel is {port, model} (development: a llama server on that port) or a function asked at every Host start
  // for {baseUrl, model, apiKey} or null (installed app: GET /__desktop/agent-model).
  const modelRoute=async()=>{
    if (fixture || !localModel) return null;
    const found=typeof localModel==='function' ? await localModel().catch(()=>null) : {baseUrl:'http://127.0.0.1:'+localModel.port+'/v1',model:localModel.model,apiKey:'loopback-no-auth'};
    if (!found) return null;
    const url=new URL(found.baseUrl);
    if (url.protocol!=='http:' || url.hostname!=='127.0.0.1' || !url.port || url.pathname!=='/v1' || !/^[A-Za-z0-9._-]+$/.test(found.model)
      || typeof found.apiKey!=='string' || !found.apiKey) throw Error('Invalid local model');
    return {model:found.model, key:found.apiKey, entry:{id:'fundstrace-local-model', name:'@deepseek-ai/dsh-llm-pi-ai/provider', config:{
      // A Host starting with the model reads the relay key from its launch environment.
      provider:localProvider, displayName:'本机复核模型', api:'openai-completions', apiKeyEnv:'FT_LOCAL_MODEL_KEY',
      baseURL:url.origin+'/v1',
      // This client keeps its write side open while reading. Let the relay cancel on disconnect.
      headers:{'X-FundsTrace-Cancel-On-Disconnect':'1'},
      streamIdleTimeoutMs:LOCAL_MODEL_TIMEOUT_MS, timeoutMs:LOCAL_MODEL_TIMEOUT_MS,
      models:[{id:found.model, name:'循迹助手', contextWindow:32768}],
      // A background review can hold the model for minutes: upstream retries (429/503 with Retry-After, a cut stream)
      // keep the answer going instead of failing it.
      retryPolicy:{mode:'normal', maxRetries:60, backoff:{maxDelayMs:10000}},
    }}, overlay:'- id: agent-default-model\n  config:\n    provider: '+localProvider+'\n    model: '+found.model+'\n'};
  };
  const savedModel=async file=>{
    const patch=await readFile(file,'utf8').catch(error=>{
      if (error?.code!=='ENOENT') throw error;
      return '';
    });
    if (!patch) return false;
    const fromRuntime=createRequire(path.join(runtimeDir,'package.json'));
    const {parseEntryYaml}=await import(pathToFileURL(fromRuntime.resolve('@deepseek-ai/cordis-plugin-include')).href);
    return parseEntryYaml(patch)?.findLast(row=>row.id==='agent-default-model');
  };
  // Homes of deleted cases (or replaced case incarnations) are removed once nothing runs in them.
  const homes=new Map();
  // What the panel's plugin page changed inside a case goes back to the settings (profile-sync.mjs): only bundles of
  // this reviewed runtime, never a row FundsTrace keeps off, and only a user layer upstream can still read.
  // Upstream's own optional bundles (the plugin manager's list), as far as this runtime has them. The standalone
  // computer-use server is not a panel bundle.
  const fromRuntime=createRequire(path.join(runtimeDir,'package.json'));
  const {OPTIONAL_BUNDLES=[]}=await import(pathToFileURL(fromRuntime.resolve('@deepseek-ai/dsh-official-bundles')).href).catch(()=>({}));
  const optional=new Set(OPTIONAL_BUNDLES.filter(name=>name!=='@deepseek-ai/dsh-cua-mcp'));
  const inRuntime=name=>typeof name==='string' && /^(@[a-z0-9._-]+\/)?[a-z0-9._-]+$/.test(name) && !name.includes('..')
    && lstat(path.join(runtimeDir,'node_modules',...name.split('/'),'package.json')).then(info=>info.isFile(),()=>false);
  const shipped=async name=>optional.has(name) && await inRuntime(name);
  const required=['@deepseek-ai/dsh-base','@deepseek-ai/dsh-web-app'];
  const official=async name=>required.includes(name) || await shipped(name);
  // Upstream is never handed a bundle name that is not one of these: any other (a package installed somewhere, one an
  // earlier runtime had) is taken off the profile a Host is about to start on, so nothing of it is looked for or loaded.
  const ownBundles=async profile=>{
    const file=path.join(profile,'package.json');
    const manifest=await readFile(file,'utf8').then(JSON.parse,error=>{ if(error?.code==='ENOENT') return null; throw error; });
    const names=manifest?.dsh?.profile?.bundles;
    if (!Array.isArray(names)) return;
    // A package of the profile's own could stand in for a plugin of the runtime: with any bundle beyond upstream's two
    // such a profile is refused, before upstream reads it and without a second try on other settings.
    if (names.some(name=>!required.includes(name)) && (Object.keys(manifest.dependencies ?? {}).length
      || await lstat(path.join(profile,'node_modules')).then(()=>true,()=>false))) throw Error('Unrecognized Harness web bundle composition');
    const own=[];
    for (const name of names) if (await official(name)) own.push(name);
    if (own.length===names.length) return;
    manifest.dsh.profile.bundles=own;
    await writeFresh(file+'.incoming',JSON.stringify(manifest,undefined,2)+'\n');
    await rename(file+'.incoming',file);
    console.warn('[agent-workbench] bundles that are not part of this runtime were left out:',names.length-own.length);
  };
  const readable=async patch=>{
    const {parseEntryYaml}=await import(pathToFileURL(fromRuntime.resolve('@deepseek-ai/cordis-plugin-include')).href);
    try { return Array.isArray(parseEntryYaml(patch)); } catch { return false; }
  };
  const speech=speechRoot ? await speechAssets(runtimeDir).catch(()=>[]) : [];
  // One at a time: two cases never write the settings, or the shared speech files, together.
  let syncTurn=Promise.resolve();
  const inTurn=work=>{const next=syncTurn.then(work);syncTurn=next.catch(()=>{});return next;};
  const quietly=(what,work)=>work().catch(error=>{console.warn('[agent-workbench] '+what+' skipped:',String(error?.message).slice(0,200));return false;});
  const carry=(home,settings)=>inTurn(()=>quietly('settings write-back',async()=>{
    // Which of the bundles named on either side ship in the runtime, asked before the merge.
    const named=async file=>readFile(path.join(home,file),'utf8').then(JSON.parse).catch(()=>null);
    const [manifest,record]=[await named(path.join('dsh','profiles','web','package.json')),await named('profile-synced.json')];
    const bundles=new Map();
    for (const name of [...(manifest?.dsh?.profile?.bundles ?? []),...(Array.isArray(record?.bundles) ? record.bundles : [])]) {
      if (typeof name==='string') bundles.set(name,await shipped(name));
    }
    return carryBack({home,settings,keptOff:disabledRows,valid:readable,quiet:settingsQuiet,shipped:name=>bundles.get(name)===true});
  }));
  const keepSpeech=home=>speech.length ? inTurn(()=>quietly('speech files',async()=>{await collectSpeech({home,shared:speechRoot,assets:speech});await guard?.shared();})) : false;
  // Registry changes run one at a time.
  const registryFile=caseRoot && path.join(caseRoot,'registry.json');
  let registryTurn=Promise.resolve();
  const withRegistry=work=>{const next=registryTurn.then(work);registryTurn=next.catch(()=>{});return next;};
  const sameFolder=(a,b)=>process.platform==='win32' ? String(a).toLowerCase()===String(b).toLowerCase() : a===b;
  // A reservation counts as running until the start takes it over (or fails).
  const reserve=home=>{const record=homes.get(home) ?? {running:0,keep:false}; homes.set(home,record); record.running++; record.reserved=(record.reserved||0)+1;};
  const unreserve=home=>{const record=homes.get(home); if(record){record.running--; record.reserved--;}};
  // Keys left in persistent homes by a run that crashed or was killed are removed before anything starts.
  if (caseRoot) {
    const {registry}=await loadRegistry(path.join(caseRoot,'registry.json')).catch(()=>({registry:{homes:{}}}));
    for (const name of Object.keys(registry.homes)) await dropKeys(path.join(caseRoot,name)).catch(()=>{});
  }
  const ownHome=(name,entry)=>withRegistry(async()=>{
    await mkdir(caseRoot,{mode:0o700,recursive:true});
    const {registry}=await loadRegistry(registryFile);
    if (!registry.dataDir) registry.dataDir=dataDir;
    if (!registry.homes[name]) { registry.homes[name]={...entry,firstUsed:new Date().toISOString()}; await saveRegistry(registryFile,registry); }
  });
  // role 'settings' starts the one settings Host: same runtime and composition, plus the settings bridge plugin.
  // role 'tools' starts a window's 浏览器/终端 Host on a workspace of no case (the user's settings, like a case).
  const settingsEntry={id:'fundstrace-native-settings',name:path.join(adapterRoot,'settings-host.mjs')};
  // onPhase (optional) hears each start phase as it ends (the startup page's real Host steps).
  // kb (optional, case Hosts): the 知识库查证 provider and preset from desktop/harness/knowledge/home-bridge.mjs.
  // They are offered in the menus only; the default model and preset stay the user's.
  const startOnce=async ({caseId,caseKey=caseId,identity,signal,role='case',onPhase,kb,canvasBridge},kept)=>{
    // 浏览器 and 终端 call no model: the tools Host gets no model route (nor its key).
    const local=role==='tools' ? null : await modelRoute();
    const waiting=role==='case' && !fixture && !local && typeof localModel==='function';
    const entries=[...extraEntries,...(local?[local.entry]:[]),...(role==='settings'?[settingsEntry]:[])];
    if (role==='case' && (local || waiting)) entries.push({id:'fundstrace-local-identity',name:path.join(adapterRoot,'workbench/local-identity.mjs'),
      config:{...(local ? {model:local.model} : {waiting:true}), httpTimeoutMs:LOCAL_MODEL_TIMEOUT_MS}});
    if (role==='case' && kb) entries.push(kb.entry,kb.preset);
    const queries = role==='case' && canvasBridge;
    if (role==='case') entries.push({id:'fundstrace-office-files',name:path.join(adapterRoot,'workbench/office-plugin.mjs')});
    if (role==='case') entries.push({id:'fundstrace-file-guard',name:path.join(adapterRoot,'workbench/file-guard.mjs'),config:{guarded:Boolean(guard),own:guard?.own ?? [],readable:guard?.readable ?? ''}});
    if (role==='case') entries.push({id:'fundstrace-case-archive',name:path.join(adapterRoot,'workbench/case-archive.mjs')});
    if (role==='case') entries.push({id:'fundstrace-command-text',name:path.join(adapterRoot,'workbench/command-text.mjs')});
    if (queries) entries.push({id:'fundstrace-case-query',name:path.join(adapterRoot,'workbench/canvas-plugin.mjs')});
    if (role==='tools') entries.push({id:'fundstrace-tools-folder',name:path.join(adapterRoot,'workbench/tools-folder.mjs')});
    const overlay=fixture?.overlay || local?.overlay || '';
    // Reopen history only for this window and the same case incarnation.
    let home;
    if (caseRoot && role!=='settings') {
      // Owned in the registry before the folder exists (a folder found without its entry is re-owned the same way:
      // its name follows from the case incarnation).
      const name=role==='tools' ? 't-'+String(identity).replace(/\D/g,'').slice(0,3) : caseHomeName(caseKey);
      if (role==='tools' && name==='t-') throw Error('Invalid tools slot');
      await mkdir(caseRoot,{mode:0o700,recursive:true});
      home=path.join(await realpath(caseRoot),name);
      // Marked in use before anything else awaits, so another window's clean-up never takes it in between.
      reserve(home);
      await ownHome(name,role==='tools' ? {role,caseKey:String(identity)} : {role,caseKey,caseId:String(caseId)}).catch(error=>{unreserve(home);throw error;});
    } else {
      const root=role==='settings'&&settingsRoot ? settingsRoot : temporaryRoot;
      if(root===settingsRoot) await mkdir(root,{mode:0o700,recursive:true});
      home=homeFor(await realpath(root),identity);
    }
    await mkdir(home,{mode:0o700,recursive:true});
    // The settings Host's home is never purged (it holds settings and credentials). A case home goes once its case is
    // closed and nothing runs in it; a window's tools home goes the same way once its Host has stopped.
    const record=homes.get(home) ?? {caseKey,running:0,keep:role==='settings'};
    homes.set(home,record); record.caseKey??=caseKey;
    if (record.reserved) record.reserved--; else record.running++;
    let released=false, copiedKeys=false, confined, serving, settingsUsed, startedWith, composing=false;
    record.role??=role;
    const release=()=>{ if(!released){released=true;record.running--;record.hosts?.delete(serving);} };
    // Any refusal before the Host is running releases the case home too (so a later purge can still remove it).
    try {
    const work=path.join(home,'workspace'),agents=path.join(home,'agents');
    await Promise.all([work,agents].map(p=>mkdir(p,{mode:0o700,recursive:true})));
    // Harness loads <DSH_HOME>/AGENTS.md as the user-global instruction; the workspace stays clean.
    await mkdir(path.join(home,'dsh'),{mode:0o700,recursive:true});
    // The Host writes inside these folders: before trusting them again, each must still be a real folder at its own
    // place, and Main never follows a link planted inside them.
    for (const folder of [work,path.join(home,'dsh'),path.join(home,'dsh','profiles'),agents]) {
      await mkdir(folder,{mode:0o700,recursive:true});
      const info=await lstat(folder);
      if (info.isSymbolicLink() || !info.isDirectory() || await realpath(folder)!==folder) throw Error('Case working folder was replaced');
    }
    await writeFresh(path.join(home,'dsh','AGENTS.md'),workspaceRules());
    // Upstream's own environment, with the case's Harness home (sessions and workspaces stay per case). Main's tokens
    // are never in it: the peer secret goes over stdin only.
    const inherited=Object.fromEntries(Object.entries(process.env).filter(([key])=>!/^(FT_|FUNDS_TRACE|ELECTRON|NODE_OPTIONS$|DSH_)/.test(key)));
    const env={...inherited,HOME:homedir(),DSH_HOME:path.join(home,'dsh'),DSH_AGENTS_HOME:path.join(home,'agents'),
      PATH:path.dirname(node)+path.delimiter+(process.env.PATH||'/usr/bin:/bin'),DSH_TELEMETRY_DISABLED:'1',FT_WORKBENCH:'1',...commandEnv};
    // Every case starts from the user's settings: the settings Host's profile (plugins, providers, permission…), the
    // credentials and .env saved beside it, and the user's agents. No settings, no start (never upstream's defaults).
    if (role!=='settings' && settingsProfile) {
      const source=await settingsProfile();
      if (!source) throw Error('Settings unavailable');
      settingsUsed=source;
      // First, what any case opened in this run (this one included) changed in its own copy goes into the settings,
      // and the speech files any of them finished downloading are kept for all.
      for (const [other,known] of homes) if (known.role==='case') { await carry(other,source); await keepSpeech(other); }
      const sourceDsh=path.dirname(path.dirname(source)), sourceHome=path.dirname(sourceDsh);
      const target=path.join(home,'dsh','profiles','web'), incoming=target+'.incoming';
      await mkdir(path.dirname(target),{mode:0o700,recursive:true});
      await rm(incoming,{recursive:true,force:true});
      // In turn with the write-back, so the copy is never half of each.
      await inTurn(()=>cp(source,incoming,{recursive:true,verbatimSymlinks:true}));
      await rm(target,{recursive:true,force:true});
      await rename(incoming,target);
      // A start tried on the last settings a case started with (see startHost below).
      if (kept) await layKept(target,kept);
      startedWith=await readKept(target);
      await ownBundles(target);
      if (role==='case') {
        await markSynced(home);
        if (speech.length) await inTurn(()=>quietly('speech files',()=>seedSpeech({home,shared:speechRoot,assets:speech})));
      }
      const absent=error=>{ if(error?.code!=='ENOENT') throw error; };
      // 浏览器 and 终端 call no model: the tools Host gets the settings, not the keys or the agents.
      for (const name of role==='tools' ? [] : ['.credentials.yaml','.env']) {
        await clear(path.join(home,'dsh',name));
        copiedKeys=true;
        await cp(path.join(sourceDsh,name),path.join(home,'dsh',name)).catch(absent);
      }
      // The user's agents and skills from settings; ones created inside this case stay (same names follow settings).
      if (role!=='tools') await cp(path.join(sourceHome,'agents'),agents,{recursive:true,force:true,verbatimSymlinks:true}).catch(absent);
    }
    if (fixture) { env.FT_HARNESS_TEST_MODEL=fixture.model; env.FT_HARNESS_TEST_GATE=fixture.gateDir; }
    if (local) { env.FT_HARNESS_LOCAL_MODEL=local.model; env.FT_LOCAL_MODEL_KEY=local.key; }
    // The settings Host runs no Agent and no commands, and lists the archived conversations of every case.
    if (guard && role!=='settings') confined=await (role==='tools' ? guard.outside(home) : guard.enter(home));
    const launch=list=>confined ? confined.wrap(node,list) : [node,list];
    const args=[cliPath,'--profile','web'];
    const options={cwd:work,env,signal,timeout:START_TIMEOUT_MS,maxBuffer:1024*1024};
    // Phase timings (ms) for start-up measurements: default dump, settings read, merged dump + policy check, Host ready.
    const timings={}, mark=(name,since)=>{timings[name]=Math.round(performance.now()-since);try{onPhase?.(name);}catch{}return performance.now();};
    let phase=performance.now();
    if (!startedWith) await ownBundles(path.join(home,'dsh','profiles','web'));
    composing=true;
    const patch=path.join(home,'workbench.yml');
    const profilePatch=path.join(home,'dsh','profiles','web','cordis.patch.yml');
    const homePatch=path.join(home,'dsh','cordis.patch.yml');
    const useLocalDefault=async()=>{
      const saved=await savedModel(homePatch);
      // A home-owned choice cannot be updated by the profile editor. Substitute only the retired
      // local role on this launch, without rewriting the user's higher-priority configuration.
      if (saved) return local?.model==='qwen35-9b' && !saved.disabled && saved.config?.provider===localProvider && saved.config.model==='qwen35-4b';
      return !await savedModel(profilePatch);
    };
    // The check compares upstream defaults and the final composition. A local 9B case also checks
    // the user's presets before applying its compaction policy. Reuse skips the CLI checks only:
    // every running Host still reads its policy back (fundstrace-policy-ready).
    const checkKey=await compositionKey({manifestSha256,policyDigest,node,args,role,home,entries,overlay,fixture:Boolean(fixture),
      model:env.FT_HARNESS_TEST_MODEL||env.FT_HARNESS_LOCAL_MODEL||''});
    const checked=path.join(home,'composition-check.json');
    const cached=await readFile(checked,'utf8').then(JSON.parse).catch(()=>null);
    const address=localAddress(entries);
    const reused=cached?.key===checkKey && typeof cached.patch==='string' ? patchFromTemplate(cached.patch,address) : null;
    if (reused!==null) {
      await writeFresh(patch,reused);
      args.push('--patch',patch);
      timings.reused=1;
      phase=mark('compositionReused',phase);
    } else {
    await clear(checked);
    const base=await run(...launch([...args,'--dump-default-config']),options);
    phase=mark('defaultDump',phase);
    const localProfile=role==='case' && (waiting || local?.model==='qwen35-9b')
      ? (await run(...launch([...args,'--dump-config']),options)).stdout : undefined;
    // The same release on an untouched profile, asked for only when the user's own bundles changed the default dump.
    // They are upstream's optional ones from this runtime (ownBundles).
    const pristine=async()=>{
      const fresh=path.join(home,'composition-pristine'), gone={recursive:true,force:true,maxRetries:5,retryDelay:100};
      await rm(fresh,gone);
      try { return (await run(...launch([cliPath,'--profile','web','--dump-default-config']),{...options,env:{...env,DSH_HOME:fresh}})).stdout; }
      finally { await rm(fresh,gone); }
    };
    const yaml=await createHarnessPolicy({runtimeDir,dump:base.stdout,localProfile,pristine});
    const insert=entries.map(e=>'    - id: '+e.id+'\n      name: '+JSON.stringify(e.name)+(e.config?'\n      config: '+JSON.stringify(e.config):'')).join('\n');
    // Respect saved defaults (including quoted IDs). A CLI override would also block future user changes.
    const defaultModel=local && !await useLocalDefault() ? '' : overlay;
    const content=yaml.trimEnd()+'\n'+defaultModel+'\n- insert:\n'+insert+'\n';
    await writeFresh(patch,content);
    args.push('--patch',patch);
    phase=performance.now();
    const merged=await run(...launch([...args,'--dump-config']),options);
    phase=mark('mergedDump',phase);
    await verifyHarnessPolicy({runtimeDir,dump:merged.stdout,extraEntries:entries});
    phase=mark('policyCheck',phase);
    const template=patchTemplate(content,address);
    if (template!==null) await writeFresh(checked,JSON.stringify({key:checkKey,patch:template}));
    }
    const port=await availablePort(), peer=randomBytes(32).toString('hex');
    signal.throwIfAborted();
    const child=spawn(...launch([...args,'--host','127.0.0.1','--port',String(port),'--no-open']),
      {cwd:work,env,stdio:['pipe','ignore','ignore','ipc']});
    child.stdin.on('error',()=>{});child.stdin.end(peer);
    if (role==='case') kb?.attach(child);
    const canvas = queries ? canvasBridge.attach(child) : undefined;
    const exited=new Promise(resolve=>{child.once('error',resolve);child.once('exit',resolve);});
    const stop=async()=>{
      // On Windows the Host's own children (terminals, LibreOffice, the Agent's commands) outlive a killed node and can
      // hold files in the install folder, so the whole tree goes; elsewhere the Host ends as before.
      if (process.platform==='win32' && child.exitCode===null && child.signalCode===null) await killTree(child.pid);
      if (child.exitCode===null && child.signalCode===null) child.kill();
      const timeout=setTimeout(()=>child.kill('SIGKILL'),2000);
      try{await exited;}finally{clearTimeout(timeout);}
      // A case or tools home keeps no copy of the model keys once its Host is gone (each start copies them again).
      try {
        if (role!=='settings') await dropKeys(home);
        // What the panel changed in this case, and the speech files it downloaded, outlive its Host.
        if (role==='case' && settingsUsed) { await carry(home,settingsUsed); await keepSpeech(home); }
      } finally { await confined?.leave(); } // Its folder closes again to every Host.
    };
    try {
      const deadline=AbortSignal.any([signal,AbortSignal.timeout(START_TIMEOUT_MS)]);
      // The settings bridge shares this pipe: wait for the policy readback itself, ignoring its messages.
      const ready=new Promise((resolve,reject)=>{
        const onMessage=message=>{
          if(message?.type==='fundstrace-policy-failed') console.error('[agent-workbench] '+role+' Host policy readback failed:', String(message.message).slice(0,300));
          if(message?.type==='fundstrace-policy-ready'){child.off('message',onMessage);resolve([message]);}
        };
        child.on('message',onMessage);
        deadline.addEventListener('abort',()=>{child.off('message',onMessage);reject(deadline.reason);},{once:true});
      });
      const first=await Promise.race([ready,exited.then(()=>[])]);
      if(first[0]?.type!=='fundstrace-policy-ready') throw Error('Harness composition check failed');
      // 知识库查证 is optional: a Host whose knowledge provider did not mount still starts, without it.
      if(role==='case' && kb && !first[0].readback?.modelProviders?.includes('fundstrace-knowledge')) console.error('[agent-workbench] knowledge provider unavailable in this case Host');
      if (local?.model==='qwen35-9b') canvas?.enable(local.entry.config.baseURL);
      mark('hostReady',phase);
      if (role==='case') (record.hosts??=new Set()).add(serving=child);
      // These settings start a Host: they are what a later, failing change goes back to.
      if (role==='case' && settingsUsed && startedWith) await inTurn(()=>quietly('settings record',()=>keepGood(settingsUsed,startedWith)));
      // sinceLaunch: from Main's own start to this Host being ready (start-up evidence; numbers only).
      console.log('[agent-workbench] '+role+' Host started', JSON.stringify({...timings,localModel:local?1:0,sinceLaunch:Math.round(process.uptime()*1000)}));
      // Only Main can ask the backend for its current relay. A late offer goes
      // directly to this case process, never into the profile or a renderer.
      const enableLocalModel=waiting ? async () => {
        if (signal.aborted || !child.connected) return;
        const ready=await modelRoute();
        if (ready?.model!=='qwen35-9b') return;
        const implicit=!await savedModel(homePatch) && !await savedModel(profilePatch);
        canvas?.enable(ready.entry.config.baseURL);
        if (!signal.aborted && child.connected) child.send({type:'fundstrace-local-ready',
          route:ready.entry.config,key:ready.key,implicit},()=>{});
      } : undefined;
      // Where the next terminal opens; a reply means that the Host has it.
      let folders=0;
      const openIn=role!=='tools' ? undefined : folder=>new Promise(resolve=>{
        if (!child.connected) return resolve(false);
        const n=++folders, done=value=>{clearTimeout(timer);child.off('message',heard);resolve(value);};
        const heard=message=>{ if(message?.type==='fundstrace-tools-folder-set' && message.n===n) done(true); };
        const timer=setTimeout(()=>done(false),3000);
        child.on('message',heard);
        child.send({type:'fundstrace-tools-folder',path:folder,n},error=>{ if(error) done(false); });
      });
      return {timings,port,peer,work,canvas,openIn,editorRuntime:role==='case'?{node,runtimeDir}:undefined,pid:child.pid,child:role==='settings'?child:undefined,exited,enableLocalModel,stop:async()=>{try{await stop();}finally{release();}},readback:first[0].readback};
    } catch(error) { await stop(); throw error; }
    } catch(error) {
      // A cancelled initialization or a rejected policy can fail after
      // copying the case credentials but before spawning a child.
      try { try { if (copiedKeys) await dropKeys(home); } finally { await confined?.leave(); } } finally { release(); }
      // Refused while composing or starting on these settings, and not cancelled or out of time: the settings may be why.
      if (composing && !signal?.aborted && !['TimeoutError','AbortError'].includes(error?.name) && !error?.killed && error?.code!=='ETIMEDOUT') {
        try { error.settingsStage=true; Object.defineProperty(error,'startedWith',{value:startedWith}); } catch {}
      }
      throw error;
    }
  };
  // A case refused while composing on the present settings is tried once on the last settings a case started with.
  // Only if that start succeeds do the settings go back to them (what they replace is kept in web.replaced): one
  // switch must never keep every Agent from starting, and a failure that has another cause changes nothing.
  const startHost=async request=>{
    try { return await startOnce(request); }
    catch (error) {
      if (!error?.settingsStage || (request.role ?? 'case')!=='case' || request.signal?.aborted || !settingsProfile) throw error;
      const settings=await settingsProfile().catch(()=>null);
      const kept=settings && await goodSettings(settings,error.startedWith).catch(()=>null);
      if (!kept) throw error;
      let host;
      try { host=await startOnce(request,kept); } catch { throw error; }
      console.warn('[agent-workbench] settings went back to the last ones a case started with:',String(error?.message).slice(0,200));
      await inTurn(()=>quietly('settings restore',()=>restoreGood(settings,kept,error.startedWith,settingsQuiet)));
      return host;
    }
  };
  // The homes of these cases (id and created_at as GET /api/cases returns them) that hold conversations, for the
  // settings Host to read. No Host is started for them.
  startHost.homes=async cases=>{
    const found=[];
    const root=caseRoot && await realpath(caseRoot).catch(error=>{ if (error?.code!=='ENOENT') throw error; });
    for (const {id,created} of cases) {
      const caseKey=id+'-'+created;
      const at=caseRoot ? (root ? [path.join(root,caseHomeName(caseKey))] : []) : [...homes].filter(([,record])=>record.caseKey===caseKey).map(([home])=>home);
      for (const home of at) if (await lstat(path.join(home,'dsh','storages')).then(info=>info.isDirectory(),()=>false)) found.push({caseId:id,home});
    }
    return found;
  };
  startHost.unarchive=async ({id,created},sessionId)=>{
    // Within the registry's turn: a Host starting now waits there before it reads the home.
    const live=await withRegistry(async()=>{
      const [at]=await startHost.homes([{id,created}]);
      if (!at) throw Object.assign(Error('DSH_CONFLICT'),{code:'DSH_CONFLICT'});
      const record=homes.get(at.home), [child]=record?.hosts ?? [];
      if (child) return child;
      // Starting or stopping: the file is that Host's.
      if (record?.running) throw Object.assign(Error('DSH_CONFLICT'),{code:'DSH_CONFLICT'});
      await unarchiveStored(at.home,sessionId);
    });
    if (live) await unarchiveLive(live,sessionId);
  };
  // cases: the full list from GET /api/cases (null when it could not be read).
  startHost.purge=async cases=>{
    if (!caseRoot) {
      if (!Array.isArray(cases)) return;
      const liveKeys=new Set(cases.map(c=>String(c.id)+'-'+c.created_at));
      for (const [home,record] of homes) {
        if (record.keep || liveKeys.has(record.caseKey) || record.running) continue;
        homes.delete(home);
        await rm(home,{recursive:true,force:true});
      }
      return;
    }
    await withRegistry(async()=>{
      const {registry,damaged}=await loadRegistry(registryFile);
      if (damaged) { console.warn('[agent-workbench] case registry was damaged and kept aside; nothing is removed'); return; }
      let root;
      try { root=await realpath(caseRoot); } catch (error) { if (error?.code==='ENOENT') return; throw error; }
      const busy=new Set([...homes].filter(([,record])=>record.running).map(([home])=>path.basename(home)));
      const plan=purgePlan({registry:{...registry,dataDir:registry.dataDir&&sameFolder(registry.dataDir,dataDir)?dataDir:registry.dataDir},cases,dataDir,busy});
      if (plan.skipped) { if (plan.skipped!=='case list unavailable') console.warn('[agent-workbench] case homes kept: '+plan.skipped); return; }
      for (const name of plan.remove) {
        const home=path.join(root,name);
        // A registered home already gone (removed by hand) only loses its entry.
        if (!await lstat(home).then(()=>true,error=>{ if(error?.code==='ENOENT') return false; throw error; })) { delete registry.homes[name]; continue; }
        try {
          // What a start rebuilds goes first (keys, profile copy, policy patch and its check): the Recycle Bin gets the conversations
          // and files, with shorter paths.
          await dropKeys(home);
          await rm(path.join(home,'dsh','profiles'),{recursive:true,force:true});
          await rm(path.join(home,'workbench.yml'),{force:true});
          await rm(path.join(home,'composition-check.json'),{force:true});
          // The record of the copied settings, and the case's names for the shared speech files.
          await rm(path.join(home,'profile-synced.json'),{recursive:true,force:true});
          await rm(path.join(home,'dsh','speech-to-text','sensevoice','models'),{recursive:true,force:true});
          await trash(home);
          delete registry.homes[name];
          homes.delete(home);
        } catch (error) {
          if (error?.code==='ENOENT') { delete registry.homes[name]; continue; }
          console.warn('[agent-workbench] a deleted case\'s home stays for the next try:', error?.message);
        }
      }
      await saveRegistry(registryFile,registry);
    });
  };
  return startHost;
}

/** File rules for the embedded Agent: small local models otherwise invent roots such as /workspace, and copy a full
 *  path out with blanks of their own, so none is given to them here. */
export function workspaceRules(){
  return ['# 循迹 FundsTrace 工作目录规则','',
    '- 当前目录就是本案文件夹。只写文件名或相对路径，例如 `notes.md`、`报告/分析.md`；不要写完整路径，也不要使用 `/workspace` 等自拟的根目录。',
    '- 新建 Word、Excel、PowerPoint、PDF 用 `make_office_file`，修改用 `edit_office_file`，不要自己写脚本。工具说已存入本案文件夹，才能告诉用户文件已保存。',
    '- 用中文回复用户。',''].join('\n');
}
