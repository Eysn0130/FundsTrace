import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';

// Called by check-settings in its disposable browser profile and offline DSH Host.
export async function checkArchiveWindows({browser,bench,service,scopes}){
  const context=await browser.newContext({locale:'zh-CN',viewport:{width:1280,height:800}});
  const url=new URL(bench);url.searchParams.set('navDesign','rail');
  const caseId=url.searchParams.get('case_id');
  const history=action=>service.history({action:{...action,caseId},scopes});
  try{
    const [first,second]=await Promise.all([context.newPage(),context.newPage()]);
    await Promise.all([first.goto(url.href),second.goto(url.href)]);
    const agent=p=>p.frameLocator('#agentPreviewDock > iframe:not([hidden])').first();
    const a=agent(first),b=agent(second);
    for(const frame of [a,b])await frame.locator('#agentNavigation').waitFor();
    const name='收款账户复核',message='双窗口原会话回查';
    await a.locator('.nav-thread-pick').filter({hasText:name}).click();
    await a.locator('#draft').fill(message);await a.locator('#send').click();
    await first.waitForFunction(()=>document.querySelector('#agentPreviewDock iframe:not([hidden])').contentDocument.querySelector('#draft').value==='');
    const matches=(await history({op:'search',query:message})).items;
    assert.equal(matches.length,1);
    const id=matches[0].sessionId;
    if(await a.locator('#history').getAttribute('aria-expanded')!=='true')await a.locator('#history').click();
    await a.getByRole('button',{name:name+'的操作',exact:true}).click();
    await a.getByRole('button',{name:'归档会话',exact:true}).click();
    await b.locator('.nav-thread-pick').filter({hasText:name}).waitFor({state:'hidden'});
    await b.getByRole('button',{name:'视图选项',exact:true}).click();
    await b.getByRole('button',{name:'仅已归档',exact:true}).click();
    await b.getByRole('button',{name:name+'的操作',exact:true}).click();
    await b.getByRole('button',{name:'取消归档',exact:true}).click();
    await b.locator('.nav-thread-pick').filter({hasText:name}).waitFor({state:'hidden'});
    assert.equal((await history({op:'search',query:message})).items[0]?.sessionId,id);

    const empty='ft-view-'+randomUUID(),title='合成空归档';
    await history({op:'composer',sessionId:empty});
    await history({op:'rename',sessionId:empty,title});
    await history({op:'archive',sessionId:empty,archived:true});
    await first.evaluate(()=>FundsAppearance.openSettings('archives'));
    const list=first.locator('#fta-panel-archives');
    await list.getByRole('button',{name:title,exact:true}).click();
    await list.getByText('暂无消息',{exact:true}).waitFor();
    await assert.rejects(history({op:'read',sessionId:empty,start:1}));
    await assert.rejects(history({op:'read',sessionId:empty,seq:0,messageId:'missing'}));
    await list.getByRole('button',{name:'返回',exact:true}).click();

    // Isolate the UI invalidation from the registry operation. Once the previous
    // view is inaccessible, the other window's workspace notification must clear
    // its visible row without a manual settings refresh.
    await history({op:'removeArchived',sessionId:empty});
    await second.evaluate(id=>{
      const notice=new BroadcastChannel('funds-history-workspaces');notice.postMessage(id);notice.close();
    },caseId);
    await list.getByRole('button',{name:title,exact:true}).waitFor({state:'hidden'});
    assert.equal((await history({op:'archived'})).items.some(r=>r.sessionId===empty),false);
    console.log('PASS two-window restore targets original DSH journal, empty archive opens, workspace change clears inaccessible archive rows');
  }finally{await context.close()}
}
