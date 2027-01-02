// Reads an Office file or PDF of the case for the Agent, as words and cells, part by part. Word, PowerPoint and PDF go
// through the knowledge base's own reader; workbooks are read here, where formulas and numbers are at hand. Anything
// that could not be read is named in the result.
import { lstat, readFile } from 'node:fs/promises';
import path from 'node:path';
import { listOutputs } from './outputs.mjs';
import { OfficeFileError, placeFile } from './office-paths.mjs';
import { auditSheets } from './office-files.mjs';
import { besides, columnOf, readXlsx } from './office-read.mjs';

const SIZE = 3600, ROOM = 40 * 1024 * 1024, OLD = {'.doc': '.docx', '.xls': '.xlsx', '.ppt': '.pptx'};
const two = n => String(n).padStart(2, '0');
/** A day or time as it is meant, not as the number a workbook keeps. */
function moment(value, mac) {
  const seconds = Math.round((Number(value) + (mac ? 1462 : 0)) * 86400), at = new Date(Date.UTC(1899, 11, 30) + seconds * 1000);
  const time = seconds % 86400 ? `${two(at.getUTCHours())}:${two(at.getUTCMinutes())}:${two(at.getUTCSeconds())}` : '';
  return seconds < 86400 ? time || '0:00:00' : `${at.getUTCFullYear()}-${two(at.getUTCMonth() + 1)}-${two(at.getUTCDate())}` + (time && ' ' + time);
}
// The built-in numbers of dates and times, and any format that writes days, hours or years.
const dated = format => /^(?:1[4-9]|2[0-2]|2[7-9]|3[0-6]|4[5-7]|5[0-8])$/.test(format) || /[ymdhs]/i.test(String(format).replace(/"[^"]*"|\\.|\[[^\]]*\]/g, '')) && !/^(?:General|@)$/i.test(format);
/** A workbook keeps 4.35 as 4.3499999999999996. Office shows fifteen digits, and so do we. */
function digits(value) {
  // A whole number stays as it is: it may be an account number.
  if (!/^-?\d*\.?\d+(?:E[-+]?\d+)?$/i.test(value) || /^-?\d+$/.test(value) || value.replace(/\D/g, '').length <= 15 && !/e/i.test(value)) return value;
  const short = String(Number(Number(value).toPrecision(15)));
  return /e/.test(short) ? value : short;
}
function shownCell(cell, mac) {
  const value = cell.value === null ? '' : cell.text ? cell.value : cell.type === 'b' ? (cell.value === '1' ? 'TRUE' : 'FALSE') : cell.type !== 'e' && dated(cell.format) && Number.isFinite(Number(cell.value)) ? moment(cell.value, mac)
    : digits(cell.value);
  return cell.formula === null ? value : `${cell.value === null ? '（没有计算结果）' : value}（=${cell.formula || '共用公式'}）`;
}

/** Rows of a workbook from `sheet` and row `from` on. */
export function viewWorkbook(bytes, {sheet, from = 1} = {}) {
  const sheets = readXlsx(bytes, ROOM), out = [], unread = sheets.others.map(one => `工作表“${one}”是图表或特殊工作表，没有读`);
  const rowsOf = one => {
    const rows = new Map();
    for (const [ref, cell] of one.cells) {
      if (cell.value === null && cell.formula === null || cell.value === '' && cell.formula === null) continue;
      const row = +/\d+$/.exec(ref)[0];
      if (!rows.has(row)) rows.set(row, []);
      rows.get(row).push([columnOf(ref), ref, cell]);
    }
    return [...rows].sort((a, b) => a[0] - b[0]);
  };
  if (sheet !== undefined && !sheets.some(one => one.name === sheet)) throw new OfficeFileError(`没有工作表“${sheet}”，可选：${sheets.map(one => one.name).join('、')}。`);
  if (sheet === undefined && sheets.length === 1) sheet = sheets[0].name;
  if (sheet === undefined && from > 1) throw new OfficeFileError(`有几张工作表，接着读时请同时写 sheet，可选：${sheets.map(one => one.name).join('、')}。`);
  const listed = sheets.map(one => ({...one, rows: rowsOf(one)}));
  out.push('工作表：' + listed.map(one => `“${one.name}”${one.hidden ? '（隐藏）' : ''} ${one.rows.length} 行`).join('，') + '。');
  let size = 0, next = null;
  for (const one of sheet === undefined ? listed : listed.filter(one => one.name === sheet)) {
    const rows = one.rows.filter(([row]) => row >= (sheet === undefined ? 1 : from));
    if (next) { next.more.push(one.name); continue; }
    out.push(`【${one.name}】` + (rows.length ? '' : '没有内容'));
    const {notes, drawn} = besides(sheets, one.part);
    if (drawn) unread.push(`“${one.name}”有 ${drawn} 个图片、图表或图形`);
    for (const [row, cells] of rows) {
      let line = cells.sort((a, b) => a[0] - b[0]).map(([, ref, cell]) => `${ref} ${shownCell(cell, sheets.mac).replace(/\s*\n\s*/g, ' ')}`).join(' | ');
      if (size && size + line.length > SIZE) { next = {sheet: one.name, from: row, more: []}; break; }
      if (line.length > 3 * SIZE) { line = line.slice(0, 3 * SIZE); unread.push(`“${one.name}”第 ${row} 行太长，只读了前面一部分`); }
      out.push(line);
      size += line.length;
    }
    // With the last cells, what somebody noted on any of them.
    if (!next && notes.length) {
      out.push('批注：' + notes.slice(0, 40).map(([ref, words]) => `${ref} ${words.replace(/\s*\n\s*/g, ' ').slice(0, 300)}`).join(' | '));
      if (notes.length > 40 || notes.some(([, words]) => words.length > 300)) unread.push(`“${one.name}”的批注太多或太长，只读了一部分`);
    }
  }
  if (next) out.push(`没有读完。接着读写 sheet:"${next.sheet}"、from:"${next.from}"。` + (next.more.length ? `还没读的工作表：${next.more.join('、')}。` : ''));
  else {
    const later = sheet === undefined ? [] : listed.slice(listed.findIndex(one => one.name === sheet) + 1).map(one => one.name);
    out.push(later.length ? `“${sheet}”已读到末尾。后面还有工作表：${later.join('、')}。要接着读就写 sheet:"${later[0]}"。` : '已读到末尾。');
  }
  const wrong = auditSheets(sheets);
  if (wrong.length) out.push('程序核对：' + wrong.join(''));
  return {text: out.join('\n'), unread};
}

/** args: {file, sheet, from}. deps: {root, said, words({kind, from, bytes}) by the knowledge base's reader, convert}. */
export async function readOfficeFile(args, deps) {
  let kind = path.extname(String(args.file ?? '').trim()).toLowerCase();
  if (!['.docx', '.xlsx', '.pptx', '.pdf'].includes(OLD[kind] ?? kind)) throw new OfficeFileError('只读 Word、Excel、PowerPoint 和 PDF。其他文件用 read。');
  const place = await placeFile(deps.root, args.file, {said: deps.said, reading: true}), info = await lstat(place.file).catch(() => null);
  if (!info?.isFile()) {
    const names = (await listOutputs(deps.root)).filter(one => /\.(?:docx?|xlsx?|pptx?|pdf)$/i.test(one.name)).slice(0, 12).map(one => one.id);
    throw new OfficeFileError(`没有找到“${args.file}”。` + (names.length ? `本案文件里有：${names.join('、')}。` : '本案文件里没有这类文件。'));
  }
  if (info.size > 50 * 1024 * 1024) throw new OfficeFileError('文件超过 50 MB，读不了。请用户拆成几份。');
  let bytes = await readFile(place.file);
  const from = /^\s*(\d{1,7})(?:\.(\d{1,7}))?\s*$/.exec(String(args.from ?? '1'));
  if (!from || +from[1] < 1) throw new OfficeFileError('from 照上次结果里给的写，如 "3"。');
  // An old file is read from a copy the office engine writes in today's format. The file itself stays.
  const old = OLD[kind];
  if (old) {
    try { bytes = await deps.convert(bytes, kind.slice(1), old.slice(1)); }
    catch (error) { throw error instanceof OfficeFileError ? new OfficeFileError('这个旧格式文件读不出来，可能已损坏或有密码。请用户另存成新格式后再放进来。') : error; }
    kind = old;
  }
  let text, unread;
  if (kind === '.xlsx') {
    try { ({text, unread} = viewWorkbook(bytes, {sheet: args.sheet, from: +from[1]})); }
    catch (error) { throw error instanceof OfficeFileError ? error : error?.unread ? new OfficeFileError('这个工作簿内容太多，读不了。请用户拆成几份。') : new OfficeFileError('这个工作簿打不开，可能已损坏、有密码，或内容不是扩展名所示的格式。'); }
  } else {
    const found = await deps.words({kind, from: [+from[1], +(from[2] ?? 0)], bytes});
    if (found.refused) throw new OfficeFileError(found.refused);
    const {items, next, total, unit} = found, first = +from[1];
    unread = found.unread;
    // A paragraph of the text needs no place. Everything else says where it stands.
    text = [`共 ${total} ${unit}，这次从第 ${first} ${unit}读起。`, ...items.map(([where, words]) => (/^正文 · 第 \d+ 段$/.test(where) ? '' : `【${where}】`) + words),
      next ? `没有读完。接着读写 from:"${next[1] ? next.join('.') : next[0]}"。` : '已读到末尾。'].join('\n');
  }
  return {text: `${path.basename(place.file)}${old ? '（旧格式，按转换后的副本读）' : ''}\n${text}\n` + (unread.length ? `没有读到的内容：${unread.join('；')}。答复时要向用户说明，不能猜。` : '这一部分没有读不出的内容。')};
}
