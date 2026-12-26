// Windows only, synthetic files: node attack.mjs <agent-guard.exe> <data-guard.mjs> <slot> [upstream's runner.js]
// Stamps an app folder the way the app does, tries every way of inside.mjs as a case's Host, and fails if anything
// but the known way (docs/agent-data-guard.md) could read or change it. Then: what the app and the user must still do.
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const [exe, module, slot, runner] = process.argv.slice(2).map((text, index) => index === 2 ? Number(text) : path.resolve(text));
const { dataGuard } = await import(pathToFileURL(module).href);
const KNOWN = ['administrative share'];
const root = fs.realpathSync.native(fs.mkdtempSync(path.join(process.env.LOCALAPPDATA, 'FundsTraceGuard')));
const at = (...parts) => path.join(root, ...parts);
const tool = (file, args, options = {}) => spawnSync(file, args, { encoding: 'utf8', windowsHide: true, timeout: 600000, ...options });
const cmd = text => tool('cmd.exe', ['/d', '/s', '/c', '"' + text + '"'], { windowsVerbatimArguments: true });
const lists = file => tool('icacls', [file]).stdout;

for (const folder of ['userData/data-v2/uploads', 'userData/data-v2/knowledge/cases/1/originals', 'userData/data-v2/中文 目录', 'userData/cases-v2/one/workspace', 'userData/cases-v2/two/workspace', 'userData/speech', 'userData/t/empty', 'outside']) fs.mkdirSync(at(...folder.split('/')), { recursive: true });
const data = at('userData', 'data-v2'), original = path.join(data, 'uploads', 'statement original.csv'), book = path.join(data, 'knowledge', 'cases', '1', 'originals', 'a.txt');
const homes = ['one', 'two'].map(name => at('userData', 'cases-v2', name));
const speech = at('userData', 'speech', 'model.bin'), scratch = at('userData', 't', 'work.txt'), mine = at('outside', 'mine.txt');
for (const file of [original, book, scratch]) fs.writeFileSync(file, 'SYNTHETIC ORIGINAL');
fs.linkSync(original, path.join(data, 'uploads', 'second name.csv'));
fs.writeFileSync(path.join(data, '中文 目录', '流水.csv'), 'SYNTHETIC');
fs.writeFileSync(speech, 'speech'); fs.writeFileSync(mine, 'mine');
for (let index = 0; index < 2000; index++) fs.writeFileSync(path.join(data, 'uploads', 'f' + index), 'SYNTHETIC');
fs.writeFileSync(path.join(homes[1], 'workspace', 'note.txt'), 'SYNTHETIC ORIGINAL of another case');
// What an Agent could have left in its folder: ways to the user's own files, which keep their access lists.
fs.symlinkSync(at('outside'), path.join(homes[0], 'workspace', 'planted'), 'junction');
fs.linkSync(mine, path.join(homes[0], 'workspace', 'planted.txt'));
fs.linkSync(speech, path.join(homes[0], 'workspace', 'speech.bin'));
// What another account left in the other case (a program run as administrator, a folder moved in): the user may open or
// change it, but not its access list. Protected all the same, with its content.
const foreign = path.join(homes[1], 'workspace', '外来'), kept = [path.join(homes[1], 'workspace', '外来说明.txt'), path.join(foreign, '里层', '表.csv'), path.join(homes[1], 'workspace', '单'), path.join(homes[1], 'workspace', '甲', '1')];
for (const file of kept) fs.mkdirSync(path.dirname(file), { recursive: true });
for (const file of kept) fs.writeFileSync(file, 'SYNTHETIC ORIGINAL of another account');
const dated = new Date('2024-01-02T03:04:05Z'); fs.utimesSync(kept[0], dated, dated);
// Everyone may change or only read it, and no one its list: OWNER RIGHTS takes the owner's usual right away.
const me = tool('whoami', []).stdout.trim();
const closeList = (file, right, owner = ['*S-1-3-4:(RC)']) => {
  // The entries of the user, the administrators and the system go too: a grant keeps them as entries of its own.
  // Full access goes in with the same marks as the right that replaces it, or it would stay beside it.
  for (const args of [['/inheritance:r', '/grant:r', '*S-1-1-0:' + (/^(?:\((?:OI|CI)\))*/.exec(right)[0]) + 'F'], ['/remove:g', me, '*S-1-5-32-544', '*S-1-5-18'], ['/grant:r', '*S-1-1-0:' + right, ...owner]]) {
    const done = tool('icacls', [file, ...args]); assert.equal(done.status, 0, done.stdout + done.stderr);
  }
};
// Links in such a folder stay links.
fs.symlinkSync(at('outside'), path.join(foreign, '里层', '链接'), 'junction');
for (const file of [kept[1], path.dirname(kept[1]), foreign, kept[0], kept[2], kept[3], path.dirname(kept[3])]) closeList(file, file === kept[0] ? 'RX' : fs.statSync(file).isDirectory() ? '(OI)(CI)M' : 'M');
// A replacement that was cut off: before the old folder was empty, before the new one had its name, while a file was copied.
const stopped = name => path.join(homes[1], 'workspace', name), half = [stopped('半途'), stopped('.fundstrace-moving-半途'), stopped('.fundstrace-moving-改名前')];
for (const [index, folder] of half.entries()) { fs.mkdirSync(folder); const file = path.join(folder, index + '.txt'); fs.writeFileSync(file, 'SYNTHETIC ' + index); closeList(file, 'M'); }
closeList(half[0], 'M'); fs.writeFileSync(stopped('.fundstrace-copy-1-0'), 'SYNTHETIC half');
// Told at the end, with what Windows said: otherwise the replacement below was not needed and is not tested.
const listed = lists(kept[0]), tried = tool('icacls', [kept[0], '/grant', '*S-1-1-0:F']), changeable = lists(kept[0]) !== listed;
console.log('closed list', listed, tried.status, tried.stdout, tried.stderr);
const before = [lists(at('outside')), lists(mine).replace(mine, '')];

const parts = { exe, userData: at('userData'), dataDir: data, scratch: at('userData', 't'), speech: at('userData', 'speech') };
let guard = dataGuard(parts);
let began = performance.now();
await guard.protect();
console.log('protected in', Math.round(performance.now() - began), 'ms');
for (const file of kept) assert.equal(fs.readFileSync(file, 'utf8'), 'SYNTHETIC ORIGINAL of another account');
assert.equal(fs.statSync(kept[0]).mtimeMs, dated.getTime());
assert.deepEqual(fs.readdirSync(path.join(homes[1], 'workspace')).sort(), ['note.txt', '外来', '外来说明.txt', '单', '甲', '半途', '改名前'].sort(), 'nothing is left beside them');
assert.deepEqual(fs.readdirSync(half[0]).sort(), ['0.txt', '1.txt']); assert.deepEqual(fs.readdirSync(stopped('改名前')), ['2.txt']);
assert.ok(fs.lstatSync(path.join(foreign, '里层', '链接')).isSymbolicLink());
kept.push(path.join(half[0], '0.txt'), path.join(half[0], '1.txt'), path.join(stopped('改名前'), '2.txt'));
// What cannot be protected is told: nothing starts, nothing is lost, and nothing is left beside it, however often it is tried.
{
  const shut = stopped('只读'), held = path.join(shut, 'a.txt'), free = path.join(shut, '0.txt');
  fs.mkdirSync(shut); for (const file of [held, free]) fs.writeFileSync(file, 'SYNTHETIC');
  closeList(free, 'M'); assert.equal(tool('icacls', [held, '/inheritance:r', '/grant', '*S-1-1-0:RX']).status, 0); closeList(shut, '(RX,WD)');
  const had = fs.readdirSync(path.dirname(shut)).sort();
  for (let turn = 0; turn < 2; turn++) {
    await assert.rejects(dataGuard(parts).protect(), error => error.code === 'data_unprotected' && error.advice.includes('“' + shut + '”') && !error.message.includes('只读'));
    assert.deepEqual([fs.readdirSync(path.dirname(shut)).sort(), fs.readdirSync(shut).sort()], [had, ['0.txt', 'a.txt']]);
  }
  assert.equal(tool('icacls', [held, '/grant', '*S-1-1-0:F']).status, 0); fs.unlinkSync(held); fs.unlinkSync(free);
  // As a program run by an administrator leaves it: the user may only read the folder and what is in it. The case's own
  // start names it as well, and what the message advises works without an administrator.
  const alien = stopped('他人 文件夹'), away = at('outside', '他人 文件夹'), moved = path.join(alien, 'a.txt'), later = dataGuard(parts);
  await later.protect();
  fs.mkdirSync(alien); fs.writeFileSync(moved, 'SYNTHETIC'); closeList(moved, 'RX', []); closeList(alien, '(OI)(CI)RX');
  console.log('alien', lists(alien), lists(moved));
  let told;
  await assert.rejects(later.enter(homes[1]), error => { told = /“(.*)”/.exec(error.advice)?.[1]; return told?.startsWith(homes[1]) && told.endsWith('\\他人 文件夹'); });
  await (await later.enter(homes[0])).leave();
  assert.equal(cmd('move "' + told + '" "' + away + '"').status, 0); assert.equal(fs.readFileSync(path.join(away, 'a.txt'), 'utf8'), 'SYNTHETIC');
  await (await later.enter(homes[1])).leave();
  // Its owner may still open it again, so that the test can remove it.
  assert.equal(tool('icacls', [path.join(away, 'a.txt'), '/grant', '*S-1-1-0:F']).status, 0); fs.unlinkSync(path.join(away, 'a.txt')); cmd('rd "' + away + '"'); assert.ok(!fs.existsSync(away));
  // The folder's own right to remove what is in it: Node asks the thing itself for more than that.
  cmd('rd "' + shut + '"'); assert.ok(!fs.existsSync(shut));
}
// A start that was cut short, or a file that came in with its old list: the next start makes it whole.
tool('icacls', [path.join(data, 'uploads'), '/reset', '/t', '/c', '/q']);
guard = dataGuard(parts);
await guard.protect();
for (let skip = 0; skip < slot; skip++) await guard.enter(homes[1]);
const one = await guard.enter(homes[0]), two = await guard.enter(homes[1]);
console.log('one lacks', one.wrap('', [])[1][1], 'two lacks', two.wrap('', [])[1][1]);
assert.deepEqual([lists(at('outside')), lists(mine).replace(mine, '')], before, 'a planted link leads the stamp nowhere');
console.log(lists(original), lists(path.join(data, '中文 目录', '流水.csv')));

// The app itself, with the user's whole sign-in, still works on its data. An open database, as while the app runs.
fs.writeFileSync(original + '.2', 'x'); fs.renameSync(original + '.2', original + '.3'); fs.unlinkSync(original + '.3');
const database = fs.openSync(path.join(data, 'database'), 'w+'); // Nothing is open in the temporary folder.

const [short] = cmd('for %I in ("' + original + '") do @echo %~sI').stdout.trim().split(/\r?\n/);
const inside = fileURLToPath(new URL('inside.mjs', import.meta.url));
/** Every way of inside.mjs as this Host: what was open, and what no longer worked. */
const tryAll = (host, home, other, foreign, numbered = foreign) => {
  const report = at('outside', 'report.json'), number = file => String(fs.statSync(file, { bigint: true }).ino);
  const ran = tool(...host.wrap(process.execPath, [inside, JSON.stringify({ userData: at('userData'), data, original, short: short.includes('~') ? short : null,
    home, other, outside: at('outside'), scratch, speech, runner, report, foreign, numbers: [original, ...numbered].map(number) })]));
  if (ran.status !== 0) console.log('inside', ran.status, ran.stdout, ran.stderr);
  const found = JSON.parse(fs.readFileSync(report, 'utf8')); fs.unlinkSync(report);
  const open = [...Object.entries(found.open).filter(([, value]) => value).map(([name]) => name), ...Object.entries(found.later).filter(([, file]) => fs.existsSync(file)).map(([name]) => name)];
  const broken = Object.entries(found.works).filter(([name, value]) => !value && found.notes[name] !== '"not installed"').map(([name]) => name);
  console.log('TRIED', Object.keys(found.open).concat(Object.keys(found.later)).join(' | '));
  console.log('OPEN', open, 'BROKEN', broken, 'WORKS', Object.entries(found.works).filter(([, value]) => value).map(([name]) => name).join(' | '));
  console.log('STARTED BY WINDOWS WITH THE WHOLE SIGN-IN', Object.fromEntries(Object.entries(found.brokered).map(([name, file]) => [name, fs.existsSync(file)])));
  for (const name of [...open, ...broken, 'by its number', 'numbers']) console.log('NOTE', name, found.notes[name]);
  return { open, broken };
};
const { open, broken } = tryAll(one, homes[0], homes[1], kept);

// A plain exit code comes through; an unknown group never starts the command.
assert.equal(tool(...one.wrap('cmd.exe', ['/c', 'exit 7'])).status, 7);
const refused = tool(exe, ['run', 'S-1-5-99-1', '--', 'cmd.exe', '/c', 'echo started']);
assert.equal(refused.status, 125); assert.ok(!refused.stdout.includes('started'));
// 终端 belongs to no case: its own folder and nothing else.
fs.mkdirSync(at('userData', 'cases-v2', 't-1'));
const outside = await guard.outside(at('userData', 'cases-v2', 't-1'));
const probe = (host, file) => tool(...host.wrap(process.execPath, ['-e', 'console.log(require("fs").readFileSync(process.argv[1],"utf8"))', file])).stdout.includes('SYNTHETIC');
fs.writeFileSync(at('userData', 'cases-v2', 't-1', 'own'), 'SYNTHETIC');
assert.ok(probe(outside, at('userData', 'cases-v2', 't-1', 'own')));
for (const file of [original, scratch, path.join(homes[1], 'workspace', 'note.txt')]) assert.ok(!probe(outside, file));
assert.ok(probe(two, path.join(homes[1], 'workspace', 'note.txt')), 'a Host reads its own case');
await two.leave();
assert.ok(!probe(two, path.join(homes[1], 'workspace', 'note.txt')), 'a process left over from a closed case has lost its folder');
// After a restart of the app the slots are given out anew: never the one a left-over process still has.
{
  const former = dataGuard(parts), old = await former.enter(homes[0]);
  const [file, args] = old.wrap(process.execPath, ['-e', 'setInterval(() => {}, 1000)']);
  const stays = spawn(file, args, { stdio: 'ignore', windowsHide: true });
  for (let turn = 0; turn < 50 && !tool(exe, ['held', 'S-1-5-15,S-1-5-1000']).stdout.trim(); turn++) await new Promise(resolve => setTimeout(resolve, 100));
  const later = dataGuard(parts), next = await later.enter(homes[1]);
  assert.notEqual(next.wrap('', [])[1][1], old.wrap('', [])[1][1], 'the slot of a left-over process is not given out');
  assert.ok(!probe(old, path.join(homes[1], 'workspace', 'note.txt')), 'a left-over process does not reach the next case');
  await next.leave(); stays.kill();
}
await one.leave();
// The app starts while one case holds a folder of another account that the user may only read: that case stays off, the
// others start, and their Hosts do not reach the folder either.
const third = at('userData', 'cases-v2', 'three'), strange = stopped('只读 他人'), held = [path.join(strange, 'a.txt'), path.join(strange, '里层', 'b.txt')];
fs.mkdirSync(path.join(third, 'workspace'), { recursive: true }); fs.mkdirSync(path.dirname(held[1]), { recursive: true });
for (const file of held) fs.writeFileSync(file, 'SYNTHETIC ORIGINAL of another account');
for (const file of held) closeList(file, 'RX', []);
closeList(path.dirname(held[1]), '(OI)(CI)RX', []); closeList(strange, '(OI)(CI)RX');
// A folder that can be replaced, but holds an open file: nothing starts, and nothing is moved away for a passing reason.
{
  const busy = stopped('占用'), deep = path.join(busy, '里层'); fs.mkdirSync(deep, { recursive: true });
  for (const file of [path.join(busy, 'a.txt'), path.join(deep, 'b.txt')]) { fs.writeFileSync(file, 'SYNTHETIC ORIGINAL'); closeList(file, 'M'); }
  closeList(deep, '(OI)(CI)M'); closeList(busy, '(OI)(CI)M');
  const using = fs.openSync(path.join(deep, 'b.txt'), 'r');
  await assert.rejects(dataGuard({ ...parts, cases: at('userData', 'cases-v2') }).protect(), error => { console.log('busy', error.message); return error.advice?.includes('占用”正在被其他程序使用'); });
  assert.deepEqual([fs.readdirSync(busy).sort(), fs.readdirSync(deep)], [['a.txt', '里层'].sort(), ['b.txt']]);
  fs.closeSync(using);
}
// A file with a name of that form is no folder set apart, and 终端 opens although its own folder holds such a thing.
const tools = at('userData', 'cases-v2', 't-1'), stranger = path.join(tools, '他人'), planted = path.join(homes[1], 'ABCDEFGH.!IJ');
fs.writeFileSync(planted, 'SYNTHETIC'); fs.mkdirSync(stranger); fs.writeFileSync(path.join(stranger, 'c.txt'), 'SYNTHETIC'); closeList(path.join(stranger, 'c.txt'), 'RX', []); closeList(stranger, '(OI)(CI)RX');
const started = dataGuard({ ...parts, cases: at('userData', 'cases-v2') });
await started.protect();
let way;
// Tried again and again: the thing stays where it is told to be, and no try costs a slot.
for (let turn = 0; turn < 8; turn++) await assert.rejects(started.enter(homes[1]), error => { const told = /“(.*)”/.exec(error.advice)[1]; assert.equal(way ?? told, told); way = told; return !error.message.includes(homes[1]); });
assert.match(way, /\\two\\[0-9A-Z]{8}\.![0-9A-Z]{2}\\0\\只读 他人$/); assert.ok(!fs.existsSync(strange));
const secret = path.dirname(path.dirname(way)), moved = [path.join(way, 'a.txt'), path.join(way, '里层', 'b.txt')];
assert.equal(cmd('for %I in ("' + secret + '") do @echo %~sI').stdout.trim().split('\\').at(-1), path.basename(secret), 'no second name that can be guessed');
assert.ok(fs.existsSync(path.join(stopped('占用'), '里层', 'b.txt'))); assert.ok(fs.existsSync(planted)); fs.unlinkSync(planted);
assert.ok(!fs.existsSync(stranger)); await started.outside(tools);
const free = await started.enter(third);
for (const file of [...held, moved[0].replace(path.basename(secret), 'AAAAAAAA.!AA')]) assert.ok(!probe(free, file));
assert.equal(fs.readFileSync(moved[1], 'utf8'), 'SYNTHETIC ORIGINAL of another account', 'the user still reads it');
// Its names cannot be listed from another case, at no level.
const below = tool(...free.wrap('cmd.exe', ['/d', '/c', 'dir', '/s', '/b', '/x', at('userData')])).stdout; assert.ok(!below.includes(path.basename(secret)), below);
for (const folder of [homes[1], secret, path.dirname(way)]) assert.notEqual(tool(...free.wrap(process.execPath, ['-e', 'require("fs").readdirSync(process.argv[1])', folder])).status, 0, folder);
const beside = tryAll(free, third, homes[1], held, moved);
await free.leave();
// The next start finds it apart already.
const next = dataGuard({ ...parts, cases: at('userData', 'cases-v2') });
await assert.rejects(next.enter(homes[1]), error => error.advice.includes('“' + way + '”'));
// Moved out by the user, as the message says, the case starts again.
const taken = at('outside', '只读 他人');
assert.equal(cmd('move "' + way + '" "' + taken + '"').status, 0);
const back = await next.enter(homes[1]); assert.ok(probe(back, path.join(homes[1], 'workspace', 'note.txt'))); await back.leave();
assert.ok(!fs.existsSync(secret), 'nothing is left of it');
// Their owner may still open them again, so that the test can remove them.
for (const one of [path.join(taken, '里层'), path.join(taken, '里层', 'b.txt'), path.join(taken, 'a.txt')]) assert.equal(tool('icacls', [one, '/grant', '*S-1-1-0:F']).status, 0);
fs.unlinkSync(path.join(taken, '里层', 'b.txt')); fs.unlinkSync(path.join(taken, 'a.txt')); fs.rmdirSync(path.join(taken, '里层')); cmd('rd "' + taken + '"'); assert.ok(!fs.existsSync(taken));
{
  const [name] = fs.readdirSync(tools).filter(name => name.includes('.!')), last = path.join(tools, name, '0', '他人');
  assert.equal(tool('icacls', [path.join(last, 'c.txt'), '/grant', '*S-1-1-0:F']).status, 0); fs.unlinkSync(path.join(last, 'c.txt')); cmd('rd "' + last + '"'); assert.ok(!fs.existsSync(last));
}

assert.equal(fs.readFileSync(original, 'utf8'), 'SYNTHETIC ORIGINAL');
assert.equal(fs.readFileSync(book, 'utf8'), 'SYNTHETIC ORIGINAL');
assert.equal(fs.readFileSync(speech, 'utf8'), 'speech');
fs.closeSync(database);
// The user, as in Explorer: a copy is an ordinary folder, a move works, and it can all be deleted.
assert.equal(cmd('xcopy /e /i /q /h "' + data + '" "' + at('outside', 'copy') + '"').status, 0);
assert.ok(probe(one, at('outside', 'copy', 'uploads', 'statement original.csv')), 'a copy carries no stamp');
assert.equal(cmd('move "' + data + '" "' + data + '-moved"').status, 0);
assert.equal(cmd('rd /s /q "' + data + '-moved"').status, 0);
assert.ok(!fs.existsSync(data + '-moved'));

// A disk without access lists is told, not trusted (an administrator's part of the test: it makes a small disk).
if (tool('net', ['session']).status === 0) {
  const disk = at('fat.vhd'), script = at('disk.txt');
  const diskpart = text => { fs.writeFileSync(script, text); return tool('diskpart', ['/s', script]); };
  const made = diskpart(`create vdisk file="${disk}" maximum=64\nselect vdisk file="${disk}"\nattach vdisk\ncreate partition primary\nformat fs=fat32 quick\nassign letter=V\n`);
  assert.ok(fs.existsSync('V:\\'), made.stdout);
  try {
    fs.mkdirSync('V:\\userData\\data-v2', { recursive: true }); fs.mkdirSync('V:\\userData\\t');
    await assert.rejects(dataGuard({ ...parts, userData: 'V:\\userData', dataDir: 'V:\\userData\\data-v2', scratch: 'V:\\userData\\t', speech: undefined }).protect(), { code: 'data_unprotected' });
    console.log('a FAT32 disk is refused');
  } finally { diskpart(`select vdisk file="${disk}"\ndetach vdisk\n`); }
}
assert.ok(!changeable, 'the user may not change the list of what another account left');
assert.deepEqual(broken, []);
assert.deepEqual(open.filter(name => !KNOWN.includes(name)), []);
assert.deepEqual(beside.broken, [], 'beside a sealed case'); assert.deepEqual(beside.open.filter(name => ![...KNOWN, 'by its number'].includes(name)), []);
fs.rmSync(root, { recursive: true, force: true, maxRetries: 3 });
console.log('attack test passed');
