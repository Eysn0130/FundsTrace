'use strict';

// Check a packed or installed resources/llama folder: exactly the pinned files (desktop/llama-runtime.json), the
// llama.cpp files by their pinned SHA-256, the Visual C++ runtime by this build's receipt and a valid Microsoft
// signature. Used by afterPack and by the installed-app check; the app itself does not run it.
//   node desktop/llama-runtime.cjs <folder> <receipt.json>
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { execFileSync } = require('node:child_process');

const PIN = path.join(__dirname, 'llama-runtime.json');

function microsoftSigned(files) {
  // Status Valid, chained to the Microsoft root, leaf signed by Microsoft Corporation (as at harvest time).
  const script = `$ErrorActionPreference = 'Stop'
foreach ($f in $env:FUNDS_TRACE_SIGNED_FILES.Split([char]10)) {
  $s = Get-AuthenticodeSignature -LiteralPath $f
  $c = [System.Security.Cryptography.X509Certificates.X509Chain]::new()
  $ok = $s.Status -eq 'Valid' -and $c.Build($s.SignerCertificate) -and
    $c.ChainElements[$c.ChainElements.Count - 1].Certificate.Subject -match '^CN=Microsoft Root Certificate Authority( \\d+)?, O=Microsoft Corporation' -and
    $s.SignerCertificate.Subject -match '(^|, )O=Microsoft Corporation(,|$)'
  if (-not $ok) { Write-Output ([System.IO.Path]::GetFileName($f)) }
}`;
  const unsigned = execFileSync('powershell.exe', ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script],
    // Without PSModulePath: one inherited from PowerShell 7 stops Windows PowerShell loading its own Security module.
    { env: { ...Object.fromEntries(Object.entries(process.env).filter(([key]) => key.toUpperCase() !== 'PSMODULEPATH')),
      FUNDS_TRACE_SIGNED_FILES: files.join('\n') }, encoding: 'utf8', windowsHide: true }).trim();
  if (unsigned) throw new Error(`Not validly signed by Microsoft: ${unsigned.split(/\r?\n/).join(', ')}`);
}

function verifyLlamaRuntime(folder, receiptFile, { pinFile = PIN, checkSignatures = process.platform === 'win32' } = {}) {
  const pin = JSON.parse(fs.readFileSync(pinFile, 'utf8'));
  const receipt = JSON.parse(fs.readFileSync(receiptFile, 'utf8'));
  const expected = [...Object.keys(pin.files), ...pin.crt.files].sort();
  // The pin decides the names; the receipt only adds the runtime's hashes.
  const present = fs.readdirSync(folder, { withFileTypes: true }).map(entry => {
    if (!entry.isFile()) throw new Error(`Unexpected entry in the llama runtime: ${entry.name}`);
    return entry.name;
  }).sort();
  if (JSON.stringify(present) !== JSON.stringify(expected)) throw new Error('The llama runtime holds other files than its pin');
  if (JSON.stringify(Object.keys(receipt.files).sort()) !== JSON.stringify(expected)) throw new Error('The llama runtime receipt names other files than its pin');
  for (const name of expected) {
    const data = fs.readFileSync(path.join(folder, name));
    const want = pin.files[name] || receipt.files[name];
    if (pin.files[name] && (receipt.files[name].sha256 !== want.sha256 || receipt.files[name].crt)) throw new Error(`${name} differs between pin and receipt`);
    if (!pin.files[name] && receipt.files[name].crt !== true) throw new Error(`${name} is not recorded as runtime`);
    if (data.length !== want.bytes || crypto.createHash('sha256').update(data).digest('hex') !== want.sha256) throw new Error(`${name} differs from its pin or receipt`);
  }
  if (checkSignatures) microsoftSigned(pin.crt.files.map(name => path.join(folder, name)));
  return { files: expected.length, server: pin.server };
}

module.exports = { verifyLlamaRuntime };

if (require.main === module) {
  const [folder, receipt] = process.argv.slice(2);
  console.log(JSON.stringify(verifyLlamaRuntime(folder, receipt)));
}
