// Headless version check and live G6 smoke in an isolated BrowserWindow.
// No IPC bridge, model runtime, user profile, or product host process.
'use strict';
const { app, BrowserWindow, session }=require('electron');
const fs=require('node:fs');
const path=require('node:path');
const url=process.env.CANVAS_LAB_URL;
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(url)) throw Error('only an ephemeral loopback origin is supported');
const count=Number(process.env.CANVAS_LAB_COUNT);
if (!Number.isSafeInteger(count) || count<5) throw Error('account count');
const deadline=setTimeout(()=>app.exit(2),150000);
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
  await win.loadURL(url);
  await js(`new Promise((resolve,reject)=>{
    const t=performance.now();
    const timer=setInterval(()=>{
      if (state.lastGraph?.nodes.length===${count} && !state.firstScreen && !layoutJob) {
        clearInterval(timer);resolve(true);
      } else if (performance.now()-t>90000) {clearInterval(timer);reject(Error('opening timeout'));}
    },100);
  })`);
  for (const file of ['probe.js','check.js','adapter.js','geometry.js','drill.js'])
    await js(fs.readFileSync(path.join(__dirname,file),'utf8')+'\n;true');
  await js('lab.reference=FundsGraphView.createIndex;true');
  await js("installCanvasDelta('/lab/delta.wasm')");
  await js("installClearance('/lab/delta.wasm')");
  await js('lab.camera();true');
  const results=[];
  for (const included of [true,false]) {
    const result=await js(`(async()=>{
      const t=performance.now();
      const receipt=await FundsCanvasEditor.membership.set([${count+1}],${included});
      if (!receipt.ok) throw Error(receipt.status);
      await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
      const elapsed=performance.now()-t;
      await auditCanvas(${count},${included});
      return {included:${included},elapsed,renderer:G6.version,
        viewport:[innerWidth,innerHeight],wasm:canvasDelta,clarity:clarity()};
    })()`);
    results.push(result);
  }
  if (results.some(r=>r.viewport[0]!==1600||r.viewport[1]!==1000)) throw Error('invalid viewport');
  if (results[1].wasm.patches!==2 || results[1].wasm.fallbacks) throw Error('missing delta');
  console.log(JSON.stringify({electron:process.versions.electron,chrome:process.versions.chrome,results}));
  clearTimeout(deadline);
  win.destroy();
  app.exit(0);
}).catch(error=>{console.error(error);app.exit(1);});
