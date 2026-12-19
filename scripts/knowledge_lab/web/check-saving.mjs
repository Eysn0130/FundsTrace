// Run against the existing locked Electron binary. The page is local, disposable,
// isolated from the application and has no privileges, networking, or preload.
import fs from 'node:fs'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {spawnSync} from 'node:child_process'
import {build} from '../../host/frontend/node_modules/vite/dist/node/index.js'
const web=fileURLToPath(new URL('.',import.meta.url)),base=path.resolve(web,'../..')
if(process.platform!=='win32'||!fs.existsSync(path.join(base,'launcher.cmd')))throw Error('Use Windows trial')
const dir=fs.mkdtempSync(path.join(base,'scratch','note-test-'))
try{
  await build({root:web,configFile:false,publicDir:false,logLevel:'error',
    define:{'process.env.NODE_ENV':'"production"'},build:{outDir:dir,emptyOutDir:false,target:'chrome140',
    lib:{entry:path.join(web,'check-saving.jsx'),name:'NoteCheck',formats:['iife'],fileName:()=>'note-check.js',cssFileName:'note-check'}}})
  fs.writeFileSync(path.join(dir,'index.html'),'<!doctype html><html lang="zh-CN"><meta charset="utf-8">'+
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'self\'; style-src \'self\' \'unsafe-inline\'; img-src data:">'+
    '<link rel="stylesheet" href="note-check.css"><title>Loading</title><body><main id="mount"></main>'+
    '<script src="marked.js"></script><script src="note-check.js"></script></body></html>')
  fs.copyFileSync(path.join(base,'host/static/knowledge/marked.umd.js'),path.join(dir,'marked.js'))
  const runner=path.join(dir,'run.cjs')
  fs.writeFileSync(runner,[
    "const {app,BrowserWindow,session}=require('electron')",
    "app.setPath('userData',require('node:path').join(__dirname,'user'))",
    "const finish=title=>{require('node:fs').writeFileSync(require('node:path').join(__dirname,'result'),title);app.exit(title.startsWith('OK ')?0:1)}",
    "app.whenReady().then(()=>{",
    "session.defaultSession.webRequest.onBeforeRequest({urls:['http://*/*','https://*/*']},(_,cb)=>cb({cancel:true}))",
    "const win=new BrowserWindow({show:false,webPreferences:{contextIsolation:true,sandbox:true,nodeIntegration:false,backgroundThrottling:false}})",
    "win.on('page-title-updated',(_,t)=>{if(/^(OK|FAIL) /.test(t))finish(t)})",
    "win.webContents.on('render-process-gone',()=>finish('FAIL renderer'))",
    "win.loadFile(require('node:path').join(__dirname,'index.html'))",
    "setTimeout(()=>finish('FAIL timeout'),25000)",
    "})"
  ].join('\n'))
  const env={...process.env}
  delete env.ELECTRON_RUN_AS_NODE
  const proc=spawnSync(path.join(base,'electron/electron.exe'),[runner],{cwd:dir,env,timeout:50000})
  const log=fs.readFileSync(path.join(dir,'result'),'utf8')
  console.log('Note saving',log)
  if(proc.status!==0||!log.startsWith('OK '))throw Error('Editor lock test failed')
  fs.writeFileSync(path.join(base,'logs','saving.json'),JSON.stringify({complete:true,checks:log.split(' ').slice(1)}))
}finally{fs.rmSync(dir,{recursive:true,force:true,maxRetries:4})}
