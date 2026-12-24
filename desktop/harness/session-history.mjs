// Only the application-owned DSH Host can read journals. The caller supplies the
// cases admitted by the FundsTrace backend, never paths or scopes from the UI.
import {createHash,randomUUID} from 'node:crypto';
import {mkdir,readFile,writeFile,link,unlink,realpath,readdir} from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {readRegistry} from './workbench/case-archive.mjs';

const digest=s=>createHash('sha256').update(s).digest('hex');
const text=s=>typeof s==='string'&&s.length>0;
const clean=s=>s.replace(/\s+/gu,' ').trim();
const invalid=()=>{throw Object.assign(Error('DSH_INVALID'),{code:'DSH_INVALID'})};
const denied=()=>{throw Object.assign(Error('DSH_CONFLICT'),{code:'DSH_CONFLICT'})};
const MAX_HITS=24, READ_SIZE=128, PAGE_MS=4000, LIST_MS=8000;
const liveId=/^session-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
function project(event){
  const user=event.type==='user/message',assistant=event.type==='assistant/message';
  if(!user&&!assistant)return null;
  const msg=user?event.data:event.data.message;
  if(!msg||msg.source?.kind!==(user?'user':'model')||!text(msg.id))return null;
  const value=msg.content.filter(b=>b.type==='text'&&typeof b.text==='string').map(b=>b.text).join('\n');
  return value?{id:msg.id,seq:event.seq,role:user?'user':'assistant',text:value,time:event.time}:null;
}
function snippet(body,term){
  const normalized=clean(body),at=normalized.toLocaleLowerCase().indexOf(term);
  if(at<0)return null;
  const from=Math.max(0,at-28);
  return (from?'…':'')+normalized.slice(from,from+180);
}
async function loadJournal(persistence,snapshot){
  const h=await persistence.open(snapshot.header.id,'read');
  try{
    if(h.header.cwd!==snapshot.header.cwd||h.header.createdAt!==snapshot.header.createdAt)denied();
    const messages=[];let title='',updatedAt=snapshot.header.createdAt;
    for(let offset=0;;offset+=READ_SIZE){
      const {events}=await h.read(offset,READ_SIZE);
      for(const event of events){
        updatedAt=event.time;
        if(event.type==='session/title'&&text(event.data.title))title=event.data.title;
        const message=project(event);if(message)messages.push(message);
      }
      if(events.length<READ_SIZE)break;
    }
    return {title:title||clean(messages.find(m=>m.role==='user')?.text||'会话').slice(0,60),messages,updatedAt};
  }finally{await h.close()}
}
function caseWorkspacePath(root,owner){return path.join(root,'fundstrace-workspaces',owner)}
/** The same folder as the platform names it: on Windows a stored path may differ in separator or letter case. */
export function samePath(a,b,p=path){return typeof a==='string'&&typeof b==='string'&&!!a&&!!b&&p.isAbsolute(a)&&p.isAbsolute(b)&&p.relative(a,b)===''}
export function createSessionHistory(host,root){
  const registry=host.workspaceRegistry,persistence=host.sessionPersistence,sessions=host.sessions;
  const composerSessions=new WeakSet();
  const links=path.join(root,'fundstrace-workspace-links');
  const cached=new Map();let cacheBytes=0;
  async function journal(persistence,snapshot){
    const id=snapshot.header.id,old=cached.get(id);
    if(old?.revision===snapshot.revision)return old.data;
    if(old){cacheBytes-=old.bytes;cached.delete(id)}
    const data=await loadJournal(persistence,snapshot);
    const bytes=data.messages.reduce((n,m)=>n+Buffer.byteLength(m.text)+128,0);
    if(bytes<=4*1024*1024){
      while(cached.size&&(cached.size>=48||cacheBytes+bytes>12*1024*1024)){const key=cached.keys().next().value;cacheBytes-=cached.get(key).bytes;cached.delete(key)}
      cached.set(id,{revision:snapshot.revision,data,bytes});cacheBytes+=bytes;
    }
    return data;
  }
  const removedDir = owner => path.join(root, 'fundstrace-removed-chats', owner);
  async function removedMarkers(owner) {
    try { return await readdir(removedDir(owner)); }
    catch (error) { if (error.code === 'ENOENT') return []; throw error; }
  }
  async function markRemoved(owner, marker) {
    await mkdir(removedDir(owner), {recursive:true, mode:0o700});
    try { await writeFile(path.join(removedDir(owner), marker), '', {flag:'wx', mode:0o600}); }
    catch (error) { if (error.code !== 'EEXIST') throw error; }
  }
  async function readLink(id){
    try{return await readFile(path.join(links,digest(id)),'utf8')}
    catch(error){if(error.code==='ENOENT')return null;throw error}
  }
  // A case's own conversations, from the files its Host keeps (Main names the home). Read handles only: nothing is
  // written there, and a Host running for the case is not disturbed. As in the panel, a side conversation belongs to
  // the one it was opened from and is not listed.
  async function inCase(home,work){
    const listed=await readRegistry(home),folder=path.join(home,'dsh','sessions');
    if(!listed)return;
    const members=new Set(listed.spaces.filter(w=>samePath(w.path,path.join(home,'workspace'))).flatMap(w=>w.sessionIds));
    if(!members.size)return;
    try{if(await realpath(folder)!==folder)throw Error('Case conversations were replaced')}
    catch(error){if(error.code==='ENOENT')return;throw error}
    const {default:plugin,...named}=await import(pathToFileURL(createRequire(process.argv[1]).resolve('@deepseek-ai/dsh-session-persistence-jsonl')).href);
    const scope=host.isolate('sessionPersistence'),reader=scope.plugin(plugin??named,{root:folder});
    try{
      await reader.await();
      return await work({persistence:scope.get('sessionPersistence'),members,archived:listed.archived.filter(id=>members.has(id))});
    }finally{await reader.dispose()}
  }
  return async function operate({action,scopes,allowLink=false,homes=[]}){
    if(!action||!Array.isArray(scopes))invalid();
    const owners=new Map();
    for(const scope of scopes){
      if(!/^[1-9]\d*$/.test(scope.id)||!text(scope.created))invalid();
      owners.set(digest(scope.id+'\n'+scope.created),scope.id);
    }
    const owner=[...owners].find(([,id])=>id===action.caseId)?.[0];
    // Live case Hosts own their journals. FundsTrace records only the user's
    // decision to omit a Session, scoped to the backend's case incarnation.
    if(action.op==='removedLive'||action.op==='removeLive'){
      if(!owner||!scopes.some(s=>s.id===action.caseId&&s.created===action.created))denied();
      if(action.op==='removedLive')return {ids:(await removedMarkers(owner)).filter(id=>liveId.test(id))};
      if(!text(action.sessionId)||!liveId.test(action.sessionId))invalid();
      await markRemoved(owner,action.sessionId);
      return {};
    }
    const caseRoot=path.join(root,'fundstrace-workspaces');
    function directoryOwner(cwd){
      if(!cwd||path.relative(caseRoot,path.dirname(cwd)))return undefined;
      const name=path.basename(cwd);
      return /^[a-f0-9]{64}$/.test(name)?name:undefined;
    }
    const workspaces=await Promise.all(registry.list().map(async w=>{
      const inside=path.relative(caseRoot,w.path),native=!inside||inside!=='..'&&!inside.startsWith('..'+path.sep)&&!path.isAbsolute(inside);
      return {w,native,key:native?directoryOwner(w.path):await readLink(w.id)};
    }));
    if(action.op==='workspaces'||action.op==='link'||action.op==='unlink'){
      if(!allowLink||!owner)denied();
      const choices=workspaces.filter(r=>!r.native&&(!r.key||r.key===owner));
      if(action.op==='workspaces')return {items:choices.map(({w,key})=>({id:w.id,title:w.title,linked:key===owner}))};
      const selected=choices.find(({w})=>w.id===action.workspaceId);
      if(!selected)denied();
      const dest=path.join(links,digest(selected.w.id));
      if(action.op==='unlink'){if(selected.key!==owner)denied();await unlink(dest);return {}}
      if(selected.key===owner)return {};
      await mkdir(links,{recursive:true,mode:0o700});
      const tmp=dest+'.'+randomUUID();
      await writeFile(tmp,owner,{mode:0o600,flag:'wx'});
      try{await link(tmp,dest)}catch(e){if(e.code!=='EEXIST'||await readLink(selected.w.id)!==owner)throw e}
      finally{await unlink(tmp)}
      return {};
    }
    const assigned=new Map(),paths=new Map();
    for(const {w,key} of workspaces){
      // Explicit workspace membership takes precedence over a legacy cwd-only
      // journal. Conflicting evidence must never assign the same journal twice.
      paths.set(w.path,paths.has(w.path)&&paths.get(w.path)!==key?null:key);

      for(const id of w.sessionIds){
        const existing=assigned.get(id);
        assigned.set(id,existing===undefined||existing===key?key:null);
      }
    }
    function belongs(header){
      const direct=directoryOwner(header.cwd)??paths.get(header.cwd);
      const key=assigned.has(header.id)?assigned.get(header.id):direct;
      return key&&(direct===undefined||direct===key)?owners.get(key):undefined;
    }
    // Removing a conversation from FundsTrace is scoped to this case incarnation.
    // The upstream DSH journal (including an explicitly linked workspace) stays intact.
    const removed=new Map(await Promise.all([...owners].map(async ([key,id])=>[id,new Set(await removedMarkers(key))])));
    const hidden=(id,caseId)=>removed.get(caseId)?.has(digest(id))||removed.get(caseId)?.has(id);
    const cases=homes.filter(h=>[...owners.values()].includes(h.caseId));
    const ownCase=liveId.test(action.sessionId??'')&&owner?cases.filter(h=>h.caseId===action.caseId):[];
    if(action.op==='archived'){
      const items=[];
      for(const id of registry.archivedSessionIds){
        const snapshot=await persistence.stat(id),caseId=snapshot&&belongs(snapshot.header);
        if(!caseId||hidden(id,caseId))continue;
        const doc=await journal(persistence,snapshot);
        items.push({caseId,sessionId:id,title:doc.title,hasMessages:Boolean(doc.messages.length),stamp:doc.updatedAt});
      }
      // One case, or one conversation, that cannot be read leaves the others listed.
      // So does running out of time: the answer goes back before Main stops waiting for it.
      const began=Date.now(),late=()=>Date.now()-began>LIST_MS;
      let incomplete=false;
      for(const {caseId,home} of cases){
        if(late()){incomplete=true;break}
        try{
          await inCase(home,async({persistence,archived})=>{
            for(const id of archived){
              if(hidden(id,caseId))continue;
              if(late()){incomplete=true;break}
              try{
                const snapshot=await persistence.stat(id);
                if(!snapshot||snapshot.header.parentSession)continue;
                const doc=await journal(persistence,snapshot);
                items.push({caseId,sessionId:id,title:doc.title,hasMessages:Boolean(doc.messages.length),stamp:doc.updatedAt});
              }catch{incomplete=true}
            }
          });
        }catch{incomplete=true}
      }
      return {items,...(incomplete?{incomplete}:{})};
    }
    if(action.op==='restoreArchived'||action.op==='removeArchived'||action.op==='remove'){
      const id=action.sessionId;
      if(!owner||!text(id)||id.length>256)invalid();
      if(action.op!=='remove')for(const {home} of ownCase){
        const found=await inCase(home,({members,archived})=>({member:members.has(id),archived:archived.includes(id)}));
        if(!found?.member)continue;
        if(!found.archived||hidden(id,action.caseId))denied();
        // The case's list is not this Host's to change: Main has it changed (host.mjs).
        if(action.op==='restoreArchived')return {restoreIn:'case'};
        await markRemoved(owner,id);
        return {};
      }
      const snapshot=await persistence.stat(id);
      if(action.op==='remove'){
        if(!/^ft-view-[a-f0-9-]{36}$/.test(id)||(snapshot&&!samePath(snapshot.header.cwd,caseWorkspacePath(root,owner))))denied();
      }else if(!snapshot||!new Set(registry.archivedSessionIds).has(id))denied();
      if(snapshot&&belongs(snapshot.header)!==action.caseId)denied();
      if(action.op==='restoreArchived'){
        if(hidden(id,action.caseId))denied();
        await registry.unarchiveSession(id);
      }else{
        await markRemoved(owner,digest(id));
      }
      return {};
    }
    if(text(action.sessionId)&&hidden(action.sessionId,action.caseId))denied();
    if(['composer','selectModel','setTeam'].includes(action.op)){
      const id=action.sessionId,ctl=host.get('sessionController'),signal=AbortSignal.timeout(8000);
      if(!ctl||!owner||!/^ft-view-[a-f0-9-]{36}$/.test(id)||new Set(registry.archivedSessionIds).has(id))denied();
      const cwd=caseWorkspacePath(root,owner),existing=await persistence.stat(id);
      if(existing&&(!samePath(existing.header.cwd,cwd)||belongs(existing.header)!==action.caseId))denied();
      if(!existing&&!sessions.get(id)){
        await mkdir(cwd,{recursive:true,mode:0o700});
        const ws=workspaces.find(r=>samePath(r.w.path,cwd))?.w||await registry.create(await realpath(cwd),'FundsTrace '+action.caseId);
        const created=await ctl.create({sessionId:id,workspaceId:ws.id});if(created.sessionId!==id)denied();
      }
      const {agent}=await ctl.resolveAgent(id);
      if(!agent||!samePath(agent.session.header.cwd,cwd))denied();
      composerSessions.add(agent.session);
      const read=async()=>(await ctl.projections({sessionId:id},signal))?.values;
      const catalog=await ctl.modelCatalog(),prior=await read();
      if(action.op==='selectModel'){
        const group=catalog.groups.find(g=>g.id===action.provider),route=group?.models.find(m=>m.id===action.model);
        if(!prior?.modelSelection||!route||(action.effort!=null&&!route.reasoning?.efforts.some(e=>e.id===action.effort)))invalid();
        await ctl.selectModel({sessionId:id,provider:group.id,model:route.id,...(action.effort!=null?{reasoningEffort:action.effort}:{})});
      }else if(action.op==='setTeam'){
        if(!prior?.agentTeam||typeof action.enabled!=='boolean')invalid();
        if(!action.enabled&&prior.agentTeam.enabled&&prior.modelSelection?.lastUsed&&action.confirmed!==true)denied();
        await host.get('agentTeams').setEnabled(agent,action.enabled,signal);
      }
      await sessions.flush(agent.session);
      const values=action.op==='composer'?prior:await read();
      return {groups:catalog.groups.map(({id,name,models})=>({id,name,models:models.map(({id,name,reasoning})=>({id,name,reasoning}))})),
        selected:values?.modelSelection?.next??catalog.default,team:values?.agentTeam?.enabled??null,used:Boolean(values?.modelSelection?.lastUsed)};
    }
    if(action.op==='record'){
      if(!owner||typeof action.sessionId!=='string'||!/^ft-view-[a-f0-9-]{36}$/.test(action.sessionId)||
        !/^[a-f0-9-]{36}$/.test(action.messageId)||!text(action.text)||Buffer.byteLength(action.text)>60000||!text(action.title)||action.title.length>180)invalid();
      const cwd=caseWorkspacePath(root,owner);
      await mkdir(cwd,{recursive:true,mode:0o700});
      const existing=await persistence.stat(action.sessionId);
      if(existing&&(!samePath(existing.header.cwd,cwd)||belongs(existing.header)!==action.caseId))denied();
      const w=workspaces.find(r=>samePath(r.w.path,cwd))?.w||await registry.create(await realpath(cwd),'FundsTrace '+action.caseId);
      // Only the preview owns ft-view- journals. Actual Harness conversations
      // enter through the read path with their original IDs and events.
      const live=sessions.get(action.sessionId);
      if(live&&!composerSessions.has(live))denied();
      const resolver=createRequire(process.argv[1]);
      const {Session,snapshotSessionEvent}=await import(pathToFileURL(resolver.resolve('@deepseek-ai/dsh-session')).href);
      const h=live?null:existing?await persistence.open(action.sessionId,'write'):
        await persistence.create({...Session.create(action.sessionId).header,cwd});
      try{
        const events=live?live.snapshotEvents():(await h.read()).events,seen=events.find(e=>e.type==='user/message'&&e.data.id===action.messageId);
        if(seen&&project(seen)?.text!==action.text)denied();
        if(!seen){
          const boundary=events.findLast(e=>e.type==='turn/start'||e.type==='turn/end');
          if(boundary?.type==='turn/start')denied();
          const session=live||Session.create(h.id,undefined,h.header);
          const turn=1+(boundary?.data.turn??0);
          const batch=session.append([
            ...(!events.some(e=>e.type==='session/title')?[['session/title',{title:action.title,messageSeqs:[],source:{kind:'user'}}]]:[]),
            ['turn/start',{turn}],['step/start',{turn,step:1}],
            ['user/message',{id:action.messageId,role:'user',source:{kind:'user'},content:[{type:'text',text:action.text}]},{surfaceOp:'append'}],
            ['step/end',{turn,step:1}],['turn/end',{turn,reason:{kind:'completed'}}],
          ]);
          if(h)await h.append(batch.map((event,index)=>snapshotSessionEvent({...event,seq:events.length+index})));
        }
        if(live)await sessions.flush(live);else await h.flush();
        await w.attachSession(action.sessionId);
      }finally{await h?.close()}
      return {id:action.sessionId};
    }
    if(action.op==='archive'||action.op==='rename'){
      if(!owner||!/^ft-view-[a-f0-9-]{36}$/.test(action.sessionId))invalid();
      const stored=await persistence.stat(action.sessionId);
      if(!stored)return {};
      if(belongs(stored.header)!==action.caseId||!samePath(stored.header.cwd,caseWorkspacePath(root,owner)))denied();
      if(action.op==='archive'){
        if(typeof action.archived!=='boolean')invalid();
        if(action.archived)await registry.archiveSession(action.sessionId);else await registry.unarchiveSession(action.sessionId);
      }else{
        if(!text(action.title)||action.title.length>180)invalid();
        if(composerSessions.has(sessions.get(action.sessionId))){
          await host.get('sessionController').rename({sessionId:action.sessionId,title:action.title});
          await sessions.flush(sessions.get(action.sessionId));return {};
        }
        const h=await persistence.open(action.sessionId,'write');
        try{
          const {events}=await h.read();
          if(events.findLast(e=>e.type==='session/title')?.data.title!==action.title){
            await h.append([{type:'session/title',data:{title:action.title,messageSeqs:[],source:{kind:'user'}},time:Date.now(),seq:events.length}]);await h.flush();
          }
        }finally{await h.close()}
      }
      return {};
    }
    if(action.op==='read'){
      if(!owner||!text(action.sessionId)||(action.seq==null)!=(action.messageId==null))invalid();
      let doc;
      for(const {home} of ownCase)doc??=await inCase(home,async({persistence,members})=>{
        const snapshot=members.has(action.sessionId)&&await persistence.stat(action.sessionId);
        return snapshot?journal(persistence,snapshot):undefined;
      });
      if(!doc){
        const snapshot=await persistence.stat(action.sessionId);
        if(!snapshot||belongs(snapshot.header)!==action.caseId)denied();
        doc=await journal(persistence,snapshot);
      }
      const {title,messages}=doc;
      const at=action.seq==null?0:messages.findIndex(m=>m.seq===action.seq&&m.id===action.messageId);
      if(at<0)denied();
      const start=action.start==null?Math.max(0,at-10):action.start;
      if(!Number.isSafeInteger(start)||start<0||(start>0&&start>=messages.length))invalid();
      return {id:action.sessionId,title,start,total:messages.length,messages:messages.slice(start,start+25)};
    }
    if(action.op!=='search'||typeof action.query!=='string'||action.query.length>1024)invalid();
    const term=clean(action.query).toLocaleLowerCase(),cursor=action.cursor;
    // A page continues in the case it stopped in (cursor.caseId); without one it is still at this Host's own journals.
    if(cursor&&((cursor.caseId==null?!text(cursor.id):typeof cursor.id!=='string'||!text(cursor.caseId))||!Number.isSafeInteger(cursor.seq)||cursor.seq<0))invalid();
    const items=[],began=Date.now();
    let count=0,incomplete=false;
    /** Search these conversations in id order; returns where the page is full, or undefined at their end. */
    async function scan(persistence,snapshots,caseOf,from){
      const rows=snapshots.filter(s=>!from||s.header.id>=from.id).sort((a,b)=>a.header.id<b.header.id?-1:a.header.id>b.header.id?1:0);
      for(const snapshot of rows){
        const id=snapshot.header.id,after=id===from?.id?from.seq:0;
        if(++count>12)return {id,seq:0};
        let doc;
        try{doc=await journal(persistence,snapshot)}catch{incomplete=true;continue}
        if(!doc.messages.length)continue;
        const base={type:'chat',history:true,caseId:caseOf(snapshot.header),sessionId:id,title:doc.title,stamp:doc.messages.at(-1).time};
        let matched=false;
        if(term&&action.body!==false)for(const m of doc.messages){
          if(m.seq<after)continue;
          const excerpt=snippet(m.text,term);if(excerpt===null)continue;
          if(items.length>=MAX_HITS)return {id,seq:m.seq};
          items.push({...base,seq:m.seq,messageId:m.id,snippet:excerpt,stamp:m.time});matched=true;
        }
        if(!matched&&!after&&(!term||snippet(doc.title,term)!==null))items.push(base);
      }
    }
    if(cursor?.caseId==null){
      const archived=new Set(registry.archivedSessionIds);
      const next=await scan(persistence,(await persistence.list()).filter(s=>belongs(s.header)&&!hidden(s.header.id,belongs(s.header))&&
        (!archived.has(s.header.id)||action.archived)),belongs,cursor);
      if(next)return {items,incomplete,next};
    }
    let at=0;
    if(cursor?.caseId!=null){
      at=cases.findIndex(h=>h.caseId===cursor.caseId);
      // The case's home went away in between.
      if(at<0)return {items,incomplete:true};
    }
    for(let i=at;i<cases.length;i++){
      const {caseId,home}=cases[i];
      if(i>at&&Date.now()-began>PAGE_MS)return {items,incomplete,next:{caseId,id:'',seq:0}};
      try{
        const next=await inCase(home,async({persistence,members,archived})=>{
          const away=new Set(archived);
          return scan(persistence,(await persistence.list()).filter(({header:{id,parentSession}})=>members.has(id)&&!parentSession&&!hidden(id,caseId)&&(!away.has(id)||action.archived)),
            ()=>caseId,cursor?.caseId===caseId?cursor:undefined);
        });
        if(next)return {items,incomplete,next:{caseId,...next}};
      }catch{incomplete=true}
    }
    return {items,incomplete};
  };
}
