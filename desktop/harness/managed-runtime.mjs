import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdir, readFile, writeFile} from 'node:fs/promises';
import path from 'node:path';
import {settingsServicePatch, startHarnessSettings} from './settings-service.mjs';

const VERSION = '0.2.2-rc.5';

function childEnvironment(home, scratch, executable) {
  const env = {
    HOME: home, USERPROFILE: home, APPDATA: path.join(home, 'roaming'),
    LOCALAPPDATA: path.join(home, 'local'), XDG_CONFIG_HOME: path.join(home, 'config'),
    XDG_CACHE_HOME: path.join(home, 'cache'), TMPDIR: scratch, TEMP: scratch, TMP: scratch,
    DSH_HOME: path.join(home, 'dsh'), DSH_AGENTS_HOME: path.join(home, 'agents'),
    DSH_TELEMETRY_DISABLED: '1',
    PATH: process.platform==='darwin' ? [path.dirname(executable),'/usr/bin','/bin'].join(path.delimiter) : path.dirname(executable),
  };
  if (process.platform === 'win32') {
    if(process.env.SystemRoot)env.PATH += path.delimiter+path.join(process.env.SystemRoot,'System32')+path.delimiter+process.env.SystemRoot;
    for (const key of ['SystemRoot', 'WINDIR', 'ComSpec', 'PATHEXT']) {
      if (process.env[key]) env[key] = process.env[key];
    }
  }
  return env;
}

// One Host serves every owned FundsTrace window. Retiring it prevents new requests.
export function managedSettings({runtimeDir, profileDir, onChange, executable}) {
  let opening, active, retired = false;
  async function launch() {
    const descriptor = JSON.parse(await readFile(path.join(runtimeDir, 'desktop-runtime.json'), 'utf8'));
    if (descriptor.release?.version !== VERSION || descriptor.platform !== process.platform ||
        descriptor.arch !== process.arch) throw Error('Harness runtime does not match this application');
    const cli = path.join(runtimeDir, 'node_modules', '@deepseek-ai', 'dsh', 'lib', 'bin.js');
    const workspace = path.join(profileDir, 'workspace');
    const scratch = path.join(profileDir, 'tmp');
    await Promise.all([workspace, scratch].map(dir => mkdir(dir, {recursive:true, mode:0o700})));
    const patch = path.join(profileDir, 'settings-host.patch.yml');
    await writeFile(patch, settingsServicePatch(), {mode:0o600});
    if (retired) throw Error('Harness stopped');
    const child = spawn(executable, ['--expose-internals', '--import', new URL('./child-lifetime.mjs', import.meta.url).href,
      cli, '--profile', 'web', '--patch', patch, '--host', '127.0.0.1', '--port', '0', '--no-open'], {
      cwd:workspace, env:childEnvironment(profileDir, scratch, executable), shell:false,
      windowsHide:true, stdio:['ignore', 'ignore', 'ignore', 'ipc'],
    });
    await once(child, 'spawn');
    const service = startHarnessSettings({child});
    const stopWatching = service.subscribe(onChange);
    let resolveExit;
    const exited = new Promise(resolve => { resolveExit = resolve; });
    const record = {child, service, exited};
    const clear = () => {
      stopWatching();
      service.close();
      if (active === record) active = undefined;
      resolveExit();
    };
    child.once('exit', clear);
    active = record;
    return record;
  }
  async function get() {
    if (retired) throw Error('Harness stopped');
    if (active) return active;
    if (!opening) opening = launch().finally(() => { opening = undefined; });
    return opening;
  }
  return {
    async request(action, value, isCurrent) {
      if (!isCurrent()) throw Error('Settings client is no longer available');
      const {service} = await get();
      if (retired || !isCurrent()) throw Error('Settings client is no longer available');
      if (action === 'read') return service.read();
      if (action === 'change') return service.change(value);
      if (action === 'history') return service.history(value);
      throw Error('Unknown settings operation');
    },
    async dispose() {
      retired = true;
      await opening?.catch(() => {});
      const record = active;
      if (!record) return true;
      record.service.close();
      if (record.child.connected) record.child.disconnect();
      const kill = setTimeout(() => record.child.kill('SIGKILL'), 7000);
      let hardDeadline;
      const limit = new Promise(resolve => { hardDeadline = setTimeout(() => resolve(false), 10000); });
      try {
        return await Promise.race([record.exited.then(() => record.child.exitCode === 0), limit]);
      } finally {
        clearTimeout(kill);
        clearTimeout(hardDeadline);
      }
    },
  };
}
