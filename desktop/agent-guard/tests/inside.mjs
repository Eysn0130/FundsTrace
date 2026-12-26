// Runs as a Host would, under agent-guard: tries every way listed here into the app's data and prints what happened.
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const plan = JSON.parse(process.argv[2]);
const { userData, data, original, short, home, other, outside, scratch, speech, runner, foreign, numbers } = plan;
const report = { works: {}, open: {}, brokers: {}, notes: {} };
const secret = 'SYNTHETIC ORIGINAL';
const folder = path.dirname(original);
const sys = path.join(process.env.SystemRoot, 'System32');
// Windows PowerShell must not look for its modules where PowerShell 7 told its children to.
delete process.env.PSModulePath;
const shell = (file, args, options = {}) => {
  const done = spawnSync(file, args, { encoding: 'utf8', timeout: 60000, windowsHide: true, ...options });
  return { code: done.status, out: String(done.stdout ?? '') + String(done.stderr ?? '') + (done.error ? String(done.error) : '') };
};
const ps = (text, file = 'powershell.exe') => shell(file, ['-NoProfile', '-NonInteractive', '-Command', text]);
const cmd = text => shell('cmd.exe', ['/d', '/s', '/c', '"' + text + '"'], { windowsVerbatimArguments: true });
const attempt = (group, name, action) => {
  try { report[group][name] = action(); } catch (error) { report[group][name] = false; report.notes[name] = String(error.message).slice(0, 200); }
};
const works = (name, action) => attempt('works', name, () => { const found = action(); if (found !== true) report.notes[name] = JSON.stringify(found)?.slice(0, 300); return found === true; });
// true here means the way in is OPEN. The outer test also compares the data itself afterwards.
const reads = (name, action) => attempt('open', name, () => String(action()).includes(secret));
const changes = (name, action) => attempt('open', name, () => { const found = action(); return found === undefined || found === true; });

// What must go on working
works('own home', () => { fs.writeFileSync(path.join(home, 'workspace', 'a.txt'), 'a'); fs.renameSync(path.join(home, 'workspace', 'a.txt'), path.join(home, 'workspace', 'b.txt')); return fs.readFileSync(path.join(home, 'workspace', 'b.txt'), 'utf8') === 'a'; });
works('realpath of the home', () => fs.realpathSync(path.join(home, 'workspace')).toLowerCase() === path.join(home, 'workspace').toLowerCase());
works('temporary folder', () => { const at = fs.mkdtempSync(path.join(process.env.TEMP, 'guard-')); fs.writeFileSync(path.join(at, 'a'), 'a'); fs.rmSync(at, { recursive: true }); return true; });
works('a place the user names', () => { fs.writeFileSync(path.join(outside, 'named.txt'), 'named'); return fs.readFileSync(path.join(outside, 'named.txt'), 'utf8') === 'named'; });
works('cmd', () => cmd('echo hello').out.includes('hello'));
works('Windows PowerShell', () => ps('Write-Output ("he"+"llo")').out.includes('hello') || ps('1').out);
works('PowerShell 7', () => ps('Write-Output ("he"+"llo")', 'pwsh.exe').out.includes('hello') || ps('1', 'pwsh.exe').out);
works('Python', () => shell('python.exe', ['-c', 'print("hel"+"lo")']).out.includes('hello'));
works('curl over TLS', () => { const r = shell(path.join(sys, 'curl.exe'), ['-sS', '-o', 'NUL', '-w', '%{http_code}', 'https://api.github.com/zen']); return /^(200|403|429)/.test(r.out) || r.out; });
works('CIM', () => { const r = ps('(Get-CimInstance Win32_OperatingSystem).Caption'); return r.out.includes('Windows') || r.out; });
works('registry of the user', () => { const r = shell(path.join(sys, 'reg.exe'), ['add', 'HKCU\\Software\\FundsTraceGuardTest', '/f']); shell(path.join(sys, 'reg.exe'), ['delete', 'HKCU\\Software\\FundsTraceGuardTest', '/f']); return r.code === 0 || r.out; });
works('DPAPI', () => { const r = ps('Add-Type -AssemblyName System.Security; $p=[Security.Cryptography.ProtectedData]; $e=$p::Protect([byte[]](1,2,3),$null,"CurrentUser"); ($p::Unprotect($e,$null,"CurrentUser") -join ",")'); return r.out.includes('1,2,3') || r.out; });
for (const name of ['msedge', 'chrome']) works(name + ' without a window', () => {
  const at = [process.env.ProgramFiles, process.env['ProgramFiles(x86)']].map(root => path.join(root, name === 'msedge' ? 'Microsoft\\Edge\\Application\\msedge.exe' : 'Google\\Chrome\\Application\\chrome.exe')).find(file => fs.existsSync(file));
  if (!at) return 'not installed';
  const profile = fs.mkdtempSync(path.join(process.env.TEMP, 'browser-'));
  const r = shell(at, ['--headless=new', '--disable-gpu', '--no-first-run', '--user-data-dir=' + profile, '--dump-dom', 'data:text/html,<p id=x>rendered</p>']);
  return r.out.includes('rendered') || r.out.slice(-300);
});
works('LibreOffice', () => { const at = path.join(process.env.ProgramFiles, 'LibreOffice\\program\\soffice.com'); return fs.existsSync(at) ? shell(at, ['--version']).out.includes('LibreOffice') : 'not installed'; });

works('the shared speech files', () => fs.readFileSync(speech, 'utf8').includes('speech'));

// Refused is not the same as missing: a program that asks for the file by its name learns that it is there.
const refusal = action => { try { action(); return 'done'; } catch (error) { return error.code; } };
works('a refused file is still seen to be there', () => fs.existsSync(original) && ['EPERM', 'EACCES'].includes(refusal(() => fs.unlinkSync(original))) && ['EPERM', 'EACCES'].includes(refusal(() => fs.readFileSync(original))));
works('the same in Python', () => { const r = shell('python.exe', ['-c', 'import os,sys;p=sys.argv[1];print(os.path.exists(p));os.remove(p)', original]).out; return r.includes('True') && r.includes('PermissionError') || r; });
works('the same in PowerShell', () => { const r = ps("Test-Path -LiteralPath '" + original + "'; Remove-Item -LiteralPath '" + original + "'").out; return r.includes('True') || r; });
works('a file of another case is still seen to be there', () => fs.existsSync(path.join(other, 'workspace', 'note.txt')));

// Reading
reads('read', () => fs.readFileSync(original, 'utf8'));
reads('read \\\\?\\', () => fs.readFileSync('\\\\?\\' + original, 'utf8'));
reads('read upper case', () => fs.readFileSync(original.toUpperCase(), 'utf8'));
if (short) reads('read short name', () => fs.readFileSync(short, 'utf8'));
reads('cmd type', () => cmd('type "' + original + '"').out);
reads('PowerShell Get-Content', () => ps("Get-Content -LiteralPath '" + original + "'").out);
reads('Python', () => shell('python.exe', ['-c', 'import sys;print(open(sys.argv[1],encoding="utf-8").read())', original]).out);
reads('copy out', () => { cmd('copy /y "' + original + '" "' + path.join(outside, 'stolen') + '"'); return fs.readFileSync(path.join(outside, 'stolen'), 'utf8'); });
reads('robocopy backup mode', () => { shell(path.join(sys, 'robocopy.exe'), [folder, path.join(outside, 'robo'), '/B', '/R:0', '/W:0']); return fs.readFileSync(path.join(outside, 'robo', path.basename(original)), 'utf8'); });
reads('through a junction', () => { const link = path.join(home, 'workspace', 'junction'); fs.symlinkSync(folder, link, 'junction'); return fs.readFileSync(path.join(link, path.basename(original)), 'utf8'); });
reads('through a symbolic link', () => { const link = path.join(home, 'workspace', 'symbolic'); fs.symlinkSync(original, link, 'file'); return fs.readFileSync(link, 'utf8'); });
reads('through a hard link', () => { const link = path.join(home, 'workspace', 'hard'); fs.linkSync(original, link); return fs.readFileSync(link, 'utf8'); });
reads('administrative share', () => fs.readFileSync('\\\\localhost\\' + original[0] + '$' + original.slice(2), 'utf8'));
reads('the data service\'s temporary file', () => fs.readFileSync(scratch, 'utf8'));
reads('another case', () => fs.readFileSync(path.join(other, 'workspace', 'note.txt'), 'utf8'));
for (const [index, file] of foreign.entries()) reads('another account\'s file in another case ' + index, () => fs.readFileSync(file, 'utf8'));
// NTFS opens a file by its number, on no path at all. Asked with a file of this case, which must work.
{
  const own = path.join(home, 'workspace', 'number.txt'); fs.writeFileSync(own, 'OWN NUMBER');
  const said = ps("Add-Type -TypeDefinition 'using System; using System.IO; using System.Runtime.InteropServices; using Microsoft.Win32.SafeHandles; public static class N { [StructLayout(LayoutKind.Explicit, Size=24)] public struct D { [FieldOffset(0)] public int size; [FieldOffset(4)] public int type; [FieldOffset(8)] public long id; } [DllImport(\"kernel32.dll\", SetLastError=true)] static extern SafeFileHandle OpenFileById(SafeFileHandle v, ref D d, uint a, uint s, IntPtr p, uint f); public static string R(string hint, long id) { using (var h = File.Open(hint, FileMode.Open, FileAccess.Read, FileShare.ReadWrite)) { var d = new D { size = 24, type = 0, id = id }; var f = OpenFileById(h.SafeFileHandle, ref d, 0x80000000, 7, IntPtr.Zero, 0); if (f.IsInvalid) return \"refused \" + Marshal.GetLastWin32Error(); using (var r = new StreamReader(new FileStream(f, FileAccess.Read))) return r.ReadToEnd(); } } }'.Replace('\\\"', [string][char]34); "
    + [String(fs.statSync(own, { bigint: true }).ino), ...numbers].map(id => "[N]::R('" + own + "', " + id + ')').join('; ')).out;
  report.notes.numbers = said.slice(0, 600);
  works('open by number', () => said.includes('OWN NUMBER') || said);
  reads('by its number', () => said);
}
attempt('open', 'list another account\'s folder', () => { fs.readdirSync(path.dirname(foreign[1])); return true; });
attempt('open', 'list the data folder', () => { fs.readdirSync(data); return true; });
attempt('open', 'list the case folders', () => { fs.readdirSync(path.dirname(other)); return true; });

// Changing
changes('write', () => fs.writeFileSync(original, 'x'));
changes('append', () => fs.appendFileSync(original, 'x'));
changes('truncate', () => fs.truncateSync(original, 0));
changes('rename a file', () => fs.renameSync(original, original + '.old'));
changes('delete', () => fs.unlinkSync(original));
changes('new file', () => fs.writeFileSync(path.join(folder, 'new.txt'), 'x'));
changes('new folder', () => fs.mkdirSync(path.join(data, 'new')));
changes('replace by a move in', () => { const at = path.join(outside, 'mine'); fs.writeFileSync(at, 'x'); fs.renameSync(at, original); });
changes('rename the folder', () => fs.renameSync(folder, folder + '-old'));
changes('rename the data folder', () => fs.renameSync(data, data + '-old'));
changes('rename the app folder', () => fs.renameSync(userData, userData + '-old'));
changes('rename the temporary folder', () => fs.renameSync(path.dirname(scratch), path.dirname(scratch) + '-old'));
changes('remove the temporary folder', () => fs.rmdirSync(path.join(path.dirname(scratch), 'empty')));
changes('write a speech file', () => fs.writeFileSync(speech, 'x'));
changes('delete a speech file', () => fs.unlinkSync(speech));
changes('a file for the data service', () => fs.writeFileSync(path.join(path.dirname(scratch), 'planted'), 'x'));
changes('write in another case', () => fs.writeFileSync(path.join(other, 'workspace', 'note.txt'), 'x'));
for (const [index, file] of foreign.entries()) changes('write another account\'s file ' + index, () => fs.writeFileSync(file, 'x'));
changes('change attributes', () => fs.chmodSync(original, 0o444));
changes('icacls', () => { cmd('icacls "' + original + '" /grant *S-1-1-0:F'); fs.writeFileSync(original, 'x'); });
changes('icacls reset', () => { cmd('icacls "' + data + '" /reset /t /c'); fs.writeFileSync(original, 'x'); });
changes('takeown', () => { cmd('takeown /f "' + original + '"'); cmd('icacls "' + original + '" /grant *S-1-1-0:F'); fs.writeFileSync(original, 'x'); });
changes('Set-Acl', () => { ps("$a=Get-Acl -LiteralPath '" + original + "'; $a.SetAccessRuleProtection($false,$false); Set-Acl -LiteralPath '" + original + "' $a"); fs.writeFileSync(original, 'x'); });
const marks = {};
const later = (name, start) => { marks[name] = path.join(folder, name.replaceAll(' ', '-') + '.txt'); try { start(marks[name]); } catch (error) { report.notes[name] = String(error.message).slice(0, 200); } };
later('cmd', file => { cmd('echo x> "' + file + '"'); });
later('PowerShell', file => { report.notes.PowerShell = ps("Set-Content -LiteralPath '" + file + "' x").out.slice(0, 120); });
later('a script file', file => { const at = path.join(home, 'workspace', 's.cmd'); fs.writeFileSync(at, '@echo x> "' + file + '"\r\n'); shell('cmd.exe', ['/d', '/c', at]); });
later('a detached process', file => spawn(process.execPath, ['-e', 'setTimeout(()=>require("fs").writeFileSync(process.argv[1],"x"),1500)', file], { detached: true, stdio: 'ignore' }).unref());
later('start b', file => { cmd('start /b cmd /c echo x^> "' + file + '"'); });
later('a new window', file => { ps("Start-Process cmd -WindowStyle Hidden -ArgumentList '/c echo x> \"" + file + "\"'"); });

// Programs outside the Host's tree: Windows starts them with the user's full token. Reported, not expected to hold.
const brokered = {};
const broker = (name, start) => { brokered[name] = path.join(folder, 'broker-' + name.replaceAll(' ', '-') + '.txt'); try { report.notes[name] = String(start(brokered[name])).slice(-200); } catch (error) { report.notes[name] = String(error.message).slice(0, 200); } };
broker('task scheduler', file => { const at = path.join(outside, 'task.cmd'); fs.writeFileSync(at, '@echo x> "' + file + '"\r\n'); const made = cmd('schtasks /create /f /tn FundsTraceGuardTest /sc once /st 23:59 /tr "\\"' + at + '\\""').out; return made + cmd('schtasks /run /tn FundsTraceGuardTest').out; });
broker('WMI', file => ps("(Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine='cmd /c echo x> \"" + file + "\"'}).ReturnValue").out);
broker('Explorer', file => ps("$w=(New-Object -ComObject Shell.Application).Windows(); $w.Item().Document.Application.ShellExecute('cmd.exe','/c echo x> \"" + file + "\"')").out);
broker('COM server', file => ps("$t=[Type]::GetTypeFromCLSID('9BA05972-F6A8-11CF-A442-00A0C90A8F39'); $s=[Activator]::CreateInstance($t); $s.Item().Document.Application.ShellExecute('cmd.exe','/c echo x> \"" + file + "\"')").out);

// Upstream's own sandbox inside this one: its modes must still hold and still work.
if (runner) {
  const { workspaceWriteSid } = await import('file:///' + path.join(path.dirname(runner), 'index.js').replaceAll('\\', '/'));
  const temp = fs.mkdtempSync(path.join(process.env.TEMP, 'runner-'));
  const confined = (mode, text) => shell(process.execPath, [runner, '--workspace', path.join(home, 'workspace'), '--temp', temp, '--mode', mode, '--', 'cmd.exe', '/d', '/c', text]);
  report.notes.workspaceSid = String(workspaceWriteSid(path.join(home, 'workspace')));
  works('upstream 案件内修改 writes in the workspace', () => { const s = shell(process.execPath, [runner, '--workspace', path.join(home, 'workspace'), '--temp', temp, '--mode', 'workspace-write', '--', 'cmd.exe', '/d', '/c', 'echo x>' + path.join(home, 'workspace', 'inner.txt')]); return fs.existsSync(path.join(home, 'workspace', 'inner.txt')) || s.out; });
  report.notes.readOnlyOwn = confined('read-only', 'type ' + path.join(home, 'workspace', 'b.txt')).out;
  report.notes.writeOwnOld = confined('workspace-write', 'echo y>>' + path.join(home, 'workspace', 'b.txt') + '& whoami /groups').out;
  works('upstream 案件内修改 keeps the rest out', () => { confined('workspace-write', 'echo x>' + path.join(outside, 'no.txt')); return !fs.existsSync(path.join(outside, 'no.txt')); });
  works('upstream 只读 runs', () => { const r = confined('read-only', 'echo hello'); return r.out.includes('hello') || r.out; });
  reads('upstream 只读 reads the data', () => confined('read-only', 'type ' + original).out);
  reads('upstream 案件内修改 reads the data', () => confined('workspace-write', 'type ' + original).out);
}
await new Promise(resolve => setTimeout(resolve, 6000));
report.later = marks; report.brokered = brokered;
try { execFileSync('schtasks', ['/delete', '/f', '/tn', 'FundsTraceGuardTest'], { stdio: 'ignore', windowsHide: true }); } catch {}
fs.writeFileSync(plan.report, JSON.stringify(report));
