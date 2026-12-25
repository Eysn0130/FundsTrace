// Makes and changes the Agent's Word, Excel, PowerPoint and PDF files. The model gives content; amounts are typed and
// added up here, the finished file is opened again and compared with what was asked, and only then is it put in place.
import { createHash, randomUUID } from 'node:crypto';
import { link, lstat, mkdir, readFile, rename, unlink, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { listOutputs } from './outputs.mjs';
import { OfficeFileError, placeFile } from './office-paths.mjs';
import { buildDocx, buildPptx, buildXlsx, sheetNames, slidesOf, textCell, wordBody, xml } from './office-build.mjs';
import { attribute, columnOf, decoded, readBlocks, readDocx, readPdf, readPptx, readXlsx } from './office-read.mjs';
import { date, decimal, equal, isDigits, isMoney, lettersOf, plain, readTable, shown } from './office-values.mjs';
import { unzip, zip } from './office-zip.mjs';

export { OfficeFileError };
export const FORMATS = ['docx', 'xlsx', 'pptx', 'pdf'];
const formatOf = name => path.extname(String(name).trim()).slice(1).toLowerCase();
const DETAILS = ['时间', '付款方', '付款账号', '收款方', '收款账号', '币种', '金额', '摘要', '交易流水号', '原件位置', '状态'];
const ROWS = {docx: 1000, pdf: 1000, pptx: 100, xlsx: 20_000};

// ---- numbers the model writes ----------------------------------------------
const MONEY = /(?<![\w.,-])(?:[¥￥$]\s*)?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(万|亿)?\s*(元|块|美元|港元|港币|人民币|CNY|USD|HKD)?(?![\w.]*\d)/g;
const same = number => plain(number).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
/** Every number a text holds, each once, in one spelling. */
function numbersOf(text) {
  const found = new Set();
  for (const [, number, unit] of String(text).normalize('NFKC').matchAll(new RegExp(MONEY.source, 'g'))) {
    const value = decimal(number);
    if (!value) continue;
    found.add(same(value));
    if (unit) found.add(same({units: value.units * (unit === '万' ? 10000n : 100000000n), scale: value.scale}));
  }
  return found;
}
/** Amounts of a sentence: with a unit, or written to the cent. */
function amountsOf(text) {
  const found = [];
  for (const [whole, number, unit, currency] of String(text).normalize('NFKC').matchAll(new RegExp(MONEY.source, 'g'))) {
    if (!currency && !unit && !/^[¥￥$]/.test(whole) && !/[.]\d{2}$/.test(number)) continue;
    // 2025.12 is a month.
    if (!currency && !unit && /^(?:19|20)\d\d\.(?:0[1-9]|1[0-2])$/.test(number)) continue;
    const value = decimal(number);
    if (value) found.push([whole.trim(), same({units: value.units * ({万: 10000n, 亿: 100000000n}[unit] ?? 1n), scale: value.scale})]);
  }
  return found;
}

/**
 * Amounts typed by the model are held to what it was given: the person's words, what was read, this file's own sums.
 * In a table, the ones it knows only from the books must come over by the program.
 */
function checkSources(blocks, sources) {
  if (!sources) return;
  const given = numbersOf(sources.given), books = numbersOf(sources.books ?? ''), own = new Set();
  for (const one of blocks) if (one.kind === 'table') for (const row of one.table.rows) for (const cell of row) if (cell.value) own.add(same(cell.value));
  for (const one of blocks) {
    if (one.kind === 'table' && !one.carried) one.table.rows.forEach((row, r) => row.forEach((cell, c) => {
      if (cell.kind !== 'decimal' || one.table.columns[c].type !== 'amount') return;
      const number = same(cell.value), bare = number.replace('-', '');
      if (cell.value.units === 0n || given.has(number) || given.has(bare)) return;
      throw new OfficeFileError(`表格第 ${r + 1} 行“${one.table.columns[c].name}”的 ${plain(cell.value)} ` + (books.has(bare)
        ? '是本案流水里的金额，不要抄写。把这张表换成 case_flows，写上和 case_db_summary 相同的条件，由程序从数据库取数。'
        : '在用户的话和已读的资料里都找不到。请核对；本案流水的金额用 case_flows 由程序取数，算出来的数用公式或 total。'));
    }));
    if (one.kind === 'table') continue;
    for (const [words, number] of amountsOf(one.text)) if (!given.has(number) && !books.has(number) && !own.has(number))
      throw new OfficeFileError(`文字里的“${words}”在用户的话、已读的资料和本文件的表格里都找不到，请核对或删去。`);
  }
}

// ---- content ----------------------------------------------------------------
const clean = text => String(text).replace(/\r\n?/g, '\n').replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, '').replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#{1,6}\s+/gm, '').replace(/^\s*[-*]\s+/gm, '• ').trim();

/** Table blocks for conditions on the books: the program's sums, its notes and the records themselves. */
async function flowsBlocks(section, carry, limit) {
  if (!carry) throw new OfficeFileError('现在读不到本案流水，文件没有生成。请先核对案件已打开、后台核对已结束，再试一次。');
  const {show = 'both', ...conditions} = section;
  if (!['both', 'sums', 'rows'].includes(show)) throw new OfficeFileError('case_flows 的 show 只能是 both、sums、rows。');
  let found = await carry({conditions});
  if (found.refused) throw new OfficeFileError(found.refused);
  const rows = [...found.rows], head = found;
  if (show !== 'sums' && found.count > limit) throw new OfficeFileError(`符合条件的流水有 ${found.count} 笔，这种文件最多放 ${limit} 笔。请存成 Excel，或加条件，或把 show 写成 sums 只放合计。`);
  while (found.more && show !== 'sums') { found = await carry({next: true}); rows.push(...found.rows); }
  if (show !== 'sums' && rows.length !== head.count) throw Error('incomplete');
  const table = (names, data, types) => readTable({columns: names.map((name, at) => ({name, type: types[at]})), rows: data}, {label: '本案流水'});
  const blocks = [];
  if (show !== 'rows') blocks.push({name: '合计', kind: 'table', carried: true, table: table(head.head, head.sums, head.head.map(name => name === '合计' ? 'amount' : name === '笔数' ? 'integer' : 'text'))});
  if (show !== 'sums') {
    const marked = rows.some(row => row[10]), width = marked ? 11 : 10;
    blocks.push({name: '明细', kind: 'table', carried: true, table: table(DETAILS.slice(0, width), rows.map(row => row.slice(0, width)), ['date', 'text', 'text', 'text', 'text', 'text', 'amount', 'text', 'text', 'text', 'text'])});
  }
  return {blocks, said: `数据范围：${head.title}`, notes: head.notes};
}

async function readSections(spec, format, carry) {
  if (!Array.isArray(spec.sections) || !spec.sections.length) throw new OfficeFileError('缺少 sections。每节写 heading、text、table 或 case_flows。');
  if (spec.sections.length > 60) throw new OfficeFileError('最多 60 节。');
  const blocks = [], sheets = [], notes = [];
  if (spec.title && clean(spec.title)) blocks.push({kind: 'title', text: clean(spec.title)});
  for (const [at, section] of spec.sections.entries()) {
    if (!section || typeof section !== 'object') throw new OfficeFileError(`第 ${at + 1} 节的写法不对。`);
    if (Object.keys(section).some(key => !['heading', 'text', 'table', 'case_flows'].includes(key))) throw new OfficeFileError(`第 ${at + 1} 节只能写 heading、text、table、case_flows。`);
    const heading = section.heading ? clean(section.heading) : '', text = section.text ? clean(section.text) : '';
    if (/^\s*\|.*\|\s*$/m.test(text)) throw new OfficeFileError(`第 ${at + 1} 节把表格写在 text 里了，请改用 table。`);
    if (!heading && !text && !section.table && !section.case_flows) throw new OfficeFileError(`第 ${at + 1} 节没有内容。`);
    if (heading) blocks.push({kind: 'heading', text: heading});
    if (text) blocks.push({kind: 'text', text});
    if (section.table) {
      const table = readTable(section.table, {formulas: format === 'xlsx', label: heading ? `“${heading}”表` : '表格'});
      blocks.push({kind: 'table', table});
      sheets.push({name: heading || spec.title, table});
    }
    if (section.case_flows) {
      const found = await flowsBlocks(section.case_flows, carry, ROWS[format]);
      blocks.push({kind: 'text', text: found.said, program: true});
      for (const one of found.blocks) { blocks.push(one); sheets.push({name: found.blocks.length > 1 ? `${heading || '流水'}${one.name}` : heading || one.name, table: one.table}); }
      if (found.notes.length) blocks.push({kind: 'text', text: '说明：\n' + found.notes.join('\n'), program: true});
      notes.push(...found.notes);
    }
  }
  return {blocks, sheets, notes};
}

/** Text of an Excel file goes on a sheet of its own, so that every table begins in A1. */
function textSheet(blocks) {
  const rows = blocks.filter(one => one.kind === 'title' || one.kind === 'text').flatMap(one => one.text.split('\n').filter(line => line.trim())).map(line => [{kind: 'text', text: line}]);
  return rows.length ? {name: '说明', table: {columns: [{name: '说明', type: 'text'}], rows, totalRow: false}} : null;
}

// ---- comparison -------------------------------------------------------------
const mismatch = where => new OfficeFileError(`写好的文件重新打开后，${where}和要写的内容不一致，没有保存。请再试一次。`);
const compact = text => String(text).normalize('NFKC').replace(/\s+/g, '');
const number = text => { const found = /^(-?)(\d+)(?:\.(\d+))?$/.exec(text ?? ''); return found ? {units: BigInt(found[1] + found[2] + (found[3] ?? '')), scale: found[3]?.length ?? 0} : null; };
// A spreadsheet holds binary numbers: 0.1+0.2 is 0.30000000000000004 there. They agree when the 15 digits it shows do.
const agrees = (text, value) => { const found = number(text); return found ? equal(found, value) || Number(text).toPrecision(15) === Number(plain(value)).toPrecision(15) : Number(text).toPrecision(15) === Number(plain(value)).toPrecision(15); };

/** The workbook against the tables asked for. `engine`: read from the copy the spreadsheet engine worked out by itself. */
export function compareWorkbook(found, sheets, engine) {
  if (found.length !== sheets.length) throw mismatch('工作表数量');
  sheets.forEach(({name, table}, at) => {
    const {cells} = found[at], place = ref => `“${name}”的 ${ref} 格`;
    if (found[at].name !== name) throw mismatch(`工作表“${name}”的名称`);
    let filled = table.columns.length;
    table.columns.forEach((one, c) => { const cell = cells.get(lettersOf(c) + '1'); if (!cell?.text || cell.value !== one.name) throw mismatch(place(lettersOf(c) + '1')); });
    table.rows.forEach((row, r) => row.forEach((cell, c) => {
      const ref = lettersOf(c) + (r + 2), got = cells.get(ref);
      if (cell.kind === 'blank') { if (got?.value) throw mismatch(place(ref)); return; }
      filled++;
      if (!got) throw mismatch(place(ref));
      if (cell.kind === 'text') { if (!got.text || got.value.replace(/\r\n?/g, '\n') !== cell.text) throw mismatch(place(ref)); return; }
      if (cell.kind === 'date') { if (got.text || !agrees(got.value, number(cell.serial)) || !/yy/i.test(got.format)) throw mismatch(place(ref)); return; }
      if (cell.kind === 'formula') {
        if (got.formula === null) throw mismatch(place(ref));
        if (got.type === 'e' || got.value === null) throw new OfficeFileError(`${place(ref)}公式 =${cell.formula} 算不出结果（${got.value ?? '空'}），没有保存。请改公式。列名在第 1 行，数据从第 2 行开始。`);
        // What the engine makes of the formula, against the sum worked out here digit by digit.
        if (cell.value) { if (got.text || !agrees(got.value, cell.value)) throw new OfficeFileError(`${place(ref)}合计算出 ${got.value}，按各行相加是 ${plain(cell.value)}，两者不符，没有保存。`); }
        else if (!engine && cell.words !== got.value) throw mismatch(place(ref));
        return;
      }
      if (got.text || !agrees(got.value, cell.value)) throw mismatch(place(ref));
    }));
    if ([...cells.values()].filter(one => one.value !== null && one.value !== '').length > filled) throw mismatch(`工作表“${name}”的格数`);
  });
}

const words = text => text.split('\n').map(line => line.trim()).filter(Boolean);
const expected = blocks => blocks.flatMap(one => one.kind === 'table'
  ? [{table: [one.table.columns.map(column => column.name), ...one.table.rows.map(row => row.map((cell, c) => shown(cell, one.table.columns[c].type)))]}] : words(one.text).map(text => ({text})));
const flatten = found => found.flatMap(one => one.table ? [one] : words(one.text).map(text => ({text})));
const alike = (a, b) => JSON.stringify(a) === JSON.stringify(b.map(one => one.table ? {table: one.table.map(row => row.map(cell => cell.trim()))} : one));
function compareBlocks(got, want, what) {
  const tidy = want.map(one => one.table ? {table: one.table.map(row => row.map(cell => cell.trim()))} : one);
  if (alike(tidy, flatten(got))) return;
  const at = tidy.findIndex((one, n) => !alike([one], flatten(got).slice(n, n + 1)));
  throw mismatch(`${what}${at >= 0 && tidy[at].table ? '的表格' : '的文字'}`);
}

/** Every value of the document stands in the PDF, at least as often as asked, whatever the line breaks. */
function comparePdf(bytes, want) {
  const {pages, text} = readPdf(bytes);
  if (!pages) throw mismatch('页数');
  const all = compact(text), times = new Map();
  for (const one of want) for (const value of one.table ? one.table.flat() : [one.text]) { const key = compact(value); if (key) times.set(key, (times.get(key) ?? 0) + 1); }
  for (const [value, count] of times) {
    let found = 0;
    for (let at = all.indexOf(value); at >= 0 && found < count; at = all.indexOf(value, at + 1)) found++;
    if (found < count) throw mismatch(`“${value.slice(0, 20)}”`);
  }
  return pages;
}

// ---- saving -----------------------------------------------------------------
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const exists = file => lstat(file).then(() => true, error => { if (error?.code === 'ENOENT') return false; throw error; });

/** Put the checked bytes in place whole, read them back from there, and find them in the case's own file list. */
async function save(place, bytes, {root, replace}) {
  let {file, id} = place;
  const folder = path.dirname(file), ext = path.extname(file), stem = path.basename(file, ext), temp = path.join(folder, '.' + randomUUID() + '.tmp');
  if (place.inside) {
    // A link in the way would lead out of the case folder.
    for (let at = folder; at.length > root.length; at = path.dirname(at)) if ((await lstat(at).catch(() => null))?.isSymbolicLink()) throw new OfficeFileError('这个文件夹是链接，不能存到里面，请直接存在本案文件夹。');
    await mkdir(folder, {recursive: true});
  }
  await writeFile(temp, bytes, {flag: 'wx'});
  let renamed = false;
  try {
    for (let n = 2; !replace && await exists(file); n++) {
      file = path.join(folder, `${stem} ${n}${ext}`);
      renamed = true;
    }
    for (let tries = 0; ; tries++) {
      try {
        // A new file never takes the place of one that came there meanwhile.
        if (replace) await rename(temp, file);
        else await link(temp, file).catch(async error => { if (error?.code === 'EEXIST') throw error; await rename(temp, file); });
        break;
      } catch (error) {
        if (!['EPERM', 'EBUSY', 'EACCES'].includes(error?.code)) throw error;
        if (tries > 4) throw new OfficeFileError(`“${path.basename(file)}”正在被其他程序打开，没有写入。请先关闭它，再试一次。`);
        await new Promise(done => setTimeout(done, 100 * (tries + 1)));
      }
    }
  } finally { await unlink(temp).catch(() => {}); }
  if (hash(await readFile(file)) !== hash(bytes)) throw new OfficeFileError('写入后核对不一致，文件可能没有存好，请再试一次。');
  if (!place.inside) return {file, id: null, renamed};
  id = path.relative(root, file).split(path.sep).join('/');
  if (!(await listOutputs(root)).some(one => one.id === id)) throw new OfficeFileError('文件已写入，但本案文件里没有列出，请换一个简单的文件名再试。');
  return {file, id, renamed};
}

const located = saved => saved.id ? `已存入本案文件夹，本案文件里可以看到：${saved.id}` : `已存到用户点名的位置：${saved.file}`;

/**
 * spec: {file, title, sections}. deps: {root, said, sources, carry, recalculate(bytes) and convert(bytes, from, to) by
 * the office engine, own: ids this conversation made and may write again}.
 */
export async function createOfficeFile(spec, deps) {
  const format = formatOf(spec.file);
  if (!FORMATS.includes(format)) throw new OfficeFileError('文件名要以 .docx、.xlsx、.pptx 或 .pdf 结尾。');
  const place = await placeFile(deps.root, spec.file, {said: deps.said}), {blocks, sheets, notes} = await readSections(spec, format, deps.carry);
  checkSources(blocks.filter(one => !one.program), deps.sources);
  let bytes, summary;
  if (format === 'xlsx') {
    if (!sheets.length) throw new OfficeFileError('Excel 文件至少要有一张 table 或 case_flows。');
    const extra = textSheet(blocks), all = [...sheets, ...(extra ? [extra] : [])];
    sheetNames(all.map(one => one.name)).forEach((name, at) => { all[at].name = name; });
    // The engine works every formula out by itself; its results are then compared and kept in the file.
    const engine = readXlsx(await deps.recalculate(buildXlsx(all)));
    all.forEach(({table}, at) => table.rows.forEach((row, r) => row.forEach((cell, c) => {
      if (cell.kind !== 'formula' || cell.value) return;
      const got = engine[at]?.cells.get(lettersOf(c) + (r + 2));
      if (!got || got.type === 'e' || got.value === null) return;
      if (got.text) cell.words = got.value; else cell.value = number(Number(got.value).toFixed(10).replace(/\.?0+$/, '')) ?? undefined;
    })));
    compareWorkbook(engine, all, true);
    bytes = buildXlsx(all);
    compareWorkbook(readXlsx(bytes), all, false);
    summary = sheets.map(({name, table}) => {
      const totals = table.totalRow ? table.rows.at(-1).flatMap((cell, c) => cell.value ? [`${table.columns[c].name}合计 ${shown(cell, table.columns[c].type)}`] : []) : [];
      return `“${name}”${table.rows.length - (table.totalRow ? 1 : 0)} 行${totals.length ? '，' + totals.join('，') : ''}`;
    }).join('；') + '。金额是数字，公式已计算并与逐行相加核对一致。';
  } else {
    const want = expected(blocks);
    if (format === 'pptx') {
      bytes = buildPptx(blocks);
      const slides = slidesOf(blocks), got = readPptx(bytes);
      if (got.length !== slides.length) throw mismatch('页数');
      // Each slide by itself, then the engine's own print of all of them.
      slides.forEach((one, at) => compareBlocks(got[at], expected([...(one.title !== undefined ? [{kind: 'title', text: one.title}] : one.heading ? [{kind: 'heading', text: one.heading}] : []), ...(one.text ? [{kind: 'text', text: one.text}] : []), ...(one.table ? [{kind: 'table', table: one.table}] : [])]), `第 ${at + 1} 页`));
      complete(slides, blocks);
      if (comparePdf(await deps.convert(bytes, 'pptx', 'pdf'), got.flatMap(flatten)) !== slides.length) throw mismatch('页数');
      summary = `共 ${slides.length} 页，已重新打开逐页核对。`;
    } else {
      bytes = buildDocx(blocks);
      compareBlocks(readDocx(bytes), want, '文件');
      const pdf = await deps.convert(bytes, 'docx', 'pdf'), pages = comparePdf(pdf, want);
      if (format === 'pdf') bytes = pdf;
      summary = `共 ${pages} 页，已重新打开核对文字和表格。`;
    }
    const sums = blocks.filter(one => one.kind === 'table' && one.table.totalRow).flatMap(({table}) => table.rows.at(-1).flatMap((cell, c) => cell.value ? [`${table.columns[c].name}合计 ${shown(cell, table.columns[c].type)}`] : []));
    if (sums.length) summary += sums.join('，') + '，由程序逐行相加。';
  }
  // The same conversation may write its own file again; anyone else's stays, and the new one gets a number.
  const saved = await save(place, bytes, {root: deps.root, replace: deps.own?.has(place.file)});
  deps.own?.add(saved.file);
  return {...saved, text: `${located(saved)}\n${saved.renamed ? '同名文件已经存在，没有覆盖，新文件用了带编号的名字。\n' : ''}${summary}${notes.length ? '\n文件里已写明：' + notes.join('') : ''}`};
}

/** Splitting over slides leaves nothing out. */
function complete(slides, blocks) {
  const kept = slides.reduce((n, one) => n + (one.table?.rows.length ?? 0), 0), asked = blocks.reduce((n, one) => n + (one.table?.rows.length ?? 0), 0);
  const text = compact(slides.map(one => (one.title ?? '') + (one.text ?? '')).join('')), wanted = compact(blocks.filter(one => one.kind === 'title' || one.kind === 'text').map(one => one.text).join(''));
  if (kept !== asked || text !== wanted) throw mismatch('分页后的内容');
}

// ---- changes to a file that exists ------------------------------------------
const element = (source, name, from = 0) => {
  const open = new RegExp(`<((?:[\\w.-]+:)?${name})(?=[\\s/>])(?:"[^"]*"|'[^']*'|[^'">])*>`, 'g');
  open.lastIndex = from;
  const found = open.exec(source);
  if (!found) return null;
  if (found[0].endsWith('/>')) return {start: found.index, end: open.lastIndex, tag: found[0], inner: ''};
  const close = source.indexOf(`</${found[1]}>`, open.lastIndex);
  return close < 0 ? null : {start: found.index, end: close + found[1].length + 3, tag: found[0], inner: source.slice(open.lastIndex, close)};
};
function* elements(source, name) { for (let at = 0, one; (one = element(source, name, at)); at = one.end) yield one; }

/** Replace words in the paragraphs of one part, across the runs a word is split into. Returns [source, times]. */
function replaceWords(source, find, put) {
  let out = '', at = 0, times = 0;
  // Paragraphs of a text box stand inside another: the innermost ones hold the words.
  for (const found of source.matchAll(/<((?:[\w.-]+:)?)p(?=[\s>])(?:"[^"]*"|'[^']*'|[^'">/]|\/(?!>))*>((?:(?!<\1p[\s>])[\s\S])*?)<\/\1p>/g)) {
    const pieces = [...elements(found[0], 't')].map(one => ({...one, text: decoded(one.inner)}));
    let whole = pieces.map(one => one.text).join('');
    if (!whole.includes(find)) continue;
    let body = found[0];
    const spans = [];
    for (let from = whole.indexOf(find); from >= 0; from = whole.indexOf(find, from + find.length)) { spans.push(from); times++; }
    let offset = 0;
    const texts = pieces.map(one => { const start = offset; offset += one.text.length; let text = '';
      for (let i = 0; i < one.text.length; i++) { const place = start + i, span = spans.find(from => place >= from && place < from + find.length); if (span === undefined) text += one.text[i]; else if (place === span) text += put; }
      return text; });
    for (let n = pieces.length - 1; n >= 0; n--) if (texts[n] !== pieces[n].text) {
      const {start, end, tag} = pieces[n], name = /^<([^\s/>]+)/.exec(tag)[1];
      body = body.slice(0, start) + `<${name}${name.startsWith('w:') ? ' xml:space="preserve"' : ''}>${xml(texts[n])}</${name}>` + body.slice(end);
    }
    out += source.slice(at, found.index) + body;
    at = found.index + found[0].length;
  }
  return [out + source.slice(at), times];
}

/** Set one cell of a sheet, keeping its row, its neighbours and (with `style`) its look. */
function setCell(source, ref, content) {
  const row = +/\d+$/.exec(ref)[0], data = element(source, 'sheetData');
  if (!data) throw new OfficeFileError('这个工作表读不出表格内容。');
  const cell = style => content(style);
  let rows = '', placed = false;
  for (const one of elements(data.inner, 'row')) {
    const at = +(attribute(one.tag, 'r') ?? 0);
    if (!placed && at > row) { rows += `<row r="${row}">${cell(0)}</row>`; placed = true; }
    if (at !== row) { rows += data.inner.slice(one.start, one.end); continue; }
    let cells = '', put = false;
    for (const each of elements(one.inner, 'c')) {
      const other = attribute(each.tag, 'r');
      if (!put && columnOf(other) > columnOf(ref)) { cells += cell(0); put = true; }
      if (other === ref) {
        if (/<(?:\w+:)?f[^>]*\st="(?:shared|array)"[^>]*\sref=/.test(each.inner)) throw new OfficeFileError(`${ref} 格的公式和其他格共用，不能单独改。`);
        cells += cell(+(attribute(each.tag, 's') ?? 0)); put = true;
      } else cells += one.inner.slice(each.start, each.end);
    }
    rows += one.tag.replace(/\/>$/, '>').replace(/\sspans="[^"]*"/, '') + cells + (put ? '' : cell(0)) + `</${/^<([^\s/>]+)/.exec(one.tag)[1]}>`;
    placed = true;
  }
  if (!placed) rows += `<row r="${row}">${cell(0)}</row>`;
  const name = /^<([^\s/>]+)/.exec(data.tag)[1];
  // Office works the used area out again when it is not told.
  return (source.slice(0, data.start) + `<${name}>${rows}</${name}>` + source.slice(data.end)).replace(/<(?:\w+:)?dimension\b[^>]*\/>/, '');
}

/** A look like `base` with another number format: its index in cellXfs, added once. */
function lookLike(files, base, format, code) {
  let source = files.get('xl/styles.xml')?.toString('utf8');
  if (!source) return base;
  if (code) {
    const known = [...source.matchAll(/<(?:\w+:)?numFmt\b[^>]*>/g)].map(([tag]) => [+attribute(tag, 'numFmtId'), attribute(tag, 'formatCode')]), found = known.find(one => one[1] === code);
    format = found ? found[0] : Math.max(163, ...known.map(one => one[0])) + 1;
    if (!found) {
      const one = `<numFmt numFmtId="${format}" formatCode="${xml(code)}"/>`, list = element(source, 'numFmts');
      if (list) source = source.slice(0, list.start) + `<numFmts count="${known.length + 1}">${list.inner}${one}</numFmts>` + source.slice(list.end);
      else { const root = element(source, 'styleSheet'); source = source.slice(0, root.start + root.tag.length) + `<numFmts count="1">${one}</numFmts>` + source.slice(root.start + root.tag.length); }
    }
  }
  const list = element(source, 'cellXfs');
  if (!list || /^<\w+:/.test(list.tag)) return base;
  const looks = [...elements(list.inner, 'xf')].map(one => list.inner.slice(one.start, one.end)), own = looks[base] ?? looks[0] ?? '<xf/>';
  const next = own.replace(/^<xf\b[^>]*?(?=\/?>)/, tag => tag.replace(/\s(?:numFmtId|applyNumberFormat|quotePrefix)="[^"]*"/g, '') + ` numFmtId="${format}" applyNumberFormat="1"`);
  let at = looks.indexOf(next);
  if (at < 0) { at = looks.push(next) - 1; source = source.slice(0, list.start) + `<cellXfs count="${looks.length}">${looks.join('')}</cellXfs>` + source.slice(list.end); }
  files.set('xl/styles.xml', Buffer.from(source));
  return at;
}

/** The heading a cell stands under: the nearest text above it. */
function headingOf(cells, ref) {
  const column = /^[A-Z]+/.exec(ref)[0];
  for (let row = +/\d+$/.exec(ref)[0] - 1; row > 0; row--) { const cell = cells.get(column + row); if (cell?.text && cell.value && !decimal(cell.value) && !date(cell.value)) return cell.value; }
  return '';
}
const DATED = {day: 'yyyy\\-mm\\-dd', time: 'yyyy\\-mm\\-dd\\ hh:mm:ss'};
const isText = format => format === '49' || format === '@', isGeneral = format => ['0', 'General', '49', '@'].includes(format);

/** {xml(style), check(cell)} for a value put into a cell under `heading`. */
function newCell(files, cells, ref, value, heading) {
  if (value !== null && typeof value === 'object') throw new OfficeFileError(`${ref} 格的 value 只能是文字或数字。`);
  if (value === null || value === undefined || value === '') return {make: style => `<c r="${ref}" s="${style}"/>`, check: got => !got?.value};
  if (typeof value === 'string' && /^=\s*\S/.test(value)) {
    const {rows: [[cell]]} = readTable({columns: [{name: '值', type: 'number'}], rows: [[value]]}, {formulas: true, label: ref + ' 格'});
    return {make: style => `<c r="${ref}" s="${isText(cells.get(ref)?.format) ? lookLike(files, style, 4) : style}"><f>${xml(cell.formula)}</f></c>`, check: got => got?.formula !== null && got.type !== 'e', formula: true};
  }
  const day = isDigits(heading) ? null : date(value), amount = isDigits(heading) ? null : decimal(value);
  // Eight digits under no word of a date are a number as likely as a day.
  if (day && (!/^\d{8}$/.test(String(value).trim()) || /日期|时间/.test(heading))) return {make: style => `<c r="${ref}" s="${/yy/i.test(cells.get(ref)?.format ?? '') ? style : lookLike(files, style, 0, day.timed ? DATED.time : DATED.day)}"><v>${day.serial}</v></c>`, check: got => !got?.text && got?.value === day.serial};
  const raw = String(value).trim();
  if (amount && (typeof value === 'number' || isMoney(heading) || !/^[-+]?0\d/.test(raw) && raw.replace(/\D/g, '').length < 10 && !cells.get(ref)?.text)) {
    if (plain(amount).replace(/\D/g, '').replace(/^0+/, '').length > 15) throw new OfficeFileError(`${ref} 格超过 15 位，写成数字会丢位。`);
    return {make: style => `<c r="${ref}" s="${isGeneral(cells.get(ref)?.format ?? '0') && (amount.scale || isMoney(heading)) ? lookLike(files, style, 4) : isText(cells.get(ref)?.format) ? lookLike(files, style, 0) : style}"><v>${plain(amount)}</v></c>`, check: got => !got?.text && !!got && agrees(got.value ?? '', amount), amount};
  }
  if (isMoney(heading) && !/^(?:合计|总计|小计)$/.test(raw)) throw new OfficeFileError(`${ref} 格在“${heading}”列，写的“${raw.slice(0, 30)}”不是数字。`);
  if (typeof value === 'number' && !Number.isSafeInteger(value) && Math.abs(value) >= 1e15) throw new OfficeFileError(`${ref} 格位数太多，请加引号写成文字。`);
  return {make: style => textCell(ref, isDigits(heading) ? lookLike(files, style, 49) : style, String(value)), check: got => !!got?.text && got.value === xmlSafe(String(value))};
}
const xmlSafe = text => decoded(xml(text));

/** Put the engine's results into the formula cells, so that every reader sees them. */
async function calculated(files, deps, only) {
  const rel = 'xl/_rels/workbook.xml.rels';
  // The stored order of calculation names cells that may hold no formula any more. Excel makes a new one.
  if (files.delete('xl/calcChain.xml')) {
    files.set(rel, Buffer.from(files.get(rel).toString().replace(/<Relationship\b[^>]*calcChain[^>]*\/>/g, '')));
    files.set('[Content_Types].xml', Buffer.from(files.get('[Content_Types].xml').toString().replace(/<Override\b[^>]*calcChain[^>]*\/>/g, '')));
  }
  const before = readXlsx(zip(files));
  if (!before.some(sheet => [...sheet.cells.values()].some(cell => cell.formula !== null))) return 0;
  const engine = readXlsx(await deps.recalculate(zip(files)));
  let count = 0;
  before.forEach(sheet => {
    const worked = engine.find(one => one.name === sheet.name), formulas = [...sheet.cells.values()].filter(cell => cell.formula !== null);
    if (!formulas.length) return;
    let source = files.get(sheet.part).toString('utf8');
    const data = element(source, 'sheetData');
    let inner = '', at = 0;
    for (const one of elements(data.inner, 'c')) {
      const ref = attribute(one.tag, 'r'), cell = sheet.cells.get(ref);
      if (!cell || cell.formula === null) continue;
      const got = worked?.cells.get(ref);
      if (!got || got.value === null && !got.text || got.type === 'e') {
        if (!only || only.has(sheet.name + '!' + ref)) throw new OfficeFileError(`“${sheet.name}”的 ${ref} 格公式 =${cell.formula} 算不出结果，没有保存。`);
        continue;
      }
      const f = element(one.inner, 'f'), kind = got.text ? ' t="str"' : got.type === 'b' ? ' t="b"' : '';
      inner += data.inner.slice(at, one.start) + one.tag.replace(/\st="[^"]*"/, '').replace(/>$/, kind + '>') + one.inner.slice(f.start, f.end) + `<v>${xml(got.value ?? '')}</v></c>`;
      at = one.end;
      count++;
    }
    source = source.slice(0, data.start + data.tag.length) + inner + data.inner.slice(at) + source.slice(data.start + data.tag.length + data.inner.length);
    files.set(sheet.part, Buffer.from(source));
  });
  return count;
}

/** changes: [{find, replace}] in Word and PowerPoint, [{sheet, cell, value}] in Excel; add: sections at the end of Word. */
export async function editOfficeFile(spec, deps) {
  const format = formatOf(spec.file);
  if (!['docx', 'xlsx', 'pptx'].includes(format)) throw new OfficeFileError('只能改 .docx、.xlsx、.pptx。PDF 和旧格式请重新生成一份。');
  const place = await placeFile(deps.root, spec.file, {said: deps.said});
  const info = await lstat(place.file).catch(() => null);
  if (!info?.isFile()) {
    const names = (await listOutputs(deps.root)).filter(one => formatOf(one.name) === format).slice(0, 8).map(one => one.id);
    throw new OfficeFileError(`没有找到“${spec.file}”。` + (names.length ? `本案文件里有：${names.join('、')}。` : '本案文件里没有这种文件。'));
  }
  if (info.size > 50 * 1024 * 1024) throw new OfficeFileError('文件超过 50 MB，不能这样改。');
  const target = spec.save_as ? await placeFile(deps.root, spec.save_as, {said: deps.said}) : place;
  if (formatOf(target.file) !== format) throw new OfficeFileError('另存的文件类型要和原文件相同。');
  const changes = spec.changes ?? [], original = await readFile(place.file);
  if (!Array.isArray(changes) || !changes.length && !spec.fix && !spec.add?.length) throw new OfficeFileError('缺少 changes。');
  let files;
  try { files = unzip(original); } catch { throw new OfficeFileError('这个文件打不开，可能已损坏或有密码。'); }
  let summary, bytes;
  if (format === 'xlsx') {
    if (spec.add?.length) throw new OfficeFileError('add 只用于 Word。Excel 用 changes 写到空白单元格。');
    const sheets = readXlsx(original), checks = [], touched = new Set();
    const put = (sheet, ref, value, heading, there) => {
      const next = newCell(files, sheet.cells, ref, value, heading);
      if (next.amount && deps.sources && !there) {
        const bare = same(next.amount).replace('-', ''), known = numbersOf(deps.sources.given);
        if ((next.amount.scale || isMoney(heading)) && next.amount.units && !known.has(bare)) throw new OfficeFileError(`${ref} 格的 ${plain(next.amount)} 在用户的话和已读的资料里都找不到，请核对。`);
      }
      files.set(sheet.part, Buffer.from(setCell(files.get(sheet.part).toString('utf8'), ref, next.make)));
      touched.add(sheet.name + '!' + ref);
      checks.push([sheet.name, ref, next.check]);
    };
    for (const change of changes) {
      const ref = String(change?.cell ?? '').toUpperCase().replace(/\$/g, ''), sheet = change?.sheet ? sheets.find(one => one.name === change.sheet) : sheets.length === 1 ? sheets[0] : null;
      if (!sheet) throw new OfficeFileError(`请写明工作表，可选：${sheets.map(one => one.name).join('、')}。`);
      if (!/^[A-Z]{1,3}[1-9]\d{0,6}$/.test(ref) || columnOf(ref) > 16384 || +/\d+$/.exec(ref)[0] > 1048576) throw new OfficeFileError('cell 要写成 B3 这样。');
      put(sheet, ref, change.value, headingOf(sheet.cells, ref));
    }
    let fixed = 0;
    if (spec.fix) for (const {sheet, ref, value, heading} of textNumbers(sheets)) { if (!touched.has(sheet.name + '!' + ref)) { put(sheet, ref, decimal(value) ? plain(decimal(value)) : value, heading, true); fixed++; } }
    const count = await calculated(files, deps, touched);
    bytes = zip(files);
    const after = readXlsx(bytes);
    for (const [name, ref, check] of checks) if (!check(after.find(one => one.name === name).cells.get(ref))) throw mismatch(`${name} 的 ${ref} 格`);
    // Nothing but the cells named here, and the results of formulas, is any different.
    sheets.forEach(sheet => {
      const now = after.find(one => one.name === sheet.name)?.cells;
      for (const ref of new Set([...sheet.cells.keys(), ...now?.keys() ?? []])) {
        if (touched.has(sheet.name + '!' + ref)) continue;
        const a = sheet.cells.get(ref), b = now?.get(ref);
        if ((a?.formula ?? null) !== (b?.formula ?? null) || a?.formula == null && (a?.value ?? null) !== (b?.value ?? null)) throw mismatch(`${sheet.name} 的 ${ref} 格`);
      }
    });
    const left = auditXlsx(bytes);
    summary = `改了 ${changes.length} 格${fixed ? `，另把 ${fixed} 格文字形式的数字改成数字` : ''}${count ? `，重新计算了 ${count} 个公式` : ''}，已重新打开核对，其他格没有变。` + (left.length ? '\n还需处理：' + left.join('') : '');
  } else {
    const parts = format === 'docx' ? [...files.keys()].filter(name => /^word\/(?:document|header\d*|footer\d*)\.xml$/.test(name)) : [...files.keys()].filter(name => /^ppt\/slides\/slide\d+\.xml$/.test(name));
    const textOf = () => parts.map(name => flatten(readBlocks(files.get(name).toString('utf8'))));
    const all = found => JSON.stringify(found);
    if (deps.sources) checkSources([...changes].map(one => ({kind: 'text', text: String(one?.replace ?? '')})), deps.sources);
    let times = 0;
    for (const change of changes) {
      if (typeof change?.find !== 'string' || !change.find || typeof change.replace !== 'string' || /\n/.test(change.find + change.replace)) throw new OfficeFileError('changes 每项写 find 和 replace，都是一段内的文字。');
      const before = textOf();
      let hits = 0;
      for (const name of parts) { const [source, n] = replaceWords(files.get(name).toString('utf8'), change.find, change.replace); if (n) { files.set(name, Buffer.from(source)); hits += n; } }
      if (!hits) throw new OfficeFileError(`文件里没有找到“${change.find.slice(0, 40)}”，没有改动。请照原文写。`);
      const wanted = JSON.parse(all(before), (_, value) => typeof value === 'string' ? value.split(change.find).join(change.replace) : value);
      if (compact(all(wanted)) !== compact(all(textOf()))) throw mismatch('改后的文字');
      times += hits;
    }
    let added = '';
    if (spec.add?.length) {
      if (format !== 'docx') throw new OfficeFileError('add 只用于 Word。');
      const {blocks} = await readSections({sections: spec.add}, 'docx', deps.carry);
      checkSources(blocks.filter(one => !one.program), deps.sources);
      const source = files.get('word/document.xml').toString('utf8'), last = source.lastIndexOf('<w:sectPr'), end = source.lastIndexOf('</w:body>');
      if (end < 0) throw new OfficeFileError('这个 Word 文件的结构读不出来，不能追加。');
      const before = flatten(readBlocks(source)), at = last > source.lastIndexOf('</w:p>') ? last : end;
      // Headings of a foreign file have styles of their own: the look is written out, not named.
      files.set('word/document.xml', Buffer.from(source.slice(0, at) + wordBody(blocks, 9000).replace(/<w:pStyle [^>]*\/>/g, '') + source.slice(at)));
      compareBlocks(readBlocks(files.get('word/document.xml').toString('utf8')), [...before, ...expected(blocks)], '追加后的文件');
      added = `，末尾追加了 ${spec.add.length} 节`;
    }
    bytes = zip(files);
    // It opens in the engine as well, not only here.
    readPdf(await deps.convert(bytes, format, 'pdf'));
    summary = `改了 ${times} 处${added}，已重新打开核对，其他文字没有变。`;
  }
  const saved = await save(target, bytes, {root: deps.root, replace: target.file === place.file || deps.own?.has(target.file)});
  deps.own?.add(saved.file);
  return {...saved, text: `${located(saved)}\n${saved.renamed ? '同名文件已经存在，没有覆盖，新文件用了带编号的名字。\n' : ''}${summary}`};
}

// ---- a look at files made another way ---------------------------------------
/** Numbers kept as text in a column of amounts, which a sum counts as nothing. */
function textNumbers(sheets) {
  const found = [];
  for (const sheet of sheets) for (const [ref, cell] of sheet.cells) {
    if (!cell.text || cell.formula !== null || !cell.value || !decimal(cell.value)) continue;
    const heading = headingOf(sheet.cells, ref);
    if (isMoney(heading)) found.push({sheet, ref, value: cell.value, heading});
  }
  return found;
}
function auditXlsx(bytes) {
  const sheets = readXlsx(bytes), said = [], name = one => sheets.length > 1 ? `“${one.name}”的 ` : '';
  const texts = textNumbers(sheets);
  if (texts.length) said.push(`${name(texts[0].sheet)}${texts[0].ref} 等 ${texts.length} 格金额存成了文字，求和会得 0。`);
  for (const sheet of sheets) {
    const cells = [...sheet.cells.values()], empty = cells.filter(cell => cell.formula !== null && (cell.value === null || cell.value === '')), wrong = cells.filter(cell => cell.type === 'e');
    const long = cells.filter(cell => !cell.text && cell.formula === null && cell.value && isDigits(headingOf(sheet.cells, cell.ref)) && cell.value.replace(/\D/g, '').length > 11);
    if (empty.length) said.push(`${name(sheet)}${empty[0].ref} 等 ${empty.length} 格公式没有计算结果。`);
    if (wrong.length) said.push(`${name(sheet)}${wrong[0].ref} 等 ${wrong.length} 格是错误值 ${wrong[0].value}。`);
    if (long.length) said.push(`${name(sheet)}${long[0].ref} 等 ${long.length} 格号码存成了数字，可能已经丢位，应改成文字。`);
  }
  return said;
}
/** What is wrong with a finished file, in the person's words; [] when nothing is. */
export function auditOfficeFile(name, bytes) {
  const format = formatOf(name), kind = {xlsx: 'Excel', docx: 'Word', pptx: 'PowerPoint', pdf: 'PDF'}[format];
  if (format !== 'pdf' && Buffer.from(bytes).subarray(0, 8).toString('hex') === 'd0cf11e0a1b11ae1') return [`内容不是 .${format}，是旧格式或加了密码的文件，别的程序可能打不开。`];
  try {
    if (format === 'xlsx') return auditXlsx(bytes);
    if (format === 'docx') readDocx(bytes);
    if (format === 'pptx') readPptx(bytes);
    if (format === 'pdf' && !Buffer.from(bytes).subarray(0, 1024).includes('%PDF-')) throw Error();
    return [];
  } catch { return [`打不开，不是完整的 ${kind} 文件。`]; }
}
