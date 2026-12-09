import { execFile, spawn } from 'node:child_process';
import { promisify } from 'node:util';
import { once } from 'node:events';
import { createHash, randomBytes } from 'node:crypto';
import { mkdir, realpath, writeFile } from 'node:fs/promises';
import { networkInterfaces } from 'node:os';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHarnessPolicy, verifyHarnessPolicy, localProvider } from '../policy/policy.mjs';
import { verifyStage, verifyNode } from '../runtime/verify.cjs';

const run = promisify(execFile);
const adapterRoot = fileURLToPath(new URL('../', import.meta.url));

function confined(node, paths) {
  if (process.platform === 'darwin') {
    const read = ['/System','/usr','/Library','/dev','/private/etc','/private/var/db/timezone',...paths.read];
    const rule = p => '(subpath '+JSON.stringify(p)+')';
    const profile = '(version 1)(allow default)(deny file-read*)(deny file-write*)(deny network*)(allow file-read-metadata)(allow file-read* (literal "/"))'
      +'(allow file-read* '+read.map(rule).join(' ')+')'
      +'(allow file-read* file-write* '+[paths.home,...paths.testWrite].map(rule).join(' ')+' (literal "/dev/null"))'
      +'(allow network-bind network-inbound (local ip "localhost:*"))'
      // Only the local review model's loopback port; no other outbound connection.
      +(paths.modelPort ? '(allow network-outbound (remote ip "localhost:'+paths.modelPort+'"))' : '');
    return ['/usr/bin/sandbox-exec','-p',profile,node];
  }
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
export async function prepareHosts({runtimeDir,nodePath,temporaryRoot,fixture,localModel}) {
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
      models:[{id:localModel.model, name:'Qwen3.5-4B（本机）', contextWindow:32768}],
    }});
    overlay='- id: agent-default-model\n  config:\n    provider: '+localProvider+'\n    model: '+localModel.model+'\n';
  }
  return async ({caseId,identity,signal})=>{
    // Reopen history only for this window and the same case incarnation.
    const digest=createHash('sha256').update(identity).digest('hex');
    const home=path.join(await realpath(temporaryRoot),'agent-case-'+digest);
    await mkdir(home,{mode:0o700,recursive:true});
    const work=path.join(home,'workspace'),temp=path.join(home,'tmp');
    await Promise.all([work,temp].map(p=>mkdir(p,{mode:0o700,recursive:true})));
    const env={HOME:home,USERPROFILE:home,DSH_HOME:path.join(home,'dsh'),DSH_AGENTS_HOME:path.join(home,'agents'),
      TMPDIR:temp,PATH:path.dirname(node)+':/usr/bin:/bin',DSH_TELEMETRY_DISABLED:'1'};
    if (fixture) { env.FT_HARNESS_TEST_MODEL=fixture.model; env.FT_HARNESS_TEST_GATE=fixture.gateDir; }
    if (route) { env.FT_HARNESS_LOCAL_MODEL=route.model; env.FT_LOCAL_MODEL_KEY='loopback-no-auth'; }
    const [command,...before]=confined(node,{home,modelPort:route?localModel.port:0,testWrite:fixture?[fixture.gateDir]:[],read:[node,path.dirname(path.dirname(node)),runtimeDir,adapterRoot,...(fixture?.read || [])]});
    const args=[...before,cliPath,'--profile','web'];
    const options={cwd:work,env,signal,timeout:30000,maxBuffer:1024*1024};
    const base=await run(command,[...args,'--dump-default-config'],options);
    const patch=path.join(home,'workbench.yml');
    const yaml=await createHarnessPolicy({runtimeDir,dump:base.stdout});
    const insert=extraEntries.map(e=>'    - id: '+e.id+'\n      name: '+JSON.stringify(e.name)+(e.config?'\n      config: '+JSON.stringify(e.config):'')).join('\n');
    await writeFile(patch,yaml.trimEnd()+'\n'+overlay+'\n- insert:\n'+insert+'\n',{mode:0o600});
    args.push('--patch',patch);
    const merged=await run(command,[...args,'--dump-config'],options);
    await verifyHarnessPolicy({runtimeDir,dump:merged.stdout,extraEntries,syntheticModel:fixture?.model,route});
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
      const ready=once(child,'message',{signal:deadline});
      const first=await Promise.race([ready,exited.then(()=>[])]);
      if(first[0]?.type!=='fundstrace-policy-ready') throw Error('Harness offline policy unavailable');
      return {port,peer,stop,readback:first[0].readback};
    } catch(error) {await stop();throw error;}
  };
}
