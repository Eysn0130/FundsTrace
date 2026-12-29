// Private Linux BrowserWindow. No product host, preload, IPC bridge or user profile.
'use strict';
const { app, BrowserWindow, session }=require('electron');
const url=process.env.CANVAS_LAB_URL;
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(url)) throw Error('only an ephemeral loopback origin is supported');
const count=Number(process.env.CANVAS_LAB_COUNT);
const rounds=Number(process.env.CANVAS_LAB_ROUNDS);
const candidate=process.env.CANVAS_LAB_ARM==='rust';
const allTools=process.env.CANVAS_LAB_TOOLS==='1';
if (!Number.isSafeInteger(count) || count<5 || !Number.isSafeInteger(rounds) || rounds<1) throw Error('invalid workload');
if (process.versions.electron!=='44.7.2' || process.versions.chrome!=='152.0.7977.149') throw Error('runtime changed');
const deadline=setTimeout(()=>app.exit(2),150000+rounds*90000);
app.whenReady().then(async()=>{
  const partition=session.fromPartition('canvas-lab');
  partition.webRequest.onBeforeRequest((details,reply)=>{
    const target=new URL(details.url);
    reply({cancel:target.origin!==url && !['data:','blob:','about:'].includes(target.protocol)});
  });
  const win=new BrowserWindow({width:1600,height:1000,show:true,useContentSize:true,
    webPreferences:{backgroundThrottling:false,session:partition,
      nodeIntegration:false,contextIsolation:true,sandbox:true}});
  const contents=win.webContents;
  contents.setWindowOpenHandler(()=>({action:'deny'}));
  const js=src=>contents.executeJavaScript(src);
  contents.on('console-message',details=>{
    if (details.level==='error') console.error('renderer',details.message);
  });
  const until=expr=>js(`new Promise((ok,reject)=>{
    const t=performance.now();
    const timer=setInterval(()=>{
      try {
        if (${expr}) {clearInterval(timer);ok(true);}
        else if (performance.now()-t>90000) throw Error('wait timed out '+${JSON.stringify(expr)});
      } catch (err) {clearInterval(timer);reject(err);}
    },25);
  })`);
  const click=async selector=>{
    const target=JSON.stringify(selector);
    const {x,y}=await js(`(()=>{
      const el=document.querySelector(${target});
      if (!el || el.disabled) throw Error('disabled '+${target});
      el.scrollIntoView({block:'center',inline:'center',behavior:'instant'});
      const r=el.getBoundingClientRect(),x=Math.round(r.x+r.width/2),y=Math.round(r.y+r.height/2);
      const hit=document.elementFromPoint(x,y);
      if (!el.contains(hit)) throw Error('covered '+${target}+' by '+hit?.outerHTML?.slice(0,100));
      return {x,y};
    })()`);
    contents.sendInputEvent({type:'mouseMove',x,y});
    for (const type of ['mouseDown','mouseUp'])
      contents.sendInputEvent({type,x,y,button:'left',clickCount:1});
  };
  // The isolated service loads the same observers in the head in both
  // arms. No debugger endpoint, viewport override or product host.
  console.error('loading isolated renderer');
  await win.loadURL(url+'/lab/');
  console.error('waiting for graph');
  await until(`state.lastGraph?.nodes.length===${count} && !state.firstScreen && !layoutJob`);
  if (candidate) await until("document.documentElement.dataset.canvasLab==='ready'");
  if (allTools) await js('auditWorkbenchTools()');
  console.error('opening settled');
  win.focus();
  contents.focus();
  await js(`(()=>{
    for (const row of state.lastGraph.nodes) {
      const i=Number(row.account.slice(1)), y=Math.floor(i/100);
      state.positions[row.account]={x:(y%2?99-i%100:i%100)*230,y:y*145};
    }
    state.forceFit=false;
    renderGraph();
    lab.camera();
    lab.install();
    return true;
  })()`);
  await js(`auditCanvas(${count},false)`);
  const results=[];
  let peakKiB=0;
  const monitor=setInterval(()=>{
    const sum=app.getAppMetrics().reduce((v,p)=>v+(p.memory?.workingSetSize||0),0);
    peakKiB=Math.max(peakKiB,sum);
  },100);
  for (let i=0;i<rounds*2;i++) {
    const included=i%2===0,selector=`#flowTbody .flow-ck[data-id="${count+1}"]`;
    console.error('opening table',i);
    await click('#btnFlowOverview');
    await until(`document.querySelector('${selector}')?.getBoundingClientRect().width>0`);
    if (await js(`document.querySelector('${selector}').checked`)==included) throw Error('unexpected selection');
    await js('lab.begin();true');
    await click(selector);
    await until(`document.querySelector('${selector}')?.checked===${included}`);
    await click('#btnCloseFlowOverview');
    await until(`lab.settled(${count+1},${included})`);
    const result=await js(`(async()=>{
      const sample=await lab.end();
      // Match the Chromium control. Record the live frame before
      // additional complete model and membership checks.
      const scene=await sceneDigest(),metrics=clarity(),frame=await auditVisibleFrame();
      await auditCanvas(${count},${included});
      return {...sample,included:${included},renderer:G6.version,viewport:[innerWidth,innerHeight],
        wasm:window.canvasDelta||null,clarity:metrics,scene,frame};
    })()`);
    if (result.viewport[0]!==1600 || result.viewport[1]!==1000) throw Error('invalid viewport');
    if (candidate && (result.wasm.patches!==i+1 || result.wasm.fallbacks)) throw Error('missing delta');
    results.push(result);
  }
  clearInterval(monitor);
  console.log(JSON.stringify({electron:process.versions.electron,chrome:process.versions.chrome,
    n:count,arm:candidate?'rust':'base',allTools,peakKiB,results}));
  clearTimeout(deadline);
  win.destroy();
  app.exit(0);
}).catch(error=>{console.error(error);app.exit(1);});
