'use strict';

// Check a packed or installed resources/llama folder: exactly the pinned files (desktop/llama-runtime.json), the
// llama.cpp files by their pinned SHA-256, and the Visual C++ runtime by this build's receipt (or, where only the
// candidate is at hand, byte for byte as in its folder), x64, one version not below the pinned floor and validly
// signed by Microsoft. Used by afterPack and by the installed-app check; the app itself does not run it.
//   node desktop/llama-runtime.cjs <folder> --receipt <llama-receipt.json>
//   node desktop/llama-runtime.cjs <folder> --same-as <candidate resources/llama>
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { execFileSync } = require('node:child_process');

const PIN = path.join(__dirname, 'llama-runtime.json');
const sha256 = data => crypto.createHash('sha256').update(data).digest('hex');

function peMachine(data) {
  if (data.length < 64 || data.toString('latin1', 0, 2) !== 'MZ') return null;
  const pe = data.readUInt32LE(0x3c);
  return pe + 6 <= data.length && data.toString('latin1', pe, pe + 4) === 'PE\0\0' ? data.readUInt16LE(pe + 4) : null;
}
function fileVersion(data) {
  const at = data.indexOf(Buffer.from([0xbd, 0x04, 0xef, 0xfe]));
  if (at < 0 || at + 16 > data.length) return null;
  const high = data.readUInt32LE(at + 8), low = data.readUInt32LE(at + 12);
  return [high >>> 16, high & 0xffff, low >>> 16, low & 0xffff];
}
function notBelow(parts, floor) {
  const minimum = floor.split('.').map(Number);
  for (let index = 0; index < 4; index += 1) if (parts[index] !== minimum[index]) return parts[index] > minimum[index];
  return true;
}

function microsoftSigned(files) {
  // Authenticode Valid (a timestamped signature stays valid after its leaf expires). The chain is built only to read
  // its root, so time validity and revocation are not rechecked there.
  const script = `$ErrorActionPreference = 'Stop'
foreach ($f in $env:FUNDS_TRACE_SIGNED_FILES.Split([char]10)) {
  $s = Get-AuthenticodeSignature -LiteralPath $f
  $c = [System.Security.Cryptography.X509Certificates.X509Chain]::new()
  $c.ChainPolicy.RevocationMode = 'NoCheck'
  $c.ChainPolicy.VerificationFlags = 'IgnoreNotTimeValid'
  $ok = $s.Status -eq 'Valid' -and $null -ne $s.SignerCertificate -and $c.Build($s.SignerCertificate) -and
    $c.ChainElements[$c.ChainElements.Count - 1].Certificate.Subject -match '^CN=Microsoft Root Certificate Authority( \\d+)?, O=Microsoft Corporation' -and
    $s.SignerCertificate.Subject -match '(^|, )O=Microsoft Corporation(,|$)'
  if (-not $ok) { Write-Output ([System.IO.Path]::GetFileName($f)) }
}`;
  const unsigned = execFileSync('powershell.exe', ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script],
    // Without PSModulePath: one inherited from PowerShell 7 stops Windows PowerShell loading its own Security module.
    { env: { ...Object.fromEntries(Object.entries(process.env).filter(([key]) => key.toUpperCase() !== 'PSMODULEPATH')),
      FUNDS_TRACE_SIGNED_FILES: files.join('\n') }, encoding: 'utf8', windowsHide: true, timeout: 60_000 }).trim();
  if (unsigned) throw new Error(`Not validly signed by Microsoft: ${unsigned.split(/\r?\n/).join(', ')}`);
}

function verifyLlamaRuntime(folder, { receipt: receiptFile, sameAs, pinFile = PIN, checkSignatures = process.platform === 'win32' } = {}) {
  if (Boolean(receiptFile) === Boolean(sameAs)) throw new Error('Check the llama runtime against a receipt or a candidate folder');
  const pin = JSON.parse(fs.readFileSync(pinFile, 'utf8'));
  const expected = [...Object.keys(pin.files), ...pin.crt.files].sort();
  // The pin decides the names.
  const present = fs.readdirSync(folder, { withFileTypes: true }).map(entry => {
    if (!entry.isFile()) throw new Error(`Unexpected entry in the llama runtime: ${entry.name}`);
    return entry.name;
  }).sort();
  if (JSON.stringify(present) !== JSON.stringify(expected)) throw new Error('The llama runtime holds other files than its pin');
  const receipt = receiptFile ? JSON.parse(fs.readFileSync(receiptFile, 'utf8')) : null;
  if (receipt && JSON.stringify(Object.keys(receipt.files).sort()) !== JSON.stringify(expected)) throw new Error('The llama runtime receipt names other files than its pin');
  const versions = new Set();
  for (const name of expected) {
    const data = fs.readFileSync(path.join(folder, name));
    const pinned = pin.files[name];
    if (pinned) {
      if (receipt && (receipt.files[name].sha256 !== pinned.sha256 || receipt.files[name].crt)) throw new Error(`${name} differs between pin and receipt`);
      if (data.length !== pinned.bytes || sha256(data) !== pinned.sha256) throw new Error(`${name} differs from its pin`);
      continue;
    }
    if (receipt) {
      const noted = receipt.files[name];
      if (noted.crt !== true || data.length !== noted.bytes || sha256(data) !== noted.sha256) throw new Error(`${name} differs from its receipt`);
    } else if (!data.equals(fs.readFileSync(path.join(sameAs, name)))) throw new Error(`${name} differs from the candidate`);
    const version = fileVersion(data);
    if (peMachine(data) !== 0x8664 || !version || !notBelow(version, pin.crt.minVersion)) throw new Error(`${name} is not an x64 runtime of at least ${pin.crt.minVersion}`);
    versions.add(version.join('.'));
  }
  if (versions.size !== 1) throw new Error('The Visual C++ runtime files come from different versions');
  if (checkSignatures) microsoftSigned(pin.crt.files.map(name => path.join(folder, name)));
  return { files: expected.length, server: pin.server, runtime: [...versions][0] };
}

module.exports = { verifyLlamaRuntime, microsoftSigned };

if (require.main === module) {
  const [folder, mode, reference] = process.argv.slice(2);
  if (!folder || !['--receipt', '--same-as'].includes(mode) || !reference) throw new Error('Usage: llama-runtime.cjs <folder> --receipt <file> | --same-as <folder>');
  console.log(JSON.stringify(verifyLlamaRuntime(folder, mode === '--receipt' ? { receipt: reference } : { sameAs: reference })));
}
