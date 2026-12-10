import { execFile, spawn } from 'node:child_process';
import { promisify } from 'node:util';
import { once } from 'node:events';
import { createHash, randomBytes } from 'node:crypto';
import { constants } from 'node:fs';
import { lstat, mkdir, open, realpath, rm, writeFile } from 'node:fs/promises';
import { networkInterfaces, userInfo } from 'node:os';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHarnessPolicy, verifyHarnessPolicy, userSettingsPatch, localProvider } from '../policy/policy.mjs';
import { verifyStage, verifyNode } from '../runtime/verify.cjs';

const run = promisify(execFile);
const adapterRoot = fileURLToPath(new URL('../', import.meta.url));

function ancestors(p) {
  const out=[];
  for (let level=path.dirname(p); ; level=path.dirname(level)) { out.push(level); if (path.dirname(level)===level) return out; }
}

// Places that run on their own at login or when a terminal opens (relative to the user's real home): never writable,
// so nothing written inside the sandbox can later run outside it, with the network.
export const AUTORUN = [
  '.zshrc', '.zshenv', '.zprofile', '.zlogin', '.zlogout', '.bashrc', '.bash_profile', '.bash_login', '.bash_logout',
  '.profile', '.login', '.logout', '.cshrc', '.tcshrc', '.kshrc', '.mkshrc', '.inputrc', '.config/fish', '.config/zsh',
  '.config/environment.d', '.config/autostart', '.ssh/rc', '.ssh/environment', '.ssh/config',
  'Library/LaunchAgents', 'Library/LaunchDaemons', 'Library/StartupItems',
  'Library/Application Support/com.apple.backgroundtaskmanagementagent', 'Library/Preferences/com.apple.loginitems.plist',
  'Library/Preferences/com.apple.Terminal.plist', 'Library/Preferences/com.googlecode.iterm2.plist',
];
/**
 * The macOS sandbox profile (SBPL; a later matching rule wins).
 * paths.wide: the case Host's files follow the Harness permission like upstream (the user's own files readable and
 * writable), except paths.denied (FundsTrace's data, keys and other cases: no reading or writing), paths.frozen
 * (FundsTrace's own code and runtime: read only) and the auto-run places under paths.userHome (no writing).
 * Network, launch services, launchd jobs and Apple events stay closed either way.
 */
export function sandboxProfile(paths) {
  const read = ['/System','/usr','/Library','/dev','/private/etc','/private/var/db/timezone',...paths.read];
  const q = p => JSON.stringify(p);
  const rule = p => '(subpath '+q(p)+')';
  const literal = p => '(literal '+q(p)+')';
  let wide = '';
  if (paths.wide) {
    const autorun = AUTORUN.map(name => path.join(paths.userHome, name));
    const guarded = [...paths.denied, ...paths.frozen, ...autorun];
    // No folder on the way to a guarded place can be renamed or removed (that would move it out from under these rules).
    const ancestorsOf = new Set(guarded.flatMap(p => [p, ...ancestors(p)]));
    // Preference writes go through cfprefsd (Terminal start-up commands, login items): none from inside.
    wide = '(allow file-read* file-write* (subpath "/"))(deny user-preference-write)'
      +'(deny file-write* '+[...paths.frozen, ...autorun].map(rule).join(' ')+')'
      +(paths.denied.length ? '(deny file-read* file-write* '+paths.denied.map(rule).join(' ')+')' : '')
      +'(deny file-write-unlink '+[...ancestorsOf].map(literal).join(' ')+')';
  }
  return '(version 1)(allow default)(deny file-read*)(deny file-write*)(deny network*)'+wide
    +'(allow file-read-metadata)(allow file-read* (literal "/"))'
    +'(allow file-read* '+read.map(rule).join(' ')+')'
    // The case home is readable; only its working, temporary and Harness folders are writable, so nothing can plant
    // shell start-up files (.zshenv, .bashrc) in HOME for the user's terminal tab to run.
    +'(allow file-read* '+rule(paths.home)+')'
    +'(deny file-write* '+rule(paths.home)+')'
    +'(allow file-read* file-write* '+[...paths.write,...paths.testWrite].map(rule).join(' ')+' (literal "/dev/null"))'
    // The writable folders themselves cannot be removed or swapped for links.
    +(paths.write.length ? '(deny file-write-unlink '+paths.write.map(literal).join(' ')+')' : '')
    // Upstream attachment storage fsyncs every ancestor of DSH_HOME on POSIX (a read-only directory handle each);
    // each ancestor's own entry names become listable; the contents of its other children stay unreadable.
    +'(allow file-read-data '+ancestors(paths.home).map(literal).join(' ')+')'
    // The user's own terminal tab needs a pseudo-terminal: only terminals this sandbox allocated (the pty extension),
    // never another process's /dev/ttys*. Its shell stays inside this same confinement.
    +'(deny file-read* file-write* (regex #"^/dev/ttys[0-9]+$"))'
    +'(allow file-read* file-write* (literal "/dev/ptmx"))'
    +'(allow file-read* file-write* (require-all (regex #"^/dev/ttys[0-9]+$") (extension "com.apple.sandbox.pty")))'
    // Nothing inside hands work to the system outside the sandbox: no LaunchServices opens, launchd jobs or Apple events.
    +'(deny lsopen)(deny job-creation)(deny appleevent-send)'
    +'(allow network-bind network-inbound (local ip "localhost:*"))'
    // Only the local review model's loopback port; no other outbound connection.
    +(paths.modelPort ? '(allow network-outbound (remote ip "localhost:'+paths.modelPort+'"))' : '');
}

function confined(node, paths) {
  if (process.platform === 'darwin') return ['/usr/bin/sandbox-exec','-p',sandboxProfile(paths),node];
  if (process.platform === 'linux' && process.env.CI === 'true'
      && Object.values(networkInterfaces()).flat().every(address=>address.internal)) return [node];
  throw Error('The development host requires macOS confinement or an isolated Linux CI network namespace');
}

async function availablePort() {
  const socket=net.createServer();
  await new Promise((resolve,reject)=>{socket.on('error',reject);socket.listen(0,'127.0.0.1',resolve);});
  const port=socket.address().port;
  await new Promise(resolve=>socket.close(resolve));
  return port;
}

// All paths and optional fixture entries come from the development launcher in Main.
// userSettings() returns the settings page's current values for new case Hosts ({row: {key: value}}).
// settingsRoot keeps the settings Host's home across runs (the settings themselves live there).
export async function prepareHosts({runtimeDir,nodePath,temporaryRoot,fixture,localModel,userSettings,settingsRoot,protect={},userHome=userInfo().homedir}) {
  runtimeDir=await realpath(runtimeDir);
  const node=await verifyNode(nodePath);
  const {cliPath}=await verifyStage(runtimeDir);
  const {stdout}=await run(node,['--version']);
  if (stdout.trim()!=='v24.22.3') throw Error('Unexpected Harness Node version');
  const extraEntries=[
    {id:'fundstrace-peer',name:path.join(adapterRoot,'workbench/auth.mjs')},
    {id:'fundstrace-embed',name:path.join(adapterRoot,'client','embed','index.js')},
    ...(fixture?.entries || []),
  ];
  // The default foreground model is the local 2+1 review model; users may add API providers in settings.
  let route, overlay=fixture?.overlay || '';
  if (!fixture && localModel) {
    if (!Number.isInteger(localModel.port) || localModel.port<1024 || localModel.port>65535 || !/^[A-Za-z0-9._-]+$/.test(localModel.model)) throw Error('Invalid local model');
    route={provider:localProvider, model:localModel.model};
    extraEntries.push({id:'fundstrace-local-model', name:'@deepseek-ai/dsh-llm-pi-ai/provider', config:{
      // The loopback llama server needs no key; pi-ai still requires a non-empty one.
      provider:localProvider, displayName:'本机复核模型', api:'openai-completions', apiKeyEnv:'FT_LOCAL_MODEL_KEY',
      baseURL:'http://127.0.0.1:'+localModel.port+'/v1',
      models:[{id:localModel.model, name:'循迹助手', contextWindow:32768}],
    }});
    overlay='- id: agent-default-model\n  config:\n    provider: '+localProvider+'\n    model: '+localModel.model+'\n';
  }
  // Case Hosts follow the Harness permission like upstream (files outside the case folder under 完全权限); these stay
  // out of reach whatever the permission: FundsTrace's data, keys and other cases (protect.denied), its own code and
  // runtime (protect.frozen, read only) and the auto-run places in the user's home (sandboxProfile).
  const real=async list=>(await Promise.all((list||[]).map(p=>realpath(p).catch(()=>null)))).filter(Boolean);
  const guard={denied:await real([...(protect.denied||[]),temporaryRoot,settingsRoot].filter(Boolean)),
    frozen:await real([...(protect.frozen||[]),runtimeDir,path.dirname(path.dirname(node)),adapterRoot]),
    userHome:await realpath(userHome)};
  // Homes of deleted cases (or replaced case incarnations) are removed once nothing runs in them.
  const homes=new Map();
  // role 'settings' starts the one settings Host: same runtime, sandbox and policy, plus the settings bridge plugin.
  const settingsEntry={id:'fundstrace-native-settings',name:path.join(adapterRoot,'settings-host.mjs')};
  const startHost=async ({caseId,caseKey=caseId,identity,signal,role='case'})=>{
    const entries=role==='settings' ? [...extraEntries,settingsEntry] : extraEntries;
    // Reopen history only for this window and the same case incarnation.
    const digest=createHash('sha256').update(identity).digest('hex');
    const root=role==='settings'&&settingsRoot ? settingsRoot : temporaryRoot;
    if(root===settingsRoot) await mkdir(root,{mode:0o700,recursive:true});
    const home=path.join(await realpath(root),'agent-case-'+digest);
    await mkdir(home,{mode:0o700,recursive:true});
    // The settings Host's home is never purged with closed cases (it holds settings and credentials).
    const record=homes.get(home) ?? {caseKey,running:0,keep:role==='settings'};
    homes.set(home,record); record.running++;
    let released=false;
    const release=()=>{ if(!released){released=true;record.running--;} };
    // Any refusal before the Host is running releases the case home too (so a later purge can still remove it).
    try {
    const work=path.join(home,'workspace'),temp=path.join(home,'tmp'),agents=path.join(home,'agents');
    await Promise.all([work,temp,agents].map(p=>mkdir(p,{mode:0o700,recursive:true})));
    // Harness loads <DSH_HOME>/AGENTS.md as the user-global instruction; the workspace stays clean.
    await mkdir(path.join(home,'dsh'),{mode:0o700,recursive:true});
    // The sandbox can write inside these folders (the user's terminal included): before trusting them again, each must
    // still be a real folder at its own place, and Main never follows a link planted inside them.
    for (const folder of [work,temp,path.join(home,'dsh'),agents]) {
      const info=await lstat(folder);
      if (info.isSymbolicLink() || !info.isDirectory() || await realpath(folder)!==folder) throw Error('Case working folder was replaced');
    }
    // Non-blocking: a pipe planted under this name cannot stall the start; only a regular file is written.
    const rules=await open(path.join(home,'dsh','AGENTS.md'),constants.O_WRONLY|constants.O_CREAT|constants.O_NOFOLLOW|constants.O_NONBLOCK,0o600);
    try {
      if (!(await rules.stat()).isFile()) throw Error('Case working folder was replaced');
      await rules.truncate(0); await rules.writeFile(workspaceRules(work, role==='case' ? guard.userHome : null));
    } finally { await rules.close(); }
    const env={HOME:home,USERPROFILE:home,DSH_HOME:path.join(home,'dsh'),DSH_AGENTS_HOME:path.join(home,'agents'),
      TMPDIR:temp,PATH:path.dirname(node)+':/usr/bin:/bin',DSH_TELEMETRY_DISABLED:'1',FT_WORKBENCH_SANDBOX:'1'};
    if (fixture) { env.FT_HARNESS_TEST_MODEL=fixture.model; env.FT_HARNESS_TEST_GATE=fixture.gateDir; }
    if (route) { env.FT_HARNESS_LOCAL_MODEL=route.model; env.FT_LOCAL_MODEL_KEY='loopback-no-auth'; }
    const [command,...before]=confined(node,{home,wide:role==='case',userHome:guard.userHome,denied:guard.denied,frozen:guard.frozen,write:[work,temp,path.join(home,'dsh'),agents],modelPort:route?localModel.port:0,testWrite:fixture?[fixture.gateDir]:[],read:[node,path.dirname(path.dirname(node)),runtimeDir,adapterRoot,
      // Harness validates a local plugin's dsh requirements from its nearest package.json (desktop/package.json):
      // only the settings Host loads such a plugin.
      ...(role==='settings'?[path.join(adapterRoot,'..','package.json')]:[]),...(fixture?.read || [])]});
    const args=[...before,cliPath,'--profile','web'];
    const options={cwd:work,env,signal,timeout:30000,maxBuffer:1024*1024};
    // Phase timings (ms) for start-up measurements: default dump, settings read, merged dump + policy check, Host ready.
    const timings={}, mark=(name,since)=>{timings[name]=Math.round(performance.now()-since);return performance.now();};
    let phase=performance.now();
    const base=await run(command,[...args,'--dump-default-config'],options);
    phase=mark('defaultDump',phase);
    const patch=path.join(home,'workbench.yml');
    const yaml=await createHarnessPolicy({runtimeDir,dump:base.stdout});
    // A case Host carries exactly the settings page's values (whole rows, read-only home root); the settings Host
    // carries its own user layer, checked against the allowed domains.
    // Fail closed: when settings are expected but cannot be read, the case does not start with upstream defaults.
    const caseSettings=role==='case' ? (userSettings ? await userSettings() : {}) : undefined;
    if(role==='case' && (!caseSettings || typeof caseSettings!=='object')) throw Error('Settings unavailable');
    phase=mark('settings',phase);
    // The Host reads back the permission new conversations start with; it must be the one carried in.
    if(role==='case' && caseSettings.permission?.defaultPreset) env.FT_HARNESS_PERMISSION=caseSettings.permission.defaultPreset;
    const settingsYaml=caseSettings ? await userSettingsPatch({runtimeDir,dump:base.stdout,settings:caseSettings}) : '';
    const insert=entries.map(e=>'    - id: '+e.id+'\n      name: '+JSON.stringify(e.name)+(e.config?'\n      config: '+JSON.stringify(e.config):'')).join('\n');
    await writeFile(patch,yaml.trimEnd()+'\n'+overlay+(settingsYaml?settingsYaml.trimEnd()+'\n':'')+'\n- insert:\n'+insert+'\n',{mode:0o600});
    args.push('--patch',patch);
    phase=performance.now();
    const merged=await run(command,[...args,'--dump-config'],options);
    phase=mark('mergedDump',phase);
    await verifyHarnessPolicy({runtimeDir,dump:merged.stdout,extraEntries:entries,syntheticModel:fixture?.model,route,userSettings:caseSettings});
    phase=mark('policyCheck',phase);
    const port=await availablePort(), peer=randomBytes(32).toString('hex');
    signal.throwIfAborted();
    const child=spawn(command,[...args,'--host','127.0.0.1','--port',String(port),'--no-open'],
      {cwd:work,env,stdio:['pipe','ignore','ignore','ipc']});
    child.stdin.on('error',()=>{});child.stdin.end(peer);
    const exited=new Promise(resolve=>{child.once('error',resolve);child.once('exit',resolve);});
    const stop=async()=>{
      if (child.exitCode===null && child.signalCode===null) child.kill();
      const timeout=setTimeout(()=>child.kill('SIGKILL'),2000);
      try{await exited;}finally{clearTimeout(timeout);}
    };
    try {
      const deadline=AbortSignal.any([signal,AbortSignal.timeout(30000)]);
      // The settings bridge shares this pipe: wait for the policy readback itself, ignoring its messages.
      const ready=new Promise((resolve,reject)=>{
        const onMessage=message=>{
          if(message?.type==='fundstrace-policy-failed') console.error('[agent-workbench] '+role+' Host policy readback failed:', String(message.message).slice(0,300));
          if(message?.type==='fundstrace-policy-ready'){child.off('message',onMessage);resolve([message]);}
        };
        child.on('message',onMessage);
        deadline.addEventListener('abort',()=>{child.off('message',onMessage);reject(deadline.reason);},{once:true});
      });
      const first=await Promise.race([ready,exited.then(()=>[])]);
      if(first[0]?.type!=='fundstrace-policy-ready') throw Error('Harness offline policy unavailable');
      mark('hostReady',phase);
      console.log('[agent-workbench] '+role+' Host started', JSON.stringify(timings));
      return {timings,port,peer,work,child:role==='settings'?child:undefined,exited,stop:async()=>{try{await stop();}finally{release();}},readback:first[0].readback};
    } catch(error) {try{await stop();}finally{release();}throw error;}
    } catch(error) { release(); throw error; }
  };
  startHost.purge=async liveKeys=>{
    for (const [home,record] of homes) {
      if (record.keep || liveKeys.has(record.caseKey) || record.running) continue;
      homes.delete(home);
      await rm(home,{recursive:true,force:true});
    }
  };
  return startHost;
}

/** File rules for the embedded Agent: small local models otherwise invent roots such as /workspace. */
export function workspaceRules(work, userHome = null){
  if (!userHome) return ['# 循迹 FundsTrace 工作目录规则','',
    '- 本会话的工作目录是：`'+work+'`。只有这个目录可以写入。',
    '- 读写文件时一律使用相对于工作目录的路径，例如 `notes.md`、`报告/分析.md`；不要以 `/` 开头，也不要使用 `/workspace`、`~` 等自拟的根目录。',
    '- 若写入因“file access denied”被拒，先检查路径：把它改成工作目录下的相对路径再试一次；不要尝试工作目录以外的位置，也不要申请放宽权限。',
    '- 用中文回复用户。',''].join('\n');
  return ['# 循迹 FundsTrace 工作目录规则','',
    '- 本案的工作目录是：`'+work+'`。本案文件默认都放在这里，使用相对于工作目录的路径，例如 `notes.md`、`报告/分析.md`；不要使用 `/workspace` 等自拟的根目录。',
    '- 工作目录以外的文件按本会话的权限：“完全权限”和“自动审查”可以读写，“案件内修改”只能写工作目录，“仅可查看”不能写。用户的主目录是 `'+userHome+'`（不要用 `~`，它在这里指向别处），访问工作目录以外的文件时写完整路径。',
    '- FundsTrace 自己的数据、其他案件的文件和系统自启动位置始终不能访问；被拒时如实告诉用户，不要换路径重试。',
    '- 用中文回复用户。',''].join('\n');
}
