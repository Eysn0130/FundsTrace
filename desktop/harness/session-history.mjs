// Only the application-owned DSH Host can read journals. The caller supplies the
// cases admitted by the FundsTrace backend, never paths or scopes from the UI.
import {createHash,randomUUID} from 'node:crypto';
import {mkdir,readFile,writeFile,link,unlink,realpath} from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';

const digest=s=>createHash('sha256').update(s).digest('hex');
const text=s=>typeof s==='string'&&s.length>0;
const clean=s=>s.replace(/\s+/gu,' ').trim();
const invalid=()=>{throw Object.assign(Error('DSH_INVALID'),{code:'DSH_INVALID'})};
const denied=()=>{throw Object.assign(Error('DSH_CONFLICT'),{code:'DSH_CONFLICT'})};
const MAX_HITS=24, READ_SIZE=128;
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
    const messages=[];let title='';
    for(let offset=0;;offset+=READ_SIZE){
      const {events}=await h.read(offset,READ_SIZE);
      for(const event of events){
        if(event.type==='session/title'&&text(event.data.title))title=event.data.title;
        const message=project(event);if(message)messages.push(message);
      }
      if(events.length<READ_SIZE)break;
    }
    return {title:title||clean(messages.find(m=>m.role==='user')?.text||'会话').slice(0,60),messages};
  }finally{await h.close()}
}
function caseWorkspacePath(root,owner){return path.join(root,'fundstrace-workspaces',owner)}
export function createSessionHistory(host,root){
  const registry=host.workspaceRegistry,persistence=host.sessionPersistence,sessions=host.sessions;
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
  async function readLink(id){
    try{return await readFile(path.join(links,digest(id)),'utf8')}
    catch(error){if(error.code==='ENOENT')return null;throw error}
  }
  return async function operate({action,scopes,allowLink=false}){
    if(!action||!Array.isArray(scopes))invalid();
    const owners=new Map();
    for(const scope of scopes){
      if(!/^[1-9]\d*$/.test(scope.id)||!text(scope.created))invalid();
      owners.set(digest(scope.id+'\n'+scope.created),scope.id);
    }
    const owner=[...owners].find(([,id])=>id===action.caseId)?.[0];
    const caseRoot=path.join(root,'fundstrace-workspaces');
    function directoryOwner(cwd){
      if(!cwd||path.dirname(cwd)!==caseRoot)return undefined;
      const name=path.basename(cwd);
      return /^[a-f0-9]{64}$/.test(name)?name:undefined;
    }
    const workspaces=await Promise.all(registry.list().map(async w=>{
      const native=w.path===caseRoot||w.path.startsWith(caseRoot+path.sep);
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
    if(action.op==='record'){
      if(!owner||typeof action.sessionId!=='string'||!/^ft-view-[a-f0-9-]{36}$/.test(action.sessionId)||
        !/^[a-f0-9-]{36}$/.test(action.messageId)||!text(action.text)||Buffer.byteLength(action.text)>60000||!text(action.title)||action.title.length>180)invalid();
      const cwd=caseWorkspacePath(root,owner);
      await mkdir(cwd,{recursive:true,mode:0o700});
      const existing=await persistence.stat(action.sessionId);
      if(existing&&(existing.header.cwd!==cwd||belongs(existing.header)!==action.caseId))denied();
      const w=workspaces.find(r=>r.w.path===cwd)?.w||await registry.create(await realpath(cwd),'FundsTrace '+action.caseId);
      // Only the preview owns ft-view- journals. Actual Harness conversations
      // enter through the read path with their original IDs and events.
      if(sessions.get(action.sessionId))denied();
      const resolver=createRequire(process.argv[1]);
      const {Session,snapshotSessionEvent}=await import(pathToFileURL(resolver.resolve('@deepseek-ai/dsh-session')).href);
      const h=existing?await persistence.open(action.sessionId,'write'):
        await persistence.create({...Session.create(action.sessionId).header,cwd});
      try{
        const {events}=await h.read(),seen=events.find(e=>e.type==='user/message'&&e.data.id===action.messageId);
        if(seen&&project(seen)?.text!==action.text)denied();
        if(!seen){
          // This writer owns complete, user-only preview turns. Validate the fresh
          // batch with DSH, then append it at the handle's observed log boundary.
          if(events.length&&!['turn/end','session/title'].includes(events.at(-1).type))denied();
          const session=Session.create(h.id,undefined,h.header);
          const turn=1+(events.findLast(e=>e.type==='turn/start')?.data.turn??0);
          const batch=session.append([
            ...(!events.length?[['session/title',{title:action.title,messageSeqs:[],source:{kind:'user'}}]]:[]),
            ['turn/start',{turn}],['step/start',{turn,step:1}],
            ['user/message',{id:action.messageId,role:'user',source:{kind:'user'},content:[{type:'text',text:action.text}]},{surfaceOp:'append'}],
            ['step/end',{turn,step:1}],['turn/end',{turn,reason:{kind:'completed'}}],
          ]);
          await h.append(batch.map((event,index)=>snapshotSessionEvent({...event,seq:events.length+index})));
        }
        await h.flush();await w.attachSession(action.sessionId);
      }finally{await h.close()}
      return {id:action.sessionId};
    }
    if(action.op==='archive'||action.op==='rename'){
      if(!owner||!/^ft-view-[a-f0-9-]{36}$/.test(action.sessionId))invalid();
      const stored=await persistence.stat(action.sessionId);
      if(!stored)return {};
      if(belongs(stored.header)!==action.caseId||stored.header.cwd!==caseWorkspacePath(root,owner))denied();
      if(action.op==='archive'){
        if(typeof action.archived!=='boolean')invalid();
        if(action.archived)await registry.archiveSession(action.sessionId);else await registry.unarchiveSession(action.sessionId);
      }else{
        if(!text(action.title)||action.title.length>180)invalid();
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
      const snapshot=await persistence.stat(action.sessionId);
      if(!snapshot||belongs(snapshot.header)!==action.caseId)denied();
      const {title,messages}=await journal(persistence,snapshot);
      const at=action.seq==null?0:messages.findIndex(m=>m.seq===action.seq&&m.id===action.messageId);
      if(at<0||!messages.length)denied();
      const start=action.start==null?Math.max(0,at-10):action.start;
      if(!Number.isSafeInteger(start)||start<0||start>=messages.length)invalid();
      return {id:snapshot.header.id,title,start,total:messages.length,messages:messages.slice(start,start+25)};
    }
    if(action.op!=='search'||typeof action.query!=='string'||action.query.length>1024)invalid();
    const term=clean(action.query).toLocaleLowerCase(),cursor=action.cursor;
    if(cursor&&(!text(cursor.id)||!Number.isSafeInteger(cursor.seq)||cursor.seq<0))invalid();
    const archived=new Set(registry.archivedSessionIds),items=[];
    const snapshots=(await persistence.list()).filter(s=>belongs(s.header)&&(!archived.has(s.header.id)||action.archived)&&
      (!cursor||s.header.id>=cursor.id)).sort((a,b)=>a.header.id<b.header.id?-1:a.header.id>b.header.id?1:0);
    let count=0,incomplete=false;
    for(const snapshot of snapshots){
      const id=snapshot.header.id,after=id===cursor?.id?cursor.seq:0;
      if(++count>12)return {items,incomplete,next:{id,seq:0}};
      let doc;
      try{doc=await journal(persistence,snapshot)}catch{incomplete=true;continue}
      if(!doc.messages.length)continue;
      const base={type:'chat',history:true,caseId:belongs(snapshot.header),sessionId:id,title:doc.title,stamp:doc.messages.at(-1).time};
      let matched=false;
      if(term&&action.body!==false)for(const m of doc.messages){
        if(m.seq<after)continue;
        const excerpt=snippet(m.text,term);if(excerpt===null)continue;
        if(items.length>=MAX_HITS)return {items,incomplete,next:{id,seq:m.seq}};
        items.push({...base,seq:m.seq,messageId:m.id,snippet:excerpt,stamp:m.time});matched=true;
      }
      if(!matched&&!after&&(!term||snippet(doc.title,term)!==null))items.push(base);
    }
    return {items,incomplete};
  };
}
