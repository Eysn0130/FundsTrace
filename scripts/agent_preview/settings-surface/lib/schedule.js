// Injected only by FundsTrace's paired Web Host. No caller-supplied RPC names or write payloads.
window.__FT_SCHEDULE_SURFACE__ = function mountSchedule(ctx,parentOrigin,post) {
  const send=(type,payload={})=>window.parent.postMessage({type:'fundstrace-schedule:'+type,...payload},parentOrigin);
  ctx.remoteAccess.whenAccess('schedule/catalog',function*(){
    let shellStyle;
    let closed=false,version=0,loading=false,wantHistory=false,historyVersion=0;
    let catalog=[],deliveries=new Map(),cursors=new Map(),partial=false,reading=false;
    function publishHistory(error=false) {
      if(!closed)send('history',{records:[...deliveries.values()],more:cursors.size>0,partial,error});
    }
    async function readHistory(reset){
      if(reset){
        historyVersion++;
        deliveries=new Map();partial=false;
        cursors=new Map(catalog.filter(t=>t.lastDelivery).map(t=>[t.id,undefined]));
      }
      if(reading || closed)return;
      const token=historyVersion;
      reading=true;
      try{
        // Bound the number of Host requests in flight and leave paginated records accessible.
        for(const [id,before] of [...cursors]){
          const result=await ctx.remote.schedule.history({id,limit:50,...(before?{before}:{})});
          if(closed || token!==historyVersion)return;
          if(!result.ok)throw Error('History unavailable');
          const page=result.value;
          if('code' in page){cursors.delete(id);partial=true;continue}
          const t=catalog.find(row=>row.id===id);
          for(const rec of page.records){
            deliveries.set(id+'/'+rec.messageId,{name:t.title,deliveredAt:rec.deliveredAt});
          }
          partial||=page.earlierRecordsUnavailable||page.earlierRecordsPruned;
          if(page.nextBefore)cursors.set(id,page.nextBefore);else cursors.delete(id);
        }
        publishHistory();
      }catch{if(token===historyVersion)publishHistory(true)}
      finally{reading=false;if(!closed&&token!==historyVersion)void readHistory(false)}
    }
    async function refresh(){
      version++;
      if(loading)return;
      loading=true;
      try{
        for(;;){
          const token=version;
          let result;
          try{result=await ctx.remote.schedule.catalog()}catch{result=null}
          if(closed)return;
          if(token!==version)continue;
          if(!result?.ok){
            catalog=[];historyVersion++;cursors.clear();deliveries.clear();
            send('error');return;
          }
          catalog=result.value;
          post('ready');
          send('catalog',{tasks:catalog.map(t=>({id:t.id,name:t.title,status:t.status,kind:t.kind,scheduledAt:t.scheduledAt}))});
          if(wantHistory)void readHistory(true);
          return;
        }
      }finally{loading=false}
    }
    function command(event){
      if(event.source!==window.parent || event.origin!==parentOrigin)return;
      switch(event.data?.type){
        case 'fundstrace-schedule:read':void refresh();break;
        case 'fundstrace-schedule:history':wantHistory=true;void readHistory(true);break;
        case 'fundstrace-schedule:more':void readHistory(false);break;
        case 'fundstrace-schedule:manage':
          try{
            ctx.layout.selectPanel('schedules');
            if(!shellStyle){
              shellStyle=document.createElement('style');
              // Keep the official right-hand editor, portals and confirmation overlays operable.
              shellStyle.textContent=`
                div:has(>[data-shell-overlay]){grid-template-columns:0 minmax(0,1fr) auto!important}
                div:has(>[data-shell-overlay])>:not(:has(>[data-global-panel])):not([data-rightbar-col]):not([data-shell-overlay]){display:none!important}
                [data-global-panel]{min-width:0}
              `;
              document.head.append(shellStyle);
            }
            send('manager');
          }catch{send('manage-error')}
          break;
      }
    }
    window.addEventListener('message',command);
    yield ()=>window.removeEventListener('message',command);
    yield ctx.remote.$on('schedule/changed',refresh);
    yield ctx.on('connection/reset',refresh);
    yield ()=>{closed=true;historyVersion++;shellStyle?.remove();send('denied');post('unavailable')};
    void refresh();
  });
};
