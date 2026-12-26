// What a cell of a table is: an amount, a count, a date, or text that must keep every digit. Amounts are worked on as
// decimal text and BigInt, never as floating point. One reading serves Excel, Word, PowerPoint and PDF alike.
import { OfficeFileError } from './office-paths.mjs';

export const TYPES = ['text', 'amount', 'integer', 'number', 'percent', 'date'];
const DIGITS = /账号|帐号|卡号|账户|帐户|证件|身份证|电话|手机|联系方式|编号|代码|邮编|号码|\bIP\b|\bMAC\b|^(?:account|card|id)\b|(?<!序)号(?:[（(].*)?$|[^打刷贺]卡(?:[（(].*)?$/i;
const MONEY = /金额|余额|收入|支出|发生额|借方|贷方|合计|小计|总额|总计|价款|单价|费用|本金|利息|(?:转出|转入|存入|支取)(?:额|数)?(?:[（(].*)?$|(?:付款|收款|交易|欠款|借款|还款)额/;
const COUNT = /笔数|次数|人数|户数|天数|数量|件数|个数|序号/, YEAR = /^(?:年|月|年份|年度|月份|.*(?:年份|年度|月份))$/;
export const UNSUMMED = /余额|单价|汇率|利率|比例|占比|序号/;
/** A column of account, card or serial numbers. 账户余额 is an amount all the same. */
export const isDigits = name => DIGITS.test(name) && !(MONEY.test(name) && !/号/.test(name));
export const isMoney = name => MONEY.test(name) && !isDigits(name) && !COUNT.test(name) && !/日期|时间|大写|说明|备注/.test(name);
export const isAmount = name => MONEY_WORD.test(name) && isMoney(name);
export const isCount = name => COUNT.test(name) || YEAR.test(name);
// A label that says its row adds others up. Written with blanks between, before or behind other words it is one too.
const label = text => text.replace(/\s+/g, '').replace(/[：:]$/, '').replace(/[（(][^（()）]*[)）]$/, '');
export const isTotal = text => /^(?:本页|全部|全案|各项|金额|总)?(?:合计|总计|共计|总额)(?:金额|数|额)?$|^(?:grand)?total$/i.test(label(text));
/** The sum of a table named by its time: 本月合计. 转入合计 at the end of a summary is a line of its own. */
const isSpan = text => /^(?:(?:本|当|全|上)(?:页|日|周|月|季度?|年度?|期|次|表)|(?:\d{2,4}年)?(?:\d{1,2}|十?[一二三四五六七八九十])月份?|\d{4}年度?)?(?:合计|总计|共计|小计)(?:金额|数|额)?$|^subtotal$/i.test(label(text));
const isPart = text => /^(?:合计|总计|共计|小计|subtotal|total)|(?:合计|总计|共计|小计|subtotal)$/i.test(label(text));
/** An amount by its own look: thousands set apart, or written to the cent. */
const looksMoney = value => typeof value === 'string' && /^[-+]?(?:[¥￥$€£]\s*)?[-+]?(?:\d{1,3}(?:[,，]\d{3})+(?:\.\d+)?|\d+\.\d{2})\s*元?$/.test(value.trim());
export { looksMoney };

/** Exact decimal of a written number, or null. A thousands separator must stand where one belongs. */
export function decimal(value) {
  if (typeof value === 'number') {
    // Past 15 digits the number has already been rounded on its way here.
    if (!Number.isFinite(value) || Math.abs(value) >= 1e15) return null;
    value = String(value);
  }
  let text = String(value).normalize('NFKC').replace(/\s+/g, '').replace(/^([-+]?)[¥$€£]/, '$1').replace(/^[¥$€£]([-+]?)/, '$1').replace(/元$/, '').replace(/−/g, '-');
  const found = /^([-+]?)(\d+|\d{1,3}(?:,\d{3})+)(?:\.(\d+))?$/.exec(text);
  if (!found) return null;
  const whole = found[2].replace(/,/g, '').replace(/^0+(?=\d)/, ''), part = found[3] ?? '';
  const units = BigInt(whole + part);
  return {units: found[1] === '-' ? -units : units, scale: part.length};
}
export const plain = ({units, scale}) => {
  const digits = (units < 0n ? -units : units).toString().padStart(scale + 1, '0');
  return (units < 0n ? '-' : '') + (scale ? digits.slice(0, -scale) + '.' + digits.slice(-scale) : digits);
};
export function sum(values) {
  const scale = Math.max(0, ...values.map(one => one.scale));
  return {units: values.reduce((all, one) => all + one.units * 10n ** BigInt(scale - one.scale), 0n), scale};
}
export const equal = (a, b) => sum([a, {units: -b.units, scale: b.scale}]).units === 0n;
/** 5,190.12: at least `places` decimals, and every one that is written. */
export function grouped(value, places = 2) {
  const [whole, part = ''] = plain(value).split('.');
  const shown = part.length > places ? part.replace(/0+$/, '').padEnd(places, '0') : part.padEnd(places, '0');
  return whole.replace(/\B(?=(\d{3})+$)/g, ',') + (shown ? '.' + shown : '');
}
const significant = value => plain(value).replace(/^-/, '').replace('.', '').replace(/^0+/, '').length;

/** {serial, text, timed} of a written date, or null. A day that is none (2 月 30 日) is refused, not moved on. */
export function date(value) {
  const text = String(value).normalize('NFKC').trim();
  const found = /^(\d{4})(?:-(\d{1,2})-(\d{1,2})|\/(\d{1,2})\/(\d{1,2})|\.(\d{1,2})\.(\d{1,2})|年(\d{1,2})月(\d{1,2})日?|(\d{2})(\d{2}))(?:[T\s]*(\d{1,2}):(\d{2})(?::(\d{2}))?)?$/.exec(text);
  if (!found) return null;
  const year = +found[1], [month, day] = found.slice(2, 12).filter(one => one !== undefined).map(Number);
  const [hour, minute, second] = [found[12] ?? 0, found[13] ?? 0, found[14] ?? 0].map(Number);
  const at = new Date(Date.UTC(year, month - 1, day));
  if (year < 1901 || at.getUTCMonth() !== month - 1 || at.getUTCDate() !== day || hour > 23 || minute > 59 || second > 59) return null;
  const days = Math.round((at.getTime() - Date.UTC(1899, 11, 30)) / 86400000), seconds = hour * 3600 + minute * 60 + second;
  const two = n => String(n).padStart(2, '0'), timed = found[12] !== undefined;
  return {timed, serial: seconds ? String(days + seconds / 86400) : String(days),
    text: `${year}-${two(month)}-${two(day)}` + (timed ? ` ${two(hour)}:${two(minute)}:${two(second)}` : '')};
}

const blank = value => value === null || value === undefined || String(value).trim() === '';
const MONEY_WORD = /金额|余额|收入|支出|发生额|借方|贷方|合计|小计|总额|总计|价款|单价|费用|本金|利息/;
// A formula that works something out: it names a cell or calls a function, in no other words.
const isWorked = value => /[A-Z]{1,3}\$?\d|\w\(/i.test(value) && !/[\u3400-\u9fff]/.test(value.replace(/"[^"]*"|'[^']*'/g, '').replace(/[\u3400-\u9fff\w]+!/g, ''));
const isFormula = value => typeof value === 'string' && /^=\s*\S/.test(value);

function columnType(name, given, values) {
  // The heading decides what a column is. A number of an account never becomes a quantity, whatever it was called.
  const all = test => values.length > 0 && values.every(test), money = MONEY.test(name);
  if (isDigits(name)) return 'text';
  if (given === undefined && /日期|时间/.test(name) && all(one => date(one))) return 'date';
  if (YEAR.test(name) && given !== 'date' && all(one => /^\d{1,4}$/.test(String(one).trim()))) return 'year';
  if (isMoney(name) && ['number', 'integer'].includes(given)) return 'amount';
  if (given && given !== 'text') return given;
  if (money && !COUNT.test(name) && !/大写|说明|备注/.test(name) && (given === undefined ? !/日期|时间/.test(name) && (MONEY_WORD.test(name) || all(one => decimal(one))) : all(one => decimal(one)))) return 'amount';
  if (given === undefined && COUNT.test(name) && all(one => decimal(one))) return values.some(one => /\./.test(String(one))) ? 'number' : 'integer';
  if (all(looksMoney)) return 'amount';
  if (given) return given;
  if (all(one => typeof one === 'number' || (decimal(one) && !/^[-+]?0\d/.test(String(one)) && String(one).replace(/\D/g, '').length < 10)))
    return values.some(one => /\./.test(String(one))) ? 'amount' : 'integer';
  return 'text';
}

/**
 * A table as asked for, read once: {columns: [{name, type}], rows: [[cell]], totalRow}. A cell is {kind, ...} with
 * kind text, blank, decimal, date or formula. Anything not plainly readable is refused with its place, never written
 * as text in a column of numbers.
 */
export function readTable(table, {formulas = false, label = '表格'} = {}) {
  if (!table || !Array.isArray(table.columns) || !table.columns.length || !Array.isArray(table.rows)) throw new OfficeFileError(`${label}要有 columns 和 rows。`);
  const given = table.columns.map(one => typeof one === 'string' ? {name: one} : one ?? {});
  if (given.length > 60) throw new OfficeFileError(`${label}最多 60 列。`);
  given.forEach((one, at) => {
    if (typeof one.name !== 'string' || !one.name.trim()) throw new OfficeFileError(`${label}第 ${at + 1} 列缺少列名。`);
    if (one.type !== undefined && !TYPES.includes(one.type)) throw new OfficeFileError(`${label}“${one.name}”列的 type 只能是 ${TYPES.join('、')}。`);
  });
  const rows = table.rows.map((row, at) => {
    if (!Array.isArray(row)) throw new OfficeFileError(`${label}第 ${at + 1} 行要写成数组，顺序同 columns。`);
    if (row.length !== given.length) throw new OfficeFileError(`${label}第 ${at + 1} 行有 ${row.length} 格，列名有 ${given.length} 个，请对齐。`);
    if (row.some(one => one !== null && typeof one === 'object')) throw new OfficeFileError(`${label}第 ${at + 1} 行的格子只能是文字或数字。`);
    return row;
  });
  // The first words of a row: a number, a serial number or a day before them names no row.
  const marked = row => row.find(one => typeof one === 'string' && !blank(one) && !decimal(one) && !date(one) && !isFormula(one))?.trim() ?? '';
  // Sums among the rows they add up. A table of nothing but sums has none that counts twice.
  const some = parts => parts.includes(true) && parts.includes(false);
  // 本月合计 below plain rows is their total as well.
  const ends = rows.length > 1 && (isTotal(marked(rows.at(-1))) || isSpan(marked(rows.at(-1))) && !rows.slice(0, -1).some(row => isPart(marked(row))));
  const body = ends ? rows.slice(0, -1) : rows;
  // A column of nothing but calculations holds quantities, whatever its heading says.
  const worked = at => { const kept = body.map(row => row[at]).filter(value => !blank(value)); return kept.length > 0 && kept.every(value => isFormula(value) && isWorked(value)); };
  const columns = given.map((one, at) => ({name: one.name.trim(),
    type: one.type === undefined && !isMoney(one.name) && worked(at) ? 'number' : columnType(one.name.trim(), one.type, body.map(row => row[at]).filter(value => !blank(value) && !isFormula(value)))}));
  const cells = rows.map((row, r) => row.map((value, c) => {
    const {name, type} = columns[c], where = `${label}第 ${r + 1} 行“${name}”`;
    if (blank(value)) return {kind: 'blank'};
    if (typeof value === 'number' && !(Math.abs(value) < 1e15)) throw new OfficeFileError(`${where}位数太多，写成数字会丢位，请加引号写成文字。`);
    if (type === 'text' && isFormula(value) && isWorked(value)) throw new OfficeFileError(`${where}是公式，但这一列是文字，写进去不会计算。请把这列的 type 写成 number 或 amount，或去掉公式。`);
    // Only a column of quantities is worked out. A remark that begins with = stays what it says.
    if (type !== 'text' && isFormula(value)) {
      if (!formulas) throw new OfficeFileError(`${where}是公式。这种文件不会计算，请去掉公式，要合计就把列名写进 total。`);
      const formula = value.trim().slice(1).trim();
      if (formula.length > 1000 || /[[\]|]|https?:|WEBSERVICE|\bCALL\b|REGISTER/i.test(formula)) throw new OfficeFileError(`${where}的公式不能用，请只引用本工作簿的单元格。`);
      return {kind: 'formula', formula};
    }
    if (type === 'text') {
      const text = String(value).replace(/\r\n?/g, '\n').replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\ufffe\uffff]/g, '');
      if (text.length > 32000) throw new OfficeFileError(`${where}的文字太长。`);
      return {kind: 'text', text};
    }
    if (ends && r === rows.length - 1 && String(value).trim() === marked(row)) return {kind: 'text', text: String(value).trim()};
    if (type === 'date') {
      const found = date(value);
      if (!found) throw new OfficeFileError(`${where}写的“${String(value).slice(0, 30)}”不是有效日期，请写成 2025-01-31，没有就留空。`);
      return {kind: 'date', ...found};
    }
    const percent = type === 'percent' && typeof value === 'string' && /[%％]\s*$/.test(value);
    const number = decimal(percent ? value.replace(/[%％]\s*$/, '') : value);
    if (!number) throw new OfficeFileError(`${where}写的“${String(value).slice(0, 30)}”不是数字，请写成 1234.56，没有就留空。`);
    if (type === 'percent' && !percent) throw new OfficeFileError(`${where}请写成带 % 的百分数，如 12.5%。`);
    if (percent) number.scale += 2;
    if (['integer', 'year'].includes(type) && plain(number).includes('.') && !/\.0+$/.test(plain(number))) throw new OfficeFileError(`${where}应是整数，写的是 ${plain(number)}。`);
    if (significant(number) > 15) throw new OfficeFileError(`${where}超过 15 位，Excel 会丢位。是号码就把这列的 type 写成 text。`);
    return {kind: 'decimal', value: number};
  }));
  // A name that is no column, or no column to add up, does not cost the file: what can be added up is.
  const said = [table.total ?? []].flat().map(one => String(one ?? '').trim()), adds = one => ['amount', 'integer', 'number'].includes(one.type) && !UNSUMMED.test(one.name);
  let wanted = [...new Set(said)].filter(name => columns.some(one => one.name === name && adds(one))), apart = false;
  if (wanted.length < new Set(said.filter(Boolean)).size || said.length && !wanted.length) {
    const money = columns.findIndex(one => /币种|货币/.test(one.name)), mixed = money >= 0 && new Set(body.map(row => String(row[money] ?? '').trim())).size > 1, sums = columns.filter(one => adds(one) && !(mixed && one.type === 'amount'));
    apart = mixed && columns.some(one => one.type === 'amount' && !wanted.includes(one.name));
    wanted = columns.filter(one => wanted.includes(one.name) || sums.includes(one) && (one.type === 'amount' || /笔数|次数/.test(one.name) || sums.length === 1 && !/年龄|周岁/.test(one.name))).map(one => one.name);
    if (!wanted.length && !apart && said.some(Boolean)) throw new OfficeFileError(`${label}没有“${said.find(Boolean)}”这一列可以相加，不能合计。total 只写要相加的列名。是本案流水就不用自己列表：把 table 换成 case_flows，明细和合计由程序写。`);
  }
  // `apart`: amounts in several currencies are not added up, though a total was wanted.
  const read = {columns, rows: cells, totalRow: ends, ...(apart && !ends ? {apart} : {}), parted: some(body.map(row => isPart(marked(row)) || row.some(one => typeof one === 'string' && /^小计$/.test(one.replace(/\s+/g, '')))))};
  if (wanted.length && !ends) {
    if (!cells.length) throw new OfficeFileError(`${label}没有数据行，不能合计。`);
    // The word stands in the first column that is not itself added up.
    const at = columns.findIndex(one => !wanted.includes(one.name));
    cells.push(columns.map((one, c) => wanted.includes(one.name) ? {kind: 'total'} : c === at ? {kind: 'text', text: '合计'} : {kind: 'blank'}));
    read.totalRow = true;
  } else if (ends) {
    for (const name of wanted) cells.at(-1)[columns.findIndex(one => one.name === name.trim())] = {kind: 'total'};
  }
  if (read.totalRow) checkTotals(read, label);
  return read;
}

const lettersOf = at => { let out = ''; for (let n = at + 1; n > 0; n = Math.floor((n - 1) / 26)) out = String.fromCharCode(65 + (n - 1) % 26) + out; return out; };
export { lettersOf };

/** Whether a formula adds up rows above its own in its column: a sum of parts, which a total would count again. */
const addsUp = (formula, letter, row) => /SUM|SUBTOTAL/i.test(formula) && [...formula.matchAll(/\$?([A-Z]{1,3})\$?(\d+)\s*:\s*\$?([A-Z]{1,3})\$?(\d+)/gi)].some(one => one[1].toUpperCase() === letter && one[3].toUpperCase() === letter && +one[4] <= row)
  || new RegExp(`^\\+?\\$?${letter}\\$?\\d+(?:\\s*\\+\\s*\\$?${letter}\\$?\\d+)+$`, 'i').test(formula);

/** The 合计 row against the rows above it, added up here. A sum the program can tell is wrong is never written. */
function checkTotals({columns, rows, parted}, label) {
  const above = rows.slice(0, -1), last = rows.at(-1);
  const kinds = columns.findIndex(one => /币种|货币/.test(one.name));
  const mixed = kinds >= 0 && new Set(above.map(row => row[kinds].text?.trim() || '人民币').map(one => /^(CNY|RMB|人民币元?)$/i.test(one) ? 'CNY' : one.toUpperCase())).size > 1;
  columns.forEach((column, c) => {
    const cell = last[c], amounts = ['amount', 'number'].includes(column.type);
    if (!['decimal', 'formula', 'total'].includes(cell.kind)) return;
    if (UNSUMMED.test(column.name) && cell.kind !== 'total') return;
    if (mixed && amounts) throw new OfficeFileError(`${label}里有几种币种，“${column.name}”不能加在一起。请每种币种各做一张表。`);
    if (parted && cell.kind !== 'total' && !(cell.kind === 'formula' && new RegExp(`^SUM\\(\\s*\\$?${lettersOf(c)}\\$?2\\s*:\\s*\\$?${lettersOf(c)}\\$?${rows.length}\\s*\\)$`, 'i').test(cell.formula))) return;
    if (parted || cell.kind === 'total' && above.some((row, r) => row[c].kind === 'formula' && addsUp(row[c].formula, lettersOf(c), r + 1))) throw new OfficeFileError(`${label}里已有小计行，合计会重复相加。请去掉小计行再合计。`);
    const values = above.map(row => row[c]), known = values.every(one => ['decimal', 'blank'].includes(one.kind));
    const right = known ? sum(values.filter(one => one.kind === 'decimal').map(one => one.value)) : null;
    if (cell.kind === 'decimal') {
      if (right && !equal(cell.value, right)) throw new OfficeFileError(`${label}“${column.name}”的合计写的是 ${plain(cell.value)}，按各行相加是 ${plain(right)}。请核对各行，或把合计行去掉、改用 total 由程序计算。`);
    }
    const letter = lettersOf(c), whole = `SUM(${letter}2:${letter}${rows.length})`;
    if (cell.kind === 'formula') {
      const simple = /^SUM\(\s*\$?([A-Z]+)\$?(\d+)\s*:\s*\$?([A-Z]+)\$?(\d+)\s*\)$/i.exec(cell.formula);
      // Any other formula is worked out by the spreadsheet engine and shown as it comes.
      if (!simple) return;
      if (simple[1].toUpperCase() !== letter || simple[3].toUpperCase() !== letter || +simple[2] > 2 || +simple[4] !== rows.length)
        throw new OfficeFileError(`${label}“${column.name}”的合计公式没有正好覆盖全部数据行，应为 =${whole}。列名在第 1 行，数据从第 2 行开始。`);
    }
    if (right && significant(right) > 15) throw new OfficeFileError(`${label}“${column.name}”的合计超过 15 位，Excel 会丢位。`);
    // Rows that are worked out themselves: the engine's sum is held to the one that was written.
    last[c] = {kind: 'formula', formula: whole, value: right ?? (cell.kind === 'decimal' ? cell.value : undefined), typed: !right, sum: true};
  });
}

/** A cell as Word, PowerPoint and PDF show it, and as a person reads it. */
export function shown(cell, type) {
  if (cell.kind === 'blank') return '';
  if (cell.kind === 'text' || cell.kind === 'date') return cell.text;
  if (!cell.value) { if (cell.words ?? cell.raw) return cell.words ?? cell.raw; if (cell.words === '') return ''; throw new OfficeFileError('有一格公式没有算出结果。'); }
  if (type === 'year') return plain(cell.value);
  if (type === 'percent') return grouped({units: cell.value.units * (cell.value.scale < 2 ? 10n ** BigInt(2 - cell.value.scale) : 1n), scale: Math.max(cell.value.scale, 2) - 2}, 0) + '%';
  return grouped(cell.value, type === 'amount' ? 2 : 0);
}
