// The real agent loop, tool pipeline and command runner with a synthetic model. On Windows also the real PowerShell runners.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {commandEnv, mountText, inject, DAMAGED, TITLE} from '../workbench/command-text.mjs';

const runtime = createRequire(process.env.FT_HARNESS_STAGE+'/package.json');
const sdk = name => import(pathToFileURL(runtime.resolve('@deepseek-ai/'+name)).href);
const {Context} = await sdk('cordis');
const {LlmAdapter, createUserMessage, isAgentLoopRequest} = await sdk('dsh-llm');
const work = mkdtempSync(path.join(tmpdir(), 'ft 命令文字-'));
const windows = process.platform === 'win32', python = process.env.FT_PYTHON || (windows ? 'python' : 'python3');
Object.assign(process.env, commandEnv);
const ctx = new Context();
for (const name of ['llm','session-projection','session-store','session-data-persisted','system-prompt',
  'tools','tool-registry-native','agent','agent-loop','skill','subprocess-local']) {
  const mod = await sdk('dsh-'+name);
  await ctx.plugin(mod.default ?? mod, name==='agent-loop' ? {agents:[]} : undefined);
}
const text = 'print("收款人：周测试 人民币 600.00 元")';
const run = async (argv, extra = {}) => {
  const collect = {maxBytes:64000, spill:{maxBytes:1e6}};
  const handle = ctx.subprocess.spawn({argv, cwd:work, stdio:{stdin:'ignore',stdout:collect,stderr:collect}, graceMs:1000, env:extra});
  await handle.done;
  return handle.collected.stdout.readFrom(0).text + handle.collected.stderr.readFrom(0).text;
};
const gbk = {PYTHONUTF8:'0', PYTHONIOENCODING:'gbk'};
try {
  // The fault itself, before the plugin: GBK output read as UTF-8 loses every Chinese character.
  assert.ok((await run([python,'-c',text], gbk)).includes('\ufffd'));
  await ctx.plugin({inject, apply(scope) { mountText(scope, {isAgentLoopRequest}); }});
  assert.match(await run([python,'-c',text]), /收款人：周测试 人民币 600\.00 元/);
  assert.match(await run([python,'-c',text], gbk), /收款人：周测试 人民币 600\.00 元/);
  // A child of the child, and a file written without naming an encoding.
  writeFileSync(path.join(work,'子.py'), 'import subprocess,sys\nopen("页.txt","w").write("周测试 ✓")\nsubprocess.run([sys.executable,"-c",\'print("周测试 ✓")\'])\n');
  assert.match(await run([python,'子.py']), /周测试 ✓/);
  assert.equal(readFileSync(path.join(work,'页.txt'),'utf8'), '周测试 ✓');

  if (windows) {
    const {default:Executor} = await sdk('dsh-pwsh-local');
    const old = path.join(process.env.SystemRoot, 'System32/WindowsPowerShell/v1.0/powershell.exe');
    const seven = path.join(process.env.ProgramFiles, 'PowerShell/7/pwsh.exe');
    const volatile = value => ({get:() => value});
    for (const shell of [old, seven].filter(existsSync)) {
      const executor = Object.create(Executor.prototype, {ctx:{value:ctx}, pwshPath:{value:shell}, config:{value:Object.fromEntries(
        Object.entries({cwd:work,timeoutMs:60000,maxTimeoutMs:60000,maxOutputBytes:64000,maxSpillBytes:1e6,graceMs:1000}).map(([k,v]) => [k,volatile(v)]))}});
      const shellRun = async (command, env) => {
        const result = await (await executor.execute(executor.resolve({command, env, sandboxPolicy:undefined}))).result();
        return result.stdout.text + result.stderr.text;
      };
      const lines = {
        'PowerShell':["Write-Output '周测试 600.00'"], 'cmd':['cmd /c echo 周测试 600.00'],
        'cmd on code page 936':['cmd /c "chcp 936>nul & echo 周测试 600.00"'],
        'Python':[`& '${python}' -c 'print(\"\"\"周测试 600.00\"\"\")'`, undefined, shell === seven],
        'files listed':["New-Item -ItemType File -Force '周测试 600.00.txt' | Out-Null; cmd /c dir /b"],
        'a file it wrote':["'周测试 600.00' | Out-File 写.txt; '周测试 600.00' > 写2.txt; '周测试 600.00' | Set-Content 写3.txt; Get-Content 写.txt, 写2.txt, 写3.txt"],
      };
      for (const [what, [command, env, skip]] of Object.entries(lines)) {
        const out = await shellRun(command, env);
        console.log(path.basename(shell), what, JSON.stringify(out));
        if (skip && !out.includes('周测试')) { console.log('quoting differs in PowerShell 7'); continue; }
        assert.match(out, /周测试 600\.00/, what);
        assert.ok(!out.includes('\ufffd'), what);
      }
      for (const file of ['写.txt','写2.txt','写3.txt']) assert.match(readFileSync(path.join(work,file),'utf8'), /周测试 600\.00/, file);
    }
  }

  let command, answer;
  const seen = [];
  class Model extends LlmAdapter {
    async listModels() { return []; }
    async resolveModel(provider, id) { return {provider, id, name:id, inputModalities:['text']}; }
    async *stream(opts) {
      if (opts.messages.at(-1).role !== 'tool') {
        const id = randomUUID(), args = JSON.stringify({command});
        yield {type:'block-start',index:0,blockType:'tool-call'};
        yield {type:'tool-call-delta',index:0,id,name:'command',argumentsDelta:args};
        yield {type:'block-end',index:0,block:{type:'tool-call',id,name:'command',arguments:args}};
        yield {type:'finish',reason:{kind:'tool-calls'}};
        return;
      }
      seen.push(opts.messages.at(-1).content.map(b => b.text).join('\n'));
      yield {type:'block-start',index:0,blockType:'text'};
      yield {type:'text-delta',index:0,text:answer};
      yield {type:'block-end',index:0,block:{type:'text',text:answer}};
      yield {type:'finish',reason:{kind:'stop'}};
    }
  }
  ctx.llm.registerAdapter(['synthetic'], new Model());
  const S = (await sdk('schemastery')).default;
  ctx.tools.register({name:'command', description:'Run a synthetic command', parameters:S.object({command:S.string()}).toJSONSchema?.() ??
    {type:'object',properties:{command:{type:'string'}},required:['command']},
    output:{schema:{type:'string'}, render:(_args, value) => [{type:'text',text:value}]},
    execute:async ({command}) => run([python,'-c',command], gbk)});
  const ask = async (c, a) => {
    command = c; answer = a;
    const agent = await ctx.agentLoop.create(randomUUID(), {provider:'synthetic',model:'m'});
    agent.followup(createUserMessage({source:{kind:'user',rpcId:randomUUID()},content:[{type:'text',text:'读一下 收据.pdf'}]}));
    await agent.whenIdle();
    const events = await agent.session.readEvents(), reason = events.findLast(e => e.type==='turn/end').data.reason;
    assert.equal(reason.kind, 'completed', JSON.stringify(reason));
    return agent.session.deriveMessages().at(-1).content.map(b => b.text).join('');
  };
  writeFileSync(path.join(work,'收据.txt'), '收款人：周测试 600.00 元');
  const read = 'print(open("收据.txt",encoding="utf-8").read())';
  assert.equal(await ask(read, '收款人是周测试，600.00 元。'), '收款人是周测试，600.00 元。');
  assert.match(seen.at(-1), /^收款人：周测试 600\.00 元/);
  const invented = await ask(read, '收款人是张三，600.00 元。');
  assert.ok(invented.includes(TITLE) && /不能确认.*张三/.test(invented), invented);
  const damaged = await ask('import sys;sys.stdout.buffer.write("收款人：\ufffd\ufffd\ufffd 600.00".encode("utf-8"))', '已成功读取，收款人是张三，600.00 元。');
  assert.ok(seen.at(-1).startsWith('【程序检查】') && seen.at(-1).includes(DAMAGED), seen.at(-1));
  assert.match(damaged, /已损坏[\s\S]*张三/);
  console.log('command text: passed');
} finally { rmSync(work, {recursive:true, force:true, maxRetries:5}); }
process.exit(0);
