import {seedMessages} from '../dsh/seed-copy.js';
import {initialChats,extraChatNames} from './session-seeds.js';

import {openGlobalSearch} from '/static/agent-global-search.js';
const imageName=/\.(?:avif|bmp|gif|heic|heif|ico|jpe?g|png|svg|tiff?|webp)$/i;
export function openSearch({caseList,frames,demoCase,reviewSession,openTarget,restore,previewRows}){
  function chatRows(allowed,includeArchived){
    const rows=[],seenKeys=new Set();
    for(const frame of frames.values()){
      const caseId=frame.dataset.caseId;
      if(!allowed.has(caseId))continue;
      const nav=frame.contentDocument?.defaultView?.agentPreviewPanel?.navigation;
      if(!nav)continue;
      seenKeys.add(frame.dataset.key);
      for(const s of nav.searchRecords()){
        if(!s.name||(s.archived&&!includeArchived))continue;
        const base={caseId,canvasId:reviewSession?null:frame.dataset.canvasId,sessionId:s.id,harnessId:s.harnessId,stamp:s.touched||0};
        rows.push({...base,type:'chat',title:s.name,parts:s.parts});
        for(const f of s.files)rows.push({...base,type:(f.kind==='image'||imageName.test(f.name))?'image':'document',title:f.name,messageId:f.messageId,detail:s.name,thumbnail:f.thumbnail});
      }
    }
    // This fixture already has chats before its Agent panel is first visited.
    const seedKey=reviewSession?demoCase:demoCase+'/0';
    if(allowed.has(demoCase)&&!seenKeys.has(seedKey)){
      const seeds=[...initialChats].reverse();
      if(reviewSession)seeds.push(...extraChatNames.map(name=>({name,seed:name})));
      const saved=previewRows().filter(r=>r.key===seedKey);
      for(const s of seeds){
        const row=saved.find(r=>r.seedKey===s.seed);
        if(row&&(row.status==='removed'||(row.status==='archived'&&!includeArchived)))continue;
        rows.push({type:'chat',caseId:demoCase,canvasId:reviewSession?null:'0',seedKey:s.seed,title:s.name,parts:seedMessages(s.seed),stamp:0});
      }
    }
    return rows;
  }
  return openGlobalSearch({caseList,chatRows,openTarget,restore});
}
