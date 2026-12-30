'use strict';

const os = require('node:os');
const fs = require('node:fs/promises');
const { constants } = require('node:fs');
const path = require('node:path');
const { randomBytes } = require('node:crypto');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');

// An installation nonce, independent of the machine, user, case and license.
// Synthetic/trial runs never supply a directory. Never replace an unexpected file.
async function installationId(directory) {
  if (!directory) return randomBytes(12).toString('hex');
  const file = path.join(directory, 'transfer-profile-id.v1');
  const id = randomBytes(12).toString('hex');
  try {
    await fs.writeFile(file, id, { flag: 'wx', mode: 0o600 });
    return id;
  } catch (error) {
    if (error.code !== 'EEXIST') throw error;
  }
  const valid = info => info.isFile() && info.nlink === 1 && info.size === 24;
  if (!valid(await fs.lstat(file))) throw Error();
  const handle = await fs.open(file, constants.O_RDONLY | (constants.O_NOFOLLOW || 0) | (constants.O_NONBLOCK || 0));
  try {
    if (!valid(await handle.stat())) throw Error();
    const data = Buffer.alloc(24);
    const { bytesRead } = await handle.read(data);
    const saved = data.toString('utf8');
    if (bytesRead !== 24 || !/^[0-9a-f]{24}$/.test(saved)) throw Error();
    return saved;
  } finally { await handle.close(); }
}

const bounded = (value, limit = 255) => Math.max(0, Math.min(limit, Math.round(value) || 0));

// Only recognized CPU families and model tokens. Never return an arbitrary
// manufacturer-provided string, even if it happens to fit in eleven bytes.
function cpuLabel(name) {
  const text = String(name || '').toUpperCase();
  const apple = text.match(/\bAPPLE (M\d{1,2})(?: (PRO|MAX|ULTRA))?\b/);
  if (apple) return apple[2] ? apple[1] + ' ' + apple[2][0] + apple[2].slice(1).toLowerCase() : 'Apple ' + apple[1];
  if (/\bINTEL\b/.test(text)) {
    const core = text.match(/\bI([3579])[- ](\d{3,5}[A-Z]{0,3})\b/);
    if (core) return 'i' + core[1] + '-' + core[2];
    const ultra = text.match(/\bULTRA ([3579]) (\d{3}[A-Z]{0,2})\b/);
    if (ultra) return 'Ultra' + ultra[1] + ' ' + ultra[2];
    return 'Intel';
  }
  const ryzen = text.match(/\bRYZEN ([3579]) (?:PRO )?(\d{4}[A-Z0-9]{0,4})\b/);
  if (ryzen) return 'R' + ryzen[1] + ' ' + ryzen[2];
  if (/\bAMD\b/.test(text)) return 'AMD';
  if (/\bSNAPDRAGON\b/.test(text)) return 'Snapdragon';
  if (/\bARM\b/.test(text)) return 'ARM';
  return '';
}

async function chassis(platform, run, root) {
  const options = { encoding: 'utf8', timeout: 2500, maxBuffer: 512, shell: false, windowsHide: true };
  try {
    if (platform === 'darwin') {
      const { stdout } = await run('/usr/sbin/sysctl', ['-n', 'hw.model'], { ...options, env: {} });
      const model = stdout.trim();
      if (/^MacBook(?:Air|Pro)?\d+,\d+$/.test(model)) return 2;
      if (/^(?:Macmini|MacPro|MacStudio|iMac(?:Pro)?)\d+,\d+$/.test(model)) return 1;
      // New Apple models use a shared MacNN,N naming scheme. Ask only
      // for power-source type. Never collect battery or machine identifiers.
      if (/^Mac\d+,\d+$/.test(model)) {
        const power = await run('/usr/bin/pmset', ['-g', 'batt'], { ...options, env: { LANG: 'C' } });
        if (/InternalBattery/i.test(power.stdout)) return 2;
        if (/^Now drawing from 'AC Power'$/i.test(power.stdout.trim())) return 1;
      }
    } else if (platform === 'win32' && /^[a-z]:\\[^\\/:*?"<>|]+$/i.test(root)) {
      const shell = path.win32.join(root, 'System32', 'WindowsPowerShell', 'v1.0');
      const env = { SystemRoot: root, WINDIR: root, PSModulePath: path.win32.join(shell, 'Modules') };
      const { stdout } = await run(path.win32.join(shell, 'powershell.exe'),
        ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command',
          "(Get-CimInstance -Query 'SELECT ChassisTypes FROM Win32_SystemEnclosure' -ErrorAction Stop).ChassisTypes -join ','"],
        { ...options, env });
      const codes = stdout.trim().split(',');
      if (codes.every(code => ['9', '10', '14', '31'].includes(code))) return 2;
      if (codes.every(code => ['3', '4', '5', '6', '7', '13', '15', '35', '36'].includes(code))) return 1;
    }
  } catch { /* Missing, slow or unsupported system probes leave the choice to the user. */ }
  return 0;
}

function createTransferProfile({ directory, platform = process.platform, arch = process.arch,
  systemVersion = () => process.getSystemVersion?.(), system = os, run = promisify(execFile),
  windowsRoot = process.env.SystemRoot } = {}) {
  let cached;
  async function collect() {
    const id = await installationId(directory);
    let version;
    try { version = systemVersion(); } catch { /* Electron version unavailable. */ }
    // The Darwin kernel number is not the macOS product version.
    if (!version && platform !== 'darwin') version = system.release();
    const parts = /^(\d+)(?:\.(\d+))?(?:\.(\d+))?/.exec(version || '') || [];
    const cpus = system.cpus() || [];
    const kind = await chassis(platform, run, windowsRoot);
    return Object.freeze({
      ok: true, id, os: ({ darwin: 1, win32: 2, linux: 3 })[platform] || 0,
      major: bounded(parts[1]), minor: bounded(parts[2]), build: bounded(parts[3], 65535),
      arch: ({ x64: 1, arm64: 2, ia32: 3 })[arch] || 0, threads: bounded(cpus.length),
      ramUnits: bounded(system.totalmem() / (64 * 1024 * 1024), 65535),
      kind, cpu: cpuLabel(cpus[0]?.model).slice(0, 11),
    });
  }
  // Coalesce simultaneous calls from multiple workbench windows and keep the
  // same installation ID throughout the process, including memory-only runs.
  return () => cached ??= collect().catch(() => {
    cached = undefined;
    return { ok: false, code: 'UNAVAILABLE', message: '暂时无法读取本机信息。' };
  });
}

module.exports = { createTransferProfile };
