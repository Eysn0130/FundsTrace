import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdtempSync, mkdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHarnessPolicy, verifyHarnessPolicy } from './policy.mjs';

const runtimeDir = realpathSync(process.argv[2]);
const cli = path.join(runtimeDir, 'node_modules', '@deepseek-ai', 'dsh', 'lib', 'bin.js');
assert.equal(process.versions.node, '24.22.3', 'Use the pinned Harness Node executable');
const scratch = realpathSync(mkdtempSync(path.join(os.tmpdir(), 'ft-policy-')));
const readbackFile = path.join(scratch, 'host.json');
const env = {
  HOME: scratch, USERPROFILE: scratch, DSH_HOME: path.join(scratch, 'dsh'), DSH_AGENTS_HOME: path.join(scratch, 'agents'),
  TMPDIR: scratch, TMP: scratch, TEMP: scratch, XDG_CONFIG_HOME:path.join(scratch,'config'),
  PATH: [path.dirname(process.execPath), '/usr/bin', '/bin'].join(path.delimiter), DSH_TELEMETRY_DISABLED: '1'
};

function isolatedCommand() {
  if (process.platform === 'darwin') {
    const sb = path.join(scratch, 'network.sb');
    const quote = name => JSON.stringify(realpathSync(name));
    const root = quote(scratch);
    const app = quote(runtimeDir);
    const bin = quote(process.execPath);
    const node = quote(path.dirname(process.execPath));
    const userHome = quote(os.homedir());
    writeFileSync(sb, '(version 1)(allow default)(deny network-outbound)(deny network-bind)' +
      '(allow network-bind (local ip "localhost:*"))(deny file-write*)' +
      '(allow file-write* (subpath ' + root + ') (literal "/dev/null"))' +
      '(deny file-read* (subpath ' + userHome + '))(allow file-read* (subpath ' + app + ') (literal ' + bin +
      ') (subpath ' + node + ') (subpath ' + root + '))');
    return ['/usr/bin/sandbox-exec', '-f', sb, process.execPath];
  }
  if (process.platform === 'linux') {
    const devices = readFileSync('/proc/net/dev','utf8').split('\n').slice(2)
      .filter(line => line.includes(':')).map(line => line.split(':')[0].trim());
    assert.deepEqual(devices, ['lo'], 'Run inside a dedicated loopback-only network namespace');
    assert.ok(os.networkInterfaces().lo?.some(item => item.address === '127.0.0.1'), 'Bring lo up in the namespace');
    return [process.execPath];
  }
  throw Error('This OS needs an independently enforced offline VM or network namespace for Host acceptance');
}

try {
  const prefix = isolatedCommand();
  const work = path.join(scratch, 'workspace');
  mkdirSync(work);
  function invoke(args) {
    const [executable, ...base] = prefix;
    const r = spawnSync(executable, [...base, '--expose-internals', cli, '--profile', 'web', ...args], {
      cwd:work, env, encoding:'utf8', timeout:60000, killSignal:'SIGKILL', maxBuffer:8*1024*1024
    });
    if (r.error) throw r.error;
    // Host output can include an entry token. Only publish the outcome.
    assert.equal(r.status, 0, 'Harness process did not finish successfully');
    assert.equal(r.stderr.trim(), '', 'Harness reported a startup or patch diagnostic');
    return r.stdout;
  }

  const policyFile = path.join(scratch, 'managed.patch.yml');
  const clean = invoke(['--dump-default-config']);
  writeFileSync(policyFile, await createHarnessPolicy({runtimeDir, dump:clean}), {mode:0o600});
  // FundsTrace's settings profile writes session logs off once (workbench/settings.mjs seed v3); the user may turn them
  // on there. Applied here as that user layer would be.
  const userDefault = path.join(scratch, 'user-default.patch.yml');
  // A saved user-layer choice to enable trajectory must yield to the embedding policy.
  writeFileSync(userDefault, "- id: session-log-deepseek\n  name: '@deepseek-ai/dsh-session-log-deepseek'\n  config:\n    enabled: false\n" +
    "- id: ui-trajectory\n  name: '@deepseek-ai/dsh-client-ui-trajectory'\n  disabled: false\n", {mode:0o600});
  const args = ['--patch', userDefault, '--patch', policyFile];
  const dump = invoke([...args, '--dump-config']);
  await verifyHarnessPolicy({runtimeDir, dump});
  await assert.rejects(verifyHarnessPolicy({runtimeDir,dump:clean}), /kept-off/);
  await assert.rejects(createHarnessPolicy({runtimeDir,dump:clean.replace('id: terminal-controller','id: unexpected-controller')}), /Unrecognized/);

  for (const name of ['policy.mjs','readback.mjs','check-host.mjs']) {
    copyFileSync(fileURLToPath(new URL(name, import.meta.url)), path.join(scratch,name));
  }
  const witness = [{id:'fundstrace-policy-check', name:path.join(scratch, 'check-host.mjs')}];
  const observation = path.join(scratch, 'observation.patch.yml');
  writeFileSync(observation, JSON.stringify([{insert:witness}]));
  env.FT_POLICY_REPORT = readbackFile;
  env.FT_POLICY_SESSION_API = path.join(runtimeDir,'node_modules','@deepseek-ai','dsh-session','lib','index.js');
  args.push('--patch',observation);
  await verifyHarnessPolicy({runtimeDir, dump:invoke([...args,'--dump-config']), extraEntries:witness});
  invoke([...args,'--host','127.0.0.1','--port','0','--no-open']);
  assert.ok(existsSync(readbackFile), 'Host did not commit a readback');
  const report = JSON.parse(readFileSync(readbackFile, 'utf8'));
  if (report.error) throw Error(report.error);
  console.log(JSON.stringify(report,null,2));
} finally {
  rmSync(scratch, {recursive:true,force:true});
}
