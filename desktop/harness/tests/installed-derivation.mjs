// A large synthetic case as an older version leaves it, opened by the installed application of the disposable runner.

import { execFile, spawn } from 'node:child_process';
import { promises as fs } from 'node:fs';
import { promisify } from 'node:util';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import zlib from 'node:zlib';

// Books of one person's accounts:
// every fifth event is a transfer between two of them, which both books state; every third book is exported a second
// time under its card number. Returns the files, and the events, each of which is one payment.
export function booksOf(rows, books) {
  const two = value => String(value).padStart(2, '0'), account = book => '62300000000001' + two(book), card = book => '62220000111100' + two(book);
  const head = '交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号,币种,摘要';
  const again = '交易时间,本方卡号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号,币种';
  const lines = Array.from({ length: books }, () => [head]), copies = Array.from({ length: books }, () => [again]);
  const balance = Array.from({ length: books }, () => 5000000000n), start = Date.UTC(2024, 0, 2, 8, 0, 0);
  const cents = value => value / 100n + '.' + two(Number(value % 100n));
  let stated = 0, events = 0, inside = 0;
  const post = (book, at, other, name, out, amount) => {
    balance[book] += out ? -amount : amount;
    const time = new Date(at).toISOString().replace('T', ' ').slice(0, 19), serial = 'SYN' + two(book) + String(lines[book].length).padStart(8, '0');
    const facts = [other, name, out ? '借' : '贷', cents(amount), cents(balance[book]), serial, 'CNY'].join(',');
    lines[book].push([time, account(book), '合成甲', facts, inside && other.startsWith('623000000000') ? '本人转账' : '合成往来'].join(','));
    stated++;
    if (book % 3 === 0) { copies[book].push([time, card(book), '合成甲', facts].join(',')); stated++; }
  };
  while (stated < rows) {
    const i = events++, book = i % books, at = start + i * 37000, amount = BigInt(1000 + (i * 7919) % 900001);
    if (i % 5 === 0) {
      const other = (book + 1 + (i / 5) % (books - 1)) % books;
      inside++;
      post(book, at, account(other), '合成甲', true, amount);
      post(other, at + 2000, account(book), '合成甲', false, amount);
    } else {
      const peer = (i * 31) % 5000;
      post(book, at, '6217000000' + String(peer).padStart(6, '0'), '合成对方' + String(peer).padStart(4, '0'), i % 2 === 0, amount);
    }
  }
  const files = lines.map((text, book) => ({ name: 'SYN-BOOK-' + two(book) + '.csv', text: text.join('\n') + '\n', rows: text.length - 1 }));
  copies.forEach((text, book) => { if (text.length > 1) files.push({ name: 'SYN-CARD-' + two(book) + '.csv', text: text.join('\n') + '\n', rows: text.length - 1 }); });
  return { files, events, inside, rows: stated };
}

export function zipOf(files) {
  const parts = [], listed = [];
  let at = 0;
  for (const { name, text } of files) {
    const plain = Buffer.from(text), packed = zlib.deflateRawSync(plain, { level: 1 }), title = Buffer.from(name), facts = Buffer.alloc(26);
    facts.writeUInt16LE(20, 0); facts.writeUInt16LE(8, 4); facts.writeUInt16LE(0x5a21, 8); // deflate, 2025-01-01
    facts.writeUInt32LE(zlib.crc32(plain), 10); facts.writeUInt32LE(packed.length, 14); facts.writeUInt32LE(plain.length, 18);
    facts.writeUInt16LE(title.length, 22);
    const place = Buffer.alloc(14);
    place.writeUInt32LE(at, 10);
    parts.push(Buffer.from('PK\x03\x04'), facts, title, packed);
    listed.push(Buffer.from('PK\x01\x02'), Buffer.from([20, 0]), facts, place, title);
    at += 30 + title.length + packed.length;
  }
  const directory = Buffer.concat(listed), end = Buffer.alloc(18);
  end.writeUInt16LE(files.length, 4); end.writeUInt16LE(files.length, 6);
  end.writeUInt32LE(directory.length, 8); end.writeUInt32LE(at, 12);
  return Buffer.concat([...parts, directory, Buffer.from('PK\x05\x06'), end]);
}

// From this many rows on the application takes its way for large cases (upgrade_reread.large_write: 5 KiB for each row
// against 2 GiB), in which a page's reads could wait for the derivation. A smaller case proves nothing about it.
const LEAST = Math.ceil(2 * 2 ** 30 / 5120);
export function oldRowsAsked(value = '0') {
  if (!/^(0|[1-9]\d*)$/.test(value) || Number(value) && (Number(value) < LEAST || Number(value) > 2000000))
    throw Error('The number of rows of the old case must be 0, or from ' + LEAST + ' to 2000000');
  return Number(value);
}

// One line a second. Milliseconds; MiB of free memory, free commit, page file in use; of the backend the private bytes,
// the most private bytes and the most memory since its start, and its processor seconds; the model servers alive.
const WATCH = `$ErrorActionPreference='SilentlyContinue'
while($true){ $m=Get-CimInstance Win32_OperatingSystem -Property FreePhysicalMemory,FreeVirtualMemory
 $f=(Get-CimInstance Win32_PageFileUsage | Measure-Object CurrentUsage -Sum).Sum
 $b=Get-Process funds-trace-backend | Sort-Object PrivateMemorySize64 | Select-Object -Last 1
 $s=@(Get-Process funds-trace-llama-server)
 [Console]::Out.WriteLine(('{0},{1},{2},{3},{4},{5},{6},{7},{8}' -f [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(),[int]($m.FreePhysicalMemory/1KB),[int]($m.FreeVirtualMemory/1KB),[int]$f,[int]($b.PrivateMemorySize64/1MB),[int]($b.PeakPagedMemorySize64/1MB),[int]($b.PeakWorkingSet64/1MB),[int]$b.CPU,$s.Count))
 Start-Sleep -Milliseconds 700 }`;
const NAMES = ['at', 'free', 'commit', 'pageFile', 'backend', 'mostPrivate', 'mostMemory', 'processor', 'servers'];
export function samplesOf(text) {
  return text.split(/\r?\n/).filter(line => /^\d+(,\d+){8}$/.test(line))
    .map(line => Object.fromEntries(line.split(',').map((value, index) => [NAMES[index], Number(value)])));
}

export function summaryOf(samples, { name, from, to }) {
  const seen = samples.filter(sample => sample.at >= from && sample.at <= to), all = key => seen.map(sample => sample[key]);
  const most = key => seen.length ? Math.max(...all(key)) : null, least = key => seen.length ? Math.min(...all(key)) : null;
  return { name, seconds: Math.round((to - from) / 1000), samples: seen.length, leastFreeMiB: least('free'), leastCommitMiB: least('commit'),
    mostPageFileMiB: most('pageFile'), mostPrivateMiB: most('mostPrivate'), mostMemoryMiB: most('mostMemory'),
    samplesWithServers: seen.filter(sample => sample.servers).length };
}

// Whether the backend used next to no processor time over the last ``seconds``.
export function idle(samples, seconds, now) {
  const seen = samples.filter(sample => sample.at >= now - seconds * 1000);
  return seen.length > 1 && samples[0].at < now - seconds * 1000 && seen.at(-1).processor - seen[0].processor <= seconds / 20;
}

// Runs in the page. What a user opens while the case is derived, each asked again a minute after its answer. At most
// five wait at once, as the browser has six connections to the application and its own page needs one. An answer is
// [milliseconds, status or error, whether it says that the case waits]; the figures keep the first count they gave.
export function askReads(target, urls, pause) {
  const said = target.ftReads = { over: false, reads: Object.fromEntries(Object.keys(urls).map(name => [name, { answers: [], since: null }])) };
  const names = Object.keys(urls), last = names.slice(4), ask = async name => {
    const read = said.reads[name], from = read.since = Date.now();
    const reply = await fetch(urls[name]);
    const body = await reply.text();
    if (name === 'figures' && reply.status === 200) read.flows ??= JSON.parse(body).flows;
    read.answers.push([Date.now() - from, reply.status, reply.status === 409 && (reply.headers.get('X-FundsTrace-Case') === 'waits' || body.includes('"case_waits"'))]);
    read.since = null;
  };
  const again = async group => {
    while (!said.over) {
      for (const name of group) if (!said.over) await ask(name).catch(error => { said.reads[name].answers.push([Date.now() - said.reads[name].since, String(error).slice(0, 80), false]); said.reads[name].since = null; });
      await new Promise(resolve => setTimeout(resolve, pause));
    }
  };
  for (const name of names.slice(0, 4)) again([name]);
  if (last.length) again(last);
}

// {name: seconds of the first and the longest answer, how many, how many said that the case waits, how many were no
// answer, and how long one still waits}.
export function readsOf(reads, now) {
  const seconds = value => Math.round(value / 100) / 10;
  return Object.fromEntries(Object.entries(reads).map(([name, { answers, since }]) => [name, {
    answers: answers.length, first: answers.length ? seconds(answers[0][0]) : null,
    longest: answers.length ? seconds(Math.max(...answers.map(([time]) => time))) : null,
    failed: answers.filter(([, status, waits]) => status !== 200 && !waits).length,
    caseWaits: answers.filter(([, , waits]) => waits).length, waiting: since === null ? null : seconds(now - since) }]));
}

export const differing = (one, other) => [...new Set([...Object.keys(one), ...Object.keys(other)])].sort()
  .filter(table => JSON.stringify(one[table]) !== JSON.stringify(other[table]));

// What is wrong, as codes; empty when the case came through the update as it has to.
export function verdictOf({ job, rows, waited, cutWaiting, cutMarks, cutTables, marks, before, after, tables, figures, line, demand, reads, reason, rest, writes, shown }) {
  const wrong = [];
  if (job.stage !== 'done' || job.ok !== rows) wrong.push('import');
  if (!waited) wrong.push('the_case_did_not_wait');
  if (!cutWaiting) wrong.push('closed_too_late');
  if (Object.values(cutMarks).some(mark => mark !== 'earlier')) wrong.push('closed_but_marked_as_derived');
  if (cutTables.length) wrong.push('closed_and_changed:' + cutTables.join('+'));
  if (differing(marks, after).length) wrong.push('not_derived');
  if (tables.length) wrong.push('tables_differ:' + tables.join('+'));
  if (JSON.stringify(before) !== JSON.stringify(figures)) wrong.push('figures_differ');
  if (!line.samples) wrong.push('not_measured');
  if (line.samplesWithServers) wrong.push('models_during_derivation');
  if (reason) wrong.push('derivation_' + reason);
  const names = test => Object.entries(reads).filter(([, read]) => test(read)).map(([name]) => name).join('+');
  const late = names(read => Math.max(read.longest ?? 0, read.waiting ?? 0) > READ_LIMIT), bad = names(read => read.failed || !read.answers && read.waiting === null);
  if (late) wrong.push('reads_waited:' + late);
  if (bad) wrong.push('reads_without_answer:' + bad);
  // These come from memory or beside the derivation; any other read of the case may say that it waits.
  const refused = names(read => read.caseWaits).split('+').filter(name => SHOWN.includes(name)).join('+');
  if (refused) wrong.push('reads_refused:' + refused);
  if (Object.values(rest).some(read => read.failed || read.caseWaits || !read.answers)) wrong.push('reads_at_rest');
  const slow = writes.filter(write => write.status !== 200 || write.seconds > WRITE_LIMIT).map(write => write.name).join('+');
  if (slow || !writes.length) wrong.push('writes:' + slow);
  if (shown.earlier === figures.flows || shown.earlier === null) wrong.push('earlier_figures_not_seen');
  if (!shown.before) wrong.push('page_without_earlier_figures');
  if (!shown.after) wrong.push('page_without_new_figures');
  if (!demand) wrong.push('no_question_asked_for_the_models');
  return wrong;
}

const CASE = '/api/v1/cases/1', CUT = 300000;
// Seconds a page may wait for one of its reads while the case is derived.
const READ_LIMIT = 30, WRITE_LIMIT = 10;
const SHOWN = ['figures', 'transactions', 'counts', 'canvases', 'sources'];
export async function oldCase({ rows, python, start, stop, hold, evaluate, until, phase }) {
  let text = '';
  const samples = () => samplesOf(text), lines = [];
  const say = (name, value) => console.log('FTQA old case', name, JSON.stringify(value));
  const measured = (name, from, to = Date.now()) => { const line = summaryOf(samples(), { name, from, to }); say('measured', line); lines.push(line); return line; };
  const database = path.join(process.env.APPDATA, 'FundsTrace', 'data-v2', 'fund.duckdb');
  const tool = async task => JSON.parse((await promisify(execFile)(python, [fileURLToPath(new URL('installed-derivation-case.py', import.meta.url)), task, database, '1'],
    { windowsHide: true, maxBuffer: 2 ** 24 })).stdout);
  // Long requests run in the page and are asked for: one evaluation may take 30 seconds only.
  const inPage = async (code, limit) => {
    await evaluate(`window.ftOld=null;(async()=>{try{window.ftOld={value:await (async()=>{${code}})()}}catch(e){window.ftOld={error:String(e).slice(0,200)}}})();true`);
    const found = await until(() => evaluate('window.ftOld'), limit);
    if (found.error) { say('page', found.error); throw Error('page'); }
    return found.value;
  };
  const figures = () => inPage(`const j=await (await fetch('${CASE}/stats')).json();
    return {flows:j.flows,batches:j.batches,amount_total:j.amount_total,funds:j.funds}`, 1800000);
  // Asked alone, so that no figure has to be read for it: "pending" while the case waits, null once it is derived.
  const waiting = () => evaluate(`(async()=>(await (await fetch('/api/graph/ledgers-unread?case_id=1')).json()).ledgers_unread)()`);
  const settled = async limit => {
    let reason;
    await until(async () => { await delay(2000); reason = await waiting(); return reason !== 'pending'; }, limit);
    return reason;
  };
  const readsNow = async over => readsOf(await evaluate(`(()=>{if(${over})window.ftReads.over=true;return window.ftReads.reads})()`), Date.now());
  // The count of transactions the application's own page holds, whether or not it is laid out.
  const pageShows = flows => evaluate(`(document.querySelector('#statLine')?.textContent||'').replaceAll(',','').match(/\\d+/g)?.includes('${flows}')||false`);
  const pageWill = (flows, limit) => until(() => pageShows(flows), limit).then(() => true, () => false);
  const resting = limit => until(() => idle(samples(), 60, Date.now()), limit);
  const open = async name => {
    const from = Date.now(), { answered } = await start(), reason = await waiting();
    say('opened', { name, windowAfterSeconds: Math.round((answered - from) / 1000), answeredAfterSeconds: Math.round((Date.now() - from) / 1000), reason });
    return { from, answering: Date.now(), waits: reason === 'pending' };
  };
  const close = async name => { const from = Date.now(); await stop(); say('closed', { name, seconds: Math.round((Date.now() - from) / 1000) }); };
  const watch = spawn('pwsh', ['-NoProfile', '-NonInteractive', '-Command', WATCH], { stdio: ['ignore', 'pipe', 'ignore'] });
  watch.stdout.setEncoding('utf8').on('data', chunk => { text += chunk; });
  try {
    phase('old case: make ' + rows + ' rows');
    const made = booksOf(rows, 12), file = path.join(process.env.RUNNER_TEMP, 'SYN-BOOKS.zip');
    await fs.writeFile(file, zipOf(made.files), { flag: 'wx' });
    say('made', { rows: made.rows, events: made.events, inside: made.inside, files: made.files.map(({ name, rows }) => [name, rows]), bytes: (await fs.stat(file)).size });
    made.files.length = 0;
    phase('old case: read');
    let from = Date.now();
    await hold(file);
    const view = await inPage(`const f=new FormData();f.append('file',window.ftFile.files[0]);const r=await fetch('${CASE}/imports/preview',{method:'POST',body:f});
      if(!r.ok)return {http:r.status};const v=await r.json();window.ftView=v;return {http:r.status,id:v.import_id,questions:v.column_questions}`, 7200000);
    measured('reading', from);
    say('preview', view);
    if (view.http !== 200) throw Error('old case preview');
    phase('old case: write');
    from = Date.now();
    const accepted = await inPage(`const v=window.ftView;return (await fetch('${CASE}/imports/'+v.import_id+'/commit',{method:'POST',headers:{'content-type':'application/json'},
      body:JSON.stringify({mode:v.mode,mapping:v.mapping,mark_accounts:[],ready_revision:(v.ready_evidence||v.layout_review).revision})})).status`, 600000);
    if (accepted !== 200) { say('commit', accepted); throw Error('old case commit'); }
    const job = await until(async () => {
      await delay(3000);
      const row = await evaluate(`(async()=>{const j=await (await fetch('${CASE}/imports/'+window.ftView.import_id)).json();return {stage:j.stage,ok:j.result?.ok}})()`);
      return ['done', 'error'].includes(row.stage) && row;
    }, 14400000);
    measured('writing', from);
    say('import', job);
    if (job.stage !== 'done') throw Error('old case import');
    await settled(3600000);
    await close('after the import');

    phase('old case: the look for number cells at the first start');
    await open('present version');
    await settled(3600000);
    await resting(3600000);
    const before = await figures();
    const flow = await inPage(`return (await (await fetch('${CASE}/flows?page_size=1')).json()).items[0].id`, 1800000);
    const urls = { figures: CASE + '/stats', transactions: CASE + '/flows?page_size=50', counts: '/api/v1/cases', canvases: '/api/canvases?case_id=1',
      account: '/api/accounts/6230000000000101/profile?case_id=1', sources: CASE + '/flows/' + flow + '/sources', records: CASE + '/imports/' + view.id + '/records' };
    const asking = pause => evaluate(`(${askReads.toString()})(window,${JSON.stringify(urls)},${pause});true`);
    await asking(600000);
    await until(async () => Object.values(await readsNow(false)).every(read => read.answers), 3600000);
    const rest = await readsNow(true);
    say('reads at rest', rest);
    say('figures', before);
    await close('present version');
    const marks = await tool('marks'), tables = await tool('digest');
    if (marks['same_side_state.numbers_version'] === '') throw Error('the number cells were not looked for');
    say('marks', marks);

    phase('old case: open it as an earlier version left it, and close it in the middle');
    say('marks', await tool('age'));
    const aged = await tool('digest');
    let opened = await open('old, closed in the middle');
    const waited = opened.waits;
    await delay(60000);
    // A table of another case that needs the models, asked beside the derivation: what the user may do meanwhile.
    const demand = await inPage(`const c=await (await fetch('/api/v1/cases',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({name:'SYN BESIDE'})})).json();
      const f=new FormData();f.append('file',new File(['交易时间,交易金额,标记,账号,对方\\n2026-01-02 10:00:00,200.25,J,SYN-A,SYN-B\\n2026-01-02 10:05:00,32.50,D,SYN-A,SYN-C\\n2026-01-02 10:07:00,13.00,J,SYN-A,\\n'],'SYN-BESIDE.csv',{type:'text/csv'}));
      const v=await (await fetch('/api/v1/cases/'+(c.id||c.case_id)+'/imports/preview',{method:'POST',body:f})).json();return v.column_questions||0`, 1800000);
    say('questions beside', demand);
    measured('until the table beside was read', opened.answering);
    await delay(Math.max(0, opened.answering + CUT - Date.now()));
    const cutWaiting = await waiting() === 'pending';
    measured('old, until closed', opened.answering);
    await close('in the middle');
    const cutMarks = await tool('marks'), cutTables = differing(aged, await tool('digest'));

    phase('old case: open it again and let it be derived');
    opened = await open('old, to the end');
    const again = opened.waits;
    await delay(60000);
    await asking(60000);
    // The writes of a user: a mark set and taken back, which leaves the tables as they were.
    await delay(30000);
    const writes = [];
    for (const on of [true, false]) {
      const during = await waiting() === 'pending', answer = await inPage(`const from=Date.now(),r=await fetch('/api/focus-nodes/set',{method:'POST',
        headers:{'content-type':'application/json'},body:JSON.stringify({case_id:1,account:'6230000000000101',on:${on}})});await r.text();return [Date.now()-from,r.status]`, 1800000);
      writes.push({ name: on ? 'mark' : 'unmark', seconds: Math.round(answer[0] / 100) / 10, status: during ? answer[1] : 'not_during' });
    }
    say('writes during the derivation', writes);
    const earlier = await until(() => evaluate('window.ftReads.reads.figures.flows'), 600000).catch(() => null);
    const shown = { earlier, before: earlier !== null && await pageWill(earlier, 60000) };
    const reason = await settled(10800000), line = measured('derivation', opened.answering), reads = await readsNow(true);
    say('reads during the derivation', reads);
    shown.after = await pageWill(before.flows, 180000);
    say('shown without a restart', shown);
    await resting(3600000);
    const after = await figures();
    say('figures', after);
    await close('at the end');
    const wrong = verdictOf({ job, rows: made.rows, waited: waited && again, cutWaiting, cutMarks, cutTables,
      marks, before, after: await tool('marks'), tables: differing(tables, await tool('digest')), figures: after, line, demand, reads, reason, rest, writes, shown });
    console.log('FTQA old case verdict', wrong.length ? wrong.join(',') : 'passed');
    if (wrong.length) throw Error('old case');
  } finally {
    watch.kill();
  }
}
