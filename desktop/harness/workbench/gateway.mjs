import http from 'node:http';
import { canvasBridge, preparePrompt } from './canvas-query.mjs';
import { fileVersions } from './versions.mjs';
import { inspectBrowserPoint } from './browser-point.mjs';
import { randomBytes, randomUUID } from 'node:crypto';
import { readFile, realpath } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { below, caseRelative as listedId, listOutputs, resolveOutput, renameOutput, trashOutput, saveCanvas, readCanvas, createCanvas } from './outputs.mjs';

const desktopHeader = 'x-fundstrace-desktop';
const ownerHeader = 'x-ft-owned-view';
const relayHeaders = ['accept','accept-language','content-type','content-length','range','if-none-match','if-modified-since'];
const businessHeaders = ['x-fundstrace-review','x-fundstrace-graph','x-fundstrace-preview-id'];
const upgradeHeaders = ['connection','upgrade','sec-websocket-key','sec-websocket-version','sec-websocket-protocol'];
const prefix = '/__agent/';
const assets = new Map([['loader.js', 'loader.js']].map(([route, name]) => [prefix + route, new URL(name, import.meta.url)]));
// FundsTrace's own workbench chrome: the confirmed panel, sidebar, composer and avatar.
const uiPrefix = prefix + 'ui/';
// Development serves it from docs/prototypes; the installed app passes harness-adapter/ui.
const defaultUiRoot = fileURLToPath(new URL('../../../docs/prototypes/agent-workbench/', import.meta.url));
const uiTypes = {'.js':'application/javascript','.mjs':'application/javascript','.css':'text/css','.html':'text/html; charset=utf-8',
  '.svg':'image/svg+xml','.png':'image/png','.json':'application/json','.woff2':'font/woff2','.txt':'text/plain; charset=utf-8'};

async function uiAsset(target, uiRoot) {
  const relative = decodeURIComponent(new URL(target, 'http://local').pathname.slice(uiPrefix.length));
  const type = uiTypes[path.extname(relative)];
  if (!type || relative.split('/').some(part => !part || part.startsWith('.'))) return null;
  const root = await realpath(uiRoot);
  const file = await realpath(path.join(root, relative)).catch(() => null);
  if (!file || !below(root, file)) return null;
  return {type, bytes:await readFile(file)};
}

function forward(incoming, port, pathname, credentials, upgrade = false) {
  const headers = { ...credentials };
  for (const key of (upgrade ? upgradeHeaders : relayHeaders)) {
    if (incoming.headers[key]) headers[key] = incoming.headers[key];
  }
  return http.request({ hostname:'127.0.0.1', port, path:pathname, method:incoming.method, headers, agent:false });
}

// onHostPhase (optional): each case Host's start phases, for the startup page.
// What a page of the app may load, whatever an answer, a file or the wiki puts into it: the app itself and what the
// page holds in memory. Previews (blob: and srcdoc documents) inherit it. frame-src stays open for the browser tab;
// Main lets a frame of the app reach a site only there (classifyRequest in desktop/host-policy.cjs).
export const contentPolicy = origin => {
  const own = "'self' data: blob:";
  return ["script-src 'self' 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' data: blob:", "style-src 'unsafe-inline' "+own,
    'img-src '+own, 'media-src '+own, 'font-src '+own, 'connect-src '+own+' '+origin.replace(/^http/,'ws'), "worker-src "+own,
    'object-src '+own, "manifest-src 'self'", "form-action 'self'", "base-uri 'self'"].join('; ');
};

export async function createGateway({ backendOrigin, bootstrap, startHost, shell: system, uiRoot = defaultUiRoot, confirmVersion = async () => false, onHostPhase }) {
  const backend = new URL(backendOrigin);
  if (backend.hostname !== '127.0.0.1' || backend.protocol !== 'http:') throw Error('Expected a local sidecar');
  const owners = new Map(), keys = new Map();
  const server = http.createServer();
  const retirements = new Set();
  let origin;

  // Hosts are shared by key (a case incarnation, or a tools slot): every window on the same case talks to one Host,
  // so two never run on the same home. An entry starts with its own abort signal (a window leaving mid-start does
  // not cancel the others), stops when its last binding is released, and a later open waits for that stop. If the
  // Host exits on its own, every binding on it is dropped and the next open starts a new one.
  const hosts = new Map();
  let generation = 0;
  const startCase = (caseId, caseKey, signal) => startHost({caseId, caseKey, identity:caseKey, signal,
    onPhase:casePhase, canvasBridge:canvasBridge(backend.port, bootstrap, caseKey, signal)});
  // A Host started ahead of any window (prewarm): held by one reference until the first open of any case.
  let warm = null, warming = false, opened = false, letGo = false;
  // Once let go (an open took over, Main's deadline, quitting), a Host still being started ahead is let go as it arrives.
  function releaseWarm() { letGo = true; const entry = warm; warm = null; if (entry) releaseHost(entry); }
  const casePhase = name => { try { onHostPhase?.(name); } catch { /* The startup page only listens. */ } };
  async function caseKeyOf(caseId, signal) {
    if (!/^[1-9][0-9]*$/.test(caseId)) throw Error('Invalid case');
    const response=await fetch(backendOrigin+'/api/cases',{headers:{[desktopHeader]:bootstrap},redirect:'error',signal});
    if (!response.ok) throw Error('Case unavailable');
    const cases=await response.json();
    const selected=cases.find(c=>String(c.id)===caseId);
    if (!selected || !selected.created_at) throw Error('Case unavailable');
    return caseId+'-'+selected.created_at;
  }
  async function acquireHost(key, start, request) {
    for (;;) {
      // The last owner may have navigated away while a former Host stopped.
      request?.throwIfAborted();
      const entry = hosts.get(key);
      if (!entry) break;
      if (!entry.stopping) { entry.refs++; return entry; }
      await entry.stopping;
    }
    const entry = { key, refs:1, abort:new AbortController(), stopping:null, host:null };
    entry.opening = start(entry.abort.signal);
    hosts.set(key, entry);
    entry.opening.then(host => {
      entry.host = host;
      void host.exited?.then(() => { if (!entry.stopping) dropHost(entry); });
    }, () => { if (hosts.get(key) === entry && !entry.stopping) retireHost(entry); });
    return entry;
  }
  function retireHost(entry) {
    if (entry.stopping) return entry.stopping;
    entry.abort.abort();
    entry.stopping = entry.opening.then(host => host.stop(), () => {}).finally(() => { if (hosts.get(entry.key) === entry) hosts.delete(entry.key); });
    retirements.add(entry.stopping);
    void entry.stopping.finally(() => retirements.delete(entry.stopping));
    return entry.stopping;
  }
  function releaseHost(entry) {
    if (!entry) return;
    entry.refs--;
    if (entry.refs <= 0) retireHost(entry);
  }
  // The Host went away by itself: its bindings in every window go with it.
  function dropHost(entry) {
    for (const view of owners.values()) for (const slot of ['binding', 'tools']) if (view[slot]?.entry === entry) closeBinding(view, slot);
    retireHost(entry);
  }
  function acquireView(id) {
    if (!owners.has(id)) {
      const view = { id, key:randomBytes(32).toString('hex'), binding:null, tools:null, toolsSlot:null };
      owners.set(id,view); keys.set(view.key,view);
    }
    return owners.get(id);
  }
  // A view has the case binding (its conversations and files) and, once asked for, a tools binding (浏览器, 终端) on a
  // workspace of no case, which stays when the case changes.
  // A terminal of the tools page starts in the folder of the case that is open, however it is started; with none, in
  // the tools' own. Told at every change, so that no terminal starts in the case that was open before.
  const place = view => view.tools?.host?.openIn?.(view.binding?.host?.work ?? null).catch(() => false);
  function closeBinding(view, slot = 'binding') {
    const old = view?.[slot];
    if (!old) return;
    view[slot] = null;
    if (slot === 'tools') view.toolsSlot = null; else void place(view);
    retire(old);
  }
  // Each binding releases its Host reference exactly once, whichever way it ends.
  function retire(binding) {
    if (!binding.retired) {
      binding.retired = true;
      binding.canvas?.abort();
      binding.abort.abort();
      for (const socket of binding.connections) socket.destroy();
    }
    // A binding retired while it was still acquiring its Host releases it once it has it (see open).
    if (binding.entry && !binding.released) { binding.released = true; releaseHost(binding.entry); }
  }
  // A window's open still under way is abandoned (its Host reference, if any, is released).
  function abandon(view) {
    if (!view?.opening) return;
    retire(view.opening);
    view.opening = null;
  }
  function authenticated(req) {
    if (req.headers.host !== new URL(origin).host || (req.headers.origin && req.headers.origin !== origin)
        || (req.headers['sec-fetch-site'] && !['same-origin','none'].includes(req.headers['sec-fetch-site']))) return;
    return keys.get(req.headers[ownerHeader]);
  }
  function bound(view, path) {
    for (const binding of [view?.binding, view?.tools]) if (binding?.host && path.startsWith(binding.path)) return binding;
    return undefined;
  }
  // 成果: the bound case's working folder only; nothing outside it is named or served.
  async function outputsRoute(req,res,view,target) {
    const binding = view.binding, host = binding?.host;
    // Which case the next terminal belongs to; `null` where that is not certain, and then none is opened.
    if (target === prefix+'outputs/terminal-folder' && req.method === 'POST') {
      const set = await place(view) === true && view.binding === binding;
      res.writeHead(200,{'content-type':'application/json','cache-control':'no-store'}).end(JSON.stringify({folder:set ? host ? binding.entry.key : '' : null}));
      return;
    }
    if (!host?.work) { res.writeHead(410).end(); return; }
    // The board names its file as the Host does (absolute inside this case's folder) or relative to it.
    const caseRelative = id => listedId(host.work, id);
    const url = new URL(target,'http://local'), action = url.pathname.slice((prefix+'outputs/').length);
    const json = (status,value) => res.writeHead(status,{'content-type':'application/json','cache-control':'no-store'}).end(JSON.stringify(value));
    if (action === 'list' && req.method === 'GET') { json(200,await listOutputs(host.work)); return; }
    // A shown board checks for changes made elsewhere (by the Agent, another window) while it has none of its own.
    if (action === 'read' && req.method === 'GET') {
      const latest = await readCanvas(host.work,caseRelative(url.searchParams.get('id') ?? '')).catch(() => null);
      // Unchanged since the hash the board already holds: the hash alone, not the whole text again.
      json(200,latest && latest.hash === url.searchParams.get('known') ? {hash:latest.hash} : latest); return;
    }
    // 本案文件 row actions: only listed files inside this case's working folder; the host's shell does the rest.
    if (req.method === 'POST' && ['rename','trash','reveal','open','save','create','version','restore-version','edit-file'].includes(action)) {
      // A board can be large; every other action is a few names.
      const limit = action === 'edit-file' ? 5 * 1024 * 1024 : action === 'save' ? 9 * 1024 * 1024 : 4096;
      // Bytes first, decoded once: a character split across chunks must not become U+FFFD.
      const chunks = []; let size = 0;
      for await (const chunk of req) { size += chunk.length; if (size > limit) { res.writeHead(413).end(); return; } chunks.push(chunk); }
      let input; try { input = JSON.parse(Buffer.concat(chunks).toString('utf8')); } catch { res.writeHead(400).end(); return; }
      // The board names its file as the Host does (absolute inside this case's folder) or relative to it.
      if (typeof input?.id === 'string') input.id = caseRelative(input.id);
      if (action === 'version' || action === 'restore-version' || action === 'edit-file') {
        if (!input || input.binding !== binding.path || binding !== view.binding || binding.retired) return json(410,{error:'expired'});
        const current = () => view.binding === binding && !binding.retired && !req.aborted && !res.destroyed;
        const versions = binding.versions ??= fileVersions(host.work, () => view.binding === binding && !binding.retired,
          (id, backup, closing,editing) => confirmVersion(view.id, id, backup, closing,editing),
          {runtime:host.editorRuntime,signal:binding.abort.signal});
        const result=await versions(input,action==='restore-version',current,action==='edit-file').catch(()=>({error:'unavailable'}));
        if (action==='edit-file' && !current()) return json(410,{error:'expired'});
        if (result.pixels) {
          const {pixels,...status}=result;
          const header=Buffer.from(JSON.stringify(status)),size=Buffer.alloc(4);
          size.writeUInt32LE(header.length);
          res.writeHead(200,{'content-type':'application/octet-stream','cache-control':'no-store','x-content-type-options':'nosniff'});
          res.write(size);res.write(header);res.end(pixels);return;
        }
        return json(200,result);
      }
      if (action === 'save') { json(200,await saveCanvas(host.work,input.id,input.text,input.base).catch(() => ({saved:false}))); return; }
      if (action === 'create') { json(200,{id:await createCanvas(host.work,input.name).catch(() => null)}); return; }
      if (action === 'rename') { json(200,{id:await renameOutput(host.work,input.id,input.name)}); return; }
      if (action === 'trash') { json(200,{trashed:await trashOutput(host.work,input.id,file => system.trashItem(file)).catch(() => false)}); return; }
      const file = await resolveOutput(host.work,input.id);
      if (!file) { json(200,{done:false}); return; }
      if (action === 'reveal') { system.showItemInFolder(file); json(200,{done:true}); return; }
      json(200,{done:!(await system.openPath(file))});
      return;
    }
    res.writeHead(404).end();
  }
  function track(binding, socket) {
    binding.connections.add(socket);
    socket.once('close',()=>binding.connections.delete(socket));
  }
  server.on('request',async (req,res)=>{
    const view = authenticated(req);
    if (!view) { res.writeHead(403).end(); return; }
    const target = req.url;
    if (!target.startsWith('/') || target.startsWith('//') || /[\\#]/.test(target)) { res.writeHead(400).end(); return; }
    if (assets.has(target) && req.method === 'GET') {
      try {
        const bytes = await readFile(assets.get(target));
        // Ship the approved renderer in the workbench entry as well. A frame can
        // use the same implementation if its standalone UI module fails to load.
        const renderers = await Promise.all(['matrix-orb.js', 'work-icons.js'].map(name =>
          uiAsset(uiPrefix + 'navigation/' + name, uiRoot)));
        const modules = renderers.filter(Boolean).flatMap(asset => [asset.bytes, Buffer.from('\n')]);
        res.writeHead(200,{'content-type':'application/javascript','cache-control':'no-store'})
          .end(Buffer.concat([...modules, bytes]));
      } catch { res.writeHead(500).end(); }
      return;
    }
    if (target.startsWith(uiPrefix) && req.method === 'GET') {
      const asset = await uiAsset(target, uiRoot).catch(() => null);
      if (!asset) { res.writeHead(404).end(); return; }
      res.writeHead(200,{'content-type':asset.type,'cache-control':'no-store','x-content-type-options':'nosniff','content-security-policy':contentPolicy(origin),'x-dns-prefetch-control':'off'}).end(asset.bytes);
      return;
    }
    if (target.startsWith(prefix+'outputs/')) { await outputsRoute(req,res,view,target).catch(()=>{ if(!res.headersSent) res.writeHead(500); res.end(); }); return; }
    const binding = bound(view,target);
    if (!binding && target.startsWith(prefix)) { res.writeHead(410).end(); return; }
    // Bound documents are loaded only by the app itself (a second guard behind Main's request rules).
    const site = req.headers['sec-fetch-site'];
    if (binding && site && site !== 'same-origin' && site !== 'none') { res.writeHead(403).end(); return; }
    // This port serves renderers only. Main talks directly to the sidecar.
    // Preserve that distinction even if a client supplied no fetch metadata.
    const pageHeaders = {[desktopHeader]:bootstrap, 'sec-fetch-site':site || 'same-origin'};
    if (!binding) {
      for (const name of businessHeaders) {
        if (req.headers[name] !== undefined) pageHeaders[name] = req.headers[name];
      }
    }
    const next = binding
      ? forward(req,binding.host.port,'/'+target.slice(binding.path.length),{'x-ft-harness':binding.host.peer})
      : forward(req,backend.port,target,pageHeaders);
    if (binding) track(binding,next);
    next.on('response',response=>{
      if (binding && view.binding !== binding && view.tools !== binding) { response.destroy(); res.writeHead(410).end(); return; }
      const headers = {...response.headers};
      delete headers['set-cookie'];
      // The upstream request has a private socket. Its lifetime must
      // not force Chromium to reconnect for every file in the workbench.
      delete headers.connection;
      delete headers['keep-alive'];
      if (binding) {
        headers['cache-control']='no-store';
        headers['referrer-policy']='no-referrer';
        if (response.statusCode >= 300 && response.statusCode < 400 && headers.location && !headers.location.startsWith('?')) {
          // The embedded client uses Main-owned peer admission without redirect login. A picture of the case is sent
          // on to its current version, on the same path.
          response.destroy();res.writeHead(502).end();return;
        }
      }
      headers['content-security-policy'] = [headers['content-security-policy'] ?? [], contentPolicy(origin)].flat();
      headers['x-dns-prefetch-control'] = 'off';
      res.writeHead(response.statusCode,headers);
      response.on('error',()=>res.destroy());
      response.pipe(res);
    });
    next.on('error',()=>{if (!res.headersSent) res.writeHead(502); res.end();});
    res.on('close',()=>next.destroy());
    // The page marks each prompt of its own conversation, with 0 while it has no canvas to lend.
    const generation = req.headers['x-ft-canvas-generation'];
    if (binding?.host.canvas?.enabled && generation !== undefined && req.method === 'POST' &&
        ['api/session/prompt','api/session/updateQueue'].includes(target.slice(binding.path.length))) {
      if (!(Number(req.headers['content-length']) <= 1024 * 1024)) {
        next.destroy();
        return res.writeHead(413).end();
      }
      const canvas = binding.canvas && generation === String(binding.canvas.generation) ? binding.canvas : null;
      await preparePrompt(req, res, binding, canvas, next);
    } else req.pipe(next);
  });
  server.on('upgrade',(req,client,head)=>{
    const view = authenticated(req), binding = bound(view,req.url);
    if (!binding || req.url !== binding.path+'api/remote.mux') {client.destroy();return;}
    track(binding,client);
    const next = forward(req,binding.host.port,'/api/remote.mux',{'x-ft-harness':binding.host.peer},true);
    track(binding,next);
    next.on('upgrade',(reply,socket,pending)=>{
      if ((view.binding !== binding && view.tools !== binding) || client.destroyed) {socket.destroy();client.destroy();return;}
      track(binding,socket);
      client.write('HTTP/1.1 101 Switching Protocols\r\n'+reply.rawHeaders.reduce((s,v,i)=>s+v+(i%2?'\r\n':': '),'')+'\r\n');
      if (head.length) socket.write(head);
      if (pending.length) client.write(pending);
      client.on('error',()=>socket.destroy()); socket.on('error',()=>client.destroy());
      client.once('close',()=>socket.destroy()); socket.once('close',()=>client.destroy());
      client.pipe(socket).pipe(client);
    });
    next.on('response',r=>{r.destroy();client.destroy();});
    next.on('error',()=>client.destroy());
    next.end();
  });
  await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve);});
  origin='http://127.0.0.1:'+server.address().port;
  return {
    origin,
    focusedBrowserHost(contents) {
      const tools = owners.get(contents.id)?.tools;
      const browser = contents.focusedFrame;
      if (!tools?.host || tools.retired || !browser?.parent || browser.parent.parent !== contents.mainFrame) return null;
      return browser.parent.url.startsWith(origin + tools.path + '#ft-preview=') ? browser.parent : null;
    },
    browserPoint(contents, request) {
      const owner = owners.get(contents.id);
      const tools = owner?.tools, binding = owner?.binding;
      // The tools host lives across case switches, the originating draft does not.
      const active = () => tools?.host && !tools.retired && owners.get(contents.id) === owner &&
        owner.tools === tools && owner.binding === binding && !binding?.retired;
      return active() ? inspectBrowserPoint(contents, origin + tools.path, request, active) : null;
    },
    headersFor(id) { return {[ownerHeader]:acquireView(id).key}; },
    allowsSocket(id,url) {
      const view=owners.get(id);
      return [view?.binding, view?.tools].some(b => Boolean(b?.host && url === origin.replace('http:','ws:')+b.path+'api/remote.mux'));
    },
    bindCanvas(id, selection) {
      const binding = owners.get(id)?.binding;
      if (!binding || binding.retired || binding.path !== selection?.path) return;
      binding.canvas?.abort();
      binding.canvas = null;
      const {caseId, canvasId, sessionId, revision} = selection;
      if (caseId !== binding.caseId || typeof canvasId !== 'string' || !/^(0|[1-9]\d{0,17})$/.test(canvasId)
          || typeof sessionId !== 'string' || !sessionId || sessionId.length > 256
          || typeof revision !== 'string' || !/^[a-f0-9]{32}$/.test(revision)) return;
      const lifetime = new AbortController();
      binding.canvas = {canvasId, sessionId, revision, generation:++generation,
        signal:lifetime.signal, abort:() => lifetime.abort()};
      return binding.canvas.generation;
    },
    async open(id,caseId) {
      const view=acquireView(id);
      const abort=new AbortController(), binding={abort,connections:new Set(),path:prefix+randomUUID()+'/',host:null,entry:null,caseId};
      // Another case: the old case's binding is revoked now (its requests fail from here on), whatever becomes of this
      // open. Only the same case reopened keeps its binding until the new one is ready.
      if (view.binding && view.binding.caseId!==caseId) closeBinding(view);
      // The newest open of a window wins; an earlier one still under way gives up when it finishes.
      abandon(view);
      view.opening=binding;
      try {
        if (!/^[1-9][0-9]*$/.test(caseId)) throw Error('Invalid case');
        const response=await fetch(backendOrigin+'/api/cases',{headers:{[desktopHeader]:bootstrap},redirect:'error',signal:abort.signal});
        if (!response.ok) throw Error('Case unavailable');
        const cases=await response.json();
        const selected=cases.find(c=>String(c.id)===caseId);
        if (!selected || !selected.created_at) throw Error('Case unavailable');
        abort.signal.throwIfAborted();
        if (view.opening!==binding) throw Error('Superseded');
        const caseKey=caseId+'-'+selected.created_at;
        // Clean-up never stands in the way of opening.
        await startHost.purge?.(cases).catch(error=>console.warn('[agent-workbench] case clean-up skipped:', error?.message));
        if (view.opening!==binding) throw Error('Superseded');
        // The new reference is taken before the old one goes: reopening the same case keeps its Host.
        binding.entry=await acquireHost('case:'+caseKey, signal=>startCase(caseId,caseKey,signal), abort.signal);
        abort.signal.throwIfAborted();
        // The first open takes over from a Host started ahead (the same case shares it; another case lets it go).
        if (!opened) { opened = true; releaseWarm(); }
        binding.host=await binding.entry.opening;
        // A Host that exited as it started is not handed out.
        if (binding.entry.stopping) throw Error('Case conversation ended');
        if (view.opening!==binding || binding.retired || owners.get(id)!==view) throw Error('Superseded');
        const old=view.binding;
        view.binding=binding; view.opening=null;
        void place(view);
        if (old) retire(old);
        return binding.path;
      } catch(error) {
        // Abandoned (a newer open, a case switch, the window closing): whatever stopped it, it gave way.
        const superseded=binding.retired;
        retire(binding);
        if (view.opening===binding) view.opening=null;
        throw superseded ? Error('Superseded') : error;
      }
    },
    // Prewarming is speculative. Only a formal open can initiate case-home cleanup.
    async prewarm(caseId) {
      if (warm || warming || opened || letGo) return false;
      warming = true;
      try {
        const caseKey=await caseKeyOf(String(caseId), AbortSignal.timeout(30000));
        if (opened || letGo) return false;
        const entry=await acquireHost('case:'+caseKey, signal=>startCase(String(caseId),caseKey,signal));
        warm = entry;
        if (opened || letGo) releaseWarm();
        await entry.opening;
        return true;
      } finally { warming = false; }
    },
    releaseWarm,
    // A download may finish after prewarming or while the case is opening.
    // Keep the live Host, bindings, pending edits and running turns intact.
    modelsReady() {
      return Promise.allSettled([...hosts.values()].filter(entry => entry.key.startsWith('case:') && !entry.stopping)
        .map(async entry => {
          const host = await entry.opening;
          if (!entry.stopping && hosts.get(entry.key) === entry) await host.enableLocalModel?.();
        }));
    },
    // The tools binding: one Host per tools slot (the lowest free among open windows), on a workspace of no case,
    // reused until the window navigates away.
    async openTools(id) {
      const view=acquireView(id);
      // Share the whole binding check, not just the Host promise. A waiter
      // on a revoked binding must never receive a later navigation's path.
      if (view.tools) return view.tools.opening;
      const used=new Set([...owners.values()].map(v=>v.toolsSlot).filter(slot=>slot!==null));
      let slot=0; while (used.has(slot)) slot++;
      view.toolsSlot=slot;
      const abort=new AbortController(), binding={abort,connections:new Set(),path:prefix+randomUUID()+'/',host:null,entry:null};
      view.tools=binding;
      binding.opening=(async()=>{
        try {
          binding.entry=await acquireHost('tools:'+slot, signal=>startHost({
            caseId:'tools',caseKey:'fundstrace-tools',identity:'tools-'+slot,role:'tools',signal}), abort.signal);
          abort.signal.throwIfAborted();
          binding.host=await binding.entry.opening;
          if (binding.entry.stopping) throw Error('Tools ended');
          if (view.tools!==binding || binding.retired || owners.get(id)!==view) throw Error('Superseded');
          void place(view);
          return binding.path;
        } catch(error) { if(view.tools===binding) closeBinding(view,'tools'); else retire(binding); throw error; }
      })();
      return binding.opening;
    },
    // The case changed: its binding goes, the tools stay.
    close(id) {const v=owners.get(id);abandon(v);closeBinding(v);},
    // The window navigated away: both go.
    closeAll(id) {const v=owners.get(id);abandon(v);closeBinding(v);closeBinding(v,'tools');},
    forget(id) {const v=owners.get(id);abandon(v);closeBinding(v);closeBinding(v,'tools');if(v)keys.delete(v.key);owners.delete(id);},
    async dispose() {
      releaseWarm();
      for(const v of owners.values()){abandon(v);closeBinding(v);closeBinding(v,'tools');}
      for(const entry of hosts.values()) retireHost(entry);
      owners.clear();keys.clear();
      server.closeAllConnections();
      await Promise.allSettled([...retirements,new Promise(r=>server.close(r))]);
    },
  };
}
