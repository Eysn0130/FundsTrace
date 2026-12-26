// The figures of a table on the case's payments come from the program. A small model that may not copy an amount leaves
// its cell empty, and the sum of empty cells is 0: such a table is filled in here from the program's own sums, row by
// row, or it is not saved.
import { OfficeFileError } from './office-paths.mjs';
import { decimal, equal, isBlankForm, isCount, isMoney, isTotal, UNSUMMED } from './office-values.mjs';

const compact = text => String(text ?? '').normalize('NFKC').replace(/\s+/g, '');
// 张三（6222…） and 张三（也是本方） are 张三 with a word of the program's behind it.
const bare = text => compact(text).replace(/\([^()]*\)$/, '');
const currency = text => /^(?:CNY|RMB|人民币元?|)$/i.test(compact(text)) ? 'CNY' : compact(text).toUpperCase();
const empty = value => value === null || value === undefined || compact(value) === '';
const nameOf = column => String(typeof column === 'string' ? column : column?.name ?? '').trim();
const summed = name => isMoney(name) && !UNSUMMED.test(name);
const label = row => row.find(one => typeof one === 'string' && !empty(one) && !decimal(one)) ?? '';

/** What a case_flows section says, without what is no condition. */
export const conditionsOf = ({show, order, limit, original, ...rest} = {}) => rest;

/** The rows of the model's table against the program's lines: the table with every figure from the program, or null. */
function matched(table, {head, sums}) {
  const names = table.columns.map(nameOf), money = names.findIndex(summed), counts = names.findIndex(name => isCount(name) && /笔数|次数/.test(name)), kinds = names.findIndex(name => /币种|货币/.test(name));
  const [KIND, COUNT, SUM] = ['币种', '笔数', '合计'].map(name => head.lastIndexOf(name));
  const ended = table.rows.length > 1 && isTotal(label(table.rows.at(-1))), body = ended ? table.rows.slice(0, -1) : table.rows;
  const several = new Set(sums.map(line => line[KIND])).size > 1, sides = line => line.slice(0, KIND).map(bare), known = new Set(sums.flatMap(sides)), used = new Set();
  // A name under 收款方 is the one that was paid, and no other line of the same name will do.
  const role = names.map(name => /账号|卡号|账户|银行|开户/.test(name) ? -1 : /收款/.test(name) ? head.indexOf('收款方') : /付款/.test(name) && !/金额|笔数/.test(name) ? head.indexOf('付款方') : -1);
  const rows = body.map(row => {
    const said = row.flatMap((one, c) => typeof one === 'string' && c !== money && c !== counts && c !== kinds && (known.has(bare(one)) || role[c] >= 0 && !empty(one)) ? [[bare(one), role[c]]] : []);
    if (!said.length || several && (kinds < 0 || empty(row[kinds]))) return null;
    const fits = sums.filter(line => said.every(([one, at]) => at >= 0 ? sides(line)[at] === one : sides(line).includes(one)) && (kinds < 0 || empty(row[kinds]) || currency(row[kinds]) === currency(line[KIND])));
    // Of two that fit, or one that stands there twice, nobody can say which is meant.
    if (fits.length !== 1 || used.has(fits[0]) || fits[0][SUM] === null) return null;
    const [line] = fits, agrees = (at, value) => empty(row[at]) || !!decimal(row[at]) && equal(decimal(row[at]), decimal(value));
    if (!agrees(money, line[SUM]) || counts >= 0 && !agrees(counts, line[COUNT])) return null;
    used.add(line);
    return row.map((one, c) => c === money ? line[SUM] : c === counts ? line[COUNT] : c === kinds && empty(one) ? line[KIND] : one);
  });
  if (rows.includes(null)) return null;
  const total = [...new Set([...[table.total ?? []].flat().map(one => String(one).trim()), ...(ended ? [names[money], ...(counts >= 0 ? [names[counts]] : [])] : [])])];
  // A sum of some of the lines is not the program's sum.
  if (total.length && used.size !== sums.length) return null;
  return {...table, rows, ...(total.length ? {total} : {})};
}

/**
 * The table of a section, its figures taken from the books where they are the books' to give. `asked`: conditions the
 * model has read by for this question. Returns {table, from}: `from` is the program's result, or null where the table is the model's.
 */
export async function withFigures(table, {asked, given, books, said, carry}) {
  const whole = table && Array.isArray(table.columns) && Array.isArray(table.rows) && table.rows.length && table.rows.every(row => Array.isArray(row) && row.length === table.columns.length);
  if (!whole) return {table, from: null};
  const names = table.columns.map(nameOf), money = names.flatMap((name, at) => isMoney(name) ? [at] : []), counts = names.flatMap((name, at) => isCount(name) && /笔数|次数/.test(name) ? [at] : []);
  const total = [table.total ?? []].flat().map(one => String(one).trim()), ended = table.rows.length > 1 && isTotal(label(table.rows.at(-1)));
  const body = (ended ? table.rows.slice(0, -1) : table.rows).filter(row => row.some(one => !empty(one)));
  if (!money.length && !counts.length || !body.length) return {table, from: null};
  const none = at => body.every(row => empty(row[at]));
  // 收入 and 支出 side by side leave one of the two empty; a row with neither has no amount.
  const hollow = body.some(row => money.length && money.every(at => empty(row[at])) || counts.some(at => empty(row[at])));
  const typed = body.some(row => money.some(at => { const value = !empty(row[at]) && decimal(row[at]); return value && value.units !== 0n && given && !given(value); }));
  const nothing = [...money, ...counts].find(at => none(at) && (ended || total.includes(names[at])));
  if (!typed && (!hollow || !books && nothing === undefined) || !typed && isBlankForm(said) && !asked.length) return {table, from: null};
  if (carry && money.filter(at => summed(names[at])).length === 1 && money.length === 1) {
    const found = [];
    for (const one of asked) for (const conditions of one.by ? [one] : [one, {...one, by: '对方'}]) {
      const result = await carry({conditions}), fits = !result.refused && matched(table, result);
      if (!fits) continue;
      found.push({table: fits, from: result});
      break;
    }
    // Two questions with two answers: the table does not say which it means.
    if (found.length && found.every(one => JSON.stringify(one.table) === JSON.stringify(found[0].table))) return found[0];
  }
  if (typed && !hollow) return {table, from: null};
  const at = nothing ?? [...money, ...counts].find(one => body.some(row => empty(row[one])));
  const wanted = JSON.stringify({case_flows: {...(asked[0] ?? {}), show: 'sums'}});
  throw new OfficeFileError(`表格的“${names[at]}”是空的${nothing === undefined ? '' : '，合计会得 0'}。` + (books || asked.length
    ? `不要留空，也不要自己填。把这一节的 table 删掉，换成 ${wanted}，姓名、笔数、金额和合计都由程序写。要逐笔明细就把 show 写成 rows。` : '请写上数字，或从 total 去掉这一列。'));
}

/** What the program can say of a table whose figures it took from the books. */
export const saidOf = ({title, notes}) => `数据范围：${title}` + (notes.length ? '\n说明：\n' + notes.join('\n') : '');
