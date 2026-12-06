// Exercise the ordinary FundsTrace settings surface against an isolated official runtime.
import assert from 'node:assert/strict';
import {checkArchiveWindows} from './check-archive-windows.mjs';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
import {createInterface} from 'node:readline';
import {chmodSync,mkdirSync,mkdtempSync,rmSync,writeFileSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {settingsServicePatch,startHarnessSettings} from '../../desktop/harness/settings-service.mjs';
const root=fileURLToPath(new URL('../../',import.meta.url));
const node=process.env.FT_DSH_NODE,cli=process.env.FT_DSH_CLI;
const python=process.env.FT_PREVIEW_PYTHON||path.join(root,'.venv/bin/python');
const review=process.argv.includes('--review');
if(process.platform!=='darwin'||!node||!cli)throw Error('Requires the installed reference runtime and macOS process isolation.');
const {chromium}=await import(process.env.FT_PLAYWRIGHT_MODULE?pathToFileURL(process.env.FT_PLAYWRIGHT_MODULE).href:'playwright');
const dir=mkdtempSync('/private/tmp/ft-settings-native-');
const socket=path.join(dir,'ui.sock'),home=path.join(dir,'home'),patch=path.join(dir,'patch.yml'),policy=path.join(dir,'sandbox.sb');
mkdirSync(home,{mode:0o700});writeFileSync(patch,settingsServicePatch());
writeFileSync(policy,'(version 1)(allow default)(deny file-write*)(allow file-write* (subpath '+JSON.stringify(dir)+') (literal "/dev/null"))(deny network-outbound)(allow network-outbound (remote ip "localhost:*"))');
let engine,service,api,benchProcess,browser;
function runEngine(){
  engine=spawn('/usr/bin/sandbox-exec',['-f',policy,node,'--expose-internals',cli,'--profile','web','--patch',patch,'--host','127.0.0.1','--port','0','--no-open'],{
    cwd:dir,env:{HOME:home,DSH_HOME:path.join(home,'dsh'),TMPDIR:dir,PATH:path.dirname(node)+':/usr/bin:/bin',DSH_TELEMETRY_DISABLED:'1'},
    stdio:['ignore','ignore','ignore','ipc'],
  });
  service=startHarnessSettings({child:engine});
}
async function stopChild(child){
  if(!child||child.exitCode!==null||child.signalCode!==null)return;
  const exited=new Promise(resolve=>child.once('exit',resolve));child.kill('SIGTERM');await exited;
}
async function startBench(){
  benchProcess=spawn(python,['scripts/preview_synthetic.py','--agent-workbench','--port',process.env.FT_REVIEW_PORT||'0','--settings-socket',socket],
    {cwd:root,stdio:['ignore','pipe','pipe']});
  return new Promise((resolve,reject)=>{
    const lines=createInterface({input:benchProcess.stdout});
    const timer=setTimeout(()=>reject(Error('Workbench startup timeout')),45000);
    lines.on('line',line=>{const match=line.match(/^Agent workbench: (http:\/\/127\.0\.0\.1:\d+\/\S+)$/);if(match){clearTimeout(timer);resolve(match[1])}});
    benchProcess.once('exit',code=>{clearTimeout(timer);reject(Error('Workbench exited '+code))});
  });
}
try{
  runEngine();
  const initial=await service.read();
  assert.ok(initial.fields.fontSize&&initial.fields.permission&&initial.providers.length);
  api=createServer(async(req,res)=>{
    res.setHeader('Content-Type','application/json');res.setHeader('Cache-Control','no-store');
    if(!['/settings','/history'].includes(req.url)||!['GET','POST'].includes(req.method)||(req.url==='/history'&&req.method!=='POST')){res.writeHead(404).end('{}');return}
    try{
      let result;
      if(req.method==='GET')result=await service.read();
      else{
        const chunks=[];let length=0;
        for await(const chunk of req){length+=chunk.length;if(length>65536)throw Error('bad size');chunks.push(chunk)}
        const action=JSON.parse(Buffer.concat(chunks));
        if(action.type==='openConfig')throw Error('Desktop action');
        result=req.url==='/history'?await service.history(action):await service.change(action);
      }
      res.end(JSON.stringify({...result,canOpenConfig:false}));
    }catch(err){res.writeHead(/CONFLICT/.test(err.code||'')?409:400).end(JSON.stringify({code:err.code==='DSH_CREDENTIAL_CLEANUP_FAILED'?err.code:'DSH_REJECTED'}))}
  });
  await new Promise((ok,fail)=>api.once('error',fail).listen(socket,ok));chmodSync(socket,0o600);
  const bench=await startBench();
  browser=await chromium.launch({headless:!review,executablePath:process.env.FT_BROWSER});
  const context=await browser.newContext({locale:'zh-CN',viewport:{width:1157,height:777}});
  const page=await context.newPage();page.setDefaultTimeout(12000);
  await page.goto(bench);
  const modal=page.locator('#fundsAppearanceSettings');
  const tab=name=>modal.getByRole('tab',{name,exact:true});
  const open=()=>page.locator('#navSettings').click();
  const close=()=>modal.locator('[data-settings-close]').click();
  const q=id=>modal.locator('[data-preference="'+id+'"]');
  const readback=async(id,value)=>{
    const limit=Date.now()+5000;
    while((await service.read()).fields[id]?.value!==value){if(Date.now()>limit)throw Error('Host readback failed for '+id);await new Promise(r=>setTimeout(r,80))}
  };
  const shots=process.env.FT_SETTINGS_SCREENSHOTS;
  async function screenshot(name){if(shots){mkdirSync(shots,{recursive:true});await modal.screenshot({path:path.join(shots,name+'.png')})}}
  await open();assert.deepEqual(await modal.getByRole('tab').allTextContents(),['外观','会话','模型','权限与隐私','已归档的会话','快捷键','关于与更新']);
  await tab('模型').click();await modal.getByRole('button',{name:'编辑',exact:true}).first().waitFor();await screenshot('模型');
  await page.waitForFunction(()=>window.FundsConversationSettings.snapshot?.providers.some(p=>p.id==='deepseek-official'&&p.auth?.canSet));
  const loaded=await service.read(),official=loaded.providers.find(p=>p.id==='deepseek-official');
  console.log('Reference first run',JSON.stringify({status:official.auth.state,canSet:official.auth.canSet,refs:official.auth.refs,setup:official.needsSetup,active:official.active}));
  assert.equal(official.needsSetup,true);
  const initialKey=modal.getByLabel('API 密钥',{exact:true});
  await initialKey.waitFor();await initialKey.fill('invalid placeholder');await close();
  await modal.getByText('密钥未更新，请检查输入后重试。',{exact:true}).waitFor();
  assert.ok(await modal.isVisible());
  await close();await open();await tab('模型').click();
  await modal.getByRole('button',{name:'编辑',exact:true}).first().click();await modal.locator('input[type=password]').waitFor();
  const advancedLink=modal.getByRole('button',{name:/高级配置/});
  await advancedLink.click();
  const advancedTabs=modal.getByRole('tablist',{name:'高级配置'});
  assert.deepEqual(await advancedTabs.getByRole('tab').allTextContents(),['模型目录','重试策略','连接参数']);
  const directory=modal.getByRole('tabpanel',{name:'模型目录',exact:true});
  const headings=directory.locator('.ft-catalog-model > summary');
  assert.equal(await headings.count(),official.models.length);
  assert.ok((await directory.innerText()).trimStart().startsWith(official.models[0].name||official.models[0].id));
  const lastModel=await headings.last().boundingBox(),addModel=await directory.getByRole('button',{name:'添加模型',exact:true}).boundingBox();
  assert.ok(lastModel&&addModel&&addModel.y>=lastModel.y+lastModel.height);
  assert.ok(!(await modal.getByRole('button',{name:'返回列表',exact:true}).isVisible()));
  for(const [i,model] of official.models.entries()){
    const heading=headings.nth(i);assert.ok((await heading.innerText()).includes(model.id));
    assert.equal(await heading.locator('.ft-model-formats').allTextContents().then(labels=>labels.join('')),
      (model.inputTypes??[]).map(type=>type==='image'?'图像':'文本').join('、'));
    await heading.click();assert.equal(await directory.locator('.ft-catalog-model').nth(i).getByLabel('模型 ID',{exact:true}).inputValue(),model.id);await heading.click();
  }
  await advancedTabs.getByRole('tab',{name:'模型目录'}).press('ArrowRight');
  assert.ok(await modal.getByLabel('重试模式',{exact:true}).isVisible());
  const retryPanel=modal.getByRole('tabpanel',{name:'重试策略',exact:true});
  assert.ok((await retryPanel.innerText()).trimStart().startsWith('重试模式'));
  await advancedTabs.getByRole('tab',{name:'重试策略'}).press('End');
  assert.ok(await modal.getByLabel('服务地址',{exact:true}).isVisible());
  await modal.getByRole('button',{name:'返回连接设置'}).click();
  assert.ok(await advancedLink.evaluate(el=>el===document.activeElement));
  await modal.getByRole('button',{name:'返回列表',exact:true}).click();
  await modal.getByRole('button',{name:/添加模型提供商/}).click();
  await modal.getByLabel('提供商',{exact:true}).selectOption('amazon-bedrock');
  await modal.getByText('AWS 凭据链',{exact:true}).waitFor();assert.ok(!(await modal.getByLabel('服务地址',{exact:true}).isVisible()));
  await screenshot('预置提供商');
  await modal.getByRole('button',{name:/高级配置/}).click();
  await modal.getByRole('tab',{name:'模型目录',exact:true}).waitFor();
  await modal.getByRole('button',{name:'从本地目录选择'}).click();
  const optionCount=await modal.getByLabel('本地模型',{exact:true}).locator('option').count();
  if(!optionCount)await modal.getByLabel('本地模型',{exact:true}).waitFor();
  assert.ok(await modal.getByLabel('本地模型',{exact:true}).locator('option').count()>0);
  const pickedId=await modal.getByLabel('本地模型',{exact:true}).inputValue();
  await modal.getByRole('button',{name:'加入目录',exact:true}).click();
  const picked=directory.locator('.ft-catalog-model').last();
  assert.ok((await picked.locator('summary').first().innerText()).includes(pickedId));
  assert.equal(await picked.locator('.ft-model-formats').count(),0);
  await picked.locator('summary').first().click();
  await picked.getByRole('button',{name:'移除模型',exact:true}).click();
  await modal.getByRole('tab',{name:'重试策略',exact:true}).click();await screenshot('重试策略');
  const retryMode=retryPanel.getByLabel('重试模式',{exact:true});
  await retryMode.selectOption('normal');
  assert.ok(await retryPanel.getByLabel('最大重试次数',{exact:true}).isVisible());
  await retryMode.selectOption('always');
  assert.equal(await retryPanel.getByLabel('最大重试次数',{exact:true}).count(),0);
  await retryMode.selectOption('');
  await modal.getByRole('button',{name:'返回连接设置'}).click();
  await assert.rejects(service.change({type:'addCatalogProvider',id:'amazon-bedrock',revision:initial.providerTypes[0].revision,credential:'invalid placeholder',baseUrl:'http://127.0.0.1:1'}));
  assert.ok(!(await service.read()).providers.find(p=>p.id==='amazon-bedrock').configured);
  await modal.getByRole('button',{name:'添加',exact:true}).click();
  const bedrock=modal.locator('.ft-provider').filter({hasText:'Amazon Bedrock'});
  await bedrock.getByRole('button',{name:'编辑'}).click();await modal.getByRole('button',{name:'移除提供商'}).click();
  await modal.getByRole('dialog').getByRole('button',{name:'移除',exact:true}).click();
  await modal.getByRole('button',{name:/添加模型提供商/}).click();
  await modal.getByRole('button',{name:'自定义 API',exact:true}).click();
  await modal.getByLabel('服务地址',{exact:true}).fill('http://127.0.0.1:1/v1');
  await modal.getByLabel('模型 ID',{exact:true}).fill('local-fixture');
  await modal.getByLabel('协议',{exact:true}).selectOption('google-generative-ai');
  assert.ok(await modal.getByRole('button',{name:'添加',exact:true}).isDisabled());
  await modal.getByRole('button',{name:/高级配置/}).click();
  await tab('连接参数').click();
  assert.match(await modal.getByLabel('提供商标识',{exact:true}).inputValue(),/^local-/);
  await modal.getByLabel('提供商标识',{exact:true}).fill('ft-settings-test');
  await modal.getByRole('tabpanel',{name:'连接参数'}).getByLabel('显示名称',{exact:true}).fill('本地测试');
  await modal.getByRole('button',{name:'返回连接设置'}).click();
  const dummy='preview-placeholder-only';
  await modal.locator('input[type=password]').fill(dummy);
  await modal.getByRole('button',{name:'添加',exact:true}).click();
  const custom=modal.locator('.ft-provider').filter({hasText:'本地测试'});
  await custom.getByText('已配置 API 密钥',{exact:true}).waitFor();
  const verified=await service.read();
  assert.ok(!JSON.stringify(verified).includes(dummy));
  assert.ok(verified.providers.find(p=>p.id==='ft-settings-test')?.models.some(m=>m.id==='local-fixture'));
  const beforeRestart=verified.providers.find(p=>p.id==='ft-settings-test');
  service.close();await stopChild(engine);runEngine();
  const deadline=Date.now()+9000;
  let cold;
  while(!(cold=(await service.read()).providers.find(p=>p.id==='ft-settings-test'&&p.auth.canClear))){
    if(Date.now()>deadline)throw Error('Stored credential ownership did not survive engine restart');
    await new Promise(r=>setTimeout(r,100));
  }
  assert.equal(cold.credentialSet,true);
  assert.notEqual(cold.credentialRevision,beforeRestart.credentialRevision);
  await assert.rejects(service.change({type:'setCredential',id:cold.id,revision:cold.revision,
    credentialRevision:beforeRestart.credentialRevision,value:'stale-placeholder'}),err=>err.code==='DSH_CONFLICT');
  await close();await page.reload();await open();await tab('模型').click();await custom.getByRole('button',{name:'编辑'}).click();
  assert.equal(await modal.locator('input[type=password]').inputValue(),'');
  await modal.getByRole('button',{name:/高级配置/}).click();
  await tab('连接参数').click();
  const routeName=modal.getByRole('tabpanel',{name:'连接参数'}).getByLabel('显示名称',{exact:true});
  await routeName.fill('本地测试改名');await routeName.press('Tab');
  await page.waitForFunction(()=>window.FundsConversationSettings.snapshot.providers.some(p=>p.id==='ft-settings-test'&&p.name==='本地测试改名'));
  assert.equal(await modal.getByRole('button',{name:'保存',exact:true}).count(),0);
  await modal.getByRole('button',{name:'返回连接设置'}).click();
  const keyBox=modal.getByLabel('API 密钥',{exact:true});
  await keyBox.fill('invalid placeholder');await close();
  await modal.getByText('密钥未更新，请检查输入后重试。').waitFor();
  await keyBox.fill('updated-placeholder');await keyBox.press('Enter');
  await page.waitForFunction(()=>document.querySelector('.ft-provider-form input[type=password]')?.value==='');
  await modal.getByRole('button',{name:'移除已存密钥',exact:true}).click();
  await modal.getByRole('dialog').getByRole('button',{name:'移除已存密钥',exact:true}).click();
  await page.waitForFunction(()=>!window.FundsConversationSettings.snapshot.providers.find(p=>p.id==='ft-settings-test').credentialSet);
  await modal.getByRole('button',{name:'移除提供商'}).click();await modal.getByRole('dialog').getByRole('button',{name:'取消'}).click();
  await modal.getByRole('button',{name:'移除提供商'}).click();await modal.getByRole('dialog').getByRole('button',{name:'移除',exact:true}).click();
  await modal.getByRole('button',{name:/添加模型提供商/}).waitFor();
  assert.ok(!(await service.read()).providers.some(p=>p.id==='ft-settings-test'));
  assert.equal(await modal.locator('iframe').count(),0);
  assert.doesNotMatch(await modal.innerText(),/打开 DSH 登录|重新连接|正在连接 DeepSeek/);
  // Colliding normalized ids must not share or delete another route's credential.
  async function checkedChange(action){
    try{return await service.change(action)}catch(error){throw Error(action.type+' '+action.id+' '+error.code)}
  }
  const ids=['ft-review-pair','ft_review_pair'];
  const route=()=>service.read();
  for(const id of ids){
    const before=await route();
    await checkedChange({type:'createProvider',id,revision:before.providerTypes[0].revision,
      name:id,protocol:before.providerTypes[0].protocols[0],baseUrl:'http://127.0.0.1:1/v1',models:[{id:'fixture'}]});
  }
  const collision=(await route()).providers.find(p=>p.id===ids[0]);
  await assert.rejects(service.change({type:'createProvider',id:collision.id,revision:collision.revision,name:'duplicate'}),err=>err.code==='DSH_CONFLICT');
  for(const id of ids){
    const p=(await route()).providers.find(p=>p.id===id);
    const op={type:'setCredential',id,revision:p.revision,credentialRevision:p.credentialRevision,value:'inert-preview-example'};
    await checkedChange(op);
    const changed=(await route()).providers.find(p=>p.id===id);
    assert.notEqual(changed.credentialRevision,p.credentialRevision);
    await assert.rejects(service.change({...op,revision:changed.revision}),err=>err.code==='DSH_CONFLICT');
  }
  const first=(await route()).providers.find(p=>p.id===ids[0]);
  console.log('PASS both provider credential writes, duplicate create and stale revisions');
  await checkedChange({type:'removeProvider',id:first.id,revision:first.revision,confirmed:true});
  const second=(await route()).providers.find(p=>p.id===ids[1]);assert.equal(second.credentialSet,true);
  await checkedChange({type:'removeProvider',id:second.id,revision:second.revision,confirmed:true});
  console.log('PASS stale credential edit rejected and colliding provider ids isolated');
  console.log('PASS uncredentialed browser → native provider create, credential status, reopen, cancel and remove');
  await modal.getByRole('searchbox',{name:'搜索设置'}).fill('等宽字体');
  await modal.getByRole('button',{name:/等宽字体/}).click();
  assert.equal(await modal.locator('[data-preference=codeFontFamily]').evaluate(el=>document.activeElement===el),true);
  await tab('外观').click();assert.equal(await modal.locator('[name=ft-theme]').count(),3);
  for(const width of [1157,729,390,320]){
    await page.setViewportSize({width,height:777});
    const valid=await modal.locator('.fta-accent input:checked + span').evaluate(swatch=>{
      const panel=swatch.closest('[role=tabpanel]'),clip=panel.getBoundingClientRect(),r=swatch.getBoundingClientRect();
      const css=getComputedStyle(swatch),ring=parseFloat(css.outlineWidth)+parseFloat(css.outlineOffset);
      return r.left-ring>=clip.left && r.right+ring<=clip.right && panel.scrollWidth<=panel.clientWidth+1;
    });
    assert.ok(valid,'the full selection ring must fit at '+width+'px');
  }
  await page.setViewportSize({width:1157,height:777});
  const previousTheme=await page.locator('html').getAttribute('data-ft-theme'),other=previousTheme==='dark'?'light':'dark';
  await modal.locator('[name=ft-theme][value="'+other+'"]').check({force:true});
  await page.waitForFunction(t=>document.documentElement.dataset.ftTheme===t,other);
  await screenshot('浅色外观');
  assert.equal(await modal.getByRole('button',{name:/保存外观|取消预览/}).count(),0);
  assert.doesNotMatch(await modal.innerText(),/外观已保存/);
  await close();await page.reload();await open();
  assert.equal(await modal.locator('[name=ft-theme]:checked').inputValue(),other);
  const peer=await context.newPage();await peer.goto(bench+'&detail=appearance');
  await peer.locator('[name=ft-accent][value=teal]').check();
  await page.waitForFunction(()=>document.documentElement.dataset.ftAccent==='teal');
  await modal.locator('[name=ft-theme][value="'+previousTheme+'"]').check();
  await peer.waitForFunction(t=>document.documentElement.dataset.ftTheme===t,previousTheme);
  assert.equal(await peer.locator('[name=ft-accent]:checked').inputValue(),'teal');
  await modal.getByRole('button',{name:'恢复默认外观'}).click();await peer.waitForFunction(()=>document.documentElement.dataset.ftAccent==='blue');
  await peer.close();
  assert.equal(await modal.locator('[data-workspace-nav]').count(),0);
  const stale=initial.fields.fontSize.revision;
  const font=initial.fields.fontSize.value;await q('fontSize').fill(String(font+1));await q('fontSize').press('Tab');await readback('fontSize',font+1);
  await assert.rejects(service.change({type:'set',id:'fontSize',value:font,revision:stale}),err=>err.code==='DSH_CONFLICT');
  const sample=page.frameLocator('#agentPreviewDock > iframe:not([hidden])').frameLocator('#transcripts iframe:not([hidden])');
  await sample.locator('body').evaluate((el,v)=>new Promise((ok,fail)=>{const start=Date.now();function tick(){if(getComputedStyle(el).getPropertyValue('--font-size-body').trim()===v+'px')return ok();
    if(Date.now()-start>5000)return fail(Error('Font did not reach conversation'));requestAnimationFrame(tick)}tick()}),font+1);
  await close();await open();assert.equal(await q('fontSize').inputValue(),String(font+1));await q('fontSize').fill(String(font));await q('fontSize').press('Tab');await readback('fontSize',font);
  await q('fontSize').evaluate(el=>el.scrollIntoView({block:'center'}));await screenshot('会话显示');
  await tab('会话').click();const initialPermission=initial.fields.permission.value;
  await q('language').selectOption('en');await readback('language','en');
  await sample.locator('html[lang=en]').waitFor();
  assert.ok((await sample.locator('#sample').innerText()).includes('节点 0'));
  await q('language').selectOption(initial.fields.language.value);
  await readback('language',initial.fields.language.value);
  await tab('外观').click();
  const originalCode=initial.fields.codeFontSize.value;
  await q('codeFontSize').fill(String(originalCode+1));await q('codeFontSize').press('Tab');
  await readback('codeFontSize',originalCode+1);
  await close();
  const toolValues=sample.locator('.ToolRow_ioText').first();
  if(!await toolValues.count())await sample.locator('button.TurnProcessNodeView_root').first().click();
  await toolValues.evaluate((el,size)=>new Promise((ok,fail)=>{
    const end=Date.now()+3000;function poll(){if(getComputedStyle(el).fontSize===size+'px')return ok();
    if(Date.now()>end)return fail(Error('Code size did not reach the tool result'));requestAnimationFrame(poll)}poll()
  }),originalCode+1);
  await open();await q('codeFontSize').fill(String(originalCode));await q('codeFontSize').press('Tab');await readback('codeFontSize',originalCode);
  await tab('会话').click();
  const busy=q('busyAction'),initialBusy=initial.fields.busyAction.value;
  await busy.click();
  assert.equal(await busy.evaluate(el=>el.matches(':open')),true);
  assert.equal(await busy.evaluate(el=>getComputedStyle(el,'::picker(select)').appearance),'base-select');
  await busy.locator('option:not(:checked)').hover();
  await screenshot('生成期间发送菜单');
  await page.keyboard.press('Escape');assert.equal(await busy.inputValue(),initialBusy);
  await busy.click();
  await busy.locator('option:not(:checked)').click();
  await readback('busyAction',initialBusy==='queue'?'steer':'queue');
  await q('busyAction').selectOption(initialBusy);await readback('busyAction',initialBusy);
  const modes=modal.getByRole('radiogroup',{name:'默认会话模式'});
  assert.equal(await modes.getByRole('radio').count(),initial.presets.length);
  const oldPreset=initial.fields.defaultPreset.value;
  const alternative=initial.fields.defaultPreset.options.find(p=>p.value!==oldPreset);
  let unblock;const delayed=new Promise(resolve=>{unblock=resolve});
  async function delaySelection(route){
    if(route.request().method()==='POST'&&route.request().postDataJSON()?.id==='defaultPreset')await delayed;
    await route.continue();
  }
  await page.route('**/synthetic/settings',delaySelection);
  try{
    await modes.getByRole('radio',{name:alternative.label,exact:true}).check();
    assert.ok(await modes.evaluate(el=>el.inert));
    await page.keyboard.press('ArrowRight');
    assert.equal(await modes.locator(':checked').inputValue(),alternative.value);
  }finally{unblock()}
  await readback('defaultPreset',alternative.value);
  await page.unroute('**/synthetic/settings',delaySelection);
  await modal.getByRole('button',{name:'查看组成',exact:true}).click();
  const composition=modal.getByRole('dialog',{name:'预设组成'});
  await composition.getByLabel('查看模式').selectOption(oldPreset);
  await composition.locator('li').first().waitFor();
  await modal.locator('[data-preset-inspect]').evaluate(n=>{n.dataset.beforeRefresh='true'});
  const otherWindow=await context.newPage();await otherWindow.goto(bench+'&detail=appearance');
  const otherSize=otherWindow.locator('[data-preference=fontSize]');
  await otherSize.fill(String(font+1));await otherSize.press('Tab');await readback('fontSize',font+1);
  await modal.locator('[data-before-refresh=true]').waitFor({state:'detached'});
  await otherSize.fill(String(font));await otherSize.press('Tab');await readback('fontSize',font);await otherWindow.close();
  await page.bringToFront();
  await composition.getByRole('button',{name:'关闭',exact:true}).click();
  await page.waitForFunction(()=>document.activeElement?.hasAttribute('data-preset-inspect'));
  await readback('defaultPreset',alternative.value);
  await modes.locator('input[value="'+oldPreset+'"]').check();
  await readback('defaultPreset',oldPreset);
  await tab('权限与隐私').click();await q('permission').selectOption('read-only');await readback('permission','read-only');
  await q('permission').selectOption('danger-full-access');await modal.getByRole('dialog').getByRole('button',{name:'取消'}).click();await readback('permission','read-only');
  await tab('会话').click();await q('busyAction').evaluate(el=>el.scrollIntoView({block:'center'}));
  await screenshot('会话');
  await tab('快捷键').click();await modal.getByRole('button',{name:'修改打开设置快捷键'}).waitFor();
  await close();const agent=page.frameLocator('#agentPreviewDock > iframe:not([hidden])');await agent.locator('#history').click();
  await agent.getByRole('button',{name:'新建会话',exact:true}).click();
  assert.match(await agent.locator('#access').getAttribute('aria-label'),/仅可查看|只读/);
  await open();await tab('权限与隐私').click();await q('permission').selectOption(initialPermission);await readback('permission',initialPermission);
  assert.match(await agent.locator('#access').getAttribute('aria-label'),/仅可查看|只读/);
  console.log('PASS host theme, font in transcript, new-session permission and existing-session isolation');
  await tab('关于与更新').click();await modal.getByText('DeepSeek Harness',{exact:true}).waitFor();
  await page.setViewportSize({width:390,height:790});
  assert.equal(await modal.getByRole('button',{name:'选择设置分类'}).count(),0);
  assert.equal(await modal.getByRole('tab').count(),7);
  await tab('模型').click();
  assert.ok(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await page.setViewportSize({width:1157,height:777});await close();
  await page.goto(bench+'#agent-design/plugins');
  const feature=page.frameLocator('#agentDesignPage');await feature.getByRole('button',{name:'内置插件清单'}).click();
  await feature.getByRole('searchbox').fill('tool-bash');await feature.locator('summary').first().waitFor();
  await feature.locator('#back').click();await feature.getByRole('button',{name:'内置插件清单'}).waitFor();
  console.log('PASS narrow settings and deployed plugin inventory');
  await page.goto(bench);
  const caseSelect=page.locator('#caseSelect');
  const sourceId=new URL(bench).searchParams.get('case_id');
  await page.waitForFunction(id=>document.querySelector('#agentPreviewDock iframe:not([hidden])')?.dataset.caseId===id,sourceId);
  await agent.locator('#history[aria-controls=agentNavigation]').waitFor();
  const otherId=await caseSelect.locator('option').evaluateAll((options,id)=>options.find(o=>o.value!==id&&!o.disabled).value,sourceId);
  await agent.locator('#draft').fill('搜索回归 · 合成跨案草稿');
  await page.waitForFunction(()=>document.querySelector('#agentPreviewDock iframe:not([hidden])')?.contentWindow.agentPreviewPanel?.navigation?.searchRecords().some(r=>r.parts.includes('搜索回归 · 合成跨案草稿')));
  // Returning to the case can expose its previous active thread before search
  // navigation finishes. Leave a different thread active so the draft proves
  // the result, rather than the case switch alone, selected the intended chat.
  const sourceThread=agent.locator('#history');
  if(await sourceThread.getAttribute('aria-expanded')!=='true')await sourceThread.click();
  await agent.locator('.nav-thread[data-active=false] .nav-thread-pick').first().click();
  assert.notEqual(await agent.locator('#draft').inputValue(),'搜索回归 · 合成跨案草稿');
  await caseSelect.selectOption(otherId);
  await page.waitForFunction(id=>document.querySelector('#agentPreviewDock iframe:not([hidden])')?.dataset.caseId===id,otherId);
  await agent.locator('#history[aria-controls=agentNavigation]').click();
  await agent.getByRole('button',{name:'全局搜索',exact:true}).click();
  const globalSearch=page.getByRole('dialog',{name:'全局搜索'}),searchField=globalSearch.getByRole('combobox');
  await globalSearch.getByText('最近聊天',{exact:true}).waitFor();
  await searchField.fill('合成跨案草稿');
  await globalSearch.getByRole('button',{name:'聊天',exact:true}).click();
  await globalSearch.getByRole('option').filter({hasText:'合成跨案草稿'}).click();
  await page.waitForFunction(id=>String(caseContext().caseId)===id,sourceId);
  const note=agent.locator('#draft');
  await page.waitForFunction(()=>document.querySelector('#agentPreviewDock iframe:not([hidden])')?.contentDocument?.querySelector('#draft')?.value==='搜索回归 · 合成跨案草稿');
  assert.equal(await note.inputValue(),'搜索回归 · 合成跨案草稿');
  console.log('PASS global search returns to the matching conversation in another case');
  // Send through the normal Agent composer. The oracle reads DSH's durable log,
  // and a fresh browser and Host must resolve the same message without the old frame.
  await note.fill('合成会话第一条消息');await agent.locator('#send').click();
  await page.waitForFunction(()=>document.querySelector('#agentPreviewDock iframe:not([hidden])')?.contentDocument?.querySelector('#draft')?.value==='');
  await note.fill('第二条消息包含青竹校验词');await agent.locator('#send').click();
  await page.waitForFunction(()=>document.querySelector('#agentPreviewDock iframe:not([hidden])')?.contentDocument?.querySelector('#draft')?.value==='');
  const scopes=(await (await page.request.get(new URL('/api/cases',bench).href)).json()).map(c=>({id:String(c.id),created:c.created_at}));
  const saved=(await service.history({action:{op:'search',query:'青竹校验词'},scopes})).items;
  assert.equal(saved.length,1);assert.equal(saved[0].caseId,sourceId);assert.ok(saved[0].messageId);
  const historyTrigger=agent.locator('#history');
  if(await historyTrigger.getAttribute('aria-expanded')!=='true')await historyTrigger.click();
  const thread=agent.locator('.nav-thread[data-active=true]');
  await thread.locator('.nav-ellipsis').click();
  await agent.getByRole('button',{name:'重命名',exact:true}).click();
  await agent.getByRole('dialog').getByRole('textbox').fill('合成历史会话');
  await agent.getByRole('dialog').getByRole('button',{name:'保存',exact:true}).click();
  await agent.getByRole('button',{name:'合成历史会话的操作',exact:true}).click();
  await agent.getByRole('button',{name:'归档会话',exact:true}).click();
  await agent.getByRole('button',{name:'合成历史会话的操作',exact:true}).waitFor({state:'hidden'});
  const queryHistory=archived=>service.history({action:{op:'search',query:'青竹校验词',archived},scopes});
  assert.equal((await queryHistory(false)).items.length,0);
  assert.equal((await queryHistory(true)).items[0].title,'合成历史会话');
  await agent.getByRole('button',{name:'视图选项',exact:true}).click();
  await agent.getByRole('button',{name:'仅已归档',exact:true}).click();
  await agent.getByRole('button',{name:'合成历史会话的操作',exact:true}).click();
  await agent.getByRole('button',{name:'取消归档',exact:true}).click();
  await agent.getByRole('button',{name:'合成历史会话的操作',exact:true}).waitFor({state:'hidden'});
  assert.equal((await queryHistory(false)).items[0].sessionId,saved[0].sessionId);
  assert.equal((await service.history({action:{op:'archived'},scopes})).items.some(item=>item.sessionId===saved[0].sessionId),false);
  console.log('PASS rename, archive filter, restore and DSH write-through');
  await context.close();service.close();await stopChild(engine);runEngine();await service.read();
  const fresh=await browser.newContext({locale:'zh-CN',viewport:{width:1139,height:777}});
  const coldPage=await fresh.newPage();coldPage.setDefaultTimeout(15000);
  const away=new URL(bench);away.searchParams.set('case_id',otherId);await coldPage.goto(away.href);
  const coldAgent=coldPage.frameLocator('#agentPreviewDock > iframe:not([hidden])');
  await coldAgent.locator('#history[aria-controls=agentNavigation]').click();
  await coldAgent.getByRole('button',{name:'全局搜索',exact:true}).click();
  const search=coldPage.getByRole('dialog',{name:'全局搜索'});await search.getByRole('combobox').fill('青竹校验词');
  await search.getByRole('option').filter({hasText:'第二条消息包含青竹校验词'}).click();
  const currentMessage=coldPage.locator('.ft-history-transcript article[aria-current=true]');
  await currentMessage.waitFor();assert.equal(await coldPage.locator('#caseSelect').inputValue(),sourceId);
  assert.equal(await currentMessage.getAttribute('data-message-id'),saved[0].messageId);
  assert.equal(Number(await currentMessage.getAttribute('data-seq')),saved[0].seq);
  assert.equal(await currentMessage.locator('mark').innerText(),'青竹校验词');
  console.log('PASS Agent send durable receipt, fresh browser and DSH process, cross-case search and exact native message focus');
  await service.history({action:{op:'archive',caseId:sourceId,sessionId:saved[0].sessionId,archived:true},scopes});
  await coldPage.evaluate(()=>FundsAppearance.openSettings('archives'));
  const archived=coldPage.locator('#fta-panel-archives');
  await archived.getByRole('searchbox').fill('合成历史会话');
  await archived.getByRole('button',{name:'合成历史会话',exact:true}).click();
  const archivedTranscript=archived.locator('.ft-history-transcript');
  await archivedTranscript.getByText('第二条消息包含青竹校验词',{exact:true}).waitFor();
  await archivedTranscript.getByRole('button',{name:'返回',exact:true}).click();
  await archived.getByRole('button',{name:'删除',exact:true}).click();
  await coldPage.locator('dialog.feedback-confirm:modal').getByRole('button',{name:'取消',exact:true}).click();
  await archived.getByText('合成历史会话',{exact:true}).waitFor();
  await archived.getByRole('button',{name:'取消归档',exact:true}).click();
  await archived.getByText('合成历史会话',{exact:true}).waitFor({state:'hidden'});
  assert.equal((await queryHistory(false)).items[0].sessionId,saved[0].sessionId);
  await coldPage.getByRole('button',{name:'关闭设置'}).click();
  const closedHistory=coldPage.locator('.ft-history-transcript');
  if(await closedHistory.count())await closedHistory.getByRole('button',{name:'返回',exact:true}).click();
  const nativeTrigger=coldAgent.locator('#history');
  if(await nativeTrigger.getAttribute('aria-expanded')!=='true')await nativeTrigger.click();
  await coldAgent.locator('.nav-thread-pick').filter({hasText:'合成历史会话'}).click();
  const frame=coldAgent.frameLocator('#transcripts iframe:not([hidden])');
  await frame.locator('[data-message-id="'+saved[0].messageId+'"]').waitFor();
  console.log('PASS archive settings preview, cancel delete, restore original case conversation and read back messages after cold start');
  await checkArchiveWindows({browser,bench,service,scopes});
  if(review){console.log('FundsTrace 历史会话预览：'+away.href+'&navDesign=rail');await coldPage.bringToFront();await coldPage.waitForEvent('close',{timeout:0})}
}finally{
  await browser?.close();api?.close();service?.close();await stopChild(benchProcess);await stopChild(engine);
  rmSync(dir,{recursive:true,force:true});
}
