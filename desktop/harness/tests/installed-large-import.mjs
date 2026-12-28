// A large synthetic import beside loaded local models, on the installed application of the disposable runner.
// It measures; `verdict` then says what a computer below 24 GiB must hold: no model server while a large original
// is read or written, every row booked once with the exact total, and the waiting questions answered afterwards.
import { spawn } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';

const HEADINGS = ['交易流水号', '交易时间', '本方账号', '本方户名', '付款账号', '付款人名称', '收款账号', '收款人名称', '交易金额', '交易币种', '摘要'];

// Runs in the page too (its source is sent there), so it uses nothing from outside.
export function largeTable(rows, headings) {
  const two = value => String(value).padStart(2, '0'), lines = [headings.join(',')];
  let cents = 0n;
  for (let i = 0; i < rows; i++) {
    const amount = 100 + (i * 7919) % 9000001, out = i % 3 !== 0, second = i % 86400, day = Math.floor(i / 86400);
    const peer = i % 60, own = ['6200000000000001', '合成甲'], other = ['62000000000001' + two(peer), '合成对方' + two(peer)];
    const [payer, payee] = out ? [own, other] : [other, own];
    cents += BigInt(amount);
    lines.push(['SYNL' + String(i + 1).padStart(8, '0'),
      '2026-02-' + two(day + 1) + ' ' + two(Math.floor(second / 3600)) + ':' + two(Math.floor(second / 60) % 60) + ':' + two(second % 60),
      own[0], own[1], payer[0], payer[1], payee[0], payee[1],
      Math.floor(amount / 100) + '.' + two(amount % 100), 'CNY', '合成往来'].join(','));
  }
  return { text: lines.join('\n') + '\n', total: (cents / 100n) + '.' + two(Number(cents % 100n)) };
}
export const tableOf = rows => largeTable(rows, HEADINGS);

// The number of rows asked for. A slip must stop the test, not skip it; the table's dates end with 28 February.
export function rowsAsked(value = '0') {
  if (!/^(0|[1-9]\d*)$/.test(value) || Number(value) > 28 * 86400) throw Error('The number of rows must be a whole number from 0 to ' + 28 * 86400);
  return Number(value);
}

// A small computer keeps the models away while it reads an original of 16 MiB or more unpacked and while it writes
// from 100,000 rows. A smaller table promises nothing, so it must not be tested. A CSV unpacks to its own bytes.
const LEAST_BYTES = 16 * 2 ** 20, LEAST_ROWS = 100000;
export function requireLarge(rows, bytes = Buffer.byteLength(tableOf(rows).text)) {
  if (rows < LEAST_ROWS || !(bytes >= LEAST_BYTES)) throw Error('The table is too small for the promise: ' + rows + ' rows, ' + bytes + ' bytes');
  return bytes;
}

// One line a second: time, free memory, free commit, the backend's private bytes (MiB) and the model servers alive.
const WATCH = `$ErrorActionPreference='SilentlyContinue'
while($true){ $m=Get-CimInstance Win32_OperatingSystem -Property FreePhysicalMemory,FreeVirtualMemory
 $b=(Get-Process funds-trace-backend | Measure-Object PrivateMemorySize64 -Sum).Sum
 $s=@(Get-Process funds-trace-llama-server)
 [Console]::Out.WriteLine(('{0},{1},{2},{3},{4}' -f [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(),[int]($m.FreePhysicalMemory/1KB),[int]($m.FreeVirtualMemory/1KB),[int]($b/1MB),$s.Count))
 Start-Sleep -Milliseconds 700 }`;

export function parseSamples(text) {
  return text.split(/\r?\n/).filter(line => /^\d+(,\d+){4}$/.test(line)).map(line => {
    const [at, free, commit, backend, servers] = line.split(',').map(Number);
    return { at, free, commit, backend, servers };
  });
}

// `phases` is [{name, from, to}] in milliseconds: the reading call, and the write from the commit on. Between the two
// models may run, and a conversation is never cut, so this test opens none. The first seconds of a phase are the time models need to stop.
const STOP = 15000;
export function summary(samples, phases) {
  return phases.map(({ name, from, to }) => {
    const seen = samples.filter(sample => sample.at >= from && sample.at <= to);
    const late = seen.filter(sample => sample.at > from + STOP);
    const least = key => seen.length ? Math.min(...seen.map(sample => sample[key])) : null;
    return { name, seconds: Math.round((to - from) / 1000), samples: seen.length, leastFreeMiB: least('free'),
      leastCommitMiB: least('commit'), mostBackendMiB: seen.length ? Math.max(...seen.map(sample => sample.backend)) : null,
      mostServers: seen.length ? Math.max(...seen.map(sample => sample.servers)) : null,
      samplesAfterStop: late.length, withServersAfterStop: late.filter(sample => sample.servers).length };
  });
}

// What is wrong, as codes; empty when the small-computer promise holds.
export function verdict({ rows, total, job, stats, lines, questions, before }) {
  const wrong = [], phase = name => lines.find(line => line.name === name);
  if (!before) wrong.push('no_model_was_loaded_before');
  if (job.stage !== 'done') wrong.push('import_' + job.stage);
  if (job.ok !== rows) wrong.push('rows_booked');
  if (stats.flows !== rows) wrong.push('rows_in_case');
  if (String(stats.amount_total).replaceAll(',', '') !== total) wrong.push('total');
  for (const name of ['reading', 'writing']) {
    // A phase that ended within the time to stop proves nothing.
    if (!phase(name)?.samplesAfterStop) wrong.push(name + '_not_measured');
    else if (phase(name).withServersAfterStop) wrong.push('models_during_' + name);
  }
  if (!questions.finished) wrong.push('questions_did_not_continue');
  return wrong;
}

export async function largeImport({ rows, evaluate, until, phase }) {
  let text = '', job = null, posted = null, before = 0;
  const watch = spawn('pwsh', ['-NoProfile', '-NonInteractive', '-Command', WATCH], { stdio: ['ignore', 'pipe', 'ignore'] });
  watch.stdout.setEncoding('utf8').on('data', chunk => { text += chunk; });
  const base = '/api/v1/cases/1/imports/';
  // Long requests run in the page and are asked for: one evaluation may take 30 seconds only.
  const begin = (name, code) => evaluate(`window.${name}=null;(async()=>{try{window.${name}={value:await (async()=>{${code}})()}}catch(e){window.${name}={error:String(e).slice(0,200)}}})();true`);
  const ended = (name, limit) => until(() => evaluate(`window.${name}`), limit).then(found => {
    if (found.error) throw Error(name);
    return found.value;
  });
  try {
    const expected = tableOf(rows).total, phases = [];
    await until(() => parseSamples(text).length, 60000);
    before = parseSamples(text).at(-1).servers;
    phase('large import: build and read ' + rows + ' rows with ' + before + ' model servers loaded');
    await begin('ftLargeText', `window.ftLarge=(${largeTable.toString()})(${rows},${JSON.stringify(HEADINGS)});return window.ftLarge.text.length`);
    console.log('FTQA large table characters', await ended('ftLargeText', 120000));
    const reading = Date.now();
    await begin('ftLargeView', `const f=new FormData();const o=new File([window.ftLarge.text],'SYN-LARGE.csv',{type:'text/csv'});f.append('file',o);
      const r=await fetch('${base}preview',{method:'POST',body:f});if(!r.ok)return {http:r.status};const v=await r.json();window.ftLarge=null;window.ftView=v;
      return {http:r.status,bytes:o.size,id:v.import_id,questions:v.column_questions}`);
    const view = await ended('ftLargeView', 1800000);
    console.log('FTQA large preview', JSON.stringify(view));
    if (view.http !== 200) throw Error('large preview');
    requireLarge(rows, view.bytes);
    phases.push({ name: 'reading', from: reading, to: Date.now() });

    phase('large import: write it while another table asks its questions');
    await begin('ftSmall', `const f=new FormData();f.append('file',new File(['交易时间,交易金额,标记,账号,对方\\n2026-01-02 10:00:00,200.25,J,SYN-A,SYN-B\\n2026-01-02 10:05:00,32.50,D,SYN-A,SYN-C\\n2026-01-02 10:07:00,13.00,J,SYN-A,\\n2026-01-02 10:09:00,14.00,D,SYN-A,SYN-D\\n'],'SYN-WAITING.csv',{type:'text/csv'}));
      const r=await fetch('${base}preview',{method:'POST',body:f});const v=await r.json();
      return {http:r.status,count:v.column_questions,url:'${base}'+encodeURIComponent(v.import_id)+'/column-decisions?revision='+encodeURIComponent(v.ready_evidence.revision)}`);
    posted = await ended('ftSmall', 120000);
    const writing = Date.now();
    await begin('ftCommit', `const v=window.ftView;const r=await fetch('${base}'+v.import_id+'/commit',{method:'POST',headers:{'content-type':'application/json'},
      body:JSON.stringify({mode:v.mode,mapping:v.mapping,mark_accounts:[],ready_revision:(v.ready_evidence||v.layout_review).revision})});return r.status`);
    const accepted = await ended('ftCommit', 300000);
    if (accepted !== 200) { console.log('FTQA large commit', accepted); throw Error('large commit'); }
    let stage = '';
    job = await until(async () => {
      const row = await evaluate(`(async()=>{const r=await fetch('${base}'+window.ftView.import_id);const j=await r.json();return {stage:j.stage,done:j.done,total:j.total,ok:j.result?.ok}})()`);
      if (row.stage !== stage) { stage = row.stage; console.log('FTQA large stage', stage, Math.round((Date.now() - writing) / 1000) + ' s'); }
      return ['done', 'error'].includes(row.stage) && row;
    }, 3600000);
    phases.push({ name: 'writing', from: writing, to: Date.now() });

    phase('large import: the waiting questions go on');
    const waiting = Date.now(), finished = await until(async () => {
      const row = await evaluate(`(async()=>{const r=await fetch(${JSON.stringify(posted.url)});const v=await r.json();return {planned:v.planned,pending:v.pending,
        count:new Set((v.questions||[]).map(q=>q.position)).size,deciding:(v.questions||[]).some(q=>q.state==='deciding'),reasons:(v.questions||[]).map(q=>q.reason)}})()`);
      return row.planned && row.count === posted.count && !row.pending && !row.deciding && row;
    }, 900000).catch(() => null);
    phases.push({ name: 'questions', from: waiting, to: Date.now() });
    const stats = await evaluate("(async()=>{const j=await (await fetch('/api/v1/cases/1/stats')).json();return {flows:j.flows,amount_total:j.amount_total}})()");
    const lines = summary(parseSamples(text), phases);
    for (const line of lines) console.log('FTQA large', JSON.stringify(line));
    console.log('FTQA large result', JSON.stringify({ job, stats, expected, questions: finished?.reasons ?? null }));
    const wrong = verdict({ rows, total: expected, job, stats, lines, questions: { finished: !!finished }, before });
    console.log('FTQA large verdict', wrong.length ? wrong.join(',') : 'passed');
    if (wrong.length) throw Error('large import');
  } finally {
    watch.kill();
  }
}
