// Makes and changes the Agent's Word, Excel, PowerPoint and PDF files. The model gives content; amounts are typed and
// added up here, the finished file is opened again and compared with what was asked, and only then is it put in place.
import { createHash, randomUUID } from 'node:crypto';
import { constants } from 'node:fs';
import { copyFile, link, lstat, mkdir, readFile, rename, unlink, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { listOutputs, resolveOutput } from './outputs.mjs';
import { OfficeFileError, placeFile } from './office-paths.mjs';
import { buildDocx, buildPptx, buildXlsx, sheetNames, slidesOf, textCell, wordBody, xml } from './office-build.mjs';
import { bareHeading, columnsAsked, countAsked, extrasAsked, headingOf as knownHeading, isOpen, kindAsked, looksAsked, nameAsked, severalAsked, onlyCount } from './office-asked.mjs';
import { amountless, conditionsOf, isSum, omitted, saidOf, unfilled, withFigures } from './office-books.mjs';
import { attribute, columnOf, decoded, readBlocks, readDocx, readPdf, readPptx, readXlsx, tagged } from './office-read.mjs';
import { date, decimal, equal, isAmount, isCount, isDigits, isMoney, lettersOf, looksMoney, plain, readTable, shown } from './office-values.mjs';
import { unzip, zip } from './office-zip.mjs';

export { OfficeFileError };
export const FORMATS = ['docx', 'xlsx', 'pptx', 'pdf'];
const formatOf = name => path.extname(String(name).trim()).slice(1).toLowerCase();
const DETAILS = ['时间', '付款方', '付款账号', '收款方', '收款账号', '币种', '金额', '摘要', '交易流水号', '原件位置', '状态'];
const ROWS = {docx: 1000, pdf: 1000, pptx: 100, xlsx: 20_000};

// ---- numbers the model writes ----------------------------------------------
const MONEY = /(?<![\w.,-])(?:[¥￥$]\s*)?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(万|亿)?\s*(元|块|美元|港元|港币|人民币|CNY|USD|HKD)?(?![\w.]*\d)/g;
const same = number => plain(number).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
/**
 * Every number a text can be read to hold, without its sign, each once and in one spelling. 890.12，4300 is a list and
 * 4,300.50 one number, and only its writer knows which: both readings count.
 */
function numbersOf(text) {
  const found = new Set(), add = (number, times = 1n) => { const value = decimal(number); if (value) found.add(same({units: value.units * times, scale: value.scale})); };
  for (const [, run, unit] of String(text).normalize('NFKC').matchAll(/(\d[\d,.]*)\s*([千万亿]?)/g)) {
    const pieces = run.split(',').map(one => one.replace(/\.+$/, ''));
    pieces.forEach((one, at) => {
      for (let to = at, whole = one; ; whole += pieces[++to]) {
        add(whole);
        if (unit && to === pieces.length - 1) add(whole, {千: 1000n, 万: 10_000n, 亿: 100_000_000n}[unit]);
        if (one.length > 3 || whole.includes('.') || !/^\d{3}(?:\.\d+)?$/.test(pieces[to + 1] ?? '')) break;
      }
    });
  }
  // 五万元, 伍仟元整, 3万5千, 三万五: words of tens and thousands, with figures among them or not.
  for (const [run] of String(text).normalize('NFKC').matchAll(/(?:\d+(?:\.\d+)?|[〇零一二两三四五六七八九壹贰叁肆伍陆柒捌玖十百千万亿拾佰仟萬億])+(?:[元圆块][零整正]?(?:[\d一二两三四五六七八九壹贰叁肆伍陆柒捌玖][角毛])?零?(?:[\d一二两三四五六七八九壹贰叁肆伍陆柒捌玖]分)?)?/g)) for (const one of spoken(run)) add(one);
  return found;
}
const FIGURES = {〇: 0, 零: 0, 一: 1, 壹: 1, 二: 2, 两: 2, 贰: 2, 三: 3, 叁: 3, 四: 4, 肆: 4, 五: 5, 伍: 5, 六: 6, 陆: 6, 七: 7, 柒: 7, 八: 8, 捌: 8, 九: 9, 玖: 9};
const TENS = {十: 10, 拾: 10, 百: 100, 佰: 100, 千: 1000, 仟: 1000, 万: 10_000, 萬: 10_000, 亿: 100_000_000, 億: 100_000_000};
/** The numbers a run of number words can mean, as text. Counted in hundredths: 1.25万 stays exact. */
function spoken(words) {
  const [run, rest = ''] = words.split(/[元圆块]/), cents = [...rest.matchAll(/(.)([角毛分])/g)].reduce((sum, [, one, unit]) => sum + (FIGURES[one] ?? Number(one)) * (unit === '分' ? 1 : 10), 0);
  if (!/[^\d.]/.test(run) && !cents) return [];
  let whole = 0, part = 0, digit = null, last = 0, gap = false;
  for (const [one] of run.matchAll(/\d+(?:\.\d+)?|[^\d.]/g)) {
    if (one in TENS) {
      const unit = TENS[one];
      if (unit < 10_000) part += (digit ?? 100) * unit; else { part += digit ?? 0; whole = unit === 100_000_000 ? (whole + (part || 100)) * unit : whole + (part || 100) * unit; part = 0; }
      digit = null; last = unit; gap = false;
    } else { const value = one in FIGURES ? FIGURES[one] * 100 : Math.round(Number(one) * 100); if (value === 0) gap = true; digit = value; }
  }
  const total = whole + part + (digit ?? 0) + cents, out = cents ? [total, total - cents] : [total];
  // 五万元五分利: the 分 is no money there. 三万五 is 35,000.
  if (digit !== null && last > 10 && !gap && !cents && digit < 1000) out.push(whole + part + digit * last / 10);
  return out.filter(one => Number.isSafeInteger(one) && one > 0).map(one => plain({units: BigInt(one), scale: 2}));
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

/** Whether a number under this heading has to come from somewhere. A count the model made itself does not. */
const owed = (value, heading, type) => value.units !== 0n && !['percent', 'year'].includes(type) && !isCount(heading)
  && (type === 'amount' || isMoney(heading) || value.scale > 0 || Math.abs(Number(plain(value))) >= 1000);
/** Numbers written into a formula: all but the days of a year and round factors. */
const literals = formula => [...formula.replace(/"[^"]*"|'[^']*'!|\bDATE\([^()]*\)/gi, ' ').matchAll(/(?<![\w.$])\d+(?:\.\d+)?(?![\w.(!])/g)].map(([one]) => one).filter(one => Number(one) >= 100 && !/^(?:36[0567]|10+)$/.test(one));

/**
 * Amounts typed by the model are held to what it was given: the person's words, what was read, this file's own sums.
 * In a table, the ones it knows only from the books must come over by the program.
 */
async function checkSources(blocks, sources, hinted) {
  if (!sources) return;
  const given = numbersOf(sources.given), books = numbersOf(sources.books ?? ''), own = new Set(), bare = value => same(value).replace('-', '');
  const hint = async one => {
    const conditions = hinted ? await hinted(one) : sources.asked?.[0] ?? {};
    return conditions ? JSON.stringify({case_flows: {...conditions, show: 'sums'}}) : 'case_flows，条件里写明这张表是谁付款或谁收款，show 写成 sums';
  };
  for (const one of blocks) if (one.kind === 'table') for (const row of one.table.rows) for (const cell of row) if (cell.value) own.add(bare(cell.value));
  for (const one of blocks) {
    if (one.kind === 'table' && !one.carried) for (const [r, row] of one.table.rows.entries()) for (const [c, cell] of row.entries()) {
      const {name, type} = one.table.columns[c], where = `表格第 ${r + 1} 行“${name}”`;
      if (cell.kind === 'formula') {
        const typed = literals(cell.formula).find(number => !given.has(bare(decimal(number))));
        if (typed) throw new OfficeFileError(`${where}的公式里写了 ${typed}，在用户的话和已读的资料里找不到。公式只引用单元格，数字放在单元格里。`);
      }
      // 1.25 under 万元 is the 12,500 the person wrote.
      const whole = cell.kind === 'decimal' && /万元/.test(name) && bare({units: cell.value.units * 10_000n, scale: cell.value.scale});
      if (cell.kind !== 'decimal' || !owed(cell.value, name, type) || given.has(bare(cell.value)) || whole && given.has(whole)) continue;
      throw new OfficeFileError(`${where}的 ${plain(cell.value)} ` + (books.has(bare(cell.value))
        ? `是本案流水里的金额，不要抄写，也不要留空。把这一节的 table 删掉，换成 ${await hint(one)}，金额和合计由程序从数据库取。要逐笔明细就把 show 写成 rows。`
        : '在用户的话和已读的资料里都找不到。请核对；本案流水的金额用 case_flows 由程序取数，算出来的数用公式或 total。'));
    }
    if (one.kind === 'table') continue;
    for (const [words, number] of amountsOf(one.text)) if (!given.has(number) && !books.has(number) && !own.has(number))
      throw new OfficeFileError(`文字里的“${words}”在用户的话、已读的资料和本文件的表格里都找不到，请核对或删去。`);
  }
}

const OPEN = '(?:待|未|没有?|尚未|不)(?:能|经|曾|予|作)?(?:认定|确认|确定|判定|核实|核对|核|定|决)|存疑|有疑问', SURE = '(?:已经?|均|都)(?:确认|认定|判定|确定|核实)', NEAR = '[^\\d笔元]{0,8}?';
const STATED = [new RegExp(`(?:(?<open>${OPEN})|${SURE})${NEAR}(?<number>\\d+)\\s*(?<unit>笔)|(?<before>\\d+)\\s*(?<kind>笔)${NEAR}(?:(?<after>${OPEN})|${SURE})`, 'g'),
  new RegExp(`(?:(?<open>${OPEN})|${SURE})${NEAR}(?:\\d+\\s*笔${NEAR})?(?<number>\\d+(?:\\.\\d+)?)(?!\\s*[笔\\d.])|(?<before>\\d+(?:\\.\\d+)?)\\s*(?:元|[A-Z]{3})${NEAR}(?:(?<after>${OPEN})|${SURE})`, 'g')];
/** How many payments, and how much, a text calls confirmed or open: 待认定 1 笔, 其中 2 笔待认定, 未确认两笔, 待认定 1,200.00 元. */
function countsOf(text) {
  const found = [];
  for (const clause of String(text).normalize('NFKC').replace(/(\d),(?=\d{3})/g, '$1').replace(/(?<![第每这那某另哪任逐同单几数零〇一二两三四五六七八九十百千万])[零〇一二两三四五六七八九十百千万]+(?=\s*笔)/g, words => String(Number(spoken(words)[0] ?? 0))).split(/[,，。；;\n]/))
    for (const form of STATED) for (const {0: words, groups: one} of clause.matchAll(form))
      found.push([words, `${one.open || one.after ? '待认定' : '已确认'} ${+(one.number ?? one.before)}${one.unit || one.kind ? ' 笔' : ''}`]);
  return found;
}
/** Beside payments that the program has written, the model's own words cannot count the confirmed and the open ones otherwise. */
function checkCounts(blocks) {
  const program = blocks.filter(one => one.program).map(one => one.text).join('\n');
  if (!program.trim()) return;
  const known = new Set(countsOf(program).map(([, count]) => count));
  for (const one of blocks) if (one.kind !== 'table' && !one.program) for (const [words, count] of countsOf(one.text)) if (!known.has(count))
    throw new OfficeFileError(`文字里的“${words}”和程序写进文件的已确认、待认定的笔数或金额不一致。请删去这句，这些数由程序写。`);
}

/** The conditions that the refusal of a table of the model's own gives as the example: of the person that the file, the
 * section or the table itself names, with the side the request names. None where it cannot be told whose it is: the name of
 * another would lead the model astray. */
const rightly = ({sources, carry}) => sources?.books && sources.asked?.length && carry && (async block => {
  const people = one => JSON.stringify(['payer', 'payee', 'party', 'money'].map(side => one[side] ?? ''));
  let fits = [];
  for (const one of sources.asked) {
    const read = conditions => carry({conditions, ...(block.calls ? {named: block.calls} : {})});
    let right = one, found = await read(one);
    if (found.right) { right = found.right; found = await read(right); }
    if (found.misnamed) continue;
    if (found.split?.length === 1) right = found.split[0].conditions;
    fits.push({right: conditionsOf(right), stated: found.stated || found.split?.length === 1});
  }
  if (fits.some(one => one.stated)) fits = fits.filter(one => one.stated);
  const differ = () => new Set(fits.map(one => people(one.right))).size > 1;
  if (differ()) {
    const names = side => { const at = block.table.columns.findIndex(column => knownHeading(column.name) === side); return at < 0 ? [] : block.table.rows.map(row => compact(row[at].text ?? '')); };
    const [payers, payees] = [names('付款方'), names('收款方')], held = (value, list) => !value || list.includes(compact(value));
    fits = fits.filter(({right}) => (right.payer || right.payee) && held(right.payer, payers) && held(right.payee, payees));
  }
  return fits.length && !differ() ? fits[0].right : null;
});
/** What the words of a file say was paid is not what the request calls received, nor the other way round. */
async function checkWay(blocks, {sources, carry}) {
  if (!sources?.books || !carry) return;
  const given = numbersOf(sources.given), found = blocks.filter(one => one.kind !== 'table' && !one.program).flatMap(one => amountsOf(one.text)).filter(([, number]) => !given.has(number));
  if (!found.length) return;
  const {against = []} = await carry({against: [...new Set(found.map(([, number]) => number.replace('-', '')))].slice(0, 1000)});
  const wrong = found.find(([, number]) => against.includes(number.replace('-', '')));
  if (wrong) throw new OfficeFileError(`文字里的“${wrong[0]}”是相反方向的金额，用户没有问。请从文字里删去，只写用户要的方向。`);
}

// ---- content ----------------------------------------------------------------
const clean = text => String(text).replace(/\r\n?/g, '\n').replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\ufffe\uffff]/g, '').replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#{1,6}\s+/gm, '').replace(/^\s*[-*]\s+/gm, '• ').trim();

/**
 * What the books hold for these conditions. Which side pays is the request's to say: conditions that contradict it are
 * read as it says, and one that says nothing gets both directions, each by itself.
 */
async function readBooks(conditions, carry, absent, about) {
  let found = await carry({conditions});
  if (found.right) found = await carry({conditions: found.right});
  if (found.misnamed) throw new OfficeFileError(`文件名或标题写的是${found.misnamed.join('、')}，这一节 case_flows 的条件里却没有。条件写错了人就改条件；条件没有错，就把文件名和标题改成只写条件里的人，再做一次。`);
  if (found.absent) absent?.push(found.absent); else absent?.push([]);
  // A section about the own accounts among themselves has those payments alone, where nobody else is asked for in it.
  if (about === '转' && (found.split ?? [{conditions}]).every(({conditions: one}) => ['payer', 'payee', 'party'].every(side => [undefined, OWN].includes(one[side])))) {
    const {money, party, payer, payee, ...rest} = conditionsOf(conditions);
    return [{name: '', found: await carry({conditions: rest, each: true, inside: true})}];
  }
  if (!found.split) return [{name: '', found}];
  const parts = [], side = {收: 'payee', 付: 'payer'}[about];
  // Under 收入明细 stand no payments made, where another section of the file has those.
  const mine = side && found.split.length === 2 && found.split.filter(({conditions: one}) => one[side] && !one[side === 'payer' ? 'payee' : 'payer']);
  for (const {name, conditions: one, others} of mine?.length === 1 ? mine : found.split) parts.push({name, others, conditions: one, found: await carry({conditions: one, each: true})});
  return parts;
}
/** What a heading says of the money of the own side: 收, 付, 转 for what went between its own accounts, or ''. */
const wayOf = heading => {
  const words = compact(String(heading ?? ''));
  if (/互转|内部(?:转账|往来|划转)|(?:本方|自己|自有)的?账户之间/.test(words)) return '转';
  const gets = /收入|收进|收到|收款(?!方|人|账)|进账|转入|流入/.test(words), gives = /付出|支出|付款(?!方|人|账)|出账|转出|流出/.test(words);
  return gets === gives ? '' : gets ? '收' : '付';
};
const OWN = '本方';
/** Which of the conditions this question has read by are of those the file and the section are called by. Named after
 * nobody it is the last; of several that differ the program does not choose. */
async function whose(asked, carry) {
  if (!asked.length) return {};
  const all = [];
  for (const one of asked) {
    let found = await carry({conditions: one});
    if (found.right) found = {...await carry({conditions: found.right}), right: found.right};
    if (!all.length && !found.misnamed && !found.absent && !found.stated) return one;
    const {by, ...plainly} = conditionsOf(found.right ?? one);
    all.push({one, found, key: JSON.stringify(found.split?.map(part => part.conditions) ?? Object.entries(plainly).sort())});
  }
  const fit = all.filter(({found}) => !found.misnamed), own = fit.some(({found}) => found.stated) ? fit.filter(({found}) => found.stated) : fit;
  if (new Set(own.map(({key}) => key)).size === 1) return own[0].one;
  const names = all.find(({found}) => found.misnamed)?.found.misnamed.join('、');
  throw new OfficeFileError(`${names ? `文件名或标题写的是${names}，` : ''}这一问${own.length ? '用几种条件查过流水' : '没有按这个人查过流水'}，程序不能替你选。请在这一节写 case_flows，写明付款方或收款方是谁，不要写空的 table。`);
}
/** What amounts add up to, or null where one of them is unknown. */
const total = values => values.some(one => one === null || one === undefined || one === '') ? null : values.map(decimal).reduce((all, one) => {
  const scale = Math.max(all.scale, one.scale), up = value => value.units * 10n ** BigInt(scale - value.scale);
  return {units: up(all) + up(one), scale};
}, {units: 0n, scale: 0});
const YUAN = /^(?:CNY|RMB|人民币元?)$/i;

const cellsIn = table => table.rows.map(row => row.map((cell, c) => shown(cell, table.columns[c].type)).filter(Boolean));
/** Whether every line of a short table stands, with all its cells, in another of as many lines. */
const within = (table, other) => table.rows.length === other.rows.length && table.rows.length <= 200 && (lines => cellsIn(table).every(row => lines.some(line => row.every(cell => line.includes(cell)))))(cellsIn(other));
/** Table blocks for conditions on the books: the program's sums, its notes and the records themselves. */
async function flowsBlocks(section, carry, format, last, recent = last, once, kind = kindAsked(last), absent, about) {
  if (!carry) throw new OfficeFileError('现在读不到本案流水，文件没有生成。请先核对案件已打开、后台核对已结束，再试一次。');
  const limit = ROWS[format], {show: given, columns: chosen, ...conditions} = section, listed = columnsAsked(last);
  if (given !== undefined && !['both', 'sums', 'rows'].includes(given)) throw new OfficeFileError('case_flows 的 show 只能是 both、sums、rows。');
  const without = omitted(conditions, recent), left = omitted(conditions, last);
  // Said once. After that the file is made all the same, and says what it was not limited by.
  if (without && !conditions.trade_no && (!once || once(without))) throw new OfficeFileError(`用户说到了${without}，case_flows 里没有这个条件。请加上再做一次：时间写进 when，单笔金额写进 at_least、over、at_most 或 under，写法和 case_db_summary 一样。`);
  const own = Array.isArray(chosen) ? chosen.map(one => String(one?.name ?? one)).map(word => [knownHeading(word), word]).filter(([name]) => name) : [];
  const extras = extrasAsked(last).map(name => ({name, type: 'text', free: true}));
  const blocks = [], said = [], notes = left && !conditions.trade_no ? [`用户说到的${left}没有作为条件，表里没有按它筛选。`] : [], parts = await readBooks(conditions, carry, absent, about);
  // A question back is for the model to answer; only what is truly not there may be said in the file.
  const back = parts.find(one => one.found.refused && !one.found.empty);
  if (back) throw new OfficeFileError(back.found.refused);
  // 没有查到 of the one direction is said beside the other. Of both it is the answer.
  if (parts.every(one => one.found.refused)) throw new OfficeFileError(parts[0].found.refused);
  for (const {name: way, found: first, conditions: one} of parts) {
    if (first.refused) { notes.push(`${way}：没有查到符合条件的流水。`); continue; }
    let show = kind ?? given ?? 'both', found = first;
    // The directions are read one after the other: the records of this one are fetched from its beginning.
    if (way && show !== 'sums' && first.more) found = await carry({conditions: one, each: true});
    // The transport enumerates original detail rows. A settled exchange
    // retains both currencies while the program counts one payment.
    const payments = found.payment_count === undefined ? found.count : found.payment_count;
    if (!Number.isSafeInteger(payments) || payments < 0) throw Error('invalid payment count');
    if (show !== 'sums' && found.count > limit) throw new OfficeFileError(`符合条件的流水有 ${found.count} 行，这种文件最多放 ${limit} 行。请存成 Excel，或加条件，或把 show 写成 sums 只放合计。`);
    const rows = [...found.rows], head = found;
    while (found.more && show !== 'sums') { found = await carry({next: true}); rows.push(...found.rows); }
    if (show !== 'sums' && rows.length !== head.count) throw Error('incomplete');
    const [KIND, COUNT, SUM] = ['币种', '笔数', '合计'].map(name => head.head.lastIndexOf(name));
    const kinds = [...new Set(head.sums.map(line => line[KIND]))], whole = new Map(kinds.map(money => [money, total(head.sums.filter(line => line[KIND] === money).map(line => line[SUM]))]));
    // What the records add up to is their total only where it is the program's as well.
    const agree = show === 'sums' || kinds.every(money => { const one = whole.get(money), all = total(rows.filter(row => row[5] === money).map(row => row[6])); return one && all && equal(one, all); });
    if (show === 'rows' && !agree) show = 'both';
    if (!agree) notes.push('明细的金额相加不等于合计，或有金额没有读出，所以明细下面不写合计，以合计表为准。');
    const several = name => new Set(head.sums.map(line => line[head.head.lastIndexOf(name)])).size > 1, mixed = way || several('付款方') && several('收款方');
    // `names`: the program's headings; `at`: where the currency stands; `sums`: the columns that are added up.
    const put = (label, names, types, data, at, sums, summed) => {
      const place = name => names.indexOf(names.includes(name) ? name : {金额: '合计', 合计: '金额'}[name]);
      const wanted = (listed ?? (own.length > 1 ? own : null))?.map(([name, word]) => [place(name), word]).filter(([c], n, all) => c >= 0 && all.findIndex(one => one[0] === c) === n);
      const tables = format === 'pptx' || kinds.length < 2 ? [null] : kinds;
      for (const money of tables) {
        const lines = money === null ? data : data.filter(row => row[at] === money), currencies = new Set(lines.map(row => row[at])), [currency] = currencies;
        let kept = wanted?.length > 1 ? wanted : names.map((name, c) => [c, name]);
        const has = c => kept.some(one => one[0] === c), add = c => { if (c >= 0 && !has(c)) kept = [...kept, [c, names[c]]].sort((a, b) => a[0] - b[0]); };
        // Payments of both directions in one table are told apart by nothing but their two sides.
        if (mixed) { add(names.indexOf('付款方')); add(names.indexOf('收款方')); }
        if (currencies.size > 1) add(at);
        // The number of payments alone says nothing of their money.
        if (!has(sums.at(-1)) && !(onlyCount(last) && sums.some(has))) add(sums.at(-1));
        const added = currencies.size === 1 && summed;
        // The word 合计 needs a column that is not added up itself.
        if (added && kept.every(([c]) => sums.includes(c))) add(names.indexOf('收款方'));
        const title = ([c, word]) => c !== sums.at(-1) || YUAN.test(currency) && currencies.size === 1 && !/[（(](?!元|人民币|CNY|RMB)[^（）()]*[）)]$/i.test(word) ? word : YUAN.test(currency) && currencies.size === 1 ? bareHeading(word) : has(at) ? bareHeading(word) : `${bareHeading(word)}（${currency}）`;
        const table = readTable({
          columns: kept.map(one => ({name: title(one), type: types[one[0]]})), rows: lines.map(row => kept.map(([c]) => row[c])),
          ...(added ? {total: kept.filter(([c]) => sums.includes(c)).map(title)} : {})}, {label: '本案流水'});
        // Left for the person to write in, beside the single payments where there are any.
        if (label !== '合计') { table.columns.push(...extras); for (const row of table.rows) row.push(...extras.map(() => ({kind: 'blank'}))); }
        blocks.push({name: [way, tables.length > 1 ? money : '', label].filter(Boolean).join(' '), kind: 'table', carried: true, way: !!way, table});
      }
    };
    const both = show === 'both';
    const before = blocks.length;
    if (show !== 'rows') put(both ? '合计' : '', head.head, head.head.map(name => name === '合计' ? 'amount' : name === '笔数' ? 'integer' : 'text'), head.sums, KIND, [COUNT, SUM], [...whole.values()].every(Boolean));
    if (show !== 'sums') {
      const marked = rows.filter(row => row[10]).length, width = marked ? 11 : 10;
      // Excel's date serial cannot reliably distinguish adjacent microseconds.
      // Keep this whole ordered column in ISO text when a row needs fractions.
      const precise = rows.some(([stamp]) => /:\d{2}\.\d{1,6}$/.test(stamp));
      if (precise) for (const [stamp] of rows) {
        if (stamp == null || stamp === '') continue;
        const match = /^(\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}:\d{2})?)(?:\.\d{1,6})?$/.exec(stamp);
        if (!match || !date(match[1]) || (match[1].length === 10 && match[1] !== stamp))
          throw new OfficeFileError('原表中的交易时间无法核对，文件没有生成。');
      }
      put(both ? '明细' : '', DETAILS.slice(0, width), [precise ? 'text' : 'date', 'text', 'text', 'text', 'text', 'text', 'amount', 'text', 'text', 'text', 'text'], rows.map(row => row.slice(0, width)), 5, [6], agree);
      if (marked && !blocks.at(-1).table.columns.some(one => one.name === '状态')) notes.push(`其中 ${marked} 笔有冲突或待核。`);
    }
    if (format === 'pptx' && kinds.length > 1) notes.push('合计：' + kinds.map(money => `${money} ${whole.get(money) ? shown({kind: 'decimal', value: whole.get(money)}, 'amount') : '有金额没有读出'}`).join('；') + '。');
    const counted = blocks.slice(before).some(one => one.table.columns.some(column => knownHeading(column.name) === '笔数'));
    said.push(`${way ? way + '，' : ''}数据范围：${head.title}${countAsked(last) && (!counted || payments !== head.count) ? `，共 ${payments} 笔` : ''}`);
    notes.push(...head.notes);
  }
  return {blocks, said: said.join('\n'), notes: [...new Set(notes)], others: parts[0]?.others ?? []};
}

/** 第一页 names no page: the first short line of its text does, or the title of the whole. */
const PAGE = /^第\s*[\d一二两三四五六七八九十]+\s*(?:页|张|部分)\s*[:：、.\-—]*\s*/;
function pageHeading(heading, text, title) {
  const rest = heading.replace(PAGE, '');
  if (rest || !heading) return [rest, text];
  const [first, ...more] = text.split('\n');
  if (first && first.length <= 24) return [first.replace(/[:：。]$/, ''), more.join('\n').trim()];
  if (title) return [title, text];
  throw new OfficeFileError(`“${heading}”不是标题。heading 请写这一页的内容，如 付款概况。`);
}

/** A row whose cells a model has each put in a list of its own. Only as many as there are columns: then they are one row, in order. */
const oneRow = table => Array.isArray(table.columns) && table.columns.length > 1 && Array.isArray(table.rows) && table.rows.length === table.columns.length
  && table.rows.every(row => Array.isArray(row) && row.length === 1) ? {...table, rows: [table.rows.flat()]} : table;
/** Whether all the sums of a table stand in what was read of the books, and none of them in what the person gave. */
const copied = (table, given, books) => {
  const at = Array.isArray(table.columns) && Array.isArray(table.rows) ? table.columns.flatMap((one, c) => isSum(String(one?.name ?? one)) ? [c] : []) : [];
  const sums = at.length ? table.rows.flatMap(row => Array.isArray(row) ? at.map(c => decimal(row[c])) : [null]) : [];
  return sums.length > 0 && sums.every(one => one && books.has(same(one).replace('-', '')) && !given?.has(same(one).replace('-', '')));
};
async function readSections(spec, format, {carry:read, sources, last, recent, said, pages, once}) {
  if (!Array.isArray(spec.sections) || !spec.sections.length) throw new OfficeFileError('缺少 sections。每节写 heading、text、table 或 case_flows。');
  if (spec.sections.length > 60) throw new OfficeFileError('最多 60 节。');
  spec = {...spec, sections: spec.sections.map(one => one?.table ? {...one, table: oneRow(one.table)} : one)};
  const blocks = [], sheets = [], remarks = [];
  const given = sources && numbersOf(sources.given), title = spec.title ? clean(spec.title) : '';
  const asked = [...spec.sections.filter(one => one?.case_flows && typeof one.case_flows === 'object').map(one => conditionsOf(one.case_flows)), ...sources?.asked ?? []];
  const spare = new Set(), used = new Set(), written = [], offered = new Set(), offer = columns => { for (const one of Array.isArray(columns) ? columns : []) { const name = String(one?.name ?? one).trim(); if (name && !knownHeading(name) && !isSum(name) && !/^序号$/.test(name)) offered.add(name); } };
  // Headings without a row say which columns are wanted. The rows are the program's, on this very sheet.
  // Payments that a model writes down without their amounts are not written: the program's table has them.
  // Conditions the program takes from what this question has read: `chosen` puts them together once it is known whose they are.
  const open = new Map(), chosen = make => { const flows = make(sources?.asked?.[0] ?? {}); open.set(flows, make); return flows; };
  // A name the person has given to the one file they want is theirs, whatever it says.
  const stem = compact(String(spec.file ?? '').split(/[\\/]/).at(-1).replace(/\.\w+$/, '')), named = [!severalAsked(last) && (nameAsked(last) || compact(last).includes(stem)) ? '' : stem, title].filter(Boolean).join(' '), absent = [];
  const flowing = spec.sections.some(one => one?.case_flows);
  const unwritten = new Set();
  let dropped = false, apart;
  const summed = new Set();
  const parts = spec.sections.map((one, at) => {
    offer(one?.case_flows?.columns);
    if (read && one?.table && (flowing || sources?.books && sources.asked?.length && !one.table.columns?.some?.(column => isSum(String(column?.name ?? column)))) && amountless(one.table, !!one.case_flows, flowing, last)) {
      const {table, ...rest} = one;
      offer(table.columns);
      dropped = true;
      table.columns.forEach((column, c) => { const name = String(column?.name ?? column).trim(); if (isOpen(name) && table.rows.some(row => String(row[c] ?? '').trim())) unwritten.add(`“${name}”列里的内容`); });
      // 另加一张表统计笔数, beside single payments: the program's sums, where no section has them.
      if (flowing && !summed.size && !table.columns.some(column => knownHeading(column?.name ?? column) === '时间') && !spec.sections.some(other => other?.case_flows && (kindAsked(last) ?? other.case_flows.show ?? 'both') !== 'rows')) {
        // Each month or person that has a section has its own sums, under its name.
        const own = new Map(spec.sections.filter(other => other?.case_flows && typeof other.case_flows === 'object').map(other => [JSON.stringify(Object.entries(conditionsOf(other.case_flows)).sort()), other]));
        const sums = [...own.values()].map(other => ({heading: `${own.size > 1 ? other.heading || (typeof other.case_flows.when === 'string' ? other.case_flows.when + ' ' : '') : ''}汇总`, case_flows: {by: '对方', ...conditionsOf(other.case_flows), show: 'sums', columns: table.columns}}));
        for (const {case_flows: flows} of sums) summed.add(flows);
        return one.case_flows ? [rest, ...sums] : sums.length > 1 ? [...(rest.text ? [rest] : []), ...sums] : {...rest, case_flows: sums[0].case_flows};
      }
      if (one.case_flows) return rest;
      if (flowing) { if (!rest.text) spare.add(at); return rest; }
      return {...rest, case_flows: chosen(conditions => table.columns.some(column => knownHeading(column?.name ?? column) === '时间') ? {...conditions, show: 'rows'} : {by: '对方', ...conditions, show: 'sums', columns: table.columns})};
    }
    if (!read || !sources?.books && !spec.sections.some(other => other?.case_flows) || !unfilled(one?.table, last)) return one;
    const {table, ...rest} = one, next = spec.sections.findIndex((other, n) => n !== at && !spare.has(n) && other?.case_flows && !other.table);
    const flows = one.case_flows ?? (next >= 0 ? spec.sections[next].case_flows : null);
    if (!flows) return {...rest, case_flows: chosen(conditions => ({columns: table.columns, ...conditions}))};
    if (!one.case_flows && next >= 0) spare.add(next);
    return {...rest, case_flows: {columns: table.columns, ...flows}};
  }).filter((one, at) => !spare.has(at)).flat();
  // Asked for two pages, the title has none of its own.
  if (title) blocks.push({kind: pages && spec.sections.length >= pages ? 'over' : 'title', text: title});
  const headings = new Set(parts.filter(one => one?.case_flows).map(one => wayOf(one.heading)));
  const abouts = section => { const about = wayOf(section.heading); return about === '转' || about && headings.has({收: '付', 付: '收'}[about]) ? about : ''; };
  for (let [at, section] of parts.entries()) {
    if (!section || typeof section !== 'object') throw new OfficeFileError(`第 ${at + 1} 节的写法不对。`);
    if (Object.keys(section).some(key => !['heading', 'text', 'table', 'case_flows'].includes(key))) throw new OfficeFileError(`第 ${at + 1} 节只能写 heading、text、table、case_flows。`);
    let heading = section.heading ? clean(section.heading) : '', text = section.text ? clean(section.text) : '';
    if (format === 'pptx') [heading, text] = pageHeading(heading, text, title);
    if (/^\s*\|.*\|\s*$/m.test(text)) throw new OfficeFileError(`第 ${at + 1} 节把表格写在 text 里了，请改用 table。`);
    if (!heading && !text && !section.table && !section.case_flows) throw new OfficeFileError(`第 ${at + 1} 节没有内容。`);
    // The books are read for a file and a section of these names: nobody's payments stand under another's.
    const calls = {...(named ? {file: named.slice(0, 2000)} : {}), ...(heading ? {heading: heading.slice(0, 2000)} : {})};
    const carry = read && (async args => {
      const found = await read(args.conditions && !args.each && Object.keys(calls).length ? {...args, named: calls} : args);
      if (found.turned) throw new OfficeFileError(`用户要的是${found.turned[1]}，文件名或标题“${found.turned[0]}”写的却是${found.turned[1] === '付款' ? '收款' : '付款'}。请把它改成${found.turned[1]}，case_flows 也只查${found.turned[1]}，再做一次。`);
      return found;
    });
    if (open.has(section.case_flows)) section = {...section, case_flows: open.get(section.case_flows)(await whose(sources?.asked ?? [], carry))};
    // `flows`: the table is the books' own, and more than the model has set down.
    const figures = section.table && await withFigures(section.table, {asked, given: given && (value => given.has(same(value).replace('-', ''))), books: !!sources?.books, last, recent, told: sources ? sources.given : said, carry});
    // Copied from the books beside the conditions the program reads them by: its own table stands for it.
    if (section.case_flows && figures && !figures.flows && !figures.from && copied(figures.table, given, numbersOf(sources?.books ?? ''))) figures.flows = section.case_flows;
    if (figures?.flows) offer(section.table.columns);
    if (figures?.flows) section = {...section, table: undefined, case_flows: section.case_flows ?? figures.flows};
    let found;
    const limits = JSON.stringify(Object.entries(conditionsOf(section.case_flows ?? {})).filter(([name, value]) => value !== undefined && !['by', 'party', 'payer', 'payee'].includes(name)).sort());
    if (section.case_flows) {
      found = await flowsBlocks(pages && section.case_flows.show === undefined ? {...section.case_flows, show: 'sums'} : section.case_flows, carry, format, last, recent, once, summed.has(section.case_flows) ? 'sums' : undefined, absent, abouts(section));
      // Those that no section of the file is about.
      apart = apart ? apart.filter(one => found.others.includes(one)) : found.others;
      // The same table a second time is none that was asked for.
      const same = JSON.stringify([found.said, found.blocks.map(one => [one.table.columns, one.table.rows.length])]);
      if (used.has(same) && !text && !section.table && format !== 'pptx') continue;
      used.add(same);
      // Nor are sums that an earlier section has with all their cells. Equal sums of another month or purpose are its own.
      if (format !== 'pptx' && found.blocks.every(one => !one.way)) {
        found.blocks = found.blocks.filter(one => !written.some(other => (other.limits ?? limits) === limits && within(one.table, other.table)));
        if (!found.blocks.length && !text && !section.table) continue;
      }
    }
    // Every section of a deck begins a slide, with a heading or without.
    if (heading || format === 'pptx') blocks.push({kind: 'heading', text: heading});
    if (text) blocks.push({kind: 'text', text});
    if (section.table) {
      const {table: filled, from} = figures;
      if (from && !filled.total?.length) filled.total = filled.columns.filter(one => one?.type === 'amount').map(one => one.name);
      const table = readTable(filled, {formulas: format === 'xlsx', label: heading ? `“${heading}”表` : '表格'});
      if (from) { blocks.push({kind: 'text', text: saidOf(from), program: true}); remarks.push(...from.notes); }
      if (from) { written.push({table}); absent.push(from.absent ?? []); }
      blocks.push({kind: 'table', table, ...(from ? {carried: true} : Object.keys(calls).length ? {calls} : {})});
      sheets.push({name: heading || spec.title, table});
    }
    if (section.case_flows) {
      // On a slide the notes stand with what they are about, above the table.
      const notes = found.notes.length ? '说明：\n' + found.notes.join('\n') : '';
      blocks.push({kind: 'text', text: found.said + (format === 'pptx' && notes ? '\n' + notes : ''), program: true});
      for (const one of found.blocks) { if (!one.way) written.push({table: one.table, limits}); blocks.push(one); sheets.push({name: found.blocks.length === 1 ? heading || one.name : /^(?:合计|明细)/.test(one.name) ? heading.endsWith(one.name) ? heading : `${heading || '流水'}${one.name}` : one.name, table: one.table}); }
      if (notes && format !== 'pptx') blocks.push({kind: 'text', text: notes, program: true});
      remarks.push(...found.notes);
    }
  }
  const nowhere = absent.length ? absent.reduce((all, one) => all.filter(name => one.includes(name))) : [];
  if (nowhere.length) throw new OfficeFileError(`文件名或总标题写了${nowhere.join('、')}，文件里却没有${nowhere.join('、')}的流水。请补上，或把文件名和总标题改成实际的内容，再做一次。`);
  if (apart?.length) { const note = `这份文件没有单独列出${apart.join('、')}的收付。`, over = format === 'pptx' && blocks.findLast(one => one.kind === 'text' && one.program); if (over) over.text += '\n' + note; else blocks.push({kind: 'text', text: note, program: true}); remarks.push(note); }
  const {italic, others} = looksAsked(last, format, !!title), tables = blocks.filter(one => one.kind === 'table').map(one => one.table), free = extrasAsked(last).filter(name => tables.some(table => table.columns.some(one => one.free && one.name === name)));
  if (italic && format !== 'pptx') for (const table of tables) table.italic = true;
  // What the model alone wanted is told to it, and not to the person.
  const own = new Set(tables.flatMap(table => table.columns.map(one => one.name)));
  const missing = [...(italic && format === 'pptx' ? ['表头斜体'] : []), ...others, ...(tables.some(one => one.apart) ? ['合计行（有几种币种，没有相加）'] : []), ...unwritten, ...[...offered, ...extrasAsked(last)].filter((name, at, all) => !own.has(name) && all.indexOf(name) === at).map(name => `“${name}”列`)];
  const kept = [...(italic && format !== 'pptx' && tables.length ? ['表头斜体'] : []), ...free.map(name => `“${name}”空列`)];
  return {blocks, sheets, notes: remarks, missing: missing.filter(one => !one.startsWith('“') || unwritten.has(one) || compact(last).includes(compact(one.slice(1, -2)))), told: [kept.length ? `已按要求做好：${kept.join('、')}，用户不用再设。` : '', dropped ? '另写的一张没有金额的流水表没有写入，流水由程序取数，已经在文件里。' : '', free.length ? `“${free.join('”“')}”列是空的，留给用户填${format === 'xlsx' ? '；用户说了要填什么，就用 edit_office_file 填' : ''}。` : '',
    missing.length ? `这些没有做到文件里：${missing.join('、')}。回答里不能说已经有。` : ''].filter(Boolean)};
}

/** Text of an Excel file goes on a sheet of its own, so that every table begins in A1. */
function textSheet(blocks) {
  const rows = blocks.filter(one => one.kind === 'title' || one.kind === 'text').flatMap(one => one.text.split('\n').filter(line => line.trim())).map(line => [{kind: 'text', text: line}]);
  return rows.length ? {name: '说明', table: {columns: [{name: '说明', type: 'text'}], rows, totalRow: false}} : null;
}

// ---- comparison -------------------------------------------------------------
const mismatch = where => new OfficeFileError(`写好的文件重新打开后，${where}和要写的内容不一致，没有保存。请再试一次。`);
// Marks that steer the setting of a line and are not seen come and go between formats.
const compact = text => String(text).normalize('NFKC').replace(/[\s\p{Cf}\u034f]+/gu, '');
const number = text => { const found = /^(-?)(\d+)(?:\.(\d+))?$/.exec(text ?? ''); return found ? {units: BigInt(found[1] + found[2] + (found[3] ?? '')), scale: found[3]?.length ?? 0} : null; };
// A spreadsheet holds binary numbers: 0.1+0.2 is 0.30000000000000004 there. They agree when the 15 digits it shows do.
const agrees = (text, value) => { const found = number(text); return found ? equal(found, value) || Number(text).toPrecision(15) === Number(plain(value)).toPrecision(15) : Number(text).toPrecision(15) === Number(plain(value)).toPrecision(15); };

// A time of day is a fraction no binary number holds: the same second is the same time.
const sameTime = (text, serial) => text !== null && text !== '' && Math.round(Number(text) * 86400) === Math.round(Number(serial) * 86400);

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
      if (cell.kind === 'date') { if (got.text || !sameTime(got.value, cell.serial) || !/yy/i.test(got.format)) throw mismatch(place(ref)); return; }
      if (cell.kind === 'formula') {
        if (got.formula === null) throw mismatch(place(ref));
        if (got.type === 'e' || got.value === null) throw new OfficeFileError(`${place(ref)}公式 =${cell.formula} 算不出结果（${got.value ?? '空'}），没有保存。请改公式。列名在第 1 行，数据从第 2 行开始。`);
        // What the engine makes of the formula, against the sum worked out here digit by digit.
        if (cell.sum && cell.value) { if (got.text || !agrees(got.value, cell.value)) throw new OfficeFileError(`${place(ref)}合计算出 ${got.value}，${cell.typed ? '写的' : '按各行相加'}是 ${plain(cell.value)}，两者不符，没有保存。`); }
        else if (!engine && cell.raw !== got.value) throw mismatch(place(ref));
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
  // ✅ and other pictures among the words are drawn by whatever font has them, and often leave no text behind.
  const seen = value => compact(value).replace(/[\p{So}\p{Co}\p{Emoji_Modifier}\ufe0f]/gu, ''), all = seen(text), times = new Map();
  // A cell higher than a page goes on over the next one, with the other cells of its row in between.
  const inPieces = value => {
    for (let done = 0, at = 0; done < value.length;) {
      let size = Math.min(12, value.length - done), next = all.indexOf(value.slice(done, done + size), at);
      if (next < 0) return false;
      while (done + size < value.length && all[next + size] === value[done + size]) size++;
      done += size; at = next + size;
    }
    return true;
  };
  for (const one of want) for (const value of one.table ? one.table.flat() : [one.text]) {
    // Letters that run from right to left are drawn in another order than they are read.
    if (/[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]/.test(value)) continue;
    const key = seen(value); if (key) times.set(key, (times.get(key) ?? 0) + 1);
  }
  for (const [value, count] of times) {
    let found = 0;
    for (let at = all.indexOf(value); at >= 0 && found < count; at = all.indexOf(value, at + 1)) found++;
    if (found < count && !(value.length > 200 && inPieces(value))) throw mismatch(`“${value.slice(0, 20)}”`);
  }
  return pages;
}

/** Whether every character is there as often as in the original: a line over two pages, or beside another, reads in another order. */
function allThere(text, want) {
  const left = new Map();
  for (const one of compact(text)) left.set(one, (left.get(one) ?? 0) + 1);
  for (const one of compact(want.map(part => part.table ? part.table.flat().join('') : part.text).join(''))) { if (!left.get(one)) return false; left.set(one, left.get(one) - 1); }
  return true;
}

// ---- saving -----------------------------------------------------------------
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const exists = file => lstat(file).then(() => true, error => { if (error?.code === 'ENOENT') return false; throw error; });

/** Put the checked bytes in place whole, read them back from there, and find them in the case's own file list. */
async function save(place, bytes, {root, former, edited = false}) {
  let {file, id} = place;
  const folder = path.dirname(file), ext = path.extname(file), stem = path.basename(file, ext), temp = path.join(folder, '.' + randomUUID() + '.tmp');
  if (place.inside) {
    // A link in the way would lead out of the case folder.
    for (let at = folder; at.length > root.length; at = path.dirname(at)) if ((await lstat(at).catch(() => null))?.isSymbolicLink()) throw new OfficeFileError('这个文件夹是链接，不能存到里面，请直接存在本案文件夹。');
    await mkdir(folder, {recursive: true});
  }
  await writeFile(temp, bytes, {flag: 'wx'});
  // `former`: the content that may be replaced. Saved by anyone else since, the file is theirs.
  const same = async () => !!former && hash(await readFile(file).catch(() => '')) === former;
  let renamed = false;
  const another = async () => { for (let n = 2; await exists(file); n++) { file = path.join(folder, `${stem} ${n}${ext}`); renamed = true; } };
  try {
    if (!edited && !await same()) { former = undefined; await another(); }
    for (let tries = 0; ; tries++) {
      try {
        if (former) {
          if (!await same()) {
            if (edited) throw new OfficeFileError(`“${path.basename(file)}”刚刚被别的程序改过，没有写入。请重新读取后再改。`);
            former = undefined; await another(); continue;
          }
          await rename(temp, file);
        // A new file never takes the place of one that came there meanwhile.
        } else await link(temp, file).catch(async error => { if (error?.code === 'EEXIST') throw error; await copyFile(temp, file, constants.COPYFILE_EXCL); });
        break;
      } catch (error) {
        if (error?.code === 'EEXIST' && tries < 20) { await another(); continue; }
        if (!['EPERM', 'EBUSY', 'EACCES'].includes(error?.code)) throw error;
        if (tries > 4) throw new OfficeFileError(`“${path.basename(file)}”正在被其他程序打开，没有写入。请先关闭它，再试一次。`);
        await new Promise(done => setTimeout(done, 100 * (tries + 1)));
      }
    }
  } finally { await unlink(temp).catch(() => {}); }
  if (hash(await readFile(file)) !== hash(bytes)) throw new OfficeFileError('写入后核对不一致，文件可能没有存好，请再试一次。');
  if (!place.inside) return {file, id: null, renamed};
  id = path.relative(root, file).split(path.sep).join('/');
  // The list ends at a number of files. Beyond it the file is there all the same.
  if (!(await listOutputs(root)).some(one => one.id === id) && !await resolveOutput(root, id)) throw new OfficeFileError('文件已写入，但本案文件里没有列出，请换一个简单的文件名再试。');
  return {file, id, renamed};
}

/** Whether amounts stand here that the program did not take from the books itself. */
const loose = blocks => blocks.some(one => one.kind === 'table' ? !one.carried && one.table.columns.some(column => column.type === 'amount') : !one.program && amountsOf(one.text).length > 0);
const cellsOf = sheets => sheets.flatMap(one => one.table.rows.flat());
/** What a file holds, as it is shown in it. */
const heldIn = (tables, blocks) => ({tables: tables.map(([name, table]) => ({name, columns: table.columns.map(one => one.name), rows: table.rows.map(row => row.map((cell, c) => shown(cell, table.columns[c].type))), total: table.totalRow})), said: blocks.filter(one => one.program).map(one => one.text)});
const bared = text => compact(String(text ?? '')).replace(/,/g, '');
/** What of a finished file the program took from the books: the names of its sheets, or the cells and lines of its text. */
const ownOf = (format, blocks, {bytes, sheets} = {}) => format === 'xlsx'
  ? readXlsx(bytes).flatMap(({name}, n) => { const from = blocks.find(one => one.table && one.table === sheets[n]?.table); return !from || from.carried ? [name] : []; })
  : [...new Set(blocks.flatMap(one => one.kind === 'table' && one.carried ? [one.name ?? '', ...one.table.columns.map(column => column.name), ...one.table.rows.flatMap(row => row.map((cell, c) => shown(cell, one.table.columns[c].type)))]
    : one.program ? one.text.split('\n') : []).map(bared).filter(Boolean))];
const rowOf = ref => +/\d+$/.exec(ref)[0];
/**
 * Holds a file to `wrote`, each version the program wrote, with what was its own there: a change that was let in is no
 * new measure. '' where nothing the program took from the books is any different, 'more'
 * where something else was added or changed, 'amounts' where that has amounts, and null where the program's part is changed.
 */
export function keptAs(name, {wrote}, after) {
  const found = wrote.map(one => changedFrom(name, one, after));
  return found.includes(null) ? null : found.at(-1);
}
function changedFrom(name, {bytes, own, free = []}, after) {
  if (Buffer.compare(bytes, after) === 0) return '';
  try {
    const format = formatOf(name);
    let more = false, amounts = false;
    const other = text => { more = true; if (amountsOf(String(text ?? '')).length || decimal(text)) amounts = true; };
    if (format === 'xlsx') {
      const alike = (a, b) => (a?.formula ?? null) === (b?.formula ?? null) && (a?.formula != null && b.value === null || (a?.value ?? '') === (b?.value ?? '') || !a?.text && !b?.text && !!decimal(a?.value) && !!decimal(b?.value) && Math.abs(a.value - b.value) <= Math.min(1e-14 * Math.abs(a.value), 0.0001));  // Other programs keep 15 digits.
      const former = readXlsx(bytes), now = readXlsx(after);
      if (own.some(one => !now.some(sheet => sheet.name === one))) return null;
      for (const {name: title, cells} of now) {
        const old = former.find(one => one.name === title)?.cells ?? new Map(), refs = [...old.keys()];
        // An empty cell within the program's table says that the books have nothing there.
        const last = own.includes(title) && refs.reduce(([row, column], ref) => [Math.max(row, rowOf(ref)), Math.max(column, columnOf(ref))], [0, 0]);
        for (const ref of new Set([...refs, ...cells.keys()])) {
          if (alike(old.get(ref), cells.get(ref))) continue;
          // A column left for the person to write in is filled when they say with what.
          const open = rowOf(ref) > 1 && free.includes(old.get(lettersOf(columnOf(ref) - 1) + '1')?.value);
          if (last && !open && rowOf(ref) <= last[0] && columnOf(ref) <= last[1]) return null;
          other(cells.get(ref)?.value);
        }
      }
      if (now.length !== former.length) more = true;
    } else if (['docx', 'pptx'].includes(format)) {
      const read = data => format === 'docx' ? flatten(readDocx(data)) : readPptx(data).flatMap(flatten), left = read(after), key = one => bared(JSON.stringify(one)), owns = text => !bared(text) || own.includes(bared(text));
      // A table may have got more columns, and rows below it.
      const holds = (table, former) => former.every((row, r) => row.every((cell, c) => bared(cell) === bared(table[r]?.[c] ?? '\0') || r > 0 && !bared(cell) && free.includes(former[0][c])));
      for (const one of read(bytes)) {
        const mine = one.table ? one.table.flat().every(owns) : owns(one.text), at = left.findIndex(found => key(found) === key(one)), wider = at < 0 && one.table && mine ? left.findIndex(({table}) => table && holds(table, one.table)) : -1;
        if (at >= 0) left.splice(at, 1);
        // What is new in it: further columns and rows, and what now stands in a column left open.
        else if (wider >= 0) left.push(...left.splice(wider, 1)[0].table.flatMap((row, r) => row.filter((cell, c) => one.table[r]?.[c] === undefined || !bared(one.table[r][c]) && bared(cell))).map(text => ({text})));
        else if (mine) return null;
        else more = true;
      }
      for (const one of left) (one.table?.flat() ?? [one.text]).forEach(other);
    } else return null;
    return amounts ? 'amounts' : more ? 'more' : '';
  } catch { return null; }
}
const located = saved => saved.id ? `已存入本案文件夹，本案文件里可以看到：${saved.id}` : `已存到用户点名的位置：${saved.file}`;

/** How many slides the person asks for, or null. */
export function pagesAsked(text) {
  const words = String(text ?? '').normalize('NFKC'), many = '(?<![第前后\\d.一二三四五六七八九十])(\\d{1,2}|[一二两三四五六七八九]|十[一二三四五六七八九]?|[二三]十)\\s*', show = '(?:PPTX?|PowerPoint|幻灯片?|演示文?稿)';
  // 两页 PowerPoint, 三张幻灯片, PPT 做 3 页. 里面放两张表 and 合同前 3 页的内容 say nothing of the deck.
  const found = new RegExp(`(?<!(?:到|至|-|~)\\s*)${many}(?:页|张)(?:的)?\\s*${show}`, 'i').exec(words)
    ?? new RegExp(`${show}\\s*[，,]?\\s*(?:(?:请|只)?(?:做|做成|要|共|总共|一共|分成|分为|控制在)\\s*)?${many}页(?!的|之|内容|要)`, 'i').exec(words)
    ?? new RegExp(`${show}[^。；\\n]{0,30}?(?:总共|一共|[，,]\\s*共|控制在|要|(?<!部)分成?|做成)\\s*${many}页(?!的|之|内容|要|\\s*(?:word|excel|pdf))`, 'i').exec(words);
  if (!found) return null;
  // One page is a part more often than a deck: 每人一页 PPT, 再加一页总结. Nor is a size said of each person, of another
  // file, or beside a second size.
  const at = words.indexOf(found[1], found.index), before = words.slice(0, at).split(/[，,。；;\n]/).at(-1), after = words.slice(at + found[1].length);
  if (/^(?:1|一)$/.test(found[1]) && !/(?:只|就|仅)[^，。]{0,3}$/.test(before) || /不要[^，。]{0,6}$|(?:每|各|加|最后|封面|部分|正文|word|excel|pdf).{0,4}$|报告[^，。]{0,3}要/i.test(before) || /^\s*[页张]\s*(?:讲|写|放|总结|结论|封面|目录|word|excel|pdf)/i.test(after)
    || /word|excel|pdf/i.test(words.slice(found.index, Math.max(found.index, at)))
    || new Set([...words.matchAll(/(?<!第|每|最后)([\d一二两三四五六七八九十]+)\s*页/g)].map(one => one[1])).size > 1) return null;
  if (/以内|左右|以上|以下|多/.test(words.slice(found.index + found[0].length, found.index + found[0].length + 3)) || /(?:至少|最多|不超过|大约|约)\s*$/.test(words.slice(0, words.indexOf(found[1], found.index)))) return null;
  const [one] = found.slice(1), digit = '零一二三四五六七八九'.indexOf(one.at(-1));
  return /^\d/.test(one) ? +one || null : one === '两' ? 2 : one.startsWith('十') ? 10 + Math.max(0, digit) : one.endsWith('十') ? 10 * '零一二三'.indexOf(one[0]) : digit;
}

/** What of the amounts of a file is not from the books: 'all', 'part' of its tables, or ''. A limit in a heading is none. */
function unchecked(blocks) {
  const tables = blocks.filter(one => one.kind === 'table'), carried = tables.some(one => one.carried);
  const own = tables.some(one => !one.carried && one.table.rows.some(row => row.some((cell, c) => cell.value && one.table.columns[c].type === 'amount')));
  return own ? carried ? 'part' : 'all' : !carried && blocks.some(one => one.kind !== 'table' && !one.program && amountsOf(one.text).length) ? 'all' : '';
}
/**
 * spec: {file, title, sections}. deps: {root, said, sources, carry, recalculate(bytes) and convert(bytes, from, to) by
 * the office engine, own: Map of the files this conversation made and may write again, each with the hash of what it wrote}.
 */
export async function createOfficeFile(spec, deps) {
  const format = formatOf(spec.file);
  if (!FORMATS.includes(format)) throw new OfficeFileError('文件名要以 .docx、.xlsx、.pptx 或 .pdf 结尾。');
  const pages = format === 'pptx' ? pagesAsked(deps.last) : null, count = Array.isArray(spec.sections) ? spec.sections.length : 0;
  if (pages && count && count !== pages && !(count === pages - 1 && spec.title)) throw new OfficeFileError(`用户要 ${pages} 页，sections 要正好写 ${pages} 节，每节一页，现在是 ${count} 节。`);
  const place = await placeFile(deps.root, spec.file, {said: deps.said}), {blocks, sheets, notes, missing, told} = await readSections(spec, format, {...deps, pages});
  await checkSources(blocks.filter(one => !one.program), deps.sources, rightly(deps));
  checkCounts(blocks);
  await checkWay(blocks, deps);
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
      // What the engine says stands in the file as it says it. Shown, a long fraction ends after ten places.
      cell.raw = got.value; cell.as = got.text ? 'str' : got.type === 'b' ? 'b' : undefined;
      if (cell.as) cell.words = cell.as === 'b' ? (got.value === '1' ? 'TRUE' : 'FALSE') : got.value;
      else cell.value = number(Number(got.value).toFixed(10).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '')) ?? undefined;
    })));
    compareWorkbook(engine, all, true);
    // A look-up that finds nothing gives 0 in every row, and reads like a result.
    if (deps.sources?.books) for (const {name, table} of sheets) table.columns.forEach((column, c) => {
      const worked = table.rows.slice(0, table.totalRow ? -1 : undefined).map(row => row[c]).filter(cell => cell.kind === 'formula');
      if (column.type === 'amount' && worked.length && worked.every(cell => cell.value?.units === 0n)) throw new OfficeFileError(`“${name}”的“${column.name}”列公式算出来都是 0，没有保存。请把这张表换成 case_flows，由程序取数。`);
    });
    // A total of nothing, below headings alone, reads like a result as well.
    if (deps.sources?.books) for (const {name, table} of sheets) table.columns.forEach((column, c) => {
      if (column.type === 'amount' && table.totalRow && table.rows.at(-1)[c].value?.units === 0n && table.rows.slice(0, -1).every(row => row[c].kind === 'blank')) throw new OfficeFileError(`“${name}”没有明细行，合计是 0，没有保存。请把这张表换成 case_flows，由程序取数。`);
    });
    bytes = buildXlsx(all);
    compareWorkbook(readXlsx(bytes), all, false);
    summary = sheets.map(({name, table}) => {
      const totals = table.totalRow ? table.rows.at(-1).flatMap((cell, c) => cell.value ? [`${table.columns[c].name.replace(/合计$/, '')}合计 ${shown(cell, table.columns[c].type)}`] : []) : [];
      return `“${name}”${table.rows.length - (table.totalRow ? 1 : 0)} 行${totals.length ? '，' + totals.join('，') : ''}`;
    }).join('；') + '。金额是数字' + (cellsOf(all).some(cell => cell.sum && !cell.typed) ? '，合计公式的结果等于各行相加。' : cellsOf(all).some(cell => cell.kind === 'formula') ? '，公式已计算。' : '。');
  } else {
    const want = expected(blocks);
    if (format === 'pptx') {
      bytes = buildPptx(blocks);
      const slides = slidesOf(blocks), got = readPptx(bytes);
      if (got.length !== slides.length) throw mismatch('页数');
      // Each slide by itself, then the engine's own print of all of them.
      slides.forEach((one, at) => compareBlocks(got[at], expected([...(one.over ? [{kind: 'over', text: one.over}] : []), ...(one.title !== undefined ? [{kind: 'title', text: one.title}] : one.heading ? [{kind: 'heading', text: one.heading}] : []), ...(one.text ? [{kind: 'text', text: one.text}] : []), ...(one.table ? [{kind: 'table', table: one.table}] : [])]), `第 ${at + 1} 页`));
      complete(slides, blocks);
      if (comparePdf(await deps.convert(bytes, 'pptx', 'pdf'), got.flatMap(flatten)) !== slides.length) throw mismatch('页数');
      summary = `共 ${slides.length} 页，已重新打开逐页核对。` + (pages && slides.length !== pages ? `用户要 ${pages} 页，内容放不下，多出 ${slides.length - pages} 页，请如实告诉用户。` : '');
    } else {
      bytes = buildDocx(blocks);
      compareBlocks(readDocx(bytes), want, '文件');
      const pdf = await deps.convert(bytes, 'docx', 'pdf'), pages = comparePdf(pdf, want);
      if (format === 'pdf') bytes = pdf;
      summary = `共 ${pages} 页，已重新打开核对文字和表格。`;
    }
    const sums = blocks.filter(one => one.kind === 'table' && one.table.totalRow).flatMap(({table}) => table.rows.at(-1).flatMap((cell, c) => cell.value ? [`${table.columns[c].name.replace(/合计$/, '')}合计 ${shown(cell, table.columns[c].type)}`] : []));
    if (sums.length) summary += sums.join('，') + '，由程序逐行相加。';
  }
  // Where the figures come from, so that nobody takes a sum that adds up for one that was held to the books.
  const tables = blocks.filter(one => one.kind === 'table' && one.table.columns.some(column => column.type === 'amount'));
  if (tables.length) summary += tables.every(one => one.carried) ? '金额、笔数和合计都由程序从本案流水取得。' : tables.some(one => one.carried) ? '有的表的金额由程序从本案流水取得，其余没有和流水核对。' : '这些金额没有和本案流水核对。';
  // What the program wrote from the books gives way to nothing but what it writes from them again.
  const former = deps.kept?.(place.file);
  if (former && (!blocks.some(one => one.carried) || loose(blocks) && !former.loose)) throw new OfficeFileError(`${path.basename(place.file)} 已经由程序从本案流水写好，不能换成自己写的表或金额。要重做就只用 case_flows；没有要改的就直接结束。`);
  // The same conversation may write its own file again; anyone else's stays, and the new one gets a number.
  const saved = await save(place, bytes, {root: deps.root, former: deps.own?.get(place.file)});
  deps.own?.set(saved.file, hash(bytes));
  // What the file holds, for the answer: the very tables that were found in it when it was opened again.
  const holds = format === 'xlsx' ? sheets.map(one => [one.name, one.table]) : blocks.filter(one => one.kind === 'table').map(one => [one.name ?? '', one.table]);
  return {...saved, holds: {...heldIn(holds, blocks), missing}, free: [...new Set(holds.flatMap(([, table]) => table.columns.filter(one => one.free).map(one => one.name)))], own: ownOf(format, blocks, {bytes, sheets}), loose: loose(blocks), carried: blocks.some(one => one.carried), unchecked: unchecked(blocks), text: `${located(saved)}\n${saved.renamed ? '同名文件已经存在，没有覆盖，新文件用了带编号的名字。告诉用户一次即可，不要去改名、改动或删除原来的文件。\n' : ''}${summary}${notes.length ? '\n文件里已写明：' + notes.join('') : ''}${told.map(one => '\n' + one).join('')}`};
}

/** Splitting over slides leaves nothing out. */
function complete(slides, blocks) {
  const kept = slides.reduce((n, one) => n + (one.table?.rows.length ?? 0), 0), asked = blocks.reduce((n, one) => n + (one.table?.rows.length ?? 0), 0);
  const text = compact(slides.map(one => (one.over ?? '') + (one.title ?? '') + (one.text ?? '')).join('')), wanted = compact(blocks.filter(one => ['title', 'over', 'text'].includes(one.kind)).map(one => one.text).join(''));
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

/** A sheet as Excel writes it: no prefix on its names, every row and cell with its place. Any other look is refused. */
function plainSheet(source) {
  const strange = () => new OfficeFileError('这个工作簿的内部写法特殊，直接改会损坏它，没有改动。请用 Excel 另存一次，或新建一份。');
  if (/<!(?:\[CDATA|DOCTYPE|--)/.test(source)) throw strange();
  const prefix = /<([\w.-]+):worksheet[\s>]/.exec(source)?.[1];
  if (prefix) {
    if (/<(?:worksheet|[a-z]+)\b[^>]*\sxmlns=/i.test(source)) throw strange();
    source = source.replaceAll(`<${prefix}:`, '<').replaceAll(`</${prefix}:`, '</').replace(`xmlns:${prefix}=`, 'xmlns=');
  }
  let row = 0, column = 0;
  return source.replace(/<(row|c)(?=[\s/>])(?:"[^"]*"|'[^']*'|[^'">])*>/g, (tag, name) => {
    const at = attribute(tag, 'r');
    if (name === 'row') { row = at ? +at : row + 1; column = 0; return at ? tag : tag.replace('<row', `<row r="${row}"`); }
    column = at ? columnOf(at) : column + 1;
    return at ? tag : tag.replace('<c', `<c r="${lettersOf(column - 1)}${row}"`);
  });
}
const inside = (ref, range) => {
  const [from, to = from] = range.replace(/\$/g, '').split(':'), row = one => +/\d+$/.exec(one)[0];
  return columnOf(ref) >= columnOf(from) && columnOf(ref) <= columnOf(to) && row(ref) >= row(from) && row(ref) <= row(to);
};
const anchor = range => range.replace(/\$/g, '').split(':')[0];

/** Set cells of a plain sheet, keeping its rows, their neighbours and (with `style`) their look. wanted: Map(ref -> make(style)). */
function setCells(source, wanted) {
  const data = element(source, 'sheetData'), rows = new Map();
  if (!data) throw new OfficeFileError('这个工作表读不出表格内容。');
  const spread = [...elements(source, 'mergeCell')].map(one => attribute(one.tag, 'ref')), blocks = [...elements(data.inner, 'f')].filter(one => ['array', 'dataTable'].includes(attribute(one.tag, 't'))).map(one => attribute(one.tag, 'ref')).filter(Boolean);
  for (const [ref, make] of wanted) {
    const merged = spread.find(one => inside(ref, one));
    if (merged && anchor(merged) !== ref) throw new OfficeFileError(`${ref} 格在合并单元格 ${merged} 里，请写到 ${anchor(merged)}。`);
    if (blocks.some(one => inside(ref, one))) throw new OfficeFileError(`${ref} 格的公式和其他格共用，不能单独改。`);
    const row = +/\d+$/.exec(ref)[0];
    if (!rows.has(row)) rows.set(row, []);
    rows.get(row).push([columnOf(ref), ref, make]);
  }
  const queue = [...rows].sort((a, b) => a[0] - b[0]);
  for (const [, list] of queue) list.sort((a, b) => a[0] - b[0]);
  const fresh = ([row, list]) => `<row r="${row}">${list.map(([, , make]) => make(0)).join('')}</row>`, out = [];
  for (const one of elements(data.inner, 'row')) {
    const at = +attribute(one.tag, 'r');
    while (queue.length && queue[0][0] < at) out.push(fresh(queue.shift()));
    if (queue[0]?.[0] !== at) { out.push(data.inner.slice(one.start, one.end)); continue; }
    const [, list] = queue.shift(), cells = [];
    for (const each of elements(one.inner, 'c')) {
      const column = columnOf(attribute(each.tag, 'r'));
      while (list.length && list[0][0] < column) cells.push(list.shift()[2](0));
      if (list[0]?.[0] !== column) { cells.push(one.inner.slice(each.start, each.end)); continue; }
      const [, ref, make] = list.shift(), f = element(each.inner, 'f');
      // The first of cells that share a formula holds it for them all.
      if (f && attribute(f.tag, 't') === 'shared' && attribute(f.tag, 'ref')) throw new OfficeFileError(`${ref} 格的公式和其他格共用，不能单独改。`);
      cells.push(make(+(attribute(each.tag, 's') ?? 0)));
    }
    out.push(one.tag.replace(/\/>$/, '>').replace(/\sspans="[^"]*"/, ''), ...cells, ...list.map(([, , make]) => make(0)), '</row>');
  }
  out.push(...queue.map(fresh));
  // Office works the used area out again when it is not told.
  return (source.slice(0, data.start) + `<sheetData>${out.join('')}</sheetData>` + source.slice(data.end)).replace(/<dimension\b[^>]*\/>/, '');
}

/** A look like `base` with another number format: its index in cellXfs, added once. */
function lookLike(files, base, format, code) {
  let source = files.get('xl/styles.xml')?.toString('utf8');
  if (!source) { if (code) throw new OfficeFileError('这个工作簿没有格式表，日期会显示成数字，没有改动。请用 Excel 另存一次，或新建一份。'); return base; }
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
  if (!list || /^<\w+:/.test(list.tag)) throw new OfficeFileError('这个工作簿的格式表写法特殊，直接改会显示错，没有改动。请用 Excel 另存一次，或新建一份。');
  const looks = [...elements(list.inner, 'xf')].map(one => list.inner.slice(one.start, one.end)), own = looks[base] ?? looks[0] ?? '<xf/>';
  const next = own.replace(/^<xf\b[^>]*?(?=\/?>)/, tag => tag.replace(/\s(?:numFmtId|applyNumberFormat|quotePrefix)="[^"]*"/g, '') + ` numFmtId="${format}" applyNumberFormat="1"`);
  let at = looks.indexOf(next);
  if (at < 0) { at = looks.push(next) - 1; source = source.slice(0, list.start) + `<cellXfs count="${looks.length}">${looks.join('')}</cellXfs>` + source.slice(list.end); }
  files.set('xl/styles.xml', Buffer.from(source));
  return at;
}

const isHeading = cell => !!cell?.text && !!cell.value && !/^[-—–/无空\s]*$/.test(cell.value) && !decimal(cell.value) && !date(cell.value);
/** The heading a cell stands under: the nearest words above it. */
function headingOf(cells, ref) {
  const column = /^[A-Z]+/.exec(ref)[0];
  for (let row = +/\d+$/.exec(ref)[0] - 1; row > 0; row--) if (isHeading(cells.get(column + row))) return cells.get(column + row).value;
  return '';
}
/** All cells from the top down, each with its heading, in one pass. */
function* headed(cells) {
  const heads = new Map(), row = ref => +/\d+$/.exec(ref)[0];
  let last = 0, list = [...cells];
  if (list.some(([ref]) => { const before = last; last = row(ref); return last < before; })) list = list.sort((a, b) => row(a[0]) - row(b[0]));
  for (const [ref, cell] of list) {
    const column = /^[A-Z]+/.exec(ref)[0];
    yield [ref, cell, heads.get(column) ?? ''];
    if (isHeading(cell)) heads.set(column, cell.value);
  }
}
const DATED = {day: 'yyyy\\-mm\\-dd', time: 'yyyy\\-mm\\-dd\\ hh:mm:ss'};
const isText = format => format === '49' || format === '@', isGeneral = format => ['0', 'General', '49', '@'].includes(format);

/** {make(style), check(cell), cell} for a value put into a cell under `heading`; `cell` is how it reads from then on. */
function newCell(files, cells, ref, value, heading, mac) {
  const there = cells.get(ref), format = there?.format ?? '0';
  if (value !== null && typeof value === 'object') throw new OfficeFileError(`${ref} 格的 value 只能是文字或数字。`);
  if (value === null || value === undefined || value === '') return {make: style => `<c r="${ref}" s="${style}"/>`, check: got => !got?.value, cell: {value: null, formula: null, format}};
  if (typeof value === 'number' && !(Math.abs(value) < 1e15)) throw new OfficeFileError(`${ref} 格位数太多，请加引号写成文字。`);
  if (typeof value === 'string' && /^=\s*\S/.test(value)) {
    const {rows: [[cell]]} = readTable({columns: [{name: '值', type: 'number'}], rows: [[value]]}, {formulas: true, label: ref + ' 格'});
    return {make: style => `<c r="${ref}" s="${isText(format) ? lookLike(files, style, 4) : style}"><f>${xml(cell.formula)}</f></c>`, check: got => got?.formula !== null && got.type !== 'e', formula: cell.formula, cell: {value: null, formula: cell.formula, format}};
  }
  const day = isDigits(heading) ? null : date(value), amount = isDigits(heading) ? null : decimal(value);
  // Eight digits under no word of a date are a number as likely as a day.
  if (day && (!/^\d{8}$/.test(String(value).trim()) || /日期|时间/.test(heading))) {
    // Some workbooks count their days from 1904.
    const serial = mac ? String(Number(day.serial) - 1462) : day.serial;
    return {make: style => `<c r="${ref}" s="${/yy/i.test(format) ? style : lookLike(files, style, 0, day.timed ? DATED.time : DATED.day)}"><v>${serial}</v></c>`, check: got => !got?.text && got?.value === serial, cell: {value: serial, formula: null, format: DATED.day}};
  }
  const raw = String(value).trim();
  // A number stays one. Written as text it follows its look, then the cell it replaces or the one above it.
  const near = there?.value ? there : cells.get(ref.replace(/\d+$/, row => row - 1)), numbers = near?.value && !near.text && !/yy/i.test(near.format);
  if (amount && (typeof value === 'number' || isMoney(heading) || looksMoney(raw) || !/^[-+]?0\d/.test(raw) && (numbers || raw.replace(/\D/g, '').length < 10 && !there?.text))) {
    if (plain(amount).replace(/\D/g, '').replace(/^0+/, '').length > 15) throw new OfficeFileError(`${ref} 格超过 15 位，写成数字会丢位。`);
    return {make: style => `<c r="${ref}" s="${isGeneral(format) && (amount.scale || isMoney(heading)) ? lookLike(files, style, 4) : isText(format) ? lookLike(files, style, 0) : style}"><v>${plain(amount)}</v></c>`, check: got => !got?.text && !!got && agrees(got.value ?? '', amount), amount, cell: {value: plain(amount), formula: null, format: '4'}};
  }
  if (isAmount(heading) && !/^(?:合计|总计|小计|[-—–/无])$/.test(raw)) throw new OfficeFileError(`${ref} 格在“${heading}”列，写的“${raw.slice(0, 30)}”不是数字。`);
  return {make: style => textCell(ref, isDigits(heading) ? lookLike(files, style, 49) : style, String(value)), check: got => !!got?.text && got.value === xmlSafe(String(value)), cell: {value: raw, text: true, formula: null, format}};
}
const xmlSafe = text => decoded(xml(text));

/**
 * Put the engine's results into the formula cells, so that every reader sees them: {count, stale}. A result the engine
 * cannot renew may no longer be true. It is taken out, and Excel works it out on opening.
 */
async function calculated(files, deps, only) {
  const rel = 'xl/_rels/workbook.xml.rels', book = 'xl/workbook.xml';
  // The stored order of calculation names cells that may hold no formula any more. Excel makes a new one.
  if (files.delete('xl/calcChain.xml')) {
    files.set(rel, Buffer.from(files.get(rel).toString().replace(/<(?:\w+:)?Relationship\b[^>]*calcChain[^>]*\/>/g, '')));
    files.set('[Content_Types].xml', Buffer.from(files.get('[Content_Types].xml').toString().replace(/<(?:\w+:)?Override\b[^>]*calcChain[^>]*\/>/g, '')));
  }
  const before = readXlsx(zip(files)), stale = [];
  if (!before.some(sheet => [...sheet.cells.values()].some(cell => cell.formula !== null))) return {count: 0, stale};
  const engine = readXlsx(await deps.recalculate(zip(files)));
  let count = 0;
  before.forEach(sheet => {
    const worked = engine.find(one => one.name === sheet.name);
    if (![...sheet.cells.values()].some(cell => cell.formula !== null)) return;
    const source = files.get(sheet.part).toString('utf8'), data = element(source, 'sheetData'), out = [];
    let at = 0;
    for (const one of elements(data.inner, 'c')) {
      const ref = attribute(one.tag, 'r'), cell = sheet.cells.get(ref), got = worked?.cells.get(ref);
      if (!cell || cell.formula === null) continue;
      const failed = !got || got.value === null || got.type === 'e';
      if (failed && only.has(sheet.name + '!' + ref)) throw new OfficeFileError(`“${sheet.name}”的 ${ref} 格公式 =${cell.formula} 算不出结果，没有保存。`);
      if (failed && (cell.type === 'e' || cell.value === null)) continue;
      if (failed) stale.push(before.length > 1 ? `${sheet.name} ${ref}` : ref); else count++;
      const f = element(one.inner, 'f'), kind = failed ? '' : got.text ? ' t="str"' : got.type === 'b' ? ' t="b"' : '';
      out.push(data.inner.slice(at, one.start), one.tag.replace(/\st="[^"]*"/, '').replace(/>$/, kind + '>'), one.inner.slice(f.start, f.end), failed ? '' : `<v>${xml(got.value)}</v>`, '</c>');
      at = one.end;
    }
    files.set(sheet.part, Buffer.from(source.slice(0, data.start + data.tag.length) + out.join('') + data.inner.slice(at) + source.slice(data.start + data.tag.length + data.inner.length)));
  });
  if (stale.length) {
    let source = files.get(book).toString('utf8');
    const known = element(source, 'calcPr');
    if (known) source = source.slice(0, known.start) + known.tag.replace(/\sfullCalcOnLoad="[^"]*"/, '').replace(/\s*(\/?>)$/, ' fullCalcOnLoad="1"$1') + source.slice(known.start + known.tag.length);
    else source = source.replace(/<\/((?:\w+:)?)(?:definedNames|sheets)>(?![\s\S]*<\/(?:\w+:)?definedNames>)/, (all, prefix) => `${all}<${prefix}calcPr fullCalcOnLoad="1"/>`);
    files.set(book, Buffer.from(source));
  }
  return {count, stale};
}
/** An Excel table keeps its headings a second time, and Excel calls the file damaged where the two differ. */
function renameColumns(files, {part}, cells, wanted) {
  const rel = part.replace(/([^/]+)$/, '_rels/$1.rels'), linked = files.get(rel)?.toString('utf8') ?? '';
  for (const [, name] of linked.matchAll(/Target="[^"]*\/(tables\/[^"/]+\.xml)"/g)) {
    let source = files.get('xl/' + name)?.toString('utf8');
    const range = source && attribute(element(source, 'table')?.tag ?? '', 'ref');
    if (!range || attribute(element(source, 'table').tag, 'headerRowCount') === '0') continue;
    const first = anchor(range), row = /\d+$/.exec(first)[0], columns = [...elements(source, 'tableColumn')];
    const at = c => lettersOf(columnOf(first) - 1 + c) + row, names = new Set(columns.filter((one, c) => !wanted.has(at(c)) || cells.get(at(c)).text && cells.get(at(c)).value === attribute(one.tag, 'name')).map(one => attribute(one.tag, 'name').toLowerCase()));
    for (let c = columns.length - 1; c >= 0; c--) {
      const ref = at(c), {start, tag} = columns[c], old = attribute(tag, 'name');
      if (!wanted.has(ref) || cells.get(ref).text && cells.get(ref).value === old) { names.add(old.toLowerCase()); continue; }
      const {value, text} = cells.get(ref);
      if (!value || !text || names.has(value.toLowerCase())) throw new OfficeFileError(`${ref} 格是表格的列名，要写不重复的文字。`);
      for (const [other, bytes] of files) if (/\/worksheets\/[^/]+\.xml$/.test(other)) for (const {inner: formula} of elements(bytes.toString('utf8'), 'f')) if (decoded(formula).includes(`[${old}]`)) throw new OfficeFileError(`有公式用到列名“${old}”，不能改 ${ref} 格。`);
      names.add(value.toLowerCase());
      source = source.slice(0, start) + tag.replace(/\sname=(?:"[^"]*"|'[^']*')/, () => ` name="${xml(value)}"`) + source.slice(start + tag.length);
    }
    files.set('xl/' + name, Buffer.from(source));
  }
}
/** Every part that was changed is still whole XML, as a stricter reader than this one needs it. */
function checkParts(files, before) {
  for (const [name, bytes] of files) if (bytes !== before.get(name) && /\.(?:xml|rels)$/i.test(name) && !tagged(bytes.toString('utf8'))) throw mismatch('内部结构');
}

/** Where the settings of the last section begin; an older version of them kept by a tracked change is not it. */
const lastSection = source => [...source.matchAll(/<w:sectPr[\s/>]/g)].map(one => one.index).filter(at => source.lastIndexOf('<w:sectPrChange', at) <= source.lastIndexOf('</w:sectPrChange>', at)).at(-1) ?? -1;

/** Whether words of a change may be an amount: 4300 and 五万元 are, 2025年3月 is not. */
const speaksOfAmount = value => /\d{3,}|\d[.,]\d|[\d〇零一二两三四五六七八九十百千万亿]\s*[元万亿]|^=/.test(String(value ?? '').normalize('NFKC').replace(/(?:19|20)\d{2}(?=\s*(?:年|[-/.]\d))|\d{1,2}(?:[-/.]\d{1,2})?\s*[月日号]/g, ''));
/** A change of format the program does not make: there is no use in trying again. */
export class CannotTurn extends OfficeFileError {}

/** An existing file as a PDF, by the office engine alone; the file itself stays as it is. */
async function toPdf(spec, format, place, target, deps) {
  if (spec.changes?.length || spec.add?.length || spec.fix) throw new OfficeFileError('转成 PDF 时不能同时改内容。请先改好原文件，再单独转一次。');
  const original = await readFile(place.file);
  let want;
  try { want = format === 'docx' ? flatten(readDocx(original)) : format === 'pptx' ? readPptx(original).flatMap(flatten) : readXlsx(original) && null; }
  catch (error) { if (error?.unread) want = null; else throw new CannotTurn('这个文件打不开，可能已损坏或有密码，不能转成 PDF。请直接告诉用户。'); }
  const bytes = await deps.convert(original, format, 'pdf'), {pages, text} = readPdf(bytes);
  if (!pages || want?.length && !compact(text)) throw new CannotTurn('转出来的 PDF 没有内容，没有保存。请直接告诉用户不能转。');
  let checked = '';
  try { if (want) { comparePdf(bytes, want); checked = '，原文件的文字都在 PDF 里'; } }
  catch (error) { if (!(error instanceof OfficeFileError)) throw error; checked = allThere(text, want) ? '，原文件的文字都在 PDF 里' : '，有的文字在 PDF 里没有对上，请用户打开看一下'; }
  const saved = await save(target, bytes, {root: deps.root, former: deps.own?.get(target.file)});
  deps.own?.set(saved.file, hash(bytes));
  return {...saved, former: hash(original), from: place.file, touched: false, amounts: holdsAmounts(place.file, original), text: `${located(saved)}\n${saved.renamed ? '同名文件已经存在，没有覆盖，新文件用了带编号的名字。告诉用户一次即可，不要去改名、改动或删除原来的文件。\n' : ''}已由 ${path.basename(place.file)} 转成 PDF，共 ${pages} 页${checked}。原文件没有变。`};
}

/** changes: [{find, replace}] in Word and PowerPoint, [{sheet, cell, value}] in Excel; add: sections at the end of Word. */
export async function editOfficeFile(spec, deps) {
  const format = formatOf(spec.file);
  const turning = spec.save_as && formatOf(spec.save_as) !== format;
  if (turning && (formatOf(spec.save_as) !== 'pdf' || !['docx', 'xlsx', 'pptx'].includes(format)))
    throw new CannotTurn(`程序只能把 .docx、.xlsx、.pptx 转成 PDF，不能把 .${format} 转成 .${formatOf(spec.save_as)}。请直接告诉用户不能转，不要改用别的办法，也不要留下临时文件。`);
  if (!['docx', 'xlsx', 'pptx'].includes(format)) throw new OfficeFileError('只能改 .docx、.xlsx、.pptx。PDF 和旧格式请重新生成一份。');
  const place = await placeFile(deps.root, spec.file, {said: deps.said});
  const info = await lstat(place.file).catch(() => null);
  if (!info?.isFile()) {
    const names = (await listOutputs(deps.root)).filter(one => formatOf(one.name) === format).slice(0, 8).map(one => one.id);
    throw new OfficeFileError(`没有找到“${spec.file}”。` + (names.length ? `本案文件里有：${names.join('、')}。` : '本案文件里没有这种文件。'));
  }
  if (info.size > 50 * 1024 * 1024) throw new OfficeFileError('文件超过 50 MB，不能这样改。');
  const target = spec.save_as ? await placeFile(deps.root, spec.save_as, {said: deps.said}) : place;
  if (target !== place && formatOf(target.file) === 'pdf') return toPdf(spec, format, place, target, deps);
  if (formatOf(target.file) !== format) throw new OfficeFileError('另存的文件类型要和原文件相同。');
  const changes = spec.changes ?? [], original = await readFile(place.file);
  if (!Array.isArray(changes) || !changes.length && !spec.fix && !spec.add?.length) throw new OfficeFileError('缺少 changes。');
  let files;
  try { files = unzip(original); } catch { throw new OfficeFileError('这个文件打不开，可能已损坏或有密码。'); }
  const before = new Map(files);
  let summary, bytes, addedLoose = false, addedCarried = false, addedHolds = null, addedOwn = [];
  if (format === 'xlsx') {
    if (spec.add?.length) throw new OfficeFileError('add 只用于 Word。Excel 用 changes 写到空白单元格。');
    const sheets = readXlsx(original), checks = new Map(), touched = new Set(), wanted = new Map(sheets.map(one => [one, new Map()])), now = new Map(sheets.map(one => [one, new Map(one.cells)]));
    for (const {part} of sheets) { const before = files.get(part).toString('utf8'), after = plainSheet(before); if (after !== before) files.set(part, Buffer.from(after)); }
    const given = deps.sources && numbersOf(deps.sources.given);
    const put = (sheet, ref, value, heading, there) => {
      const cells = now.get(sheet), next = newCell(files, cells, ref, value, heading, sheets.mac);
      if (given && !there) {
        if (next.amount && owed(next.amount, heading) && !given.has(same(next.amount).replace('-', ''))) throw new OfficeFileError(`${ref} 格的 ${plain(next.amount)} 在用户的话和已读的资料里都找不到，请核对。`);
        const typed = next.formula && literals(next.formula).find(one => !given.has(same(decimal(one))));
        if (typed) throw new OfficeFileError(`${ref} 格的公式里写了 ${typed}，在用户的话和已读的资料里找不到，请核对。`);
      }
      wanted.get(sheet).set(ref, next.make);
      cells.set(ref, {ref, ...next.cell});
      touched.add(sheet.name + '!' + ref);
      checks.set(sheet.name + '!' + ref, [sheet.name, ref, next.check]);
    };
    // From the top, so that a heading written in the same call counts for the cells below it.
    const placed = changes.map(change => {
      const ref = String(change?.cell ?? '').toUpperCase().replace(/\$/g, ''), sheet = change?.sheet ? sheets.find(one => one.name === change.sheet) : sheets.length === 1 ? sheets[0] : null;
      if (!sheet) throw new OfficeFileError(`请写明工作表，可选：${sheets.map(one => one.name).join('、')}。`);
      if (!/^[A-Z]{1,3}[1-9]\d{0,6}$/.test(ref) || columnOf(ref) > 16384 || +/\d+$/.exec(ref)[0] > 1048576) throw new OfficeFileError('cell 要写成 B3 这样。');
      return {sheet, ref, value: change.value, row: +/\d+$/.exec(ref)[0]};
    }).sort((a, b) => a.row - b.row);
    for (const {sheet, ref, value} of placed) put(sheet, ref, value, headingOf(now.get(sheet), ref));
    let fixed = 0;
    if (spec.fix) for (const {sheet, ref, value, heading} of textNumbers(sheets)) if (!touched.has(sheet.name + '!' + ref)) { put(sheet, ref, plain(decimal(value)), heading, true); fixed++; }
    for (const [sheet, cells] of wanted) if (cells.size) files.set(sheet.part, Buffer.from(setCells(files.get(sheet.part).toString('utf8'), cells)));
    const {count, stale} = await calculated(files, deps, touched);
    for (const sheet of sheets) renameColumns(files, sheet, now.get(sheet), wanted.get(sheet));
    checkParts(files, before);
    bytes = zip(files);
    const after = readXlsx(bytes);
    for (const [name, ref, check] of checks.values()) if (!check(after.find(one => one.name === name).cells.get(ref))) throw mismatch(`${name} 的 ${ref} 格`);
    // Nothing but the cells named here, and the results of formulas, is any different.
    sheets.forEach(sheet => {
      const now = after.find(one => one.name === sheet.name)?.cells;
      for (const ref of new Set([...sheet.cells.keys(), ...now?.keys() ?? []])) {
        if (touched.has(sheet.name + '!' + ref)) continue;
        const a = sheet.cells.get(ref), b = now?.get(ref);
        if ((a?.formula ?? null) !== (b?.formula ?? null) || a?.formula == null && (a?.value ?? null) !== (b?.value ?? null)) throw mismatch(`${sheet.name} 的 ${ref} 格`);
      }
    });
    const left = auditSheets(after, new Set(stale));
    if (stale.length) left.unshift(`${stale.slice(0, 5).join('、')}${stale.length > 5 ? ` 等 ${stale.length} 格` : ''}的公式这里算不了，旧结果已去掉，用 Excel 打开时会重新计算。`);
    summary = `改了 ${changes.length} 格${fixed ? `，另把 ${fixed} 格文字形式的数字改成数字` : ''}${count ? `，重新计算了 ${count} 个公式` : ''}，已重新打开核对，其他格没有变。` + (left.length ? '\n还需处理：' + left.join('') : '');
  } else {
    const parts = format === 'docx' ? [...files.keys()].filter(name => /^word\/(?:document|header\d*|footer\d*)\.xml$/.test(name)) : [...files.keys()].filter(name => /^ppt\/slides\/slide\d+\.xml$/.test(name));
    const textOf = () => parts.map(name => flatten(readBlocks(files.get(name).toString('utf8'))));
    const all = found => JSON.stringify(found);
    if (deps.sources) await checkSources([...changes].map(one => ({kind: 'text', text: String(one?.replace ?? '')})), deps.sources);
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
      const {blocks} = await readSections({sections: spec.add}, 'docx', deps);
      addedLoose = unchecked(blocks) !== ''; addedCarried = blocks.some(one => one.carried); addedOwn = ownOf(format, blocks); addedHolds = heldIn(blocks.filter(one => one.kind === 'table').map(one => [one.name ?? '', one.table]), blocks);
      await checkSources(blocks.filter(one => !one.program), deps.sources, rightly(deps));
      await checkWay(blocks, deps);
      const source = files.get('word/document.xml').toString('utf8'), last = lastSection(source), end = source.lastIndexOf('</w:body>');
      if (end < 0) throw new OfficeFileError('这个 Word 文件的结构读不出来，不能追加。');
      const before = flatten(readBlocks(source)), at = last > source.lastIndexOf('</w:p>') ? last : end;
      // Headings of a foreign file have styles of their own: the look is written out, not named.
      files.set('word/document.xml', Buffer.from(source.slice(0, at) + wordBody(blocks, 9000).replace(/<w:pStyle [^>]*\/>/g, '') + source.slice(at)));
      compareBlocks(readBlocks(files.get('word/document.xml').toString('utf8')), [...before, ...expected(blocks)], '追加后的文件');
      added = `，末尾追加了 ${spec.add.length} 节`;
    }
    checkParts(files, before);
    bytes = zip(files);
    // It opens in the engine as well, not only here.
    readPdf(await deps.convert(bytes, format, 'pdf'));
    summary = `改了 ${times} 处${added}，已重新打开核对，其他文字没有变。`;
  }
  for (const file of new Set([place.file, target.file])) {
    const kept = deps.kept?.(file);
    if (kept && keptAs(file, kept, bytes) === null) throw new OfficeFileError(`${path.basename(file)} 里的这些内容是程序从本案流水写的，这一问里不能改。文件已经存好，没有别的要求就直接结束。`);
  }
  const edited = target.file === place.file, mine = deps.own?.get(target.file), saved = await save(target, bytes, {root: deps.root, former: edited ? hash(original) : mine, edited});
  // The person's own file stays theirs after a change to it. What was made here, or saved under a new name, may be made again.
  if (!edited || mine === hash(original)) deps.own?.set(saved.file, hash(bytes));
  return {...saved, former: hash(original), amounts: holdsAmounts(place.file, bytes), touched: addedLoose || changes.some(one => [one?.find, one?.replace, one?.value].some(speaksOfAmount)), carried: addedCarried, holds: addedHolds, own: addedOwn, from: place.file, changed: changes.length > 0 || !!spec.fix, text: `${located(saved)}\n${saved.renamed ? '同名文件已经存在，没有覆盖，新文件用了带编号的名字。告诉用户一次即可，不要去改名、改动或删除原来的文件。\n' : ''}${summary}`};
}

// ---- a look at files made another way ---------------------------------------
/** Numbers kept as text in a column of amounts, which a sum counts as nothing. */
function textNumbers(sheets) {
  const found = [];
  for (const sheet of sheets) for (const [ref, cell, heading] of headed(sheet.cells)) {
    if (cell.text && cell.formula === null && cell.value && isMoney(heading) && decimal(cell.value)) found.push({sheet, ref, value: cell.value, heading});
  }
  return found;
}
/** Whether amounts stand in a finished Word, Excel or PowerPoint file. One that cannot be read may hold some. */
export function holdsAmounts(name, bytes) {
  try {
    const format = formatOf(name);
    if (format === 'xlsx') return readXlsx(bytes, 40 * 1024 * 1024).some(sheet => [...headed(sheet.cells)].some(([, cell, heading]) => cell.value && (isMoney(heading) || isSum(heading)) && decimal(cell.value)) || [...sheet.cells.values()].some(cell => cell.text && amountsOf(cell.value).length > 0));
    if (!['docx', 'pptx'].includes(format)) return true;
    const tables = found => found.some(({table}) => table?.[0]?.some((heading, c) => (isMoney(heading) || isSum(heading)) && table.slice(1).some(row => decimal(row[c] ?? ''))));
    const all = format === 'docx' ? flatten(readDocx(bytes)) : readPptx(bytes).flatMap(flatten), texts = all.flatMap(one => one.table ? one.table.flat() : [one.text]);
    return tables(all) || texts.some(text => amountsOf(text).length > 0);
  } catch { return true; }
}
export function auditSheets(sheets, known = new Set()) {
  const said = [], name = one => sheets.length > 1 ? `“${one.name}”的 ` : '';
  const texts = textNumbers(sheets);
  if (texts.length) said.push(`${name(texts[0].sheet)}${texts[0].ref} 等 ${texts.length} 格金额存成了文字，求和会得 0。`);
  for (const sheet of sheets) {
    const cells = [...sheet.cells.values()], empty = cells.filter(cell => cell.formula !== null && cell.value === null && !known.has(sheets.length > 1 ? `${sheet.name} ${cell.ref}` : cell.ref)), wrong = cells.filter(cell => cell.type === 'e');
    const named = new Set(cells.filter(cell => cell.text && cell.value).map(cell => +/\d+$/.exec(cell.ref)[0]));
    const long = [...headed(sheet.cells)].filter(([, cell, heading]) => !cell.text && cell.formula === null && cell.value && isDigits(heading) && cell.value.replace(/\D/g, '').length > 11).map(([, cell]) => cell);
    const hollow = cells.find(cell => { const sum = /^SUM\(\$?([A-Z]{1,3})\$?(\d+):\$?\1\$?(\d+)\)$/i.exec(cell.formula ?? ''); if (!sum || +sum[3] - sum[2] > 100_000) return false;
      const rows = Array.from({length: Math.max(0, sum[3] - sum[2] + 1)}, (_, n) => +sum[2] + n), filled = rows.filter(row => named.has(row));
      return filled.length > 0 && rows.every(row => { const one = sheet.cells.get(sum[1].toUpperCase() + row); return !one || one.formula === null && !one.value; }); });
    if (hollow) said.push(`${name(sheet)}${hollow.ref} 的合计加的都是空格子，结果是 0，不是真的合计。`);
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
    if (format === 'xlsx') return auditSheets(readXlsx(bytes, 40 * 1024 * 1024));
    if (format === 'docx') readDocx(bytes);
    if (format === 'pptx') readPptx(bytes);
    if (format === 'pdf' && !Buffer.from(bytes).subarray(0, 1024).includes('%PDF-')) throw Error();
    return [];
  } catch (error) { return error?.unread ? [] : [`打不开，不是完整的 ${kind} 文件。`]; }
}
